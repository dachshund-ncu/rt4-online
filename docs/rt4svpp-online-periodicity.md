# RT4SV++ Online periodicity analysis

In **Light Curve**, use **Manage traces…** to select a collected single-velocity or velocity-averaged trace, then choose **Analyze periodicity…**. The dialog keeps the selected trace's original observation IDs, UTC MJD, amplitudes, units, stored RMS and radio LSRK velocity selection. A trace can be analyzed while hidden. The analysis uses the full collected trace, including epochs on both sides of any gaps masked in Dynamic Spectrum.

Set the period bounds in days and choose **Compute**. The GLS and sampling-window plots share their horizontal range for zoom, pan and reset. The ordinary window is the default. A weighted search also makes the window calculated with its GLS weights available. Select a peak from the list or enter a period in days. Changing the phase offset, period or UTC MJD anchor refolds the prepared observations. Closing the dialog returns to the selected trace and its existing plot range.

## Scientific behavior

- Online calls the pinned NCU-SALSA time-series routines for preparation, the frequency grid, standard floating-mean single-harmonic GLS, both windows, approximate Baluev FAP and folding. It uses the original irregular timestamps and scalar values. The stored errors come from the selected trace's existing noise policy. Analysis creates a revision-scoped snapshot and retains the prepared rows for folding.
- The weighted default uses normalized inverse variance. Optional relative calibration uncertainty starts at 10% and combines the stored RMS and fractional amplitude in quadrature. Unweighted GLS uses equal weights and still displays available effective uncertainties in the folded plot. The source RMS remains separately labeled and exported.
- Admission checks validity before exact-MJD deduplication. The first valid occurrence in the trace is retained. A nearby but distinct UTC MJD remains a separate sample. A missing amplitude excludes a row in either mode, and a missing or nonpositive effective uncertainty excludes a row in weighted mode. The results list excluded rows and reasons. The folded CSV includes every source row with its original observation ID and UTC MJD, and identifies the retained observation for each duplicate.
- The default maximum period is the usable time baseline. The minimum is twice the upper-median positive cadence, with half the baseline used when twice the cadence reaches or exceeds the baseline. The fallback editable range is 1–100 days when no suggestion is available. The grid spaces trial frequencies uniformly from the reciprocal of the maximum period to the reciprocal of the minimum period, inclusive, at five samples per peak by default. SALSA requires four unique valid timestamps and a positive baseline. It caps the search at 200,001 trials, 250 million sample-frequency evaluations and a 10¹²-cycle span.
- The ordinary window is the squared magnitude of the mean of the sampling phasors. The weighted window uses the normalized GLS weights for those phasors. FAP is the alias-free Baluev approximation for a search from zero to the largest trial frequency, with the independent Gaussian-noise assumption. It is unavailable for four usable observations. The first admitted UTC MJD anchors the fold. A positive offset shifts phase zero forward by the offset in cycles times the period.

## Downloads

The periodogram, displayed window and folded curve have separate CSV buttons. The first two include `frequency_day^-1` and `period_days` on every trial row. The folded table includes the original per-epoch amplitudes and RMS, normalized weights and effective uncertainties for admitted rows, phase, sampled velocity bounds and channel counts. It also includes the native channel number for a single-velocity trace. Leading `#` lines record JSON metadata values for the dataset revision, curve, units, velocity request, search grid, weighting, row counts and phase anchor. The folded CSV adds the displayed period, offset and effective phase reference. Skip the leading comments when reading the table with a CSV parser.

The buttons serialize the displayed result's arrays and metadata. Zooming preserves the full result in the download. The spectral-window export follows the selected ordinary or weighted window. An undefined numeric field is written as `nan`.

## Desktop 2.20 verification

Desktop tag `2.20` resolves to `5c4a3b8f91e8a17c22dbd86469270536a6723077`. Defaults and definitions were checked against its `UI/time_series_widget.cpp`, `data/time_series_analysis.cpp` and `tests/test_time_series.cpp`. Online used the lockfile's NCU-SALSA commit `f4bac30279d120b29acb9d840cd32f215eccd5a5`.

The tagged C++ test passed the 18 cases from Desktop's independent Astropy generator, using Astropy 8.0.1. The cases cover uniform and irregular cadences, missing samples, exact and near duplicates, seasonal gaps, a weak long-baseline signal, noise and boundary peaks. Each case tests weighted GLS without calibration, weighted GLS with calibration, or unweighted GLS with calibration. Online used the same selected source rows, calibration and weighting settings, 401 trial frequencies per case and explicit fold period and reference. The admitted row indices and trial frequencies matched exactly. Across 7,218 trials, maximum absolute differences were:

| Quantity | Online vs. Desktop 2.20 | Online vs. independent reference |
| --- | ---: | ---: |
| Standard GLS power | 3.47 × 10⁻¹⁷ | 1.09 × 10⁻¹⁴ |
| Ordinary window power | 0 | 2.97 × 10⁻¹⁵ |
| Weighted window power | 2.78 × 10⁻¹⁷ | 6.83 × 10⁻¹⁵ |
| Approximate Baluev FAP | 4.16 × 10⁻¹⁴ | 8.45 × 10⁻¹⁴ |
| Phase (cycles) | 0 | 0 |

In the 15 cases with bit-identical normalized weights (6,015 trials), GLS power, both window powers and phase also matched bit for bit. FAP differed by at most 4.16 × 10⁻¹⁴. Across all cases, effective uncertainty and normalized weight differed from Desktop by at most 5.55 × 10⁻¹⁷ and 3.47 × 10⁻¹⁸ respectively. The browser test separately verifies a positive phase offset with the same prepared search, and the Flask tests verify four usable rows with unavailable FAP.

The Online dialog holds one snapshot at a time and shows the strongest 50 ranked peaks. Desktop also offers multiple analysis tabs, an epoch subrange, a logarithmic period axis, a second phase cycle, a fitted model overlay, significance-level lines and a cancellable progress display. Online provides per-trial FAP, shows a busy state during computation and keeps the full collected trace as the input scope. The native AOV and single-velocity collectors retain their own existing sample and RMS definitions, so the parity comparison starts from identical scalar inputs.

## Browser verification

Headless Mozilla Firefox 162.0 ran against Waitress 3.0.2 via the normal `rt4fv` launcher at a 1366 × 820 content viewport on Fedora 44, KDE Plasma/Wayland. The controlled series used 12 disposable FITS copies based on bundled data. It had irregular spacing, an exact-MJD duplicate, an uncovered epoch and a gap of 39 days. The Dynamic Spectrum mask remained enabled. Each collected trace used 10 of 12 rows and produced 105 trial frequencies across 4–60 days. The single-velocity search used stored RMS, and the AOV search used stored RMS with 12% additional relative calibration uncertainty.

Both runs checked the linked horizontal axes, row exclusions, peak selection, a manual 19.25-day period, a 0.25-cycle offset, three real CSV downloads and the preserved Light Curve collection and zoom. The period and power columns matched the chart arrays, and the folded samples and uncertainties matched the displayed points. Downloaded periods were reciprocals of frequencies in day⁻¹. Request tracking recorded one GLS search per trace and no calls to the single-velocity or AOV computation endpoints during analysis or export. Bundled and disposable FITS hashes remained unchanged.

All 90 application tests and both Node test files passed. The native-grid Firefox regression passed with the existing AOV export and add actions, native means, trace-manager behavior, integration and diagnostics. The wheel built with Tailwind CSS 4.1.18 passed pip and uv installation and a FITS startup and asset check against the locked dependencies.

## Reproduction

From the viewer repository, run the application tests, browser check and browser regression:

```sh
mkdir -p build/periodicity/tmp
export TMPDIR="$PWD/build/periodicity/tmp"
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
uv run --locked python tests/browser_periodicity.py
uv run --locked python tests/browser_native_grids.py
```

With a C++17 compiler and the CFITSIO and CCfits development libraries installed, regenerate the independent trials and build the tagged Desktop test and capture executable. The capture source is the one supplied by the pinned NCU-SALSA test suite.

```sh
mkdir -p build/periodicity-reference/desktop build/periodicity-reference/tmp
export TMPDIR="$PWD/build/periodicity-reference/tmp"
git -C ../rt4svpp archive 2.20 data tests VERSION.txt |
  tar -x -C build/periodicity-reference/desktop
git -C ../ncu-salsa-rt4 show f4bac30279d120b29acb9d840cd32f215eccd5a5:tests/s4/desktop_reference.cpp \
  > build/periodicity-reference/desktop/capture.cpp
uv run --locked python build/periodicity-reference/desktop/tests/generate_time_series_reference.py \
  build/periodicity-reference/independent
(
  cd build/periodicity-reference/desktop
  c++ -std=c++17 -O2 -pthread -I. $(pkg-config --cflags cfitsio) -c data/*.cpp
  c++ -std=c++17 -O2 -pthread -I. capture.cpp ./*.o -lCCfits $(pkg-config --libs cfitsio) -o capture
  c++ -std=c++17 -O2 -pthread -I. tests/test_time_series.cpp ./*.o -lCCfits $(pkg-config --libs cfitsio) -o test_time_series
  ./test_time_series ../independent
  ./capture ../independent ../captured
)
uv run --locked python tests/compare_periodicity.py \
  build/periodicity-reference/independent build/periodicity-reference/captured
```
