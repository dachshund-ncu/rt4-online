"""Local Desktop calibration table inputs, evaluated by SALSA."""

from dataclasses import dataclass
from hashlib import sha256

from ncu_salsa_rt4.calibration import CalibrationBand, table_calibration


TABLE_LIMIT = 64 * 1024
DESKTOP_BANDS = {"CALTAB_M": (5.9, 7.0), "CALTAB_X": (8.0, 14.0)}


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
