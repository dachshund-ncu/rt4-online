"""Small warm-process S.T3 comparison. Run explicitly with pytest -s."""

import json
from pathlib import Path
import pickle
from statistics import median
from time import perf_counter

from ncu_salsa_rt4 import initialize_astronomy

from rt4_simple_fits_viewer.ssddr.review import prepare_review, process_view
from rt4_simple_fits_viewer.ssddr.workspace import Workspace
from test_archive_import import Client, SAMPLES, app, refresh, tree


def measure(name, operation, repeats=25):
    samples = []
    for i in range(repeats + 1):
        start = perf_counter()
        operation(i)
        samples.append((perf_counter() - start) * 1000)
    print(name, round(median(samples[1:]), 3), "ms")


def test_warm_operations(tree, app, tmp_path):
    initialize_astronomy()
    raw = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4/tests/data/archives/g32p74_20260226.tar.bz2"
    measure("prepare", lambda i: prepare_review(raw, tmp_path / str(i), on_off=False), repeats=7)
    directory = tmp_path / "1"
    workspace = Workspace.create(json.loads((directory / "metadata.json").read_bytes()), (3, 2))

    def process(i, view):
        for name in ("view.json", "new-cache.pickle", "reduced.fits"):
            (directory / name).unlink(missing_ok=True)
        request = workspace, view, "LHC", i % 10, ["scan"] if view == "scan" else None
        (directory / "request.pickle").write_bytes(pickle.dumps(request))
        process_view(directory, "test")

    measure("scan", lambda i: process(i, "scan"))
    workspace.automatic_calibration = False
    for row in workspace.polarizations.values():
        row.order = [0, 1]
        row.confirmed = True
    measure("export", lambda i: process(i, "export"))
    client = Client(app)
    client.add(SAMPLES[2])
    measure("review", lambda i: client.review())
    measure("refresh", lambda i: refresh(*tree[:2]))
