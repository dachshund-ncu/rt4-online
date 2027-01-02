"""ZIP baseline on an automatically removed private tree, Python 3.13 on Linux."""

import argparse
import json
from multiprocessing import get_context
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests"))
BAND = Path("109.871+2.114/m_band")
CASES = ("build", "startup", "unchanged", "open", "add", "modify", "flags",
         "yaml", "import", "replace", "concurrent", "apply_flags")


def prepare(work, source):
    tree = work / "live"
    if source:
        # Never follow links, even inside the supplied tree.
        shutil.copytree(source, tree, symlinks=True, copy_function=shutil.copyfile)
        if any(p.is_symlink() for p in tree.rglob("*")):
            raise ValueError("Use a stable source tree without symlinks")
    else:
        shutil.copytree(ROOT / "sample_data", tree / BAND)
    (work / "state").mkdir()
    shutil.copyfile(ROOT / "configs/transitions.yaml", work / "rules.yaml")


def worker(work, case):
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(work / "rules.yaml")
    from metrics import Metrics
    from rt4_online import pilot

    tree, state = work / "live", work / "state"
    index = state / "index.zip"
    with Metrics(index) as metrics:
        if case == "browser":
            from browser import measure
            print(json.dumps(measure(work, tree, index)), flush=True)
            return
        if case in ("build", "unchanged"):
            metrics.start()
            pilot.update(tree, state, quiet=True)
            result = metrics.finish(case)
            assert result["scans"][0]["published"] == (case == "build")
        else:
            from cases import run
            result = run(work, tree, index, case, metrics)
    print(json.dumps(result, sort_keys=True), flush=True)


def main():
    if not __debug__:
        raise SystemExit("Run without -O to enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Quiescent input with the pilot Cep A layout")
    parser.add_argument("--browser", action="store_true", help="Also measure the rendered page with Firefox")
    parser.add_argument("--scratch", type=Path, required=True, help="Existing local scratch parent")
    args = parser.parse_args()
    scratch = args.scratch.resolve(strict=True)
    source = args.archive.resolve(strict=True) if args.archive else None
    if scratch.is_relative_to(source or ROOT / "sample_data"):
        parser.error("Scratch must be outside the input archive")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        work = Path(tmp)
        prepare(work, source)
        print(json.dumps(dict(input="local" if source else "sample_data", python=sys.version.split()[0])), flush=True)
        cases = CASES + ("browser",) if args.browser else CASES
        for case in cases:
            proc = get_context("spawn").Process(target=worker, args=(work, case))
            proc.start()
            proc.join()
            if proc.exitcode:
                raise SystemExit(f"{case} failed, discard partial run")


if __name__ == "__main__":
    main()
