# Archive A.3.5 — Cross-directory FITS OBJECT conflicts

**Recommendation to the PI — keep all 187 occurrences in review.** The G45 evidence favors two distinct monitoring directions and a temporary label problem affecting eight observations. The two HH4 directories may be successive parts of one series. Neither interpretation has a verified scan-to-target record. The present code cannot safely express two independent destinations for one literal OBJECT and transition.

[Per-occurrence evidence](archive-object-conflicts-a3-5.csv) · [Read-only audit](../tests/audit_archive_object_conflicts.py) · [Focused regressions](../tests/test_archive_object_conflicts_audit.py) · [PI decisions](#pi-decisions)

## Scope and reconciliation

Audited on 21 December 2026 in RT4 Online 0.5.0. HEAD was exactly `24dbb6040f2fee5e44a464cb35c586e1705c6706`. The checkout was clean at entry. CPython 3.13.18 used locked NCU-SALSA 0.3.0 at `c199912732b4abd4a26e991a12bcd5eeaa5b806c`. The [registry](../configs/transitions.yaml) had normalized SHA-256 `cae7c3ac6780587c247f0f89888f565ba5908da325d31f7065241c7365d89c1d`, policy `fits-rest-frequency-v1`, live schema `rt4-live-index-v2`.

The input was `/home/michu/Data/metvar_archive/fits_sources`. Cold refreshes used fresh private scratch directories. The experiments never published hypothetical memberships. No operational state, remote service, archive writes, production edits or dependency changes were involved.

| Measure | [A.3.4](archive-frequency-identification-a3-4.md) | Reproduced | Change |
| --- | ---: | ---: | ---: |
| Supported FITS paths | 59,692 | 59,692 | 0 |
| Eligible before flags | 59,505 | 59,505 | 0 |
| Excluded by archived flags | 304 | 304 | 0 |
| Active after flags | 59,201 | 59,201 | 0 |
| Review files | 187 | 187 | 0 |
| Frequency or band blockers | 0 | 0 | 0 |
| Per-OBJECT datasets | 423 | 423 | 0 |
| Logical collections | 366 | 366 | 0 |

All 59,692 files decoded on the initial cold scan. There were 140 sidecars, 43 flag advisories, zero withheld datasets and zero skipped entries. The cold ZIP and the earlier disposable A.3.4 ZIP had identical member names, cache, review report and dataset documents. Only generation time and run statistics differed in the index metadata. No path drift was found.

The audit separately walks the tree with the live path grammar, directory-relative no-follow opens and private FITS copies. It checks every original SHA-256, file fingerprint and literal HDU 1 OBJECT against the cache, recomputes the directory sets and compares the two path sets in both directions. It reads the published registry, listing, member documents and sidecars, replays validation reasons for disputed files and checks every published exclusion count. Neither enumeration had an extra or missing conflict. No disputed path was published.

| HDU 1 OBJECT | Directory | Paths | Distinct original / spectral digests | Distinct UTC days | Parsed filename prefix | Warnings |
| --- | --- | ---: | ---: | ---: | --- | --- |
| g45p47 | 45.467+0.053 | 167 | 167 / 167 | 167 | g45p47 × 167 | None |
| g45p47 | 45.473+0.134 | 8 | 8 / 8 | 8 | g45p47a × 8 | Filename label disagrees with OBJECT × 8 |
| hh4 | 183.721-3.661 | 3 | 3 / 3 | 3 | hh4 × 3 | None |
| hh4 | 183.721-3.662 | 9 | 9 / 9 | 9 | hh4 × 9 | None |

All 187 have exactly one blocking reason, `OBJECT appears in multiple source directories`. All are M-band, literal MOLECULE and canonical transition `CH3OH 6668`. **Both conflicts persist within one transition. Zero paths are affected only by the global check across bands.** The eight [filename warnings](archive-filename-compatibility-a3-3.md) remain independent. There are no other application warnings or independent file blockers.

## How to read the evidence

Each CSV row is a path occurrence. Empty HDU fields mean no supplied card. The observing columns are JSON objects of the available identifiers, timestamps and producer fields. Prefix parsing uses the application's full filename pattern. The CSV keeps literal FITS values separate from the canonical transition, derived UTC MJD in days, native velocity in km/s, list matches and hypothetical exclusions. Original SHA-256 covers the entire file. The application's spectral digest covers both stored polarization columns including edges, missing masks, native velocity, channel count and unit evidence.

Across the entire cache, none of these 187 paths or 488 control paths had another exact file digest, spectral digest, exact UTC MJD or identical basename. There was no competing exact (OBJECT, transition, MJD) match. These comparisons do not rule out multiple reductions with different timestamps, tunings or spectral values. The control aliases remain outside the CSV. The script's private JSON output gives their individual paths, dates, hashes and reference joins under `controls`.

- **Target declarations.** Every disputed HDU 1 has one literal SRC_RA/SRC_DEC pair and EQUINOX 2000.0. HDU 0 lacks the target, frame, equinox, rest and pointing cards. Neither HDU supplies RADESYS or RADECSYS. No malformed sexagesimal pair or contradictory overlapping position card was found. The reader retains unusual text without carrying seconds into minutes. A synthetic 60-second field is explicitly tested. EQUINOX alone cannot establish a frame. No sky separation, positional uncertainty, common beam or catalogue identity was inferred.
- **Pointing evidence.** Only AZ and Z were available in HDU 1. Their FITS comments omit units. The table gives raw ranges in the archive's degree convention, including signed azimuths. There is no independent encoder trace, documented zero point, offset, uncertainty or co-temporal measured equatorial direction. Multiple horizontal positions at different times do not establish multiple celestial targets. The low Z of 3.169 on `g45p47_59891468.fits` deserves a log check.
- **Observing information.** All rows identify RT4, MYLOVE and SCAN_TYP FINAL. TIME agrees with DATE-OBS. No unique scan, session, project or observation ID or explicit TIMESYS is present. UTC follows the RT4 reader. The 118 AVR files have primary VERSION `-----` and the other 69 have `1.0`. UTC days and the inclusive one-hour comparison window are reproducible search bins. Neither identifies a session. The signed difference is other minus current time in seconds. `nearest_other_directory` requires the same literal OBJECT. `within_hour` searches all 675 disputed and control paths.
- **Spectral information.** Each disputed spectrum has 2,048 channels and 2 MHz bandwidth. HDU 1 FREQ equals RESTFRQ exactly. No RESTFREQ or polarization-specific rest cards were supplied. TUNIT1, TUNIT2 and BUNIT are absent. [Unit policy](archive-amplitude-unit-audit-a3-2.md) precludes assigning a calibrated scale. Native coverage uses SALSA channel centers. The Stokes I peak is the velocity of the first largest native sample, with no line fit, threshold or uncertainty estimate. It is a descriptive check only. No matrix rejection, REST comparison between epochs, gridding, calibration or resampling entered the source decision.

| Directory | Literal disputed target | AZ range | Z range | VSYS km/s | Native span km/s |
| --- | --- | ---: | ---: | ---: | ---: |
| 45.467+0.053 | 19h14m24s, 11d09m40s (93) or 11d09m43s (74) | −150.423 to 354.7333 | 3.169 to 76.7833 | 56.0 | 11.038 to 100.951 |
| 45.473+0.134 | 19h14m08s, 11d12m24s (8) | 1.1333 to 354.4667 | 41.2 to 61.5333 | 65.7 | 20.736 to 110.649 |
| 183.721-3.661 | 05h40m25s, 23d50m56s (3) | −81.124 to 133.847 | 30.809 to 61.129 | 5.0 | −39.956 to 49.956 |
| 183.721-3.662 | 05h40m25s, 23d50m56s (9) | −48.958 to 138.082 | 23.315 to 73.554 | 5.0 | −39.956 to 49.956 |

## G45 chronology and controls

The following rows retain exact label boundaries. Dates are UTC. The 21 g45p467 observations, 458 g45p47a observations and nine xc45p467 observations are **already admitted controls**. Their earlier decisions remain unchanged.

| Directory / band | Literal OBJECT | UTC interval | Count | Declination | REST Hz |
| --- | --- | --- | ---: | --- | ---: |
| 45.467+0.053 M | g45p47 | 2009-06-22 – 2015-06-23 | 93 | 11d09m40s | 6668518070 |
| same | g45p467 | 2019-11-08 – 2021-06-19 | 21 | 11d09m43s | 6668518070 |
| same | g45p47 | 2021-07-04 – 2022-02-22 | 17 | 11d09m43s | 6668518070 |
| same | g45p47 | 2022-03-15 – 2024-07-23 | 57 | 11d09m43s | 6668518000 |
| 45.467+0.053 X | xc45p467 | 2020-12-29 – 2022-05-08 | 9 | 11d09m43s | 12178594730 × 5, 12178595000 × 4 |
| 45.473+0.134 M | g45p47a | 2009-06-22 – 2016-04-19 | 168 | 11d12m24s | 6668518070 |
| same, interleaved | g45p47 | 2014-07-31 – 2014-08-26 | 8 | 11d12m24s | 6668518070 |
| same | g45p47a | 2016-04-27 – 2022-02-21 | 222 | 11d12m16s | 6668518070 |
| same | g45p47a | 2022-03-13 – 2024-07-17 | 68 | 11d12m16s | 6668518000 |

At 45.467 the M-band filename prefix stays g45p47 through the 21-record spelling change. All 21 g45p467 controls therefore carry the A.3.3 filename warning. Both M-band groups have the same RA string and 56.0 km/s setting. The median velocity of the native I maximum is 56.632 km/s for the 167 disputed files and 58.169 km/s for the 21 controls. The X control has the later position, canonical CH3OH 12178, VSYS 57.45 km/s, eight 4 MHz and one 2 MHz bandwidths. Five X controls carry the A.3.4 historical MOLECULE warning. None of the three aliases implies permission to combine bands.

At 45.473 the eight g45p47 records share the g45p47a prefix, historical RA, declination and 65.7 km/s setting. Seven occur between the g45p47a records of 18 July and 25 August 2014. The last follows on 26 August, before g45p47a resumes on 10 September. The eight native I maxima lie between 57.1935 and 57.2813 km/s. The July 18 and August 25 controls both peak at 57.2374 km/s. Spectral agreement supports comparing the observing logs. It cannot certify the target or acquisition.

The nearest cross-directory pair with literal OBJECT g45p47 is 105,252 s apart, on 15 and 16 August 2014. No same-label pair falls inside an hour. Comparing the 167 with the 458 g45p47a controls gives 36 pairs on the same UTC date and 29 within one hour, 787–2,994 s apart. This is compatible with separate successive visits. The 458 controls span 457 UTC dates, including two distinct observations on 13 February 2022. No pair has proven common acquisition identity.

## HH4 chronology

All twelve use the same literal target, hh4 prefix, 6,668,518,000 Hz REST, VSYS, width and native velocity coverage. There are no other local aliases or transitions. The three observations in 183.721-3.661 are dated 2022-09-01, 2023-03-20 and 2023-03-31. The nine in 183.721-3.662 span 2023-04-14 to 2023-08-07. The nearest epochs across the boundary are 1,211,322 s apart. The directories do not overlap in time. Native I maxima span −17.160 to 42.665 and −24.232 to 41.479 km/s respectively. These extrema carry no reliable target identification. A change in storage precision or source-list version is plausible. There is no documented rounding rule or confirmed alias.

## Project-local corroboration and limitations

The evidence paths below are relative to `/home/michu/Data/metvar_archive`. The optional `--evidence` argument supplies that directory. The CSV identifies individual list lines, catalogue candidates and reduced-file matches. Empty references mean no match by that rule. The files may share a common origin, so agreement is not independent proof.

| Source and join | Findings |
| --- | --- |
| `fits_sources/<directory>/<band>/lista`, exact basename | 131 of 167, all eight, all three and none of the nine HH4 records, respectively. The second HH4 directory has no lista. All 21 g45p467, 424 g45p47a and nine X controls appear. Presence is inventory evidence only. |
| `maser_archive_db.db`, in-memory copy, `sources.name` equal to directory | Row 258 gives g45p47, 19h14m24.15s, 11d09m43.00s, 56.0. Row 259 gives g45p47a, 19h14m07.36s, 11d12m16.00s, 65.7. Row 322 gives hh4, 05h40m25.00s, 23d50m56.00s, 5.0 for -3.662 only. No row for -3.661. The database counts of 187, 465 and 9 describe historical catalogue entries. Live counts come from the FITS inventory above. |
| `palantir_lists/`, equal literal catalogue RA and Dec tokens | `FS_M_05_TMSC.txt` lines 380–381 give sc45p467 at 57.45 and sc45p473 at 65.7. `FS_X_01_md_xband.txt` line 43 and `FS_M_06_OH_6030.txt` line 9 also use the first position and 57.45. No HH4 match. No observing dates or scan IDs bind these rows to the disputed files. |
| `sources/<directory>/<band>/<same stem>.DAT`, date and time cross-check | 110 of 167 and all eight disputed G45 epochs have an exact UTC match. All 118 preserve literal g45p47 in AVR record 12, including the eight with an a in the filename. Their position tokens and tuning agree with their respective FITS groups. The 57 later G45 and twelve HH4 files have no same-stem counterpart. Control UTC matches number 21, 390 and five for g45p467, g45p47a and xc45p467 respectively. |

AVR interpretation follows the read-only RT4SV++ reference `5c4a3b8`, `data/observation_io.cpp`, records 2, 4, 5, 11, 12 and 14. We retained the raw position, horizontal pointing and tuning tokens. The local `sources/45.467+0.053/m_band/change_MJD.py` also uses records 5 and 14 for time. No historical scripts were executed.

For the 21 g45p467 controls the same epoch tokens locate 19 `.notrot/*_norot.DAT` files and two `*_noedt.DAT` files. In all 21 pairs the first 14 tokenized records agree except record 11. The alternative products say 57.4500 where the corresponding AVR says 56.0000. The sample text also differs. These are credible alternate processing products. Their transformation, provenance and independence cannot be established from the paired files alone. Three g45p47a controls have additional noedt products with matching header tokens and first sample block text. The archive note `notatka` mentions rotation and renaming around 45.467 and questions the 47A naming. It supplies no signed mapping or scan-level evidence.

No matching per-scan observing log, executed schedule, pointing history or RAW acquisition manifest was found in the accessible project files, adjacent archive evidence or tracked viewer, SALSA, desktop and reducer fixtures. Local tar listings contained packaged reduced data and auxiliary products. The source lists, earlier DAT files, database and archive note cannot supply the missing scan IDs. No observations were assigned a permanent identity.

## Flag evidence

**No disputed row currently has an authorized dataset or flag association.** The CSV keeps `current_flag` unavailable for all 187. `scoped_flag` is a conditional result from the live sidecar logic, with each candidate confined to its own directory. A missing list, an existing list without a match and an unusable association are distinct states.

- `45.467+0.053/m_band/flagged_obs.dat` contains four names. Only `g45p47_59617466_AVR.fits` matches a local candidate, at 2022-02-07T11:11:16 UTC. This would exclude one of the 167. The 21 controls remain unflagged.
- The other three names, `g45p47a_60020444.fits`, `g45p47a_60027429.fits` and `g45p47a_60034435.fits`, exist only under **45.473+0.134**. They also appear in the first directory's lista. The local rule gives them no exclusion there or in their actual directory. Ask the PI to check the flag log for 17, 24 and 31 March 2023. Do not copy the list or transfer flags by name.
- `45.473+0.134/m_band/flagged_obs.dat` excludes one already admitted control, `g45p47a_59577674_AVR.fits`. It matches none of the eight disputed records. Neither HH4 folder has a sidecar. The historical `sources/` DAT lists apply to separate products. None of their listed names has a same-stem FITS in its local band.

## Software audit

| Boundary | Current behavior and consequence |
| --- | --- |
| [Discovery](../src/rt4_online/archive_live.py) and [grouping](../src/rt4_online/archive_pilot.py) | `scan` records every available literal OBJECT location before admission, even across bands and rejected rows. `group_observations` adds the global location blocker while retaining other reasons. Passing rows group by OBJECT and canonical transition. `dataset_id` hashes compact JSON of that pair. The ID contains no directory information. |
| [Index and authorization](../src/rt4_online/archive_live.py) | `publish` writes one listing and one dataset document per ID. The band path comes from the first observation. `LiveArchive._read_generation` checks the pair hash and the published allowlist. Splitting groups without a new key leaves duplicate document names and one mapping slot per pair. A live allowlist cannot specify which directory was intended. |
| [Selection](../src/rt4_online/archive.py) and [open](../src/rt4_online/main/routes.py) | `ApprovedDataset.location` loses its source component on a mixed entry. `collection_key` is then absent. `select_archive` checks a common key and disjoint paths for a union, but a single authorized ID returns the entire entry. `open_archive` and `admit` run the extra multi-alias physical check for ArchiveCollection. A merged single ID would bypass that particular union check. Analysis services still enforce numerical safeguards. |
| [Matching](../src/rt4_online/archive_matching.py) | `identity` adds exact SALSA UTC MJD to the pair. `Inventory` counts all usable occurrences, including withheld rows, and maps only enabled members to replacement targets. `destination` rejects multiple bands or source folders. `propose` separately rejects a label with multiple locations. `classify` distinguishes original bytes, destination, time and spectral evidence. A time match can display Possible re-reduction while the location blocker remains. |
| [Historical and new destinations](../src/rt4_online/archive_sources.py) | `History` checks original keys, single folders, hashes, equal-time ties and prior flag presence. `new_groups` uses that evidence, existing locations, scoped band rules and reviewed names. There is only one historical band slot per key. A previous single-folder record cannot authorize a second folder. `source_coordinates` requires explicit frame evidence. |
| [Staging](../src/rt4_online/archive_staging.py) and [additions](../src/rt4_online/archive_import.py) | `Imports.review` binds eligible IDs and destinations to the batch and generation for direct and SSDDR submissions. `confirm` accepts only reviewed entries. `publish` checks the generation and registry, reclassifies, verifies approvals and performs preflight under the locks. Neither the filename nor a client-supplied path can resolve the dispute. |
| [Replacement](../src/rt4_online/archive_replacement.py) | `Inventory.replacement` requires one indexed and incoming occurrence, an eligible status, a destination and identical DATE-OBS. `Imports.replace` and `publish` recheck the selected destination, previous hash, registry, permission and generation. `backup` and `validate_generation` retain the original and bind the dataset key, path and new digest. A future scoped ID must survive this entire path and recovery. |
| [Flags](../src/rt4_online/archive_write.py) and [session selection](../src/rt4_online/flags.py) | `live_flags` and `associate_flags` choose safe local or band lists. `ArchiveFlags.from_archive` associates exclusions by member path inside each list scope. `validate_selection` checks location, membership, sidecar and registry. `band_inventory` and `merged_flags` reject a partial write for a duplicated basename. `publish_flags` cannot safely treat two source directories as one band. |
| [Pinned manifests](../src/rt4_online/archive.py) | `manifest_entries` rejects duplicate requested IDs and `configured_archive` checks `entry_sha256` for the whole approved entry. Broader membership changes that digest. Existing immutable approvals retain their original scope. A live ID alone supplies no equivalent digest guarantee. |

### Removing just the location check

The in-memory negative control called the production grouper with no cross-directory locations, then replayed the actual flag policy. It yielded two merged groups for four storage scopes. **G45 would group 175 paths and then be withheld** because both directories contain lists. **HH4 would group all twelve and survive** without a unique source location. The resulting ID could select both directories through one allowlist slot. Splitting the four groups while retaining the two old hash keys would introduce two collisions instead.

The synthetic test began with a one-directory, two-member selection. A third path in another directory shared its key. With the veto active the old allowlist returned no dataset. The hypothetical merged entry let that key select all three, while the old approval digest no longer matched. An equal-time pair produced two historical candidates for one replacement identity. A unique-time member also failed to qualify because the destination was ambiguous. A real scratch staging review blocked a new upload and a revised observation, both confirmations returned HTTP 422, and the index and inputs stayed unchanged. The flag validator independently rejected a mixed-folder selection. **No misrouted upload, unauthorized replacement or cross-folder flag write succeeded.** A first-match lookup or global basename rule would remove those protections.

## Decision scenarios

All counts below are projections against the same 59,692 paths. No permanent source identifier was created. A browsing preview alone changes none of the official totals. The separate-directory scenarios show what a read-only candidate catalogue could expose if the PI authorized those entries. It retains all other blockers, all 423 existing IDs and all 304 prior exclusions. The script replays live list association and records sorted path-and-SHA membership digests for the four scopes. Storage datasets remain separate even where a reviewed collection could link them.

| Assumption | Disputed paths included | Outside projection | Datasets | Collections | Eligible | Excluded | Active |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Current conservative policy | 0 | 187 | 423 | 366 | 59,505 | 304 | 59,201 |
| Separate G45 scopes only | 175 | 12 | 425 | 366 | 59,680 | 305 | 59,375 |
| Separate HH4 scopes only | 12 | 175 | 425 | 368 | 59,517 | 304 | 59,213 |
| Separate directory groups for all | 187 | 0 | 427 | 368 | 59,692 | 305 | 59,387 |
| PI affirms two G45 directions and two separate HH4 groups | 187 | 0 | 427 | 368 | 59,692 | 305 | 59,387 |
| PI affirms two G45 directions and explicitly links the two HH4 scopes | 187 | 0 | 427 | 367 | 59,692 | 305 | 59,387 |

For G45, the two additional label groups would sit inside existing M collections. The 21 and 458 control paths stay in their original datasets. For HH4, two new local groups could appear as two collections or, with explicit approval, one linked collection. The last row is a proposed identity relationship beyond current selection behavior. The inventory arithmetic makes no assertion about joint numerical eligibility. All 187 physical associations remain unresolved under display-only handling. Even confirmed aliases alone cannot authorize an automatic destination, replacement or flag publication.

## Reproduction and verification

Run in this checkout using the existing locked environment. The optional evidence root should contain the local archive database, Palantir lists and legacy products. Omit it for a FITS-only audit. Comparing to the supplied CSV requires the same inputs. Each CLI invocation creates a new private index, independently checks the tree, verifies that a second refresh publishes nothing and removes its temporary index. The CLI refuses to overwrite an existing CSV. The JSON report remains private.

```sh
set -eu
umask 077
root=/home/michu/Data/metvar_archive/fits_sources
refs=${root%/*}
work=$(mktemp -d)
mkdir -m 700 "$work/state" "$work/config" "$work/cache"
export TMPDIR="$work" UV_OFFLINE=1 UV_CACHE_DIR="$work/uv-cache"
export XDG_STATE_HOME="$work/state" XDG_CONFIG_HOME="$work/config" XDG_CACHE_HOME="$work/cache"
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1
git rev-parse HEAD
git status --short
uv lock --check
uv pip check
find "$root" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > "$work/input.before"
find "$refs/sources" "$refs/notatka" "$refs/tools" "$refs/palantir_lists" "$refs/maser_archive_db.db" \
    -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > "$work/refs.before"
for name in audit repeat
do
    uv run --locked --no-sync python tests/audit_archive_object_conflicts.py \
        --root "$root" --evidence "$refs" --scratch "$work" --output "$work/$name.csv" > "$work/$name.json"
done
cmp "$work/audit.csv" "$work/repeat.csv"
cmp "$work/audit.json" "$work/repeat.json"
cmp "$work/audit.csv" docs/archive-object-conflicts-a3-5.csv
uv run --locked --no-sync python -m pytest -q -p no:cacheprovider --basetemp="$work/focus3-pytest" \
    tests/test_archive_object_conflicts_audit.py
uv run --locked --no-sync python -m pytest -q -p no:cacheprovider --basetemp="$work/frequency-pytest" \
    tests/test_archive_frequency.py
uv run --locked --no-sync python -m pytest -q -p no:cacheprovider --basetemp="$work/suite-pytest" \
    tests/test_archive*.py tests/test_transitions.py tests/test_amplitude_units.py tests/test_handoff.py
find "$root" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > "$work/input.after"
find "$refs/sources" "$refs/notatka" "$refs/tools" "$refs/palantir_lists" "$refs/maser_archive_db.db" \
    -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > "$work/refs.after"
cmp "$work/input.before" "$work/input.after"
cmp "$work/refs.before" "$work/refs.after"
wc -l "$work/input.after" "$work/refs.after"
sha256sum docs/archive-object-conflicts-a3-5.csv "$work/input.after" "$work/refs.after"
```

Two fresh index builds produced byte-identical CSV and JSON outputs. Both second refreshes reported `published=false`. The supplied 187-row CSV matched both runs, with SHA-256 `8bdd5f8674a22065c8e0d0cfac94e49918780b4ab1e18c8e067a576e188248e5`.

The sorted path and SHA-256 manifests matched byte for byte before and after the audit for **60,174 archive files**, including all 59,692 FITS files and 140 flag sidecars. The **49,610 supporting files** also matched across the final two runs. The respective manifest SHA-256 values were `e88781c4acf905a292bb2dd204a9efa1f6d55e32a172deafce2da29ce870a22f` and `6ed614795b86d707597cad669f3afcd2ee2da7407f108d9f3a2732a7c8cb2765` with the absolute paths above.

The focused tests passed **8/8** in 0.93 s. A.3.4 frequency handling passed **10/10** in 1.55 s. The combined run, including those tests, passed **349/349** in 22.25 s with zero skips, failures or warnings. An initial new test caught a missing malformed-sidecar diagnostic in the audit summary. The audit now retains list errors without dataset IDs. An earlier run warned about a missing private Astropy configuration directory. The final commands create it first. No existing test changed. The lock and installed dependency checks passed. Browser, package and unrelated application suites were outside this read-only audit.

## Smallest follow-up after PI review

1. Keep admission unchanged. If requested, expose a read-only **review** view by exact directory, band, literal OBJECT and canonical transition. Include original paths, hashes, dates, warning counts, conditional flag matches and a PI evidence reference. Do not route these rows through live open, upload, replacement or persistent flag controls.
2. After written decisions, bind approved scopes to explicit source identifiers with reviewer, date, evidence, membership digest and version. Keep directory-scoped storage identities distinct from any approved cross-directory scientific link. Preserve existing IDs for unaffected entries, never extend old allowlists or pins implicitly and require new approval when scope changes.
3. Before any later write enablement, test collision-free IDs, exact UTC ties, disabled or changed aliases, stale confirmations, history and journal recovery, immutable approvals, cross-band labels, overlapping basenames, local versus shared sidecars and unchanged open revisions. Retain the A.3.3 filename, A.3.4 frequency and native versus shared-grid tests. REST compatibility remains a separate A.3.6 question.

## PI decisions

| Literal label | Established | Still uncertain | Safest provisional handling | Decision and minimum records requested |
| --- | --- | --- | --- | --- |
| **g45p47** | 167 and eight records have different target strings, velocity settings and storage histories. The eight agree with local g45p47a controls in direction and tuning. Their original AVR labels also say g45p47. | Whether the eight used the second target, whether the 21 g45p467 controls represent a renaming or processing change, and which direction the three misplaced-looking flags concern. | Keep 175 in review. Preserve both directories, the 21 controls and all flags. | **Should the 167 belong to the 45.467 monitoring direction and the eight to a distinct 45.473 direction under a scoped g45p47 alias?** Retrieve scheduled targets, scan IDs, pointing/offset logs and reduction records for 2014-07-31 and August 2, 3, 8, 9, 16, 20 and 26, with July 18 and August 25 controls. Check the August 15 first-directory visit, 2019-11-08, 2021-06-19 and 2021-07-04 naming boundary, 2022-11-08 pointing and March 2023 flag log. Use the CSV for exact UTC and file hashes. |
| **hh4** | Three earlier and nine later epochs have the same literal target and tuning, separated in time. Only -3.662 has a database row. | Whether a historical directory spelling changed or two intentionally distinct programs share a label. Frame, executed pointings and scan IDs are missing. | Keep twelve in review in two scopes. No automatic union or write destination. | **Do both HH4 directories represent one continuing monitoring source, and if so which directory, if any, may accept future submissions?** Retrieve both source-list versions, scan IDs and executed coordinates for 2022-09-01, 2023-03-20, March 31 at 12:33:26 UTC and April 14 at 13:02:08 UTC, plus the 2023-08-07 endpoint and any directory-change record. |
