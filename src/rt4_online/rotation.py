"""Transactional native sample edits. Positive channel counts move samples left."""

from copy import copy
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from fitsio import FITS
from ncu_salsa_rt4 import FitsSpectrum
from ncu_salsa_rt4.fits_spectrum import EDGE_CHANNELS
from ncu_salsa_rt4.noise import CLIPPED_NOISE, clipped_noise, fits_noise, reduced_regions
import numpy as np

from .archive import ArchiveMember
from .datasets import ViewerError

FIELDS = {"I": "i_tab", "V": "v_tab", "LHC": "lhc_tab", "RHC": "rhc_tab"}
RMS = ("rmsIhc", "rmsVhc", "rmsLhc", "rmsRhc")


@dataclass(frozen=True, slots=True)
class Shifts:
    left: int = 0
    right: int = 0
    # Like Desktop, freeze both Stokes when either is edited independently.
    # Each tuple addresses the two original hands used by that Stokes row.
    i: tuple | None = None
    v: tuple | None = None

    def turn(self, pol, k, n):
        k %= n
        if not k:
            return self
        both = pol == "both"
        left = (self.left + k * (both or pol == "LHC")) % n
        right = (self.right + k * (both or pol == "RHC")) % n
        if self.i is None and pol not in ("I", "V"):
            return Shifts(left, right)

        def shift(saved, selected):
            pair = saved or (self.left, self.right)
            return tuple((x + k) % n for x in pair) if both or selected else pair

        return Shifts(left, right, shift(self.i, pol == "I"), shift(self.v, pol == "V"))

    def relative(self, n):
        if self.i is not None:
            return [[(a - self.left) % n, (b - self.right) % n] for a, b in (self.i, self.v)]


ORIGINAL = Shifts()


def shifts(spectrum):
    return getattr(spectrum, "rotation", ORIGINAL)


def deterministic(spectrum, pol, indices):
    """Fixed reader padding moves with its samples. Measured zeros never become padding."""
    state = shifts(spectrum)
    n = len(spectrum.velocity_table)
    edges = getattr(spectrum, "rotation_base", spectrum).zeroed_edges

    def fixed(offset):
        source = (indices + offset) % n
        return (source < edges) | (source >= n - edges)

    if pol == "LHC":
        return fixed(state.left)
    if pol == "RHC":
        return fixed(state.right)
    left, right = (state.i if pol == "I" else state.v) or (state.left, state.right)
    return fixed(left) & fixed(right)


def materialize(current, state):
    base = getattr(current, "rotation_base", current)
    if state == ORIGINAL:
        return base
    if not all(np.isfinite(getattr(base, field)).all() for field in FIELDS.values()):
        raise ViewerError("missing_samples", "Rotation requires finite native samples in all polarizations.")
    # SALSA owns the axis and calibration. This shallow copy retains that
    # metadata and unedited hands while isolating the new samples and noise.
    row = copy(base)
    row.rotation_base, row.rotation = base, state
    row.zeroed_edges = 0
    row.lhc_tab = np.roll(base.lhc_tab, -state.left) if state.left else base.lhc_tab
    row.rhc_tab = np.roll(base.rhc_tab, -state.right) if state.right else base.rhc_tab
    for field, frozen in (("i_tab", state.i), ("v_tab", state.v)):
        left, right = row.lhc_tab, row.rhc_tab
        if frozen:
            left = np.roll(base.lhc_tab, -frozen[0])
            right = np.roll(base.rhc_tab, -frozen[1])
        values = (left + right if field == "i_tab" else right - left) / 2.
        if not np.isfinite(values).all():
            raise ViewerError("invalid_stokes", "These hands cannot produce finite Stokes samples.")
        setattr(row, field, values)
    samples = [getattr(row, field) for field in FIELDS.values()]
    for values in samples:
        values.flags.writeable = False
    if row.noise_estimator == CLIPPED_NOISE:
        windows = reduced_regions(len(row.i_tab))
        row.noise_diagnostics = tuple(clipped_noise(v, windows, diagnostics=True) for v in samples)
        errors = (item.noise_std for item in row.noise_diagnostics)
    else:
        errors = (fits_noise(v, estimator=row.noise_estimator) for v in samples)
    for name, value in zip(RMS, errors, strict=True):
        setattr(row, name, value)
    return row


def selected(dataset, body):
    if body["action"] == "undo":
        key = body["observation_id"]
        dataset.observation_index(key)
        return (key,)
    if body["action"] == "undo_all":
        return tuple(dataset.rotation_history)
    first = dataset.observation_index(body["first"])
    last = dataset.observation_index(body["last"])
    if first > last:
        raise ViewerError("range", "Select an ordered observation range.", 400)
    return dataset.observation_ids[first:last + 1]


def update(dataset, changes, history):
    # Only references to unaffected rows are copied. Do not retain obsolete
    # sample or noise caches in the undo log.
    rows = list(dataset._spectra)
    for key, row in changes.items():
        rows[dataset.observation_index(key)] = row
    result = replace(dataset, _spectra=tuple(rows), rotation_history=history)
    live = result._resolutions
    result._desktop_noise_cache.update({k: v for k, v in dataset._desktop_noise_cache.copy().items() if k[0] in live})
    return result


@dataclass(frozen=True, slots=True)
class Step:
    """Immutable stack node. Revisions share all unchanged tails, never samples."""
    channels: int
    pol: str
    before: Shifts
    previous: "Step | None"


def hand_history(head):
    # Explicit recalculation discards independent I/V, even when interleaved
    # with circular edits. No later undo may silently resurrect those rows.
    kept = []
    while head:
        if head.pol not in ("I", "V"):
            kept.append(head)
        head = head.previous
    for step in reversed(kept):
        head = Step(step.channels, step.pol, Shifts(step.before.left, step.before.right), head)
    return head


def edit(dataset, body):
    action = body["action"]
    history = dataset.rotation_history.copy()
    changes = {}
    for key in selected(dataset, body):
        row = dataset.spectrum(key)
        old = shifts(row)
        head = history.get(key)
        if action == "rotate":
            new = old.turn(body["pol"], body["channels"], len(row.velocity_table))
            if new == old:
                continue
            head = Step(body["channels"], body["pol"], old, head)
        elif action == "recalculate":
            if old.i is None:
                continue
            new = Shifts(old.left, old.right)
            head = hand_history(head)
        elif action == "undo":
            if not head:
                raise ViewerError("no_undo", "This observation has no unsaved rotation.")
            new, head = head.before, head.previous
        elif action == "undo_all":
            new, head = ORIGINAL, None
        else:
            raise ViewerError("invalid_action", "Unknown spectrum edit.", 400)
        if head:
            history[key] = head
        else:
            history.pop(key, None)
        changes[key] = materialize(row, new)
    if not changes:
        return dataset, ()
    return update(dataset, changes, history or {}), tuple(changes)


def original_bytes(row):
    template = row.rotation_template
    if isinstance(template, ArchiveMember):
        return template.verified_bytes()
    if isinstance(template, bytes):
        return template
    stream, lock, start, size = template
    with lock:
        stream.seek(start)
        data = stream.read(size)
    if len(data) != size:
        raise ViewerError("template", "Incomplete private FITS template.")
    return data


def product(row):
    """Write the two interiors only, then verify every physical and decoded sample."""
    if shifts(row).i is not None:
        raise ViewerError("independent_stokes", "Recalculate I and V from the hands before writing FITS.")
    with TemporaryDirectory() as directory:
        path = Path(directory) / "product.fits"
        path.write_bytes(original_bytes(row))
        interior = slice(EDGE_CHANNELS, -EDGE_CHANNELS)
        expected = {}
        with FITS(str(path), "rw") as hdus:
            table = hdus[1]
            header = table.read_header()
            for column, values in (("Pol 1", row.lhc_tab), ("Pol 2", row.rhc_tab)):
                physical = table.read_column(column)
                physical[interior] = values[::-1][interior]
                expected[column] = physical
                table.write_column(column, physical[interior].copy(), firstrow=EDGE_CHANNELS)
            if "CHECKSUM" in header or "DATASUM" in header:
                table.write_checksum()
        with FITS(str(path)) as hdus:
            for column, physical in expected.items():
                if not np.array_equal(hdus[1].read_column(column), physical):
                    raise ViewerError("verification", "Physical FITS sample verification failed.")
        saved = FitsSpectrum(str(path), noise_estimator=row.noise_estimator)
        if not np.array_equal(row.velocity_table, saved.velocity_table) or row.mjd != saved.mjd:
            raise ViewerError("verification", "FITS observation metadata changed.")
        for field in FIELDS.values():
            values = getattr(row, field).copy()
            values[:EDGE_CHANNELS] = values[-EDGE_CHANNELS:] = 0
            if not np.array_equal(values, getattr(saved, field)):
                raise ViewerError("verification", "FITS read-back differs from the final masked spectrum.")
            getattr(saved, field).flags.writeable = False
        saved.fits_input = None
        saved.velocity_table.flags.writeable = False
        saved.fits_original_fname = row.fits_original_fname
        saved.viewer_properties = row.viewer_properties
        saved.rotation_template = path.read_bytes()
        return saved


def template_size(row):
    template = row.rotation_template
    if isinstance(template, ArchiveMember):
        return template.size_bytes
    return len(template) if isinstance(template, bytes) else template[-1]
