"""Firefox regression for time-scoped collection, downloads and GLS."""

import argparse
from csv import DictReader
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile

from astropy.io import fits
import numpy as np
from waitress import create_server

from browser_periodicity import download as download_analysis, fixtures, select_trace, wait_fold
from browser_refresh import browser_session
from browser_smoke import PLOTS_READY, wait_for
from rt4_online import create_app


def observations(root):
    paths = fixtures(root)
    origin = datetime(2020, 1, 1, 12, 34, 56, 789000)
    for path, day in zip(paths, [0, 2, 2, 5, 7, 12, 17, 26, 34, 34, 78, 89], strict=True):
        with fits.open(path, mode="update") as data:
            data[1].header["DATE-OBS"] = (origin + timedelta(days=day)).isoformat()
    return paths


def verify(browser, downloads, screenshots):
    js, click = browser.js, browser.click
    browser.until(PLOTS_READY, "No Dynamic Spectrum")
    x, ids = js("""
        window.mapPlot = document.querySelector('#dynamic-spectrum-chart').scientificPlot;
        return [[...mapPlot.x], mapPlot.data.observation_ids];
    """)
    assert x[1] == x[2] and x[8] == x[9]

    def shot(name):
        if screenshots:
            js("window.ready=false; requestAnimationFrame(()=>requestAnimationFrame(()=>window.ready=true))")
            browser.until("return window.ready", "No paint")
            browser.screenshot(screenshots / (name + ".png"))

    def viewport(left, right):
        js("mapPlot.frame.setRange({x:[arguments[0],arguments[1]]},true); mapPlot.frame.draw()", left, right)

    def choose(mode, a=None, b=None):
        return js("""
            const form=document.querySelector('dialog[open] .curve-time:not([hidden])').form;
            const f=form.elements;
            f.timeMode.value=arguments[0];
            if (arguments[1]!==null) f.startMjd.value=arguments[1];
            if (arguments[2]!==null) f.endMjd.value=arguments[2];
            f.timeMode.dispatchEvent(new Event('change',{bubbles:true}));
            const summary=form.querySelector('output');
            return [summary.textContent,summary.title,form.querySelector('[type=submit]').disabled];
        """, mode, a, b)

    def save(kind, member="", mode=None):
        before = set(downloads.iterdir())
        click(f'[data-export="{kind}"]')
        if mode:
            assert not choose(mode)[2]
        js("""
            const f=document.querySelector('#export-form').elements;
            f.format.value='csv'; f.format.dispatchEvent(new Event('change'));
            f.member.value=arguments[0];
        """, member)
        click('#export-form [type=submit]')
        return wait_for(lambda: next((p for p in set(downloads.iterdir()) - before
                                     if p.suffix in (".csv", ".zip") and p.stat().st_size), None), "Missing table")

    def collected(n):
        label = "1 curve" if n == 1 else f"{n} curves"
        browser.until(f"""return document.querySelector('#light-workspace-tools [data-count]').textContent==='{label}'""",
                      f"Expected {n} curves")

    viewport(x[8]+16, x[10]-16)
    click("#open-velocity-average")
    assert choose("viewport")[2]
    for a, b in [(x[4], x[1]), ("", x[2]), ("NaN", x[4]), ("1e999", x[2]), (x[8]+1, x[10]-1)]:
        assert choose("custom", a, b)[2]
    shot("empty")
    assert "1 obs." in choose("custom", x[4], x[4])[0]
    assert "12 obs." in choose("full")[0]
    click("#cancel-velocity-average")
    viewport(x[1], x[9])
    browser.zoom_channel(1000)
    browser.heatmap_click(4, 1000, exact=True)
    browser.until("return !document.querySelector('[data-export=light-preview]').disabled", "Preview missing")
    direct = save("light-preview", mode="viewport")
    browser.heatmap_click(4, 1000, button=2)
    click("#dynamic-menu [data-add=light]")
    summary = choose("viewport")
    assert summary == choose("custom", x[1], x[9]) and "9 obs." in summary[0]
    assert str(x[1]) in summary[1] and not summary[2]
    shot("selector")
    choose("viewport")
    click("#sample-form [type=submit]")
    collected(1)
    browser.heatmap_click(4, 1000, button=2)
    click("#dynamic-menu [data-add=light]")
    assert "7 obs." in choose("custom", x[3], x[8])[0]
    click("#sample-form [type=submit]")
    collected(2)
    click("#tab-light")
    plot = "const p=document.querySelector('#light-workspace-chart').scientificPlot;"
    browser.until(plot+"return p?.traces.length===2 && !!p.frame.rect", "Missing curves")
    snapshot = plot+"return p.traces.map(t=>[t.id,t.name,t.detail,[...t.x],[...t.y]])"
    initial = js(snapshot)
    assert [row[3] for row in initial] == [x[1:10], x[3:10]]
    assert initial[0][4][4] is None and "8 available" in initial[0][1]
    assert initial[0][1] != initial[1][1] and initial[0][4][2:] == initial[1][4]
    assert "58851.52427–58883.52427" in initial[0][1]
    assert str(x[1]) in initial[0][2]
    browser.theme("dark")
    click("#light-workspace-tools [popovertarget=trace-manager]")
    assert js("return document.querySelector('#trace-manager-list label').title").endswith(initial[0][2])
    shot("collection")
    click("#trace-manager [popovertargetaction=hide]")
    px, py = js(plot+"""
        const f=p.frame, r=f.node.getBoundingClientRect(), t=p.traces[0];
        return [Math.round(r.left+f.x.toPixel(t.x[0])),Math.round(r.top+f.y.toPixel(t.y[0]))];
    """)
    browser.pointer([{"type": "pointerMove", "x": px, "y": py}])
    browser.until(plot+"return !p.frame.tooltip.hidden && p.frame.tooltip.textContent.includes('58851.524268')",
                  "Expected exact coverage in hover")
    shot("tooltip")
    click("#tab-dynamic")
    viewport(x[3], x[7])
    viewport(x[4], x[8])
    click("#reset-zoom")
    click("#tab-light")
    assert js(snapshot) == initial
    single = save("light", "0")
    assert single.read_bytes() == direct.read_bytes()
    with ZipFile(save("light")) as archive:
        assert len(set(archive.namelist())) == 2
        for name, members in zip(archive.namelist(), [ids[1:10], ids[3:10]], strict=True):
            rows = list(DictReader(StringIO(archive.read(name).decode())))
            assert [row["observation_id"] for row in rows] == members
        assert archive.read(archive.namelist()[0]) == single.read_bytes()
    select_trace(browser, 1)
    click("#analyze-periodicity")
    browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled", "No source")
    click("#periodicity-search [type=submit]")
    wait_fold(browser)
    shot("periodicity")
    (meta, _), _, (_, folded) = download_analysis(browser, downloads)
    assert (downloads / "rt4-periodicity_epochs_2_to_10.zip").is_file()
    assert meta["curve_label"].endswith(initial[0][2])
    assert meta["source_observations"] == 9 and meta["source_available"] == 8
    assert (meta["source_first_mjd"], meta["source_last_mjd"]) == (x[1], x[9])
    assert [row["observation_id"] for row in folded] == ids[1:10]
    browser.key("Escape")
    click("#tab-dynamic")
    browser.theme("light")
    viewport(x[1], x[9])
    for button, count in [("average", 3), ("integral", 7)]:
        click("#open-velocity-"+button)
        js("""
            const f=document.querySelector('#velocity-average-form').elements;
            f.lower.value=-4.25; f.upper.value=-3.9;
            for (const q of f.quantity) q.checked=true;
        """)
        assert choose("viewport") == summary
        table = save("velocity-average")
        click("#velocity-average-form [type=submit]")
        collected(count)
        if button == "average":
            average = table.read_bytes()
            assert [r["observation_id"] for r in DictReader(table.read_text().splitlines())] == ids[1:10]
        else:
            with ZipFile(table) as profiles:
                assert len(profiles.namelist()) == 4
                for name in profiles.namelist():
                    rows = list(DictReader(StringIO(profiles.read(name).decode())))
                    assert [r["observation_id"] for r in rows] == ids[1:10]
                    if "fwhm" in name:
                        assert all(r["fwhm"] == "nan" for r in rows)
    click("#tab-light")
    with ZipFile(save("light")) as archive:
        assert len(archive.namelist()) == 7
        assert average in [archive.read(name) for name in archive.namelist()]
        with ZipFile(table) as profiles:
            for name in profiles.namelist():
                assert archive.read(name) == profiles.read(name)
    click("#tab-dynamic")
    for number, mode, expected in [(8, "custom", ids[4:5]), (9, "full", ids)]:
        browser.heatmap_click(4, 1000, button=2)
        click("#dynamic-menu [data-add=light]")
        if mode == "custom":
            choose(mode, x[4], x[4])
        else:
            assert js("return document.querySelector('#sample-form').elements.timeMode.value") == "full"
        click("#sample-form [type=submit]")
        collected(number)
        click("#tab-light")
        result = save("light", str(number - 1))
        assert [r["observation_id"] for r in DictReader(result.read_text().splitlines())] == expected
        click("#tab-dynamic")
    browser.command("WebDriver:SetWindowRect", width=540, height=800)
    click("#open-velocity-average")
    assert "9 obs." in choose("custom", x[1], x[8])[0]
    assert js("const d=document.querySelector('dialog[open]');return d.scrollWidth<=d.clientWidth")
    print("All six operations, exact times, duplicates, gaps, snapshots, downloads and GLS passed.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as work:
        root = Path(work)
        downloads = root / "downloads"
        downloads.mkdir()
        server = create_server(create_app(observations(root)), host="127.0.0.1", port=0, threads=8)
        Thread(target=server.run, daemon=True).start()
        try:
            with browser_session(root, downloads=downloads) as browser:
                browser.command("WebDriver:Navigate", url=f"http://127.0.0.1:{server.effective_port}/")
                verify(browser, downloads, args.screenshots)
        finally:
            server.close()


if __name__ == "__main__":
    main()
