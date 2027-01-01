"""Cep A workflow for browser_periodicity.py --observations ... --profiles ..."""
from csv import DictReader
from io import StringIO
from shutil import copyfile
from zipfile import ZipFile

from browser_periodicity import download, select_trace, wait_fold
from browser_smoke import PLOTS_READY, SAMPLES, download as table, wait_for


def verify_profiles(browser, downloads, captures, count, profile_window=None):
    captures.mkdir(parents=True, exist_ok=True)
    js, click = browser.js, browser.click
    browser.command("WebDriver:SetWindowRect", width=1920, height=1210)
    dynamic = "const p=document.getElementById('dynamic-spectrum-chart').scientificPlot;"
    charts = """
        const plots=[...document.querySelectorAll('#light-panels section:not([hidden]) .scientific-plot')]
            .map(n=>n.scientificPlot);
    """

    def shot(name):
        js("window.painted=false; requestAnimationFrame(() => requestAnimationFrame(() => window.painted=true))")
        browser.until("return window.painted", "Profile layout did not paint")
        browser.screenshot(captures / (name + ".png"))

    def change(name, value):
        js("""
            const el=document.getElementById(arguments[0]);
            el.value=arguments[1]; el.dispatchEvent(new Event('change'));
        """, name, value)

    # Reopen through the revision event with a controlled fetch delay. Check
    # disposal directly even if a test retains the obsolete renderer.
    js(dynamic + """
        window.oldPlot=p;
        const fetchData=window.fetch;
        window.maps=0;
        window.fetch=async (url,opts)=>{
            if (String(url).includes('dynamic-spectrum')) {
                window.maps++;
                await new Promise(resolve=>window.releaseMap=resolve);
            }
            const result=await fetchData(url,opts);
            if (String(url).includes('integrated-light-curve') && window.delayProfile) {
                const bytes=await result.arrayBuffer();
                await new Promise(resolve=>window.releaseProfile=resolve);
                return new Response(bytes,{headers:result.headers});
            }
            return result;
        };
        document.dispatchEvent(new CustomEvent('flag-revision',
            {detail:{dataset_url:document.getElementById('viewer').dataset.datasetUrl}}));
    """)
    browser.until("return !!window.releaseMap", "Map did not start")
    for pol in ["V", "I", "RHC", "LHC"]:
        change("polarization", pol)
    assert js("releaseMap(); return !oldPlot.data && !oldPlot.rows && oldPlot.frame.abort.signal.aborted;")
    browser.until(PLOTS_READY, "Delayed map missing")
    assert js(dynamic + """
        window.oldPlot=null;
        return window.maps===1 && p.data.polarization==='LHC' && !p.data.samples.derivedBytes &&
            p.data.amplitude.buffer.byteLength>33554432 && p.data.samples.values('LHC')===p.data.amplitude;
    """)
    js(dynamic + "p.frame.setRange({y:[-8,3]});window.originalFrame=p.frame;")
    for i, pol in enumerate(["I", "V", "LHC", "RHC", "I"]):
        change("polarization", pol)
        assert js(dynamic + """
            const a=p.data;
            if (!window.scratch) window.scratch=a.amplitude;
            return window.maps===1 && a.polarization===arguments[0] && p.frame===originalFrame &&
                p.frame.range.y.join()==='-8,3' && (!['I','V'].includes(a.polarization) || a.amplitude===scratch);
        """, pol)
        if i < 2:
            shot("dynamic-" + pol)
    print("PASS delayed startup, lazy LHC, one map, stable frame and one shared Stokes buffer")
    click("#integrate-velocity")
    browser.until("return !document.getElementById('collect-diagnostics').disabled", "No diagnostics")
    change("diagnostic-polarization", "V")
    click("#collect-diagnostics")
    assert js("""
        const f=document.getElementById('velocity-average-form').elements;
        return f.polarization.value==='V' && f.timeMode.value==="full" && f.lower.form.querySelector("output").textContent.endsWith(arguments[0]+" obs.") &&
            new FormData(f.lower.form).getAll("quantity").join()==="velocity_integral";
    """, count)
    js("""
        const f=document.getElementById('velocity-average-form');
        for (const q of f.elements.quantity) q.checked=true;
        f.requestSubmit();
    """)
    browser.until("return !document.getElementById('velocity-average-dialog').open", "Diagnostics reuse failed")
    click("#tab-light")
    assert js("""
        const requests=performance.getEntriesByType("resource").filter(e=>e.name.includes("integrated-light-curve"));
        return requests.at(-1).name.includes("profile_only=1") &&
            document.querySelector('#light-workspace-tools [data-count]').textContent==='4 curves';
    """)
    browser.option("light-options", "[data-clear]")
    click("#tab-dynamic")
    js("document.querySelector('#open-velocity-average').click()")
    js("""
        const f=document.getElementById('velocity-average-form');
        f.elements.lower.value=-4.25; f.elements.upper.value=-3.9; f.requestSubmit();
    """)
    browser.until("return !document.getElementById('velocity-average-dialog').open", "AOV missing")

    def add(lo, hi, count):
        click("#open-velocity-integral")
        js("""
            const f=document.getElementById('velocity-average-form');
            f.elements.lower.value=arguments[0]; f.elements.upper.value=arguments[1];
            const x=document.getElementById("dynamic-spectrum-chart").scientificPlot.x;
            f.elements.timeMode.value="custom";
            f.elements.startMjd.value=x[1]; f.elements.endMjd.value=x.at(-2);
            f.elements.timeMode.dispatchEvent(new Event("change",{bubbles:true}));
            for (const q of f.elements.quantity) q.checked=false;
            f.requestSubmit();
        """, lo, hi)
        assert js("return document.getElementById('velocity-average-status').textContent.includes('Choose')")
        js("for(const q of document.getElementById('velocity-average-form').elements.quantity) q.click()")
        if count == 5:
            shot("profile-dialog")
        click("#velocity-average-form [type=submit]")
        if count:
            browser.until(f"""return document.querySelector('#light-workspace-tools [data-count]')
                .textContent==='{count} curves'""", "Profile collection missing")

    add(-4.25, -3.9, 5)
    add(*(profile_window or (-2.70, -2.25)), 9)
    click("#tab-light")
    change("light-layout", "stacked")
    browser.until(charts + "return plots.length===4 && plots.every(p=>p.frame.rect)", "Missing panels")
    assert js(charts + """
        return plots.map(p=>p.traces.length).join()==='1,2,4,2' &&
            plots.slice(2).every(p=>p.traces.every(t=>!t.error)) &&
            plots.every(p=>p.frame.range.x.join()===plots[0].frame.range.x.join());
    """)
    for index in (3, 4, 5):
        select_trace(browser, index)
        click("#profile-open")
        change("profile-draws", "256")
        click("#profile-calculate")
        wait_for(lambda: js("return !document.getElementById('profile-csv').disabled"),
                 "No interval results", timeout=90)
        before = set(downloads.iterdir())
        click("#profile-csv")
        path = wait_for(lambda: next((p for p in set(downloads.iterdir()) - before if
                                     p.suffix == ".csv" and p.stat().st_size and not list(downloads.glob("*.part"))), None), "Missing CSV")
        exported = list(DictReader(path.read_text().splitlines()))
        assert len(exported) == count-2
        if index == 3:
            assert exported[0]["method"] == "delta_fieller_v1"
        elif index == 4:
            plotted = js(charts + """
                const t = plots.flatMap(p => p.traces).find(t => t.interval?.interval === 'fwhm');
                const a = t.interval;
                return t.x.every((x,i) => x === a.mjd[i] && Object.is(t.y[i],a.value[i])) &&
                    Array.from(t.y, (y,i) => [String(y),String(t.x[i]),String(a.lower[i]),String(a.upper[i]),
                        a.measurementOutsideInterval(i),a.visible(i),a.tip(i)]);
            """)
            assert plotted and len(plotted) == len(exported)
            for record, (value, mjd, lower, upper, outside, shown, tip) in zip(exported, plotted, strict=True):
                assert [value, mjd, lower, upper] == [record[k] for k in ("value", "mjd", "lower", "upper")]
                assert record["observation_id"] in tip and record["status"] in tip
                assert record["measurement_outside_interval"] == str(outside).lower()
                assert ("Bar hidden" in tip) == outside
                assert shown == (record["status"] in ("conditional", "truncated") and not outside)
        else:
            assert exported[0]["method"] == "observed_perturbation_v1"
            for record in exported:
                total = sum(int(pair.split("=")[1]) for pair in record["peak_channel_counts"].split("|") if pair)
                assert total == int(record["detections"])
        click("#profile-dismiss")
    assert js(charts + "return plots.flatMap(p=>p.traces).filter(t=>t.interval).length===3")
    shot("intervals")
    click("#profile-open")
    click("#profile-calculate")
    assert js("return !document.getElementById('profile-intervals').open")
    click("#profile-open")
    # Keep the last complete result while a new attempt fails and is retried.
    js("""
        const realFetch=window.fetch;
        window.attempts=0;
        window.fetch=async (url, opts) => {
            if (String(url).includes('interval=') && ++window.attempts===1) {
                await new Promise(resolve=>window.releaseError=resolve);
                return new Response(JSON.stringify({error:{message:'Controlled failure'}}), {status:503});
            }
            return realFetch(url,opts);
        };
    """)
    change("profile-draws", "512")
    assert js("""
        const button=document.getElementById('profile-calculate');
        button.click();
        button.dispatchEvent(new Event('click'));
        return button.disabled && document.getElementById('profile-csv').disabled && attempts===1;
    """)
    js("releaseError()")
    browser.until("""return document.getElementById('profile-progress').textContent==='Controlled failure' &&
        !document.getElementById('profile-calculate').disabled &&
        !document.getElementById('profile-csv').disabled""", "Failed request locked the panel")
    click("#profile-calculate")
    wait_for(lambda: js("""return !document.getElementById('profile-csv').disabled &&
        document.getElementById('profile-progress').textContent.includes('512 draws')"""),
        "Retry failed", timeout=90)
    assert js("return window.attempts===1+Math.ceil(arguments[0]/62)", count-2)
    # Deliver a late successful batch after cancellation and model invalidation.
    js("window.delayProfile=true")
    change("profile-draws", "10000")
    click("#profile-calculate")
    browser.until("return !!window.releaseProfile", "No delayed interval")
    click("#profile-dismiss")
    assert js(charts + "return plots.flatMap(p=>p.traces).some(t=>t.interval?.draws===512)")

    change("integral-model", "independent_trapezoid_v1")
    js("window.delayProfile=false;releaseProfile();window.releaseProfile=null")
    click("#profile-open")
    assert js("return document.getElementById('profile-csv').disabled")
    click("#profile-dismiss")
    assert js(charts + "return plots.flatMap(p=>p.traces).every(t=>!t.interval)")
    change("integral-model", "auto")
    x, y = js(charts + """
        const f=plots[1].frame, b=f.node.getBoundingClientRect();
        return [b.left+(f.rect.left+f.rect.right)/2,b.top+(f.rect.top+f.rect.bottom)/2].map(Math.round);
    """)
    browser.pointer([{"type": "pointerMove", "x": x, "y": y, "origin": "viewport"}])
    browser.until(charts + 'return plots.every(p=>p.frame.node.title.includes("MJD"))', "Cursor did not synchronize")
    shot("cursor")
    browser.pointer([{"type": "pointerMove", "x": 20, "y": 20, "origin": "viewport"}])
    shot("stacked")
    change("light-layout", "grid")
    shot("grid")
    for ext in ["pdf", "png"]:
        before = set(downloads.iterdir())
        click("#export-figure")
        click(f'#figure-dialog [value="{ext}"]')
        path = wait_for(lambda: next((p for p in set(downloads.iterdir()) - before if
                                      p.suffix == "." + ext and p.stat().st_size > 10000 and
                                      not list(downloads.glob("*.part"))), None), "No figure")
        copyfile(path, captures / ("figure." + ext))

    plotted = js(charts + """
        return plots.flatMap(p=>p.traces.map(t=>[t.id,t.operation,[...t.x],[...t.y]]));
    """)
    plotted.sort(key=lambda t: int(t[0]))
    assert len(set(t[0] for t in plotted)) == 9
    exports = []
    with ZipFile(table(browser, downloads, "light", "csv", include_iso=True)) as bundle:
        assert len(set(bundle.namelist())) == 9
        for name, (_, op, times, values) in zip(bundle.namelist(), plotted, strict=True):
            rows = list(DictReader(StringIO(bundle.read(name).decode())))
            exports.append(rows)
            for row, t, value in zip(rows, times, values, strict=True):
                key = op if "quantity" in row else "I"
                assert float(row["MJD_UTC"]) == t
                assert float(row[key]) == value if value is not None else row[key] == "nan"
                if key == op:
                    assert row["profile_method"] == "native_positive_peak_ge_5sigma"
                    if row["profile_status"] in ("detected", "below_5sigma"):
                        peak = float(row["peak_flux"])
                        assert (row["profile_status"] == "detected") == (peak > 0 and peak >= 5*float(row["rms"]))
                        if row["profile_status"] == "below_5sigma":
                            assert value is None
                    assert int(row["valid"]) == (value is not None) and row["uncertainty"] == "nan"
    print("PASS four panels, grid, shared cursor and all nine collection tables")
    click("#manage-panels")
    change("panel-curve", plotted[5][0])
    click("#panel-split")
    for index in (0, 2, 3):
        js("""
            const s=document.getElementById("panel-choice");
            s.selectedIndex=arguments[0];s.dispatchEvent(new Event("change"));
        """, index)
        click("#show-panel")
    click("#panel-dialog form button")
    change("light-layout", "side")
    assert js(charts + "return plots.length===2 && plots.every(p=>p.traces[0].operation==='velocity_integral')")
    shot("side")
    change("light-layout", "single")
    for row in [7, 8, 9]:
        op = plotted[row-1][1]
        select_trace(browser, row)
        click("#analyze-periodicity")
        browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled", "Snapshot missing")
        assert js("""
            const f=document.getElementById('periodicity-search').elements;
            return f.weighted.disabled && !f.weighted.checked && f.calibration.disabled && !f.calibration.checked;
        """)
        click("#periodicity-search [type=submit]")
        try:
            wait_fold(browser)
        except AssertionError:
            print(js("return document.getElementById('periodicity-status').textContent"))
            raise
        shot(op)
        click("#periodicity-two-cycles")
        click("#periodicity-normalize-each-cycle")
        wait_fold(browser)
        shot(op + "-normalized")
        assert js("return !document.getElementById('periodicity-fold').scientificPlot.traces[0].error")
        (_, trials), (_, window), (meta, folded) = download(browser, downloads)
        assert meta["source_type"] == op and not meta["weighted"] and not meta["calibration"]
        assert meta["profile_method"] == "native_positive_peak_ge_5sigma"
        if profile_window:
            status = [entry["profile_status"] for entry in exports[row-1]]
            values = plotted[row-1][3]
            assert any(status[i] == "below_5sigma" and values[i] is None
                       and values[i-1] is not None and values[i+1] is not None
                       for i in range(1, len(status)-1))
        assert len(trials) == len(window) and len(folded) == count - 2
        for item, value, entry in zip(folded, plotted[row-1][3], exports[row-1], strict=True):
            assert item["observation_id"] == entry["observation_id"]
            if value is None:
                assert item["status"] == "excluded" and item["normalized_value"] == "nan"
            assert item["stored_rms"] == item["effective_uncertainty"] == "nan"
            assert float(item["amplitude"]) == value if value is not None else item["amplitude"] == "nan"
        print(op, len(trials), "trials", meta["cycle_summary"])
        if row != 9:
            click("#close-periodicity")
    assert js("""
        document.querySelector('#light-workspace-tools [popovertarget=trace-manager]').click();
        document.querySelector('#trace-manager-list li:last-child [name=remove-trace]').click();
        document.getElementById('remove-selected').click();
        return !document.getElementById('periodicity-dialog').open && document.getElementById('analyze-periodicity').disabled;
    """)
    browser.key("Escape")
    click("#tab-dynamic")
    js("window.delayProfile=true")
    add(-8, 3, None)
    browser.until("return !!window.releaseProfile", "No delayed profile")
    click("#cancel-velocity-average")
    click("#open-loader")
    browser.files(*SAMPLES[:2])
    js("""
        const send=XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.send=function(...args){send.apply(this,args);releaseProfile();};
    """)
    click("#submit-files")
    browser.until("return document.querySelectorAll('#observation-options option').length===2", "No replacement")
    click("#tab-light")
    browser.until("return !document.getElementById('light-workspace-chart').scientificPlot?.traces.length", "Stale profile")
    print("PASS active diagnostic deletion and delayed replacement")
