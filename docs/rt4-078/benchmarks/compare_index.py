"""Compare the Phase A checkout with this checkout, using the same disposable inputs."""

import argparse
from dataclasses import asdict, is_dataclass
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

BASE = "23cddaf04fb8779010d1530c46819aa17b0b52f2"
SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[3]


def digest(value):
    def encode(item):
        if isinstance(item, Path):
            return str(item)
        if is_dataclass(item):
            return asdict(item)
        raise TypeError(type(item))

    return sha256(json.dumps(value, default=encode, sort_keys=True).encode()).hexdigest()


def prepare(work):
    from test_archive_collections import variant
    from test_transitions import X_CARDS
    from rt4_online.archive_live import refresh

    root = work / "live"
    band = root / "109.871+2.114/m_band"
    variant(band / "a.fits", "cepa")
    variant(band / "b.fits", "cepa", 1)
    variant(band / "run/b.fits", "CepA", 1, short=True)
    variant(band / "other_123456.fits", "CepA", 2, MOLECULE="UNKNOWN")
    variant(band / "x.fits", "cepa", **X_CARDS)
    variant(band / "x2.fits", "cepa", 1, **X_CARDS)
    variant(band / "conflict.fits", "cepa", RESTFREQ=123)
    (band / "bad.fits").write_bytes(b"not FITS")
    (band / "flagged_obs.dat").write_bytes(b"a.fits\na.fits\nx.fits\nmissing.fits\n")
    for folder in ("12.1+1.1", "12.2+1.1"):
        variant(root / folder / "m_band/ambiguous.fits", "ambiguous")
    (work / "state").mkdir()
    rules = Path("configs/transitions.yaml").read_text().replace("sub_cat: x_band", "sub_cat: m_band")
    (work / "rules.yaml").write_text(rules)
    refresh(root, work / "state/index.zip")


def read(app, reference):
    if reference:
        from rt4_online.archive import catalogue_sources, collection_filters, select_archive
        (choices, generated), version = app.extensions["archive"].snapshot(versioned=True)
        generation = generated, sha256(str(version).encode()).hexdigest()
        return (generation, choices, catalogue_sources(choices), collection_filters(choices),
                lambda ids: select_archive(choices, ids))
    view = app.extensions["archive_index"].read()
    page = view.catalogue()
    return (view.generation.generated_utc, view.generation.stamp), page.choices, page.sources, page.filters, view.select


def physical(app, reference):
    from rt4_online.archive_live import metadata
    from rt4_online.transitions import published_registry

    live = app.extensions["archive"]
    if reference:
        with ZipFile(live.index) as zipped:
            info = metadata(zipped, live.root)
            registry = published_registry(info)
            yield digest(info["auxiliary"]["flags"])
            for name, item in json.loads(zipped.read("cache.json")).items():
                row = registry.classify(item["row"], name.split("/", 2)[1])
                yield digest([name, item["stat"], row])
    else:
        with live.evidence(live.version, app.extensions["resources"]) as evidence:
            yield digest(evidence.flag_digests)
            for item in evidence.files():
                yield digest([item.path, item.fingerprint, item.row])


def session(app, ids, selection):
    from test_archive import open_request
    from test_archive_download import choose, URL
    from test_viewer import dataset_url, mutation

    client = app.test_client()
    data = choose(client, ids)
    listing = client.post(URL + "/list", data={k: data[k] for k in ("csrf", "dataset_id")}).json
    assert listing["selection"] == data["selection"]
    with client.post(URL, data=data) as response:
        assert response.status_code == 200
        with ZipFile(BytesIO(response.data)) as zipped:
            files = [(name, sha256(zipped.read(name)).hexdigest()) for name in zipped.namelist()]
        assert [h for name, h in files if name.endswith(".fits")] == [m.sha256 for m in selection.members]
        download = listing, response.headers["Content-Disposition"], files
    assert open_request(client, ids).status_code == 200
    url = dataset_url(client)
    assert app.test_client().get(url).status_code == 404
    assert open_request(client, ids, revision="stale").status_code == 409 and dataset_url(client) == url

    def state(url):
        flags = client.get(url + "/archive-flags").json
        assert url.endswith(f"/{flags.pop('dataset_id')}/revisions/{flags.pop('revision')}")
        rows = client.get(url).json["observations"]
        # Map random IDs to positions in the complete revision, including hidden files.
        positions = {row.pop("id"): i for i, row in enumerate(flags["observations"])}
        assert len(positions) == len(selection.members)
        for row in rows:
            assert row.pop("spectrum_url") == f"{url}/observations/{row['id']}"
            row["id"] = positions[row["id"]]
        assert [r["id"] for r in rows] == [i for i, r in enumerate(flags["observations"]) if not r["excluded"]]
        return digest([flags, rows])

    opened = state(url)
    assert mutation(client, url + "/archive-flags").status_code == 200
    assert client.get(url).status_code == 404
    return dict(download=digest(download), opened=opened, restored=state(dataset_url(client)))


def restricted(tree, index, reference):
    """Check withheld evidence and a re-publication with identical bytes and UTC."""
    from rt4_online import create_app
    from rt4_online.archive_matching import Catalogue
    from test_archive import open_request
    from test_archive_live import config, KEY
    from test_archive_collections import OTHER
    from test_transitions import X_KEY
    from test_viewer import dataset_url

    private = index.with_name("restricted.zip")
    copyfile(index, private)
    app = create_app(config=config(tree, private, [OTHER, KEY]))
    generation, enabled, _, _, resolve = read(app, reference)
    assert list(enabled) == [OTHER, KEY] and resolve([X_KEY]) is None
    inventory = Catalogue(app.extensions["archive"], app.extensions["resources"], replacements=True).inventory()
    client = app.test_client()
    client.get("/archive")
    for keys in ([], [KEY, KEY], [X_KEY], [KEY, X_KEY]):
        assert open_request(client, keys).status_code == 404
    assert open_request(client, KEY).status_code == 200
    url = dataset_url(client)
    before = client.get(url).json
    copyfile(index, private.with_suffix(".next")).replace(private)
    current = read(app, reference)[0]
    assert generation[0] == current[0] and generation[1] != current[1]
    assert client.get("/archive", headers={"X-Archive-Catalogue": generation[1]}).status_code == 409
    assert client.get(url).json == before
    return digest([list(index.items()) for index in
                   (inventory.withheld, inventory.matches, inventory.targets, inventory.occurrences)])


def compare(tree, index, reference, synthetic):
    from rt4_online import create_app
    from rt4_online.archive_live import refresh
    from test_archive_live import document, config, KEY
    from test_archive_collections import OTHER
    from test_transitions import X_KEY

    app = create_app(config=config(tree, index, None) | dict(ARCHIVE_ENABLE_ALL=True))
    generation, choices, sources, filters, select = read(app, reference)
    assert generation == read(app, reference)[0]
    result = dict(generation=digest(generation), enabled=digest(list(choices)), sources=digest(sources),
                  filters=digest(list(filters.items())), datasets=len(choices),
                  membership=digest([digest(select([key])) for key in choices]))
    result["overview"] = digest([(key, value.summary, value.filename_mismatches, value.molecule_mismatches,
                                  value.excluded_count, len(value.members) if reference else value.count)
                                 for key, value in choices.items()])
    hashes = list(physical(app, reference))
    result.update(files=len(hashes) - 1, physical=digest(hashes))
    review_index = index
    if synthetic:
        if not reference:
            review_index = index.with_name("rebuilt.zip")
            refresh(tree, review_index)
        assert document(review_index, "review")["multiple_locations"]
        result["restricted"] = restricted(tree, index, reference)
        groups = dict(S1=[KEY, OTHER], second=[X_KEY])
    else:
        groups = {name: [key for key in choices if select([key]).collection_key == (folder, "m_band", "CH3OH 6668")]
                  for name, folder in (("G107", "107.29+5.64"), ("S1", "109.871+2.114"))}
    result["review"] = digest(document(review_index, "review"))
    for name, ids in groups.items():
        assert ids
        selection = select(ids)
        result[name] = dict(members=len(selection.members), ordered=digest(selection),
                            **session(app, ids, selection))
    return result


def benchmark(work, tree, index, reference, case):
    from cases import run
    from metrics import Metrics
    from rt4_online import create_app, archive_download
    from test_archive_live import config

    with Metrics(index) as metrics:
        if case in ("startup", "open"):
            return run(work, tree, index, case, metrics)
        app = create_app(config=config(tree, index, None) | dict(ARCHIVE_ENABLE_ALL=True))
        generation, choices, _, _, select = read(app, reference)
        keys = [key for key in choices if select([key]).collection_key == ("107.29+5.64", "m_band", "CH3OH 6668")]
        assert keys
        if reference:
            def resolve():
                return archive_download.resolve(choices, generation[0], keys)
        else:
            view = app.extensions["archive_index"].read()

            def resolve():
                return archive_download.resolve(view, keys)

        def prepare_download():
            return archive_download.listing(*resolve())

        function, n = {"catalogue": (lambda: read(app, reference), 50),
                       "selection": (lambda: select(keys), 50), "listing": (prepare_download, 10)}[case]
        metrics.start()
        for _ in range(n):
            function()
        result = metrics.finish(case)
        assert not result["scans"] and not result["probes"]
        return dict(result, n=n)


def worker(work, case, reference):
    # Each interpreter loads both application and Phase A probes from its own checkout.
    root = Path.cwd()
    sys.path[:1] = [str(root / name) for name in ("src", "tests", "docs/rt4-078/benchmarks")]
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(work / "rules.yaml")
    import rt4_online
    assert Path(rt4_online.__file__).resolve().is_relative_to(root / "src")
    tree, index = work / "live", work / "state/index.zip"
    if case == "prepare":
        prepare(work)
    elif case in ("synthetic", "full"):
        print(json.dumps(compare(tree, index, reference, case == "synthetic")))
    else:
        print(json.dumps(benchmark(work, tree, index, reference, case)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--copy", type=Path, help="Prepared disposable Phase A work directory")
    args = parser.parse_args()
    base = args.reference.resolve()
    assert base != ROOT and not (base / "src/rt4_online/archive_index.py").exists()
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=base, text=True).strip() == BASE
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "src", "tests", "docs/rt4-078/benchmarks"],
                   cwd=base, check=True)

    def invoke(work, case, reference):
        command = [sys.executable, SCRIPT, "--worker", work, case, str(int(reference))]
        return subprocess.check_output(command, cwd=base if reference else ROOT, text=True,
                                       env=dict(os.environ, OPENBLAS_NUM_THREADS="1"))

    def check(work, case):
        before, after = [json.loads(invoke(work, case, ref)) for ref in (True, False)]
        assert before == after, [key for key in before.keys() | after.keys() if before.get(key) != after.get(key)]
        groups = {name: row["members"] for name, row in before.items() if isinstance(row, dict)}
        print(case, "matched", before["datasets"], "datasets,", before["files"], "files", groups, flush=True)

    with TemporaryDirectory() as scratch:
        invoke(scratch, "prepare", True)
        check(scratch, "synthetic")
    if args.copy:
        work = args.copy.resolve(strict=True)
        check(work, "full")
        for case in ("startup", "catalogue", "selection", "open", "listing"):
            for ref in (True, False):
                print("reference" if ref else "candidate", invoke(work, case, ref).strip(), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    if sys.argv[1:2] == ["--worker"]:
        worker(Path(sys.argv[2]), sys.argv[3], bool(int(sys.argv[4])))
    else:
        main()
