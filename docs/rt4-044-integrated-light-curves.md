# RT4-044 · Compare integrated light curves

[Tracking issue](https://github.com/dachshund-ncu/rt4-docs/issues/32) · [Native grids](rt4svpp-online-native-grids.md) · [Periodicity](rt4svpp-online-periodicity.md)

## Collect and compare

1. Open a monitoring series in **Dynamic Spectrum**. Optionally set **Analysis bounds** with L/P for the first and last epochs and D/G for the lower and upper velocities.
2. Choose **Add flux & profile curves…**. Leave only **Integrated flux density** checked for this workflow. See [profile diagnostics](rt4-050-051.md) for the other quantities. Check the prefilled radio velocities in km/s, edit the inclusive one-based epoch range and select I, V, LHC or RHC. With no explicit bounds the form starts with the full selection.
3. Choose **Add to Light Curve**. Dynamic Spectrum stays open so you can repeat for another interval. The status shows the available epoch count.
4. Open **Light Curve**. When different dimensions are present, **Plot** switches between amplitude and integrated flux density. Each group remembers both manual zoom and the last default range. Hiding a trace and switching away and back preserves the view. **Set default range** fits visible measurements and error bars in the displayed group.
5. In **Manage traces…** choose an active radio button for emphasis and analysis. **Visible** and **Remove** are independent. Changing **Plot** alone leaves the active UID intact. The Analyze button title identifies the source. **Remove Last**, **Clear** and collection export apply across groups.

| Observable | Per-epoch measurement | Error | Unit for Jy input |
|---|---|---|---|
| `single_velocity` | Native bin covering the requested velocity | SALSA FITS noise | Jy |
| `velocity_average` (AOV) | Arithmetic mean of included centers | Per-observation native-window noise | Jy |
| `velocity_integral` | Signed trapezoidal area between the first and last included centers | Independent noise propagated through trapezoid weights | Jy km/s |

**Integrate velocity** still sends one result to Diagnostics. **Integrate reference channels** still requires compatible grids and uses exclusive reference-channel bounds. The collection action uses only physical radio LSRK velocities. Changing a diagnostic result never replaces a collected entry.

For each observation Online includes centers satisfying `lower ≤ v ≤ upper`. A partial interval contributes only its sampled span. There is no endpoint interpolation, common grid, drift correction or component tracking. With fewer than two centers the integral and uncertainty are unavailable. The row still carries its ID, MJD, count and sampled bounds where available. Desktop's `data/spectral_analysis.cpp` returns zero for a one-center integral and its noise weight is zero. RT4-014 owns that reconciliation.

A complete input unit produces the corresponding product with km/s. Missing, incomplete or malformed units remain explicit. Conflicting declarations block joint science. No calibration or conversion is inferred. Native tables preserve per-observation declarations. Distinct integral units get separate plot groups.

## Periodicity and downloads

Choose the active trace, then **Analyze periodicity…** and **Compute**. The modal uses that trace's original observation IDs, UTC MJD, signed values and stored uncertainties. Weighted and unweighted searches, optional calibration, exact-MJD rejection, spectral windows, peaks and folding retain SALSA's existing behavior. The folded CSV includes excluded epochs. For an integral, its generic amplitude and stored RMS fields represent integrated flux density and propagated uncertainty. The metadata records the operation, velocity bounds, polarization, observation range, method, unit and noise policy.

**Export all…** includes every collected scientific selection, including hidden curves and other plot groups. A single selection yields a table. Multiple distinct selections yield an ordered ZIP of CSV or TXT tables. Export preserves all four polarizations, so equivalent requests differing only by displayed polarization still share a table. AOV and integration of the same velocities produce separate tables. Integrated filenames include `integrated_velocity` and restricted ranges include epoch ordinals. Each row gives the ID, filename, UTC MJD, optional ISO, requested interval, sampled centers, count, value unit and uncertainty policy. Missing numbers are `nan`.

## Maintainer walkthrough

- [index.html](../src/rt4_online/templates/index.html) and [viewer.js](../src/rt4_online/static/scripts/viewer.js) reuse the velocity dialog. `openInterval` configures the operation. `selectedEpochRange` translates the requested ordinals to endpoint IDs and an ordered ID slice. The request belongs to the viewer lifetime and workspace generation. Cancellation, Clear and replacement prevent stale additions.
- The existing [integration route](../src/rt4_online/api/routes.py) resolves the owned revision and reserves resources. [physical_integration](../src/rt4_online/api/analysis.py) uses `physical_series` for REST, frame, polarization and unit checks. The shared `native_interval` lookup returns the first included index and the exclusive stop. The integration routine calls SALSA's `get_integrated_flux_density` on each native interval and applies `trapezoid_noise_weight` to the selected per-epoch noise (clipped FITS windows by default since RT4-064). The product unit and method metadata are shared with snapshot validation.
- [science_arrays.js](../src/rt4_online/static/scripts/science_arrays.js) validates the RT4B `physical-integrated` kind, revision, ordered IDs, epoch endpoints, velocity bounds, operation and units. `checkIntegralSamples` checks counts, sampled spans and unavailable values for zero or one center. `collectCurve` stores the packet, operation, polarization, UID, name and color. `renderWorkspace` filters only the chart descriptors by dimension. `canvasTrace` points the existing LinePlot at the MJD, value and error arrays. Sampling details come from the per-epoch counts and spans. Storage per collected interval scales with epoch count. No duplicate spectral cube is retained.
- [exports.py](../src/rt4_online/api/exports.py) validates `source_type` and the corresponding fields in `physical-light`. Single velocity uses one velocity, AOV uses two bounds and integration additionally requires first and last IDs. Untagged legacy single and AOV requests remain valid. Resource estimates account for the selected epochs. Integrated entries use exactly the Diagnostics computation and `physical_table` writer on the pinned revision.
- [periodicity.js](../src/rt4_online/static/scripts/periodicity.js) sends the stored scalar arrays with explicit operation and unit. `trace_snapshot` in [periodicity.py](../src/rt4_online/api/periodicity.py) validates the exact contiguous revision slice against endpoint IDs, lengths, order and times. Integrals and the three profile diagnostics can request a subset. The server checks native coverage and rejects any finite integral or uncertainty with fewer than two centers. In the browser `checkSearch` compares the response operation, velocity selection, polarization and units with the captured trace. For integrals it also checks the integration method and observation endpoints. Admitted and excluded indices must cover that exact slice once each. This remains a submitted-sample contract. The server validates identity and metadata without independently recalculating the supplied amplitudes. The original search and fold algorithms and snapshot cancellation rules remain in force.

## Numerical evidence

The analytical fixture has centers 0, 1, 2 and 3 km/s, amplitude 2 Jy and independent noise 1 Jy. AOV returned 2 Jy. Integration returned 6 Jy km/s with uncertainty √2.5 Jy km/s from weights 0.5, 1, 1 and 0.5. Other fixtures cover a negative constant, linear function, signed V, shifted and partial grids, zero through two centers, masked values, noise failure and REST/unit checks. A five-observation generated grid test selected 106, 127, 0, 115 and 94 centers. The collected time, value and error arrays equaled the Diagnostics plot exactly.

### Read-only Cep A validation

The initial 94-file smoke check was extended to all 1,868 FITS files in the local `109.871+2.114/m_band` directory. All testing used private copies. Selecting epochs 2–1,867 exercised both endpoints of a restricted range and retained 1,866 observations at UTC MJD 55008.70276620–61341.39334491. Two distinct 2048-channel grids contributed 983 and 883 epochs. Their velocity endpoints differ by about 0.00000047 km/s. The large grid shifts and differing counts were tested with generated fixtures.

Inspection of local Stokes I peaks motivated the two illustrative windows below. Their median local peak centers were −4.0762 and −2.4510 km/s. No authoritative X/Y identification is asserted. All files lacked a declared amplitude unit. Differences are in the native amplitude unit times km/s. No Jy assumption was made.

| Window (km/s) | Centers per epoch | Missing values across four polarizations | Maximum absolute difference vs Float64 quadrature | Maximum propagated uncertainty difference |
|---|---:|---:|---:|---:|
| −4.25 to −3.90 | 8 | 0 | 8.043 × 10⁻⁶ | 0 |
| −2.70 to −2.25 | 10 | 0 | 2.413 × 10⁻⁵ | 0 |
| −8 to +3 | 251 | 0 | 2.411 × 10⁻⁵ | 1.776 × 10⁻¹⁵ |

SALSA performs sample-pair additions in native precision. The independent Float64 comparison stayed within the tested rounding bounds. Diagnostics and collection CSV and TXT files agreed byte for byte. Parsed values and uncertainties matched the packet exactly. Firefox compared all three displayed I series against the collection ZIP. For the first window the weighted search evaluated 7,769 trials and folded all 1,866 selected epochs with identical input values, errors and IDs. Weighted and unweighted reruns with 12% relative calibration preserved the fluxes. The effective uncertainties agreed with `hypot(stored_error, 0.12 × flux)` within a relative tolerance of 2 × 10⁻¹⁵. Normalized weights agreed with inverse variance or equal weights within 10⁻¹³. This is a pipeline check, without a claim of astrophysical periodicity. The generated 12-epoch run selected 10 rows and folded 8 after one unavailable measurement and one exact duplicate. FITS hashes remained unchanged.

## Reproduction and tests

The initial implementation started at `9e1d33f`. The expanded coverage and validation checks started at `ef6edaf`, which includes that implementation. A pre-existing working-tree change sets the version to 0.5.3 while `uv.lock` still records 0.5.2. The locked command stopped before collection. The second command ran the installed environment without updating either file. SALSA was v0.3.1 at `aa7881d1240e77ecc4aa5c24d7c030733c04441c`.

```sh
uv run --offline --locked python -m pytest -q
uv run --offline --locked --no-sync python -m pytest -q
.venv/bin/python -m pytest -q tests/test_integral_collection.py
../even_playground/.venv/bin/node --test tests/*.test.cjs
for f in tests/*.test.cjs; do ../even_playground/.venv/bin/node --test --test-isolation=none "$f"; done
.venv/bin/python -u tests/browser_smoke.py
.venv/bin/python -u tests/browser_flags.py
.venv/bin/python -u tests/browser_native_grids.py
.venv/bin/python -u tests/browser_periodicity.py
.venv/bin/python -u tests/browser_amplitude_units.py --root ~/metvar_archive/fits_sources
```

The Node executable above was locally available. A standard Node installation can run the same tests. The default Firefox periodicity run generates test FITS. For the optional genuine monitoring check use a private copy.

```sh
work=$(mktemp -d)
mkdir "$work/cep"
.venv/bin/python - "$work/cep" <<'PYTHON'
from pathlib import Path
from shutil import copyfile
import sys
base = Path.home() / "metvar_archive/fits_sources/109.871+2.114/m_band"
for path in sorted(base.glob("*.fits")):
    copyfile(path, Path(sys.argv[1]) / path.name)
PYTHON
.venv/bin/python -u tests/verify_integral_series.py "$work/cep"
.venv/bin/python -u tests/browser_periodicity.py --observations "$work/cep"
```

A changing archive may yield different members. The tests use isolated loopback sessions. An independent water-line fixture checked three separate integral axes from one collection with K, incomplete and undeclared units. Firefox also checked the UID-based removal of an active integrated source, the return to a zoomed amplitude group and a delayed response released during replacement. The modal blocks ordinary clicks outside it, so active-analysis deletion uses the real controls programmatically.

The editable environment showed 584 passes on the original baseline, 590 at `ef6edaf` and 591 after the extra coverage regression, with the same four failures. `test_installed_package` finds the old `src/rt4_simple_fits_viewer` bytecode directory as an importable namespace. The editable distribution also reports 0.5.2. The uv Python 3.13.13 interpreter lacks pidfd support for `test_managed_root_only`, `test_managed_lifecycle` and `test_managed_automatic_refresh`. The 21 Node tests and all listed Firefox runs passed. The following wheel checks use system Python 3.13 with the existing dependency directory and avoid both environment problems.

```sh
uv build --offline --wheel -o "$work/wheel"
for installer in pip uv
do
    /usr/bin/python3.13 -m venv --without-pip "$work/$installer"
    echo "$PWD/.venv/lib/python3.13/site-packages" > "$work/$installer/lib/python3.13/site-packages/locked.pth"
done
pip --python "$work/pip/bin/python" install --no-index --no-deps --force-reinstall "$work"/wheel/*.whl
uv pip install --offline --python "$work/uv/bin/python" --no-deps --reinstall "$work"/wheel/*.whl
for installer in pip uv
do
    "$work/$installer/bin/python" -m pytest -q tests/test_installation.py tests/test_periodicity.py tests/test_analysis.py tests/test_viewer.py tests/test_integral_collection.py
done
"$work/uv/bin/python" -m pytest -q
```

Both installations passed the 47 focused tests. The uv wheel passed all 595 Python tests on system Python 3.13.18. The runtime scripts matched their source files byte for byte. No packages were upgraded.

## Manual acceptance

- [ ] Collect a single velocity, an AOV and two integrals. Give one integral the AOV bounds and restrict its epochs.
- [ ] Switch **Plot**, zoom, hide a curve and reset. Confirm that the axis unit follows the observable and the integral errors fit.
- [ ] Compare an integral against **Integrate velocity** with identical bounds and polarization. Export all and inspect the separate tables.
- [ ] Analyze a restricted integral. Check its excluded rows, phase samples and ZIP provenance.
- [ ] Mark hidden and active traces for removal. Check that survivors retain their data, analysis requires a fresh selection and dataset replacement clears the collection.

The historical counts above precede the [RT4-014 input calibration](rt4-014.md).
