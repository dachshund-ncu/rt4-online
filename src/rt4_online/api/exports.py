"""Desktop-compatible scientific tables and download packaging."""

from calendar import isleap
from csv import writer
from io import BytesIO, StringIO
from math import isfinite
from pathlib import PurePath
from sys import float_info
from typing import NamedTuple
from zipfile import ZIP_DEFLATED, ZipFile

from astropy.time import Time
import numpy as np

from ..datasets import ViewerError
from .analysis import (PROFILE_FIELDS, average_estimate, averaged_spectrum, diagnostic_data, diagnostic_estimate, epoch_slice,
                       integrated_light_curve, integration_estimate, physical_integration, velocity_average,
                       velocity_average_estimate)
from .services import POLARIZATIONS, SAMPLE_ARRAYS, native_light_curve, physical_light_curve, series
from .units import observation_unit, unit_contract, unit_warnings

RULE = "# ----------------------------------------------\n"
FLUX_FIELDS = tuple(field for pol in POLARIZATIONS for field in (pol, f"{pol}_error"))
MIME_TYPES = {"txt": "text/plain", "csv": "text/csv"}
EXPORT_KINDS = ("spectrum-preview", "spectrum", "light", "physical-light", "average", "rms", "tsys",
                "diagnostics", "integrated", "physical-integrated")


# Tagged collection entries normalize to the existing native export selections.
LIGHT_FIELDS = {
    "single_velocity": ("velocity",),
    "velocity_average": ("velocity_min", "velocity_max"),
    "velocity_integral": ("first", "last", "velocity_min", "velocity_max"),
    **{key: ("first", "last", "velocity_min", "velocity_max", "polarization") for key in PROFILE_FIELDS},
}


class AmplitudeSelection(NamedTuple):
    velocities: tuple[float, ...]
    endpoints: tuple[str, str] | None

    def span(self, dataset):
        return epoch_slice(dataset, *self.endpoints) if self.endpoints else (0, len(dataset.observation_ids))


def filename_label(label):
    return "".join("_" if ord(c) < 32 or c in "/\\" else c for c in label)


def decimal_year(utc):
    """UTC quasi-JD fraction of the Gregorian year for admitted ISO epochs."""
    times = Time(utc, format="isot", scale="utc")
    stamps = [utc] if times.isscalar else utc
    # Astropy 8 decimalyear rounds to whole seconds when selecting the
    # year. Use the original year even in the final half second of Dec 31.
    years = np.array([int(stamp[:4]) for stamp in stamps])
    unique, index = np.unique(years, return_inverse=True)
    starts = Time([f"{y:04}-01-01" for y in unique], format="isot", scale="utc")
    elapsed = (times.jd1 - starts.jd1[index]) + (times.jd2 - starts.jd2[index])
    result = years + elapsed / np.array([366 if isleap(y) else 365 for y in unique])[index]
    return float(result[0]) if times.isscalar else result


def field_text(value):
    if isinstance(value, (str, int)):
        return str(value)
    return f"{value:.7f}" if value is not None and isfinite(value) else "nan"


class ExportTable:
    def __init__(self, output, extension, separator, headings, widths, comments, text_headings, flux_columns=FLUX_FIELDS):
        self.output = output
        self.widths = widths
        self.csv = writer(output, delimiter=separator, lineterminator="\n") if extension == "csv" else None
        if self.csv:
            self.csv.writerow((*headings, *flux_columns))
        else:
            output.write(RULE)
            output.writelines(f"# {line}\n" for line in comments)
            output.write("# columns:\n# " + "".join(f"{label:<{width}}" for label, width in text_headings) + "\n")
            output.write(RULE)

    def time_coordinate(self, value):
        if self.csv and value is not None and isfinite(value):
            return repr(float(value))
        return value

    def row(self, values):
        fields = map(field_text, values)
        if self.csv:
            self.csv.writerow(fields)
        else:
            self.output.write("".join(f"{value:>{width}} " for value, width in zip(fields, self.widths)) + "\n")


def flux_fields(samples, errors):
    return (value for pair in zip(samples, errors) for value in pair)


def spectrum_table(dataset, observation_id, averaged, extension, separator):
    spectrum = dataset.spectrum(observation_id)
    epoch = dataset.observation_index(observation_id) + 1
    frame = spectrum.get_dataframe()
    velocities = frame["Velocity"]
    rms = [dataset.desktop_noise(spectrum, SAMPLE_ARRAYS[pol], common_width=True) for pol in POLARIZATIONS]
    if averaged:
        name = f"{filename_label(dataset.export_source_label.replace(' ', ''))}_averaged_over_time_from_{epoch}_to_{epoch}"
        comments = (
            f"averaged over time from epoch {epoch} to {epoch}",
            f"time range (MJD): {spectrum.mjd:.6g} to {spectrum.mjd:.6g}",
            f"time range (ISO): {spectrum.isotime} to {spectrum.isotime}",
        )
    else:
        name = f"{filename_label(PurePath(spectrum.fits_original_fname).stem)}_ascii"
        comments = (
            f"ascii file, spectrum from epoch no. {epoch}",
            f"time (MJD): {spectrum.mjd:.6g}",
            f"time (ISO): {spectrum.isotime}",
        )
    return spectrum_rows(name, comments, velocities, frame, rms, extension, separator)


def spectrum_rows(name, comments, velocities, amplitude, rms, extension, separator):
    headings = ("channel", "V_lsr (km/s)")
    text_headings = [(label, 13) for label in (
        "channel", "V_lsr (km/s)  ", "I ", "+/- ", "V ", "+/- ", "LHC ", "+/- ", "RHC ", "+/- ",
    )]
    output = StringIO()
    table = ExportTable(output, extension, separator, headings, (12,) * 10, comments, text_headings)
    samples = zip(*(amplitude[pol] for pol in POLARIZATIONS))
    for channel, (velocity, row) in enumerate(zip(velocities, samples), 1):
        table.row((channel, velocity, *flux_fields(row, rms)))
    return f"{name}.{extension}", output.getvalue()


def average_table(dataset, start, stop, extension, separator):
    result = averaged_spectrum(dataset, start, stop)
    first, last = result["epoch_range"]["first"], result["epoch_range"]["last"]
    prefix = filename_label(dataset.export_source_label.replace(" ", ""))
    name = f"{prefix}_averaged_over_time_from_{start + 1}_to_{stop}"
    comments = (
        f"averaged over time from epoch {start + 1} to {stop}",
        f"time range (MJD): {first['mjd']:.6g} to {last['mjd']:.6g}",
        f"time range (ISO): {first['utc']} to {last['utc']}",
    )
    if "status" in result["amplitude_unit"]:
        comments += tuple(unit_warnings(dataset._spectra[start:stop]))
    rms = [result["rms"][pol][0] for pol in POLARIZATIONS]
    return spectrum_rows(name, comments, result["velocity"], result["amplitude"], rms, extension, separator)


def time_table(output, extension, separator, include_iso, comments, extra=()):
    headings = ["MJD", "year"]
    widths = [15, 13] + [13] * 8
    text_headings = [("MJD  ", 14), ("year ", 17)] + [
        (f"{label} ", 14) for label in ("I", "+/-", "V", "+/-", "LHC", "+/-", "RHC", "+/-")
    ]
    if include_iso:
        headings.insert(0, "time_in_isoformat")
        widths.insert(0, 0)
        text_headings.insert(0, ("time_in_isoformat ", 28))
    return ExportTable(output, extension, separator, headings, widths + [14]*len(extra), comments,
                       text_headings + [(label + " ", 14) for label in extra], (*FLUX_FIELDS, *extra))


def light_curve_table(dataset, cube, channel, extension, separator, include_iso, rms, years):
    axis = cube.get_vel_array()
    if not 1 <= channel <= len(axis):
        raise ViewerError("invalid_channel", f"Choose a channel from 1 to {len(axis)}.", 400)
    velocity = axis[channel - 1]
    frame = native_light_curve(cube, velocity)
    label = filename_label(dataset.export_source_label.replace(" ", ""))
    comments = (
        f"averaged over velocity from channel {channel} to {channel}",
        f"velocity range: {velocity:.6g} to {velocity:.6g} km/s",
        f"central velocity: {velocity:.6g} km/s",
    )
    if "status" in unit_contract(cube.unit_diagnostics):
        comments += tuple(unit_warnings(cube.spectra))
    output = StringIO()
    table = time_table(output, extension, separator, include_iso, comments)
    rows = frame[list(POLARIZATIONS)].itertuples(index=False, name=None)
    for spectrum, year, samples, errors in zip(cube.spectra, years, rows, rms):
        iso = (spectrum.isotime,) if include_iso else ()
        table.row((*iso, table.time_coordinate(spectrum.mjd), table.time_coordinate(year), *flux_fields(samples, errors)))
    return f"{label}_lc_over_channel_{channel}.{extension}", output.getvalue()


def range_suffix(dataset, start, stop):
    return "" if start == 0 and stop == len(dataset.observation_ids) else f"_epochs_{start + 1}_to_{stop}"


AUDIT = ("requested_model", "effective_model", "smoothing", "model_reason",
         *(f"{pol}_{key}" for key in ("channel_rms", "independent_error", "hanning_error") for pol in POLARIZATIONS))


def integral_audit(result, i):
    mode, provenance = result["integration_model"], result["smoothing"][i]
    choice = result["model_choices"][mode][provenance]
    return (mode, choice["effective"], provenance, choice["reason"],
            *(result[key][pol][i] for key in ("channel_rms", "independent", "hanning") for pol in POLARIZATIONS))


def integrated_table(dataset, start, stop, lower, upper, extension, separator, include_iso, model):
    result = integrated_light_curve(dataset, start, stop, lower, upper, model=model, audit=True)
    first, last = result["sampled_channels"]
    prefix = filename_label(dataset.export_source_label.replace(" ", ""))
    name = f"{prefix}_integrated_from_{first}_to_{last}{range_suffix(dataset, start, stop)}"
    status = result["amplitude_unit"].get("status", "undeclared")
    unit = result["integrated_unit"] or f"{status} amplitude unit × km/s"
    comments = (
        f"integrated from channel {first} to {last}",
        f"velocity range: {result['velocity_start'][0]:.6g} to {result['velocity_end'][0]:.6g} km/s (first epoch)",
        f"SALSA inclusive channel bounds: {lower} to {upper}",
        f"epochs: {start + 1} to {stop}",
        f"integrated intensity unit: {unit}",
    )
    output = StringIO()
    table = time_table(output, extension, separator, include_iso, comments, (*AUDIT, "native_first", "native_last",
                       "native_channel_count", "sampled_min_km_s", "sampled_max_km_s", "value_unit"))
    samples = zip(*(result["amplitude"][pol] for pol in POLARIZATIONS))
    errors = zip(*(result["rms"][pol] for pol in POLARIZATIONS))
    spectra = dataset._spectra[start:stop]
    years = decimal_year([s.isotime for s in spectra])
    for i, (spectrum, year, row, rms) in enumerate(zip(spectra, years, samples, errors)):
        iso = (spectrum.isotime,) if include_iso else ()
        table.row((*iso, table.time_coordinate(spectrum.mjd), table.time_coordinate(year), *flux_fields(row, rms),
                   *(repr(float(v)) if not isinstance(v, str) else v for v in integral_audit(result, i)),
                   first, last, last-first+1, repr(float(result["velocity_start"][i])),
                   repr(float(result["velocity_end"][i])), observation_unit(spectrum) + "*km/s"))
    return f"{name}.{extension}", output.getvalue()


def physical_table(dataset, start, stop, result, extension, separator, include_iso):
    integrated = "integrated_unit" in result
    averaged = "rms_scope" in result
    labels = ["observation_id", "FITS_filename", "MJD_UTC", "rest_frequency_hz", "velocity_convention", "selection_rule", "value_unit",
              "noise_estimator", "noise_region_policy", "rms_scope" if averaged else "uncertainty_propagation"]
    if integrated or averaged:
        labels.extend(("velocity_min_km_s", "velocity_max_km_s", "sampled_min_km_s", "sampled_max_km_s",
                       "native_channel_count", "coverage"))
        lower, upper = result["velocity_bounds"]
        details = ((lower, upper, first, last, int(count), coverage) for first, last, count, coverage in zip(
            result["velocity_start"], result["velocity_end"], result["channel_count"], result["coverage"]))
        if integrated:
            operation = "integrate inclusive native channel centers, with at least two centers for a trapezoid"
            rule = "inclusive_native_centers"
            suffix = f"integrated_velocity_{lower!r}_to_{upper!r}{range_suffix(dataset, start, stop)}"
        else:
            operation = "arithmetic mean of inclusive native channel centers, with per-observation RMS"
            rule = "arithmetic_mean_inclusive_native_centers"
            propagation = result["rms_scope"]
            suffix = f"averaged_velocity_{lower!r}_to_{upper!r}{range_suffix(dataset, start, stop)}"
    else:
        labels.extend(("requested_velocity_km_s", "native_channel", "native_velocity_km_s"))
        velocity = result["requested_velocity"]
        details = ((velocity, int(channel) if isfinite(channel) else channel, center)
                   for channel, center in zip(result["native_channel"], result["native_velocity"]))
        operation = "covered native bin, with midpoint ties going to the higher velocity"
        rule = "covered_native_bin_midpoint_ties_higher"
        propagation = "native_channel_noise"
        suffix = f"lc_at_velocity_{velocity!r}{range_suffix(dataset, start, stop)}"
    if include_iso:
        labels.insert(0, "time_in_isoformat")
    convention = "radio_LSRK_SALSA_RT4"
    output = StringIO()
    flux_columns = tuple(field for pol in POLARIZATIONS for field in (pol, f"{pol}_rms")) if averaged else FLUX_FIELDS
    fields = (*labels, *flux_columns, *(AUDIT if integrated else ()))
    if extension == "txt":
        output.writelines(f"# {line}\n" for line in (operation, result["rms_method"], "nan marks unavailable numeric values"))
        output.write("# " + "\t".join(fields) + "\n")
    table = writer(output, delimiter="\t" if extension == "txt" else separator, lineterminator="\n")
    if extension == "csv":
        table.writerow(fields)

    def exact(value):
        if isinstance(value, (str, int)):
            return value
        return repr(float(value)) if isfinite(value) else "nan"

    for row, (spectrum, native) in enumerate(zip(dataset._spectra[start:stop], details)):
        iso = (spectrum.isotime,) if include_iso else ()
        unit = observation_unit(spectrum)
        if integrated:
            unit = "undeclared_amplitude_unit*km/s" if unit == "undeclared" else f"{unit} km/s"
        audit = integral_audit(result, row) if integrated else ()
        if integrated and audit[1] == "hanning_single_pass_trapezoid_v1":
            propagation = audit[1]
        elif integrated:
            propagation = "independent_sample_noise_trapezoid_weights"
        values = (value for pol in POLARIZATIONS for value in (result["amplitude"][pol][row], result["rms"][pol][row]))
        table.writerow(map(exact, (*iso, result["observation_ids"][row], spectrum.fits_original_fname, result["mjd"][row],
                                   spectrum._rest_frequency_hz, convention, rule, unit, result["noise_estimator"], result["noise_region_policy"],
                                   propagation, *native, *values, *audit)))
    prefix = filename_label(dataset.export_source_label.replace(" ", ""))
    return f"{prefix}_{suffix}.{extension}", output.getvalue()


def diagnostic_table(dataset, start, stop, result, kind, extension, separator, include_iso):
    prefix = filename_label(dataset.export_source_label.replace(" ", ""))
    label = "Tsys" if kind == "tsys" else "RMS"
    headings = ["MJD"] + ([label] if kind == "tsys" else [f"RMS_{pol}" for pol in POLARIZATIONS])
    text_headings = [(heading.replace("_", " ") + " ", 13) for heading in headings]
    widths = [13] * len(headings)
    if include_iso:
        headings.insert(0, "time_in_isoformat")
        widths.insert(0, 0)
        text_headings.insert(0, ("time_in_isoformat ", 28))
    columns = [result["tsys"]] if kind == "tsys" else [result["rms"][pol] for pol in POLARIZATIONS]
    if kind == "rms" and result["mixed_units"]:
        headings.append("FITS_amplitude_unit")
        text_headings.append(("FITS amplitude unit ", 24))
        widths.append(24)
        columns.append([observation_unit(s) for s in dataset._spectra[start:stop]])
    clipped = (kind == "rms" and extension == "csv"
               and bool(getattr(dataset._spectra[start], "noise_diagnostics", ())))
    if clipped:
        headings.extend(("noise_estimator", "sigma_threshold"))
        headings.extend(f"{pol}_{window}_{key}" for pol in POLARIZATIONS for window in (1, 2)
                        for key in ("first", "last", "initial", "nonfinite", "retained", "rejected", "passes"))
    unit = "K" if kind == "tsys" else (result["amplitude_unit"]["unit"] or
                                     ("per observation" if result["mixed_units"] else "undeclared"))
    output = StringIO()
    table = ExportTable(output, extension, separator, headings, widths,
                        (f"{label} values from source {prefix}", f"epochs: {start + 1} to {stop}", f"unit: {unit}"),
                        text_headings, flux_columns=())
    for spectrum, row in zip(dataset._spectra[start:stop], zip(*columns)):
        iso = (spectrum.isotime,) if include_iso else ()
        if clipped:
            values = [repr(float(v)) for v in row[:4]]
            diagnostics = spectrum.noise_diagnostics
            values.extend((*row[4:], diagnostics[0].estimator, diagnostics[0].threshold))
            for estimate in diagnostics:
                for r in estimate.regions:
                    values.extend((r.start+1, r.stop, r.initial, r.nonfinite, r.retained, r.rejected, r.iterations))
                if not estimate.regions:
                    values.extend([0] * 14)
            row = values
        table.row((*iso, table.time_coordinate(spectrum.mjd), *row))
    return f"{prefix}_{kind}_vs_time{range_suffix(dataset, start, stop)}.{extension}", output.getvalue()


def profile_table(dataset, start, stop, result, operation, extension, separator, include_iso):
    pol = result["profile_pol"]
    low, high = result["velocity_bounds"]
    prefix = filename_label(dataset.export_source_label.replace(" ", ""))
    suffix = f"{operation}_{pol}_{low!r}_to_{high!r}_epochs_{start + 1}_to_{stop}"
    output = StringIO()
    table = writer(output, delimiter="\t" if extension == "txt" else separator, lineterminator="\n")
    if extension == "txt":
        output.write("# Desktop featureDiagnostics on inclusive native channel centers. nan marks unavailable values.\n# ")
    table.writerow((*(["time_in_isoformat"] if include_iso else []), "observation_id", "FITS_filename", "MJD_UTC",
                    "rest_frequency_hz", "first_epoch", "last_epoch", "quantity", "polarization", "velocity_convention", "selection_rule",
                    "velocity_min_km_s", "velocity_max_km_s", "sampled_min_km_s", "sampled_max_km_s",
                    "native_channel_count", "coverage", "value_unit", "valid", "uncertainty", "uncertainty_model", "profile_status",
                    "peak_flux", "rms", "noise_estimator", "profile_method", operation))
    for i, spectrum in enumerate(dataset._spectra[start:stop]):
        value = result["profile"][operation][i]
        iso = (spectrum.isotime,) if include_iso else ()
        table.writerow((*iso, result["observation_ids"][i], spectrum.fits_original_fname, float(result["mjd"][i]),
                        spectrum._rest_frequency_hz, start + 1, stop, operation, pol, "radio_LSRK_SALSA_RT4", "inclusive_native_centers", low, high,
                        float(result["velocity_start"][i]), float(result["velocity_end"][i]),
                        int(result["channel_count"][i]), result["coverage"][i], "km/s", int(isfinite(value)), "nan", "unavailable",
                        result["profile_status"][i], float(result["profile"]["peak_flux"][i]),
                        float(result["profile"]["noise"][i]), result["noise_estimator"], result["profile_method"], float(value)))
    return f"{prefix}_{suffix}.{extension}", output.getvalue()


def validate_selection(kind, selection, extension, separator, include_iso):
    if not isinstance(extension, str) or extension not in MIME_TYPES or separator not in (",", ";"):
        raise ViewerError("invalid_export_format", "Choose TXT or CSV and a supported separator.", 400)
    if type(include_iso) is not bool:
        raise ViewerError("invalid_export_format", "Choose whether to include ISO time.", 400)
    if kind not in EXPORT_KINDS:
        raise ViewerError("invalid_export", "Choose a supported scientific export.", 400)
    if not isinstance(selection, list) or not selection:
        raise ViewerError("invalid_export_selection", "Select one or more scientific results to export.", 400)
    entries = []
    for entry in selection:
        if kind in ("physical-light", "physical-integrated"):
            if kind == "physical-light" and isinstance(entry, dict) and "source_type" in entry:
                operation = entry["source_type"]
                fields = LIGHT_FIELDS.get(operation) if isinstance(operation, str) else None
                if fields is None:
                    raise ViewerError("invalid_export_selection", "Unknown light curve operation.", 400)
                entry = {key: value for key, value in entry.items() if key != "source_type"}
            elif kind == "physical-light":
                single = isinstance(entry, dict) and "velocity" in entry
                fields = LIGHT_FIELDS["single_velocity" if single else "velocity_average"]
            else:
                fields = LIGHT_FIELDS["velocity_integral"]
            endpoints = None
            if len(fields) <= 2 and isinstance(entry, dict) and "observation_range" in entry:
                entry = entry.copy()
                span = entry.pop("observation_range")
                if (not isinstance(span, dict) or set(span) != {"first", "last"} or
                        not all(isinstance(value, str) for value in span.values())):
                    raise ViewerError("invalid_export_selection", "Specify both observation IDs.", 400)
                endpoints = (span["first"], span["last"])
            bounds = fields[2:4] if len(fields) >= 4 else fields
            if (not isinstance(entry, dict) or set(entry) != set(fields) or
                any(type(entry[key]) is not str for key in fields if key not in bounds) or
                any(type(entry[key]) not in (int, float) or abs(entry[key]) > float_info.max
                    or not isfinite(entry[key]) for key in bounds)):
                raise ViewerError("invalid_export_selection", "Select valid observations and finite velocities.", 400)
            values = tuple(float(entry[key]) if key in bounds else entry[key] for key in fields)
            if "polarization" in fields:
                if entry["polarization"] not in POLARIZATIONS:
                    raise ViewerError("invalid_export_selection", "Choose I, V, LHC or RHC.", 400)
                values += (operation,)
            entries.append(AmplitudeSelection(values, endpoints) if len(fields) <= 2 else values)
            continue
        if (kind == "light" and type(entry) is int) or (kind in ("spectrum", "spectrum-preview") and type(entry) is str):
            entries.append(entry)
            continue
        fields = ("first", "last", "lower", "upper") if kind == "integrated" else ("first", "last")
        if (kind in ("light", "spectrum-preview") or not isinstance(entry, dict) or set(entry) != set(fields) or
            any(type(entry[key]) is not str for key in fields[:2]) or
            any(type(entry[key]) is not int for key in fields[2:])):
            raise ViewerError("invalid_export_selection", "Select valid observations and channel bounds.", 400)
        entries.append(tuple(entry[key] for key in fields))
    ids = list(dict.fromkeys(entries))
    if kind == "spectrum-preview" and len(ids) != 1:
        raise ViewerError("invalid_export_selection", "Select one observation for the spectrum preview.", 400)

    return ids


def export_estimate(dataset, kind, ids):
    if kind == "light":
        width = dataset.common_channel_count
        if any(not 1 <= channel <= width for channel in ids):
            raise ViewerError("invalid_channel", f"Choose a channel from 1 to {width}.", 400)
        rows = [len(dataset.observation_ids)] * len(ids)
        compute = 0
    elif kind == "physical-light":
        rows = []
        compute = retained = 0
        for entry in ids:
            if isinstance(entry, AmplitudeSelection):
                start, stop = entry.span(dataset)
                count = stop - start
                cost = velocity_average_estimate(dataset.max_channel_count, count) if len(entry.velocities) == 2 else count * 768
            else:
                start, stop = epoch_slice(dataset, *entry[:2])
                count = stop - start
                cost = integration_estimate(dataset.max_channel_count, count)
                if len(entry) == 6:
                    retained += count * 192
            rows.append(count)
            compute = max(compute, cost)
        compute += retained
    else:
        rows = []
        compute = 0
        for entry in ids:
            if isinstance(entry, str):
                rows.append(len(dataset.spectrum(entry).velocity_table))
                continue
            start, stop = epoch_slice(dataset, *entry[:2])
            count = stop - start
            if kind in ("average", "spectrum"):
                rows.append(dataset.max_channel_count)
                cost = average_estimate(dataset.max_channel_count, count)
            elif kind in ("integrated", "physical-integrated"):
                rows.append(count)
                cost = integration_estimate(dataset.max_channel_count, count)
            else:
                rows.extend([count] * (2 if kind == "diagnostics" else 1))
                cost = diagnostic_estimate(count)
            compute = max(compute, cost)
    return compute + (sum(rows) + 4 * max(rows)) * (5000 if kind in ("integrated", "physical-integrated", "physical-light") else 3320) + len(rows) * 4096


def scientific_export(dataset, kind, selection, extension, separator=",", include_iso=False, *, model="auto"):
    """Format the selected observations or channels, independent of plot state."""
    ids = validate_selection(kind, selection, extension, separator, include_iso)

    # A legacy full-series request and an explicit full range denote one table.
    if kind == "physical-light":
        full = (dataset.observation_ids[0], dataset.observation_ids[-1])
        ids = list(dict.fromkeys(entry._replace(endpoints=None)
                                 if isinstance(entry, AmplitudeSelection) and entry.endpoints == full else entry
                                 for entry in ids))

    def files():
        if kind == "light":
            cube, _ = series(dataset)
            rms = [[dataset.desktop_noise(s, SAMPLE_ARRAYS[pol], common_width=True) for pol in POLARIZATIONS] for s in cube.spectra]
            years = decimal_year([s.isotime for s in cube.spectra])
            for channel in ids:
                yield channel, light_curve_table(dataset, cube, channel, extension, separator, include_iso, rms, years)
            return
        # Compute siblings once per common window and polarization, retaining
        # only compact per-epoch results until the last related table.
        pending = {}
        last_use = {}
        profiles = {}
        flux_windows = set()

        def window_key(entry):
            return entry[:5] if len(entry) == 6 else (*entry, profiles.get(entry))

        if kind == "physical-light":
            for entry in ids:
                if len(entry) == 6:
                    profiles.setdefault(entry[:4], entry[4])
            for i, entry in enumerate(ids):
                if len(entry) >= 4:
                    key = window_key(entry)
                    last_use[key] = i
                    if len(entry) == 4:
                        flux_windows.add(key)
        for i, entry in enumerate(ids):
            if isinstance(entry, AmplitudeSelection):
                start, stop = entry.span(dataset)
                compute = physical_light_curve if len(entry.velocities) == 1 else velocity_average
                result = compute(dataset, *entry.velocities, start, stop)
                yield entry, physical_table(dataset, start, stop, result, extension, separator, include_iso)
                continue
            if isinstance(entry, str):
                yield entry, spectrum_table(dataset, entry, kind == "spectrum-preview", extension, separator)
                continue
            start, stop = epoch_slice(dataset, *entry[:2])
            if kind in ("average", "spectrum"):
                yield entry, average_table(dataset, start, stop, extension, separator)
            elif kind == "integrated":
                yield entry, integrated_table(dataset, start, stop, *entry[2:], extension, separator, include_iso, model)
            elif kind in ("physical-integrated", "physical-light"):
                key = window_key(entry)
                result = pending.pop(key, None)
                if result is None:
                    result = physical_integration(dataset, start, stop, *entry[2:4], profile=key[4], model=model, audit=True,
                                                  include_flux=key[4] is None or key in flux_windows)
                if last_use.get(key, i) > i:
                    pending[key] = result
                if len(entry) == 6:
                    yield entry, profile_table(dataset, start, stop, result, entry[5], extension, separator, include_iso)
                else:
                    yield entry, physical_table(dataset, start, stop, result, extension, separator, include_iso)
            else:
                result = diagnostic_data(dataset, start, stop)
                for table in ("rms", "tsys") if kind == "diagnostics" else (kind,):
                    yield entry, diagnostic_table(dataset, start, stop, result, table, extension, separator, include_iso)

    if len(ids) == 1 and kind != "diagnostics":
        _, (name, content) = next(files())
        return BytesIO(content.encode()), name, MIME_TYPES[extension]
    contents = BytesIO()
    with ZipFile(contents, "w", compression=ZIP_DEFLATED) as archive:
        names = set()
        for identifier, (name, content) in files():
            if name in names:
                epoch = dataset.observation_index(identifier) + 1
                name = f"epoch_{epoch}/{name}"
            names.add(name)
            archive.writestr(name, content.encode())
    contents.seek(0)
    archives = {"light": "light-curves", "physical-light": "light-curves", "integrated": "integrated-light-curves",
                "physical-integrated": "integrated-light-curves",
                "rms": "rms", "tsys": "tsys", "diagnostics": "diagnostics"}
    return contents, f"{archives.get(kind, 'spectra')}.zip", "application/zip"
