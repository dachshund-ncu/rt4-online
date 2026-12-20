# SSDDR Online automatic reduction capacity

## Local results on 20 December 2026

All **226 automatic reductions** completed and produced downloadable FITS. Each workload used a fresh server with the production default of one science worker. The largest workspace processed 200 entries in **109.86 s** after admission. The slowest of 15 simultaneous sessions finished within **9.46 s** of the common start. These are local loopback measurements. There was no connection to Dachstud.

| Signed sessions × observations each | Sequential upload and admission (s) | Batch wall time (s) | Observations/min | Peak RSS (MiB) | Peak temporary disk (MiB) | CPU (%) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 × 1 | 0.365 | 1.596 | 37.58 | 369.42 | 22.59 | 99.98 |
| 1 × 10 | 3.377 | 6.573 | 91.29 | 397.95 | 92.61 | 98.07 |
| 1 × 200 | 69.817 | 109.862 | 109.23 | 405.27 | 1,614.84 | 99.77 |
| 15 × 1 | 5.323 | 9.456 | 95.18 | 398.21 | 132.67 | 105.63 |

### Worker time

All values below are milliseconds. Cold initialization is one measurement per server. The remaining columns give medians across the observations in each case. Warm inference excludes the first model load. It measures the sum of scan and final inference for each warm observation, including NumPy preprocessing, inference and class translation across both polarizations.

| Workload | Cold model load | Warm inference | RAW preparation | Scan inference | Final inference | Total per observation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 × 1 | 38.99 | — | 1,439.63 | 44.29 | 1.74 | 1,571.35 |
| 1 × 10 | 40.31 | 44.29 | 447.26 | 42.74 | 1.80 | 534.57 |
| 1 × 200 | 43.66 | 44.50 | 432.30 | 42.59 | 1.84 | 523.93 |
| 15 × 1 | 50.58 | 45.62 | 453.93 | 43.86 | 1.81 | 542.63 |

Cold model load includes the lazy CPU runtime import, digest and graph checks and smoke inferences. RAW preparation includes the first initialization of the worker’s local astronomy resources. Total time runs from worker dispatch through RAW, fits, stacking, inference, calibration decision, serialization, publication and cleanup. It excludes queue wait. Medians of separate operations need not add to the median total.

### Contention and HTTP results

| Workload | Queue median / max (ms) | Manual previews | Preview median / max (ms) | HTTP 409 / 429 / 503 | Timeouts / failed |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 × 1 | 0.304 / 0.304 | 1 | 1,245.7 / 1,245.7 | 0 / 0 / 0 | 0 / 0 |
| 1 × 10 | 8.266 / 21.223 | 5 | 119.9 / 1,203.9 | 0 / 0 / 0 | 0 / 0 |
| 1 × 200 | 0.011 / 29.122 | 91 | 121.3 / 1,243.7 | 0 / 0 / 0 | 0 / 0 |
| 15 × 1 | 4,964.081 / 8,893.768 | 8 | 108.8 / 1,332.9 | 0 / 0 / 0 | 0 / 0 |

Queue time starts when an entry becomes eligible. The first entry becomes eligible on submission. Later entries become eligible after the preceding observation in their own batch. The table therefore excludes time spent behind earlier members of the same workspace. Each batch occupies one of 32 queue positions. Owners rotate after each observation. The session with 200 rows never enqueues 200 independent starts.

A separate signed session opened an extra genuine observation manually before each run. Its preview requests for LHC scan 2 began about 350 ms after submission, with a second between replies and further requests while the automatic jobs were running. Latency includes waiting for the worker and the HTTP round trip. It excludes browser rendering. The first preview could wait for the cold job. With one worker a manual request can wait up to two seconds for the current automatic candidate and receive a busy response if the worker remains unavailable. The measurements used one manual caller. Concurrent interactive users can also encounter busy responses.

## Environment and inputs

* Fedora Linux 44, kernel 7.3.9-200.fc44.x86_64, Intel Core i5-11400F at 2.60 GHz, 6 physical cores, 12 logical CPUs, approximately 31 GiB RAM and local NVMe storage.
* uv 0.13.14, Python 3.13.18, NumPy 2.5.1, Astropy 8.0.1, Waitress 3.0.2, CPU ONNX Runtime 1.32.0, SALSA 0.2.2 at `f4bac30279d120b29acb9d840cd32f215eccd5a5`. The [Desktop 1.41 factory pair](ssddr-online-automation.md#factory-snapshot) used sequential execution with one intra-op and one inter-op thread. The benchmark set `OPENBLAS_NUM_THREADS=1`.
* The input was the original 15-pair frequency-switch archive `g30p398_20160517.tar.bz2`, 2,292,078 bytes, SHA-256 `c7a0ba7970d143d41739f40d0ce1ab8c0ceffa555d030f53c0fb01a80fb19eb3`. Repeated entries used separate workspace IDs, original archive bytes and independent reductions. These are capacity repeats of one observation. See the [independent scientific comparisons](ssddr-online-automation.md#verification-on-20-december-2026) for the ON–OFF and calibrated cases.
* The run used LHC BBC 3 and RHC BBC 4, K output, standard fit and inference settings, an explicit offline astronomy snapshot and disabled background calibration refresh. Waitress used eight threads, 128 connections and 64 KiB input and 256 KiB output spill thresholds.

## Measurement and limits

[The driver](../tests/benchmark_ssddr_automation.py) runs cases sequentially, with one disposable private server subprocess per case. The manual setup warms the view worker before timing. Automatic preparation and the models are cold. The timer starts just before submission, after uploads and validation. Fifteen independent HTTP clients with private signed cookies used a common submission barrier. Polls every 120 ms captured the last reported completion, including final publication. After stopping the batch timer the driver required every current FITS reference, downloaded each session’s ZIP and verified member count and CRCs. HTTP counts include setup, progress, previews and ZIP verification. Only 200 and 202 were observed.

Server plus child RSS and allocated disk blocks were sampled approximately every 100 ms through upload, reduction and ZIP retrieval. Shared pages may appear in multiple processes. Brief peaks between samples may be missed. Disk counts include the run directory and open unlinked spool files, with hard links counted once. Client memory, the installed application, static astronomy resources and the system page cache are outside the temporary storage measurement. CPU is the change in user plus system seconds of the server, exited children and running worker, divided by batch wall time. One fully occupied logical CPU is 100%.

The driver stops the server above 5 GiB sampled RSS, below 4 GiB available system RAM or below 5 GiB free disk. None of these limits triggered. An earlier implementation started a separate preparation process for each observation. Its exploratory 200-entry run received SIGTERM before completion and was excluded. Reusing the existing serialized worker for preparation and inference removed repeated startup costs. The tables report the completed runs with that change. Worker defaults stayed unchanged.

This is one measurement per case on one machine. It does not establish a throughput guarantee for other archives, a remote network, the integrated archive workload, 15 concurrent browsers editing spectra, or a full 250-entry workspace. Disk use grows with saved reviews. The configured 49 MiB reservation per admitted observation, workspace and server budgets still apply. Allow extra space for temporary candidates and uploads. The measurements give no basis for changing the deployment’s worker count.

## Reproduce

Run from the checkout with the same five-file [astronomy snapshot](ssddr-online.md#local-astronomy-resources). Choose a private output directory on a filesystem with adequate free space. The generated JSON contains per-observation timings and sampled peaks. Keep it outside version control.

```sh
uv sync --locked --python 3.13
export SSDDR_TEST_ASTRONOMY=/absolute/path/to/verified-five-file-snapshot
OPENBLAS_NUM_THREADS=1 uv run --locked python tests/benchmark_ssddr_automation.py \
  --astronomy "$SSDDR_TEST_ASTRONOMY" \
  --archive ../simpleSingleDishDataReductor/tests/sample_data/g30p398_20160517.tar.bz2 \
  --output build/ssddr-automation-local
```

Append `--cases 1 10` for the short cases or `--cases 15x1` for the simultaneous start alone. Keep each large matrix separate.
