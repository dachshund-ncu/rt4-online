# Archive ingestion verification

Local run on 20 December 2026 on Fedora 44, kernel 7.3.9-200.fc44.x86_64, Intel Core i5-11400F, 31.2 GiB RAM and NVMe storage. The locked environment used Python 3.13.18, SALSA at `f4bac30279d1`, fitsio 1.4.2, NumPy 2.5.1, Flask 3.1.3, Waitress 3.0.2 and one OpenBLAS thread. All HTTP tests used local loopback. These single-run measurements describe this workstation only.

## Single-operation capacity in Firefox

The [capacity test](../tests/benchmark_import_capacity.py) used a fresh headless Firefox profile and a six-thread integrated Waitress process per case. The server had a soft limit of 256 open descriptors. The full disposable archive started with 59,336 FITS files, 140 flag lists and 401 eligible datasets. Each new-file case held out the specified number of genuine, unflagged G107 M-band observations with unique digests and times and updated the private index before timing. Each import restored the missing observations byte for byte. The original archive was read-only.

Firefox received the selection in one WebDriver operation on the multiple-file input. The duplicate case used a single scripted drop with 3,000 real File objects. These tests exercise the browser handlers and transport. Native desktop chooser limits and network latency elsewhere may differ. The timer starts at the input event, excluding fixture preparation, file selection, catalogue navigation and human confirmation time. These are individual runs with a warm live index and a cold in-process lookup cache.

| Selection | Upload wall s | Server receive s | Validation s | Duplicate checks s | First page ms | Review ready s | Publication s | Index update s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 new | 0.043 | 0.0002 | 0.006 | 1.047 | 30 | 1.124 | 10.648 | 6.850 |
| 200 new | 2.193 | 0.0928 | 0.962 | 1.001 | 27 | 2.236 | 10.333 | 6.152 |
| 1,000 new | 6.437 | 0.4518 | 4.827 | 1.005 | 8 | 6.526 | 14.929 | 8.231 |
| 3,000 new | 17.004 | 1.3725 | 14.191 | 1.126 | 12 | 17.240 | 26.671 | 13.332 |
| 3,000 exact duplicates | 16.131 | 1.1965 | 13.599 | 1.152 | 11 | 16.343 | — | — |
| 3,000 mixed | 18.351 | 1.4750 | 15.270 | 1.249 | 10 | 18.593 | 14.937 | 8.406 |

* Upload wall time ends with the last upload response. It includes validation and interim duplicate checks. Receive measures cumulative server staging time after Waitress buffers the request. Validation sums worker time spent hashing, checking the FITS structure, decoding with SALSA and storing review metadata. Duplicate checks include generation lookup construction, all interim exact-match counts and the final classification with destination and flag checks. Worker times overlap.
* First page measures time from decoding the review JSON to the second animation frame, including rendering up to 50 entries. Review ready measures elapsed time from the initial selection to that frame. Firefox navigated to page two and back for every multi-page case. The importer used at most two concurrent transfers and 59 intermediate duplicate previews per 3,000-file selection.
* Publication includes lock acquisition, digest checks, preflight, journal checkpoints, synced links and the final index update. The index column measures the last incremental update through membership verification and journal removal. Timings overlap and should not be added.
* The mixed selection contained 1,000 new originals, 1,000 existing originals and 1,000 private copies with a changed calibration card. The last group split evenly between filename conflicts and possible re-reductions. Only the 1,000 Ready observations were published. The all-duplicate selection offered no import action and was cancelled.

| Selection | Peak server RSS MiB | Peak sampled state MiB | Peak anonymous files MiB | New FITS indexed | Index publications |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 new | 528.3 | 15.38 | 0.03 | 1 | 1 |
| 200 new | 529.8 | 21.65 | 1.75 | 200 | 1 |
| 1,000 new | 531.0 | 46.90 | 1.75 | 1,000 | 1 |
| 3,000 new | 540.3 | 110.00 | 1.75 | 3,000 | 1 |
| 3,000 exact duplicates | 412.1 | 93.75 | 0.00 | 0 | 0 |
| 3,000 mixed | 547.9 | 109.39 | 1.75 | 1,000 | 1 |

Server RAM is the Linux process high-water mark including the full archive catalogue. Temporary state measures allocated regular-file blocks at review and after writing the candidate ZIP, excluding the existing index. Anonymous destination files are measured separately before linking. Their peak precedes ZIP creation. These samples exclude directory metadata, ingress buffering, permanent links, browser memory and the fixture copy. They may miss short-lived allocations. The 3,000 original files total 74.16 MiB. No case decoded an existing FITS file during indexing. Each confirmation produced one new generation. The final refresh found no changes. The restored copy and the original matched the baseline SHA-256 digests for every one of the 59,336 FITS files and 140 flag lists. All six measured cases completed without HTTP errors or timeouts. The 200-file case was repeated after correcting the timing hook to count completed requests before the browser scheduled the next transfer.

## Earlier HTTP and concurrency baseline

The scientific archive at `/home/michu/Data/metvar_archive/fits_sources` remained read-only. Its disposable copy indexed 59,336 FITS files, 140 flag lists, 401 eligible datasets, 56,622 candidate observations, 2,714 review files and 35 flag review items. We held out 261 genuine G107 M-band observations with unique digests and times from the copy. A private warm index covered the remaining 59,075 observations when case A began. Cases ran sequentially, returning all 261 originals to the disposable tree by the end. A subsequent refresh left the generation unchanged. A final SHA-256 comparison of the copy and original against the initial private index matched all 59,336 FITS files and 140 flag lists.

The [HTTP driver](../tests/benchmark_import.py) runs a fresh six-thread integrated Waitress server per case. Each signed browser-equivalent cookie session has two upload workers. It sends genuine 25,920-byte files over loopback. The server loads an existing index. No cold build, catalogue navigation or human confirmation delay enters the measurements.

| Case | Upload wall s | Server receive s | Validation s | Lookup s | Review ready s | Publication s | Index update s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A · one new | 0.0061 | 0.0002 | 0.0035 | 0.892 | 0.899 | 9.397 | 5.980 |
| B · 20 new | 0.0901 | 0.0066 | 0.0895 | 0.934 | 1.026 | 9.291 | 5.839 |
| C · 200 new | 0.8887 | 0.0744 | 0.8584 | 0.961 | 1.856 | 9.846 | 5.997 |
| D · 200 exact duplicates | 0.8765 | 0.0715 | 0.8424 | 0.896 | 1.779 | — | — |
| E · 20 mixed | 0.0867 | 0.0064 | 0.0861 | 0.902 | 0.991 | 9.624 | 6.051 |
| F · two overlapping sets of 20 | 0.170 / 0.216 | 0.0320 total | 0.118 / 0.150 | 0.887 / 0.797 | 1.058 / 1.060 | 8.811 / 8.900 | 5.494 / 5.567 |

* Upload wall time runs through all upload responses, including validation. Server receive measures cumulative staging time outside validation, after Waitress ingress. Validation is cumulative per-file elapsed time for private staging checks, hashing, FITS and SALSA processing and scratch cleanup. Concurrent times overlap. Lookup includes building or waiting for the shared generation map, matching and sidecar checks. Review readiness runs from first upload through receipt and parsing of the review JSON. Browser painting was checked separately in Firefox.
* Publication starts with lock acquisition and includes verification, staging anonymous copies, an incremental preflight, journal and link sync, the final index update and membership checks. The index column is the final incremental update through journal removal. One full-inventory stat pass before linking and the scanner's final verification help detect external changes. Even one new observation incurs these traversals and a full ZIP rewrite.
* E had ten Ready, eight Duplicate, one Filename conflict and one Possible re-reduction. The modified calibration card was written only to a private in-memory FITS copy. Only ten files were published. D had no selectable entries.
* In F both independent clients reviewed 20 Ready files and confirmed concurrently. The scan lock rejected one attempt with HTTP 409. A new review took 2.183 seconds, including loading the new catalogue, and showed ten duplicates and ten Ready files. The second successful confirmation published those ten. The two publication times are the successful operations. Thirty distinct files were linked once each.

| Case | Peak server RSS MiB | Peak scratch MiB | Existing FITS decoded | New FITS decoded during indexing | HTTP errors | Timeouts |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| A | 524.9 | 15.31 | 0 | 1 | 0 | 0 |
| B | 526.9 | 15.84 | 0 | 20 | 0 | 0 |
| C | 530.2 | 20.86 | 0 | 200 | 0 | 0 |
| D | 410.4 | 5.50 | 0 | 0 | 0 | 0 |
| E | 528.9 | 15.89 | 0 | 10 | 0 | 0 |
| F | 581.7 | 16.44 | 0 | 30 | One expected 409 | 0 |

Server RSS is the Linux process high-water mark. Scratch is the peak observed allocation in regular file blocks in private state, excluding the existing index, plus still-anonymous destination inodes. Samples cover staging, the last validations in large batches, journal creation before linking and the synced candidate ZIP. They can miss brief peaks and exclude directory metadata, ingress buffering, permanent links, the fixture copy and the client. The private index and original staging files can coexist with a complete candidate ZIP.

The driver recorded the live reader's paths. No previous observations were reopened or decoded in these cases. The new FITS column excludes the incoming validation itself. Review builds a single generation lookup and uses keyed comparisons for every file. Its running time in C and D stayed close to A. The existing refresh policy can retry a previously unreadable row without a digest or MJD. All observations in this fixture had both.

## Browser and failure checks

[Firefox acceptance](../tests/browser_import.py) used a copied normal launcher, temporary configuration, an isolated profile, local astronomy data and a disposable subset of 109 genuine M-band G24 observations. The launch verified offline astronomy and warned about the age of IERS A predictions. Two observations were held out. The script opened the existing dataset, flagged an observation locally, changed polarization and zoom, collected both trace types and computed diagnostics. SSDDR retained a partly reduced archive on pair 2.

Firefox verified a launcher override of 120, rejected a 121-file selection before transfer, cancelled an in-progress upload, used two picker operations and a drop, inspected metadata, filtered and removed an invalid file, toggled selection and backed out of confirmation. The archive was unchanged at that point. It then confirmed two Ready files while leaving the exact duplicate excluded. The script compared all resulting bytes, catalogue count, search, dataset ID and M band. The old viewer revision, observation IDs, selection, zoom, polarization, local flags, trace counts, diagnostic values and reducer state were unchanged. Explicit reopening loaded all 109 observations.

The existing full-archive managed refresh exercise also passed with uploads enabled. It published one new observation and skipped the next unchanged generation with zero HTTP errors. Earlier Phase A.1 checks also passed for the archive, flagging, standalone viewer, periodicity and standalone and integrated SSDDR automation suites. The historical pinned G107 test required its one-line flag list in the disposable copy. The two-line original was restored in the copy before the final comparison.

The [Python ingestion tests](../tests/test_archive_import.py) cover authorization and session isolation, stale confirmation, nested and shared flags, compressed originals, duplicate and conflict precedence, equal-time records, native sample edges, size limits, interrupted transfers, cancellation and restart cleanup. They also cover stale files, concurrent imports, simultaneous managed refresh and flag attempts, symlink substitution, no-overwrite publication, partial link failure and recovery after an index write fails. The interruption simulation raises during publication. It does not simulate physical power loss or a hostile filesystem.

The full locked Python suite passed 367 tests in an isolated loopback namespace to keep the default port independent of other local processes. All 17 Node tests passed across four files. The verified Tailwind 4.1.18 executable rebuilt the packaged stylesheet. Offline pip and uv wheel installations passed dependency checks, asset comparisons, seeded FITS startup and integrated import action checks.

## Reproduction

Use an existing locked checkout, the prepared offline Astropy cache and the sibling SALSA RAW regression fixture. Use a private temporary directory on a filesystem with sufficient space for a full copy. The benchmark and Firefox scripts create fresh disposable trees. The timed run reused an already prepared full copy and private index with the same initial inventory.

```sh
export OPENBLAS_NUM_THREADS=1
export ASTROPY_CACHE_DIR=/absolute/path/to/prepared/astropy
export SSDDR_TEST_ASTRONOMY=/absolute/path/to/prepared/astronomy
export TMPDIR=/absolute/path/to/private/scratch
root=/home/michu/Data/metvar_archive/fits_sources
uv run --offline --locked python tests/benchmark_import_capacity.py --archive "$root"
uv run --offline --locked python tests/benchmark_import.py --archive "$root"
uv run --offline --locked python tests/browser_import.py --archive "$root"
uv run --offline --locked python tests/browser_refresh.py --archive "$root"
uv run --offline --locked python -m pytest -q
node --test tests/*.test.cjs
uv run --offline --locked python tests/browser_flags.py
uv run --offline --locked python tests/browser_smoke.py
uv run --offline --locked python tests/browser_periodicity.py
uv run --offline --locked python tests/browser_ssddr_automation.py
```

See the [archive regression commands](rt4-archive-pilot.md#archive-screen-verification) and [operating limits](archive-ingestion.md).
