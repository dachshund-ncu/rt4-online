"""Present SALSA's FITS declarations without assigning units to missing samples."""

from collections import Counter

from ncu_salsa_rt4.observation import AmplitudeUnitDiagnostics

from ..datasets import ViewerError


def series_units(spectra):
    return AmplitudeUnitDiagnostics.from_declarations(
        declaration for spectrum in spectra for declaration in spectrum._unit_declarations
    )


def unit_contract(diag):
    """Only a complete, unambiguous selection can supply a common axis unit."""
    result = {"unit": None, "declared": list(diag.declared)}
    if diag.conflicting:
        result["status"] = "conflicting"
    elif diag.malformed_count:
        result["status"] = "malformed"
    elif diag.declared and diag.undeclared_count:
        result["status"] = "incomplete"
    elif diag.declared:
        result["unit"] = diag.declared[0]
    return result


def observation_unit(spectrum):
    diag = spectrum.unit_diagnostics
    if diag.conflicting:
        values = {u.effective for u in spectrum._unit_declarations if u.effective}
        values.update(u.bunit_value.strip() for u in spectrum._unit_declarations if u.conflicting_fallback)
        return "conflicting " + " / ".join(sorted(values))
    if diag.malformed_count:
        return "malformed" + (f" (effective {diag.declared[0]})" if diag.declared else "")
    if diag.declared and diag.undeclared_count:
        return f"partial {diag.declared[0]}"
    return diag.label


def unit_distribution(spectra):
    # SALSA counts declarations per hand. Count each observation only once in the UI.
    counts = Counter(observation_unit(s) for s in spectra)
    return ", ".join(f"{label} ({count:,})" for label, count in sorted(counts.items()))


def unit_warnings(spectra, *, joint=False):
    diag = series_units(spectra)
    if not (diag.conflicting or diag.malformed_count or diag.undeclared_count):
        return []
    parts = [f"Amplitude units: {unit_distribution(spectra)}."]
    if diag.conflicting:
        parts.append("Conflicting FITS amplitude-unit declarations.")
        if diag.conflicting_fallback_count:
            parts.append("A polarization column disagrees with BUNIT.")
    if diag.malformed_count:
        parts.append("Malformed unit metadata. Check Observation Properties.")
    if diag.undeclared_count:
        parts.append("Some observations lack amplitude units for one or both polarizations." if diag.declared else "No unit inferred.")
    parts.append("No unit conversion has been applied.")
    if joint and diag.conflicting:
        parts.append("Select compatible observations for joint analysis. In an open viewer, use Flags for session exclusions.")
        raise ViewerError("unit_mismatch", " ".join(parts))
    return [" ".join(parts)]


def unit_properties(spectrum):
    def original(present, value):
        if not present:
            return "missing"
        if value is None:
            return "undefined"
        if not isinstance(value, str):
            return f"malformed ({value!r})"
        return value if value.strip() else f"empty ({value!r})"

    fields = {"Amplitude units": observation_unit(spectrum)}
    for pol, item in zip(("LHC", "RHC"), spectrum._unit_declarations):
        fields[f"HDU 1 {item.column_card}"] = original(item.column_present, item.column_value)
        fields["HDU 1 BUNIT"] = original(item.bunit_present, item.bunit_value)
        value = f"{item.effective} from {item.source_card}" if item.effective else "undeclared"
        if item.conflicting_fallback:
            value += " (conflicts with BUNIT)"
        fields[f"{pol} amplitude unit"] = value
    return fields
