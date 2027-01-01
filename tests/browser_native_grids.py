"""Verify native axes and downloads in Firefox against the normal rt4fv launcher."""

import argparse
from csv import DictReader
from datetime import datetime, timedelta
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from astropy.io import fits
from ncu_salsa_rt4 import FitsSpectrum
from ncu_salsa_rt4.noise import CLIPPED_NOISE, fits_noise
import numpy as np

from browser_analysis import verify as compatible_analysis
from browser_smoke import Browser, PLOTS_READY, SAMPLES, download, free_port, process, wait_for
from browser_traces import verify as verify_collected


def fixtures(directory):
    paths = []
    with fits.open(SAMPLES[0]) as source:
        table = source[1]
        for name, days, count, shift, bandwidth in (
            ("a-reference", 0, 801, 0, 1),
            ("b-duplicate", 0, 875, 5, 0.9),
            ("c-uncovered", 29, 765, 100, 0.75),
            ("d-return", 59, 701, -7, 0.8),
            ("e-late", 90, 821, 1, 1.15),
        ):
            header = table.header.copy()
            header["DATE-OBS"] = (datetime(2020, 1, 1) + timedelta(days=days)).isoformat()
            header["DOPP_VTO"] += shift
            header["FRQ_RANG"] *= bandwidth
            path = directory / f"{name}.fits"
            reduced = fits.BinTableHDU(data=table.data[:count].copy(), header=header)
            reduced.header["TUNIT1"] = "Jy"
            reduced.header["TUNIT2"] = "Jy"
            fits.HDUList([source[0], reduced]).writeto(path)
            paths.append(path)
    return paths


def hashes(paths):
    return {path: sha256(path.read_bytes()).hexdigest() for path in paths}


def upload(browser, paths):
    browser.files(*paths)
    browser.click("#submit-files")
    browser.until(PLOTS_READY, "The three scientific plots did not render")


def read_csv(path):
    with path.open(newline="") as stream:
        return list(DictReader(stream))


def assert_year_axis(browser, chart_id):
    axis = browser.js(r"""
        const f = document.getElementById(arguments[0]).scientificPlot.frame;
        const fill = f.ink.fillText;
        const labels = [];
        f.ink.fillText = function (text, x, y, ...rest) {
            if (y < f.rect.top && (text === 'Year' || /^\d{4}$/.test(text))) labels.push([text, x]);
            fill.call(this, text, x, y, ...rest);
        };
        try {
            f.full = true;
            f.draw();
        } finally {
            delete f.ink.fillText;
        }
        return {labels, range: f.range.x, left: f.rect.left, right: f.rect.right, primary: f.labels.x.title};
    """, chart_id)
    assert axis["primary"] == "Time (MJD UTC)"
    assert axis["labels"][0][0] == "Year", axis
    expected = []
    low, high = axis["range"]
    for year in range(2018, 2024):
        mjd = (datetime(year, 1, 1) - datetime(1858, 11, 17)).days
        if low <= mjd <= high:
            x = axis["left"] + (mjd - low) / (high - low) * (axis["right"] - axis["left"])
            expected.append((str(year), x))
    drawn = axis["labels"][1:]
    assert [year for year, _ in drawn] == [year for year, _ in expected], axis
    np.testing.assert_allclose([x for _, x in drawn], [x for _, x in expected], atol=1e-10, rtol=0)
    return axis["range"]


def verify_year_display(browser, url):
    browser.command("WebDriver:SetWindowRect", width=1366, height=820)
    browser.command("WebDriver:Navigate", url=url)
    browser.until(PLOTS_READY, "The multi-year plots did not render")
    map_id, preview_id = "dynamic-spectrum-chart", "light-curve-chart"
    initial = assert_year_axis(browser, map_id)
    assert assert_year_axis(browser, preview_id) == initial
    browser.click(f"#{map_id} [data-plot-action=in]")
    zoomed = assert_year_axis(browser, map_id)
    assert zoomed[0] > initial[0] and assert_year_axis(browser, preview_id) == zoomed

    start = browser.js("""
        const node = document.getElementById(arguments[0]);
        const f = node.scientificPlot.frame, r = node.getBoundingClientRect();
        return [Math.round(r.left + (f.rect.left + f.rect.right) / 2),
                Math.round(r.top + (f.rect.top + f.rect.bottom) / 2)];
    """, map_id)
    browser.pointer([{"type": "pointerMove", "x": start[0], "y": start[1]},
                     {"type": "pointerDown", "button": 1},
                     {"type": "pointerMove", "x": start[0] - 25, "y": start[1], "duration": 120},
                     {"type": "pointerUp", "button": 1}])
    panned = assert_year_axis(browser, map_id)
    assert panned[0] > zoomed[0] and assert_year_axis(browser, preview_id) == panned
    browser.click("#reset-zoom")
    assert assert_year_axis(browser, map_id) == assert_year_axis(browser, preview_id) == initial

    browser.zoom_channel(1245)
    x, y = browser.js("""
        const node = document.getElementById(arguments[0]);
        const p = node.scientificPlot, r = node.getBoundingClientRect();
        const column = 3;
        // The hit is a week after acquisition, within the irregular time cell.
        return [Math.round(r.left + p.frame.x.toPixel(p.x[column] + 7)),
                Math.round(r.top + p.frame.y.toPixel(p.rows[column].centers[1245]))];
    """, map_id)
    browser.pointer([{"type": "pointerMove", "x": x, "y": y},
                     {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}])
    spectrum = FitsSpectrum(str(SAMPLES[3]))
    expected = f"{spectrum.sourcename} · 2022-03-15 14:31:50 UTC · MJD {spectrum.mjd:.5f}"
    assert browser.js("return document.getElementById('observation-readout').textContent") == expected

    browser.heatmap_click(3, 1245, button=2)
    browser.add_sample("light")
    browser.click("#tab-light")
    browser.until("""
        const p = document.getElementById('light-workspace-chart').scientificPlot;
        return p?.traces.length === 1 && p.frame.rect;
    """, "The collected light curve did not render")
    assert_year_axis(browser, "light-workspace-chart")
    print("Year ticks aligned with MJD through zoom, pan and reset. The selected cell showed its acquisition time.")


def workspace_state(browser, key):
    return browser.js("""
        const plot = document.getElementById(`${arguments[0]}-workspace-chart`).scientificPlot;
        return {range: plot.frame.range, defaults: plot.frame.defaults, selected: plot.selectedTrace,
                traces: plot.traces.map(trace => trace.id), hidden: [...plot.hidden]};
    """, key)


def verify_trace_manager(browser, downloads, key, selected):
    def exported_tables():
        with ZipFile(download(browser, downloads, key, "csv")) as bundle:
            assert len(bundle.namelist()) == 2
            return [(name, bundle.read(name)) for name in bundle.namelist()]

    chart = f"#{key}-workspace-chart"
    manage = f"#{key}-workspace-tools [popovertarget=trace-manager]"
    browser.click(f"#tab-{key}")
    browser.until(f"return document.querySelector('{chart}').scientificPlot?.traces.length === 2",
                  f"Two collected {key} traces did not render")
    browser.click(f"{chart} [data-plot-action=in]")
    initial = workspace_state(browser, key)
    assert initial["range"] != initial["defaults"] and initial["hidden"] == [] and initial["selected"] is None
    tables = exported_tables()

    browser.js("""
        const plot = document.querySelector(arguments[0]).scientificPlot;
        const paint = plot.paint.bind(plot), drawTrace = plot.drawTrace.bind(plot);
        plot.paint = frame => { plot.paintedIds = []; paint(frame); };
        plot.drawTrace = (frame, trace) => { plot.paintedIds.push(trace.id); drawTrace(frame, trace); };
    """, chart)
    browser.click(manage)
    assert browser.js("return document.querySelectorAll('#trace-manager-list li').length") == 2
    row = f"#trace-manager-list li:nth-child({selected + 1})"
    browser.click(f"{row} input[type=radio]")
    initial["selected"] = initial["traces"][selected]
    assert workspace_state(browser, key) == initial
    browser.click(f"{row} input[type=checkbox]")
    remaining = initial["traces"][1 - selected]
    browser.until(f"return document.querySelector('{chart}').scientificPlot.paintedIds?.join() === {json.dumps(remaining)}",
                  "Hiding a trace did not redraw the other trace on its own")
    assert workspace_state(browser, key) == {**initial, "hidden": [initial["selected"]]}
    browser.click("#trace-manager [popovertargetaction=hide]")
    other = "light" if key == "spectrum" else "spectrum"
    browser.click(f"#tab-{other}")
    assert workspace_state(browser, other)["hidden"] == []
    browser.click(f"#tab-{key}")
    assert workspace_state(browser, key) == {**initial, "hidden": [initial["selected"]]}
    assert exported_tables() == tables

    browser.click(manage)
    assert browser.js("return document.querySelector(arguments[0]).checked", f"{row} input[type=radio]")
    browser.click(f"{row} input[type=checkbox]")
    browser.until(f"return document.querySelector('{chart}').scientificPlot.paintedIds?.join() === {json.dumps(','.join(initial['traces']))}",
                  "Restoring a trace did not redraw both traces")
    browser.key("Escape")
    assert not browser.js("return document.querySelector('#trace-manager').matches(':popover-open')")
    assert workspace_state(browser, key) == initial
    assert exported_tables() == tables
    return initial


def verify_workspace_layout(browser, downloads):
    assert browser.js("""
        const rail = document.querySelector('[aria-orientation=vertical]');
        const tabs = [...rail.querySelectorAll('[role=tab]')].map(tab => tab.getBoundingClientRect());
        const plot = document.querySelector('#dynamic-spectrum-chart').getBoundingClientRect();
        return innerWidth === 1366 && innerHeight === 820 && tabs.length === 4 &&
            tabs.every((tab, i) => tab.right < plot.left && (!i || tab.top > tabs[i-1].bottom)) &&
            !document.querySelector('#file-selector-list') && !document.getElementById('observation-chooser').open;
    """)
    browser.click("#tab-dynamic")
    browser.key("Down")
    assert browser.js("return document.activeElement.id === 'tab-spectrum' && document.getElementById('view-panels').dataset.view === 'spectrum'")
    browser.key("Up")
    browser.js("""
        const pol = document.querySelector('#polarization');
        pol.value = 'V';
        pol.dispatchEvent(new Event('change'));
    """)
    browser.until("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.data.polarization === 'V'",
                  "Could not set polarization before the Properties check")
    browser.zoom_channel(400, half_width=16)
    browser.heatmap_click(0, 400, exact=True)
    browser.choose_observation(2)
    browser.until("return document.getElementById('active-filename-badge').textContent === 'b-duplicate.fits'",
                  "Could not choose the second observation at the duplicate MJD")
    live_state = """
        const ids = ['dynamic-spectrum-chart', 'spectrum-chart', 'light-curve-chart'];
        const [map, ...previews] = ids.map(id => document.getElementById(id).scientificPlot);
        return {selection: map.selection, polarization: map.data.polarization,
                markers: previews.map(p => p.marker), ranges: [map, ...previews].map(p => p.frame.range)};
    """
    before = browser.js(live_state)
    browser.click("#open-properties")
    assert browser.js("""
        return document.getElementById('observation-properties').open &&
            document.getElementById('properties-filename').textContent === 'b-duplicate.fits' &&
            document.querySelector('#header-table-container table tr') &&
            document.getElementById('view-panels').dataset.view === 'dynamic';
    """)
    browser.key("Right")
    assert browser.js(live_state) == before
    browser.key("Escape")
    assert browser.js("return !document.getElementById('observation-properties').open && document.activeElement.id === 'open-properties'")
    assert browser.js(live_state) == before

    for channel, ordinal in ((400, 1), (405, 2)):
        browser.pointer([{"type": "pointerMove", "x": 10, "y": 10}])
        browser.heatmap_click(0, channel, exact=True)
        browser.choose_observation(ordinal)
        for key, title in (("spectrum", "Single Spectrum"), ("light", "Light Curve")):
            browser.heatmap_click(0, channel, button=2)
            browser.add_sample(key)
            browser.until(f"return document.getElementById('workspace-action').textContent === 'Curve added to {title} View.'",
                          f"Could not collect the {key} trace")

    spectrum = verify_trace_manager(browser, downloads, "spectrum", 0)
    light = verify_trace_manager(browser, downloads, "light", 1)
    browser.click("#tab-spectrum")
    assert workspace_state(browser, "spectrum") == spectrum
    browser.click("#tab-light")
    assert workspace_state(browser, "light") == light
    browser.click("#tab-spectrum")
    browser.click("#spectrum-workspace-tools [popovertarget=trace-manager]")
    browser.click("#trace-manager-list li:first-child input[type=checkbox]")
    browser.key("Escape")
    browser.click("#reset-zoom")
    narrow = workspace_state(browser, "spectrum")["range"]["x"]
    assert narrow != spectrum["defaults"]["x"]
    assert narrow == browser.js("""
        const t = document.getElementById('spectrum-workspace-chart').scientificPlot.traces[1];
        const x = t.x.filter((v, i) => Number.isFinite(v) && Number.isFinite(t.y[i]));
        const pad = (x.at(-1) - x[0]) * .035;
        return [x[0] - pad, x.at(-1) + pad];
    """)
    native = """
        const p = document.getElementById('spectrum-workspace-chart').scientificPlot;
        const t = p.traces.at(-1);
        const i = Math.floor(t.x.length / 2);
        const point = {x: p.frame.x.toPixel(t.x[i]), y: p.frame.y.toPixel(t.y[i])};
        return [t.id, [...t.x], [...t.y], p.hover(point), p.frame.range];
    """
    retained = browser.js(native)
    assert len(retained[1]) == 875 and str(retained[1][437]) in retained[3][1]
    browser.click("#spectrum-workspace-tools [popovertarget=trace-manager]")
    browser.click("#trace-manager-list li:first-child [name=remove-trace]")
    browser.click("#remove-selected")
    browser.key("Escape")
    assert workspace_state(browser, "spectrum")["selected"] is None
    assert browser.js(native) == retained
    assert workspace_state(browser, "light") == light
    browser.click("#tab-dynamic")
    browser.click("#reset-zoom")
    browser.js("""
        const pol = document.querySelector('#polarization');
        pol.value = 'I';
        pol.dispatchEvent(new Event('change'));
    """)
    browser.until("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.data.polarization === 'I'",
                  "Could not restore the original polarization")
    print("Workspace controls passed at 1366 × 820, including identical two-member exports before, during and after hiding.")


def verify_velocity_average(browser, downloads, spectra, observation_ids):
    form = "#velocity-average-form"
    chart = "#light-workspace-chart"
    view = "return document.getElementById('view-panels').dataset.view"
    count_text = "return document.querySelector('#light-workspace-tools [data-count]').textContent"
    axis = spectra[0].velocity_table

    def select_channel(channel):
        browser.click("#tab-dynamic")
        browser.zoom_channel(channel, half_width=16)
        browser.pointer([{"type": "pointerMove", "x": 10, "y": 10}])
        browser.heatmap_click(0, channel, exact=True)

    def fields():
        return browser.js("""
            const form = document.getElementById('velocity-average-form');
            return [...form.querySelectorAll('input:enabled')].map(field => field.value);
        """)

    def open_form():
        assert browser.js(view) == "dynamic"
        browser.click('[data-panel="dynamic"] #open-velocity-average')
        return fields()

    def add_curve():
        count = len(workspace_state(browser, "light")["traces"])
        files = set(downloads.iterdir())
        exports = "return performance.getEntriesByType('resource').filter(entry => entry.name.includes('/exports/')).length"
        export_count = browser.js(exports)
        browser.click(f"{form} [type=submit]")
        browser.until(f"""
            return !document.getElementById('velocity-average-dialog').open &&
                document.querySelector('#light-workspace-tools [data-count]').textContent === '{count + 1} curves';
        """, "Averaging did not add exactly one collected trace")
        assert browser.js(view) == "dynamic" and set(downloads.iterdir()) == files
        assert browser.js(exports) == export_count
        browser.click("#tab-light")
        trace = browser.until(f"""
            const p = document.querySelector('{chart}').scientificPlot;
            if (p.traces.length !== {count + 1}) return false;
            const trace = p.traces.at(-1);
            return {{unit: p.frame.labels.y.title, x: [...trace.x], y: [...trace.y], rms: [...trace.error],
                     details: trace.sampleDetails(0), label: trace.valueLabel}};
        """, "Averaging did not add a plotted trace")
        browser.click("#tab-dynamic")
        return trace

    plotted = {}
    center_bounds = tuple(float(value) for value in axis[[399, 401]])
    edge_bounds = tuple(float(value) for value in axis[[0, 1]])
    for channel, bounds, count in ((400, center_bounds, 3), (0, edge_bounds, 2)):
        select_channel(channel)
        assert tuple(map(float, open_form())) == bounds
        plotted[bounds] = add_curve()
        assert plotted[bounds]["details"].startswith(f"{count} native channels"), (channel, bounds, plotted[bounds])

    select_channel(400)
    browser.choose_observation(3)
    browser.until("return document.getElementById('channel-readout').textContent.includes('No coverage')",
                  "Uncovered observation did not retain the current velocity")
    assert open_form() == ["", ""]
    export = '[data-export="velocity-average"]'
    browser.click(export)
    assert browser.js("""
        return !document.getElementById('export-dialog').open &&
            document.getElementById('velocity-average-status').textContent.includes('Enter finite');
    """)
    manual = tuple(float(value) for value in axis[[398, 402]])
    browser.js("""
        const fields = document.getElementById('velocity-average-form').elements;
        fields.lower.value = arguments[0];
        fields.upper.value = arguments[1];
    """, *manual)

    browser.click(export)
    browser.js("document.getElementById('cancel-export').focus()")
    browser.key("f", modifiers=["Alt", "Shift"])
    assert browser.js("return document.activeElement === document.getElementById('export-form').elements.format")
    browser.key("Escape")
    assert browser.js("return !document.getElementById('export-dialog').open && document.getElementById('velocity-average-dialog').open")
    assert tuple(map(float, fields())) == manual

    collection = workspace_state(browser, "light")
    count = browser.js(count_text)
    direct = download(browser, downloads, "velocity-average", "csv", include_iso=True)
    browser.until("return !document.getElementById('export-dialog').open", "The export options did not close")
    assert browser.js(view) == "dynamic" and browser.js(count_text) == count
    assert workspace_state(browser, "light") == collection
    assert tuple(map(float, fields())) == manual
    plotted[manual] = add_curve()
    assert plotted[manual]["details"].startswith("5 native channels ·")

    browser.click("#tab-light")
    browser.click("#light-workspace-tools [popovertarget=trace-manager]")
    assert browser.js(r"""
        const labels = [...document.querySelectorAll('#trace-manager-list li > label:first-child')];
        return labels.length === 5 && labels.filter(label => /^\[[0-9]+\] Mean ·/.test(label.textContent)).length === 3;
    """)
    browser.key("Escape")
    with ZipFile(download(browser, downloads, "light", "csv", include_iso=True)) as bundle:
        average_files = [name for name in bundle.namelist() if "_averaged_velocity_" in name]
        assert len(average_files) == 3 and len(bundle.namelist()) == 5
        assert bundle.read(direct.name) == direct.read_bytes()
        series = [list(DictReader(StringIO(bundle.read(name).decode()))) for name in average_files]
    print("Dynamic Spectrum AOV exported without collecting and added the same interval without downloading or changing views.")
    for rows in series:
        bounds = tuple(float(rows[0][field]) for field in ("velocity_min_km_s", "velocity_max_km_s"))
        lower, upper = bounds
        trace = plotted[bounds]
        assert trace["unit"] == "Amplitude (Jy)" and trace["label"] == "Mean amplitude"
        assert [row["observation_id"] for row in rows] == observation_ids
        assert [float(row["MJD_UTC"]) for row in rows] == trace["x"] == [s.mjd for s in spectra]
        counts = []
        for index, (row, spectrum) in enumerate(zip(rows, spectra, strict=True)):
            native = spectrum.velocity_table
            mask = (native >= lower) & (native <= upper)
            selected = native[mask]
            counts.append(len(selected))
            assert row["value_unit"] == "Jy" and row["rms_scope"] == "per_observation"
            assert [float(row[key]) for key in ("velocity_min_km_s", "velocity_max_km_s")] == [lower, upper]
            assert int(row["native_channel_count"]) == len(selected)
            if len(selected):
                assert [float(row[key]) for key in ("sampled_min_km_s", "sampled_max_km_s")] == [selected[0], selected[-1]]
            else:
                assert row["sampled_min_km_s"] == row["sampled_max_km_s"] == "nan"
            for pol, field in (("I", "i_tab"), ("V", "v_tab"), ("LHC", "lhc_tab"), ("RHC", "rhc_tab")):
                samples = getattr(spectrum, field)
                if len(selected):
                    mean = float(np.mean(samples[mask], dtype=np.float64))
                    rms = fits_noise(samples)
                    assert float(row[pol]) == mean and float(row[f"{pol}_rms"]) == rms
                    if pol == "I":
                        assert trace["y"][index] == mean and trace["rms"][index] == rms
                else:
                    assert row[pol] == row[f"{pol}_rms"] == "nan"
                    assert trace["y"][index] is trace["rms"][index] is None
        if bounds == center_bounds:
            assert counts[0] == 3 and counts[2] == 0 and any(count not in (0, 3) for count in counts)
        print("Native velocity mean passed for", bounds, "with channel counts", counts)
    browser.click("#tab-dynamic")
    browser.click("#reset-zoom")
    browser.pointer([{"type": "pointerMove", "x": 10, "y": 10}])


def verify_clamped_pan(browser):
    browser.until("""
        const p = document.getElementById('dynamic-spectrum-chart').scientificPlot;
        return p.bitmap && !p.frame.animation;
    """, "Native map did not settle")
    x, y = browser.js("""
        const node = document.getElementById('dynamic-spectrum-chart'), p = node.scientificPlot;
        const r = node.getBoundingClientRect(), f = p.frame;
        const calls = window.panCalls = {change: 0, normalize: 0, drawBitmap: 0, putImageData: 0};
        const change = f.options.change;
        const hooks = [[f.options, 'change'], [p, 'normalize'], [p, 'drawBitmap'], [p.bitmap, 'putImageData']];
        for (const [object, key] of hooks) {
            const original = object[key];
            object[key] = function (...args) {
                calls[key]++;
                return original.apply(this, args);
            };
        }
        window.restorePanHooks = () => {
            for (const [object, key] of hooks) delete object[key];
            f.options.change = change;
        };
        return [Math.round(r.left + (f.rect.left + f.rect.right) / 2),
                Math.round(r.top + (f.rect.top + f.rect.bottom) / 2)];
    """)
    start = [{"type": "pointerMove", "x": x, "y": y}, {"type": "pointerDown", "button": 1}]
    move = {"type": "pointerMove", "x": x - 26, "y": y + 16, "duration": 120}
    release = [{"type": "pointerUp", "button": 1}, {"type": "pause", "duration": 150}]
    try:
        browser.pointer([*start, move, *release])
        assert browser.js("return window.panCalls") == dict(change=0, normalize=0, drawBitmap=0, putImageData=0)

        # Reset explicitly requests a paint and an 85 ms trailing color update.
        # Both must finish even while the next fully clamped drag is held.
        browser.pointer(start)
        browser.js("document.getElementById('dynamic-spectrum-chart').scientificPlot.frame.reset()")
        browser.pointer([move])
        browser.until("""
            const f = document.getElementById('dynamic-spectrum-chart').scientificPlot.frame;
            return f.drag?.moved && window.panCalls.normalize === 1 && !f.animation;
        """, "Clamped pan dropped an already pending normalization")
        browser.pointer(release)
        assert browser.js("return window.panCalls") == dict(change=1, normalize=1, drawBitmap=2, putImageData=2)
    finally:
        browser.js("window.restorePanHooks()")
    print("Clamped pan skipped the bitmap and preserved a pending color update.")


def verify_native(browser, downloads, paths):
    upload(browser, paths)
    verify_clamped_pan(browser)
    spectra = [FitsSpectrum(str(path), noise_estimator=CLIPPED_NOISE) for path in paths]
    timing = browser.js("""
        const p = document.getElementById('dynamic-spectrum-chart').scientificPlot;
        const {x, y} = p.frame;
        const point = (t, v) => ({x: x.toPixel(t), y: y.toPixel(v)});
        const time = p.time;
        const epoch = [...time.centers];
        const positions = epoch.slice(0, -1).map((t, i) => (t + epoch[i + 1]) / 2);
        const velocities = [p.rows[2].centers[100], p.rows[3].centers[100], p.rows[3].centers[100]];
        const gap = point(positions[2], velocities[2]);
        const pixel = p.bitmap.getImageData(Math.floor(gap.x * p.frame.scaleX), Math.floor(gap.y * p.frame.scaleY), 1, 1);
        return {
            axis: p.frame.labels.x.title, mjd: [...p.x], representatives: time.representatives,
            ids: p.data.observation_ids, counts: p.rows.map(row => row.centers.length),
            samples: p.data.amplitude.length, mask: document.getElementById('mask-gaps').checked,
            columns: positions.map((t, i) => p.hit(point(t, velocities[i]))?.column ?? null),
            cutoffs: [time.upper[2], time.lower[3]], gapAlpha: pixel.data[3],
            covered: [time.at(time.upper[2]), time.at(time.lower[3])],
        };
    """)
    mjd = [float(s.mjd) for s in spectra]
    assert timing["axis"] == "Time (MJD UTC)" and timing["mjd"] == mjd, timing
    assert np.diff(mjd).tolist() == [0, 29, 30, 31]
    assert len(set(timing["ids"])) == 5 and timing["representatives"] == [0, 2, 3, 4], timing
    assert timing["counts"] == [len(s.velocity_table) for s in spectra]
    assert timing["samples"] == sum(timing["counts"])
    assert timing["mask"] and timing["columns"] == [2, 3, None] and timing["gapAlpha"] == 0, timing
    assert timing["cutoffs"] == [mjd[3] + 15, mjd[4] - 15] and timing["covered"] == [3, 4], timing
    browser.option("display-options", "#mask-gaps")
    browser.until("""
        const p = document.getElementById('dynamic-spectrum-chart').scientificPlot;
        return p.time.at((p.x[3] + p.x[4]) / 2) === 4;
    """, "Disabling the mask did not restore the time cell")
    browser.option("display-options", "#mask-gaps")

    channel = 400
    requested = float(spectra[0].velocity_table[channel])
    browser.zoom_channel(channel, half_width=16)
    browser.heatmap_click(0, channel, exact=True)
    plotted = browser.until("""
        const chart = id => document.getElementById(id).scientificPlot;
        const m = chart('dynamic-spectrum-chart'), s = chart('spectrum-chart'), l = chart('light-curve-chart');
        const {column, channel} = m.selection;
        if (column !== 0 || channel !== 400 || l.marker?.x !== m.x[0] || s.marker?.x !== arguments[0]) return false;
        const sample = m.sample(m.selection);
        if (s.marker.y !== sample || l.marker.y !== sample || l.traces[0].y[0] !== sample) return false;
        return {
            x: [...l.traces[0].x], y: [...l.traces[0].y], rms: [...l.traces[0].error],
            unit: l.frame.labels.y.title, sample, v: s.marker.x,
        };
    """.replace("arguments[0]", repr(requested)), "Map hit, linked spectrum and curve did not agree")
    assert plotted["x"] == mjd and plotted["unit"] == "Amplitude (Jy)", plotted
    assert plotted["sample"] == spectra[0].i_tab[channel] and plotted["v"] == requested
    assert plotted["y"][2] is None and plotted["rms"][2] is None

    # Click inside the 31-day band's actual rendered coordinates. The selection must stay put.
    gap_x, gap_y = browser.js("""
        const node = document.getElementById('dynamic-spectrum-chart');
        node.scrollIntoView({block:'center'});
        const p = node.scientificPlot;
        const r = node.getBoundingClientRect();
        return [Math.round(r.left + p.frame.x.toPixel((p.x[3] + p.x[4]) / 2)),
                Math.round(r.top + p.frame.y.toPixel(p.y[400]))];
    """)
    browser.pointer([{"type": "pointerMove", "x": gap_x, "y": gap_y},
                     {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}])
    assert browser.js("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.selection.column") == 0

    browser.choose_observation(2)
    browser.until("""
        const chart = id => document.getElementById(id).scientificPlot;
        const map = chart('dynamic-spectrum-chart'), spectrum = chart('spectrum-chart'), light = chart('light-curve-chart');
        return !map.selectionGeometry().representative &&
            spectrum.marker?.x === map.rows[1].centers[map.selection.channel] &&
            spectrum.marker?.y === light.traces[0].y[1] && light.marker?.x === map.x[0] &&
            document.querySelector('#active-filename-badge').textContent === 'b-duplicate.fits';
    """, "Explicit duplicate selection did not load its native spectrum")
    browser.choose_observation(3)
    browser.until("""
        const chart = id => document.getElementById(id).scientificPlot;
        return chart('dynamic-spectrum-chart').selection.channel === null &&
            chart('light-curve-chart').marker === null && chart('spectrum-chart').marker === null &&
            document.querySelector('#channel-readout').textContent.includes('No coverage') &&
            document.querySelector('#active-filename-badge').textContent === 'c-uncovered.fits';
    """, "Uncovered velocity was clamped or the observation could not be selected")

    browser.click("#connect-preview")
    segments = browser.js("""
        const plot = document.querySelector('#light-curve-chart').scientificPlot;
        const {frame:f, traces:[trace]} = plot;
        const ctx = f.ink, move = ctx.moveTo, line = ctx.lineTo, strokes = [];
        const path = [];
        ctx.moveTo = (x,y) => { path.push(['M',x,y]); move.call(ctx,x,y); };
        ctx.lineTo = (x,y) => { path.push(['L',x,y]); line.call(ctx,x,y); };
        ctx.stroke = () => strokes.push(path.splice(0));
        try { plot.drawTrace(f,trace); }
        finally { delete ctx.moveTo; delete ctx.lineTo; delete ctx.stroke; }
        return strokes[0].map(point => [point[0], f.x.fromPixel(point[1])]);
    """)
    # Real rendering starts a new path after the uncovered sample at day 29.
    # The covered endpoints 31 days apart still connect in the light curve.
    assert [op for op, _ in segments] == ["M", "L", "M", "L"], segments
    np.testing.assert_allclose([time for _, time in segments], [mjd[i] for i in [0, 1, 3, 4]], rtol=0, atol=1e-10)

    rows = read_csv(download(browser, downloads, "light-preview", "csv", include_iso=True))
    assert [row["observation_id"] for row in rows] == timing["ids"]
    assert [float(row["MJD_UTC"]) for row in rows] == mjd
    assert rows[0]["native_channel"] != rows[1]["native_channel"]
    for index, (row, spectrum) in enumerate(zip(rows, spectra, strict=True)):
        assert row["value_unit"] == "Jy" and row["time_in_isoformat"] == spectrum.isotime
        assert float(row["requested_velocity_km_s"]) == requested
        if index == 2:
            for field in ("native_channel", "native_velocity_km_s", "I", "I_error", "V", "V_error",
                          "LHC", "LHC_error", "RHC", "RHC_error"):
                assert row[field] == "nan", row
            continue
        axis = spectrum.velocity_table
        expected_bin = int(np.argmin(abs(axis - requested)))
        assert int(row["native_channel"]) == expected_bin + 1
        assert float(row["native_velocity_km_s"]) == axis[expected_bin]
        assert float(row["I"]) == plotted["y"][index] == spectrum.i_tab[expected_bin]
        assert float(row["I_error"]) == plotted["rms"][index] == spectrum.rmsIhc
        for pol, field, noise in (("V", "v_tab", "rmsVhc"), ("LHC", "lhc_tab", "rmsLhc"), ("RHC", "rhc_tab", "rmsRhc")):
            assert float(row[pol]) == getattr(spectrum, field)[expected_bin]
            assert float(row[f"{pol}_error"]) == getattr(spectrum, noise)
    print("Native map and light curve passed. Local channels:", [row["native_channel"] for row in rows])

    verify_workspace_layout(browser, downloads)
    verify_velocity_average(browser, downloads, spectra, timing["ids"])
    browser.zoom_channel(350, half_width=16)
    browser.heatmap_click(0, 350, exact=True)
    browser.key("d")
    browser.zoom_channel(455, half_width=16)
    browser.pointer([{"type": "pointerMove", "x": 10, "y": 10}])
    browser.heatmap_click(0, 455, exact=True)
    browser.key("g")
    browser.click("#integrate-velocity")
    browser.until("""
        const p = document.querySelector('#diagnostic-integrated-chart').scientificPlot;
        return document.querySelector('#integration-range').textContent.includes('4/5 integrals available') &&
            p?.frame.rect && p.traces[0].y.length === 5;
    """, "Physical integration did not render")
    integrated = browser.js("""
        const {traces:[trace]} = document.querySelector('#diagnostic-integrated-chart').scientificPlot;
        return {x:[...trace.x], y:[...trace.y], rms:[...trace.error]};
    """)
    assert integrated["x"] == mjd
    browser.click("#integration-sampling")
    spans = browser.js("return document.getElementById('sampled-epochs').textContent").splitlines()
    browser.click("#sampling-dialog button")
    assert len(spans) == len(mjd)
    assert_year_axis(browser, "diagnostic-integrated-chart")
    lower, upper = spectra[0].velocity_table[[350, 455]]
    rows = read_csv(download(browser, downloads, "integrated", "csv"))
    assert [row["observation_id"] for row in rows] == timing["ids"]
    maximum_delta = 0.0
    for index, (row, spectrum) in enumerate(zip(rows, spectra, strict=True)):
        axis = spectrum.velocity_table
        mask = (axis >= lower) & (axis <= upper)
        native = axis[mask]
        assert float(row["velocity_min_km_s"]) == lower and float(row["velocity_max_km_s"]) == upper
        assert int(row["native_channel_count"]) == len(native)
        assert f"E{index + 1} ·" in spans[index] and f"· {len(native)} centers ·" in spans[index]
        assert row["value_unit"] == "Jy km/s"
        if len(native) < 2:
            assert all(row[field] == "nan" for field in ("I", "I_error", "sampled_min_km_s", "sampled_max_km_s"))
            assert integrated["y"][index] is None
            continue
        assert float(row["sampled_min_km_s"]) == native[0] and float(row["sampled_max_km_s"]) == native[-1]
        for pol, field in (("I", "i_tab"), ("V", "v_tab"), ("LHC", "lhc_tab"), ("RHC", "rhc_tab")):
            samples = getattr(spectrum, field)[mask]
            values = samples.astype(np.float64)
            weights = np.diff(native) / 2
            reference = sum((values[:-1] + values[1:]) * weights)
            # SALSA adds each pair in the native sample dtype before multiplying by double velocities.
            rounding = np.finfo(samples.dtype).eps / 2 * sum((abs(values[:-1]) + abs(values[1:])) * weights)
            delta = abs(float(row[pol]) - reference)
            assert delta <= rounding + 2e-14, (row, pol, delta, rounding)
            maximum_delta = max(maximum_delta, delta)
        assert float(row["I"]) == integrated["y"][index]
        assert float(row["I_error"]) == integrated["rms"][index] > 0
    print("Physical integration passed. Native sample counts:", [row["native_channel_count"] for row in rows],
          "Stokes I:", [row["I"] for row in rows], "max delta from Float64 reference:", maximum_delta)

    browser.click("#tab-dynamic")
    browser.click("#open-velocity-integral")
    assert browser.js("""
        const f = document.getElementById('velocity-average-form').elements;
        return [+f.lower.value, +f.upper.value, f.timeMode.value, f.lower.form.querySelector("output").textContent.endsWith("5 obs."), f.polarization.value];
    """) == [lower, upper, "full", True, "I"]
    browser.click("#velocity-average-form [type=submit]")
    browser.until("return !document.getElementById('velocity-average-dialog').open", "Integral not collected")
    browser.click("#tab-light")
    browser.until("""
        const p = document.getElementById('light-workspace-chart').scientificPlot;
        return p.traces.length === 1 && p.traces[0].operation === 'velocity_integral';
    """, "Integral mixed with amplitudes")
    assert browser.js("""
        const [t] = document.getElementById('light-workspace-chart').scientificPlot.traces;
        return {x: [...t.x], y: [...t.y], rms: [...t.error]};
    """) == integrated
    browser.click("#tab-dynamic")
    browser.click("#average-epochs")
    browser.until("return document.querySelector('#workspace-action').textContent.includes('Averaging requires compatible')",
                  "AOT did not reject mixed grids")
    browser.click("#integrate-interval")
    browser.until("return document.querySelector('#workspace-action').textContent.includes('Integration requires compatible')",
                  "Reference-channel integration did not reject mixed grids")
    browser.click("form[action$='/close_dataset'] button")
    print("Shared-channel guards passed.")


def verify_tables(browser, downloads, paths, screenshots):
    upload(browser, paths)
    spectra = [FitsSpectrum(str(path)) for path in paths]
    browser.zoom_channel(400, half_width=24)
    browser.heatmap_click(0, 390, exact=True)
    browser.key("d")
    browser.key("Up", repeat=20)
    browser.key("g")
    browser.click("#native-export")
    assert browser.js("return document.querySelector('#native-form select').value") == "range"
    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
        browser.screenshot(screenshots / "native-export.png")
    for mode in ("range", "full"):
        if mode == "full":
            browser.click("#native-export")
            browser.click("#native-form option[value=full]")
        before = set(downloads.iterdir())
        browser.click("#native-form [type=submit]")
        path = wait_for(lambda: next((p for p in set(downloads.iterdir()) - before
                                     if p.suffix == ".zip" and p.stat().st_size), None), "No native table download")
        with ZipFile(path) as archive:
            selection = json.loads(archive.read("selection.json"))
            rows = list(DictReader(StringIO(archive.read("samples.csv").decode())))
            if mode == "full":
                assert selection["inclusive_centers_kms"] is None and len(rows) == 3963
            else:
                assert selection["inclusive_centers_kms"] == spectra[0].velocity_table[[390, 410]].tolist()
                assert [int(r["channel"]) for r in rows if r["nr"] == "1"] == list(range(391, 412))
    browser.click("#reset-zoom")
    for i in range(3):
        browser.choose_observation(i + 1)
        browser.until("return !document.querySelector('#open-properties').disabled", "Observation did not load")
        browser.heatmap_click(0, 400, button=2)
        browser.click("#dynamic-menu [data-add=spectrum]")
        browser.until(f"return parseInt(document.querySelector('#spectrum-workspace-tools [data-count]').textContent) === {i+1}",
                      "Spectrum missing")
    browser.click("#tab-spectrum")
    plot = "const p=document.querySelector('#spectrum-workspace-chart').scientificPlot;"
    browser.js(plot + """
        p.frame.setRange({x:[-12, 6]}, true);
        window.comparisonRequests = [];
        const original = window.fetch;
        window.fetch = (...args) => {comparisonRequests.push(String(args[0])); return original(...args);};
    """)
    camera = browser.js(plot + "return p.frame.range")
    browser.click("#compare")
    browser.key("a", modifiers=["Control"])
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#compare-velocity"), text="-5.000")
    read_rows = "return [...document.querySelectorAll('#compare-rows tr')].map(r=>[...r.cells].map(c=>c.textContent))"
    rows = browser.js(read_rows)
    assert len(rows) == 3 and rows[0][1] != rows[1][1] and rows[2][7] == "Outside coverage", rows
    for row, s in zip(rows[:2], spectra):
        index = int(np.argmin(abs(s.velocity_table + 5)))
        assert int(row[3]) == index + 1 and float(row[4]) == -5
        assert float(row[5]) == s.velocity_table[index] and float(row[7]) == s.i_tab[index]
    browser.click("#spectrum-workspace-tools [popovertarget]")
    control = "#trace-manager-list li:nth-child(2)"
    browser.click(control + " input[type=checkbox]")
    assert len(browser.js(read_rows)) == 2
    browser.click(control + " input[type=checkbox]")
    browser.click(control + " select option[value=RHC]")
    browser.key("Escape")
    rows = browser.js(read_rows)
    assert len(rows) == 3 and rows[1][2] == "RHC"
    assert float(rows[1][7]) == spectra[1].rhc_tab[int(rows[1][3])-1]
    if screenshots:
        browser.screenshot(screenshots / "compare.png")
    x, y = browser.js(plot + """
        const r=p.frame.node.getBoundingClientRect();
        return [Math.round(r.left+p.frame.x.toPixel(-3)),Math.round(r.top+p.frame.rect.top+40)];
    """)
    browser.pointer([{"type": "pointerMove", "duration": 100, "x": x, "y": y, "origin": "viewport"},
                     {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}])
    rows = browser.js(read_rows)
    assert len({r[4] for r in rows}) == 1 and abs(float(rows[0][4]) + 3) < 0.02
    assert browser.js(plot + "return p.frame.range") == camera
    browser.js(plot + """
        const input = document.getElementById("compare-velocity");
        input.value = p.traces[0].x[23];
        input.dispatchEvent(new Event('input'));
    """)
    edge = browser.js(read_rows)[0]
    assert edge[3] == "24" and edge[7] == "Edge zeroed", edge
    latency = browser.js("""
        const input = document.getElementById("compare-velocity"), times=[];
        for (let i=0;i<101;i++) {
            const start=performance.now();
            input.value = -5+i/100;
            input.dispatchEvent(new Event('input'));
            document.getElementById("compare-rows").getBoundingClientRect();
            times.push(performance.now()-start);
        }
        times.sort((a,b)=>a-b);
        return [times[50],times[95]];
    """)
    print("Three-trace input through layout, median/p95 ms", latency)
    browser.option("spectrum-options", "[data-remove]")
    assert len(browser.js(read_rows)) == 2
    assert browser.js("return comparisonRequests") == []
    browser.click("#tab-dynamic")
    browser.heatmap_click(0, 400, button=2)
    browser.click("#dynamic-menu [data-add=spectrum]")
    browser.until("return document.querySelectorAll('#compare-rows tr').length === 3", "Added trace missing")
    browser.click("#tab-spectrum")
    browser.click("#compare")
    assert browser.js(plot + "return p.frame.range") == camera
    browser.click("#tab-dynamic")
    browser.js("document.getElementById('dynamic-spectrum-chart').focus()")
    browser.key("Left")
    browser.until("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.selection.column === 1",
                  "Epoch navigation was lost")
    browser.click("form[action$='/close_dataset'] button")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, default=Path(sys.executable).with_name("rt4fv"))
    parser.add_argument("--firefox", default="firefox")
    parser.add_argument("--observations", "--g107", type=Path, help="Directory of genuine FITS files")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--periodicity", action="store_true", help="Also search the surviving velocity trace")
    args = parser.parse_args()
    launcher = args.launcher.absolute()
    http_port, browser_port = free_port(), free_port()
    url = f"http://127.0.0.1:{http_port}/"
    with TemporaryDirectory() as work:
        root = Path(work)
        profile = root / "profile"
        downloads = root / "downloads"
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
user_pref("browser.helperApps.neverAsk.saveToDisk", "text/plain,text/csv,application/zip");
""")
        if args.observations:
            paths = sorted(args.observations.resolve().glob("*.fits"))
            if len(paths) < 4:
                parser.error("--observations requires at least four FITS observations")
            seeds = [paths]
        else:
            paths = fixtures(root)
            seeds = [[], SAMPLES]
        before = hashes([*SAMPLES, *paths])
        for seed in seeds:
            args_server = [str(launcher), "--no-browser", "--port", str(http_port), *map(str, seed)]
            with process(args_server, root / "server.log", root):
                with process([args.firefox, "--headless", "--no-remote", "--profile", str(profile),
                              "--marionette", "about:blank"], root / "firefox.log", root):
                    def connect():
                        try:
                            # A GET of the viewer itself loads every seed file into a new session.
                            with urlopen(url + "static/scripts/viewer.js", timeout=0.5):
                                return socket.create_connection(("127.0.0.1", browser_port), timeout=0.5)
                        except OSError:
                            return None

                    with wait_for(connect, "Firefox or rt4fv did not start", timeout=120 if args.observations else 15) as channel:
                        channel.settimeout(120 if args.observations else 30)
                        browser = Browser(channel)
                        if seed:
                            verify_collected(browser, url, downloads, compatible=not args.observations,
                                             screenshots=args.screenshots, analyze=args.periodicity)
                        if seed and not args.observations:
                            verify_year_display(browser, url)
                            compatible_analysis(browser, url, None, downloads)
                        elif not seed:
                            browser.command("WebDriver:SetWindowRect", width=1366, height=820)
                            chrome = browser.js("return [outerWidth - innerWidth, outerHeight - innerHeight]")
                            browser.command("WebDriver:SetWindowRect", width=1366 + chrome[0], height=820 + chrome[1])
                            browser.command("WebDriver:Navigate", url=url)
                            verify_tables(browser, downloads, paths, args.screenshots)
                            verify_native(browser, downloads, paths)
                        browser.command("WebDriver:DeleteSession")
        assert hashes(before) == before
        cases = f"{len(paths)} genuine observations" if args.observations else "Mixed-grid upload and compatible-grid analysis"
        print(f"PASS. {cases} in Firefox. All FITS checksums unchanged.")


if __name__ == "__main__":
    main()
