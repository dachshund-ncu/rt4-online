"""Desktop noise policy applied to the viewer's SALSA-decoded samples."""

from ncu_salsa_rt4.noise import CLIPPED_NOISE, desktop_noise, fits_noise


def spectral_rms(samples, count=None, *, estimator=CLIPPED_NOISE):
    """Compatibility name for the Desktop-policy uncertainty."""
    if estimator == CLIPPED_NOISE:
        return fits_noise(samples)
    return desktop_noise(samples, count, estimator=estimator)
