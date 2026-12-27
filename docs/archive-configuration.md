# Configuring the RT4 archive

Review [original FITS download access and temporary storage](archive-download.md#access-and-limits) before enabling datasets.

## Upgrading an existing pilot

[MOLECULE reports](molecule.md) use the active transitions YAML and the existing pilot state. No additional settings are required. The upgrade populates the new header cache once. Reserve space for reports, temporary index generations and versioned originals. The audit never enables uploads or replacements.

For the namespace change, [stop before updating the environment](rt4-online-0-5-0-migration.md#dachstud-upgrade). Keep the active operator file, archive root, state directory and index in place. Save active viewer and SSDDR results before restarting the process for this software upgrade. Once the updated code is in the checkout, run these commands as the serving account.

```sh
uv sync --locked --python 3.13
./start_archive.sh start
./start_archive.sh status
```

Check the printed operator file, environment overrides, registry path and digest. Startup refreshes the existing index automatically. It never relocates configuration or observations. See the [operator guide](dachstud-pilot.md) for network and storage controls.

## New installations and file selection

For a new installation copy [the example](../configs/archive.conf.example) to `configs/archive.conf` and set the real absolute path. A minimal local file contains one setting.

```ini
RT4_ARCHIVE_ROOT=/srv/rt4/fits_sources
```

The launcher resolves paths relative to its own checkout. Explicit environment variables take precedence. It reads the **first** file present in this order.

1. `configs/archive.conf`
2. `archive.conf` beside `start_archive.sh`
3. `~/.config/rt4-pilot/archive.conf`

Portable defaults fill unset values. There is no default archive root. Files never merge. An empty file suppresses lower-priority files. A broken, unreadable or invalid selected file stops startup. Both checkout paths are ignored by Git. No file owner or special mode is required for these readable regular files. Keep runtime state private and outside the archive. Permanent flag changes, ingestion and replacement remain disabled by default.

### Controlled replacement

`RT4_ARCHIVE_ALLOW_REPLACEMENTS` accepts `0` (default) or `1`. Enabling it requires `RT4_ARCHIVE_ALLOW_UPLOADS=1` on an integrated live archive. Both settings follow the file and environment precedence above. Disable replacement when disabling uploads. The flag-write switch is independent. A direct launch requires both `--allow-uploads` and `--allow-replacements`. The app factory takes the boolean settings `ARCHIVE_ALLOW_UPLOADS` and `ARCHIVE_ALLOW_REPLACEMENTS`.

Before enabling, check free space and backup policy for the private state directory. Keep `index.zip.versions/`, `index.zip` and any `index.zip.import-pending` together during recovery. No new archive layout, index initialization or transition change is required. See the [A.3 operator procedure](archive-replacement-a3-report.md#operator-procedure).

## Transition registry

[configs/transitions.yaml](../configs/transitions.yaml) is the single source for the default registry. A source checkout and an editable installation read it from the checkout. The wheel build includes that file as `rt4_online/configs/transitions.yaml`. The initializer, refresh command and direct viewer resolve it independently of the caller's working directory. Standalone viewer startup and individual spectra remain available if the registry is invalid. Joint analyses require a valid registry.

For a separate deployment copy, such as a wheel installation with local rules, set the optional environment variable `RT4_ARCHIVE_TRANSITIONS_FILE` to its absolute path for **every** launcher and refresh process. This variable is environment-only. No registry setting is needed in `archive.conf`. Use the same path for the lifetime of the process. Changing its contents takes effect on refresh.

Each top-level key is the **canonical archive transition ID and display label**. Quote the key and preserve its spelling to retain dataset IDs. An entry has the following fields.

| Field | Rule |
| --- | --- |
| `sub_cat` | Required single lowercase ASCII component, at most 255 characters, beginning with a letter. Digits and single underscores between alphanumeric groups are allowed. Paths, dots, spaces, repeated or trailing underscores and mixed case are invalid. |
| `frequency_range` | Required pair `[minimum, maximum]` of finite positive numbers in Hz. Both endpoints are included. Equal endpoints select one exact setting. |
| `accepted_frequencies` | Optional nonempty list of distinct allowed settings in Hz within the range. When present it further restricts the range. |
| `legacy_frequencies` | Optional nonempty list of distinct settings in Hz within the range. They must also be in the accepted list when specified. These settings require absence of polarization-specific rest declarations in the spectrum extension. |

A nonempty YAML mapping is required. Duplicate keys, unknown fields, missing properties, numeric strings, booleans, nonfinite values, reversed ranges and inconsistent lists fail the entire load. Use plain numeric literals. The loader uses PyYAML's safe constructors.

The [RT4-009 defaults](archive-transitions-rt4-009.md) cover 16 operational settings in integer Hz. Both endpoints are included. Only M, X and K use ±16 MHz. No default entry uses either optional list. The nominal column is a reference for operators.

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

**An external `RT4_ARCHIVE_TRANSITIONS_FILE` overrides the packaged file.** Review and apply the desired entries separately. The [Dachstud procedure](archive-transitions-rt4-009.md#dachstud-deployment) covers verification and rollback. SALSA and the archive have independent registries.

The two H213CO settings have separate destinations, dataset IDs and selections. Keep the rounded exOH 6017 and exOH 6031 labels. The unresolved 2178595000 Hz setting stays in review even if MOLECULE says CH3OH 12178. New directories appear only on authorized import of their observations. Leave existing paths and flag lists in place.

These are archive admission ranges. SALSA independently identifies RAW settings and applies any permitted corrections before writing the FITS. The archive compares all supplied rest cards with HDU 1 `FREQ` in Hz. With valid metadata, the setting must match exactly one inclusive range and its optional discrete list. A legacy restriction can then veto polarization-specific settings. The required directory is checked last. Missing or malformed mandatory metadata still blocks admission.

An overlap warning names both entries and a shared frequency. Resolve it by separating the bounds or permitted settings. A shared endpoint counts. Every ambiguous setting stays in review even if only one directory or MOLECULE matches. Unambiguous settings remain usable. A different original MOLECULE produces a diagnostic and remains available in Properties. An original RAW declaration in RDECL1 or RDECL2 describes provenance and can differ from the effective setting.

The following historical example demonstrates the optional lists for an operator who needs two discrete settings.

```yaml
"CH3OH 6668":
  sub_cat: m_band
  frequency_range: [6668518000, 6668518070]
  accepted_frequencies: [6668518000, 6668518070]
  legacy_frequencies: [6668518070]
```

Only this example excludes intermediate settings and limits the higher value to observations without polarization rest cards.

## Joint analysis in RT4SV++ Online

For [mixed REST observations](rt4svpp-online-native-grids.md#mixed-rest-frequencies), keep the stored frequencies and check that each effective Hz value resolves uniquely to the same canonical label in the active YAML and the pinned SALSA identification registry. An alternative label, a gap, a disabled setting or a collision can prevent joint analysis. Review the diagnostic in Observation Properties. Keep the per-product REST and polarization checks enabled. The standard windows already cover both historical methanol settings in each band.

Live archive members use their verified index generation. Local files and inputs without a verified generation use a snapshot of the viewer's configured registry at load time. Session flag edits keep that snapshot. After changing YAML, refresh the archive and reopen the observations. No reindexing or FITS rewrite is needed just to install RT4-060. The viewer performs no RAW correction. SALSA still enforces the shared-channel contract for dense matrices, mean spectra and reference channels. For three or more observations the viewer also checks the full REST and channel-center spans against the same tolerances, so a middle reference cannot hide incompatible endpoints.

## Adding a transition

1. Confirm the canonical identifier, authorized rest setting or bounds and intended directory from the scientific evidence. Inspect a representative observation and check the existing source and flag scope.
2. Add a top-level entry to the registry. For a singleton range, use equal endpoints. This example would restrict the existing water entry, so avoid adding it twice.

   ```yaml
   "H2O 22235":
     sub_cat: k_band
     frequency_range: [22235080000, 22235080000]
   ```

3. Validate the entire file with the same environment as the pilot. The command prints the normalized policy digest.

   ```sh
   .venv/bin/python -c 'from rt4_online.transitions import load_registry; print(load_registry().digest)'
   ```

4. Run `./start_archive.sh refresh` or wait for the next scheduled scan. Check the counts and `review.json` in the index. Re-enter **Archive** to see the new generation. For a pending import choose **Refresh review**, check the new destination and confirm again.

No code edit or process restart is necessary for a rule change. The archive checks RT4 `FREQ` in Hz against the policy. `FRQ_BEG`, `FRQ_MID`, `FRQ_END` and bandwidth cannot substitute for it. Supplied rest cards in either HDU must agree with the extension setting within SALSA's existing 10⁻⁵ Hz comparison. The extension requires a complete `FREQ1` and `FREQ2` pair when either appears. The independent SALSA, FITS structure, grid, time, unit and source checks still apply. An archive line match grants no numerical compatibility. The viewer keeps the original rest settings, velocity grids and frames. Review preserves K and Jy declarations.

## Source collections

[Unified source loading](archive-unified-source-loading-a3-1.md) needs no new setting. Keep existing dataset IDs, approval digests, archive paths and write permissions. Enable-all and explicit allowlists still operate on the original entries. The browser combines only accessible aliases from one directory, band and verified transition. It searches all their labels without changing the default scientific selection.

[A.3.4 migration](archive-frequency-identification-a3-4.md#production-upgrade) reads the old ZIP during refresh and publishes `rt4-live-index-v2`. Finish pending transactions with the originating application first. Use the existing state directory, registry, ZIP and allowlists. Direct viewer startup needs the upgraded ZIP. No manifest regeneration or reimport is needed.

[A.3.3 filename compatibility](archive-filename-compatibility-a3-3.md#production-upgrade) also takes effect on startup or refresh. Keep the existing ZIP. For each cached filename discrepancy, the first pass checks both headers for frame declarations missing from the old cache. The refresh log reports this work as `cached_frame_checks`, separately from newly decoded spectra. Check the new per-OBJECT IDs if using an explicit allowlist. The managed launcher enables all eligible entries.

## Sharing a band

Different transitions may use the same `sub_cat`. Observations stay at `<source>/<sub_cat>/<filename>`. The dataset ID hashes the exact OBJECT paired with the canonical transition. A band has a **Transition** selector when it contains multiple verified transitions. **Object filter** selects one or more original labels within that transition. Each opens its own membership, native grid and exports. The catalogue shows actual rest settings from the observations.

A band-level `flagged_obs.dat` is shared across transitions, including those with no current matches. Exact, case-sensitive basenames determine exclusions. A new band can receive one reviewed original list. Existing lists remain in place. Read [ingestion and recovery](archive-ingestion.md) before publishing.

## Refresh, migration and recovery

The registry SHA-256 covers validated settings serialized as compact sorted JSON. List order, mapping order, comments, whitespace and equivalent integral numbers do not invalidate a generation. `index.json` carries the document under `transitions` and its `transition_digest` together with the catalogue. The separate `identification_policy` field records `fits-rest-frequency-v1`. Its change forces reclassification even with an identical registry digest. Review, publication and journal recovery check the generation's policy and registry. A journal from a different policy blocks recovery. Keep the original ZIP and journal intact and use the originating software to finish recovery before upgrading.

Every refresh reevaluates policy against cached FITS declarations independently of SALSA results. It decodes new or changed observations and retries unreadable ones. An older ZIP without a digest migrates on its next refresh. Known policy-only errors are separated from independent checks. Older rejected records with uncertain provenance are decoded again. A changed `sub_cat` sends misplaced observations to review. Removing a rule withdraws those datasets from new opens. Both changes leave original bytes and already opened scientific revisions intact.

A failed validation leaves the last published registry and catalogue available. Check `./start_archive.sh status` and the private `refresh.log`. Correct the named field or restore the last verified file and run `./start_archive.sh refresh`. Automatic refresh retries on the next scheduled run. Cold live startup requires a valid configuration. Publication of pending imports and flags checks for a matching registry. Once linking has begun the recovery journal records the approved snapshot. Keep the journal and ZIP together.

For a direct installation, run the refresh command before first launch, after upgrading an old index and after editing rules. Set `root` and `index` to absolute paths for the FITS root and a private ZIP outside it.

```sh
rt4-archive-refresh --root "$root" --index "$index"
unzip -p "$index" index.json | python3 -m json.tool
unzip -p "$index" review.json | python3 -m json.tool
rt4fv --archive-root "$root" --archive-index "$index" --archive-enable-all
```

Pinned snapshot approvals retain their reviewed membership and digests. The registry governs new inventories and live generations. See the [verification report](archive-transitions-verification.md) for compatibility results.
