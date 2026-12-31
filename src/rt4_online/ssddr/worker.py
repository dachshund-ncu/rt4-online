"""Prepare RAW once and process private scientific workspace requests."""

import argparse
from contextlib import redirect_stdout
from importlib.metadata import version
import json
from pathlib import Path
import sys
import tempfile

from ncu_salsa_rt4 import AstronomyInitializationError, initialize_astronomy
from ncu_salsa_rt4.reduction import BaselineSupportError

from .review import prepare_review, process_view
from .worker_process import BASELINE_REJECTED
from .workspace import ReviewError


def view(directory, producer_release):
    if (request := directory / "prepare.json").is_file():
        source = json.loads(request.read_bytes())
        return prepare(directory, Path(source) if source else None)
    try:
        if (directory / "auto.pickle").is_file():
            from .automation import run_candidate
            run_candidate(directory, producer_release)
        else:
            process_view(directory, producer_release)
    except (ReviewError, ValueError, ArithmeticError) as exc:
        return report_error(directory, exc)
    return 0


def report_error(directory, exc):
    print(f"SSDDR Online: {exc} ({exc.__cause__ or 'scientific operation'})", file=sys.stderr)
    (directory / "error.txt").write_text(getattr(exc, "diagnostic", str(exc)), encoding="utf-8")
    return BASELINE_REJECTED if isinstance(exc, BaselineSupportError) else 2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("prepare", "view", "serve"))
    parser.add_argument("astronomy_dir", type=Path, nargs="?")
    args = parser.parse_args()
    if args.operation != "prepare":
        release = f"Online {version('rt4-online')}"
        if args.operation == "view":
            return view(Path.cwd(), release)
        for line in sys.stdin:
            with redirect_stdout(sys.stderr):
                result = view(Path(json.loads(line)), release)
            print(result, flush=True)
        return 0
    return prepare(Path.cwd(), args.astronomy_dir)


def prepare(directory, astronomy_dir):
    # This subprocess runs one request at a time. Keep SALSA temporary
    # extraction inside the private job, including on killed-worker cleanup.
    previous = tempfile.tempdir
    tempfile.tempdir = str(directory)
    try:
        resources = {} if astronomy_dir is None else {
            name: astronomy_dir / filename for name, filename in (
                ("iers_a", "finals2000A.all"), ("iers_b", "eopc04.1962-now"),
                ("ut1_iers_b", "bundled-eopc04.1962-now"), ("leap_seconds", "Leap_Second.dat"),
                ("de430", "de430.bsp"),
            )
        }
        if resources:
            initialize_astronomy(**resources)
        else:
            from ..astronomy import Unavailable, get_cache_dir_path, publication
            try:
                with publication(get_cache_dir_path(ensure_exists=False)):
                    initialize_astronomy()
            except (OSError, Unavailable) as exc:
                raise AstronomyInitializationError("Astropy cache", "Publication incomplete") from exc
        tuning = json.loads((directory / "tuning.json").read_bytes())
        prepare_review(directory / "observation.tar.bz2", directory / "review",
                       on_off=None if tuning["mode"] == "auto" else tuning["mode"] == "on-off",
                       rest_policy=tuning["rest_policy"])
    except AstronomyInitializationError as exc:
        print(exc, file=sys.stderr)
        (directory / "error.txt").write_text("Local astronomy data is unavailable. Check the server's IERS and DE430 setup.", encoding="utf-8")
        return 3
    except (ReviewError, ValueError, ArithmeticError) as exc:
        return report_error(directory, exc)
    finally:
        tempfile.tempdir = previous
    return 0


if __name__ == "__main__":
    sys.exit(main())
