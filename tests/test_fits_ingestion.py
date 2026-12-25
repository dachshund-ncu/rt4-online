"""Contract shared by the released and single-open SALSA readers."""
import bz2
from dataclasses import replace
from gzip import compress
from hashlib import sha256
from io import BytesIO
from math import nextafter, inf
from pathlib import Path
import tempfile

from astropy.io import fits
import fitsio
import numpy as np
import pytest
from werkzeug.datastructures import FileStorage

from rt4_online import datasets
from rt4_online.archive import ArchiveMember, ArchiveMemberError
from rt4_online.datasets import ViewerError, load_dataset, original_properties
from test_resources import make_app
from test_viewer import SAMPLES


def admitted(ledger, sources, **kwargs):
    with ledger.begin("load") as reservation:
        return load_dataset(sources, reservation=reservation, **kwargs)


def upload(content, name="disk.fits"):
    return FileStorage(BytesIO(content), filename=name)


def test_single_open_and_compatibility(monkeypatch, tmp_path):
    path = tmp_path / "source.fits"
    with fits.open(SAMPLES[0]) as hdus:
        hdus[0].header["RADESYS"] = "FK5"
        hdus[1].header["RADESYS"] = "ICRS"
        hdus[1].header["RESTPOL"] = "legacy_exact"
        hdus[1].header["TRNID1"] = "UNKNOWN"
        hdus.writeto(path)
    properties = original_properties(path)
    ledger = make_app().extensions["resources"]
    opened = []
    original = fitsio.FITS.__init__

    def observe(self, filename, *args, **kwargs):
        opened.append(filename)
        original(self, filename, *args, **kwargs)

    monkeypatch.setattr(fitsio.FITS, "__init__", observe)
    data = admitted(ledger, [path, upload(compress(path.read_bytes())), upload(bz2.compress(path.read_bytes()))])
    assert len(opened) == (3 if datasets.FitsSpectrumBatch else 9)
    assert [s.fits_original_fname for s in data._spectra] == ["source.fits", "disk.fits", "disk.fits"]
    assert len(set(data.observation_ids)) == 3
    assert all(s.viewer_properties == properties for s in data._spectra)
    assert all(not Path(p).exists() for p in opened if p != str(path))
    monkeypatch.setattr(datasets, "FitsSpectrumBatch", None)
    old = admitted(ledger, [path])._spectra[0]
    for s in data._spectra:
        assert s.get_header_data() == old.get_header_data()
        for field in ("velocity_table", "i_tab", "v_tab", "lhc_tab", "rhc_tab"):
            row = getattr(s, field)
            assert not row.flags.writeable and row.tobytes() == getattr(old, field).tobytes()


@pytest.mark.parametrize("limit", ["max_files", "max_bytes", "max_samples"])
def test_limits_precede_allocation(monkeypatch, limit):
    def unexpected(*args, **kwargs):
        pytest.fail("table allocated before admission")

    monkeypatch.setattr(fitsio.hdu.TableHDU, "read", unexpected)
    ledger = make_app().extensions["resources"]
    with pytest.raises(ViewerError) as error:
        admitted(ledger, SAMPLES, **{limit: 1})
    assert error.value.status == 413 and not ledger.active


@pytest.mark.parametrize("problem", ["timestamp", "missing", "nonfinite", "truncated", "gzip", "invalid"])
def test_failed_batch_cleanup_and_reuse(tmp_path, monkeypatch, problem):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    ledger = make_app().extensions["resources"]
    with fits.open(SAMPLES[0]) as hdus:
        if problem == "timestamp":
            hdus[1].header["DATE-OBS"] = "2024-02-31T12:00:00"
        if problem == "missing":
            del hdus[1].header["FREQ"]
        if problem == "nonfinite":
            hdus[1].data["Pol 2"][100] = np.nan
        stream = BytesIO()
        hdus.writeto(stream)
    raw = stream.getvalue()
    content = {"truncated": raw[:5800], "gzip": compress(raw)[:-10], "invalid": b"invalid"}.get(problem, raw)
    with pytest.raises(ViewerError, match="bad.fits") as error:
        admitted(ledger, [SAMPLES[0], upload(content, "bad.fits"), upload(b"", "later.fits")])
    assert error.value.code == "invalid_fits"
    if problem == "timestamp":
        assert "DATE-OBS" in str(error.value)
    for _ in range(3):
        data = admitted(ledger, [upload(raw) if problem == "gzip" else SAMPLES[0]])
        assert data.sample_count == 2048
        assert not ledger.active and not list(tmp_path.iterdir())


def test_manifest_exact_mjd_and_checksum(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    ledger = make_app().extensions["resources"]
    path = SAMPLES[0]
    mjd = admitted(ledger, [path])._spectra[0].mjd
    member = ArchiveMember(path.parent, Path(path.name), path.stat().st_size, sha256(path.read_bytes()).hexdigest(), mjd)
    wrong = replace(member, sha256="0" * 64)
    with pytest.raises(ArchiveMemberError, match="manifest UTC MJD"):
        admitted(ledger, [replace(member, mjd_utc=nextafter(mjd, inf)), wrong])
    with pytest.raises(ArchiveMemberError, match="SHA-256"):
        admitted(ledger, [member, wrong])
    assert admitted(ledger, [member])._spectra[0].mjd == mjd
    assert not list(tmp_path.iterdir()) and not ledger.active
