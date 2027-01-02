"""One process per B3 measurement, on an explicitly prepared disposable tree."""

import argparse
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from metrics import Metrics
from rt4_online import archive_db, archive_shadow, pilot


def measure(action, work):
    state, root = work / "state", work / "fits"
    os.environ["RT4_ARCHIVE_TRANSITIONS_FILE"] = str(work / "rules.yaml")
    path = archive_db.location(state, root)
    result = {}
    with Metrics(state / "index.zip" if action == "zip" else path) as metrics:
        metrics.start()
        if action == "zip":
            pilot.update(root, state, quiet=True)
        elif action == "build":
            publish = archive_shadow.publish

            def measured(*args):
                published = publish(*args)
                _, sides = archive_db.files(path)
                metrics.times["journal_bytes_before_commit"] = sum(sides.values())
                return published

            with patch.object(archive_shadow, "publish", measured):
                result = archive_shadow.build(state, root)
        else:
            with TemporaryDirectory(dir=state) as temp:
                folder = Path(temp) / "db"
                with archive_shadow.live.publication_lock(root, state / "index.zip", readonly=True):
                    result = archive_db.backup(path, folder)
                start = monotonic()
                # Copy only the closed, verified standalone image, never the active database.
                image = Path(temp) / "isolated"
                shutil.copytree(folder, image)
                restored = archive_db.verify_image(image / path.name, archive_db.image_identity(result))
                result["restore_verify_seconds"] = monotonic() - start
                result["restored_generation"] = restored["generation"]
                from rt4_online.shadow_compare import compare
                result["comparison"] = compare(state, root, image=image / path.name)
        return dict(metrics.finish(action), result=result)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("zip", "build", "backup"))
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    print(json.dumps(measure(args.action, args.work.resolve(strict=True)), sort_keys=True))
