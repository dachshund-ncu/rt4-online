"""Firefox acceptance for multi-observation SSDDR handoff using private RAW reductions."""

from pathlib import Path
from shutil import copyfile

from browser_archive import compare_session, switch_frame
from browser_smoke import PLOTS_READY
from browser_ssddr_controls import main
from browser_ssddr_followups import ReviewBrowser, instrument
from browser_ssddr_review import dismiss_calibration_download
from rt4_online.datasets import load_dataset


def exercise(browser, home, downloads, integrated):
    assert browser.js("return !document.querySelector('#archive-product, #archive-selected, #archive-reduced')")
    if not integrated:
        assert browser.js("return !document.querySelector('#viewer-selection, #open-selected, #open-viewer')")
        return

    def archive():
        root = home.parent / "live"
        return (home.parent / "index.zip").read_bytes(), {
            p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()
        }

    assert browser.js("return document.querySelector('#open-selected').textContent") == 'Open selected in RT4SV++ Online'
    before = archive()
    url = browser.js("return location.origin")
    instrument(browser)
    review = ReviewBrowser(browser)
    raw = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4/tests/data/archives"
    first = raw / "g30p398_20160517.tar.bz2"
    duplicate = home / first.name
    copyfile(first, duplicate)
    files = [first, duplicate, raw / "g12p89_20160517.tar.bz2", raw / "g23p207_20180120.tar.bz2"]
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text="\n".join(map(str, files)))
    browser.until("return document.querySelectorAll('#archive-rows tr input:disabled').length === 4", "missing RAW")
    review.idle()
    ids = browser.js("return [...document.querySelectorAll('#archive-rows tr')].map(r => r.dataset.observation)")
    rows = [f'tr[data-observation="{key}"]' for key in ids]

    def start(i, off=False):
        browser.click(rows[i] + " td")
        if off:
            review.click("#disable-tables")
        browser.click("#open-archive")
        review.wait_scan(0)
        review.idle()

    def finish(i, resume=False):
        for pol in ("LHC", "RHC"):
            if not resume:
                if i == 1:
                    review.click("#discard")
                review.click("#accept")
                review.click("#summary-tab")
                if i == 2:
                    dismiss_calibration_download(browser)
                    browser.click("#manual-factor")
                    browser.js("document.querySelector('#factor').value = 2")
                    review.click("#calibration-form button[type=submit]")
            browser.until("return !document.querySelector('#confirm').disabled", "missing summary")
            review.click("#confirm")
        browser.until("return !document.querySelector('#open-viewer').hidden", "missing product")
        review.click("#back-workspace")
        browser.until(f"return document.querySelector('{rows[i]} input:enabled') !== null", "missing checkbox")

    for i in range(3):
        start(i, off=i < 2)
        finish(i)
    start(3)
    review.click("#accept")
    partial = review.state()["polarizations"]
    review.click("#back-workspace")
    assert browser.js(f"return document.querySelector('{rows[3]} input').disabled")
    browser.js("""
        const send = window.fetch;
        window.handoffs = [];
        window.fetch = (url, options) => {
            if (String(url).endsWith('/review/viewer')) {
                handoffs.push([options.method, options.body instanceof URLSearchParams, [...options.body]]);
            }
            return send(url, options);
        };
        const upload = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.send = function(body) { handoffs.push('xhr'); return upload.call(this, body); };
    """)

    def transfer(indices):
        # Use the exact stored bytes and original FITS names, including collisions.
        direct = []
        for i in indices:
            path, = (home / "workspaces").glob(f"*/review-{ids[i]}/result.fits")
            name = browser.js("""
                return [...requests].reverse().find(x => x.body?.filename && x.body?.state?.id === arguments[0]).body.filename;
            """, ids[i])
            target = home / str(i) / name
            target.parent.mkdir(exist_ok=True)
            copyfile(path, target)
            direct.append(dict(path=target.relative_to(home), mjd_utc=load_dataset([target])._spectra[0].mjd))
        direct.sort(key=lambda row: row["mjd_utc"])
        assert browser.js("return document.querySelector('#selected-count').textContent") == f"{len(indices)} selected"
        count = browser.js("return requests.length")
        browser.click("#open-selected")
        browser.until("return parent.location.hash === '#viewer'", "selection did not open")
        method, encoded, body = browser.js("return handoffs.at(-1)")
        assert method == "POST" and encoded
        assert sorted(k for k, v in body) == ["csrf", "revision"] + ["selection"] * len(indices)
        assert [v.split(':')[0] for k, v in body if k == "selection"] == [ids[i] for i in indices]
        assert browser.js("return requests.slice(arguments[0]).map(r=>r.url)", count) == ["/ssddr/review/viewer"]
        browser.command("WebDriver:SwitchToParentFrame")
        switch_frame(browser, "viewer")
        browser.until(PLOTS_READY, "viewer did not render")
        compare_session(browser, url, direct, home)
        current = browser.js("return document.querySelector('#viewer').dataset.datasetUrl")
        browser.command("WebDriver:SwitchToParentFrame")
        browser.click('[href="#ssddr"]')
        switch_frame(browser, "ssddr")
        assert browser.js("return document.querySelectorAll('#archive-rows input:checked').length") == len(indices)
        assert not list(downloads.iterdir())
        return current, body

    browser.until("return document.querySelectorAll('#archive-rows input:enabled').length === 3", "products not ready")
    browser.click(rows[0] + " input")
    browser.click(rows[1] + " input")
    assert browser.js(f"""return document.querySelector('{rows[3]}').getAttribute('aria-selected') === 'true'""")
    previous, _ = transfer([0, 1])
    browser.until("return !document.querySelector('#select-completed').disabled", "selection unavailable")
    browser.click("#select-completed")
    browser.until("return !document.querySelector('#open-selected').disabled", "selection not ready")
    browser.click("#open-selected")
    browser.until("""
        const message = document.querySelector('#status').textContent;
        return message.includes('K (') && message.includes('Jy (') && message.includes('Conflicting');
    """, "mixed units accepted")
    assert browser.js("return frameElement.viewerCredentials().revision") == previous.split("/")[-1]
    review.click("#disable-all")
    assert browser.js(f"""return document.querySelector('{rows[2]} input').disabled &&
        document.querySelector('#open-selected').disabled && document.querySelector('{rows[2]}').textContent.includes('Needs finalization')""")
    browser.click("#clear-selected")
    browser.click(rows[2] + " td")
    review.click("#open-archive")
    finish(2, resume=True)
    browser.until("return !document.querySelector('#select-completed').disabled", "selection unavailable")
    browser.click("#select-completed")
    browser.until("return !document.querySelector('#open-selected').disabled", "selection not ready")
    current, body = transfer([0, 1, 2])
    assert previous != current
    browser.click(rows[3] + " td")
    review.click("#open-archive")
    review.wait_scan(1)
    assert review.state()["polarizations"] == partial
    review.click("#back-workspace")
    browser.until("return !document.querySelector('#open-selected').disabled", "selection lost after review")
    # Simulate another tab in the same reducer session resetting a checked observation.
    browser.js("""
        const form = document.querySelector('#archive-form');
        const [id, revision] = arguments[0].split(':');
        fetch(form.action + '/' + id + '/reset', {method:'POST',
            headers:{'Content-Type':'application/json','X-CSRF-Token':form.dataset.csrf},
            body: JSON.stringify({revision:Number(revision)})}).then(r => window.resetDone = r.ok);
    """, dict(body)["selection"])
    browser.until("return window.resetDone", "reset failed")
    browser.click("#open-selected")
    browser.until("return document.querySelector('#status').textContent.includes('g12p89')", "missing blocked observation")
    assert browser.js("return frameElement.viewerCredentials().revision") == current.split("/")[-1]
    assert browser.js("return parent.location.hash === '#ssddr' && !handoffs.includes('xhr')")
    assert archive() == before and not list(downloads.iterdir())

    browser.command("WebDriver:SwitchToParentFrame")
    browser.command("WebDriver:Navigate", url=url + "/ssddr/")
    owner = browser.js("return document.querySelector('#archive-form').dataset.csrf")
    browser.command("WebDriver:DeleteAllCookies")
    browser.command("WebDriver:Navigate", url=url)
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    assert owner != browser.js("return document.querySelector('#archive-form').dataset.csrf")
    browser.js("""
        const body = new URLSearchParams(arguments[0]);
        for (const [k,v] of Object.entries(frameElement.viewerCredentials())) body.set(k,v);
        const headers = {'X-CSRF-Token': document.querySelector('#archive-form').dataset.csrf};
        Promise.all([fetch('/ssddr/review/viewer', {method:'POST', headers, body}), fetch(arguments[1])])
            .then(results => window.denied = results.map(r => r.status));
    """, body, current)
    browser.until("return !!window.denied", "independent session check did not finish")
    assert browser.js("return denied") == [404, 404]
    print("Bulk handoff passed")


if __name__ == "__main__":
    main(exercise)
