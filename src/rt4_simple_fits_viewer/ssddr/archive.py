"""Bounded RAW preparation and the shared scientific FITS writer."""

from pathlib import Path
from tarfile import TarError

from ncu_salsa_rt4 import ArchiveLimits, ScanSet, programmatic, reduced_fits
from ncu_salsa_rt4.scan import ScanLoadError

from .workspace import ReviewError


MiB = 1024**2
MAX_ARCHIVE_BYTES = 16 * MiB
MAX_FITS_BYTES = MiB
MAX_REVIEW_BYTES = 24 * MiB
ARCHIVE_LIMITS = ArchiveLimits(
    max_compressed_bytes=MAX_ARCHIVE_BYTES, max_expanded_bytes=64 * MiB,
    max_member_bytes=MiB, max_members=256, max_scans=128,
)


def prepare_archive(archive: Path, *, on_off=True):
    try:
        raw = ScanSet(archive, on_off=on_off, archive_limits=ARCHIVE_LIMITS, compact_memory=True)
        return raw, programmatic.prepare_observation(raw)
    except ScanLoadError as exc:
        raise ReviewError("A RAW scan is invalid or incomplete. Upload the complete observation archive.") from exc
    except (TarError, ValueError, EOFError) as exc:
        raise ReviewError("The RAW archive is invalid, incomplete, or exceeds the supported archive limits.") from exc


def write_product(product, destination, producer_release):
    reduced_fits.write_reduced_fits(product, destination, producer_release=producer_release)
