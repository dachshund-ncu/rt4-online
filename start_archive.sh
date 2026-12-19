uv sync --locked

root=/home/mdurjasz/git/maser-archive-dashboard/metvar_archive/fits_sources
state="$HOME/.local/state/rt4-pilot"
index="$state/index.zip"

umask 077
mkdir -p "$state"

uv run --locked rt4-archive-refresh \
  --root "$root" --index "$index"

uv run --locked rt4fv --integrated --no-browser --port 8090 \
  --archive-root "$root" \
  --archive-index "$index" \
  --archive-enable-all \
  2>&1 | tee -a "$state/rt4fv.log"