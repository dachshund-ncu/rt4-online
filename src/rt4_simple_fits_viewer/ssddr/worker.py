"""Run one bounded preparation or scientific workspace request."""

import argparse
from importlib.metadata import version
from pathlib import Path
import sys

from ncu_salsa_rt4 import AstronomyInitializationError, initialize_astronomy

from .review import prepare_review, process_view
from .workspace import ReviewError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("prepare", "view"))
    parser.add_argument("astronomy_dir", type=Path, nargs="?")
    args = parser.parse_args()
    try:
        if args.operation == "prepare":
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
        else:
            process_view(Path.cwd(), f"Online {version('rt4-simple-fits-viewer')}")
    except AstronomyInitializationError as exc:
        print(exc, file=sys.stderr)
        Path("error.txt").write_text("Local astronomy data is unavailable. Check the server's IERS and DE430 setup.", encoding="utf-8")
        return 3
    except (ReviewError, ValueError, ArithmeticError) as exc:
        print(f"SSDDR Online: {exc} ({exc.__cause__ or 'scientific operation'})", file=sys.stderr)
        Path("error.txt").write_text(str(exc), encoding="utf-8")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
