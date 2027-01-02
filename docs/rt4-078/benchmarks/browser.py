"""Time the real catalogue handlers offline. No HTTP listener or private output."""

import resource
import shutil
import socket

from browser_smoke import Browser, free_port, process, wait_for
from cases import latency
from rt4_online import create_app
from zip_baseline import ROOT


SCRIPT = """
const search = document.querySelector('#archive-search');
function query(value) {
    search.value = value;
    search.dispatchEvent(new Event('input'));
}
function batch(fn) {
    const samples = [];
    for (let i=0; i<10; i++) {
        const start = performance.now();
        for (let j=0; j<20; j++) fn(j);
        samples.push((performance.now()-start)/20000);
    }
    return samples;
}
query('cepa');
if (document.querySelector('#source-details').hidden) throw Error('missing source');
const searches = batch(i => query(i % 2 ? 'cepa' : ''));
query('');
const filters = JSON.parse(document.querySelector('#archive-filters').textContent);
const group = Array.from(document.querySelectorAll('[data-id]')).find(n => filters[n.dataset.id]);
if (!group) return [searches, []];
query(JSON.parse(group.dataset.terms)[0]);
const check = document.querySelector('#archive-aliases input');
const text = () => document.querySelector('#selection-count').textContent;
const before = text();
check.click();
if (before === text()) throw Error('filter did not change membership');
check.click();
const times = batch(() => check.click());
if (before !== text()) throw Error('filter did not restore membership');
return [searches, times];
"""


def measure(work, tree, index):
    try:
        port = free_port()
    except PermissionError:
        return dict(case="browser", skipped="loopback unavailable")
    app = create_app(config=dict(ARCHIVE_ROOT=tree, ARCHIVE_INDEX=index, ARCHIVE_ENABLE_ALL=True))
    page = app.test_client().get("/archive")
    assert page.status_code == 200
    # Keep a local HTML snapshot and packaged assets inside the disposable directory.
    html = work / "catalogue.html"
    html.write_text(page.text.replace('="/static/', '="static/'))
    shutil.copytree(ROOT / "src/rt4_online/static", work / "static")
    profile = work / "firefox"
    profile.mkdir()
    (profile / "user.js").write_text(f"""
user_pref("marionette.port", {port});
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 1);
user_pref("network.trr.mode", 5);
""")

    def connect():
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=0.5)
        except OSError:
            return None

    with process(["firefox", "--headless", "--no-remote", "--profile", str(profile),
                  "--marionette", "about:blank"], work / "browser.log", work):
        with wait_for(connect, "Firefox startup") as channel:
            channel.settimeout(60)
            browser = Browser(channel)
            browser.command("WebDriver:Navigate", url=html.as_uri())
            browser.until("return !!document.querySelector('#archive-form [name=dataset_id]').value", "catalogue")
            search, filtered = browser.js(SCRIPT)
            browser.command("WebDriver:DeleteSession")
    return dict(case="browser", search=latency(search), alias=latency(filtered) if filtered else None,
                peak_child_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                index_bytes=index.stat().st_size)
