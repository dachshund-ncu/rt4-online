# Managed archive refresh verification

Local run on 20 December 2026. The baseline was the manual incremental publisher at `152696b87e75`. All tests ran on one workstation. No remote server or deployed process participated.

## Environment and inputs

* Fedora Linux 44, kernel 7.3.9-200.fc44.x86_64, Intel Core i5-11400F with 6 cores and 12 logical CPUs, 31.2 GiB usable RAM and local NVMe storage.
* Python 3.13.18, viewer 0.2.0, Flask 3.1.3, Waitress 3.0.2, SALSA 0.2.2 at `f4bac30279d1`, fitsio 1.4.2, Astropy 8.0.1, NumPy 2.5.1, psutil 7.2.2, Firefox 162.0 and Node 22.23.4. The measurement processes used `OPENBLAS_NUM_THREADS=1`.
* The original `/home/michu/Data/metvar_archive/fits_sources` was read-only throughout. The tree contained 59,821 regular files, including 59,336 FITS observations and 140 flag lists. The index published 401 datasets under 331 source directories, covering 56,622 eligible observations. It recorded 2,714 review files, 35 flag review items and zero withheld datasets.
* A used a separate private index against the original tree. B, C and D used a complete disposable copy and independent indexes. All injected failures, flag changes and interrupted writes used disposable inputs. A final byte comparison and SHA-256 check matched all 59,336 original FITS files and all 140 flag lists against the private index and the restored disposable copies. A warm legacy index needs one publication to store the comparison metadata. That migration was completed before measuring steady-state refresh.

## Incremental measurements

Each row is one measured run. Wall time covers the refresh call, including validation, staging and any publication. CPU is process user plus system seconds including interpreter and import work. Peak RSS is the process high-water mark. A–C ran without an HTTP server. The manual baseline used the original refresh function in a separate interpreter. Publication covers ZIP staging through replacement and sync. The new implementation records the final input verification separately from publication in total wall time. The baseline measurement timed entry into the ZIP writer through return from refresh, including cleanup.

| Case | Publisher | Wall s | CPU s | Peak MiB | Reused FITS | Fresh FITS | Publication s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A · unchanged | Previous manual | 4.510 | 4.896 | 372.0 | 59,336 | 0 | 1.480 |
| A · unchanged | Current | 3.025 | 3.396 | 283.6 | 59,336 | 0 | 0 |
| B · add three observations | Previous manual | 4.643 | 5.043 | 373.8 | 59,336 | 3 | 1.496 |
| B · add three observations | Current | 5.041 | 5.388 | 374.2 | 59,336 | 3 | 1.407 |
| C · change only the band flag list after B | Previous manual | 4.460 | 4.842 | 371.8 | 59,339 | 0 | 1.474 |
| C · change only the band flag list after B | Current | 5.015 | 5.360 | 372.2 | 59,339 | 0 | 1.419 |
| D · add one during interactive use | Previous manual | 4.446 | 4.825 | 374.2 | 59,336 | 1 | 1.552 |
| D · add one during interactive use | Automatic | 5.096 | 5.485 | 374.6 | 59,336 | 1 | 1.411 |
| D · following automatic cycle | Automatic | 2.983 | 3.364 | 284.3 | 59,337 | 0 | 0 |

Skipping unchanged ZIPs saved 1.49 seconds and about 88 MiB in A. Changed scans took an extra 0.40–0.65 seconds in these runs. They check the input fingerprints again after staging and discard the candidate on a conflict. B added three independent copies of one M-band observation. C changed one list and reused every FITS validation. D retained the generation on the following unchanged cycle. No attempt in this table failed.

## Interactive acceptance

The [Firefox test](../tests/browser_refresh.py) used a copied `start_archive.sh`, the locked environment, a private state directory, an eight-second interval and a free loopback port. Local astronomy data initialized successfully with a warning about the age of the IERS A predictions. External calibration requests were blocked. SSDDR used the uncalibrated manual workflow on `g30p398_20160517.tar.bz2`.

The test opened `g24p461` in M band with 109 observations and excluded one locally. It selected V, zoomed in velocity, collected a spectrum and light curve, and computed diagnostics. SSDDR retained its uploaded archive with pair 1 accepted and pair 2 pending. During the worker run Firefox exercised the viewer, computed a periodogram and fold, and opened and closed the reducer stack summary. The periodicity dialog stayed open across publication and the subsequent unchanged scan. The test compared the periodogram, spectral window, folded arrays, diagnostic RMS, observation IDs, revision, selection, polarization, viewport, trace counts, pending flags and reducer state. Returning to Archive retained the search, dataset ID and M band. The catalogue showed 110 observations. The active revision still held 108 until an explicit reopen loaded 110.

For each latency sample Firefox dispatched a channel change, fetched and parsed the revision manifest, then waited for two animation frames. The HTTP column measures fetch through JSON parsing within that operation. Each cell reports median / p95 milliseconds over 24 alternating channel moves. Frame timing limits the precision of the composite measurement.

| Run | Before, composite | During, composite | Before, manifest | During, manifest |
| --- | ---: | ---: | ---: | ---: |
| Previous manual publisher | 33 / 34.85 | 33 / 34 | 7.5 / 9 | 7 / 9 |
| Automatic publisher | 33 / 34.85 | 33 / 34 | 7 / 8 | 8 / 9 |

The automatic run recorded **zero HTTP errors and zero interrupted sessions**. Server peak RSS was 247.6 MiB. Server CPU was 1.51 seconds over 25.72 seconds including timer waits, two cycles, catalogue navigation and reopen. The comparison used the same server with the timer disabled and the previous manual indexer in a separate process. Its server peaked at 235.2 MiB and used 1.16 CPU seconds over 6.05 seconds through the first updated catalogue and viewer return. That shorter comparison also had zero HTTP errors and zero interrupted sessions. The server CPU windows differ and should not be compared as equal workloads. Worker and server peaks need not coincide. The browser and separate reduction workers are outside these memory figures.

## Reproduction

Use an existing locked checkout. Keep private state and temporary trees outside the original archive. The commands below create new indexes. The first call per tree is a cold preparation run. Use the same input snapshot for each implementation.

```sh
export OPENBLAS_NUM_THREADS=1
root=/home/michu/Data/metvar_archive/fits_sources
scratch=$(mktemp -d)
cp -a --reflink=auto "$root" "$scratch/copy"
uv run --offline --locked rt4-archive-refresh --root "$root" --index "$scratch/original.zip"
uv run --offline --locked rt4-archive-refresh --root "$root" --index "$scratch/original.zip"
uv run --offline --locked rt4-archive-refresh --root "$scratch/copy" --index "$scratch/copy.zip"
band="$scratch/copy/107.29+5.64/m_band"
for i in 1 2 3
do
    cp "$band/g107p29_56860581_AVR.fits" "$band/new-$i.fits"
done
uv run --offline --locked rt4-archive-refresh --root "$scratch/copy" --index "$scratch/copy.zip"
printf '\nnew-1.fits\n' >> "$band/flagged_obs.dat"
uv run --offline --locked rt4-archive-refresh --root "$scratch/copy" --index "$scratch/copy.zip"
```

For the baseline, the unchanged package source was copied before editing. An equivalent way to select it in a fresh scratch directory is `git archive 152696b87e75 src | tar -x -C "$scratch"`. Use `PYTHONPATH="$scratch/src"` with the locked Python interpreter for the baseline only. To time a warm call, save the following as `$scratch/measure.py` and run `.venv/bin/python "$scratch/measure.py" "$root" "$scratch/original.zip"`. For B and C substitute the copy and its index. Reset the disposable copy and warm index between versions.

```python
import resource
import sys
from pathlib import Path
from time import perf_counter
from rt4_simple_fits_viewer import archive_live

writer = archive_live.publish
started = None

def measure_writer(*args, **kwargs):
    global started
    started = perf_counter()
    return writer(*args, **kwargs)

archive_live.publish = measure_writer
root, index = map(Path, sys.argv[1:])
begin = perf_counter()
stats = archive_live.refresh(root, index)
end = perf_counter()
usage = resource.getrusage(resource.RUSAGE_SELF)
print(stats, end - begin, usage.ru_utime + usage.ru_stime, usage.ru_maxrss / 1024)
print(stats.get("publication_seconds", end - started if started else 0))
```

For D, the test needs a populated offline Astropy cache, the sibling SALSA regression fixture and enough temporary space for a full copy. Set `ASTROPY_CACHE_DIR` to an absolute directory containing the prepared Astropy download cache. The test creates a fresh working tree on each invocation. The measured runs reused a private warmed copy with the same initial membership. The previous manual comparison ran the timing wrapper against that copy's live ZIP after the same Firefox preparation, with the timer disabled.

```sh
uv run --offline --locked python tests/browser_refresh.py --archive "$root"
uv run --offline --locked python -m pytest -q
node --test tests/*.test.cjs
uv run --offline --locked python tests/browser_flags.py
uv run --offline --locked python tests/browser_smoke.py
uv run --offline --locked python tests/browser_periodicity.py
uv run --offline --locked python tests/browser_ssddr_automation.py
```

## Verification and limits

* **347 Python tests passed** in an isolated loopback network namespace because the host default port was occupied. The full command inside the namespace was `uv run --offline --locked python -m pytest -q -rs --tb=short`. Tests include a fake clock, a real shortened interval, manual timer reset, startup and restart, failure and retry after mount loss, shutdown during validation, lock release, no-op identity, transfers and a competing flag publication.
* **17 Node tests passed** across four files. The existing Firefox suites passed for flagging, standalone viewing, periodicity and SSDDR automation, including intentional failure and cancellation cases. The archive suite passed live, pinned, integrated navigation, handoff and independent session checks. The historical G107 pin requires its original single-line flag list. That list was restored only in a disposable copy for this regression. The current two-line list was used for the performance runs.
* Offline pip and uv wheel installations passed dependency checks, packaged module comparisons, seeded viewer startup and incremental refresh checks.
* Measurements are single local observations with warm caches. The managed browser workload covered an unfinished manual reduction. The separate automation suite covered queued, cancelled and completed jobs. External writers have no shared lock with the pilot. Use atomic rename for complete transfers. A structurally valid but unfinished file can be indistinguishable from a completed observation. Late changes are also subject to integrity checks on open. See [index publication and recovery](rt4-archive-pilot.md#publication-and-recovery).
