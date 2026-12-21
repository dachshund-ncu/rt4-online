"""Measure each refresh in a fresh process against a disposable full archive."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import yaml


MEASURE = """
from pathlib import Path
import json, resource, sys, time
sys.path.insert(0, sys.argv[1])
load_ms = None
# The comparison checks out the original, pre-registry revision.
if sys.argv[2] == "baseline":
    from rt4_simple_fits_viewer.archive_live import refresh
else:
    from rt4_online.archive_live import refresh
    from rt4_online.transitions import load_registry
    start = time.perf_counter()
    registry = load_registry()
    load_ms = (time.perf_counter() - start) * 1000
start = time.perf_counter()
stats = refresh(Path("copy"), Path("index.zip"))
stats.update(elapsed=time.perf_counter()-start, registry_ms=load_ms,
             peak_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
print(json.dumps(stats))
"""


def compare(before, after):
    with ZipFile(before) as old, ZipFile(after) as new:
        left, right = [json.loads(z.read("index.json")) for z in (old, new)]
        for field in ("datasets", "inventory", "auxiliary"):
            assert left[field] == right[field], field
        sources = set()
        for key in left["datasets"]:
            name = f"datasets/{key}.json"
            assert old.read(name) == new.read(name), key
            sources.add(left["datasets"][key]["band"].split("/")[0])
        assert json.loads(old.read("review.json"))["flag_files"] == json.loads(new.read("review.json"))["flag_files"]
        print("Identical dataset records", len(left["datasets"]), "sources", len(sources),
              "flag lists", len(left["auxiliary"]["flags"]), flush=True)


def run(work, archive, baseline):
    source = Path(__file__).resolve().parents[1] / "src"
    path = work / "transitions.yaml"
    original = (source.parent / "configs/transitions.yaml").read_text()
    path.write_text(original)
    shutil.copytree(archive, work / "copy", symlinks=True)
    index = work / "index.zip"

    def measure(case):
        src = baseline if case == "baseline" else source
        value = subprocess.check_output([sys.executable, "-B", "-c", MEASURE, src, case], cwd=work,
                                        env=dict(os.environ, RT4_ARCHIVE_TRANSITIONS_FILE=str(path)))
        print(case, value.decode().strip(), flush=True)
        return json.loads(value)

    measure("baseline")
    previous = work / "baseline.zip"
    shutil.copyfile(index, previous)
    assert measure("migration")["published"]
    compare(previous, index)
    assert not measure("warm")["published"]
    policy = yaml.safe_load(original)
    del policy["CH3OH 12178"]
    path.write_text(yaml.safe_dump(policy))
    assert measure("removed")["published"]
    path.write_text(original)
    assert measure("restored")["published"]
    compare(previous, index)
    index.rename(work / "restored.zip")
    measure("fresh")
    compare(previous, index)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--baseline-src", required=True, type=Path)
    args = parser.parse_args()
    baseline = args.baseline_src.resolve()
    assert (baseline / "rt4_simple_fits_viewer/archive_live.py").is_file()
    with TemporaryDirectory() as temp:
        run(Path(temp).resolve(), args.archive, baseline)
