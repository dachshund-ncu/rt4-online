# SSDDR Online · manual review geometry

Firefox headless, standalone reducer, public SALSA fixture
`g30p398_20160517.tar.bz2`. The control run used main at `723c37b`.
All paired screenshots show the same 1366 × 768 viewport at 100%.

| State | Before | After |
| --- | --- | --- |
| Auto, first LHC pair, BBC 3 | [Open](before-open.png) | [Open](after-open.png) |
| Degree 10, channels 120–670 and 2850–3720 | [Fit](before-fit.png) | [Fit](after-fit.png) |
| Next pair with a running stack | [Accept](before-accept.png) | [Accept](after-accept.png) |
| First polarization summary | [Summary](before-summary.png) | [Summary](after-summary.png) |

[Light theme at 960 × 1080](light-960.png) · [Measurements](geometry.csv)

## How to read the measurements

The [RT4-058 procedure](https://github.com/dachshund-ncu/rt4-docs/blob/main/docs/rt4-058/methodology.md)
measures the left edge and width of `.desktop-plots` in CSS pixels. The CSV
includes all 16 states before and after at 1366 × 768 and 2560 × 1440.
Each row lists the visible canvases' CSS dimensions and backing stores.
The visible area counts their union within the viewport, including axes.
As in the audit, overlays such as the interval editor are not subtracted.
Overflow counts compare control content with its client box. The interval
editor intentionally floats outside the sidebar. The extrapolation column
tracks the active manual fit through the threshold preview. A stack
summary without an applied final fit has no active fit warning.

The extra rows sample seven states in both themes at 100%, 125% and
150%. Width and height record the actual browser viewport in CSS pixels.
At 500 CSS pixels the controls and plots occupy a single column.

| Viewport | Plot X spread before → after | Mean visible canvas share before → after | Fit share before → after |
| --- | --- | --- | --- |
| 1366 × 768 | 434.15 → 0 px | 43.49% → 47.44% | 33.2% → 45.9% |
| 2560 × 1440 | 434.15 → 0 px | 60.79% → 65.30% | 53.3% → 63.3% |

Each state has equal weight. The summary previously used a narrower
197.53 px column. At 1366 × 768 its visible canvas share goes from
59.2% to 54.3% with the calibration notice, and to 57.0% after entering
the manual coefficient.

Run `uv run --locked python tests/browser_ssddr_geometry.py` from the
repository root with Firefox, the sibling SALSA test archives and
[local astronomy resources](../../docs/ssddr-online.md#local-astronomy-resources).
The regression checks the reference layouts, selected channels across
resizes, warning visibility, control overflow and long identifiers.
