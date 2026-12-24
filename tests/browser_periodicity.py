"""Exercise both collected trace types and all periodicity downloads in Firefox."""

import argparse
from csv import DictReader
from datetime import datetime, timedelta
from io import StringIO
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from astropy.io import fits
import numpy as np

from browser_native_grids import hashes, upload, workspace_state
from browser_smoke import Browser, SAMPLES, free_port, process, wait_for


def fixtures(directory):
    paths = []
    with fits.open(SAMPLES[0]) as source:
        for i, day in enumerate([0, 2, 5, 5, 7, 12, 17, 26, 34, 73, 78, 89]):
            header = source[1].header.copy()
            header["DATE-OBS"] = (datetime(2020, 1, 1) + timedelta(days=day)).isoformat()
            header["DOPP_VTO"] += 100 if i == 5 else .02 * (i % 3)
            table = fits.BinTableHDU(data=source[1].data.copy(), header=header)
            for column in table.columns.names:
                table.data[column] *= 1 + .2 * np.sin(2 * np.pi * day / 19)
            table.header["TUNIT1"] = "Jy"
            table.header["TUNIT2"] = "Jy"
            path = directory / f"epoch-{i:02}.fits"
            fits.HDUList([source[0], table]).writeto(path)
            paths.append(path)
    return paths


def download(browser, folder):
    before = set(folder.iterdir())
    browser.click("#periodicity-export")
    path = wait_for(lambda: next((path for path in set(folder.iterdir()) - before
                                  if path.suffix == ".zip" and path.stat().st_size), None),
                    "The periodicity ZIP did not download")
    names = ["rt4-periodogram.csv", "rt4-spectral-window.csv", "rt4-folded-curve.csv"]
    with ZipFile(path) as archive:
        assert archive.namelist() == names and archive.testzip() is None
        return [read_csv(archive.read(name).decode().splitlines()) for name in names]


def read_csv(text):
    metadata = {}
    for line in text:
        if not line.startswith("# "):
            break
        key, value = line[2:].split(": ", 1)
        metadata[key] = json.loads(value)
    return metadata, list(DictReader(StringIO("\n".join(text[len(metadata):]))))


def enter_number(browser, selector, value):
    browser.click(selector)
    browser.key("a", modifiers=["Control"])
    browser.command("WebDriver:ElementSendKeys", id=browser.element(selector), text=str(value))
    browser.key("\ue004")  # WebDriver Tab


def select_trace(browser, row):
    browser.click("#light-workspace-tools [popovertarget=trace-manager]")
    browser.click(f"#trace-manager-list li:nth-child({row}) input[type=radio]")
    browser.click("#trace-manager [popovertargetaction=hide]")


def wait_fold(browser):
    browser.until("""
        return !document.getElementById('periodicity-export').disabled &&
            document.getElementById('periodicity-fold-status').textContent.includes('Phase zero');
    """, "The requested fold did not render")


def folded_plot(browser):
    return browser.js("""
        const plot = document.getElementById('periodicity-fold').scientificPlot;
        const t = plot.traces[0];
        return {range: plot.frame.range.x, phase: [...t.x], flux: [...t.y], rms: [...t.error]};
    """)


def assert_fold_at(browser, period, reference, used_mjd):
    wait_fold(browser)
    value = browser.js("return Number(document.querySelector('#periodicity-fold-controls [name=period_days]').value)")
    assert value == period, (value, period)
    expected = sorted(((mjd - reference) / period) % 1 for mjd in used_mjd)
    np.testing.assert_allclose(folded_plot(browser)["phase"], expected, atol=1e-14)


def assert_markers(browser, period, visible=True):
    browser.until(f"""
        const period = {period};
        return ['periodicity-gls', 'periodicity-window'].every(id => {{
            const f = document.getElementById(id).scientificPlot.frame;
            const px = Math.round(f.x.toPixel(period) * f.scaleX);
            const ink = {str(visible).lower()} ?
                f.overlayInk.getImageData(px - 2, 0, 5, f.pixelHeight) :
                f.overlayInk.getImageData(0, 0, f.pixelWidth, f.pixelHeight);
            return ink.data.some((value, i) => i % 4 === 3 && value > 32) === {str(visible).lower()};
        }});
    """, f"The active-period lines did not {'appear' if visible else 'clear'}")


def gesture(browser, start, end=None):
    actions = [{"type": "pointerMove", "x": start[0], "y": start[1], "origin": "viewport"},
               {"type": "pointerDown", "button": 0}]
    if end:
        actions.append({"type": "pointerMove", "x": end[0], "y": end[1], "origin": "viewport", "duration": 230})
    browser.pointer([*actions, {"type": "pointerUp", "button": 0}])


def select_unranked_trial(browser):
    period, point = browser.js("""
        const node = document.getElementById('periodicity-gls');
        node.scrollIntoView({block: 'center'});
        const plot = node.scientificPlot;
        const {x, y} = plot.traces[0];
        const frame = plot.frame;
        const i = x.findIndex((period, j) => period > 20 && period < 33 && y[j] < y[j + 1]);
        const {left, top} = node.getBoundingClientRect();
        const {top: hi, bottom: lo} = frame.rect;
        const farY = frame.y.toPixel(y[i]) < (hi + lo) / 2 ? lo - 5 : hi + 5;
        const clickX = Math.round(left + frame.x.toPixel(x[i] + 0.2 * (x[i + 1] - x[i])));
        return [x[i], [clickX, Math.round(top + farY)]];
    """)
    assert period is not None
    gesture(browser, point)
    return period


def assert_linked_axes(browser):
    ranges = """
        const a = document.getElementById('periodicity-gls').scientificPlot.frame;
        const b = document.getElementById('periodicity-window').scientificPlot.frame;
    """
    assert browser.js(ranges + """
        const rectA = a.node.getBoundingClientRect(), rectB = b.node.getBoundingClientRect();
        return rectA.bottom < rectB.top && rectA.left + a.rect.left === rectB.left + b.rect.left &&
               rectA.left + a.rect.right === rectB.left + b.rect.right;
    """)
    browser.click("#periodicity-gls [data-plot-action=in]")
    zoomed = browser.js(ranges + """
        return a.range.x.join() === b.range.x.join() && a.range.x[0] > a.defaults.x[0] ? a.range.x : false;
    """)
    assert zoomed
    start = browser.js(ranges + """
        b.node.scrollIntoView({block: 'center'});
        const rect = b.node.getBoundingClientRect();
        return [Math.round(rect.left + (b.rect.left + b.rect.right) / 2),
                Math.round(rect.top + (b.rect.top + b.rect.bottom) / 2)];
    """)
    browser.click("#periodicity-window [data-plot-action=pan]")
    gesture(browser, start, [start[0] + 75, start[1]])
    assert browser.js(ranges + """
        return a.range.x.join() === b.range.x.join() && a.range.x[0] < arguments[0][0];
    """, zoomed)
    browser.click("#periodicity-window [data-plot-action=reset]")
    assert browser.js(ranges + """
        return a.range.x.join() === a.defaults.x.join() && b.range.x.join() === a.range.x.join();
    """)


def verify(browser, downloads, paths):
    upload(browser, paths)
    assert browser.js("return document.getElementById('mask-gaps').checked")
    browser.zoom_channel(1245)
    browser.heatmap_click(0, 1245, exact=True)
    browser.heatmap_click(0, 1245, button=2)
    browser.click("#dynamic-menu [data-add=light]")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '1 curve'",
                  "The single-channel trace never arrived")
    browser.click("#open-velocity-average")
    browser.click("#velocity-average-form [type=submit]")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '2 curves'",
                  "The AOV trace never arrived")
    browser.click("#tab-light")
    browser.click("#light-workspace-chart [data-plot-action=in]")
    hint = """
        const wrapper = document.getElementById('analyze-periodicity-control');
        const button = document.getElementById('analyze-periodicity');
        const tip = document.getElementById('analyze-periodicity-hint');
        const visible = getComputedStyle(tip).display !== 'none';
    """
    assert browser.js(hint + """
        return button.disabled && wrapper.tabIndex === 0 && !visible &&
            wrapper.getAttribute('aria-describedby') === tip.id &&
            tip.textContent === 'Open Manage traces… and select a light curve to analyze.';
    """)
    x, y = browser.js(hint + """
        const r = wrapper.getBoundingClientRect();
        return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
    """)
    browser.pointer([{"type": "pointerMove", "x": x, "y": y, "origin": "viewport"}])
    assert browser.js(hint + "return visible && wrapper.matches(':hover');")
    browser.pointer([{"type": "pointerMove", "x": 1, "y": 1, "origin": "viewport"}])
    browser.js("document.querySelector('#light-workspace-tools [data-connect]').focus()")
    browser.key("\ue004")  # WebDriver Tab
    assert browser.js(hint + "return visible && document.activeElement === wrapper;")
    browser.key("\ue004")
    assert browser.js(hint + "return !visible && document.activeElement !== wrapper;")
    browser.js("""
        const original = window.fetch;
        window.scienceCalls = [];
        window.fetch = (...args) => { scienceCalls.push(String(args[0])); return original(...args); };
    """)

    for index, trace_type in enumerate(["single_velocity", "velocity_average"]):
        select_trace(browser, index + 1)
        assert browser.js(hint + """
            return !button.disabled && !visible &&
                !wrapper.hasAttribute('tabindex') && !wrapper.hasAttribute('aria-describedby');
        """)
        before = workspace_state(browser, "light")
        stored = browser.js("""
            const t = document.querySelector('#light-workspace-chart').scientificPlot.traces[arguments[0]];
            return {y: [...t.y], rms: [...t.error], times: [...t.mjd]};
        """, index)
        browser.click("#analyze-periodicity")
        browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled",
                      "The collected trace snapshot was not admitted")
        default_bounds = browser.js("""
            const f = document.getElementById('periodicity-search').elements;
            return [f.minimum_period_days.valueAsNumber, f.maximum_period_days.valueAsNumber,
                    f.samples_per_peak.valueAsNumber, f.weighted.checked];
        """)
        assert default_bounds == [16, 89, 5, True]
        enter_number(browser, "#periodicity-search [name=minimum_period_days]", 4)
        enter_number(browser, "#periodicity-search [name=maximum_period_days]", 60)
        if index:
            browser.click("#periodicity-search [name=calibration]")
            enter_number(browser, "#periodicity-search [name=calibration_percent]", 12)
        browser.click("#periodicity-search [type=submit]")
        wait_fold(browser)
        assert browser.js("return document.querySelector('#periodicity-row-summary').textContent") == "10 of 12 rows used"
        browser.click("#periodicity-row-summary")
        browser.until("""
            const text = document.getElementById('periodicity-exclusions').textContent;
            return text.includes('Duplicate MJD') && text.includes('Amplitude unavailable');
        """, "The row audit omitted duplicate or uncovered rows")
        browser.click("#periodicity-row-summary")
        assert_linked_axes(browser)
        used_mjd = [mjd for i, mjd in enumerate(stored["times"]) if i not in (3, 5)]
        anchor = stored["times"][0]

        browser.click('#periodicity-peak option[value="1"]')
        peak_period = browser.js("return Number(document.querySelector('#periodicity-fold-controls [name=period_days]').value)")
        assert_fold_at(browser, peak_period, anchor, used_mjd)
        assert_markers(browser, peak_period)

        trial_period = select_unranked_trial(browser)
        assert browser.js("return document.getElementById('periodicity-peak').value") == ""
        assert_fold_at(browser, trial_period, anchor, used_mjd)
        assert_markers(browser, trial_period)

        period_field = "#periodicity-fold-controls [name=period_days]"
        enter_number(browser, period_field, 67.125)
        assert_fold_at(browser, 67.125, anchor, used_mjd)
        assert_markers(browser, 67.125, visible=False)

        manual_period = 19.253187435
        assert not browser.js("return document.getElementById('periodicity-gls').scientificPlot.traces[0].x.includes(arguments[0])",
                              manual_period)
        enter_number(browser, period_field, manual_period)
        assert_fold_at(browser, manual_period, anchor, used_mjd)
        assert_markers(browser, manual_period)

        start, end = browser.js("""
            const slider = document.getElementById('periodicity-offset-slider');
            slider.scrollIntoView({block: 'center'});
            const r = slider.getBoundingClientRect();
            return [.18, .67].map(f => [Math.round(r.left + f * r.width), Math.round(r.top + r.height / 2)]);
        """)
        gesture(browser, start, end)
        controls = """
            return [Number(document.querySelector('[name=phase_offset]').value),
                    Number(document.getElementById('periodicity-offset-slider').value)];
        """
        spin, slider = browser.js(controls)
        assert 0 < spin == slider < 1
        assert_fold_at(browser, manual_period, anchor + slider * manual_period, used_mjd)

        offset = .25123456789012345
        enter_number(browser, "#periodicity-fold-controls [name=phase_offset]", offset)
        assert browser.js(controls) == [offset, offset]
        ref_mjd = anchor + offset * manual_period
        assert_fold_at(browser, manual_period, ref_mjd, used_mjd)
        assert_markers(browser, manual_period)
        assert browser.js("return scienceCalls.filter(call => call.endsWith('/search')).length") == index + 1
        assert browser.js("return !scienceCalls.some(call => call.includes('/averaged-light-curve') || call.includes('/light-curve?'))")

        fold_calls = browser.js("return scienceCalls.filter(call => call.endsWith('/fold')).length")
        single_cycle = folded_plot(browser)
        assert single_cycle["range"] == [0, 1]
        browser.click("#periodicity-two-cycles")
        doubled = folded_plot(browser)
        assert doubled == {"range": [0, 2],
                           "phase": single_cycle["phase"] + [phase + 1 for phase in single_cycle["phase"]],
                           "flux": single_cycle["flux"] * 2, "rms": single_cycle["rms"] * 2}
        browser.click("#periodicity-two-cycles")
        assert folded_plot(browser) == single_cycle
        browser.click("#periodicity-two-cycles")

        if index:
            browser.click("#periodicity-weighted-window")
        browser.click("#periodicity-gls [data-plot-action=in]")
        assert browser.js("""
            const f = document.getElementById('periodicity-gls').scientificPlot.frame;
            return f.range.x[0] > f.defaults.x[0] && f.range.x[1] < f.defaults.x[1];
        """)
        (gls_metadata, trials), (window_metadata, window), (fold_metadata, folded) = download(browser, downloads)
        assert browser.js("return scienceCalls.filter(call => call.endsWith('/fold')).length") == fold_calls
        for metadata in [gls_metadata, window_metadata, fold_metadata]:
            assert metadata["source_type"] == trace_type and metadata["amplitude_unit"] == "Jy"
            assert metadata["weighted"] and metadata["calibration"] == bool(index)
            assert metadata["calibration_fraction"] == (.12 if index else .10)
            assert metadata["default_phase_anchor_mjd"] == stored["times"][0]
            assert metadata["minimum_period_days"] == 4 and metadata["maximum_period_days"] == 60
        assert window_metadata["window_weighting"] == ("normalized_GLS_weights" if index else "equal")
        assert len(trials) == len(window) == gls_metadata["frequency_count"]
        assert {k for k in trials[0]} >= {"period_days", "frequency_day^-1", "Baluev_FAP"}
        canvas = browser.js("""
            const getTrace = id => document.getElementById(id).scientificPlot.traces[0];
            const gls = getTrace('periodicity-gls'), window = getTrace('periodicity-window');
            return {period: [...gls.x], power: [...gls.y], window: [...window.y],
                pixels: document.querySelector('#periodicity-gls canvas').height};
        """)
        assert canvas["pixels"] > 150
        for row, wrow, period, power, wp in zip(reversed(trials), reversed(window), canvas["period"],
                                                 canvas["power"], canvas["window"], strict=True):
            assert float(row["period_days"]) == float(wrow["period_days"]) == period
            assert row["frequency_day^-1"] == wrow["frequency_day^-1"]
            np.testing.assert_allclose(float(row["period_days"]) * float(row["frequency_day^-1"]), 1., atol=2e-16)
            assert float(row["GLS_standard_power"]) == power and float(wrow["window_power"]) == wp

        assert fold_metadata["phase_reference_mjd"] == ref_mjd and fold_metadata["period_days"] == manual_period
        assert fold_metadata["phase_offset"] == offset
        assert len({row["observation_id"] for row in folded}) == len(folded) == len(paths)
        assert [row["exclusion_reason"] for row in folded if row["status"] == "excluded"] == [
            "duplicate_mjd", "invalid_amplitude",
        ]
        for row, mjd, sample, rms in zip(folded, stored["times"], stored["y"], stored["rms"], strict=True):
            assert float(row["mjd_utc"]) == mjd
            assert float(row["amplitude"]) == sample if sample is not None else row["amplitude"] == "nan"
            assert float(row["stored_rms"]) == rms if rms is not None else row["stored_rms"] == "nan"
            if row["status"] == "used":
                np.testing.assert_allclose(float(row["phase"]), ((mjd - ref_mjd) / manual_period) % 1, atol=1e-14)
        used = sorted((float(row["phase"]), float(row["amplitude"]), float(row["effective_uncertainty"]))
                      for row in folded if row["status"] == "used")
        assert used == list(zip(single_cycle["phase"], single_cycle["flux"], single_cycle["rms"], strict=True))
        assert folded[3]["retained_observation_id"] == folded[2]["observation_id"]
        assert folded[5]["channel_count"] == "0"
        browser.click("#close-periodicity")
        assert workspace_state(browser, "light") == before
        print(f"{trace_type}: {len(trials)} trials, 10/12 used rows, linked axes, grid and manual period markers, and all three ZIP members.")

    assert browser.js("return scienceCalls.filter(call => call.endsWith('/search')).length") == 2
    browser.click("#light-workspace-tools [popovertarget=trace-manager]")
    browser.click("#trace-manager-list li:nth-child(2) [name=remove-trace]")
    browser.click("#remove-selected")
    remaining = workspace_state(browser, "light")
    assert remaining["traces"] == [before["traces"][0]]
    assert remaining["selected"] is None and browser.js(hint + "return button.disabled")
    assert remaining["range"] == before["range"]
    browser.key("Escape")
    select_trace(browser, 1)
    browser.click("#analyze-periodicity")
    browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled",
                  "The neighboring trace did not open a fresh snapshot")
    assert browser.js("""
        const trace = document.getElementById('light-workspace-chart').scientificPlot.traces[0];
        return document.getElementById('periodicity-trace').textContent === trace.name &&
            document.getElementById('periodicity-results').hidden &&
            document.getElementById('periodicity-export').disabled &&
            !document.getElementById('periodicity-fold').scientificPlot &&
            scienceCalls.filter(call => call.endsWith('/search')).length === 2;
    """)
    browser.click("#close-periodicity")
    # Remove Last still clears a selected target even when another trace remains.
    browser.click("#tab-dynamic")
    browser.click("#open-velocity-average")
    browser.click("#velocity-average-form [type=submit]")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '2 curves'",
                  "The replacement velocity average did not arrive")
    browser.click("#tab-light")
    select_trace(browser, 2)
    browser.click("#light-workspace-tools [data-remove]")
    assert workspace_state(browser, "light") == {**remaining, "selected": None}
    assert browser.js(hint + """
        return button.disabled && wrapper.tabIndex === 0 && wrapper.getAttribute('aria-describedby') === tip.id;
    """)
    verify_invalidation(browser)
    print("Both offset controls, two cycles, and ZIP export passed with one GLS search per collected trace.")


def verify_invalidation(browser):
    manage = "#light-workspace-tools [popovertarget=trace-manager]"
    ready = "return !document.querySelector('#periodicity-search [type=submit]').disabled"
    browser.js("""
        window.analysisErrors = [];
        for (const type of ["error", "unhandledrejection"]) {
            window.addEventListener(type, e => analysisErrors.push(String(e.message ?? e.reason)));
        }
        const original = window.fetch;
        window.released = [];
        window.fetch = async (url, options) => {
            const response = await original(url, options);
            if (window.delaySearch && String(url).endsWith("/search")) {
                const bytes = await response.arrayBuffer();
                await new Promise(resolve => { window.resumeSearch = resolve; });
                return new Response(bytes, {headers: response.headers});
            }
            if (options?.method === "DELETE" && response.ok) released.push(String(url));
            if (window.delayReceipt && options?.method === "POST" && response.headers.get("content-type").includes("json")) {
                window.delayReceipt = false;
                window.oldSnapshot = (await response.clone().json()).snapshot_id;
                await new Promise(resolve => { window.resumeReceipt = resolve; });
            }
            return response;
        };
    """)
    for delayed in (False, True):
        browser.click("#tab-dynamic")
        for count in (2, 3, 4):
            browser.click("#open-velocity-average")
            browser.click("#velocity-average-form [type=submit]")
            browser.until(f"return document.querySelector('#light-workspace-tools [data-count]').textContent === '{count} curves'",
                          "Missing duplicate collection")
        browser.click("#tab-light")
        select_trace(browser, 2)
        browser.click(manage)
        browser.click("#trace-manager-list li:nth-child(2) input[type=checkbox]")
        browser.click("#trace-manager-list li:first-child [name=remove-trace]")
        browser.key("Escape")
        original = workspace_state(browser, "light")
        browser.js("window.delayReceipt = arguments[0]", delayed)
        browser.click("#analyze-periodicity")
        if delayed:
            browser.until("return !!window.resumeReceipt", "Creation receipt was not intercepted")
        else:
            browser.until(ready, "Hidden B could not be opened")
            browser.click("#periodicity-search [type=submit]")
            wait_fold(browser)
        # A modal makes ordinary pointer input inert. Exercise the same removal handler
        # programmatically while the analysis is still alive.
        browser.js("document.getElementById('remove-selected').click()")
        assert workspace_state(browser, "light")["selected"] == original["traces"][1]
        assert browser.js("return document.getElementById('periodicity-dialog').open")
        if not delayed:
            wait_fold(browser)
        browser.js("""
            document.querySelector('#light-workspace-tools [popovertarget=trace-manager]').click();
            document.querySelector('#trace-manager-list li:first-child [name=remove-trace]').click();
            document.querySelector('#trace-manager-list li:last-child [name=remove-trace]').click();
            document.getElementById('remove-selected').click();
        """)
        remaining = workspace_state(browser, "light")
        assert remaining["selected"] is None and remaining["traces"] == original["traces"][2:3]
        assert browser.js("""
            return !document.getElementById('periodicity-dialog').open &&
                document.getElementById('periodicity-export').disabled &&
                !document.getElementById('periodicity-fold').scientificPlot &&
                document.getElementById('analyze-periodicity').disabled;
        """)
        browser.click("#trace-manager [popovertargetaction=hide]")
        if delayed:
            select_trace(browser, 1)
            browser.click("#analyze-periodicity")
            browser.until(ready, "C could not be opened")
            browser.js("resumeReceipt()")
            browser.until("return released.some(url => url.endsWith(oldSnapshot))", "No late DELETE")
            assert browser.js("return document.getElementById('periodicity-results').hidden")
            browser.click("#periodicity-search [type=submit]")
            wait_fold(browser)
            browser.click("#close-periodicity")
    browser.click("#analyze-periodicity")
    browser.until(ready, "Could not reopen C")
    browser.js("window.delaySearch = true")
    browser.click("#periodicity-search [type=submit]")
    browser.until("return !!window.resumeSearch", "Search was not intercepted")
    browser.js("""
        document.querySelector('#light-workspace-tools [data-clear]').click();
        resumeSearch();
    """)
    browser.until("return released.length >= 4", "Missing periodicity cleanup")
    assert workspace_state(browser, "light")["traces"] == []
    assert browser.js("""
        return !document.getElementById('periodicity-dialog').open &&
            !document.getElementById('periodicity-gls').scientificPlot &&
            document.getElementById('periodicity-results').hidden &&
            document.getElementById('analyze-periodicity').disabled;
    """)
    assert browser.js("return analysisErrors") == []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, default=Path(sys.executable).with_name("rt4fv"))
    parser.add_argument("--firefox", default="firefox")
    args = parser.parse_args()
    http_port, browser_port = free_port(), free_port()
    url = f"http://127.0.0.1:{http_port}/"
    with TemporaryDirectory() as work:
        root = Path(work)
        profile, downloads = root / "profile", root / "downloads"
        profile.mkdir()
        downloads.mkdir()
        (profile / "user.js").write_text(f"""
user_pref("marionette.port", {browser_port});
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 1);
user_pref("network.proxy.no_proxies_on", "localhost, 127.0.0.1");
user_pref("network.trr.mode", 5);
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", {json.dumps(str(downloads))});
user_pref("browser.download.useDownloadDir", true);
user_pref("browser.helperApps.neverAsk.saveToDisk", "application/zip");
""")
        paths = fixtures(root)
        before = hashes([*SAMPLES, *paths])
        with process([str(args.launcher.absolute()), "--no-browser", "--port", str(http_port)], root / "server.log", root):
            with process([args.firefox, "--headless", "--no-remote", "--profile", str(profile),
                          "--marionette", "about:blank"], root / "firefox.log", root):
                def connect():
                    try:
                        with urlopen(url, timeout=.5):
                            return socket.create_connection(("127.0.0.1", browser_port), timeout=.5)
                    except OSError:
                        return None

                with wait_for(connect, "Firefox or rt4fv did not start") as channel:
                    channel.settimeout(45)
                    browser = Browser(channel)
                    browser.command("WebDriver:SetWindowRect", width=1366, height=820)
                    chrome = browser.js("return [outerWidth - innerWidth, outerHeight - innerHeight]")
                    browser.command("WebDriver:SetWindowRect", width=1366 + chrome[0], height=820 + chrome[1])
                    browser.command("WebDriver:Navigate", url=url)
                    verify(browser, downloads, paths)
                    browser.command("WebDriver:DeleteSession")
        assert hashes(before) == before


if __name__ == "__main__":
    main()
