# Archive ingestion verification

Local run on 20 December 2026 on Fedora 44, kernel 7.3.9-200.fc44.x86_64, Intel Core i5-11400F, 31.2 GiB RAM and NVMe storage. The locked environment used Python 3.13.18, SALSA at `f4bac30279d1`, fitsio 1.4.2, NumPy 2.5.1, Flask 3.1.3, Waitress 3.0.2 and one OpenBLAS thread. All HTTP tests used local loopback. These single-run measurements describe this workstation only.

## G107 import with both original Desktop lists

The [Firefox driver](../tests/benchmark_import_sources.py) used a disposable live archive with the entire G107 source absent. The configured archive already lacked this directory. The private test server allowed 4,000 FITS files. Firefox submitted all 3,862 FITS and two `flagged_obs.dat` files through one native picker selection, with at most two uploads active. It required explicit assignment of each list, one group approval per transition and one final confirmation. No list occupied a FITS slot. The live catalogue published once. An independent cold scan of a second disposable copy of the complete supplied G107 collection produced the same two datasets and identical paths and SHA-256 values for every eligible FITS and both lists.

| Band | FITS submitted | Original eligible / imported | Original active / reopened | Excluded filenames in both | Unmatched in both |
| --- | ---: | ---: | ---: | --- | ---: |
| M | 3,612 | 3,606 / 3,606 | 3,605 / 3,605 | `g107p29_59967885.fits` | 0 |
| X | 250 | 44 / 44 | 42 / 42 | `xc107p29_59597272.fits`, `xc107p29_59682896.fits` | 0 |

Six inconsistent OBJECT and filename pairs stayed in review. Another 206 files failed transition validation. The importer stored all three excluded FITS files. The M list was 22 bytes with SHA-256 `ff76feb70015b1826c7b3cc4e6faa22b698345842fb7435b376df2521b2c35fd`. The X list was 46 bytes with SHA-256 `d6a6cead72d13636de6ed2ecf7f690e5692e9a34c62f5e35f547b2c434324db5`. The historical index had the same flag digests and three exclusions. It had 3,383 eligible observations and 3,380 active. The supplied collection adds 267 eligible M observations and differs at one historical FITS digest as detailed below.

Firefox opened the 3,605 active M observations in RT4SV++ Online. The next incremental refresh kept the generation unchanged. Fresh viewer sessions checked the exact active and archived identities in both bands and restored all three exclusions locally. Reimport of the 3,650 observations returned only duplicates. A separate drag-and-drop run created M first and then added the missing X band. It proposed the correct list automatically in both steps. Between runs we held out the new directory in private storage and verified the refresh removed 3,650 FITS and two lists, leaving 399 datasets. The 56,045 original FITS and 138 original lists matched the baseline SHA-256 values.

| Selection | Upload wall s | Server receive s | Validation s | Duplicate and source checks s | First page ms | Review ready s | Publication s | Index s | Peak RSS MiB | Sampled state MiB | Anonymous MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| M + one list | 18.656 | 1.316 | 14.879 | 2.058 | 13 | 18.774 | 27.479 | 13.444 | 694.4 | 129.21 | 1.75 |
| X + one list | 0.255 | 0.017 | 0.214 | 1.913 | 9 | 2.181 | 8.990 | 5.593 | 541.4 | 16.82 | 1.20 |
| All FITS + both lists | 23.430 | 1.602 | 18.631 | 2.412 | 19 | 23.557 | 26.443 | 12.291 | 693.7 | 131.44 | 1.75 |
| Duplicates after combined import | 19.821 | 1.423 | 15.753 | 2.235 | 13 | 20.068 | — | — | 419.1 | 114.06 | 0 |

These measurements use the definitions below. The combined run overlapped other local regressions. Independent reference scanning and session restoration run outside the measured server process.

## Earlier G107 source and missing band runs without lists

The [Firefox acceptance test](../tests/benchmark_import_sources.py) used a fresh disposable copy of the configured archive. At test time the configured tree already lacked `107.29+5.64`. The initial scan found 56,045 FITS files, 138 flag lists and 399 eligible datasets. A SHA-256 comparison matched the original for all 56,183 files. After the first import sequence we moved the entire newly created G107 folder out of the disposable tree, refreshed the index and verified 3,650 removals, zero new FITS reads, 399 datasets and no G107 entry before repeating the combined test.

The input was the separate local `107.29+5.64` collection under `~/Pobrane`. It included 3,612 M-band and 250 X-band FITS files. We set the test server's file limit to 4,000. The checked-in default remains 3,000. Firefox submitted one multi-file selection per case. The combined run included all 3,862 files. It required one checkbox per exact OBJECT and transition, followed by one permanent confirmation. The complete G107 folder was absent before confirmation. The two valid groups shared the documented historical source directory. The importer published one generation, exposed both datasets in the catalogue, and rendered the 3,606-observation M-band dynamic spectrum in RT4SV++ Online. Every imported file matched its submitted bytes. A subsequent incremental refresh left the generation unchanged. After the test we took the historical reference out of the private state directory, repeated the refresh and loaded the catalogue from a new LiveArchive instance. The scanner reused all 59,695 FITS entries, read zero spectra and retained both datasets and counts. Dropping all 3,650 accepted originals into a fresh browser session returned only Duplicate rows.

* **Coordinate evidence.** The inputs have three distinct source coordinate pairs and EQUINOX 2000, with no explicit RADESYS or RADECSYS. The test supplied a private copy of the earlier `build/live-archive/index.zip` as `index.zip.history`. That generation documents `g107p29` in `107.29+5.64/m_band` and `xc107p29` in `107.29+5.64/x_band`. Both proposals came from this evidence. The test did not assume a celestial frame. Separate tests check the Astropy conversion, missing or conflicting frames, manual corrections and collisions. Without a trusted history or usable frame, the user supplies a name.
* **Membership.** The 3,606 verified M observations use CH3OH 6668. The 44 verified X observations use CH3OH 12178. Six files with inconsistent filename labels and OBJECT values stayed in Requires review. Another 206 declared CH3OH 6668 with an incompatible X-band rest setting. They stayed Invalid. The two equal-time M observations `g107p29_59813202.fits` and `g107p29_59813noedt.fits` matched both original paths and SHA-256 digests in the trusted prior dataset. Review explicitly displayed both names.
* **Historical comparison.** The collection covers all 3,383 formerly eligible G107 paths and adds 267. Of those former paths 3,382 have identical historical digests. The available `g107p29_60518374.fits` has the same time and different bytes. The combined review reported the historical mismatch. The test verifies preservation of the supplied file. The previous version could not be reconstructed from its digest.
* **Flags.** The M list names `g107p29_59967885.fits`. The X list names `xc107p29_59597272.fits` and `xc107p29_59682896.fits`. Both original sidecars were byte-identical after the test. The browser warned about previous flags. This run omitted the lists, so all three observations were included. The original science archive and the separate FITS collection were read-only throughout.

| Selection | Upload wall s | Server receive s | Validation s | Duplicate and source checks s | First page ms | Review ready s | Publication s | Index update s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3,606 M · new source | 17.553 | 1.2784 | 14.578 | 1.314 | 11 | 17.661 | 25.928 | 12.217 |
| 44 X · new band | 0.323 | 0.0190 | 0.210 | 1.400 | 9 | 1.734 | 8.662 | 5.416 |
| 3,650 duplicates after separate imports | 17.372 | 1.2629 | 14.400 | 1.444 | 9 | 17.606 | — | — |
| 3,862 M + X · new source | 20.098 | 1.4248 | 16.208 | 1.921 | 14 | 20.216 | 27.049 | 13.164 |
| 3,650 duplicates after combined import | 19.011 | 1.3391 | 15.135 | 2.196 | 9 | 19.243 | — | — |

| Selection | Peak server RSS MiB | Peak sampled state MiB | Peak anonymous files MiB | New FITS indexed | Index publications |
| --- | ---: | ---: | ---: | ---: | ---: |
| 3,606 M · new source | 708.9 | 129.20 | 1.75 | 3,606 | 1 |
| 44 X · new band | 533.0 | 16.81 | 1.20 | 44 | 1 |
| 3,650 duplicates after separate imports | 354.2 | 114.06 | 0.00 | 0 | 0 |
| 3,862 M + X · new source | 702.7 | 131.43 | 1.75 | 3,650 | 1 |
| 3,650 duplicates after combined import | 396.9 | 114.06 | 0.00 | 0 | 0 |

The measurement definitions below apply. The M and combined server high-water marks include opening the resulting dataset in the viewer. Temporary state excludes the read-only historical ZIP. Sequential timings are from the initial source and band acceptance run. The combined timings include the additional directory checkpoint and digest warning. No measured case had an HTTP error or a timeout.

To repeat, use the same local G107 collection and a trusted prior live index that documents both datasets, including the original tied records. Supply an archive root containing the other sources. The driver copies it before holding out any existing G107 directory. The later existing-dataset capacity benchmark requires a tree that already contains G107.

```sh
export OPENBLAS_NUM_THREADS=1
root=/home/michu/Data/metvar_archive/fits_sources
source_dir="$HOME/Pobrane/107.29+5.64"
history_file=build/live-archive/index.zip
uv run --offline --locked python tests/benchmark_import_sources.py --archive "$root" --source "$source_dir" --history "$history_file" --combined --with-flags
uv run --offline --locked python tests/benchmark_import_sources.py --archive "$root" --source "$source_dir" --history "$history_file" --with-flags
uv run --offline --locked python tests/benchmark_import_sources.py --archive "$root" --source "$source_dir" --history "$history_file"
uv run --offline --locked python tests/benchmark_import_sources.py --archive "$root" --source "$source_dir" --history "$history_file" --combined
```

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

Flag import regressions exercised missing and empty lists, invalid UTF-8 and control characters, oversize input, repeated names and unmatched records, ambiguous assignments, staged changes, complete exclusion, existing lists, late collisions and recovery on either side of the first FITS link. Managed Firefox removed a malformed list and reviewed a valid list with one unmatched record. Firefox also passed the flag publication and standalone viewer suites.

The full locked Python suite passed 387 tests in an isolated loopback namespace to keep the default port independent of other local processes. All 17 Node tests passed across four files. The verified Tailwind 4.1.18 executable rebuilt the packaged stylesheet. Offline pip and uv wheel installations passed dependency checks, asset comparisons, seeded FITS startup and integrated import action checks.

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
