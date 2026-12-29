# MOLECULE audit and versioned corrections

The Linux pilot runs this audit at startup, restart, manual refresh and scheduled refresh. A standalone report uses the same index, locks and private state without opening an HTTP listener. The three pilot launchers accept the same arguments.

```bash
./start_archive.sh molecule-report
# Equivalent commands in the installed environment
rt4-online molecule-report
python -m rt4_online molecule-report
```

Read the printed summary or refresh.log. The first upgrade scans old entries once to collect missing header evidence. A subsequent registry edit reclassifies cached products without decoding their amplitudes. Rejected unreadable products can be retried. Start and audit commands never correct FITS. A pending transaction stops the pilot scan until write-side recovery.

## Reading the private report

The state directory is private to one operator and one archive. A new audit publishes a directory named molecule-UUID with report.csv, manifest.json, stats.json and summary.txt. The last atomic publication is molecule-current.json, which pins the report ID, checksums and verification record. Keep notes elsewhere. Other writers can change the generation before the next refresh. Review a fresh plan after any import, replacement, flag edit, failed audit or configuration change.

An ordinary refresh still scans the archive. For an unchanged generation the pilot may reuse a complete report after checking the registry, policy, inputs, membership and all four private files under the publication lock. An older receipt, missing evidence or a changed artifact requires regeneration. Use `molecule-report` to force a new report. The scan counters in a reused manifest describe its creation. Check the latest refresh log for current counters. A new verification also expires an interactive approval in progress.

Read the index and MOLECULE fields in pilot status separately. Created records the report time and Verified the latest successful check. An index can be published even when the subsequent audit failed. In this case the pointer is withdrawn. Inspect refresh.log, resolve the error and rerun `molecule-report` before planning corrections. An incomplete report permits inspection only. A successful verification does not authorize edits. Normalization still scans under lock and compares every proposed record.

Only scripted writes require the absolute manifest path printed by the audit. Keep these files private. CSV quotes all fields and guards formula prefixes. Use the JSON for exact input values. The observation ID in this report is SHA-256 of the UTF-8 archive-relative path, stable across replacement. The dataset ID is the indexed archive ID. The source filter matches the original FITS OBJECT. The band is the second directory component. A missing dataset indicates an unpublished row. Flags are included and never changed.

The archive requires HDU 1 FREQ in Hz, even when RESTFRQ permits diagnosis. All supplied effective REST declarations and paired polarization values must agree with the archive tolerance. RDECL and receiver tuning history are provenance. The YAML identification intervals and discrete restrictions resolve the line. SALSA must independently identify the same label. Neither directory nor original text selects a line.

| Action | Operator decision |
|---|---|
| none | Already canonical. No replacement. |
| eligible | Review cosmetic, alias, missing or unrecognized text with an unambiguous admitted product. |
| confirm | Another line or species is recognizable. Verify tuning and observation records first. Explicit acknowledgment required. |
| blocked | Inspect block and validation. Resolve ambiguous identity, withheld membership, REST, HDU, configuration, compression or flag issues separately. |

The action describes metadata eligibility. It cannot grant permissions. A product missing required HDU 1 MOLECULE is withheld by the locked reader. The report proposes a label, but replacement cannot promote a withheld product. Extra unsupported HDUs are also withheld. A partial report with skipped entries or read errors cannot authorize a batch.

### Reviewing labels across HDUs

After upgrading, run `molecule-report` again. The writer rejects manifests from the earlier `rt4-molecule-1` policy even if their digest and index generation still match. In `rt4-molecule-2`, compare `labels` with `missing_hdus` in JSON or CSV. The latter lists zero-based HDUs with a blank declaration and includes HDU 1 if its required card is absent. An absent optional card stays absent.

Every existing MOLECULE card is a write target, including one in a supported RT4TUNE extension. Repeated cards in one HDU, invalid types and distinct nonblank declarations block replacement. When only one distinct nonblank label remains, a recognizable different transition takes precedence over missing text. For example, primary `CH3OH 6668` and blank HDU 1 with FREQ 12178594730 Hz yield OTHER_TRANSITION and missing_hdus [1]. A published, otherwise valid product needs explicit confirmation. An admission failure still blocks it. Batch approval alone skips both cases. Staging repeats the diagnosis on the original bytes before patching.

The [RT4-056 follow-up](https://github.com/dachshund-ncu/rt4-docs/tree/main/docs/rt4-056/uzupelnienie) explains the legacy X converter. Its fixed label is evidence about conversion. Retrieve independent tuning records before authorizing a correction. Keep ambiguous archive identities blocked.

## Review and apply

Run from the installation directory as the serving Linux account. Start with a preview. The second command requests an interactive write of eligible corrections only.

```bash
./start_archive.sh normalize-molecule
./start_archive.sh normalize-molecule --apply
```

Without `--manifest` the command locates the current private report, scans for changes and regenerates a missing or stale report before review. Check the archive, report ID and UTC, filters, selected count, blocked count, skipped conflicts, label changes and backup location. An empty plan exits without prompting. A preview or cancellation may refresh the private index and report. Neither creates replacement versions.

For a nonempty write both input and output must be terminals. Only `y` or `yes` (case insensitive) accepts. Enter, other answers, EOF and Ctrl+C at the prompt cancel. The question holds no operation, refresh or publication lock. A concurrent refresh, changed file, configuration or registry can invalidate approval. Run the command again and review the new plan. Never pipe answers into it.

If a report fails integrity checks, investigate the private state and ownership before regenerating with `./start_archive.sh molecule-report`. Resolve skipped entries and read errors before retrying an incomplete audit. A write requires [upload and replacement permissions](archive-configuration.md#controlled-replacement), both `RT4_ARCHIVE_ALLOW_UPLOADS=1` and `RT4_ARCHIVE_ALLOW_REPLACEMENTS=1` in the active configuration and in any running pilot. Restart a running pilot after authorized configuration changes. The command never enables either setting. File permissions, single-link checks, batch limits and space checks still apply.

### Semantic conflicts

Ordinary approval skips OTHER_TRANSITION. Only after independent review and authorization, use an exact observation ID or the single status OTHER_TRANSITION with `--acknowledge-conflict`. Keep scope filters on the write command. For example, preview an X-band selection and then request confirmation for that selection.

```bash
./start_archive.sh normalize-molecule --status OTHER_TRANSITION --acknowledge-conflict \
  --transition 'CH3OH 12178' --band x_band
./start_archive.sh normalize-molecule --apply --status OTHER_TRANSITION --acknowledge-conflict \
  --transition 'CH3OH 12178' --band x_band
```

Use `--source` for exact OBJECT, `--transition` for the archive label and `--observation` for a report observation ID. Repeat a filter for alternatives. Different filters combine with AND. Blocked rows remain excluded. No option supplies a replacement string.

### Scripted writes

An explicit manifest pins a reviewed report. It is never substituted. **With an explicit manifest, --apply commits without a terminal question.** A stale path requires a new review.

```bash
read -r -p 'Manifest path: ' M
./start_archive.sh normalize-molecule --manifest "$M" --status COSMETIC
./start_archive.sh normalize-molecule --manifest "$M" --status COSMETIC --apply
```

## Recovery

Record the transaction ID. Each batch uses the [existing replacement journal](archive-replacement-a3-report.md). The history directory index.zip.versions/TRANSACTION contains original FITS, a manifest with old and new SHA-256, Linux account, labels, reason and registry information, and the final outcome. Keep history and index together. If the command reports a commit but report publication fails, regenerate the report before considering another write.

For an intentional restore, use the committed normalization ID printed with the count and backup directory. Omit the manifest for interactive confirmation or supply a reviewed current manifest for scripted use. This creates a separate version and requires the current product to match the committed replacement. Filters also apply to restoration.

```bash
read -r -p 'Normalization transaction: ' TX
./start_archive.sh normalize-molecule --restore "$TX"
./start_archive.sh normalize-molecule --restore "$TX" --apply
```

After an interruption, preserve the journal, state and backups. Never delete a pending marker. With the writer account, after checking space and mount identity, use the existing write-side recovery path under both locks. This operation can restore original FITS. Use the same root, index and transitions configuration as the pilot.

```bash
rt4-archive-refresh --root "$RT4_ARCHIVE_ROOT" --index "$RT4_ARCHIVE_STATE/index.zip"
./start_archive.sh molecule-report
```

Set both shell variables explicitly from the active configuration for this lower-level tool. Check outcome.json for committed or rolled_back. An interrupted staging step before the journal may leave an uncommitted backup folder. It has no authority to restore files. A mismatch during rollback requires operator investigation. Preserve evidence and resolve the obstruction before retrying recovery.
