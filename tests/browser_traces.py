"""Collected-trace acceptance shared by the bundled and G107 rt4fv runs."""

from zipfile import ZipFile

from browser_smoke import PLOTS_READY, download, wait_for


def verify(browser, url, downloads, *, compatible):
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
        const original = window.fetch;
        window.traceRequests = [];
        window.fetch = (...args) => { traceRequests.push(String(args[0])); return original(...args); };
    """)
    for key in ("spectrum", "light"):
        verify_workspace(browser, downloads, key, averaged=compatible or key == "light")
    assert browser.js("return traceRequests.every(url => url.includes('/exports/'))"), browser.js("return traceRequests")


def verify_workspace(browser, downloads, key, *, averaged):
    chart = f"#{key}-workspace-chart"
    tools = f"#{key}-workspace-tools"
    manage = f"{tools} [popovertarget=trace-manager]"
    plot = f"const p = document.querySelector('{chart}').scientificPlot;"

    def state():
        return browser.js(plot + """
            return {range: p.frame.range, selected: p.selectedTrace, hidden: [...p.hidden],
                    entries: p.traces.map(t => [t.id, t.name, t.color])};
        """)

    def tables():
        with ZipFile(download(browser, downloads, key, "csv")) as bundle:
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
        assert state()["hidden"] == before["hidden"]
        browser.click("#remove-selected")
        assert browser.js("return document.getElementById('trace-manager').matches(':popover-open')")
        uid, _, _ = before["entries"].pop(row - 1)
        remaining = before["entries"]
        after = state()
        assert after["entries"] == remaining and after["hidden"] == [t for t in before["hidden"] if t != uid]
        assert after["selected"] == (remaining[min(row, len(remaining)) - 1][0] if remaining else None)
        assert not remaining or after["range"] == before["range"]
        assert browser.js(plot + """
            const rows = [...document.querySelectorAll('#trace-manager-list li')];
            return rows.length === p.traces.length && rows.every((row, i) => {
                const t = p.traces[i], [radio, checkbox] = row.querySelectorAll('input');
                return radio.value === t.id && radio.checked === (p.selectedTrace === t.id) &&
                    checkbox.checked === !p.hidden.has(t.id);
            }) && p.legend.every(({trace}) => p.traces.includes(trace)) && !p.legendOverflow &&
                p.legend.length === rows.length;
        """)

    browser.click(f"#tab-{key}")
    browser.until(plot + "return p?.traces.length === 4 && p.frame.rect", f"Missing {key} plot")
    assert browser.js("return document.getElementById('reset-zoom').textContent.trim()") == "Set default range"
    original = state()
    assert original["selected"] is None and not original["hidden"]
    if averaged:
        assert original["entries"][-1][1].startswith("Mean · ")
    exported = tables()
    assert len(exported) == 4
    browser.click(manage)
    assert browser.js("return document.getElementById('remove-selected').disabled")
    toggle(1, 2, 3)
    browser.key("Escape")
    assert tables() == exported

    # Compare against every sample of the sole visible curve, including its finite error bars.
    expected = browser.js(plot + """
        const {x, y, error} = p.traces[3];
        const pad = (lo, hi, f) => [lo - (hi-lo)*f, hi + (hi-lo)*f];
        const edge = sign => Array.from(y, (v, i) => v + sign * (error?.[i] || 0)).filter(Number.isFinite);
        return {x: pad(Math.min(...x), Math.max(...x), .035),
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
    remove(2)  # Hidden middle, with another hidden neighbor, on automatic axes.
    browser.key("Escape")
    assert tables() == exported[:1] + exported[2:]
    browser.click(f"{tools} [data-legend]")
    browser.click(f"{tools} [data-legend]")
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
    print(f"{key} passed removal, selection, zoom, visibility, explicit fit and CSV membership checks.")
