# Tools → AVR → FITS

1. Open **Tools** from the top bar. The standalone viewer also links to
   `/tools`. No loaded dataset or archive permission is required.
2. Select **Choose AVR files…** or drop files. An extension is optional.
   Check source, UTC, original REST in MHz, nominal bandwidth in MHz and
   tracking velocity in km/s. The table shows 40 observations per page.
3. Choose **Convert**. **Cancel** stops the transfer and resets the tool.
   Use **Download FITS** for one observation. For several inputs, use
   **Download ZIP** and extract the files before opening them.
4. In **RT4SV++ Online**, choose or drop the downloaded FITS files and
   load them. Check the original label and calibration in **Observation
   Properties**. **Clear** in Tools releases the local download link.
   No observation is added to Archive or to the viewer by the converter.

![Preview of a synthetic leap-day observation](../img/rt4-070/preview.png)

## Understanding the result

The supported RT4 four-block AVR contains repeated headers and 256
rows per block. The central 2000 LHC and RHC samples are divided by 1000
on a 2048-channel grid. Each end has 24 zeros. Original masked fields
remain in header provenance. Historical I and V values are discarded,
even when invalid. The viewer derives both from the circular spectra.
Conversion preserves historical REST. It performs no smoothing, calibration
or additional Doppler correction. See the [SALSA format and API](https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/v0.8.0/docs/avr.md)
and [RT4-070](https://github.com/dachshund-ncu/rt4-docs/issues/64).

The amplitude unit is unknown. Equinox 2000 follows Desktop convention.
The tool warns about missing or nonpositive temperature, an unidentified
transition or a recognized filename prefix that disagrees with OBJECT.
Check these before combining observations or submitting to Archive.
An invalid date, missing tuning, inconsistent header, unsupported layout
or malformed circular row fails that file. Keep the original and consult
the observation log. A different filename cannot repair missing metadata.

![Mixed synthetic batch with repeated names and a truncated file](../img/rt4-070/batch.png)

The output uses a safe form of the input stem with `.fits`. Collisions
gain -2, -3 and so on in selection order, including case-only collisions.
No time or source merging occurs. The ZIP includes every successful FITS
and `report.json`. This shortened synthetic example shows the report shape.
The warning total counts warnings across all files.

```json
{
  "total": 2, "successful": 1, "failed": 1, "warnings": 1,
  "files": [
    {"filename":"demo.DAT", "output":"demo.fits", "status":"converted",
     "metadata":{"source":"Demo", "utc":"2024-02-29T23:59:59", "rest_hz":6668518070},
     "warnings":["Amplitude unit unknown. Equinox 2000 follows the Desktop convention."]},
    {"filename":"bad", "output":null, "status":"failed", "metadata":null,
     "warnings":[], "error":"bad: expected four complete blocks (1080 lines), found 2 lines"}
  ]
}
```

## HTTP and resource limits

Both POST routes accept repeated multipart `files` parts and the current
session's `X-CSRF-Token` from the Tools page. Supply Content-Length.
`/tools/avr/inspect` returns JSON with a files array. The browser sends the
original selection again to `/tools/avr/convert`. Its default response is
a FITS attachment (422 JSON on invalid single input) or ZIP. The browser
requests `Accept: application/vnd.rt4.avr-stream` for progress. In this
response each file produces one UTF-8 JSON line. A final JSON line carries
the counts, download basename and byte length. Exactly that many binary
attachment bytes follow. The browser checks the length before enabling
download. Results stay in a browser-managed Blob until cleared or replaced.

Per request the maximum is 1024 files and 128 MiB of file data, with up
to 2 MiB of multipart overhead. Each input must fit in 128 KiB to convert.
Lower FITS file and byte limits, request and multipart limits, upload
and export slots, and shared RAM and temporary storage budgets apply.
AVR_CONCURRENCY defaults to two active requests. Files share one private
upload spool. Processing is sequential, with a temporary output file for
ZIP or progress mode and one temporary SALSA verification copy at a time.
The server retains no session download object. Cancellation and disconnect
release resources at response close. A buffering server may only notice
disconnect on the next write. Existing HTTP server request limits still
apply before Flask receives a request.

## Stable dependency and verification

Online uses [NCU-SALSA v0.8.0](https://github.com/dachshund-ncu/ncu-salsa-rt4/releases/tag/v0.8.0).
The lockfile resolves the tag to `5602293d5003c95421e975c8624b8edf26b9f7bd`.
Git LFS remains disabled for this dependency. No local override is required.
The spectrum header of each new FITS records the installed package version
in `SALSA` and the converter revision in `CREATOR`.

```sh
uv sync --locked
uv run --locked python -m pytest -q
uv run --locked python tests/browser_tools.py --screenshots /tmp/rt4-tools
```
