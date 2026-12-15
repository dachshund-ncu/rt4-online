"""Desktop calibration tables, evaluated by SALSA."""

from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ncu_salsa_rt4.calibration import CalibrationBand, table_calibration


TABLE_LIMIT = 64 * 1024
DESKTOP_BANDS = {"CALTAB_M": (5.9, 7.0), "CALTAB_X": (8.0, 14.0)}
TABLE_HOST = "box.pionier.net.pl"
DESKTOP_SHARES = {
    "CALTAB_M": ("1c0e1b6693824e55b4d7", "32f583cc01724a859bbc"),
    "CALTAB_X": ("e496a685c022464a8eb2", "62c8d2e0bbbd4290a39e"),
}
REMOTE_TABLE_LIMIT = 2 * 1024 * 1024
CACHE_SECONDS = 24 * 60 * 60


class CalibrationDownloadError(ValueError):
    """A transfer could not obtain a complete table from the configured source."""


def band_for(rest_mhz):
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


class CalibrationCache:
    """Cache only validated complete remote pairs for the lifetime of the app."""

    def __init__(self):
        self.tables = {}
        self.locks = {band: Lock() for band in DESKTOP_BANDS}

    def available(self, band):
        # A complete pair is published at once. Readers need no download lock.
        cached = self.tables.get(band)
        if cached and monotonic() < cached[0]:
            return cached[1]
        return None

    def acquire(self, band):
        with self.locks[band]:
            if cached := self.available(band):
                return cached, "cached"
            contents = []
            for pol, share in zip(("LHC", "RHC"), DESKTOP_SHARES[band], strict=True):
                try:
                    contents.append(fetch_table(share))
                except (OSError, ValueError, HTTPException, OverflowError) as exc:
                    raise CalibrationDownloadError(f"{band} {pol} at {table_url(share)}: {exc}") from exc
            tables = TableFiles(band, *contents)
            tables.as_band()
            self.tables[band] = (monotonic() + CACHE_SECONDS, tables)
            return tables, "fetched"


@dataclass(frozen=True)
class TableFiles:
    band: str
    lhc: bytes
    rhc: bytes

    def as_band(self):
        digest = sha256(self.lhc).hexdigest() + sha256(self.rhc).hexdigest()
        return CalibrationBand(self.band, DESKTOP_BANDS[self.band], lhc=self.lhc, rhc=self.rhc,
                               generation=sha256(digest.encode("ascii")).hexdigest())

    def evaluate(self, *, rest_mhz, observation_mjd, polarization):
        return table_calibration((self.as_band(),), rest_mhz=rest_mhz, observation_mjd=observation_mjd,
                                 polarization=polarization, use_nearest=True)
