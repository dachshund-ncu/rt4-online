"""Offline standalone verification with original water spectra and disposable variants."""

import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from astropy.io import fits
from ncu_salsa_rt4 import FitsSpectrum
from ncu_salsa_rt4.noise import POOLED_NOISE
import numpy as np
from waitress import create_server

from browser_refresh import browser_session
from browser_smoke import PLOTS_READY
from rt4_online import create_app
from rt4_online.api.services import SAMPLE_ARRAYS
from science_response import decode
from test_analysis import manifest


def compare(paths):
    client = create_app(paths, {"TESTING": True}).test_client()
    data = manifest(client)
    direct = sorted((FitsSpectrum(str(p), noise_estimator=POOLED_NOISE) for p in paths), key=lambda s: s.mjd)
    for row, spectrum in zip(data["observations"], direct, strict=True):
        assert (row["filename"], row["mjd"], row["source"]) == (
            spectrum.fits_original_fname, spectrum.mjd, spectrum.sourcename)
        with client.get(row["spectrum_url"]) as response:
            result = decode(response)["data"]
        fields = result["metadata"]
        for key, value in spectrum.get_header_data().items():
            assert fields[key] == value, key
        for pol, item in zip(("LHC", "RHC"), spectrum._unit_declarations):
            assert fields["HDU 1 " + item.column_card] == (item.column_value if item.column_present else "missing")
            assert fields["HDU 1 BUNIT"] == (item.bunit_value if item.bunit_present else "missing")
            assert fields[pol + " amplitude unit"] == (
                f"{item.effective} from {item.source_card}" if item.effective else "undeclared")
    for pol, field in SAMPLE_ARRAYS.items():
        with client.get(data["dynamic_url"], query_string=dict(layout="native", pol=pol)) as response:
            packet = decode(response)["data"]
        assert packet["observation_ids"] == [r["id"] for r in data["observations"]]
        expected = np.concatenate([getattr(s, field) for s in direct])
        np.testing.assert_array_equal(packet["velocity"], np.concatenate([s.velocity_table for s in direct]))
        np.testing.assert_array_equal(packet["mjd"], [s.mjd for s in direct])
        np.testing.assert_array_equal(np.isnan(packet["amplitude"]), np.isnan(expected))
        np.testing.assert_array_equal(packet["amplitude"], expected)
    print(len(paths), "observations,", len(expected), "samples per polarization matched SALSA")


def exercise(tmp, paths):
    first, second, third = paths[:3]
    missing, jy = tmp / second.name, tmp / third.name
    for original, copy, unit in [(second, missing, None), (third, jy, "Jy")]:
        with fits.open(original) as hdus:
            for column in hdus[1].columns:
                column.unit = unit
            hdus.writeto(copy)
    compare(paths[::-1])
    compare([missing, first])
    server = create_server(create_app(), host="127.0.0.1", port=0)
    Thread(target=server.run, daemon=True).start()
    try:
        with browser_session(tmp) as browser:
            browser.command("WebDriver:Navigate", url=f"http://127.0.0.1:{server.effective_port}/")
            browser.files(first, missing, jy)
            browser.click("#submit-files")
            browser.until("return document.querySelector('#dynamic-status')?.textContent.includes('Jy (1), K (1), undeclared (1)')",
                          "Missing conflict counts")
            browser.click("#open-archive-flags")
            browser.until("return document.querySelectorAll('#archive-flags label').length === 3", "Missing flags")
            assert "Jy" in browser.js("return document.querySelector('#archive-flags label:last-child').textContent")
            browser.click("#archive-flags label:last-child input")
            browser.click("#archive-flags button[type=submit]")
            browser.until(PLOTS_READY, "Missing mixed-unit plots")
            for key in ("dynamic", "light"):
                warning = browser.js(f"return document.querySelector('#{key}-status').textContent")
                assert "K (1), undeclared (1)" in warning and "No unit conversion" in warning, warning
            assert browser.js("return document.querySelector('#dynamic-spectrum-chart').scientificPlot.data.amplitude_unit.unit") is None
            browser.click("#open-observations")
            assert "Amplitude units: K (1), undeclared (1)" in browser.js(
                "return document.querySelector('#observation-series').innerText")
            browser.key("Escape")
            for index, value in enumerate(("K from TUNIT1", "undeclared")):
                browser.heatmap_click(column=index, channel=1000)
                browser.until(f"return document.querySelector('#header-table-container').textContent.includes('{value}')",
                              "Wrong observation properties")
                browser.click("#open-properties")
                text = browser.js("return document.querySelector('#header-table-container').innerText")
                assert "HDU 1 TUNIT1" in text and "HDU 1 BUNIT" in text and value in text
                browser.key("Escape")
            # Every integral derives its own unit from the selected epochs.
            for start, stop in [(1, 2), (1, 1), (2, 2)]:
                browser.click("#open-velocity-integral")
                browser.js("""
                    const fields = document.getElementById("velocity-average-form").elements;
                    const x=document.getElementById("dynamic-spectrum-chart").scientificPlot.x;
                    fields.timeMode.value="custom";
                    fields.startMjd.value=x[arguments[0]-1];
                    fields.endMjd.value=x[arguments[1]-1];
                    fields.timeMode.dispatchEvent(new Event("change",{bubbles:true}));
                """, start, stop)
                browser.click("#velocity-average-form [type=submit]")
                browser.until("return !document.getElementById('velocity-average-dialog').open",
                              "Could not collect the selected observation range")
            browser.click("#tab-light")
            titles = browser.js("""
                const group = document.getElementById("light-group");
                const plot = document.getElementById("light-workspace-chart").scientificPlot;
                return Array.from(group.options, option => option.value).map(value => {
                    group.value = value;
                    group.dispatchEvent(new Event("change"));
                    return [plot.frame.labels.y.title, plot.traces.length, plot.traces[0].y.length];
                });
            """)
            assert titles == [["Integrated flux density (incomplete units × km/s)", 1, 2],
                              ["Integrated flux density (K km/s)", 1, 1],
                              ["Integrated flux density (undeclared units × km/s)", 1, 1]], titles
            print("Firefox passed conflicts, session exclusions, Properties and independent integral units.")
    finally:
        server.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    band = parser.parse_args().root / "111.255-0.769/k_band"
    paths = sorted(band.glob("*.fits"))
    digests = [sha256(p.read_bytes()).digest() for p in paths]
    with TemporaryDirectory() as work:
        exercise(Path(work), paths)
    assert digests == [sha256(p.read_bytes()).digest() for p in paths]
