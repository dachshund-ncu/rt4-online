"""Verify native axes and downloads in Firefox against the normal rt4fv launcher."""

import argparse
from csv import DictReader
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from astropy.io import fits
from ncu_salsa_rt4 import FitsSpectrum
from ncu_salsa_rt4.noise import POOLED_NOISE
import numpy as np

from browser_analysis import verify as compatible_analysis
from browser_smoke import Browser, PLOTS_READY, SAMPLES, download, free_port, process, wait_for


def fixtures(directory):
    paths = []
    with fits.open(SAMPLES[0]) as source:
        table = source[1]
        for name, days, count, shift, bandwidth in (
            ("a-reference", 0, 801, 0, 1),
            ("b-duplicate", 0, 875, 5, 0.9),
            ("c-uncovered", 29, 765, 100, 0.75),
            ("d-return", 59, 701, -7, 0.8),
            ("e-late", 90, 821, 1, 1.15),
        ):
            header = table.header.copy()
            header["DATE-OBS"] = (datetime(2020, 1, 1) + timedelta(days=days)).isoformat()
            header["DOPP_VTO"] += shift
            header["FRQ_RANG"] *= bandwidth
            path = directory / f"{name}.fits"
            reduced = fits.BinTableHDU(data=table.data[:count].copy(), header=header)
            reduced.header["TUNIT1"] = "Jy"
            reduced.header["TUNIT2"] = "Jy"
            fits.HDUList([source[0], reduced]).writeto(path)
            paths.append(path)
    return paths


def hashes(paths):
    return {path: sha256(path.read_bytes()).hexdigest() for path in paths}


def upload(browser, paths):
    browser.files(*paths)
    browser.click("#submit-files")
    browser.until(PLOTS_READY, "The three scientific plots did not render")


def read_csv(path):
    with path.open(newline="") as stream:
        return list(DictReader(stream))


def verify_native(browser, downloads, paths):
    upload(browser, paths)
    spectra = [FitsSpectrum(str(path), noise_estimator=POOLED_NOISE) for path in paths]
    timing = browser.js("""
        const p = document.getElementById('dynamic-spectrum-chart').scientificPlot;
        const {x, y} = p.frame;
        const point = (t, v) => ({x: x.toPixel(t), y: y.toPixel(v)});
        const time = p.time;
        const epoch = [...time.centers];
        const positions = epoch.slice(0, -1).map((t, i) => (t + epoch[i + 1]) / 2);
        const velocities = [p.rows[2].centers[100], p.rows[3].centers[100], p.rows[3].centers[100]];
        const gap = point(positions[2], velocities[2]);
        const pixel = p.bitmap.getImageData(Math.floor(gap.x * p.frame.scaleX), Math.floor(gap.y * p.frame.scaleY), 1, 1);
        return {
            axis: p.frame.labels.x.title, mjd: [...p.x], representatives: time.representatives,
            ids: p.data.observation_ids, counts: p.rows.map(row => row.centers.length),
            samples: p.data.amplitude.length, mask: document.getElementById('mask-gaps').checked,
            columns: positions.map((t, i) => p.hit(point(t, velocities[i]))?.column ?? null),
            cutoffs: [time.upper[2], time.lower[3]], gapAlpha: pixel.data[3],
            covered: [time.at(time.upper[2]), time.at(time.lower[3])],
        };
    """)
    mjd = [float(s.mjd) for s in spectra]
    assert timing["axis"] == "Time (MJD UTC)" and timing["mjd"] == mjd, timing
    assert np.diff(mjd).tolist() == [0, 29, 30, 31]
    assert len(set(timing["ids"])) == 5 and timing["representatives"] == [0, 2, 3, 4], timing
    assert timing["counts"] == [len(s.velocity_table) for s in spectra]
    assert timing["samples"] == sum(timing["counts"])
    assert timing["mask"] and timing["columns"] == [2, 3, None] and timing["gapAlpha"] == 0, timing
    assert timing["cutoffs"] == [mjd[3] + 15, mjd[4] - 15] and timing["covered"] == [3, 4], timing
    browser.click("#mask-gaps")
    browser.until("""
        const p = document.getElementById('dynamic-spectrum-chart').scientificPlot;
        return p.time.at((p.x[3] + p.x[4]) / 2) === 4;
    """, "Disabling the mask did not restore the time cell")
    browser.click("#mask-gaps")

    channel = 400
    requested = float(spectra[0].velocity_table[channel])
    browser.zoom_channel(channel, half_width=16)
    browser.heatmap_click(0, channel, exact=True)
    plotted = browser.until("""
        const chart = id => document.getElementById(id).scientificPlot;
        const m = chart('dynamic-spectrum-chart'), s = chart('spectrum-chart'), l = chart('light-curve-chart');
        const {column, channel} = m.selection;
        if (column !== 0 || channel !== 400 || l.marker?.x !== m.x[0] || s.marker?.x !== arguments[0]) return false;
        const sample = m.sample(m.selection);
        if (s.marker.y !== sample || l.marker.y !== sample || l.traces[0].y[0] !== sample) return false;
        return {
            x: [...l.traces[0].x], y: [...l.traces[0].y], rms: [...l.traces[0].error],
            unit: l.frame.labels.y.title, sample, v: s.marker.x,
        };
    """.replace("arguments[0]", repr(requested)), "Map hit, linked spectrum and curve did not agree")
    assert plotted["x"] == mjd and plotted["unit"] == "Amplitude (Jy)", plotted
    assert plotted["sample"] == spectra[0].i_tab[channel] and plotted["v"] == requested
    assert plotted["y"][2] is None and plotted["rms"][2] is None

    # Click inside the 31-day band's actual rendered coordinates. The selection must stay put.
    gap_x, gap_y = browser.js("""
        const node = document.getElementById('dynamic-spectrum-chart');
        node.scrollIntoView({block:'center'});
        const p = node.scientificPlot;
        const r = node.getBoundingClientRect();
        return [Math.round(r.left + p.frame.x.toPixel((p.x[3] + p.x[4]) / 2)),
                Math.round(r.top + p.frame.y.toPixel(p.y[400]))];
    """)
    browser.pointer([{"type": "pointerMove", "x": gap_x, "y": gap_y},
                     {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}])
    assert browser.js("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.selection.column") == 0

    browser.click("#file-selector-list button:nth-child(2)")
    browser.until("""
        const chart = id => document.getElementById(id).scientificPlot;
        const map = chart('dynamic-spectrum-chart'), spectrum = chart('spectrum-chart'), light = chart('light-curve-chart');
        return !map.selectionGeometry().representative &&
            spectrum.marker?.x === map.rows[1].centers[map.selection.channel] &&
            spectrum.marker?.y === light.traces[0].y[1] && light.marker?.x === map.x[0] &&
            document.querySelector('#active-filename-badge').textContent === 'b-duplicate.fits';
    """, "Explicit duplicate selection did not load its native spectrum")
    browser.click("#file-selector-list button:nth-child(3)")
    browser.until("""
        const chart = id => document.getElementById(id).scientificPlot;
        return chart('dynamic-spectrum-chart').selection.channel === null &&
            chart('light-curve-chart').marker === null && chart('spectrum-chart').marker === null &&
            document.querySelector('#channel-readout').textContent.includes('No coverage') &&
            document.querySelector('#active-filename-badge').textContent === 'c-uncovered.fits';
    """, "Uncovered velocity was clamped or the observation could not be selected")

    browser.click("#connect-preview")
    segments = browser.js("""
        const plot = document.querySelector('#light-curve-chart').scientificPlot;
        const {frame:f, traces:[trace]} = plot;
        const ctx = f.ink, move = ctx.moveTo, line = ctx.lineTo, strokes = [];
        const path = [];
        ctx.moveTo = (x,y) => { path.push(['M',x,y]); move.call(ctx,x,y); };
        ctx.lineTo = (x,y) => { path.push(['L',x,y]); line.call(ctx,x,y); };
        ctx.stroke = () => strokes.push(path.splice(0));
        try { plot.drawTrace(f,trace); }
        finally { delete ctx.moveTo; delete ctx.lineTo; delete ctx.stroke; }
        return strokes[0].map(point => [point[0], f.x.fromPixel(point[1])]);
    """)
    # Real rendering starts a new path after the uncovered sample at day 29.
    # The covered endpoints 31 days apart still connect in the light curve.
    assert [op for op, _ in segments] == ["M", "L", "M", "L"], segments
    np.testing.assert_allclose([time for _, time in segments], [mjd[i] for i in [0, 1, 3, 4]], rtol=0, atol=1e-10)

    rows = read_csv(download(browser, downloads, "light-preview", "csv", include_iso=True))
    assert [row["observation_id"] for row in rows] == timing["ids"]
    assert [float(row["MJD_UTC"]) for row in rows] == mjd
    assert rows[0]["native_channel"] != rows[1]["native_channel"]
    for index, (row, spectrum) in enumerate(zip(rows, spectra, strict=True)):
        assert row["value_unit"] == "Jy" and row["time_in_isoformat"] == spectrum.isotime
        assert float(row["requested_velocity_km_s"]) == requested
        if index == 2:
            for field in ("native_channel", "native_velocity_km_s", "I", "I_error", "V", "V_error",
                          "LHC", "LHC_error", "RHC", "RHC_error"):
                assert row[field] == "nan", row
            continue
        axis = spectrum.velocity_table
        expected_bin = int(np.argmin(abs(axis - requested)))
        assert int(row["native_channel"]) == expected_bin + 1
        assert float(row["native_velocity_km_s"]) == axis[expected_bin]
        assert float(row["I"]) == plotted["y"][index] == spectrum.i_tab[expected_bin]
        assert float(row["I_error"]) == plotted["rms"][index] == spectrum.rmsIhc
        for pol, field, noise in (("V", "v_tab", "rmsVhc"), ("LHC", "lhc_tab", "rmsLhc"), ("RHC", "rhc_tab", "rmsRhc")):
            assert float(row[pol]) == getattr(spectrum, field)[expected_bin]
            assert float(row[f"{pol}_error"]) == getattr(spectrum, noise)
    print("Native map and light curve passed. Local channels:", [row["native_channel"] for row in rows])

    browser.zoom_channel(350, half_width=16)
    browser.heatmap_click(0, 350, exact=True)
    browser.key("d")
    browser.zoom_channel(455, half_width=16)
    browser.pointer([{"type": "pointerMove", "x": 10, "y": 10}])
    browser.heatmap_click(0, 455, exact=True)
    browser.key("g")
    browser.click("#integrate-velocity")
    browser.until("""
        const p = document.querySelector('#diagnostic-integrated-chart').scientificPlot;
        return document.querySelector('#integration-range').textContent.includes('4/5 integrals available') &&
            p?.frame.rect && p.traces[0].y.length === 5;
    """, "Physical integration did not render")
    integrated = browser.js("""
        const {traces:[trace]} = document.querySelector('#diagnostic-integrated-chart').scientificPlot;
        return {x:[...trace.x], y:[...trace.y], rms:[...trace.error]};
    """)
    assert integrated["x"] == mjd
    lower, upper = spectra[0].velocity_table[[350, 455]]
    rows = read_csv(download(browser, downloads, "integrated", "csv"))
    assert [row["observation_id"] for row in rows] == timing["ids"]
    maximum_delta = 0.0
    for index, (row, spectrum) in enumerate(zip(rows, spectra, strict=True)):
        axis = spectrum.velocity_table
        mask = (axis >= lower) & (axis <= upper)
        native = axis[mask]
        assert float(row["velocity_min_km_s"]) == lower and float(row["velocity_max_km_s"]) == upper
        assert int(row["native_channel_count"]) == len(native)
        assert row["value_unit"] == "Jy km/s"
        if len(native) < 2:
            assert all(row[field] == "nan" for field in ("I", "I_error", "sampled_min_km_s", "sampled_max_km_s"))
            assert integrated["y"][index] is None
            continue
        assert float(row["sampled_min_km_s"]) == native[0] and float(row["sampled_max_km_s"]) == native[-1]
        for pol, field in (("I", "i_tab"), ("V", "v_tab"), ("LHC", "lhc_tab"), ("RHC", "rhc_tab")):
            samples = getattr(spectrum, field)[mask]
            values = samples.astype(np.float64)
            weights = np.diff(native) / 2
            reference = sum((values[:-1] + values[1:]) * weights)
            # SALSA adds each pair in the native sample dtype before multiplying by double velocities.
            rounding = np.finfo(samples.dtype).eps / 2 * sum((abs(values[:-1]) + abs(values[1:])) * weights)
            delta = abs(float(row[pol]) - reference)
            assert delta <= rounding + 2e-14, (row, pol, delta, rounding)
            maximum_delta = max(maximum_delta, delta)
        assert float(row["I"]) == integrated["y"][index]
        assert float(row["I_error"]) == integrated["rms"][index] > 0
    print("Physical integration passed. Native sample counts:", [row["native_channel_count"] for row in rows],
          "Stokes I:", [row["I"] for row in rows], "max delta from Float64 reference:", maximum_delta)

    browser.click("#tab-dynamic")
    browser.click("#average-epochs")
    browser.until("return document.querySelector('#workspace-action').textContent.includes('Averaging requires compatible')",
                  "AOT did not reject mixed grids")
    browser.click("#integrate-interval")
    browser.until("return document.querySelector('#workspace-action').textContent.includes('Integration requires compatible')",
                  "Reference-channel integration did not reject mixed grids")
    browser.click("form[action$='/close_dataset'] button")
    print("Shared-channel guards passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, default=Path(sys.executable).with_name("rt4fv"))
    parser.add_argument("--firefox", default="firefox")
    args = parser.parse_args()
    launcher = args.launcher.absolute()
    http_port, browser_port = free_port(), free_port()
    url = f"http://127.0.0.1:{http_port}/"
    with TemporaryDirectory() as work:
        root = Path(work)
        profile = root / "profile"
        downloads = root / "downloads"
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
user_pref("browser.helperApps.neverAsk.saveToDisk", "text/plain,text/csv,application/zip");
""")
        paths = fixtures(root)
        before = hashes([*SAMPLES, *paths])
        for seed in ([], SAMPLES):
            args_server = [str(launcher), "--no-browser", "--port", str(http_port), *map(str, seed)]
            with process(args_server, root / "server.log", root):
                with process([args.firefox, "--headless", "--no-remote", "--profile", str(profile),
                              "--marionette", "about:blank"], root / "firefox.log", root):
                    def connect():
                        try:
                            with urlopen(url, timeout=0.5):
                                return socket.create_connection(("127.0.0.1", browser_port), timeout=0.5)
                        except OSError:
                            return None

                    with wait_for(connect, "Firefox or rt4fv did not start") as channel:
                        channel.settimeout(30)
                        browser = Browser(channel)
                        if seed:
                            compatible_analysis(browser, url, None, downloads)
                        else:
                            browser.command("WebDriver:SetWindowRect", width=1440, height=920)
                            browser.command("WebDriver:Navigate", url=url)
                            verify_native(browser, downloads, paths)
                        browser.command("WebDriver:DeleteSession")
        assert hashes(before) == before
        print("PASS. Mixed-grid upload and compatible-grid analysis in Firefox. All FITS checksums unchanged.")


if __name__ == "__main__":
    main()
