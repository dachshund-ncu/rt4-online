# RT4 Archive A.2.1 implementation and verification

Local run on 20 December 2026 with Python 3.13.18, PyYAML 6.0.3, the locked SALSA revision `f4bac30279d120b29acb9d840cd32f215eccd5a5` and Firefox 162.0. All publications and failure tests used disposable archive copies. The original scientific archive and the sibling repositories supplied read-only fixtures. No deployment was performed.

## Implementation

- [Configuration and deployment](archive-configuration.md) covers the single-file launcher precedence, YAML fields, upgrade and recovery. The [loader](../src/rt4_simple_fits_viewer/transitions.py) validates a whole document and produces an immutable mapping and SHA-256. The default digest in this run was `5cdc22f76c26f1b35c671daebc8152eb495c4de560fad160859f0f3733fe1729`.
- [Discovery](../src/rt4_simple_fits_viewer/archive_live.py) retains independent validation evidence. Policy runs on cached and fresh metadata. The index stores the validated registry and digest in the same ZIP as the datasets. Legacy records migrate during refresh. Uncertain old rejections are retried. The publication lock protects the final input and generation checks.
- [Ingestion](archive-ingestion.md) applies the published policy to both picker and SSDDR candidates. Changed policy or index identity invalidates confirmation. Recovery uses the reviewed document. Multiple transitions share band directories and list scope while preserving separate IDs. Each staged list can target one new directory. Competing lists for one directory are rejected.
- There are no production archive acceptance constants for particular molecules, observing bands or their rest settings. The RT4 header contract, directory safety grammar, Galactic source naming, literal flag filename, legacy cache diagnostics and SALSA checks remain in code. Conventional `_band` names get short uppercase tabs. A numeric suffix may be separated from a molecule label for display only. Neither display convention determines scientific membership.

## Full archive comparison

The earlier inventory reported 59,336 observations, 56,622 eligible, 401 datasets and 331 source rows. The pre-change scanner at `5c6777c` found **59,650 observations, 57,148 eligible, 400 datasets and 331 source rows** in this run. Both implementations scanned the same disposable copy. The new totals were already present before migration.

| Transition | Eligible before | Eligible after | Datasets before and after |
| --- | ---: | ---: | ---: |
| CH3OH 6668 | 56,843 | 56,843 | 366 |
| CH3OH 12178 | 305 | 305 | 34 |
| H2O 22235 | 0 | 0 | 0 |

All 400 dataset JSON records were **byte-identical**, including stable IDs, ordering, original header metadata, rest settings, UTC MJDs, FITS digests and associated flag records. Band inventories, 139 flag-list digests and all 35 flag review items matched. There were no unexpected membership differences. The same 2,502 FITS files required review. Overlapping reasons included 1,843 filename disagreements, 187 cross-directory OBJECT occurrences and 481 observations with both the wrong frequency and wrong directory for their declared transition.

The [benchmark](../tests/benchmark_transitions.py) started a new process per row on a temporary filesystem. Elapsed time covers the refresh call. Publication covers ZIP construction, sync, replacement and parent sync. Peak memory is Linux process maximum RSS. The first registry read in each process was measured separately before refresh. These are individual local runs.

| Case | Registry ms | Refresh s | Publication s | Reused | Decoded | Peak MiB | Eligible | Datasets |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Previous scanner, empty index | — | 115.298 | 1.742 | 0 | 59,650 | 385.6 | 57,148 | 400 |
| Existing ZIP migration | 1.255 | 5.743 | 1.724 | 59,650 | 0 | 407.2 | 57,148 | 400 |
| Unchanged refresh | 1.349 | 3.358 | 0 | 59,650 | 0 | 306.2 | 57,148 | 400 |
| Remove CH3OH 12178 rule | 0.926 | 5.437 | 1.555 | 59,650 | 0 | 406.6 | 56,843 | 366 |
| Restore rule | 1.204 | 5.403 | 1.513 | 59,650 | 0 | 406.3 | 57,148 | 400 |
| New scanner, empty index | 1.192 | 116.561 | 1.584 | 0 | 59,650 | 387.6 | 57,148 | 400 |

Removing the rule withdrew exactly the 305 X-band observations and their 34 datasets. Restoring it and rebuilding from scratch both reproduced the baseline records. No existing K-band observation was available in that tree. The following separate acceptance runs exercised K-band ingestion.

## Genuine G111 acceptance

[Managed Firefox handoff](../tests/browser_archive_handoff.py) reduced `g111p25_20170318.tar.bz2` with explicit SSDDR settings. Both products had the original download name `g111p25_578309454.fits`, OBJECT `g111p25`, DATE-OBS `2017-03-18T22:28:13`, BBCs 3 and 4, two K columns, MOLECULE `H2O 22235` and FREQ, RESTFRQ, FREQ1 and FREQ2 all equal to 22,235,080,000 Hz. The tests used separate disposable trees for each profile.

| Explicit reduction profile | Channels | Download and archived SHA-256 |
| --- | ---: | --- |
| Frequency-switch | 2,048 | `0f0912c15baf1112f7238098f82424de000b529f71a420d85a07cd9278544b97` |
| ON–OFF | 4,096 | `0d75a8f7fcfdb3221c903ab7fe7e8284599bf5790fc2b2971ba967f016921bca` |

The frequency-switch run reproduced the requested 2,048-channel declarations. The existing ON–OFF regression produces 4,096 channels. These runs test preservation of explicitly requested reductions. They do not establish the acquisition mode or a checksum for an independently supplied reference product. No resampling or header editing was used.

For each run, direct handoff matched picker classifications and staged bytes. Explicit review used the existing archive spelling `111.255-0.769` for the new source. Publication created `k_band`. A second managed pilot started with only a genuine G111 M-band observation. The picker added the missing K band through normal confirmation. Both incremental refreshes retained the files. The catalogue displayed K, the declaration and the exact rest frequency. RT4SV++ Online matched the direct SALSA load at UTC MJD 57830.936261574076 and every native velocity and amplitude for I, V, LHC and RHC.

## Other checks

- **454 Python tests passed**. Coverage includes legacy restrictions, unknown and malformed configuration, changed range, destination and polarization policy, damaged YAML at cold start and during refresh, stale confirmations, concurrent publication, shared lists, partial import recovery and standalone use.
- **17 Node checks passed** across four files. The Tailwind 4.1.18 rebuild produced no stylesheet change.
- [Firefox registry test](../tests/browser_transitions.py) used a disposable Cep A fixture with the existing `CH3OH 12178` rule initially absent. Review explained the unknown transition. Invalid YAML left the index bytes intact and produced a log diagnostic. A scheduled retry registered the transition in `m_band` with zero fresh decodes. Search, one source row, one band, two independent choices and preserved selection passed. Removing the rule hid the choice while the open session retained all native data. No SALSA change was needed.
- The full-copy managed refresh test reused 59,650 observations and decoded one addition in 5.822 s. The next unchanged refresh took 3.529 s. Viewer and reducer state survived with no HTTP errors. Firefox ingestion, permanent flags, standalone viewer smoke and standalone/integrated SSDDR automation also passed. An initial automation run raced an iframe reload. The unchanged test passed on rerun.
- A clean pip installation and a clean uv installation of the wheel passed dependency checks, archive refresh and real `rt4fv` loopback startup from a different working directory containing invalid decoy YAML. The bundled registry matched the tracked bytes. Seeded viewer startup, integrated import and reducer actions passed. An offline source distribution also rebuilt a wheel containing the registry and excluded the operator files.

## Reproduction

Run in the checkout with the locked environment, a populated offline uv cache, local Firefox and the existing RAW fixtures. The browser tests need the [prepared astronomy cache](dachstud-pilot.md) and local loopback sockets. Set `SSDDR_TEST_ASTRONOMY` to the prepared SSDDR resource directory and `ASTROPY_CACHE_DIR` to the prepared Astropy cache. Tests used a loopback-only network namespace. The benchmark copies the archive and requires space for the copy and multiple indexes outside the original.

```sh
archive=/home/michu/Data/metvar_archive/fits_sources
scratch=$(mktemp -d)
git archive 5c6777c src/rt4_simple_fits_viewer | tar -x -C "$scratch"
export OPENBLAS_NUM_THREADS=1
uv run --offline --locked python tests/benchmark_transitions.py --archive "$archive" --baseline-src "$scratch/src"
uv run --offline --locked python -m pytest -q
node --test tests/*.test.cjs
uv run --offline --locked python tests/browser_transitions.py
uv run --offline --locked python tests/browser_archive_handoff.py --archive "$archive" --g111-mode frequency-switch
uv run --offline --locked python tests/browser_archive_handoff.py --archive "$archive"
uv run --offline --locked python tests/browser_import.py --archive "$archive"
uv run --offline --locked python tests/browser_refresh.py --archive "$archive"
uv run --offline --locked python tests/browser_flags.py
uv run --offline --locked python tests/browser_smoke.py --screenshots "$scratch/shots"
uv run --offline --locked python tests/browser_ssddr_automation.py
```

To reproduce installation checks without fetching scientific dependencies, use a pip executable with `--python` support and the same locked cache. The last two commands exercise refresh and direct launch from outside the checkout. Stop the foreground viewer before testing the other environment.

```sh
uv build --offline --wheel --out-dir "$scratch/wheels"
UV_PROJECT_ENVIRONMENT="$scratch/pip" uv sync --offline --locked --no-install-project --no-dev --python 3.13
UV_PROJECT_ENVIRONMENT="$scratch/uv" uv sync --offline --locked --no-install-project --no-dev --python 3.13
pip --python "$scratch/pip/bin/python" install --no-index --no-deps "$scratch"/wheels/*.whl
pip --python "$scratch/pip/bin/python" check
uv pip install --offline --python "$scratch/uv/bin/python" --no-deps "$scratch"/wheels/*.whl
uv pip check --offline --python "$scratch/uv/bin/python"
mkdir -p "$scratch/data/109.871+2.114/m_band"
cp sample_data/*.fits "$scratch/data/109.871+2.114/m_band/"
cd "$scratch"
bin="$scratch/pip/bin"
"$bin/rt4-archive-refresh" --root "$scratch/data" --index "$scratch/index.zip"
"$bin/rt4fv" --no-browser --archive-root "$scratch/data" --archive-index "$scratch/index.zip" --archive-enable-all
```

## Changed files

- Configuration and packaging cover `.gitignore`, `start_archive.sh`, `pyproject.toml`, `uv.lock`, the move of `archive.conf.example` to `configs/archive.conf.example` and the new `configs/transitions.yaml`.
- Under `src/rt4_simple_fits_viewer/` the changes cover `transitions.py`, `pilot.py`, `archive.py`, `archive_pilot.py`, `archive_live.py`, `archive_sources.py`, `archive_matching.py`, `archive_staging.py`, `archive_import.py`, `archive_write.py` and `api/routes.py`.
- The frontend changes are in `templates/archive.html`, `templates/_archive_import.html` and `static/scripts/{archive,archive_import,integrated}.js`.
- Tests cover `tests/test_transitions.py`, `tests/test_archive_live.py`, `tests/test_pilot.py`, `tests/benchmark_transitions.py`, `tests/browser_transitions.py` and `tests/browser_archive_handoff.py`.
- Documentation covers `README.md`, `AGENTS.md` and the guides and reports under `docs/` named `archive-configuration.md`, `archive-transitions-verification.md`, `archive-ingestion.md`, `archive-handoff-verification.md`, `dachstud-pilot.md` and `rt4-archive-pilot.md`.
