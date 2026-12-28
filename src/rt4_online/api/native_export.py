"""Revision-bound long tables, independent of display sampling and color statistics."""

from csv import writer
from importlib.metadata import version
from io import StringIO
import json
from math import isfinite
from zipfile import ZIP_DEFLATED, ZipFile

from ncu_salsa_rt4.fits_spectrum import EDGE_CHANNELS
from ncu_salsa_rt4.noise import CLIPPED_NOISE, desktop_default_regions, reduced_regions

from ..datasets import ViewerError
from .analysis import epoch_slice, native_interval
from .exports import FLUX_FIELDS, decimal_year
from .services import POLARIZATIONS, SAMPLE_ARRAYS
from .units import observation_unit


def selection(dataset, options):
    if options == {"mode": "full"}:
        return 0, len(dataset.observation_ids), None
    if options.get("mode") != "range" or set(options) != {"mode", "first", "last", "velocity_min", "velocity_max"}:
        raise ViewerError("invalid_export", "Choose the whole dataset or specify both epochs and velocities.", 400)
    start, stop = epoch_slice(dataset, options["first"], options["last"])
    try:
        low, high = float(options["velocity_min"]), float(options["velocity_max"])
    except (TypeError, ValueError, OverflowError):
        low = high = float("nan")
    if not (isfinite(low) and isfinite(high) and low <= high):
        raise ViewerError("invalid_velocity", "Specify finite, ordered velocity bounds in km/s.", 400)
    return start, stop, (low, high)


def interval(axis, bounds):
    if bounds is None:
        return 0, len(axis), "full_native"
    low, high = bounds
    first, end = native_interval(axis, low, high)
    if first == end:
        return first, end, "unavailable"
    if low < min(axis[0], axis[-1]) or high > max(axis[0], axis[-1]):
        return first, end, "partial"
    return first, end, "covered"


def number(value):
    return float(value) if value is not None and isfinite(value) else "nan"


def observations(dataset, start, stop, bounds, archived):
    yield ("nr", "observation_id", "filename", "OBJECT", "time_in_isoformat", "MJD", "rest_frequency_hz",
           "axis_policy", "unit", "archived_flag", "native_count", "first_channel", "last_channel", "count",
           "coverage", "noise_windows", *(f"{p}_error" for p in POLARIZATIONS),
           *(f"{p}_rejected_passes" for p in POLARIZATIONS))
    clipped = dataset.noise_estimator == CLIPPED_NOISE
    for i in range(start, stop):
        oid = dataset.observation_ids[i]
        spectrum = dataset._spectra[i]
        axis = spectrum.velocity_table
        first, end, coverage = interval(axis, bounds)
        windows = (reduced_regions if clipped else desktop_default_regions)(len(axis))
        diagnostics = spectrum.noise_diagnostics if clipped else ()
        yield (i + 1, oid, spectrum.fits_original_fname, spectrum.sourcename, spectrum.isotime,
               float(spectrum.mjd), spectrum._rest_frequency_hz, spectrum.input_axis.convention,
               observation_unit(spectrum), int(oid in archived), len(axis), first + 1 if end > first else "",
               end if end > first else "", end - first, coverage, json.dumps(windows),
               *(number(dataset.desktop_noise(spectrum, field)) for field in SAMPLE_ARRAYS.values()),
               *(json.dumps([[r.rejected, r.iterations] for r in estimate.regions]) for estimate in diagnostics),
               *([""] * (len(POLARIZATIONS) - len(diagnostics))))


def samples(dataset, start, stop, bounds):
    yield ("nr", "time_in_isoformat", "MJD", "year", "channel", "V_lsr (km/s)", *FLUX_FIELDS,
           "observation_id", "rest_frequency_hz", "unit", "coverage", "edge_zeroed")
    # Amortize Astropy's UTC setup without allocating a time array for the whole revision.
    for block in range(start, stop, 128):
        spectra = dataset._spectra[block:min(stop, block + 128)]
        years = decimal_year([s.isotime for s in spectra])
        for i, (spectrum, year) in enumerate(zip(spectra, years), block):
            axis = spectrum.velocity_table
            first, end, coverage = interval(axis, bounds)
            if first == end:
                continue
            prefix = (i + 1, spectrum.isotime, float(spectrum.mjd), float(year))
            suffix = (dataset.observation_ids[i], spectrum._rest_frequency_hz, observation_unit(spectrum), coverage)
            intensity, circular, left, right = (getattr(spectrum, field) for field in SAMPLE_ARRAYS.values())
            ri, rv, rl, rr = (number(dataset.desktop_noise(spectrum, field)) for field in SAMPLE_ARRAYS.values())
            for j in range(first, end):
                yield (*prefix, j + 1, float(axis[j]), number(intensity[j]), ri, number(circular[j]), rv,
                       number(left[j]), rl, number(right[j]), rr, *suffix,
                       int(j < EDGE_CHANNELS or j >= len(axis) - EDGE_CHANNELS))


class _Sink:
    """Non-seekable ZIP output. Drain after each bounded CSV block."""

    def __init__(self):
        self.buffer = bytearray()

    def write(self, data):
        self.buffer.extend(data)
        return len(data)

    def flush(self):
        pass

    def drain(self):
        if self.buffer:
            yield bytes(self.buffer)
            self.buffer.clear()


def native_zip(dataset, revision, start, stop, bounds, archived=frozenset()):
    sink = _Sink()
    metadata = dict(format="rt4-native-1", dataset_id=dataset.id, revision=revision,
                    rt4_online=version("rt4-online"), salsa=version("ncu-salsa-rt4"),
                    first_epoch=start + 1, last_epoch=stop, inclusive_centers_kms=bounds,
                    velocity="radio LSRK km/s", time="UTC", zeroed_per_edge=EDGE_CHANNELS,
                    **dataset.noise_provenance())
    with ZipFile(sink, "w", ZIP_DEFLATED, compresslevel=1) as archive:
        archive.writestr("selection.json", json.dumps(metadata, allow_nan=False))
        yield from sink.drain()
        for name, rows in (("observations.csv", observations(dataset, start, stop, bounds, archived)),
                           ("samples.csv", samples(dataset, start, stop, bounds))):
            block = StringIO()
            csv = writer(block, lineterminator="\n")
            with archive.open(name, "w", force_zip64=True) as member:
                for row in rows:
                    csv.writerow(row)
                    if block.tell() >= 65536:
                        member.write(block.getvalue().encode())
                        block.seek(0)
                        block.truncate()
                        yield from sink.drain()
                member.write(block.getvalue().encode())
            yield from sink.drain()
    yield from sink.drain()
