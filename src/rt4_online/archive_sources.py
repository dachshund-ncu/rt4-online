"""Evidence for operator-reviewed source creation. Never identify a source by proximity."""

from collections import Counter, defaultdict
from functools import lru_cache
import json
from math import degrees, isfinite, radians
import os
from pathlib import Path
import re
import stat
from zipfile import ZipFile

from astropy.coordinates import FK4, FK5, ICRS, SkyCoord, angular_separation
from astropy.time import Time

from .archive import SOURCE, has_text, validate_entry
from .archive_live import LEGACY_SCHEMA, SCHEMA
from .archive_pilot import dataset_id, numeric
from .datasets import ViewerError
from .transitions import published_registry


# The pilot has both LL.ll+BB.bb legacy names and three-place Galactic names.
NAME = re.compile(r"[0-9]{2,3}([.][0-9]{2}[+-][0-9]{1,2}[.][0-9]{2}|[.][0-9]{3}[+-][0-9]{1,2}[.][0-9]{3})")


def position(name):
    match = SOURCE.fullmatch(name)
    if match:
        lon, lat = float(match[1]), float(match[2])
        if 0 <= lon < 360 and -90 <= lat <= 90:
            return lon, lat


def valid_name(name):
    return isinstance(name, str) and bool(NAME.fullmatch(name)) and position(name) is not None


def formatted(coords):
    lon, lat = coords
    return f"{round(lon, 3) % 360:06.3f}{lat:+.3f}"


def separation(first, second):
    """Great-circle distance in degrees, including across longitude zero."""
    return degrees(angular_separation(*map(radians, first), *map(radians, second)))



@lru_cache(maxsize=512)
def galactic(ra, dec, system, equinox):
    # RT4 SRC_RA/SRC_DEC are not WCS axes. EQUINOX alone does not declare their frame.
    if not (has_text(ra) and has_text(dec) and has_text(system)):
        return None
    if not re.fullmatch(r"[0-9]{1,2}h[0-9]{1,2}m[0-9]{1,2}(?:[.][0-9]+)?s", ra):
        return None
    if not re.fullmatch(r"[+-]?[0-9]{1,2}d[0-9]{1,2}m[0-9]{1,2}(?:[.][0-9]+)?s", dec):
        return None
    if int(ra.split("h")[0]) >= 24 or any(int(v) >= 60 for v in re.findall(r"([0-9]+)(?:[.][0-9]+)?[ms]", ra + dec)):
        return None
    system = system.strip().upper()
    try:
        if system == "ICRS":
            frame = ICRS()
        elif system in ("FK5", "FK4") and numeric(equinox):
            frame = (FK5(equinox=Time(equinox, format="jyear")) if system == "FK5"
                     else FK4(equinox=Time(equinox, format="byear")))
        else:
            return None
        coord = SkyCoord(ra, dec, frame=frame).galactic
        point = float(coord.l.deg), float(coord.b.deg)
        return point if all(map(isfinite, point)) else None
    except (ValueError, TypeError, OverflowError):
        return None


def source_coordinates(cards, reasons):
    positions, declared = [], set()
    for hdu in (cards.get("header", {}), cards.get("primary", {})):
        systems = {hdu[key] for key in ("RADESYS", "RADECSYS") if key in hdu}
        declared.update(systems)
        if "SRC_RA" in hdu and "SRC_DEC" in hdu:
            positions.append((hdu["SRC_RA"], hdu["SRC_DEC"], next(iter(systems), None), hdu.get("EQUINOX")))
    if len(declared) > 1:
        reasons.append("Contradictory celestial reference frames.")
        return None
    if not positions:
        return None
    return next((point for args in positions if (point := galactic(*args)) is not None), None)


class History:
    """Optional operator-supplied historical generation, outside live discovery."""

    def __init__(self, index, enabled, registry):
        self.bands = {}
        self.ties = set()
        self.digests = {}
        self.flagged = set()
        path = index.with_name(index.name + ".history")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        except FileNotFoundError:
            return
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Invalid archive history")
            with ZipFile(stream) as archive:
                info = json.loads(archive.read("index.json"))
                if info["schema"] not in (LEGACY_SCHEMA, SCHEMA):
                    raise ValueError("Unknown archive history schema")
                historical = published_registry(info) if info["schema"] == SCHEMA else None
                for key in info["datasets"]:
                    entry = json.loads(archive.read(f"datasets/{key}.json"))
                    validate_entry(entry, live=True)
                    if key != entry["dataset_id"] or dataset_id(entry["object"], entry["transition"]) != key:
                        raise ValueError("Invalid archive history dataset")
                    folders = {Path(*Path(row["path"]).parts[:2]) for row in entry["observations"]}
                    if len(folders) != 1:
                        continue
                    folder = folders.pop()
                    if (len(folder.parts) != 2 or not valid_name(folder.parts[0])
                            or entry["transition"] not in registry.lines
                            or registry.lines[entry["transition"]].sub_cat != folder.name):
                        continue
                    # Preserve historical keys, hashes and flag evidence across policy edits.
                    if historical:
                        for row in entry["observations"]:
                            historical.verify_member(row, folder.name)
                    self.bands[key] = str(folder)
                    if "flag_file" in entry:
                        self.flagged.add(key)
                    if key in enabled:
                        continue
                    self.digests[key] = {row["path"]: row["sha256"] for row in entry["observations"]}
                    counts = Counter(row["mjd_utc"] for row in entry["observations"])
                    for row in entry["observations"]:
                        if counts[row["mjd_utc"]] > 1:
                            self.ties.add((key, row["path"], row["sha256"]))


def directories(root):
    with os.scandir(root) as items:
        return {entry.name: coords for entry in items if (coords := position(entry.name)) is not None}


def alias(name):
    return "".join(name.casefold().split())


def new_groups(inventory, candidates, names):
    """A name is a single reviewed component. The archive owns all remaining path choices."""
    if not isinstance(names, dict) or names.keys() - candidates.keys() or not all(map(valid_name, names.values())):
        raise ViewerError("source_name", "Use a Galactic name such as 107.29+5.64 or 109.871+2.114.")
    if not candidates:
        return {}
    occupied = directories(inventory.root)
    history = inventory.history
    groups = {}
    existing_positions = set(occupied.values())
    nearest = {}
    by_name, by_label = defaultdict(list), defaultdict(list)
    for key, rows in candidates.items():
        label, line = rows[0]["header"]["OBJECT"], rows[0]["identified_transition"]
        prior = history.bands.get(key)
        band = inventory.registry.lines[line].sub_cat
        points = {row["galactic"] for row in rows if row.get("galactic")}
        bins = {formatted(point) for point in points}
        existing = inventory.locations.get(label)
        if not existing and prior:
            # Aliases from a prior generation can suggest a missing band only
            # when a current enabled sibling also has the same documented origin.
            parent = prior.split("/")[0]
            if any(folder and folder.parts[0] == parent and history.bands.get(other) == str(folder)
                   for other, folder in inventory.folders.items()):
                existing = parent
        warnings = []
        if existing:
            name = existing
            warnings.append("Existing source directory. Verify the OBJECT and the missing band.")
        elif prior:
            name = prior.split("/")[0]
            warnings.append("Directory suggested by the operator's previous archive index.")
        elif len(bins) == 1:
            name = next(iter(bins))
        else:
            name = ""
        if len(bins) > 1:
            warnings.append("Different Galactic positions. Verify compatibility before entering a shared name.")
        if any(not row.get("galactic") for row in rows):
            warnings.append("Some coordinates lack a supported declared frame or units. Verify the source independently.")
        if prior:
            known = history.digests.get(key, {})
            changed = []
            for row in rows:
                digest = known.get(f"{prior}/{row['path']}")
                if digest and digest != row["sha256"]:
                    row["reasons"].append("Different bytes at the historical path. Prior SHA-256 " + digest)
                    changed.append(row["path"])
            if changed:
                warnings.append(f"Historical SHA-256 mismatch ({len(changed)}). Inspect before confirming. "
                                + ", ".join(changed[:5]))
        if key in history.flagged:
            warnings.append("Historical flags recorded. Verify the accompanying list before confirming.")
        if key in names:
            if existing and names[key] != existing:
                raise ViewerError("source_name", "An existing OBJECT cannot move to another directory.")
            name = names[key]
        group = groups[key] = dict(id=key, label=label, line=line, band=band, name=name,
                                   existing=bool(existing), warnings=warnings, blocked="", count=0, restored=[])
        if bins:
            warnings.append("FITS Galactic positions (rounded) " + ", ".join(sorted(bins)[:5]))
        if name:
            coords = position(name)
            if coords not in nearest:
                nearest[coords] = sorted((separation(coords, p), n) for n, p in occupied.items())[:4]
            nearby = [(d, n) for d, n in nearest[coords] if n != existing]
            if nearby:
                warnings.append("Nearest directory labels " + ", ".join(f"{n} ({d:.4f}°)" for d, n in nearby[:3]))
            by_name[coords].append(group)
            by_label[alias(label)].append(group)
        if not valid_name(name):
            group["blocked"] = "Enter and check a Galactic directory name."
        elif not existing and (alias(label) in inventory.aliases or position(label) in existing_positions):
            group["blocked"] = "OBJECT conflicts with a known archive label or alias."
        elif any(point == coords and n != existing for n, point in occupied.items()):
            group["blocked"] = "Source name already occupied. No positional merge is allowed."
        elif existing:
            try:
                fd = os.open(inventory.root / existing, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    info = os.fstat(fd)
                    group["parent"] = [info.st_dev, info.st_ino]
                    if not info.st_mode & 0o222 or not os.access(".", os.W_OK | os.X_OK, dir_fd=fd):
                        group["blocked"] = "The source directory is read-only."
                    if band in os.listdir(fd):
                        group["blocked"] = "This band directory already exists. Review its membership."
                finally:
                    os.close(fd)
            except OSError:
                group["blocked"] = "Cannot safely open this source directory."
    for same in by_name.values():
        # A previous archive can document different OBJECT labels for different bands.
        documented = (len({g["band"] for g in same}) == len(same)
                      and all(history.bands.get(g["id"]) == str(Path(g["name"]) / g["band"]) for g in same))
        if (len({g["label"] for g in same}) > 1 and not documented) or len({g["name"] for g in same}) > 1:
            for group in same:
                group["blocked"] = "Multiple OBJECT labels or spellings propose the same directory."
    for same in by_label.values():
        if len({(g["label"], g["name"]) for g in same}) > 1:
            for group in same:
                group["blocked"] = "Conflicting OBJECT spellings or source directories in this batch."
    return groups
