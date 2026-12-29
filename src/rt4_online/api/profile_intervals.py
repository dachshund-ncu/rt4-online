"""One bounded, revision-owned RT4B batch for an explicitly selected profile."""

from contextlib import contextmanager
from hashlib import blake2b
from math import isfinite
import re
from threading import Event, Lock

import numpy as np
from ncu_salsa_rt4.profile_uncertainty import (
    ANALYTIC,
    PERTURB,
    LEVELS,
    profile_uncertainty,
)

from ..datasets import ViewerError
from .analysis import PROFILE_FIELDS, native_interval
from .services import SAMPLE_ARRAYS, physical_series

FIELDS = (
    "mjd",
    "value",
    "lower",
    "upper",
    "sigma",
    "area",
    "area_error",
    "root1",
    "root2",
    "detections",
    "valid",
    "missing_left",
    "missing_right",
    "invalid_samples",
    "reversals",
    "retention",
    "adjacent",
    "modal_velocity",
    "rms",
    "peak_size",
    "set_size",
)
SPARSE = ("peak_channel", "peak_count")
META = ("status", "effective", "reason", "provenance", "fieller")


class ProfileJobs:
    """Only live batches of a single signed workspace revision."""

    def __init__(self):
        self.lock = Lock()
        self.active = {}
        self.retired = False

    @contextmanager
    def batch(self, job):
        # Older clients omit the token. Revision retirement still cancels them.
        key = job if job is not None else object()
        stopped = Event()
        with self.lock:
            if self.retired or key in self.active:
                raise ViewerError("stale_interval", "Reopen the profile and retry.", 409)
            self.active[key] = stopped
        try:
            yield stopped
        finally:
            with self.lock:
                del self.active[key]

    def cancel(self, key):
        with self.lock:
            if key in self.active:
                self.active[key].set()

    def retire(self):
        with self.lock:
            self.retired = True
            for stopped in self.active.values():
                stopped.set()


def request_options(args, count, width):
    keys = {
        "first",
        "last",
        "velocity_min",
        "velocity_max",
        "profile",
        "interval",
        "method",
        "level",
        "seed",
        "draws",
        "integration_model",
    }

    def invalid():
        raise ViewerError(
            "invalid_interval",
            "Choose one native profile and valid experimental settings.",
            400,
        )

    if "job" in args and not re.fullmatch("[0-9a-f]{32}", args["job"]):
        invalid()
    if set(args) - {"job"} != keys or any(len(args.getlist(key)) != 1 for key in args):
        invalid()
    try:
        pol, parameter, method = args["profile"], args["interval"], args["method"]
        lower, upper, level = (
            float(args[key]) for key in ("velocity_min", "velocity_max", "level")
        )
        seed, draws = int(args["seed"]), int(args["draws"])
    except (ValueError, OverflowError):
        invalid()
    if (
        pol not in SAMPLE_ARRAYS
        or parameter not in PROFILE_FIELDS
        or method not in (ANALYTIC, PERTURB)
        or level not in LEVELS
        or not 0 <= seed <= 2147483647
        or not isfinite(lower)
        or not isfinite(upper)
        or lower > upper
        or (method == ANALYTIC and (draws or parameter != PROFILE_FIELDS[0]))
        or (method == PERTURB and draws not in (256, 512, 1000, 2000, 5000, 10000))
        or count > (512 if not draws else max(1, min(64, 32000 // draws)))
    ):
        invalid()
    # Arrays for one SALSA tile, retained summaries, variable-length channel labels and wire copy.
    memory = (
        128 * (width + min(draws * width, 131072))
        + 128 * draws
        + count * (4096 + 64 * min(width, draws))
    )
    return memory, dict(
        pol=pol,
        parameter=parameter,
        method=method,
        level=level,
        seed=seed,
        draws=draws,
        lower=lower,
        upper=upper,
    )


def intervals(
    dataset,
    start,
    stop,
    *,
    pol,
    parameter,
    method,
    level,
    seed,
    draws,
    lower,
    upper,
    model,
    cancelled=None,
):
    def checkpoint(*_):
        if cancelled and cancelled():
            raise ViewerError("interval_cancelled", "Profile calculation cancelled.", 409)

    rows, _ = physical_series(dataset, start, stop)
    ids = list(dataset.observation_ids[start:stop])
    output = dict(
        observation_ids=ids,
        polarization=pol,
        parameter=parameter,
        method=method,
        level=level,
        seed=seed,
        draws=draws,
        velocity_bounds=[lower, upper],
        unit="km/s",
        requested=model,
        signal="observed",
        condition="detection_and_validity" if draws else "gaussian_moments",
        **dataset.noise_provenance(),
    )
    output.update({name: np.full(len(rows), np.nan) for name in FIELDS})
    output.update({name: ["unavailable"] * len(rows) for name in META})
    output["peak_size"].fill(0)
    output["set_size"].fill(0)
    channels = []
    counts = []
    for i, s in enumerate(rows):
        checkpoint()
        axis = s.velocity_table
        a, b = native_interval(axis, lower, upper)
        output["mjd"][i] = s.mjd
        if a == b:
            continue
        field = SAMPLE_ARRAYS[pol]
        y = getattr(s, field)
        indices = np.arange(a, b)
        # Admission UUIDs change on reload. Bind the stream to the native record instead.
        identity = blake2b(digest_size=16)
        identity.update(str(s.fits_original_fname).encode())
        for data in ([s.mjd], axis, y):
            identity.update(np.asarray(data, dtype="<f8").tobytes())
        result = profile_uncertainty(
            axis[a:b],
            y[a:b],
            dataset.desktop_noise(s, field),
            pol,
            observation_id=identity.hexdigest(),
            method=method,
            model=model,
            provenance=s.taper_provenance,
            deterministic=(indices < s.zeroed_edges)
            | (indices >= len(axis) - s.zeroed_edges),
            seed=seed,
            draws=draws,
            level=level,
            noise_estimator=dataset.noise_estimator,
            progress=checkpoint if cancelled else None,
        )
        target = (result.centroid, result.fwhm, result.peak)[
            PROFILE_FIELDS.index(parameter)
        ]
        stats = result.analytical
        roots = [v for pair in stats.sets for v in pair if isfinite(v)]
        mode = result.modal_peak_index
        histogram = ()
        if parameter == "peak_velocity":
            # SALSA returns ties in ascending velocity order. Rank once for the sparse transport.
            histogram = sorted(result.probabilities, key=lambda entry: -entry[1])
            for j, probability in histogram:
                channels.append(a + j + 1)
                counts.append(round(probability * result.detections))
        for key, value in zip(
            FIELDS[1:],
            (
                target.value,
                target.lower,
                target.upper,
                target.sigma,
                stats.area,
                stats.area_error,
                *(roots + [np.nan, np.nan])[:2],
                result.detections,
                target.valid,
                result.missing_left,
                result.missing_right,
                result.invalid_samples,
                result.reversed_area,
                result.retention,
                result.adjacent,
                np.nan if mode is None else axis[a + mode],
                result.rms,
                len(histogram),
                len(result.peak_set)
                if histogram and target.valid >= 32 and isfinite(target.value)
                else 0,
            ),
            strict=True,
        ):
            output[key][i] = value
        kind = stats.kind
        if kind == "ray":
            kind = "left_ray" if not isfinite(stats.sets[0][0]) else "right_ray"
        for key, value in zip(
            META,
            (
                kind if target.status == "ray" else target.status,
                result.model.effective,
                result.model.reason,
                result.model.provenance,
                kind,
            ),
            strict=True,
        ):
            output[key][i] = value
    # RT4B arrays are nonempty. The zero sentinel is outside one-based channel space.
    output["peak_channel"] = np.asarray(channels or [0], float)
    output["peak_count"] = np.asarray(counts or [0], float)
    checkpoint()
    return output
