"""Collected-trace acceptance shared by the bundled and genuine observation rt4fv runs."""

from hashlib import sha256
import json
from zipfile import ZipFile

from browser_smoke import PLOTS_READY, download, wait_for


def verify(browser, url, downloads, *, compatible, screenshots=None, analyze=False):
    browser.command("WebDriver:SetWindowRect", width=1440, height=920)
    browser.command("WebDriver:Navigate", url=url)
    wait_for(lambda: browser.js(PLOTS_READY), "The seeded plots did not render", timeout=90)
    channel = browser.js("""
        const p = document.getElementById('dynamic-spectrum-chart').scientificPlot;
        return Math.floor(p.rows[0].centers.length / 2);
    """)

    def wait_count(key, count):
        browser.until(f"""
            return parseInt(document.querySelector('#{key}-workspace-tools [data-count]').textContent) === {count};
        """, f"Could not collect {key} curve {count}")

    for ordinal in range(1, 5):
        if ordinal == 4:
            browser.click("#open-velocity-average")
            browser.click("#velocity-average-form [type=submit]")
            wait_count("light", 4)
            if compatible:
                browser.click("#average-epochs")
                wait_count("spectrum", 4)
                break
        if ordinal > 1:
            browser.choose_observation(ordinal)
            browser.until("return !document.getElementById('open-properties').disabled", "Observation did not load")
            browser.js("document.getElementById('dynamic-spectrum-chart').focus()")
            browser.key("Up")
        for key in (["spectrum", "light"] if ordinal < 4 else ["spectrum"]):
            browser.heatmap_click(0, channel, button=2)
            browser.click(f"#dynamic-menu [data-add={key}]")
            wait_count(key, ordinal)

    browser.js("""
        window.traceErrors = [];
        for (const type of ["error", "unhandledrejection"]) {
            window.addEventListener(type, e => traceErrors.push(String(e.message ?? e.reason)));
        }
        const report = console.error;
        console.error = (...args) => { traceErrors.push(args.join(" ")); report(...args); };
        const original = window.fetch;
        window.traceRequests = [];
        window.fetch = (...args) => { traceRequests.push(String(args[0])); return original(...args); };
    """)
    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
    for key in ("spectrum", "light"):
        verify_workspace(browser, downloads, key, averaged=compatible or key == "light", screenshots=screenshots)
    assert browser.js("return traceRequests.every(url => url.includes('/exports/'))"), browser.js("return traceRequests")
    for active in (5, 4):
        browser.click("#tab-dynamic")
        for ordinal in range(1, 8):
            for key in ("spectrum", "light"):
                browser.heatmap_click(0, channel, button=2)
                browser.click(f"#dynamic-menu [data-add={key}]")
                wait_count(key, ordinal)
        for key in ("spectrum", "light"):
            verify_batch(browser, key, active, screenshots, analyze=analyze and key == "light" and active == 5)
    # Exercise batch export membership with distinct scientific selections, including a hidden survivor.
    browser.click("#tab-dynamic")
    for ordinal in range(1, 5):
        browser.choose_observation(ordinal)
        browser.until("return !document.getElementById('open-properties').disabled", "Observation did not load")
        browser.js("document.getElementById('dynamic-spectrum-chart').focus()")
        browser.key("Up")
        for key in ("spectrum", "light"):
            browser.heatmap_click(0, channel, button=2)
            browser.click(f"#dynamic-menu [data-add={key}]")
            wait_count(key, ordinal)
    for key in ("spectrum", "light"):
        browser.click(f"#tab-{key}")
        manage = f"#{key}-workspace-tools [popovertarget=trace-manager]"
        plot = f"const p = document.querySelector('#{key}-workspace-chart').scientificPlot;"
        browser.until(plot + "return p.traces.length === 4", "Missing distinct traces")
        values = fingerprints(browser, plot)
        browser.click(manage)
        for n in (1, 3):
            browser.click(f"#trace-manager-list li:nth-child({n}) [name=remove-trace]")
        for n in (2, 3):
            browser.click(f"#trace-manager-list li:nth-child({n}) input[type=checkbox]")
        browser.key("Escape")
        with ZipFile(download(browser, downloads, key, "csv", include_iso=True)) as bundle:
            members = [(name, bundle.read(name)) for name in bundle.namelist()]
        assert len(members) == 4
        browser.click(manage)
        browser.click("#remove-selected")
        browser.key("Escape")
        assert list(fingerprints(browser, plot).items()) == list(values.items())[1::2]
        with ZipFile(download(browser, downloads, key, "csv", include_iso=True)) as bundle:
            assert [(name, bundle.read(name)) for name in bundle.namelist()] == members[1::2]
        browser.option(f"{key}-options", "[data-clear]")
    assert browser.js("return traceErrors") == []


def verify_batch(browser, key, active, screenshots, *, analyze):
    tools = f"#{key}-workspace-tools"
    manage = f"{tools} [popovertarget=trace-manager]"
    plot = f"const p = document.querySelector('#{key}-workspace-chart').scientificPlot;"
    browser.click(f"#tab-{key}")
    browser.until(plot + "return p.traces.length === 7", "Missing repeated collection")
    before = fingerprints(browser, plot)
    assert len(before) == 7 and browser.js(plot + "return new Set(p.traces.map(t => t.name)).size") == 1
    ids = list(before)
    browser.theme("dark" if key == "light" else "light")
    if active == 4:
        browser.command("WebDriver:SetWindowRect", width=400, height=800)
    browser.click(f"#{key}-workspace-chart [data-plot-action=in]")
    zoom = browser.js(plot + "return p.frame.range")
    if key == "light":
        browser.click(f"{tools} [data-connect]")
    browser.js("traceRequests.length = 0")
    browser.click(manage)

    def row(n):
        return f"#trace-manager-list li:nth-child({n})"

    browser.click(f"{row(active)} input[type=radio]")
    for n in (2, 4, 6):
        browser.js("document.querySelector(arguments[0]).focus()", f"{row(n)} [name=remove-trace]")
        browser.key(" ")
    for n in (3, 4):
        browser.click(f"{row(n)} input[type=checkbox]")
    browser.key("Escape")
    browser.click(manage)
    assert browser.js("""
        const panel = document.getElementById('trace-manager');
        return panel.scrollWidth <= panel.clientWidth &&
            panel.querySelectorAll('[name=remove-trace]:checked').length === 3 &&
            panel.querySelectorAll('input[type=checkbox]:not([name]):not(:checked)').length === 2;
    """)
    if screenshots:
        browser.screenshot(screenshots / f"{key}-{active}-selected.png")
    browser.click("#remove-selected")
    if screenshots:
        browser.screenshot(screenshots / f"{key}-{active}-removed.png")
    assert browser.js("return document.activeElement.name === 'remove-trace'")
    assert browser.js(plot + "return [p.selectedTrace, [...p.hidden], p.frame.range]") == [
        ids[4] if active == 5 else None, [ids[2]], zoom]
    after = fingerprints(browser, plot)
    assert list(after) == ids[::2] and all(before[uid] == digest for uid, digest in after.items())
    assert browser.js("return traceRequests") == []
    browser.key("Escape")
    if active == 4:
        browser.command("WebDriver:SetWindowRect", width=1440, height=920)
    if analyze:
        browser.click("#analyze-periodicity")
        browser.until("return !document.querySelector('#periodicity-search [type=submit]').disabled",
                      "Genuine snapshot not ready")
        browser.click("#periodicity-search [type=submit]")
        browser.until("return !document.getElementById('periodicity-export').disabled", "Missing genuine fold")
        print(browser.js("return document.getElementById('periodicity-status').textContent"))
        browser.click("#close-periodicity")
    browser.click(manage)
    for n in (1, 2):
        browser.click(f"{row(n)} [name=remove-trace]")
    browser.click("#remove-selected")
    assert list(fingerprints(browser, plot)) == ids[4::2]
    browser.key("Escape")
    browser.option(f"{key}-options", "[data-clear]")
    assert browser.js(plot + """
        return !p.traces.length && !p.hidden.size && !p.selectedTrace && !p.legend.length &&
            Object.values(p.frame.range).flat().every(Number.isFinite) &&
            p.frame.node.querySelectorAll('canvas.plot-axes').length === 1;
    """)


def verify_workspace(browser, downloads, key, *, averaged, screenshots):
    chart = f"#{key}-workspace-chart"
    tools = f"#{key}-workspace-tools"
    manage = f"{tools} [popovertarget=trace-manager]"
    plot = f"const p = document.querySelector('{chart}').scientificPlot;"

    def state():
        return browser.js(plot + """
            return {range: p.frame.range, selected: p.selectedTrace, hidden: [...p.hidden],
                    entries: p.traces.map(t => [t.id, t.name, t.color])};
        """)

    def tables(extension="csv"):
        with ZipFile(download(browser, downloads, key, extension)) as bundle:
            return [(name, bundle.read(name)) for name in bundle.namelist()]

    def toggle(*rows):
        before = state()
        for row in rows:
            browser.click(f"#trace-manager-list li:nth-child({row}) input[type=checkbox]")
        after = state()
        assert after["range"] == before["range"] and after["selected"] == before["selected"]

    def remove(row):
        before = state()
        browser.click(f"#trace-manager-list li:nth-child({row}) input[type=radio]")
        browser.click(f"#trace-manager-list li:nth-child({row}) [name=remove-trace]")
        assert state()["hidden"] == before["hidden"]
        browser.click("#remove-selected")
        assert browser.js("return document.getElementById('trace-manager').matches(':popover-open')")
        uid, _, _ = before["entries"].pop(row - 1)
        remaining = before["entries"]
        after = state()
        assert after["entries"] == remaining and after["hidden"] == [t for t in before["hidden"] if t != uid]
        assert after["selected"] is None  # Focus may move. Scientific identity must never transfer.
        assert not remaining or after["range"] == before["range"]
        assert browser.js(plot + """
            const rows = [...document.querySelectorAll('#trace-manager-list li')];
            return rows.length === p.traces.length && rows.every((row, i) => {
                const t = p.traces[i], [radio, checkbox] = row.querySelectorAll('input');
                return radio.value === t.id && radio.checked === (p.selectedTrace === t.id) &&
                    checkbox.checked === !p.hidden.has(t.id);
            }) && p.legend.every(({trace}) => p.traces.includes(trace)) && !p.legendOverflow &&
                p.legend.length === (p.caption ? p.traces.filter(t => !p.hidden.has(t.id)).length : rows.length);
        """)

    browser.click(f"#tab-{key}")
    browser.until(plot + "return p?.traces.length === 4 && p.frame.rect", f"Missing {key} plot")
    assert browser.js("return document.getElementById('reset-zoom').textContent.trim()") == "Set default range"
    original = state()
    assert original["selected"] is None and not original["hidden"]
    if averaged:
        assert original["entries"][-1][1].startswith("Mean · ")
    exported = tables()
    text_files = tables("txt")
    assert len(exported) == 4
    browser.click(manage)
    assert browser.js("return document.getElementById('remove-selected').disabled")
    toggle(1, 2, 3)
    browser.key("Escape")
    assert tables() == exported and tables("txt") == text_files

    # Compare against every sample of the sole visible curve, including its finite error bars.
    expected = browser.js(plot + """
        const {x, y, error} = p.traces[3];
        const pad = (lo, hi, f) => [lo - (hi-lo)*f, hi + (hi-lo)*f];
        const edge = sign => Array.from(y, (v, i) => v + sign * (error?.[i] || 0)).filter(Number.isFinite);
        const valid = x.filter((v, i) => Number.isFinite(v) && Number.isFinite(y[i]));
        return {x: pad(Math.min(...valid), Math.max(...valid), .035),
                y: pad(Math.min(...edge(-1)), Math.max(...edge(1)), .05)};
    """)
    browser.click("#reset-zoom")
    assert state()["range"] == expected and expected != original["range"]
    browser.click(manage)
    toggle(4)
    browser.key("Escape")
    browser.click(f"{chart} [data-plot-action=reset]")
    assert state()["range"] == expected
    assert browser.js("return document.getElementById('workspace-action').textContent.includes('No visible samples')")
    browser.click(manage)
    toggle(1, 2, 3, 4)
    browser.key("Escape")
    browser.click(f"{chart} [data-plot-action=reset]")
    assert state() == original

    browser.click(manage)
    toggle(2, 3)
    before = fingerprints(browser, plot)
    remove(2)  # Hidden middle, with another hidden neighbor, on automatic axes.
    browser.key("Escape")
    assert tables() == exported[:1] + exported[2:]
    assert tables("txt") == text_files[:1] + text_files[2:]
    del before[original["entries"][1][0]]
    assert fingerprints(browser, plot) == before
    print(key, "surviving native SHA-256", before)
    browser.option(f"{key}-options", "[data-legend]")
    browser.option(f"{key}-options", "[data-legend]")
    assert state()["range"] == original["range"]

    # Real box zoom, followed by removal from both ends.
    x, y, right, bottom = browser.js(plot + """
        const f = p.frame, r = f.node.getBoundingClientRect();
        return [r.left + f.rect.left + 60, r.top + f.rect.top + 60,
                r.left + f.rect.right - 60, r.top + f.rect.bottom - 60].map(Math.round);
    """)
    browser.pointer([{"type": "pointerMove", "x": x, "y": y},
                     {"type": "pointerDown", "button": 0},
                     {"type": "pointerMove", "x": right, "y": bottom, "duration": 120},
                     {"type": "pointerUp", "button": 0}])
    zoom = state()["range"]
    assert zoom["x"] != original["range"]["x"] and zoom["y"] != original["range"]["y"]
    browser.click(f"{chart} [data-plot-action=pan]")
    browser.pointer([{"type": "pointerMove", "x": x, "y": y},
                     {"type": "pointerDown", "button": 0},
                     {"type": "pointerMove", "x": x + 24, "y": y + 15, "duration": 120},
                     {"type": "pointerUp", "button": 0}])
    panned = state()["range"]
    assert all(panned[axis] != zoom[axis] for axis in ("x", "y"))
    zoom = panned
    browser.click(f"{chart} [data-plot-action=zoom]")
    browser.click(manage)
    toggle(2)
    remove(1)
    remove(2)
    browser.key("Escape")
    assert state()["range"] == zoom
    browser.pointer([{"type": "pointerMove", "x": (x + right) // 2, "y": (y + bottom) // 2}] +
                    [{"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}] * 2)
    assert state()["range"] != zoom and browser.js(plot + "return !p.frame.manual.x && !p.frame.manual.y")
    browser.click(manage)
    remove(1)
    assert browser.js(f"""
        return document.getElementById('remove-selected').disabled &&
            document.activeElement.getAttribute('popovertargetaction') === 'hide' &&
            [...document.querySelectorAll('{tools} button')].every(button => button.disabled);
    """)
    browser.key("Escape")
    if screenshots:
        browser.screenshot(screenshots / f"{key}-empty.png")
    print(f"{key} passed removal, selection, zoom, visibility, explicit fit and CSV membership checks.")


def fingerprints(browser, plot):
    rows = browser.js(plot + """
        return p.traces.map(t => [t.id, [...t.x], [...t.y], t.error && [...t.error]]);
    """)
    return {uid: sha256(json.dumps(values).encode()).hexdigest() for uid, *values in rows}
