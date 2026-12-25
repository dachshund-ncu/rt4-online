"""Generate deterministic fingerprints for diffing across the two runtime trees."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from ncu_salsa_rt4 import SpectralDataset
from ncu_salsa_rt4.noise import LEGACY_DESKTOP_RMS, POOLED_NOISE
from rt4_online import create_app
from rt4_online.api.analysis import physical_integration
from rt4_online.api.exports import profile_table
from rt4_online.api.services import SAMPLE_ARRAYS
from rt4_online.datasets import load_dataset


def compare(files, estimator, bounds):
    ledger = create_app().extensions["resources"]
    with ledger.begin("load") as ticket:
        dataset = load_dataset(files, reservation=ticket, noise_estimator=estimator)
    n = len(files)
    assert len(set(dataset.observation_ids)) == len(dataset._spectra) == n
    hashes = defaultdict(sha256)
    axes = set()
    invalid = Counter()
    widths = Counter()
    timestamps = Counter()

    def update(key, value):
        hashes[key].update((repr(value) + "\n").encode())

    def array(key, value):
        a = np.asarray(value)
        update(key, (a.dtype.str, a.shape))
        hashes[key].update(a.tobytes())
        mask = ~np.isfinite(a)
        hashes[key + "_mask"].update(mask.tobytes())
        invalid[key] += int(mask.sum())

    for oid, s in zip(dataset.observation_ids, dataset._spectra, strict=True):
        assert dataset.spectrum(oid) is s
        timestamps[s.mjd] += 1
        update("identity", (s.fits_original_fname, s.isotime, s.sourcename))
        update("metadata", (s._header_cards, s.get_header_data(), s.viewer_properties, s.unit_diagnostics,
                            s._rest_frequency_hz, s._polarization_grid_mismatches, s.tsys))
        array("mjd", s.mjd)
        axes.add(sha256(s.velocity_table.tobytes()).digest())
        widths[len(s.velocity_table)] += 1
        assert np.all(np.diff(s.velocity_table) > 0)
        array("velocity", s.velocity_table)
        for pol, field in SAMPLE_ARRAYS.items():
            array(pol, getattr(s, field))
            update("desktop_noise", dataset.desktop_noise(s, field))
        array("rms", (s.rmsIhc, s.rmsVhc, s.rmsLhc, s.rmsRhc))
    assert list(timestamps) == sorted(timestamps)
    for pol in SAMPLE_ARRAYS:
        result = physical_integration(dataset, 0, n, *bounds, profile=pol)
        for key in ("profile", "amplitude", "rms"):
            for name, row in result[key].items():
                array(key + "_" + name, row)
        for key in ("channel_count", "velocity_start", "velocity_end"):
            array(key, result[key])
        # Normalize only fresh random IDs, after checking the actual associations.
        assert result["observation_ids"] == list(dataset.observation_ids)
        result["observation_ids"] = list(range(n))
        for operation in result["profile"]:
            update("exports", profile_table(dataset, 0, n, result, operation, "csv", ",", True))
    if estimator == POOLED_NOISE:
        flag = files[0].parent / "flagged_obs.dat"
        native = SpectralDataset.from_fits(files, flag_file=flag if flag.exists() else None)
        assert len(native) + len(native.excluded) == n
        update("excluded", [(r.input_index, r.filename) for r in native.excluded])
        by_name = {s.fits_original_fname: s for s in dataset._spectra}
        for r in native:
            s = by_name[r.identity.filename]
            update("native", (r.identity.input_index, r.identity.filename, r.metadata, r.rms))
            assert r.metadata.mjd == s.mjd
            for x, y in zip([r.velocity, r.stokes_i, r.stokes_v, r.lhc, r.rhc],
                            [s.velocity_table, s.i_tab, s.v_tab, s.lhc_tab, s.rhc_tab], strict=True):
                assert x.dtype == y.dtype and x.shape == y.shape and x.tobytes() == y.tobytes()
    print(json.dumps(dict(estimator=estimator, n=n, widths=widths, samples=dataset.sample_count,
                          axes=len(axes), mjds=len(timestamps), bounds=bounds,
                          exclusions=len(native.excluded) if estimator == POOLED_NOISE else None,
                          selected=Counter(map(int, result["channel_count"])), invalid=invalid,
                          hashes={k: v.hexdigest() for k, v in hashes.items()}), sort_keys=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--bounds", type=float, nargs=2, default=(-8., 3.))
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    for estimator in (POOLED_NOISE, LEGACY_DESKTOP_RMS):
        compare(sorted(args.folder.glob("*.fits"))[:args.limit], estimator, args.bounds)
