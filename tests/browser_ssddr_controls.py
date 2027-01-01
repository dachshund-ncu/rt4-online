"""Offline Firefox checks for calibration changes, product revocation and reset."""

import json
from pathlib import Path
from shutil import copyfile
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from astropy.io import fits
import numpy as np

from browser_archive import OBSERVE, compare_session, download_result, switch_frame
from browser_smoke import Browser, PLOTS_READY, SAMPLES, free_port, process, wait_for
from browser_ssddr_followups import ReviewBrowser, instrument
from browser_ssddr_review import dismiss_calibration_download
from rt4_online.archive_live import refresh
from rt4_online.datasets import load_dataset


def revoked(browser, integrated):
    browser.js("""
        const form = document.querySelector('#archive-form');
        const {download, product, state} = [...requests].reverse().find(x => x.body?.download).body;
        const checks = [fetch(download)];
        if (arguments[0]) {
            const body = new URLSearchParams({...window.frameElement.viewerCredentials(),
                product: product.token, reduction_revision: state.revision});
            checks.push(fetch(form.action + '/' + state.id + '/viewer',
                {method: 'POST', headers: {'X-CSRF-Token': form.dataset.csrf}, body}));
        }
        window.revoked = null;
        Promise.all(checks).then(results => window.revoked = results.map(r => r.status));
    """, integrated)
    browser.until("return !!window.revoked", "stale requests did not complete")
    assert browser.js("return window.revoked") == ([404, 404] if integrated else [404])
    assert browser.js("""return document.querySelector('#menu-export').disabled &&
        document.querySelector('#download').disabled &&
        !document.querySelector('#open-viewer:not([hidden])')""")


def exercise(browser, home, downloads, integrated):
    instrument(browser)
    review = ReviewBrowser(browser)
    archives = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4/tests/data/archives"
    names = ["g30p398_20160517", "g12p89_20160517", "g23p207_20180120"]
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"),
                    text="\n".join(str(archives / (name + ".tar.bz2")) for name in names))
    browser.until("return document.querySelectorAll('#archive-rows tr').length === 3", "missing RAW")
    review.idle()
    ids = browser.js("return [...document.querySelectorAll('#archive-rows tr')].map(r => r.dataset.observation)")
    rows = [f'tr[data-observation="{key}"]' for key in ids]

    def start(index):
        browser.click(rows[index] + " td")
        browser.click("#open-archive")
        review.wait_scan(0)
        review.idle()
        state = review.state()
        assert state["id"] == ids[index] and not state["polarizations"]["LHC"]["decisions"]

    def decide(pol="LHC"):
        review.click("#accept")
        review.click("#discard")
        review.wait_scan(2, pol)
        decisions = review.state()["polarizations"][pol]["decisions"]
        assert {d["status"] for d in decisions.values()} == {"accepted", "rejected"}

    def samples(unit):
        browser.until(f"return rendered['final-plot']?.data?.unit.endsWith('({unit})')",
                      f"missing {unit} spectrum")
        return np.array(browser.js("return rendered['final-plot'].data.traces[0].samples"), dtype=float)

    def manual_factor():
        dismiss_calibration_download(browser)
        browser.click("#manual-factor")
        browser.js("document.querySelector('#factor').value = 2")
        review.click("#calibration-form button[type=submit]")
        return samples("Jy")

    def finish(*, calibrated=False, resume=False):
        plots = {}
        for pol in ("LHC", "RHC"):
            if not resume:
                decide(pol)
                review.click("#summary-tab")
            plots[pol] = manual_factor() if calibrated else samples("K")
            review.click("#confirm")

        browser.until("return !document.querySelector('#export-view').hidden", "no final spectra")
        if integrated:
            browser.until("return !document.querySelector('#open-viewer').hidden", "missing handoff")

        return plots

    def download(name):
        target = home / name
        download_result(browser, downloads).rename(target)
        review.idle()
        return target

    def reset(index):
        browser.click("#reset-reduction")
        browser.click("#confirm-reset")
        browser.until("return !document.querySelector('#welcome').hidden", "did not return to workspace")
        review.idle()
        assert "Not started" in browser.js(f"return document.querySelector('{rows[index]}').innerText")
        assert browser.js("return document.querySelector('#disable-tables').checked")

    start(0)
    finish(calibrated=True)
    scaled = download("scaled.fits")
    review.click("#back-workspace")
    start(1)
    browser.click('[data-tool="edit"]')
    review.ranges([(321, 330)])
    review.click("#apply-tool")
    decide()
    partial = review.state()["polarizations"]
    assert any(d["edits"] for d in partial["LHC"]["decisions"].values())
    review.click("#disable-tables")
    assert review.state()["polarizations"] == partial and not review.state()["automatic_calibration"]
    review.wait_scan(2)
    review.click("#back-workspace")
    browser.click(rows[2] + " td")
    review.click("#disable-all")
    browser.click(rows[0] + " td")
    revoked(browser, integrated)
    browser.js("location.reload()")
    browser.until("return document.querySelectorAll('#archive-rows tr').length === 3 && !window.requests",
                  "workspace did not reload")
    instrument(browser)
    assert browser.js("return [...document.querySelectorAll('#archive-rows tr')].every(r => r.lastChild.textContent === 'Off')")
    assert "Needs finalization" in browser.js(f"return document.querySelector('{rows[0]}').innerText")
    browser.click(rows[1] + " td")
    review.click("#open-archive")

    def check_pair(index, status):
        review.wait_scan(index)
        progress = browser.js("return document.querySelector('#pair-progress').innerText")
        assert progress == f"{status} · 1 accepted\n2 decided · 13 pending"
        state = review.state()
        assert state["id"] == ids[1] and state["polarizations"] == partial
        assert not state["automatic_calibration"]
        assert browser.js("return document.querySelector('#disable-tables').checked")

    check_pair(2, "Pending")
    review.select_pair(0)
    check_pair(0, "Accepted")
    browser.click("#reset-reduction")
    browser.click("#reset-dialog [value=cancel]")
    check_pair(0, "Accepted")
    assert browser.js("return !requests.some(r => r.url.endsWith('/reset'))")
    reset(1)
    start(1)
    review.click("#back-workspace")
    browser.click(rows[0] + " td")
    review.click("#open-archive")
    assert review.state()["needs_finalization"]
    restored = finish(resume=True)
    changed = download_result(browser, downloads)
    review.idle()
    if integrated:
        browser.click("#open-viewer")
        browser.until("return parent.location.hash === '#viewer'", "new FITS did not open")
        browser.command("WebDriver:SwitchToParentFrame")
        switch_frame(browser, "viewer")
        browser.until(PLOTS_READY, "viewer did not render the new product")
        mjd = load_dataset([changed])._spectra[0].mjd
        compare_session(browser, browser.js("return location.origin"),
                        [dict(path=changed.name, mjd_utc=mjd)], downloads)
        browser.command("WebDriver:SwitchToParentFrame")
        browser.click('[href="#ssddr"]')
        switch_frame(browser, "ssddr")
    changed = changed.rename(home / "changed.fits")
    reset(0)
    revoked(browser, integrated)
    start(0)
    native = finish()
    for pol in native:
        np.testing.assert_array_equal(restored[pol], native[pol])
    baseline = download("baseline.fits")
    with fits.open(scaled) as jy, fits.open(changed) as actual, fits.open(baseline) as fresh:
        assert actual[1].columns.units == fresh[1].columns.units == ["K", "K"]
        assert jy[1].columns.units == ["Jy", "Jy"]
        for i, name in enumerate(actual[1].columns.names, 1):
            np.testing.assert_array_equal(actual[1].data[name], fresh[1].data[name])
            np.testing.assert_array_equal(jy[1].data[name], fresh[1].data[name] * 2)
            assert actual[1].header[f"CALMETH{i}"] == "NONE"
            assert jy[1].header[f"CALCOEF{i}"] == 2
        assert dict(actual[1].header["CAL*"]) == dict(fresh[1].header["CAL*"])
    # Switch on again from Final spectra, then disable on a calibrated
    # product and on an edited polarization summary.
    review.click("#disable-tables")
    revoked(browser, integrated)
    scaled_plots = finish(calibrated=True, resume=True)
    download("second-scaled.fits")
    review.click("#disable-tables")
    revoked(browser, integrated)
    np.testing.assert_array_equal(samples("K"), scaled_plots["LHC"] / 2)
    review.click("#disable-tables")
    dismiss_calibration_download(browser)
    axis = browser.js("return rendered['final-plot'].data.x")
    browser.click('[data-tool="edit"]')
    review.ranges([(axis[101], axis[106])])
    review.click("#apply-tool")
    edited = manual_factor()
    edits = review.state()["polarizations"]["LHC"]["final"]
    assert edits
    review.click("#disable-tables")
    assert review.state()["polarizations"]["LHC"]["final"] == edits
    np.testing.assert_array_equal(samples("K"), edited / 2)
    print(home.name, "passed")


def main(workflow=exercise, *, launcher_setup=OBSERVE):
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        profile = directory / "profile"
        downloads = directory / "downloads"
        profile.mkdir()
        downloads.mkdir()
        port = free_port()
        (profile / "user.js").write_text(f"""
user_pref("marionette.port", {port});
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", {json.dumps(str(downloads))});
user_pref("browser.download.useDownloadDir", true);
user_pref("browser.helperApps.neverAsk.saveToDisk", "application/fits");
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 1);
user_pref("network.proxy.no_proxies_on", "localhost, 127.0.0.1");
user_pref("network.trr.mode", 5);
""")
        def connect():
            try:
                return socket.create_connection(("127.0.0.1", port), timeout=0.5)
            except OSError:
                return None

        root = directory / "live"
        band = root / "109.871+2.114" / "m_band"
        band.mkdir(parents=True)
        copyfile(SAMPLES[0], band / "a.fits")
        index = directory / "index.zip"
        refresh(root, index)
        with process(["firefox", "--headless", "--no-remote", "--profile", str(profile),
                      "--marionette", "about:blank"], directory / "firefox.log", directory):
            with wait_for(connect, "Firefox startup") as channel:
                channel.settimeout(45)
                browser = Browser(channel)
                browser.command("WebDriver:SetWindowRect", width=1440, height=920)
                for integrated in (False, True):
                    home = directory / ("integrated" if integrated else "standalone")
                    home.mkdir()
                    http = free_port()
                    url = f"http://127.0.0.1:{http}/"
                    launcher = Path(sys.executable).with_name("rt4fv" if integrated else "ssddr-online")
                    cmd = [sys.executable, "-c", launcher_setup, home / "events.log", launcher, "--port", str(http)]
                    if integrated:
                        cmd.extend(["--no-browser", "--integrated", "--archive-root", root,
                                    "--archive-index", index, "--archive-enable-all"])

                    def ready():
                        try:
                            with urlopen(url, timeout=3):
                                return True
                        except OSError:
                            return False

                    with process(cmd, home / "app.log", home):
                        wait_for(ready, "server startup")
                        browser.command("WebDriver:DeleteAllCookies")
                        browser.command("WebDriver:Navigate", url=url)
                        if integrated:
                            browser.click('[href="#ssddr"]')
                            switch_frame(browser, "ssddr")
                        try:
                            workflow(browser, home, downloads, integrated)
                        except Exception:
                            print(browser.js("return document.body.innerText.slice(0,1200)"))
                            raise
                        if integrated:
                            browser.command("WebDriver:SwitchToParentFrame")
                browser.command("WebDriver:DeleteSession")


if __name__ == "__main__":
    main()
