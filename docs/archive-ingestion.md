# Importing reduced RT4 observations

## Operator setup

**Imports are disabled by default. Enabling them permits every client admitted to the integrated pilot to append observations permanently.** The application has no individual user accounts. Check the trusted network boundary before granting this capability. Existing listener, peer network, Host, Origin, Referer, Fetch Metadata, CSRF and signed-session checks still apply. The flag operator restriction applies only to flag writes.

Set these literal values in the managed launcher's `archive.conf`, substituting the existing root.

```ini
RT4_ARCHIVE_ROOT=/srv/rt4/fits_sources
RT4_ARCHIVE_ALLOW_UPLOADS=1
RT4_ARCHIVE_MAX_UPLOAD_FILES=3000
```

Environment variables override the file. The optional file count defaults to 3000 and accepts integers from 1 through 10000. It affects archive FITS imports only. The upload switch accepts only `0` and `1`. Start with `./start_archive.sh` or apply changes with `./start_archive.sh restart`. To disable, set `RT4_ARCHIVE_ALLOW_UPLOADS` to `0`, remove any overriding environment value and restart. Keep the existing private state directory and live index. See [pilot configuration](dachstud-pilot.md#optional-observation-imports).

A direct `rt4fv --integrated` launch with [live archive arguments](rt4-archive-pilot.md#initialize-and-start-live-mode) takes `--allow-uploads --archive-max-upload-files 3000`. The equivalent factory settings are `ARCHIVE_ALLOW_UPLOADS=True` and `ARCHIVE_MAX_UPLOAD_FILES=3000`. A standalone or pinned configuration rejects an explicit opt-in. The action is hidden without a writable live root and an eligible writable destination. The server checks availability again before import. Existing viewer uploads and SSDDR handoffs remain session-local.

Use one serving process and one shared private index per root. The operator must control the index directory, staging area and archive directories. Use Linux with directory-relative opens, advisory locks, `O_TMPFILE`, hard links from owned file descriptors through `/proc/self/fd`, atomic rename and working file and directory sync. The archive filesystem must support those operations. Unsupported anonymous staging fails before publication. Newly appended files have mode 0600. The archive and private state may use different filesystems. Budget disk space for staging, the new permanent files and a complete candidate index ZIP. The publisher prepares at most 64 anonymous files at a time.

## Browser workflow

1. Open **Archive → Add observations…**. Select up to 3,000 observations at once with the default settings or drop them into the dialog, subject to browser and operating system picker limits. The queue handles groups of 50 automatically and reports completed files, uploaded files, bytes transferred and validation progress against the total. Interim exact duplicate counts update between groups. Final review checks the complete selection. After validation, add more files in the same way. Use **Remove** to resolve a batch conflict. **Cancel** clears staging without publishing.
2. Filter by status and choose **Inspect** for original header values, the digest, destination and comparison evidence. Summary counts include the whole batch. The table displays 50 entries per page. Selection persists across filters and pages. **Select all ready** and **Import all ready** include Ready entries on every page, including entries hidden by the current filter.
3. Choose **Import selected** or **Import all ready**. Check the count and source list. **Back to review** returns without writing. Only **Confirm import** starts permanent publication. Publication cannot be cancelled. Completion discards unselected staging files.
4. The catalogue reloads while retaining search, source and band when available. Counts include archived exclusions. Reopen explicitly to load the updated membership. The previous viewer revision, local flags, collected traces and analyses and the separate reducer session stay mounted. Reopening replaces the viewer revision.

## Staging and resource limits

[HTTP routes](../src/rt4_simple_fits_viewer/main/imports.py) require the owning viewer session and CSRF header on every operation. A batch has random server-generated identifiers for the workspace and each file. A review generates a new transaction identifier tied to the selection candidates and live generation. Adding or removing files invalidates confirmation. The server accepts only a reviewed identifier list, its revision and an explicit confirmation. It derives every destination from the archive.

[Private staging](../src/rt4_simple_fits_viewer/archive_staging.py) lives in `index.zip.imports/` beside the live index, outside discovery. The application locks that mode-0700 directory for its lifetime. Each upload is a length-delimited binary POST. The browser sends the UTF-8 basename percent-encoded in a header. Filenames must be printable FITS basenames of up to 255 bytes without a leading dot, outer whitespace, slash, backslash or colon. CFITSIO sees a server-generated scratch path. The original bytes remain untouched.

| Resource | Limit |
| --- | --- |
| Browser queue | Two simultaneous uploads per dialog |
| Server validation | Four simultaneous transfers and validations, subject to existing resource admission |
| Files per batch | `RT4_ARCHIVE_MAX_UPLOAD_FILES` defaults to 3000, one active batch per browser session |
| Confirmation request | 1,024 bytes plus 40 bytes per configured file slot for the full selection |
| One observation | 4 MiB original and 4 MiB expanded, including gzip or bzip2 inputs |
| Total per batch and session | 256 MiB submitted bytes, including outstanding reservations and retained invalid rows |
| Global staging | 32 batches and 1 GiB of reserved original bytes per serving process |
| Temporary validation work | Up to two additional file-sized copies per worker and a 32 MiB memory estimate per worker |
| Review and publication | One cached generation, review construction reserves eight times the uncompressed cache size, publication reserves 512 MiB before the existing safety factor |
| Retention | 30 minutes idle, checked on access and swept every minute |

The limits on original bytes exclude filesystem overhead, scratch copies, Waitress ingress buffers, the candidate ZIP and temporary archive inodes. Waitress buffers before Flask admission. Keep the [existing ingress precautions](dachstud-pilot.md#request-boundary-and-remaining-risks). Disk checks and memory estimates cannot guarantee allocation. For scale, 3,000 observed G107 originals at 25,920 bytes each occupy 77,760,000 bytes (74.16 MiB). Increasing the count does not raise the byte budgets. The browser checks the limits before starting the selection and the server independently enforces them as files arrive.

The importer streams files and hashes in 256 KiB blocks. Each validation worker decodes one observation at a time and releases its numerical arrays. Primary and extension cards live in a private file for **Inspect**. Only compact row metadata and matching keys stay in memory.

Invalid content is discarded after validation while the explanation remains. Failed transfers release reservations and remove partial files. Cancellation during upload or validation stops the queue, aborts browser transfers and discards active work as workers finish. The idle clock restarts on completion of each transfer or operation. Active transfers, validation, review and publication cannot expire. Closing the page alone can leave a resumable batch until expiry. Completed imports, cancellation and graceful shutdown remove workspaces. After a crash the next upload-enabled server takes the staging lock and deletes abandoned batch directories. No staging files are needed for journal recovery.

## Scientific checks and destination policy

The [archive reader](../src/rt4_simple_fits_viewer/archive_pilot.py) hashes the exact submitted bytes and uses the pinned SALSA reader for the scientific record, native grid and UTC MJD. The review retains primary and extension cards, including original coordinates, equinox, available frame, instrument, calibration, software and reduction declarations, plus channel count and polarization columns. RT4 FREQ and rest cards are in Hz. Observing-frequency cards and bandwidth are separate MHz quantities. The SALSA radio velocity axis is in km/s. No missing declaration is inferred from a filename or directory.

The upload guard requires a complete primary HDU and one RT4 spectrum extension, full block padding, at most 64 KiB before the table and two scalar floating-point columns with at most 65,536 channels. Review metadata is capped at 8,192 serialized characters per header and 24,000 per staged record. SALSA rejects nonfinite polarization samples. Repeated identity cards, inconsistent UTC time, contradictory rest settings, polarization grids, units and contradictory overlapping source declarations block import. Unsupported structures need independent operator review. No cards or samples are repaired.

The stable dataset key hashes the exact HDU 1 OBJECT and MOLECULE pair. The existing verified M-band `CH3OH 6668` settings are 6,668,518,000 Hz and the established legacy 6,668,518,070 Hz. X-band `CH3OH 12178` uses 12,178,595,000 Hz. Existing SALSA rest-card checks and the restriction on the legacy setting with polarization rest cards remain in force. K band has no verified transition in this pilot.

Only a published, enabled dataset with a single verified source directory and band qualifies. A single existing member directory is reused, including a nested directory. Multiple member folders in one verified band use their existing common band directory. Local and band-level flag lists are checked. Neither coordinate proximity, pointing, display aliases nor filename hints can grant membership. A conventional filename label that contradicts OBJECT requires review. This identifies archive membership only. Physical source identity remains unverified.

## Duplicate and conflict policy

[Matching](../src/rt4_simple_fits_viewer/archive_matching.py) builds hash maps once per live generation from the full cached FITS inventory, including excluded members and review rows where the relevant fields are available. It retains a representative match per key. Non-enabled entries can block an import without exposing private paths. A separate set of counts covers the complete batch. Both copies of an internal collision are blocked until the user removes the unwanted one. Lookup work is linear in inventory size at generation change and linear in batch size thereafter, plus targeted directory and sidecar checks. A review does not decode existing FITS.

| Status | Meaning |
| --- | --- |
| Duplicate | Exact SHA-256 of original bytes, regardless of name. Takes precedence even when that name is already in use. |
| Filename conflict | Destination already occupied, including unsafe entries, or two different uploads proposed for the same path. No overwrite or automatic rename. |
| Possible re-reduction | Different bytes with the same exact OBJECT, transition and SALSA UTC MJD. A filename collision takes precedence. |
| Unassigned | No known eligible source and transition pair. |
| Ambiguous | Conflicting source locations or no unique verified band. |
| Invalid | Malformed, incomplete, contradictory or unsupported input structure. |
| Requires review | Unsupported transition, unresolved or inconsistent label, withheld dataset, unsafe flag scope, read-only folder or a basename that would be excluded. |
| Ready | Validated, eligible destination and no blocking evidence. Only these entries can be confirmed. |

Inspect all reasons when multiple conditions apply. An exact shared UTC MJD on its own does not indicate duplication. Even the full time key only indicates possible reprocessing. Equal-time records already in the archive retain separate identities. Reduced files cannot reliably establish whether two reductions used the same scans, baseline, BBC, software or calibration. Conflicting reductions remain outside the archive. Recompressed originals have different byte digests.

A separate spectral SHA-256 covers both stored Pol 1 and Pol 2 arrays in SALSA channel order, including native edge samples before analysis masking, scalar dtypes, finite masks, native velocity values, channel count and declared polarization and fallback units. Equal arrays with different metadata appear in the evidence. They cannot establish a common physical observation or block an otherwise distinct observation on their own. Comparisons are exact and sensitive to precision, representation and unit declarations. An older incremental cache can lack spectral digests. Newly scanned files acquire them. To populate every record, prepare a fresh private index in a planned maintenance window. Ordinary imports never force this migration.

Flag comparisons use the existing exact, case-sensitive Desktop basename parser. Even an unmatched line or a line associated with another label in a shared band can exclude a new file. Such a match blocks import. The importer never edits a sidecar.

## Publication and recovery

[Publication](../src/rt4_simple_fits_viewer/archive_import.py) holds the same scan lease as manual and automatic refresh and the same publication lock as permanent flags. Contention or a stale review can return HTTP 409. Refresh review and confirm the revised selection. A confirmation checks the index fingerprint, reclassifies the whole batch and checks destination safety again. For selections larger than one group it checks every staged digest before any linking. One incremental preflight checks the archive for external changes. If that pass publishes a changed inventory the selection must be reviewed again.

Under the same locks the publisher processes up to 64 anonymous files at once on the destination filesystems. It checks each digest while copying and syncs each file. Before linking each group, it atomically updates a single synced private `index.zip.import-pending` journal with the transaction, destination directories, all prepared inode identities, digests, dataset and entry IDs and IDs still awaiting preparation. Each directory is reopened component by component without following links and checked against its prepared identity. Each filename is created atomically without replacement and its directory synced. Linked files are permanent. Other processes inspecting the filesystem can see a prefix of the batch. After the final group the catalogue publishes one new ZIP via the ordinary incremental scanner and atomic index replacement. It verifies the linked members against their dataset and SHA-256 before clearing the journal. Startup, subsequent publishers and live catalogue reads check for pending recovery.

If a write fails, the operation returns an error. After linking begins the report separates committed links, a failed link if applicable and unattempted files. A failed index update can leave every file committed. Anonymous unlinked files vanish when descriptors close. Recovery preserves surviving links, rebuilds the incremental index and verifies membership. It never deletes an observation or retries an unlinked file automatically. If recovery cannot verify the result, catalogue access fails closed until the operator resolves the problem.

* For HTTP 503 or a lost response, check the private `rt4fv.log` and `refresh.log` and the archive before retrying. UTC events include the transaction, direct peer, counts, affected source directories and dataset IDs, elapsed time and failure or recovery outcome. No payloads, cookies or CSRF tokens are logged.
* Restore the correct mount, permissions and free space. Retain the index and pending journal together. Run `./start_archive.sh refresh` or restart the same pilot. Investigate unresolved directory or content changes before further transfers. Never delete existing FITS to undo a partial import.
* External writers do not take these locks. Coordinate transfers with the operator. Atomic no-replace prevents overwriting a late arrival. Changes after the final check, including a simultaneous external copy under a different name, cannot be ruled out. Existing integrity checks still run on open.

Direct SSDDR ingestion, manual assignment, new source or transition creation, replacement, reduction versioning and individual accounts remain deferred. See [local verification](archive-ingestion-verification.md).
