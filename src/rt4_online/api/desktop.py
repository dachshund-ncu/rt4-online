"""Desktop noise policy applied to the viewer's SALSA-decoded samples."""

from ncu_salsa_rt4.noise import POOLED_NOISE, desktop_noise


def spectral_rms(samples, count=None, *, estimator=POOLED_NOISE):
    """Compatibility name for the Desktop-policy uncertainty."""
    return desktop_noise(samples, count, estimator=estimator)
