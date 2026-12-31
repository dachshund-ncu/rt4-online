"""Verify preparation feedback, SALSA coverage warnings and re-confirmation in Firefox."""

from datetime import datetime, timedelta

from browser_ssddr_followups import ReviewBrowser, instrument
from browser_ssddr_review import dismiss_calibration_download
from browser_smoke import wait_for


def exercise_summary(browser, url, archive, root, screenshots, k_archive):
    browser.command("WebDriver:Navigate", url=url)
    instrument(browser)
    review = ReviewBrowser(browser)

    def capture(name):
        if screenshots:
            browser.screenshot(screenshots / f"summary-ux-{name}.png")

    def upload(path=archive):
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(path))
        review.idle()

    def start_status(label):
        wait_for(lambda: browser.js("""
            const panel = document.querySelector('#observation-preparation');
            const progress = panel.querySelector('progress');
            return !panel.hidden && panel.getBoundingClientRect().height > 0 &&
                document.querySelector('#preparation-stage').textContent === arguments[0] &&
                document.querySelector('#preparation-archive').textContent === arguments[1] &&
                progress.matches(':indeterminate') && document.querySelector('#open-archive').disabled;
        """, label, archive.name), f"workspace did not show {label}")

    upload()
    browser.js("""
        const fetchReview = window.fetch;
        window.openAttempts = 0;
        window.fetch = async (url, options) => {
            if (String(url).endsWith('/open') && options?.method === 'POST') {
                if (++window.openAttempts === 1) {
                    await new Promise(resolve => { window.failPreparation = resolve; });
                    return new Response(JSON.stringify({error: 'Preparation temporarily unavailable.'}), {status: 503});
                }
                const response = await fetchReview(url, options);
                if (window.openAttempts === 2) await new Promise(resolve => { window.releaseEnqueue = resolve; });
                return response;
            }
            const response = await fetchReview(url, options);
            if (String(url).endsWith('/open') && response.status === 200 && !window.releaseFirstScan) {
                await new Promise(resolve => { window.releaseFirstScan = resolve; });
            }
            return response;
        };
    """)
    browser.click("#open-archive")
    browser.until("return !!window.failPreparation", "first preparation request did not start")
    start_status("Queued")
    browser.js("document.querySelector('#archive-form').requestSubmit()")
    assert browser.js("return window.openAttempts") == 1
    browser.js("window.failPreparation()")
    review.idle(error=True)
    assert browser.js("return document.querySelector('#observation-preparation').hidden")
    assert "Preparation temporarily unavailable" in browser.js("return document.querySelector('#status').textContent")
    browser.click("#open-archive")
    start_status("Queued")
    browser.until("return !!window.releaseEnqueue", "queue admission did not arrive")
    browser.js("window.releaseEnqueue()")
    start_status("Preparing observation…")
    capture("preparing")
    browser.until("return !!window.releaseFirstScan", "the first real scan response did not arrive")
    assert browser.js("return document.querySelector('#workspace').hidden")
    browser.js("window.releaseFirstScan()")
    review.wait_scan(0)
    assert browser.js("return document.querySelector('#observation-preparation').hidden")
    assert browser.js("return window.openAttempts") == 2
    assert browser.js("return !requests.some(x => x.request.view === 'scan')")
    print("PASS queue admission, preparation progress, duplicate-start guard and first scan readiness")

    def set_bbc(pol, slot):
        browser.js("""
            const bbc = document.querySelector('#bbc-' + arguments[0]);
            bbc.value = String(arguments[1]); bbc.dispatchEvent(new Event('change'));
        """, pol.lower(), slot)
        review.idle()
        assert review.state()["selected_bbc"][pol] == slot

    def check_bbc_order(lhc, rhc):
        browser.click(".menubar details:nth-of-type(2) summary")
        controls = browser.js("""
            return [...document.querySelectorAll('#bbc-lhc, #bbc-rhc')].map(select =>
                [select.closest('label').firstChild.textContent.trim(), select.value,
                    select.getBoundingClientRect().top, select.getBoundingClientRect().height]);
        """)
        assert [row[:2] for row in controls] == [["BBC for LHC", str(lhc)], ["BBC for RHC", str(rhc)]]
        assert controls[0][2] < controls[1][2] and all(row[3] > 0 for row in controls)
        browser.click(".menubar details:nth-of-type(2) summary")

    def workspace_warning(*polarizations):
        warning = browser.js("""
            const cell = document.querySelector('#archive-rows [aria-selected=true]').cells[4];
            const warning = cell.querySelector('.calibration-warning');
            return warning && {text: warning.lastElementChild.textContent, details: warning.title,
                visible: warning.getBoundingClientRect().height > 0};
        """)
        if polarizations:
            assert warning["visible"] and warning["text"] == f"{' and '.join(polarizations)} outside calibration coverage"
            for name in polarizations:
                assert f"{name} observation" in warning["details"]
        else:
            assert warning is None

    def import_tables(left, right, *, overrides=False):
        browser.click(".menubar details:nth-of-type(2) summary")
        browser.click("#menu-tables")
        for pol, dates in (("lhc", left), ("rhc", right)):
            path = root / f"{pol}.txt"
            path.write_text("".join(f"{date - 50000:.17g} {factor}\n" for date, factor in zip(dates, (2, 4), strict=True)),
                            encoding="ascii")
            browser.command("WebDriver:ElementSendKeys", id=browser.element(f'#tables-form input[name="{pol}"]'),
                            text=str(path))
        review.click('#tables-form button[type="submit"]')
        if overrides:
            review.click("#use-tables")

    def date_label(mjd):
        date = datetime(1858, 11, 17) + timedelta(days=mjd)
        return f"{date.date().isoformat()} (MJD {str(mjd).removesuffix('.0')})"

    def warning(pol, expected_method, dates, endpoint=None):
        result = browser.js("""
            const now = [...requests].reverse().find(x => x.body?.plots?.calibration)?.body.plots.calibration;
            const warning = document.querySelector('#calibration-epoch-warning');
            return {calibration: now, visible: warning.getClientRects().length > 0, text: warning.textContent,
                ready: !document.querySelector('#confirm').disabled};
        """)
        calibration = result["calibration"]
        assert calibration["method"] == expected_method and calibration["coverage"] == list(dates)
        assert result["ready"]
        if endpoint is None:
            assert not result["visible"]
        else:
            assert result["visible"] and calibration["epochs"] == [endpoint, endpoint]
            assert browser.js("""
                const icon = document.querySelector('#calibration-epoch-warning .warning-icon');
                return icon.getAttribute('aria-hidden') === 'true' && icon.getBoundingClientRect().width > 0;
            """)
            which = "first" if endpoint == dates[0] else "last"
            assert f"{pol} observation on {review.state()['utc'][:10]} UTC" in result["text"]
            assert f"{date_label(dates[0])} through {date_label(dates[1])}" in result["text"]
            assert f"SALSA used the {which} entry from {date_label(endpoint)}" in result["text"]
        return calibration["factor"]

    initial = review.state()["selected_bbc"]
    check_bbc_order(initial["LHC"], initial["RHC"] or "")
    set_bbc("LHC", 4)
    set_bbc("RHC", 2)
    assert review.state()["selected_bbc"] == {"LHC": 4, "RHC": 2}
    set_bbc("LHC", 3)
    check_bbc_order(3, 2)
    observation = review.state()["mjd"]
    before = (observation + 2, observation + 4)
    after = (observation - 4, observation - 2)
    review.click("#accept")
    review.click("#summary-tab")
    dismiss_calibration_download(browser)
    assert browser.js("return document.querySelector('#calibration-epoch-warning').hidden && document.querySelector('#confirm').disabled")
    import_tables(before, after)
    assert warning("LHC", "ENDPOINT", before, before[0]) == 2
    capture("before-coverage")
    review.click("#confirm")
    review.wait_scan(0, "RHC")
    review.click("#accept")
    review.click("#accept")
    remaining = len(review.state()["pairs"]) - 1
    for index in range(2, remaining):
        review.wait_scan(index, "RHC")
        review.click("#discard")
    review.wait_scan(remaining, "RHC")
    review.click("#summary-tab")
    assert warning("RHC", "ENDPOINT", after, after[-1]) == 4
    capture("after-coverage")
    browser.click("#back-workspace")
    workspace_warning("LHC", "RHC")
    review.click("#open-archive")
    browser.until("return !document.querySelector('#confirm').disabled", "RHC summary did not resume")
    inside = (observation - 2, observation + 2)
    import_tables(before, inside, overrides=True)
    assert warning("RHC", "INTERP", inside) == 3
    browser.click("#back-workspace")
    workspace_warning("LHC")
    review.click("#open-archive")
    browser.until("return !document.querySelector('#confirm').disabled", "RHC summary did not reopen")
    order = review.state()["polarizations"]["RHC"]["order"]

    def finish():
        count = browser.js("return requests.filter(x => x.request.action === 'confirm').length")
        assert browser.js("return document.querySelector('#confirm').textContent.trim()") == "Finish reduction"
        browser.click("#confirm")
        browser.until("return document.querySelector('#work-title').textContent === 'Final spectra'", "Finish reduction did not open Final spectra")
        assert browser.js("return requests.filter(x => x.request.action === 'confirm').length") == count + 1
        reply = review.reply("confirm")
        assert reply["state"]["stage"] == "Export" and reply["state"]["polarizations"]["RHC"]["confirmed"]
        return reply

    first = finish()
    browser.click("#back-workspace")
    workspace_warning("LHC")
    capture("workspace-lhc-warning")
    review.click("#open-archive")
    browser.click('[data-stage="RHC"]')
    review.wait_scan(remaining, "RHC")
    check_bbc_order(3, 2)
    browser.click("#summary-tab")
    browser.until("return !document.querySelector('#confirm').disabled", "unchanged reduction did not become ready to finish")
    repeated = finish()
    assert repeated["plots"]["calibrated"] == first["plots"]["calibrated"]
    assert repeated["state"]["polarizations"]["RHC"]["order"] == order
    print("PASS unchanged reduction finishes again from Final spectra → Edit RHC → Finish RHC")

    # Export an actual product, then change which scans go into the RHC stack.
    review.click("#download")
    old_download = browser.js("return [...requests].reverse().find(x => x.body?.download).body.download")
    browser.click('[data-stage="RHC"]')
    review.wait_scan(remaining, "RHC")
    summary_count = browser.js("return requests.filter(x => x.request.action === 'summary').length")
    review.click("#accept")
    review.wait_scan(0, "RHC")
    edited = review.state()
    assert edited["polarizations"]["RHC"]["order"] == [*order, edited["pairs"][remaining]["id"]]
    assert not edited["polarizations"]["RHC"]["confirmed"] and not edited["export_current"]
    assert edited["polarizations"]["RHC"]["factor"] == 3
    assert browser.js("return requests.filter(x => x.request.action === 'summary').length") == summary_count
    assert browser.js("return document.querySelector('#work-title').textContent") == "RHC · Pair 1"
    browser.js("fetch(arguments[0]).then(response => window.oldFitsStatus = response.status)", old_download)
    browser.until("return window.oldFitsStatus === 404", "decision change left the old FITS available")
    review.click("#summary-tab")
    assert warning("RHC", "INTERP", inside) == 3
    revised = finish()
    assert revised["plots"]["calibrated"]["traces"][0]["samples"] != first["plots"]["calibrated"]["traces"][0]["samples"]
    assert revised["state"]["polarizations"]["LHC"] == first["state"]["polarizations"]["LHC"]
    print("PASS edited reduction stays in scan review, revokes old FITS and finishes successfully after rebuilding")

    browser.click('[data-stage="LHC"]')
    review.wait_scan(1, "LHC")
    set_bbc("LHC", 4)
    assert review.state()["selected_bbc"] == {"LHC": 4, "RHC": 2}
    browser.click("#back-workspace")
    workspace_warning()
    upload()
    review.click("#open-archive")
    review.wait_scan(0)
    set_bbc("RHC", 2)
    left = (observation, observation + 2)
    right = (observation - 2, observation)
    import_tables(left, right)
    review.click("#accept")
    review.click("#summary-tab")
    assert warning("LHC", "EXACT", left) == 2
    assert review.reply("summary")["plots"]["calibration"]["epochs"] == [observation, observation]
    review.click("#confirm")
    review.wait_scan(0, "RHC")
    review.click("#accept")
    review.click("#summary-tab")
    assert warning("RHC", "EXACT", right) == 4
    assert review.reply("summary")["plots"]["calibration"]["epochs"] == [observation, observation]
    import_tables(left, inside, overrides=True)
    assert warning("RHC", "INTERP", inside) == 3
    capture("inside-coverage")
    finish()
    browser.click("#back-workspace")
    workspace_warning()
    print("PASS coverage warning before and after each polarization's range, with none inside or at either endpoint")
    print("PASS LHC-first selectors and lasting one-polarization warning, with no stale warning after a table or BBC change")

    upload(k_archive)
    review.click("#open-archive")
    review.wait_scan(0)
    assert all(22000 < bbc["rest_mhz"] < 23000 for bbc in review.state()["bbcs"])
    review.click("#accept")
    review.click("#summary-tab")

    def check_kelvin():
        browser.until("return !document.querySelector('#confirm').disabled", "K confirmation blocked")
        assert browser.js("""
            return !document.querySelector('#calibration-download-dialog').open &&
                document.querySelector('#use-tables').disabled &&
                !document.querySelector('#manual-factor').disabled &&
                document.querySelector('#calibration-status').textContent.includes('stays in K');
        """)

    check_kelvin()

    def observing_mode(value, allow=False):
        browser.js("""
            window.confirmMode = 0;
            window.confirm = () => { window.confirmMode++; return arguments[1]; };
            const field = document.querySelector('#advanced-mode');
            field.value = arguments[0];
            field.dispatchEvent(new Event('change'));
        """, value, allow)
        review.idle()
        return browser.js("return window.confirmMode")

    assert review.state()["mode_info"]["requested"] == "auto"
    assert observing_mode("frequency-switch") == 0
    assert review.state()["polarizations"]["LHC"]["summary"]
    assert observing_mode("on-off") == 1
    assert review.state()["mode_info"]["effective"] == "frequency_switch"
    assert observing_mode("auto") == 0
    browser.click("#back-workspace")
    workspace_warning()
    review.click("#open-archive")
    check_kelvin()
    review.click("#confirm")
    review.wait_scan(0, "RHC")
    assert observing_mode("on-off", True) == 1
    review.wait_scan(0)
    assert review.state()["observing_mode"] == "on-off"
    assert not review.state()["polarizations"]["LHC"]["order"]
    assert "ON/OFF · Manual" in browser.js("return document.querySelector('#observation').textContent")
    capture("mode-manual")
    assert observing_mode("auto") == 0
    review.wait_scan(0)
    assert review.state()["observing_mode"] == "frequency-switch"
    capture("mode-auto")
    print("PASS K-band summary, resume and confirmation without a calibration prompt")
