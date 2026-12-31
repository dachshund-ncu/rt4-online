# RT4-116 · Manual reduction on G30.398

The targets below are simulated device-pixel budgets, including half of a 1920 × 1080 display and a short window. Each scale ran in a separate process on Linux. No physical monitor, window manager or live move between monitors was tested. Areas are in logical pixels squared. Compare within each row. The screenshots are application captures at 150% unless marked otherwise.

## Online geometry

At `633d382` the 32 rem minimum grid and the sidebar forced the page to grow. Under 921 CSS pixels the fixed plot rows stacked vertically. Under 591 the controls came first. The absolute interval editor opened at 34% of the sidebar height over the scan plot. The detail canvas could exist entirely below the fold.

The two-column sidebar stays 240 CSS pixels wide. Pair decisions sit above a local tool scroller. The editor occupies that column. The plots respond to the remaining space after the actual header and status lines. Scroll the plot region to reach auxiliary views. Below 591 CSS pixels plots come first and controls follow. The smallest viewports can still require vertical scrolling.

The table covers standalone headless Firefox with `layout.css.devPixelsPerPx` set per profile. WebDriver requested the target divided by scale plus the measured outer window decoration. The actual inner CSS viewport can differ because Firefox rounds geometry, changes chrome and enforces a minimum width. The last columns approximate unobscured detail canvas area with the editor open on two intervals. A three-pixel sampling grid counts hits on `#primary` via `elementFromPoint` inside the viewport at page scroll zero. This includes axes, excludes the old overlay and can differ slightly from exact rectangle area. The separate integrated test resizes the host and tests the actual embedded frame.

| Target | Scale | CSS before | CSS after | Visible before | Visible after |
|---|---|---|---|---:|---:|
| 2560 × 1440 | 100% | 2560 × 1440 | 2560 × 1440 | 460638 | 532665 |
| 1920 × 1080 | 100% | 1920 × 1080 | 1920 × 1080 | 197298 | 268182 |
| 1366 × 768 | 100% | 1366 × 768 | 1366 × 768 | 62127 | 111780 |
| 1280 × 720 | 100% | 1280 × 720 | 1280 × 720 | 49005 | 306180 |
| 960 × 1080 | 100% | 960 × 1080 | 960 × 1080 | 38880 | 333963 |
| 960 × 500 | 100% | 960 × 512 | 960 × 512 | 15750 | 209790 |
| 2560 × 1440 | 125% | 2048 × 1153 | 2048 × 1153 | 244566 | 314874 |
| 1920 × 1080 | 125% | 1536 × 863 | 1536 × 863 | 95130 | 153999 |
| 1366 × 768 | 125% | 1093 × 626 | 1093 × 626 | 27900 | 190998 |
| 1280 × 720 | 125% | 1024 × 577 | 1024 × 577 | 21600 | 159174 |
| 960 × 1080 | 125% | 768 × 851 | 768 × 851 | 72306 | 163548 |
| 960 × 500 | 125% | 768 × 413 | 768 × 413 | 2772 | 91008 |
| 2560 × 1440 | 150% | 1707 × 948 | 1707 × 960 | 131535 | 200475 |
| 1920 × 1080 | 150% | 1280 × 720 | 1280 × 720 | 49500 | 309096 |
| 1366 × 768 | 150% | 911 × 524 | 911 × 524 | 90846 | 202086 |
| 1280 × 720 | 150% | 853 × 480 | 853 × 480 | 54054 | 151470 |
| 960 × 1080 | 150% | 640 × 708 | 640 × 708 | 44181 | 82917 |
| 960 × 500 | 150% | 640 × 345 | 640 × 345 | 0 | 43470 |

## Visual comparison

| Device target | Before | After |
|---|---|---|
| 1366 × 768 | [Before](laptop-before.png) | [After](laptop-after.png) |
| 960 × 500 | [Before](short-before.png) | [After](short-after.png) |
| 1366 × 768 at 125% | [Overlay](editor-before.png) | [Sidebar](editor-after.png) |

![Two numerical intervals and four visible boundaries](laptop-after.png)

## Verification

- The G30.398 replay exercised both polarizations, mode switching, navigation, Tsys changes, channel removal 321–330, fitting 120–670 and 2850–3720, acceptance, discard, removal, threshold classification, summaries and manual calibration. The serialized trace samples at 16 checkpoints and the exported FITS matched the same replay before the changes byte for byte.
- `tests/browser_ssddr_geometry.py` exercises both standalone and embedded editing. It checks endpoints 1 and 4096, focus during resize, markers, Tab, Escape, row deletion, Enter and restoration. Its standalone replay also checks the fixed sidebar and the 1422/4096 extrapolation warning. The baseline and controls browser suites cover rejection and recovery, calibration and export in both launchers.
- Firefox scan review at 1× and 1.5× covered the linked marker pixels, click drift, drag cancellation and wheel zoom. The independent Desktop workflow matched the G30.398 FITS samples, velocities and scientific headers. The final fit retains the existing inclusive velocity-to-channel mapping and exclusive upper slice limit.
- Local pytest passed 1016 tests with four ERFA warnings. All six Node test files passed. No native browser zoom change mid-keystroke, physical DPI switch or other browser engine was tested.
