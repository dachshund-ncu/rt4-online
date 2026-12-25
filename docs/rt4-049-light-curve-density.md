# RT4-049 · Light Curve density in Online

[Issue 37](https://github.com/dachshund-ncu/rt4-docs/issues/37) refines
the layouts introduced in [issue 36](https://github.com/dachshund-ncu/rt4-docs/issues/36).
The baseline was `70d0873`. Both versions used the same Firefox harness.

## Renderer

The collected Single plot and each panel opt into a measured Canvas
heading through `lightPlotOptions`. Other LinePlot users retain their own
legend and axis policy. The first line ends before the controls. Later
lines can use the whole width. If a live key cannot fit, use **Manage
traces…** to see all names. The visible-series key includes units,
polarization and velocity selections. Custom titles remain alongside the
quantity. A synchronized reading temporarily occupies the heading. The
plot rectangles and cameras stay fixed during inspection.

The first row displays year and the bottom row displays MJD. If the panel
area needs vertical scrolling, every panel displays MJD. Hiding tick text
does not change tick positions, grid lines or interaction ranges.
`lightRows` measures visible keys at print size before allocating a
canvas. Only peers in one row reserve the same heading height. PNG and
PDF include the entire key even when the interactive legend is off.
The single-plot PNG button also uses the detached renderer. PDF continues
to embed the canvas at up to 3× resolution, subject to the existing
16,000-pixel and 48-million-pixel limits.

## Evidence

At 1920 × 1080 the Light Curve section measured 1762 × 963 CSS pixels in
both versions. Intersect each frame’s axes with the visible scroll area
and window. Sum those rectangles and divide by the section area including
its controls. With 1,860 Cep A HW2 observations, matched reset ranges and
the viewport scrolled to the top, the visible area increased from
596,190 to 1,049,176 square CSS pixels. That is **35.14% to 61.83%**,
an increase of **26.70 percentage points** or **75.98%** relative to the
baseline. At 3440 × 1440 it rose from 38.72% to 72.57%.

The four panels show a channel, AOV and two integrals. The windows are
[−4.25, −3.90] and [−2.70, −2.25] km/s. The integrals cover epochs
2–1859. The 1,858 exported values and uncertainties per window matched
the plotted arrays. No panel operation triggered a scientific request.
The legend stress test adds 12 labelled copies of the first series.

At 3240 pixels wide the stacked PNG height fell from 5184 to 4248.
At 5040 pixels wide the four-panel grid went from 2592 to 2226 and
the dense grid from 3720 to 2622. PDF page widths also matched. Local
evidence lives under `build/rt4-049/{before,after}/{real,synthetic,dpr15}/`.
Stems `one`, `multiple`, `stacked`, `grid`, `side` and `dense` have
`-screen.png`, `.png`, `.pdf` and Poppler `-proof.png` variants.
The narrow and ultrawide captures are `narrow-screen.png`,
`narrow-stacked-screen.png` and `wide-screen.png`. Open the Desktop
checkout’s local `build/rt4-049/comparison.html` to compare both applications.

## Reproduction on Linux

Run against an installed viewer and a disposable monitoring directory.

```sh
node --test tests/*.test.cjs
.venv/bin/python tests/browser_native_grids.py --periodicity
.venv/bin/python tests/browser_periodicity.py --panels build/rt4-049/check
.venv/bin/python tests/browser_periodicity.py --dpr 1.5 --panels build/rt4-049/check-scaled
.venv/bin/python tests/browser_periodicity.py --observations build/rt4-048/cep --panels build/rt4-049/check-real
```

All 26 Node checks and these Firefox workflows passed. The full Python
suite passed 598 tests on a disposable wheel using system Python 3.13
with the existing dependency packages. In the editable checkout a stale
`src/rt4_simple_fits_viewer` namespace failed the installation check and
the uv interpreter lacked `os.pidfd_open` for three pilot tests. No
launcher, dependency, lockfile or installation-test changes were needed.
Browser verification was limited to headless Firefox.
