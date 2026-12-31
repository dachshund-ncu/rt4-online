"""Process settings for tests invoking the Linux pilot in-process."""

import os

import pytest


@pytest.fixture
def pilot_umask():
    """Match start_archive.sh even before the first pilot.run or maintenance.main."""
    previous = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(previous)
