#!/usr/bin/env bash
# Linux, Bash. Place beside pyproject.toml and run uv sync first.
# bash start_archive.sh [start|refresh|status|logs|stop]
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root=${RT4_ARCHIVE_ROOT:-/home/mdurjasz/git/maser-archive-dashboard/metvar_archive/fits_sources}
state="$HOME/.local/state/rt4-pilot"
index="$state/index.zip"
log="$state/rt4fv.log"
refresh_log="$state/refresh.log"
pidfile="$state/rt4fv.pid"
url=http://127.0.0.1:8090/
action=${1:-start}
die() { echo "ERROR: $*" >&2; exit 1; }

case "$action" in
    start|refresh|stop|status|logs) ;;
    *) die 'Usage: bash start_archive.sh [start|refresh|stop|status|logs]' ;;
esac
[[ ! -L "$state" ]] || die "State directory must not be a symlink."
mkdir -p -m 700 -- "$state"
[[ -O "$state" ]] || die "State directory belongs to another user."
chmod 700 -- "$state"
touch "$log" "$refresh_log"
chmod 600 "$log" "$refresh_log"
if [[ $action == logs ]]; then exec tail -n 25 -F "$log" "$refresh_log"; fi

# Only signal the process started here, not an arbitrary listener on 8090.
running() {
    [[ -s "$pidfile" ]] && read -r pid birth <"$pidfile" &&
    [[ $pid =~ ^[1-9][0-9]*$ && $birth =~ ^[0-9]+$ ]] &&
    [[ -O /proc/$pid && $(awk '{print $22}' "/proc/$pid/stat") == "$birth" ]] &&
    grep -Fzxq -- "$index" "/proc/$pid/cmdline"
}
ready() {
    "$PWD/.venv/bin/python" - "$url" <<'PYHTTP'
import sys
from urllib.request import build_opener, ProxyHandler
try:
    with build_opener(ProxyHandler({})).open(sys.argv[1], timeout=4) as resp:
        page = resp.read()
        valid = resp.status == 200 and b'href="#archive"' in page and b'data-id="rt4-v1-' in page
except OSError:
    valid = False
sys.exit(0 if valid else 1)
PYHTTP
}
if [[ $action == status ]]; then
    running || die "No managed pilot process. See $log"
    ready || die "PID $pid is running; archive not ready or catalogue empty."
    echo "Archive ready: $url (PID $pid)"
    exit 0
fi
exec 9>"$state/operation.lock"
flock -n 9 || die "Another start, refresh or stop is in progress."
if [[ $action == stop ]]; then
    running || die "No managed pilot process; nothing stopped."
    kill -TERM "$pid"
    for ((i=0; i<100; i++)); do
        if ! running 2>/dev/null; then rm -f "$pidfile"; echo "Pilot stopped."; exit 0; fi
        sleep 0.1
    done
    die "Still running; inspect PID $pid. No forced kill."
fi

export VIRTUAL_ENV="$PWD/.venv"
export PATH="$VIRTUAL_ENV/bin:$PATH" PYTHONUNBUFFERED=1
for tool in rt4fv rt4-archive-refresh; do
    [[ -x "$VIRTUAL_ENV/bin/$tool" ]] || die "Missing $tool. Check script location and run uv sync."
done
if [[ $action == start ]]; then
    if running; then die "Pilot already running (PID $pid). Use status or refresh."; fi
    for tool in nohup sed; do command -v "$tool" >/dev/null || die "Missing $tool"; done
    "$VIRTUAL_ENV/bin/python" - <<'PYPORT'
import socket
with socket.socket() as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", 8090))
    except OSError as exc:
        raise SystemExit(f"Cannot bind 127.0.0.1:8090: {exc}")
PYPORT
fi
[[ -d "$root" && -r "$root" && -x "$root" ]] || die "Cannot read FITS root: $root"
revision=$(git rev-parse --short HEAD 2>/dev/null || echo unknown)
echo "Refreshing archive index (first run may take several minutes)..."
echo "$(date -u +%FT%TZ) refresh revision=$revision" >>"$refresh_log"
"$VIRTUAL_ENV/bin/rt4-archive-refresh" --root "$root" --index "$index" 2>&1 |
    tee -a "$refresh_log" || die "Refresh failed. See $refresh_log"
[[ -s "$index" ]] || die "Refresh did not produce an index."
if [[ $action == refresh ]]; then exit 0; fi

echo "$(date -u +%FT%TZ) launch revision=$revision" >>"$log"
# Both the server and its log filter survive SSH logout. Neither holds the lock.
nohup "$VIRTUAL_ENV/bin/rt4fv" --integrated --no-browser --host 127.0.0.1 \
    --port 8090 --archive-root "$root" --archive-index "$index" --archive-enable-all \
    9>&- </dev/null > >(nohup sed -u -E \
    '/cookie|csrf|authorization|password|token/Id; s@https://[^[:space:]]+@[URL omitted]@g' \
    9>&- >>"$log" 2>&1) 2>&1 &
pid=$!
birth=$(awk '{print $22}' "/proc/$pid/stat") || die "Launch failed; see $log"
printf '%s %s\n' "$pid" "$birth" >"$pidfile"
echo "Checking $url (PID $pid)..."
for ((i=0; i<60; i++)); do
    kill -0 "$pid" 2>/dev/null || die "Server exited; see $log"
    if ready && running; then
        echo "Archive ready: $url (PID $pid). Logs: $state"
        exit 0
    fi
    sleep 1
done
die "Archive not verified. PID $pid may still be running. Use status, logs or stop."
