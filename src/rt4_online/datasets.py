"""Load reduced FITS observations without HTTP or workspace state."""

from bz2 import BZ2File
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
import errno
from gzip import open as gzip_open
from io import SEEK_END
from pathlib import Path, PureWindowsPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Lock
from uuid import uuid4

import ncu_salsa_rt4 as salsa
from fitsio import FITS
from ncu_salsa_rt4 import FitsCube, FitsLoadError, FitsSpectrum
from ncu_salsa_rt4.noise import (
    CLIPPED_NOISE, DESKTOP_WINDOW_POLICY, LEGACY_DESKTOP_RMS, LEGACY_SALSA_FITS_RMS, POOLED_NOISE,
    SALSA_FITS_POLICY, desktop_noise,
)

from .archive import ArchiveMember, ArchiveMemberError, FILENAME_MISMATCH
from .transitions import (MOLECULE_MISMATCH, REFERENCE, Registry, RegistryError, Resolution,
                          load_registry, rest_conflicts)

# Keep the locked SALSA release usable until the batch API ships.
FitsSpectrumBatch = getattr(salsa, "FitsSpectrumBatch", None)

STORAGE_FULL = (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))


class ViewerError(ValueError):
    def __init__(self, code, message, status=422):
        super().__init__(message)
        self.code = code
        self.status = status


def local_registry():
    try:
        return load_registry()
    except RegistryError:
        # Keep individual spectra inspectable. Joint operations fail closed.
        return None


@dataclass(frozen=True)
class Dataset:
    id: str
    observation_ids: tuple[str, ...]
    _spectra: tuple[FitsSpectrum, ...]
    export_source_label: str
    noise_estimator: str = CLIPPED_NOISE
    archive_transition: str | None = None
    registry: Registry | None = field(default_factory=local_registry, repr=False)
    rotation_history: dict = field(default_factory=dict, repr=False, compare=False)
    _resolutions: dict = field(init=False, repr=False, compare=False)
    _desktop_noise_cache: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    common_channel_count: int = field(init=False)
    max_channel_count: int = field(init=False)
    sample_count: int = field(init=False)
    _index: dict = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        widths = [len(spectrum.velocity_table) for spectrum in self._spectra]
        object.__setattr__(self, "common_channel_count", min(widths))
        object.__setattr__(self, "max_channel_count", max(widths))
        object.__setattr__(self, "sample_count", sum(widths))
        object.__setattr__(self, "_index", dict(zip(self.observation_ids, range(len(widths)))))

        # Flag edits retain this immutable policy. Archive members already carry
        # the verified decision of their index generation, even after a refresh.
        settings = {(s._rest_frequency_hz, s._has_polarization_rest) for s in self._spectra}
        decisions = {key: self._resolve(*key) for key in settings}
        object.__setattr__(self, "_resolutions", {
            s: (s._rest_frequency_hz, decisions[s._rest_frequency_hz, s._has_polarization_rest])
            for s in self._spectra
        })

    def _resolve(self, hz, explicit):
        if self.archive_transition is not None:
            decision = Resolution(self.archive_transition)
        elif self.registry is None:
            return Resolution(None, ("Cannot identify the transition. Check transitions.yaml and reopen the files.",))
        else:
            decision = self.registry.resolve_frequency(hz, explicit)
            if decision.issues:
                return decision
        line = REFERENCE.identify(hz).transition
        if not line or line.fits_label != decision.transition:
            return Resolution(None, (f"Archive and SALSA cannot confirm the same transition at {hz} Hz.",))
        return decision

    def resolution(self, spectrum):
        hz, decision = self._resolutions[spectrum]
        if hz != spectrum._rest_frequency_hz:
            raise ViewerError("transition_mismatch", "FITS rest frequencies changed after admission. Reload the dataset.")
        if conflict := getattr(spectrum, "viewer_properties", {}).get("REST conflict"):
            return Resolution(None, (conflict,))
        return decision

    def noise_provenance(self, *, salsa=False, common_width=False):
        if self.noise_estimator == CLIPPED_NOISE:
            return {"noise_estimator": CLIPPED_NOISE, "noise_region_policy": SALSA_FITS_POLICY,
                    "noise_window_reference": "native_width",
                    "rms_method": "Pooled noise after regional 3σ median/MAD clipping (up to 5 passes), native FITS windows"}
        estimator, policy = (self.noise_estimator, DESKTOP_WINDOW_POLICY)
        if salsa:
            estimator = POOLED_NOISE if estimator == POOLED_NOISE else LEGACY_SALSA_FITS_RMS
            policy = SALSA_FITS_POLICY
        label = "Pooled noise standard deviation" if estimator == POOLED_NOISE else "Legacy RMS"
        domain = ("SALSA FITS edge windows" if salsa else
                  "Desktop default windows at dataset common width" if common_width else
                  "Desktop default windows at each observation's native width")
        return {"noise_estimator": estimator, "noise_region_policy": policy,
                "noise_window_reference": "common_width" if common_width else "native_width",
                "rms_method": f"{label}, {domain}"}

    def desktop_noise(self, spectrum, field, *, common_width=False):
        if self.noise_estimator == CLIPPED_NOISE:
            return getattr(spectrum, {"i_tab": "rmsIhc", "v_tab": "rmsVhc",
                                      "lhc_tab": "rmsLhc", "rhc_tab": "rmsRhc"}[field])
        samples = getattr(spectrum, field)
        width = self.common_channel_count if common_width else len(samples)
        key = (spectrum, field, width)
        try:
            return self._desktop_noise_cache[key]
        except KeyError:
            value = desktop_noise(samples, width, estimator=self.noise_estimator)
            return self._desktop_noise_cache.setdefault(key, value)

    def observation_index(self, observation_id):
        try:
            return self._index[observation_id]
        except KeyError:
            raise ViewerError("observation_not_found", "Observation is not in this dataset.", 404) from None

    def cube(self, start=0, stop=None):
        # Load from the already admitted spectra. Never consult flags in cwd.
        with TemporaryDirectory() as catalog:
            cube = FitsCube(cat_with_source=catalog, fits_files=[], strict=True)
        cube.spectra = list(self._spectra[start:stop])
        return cube

    def spectrum(self, observation_id):
        return self._spectra[self.observation_index(observation_id)]


@contextmanager
def input_path(source, local, directory, size, remaining, reservation):
    """Provide CFITSIO a path, with bounded scratch for streamed or gzip/bzip2 input."""
    if isinstance(source, ArchiveMember):
        reservation.resize(memory=remaining + size + 256 * 1024, temp=size)
        path = Path(directory) / "spectrum.fits"
        try:
            source.stage(path)
            yield path, size
        finally:
            path.unlink(missing_ok=True)
        return
    with (source.open("rb") if local else nullcontext(source.stream)) as stream:
        stream.seek(0)
        magic = stream.read(3)
        stream.seek(0)
        compression = {b"\x1f\x8b": gzip_open, b"BZ": BZ2File}.get(magic[:2])
        if local and compression is None:
            yield source, size
            return
        path = Path(directory) / "spectrum.fits"
        try:
            if compression is None:
                reservation.resize(memory=remaining + 256 * 1024, temp=size)
                with path.open("wb") as file:
                    copyfileobj(stream, file)
            else:
                written = budget = 0
                with compression(stream, "rb") as expanded, path.open("wb") as file:
                    while block := expanded.read(256 * 1024):
                        written += len(block)
                        if written > budget:
                            budget = written + 1024 ** 2
                            reservation.resize(memory=remaining + 1024 ** 2, temp=budget)
                        file.write(block)
                size = written
            # The scratch blocks now appear in filesystem and system usage.
            yield path, size
        finally:
            path.unlink(missing_ok=True)


def rest_properties(header):
    """Report only recorded values. Older headers have no RAW normalization history."""
    policies = {"legacy_bounded": "Historical — bounded", "legacy_exact": "Historical — exact replay",
                "legacy": "Historical — exact replay", "native": "Native — RAW declaration"}
    policy = header.get("RESTPOL")
    fields = {"Rest frequency handling": policies.get(str(policy), str(policy or "Unknown"))}
    cards = ["RESTPOL", "TRNVER", "TRNSHA", "TRNCONF", "RHDIFF", "GRIDMATCH"]
    warnings = []
    if header.get("GRIDMATCH") is False:
        warnings.append("Polarization grids differ")
    if header.get("TRNCONF") is True:
        warnings.append("Conflicting polarization identifications")
    if header.get("RHDIFF"):
        warnings.append("RAW declarations differ between polarizations")
    if "FREQ1" in header and "FREQ2" in header and header["FREQ1"] != header["FREQ2"]:
        warnings.append("Effective REST settings differ")
    for n, hand in enumerate(("LHC", "RHC"), 1):
        cards.extend(f"{key}{n}" for key in ("FREQ", "RDECL", "RCHANG", "RDECIS", "RCORR",
                                             "TRNID", "TRNMAT", "TUNDIFF", "TUNGRID"))
        transition = header.get(f"TRNID{n}", "Unknown")
        match = header.get(f"TRNMAT{n}", "Unknown")
        fields[f"{hand} transition · match"] = f"{transition} · {match}"
        for key, label in (("RDECL", "Declared REST"), ("FREQ", "Effective REST"), ("RCORR", "Correction")):
            hz = header.get(f"{key}{n}")
            value = "Unavailable"
            if type(hz) in (float, int):
                value = f"{hz:+.15g} Hz" if key == "RCORR" else f"{hz / 1e6:.6f} MHz"
            fields[f"{hand} {label}"] = value
        if transition == "UNKNOWN":
            warnings.append(f"{hand} unidentified")
        if header.get(f"RDECIS{n}") == "outside_correction_range":
            warnings.append(f"{hand} outside correction range")
        if header.get(f"TUNGRID{n}") is False:
            warnings.append(f"{hand} incompatible scan grids")
        if changes := header.get(f"TUNDIFF{n}"):
            fields[f"{hand} tuning"] = f"Selected scans differing from first tuning · {changes}"
    if warnings:
        fields["REST warnings"] = " · ".join(warnings)
    fields.update({key: str(header[key]) for key in cards if key in header})
    return fields


def original_properties(path, headers=None):
    """Read only the desktop's relevant header cards, never observation paths."""
    fields = {"OBJECT": "", "EQUINOX": "", "SRC_RA": "", "SRC_DEC": "",
              "DATE-OBS": "", "FREQ": "Hz", "FRQ_BEG": "MHz", "FRQ_END": "MHz",
              "FRQ_RANG": "MHz", "VSYS": "km/s", "DOPP_VSU": "km/s",
              "DOPP_VOB": "km/s", "DOPP_VTO": "km/s", "MOLECULE": "",
              "AZ": "deg", "Z": "deg", "TSYS": "K", "TSYS1": "K", "TSYS2": "K"}
    if headers is None:
        with FITS(str(path)) as fits:
            headers = fits[0].read_header(), fits[1].read_header()
    primary, header = headers
    properties = {key + (f" ({unit})" if unit else ""): str(header[key])
                  for key, unit in fields.items() if key in header}
    for key in ("SPECSYS", "VELREF", "VELDEF", "RADESYS", "RADECSYS", "EQUINOX", "SRC_RA", "SRC_DEC"):
        for hdu, cards in enumerate((primary, header)):
            if key in cards:
                properties[f"HDU {hdu} {key}"] = str(cards[key])
    for key in ("RT4TUNE", "ROTVER", "TUNMODE"):
        if key in header:
            properties[key] = str(header[key])
    for n in (1, 2):
        for name in ("BBC", "TUNREF", "TUNBBC", "TUNVAR", "SIDE", "LO1RAW", "LO1EFF", "BBCFR", "FVIDEO"):
            key = f"{name}{n}"
            if key in header:
                unit = " (Hz)" if name in ("LO1RAW", "LO1EFF", "BBCFR", "FVIDEO") else ""
                properties[key + unit] = str(header[key])
    conflicts = []
    for hdu, cards in enumerate(headers):
        if ("FREQ1" in cards) != ("FREQ2" in cards):
            conflicts.append(f"Incomplete HDU {hdu} FREQ1/FREQ2 pair")
        conflicts.extend(rest_conflicts(cards, hdu, header["FREQ"]))
        for key in ("RESTFRQ", "RESTFREQ"):
            if key in cards:
                properties[f"HDU {hdu} {key} (Hz)"] = str(cards[key])
    if conflicts:
        properties["REST conflict"] = " · ".join(conflicts)
    properties.update(rest_properties(header))
    return properties


def load_dataset(sources, *, max_files=None, max_bytes=None, max_samples=None, reservation=None,
                 noise_estimator=CLIPPED_NOISE):
    """Eagerly read paths or named uploads without retaining input handles."""
    if noise_estimator not in (CLIPPED_NOISE, POOLED_NOISE, LEGACY_DESKTOP_RMS):
        raise ViewerError("invalid_noise_estimator", "Choose clipped, pooled noise or the historical viewer estimates.", 400)
    if not sources:
        raise ViewerError("no_files", "Choose one or more reduced RT4 FITS files.", 400)
    if max_files is not None and len(sources) > max_files:
        raise ViewerError("too_many_files", f"Choose at most {max_files} FITS files.", 413)
    sizes = []
    for source in sources:
        if isinstance(source, ArchiveMember):
            if reservation is None:
                raise ValueError("Archive loading requires a resource reservation.")
            sizes.append(source.size_bytes)
            continue
        try:
            size = source.stat().st_size if isinstance(source, Path) else source.stream.seek(0, SEEK_END)
        except OSError:
            raise ViewerError("unreadable_file", "An input file could not be read. Check the files and try again.") from None
        sizes.append(size)
    if max_bytes is not None and sum(sizes) > max_bytes:
        raise ViewerError("dataset_too_large", "The FITS files exceed the dataset byte limit.", 413)
    if reservation is None:
        return _decode_dataset(sources, sizes, max_samples, None, None, noise_estimator)
    # Typical reduced RT4 tables retain their record array, Stokes arrays and velocity.
    pending = sum(size * 2 + 4096 for size in sizes)
    reservation.resize(memory=pending + 256 * 1024)
    with TemporaryDirectory() as directory:
        return _decode_dataset(sources, sizes, max_samples, reservation, directory, noise_estimator, pending)


def _invalid_spectrum(exc, name):
    # Never include native errors containing private local or staged paths.
    issue = getattr(exc, "field", None) or str(exc).partition(", ")[2].partition(":")[0]
    field = ""
    if issue and issue.replace(" ", "").replace("/", "").replace("-", "").isalnum():
        field = f" Check the {issue} field or extension."
    return ViewerError("invalid_fits", f"{name} could not be read as a reduced RT4 FITS spectrum.{field}")


def _legacy_decode(path, estimator, admit):
    """Compatibility path for SALSA 0.3.1."""
    if admit is not None:
        try:
            with FITS(str(path)) as fits:
                hdu = fits[1]
                rows = hdu.get_nrows() if hdu.get_exttype() == "BINARY_TBL" else 0
                fields = hdu.get_rec_dtype()[0].itemsize if rows else 0
        except (OSError, ValueError, IndexError):
            rows = fields = 0  # SALSA supplies the scientific validation error.
        admit(rows, fields)
    spectrum = FitsSpectrum(str(path), noise_estimator=estimator)
    spectrum.viewer_properties = original_properties(path)
    return spectrum


def _decode_dataset(sources, sizes, max_samples, reservation, directory, noise_estimator, pending=0):
    salsa_estimator = LEGACY_SALSA_FITS_RMS if noise_estimator == LEGACY_DESKTOP_RMS else noise_estimator
    total_samples = 0
    spectra = []
    transitions = set()
    # Manifest comparisons must finish before touching the next member.
    # Preserve the single-stream API for unreserved programmatic uploads.
    batch = None
    properties = []
    # Archive members already have digest-checked storage. Keep one private,
    # anonymous file per user dataset for exact write-back templates, never
    # one open handle per spectrum. Rows borrow it for the workspace lifetime.
    templates = []
    spool = None
    lock = Lock()

    def retain(path, source):
        nonlocal spool
        if isinstance(source, ArchiveMember):
            templates.append(source)
            return
        if spool is None:
            spool = TemporaryFile()
        start = spool.tell()
        with path.open("rb") as stream:
            copyfileobj(stream, spool)
        templates.append((spool, lock, start, spool.tell() - start))

    if FitsSpectrumBatch is not None and not any(isinstance(s, ArchiveMember) for s in sources):
        if reservation is not None or all(isinstance(s, Path) for s in sources):
            batch = FitsSpectrumBatch(noise_estimator=salsa_estimator)

    noise_workspace = batch.noise_workspace_bytes(len(sources)) if batch and reservation is not None else 0

    def check_samples(count):
        if max_samples is not None and total_samples + count > max_samples:
            raise ViewerError("too_many_samples", "The series exceeds the decoded channel limit. Load fewer observations.", 413)

    for source, size in zip(sources, sizes):
        local = isinstance(source, Path)
        filename = source.name if local else source.filename.rsplit("/", 1)[-1]
        name = filename if isinstance(source, ArchiveMember) else PureWindowsPath(filename).name
        try:
            if reservation is None and not local:
                # Give programmatic uploads the same two-HDU checks as local files.
                with TemporaryDirectory() as scratch:
                    path = Path(scratch) / "spectrum.fits"
                    source.stream.seek(0)
                    with path.open("wb") as target:
                        copyfileobj(source.stream, target)
                    spectrum = _legacy_decode(path, salsa_estimator, None)
                    retain(path, source)
            else:
                if reservation is None:
                    staged = nullcontext((source, size))
                else:
                    pending -= size * 2 + 4096
                    staged = input_path(source, local, directory, size, pending, reservation)
                with staged as (path, decoded):
                    template_bytes = 0 if isinstance(source, ArchiveMember) else decoded

                    def admit(rows, fields):
                        check_samples(rows)
                        allocation = max(decoded * 4, rows * (2 * fields + 96))
                        reservation.resize(memory=pending + allocation + 256 * 1024 + noise_workspace,
                                           temp=template_bytes)

                    if reservation is not None:
                        reservation.resize(memory=pending + decoded * 4 + 256 * 1024, temp=template_bytes)
                    guard = admit if reservation is not None else None
                    if FitsSpectrumBatch is None:
                        spectrum = _legacy_decode(path, salsa_estimator, guard)
                    else:
                        reader = batch or FitsSpectrumBatch(noise_estimator=salsa_estimator, batch_utc=False)

                        def headers(primary, extension):
                            properties.append(original_properties(path, (primary, extension)))

                        count = reader.add(path, admit=guard, headers=headers, filename=name)
                        if batch is None:
                            spectrum, = reader.finish()
                            spectrum.viewer_properties = properties.pop()
                    retain(path, source)
                    if isinstance(source, ArchiveMember) and spectrum.mjd != source.mjd_utc:
                        raise ArchiveMemberError(f"Archive member {name} disagrees with the manifest UTC MJD.")
                if reservation is not None:
                    reservation.resize(memory=pending + 256 * 1024)
            if batch is None:
                spectrum.fits_original_fname = name
                spectra.append(spectrum)
                count = len(spectrum.velocity_table)
            check_samples(count)
            total_samples += count
        except EOFError:
            raise ViewerError("invalid_fits", f"{name} contains a truncated compressed FITS stream.") from None
        except FitsLoadError as exc:
            raise _invalid_spectrum(exc, getattr(exc, "filename", name)) from None
        except OSError as exc:
            if exc.errno in STORAGE_FULL:
                raise ViewerError("temporary_storage", "Temporary storage filled during FITS decoding. Free space and try again.", 503) from None
            raise ViewerError("unreadable_file", f"{name} could not be read. Check the file and try again.") from None
        if batch is not None:
            continue
        if isinstance(source, ArchiveMember) and source.differing_label is not None:
            spectrum.viewer_properties["Filename label"] = source.differing_label
            spectrum.viewer_properties["Archive provenance"] = FILENAME_MISMATCH
        identification = source.transition if isinstance(source, ArchiveMember) else None
        if identification:
            if (spectrum._rest_frequency_hz != identification.rest_frequency_hz
                    or spectrum.viewer_properties["MOLECULE"] != identification.molecule):
                raise ArchiveMemberError(f"Archive member {name} disagrees with the indexed transition evidence.")
            transitions.add((identification.name, identification.policy, identification.registry_digest))
            hz = identification.rest_frequency_hz
            spectrum.viewer_properties.update({
                "Identified transition": identification.name,
                "Original MOLECULE": identification.molecule,
                "Rest frequency": f"{int(hz) if hz == int(hz) else hz} Hz",
                "Identification": identification.method,
                "Identification policy": identification.policy,
                "Archive registry SHA-256": identification.registry_digest,
            })
            if identification.name != identification.molecule:
                spectrum.viewer_properties["Diagnostic"] = MOLECULE_MISMATCH
        else:
            transitions.add(None)
    if batch is not None:
        try:
            if noise_workspace:
                reservation.resize(memory=pending + 256 * 1024 + noise_workspace)
            spectra = batch.finish()
            if noise_workspace:
                reservation.resize(memory=pending + 256 * 1024)
        except FitsLoadError as exc:
            raise _invalid_spectrum(exc, exc.filename) from None
        for spectrum, fields in zip(spectra, properties, strict=True):
            spectrum.viewer_properties = fields
        transitions.add(None)
    for index, (spectrum, template) in enumerate(zip(spectra, templates, strict=True)):
        spectrum.viewer_input_index = index
        spectrum.rotation_template = template
        spectrum.fits_input = None
        for array in (spectrum.velocity_table, spectrum.i_tab, spectrum.v_tab, spectrum.lhc_tab, spectrum.rhc_tab):
            array.flags.writeable = False
    export_source_label = spectra[-1].sourcename
    spectra.sort(key=lambda spectrum: spectrum.mjd)
    if len(transitions) != 1:
        raise ViewerError("transition_mismatch", "Select one archive transition and registry generation.")
    verified = transitions.pop()
    return Dataset(uuid4().hex, tuple(uuid4().hex for _ in spectra), tuple(spectra), export_source_label,
                   noise_estimator, archive_transition=verified[0] if verified else None,
                   registry=None if verified else local_registry())
