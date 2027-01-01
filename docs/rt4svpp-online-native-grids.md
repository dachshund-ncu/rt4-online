# Native time and velocity coordinates in RT4SV++ Online

The Dynamic Spectrum uses UTC MJD and each observation’s pinned SALSA radio velocity grid. A single upload can contain supported observations with different channel spacings, bounds and counts. Use **Choose observation…** to select any input, including a second observation at the same MJD or an observation with no coverage at the current velocity.

## Mixed rest frequencies

Load the FITS files together or choose the transition in Archive. Check the original OBJECT labels under **Object filter** before combining aliases. For example, 12 178 594 730 and 12 178 595 000 Hz both identify CH3OH 12178 under the default policy, even if an old file says CH3OH 6668. You can keep both epochs. No header edit, REST correction or resampling is needed.

The status bar shows the line, number of active REST settings and frequency span. The velocity equivalent uses the speed of light times the span divided by the highest REST. The 270 Hz example gives about 6.65 m/s. This only describes the scale of the metadata difference. It gives no measurement of line motion. **Flags** lists individual Hz values. **Observation Properties** shows the recorded cards, identification and axis policy. Reapplying flags updates the summary.

* Select a physical velocity for a light curve. Missing coverage leaves a gap. Use **Add flux & profile curves…** for integration, centroid, FWHM and peak velocity on each native axis. A partially covered window uses the available centers. Inspect the exported bounds and sample counts before comparing measurements.
* **Average epochs** and **Integrate reference channels** need compatible grids. Select a compatible epoch range or use **Integrate velocity** for a physical integral. A failed operation leaves the native plots available.
* Physical light curve, integral, profile and folded-curve tables include `rest_frequency_hz` per observation. Read columns by name. The original Desktop spectrum table format is unchanged.

## Map and selection

The viewer requests RT4B with `transport=circular`. Each packed row carries native velocity centers and LHC and RHC amplitudes. The browser derives I and V on demand. [Packet and precision details](rt4-050-051.md) Each row has a channel count and an observation ID. The browser computes edges from adjacent native center midpoints and half a native spacing at the ends. Both outer edges are included. An internal midpoint belongs to the higher-velocity channel. A map click chooses that bin and passes its center as the requested velocity. The overview and hit testing use the first observation in stable input order at each exact MJD. All observations still have separate IDs, spectra and light-curve rows at their real MJD.

The map uses the same time-cell cutoffs as Desktop 2.20. With the default **Mask gaps > 30 d** setting, adjacent distinct epochs at `left` and `right` more than 30 days apart end and start at `left + 15 d` and `right − 15 d`, limited to their original midpoint cells. The intervening open band is blank and unpickable. The time axis and other cell edges stay physical. Turning the mask off restores the original time cells. A missing velocity bin is also blank and unpickable. The map uses Canvas 2D for separate native axes and duplicate epochs, with the existing tiled WebGL2 renderer available for exactly equal grids at distinct epochs. The Canvas bitmap is in viewport pixels and both renderers use native sample lookup.

The gap policy is confined to the Dynamic Spectrum. Connected light curves break at an unavailable sample and can connect two consecutive valid samples across a long cadence gap. Axis coordinates, scientific selection, integrations and downloaded rows contain the actual epochs. [Native renderer](../src/rt4_online/static/scripts/dynamic_plot.js) · [Temporal coverage](../src/rt4_online/static/scripts/plot_geometry.js) · [Desktop 2.20 cutoffs](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/temporal_coverage.h)

## Analysis and downloads

Choose the [time range](rt4-126.md) when adding or exporting a curve. The linked preview still spans the dataset. Current viewport uses the time cells above, including the active gap mask. A custom UTC MJD range uses the original timestamps. Each export from the collection uses its saved selection.

The linked curve and collected single-velocity traces use the same midpoint rule on each native axis. The browser extracts covered bins from the loaded map. The server supplies a compact circular series while the map is loading or if it is unavailable. An uncovered row has its observation ID and UTC MJD, with unavailable channel, sampled velocity, amplitude and uncertainty. A covered row uses the native amplitude and SALSA FITS edge-window uncertainty for each polarization. The linked spectrum marks that observation’s actual sampled center. Downloads use the same calculation as the displayed curve and include the requested and actual native velocity, one-based local channel, units, noise provenance and observation ID. CSV and tab-separated TXT preserve enough digits to recover the plotted numeric values.

In **Dynamic Spectrum**, open **Average over velocity…** and set **From** and **To** in km/s. The bounds include their endpoint centers. The defaults use the current observation’s covered channel and its immediate neighbors, giving three channels in the interior and two at an edge. Both fields start empty when the selected observation has no coverage at the current velocity. **Export…** opens the standard download options and leaves the Light Curve collection unchanged. **Add to Light Curve** collects the interval trace for the current polarization and leaves Dynamic Spectrum active.

Each epoch uses the arithmetic mean of the SALSA samples inside the same physical interval. The result retains the amplitude unit and the per-observation RMS from Desktop windows at native width. An epoch with no matching centers has a count of zero and unavailable sampled bounds, amplitude and RMS. TXT and CSV record the requested bounds, sampled bounds and count for every epoch. A collection can export several intervals and single-velocity curves together. [Desktop interval average](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/averovervelocity.cpp)

Firefox verified the three-channel default, the two-channel edge default and blank fields for an uncovered selection using the mixed-grid fixture below. Direct export from Dynamic Spectrum left the collection unchanged. Adding the same edited interval kept Dynamic Spectrum active and made no download request. Its table in the later Light Curve ZIP was byte-identical to the direct CSV. Plotted Stokes I and RMS agreed with the CSV and with direct native-sample means and per-observation RMS. [Browser verification](../tests/browser_native_grids.py)

**Add flux & profile curves…** collects an integral by default. Choose any combination of flux, centroid, FWHM and peak velocity for the same editable velocity and epoch bounds. Each curve retains the chosen polarization. Repeat for other windows and switch the **Plot** selector in Light Curve to compare like quantities. [Integrated light curve guide](rt4-044-integrated-light-curves.md)

**Integrate velocity** takes the epoch and velocity bounds set from the Dynamic Spectrum’s **Analysis bounds** menu or L/P and D/G. The default span includes all native centers. Each row includes exactly the centers `lower ≤ center ≤ upper`. The server records the first and last included centers and count, with an unavailable integral and uncertainty when fewer than two centers are included. SALSA computes the trapezoidal sum on the native axis. Online propagates independent desktop-window sample noise through the trapezoid weights. Exports include the interval rule, requested bounds, sampled span, count, UTC MJD, unit and uncertainty policy. **Integrate reference channels** keeps SALSA’s original exclusive one-based bounds, and **Average epochs** keeps its common-channel calculation. Both still require compatible shared grids. Existing dense and reference-channel API clients retain their original response and export formats. The viewer requests the packed map and covered-bin curve with `layout=native`, and selects physical integration with `velocity_min` and `velocity_max`. [Server selection](../src/rt4_online/api/services.py) · [Integration](../src/rt4_online/api/analysis.py) · [Exports](../src/rt4_online/api/exports.py)

Joint analysis requires one verified transition, consistent REST cards and polarization grids within each observation, compatible amplitude units and a common velocity frame. [Historical unit compatibility](archive-amplitude-unit-audit-a3-2.md) allows a missing unit on either hand or an entire observation alongside one consistent declared unit. The viewer reports incomplete coverage and leaves the common unit unspecified. Native exports label each row individually. Contradictory declarations and incompatible explicit frames block joint science. Separately readable FITS remain accessible through **Choose observation…**. Full-band products use SALSA’s `rt4-full-band-v2` convention with BW/N and zero-based reference index floor(N/2) on the increasing velocity axis. Each epoch keeps its own REST. The [earlier endpoint comparison](rt4svpp-online-2.20-pilot-audit.md#scientific-comparisons) predates this convention.

## Large selection and monitoring follow-up

The original series and affected laptop were unavailable in this session. The original expected count, `change` event, `FileList` count, admitted count and rejected filename remain unverified. The following reproduction used the normal loopback `rt4fv` launcher on a Fedora 44 desktop with an Intel Core i5-11400F and KDE Plasma 6.8.4 on Wayland. The headed probes used Firefox 162.0 under XWayland, `xdg-desktop-portal-kde` 6.8.4, KDE Frameworks KIO 6.33.0, Qt 6.11.3 and GTK 3.24.52.

### Native picker reproduction

In **Choose files…**, enter a folder with 1,025 disposable FITS copies named `monitoring-probe-native-selection-0000.fits` through `monitoring-probe-native-selection-1024.fits`. Focus the KDE file list, press Ctrl+A once, then press **Open**. With the list sorted by descending filename, the chooser's **Name** field ends in `"monitoring-pro` where `"monitoring-probe-native-selection-0312.fits"` should start. The quoted list would be 47,149 characters. The break exactly matches the default 32,767-character Qt line edit limit. The modal title was **Cannot open file**. Its message was `The file "<test directory>/monitoring-pro" could not be found`, with the full temporary path in place of `<test directory>`. [Qt line edit limit](https://doc.qt.io/qt-6/qlineedit.html#maxLength-prop) · [KDE report 490327](https://bugs.kde.org/show_bug.cgi?id=490327)

| Native chooser | Expected FITS files | Input `change` | `FileList` count | Posted parts | Admitted observations |
| --- | ---: | --- | ---: | ---: | ---: |
| KDE portal | 1,025 | None | Unavailable | 0 | 0 |
| Firefox GTK | 1,025 | One trusted event | 1,025 | 1,025 | 1,025 |

The verified workaround is to use Firefox's GTK file chooser. In a separate Firefox profile, `widget.use-xdg-desktop-portal.file-picker=0` affects the file chooser only. The KDE reproduction used `1` in its own disposable profile. With GTK, one Ctrl+A and **Open** delivered the full set of basenames, and **Load Dataset** returned HTTP 200. The observation list included `monitoring-probe-native-selection-0312.fits`, whose name KDE had truncated. The test made no system or regular-profile settings changes.

The failure occurs before the browser delivers any files. The viewer already retains the selected `File` objects and appends them directly to multipart data. The server applies its resource checks and validates the resulting candidate dataset before publishing its revision. [Browser upload](../src/rt4_online/static/scripts/loading.js) · [Server admission](../src/rt4_online/main/routes.py)

### Genuine Cep A observations

The five bundled, unmodified Cep A FITS observations loaded through the native GTK chooser and the normal `rt4fv` launcher. One Ctrl+A and **Open** produced one trusted `change` event with five files. The browser posted five files and the server admitted five observations. Pointer-wheel zoom and middle-button pan moved both axes. A map click requested `6.72918774532276 km/s`, and selecting each of the five observations in the list retained that request. The linked spectrum marker, light-curve marker and CSV agreed with an independent read of the FITS files using the pinned SALSA revision `f4bac30279d120b29acb9d840cd32f215eccd5a5`. The CSV had five observation IDs, with exact native centers, amplitudes and uncertainties for all four polarizations.

| FITS file | UTC MJD | Native channel | Sampled radio velocity (km/s) | Stokes I (native amplitude) |
| --- | ---: | ---: | ---: | ---: |
| `cepa_58739554_AVR.fits` | 58739.55372685185 | 1246 | 6.72918774532276 | −0.051100000739097595 |
| `cepa_5934189_AVR.fits` | 59341.88960648148 | 1246 | 6.72918774532276 | −0.07275000214576721 |
| `cepa_59386675_AVR.fits` | 59386.675474537034 | 1246 | 6.72918774532276 | −0.08499999344348907 |
| `cepa_5965361.fits` | 59653.60543981481 | 1246 | 6.729187847436996 | 0.4141599237918854 |
| `cepa_59701919.fits` | 59701.91431712963 | 1246 | 6.729187847436996 | 0.05936791002750397 |

These observations have two numerically distinct 2,048-channel grids. All five covered the plotted request and used channel 1246. Two direct requests to the same revision compared the native light-curve packet with its CSV export. At `6.7511498794696285 km/s`, the first three epochs used channel 1247 and the last two used 1246. At `−47.97836116973809 km/s`, all five epochs remained present. The first three had unavailable channels, velocities, amplitudes and uncertainties. The last two covered channel 1, where the edge mask makes the amplitudes unavailable.

No genuine series with differing channels or uncovered epochs at a selectable map center was available. The derived-fixture results below cover those browser interactions. All 86 Python tests passed in the locked environment.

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
- **PASS — application and SSDDR regressions.** The 86 Python tests passed, including frame/transition/unit guards, exact midpoint and outer velocity edges, a one-center integral, and session ownership. The existing frozen SSDDR `g111p25` forced ON/OFF stress case (FS acquisition) gave exact spectra, masks, readback velocity and time, with the previously documented `DOPP_VSU` two-ULP difference and producer version difference. [Frozen regression](ssddr-online.md#verification)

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
