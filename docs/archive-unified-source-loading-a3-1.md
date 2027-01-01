# Archive A.3.1 — Unified source loading and observation aliases

## What changes for observers

Choose a source directory, band and verified transition. **Object filter** appears only for collections with multiple eligible FITS OBJECT values. The default **All aliases** opens the whole selection in one RT4SV++ Online revision. Clear the checkboxes and choose one or more exact labels to restrict the observation set. **Select all** restores the union. An empty selection disables Open and Download. Choose **All OBJECTs** to restore the group or clear a search with no results.

Search ignores case and matches the directory with or without the Galactic G, every original label, approved aliases, display names, catalogue IDs and transition. A match selects the relevant collection with all aliases available and checked. Case variants remain separate checkboxes. Returning from the viewer can retain an explicit subset. Changing the filter updates the summary locally and leaves the mounted viewer unchanged.

Check the directory, band, transition, FITS OBJECT labels and selected count beside Open and Download. Open excludes flagged observations. Download offers all selected originals, including flagged observations, for further selection. When counts are missing, **Check flags** reads the selected flag lists to resolve the displayed upper bound. The UTC span, recent observations, coordinates and their occurrence counts, rest settings, molecule and equipment reflect the selected aliases. Different declarations remain visible. Missing evidence stays unavailable. Only **Open in RT4SV++ Online** loads data.

## Collection identity and compatibility

Previously the catalogue required a choice between datasets keyed by exact OBJECT and MOLECULE, even within the same source and band. Under the PI-approved interpretation, the first source directory identifies the intended monitoring group. The collection key is the exact tuple of source directory, registered band subdirectory and verified transition. Eligible nested members participate. Separate transitions in a shared band stay separate. A common OBJECT across two directories cannot join them. Conflicting locations under the existing live identity policy remain in review.

The [collection code](../src/rt4_online/archive.py) groups only the authorized map from the published ZIP or the approved pinned entries. Missing or conflicting path evidence cannot authorize a union. The index, per-OBJECT dataset IDs, registry checks, pinned entry digests and physical files retain their existing meaning. There is no new identifier to provision. The [operator configuration](archive-configuration.md#source-collections) and direct single-ID opens continue to work. A normal refresh adds an optional exclusion count to each live listing. Pins with a sidecar and older live summaries may lack counts until checked. No sidecar reads are needed to browse.

The form sends repeated `dataset_id` fields with the CSRF token and expected viewer revision. The server resolves all IDs against one authorized snapshot at open. Missing, disabled, repeated or incompatible IDs fail, as do overlapping member paths. Equal dates, names and spectral data are never deduplication keys. Combined membership sorts by validated UTC MJD then exact relative path. The viewer assigns separate observation IDs. Selection and analysis operate on those same observations.

## Scientific consistency

- The ordinary loader verifies each original, including excluded members, and applies the file, byte, sample and resource limits to the full request. The active union goes through the existing native-series compatibility checks before the workspace changes. A failed open retains the prior revision. Restoring a session flag also rechecks active collection compatibility.
- Original OBJECT remains in the observation manifest and Observation Properties. The series header identifies the Galactic directory. No coordinate matching, header rewriting, interpolation, unit conversion or cross-alias averaging takes place. Native widths, velocities, precision, polarization samples, masks and gap handling pass through the existing viewer. Operations that inherently need compatible grids retain their own checks. The periodicity workflow retains its explicit duplicate-time audit.
- Conflicting declared units, including K versus Jy, incompatible radio velocity frames, incompatible REST settings and polarization-grid conflicts block joint analysis. Select compatible aliases individually. [A.3.2](archive-amplitude-unit-audit-a3-2.md) permits missing declarations alongside one consistent unit and reports the active distribution. No calibration or conversion is implied.
- Coordinate, frame and equinox declarations may disagree. Browse the recorded combinations and inspect the original HDU declarations. When OBJECT values and position declarations differ the viewer warns. A direction difference alone cannot establish whether the records represent distinct targets, pointing offsets or formatting. No angular tolerance or transformation was introduced.

## Flags, ingestion and replacement

Each approved component binds its own sidecar or explicit absence. A shared file is verified once on open. Exact basename matching applies only within that scope. A pinned omission stays unflagged. Excluded observations remain available to **Flags**. Session edits affect only the signed workspace.

**Apply flags** retains its separate write permission and confirmation. Each affected list is merged independently, preserving unrelated and unmatched lines, comment-like text, order and line endings. A basename change that would affect any unselected occurrence in its scope is refused. This includes other aliases, transitions and review files. A new band-wide list that would compete with local lists is also refused.

The [publisher](../src/rt4_online/archive_write.py) rechecks component eligibility, membership, sidecar baselines and band inventory. All changed sidecars share the existing publication lock, one recovery journal and one ZIP commit. A pre-commit interruption restores old bytes or removes newly created lists. A committed ZIP retains the new lists. Older single-list journals are readable. External writers and filesystem readers must still coordinate with the operator. See [flag recovery](rt4-archive-pilot.md#publication-and-recovery).

[Additions](archive-ingestion.md) and [versioned replacement](archive-replacement-a3-report.md) still use original per-observation evidence. Viewing labels together grants no cross-label replacement authority. Publication updates future catalogue snapshots. Already opened scientific revisions keep their samples and membership. Historical FITS remain private and outside discovery.

## Read-only inventory on 21 December 2026

These counts are the baseline before [A.3.3 filename compatibility](archive-filename-compatibility-a3-3.md). The later audit accounts for every filename discrepancy and reports the resulting live collections.

A fresh baseline scan before implementation took 118.19 seconds. The source was the local monitoring archive. Index state was private. After implementation a refresh of a copy reused all 59,692 validation rows and decoded zero observations. All dataset documents, the validation cache and review report compared byte for byte with the baseline.

| Measure | Result |
| --- | ---: |
| Physical source directories | 334 |
| Source and registered band pairs | 370 (333 M, 36 X, 1 K) |
| Directories with eligible data | 331 |
| Eligible source and band pairs | 363 |
| Original eligible per-OBJECT datasets | 401 |
| Logical collections | 363 |
| Multi-OBJECT collections | 38 |
| Members affected by aggregation | 8,721 |
| Archived exclusions among those members | 45 |
| Active observations across those collections | 8,676 |
| Total eligible occurrences before flags | 57,190 |
| All archived exclusions | 288 |
| Files under review | 2,502 |
| Withheld datasets / flag review items | 0 / 35 |

The 401 entries exceed the 331 visible directories by 70. Of these, 38 are additional aliases in a collection and 32 are additional eligible bands. Three physical directories have no eligible entry. In this inventory no eligible band held more than one transition. A disposable registry test verifies that case separately.

| Directory and band | Original labels and member counts | Combined |
| --- | --- | ---: |
| 108.184+5.519 M | g108p18 (369), mg108p18 (711) | 1,080 |
| 69.539+0.975 M | g69p52 (265), g69p540 (677) | 942 |
| 90.921+1.486 M | g90p90 (354), mg90p92 (527) | 881 |

The review breakdown below counts each file once.

| Evidence | Files |
| --- | ---: |
| Filename label disagrees with OBJECT only | 1,834 |
| OBJECT appears in multiple source directories only | 179 |
| Both label issues | 8 |
| Transition outside the configured frequency range and wrong band only | 480 |
| Transition and band conflict plus filename disagreement | 1 |

All **481 transition conflicts** remain excluded. The extension header audit found 42 observations with K in both column declarations and 59,650 with no TUNIT1, TUNIT2 or BUNIT declaration. There were **zero mixed unit-declaration collections**. There were 192 collections with multiple recorded REST settings. Distinct accepted settings do not automatically constitute a transition conflict. The viewer still applies SALSA compatibility rules on open.

### Decisions for the scientific maintainer

All 38 multi-OBJECT groups contained more than one literal coordinate pair. The PI decision authorizes loading by directory and verified transition. Certifying physical identity, deciding when position or reference-frame differences should prohibit joint science, resolving filename disagreements and cross-directory OBJECT reuse, and assigning missing units require separate scientific evidence and approval. No review files were promoted. No conclusion about calibration equivalence follows from equal labels or time.

## Performance

Two local runs used the full published index and selected its largest multi-OBJECT group automatically. The second run followed the final catalogue and flag refinements. The 1,080 active observations in 108.184+5.519 M contained 2,211,840 samples per polarization.

| Measurement | First run | Final run |
| --- | ---: | ---: |
| Cold integrated app, index load and source grouping | 1.331 s | 1.212 s |
| Cached catalogue response, median of 5 | 21.89 ms | 20.24 ms |
| Firefox source search, selection and synchronous layout, median of 31 | 5 ms | 6 ms |
| Combined open POST through Flask test client | 2.321 s | 2.251 s |
| Loopback Waitress click to linked plots in Firefox | 2.941 s | 3.159 s |

The two open timings are independent. The browser measurement followed the direct checks with warm filesystem caches. These are local results. No deployed service was contacted. Catalogue grouping uses indexed paths and hash maps. The browser receives aggregate metadata and at most five recent records per alias for filtering. The union sorts member references once and passes them to a single loader. No second set of scientific arrays is created by aggregation.

## Reproduction and verification

Use Python 3.13, the locked environment, a private scratch directory and the [offline astronomy resources and pinned compatibility fixture](salsa-0-3-0-integration.md). The optional inventory mode reads FITS headers separately from the benchmark. Use a clean published index matching the read-only tree.

```sh
root="$HOME/Data/metvar_archive/fits_sources"
work=$(mktemp -d)
uv lock --check
uv sync --locked --python 3.13
uv pip check
uv run --locked rt4-archive-refresh --root "$root" --index "$work/index.zip"
uv run --locked python tests/benchmark_collections.py --root "$root" --index "$work/index.zip" --inventory
uv run --locked python tests/benchmark_collections.py --root "$root" --index "$work/index.zip"
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
for suite in collections flags transitions replacement native_grids periodicity smoke rest ssddr_automation ssddr_controls ssddr_baseline ssddr_bulk
do
    uv run --locked python "tests/browser_$suite.py"
done
for suite in refresh import archive_handoff
do
    uv run --locked python "tests/browser_$suite.py" --archive "$root"
done
uv run --locked python tests/browser_archive.py --root "$private_copy" \
    --manifest "$test_manifest" --approvals "$test_approvals" \
    --raw "$PWD/../ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2" \
    --live-root "$root" --live-index "$work/index.zip"
```

All **509 Python tests**, **17 Node tests** and **16 Firefox suites** above passed. The Python suite ran in an isolated loopback namespace to avoid an occupied listener port. Firefox used local resources with external downloads blocked. The original historical approval snapshot was unavailable. The pinned run used the separately documented disposable S.T3 compatibility fixture. The full live run used the actual local archive read-only.

The [numerical benchmark](../tests/benchmark_collections.py) compared ordered filenames, OBJECT, MJD, flags, widths, every velocity, every polarization sample and missing-value masks with independent SALSA reads. All comparisons were exact. The [collection regressions](../tests/test_archive_collections.py) also compare individual CSV bytes against direct viewer loads, test mixed widths and equal MJDs, exercise native light curves, velocity averages, diagnostics and periodicity, and simulate interruption between independent flag writes. [Integrated Firefox](../tests/browser_collections.py) verified the default union, case-insensitive lookup, subset counts, dark narrow layout, viewer continuity and permanent filtered flags. The existing suites exercised standalone startup, SSDDR handoff, incremental refresh, replacement and mounted navigation.

### Packaging

Built the source distribution and its wheel offline. All 127 package files matched the checkout in both artifacts. The wheel contained the configured registry and reproducibly built Tailwind 4.1.18 CSS. Neither artifact included private archive configuration. The application version remained 0.5.0. Two fresh Python 3.13 environments with locked production dependencies passed pip and uv dependency checks, all six console help commands, module startup, registry and model loading, standalone and integrated application launches and asset retrieval. The installed Firefox collection workflow passed in both environments. External SSDDR calibration downloads were blocked.

```sh
uv build --offline --python 3.13 --out-dir "$work/dist"
for tool in pip uv
do
    UV_PROJECT_ENVIRONMENT="$work/$tool" uv sync --offline --locked --no-dev --no-install-project --python 3.13
done
pip --python "$work/pip/bin/python" install --no-index --no-deps "$work"/dist/*.whl
pip --python "$work/pip/bin/python" check
uv pip install --offline --python "$work/uv/bin/python" --no-deps "$work"/dist/*.whl
uv pip check --python "$work/uv/bin/python"
repo=$PWD
for tool in pip uv
do
    (cd "$work" && PATH="$work/$tool/bin:/usr/bin" "$work/$tool/bin/python" "$repo/tests/browser_collections.py")
done
```
