"""Adapt collected light-curve snapshots to the pinned SALSA time-series API."""

from dataclasses import asdict, dataclass, field
from math import isfinite
from threading import Lock
from uuid import uuid4

import numpy as np
from ncu_salsa_rt4.time_series_analysis import (
    TimeSeries, TimeSeriesSelection, generalized_lomb_scargle,
    make_frequency_grid, phase_fold, prepare_time_series, suggested_periods,
)

from ..datasets import ViewerError
from .analysis import (integration_model, PHYSICAL_INTEGRATION, PROFILE_FIELDS, epoch_slice,
                       integrated_unit, native_interval, profile_method, propagated_errors)
from .services import POLARIZATIONS, physical_series
from .units import series_units, unit_contract


def number(value, message):
    if type(value) not in (int, float):
        raise ViewerError("invalid_periodicity", message, 400)
    try:
        value = float(value)
    except OverflowError:
        raise ViewerError("invalid_periodicity", message, 400) from None
    if not isfinite(value):
        raise ViewerError("invalid_periodicity", message, 400)
    return value


def scalar_array(values, size):
    message = "Provide one numeric or unavailable value per observation in the collected trace."
    if not isinstance(values, list) or len(values) != size:
        raise ViewerError("invalid_periodicity", message, 400)
    return np.fromiter((np.nan if value is None else number(value, message) for value in values),
                       dtype=np.float64, count=size)


@dataclass(frozen=True)
class TraceSnapshot:
    source: TimeSeries
    observation_ids: tuple[str, ...]
    provenance: dict


def trace_snapshot(dataset, body):
    """Use the submitted scalar samples and RMS, checking membership against the revision."""
    model = integration_model(body)
    operation = body.get("source_type")
    integral = operation == "velocity_integral"
    profile = operation in PROFILE_FIELDS
    ranged = integral or profile
    start, stop = 0, len(dataset.observation_ids)
    if ranged:
        interval = body.get("observation_range")
        if (not isinstance(interval, dict) or set(interval) != {"first", "last"} or
                not all(isinstance(value, str) for value in interval.values())):
            raise ViewerError("invalid_periodicity", "Specify the profile or integrated trace's observation range.", 400)
        start, stop = epoch_slice(dataset, interval["first"], interval["last"])
    elif "observation_range" in body:
        raise ViewerError("invalid_periodicity", "Only profiles and integrated traces support observation subsets.", 400)
    ids = dataset.observation_ids[start:stop]
    if body.get("observation_ids") != list(ids):
        raise ViewerError("invalid_periodicity", "The trace observations differ from this dataset revision.", 400)
    spectra, warnings = physical_series(dataset, start, stop)
    times = scalar_array(body.get("mjd"), len(ids))
    if not np.array_equal(times, [spectrum.mjd for spectrum in spectra]):
        raise ViewerError("invalid_periodicity", "The trace times differ from this dataset revision.", 400)
    label, pol = body.get("label"), body.get("polarization")
    if not isinstance(label, str) or not 1 <= len(label) <= 512 or not label.isprintable() or pol not in POLARIZATIONS:
        raise ViewerError("invalid_periodicity", "Provide a collected trace label and polarization.", 400)
    selection = body.get("velocity_selection")
    if not isinstance(selection, dict) or set(selection) not in ({"velocity"}, {"velocity_min", "velocity_max"}):
        raise ViewerError("invalid_periodicity", "Provide the collected trace's radio velocity selection.", 400)
    selection = {key: number(value, "Trace velocities must be finite.") for key, value in selection.items()}
    single = "velocity" in selection
    # Older clients only submitted full-series single velocities and means.
    expected = "single_velocity" if single else "velocity_average"
    if "source_type" not in body:
        operation = expected
    elif operation != expected and not (ranged and not single):
        raise ViewerError("invalid_periodicity", "The operation and velocity selection disagree.", 400)
    if not single and selection["velocity_min"] > selection["velocity_max"]:
        raise ViewerError("invalid_periodicity", "Trace velocity bounds must be ordered.", 400)
    amplitude = unit_contract(series_units(spectra))
    unit = "km/s" if profile else integrated_unit(amplitude) if integral else amplitude["unit"]
    if (integral and "unit" not in body) or body.get("unit") != unit:
        raise ViewerError("invalid_periodicity", "The trace unit differs from this dataset revision.", 400)
    values = scalar_array(body.get("amplitude"), len(ids))
    errors = scalar_array(body.get("rms"), len(ids))
    if profile and (np.isfinite(errors).any() or body.get("weighted") or body.get("calibration")):
        raise ViewerError("invalid_periodicity", "Profile diagnostics require unavailable errors and unweighted analysis.", 400)
    policy = {"uncertainty_propagation": "legacy stored trace errors"}
    if ranged:
        spans = []
        for i, spectrum in enumerate(spectra):
            first, end = native_interval(spectrum.velocity_table, selection["velocity_min"], selection["velocity_max"])
            spans.append(slice(first, end))
            if profile:
                if not isfinite(values[i]):
                    continue
                required = {"peak_velocity": 1, "velocity_centroid": 2, "fwhm": 3}[operation]
                axis = spectrum.velocity_table[first:end]
                if (len(axis) < required or
                    operation == "peak_velocity" and values[i] not in axis or
                    operation == "fwhm" and not 0 <= values[i] <= abs(axis[-1] - axis[0])):
                    raise ViewerError("invalid_periodicity", "Profile measurement outside native coverage.", 400)
            elif end - first < 2 and (isfinite(values[i]) or isfinite(errors[i])):
                raise ViewerError("invalid_periodicity", "An integral and its uncertainty must be unavailable "
                                  "where fewer than two native channel centers were selected.", 400)
    if integral and "integration_model" in body:
        # Validate a model claim against the admitted revision without recomputing flux.
        policy = propagated_errors(dataset, spectra, values[:, None], spans.__getitem__,
                                   model, False, pol_only=pol)
        expected = policy.pop("rms")[pol]
        if not np.allclose(expected, errors, rtol=2e-12, atol=0, equal_nan=True):
            raise ViewerError("invalid_periodicity", "Trace errors differ from the selected integration model.", 400)
    source = TimeSeries.from_arrays(times, values, errors, polarization=pol, unit=unit,
                                    label=label, uncertainty_model="unavailable" if profile else "stored_trace_rms")
    return TraceSnapshot(source, ids, {
        "curve_label": label, "polarization": pol, "amplitude_unit": unit,
        "unit_warnings": warnings,
        "source_type": operation, "velocity_selection": selection,
        **({**PHYSICAL_INTEGRATION, **policy, "observation_range": interval, "first_epoch": start + 1,
            "last_epoch": stop, "spectral_amplitude_unit": amplitude, "integrated_unit": unit} if integral else {}),
        "velocity_unit": "km/s", "velocity_convention": "radio LSRK", "time_scale": "UTC MJD",
        "uncertainty_model": source.uncertainty_model,
        **({"observation_range": interval, "first_epoch": start + 1, "last_epoch": stop,
            "velocity_bounds_convention": PHYSICAL_INTEGRATION["velocity_bounds_convention"],
            "spectral_amplitude_unit": amplitude, "profile_method": profile_method(pol),
            **dataset.noise_provenance()}
           if profile else dataset.noise_provenance(salsa=single)),
    })


def prepare(source, *, weighted=True, calibration=False, fraction=.1):
    """Use the complete curve in stable source order and Desktop's admission rules."""
    finite = source.times[np.isfinite(source.times)]
    lower, upper = (float(finite.min()), float(finite.max())) if finite.size else (0., 0.)
    return prepare_time_series(source, TimeSeriesSelection(lower, upper, weighted, calibration, fraction))


def defaults(snapshot):
    try:
        prepared = prepare(snapshot.source, weighted=snapshot.provenance["source_type"] not in PROFILE_FIELDS)
        bounds = suggested_periods(prepared)
    except ValueError:
        # Desktop retains these editable initial values when its recommendation is unavailable.
        bounds = (1., 100.)
    return {"minimum_period_days": bounds[0], "maximum_period_days": bounds[1], "samples_per_peak": 5}


def search_grid(snapshot, options):
    weighted, calibration = options.get("weighted"), options.get("calibration")
    if type(weighted) is not bool or type(calibration) is not bool:
        raise ViewerError("invalid_periodicity", "Choose weighting and whether to include relative calibration.", 400)
    if snapshot.provenance["source_type"] in PROFILE_FIELDS and (weighted or calibration):
        raise ViewerError("invalid_periodicity", "Profile measurements have no weighting or relative calibration.", 400)
    fraction = number(options.get("calibration_fraction"), "Calibration uncertainty must be finite and nonnegative.")
    low = number(options.get("minimum_period_days"), "Enter a finite minimum period in days.")
    high = number(options.get("maximum_period_days"), "Enter a finite maximum period in days.")
    density = number(options.get("samples_per_peak"), "Enter a finite positive samples-per-peak value.")
    try:
        prepared = prepare(snapshot.source, weighted=weighted, calibration=calibration, fraction=fraction)
        grid = make_frequency_grid(prepared, low, high, density)
        if not isfinite(1 / grid.minimum):
            raise ValueError("The maximum period exceeds double precision.")
    except (ValueError, OverflowError) as error:
        raise ViewerError("invalid_periodicity", str(error), 400) from None
    return prepared, grid


def search_data(snapshot, prepared, grid, search_id, options):
    try:
        result = generalized_lomb_scargle(prepared, grid, max_peaks=50)
    except ValueError as error:
        raise ViewerError("period_search_failed", str(error)) from None
    return {
        "observation_ids": list(snapshot.observation_ids), "search_id": search_id,
        "provenance": snapshot.provenance, "normalization": result.normalization, "fap_method": result.fap_method,
        "settings": asdict(prepared.selection), "statistics": asdict(prepared.statistics),
        "grid": {"minimum_frequency_day^-1": grid.minimum, "maximum_frequency_day^-1": grid.maximum,
                 "frequency_step_day^-1": grid.step, "frequency_count": grid.count,
                 **{key: options[key] for key in ("minimum_period_days", "maximum_period_days", "samples_per_peak")}},
        "phase_anchor_mjd": prepared.origin,
        "peaks": [{**asdict(peak), "fap": peak.fap if isfinite(peak.fap) else None} for peak in result.peaks],
        "rejected": [{"source_index": row.source_index, "reason": row.reason, "duplicate_of": row.duplicate_of}
                     for row in prepared.rejected],
        "frequency": result.frequencies, "period": 1 / result.frequencies, "power": result.power, "fap": result.fap,
        "ordinary_window": result.window.ordinary, "weighted_window": result.window.weighted,
        "used_index": prepared.source_indices, "effective_uncertainty": prepared.effective_uncertainties,
        "weight": prepared.weights,
    }


def normalize_cycles(prepared, period, anchor):
    """Return one row per admitted sample, in SALSA source_indices order."""
    if not isfinite(period) or period <= 0 or not isfinite(anchor):
        raise ValueError("Invalid period or cycle anchor MJD.")
    times, values = prepared.times, prepared.amplitudes
    with np.errstate(over="ignore", invalid="ignore"):
        q = (times - anchor) / period
        if not np.isfinite(q).all() or (np.abs(q) > 1e12).any() or not np.isfinite(values).all():
            raise ValueError("Invalid prepared sample or cycle offset beyond 1e12 cycles.")
        cycles = np.floor(q).astype(np.int64)
        # Resolve rounded quotients against represented half-open MJD edges.
        left, right = anchor + cycles * period, anchor + (cycles + 1) * period
        cycles[(left < right) & (times < left)] -= 1
        cycles[(left < right) & (times >= right)] += 1

    # Compact sparse labels only for accumulation. Never allocate the gaps.
    slots = {}
    indices = np.fromiter((slots.setdefault(k, len(slots)) for k in cycles), dtype=np.intp, count=len(times))
    counts = np.bincount(indices)
    minima = np.full(len(slots), np.inf)
    maxima = np.full(len(slots), -np.inf)
    np.minimum.at(minima, indices, values)
    np.maximum.at(maxima, indices, values)
    low, high = minima[indices], maxima[indices]
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        ranges = high - low
        scale = np.where(np.isfinite(ranges), 1., .5)
        span = high * scale - low * scale
        valid = span > 0
        normalized = np.where(valid, (values * scale - low * scale) / span, np.nan)

        def uncertainty(errors):
            scaled = errors * scale / span
            return np.where(valid & np.isfinite(scaled) & (scaled >= 0), scaled, np.nan)

        return {
            "cycle_summary": {
                "represented": len(slots), "normalized": int(np.count_nonzero(maxima > minima)),
                "singleton": int(np.count_nonzero(counts == 1)),
                "constant": int(np.count_nonzero((counts > 1) & (minima == maxima))),
                "observations": int(np.count_nonzero(valid)),
            },
            "cycle_index": cycles, "cycle_min": low, "cycle_max": high,
            "cycle_range": ranges, "cycle_count": counts[indices],
            "normalized_value": normalized,
            "normalized_stored_uncertainty": uncertainty(prepared.input_uncertainties),
            "normalized_effective_uncertainty": uncertainty(prepared.effective_uncertainties),
        }


def fold_data(snapshot, prepared, options):
    period = number(options.get("period_days"), "Enter a finite positive period in days.")
    anchor = number(options.get("phase_anchor_mjd"), "Enter a finite UTC MJD phase anchor.")
    offset = number(options.get("phase_offset"), "Enter a finite phase offset in cycles.")
    if not 0 <= offset <= 1:
        raise ViewerError("invalid_periodicity", "Choose a phase offset from zero to one cycle.", 400)
    normalize = options.get("normalize_each_cycle", False)
    if type(normalize) is not bool:
        raise ViewerError("invalid_periodicity", "Cycle normalization must be a boolean.", 400)
    reference = anchor + offset * period
    try:
        folded = phase_fold(prepared, period, reference)
        extra = normalize_cycles(prepared, period, anchor) if normalize else {}
    except ValueError as error:
        raise ViewerError("invalid_phase_fold", str(error), 400) from None
    return {"observation_ids": list(snapshot.observation_ids), "search_id": options["search_id"],
            "period_days": period, "phase_anchor_mjd": anchor, "phase_offset": offset,
            "phase_reference_mjd": reference, "phase": folded.phases, **extra}


# One active snapshot and prepared search per owning revision. Full trial arrays
# are returned to the browser and are not retained by the server.
@dataclass
class PeriodicityWorkspace:
    lock: Lock = field(default_factory=Lock)
    opening: str | None = None
    snapshot_id: str | None = None
    snapshot: TraceSnapshot | None = None
    pending: str | None = None
    search: tuple | None = None

    def begin_snapshot(self):
        with self.lock:
            self.opening = uuid4().hex
            return self.opening

    def replace(self, snapshot_id, snapshot):
        with self.lock:
            if snapshot_id != self.opening:
                raise ViewerError("periodicity_superseded", "This trace snapshot was superseded.", 409)
            self.snapshot_id, self.snapshot = snapshot_id, snapshot
            self.opening = None
            self.pending = self.search = None

    def close(self, snapshot_id):
        with self.lock:
            if self.snapshot_id == snapshot_id:
                self.snapshot_id = self.snapshot = self.pending = self.search = None

    def begin_search(self, snapshot_id):
        with self.lock:
            if snapshot_id != self.snapshot_id:
                raise ViewerError("periodicity_not_found", "This periodicity snapshot has closed.", 404)
            self.pending = uuid4().hex
            return self.snapshot, self.pending

    def publish(self, search_id, prepared):
        with self.lock:
            if search_id != self.pending:
                raise ViewerError("periodicity_superseded", "This period search was superseded.", 409)
            self.search = search_id, prepared

    def for_fold(self, snapshot_id, search_id):
        with self.lock:
            if snapshot_id != self.snapshot_id or not self.search or search_id != self.search[0]:
                raise ViewerError("periodicity_not_found", "This period search is no longer available.", 404)
            return self.snapshot, self.search[1]
