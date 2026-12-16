# Native time and velocity coordinates in RT4SV++ Online

The Dynamic Spectrum uses UTC MJD and each observation’s pinned SALSA radio velocity grid. A single upload can contain supported observations with different channel spacings, bounds and counts. Use the observation list to select any input, including a second observation at the same MJD or an observation with no coverage at the current velocity.

## Map and selection

RT4B carries one packed row of centers and amplitudes per observation. Each row has a channel count and an observation ID. The browser computes edges from adjacent native center midpoints and half a native spacing at the ends. Both outer edges are included. An internal midpoint belongs to the higher-velocity channel. A map click chooses that bin and passes its center as the requested velocity. The overview and hit testing use the first observation in stable input order at each exact MJD. All observations still have separate IDs, spectra and light-curve rows at their real MJD.

The map uses the same time-cell cutoffs as Desktop 2.20. With the default **Mask gaps > 30 d** setting, adjacent distinct epochs at `left` and `right` more than 30 days apart end and start at `left + 15 d` and `right − 15 d`, limited to their original midpoint cells. The intervening open band is blank and unpickable. The time axis and other cell edges stay physical. Turning the mask off restores the original time cells. A missing velocity bin is also blank and unpickable. The map uses Canvas 2D for separate native axes and duplicate epochs, with the existing tiled WebGL2 renderer available for exactly equal grids at distinct epochs. The Canvas bitmap is in viewport pixels and both renderers use native sample lookup.

The gap policy is confined to the Dynamic Spectrum. Connected light curves break at an unavailable sample and can connect two consecutive valid samples across a long cadence gap. Axis coordinates, scientific selection, integrations and downloaded rows contain the actual epochs. [Native renderer](../src/rt4_simple_fits_viewer/static/scripts/dynamic_plot.js) · [Temporal coverage](../src/rt4_simple_fits_viewer/static/scripts/plot_geometry.js) · [Desktop 2.20 cutoffs](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/temporal_coverage.h)

## Analysis and downloads

The linked curve and the Light Curve workspace use the server’s covered-bin lookup on each native axis. An uncovered row has its observation ID and UTC MJD, with unavailable channel, sampled velocity, amplitude and uncertainty. A covered row uses the native amplitude and SALSA FITS edge-window uncertainty for each polarization. The linked spectrum marks that observation’s actual sampled center. Downloads use the same calculation as the displayed curve and include the requested and actual native velocity, one-based local channel, units, noise provenance and observation ID. CSV and tab-separated TXT preserve enough digits to recover the plotted numeric values.

**Integrate velocity** takes the epoch and velocity bounds set from the Dynamic Spectrum’s **Analysis bounds** menu or L/P and D/G. The default span includes all native centers. Each row includes exactly the centers `lower ≤ center ≤ upper`. The server records the first and last included centers and count, with an unavailable integral and uncertainty when fewer than two centers are included. SALSA computes the trapezoidal sum on the native axis. Online propagates independent desktop-window sample noise through the trapezoid weights. Exports include the interval rule, requested bounds, sampled span, count, UTC MJD, unit and uncertainty policy. **Integrate reference channels** keeps SALSA’s original exclusive one-based bounds, and **Average epochs** keeps its common-channel calculation. Both still require compatible shared grids. Existing dense and reference-channel API clients retain their original response and export formats. The viewer requests the packed map and covered-bin curve with `layout=native`, and selects physical integration with `velocity_min` and `velocity_max`. [Server selection](../src/rt4_simple_fits_viewer/api/services.py) · [Integration](../src/rt4_simple_fits_viewer/api/analysis.py) · [Exports](../src/rt4_simple_fits_viewer/api/exports.py)

Joint operations require compatible spectral transitions, rest frequencies, polarization grids within each observation, amplitude units and velocity frames. Historical files with jointly undeclared units remain supported and explicitly labeled. Conflicting units, partial unit declarations and incompatible explicit frames block joint science. Separately readable FITS remain accessible through the observation list. **Average channels (AOV)** remains disabled. SALSA derives velocities using both frequency endpoints of its grid. Desktop 2.20 uses bandwidth divided by channel count. The prior same-FITS Cep A comparison found a `0.04390272 km/s` difference at one endpoint. All results here use the pinned SALSA axes, including native centers used for integration. [Pilot audit and velocity comparison](rt4svpp-online-2.20-pilot-audit.md#scientific-comparisons) · [Desktop 2.20 velocity bins](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/velocity_grid.h)

## Local verification

Online started clean at `5c7c7972c3234782ab6f4c66e34c4216b97c3c3c` and was tested with this uncommitted implementation. Desktop was read at tag `2.20` (`5c4a3b8f91e8a17c22dbd86469270536a6723077`). The installed SALSA pin and clean scientific reference were `f4bac30279d120b29acb9d840cd32f215eccd5a5`. Browser tests used Firefox 162.0 on the local Intel Core i7-13650HX Fedora laptop with the normal loopback `rt4fv --no-browser --port PORT` launcher.

The test uploaded five disposable reduced FITS derived from `sample_data/cepa_58739554_AVR.fits` (SHA-256 `436d6a91772b0c163c29998b34db59feedc5748e35f220806c9b1973d4c75b8d`). It retained the recorded polarization samples in each shortened table, supplied both Jy declarations for the test, and varied observation date, table length, RT4 tracking velocity and bandwidth. These modifications are confined to the fixtures. The browser assertion used the real plot frames, pointer events, keyboard range controls and downloads.

| Observation | UTC MJD | Native channels | Local channel at −3.0000150105158054 km/s | Centers in the integration interval |
| --- | ---: | ---: | ---: | ---: |
| a-reference | 58849 | 801 | 401 | 106 |
| b-duplicate | 58849 | 875 | 384 | 127 |
| c-uncovered | 58878 | 765 | unavailable | 0 |
| d-return | 58908 | 701 | 419 | 115 |
| e-late | 58939 | 821 | 403 | 94 |

- **PASS — physical map, duplicate selection and time mask.** The 29- and 30-day midpoints were covered. Only the 31-day gap had a transparent band, from MJD 58923 to 58924, with covered endpoints. A click inside left the selection unchanged. Turning the mask off restored a hit at its midpoint. The map picked the first MJD 58849 observation, and the observation list selected the second with the same MJD and its own native sample. The packed map carried all 3,963 samples once.
- **PASS — light curve and export.** The first map hit, spectrum marker and light-curve sample agreed exactly. The duplicate’s linked spectrum and curve used its own channel. CSV kept all five IDs, including the uncovered row, and matched the plotted I samples and uncertainties and independent SALSA values across all four polarizations. The drawn line restarted after the uncovered sample and connected the two covered epochs 31 days apart.
- **PASS — physical integral and shared-channel guards.** The browser integrated inclusive centers from `−8.61956299054306` to `3.1814877675008604 km/s` and retained all five rows. It produced Stokes I `−0.5896647742, 0.1107531912, unavailable, −0.2185779202, −0.1465217629 Jy km/s`. An independent Float64 sum of the native trapezoids agreed within `1.78e-8 Jy km/s` across all returned polarizations, within the rounding bound of SALSA’s native-dtype sample-pair additions. The browser and CSV values agreed exactly. AOT and reference-channel integration refused the mixed grids.
- **PASS — existing compatible workflow.** A separate normal-launcher run on the five bundled Cep A observations passed AOT, RMS/Tsys, linked epoch selection, reference integration and TXT/ZIP downloads. The browser retained a newer integration when an older response arrived late. Before-and-after SHA-256 values matched for all five bundled and all five derived FITS. The existing Firefox smoke also passed uploads, validation, replacement, coordinated navigation, exports and low-resource handling.
- **PASS — renderer and packaging.** Exact-grid WebGL2 pixels, texture reuse, context restoration and Canvas fallback passed. Range and box zoom regressions passed, including range controls with equal MJDs. The built wheel served the native RT4B map and packaged script after independent offline installations with pip and uv.
- **PASS — application and SSDDR regressions.** The 86 Python tests passed, including frame/transition/unit guards, exact midpoint and outer velocity edges, a one-center integral, and session ownership. The existing frozen SSDDR `g111p25` ON–OFF case gave exact spectra, masks, readback velocity and time, with the previously documented `DOPP_VSU` two-ULP difference and producer version difference. [Frozen regression](ssddr-online.md#verification)

Run from the web repository with the locked environment and Firefox installed. The browser driver starts and stops both normal viewer instances and generates the disposable FITS under the selected temporary directory.

```sh
mkdir -p .venv/native-grid-test/temp .venv/native-grid-test/uv-cache
export TMPDIR="$PWD/.venv/native-grid-test/temp"
export XDG_CACHE_HOME="$PWD/.venv/native-grid-test"
export UV_CACHE_DIR="$PWD/.venv/native-grid-test/uv-cache"
export PYTHONDONTWRITEBYTECODE=1
uv run --locked --offline --no-sync python -m pytest -q -p no:cacheprovider
uv run --locked --offline --no-sync python tests/browser_native_grids.py
uv run --locked --offline --no-sync python tests/browser_smoke.py
uv run --locked --offline --no-sync python tests/browser_renderer.py
uv run --locked --offline --no-sync python tests/browser_renderer.py --ranges
uv run --locked --offline --no-sync python tests/browser_renderer.py --ranges --duplicate-epochs
uv run --locked --offline --no-sync python tests/browser_renderer.py --box-zoom
```

[Browser fixture and verification](../tests/browser_native_grids.py) · [Binary boundary and admission checks](../tests/test_binary.py) · [Compatible-grid browser regression](../tests/browser_analysis.py)
