"""One validated, immutable rest-frequency policy per archive generation."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from types import MappingProxyType
from typing import Mapping

import yaml

from .archive import ArchiveConfigError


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


@dataclass(frozen=True)
class Registry:
    lines: Mapping[str, Transition]
    digest: str

    def document(self):
        return {name: line.settings() for name, line in self.lines.items()}

    def issues(self, header, band=None):
        """Apply policy only after the independent FITS and SALSA checks."""
        name, hz = header.get("MOLECULE"), header.get("FREQ")
        rule = self.lines.get(name)
        if not rule:
            yield f"Unknown molecular transition (MOLECULE {name!r}). Check transitions.yaml."
            return
        low, high = rule.frequency_range
        if type(hz) not in (int, float) or not low <= hz <= high:
            yield f"FREQ outside configured range for {name} ({low}–{high} Hz)."
        elif rule.accepted_frequencies and hz not in rule.accepted_frequencies:
            yield f"FREQ {hz} Hz is not an accepted discrete setting for {name}."
        elif hz in rule.legacy_frequencies and ("FREQ1" in header or "FREQ2" in header):
            yield f"Unsupported legacy FREQ {hz} Hz with polarization rest cards for {name}."
        if band is not None and band != rule.sub_cat:
            yield f"Incorrect archive subdirectory {band} for {name}. Expected {rule.sub_cat}."


def validate(document):
    if not isinstance(document, dict) or not document:
        raise RegistryError("Expected a nonempty mapping of MOLECULE declarations.")
    lines = {}
    for name, fields in document.items():
        def invalid(field, reason):
            raise RegistryError(f"Transition {name!r}, {field} {reason}.")

        if not isinstance(name, str) or not name or not name.isprintable() or name.strip() != name:
            invalid("MOLECULE", "must be a nonempty, printable name without surrounding spaces")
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
        return validate(yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader))
    except (OSError, ValueError, TypeError, RecursionError, OverflowError, yaml.YAMLError) as exc:
        raise RegistryError(f"Check transition registry {path}. {exc}") from exc


def published_registry(info):
    snapshot = validate(info["transitions"])
    if snapshot.digest != info["transition_digest"]:
        raise RegistryError("Transition registry digest mismatch. Refresh the archive index.")
    return snapshot
