"""Exercise the manual UI and run the offline frozen and Desktop controls."""

import json
from pathlib import Path
import subprocess
import sys
import tomllib

from astropy.io import fits
import numpy as np

from browser_smoke import wait_for


def frozen_regression(root, astronomy, archive, capture, reference, compare):
    from ncu_salsa_rt4 import initialize_astronomy
    from rt4_online.ssddr.archive import prepare_archive
    from rt4_online.ssddr.review import PolarizationCache, pairs_metadata, worker_output
    from rt4_online.ssddr.workspace import Fit, PairDecision, Workspace

    initialize_astronomy(iers_a=astronomy / "finals2000A.all", iers_b=astronomy / "eopc04.1962-now",
                         ut1_iers_b=astronomy / "bundled-eopc04.1962-now", leap_seconds=astronomy / "Leap_Second.dat",
                         de430=astronomy / "de430.bsp")
    _, prepared = prepare_archive(archive)
    metadata = dict(bbcs=[dict(slot=3), dict(slot=2)], pairs=pairs_metadata(prepared), compatible=[[3, 2]])
    workspace = Workspace.create(metadata, (3, 2))
    expected = json.loads(capture.read_bytes())["effective"]
    for pol, settings in expected.items():
        row = workspace.polarizations[pol]
        row.order = settings["acceptance_order_zero_based"]
        row.confirmed = row.summary = True
        for i, decision in enumerate(settings["scans"]):
            info = decision["baseline"]
            fit = Fit(info["order"], tuple(map(tuple, info["bounds"])), info["edge_fraction"]) if info else None
            edits = (tuple(map(tuple, decision["rfi"])),) if decision["rfi"] else ()
            row.decisions[i] = PairDecision("accepted" if i in row.order else "rejected", fit, edits)
        axis = prepared.bbc(row.bbc).grid.velocity_kms
        final = settings["final"]
        baseline = final["baseline"]
        row.final = (tuple((axis[first], axis[last]) for first, last in final["rfi"]),
                     Fit(baseline["order"], tuple((axis[first], axis[last - 1]) for first, last in baseline["bounds"]),
                         baseline["edge_fraction"]))
        row.factor = final["coefficient"]
    directory = root / "frozen"
    directory.mkdir()
    worker_output(directory, prepared, workspace, {pol: PolarizationCache() for pol in expected},
                  "export", None, None, "Online 0.2.0")
    orders = [expected[pol]["acceptance_order_zero_based"] for pol in ("LHC", "RHC")]
    temperatures = []
    for slot, order in zip((3, 2), orders, strict=True):
        readings = [prepared.scans[2 * pair + phase].original_tsys_k[slot - 1]
                    for pair in order for phase in (0, 1)]
        temperatures.append((prepared.scans[0].tsys_mk[slot - 1] / 1000, np.mean(readings, dtype=np.float64)))
    compare(directory / "reduced.fits", reference, frozen_orders=orders, temperatures=temperatures)
    print("Frozen 2017-03-18 g111p25 forced ON/OFF stress regression passed (acquired FS)")


def observe_review_plots(browser):
    browser.js("""
        const probe = document.createElement('script');
        probe.type = 'module';
        probe.textContent = `
            import {SpectrumPlot} from './static/review_plot.js';
            const draw = SpectrumPlot.prototype.draw;
            window.reviewPlots = {};
            SpectrumPlot.prototype.draw = function () {
                draw.call(this);
                if (this.data) reviewPlots[this.canvas.id] = this;
            };
            document.dispatchEvent(new Event('viewer-theme'));
            window.addEventListener('wheel', event => {
                const rect = event.target.getBoundingClientRect();
                window.reviewWheel = {target: event.target.id, handled: event.defaultPrevented,
                    x: event.clientX - rect.left, y: event.clientY - rect.top, delta: event.deltaY};
            });
        `;
        document.head.append(probe);
    """)
    browser.until("return !!window.reviewPlots?.primary && !!reviewPlots.overview", "scan plots did not draw")


def assert_axis_wheel_zoom(browser):
    observe_review_plots(browser)

    def ranges():
        return browser.js("""
            return Object.fromEntries(['primary', 'overview'].map(id => {
                const plot = reviewPlots[id];
                return [id, {x: plot.range(), y: plot.yView}];
            }));
        """)

    def wheel(target, region, delta=-140):
        x, y = browser.js("""
            const [id, region] = arguments;
            const plot = reviewPlots[id], rect = plot.canvas.getBoundingClientRect();
            const x = region === 'y' || region === 'outside' ? plot.left - 10 :
                plot.left + 0.2 * (plot.right - plot.left);
            const y = region === 'x' || region === 'outside' ? plot.bottom + 12 :
                plot.top + 0.37 * (plot.bottom - plot.top);
            window.reviewWheel = null;
            return [Math.round(rect.left + x), Math.round(rect.top + y)];
        """, target, region)
        browser.command("WebDriver:PerformActions", actions=[
            dict(type="wheel", id="scan-wheel", actions=[
                dict(type="scroll", x=x, y=y, deltaX=0, deltaY=delta, duration=0, origin="viewport"),
            ]),
        ])
        browser.until(f"""
            return window.reviewWheel?.target === '{target}' &&
                !reviewPlots.primary.frame && !reviewPlots.overview.frame;
        """, f"wheel at {region} did not reach {target} and settle")
        event = browser.js("return reviewWheel")
        assert event["handled"] == (region != "outside"), event
        return event

    def check_anchor(target, axis, before, after, event):
        fraction = browser.js("""
            const [id, axis, event] = arguments;
            const plot = reviewPlots[id];
            return axis === 'x' ? (event.x - plot.left) / (plot.right - plot.left) :
                (plot.bottom - event.y) / (plot.bottom - plot.top);
        """, target, axis, event)
        low, high = before
        anchor = low + fraction * (high - low)
        scale = np.exp(max(-150, min(150, event["delta"])) / 500)
        assert after != before
        np.testing.assert_allclose(after, [anchor + (value - anchor) * scale for value in before], rtol=1e-12)

    def marker_channels():
        return browser.js("""
            return ['primary', 'overview'].map(id => {
                const plot = reviewPlots[id], [first, last] = plot.range();
                const ctx = plot.canvas.getContext('2d'), ratio = devicePixelRatio;
                return plot.markers[0].bounds.map(channel => {
                    const x = Math.round(ratio * (plot.left +
                        (plot.right - plot.left) * (channel - first) / (last - first)));
                    const pixels = ctx.getImageData(x - 1, 15, 2, 60).data;
                    let green = 0;
                    for (let i = 0; i < pixels.length; i += 4) {
                        if (pixels[i] === 85 && pixels[i+1] === 212 && pixels[i+2] === 174) green++;
                    }
                    return green >= 90 ? channel : null;
                });
            });
        """)

    sent = browser.js("return scanRequests.length")
    channels = marker_channels()
    assert channels[0] == channels[1] and None not in channels[0], channels
    initial = ranges()
    for _ in range(3):
        before = ranges()
        event = wheel("primary", "x")
        after = ranges()
        check_anchor("primary", "x", before["primary"]["x"], after["primary"]["x"], event)
        assert after["primary"]["x"] == after["overview"]["x"]
        assert all(after[id]["y"] == initial[id]["y"] for id in initial)
    assert marker_channels() == channels

    before = after
    event = wheel("overview", "y")
    after = ranges()
    check_anchor("overview", "y", before["overview"]["y"], after["overview"]["y"], event)
    assert after["primary"] == before["primary"] and after["overview"]["x"] == before["overview"]["x"]
    assert marker_channels() == channels

    before = after
    event = wheel("primary", "interior")
    after = ranges()
    for axis in ("x", "y"):
        check_anchor("primary", axis, before["primary"][axis], after["primary"][axis], event)
    assert after["primary"]["x"] == after["overview"]["x"]
    assert after["overview"]["y"] == before["overview"]["y"]

    browser.js("""
        const spacer = document.createElement('div');
        spacer.id = 'scroll-test';
        // Extend the page without taking height away from the plot being tested.
        spacer.style.cssText = 'position:absolute; top:100vh; height:400px; width:1px';
        document.body.append(spacer);
    """)
    wheel("primary", "outside", delta=140)
    browser.until("return scrollY > 0", "outside-axis wheel did not scroll the page")
    assert ranges() == after
    browser.js("document.querySelector('#scroll-test').remove(); scrollTo(0, 0)")
    browser.key("b")
    browser.until("return !reviewPlots.primary.frame && !reviewPlots.overview.frame", "reset did not paint")
    assert ranges() == initial
    assert_click_bounds(browser, marker_channels)
    assert browser.js("return scanRequests.length") == sent
    print("Firefox verified axis-only wheel zoom, linked bounds, native marker channels and page scrolling")


def assert_click_bounds(browser, marker_channels):
    browser.click('[data-tool="fit"]')
    x, y = browser.js("""
        const method = document.querySelector('#channel-selection-method');
        method.value = 'click'; method.dispatchEvent(new Event('change'));
        const rect = reviewPlots.primary.canvas.getBoundingClientRect();
        return [Math.round(rect.left + rect.width / 2), Math.round(rect.top + rect.height / 2)];
    """)

    def move(dx, dy=0):
        return dict(type="pointerMove", x=x + dx, y=y + dy, origin="viewport", duration=60)

    down, up = (dict(type=kind, button=0) for kind in ("pointerDown", "pointerUp"))
    for path in ([move(19)], [move(0, 30), move(2)]):
        browser.pointer([move(0), down, *path, up])
        assert browser.js("return !reviewPlots.primary.markers.length && !reviewPlots.overview.markers.length")

    browser.pointer([move(0), down, move(4)])
    browser.js("reviewPlots.primary.canvas.dispatchEvent(new PointerEvent('pointercancel'))")
    browser.pointer([up])
    assert browser.js("return !reviewPlots.primary.markers.length && !reviewPlots.overview.markers.length")

    for drift in (move(12, 9), move(18)):
        browser.click('[data-tool="fit"]')
        browser.pointer([move(0), down])
        channel = browser.js("""
            const plot = reviewPlots.primary, start = plot.coordinate(plot.drag.x);
            return plot.data.x.reduce((a, b) => Math.abs(b - start) < Math.abs(a - start) ? b : a);
        """)
        browser.pointer([drift, up])
        browser.until("return !reviewPlots.primary.frame && !reviewPlots.overview.frame", "markers did not paint")
        assert browser.js("return [reviewPlots.primary.markers.length, reviewPlots.overview.markers.length]") == [1, 1]
        assert marker_channels() == [[channel], [channel]]
    print("Firefox verified click drift, drag rejection, cancellation and linked marker pixels")


def dismiss_calibration_download(browser):
    if browser.js("return document.querySelector('#calibration-download-dialog').open"):
        browser.click("#dismiss-calibration-download")


def exercise_scan_review(browser, url, archive, mode, screenshots, scale):
    browser.command("WebDriver:Navigate", url=url)
    browser.js("""
        window.scanRequests = [];
        const fetchReview = window.fetch;
        window.fetch = async (url, options) => {
            const request = typeof options?.body === 'string' ? JSON.parse(options.body) : {};
            scanRequests.push({url, request});
            const response = await fetchReview(url, options);
            if (request.parts?.includes('scan') && window.holdScan) {
                window.holdScan = false;
                await new Promise(resolve => { window.releaseScan = resolve; });
            }
            if (request.action === 'reject' && window.holdStack) {
                window.holdStack = false;
                await new Promise(resolve => { window.releaseStack = resolve; });
            }
            return response;
        };
        document.querySelector('#observing-mode').value = arguments[0];
    """, mode)
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(archive))
    browser.until("return !document.querySelector('#open-archive').disabled", "archive did not stage")
    browser.click("#disable-tables")
    browser.click("#open-archive")

    def current(number, pol="LHC"):
        browser.until(f"""
            return document.querySelector('#work-title').textContent === '{pol} · Pair {number}' &&
                document.querySelector('#scan-plots').getAttribute('aria-busy') === 'false' &&
                document.querySelector('#primary').getClientRects().length > 0;
        """, f"{pol} scan {number} did not become current")

    def capture(name):
        if screenshots:
            browser.screenshot(screenshots / f"web-review-{name}.png")

    def fit():
        browser.click("#edit-bounds")
        for first, last in ((100, 650), (2800, 3700)):
            browser.click("#add-interval")
            browser.js("""
                const inputs = document.querySelectorAll('.interval-row:last-child input');
                inputs.forEach((input, i) => {
                    input.value = arguments[i];
                    input.dispatchEvent(new Event('input'));
                });
            """, first, last)
        browser.js("document.querySelector('#degree').value = 1")
        browser.click("#apply-tool")
        browser.until("""
            return document.querySelector('#fit-order').textContent === '1' &&
                document.querySelector('#scan-plots').getAttribute('aria-busy') === 'false';
        """, "one-degree scan fit did not finish")

    def labels_fit():
        labels = browser.js("""
            return [...document.querySelectorAll('.reduction-sidebar button')].filter(button =>
                button.getClientRects().length && button.offsetWidth > 35).map(button => {
                    const range = document.createRange();
                    range.selectNodeContents(button);
                    return [button.textContent.trim(),
                        range.getBoundingClientRect().right <= button.getBoundingClientRect().right -
                        parseFloat(getComputedStyle(button).paddingRight) + 1];
                });
        """)
        assert all(fits for _, fits in labels), labels
        return max((label for label, _ in labels), key=len)

    def spectrum_pixels():
        colors = browser.js("""
            return ['#overview', '#primary'].map(selector => {
                const canvas = document.querySelector(selector);
                const {data} = canvas.getContext('2d').getImageData(45 * devicePixelRatio, 4,
                    canvas.width - 50 * devicePixelRatio, canvas.height * 0.65);
                const matches = [[97, 212, 215], [169, 160, 171]].map(rgb => {
                    let count = 0;
                    for (let i = 0; i < data.length; i += 4) {
                        if (data[i+3] >= 180 && rgb.every((value, j) => Math.abs(data[i+j] - value) < 14)) count++;
                    }
                    return count;
                });
                return matches;
            });
        """)
        assert all(count > 30 for plot in colors for count in plot), colors
        return browser.js("return document.querySelector('#primary').toDataURL()")

    current(1)
    browser.js("document.querySelector('#tsys-limit').value = 1")
    browser.click("#tsys-apply")
    browser.until("""
        return document.querySelector('#tsys-status').textContent.includes('manual') &&
            document.querySelector('#tsys-status').textContent.includes('exceeds limit') &&
            document.querySelector('#accept').disabled && !document.querySelector('#tsys-auto').disabled;
    """, "Manual Tsys limit did not block the displayed scan")
    browser.click("#tsys-auto")
    browser.until("""
        return document.querySelector('#tsys-status').textContent.includes('automatic') &&
            !document.querySelector('#accept').disabled;
    """, "Restoring the transition limit did not revalidate the scan")
    current(1)
    assert browser.js("return devicePixelRatio") == scale
    print(f"At {scale:g}× scan sidebar fits {labels_fit()!r}")
    baseline = browser.js("return scanRequests.length")
    browser.js("window.holdScan = true; document.querySelector('#next-pair').click()")
    browser.until("return !!window.releaseScan", "first cold scan response did not reach the browser")
    assert browser.js("""
        return document.querySelector('#work-title').textContent === 'LHC · Pair 2' &&
            document.querySelector('#primary-panel').hidden &&
            document.querySelector('#scan-plots').getAttribute('aria-busy') === 'true';
    """), "selection and pending visibility diverged"
    browser.key("Right", repeat=3)
    browser.key("Left")
    assert browser.js("return document.querySelector('#work-title').textContent") == "LHC · Pair 4"
    browser.js("window.releaseScan()")
    current(4)
    assert browser.js("return scanRequests.length") == baseline + 2
    # Both the obsolete response for pair 2 and the current one for pair 4 can be reused.
    browser.js("document.querySelectorAll('#pair-list button')[1].click()")
    current(2)
    browser.key("Left")
    current(1)
    assert browser.js("return scanRequests.length") == baseline + 2
    fit()
    initial = spectrum_pixels()
    capture("undecided")
    browser.click("#accept")
    current(2)
    browser.click("#previous-pair")
    current(1)
    assert spectrum_pixels() == initial
    capture("accepted")
    browser.js("window.holdStack = true")
    browser.click("#reject")
    browser.until("return !!window.releaseStack", "updated stack did not reach the browser")
    assert "Stack mean" not in browser.js("return document.querySelector('#stack-panel .legend').textContent")
    assert spectrum_pixels() == initial
    browser.js("window.releaseStack()")
    browser.until("return document.querySelector('#decision-status').textContent.endsWith('rejected')", "reject did not finish")
    current(1)
    assert spectrum_pixels() == initial
    capture("rejected")

    def interval(tool, name, rgb):
        browser.click(f'[data-tool="{tool}"]')
        browser.js("""
            const method = document.querySelector('#channel-selection-method');
            method.value = 'drag'; method.dispatchEvent(new Event('change'));
        """)
        sent = browser.js("return scanRequests.length")
        coords = browser.js("""
            const r = document.querySelector('#primary').getBoundingClientRect();
            const left = r.left + 37, width = r.width - 38;
            const x = channel => Math.round(left + width * (channel - (1 - 4095 * .022)) / (4095 * 1.044));
            return [x(500), x(1400), x(2250), Math.round(r.top + 60)];
        """)
        x, last, cursor, y = coords
        browser.pointer([dict(type="pointerMove", x=x, y=y, origin="viewport"),
                         dict(type="pointerDown", button=0),
                         dict(type="pointerMove", x=last, y=y, origin="viewport", duration=100),
                         dict(type="pointerUp", button=0),
                         dict(type="pointerMove", x=cursor, y=y, origin="viewport")])
        browser.until("""
            return document.querySelectorAll('.interval-row').length === 1;
        """, "local drag did not create an interval")
        def marker_pixels(client_x, color):
            return browser.js("""
            const [clientX, rgb] = arguments;
            const canvas = document.querySelector('#primary'), ratio = devicePixelRatio;
            const ctx = canvas.getContext('2d'), left = canvas.getBoundingClientRect().left;
            const x = Math.round((clientX - left) * ratio);
            return Array.from({length: 7}, (_, i) => {
                const {data} = ctx.getImageData(x + i - 3, 10, 1, 120 * ratio);
                return Array.from({length: data.length / 4}, (_, j) => j * 4)
                    .filter(j => rgb.every((value, k) => Math.abs(data[j+k] - value) < 5)).length;
            });
            """, client_x, color)

        def marker_committed():
            pixels = marker_pixels(x, rgb)
            solid = marker_pixels(cursor, [157, 143, 164])
            return (sum(90 * scale < count < 108 * scale for count in pixels) == 2 and
                    sum(count >= 115 * scale for count in solid) == 2)

        wait_for(marker_committed, f"two device-pixel {tool} dashes did not paint at {scale:g}×")
        assert browser.js("return scanRequests.length") == sent
        capture(name)

    interval("fit", "fit-markers", [85, 212, 174])
    assert_axis_wheel_zoom(browser)
    interval("edit", "removal-markers", [255, 173, 101])
    browser.js("""
        const other = document.querySelector('#bbc-rhc');
        other.value = '2'; other.dispatchEvent(new Event('change'));
    """)
    browser.until("return !document.querySelector('#accept').disabled", "BBC selection did not finish")
    browser.click("#accept")
    current(2)
    browser.click("#summary-tab")
    browser.until("return !document.querySelector('#confirm').disabled", "summary did not open")
    print(f"At {scale:g}× summary sidebar fits {labels_fit()!r}")
    browser.click("#confirm")
    current(1, "RHC")
    fit()
    assert spectrum_pixels() != initial
    capture("rhc")
    sent = browser.js("return scanRequests.length")
    browser.click('[data-stage="LHC"]')
    current(2)
    browser.click("#previous-pair")
    current(1)
    assert spectrum_pixels() == initial
    browser.click('[data-stage="RHC"]')
    current(1, "RHC")
    assert browser.js("return scanRequests.length") == sent
    for _ in range(2):
        browser.click(".menubar details:nth-of-type(2) summary")
        browser.click("#menu-members")
        browser.until("""
            return document.querySelector('#members-dialog').open &&
                document.querySelectorAll('#members-panel .legend button').length === 2;
        """, "the native pair member traces did not open")
        browser.click('#members-dialog [data-close]')
    assert browser.js("return scanRequests.slice(arguments[0]).map(entry => entry.request.parts)", sent) == [["members"]]
    print(f"Firefox verified rendered traces, markers and warm review at {scale:g}×")


def exercise_review(browser, url, archive, bad_archive, downloads, *, observing_mode, screenshots):
    browser.command("WebDriver:Navigate", url=url)
    browser.js("""
        window.workspaceReplies = [];
        const realFetch = window.fetch;
        window.fetch = async (...args) => {
            const response = await realFetch(...args);
            const sent = args[1]?.body;
            window.workspaceReplies.push({url: args[0], request: typeof sent === 'string' ? JSON.parse(sent) : null,
                body: await response.clone().json().catch(() => null)});
            return response;
        };
    """)

    def snapshot(name):
        if screenshots is not None:
            browser.screenshot(screenshots / f"web-{observing_mode}-{name}.png")

    def upload(path):
        browser.js("""
            const select = document.querySelector('#observing-mode');
            select.value = arguments[0];
            select.dispatchEvent(new Event('change', {bubbles: true}));
        """, observing_mode)
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(path))
        if path != archive:
            browser.until("return !document.querySelector('#archive-errors').hidden", "invalid archive was not reported")
            return
        browser.until("return !document.querySelector('#open-archive').disabled", "archive did not stage")
        snapshot("workspace")
        browser.click("#open-archive")
        wait_for(lambda: browser.js("return !document.querySelector('#open-archive').disabled"), "opening never finished", timeout=195)

    def update(selector):
        begin = browser.js("return window.workspaceReplies.length")
        browser.click(selector)
        wait_for(lambda: browser.js("return window.workspaceReplies.length > arguments[0] && !document.querySelector('#open-archive').disabled", begin),
                 f"{selector} did not finish", timeout=35)
        message = browser.js("return document.querySelector('#status').dataset.kind === 'error' && document.querySelector('#status').textContent")
        assert not message, message

    def open_advanced(selector):
        browser.click(".menubar details:nth-of-type(2) summary")
        browser.click(selector)

    def view(plot="#primary"):
        browser.until(f"return !document.querySelector('{plot}').closest('section').hidden", f"plot {plot} not visible")

    def set_input(selector, value):
        browser.js("""
            const input = document.querySelector(arguments[0]);
            input.value = arguments[1];
            input.dispatchEvent(new Event('input', {bubbles: true}));
        """, selector, str(value))

    def choose_bbc(slot):
        browser.js("""
            const select = document.querySelector('#bbc-rhc');
            select.value = String(arguments[0]);
            select.dispatchEvent(new Event('change', {bubbles: true}));
        """, slot)
        browser.until(f"return document.querySelector('#bbc-rhc').value === '{slot}' && !document.querySelector('#bbc-rhc').disabled",
                      "BBC override did not complete")
        view()

    def interval(index, first, last):
        set_input(f".interval-row:nth-child({index}) label:first-child input", first)
        set_input(f".interval-row:nth-child({index}) label:nth-child(2) input", last)

    def add_interval(index, first, last):
        browser.click("#add-interval")
        interval(index, first, last)

    def select_pair(number):
        browser.click("#scan-count")
        browser.click(f"#pair-list button:nth-child({number})")
        view()

    def fit_scan(drag=False):
        browser.click('[data-tool="fit"]')
        if drag:
            browser.js("""
                const method = document.querySelector('#channel-selection-method');
                method.value = 'drag'; method.dispatchEvent(new Event('change'));
            """)
            x, y = browser.js("""
                const chart = document.querySelector('#primary');
                chart.scrollIntoView({block: 'center'});
                const r = chart.getBoundingClientRect();
                return [Math.round(r.left + 76), Math.round(r.top + 55)];
            """)
            browser.pointer([dict(type="pointerMove", x=x, y=y, origin="viewport", duration=0),
                             dict(type="pointerDown", button=0),
                             dict(type="pointerMove", x=x + 64, y=y, origin="viewport", duration=160),
                             dict(type="pointerUp", button=0)])
            assert browser.js("return document.querySelectorAll('.interval-row').length") == 1
            browser.click("#edit-bounds")
            interval(1, 100, 650)
        else:
            browser.click("#edit-bounds")
            add_interval(1, 100, 650)
        add_interval(2, 2800, 3700)
        set_input("#degree", 1)
        if drag:
            snapshot("selection")
        update("#apply-tool")
        assert "Current residual" in browser.js("return document.querySelector('#stack-panel .legend').textContent")

    def running_stack(active_pair, membership, revision):
        return wait_for(lambda: browser.js("""
            const [pair, membership, revision] = arguments;
            const active = document.querySelector('#pair-list [aria-current="true"]');
            const panels = ['#primary', '#stack-plot'].map(selector => document.querySelector(selector));
            if (active?.dataset.pair !== pair || panels.some(canvas => !canvas.getClientRects().length) ||
                    document.querySelector('#scan-plots').getAttribute('aria-busy') === 'true') return null;
            const replies = [...window.workspaceReplies].reverse();
            const state = replies.find(entry => entry.body?.state)?.body.state;
            if (state.revision < revision || JSON.stringify(state.polarizations.LHC.order) !== JSON.stringify(membership)) return null;
            const stack = replies.find(entry => entry.request?.pol === 'LHC' && entry.body?.plots?.stack)?.body.plots.stack;
            const comparison = replies.find(entry => entry.request?.pol === 'LHC' && entry.request.pair === pair &&
                entry.body?.plots?.comparison)?.body.plots.comparison;
            return stack && comparison ? {state, plots: {stack, comparison}} : null;
        """, active_pair, membership, revision), "the active pair and its updated running stack were not visible together")

    def download_fits():
        path = downloads / browser.js("return document.querySelector('#exported-name').value")
        return wait_for(lambda: path if path.is_file() and path.stat().st_size and not list(downloads.glob("*.part")) else None,
                        "Firefox did not download the FITS")

    upload(bad_archive)
    assert "RAW archive is invalid" in browser.js("return document.querySelector('#archive-errors').textContent")
    upload(archive)
    view(); view("#overview")
    snapshot("scan")
    assert browser.js("return document.querySelector('#bbc-lhc').value") == "3"
    assert browser.js("return document.querySelector('#summary-tab').disabled")
    assert browser.js("return document.querySelector('[data-stage=RHC]').hidden")
    assert "Baseline" in browser.js("return document.querySelector('#primary-panel .legend').textContent")
    browser.js("document.querySelector('[data-tool=pan]').click()")
    full = browser.js("return document.querySelector('#primary').toDataURL()")
    browser.js("""
        const canvas = document.querySelector('#primary');
        canvas.scrollIntoView({block: 'center'});
        const r = canvas.getBoundingClientRect();
        canvas.dispatchEvent(new WheelEvent('wheel', {clientX: r.left + r.width / 2,
            clientY: r.top + r.height / 2, deltaY: -140, cancelable: true}));
    """)
    zoomed = wait_for(lambda: browser.js("""
        const pixels = document.querySelector('#primary').toDataURL();
        return pixels !== arguments[0] && pixels;
    """, full), "the local wheel zoom did not paint")
    x, y = browser.js("""
        const r = document.querySelector('#primary').getBoundingClientRect();
        return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
    """)
    browser.pointer([dict(type="pointerMove", x=x, y=y, origin="viewport", duration=0),
                     dict(type="pointerDown", button=0),
                     dict(type="pointerMove", x=x + 30, y=y, origin="viewport", duration=120),
                     dict(type="pointerUp", button=0)])
    assert browser.js("return document.querySelector('#primary').toDataURL()") != zoomed
    browser.js("document.querySelector('#reset-view').click()")
    fit_scan(drag=True)
    browser.click('[data-tool="edit"]')
    browser.click("#edit-bounds")
    add_interval(1, 1200, 1205)
    update("#apply-tool")
    update("#accept")
    view(); snapshot("stack")
    open_advanced("#menu-scans")
    scans = wait_for(lambda: next(iter(downloads.glob("*_scans.json")), None),
                     "Firefox did not download scan JSON")
    wait_for(lambda: scans.stat().st_size and not list(downloads.glob("*.part")), "scan JSON did not finish")
    recorded_scans = json.loads(scans.read_bytes())
    assert len(recorded_scans) == browser.js(
        "return [...window.workspaceReplies].reverse().find(e => e.body?.state).body.state.pairs.length")
    assert set(recorded_scans[0]) == {"BBC_1", "BBC_2", "BBC_3", "BBC_4"}
    update("#summary-tab")
    dismiss_calibration_download(browser)
    view("#final-plot"); snapshot("summary")
    assert "Stack summary" in browser.js("return document.querySelector('#work-title').textContent")
    browser.click("#pairs-tab"); view()
    select_pair(1)
    update("#reject")
    assert browser.js("return document.querySelector('#summary-tab').disabled")
    update("#accept")
    update("#summary-tab")
    dismiss_calibration_download(browser)
    axis = browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.plots?.final).body.plots.final.x")
    divisor = 4096 // len(axis)
    browser.click('[data-tool="fit"]')
    browser.click("#edit-bounds")
    set_input("#degree", 1)
    add_interval(1, axis[100 // divisor], axis[650 // divisor - 1])
    add_interval(2, axis[2800 // divisor], axis[3700 // divisor - 1])
    update("#apply-tool")
    for label in ("Samples used in last fit", "Last fitted polynomial"):
        assert browser.js("""
            const button = [...document.querySelectorAll('#final-panel .legend button')].find(item => item.textContent === arguments[0]);
            if (!button || button.getAttribute('aria-pressed') !== 'false') return false;
            button.click();
            const shown = button.getAttribute('aria-pressed') === 'true';
            button.click();
            return shown;
        """, label)
    open_advanced("#menu-tables")
    for member in ("lhc", "rhc"):
        table = downloads.parent / f"{member}.txt"
        table.write_text("7000 1.75\n9000 1.75\n", encoding="ascii")
        browser.command("WebDriver:ElementSendKeys", id=browser.element(f'#tables-form input[name="{member}"]'),
                        text=str(table))
    browser.click('#tables-form button[type="submit"]')
    browser.until("return !document.querySelector('#tables-dialog').open", "calibration tables did not load")
    rest_mhz = browser.js("""
        const state = [...window.workspaceReplies].reverse().find(e => e.body?.state).body.state;
        return state.bbcs.find(bbc => bbc.slot === state.polarizations.LHC.bbc).rest_mhz;
    """)
    if 5900 < rest_mhz < 7000:
        browser.until("return document.querySelector('#final-panel .legend').textContent.includes('1.75 Jy/K')",
                      "imported calibration was not applied to the open summary")
    else:
        assert browser.js("return document.querySelector('#use-tables span:last-child').textContent") == "Get calibration tables"
        if not 8000 < rest_mhz < 14000:
            browser.click("#use-tables")
            browser.until("""
                return workspaceReplies.some(e => e.url.endsWith('/calibration/fetch') &&
                    e.body?.kind === 'calibration_coverage') &&
                    document.querySelector('#status').textContent.includes('No Desktop calibration table applies');
            """, "uncovered BBC did not report a calibration coverage error")
            assert browser.js("return document.querySelector('#calibration-epoch-warning').hidden")
    browser.click("#manual-factor")
    set_input("#factor", 1.15)
    update("#calibration-form button[type=submit]")
    snapshot("calibrated")
    update("#confirm")
    assert browser.js("return document.querySelector('#bbc-rhc').value") == "4"
    if browser.js("return document.querySelector('#bbc-rhc').value") != "2":
        choose_bbc(2)
    select_pair(2)
    fit_scan()
    update("#accept")
    update("#summary-tab")
    dismiss_calibration_download(browser)
    browser.click("#manual-factor")
    set_input("#factor", 1.35)
    update("#calibration-form button[type=submit]")
    update("#confirm")
    view("#combined-plot")
    update("#download")
    exported_state = browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.download).body.state")
    prior = browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.download).body.download")
    result = download_fits().rename(downloads / "initial-reduced.fits")
    snapshot("final")

    first, second = [pair["id"] for pair in exported_state["pairs"][:2]]
    upload_count = browser.js("return window.workspaceReplies.filter(e => e.url.endsWith('/review')).length")
    browser.click('[data-stage="LHC"]')
    select_pair(1)
    initial = running_stack(first, [first], exported_state["revision"])["plots"]["stack"]["traces"][0]["samples"]
    select_pair(2)
    fit_scan()
    update("#accept")
    select_pair(2)
    added = running_stack(second, [first, second], exported_state["revision"] + 1)
    second_residual = next(trace["samples"] for trace in added["plots"]["comparison"]["traces"]
                           if trace["name"] == "Current residual")
    two_pairs = added["plots"]["stack"]["traces"][0]["samples"]
    np.testing.assert_array_equal(two_pairs, np.mean([initial, second_residual], axis=0))

    select_pair(1)
    before_reject = running_stack(first, [first, second], added["state"]["revision"])
    before_plot = browser.js("return document.querySelector('#stack-plot').toDataURL()")
    update("#reject")
    revised = running_stack(first, [second], added["state"]["revision"] + 1)
    np.testing.assert_array_equal(revised["plots"]["stack"]["traces"][0]["samples"], second_residual)
    assert revised["plots"]["comparison"] == before_reject["plots"]["comparison"]
    browser.until(f"return document.querySelector('#stack-plot').toDataURL() !== {json.dumps(before_plot)}",
                  "the revised stack did not paint")
    revised_state = revised["state"]
    assert revised_state["id"] == exported_state["id"]
    assert revised_state["polarizations"]["RHC"] == exported_state["polarizations"]["RHC"]
    left = revised_state["polarizations"]["LHC"]
    assert left["decisions"][first] == dict(exported_state["polarizations"]["LHC"]["decisions"][first], status="rejected")
    assert left["bbc"] == 3 and left["factor"] == 1.15
    assert not left["summary"] and not left["confirmed"] and not left["final"]
    browser.js("fetch(arguments[0]).then(response => window.expiredStatus = response.status)", prior)
    browser.until("return window.expiredStatus === 404", "the earlier FITS remained downloadable after the pair revision")

    update("#summary-tab")
    assert "1.15 Jy/K" in browser.js("return document.querySelector('#final-panel .legend').textContent")
    update("#confirm")
    view("#combined-plot")
    update("#download")
    current = browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.download).body")
    current_url = current["download"]
    assert current["state"]["id"] == exported_state["id"]
    assert current["state"]["polarizations"]["RHC"] == exported_state["polarizations"]["RHC"]
    assert current_url != prior
    assert browser.js("return window.workspaceReplies.filter(e => e.url.endsWith('/review')).length") == upload_count
    with fits.open(result) as original, fits.open(download_fits()) as updated:
        assert not np.array_equal(original[1].data["Pol 1"], updated[1].data["Pol 1"])
        np.testing.assert_array_equal(original[1].data["Pol 2"], updated[1].data["Pol 2"])

    browser.click('[data-stage="RHC"]')
    browser.click("#summary-tab"); view("#final-plot")
    browser.click("#manual-factor")
    set_input("#factor", 1.4)
    update("#calibration-form button[type=submit]")
    browser.js("window.expiredStatus = null; fetch(arguments[0]).then(response => window.expiredStatus = response.status)", current_url)
    browser.until("return window.expiredStatus === 404", "superseded FITS remained downloadable")
    assert browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.state).body.state.polarizations.LHC.confirmed")
    print("Firefox verified joint pair and running-stack review, in-session revision and re-export, and stale FITS refusal")
    return result, exported_state


DESKTOP = '''
from pathlib import Path
from sys import argv, stdin
from importlib.metadata import version
import json
from ncu_salsa_rt4 import initialize_astronomy
from simpleSingleDishDataReductor.data.programmatic import PolarizationPlan, load_session, prepare_reduction
from simpleSingleDishDataReductor.data.review import BaselineSettings, FinalProposal, ScanProposal
root, target, archive = map(Path, argv[1:4])
state = json.load(stdin)
initialize_astronomy(iers_a=root / "finals2000A.all", iers_b=root / "eopc04.1962-now",
                     ut1_iers_b=root / "bundled-eopc04.1962-now", leap_seconds=root / "Leap_Second.dat",
                     de430=root / "de430.bsp")
settings = state["polarizations"]
bbcs = tuple(settings[pol]["bbc"] for pol in ("LHC", "RHC"))
assert bbcs == (3, 2)
session = load_session(archive, state["observing_mode"] == "on-off", False, bbcs)
desktop_pairs = session.prepared_observation.pairs
count = len(desktop_pairs)
pair_ids = [pair["id"] for pair in state["pairs"]]
assert len(set(pair_ids)) == len(pair_ids) == count
for web_pair, desktop_pair in zip(state["pairs"], desktop_pairs, strict=True):
    assert web_pair["number"] == desktop_pair.index + 1
    assert web_pair["members"] == [dict(name=member.filename, utc=member.utc) for member in desktop_pair.members]
print("Desktop and browser prepared the same ordered RAW scan pairs")
plans = []
for pol, pair_index, factor in (("LHC", 0, 1.15), ("RHC", 1, 1.35)):
    row = settings[pol]
    key = pair_ids[pair_index]
    assert row["order"] == [key] and row["confirmed"] and row["factor"] == factor
    current = row["decisions"][key]
    recorded_scan = current["fit"]
    assert recorded_scan["bounds"] == [[100, 650], [2800, 3700]]
    assert current["edits"] == ([[[1200, 1205]]] if pol == "LHC" else [])
    scan = BaselineSettings(recorded_scan["degree"], tuple(map(tuple, recorded_scan["bounds"])), recorded_scan["edge"])
    edits = tuple(tuple(bounds) for group in current["edits"] for bounds in group)
    scans = tuple(ScanProposal(i == pair_index, scan if i == pair_index else None, edits if i == pair_index else ())
                  for i in range(count))
    final = None
    if pol == "LHC":
        [step] = row["final"]
        assert step["kind"] == "fit"
        bounds = tuple((first, last + 1) for first, last in session.convertVelsToChannels(row["bbc"] - 1, step["bounds"]))
        divisor = 1 if state["observing_mode"] == "on-off" else 2
        assert bounds == ((100 // divisor, 650 // divisor), (2800 // divisor, 3700 // divisor)), (step, bounds)
        final = BaselineSettings(step["degree"], bounds, step["edge"])
    else:
        assert not row["final"]
    plans.append(PolarizationPlan(scans, FinalProposal(final, coefficient=factor)))
prepare_reduction(session, plans)
session.clearStack("RHC", export=True, destination=target, overwrite=False)
print("Desktop build", version("simpleSingleDishDataReductor"))
'''


def desktop_reference(root, astronomy, desktop, desktop_python, archive, settings, *, source=None, salsa=None,
                      script=DESKTOP, arguments=()):
    import os

    interpreter = desktop_python or desktop / ".venv/bin/python"
    if not interpreter.exists():
        return None
    locations = subprocess.check_output([interpreter, "-c", "import platformdirs; print(platformdirs.__path__[0])"], text=True)
    package = Path(locations.strip())
    isolated = root / "desktop-python"
    isolated.mkdir()
    (isolated / "platformdirs").symlink_to(package, target_is_directory=True)
    source = source.resolve() if source else desktop
    project = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    distribution = isolated / f"simplesingledishdatareductor-{project['version']}.dist-info"
    distribution.mkdir()
    (distribution / "METADATA").write_text(f"Name: {project['name']}\nVersion: {project['version']}\n", encoding="utf-8")
    target = root / "independent-desktop.fits"
    pythonpath = [source / "src", isolated] + ([salsa.resolve()] if salsa else [])
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, pythonpath)), PYTHONDONTWRITEBYTECODE="1",
               XDG_DATA_HOME=str(root / "desktop-data"))
    subprocess.run([sys.executable, "-c", script, str(astronomy), str(target), str(archive), *map(str, arguments)],
                   input=json.dumps(settings), text=True, cwd=root, env=env, check=True)
    return target
