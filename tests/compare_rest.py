"""Offline RAW acceptance against a fresh tagged SALSA reduction of each saved decision set."""

from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
import pickle
from shutil import copyfile
import tarfile
from tempfile import TemporaryDirectory

from astropy.io import fits
import numpy as np
from ncu_salsa_rt4 import FitsSpectrum, ScanSet, initialize_astronomy, programmatic as api, reduction
from ncu_salsa_rt4.calibration import no_calibration
from ncu_salsa_rt4.reduced_fits import write_reduced_fits

from browser_ssddr import setup_astronomy
from rt4_online.archive_live import refresh
from rt4_online.datasets import original_properties
from rt4_online.ssddr import automation, review
from rt4_online.ssddr.calibration_tables import CalibrationCache
from rt4_online.ssddr.workspace import Workspace

ROOT = Path(__file__).resolve().parents[2]
SALSA = ROOT / "ncu-salsa-rt4"
G32 = SALSA / "tests/data/archives/g32p74_20260226.tar.bz2"
G111 = ROOT / "simpleSingleDishDataReductor/tests/sample_data_k/g111p25_20170318.tar.bz2"
PRODUCER = f"Online {version('rt4-online')}"
POLICIES = ("legacy_bounded", "native", "legacy_exact")


def synthetic_x(home):
    """Retune a private G32 copy to exercise identification, never as a physical X observation."""
    archive = home / "synthetic.tar.bz2"
    with tarfile.open(G32) as source, tarfile.open(archive, "w:bz2") as output:
        for member in source:
            data = source.extractfile(member) if member.isfile() else None
            if data:
                cards = data.read().replace(b"6668.519", b"12178.595").replace(b"6668.610", b"12178.610")
                cards = cards.replace(b"5900.000", b"11410.000")
                member.size = len(cards)
                data = BytesIO(cards)
            output.addfile(member, data)
    directory = home / "synthetic"
    review.prepare_review(archive, directory, on_off=False)
    prepared = pickle.loads((directory / "prepared.pickle").read_bytes())
    workspace = Workspace.create(json.loads((directory / "metadata.json").read_bytes()), (3, 4))
    workspace.automatic_calibration = False
    for row in workspace.polarizations.values():
        row.order = [0]
    product = review.combined_product(prepared, workspace, {pol: review.PolarizationCache() for pol in ("LHC", "RHC")})
    path = directory / "synthetic.fits"
    review.write_product(product, path, PRODUCER)
    header = fits.getheader(path, 1)
    assert header["MOLECULE"] == "CH3OH 12178" and header["FREQ"] == 12178595000
    assert header["TRNID1"] == header["TRNID2"] == "ch3oh_12178"
    verify_archive(path, "x_band")
    print("Synthetic X identification and archive classification passed")


def verify_archive(path, band):
    root = path.parent / path.stem
    folder = root / "32.740-0.079" / band
    folder.mkdir(parents=True)
    copyfile(path, folder / "test.fits")
    stats = refresh(root, root.with_suffix(".zip"))
    assert stats["candidate_files"] == 1, stats


def hand(row, count, automatic):
    decisions = []
    for index in range(count):
        decision = review.PolarizationCache.decision(row, index)
        fit = decision.fit
        baseline = api.ScanBaseline(fit.degree, fit.bounds, fit.edge) if index in row.order else None
        decisions.append(api.ScanDecision(index, baseline, decision.edits[0] if decision.edits else ()))
    final = api.FinalDecision(None)
    if automatic and row.final:
        proposal = row.proposals["final"]
        bounds = tuple((a - 1, b) for a, b in proposal["continuum"])
        rfi = tuple((a - 1, b - 1) for a, b in proposal["rfi"])
        final = api.FinalDecision(reduction.FinalBaseline(proposal["order"], bounds, row.final[-1].edge), rfi)
    calibration = api.TableCalibration((row.table.as_band(),), True) if row.table else no_calibration()
    return api.PolarizationPlan(row.bbc, decisions, row.order, final, calibration)


def compare(directory, archive, policy, tables):
    # Both reference reductions use FS. Water identifies the transition only.
    water = archive == G111
    review.prepare_review(archive, directory, on_off=False, rest_policy=policy)
    prepared = pickle.loads((directory / "prepared.pickle").read_bytes())
    independent = ScanSet(archive, on_off=False, rest_policy=policy, compact_memory=True)
    metadata = json.loads((directory / "metadata.json").read_bytes())
    values = []
    for workflow in ("manual", "automatic"):
        workspace = Workspace.create(metadata, (3, 4))
        workspace.automatic_calibration = not water
        if not water:
            workspace.tables["CALTAB_M"] = tables
        automatic = workflow == "automatic"
        if automatic:
            product, _ = automation.reduce_automatic(prepared, workspace, automation.Settings(calibration="endpoint"),
                                                    lambda: None, lambda _: None)
        else:
            for pol, row in workspace.polarizations.items():
                row.order = [1, 0]
                if not water:
                    calibration = tables.evaluate(rest_mhz=prepared.bbc(row.bbc).rest_mhz,
                                                  observation_mjd=prepared.metadata.observation_mjd, polarization=pol)
                    row.set_calibration(calibration.factor, tables)
        cache = {pol: review.PolarizationCache() for pol in workspace.polarizations}
        rebuilt = review.combined_product(prepared, workspace, cache)
        if not automatic:
            product = rebuilt
        plan = api.ReductionPlan(*(hand(row, len(prepared.pairs), automatic)
                                   for row in workspace.polarizations.values()), rest_policy=policy)
        result = api.reduce_observation(independent, plan, retain_intermediates=True)
        reference = result.product
        for pol, trace, actual, expected in zip(("LHC", "RHC"), result.traces,
                                                 (product.lhc, product.rhc), (reference.lhc, reference.rhc), strict=True):
            assert actual.selection.accepted == trace.stack.accepted
            assert actual.selection.differences == expected.selection.differences
            assert actual.rms == expected.rms and actual.spectrum.calibration.factor == expected.spectrum.calibration.factor
            np.testing.assert_array_equal(actual.grid.velocity_kms, expected.grid.velocity_kms)
            for i in actual.selection.accepted:
                np.testing.assert_array_equal(cache[pol].accepted[i][1], trace.scans[i].contribution.samples)
        for candidate in (product, rebuilt):
            for a, b in ((candidate.lhc, reference.lhc), (candidate.rhc, reference.rhc)):
                np.testing.assert_array_equal(a.spectrum.samples, b.spectrum.samples)
            np.testing.assert_array_equal(candidate.stokes.i, reference.stokes.i)
            np.testing.assert_array_equal(candidate.stokes.v, reference.stokes.v)
        path, target = directory / (workflow + ".fits"), directory / (workflow + "-reference.fits")
        review.write_product(product, path, PRODUCER)
        write_reduced_fits(reference, target, producer_release=PRODUCER)
        assert path.read_bytes() == target.read_bytes()
        header = fits.getheader(path, 1)
        assert header["RESTPOL"] == policy and header["TRNSHA"] == prepared.registry.digest
        assert header["TRNVER"] == prepared.registry.registry_version and not header["TRNCONF"]
        assert header["MOLECULE"] == ("H2O 22235" if water else "CH3OH 6668")
        for n in (1, 2):
            assert header[f"FREQ{n}"] == (22235080000 if water else 6668519000 if policy == "native" else 6668518000)
            for key in ("RDECL", "RCHANG", "TRNID", "TRNMAT", "TUNDIFF", "TUNGRID"):
                assert f"{key}{n}" in header
        verify_archive(path, "k_band" if water else "m_band")
        assert original_properties(path)["RESTPOL"] == policy
        a, b = [FitsSpectrum(str(file)).to_record() for file in (path, target)]
        for field in ("lhc", "rhc", "stokes_i", "stokes_v", "velocity"):
            left, right = getattr(a, field), getattr(b, field)
            np.testing.assert_array_equal(left, right)
            np.testing.assert_array_equal(np.isfinite(left), np.isfinite(right))
            np.testing.assert_array_equal(np.ma.getmaskarray(left), np.ma.getmaskarray(right))
            values.append(left)
        values.extend([product.stokes.i, product.stokes.v, product.lhc.spectrum.samples, product.rhc.spectrum.samples])
        print(archive.name, workflow, policy, header["FREQ"], [len(r.order) for r in workspace.polarizations.values()],
              [r.factor for r in workspace.polarizations.values()])
    return values


if __name__ == "__main__":
    import os
    with TemporaryDirectory() as work:
        home = Path(work)
        astronomy = home / "astronomy"
        manifest = json.loads((SALSA / "tests/reference/ssddr/manifest.json").read_bytes())
        setup_astronomy(astronomy, SALSA, Path(os.environ["DE430"]).resolve(), manifest)
        initialize_astronomy(iers_a=astronomy / "finals2000A.all", iers_b=astronomy / "eopc04.1962-now",
                             ut1_iers_b=astronomy / "bundled-eopc04.1962-now", leap_seconds=astronomy / "Leap_Second.dat",
                             de430=astronomy / "de430.bsp")
        tables = CalibrationCache(Path.home() / ".cache/ssddr-online/calibration").available("CALTAB_M")
        assert tables, "Provide the existing offline CALTAB_M snapshot"
        synthetic_x(home)
        for archive in (G32, G111):
            bounded, native, exact = [compare(home / (archive.stem + policy), archive, policy, tables)
                                      for policy in POLICIES]
            for a, b in zip(bounded, exact, strict=True):
                np.testing.assert_array_equal(a, b)
