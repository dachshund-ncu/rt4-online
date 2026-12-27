"""One validated, immutable rest-frequency policy per archive generation."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
import json
import logging
import os
from pathlib import Path
import re
import sys
from types import MappingProxyType
from typing import Mapping

from ncu_salsa_rt4.fits_spectrum import REST_TOLERANCE_HZ
from ncu_salsa_rt4.transitions import load_transition_registry
import yaml

from .archive import ArchiveConfigError


REST_KEYS = ("FREQ", "RESTFRQ", "RESTFREQ", "FREQ1", "FREQ2")
REFERENCE = load_transition_registry()
IDENTIFICATION_POLICY = "fits-rest-frequency-v1"
METHOD = "FITS rest frequency"
MOLECULE_MISMATCH = "Historical MOLECULE declaration differs"


def rest_conflicts(header, hdu, hz):
    """Compare cards within one product, independently of any transition window."""
    for key in REST_KEYS:
        if key in header:
            value = header[key]
            if type(value) not in (int, float) or not 0 < value <= sys.float_info.max or abs(value - hz) > REST_TOLERANCE_HZ:
                yield f"HDU {hdu} {key} disagrees with RT4 FREQ"


class RegistryError(ArchiveConfigError):
    """The operator must correct the registry before publication."""


def registry_path():
    override = os.environ.get("RT4_ARCHIVE_TRANSITIONS_FILE")
    if override is not None:
        if not Path(override).is_absolute():
            raise RegistryError("RT4_ARCHIVE_TRANSITIONS_FILE requires an absolute path.")
        return Path(override)
    package = Path(__file__).resolve().parent
    base = package.parents[1] if package.parent.name == "src" else package
    return base / "configs/transitions.yaml"


def valid_sub_cat(value):
    return (isinstance(value, str) and len(value) <= 255
            and re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", value) is not None)


@dataclass(frozen=True)
class Transition:
    sub_cat: str
    frequency_range: tuple
    accepted_frequencies: tuple
    legacy_frequencies: tuple

    def settings(self):
        return {key: list(value) if isinstance(value, tuple) else value
                for key, value in vars(self).items() if value}

    def matches(self, hz):
        return (self.frequency_range[0] <= hz <= self.frequency_range[1]
                and (not self.accepted_frequencies or hz in self.accepted_frequencies))


@dataclass(frozen=True)
class Resolution:
    transition: str | None
    issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class Registry:
    lines: Mapping[str, Transition]
    digest: str

    def document(self):
        return {name: line.settings() for name, line in self.lines.items()}

    def overlaps(self):
        """Report a witness for each ambiguous pair, respecting discrete subsets."""
        for a, b in combinations(sorted(self.lines), 2):
            left, right = self.lines[a], self.lines[b]
            candidates = (left.accepted_frequencies or right.accepted_frequencies
                          or (max(left.frequency_range[0], right.frequency_range[0]),))
            for hz in candidates:
                if left.matches(hz) and right.matches(hz):
                    yield f"Ambiguous transitions {a!r} and {b!r} overlap at {hz} Hz. Shared settings are withheld."
                    break

    def resolve(self, header, band=None):
        """Identify by effective Hz only. Check polarization restrictions and location afterwards."""
        return self.resolve_frequency(header.get("FREQ"), "FREQ1" in header or "FREQ2" in header, band)

    def resolve_frequency(self, hz, polarization_cards, band=None):
        if type(hz) not in (int, float) or not 0 < hz <= sys.float_info.max:
            return Resolution(None, ("HDU 1 FREQ must be finite and positive in Hz.",))
        matches = [name for name, line in self.lines.items() if line.matches(hz)]
        if not matches:
            discrete = sorted(name for name, line in self.lines.items()
                              if line.frequency_range[0] <= hz <= line.frequency_range[1])
            if discrete:
                return Resolution(None, (f"FREQ {hz} Hz is not an accepted discrete setting for "
                                         f"{', '.join(discrete)}. Check transitions.yaml.",))
            return Resolution(None, (f"FREQ {hz} Hz outside configured ranges. Check transitions.yaml.",))
        if len(matches) > 1:
            return Resolution(None, (f"Ambiguous FREQ {hz} Hz matches {', '.join(sorted(matches))}. "
                                     "Resolve the overlap in transitions.yaml.",))
        name, = matches
        rule = self.lines[name]
        issues = []
        if hz in rule.legacy_frequencies and polarization_cards:
            issues.append(f"Unsupported legacy FREQ {hz} Hz with polarization rest cards for {name}.")
        if band is not None and band != rule.sub_cat:
            issues.append(f"Incorrect archive subdirectory {band} for {name}. Expected {rule.sub_cat}.")
        return Resolution(name, tuple(issues))

    def classify(self, row, band=None):
        """Bind a decoded row to this generation without changing cached scientific evidence."""
        if "mjd_utc" not in row:
            return row
        header = row["header"]
        result = self.resolve(header, band)
        classified = dict(row, identified_transition=result.transition, rest_frequency_hz=header.get("FREQ"),
                          identification_method=METHOD, identification_policy=IDENTIFICATION_POLICY,
                          transition_digest=self.digest, reasons=[*row["reasons"], *result.issues])
        if result.transition and header.get("MOLECULE") != result.transition:
            classified["warnings"] = [*row.get("warnings", ()), MOLECULE_MISMATCH]
        return classified

    def verify_member(self, row, band):
        """Check live membership against the immutable generation before viewer handoff."""
        require_policy(row)
        decision = self.resolve(row["header"], band)
        if (decision.issues or decision.transition != row["identified_transition"]
                or row["transition_digest"] != self.digest or row["identification_method"] != METHOD):
            raise RegistryError("Observation disagrees with the published transition registry.")


def validate(document):
    if not isinstance(document, dict) or not document:
        raise RegistryError("Expected a nonempty mapping of transition names.")
    lines = {}
    for name, fields in document.items():
        def invalid(field, reason):
            raise RegistryError(f"Transition {name!r}, {field} {reason}.")

        if not isinstance(name, str) or not name or not name.isprintable() or name.strip() != name:
            invalid("transition name", "must be nonempty and printable without surrounding spaces")
        if not isinstance(fields, dict):
            invalid("entry", "must be a mapping")
        for key in fields:
            if key not in Transition.__annotations__:
                invalid(repr(key), "is an unknown property")
        for key in ("sub_cat", "frequency_range"):
            if key not in fields:
                invalid(key, "is required")
        if not valid_sub_cat(fields["sub_cat"]):
            invalid("sub_cat", "must be one safe lowercase directory component such as m_band")

        def frequencies(key):
            if key not in fields:
                return ()
            values = fields[key]
            if not isinstance(values, list) or not values:
                invalid(key, "must be a nonempty list of frequencies in Hz")
            numbers = []
            for value in values:
                if type(value) not in (int, float) or not 0 < value <= sys.float_info.max:
                    invalid(key, "requires positive finite numbers in Hz")
                numbers.append(int(value) if int(value) == value else value)
            if key == "frequency_range":
                if len(numbers) != 2 or numbers[0] > numbers[1]:
                    invalid(key, "requires [minimum, maximum] in ascending order")
            else:
                if len(set(numbers)) != len(numbers):
                    invalid(key, "contains duplicate settings")
                if any(not bounds[0] <= hz <= bounds[1] for hz in numbers):
                    invalid(key, "contains a setting outside frequency_range")
            return tuple(sorted(numbers))

        bounds = frequencies("frequency_range")
        accepted = frequencies("accepted_frequencies")
        legacy = frequencies("legacy_frequencies")
        if accepted and not set(legacy).issubset(accepted):
            invalid("legacy_frequencies", "must be a subset of accepted_frequencies")
        lines[name] = Transition(fields["sub_cat"], bounds, accepted, legacy)
    canonical = {name: rule.settings() for name, rule in lines.items()}
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return Registry(MappingProxyType(lines), sha256(encoded).hexdigest())


class _Loader(yaml.SafeLoader):
    """Reject duplicate keys before PyYAML can collapse them, including inside entries."""

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node)
            if not isinstance(key, str) or key in result:
                reason = "duplicate" if isinstance(key, str) else "expected a string"
                raise RegistryError(f"{self.context} key {key!r} on line {key_node.start_mark.line + 1} ({reason}).")
            previous = self.context
            self.context = f"{previous} {key!r}"
            try:
                result[key] = self.construct_object(value_node, deep=True)
            finally:
                self.context = previous
        return result

    context = "Transition"


def load_registry(path=None):
    path = registry_path() if path is None else Path(path)
    try:
        registry = validate(yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader))
        for warning in registry.overlaps():
            logging.getLogger(__name__).warning("%s: %s", path, warning)
        return registry
    except (OSError, ValueError, TypeError, RecursionError, OverflowError, yaml.YAMLError) as exc:
        raise RegistryError(f"Check transition registry {path}. {exc}") from exc


def require_policy(info):
    if info.get("identification_policy") != IDENTIFICATION_POLICY:
        raise RegistryError("Incompatible transition identification policy. Recover pending writes with "
                            "their originating version before refreshing the archive index.")


def published_registry(info):
    if "transitions" not in info:
        raise RegistryError("Missing transition registry snapshot. Recover with the originating version.")
    snapshot = validate(info["transitions"])
    if snapshot.digest != info["transition_digest"]:
        raise RegistryError("Transition registry digest mismatch. Refresh the archive index.")
    require_policy(info)
    return snapshot
