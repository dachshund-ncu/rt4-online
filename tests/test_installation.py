"""Check the installed distribution in a clean interpreter outside the source tree."""

from pathlib import Path
import subprocess
import sys
import tomllib


def test_installed_package(tmp_path, monkeypatch):
    monkeypatch.delenv("RT4_ARCHIVE_TRANSITIONS_FILE", raising=False)
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    # A cached import in the test runner can hide a stale editable installation.
    probe = """
from importlib.metadata import distribution
from importlib.util import find_spec
from pathlib import Path
import sys

import rt4_online
from rt4_online.transitions import registry_path

assert find_spec('rt4_simple_fits_viewer') is None, 'Remove the obsolete viewer package'
dist = distribution('rt4-online')
assert dist.version == sys.argv[1]
scripts = {entry.name: entry for entry in dist.entry_points if entry.group == 'console_scripts'}
assert set(scripts) == set(sys.argv[2:])
for entry in scripts.values():
    assert entry.module.startswith('rt4_online.') and callable(entry.load()), entry
print(Path(rt4_online.__file__).resolve())
print(registry_path())
"""
    result = subprocess.run([sys.executable, "-I", "-c", probe, project["version"], *project["scripts"]],
                            cwd=tmp_path, check=True, capture_output=True, text=True)
    package, registry = map(Path, result.stdout.splitlines())
    assert package == root / "src/rt4_online/__init__.py" or package.is_relative_to(Path(sys.prefix).resolve())
    assert registry.read_bytes() == (root / "configs/transitions.yaml").read_bytes()
