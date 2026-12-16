# RT4SV++ Online Dynamic Spectrum rendering audit

The G107 stutter reproduced on the desktop PC. A single wheel step from full extent took **53 ms** to reach Firefox's first completed composite and **220 ms** to reach the final color-normalized composite. The centered narrow view took **14 ms** and **98 ms**, respectively. During a burst of 12 wheel steps, the wide view produced a median of **9** camera frames and the narrow view produced **12**.

The Canvas 2D raster loop accounts for most of the time spent drawing while the camera moves. A separate exact percentile calculation accounts for much of the pause after a single wide zoom step or a near-full pan.

## Baseline and setup

- Viewer revision `b052a326ba46355abd23a31a31ffc2d04edb943b`, clean before the audit. NCU-SALSA was pinned by the viewer lockfile at `f4bac30279d120b29acb9d840cd32f215eccd5a5`.
- All **3,612 FITS files** in `/home/michu/Pobrane/107.29+5.64/m_band` loaded through `rt4fv`. The inputs totaled **93,623,040 bytes**. The map held 3,611 distinct UTC MJDs, 2,048 native channels per observation and 7,397,376 samples. Its shared binary response buffer was 88,971,936 bytes. The sorted-name and FITS-content digest was `f959aa01391381594a764119b1ac5ef1b1119e87ad42138f23d46cf0f2340998` before and after. The read-only series spans MJD 56860.58088–61311.45868.
- Fedora 44, kernel 7.3.9, KDE Plasma on Wayland, Intel Core i5-11400F and 31 GiB RAM. Foreground Mozilla Firefox 162.0 reported hardware WebRender and an NVIDIA GeForce RTX 4070 with driver 620.85.2.0. The viewer used **Canvas 2D**, with fallback reason “Native velocity grids or shared epochs.” In addition to the duplicate epoch, 661 rows have native velocity centers that differ from the first row.
- The browser content viewport was **1366 × 820 CSS px at DPR 1**. The map bitmap was **724 × 544 px**, with a **573 × 441 px** plotting rectangle. All runs used Stokes I, linear Jet, and the normal 30-day gap mask. All three initial plots had finished drawing before the first measurement. Each trial started from a settled viewport and color scale.

## Gesture timing

Full extent starts at the map's default bounds. The centered narrow viewport uses 7.5% of the full MJD span and 10% of the full velocity span, centered on the midpoint of each full axis. The denser narrow control uses the same spans and velocity center, with MJD 57989.82616 at the center instead. The near-full viewport uses 92% of each span and starts centered, leaving room for the full pan gesture. The wheel anchor is the center of the plot. A single step sends −48 CSS px of vertical wheel delta. A burst offers 12 identical steps at 24 ms intervals. The pan uses 12 equally spaced middle-drag moves at 24 ms intervals, totaling 26 CSS px left and 16 CSS px down. The press and release are native Marionette pointer actions.

The eight timing-only trials per baseline case timestamp the return from a real map `putImageData`. The six separate paint-marker trials record Firefox WebRender texture uploads and the corresponding renderer composite end, with screenshot capture and stack sampling disabled. The dense control used six timing-only and four paint-marker trials per case. The table gives p50/p95 in milliseconds. In-gesture intervals are pooled within trials from one map frame to the next, through the first frame that includes the last motion. A single wheel step has one camera frame. The final-frame columns include the trailing color redraw. The last event for pans is the middle-button release.

| Gesture and starting scale | Camera frames p50 | Bitmap-write interval p50/p95 | Composite interval p50/p95 | First input to first composite p50/p95 | Last event to final composite p50/p95 | First input to final composite p50/p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| One wheel step, full | 1 | — | — | 52.9 / 56.1 | 219.9 / 221.7 | 219.9 / 221.7 |
| One wheel step, narrow | 1 | — | — | 14.1 / 18.8 | 98.2 / 100.7 | 98.2 / 100.7 |
| 12 wheel steps, full | 9 | 34 / 43 | 30.5 / 39.5 | 53.4 / 56.0 | 124.3 / 128.4 | 404.5 / 417.7 |
| 12 wheel steps, narrow | 12 | 23 / 24.7 | 24.3 / 24.6 | 15.7 / 18.2 | 93.4 / 95.9 | 357.9 / 359.9 |
| Pan, full and clamped | 0 | 37 / 42 | 36.5 / 42.6 | 43.8 / 46.7 | 131.8 / 134.0 | 456.0 / 467.5 |
| Pan, near-full and movable | 8 | 38 / 44 | 42.3 / 48.7 | 53.8 / 55.2 | 198.6 / 199.9 | 509.6 / 522.9 |
| Pan, narrow | 12 | 24 / 25 | 24.3 / 24.7 | 18.9 / 21.3 | 102.3 / 103.4 | 377.8 / 379.4 |
| One wheel step, dense narrow | 1 | — | — | 25.7 / 26.4 | 110.9 / 111.1 | 110.9 / 111.1 |
| 12 wheel steps, dense narrow | 12 | 23 / 24 | 24.2 / 24.5 | 25.5 / 25.7 | 97.8 / 101.5 | 361.9 / 365.5 |
| Pan, dense narrow | 12 | 24 / 25 | 24.3 / 30.1 | 26.9 / 28.8 | 112.0 / 115.5 | 396.9 / 399.6 |

The full-extent pan is clamped by the full map limits. It still did a median of eight motion-time bitmap writes in the timing-only run, with the same camera and pixels. The near-full case measures an actual pan.

A separate trusted-event check exercised all seven cases through Marionette. Its first bitmap after a single step took 32 ms wide and 8 ms narrow. In the 12-step trusted wheel probe the actual event spans were 686 ms wide and 326 ms narrow. Marionette waits for browser input processing, so the fixed offered-cadence runs above use timed DOM inputs for the comparison. The first trusted wheel step after initial load took 31 ms to write the first bitmap and 214 ms to write the final bitmap.

The paint-marker pass paired **350 successful map writes** with texture-upload composites and found the last write for each trial. The dense control confirmed another **112 writes**. The baseline p50 bitmap-write intervals in the marker pass agreed with timing-only results within 1 ms. The browser's refresh markers had a median interval of 6 ms. A separate Firefox sampling pass captured the composited window and compared pixels inside the map, excluding axes, controls and preview charts. All nine consecutive comparisons in the full sustained wheel run changed the map image. The centered narrow wheel and movable near-full pan also changed the image when the camera moved. All eight comparisons during the clamped full pan had identical map pixels, despite the uploads. Paint completion here means the end of Firefox's renderer composite.

## Work per viewport

The initial full view includes 3,611 time representatives × 2,048 native channels. The centered narrow view starts with 126 × 206, the dense control with 325 × 206, and the near-full pan with 3,177 × 1,886. The raster looks up the observation for each screen x pixel, groups contiguous pixels with the same observation, and then searches that observation's native channel edges for each of the 441 screen y pixels in the plotting rectangle. The current viewport key invalidates the x/y lookup arrays when the camera or bitmap geometry changes. The full-extent clamped pan reused those arrays.

| Case | Native channel searches per bitmap, p50 | Map raster plus Canvas submission, ms p50/p95 | Final normalization domain |
| --- | ---: | ---: | --- |
| First wheel, full | 235,494 | 35.5 / 36 | 3,012 observations × 1,818 channels = 5,475,816 |
| First wheel, narrow | 43,659 | 7.5 / 8.9 | 100 × 182 = 18,200 |
| Sustained wheel, full | 209,696 | 31 / 36.1 | 654 × 487 = 318,498 |
| Sustained wheel, narrow | 6,174 | 2 / 6.8 | 1 × 50 = 50 |
| Pan, full and clamped | 234,171 | 36 / 37 | Existing color statistics reused |
| Pan, near-full | 235,494 | 36 / 37 | 2,890 × 1,885 = 5,447,650 |
| Pan, narrow | 55,566 | 9 / 10 | 129 × 205 = 26,445 |
| First wheel, dense narrow | 114,219 | 17 / 17.9 | 293 × 182 = 53,326 |
| Sustained wheel, dense narrow | 67,473 | 9.5 / 16.5 | 85 × 50 = 4,250 |
| Pan, dense narrow | 119,070 | 18 / 18.8 | 323 × 205 = 66,215 |

The detailed wrapper pass used two trials per case. The map clears and recolors the existing 1,575,424-byte image buffer for each full paint. Rebuilding the pixel-bin arrays took **0–1 ms** at the page timer's resolution. Axis and Year tick drawing, colorbar, layout and each linked preview fit also took **0–1 ms** in this pass. The Canvas `putImageData` call was generally **0–2 ms**. Firefox's separate render-thread texture uploads took a median **0.76 ms** and a maximum **1.11 ms** in the marker pass. They uploaded changed Canvas layers, including linked previews where applicable. The viewer issued no WebGL sample-texture uploads on this Canvas 2D path.

The 1 ms Gecko sampler found **234** stacks in native channel-coordinate lookup versus **82** in other JavaScript raster work during the representative full wheel burst. It found **245** versus **75** during near-full pan. The expensive mapping is the repeated per-observation y search inside the raster loop. The per-axis cache rebuild outside that loop is small.

The color timer starts normalization about **85 ms** after the last input, then schedules a second map draw. After the first full wheel step, normalization took **91 ms**, including **40 ms** to collect the finite samples and **48 ms** for the remaining percentile selection and scratch work. The Float32 capacity was **21,903,264 bytes**, above the app's 8 MiB scratch-reuse cutoff. Near-full pan took **69–73 ms** in normalization after it stopped. The same step took under the 1 ms timer resolution at the centered narrow viewport, and its final latency mostly reflects the debounce. By the end of the full wheel burst, the smaller viewport took **6 ms** to normalize.

## Smallest supported follow-up

Start with the Canvas 2D y mapping in [`drawBitmap`](../src/rt4_simple_fits_viewer/static/scripts/dynamic_plot.js#L266). Compute the screen y sample velocities once for each viewport. For each visible time run, use one initial channel search and then walk that observation's monotonic channel edges as the screen y coordinate advances. Match the current bin-boundary rules, clipping, and gap-mask behavior exactly. Compare map pixels and repeat this audit before considering larger renderer changes. The measured trailing percentile cost is a separate target if the final wide-step delay remains problematic.

## Reproduction

From the repository at the baseline revision, start the normal launcher with the FITS glob as one argument:

```sh
uv run --locked rt4fv --no-browser --port 5000 '/home/michu/Pobrane/107.29+5.64/m_band/*.fits'
```

Open `http://127.0.0.1:5000/` in desktop Firefox with a disposable profile. Set the profile's DPR to 1 and size the content area to 1366 × 820. Wait for Dynamic Spectrum and both previews to render and verify that the map admitted all 3,612 observations. Keep the default gap mask and linear Jet colors, then run the starting viewports and gestures above. Reset and let the view settle before each trial. For the timing hooks, select the mounted map with `document.getElementById("dynamic-spectrum-chart").scientificPlot` and timestamp successful calls to `map.bitmap.putImageData`. Mark those same writes in a separate Gecko `nostacksampling,nomarkerstacks` profile and follow the first subsequent WebRender texture upload through its `Composite #1` end. Capture Gecko stacks and `CompositorScreenshot` markers in a separate pass for attribution and pixel validation.

The local audit scripts and raw captures are in `build/rendering-audit/`. Run them sequentially so the browser runs and profilers do not compete. They launch a disposable foreground Firefox profile and the normal local viewer.

```sh
export TMPDIR="$PWD/build/rendering-audit/tmp"
export UV_CACHE_DIR="$PWD/build/rendering-audit/uv-cache"
export XDG_CACHE_HOME="$PWD/build/rendering-audit/desktop-cache"
uv run --locked --offline --no-sync python build/rendering-audit/audit.py timing --repeat 8
uv run --locked --offline --no-sync python build/rendering-audit/audit.py markers --repeat 6
uv run --locked --offline --no-sync python build/rendering-audit/audit.py profile
uv run --locked --offline --no-sync python build/rendering-audit/audit.py dense --repeat 6
uv run --locked --offline --no-sync python build/rendering-audit/summarize.py
python3 build/rendering-audit/inspect-profile.py
```
