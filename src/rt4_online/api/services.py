"""Scientific result contracts. SALSA owns FITS interpretation and calculations."""

from dataclasses import asdict
from math import isfinite

from ncu_salsa_rt4 import SpectralGridError
from ncu_salsa_rt4.fits_cube import LEGACY_REST_TOLERANCE_HZ
from ncu_salsa_rt4.fits_spectrum import REST_TOLERANCE_HZ
import numpy as np

from ..datasets import ViewerError
from .units import series_units, unit_contract, unit_properties, unit_warnings

POLARIZATIONS = ("I", "V", "LHC", "RHC")
SAMPLE_ARRAYS = dict(zip(POLARIZATIONS, ("i_tab", "v_tab", "lhc_tab", "rhc_tab")))
NOISE_FIELDS = ("rmsIhc", "rmsVhc", "rmsLhc", "rmsRhc")
VELOCITY = {"unit": "km/s", "convention": "radio", "reference": "SALSA RT4 VSYS + DOPP_VTO"}
NATIVE_VELOCITY = {**VELOCITY, "frame": "LSRK"}
TIME = {"format": "MJD", "scale": "UTC", "unit": "d"}


def axis_conventions(spectra):
    # The published 0.4.0 reader predates per-input calibration metadata.
    return sorted({s.input_axis.convention if getattr(s, "input_axis", None) else "legacy_salsa"
                   for s in spectra})


def velocity_metadata(spectra, *, native=False):
    policies = axis_conventions(spectra)
    result = dict(NATIVE_VELOCITY if native else VELOCITY)
    if policies != ["legacy_salsa"]:
        result.update(reference="SALSA input calibration", coordinate_policies=policies)
    return result


def observation(dataset, observation_id):
    spectrum = dataset.spectrum(observation_id)
    item = {
        "id": observation_id, "filename": spectrum.fits_original_fname,
        "mjd": float(spectrum.mjd), "utc": spectrum.isotime, "source": spectrum.sourcename,
    }
    if getattr(spectrum, "input_axis", None):
        item["input_axis"] = asdict(spectrum.input_axis)
        if spectrum.axis_warning:
            item["axis_warning"] = spectrum.axis_warning
    if dataset.archive_transition is not None:
        item.update(identified_transition=dataset.archive_transition, rest_frequency_hz=spectrum._rest_frequency_hz)
    return item


def spectrum_data(dataset, observation_id):
    spectrum = dataset.spectrum(observation_id)
    axis = getattr(spectrum, "input_axis", None)
    properties = {"Velocity axis": axis.convention} if axis else {}
    if getattr(spectrum, "axis_warning", None):
        properties["Calibration warning"] = spectrum.axis_warning
    return {
        "observation": observation(dataset, observation_id),
        "metadata": {"FILE NAME": spectrum.fits_original_fname, **spectrum.get_header_data(),
                     **getattr(spectrum, "viewer_properties", {}), **unit_properties(spectrum), **properties},
        **dataset.noise_provenance(salsa=True),
        "velocity": spectrum.velocity_table,
        "amplitude": {pol: getattr(spectrum, SAMPLE_ARRAYS[pol]) for pol in POLARIZATIONS},
        "amplitude_unit": unit_contract(spectrum.unit_diagnostics),
        "warnings": unit_warnings([spectrum]),
        "axes": {"velocity": velocity_metadata([spectrum])},
    }


def series_warnings(spectra, archive_transition=None):
    # Archive identity has been verified against every staged member. Standalone inputs retain
    # the original label check. Native and shared-channel REST and grid guards still run below.
    if archive_transition is None and len({s.get_header_data()["Molecule"].strip().casefold() for s in spectra}) != 1:
        raise ViewerError("transition_mismatch", "Select observations from the same spectral transition for joint analysis.")
    warnings = unit_warnings(spectra, joint=True)
    for spectrum in spectra:
        cards = getattr(spectrum, "viewer_properties", {})
        for hdu in (0, 1):
            if (cards.get(f"HDU {hdu} SPECSYS", "LSRK").strip().upper() != "LSRK" or
                cards.get(f"HDU {hdu} VELREF", "257").strip() != "257" or
                cards.get(f"HDU {hdu} VELDEF", "RADIO-LSR").strip().upper() not in ("RADIO-LSR", "RADI-LSR")):
                raise ViewerError("velocity_frame_mismatch", "Joint analysis supports the RT4 radio velocity convention and LSRK frame.")
    if any(getattr(s, "axis_warning", None) for s in spectra):
        warnings.append("Inconsistent row calibration. Check the full-band fallback in Observation Properties.")
    if len({s.sourcename for s in spectra}) > 1:
        warnings.append("FITS OBJECT labels differ across observations. Physical source identity is unverified.")
        positions = set()
        for spectrum in spectra:
            cards = getattr(spectrum, "viewer_properties", {})
            for prefix in ("HDU 0 ", "HDU 1 "):
                values = tuple(cards.get(prefix + key) for key in ("SRC_RA", "SRC_DEC", "RADESYS", "RADECSYS", "EQUINOX"))
                if any(values):
                    positions.add(values)
        if len(positions) > 1:
            warnings.append("Source coordinates, reference frame or equinox declarations differ. Check Observation Properties.")
    return warnings


def series(dataset, start=0, stop=None):
    cube = dataset.cube(start, stop)
    return cube, series_warnings(cube.spectra, dataset.archive_transition)


def physical_series(dataset, start=0, stop=None):
    spectra = dataset._spectra[start:stop]
    warnings = series_warnings(spectra, dataset.archive_transition)
    reference = spectra[0]
    modern = next((s for s in spectra if s._has_polarization_rest), None)
    for spectrum in spectra:
        # Match the pinned SALSA transition tolerances without requiring shared channels.
        if (abs(spectrum._rest_frequency_hz - reference._rest_frequency_hz) > LEGACY_REST_TOLERANCE_HZ or
            spectrum._has_polarization_rest and
                abs(spectrum._rest_frequency_hz - modern._rest_frequency_hz) > REST_TOLERANCE_HZ):
            raise ViewerError("transition_mismatch", "Joint analysis requires compatible FITS rest frequencies. "
                              "Check the Hz values in Flags and select a compatible subset.")
        if spectrum._polarization_grid_mismatches:
            raise ViewerError("incompatible_grid", "Circular polarizations must share a native velocity grid within each observation.")
    return spectra, warnings


def shared_result(dataset, cube, warnings, mjd):
    return {
        "axes": {"velocity": velocity_metadata(cube.spectra), "time": TIME},
        "amplitude_unit": unit_contract(cube.unit_diagnostics),
        "observation_ids": list(dataset.observation_ids),
        "mjd": mjd,
        "warnings": warnings,
    }


def matrix_data(dataset, polarization):
    if polarization not in POLARIZATIONS:
        raise ViewerError("invalid_polarization", "Choose I, V, LHC or RHC.", 400)
    cube, warnings = series(dataset)
    try:
        matrix = cube.get2_ddata_array(pol=polarization)
    except SpectralGridError:
        raise ViewerError("incompatible_grid", "The FITS spectral grids differ. Open individual spectra or load a compatible series.") from None
    field = SAMPLE_ARRAYS[polarization]
    samples = [getattr(spectrum, field) for spectrum in cube.spectra]
    # SALSA's matrix is Float64 even when every input contains Float32 values.
    if all(array.dtype.kind == "f" and array.dtype.itemsize <= 4 for array in samples):
        matrix = matrix.astype("<f4")
    rms = np.fromiter((dataset.desktop_noise(spectrum, field) for spectrum in cube.spectra), dtype="<f8", count=len(samples))
    provenance = dataset.noise_provenance()
    return {
        **shared_result(dataset, cube, warnings, cube.get_mjd_array()),
        **provenance,
        "polarization": polarization, "velocity": cube.get_vel_array(),
        "amplitude": matrix,
        "color_rms": rms,
        "color_rms_method": provenance["rms_method"],
        "dimensions": ["velocity", "observation"],
    }


def native_light_curve(cube, velocity):
    try:
        return cube.get_light_curve(velocity)
    except SpectralGridError:
        raise ViewerError("incompatible_grid", "The FITS spectral grids differ. Open individual spectra or load a compatible series.") from None


def light_curve_data(dataset, velocity):
    if not isfinite(velocity):
        raise ViewerError("invalid_velocity", "Enter a finite velocity in km/s.", 400)
    cube, warnings = series(dataset)
    axis = cube.get_vel_array()
    if not axis[0] <= velocity <= axis[-1]:
        raise ViewerError("velocity_out_of_range", f"Select a velocity from {axis[0]:.6g} to {axis[-1]:.6g} km/s.")
    frame = native_light_curve(cube, velocity)
    # SALSA returns the samples without reporting the nearest channel index.
    channel = int(abs(axis - velocity).argmin())
    return {
        **shared_result(dataset, cube, warnings, frame["MJD"].to_numpy()),
        "requested_velocity": velocity,
        "selected_velocity": float(axis[channel]),
        "channel": channel + 1,
        "amplitude": {pol: frame[pol].to_numpy() for pol in POLARIZATIONS},
        "rms": {pol: frame[f"{pol}_rms"].to_numpy() for pol in POLARIZATIONS},
        **dataset.noise_provenance(salsa=True),
    }


def circular_samples(result, spectra):
    # Concatenation or a scalar series can promote f4 to f8. Preserve the
    # actual arithmetic precision of each SALSA Stokes row independently.
    result["transport"] = "circular"
    result["stokes_bytes"] = [s.i_tab.dtype.itemsize for s in spectra]
    result["amplitude"] = {pol: result["amplitude"][pol] for pol in ("LHC", "RHC")}
    return result


def native_map_data(dataset, polarization=None):
    spectra, warnings = physical_series(dataset)
    # One packed row per observation, including epochs at identical times.
    counts = [len(s.velocity_table) for s in spectra]
    common = {
        "axes": {"velocity": velocity_metadata(spectra, native=True), "time": TIME},
        "amplitude_unit": unit_contract(series_units(spectra)),
        "observation_ids": list(dataset.observation_ids),
        "mjd": np.asarray([s.mjd for s in spectra], dtype=np.float64),
        "warnings": warnings,
        **dataset.noise_provenance(),
        "channel_counts": counts,
        "velocity": np.concatenate([s.velocity_table for s in spectra]),
    }
    if polarization is None:
        common.update(
            amplitude={pol: np.concatenate([getattr(s, SAMPLE_ARRAYS[pol]) for s in spectra])
                       for pol in ("LHC", "RHC")},
            color_rms={pol: np.asarray([dataset.desktop_noise(s, field) for s in spectra], dtype=np.float64)
                       for pol, field in SAMPLE_ARRAYS.items()},
            rms={pol: np.asarray([getattr(s, field) for s in spectra], dtype=np.float64)
                 for pol, field in zip(POLARIZATIONS, NOISE_FIELDS)},
            channel_noise=dataset.noise_provenance(salsa=True),
        )
        return circular_samples(common, spectra)
    field = SAMPLE_ARRAYS[polarization]
    return {
        **common,
        "polarization": polarization,
        "amplitude": np.concatenate([getattr(s, field) for s in spectra]),
        "color_rms": np.asarray([dataset.desktop_noise(s, field) for s in spectra], dtype=np.float64),
    }


def covered_channel(axis, velocity):
    lower = axis[0] - (axis[1] - axis[0]) / 2
    upper = axis[-1] + (axis[-1] - axis[-2]) / 2
    if not lower <= velocity <= upper:
        return None
    right = int(np.searchsorted(axis, velocity, side="right"))
    if right == 0 or right == len(axis):
        return min(right, len(axis) - 1)
    left = right - 1
    midpoint = axis[left] + (axis[right] - axis[left]) / 2
    return right if velocity >= midpoint else left


def physical_light_curve(dataset, velocity):
    if not isfinite(velocity):
        raise ViewerError("invalid_velocity", "Enter a finite velocity in km/s.", 400)
    spectra, warnings = physical_series(dataset)
    count = len(spectra)
    channel = np.full(count, np.nan)
    sampled = np.full(count, np.nan)
    amplitude = {pol: np.full(count, np.nan) for pol in POLARIZATIONS}
    rms = {pol: np.full(count, np.nan) for pol in POLARIZATIONS}
    for index, spectrum in enumerate(spectra):
        axis = spectrum.velocity_table
        local = covered_channel(axis, velocity)
        if local is None:
            continue
        channel[index], sampled[index] = local + 1, axis[local]
        for pol, field, noise in zip(POLARIZATIONS, SAMPLE_ARRAYS.values(), NOISE_FIELDS):
            amplitude[pol][index] = getattr(spectrum, field)[local]
            rms[pol][index] = getattr(spectrum, noise)
    return {
        "axes": {"velocity": velocity_metadata(spectra, native=True), "time": TIME},
        "amplitude_unit": unit_contract(series_units(spectra)),
        "observation_ids": list(dataset.observation_ids),
        "mjd": np.asarray([s.mjd for s in spectra], dtype=np.float64),
        "warnings": warnings,
        "requested_velocity": velocity,
        "bin_convention": "midpoint edges, ties to higher velocity, outer edges included",
        "native_channel": channel,
        "native_velocity": sampled,
        "amplitude": amplitude,
        "rms": rms,
        **dataset.noise_provenance(salsa=True),
    }
