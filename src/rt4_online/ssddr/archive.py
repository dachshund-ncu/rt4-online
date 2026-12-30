"""Bounded RAW preparation and the shared scientific FITS writer."""

from pathlib import Path
from tarfile import TarError
from tempfile import TemporaryDirectory

from ncu_salsa_rt4 import ArchiveLimits, ScanSet, load_transition_registry, programmatic, reduced_fits
from ncu_salsa_rt4._raw_archive import unpack_archive
from ncu_salsa_rt4.scan import Scan, ScanLoadError

from .rest import DEFAULT_POLICY
from .workspace import ReviewError


MiB = 1024**2
MAX_ARCHIVE_BYTES = 16 * MiB
MAX_FITS_BYTES = MiB
MAX_REVIEW_BYTES = 24 * MiB
ARCHIVE_LIMITS = ArchiveLimits(
    max_compressed_bytes=MAX_ARCHIVE_BYTES, max_expanded_bytes=64 * MiB,
    max_member_bytes=MiB, max_members=256, max_scans=128,
)


def validate_archive(archive: Path):
    """Read the archive and RAW records without running reduction."""
    with TemporaryDirectory(dir=archive.parent) as directory:
        try:
            for path in unpack_archive(archive, directory, ARCHIVE_LIMITS):
                Scan(path, allow_nonfinite_tsys=True)
        except ScanLoadError as exc:
            raise ReviewError("A RAW scan is invalid or incomplete. Upload the complete observation archive.") from exc
        except (TarError, ValueError, EOFError) as exc:
            raise ReviewError("The RAW archive is invalid, incomplete, or exceeds the supported archive limits.") from exc


def prepare_archive(archive: Path, *, on_off=True, rest_policy=DEFAULT_POLICY):
    try:
        registry = load_transition_registry()
        raw = ScanSet(archive, on_off=on_off, archive_limits=ARCHIVE_LIMITS, compact_memory=True, allow_nonfinite_tsys=True,
                      rest_policy=rest_policy, registry=registry)
        return raw, programmatic.prepare_observation(raw, rest_policy=rest_policy, registry=registry)
    except ScanLoadError as exc:
        raise ReviewError("A RAW scan is invalid or incomplete. Upload the complete observation archive.") from exc
    except (TarError, ValueError, EOFError) as exc:
        raise ReviewError("The RAW archive is invalid, incomplete, or exceeds the supported archive limits.") from exc


def write_product(product, destination, producer_release):
    reduced_fits.write_reduced_fits(product, destination, producer_release=producer_release)
