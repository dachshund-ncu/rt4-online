"""Create new, private B4 fixtures only. Never read a configured archive."""

import argparse
import os
from pathlib import Path
import shutil
import sys

from rt4_online import archive_db, archive_live, archive_shadow


def fixtures(work, full, *, wide=False):
    sys.path.insert(0, str(Path("tests").resolve()))
    from test_archive_collections import variant

    work.mkdir(mode=0o700)
    root, state = work / "fits", work / "state"
    rules = work / "rules.yaml"
    shutil.copyfile("configs/transitions.yaml", rules)
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(rules)
    sizes = [4, 3612, 1868]
    if full:
        rest = 73996 - sum(sizes)
        sizes.extend(rest // 423 + (i < rest % 423) for i in range(423))
    elif wide:
        sizes = [4] + [5480 // 425 + (i < 5480 % 425) for i in range(425)]
    for i, count in enumerate(sizes):
        source = {1: "107.29+5.64", 2: "109.871+2.114"}.get(i, f"20.{i:03}+1.1")
        band = root / source / "m_band"
        path = variant(band / "0.fits", f"sample{i:03}", i % 5)
        raw = path.read_bytes()
        for j in range(1, count):
            (band / f"{j}.fits").write_bytes(raw)
        if i < 330:
            (band / "flagged_obs.dat").write_text("0.fits\n0.fits\n")
        if i < 259:
            (band / "bad.fits").write_bytes(b"not fits")
    return root, state


def prepare(work, full):
    root, state = fixtures(work, full)
    archive_db.initialize(state, root)
    archive_live.refresh(root, state / "index.zip")
    print(archive_shadow.build(state, root)["files"], file=sys.stderr)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    prepare(args.work.absolute(), args.full)
