"""Desktop calibration tables, evaluated by SALSA."""

from base64 import b64decode, b64encode
from concurrent.futures import Future
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
import json
import logging
from math import isfinite
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread
from time import monotonic, time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ncu_salsa_rt4.calibration import CalibrationBand, table_calibration


TABLE_LIMIT = 64 * 1024
DESKTOP_BANDS = {"CALTAB_M": (5.9, 7.0)}
TABLE_HOST = "box.pionier.net.pl"
DESKTOP_SHARES = {
    "CALTAB_M": ("1c0e1b6693824e55b4d7", "32f583cc01724a859bbc"),
}
REMOTE_TABLE_LIMIT = 2 * 1024 * 1024
CACHE_FILE_LIMIT = 8 * ((REMOTE_TABLE_LIMIT + 2) // 3) + 1024
CACHE_SECONDS = 24 * 60 * 60
RETRY_SECONDS = 60 * 60

LOGGER = logging.getLogger(__name__)


class CalibrationDownloadError(ValueError):
    """A transfer could not obtain a complete table from the configured source."""


X_RETIRED = "CALTAB_X is retired. Reduce in K or enter a manual Jy/K coefficient for each polarization."


def is_x_band(rest_mhz):
    return rest_mhz is not None and 8000 < rest_mhz < 14000


def require_band(band):
    if band not in DESKTOP_BANDS:
        raise ValueError(X_RETIRED if band == "CALTAB_X" else "Unknown calibration band.")


def band_for(rest_mhz):
    if rest_mhz is None:
        return None
    return next((name for name, (low, high) in DESKTOP_BANDS.items() if low < rest_mhz / 1000 < high), None)


class TableRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        destination = urlsplit(newurl)
        if destination.scheme != "https" or destination.netloc != TABLE_HOST:
            raise ValueError("Calibration source redirected outside its trusted HTTPS host.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def table_url(share):
    return f"https://{TABLE_HOST}/f/{share}/?dl=1"


def fetch_table(share):
    uri = table_url(share)
    request = Request(uri, headers={"Accept-Encoding": "identity", "User-Agent": "SSDDR Online"})
    deadline = monotonic() + 30
    with build_opener(TableRedirects()).open(request, timeout=8) as response:
        if response.status != 200:
            raise ValueError(f"Unexpected calibration response HTTP {response.status}.")
        length = response.getheader("Content-Length")
        if length is not None and not 0 < int(length) <= REMOTE_TABLE_LIMIT:
            raise ValueError("Calibration table exceeds the Desktop transfer limit or is empty.")
        content = bytearray()
        while chunk := response.read1(min(65536, REMOTE_TABLE_LIMIT - len(content) + 1)):
            content.extend(chunk)
            if len(content) > REMOTE_TABLE_LIMIT or monotonic() > deadline:
                raise ValueError("Calibration transfer exceeded the Desktop size or time limit.")
        if not content or (length is not None and int(length) != len(content)):
            raise ValueError("Incomplete calibration table response.")
    return bytes(content)


@dataclass(frozen=True)
class TableFiles:
    band: str
    lhc: bytes
    rhc: bytes

    def as_band(self):
        require_band(self.band)
        digest = sha256(self.lhc).hexdigest() + sha256(self.rhc).hexdigest()
        return CalibrationBand(self.band, DESKTOP_BANDS[self.band], lhc=self.lhc, rhc=self.rhc,
                               generation=sha256(digest.encode("ascii")).hexdigest())

    def evaluate(self, *, rest_mhz, observation_mjd, polarization, use_nearest=True):
        return table_calibration((self.as_band(),), rest_mhz=rest_mhz, observation_mjd=observation_mjd,
                                 polarization=polarization, use_nearest=use_nearest)


@dataclass(frozen=True)
class CachedPair:
    downloaded_at: float
    tables: TableFiles


def download_pair(band):
    require_band(band)
    contents = []
    for pol, share in zip(("LHC", "RHC"), DESKTOP_SHARES[band], strict=True):
        try:
            contents.append(fetch_table(share))
        except (OSError, ValueError, HTTPException, OverflowError) as exc:
            raise CalibrationDownloadError(f"{band} {pol} at {table_url(share)}: {exc}") from exc
    tables = TableFiles(band, *contents)
    tables.as_band()
    return tables


class CalibrationCache:
    """Keep immutable, validated table pairs and refresh them independently of reviews."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.entries = {band: pair for band in DESKTOP_BANDS if (pair := self._load(band)) is not None}
        self.lock = Lock()
        self.in_flight = {}
        self.retry_after = {}

    def _path(self, band):
        return self.directory / f"{band}.json"

    def _load(self, band):
        require_band(band)
        try:
            with self._path(band).open("rb") as stream:
                raw = stream.read(CACHE_FILE_LIMIT + 1)
            if len(raw) > CACHE_FILE_LIMIT:
                raise ValueError("Cache file exceeds the table pair size limit.")
            record = json.loads(raw)
            downloaded_at = record["downloaded_at"]
            if (record["version"] != 1 or record["band"] != band or type(downloaded_at) not in (int, float)
                    or not isfinite(downloaded_at) or downloaded_at <= 0):
                raise ValueError("Invalid cache metadata.")
            lhc, rhc = (b64decode(record[pol], validate=True) for pol in ("lhc", "rhc"))
            if any(not 0 < len(table) <= REMOTE_TABLE_LIMIT for table in (lhc, rhc)):
                raise ValueError("Invalid cached table size.")
            tables = TableFiles(band, lhc, rhc)
            tables.as_band()
            return CachedPair(downloaded_at, tables)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
            LOGGER.warning("Could not load SSDDR calibration cache %s: %s", self._path(band), exc)
            return None

    def _publish(self, pair):
        tables = pair.tables
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        record = dict(version=1, band=tables.band, downloaded_at=pair.downloaded_at,
                      lhc=b64encode(tables.lhc).decode("ascii"), rhc=b64encode(tables.rhc).decode("ascii"))
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="ascii", dir=self.directory, prefix=".caltab-", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(record, stream, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self._path(tables.band))
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def available(self, band):
        # A complete pair is published at once. Readers need no download lock.
        pair = self.entries.get(band) if band in DESKTOP_BANDS else None
        return pair.tables if pair and pair.tables.band == band else None

    def _due_at(self, band, now):
        if band in self.retry_after:
            return self.retry_after[band]
        pair = self.entries.get(band)
        return pair.downloaded_at + CACHE_SECONDS if pair and pair.downloaded_at <= now else 0

    def acquire(self, band, *, refresh=False):
        require_band(band)
        with self.lock:
            cached = self.available(band)
            now = time()
            if (refresh and self._due_at(band, now) > now) or (not refresh and cached is not None):
                return cached, "cached"
            future = self.in_flight.get(band)
            if future is None:
                future = self.in_flight[band] = Future()
                download = True
            else:
                download = False

        if not download:
            return future.result(), "cached"

        try:
            tables = download_pair(band)
            pair = CachedPair(time(), tables)
            self._publish(pair)
        except Exception as exc:
            with self.lock:
                self.retry_after[band] = time() + RETRY_SECONDS
                del self.in_flight[band]
                future.set_exception(exc)
            raise
        with self.lock:
            self.entries[band] = pair
            self.retry_after.pop(band, None)
            del self.in_flight[band]
            future.set_result(tables)
        return tables, "fetched"

    def start(self):
        stop = Event()

        def refresh():
            while not stop.is_set():
                for band in DESKTOP_BANDS:
                    if stop.is_set():
                        return
                    try:
                        self.acquire(band, refresh=True)
                    except (OSError, ValueError) as exc:
                        LOGGER.warning("Could not refresh SSDDR calibration tables for %s: %s", band, exc)
                with self.lock:
                    now = time()
                    next_refresh = min(self._due_at(band, now) for band in DESKTOP_BANDS)
                stop.wait(max(0, next_refresh - now))

        Thread(target=refresh, name="ssddr-calibration-refresh", daemon=True).start()
        return stop
