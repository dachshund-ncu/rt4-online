# SSDDR Online capacity tests

These measurements were taken on 2026-12-16 on a Dell G16 7630 connected to AC power. The laptop has a Core i7-13650HX with 14 cores and 20 logical CPUs, 32 GB of RAM, and a 1 TB SK hynix PVC10 NVMe SSD. It ran Fedora Linux 44 with kernel `7.3.8-200.fc44.x86_64`, Python 3.13.13, Waitress 3.0.2, and headless Chrome for Testing 158.0.8127.107. All benchmark traffic used laptop loopback.

## Test inputs and launcher

- **Original baseline.** Clean checkout at `76c5c3e44932c76ae7676ab4a2ae12b877ce76e8`. The normal `ssddr-online` launcher used four Waitress threads, a 16-connection limit, 512 KiB input and 1 MiB output spill thresholds, and a 16 MiB plus 64 KiB body ceiling. One science slot handled upload validation and reductions. There was a four-entry server-wide workspace cap and no reduction queue.
- **Disk-backed capacity tests.** The same HEAD with uncommitted workspace storage, queue, launcher, interface, and regression changes. The normal launcher used one science slot, 32 waiting starts, eight Waitress threads, a 128-connection limit, 64 KiB input and 256 KiB output spill thresholds, and the same body ceiling. Defaults reserved 12 GiB per browser workspace and 64 GiB per server, allowing up to 250 entries in one workspace.
- **Parallel comparison.** The same HEAD and disk-backed working tree with the opt-in worker setting and benchmark changes described below. Each row uses the same launcher settings except for the explicit worker count. An unqualified launch still uses one worker.
- **RAW fixture.** `g30p398_20160517.tar.bz2` in SALSA's `tests/data/archives`, 2,292,078 bytes, 30 scans in 15 pairs. SHA-256 `c7a0ba7970d143d41739f40d0ce1ab8c0ceffa555d030f53c0fb01a80fb19eb3`. All runs used frequency switching, BBC 3 for LHC and BBC 4 for RHC, and SALSA at `f4bac30279d120b29acb9d840cd32f215eccd5a5`.
- **Run state.** Each workload used a fresh server, Chrome profile, and empty workspace storage, with the same verified local astronomy inputs and calibration cache contents. The input files were warmed before timing. The JPL DE430 kernel SHA-256 is `6e1b277c5f07135a84950604b83e56b736be696a7f3560bcddb1d4aeb944fca1`.

## Measurement

Server RAM is the Linux cgroup v2 `memory.peak` of the dedicated Waitress service, reset before the uploads and read after the workload settled. It includes the preparation and view subprocesses and file cache charged to the service. Chrome and the test driver were outside that cgroup. Disk is peak allocated workspace blocks sampled every 100 ms, including open unlinked server spill files and counting hard links once. Browser fixture copies are outside that disk measurement.

The 15-session workload uses independent Chrome browser contexts and signed session cookies. It uploads one archive per context and issues Start reduction clicks on a common browser time barrier once all uploads have finished. Click-to-paint runs from the button's click event to the rendering cycle after Canvas drew finite science samples in the visible full-scan spectrum. The queue interval runs from server enqueue to a worker taking the entry. Chrome DevTools records HTTP response codes for the review requests, including any responses followed by a successful retry.

## Original baseline

| Browser sessions | Spectra painted | Median click-to-paint among painted | Worst click-to-paint among painted | Peak server RAM | HTTP 409 / 429 / 503 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1/1 | 1.86 s | 1.86 s | 301.1 MiB | 0 / 0 / 0 |
| 15 | 3/15 | 3.44 s | 5.03 s | 415.4 MiB | 256 / 0 / 11 |

The 15-session run **failed**. Eleven uploads ended with HTTP 503 at the workspace capacity limit. Four sessions could click Start, and one exhausted its built-in busy retries. There were zero timeouts. Waitress reached its connection limit, and the Start barrier occurred about 59.35 s after the initial uploads. The four clicks fell within 1.0 ms. HTTP 409 counts include 182 on `POST /review` and 74 on `POST /review/<id>/open`.

## Disk-backed capacity

| Workload | Result | Peak server RAM | Peak disk | First-spectrum time | Max queue wait | HTTP 409 / 429 / 503 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| A · 1 session, 200 RAW archives | **PASS** · 200 admitted, one explicitly prepared | 761.5 MiB | 449.3 MiB | 2.23 s for the started entry | — | 0 / 0 / 0 |
| B · 15 synchronized sessions | **PASS** · 15/15 spectra painted | 523.6 MiB | 128.0 MiB | 12.51 s median, 23.19 s worst | 21.46 s | 0 / 0 / 0 |

A used a single file picker operation with 200 distinct names. It found zero prepared snapshots after upload, opened the last entry, accepted a scan, switched away, evicted the numerical cache, and verified the saved decision after reloading and resuming the same session. Server workspace disk use was 443.8 MiB at the end of A. In B, all 15 Start clicks fell within 0.9 ms. The longest upload-to-paint time was 25.42 s from upload initiation and 24.52 s from upload completion. Both workloads had zero timeouts.

## Bounded parallel starts

The first science slot retains serialized interactive preview, edit, and export requests. Extra slots take queued starts. Each slot has a private warm view subprocess and each preparation has its own temporary directory and subprocess. All slots take entries from the same bounded queue, and publication checks the original live entry and its owner. The benchmark samples preparation processes in the server cgroup to verify that the configured overlap occurred.

| Launcher setting | Concurrent preparations observed | Spectra painted | Median click-to-paint | Worst click-to-paint | Max queue wait | Peak server RAM | HTTP 409 / 429 / 503 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `--workers 1` | 1 | 15/15 | 12.22 s | 22.53 s | 20.75 s | 528.3 MiB | 0 / 0 / 0 |
| `--workers 2` | 2 | 15/15 | 7.04 s | 12.87 s | 11.16 s | 756.2 MiB | 0 / 0 / 0 |
| `--workers 4` | 4 | 15/15 | 4.23 s | 7.50 s | 5.70 s | 1,271.9 MiB | 0 / 0 / 0 |

All three runs passed with zero timeouts. There was one 15-session burst per setting, run in 1, 2, 4 order. The Start click spread was 0.7 ms, 2.0 ms, and 0.5 ms respectively. Relative to the one-worker run in the same comparison, two workers reduced the worst click-to-paint time by 42.9% and four workers reduced it by 66.7%. Four workers used 2.4 times the peak server RAM. The original disk-backed worst time was 23.19 s. The launcher default remains one worker.

The application test suite passed all 79 tests. Local Firefox with `--workers 4` also passed the frozen ON–OFF FITS regression and reproduced the independent Desktop 1.40 frequency-switch FITS samples, masks, velocity axis and observation time. [Scientific regression commands](ssddr-online.md#verification)

## Reproduction

Run these commands from the viewer checkout. Provide the verified DE430 kernel and the installed Chrome binary. The Python driver requires `websockets` 16.0 and access to a Linux systemd user manager with cgroup v2 memory accounting. The server continues to use its locked dependencies.

```sh
export SSDDR_BENCH_DE430=/absolute/path/to/de430.bsp
export SSDDR_BENCH_CHROME=/absolute/path/to/chrome
SSDDR_BENCH_REPO="$PWD"
SSDDR_BENCH_ROOT="$SSDDR_BENCH_REPO/.venv/ssddr-capacity/repro-$(date +%s)"
mkdir -p "$SSDDR_BENCH_ROOT"
uv venv "$SSDDR_BENCH_ROOT/driver"
uv pip install --python "$SSDDR_BENCH_ROOT/driver/bin/python" 'websockets==16.0'

ssddr_capacity() {
  "$SSDDR_BENCH_ROOT/driver/bin/python" "$SSDDR_BENCH_REPO/tests/browser_ssddr_capacity.py" \
    --salsa "$SSDDR_BENCH_REPO/../ncu-salsa-rt4" \
    --archive "$SSDDR_BENCH_REPO/../ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2" \
    --de430 "$SSDDR_BENCH_DE430" --chrome "$SSDDR_BENCH_CHROME" "$@"
}
```

For the original clean baseline, install the pinned revision in a separate checkout and use the legacy mode of the same driver. Case A runs one upload and one start in this mode. The expected partial failure in B produces a nonzero exit status and a complete result.

```sh
git worktree add --detach "$SSDDR_BENCH_ROOT/original" 76c5c3e44932c76ae7676ab4a2ae12b877ce76e8
uv sync --locked --project "$SSDDR_BENCH_ROOT/original"
(
  cd "$SSDDR_BENCH_ROOT/original" &&
  ssddr_capacity --legacy-baseline --launcher .venv/bin/ssddr-online --output "$SSDDR_BENCH_ROOT/baseline"
)
```

For the disk-backed tests and the synchronized worker comparison, use the current checkout's launcher.

```sh
uv sync --locked
ssddr_capacity --launcher .venv/bin/ssddr-online --output "$SSDDR_BENCH_ROOT/disk-backed"
(
  for workers in 1 2 4; do
    ssddr_capacity --scenario B --workers "$workers" --launcher .venv/bin/ssddr-online \
      --output "$SSDDR_BENCH_ROOT/workers-$workers" || exit 1
  done
)
```
