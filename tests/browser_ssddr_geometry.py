"""Exercise compact editing and replay the RT4-058 scan and summary states in Firefox."""

from pathlib import Path

from browser_ssddr_controls import main
from browser_ssddr_followups import ReviewBrowser, instrument
from browser_ssddr_review import dismiss_calibration_download


def resize(browser, width, height):
    dx, dy = browser.js("return [outerWidth - innerWidth, outerHeight - innerHeight]")
    browser.command("WebDriver:SetWindowRect", width=width + dx, height=height + dy)
    browser.until("""
        return innerWidth === %d && innerHeight === %d && [...document.querySelectorAll('canvas')]
            .filter(c => c.clientWidth).every(c => c.width === Math.round(c.clientWidth * devicePixelRatio) &&
                c.height === Math.round(c.clientHeight * devicePixelRatio));
    """ % (width, height), "canvas backing stores did not follow the viewport")


def check(browser, state):
    row = browser.js("""
        const panel = document.querySelector('.reduction-sidebar');
        const plots = document.querySelector('.desktop-plots').getBoundingClientRect();
        const support = document.querySelector('#baseline-support'), box = support.getBoundingClientRect();
        const controls = [...panel.querySelectorAll('button, input, select')].filter(e => e.offsetWidth);
        const overflow = controls.filter(e => e.scrollWidth > e.clientWidth + 1 ||
            e.scrollHeight > e.clientHeight + 1 || e.getBoundingClientRect().right > innerWidth);
        // A scrolled control can lie behind the pinned decision buttons.
        const clipped = e => {
            const box = e.getBoundingClientRect(), port = e.closest('.sidebar-tools')?.getBoundingClientRect();
            return port ? {left: box.left, right: box.right, top: Math.max(port.top, box.top),
                bottom: Math.min(port.bottom, box.bottom)} : box;
        };
        const overlap = controls.some((e, i) => controls.slice(i + 1).some(f => {
            const a = clipped(e), b = clipped(f);
            return Math.min(a.right, b.right) > Math.max(a.left, b.left) + 1 &&
                   Math.min(a.bottom, b.bottom) > Math.max(a.top, b.top) + 1;
        }));
        const editor = document.querySelector('#interval-editor');
        return {overlap, panel: panel.getBoundingClientRect().width, x: plots.x, width: plots.width,
            page: document.documentElement.scrollWidth, viewport: document.documentElement.clientWidth,
            overflow: overflow.map(e => e.id || e.innerText), editor: editor.scrollWidth - editor.clientWidth,
            support: support.hidden ? "" : support.innerText, visible: box.height > 0 && box.top >= 0 && box.bottom <= innerHeight &&
                support.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2))};
    """)
    assert row["page"] == row["viewport"] and not row["overflow"] and row["editor"] <= 1, (state, row)
    assert not row["overlap"], (state, row)
    assert row["panel"] == 240 and abs(row["x"] - 265) <= 1, (state, row)
    assert row["width"] >= row["viewport"] - 283, (state, row)
    if state in ("fit", "accept", "discard", "remove", "threshold"):
        assert "Review extrapolation" in row["support"] and "1422/4096" in row["support"], row
    if "Review extrapolation" in row["support"]:
        assert row["visible"], (state, row)
    return row["x"]


def compact(browser, review, integrated):
    before = review.state()["revision"]
    browser.click('[data-tool="fit"]')
    review.ranges([(1, 100), (3900, 4096)])
    browser.js("""
        const inputs = document.querySelectorAll('.interval-row input');
        window.bound = inputs[3];
        bound.focus();
    """)
    browser.key("Left")
    browser.key("\ue004")  # Tab
    assert browser.js("return document.activeElement.matches('.interval-row button')")
    browser.js("bound.focus()")
    for width, height in ((1366, 768), (1093, 614), (911, 512), (960, 500), (640, 400), (500, 820)):
        # In the pilot the embedded SSDDR receives only part of the outer height.
        browser.command("WebDriver:SetWindowRect", width=width, height=height)
        browser.until("""
            const c = document.querySelector('#primary'), r = c.getBoundingClientRect();
            const top = Math.max(0, r.top), bottom = Math.min(innerHeight, r.bottom);
            return bottom - top > 45 && document.elementFromPoint(r.x + r.width / 2, (top + bottom) / 2) === c &&
                c.width === Math.round(c.clientWidth * devicePixelRatio);
        """, "no visible spectrum")
        assert browser.js("""
            const q = s => document.querySelector(s), box = s => q(s).getBoundingClientRect();
            const primary = box('#primary'), editor = box('#interval-editor');
            const fields = [...document.querySelectorAll('.interval-row input')];
            const decisions = ['#accept', '#discard', '#reject'].every(s => {
                const b = box(s);
                return q(s).contains(document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2));
            });
            return document.activeElement === bound && fields.map(e => e.value).join() === '1,100,3900,4096' &&
                rendered.primary.markers.flatMap(m => m.bounds).join() === '1,100,3900,4096' &&
                document.documentElement.scrollWidth === document.documentElement.clientWidth &&
                (innerWidth <= 590 || (editor.right <= primary.left && box('.reduction-sidebar').width === 240)) &&
                (innerHeight < 425 || innerWidth <= 590 || decisions);
        """), (integrated, width, height)
    browser.command("WebDriver:SetWindowRect", width=1366, height=820)
    browser.key("Escape")
    assert browser.js("return document.querySelector('#interval-editor').hidden && !rendered.primary.markers.length")
    assert review.state()["revision"] == before
    browser.click('[data-tool="edit"]')
    review.ranges([(1, 4096), (50, 60)])
    browser.click(".interval-row:first-child button")
    assert browser.js("return rendered.primary.markers.flatMap(m => m.bounds).join() === '50,60'")
    browser.js("document.querySelector('.interval-row input').focus()")
    browser.key("\ue007")  # Enter
    review.idle()
    assert review.reply("edit_scan")["state"]["revision"] > before
    review.click("#restore-scan")
    browser.click('[data-tool="fit"]')
    print("Compact bounds, focus, cancellation and removal verified", integrated)


def exercise(browser, home, downloads, integrated):
    instrument(browser)
    review = ReviewBrowser(browser)
    raw = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2"
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(raw))
    browser.until("return document.querySelectorAll('#archive-rows tr').length === 1", "missing RAW")
    review.idle()
    browser.click("#open-archive")
    review.wait_scan(0)
    review.idle()
    compact(browser, review, integrated)
    if integrated:
        return
    positions = {2560: [], 1366: []}

    def record(state):
        for width, height in ((2560, 1440), (1366, 768)):
            resize(browser, width, height)
            positions[width].append(check(browser, state))
            if state == "selection":
                assert browser.js("""
                    return [rendered.primary, rendered.overview].every(plot =>
                        plot.markers.some(m => m.tool === 'edit' && m.bounds[0] === 321 && m.bounds[1] === 330));
                """)

    record("open")
    for mode in ("on-off", "auto"):
        browser.js("""
            window.confirm = () => true;
            const mode = document.querySelector('#advanced-mode');
            mode.value = arguments[0];
            mode.dispatchEvent(new Event('change'));
        """, mode)
        review.idle()
        review.wait_scan(0)
        record(mode)
    review.click("#next-pair")
    record("next")
    review.click("#previous-pair")
    browser.js("document.querySelector('#tsys-limit').value = 1")
    review.click("#tsys-apply")
    record("tsys")
    review.click("#tsys-auto")
    browser.click('[data-tool="edit"]')
    review.ranges([(321, 330)])
    record("selection")
    review.click("#apply-tool")
    record("edit")
    browser.click('[data-tool="fit"]')
    review.ranges([(120, 670), (2850, 3720)])
    browser.js("document.querySelector('#degree').value = 10")
    review.click("#apply-tool")
    record("fit")
    for action in ("accept", "discard"):
        review.click("#" + action)
        record(action)
    review.select_pair(0)
    review.wait_scan(0)
    review.click("#reject")
    record("remove")
    browser.key("i")
    browser.click("#amplitude")
    record("threshold")
    review.click("#apply-threshold")
    record("classified")
    if browser.js("return document.querySelector('#summary-panel').hidden"):
        if browser.js("return document.querySelector('#summary-tab').disabled"):
            review.click("#accept")
        review.click("#summary-tab")
    dismiss_calibration_download(browser)
    record("summary")
    browser.click("#manual-factor")
    browser.js("document.querySelector('#factor').value = 2")
    review.click("#calibration-form button[type=submit]")
    record("manual")
    review.click("#confirm")
    review.wait_scan(0, "RHC")
    record("rhc")
    for width, xs in positions.items():
        assert len(xs) == 16 and max(xs) - min(xs) <= 1, (width, xs)
    browser.js("""
        for (const id of ['observation', 'baseline-support', 'tsys-status', 'status', 'accept']) {
            const extra = document.createElement('span');
            extra.textContent = 'X'.repeat(240);
            document.getElementById(id).append(extra);
        }
    """)
    for width, height in ((1920, 1080), (1280, 720), (960, 1080)):
        resize(browser, width, height)
        check(browser, "long identifiers")
    print("Verified 16 states at both widths, visible extrapolation and long labels")


if __name__ == "__main__":
    main(exercise)
