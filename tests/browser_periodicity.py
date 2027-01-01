"""Exercise all collected trace types and all periodicity downloads in Firefox."""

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


def fixtures(directory, start=datetime(2020, 1, 1), mixed_rest=False):
    paths = []
    with fits.open(SAMPLES[0]) as source:
        for i, day in enumerate([0, 2, 5, 5, 7, 12, 17, 26, 34, 73, 78, 89]):
            header = source[1].header.copy()
            header["DATE-OBS"] = (start + timedelta(days=day)).isoformat()
            if mixed_rest:
                hz = 12178594730 if i % 2 else 12178595000
                header.update(FREQ=hz, RESTFRQ=hz, MOLECULE="CH3OH 6668" if i % 2 else "CH3OH 12178")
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


def enter_number(browser, selector, value, *, key="\ue004"):
    browser.click(selector)
    browser.key("a", modifiers=["Control"])
    browser.command("WebDriver:ElementSendKeys", id=browser.element(selector), text=str(value))
    browser.key(key)  # Tab by default


def select_trace(browser, row):
    browser.click("#light-workspace-tools [popovertarget=trace-manager]")
    browser.click(f"#trace-manager-list li:nth-child({row}) input[type=radio]")
    browser.click("#trace-manager [popovertargetaction=hide]")


def wait_fold(browser):
    browser.until("""
        const f = document.getElementById('periodicity-fold-controls').elements;
        const period = Number(f.period_days.value);
        const zero = Number(f.phase_anchor_mjd.value) + Number(f.phase_offset.value) * period;
        return !document.getElementById('periodicity-export').disabled &&
            getComputedStyle(document.getElementById('periodicity-fold')).visibility === 'visible' &&
            document.getElementById('periodicity-fold-status').textContent.startsWith(
                period + ' days · Phase zero at UTC MJD ' + zero);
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


def verify_fold_edits(browser, check, period, anchor, origin, eleven_days):
    """Drive input without change, including edits while the previous fold is in flight."""
    browser.js("""
        window.foldEdits = [];
        window.zipClicks = 0;
        const fetch = window.fetch;
        window.fetch = async (url, options) => {
            if (String(url).endsWith('/fold')) {
                const days = JSON.parse(options.body).period_days;
                foldEdits.push(days);
                if (days === 12) {
                    const response = await fetch(url, options);
                    const bytes = await response.arrayBuffer();
                    await new Promise(resolve => { window.releaseOlder = resolve; });
                    window.olderAborted = options.signal.aborted;
                    return new Response(bytes, {headers: response.headers});
                }
                if (days === 14) return new Response(null, {status: 503});
            }
            return fetch(url, options);
        };
        // ZIP creation is synchronous, even when the file reaches disk later.
        const create = URL.createObjectURL;
        URL.createObjectURL = blob => {
            if (blob.type === 'application/zip') zipClicks++;
            return create.call(URL, blob);
        };
        window.stopTrackingFolds = () => { window.fetch = fetch; URL.createObjectURL = create; };
    """)
    edit = """
        const field = document.querySelector(arguments[0]);
        const button = document.getElementById('periodicity-export');
        const prior = zipClicks;
        for (const value of arguments[1]) {
            field.value = value;
            field.dispatchEvent(new Event('input', {bubbles: true}));
            button.click();
            if (!button.disabled || zipClicks !== prior) return false;
        }
        return getComputedStyle(document.getElementById('periodicity-fold')).visibility === 'hidden';
    """
    assert browser.js(edit, anchor, ["", "-", origin])
    assert check() == eleven_days
    enter_number(browser, period, 19.253187435, key="\ue007")  # Enter
    assert check() != eleven_days
    browser.js("document.querySelector(arguments[0]).focus()", period)
    assert browser.js(edit, period, ["1", "11"])
    browser.key("\ue004")
    assert check() == eleven_days
    edits = browser.js("return foldEdits")
    assert edits[0] == 11 and edits[-2:] == [19.253187435, 11]

    # Neither invalid input nor explicit submission may silently restore an older fold.
    assert browser.js(edit, period, ["", "-", "1e", "0", "-1"])
    browser.click("#periodicity-fold-controls [type=submit]")
    assert browser.js("return foldEdits") == edits
    assert browser.js("return document.getElementById('periodicity-export').disabled")
    assert browser.js(edit, period, ["12"])
    browser.until("return !!window.releaseOlder", "Older fold did not reach the response gate")
    assert browser.js(edit, period, ["13", "15", "11"])
    assert check() == eleven_days
    browser.js("releaseOlder()")
    browser.until("return window.olderAborted", "Superseded request was not aborted")
    assert check() == eleven_days
    assert browser.js("return foldEdits") == edits + [12, 11]

    assert browser.js(edit, period, ["14"])
    browser.until("return document.getElementById('periodicity-fold-status').textContent.includes('503')",
                  "Missing failed fold")
    assert browser.js("return document.getElementById('periodicity-export').disabled")
    assert browser.js(edit, period, ["11"])
    assert check() == eleven_days

    # An edit with no event at all must still fail the final export check.
    assert browser.js("""
        const prior = zipClicks;
        document.querySelector('[name=phase_offset]').value = '0.125';
        document.getElementById('periodicity-export').click();
        return zipClicks === prior && document.getElementById('periodicity-export').disabled;
    """)
    assert check() == eleven_days
    browser.js("stopTrackingFolds()")
    print("11-day ZIP, input-only anchor, invalid edits, superseded response, HTTP 503 and recovery passed")


def verify_normalization(browser, downloads, kind, original, search_tables, screenshots):
    toggle = "#periodicity-normalize-each-cycle"
    period = "#periodicity-fold-controls [name=period_days]"
    anchor = "#periodicity-fold-controls [name=phase_anchor_mjd]"
    plot = "const p = document.getElementById('periodicity-fold').scientificPlot;"
    assert browser.js("""
        const n = document.querySelector(arguments[0]);
        n.closest('section').scrollIntoView({block: 'end'});
        return n.checkVisibility() && !n.checked && n.parentNode.textContent.trim() === 'Normalize each cycle (min–max)';
    """, toggle)
    before = folded_plot(browser)
    unit = browser.js(plot + "return p.frame.labels.y.title")
    count = browser.js("return scienceCalls.filter(u => u.endsWith('/search')).length")
    if screenshots and kind == "single_velocity":
        browser.screenshot(screenshots / "online-physical.png")

    def check():
        wait_fold(browser)
        assert browser.js(plot + "return p.frame.labels.y.title") == "Normalized value [0–1]"
        scan, sampling, (meta, rows) = download(browser, downloads)
        assert (scan, sampling) == search_tables and len(rows) == len(original)
        for key in ("search_id", "dataset_id", "revision", "curve_label", "source_type", "polarization",
                    "velocity_selection", "weighted", "calibration", "calibration_fraction",
                    "minimum_period_days", "maximum_period_days", "samples_per_peak"):
            assert meta[key] == scan[0][key] == sampling[0][key]
        assert meta["curve_label"] == browser.js("return document.getElementById('periodicity-trace').title")
        values = browser.js("""
            const f = document.getElementById('periodicity-fold-controls').elements;
            return [Number(f.period_days.value), Number(f.phase_anchor_mjd.value), Number(f.phase_offset.value)];
        """)
        assert [meta["period_days"], meta["phase_anchor_mjd"], meta["phase_offset"]] == values
        assert meta["phase_reference_mjd"] == values[1] + values[0] * values[2]
        assert meta["source_type"] == kind and "cycle_boundary" in meta
        groups = {}
        for i, (row, old) in enumerate(zip(rows, original, strict=True)):
            assert all(row[k] == old[k] for k in old if k != "phase")
            assert int(row["source_index"]) == i
            assert int(row["observation_number"]) == i + (2 if kind == "velocity_integral" else 1)
            if row["status"] == "excluded":
                assert row["normalized_value"] == "nan" and row["normalization_reason"] == "excluded"
                continue
            t = float(row["mjd_utc"])
            expected_phase = ((t - meta["phase_reference_mjd"]) / meta["period_days"]) % 1
            np.testing.assert_allclose(float(row["phase"]), expected_phase, atol=1e-14)
            k = int(np.floor((t - meta["phase_anchor_mjd"]) / meta["period_days"]))
            assert int(row["cycle_index"]) == k
            groups.setdefault(k, []).append(float(row["amplitude"]))
        points = []
        for row in rows:
            if row["status"] == "excluded":
                continue
            group = groups[int(row["cycle_index"])]
            lo, hi = min(group), max(group)
            assert int(row["cycle_count"]) == len(group)
            assert float(row["cycle_min"]) == lo and float(row["cycle_max"]) == hi
            assert float(row["cycle_range"]) == hi - lo
            if hi == lo:
                assert row["normalization_reason"] == ("singleton" if len(group) == 1 else "constant")
                assert row["normalized_value"] == "nan"
                assert row["normalized_stored_uncertainty"] == row["normalized_effective_uncertainty"] == "nan"
                continue
            y = (float(row["amplitude"]) - lo) / (hi - lo)
            sigma = float(row["effective_uncertainty"]) / (hi - lo)
            assert float(row["normalized_value"]) == y
            assert float(row["normalized_stored_uncertainty"]) == float(row["stored_rms"]) / (hi - lo)
            assert float(row["normalized_effective_uncertainty"]) == sigma
            points.append((float(row["phase"]), y, sigma, row["observation_id"]))
        points.sort(key=lambda x: x[0])
        graph = folded_plot(browser)
        repeats = int(graph["range"][1])
        assert graph["flux"] == [pt[1] for pt in points] * repeats
        assert graph["rms"] == [pt[2] for pt in points] * repeats
        assert graph["phase"][:len(points)] == [pt[0] for pt in points]
        if points:
            tip = browser.js(plot + "return p.traces[0].sampleDetails(p.traces[0].y.length-1)")
            assert points[-1][-1] in tip and "Cycle" in tip
        else:
            assert browser.js("return document.getElementById('periodicity-fold-status').textContent.includes('No cycle')")
        return [{k: v for k, v in row.items() if k != "phase"} for row in rows]

    browser.click(toggle)
    initial = check()
    assert folded_plot(browser)["flux"] != before["flux"]
    if screenshots and kind == "single_velocity":
        browser.js("document.getElementById('periodicity-fold').scrollIntoView({block: 'end'})")
        browser.screenshot(screenshots / "online-normalized.png")
    browser.click(toggle)
    wait_fold(browser)
    assert folded_plot(browser) == before and browser.js(plot + "return p.frame.labels.y.title") == unit

    # Deliver a normalized response after the user has switched back.
    browser.js("""
        const original = window.fetch;
        window.fetch = async (...args) => {
            if (!String(args[0]).endsWith('/fold')) return original(...args);
            window.fetch = original;
            const response = await original(...args);
            const bytes = await response.arrayBuffer();
            await new Promise(resolve => { window.releaseFold = resolve; });
            return new Response(bytes, {headers: response.headers});
        };
    """)
    browser.click(toggle)
    browser.until("return !!window.releaseFold", "Failed to intercept fold")
    browser.click(toggle)
    wait_fold(browser)
    browser.js("releaseFold(); delete window.releaseFold;")
    assert folded_plot(browser) == before
    browser.click(toggle)
    wait_fold(browser)
    phase = folded_plot(browser)["phase"]
    start, end = browser.js("""
        const s = document.getElementById('periodicity-offset-slider');
        s.scrollIntoView({block: 'center'});
        const r = s.getBoundingClientRect();
        return [.2, .65].map(f => [Math.round(r.left + f * r.width), Math.round(r.top + r.height / 2)]);
    """)
    gesture(browser, start, end)
    assert check() == initial and folded_plot(browser)["phase"] != phase
    browser.click("#periodicity-two-cycles")
    assert check() == initial
    browser.click("#periodicity-two-cycles")
    enter_number(browser, period, 11)
    changed = check()
    assert browser.js("return Number(document.querySelector(arguments[0]).value)", period) == 11
    assert changed != initial
    new_anchor = float(original[0]["mjd_utc"]) + 13
    enter_number(browser, anchor, new_anchor)
    assert check() != changed
    assert browser.js("return Number(document.querySelector(arguments[0]).value)", anchor) == new_anchor
    assert browser.js("return Number(document.querySelector('[name=phase_offset]').value)") == 0
    if kind == "single_velocity":
        verify_fold_edits(browser, check, period, anchor, new_anchor - 13, changed)
    enter_number(browser, period, .5)
    check()
    assert not folded_plot(browser)["flux"]
    browser.click(toggle)
    wait_fold(browser)
    assert folded_plot(browser)["flux"]
    assert browser.js("return scienceCalls.filter(u => u.endsWith('/search')).length") == count
    print(kind, "normalized plot, offset, cycles, anchor, errors, empty state, cancelled fold and ZIP passed")


def verify_constant_cycle(browser, downloads, paths):
    # Repeat the day-78 measurement at day 89 on a disposable copy. Both are in cycle 6.
    repeated = paths[-1].with_name("repeated.fits")
    with fits.open(paths[-2]) as source:
        source[1].header["DATE-OBS"] = fits.getval(paths[-1], "DATE-OBS", ext=1)
        source.writeto(repeated)
    upload(browser, [*paths[:-1], repeated])
    browser.zoom_channel(1245)
    browser.heatmap_click(0, 1245, button=2)
    browser.add_sample("light")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '1 curve'",
                  "Missing constant-cycle fixture")
    browser.heatmap_click(1, 1246, button=2)
    browser.add_sample("light")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '2 curves'",
                  "Missing neighboring trace")
    browser.click("#tab-light")
    select_trace(browser, 1)
    browser.click("#analyze-periodicity")
    browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled", "Trace not ready")
    browser.click("#periodicity-search [type=submit]")
    wait_fold(browser)
    enter_number(browser, "#periodicity-search [name=minimum_period_days]", 4)
    assert browser.js("""
        return document.getElementById('periodicity-export').disabled &&
            document.getElementById('periodicity-results').hidden;
    """)
    browser.click("#periodicity-search [type=submit]")
    wait_fold(browser)
    enter_number(browser, "#periodicity-fold-controls [name=period_days]", 13)
    wait_fold(browser)
    browser.click("#periodicity-normalize-each-cycle")
    wait_fold(browser)
    (scan, _), (window, _), (meta, rows) = download(browser, downloads)
    assert all(m["minimum_period_days"] == 4 for m in (scan, window, meta))
    assert meta["period_days"] == 13 and meta["cycle_summary"]["constant"] == 1
    assert meta["cycle_summary"]["singleton"] > 0
    assert rows[-1]["amplitude"] == rows[-2]["amplitude"]
    for row in rows[-2:]:
        assert row["cycle_index"] == "6" and row["normalization_reason"] == "constant"
        assert row["normalized_value"] == row["normalized_effective_uncertainty"] == "nan"
        assert row["normalized_stored_uncertainty"] == "nan"
    # The modal normally prevents clicking the neighboring source.
    neighbor = workspace_state(browser, "light")["traces"][1]
    browser.js("document.querySelector(arguments[0]).click()", f'.light-key[data-source="{neighbor}"]')
    assert workspace_state(browser, "light")["selected"] == neighbor
    assert browser.js("""
        return !document.getElementById('periodicity-dialog').open &&
            document.getElementById('periodicity-export').disabled;
    """)
    browser.pointer([{"type": "pointerMove", "x": 1, "y": 1, "origin": "viewport"}])
    browser.click("form[action$='/close_dataset'] button")
    print("New search bounds, constant and singleton cycle ZIP passed")


def verify(browser, downloads, paths, screenshots, mixed_rest=False):
    upload(browser, paths)
    if mixed_rest:
        notice = browser.js("return document.getElementById('mixed-rest').innerText")
        assert "CH3OH 12178 · 2 REST values · Δ270 Hz (~6.65 m/s equivalent)" in notice
    assert browser.js("return document.getElementById('mask-gaps').checked")
    browser.zoom_channel(1245)
    browser.heatmap_click(0, 1245, exact=True)
    browser.heatmap_click(0, 1245, button=2)
    browser.add_sample("light")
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
            tip.textContent === 'Select a curve with available samples in the legend or Manage traces…';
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
        original = workspace_state(browser, "light")
        key = f'#light-workspace-chart .light-key[data-source="{original["traces"][index]}"]'
        browser.until(f"return !!document.querySelector('{key}')", "Missing measured key")
        browser.click(key)
        browser.until(f"""return document.querySelector('{key}').getAttribute("aria-pressed") === "true" """,
                      "Clicked source not indicated")
        assert workspace_state(browser, "light") == {**original, "selected": original["traces"][index]}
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
        browser.click("#periodicity-expand")
        browser.until("""
            const dialog = document.querySelector('#periodicity-dialog');
            const plot = document.querySelector('#periodicity-fold');
            const rect = plot.getBoundingClientRect();
            return rect.top >= dialog.getBoundingClientRect().top && rect.bottom <= innerHeight &&
                rect.height > 0 && Math.abs(rect.height - plot.scientificPlot.frame.height) < 2;
        """, "Expanded phase did not fit")
        browser.click("#periodicity-expand")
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
        verify_normalization(browser, downloads, trace_type, folded,
                             ((gls_metadata, trials), (window_metadata, window)), screenshots)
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
        const label = document.getElementById('periodicity-trace').textContent;
        return label.startsWith('[' + (Number(trace.id)+1) + '] ') && label.includes(trace.name) &&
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
    browser.option("light-options", "[data-remove]")
    assert workspace_state(browser, "light") == {**remaining, "selected": None}
    assert browser.js(hint + """
        return button.disabled && wrapper.tabIndex === 0 && wrapper.getAttribute('aria-describedby') === tip.id;
    """)
    verify_invalidation(browser)
    verify_profile_keys(browser)
    print("Both offset controls, two cycles, and ZIP export passed with one GLS search per collected trace.")


def verify_profile_keys(browser):
    """The synthetic S2 line has no half-height crossing inside this interval."""
    browser.click("#tab-dynamic")
    browser.click("#open-velocity-integral")
    browser.js("""
        const f = document.getElementById('velocity-average-form').elements;
        f.lower.value = -4.25;
        f.upper.value = -3.90;
        for (const q of f.quantity) q.checked = true;
    """)
    browser.click("#velocity-average-form [type=submit]")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '4 curves'",
                  "S2 quantities not collected")
    browser.click("#tab-light")
    browser.js("""
        const layout = document.getElementById("light-layout");
        layout.value = "stacked";
        layout.dispatchEvent(new Event('change'));
    """)
    browser.until("return document.querySelectorAll('#light-panels .light-key').length === 4",
                  "Missing stacked keys")
    source = "return document.getElementById('light-source').textContent"
    for name in ("Velocity centroid", "Peak velocity (Vmax)", "FWHM", "Integral"):
        selector = f'#light-panels .light-key[title*="{name}"]'
        if name == "Velocity centroid":
            browser.js("document.querySelector(arguments[0]).focus()", selector)
            browser.key(" ")
        else:
            browser.click(selector)
        browser.until(f"""return document.querySelector('{selector}').getAttribute("aria-pressed") === "true" """,
                      f"No selected {name} key")
        label = browser.js(source)
        assert f"{name} · I · [-4.25, -3.9] km/s" in label
        assert ("No available samples" in label) == (name == "FWHM")
        assert browser.js("return document.getElementById('analyze-periodicity').disabled") == (name == "FWHM")
        assert not workspace_state(browser, "light")["hidden"]
    browser.click("#light-sampling")
    assert len(browser.js("return document.getElementById('sampled-epochs').textContent").splitlines()) == 12
    browser.click("#sampling-dialog button")
    browser.js("""
        const layout = document.getElementById("light-layout");
        layout.value = "single";
        layout.dispatchEvent(new Event('change'));
    """)
    browser.option("light-options", "[data-clear]")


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
                window.delaySearch = false;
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
        assert "Hidden" in browser.js("return document.getElementById('light-source').textContent")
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


def verify_integrals(browser, downloads, paths, *, genuine, panels=None):
    from browser_smoke import download as export_table

    manage = "#light-workspace-tools [popovertarget=trace-manager]"
    plot = "const p = document.getElementById('light-workspace-chart').scientificPlot;"
    form = "#velocity-average-form"
    browser.click("#tab-dynamic")
    browser.js("""
        window.integralErrors = [];
        for (const event of ["error", "unhandledrejection"])
            window.addEventListener(event, e => integralErrors.push(String(e.message ?? e.reason)));
        const original = window.fetch;
        window.fetch = async (url, options) => {
            if (String(url).endsWith('/periodicity') && options?.method === 'POST')
                window.inputSnapshot = JSON.parse(options.body);
            const response = await original(url, options);
            if (window.holdIntegral && String(url).includes('/integrated-light-curve?')) {
                const bytes = await response.arrayBuffer();
                await new Promise(resolve => { window.releaseIntegral = resolve; });
                return new Response(bytes, {headers: response.headers});
            }
            return response;
        };
    """)
    browser.click("#reset-zoom")
    browser.heatmap_click(0, 1024, button=2)
    browser.add_sample("light")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '1 curve'",
                  "Single velocity missing")
    windows = [(-4.25, -3.9), (-2.7, -2.25), (-8., 3.)]

    def add(window, count, integral=True, pol="I"):
        browser.click("#open-velocity-integral" if integral else "#open-velocity-average")
        assert browser.js("""
            const f = document.getElementById('velocity-average-form').elements;
            if (arguments[2]) {
                const x=document.getElementById("dynamic-spectrum-chart").scientificPlot.x;
                if (f.timeMode.value !== "full" || x.length !== arguments[3]) return false;
                f.timeMode.value="custom";
                f.startMjd.value=x[1]; f.endMjd.value=x.at(-2);
                f.timeMode.dispatchEvent(new Event("change",{bubbles:true}));
                f.polarization.value = arguments[4];
            }
            f.lower.value = arguments[0];
            f.upper.value = arguments[1];
            return true;
        """, *window, integral, len(paths), pol)
        browser.click(f"{form} [type=submit]")
        if count:
            browser.until(f"""
                return !document.getElementById('velocity-average-dialog').open &&
                    document.querySelector('#light-workspace-tools [data-count]').textContent === '{count} curves';
            """, "Collection did not grow")

    add(windows[0], 2, integral=False)
    browser.click("#tab-light")
    browser.click("#light-workspace-chart [data-plot-action=in]")
    ordinary = workspace_state(browser, "light")
    assert browser.js(plot + "return p.traces.map(t => t.operation)") == ["single_velocity", "velocity_average"]
    browser.click("#tab-dynamic")
    for n, window in enumerate(windows, 3):
        add(window, n)
    browser.click("#tab-light")
    browser.until(plot + "return p.traces.length === 3", "Integrated traces missing")
    unit = None if genuine else "Jy km/s"
    title = browser.js(plot + "return p.frame.labels.y.title")
    assert "Integrated flux density" in title and (unit or "undeclared") in title
    traces = browser.js(plot + """
        return p.traces.map(t => [t.id, t.operation, [...t.x], [...t.y], [...t.error], t.sampleDetails(0)]);
    """)
    assert len({t[0] for t in traces}) == 3 and all(t[1] == "velocity_integral" for t in traces)
    def switch_group(index):
        browser.js("""
            const g = document.getElementById('light-group');
            g.selectedIndex = arguments[0];
            g.dispatchEvent(new Event('change'));
        """, index)

    switch_group(0)
    assert workspace_state(browser, "light") == ordinary
    switch_group(1)
    browser.click("#light-workspace-chart [data-plot-action=in]")
    zoom = workspace_state(browser, "light")["range"]
    browser.click(manage)
    browser.click("#trace-manager-list li:nth-child(5) input[type=checkbox]")
    browser.key("Escape")
    assert workspace_state(browser, "light")["range"] == zoom
    hidden = workspace_state(browser, "light")
    switch_group(0)
    switch_group(1)
    assert workspace_state(browser, "light") == hidden
    browser.click("#reset-zoom")
    assert browser.js(plot + """
        const [lo, hi] = p.frame.range.y;
        return p.traces.slice(0,2).every(t => t.y.every((y,i) => !Number.isFinite(y) ||
            (lo <= y - t.error[i] && y + t.error[i] <= hi)));
    """)
    with ZipFile(export_table(browser, downloads, "light", "csv", include_iso=True)) as bundle:
        names = bundle.namelist()
        assert len(names) == 5 and "_averaged_velocity_" in names[1]
        tables = [list(DictReader(StringIO(bundle.read(name).decode()))) for name in names[2:]]
        assert all("_integrated_velocity_" in name for name in names[2:])
    for window, table, (_, _, times, samples, errors, details) in zip(windows, tables, traces, strict=True):
        assert len(table) == len(paths) - 2
        assert details.startswith(table[0]["native_channel_count"] + " native channel")
        for row, t, y, error in zip(table, times, samples, errors, strict=True):
            assert (float(row["velocity_min_km_s"]), float(row["velocity_max_km_s"])) == window
            assert float(row["MJD_UTC"]) == t
            assert float(row["I"]) == y if y is not None else row["I"] == "nan"
            assert float(row["I_error"]) == error if error is not None else row["I_error"] == "nan"
            assert row["value_unit"] == (unit or "undeclared_amplitude_unit*km/s")
        print(window, len(table), "epochs,", samples.count(None), "missing, export matched plotted values and RMS")

    select_trace(browser, 3)
    if panels:
        from browser_light_panels import verify_panels
        verify_panels(browser, downloads, panels)
    browser.click("#analyze-periodicity")
    browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled", "Integral rejected")
    snapshot = browser.js("return inputSnapshot")
    assert snapshot["source_type"] == "velocity_integral" and snapshot["unit"] == unit
    assert [snapshot[key] for key in ("mjd", "amplitude", "rms")] == traces[0][2:5]
    assert snapshot["observation_ids"] == [row["observation_id"] for row in tables[0]]
    browser.click("#periodicity-search [type=submit]")
    wait_fold(browser)
    (meta, trials), (window_meta, window), (fold_meta, folded) = download(browser, downloads)
    assert meta["curve_label"] == window_meta["curve_label"] == fold_meta["curve_label"] == snapshot["label"]
    assert meta["curve_label"] == browser.js("return document.getElementById('periodicity-trace').title")
    assert len(trials) == len(window) and meta["integrated_unit"] == unit and meta["source_type"] == "velocity_integral"
    assert meta["observation_range"] == snapshot["observation_range"]
    for row, orig in zip(folded, tables[0], strict=True):
        assert row["observation_id"] == orig["observation_id"]
        assert row["channel_count"] == orig["native_channel_count"]
        assert float(row["rest_frequency_hz"]) == float(orig["rest_frequency_hz"])
        for a, b in [("amplitude", "I"), ("stored_rms", "I_error"), ("sampled_velocity_min_km_s", "sampled_min_km_s"),
                     ("sampled_velocity_max_km_s", "sampled_max_km_s")]:
            np.testing.assert_equal(float(row[a]), float(orig[b]))
    # Equal phases retain chronological order, even when their fluxes differ.
    used = [(float(row["phase"]), float(row["amplitude"]), float(row["effective_uncertainty"]))
            for row in folded if row["status"] == "used"]
    used.sort(key=lambda point: point[0])
    chart = folded_plot(browser)
    assert used == list(zip(chart["phase"], chart["flux"], chart["rms"], strict=True))
    print(len(trials), "integral GLS trials,", len(used), "folded epochs, matching source identities")
    if not genuine:
        verify_normalization(browser, downloads, "velocity_integral", folded,
                             ((meta, trials), (window_meta, window)), None)
        browser.click("#periodicity-row-summary")
        browser.until("return document.querySelector('#periodicity-exclusions').textContent.includes('epoch-05.fits')",
                      "Subset exclusions used the wrong observation")
    # Repeat on the same captured slice. Wait for the new fold before downloading again.
    browser.click("#periodicity-search [name=calibration]")
    assert browser.js("""
        return document.getElementById('periodicity-export').disabled &&
            document.getElementById('periodicity-results').hidden;
    """)
    enter_number(browser, "#periodicity-search [name=calibration_percent]", 12)
    for weighted in (True, False):
        if not weighted:
            browser.click("#periodicity-search [name=weighted]")
        browser.click("#periodicity-search [type=submit]")
        browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled",
                      "Recomputing the integral search did not finish")
        wait_fold(browser)
        (settings, _), _, (_, rows) = download(browser, downloads)
        assert settings["search_id"] != meta["search_id"] and settings["weighted"] == weighted
        assert settings["calibration"] and settings["calibration_fraction"] == .12
        assert [row["observation_id"] for row in rows] == snapshot["observation_ids"]
        admitted = [row for row in rows if row["status"] == "used"]
        assert len(admitted) == len(used)
        sigma = np.hypot([float(row["stored_rms"]) for row in admitted],
                         [.12 * float(row["amplitude"]) for row in admitted])
        weights = sigma ** -2 if weighted else np.ones(len(admitted))
        np.testing.assert_allclose([float(row["effective_uncertainty"]) for row in admitted], sigma, rtol=2e-15)
        np.testing.assert_allclose([float(row["weight"]) for row in admitted], weights / weights.sum(), rtol=1e-13)
        np.testing.assert_equal(sorted(folded_plot(browser)["flux"]), sorted(value for _, value, _ in used))
    if panels:
        assert browser.js("""
            const layout = document.getElementById("light-layout"), snapshot = window.inputSnapshot;
            const requests = panelRequests.length;
            for (const value of ["grid", "single"]) {
                layout.value = value;
                layout.dispatchEvent(new Event("change"));
            }
            return snapshot === window.inputSnapshot && panelRequests.length === requests &&
                document.getElementById("periodicity-dialog").open;
        """)
    # Exercise batch removal of an active source while the modal keeps ordinary pointer input inert.
    browser.js("""
        document.querySelector('#light-workspace-tools [popovertarget=trace-manager]').click();
        for (const n of [3,5]) document.querySelector('#trace-manager-list li:nth-child('+n+') [name=remove-trace]').click();
        document.getElementById('remove-selected').click();
    """)
    assert browser.js(plot + """
        return !document.getElementById('periodicity-dialog').open && document.getElementById('analyze-periodicity').disabled &&
            p.traces.length === 1 && p.traces[0].id === arguments[0] && !p.selectedTrace && !p.hidden.size;
    """, traces[1][0])
    browser.key("Escape")
    browser.option("light-options", "[data-remove]")
    assert workspace_state(browser, "light")["traces"] == ordinary["traces"]
    assert workspace_state(browser, "light")["range"] == ordinary["range"]
    browser.click("#tab-dynamic")
    add(windows[0], 3, pol="V")
    browser.click("#tab-light")
    assert browser.js(plot + "return p.traces[0].name.includes('Integral · V')")
    browser.option("light-options", "[data-clear]")
    browser.click("#tab-dynamic")
    assert browser.js("return integralErrors") == []
    browser.js("window.holdIntegral = true")
    add(windows[0], None)
    browser.until("return !!window.releaseIntegral", "No delayed integral")
    browser.click("#cancel-velocity-average")
    browser.click("#open-loader")
    browser.files(*SAMPLES[:2])
    old = browser.js("return document.getElementById('viewer').dataset.datasetUrl")
    browser.js("""
        const send = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.send = function (...args) {
            send.apply(this, args);
            releaseIntegral();
        };
    """)
    browser.click("#submit-files")
    browser.until("return document.querySelectorAll('#observation-options option').length === 2", "No replacement")
    assert browser.js("return document.getElementById('viewer').dataset.datasetUrl") != old
    browser.click("#tab-light")
    browser.until(plot + "return p?.traces.length === 0 && !p.selectedTrace", "Stale integrated collection")
    if panels:
        assert browser.js("""
            return !document.querySelector("#light-panels section") &&
                document.getElementById("light-layout").value === "single" &&
                document.getElementById("export-figure").disabled;
        """)
    print("PASS. Integrated group, visibility, batch removal, periodicity cleanup and delayed replacement.")


def verify_epochs(browser, paths):
    """RT4-016. Compare the native renderer and linked previews with the FITS files."""
    from ncu_salsa_rt4 import FitsSpectrum

    rows = sorted((FitsSpectrum(str(p)) for p in paths), key=lambda r: r.mjd)
    upload(browser, paths)
    actual = browser.js("""
        const plot = document.querySelector('#dynamic-spectrum-chart').scientificPlot;
        return [[...plot.x], [...plot.data.observation_ids],
                [...document.querySelector('#observation-options').options].map(o => [o.value, o.text])];
    """)
    assert actual[0] == [r.mjd for r in rows]
    assert len(set(actual[1])) == len(rows) and actual[1] == [o[0] for o in actual[2]]
    for i, row in enumerate(rows):
        stamp = row.isotime.replace("T", " ")
        assert stamp in actual[2][i][1]
        if not stamp.startswith("2038-01-19"):
            continue
        browser.click("#open-observations")
        browser.js("""
            const option = document.querySelector('#observation-options');
            option.selectedIndex = arguments[0];
            option.form.requestSubmit();
        """, i)
        browser.until("""
            const chart = id => document.getElementById(id).scientificPlot;
            const m = chart('dynamic-spectrum-chart'), s = chart('spectrum-chart'), l = chart('light-curve-chart');
            const i = INDEX, point = m.sample(m.selection);
            return m.selection.column === i && s.traces[0]?.name.startsWith(`[${i}] `) &&
                l.marker?.x === m.x[i] && l.marker.y === point && s.marker?.y === point;
        """.replace("INDEX", str(i)), "Selected UTC and linked native samples differ")
        assert stamp in browser.js("return document.querySelector('#observation-readout').textContent")
    print("PASS. Native MJD, IDs, labels and linked selections", len(rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, default=Path(sys.executable).with_name("rt4fv"))
    parser.add_argument("--firefox", default="firefox")
    parser.add_argument("--mixed-rest", action="store_true", help="Alternate historical X settings on synthetic epochs")
    parser.add_argument("--start-utc", type=datetime.fromisoformat, default=datetime(2020, 1, 1))
    parser.add_argument("--observations", type=Path, help="Run integrated workflow on a monitoring directory")
    parser.add_argument("--time-series", type=Path, help="Verify RT4-016 boundary FITS and exit")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--panels", type=Path, help="Exercise multi-panel figures and save artifacts here")
    parser.add_argument("--profiles", type=Path, help="Run the Cep A profile workflow and save figures here")
    parser.add_argument("--profile-window", nargs=2, type=float, metavar=("LOW", "HIGH"),
                        help="Check a monitoring interval with detections on both sides of a gap")
    parser.add_argument("--dpr", type=float)
    args = parser.parse_args()
    if args.panels:
        args.panels.mkdir(parents=True, exist_ok=True)
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    http_port, browser_port = free_port(), free_port()
    url = f"http://127.0.0.1:{http_port}/"
    with TemporaryDirectory() as work:
        root = Path(work)
        profile, downloads = root / "profile", root / "downloads"
        profile.mkdir()
        downloads.mkdir()
        (profile / "user.js").write_text(f"""
user_pref("marionette.port", {browser_port});
user_pref("layout.css.devPixelsPerPx", "{args.dpr or -1}");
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
user_pref("browser.helperApps.neverAsk.saveToDisk", "application/zip,application/pdf,image/png");
user_pref("pdfjs.disabled", true);
""")
        directory = args.time_series or args.observations
        paths = sorted(directory.resolve().glob("*.fits")) if directory else fixtures(root, args.start_utc, args.mixed_rest)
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
                    if args.time_series:
                        verify_epochs(browser, paths)
                    elif args.observations:
                        upload(browser, paths)
                    else:
                        verify_constant_cycle(browser, downloads, paths)
                        verify(browser, downloads, paths, args.screenshots, args.mixed_rest)
                    if args.profiles:
                        from browser_profiles import verify_profiles
                        verify_profiles(browser, downloads, args.profiles, len(paths), args.profile_window)
                    elif not args.time_series:
                        verify_integrals(browser, downloads, paths, genuine=bool(args.observations), panels=args.panels)
                    browser.command("WebDriver:DeleteSession")
        assert hashes(before) == before


if __name__ == "__main__":
    main()
