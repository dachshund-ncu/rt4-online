"""Read-only RT4-044 comparison of physical integration, collection export and native data."""

import argparse
from collections import Counter
from csv import DictReader
from hashlib import sha256
from io import StringIO
from pathlib import Path

from ncu_salsa_rt4 import FitsSpectrum
from ncu_salsa_rt4.noise import desktop_noise
import numpy as np

from rt4_online import create_app
from rt4_online.api.services import SAMPLE_ARRAYS
from science_response import decode
from test_analysis import bounds, manifest


def verify(paths):
    before = [sha256(p.read_bytes()).digest() for p in paths]
    client = create_app(paths, {"TESTING": True}).test_client()
    data = manifest(client)
    selected = data["observations"][1:-1]
    by_name = {p.name: p for p in paths}
    spectra = [FitsSpectrum(str(by_name[row["filename"]])) for row in selected]
    grids = Counter(s.velocity_table.tobytes() for s in spectra)
    print(len(paths), "inputs,", len(spectra), "selected,", len(grids), "native grids with",
          sorted(grids.values(), reverse=True), "epochs,", spectra[0].mjd, "to", spectra[-1].mjd)
    for lower, upper in [(-4.25, -3.9), (-2.7, -2.25), (-8., 3.)]:
        query = dict(bounds(data, 1, len(paths) - 2), velocity_min=lower, velocity_max=upper)
        with client.get(data["integration_url"], query_string=query) as response:
            result = decode(response)["data"]
        assert result["observation_ids"] == [o["id"] for o in selected]
        for fmt in ("txt", "csv"):
            options = dict(selection=[query], format=fmt, include_iso=True)
            with client.post(data["export_urls"]["physical-integrated"], json=options) as response:
                assert response.status_code == 200
                diagnostic = response.data
            options["selection"] = [dict(query, source_type="velocity_integral")]
            with client.post(data["export_urls"]["physical-light"], json=options) as response:
                assert response.status_code == 200 and response.data == diagnostic
            if fmt == "csv":
                rows = list(DictReader(StringIO(diagnostic.decode())))
        flux_delta, noise_delta = [], []
        missing = 0
        for i, (row, spectrum) in enumerate(zip(rows, spectra, strict=True)):
            assert row["observation_id"] == result["observation_ids"][i]
            assert float(row["MJD_UTC"]) == result["mjd"][i] == spectrum.mjd
            v = spectrum.velocity_table
            mask = (v >= lower) & (v <= upper)
            centers = v[mask]
            assert int(row["native_channel_count"]) == len(centers) == result["channel_count"][i]
            if len(centers):
                assert float(row["sampled_min_km_s"]) == centers[0]
                assert float(row["sampled_max_km_s"]) == centers[-1]
            for pol, field in SAMPLE_ARRAYS.items():
                value, error = result["amplitude"][pol][i], result["rms"][pol][i]
                np.testing.assert_equal(float(row[pol]), value)
                np.testing.assert_equal(float(row[pol + "_error"]), error)
                if not np.isfinite(value):
                    missing += 1
                    continue
                samples = getattr(spectrum, field)
                # Independent Float64 quadrature weights for the reference comparison.
                weights = np.gradient(centers)
                weights[[0, -1]] *= .5
                values = samples[mask].astype(float)
                reference = weights @ values
                uncertainty = np.linalg.norm(weights) * desktop_noise(samples)
                flux_delta.append(abs(value - reference))
                noise_delta.append(abs(error - uncertainty))
                assert flux_delta[-1] <= 2 * np.finfo(samples.dtype).eps * (weights @ abs(values))
                np.testing.assert_allclose(error, uncertainty, rtol=2e-15)
        print((lower, upper), "native counts", sorted(set(map(int, result["channel_count"]))),
              "missing polarization values", missing, "maximum absolute differences",
              max(flux_delta, default=None), max(noise_delta, default=None))
    assert before == [sha256(p.read_bytes()).digest() for p in paths]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    verify(sorted(parser.parse_args().directory.glob("*.fits")))
