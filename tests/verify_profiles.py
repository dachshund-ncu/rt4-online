"""Optional RT4-050/051 oracle. Read private FITS copies and compile the Desktop reference in scratch."""
import argparse
import ctypes
from pathlib import Path
import subprocess
import tempfile
from time import perf_counter

import numpy as np

from rt4_online.api.analysis import physical_integration
from ncu_salsa_rt4.profile import feature_diagnostics
from rt4_online.api.binary import array_packet
from rt4_online.api.services import SAMPLE_ARRAYS, native_map_data
from rt4_online.datasets import load_dataset

WRAPPER = """
#include "spectral_analysis.h"
extern "C" void evaluate(double* x, double* y, int n, double *out) {
    std::vector<double> axis(x, x+n);
    SampleRow row(std::vector<double>(y,y+n));
    double area = n ? spectral_analysis::integrate(axis,row,1,n) : NAN;
    auto d = spectral_analysis::featureDiagnostics(axis,row,n ? 1 : 0,n,area);
    out[0]=area; out[1]=d.centroid; out[2]=d.fwhm; out[3]=d.peakVelocity;
}
"""

DECODE = """
const fs=require("fs"), buf=fs.readFileSync(process.argv[1]);
const packet=buf.buffer.slice(buf.byteOffset,buf.byteOffset+buf.length);
const info=JSON.parse(buf.toString("utf8",8,8+buf.readUInt32LE(4)));
const data=scienceArrays.decode(packet,{kind:"native-map",datasetId:"check",revision:"1",circular:true,
    observationIds:info.data.observation_ids});
for(const pol of ["I","V","LHC","RHC"]) {
    const values=data.samples.values(pol);
    fs.writeFileSync(process.argv[1]+pol,Buffer.from(values.buffer,values.byteOffset,values.byteLength));
}
"""


def compare(name, actual, expected):
    ok = np.isfinite(actual)
    mismatch = np.count_nonzero(ok != np.isfinite(expected))
    delta = abs(actual[ok] - expected[ok])
    denominator = abs(expected[ok])
    nz = denominator != 0
    print(name, ok.sum(), (~ok).sum(), mismatch, delta.max(initial=0),
          (delta[nz] / denominator[nz]).max(initial=0), sep=",")
    assert not mismatch
    if name != "integral":
        np.testing.assert_array_equal(actual, expected)


def verify_stokes(node, work, ds):
    packet = work / "map"
    packet.write_bytes(array_packet("check", "1", "native-map", native_map_data(ds)).read())
    script = Path("src/rt4_online/static/scripts/science_arrays.js").read_text()
    subprocess.run([node, "-e", script + DECODE, packet], check=True)
    for pol, field in SAMPLE_ARRAYS.items():
        expected = np.concatenate([getattr(s, field) for s in ds._spectra])
        compare(pol, np.fromfile(str(packet) + pol, dtype=expected.dtype), expected)


def verify_precision(node, work):
    # Synthetic rows include values outside ordinary FITS admission. Use
    # SALSA's actual conversion, including native NumPy intermediate rounding.
    paths = sorted(Path("sample_data").glob("*.fits"))
    for dtypes in [(np.float32,), (np.float64,), (np.float32, np.float64)]:
        print("precision", dtypes)
        ds = load_dataset(paths[:len(dtypes)])
        for index, (s, dtype) in enumerate(zip(ds._spectra, dtypes, strict=True)):
            rng = np.random.default_rng(51)
            s.velocity_table = s.velocity_table[:1024 + index]
            s.lhc_tab = left = rng.normal(size=len(s.velocity_table)).astype(dtype)
            s.rhc_tab = right = np.nextafter(left, dtype(np.inf))
            left[:9] = [6, 10, 0, np.nan, -2, np.inf, np.finfo(dtype).max, 0, -0.]
            right[:9] = [10, 6, 0, 7, np.nan, -np.inf, np.finfo(dtype).max, np.nextafter(dtype(0), dtype(1)), 0.]
            with np.errstate(all="ignore"):
                s.i_tab, s.v_tab = s._FitsSpectrum__make_iv_tabs(left, right)
        with np.errstate(all="ignore"):
            verify_stokes(node, work, ds)


def verify(args, work):
    data = args.desktop / "data"
    so = work / "desktop.so"
    subprocess.run(["g++", "-std=c++20", "-O2", "-ffp-contract=off", "-shared", "-fPIC",
                    "-I", data, data / "spectral_analysis.cpp", "-x", "c++", "-", "-o", so],
                   input=WRAPPER, text=True, check=True)
    reference = ctypes.CDLL(str(so)).evaluate
    vector = np.ctypeslib.ndpointer(np.float64, ndim=1, flags="C_CONTIGUOUS")
    reference.argtypes = [vector, vector, ctypes.c_int, vector]
    reference.restype = None
    for samples in ([], [-2], [0, 2, 4, 1, 0], [0, -1, 4, 0, 0], [0, 4, 3, 4, 0], [-1, 0, 1],
                    [1, 2, 3], [0, 2, 2, 4, 2, 2, 0], [0, np.nan, 3, 1, 0], [-2, -1, -3]):
        for step in (1, -1):
            x = np.arange(len(samples), dtype=float)[::step].copy()
            y = np.array(samples, dtype=float)[::step].copy()
            out = np.empty(4)
            reference(x, y, len(x), out)
            np.testing.assert_equal(feature_diagnostics(x, y), out[1:].tolist())

    ds = load_dataset(sorted(args.directory.glob("*.fits")))
    count = len(ds.observation_ids)
    print("quantity,valid,unavailable,mask_diff,max_absolute,max_relative")
    verify_stokes(args.node, work, ds)
    verify_precision(args.node, work)
    for lower, upper in ((-4.25, -3.90), (-2.70, -2.25), (-8., 3.)):
        for pol, field in SAMPLE_ARRAYS.items():
            timings = []
            for _ in range(3):
                start = perf_counter()
                result = physical_integration(ds, 0, count, lower, upper, profile=pol)
                timings.append(perf_counter() - start)
            print(lower, upper, pol, "seconds", *timings)
            rows = np.empty((count, 4))
            for s, row in zip(ds._spectra, rows):
                mask = (s.velocity_table >= lower) & (s.velocity_table <= upper)
                x = s.velocity_table[mask]
                y = getattr(s, field)[mask].astype(float)
                reference(x, y, len(x), row)
                noise = ds.desktop_noise(s, field)
                if (not np.isfinite(noise) or not np.any(y)
                        or (pol != "V" and (np.nanmax(y, initial=-np.inf) <= 0
                                         or np.nanmax(y, initial=-np.inf) < 5*noise))):
                    row[1:] = np.nan
            values = {"integral": result["amplitude"][pol]}
            for key in ("velocity_centroid", "fwhm", "peak_velocity"):
                values[key] = result["profile"][key]
            for (name, column), truth in zip(values.items(), rows.T, strict=True):
                compare(name, column, truth)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--desktop", type=Path, default=Path("../rt4svpp"))
    parser.add_argument("--node", default="node")
    with tempfile.TemporaryDirectory() as work:
        verify(parser.parse_args(), Path(work))
