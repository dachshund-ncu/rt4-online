# RT4SV++ Online Stage 2 workspace layout

See the [current controls and measurements](rt4-119.md) for the rotation layout, range resets and phase expansion. **Curve tools…** groups Show legend, Remove Last and Clear. In Light Curve, click a numbered legend entry to select the analysis source directly.

Dynamic Spectrum, Single Spectrum, Light Curve and Diagnostics use a compact left rail. Up and Down move between views when the rail has focus. The existing map shortcuts still select epochs and channels when the Dynamic Spectrum has focus. At narrow widths the rail uses icons with accessible text labels. This follows the west-side navigation in Desktop 2.20. [Desktop navigation](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/vbox_main.cpp)

**Choose observation…** opens a scrollable picker whose entries show the observation ordinal, filename and UTC time. It selects by the existing revision-scoped observation ID. Files observed at the same MJD remain separately selectable. Choosing an epoch without coverage keeps the requested velocity, reports the lack of coverage and leaves the epoch's spectrum and metadata available. **Properties…** opens the selected observation's existing metadata table over the current plot. Close or Escape returns focus to the button. Selected cells and text ranges can still be copied. [Desktop Properties popup](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/contentviewer.cpp)

**Manage traces…** opens the same popup in Single Spectrum and Light Curve. The popup shows the current workspace's collected traces with their plot colors. Select a row to emphasize that trace. Use its separate **Visible** checkbox to hide or restore it. Both workspaces retain their own selection, visibility and camera. **Remove Last**, **Clear** and **Show legend** remain in the toolbar. Scientific exports still include all collected observations or velocities, including hidden traces. [Desktop spectrum traces and export](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/single_spec_widget.cpp) · [Desktop light-curve visibility](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/light_curve_widget.cpp)

In Light Curve, **Plot** appears when more than one observable group is present. It switches the displayed traces and remembers each group’s manual zoom. **Manage traces…**, **Remove Last**, **Clear** and **Export all…** apply across groups. Choosing an active trace from another group also displays that group. [Integrated curves and units](rt4-044-integrated-light-curves.md)

The welcome and replacement loaders display a hint to drag and drop FITS files if the system file chooser refuses a large selection.

## Removing traces and setting the default range

Open **Manage traces…** in **Single Spectrum** or **Light Curve**. The round button beside a name makes that trace active. **Visible** controls plotting. Tick **Remove** on any combination of rows, including hidden ones. Use Tab and Space with a keyboard. These choices survive closing and reopening the popup. Uncheck a mark to cancel it.

**Remove selected** shows the marked count and is disabled at zero. It removes those entries from this workspace only. The popup stays open and focus moves to a surviving Remove checkbox or **Close**. If the active trace was removed, no trace is active until you choose another. Otherwise the same trace stays active. **Remove Last** ignores marks and **Clear** empties the collection. Original observations remain available in Dynamic Spectrum.

The other traces keep their order, IDs, colors and visibility. Hiding a trace leaves it in scientific exports. Removing it drops its contribution from subsequent exports. The existing export rules still combine identical scientific selections. Removing the periodicity target discards its analysis, and opening another trace starts a fresh snapshot.

Hiding, restoring or removing one trace keeps the current axes while any traces remain. Choose **Set default range** in the main toolbar or plot controls, or double-click the plot, to fit the visible curves. For example, hide a bright curve and reset to inspect a faint one. Showing the bright curve again leaves the faint curve's scale in place until the next reset.

The browser uses the complete local arrays, including samples outside the current zoom. The horizontal axis covers native velocity in km/s or UTC MJD, using only finite coordinate and amplitude pairs. The vertical axis uses finite amplitudes and includes the existing finite light-curve error bars. The usual 3.5% horizontal and 5% vertical padding and constant-range fallbacks apply. If no visible samples can be plotted, the axes stay in place and the status bar reports **No visible samples to fit.**

### Trace verification before RT4-012 and RT4-013

See the [current behavior and verification report](rt4-012-013-trace-management.md) for the updated tests.

All 303 Python tests and 17 Node tests across four files passed. Offline pip and uv installations of the wheel passed dependency checks and seeded FITS startup. The packaged template, scripts and stylesheet matched the working tree.

Headless Firefox 162.0 used the normal loopback `rt4fv --no-browser` launcher with the five bundled Cep A files, disposable mixed-grid fixtures and all 3,612 G107 FITS files. Both workspaces passed box zoom, visibility, all-hidden feedback, explicit resets, double-click, removal at each list position and removal of the final trace. Tests compared trace IDs, colors, selection, legend membership and the names and bytes of CSV files in ZIP downloads. Only explicit exports issued fetch requests during the trace checks. FITS checksums were unchanged.

The mixed-grid run checked velocity coverage after hiding a wider spectrum. Collected light curves in one real workspace share the dataset's time axis, so the different time spans were tested in Node. Node also exercised descending axes, hidden outliers, constant values and nonfinite samples. Epoch averaging used the compatible bundled dataset. A separate Firefox test used 12 disposable observations for periodicity, removed the analyzed velocity average and verified the former automatic neighbor selection without carrying over the fold or export. Browser acceptance covered Firefox only.

```sh
uv run --offline --locked python -m pytest -q -rs
node --test tests/*.test.cjs
uv run --offline --locked python tests/browser_native_grids.py
uv run --offline --locked python tests/browser_native_grids.py --g107 /home/michu/Pobrane/107.29+5.64/m_band/
uv run --offline --locked python tests/browser_periodicity.py
uv run --offline --locked python tests/browser_smoke.py
uv run --offline --locked python tests/browser_smoke.py --polish-only
uv run --offline --locked python tests/browser_renderer.py --ranges --duplicate-epochs
uv run --offline --locked python tests/browser_renderer.py --box-zoom
```

## Stage 2 browser verification

Plot sizes were measured in Firefox 162.0 at an exact 1366 × 820 content viewport, using the five bundled Cep A observations and the normal loopback `rt4fv` launcher. Measurements are CSS pixels for the plotting area between the axes.

| Dynamic Spectrum view | Before | Stage 2 | Change |
| --- | ---: | ---: | ---: |
| Dynamic Spectrum height | 449 | 487 | +38 |
| Linked Single Spectrum height | 177 | 196 | +19 |
| Linked Light Curve height | 177 | 196 | +19 |

At the same viewport, the mixed-grid browser fixture exercised the left rail by pointer and keyboard. The chooser selected each of two equal-MJD observations by ID and opened a third epoch with no coverage at the requested velocity. Properties showed the selected file and preserved its epoch, V polarization, linked markers and all three plot ranges through opening and dismissal. The flag-picker and clipboard regression also passed with Properties in the popup.

Firefox collected two spectra and two light curves. Selecting an individual trace kept both traces visible. Hiding it stopped drawing only that trace, survived a switch to the other view and back, and left both the current range and zoom defaults unchanged. Restoring it brought both traces back. Each workspace exported the same two CSV members with byte-identical contents before, during and after hiding. Native map selection, the uncovered light-curve row, native velocity integration and the shared-grid guards also passed. [Focused Firefox acceptance](../tests/browser_native_grids.py)

All 86 Python tests and both Node suites passed. Firefox smoke tests passed for welcome and replacement loading, drag and drop, theme changes, responsive layout, exports, clipboard and resource feedback. The duplicate-epoch pan and zoom regression passed. The application wheel served the final stylesheet and workspace assets after local installations with pip and uv.

```sh
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
uv run --locked python tests/browser_native_grids.py
uv run --locked python tests/browser_smoke.py
uv run --locked python tests/browser_smoke.py --polish-only
uv run --locked python tests/browser_renderer.py --ranges --duplicate-epochs
```
