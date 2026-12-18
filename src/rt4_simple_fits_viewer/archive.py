"""One reviewed, server-configured RT4 pilot selection from a dry-run manifest."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat


PILOT_ID = "rt4-v1-550983986534b33bcf46b1b5f9a492f2da890c89053f63f1334944aa365aed1e"
PILOT_LABEL = ("g107p29", "CH3OH 6668")
PILOT_COUNT = 3339
# A v1 ID identifies a label and line, not a particular membership. Pin only
# the selected entry, so unrelated archive changes cannot change this pilot.
PILOT_SHA256 = "770fc854d5dd389a025e5c0f2168920645504d95ffa67fe2938515924d1b5e76"


class ArchiveConfigError(ValueError):
    """The explicitly requested archive cannot be enabled."""


class ArchiveMemberError(ValueError):
    """Safe to show in the viewer. Do not include filesystem paths."""


@dataclass(frozen=True)
class ArchiveMember:
    root: Path
    path: Path
    size_bytes: int
    sha256: str
    mjd_utc: float

    @property
    def filename(self):
        return self.path.name

    def _open(self):
        # Resolve each component from its open parent. A renamed directory or
        # symlink swap must never redirect an open to an unverified location.
        flags = os.O_RDONLY | os.O_NOFOLLOW
        directory = os.open(self.root, flags | os.O_DIRECTORY)
        try:
            for part in self.path.parts[:-1]:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(self.filename, flags | os.O_NONBLOCK, dir_fd=directory)
            return os.fdopen(fd, "rb")
        finally:
            os.close(directory)

    def stage(self, target):
        """Check the very bytes passed to SALSA, without reopening the source."""
        try:
            with self._open() as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != self.size_bytes:
                    raise ArchiveMemberError(f"Archive member {self.filename} has changed size or type.")
                data = source.read(self.size_bytes + 1)
        except OSError:
            raise ArchiveMemberError(f"Archive member {self.filename} is missing, unsafe or unreadable.") from None
        if len(data) != self.size_bytes or sha256(data).hexdigest() != self.sha256:
            raise ArchiveMemberError(f"Archive member {self.filename} failed SHA-256 verification.")
        target.write_bytes(data)


def configured_archive(config):
    root, manifest, allowlist = (config.get(key) for key in
                                ("ARCHIVE_ROOT", "ARCHIVE_MANIFEST", "ARCHIVE_DATASETS"))
    if root is None and manifest is None and allowlist is None:
        return None
    if not root or not manifest or not allowlist:
        raise ArchiveConfigError("Set --archive-root, --archive-manifest and --archive-dataset together.")
    if not isinstance(allowlist, (tuple, list)) or tuple(allowlist) != (PILOT_ID,):
        raise ArchiveConfigError(f"Only the G107 / 6.7 GHz pilot dataset is supported ({PILOT_ID}).")
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise ArchiveConfigError("Archive mode requires no-follow, directory-relative file opens.")
    try:
        root = Path(root)
        if root.is_symlink() or not root.is_dir():
            raise ArchiveConfigError("Archive root must be an existing directory, not a symlink.")
        root = root.resolve(strict=True)
        with Path(manifest).open(encoding="utf-8") as stream:
            document = json.load(stream)
    except ArchiveConfigError:
        raise
    except (TypeError, OSError, ValueError, RuntimeError) as exc:
        raise ArchiveConfigError(f"Cannot read archive configuration or manifest: {exc}") from exc
    rows = pilot_rows(document)
    return {PILOT_ID: tuple(ArchiveMember(root, Path(row["path"]), row["size_bytes"], row["sha256"],
                                         row["mjd_utc"]) for row in rows)}


def pilot_rows(document):
    """Validate the selected manifest snapshot without touching any FITS."""
    if (not isinstance(document, dict) or document.get("schema") != "rt4-archive-pilot-v1"
            or not isinstance(document.get("datasets"), list)):
        raise ArchiveConfigError("Expected an rt4-archive-pilot-v1 manifest with a datasets list.")
    selected = None
    for entry in document["datasets"]:
        if not isinstance(entry, dict):
            raise ArchiveConfigError("Invalid archive dataset entry.")
        matches_id = entry.get("dataset_id") == PILOT_ID
        matches_label = (entry.get("object"), entry.get("transition")) == PILOT_LABEL
        if matches_id != matches_label:
            raise ArchiveConfigError("The configured G107 ID and g107p29 / CH3OH 6668 label disagree.")
        if matches_id:
            if selected is not None:
                raise ArchiveConfigError("Duplicate G107 pilot dataset in manifest.")
            selected = entry
    if selected is None:
        raise ArchiveConfigError("G107 pilot dataset missing from manifest.")
    rows = selected.get("observations")
    count = len(rows) if isinstance(rows, list) else None
    if count != PILOT_COUNT or selected.get("observation_count") != PILOT_COUNT:
        raise ArchiveConfigError(f"G107 requires {PILOT_COUNT} observations. Manifest declares "
                                 f"{selected.get('observation_count')} and lists {count}.")
    for row in rows:
        path = row.get("path") if isinstance(row, dict) else None
        if (not isinstance(path, str) or "\\" in path or "\x00" in path
                or any(part in ("", ".", "..") for part in path.split("/"))):
            raise ArchiveConfigError("Archive member must be a relative path inside the archive root.")
    encoded = json.dumps(selected, sort_keys=True, separators=(",", ":")).encode()
    if sha256(encoded).hexdigest() != PILOT_SHA256:
        raise ArchiveConfigError("G107 manifest membership, ordering or metadata differs from the verified pilot.")
    return rows
