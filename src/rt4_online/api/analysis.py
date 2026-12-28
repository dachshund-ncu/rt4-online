"""Range-based scientific workflows over the admitted SALSA spectra."""

from functools import lru_cache
from math import hypot, isfinite

from ncu_salsa_rt4 import SpectralGridError
from ncu_salsa_rt4.integration_noise import IntegrationModel, noise_factors, select_model
from ncu_salsa_rt4.dataset import SpectralDataset
from ncu_salsa_rt4.observation import ObservationIdentity
from ncu_salsa_rt4.spectral_analysis import VelocityInterval, average_over_velocity
import numpy as np

from ..datasets import ViewerError
from .services import (POLARIZATIONS, SAMPLE_ARRAYS, TIME, velocity_metadata, observation, physical_series,
                       series)
from .units import series_units, unit_contract, unit_warnings


def epoch_slice(dataset, first, last):
    if not first or not last:
        raise ViewerError("invalid_epochs", "Specify the first and last observation IDs.", 400)
    start = dataset.observation_index(first)
    stop = dataset.observation_index(last) + 1
    if start >= stop:
        raise ViewerError("invalid_epochs", "The first epoch must precede or equal the last epoch.", 400)
    return start, stop


def epoch_range(dataset, start, stop):
    return {
        "first": observation(dataset, dataset.observation_ids[start]),
        "last": observation(dataset, dataset.observation_ids[stop - 1]),
        "first_epoch": start + 1, "last_epoch": stop,
    }


def average_estimate(width, count):
    # SALSA retains all observations and constructs a typed stack for one polarization at a time.
    return width * (8 * count + 128) + count * 512


def averaged_spectrum(dataset, start, stop):
    cube, warnings = series(dataset, start, stop)
    try:
        frame = cube.get_mean_spectrum()
    except SpectralGridError:
        raise ViewerError("incompatible_grid", "Averaging requires compatible FITS spectral grids. Select compatible epochs.") from None
    count = stop - start
    errors = {}
    for pol in POLARIZATIONS:
        values = [dataset.desktop_noise(spectrum, SAMPLE_ARRAYS[pol]) for spectrum in cube.spectra]
        if all(value is not None and isfinite(value) for value in values):
            error = hypot(*(value / count for value in values))
        else:
            error = np.nan
        errors[pol] = np.asarray([error], dtype=np.float64)
    return {
        "operation": "mean spectrum",
        "epoch_range": epoch_range(dataset, start, stop),
        "observation_ids": list(dataset.observation_ids[start:stop]),
        "weighting": "equal observation weights",
        **dataset.noise_provenance(),
        "uncertainty_propagation": "independent observation noise propagated through the mean",
        "velocity": frame["Velocity"].to_numpy(),
        "amplitude": {pol: frame[pol].to_numpy() for pol in POLARIZATIONS},
        "rms": errors,
        "amplitude_unit": unit_contract(cube.unit_diagnostics),
        "warnings": warnings,
        "axes": {"velocity": velocity_metadata(cube.spectra)},
    }


def rms_columns(dataset, spectra):
    return {
        pol: np.fromiter((dataset.desktop_noise(spectrum, field) for spectrum in spectra),
                         dtype=np.float64, count=len(spectra))
        for pol, field in SAMPLE_ARRAYS.items()
    }


def velocity_average_estimate(width, count):
    # SALSA snapshots one native spectrum at a time. The result retains only per-epoch values.
    return width * 96 + count * 896


def velocity_average(dataset, lower, upper):
    if lower is None or upper is None or not isfinite(lower) or not isfinite(upper) or lower > upper:
        raise ViewerError("invalid_velocity_interval", "Enter finite From and To velocities with From at or below To.", 400)
    requested = VelocityInterval(lower, upper)
    spectra, warnings = physical_series(dataset)
    count = len(spectra)
    amplitude = {pol: np.full(count, np.nan) for pol in POLARIZATIONS}
    rms = {pol: np.full(count, np.nan) for pol in POLARIZATIONS}
    start = np.full(count, np.nan)
    end = np.full(count, np.nan)
    channels = np.zeros(count, dtype=np.float64)
    coverage = ["unavailable"] * count
    for index, spectrum in enumerate(spectra):
        identity = ObservationIdentity(dataset.observation_ids[index], index, spectrum.fits_original_fname)
        record = spectrum.to_record(identity=identity)
        row, = average_over_velocity(SpectralDataset((record,)), requested).rows
        selected = row.selected
        if not selected.count:
            continue
        coverage[index] = selected.coverage.value
        start[index], end[index], channels[index] = selected.minimum, selected.maximum, selected.count
        for (pol, field), value in zip(SAMPLE_ARRAYS.items(), row.flux):
            amplitude[pol][index] = value
            rms[pol][index] = dataset.desktop_noise(spectrum, field)
    return {
        "operation": "average over velocity",
        "axes": {"time": TIME, "velocity": velocity_metadata(spectra, native=True)},
        "amplitude_unit": unit_contract(series_units(spectra)),
        "observation_ids": list(dataset.observation_ids),
        "mjd": np.asarray([s.mjd for s in spectra], dtype=np.float64),
        "warnings": warnings,
        "velocity_bounds": [lower, upper],
        "velocity_bounds_convention": "inclusive native channel centers",
        "velocity_start": start,
        "velocity_end": end,
        "channel_count": channels, "coverage": coverage,
        "weighting": "equal native channel weights",
        "rms_scope": "per_observation",
        "amplitude": amplitude,
        "rms": rms,
        **dataset.noise_provenance(),
    }


def diagnostic_estimate(count):
    # Include arrays and the JSON observation ID and unit directories.
    return count * 768


def diagnostic_data(dataset, start, stop):
    cube = dataset.cube(start, stop)
    spectra = cube.spectra
    amplitude = unit_contract(cube.unit_diagnostics)
    mixed = "status" in amplitude
    warnings = unit_warnings(spectra)
    temperature = np.fromiter((spectrum.tsys for spectrum in spectra), dtype=np.float64, count=len(spectra))
    temperature[~np.isfinite(temperature) | (temperature <= 0)] = np.nan
    return {
        "operation": "observation diagnostics",
        "epoch_range": epoch_range(dataset, start, stop),
        "observation_ids": list(dataset.observation_ids[start:stop]),
        "mjd": cube.get_mjd_array(),
        "rms": rms_columns(dataset, spectra),
        **dataset.noise_provenance(),
        "tsys": temperature,
        "tsys_method": "SALSA FITS system temperature from TSYS1/TSYS2 or TSYS",
        "amplitude_unit": amplitude,
        "mixed_units": mixed,
        "observation_units": [unit_contract(s.unit_diagnostics) for s in spectra] if mixed else None,
        "warnings": warnings,
        "axes": {"time": TIME, "tsys": {"unit": "K"}},
    }


def integration_estimate(width, count):
    # One spectrum's selected arrays and weights at a time, then the per-epoch result and provenance.
    return width * 240 + count * 2048


def trapezoid_noise_weight(axis):
    """Compatibility entry point used by the original RT4-068 experiment."""
    return noise_factors(np.abs(np.diff(np.asarray(axis, dtype=np.float64)))).independent


def integration_model(options):
    value = options.get("integration_model", "auto")
    if (not isinstance(value, str) or value not in tuple(IntegrationModel)
            or "declared" in options or "assumption" in options
            or (hasattr(options, "getlist") and len(options.getlist("integration_model")) > 1)):
        raise ViewerError("invalid_model", "Choose Auto, Independent or single-pass Hanning.", 400)
    return IntegrationModel(value)


def model_metadata(spectra, model):
    smoothing = [s.taper_provenance for s in spectra]
    policies = {}
    for mode in IntegrationModel:
        policies[mode.value] = {}
        for taper in set(smoothing):
            choice = select_model(mode, taper)
            policies[mode.value][taper] = dict(effective=choice.effective, reason=choice.reason)
    return dict(integration_model=model, smoothing=smoothing, model_choices=policies,
                uncertainty_propagation="RT4-068 per observation (see integration_model, smoothing and model_choices)")


def propagated_errors(dataset, spectra, areas, bounds, model, audit, *, pol_only=None):
    # Bounded per operation. Exact selected float64 bytes allow equal but
    # separately decoded grids to share both factors without tolerance grouping.
    @lru_cache(maxsize=16)
    def factors(raw, first, count, edges):
        return noise_factors(np.abs(np.diff(np.frombuffer(raw, np.float64))), first=first,
                             count=count, zeroed_edges=edges)

    fields = SAMPLE_ARRAYS if pol_only is None else {pol_only: SAMPLE_ARRAYS[pol_only]}
    channel = rms_columns(dataset, spectra) if pol_only is None else {
        pol_only: np.array([dataset.desktop_noise(s, fields[pol_only]) for s in spectra])}
    outputs = [{p: np.full(len(spectra), np.nan) for p in fields} for _ in range(3)]
    for i, spectrum in enumerate(spectra):
        span = bounds(i)
        if span.stop - span.start < 2:
            continue
        axis = spectrum.velocity_table
        geometry = factors(np.asarray(axis[span], np.float64).tobytes(), span.start, len(axis), spectrum.zeroed_edges)
        choice = select_model(model, spectrum.taper_provenance)
        for j, (pol, field) in enumerate(fields.items()):
            area = areas[i, j]
            enough = isfinite(area) or np.isfinite(getattr(spectrum, field)[span]).sum() >= 2
            errors = geometry.errors(channel[pol][i], area, choice, enough=enough)
            for column, value in zip(outputs, errors):
                column[pol][i] = value
    old, corrected, effective = outputs
    result = model_metadata(spectra, model)
    result["rms"] = effective
    if audit:
        result.update(independent=old, hanning=corrected, channel_rms=channel)
    return result


def integrated_light_curve(dataset, start, stop, lower, upper, *, model=IntegrationModel.AUTO, audit=False):
    if type(lower) is not int or type(upper) is not int or lower < 1 or upper < lower:
        raise ViewerError("invalid_integration", "Choose ordered one-based channel bounds.", 400)
    cube, warnings = series(dataset, start, stop)
    if upper > min(len(spectrum.velocity_table) for spectrum in cube.spectra):
        raise ViewerError("invalid_integration", "Integration bounds must exist in every selected observation.", 400)
    try:
        # The pinned integration API works on each native grid. Validate comparability first.
        cube._check_channel_compatibility("spectral integration")
    except SpectralGridError:
        raise ViewerError("incompatible_grid", "Integration requires compatible FITS spectral grids. Use Integrate velocity instead.") from None
    table = cube.get_integrated_flux_density(lower, upper)
    count = stop - start
    sampled_spans = np.empty((count, 2), dtype=np.float64)
    for index, spectrum in enumerate(cube.spectra):
        # Translate SALSA's inclusive one-based bounds to the corresponding NumPy slice.
        axis = spectrum.velocity_table[lower - 1:upper]
        sampled_spans[index] = axis[0], axis[-1]
    axis = cube.get_vel_array()
    amplitude = unit_contract(cube.unit_diagnostics)
    return {
        "operation": "spectral integration",
        "epoch_range": epoch_range(dataset, start, stop),
        "observation_ids": list(dataset.observation_ids[start:stop]),
        "channel_bounds": [lower, upper],
        "channel_bounds_convention": "inclusive one-based channel numbers",
        "sampled_channels": [lower, upper],
        "velocity_bounds": [float(axis[lower - 1]), float(axis[upper - 1])],
        "velocity_start": sampled_spans[:, 0],
        "velocity_end": sampled_spans[:, 1],
        "integration_method": "SALSA trapezoidal integration on each observation's native radio velocity grid",
        **dataset.noise_provenance(),
        "mjd": table[:, 0],
        "amplitude": {pol: table[:, i] for i, pol in enumerate(POLARIZATIONS, 1)},
        **propagated_errors(dataset, cube.spectra, table[:, 1:], lambda _: slice(lower-1, upper), model, audit),
        "amplitude_unit": amplitude,
        "integrated_unit": f'{amplitude["unit"]} km/s' if amplitude["unit"] else None,
        "warnings": warnings,
        "axes": {"time": TIME, "velocity": velocity_metadata(cube.spectra)},
    }


PHYSICAL_INTEGRATION = {
    "velocity_bounds_convention": "inclusive native channel centers",
    "integration_method": "SALSA trapezoidal integration on each observation's native radio velocity grid",
}


def integrated_unit(amplitude):
    return f'{amplitude["unit"]} km/s' if amplitude["unit"] else None


def native_interval(axis, lower, upper):
    """Half-open array indices of all channel centers in the closed velocity interval."""
    if len(axis) > 1 and axis[0] > axis[-1]:
        first, end = native_interval(axis[::-1], lower, upper)
        return len(axis) - end, len(axis) - first
    return int(np.searchsorted(axis, lower, side="left")), int(np.searchsorted(axis, upper, side="right"))


EMISSION_THRESHOLD_SIGMA = 5


def profile_method(polarization):
    return "signed_v" if polarization == "V" else f"native_positive_peak_ge_{EMISSION_THRESHOLD_SIGMA}sigma"


PROFILE_FIELDS = ("velocity_centroid", "fwhm", "peak_velocity")


def feature_diagnostics(axis, samples):
    """Desktop featureDiagnostics on a native slice, including descending axes.

    Accumulate both moments in Desktop order and double precision.
    """
    peak = None
    area = moment = 0.
    for i, (x, y) in enumerate(zip(axis, samples, strict=True)):
        x, y = float(x), float(y)
        if isfinite(y) and (peak is None or y > height or (y == height and x < center)):
            peak, height, center = i, y, x
        if i:
            width = abs(x - previous_x)
            area += width * (previous_y + y) / 2
            moment += width * (previous_x * previous_y + x * y) / 2
        previous_x, previous_y = x, y

    centroid = moment / area if area and isfinite(area) else np.nan
    if not isfinite(centroid):
        centroid = np.nan

    def crossing(step):
        half = height / 2
        for i in range(peak + step, len(axis) if step > 0 else -1, step):
            value = float(samples[i])
            if not isfinite(value):
                break
            if value == half:
                return float(axis[i])
            if value < half:
                inner = i - step
                above, v = float(samples[inner]), float(axis[inner])
                return v + (half - above) / (value - above) * (float(axis[i]) - v)
        return np.nan

    width = abs(crossing(1) - crossing(-1)) if peak is not None and height > 0 else np.nan
    return centroid, width if isfinite(width) else np.nan, center if peak is not None else np.nan


def measured_feature(axis, samples, rms, polarization):
    """Apply the emission decision to signed native diagnostics."""
    finite = samples[np.isfinite(samples)]
    peak = float(finite.max()) if finite.size else np.nan
    if not finite.size:
        status = "unavailable"
    elif not isfinite(rms) or rms < 0:
        status = "missing_rms"
    elif polarization != "V" and peak < EMISSION_THRESHOLD_SIGMA * rms:
        status = f"below_{EMISSION_THRESHOLD_SIGMA}sigma"
    elif peak == 0 and (polarization != "V" or not finite.any()):
        status = "zero_signal"
    else:
        status = "signed_v" if polarization == "V" else "detected"
        return feature_diagnostics(axis, samples), peak, status
    return (np.nan,) * 3, peak, status


def physical_integration(dataset, start, stop, lower, upper, *, profile=None, include_flux=True,
                         model=IntegrationModel.AUTO, audit=False):
    if lower is None or upper is None or not isfinite(lower) or not isfinite(upper) or lower > upper:
        raise ViewerError("invalid_integration", "Choose finite radio velocity bounds in order from low to high.", 400)
    spectra, warnings = physical_series(dataset, start, stop)
    count = len(spectra)
    if profile is not None:
        if profile not in POLARIZATIONS:
            raise ViewerError("invalid_polarization", "Choose I, V, LHC or RHC.", 400)
        peaks = np.full(count, np.nan)
        status = ["unavailable"] * count
        noise = np.asarray([dataset.desktop_noise(s, SAMPLE_ARRAYS[profile]) for s in spectra])
        features = np.full((count, len(PROFILE_FIELDS)), np.nan)
    if include_flux:
        samples = np.full((count, 4), np.nan)
        spans_native = []
    spans = np.full((count, 2), np.nan)
    channels = np.zeros(count, dtype=np.float64)
    coverage = ["unavailable"] * count
    for index, spectrum in enumerate(spectra):
        axis = spectrum.velocity_table
        first, end = native_interval(axis, lower, upper)
        if include_flux:
            spans_native.append(slice(first, end))
        channels[index] = end - first
        if first < end:
            low, high = sorted((axis[0], axis[-1]))
            coverage[index] = "partial" if lower < low or upper > high else "covered"
            spans[index] = sorted((axis[first], axis[end - 1]))
            if profile is not None:
                values = getattr(spectrum, SAMPLE_ARRAYS[profile])
                features[index], peaks[index], status[index] = measured_feature(
                    axis[first:end], values[first:end], noise[index], profile)
        if include_flux and end - first >= 2:
            samples[index] = spectrum.get_integrated_flux_density(first + 1, end)[1:]
    amplitude = unit_contract(series_units(spectra))
    result = {
        "operation": "physical velocity integration" if include_flux else "profile diagnostics",
        "epoch_range": epoch_range(dataset, start, stop),
        "observation_ids": list(dataset.observation_ids[start:stop]),
        "velocity_bounds": [lower, upper],
        "velocity_bounds_convention": PHYSICAL_INTEGRATION["velocity_bounds_convention"],
        "velocity_start": spans[:, 0],
        "velocity_end": spans[:, 1],
        "channel_count": channels, "coverage": coverage,
        "mjd": np.asarray([s.mjd for s in spectra], dtype=np.float64),
        "amplitude_unit": amplitude,
        "warnings": warnings,
        "axes": {"time": TIME, "velocity": velocity_metadata(spectra, native=True)},
    }
    if profile is not None:
        result.update(dataset.noise_provenance())
        result.update(profile_pol=profile, profile_unit="km/s", profile_status=status,
                      profile_method=profile_method(profile),
                      profile=dict(zip(PROFILE_FIELDS, features.T), peak_flux=peaks, noise=noise))
    if include_flux:
        result.update(
            **PHYSICAL_INTEGRATION, **dataset.noise_provenance(), integrated_unit=integrated_unit(amplitude),
            amplitude={pol: samples[:, index] for index, pol in enumerate(POLARIZATIONS)},
        )
        result.update(propagated_errors(dataset, spectra, samples, spans_native.__getitem__, model, audit))
    return result
