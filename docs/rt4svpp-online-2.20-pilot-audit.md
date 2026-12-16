# RT4SV++ Online pilot audit against Desktop 2.20

The viewer already supports the core workflow for a compatible series of reduced RT4 FITS observations. Firefox opened a five-epoch Cep A series, showed its linked spectra and time series, and downloaded spectra, a channel light curve, diagnostics and integrated flux. It also opened and exported a genuine SSDDR-produced FITS separately. The minimum pilot work is a read-only archive selection handoff with stable identity, followed by self-describing scientific downloads. Desktop's native mixed-grid views and period searches are useful extensions once the pilot has a demonstrable need for them.

## Scope and versions

| Component | Revision and working tree |
| --- | --- |
| Web application | `2a758231696ce1e2b220b1908413de1aaea16246`, clean before runtime verification on `main`. Initial discovery briefly saw `76c5c3e44932c76ae7676ab4a2ae12b877ce76e8` with staged SSDDR changes. The checkout advanced during discovery. The intervening commit changes SSDDR code, tests and docs, and all web results below refer to `2a75823`. |
| Desktop reference | Annotated tag `2.20` object `a3da9792faa107728fcdcf3fee31677b71a7aa06`, commit `5c4a3b8f91e8a17c22dbd86469270536a6723077`. The reference checkout was clean at `018468bf3177fbdfe4a9fc07e4ce013ab68e95f1`. Source readings and builds used a disposable `git archive 2.20` extraction. |
| SALSA | Clean `f4bac30279d120b29acb9d840cd32f215eccd5a5`. This is the pin in the web project and lockfile, and installed SALSA 0.2.2 reports the same Git commit in `direct_url.json`. [Web dependency pin][pin] · [Lockfile][lock] |

The review used the three repositories' AGENTS guidance and the release notes, with tagged implementation and tests as the authority for Desktop behavior. The pilot takes already reduced FITS, with archive bytes as the immutable inputs. 3D Surface is outside the pilot scope. [Published release][release] · [Tagged release notes][notes]

**Status** describes the closest verified workflow. **MATCHED** allows interface differences when the capability exists. **PARTIAL** identifies narrower coverage or different semantics. **MISSING** means the viewer has no equivalent. **UNVERIFIED** means the evidence is insufficient. **BLOCKER** is needed for the initial archive path, **USEFUL** improves it or expands its coverage, and **DEFER** can wait for a later workflow.

## Gap matrix

| Capability | Desktop 2.20 | Current web behavior | Status | Pilot priority |
| --- | --- | --- | --- | --- |
| Open a reduced series | Opens FITS, explicit lists and directory patterns. The same loader stages GUI and CLI batches, sorts by MJD, and retains the current view if replacement fails. | CLI seeds and the browser loader admit reduced FITS. Multipart validation precedes publication of a new session revision. Browser upload of five genuine epochs worked; the SSDDR output opened separately. Desktop's path lists and recent sessions are local workflow adaptations. [Desktop load and session][desktopLoad] · [Web admission][admission] · [Web lifecycle tests][webTests] | MATCHED | BLOCKER |
| Archive selection handoff | Local file and session definitions carry filesystem identity. | The existing admission path accepts trusted launch paths or uploaded files. Browser IDs and revisions are transient, with a signed session owning the active workspace. A user-facing archive selection, authorization against archive identity, and stable member provenance are absent. [Desktop sessions][desktopSession] · [Web admission][admission] · [Web manifest][manifest] · [Web workspace store][store] | MISSING | BLOCKER |
| FITS declarations and selected properties | Typed fields preserve HDU/card source and distinguish absent, undefined and invalid values. Required tracking data drive the grid. Optional pointing and other declarations can be absent. | Properties display selected HDU 1 declarations and SALSA-derived metadata as selectable text. Optional pointing deletions caused rejection in the probe. The generated SSDDR FITS primary `VERSION` was absent from Properties. The viewer's FITS OBJECT is a label, and the admitted data do not establish physical source identity. [Desktop FITS reader][desktopFits] · [SALSA FITS reader][salsaFits] · [Web FITS properties][datasets] | PARTIAL | USEFUL |
| Time and duplicate MJD | Sorts stably and uses physical MJD. Duplicate epochs share a Dynamic Spectrum time cell, with first stable epoch rendered and individual epochs still selectable. Diagnostics can select a duplicate or an epoch with missing values. | RT4B carries UTC MJD and the original ISO value is retained. Equal MJDs switch the plotted time axis to observation ordinal while keeping individual IDs and UTC MJD in readouts and arrays. Exports retain every matching observation. This is a deliberate navigation adaptation with a different display axis. [Desktop coverage][coverage] · [Desktop diagnostics][desktopRms] · [Web time and selection][viewer] | PARTIAL | USEFUL |
| Native velocity and grid compatibility | The native map covers the union of per-epoch physical bins. Velocity-aligned extraction uses an epoch's own bin and leaves uncovered samples missing. Shared-channel AOT and variability require compatible grids. | Individual spectra keep Float64 SALSA axes. Joint views use a strict shared grid plus app transition and unit checks, refusing incompatible inputs. The map uses the first compatible series grid. Both FITS readers implement radio velocity with RT4 tracking, with different channel spacing conventions. See the measured offset below. [Desktop grid][grid] · [Desktop FITS reader][desktopFits] · [SALSA cube][cube] · [Web series and RT4B][services] | PARTIAL | BLOCKER for a declared pilot grid policy |
| Stokes and edge samples | Reverses FITS circular rows to increasing velocity, derives Float64 I = (LHC + RHC)/2 and V = (RHC − LHC)/2, and masks 24 channels per edge. | Same orientation and algebra. SALSA derives I/V at native array precision and zeroes 25 channels per edge. Differences are measurable on the same FITS bytes. The browser does not resample the spectrum to reproduce Desktop values. [Desktop observation][obs] · [Desktop FITS reader][desktopFits] · [SALSA FITS reader][salsaFits] | PARTIAL | USEFUL |
| Units and polarization-specific declarations | Prefers the named column's `TUNITn` to HDU 1 `BUNIT`, keeps independent declarations, and exposes mixed or unavailable units with warnings. Known-unit Desktop exports annotate headings or comments. | SALSA uses the same fallback and retains the underlying per-column declarations. The current web wire projection collapses them to a set of known values. A copy with only Pol 1 declaring Jy was shown as Jy in single-spectrum data. Joint known/undeclared or conflicting values are otherwise rejected. Historical undeclared Cep A remained undeclared. Spectrum and channel-curve files omit the declared amplitude unit. [Desktop FITS units][desktopFits] · [SALSA declarations][declarations] · [Web unit projection][services] · [Web writers][exports] | PARTIAL | BLOCKER |
| Missing samples and optional Tsys | Keeps representable interior FITS nulls outside the noise windows as missing, and rejects missing values inside required noise windows. Lines break at missing samples. Missing Tsys leaves an epoch without a temperature point. | SALSA rejects nonfinite polarization samples at FITS ingress, even outside the noise windows. RT4B and the line renderer support missing values, so a missing diagnostic is available to the plot without pretending it is zero. Missing all Tsys cards admitted and gave NaN in the probe. Nonpositive Tsys is suppressed in the web diagnostics. [Desktop observation tests][desktopObsTest] · [SALSA FITS reader][salsaFits] · [Web Tsys][analysis] · [Web line plot][linePlot] | PARTIAL | USEFUL for wider corpus support |
| Pooled noise and legacy RMS | Pooled within-window standard deviation is the default. The two line-free means are removed separately. Users can edit the RMS windows and select legacy about-zero RMS. Desktop default diagnostic windows use common channel width. | The pooled estimator is the default, with a legacy option at admission and no custom window editor. Diagnostics and integration use Desktop-style windows at native width. Single and channel ASCII exports use Desktop-style windows at common width. Linked channel-light-curve bars use SALSA FITS edge windows. The same epoch's plotted and downloaded channel uncertainties can differ. [Desktop noise and tagged tests][desktopNoise] · [SALSA window policies][noise] · [Web window dispatch][datasets] · [Web light curve and export][exports] | PARTIAL | BLOCKER for a reproducible uncertainty contract |
| Dynamic Spectrum and linked navigation | Crosshair drives native spectrum, light curve and observation properties. Hover is separate from selection. Arrow keys, bounds, zoom and pan operate on the physical view; a gap may lack a selectable observation. Context actions use the persistent selection. | Canvas/WebGL map with linked spectrum, light curve and tabular selection, named observations, keyboard bounds and explicit viewport tools. Right-click collects the persistent selection and active polarization. The verified compatible series supports the core browsing workflow. [Desktop map][desktopMap] · [Web selection and context menu][viewer] · [Browser smoke helpers][smoke] | MATCHED | BLOCKER |
| Long cadence gaps | Optional mark or mask above a positive threshold in days. The native epochs and exports stay intact. | Midpoint time cells span between observed centers; there is no long-gap mask or marker. Marker-only curves preserve irregular times, and explicit line mode can join finite endpoints across a long cadence gap. Keep marker-only as the pilot default and make synthetic continuity visible before using the map to infer coverage. [Desktop temporal coverage test][coverageTest] · [Web map cells][dynamic] · [Web line plot][linePlot] | PARTIAL | USEFUL |
| Single Spectrum comparison | Collected native traces support individual visibility/removal, de-duplication, and a physical-velocity Compare table that distinguishes outside coverage from missing intensity. Export represented observations once, including hidden traces, with all four polarizations. | Native overlays have legend visibility, independent camera, remove-last and clear. The browser exported two native observations as a ZIP with both represented once. The Compare table and individual trace management are missing. The common plot label comes from the first curve, so mixed-unit or unknown-unit overlays deserve a per-trace unit badge before relying on them. [Desktop Single Spectrum][desktopSingle] · [Desktop compare bins][compare] · [Web collected plots][viewer] · [Web export selection][exports] | PARTIAL | USEFUL |
| Channel Light Curve and AOV | Nearest covered native bin per epoch, with coverage provenance. Collected curves support markers/lines and RMS. Velocity averaging accepts physical intervals or a reference epoch/channel interval and can add multiple independent curves. | Linked and collected channel curves work on compatible grids, with optional connected samples and independent workspace zoom. AOV is disabled, with no numerical route for averaging over a physical velocity interval. Light CSV carries epochs and four polarizations/errors but omits target velocity, unit and window policy. [Desktop light curve UI][desktopLight] · [Desktop AOV and extraction][desktopAov] · [Web channel API][services] · [Web toolbar][template] · [Web writer][exports] | PARTIAL | USEFUL |
| RMS and Tsys diagnostics | RMS/Tsys versus physical MJD, linked observation selection, a picker for unavailable measurements, and independent cameras. Grouped Export preflights destinations. | Diagnostics draw RMS and Tsys for selected epoch bounds; a plot click can synchronize the active observation. Grouped download is a ZIP. Mixed RMS units force point display. Browser produced both tables. Desktop's direct diagnostic observation picker and recenter command differ from the web observation list and camera. [Desktop RMS/Tsys][desktopRms] · [Web diagnostics][analysis] · [Web diagnostics rendering][viewer] | PARTIAL | USEFUL |
| Integrated flux time series | Viewport physical interval, explicit physical bounds, full native range, or inclusive reference-channel integration. Physical intervals select native channel centers independently per epoch. Integration exports can carry requested and actual spans, native count and coverage per row. The standalone viewport export includes all epochs. | Integration selects explicit epoch IDs on a compatible grid and excludes the two one-based bound channels by design. RT4B holds requested bounds, sampled span per epoch and units. TXT gives first epoch velocity span, selected channels, epoch numbers and unit. CSV uses the generic time-table header. The browser exercised the plot and TXT download. [Desktop integration][desktopIntegrate] · [Web integration][analysis] · [Web integrated export][exports] | PARTIAL | BLOCKER for honest exports of the supported integral |
| Periodogram | Collected curve snapshot supplies floating-mean, one-harmonic GLS. Uses finite samples, optional inverse-variance and relative calibration uncertainty, stable first-valid exact-MJD deduplication, bounded frequency grid, peak search and approximate Baluev FAP. Export includes trial frequency, period, power/FAP, input selection and settings. | No periodogram surface, computation or export contract. A compatible time-series export can be analyzed outside the viewer. [Desktop computation and exports][period] · [Tagged Astropy reference tests][periodTest] · [Web API routes][routes] | MISSING | DEFER |
| Spectral window | Uses admitted times and either ordinary or effective-weight window, with selectable display and exported frequency/period/window power. Window and periodogram viewports link. | No cadence-window computation or export. Time cells in the Dynamic Spectrum are display geometry. [Desktop computation/export][period] · [Desktop time-series UI][desktopPeriods] · [Web API routes][routes] | MISSING | DEFER |
| Phase folding | Uses selected peak or manually entered period and reference MJD/phase offset. Folded output contains observation identity, original epoch, phase, flux, original/effective uncertainties, weight and model values, with optional physical channel provenance. Two-cycle display is a view choice. | No folded time-series view or export. UTC MJD survives ordinary light-curve export. [Desktop folding and export][period] · [Desktop time-series UI][desktopPeriods] · [Web time-table export][exports] | MISSING | DEFER |
| Observation exclusion and edits | Flag writes a basename to an auxiliary flag list and takes effect on reload. Rotation, re-derived Stokes and calibration maintain an editable in-memory copy. An explicit verified replacement can write back FITS or AVR. | Upload accepts an optional flag list and excludes matches before establishing fixed revision membership. It has no post-load flag/edit workflow or FITS write-back surface. Admitted arrays are read-only and the browser smoke preserved input SHA-256 values. Archive policy should use stable IDs and an explicit flag snapshot, reserving optional session exclusion for follow-up. [Desktop flags][desktopLoad] · [Desktop edits][edits] · [Web flag parser][flags] · [Web read-only arrays][datasets] | PARTIAL | USEFUL |
| AOT and descriptive variability products | Equal-weight channel mean with propagated observation noise. Separate variability spectra export VI, FI and reduced χ² with selected epochs and calibration uncertainty. | AOT over inclusive epoch IDs, native mean samples, propagated independent noise, and a collected mean trace. Channel/integrated time series support descriptive inspection. VI, FI and reduced χ² are absent. [Desktop AOT][desktopAot] · [Desktop variability][variability] · [Web mean][analysis] · [Web numerical tests][analysisTest] | PARTIAL | USEFUL |
| Sidelobe candidate analysis | Theoretical RT4 beam model with imported MaserDB catalogues, candidate measurements and conditional contamination estimates grounded in observing metadata. | No counterpart. It would help specifically with suspicious fields after pointing and catalogue association are available. [Tagged sidelobe UI][sidelobe] · [Published release][release] | MISSING | DEFER |
| Managed-scale and renderer parity | Exact Lazy/Full native storage and automatic choice, plus renderer diagnostics. | Resource-aware HTTP admission, eager dataset arrays, RT4B full matrices and WebGL2/Canvas fallback are web adaptations. The audit verified small local workspaces. Managed archive concurrency and an archive-sized workload remain unverified. [Tagged storage tests][desktopObsTest] · [Web binary route][routes] · [Web resources][resources] | UNVERIFIED | DEFER |
| 3D Surface | Outside this audit. | Outside this audit. | OUT OF SCOPE | — |

## Observed results

### Normal-launcher browser smoke

**PASS for the core path** on local Firefox 162 against `rt4fv --no-browser --port <loopback-port>` without CLI seed files. Firefox uploaded the five bundled Cep A FITS observations through the picker, waited for the actual coordinated canvases, selected an epoch/channel, opened the FITS Properties, and collected two native spectra and one five-epoch channel curve. It downloaded a two-member `spectra.zip`, `cepa_lc_over_channel_1247.csv`, and `diagnostics.zip` with RMS and Tsys members. Integration bounds 1238–1253 produced a five-epoch plotted result and `cepa_integrated_from_1239_to_1252.txt`. The actual launcher returned HTTP 200 RT4B packets for spectrum, map, channel light curve, diagnostics and integration. The initial pointer preflight missed the upper integration bin without a second zoom; selecting the upper bound after the zoom sequence in the existing browser test resolved that probe failure. [Browser controls and downloads][smoke] · [Existing analysis browser checks][analysisBrowser]

After closing the Cep A series, Firefox opened the genuine 2017-03-18 `g111p25` ON–OFF product generated by the existing SSDDR Online FITS writer replay, with `GRIDMATCH=True`, two Jy columns and primary `VERSION=Online 0.2.0`. It showed Jy on the spectrum and downloaded `g111p25_averaged_over_time_from_1_to_1.csv`. The exported CSV lacked Jy and the Properties view lacked the producer card. This is a positive read/export test with separate provenance failures. The generated FITS had SHA-256 `c74421f7f610a88c9be05a2128b713685d6445ee8ed2aa16e50b345c805de0b9` on this run. The replay matched the frozen samples and SALSA readback with the known two-ULP `DOPP_VSU` card difference. The five Cep A inputs and the SSDDR product retained their original hashes across the browser run. [SSDDR replay][ssddrReplay] · [SALSA frozen recipe][ssddrCase] · [Web Properties selection][datasets]

### Scientific comparisons

The Desktop values came from the tagged `spectral_container` and its native rows, pooled RMS and integration methods. The web values came from the normal-launcher RT4B responses and real downloads. The SSDDR native comparisons also used the same application dataset loader directly. Measurements below are local to these files and methods.

| Quantity | Observed result |
| --- | --- |
| Epoch and Tsys agreement | For the five Cep A epochs, largest MJD difference was `8.73e-11 d`; Tsys agreed exactly at returned precision. The widest consecutive cadence gap was `602.33588 d`. The SSDDR product returned `112.15 K` and differed from Desktop by `2.69e-10 d`. This does not verify time scales beyond the observed UTC tags. |
| Velocity and Stokes | First Cep A channel 1 was `−47.95639885 km/s` in web and `−47.91249613 km/s` in Desktop, a difference of `0.04390272 km/s`. The opposite endpoint agreed. First-epoch common-interior LHC/RHC matched exactly. Max absolute I/V differences were `6.10e-5` and `2.98e-8` in the undeclared input unit. Web channel 25 was zero, while Desktop had I `0.0151000`. For SSDDR the maximum axis offset was `0.02633371 km/s`; common-interior circular rows agreed exactly and I/V each differed by at most `2.38e-7 Jy`. These follow the tagged bandwidth/count spacing versus SALSA's endpoint-inclusive grid, the 24 versus 25 edge masks, and double versus native-dtype Stokes arithmetic. [Desktop axes][desktopFits] · [SALSA axes and Stokes][salsaFits] |
| Pooled RMS versus export bars | With the same Desktop windows on Cep A, maximum RMS difference across epochs/polarizations was below `9.76e-10` in the undeclared input unit. In the first epoch the web channel curve returned I noise `0.17211971` with SALSA edge windows; the downloaded I error was `0.1893076` with Desktop-style windows. That is a window selection difference, even though both use the pooled estimator. |
| Integration bounds | First Cep A Stokes I was `−0.0002964885484` in web and `+0.01130824216` in Desktop when both were asked for channel bounds 1238–1253. When Desktop used the actual web sample indices 1239–1252, it gave `−0.0002963436649`. Across five epochs the maximum absolute I difference drops from `0.02430345` to `2.4095e-5` when sample membership is aligned. The remaining difference tracks the native axis spacing and Stokes precision. Values are in the undeclared amplitude unit times km/s. The sign difference for the first epoch shows why matching numeric endpoints alone is insufficient. |
| Admission probes on disposable FITS copies | Removing `SRC_RA`, `SRC_DEC`, `AZ` and `Z`, or inserting an interior NaN in Pol 1, returned `invalid_fits`. Removing all Tsys cards admitted the file with unavailable Tsys. BUNIT-only K was recovered. With only Pol 1 declaring Jy, the web projected a single Jy unit. A 0.025 km/s change to `DOPP_VTO` and a separate `GRIDMATCH=False` copy both admitted individually and returned `incompatible_grid` for the joint map. These were loader/service probes, not browser measurements. |

**Tagged and application regressions passed.** Desktop's observation lifecycle, velocity-aware fixture tests, temporal coverage, and 26 independent pooled-noise references passed. The tagged time-series test passed all 18 Astropy-generated cases with maximum absolute standard GLS power error `1.10e-14`, window error `6.83e-15`, FAP error `7.90e-14` and zero phase error on that fixture. The 43 focused web viewer, analysis and binary tests passed. Desktop GUI interaction for the Compare table, catalogue workflow and renderer controls was reviewed in source, and the audit did not exercise them live. There is no cross-site, authenticating archive deployment, large-series test or general FITS conformance claim in these results. [Tagged observation tests][desktopObsTest] · [Tagged velocity tests][velocityTest] · [Tagged period tests][periodTest]

## Reproduction

Run from the web repo with its installed locked environment, Firefox, a C++17 compiler and CCfits/CFITSIO development libraries. Use fresh scratch storage. The tested Desktop release RPM reported version 2.20; the numeric comparisons use the compiled code from the tag.

```sh
export RT4_AUDIT_SCRATCH="$(mktemp -d)"
export RT4_AUDIT_REPO="$PWD"
mkdir -p "$RT4_AUDIT_SCRATCH/desktop" "$RT4_AUDIT_SCRATCH/obj"
git -C ../rt4svpp archive 2.20 | tar -xf - -C "$RT4_AUDIT_SCRATCH/desktop"
UV_CACHE_DIR="$RT4_AUDIT_SCRATCH/uv-cache" PYTHONDONTWRITEBYTECODE=1 \
  uv run --locked --offline --no-sync python -m pytest -q -p no:cacheprovider \
  tests/test_viewer.py tests/test_analysis.py tests/test_binary.py

(
  cd "$RT4_AUDIT_SCRATCH/desktop"
  for f in data/*.cpp; do
    c++ -std=c++17 -pthread -O1 -I. $(pkg-config --cflags cfitsio) \
      -c "$f" -o "../obj/$(basename "$f" .cpp).o" || exit 1
  done
  for t in test_noise test_observations velocity_fixtures test_velocity_aware test_temporal_coverage test_time_series; do
    c++ -std=c++17 -pthread -O1 -I. $(pkg-config --cflags cfitsio) \
      "tests/$t.cpp" ../obj/*.o -lCCfits $(pkg-config --libs cfitsio) -o "../$t" || exit 1
  done
  cd ..
  ./test_noise desktop/tests/reference/noise/pooled_within_region_std_v1.tsv &&
  ./test_observations desktop/sample_data observations &&
  ./velocity_fixtures velocity && ./test_velocity_aware velocity && ./test_temporal_coverage &&
  "$RT4_AUDIT_REPO/.venv/bin/python" desktop/tests/generate_time_series_reference.py time-reference &&
  ./test_time_series time-reference
)
```

Generate the same SSDDR output using the local DE430 kernel and the pinned fixture astronomy resources. The kernel SHA-256 is `6e1b277c5f07135a84950604b83e56b736be696a7f3560bcddb1d4aeb944fca1`.

```sh
export RT4_AUDIT_DE430=/absolute/path/to/de430.bsp
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/tests" .venv/bin/python - <<'PY'
import json
import os
from pathlib import Path
from browser_ssddr import compare, setup_astronomy
from browser_ssddr_review import frozen_regression

root = Path(os.environ["RT4_AUDIT_SCRATCH"])
salsa = Path("../ncu-salsa-rt4").resolve()
ref = salsa / "tests/reference/ssddr"
manifest = json.loads((ref / "manifest.json").read_text())
case = "onoff-manual"
spec = json.loads((ref / "cases.json").read_text())[case]
setup_astronomy(root / "astro", salsa, Path(os.environ["RT4_AUDIT_DE430"]), manifest)
frozen_regression(root, root / "astro", Path("../simpleSingleDishDataReductor").resolve() / spec["archive"],
                  ref / f"decisions/{case}.json", ref / f"products/{case}.fits", compare)
PY
.venv/bin/rt4fv --no-browser --port 55120
```

Open `http://127.0.0.1:55120/` in Firefox with a disposable profile. Use the picker to upload `sample_data/cepa*.fits` in one operation. Select an interior heatmap sample, inspect Properties, and right-click to add a spectrum and channel curve. Select a second epoch and collect another spectrum. Export from the Single Spectrum, Light Curve and Diagnostics tabs. For the integration result above, zoom to channel 1245, click channel 1238 and press D, then zoom around channel 1248, click channel 1253 and press G. Use **Integrate interval** and download TXT with ISO time. Confirm five rows and sampled channels 1239–1252. Close the workspace, upload `$RT4_AUDIT_SCRATCH/frozen/reduced.fits` alone, and export the live spectrum. Check for Jy on the plot, inspect Properties for the absent producer card, and compare file hashes before and after the browser steps. The automated equivalent used `Browser` and `download` from the existing Firefox test helpers, with zero-based channel offsets 1237 and 1252 and a rezoom between the two clicks. [Browser helper methods][smoke] · [Integration interaction reference][analysisBrowser]

For a minimal numeric replay, build this helper from the exact Desktop source and compare it with the viewer's services on the same five inputs. The helper uses both the nominal requested Desktop interval and the interval with the same included channel indices as web.

```sh
cat > "$RT4_AUDIT_SCRATCH/numerical.cpp" <<'CPP'
#include "data/spectral_container.h"
#include <iomanip>
#include <iostream>
#include <vector>
int main(int argc, char **argv) {
    spectral_container data;
    data.setLoadConfiguration({1,1});
    data.load(std::vector<std::string>(argv+1,argv+argc));
    auto requested = data.integrationResult(1238,1253);
    auto matched = data.integrationResult(1239,1252);
    std::cout << std::setprecision(17);
    for (std::size_t e=0; e<data.size(); ++e) {
        const auto& o = data.observation(e);
        std::cout << o.mjd << ' ' << o.systemTemperature << ' ' << o.velocityKmPerSecond[0]
                  << ' ' << (*requested->flux)[StokesI][e] << ' ' << (*matched->flux)[StokesI][e];
        for (auto r : o.rms) std::cout << ' ' << r;
        std::cout << '\n';
    }
}
CPP
(
  cd "$RT4_AUDIT_SCRATCH/desktop"
  c++ -std=c++17 -pthread -O1 -I. ../numerical.cpp ../obj/*.o -lCCfits \
    $(pkg-config --libs cfitsio) -o ../numerical
  ../numerical "$RT4_AUDIT_REPO"/sample_data/cepa*.fits > ../desktop.tsv
)
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python - <<'PY'
from pathlib import Path
import os
import numpy as np
from rt4_simple_fits_viewer.datasets import load_dataset
from rt4_simple_fits_viewer.api.analysis import diagnostic_data, integrated_light_curve

data = load_dataset(sorted(Path("sample_data").glob("cepa*.fits")))
d = diagnostic_data(data, 0, len(data.observation_ids))
i = integrated_light_curve(data, 0, len(data.observation_ids), 1238, 1253)
desktop = np.loadtxt(Path(os.environ["RT4_AUDIT_SCRATCH"]) / "desktop.tsv")
print("max MJD and Tsys deltas", max(abs(d["mjd"] - desktop[:, 0])), max(abs(d["tsys"] - desktop[:, 1])))
print("web I, Desktop requested I, Desktop same-samples I", np.column_stack((i["amplitude"]["I"], desktop[:, 3:5])))
print("max pooled RMS deltas", np.max(abs(np.column_stack(list(d["rms"].values())) - desktop[:, 5:]), axis=0))
PY
```

## Pilot decisions

1. **Open an authorized, immutable selection as a viewer revision.** Pass an ordered, fixed manifest of archive observation/product IDs and checksums from a trusted server-side resolver to the existing FITS loader and revision store. Freeze membership and the applied quality selection, keep catalogue source identity, FITS OBJECT and telescope pointing distinct, and open trusted read-only files or streams. Keep the existing navigation and upload path. Begin with a vetted same-transition cohort with a consistent declared unit, matched polarization grids, and SALSA-compatible axes. Legacy undeclared products can remain viewable with their unit explicitly unknown. Surface a clear reason when a selection cannot support a joint operation. Desktop's mixed-grid behavior can follow once a pilot series requires it.
2. **Make the chosen result stand on its own.** Add a small machine-readable provenance record or equivalent export headers for stable input IDs and checksums, UTC epoch membership, unit declarations, velocity convention and grid, range inclusion, sampled span, estimator/window policy and software revision. Preserve SALSA's existing integration semantics explicitly and reconcile or fully label any difference between plotted and downloaded uncertainties. Keep light curves as observed points by default and carry the actual timestamps regardless of display coordinates.

**Can wait.** Full native-grid union rendering, Desktop-style gap masks, physical-velocity comparison tables, AOV and custom RMS windows improve exploration but need not block the compatible pilot cohort. Period searching, spectral windows, phase folding, VI/FI/χ², sidelobe analysis, local-file edit parity and Desktop session history can follow a demonstrated use case. Keep archive products read-only.

**First implementation task.** Add the authorized manifest-to-viewer adapter using the existing dataset loader and a versioned export manifest for one supported channel-light-curve download. In a real browser, open a fixed five-epoch reduced-FITS selection from an authenticated fixture archive, select an observed channel, and download the curve and manifest. Verify the five stable IDs and SHA-256 values against the fixture, exact epoch association and selected one-based channel/native radio velocity against SALSA, and the exported per-epoch amplitudes and declared uncertainty method against the displayed API contract. Check an unapproved selection is refused, reopening the same approved manifest yields the same science after the live catalogue changes, and all source FITS hashes are unchanged.

[pin]: ../pyproject.toml
[lock]: ../uv.lock
[release]: https://github.com/dachshund-ncu/rt4svpp/releases/tag/2.20
[notes]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/docs/release-2.20-notes.md
[desktopLoad]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/spectral_container.cpp
[desktopSession]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/interface/session.cpp
[desktopFits]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/observation_io.cpp
[obs]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/observation.cpp
[coverage]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/temporal_coverage.h
[coverageTest]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/tests/test_temporal_coverage.cpp
[grid]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/velocity_grid.h
[desktopMap]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/heat_map_widget.cpp
[desktopSingle]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/single_spec_widget.cpp
[compare]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/spectrum_comparison.h
[desktopLight]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/light_curve_widget.cpp
[desktopAov]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/averovervelocity.cpp
[desktopRms]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/rms_sec_widget.cpp
[desktopIntegrate]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/integrate.cpp
[desktopAot]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/averovertime.cpp
[desktopNoise]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/tests/test_noise.cpp
[desktopObsTest]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/tests/test_observations.cpp
[velocityTest]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/tests/test_velocity_aware.cpp
[period]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/time_series_analysis.cpp
[periodTest]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/tests/test_time_series.cpp
[desktopPeriods]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/time_series_widget.cpp
[variability]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/spectralindex.cpp
[edits]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/data/rotation.cpp
[sidelobe]: https://github.com/dachshund-ncu/rt4svpp/blob/5c4a3b8f91e8a17c22dbd86469270536a6723077/UI/sidelobe_analysis_widget.cpp
[salsaFits]: https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/fits_spectrum.py
[cube]: https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/fits_cube.py
[noise]: https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/noise.py
[declarations]: https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/observation.py
[ssddrCase]: https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/tests/reference/ssddr/cases.json
[admission]: ../src/rt4_simple_fits_viewer/main/routes.py#L24
[store]: ../src/rt4_simple_fits_viewer/workspaces.py
[manifest]: ../src/rt4_simple_fits_viewer/api/routes.py#L109
[routes]: ../src/rt4_simple_fits_viewer/api/routes.py
[services]: ../src/rt4_simple_fits_viewer/api/services.py
[datasets]: ../src/rt4_simple_fits_viewer/datasets.py
[flags]: ../src/rt4_simple_fits_viewer/flags.py
[analysis]: ../src/rt4_simple_fits_viewer/api/analysis.py
[exports]: ../src/rt4_simple_fits_viewer/api/exports.py
[resources]: ../src/rt4_simple_fits_viewer/resources.py
[viewer]: ../src/rt4_simple_fits_viewer/static/scripts/viewer.js
[dynamic]: ../src/rt4_simple_fits_viewer/static/scripts/dynamic_plot.js
[linePlot]: ../src/rt4_simple_fits_viewer/static/scripts/line_plot.js
[template]: ../src/rt4_simple_fits_viewer/templates/index.html
[smoke]: ../tests/browser_smoke.py
[analysisBrowser]: ../tests/browser_analysis.py
[webTests]: ../tests/test_viewer.py
[analysisTest]: ../tests/test_analysis.py
[ssddrReplay]: ../tests/browser_ssddr_review.py#L15
