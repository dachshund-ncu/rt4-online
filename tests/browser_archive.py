"""Open the local G107 pilot in Firefox and compare its live RT4B data to disk."""

import argparse
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

import numpy as np
from werkzeug.wrappers import Response

from rt4_simple_fits_viewer.datasets import load_dataset
from browser_smoke import Browser, PLOTS_READY, SAMPLES, free_port, process, wait_for
from science_response import decode


def compare_session(browser, url, rows, root):
    cookies = browser.command("WebDriver:GetCookies")
    session = next(item["value"] for item in cookies if item["name"] == "session")

    def get(path):
        with urlopen(Request(url + path, headers={"Cookie": "session=" + session}), timeout=45) as response:
            return Response(response.read(), status=response.status, headers=list(response.headers.items()))

    manifest = get(browser.js("return document.getElementById('viewer').dataset.datasetUrl")).json
    observations = manifest["observations"]
    assert len(observations) == len(rows)
    ids = [row["id"] for row in observations]
    assert len(set(ids)) == len(rows)
    paths = [root / row["path"] for row in rows]
    direct = load_dataset(paths)
    times = [s.mjd for s in direct._spectra]
    assert [r["filename"] for r in observations] == [p.name for p in paths]
    assert [r["mjd"] for r in observations] == times == [r["mjd_utc"] for r in rows]
    assert [r["utc"] for r in observations] == [s.isotime for s in direct._spectra]
    assert len(set(times)) == len(rows) - 1
    for pol, field in (("I", "i_tab"), ("V", "v_tab"), ("LHC", "lhc_tab"), ("RHC", "rhc_tab")):
        data = decode(get(manifest["dynamic_url"] + "?layout=native&pol=" + pol))["data"]
        assert data["observation_ids"] == ids
        np.testing.assert_array_equal(data["mjd"], times)
        offset = 0
        for spectrum, count in zip(direct._spectra, data["channel_counts"], strict=True):
            section = slice(offset, offset + count)
            np.testing.assert_array_equal(data["velocity"][section], spectrum.velocity_table)
            np.testing.assert_array_equal(data["amplitude"][section], getattr(spectrum, field))
            offset += count
        assert offset == len(data["amplitude"]) == len(data["velocity"])
        print(f"{pol}: {offset:,} native velocities and samples agree exactly", flush=True)


def viewport(browser):
    return browser.js("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.frame.range.x")


def choose_archive(browser):
    browser.click("#open-archive")
    assert browser.js("return document.querySelectorAll('#archive-dialog input[type=radio]').length") == 1
    assert browser.js("return document.querySelector('#archive-dialog strong').textContent") == "G107 / 6.7 GHz"
    assert "g107p29 · CH3OH 6668 · 3,339 observations" in browser.js(
        "return document.querySelector('#archive-dialog .muted').textContent")
    browser.click("#archive-dialog input[type=radio]")
    browser.click("#archive-form button[type=submit]")


def failed_replacement(browser):
    browser.until(PLOTS_READY, "Seed dataset did not render")
    browser.choose_observation(2)
    browser.until(f"return document.querySelector('#active-filename-badge').textContent === '{SAMPLES[1].name}'",
                  "Selection did not change")
    browser.click("#dynamic-spectrum-chart [data-plot-action=in]")
    zoomed = viewport(browser)
    current = browser.js("return document.querySelector('#viewer').dataset.datasetUrl")
    choose_archive(browser)
    browser.until("return document.querySelector('#archive-status').textContent.includes('missing')",
                  "Missing archive member was not reported")
    browser.click("#cancel-archive")
    assert browser.js("return document.querySelector('#viewer').dataset.datasetUrl") == current
    assert browser.js("return document.querySelector('#active-filename-badge').textContent") == SAMPLES[1].name
    assert viewport(browser) == zoomed
    print("A missing archive member left the zoom, selection and revision intact.", flush=True)


def archive(browser, url, args):
    entries = json.loads(args.manifest.read_text())["datasets"]
    entry, = [d for d in entries if (d["object"], d["transition"]) == ("g107p29", "CH3OH 6668")]
    rows = entry["observations"]
    assert len(rows) == 3339
    if "flag_file" in entry:
        assert entry["flag_file"]["path"] == "107.29+5.64/m_band/flagged_obs.dat"
        rows = [r for r in rows if Path(r["path"]).name != "g107p29_59967885.fits"]
        assert len(rows) == 3338
    if args.desktop_filenames:
        assert [Path(r["path"]).name for r in rows] == args.desktop_filenames.read_text().splitlines()
    browser.js("""
        const posts = [];
        const original = window.fetch;
        window.fetch = (url, options) => {
            if (options?.method === 'POST') {
                posts.push([new URL(url).pathname, options.body instanceof URLSearchParams,
                            [...options.body.keys()].sort(), options.body.get('dataset_id')]);
                sessionStorage.setItem('archive-posts', JSON.stringify(posts));
            }
            return original(url, options);
        };
        const send = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.send = function(body) {
            sessionStorage.setItem('archive-xhr', 'sent');
            return send.call(this, body);
        };
    """)
    choose_archive(browser)
    wait_for(lambda: browser.js(PLOTS_READY), "G107 did not render", timeout=90)
    assert browser.js("return JSON.parse(sessionStorage.getItem('archive-posts'))") == [
        ["/archive/open", True, ["csrf", "dataset_id", "revision"], entry["dataset_id"]]]
    assert not browser.js("return sessionStorage.getItem('archive-xhr')")
    assert browser.js("return document.querySelector('#observation-options').length") == len(rows)
    print("G107 opened with a single form-encoded POST and no FITS upload.", flush=True)

    initial = viewport(browser)
    browser.click("#dynamic-spectrum-chart [data-plot-action=in]")
    zoomed = viewport(browser)
    assert initial[0] < zoomed[0] < zoomed[1] < initial[1]
    browser.click("#reset-zoom")
    assert viewport(browser) == initial
    for index in (3047, 3048, len(rows) - 1):
        browser.choose_observation(index + 1)
        name = Path(rows[index]["path"]).name
        browser.until(f"return document.querySelector('#active-filename-badge').textContent === {json.dumps(name)}",
                      "Selection did not reach " + name)
    print("Zoom, reset, both equal epochs and the final observation passed.", flush=True)
    compare_session(browser, url, rows, args.root)
    if "flag_file" in entry:
        browser.click("#open-archive-flags")
        browser.until("return document.querySelectorAll('#archive-flags label').length === 3339",
                      "Missing restore options")
        assert "g107p29_59967885.fits" in browser.js(
            "return document.querySelector('#archive-flags input:checked').parentNode.textContent")
        browser.click("#archive-flags input:checked")
        browser.click("#archive-flags button[type=submit]")
        browser.until("return document.querySelector('#observation-options')?.length === 3339",
                      "Unflagging did not restore the observation")
        browser.until(PLOTS_READY, "Restored observations did not render")
        browser.click("#open-archive-flags")
        browser.until("return !!document.querySelector('#archive-flags label')", "Flag list did not reopen")
        browser.click("#archive-flags label input")
        browser.click("#archive-flags button[type=submit]")
        browser.until("return document.querySelector('#observation-options')?.length === 3338",
                      "New exclusion did not take effect")
        browser.until(PLOTS_READY, "Edited observations did not render")
        compare_session(browser, url, entry["observations"][1:], args.root)
        print("Restoring the archived observation and excluding the first observation passed.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--approvals", type=Path, required=True)
    parser.add_argument("--desktop-filenames", type=Path, help="Ordered Desktop survivors, one basename per line")
    parser.add_argument("--firefox", default="firefox")
    parser.add_argument("--launcher", type=Path, default=Path(sys.executable).with_name("rt4fv"))
    args = parser.parse_args()
    browser_port = free_port()
    with TemporaryDirectory() as work:
        directory = Path(work)
        profile = directory / "profile"
        profile.mkdir()
        (profile / "user.js").write_text(f"""
user_pref("marionette.port", {browser_port});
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

        with process([args.firefox, "--headless", "--no-remote", "--profile", str(profile),
                      "--marionette", "about:blank"], directory / "firefox.log", directory):
            with wait_for(connect, "Firefox did not start") as channel:
                channel.settimeout(45)
                browser = Browser(channel)
                browser.command("WebDriver:SetWindowRect", width=1440, height=920)
                missing = directory / "empty-root"
                missing.mkdir()
                pilot = ["--archive-manifest", str(args.manifest.absolute()),
                         "--archive-approvals", str(args.approvals.absolute())]
                pattern = str(SAMPLES[0].parent / "*.fits")
                for mode, flags in (
                    ("archive", ["--archive-root", str(args.root.absolute()), *pilot]),
                    ("failure", ["--archive-root", str(missing), *pilot, pattern]),
                    ("upload", []), ("glob", [pattern]),
                ):
                    port = free_port()
                    url = f"http://127.0.0.1:{port}"

                    def ready():
                        try:
                            with urlopen(url, timeout=5):
                                return True
                        except OSError:
                            return False

                    browser.command("WebDriver:DeleteAllCookies")
                    with process([str(args.launcher.absolute()), "--no-browser", "--port", str(port), *flags],
                                 directory / "viewer.log", directory):
                        wait_for(ready, "rt4fv did not start")
                        browser.command("WebDriver:Navigate", url=url)
                        if mode == "archive":
                            archive(browser, url, args)
                        elif mode == "failure":
                            failed_replacement(browser)
                        else:
                            assert not browser.js("return !!document.querySelector('#open-archive')")
                            if mode == "upload":
                                browser.files(*SAMPLES)
                                browser.click("#submit-files")
                            browser.until(PLOTS_READY, "Standalone viewer did not render")
                            assert browser.js("return document.querySelector('#observation-options').length") == len(SAMPLES)
                            print(f"Standalone {mode} passed.", flush=True)
                browser.command("WebDriver:DeleteSession")


if __name__ == "__main__":
    main()
