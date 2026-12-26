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

The state directory is private to one operator and one archive. Each successful audit publishes a directory named molecule-UUID with report.csv, manifest.json, stats.json and summary.txt. The last atomic publication is molecule-current.json, which pins the report ID and SHA-256. The next pilot refresh retires the preceding report. Keep notes elsewhere. Treat reports as snapshots. Other writers can change the generation before the next refresh. Always regenerate after an import, replacement, flag edit, failed audit or configuration change.

Use the absolute manifest path printed by the audit. Keep these files private. CSV quotes all fields and guards formula prefixes. Use the JSON for exact input values. The observation ID in this report is SHA-256 of the UTF-8 archive-relative path, stable across replacement. The dataset ID is the indexed archive ID. The source filter matches the original FITS OBJECT. The band is the second directory component. A missing dataset indicates an unpublished row. Flags are included and never changed.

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

Use the serving Linux account. The normal [upload and replacement controls](archive-configuration.md#controlled-replacement) must both equal 1 for changes. A running pilot must also have both permissions. Existing file permissions, single-link checks and the configured upload batch limit apply. Report and preview do not require write authorization for the archive.

```bash
./start_archive.sh normalize-molecule
# Set M to the current manifest path printed by the report.
read -r -p 'Manifest path: ' M
./start_archive.sh normalize-molecule --manifest "$M" --status COSMETIC
./start_archive.sh normalize-molecule --manifest "$M" --status COSMETIC --apply
```

The following example previews an explicitly selected semantic conflict. Only append --apply after independent approval. Repeat a filter to select multiple exact values. Different filters are combined with AND. Without filters, --apply selects all eligible corrections and skips conflicts.

```bash
read -r -p 'Observation ID: ' ID
./start_archive.sh normalize-molecule --manifest "$M" --observation "$ID" --acknowledge-conflict
./start_archive.sh normalize-molecule --manifest "$M" --status OTHER_TRANSITION \
  --transition 'CH3OH 12178' --band x_band --acknowledge-conflict
```

Use --source for an exact OBJECT and --transition for the archive label. The conflict option requires explicit IDs or the single status OTHER_TRANSITION. A new refresh requires a new manifest. No CLI option supplies the replacement string.

## Recovery

Record the transaction ID. Each batch uses the [existing replacement journal](archive-replacement-a3-report.md). The history directory index.zip.versions/TRANSACTION contains original FITS, a manifest with old and new SHA-256, Linux account, labels, reason and registry information, and the final outcome. Keep history and index together. If the command reports a commit but report publication fails, regenerate the report before considering another write.

For an intentional restore, get a fresh report, set M to its new path and supply the committed normalization ID. This creates a separate version and requires the current product to match the committed replacement. Filters also apply to restoration.

```bash
read -r -p 'Normalization transaction: ' TX
./start_archive.sh normalize-molecule --manifest "$M" --restore "$TX"
./start_archive.sh normalize-molecule --manifest "$M" --restore "$TX" --apply
```

After an interruption, preserve the journal, state and backups. Never delete a pending marker. With the writer account, after checking space and mount identity, use the existing write-side recovery path under both locks. This operation can restore original FITS. Use the same root, index and transitions configuration as the pilot.

```bash
rt4-archive-refresh --root "$RT4_ARCHIVE_ROOT" --index "$RT4_ARCHIVE_STATE/index.zip"
./start_archive.sh molecule-report
```

Set both shell variables explicitly from the active configuration for this lower-level tool. Check outcome.json for committed or rolled_back. An interrupted staging step before the journal may leave an uncommitted backup folder. It has no authority to restore files. A mismatch during rollback requires operator investigation. Preserve evidence and resolve the obstruction before retrying recovery.
