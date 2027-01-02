"""Specific workloads on the private copy made by zip_baseline.py."""

from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
from math import ceil
from threading import Event
from time import perf_counter

from astropy.io import fits
from rt4_online import archive_write, pilot
from rt4_online.main import routes
from test_archive import open_request
from test_archive_import import Client
from test_archive_write import Session, pilot_app
from zip_baseline import ROOT, BAND


def synthetic(target, i):
    with fits.open(sorted((ROOT / "sample_data").glob("*.fits"))[0]) as hdus:
        stamp = f"2025-01-01T00:00:{i:02d}"
        hdus[1].header.update({"DATE-OBS": stamp, "TIME": stamp})
        hdus[1].data["Pol 1"][555] += i + 1
        hdus.writeto(target)
    return target


def latency(samples):
    ordered = sorted(samples)
    return dict(n=len(samples), **{f"p{p}_ms": round(1000 * ordered[ceil(len(samples)*p/100)-1], 6)
                                  for p in (50, 95, 99, 100)})


def concurrent(live, work, tree, metrics):
    _, before = live.snapshot(versioned=True)
    ready = Event()
    stop = Event()

    def reader():
        samples = []
        while not stop.is_set():
            start = perf_counter()
            (_, _), version = live.snapshot(versioned=True)
            samples.append((version, perf_counter() - start))
            ready.set()
            if version != before:
                break
            stop.wait(0.02)
        return samples

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(reader)
        try:
            assert ready.wait(10)
            metrics.start()
            pilot.update(tree, work / "state", quiet=True)
            duration = perf_counter() - metrics.started
            samples = future.result(timeout=30)
        finally:
            stop.set()
    result = metrics.finish("concurrent")
    after = live.snapshot(versioned=True)[1]
    assert before != after and [v for v, _ in groupby(samples, lambda x: x[0])] == [before, after]
    return dict(result, writer_s=round(duration, 6), reader=latency([s for _, s in samples]),
                first_new_ms=round(samples[-1][1]*1000, 3))


def run(work, tree, index, case, metrics):
    band = tree / BAND
    extra = band / "phase-a.fits"
    if case in ("add", "modify", "flags", "yaml"):
        if case == "add":
            synthetic(extra, 0)
        elif case == "modify":
            with fits.open(extra, mode="update") as hdus:
                hdus[0].header["VERSION"] = "bench"
        elif case == "flags":
            with (band / "flagged_obs.dat").open("ab") as flags:
                flags.write(b"\nphase-a.fits\n")
        else:
            rules = work / "rules.yaml"
            rules.write_text(rules.read_text().replace("6684518000", "6684518001"))
        metrics.start()
        pilot.update(tree, work / "state", quiet=True)
        result = metrics.finish(case)
        assert result["scans"][0]["published"]
        assert result["scans"][0]["scanned"] == int(case in ("add", "modify"))
        return result

    if case == "startup":
        metrics.start()
    app = pilot_app((tree, index, band), ARCHIVE_ALLOW_UPLOADS=True, ARCHIVE_ALLOW_REPLACEMENTS=True,
                    ARCHIVE_ALLOW_FLAG_WRITES=case == "apply_flags")
    live = app.extensions["archive"]
    try:
        if case == "startup":
            factory = perf_counter() - metrics.started
            page = app.test_client().get("/")
            assert page.status_code == 200
            return dict(metrics.finish(case), factory_s=round(factory, 6), html_bytes=len(page.data))
        if case == "apply_flags":
            session = Session(app)
            flags = session.flags()["observations"]
            previous = [i for i, row in enumerate(flags) if row["archived"]]
            session.edit(*(i for i in previous if flags[i]["filename"] != extra.name))
            metrics.start()
            metrics.probe(archive_write, "stage_index", "stage_zip")
            response = session.apply()
            assert response.status_code == 200 and response.json["count"] == len(previous) - 1
            result = metrics.finish(case)
            assert result["probes"]["commit_zip"] > 0
            return result
        if case == "concurrent":
            synthetic(band / "phase-b.fits", 20)
            return concurrent(live, work, tree, metrics)
        if case == "open":
            choices, _ = live.snapshot()
            folder = "107.29+5.64"
            keys = [k for k, d in choices.items() if d.collection_key == (folder, "m_band", "CH3OH 6668")]
            if not keys:
                keys = [k for k, d in choices.items() if d.source_label == "cepa" and d.transition_label == "CH3OH 6668"]
                folder = "sample"
            client = app.test_client()
            assert client.get("/").status_code == 200
            metrics.start()
            metrics.probe(routes, "select_archive", "selection")
            assert open_request(client, keys).status_code == 200
            result = metrics.finish(case)
            with client.session_transaction() as state:
                active = app.extensions["workspaces"].current(state["workspace"], None)
            return dict(result, g107=folder != "sample", selected=sum(len(choices[k].members) for k in keys),
                        opened=len(active.dataset.observation_ids), datasets=len(keys))

        user = Client(app)
        if case == "import":
            paths = [synthetic(work / f"batch-{i}.fits", i) for i in range(1, 11)]
        else:
            paths = [work / "revised.fits"]
            with fits.open(band / "batch-1.fits") as hdus:
                hdus[0].header["VERSION"] = "Phase A replacement"
                hdus.writeto(paths[0])
        metrics.start()
        ids = [user.add(path) for path in paths]
        rows = user.review()
        expected = "Ready" if case == "import" else "Replacement available"
        assert len(rows) == len(paths) and all(row["status"] == expected for row in rows)
        start = perf_counter()
        response = user.confirm(*ids, confirm=case)
        assert response.status_code == 200 and set(response.json["committed"]) == set(ids)
        return dict(metrics.finish(case), confirmed=len(ids), confirm_s=round(perf_counter()-start, 6))
    finally:
        app.extensions["imports"].close()
        app.extensions["ssddr"].extensions["ssddr_storage"].cleanup()
