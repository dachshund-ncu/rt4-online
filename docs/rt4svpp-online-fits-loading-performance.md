# RT4SV++ Online FITS loading on the G107 desktop

The first composited Dynamic Spectrum took **11.48 s from launcher start** with the FITS glob and **13.40 s from the browser drop** at the median. On both routes, server-side admission dominated. The pinned SALSA calls occupied about **35%** and **30%** of elapsed time respectively in separate profiles.

## What was measured

On 16 December 2026 the viewer was on clean `main` at `9ae04ecf2de224925bd8d5da9b4bc01a94669552`, including the [Canvas zoom patch](rt4svpp-online-rendering-performance.md#first-canvas-2d-patch). The index and working tree had no changes before measurement. The installed editable viewer used Python 3.14.10. The SALSA commit in `pyproject.toml`, `uv.lock` and the installed distribution's `direct_url.json` was `f4bac30279d120b29acb9d840cd32f215eccd5a5`. All hooks and captures were local to ignored build directories.

- The desktop ran Fedora 44, kernel 7.3.9, KDE Plasma on Wayland, an Intel Core i5-11400F and 31 GiB RAM. Foreground Firefox 162.0 reported hardware WebRender on an NVIDIA GeForce RTX 4070, driver 620.85.2.0. The viewer used Canvas 2D at 1366 × 820 CSS pixels, DPR 1, with a 724 × 544 bitmap and 573 × 441 plot. Stokes I, linear Jet and the 30-day mask were active.
- The read-only input was `/home/michu/Pobrane/107.29+5.64/m_band`, **3,612 FITS files totaling 93,623,040 bytes**. The Linux file cache was warm. `fincore` reported all 25,284 of 25,284 4 KiB file pages resident before the initial inventory and before each launch. Hashing the inputs also warmed the cache. Both the inputs and repository-local scratch were on Btrfs. No cache eviction or cold-disk measurement was attempted.
- Every run checked the full filename list against the directory, **3,612 observations** in the map and linked curve, and each map observation ID and UTC MJD against its manifest. The same ordered filenames covered 3,611 distinct MJDs and 7,397,376 samples at 2,048 channels per observation. Revision-specific IDs were checked within each run.
- Separate verification runs hashed each original or staged file at the path supplied to the reader. Both sets of 3,612 files reproduced the input digest `f959aa01391381594a764119b1ac5ef1b1119e87ad42138f23d46cf0f2340998`. This was SHA-256 over sorted UTF-8 filenames, each followed by a NUL and the raw SHA-256 of that file. The source inventory matched before and after each batch.

### Start and finish

**A, launcher glob.** Start the clock immediately before spawning the locked environment's `rt4fv` entry point. Pass one literal wildcard argument and `--no-browser`. On the first successful loopback TCP probe, navigate a fresh Firefox profile waiting at `about:blank` to `/`. This includes process startup and glob discovery, excluding the driver, Firefox startup and the launcher's optional one-second auto-open timer. The [launcher](../src/rt4_simple_fits_viewer/cli.py) resolves and sorts paths. The [first session GET](../src/rt4_simple_fits_viewer/main/routes.py) performs admission and FITS reading before returning the viewer HTML.

**B, browser drop.** Start a fresh empty viewer and wait for its welcome page. WebDriver supplied the real files to a temporary multiple-file input. The driver populated a Firefox `DataTransfer` with those disk-backed File objects, removed that input, dispatched `dragover` and `drop` on the viewer's drop zone, then immediately clicked the enabled submit control. The clock starts in the capture phase of `drop`. This exercised [the viewer's drop handler](../src/rt4_simple_fits_viewer/static/scripts/loading.js), file list, form, multipart XHR, validation and navigation. The DOM drop was automated (`isTrusted=false`). Desktop file-manager gestures, preparing the drag, empty startup and human dwell before submit are outside the measurement.

**Finish for both.** Mark the return of the first real map `putImageData`. The submitted image had 383 nontransparent samples when checking every 683rd pixel. Follow the first subsequent WebRender texture upload containing at least the three full-size Canvas layers (4,726,272 bytes) to the end of its renderer `Composite #1`. The first batches were 7,233,996 bytes on A and 7,232,012 on B. In separate screenshot runs, the preceding map interior was blank and the first map appeared inside those same composite intervals on both routes. A 137 × 100 interior crop went from zero to 13,396 pixels with blue exceeding red by more than 45. The subsequent three-layer repaint was excluded. This measures Firefox composite completion, with no estimate of display scanout.

An independent readiness mark required a populated map, all observation IDs, a selection, both populated previews and enabled mask, preview and export controls. It preceded the first data composite in every run. No further dataset load delayed interaction.

## End-to-end timing

Seven fresh viewer processes and disposable Firefox profiles per route had no server instrumentation. The first five trials and two later controls used the same browser markers, without stack sampling or screenshots. The two controls ran between or after instrumented batches. The first two rows list individual trials. Other timings are medians, with ranges showing the observed minimum and maximum. Times are elapsed milliseconds unless otherwise indicated. Paired numbers in the text give A / B. Independent medians need not sum to the median total.

| Ordinary timing | A · process start | B · drop |
| --- | ---: | ---: |
| Five initial trials to first data composite | 11,476 / 11,379 / 11,792 / 11,216 / 11,453 | 13,120 / 12,888 / 13,400 / 13,137 / 13,890 |
| Two later controls | 13,217 / 12,652 | 14,535 / 14,673 |
| **First data composite, all seven** | **11,476** (11,216–13,217) | **13,400** (12,888–14,673) |
| Full selection, controls and previews ready | 11,450 | 13,373 |
| Ready to first data composite | 26.9 | 30.9 |
| Start to navigation of populated workspace | 514 | 12,843 |
| Navigation to end of HTML response | 10,377 | 9 |
| Navigation to Firefox first contentful paint | 10,462 | 49 |
| **Navigation to first data composite** | **10,978** (10,707–12,614) | **571** (556–641) |

For A, the process reached the listening socket in 513 ms and first contentful paint in 10,960 ms. For B, the empty page had already opened in 537 ms from launch. Preparing the drag took the driver another 677 ms outside the clock. From the drop, building the list took 28 ms. The viewer called XHR `send` at 62 ms and spent 12,786 ms from that call through the POST response. This includes server admission. Firefox's upload `load` callback arrived about 1 ms before the response callback, making it unsuitable for timing actual ingress.

### Server preparation and SALSA

The following measurements use **three additional runs per route** with timers at the outer SALSA calls and application boundaries. A separate **four runs per route** timed reader internals and resource sampling. The detailed runs took 13,095 ms on A and 14,731 ms on B at the median. Later uninstrumented controls were also slower than the initial series. The measurements cannot isolate timer overhead from variation on the desktop. No profile durations were subtracted from ordinary totals.

Server preparation is the union of the relevant WSGI request intervals, from application entry until the response iterable was returned. It includes B's multipart parsing, the workspace page, the manifest and all three initial science requests. It excludes process startup, B's earlier welcome page, receipt of the body by Waitress, static files, inter-request gaps and response streaming. SALSA wall time is the union of the actual installed `FitsSpectrum.__init__`, `noise.desktop_noise` and `FitsSpectrum.get_header_data` intervals across those requests. Nested calls count once. Percentages were calculated within each trial before taking medians.

| Outer timers | A | B |
| --- | ---: | ---: |
| End to end in these runs | 12,772 | 14,256 |
| Server preparation | 11,779 | 13,374 |
| SALSA reader, 3,612 serial calls | 4,318 | 4,169 |
| Additional SALSA calls across map and previews | 116 | 152 |
| **Inclusive SALSA wall time** | **4,438** (4,342–4,559) | **4,281** (4,261–4,462) |
| **SALSA share of server preparation** | **37.7%** | **32.1%** |
| **SALSA share of end-to-end wall time** | **34.7%** | **30.0%** |
| Server preparation outside timed SALSA calls | 7,341 | 9,093 |

The reader alone occupied 33.9% of A and 29.0% of B end to end. Counting the reader and SALSA calls on the map request alone gives 4,419 ms (34.6%) and 4,262 ms (29.9%). The extra preview calls ran while the server was preparing the map. These are elapsed intervals including any I/O and scheduling waits. They do not measure CPU time or predict how much faster loading could be.

### Discovery, upload and viewer assembly

- **A before navigation.** In the outer profiles, process creation, imports and argument handling before path resolution took 465 ms. Resolving, checking, deduplicating and sorting the glob took 16 ms. App setup through the listening probe took a further 63 ms. The session GET then occupied 11,513 ms in WSGI.
- **B before admission.** The ordinary multipart bodies were 94,303,465–94,307,081 bytes including framing. In the outer profiles, 266 ms elapsed from `send` to Waitress's first parser call and 217 ms from there through receipt and buffering of the body. The complete request reached Waitress 483 ms after `send`, **544 ms from drop**. This includes browser preparation, local file access, loopback and buffering, which can overlap. WSGI started about 0.1 ms later. Multipart parsing, spooling and session checks took 530 ms, filtering 8 ms. The entire POST handler took 13,103 ms, including admission. The subsequent workspace GET took 1.6 ms.

[Dataset admission](../src/rt4_simple_fits_viewer/datasets.py) took **11,493 ms on A** and **12,557 ms on B**, respectively 90.3% and 87.8% of profiled end-to-end latency. The stages below are inside those totals.

| Admission stage | A | B |
| --- | ---: | ---: |
| [Reservation resizing](../src/rt4_simple_fits_viewer/resources.py) including capacity checks | 3,990 | 4,868 |
| Open, inspect magic bytes and stage input, excluding nested reservations | 72 | 338 |
| Viewer FITS table dimension and decoded type preflight | 647 | 670 |
| Pinned SALSA reader | 4,318 | 4,169 |
| Viewer `original_properties` reopening FITS and reading both headers | 2,202 | 2,119 |
| Close or remove staged file | 31 | 188 |
| Residual including sizes, array protection, sorting, IDs, publication and timer overhead | 233 | 208 |

A had 10,837 reservation resizes, one initial and three per file. B had 14,449. Its 3,612 additional scratch reservations took 1,149 ms **inside** the resize row. B copied each upload to a temporary path for CFITSIO. A supplied the local paths directly. In the detailed pass, resizing took 4,110 / 5,038 ms. Almost all of it was capacity sampling. The detector took 3,966 / 4,858 ms, including one extra sample at the beginning of each admission. It checks memory, process and filesystem usage, CPU availability and resource limits.

### Inside the pinned reader

These are the separate detailed runs. Each input called the installed SALSA reader once. Within that call the timers distinguished FITS access, time conversion and the main numerical routines.

| Detailed wall time over 3,612 files | A | B |
| --- | ---: | ---: |
| **Reader inclusive** | **4,519** | **4,369** |
| FITS open, HDU access, lock handling and close | 557 | 545 |
| `TableHDU.read_header` | 1,355 | 1,341 |
| Astropy UTC to MJD via `_read_mjd` | 821 | 794 |
| `TableHDU.read` polarization table | 225 | 211 |
| Polarization handling, Stokes I/V, noise and velocity generation | 800 | 749 |
| Remaining metadata extraction, validation, header cards and other reader work | 761 | 733 |

The numerical row includes 14,448 `fits_noise` calls (499 / 475 ms) and 3,612 velocity generations (159 / 156 ms). FITS open time is the difference between `_read_fits_file` and its nested `read_data_from_header`. The fitsio calls combine filesystem access, CFITSIO decoding and Python conversion. The timers cannot isolate raw read waits from decoding. The detailed SALSA totals including the later API calls were 4,653 / 4,493 ms, 38.4% / 32.6% of server preparation and 35.5% / 30.6% end to end.

### From the manifest to a composited map

In the outer profiles, the 1,101,689-byte manifest took 43 / 47 ms in WSGI, including 7 / 9 ms for the JSON body. Then the spectrum and map requests started less than 1 ms apart. The light curve followed the spectrum. The server spent 7 / 7 ms on the spectrum and 69 / 85 ms on the light curve, with **70 / 86 ms of overlapping request time** across the three requests. The light curve finished while the map was still being prepared. The browser finished drawing the two previews 363 / 368 ms before the first map composite in ordinary runs.

The map request took 216 / 274 ms in WSGI, including 213 / 271 ms for [native map assembly](../src/rt4_simple_fits_viewer/api/services.py). That assembly includes compatibility checks, row metadata, concatenation of the velocity and amplitude arrays and the color RMS. SALSA accounted for 97 / 118 ms inside the map, including 3,612 `desktop_noise` calls (76 / 90 ms) and 3,612 `get_header_data` calls (21 / 22 ms). The light curve used another 3,612 metadata calls (19 / 22 ms) and the spectrum one (under 0.1 ms).

[RT4B packing](../src/rt4_simple_fits_viewer/api/binary.py) took 0.64 / 0.65 ms for the map and 1.23 / 1.35 ms across all three responses. It constructs a directory and memory views. The subsequent streaming copies fall in the transfer interval. The map was **88,971,936 bytes**, the spectrum 51,104 and the light curve 445,936.

| Ordinary browser timing, seven trials per route | A | B |
| --- | ---: | ---: |
| HTML complete through assets, startup and parsed manifest | 135.9 | 89.1 |
| Manifest parsed to map fetch | 8.8 | 7.6 |
| Fetch to response available to JavaScript, including server preparation | 197.1 | 193.5 |
| Response available to completed ArrayBuffer | 128.7 | 122.2 |
| RT4B validation, typed views and return to caller | 0.9 | 6.2 |
| Plot initialization before `setData` | 26.5 | 29.2 |
| `setData` | 39.2 | 36.2 |
| Initial color normalization | 39.2 | 39.2 |
| Plot draw, including 9.9 / 10.0 ms through bitmap submission | 12.2 | 12.5 |
| Bitmap submission to first composite end | 28.4 | 32.7 |
| **Complete ArrayBuffer to first composite** | **151.4** | **153.8** |
| **Map fetch to first composite** | **474.9** | **467.9** |

Firefox Resource Timing measured 101 / 95 ms from response start to response end, then 29 / 29 ms until the map ArrayBuffer was available. These describe the same transfer from a different start marker. The draw ends just after bitmap submission, so the last part of the draw overlaps the composite interval.

## Reproduction on the audit PC

Run from the viewer root with the locked editable environment, foreground desktop Firefox, Node 22, `fincore` and system Python with Pillow. The two normal launcher commands below show the arguments for manual reproduction, one process at a time. Open `http://127.0.0.1:5000/` once the socket listens. For B drop all the FITS files together on the welcome screen and submit immediately.

```sh
cd /home/michu/git/rt4-simple-fits-viewer
git rev-parse HEAD
git status --short --branch
cat .venv/lib/python*/site-packages/ncu_salsa_rt4*.dist-info/direct_url.json
data=/home/michu/Pobrane/107.29+5.64/m_band
fincore -nbro PAGES,SIZE "$data"/*.fits | awk '{n++; p+=$1; b+=$2; q+=int(($2+4095)/4096)} END {print n,b,p,q}'
.venv/bin/rt4fv --no-browser --port 5000 "$data/*.fits"
# Stop the first process before running B
.venv/bin/rt4fv --no-browser --port 5000
```

The timing driver, expected `inventory.json` and raw records are local to this desktop in ignored `build/loading-audit/`. The driver imports the earlier audit's browser and marker helpers from `build/rendering-audit/{audit,summarize}.py`. These files are outside Git. The driver starts the same entry point on free loopback ports. Repeating the commands replaces the matching local captures. Run sequentially.

```sh
cd /home/michu/git/rt4-simple-fits-viewer
runs=build/loading-audit
mkdir -p "$runs/tmp"
export TMPDIR="$PWD/$runs/tmp" UV_CACHE_DIR="$PWD/$runs/uv-cache"
export XDG_CACHE_HOME="$PWD/$runs/desktop-cache" PYTHONDONTWRITEBYTECODE=1
uv run --locked --offline --no-sync python "$runs/run.py" plain A1 B1 B2 A2 A3 B3 B4 A4 A5 B5
uv run --locked --offline --no-sync python "$runs/run.py" profile B1 A1 A2 B2 B3 A3 A4 B4
uv run --locked --offline --no-sync python "$runs/run.py" verify A1 B1
uv run --locked --offline --no-sync python "$runs/run.py" light A1 B1
uv run --locked --offline --no-sync python "$runs/run.py" control B1 A1
uv run --locked --offline --no-sync python "$runs/run.py" light B2 A2 A3 B3
uv run --locked --offline --no-sync python "$runs/run.py" control A2 B2
python3 -B "$runs/report.py"
python3 -B "$runs/crosscheck.py"
python3 -B "$runs/screenshots.py"
```

`plain` and `control` run the unmodified launcher. A BiDi preload records browser marks. Firefox records `nostacksampling,nomarkerstacks` markers on GeckoMain, Compositor, Renderer and CanvasRenderer. Only `verify` adds screenshots and file hashing. The `light`, `profile` and `verify` children receive a process-local `PYTHONPATH` for `hooks/sitecustomize.py`. The outer calls use `perf_counter_ns` and per-request intervals. The detailed pass also wraps fitsio, reader helpers and the capacity detector. Process and browser clocks are aligned using the host epoch, navigation time origin and the bitmap mark. Cross-clock timestamps have about 1 ms precision. `results.csv` retains per-trial measurements. `crosscheck.py` combines only the two ordinary batches. Pilot runs with suffix 0 are excluded.

## Bottlenecks

**A** spent most of its time admitting the dataset during the first GET. SALSA reading was the largest single measured stage, closely followed by reservation checks. The outer profiles measured 4.32 s in the reader and another 7.18 s in the viewer's checks, independent FITS header reads and other admission work.

**B** spent most of its time admitting the dataset inside the POST. Reservation checks were the largest stage, ahead of the reader. The additional scratch reservations, copying, cleanup and multipart parsing were visible even with warm files and loopback transfer. Waitress had the full request within about half a second.

SALSA contributed substantial serial work on both routes. Its measured share was under 40% of server preparation in every timed server profile. The viewer's own per-file work accounted for the majority. In ordinary runs the browser received and painted the full map in about half a second from the map request on both routes.

## Capacity sampling during FITS admission

The repeat compared clean `24dc76837d718cd003325b38ce0c0cd0c83ad964` with the uncommitted patch on that revision. Only [resources.py](../src/rt4_simple_fits_viewer/resources.py) differed between the two runtime trees. The respective Git blob IDs were `b2ebeae0ede5ee1f3cb2d9d0c8b62a9b79a3a96a` and `56cb1e130a5886e79382e6c853302f689071d0cf`. Both ran the same pinned SALSA, locked Python environment and `rt4fv` entry point as above.

### What gets reused

Only consecutive resizes of the same nonempty load reservation can reuse the hardware reading. The reuse window is **25 ms from the start of measurement** on the monotonic clock. Reuse never extends that deadline. A new ticket, a different ticket's resize, materialization or close discards the sample. Upload parsing, science and export reservations still measure afresh.

- Every resize takes the same admission lock, checks the operation limit, calculates the scaled RAM and scratch charges and subtracts other active reservations. The lock covers the detector, checks and publication. RAM still includes memory-backed scratch. System, cgroup and address-space headroom, both safety margins and configured budgets still apply. The actual ledger holds only the current estimates.
- A shrinking load estimate can mean arrays are now resident. For reuse alone, the sample accumulates **every full scaled estimate** accepted since the reading, even after shrinkage. For each requested resource the remaining capacity after other tickets and that accumulated amount must cover the proposed charge **plus the larger of that charge and 8 MiB**. This additional cushion only triggers a new measurement. It cannot change a fresh admission decision.
- Expired, marginal, missing or insufficient cached headroom triggers a fresh check before the protected allocation or scratch write. Only a fresh capacity check can reject the resize. An unavailable required measurement follows the existing 503 path. The old sample is discarded before refreshing. A rejected resize leaves the previous reservation intact until retry or cleanup.
- The lock protects this process's reservations. External pressure can change between readings for up to 25 ms, and OS accounting can lag. Waitress still buffers ingress before WSGI. Its spool and already materialized data remain subject to the same live accounting as before. On tight machines the extra checks can eliminate most reuse.

### Firefox comparison

The repeat used the same desktop, foreground Firefox 162.0 with hardware WebRender on the RTX 4070, Canvas 2D and the viewport, DPR, color scale and gap mask above. Every trial started a new server and disposable Firefox profile. All 25,284 input pages were resident before each launch. Each batch verified the source checksum before and after. The baseline and patch alternated within pairs and the order reversed across runs.

These are **new measurements on both revisions**. The first table uses four ordinary trials per route and revision with browser markers and no server hooks. Values are median (minimum–maximum). A starts at process launch. B starts at the automated Firefox drop with 3,612 disk-backed files and immediate submit. Its navigation begins after upload and admission.

| Ordinary timing or usage | A baseline | A patch | B baseline | B patch |
| --- | ---: | ---: | ---: | ---: |
| **First data composite, s** | **12.267** (12.112–12.305) | **8.211** (8.077–8.497) | **14.300** (14.077–14.721) | **9.071** (8.917–9.281) |
| Workspace navigation to data composite, s | 11.706 (11.558–11.727) | 7.665 (7.538–7.941) | 0.632 (0.590–0.653) | 0.599 (0.590–0.621) |
| Peak server RSS, MiB | 430.11 (430.06–430.46) | 428.31 (428.14–428.70) | 428.52 (427.98–429.44) | 427.62 (426.64–427.88) |

Median first-composite latency fell by **4.06 s (33.1%) on A** and **5.23 s (36.6%) on B**. Every patched trial finished before the fastest corresponding baseline trial. Linux `VmHWM` was read after the plots settled and before checksum verification. The small RSS differences do not establish a memory saving.

Three more interleaved trials per route and revision timed `main.routes.admit`, `Admission.resize` and the hardware detector with a monotonic wall clock. The counts cover dataset admission only. They exclude CLI CPU discovery, multipart parsing and later science requests. The detector time is inside reservation time, which is inside admission time. These runs are separate from the ordinary timings. Differences between their medians cannot be treated as an exact decomposition of the end-to-end change.

| Profiled admission | A baseline | A patch | B baseline | B patch |
| --- | ---: | ---: | ---: | ---: |
| Admission, s | 11.262 (11.005–11.491) | 7.033 (7.005–7.204) | 12.852 (12.522–13.101) | 7.354 (7.322–8.059) |
| Reservation time including initial check, ms | 3,957 (3,831–4,011) | 226 (224–237) | 5,073 (4,921–5,182) | 263 (260–298) |
| Detector calls | 10,838 | 273 (271–279) | 14,450 | 285 (285–313) |
| Detector time, ms | 3,842 (3,716–3,894) | 116 (114–122) | 4,917 (4,769–5,020) | 119 (118–141) |
| Reservation resizes | 10,837 | 10,837 | 14,449 | 14,449 |
| Reservation operations including begin | 10,838 | 10,838 | 14,450 | 14,450 |
| Peak observed server scratch, bytes | 0 | 0 | 187,956,041 (187,952,425–187,956,041) | 187,956,041 |

A single count or size means all three trials agreed. Both revisions reached the same peak outstanding load reservation of 242,971,700 bytes of RAM, plus 0 bytes of scratch for A or 31,104 bytes for B. These are scaled pending estimates. Actual process RSS includes live data, and the load reservation excludes already materialized spools.

The external monitor sampled open temporary descriptors under the server's scratch root, including unlinked files, and named staging files about every 5.2–5.3 ms. It counted each device and inode once and summed logical sizes. B's peak included the Waitress request spool, 93,623,040 bytes of parsed file parts and one 25,920-byte FITS copy. Multipart framing accounted for the small size variation. These are observed peaks, with no estimate of filesystem allocation overhead or very short transients. Every profiled process had an empty ledger at shutdown and every trial left its server scratch directory empty.

### Correctness and contention

All runs matched the original 3,612 filenames, their MJD order, 3,611 distinct UTC MJDs and 7,397,376 samples. The browser checked each map ID and MJD against its own manifest. Across both routes and versions, SHA-256 matched byte for byte for the MJD array, channel counts, every native velocity, Stokes I amplitude and color RMS. The velocity and amplitude digests were `a96b0c444d39d33a6221752f800212b99b04363bcd257289c1bab0cf8926ff55` and `ee08c24829023719c8e7aab873bfc95d6d2e787aaad104aee94085cc0bec6b00`. After timing, the profiled servers also hashed each observation's native velocity and I, V, LHC and RHC arrays in order, including dtype and length. All five digests agreed. The independent screenshots on each route and revision showed the same transition from zero to 13,396 blue-dominant interior pixels at the first qualifying composite. All previews and controls were ready by that frame.

The [loopback test](../tests/http_resource_admission.py) used real multipart POSTs to four-thread Waitress from two independent signed sessions. Both started with a working dataset. A test barrier held the first replacement after decoding while its staged file and **480 KiB** reservation were still live. The second replacement entered admission and completed its HTTP response before the first could finish. The tests used fixed ample hardware readings, zero reserve floors and a factor of one to isolate the configured RAM budget.

| Budget | Observed result | Peak aggregate reservation during overlap |
| --- | --- | ---: |
| 32 MiB | Both replacements returned 200 | 960 KiB |
| 900 KiB | First succeeded. Second returned 503 `resource_busy` requesting 480 KiB with 420 KiB available | 857,344 bytes |

The test checked balances after each successful reservation update. The first session could read its prior manifest during decoding. The rejected session retained its original manifest and successfully retried with the same revision after release. Both sessions then read their new observations. The tests checked the shared upload spools closed, scratch directories emptied and the ledger returned to zero. A separate cancellation test interrupted an in-progress staged load. This exercises exception unwinding. Waitress cannot guarantee an immediate signal when a client disconnects during decoding.

All **96 application tests** passed, including [fake-clock and controlled-capacity tests](../tests/test_resources.py) for reuse, expiry, declining capacity, failed refresh, competing memory-backed scratch and cleanup. The two separate HTTP cases also passed on three consecutive repeats. Both pip and uv installed the wheel into isolated targets using the existing locked dependencies. Both copies matched the measured resource module and served the five bundled observations and native map.

### Repeat the comparison

The local driver, temporary hooks and raw captures remain in ignored `build/capacity-patch/` on the audit machine. It uses the original audit's browser and marker helpers. Run the following sequentially from the repository root with the measured patch present. This reconstructs the isolated runtime trees and replaces matching local captures. The driver sets each server's `PYTHONPATH` to its own source tree. Only `probe` adds `hooks/sitecustomize.py`. The two trees use separate per-process scratch directories on the same filesystem. The local packaging check uses Hatchling and build requirements already present in the desktop uv cache.

```sh
cd /home/michu/git/rt4-simple-fits-viewer
rev=24dc76837d718cd003325b38ce0c0cd0c83ad964
runs=build/capacity-patch
mkdir -p "$runs/tmp" "$runs/baseline" "$runs/patch"
git archive "$rev" src | tar -xf - -C "$runs/baseline"
git archive "$rev" src | tar -xf - -C "$runs/patch"
file=src/rt4_simple_fits_viewer/resources.py
cp "$file" "$runs/patch/$file"
git hash-object "$runs/baseline/$file" "$runs/patch/$file"
export TMPDIR="$PWD/$runs/tmp" UV_CACHE_DIR="$PWD/build/rendering-patch/uv-cache"
export XDG_CACHE_HOME="$PWD/$runs/desktop-cache" PYTHONDONTWRITEBYTECODE=1
uv run --locked --offline --no-sync python "$runs/run.py" verify base-A1 new-A1 new-B1 base-B1
uv run --locked --offline --no-sync python "$runs/run.py" plain base-A1 new-A1 new-B1 base-B1 base-B2 new-B2 new-A2 base-A2 new-A3 base-A3 base-B3 new-B3 new-B4 base-B4 base-A4 new-A4
uv run --locked --offline --no-sync python "$runs/run.py" probe new-B1 base-B1 base-A1 new-A1 new-A2 base-A2 base-B2 new-B2 base-A3 new-A3 new-B3 base-B3
python3 -B "$runs/screenshots.py"
python3 -B "$runs/summarize_load.py" --final
uv run --locked --offline python -m pytest -q
for attempt in 1 2 3; do
    uv run --locked --offline python -m pytest -q tests/http_resource_admission.py
done
uv run --locked --offline --no-sync python "$runs/package.py"
```
