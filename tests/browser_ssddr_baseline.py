"""Verify rejected SALSA fits and recovery in standalone and integrated Firefox."""

from pathlib import Path

from browser_ssddr_controls import main
from browser_ssddr_followups import ReviewBrowser, instrument


DIAGNOSTIC = "Baseline order 10 is rank deficient on the selected samples."


def exercise(browser, home, downloads, integrated):
    instrument(browser)
    review = ReviewBrowser(browser)
    raw = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2"
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(raw))
    review.idle()
    review.click("#disable-tables")
    browser.click("#open-archive")
    review.wait_scan(0)

    def apply(degree):
        browser.js("document.querySelector('#degree').value = arguments[0]", degree)
        review.click("#apply-tool")

    def cleared():
        assert browser.js("""return document.querySelector('#baseline-warning').hidden &&
            !document.querySelector('canvas[aria-describedby="baseline-warning"]')""")

    def reject(plot, bounds):
        action = "fit_scan" if plot == "primary" else "fit_final"
        before = review.state()
        review.ranges([bounds])
        inputs = "return [...document.querySelectorAll('.interval-row input')].map(e => e.value)"
        draft = browser.js(inputs)
        assert len(draft) == 2
        browser.js("""
            const graph = rendered[arguments[0]];
            window.previousSpectrum = JSON.stringify(graph.data);
            window.previousMarkers = JSON.stringify(graph.markers);
        """, plot)
        apply(10)
        reply = review.reply(action)
        assert reply["kind"] == "baseline_rejected" and reply["error"].startswith(DIAGNOSTIC)
        assert "21/" in reply["error"]
        assert browser.js("""
            const graph = rendered[arguments[0]], warning = document.querySelector('#baseline-warning');
            const box = warning.getBoundingClientRect(), canvas = graph.canvas.getBoundingClientRect();
            const top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
            return warning.getAttribute('role') === 'alert' && box.height > 0 && warning.contains(top) &&
                graph.canvas.getAttribute('aria-describedby') === warning.id &&
                warning.nextElementSibling === graph.canvas.parentElement && Math.abs(box.bottom - canvas.top) < 2 &&
                warning.innerText.includes(arguments[1]) && warning.innerText.includes('Fit rejected') &&
                warning.innerText.includes('lower polynomial order') && warning.innerText.includes('wider fitting interval') &&
                warning.innerText.includes('LHC') && JSON.stringify(graph.data) === previousSpectrum &&
                JSON.stringify(graph.markers) === previousMarkers && graph.markers.length > 0;
        """, plot, DIAGNOSTIC)
        assert browser.js(inputs) == draft
        assert review.state() == before
        return before["revision"]

    review.ranges([[200, 3500]])
    apply(2)
    revision = reject("primary", [2000, 2020])
    assert browser.js("""return document.querySelector('#fit-order').textContent === '2' &&
        document.querySelector('#baseline-warning').innerText.includes('Scan 1') &&
        JSON.stringify(rendered.overview.markers) === previousMarkers""")
    apply(1)
    cleared()
    assert review.state()["revision"] == revision + 1
    assert review.state()["polarizations"]["LHC"]["scan_fit"]["degree"] == 1

    # Leave an alert behind and deliver the same diagnostic late for a cold preview.
    reject("primary", [2000, 2020])
    browser.js("""
        const send = window.fetch;
        window.fetch = async (url, options) => {
            if (!String(url).endsWith('/preview')) return send(url, options);
            window.fetch = send;
            await new Promise(resolve => window.releaseFailure = resolve);
            return new Response(JSON.stringify(arguments[0]), {status: 422});
        };
    """, review.reply("fit_scan"))
    browser.click("#next-pair")
    browser.until("return !!window.releaseFailure", "preview did not start")
    cleared()
    browser.click("#next-pair")
    browser.js("window.releaseFailure()")
    review.wait_scan(2)
    cleared()

    review.click("#accept")
    review.click("#summary-tab")
    browser.until("return !!rendered['final-plot']?.data", "summary missing")
    axis = browser.js("return rendered['final-plot'].data.x")
    browser.key("t")
    review.idle()
    result = review.reply("fit_final")["plots"]
    info = result["support"]
    assert info["origin"] == "default" and not info["risky"]
    assert info["last"] == len(axis) - len(axis)//100
    used = result["calibrated"]["traces"][1]["samples"]
    assert sum(x is not None for x in used) == info["count"]
    revision = reject("final-plot", [axis[1780], axis[1800]])
    apply(1)
    cleared()
    assert review.state()["revision"] == revision + 1
    assert review.state()["polarizations"]["LHC"]["final"][-1]["degree"] == 1
    assert browser.js("return document.querySelector('#baseline-support').innerText.includes('Review extrapolation')")
    review.click("#default-fit")
    assert review.reply("fit_final")["plots"]["support"]["origin"] == "default"
    reject("final-plot", [axis[1780], axis[1800]])
    review.click("#confirm")
    review.wait_scan(0, "RHC")
    cleared()
    assert review.state()["polarizations"]["LHC"]["final"][-1]["degree"] == 1
    print(home.name, "verified scan and final fit rejection, retained spectra and bounds, stale reply and recovery")


if __name__ == "__main__":
    main(exercise)
