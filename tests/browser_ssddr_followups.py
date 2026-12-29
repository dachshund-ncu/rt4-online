"""Firefox acceptance for SSDDR shortcuts, plot edits, live tables and loading feedback."""

from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import socket
import subprocess
from threading import Thread
from time import sleep

from astropy.io import fits
import numpy as np

from browser_smoke import wait_for
from browser_ssddr_review import desktop_reference, dismiss_calibration_download
from browser_ssddr_workspace import DESKTOP_TABLES


@contextmanager
def throttle_uploads(port):
    """Use TCP backpressure on multipart bodies and hold the validation response."""
    class Proxy(BaseHTTPRequestHandler):
        def forward(self):
            upstream = HTTPConnection("127.0.0.1", port, timeout=90)
            try:
                upstream.putrequest(self.command, self.path, skip_host=True)
                for name, value in self.headers.items():
                    if name.lower() != "connection":
                        upstream.putheader(name, value)
                upstream.endheaders()
                remaining = int(self.headers.get("Content-Length", 0))
                upload = self.command == "POST" and self.path == "/review"
                while remaining:
                    chunk = self.rfile.read(min(remaining, 32768))
                    if not chunk:
                        return
                    upstream.send(chunk)
                    remaining -= len(chunk)
                    if upload:
                        sleep(0.014)
                response = upstream.getresponse()
                payload = response.read()
                if upload:
                    sleep(0.4)
                self.send_response(response.status)
                for name, value in response.getheaders():
                    if name.lower() not in ("connection", "content-length", "transfer-encoding"):
                        self.send_header(name, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            finally:
                upstream.close()

        do_GET = do_POST = do_DELETE = forward

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Proxy) as proxy:
        proxy.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 32768)
        thread = Thread(target=proxy.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{proxy.server_port}/"
        finally:
            proxy.shutdown()
            thread.join()


def instrument(browser):
    browser.js("""
        window.requests = [];
        window.waitForPreview = new Set();
        window.releasePreview = {};
        const realFetch = window.fetch;
        window.fetch = async (url, options) => {
            const request = typeof options?.body === 'string' ? JSON.parse(options.body) : {};
            const entry = {url: new URL(url, location.href).pathname, request};
            requests.push(entry);
            if (request.view === 'scan' && request.pair === window.failPreview) {
                window.failPreview = null;
                return new Response(JSON.stringify({error: 'Preview temporarily unavailable.'}), {status: 503});
            }
            const response = await realFetch(url, options);
            if (response.headers.get('content-type')?.includes('application/json')) entry.body = await response.clone().json();
            if (request.view === 'scan' && waitForPreview.has(request.pair)) {
                waitForPreview.delete(request.pair);
                await new Promise(resolve => { releasePreview[request.pair] = resolve; });
            }
            if (request.action === 'edit_final' && window.holdRemoval) {
                window.holdRemoval = false;
                await new Promise(resolve => { window.releaseRemoval = resolve; });
            }
            return response;
        };
        window.seenTransfers = [];
        const transfer = document.querySelector('#archive-transfer');
        const capture = () => {
            if (transfer.hidden) return;
            const stage = document.querySelector('#archive-transfer-stage').textContent;
            const progress = document.querySelector('#archive-progress');
            seenTransfers.push([stage, progress.hasAttribute('value') ? progress.value : null]);
        };
        new MutationObserver(capture).observe(transfer, {subtree: true, attributes: true, childList: true});
        const script = document.createElement('script');
        script.type = 'module';
        script.textContent = `
            import {SpectrumPlot} from './static/review_plot.js';
            const draw = SpectrumPlot.prototype.draw;
            window.rendered = {};
            SpectrumPlot.prototype.draw = function () {
                draw.call(this);
                if (this.data && !this.canvas.closest('[hidden]')) rendered[this.canvas.id] = this;
            };
        `;
        document.head.append(script);
    """)


class ReviewBrowser:
    def __init__(self, browser):
        self.browser = browser

    def idle(self, *, error=False):
        self.browser.until("return !document.querySelector('#open-archive').disabled", "operation did not finish")
        error_message = self.browser.js("""
            const status = document.querySelector('#status');
            return status.dataset.kind === 'error' ? status.textContent : '';
        """)
        if error:
            assert error_message
        else:
            assert not error_message, error_message

    def click(self, selector):
        self.browser.click(selector)
        self.idle()

    def select_pair(self, index):
        self.browser.js("document.querySelectorAll('#pair-list button')[arguments[0]].click()", index)

    def state(self):
        return self.browser.js("return [...requests].reverse().find(x => x.body?.state).body.state")

    def reply(self, action):
        return self.browser.js("return [...requests].reverse().find(x => x.request.action === arguments[0])?.body", action)

    def ranges(self, ranges, *, append=True):
        if self.browser.js("return document.querySelector('#interval-editor').hidden"):
            self.browser.click("#edit-bounds")
        for i, bounds in enumerate(ranges):
            if append:
                self.browser.click("#add-interval")
            self.browser.js("""
                const [index, bounds, append] = arguments;
                const rows = document.querySelectorAll('.interval-row');
                rows[append ? rows.length - 1 : index].querySelectorAll('input').forEach((input, side) => {
                    input.value = bounds[side];
                    input.dispatchEvent(new Event('input'));
                });
            """, i, list(bounds), append)

    def wait_scan(self, pair, pol="LHC"):
        self.browser.until(f"""
            return document.querySelector('#work-title').textContent === '{pol} · Pair {pair + 1}' &&
                document.querySelector('#scan-preview-feedback').hidden &&
                !!document.querySelector('#primary').getClientRects().length;
        """, "selected scan did not become visible")


def assert_numbered_markers(browser, bounds, role):
    assert browser.js("""
        const [bounds, role] = arguments;
        const graph = rendered['final-plot'], [low, high] = graph.range();
        const marks = graph.markers.filter(item => item.tool === role);
        if (JSON.stringify(marks.map(item => item.bounds)) !== JSON.stringify(bounds)) return false;
        const expected = role === 'fit' ? [85, 212, 174] : [255, 173, 101];
        const ctx = graph.canvas.getContext('2d'), ratio = devicePixelRatio;
        return bounds.flat().every(value => {
            const x = Math.round(ratio * (graph.left + (graph.right - graph.left) * (value - low) / (high - low)));
            const {data} = ctx.getImageData(x - 1, 15, 2, 60);
            let match = 0;
            for (let i = 0; i < data.length; i += 4) {
                if (expected.every((value, j) => data[i + j] === value)) match++;
            }
            return match >= 90;
        });
    """, [list(pair) for pair in bounds], role), (role, bounds)


def desktop_keys(root, astronomy, archive, desktop, desktop_python, source, salsa, screenshots):
    scratch = root / "desktop-keys"
    result = root / "desktop-keys.npz"
    interpreter = desktop_python or desktop / ".venv/bin/python"
    command = [os.path.abspath(interpreter), str(Path(__file__).with_name("capture_ssddr_desktop.py").resolve()),
               "--archive", str(archive), "--astronomy", str(astronomy), "--de430", str(astronomy / "de430.bsp"),
               "--scratch", str(scratch), "--screenshots", str(screenshots or scratch), "--fit-shortcut", str(result)]
    source = source.resolve() if source else desktop
    paths = [source / "src", salsa.resolve()] if salsa else [source / "src"]
    subprocess.run(command, env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONDONTWRITEBYTECODE="1",
                                    PYTHONPATH=os.pathsep.join(map(str, paths)), XDG_DATA_HOME=str(scratch)),
                   check=True)
    with np.load(result) as data:
        return dict(data)


def exercise_followups(browser, online_port, root, astronomy, downloads, invalid, salsa, desktop,
                       desktop_python, desktop_source, desktop_salsa, compare, screenshots):
    archives = salsa / "tests/data/archives"
    archive = archives / "g30p398_20160517.tar.bz2"
    second = archives / "g12p89_20160517.tar.bz2"
    existing = archives / "g23p207_20180120.tar.bz2"
    with throttle_uploads(online_port) as url:
        browser.command("WebDriver:Navigate", url=url)
        instrument(browser)
        review = ReviewBrowser(browser)

        def capture(name):
            if screenshots:
                browser.screenshot(screenshots / f"followup-{name}.png")

        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(existing))
        review.idle()
        browser.js("""
            const input = document.createElement('input');
            input.type = 'file'; input.multiple = true; input.id = 'drop-fixture';
            document.body.append(input);
            seenTransfers.length = 0;
        """)
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#drop-fixture"),
                        text="\n".join(map(str, (archive, invalid, second))))
        assert browser.js("""
            const input = document.querySelector('#drop-fixture');
            const zone = document.querySelector('.workspace-panel');
            const dataTransfer = new DataTransfer();
            for (const file of input.files) dataTransfer.items.add(file);
            const event = type => new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer});
            const drag = !zone.dispatchEvent(event('dragover')) && zone.closest('#welcome').hasAttribute('data-dragging');
            const drop = !zone.dispatchEvent(event('drop')) && !zone.closest('#welcome').hasAttribute('data-dragging');
            input.remove();
            return drag && drop;
        """)
        review.idle()
        assert browser.js("return location.href") == url
        progress = browser.js("return seenTransfers")
        for index in (1, 3):
            assert any(f"Uploading file {index} of 3" in text and value is not None and 0 < value < 1
                       for text, value in progress), progress
        assert any("Validating archives…" in text and value == 1 for text, value in progress), progress
        rows = browser.js("return [...document.querySelectorAll('#archive-rows tr')].map(row => row.children[0].textContent)")
        assert rows == [existing.name, archive.name, second.name]
        assert browser.js("return document.querySelector('#archive-successes') === null && document.querySelector('#archive-transfer').hidden")
        assert invalid.name in browser.js("return document.querySelector('#archive-errors').textContent")
        assert not browser.js("return requests.some(x => x.url.endsWith('/open'))")
        capture("drop-results")
        print("PASS archive drop and native throttled upload progress, validation and per-file outcomes")

        review.click("#open-archive")
        review.wait_scan(0)
        pairs = [item["id"] for item in review.state()["pairs"]]
        browser.js("window.waitForPreview = new Set(arguments[0])", [pairs[1], pairs[3]])
        browser.key("Right")
        browser.until(f"""
            return !!releasePreview[{pairs[1]!r}] && document.querySelector('#primary-panel').hidden &&
                document.querySelector('#scan-preview-note').textContent === 'Loading scan… · LHC · Scan 2';
        """, "cold scan loading state did not appear")
        assert browser.js("return !document.querySelector('#next-pair').disabled && !document.querySelector('#previous-pair').disabled")
        browser.key("Right", repeat=2)
        assert browser.js("return document.querySelector('#scan-preview-note').textContent").endswith("Scan 4")
        browser.js("releasePreview[arguments[0]]()", pairs[1])
        browser.until(f"""
            return !!releasePreview[{pairs[3]!r}] && document.querySelector('#primary-panel').hidden &&
                document.querySelector('#scan-preview-note').textContent === 'Loading scan… · LHC · Scan 4';
        """, "obsolete response affected the current loading state")
        capture("loading-scan")
        browser.js("releasePreview[arguments[0]]()", pairs[3])
        review.wait_scan(3)
        count = browser.js("return requests.filter(x => x.request.view === 'scan').length")
        for index in (1, 3, 0):
            review.select_pair(index)
            review.wait_scan(index)
        assert browser.js("return requests.filter(x => x.request.view === 'scan').length") == count
        browser.js("window.failPreview = arguments[0]", pairs[2])
        review.select_pair(2)
        browser.until("return !document.querySelector('#retry-scan-preview').hidden && document.querySelector('#primary-panel').hidden",
                      "a failed scan did not offer retry")
        browser.click("#retry-scan-preview")
        review.wait_scan(2)
        review.select_pair(0)
        review.wait_scan(0)
        print("PASS delayed scan preview, rapid navigation, obsolete replies, retry and warm cache hits")

        qt = desktop_keys(root, astronomy, archive, desktop, desktop_python, desktop_source, desktop_salsa, screenshots)
        review.ranges(((100, 650), (2800, 3700)))
        browser.js("document.querySelector('#degree').value = 1")
        review.click("#apply-tool")
        review.ranges(((120, 670), (2850, 3720)))
        browser.key("t")
        review.idle()
        action = review.reply("fit_scan")
        decision = action["state"]["polarizations"]["LHC"]["decisions"][pairs[0]]["fit"]
        assert decision == {"origin": "manual", "degree": 10, "bounds": [[120, 670], [2850, 3720]], "edge": 0.01}
        scan = action["plots"]
        # Degree-10 fits amplify small numerical differences between the Qt and web SALSA runtimes.
        fit_tolerance = 5e-8  # K
        def compare_fit(values, desktop_trace):
            np.testing.assert_allclose(values, qt[desktop_trace], rtol=0, atol=fit_tolerance)
            print(f"{desktop_trace}: max absolute Online–Desktop difference {np.max(np.abs(values - qt[desktop_trace])):.3g} K")

        compare_fit(scan["unfolded"]["traces"][-1]["samples"], "scan_baseline")
        compare_fit(scan["comparison"]["traces"][0]["samples"], "scan_residual")
        browser.until("""
            return rendered.primary?.data.traces.find(t => t.name === 'Baseline')?.samples[300] ===
                [...requests].reverse().find(x => x.request.action === 'fit_scan').body.plots.unfolded.traces.at(-1).samples[300];
        """, "T did not update the plotted scan baseline")
        assert browser.js("return document.querySelector('#fit-order').textContent") == "10"
        capture("degree-10-scan")
        review.click("#accept")
        review.click("#summary-tab")
        dismiss_calibration_download(browser)
        browser.key("t")
        review.idle()
        action = review.reply("fit_final")
        assert action["state"]["polarizations"]["LHC"]["final"][0]["degree"] == 10
        final = action["plots"]["final"]
        compare_fit(final["traces"][1]["samples"], "final_baseline")
        compare_fit(final["traces"][2]["samples"], "final_residual")
        capture("degree-10-final")
        print("PASS actual Firefox and Desktop T keystrokes in Scan Stacker and Final spectrum")

        axis = np.asarray(final["x"])
        fit_bounds = ((axis[210], axis[240]),)
        review.ranges(fit_bounds)
        browser.click('[data-tool="edit"]')
        review.ranges(((axis[0], axis[-1]),))
        browser.click("#apply-tool")
        review.idle(error=True)
        assert_numbered_markers(browser, ((axis[0], axis[-1]),), "edit")
        assert_numbered_markers(browser, fit_bounds, "fit")
        removal = ((axis[390], axis[401]),)
        newer = ((axis[550], axis[555]),)
        review.ranges(removal, append=False)
        browser.js("window.holdRemoval = true")
        browser.click("#apply-tool")
        browser.until("return !!window.releaseRemoval", "removal response was not held")
        review.ranges(newer, append=False)
        browser.js("window.releaseRemoval()")
        review.idle()
        assert_numbered_markers(browser, newer, "edit")
        assert_numbered_markers(browser, fit_bounds, "fit")
        review.click("#apply-tool")
        result = review.reply("edit_final")
        before = np.asarray(final["traces"][2]["samples"])
        expected = before.copy()
        for first, last in ((390, 401), (550, 555)):
            indices = np.arange(first, last + 1)
            expected[indices] = np.interp(indices, [first - 1, last + 1], expected[[first - 1, last + 1]])
        np.testing.assert_array_equal(result["plots"]["calibrated"]["traces"][0]["samples"], expected)
        browser.until("return rendered['final-plot'].markers.every(mark => mark.tool !== 'edit')",
                      "successful removal left temporary bounds on the final plot")
        assert_numbered_markers(browser, fit_bounds, "fit")
        capture("final-removal")
        print("PASS actual Final plot removal, failed retry, preserved fit markers and obsolete draft protection")

        browser.click("#pairs-tab")
        review.select_pair(0)
        review.wait_scan(0)
        values = np.asarray(review.state()["diagnostics"]["amplitude"][2])
        np.testing.assert_allclose(values, qt["amplitude"], rtol=1e-11, atol=0)
        excluded = int(np.argmin(np.where(np.arange(len(values)) == 0, np.inf, values)))
        review.select_pair(excluded)
        review.click("#discard")
        original = review.state()["polarizations"]["LHC"]
        browser.key("i")
        assert browser.js("return !document.querySelector('#threshold-panel').hidden")
        assert review.state()["polarizations"]["LHC"] == original

        def place_cut(value):
            point = browser.js("""
                const graph = rendered.amplitude, rect = graph.canvas.getBoundingClientRect();
                const [lo, hi] = graph.yView;
                return [Math.round(rect.left + graph.left + 0.45 * (graph.right - graph.left)),
                    Math.round(rect.top + graph.bottom - (graph.bottom - graph.top) * (arguments[0] - lo) / (hi - lo))];
            """, float(value))
            browser.pointer([dict(type="pointerMove", x=point[0], y=point[1], origin="viewport"),
                             dict(type="pointerDown", button=0), dict(type="pointerUp", button=0)])
            return browser.js("return rendered.amplitude.data.threshold")

        cut = place_cut(np.quantile(values, .35))
        new_cut = place_cut(np.quantile(values, .65))
        assert cut != new_cut and new_cut > values[excluded]
        assert review.state()["polarizations"]["LHC"] == original
        assert not browser.js("return requests.some(x => x.request.action === 'threshold_scan')")
        outside = browser.js("""
            const rect = document.querySelector('#temperature').getBoundingClientRect();
            return [Math.round(rect.left + rect.width / 2), Math.round(rect.top + rect.height / 2)];
        """)
        browser.pointer([dict(type="pointerMove", x=outside[0], y=outside[1], origin="viewport")])
        browser.until("""
            const plot = rendered.amplitude, [lo, hi] = plot.yView;
            if (plot.frame || plot.thresholdCursor) return false;
            const y = Math.round(devicePixelRatio * (plot.bottom -
                (plot.bottom - plot.top) * (plot.data.threshold - lo) / (hi - lo)));
            const data = plot.canvas.getContext('2d').getImageData(Math.round(plot.left * devicePixelRatio) + 10, y, 80, 1).data;
            return data.some((value, i) => i % 4 === 2 && value > 180 && value > data[i - 2] + 45);
        """, "the committed threshold line did not paint after the crosshair left")
        capture("threshold-preview")
        summaries = browser.js("return requests.filter(x => x.request.action === 'summary').length")
        browser.key("a")
        review.idle()
        assert browser.js("return document.querySelector('#work-title').textContent.startsWith('LHC · Pair ')")
        assert browser.js("return requests.filter(x => x.request.action === 'summary').length") == summaries
        threshold_response = review.reply("threshold_scan")
        assert threshold_response
        changed = threshold_response["state"]["polarizations"]["LHC"]
        expected_indices = [0] + [i for i, value in enumerate(values) if i not in (0, excluded) and value < new_cut]
        assert changed["order"] == [pairs[i] for i in expected_indices]
        for i, key in enumerate(pairs):
            status = "accepted" if i in expected_indices else "rejected"
            assert changed["decisions"][key]["status"] == status
        assert changed["decisions"][pairs[excluded]] == original["decisions"][pairs[excluded]]
        assert changed["decisions"][pairs[0]] == original["decisions"][pairs[0]]
        assert browser.js("return requests.filter(x => x.request.action === 'threshold_scan').length") == 1
        print("PASS actual Firefox I/A keys, native BBC amplitude threshold, ordering and manual decisions")

        review.click("#summary-tab")
        dismiss_calibration_download(browser)
        browser.click("#back-workspace")
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(archive))
        review.idle()
        review.click("#open-archive")
        review.wait_scan(0)
        browser.js("""
            const select = document.querySelector('#bbc-rhc');
            select.value = '2'; select.dispatchEvent(new Event('change'));
        """)
        review.idle()
        plotted, factors = [], []
        for pol in ("LHC", "RHC"):
            review.click("#accept")
            review.click("#summary-tab")
            dismiss_calibration_download(browser)
            browser.click(".menubar details:nth-of-type(2) summary")
            review.click("#menu-fetch-tables")
            state = review.state()
            factor = state["polarizations"][pol]["factor"]
            assert factor is not None and factor != 1
            factors.append(factor)
            acquired = browser.js("return [...requests].reverse().find(x => x.url.endsWith('/calibration/fetch')).body")
            assert acquired["source"] == ("fetched" if pol == "LHC" else "cached")
            assert acquired["band"] == "CALTAB_M"
            result = review.reply("table_calibration") if pol == "LHC" else review.reply("summary")
            data = result["plots"]["calibrated"]["traces"][0]["samples"]
            unscaled = result["plots"]["final"]["traces"][-1]["samples"]
            assert result["plots"]["calibration"]["method"] == "ENDPOINT"
            np.testing.assert_array_equal(data, np.asarray(unscaled) * factor)
            browser.until(f"return rendered['final-plot'].data.traces[0].samples[123] === {data[123]!r}",
                          "calibrated data did not reach the canvas")
            assert "Jy" in browser.js("return rendered['final-plot'].data.unit")
            plotted.append(data)
            capture(f"live-{pol.lower()}")
            review.click("#confirm")
        review.click("#download")
        reply = browser.js("return [...requests].reverse().find(x => x.body?.download).body")
        file = downloads / reply["filename"]
        wait_for(lambda: file.is_file() and file.stat().st_size and not list(downloads.glob("*.part")), "no calibrated FITS download")
        with fits.open(file) as hdus:
            assert hdus[1].columns.units == ["Jy", "Jy"]
            for index, row in enumerate(plotted, 1):
                np.testing.assert_array_equal(hdus[1].data[f"Pol {index}"], np.asarray(row)[::-1].astype(np.float32))
        reference = desktop_reference(root, astronomy, desktop, desktop_python, archive, reply["state"],
                                      source=desktop_source, salsa=desktop_salsa, script=DESKTOP_TABLES, arguments=("remote",))
        assert reference
        compare(file, reference, table_imports=True)
        print(f"Official M-band factors in Jy/K: LHC {factors[0]:.14g}, RHC {factors[1]:.14g}")
        print("PASS empty-cache Desktop-source fetch, cached reuse, plotted Jy samples and exact Desktop FITS comparison")
