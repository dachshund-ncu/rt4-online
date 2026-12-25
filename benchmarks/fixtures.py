"""Generate disposable mixed-width and repeated FITS inputs from a local example."""
from pathlib import Path
import sys

from astropy.io import fits


def generate(root):
    template = sorted(Path("sample_data").glob("*.fits"))[0]
    with fits.open(template, memmap=False) as hdus:
        original = hdus[1].data.copy()
        mixed = root / "mixed"
        mixed.mkdir()
        for i in range(64):
            hdus[1].data = original[:(1024, 1536, 2048)[i % 3]].copy()
            hdus[1].header["VSYS"] = float(i % 4) - 5
            hdus.writeto(mixed / f"{i:05}.fits")
    # Repeat the last mixed input (1024 channels) under distinct filenames.
    stress = root / "stress"
    stress.mkdir()
    content = (mixed / "00063.fits").read_bytes()
    for i in range(8192):
        with (stress / f"{i:05}.fits").open("xb") as target:
            target.write(content)


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
