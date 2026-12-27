# Download original observations

In Archive choose the source, band and transition. For collections with multiple FITS OBJECT labels use **Object filter** first. **Download FITS** opens a chooser for exactly these aliases. It initially selects the full collection, including externally flagged observations. No viewer or reduction session is required. Existing sessions stay open.

- Use **Clear selection** and tick one or more numbered rows, or **Select all** across pages. Rows show UTC date, MJD and filename. Sort by date in either direction. Equal times and repeated names have separate numbers.
- **Select range** replaces the selection with the inclusive UTC calendar interval. Leave either end blank for an open interval. The count and total original file size update with the selection. ZIP headers add a small overhead.
- One observation downloads directly as a FITS file without a flag list. Multiple observations download as a stored ZIP named for the source, band and transition. Inside, each FITS sits in its approved archive directory, for example `108.184+5.519/m_band/`. The source directory can differ from FITS OBJECT. Nested run directories are flattened.
- ZIP members follow chronological order. Safe names are preserved. After replacing unsafe characters, collisions within a band (including case and Unicode normalization variants) get a numbered suffix before the FITS extension. If `scan__2.fits` already exists, the second `scan.fits` becomes `scan__3.fits`. Unsafe directory names block the ZIP.
- All selected FITS retain their original bytes and headers, including flagged epochs. No frequency conversion, channel alignment, polarization processing or deduplication occurs. Inspect native grids and REST settings before combining observations locally.
- If any selected observations in a band have persistent archive flags, the ZIP includes `flagged_obs.dat` beside them. It contains only their final filenames, one per line. Session exclusions and unrelated records are omitted.
- Extract into a fresh directory. In RT4SV++ Desktop select the FITS files from **one band directory at a time**. Leave the flag list beside them. Desktop looks beside the first FITS and excludes exact basename matches. When all are flagged it reports that condition and loads no spectra.
- If the publication or a file changes, choose **Refresh selection** and review the new list before downloading again. Refreshing resets the selection to all listed epochs. If an alias was withdrawn, return to Archive and choose an available collection.

## Access and limits

The existing Archive read policy applies. Anyone allowed to browse an enabled dataset can retrieve its original observations, including headers and flagged epochs. Review network access and publication approvals before rollout. Upload and write permissions are independent. Deploy backend, templates and local static assets together and restart in an agreed maintenance window. No index migration, new dependency or write access to FITS is required.

The same-origin form POSTs to `/archive/download/list` and `/archive/download` require the session CSRF token and repeated dataset_id fields. The server resolves the authorized union anew for each request. Observation ordinals are scoped by a selection digest over generation, IDs and ordered member evidence. The server never resolves client paths. Live membership follows the published index. Pinned mode uses the approved snapshots loaded at startup. Restart with updated approvals to change pinned access.

The following settings are available through `create_app(config=...)`. The standard pilot uses the defaults.

| Setting | Default | Scope |
|---|---:|---|
| ARCHIVE_DOWNLOAD_MAX_FILES | 10000 | Selected files per response |
| ARCHIVE_DOWNLOAD_MAX_BYTES | 4294967296 | Response bytes including ZIP paths, headers and flags |
| ARCHIVE_DOWNLOAD_CONCURRENCY | 2 | Concurrent preparation and WSGI delivery slots per process |

Form bodies have a 512 KiB ceiling subject to stricter application limits. Resource admission checks RAM and temporary space, including memory-backed scratch. Provide a private writable TMPDIR outside the archive. Allow one complete response per concurrent request plus ZIP metadata, reserves and server or proxy buffering. Configure upstream timeouts for preparation before the first byte. Slower clients can also cause Waitress to spool output.

For ZIPs the server verifies approved flag lists against their published size and SHA-256 before packaging and again before delivery. A live list appearing outside the indexed state also requires a refresh. Pinned components use only their approved list. Flag lists have a 1 MiB input limit. Flag changes alone can invalidate a selection. On HTTP 409, check the live index or pinned publication before retrying.

Each FITS member is read through the archive's no-follow descriptor traversal in chunks up to 256 KiB. Size, type and SHA-256 must match. The application finishes the private temporary attachment, rechecks file identities and publication, then sends the exact Content-Length. ZIP64 is available. The response owns the temporary file and admission ticket until WSGI close, including interrupted transfers. A disconnect during preparation may only be detected at delivery. An already prepared attachment represents the checked generation. Subsequent publication changes do not rewrite it.

## Local verification

Use disposable scratch storage, a private Astropy cache and the locked environment. The browser test needs Firefox and the SALSA RAW fixture. The loopback benchmark uses a separately prepared live index for the monitoring archive.

```sh
uv run --locked python -m pytest -q tests/test_archive_download.py
uv run --locked python tests/browser_archive_download.py --raw ../ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2
uv run --locked python tests/benchmark_archive_download.py --root "$FITS_ROOT" --index "$TEST_INDEX"
```


### Verify extraction with Desktop

The optional probe links the actual Desktop loader and flag reader (tested at `ed3d8b6`). With CCfits and CFITSIO development files installed, use Bash and adjust the CFITSIO include directory for your system.

```bash
probe_dir=$(mktemp -d)
g++ -I/usr/include/cfitsio -std=c++17 -O1 -ffunction-sections -fdata-sections -Wl,--gc-sections -I../rt4svpp tests/desktop_archive_download.cpp ../rt4svpp/data/{spectral_container,observation_flags,observation_io,observation,spectral_analysis,storage_policy,system_memory,integrate}.cpp -lCCfits -lcfitsio -pthread -o "$probe_dir/desktop"
RT4_DESKTOP_PROBE="$probe_dir/desktop" uv run --locked python -m pytest -q tests/test_archive_download.py
uv run --locked python tests/benchmark_archive_download.py --desktop "$probe_dir/desktop" --root "$FITS_ROOT" --index "$TEST_INDEX"
```

The benchmark verifies every FITS digest and separately checks the exact filtered list or its absence. The probe opens the extracted FITS through `spectral_container` and compares the loaded filenames with the expected unflagged observations. Extraction and Desktop checks run after timing and need separate scratch space.
