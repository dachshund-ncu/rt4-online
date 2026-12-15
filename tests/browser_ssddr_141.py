"""Use Firefox and the ordinary launcher for Desktop 1.41 acceptance."""

from astropy.io import fits
import numpy as np

from browser_smoke import wait_for
from browser_ssddr_followups import ReviewBrowser, instrument
from browser_ssddr_review import desktop_reference
from browser_ssddr_workspace import DESKTOP_TABLES


def exercise_acceptance(browser, url, root, astronomy, downloads, archive, desktop, desktop_python,
                        desktop_source, desktop_salsa, compare, screenshots):
    browser.command("WebDriver:Navigate", url=url)
    instrument(browser)
    review = ReviewBrowser(browser)

    def capture(name):
        if screenshots:
            browser.until("return Object.values(rendered).every(graph => !graph.frame)", "plot did not finish drawing")
            browser.screenshot(screenshots / f"acceptance-141-{name}.png")

    def open_observation():
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(archive))
        review.idle()
        review.click("#open-archive")
        review.wait_scan(0)

    open_observation()
    assert review.state()["automatic_calibration"]
    browser.click(".menubar details:nth-of-type(2) summary")
    browser.js("""
        const select = document.querySelector('#bbc-other');
        select.value = '2'; select.dispatchEvent(new Event('change'));
    """)
    review.idle()
    browser.click(".menubar details:nth-of-type(2) summary")
    plotted = {}
    for pol in ("LHC", "RHC"):
        review.click("#accept")
        review.click("#summary-tab")
        summary = review.reply("summary")
        if pol == "LHC":
            assert review.state()["available_tables"] == {}
            assert browser.js("return document.querySelector('#confirm').disabled")
            download_button = "#download-calibration-tables"
            assert browser.js("return document.querySelector('#calibration-download-dialog').open")
            assert browser.js("return document.querySelector('#download-calibration-tables').textContent") == "Download calibration tables"
            capture("cold-summary")
            browser.js("""
                const fetchTables = window.fetch;
                let retry = false;
                window.fetch = async (url, options) => {
                    if (!String(url).endsWith('/calibration/fetch')) return fetchTables(url, options);
                    if (!retry) {
                        retry = true;
                        return new Response(JSON.stringify({error: 'Calibration download temporarily unavailable.'}), {status: 503});
                    }
                    const response = await fetchTables(url, options);
                    await new Promise(resolve => { window.completeCalibrationDownload = resolve; });
                    return response;
                };
            """)
            browser.click(download_button)
            review.idle(error=True)
            assert browser.js("""
                const note = document.querySelector('#calibration-download-note');
                return note.dataset.kind === 'error' && note.textContent.includes('temporarily unavailable') &&
                    !document.querySelector('#download-calibration-tables').disabled &&
                    document.querySelector('#calibration-download-dialog').open &&
                    document.querySelector('#confirm').disabled;
            """)
            browser.click(download_button)
            browser.until("return !!window.completeCalibrationDownload", "live download response did not arrive")
            assert browser.js("""
                return document.querySelector('#calibration-download-note').textContent.includes('Downloading') &&
                    document.querySelector('#download-calibration-tables').disabled;
            """)
            browser.js("window.completeCalibrationDownload()")
            review.idle()
            acquisition = browser.js("return requests.find(x => x.url.endsWith('/calibration/fetch')).body")
            assert acquisition["source"] == "fetched" and acquisition["band"] == "CALTAB_M"
            summary = review.reply("table_calibration")
        assert not browser.js("return document.querySelector('#calibration-download-dialog').open")
        assert browser.js("return requests.filter(x => x.url.endsWith('/calibration/fetch')).length") == 1
        factor = review.state()["polarizations"][pol]["factor"]
        bbc = review.state()["polarizations"][pol]["bbc"]
        calibrated = summary["plots"]["calibrated"]
        unscaled = summary["plots"]["final"]["traces"][-1]["samples"]
        samples = calibrated["traces"][0]["samples"]
        assert factor != 1 and calibrated["unit"] == "Jy"
        np.testing.assert_array_equal(samples, np.asarray(unscaled) * factor)
        browser.until(f"return rendered['final-plot']?.data.traces[0].samples[123] === {samples[123]!r}",
                      "calibrated samples did not reach the canvas")
        assert browser.js("""
            const label = String(arguments[0]) + ' Jy/K';
            const spectrum = document.querySelector('#final-panel .legend');
            const epoch = document.querySelector('#calibration-epoch-panel .legend');
            const sidebar = document.querySelector('.reduction-sidebar');
            return spectrum.getClientRects().length && spectrum.textContent.includes(label) &&
                epoch.getClientRects().length && epoch.textContent.includes(label) &&
                !sidebar.innerText.includes(label) && !sidebar.innerText.includes('CALTAB_M');
        """, factor)
        plotted[pol] = samples
        evaluation = summary["plots"]["calibration"]
        assert evaluation["epochs"] == [59140, 59140] and evaluation["method"] == "ENDPOINT"
        print(f"{pol} BBC {bbc}: {acquisition['urls'][pol]} · {factor:.14g} Jy/K · MJD {evaluation['epochs'][0]}")
        capture(f"calibrated-{pol.lower()}")
        if pol == "LHC":
            browser.click("#pairs-tab")
            review.wait_scan(1)
            browser.click("#summary-tab")
            browser.until("return document.querySelector('#calibration-epoch-panel .legend').getClientRects().length > 0",
                          "reopened summary did not show the calibration")
            assert not browser.js("return document.querySelector('#calibration-download-dialog').open")
            assert browser.js("return requests.filter(x => x.request.action === 'table_calibration').length") == 1
        review.click("#confirm")
    review.click("#download")
    reply = browser.js("return [...requests].reverse().find(x => x.body?.download).body")
    downloaded = downloads / reply["filename"]
    wait_for(lambda: downloaded.is_file() and downloaded.stat().st_size and not list(downloads.glob("*.part")),
             "Firefox did not download the Jy FITS")
    with fits.open(downloaded) as hdus:
        assert hdus[1].columns.units == ["Jy", "Jy"]
        for i, samples in enumerate(plotted.values(), start=1):
            np.testing.assert_array_equal(hdus[1].data[f"Pol {i}"], np.asarray(samples)[::-1].astype(np.float32))
    reference = desktop_reference(root, astronomy, desktop, desktop_python, archive, reply["state"],
                                  source=desktop_source, salsa=desktop_salsa, script=DESKTOP_TABLES, arguments=("remote",))
    assert reference
    with np.load(reference.with_suffix(".npz")) as desktop_preview:
        for pol, samples in plotted.items():
            np.testing.assert_array_equal(samples, desktop_preview[pol])
    compare(downloaded, reference, table_imports=True)
    print("PASS cold download and retry, calibrated summary reopen, plot legends and exact Desktop Jy FITS")

    browser.click("#back-workspace")
    open_observation()

    def point(plot, fraction_x, fraction_y):
        return browser.js("""
            const [id, x, y] = arguments;
            const graph = rendered[id], rect = graph.canvas.getBoundingClientRect();
            return [Math.round(rect.left + graph.left + x * (graph.right - graph.left)),
                    Math.round(rect.top + graph.top + y * (graph.bottom - graph.top))];
        """, plot, fraction_x, fraction_y)

    def move(to, duration=0):
        return dict(type="pointerMove", x=to[0], y=to[1], origin="viewport", duration=duration)

    def click(to):
        browser.pointer([move(to), dict(type="pointerDown", button=0), dict(type="pointerUp", button=0)])

    def click_bound(to):
        drifted = (to[0] + 6, to[1] + 3)
        browser.pointer([move(to), dict(type="pointerDown", button=0), move(drifted, 85), dict(type="pointerUp", button=0)])

    def select_method(value):
        current = browser.js("""
            const method = document.querySelector('#channel-selection-method');
            method.focus();
            return method.value;
        """)
        if current != value:
            browser.key("Down" if value == "drag" else "Up")
        assert browser.js("return document.querySelector('#channel-selection-method').value") == value

    def projected(plot, x):
        return browser.js("""
            const graph = rendered[arguments[0]];
            return graph.coordinate(arguments[1] - graph.canvas.getBoundingClientRect().left);
        """, plot, x)

    def marks(plot, tool):
        return browser.js("return rendered[arguments[0]].markers.filter(x => x.tool === arguments[1]).map(x => x.bounds)",
                          plot, tool)

    def check_selection(plot, tool, action):
        browser.click(f'[data-tool="{tool}"]')
        select_method("click")
        start, end = point(plot, .32, .72), point(plot, .13, .72)
        upper, lower = projected(plot, start[0]), projected(plot, end[0])
        axis = np.asarray(browser.js("return rendered[arguments[0]].data.x", plot))
        between = axis[(axis >= lower) & (axis <= upper)]
        expected = [float(between[0]), float(between[-1])]
        request_count = browser.js("return requests.length")
        click_bound(start)
        native = int(np.argmin(np.abs(axis - upper)))
        assert marks(plot, tool)[-1] == [axis[native]]
        assert browser.js("return document.querySelector('#channel-selection-status').value").endswith(f"Channel {native + 1}")
        select_method("drag")
        assert marks(plot, tool)[-1] == [axis[native]]
        select_method("click")
        click_bound(end)
        assert marks(plot, tool)[-1] == expected

        # A completed pair stays in place, and the same draft accepts a dragged interval.
        select_method("drag")
        first, last = point(plot, .70, .72), point(plot, .85, .72)
        lo, hi = projected(plot, first[0]), projected(plot, last[0])
        browser.pointer([move(first), dict(type="pointerDown", button=0), move(last, 150), dict(type="pointerUp", button=0)])
        drag = [int(np.ceil(lo)), int(np.floor(hi))] if plot == "primary" else [lo, hi]
        assert marks(plot, tool)[-2:] == [expected, drag]
        select_method("click")
        assert marks(plot, tool)[-2:] == [expected, drag]
        if plot == "primary":
            assert marks("overview", tool) == marks(plot, tool)
        assert browser.js("return requests.length") == request_count
        capture(action)
        review.click("#apply-tool")
        request = browser.js("return [...requests].reverse().find(x => x.request.action === arguments[0]).request", action)
        assert request["bounds"] == [expected, drag]

    assert browser.js("return document.querySelector('#channel-selection-method').value") == "click"
    check_selection("primary", "fit", "fit_scan")
    check_selection("primary", "edit", "edit_scan")
    review.click("#accept")
    review.click("#discard")
    review.wait_scan(2)
    before = review.state()["polarizations"]["LHC"]

    automatic = '[data-tool="threshold"]'
    browser.click(automatic)
    assert browser.js("return document.querySelector(arguments[0]).textContent.trim()", automatic) == "Automatic mode"
    assert browser.js("return document.querySelector(arguments[0]).querySelector('.icon').style.getPropertyValue('--glyph')",
                      automatic).endswith("robot-solid.svg')")
    assert browser.js("return document.querySelector(arguments[0]).getAttribute('aria-pressed')", automatic) == "true"
    browser.key("f")
    assert browser.js("return document.querySelector('#threshold-panel').hidden")
    browser.pointer([move(point("amplitude", .51, .50))])
    assert not browser.js("return !!rendered.amplitude.thresholdCursor")
    browser.key("i")
    assert browser.js("return document.querySelector(arguments[0]).getAttribute('aria-pressed')", automatic) == "true"
    assert browser.js("return document.querySelector('#channel-selection').hidden")
    assert browser.js("return !!rendered.amplitude.thresholdCursor")
    requests_before = browser.js("return requests.length")
    for x, y in ((.42, .42), (.58, .69)):
        at = point("amplitude", x, y)
        browser.pointer([move(at)])
        wait_for(lambda: browser.js("""
            const graph = rendered.amplitude, [x, y] = graph.thresholdCursor || [];
            if (x === undefined || graph.frame) return false;
            const r = graph.canvas.getBoundingClientRect(), scale = devicePixelRatio;
            const ctx = graph.canvas.getContext('2d');
            const px = at => Math.round(at * scale);
            const matches = (x, y) => [157, 143, 164].every((v, i) => ctx.getImageData(x, y, 1, 1).data[i] === v);
            const [clientX, clientY] = arguments[0];
            return Math.abs(x - (clientX - r.left)) < 1 && Math.abs(y - (clientY - r.top)) < 1 &&
                matches(px(x), px(graph.top + 10)) && matches(px(graph.left + 10), px(y));
        """, at), "amplitude crosshair did not follow and paint under the pointer")
    assert browser.js("return rendered.amplitude.data.threshold") is None
    capture("automatic-crosshair")
    browser.pointer([move(point("temperature", .52, .48))])
    assert not browser.js("return ['amplitude', 'temperature', 'primary'].some(id => !!rendered[id].thresholdCursor)")
    click(point("amplitude", .61, .71))
    assert browser.js("return Number.isFinite(rendered.amplitude.data.threshold)")
    assert browser.js("return requests.length") == requests_before
    capture("threshold-placed")
    browser.key("f")
    assert not browser.js("return !!rendered.amplitude.thresholdCursor")
    browser.key("i")
    click(point("amplitude", .61, .71))
    browser.key("a")
    review.idle()
    response = review.reply("threshold_scan")
    assert response and "stack" in response["plots"]
    after = response["state"]["polarizations"]["LHC"]
    for pair, decision in before["decisions"].items():
        if decision["status"] in ("accepted", "rejected"):
            assert after["decisions"][pair] == decision
    browser.until("return document.querySelector('#work-title').textContent === 'LHC · Stack summary'",
                  "threshold apply did not open the current summary")
    assert review.state()["polarizations"]["LHC"]["factor"] == float(browser.js("""
        return [...requests].find(x => x.request.action === 'table_calibration').body.state.polarizations.LHC.factor;
    """))
    assert not browser.js("return document.querySelector('#calibration-download-dialog').open")
    assert browser.js("return requests.filter(x => x.url.endsWith('/calibration/fetch')).length") == 1
    print("PASS real pointer crosshair, button/I state, threshold click and explicit A apply")

    check_selection("final-plot", "fit", "fit_final")
    check_selection("final-plot", "edit", "edit_final")
    print("PASS shared cache, native click bounds with drift, and drag intervals in scan and final tools")

    browser.click("#manual-factor")
    browser.js("document.querySelector('#factor').value = '2.5'")
    review.click('#calibration-form button[type="submit"]')
    browser.click("#pairs-tab")
    browser.click("#summary-tab")
    browser.until("return document.querySelector('#final-panel .legend').textContent.includes('2.5 Jy/K')",
                  "reopening the summary lost the manual coefficient")
    assert not browser.js("return document.querySelector('#calibration-download-dialog').open")
    print("PASS manual coefficient preserved when reopening with matching tables in cache")
