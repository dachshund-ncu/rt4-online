# SALSA 0.3.0 integration in RT4 Online

S.T3 · 21 December 2026 · Application 0.4.1 · Starting revision `526ddbb`

[Archive A.3.4](archive-frequency-identification-a3-4.md) supersedes this report's historical archive admission behavior. Verified archive selections now use the canonical transition for the label check. The independent SALSA RAW registry, REST tolerances and numerical checks below remain in force.

## Dependency and scientific boundary

Both [pyproject.toml](../pyproject.toml) and [uv.lock](../uv.lock) already specified NCU-SALSA v0.3.0. The installed distribution reported 0.3.0 and Git revision `c199912732b4abd4a26e991a12bcd5eeaa5b806c` with Git LFS. CPython 3.13.18 imported `.venv/lib64/python3.13/site-packages/ncu_salsa_rt4/__init__.py`. The two clean installations imported their own copies from site-packages. No sibling package was on the import path. The reducer worker now reads the installed application version from `rt4-online`. The previous distribution name failed at startup in this environment.

SALSA decodes RAW, binds its immutable packaged transition registry, determines declared and effective REST, applies the astronomy corrections and performs spectral processing, calibration and FITS serialization. RT4 Online manages the user's choices, workspace, cache, transfers, admission and presentation. The packaged SALSA registry is version 2.0 with digest `5a541eab82dc74e6bd6f41eb9180f887a15b0fb2b53a02d4056eea34cfc3468e`. The independent [archive policy](../configs/transitions.yaml) has digest `cae7c3ac6780587c247f0f89888f565ba5908da325d31f7065241c7365d89c1d`.

## Using SSDDR Online

Select **Rest frequency handling** in the observation workspace. The browser remembers the choice per origin in local storage when available. It remains usable with storage disabled. No server-wide preference is involved.

| Choice | Request value | Effect |
| --- | --- | --- |
| Historical — bounded | `legacy_bounded` | Default. Apply historical values only within configured correction ranges. |
| Native — RAW declaration | `native` | Keep each RAW declaration. |
| Historical — exact replay | `legacy_exact` | Run SALSA’s historical integer-MHz substitutions. |

**Advanced → Observation properties** and the Final spectra properties button show the bound policy, first-scan LHC and RHC declarations, effective frequencies, signed changes, match status and laboratory reference when available. The list and active view surface tuning concerns separately from calibration warnings. The preparation summary considers all pairs. It excludes SALSA's possible switch-phase differences from the alert count. Unknown identifications, bounded settings outside the correction interval, different polarization labels or effective settings and incompatible tuning are visible for the selected BBCs. Existing grid and calibration decisions still govern completion.

For 6.7 GHz methanol, 6668.518 MHz maintains historical monitoring continuity. It is 1200 Hz below the laboratory center of 6668.519200 MHz. The ±2000 Hz correction interval has a different purpose from the much wider identification range. Neither value establishes a measured absolute velocity offset for an observation. See the upstream [transition contract](https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/c199912732b4abd4a26e991a12bcd5eeaa5b806c/docs/spectral-transitions-st2-3.md) and [barycentric reproducibility notes](https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/c199912732b4abd4a26e991a12bcd5eeaa5b806c/docs/barycentric-reproducibility-st2-2.md).

### Preparation and restart

The optional top-level `rest_policy` on manual open and automatic batch POSTs defaults to bounded. Unsupported values fail validation for new work. Upload only validates the archive. Manual starts and each batch member capture the intended policy while queued. Workers pass it and SALSA's cached package registry to ScanSet and assert both during preparation. Prepared metadata and saved state include the observation identity, policy, registry version and digest. Worker cache entries carry that binding. Missing or incompatible caches rebuild from the private snapshot. Browser scan and stack keys include the same binding. Properties and scan navigation need no additional REST requests.

Resume, calibration and automatic replacement use the original preparation. Reduce all can therefore include previously prepared observations with different policies when replacement is confirmed. An interrupted or superseded job cannot publish over a later revision. To retune, choose the new preference, select **Reset reduction…**, confirm the loss of decisions, calibration and current product, then start again. Reset keeps the uploaded RAW. Save wanted FITS before a server restart. Workspaces remain private to a signed session and server run. There is no cross-version pickle migration. Missing saved identity requires reset, and old FITS retain unknown provenance.

### FITS and transfer

Manual products now carry the exact accepted pair order and SALSA's tuning diagnostics for those pairs in SelectionProvenance. Automatic processing already supplies that provenance through SALSA's stack and calibration API. Both use the original prepared observation and the production registry-based writer, including with exact numerical replay. Recreating the bytes of a historical writer would require a separate historical serialization profile.

| Recorded fields | Meaning |
| --- | --- |
| RESTPOL, TRNVER, TRNSHA | RAW policy and registry identity |
| FREQ, FREQ1/2, RDECL1/2, RCHANG1/2, RDECIS1/2, RCORR1/2, RHDIFF | Effective frequencies, first-scan declarations, change flags, decisions, signed Hz and number of unequal hand declarations |
| MOLECULE, TRNID1/2, TRNMAT1/2, TRNCONF | Label, effective identities and match classes, hand conflict |
| TUNDIFF1/2, TUNGRID1/2 | Selected scan differences from first tuning and compatibility of the corresponding grids |

Availability depends on the product. For example, the writer needs RAW records for declarations and a selection for tuning counts. RT4SV++ Online keeps the existing table and includes the recorded cards, readable values and warnings. Older files show unknown policy and unavailable hand-specific history. A generic FREQ or MOLECULE remains visible without manufacturing a match. Counts alone cannot identify switch phases. The viewer reports counts neutrally and flags explicit conflicts. The original arrays, axis reconstruction, noise, export formats and FITS bytes are unchanged.

Each current reduction has one stored FITS. Single download, ZIP, viewer admission and direct Archive review consume those bytes. Reviewing a staged file never publishes it without confirmation.

## Joint analysis audit

[services.py](../src/rt4_online/api/services.py) retains both checks. Native operations use physical_series and can work on different ordered axes and channel counts. Examples include the native map, covered-bin light curves, velocity averages and physical velocity integration. Shared matrices and channel means rely on SALSA's compatible channel counts and velocity centers within 10⁻⁶ km/s. Individual spectra remain accessible even when a joint request fails.

| Disposable two-observation case | Native map | Shared matrix |
| --- | --- | --- |
| 6668.518 and 6668.518070 MHz, legacy cards, fixture grids | Pass | Pass |
| Same settings with explicit FREQ1/2 in both files | transition_mismatch | incompatible_grid |
| Either of those settings with 6668.519 MHz, legacy or explicit | transition_mismatch | incompatible_grid |
| Different molecular labels, including H2O and CH3OH | transition_mismatch | transition_mismatch |
| Different channel counts or shifted native axes, compatible REST | Pass | incompatible_grid |
| Incompatible hands within an observation | incompatible_grid | incompatible_grid |

The standalone viewer compares stripped, case-folded molecular labels. A.3.4 uses verified archive identity for that check when available. Both paths check units and the radio LSRK convention. They follow SALSA's historical 100 Hz allowance relative to the reference observation and a 10⁻⁵ Hz comparison between explicit hand settings. A common numerical matrix additionally requires aligned samples. Archive membership or a common transition identifier cannot establish alignment.

A separate scientific decision should define whether native-coordinate operations may combine verified matching identities with different REST references, how to disclose their velocity conventions, and what to do with incomplete legacy evidence. Keep shared-channel guards until a separately approved alignment algorithm has explicit interpolation, masking, uncertainty and provenance rules.

## Archive regressions and interoperability

The initial run had **451 passes and three failures**. A mutable fixture inherited the shipped wider ranges but assumed two discrete values. The [historical fixture](../tests/test_transitions.py) now declares its own M and X rules. It rejects 6668518035 Hz in the legacy subset, preserves normalized digests under reordering, and retains the original immutable-snapshot checks. With decoding forbidden after the initial load, removing legacy and discrete restrictions, narrowing the range and changing directory still produce the expected sequence of 2 → 3 → 4 → 0 → 0 candidates with independent blocking reasons.

Separate tests load the [actual shipped intervals](archive-configuration.md#transition-registry) and exercise all three lines, both endpoints, one Hz outside, nominal, historical and intermediate values, case differences, unsupported identities, incomplete and conflicting declarations and incompatible grids. Neither optional list is required. SALSA identification grants no admission by itself.

The managed refresh of a full disposable copy found 59,654 FITS, 57,152 candidates, 401 datasets and 2,502 review files. The 481 contradictory X-band observations remained in review. Adding one file reused all 59,654 existing records. The next unchanged refresh reused 59,655 and scanned zero in 3.217 s. Active viewer selections, flags and SSDDR state survived. Tests also exercised single and multiple uploads, optional original flagged_obs.dat, duplicate handling, new source approval, missing K-band addition, direct staging, confirmation, policy-only reclassification and permanent flags.

## Numerical acceptance

[compare_rest.py](../tests/compare_rest.py) used checksum-verified SALSA astronomy snapshots and DE430. Independent ScanSets received the same BBCs 3/4, settings and decisions. Manual checks accepted pairs 1 then 0, zero based, and used the default scan fit. Automatic checks replayed the saved fit, RFI and final decisions through SALSA. G32 used the existing local CALTAB_M snapshot with explicit nearest-endpoint permission. The LHC/RHC input SHA-256 values were `5839f08f3350f99f20b2c162fc5113e1313c911af9cd5d021a637cd8ee76e576` and `52bdd1297156d25af204eb5e6a2d3c7c38988f26377b26218e0c848591018c5a`.

| Genuine input and selected mode | Bounded / native / exact Hz | Automatic pairs per hand | Calibration |
| --- | --- | ---: | --- |
| g32p74_20260226, frequency switching | 6668518000 / 6668519000 / 6668518000 | 10 | 14.527939107608837 and 13.715934177386751 Jy/K |
| g111p25_20170318, forced ON/OFF stress, acquired FS | 22235080000 in all three | 20 | K |

All **12** workflow and policy comparisons agreed exactly for selected scan contributions, final LHC/RHC, Stokes I/V, RMS, calibration factors, velocity grids, masks, modern FITS bytes with matching producer and readback. Manual reconstruction of automatic results agreed with the original spectra. Bounded and exact gave identical numerical results on the tested inputs. G32 identified as CH3OH 6668 with −1000 Hz under both historical options. G111 identified as H2O 22235. Each resulting product qualified under the separate archive rules. Existing SALSA ACF divide and cast warnings occurred. No reference data, models or tolerances changed.

**Synthetic only.** A retuned disposable G32 copy exercised CH3OH 12178 at 12178595000 Hz through preparation, manual FITS writing and archive classification. Another copy exercised an out-of-range correction warning. These checks do not validate genuine X-band RAW or its calibration.

## Verification and reproduction

Python 3.13.18 and Node 22.23.4 were used. All 472 Python tests and four Node test files passed. The Python suite and Firefox results below use the tagged distribution.

```sh
uv lock --check
uv sync --locked
uv pip check
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
export DE430=/absolute/path/to/verified/de430.bsp
uv run --locked python tests/compare_rest.py
uv run --locked python -m pytest -s -q tests/benchmark_rest.py
```

Use the [snapshot setup](ssddr-online-automation.md) to set SSDDR_TEST_ASTRONOMY, and a prepared offline Astropy cache for ordinary launchers. For managed tests, explicitly set ASTROPY_CACHE_DIR to a disposable copy of the populated cache containing download/url because their temporary XDG cache starts empty. Empty-cache import and refresh attempts could not prepare RAW offline. Both passed on rerun with the populated cache.

```sh
for suite in rest ssddr_automation ssddr_controls ssddr_baseline ssddr_bulk transitions flags native_grids smoke
do
    uv run --locked python "tests/browser_$suite.py"
done
for suite in import refresh archive_handoff
do
    uv run --locked python "tests/browser_$suite.py" --archive "$HOME/Data/metvar_archive/fits_sources"
done
uv run --locked python tests/browser_archive.py --root "$private_copy" \
    --manifest "$test_manifest" --approvals "$test_approvals" \
    --raw "$PWD/../ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2"
```

All 13 listed Firefox suites passed on compatible disposable fixtures. The [REST test](../tests/browser_rest.py) used the normal standalone and integrated entry points with local resources, both themes, two simultaneous profiles, preference persistence, reset and restart, cache removal and restoration, manual and automatic processing in every policy, Reduce all with a preference change during the job, and visible warnings. It checked the same G32 manual product against ZIP content, viewer admission SHA-256 and actual staged bytes for all three policies. Managed Archive tests exercised final confirmation. The viewer smoke check also covered historical Properties.

**Historical snapshot limitation.** The old local flagged manifest and approvals no longer open against the current tree. G107 lacks g107p29_59813noedt.fits, g107p29_60518374.fits differs, and the Cep A sidecar digest differs. The pinned browser test also explicitly requires 3,339 G107 observations with one equal-MJD pair and one archived exclusion. A private 4,925-file inventory used current copies for G107, Cep A and X Cep A, one extra current G107 observation and a named duplicate of g107p29_59813202.fits to exercise equal times. The test-only manifest and two test approval digests were confined to temporary storage. Restoring the original snapshot requires the actual matching bytes. Do not substitute the test inventory for operator approvals.

### Representative performance

Median of three warm run medians in milliseconds, alternating the starting source and updated source with the same locked environment, one OpenBLAS thread and local cache. Each run discarded a warm-up, then measured seven full G32 preparations and 25 repetitions of each other operation. Scan and finalization include worker snapshot I/O and serialization with no numerical cache. Review used one staged file and refresh used two existing files. The full archive refresh above is a separate measurement.

| Operation | Before | After |
| --- | ---: | ---: |
| RAW preparation | 245.053 | 246.777 |
| Scan navigation | 8.044 | 7.838 |
| FITS finalization | 11.638 | 11.571 |
| Archive review | 0.615 | 0.608 |
| Unchanged refresh | 2.063 | 2.093 |

No material regression was evident at this scale. The full concurrency benchmark was omitted. Scheduling, disk budgets, cached spectrum counts and worker limits remain unchanged.

### Packaging and release boundaries

The build produced the 0.4.1 source distribution and a wheel built from it. Both contained the archive registry and reducer assets. The installed archive YAML matched the checkout byte for byte. SALSA supplied its own YAML. Two clean Python 3.13 environments received the locked dependencies from the offline uv cache, then pip and uv respectively installed the application wheel without resolving different dependencies.

```sh
scratch=$(mktemp -d)
uv build --python 3.13 --out-dir "$scratch/dist"
for tool in pip uv
do
    UV_PROJECT_ENVIRONMENT="$scratch/$tool" uv sync --locked --no-install-project --no-dev --python 3.13
done
pip --python "$scratch/pip/bin/python" install --no-deps "$scratch"/dist/*.whl
pip --python "$scratch/pip/bin/python" check
uv pip install --python "$scratch/uv/bin/python" --no-deps "$scratch"/dist/*.whl
uv pip check --python "$scratch/uv/bin/python"
repo=$PWD
(cd "$scratch" && "$scratch/pip/bin/python" "$repo/tests/browser_rest.py")
```

Dependency checks, both registry digests, factory model loading and standalone SSDDR, seeded viewer and integrated loopback startup passed outside the checkout in both installations. The pip installation also passed the REST Firefox suite. External calibration refresh was blocked for startup checks. Scientific comparisons used local calibration data. The managed tests ran copies of start_archive.sh with Python 3.13.18 and private configuration.

No deployment or publication was performed. Before any future migration, preserve active products, reconcile any required pinned archive bytes separately, and review contradictory X-band observations individually. Genuine 12.2 GHz RAW validation and any change to joint REST compatibility remain separate follow-ups.
