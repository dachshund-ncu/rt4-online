"""Loopback benchmark. Use a disposable index and TMPDIR separate from the FITS root."""

import argparse
import gc
from hashlib import sha256
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
import subprocess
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


def check_desktop(archive, desktop, files, flags):
    with TemporaryDirectory() as work:
        archive.extractall(work)
        result = subprocess.run([Path(desktop).resolve(), *files], cwd=work, capture_output=True, text=True)
        expected = [Path(f).name for f in files if Path(f).name not in flags]
        if expected:
            assert result.returncode == 0, result.stderr[:500]
            assert sorted(Path(line).name for line in result.stdout.splitlines()) == sorted(expected)
        else:
            assert result.returncode == 1 and "All selected observations are flagged" in result.stderr


def measure(app, url, directory, source, band, desktop):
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
    excluded = set()
    for part in selection.datasets:
        if part.flag_file:
            lines = part.flag_file.verified_bytes().decode().split("\n")
            names = {line.removesuffix("\r").split("/")[-1] for line in lines}
            excluded.update(m.path for m in part.members if m.filename in names)
    with ZipFile(target) as archive:
        sidecar = f"{source}/{band}/flagged_obs.dat"
        assert len(set(archive.namelist())) == len(archive.namelist())
        files = [n for n in archive.namelist() if n != sidecar]
        flags = []
        for info, member in zip(files, selection.members, strict=True):
            assert info.split("/") == [source, band, Path(info).name]
            if member.path in excluded:
                flags.append(Path(info).name)
            with archive.open(info) as file:
                digest = sha256()
                while chunk := file.read(256 * 1024):
                    digest.update(chunk)
                assert digest.hexdigest() == member.sha256
        if flags:
            assert archive.read(sidecar) == "".join(f"{name}\n" for name in flags).encode()
        else:
            assert sidecar not in archive.namelist()
        if desktop:
            check_desktop(archive, desktop, files, set(flags))
    print(source, band, dict(flags=len(flags), desktop=bool(desktop), count=len(selection.members), size=sum(m.size_bytes for m in selection.members),
                             rest=sorted({m.transition.rest_frequency_hz for m in selection.members}), zip=target.stat().st_size,
                             first=first, total=duration, rss=peak, scratch=disk), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--desktop", type=Path, help="Compiled Desktop verification executable")
    args = parser.parse_args()
    app = create_app(config=dict(ARCHIVE_ROOT=args.root, ARCHIVE_INDEX=args.index, ARCHIVE_ENABLE_ALL=True))
    server = create_server(app, host="127.0.0.1", port=0)
    Thread(target=server.run, daemon=True).start()
    try:
        with TemporaryDirectory() as work:
            for source, band in (("107.29+5.64", "m_band"), ("108.184+5.519", "m_band"), ("107.29+5.64", "x_band")):
                measure(app, f"http://127.0.0.1:{server.effective_port}/archive", Path(work), source, band, args.desktop)
    finally:
        server.close()
