# Archive A.3.2 — Historical FITS amplitude units

**Result for RT4 Online 0.5.0.** All 59,692 local FITS observations were readable. Only 42 declare a unit. All 42 declare `K` on both hands and belong to one water collection. The other 59,650 have no effective unit. **No eligible A.3.1 collection in this snapshot triggers the reported error.** A controlled reproduction confirmed that the viewer rejected a compatible observation as soon as its partner lacked declarations.

## Audit scope and evidence

The [audit script](../tests/audit_amplitude_units.py) enumerated the local `/home/michu/Data/metvar_archive/fits_sources` tree independently of eligibility. It opened each file with the locked NCU-SALSA 0.3.0 `FitsSpectrum` reader, recorded the two effective declarations and `unit_diagnostics`, and read both original headers with fitsio in read-only mode. The script reconciled the exact set of relative paths against a private refresh of the live ZIP, including review files and archived exclusions. The refresh reused 59,692 entries. The unit census decoded every FITS independently of that cache.

The [complete directory, band, MOLECULE and OBJECT table](archive-amplitude-units-a3-2.csv) contains all 459 observed combinations, including review entries. The scan found 333 directories containing observations and 423 distinct literal OBJECT labels. Counts are by observation unless explicitly marked as card counts. Dates span 2009-06-22T15:38:42 through 2026-10-30T07:46:13 UTC.

### Literal cards and effective units

Here “absent” means the keyword was missing. The only FITS unit string found was exactly `K`, with 42 occurrences in each column, **84 cards** in total. Neither HDU had a BUNIT card. No other TUNIT cards occurred.

| HDU 1 TUNIT1 | HDU 1 TUNIT2 | HDU 1 BUNIT | SALSA Pol 1 / Pol 2 | SALSA label | Observations |
| --- | --- | --- | --- | --- | ---: |
| absent | absent | absent | null / null | undeclared | 59,650 |
| `K` | `K` | absent | K / K | K | 42 |

| Check | Observations |
| --- | ---: |
| Inspected | 59,692 |
| Declared Jy | 0 |
| Declared K | 42 |
| Other declared unit strings | 0 |
| No effective unit | 59,650 |
| One column missing only | 0 |
| Exactly one effective polarization unit | 0 |
| Effective BUNIT fallback | 0 |
| Empty or whitespace-only cards | 0 |
| Malformed declarations | 0 |
| Conflicting polarization units | 0 |
| Column versus BUNIT conflict | 0 |
| Unreadable | 0 |

All primary ORIGIN values were `TCfA` and all extension INSTRUME values were `MYLOVE`. For the 42 K observations both CALMETH cards contain the literal string `NONE` and both CALCOEF cards are present with undefined values. The other 59,650 have no CAL or GAIN keywords. Temperature, coefficient, software and instrument metadata supply no missing amplitude units.

### Observation year

| DATE-OBS year | K | Undeclared | Total |
| --- | ---: | ---: | ---: |
| 2009 | 0 | 2,307 | 2,307 |
| 2010 | 0 | 4,286 | 4,286 |
| 2011 | 0 | 4,480 | 4,480 |
| 2012 | 0 | 4,144 | 4,144 |
| 2013 | 0 | 1,852 | 1,852 |
| 2014 | 0 | 2,500 | 2,500 |
| 2015 | 0 | 3,769 | 3,769 |
| 2016 | 19 | 2,947 | 2,966 |
| 2017 | 23 | 2,942 | 2,965 |
| 2018 | 0 | 3,044 | 3,044 |
| 2019 | 0 | 3,898 | 3,898 |
| 2020 | 0 | 2,361 | 2,361 |
| 2021 | 0 | 3,692 | 3,692 |
| 2022 | 0 | 4,944 | 4,944 |
| 2023 | 0 | 7,267 | 7,267 |
| 2024 | 0 | 4,431 | 4,431 |
| 2025 | 0 | 551 | 551 |
| 2026 | 0 | 235 | 235 |
| **Total** | **42** | **59,650** | **59,692** |

### Producer and version

Dates refer to observations. A later reduction can process an earlier acquisition. The five dashes are a recorded VERSION string.

| Primary SOFTWARE | Primary VERSION | First to last observation | K | Undeclared |
| --- | --- | --- | ---: | ---: |
| MYLOVE | `-----` | 2009-06-22 to 2022-03-03 | 0 | 42,887 |
| MYLOVE | `1.0` | 2021-12-06 to 2026-10-30 | 0 | 16,763 |
| simpleSingleDishDataReductor | `Online 0.2.0` | 2016-09-13 to 2017-03-18 | 4 | 0 |
| simpleSingleDishDataReductor | `Online 0.5.0` | 2016-08-19 to 2017-07-09 | 38 | 0 |

### Transitions, sources and aliases

| Literal MOLECULE | Directory band | K | Undeclared |
| --- | --- | ---: | ---: |
| CH3OH 6668 | m_band | 0 | 58,864 |
| CH3OH 6668 | x_band | 0 | 481 |
| CH3OH 12178 | x_band | 0 | 305 |
| H2O 22235 | k_band | 42 | 0 |

The 481 CH3OH 6668 entries in x_band remain in review under the existing transition policy. Overall, 2,502 review files are undeclared. The 401 eligible entries contain 57,148 undeclared observations and 42 K observations before flags. Of 288 archived exclusions, one is K.

Only directory `111.255-0.769` contains both kinds of declaration. Only OBJECT `g111p25` spans both. Grouping by either alone would cross transitions.

| Directory | Band | OBJECT | K | Undeclared |
| --- | --- | --- | ---: | ---: |
| 111.255-0.769 | k_band | g111p25 | 42 | 0 |
| 111.255-0.769 | m_band | g111p25 | 0 | 259 |
| 111.255-0.769 | m_band | g111p24 | 0 | 672 |
| Other 332 directories | All | All remaining labels | 0 | 58,719 |

| Eligible A.3.1 collection by directory, band and verified transition | Count |
| --- | ---: |
| One consistent declared unit throughout | 1 |
| Only undeclared | 362 |
| One declared unit plus undeclared observations | 0 |
| Multiple conflicting declared units | 0 |
| **Total** | **363** |

All 38 multi-OBJECT collections were undeclared. These counts include flagged members. Removing exclusions cannot introduce another unit.

## Root cause and reproduction

[Online's series check](../src/rt4_online/api/services.py) previously put every polarization's effective value into a set and rejected `len(declared) != 1`. The singleton `{None}` passed. Both `{"K", None}` and `{"K", "Jy"}` failed with `unit_mismatch`. A single observation with only one effective polarization declaration failed too. This check preceded shared-grid mathematics. Separate paths also used the first observation's unit for whole-series labels.

- Real `111.255-0.769/k_band/g111p25_576199616.fits` from 2016-08-19T22:48:47 declares K twice. Real `111.255-0.769/m_band/g111p25_57624460_AVR.fits` from 2016-08-24T11:02:45 has neither unit. Their H2O and CH3OH transitions differ, so the transition check takes precedence. No original pair in this snapshot reproduces the unit error on the same line.
- Before the change, pairing the first water file with a disposable copy of `g111p25_576238025.fits` from 2016-08-23T18:59:33 with both TUNIT cards removed produced “Joint analysis requires consistent FITS amplitude-unit declarations.” The original second file declares K twice. The pair now loads with one K and one undeclared observation. The actual selection behind the reported failure remains unknown.

## Viewer policy and scientific limits

[Unit presentation and checks](../src/rt4_online/api/units.py) follow SALSA's mapping of Pol 1 and Pol 2 to their actual TUNIT column numbers. A nonempty stripped column string takes precedence over extension BUNIT. Missing, empty or non-string columns can fall back to a valid BUNIT. Primary BUNIT does not supply a table unit. SALSA flags non-string, non-null cards as malformed. Unit strings retain case and scale. The viewer has no list of equivalent names.

| Evidence in the selected observations | Joint behavior |
| --- | --- |
| Complete and identical declarations, including valid fallback | Use the declared unit |
| No effective units | Allow with counts and a null common unit |
| One known unit with missing observations or a missing hand | Allow with counts, incomplete coverage and a null common unit |
| Malformed metadata without a conflict | Allow with an explicit warning and no common unit, even if a fallback is effective |
| Different declared units between observations or hands, or disagreement with BUNIT | Block joint analysis with counts and the conflict reason |

Choose compatible aliases in Archive's **Object filter** if a union is refused. For an open dataset, inspect **Choose observation** for the active distribution. **Observation Properties** shows missing, empty, undefined or malformed cards, the effective source for each hand and contradictions. **Flags** lists each observation's unit. Exclude incompatible observations with **Use in session** to analyze a subset. This requires an explicit selection. Persistent flags still require a separate authorized action.

The counts refer to active observations, with a partially declared observation counted once. No values are inferred, calibrated, converted or resampled. Even one declared unit plus undeclared observations does not prove a common physical scale. Assess calibration independently before interpreting means, integrals, period searches or trends. The permission concerns missing metadata only. REST, frame, polarization and channel compatibility checks remain in force.

A selection receives a common amplitude or integrated unit only when every hand supports it. Native curve and integration tables use each observation's own unit. RMS exports distinguish mixed coverage. Legacy Desktop CSV tables without an amplitude field retain their original columns. They cannot carry per-observation unit provenance. Preserve the FITS files alongside those exports. Periodicity snapshots validate the entire trace and include unit warnings in provenance. No change was made to SALSA, calibration, ingestion, replacement or the archive index format.

## Verification

Run from the checkout with Python 3.13, the locked dependencies, Firefox, and local astronomy resources. Keep all generated data outside discovery. The audit creates new files exclusively. The following commands reproduce the census and viewer checks with a private index.

```sh
root="$HOME/Data/metvar_archive/fits_sources"
work=$(mktemp -d)
uv lock --check
uv pip check
uv run --locked rt4-archive-refresh --root "$root" --index "$work/live.zip"
uv run --locked python tests/audit_amplitude_units.py --root "$root" --index "$work/live.zip" \
    --records "$work/records.jsonl" --table "$work/grouped.csv" > "$work/audit.txt"
cmp "$work/grouped.csv" docs/archive-amplitude-units-a3-2.csv
uv run --locked python tests/browser_amplitude_units.py --root "$root"
uv run --locked python tests/benchmark_collections.py --root "$root" --index "$work/live.zip"
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
for suite in collections flags native_grids periodicity smoke rest ssddr_bulk transitions replacement \
    ssddr_automation ssddr_controls ssddr_baseline
do
    uv run --locked python "tests/browser_$suite.py"
done
for suite in archive_handoff import refresh
do
    uv run --locked python "tests/browser_$suite.py" --archive "$root"
done
uv run --locked python tests/browser_archive.py --root "$fixture" --manifest "$manifest" \
    --approvals "$approvals" --raw "$raw" --live-index "$work/live.zip" --live-root "$root"
uv build --out-dir "$work/dist" --python 3.13
for kind in pip uv
do
    UV_PROJECT_ENVIRONMENT="$work/$kind" uv sync --locked --no-install-project --no-dev --python 3.13
done
pip --python "$work/pip/bin/python" install --no-index --no-deps "$work"/dist/*.whl
pip --python "$work/pip/bin/python" check
uv pip install --python "$work/uv/bin/python" --no-deps "$work"/dist/*.whl
uv pip check --python "$work/uv/bin/python"
```

The CSV comparison assumes the same archive snapshot. The final command needs the [S.T3 disposable compatibility fixture and RAW input](salsa-0-3-0-integration.md) in the four named variables. That fixture exercises the pinned path because the historical pinned snapshot is unavailable. The live path uses the current inventory. The Python suite ran in an isolated Linux network namespace with loopback enabled to avoid interference from a pre-existing listener. Browser tests used loopback servers with external access blocked. Archive changes in tests were confined to disposable copies.

| Check | Observed result |
| --- | --- |
| Two independent audit runs | Identical JSONL records, text summaries and 459-row CSV files |
| Locked application suite | 529 passed in 102.06 s on the final run |
| Node | 17 passed |
| Offline Firefox | All 17 browser scripts above passed, plus the live collection benchmark. Full-copy refresh reused 59,692 unchanged entries after a disposable addition. |
| Standalone K series | 42 originals, including the observation excluded by the archive list, 86,016 native samples per polarization |
| Standalone K plus undeclared reproduction | Two observations, 4,096 native samples per polarization |
| Live 108.184+5.519 M, g108p18 and mg108p18 | 1,080 observations, 2,211,840 native samples per polarization |
| Disposable three-alias archive | The initial K and undeclared counts were 1 and 3. After filtering they were 1 and 2. Original 1,024 and 2,048 channel widths and archive exclusions were respected. |
| Packaging | Offline wheel and sdist built. Both pip and uv wheel installations passed dependency, startup, asset and Firefox alias checks. External calibration refresh was blocked during startup. |

[Standalone comparisons](../tests/browser_amplitude_units.py) used original FITS and independent SALSA reads in reversed input order. Membership, time ordering, native velocity, I, V, LHC, RHC, missing-value masks, header metadata and original unit sources agreed exactly. Original water FITS digests were unchanged. Firefox opened one unchanged water spectrum with two disposable variants, reported the K/Jy conflict and missing declaration, then plotted the compatible pair after a session exclusion. It verified the distribution and both Properties views. The [live collection check](../tests/benchmark_collections.py) independently compared membership, chronology, coordinates, masks and native arrays, then opened the same source in Firefox. The [API regressions](../tests/test_amplitude_units.py) also cover BUNIT, arbitrary consistent strings, missing hands, malformed declarations, conflicts, both input orders, selected epoch ranges, periodicity and row-specific exports.
