# RT4SV++ Online Stage 2 workspace layout

Dynamic Spectrum, Single Spectrum, Light Curve and Diagnostics use a compact left rail. Up and Down move between views when the rail has focus. The existing map shortcuts still select epochs and channels when the Dynamic Spectrum has focus. At narrow widths the rail uses icons with accessible text labels. This follows the west-side navigation in Desktop 2.20. [Desktop navigation](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/vbox_main.cpp)

**Choose observation…** opens a scrollable picker whose entries show the observation ordinal, filename and UTC time. It selects by the existing revision-scoped observation ID. Files observed at the same MJD remain separately selectable. Choosing an epoch without coverage keeps the requested velocity, reports the lack of coverage and leaves the epoch's spectrum and metadata available. **Properties…** opens the selected observation's existing metadata table over the current plot. Close or Escape returns focus to the button. Selected cells and text ranges can still be copied. [Desktop Properties popup](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/contentviewer.cpp)

**Manage traces…** opens the same popup in Single Spectrum and Light Curve. The popup shows the current workspace's collected traces with their plot colors. Select a row to emphasize that trace. Use its separate **Visible** checkbox to hide or restore it. Both workspaces retain their own selection, visibility and camera. **Remove Last**, **Clear** and **Show legend** remain in the toolbar. Scientific exports still include all collected observations or velocities, including hidden traces. [Desktop spectrum traces and export](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/single_spec_widget.cpp) · [Desktop light-curve visibility](https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/light_curve_widget.cpp)

The welcome and replacement loaders display a hint to drag and drop FITS files if the system file chooser refuses a large selection.

## Browser verification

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
