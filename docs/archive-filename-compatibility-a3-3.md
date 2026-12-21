# Archive A.3.3 — Historical FITS filename compatibility

The inventory below describes A.3.3 at `a00d346`. [A.3.4](archive-frequency-identification-a3-4.md) reconciles all 481 frequency conflicts, including the `xw51` filename discrepancy. Use its upgrade instructions for the current software.

**The live archive recovered 1,834 observations across 19 source directories.** Four carry existing archive flags, so 1,830 join normal active analysis. Nine other filename discrepancies still have independent blockers. No observation was renamed, moved or assigned a physical source identity.

This audit used the local `/home/michu/Data/metvar_archive/fits_sources` tree read-only on 21 December 2026. All generated indexes, launcher state and write tests used disposable storage. The software remains RT4 Online 0.5.0 with the locked NCU-SALSA 0.3.0. No remote installation was accessed.

## Inventory and refresh

The baseline is an A.3.2 index checked against the unchanged tree with revision `0dc1067`. It reproduces the [A.3.1 review breakdown](archive-unified-source-loading-a3-1.md#read-only-inventory-on-21-december-2026). Counts refer to file occurrences. A dataset is keyed by literal OBJECT and transition. A collection groups eligible datasets by source directory, registered band and verified transition.

| Measure | Before | First upgraded refresh | Next unchanged refresh |
| --- | ---: | ---: | ---: |
| Total FITS observations | 59,692 | 59,692 | 59,692 |
| Eligible before flags | 57,190 | 59,024 | 59,024 |
| Excluded by archived flags | 288 | 292 | 292 |
| Active after archived flags | 56,902 | 58,732 | 58,732 |
| Recovered relative to baseline | 0 | 1,834 | 1,834 |
| Additional active observations | 0 | 1,830 | 1,830 |
| Review files | 2,502 | 668 | 668 |
| Excluded solely by filename | 1,834 | 0 | 0 |
| Reviewed files with a filename discrepancy, all causes | 1,843 | 9 | 9 |
| OBJECT in multiple directories, including 8 discrepancies | 187 | 187 | 187 |
| Frequency and band conflict, including 1 discrepancy | 481 | 481 | 481 |
| Per-OBJECT datasets | 401 | 420 | 420 |
| Logical collections | 363 | 364 | 364 |
| Collections with multiple OBJECT values | 38 | 54 | 54 |
| Directories containing FITS / visible directories | 333 / 331 | 333 / 331 | 333 / 331 |
| Directories with discrepancies / with recoveries | 21 / 0 | 21 / 19 | 21 / 19 |
| Withheld datasets / flag review items | 0 / 35 | 0 / 52 | 0 / 52 |
| Incremental refresh, seconds | 3.909 | 7.616 | 3.984 |
| Reused spectra / freshly decoded FITS | 59,692 / 0 | 59,692 / 0 | 59,692 / 0 |
| Cached files staged once for frame checks | — | 1,843 | 0 |
| Published new ZIP | No | Yes | No |

The two independent review categories are disjoint here. The nine remaining discrepancies are included in those categories. The original split was 179 location conflicts alone, eight with filename differences, 480 transition and band conflicts alone and one with a filename difference.

The table reports single local wall times around `archive_live.refresh` using a monotonic clock. The upgraded scan spent 1.811 seconds publishing the ZIP. No FITS or flag file was added, removed or modified. A separate cold scan decoded 59,692 spectra, reused zero and took 121.528 seconds. Its next refresh reused all 59,692 in 3.189 seconds. The migrated and cold ZIPs had identical dataset documents, validation cache and review report byte for byte. Index metadata agreed apart from generation time and run statistics.

Every previously eligible observation retained its complete record and exclusion status. Of 401 prior dataset documents, 399 were byte-identical. Two gained observations, `g69p52` from 265 to 449 and `g30p791` from 49 to 50. Nineteen additional literal OBJECT values gained datasets. The resulting 364 collections comprise 310 with one label, 52 with two and two with three. The new M collection in `45.467+0.053` shares a directory with an existing X collection.

## What the discrepancies mean

The [group audit CSV](archive-filename-groups-a3-3.csv) lists all 23 groups in 21 directories. Each row records the band, declared MOLECULE, parsed prefix, literal OBJECT, already eligible labels in that same collection, first and last UTC timestamps, recorded positions and frequencies of occurrence, earlier accepted positions, an original basename, counts and surviving blockers. Empty prior labels mean there was no earlier eligible dataset for that exact group. A MOLECULE with blockers is a declaration awaiting validation.

The following spelling categories are exclusive. They describe the strings only and play no role in admission.

| Observed pattern | Files | Recovered | Examples, filename label → OBJECT |
| --- | ---: | ---: | --- |
| Only case differs | 0 | 0 | Covered by a disposable case variant |
| Coordinate-like digits change | 1,218 | 1,218 | g111p25 → g111p24, g69p540 → g69p52 |
| One coordinate-like label extends the other | 407 | 407 | g25p411 → g25p41, g36p70 → g36p704 |
| Leading text added or removed | 143 | 142 | g358p00 → mg358p00, xw51 → w51 |
| Trailing text added or removed | 17 | 9 | cepa → cepa_l, g45p47a → g45p47 |
| Different naming systems or unrelated names | 58 | 58 | w49n → g43p16 |
| Total | 1,843 | 1,834 | |

All 1,842 M-band discrepancies declared `CH3OH 6668` with `FREQ` 6,668,518,070 Hz. Eight fail the separate location check. The single X-band discrepancy declared that same line at 12,178,594,730 Hz and failed both transition and band validation. The affected dates span 2009-06-24 through 2021-06-19 UTC.

The existing [parser](../src/rt4_online/archive_pilot.py) recognized 59,650 filenames. It expects a prefix without underscores, an underscore and either six to eight digits with optional `_AVR`, or five digits followed by `noedt`, then `.fits`. It recognizes those literal suffixes case-insensitively and compares the extracted prefix exactly. Embedded underscores, other suffixes and different digit lengths can prevent extraction. All 42 unparsed names here are K-band files with nine digits, for example `g111p25_576199616.fits`. No new spelling rule, inferred epoch or fallback OBJECT was introduced.

### Largest recoveries

Counts aggregate by source directory, including both recovered labels in `36.705+0.096`. These examples all belong to M-band `CH3OH 6668`.

| Directory | Recovered | Original filename | Original OBJECT |
| --- | ---: | --- | --- |
| 111.255-0.769 | 672 | g111p25_55006637_AVR.fits | g111p24 |
| 69.539+0.975 | 184 | g69p540_57229235_AVR.fits | g69p52 |
| 25.411+0.105 | 158 | g25p411_55012005_AVR.fits | g25p41 |
| 59.783+0.065 | 137 | g59p783_55008245_AVR.fits | g59p78 |
| 358.93-0.03 | 128 | g358p00_58513341_AVR.fits | mg358p00 |
| 31.581+0.077 | 66 | g31p581_55020074_AVR.fits | g31p585 |
| 24.329+0.144 | 64 | g24p329_55011016_AVR.fits | g24p33 |
| 23.207-0.377 | 63 | g23p207_55009062_AVR.fits | g23p208 |
| 36.705+0.096 | 63 | g36p70_55007112_AVR.fits and g36p70_57445477_AVR.fits | g36p704 (49) and mg36p70 (14) |
| 43.149+0.013 | 58 | w49n_55014160_AVR.fits | g43p16 |

### Source evidence and decisions for the PI

All 1,843 affected extensions supplied SRC_RA, SRC_DEC and EQUINOX 2000.0. Neither HDU declared RADESYS or RADECSYS. The primary headers had no source coordinates or equinox. Equinox alone does not establish a reference frame. The audit compared literal SRC_RA, SRC_DEC and EQUINOX triples, preserving signs, padding and unusual values. No affected triple appeared in another source directory. No angular threshold, coordinate transformation, pointing match or reassignment was used.

Among recovered files, 544 matched an earlier eligible position in the same collection exactly, 1,269 had different recorded triples and 21 had no earlier eligible M collection for comparison. Position differences across epochs warrant scientific review. An exact match does not establish physical identity either. All eight blocked `g45p47a` filenames have a position already seen in their local collection.

**Still excluded pending independent resolution**

- The literal OBJECT `g45p47` occurs under both `45.467+0.053` (167) and `45.473+0.134` (8). All eight in the latter directory carry the `g45p47a` prefix, for example `g45p47a_56869840_AVR.fits`. The PI must resolve the conflicting associations. The other cross-directory label, `hh4`, occurs under `183.721-3.661` (3) and `183.721-3.662` (9).
- All 481 frequency and band conflicts remain in review. In particular, `49.482-0.402/x_band/xw51_59368249_AVR.fits` declares OBJECT `w51`, MOLECULE `CH3OH 6668` and FREQ and RESTFRQ 12,178,594,730 Hz. That frequency falls outside the configured 6,652,518,000–6,684,518,000 Hz range. The line requires `m_band`. Resolve the original transition evidence before any correction or move.

**Recovered for monitoring, physical interpretation still open**

- Compare the 58 `w49n` filenames with OBJECT `g43p16` against observing logs before treating the two names as the same target. The recorded position `19h10m14s 09d06m16s` differs from both earlier `w49n` positions. The 672 `g111p24` files also contain two position declarations, neither equal to the prior `g111p25` triple. Use **Object filter** for separate analysis.
- Check the 21 `g45p47` filenames whose OBJECT is `g45p467` against the observing log. This distinct OBJECT occurs only in `45.467+0.053`. Its position also appears in the local X-band data and some blocked `g45p47` records. The new M collection leaves all 175 conflicted `g45p47` records excluded.
- Review historical shorthand such as `g358p00` and `mg358p00` in `358.93-0.03`, the `cepa_l` suffix and the literal `18h57m60s` RA in `36.705+0.096`. The latter occurs in 14 recovered `mg36p70` observations and prior `g36p70` data. No spelling or position was normalized. The CSV identifies all other changed positions for follow-up.

## Admission and operator diagnostics

The [shared reader](../src/rt4_online/archive_pilot.py) still reports `Filename label disagrees with OBJECT` when a recognized prefix differs from the SALSA source name. Only the [live scanner](../src/rt4_online/archive_live.py) moves that exact finding from `reasons` to `warnings`. It handles both fresh and reused results. The old cache row is left intact for comparison so the existing publication mechanism detects the change. The new cache, accepted observations and any remaining review entries retain the prefix and warning. Review entries retain their independent reasons.

Before admitting a discrepant filename, the scanner checks conflicting source coordinates or equinox between the two HDUs and contradictory RADESYS or RADECSYS values within the file. Old indexes lack both frame keywords. On the first refresh, the scanner stages just those cached discrepancies through the normal no-follow reader, checks each original SHA-256 and reads the two FITS headers. It reuses the saved SALSA result, UTC MJD, spectral digest and other scientific evidence. New files supply the frame cards during the normal read. Later unchanged refreshes skip this work. Missing frame declarations remain unknown.

The ordinary FITS, OBJECT, timestamp, REST, polarization, band and path checks still apply. Registry decisions and cross-directory OBJECT locations are recomputed over the inventory, then eligible groups undergo flag association. A filename cannot populate missing metadata or authorize a destination. Active collections still pass the viewer's native grid and [unit compatibility](archive-amplitude-unit-audit-a3-2.md) checks. An index refresh leaves existing viewer revisions intact.

The **Archive** summary shows **Filename labels differing from OBJECT** only when the selected aliases contain discrepancies. This count includes archived exclusions. **Object filter** updates it locally. In **RT4SV++ Online → Observation Properties**, inspect **Filename label**, **Archive provenance** and the original **OBJECT**. The filename diagnostic has no dialog or repeated plot notification.

### Flags, ingestion and immutable snapshots

All 140 `flagged_obs.dat` digests were unchanged. In `111.255-0.769/m_band`, the `g111p24` data retain four exclusions by original basename.

- `g111p25_56800741_AVR.fits`
- `g111p25_56836548_AVR.fits`
- `g111p25_57032005_AVR.fits`
- `g111p25_57299327_AVR.fits`

Flag review items count associations, so additional eligible aliases can increase the total without a sidecar change. Shared scopes with no match for a candidate rose from 18 to 35, unmatched-name reports from 16 to 17 and scopes without a local candidate fell from one to zero. No dataset was withheld here. Ambiguous, unreadable and unsafe scopes retain the existing safeguards. Session changes are local. Only a separate authorized, confirmed publication can edit a list.

[Upload review](archive-ingestion.md) still checks filename discrepancies for staged picker, drop and SSDDR inputs, including new sources. Recovering a file makes its original evidence available to the existing duplicate and [replacement](archive-replacement-a3-report.md) checks. A collision, matching spelling or shared collection grants no overwrite permission. A valid replacement still requires a unique authorized identity, confirmation, unchanged evidence and backup. It retains the original path and flag key.

The dry-run snapshot initializer still treats mismatches strictly. No approval file, manifest format, approval digest or pinned membership changes. Operators with explicit live allowlists can review newly eligible IDs individually. Two previously enabled live IDs can gain members as described above. Immutable publications should keep their separate pinned tree and approvals.

## Production upgrade

1. Save open viewer and SSDDR work and finish pending imports, replacements and flag publications. A process restart ends browser workspaces. Keep the existing operator file, `RT4_ARCHIVE_ROOT`, `RT4_ARCHIVE_STATE`, private `index.zip`, journals, history, versions and transition registry together. Keep the original data and flag lists in place.
2. As the serving account run `./start_archive.sh stop` before updating the checkout and environment. With the updated checkout in place, run the following from the repository.

   ```sh
   uv sync --locked --python 3.13
   ./start_archive.sh start
   ./start_archive.sh status
   ```

3. Check **Archive ready**, the configuration and registry paths and the startup result in `refresh.log`. Startup performs the incremental migration. If the updated code and environment are already in place, `./start_archive.sh restart` also performs a startup refresh. No new option, ZIP deletion, snapshot initialization or reimport is needed.
4. Run `./start_archive.sh refresh` and `./start_archive.sh status` to check the next scan. With unchanged inputs and a complete readable cache, expect `scanned=0`, `cached_frame_checks=0` and `published=false`. Check the private ZIP's `review.json` for surviving blockers. Revisit Archive to see the new selection. The measured counts apply to this local tree only.

If a refresh fails, inspect `./start_archive.sh logs`, check mount and read permissions and follow the [operator recovery procedure](archive-configuration.md#refresh-migration-and-recovery). Preserve the previous generation and any pending journal. A downgrade to the old filename policy needs a compatible pre-upgrade index or a private fresh scan under the old code because the old reader cannot reconstruct its rejection from the new warning.

## Verification and reproduction

The managed launcher was tested locally using a private copy of the old ZIP, the real read-only tree, loopback and all archive write settings disabled. Its startup refresh took 6.362 seconds, followed by a 3.445 second manual refresh with no publication. Firefox opened the actual `g111p24` and `g111p25` union with 931 indexed, nine excluded and 922 active. Separate filtered browser opens showed 668 active and four excluded for `g111p24`, and nine active with none excluded for `cepa_l`. Both showed the original label and filename diagnostic in Properties.

The [reconciliation and science check](../tests/audit_archive_filenames.py) opened all 19 affected collections via the application in a private session. It checked ordinary active membership before restoring flagged members in memory for comparison. All 1,834 recovered observations agreed with independent SALSA reads in basename, OBJECT, ISO UTC, MJD, native velocity, missing-value mask and every I, V, LHC and RHC sample. This covered 3,756,032 channel samples per polarization.

The [collection benchmark](../tests/benchmark_collections.py) opened the largest multi-OBJECT collection, `cepa` and `cepa_l`. Firefox displayed linked plots for 1,860 of 1,868 observations after eight exclusions in 4.83 seconds. All 3,809,280 active samples per polarization and their velocities agreed with independent SALSA reads. The [mixed-grid export test](../tests/test_archive_collections.py) also compared CSV bytes for a recovered observation with a direct viewer upload.

The [focused tests](../tests/test_archive_filenames.py) include old-cache migration and reuse, frame and HDU contradictions, independent failures, digest and pin preservation, duplicate detection, replacement and backup, CSV export, session and permanent flags and prior viewer revisions. A simulated digest mismatch during migration left the prior ZIP intact. Write tests used disposable files and sidecars.

The complete locked Python suite passed 549 tests and Node passed 17 tests. All 17 Firefox browser scripts below passed, along with the collection benchmark. The pinned branch of the archive script used the [S.T3 disposable compatibility fixture](salsa-0-3-0-integration.md) because the original pinned snapshot was unavailable. The live branch used genuine observations. The wheel and source distribution built offline. Separate pip and uv wheel installs passed dependency, packaged file, command, startup and Firefox collection checks. External calibration downloads were blocked during verification.

Use a private working directory outside discovery. Save a copy of the live ZIP from before A.3.3 for the same unchanged tree, registry and absolute root. Alternatively build that baseline under `0dc1067` with `rt4-archive-refresh` targeting a new private ZIP. Set `before` to its path. Run the following under the upgraded checkout.

```sh
umask 077
root="$HOME/Data/metvar_archive/fits_sources"
work=$(mktemp -d)
cp "$before" "$work/live.zip"
for name in live live cold cold
do
    uv run --locked rt4-archive-refresh --root "$root" --index "$work/$name.zip"
done
uv run --locked python tests/audit_archive_filenames.py --root "$root" --before "$before" \
    --migrated "$work/live.zip" --cold "$work/cold.zip" --output "$work/groups.csv"
cmp "$work/groups.csv" docs/archive-filename-groups-a3-3.csv
uv lock --check
uv pip check
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
```

The CSV comparison requires the same archive snapshot. The audit creates its output exclusively. The Python suite here ran in an isolated Linux network namespace with loopback enabled. For the browser runs use Firefox, local astronomy resources and the S.T3 fixture paths in `fixture`, `manifest`, `approvals` and `raw`. The copy-based scripts need temporary space for the archive.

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
uv run --locked python tests/benchmark_collections.py --root "$root" --index "$work/live.zip"
uv run --locked python tests/browser_archive.py --root "$fixture" --manifest "$manifest" \
    --approvals "$approvals" --raw "$raw" --live-index "$work/live.zip" --live-root "$root"
```
