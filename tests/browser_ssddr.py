"""Download a real SSDDR Online reduction in Firefox and compare it with Desktop."""

import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from astropy.io import fits
import numpy as np
from ncu_salsa_rt4 import NativeSpectrum

from browser_smoke import Browser, free_port, process, wait_for


CASE = "onoff-manual"  # Frozen forced-mode stress test. G111.25 was acquired in FS.


def checked(path, expected):
    payload = path.read_bytes()
    assert sha256(payload).hexdigest() == expected, path
    return payload


def setup_astronomy(directory, salsa, kernel, manifest):
    directory.mkdir()
    resources = manifest["astronomy"]
    assert sha256(kernel.read_bytes()).hexdigest() == resources["DE430"]["sha256"]
    (directory / "de430.bsp").symlink_to(kernel)
    for key in ("IERS_A", "IERS_B", "IERS_B_bundled", "leap_seconds"):
        resource = resources[key]
        source = salsa / "tests/data/regression/astronomy" / resource["snapshot"]
        payload = gzip.decompress(source.read_bytes())
        assert sha256(payload).hexdigest() == resource["sha256"], source
        (directory / source.stem).write_bytes(payload)


def compare_frozen_header(current, previous, temperatures):
    """The forced ON/OFF fixture predates the registry, tuning diagnostics and RT4-014."""
    n = previous["NAXIS2"]
    width = previous["FRQ_RANG"]
    assert current["RT4AXIS"] == "rt4-full-band-v2" and current["RT4REF"] == n - n // 2
    assert current["FRQ_RANG"] == width and current["GRIDMATCH"]
    assert current["TRNID1"] == current["TRNID2"] == "h2o_22235"
    assert current["RESTPOL"] == "legacy_bounded" and not current["TRNCONF"]
    assert current["TUNGRID1"] and current["TUNGRID2"]
    first = previous["FRQ_MID"] - (n - 1 - n // 2) * width / n
    last = first + (n - 1) * width / n
    low, high = 299792.458 * (1 - np.array([last, first]) / (previous["FREQ"] / 1e6))
    expected = dict(FRQ_BEG=first, FRQ_END=last, VEL_BEG=high, VEL_END=low)
    for hand in ("1", "2"):
        expected.update({"FRQ_MIN"+hand: first, "FRQ_MAX"+hand: last, "VEL_MIN"+hand: low, "VEL_MAX"+hand: high})
    for key, value in previous.items():
        if key in ("TSYS1", "TSYS2"):
            first_k, mean_k = temperatures[int(key[-1]) - 1]
            assert value == first_k
            assert current[key] == mean_k and "accepted RAW scans" in current.comments[key]
        elif key in expected:
            assert abs(current[key] - expected[key]) < 2e-10
        elif key in ("FRQ_MID", "DOPP_VSU"):
            assert abs(current[key] - value) < 1e-9
        else:
            assert current[key] == value, key


def compare(download, reference, *, table_imports=False, frozen_orders=None, temperatures=None):
    frozen = frozen_orders is not None

    def exact(label, left, right):
        assert left.dtype == right.dtype and left.shape == right.shape, label
        np.testing.assert_array_equal(~np.isfinite(left), ~np.isfinite(right), err_msg=label)
        finite = np.isfinite(left)
        difference = np.max(np.abs(left[finite].astype(float) - right[finite]), initial=0)
        print(f"{label}: max absolute difference {difference:g}; {np.count_nonzero(~finite)} missing/nonfinite")
        assert left.tobytes() == right.tobytes(), label

    changed = {}
    with fits.open(download, memmap=False) as actual, fits.open(reference, memmap=False) as desktop:
        actual.verify("exception")
        current = [fits.PrimaryHDU, fits.BinTableHDU, fits.BinTableHDU]
        assert [type(hdu) for hdu in actual] == current
        assert [type(hdu) for hdu in desktop] == (current[:2] if frozen else current)
        assert actual[1].header["RT4TUNE"] == 1 and actual[2].name == "RT4TUNE"
        if frozen:
            # The frozen two-HDU product predates RT4TUNE. Check the new rows
            # against the independent, checksum-pinned scan decisions.
            tuning = actual[2].data
            expected = [(hand, slot, 2 * pair + phase, pair + 1, phase)
                        for hand, slot in enumerate((3, 2), 1)
                        for pair in frozen_orders[hand - 1] for phase in (1, 2)]
            assert list(zip(*(tuning[k] for k in ("HAND", "SLOT", "SCAN", "PAIR", "PHASE")))) == expected
            for hand in (1, 2):
                first = tuning[tuning["HAND"] == hand][0]
                assert actual[1].header[f"TUNREF{hand}"] == first["SCAN"]
                assert actual[1].header[f"TUNBBC{hand}"] == first["BBCID"]
        else:
            assert desktop[2].name == "RT4TUNE"
            assert actual[2].data.tobytes() == desktop[2].data.tobytes()
        assert len(actual[1].data) == len(desktop[1].data) and len(actual[1].data) in (2048, 4096)
        assert actual[1].columns.names == desktop[1].columns.names == ["Pol 1", "Pol 2"]
        assert actual[1].columns.units == desktop[1].columns.units == ["Jy", "Jy"]
        for index, (candidate, golden) in enumerate(zip(actual[:len(desktop)], desktop, strict=True)):
            if frozen and index == 1:
                compare_frozen_header(candidate.header, golden.header, temperatures)
                continue
            for new, old in zip(candidate.header.cards, golden.header.cards, strict=True):
                assert (new.keyword, new.comment, type(new.value)) == (old.keyword, old.comment, type(old.value))
                if new.value == old.value:
                    continue
                if index == 0 and new.keyword == "VERSION":
                    assert new.value.startswith("Online "), new.value
                elif table_imports and index == 1 and new.keyword in ("CALGEN1", "CALGEN2"):
                    # The Desktop cache assigns a UUID. Online hashes the paired table bytes.
                    assert len(old.value) == 32 and len(new.value) == 64
                else:
                    assert index == 1 and new.keyword == "DOPP_VSU", (new, old)
                    assert abs(new.value - old.value) <= 2 * abs(np.spacing(old.value)), (new, old)
                changed[new.keyword] = [old.value, new.value]
        for name in actual[1].columns.names:
            exact(f"FITS {name}", actual[1].data[name], desktop[1].data[name])

    normalized = bytearray(download.read_bytes())
    original = reference.read_bytes()
    for keyword in changed:
        tag = keyword.encode("ascii").ljust(8)
        [start] = [i for i in range(0, len(original), 80) if original[i:i + 8] == tag]
        normalized[start:start + 80] = original[start:start + 80]
    if frozen:
        assert normalized[:2880] == original[:2880], "Unexpected primary header change"
    else:
        assert normalized == original, "FITS payload differs outside the accepted cards"

    actual, desktop = map(NativeSpectrum.from_fits, (download, reference))
    for pol in ("LHC", "RHC", "I", "V"):
        exact(f"SALSA readback {pol}", actual.samples(pol), desktop.samples(pol))
    exact("Radio LSR velocity axis (km/s)", actual.velocity, desktop.velocity)
    assert actual.metadata.iso_time == desktop.metadata.iso_time
    assert actual.metadata.mjd == desktop.metadata.mjd
    print(f"FITS time readback: {actual.metadata.iso_time}, MJD {actual.metadata.mjd:.12f}, exact")
    print("Producer provenance:", changed.pop("VERSION", "unchanged"))
    if frozen:
        print("Verified the RT4-014 centre cards against historical tuning and nominal bandwidth")
    else:
        print("Scientific FITS card differences:", changed or "none")


def main():
    from contextlib import nullcontext

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--salsa-source", type=Path, default=Path("../ncu-salsa-rt4"))
    parser.add_argument("--ssddr-source", type=Path, default=Path("../simpleSingleDishDataReductor"))
    parser.add_argument("--de430", type=Path, required=True)
    parser.add_argument("--firefox", default="firefox")
    parser.add_argument("--archive", type=Path, help="RAW archive with an explicit processing mode for the browser workflow")
    parser.add_argument("--desktop-python", type=Path, help="Desktop interpreter with its installed dependencies")
    parser.add_argument("--mode", choices=("on-off", "frequency-switch"), default="frequency-switch",
                        help="Reduction mode. The supplied ON/OFF fixture is a forced computational stress test.")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--scan-review-only", action="store_true", help="check scan colors, local inputs and rapid navigation")
    parser.add_argument("--workspace", action="store_true", help="exercise the multi-observation manual acceptance workflow")
    parser.add_argument("--followups", action="store_true", help="exercise shortcuts, live calibration, preview and archive drop")
    parser.add_argument("--acceptance-141", action="store_true", help="exercise live calibration and Desktop 1.41 plot controls")
    parser.add_argument("--cache-workspace", action="store_true", help="verify archive UI and calibration across service restarts")
    parser.add_argument("--summary-ux", action="store_true", help="verify preparation feedback, coverage warnings and repeated confirmation")
    parser.add_argument("--scale", choices=("1", "1.5"), default="1", help="Firefox device pixel ratio")
    parser.add_argument("--workers", type=int, choices=range(1, 5), help="opt in to this many SSDDR Online worker slots")
    parser.add_argument("--desktop-source", type=Path, help="exact Desktop source snapshot for the comparison")
    parser.add_argument("--desktop-salsa", type=Path, help="exact SALSA source for the Desktop subprocess")
    args = parser.parse_args()
    screenshots = args.screenshots.resolve() if args.screenshots else None
    if screenshots is not None:
        screenshots.mkdir(parents=True, exist_ok=True)
    salsa = args.salsa_source.resolve()
    fixture = salsa / "tests/reference/ssddr"
    manifest = json.loads((fixture / "manifest.json").read_bytes())
    spec = json.loads((fixture / "cases.json").read_bytes())[CASE]
    archive = args.ssddr_source.resolve() / spec["archive"]
    checked(archive, spec["sha256"])
    capture, reference = (fixture / f"{name}/{CASE}.{suffix}" for name, suffix in (("decisions", "json"), ("products", "fits")))
    for path in (capture, reference):
        checked(path, manifest["artifacts"][str(path.relative_to(fixture))]["sha256"])

    with TemporaryDirectory(prefix="ssddr-online-verification-") as temporary:
        root = Path(temporary)
        os.environ.update(TMPDIR=str(root), XDG_CACHE_HOME=str(root / "cache"), XDG_CONFIG_HOME=str(root / "config"))
        astronomy = root / "astronomy"
        setup_astronomy(astronomy, salsa, args.de430.resolve(), manifest)
        profile, downloads = root / "profile", root / "downloads"
        profile.mkdir()
        downloads.mkdir()
        ports = set()
        while len(ports) < 3:
            ports.add(free_port())
        browser_port, online_port, viewer_port = sorted(ports)
        (profile / "user.js").write_text(f'''
user_pref("marionette.port", {browser_port});
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 1);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 1);
user_pref("network.proxy.no_proxies_on", "localhost, 127.0.0.1");
user_pref("network.trr.mode", 5);
user_pref("layout.css.devPixelsPerPx", "{args.scale}");
user_pref("browser.download.folderList", 2);
user_pref("browser.download.dir", {json.dumps(str(downloads))});
user_pref("browser.download.useDownloadDir", true);
user_pref("browser.helperApps.neverAsk.saveToDisk", "application/fits");
''', encoding="utf-8")
        bad_archive = root / "invalid.tar.bz2"
        bad_archive.write_bytes(b"not a bzip2 archive")
        bin_directory = Path(sys.executable).absolute().parent
        online = [str(bin_directory / "ssddr-online"), "--port", str(online_port), "--astronomy-dir", str(astronomy), "--bbcs", "3", "4"]
        if args.workers is not None:
            online.extend(("--workers", str(args.workers)))
        viewer = [str(bin_directory / "rt4fv"), "--port", str(viewer_port), "--no-browser"]
        firefox = [args.firefox, "--headless", "--no-remote", "--profile", str(profile), "--marionette", "about:blank"]
        online_url, viewer_url = (f"http://127.0.0.1:{port}/" for port in (online_port, viewer_port))

        def ready(url):
            try:
                with urlopen(url, timeout=0.5) as response:
                    return response.read()
            except OSError:
                return None

        def connect():
            try:
                return socket.create_connection(("127.0.0.1", browser_port), timeout=0.5)
            except OSError:
                return None

        with process(viewer, root / "viewer.log", root):
            page = wait_for(lambda: ready(viewer_url), "rt4fv did not start")
            assert b"RT4" in page and b"SSDDR Online" not in page
        print("Existing rt4fv command served its viewer page")

        # The existing workflows exercise a cold dialog or deliberate manual imports.
        manual_launcher = """
from rt4_online.ssddr import cli
create_app = cli.create_app
cli.create_app = lambda *, astronomy_dir, config: create_app(
    astronomy_dir=astronomy_dir, config={**config, "SSDDR_CALIBRATION_REFRESH": False})
cli.main()
"""
        online_process = nullcontext() if args.cache_workspace else process(
            [sys.executable, "-c", manual_launcher, *online[1:]], root / "online.log", root)
        with online_process, process(firefox, root / "firefox.log", root):
            if not args.cache_workspace:
                wait_for(lambda: ready(online_url), "SSDDR Online did not start")
            with wait_for(connect, "Firefox did not start") as channel:
                channel.settimeout(45)
                browser = Browser(channel)
                browser.command("WebDriver:SetWindowRect", width=1366, height=920, x=0, y=0)
                extra = browser.js("return window.outerHeight - window.innerHeight")
                browser.command("WebDriver:SetWindowRect", width=1366, height=820 + extra, x=0, y=0)
                from browser_ssddr_review import exercise_review, exercise_scan_review, frozen_regression
                if args.archive:
                    candidate = args.archive.resolve()
                elif args.mode == "frequency-switch":
                    candidate = salsa / "tests/data/archives/g30p398_20160517.tar.bz2"
                else:
                    candidate = archive.with_name("g111p25_20170205.tar.bz2")
                if args.summary_ux:
                    from browser_ssddr_summary import exercise_summary

                    exercise_summary(browser, online_url, candidate, root, screenshots, archive)
                    browser.command("WebDriver:DeleteSession")
                    return
                if args.cache_workspace:
                    from browser_ssddr_cache import exercise_cache_workspace

                    exercise_cache_workspace(browser, online, online_url, online_port, root, candidate,
                                             salsa / "tests/data/archives/g12p89_20160517.tar.bz2",
                                             bad_archive, screenshots)
                    browser.command("WebDriver:DeleteSession")
                    return
                if args.scan_review_only:
                    exercise_scan_review(browser, online_url, candidate, args.mode, screenshots, float(args.scale))
                    browser.command("WebDriver:DeleteSession")
                    return
                if args.workspace:
                    from browser_ssddr_workspace import exercise_workspace

                    exercise_workspace(browser, online_url, root, astronomy, downloads, bad_archive, salsa,
                                       args.ssddr_source.resolve(), args.desktop_python, args.desktop_source,
                                       args.desktop_salsa, compare, screenshots)
                    browser.command("WebDriver:DeleteSession")
                    return
                if args.followups:
                    from browser_ssddr_followups import exercise_followups

                    exercise_followups(browser, online_port, root, astronomy, downloads, bad_archive, salsa,
                                       args.ssddr_source.resolve(), args.desktop_python, args.desktop_source,
                                       args.desktop_salsa, compare, screenshots)
                    browser.command("WebDriver:DeleteSession")
                    return
                if args.acceptance_141:
                    from browser_ssddr_141 import exercise_acceptance

                    exercise_acceptance(browser, online_url, root, astronomy, downloads, candidate,
                                        args.ssddr_source.resolve(), args.desktop_python, args.desktop_source,
                                        args.desktop_salsa, compare, screenshots)
                    browser.command("WebDriver:DeleteSession")
                    return
                frozen_regression(root, astronomy, archive, capture, reference, compare)
                result, settings = exercise_review(browser, online_url, candidate, bad_archive, downloads,
                                                   observing_mode=args.mode, screenshots=screenshots)
                from browser_ssddr_review import desktop_reference

                desktop = desktop_reference(root, astronomy, args.ssddr_source.resolve(), args.desktop_python,
                                            candidate, settings, source=args.desktop_source, salsa=args.desktop_salsa)
                if desktop is None:
                    print("Desktop parity PENDING for browser observation: Desktop dependencies unavailable")
                else:
                    compare(result, desktop)
                    print("Browser FITS matched an independently executed Desktop workflow")
                browser.command("WebDriver:DeleteSession")


if __name__ == "__main__":
    main()
