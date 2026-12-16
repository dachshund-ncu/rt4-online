"""Exercise both collected trace types and all periodicity downloads in Firefox."""

import argparse
from csv import DictReader
from datetime import datetime, timedelta
from io import StringIO
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from astropy.io import fits
import numpy as np

from browser_native_grids import hashes, upload, workspace_state
from browser_smoke import Browser, SAMPLES, free_port, process, wait_for


def fixtures(directory):
    paths = []
    with fits.open(SAMPLES[0]) as source:
        for i, day in enumerate([0, 2, 5, 5, 7, 12, 17, 26, 34, 73, 78, 89]):
            header = source[1].header.copy()
            header["DATE-OBS"] = (datetime(2020, 1, 1) + timedelta(days=day)).isoformat()
            header["DOPP_VTO"] += 100 if i == 5 else .02 * (i % 3)
            table = fits.BinTableHDU(data=source[1].data.copy(), header=header)
            for column in table.columns.names:
                table.data[column] *= 1 + .2 * np.sin(2 * np.pi * day / 19)
            table.header["TUNIT1"] = "Jy"
            table.header["TUNIT2"] = "Jy"
            path = directory / f"epoch-{i:02}.fits"
            fits.HDUList([source[0], table]).writeto(path)
            paths.append(path)
    return paths


def download(browser, folder, kind):
    before = set(folder.iterdir())
    browser.click(f'[data-periodicity-download="{kind}"]')
    path = wait_for(lambda: next((path for path in set(folder.iterdir()) - before
                                  if path.suffix == ".csv" and path.stat().st_size), None),
                    f"{kind} CSV did not download")
    text = path.read_text().splitlines()
    metadata = {}
    for line in text:
        if not line.startswith("# "):
            break
        key, value = line[2:].split(": ", 1)
        metadata[key] = json.loads(value)
    return metadata, list(DictReader(StringIO("\n".join(text[len(metadata):]))))


def enter_number(browser, selector, value):
    browser.click(selector)
    browser.key("a", modifiers=["Control"])
    browser.command("WebDriver:ElementSendKeys", id=browser.element(selector), text=str(value))
    browser.key("\ue004")  # WebDriver Tab


def select_trace(browser, row):
    browser.click("#light-workspace-tools [popovertarget=trace-manager]")
    browser.click(f"#trace-manager-list li:nth-child({row}) input[type=radio]")
    browser.click("#trace-manager [popovertargetaction=hide]")


def verify(browser, downloads, paths):
    upload(browser, paths)
    assert browser.js("return document.getElementById('mask-gaps').checked")
    browser.zoom_channel(1245)
    browser.heatmap_click(0, 1245, exact=True)
    browser.heatmap_click(0, 1245, button=2)
    browser.click("#dynamic-menu [data-add=light]")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '1 curve'",
                  "The single-channel trace never arrived")
    browser.click("#open-velocity-average")
    browser.click("#velocity-average-form [type=submit]")
    browser.until("return document.querySelector('#light-workspace-tools [data-count]').textContent === '2 curves'",
                  "The AOV trace never arrived")
    browser.click("#tab-light")
    browser.click("#light-workspace-chart [data-plot-action=in]")
    assert browser.js("return document.getElementById('analyze-periodicity').disabled")
    browser.js("""
        const original = window.fetch;
        window.scienceCalls = [];
        window.fetch = (...args) => { scienceCalls.push(String(args[0])); return original(...args); };
    """)

    for index, trace_type in enumerate(["single_velocity", "velocity_average"]):
        select_trace(browser, index + 1)
        before = workspace_state(browser, "light")
        stored = browser.js("""
            const t = document.querySelector('#light-workspace-chart').scientificPlot.traces[arguments[0]];
            return {y: [...t.y], rms: [...t.error], times: [...t.mjd]};
        """, index)
        browser.click("#analyze-periodicity")
        browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled",
                      "The collected trace snapshot was not admitted")
        default_bounds = browser.js("""
            const f = document.getElementById('periodicity-search').elements;
            return [f.minimum_period_days.valueAsNumber, f.maximum_period_days.valueAsNumber,
                    f.samples_per_peak.valueAsNumber, f.weighted.checked];
        """)
        assert default_bounds == [16, 89, 5, True]
        enter_number(browser, "#periodicity-search [name=minimum_period_days]", 4)
        enter_number(browser, "#periodicity-search [name=maximum_period_days]", 60)
        if index:
            browser.click("#periodicity-search [name=calibration]")
            enter_number(browser, "#periodicity-search [name=calibration_percent]", 12)
        browser.click("#periodicity-search [type=submit]")
        browser.until("""
            return !document.querySelector('[data-periodicity-download="folded-curve"]').disabled &&
                document.querySelector('#periodicity-fold-status').textContent.includes('Phase zero');
        """, "An initial period search and fold did not render")
        assert browser.js("return document.querySelector('#periodicity-row-summary').textContent") == "10 of 12 rows used"
        browser.click("#periodicity-row-summary")
        browser.until("""
            const text = document.getElementById('periodicity-exclusions').textContent;
            return text.includes('Duplicate MJD') && text.includes('Amplitude unavailable');
        """, "The row audit omitted duplicate or uncovered rows")
        browser.click("#periodicity-row-summary")
        browser.click("#periodicity-gls [data-plot-action=in]")
        assert browser.js("""
            const a = document.querySelector('#periodicity-gls').scientificPlot.frame;
            const b = document.querySelector('#periodicity-window').scientificPlot.frame;
            return a.range.x.join() === b.range.x.join() && a.range.x[0] > a.defaults.x[0];
        """)
        browser.click("#periodicity-window [data-plot-action=reset]")
        assert browser.js("""
            const a = document.querySelector('#periodicity-gls').scientificPlot.frame;
            return a.range.x.join() === a.defaults.x.join();
        """)
        browser.click('#periodicity-peak option[value="1"]')
        peak_period = browser.js("return document.querySelector('#periodicity-fold-controls [name=period_days]').valueAsNumber")
        browser.until("return !document.querySelector('[data-periodicity-download=folded-curve]').disabled",
                      "The selected peak did not refold the trace")
        peak_meta, _ = download(browser, downloads, "folded-curve")
        assert peak_meta["period_days"] == peak_period

        enter_number(browser, "#periodicity-fold-controls [name=period_days]", 19.25)
        browser.until("return document.getElementById('periodicity-fold-status').textContent.startsWith('19.25 days')",
                      "Manual period was not applied")
        phase_before = browser.js("return document.querySelector('#periodicity-fold').scientificPlot.traces[0].x")
        enter_number(browser, "#periodicity-fold-controls [name=phase_offset]", .25)
        ref_mjd = stored["times"][0] + .25 * 19.25
        browser.until(f"return document.getElementById('periodicity-fold-status').textContent.endsWith('{ref_mjd}')",
                      "Phase offset did not move the reference")
        assert browser.js("return document.querySelector('#periodicity-fold').scientificPlot.traces[0].x") != phase_before
        assert browser.js("return scienceCalls.filter(call => call.endsWith('/search')).length") == index + 1
        assert browser.js("return !scienceCalls.some(call => call.includes('/averaged-light-curve') || call.includes('/light-curve?'))")

        gls_metadata, trials = download(browser, downloads, "periodogram")
        if index:
            browser.click("#periodicity-weighted-window")
        window_metadata, window = download(browser, downloads, "spectral-window")
        fold_metadata, folded = download(browser, downloads, "folded-curve")
        for metadata in [gls_metadata, window_metadata, fold_metadata]:
            assert metadata["source_type"] == trace_type and metadata["amplitude_unit"] == "Jy"
            assert metadata["weighted"] and metadata["calibration"] == bool(index)
            assert metadata["calibration_fraction"] == (.12 if index else .10)
            assert metadata["default_phase_anchor_mjd"] == stored["times"][0]
            assert metadata["minimum_period_days"] == 4 and metadata["maximum_period_days"] == 60
        assert window_metadata["window_weighting"] == ("normalized_GLS_weights" if index else "equal")
        assert len(trials) == len(window) == gls_metadata["frequency_count"]
        assert {k for k in trials[0]} >= {"period_days", "frequency_day^-1", "Baluev_FAP"}
        canvas = browser.js("""
            const getTrace = id => document.getElementById(id).scientificPlot.traces[0];
            const gls = getTrace('periodicity-gls'), window = getTrace('periodicity-window'), fold = getTrace('periodicity-fold');
            return {period: [...gls.x], power: [...gls.y], window: [...window.y], phase: fold.x,
                folded: fold.y, uncertainty: fold.error, pixels: document.querySelector('#periodicity-gls canvas').height};
        """)
        assert canvas["pixels"] > 150
        for row, wrow, period, power, wp in zip(reversed(trials), reversed(window), canvas["period"],
                                                 canvas["power"], canvas["window"], strict=True):
            assert float(row["period_days"]) == float(wrow["period_days"]) == period
            np.testing.assert_allclose(float(row["period_days"]) * float(row["frequency_day^-1"]), 1., atol=2e-16)
            assert float(row["GLS_standard_power"]) == power and float(wrow["window_power"]) == wp

        assert fold_metadata["phase_reference_mjd"] == ref_mjd and fold_metadata["period_days"] == 19.25
        assert fold_metadata["phase_offset"] == .25
        assert len({row["observation_id"] for row in folded}) == len(folded) == len(paths)
        assert [row["exclusion_reason"] for row in folded if row["status"] == "excluded"] == [
            "duplicate_mjd", "invalid_amplitude",
        ]
        for row, mjd, sample, rms in zip(folded, stored["times"], stored["y"], stored["rms"], strict=True):
            assert float(row["mjd_utc"]) == mjd
            assert float(row["amplitude"]) == sample if sample is not None else row["amplitude"] == "nan"
            assert float(row["stored_rms"]) == rms if rms is not None else row["stored_rms"] == "nan"
            if row["status"] == "used":
                np.testing.assert_allclose(float(row["phase"]), ((mjd - ref_mjd) / 19.25) % 1, atol=1e-14)
        used = sorted((float(row["phase"]), float(row["amplitude"]), float(row["effective_uncertainty"]))
                      for row in folded if row["status"] == "used")
        assert used == list(zip(canvas["phase"], canvas["folded"], canvas["uncertainty"], strict=True))
        assert folded[3]["retained_observation_id"] == folded[2]["observation_id"]
        assert folded[5]["channel_count"] == "0"
        browser.click("#close-periodicity")
        assert workspace_state(browser, "light") == before
        print(f"{trace_type}: {len(trials)} trials, 10/12 used rows, linked axes and all three datasets exported.")

    assert browser.js("return scienceCalls.filter(call => call.endsWith('/search')).length") == 2
    print("Phase offsets, peak selection, manual period and downloads did not rerun GLS or regenerate either trace.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, default=Path(sys.executable).with_name("rt4fv"))
    parser.add_argument("--firefox", default="firefox")
    args = parser.parse_args()
    http_port, browser_port = free_port(), free_port()
    url = f"http://127.0.0.1:{http_port}/"
    with TemporaryDirectory() as work:
        root = Path(work)
        profile, downloads = root / "profile", root / "downloads"
        profile.mkdir()
        downloads.mkdir()
        (profile / "user.js").write_text(f"""
user_pref("marionette.port", {browser_port});
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 1);
user_pref("network.proxy.no_proxies_on", "localhost, 127.0.0.1");
user_pref("network.trr.mode", 5);
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", {json.dumps(str(downloads))});
user_pref("browser.download.useDownloadDir", true);
user_pref("browser.helperApps.neverAsk.saveToDisk", "text/csv");
""")
        paths = fixtures(root)
        before = hashes([*SAMPLES, *paths])
        with process([str(args.launcher.absolute()), "--no-browser", "--port", str(http_port)], root / "server.log", root):
            with process([args.firefox, "--headless", "--no-remote", "--profile", str(profile),
                          "--marionette", "about:blank"], root / "firefox.log", root):
                def connect():
                    try:
                        with urlopen(url, timeout=.5):
                            return socket.create_connection(("127.0.0.1", browser_port), timeout=.5)
                    except OSError:
                        return None

                with wait_for(connect, "Firefox or rt4fv did not start") as channel:
                    channel.settimeout(45)
                    browser = Browser(channel)
                    browser.command("WebDriver:SetWindowRect", width=1366, height=820)
                    chrome = browser.js("return [outerWidth - innerWidth, outerHeight - innerHeight]")
                    browser.command("WebDriver:SetWindowRect", width=1366 + chrome[0], height=820 + chrome[1])
                    browser.command("WebDriver:Navigate", url=url)
                    verify(browser, downloads, paths)
                    browser.command("WebDriver:DeleteSession")
        assert hashes(before) == before


if __name__ == "__main__":
    main()
