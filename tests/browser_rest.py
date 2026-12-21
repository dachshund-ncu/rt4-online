"""Firefox acceptance for RAW REST policy, preparation lifetime and modern FITS."""

from hashlib import sha256
from io import BytesIO
import json
import tarfile
from zipfile import ZipFile

from astropy.io import fits

from browser_archive import download_result, switch_frame
from browser_refresh import browser_session
from browser_smoke import PLOTS_READY, wait_for
from browser_ssddr_automation import LAUNCHER
from browser_ssddr_controls import main
from browser_ssddr_followups import ReviewBrowser, instrument
from compare_rest import G32, POLICIES, PRODUCER


# Enable imports only on the harness's temporary live archive. Record what
# reaches viewer admission, without changing its input stream position.
TEST_LAUNCHER = LAUNCHER.replace("runpy.run_path", """
if "--integrated" in sys.argv:
    sys.argv.append("--allow-uploads")
runpy.run_path""").replace("    return load(*args, **kwargs)", """
    from hashlib import sha256
    for source in args[0]:
        if hasattr(source, "stream"):
            stream = source.stream
            position = stream.tell()
            (scratch / "viewer.sha256").write_text(sha256(stream.read()).hexdigest())
            stream.seek(position)
    return load(*args, **kwargs)""")


def outside_range(target):
    """Synthetic RAW with an identified declaration outside the M correction interval."""
    with tarfile.open(G32) as source, tarfile.open(target, "w:bz2") as output:
        for member in source:
            data = source.extractfile(member) if member.isfile() else None
            if data:
                data = BytesIO(data.read().replace(b"6668.519", b"6668.524"))
            output.addfile(member, data)


def exercise(browser, home, downloads, integrated):
    review = ReviewBrowser(browser)

    def choose(selector, value):
        browser.js("""
            const select = document.querySelector(arguments[0]);
            select.value = arguments[1];
            select.dispatchEvent(new Event('change'));
        """, selector, value)

    def upload(paths, count):
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text="\n".join(map(str, paths)))
        browser.until(f"return document.querySelectorAll('#archive-rows tr').length === {count} && "
                      "!document.querySelector('#archive').disabled", "RAW upload")
        review.idle()

    def policy():
        return browser.js("return document.querySelector('#rest-policy').value")

    def reload_page():
        browser.js("location.reload()")
        browser.until("return !!document.querySelector('#rest-policy') && !window.requests", "reload")
        instrument(browser)

    def reset():
        browser.click("#reset-reduction")
        browser.click("#confirm-reset")
        browser.until("return !document.querySelector('#welcome').hidden && "
                      "document.querySelector('#reset-reduction').disabled", "reset")
        review.idle()

    def check_file(path, expected):
        header = fits.getheader(path, 1)
        assert fits.getval(path, "VERSION", ext=0) == PRODUCER
        assert header["RESTPOL"] == expected and header["MOLECULE"] == "CH3OH 6668"
        assert header["FREQ"] == (6668519000 if expected == "native" else 6668518000)
        for n in (1, 2):
            assert header[f"RDECL{n}"] == 6668519000 and header[f"TRNID{n}"] == "ch3oh_6668"
            assert header[f"RCHANG{n}"] == (expected != "native") and header[f"TUNGRID{n}"]
            assert header[f"RCORR{n}"] == (0 if expected == "native" else -1000)
            assert f"TUNDIFF{n}" in header

    assert policy() == "legacy_bounded"
    if not integrated:
        choose("#theme-select", "light")
    instrument(browser)
    upload([G32], 1)
    review.click("#disable-tables")
    if not integrated:
        choose("#rest-policy", "native")
        with browser_session(home) as second:
            second.command("WebDriver:Navigate", url=browser.js("return location.href"))
            instrument(second)
            assert second.js("return document.querySelector('#rest-policy').value") == "legacy_bounded"
            second.command("WebDriver:ElementSendKeys", id=second.element("#archive"), text=str(G32))
            second.until("return document.querySelectorAll('#archive-rows tr').length === 1", "second upload")
            second.click("#open-archive")
            browser.click("#open-archive")
            ReviewBrowser(second).wait_scan(0)
            review.wait_scan(0)
            assert ReviewBrowser(second).state()["rest"]["policy"] == "legacy_bounded"
            assert review.state()["rest"]["policy"] == "native"
            reset()
        print("Independent profiles prepared the same RAW with different policies", flush=True)
    for i, current in enumerate(POLICIES):
        choose("#rest-policy", current)
        reload_page()
        assert policy() == current
        browser.click("#open-archive")
        review.wait_scan(0)
        assert review.state()["rest"]["policy"] == current
        review.click("#accept")
        review.click("#back-workspace")
        choose("#rest-policy", POLICIES[(i + 1) % 3])
        identity = review.state()["rest"]
        cache, = (path.with_name("cache.pickle") for path in home.glob("workspaces/*/review-*/data/metadata.json")
                  if json.loads(path.read_bytes())["rest"] == identity)
        cache.unlink()
        reload_page()
        browser.click("#open-archive")
        review.wait_scan(0)
        assert review.state()["rest"]["policy"] == current
        for pol in ("LHC", "RHC"):
            if pol == "RHC":
                review.click("#accept")
            review.click("#summary-tab")
            review.click("#confirm")
        browser.until("return !document.querySelector('#export-view').hidden", "manual confirmation")
        assert cache.exists()
        browser.click("#properties")
        text = browser.js("return document.querySelector('#properties-data').innerText")
        assert "6668.519000 MHz" in text and "CH3OH 6668" in text and "6668.519200 MHz" in text, text
        assert ("-1000 Hz" in text) == (current != "native")
        browser.click('[data-close="properties-dialog"]')
        path = download_result(browser, downloads).rename(home / (current + ".fits"))
        check_file(path, current)
        if integrated:
            browser.click("#open-viewer")
            browser.until("return parent.location.hash === '#viewer'", "handoff")
            browser.command("WebDriver:SwitchToParentFrame")
            switch_frame(browser, "viewer")
            browser.until(PLOTS_READY, "viewer plots")
            assert (home / "viewer.sha256").read_text() == sha256(path.read_bytes()).hexdigest()
            browser.click("#open-properties")
            assert current in browser.js("return document.querySelector('#header-table-container').innerText")
            browser.click("#observation-properties button[type=submit]")
            browser.command("WebDriver:SwitchToParentFrame")
            browser.click('[href="#ssddr"]')
            switch_frame(browser, "ssddr")
            browser.click("#archive-product")
            browser.until("return parent.location.hash === '#archive'", "archive staging")
            browser.command("WebDriver:SwitchToParentFrame")
            browser.until("return !!document.querySelector('#import-list [data-status]')", "review")
            staged, = home.parent.glob("index.zip.imports/batch-*/*/*.fits")
            assert staged.read_bytes() == path.read_bytes()
            assert browser.js("return document.querySelector('#import-list [data-status]').dataset.status") == "New source"
            browser.click("#import-cancel")
            browser.until("return !document.querySelector('#archive-import').open", "staging cleanup")
            browser.click('[href="#ssddr"]')
            switch_frame(browser, "ssddr")
            review.click("#back-workspace")
            browser.click("#download-all")
            archive = wait_for(lambda: next(downloads.glob("*.zip"), None), "manual ZIP")
            with ZipFile(archive) as files:
                name, = files.namelist()
                assert files.read(name) == path.read_bytes()
            archive.unlink()
            review.idle()
        reset()
        choose("#rest-policy", current)
        browser.click("#auto-selected")
        choose("#auto-policy", "none")
        browser.click("#auto-submit")
        browser.until("return document.querySelector('#batch-current').textContent === 'Finished'", "automatic reduction")
        browser.click("#open-archive")
        browser.until("return !document.querySelector('#export-view').hidden", "automatic result")
        path = download_result(browser, downloads).rename(home / ("auto-" + current + ".fits"))
        check_file(path, current)
        print(home.name, current, "manual and automatic", flush=True)
        reset()

    fake = home / "synthetic.tar.bz2"
    outside_range(fake)
    upload([fake], 2)
    choose("#rest-policy", "legacy_bounded")
    browser.click("#reduce-all")
    choose("#auto-policy", "none")
    browser.click("#auto-submit")
    browser.until("return !document.querySelector('#auto-dialog').open", "submission")
    choose("#rest-policy", "native")
    browser.until("return document.querySelector('#batch-current').textContent === 'Finished' && "
                  "document.querySelector('#batch-counts').textContent.startsWith('2 / 2 completed')", "Reduce all")
    assert "outside the correction range" in browser.js("return document.querySelector('#archive-rows').innerText")
    browser.click("#download-all")
    archive = wait_for(lambda: next(downloads.glob("*.zip"), None), "ZIP download")
    with ZipFile(archive) as files:
        assert len(files.namelist()) == 2
        data = [files.read(name) for name in files.namelist()]
        assert (home / "auto-legacy_bounded.fits").read_bytes() in data
        assert all(fits.getheader(BytesIO(raw), 1)["RESTPOL"] == "legacy_bounded" for raw in data)
    archive.unlink()
    print(home.name, "queue snapshot, warning and archive bytes", flush=True)


if __name__ == "__main__":
    main(exercise, launcher_setup=TEST_LAUNCHER)
