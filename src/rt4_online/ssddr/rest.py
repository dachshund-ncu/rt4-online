"""Bind a RAW preparation to its SALSA tuning snapshot."""

from .workspace import ReviewError


DEFAULT_POLICY = "legacy_bounded"


def requested_policy(body):
    value = body.get("rest_policy", DEFAULT_POLICY)
    if value not in (DEFAULT_POLICY, "native", "legacy_exact"):
        raise ReviewError("Select a supported rest frequency handling option.")
    return value


def saved_policy(metadata):
    identity = metadata.get("rest")
    if not identity or not all(identity.get(field) for field in ("policy", "digest", "version", "observation")):
        raise ReviewError("Missing REST provenance. Reset the reduction and prepare the RAW again.")
    return identity["policy"]


def check_preparation(metadata, policy, previous=None):
    if saved_policy(metadata) != policy or (previous and previous.metadata.get("rest") != metadata["rest"]):
        raise ReviewError("The prepared REST settings have changed. Reset the reduction.")


def binding(prepared):
    from ncu_salsa_rt4.spectral_axis import FULL_BAND

    if not prepared.rest_policy or not prepared.registry:
        raise ReviewError("Missing REST provenance. Reset the reduction and prepare the RAW again.")
    return dict(velocity_axis=FULL_BAND, policy=prepared.rest_policy.value, version=prepared.registry.registry_version,
                digest=prepared.registry.digest, observation=prepared.identity.observation_id)


def verify_binding(prepared, workspace):
    identity = binding(prepared)
    if workspace.metadata.get("rest") != identity:
        raise ReviewError("The saved REST settings are missing or inconsistent. Reset the reduction.")
    return identity


def bbc_details(prepared, slot):
    records = [scan.rest_frequencies[slot - 1] for scan in prepared.scans]
    first = records[0]
    match = first.identify()
    changes = [d for d in prepared.tuning_diagnostics(slot) if not d.possible_switch_phase]
    warnings = []
    if any(r.decision.value == "outside_correction_range" for r in records):
        warnings.append("Declared REST outside the correction range")
    if any(not r.identification.transition or not r.identify().transition for r in records):
        warnings.append("Unknown transition")
    if any("transition" in d.fields for d in changes):
        warnings.append("Transition differs across scans")
    if any(d.grid_compatible is not True for d in changes):
        warnings.append("Incompatible scan grids")
    if changes:
        warnings.append(f"Tuning differs from the first scan in {len(changes)} scan(s)")
    return dict(declared_mhz=first.declared_mhz, correction_hz=first.correction_hz,
                laboratory_hz=first.laboratory_frequency_hz, declared_label=first.identification.fits_label,
                label=match.fits_label, match=match.kind.value, warnings=warnings)
