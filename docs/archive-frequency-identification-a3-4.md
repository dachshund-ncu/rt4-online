# Archive A.3.4 — Frequency-based transition identification

**All 481 historical transition conflicts passed the independent admission checks.** Twelve already had archive flags. The active inventory grew by 469 to **59,201**. Of 34 affected X-band collections, two support joint analysis over the full active selection. The other 32 combine two rest settings 270 Hz apart. Their numerical safeguards remain in effect.

The [observation audit CSV](archive-transition-audit-a3-4.csv) gives one row per former transition conflict. This run used the local `/home/michu/Data/metvar_archive/fits_sources` tree read-only on 21 December 2026. All indexes, launcher state and transaction tests used private scratch space. Tests that wrote observations or sidecars used disposable copies. No production service was accessed.

## Identification and provenance

The [A.3.3 baseline](archive-filename-compatibility-a3-3.md) used the literal HDU 1 MOLECULE as a registry key. It then tested the frequency and directory against the selected rule. All 481 affected files say `CH3OH 6668` but declare both FREQ and RESTFRQ as 12,178,594,730 Hz in HDU 1. This produced both an out-of-range rejection and a wrong-directory rejection. None supplies other rest declarations in either HDU.

The [shared resolver](../src/rt4_online/transitions.py) implements `fits-rest-frequency-v1`. The top-level keys of [transitions.yaml](../configs/transitions.yaml) are canonical transition IDs and display labels. At A.3.4 the three inclusive ±16 MHz ranges were unchanged. [RT4-009](archive-transitions-rt4-009.md) retains them and adds 13 narrower ranges.

| Canonical transition | Minimum Hz | Maximum Hz | Required directory |
| --- | ---: | ---: | --- |
| CH3OH 6668 | 6,652,518,000 | 6,684,518,000 | m_band |
| CH3OH 12178 | 12,162,595,000 | 12,194,595,000 | x_band |
| H2O 22235 | 22,219,080,000 | 22,251,080,000 | k_band |

1. [Read and validate the FITS](../src/rt4_online/archive_pilot.py) with the locked SALSA 0.3.0 reader. HDU 1 FREQ in Hz supplies the effective REST. Keep required MOLECULE, OBJECT and time cards. Missing or malformed mandatory data, duplicate selected cards, HDU contradictions, invalid or nonpositive frequencies, incomplete extension hand pairs and polarization grid conflicts still block admission. Compare supplied FREQ, RESTFRQ, RESTFREQ, FREQ1 and FREQ2 in both HDUs against effective REST within 10⁻⁵ Hz. A redundant declaration cannot substitute for FREQ.
2. Find every range containing FREQ, respecting any exact `accepted_frequencies` subset. Zero matches or multiple matches withhold the observation. The registry logs overlapping names and a witness frequency, including shared endpoints. Unambiguous parts of overlapping ranges stay usable. Ordering, nearest nominal frequency, MOLECULE and location never break a tie.
3. For the unique match, apply any `legacy_frequencies` restriction on extension polarization rest cards, then check `sub_cat`. A directory discrepancy blocks admission. Filenames, source names, receiver, observing bandwidth, FRQ_BEG/MID/END and RAW RDECL1/2 have no role in identifying a line.
4. Compare the literal declaration with the canonical label for display. A different known name, UNKNOWN, arbitrary historical text or different case produces **Historical MOLECULE declaration differs**. No FITS data, scientific metadata or source paths change.

For example, `49.482-0.402/x_band/xw51_59368249_AVR.fits` retains OBJECT `w51` and both the filename and MOLECULE diagnostics. The catalogue reports the count for the selected membership before flags. **Observation Properties** shows the following fields alongside the original cards and registry digest.

| Field | Value |
| --- | --- |
| Identified transition | CH3OH 12178 |
| Original MOLECULE | CH3OH 6668 |
| Rest frequency | 12178594730 Hz |
| Identification | FITS rest frequency |
| Diagnostic | Historical MOLECULE declaration differs |

## Archive and viewer boundaries

[Live discovery](../src/rt4_online/archive_live.py) and new inventories record `header.MOLECULE`, `identified_transition`, `rest_frequency_hz`, `identification_method`, `identification_policy`, `transition_digest` and any `warnings` separately. The stable ID remains the hash of the exact OBJECT and canonical transition pair. A collection combines enabled IDs within the same source directory, band and transition. Search and the transition selector use the canonical name. Physical source identity remains unverified.

[Ingestion](archive-ingestion.md) uses the same evidence for existing destinations, new sources, missing bands and additional transitions in a shared directory. Picker, drop and SSDDR Online snapshots show the identified line, Hz and differing declaration before confirmation. The SSDDR reducer and its RAW registry are unchanged. Exact-byte duplicates still take precedence. Time matching and [controlled replacement](archive-replacement-a3-report.md) use the canonical pair and exact UTC identity. Replacement also requires a unique authorized target, matching DATE-OBS, separate confirmation and a verified backup. Original and incoming headers remain available for comparison. A.3.3 filename differences are informational in live discovery. New submissions keep their stricter filename review. Local and shared sidecar scope and exact basename matching are unchanged.

[Viewer loading](../src/rt4_online/datasets.py) verifies the archive bytes, MJD, original declaration and effective frequency. The live reader checks each member against its generation's registry. Only a consistent canonical identity, policy and digest across the entire selection allow [series_warnings](../src/rt4_online/api/services.py) to use archive identity for its label check. Standalone uploads and legacy pins without this evidence retain their original text comparison. Session exclusions preserve the verified identity.

Native analysis still checks units, radio LSRK, polarization grids and REST. SALSA permits 100 Hz relative to the reference for historical comparisons and 10⁻⁵ Hz between explicit hand settings. Shared matrices also require matching channel counts and ordered velocity centers within 10⁻⁶ km/s. SALSA FitsCube already checks these numerically. No change to SALSA, interpolation, resampling, snapping, velocity adjustment or conversion was needed.

## Full inventory reconciliation

The pre-change refresh at `a00d346` reused 59,692 entries, decoded zero and left the A.3.3 ZIP unchanged. It matched every requested baseline count.

| Measure | A.3.3 | A.3.4 | Change |
| --- | ---: | ---: | ---: |
| FITS observations | 59,692 | 59,692 | 0 |
| Eligible before flags | 59,024 | 59,505 | +481 |
| Excluded by archived flags | 292 | 304 | +12 |
| Active after flags | 58,732 | 59,201 | +469 |
| Review files | 668 | 187 | −481 |
| Frequency and band conflicts | 481 | 0 | −481 |
| Cross-directory OBJECT conflicts | 187 | 187 | 0 |
| Per-OBJECT datasets | 420 | 423 | +3 |
| Logical collections | 364 | 366 | +2 |
| One / two / three OBJECTs | 310 / 52 / 2 | 311 / 53 / 2 | +1 / +1 / 0 |
| Visible source directories | 331 | 331 | 0 |
| Withheld datasets | 0 | 0 | 0 |
| Flag review items | 52 | 43 | −9 |

All 420 original dataset IDs retained all prior members. Of these, 388 kept identical membership and 32 gained observations. X-band grew from 305 to 786 eligible observations and from 27 to 39 exclusions. M-band retained 58,677 eligible and 264 excluded. K-band retained 42 eligible and one excluded. The new IDs are all X-band.

| OBJECT | Source directory | Eligible | Excluded | Collection effect |
| --- | --- | ---: | ---: | --- |
| s252 | 188.946+0.886 | 85 | 0 | New X collection |
| x133p94 | 133.947+1.064 | 2 | 0 | New X collection |
| w51 | 49.482-0.402 | 1 | 0 | Joins the existing xc49p489 X collection |

All previous observation fields, original digests, spectral hashes, timestamps and archive exclusions agreed. The entire validation cache was byte-identical across the old, migrated and cold generations. All 140 sidecar digests matched. The remaining flag advisories cover 35 shared scopes without a match for a given candidate and eight unmatched-name reports, down from 17. There are now 1,835 admitted filename discrepancies, including the recovered w51 file.

The 187 remaining files have the same paths and reasons. OBJECT `g45p47` occurs under `45.467+0.053` (167) and `45.473+0.134` (8). OBJECT `hh4` occurs under `183.721-3.661` (3) and `183.721-3.662` (9). The PI must resolve those associations from observing records. No frequency decision can resolve a source conflict.

## Scientific checks and observer workflow

The [audit script](../tests/audit_archive_transitions.py) submitted all 34 full active selections to the application's archive open route. It compared each recovered member of the original selection, including the 12 archived exclusions, to an independent SALSA read and a direct SHA-256 of the original FITS. All 481 matched exactly in basename, OBJECT, MOLECULE, UTC ISO, MJD, effective REST, unit declarations, channel count, native velocity, sample types, missing masks and I, V, LHC and RHC arrays. This covers **985,088 samples per polarization**, 2,048 channels per recovered observation.

| Full active selection | Collections | Viewer open | Native analysis | Matrix |
| --- | ---: | --- | --- | --- |
| s252 and x133p94 | 2 | Success | Success | Success |
| Single-OBJECT collections with both settings | 31 | Success, individual spectra available | transition_mismatch | incompatible_grid |
| w51 plus xc49p489 | 1 | HTTP 422, transition_mismatch | transition_mismatch | incompatible_grid |

In total, **33 opens succeeded**, two full selections passed native analysis and two passed matrix analysis. The multi-OBJECT open validates joint compatibility before replacing the workspace. Both w51 and xc49p489 opened separately using **Object filter**. For the rejected union the audit also called the application loader and both services on the identical membership and flags outside HTTP. Zero full active collections would have failed solely on text. A synthetic archive with five different declarations and matched grids passed both operations. The standalone comparison retained its label rejection.

Every mixed collection contained 12,178,594,730 and 12,178,595,000 Hz. The 270 Hz separation exceeds the legacy allowance. All 32 also exceeded the velocity tolerance, with maximum offsets from the first active epoch ranging from 0.0000010915 to 29.5365 km/s. The CSV includes per-collection outcomes, active frequencies and maximum offsets. Its `same_hz_*` columns describe a session selection at the recovered observation's Hz with archive exclusions retained. Empty rest-card cells indicate absent cards. All rows are eligible, with an empty independent blocker field. `archived_flag` is separate.

| Session selection | Tested | Native passes | Matrix passes |
| --- | ---: | ---: | ---: |
| 12,178,594,730 Hz only | 34 | 34 | 14 |
| 12,178,595,000 Hz only | 32 | 32 | 32 |

The 20 historical subsets that fail matrix checks have maximum native channel offsets of 24.6163–29.5365 km/s. Use **Flags** to find entries by Hz, exclude the other setting and choose **Use in session**. Keep the existing archived exclusions. Firefox showed 157 active out of 164 for xcepa, reported the mixed REST conflict and rendered the 133 historical epochs after session selection. Its native plots work even though that subset cannot supply a common matrix. The PI should review the original tunings and reduction provenance before considering any future combined-grid analysis. No automatic adjustment is authorized by this phase.

## Migration and performance

The normalized registry SHA-256 remained `cae7c3ac6780587c247f0f89888f565ba5908da325d31f7065241c7365d89c1d`. The registry document and digest are stored separately from the identification policy. A normal refresh can read `rt4-live-index-v1`, reclassify from sufficient cached evidence, verify inputs and atomically publish `rt4-live-index-v2`. Unknown or invalid scientific evidence still needs validation. The new format prevents older readers from silently applying the old interpretation. Changes to the registry or the policy trigger a fresh classification. A simultaneous registry or index change aborts an ordinary publication.

| Local refresh | Elapsed s | Decoded | Reused | ZIP publication s |
| --- | ---: | ---: | ---: | ---: |
| First upgrade from A.3.3 | 5.703 | 0 | 59,692 | 1.559 |
| Next unchanged refresh | 3.257 | 0 | 59,692 | 0 |
| Cold full scan | 108.235 | 59,692 | 0 | 1.679 |
| Next cold-index refresh | 3.135 | 0 | 59,692 | 0 |

Single-run wall times use a monotonic clock around `archive_live.refresh`. Publication includes writing and syncing the staged ZIP and committing the replacement. Both unchanged scans skipped publication. No cached frame checks were needed. All dataset documents, cache and review bytes matched the independent cold scan. Index metadata agreed apart from run statistics and generation time. A second private A.3.3 ZIP passed two managed launcher refreshes with zero decodes and exactly one publication.

In the final verification run the 34 application open requests took 1.513 s total, median 21.56 ms and maximum 305.44 ms, including the rejected union. These timings exclude browser painting, initial catalogue load, follow-up science requests and independent comparison reads.

## Production upgrade

These are instructions for a later authorized rollout. No deployment was performed.

1. As the serving account, save active results and session-only work. Finish or discard staged reviews. Pause transfers and other writers. Record the deployed revision, active configuration, registry override, root, state directory, allowlists, permissions and current counts with the existing software. Run the following in the deployment checkout.

   ```sh
   ./start_archive.sh status
   ./start_archive.sh stop
   ./start_archive.sh refresh
   ```

2. Check the original version's refresh log and verify that neither `index.zip.import-pending` nor `index.zip.flags-pending` remains in the configured state directory. Resolve failures under that version before continuing. Preserve a private consistent backup of the ZIP, registry, configuration, sidecars and state including any `.history` and `.versions` files. Keep immutable manifests and approvals together. Keep the same absolute root, state directory and existing operator settings.
3. Install the approved A.3.4 checkout while stopped. Preserve the active operator registry and the same absolute `RT4_ARCHIVE_TRANSITIONS_FILE` override if used. From the updated checkout run the following.

   ```sh
   uv sync --locked --python 3.13
   uv pip check
   ./start_archive.sh start
   ./start_archive.sh status
   ./start_archive.sh refresh
   ./start_archive.sh status
   ```

4. Startup performs the upgrade. Check `refresh.log` and the private ZIP's `index.json` and `review.json`. Confirm schema v2, policy `fits-rest-frequency-v1`, the intended digest and membership. With unchanged inputs and a complete readable cache the second scan should report `scanned=0`, `cached_frame_checks=0`, `published=false`. Verify counts against the actual installation. Reopen an existing dataset and check historical flags and Properties. Explicit allowlists retain their IDs and need a separate decision for new IDs. Enable-all includes new eligible IDs automatically.

Direct installations must run `rt4-archive-refresh --root "$root" --index "$index"` against the existing ZIP before viewer startup. No ZIP deletion, new config key, reimport or snapshot regeneration is needed. A live refresh preserves open viewer revisions. A process restart ends process-local sessions. Existing immutable approvals apply to their original manifests. Newly generated manifests include identification provenance and require their own review.

### Recovery and rollback

Use `./start_archive.sh logs` and inspect the private refresh log on failure. Keep the last published ZIP, journal, retained originals and corresponding archive together. Never edit a policy marker or remove a pending journal to force startup. Use the originating software and matching state to finish recovery. A staged confirmation checks its generation and registry again. Additive recovery uses the approved registry snapshot. Replacement recovery checks its version manifest and commit marker. Flag recovery checks the matching policy, digest and transaction. Incompatible or missing journal policy blocks recovery. See [ingestion recovery](archive-ingestion.md) and [replacement recovery](archive-replacement-a3-report.md).

For rollback, quiesce writes and finish pending recovery under A.3.4 first. Save the current state and stop the pilot. Older readers require v1. With an unchanged archive, use a matching pre-upgrade ZIP and the corresponding registry and software. If writes occurred, preserve them and build a fresh private v1 index from the current files using the previous version and a separate state directory. Verify that generation before switching. Keep all newer backups, confirmed observations, sidecars and history. Reverting code cannot undo a publication.

## Verification and reproduction

The locked suite passed **559 Python tests** in 93.72 s and **17 Node tests**. No pre-existing failures were observed. [Frequency regressions](../tests/test_archive_frequency.py) cover mixed labels, shared scopes, ambiguity, contradictory evidence, unchanged-registry migration, strict joint failures, stale replacement, SSDDR staging and interruption after each kind of journal. [Registry tests](../tests/test_transitions.py) exercise endpoints, discrete policies, invalid configurations and concurrent edits.

All **17 Firefox scripts** below passed. The integrated live branch used the actual local archive. Its pinned branch used the [S.T3 disposable compatibility fixture](salsa-0-3-0-integration.md) because the original pinned tree was unavailable. The wheel and source distribution built offline. All 128 application files and the packaged registry matched. Separate clean pip and uv wheel installations passed dependency checks, all six console entry points, module startup, standalone SSDDR, seeded viewer, integrated archive and Firefox collection tests. External calibration downloads were blocked. Python 3.13.18 used locked SALSA 0.3.0 at `c199912732b4abd4a26e991a12bcd5eeaa5b806c`. Dependencies, lockfile and application version are unchanged.

Use a private v1 baseline from A.3.3 at `a00d346` for exactly the same tree, absolute root and registry. Set `before` to that ZIP. Use a new directory outside the archive. The audit creates its output exclusively. The CSV comparison requires the same archive snapshot.

```sh
umask 077
root="$HOME/Data/metvar_archive/fits_sources"
work=$(mktemp -d)
cp "$before" "$work/live.zip"
for name in live live cold cold
do
    uv run --locked rt4-archive-refresh --root "$root" --index "$work/$name.zip"
done
uv run --locked python tests/audit_archive_transitions.py --root "$root" --before "$before" \
    --migrated "$work/live.zip" --cold "$work/cold.zip" --output "$work/audit.csv"
cmp "$work/audit.csv" docs/archive-transition-audit-a3-4.csv
uv lock --check
uv pip check
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
uv build --python 3.13 --out-dir "$work/dist"
```

The Python suite here ran in an isolated Linux network namespace with loopback enabled. Use local astronomy resources and the S.T3 paths in `fixture`, `manifest`, `approvals` and `raw`. Copy-based tests need private space for the archive.

```sh
for suite in collections flags transitions replacement native_grids periodicity smoke rest \
    ssddr_bulk ssddr_automation ssddr_controls ssddr_baseline
do
    uv run --locked python "tests/browser_$suite.py"
done
for suite in archive_handoff import refresh
do
    uv run --locked python "tests/browser_$suite.py" --archive "$root"
done
uv run --locked python tests/browser_amplitude_units.py --root "$root"
uv run --locked python tests/browser_archive.py --root "$fixture" --manifest "$manifest" \
    --approvals "$approvals" --raw "$raw" --live-index "$work/live.zip" --live-root "$root"
```
