# RT4-009 · Production archive settings

On 24 December 2026 PI Michał Durjasz approved the labels, closed identification intervals and archive destinations below for [RT4-009](https://github.com/dachshund-ncu/rt4-docs/issues/9). The shipped registry grows from three to sixteen settings. The live archive comparison found **zero changes to existing classifications, eligibility, flags or dataset membership**. No deployment was performed.

## Approved settings

The [archive YAML](../configs/transitions.yaml) retains the M, X and K directories. Each new directory uses the corresponding SALSA ID. The case-sensitive archive key is the SALSA FITS label. All frequencies are integer Hz. A fractional FITS value is compared directly to both inclusive endpoints.

| SALSA ID | FITS label / archive key | sub_cat | Lower Hz | Nominal Hz | Upper Hz |
| --- | --- | --- | ---: | ---: | ---: |
| ch3oh_6668 | CH3OH 6668 | m_band | 6652518000 | 6668518000 | 6684518000 |
| ch3oh_12178 | CH3OH 12178 | x_band | 12162595000 | 12178595000 | 12194595000 |
| h2o_22235 | H2O 22235 | k_band | 22219080000 | 22235080000 | 22251080000 |
| hi_1420 | HI 1420 | hi_1420 | 1419405751 | 1420405751 | 1421405751 |
| oh_1612 | OH 1612 | oh_1612 | 1611231010 | 1612231010 | 1613231010 |
| oh_1665 | OH 1665 | oh_1665 | 1664901840 | 1665401840 | 1665901840 |
| oh_1667 | OH 1667 | oh_1667 | 1666859030 | 1667359030 | 1667859030 |
| oh_1720 | OH 1720 | oh_1720 | 1719529980 | 1720529980 | 1721529980 |
| exoh_4765 | exOH 4765 | exoh_4765 | 4764562000 | 4765562000 | 4766562000 |
| exoh_6017 | exOH 6017 | exoh_6017 | 6015746000 | 6016746000 | 6017746000 |
| exoh_6031 | exOH 6031 | exoh_6031 | 6029747000 | 6030747000 | 6031747000 |
| exoh_6035 | exOH 6035 | exoh_6035 | 6034092000 | 6035092000 | 6036092000 |
| exoh_6049 | exOH 6049 | exoh_6049 | 6048084000 | 6049084000 | 6050084000 |
| h213co_4592 | H213CO 4592.976 | h213co_4592 | 4592926000 | 4592976000 | 4593026000 |
| h213co_4593 | H213CO 4593.098 | h213co_4593 | 4593048000 | 4593098000 | 4593148000 |
| h2co_4829 | H2CO 4829.664 | h2co_4829 | 4828664000 | 4829664000 | 4830664000 |

- H213CO 4592.976 and 4593.098 represent distinct operational settings associated with the same rotational transition. Keep separate destinations, selections, dataset IDs and series. The detailed hyperfine assignment remains open.
- Preserve the rounded labels exOH 6017 at 6016.746 MHz and exOH 6031 at 6030.747 MHz.
- 2178.595 MHz remains unresolved. Even a CH3OH 12178 declaration and an X directory cannot admit it.

## Baseline and compatibility

The clean Online checkout matched `9f07ba1a198ddf18bd206395624a2baf70f467d2`. Both the lock and installed distribution metadata identified NCU-SALSA 0.3.1 at `aa7881d1240e77ecc4aa5c24d7c030733c04441c`. The lock, dependency declarations and package version are unchanged.

| Validated document | Canonical SHA-256 |
| --- | --- |
| Archive before | `cae7c3ac6780587c247f0f89888f565ba5908da325d31f7065241c7365d89c1d` |
| Archive after | `ab01ad8e33c9f548e945d99a65badcbaad86387adbd4c564883f08043d2396f6` |
| SALSA schema 2, registry 2.1 | `eb127f62f96b107c7f893849eb4afdb36d830db7f6c10316f961b57824436f37` |

The [compatibility test](../tests/test_transitions.py) clears the operator override and compares independent expectations with the packaged SALSA public API (`load_transition_registry`, indexed transitions and `identify`) and Online's loader and resolver. All 16 IDs, labels, nominal settings, bounds and directories agree. All **120 pairs are disjoint**. No runtime synchronization, sibling checkout or new validation of custom configurations is involved. Document any intended divergence and revise the compatibility test in the same change.

### Identification and correction

[The A.3.4 policy](archive-frequency-identification-a3-4.md) remains `fits-rest-frequency-v1`. Independent SALSA and archive validation requires valid metadata, including OBJECT and MOLECULE. HDU 1 FREQ in Hz supplies the effective rest frequency. Check redundant FREQ, RESTFRQ, RESTFREQ and polarization declarations across HDUs at the existing 10⁻⁵ Hz tolerance. A partial extension hand pair or conflicting grids still block admission. Require exactly one match, apply any legacy restriction, then verify the directory. The defaults omit both optional lists. Custom discrete subsets and legacy restrictions remain supported.

MOLECULE remains literal provenance. A discrepancy produces a warning. Location, filename, OBJECT, bandwidth, FRQ_BEG/MID/END, nearest nominal and laboratory uncertainties cannot supply identity or break ties. Archive identification never corrects a setting. SALSA applies its own RAW policy before export. Only the bounded M correction from 6668516000 through 6668520000 Hz to 6668518000 Hz is configured under `legacy_bounded`. The new archive windows grant no correction, calibration or hardware permissions.

A dataset ID still hashes exact OBJECT and canonical transition. Collections group authorized datasets within one directory, band and transition. A common line does not guarantee compatible REST, velocity grids, units or polarizations. No changes were made to `physical_series()`, native integration, nearest-channel selection, strict shared channels, resampling policy or [the separate REST work](https://github.com/dachshund-ncu/rt4-docs/issues/8).

## Read-only inventory and refresh

Both policies used this application's refresh code on `/home/michu/metvar_archive/fits_sources` with private indexes outside the archive. A copy of the three-entry ZIP was refreshed with the new registry. A second cold build independently decoded every file. All three validation caches were byte-identical, including file fingerprints, digests and scientific evidence. The dataset and review documents matched after accounting for the new registry digest. Index metadata matched apart from the registry document, digest, generation time and scan statistics. All 140 flag sidecar records matched.

| Measure | Three | Sixteen |
| --- | ---: | ---: |
| Discovered FITS paths | 59,692 | 59,692 |
| Distinct original SHA-256 values | 59,688 | 59,688 |
| Eligible before flags | 59,505 | 59,505 |
| Excluded by archived flags | 304 | 304 |
| Active | 59,201 | 59,201 |
| Review · OBJECT spans source directories | 187 | 187 |
| Other rejections / withheld datasets | 0 / 0 | 0 / 0 |
| Datasets | 423 | 423 |
| Source collections | 366 | 366 |
| Visible source directories | 331 | 331 |
| Historical MOLECULE discrepancies | 481 | 481 |
| Flag advisories | 43 | 43 |

| Canonical transition, identical under both policies | Paths | Eligible | Flagged | Active |
| --- | ---: | ---: | ---: | ---: |
| CH3OH 6668 | 58,864 | 58,677 | 264 | 58,413 |
| CH3OH 12178 | 786 | 786 | 39 | 747 |
| H2O 22235 | 42 | 42 | 1 | 41 |
| Each of the 13 additions | 0 | 0 | 0 | 0 |

Zero observations changed line, gained recognition or lost eligibility. No ID or collection membership changed. All 481 discrepancies are X observations declaring CH3OH 6668, including 12 flagged. Flag advisories cover 35 shared scopes without a match for the candidate and eight unmatched-name reports. The only rejection reason remains cross-directory OBJECT conflict. The 175 `g45p47` paths split between `45.467+0.053` (167) and `45.473+0.134` (8). The 12 `hh4` paths split between `183.721-3.661` (3) and `183.721-3.662` (9). All remain in review without relocation or reinterpretation.

| Local refresh | Seconds | Decoded | Reused | Published |
| --- | ---: | ---: | ---: | --- |
| Three, cold | 161.397 | 59,692 | 0 | Yes |
| Three, unchanged | 4.999 | 0 | 59,692 | No |
| Three to sixteen | 8.641 | 0 | 59,692 | Yes |
| Sixteen, unchanged after upgrade | 5.525 | 0 | 59,692 | No |
| Sixteen, cold | 161.297 | 59,692 | 0 | Yes |
| Sixteen, unchanged after cold | 5.010 | 0 | 59,692 | No |

Single wall-clock runs around `archive_live.refresh` included other local workloads. Cold times and the two post-cold warm times were similar. The policy change required one atomic ZIP publication (2.617 seconds), zero cached frame checks and no schema change. These measurements do not establish throughput on Dachstud.

## Workflow verification and limits

- **Genuine FITS.** The read-only viewer opened g174p19 (2 M), x133p94 (2 historical X) and g111p25 (42 K). The [member check](../tests/audit_archive_transitions.py) compared all 46 originals with the viewer and direct SALSA reads, including SHA-256, labels, timestamps, native velocities, missing masks and four polarization arrays. All matched. Active native and matrix I operations succeeded on these selections. This sample does not establish joint compatibility for other collections.
- **Synthetic FITS.** Disposable Cep A copies exercised every nominal, endpoint, interior, ±1 Hz outside and ±0.25 Hz on each side of both boundaries. Tests covered missing cards, conflicting rest and polarization declarations, wrong directories and differing labels. The OH gap from 1665901841 to 1666859029 Hz and the H213CO gap from 4593026001 to 4593047999 Hz remained unidentified at both edges and midpoints. A shared endpoint was ambiguous in both registration orders. Discrete subsets can remove a collision. Unknown and ambiguous imports failed confirmation.
- **Transactions.** [Flask tests](../tests/test_archive_frequency.py) published one OBJECT at one UTC and basename in four new OH and H213CO directories. Flagging one left the other three selectable. A combined H213CO open failed. A historical methanol source gained only its requested exOH directory. Cross-line replacement failed and two same-line replacements preserved the original methanol files and flag list. The [registry suite](../tests/test_transitions.py) admitted 13 formerly rejected cached observations after a policy change while preserving an approved three-entry manifest and its access limits. Invalid and concurrent edits retained the last ZIP. Stale confirmations required review. Interrupted additive publication recovered with its originating registry. Incompatible journal policies blocked recovery.
- **RAW through RT4SV++ Online.** The [offline exercise](../tests/check_transition_handoff.py) used a genuine G30 frequency-switch fixture for CH3OH 6668. Fifteen private variants changed only the four REST tokens in each scan. Each ran actual SSDDR automation and SALSA reduction with default slots 3 and 4, local astronomy data, bounded REST and table calibration disabled. All 16 downloads were 28,800 bytes each. Session-bound transfer, preview, confirmation, publication, warm refresh and viewer open succeeded in a disposable tree. Each stored file matched its download byte for byte. RT4B native velocities and I, V, LHC and RHC arrays matched direct SALSA reads. The synthetic spectra provide software coverage only. No genuine new-line RAW data or calibrated fluxes were verified.
- **Independent admission.** For OH 1665 the automation API rejected slot 5 (HTTP 422) and a required but unavailable calibration table produced no downloadable product. SSDDR retains its M and X desktop table bands. A table still needs valid frequency, hand and epoch coverage. SALSA emitted divide-by-zero and invalid-cast warnings during RAW scan processing, including the unmodified control. They did not prevent export or the exact readback checks. No hardware limits or scientific thresholds were relaxed.
- **Presentation.** No three-band allowlist was found in the initializer, discovery, import, recovery, replacement, flag, download, handoff, template or viewer paths. The generic `_band` convention still displays M, X and K. The new directories display literally. In Firefox an unwrapped row made later tabs unreachable on narrow screens. The stylesheet now wraps the buttons. The catalogue's integer-only suffix check showed “Molecule unavailable” for decimal labels. It now accepts decimal suffixes for display only. No JavaScript or scientific resolver changed. Firefox verified all 16 selections at wide and narrow sizes, shared-band selection, automatic refresh, retained revisions, collections, mixed native grids, strict analysis and exports.

## Test results

The final isolated pip wheel on Linux Python 3.13.18 passed **588 tests in 141.94 seconds** with the locked dependencies. The two focused registry and frequency files passed all 84 tests. All 20 shipped-policy and gap cases also passed with an intentionally missing environment override. Node 25.9.0 passed all four files (17 tests run individually). Offline Firefox passed `browser_transitions.py`, `browser_collections.py` and `browser_native_grids.py`. The latter verified unchanged FITS hashes. The managed browser fixtures intentionally blocked astronomy downloads. The independent RAW exercise used the available local astronomy cache.

The baseline on the existing Python 3.13.13 editable environment had 561 passes and six failures with sockets blocked. Enabling loopback resolved two. Three managed pilot checks require Linux pidfd APIs missing in that interpreter. Leftover ignored bytecode directories under `src/rt4_simple_fits_viewer` expose the obsolete namespace to the editable installation probe. The checkout rerun had the same four failures (583 passes before the final ambiguous-import test). No assertion was disabled. The isolated system Python 3.13.18 and wheel resolved both environment issues. No required fixture was missing.

Both pip and uv wheel installations passed dependency checks and resolved the packaged 16-entry registry outside the checkout with isolated Python. Its bytes matched the repository YAML. Tailwind 4.1.18 (Linux x64 SHA-256 `737becf8d4ad1115ea98df69fa94026d402ca8feb91306a035b5b004167da8dd`) rebuilt the stylesheet using `TAILWIND_CSS=/absolute/path/to/tailwindcss sh frontend/build.sh`. Only `flex-wrap:wrap` changed in the generated asset.

## Reproduction

Run in the Online checkout on Linux. Use a Python 3.13 build with `os.pidfd_open` and `signal.pidfd_send_signal` for the managed pilot, loopback available, Firefox and local IERS/leap-second/DE430 resources. Set `raw` to a read-only copy of `g30p398_20160517.tar.bz2` (tested SHA-256 `c7a0ba7970d143d41739f40d0ce1ab8c0ceffa555d030f53c0fb01a80fb19eb3`). This optional fixture is outside the distribution. Tests stage private copies and never reuse worker pickles.

```sh
umask 077
work=$(mktemp -d)
unset RT4_ARCHIVE_TRANSITIONS_FILE
uv lock --check
uv run --locked python -m pytest -q tests/test_transitions.py tests/test_archive_frequency.py
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
uv run --locked python tests/check_transition_handoff.py "$raw"
for suite in transitions collections native_grids
do
    uv run --locked python "tests/browser_$suite.py"
done
uv build --wheel --python 3.13 --out-dir "$work/dist"
unzip -p "$work"/dist/*.whl rt4_online/configs/transitions.yaml | cmp - configs/transitions.yaml
```

For isolated wheel verification set `python` to the absolute path of a suitable Python 3.13. Use the same lock for both dependency environments. Run the probes outside the checkout with the operator override unset.

```sh
for env in pip uv
do
    UV_PROJECT_ENVIRONMENT="$work/$env" uv sync --locked --no-install-project --python "$python"
done
pip --python "$work/pip/bin/python" install --no-deps --no-index "$work"/dist/*.whl
pip --python "$work/pip/bin/python" check
uv pip install --python "$work/uv/bin/python" --no-deps "$work"/dist/*.whl
uv pip check --python "$work/uv/bin/python"
for env in pip uv
do
    (cd "$work" && "$env/bin/python" -I - <<'PY'
from pathlib import Path
import sys
from rt4_online.transitions import load_registry, registry_path
assert registry_path().resolve().is_relative_to(Path(sys.prefix).resolve())
r = load_registry()
assert len(r.lines) == 16 and not list(r.overlaps())
assert r.digest == "ab01ad8e33c9f548e945d99a65badcbaad86387adbd4c564883f08043d2396f6"
PY
    )
done
UV_PROJECT_ENVIRONMENT="$work/pip" uv run --locked --no-sync python -m pytest -q
```

### Read-only comparison

Use an unchanged tree and a **fresh private directory outside the archive**. Do not copy any pending transaction journal into the test directory. This compares two registries on v2. The historical A.3.4 audit's main command instead expects a v1 baseline with the same digest.

```sh
umask 077
root="$HOME/metvar_archive/fits_sources"
work=$(mktemp -d)
git show 9f07ba1a198ddf18bd206395624a2baf70f467d2:configs/transitions.yaml > "$work/old.yaml"
for name in before after cold
do
    policy="$PWD/configs/transitions.yaml"
    if [ "$name" = before ]; then policy="$work/old.yaml"; fi
    if [ "$name" = after ]; then cp "$work/before.zip" "$work/after.zip"; fi
    for pass in 1 2
    do
        RT4_ARCHIVE_TRANSITIONS_FILE="$policy" uv run --locked rt4-archive-refresh \
            --root "$root" --index "$work/$name.zip"
    done
done
PYTHONPATH=tests uv run --locked python - "$root" "$work" <<'PY'
from collections import Counter
import json
from pathlib import Path
import sys
from zipfile import ZipFile
from audit_archive_filenames import inventory
from rt4_online.transitions import MOLECULE_MISMATCH
root, work = map(Path, sys.argv[1:])
for name in ("before", "after", "cold"):
    path = work / (name + ".zip")
    members, review, flags, info = inventory(root, path)
    rows = members | review
    print(len(rows), len({r["sha256"] for r in rows.values()}))
    for selection in (rows, members, flags):
        print(Counter(rows[p]["identified_transition"] for p in selection))
    print(Counter((r["identified_transition"], p in flags) for p, r in rows.items()
                  if MOLECULE_MISMATCH in r.get("warnings", [])))
    if name == "before":
        original_flags = flags
        continue
    assert flags == original_flags
    with ZipFile(work / "before.zip") as a, ZipFile(path) as b:
        assert set(a.namelist()) == set(b.namelist())
        old, new = (json.loads(z.read("index.json")) for z in (a, b))
        prior, current = (v.pop("transition_digest").encode() for v in (old, new))
        for key in ("stats", "generated_utc", "transitions"):
            del old[key], new[key]
        assert old == new
        assert a.read("cache.json") == b.read("cache.json")
        for key in set(a.namelist()) - {"index.json", "cache.json"}:
            assert a.read(key).replace(prior, current) == b.read(key), key
PY
```

These equality checks target the measured M/X/K snapshot. If the inventory changes, investigate path-level changes before interpreting the counts. Correctly placed, previously unknown observations can become eligible under the expanded policy.

## Dachstud deployment

For a later rollout from the stated v2 baseline, run as the serving account from the existing checkout. Use the existing launcher environment throughout. Set `release` to the reviewed RT4-009 commit once available. Stop on any error. Preserve local operator changes.

1. Save active viewer and SSDDR results. Finish or discard staged reviews. Pause transfers and other writers. Record the active operator file, registry path and digest, permissions, allowlists, root, state path and counts. Check the target revision before stopping.

   ```sh
   git status --short --branch
   previous=$(git rev-parse HEAD)
   printf '%s\n' "$previous"
   git fetch origin
   git show --stat "$release"
   ./start_archive.sh status
   ./start_archive.sh stop
   ./start_archive.sh refresh
   ```

2. Check the old refresh log and verify that neither `index.zip.import-pending` nor `index.zip.flags-pending` remains. Recover pending writes under their originating software and registry first. Back up the operator file, registry, matching private index, history, retained originals, flag lists, manifests and approvals. Keep the existing root and state paths. Never transfer private worker pickles.
3. Fast-forward to the reviewed revision. **An absolute `RT4_ARCHIVE_TRANSITIONS_FILE` takes precedence.** If used, reconcile the approved additions with that external file separately and keep the same override for the pilot and every refresh. The packaged YAML cannot update a private policy. Inspect overlaps and verify the intended digest before starting.

   ```sh
   git merge --ff-only "$release"
   uv lock --check
   uv sync --locked --python 3.13
   uv pip check
   .venv/bin/python -I - <<'PY'
   import os, signal
   from rt4_online.transitions import load_registry, registry_path
   assert hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal")
   r = load_registry()
   print(registry_path(), len(r.lines), r.digest, list(r.overlaps()))
   PY
   ./start_archive.sh start
   ./start_archive.sh status
   ./start_archive.sh check-astronomy
   ./start_archive.sh refresh
   ./start_archive.sh status
   ```

4. Startup refreshes the existing ZIP. Check `refresh.log`, `index.json` and `review.json` for the expected registry, `rt4-live-index-v2`, `fits-rest-frequency-v1`, actual counts and review reasons. On unchanged, fully cached inputs the second refresh should report zero scans and no publication. Check a previous dataset, flags and Properties. Enable-all includes newly eligible IDs. Explicit allowlists require a separate access decision. Do not precreate directories, move FITS, regenerate approvals or reimport existing observations.

### Rollback

Quiesce writes and save results. Stop and refresh with the new version, resolve any pending transactions there, and preserve the current state and backups. Restore the recorded checkout and matching external registry, if applicable. For a clean checkout use `git switch --detach "$previous"`, repeat the locked sync and dependency checks above, then start, check status, refresh and check status again. Both versions use v2. Reuse the current ZIP and let the old policy reclassify the current files. Check the original digest or operator equivalent. Newly unsupported settings return to review. Rollback preserves published observations, sidecars and history. Never restore a stale ZIP over later writes. An older v1 installation needs the [A.3.4 recovery procedure](archive-frequency-identification-a3-4.md#recovery-and-rollback).
