"""Use the existing Firefox periodicity fixture after collecting the five traces."""
from shutil import copyfile
from time import sleep

from browser_smoke import wait_for


def verify_panels(browser, downloads, captures):
    click = browser.click
    js = browser.js
    root = "#light-panels"
    charts = """
        const nodes = [...document.querySelectorAll('#light-panels section:not([hidden]) .scientific-plot')];
        const plots = nodes.map(n => n.scientificPlot);
        const frames = plots.map(p => p.frame);
    """

    def set_index(selector, index):
        js("""
            const select = document.querySelector(arguments[0]);
            select.selectedIndex = arguments[1];
            select.dispatchEvent(new Event('change'));
        """, selector, index)

    def layout(index):
        set_index("#light-layout", index)
        if index:
            browser.until(charts + "return frames.length && frames.every(f => f.rect && f.width === f.node.clientWidth);",
                          "Panel layout did not settle")

    def resize(width, height):
        extra = js("return [outerWidth - innerWidth, outerHeight - innerHeight]")
        browser.command("WebDriver:SetWindowRect", width=width + extra[0], height=height + extra[1])
        sleep(.35)

    def measure(name):
        js("document.getElementById('light-panels').scrollTo(0,0)")
        sleep(.3)
        print(name, js(charts + """
            const root = document.getElementById('light-panels'), clip = root.getBoundingClientRect();
            const work = root.parentElement.getBoundingClientRect();
            const boxes = frames.map(f => {
                const b = f.node.getBoundingClientRect(), r = f.rect;
                const w = Math.max(0, Math.min(b.left+r.right,clip.left+root.clientWidth,innerWidth)
                    - Math.max(b.left+r.left,clip.left,0));
                const h = Math.max(0, Math.min(b.top+r.bottom,clip.top+root.clientHeight,innerHeight)
                    - Math.max(b.top+r.top,clip.top,0));
                return [w,h,f.range];
            });
            return [innerWidth,innerHeight,work.width,work.height,boxes,
                boxes.reduce((area,[w,h]) => area+w*h,0)/(work.width*work.height)];
        """))
        browser.screenshot(captures / (name + "-screen.png"))

    def capture(name):
        sleep(.25)
        if captures:
            browser.screenshot(captures / (name + "-screen.png"))
        for ext in ["pdf", "png"]:
            before = set(downloads.iterdir())
            click("#export-figure")
            click(f'#figure-dialog [value="{ext}"]')
            path = wait_for(lambda: next((p for p in set(downloads.iterdir()) - before if
                                          p.suffix == "." + ext and p.stat().st_size > 10000 and
                                          not list(downloads.glob("*.part"))), None), "Missing figure download")
            data = path.read_bytes()
            if ext == "pdf":
                assert data.startswith(b"%PDF-") and data.count(b"/Type /Page ") == 1 and b"%%EOF" in data
            else:
                assert data.startswith(b"\x89PNG") and int.from_bytes(data[16:20], "big") >= 2000
            if captures:
                copyfile(path, captures / (name + "." + ext))

    js("""
        window.panelRequests = [];
        const original = window.fetch;
        window.fetch = (...args) => { panelRequests.push(String(args[0])); return original(...args); };
    """)
    assert js("return document.getElementById('light-layout').value") == "single"
    resize(1920, 1080)
    capture("multiple")
    single = "const p=document.getElementById('light-workspace-chart').scientificPlot;"
    js(single + "p.hidden.add(p.traces[1].id); p.frame.schedule();")
    capture("one")
    assert js(single + "return p.legend.length === 1 && p.legend[0].trace === p.traces[0]")
    js(single + "p.hidden.delete(p.traces[1].id); p.frame.schedule();")
    layout(1)
    assert js(charts + """
        window.activeUid = document.getElementById('light-workspace-chart').scientificPlot.selectedTrace;
        window.borrowed = new Map(plots.flatMap(p => p.traces.map(t => [t.id, t])));
        return activeUid && plots.length === 2 && plots[0].traces.length === 2 && plots[1].traces.length === 3 &&
            frames[0].rect.left === frames[1].rect.left && frames[0].rect.right === frames[1].rect.right;
    """)
    click("#manage-panels")
    set_index("#panel-curve", 1)
    assert js("return document.getElementById('panel-destination').options.length") == 0
    click("#panel-split")
    click("#panel-up")
    for row in (3, 4):
        set_index("#panel-curve", row)
        click("#panel-split")
    assert js("return document.getElementById('panel-choice').options.length") == 5
    click("#show-panel")  # already hidden third integral stays hidden as a curve
    set_index("#panel-choice", 3)
    js("""
        const name = document.getElementById('panel-title');
        name.value = "Second window";
        name.dispatchEvent(new Event('change'));
    """)
    click("#panel-dialog form button")
    layout(1)
    click("#reset-zoom")
    assert js(charts + """
        window.originalRanges = frames.map(f => f.range.y);
        return plots.length === 4 && plots.every(p => p.traces.length === 1) &&
            plots.map(p => p.traces[0].operation).join() === 'single_velocity,velocity_average,velocity_integral,velocity_integral' &&
            frames.every(f => f.range.x.join() === frames[0].range.x.join());
    """)
    capture("stacked")
    measure("stacked")
    assert js(charts + """
        const root = document.getElementById('light-panels');
        return root.scrollHeight <= root.clientHeight && frames.every((f, i) =>
            f.hideBottom === (i < 3) && f.hideTop === (i > 0) &&
            f.rect.left === frames[0].rect.left && f.rect.right === frames[0].rect.right &&
            f.rect.bottom - f.rect.top >= 100 && plots[i].legend.length === 1);
    """)
    resize(3440, 1440)
    measure("wide")
    resize(540, 800)
    measure("narrow-stacked")
    assert js(charts + "return frames.every(f => !f.hideBottom && f.rect.bottom - f.rect.top > 60)")
    resize(1920, 1080)
    click(root + " section:nth-child(2) [data-plot-action=in]")
    assert js(charts + """
        return frames.every(f => f.range.x.join() === frames[1].range.x.join()) &&
            frames.every((f, i) => (f.range.y.join() === originalRanges[i].join()) === (i !== 1));
    """)
    click(root + " section:nth-child(2) [data-plot-action=pan]")
    x, y = js(charts + """
        const f = frames[1];
        f.node.scrollIntoView({block:'center'});
        const r = f.node.getBoundingClientRect();
        window.zoomX = f.range.x;
        return [Math.round(r.left + (f.rect.left+f.rect.right)/2),Math.round(r.top + (f.rect.top+f.rect.bottom)/2)];
    """)
    browser.pointer([{"type": "pointerMove", "x": x, "y": y, "origin": "viewport"},
                     {"type": "pointerDown", "button": 0},
                     {"type": "pointerMove", "x": x+30, "y": y+10, "origin": "viewport", "duration": 150},
                     {"type": "pointerUp", "button": 0}])
    assert js(charts + """
        return frames[1].range.x.join() !== zoomX.join() && frames.every(f => f.range.x.join() === frames[1].range.x.join());
    """)
    elapsed = js(charts + """
        const start = performance.now(), before = frames.map(f => JSON.stringify(f.range));
        const layout = document.getElementById('light-layout');
        for (let i=0; i<20; ++i) {
            layout.selectedIndex = (i+2)%4;
            layout.dispatchEvent(new Event('change'));
        }
        if (!plots.every((p,i) => p.selectedTrace === activeUid && before[i] === JSON.stringify(p.frame.range) &&
            p.traces.every(t => borrowed.get(t.id) === t))) throw Error('State changed on layout switch');
        return performance.now() - start;
    """)
    click("#reset-panel-time")
    click(root + " section:nth-child(2) header button")
    assert js(charts + "return frames.every((f,i) => f.range.y.join() === originalRanges[i].join());")
    layout(3)
    sleep(.2)
    assert js(charts + """
        const f = frames[0], t = plots[0].traces[0], r = f.node.getBoundingClientRect();
        const i = t.y.findIndex(Number.isFinite);
        f.node.dispatchEvent(new PointerEvent('pointermove', {clientX: r.left + f.x.toPixel(t.x[i]),
            clientY: r.top + (f.rect.top + f.rect.bottom)/2}));
        return nodes.every(n => n.nextElementSibling.textContent.includes("MJD"));
    """)
    capture("grid")
    # Stress wrapping with labelled copies of one borrowed series.
    js(charts + """
        const p = plots[0], t = p.traces[0];
        window.savedTraces = p.traces;
        p.setTraces([t, ...Array.from({length: 12}, (_, i) =>
            ({...t, id: 'copy'+i, name: t.name + ' · copy ' + (i+1)}))], p.frame.labels, true);
    """)
    capture("dense")
    js(charts + "plots[0].setTraces(savedTraces, frames[0].labels, true);")
    # Magnify an actual interval with no observations. The cursor must not
    # jump across it even if data are available elsewhere in every trace.
    gap = js(charts + """
        const t = plots[0].traces[0].x;
        let i = 1;
        for (let j = 2; j < t.length; j++) if (t[j]-t[j-1] > t[i]-t[i-1]) i = j;
        frames[0].setRange({x:[t[i-1], t[i]]}, true);
        return (t[i-1] + t[i])/2;
    """)
    sleep(.2)
    assert js(charts + """
        const f = frames[0], r = f.node.getBoundingClientRect();
        f.node.dispatchEvent(new PointerEvent('pointermove', {clientX:r.left + f.x.toPixel(arguments[0]),
            clientY:r.top + (f.rect.top + f.rect.bottom)/2}));
        return nodes.every(n => n.nextElementSibling.textContent.includes("No nearby measurement"));
    """, gap)
    click("#reset-panel-time")
    click("#manage-panels")
    for i in [0, 1]:
        set_index("#panel-choice", i)
        click("#show-panel")
    click("#panel-dialog form button")
    layout(2)
    click("#reset-zoom")
    assert js(charts + "return plots.length === 2 && plots.every(p => p.traces[0].operation === 'velocity_integral');")
    capture("side")
    browser.command("WebDriver:SetWindowRect", width=540, height=800)
    sleep(.35)
    assert js(charts + "return frames.every(f => f.width >= 300 && f.rect.bottom > f.rect.top + 60);")
    if captures:
        browser.screenshot(captures / "narrow-screen.png")
    browser.command("WebDriver:SetWindowRect", width=1400, height=940)
    click("#manage-panels")
    set_index("#panel-choice", 3)
    click("#panel-remove")
    click("#panel-new")
    click("#panel-move")
    click("#panel-auto")
    click("#panel-dialog form button")
    layout(1)
    assert js(charts + """
        return plots.length === 2 && plots.every(p => p.traces.every(t => borrowed.get(t.id).y === t.y)) &&
            plots[1].hidden.has(plots[1].traces[2].id) && plots.every(p => p.selectedTrace === activeUid);
    """)
    layout(0)
    assert js("return panelRequests") == []
    assert js("return integralErrors") == []
    print("PASS. Panel layout, cursor, camera, identity, PNG/PDF, 20 switches before paint ms", elapsed,
          "DPR", js("return devicePixelRatio"), "no scientific requests")
