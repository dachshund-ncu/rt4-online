"""Firefox regression with an active viewer and an in-progress SSDDR stack."""

import argparse
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from browser_archive import reduce_pair, switch_frame
from browser_smoke import Browser, PLOTS_READY, free_port, process, wait_for
from rt4_online.archive_live import refresh
from test_archive_collections import variant

SERVER = """
from rt4_online import create_app
from pathlib import Path
import sys
from waitress import serve
app = create_app(config=dict(INTEGRATED=True, ARCHIVE_ROOT=Path.cwd()/"input",
    ARCHIVE_INDEX=Path.cwd()/"index.zip", ARCHIVE_ENABLE_ALL=True,
    SSDDR_CALIBRATION_REFRESH=False, SSDDR_CALIBRATION_CACHE_DIR=Path.cwd()/"tables",
    SSDDR_WORKSPACE_DIR=Path.cwd()/"workspaces"))
serve(app, host="127.0.0.1", port=int(sys.argv[1]))
"""


def exercise(browser, url, downloads, paths, raw):
    browser.command("WebDriver:Navigate", url=url)
    browser.click("#archive-form button")
    browser.until("return location.hash === '#viewer'", "Open failed")
    switch_frame(browser, "viewer")
    browser.until(PLOTS_READY, "Viewer not ready")
    dataset = "return document.querySelector('#viewer').dataset.datasetUrl"
    original = browser.js(dataset)
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    reduce_pair(browser, raw)
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#archive"]')
    browser.until("return !document.querySelector('#archive').inert", "Archive not ready")
    browser.click("#download-fits")
    dialog = "#fits-chooser "
    browser.until("return document.querySelectorAll('#fits-chooser tbody input').length === 3", "Missing rows")

    def download(extension):
        before = set(downloads.iterdir())
        browser.click(dialog + "[data-save]")

        def finished():
            if not list(downloads.glob("*.part")):
                return next((p for p in downloads.glob("*." + extension) if p not in before and p.stat().st_size), None)

        return wait_for(finished, "Download failed")

    with ZipFile(download("zip")) as z:
        prefix = "109.871+2.114/m_band/"
        assert z.namelist() == [prefix + n for n in ("a.fits", "b.fits", "b__2.fits", "flagged_obs.dat")]
        assert z.read(prefix + "flagged_obs.dat") == b"a.fits\n"
        assert [z.read(n) for n in z.namelist()[:-1]] == [p.read_bytes() for p in paths]
    browser.click(dialog + "[data-clear]")
    assert browser.js("return document.querySelector('#fits-chooser [data-save]').disabled")
    browser.click(dialog + "tbody input")
    assert download("fits").read_bytes() == paths[0].read_bytes()
    browser.js("""
        const last = document.querySelector('#fits-chooser tbody tr:last-child label');
        const date = last.textContent.split(' · ')[1].slice(0, 10);
        for (const input of document.querySelectorAll('#fits-chooser input[type=date]')) input.value = date;
    """)
    browser.click(dialog + "[data-range]")
    with ZipFile(download("zip")) as z:
        assert [z.read(n) for n in z.namelist()] == [p.read_bytes() for p in paths[1:]]
    browser.click(dialog + "[data-all]")
    # Withdraw one file from the disposable fixture after listing.
    held = paths[0].rename(paths[0].with_suffix(".held"))
    browser.click(dialog + "[data-save]")
    browser.until("return !document.querySelector('#fits-chooser [data-reload]').hidden", "Missing stale error")
    held.rename(paths[0])
    browser.click(dialog + "[data-reload]")
    browser.until("return !document.querySelector('#fits-chooser [data-save]').disabled", "Refresh failed")
    browser.click(dialog + "[data-close]")
    browser.click("#object-filter summary")
    browser.click("#alias-clear")
    assert browser.js("return document.querySelector('#download-fits').disabled")
    browser.click("#archive-aliases input")
    browser.click("#download-fits")
    browser.until("return !document.querySelector('#fits-chooser [data-save]').disabled", "Alias missing")
    assert browser.js("return document.querySelectorAll('#fits-chooser tbody input').length") < 3
    browser.click(dialog + "[data-close]")
    browser.click('[href="#viewer"]')
    switch_frame(browser, "viewer")
    assert browser.js(dataset) == original
    browser.command("WebDriver:SwitchToParentFrame")
    browser.click('[href="#ssddr"]')
    switch_frame(browser, "ssddr")
    assert browser.js("return document.querySelector('#stack-order').textContent") == "1"
    print("Firefox passed archive downloads, aliases, range, viewer and active reduction")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--firefox", default="firefox")
    args = parser.parse_args()
    port = free_port()
    browser_port = free_port()
    with TemporaryDirectory() as work:
        directory = Path(work)
        band = directory / "input/109.871+2.114/m_band"
        paths = [variant(band / "a.fits", "cepa"), variant(band / "b.fits", "cepa", 1),
                 variant(band / "run/b.fits", "CepA", 1, short=True)]
        (band / "flagged_obs.dat").write_text("a.fits\nabsent.fits\n")
        refresh(directory / "input", directory / "index.zip")
        downloads = directory / "downloads"
        downloads.mkdir()
        profile = directory / "profile"
        profile.mkdir()
        (profile / "user.js").write_text(f"""
user_pref("marionette.port", {browser_port});
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", {json.dumps(str(downloads))});
user_pref("browser.download.useDownloadDir", true);
user_pref("browser.helperApps.neverAsk.saveToDisk", "application/fits,application/zip");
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
                return socket.create_connection(("127.0.0.1", browser_port), timeout=0.5)
            except OSError:
                return None

        with process([sys.executable, "-c", SERVER, str(port)], directory / "server.log", directory), \
                process([args.firefox, "--headless", "--no-remote", "--profile", str(profile),
                      "--marionette", "about:blank"], directory / "firefox.log", directory):
            with wait_for(connect, "Firefox did not start") as channel:
                channel.settimeout(45)
                browser = Browser(channel)
                exercise(browser, f"http://127.0.0.1:{port}/", downloads, paths, args.raw)
                browser.command("WebDriver:DeleteSession")


if __name__ == "__main__":
    main()
