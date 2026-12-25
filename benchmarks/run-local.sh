#!/usr/bin/env bash
# From the Online root. All captures live under a new private work directory.
set -euo pipefail
salsa=$(realpath "${1:?SALSA checkout}")
g=$(realpath "${2:?G107 FITS directory}")
c=$(realpath "${3:?Cep A FITS directory}")
p=${PYTHON:-"$PWD/.venv/bin/python"}
mkdir -p build
work=$(mktemp -d "$PWD/build/rt4-017.XXXXXXXX")
echo "Local benchmark directory $work"
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
mkdir "$work/base" "$work/io"
git archive d41c5a5 src configs | tar xf - -C "$work/base"
git -C "$salsa" archive aa7881d ncu_salsa_rt4 | tar xf - -C "$work/base"
base="$work/base:$work/base/src"
new="$salsa:$PWD/src"
cp -r src/rt4_online "$work/io/"
# The intermediate copy uses SALSA's scalar UTC option, with the same admission checks.
sed -i 's/batch = FitsSpectrumBatch(noise_estimator=salsa_estimator)$/batch = FitsSpectrumBatch(noise_estimator=salsa_estimator, batch_utc=False)/' "$work/io/rt4_online/datasets.py"
grep -q 'batch = FitsSpectrumBatch(.*batch_utc=False)' "$work/io/rt4_online/datasets.py"
"$p" benchmarks/fixtures.py "$work"
"$p" - "$g" "$work" <<'PY'
from pathlib import Path
import sys
files = sorted(Path(sys.argv[1]).glob("*.fits"))
for name, count in (("small", 32), ("medium", 384)):
    folder = Path(sys.argv[2]) / name
    folder.mkdir()
    for path in files[:count]:
        (folder / path.name).symlink_to(path)
PY
export PYTHONPATH="$work/io:$new"
"$p" benchmarks/ingest.py "$g" online > "$work/io-g"
"$p" benchmarks/science.py "$g" > "$work/io-science-g"
if [[ ${FIREFOX:-0} == 1 ]]; then
    "$p" benchmarks/frame.py "$g" > "$work/io-frame-g"
fi
for key in small medium g cep mixed stress; do
    folder="$work/$key"
    case $key in
        g) folder="$g" ;;
        cep) folder="$c" ;;
    esac
    for label in base new; do
        if [[ $label == base ]]; then
            export PYTHONPATH=$base
            native=serial
        else
            export PYTHONPATH=$new
            native=adaptive
        fi
        "$p" benchmarks/ingest.py "$folder" online archive > "$work/$label-$key"
        "$p" benchmarks/ingest.py "$folder" native > "$work/$native-$key"
        if [[ $key == g || $key == cep || $key == mixed ]]; then
            "$p" benchmarks/science.py "$folder" > "$work/$label-science-$key"
            repeat=5
        else
            repeat=3
        fi
        if [[ $key == g ]]; then
            "$p" benchmarks/ingest.py "$g" online --map --repeat 3 > "$work/$label-map"
            "$p" benchmarks/ingest.py "$g" online --profile "$work/${label}prof" --repeat 1 > "$work/prof$label"
        fi
        if [[ ${FIREFOX:-0} == 1 ]]; then
            "$p" benchmarks/frame.py "$folder" --repeat "$repeat" > "$work/$label-frame-$key"
            if [[ $key == g ]]; then
                "$p" benchmarks/frame.py "$folder" --spools --repeat 1 > "$work/$label-spools"
            fi
        fi
    done
    if [[ -f $work/base-science-$key ]]; then
        cmp "$work/base-science-$key" "$work/new-science-$key"
    fi
done
cmp "$work/base-science-g" "$work/io-science-g"
for count in 32 384 3612; do
    "$p" benchmarks/ingest.py "$g" native p1 p2 p4 t2 t4 --limit "$count" --repeat 3 > "$work/parallel$count"
done
"$p" benchmarks/report.py "$work"
if [[ ${FIREFOX:-0} == 1 ]]; then
    "$p" benchmarks/report.py "$work" --browser
fi
