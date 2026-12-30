# SSDDR Online automatic reduction

## Operator workflow

Use **Add observation archives…** and select the correct observing mode for each RAW observation. The mode comes from the operator. New observations start with calibration enabled. **Start reduction** opens the existing manual editor. Its **Automatic mode** uses a manually placed amplitude threshold for undecided scans. The two workspace actions below use the factory neural networks.

* **Auto reduce selected** runs the selected row only.
* **Reduce all** takes the pending rows in workspace order. It skips initialized manual work, completed observations and manual starts already in flight. Failed or cancelled uninitialized rows are eligible for retry. A later upload stays outside the running batch.
* The confirmation shows the number to process and skip, mode and calibration counts, BBC slots, policy and factory version. Expand the fit settings to adjust the scientific controls. Only select **Replace existing reductions** when an entirely new reduction from the original pairs is intended. This discards the previous edits on successful publication. Existing reductions keep their BBC selection. Desktop's GUI only queues uninitialized entries and its force option concerns existing output files. Online makes rerunning an initialized private row a separate explicit choice.
* Follow progress above the same observation list. **Cancel batch** stops queued entries and asks the running candidate to stop at the next checkpoint. Already published products remain usable. A failure is displayed on its own row and the batch continues.
* Select a completed row and use **File → Download FITS…** or **Resume reduction**. In the combined view choose **Edit LHC** or **Edit RHC**, inspect individual scans, change decisions, refit or interpolate, and confirm the revised polarization. **Automatic decisions** shows the original stack, labels, continuum, repair intervals, applied fit support, fallback reasons, settings, model hashes and current decisions. The color strip follows native channel order. All displayed model channel intervals are **one-based inclusive**. The final editor uses radio LSR velocity in km/s. The plot overlays show the effective fitted samples, polynomial and channel edits.
* A changed contribution invalidates the dependent final edits. The other polarization and applied calibration for the same BBC survive. Original proposals remain available for comparison. Changing BBC discards that polarization's proposals and calibration. Manual reprocessing uses the current effective edits without running the networks. Reconfirm after an edit. Obsolete downloads and viewer references are revoked. **Reset reduction…** keeps the original RAW and observation preference while clearing the reduction.
* **Download all FITS** includes the current completed products, with a confirmation for partial collections. In integrated mode use **Open in RT4SV++ Online** for one result, or check rows or **Select all completed** and then **Open selected in RT4SV++ Online**. Mixed units, transitions or incompatible conventions can block a joint handoff. Select compatible rows together. The existing viewer dataset is unchanged on failure. Download again to renew an expired link. Handoff and reduction never update the permanent archive.

## Reference and scope

The local Desktop main revision was `9cd1f5f2037f4f858e8288a6a4867500bdbea048`, with package version **1.41** in pyproject.toml and installed metadata. The version change is in `86f2cddc2b38313bc30c8ecd64532bef24b7885a`. No local 1.41 tag was found. Both applications pin SALSA `f4bac30279d120b29acb9d840cd32f215eccd5a5`. The reference was clean. To check locally, run

```sh
git -C ../simpleSingleDishDataReductor rev-parse HEAD
git -C ../simpleSingleDishDataReductor log -G '^version =' -- pyproject.toml
git -C ../simpleSingleDishDataReductor tag -l '*1.41*'
```

The reference implementation includes [model execution](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/ml/segmentation.py), [bundle validation](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/ml/bundles.py), [proposal policy](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/data/automation.py), [staged decisions](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/data/programmatic.py), [session review](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/data/dataClass.py), [the batch worker](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/data/batch.py), [workspace publication](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/data/workspace.py), [GUI options](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/UI/automation_dialog.py) and [the headless entry point](../../simpleSingleDishDataReductor/src/simpleSingleDishDataReductor/headless.py). These sibling links are for local maintainers. The installed application has no Desktop or Qt dependency.

## Factory snapshot

[The factory directory](../src/rt4_online/ssddr/factory) contains the original RT32 Spectral Classifier run_001 export, model version **0.1.0**, manifest schema, preprocessing and inference compatibility **1**. The manifest also identifies the training dataset, split and checkpoints.

| Resource | Bytes | SHA-256 |
| --- | ---: | --- |
| manifest.json | 4,302 | `300c5fa221a8fcfb7e1241ba0564228438489d15637e9cb3a8f0fca2fef5308d` |
| scan_annotator.onnx | 115,659 | `b1e2b6d6933cef318b10a5eb56e71e21b37d6b2c61902969ea31ae1f356ce7c1` |
| final_scan_annotator.onnx | 55,568 | `0e6e9938bb019873275e927217a7d3ffd3c57da67756a03bd5920ea0a9703061` |

[segmentation.py](../src/rt4_online/ssddr/segmentation.py) pins the complete manifest digest, verifies file digests, requires the CPU provider and checks input and output types, names and dynamic dimensions. Startup tests both channel lengths with one and two spectra. Inference uses sequential execution with one intra-op and one inter-op thread. The warm worker imports ONNX Runtime lazily and keeps one validated pair. The fixed manifest digest applies to every slot, including replacement workers. A changed file or Git LFS pointer fails verification on load. Restore the packaged factory files and run the locked sync if initialization fails. There is no model download, update service, GPU requirement or browser inference.

The adapted Desktop sources carry the [SSDDR MIT notice](../src/rt4_online/ssddr/factory/SSDDR-LICENSE.txt). Preserve the original [model attribution](../src/rt4_online/ssddr/factory/ATTRIBUTION.md) and [training project notice](../src/rt4_online/ssddr/factory/LICENSE.txt). **Before public redistribution, confirm permission for both weight files and the applicable training-data terms.** The export contains no separate model or dataset license notice.

## Decisions and numerical contracts

1. SALSA admits complete adjacent RAW pairs, four BBC rows, first-scan tuning and metadata, time and the independent native grids. The operator selects one-based BBC slots, LHC first. The default comes from the existing server configuration (normally 3 and 4). A grid difference blocks automation unless index-wise combination is explicitly authorized. No resampling, alignment or channel sorting occurs. Working Stokes use I = (LHC + RHC) / 2 and V = (RHC − LHC) / 2 with the LHC reference axis.
2. Each polarization independently filters pairs in archive order. SALSA checks both raw Tsys readings before inference. Zero in **Maximum Tsys** selects the [transition defaults](ssddr-online.md#review-the-tsys-limit), including for saved settings. A positive override applies to all selected observations. Equality is allowed. Nonpositive, nonfinite and substituted readings always fail. Samples must remain finite as Float32. Their Float32 extrema, subtracted as Python floats, must span more than the minimum (default 0 K). No eligible contributions fails that polarization and prevents publication.
3. Eligible rows enter the network in storage order, before fitting or RFI repair. Accept 2,048 or 4,096 channels, with batches of 32 by default. Compute linear Float64 quartiles, subtract the median, divide by Q75 − Q25 (use 1 below 1e-8), clip to [−64, 64], then make a contiguous Float32 batch × 1 × channels tensor. Use finite Float32 logits, max-subtracted Float64 softmax and first-maximum argmax. Manifest indices map to continuum 0, emission 2, RFI 1, and scan edge 3. The final model has no edge class. The training-stage text mentions zeroed edges. Desktop inference passes the actual stack directly and performs no extra edge zeroing.
4. Require more continuum samples than the requested order, at least 50% continuum and at least 50% span between first and last continuum indices relative to length − 1 by default. Scan continuum and RFI intervals are one-based inclusive. SALSA interpolates predicted RFI before fitting when repair is enabled. Both polynomial orders default to 10. SALSA additionally excludes 1% at each edge, rounded down with a minimum of one channel. A proposed scan that fails fitting or contribution validation is rejected without applying its repair. Review retains the original proposal, actual support and fallback reason where applicable. Scan RMS uses the legacy residual estimator.
5. SALSA folds frequency-switch residuals as (first half − second half) / 2. ON–OFF keeps the unfolded residual. Stack only accepted contributions using the ordered equal-weight mean. Frequency switching sends **that same stack** through the final model and SALSA final processing. Exclude continuum holes up to three channels long bracketed by emission. Final science uses zero-based inclusive RFI and half-open baseline intervals. After interpolation, fit on the native velocity grid. Insufficient support skips both final edits. ON–OFF bypasses final inference and uses the stack mean directly. The manual editor replays final bounds using the exact native channel centers.
6. Apply calibration once to the unscaled final samples. SALSA constructs the scientific product and writes the usual FITS schema with reversed Float32 circular columns, coordinate metadata, observation times, grid conventions and calibration provenance. Model details belong to the private review checkpoint. FITS retains the established Desktop-compatible scientific schema and Online producer version.

### Calibration policy

Desktop’s GUI initially inherits the observation preference. Its batch implementation disables nearest endpoints for this policy. The headless entry point defaults to K and provides explicit table and endpoint options. Online follows the GUI default. **Use each observation’s setting** requests tables with strict time coverage for enabled entries and K for disabled ones. The explicit policies request strict tables, allow nearest endpoints, force K, or retain both saved calibration decisions on replacement. Retention is an Online extension for deliberate replacement and requires coefficients for both selected BBCs. Manual factors and previously applied table snapshots are preserved only when requested. An unavailable band, missing pair, unsupported epoch or invalid calibration fails that observation. No arbitrary coefficient or automatic Jy label is substituted. For example, the 22 GHz ON–OFF fixture requires K or a suitable manual decision.

Automation snapshots the available [shared cache](ssddr-online.md#shared-calibration-cache) at submission. A previous local import for that observation takes precedence. Existing background refresh remains independent. If the cache is empty, wait for refresh or supply tables through manual review before retrying. The manual summary retains its existing nearest-endpoint behavior. A permitted endpoint decision shows the coverage dates, observation date and endpoint, and the saved table keeps the actual factor and provenance.

## Scheduling and lifetime

[The review routes](../src/rt4_online/ssddr/review_routes.py) accept a CSRF-authenticated POST to `/review/automation` with a batch ID, explicit observation IDs, revisions, mode, BBCs, settings and optional replacement permission. The current batch ID is idempotent. A different concurrent submission from the same signed session is refused. GET returns the current summary and completed updates since a cursor. DELETE requires the current batch ID. A reload in the same browser session restores progress. Closing a tab has no cancellation side effect.

[Batch execution](../src/rt4_online/ssddr/batch.py) reserves one position in the existing bounded queue per active batch. Manual starts take priority. Ready owners rotate after each entry with at most one automatic candidate per owner. With multiple slots the first stays available for manual operations. With one slot an interactive operation can wait briefly for the current candidate then use the existing busy retry. Waitress never waits on completion of a submitted batch. The current entry alone loads RAW, snapshots and fits. Each slot serializes its existing worker subprocess and uses the same offline SALSA astronomy setup. Temporary extraction stays inside the job directory. RAW preparation and inference/publication work each use the existing worker timeout. See [measurements and limits](ssddr-online-automation-benchmarks.md).

Original RAW, prepared data, decisions, diagnostics, proposals, and FITS live in the private run directory. Cancellation is cooperative at RAW completion, between polarizations, scan fits, inference batches, final processing, calibration, serialization and the last publication check. A running native operation can finish first. Reset, removal and superseding decisions invalidate the claim. Publication checks the owner, current batch and member, observation object, revision and cancellation under the workspace lock before switching to the complete staged entry. Failure leaves an earlier valid result intact. Temporary candidates are discarded. Successful background work holds the normal workspace idle lease until the batch ends. The idle clock then restarts (60 minutes by default). Download tokens retain their independent 15-minute lifetime. Server restarts discard sessions, checkpoints and queues.

## Verification on 20 December 2026

[The comparison driver](../tests/compare_ssddr_automation.py) runs the original Desktop `run_batch` and packaged factory pair with a private configuration. It loads genuine archives independently in Online, using the same installed SALSA, NumPy, CPU runtime and explicit astronomy resources. The Desktop calibration cache imported local test tables. The Online cache used the same bytes. These tests establish numerical parity. Classifier accuracy on new sources remains unmeasured.

| Case, BBC 3 and 4 | LHC and RHC accepted | Jy/K | Compared stage arrays |
| --- | --- | --- | ---: |
| g30p398_20160517, frequency-switch, interpolated tables | 15 of 15 each | 2.519753016975155 and 3.519753016975155 | 200 |
| g111p25_20170318, forced ON/OFF stress, acquired FS | 20 of 20 each | None | 252 |
| g30p398_20160517, maximum 26 K, explicit endpoints | LHC 0, 4, 5, 6, 7, 8, 12 and all 15 RHC (zero-based) | 4 and 5 | 152 |

The frequency-switch comparison used the two-column M-band tables with epochs 7500 and 7600, LHC coefficients 2 and 4 and RHC coefficients 3 and 5. The endpoint case moved the epochs to 7000 and 7200. The archive SHA-256 values were `c7a0ba7970d143d41739f40d0ce1ab8c0ceffa555d030f53c0fb01a80fb19eb3` for frequency switching and `975401fef652c1ed7f0295c0dd20915de87c26e1c0e39553d1d166f57f050100` for ON–OFF.

**RT4-073 clarification.** The PI confirmed FS for G111.25 on 2017-03-18. The historical table counts the forced computational test only for that fixture. The current comparison also runs its scientific FS reference (260 arrays), bringing the four-case total to 864. No conclusion about K-band quality follows from forced processing. The current script expects Desktop `d83ccc1fb83630ae68d6993e8cffcbeb94f5c61f` by default. Use `--desktop-revision` for another explicitly verified checkout. After segmentation, SALSA now checks actual fit coverage. Unsafe scan proposals are rejected and unsafe FS final edits are skipped with the reason in the batch result. ON/OFF still skips final inference.

All 604 recorded stage arrays matched by dtype, shape, finite mask and bytes, including normalized inputs, logits, edit masks, support, baselines, residuals, contributions, means and final samples. The test also checks translated labels, proposal intervals, orders, accepted indices, exactly equal factors, working spectra, manual replay and Stokes. The actual worker HTTP downloads matched the direct Online FITS byte for byte, including consecutive frequency-switch and ON–OFF jobs in one worker. Desktop and Online FITS circular payloads, native readback, velocities, Stokes, nonfinite masks and UTC timestamps matched exactly. The observations were at 2016-05-17T23:32:57 and 2017-03-18T22:28:13 UTC. The only differing cards were VERSION and, for table calibration, CALGEN1 and CALGEN2. Desktop assigns a cache UUID and Online hashes the paired table bytes. No tolerance or rounding was applied. SALSA emitted existing divide-by-zero and invalid-value warnings during RAW preparation.

All 287 Python tests and three Node test files passed. [Unit regressions](../tests/test_ssddr_automation.py) also cover support fallback, missing and corrupt models, session ownership, idempotency, fairness, stale revisions, expiration and invalidation during publication. [Offline Firefox](../tests/browser_ssddr_automation.py) exercises both application modes, mixed observations, failed coverage followed by successful work, reload, tab switching, cancellation and retry, removal and reset, corrected and repeated finalization, ZIP and viewer handoff. Firefox 162 checked the corrected FITS samples against the edited LHC plot, explicit replacement with retained factors, and a second signed identity with its own CSRF token. It also damages a disposable worker package and verifies that the threshold workflow still runs. Manual, baseline rejection and bulk handoff browser suites are separate checks. Light and dark results were inspected at desktop size. No deployment, public redistribution, live archive mutation or external calibration acquisition was part of these tests.

### Reproduce locally

Use a verified local DE430 kernel and the read-only coordinated Desktop revision listed above with its installed metadata and pure Python helper packages. Set DESKTOP_SITE to that environment's site-packages. The test appends it after Online's dependencies. The Desktop reference and Online comparison both ran under Python 3.13. SALSA's regression astronomy snapshots are checksum verified.

```sh
uv sync --locked --python 3.13
export OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
export DE430=/absolute/path/to/de430.bsp
export DESKTOP_SITE=../simpleSingleDishDataReductor/.venv/lib/python3.12/site-packages
uv run --locked python tests/compare_ssddr_automation.py --desktop-site "$DESKTOP_SITE" --de430 "$DE430"
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
export SSDDR_TEST_ASTRONOMY="$(mktemp -d)/astronomy"
PYTHONPATH=tests uv run --locked python - <<'SNAPSHOT'
import json
import os
from pathlib import Path
from browser_ssddr import setup_astronomy

salsa = Path("../ncu-salsa-rt4").resolve()
manifest = json.loads((salsa / "tests/reference/ssddr/manifest.json").read_bytes())
setup_astronomy(Path(os.environ["SSDDR_TEST_ASTRONOMY"]), salsa, Path(os.environ["DE430"]).resolve(), manifest)
SNAPSHOT
uv run --locked python tests/browser_ssddr_automation.py
uv run --locked python tests/browser_ssddr_controls.py
uv run --locked python tests/browser_ssddr_baseline.py
uv run --locked python tests/browser_ssddr_bulk.py
uv build --wheel
```

The last three browser suites use the [ordinary Astropy cache](ssddr-online.md#local-astronomy-resources). The wheel was installed in separate Python 3.13 environments using pip and uv with dependencies staged from the lock. Both passed dependency checks and ran a genuine uncalibrated frequency-switch job outside the checkout. The resulting 25,920-byte FITS files had identical SHA-256 `fabe467b0374cd39b1f7f8f1a7ee9a356100829436546ab5db56245e424c67be`. The wheel contained the verified binaries, manifest, attribution, licenses, scripts and templates.
