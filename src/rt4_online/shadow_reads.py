"""One-shot differential validation. No server, persistent sessions or archive writes."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from itertools import zip_longest
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from . import create_app, archive_db as store, archive_live as live, archive_shadow as shadow, shadow_compare
from .archive_index import ArchiveSnapshot, Generation, MappingSnapshot
from .archive_matching import evidence
from .archive_sqlite import SQLiteEvidence, SQLiteIndex
from .flags import FITS_NAME
from .shadow_rows import require
from .transitions import load_registry
from .molecule import policy


@dataclass(frozen=True)
class ComparisonIndex:
    """Use ZIP's HTTP validators only after verifying the pair. SQL still checks its own token."""

    snapshot: ArchiveSnapshot
    generation: Generation

    def read(self):
        return self

    def catalogue(self):
        return self.snapshot.catalogue()

    def search(self, text="", **filters):
        return self.snapshot.search(text, **filters)

    def select(self, ids):
        return self.snapshot.select(ids)


def session_state(client, url, count):
    flags = client.get(url + "/archive-flags")
    manifest = client.get(url)
    require(flags.status_code == manifest.status_code == 200, "DB_READ_API")
    flags, data = flags.json, manifest.json
    for doc in (flags, data):
        require(url == f"/api/datasets/{doc.pop('dataset_id')}/revisions/{doc.pop('revision')}", "DB_READ_REVISION")
    positions = {item.pop("id"): i for i, item in enumerate(flags["observations"])}
    require(len(positions) == count, "DB_READ_FLAGS")
    for item in data["observations"]:
        key = item["id"]
        require(item.pop("spectrum_url") == f"{url}/observations/{key}", "DB_READ_URL")
        item["id"] = positions[key]
    require([item["id"] for item in data["observations"]] ==
            [i for i, row in enumerate(flags["observations"]) if not row["excluded"]], "DB_READ_MASK")
    # Random session identifiers also appear in revision-scoped endpoint URLs.
    for key in list(data):
        if key.endswith("_url"):
            data[key] = data[key].replace(url, "{revision}")
    data["export_urls"] = {k: v.replace(url, "{revision}") for k, v in data["export_urls"].items()}
    return flags, data


def download(client, form, selection):
    response = client.post("/archive/download/list", data=form)
    require(response.status_code == 200, "DB_READ_LIST")
    listing = response.json
    selected = [str(item["id"]) for item in listing["observations"]]
    require(len(selected) == len(selection.members), "DB_READ_LIST")
    with client.post("/archive/download", data=dict(form, observation=selected,
                                                   selection=listing["selection"])) as result:
        require(result.status_code == 200, "DB_READ_DOWNLOAD")
        if len(selected) == 1:
            digests = [sha256(result.data).hexdigest()]
        else:
            with ZipFile(BytesIO(result.data)) as zipped:
                digests = [sha256(zipped.read(item)).hexdigest() for item in zipped.infolist()
                           if FITS_NAME.search(item.filename)]
        require(digests == [item.sha256 for item in selection.members], "DB_READ_BYTES")
        return listing, result.headers["Content-Disposition"], sha256(result.data).digest()


def exercise(snapshot, generation, selections, denied):
    """Run real routes with a private test client and no mutation capabilities."""
    app = create_app(config={"TESTING": True})
    app.extensions["archive_index"] = ComparisonIndex(snapshot, generation)
    client = app.test_client()
    page = client.get("/archive")
    require(page.status_code == 200, "DB_READ_PAGE")
    with client.session_transaction() as session:
        csrf = session["csrf"]
    yield "catalogue", sha256(page.data.replace(csrf.encode(), b"{csrf}")).digest()
    for ids in denied:
        for route in ("open", "flag-counts", "download/list", "download"):
            response = client.post("/archive/" + route, data=dict(csrf=csrf, dataset_id=ids))
            require(response.status_code == 404, "DB_READ_ACCESS")
            yield "denial", response.json
    for ids in selections:
        selected = snapshot.select(ids)
        require(selected is not None, "DB_READ_SELECTION")
        yield "selection", selected
        form = dict(csrf=csrf, dataset_id=list(ids))
        counts = client.post("/archive/flag-counts", data=form)
        require(counts.status_code == 200, "DB_READ_FLAGS")
        yield "flag_counts", counts.json
        yield "download", download(client, form, selected)
        opened = client.post("/archive/open", data=dict(form, revision=""))
        if opened.status_code != 200:
            # All excluded or scientifically incompatible unions are legitimate refusals.
            reason = opened.json["error"]["code"]
            refusal = ("transition_mismatch", "unit_mismatch", "incompatible_grid", "velocity_frame_mismatch")
            all_flagged = sum(counts.json["counts"].values()) == len(selected.members)
            require(opened.status_code == 422 and ((reason == "all_excluded" and all_flagged)
                    or (len(ids) > 1 and reason in refusal)), "DB_READ_OPEN")
            yield "refusal", opened.json
            continue
        url = re.search(r'data-dataset-url="([^"]+)"', client.get("/").text)[1]
        require(app.test_client().get(url).status_code == 404, "DB_READ_OWNER")
        yield "open", session_state(client, url, len(selected.members))
        restored = client.post(url + "/archive-flags", data=dict(csrf=csrf, revision=url.split("/")[-1]))
        require(restored.status_code == 200 and client.get(url).status_code == 404, "DB_READ_RESTORE")
        url = restored.json["dataset_url"]
        yield "restore", session_state(client, url, len(selected.members))
        closed = client.post("/close_dataset", data=dict(csrf=csrf, revision=url.split("/")[-1]))
        require(closed.status_code == 303, "DB_READ_CLOSE")


def samples(choices):
    if not choices:
        return []
    def size(key):
        return choices[key].count

    groups = [(min(choices, key=size),), (max(choices, key=size),)]
    for folder in ("109.871+2.114", "107.29+5.64"):
        ids = tuple(k for k, item in choices.items() if item.collection_key == (folder, "m_band", "CH3OH 6668"))
        if ids:
            groups.append(ids)
    return list(dict.fromkeys(groups))


def validate(reference, candidate, denied):
    choices = reference.catalogue().choices
    selected = samples(choices)
    queries = [("", {}), ("g107", {}), ("CH3OH", {}), ("no such source", {})]
    if choices:
        first = next(iter(choices.values()))
        queries.extend([(first.source_label, {}), ("", dict(directory=first.location[0],
                                                            band=first.location[1], line=first.transition_label))])
    for term, filters in queries:
        require(reference.search(term, **filters) == candidate.search(term, **filters), "DB_READ_SEARCH")
    counts = {}
    pairs = (exercise(view, reference.generation, selected, denied) for view in (reference, candidate))
    for left, right in zip_longest(*pairs):
        if left is None or right is None or left != right:
            return dict(status="mismatch", operation=(left or right)[0])
        counts[left[0]] = counts.get(left[0], 0) + 1
    return dict(status="equivalent", datasets=len(choices), searches=len(queries), checks=counts)


@contextmanager
def pair(snapshot, index, root, origin):
    """Check both endpoints even when a difference interrupts the HTTP probes."""
    with live.publication_lock(root, index, readonly=True):
        initial = shadow.inputs(root, index, origin)
        rules = policy(load_registry())
    try:
        yield initial
    finally:
        with live.publication_lock(root, index, readonly=True), shadow.stable_inputs():
            require(initial == shadow.inputs(root, index, origin), "DB_STALE")
            require(rules == policy(load_registry()), "DB_STALE")
            store.unchanged(snapshot.index.path, snapshot.original)
            require(snapshot.index.read().generation == snapshot.generation, "DB_STALE")


def compare_pair(state, root, origin, snapshot, initial):
    # B3 reads every persisted column. Keep that long transaction off the source.
    with TemporaryDirectory(dir=state) as work:
        folder = Path(work) / "db"
        image = store.backup(snapshot.index.path, folder)
        require(image["generation"] == snapshot.generation.stamp, "DB_STALE")
        audit = shadow_compare.compare(state, root, origin, image=folder / store.NAME)
    if audit["mismatches"]:
        stale = {"generation_evidence", "flag_digests", "registry_policy", "inventory", "stale_zip"}
        if stale.intersection(audit["mismatches"]):
            return dict(status="incomparable", error="DB_STALE")
        return dict(status="mismatch", operation="audit", mismatches=audit["mismatches"])

    index = state / "index.zip"
    enabled = snapshot.index.enabled
    with live.publication_lock(root, index, readonly=True):
        archive = live.LiveArchive(root, index, enabled, enable_all=enabled is None)
        reference = archive.read()
        require(archive.version == initial.zip_stat, "DB_STALE")
    physical = SQLiteEvidence(snapshot)
    with os.fdopen(os.open(index, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        require(live.fingerprint(os.fstat(stream.fileno())) == initial.zip_stat, "DB_STALE")
        with ZipFile(stream) as zipped:
            original = live.ZipEvidence(zipped, root)
            require(original.flag_digests == physical.flag_digests, "DB_STALE")
            for left, right in zip_longest(original.files(), physical.files()):
                require(left and right and (left.path, left.fingerprint) == (right.path, right.fingerprint), "DB_STALE")
                require(evidence(left.row) == evidence(right.row) and left.row == right.row, "DB_READ_MATCHING")

    report = validate(reference, snapshot, [[], ["rt4-v1-" + "0" * 64]])
    choices = reference.catalogue().choices
    if report["status"] == "equivalent" and len(choices) >= 2:
        allowed, hidden = list(choices)[:2]
        limited = MappingSnapshot({allowed: choices[allowed]}, reference.generation)
        restricted = SQLiteIndex(state, root, [allowed]).read()
        require(restricted.generation == snapshot.generation, "DB_STALE")
        check = validate(limited, restricted, [[hidden], [allowed, hidden], [allowed, allowed]])
        if check["status"] != "equivalent":
            return check
        report["restricted"] = check["checks"]
    return report


def compare(state, root, origin=None, enabled=None):
    """Gate the application comparison on B3 equivalence and reject intervening changes."""
    from .pilot import require_root

    require_root(root)
    try:
        with store.diagnostics():
            snapshot = SQLiteIndex(state, root, enabled, enable_all=enabled is None).read()
            with pair(snapshot, state / "index.zip", root, origin) as initial:
                return compare_pair(state, root, origin, snapshot, initial)
    except store.DatabaseError as exc:
        if str(exc) in ("DB_CHANGED", "DB_STALE", "DB_NO_GENERATION"):
            return dict(status="incomparable", error=str(exc))
        raise
    except (KeyError, TypeError, IndexError, AttributeError, BadZipFile) as exc:
        raise store.DatabaseError("DB_READ_INVALID") from exc
