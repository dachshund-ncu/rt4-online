"""Measure server edits on distinct IDs sharing the five immutable input rows."""
from dataclasses import replace
from pathlib import Path
import resource
import sys
from time import perf_counter

from rt4_online.datasets import load_dataset
from rt4_online.rotation import edit


def benchmark(n):
    base = load_dataset(sorted(Path("sample_data").glob("*.fits")))
    ids = tuple(f"{i:032x}" for i in range(n))
    rows = tuple(base._spectra[i % len(base._spectra)] for i in range(n))
    data = replace(base, observation_ids=ids, _spectra=rows)
    for operation in (dict(action="rotate", channels=5, pol="both", first=ids[0], last=ids[-1]),
                      dict(action="undo", observation_id=ids[n // 2]), dict(action="undo_all")):
        start = perf_counter()
        data, changed = edit(data, operation)
        elapsed = (perf_counter() - start) * 1000
        history = data.rotation_history
        # First step only. Every node references shared ORIGINAL and command arguments.
        payload = sys.getsizeof(history) + sum(map(sys.getsizeof, history.values()))
        print(n, operation["action"], len(changed), f"{elapsed:.3f} ms",
              payload, "history bytes", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, "peak KiB", flush=True)
    assert not data.rotation_history and data._spectra == rows


if __name__ == "__main__":
    benchmark(int(sys.argv[1]))
