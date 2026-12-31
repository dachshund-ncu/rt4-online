"""G30.398 interval entry with real Firefox keyboard and pointer events."""

from pathlib import Path

from browser_ssddr_controls import main
from browser_ssddr_followups import ReviewBrowser, instrument


def point(browser, plot, value):
    # Zoom the plot to resolve individual channels with integer pointer pixels.
    return browser.js("""
        const g = rendered[arguments[0]], value = arguments[1];
        const radius = Math.abs(g.data.x[1] - g.data.x[0]) * 12;
        g.setRange(value - radius, value + radius);
        const box = g.canvas.getBoundingClientRect();
        return [Math.round(box.left + (g.left + g.right) / 2),
                Math.round(box.top + (g.top + g.bottom) / 2)];
    """, plot, float(value))


def click_bound(browser, value, plot="primary"):
    x, y = point(browser, plot, value)
    browser.pointer([dict(type="pointerMove", x=x, y=y, origin="viewport"),
                     dict(type="pointerDown", button=0), dict(type="pointerUp", button=0)])


def check(browser, expected, *, plot="primary", waiting=False):
    actual = browser.js("""
        const q = s => document.querySelector(s);
        return {
            fields: [...document.querySelectorAll('.interval-row')].map(row =>
                [...row.querySelectorAll('input')].map(e => e.value === '' ? null : Number(e.value))),
            markers: rendered[arguments[0]].markers.map(m => m.bounds),
            apply: !q('#apply-tool').disabled,
            waiting: !q('#channel-selection-status').hidden
        };
    """, plot)
    markers = [[v for v in pair if v is not None] for pair in expected if pair != [None, None]]
    assert actual == dict(fields=expected, markers=markers, waiting=waiting,
                          apply=bool(expected) and all(None not in pair for pair in expected)), (expected, actual)
    if plot == "primary":
        assert browser.js("return rendered.overview.markers.map(m => m.bounds)") == markers


def drag(browser):
    def method(name):
        browser.js("""
            const select = document.querySelector('#channel-selection-method');
            select.value = arguments[0];
            select.dispatchEvent(new Event('change'));
        """, name)

    method("drag")
    x, y = point(browser, "primary", 500)
    distance = browser.js("return Math.round((rendered.primary.right - rendered.primary.left) * 5.2 / 24)")
    browser.pointer([dict(type="pointerMove", x=x - distance, y=y, origin="viewport"),
                     dict(type="pointerDown", button=0),
                     dict(type="pointerMove", x=x + distance, y=y, duration=100, origin="viewport"),
                     dict(type="pointerUp", button=0)])
    method("click")


def compare_methods(review, action, bounds):
    browser = review.browser
    scan = action.endswith("_scan")
    tool = action.split("_")[0]
    plot = "primary" if scan else "final-plot"
    axis = browser.js("return rendered[arguments[0]].data.x", plot)
    margin = abs(axis[1] - axis[0]) * 0.2
    reference = None
    for method in ("numeric", "graphical", "mixed"):
        browser.click(f'[data-tool="{tool}"]')
        if method == "numeric":
            review.ranges(bounds)
        elif method == "graphical":
            for first, last in bounds:
                click_bound(browser, first - margin, plot)
                click_bound(browser, last + margin, plot)
            browser.click("#edit-bounds")
        else:
            for index, (first, last) in enumerate(bounds):
                if index % 2:
                    review.ranges([(None, last)])
                    click_bound(browser, first - margin, plot)
                else:
                    review.ranges([(first, None)])
                    click_bound(browser, last + margin, plot)
        check(browser, bounds, plot=plot)
        sent = browser.js("return requests.length")
        if method == "mixed":
            browser.js("document.querySelector('.interval-row input').focus()")
            browser.key("\ue007")  # Enter
            review.idle()
        else:
            review.click("#apply-tool")
        result = browser.js("""
            return requests.slice(arguments[0]).filter(r => r.request.action === arguments[1])
                .map(r => [r.request.bounds, r.body.plots]);
        """, sent, action)
        assert len(result) == 1, (action, method, len(result))
        [(submitted, plots)] = result
        assert submitted == bounds, (action, method, submitted, bounds)
        assert plots["comparison" if scan else "calibrated"]["traces"][0]["samples"]
        if reference is None:
            reference = plots
        else:
            assert reference == plots, (action, method)
        if not scan or tool == "edit":
            review.click("#restore-scan" if scan else "#restore-final")
    print(action, "identical bounds and numerical results for all three entry methods")


def exercise(browser, home, downloads, integrated):
    instrument(browser)
    review = ReviewBrowser(browser)
    raw = Path(__file__).resolve().parents[2] / "ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2"
    browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(raw))
    review.idle()
    review.click("#disable-tables")
    browser.click("#open-archive")
    review.wait_scan(0)
    browser.until("return !!window.rendered?.primary?.data", "scan missing")
    browser.click('[data-tool="edit"]')
    browser.click("#edit-bounds")
    browser.click("#add-interval")
    for digit in "321":
        browser.key(digit)
    click_bound(browser, 330)
    check(browser, [[321, 330]])

    # Fill an empty row, then the first missing side of each subsequent row.
    browser.click("#add-interval")
    click_bound(browser, 0.8)
    check(browser, [[321, 330], [1, None]], waiting=True)
    click_bound(browser, 4096.2)
    review.ranges([(None, 450), (500, None)])
    click_bound(browser, 439.8)
    check(browser, [[321, 330], [1, 4096], [440, 450], [500, None]])
    browser.command("WebDriver:SetWindowRect", width=911, height=512)
    check(browser, [[321, 330], [1, 4096], [440, 450], [500, None]])
    drag(browser)
    check(browser, [[321, 330], [1, 4096], [440, 450], [500, None], [495, 505]])
    click_bound(browser, 510.2)
    check(browser, [[321, 330], [1, 4096], [440, 450], [500, 510], [495, 505]])
    browser.command("WebDriver:SetWindowRect", width=1440, height=920)
    click_bound(browser, 620)
    browser.click(".interval-row:last-child button")
    check(browser, [[321, 330], [1, 4096], [440, 450], [500, 510], [495, 505]])
    browser.click("#cancel-intervals")
    check(browser, [])

    # A click outside the editor must be editable and survive cancelling the edit.
    click_bound(browser, 320.8)
    browser.click("#edit-bounds")
    check(browser, [[321, None]], waiting=True)
    last = ".interval-row label:nth-child(2) input"
    browser.command("WebDriver:ElementSendKeys", id=browser.element(last), text="330")
    check(browser, [[321, 330]])
    browser.key("Escape")
    check(browser, [[321, None]], waiting=True)
    click_bound(browser, 330.2)
    check(browser, [[321, 330]])
    print(home.name, "verified row order, resizing, drag, removal, cancellation and pending clicks")

    browser.click('[data-tool="fit"]')
    click_bound(browser, 320.8)
    browser.click(".menubar details:nth-of-type(2) summary")
    browser.click("#menu-fit-settings")
    check(browser, [[321, None]], waiting=True)
    click_bound(browser, 330.2)
    check(browser, [[321, 330]])

    compare_methods(review, "edit_scan", [[321, 330]])
    compare_methods(review, "fit_scan", [[120, 670], [2850, 3720]])
    review.click("#accept")
    review.click("#summary-tab")
    browser.until("return !!rendered['final-plot']?.data", "final spectrum missing")
    axis = browser.js("return rendered['final-plot'].data.x")
    # Cancel edits in the retained final fit without losing a pre-existing pair.
    browser.click('[data-tool="fit"]')
    review.ranges([(axis[100], axis[470])])
    browser.click("#close-intervals")
    browser.click("#edit-bounds")
    review.ranges([(None, axis[-1])])
    click_bound(browser, axis[0], "final-plot")
    check(browser, [[axis[100], axis[470]], [axis[0], axis[-1]]], plot="final-plot")
    browser.key("Escape")
    check(browser, [[axis[100], axis[470]]], plot="final-plot")
    browser.click("#edit-bounds")
    browser.click(".interval-row button")
    browser.click("#close-intervals")
    compare_methods(review, "edit_final", [[axis[590], axis[610]]])
    compare_methods(review, "fit_final", [[axis[100], axis[470]], [axis[1450], axis[1810]]])


if __name__ == "__main__":
    main(exercise)
