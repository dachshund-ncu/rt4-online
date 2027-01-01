"""Desktop 1.41 automatic decisions on private SALSA snapshots.

Policy adapted from SSDDR data/automation.py and data/programmatic.py.
Copyright (c) 2022 Jamnik zagłady. See factory/SSDDR-LICENSE.txt.
"""

from dataclasses import asdict, dataclass
import json
import pickle
from time import perf_counter

import numpy as np
from ncu_salsa_rt4 import programmatic as science, reduction
from ncu_salsa_rt4.calibration import manual_calibration, no_calibration
from ncu_salsa_rt4.reduced_product import ReducedProduct
from ncu_salsa_rt4.tsys import legacy_pair_reason, rejection_reason

from .archive import write_product
from .segmentation import CLASS_IDS, load_factory, translate_probabilities
from .rest import verify_binding
from .calibration_tables import X_RETIRED, band_for
from .workspace import Fit, POLARIZATIONS, PairDecision, ReviewError, apply_table


@dataclass(frozen=True)
class Settings:
    batch_size: int = 32
    max_tsys_k: float = 0
    min_span_k: float = 0
    min_continuum_fraction: float = .5
    min_continuum_span: float = .5
    scan_order: int = 10
    final_order: int = 10
    edge_fraction: float = .01
    repair_rfi: bool = True
    allow_mismatch: bool = False
    calibration: str = "inherit"

    def __post_init__(self):
        if self.calibration not in ("inherit", "none", "table", "endpoint", "retain"):
            raise ReviewError("Choose a calibration policy.")
        if type(self.allow_mismatch) is not bool or type(self.repair_rfi) is not bool:
            raise ReviewError("Check the pairing and channel repair options.")
        for value, low, high in ((self.batch_size, 1, 4096), (self.scan_order, 0, 100), (self.final_order, 0, 100)):
            if type(value) is not int or not low <= value <= high:
                raise ReviewError("Choose valid polynomial orders and inference batch size.")
        for value, high in ((self.max_tsys_k, 1e6), (self.min_span_k, 1e6), (self.min_continuum_fraction, 1),
                            (self.min_continuum_span, 1), (self.edge_fraction, .49999)):
            if type(value) not in (int, float) or not 0 <= value <= high:
                raise ReviewError("Check the scan quality, continuum and edge settings.")

    def _quality_reason(self, spectrum, temperatures=None):
        if temperatures is not None and (reason := legacy_pair_reason(temperatures, self.max_tsys_k)):
            return reason
        with np.errstate(over="ignore", invalid="ignore"):
            values = np.asarray(spectrum, dtype=np.float32)
        if not np.isfinite(values).all():
            return "Nonfinite spectral samples in float32"
        span = float(values.max()) - float(values.min())
        if span <= self.min_span_k:
            return f"Spectral span at or below {self.min_span_k:g} K"
        return ""

    def _support_reason(self, continuum, order):
        channels = np.flatnonzero(continuum)
        if len(channels) <= order:
            return f"Baseline order {order} needs at least {order + 1} continuum channels"
        if len(channels) / continuum.size < self.min_continuum_fraction:
            return "Continuum fraction below threshold"
        span = (channels[-1] - channels[0]) / max(continuum.size - 1, 1)
        if span < self.min_continuum_span:
            return "Continuum span below threshold"
        return ""


def _runs(mask, *, offset=0, inclusive=False):
    edges = np.flatnonzero(np.diff(mask, prepend=False, append=False))
    return tuple((int(first) + offset, int(stop) + offset - int(inclusive))
                 for first, stop in edges.reshape(-1, 2))


def _final_continuum(labels):
    """Keep short holes inside predicted emission out of the fit."""
    continuum = labels == 0
    for first, stop in _runs(continuum):
        if stop - first <= 3 and first > 0 and stop < labels.size and labels[first - 1] == labels[stop] == 2:
            continuum[first:stop] = False
    return continuum


def _infer(model, samples, settings, checkpoint, timings):
    start = perf_counter()
    probabilities = model.predict(samples, batch_size=settings.batch_size, checkpoint=checkpoint)
    labels = translate_probabilities(probabilities, samples.shape, model.class_ids)
    timings[model.stage] += perf_counter() - start
    return labels


def proposal(labels, settings, *, final=False):
    """Review ranges always use inclusive one-based native channel numbers."""
    continuum = _final_continuum(labels) if final else labels == 0
    order = settings.final_order if final else settings.scan_order
    reason = settings._support_reason(continuum, order)
    classes = {name: _runs(labels == value, offset=1, inclusive=True) for name, value in CLASS_IDS.items()}
    return dict(labels=classes, proposed=not reason, reason=reason, order=order,
                continuum=_runs(continuum, offset=1, inclusive=True),
                rfi=classes["rfi"] if settings.repair_rfi and not reason else ())


class NoAcceptedScans(ReviewError):
    def __init__(self, pol, bbc, reasons):
        self.issue = dict(pol=pol, bbc=bbc, reasons=reasons)
        super().__init__(f"No scans accepted for {pol}. " + " · ".join(list(dict.fromkeys(reasons))[:2]))


def reduce_scans(prepared, row, pol, model, settings, checkpoint, timings):
    row.max_tsys_k = settings.max_tsys_k
    pending, reviews = [], []
    for pair in prepared.pairs:
        checkpoint()
        checks = prepared.check_tsys(pair.index, row.bbc, max_tsys_k=row.max_tsys_k)
        reason = rejection_reason(checks) or settings._quality_reason(pair.row(row.bbc))
        reviews.append(dict(proposed=False, reason=reason))
        if not reason:
            pending.append(pair)
    if pending:
        samples = np.stack([pair.row(row.bbc) for pair in pending])
        labels = _infer(model, samples, settings, checkpoint, timings)
        for pair, values in zip(pending, labels, strict=True):
            reviews[pair.index] = proposal(values, settings)

    contributions = []
    for index, review in enumerate(reviews):
        checkpoint()
        decision = row.decisions[index] = PairDecision("rejected")
        if not review["proposed"]:
            continue
        fit = Fit(settings.scan_order, review["continuum"], settings.edge_fraction, "model")
        plan = science.ScanDecision(index, science.ScanBaseline(fit.degree, fit.bounds, fit.edge), review["rfi"])
        try:
            trace = science.reduce_scan(prepared, row.bbc, plan)
            trace.fit.fit.coverage.require_automatic_support()
            values = trace.contribution.samples
            if values.shape != trace.bbc.grid.velocity_kms.shape or not values.size or not np.isfinite(values).all():
                raise ValueError("Invalid scan contribution.")
        except (ValueError, np.linalg.LinAlgError) as exc:
            review["fallback"] = f"Fit support: {getattr(exc, 'diagnostic', str(exc))}"
            continue
        if not contributions:
            row.scan_fit = fit
        contributions.append(trace.contribution)
        decision.status = "accepted"
        decision.fit = fit
        decision.edits = (review["rfi"],) if review["rfi"] else ()
        review["support"] = _runs(trace.fit.fit.mask, offset=1, inclusive=True)
    if not contributions:
        reasons = [item.get("fallback") or item["reason"] for item in reviews]
        raise NoAcceptedScans(pol, row.bbc, reasons)
    checkpoint()
    stack = science.stack_scans(prepared, row.bbc, contributions, max_tsys_k=row.max_tsys_k)
    row.order = list(stack.accepted)
    row.proposals = dict(scans=reviews, accepted=tuple(i + 1 for i in stack.accepted))
    return stack


def finish(stack, row, model, settings, checkpoint, timings):
    labels, = _infer(model, stack.mean[None, :], settings, checkpoint, timings)
    review = row.proposals["final"] = proposal(labels, settings, final=True)
    if not review["proposed"]:
        return science.finish_stack(stack, science.FinalDecision(None))
    # SALSA takes zero-based half-open final fit ranges and inclusive RFI.
    bounds = tuple((first - 1, last) for first, last in review["continuum"])
    rfi = tuple((first - 1, last - 1) for first, last in review["rfi"])
    fit = reduction.FinalBaseline(settings.final_order, bounds, settings.edge_fraction)
    checkpoint()
    try:
        final = science.finish_stack(stack, science.FinalDecision(fit, rfi))
        final.baseline_fit.coverage.require_automatic_support()
    except reduction.BaselineSupportError as exc:
        review["fallback"] = f"Final edits skipped: {exc.diagnostic}"
        return science.finish_stack(stack, science.FinalDecision(None))
    review["support"] = _runs(final.baseline_fit.mask, offset=1, inclusive=True)
    # Store exact native centers for replay by the manual velocity editor.
    axis = stack.bbc.grid.velocity_kms

    def velocities(intervals):
        return tuple((float(axis[a - 1]), float(axis[b - 1])) for a, b in intervals)

    row.final = (velocities(review["rfi"]),) if rfi else ()
    row.final += (Fit(settings.final_order, velocities(review["continuum"]), settings.edge_fraction, "model"),)
    return final


def calibrate(workspace, row, pol, final, policy):
    if policy == "retain":
        if row.retired_calibration:
            raise ReviewError(X_RETIRED)
        if row.factor is None:
            raise ReviewError(f"{pol} has no saved coefficient to retain.")
        if row.table is None:
            return manual_calibration(row.factor)
        return row.table.evaluate(rest_mhz=final.bbc.rest_mhz, observation_mjd=final.observation.observation_mjd,
                                  polarization=pol)
    if not workspace.automatic_calibration or (policy == "inherit" and band_for(workspace.frequency(pol)) is None):
        row.set_calibration(None)
        return no_calibration()
    try:
        return apply_table(workspace, row, pol, required=True, use_nearest=policy == "endpoint")
    except ValueError as exc:
        raise ReviewError(f"{pol} calibration failed. {exc} Check the tables, allow endpoints or choose K.") from exc


def reduce_automatic(prepared, workspace, settings, checkpoint, progress):
    if None in workspace.selected_bbcs:
        raise ReviewError("A selected BBC is unavailable. Check the LHC and RHC slots.")
    if workspace.grid_warning:
        if not settings.allow_mismatch:
            raise ReviewError(workspace.grid_warning + " Explicit permission is required.")
        workspace.index_pairing = workspace.selected_bbcs
    checkpoint()
    progress("Checking factory models")
    start = perf_counter()
    models, identity = load_factory()
    timings = dict(models=perf_counter() - start, scan=0., final=0.)
    workspace.metadata["automation"] = dict(model=identity, settings=asdict(settings))
    workspace.rhc_unlocked = True
    products = []
    for pol in POLARIZATIONS:
        checkpoint()
        row = workspace.pol(pol)
        progress(f"{pol} scan segmentation and fitting")
        stack = reduce_scans(prepared, row, pol, models["scan"], settings, checkpoint, timings)
        checkpoint()
        if prepared.on_off:
            row.proposals["final"] = dict(reason="ON–OFF uses the unedited stack mean.")
            final = science.finish_stack(stack, science.FinalDecision(None))
        else:
            progress(f"{pol} final segmentation and fitting")
            final = finish(stack, row, models["final"], settings, checkpoint, timings)
        checkpoint()
        progress(f"{pol} calibration")
        calibration = calibrate(workspace, row, pol, final, settings.calibration)
        row.proposals["calibration"] = dict(factor=row.factor, method=calibration.method, table=row.table_details)
        products.append(science.calibrate_final(final, pol, calibration))
        row.confirmed = row.summary = True
    workspace.stage = "Export"
    if workspace.export_block:
        raise ReviewError(workspace.export_block)
    return ReducedProduct(prepared.metadata, *products, allow_grid_mismatch=settings.allow_mismatch), timings


def run_candidate(directory, producer_release):
    """Private worker protocol. The parent alone may publish the candidate."""
    def checkpoint():
        if (directory / "cancel").exists():
            raise ReviewError("Automatic reduction cancelled.")

    def progress(stage):
        path = directory / "next-stage"
        path.write_text(stage, encoding="utf-8")
        path.replace(directory / "stage")

    with (directory / "auto.pickle").open("rb") as source:
        workspace, settings = pickle.load(source)
    from .observing import read_prepared
    prepared = read_prepared(directory / "review", workspace.metadata)
    verify_binding(prepared, workspace)
    try:
        product, timings = reduce_automatic(prepared, workspace, settings, checkpoint, progress)
    except NoAcceptedScans as exc:
        # Keep the failed candidate private. Only its diagnostic crosses the worker boundary.
        (directory / "issue.json").write_text(json.dumps(exc.issue))
        raise
    checkpoint()
    progress("Writing FITS")
    write_product(product, directory / "result.fits", producer_release)
    checkpoint()
    with (directory / "candidate.pickle").open("xb") as target:
        pickle.dump((workspace, timings), target, protocol=pickle.HIGHEST_PROTOCOL)
