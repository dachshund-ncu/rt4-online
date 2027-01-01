# RT4SV++ Online periodicity analysis

In **Light Curve**, click a numbered legend entry or use the radio button in **Manage traces…** to select a collected single-velocity, velocity-averaged, integrated or profile trace, then choose **Analyze periodicity…**. The dialog keeps the selected trace's original observation IDs, UTC MJD, amplitudes, units, stored RMS and radio LSRK velocity selection. A trace can be analyzed while hidden. The analysis uses the full collected trace, including epochs on both sides of any gaps masked in Dynamic Spectrum.

For [centroid, FWHM and peak velocity](rt4-050-051.md), the stored value is in km/s. No uncertainty estimator is available. The dialog uses equal weights, disables relative calibration and omits error bars. The folded CSV retains missing measurements and rejection reasons. Its `amplitude` column contains the selected velocity measurement. Uncertainty columns contain `nan`. Selecting a period, displaying two cycles and normalizing each cycle work as for flux. The ZIP name includes the quantity, polarization and search ID.

All six operations keep their [selected time range](rt4-126.md). Hover over the source name for exact dates. The ZIP metadata records the original first and last MJD, selected and available counts, epoch numbers and endpoint IDs separately from the search settings and admitted samples. Missing values and repeated times can reduce the usable count.

For [integrated curves](rt4-044-integrated-light-curves.md), the source contains only the collected epoch interval. Folding uses the stored signed integral and its propagated uncertainty, with the same optional relative calibration term. The folded CSV retains every source epoch, including unavailable or excluded rows. Its generic amplitude and stored RMS fields carry the integrated unit identified in the metadata.

The **Remove** checkboxes mark entries for deletion only. Removing the active source clears its selection and disables **Analyze periodicity…**. Select a surviving trace explicitly to open a fresh analysis. Closing the dialog releases the interactive snapshot. Save a ZIP before closing if you need to keep the result.

The selected key is underlined. Its number stays with the curve across panel moves and removals. Check **Analysis** for the selected quantity, polarization, interval and units. Hiding the source leaves it selected and marks it **Hidden**. A trace with no available samples cannot start an analysis. The search applies its usual validity and duplicate-time checks.

Set the period bounds in days and choose **Compute**. The GLS periodogram sits above the sampling window. Their plotting areas line up and share horizontal zoom, pan and reset. The ordinary window is the default. A weighted search also makes the window calculated with its GLS weights available.

Click anywhere inside the GLS plotting area to select the trial nearest the clicked period on the horizontal axis. The ranked peak list is a shortcut to those peaks. You can also type a period in days at full precision. Both plots mark the active period when it lies within the visible range.

The phase-offset slider and numeric field share a value from zero to one cycle. The numeric field accepts precise typed offsets. Changes to the period, offset or UTC MJD anchor refold the prepared observations. **Show two cycles** repeats the plotted samples and error bars one cycle later on a 0–2 axis. Closing the dialog returns to the selected trace and its existing plot range.

Editing the period, anchor, offset or normalization hides the previous fold and disables **Export tables (ZIP)**. The viewer refolds after a short pause in typing. Tab, Enter or leaving the field applies a valid edit immediately. Editing the anchor resets the offset to zero. If the fold fails, correct the inputs or choose **Fold** to try again. The periodogram and sampling window stay available throughout.

Changing the search bounds, samples per peak, weighting or calibration clears all three results. Choose **Compute** to run the new search. The ZIP becomes available once the fold matches the selected trace and the current search and fold settings.

## Comparing successive cycles

In **Folded Light Curve**, check **Normalize each cycle (min–max)** to
compare shapes across different baselines and amplitudes. The control
starts unchecked when the dialog opens. The server groups the admitted
measurements by `floor((MJD − anchor) / period)`. Each cycle includes its
left endpoint and excludes the right. The phase offset moves the horizontal
coordinates only. A change to period or anchor recalculates the groups.

Each cycle uses its own observed minimum and maximum. The dimensionless
value is `(value − min) / (max − min)`. A two-point cycle with distinct
values spans 0 to 1. Singletons and constant cycles have no normalized
values. Their original measurements remain in the folded table. The status
line reports the counts and hovering shows cycle details. Coverage gaps
can bias the observed extrema. Use this view to compare sampled profiles,
with care when interpreting sparsely observed cycles.

For single velocities, averages and signed integrals, the error bars use
the existing effective uncertainties divided by that cycle's range. Any
calibration contribution is computed on the physical measurement first.
The scaled errors condition on the extrema and omit their estimation
uncertainty. The selected trace, search weights, GLS powers, window and
significance calculations are unchanged.

## Scientific behavior

- Online calls the pinned NCU-SALSA time-series routines for preparation, the frequency grid, standard floating-mean single-harmonic GLS, both windows, approximate Baluev FAP and folding. It uses the original irregular timestamps and scalar values. The stored errors come from the selected trace's existing noise policy. Analysis creates a revision-scoped snapshot and retains the prepared rows for folding.
- For flux and amplitude curves, the weighted default uses normalized inverse variance. Optional relative calibration uncertainty starts at 10% and combines the stored RMS and fractional amplitude in quadrature. Unweighted GLS uses equal weights and still displays available effective uncertainties in the folded plot. The source RMS remains separately labeled and exported.
- Admission checks validity before exact-MJD deduplication. The first valid occurrence in the trace is retained. A nearby but distinct UTC MJD remains a separate sample. A missing amplitude excludes a row in either mode, and a missing or nonpositive effective uncertainty excludes a row in weighted mode. The results list excluded rows and reasons. The folded CSV includes every source row with its original observation ID and UTC MJD, and identifies the retained observation for each duplicate.
- The default maximum period is the usable time baseline. The minimum is twice the upper-median positive cadence, with half the baseline used when twice the cadence reaches or exceeds the baseline. The fallback editable range is 1–100 days when no suggestion is available. The grid spaces trial frequencies uniformly from the reciprocal of the maximum period to the reciprocal of the minimum period, inclusive, at five samples per peak by default. SALSA requires four unique valid timestamps and a positive baseline. It caps the search at 200,001 trials, 250 million sample-frequency evaluations and a 10¹²-cycle span.
- The ordinary window is the squared magnitude of the mean of the sampling phasors. The weighted window uses the normalized GLS weights for those phasors. FAP is the alias-free Baluev approximation for a search from zero to the largest trial frequency, with the independent Gaussian-noise assumption. It is unavailable for four usable observations. The first admitted UTC MJD anchors the fold. A positive offset shifts phase zero forward by the offset in cycles times the period.

## Export

Use **Expand phase** after computing a fold. **Show all plots** restores the periodogram and spectral window with the same settings. For images, use the plot image control or **Export figure…** in Light Curve.

**Export tables (ZIP)** downloads a ZIP (`rt4-periodicity.zip` for full-series amplitude and flux curves, with an added `_epochs_N_to_M` suffix for subsets) with `rt4-periodogram.csv`, `rt4-spectral-window.csv` and `rt4-folded-curve.csv`. The two periodogram tables include `frequency_day^-1` and `period_days` for every evaluated trial across the full search range. The window member follows the ordinary or weighted selector. The folded member has one row per source observation, even in the two-cycle view. It includes the original per-epoch amplitudes and RMS, normalized weights and effective uncertainties for admitted rows, phase, sampled velocity bounds and channel counts. It also includes the native channel number for a single-velocity trace.

The browser builds the archive from the current search and fold results. Leading `#` lines carry JSON metadata values for the dataset revision, curve, units, velocity request, search grid, weighting, row counts and phase anchor. The folded CSV adds the active period, offset and effective phase reference. Skip the leading comments when reading the table with a CSV parser. An undefined numeric field is written as `nan`.

When enabled, normalization adds `source_index` (zero-based in the collected
trace), `observation_number` (one-based in the dataset), `cycle_index`,
`cycle_min`, `cycle_max`, `cycle_range`, `cycle_count`, `normalized_value`,
`normalized_stored_uncertainty`, `normalized_effective_uncertainty`,
`normalization_status` and `normalization_reason` to the folded CSV. The
original exclusion fields still describe search admission. Only one row
is written per source observation even with **Show two cycles** enabled.

The fold endpoint accepts an optional boolean `normalize_each_cycle`.
When true, its RT4B packet includes the eight cycle and normalized numeric
arrays in prepared order and a `cycle_summary` object. Phase-only requests
retain the previous schema. The browser reuses the normalized arrays for
offset changes within the same search, period and anchor. The reference
fixture is `tests/cycle_normalization.csv`. Use `python -m pytest -q
tests/test_cycle_normalization.py tests/test_periodicity.py` and
`python tests/browser_periodicity.py --screenshots build/rt4-045` for local checks.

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

The Online dialog holds one snapshot at a time and lists the strongest 50 ranked peaks. The plot gives access to the full trial grid. Desktop also offers multiple analysis tabs, an epoch subrange, a logarithmic period axis, a fitted model overlay, significance-level lines and a cancellable progress display. Online provides per-trial FAP, shows a busy state during computation and keeps the full collected trace as the input scope. The native AOV and single-velocity collectors retain their own existing sample and RMS definitions, so the parity comparison starts from identical scalar inputs.

## Browser verification

Headless Mozilla Firefox 162.0 ran against Waitress 3.0.2 via the normal `rt4fv` launcher at a 1366 × 820 content viewport on Fedora 44, KDE Plasma/Wayland. The controlled series used 12 disposable FITS copies based on bundled data. It had irregular spacing, an exact-MJD duplicate, an uncovered epoch and a gap of 39 days. The Dynamic Spectrum mask remained enabled. Each collected trace used 10 of 12 rows and produced 105 trial frequencies across 4–60 days. The single-velocity search used stored RMS, and the AOV search used stored RMS with 12% additional relative calibration uncertainty.

Both runs checked the stacked plot alignment and synchronized zoom, pan and reset. Firefox selected a ranked peak and clicked a non-peak trial away from the plotted line. Both period markers and the refolded phases followed the selection. A typed 19.253187435-day period retained its exact value between trials. A typed 67.125-day period folded beyond the search range and left both marker overlays clear.

The slider drag and a typed offset of 0.25123456789012345 cycles synchronized both controls and produced the expected folded phases. The two-cycle view repeated all ten used points and their uncertainties. Both ZIP downloads passed CRC validation. Each contained all 105 trials in both periodograms despite a zoomed viewport, and all 12 original observations in the fold table despite the two-cycle view. The window member matched the ordinary selection for the single-velocity trace and the weighted selection for the AOV trace. Period and frequency columns were reciprocal in days and day⁻¹. Request tracking recorded one GLS search per trace. The display toggle and ZIP download required no fold requests, and the analysis used the traces already collected. Bundled and disposable FITS hashes remained unchanged.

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
