"""Exercise the manual UI and run the offline frozen and Desktop controls."""

import json
from pathlib import Path
import subprocess
import sys
import tomllib

from astropy.io import fits
import numpy as np

from browser_smoke import wait_for


def frozen_regression(root, astronomy, archive, capture, reference, compare):
    from ncu_salsa_rt4 import initialize_astronomy
    from rt4_simple_fits_viewer.ssddr.archive import prepare_archive
    from rt4_simple_fits_viewer.ssddr.review import PolarizationCache, pairs_metadata, worker_output
    from rt4_simple_fits_viewer.ssddr.workspace import Fit, PairDecision, Workspace

    initialize_astronomy(iers_a=astronomy / "finals2000A.all", iers_b=astronomy / "eopc04.1962-now",
                         ut1_iers_b=astronomy / "bundled-eopc04.1962-now", leap_seconds=astronomy / "Leap_Second.dat",
                         de430=astronomy / "de430.bsp")
    _, prepared = prepare_archive(archive)
    metadata = dict(bbcs=[dict(slot=3), dict(slot=2)], pairs=pairs_metadata(prepared), compatible=[[3, 2]])
    workspace = Workspace.create(metadata, (3, 2))
    expected = json.loads(capture.read_bytes())["effective"]
    for pol, settings in expected.items():
        row = workspace.polarizations[pol]
        row.order = settings["acceptance_order_zero_based"]
        row.confirmed = row.summary = True
        for i, decision in enumerate(settings["scans"]):
            info = decision["baseline"]
            fit = Fit(info["order"], tuple(map(tuple, info["bounds"])), info["edge_fraction"]) if info else None
            edits = (tuple(map(tuple, decision["rfi"])),) if decision["rfi"] else ()
            row.decisions[i] = PairDecision("accepted" if i in row.order else "rejected", fit, edits)
        axis = prepared.bbc(row.bbc).grid.velocity_kms
        final = settings["final"]
        baseline = final["baseline"]
        row.final = (tuple((axis[first], axis[last]) for first, last in final["rfi"]),
                     Fit(baseline["order"], tuple((axis[first], axis[last - 1]) for first, last in baseline["bounds"]),
                         baseline["edge_fraction"]))
        row.factor = final["coefficient"]
    directory = root / "frozen"
    directory.mkdir()
    worker_output(directory, prepared, workspace, {pol: PolarizationCache() for pol in expected},
                  "export", None, None, "Online 0.2.0")
    compare(directory / "reduced.fits", reference)
    print("Frozen 2017-03-18 g111p25 numerical regression passed")


def exercise_review(browser, url, archive, bad_archive, downloads, *, observing_mode, screenshots):
    browser.command("WebDriver:Navigate", url=url)
    browser.js("""
        window.workspaceReplies = [];
        const realFetch = window.fetch;
        window.fetch = async (...args) => {
            const response = await realFetch(...args);
            const sent = args[1]?.body;
            window.workspaceReplies.push({url: args[0], request: typeof sent === 'string' ? JSON.parse(sent) : null,
                body: await response.clone().json().catch(() => null)});
            return response;
        };
    """)

    def snapshot(name):
        if screenshots is not None:
            browser.screenshot(screenshots / f"web-{observing_mode}-{name}.png")

    def upload(path):
        browser.command("WebDriver:ElementSendKeys", id=browser.element("#archive"), text=str(path))
        browser.js("""
            const select = document.querySelector('#observing-mode');
            select.value = arguments[0];
            select.dispatchEvent(new Event('change', {bubbles: true}));
        """, observing_mode)
        if path == archive:
            snapshot("workspace")
        browser.click("#open-archive")
        wait_for(lambda: browser.js("return !document.querySelector('#open-archive').disabled"), "upload never finished", timeout=195)

    def update(selector):
        begin = browser.js("return window.workspaceReplies.length")
        browser.click(selector)
        wait_for(lambda: browser.js("return window.workspaceReplies.length > arguments[0] && !document.querySelector('#open-archive').disabled", begin),
                 f"{selector} did not finish", timeout=35)
        message = browser.js("return document.querySelector('#status').dataset.kind === 'error' && document.querySelector('#status').textContent")
        assert not message, message

    def open_advanced(selector):
        browser.click(".menubar details:nth-of-type(2) summary")
        browser.click(selector)

    def view(plot="#primary"):
        browser.until(f"return !document.querySelector('{plot}').closest('section').hidden", f"plot {plot} not visible")

    def set_input(selector, value):
        browser.js("""
            const input = document.querySelector(arguments[0]);
            input.value = arguments[1];
            input.dispatchEvent(new Event('input', {bubbles: true}));
        """, selector, str(value))

    def choose_bbc(slot):
        browser.js("""
            const select = document.querySelector('#bbc');
            select.value = String(arguments[0]);
            select.dispatchEvent(new Event('change', {bubbles: true}));
        """, slot)
        browser.until(f"return document.querySelector('#bbc').value === '{slot}' && !document.querySelector('#bbc').disabled",
                      "BBC override did not complete")
        view()

    def interval(index, first, last):
        set_input(f".interval-row:nth-child({index}) label:first-child input", first)
        set_input(f".interval-row:nth-child({index}) label:nth-child(2) input", last)

    def add_interval(index, first, last):
        browser.click("#add-interval")
        interval(index, first, last)

    def select_pair(number):
        browser.click("#scan-count")
        browser.click(f"#pair-list button:nth-child({number})")
        view()

    def fit_scan(drag=False):
        browser.click('[data-tool="fit"]')
        if drag:
            x, y = browser.js("""
                const chart = document.querySelector('#primary');
                chart.scrollIntoView({block: 'center'});
                const r = chart.getBoundingClientRect();
                return [Math.round(r.left + 76), Math.round(r.top + 55)];
            """)
            browser.pointer([dict(type="pointerMove", x=x, y=y, origin="viewport", duration=0),
                             dict(type="pointerDown", button=0),
                             dict(type="pointerMove", x=x + 64, y=y, origin="viewport", duration=160),
                             dict(type="pointerUp", button=0)])
            assert browser.js("return document.querySelectorAll('.interval-row').length") == 1
            browser.click("#edit-bounds")
            interval(1, 100, 650)
        else:
            browser.click("#edit-bounds")
            add_interval(1, 100, 650)
        add_interval(2, 2800, 3700)
        set_input("#degree", 1)
        if drag:
            snapshot("selection")
        update("#apply-tool")
        assert "Current residual" in browser.js("return document.querySelector('#stack-panel .legend').textContent")

    def running_stack(active_pair, membership, revision):
        return wait_for(lambda: browser.js("""
            const [pair, membership, revision] = arguments;
            const active = document.querySelector('#pair-list [aria-current="true"]');
            const panels = ['#primary', '#stack-plot'].map(selector => document.querySelector(selector));
            if (active?.dataset.pair !== pair || panels.some(canvas => !canvas.getClientRects().length)) return null;
            const reply = [...window.workspaceReplies].reverse().find(entry => entry.request?.pair === pair &&
                entry.request.pol === 'LHC' && entry.body?.plots?.stack &&
                entry.body.state.revision >= revision &&
                JSON.stringify(entry.body.state.polarizations.LHC.order) === JSON.stringify(membership));
            return reply?.body ?? null;
        """, active_pair, membership, revision), "the active pair and its updated running stack were not visible together")

    def download_fits():
        path = downloads / browser.js("return document.querySelector('#exported-name').value")
        browser.click("#download")
        return wait_for(lambda: path if path.is_file() and path.stat().st_size and not list(downloads.glob("*.part")) else None,
                        "Firefox did not download the FITS")

    upload(bad_archive)
    assert "RAW archive is invalid" in browser.js("return document.querySelector('#status').textContent")
    upload(archive)
    view(); view("#overview")
    snapshot("scan")
    assert browser.js("return document.querySelector('#bbc').value") == "3"
    assert browser.js("return document.querySelector('#summary-tab').disabled")
    assert browser.js("return document.querySelector('[data-stage=RHC]').hidden")
    assert "Baseline" in browser.js("return document.querySelector('#primary-panel .legend').textContent")
    browser.js("document.querySelector('[data-tool=pan]').click()")
    full = browser.js("return document.querySelector('#primary').toDataURL()")
    zoomed = browser.js("""
        const canvas = document.querySelector('#primary');
        canvas.scrollIntoView({block: 'center'});
        const r = canvas.getBoundingClientRect();
        canvas.dispatchEvent(new WheelEvent('wheel', {clientX: r.left + r.width / 2,
            clientY: r.top + r.height / 2, deltaY: -140, cancelable: true}));
        return canvas.toDataURL();
    """)
    assert full != zoomed
    x, y = browser.js("""
        const r = document.querySelector('#primary').getBoundingClientRect();
        return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
    """)
    browser.pointer([dict(type="pointerMove", x=x, y=y, origin="viewport", duration=0),
                     dict(type="pointerDown", button=0),
                     dict(type="pointerMove", x=x + 30, y=y, origin="viewport", duration=120),
                     dict(type="pointerUp", button=0)])
    assert browser.js("return document.querySelector('#primary').toDataURL()") != zoomed
    browser.js("document.querySelector('#reset-view').click()")
    fit_scan(drag=True)
    browser.click('[data-tool="edit"]')
    browser.click("#edit-bounds")
    add_interval(1, 1200, 1205)
    update("#apply-tool")
    update("#accept")
    view(); snapshot("stack")
    open_advanced("#menu-scans")
    scans = wait_for(lambda: next(iter(downloads.glob("*_scans.json")), None),
                     "Firefox did not download scan JSON")
    wait_for(lambda: scans.stat().st_size and not list(downloads.glob("*.part")), "scan JSON did not finish")
    recorded_scans = json.loads(scans.read_bytes())
    assert len(recorded_scans) == browser.js(
        "return [...window.workspaceReplies].reverse().find(e => e.body?.state).body.state.pairs.length")
    assert set(recorded_scans[0]) == {"BBC_1", "BBC_2", "BBC_3", "BBC_4"}
    update("#summary-tab")
    view("#final-plot"); snapshot("summary")
    assert "Stack summary" in browser.js("return document.querySelector('#work-title').textContent")
    browser.click("#pairs-tab"); view()
    select_pair(1)
    update("#reject")
    assert browser.js("return document.querySelector('#summary-tab').disabled")
    update("#accept")
    update("#summary-tab")
    axis = browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.plots?.final).body.plots.final.x")
    divisor = 4096 // len(axis)
    browser.click('[data-tool="fit"]')
    browser.click("#edit-bounds")
    set_input("#degree", 1)
    add_interval(1, axis[100 // divisor], axis[650 // divisor - 1])
    add_interval(2, axis[2800 // divisor], axis[3700 // divisor - 1])
    update("#apply-tool")
    for label in ("Samples used in last fit", "Last fitted polynomial"):
        assert browser.js("""
            const button = [...document.querySelectorAll('#final-panel .legend button')].find(item => item.textContent === arguments[0]);
            if (!button || button.getAttribute('aria-pressed') !== 'false') return false;
            button.click();
            const shown = button.getAttribute('aria-pressed') === 'true';
            button.click();
            return shown;
        """, label)
    open_advanced("#menu-tables")
    for member in ("lhc", "rhc"):
        table = downloads.parent / f"{member}.txt"
        table.write_text("7000 1.75\n9000 1.75\n", encoding="ascii")
        browser.command("WebDriver:ElementSendKeys", id=browser.element(f'#tables-form input[name="{member}"]'),
                        text=str(table))
    browser.click('#tables-form button[type="submit"]')
    browser.until("return !document.querySelector('#tables-dialog').open", "calibration tables did not load")
    rest_mhz = browser.js("""
        const state = [...window.workspaceReplies].reverse().find(e => e.body?.state).body.state;
        return state.bbcs.find(bbc => bbc.slot === state.polarizations.LHC.bbc).rest_mhz;
    """)
    if 5900 < rest_mhz < 7000:
        update("#use-tables")
        assert "1.75 Jy/K · CALTAB_M" in browser.js("return document.querySelector('#calibration-status').textContent")
    else:
        assert browser.js("return document.querySelector('#use-tables').disabled")
    browser.click("#manual-factor")
    set_input("#factor", 1.15)
    update("#calibration-form button[type=submit]")
    snapshot("calibrated")
    update("#confirm")
    assert browser.js("return document.querySelector('#bbc').value") == "4"
    if browser.js("return document.querySelector('#bbc').value") != "2":
        choose_bbc(2)
    select_pair(2)
    fit_scan()
    update("#accept")
    update("#summary-tab")
    browser.click("#manual-factor")
    set_input("#factor", 1.35)
    update("#calibration-form button[type=submit]")
    update("#confirm")
    view("#combined-plot")
    update("#export")
    exported_state = browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.download).body.state")
    prior = browser.js("return document.querySelector('#download').href")
    result = download_fits().rename(downloads / "initial-reduced.fits")
    snapshot("final")

    first, second = [pair["id"] for pair in exported_state["pairs"][:2]]
    upload_count = browser.js("return window.workspaceReplies.filter(e => e.url.endsWith('/review')).length")
    browser.click('[data-stage="LHC"]')
    select_pair(1)
    initial = running_stack(first, [first], exported_state["revision"])["plots"]["stack"]["traces"][0]["samples"]
    select_pair(2)
    fit_scan()
    update("#accept")
    select_pair(2)
    added = running_stack(second, [first, second], exported_state["revision"] + 1)
    second_residual = next(trace["samples"] for trace in added["plots"]["pair"]["traces"]
                           if trace["name"] == "Corrected residual")
    two_pairs = added["plots"]["stack"]["traces"][0]["samples"]
    np.testing.assert_array_equal(two_pairs, np.mean([initial, second_residual], axis=0))

    select_pair(1)
    before_reject = running_stack(first, [first, second], added["state"]["revision"])
    before_plot = browser.js("return document.querySelector('#stack-plot').toDataURL()")
    update("#reject")
    revised = running_stack(first, [second], added["state"]["revision"] + 1)
    np.testing.assert_array_equal(revised["plots"]["stack"]["traces"][0]["samples"], second_residual)
    assert revised["plots"]["pair"] == before_reject["plots"]["pair"]
    assert browser.js("return document.querySelector('#stack-plot').toDataURL()") != before_plot
    revised_state = revised["state"]
    assert revised_state["id"] == exported_state["id"]
    assert revised_state["polarizations"]["RHC"] == exported_state["polarizations"]["RHC"]
    left = revised_state["polarizations"]["LHC"]
    assert left["decisions"][first] == dict(exported_state["polarizations"]["LHC"]["decisions"][first], status="rejected")
    assert left["bbc"] == 3 and left["factor"] == 1.15
    assert not left["summary"] and not left["confirmed"] and not left["final"]
    browser.js("fetch(arguments[0]).then(response => window.expiredStatus = response.status)", prior)
    browser.until("return window.expiredStatus === 404", "the earlier FITS remained downloadable after the pair revision")

    update("#summary-tab")
    assert "1.15 Jy/K" in browser.js("return document.querySelector('#calibration-status').textContent")
    update("#confirm")
    view("#combined-plot")
    update("#export")
    current = browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.download).body")
    current_url = browser.js("return document.querySelector('#download').href")
    assert current["state"]["id"] == exported_state["id"]
    assert current["state"]["polarizations"]["RHC"] == exported_state["polarizations"]["RHC"]
    assert current_url != prior
    assert browser.js("return window.workspaceReplies.filter(e => e.url.endsWith('/review')).length") == upload_count
    with fits.open(result) as original, fits.open(download_fits()) as updated:
        assert not np.array_equal(original[1].data["Pol 1"], updated[1].data["Pol 1"])
        np.testing.assert_array_equal(original[1].data["Pol 2"], updated[1].data["Pol 2"])

    browser.click('[data-stage="RHC"]')
    browser.click("#summary-tab"); view("#final-plot")
    browser.click("#manual-factor")
    set_input("#factor", 1.4)
    update("#calibration-form button[type=submit]")
    browser.js("window.expiredStatus = null; fetch(arguments[0]).then(response => window.expiredStatus = response.status)", current_url)
    browser.until("return window.expiredStatus === 404", "superseded FITS remained downloadable")
    assert browser.js("return [...window.workspaceReplies].reverse().find(e => e.body?.state).body.state.polarizations.LHC.confirmed")
    print("Firefox verified joint pair and running-stack review, in-session revision and re-export, and stale FITS refusal")
    return result, exported_state


DESKTOP = '''
from pathlib import Path
from sys import argv, stdin
from importlib.metadata import version
import json
from ncu_salsa_rt4 import initialize_astronomy
from simpleSingleDishDataReductor.data.programmatic import PolarizationPlan, load_session, prepare_reduction
from simpleSingleDishDataReductor.data.review import BaselineSettings, FinalProposal, ScanProposal
root, target, archive = map(Path, argv[1:4])
state = json.load(stdin)
initialize_astronomy(iers_a=root / "finals2000A.all", iers_b=root / "eopc04.1962-now",
                     ut1_iers_b=root / "bundled-eopc04.1962-now", leap_seconds=root / "Leap_Second.dat",
                     de430=root / "de430.bsp")
settings = state["polarizations"]
bbcs = tuple(settings[pol]["bbc"] for pol in ("LHC", "RHC"))
assert bbcs == (3, 2)
session = load_session(archive, state["observing_mode"] == "on-off", False, bbcs)
desktop_pairs = session.prepared_observation.pairs
count = len(desktop_pairs)
pair_ids = [pair["id"] for pair in state["pairs"]]
assert len(set(pair_ids)) == len(pair_ids) == count
for web_pair, desktop_pair in zip(state["pairs"], desktop_pairs, strict=True):
    assert web_pair["number"] == desktop_pair.index + 1
    assert web_pair["members"] == [dict(name=member.filename, utc=member.utc) for member in desktop_pair.members]
print("Desktop and browser prepared the same ordered RAW scan pairs")
plans = []
for pol, pair_index, factor in (("LHC", 0, 1.15), ("RHC", 1, 1.35)):
    row = settings[pol]
    key = pair_ids[pair_index]
    assert row["order"] == [key] and row["confirmed"] and row["factor"] == factor
    current = row["decisions"][key]
    recorded_scan = current["fit"]
    assert recorded_scan["bounds"] == [[100, 650], [2800, 3700]]
    assert current["edits"] == ([[[1200, 1205]]] if pol == "LHC" else [])
    scan = BaselineSettings(recorded_scan["degree"], tuple(map(tuple, recorded_scan["bounds"])), recorded_scan["edge"])
    edits = tuple(tuple(bounds) for group in current["edits"] for bounds in group)
    scans = tuple(ScanProposal(i == pair_index, scan if i == pair_index else None, edits if i == pair_index else ())
                  for i in range(count))
    final = None
    if pol == "LHC":
        [step] = row["final"]
        assert step["kind"] == "fit"
        bounds = tuple((first, last + 1) for first, last in session.convertVelsToChannels(row["bbc"] - 1, step["bounds"]))
        divisor = 1 if state["observing_mode"] == "on-off" else 2
        assert bounds == ((100 // divisor, 650 // divisor), (2800 // divisor, 3700 // divisor)), (step, bounds)
        final = BaselineSettings(step["degree"], bounds, step["edge"])
    else:
        assert not row["final"]
    plans.append(PolarizationPlan(scans, FinalProposal(final, coefficient=factor)))
prepare_reduction(session, plans)
session.clearStack("RHC", export=True, destination=target, overwrite=False)
print("Desktop build", version("simpleSingleDishDataReductor"))
'''


def desktop_reference(root, astronomy, desktop, desktop_python, archive, settings, *, source=None, salsa=None):
    import os

    interpreter = desktop_python or desktop / ".venv/bin/python"
    if not interpreter.exists():
        return None
    locations = subprocess.check_output([interpreter, "-c", "import platformdirs; print(platformdirs.__path__[0])"], text=True)
    package = Path(locations.strip())
    isolated = root / "desktop-python"
    isolated.mkdir()
    (isolated / "platformdirs").symlink_to(package, target_is_directory=True)
    source = source.resolve() if source else desktop
    project = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    distribution = isolated / f"simplesingledishdatareductor-{project['version']}.dist-info"
    distribution.mkdir()
    (distribution / "METADATA").write_text(f"Name: {project['name']}\nVersion: {project['version']}\n", encoding="utf-8")
    target = root / "independent-desktop.fits"
    pythonpath = [source / "src", isolated] + ([salsa.resolve()] if salsa else [])
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, pythonpath)), PYTHONDONTWRITEBYTECODE="1",
               XDG_DATA_HOME=str(root / "desktop-data"))
    subprocess.run([sys.executable, "-c", DESKTOP, str(astronomy), str(target), str(archive)],
                   input=json.dumps(settings), text=True, cwd=root, env=env, check=True)
    return target
