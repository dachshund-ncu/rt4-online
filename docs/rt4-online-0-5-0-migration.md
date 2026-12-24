# RT4 Online 0.5.0 migration

The release is **unreleased**. These instructions assume the maintainer has renamed the GitHub repository and made the reviewed revision available on the deployment branch. No checkout rename or archive rebuild is required.

**Archive A.3.4** adds an [incremental live index migration](archive-frequency-identification-a3-4.md#production-upgrade) after the original namespace change. The first refresh of a v1 ZIP publishes v2 even with the same registry. Complete outstanding writes and journal recovery with the originating version before switching code.

| Identity | Before | 0.5.0 |
| --- | --- | --- |
| Project | RT4 Simple FITS Viewer | RT4 Online |
| GitHub | `dachshund-ncu/rt4-simple-fits-viewer` | [dachshund-ncu/rt4-online](https://github.com/dachshund-ncu/rt4-online) |
| Distribution | `rt4-online` 0.4.1 (S.T3) | `rt4-online` 0.5.0 |
| Python | `src/rt4_simple_fits_viewer/` | `src/rt4_online/` |

Change external imports to `from rt4_online import create_app` and update any module-qualified worker, WSGI, logging or test targets. There is one implementation and no import alias. The supported launchers all use the new namespace. Use `importlib.metadata.version("rt4-online")` for the installed version.

## Commands

| Command | Behavior |
| --- | --- |
| `rt4-online`, `python -m rt4_online` | Run the managed Linux pilot in the current operator directory. Both use `rt4_online.pilot`. |
| `./start_archive.sh` | Run the same pilot with the checkout's Python 3.13 environment and registry. The script resolves its own directory, including via a symlink. |
| `rt4fv`, `python run.py` | Foreground RT4SV++ Online. The latter runs from the checkout with the environment activated. Existing file arguments, `--no-browser` and [explicit integrated options](rt4-archive-pilot.md#integrated-rt4-prototype) still work. |
| `ssddr-online` | Foreground standalone SSDDR Online on loopback. |
| `rt4-archive-refresh` | Refresh the explicitly selected live root and index. Use the managed `refresh` action for the running pilot. |
| `rt4-archive-init`, `rt4-archive-inspect` | Inventory a snapshot and inspect its manifest entries, respectively. Neither is an upgrade step. |

The pilot defaults to `start` in the background without opening a browser. It also accepts `restart`, `status`, `stop`, `logs`, `refresh`, `check-astronomy` and `setup-astronomy`. It retains the default hourly refresh, direct client and Host checks, private logs, process ownership checks and signal handling. Network access, permanent flag writes and ingestion each require explicit configuration. Use the [trusted-network pilot guide](dachstud-pilot.md) for restrictions. The application supplies neither public authentication nor TLS.

## What survives

- Keep the serving account, archive root, state path, approvals, manifests and all `RT4_ARCHIVE_*` environment settings. The first existing operator file wins in order — `configs/archive.conf`, `archive.conf`, then `~/.config/rt4-pilot/archive.conf`. Environment overrides still apply. Avoid creating a higher-priority example over a working fallback.
- The [registry](archive-configuration.md) is `configs/transitions.yaml` in a checkout and `rt4_online/configs/transitions.yaml` in a wheel. Preserve operator changes. Use the same absolute `RT4_ARCHIVE_TRANSITIONS_FILE` environment override for every process if deploying a separate registry.
- Keep `RT4_ARCHIVE_STATE` (default `~/.local/state/rt4-pilot`), its live `index.zip`, `rt4fv.log` and `refresh.log`. Startup checks for real changes. An unchanged valid generation keeps its datasets, source associations, transition digest and flags. No new approval, index initialization or FITS rewrite is needed.
- Keep XDG and Astropy settings, the existing IERS and DE430 resources and the SSDDR calibration cache (normally `~/.cache/ssddr-online/calibration`). Keep the same browser origin to retain local theme and REST preferences. Cookie names, storage keys and HTTP routes are unchanged.
- **Save results before stopping.** Viewer revisions, uncommitted local flags, pending imports, reductions, queued work and session-bound downloads expire with their process. Reopen datasets and prepare RAW inputs again. Never copy or unpickle old private requests, candidates or numerical caches into the new installation. Permanent flags and confirmed imports remain on disk.

## Dachstud upgrade

Run these steps as the serving account in the existing checkout. Keeping the directory named `rt4-simple-fits-viewer` is supported. Preserve the environment used to launch the current pilot. Record the current revision, active config, registry digest, state path and listener. Back up operator files, approved manifests and custom registry rules privately. Inspect local changes before updating. Reconcile any overlapping edits explicitly.

```sh
git status --short --branch
git remote -v
previous=$(git rev-parse HEAD)
printf '%s\n' "$previous"
./start_archive.sh status
```

Record the printed revision for rollback. After the GitHub rename, use the appropriate transport for this checkout. For HTTPS run

```sh
git remote set-url origin https://github.com/dachshund-ncu/rt4-online.git
```

For SSH use the following command instead.

```sh
git remote set-url origin git@github.com:dachshund-ncu/rt4-online.git
```

Fetch and check the tracked branch. Confirm the reviewed 0.5.0 revision is available before stopping. The following assumes the deployment branch already tracks the correct upstream. Stop on any error. If the pilot is already stopped, omit its status and stop commands.

```sh
git fetch origin
git log --oneline 'HEAD..@{upstream}'
./start_archive.sh stop
```

With the pilot stopped, preserve a private backup of the current index and flag sidecars. Keep the existing paths. To change the checkout name, perform the optional step below now. Otherwise continue in place.

```sh
git merge --ff-only '@{upstream}'
uv lock --check
uv sync --locked --python 3.13
uv pip check
.venv/bin/python -I - <<'PY'
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
import rt4_online

assert version("rt4-online") == "0.5.0"
assert version("ncu-salsa-rt4") == "0.3.1"
assert find_spec("rt4_simple_fits_viewer") is None
assert Path(rt4_online.__file__).resolve() == Path("src/rt4_online/__init__.py").resolve()
print(rt4_online.__file__)
PY
./start_archive.sh start
./start_archive.sh status
./start_archive.sh check-astronomy
./start_archive.sh refresh
```

Check the selected configuration, root, listener, index path, astronomy status and periodic schedule against the recorded values. Check the [RT4-009 registry digest](archive-transitions-rt4-009.md) or the expected operator override. Open an existing dataset and check its saved flags. An unchanged scan should reuse all records. If a stale editable path or old installation appears, stop and recreate the environment before serving. Use `./start_archive.sh logs` for diagnostics.

### Optional local directory rename

Only do this with a stopped pilot and an unused destination. Check for absolute paths in service wrappers, operator settings, symlinks, editor settings and shell aliases. Leave external archive, state and cache locations intact. If any live data is inside the checkout, keep the current directory until those paths have been reviewed.

Leave the active virtual environment first with `deactivate` if applicable. Starting in the old checkout, move the environment aside outside Git. Verify both backup and destination names are free before proceeding.

```sh
cd ..
mv -T --no-clobber rt4-simple-fits-viewer/.venv rt4-venv-before-rename
mv -T --no-clobber rt4-simple-fits-viewer rt4-online
cd rt4-online
```

Resume at the fast-forward step. The locked sync builds a fresh environment. Console script shebangs and editable installation records can contain absolute paths, so the moved environment cannot be reused at the new location.

### Rollback

The commands below assume the target version can read the current index. If the upgrade published a v2 ZIP and the old release expects v1, follow [A.3.4 recovery and rollback](archive-frequency-identification-a3-4.md#recovery-and-rollback) before starting the old pilot.

Save active results. Stop the new pilot if running. In a clean checkout set `previous` to the recorded full revision if the shell has changed. Check for operator changes before switching. Keep the same configuration, archive and state.

```sh
./start_archive.sh stop
git switch --detach "$previous"
uv sync --locked --python 3.13
uv pip check
./start_archive.sh start
./start_archive.sh status
```

A detached checkout runs the recorded revision without rewriting the deployment branch. Return to that branch before a later upgrade. A code rollback cannot undo scientific writes. Preserve newer confirmed imports and flags. Never replace a newer valid index with a stale backup just to change the application version.

## Local verification

The baseline was clean S.T3 revision `a0369ae`. The lock changed only the application version. NCU-SALSA stayed at v0.3.0, Git `c199912732b4abd4a26e991a12bcd5eeaa5b806c`. See the [S.T3 evidence and fixture instructions](salsa-0-3-0-integration.md).

- **Automated checks.** All 472 baseline Python cases passed, including a separate isolated run of the occupied default-port case. All 475 migrated tests passed, including two new managed command checks and a fresh-interpreter installation check. The full run used an isolated loopback network to leave the existing port 8090 listener alone. All four Node test files passed. Two Tailwind 4.1.18 builds reproduced the original CSS exactly.
- **Upgrade.** An installed 0.4.1 wheel built a three-observation live index with a flag sidecar. The same environment was upgraded with pip. The first 0.5.0 startup reused three records, scanned zero and left the ZIP byte-identical. Adding one FITS reused three and scanned one. Real HTTP opens before and after the change retained the dataset ID and transition digest. The operator file, sidecar and original FITS bytes stayed unchanged. Shell, console and module launches exercised start, status, refresh, restart and stop. Disposable launcher directories used both repository names and an unrelated name, with calls from inside and outside them.
- **Science.** Independently prepared G32 frequency-switch and G111 ON–OFF RAW observations ran through installed manual and automatic workers under all three REST policies. All 12 paired outputs per installer had identical raw table bytes. The entire files matched after replacing only the primary `VERSION` value `Online 0.4.1` with `Online 0.5.0`. [The direct SALSA comparison](../tests/compare_rest.py) also exercised calibration, sample arrays, axes, selection, RMS, exports and archive admission. The 12.2 GHz RAW case was synthetic.
- **Packaging.** `uv build --offline --python 3.13` built the wheel from the source distribution. All 126 package files matched the checkout, including templates, scripts, stylesheets, icons and model assets. The force-included archive registry matched the source YAML. Private operator configuration was absent. Separate Python 3.13 environments used locked dependencies provisioned offline, then installed the wheel with pip and uv using `--no-deps`. Both dependency checks passed. Outside the checkout, fresh interpreters checked both versions, SALSA revision, absence of the old namespace, all six console commands, module help, both registries, factory ONNX sessions, standalone servers, integrated startup, static assets and genuine FITS exports. The existing editable environment also upgraded in place.
- **Firefox.** All 13 suites passed — REST, automation, controls, baseline fitting, bulk reduction, archive transitions, permanent flags, native grids, viewer smoke, import, refresh, archive handoff and browsing. They covered navigation, NCU branding, theme and preference persistence, plot controls, shortcuts, drop, downloads, Reduce all and direct transfers. The installed pip wheel also passed the REST suite outside the checkout. External calibration downloads were blocked during offline checks. Local snapshots supplied calibration tests.
- **Data limits.** A disposable full-tree refresh inventoried 59,654 FITS and 401 datasets. One addition reused 59,654 records. The next scan reused 59,655 and published nothing. Historical pinned approvals cannot be reproduced from the current tree. A G107 file is missing, another differs and the Cep A sidecar digest changed. Browsing used the separate S.T3 test inventory of 4,925 files with an extra current observation, an explicit equal-time duplicate and two test-only approvals. Recover the exact original bytes to verify the historical snapshot. No live archive or remote deployment was changed.

## Remaining old names

The architecture audit describes its original revision. Archive handoff and transition reports retain historical file lists. Rendering, loading and transition benchmarks retain paths into specific earlier revisions. The [transition comparison](../tests/benchmark_transitions.py) imports the old module only from its explicitly supplied historical source tree. The installation regression checks that the old import is absent. Frozen Phase 1E, 1F and 1G JSON evidence retains recorded paths. The S.T3 report retains its original 0.4.1 version. This guide names the old identity for migration and rollback. Existing products and external provenance remain untouched. No GitHub Actions workflow was present in the checkout.
