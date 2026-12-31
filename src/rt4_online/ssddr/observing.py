"""Bind SALSA decisions to immutable pre-folding rows in a private worker snapshot."""

from copy import copy
from dataclasses import asdict, replace
import pickle

from ncu_salsa_rt4 import programmatic
from ncu_salsa_rt4.observing_mode import (
    ModeDetection, ModeOrigin, ModeRequest, ModeSuggestion, SlotEvidence,
    detect_observing_mode, resolve_observing_mode,
)
from ncu_salsa_rt4.scientific_contracts import RawMode

from .workspace import ReviewError, Workspace


MODES = tuple(mode.value.replace("_", "-") for mode in ModeRequest)


def decision(mode, detection):
    if mode not in MODES:
        raise ReviewError("Select Auto, FS or ON/OFF.")
    choice = resolve_observing_mode(ModeRequest(mode.replace("-", "_")), detection)
    origin = {ModeOrigin.FALLBACK: "Auto fallback · indeterminate", ModeOrigin.AUTOMATIC: "Auto",
              ModeOrigin.MANUAL: "Manual"}[choice.origin]
    label = ("ON/OFF" if choice.effective == RawMode.ON_OFF else "FS") + " · " + origin
    if choice.conflict:
        label += " · detector conflict"
    return dict(asdict(choice), label=label, detection=asdict(detection))


def resolve_saved(metadata, mode):
    info = metadata.get("mode_info")
    if not info:
        raise ReviewError("Missing mode evidence. Reset and prepare the RAW again.")
    data = info["detection"]
    detection = ModeDetection(ModeSuggestion(data["suggestion"]), data["reason"], data["pairs"],
                              tuple(SlotEvidence(**slot) for slot in data["slots"]), data["slew_like_cadence"])
    return decision(mode, detection)


def geometry(prepared, bbcs, on_off):
    mode = RawMode.ON_OFF if on_off else RawMode.FREQUENCY_SWITCH
    provenance = replace(prepared.raw_provenance, requested_mode=mode)
    return replace(prepared, on_off=on_off, bbcs=bbcs, raw_provenance=provenance,
                   metadata=replace(prepared.metadata, raw_provenance=provenance))


def prepare_modes(raw, prepared, mode):
    info = decision(mode, detect_observing_mode(prepared))
    # Ask SALSA for the other grids while the ScanSet is in memory. Keep one
    # observation identity, one set of unedited rows and two small sets of axes.
    other = copy(raw)
    other.isOnOff = not prepared.on_off
    other.reduction_provenance = replace(raw.reduction_provenance, requested_mode=(
        RawMode.ON_OFF if other.isOnOff else RawMode.FREQUENCY_SWITCH))
    grids = programmatic.prepare_observation(other, registry=prepared.registry).bbcs
    alternate = geometry(prepared, grids, other.isOnOff)
    if info["effective"] == alternate.raw_provenance.requested_mode:
        prepared, alternate = alternate, prepared
    return prepared, alternate, info


def read_prepared(directory, metadata):
    with (directory / "prepared.pickle").open("rb") as stream:
        prepared = pickle.load(stream)
        if "mode_info" in metadata:
            on_off = metadata["observing_mode"] == "on-off"
            if prepared.on_off != on_off:
                prepared = geometry(prepared, pickle.load(stream), on_off)
            if prepared.raw_provenance.requested_mode != metadata["mode_info"]["effective"]:
                raise ReviewError("Inconsistent observing mode. Reset and prepare the RAW again.")
        return prepared


class DiscardRequired(ReviewError):
    """The operator must authorize discarding edits for a different geometry."""


def change_mode(workspace, mode, discard, *, pending=False):
    info = resolve_saved(workspace.metadata, mode)
    effective = info["effective"].replace("_", "-")
    if workspace.metadata["observing_mode"] == effective:
        workspace.metadata["mode_info"] = info
        return workspace
    edited = any(
        row.decisions or row.summary or row.proposals or row.factor is not None
        or row.max_tsys_k or (row.scan_fit and row.scan_fit.origin != "default")
        for row in workspace.polarizations.values()
    )
    if not discard and (pending or edited):
        raise DiscardRequired("Changing mode discards scan decisions, edits, calibration and results.")
    metadata = dict(workspace.metadata, mode_info=info, observing_mode=effective)
    metadata.update(metadata["geometries"][effective])
    metadata.pop("automation", None)
    candidate = Workspace.create(metadata, workspace.selected_bbcs)
    candidate.automatic_calibration = workspace.automatic_calibration
    candidate.tables = workspace.tables
    return candidate
