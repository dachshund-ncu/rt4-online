"""Generation-bound archive reads. Only write validation sees physical evidence."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import re
from types import MappingProxyType
from typing import Protocol, TypedDict

from .archive import (ApprovedDataset, ArchiveCollection, ArchiveSummary, catalogue_sources,
                      collection_filters, select_archive)
from .transitions import Registry


@dataclass(frozen=True)
class Generation:
    generated_utc: str | None
    stamp: str  # Opaque catalogue validator. Empty for fixed approvals.


class Overview(Protocol):
    """What the catalogue renders, without requiring observation lists."""

    @property
    def source_label(self) -> str: ...
    @property
    def display_label(self) -> str | None: ...
    @property
    def transition_label(self) -> str: ...
    @property
    def summary(self) -> ArchiveSummary: ...
    @property
    def upload_folder(self) -> Path | None: ...
    @property
    def count(self) -> int: ...
    @property
    def excluded_count(self) -> int | None: ...
    @property
    def filename_mismatches(self) -> int: ...
    @property
    def molecule_mismatches(self) -> int: ...


@dataclass(frozen=True)
class CataloguePage:
    choices: Mapping[str, Overview]
    sources: list[tuple[str | None, list[tuple[str | None, str]]]]
    filters: dict[str, dict]


def matches(text, directory, terms):
    """Literal search terms from archive.js, with optional G only on the directory."""
    query = text.strip().lower()
    label = re.sub(r"^g(?=[0-9])", "", query)
    return (any(query in value.lower() for value in terms if value)
            or label in re.sub(r"^[gG]", "", directory or ""))


class ArchiveSnapshot(Protocol):
    @property
    def generation(self) -> Generation: ...

    def catalogue(self) -> CataloguePage: ...

    def search(self, text="", *, directory=None, band=None, line=None) -> tuple[str, ...]: ...

    def select(self, ids: Sequence[str]) -> ApprovedDataset | ArchiveCollection | None:
        """Resolve only these authorized components and their ordered members."""
        ...


class ArchiveIndex(Protocol):
    def read(self) -> ArchiveSnapshot: ...


@dataclass(frozen=True)
class MappingSnapshot:
    """Share the existing immutable datasets of a pinned manifest or published ZIP."""

    _choices: Mapping[str, ApprovedDataset]
    generation: Generation

    def catalogue(self) -> CataloguePage:
        return CataloguePage(MappingProxyType(self._choices), catalogue_sources(self._choices),
                             collection_filters(self._choices))

    def search(self, text="", *, directory=None, band=None, line=None):
        return tuple(key for key, choice in self._choices.items()
                     if (directory is None or directory == choice.location[0])
                     and (band is None or band == choice.location[1])
                     and (line is None or line == choice.transition_label)
                     and matches(text, choice.location[0], (choice.source_label, choice.transition_label,
                                 choice.display_label, *choice.summary.aliases, *choice.summary.catalogue_ids)))

    def select(self, ids: Sequence[str]) -> ApprovedDataset | ArchiveCollection | None:
        return select_archive(self._choices, ids)


class PinnedIndex:
    def __init__(self, choices: Mapping[str, ApprovedDataset]):
        self._snapshot = MappingSnapshot(choices, Generation(None, ""))

    def read(self) -> ArchiveSnapshot:
        return self._snapshot


class ClassifiedRow(TypedDict, total=False):
    """Fields shared with incoming observations. Unreadable files can lack FITS evidence."""

    header: dict
    identified_transition: str | None
    mjd_utc: float
    sha256: str
    spectral_sha256: str
    reasons: list[str]
    warnings: list[str]


@dataclass(frozen=True)
class FileEvidence:
    path: str
    fingerprint: list[int] | None
    row: ClassifiedRow


class WriteEvidence(Protocol):
    """One physical inventory, including rejected files, within the reader's lifetime."""

    @property
    def registry(self) -> Registry: ...
    @property
    def flag_digests(self) -> Mapping[str, str]: ...
    def files(self) -> Iterator[FileEvidence]: ...
