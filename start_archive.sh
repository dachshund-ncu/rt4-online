#!/usr/bin/env bash
# Linux operator entry point. Never provision or replace an environment at startup.
set -euo pipefail
umask 077
# Resolve configs/ and legacy archive.conf relative to this launcher.
cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")"
export VIRTUAL_ENV="$PWD/.venv"
export PATH="$VIRTUAL_ENV/bin:$PATH" PYTHONSAFEPATH=1
unset PYTHONHOME PYTHONPATH
if [[ -d configs ]]; then
    export RT4_ARCHIVE_TRANSITIONS_FILE="${RT4_ARCHIVE_TRANSITIONS_FILE-$PWD/configs/transitions.yaml}"
fi
for tool in python rt4fv rt4-archive-refresh; do
    if [[ ! -x "$VIRTUAL_ENV/bin/$tool" ]]; then
        echo "Missing .venv/bin/$tool. Run uv sync --locked --python 3.13 in $PWD." >&2
        exit 1
    fi
done
"$VIRTUAL_ENV/bin/python" -I -c '
import os, sys, tarfile
if not os.path.samefile(sys.prefix, os.environ["VIRTUAL_ENV"]):
    sys.exit("Invalid repository virtual environment. Run uv sync --locked --python 3.13.")
if sys.version_info[:2] != (3, 13) or not callable(getattr(tarfile.TarInfo, "replace", None)):
    sys.exit(f"Found Python {sys.version.split()[0]}. The pilot requires Python 3.13 with TarInfo.replace. "
             "Run uv python install 3.13 and uv sync --locked --python 3.13.")
'
if [[ ${1-} == maintenance ]]; then
    shift
    exec "$VIRTUAL_ENV/bin/python" -I -B -m rt4_online.maintenance "$@"
fi
exec "$VIRTUAL_ENV/bin/python" -I -B -m rt4_online.pilot "$@"
