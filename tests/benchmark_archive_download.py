"""Loopback benchmark. Use a disposable index and TMPDIR separate from the FITS root."""

import argparse
import gc
from hashlib import sha256
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler
from zipfile import ZipFile

import psutil
from waitress import create_server

from rt4_online import create_app
from rt4_online.archive import select_archive


def measure(app, url, directory, source, band):
    choices, _ = app.extensions["archive"].snapshot()
    ids = [k for k, item in choices.items() if item.location == (source, band)]
    selection = select_archive(choices, ids)
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
    with client.open(url) as page:
        csrf = re.search(r'name="csrf" value="([^"]+)"', page.read().decode())[1]
    form = dict(csrf=csrf, dataset_id=ids)
    with client.open(url + "/download/list", urlencode(form, doseq=True).encode()) as response:
        listing = json.load(response)
    form.update(selection=listing["selection"], observation=[row["id"] for row in listing["observations"]])
    body = urlencode(form, doseq=True).encode()
    gc.collect()
    proc = psutil.Process()
    baseline = proc.memory_info().rss
    peak = disk = 0
    done = Event()

    def sample():
        nonlocal peak, disk
        while not done.is_set():
            peak = max(peak, proc.memory_info().rss - baseline)
            blocks = 0
            for fd in Path("/proc/self/fd").iterdir():
                try:
                    if os.readlink(fd).endswith(" (deleted)"):
                        blocks += fd.stat().st_blocks
                except FileNotFoundError:
                    pass
            disk = max(disk, blocks * 512)
            done.wait(.005)

    monitor = Thread(target=sample, daemon=True)
    monitor.start()
    target = directory / "client.zip"
    start = monotonic()
    try:
        with client.open(url + "/download", body) as response, target.open("wb") as stream:
            stream.write(response.read(1))
            first = monotonic() - start
            while chunk := response.read(256 * 1024):
                stream.write(chunk)
        duration = monotonic() - start
    finally:
        done.set()
        monitor.join()
    with ZipFile(target) as archive:
        for info, member in zip(archive.infolist(), selection.members, strict=True):
            with archive.open(info) as file:
                digest = sha256()
                while chunk := file.read(256 * 1024):
                    digest.update(chunk)
                assert digest.hexdigest() == member.sha256
    print(source, band, dict(count=len(selection.members), size=sum(m.size_bytes for m in selection.members),
                             rest=sorted({m.transition.rest_frequency_hz for m in selection.members}), zip=target.stat().st_size,
                             first=first, total=duration, rss=peak, scratch=disk), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    args = parser.parse_args()
    app = create_app(config=dict(ARCHIVE_ROOT=args.root, ARCHIVE_INDEX=args.index, ARCHIVE_ENABLE_ALL=True))
    server = create_server(app, host="127.0.0.1", port=0)
    Thread(target=server.run, daemon=True).start()
    try:
        with TemporaryDirectory() as work:
            for source, band in (("107.29+5.64", "m_band"), ("108.184+5.519", "m_band"), ("107.29+5.64", "x_band")):
                measure(app, f"http://127.0.0.1:{server.effective_port}/archive", Path(work), source, band)
    finally:
        server.close()
