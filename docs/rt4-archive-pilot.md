# RT4 reduced FITS archive pilot

On 18 December 2026 the read-only inventory of `/home/michu/Data/metvar_archive/fits_sources` proposed **401 datasets with 56,622 file occurrences**. Another **2,714 FITS files** need review. All 59,336 FITS files decoded. A dataset here groups a literal observation label and a verified RT4 transition setting. Physical source identification remains open.

## Open approved snapshots in RT4SV++ Online

The candidate manifest describes what the dry run found. A separate operator-maintained JSON file grants access to specific snapshots. Only entries in that file appear in **Archive** or can be opened through the server.

### Migrate the G107 pilot

Keep the existing `--archive-root` and `--archive-manifest` paths. Replace `--archive-dataset ID` with `--archive-approvals FILE`. For `create_app(config=...)`, keep `ARCHIVE_ROOT` and `ARCHIVE_MANIFEST` and replace `ARCHIVE_DATASETS` with `ARCHIVE_APPROVALS`, a path to the approvals file. The old ID-only configuration is rejected.

From `/home/michu/git/rt4-simple-fits-viewer`, this command uses the [G107 example approvals file](rt4-archive-approvals.example.json) and the existing dry run. The example carries the original G107 ID and digest unchanged. It is only read when explicitly configured.

```sh
uv run --locked rt4fv \
  --archive-root /home/michu/Data/metvar_archive/fits_sources \
  --archive-manifest build/rt4-archive-pilot/manifest.json \
  --archive-approvals docs/rt4-archive-approvals.example.json
```

Open **Archive** in the header, select **G107 / 6.7 GHz**, then click **Open in RT4SV++**. The browser sends the dataset ID, session CSRF token and expected workspace revision to `/archive/open` in one form-encoded POST. The server reads the selected FITS from disk. A successful open publishes a new session-owned workspace revision. On failure the dialog displays an error and the existing plots stay available.

The launcher defaults to `http://127.0.0.1:5000/`. Omit all three archive options for standalone mode. Run `uv run --locked rt4fv` for the welcome screen and browser upload, or `uv run --locked rt4fv 'sample_data/*.fits'` for a launcher-expanded glob. Archive controls are absent and archive POSTs return 404 in standalone mode.

### Approvals file format

```json
{
  "schema": "rt4-archive-approvals-v1",
  "approvals": [
    {
      "dataset_id": "rt4-v1-550983986534b33bcf46b1b5f9a492f2da890c89053f63f1334944aa365aed1e",
      "entry_sha256": "770fc854d5dd389a025e5c0f2168920645504d95ffa67fe2938515924d1b5e76",
      "display_label": "G107 / 6.7 GHz"
    }
  ]
}
```

Use a UTF-8 JSON object with `schema` equal to `rt4-archive-approvals-v1` and a nonempty `approvals` array. Use one object per approved dataset, in the desired chooser order. Unknown fields and duplicate JSON keys are rejected.

| Field | Requirement | Meaning |
| --- | --- | --- |
| `dataset_id` | Required, unique, nonblank string | Exact candidate ID. It must match one and only one manifest entry. |
| `entry_sha256` | Required, 64 lowercase hexadecimal digits | Expected SHA-256 of that complete candidate entry, including ordered membership, metadata, file sizes and file hashes. |
| `display_label` | Optional, nonblank string | Chooser title only. The literal source label, transition and observation count remain visible. It does not alter FITS metadata, source identity or the digest. |

The ID persists across membership changes. The digest selects one snapshot of that ID. The [server and inspection command](../src/rt4_simple_fits_viewer/archive.py) both hash the UTF-8 bytes of `json.dumps(entry, sort_keys=True, separators=(",", ":"), allow_nan=False)` with Python's default ASCII escaping. This preserves the original pilot serialization for valid JSON. Array order matters, including the order of equal-MJD observations. Object key order and JSON file formatting do not affect the result. The SHA-256 of the entire manifest recorded below identifies the inventory run and cannot be used as an entry pin.

### Review a candidate and update a pin

1. Keep the approvals file outside the archive root and separate from any generated reports. For ongoing use, make an operator-owned copy of the example and pass its path to `--archive-approvals`. Preserve the previously approved manifest for comparison. Look up the exact ID in `datasets.csv`.
2. Inspect the proposed entry with the read-only helper. The following example prints the original G107 summary and digest. Set `manifest` to the new candidate manifest when reviewing an update.

```sh
id=rt4-v1-550983986534b33bcf46b1b5f9a492f2da890c89053f63f1334944aa365aed1e
manifest=build/rt4-archive-pilot/manifest.json
uv run --locked rt4-archive-inspect --manifest "$manifest" --dataset-id "$id"
```

3. Use `--full` to inspect every row. For example, with a second dry run in `build/next-inventory`, compare both snapshots in Bash or Zsh. Check the original source and transition cards, ordered paths, epoch coverage, additions and removals, equal epochs, sizes, hashes and any related review or copy reports.

```sh
previous=build/rt4-archive-pilot/manifest.json
manifest=build/next-inventory/manifest.json
diff -u \
  <(uv run --locked rt4-archive-inspect --manifest "$previous" --dataset-id "$id" --full) \
  <(uv run --locked rt4-archive-inspect --manifest "$manifest" --dataset-id "$id" --full)
uv run --locked rt4-archive-inspect --manifest "$manifest" --dataset-id "$id"
```

4. If the change is accepted, manually replace **only** that ID's `entry_sha256` in the operator file with the reviewed digest. For a newly approved ID add a separate object. Leave all other pins intact. To decline an update, continue using the previously approved manifest and approvals together. The inspector reads only the supplied manifest and writes its result to standard output. It never writes approvals or opens FITS.
5. Restart `rt4fv` with the reviewed manifest and operator approvals paths. Both files are read once per startup. A missing or ambiguous approved ID, duplicate approval, malformed digest, invalid selected entry or pin mismatch stops startup before serving any datasets. Changing an unrelated candidate leaves the approved pins valid. There is no automatic approval, pin update or hot reload.

### Server integrity and scope

The generated manifest lives in the ignored `build/rt4-archive-pilot/` directory on this machine. Neither configuration file is implicitly supplied by the wheel. The server retains only approved choices and their ordered member lists. It never runs the initializer, scans directories or hashes FITS on startup or page views.

On open, the [workspace route](../src/rt4_simple_fits_viewer/main/routes.py) checks the selected ID against the same approved collection used by the chooser. The [admission path](../src/rt4_simple_fits_viewer/datasets.py) enforces load concurrency, memory, temporary space, file, byte and sample limits. This Linux pilot opens relative paths beneath the configured root without following links. It checks regular-file type, byte count and SHA-256, then stages those same bytes one file at a time for SALSA and verifies the decoded UTC MJD. Only after every member passes and the expected revision still matches does the server replace the workspace. Archive paths stay server-side. No aliases, flags, review files or unlisted FITS participate.

### Verification

```sh
uv run --locked python -m pytest -q
uv run --locked python tests/browser_archive.py \
  --root /home/michu/Data/metvar_archive/fits_sources \
  --manifest build/rt4-archive-pilot/manifest.json \
  --approvals docs/rt4-archive-approvals.example.json
uv run --locked python tests/browser_smoke.py
```

All **140 application tests passed**, including [39 archive access checks](../tests/test_archive.py). The chooser listed two disposable datasets in approval order. Both opened, a third candidate remained hidden and unavailable, and the optional display title left the original FITS label intact. Changes to membership, metadata, ordering or a per-file hash failed with the old pin. Explicitly updating that pin allowed startup. A mismatched file hash still stopped the open. Changes to an unapproved entry left the approved selection available. A separate mixed check opened a temporary copy of G107 and a synthetic dataset in one session, then rejected a second synthetic candidate without changing the workspace. G107 remains the only real entry in the example.

[Firefox 162.0 verification](../tests/browser_archive.py) used a disposable profile and the ordinary local launcher. The archive action issued one form-encoded POST with no FITS upload. G107 opened with 3,339 distinct observation IDs and 3,338 distinct UTC MJDs. The browser session's revision-scoped manifest and native RT4B responses matched a direct load of the same ordered paths. Filenames, ISO timestamps, MJDs, native velocity grids and **6,838,272 amplitude samples per polarization** agreed exactly for I, V, LHC and RHC.

Zoom and reset worked. The chooser independently selected `g107p29_59813202.fits` and `g107p29_59813noedt.fits` at UTC MJD 59813.19805555556, then the final observation. A missing member under a disposable empty root preserved a seeded workspace's revision, selection and zoom. Separate launches without archive options opened all five sample files via browser upload and CLI glob. The pip and uv wheel installations passed dependency checks. The pip-installed launcher also passed the real G107 check and the full standalone Firefox smoke suite, including replacement failures, plotting, downloads and resource limits.

## Run the initializer

From the viewer repository on Linux, choose a **new output directory** with an existing parent outside the input tree.

```sh
uv run --locked rt4-archive-init --dry-run \
  --root /home/michu/Data/metvar_archive/fits_sources \
  --output-dir build/rt4-archive-pilot
```

Both `--root` and `--dry-run` are mandatory. The default destination is `./rt4-archive-pilot`. Use a different directory for each run. The CLI rejects a symlink root, resolves the output parent before checking containment and refuses to reuse an existing destination. It opens input children relative to directory descriptors with no symlink traversal. It lists skipped links and special files in the review report. It hashes the original bytes and uses private scratch files inside the output directory so CFITSIO only sees staged filenames. Scratch is removed after scanning.

The command prints the inventory totals. Inspect review and skipped counts even on success. A path or output error exits nonzero. There is no apply mode, archive write, flag application, database, viewer session or RAW reduction. Run against a stationary copy. A scan does not lock the entire tree or create an immutable publication release.

## What was on disk

The copy had **59,821 regular files**, no symlinks, and 334 top-level directory names resembling Galactic coordinates with varying precision. There were 297 directories with only `m_band`, 36 with both bands, and one with only `x_band` (`49.470-0.371`). All FITS files were directly inside band directories. Of 370 such directories, 368 contained FITS. `27.220+0.261/m_band` was empty and `50.035+0.582/m_band` contained just `lista`. The latter source directory had ten X-band FITS.

| Band directory | Directories | `<label>_<digits>_AVR.fits` | `<label>_<digits>.fits` | `<label>_<digits>noedt.fits` | Total FITS |
| --- | ---: | ---: | ---: | ---: | ---: |
| `m_band` | 333 | 40,709 | 17,588 | 3 | 58,300 |
| `x_band` | 37 | 687 | 349 | 0 | 1,036 |

The ordinary digit strings were 6–8 characters long. The three five-digit `noedt` names belonged to `g107p29`, `g11p904` and `g192p60`. Prefixes include compact coordinate-like labels, `cepa`, `w3oh`, `s231` and several X-band naming conventions. Numeric filename fragments never supply an epoch. Even byte-identical copies can have different digit strings.

Each FITS was 25,920 bytes, totaling 1,537,989,120 bytes. The other 485 files included 320 `lista`, 140 `flagged_obs.dat`, other lists, ASCII exports and Python scripts. Four files were at the root and one `lista` directly under `109.871+2.114`. The scan uses the [viewer suffix rule](../src/rt4_simple_fits_viewer/flags.py) for FITS candidates, including compressed inputs. Auxiliary paths are inventoried without executing scripts or interpreting lists.

## Evidence and grouping policy

The [initializer](../src/rt4_simple_fits_viewer/archive_pilot.py) uses the [viewer’s HDU conventions](../src/rt4_simple_fits_viewer/datasets.py) and the pinned SALSA reader at `f4bac30279d120b29acb9d840cd32f215eccd5a5`. It validates each complete spectrum independently. The [archive model](architecture_audit.md#7-archive-and-catalog-model) separates file sightings, labels and reviewed sources.

- **Source.** Use the exact HDU 1 `OBJECT` returned by the reader. Preserve spelling and case. Retain `SRC_RA`, `SRC_DEC`, `EQUINOX` separately from `AZ` and `Z`. No coordinate conversion, alias lookup or pointing match establishes identity. An unresolved label, a recognized filename prefix that contradicts the label, or one label spanning several parent source directories in the band layout triggers review. Different labels in one band directory stay separate and are listed together for alias review.
- **Time.** Keep HDU 1 `DATE-OBS` and SALSA’s UTC MJD in days. SALSA parses ISO time in UTC. All supplied `TIME` cards matched `DATE-OBS`. A conflicting `TIME`, non-UTC `TIMESYS`, or `MJD-OBS` differing by more than 10⁻⁹ day triggers review. No filename or filesystem time fallback is used.
- **Transition.** Require HDU 1 `MOLECULE` and `FREQ`. The [SALSA reader](https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/fits_spectrum.py) uses RT4 `FREQ` as rest Hz in the Doppler calculation. The [writer](https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/reduced_fits.py) distinguishes that setting from `FRQ_BEG`, `FRQ_MID`, `FRQ_END` and bandwidth `FRQ_RANG` in MHz. In this copy every `FREQ` equaled `RESTFRQ` exactly. For example, 347 different `FRQ_MID` values accompanied the single 6,668,518,000 Hz setting. Center frequency cannot identify the line.
- **Consistency.** Compare all supplied `RESTFRQ`, `RESTFREQ`, `FREQ1` and `FREQ2` values with `FREQ` at SALSA’s 10⁻⁵ Hz tolerance. Check primary declarations against the extension, repeated selected cards, incomplete polarization rest pairs, SALSA polarization grid conflicts and known band hints. Missing required cards, unsupported products, unknown lines and decoding failures go to review. Path hints can raise questions but never fill in a missing card.

The pilot accepts only the first three line and setting pairs. The fourth row documents the conflict found during inspection.

| HDU 1 MOLECULE | FREQ = RESTFRQ in Hz | Files before source checks | Treatment |
| --- | ---: | ---: | --- |
| CH3OH 6668 | 6,668,518,000 | 15,888 | Accepted setting |
| CH3OH 6668 | 6,668,518,070 | 42,412 | Legacy setting only |
| CH3OH 12178 | 12,178,595,000 | 349 | Accepted setting |
| CH3OH 6668 | 12,178,594,730 | 687 | Review every file |

The 70 Hz difference between the M-band settings is within [SALSA’s 100 Hz legacy allowance](https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/fits_cube.py). Both settings remain explicit. No arbitrary nearby value is rounded into the group. None of these files supplied polarization-specific rest cards. Every X-band AVR file has the last pairing. Its rest value differs by 270 Hz from the consistent X-band setting and its molecular label declares the M-band line. The pilot makes no automatic correction. Even among M-band files, 1,703 names without `_AVR` carry the older 6,668,518,070 Hz value.

## Reports and identity

| File | Contents |
| --- | --- |
| `manifest.json` | `rt4-archive-pilot-v1`, shared evidence rules and accepted datasets sorted by exact `object`, then `transition`. Each has `dataset_id`, null `physical_source_id`, `rest_frequencies_hz`, `observation_count`, inclusive `first_mjd_utc` and `last_mjd_utc`, and `observations`. |
| `datasets.csv` | Complete one-row-per-label-and-transition summary with counts, MJD limits and dataset IDs. |
| `review.json` | Excluded `files` with relative paths, available evidence and `reasons`. `skipped` covers traversal exceptions. `multiple_locations` and `multiple_labels` expose source conflicts and possible aliases. The latter is advisory. |
| `copies.json` | Every repeated FITS SHA-256 and its sorted paths across candidates and review. No preferred copy is chosen. |
| `inventory.json` | Counts, direct FITS counts per directory including zeros, exact object histograms and auxiliary paths. |

An observation contains a root-relative POSIX `path`, original `size_bytes` and `sha256`, selected HDU 1 cards under `header`, any selected HDU 0 cards under `primary`, `mjd_utc` and an optional `filename_label` hint. Members sort by numeric MJD, then path. Each path counts once, including copies. Equal MJD never combines members. The dataset ID is `rt4-v1-` followed by the lowercase SHA-256 of compact ASCII JSON `[object,transition]` with escaped non-ASCII characters. It identifies the proposal across membership changes. Use the manifest digest to distinguish snapshots.

## Results and decisions

| Transition | Candidate datasets | Candidate files | Source directories represented | First to last UTC date |
| --- | ---: | ---: | ---: | --- |
| CH3OH 6668 | 366 | 56,273 | 328 | 2009-06-22 to 2025-05-09 |
| CH3OH 12178 | 35 | 349 | 35 | 2021-12-06 to 2022-06-17 |

The 401 literal labels represent 331 directories across both lines. The CSV lists all groups. Examples show why a directory cannot supply a common name.

| Directory hint | CH3OH 6668 label and count | CH3OH 12178 label and count |
| --- | --- | --- |
| `107.29+5.64` | `g107p29` 3,339 | `xc107p29` 44 |
| `109.871+2.114` | `cepa` 1,555 | `xcepa` 31 |
| `27.365-0.166` | `g27p36` 51 and `g27p365` 50 | — |
| `49.470-0.371` | — | `xc49p470` 6 |

**Review covers 2,714 distinct files in 52 source directories.** The following counts overlap.

- **687** X-band AVR files require a decision about the conflicting molecular label and historical rest setting. Keep the original cards and bytes if a corrected catalog association is later approved.
- **1,849** paths across 24 prefix/OBJECT combinations have a label disagreement. Examples include 672 `g111p25` names labeled `g111p24`, 58 `w49n` names labeled `g43p16` and nine `cepa` names labeled `cepa_l`. One path also has the X-band conflict.
- **187** files reuse a label in different source directories. `hh4` spans `183.721-3.661` and `183.721-3.662` (3 and 9). `g45p47` spans `45.467+0.053` and `45.473+0.134` (167 and 8). Eight also have filename conflicts. Resolve these associations before combining any labels.

There were 59 band directories with multiple labels, 38 still containing separate candidate labels after exclusions. In 114 candidate groups the recorded source coordinate pairs vary, including formatting differences. A maintainer needs to approve alias and coordinate associations, historical quality-list semantics, and any preferred-product policy. The candidate grouping alone gives no assurance of common grids, units or scientific suitability for joint analysis.

All **31 equal-MJD pairs** within candidates remained in the manifest. Twenty-seven pairs differed in bytes, four matched exactly. The four matching pairs span `g11p034`, `g11p904`, `g174p201` and `g183p34`. There were 59,332 distinct FITS digests overall. All 59,336 paths were accounted for exactly once between manifest and review. Independent checks of byte counts and hashes agreed with the input copy. The manifest SHA-256 was `1899a8dfee6fb72d94286b07413b37f6c65ea95e83732a5dad920c4aff8d6eab`.

The locked CLI and a pip-installed wheel using the same pinned dependencies produced byte-identical copies of all five reports. All 101 application tests passed. Run `uv run --locked python -m pytest -q tests/test_archive_pilot.py` for the focused regressions. Use `diff -r` on two fresh output directories to compare complete runs.
