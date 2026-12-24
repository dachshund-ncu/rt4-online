# RT4-012 and RT4-013 · Collected trace management

## Scope and baseline

The local trees were clean and matched the requested revisions exactly. Online was
`f2595b4359d226ce36ec835214222a544f0cdef0` and Desktop was
`82584896c4d2089ed7a3806d476526e767c9928f`. This audit uses the supplied acceptance criteria for
[RT4-012](https://github.com/dachshund-ncu/rt4-docs/issues/12) and
[RT4-013](https://github.com/dachshund-ncu/rt4-docs/issues/13).
Desktop stayed read-only. No production service or remote issue was used.

Online already removed individual traces, kept hidden traces eligible for export,
preserved the camera on removal with survivors and scanned full arrays on explicit reset.
The defects were the single shared active/removal choice, forced successor selection,
horizontal coverage from masked samples and a possible lost snapshot ID when a creation
request was aborted. The last finding came from tracing cancellation in source.
The original Firefox tests positively required the successor. The updated assertions
require an empty active selection and a separate explicit choice before analysis.

## Behavior matrix

L means Light Curve and S means Single Spectrum. Unqualified entries cover both.
Desktop entries are source findings unless identified below as Qt checks.
The final column names Online regressions and any important scope limits.
T is `browser_traces.py` via `browser_native_grids.py`, N is the mixed-grid section of
that runner, P is `browser_periodicity.py`, J is `line_plot.test.cjs`, F is
`browser_flags.py` and B is `browser_smoke.py`.

| Scenario | Desktop baseline | Online baseline | Required outcome and disposition | Evidence and limits |
|---|---|---|---|---|
| First add | L selects newest, S fits first graph | Fits on display, no active UID | Keep explicit Online activation | T, B |
| More adds | L selects newest and expands, S reuses an existing epoch/polarization pair | Each add has its own UID | Keep distinct Online entries, including identical labels | T, N, Qt S |
| Select one | Current row emphasizes graph | Radio also targeted deletion | Separate radio from marks | T, N |
| Select several | L single, S extended rows | Single radio | Add independent checkboxes | T contiguous pairs |
| Disjoint selection | L unavailable, S extended selection | Unavailable | Snapshot all marked UIDs | T rows 2, 4, 6 |
| Hide active | Check state controls drawing, S clears graph point selection | UID survives | Preserve active source and marks | T, N, P hidden analysis |
| Hide inactive | Graph visibility, L also hides bars | Hidden set | Preserve marks and camera | T |
| Restore | Restyle graph | Same arrays and range | Retain, explicit fit only | T, N |
| Hide all | L has no valid bounds, S can pad old range | Reset reports no samples | Keep camera and feedback | T, Desktop S source only |
| Remove one | L current row, S selected rows | Active radio also selects victim | Remove marked UID only | T hidden middle |
| Remove several | L unavailable, S descending row groups | Unavailable | One filter and redraw transaction | T, Qt S contiguous |
| Remove hidden | Check state independent of deletion | Allowed individually | Remove marked hidden entries, clear stale hidden IDs | T, P |
| Remove active | L moves current row, S clears emphasis | Remove selected chose a neighbor | Clear active identity in both | T, N, P |
| Remove before active | L resets current row on removal, S preserves surviving graph | Marking another row required changing active | Surviving UID stays active | T, P |
| Remove final entry | Empty collection | Empty plot | Empty list and focus Close | T |
| Clear | L independent analysis tabs survive, S clears graphs | Empties collection, cancels additions | Also clear marks and interactive source | T, P, Qt L |
| Reopen manager | Persistent side lists | Restores radio and visibility | Restore marks too | T, N |
| Switch workspace | Separate widgets | Separate cameras and collections | Preserve isolation | N, B |
| Reset axes | Visible finite pairs, L includes valid errors | Masked endpoints extended x | Fit finite pairs on both axes with Online margins | J, T, N, Qt L |
| Export | L collected curves, S distinct observations including hidden | Ordered distinct scientific selections | Keep hidden and marked members until removal | T, N, P, Qt S |
| Replace dataset | Reset collections and close analysis tabs | New revision and viewer | Keep revision ownership, no carryover | B, F, Qt L. In-flight removal tested separately |
| Analyze L | Independent immutable tabs | One modal snapshot | Release only matching source or whole workspace | P, Qt L |

### Desktop differences and possible defects

Inspected `UI/light_curve_widget.*`, `light_curve_plot*`, `single_spec_widget.*`,
`spectrum_workspace_models.*`, `time_series_widget.*`, `plot/chart.cpp` and
`tests/test_sessions.cpp`. Desktop L uses SingleSelection. Its removeCurve always
sets the current row near the removed index and style assigns colors by position.
Removing an unrelated last curve can therefore move emphasis and earlier removals
can recolor survivors. Desktop S clears the emphasized graph under a selection
guard, rebuilds its lookup and retains native graph sources. Its rescaleGraph
adds 5% even when Chart::rescaleAxes found no valid pair, so repeated resets
can expand an empty view. These are source-level Desktop follow-ups, without
a dedicated runtime reproduction. Independent TimeSeriesWidget tabs intentionally
own their immutable sources and survive collection Clear. Dataset reset closes them.

## Online implementation and scientific invariants

- Each workspace owns the ordered curve objects, a hidden UID set, a marked UID set,
  one nullable active UID and a LinePlot camera. The light analysis owns its own source
  UID. Radio, Visible and Remove have distinct accessible names and native keyboard
  behavior. The header counts marks. The existing scrolling list, wrapping toolbar,
  focus outline and palettes are reused. No stylesheet or utility changes were required.
- Removal copies the UID set, filters once in collection order and drops only affected
  marks and visibility references. Remove Last uses the same path. Clear also aborts
  pending additions and advances the generation. The first marked position determines
  keyboard focus only. A surviving active UID retains its highlight. No observation,
  file, metadata or flag is edited by a collection operation.
- The renderer rebuilds trace descriptors around the same arrays. Each spectrum
  retains its own velocity order, sample count, amplitude, mask, observation or
  mean interval, unit and polarization. Each light trace retains UTC MJD, native
  channel and velocity provenance, amplitudes and RMS. No regridding or shared
  axis assumption is introduced. Hover and painting use each trace's own ordered
  coordinates, with ascending and descending window lookup.
- Collected LinePlot instances opt into finite coordinate/amplitude pairs. Reset
  scans complete visible arrays before clipping. It includes finite nonnegative
  symmetric error extents and pads x by 3.5% and y by 5% per side. A singleton
  gets half a coordinate unit each side. Constant amplitude gets 5% of its
  magnitude or 0.5 at zero. Linked previews retain masked edge coverage.
  An empty collection has neutral axes and disabled collection actions. All-hidden
  and all-invalid collections retain their last camera on reset and report
  **No visible samples to fit.** Valid data outside the camera are fitted normally.
  Visibility, marks, emphasis, legend and connection changes never request a fit.
- The existing export callback maps current membership to observation IDs, mean
  endpoints or physical velocity selections. The server deduplicates equivalent
  scientific requests in insertion order. Removing one of two equivalent entries
  can leave the same exported table. Hidden and merely marked entries still
  contribute. The existing four-polarization tables and unit conventions are
  unchanged. Tests compare ordered names and uncompressed bytes because ZIP
  metadata can vary.

### Periodicity ownership

The dialog copies the chosen trace label, polarization, units, observation IDs,
MJD, amplitudes, RMS and velocity selection, retaining sampling details for export.
The revision-scoped server owns one snapshot and prepared search. The client
checks dataset and revision, and binary reads check observation and search identity.
Search results drive GLS, ordinary and weighted windows and peak selection.
The selected trial or manual period drives folding and the three export tables.
There is no separate fitted-model workspace in this path. No SALSA calculation,
frequency grid, mask, weighting, exact-MJD deduplication or calibration rule changed.

Deleting an unrelated UID leaves the dialog alone. Removing its source, clearing,
closing or disposing the viewer aborts analysis work, clears the fold timer,
disposes charts, clears results and disables export. Known snapshot IDs receive
the existing DELETE. Creation is allowed to return an ID after cancellation so a
late receipt can be deleted without publishing it. The server checks that ID on
close, protecting a newer snapshot. A lost connection or process exit can still
prevent best-effort DELETE. Server revision teardown and snapshot replacement
bound retention. Opening another source requires explicit selection and a fresh
search. No analysis starts on deletion.

## Verification and compatibility evidence

- Baseline Firefox smoke, native grids including T, and periodicity passed. All
  four Node files passed. The focused periodicity Python baseline passed 3 tests.
  The original environment ran 584 passing and 4 failing Python tests both before
  and after. The editable install and lock record 0.5.0 while pyproject declares
  0.5.1. The bundled Python 3.13.13 lacks pidfd_open and pidfd_send_signal.
  Failures were test_installed_package and the managed root, lifecycle and
  automatic refresh tests. Strict uv sync rejects the pre-existing version mismatch.
- An offline wheel from this checkout installed separately via pip and uv with
  system Python 3.13.18 and the existing dependency directory. Both passed 40
  focused tests and byte comparisons of all three runtime scripts. **All 588
  Python tests passed** in the uv wheel environment. This checks packaging with
  reused dependencies, without a new dependency resolution. The lock and installed
  SALSA agree on v0.3.1 at `aa7881d1240e77ecc4aa5c24d7c030733c04441c`,
  newer than the v0.3.0 historical instructions. No version was edited.
- All 19 Node tests across four files passed with normal process isolation.
  Synthetic A uses 56000–60000 MJD and ±10000 hidden outliers, then reveals
  them. B fits −8 to +2 km/s and −10 to +8 before padding, then the descending
  survivor alone. J checks constants, singleton, invalid pairs and error extents.
  Descending axes are synthetic. Firefox N used generated 801/875/765/701/821
  channel grids, duplicate times and missing coverage. Removing the active hidden
  801-channel spectrum left the complete 875-channel Stokes V arrays, center
  hover readout and camera unchanged. Compatible epoch means used bundled FITS.
- Firefox T exercises C, E and F with native Space activation, repeated seven-entry
  collections sharing a label, both active outcomes, hidden rows, adjacent and
  disjoint deletions, zoom, pan, reset, all hidden, empty and rebuild. N and B
  exercise G, tab isolation and replacement. Ordered TXT and CSV ZIP members
  were compared across hiding and deletion. A separate four-entry batch removed entries 1 and 3 while 2 and 3 were hidden. The CSV ZIP retained exactly entries 2 and 4, including the hidden survivor, with unchanged bytes. The checks include full rows, native
  samples, timestamps where present, RMS and all exported polarizations.
- Firefox P used 12 generated observations. Both source types gave 105 trials
  with 10 rows used. Checked exact duplicate rejection, uncovered samples,
  phase and error values, windows, manual period, peaks, offsets and three ZIP
  members. Scenario D adds a fourth entry to test removal of A followed by B
  and D together. The modal blocks ordinary clicks outside it, so tests dispatch
  the actual removal handlers programmatically while open. A held creation
  receipt arrived after C opened and was deleted. C still computed a fresh fold.
  A held search returned after Clear without restoring charts.
- Firefox smoke, polish, flags, duplicate-epoch ranges and box zoom passed.
  The trace tests monitor page errors, unhandled rejections and console.error.
  No application errors were observed in the monitored interactions. Offline
  Firefox can log internal remote-settings warnings. Screenshots of both themes,
  narrow views, marked/hidden and post-removal lists and empty plots were kept
  in a private temporary directory. Firefox enforced a 500-pixel outer minimum
  in the requested 400-pixel window. No physical touch device was tested.
- Offscreen Qt ran the existing local Desktop test-sessions executable with copied
  fixtures. Nine test cases passed across two invocations excluding setup and
  cleanup, counting the two activation sizes. Covered collection units, finite
  ranges with errors, independent analyses, period ranges, spectrum selection,
  contiguous deletion, camera and color, scale and export. This was an existing
  build, without a fresh compilation or a custom Desktop disjoint-selection test.

### Genuine observations

The read-only local Cep A M-band directory `109.871+2.114/m_band` supplied
32 copied observations from `cepa_59618062_AVR.fits` through `cepa_5977618.fits`
in filename order, MJD 59618.06237–59776.17574. Two 2048-channel spectra span
−47.95639885066727 to 41.95636882963566 km/s. Thirty span
−47.956399322629416 to 41.95636930153123 km/s. These are subtly different grids.
Larger resolution differences were generated. No source identity was inferred
from FITS OBJECT. The genuine run included multiple velocity selections, a
velocity average, native spectra, explicit resets, batch removal and a weighted
297-trial periodogram and fold. Input hashes stayed unchanged.

For future SALSA comparisons, T hashes Python JSON of the browser's ordered
[x, y, error] arrays per UID, with nonfinite values transported as null. These
are representation fingerprints, separate from the FITS hashes. Example
survivors before and after hidden-middle removal were byte-identical.

| Product | SHA-256 |
|---|---|
| First native spectrum | `db2db796726e93505714fccedf7d75772cce59cda096f778d2df02c60c48ef7c` |
| Third native spectrum | `d8ba76da0e1ec8d37cac0db0b1f9d33ced6c6a02e3d44974bf0b32d718d5285c` |
| First velocity curve | `1adc7ddc06378997c17142c463c8964e53bee4b312a11934af179935f7cdd978` |
| Velocity average | `2fbc9c1e91917f0f9a690160a72da555909be0274a36e01e3000512b218b1e73` |

### Resource checks and limits

Marks change only the set and button. Selection and visibility schedule existing
canvas work. Batch deletion performs one linear collection pass and one workspace
render with the existing chart. Explicit reset is linear in visible sample count.
Browser fetch instrumentation saw zero requests for local batch operations and
only explicit downloads during ordinary management. Repeated cycles retained
one axes canvas per plot and left no traces, hidden IDs, legend entries or active
selection after Clear. This checks bounded visible resources and event effects.
No long-duration heap profile, forced garbage collection or cross-browser
memory guarantee was attempted. The manager still creates one row per entry.

## Reproduction

Run from Online. Use the existing environment with the pinned SALSA object.
The no-sync invocation reproduces the four environment failures and avoids rewriting the stale lock.

```sh
uv run --offline --locked --no-sync python -m pytest -q
node --test tests/*.test.cjs
work=$(mktemp -d)
.venv/bin/python tests/browser_native_grids.py --screenshots "$work/shots"
.venv/bin/python tests/browser_periodicity.py
.venv/bin/python tests/browser_smoke.py
.venv/bin/python tests/browser_smoke.py --polish-only
.venv/bin/python tests/browser_flags.py
.venv/bin/python tests/browser_renderer.py --ranges --duplicate-epochs
.venv/bin/python tests/browser_renderer.py --box-zoom
# Optional local monitoring check, using copies of the 32 observations above
mkdir "$work/cep"
.venv/bin/python - "$work/cep" <<'PYTHON'
from pathlib import Path
from shutil import copyfile
import sys
source = Path.home() / "metvar_archive/fits_sources/109.871+2.114/m_band"
for path in source.glob("*.fits"):
    if "cepa_59618062_AVR.fits" <= path.name <= "cepa_5977618.fits":
        copyfile(path, Path(sys.argv[1]) / path.name)
PYTHON
.venv/bin/python tests/browser_native_grids.py --observations "$work/cep" --periodicity
uv build --offline --wheel -o "$work/wheel"
# Reuse installed dependencies after the new wheel in Python's search path
for installer in pip uv
do
    /usr/bin/python3.13 -m venv --without-pip "$work/$installer"
    echo "$PWD/.venv/lib/python3.13/site-packages" > "$work/$installer/lib/python3.13/site-packages/locked.pth"
done
pip --python "$work/pip/bin/python" install --no-index --no-deps "$work"/wheel/*.whl
uv pip install --offline --python "$work/uv/bin/python" --no-deps "$work"/wheel/*.whl
for installer in pip uv
do
    "$work/$installer/bin/python" -m pytest -q tests/test_installation.py tests/test_periodicity.py tests/test_analysis.py tests/test_viewer.py
done
"$work/uv/bin/python" -m pytest -q
desktop=$(realpath ../rt4svpp)
cp -r "$desktop/sample_data" "$work/"
cd "$work"
QT_QPA_PLATFORM=offscreen "$desktop/build/rt4-010-043/app/test-sessions" \
  lightCurveCollectionAndUnits timeSeriesAnalysisWorkflow singleSpectrumWorkspace \
  singleSpectrumActivation singleSpectrumExportParity timeWarpCollectedRanges \
  timeWarpPeriodRanges singleSpectrumCollectedOnlyAtScale
```
