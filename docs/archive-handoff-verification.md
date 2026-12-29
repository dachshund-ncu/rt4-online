# Archive Phase A.2 verification and measurements

## Scope and setup

Local run on 20 December 2026 using Fedora 44, Linux 7.3.9-200.fc44.x86_64, Intel Core i5-11400F, 31.2 GiB RAM, NVMe, Firefox 162.0, Python 3.13.18 and the locked SALSA revision. OpenBLAS used one thread. All services listened on loopback. The source archive and sibling projects were read-only. Tests copied individual observations into private temporary trees. Indexes, operator state, reducer outputs, browser profiles and publication targets were disposable.

For a writable integrated pilot the only required opt-in is the existing upload switch. The file-count line shows the unchanged default.

```ini
RT4_ARCHIVE_ROOT=/srv/rt4/fits_sources
RT4_ARCHIVE_ALLOW_UPLOADS=1
RT4_ARCHIVE_MAX_UPLOAD_FILES=3000
```

Substitute the real absolute archive root. The [operator guide](archive-ingestion.md#operator-setup) describes network access, direct CLI settings, the application factory and the staging limits. The direct action is absent in standalone, pinned, disabled and read-only configurations. SSDDR RAW quotas, automatic calibration, refresh and permanent flag permissions are unchanged.

## Managed Firefox acceptance

[The acceptance driver](../tests/browser_archive_handoff.py) launched a private copy of `start_archive.sh` with 109 G24 observations and one existing G12 observation. It opened G24, applied a session exclusion, selected V, zoomed, added spectrum and light curve traces and loaded diagnostics. The same viewer revision, observation IDs, viewport, scientific selection, flag count, traces and diagnostic RMS values survived archive publication.

* Manual frequency-switch reduction of `g30p398_20160517.tar.bz2` finalized a K product. **Add to archive…** opened the normal review with a new source. Keeping the batch, cancelling the next transfer and appending the same file produced two internal duplicates. An explicit replacement restored a single candidate. A manually checked source name, group approval and final confirmation created `30.400-0.296/m_band`. A separately supplied `flagged_obs.dat` retained its unmatched record and CRLF bytes. Repeat handoff produced a duplicate.
* A two-row selection reported one ready and one unfinished observation. Proceeding staged exactly one product. Cancelling preserved both checkboxes. A transfer of the finished manual result while **Reduce all** was processing two further observations left the batch running. Both completed and the manual reduction was skipped.
* Frequency-switch G12 and a forced ON/OFF stress run on the PI-confirmed FS observation `g111p25_20170318.tar.bz2` were reduced using the uncalibrated policy. A second explicit automatic reduction of G12 used a local test table and the allowed endpoint policy. Review correctly showed mixed K and Jy states and endpoint coverage warnings. **Add all reduced to archive…**, a two-row subset and a single automatic result all reached ordinary review. The single G12 observation was confirmed into the existing `12.889+0.489/m_band`.
* The 4,096-channel G111 FITS declares H₂O 22235. At A.2 the pilot had no approved K-band transition. Its **Requires review** status prevented publication. [A.2.1](archive-transitions-verification.md) supersedes this result for the registered setting. Its staged bytes matched the download. Only the two approved methanol products were published. Neither download nor cancellation consumed a product.
* A second signed request reset a selected product. The stale handoff returned an error inside SSDDR and left the imported file intact. A fresh browser session with its own CSRF values received HTTP 404 for the original owner's reference. The test clears cookies at `/ssddr/` to include the path-scoped reducer cookie and checks that the owner actually changed.
* Fetch and XHR instrumentation checked form keys, reference format and the absence of FITS requests, binary uploads, export or reduction POSTs during handoff. Separate HTTP downloads provided independent comparison copies. The subsequent ordinary picker upload returned the same status and destination for each of the three files.

## Product preservation

Each accepted product had the same export filename and SHA-256 at the download endpoint, in private staging and in the published band directory.

| FITS product | Units | SHA-256 |
| --- | --- | --- |
| `g30p398_575259877.fits` | K | `61da703aa7eee7c09866179a38365fc2368cef859799677edf8960257f4a140b` |
| `g12p89_575250826.fits` | Jy | `963b345c666430ee7f0b4059e7080bf944e1ae4ea8e089291af5ad1a2f731ce0` |

SALSA reopened the downloads and published files. Each pair matched exactly in metadata including observing time, all 2,048 native channels of LHC, RHC, I and V, finite and masked sample positions and the velocity axis. An explicit catalogue open of G30 in RT4SV++ Online matched the original FITS for UTC MJD 57525.98121527778 and each native velocity and amplitude returned by the viewer.

The [independent Desktop comparison](../tests/compare_ssddr_automation.py) at Desktop revision `9cd1f5f2` passed the [three existing automatic reference cases](ssddr-online-automation.md). The G30 interpolated, G111 uncalibrated and G30 endpoint runs matched 200, 252 and 152 stage arrays respectively and passed the worker FITS comparisons. These check the reduction path separately. The manual G30 decisions and G12 endpoint fixture use the downloadable SSDDR FITS as their preservation reference.

## Transfer measurements

[The Firefox benchmark](../tests/benchmark_archive_handoff.py) used a fresh six-thread integrated Waitress server and browser per case. One genuine automatic G30 result was finalized before timing. Each server used a disposable existing G30 dataset with one different, genuine archive observation. The harness seeded one or more distinct SSDDR workspace entries with the same finalized bytes and independent download tokens. These are small-index, single-run measurements.

| Products | Form bytes | Reference checks ms | Staging ms | FITS validation ms | Lookup ms | First paint ms | Review ready ms | Publication ms | Peak server RSS MiB | Peak sampled scratch MiB |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 206 | 0.14 | 0.55 | 4.92 | 4.29 | 58 | 93 | 6.69 | 122.68 | 0.066 |
| 20 | 2,372 | 0.89 | 13.34 | 99.31 | 2.73 | 39 | 186 | — | 122.42 | 0.648 |
| 200 | 22,892 | 9.36 | 120.65 | 921.43 | 15.61 | 43 | 1,140 | — | 122.93 | 6.273 |

**One product was eligible and published once.** The 20 and 200 cases measured repeated-product intake and duplicate detection only. All occurrences were duplicates and neither case published an index. The test verified every staged digest. After the 20-product measurement the test expired all server references. Firefox stayed in SSDDR on retry and the 20 private snapshots remained intact.

Reference checks include both passes over the selected products. Staging includes disk copying and per-file admission outside validation. Validation includes SALSA, scientific checks, hashing and metadata extraction. Lookup includes building the generation cache, source matching and duplicate checks. First paint uses two animation frames after review JSON decoding. Review readiness is total wall time from initiating the action through that paint, including navigation. Publication covers the existing lock, preflight, links, index update and verification. Browser form bytes exclude HTTP headers. Every case used one reference POST and zero reduction requests.

Memory is the Linux server process high-water mark from `VmHWM`. Scratch is sampled allocated file blocks during final validation, after staging, during anonymous publication and candidate ZIP creation. It excludes the original index, permanent archive members, the source products, browser and RAW workspace. The sampling can miss transient allocations. No production-network performance or unique 200-observation publication time is inferred.

## Regression and reproduction

The locked Python suite passed 403 tests. [Focused integration tests](../tests/test_archive_handoff.py) cover both sessions, origin checks, CSRF, read-only and disabled ingestion, expiry, altered tokens, file substitution, wrong revisions, removal, reset during validation, previous batch preservation, stale confirmations, limits, ordinary upload parity and continued access after the original is removed. All 17 Node tests passed. Firefox also passed viewer bulk handoff, automatic reduction, controls, ordinary ingestion, archive flags and standalone viewer smoke. One repeat of the automation suite queried a missing DOM node during its intentional page reload. It passed unchanged in isolation. Clean offline pip and uv wheel installations passed dependency and asset checks, seeded viewer startup and integrated action visibility.

Use the [local astronomy fixtures and Desktop setup](ssddr-online-automation.md) and an archive containing the named G12, G24 and G30 reference observations. The managed launcher also requires a prepared local Astropy cache. The drivers use the source tree only to make private copies.

```sh
export OPENBLAS_NUM_THREADS=1
root=/home/michu/Data/metvar_archive/fits_sources
uv run --offline --locked python -m pytest -q
node --test tests/*.test.cjs
uv run --offline --locked python tests/browser_archive_handoff.py --archive "$root"
uv run --offline --locked python tests/benchmark_archive_handoff.py --archive "$root" --astronomy "$SSDDR_TEST_ASTRONOMY"
uv run --offline --locked python tests/compare_ssddr_automation.py --desktop-site "$DESKTOP_SITE" --de430 "$DE430"
```

## Changed files

Paths in the first three rows are relative to `src/rt4_simple_fits_viewer/`.

| Area | Files |
| --- | --- |
| Product identity, archive staging and unit declarations | `handoff.py`, `archive_staging.py`, `archive_pilot.py`, `ssddr/review_routes.py` |
| Reducer controls and navigation | `ssddr/templates/review.html`, `ssddr/static/review.js`, `static/scripts/integrated.js` |
| Review and packaged style | `templates/_archive_import.html`, `static/scripts/archive_import.js`, `static/css/viewer.css` |
| Style source | `frontend/viewer.css` |
| Tests and measurements | `tests/test_archive_handoff.py`, `tests/test_archive_import.py`, `tests/browser_archive_handoff.py`, `tests/browser_ssddr_bulk.py`, `tests/benchmark_archive_handoff.py` |
| Documentation | `AGENTS.md`, `docs/ssddr-online.md`, `docs/archive-ingestion.md`, `docs/rt4-archive-pilot.md`, `docs/dachstud-pilot.md`, `docs/archive-handoff-verification.md` |
