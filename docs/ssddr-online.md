# SSDDR Online and Desktop 1.40

Run the standalone reducer and open `http://127.0.0.1:5001/`. The command also installs with pip. The spectral viewer still starts with `uv run rt4fv` or `python run.py`.

```sh
uv sync --locked
uv run --locked ssddr-online
```

Open one complete RT4 RAW `.tar.bz2` archive. Select the recorded observing mode, **Frequency-switch** or **On-off**, then choose **Start reduction**. The RAW reader takes the mode from the caller. For instance-wide BBC defaults use `uv run --locked ssddr-online --bbcs 3 2` or `create_app(config={"SSDDR_BBC_DEFAULTS": (3, 2)})`. Slots are listed LHC first. The built-in defaults are 3 and 4. An unavailable or incompatible default requires an explicit selection. Use **Advanced → BBC for LHC/RHC** to override it for this observation.

## Manual workflow

The reference is SSDDR Desktop `v1.40` at `8d977c7a6bdda296189aa783262b388b8150d93e`. The implementation started on `main` at `f5447ecba4e62195e5efae220d5dd5f1e51d5108` with the earlier online reducer in the working tree. The tagged Desktop application ran with the SALSA revision declared in its own project metadata, `f68ea4c5e3d05420b35ca39b388b2f452aa71cfb`. Online uses SALSA `0.2.2` at `f4bac30279d120b29acb9d840cd32f215eccd5a5`.

| View | State and transitions |
| --- | --- |
| Observation workspace | The archive, mode, BBC defaults, and a prepared observation identify one live reduction. **Start reduction** opens LHC scan selection. **Back to workspace** and **Resume reduction** keep that state available until expiry or replacement. |
| Scan selection | Inspect the full difference, fit detail, residual, running stack, Tsys and amplitude together. The scan counter and arrows revisit pairs, while **Advanced → Inspect pair members** shows native ON and OFF or the two frequency-switch scans. **Fit polynomial mode** and **Remove channels** accept two plotted bounds or a drag. **Interval bounds…** allows precise edits. **Perform Polyfit** and **Perform Removal** update the SALSA previews. Scan bounds select one-based inclusive channel centers. |
| Running stack | **Add to stack** and **Discard from stack** advance the active scan. **Remove from stack** revises the current accepted scan. Undecided scans stay outside the stack. Membership and acceptance order are tracked independently for each polarization. Refitting or removing channels on an accepted scan takes it out of the stack until it is added again. |
| Polarization summary | **Finish LHC/RHC** opens the current stack. Plot edits use radio LSR velocity in km/s. Fit and removal act on the working spectrum in Desktop order. Toggle the samples used in the fit, fitted polynomial, or applied channel removals from the legend. **Abandon changes** restores the stack with its selected calibration. Use a manual Jy/K coefficient, import the paired M- or X-band calibration tables with **Advanced → Load caltabs manually…**, or keep antenna temperature in K. The calibration plot marks the observation epoch. Confirm LHC to open RHC. |
| Revisit | Use **Return to scan edit** or the polarization actions to modify earlier decisions. Changing a stack clears its dependent summary edits and confirmation. It preserves the same BBC, calibration and peer polarization. Changing a BBC clears scientific settings dependent on that converter. |
| Final spectra | The confirmed spectra show I, V, LHC and RHC. FITS requires both confirmations and a common amplitude unit. For different BBC grids of compatible channel count, Desktop’s channel-index combination requires explicit acknowledgment. Individual spectra retain their native velocity axes. **Prepare FITS** writes the product and **Download FITS** opens the browser download. A change to the export inputs removes the previous link and revokes it on the server. |

Use the wheel to zoom, **Zoom** or a secondary-button drag to pan, and **Set default range** to reset the summary. Scan overview and fit detail share their horizontal viewport. Scan selection overlays follow the selected bounds. **Advanced → Save scans to json** exports prepared scan samples with the active edits. The online reducer leaves missing samples as JSON `null` in that export.

SALSA prepares the paired RAW samples and native grids, evaluates fits and channel interpolation, folds frequency-switch residuals, stacks accepted scans, evaluates calibration and writes FITS. The browser handles drawing and interaction. One signed browser session owns each prepared observation. The server keeps up to four workspaces for 15 minutes, with a 24 MiB workspace limit. The RAW archive limit is 16 MiB compressed, 64 MiB expanded, 1 MiB per tar member, 256 tar headers and 128 RAW scans. RAW preparation uses a separate subprocess. Subsequent jobs reuse a worker with SALSA already imported. One scientific job runs at a time with a three-minute timeout. A completed worker publishes only against its original observation and revision. Successful FITS downloads are limited to 1 MiB each, with up to eight retained for 15 minutes. Calibration table imports are scoped to the current observation and limited to 64 KiB per table.

## Parity checklist

| Status | Desktop 1.40 comparison |
| --- | --- |
| Matched | Manual frequency switching and ON–OFF, BBC selection, scan and stack review, continuum and channel operations, uncalibrated/manual/table calibration paths, polarization confirmation and final FITS. The browser revisits accepted scans in the same live observation and revokes superseded exports. |
| Platform adaptation | Browser file selection and downloads replace filesystem dialogs. The CSS and Canvas renderer use the Desktop layout, assets and color roles. The captures show browser font and plot tick/grid differences. The browser also offers a precision interval editor and a native-pair inspection dialog. |
| Excluded | Automatic annotation, automatic accept/reject, unattended reduction, model bundle management for those operations, and Desktop session JSON import. Frozen capture data is used offline by regression tests. |
| Blocked | No missing pinned SALSA operation blocked the two verified modes. Desktop’s persistent multi-archive queue, output records, calibration download/cache and Qt plot menus are still absent. The web retains one observation per browser session and accepts local table files. Numerical parity covers the recorded manual sequences and does not establish parity for every BBC combination or calibration table. |

### Desktop and Firefox at 1366 × 820

| Manual step | Desktop 1.40 | Firefox |
| --- | --- | --- |
| Open `g30p398` | [Workspace](ssddr-parity/desktop-workspace.png) | [Workspace](ssddr-parity/web-frequency-switch-workspace.png) |
| Inspect the initial pair | [Scan](ssddr-parity/desktop-scan.png) | [Scan](ssddr-parity/web-frequency-switch-scan.png) |
| Select continuum intervals | [Selection](ssddr-parity/desktop-selection.png) | [Selection](ssddr-parity/web-frequency-switch-selection.png) |
| Add and inspect the next scan beside the stack | [Running stack](ssddr-parity/desktop-stack.png) | [Running stack](ssddr-parity/web-frequency-switch-stack.png) |
| Open the LHC summary | [Summary](ssddr-parity/desktop-summary.png) | [Summary](ssddr-parity/web-frequency-switch-summary.png) |
| Inspect the calibrated spectrum | [Calibration](ssddr-parity/desktop-calibrated.png) | [Calibration](ssddr-parity/web-frequency-switch-calibrated.png) |
| Review both polarizations | [Final spectra](ssddr-parity/desktop-final.png) | [Final spectra](ssddr-parity/web-frequency-switch-final.png) |

## Verification

The Firefox test starts the original `rt4fv`, rejects an invalid archive, checks the configured BBCs and an RHC override, zooms and pans, selects a continuum interval on the plot, edits a channel range, and exports FITS using only RAW and the manual workspace. It then changes LHC stack membership, verifies the recalculated stack with the active scan beside it, confirms and exports again. RHC samples remain exact, LHC changes, and the previous download yields HTTP 404. The test reopens the products and verifies the scan JSON and table calibration controls. SALSA assigns a new observation identifier on every preparation, so the comparator checks each pair's order, RAW member names and UTC timestamps across the two runs.

On genuine `g30p398_20160517` (frequency switching) and `g111p25_20170205` (ON–OFF), the browser FITS matched independent Desktop 1.40 reductions with the same manual settings and astronomy inputs. The HDU and column structures, units, science headers, spectra, masks, readback I/V/LHC/RHC and velocity grid, UTC timestamp and MJD matched exactly. Only `VERSION` differed. The frozen `g111p25_20170318` ON–OFF regression also passed with exact samples, masks and readback axes, the normal `VERSION` difference and a two-ULP difference in `DOPP_VSU`. All 67 Python tests and the local wheel checks with pip and uv passed.

To reproduce, extract both exact reference revisions inside this repository. `--desktop-python` can point at a Desktop-compatible Python if its checkout has no `.venv`. The FITS comparator uses the web's locked Python libraries for both runs and injects each run’s corresponding SALSA source. It uses the IERS and leap-second snapshots from the reference fixture manifest and checks the supplied DE430 digest.

```sh
mkdir -p .venv/ssddr-parity/{desktop,desktop-salsa,temp}
git -C ../simpleSingleDishDataReductor archive v1.40 | tar -xf - -C .venv/ssddr-parity/desktop
git -C ../ncu-salsa-rt4 archive f68ea4c5e3d05420b35ca39b388b2f452aa71cfb ncu_salsa_rt4 \
  | tar -xf - -C .venv/ssddr-parity/desktop-salsa
uv lock --check
uv run --locked python -m pytest -q
export TMPDIR="$PWD/.venv/ssddr-parity/temp"
uv run --locked python tests/browser_ssddr.py --mode frequency-switch --de430 /path/to/de430.bsp \
  --desktop-source .venv/ssddr-parity/desktop --desktop-salsa .venv/ssddr-parity/desktop-salsa
uv run --locked python tests/browser_ssddr.py --mode on-off --de430 /path/to/de430.bsp \
  --desktop-source .venv/ssddr-parity/desktop --desktop-salsa .venv/ssddr-parity/desktop-salsa
uv build --wheel --out-dir .venv/ssddr-parity/wheel
```

Add `--screenshots docs/ssddr-parity` to capture Firefox. For Desktop, run `tests/capture_ssddr_desktop.py` with the tagged Desktop and its SALSA on `PYTHONPATH`, using the Desktop PyQt environment. Set `QT_QPA_PLATFORM=offscreen` for headless capture. Pass `--archive` with the same genuine RAW path, `--astronomy` with the local snapshots below, `--de430`, `--scratch` inside this repository and `--screenshots docs/ssddr-parity`. The Desktop script captures the actual Qt views and uses their manual controls with the same numerical settings as the browser run.

### Scan-review latency and Desktop 1.40

The loopback benchmark used Firefox 162, Waitress and the genuine 15-pair frequency-switch observation `g30p398_20160517` with BBCs 3 and 2. Each row has 20 warm repeats on the same local i5-11400F. The before tree was `49a4dc2`. Timings in milliseconds are median / p95. Feedback is an in-browser paint check after the click, drag movement or wheel event. For stack decisions this checks the updating feedback. The current-result check waits for the selected spectrum and any required stack, then allows a frame for painting. Both checks are quantized by the browser's frame cadence. The three local plot interactions leave the scientific selection unchanged.

| Action | Feedback before | Feedback after | Current result before | Current result after | Requests and response body |
| --- | ---: | ---: | ---: | ---: | --- |
| Previous scan | 33 / 34 | 33 / 34 | 767 / 771 | 50 / 50 | 1, 859 kB → 0 |
| Next scan | 33 / 35 | 33 / 34 | 767 / 783 | 50 / 51 | 1, 858 kB → 0 |
| Switch to RHC | 33 / 34 | 33 / 34 | 766 / 768 | 50 / 51 | 1, 727 kB → 0 |
| Switch to LHC | 33 / 34 | 34 / 34 | 767 / 768 | 50 / 51 | 1, 836 kB → 0 |
| Accept and advance | 33 / 34 | 33 / 34 | 1,517 / 1,585 | 50 / 51 | 2, 1,695 kB → 1, 88 kB |
| Remove an accepted scan | 33 / 34 | 33 / 35 | 783 / 883 | 50 / 51 | 2, 843 kB → 1, 87 kB |
| Drag an interval | 33 / 34 | 30 / 32 | — | — | 0 → 0 |
| Wheel zoom | 33 / 34 | 31 / 32 | — | — | 0 → 0 |
| Pan | 33 / 34 | 31 / 32 | — | — | 0 → 0 |

The baseline view subprocess took 715 / 765 ms. Separate probes on this prepared observation measured about 510 ms for imports, 19 ms for snapshot processing and serialization, 1.8 ms for the SALSA fit, and 0.04 ms for stacking. The reused process took 3.4 / 5.9 ms across the final run, with a single initial launch of 534 ms. For Next, total synchronous Canvas drawing fell from 17 / 18 to 5 / 6 ms and response body consumption and JSON parsing fell from 6 / 7 ms to zero. Drag drawing fell from 7 / 9 to 2 / 3 ms. Zoom, pan and drag use the browser's frame scheduler.

Scan traces and stacks have independent cache keys based on the inputs that affect their samples. A warm revisit uses the browser's copy. A cold selection uses the prepared snapshot and requests only the missing plot data. Pair members load when inspection opens. During a cold burst, the browser allows one active preview and follows it with the latest selection still missing data. In a separate eight-click burst, the baseline issued 14 requests, including 12 HTTP 409 busy replies, and painted the last selection 1,504 ms after its click. The patched viewer issued five successful requests and painted it after 74 ms. A Firefox regression also holds an obsolete scan response and a stack mutation response to verify that the browser presents the current selection while the superseded data is pending.

Desktop 1.40's manual scan traces use cyan for samples inside the fit and gray outside it in the dark theme, including undecided, accepted and rejected scans. The diagnostic amplitude points use blue, green and coral for those respective decisions. The default dark-theme screenshots compare the same scan and explicit continuum fit at 1366 × 820 logical pixels and at device scales 1 and 1.5. The plot bounds use Desktop green and orange dashes with a two-device-pixel stroke and 10 pixels on, 2 off. The cursor and active diagnostic markers use solid strokes. Firefox verified actual trace and marker pixels, fit and removal dragging, the full **Fit polynomial mode** and **Set cal coeff manually** labels at both scales, and native pair inspection. The frozen FITS regression and both genuine-observation comparisons in the previous section passed with the patched application.

Use the existing Desktop capture command with `--scan-review` and `QT_SCALE_FACTOR=1` or `1.5`. For the corresponding Firefox captures, add `--scan-review-only --scale 1` or `--scale 1.5` to the frequency-switch browser command.

### Local astronomy resources

SALSA offline initialization uses local IERS A, IERS B, leap seconds, and JPL DE430. Use `uv run --locked ssddr-online --astronomy-dir /path/to/astronomy` to point at `finals2000A.all`, `eopc04.1962-now`, `bundled-eopc04.1962-now` for the UT1 merge, `Leap_Second.dat` and `de430.bsp`. To populate an empty Astropy cache on an internet-connected instance, run the following under the account that will serve the reducer.

```sh
uv run --locked python - <<'PY'
from astropy.coordinates import solar_system_ephemeris
from astropy.utils import data, iers

for url in (iers.conf.iers_auto_url, iers.IERS_B_URL, iers.conf.iers_leap_second_auto_url):
    data.download_file(url, cache=True)
with solar_system_ephemeris.set('de430'):
    pass
PY
```
