"""Authoritative manual-reduction state and stage transitions."""

from dataclasses import dataclass, field
from math import isfinite

from ncu_salsa_rt4.tsys import TsysReading, maximum_override, rejection_reason

from .calibration_tables import DESKTOP_BANDS, X_RETIRED, TableFiles, band_for, is_x_band


POLARIZATIONS = ("LHC", "RHC")
MAX_INTERVALS = 64


class ReviewError(ValueError):
    """Invalid input or an action blocked by the current stage."""


@dataclass(frozen=True)
class Fit:
    degree: int
    bounds: tuple | None
    edge: float
    origin: str = "saved"


def scan_defaults(metadata):
    from ncu_salsa_rt4.reduction import default_scan_ranges
    return default_scan_ranges(metadata["channels"], on_off=metadata["observing_mode"] == "on-off")


@dataclass
class PairDecision:
    status: str = "undecided"
    fit: Fit | None = None
    edits: tuple = ()


@dataclass
class Polarization:
    bbc: int | None
    decisions: dict = field(default_factory=dict)
    order: list = field(default_factory=list)
    final: tuple = ()
    factor: float | None = None
    summary: bool = False
    confirmed: bool = False
    scan_fit: Fit | None = None
    table: TableFiles | None = None
    calibration_warning: dict | None = None
    proposals: dict | None = None
    table_details: dict | None = None
    max_tsys_k: float = 0

    @property
    def retired_calibration(self):
        identity = (self.table_details or {}).get("identity") or ""
        return ((self.table is not None and self.table.band == "CALTAB_X")
                or identity.split("/", 1)[0] == "CALTAB_X")

    def invalidate_stack(self):
        # Final edits depend on the stack. The manual factor belongs to this BBC.
        self.final = ()
        self.summary = False
        self.confirmed = False

    def set_calibration(self, factor, table=None, warning=None, details=None):
        self.table_details = details
        self.calibration_warning = warning
        if (self.factor, self.table) != (factor, table):
            self.factor, self.table = factor, table
            self.confirmed = False


@dataclass
class Workspace:
    metadata: dict
    polarizations: dict
    stage: str = "LHC"
    rhc_unlocked: bool = False
    index_pairing: tuple | None = None
    tables: dict = field(default_factory=dict)
    automatic_calibration: bool = True

    @classmethod
    def create(cls, metadata, defaults):
        available = {bbc["slot"] for bbc in metadata["bbcs"]}
        left, right = (slot if slot in available else None for slot in defaults)
        notes = [f"The configured {pol} BBC {slot} is unavailable. Select a BBC for this observation."
                 for pol, slot in zip(POLARIZATIONS, defaults, strict=True) if slot not in available]
        if left is not None and right is not None and [left, right] not in metadata["compatible"]:
            notes.append(f"Configured BBCs {left} and {right} use different grids. Select the RHC BBC explicitly.")
            right = None
        fit = None
        if metadata.get("channels") and metadata.get("observing_mode"):
            fit = Fit(10, scan_defaults(metadata), 0.01, "default")
        return cls(dict(metadata, default_note=" ".join(notes)),
                   dict(LHC=Polarization(left, scan_fit=fit), RHC=Polarization(right, scan_fit=fit)))

    def pair_index(self, identifier):
        for index, pair in enumerate(self.metadata["pairs"]):
            if pair["id"] == identifier:
                return index
        raise ReviewError("Select a pair from this observation.")

    def pol(self, name):
        if name not in POLARIZATIONS or (name == "RHC" and not self.rhc_unlocked):
            raise ReviewError("Confirm LHC to open the RHC stage.")
        return self.polarizations[name]

    @property
    def selected_bbcs(self):
        return tuple(self.polarizations[pol].bbc for pol in POLARIZATIONS)

    @property
    def grid_warning(self):
        left, right = self.selected_bbcs
        if left is not None and right is not None and [left, right] not in self.metadata["compatible"]:
            return "LHC and RHC spectral grids differ. Their samples can only be combined by channel index."
        return None

    def frequency(self, pol):
        slot = self.polarizations[pol].bbc
        return next((item["rest_mhz"] for item in self.metadata["bbcs"] if item["slot"] == slot), None)

    def calibration_block(self, pol):
        row = self.polarizations[pol]
        if row.retired_calibration:
            return X_RETIRED
        if self.automatic_calibration and row.factor is None and band_for(self.frequency(pol)) is not None:
            return f"{pol} needs a calibration table or manual Jy/K coefficient. To work in K, turn calibration off."
        return None

    @property
    def export_block(self):
        left, right = (self.polarizations[pol] for pol in POLARIZATIONS)
        for pol in POLARIZATIONS:
            if self.polarizations[pol].summary and (reason := self.calibration_block(pol)):
                return reason
        if not (left.confirmed and right.confirmed):
            return "Confirm both polarization summaries before exporting."
        if (left.factor is None) != (right.factor is None):
            return "Use K for both polarizations or calibrate both to Jy."
        if self.grid_warning and self.index_pairing != self.selected_bbcs:
            return self.grid_warning
        return None

    def export_signature(self):
        if self.export_block:
            return None
        return tuple((row.bbc, row.max_tsys_k, row.factor, row.table, row.final,
                      tuple(sorted((i, pair.status) for i, pair in row.decisions.items() if pair.status != "undecided")),
                      tuple((i, row.decisions[i].fit, row.decisions[i].edits) for i in row.order))
                     for row in (self.polarizations[pol] for pol in POLARIZATIONS))

    def tsys_checks(self, row, index):
        readings = self.metadata.get("tsys_readings", {}).get(str(row.bbc))
        if readings is None:
            return ()
        return tuple(TsysReading(**dict(item, measured_k=float(item["measured_k"]))).check(row.max_tsys_k)
                     for item in readings[index])

    def set_tsys_limit(self, row, value):
        try:
            if value is None or value > 1e6:
                raise ValueError
            limit = maximum_override(value) or 0
        except (ValueError, TypeError, OverflowError) as exc:
            raise ReviewError("Enter a maximum Tsys in K from 0 (automatic) to 1000000.") from exc
        if row.max_tsys_k == limit:
            return
        row.max_tsys_k = limit
        row.confirmed = False
        for index in tuple(row.order):
            if rejection_reason(self.tsys_checks(row, index)):
                row.order.remove(index)
                row.decisions[index].status = "rejected"
                row.invalidate_stack()

    def payload(self):
        def fit_data(fit):
            return dict(degree=fit.degree, bounds=fit.bounds, edge=fit.edge, origin=fit.origin) if fit else None

        polarizations = {}
        ids = [pair["id"] for pair in self.metadata["pairs"]]
        frequencies = {item["slot"]: item["rest_mhz"] for item in self.metadata["bbcs"]}
        for pol, row in self.polarizations.items():
            quality = {}
            for index, key in enumerate(ids):
                checks = self.tsys_checks(row, index)
                if checks:
                    quality[key] = dict(
                        summary=" · ".join(c.summary for c in checks), reason=rejection_reason(checks),
                        hard_rejected=any(c.hard_reason for c in checks),
                        display="\n".join(f"#{c.reading.scan_index + 1} {c.reading.measured_k:g} / "
                                          f"{c.limit_k:g} K ({c.origin}) {c.reason}".rstrip() for c in checks),
                    )
            polarizations[pol] = dict(
                max_tsys_k=row.max_tsys_k, tsys=quality,
                bbc=row.bbc, proposals=row.proposals, order=[ids[i] for i in row.order], summary=row.summary,
                confirmed=row.confirmed, factor=row.factor, scan_fit=fit_data(row.scan_fit),
                calibration_block=self.calibration_block(pol) if row.summary else None,
                calibration_band=band_for(frequencies[row.bbc]) if row.bbc is not None else None,
                table_retired=is_x_band(frequencies.get(row.bbc)),
                table=row.table.band if row.table else None, table_details=row.table_details,
                final=[{"kind": "fit", **fit_data(step)} if isinstance(step, Fit)
                       else dict(kind="edit", bounds=step) for step in row.final],
                decisions={ids[i]: dict(status=pair.status, fit=fit_data(pair.fit), edits=pair.edits)
                           for i, pair in row.decisions.items()},
            )
        public = {key: value for key, value in self.metadata.items() if key not in ("tsys_readings", "geometries")}
        return dict(**public, polarizations=polarizations, stage=self.stage,
                    rhc_unlocked=self.rhc_unlocked, export_block=self.export_block, grid_warning=self.grid_warning,
                    index_pairing=self.index_pairing == self.selected_bbcs,
                    available_tables={name: DESKTOP_BANDS[name] for name in self.tables if name in DESKTOP_BANDS},
                    automatic_calibration=self.automatic_calibration)


def intervals(value, *, channels=None):
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_INTERVALS:
        raise ReviewError("Select at least one plot interval, with up to 64 per action.")
    result = []
    for bounds in value:
        if (not isinstance(bounds, list) or len(bounds) != 2 or
                any(type(bound) not in (int, float) or not isfinite(bound) for bound in bounds)):
            raise ReviewError("Enter two finite bounds for every interval.")
        first, last = sorted(bounds)
        if channels is not None and (not 1 <= first <= last <= channels or not all(type(x) is int for x in bounds)):
            raise ReviewError(f"Use whole channel numbers between 1 and {channels}.")
        result.append((first, last))
    return tuple(result)


def fit_settings(command, *, scan=None, previous=None):
    degree, edge = command.get("degree"), command.get("edge")
    if type(degree) is not int or not 0 <= degree <= 16:
        raise ReviewError("Choose a polynomial order from 0 to 16.")
    if type(edge) not in (int, float) or not 0 <= edge < 0.5:
        raise ReviewError("Choose a baseline edge exclusion from 0% up to 50% per side.")
    bounds = command.get("bounds")
    if command.get("defaults") is True:
        if bounds is not None:
            raise ReviewError("Choose default or explicit intervals.")
        return Fit(degree, scan_defaults(scan) if scan else None, edge, "default")
    if bounds is None and scan is None:
        if previous is not None:
            return Fit(degree, previous.bounds, edge, previous.origin)
        return Fit(degree, None, edge, "default")
    selected = intervals(bounds, channels=scan["channels"] if scan else None)
    origin = previous.origin if previous and selected == previous.bounds else "manual"
    return Fit(degree, selected, edge, origin)


def select_pair(workspace, row, command):
    index = workspace.pair_index(command.get("pair"))
    return index, row.decisions.setdefault(index, PairDecision())


def update_pair(workspace, row, command):
    action = command["action"]
    index, pair = select_pair(workspace, row, command)
    previous_status = pair.status
    if action == "accept":
        if reason := rejection_reason(workspace.tsys_checks(row, index)):
            raise ReviewError(reason)
        if pair.fit is None:
            pair.fit = row.scan_fit
        if pair.fit is None:
            raise ReviewError("Fit a continuum baseline before accepting this pair.")
        if index not in row.order:
            row.order.append(index)
            row.invalidate_stack()
        pair.status = "accepted"
        return "scan", index
    if action == "reject":
        changed = pair.status != "rejected"
        pair.status = "rejected"
    elif action == "fit_scan":
        fit = fit_settings(command, scan=workspace.metadata, previous=pair.fit or row.scan_fit)
        changed = fit != pair.fit
        pair.fit = fit
        row.scan_fit = fit
    elif action == "edit_scan":
        if len(pair.edits) >= 16:
            raise ReviewError("Restore the original samples before adding more channel edits.")
        pair.edits += (intervals(command.get("bounds"), channels=workspace.metadata["channels"]),)
        changed = True
    else:  # Restore original scan samples while keeping the continuum selection.
        changed = bool(pair.edits)
        pair.edits = ()
    if changed:
        if action != "reject":
            pair.status = "undecided"
        if index in row.order:
            row.order.remove(index)
            row.invalidate_stack()
        elif pair.status != previous_status:
            row.confirmed = False
    return (None if action == "reject" else "scan"), index


def rest_frequency(workspace, pol):
    workspace.pol(pol)  # Check stage access before looking up the selected slot.
    return workspace.frequency(pol)


def apply_table(workspace, row, pol, *, required, use_nearest=True):
    rest_mhz = rest_frequency(workspace, pol)
    if is_x_band(rest_mhz):
        if required:
            raise ReviewError(X_RETIRED)
        return
    table = workspace.tables.get(band_for(rest_mhz))
    if table is None:
        if required:
            raise ReviewError(f"No imported calibration table covers BBC {row.bbc} at {rest_mhz:g} MHz.")
        return
    evaluated = table.evaluate(rest_mhz=rest_mhz, observation_mjd=workspace.metadata["mjd"],
                               polarization=pol, use_nearest=use_nearest)
    source = evaluated.table
    warning = None
    if evaluated.method == "ENDPOINT":
        warning = dict(observation_mjd=source.observation_mjd, coverage=source.curve.coverage_mjd,
                       endpoint_mjd=source.epochs[0])
    details = dict(method=evaluated.method, identity=source.curve.identity, checksum=source.curve.checksum,
                   generation=source.band.generation, coverage=source.curve.coverage_mjd, epochs=source.epochs)
    row.set_calibration(evaluated.factor, table, warning, details)
    return evaluated


def apply_threshold(workspace, row, command):
    threshold = command.get("threshold")
    if type(threshold) not in (int, float) or not isfinite(threshold):
        raise ReviewError("Set a finite threshold on the original scan amplitude plot.")
    index = workspace.pair_index(command.get("pair"))
    amplitudes = workspace.metadata["diagnostics"]["amplitude"][row.bbc - 1]
    accepted = []
    rejected = False
    for i, amplitude in enumerate(amplitudes):
        decision = row.decisions.setdefault(i, PairDecision())
        if decision.status != "undecided":
            continue
        if amplitude is not None and amplitude < threshold and not rejection_reason(workspace.tsys_checks(row, i)):
            if decision.fit is None and row.scan_fit is None:
                raise ReviewError("Set a continuum fit before accepting scans by threshold.")
            decision.status = "accepted"
            decision.fit = decision.fit or row.scan_fit
            accepted.append(i)
        else:
            decision.status = "rejected"
            rejected = True
    if accepted:
        row.order.extend(accepted)
        row.invalidate_stack()
    elif rejected:
        row.confirmed = False
    return "scan", index


def transition(workspace, command):
    """Update a private candidate and return the scientific view it must verify."""
    action, pol = command.get("action"), command.get("pol")
    if action == "automatic_calibration":
        enabled = command.get("enabled")
        if type(enabled) is not bool:
            raise ReviewError("Choose whether the manual summary should apply the available tables.")
        # A manual coefficient can be present even when automatic tables are off.
        if not enabled or not workspace.automatic_calibration:
            workspace.automatic_calibration = enabled
            for row in workspace.polarizations.values():
                if not enabled:
                    row.set_calibration(None)
                elif row.factor is None:
                    row.confirmed = False
            if workspace.stage == "Export" and workspace.export_block:
                workspace.stage = next((name for name in POLARIZATIONS if not workspace.polarizations[name].confirmed),
                                       workspace.stage)
        return None, None
    if action == "index_pairing":
        if workspace.stage != "Export" or not workspace.grid_warning:
            raise ReviewError("Index-wise pairing is available after confirming two different BBC grids.")
        workspace.index_pairing = workspace.selected_bbcs
        return None, None
    if action == "bbc":
        slot = command.get("slot")
        if pol not in POLARIZATIONS or type(slot) is not int or slot not in {item["slot"] for item in workspace.metadata["bbcs"]}:
            raise ReviewError("Select a valid BBC from the observation.")
        row = workspace.polarizations[pol]
        if slot != row.bbc:
            fit = row.scan_fit
            if fit and fit.origin == "model":
                fit = Fit(fit.degree, scan_defaults(workspace.metadata), fit.edge, "default")
            workspace.polarizations[pol] = Polarization(slot, scan_fit=fit)
            workspace.index_pairing = None
            if workspace.stage == "Export":
                workspace.stage = pol
        return None, None
    row = workspace.pol(pol)
    workspace.stage = pol
    if row.bbc is None:
        raise ReviewError(f"Select the {pol} BBC before reviewing pairs.")
    if action == "tsys_limit":
        workspace.set_tsys_limit(row, command.get("max_tsys_k"))
        return None, None
    if action in ("accept", "reject", "fit_scan", "edit_scan", "reset_scan"):
        return update_pair(workspace, row, command)
    if action == "threshold_scan":
        return apply_threshold(workspace, row, command)
    if action == "summary":
        if not row.order:
            raise ReviewError("Accept at least one fitted pair before opening the summary.")
        if row.retired_calibration:
            row.set_calibration(None)
        if workspace.automatic_calibration and row.factor is None:
            apply_table(workspace, row, pol, required=False)
        row.summary = True
        return "final", None
    if not row.summary:
        raise ReviewError("Open the polarization summary before editing the stack or confirming.")
    if action == "confirm":
        if reason := workspace.calibration_block(pol):
            raise ReviewError(reason)
        row.confirmed = True
        if pol == "LHC":
            workspace.rhc_unlocked = True
            workspace.stage = "RHC" if not workspace.polarizations["RHC"].confirmed else "Export"
        else:
            workspace.stage = "Export" if workspace.polarizations["LHC"].confirmed else "LHC"
        return "final", None
    previous = row.final, row.factor, row.table
    if action == "fit_final":
        # Desktop refits on the pre-fit row, with subsequent edits applied before the replacement fit.
        prior_fit = next((step for step in row.final if isinstance(step, Fit)), None)
        fit = fit_settings(command, previous=prior_fit)
        row.final = tuple(step for step in row.final if not isinstance(step, Fit)) + (fit,)
    elif action == "edit_final":
        if len(row.final) >= 16:
            raise ReviewError("Restore the original stack before adding more final edits.")
        row.final += (intervals(command.get("bounds")),)
    elif action == "reset_final":
        row.final = ()
    elif action == "calibrate":
        factor = command.get("factor")
        if factor is not None and (type(factor) not in (int, float) or not isfinite(factor) or factor <= 0):
            raise ReviewError("Enter a positive finite factor in Jy/K, or select K.")
        row.set_calibration(factor)
    elif action == "table_calibration":
        apply_table(workspace, row, pol, required=True)
    else:
        raise ReviewError("Unknown workspace action.")
    if (row.final, row.factor, row.table) != previous:
        row.confirmed = False
    return "final", None
