"""Prepare private snapshots and delegate interactive science to SALSA."""

from collections import OrderedDict
from dataclasses import asdict, dataclass, field, replace
import json
from pathlib import Path
import pickle

import numpy as np
from ncu_salsa_rt4 import reduction
from ncu_salsa_rt4.calibration import UnscaledSpectrum, apply_calibration, manual_calibration, no_calibration
from ncu_salsa_rt4.programmatic import observation_diagnostics
from ncu_salsa_rt4.reduced_product import ProductPolarization, ReducedProduct, SelectionProvenance

from .observing import prepare_modes, read_prepared
from .archive import MAX_REVIEW_BYTES, prepare_archive, write_product
from .rest import DEFAULT_POLICY, bbc_details, binding, verify_binding
from .calibration_tables import X_RETIRED
from .workspace import Fit, POLARIZATIONS, PairDecision, ReviewError


def pairs_metadata(prepared):
    return [dict(id=f"{pair.observation_id}.{pair.index}", number=pair.index + 1,
                 members=[dict(name=member.filename, utc=member.utc) for member in pair.members])
            for pair in prepared.pairs]


def geometry_metadata(prepared):
    bbcs = [bbc for bbc in prepared.bbcs if np.isfinite(bbc.grid.velocity_kms).all()
            and np.all(np.diff(bbc.grid.velocity_kms) > 0) and bbc.grid.velocity_kms.size > 50]
    if not bbcs:
        raise ReviewError("The observation has no usable BBC grid.")
    return dict(
        bbcs=[dict(slot=bbc.slot, hardware=int(bbc.hardware_id) if bbc.hardware_id is not None else None,
                   rest_mhz=float(bbc.rest_mhz), rest=bbc_details(prepared, bbc.slot),
                   velocity_kms=float(bbc.systemic_kms)) for bbc in bbcs],
        compatible=[[left.slot, right.slot] for left in bbcs for right in bbcs
                    if reduction.grid_differences(left.grid, right.grid) is None],
    )


def prepare_review(archive: Path, directory: Path, *, on_off=None, rest_policy=DEFAULT_POLICY):
    mode = "auto" if on_off is None else "on-off" if on_off else "frequency-switch"
    raw, initial = prepare_archive(archive, on_off=bool(on_off), rest_policy=rest_policy)
    prepared, alternate, info = prepare_modes(raw, initial, mode)
    geometries = {item.raw_provenance.requested_mode.value.replace("_", "-"): geometry_metadata(item)
                  for item in (prepared, alternate)}
    effective = info["effective"].replace("_", "-")
    bbcs = prepared.bbcs
    directory.mkdir()
    diagnostics = observation_diagnostics(prepared)

    def reading_data(check):
        # Private metadata travels via strict JSON. Preserve nonfinite readings for diagnosis.
        reading = check.reading
        return dict(asdict(reading), measured_k=repr(reading.measured_k))

    metadata = dict(
        tsys_readings={str(bbc.slot): [[reading_data(c) for c in prepared.check_tsys(pair.index, bbc.slot)]
                                      for pair in prepared.pairs] for bbc in bbcs},
        observing_mode="on-off" if prepared.on_off else "frequency-switch",
        rest=binding(prepared), source=prepared.metadata.source, utc=prepared.metadata.first_utc,
        mjd=float(prepared.metadata.observation_mjd),
        channels=prepared.pairs[0].row(bbcs[0].slot).size, pairs=pairs_metadata(prepared),
        geometries=geometries, mode_info=info, **geometries[effective],
        diagnostics=dict(scan_hours=numbers(diagnostics.scan_hours), pair_hours=numbers(diagnostics.pair_hours),
                         tsys=numbers(prepared.raw_tsys_k.T), amplitude=numbers(diagnostics.total_amplitude)),
    )
    # The worker owns these snapshots. The upload API accepts RAW bytes only.
    with (directory / "prepared.pickle").open("xb") as target:
        pickle.dump(prepared, target, protocol=pickle.HIGHEST_PROTOCOL)
        pickle.dump(alternate.bbcs, target, protocol=pickle.HIGHEST_PROTOCOL)
    native = np.stack([scan.spectr_bbc_final for scan in raw.scans])
    np.save(directory / "native.npy", native, allow_pickle=False)
    (directory / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")


def numbers(values):
    return np.where(np.isfinite(values), values, None).tolist()


def chart(axis, label, unit, *rows):
    return dict(x=numbers(axis), axis=label, unit=unit,
                traces=[dict(name=name, samples=numbers(values)) for name, values in rows if values is not None])


def interpolate(samples, intervals, *, offset=0):
    mask = reduction.channel_mask(samples.size, intervals, offset=offset)
    return reduction.interpolate_channels(samples, mask) if mask.any() else samples


def scan_samples(pair, bbc, edits):
    edited = pair.row(bbc)
    for intervals in edits:
        edited = interpolate(edited, intervals, offset=1)
    return edited


def scan_trace(pair, bbc, decision, *, on_off):
    edited = scan_samples(pair, bbc, decision.edits)
    fit = decision.fit
    result = reduction.fit_scan_residual(edited, fit.bounds, fit.degree, edge_fraction=fit.edge, on_off=on_off) if fit else None
    if result is None:
        return edited, None, None, None, None
    return (edited, result.fit.baseline, result.contribution,
            np.where(result.fit.mask, edited, np.nan), reduction.scan_residual_rms(result.fit.residual))


def support(axis, samples, fit):
    if samples is None:
        return None
    c = reduction.baseline_coverage(axis, np.isfinite(samples), fit.degree)
    return dict(origin=fit.origin, degree=c.order, count=c.count, channels=c.size, first=c.first,
                last=c.last, outside=c.outside_fraction, risky=c.risky)


def finish_trace(axis, mean, operations, *, fit_axis=None):
    corrected = mean
    baseline = None
    continuum = None
    removed = np.zeros(axis.size, dtype=bool)
    for step in operations:
        if isinstance(step, Fit):
            if step.bounds is None:
                # A pre-RT4-073 null decision meant these literal channels.
                bounds = (((10, 900), (1100, 2038)) if step.origin == "saved"
                          else reduction.default_final_ranges(axis.size))
            else:
                intervals = reduction.velocity_intervals(axis, step.bounds)
                if not intervals:
                    raise ReviewError("The selected fit intervals contain no velocity samples.")
                bounds = [(first, last + 1) for first, last in intervals]
            fit_mask = reduction.channel_mask(axis.size, bounds, inclusive=False)
            fit = reduction.fit_baseline(axis if fit_axis is None else fit_axis, corrected, fit_mask,
                                         step.degree, edge_fraction=step.edge)
            continuum = np.where(fit.mask, corrected, np.nan)
            baseline, corrected = fit.baseline, fit.residual
        else:
            mask = reduction.channel_mask(axis.size, reduction.velocity_intervals(axis, step))
            if mask.any():
                corrected = reduction.interpolate_channels(corrected, mask)
                removed |= mask
    return corrected, baseline, continuum, removed


@dataclass
class PolarizationCache:
    accepted: dict = field(default_factory=dict)
    scans: OrderedDict = field(default_factory=OrderedDict)
    stack: tuple | None = None
    final: tuple | None = None
    product: tuple | None = None

    def prune(self, row):
        self.accepted = {i: value for i, value in self.accepted.items()
                         if i in row.order and value[0] == self.key(row, i)}
        for index, key in tuple(self.scans):
            if key != self.key(row, index):
                del self.scans[index, key]
        signature = self.stack_key(row)
        if self.stack and self.stack[0] != signature:
            self.stack = self.final = self.product = None
        if self.final and self.final[0] != (signature, row.final):
            self.final = self.product = None
        if self.product and self.product[0] != (signature, row.final, row.factor, row.table):
            self.product = None

    @staticmethod
    def decision(row, index):
        decision = row.decisions.get(index, PairDecision())
        return decision if decision.fit is not None else replace(decision, fit=row.scan_fit)

    @staticmethod
    def key(row, index):
        decision = PolarizationCache.decision(row, index)
        return row.bbc, decision.fit, decision.edits

    def stack_key(self, row):
        return row.bbc, tuple((index, self.key(row, index)) for index in row.order)

    def scan_view(self, prepared, row, index):
        key = index, self.key(row, index)
        if key not in self.scans:
            self.scans[key] = scan_trace(prepared.pair(index), row.bbc, self.decision(row, index),
                                         on_off=prepared.on_off)
            if len(self.scans) > 8:
                self.scans.popitem(last=False)
        self.scans.move_to_end(key)
        result = self.scans[key]
        if index in row.order:
            self.accepted[index] = key[1], result[2]
        return result

    def stack_view(self, prepared, row):
        for index in row.order:
            prepared.require_tsys(index, row.bbc, max_tsys_k=row.max_tsys_k)
        key = self.stack_key(row)
        if self.stack is None or self.stack[0] != key:
            samples = []
            for index in row.order:
                if index not in self.accepted:
                    self.scan_view(prepared, row, index)
                samples.append(self.accepted[index][1])
            count = prepared.bbc(row.bbc).grid.velocity_kms.size
            self.stack = key, reduction.stack_mean(samples, channel_count=count)
        return self.stack[1]

    def final_view(self, prepared, row):
        mean = self.stack_view(prepared, row)
        key = self.stack[0], row.final
        if self.final is None or self.final[0] != key:
            bbc = prepared.bbc(row.bbc)
            self.final = key, finish_trace(bbc.grid.velocity_kms, mean, row.final, fit_axis=bbc.fit_velocity_kms)
        return self.final[1]

    def product_row(self, prepared, row, pol):
        corrected = self.final_view(prepared, row)[0]
        if row.retired_calibration:
            raise ReviewError(X_RETIRED)
        key = (*self.final[0], row.factor, row.table)
        if self.product is None or self.product[0] != key:
            bbc = prepared.bbc(row.bbc)
            if row.table is not None:
                calibration = row.table.evaluate(rest_mhz=bbc.rest_mhz, observation_mjd=prepared.metadata.observation_mjd,
                                                 polarization=pol)
            else:
                calibration = no_calibration() if row.factor is None else manual_calibration(row.factor)
            spectrum = apply_calibration(UnscaledSpectrum(corrected, amplitude_unit="K"), calibration)
            selection = SelectionProvenance(
                prepared.identity.observation_id, bbc.slot, prepared.rest_policy, tuple(row.order),
                prepared.tuning_diagnostics(bbc.slot, row.order), prepared.registry.digest,
            )
            self.product = key, ProductPolarization(spectrum, bbc.grid, bbc_slot=bbc.slot,
                                                     systemic_kms=bbc.systemic_kms, hardware_id=bbc.hardware_id,
                                                     first_tsys_mk=bbc.first_tsys_mk, selection=selection)
        return self.product[1]


def combined_product(prepared, workspace, cache):
    rows = [cache[name].product_row(prepared, workspace.polarizations[name], name) for name in POLARIZATIONS]
    return ReducedProduct(prepared.metadata, *rows, allow_grid_mismatch=workspace.grid_warning is not None)


def export_scans(path, prepared, workspace, pol):
    rows = {row.bbc: row for row in workspace.polarizations.values()}
    active = workspace.pol(pol)
    rows[active.bbc] = active
    with path.open("xb") as target:
        target.write(b"[")
        for pair in prepared.pairs:
            data = {}
            for bbc in prepared.bbcs:
                row = rows.get(bbc.slot)
                decision = row.decisions.get(pair.index) if row else None
                data[f"BBC_{bbc.slot}"] = numbers(scan_samples(pair, bbc.slot, decision.edits if decision else ()))
            if pair.index:
                target.write(b",")
            target.write(json.dumps(data, separators=(",", ":"), allow_nan=False).encode("ascii"))
            if target.tell() >= MAX_REVIEW_BYTES - 1:
                raise ReviewError("The scan JSON exceeds the workspace storage limit.")
        target.write(b"]")


def worker_output(directory, prepared, workspace, cache, view, pol, index, producer_release, parts=None):
    if view == "scans":
        export_scans(directory / "scans.json", prepared, workspace, pol)
        return {}
    for name in POLARIZATIONS:
        cache[name].prune(workspace.polarizations[name])
    if view == "export":
        if workspace.export_block:
            raise ReviewError(workspace.export_block)
        write_product(combined_product(prepared, workspace, cache), directory / "reduced.fits", producer_release)
        return {}
    if view == "combined":
        result = {}
        for name in POLARIZATIONS:
            row = workspace.polarizations[name]
            if row.confirmed:
                product = cache[name].product_row(prepared, row, name)
                result[name] = chart(product.grid.velocity_kms, "Radio LSR velocity (km/s)", product.spectrum.amplitude_unit,
                                     (name, product.spectrum.samples))
        if workspace.export_block is None:
            product = combined_product(prepared, workspace, cache)
            unit = product.lhc.spectrum.amplitude_unit
            result["combined"] = chart(product.lhc.grid.velocity_kms, "Velocity (km/s)", unit,
                                       ("I", product.stokes.i), ("V", product.stokes.v),
                                       ("LHC", product.lhc.spectrum.samples), ("RHC", product.rhc.spectrum.samples))
            if product.grid_differences is not None:
                result["combined"]["traces"][-1]["x"] = numbers(product.rhc.grid.velocity_kms)
        return result
    row = workspace.pol(pol)
    bbc = row.bbc
    if bbc is None:
        raise ReviewError(f"Select the {pol} BBC before opening a preview.")
    axis = prepared.bbc(bbc).grid.velocity_kms
    science = cache[pol]
    mean = science.stack_view(prepared, row) if view == "final" else None
    if view == "final":
        corrected, baseline, continuum, removed = science.final_view(prepared, row)
        scaled = science.product_row(prepared, row, pol).spectrum
        overlays = []
        if baseline is not None:
            for name, samples, points in (("Samples used in last fit", continuum, True),
                                          ("Last fitted polynomial", baseline, False)):
                present = np.isfinite(samples)
                calibrated = np.full(samples.shape, np.nan)
                calibrated[present] = apply_calibration(
                    UnscaledSpectrum(samples[present], amplitude_unit="K"), scaled.calibration).samples
                overlays.append(dict(name=name, samples=numbers(calibrated), points=points,
                                     color="--fit-color", initially_hidden=True))
        if removed.any():
            overlays.append(dict(name="Applied RFI channels", samples=numbers(np.where(removed, scaled.samples, np.nan)),
                                 color="--stack-color", points=True, initially_hidden=True))
        date = prepared.metadata.observation_mjd
        epoch = chart(np.array([date - 0.5, date, date + 0.5]), "MJD · highlighted point at observation epoch", "Jy/K",
                      ("Observation epoch", np.array([np.nan, row.factor if row.factor is not None else np.nan, np.nan])))
        epoch["traces"][0].update(points=True, size=5, color="--fit-color")
        calibration = scaled.calibration
        table = calibration.table
        if table is not None:
            dates, factors = table.curve.samples
            epoch["traces"].insert(0, dict(name="Calibration table", x=numbers(dates), samples=numbers(factors),
                                          color="--blue"))
        elif row.factor is None:
            epoch["domain"] = [0, 1]
        calibrated = chart(axis, "Velocity (km/s)", scaled.amplitude_unit, ("Current spectrum", scaled.samples))
        calibrated["traces"].extend(overlays)
        last = next((step for step in reversed(row.final) if isinstance(step, Fit)), None)
        return dict(support=support(prepared.bbc(bbc).fit_velocity_kms, continuum, last),
                    final=chart(axis, "Radio LSR velocity (km/s)", "K", ("Stack mean", mean),
                                ("Baseline", baseline), ("Corrected", corrected)),
                    calibrated=calibrated,
                    epoch=epoch, calibration=dict(method=calibration.method, factor=row.factor,
                                                 epochs=list(table.epochs) if table else None,
                                                 coverage=table.curve.coverage_mjd if table else None,
                                                 observation_mjd=table.observation_mjd if table else None))
    output = {"statistics": {}}
    if parts is None or "scan" in parts or "members" in parts:
        pair = prepared.pair(index)
        channels = np.arange(1, pair.row(bbc).size + 1)
    if parts is None or "members" in parts:
        on, off = pair.members
        native = np.load(directory / "native.npy", mmap_mode="r", allow_pickle=False)
        names = ("ON", "OFF") if prepared.on_off else ("First scan", "Second scan")
        output["members"] = chart(channels, "Native channel", "mK", (names[0], native[on.index, bbc - 1]),
                                  (names[1], native[off.index, bbc - 1]))
    if parts is None or "scan" in parts:
        if not np.isfinite(pair.row(bbc)).all() and any(
                c.reason for c in prepared.check_tsys(index, bbc, max_tsys_k=row.max_tsys_k)):
            # An invalid raw temperature may make the spectrum impossible to fit.
            # Keep the native traces and Tsys readout available for inspection.
            edited, baseline, corrected, continuum, rms = pair.row(bbc), None, None, None, None
        else:
            edited, baseline, corrected, continuum, rms = science.scan_view(prepared, row, index)
        # Desktop shows the unfolded fit separately from the folded contribution.
        output["unfolded"] = chart(channels, "Channel (one-based)", "K", ("Scan", edited),
                                   ("Fit samples", continuum), ("Baseline", baseline))
        output["support"] = support(channels, continuum, science.decision(row, index).fit)
        output["statistics"]["rms"] = rms if rms is not None and np.isfinite(rms) else None
        output["comparison"] = chart(np.arange(axis.size), "Stack channel (zero-based)", "K",
                                     ("Current residual", corrected))
        if parts is None:
            output["pair"] = chart(channels, "Native channel", "K", ("Pair difference", pair.row(bbc)),
                                   ("Edited pair", edited if row.decisions.get(index) and row.decisions[index].edits else None),
                                   ("Baseline", baseline), ("Corrected residual", corrected))
            if corrected is not None and not prepared.on_off:
                output["pair"]["traces"][-1]["x"] = numbers(np.arange(1, corrected.size + 1))
    if parts is None or "stack" in parts:
        mean = science.stack_view(prepared, row) if row.order else None
        snr = reduction.stack_peak_snr(mean) if mean is not None else None
        output["statistics"]["snr"] = snr if snr is not None and np.isfinite(snr) else None
        if mean is not None:
            output["stack"] = chart(axis, "Radio LSR velocity (km/s)", "K", ("Current stack", mean))
            if parts is None:
                output["comparison"]["traces"].append(dict(name="Stack mean", samples=output["stack"]["traces"][0]["samples"]))
    return output


def process_view(directory, producer_release):
    # Inputs here are pickle snapshots written by this application in private storage.
    with (directory / "request.pickle").open("rb") as source:
        workspace, view, pol, index, parts = pickle.load(source)
    prepared = read_prepared(directory, workspace.metadata)
    identity = verify_binding(prepared, workspace)
    if "mode_info" in workspace.metadata:
        identity = dict(identity, mode=workspace.metadata["observing_mode"])
    location = directory / "cache.pickle"
    cache = None
    if location.exists():
        with location.open("rb") as source:
            snapshot = pickle.load(source)
        if isinstance(snapshot, tuple) and snapshot[0] == identity:
            cache = snapshot[1]
    if cache is None:
        cache = {pol: PolarizationCache() for pol in POLARIZATIONS}
    output = worker_output(directory, prepared, workspace, cache, view, pol, index, producer_release, parts)
    (directory / "view.json").write_text(json.dumps(output), encoding="utf-8")
    with (directory / "new-cache.pickle").open("xb") as target:
        pickle.dump((identity, cache), target, protocol=pickle.HIGHEST_PROTOCOL)
