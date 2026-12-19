"""Prepare RAW once and process private scientific workspace requests."""

import argparse
from contextlib import redirect_stdout
from importlib.metadata import version
import json
from pathlib import Path
import sys

from ncu_salsa_rt4 import AstronomyInitializationError, initialize_astronomy
from ncu_salsa_rt4.reduction import BaselineSupportError

from .review import prepare_review, process_view
from .worker_process import BASELINE_REJECTED
from .workspace import ReviewError


def view(directory, producer_release):
    try:
        process_view(directory, producer_release)
    except (ReviewError, ValueError, ArithmeticError) as exc:
        return report_error(directory, exc)
    return 0


def report_error(directory, exc):
    print(f"SSDDR Online: {exc} ({exc.__cause__ or 'scientific operation'})", file=sys.stderr)
    (directory / "error.txt").write_text(str(exc), encoding="utf-8")
    return BASELINE_REJECTED if isinstance(exc, BaselineSupportError) else 2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("prepare", "view", "serve"))
    parser.add_argument("astronomy_dir", type=Path, nargs="?")
    args = parser.parse_args()
    if args.operation != "prepare":
        release = f"Online {version('rt4-simple-fits-viewer')}"
        if args.operation == "view":
            return view(Path.cwd(), release)
        for line in sys.stdin:
            with redirect_stdout(sys.stderr):
                result = view(Path(json.loads(line)), release)
            print(result, flush=True)
        return 0
    try:
        resources = {} if args.astronomy_dir is None else {
            name: args.astronomy_dir / filename for name, filename in (
                ("iers_a", "finals2000A.all"), ("iers_b", "eopc04.1962-now"),
                ("ut1_iers_b", "bundled-eopc04.1962-now"), ("leap_seconds", "Leap_Second.dat"),
                ("de430", "de430.bsp"),
            )
        }
        initialize_astronomy(**resources)
        prepare_review(Path("observation.tar.bz2"), Path("review"),
                       on_off=Path("mode.txt").read_text(encoding="ascii") == "on-off")
    except AstronomyInitializationError as exc:
        print(exc, file=sys.stderr)
        Path("error.txt").write_text("Local astronomy data is unavailable. Check the server's IERS and DE430 setup.", encoding="utf-8")
        return 3
    except (ReviewError, ValueError, ArithmeticError) as exc:
        return report_error(Path.cwd(), exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
