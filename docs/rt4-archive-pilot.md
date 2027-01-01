# RT4 reduced FITS archive pilot

See [A.3.1 source collections](archive-unified-source-loading-a3-1.md) for the selection model, [A.3.3 filename compatibility](archive-filename-compatibility-a3-3.md) for filename diagnostics and [A.3.4 frequency identification](archive-frequency-identification-a3-4.md) for the current live inventory and upgrade procedure. The counts in the earlier pilot verification sections describe historical runs.

On 18 December 2026 the read-only inventory of `/home/michu/Data/metvar_archive/fits_sources` proposed **401 datasets with 56,622 file occurrences**. Another **2,714 FITS files** need review. All 59,336 FITS files decoded. A dataset here groups a literal observation label and a verified RT4 transition setting. Physical source identification remains open.

## Integrated RT4 prototype

For managed Linux startup use [the pilot launcher](dachstud-pilot.md). It refreshes the index, serves all eligible datasets on loopback by default and supports explicit trusted LAN access.

After [initializing the live index](#initialize-and-start-live-mode), run this command from the repository. This example makes every eligible dataset available on loopback.

```sh
uv run --locked rt4fv --integrated \
  --archive-root /home/michu/Data/metvar_archive/fits_sources \
  --archive-index build/live-archive/index.zip --archive-enable-all
```

Open [the application root](http://127.0.0.1:5000/) for **Archive**. The same navigation bar offers **RT4SV++ Online** and **SSDDR Online**. Use the tabs to switch views in place. The first visit to each tool loads its existing page in a same-origin frame. Returning keeps the plots, viewer selection and any unfinished reduction mounted. Re-entering Archive refreshes catalogue metadata and retains the search and selection when available. Opening a dataset replaces only the viewer. On SSDDR's **Final spectra**, use **Open in RT4SV++ Online** next to **Download FITS** to [open the current finalized product](ssddr-online.md#open-a-completed-reduction-in-the-viewer). The viewer receives the observation directly from private SSDDR storage. This action never adds an archive entry, modifies approvals, writes the archive root or refreshes the index. The admitted viewer revision survives expiry of the SSDDR link and product.

`--integrated` also works with [explicit live IDs](#enable-specific-ids) or a [pinned manifest and approvals](#open-approved-snapshots-in-rt4sv-online). It requires an archive configuration. The equivalent factory setting is `INTEGRATED=True`. The prototype uses a single Waitress listener. Viewer actions return to `/viewer` and the existing [SSDDR application](ssddr-online.md) runs under `/ssddr/` with its own signed session, storage, upload limits and reduction queue. The factory forwards `SSDDR_*` settings and accepts `SSDDR_ASTRONOMY_DIR` for [local astronomy resources](ssddr-online.md#local-astronomy-resources). The reducer's idle expiry still applies. A full browser reload can reset local plot and scan controls.

The [shared top bar](../src/rt4_online/topbar/templates/_topbar.html) shows a book for Archive and the two application icons beside their tabs. Choose **Light** or **Dark** next to the NCU logo. The [theme script](../src/rt4_online/topbar/static/theme.js) repaints the mounted plots in place. A tool opened later inherits the current theme. The browser saves one preference per origin under `rt4-viewer-theme`. An earlier SSDDR preference is carried over if no viewer preference exists. With browser storage blocked, the choice lasts for the current page.

Without `--integrated`, `rt4fv` starts in the viewer, including when given archive options. Running `uv run --locked ssddr-online` still starts just the reducer on port 5001. Each standalone app has its own title, icon and tools in the same header layout. Different ports have separate browser storage.

## Live observational archive

Use [transaction history](molecule.md#find-a-transaction-after-closing-the-terminal) to find versioned products by UTC, FITS OBJECT or filename. Only committed MOLECULE corrections have an interactive CLI restore. Complete replacement follows the [separate version review](archive-replacement-a3-report.md#recovery-and-restoration).

The integrated pilot can optionally [import reduced observations](archive-ingestion.md) into writable datasets and create reviewed sources and missing verified bands. The default is disabled. The same upload permission enables **Add to archive…** and the [selected and all-reduced SSDDR actions](ssddr-online.md#add-reductions-to-archive). They open the standard review and retain both mounted tools. Additions require **Confirm addition**. [Controlled replacement](archive-replacement-a3-report.md) requires separate authorization and **Confirm replacement**. Include the original [Desktop list](archive-ingestion.md#importing-flagged_obsdat) with each new band to preserve exclusions. Imports share the live refresh and flag publication locks. Additions leave existing FITS intact. Keep pinned snapshots on an independent immutable tree. See [Firefox acceptance and full-inventory measurements](archive-ingestion-verification.md).

Use **live mode** for a changing collection of observations. Enabling a stable dataset ID allows future validated members of that same dataset to appear after refresh or a confirmed import. Use [pinned snapshots](#open-approved-snapshots-in-rt4sv-online) when a specific membership and flag record must be reproducible. Both modes use the existing Archive page and **Open in RT4SV++ Online**. Omitting all archive options leaves the standalone viewer unchanged.

### Initialize and start live mode

From the repository on Linux, choose a private, persistent state directory outside the data tree. The generated index has mode 0600. Run the viewer and the refresh command under the same account. The following commands build the first generation, list candidate IDs and print the review report. Run the scan with read-only access to the FITS root.

```sh
root=/home/michu/Data/metvar_archive/fits_sources
mkdir -p -m 700 build/live-archive
index="$PWD/build/live-archive/index.zip"
uv run --locked rt4-archive-refresh --root "$root" --index "$index"
unzip -p "$index" index.json | python3 -m json.tool
unzip -p "$index" review.json | python3 -m json.tool
```

Check the literal labels, transitions and counts under `datasets` in `index.json`. Use `unzip -p "$index" "datasets/$id.json" | python3 -m json.tool` to inspect one complete entry after setting `id` to its exact key. Keep the ZIP private. It contains operator metadata, including paths and disabled candidates. The ZIP contains no FITS or sidecar payloads.

### Enable all eligible datasets

Use this option when every dataset accepted by the current **and future** live index generations should be available to viewer users. With the root and index from the initialization step, launch the viewer with

```sh
uv run --locked rt4fv --archive-root "$root" --archive-index "$index" --archive-enable-all
```

The equivalent Flask factory call is

```python
from rt4_online import create_app

app = create_app(config={
    "ARCHIVE_ROOT": "/home/michu/Data/metvar_archive/fits_sources",
    "ARCHIVE_INDEX": "build/live-archive/index.zip",
    "ARCHIVE_ENABLE_ALL": True,
})
```

`ARCHIVE_ENABLE_ALL` defaults to `False` and requires a boolean. Both live selection modes require a root and a live index. Startup rejects combining enable-all with `--archive-enable` (`ARCHIVE_ENABLED`) or either pinned setting, `--archive-manifest` or `--archive-approvals`.

The catalogue and open route use the same published dataset map. Within each source and band, enable-all sorts by literal OBJECT, transition and stable ID. It uses only accepted members. Review files, withheld datasets and skipped paths remain unavailable. After a successful refresh, newly eligible IDs appear automatically and removed or withheld IDs stop opening, even from a previously loaded page. Existing workspaces keep their revisions and session-only edits. Counts in Archive still precede archived flag filtering.

### Enable specific IDs

For example, the following command enables the two M-band IDs used in the verification below. Replace them with your own selection. Each `--archive-enable` adds one ID. The order of these options determines the order within a band.

```sh
uv run --locked rt4fv --archive-root "$root" --archive-index "$index" \
  --archive-enable rt4-v1-550983986534b33bcf46b1b5f9a492f2da890c89053f63f1334944aa365aed1e \
  --archive-enable rt4-v1-4b4a467a7508866392ac4919025222a6d46d652d874e1acb9adee92e96344536
```

The equivalent factory configuration uses `create_app(config={"ARCHIVE_ROOT": root, "ARCHIVE_INDEX": index, "ARCHIVE_ENABLED": [id1, id2]})`. Live titles use the literal OBJECT. Changing the explicit list requires restarting the viewer. Changing membership only requires a refresh. A missing or withheld ID stays unavailable until a generation contains it. Disabled IDs are absent from Archive and rejected on open.

### Refresh index

The [managed pilot](dachstud-pilot.md#automatic-archive-refresh) runs incremental refresh hourly by default and supports `./start_archive.sh refresh` at any time. Direct live viewer installations can run the following command separately, using the same values for `root` and `index`.

```sh
uv run --locked rt4-archive-refresh --root "$root" --index "$index"
```

Re-enter **Archive** from the viewer or reload `/archive` to see the new UTC generation time, counts and recent observations. Only the managed pilot schedules scans. The browser has no scan action or control over server paths. A summary already on screen stays as rendered until revisited. Opening always uses the latest generation available when the server handles the request.

The [refresh command](../src/rt4_online/archive_live.py) enumerates names and compares each root-relative path's device, inode, size, nanosecond modification time and nanosecond change time against `cache.json`. Unchanged hashed observations reuse their previous validation results and digests. Added or changed files are staged privately, hashed and decoded. Deleted paths drop out. Sidecars are reread, and all associations are reconsidered, including conflicts involving unchanged files. The printed `scanned` and `reused` counts refer to FITS. Refresh the existing index after a registry edit. The scanner rechecks transition policy on cached headers and records the validated snapshot and `transition_digest` in `index.json`. See the [configuration guide](archive-configuration.md) and [A.2.1 verification](archive-transitions-verification.md).

* A malformed spectrum or individual FITS file with denied read access goes to `review.json`. A failed read without a digest or decoded MJD is retried even when its stat fingerprint has not changed. The live reader checks the staged length against the FITS extension end, including block padding. Changed stat fingerprints during validation, directory changes during traversal and failed enumeration abort the attempt. A second traversal checks member and flag fingerprints before publishing changes. Previously indexed archives that appear empty or entirely unreadable keep their last good generation. Legitimate individual removals still take effect.
* External writers should complete files outside the discovery pattern and use an atomic rename into place. A paused or preallocated transfer can look like a structurally valid complete FITS. Stat checks cannot prove writer intent or detect changes after the final check. The viewer still verifies member bytes on open. The indexer never writes FITS files.
* A nonblocking per-index lock (`index.zip.refresh.lock` for the default index) serializes scans. Refresh takes the existing directory publication lock to recover any pending journal and pin the starting ZIP. It releases that lock while scanning and preparing a synced temporary ZIP. At commit it takes the lock again, recovers if needed and checks both the root and starting index identities. If **Apply flags** published first, the refresh discards its candidate and retries on a later scan. A busy publisher can also defer a scan. Catalogue reads and opens can continue on a pinned generation.
* When the registry, cached rows, sidecar digests and discovery issues match, refresh reports `published=false` and leaves the ZIP, UTC generation and in-memory catalogue unchanged. The first refresh of an older index adds sidecar comparison metadata. Subsequent `index.json` statistics describe the last publication. Use the CLI or log for the latest scan. A rename counts as one removal and one addition. `publication_seconds` covers ZIP creation, sync, replacement and directory sync. The final input check is part of total scan time. See [measurements and verification](archive-refresh-verification.md).
* Catalogue requests check the index file identity and read only enabled metadata when a generation changes. Every open takes one generation's ordered members and flag digest together. Publication during admission cannot splice generations. The existing session, CSRF, revision, resource, path and byte-integrity checks still apply. An edit on disk after indexing can fail an open. Refresh after completing writes and try again. A refresh is not a filesystem snapshot.

### Discovery, grouping and flags

[Historical filename differences](archive-filename-compatibility-a3-3.md) are provenance warnings in live discovery. The Archive summary counts affected members before exclusions for the selected OBJECT values. **Observation Properties** shows the original OBJECT, **Filename label** and **Archive provenance**. The first refresh of an old ZIP reuses validated spectra and checks the frame cards of cached discrepancies once. A surviving scientific, location or flag-scope failure still prevents admission. Pinned inventory and staged uploads retain the strict comparison.

[Amplitude-unit coverage](archive-amplitude-unit-audit-a3-2.md) is calculated from decoded active observations at open time. Missing declarations alone never exclude an observation. Select compatible aliases with **Object filter** if declared units conflict. In the viewer, **Flags** shows each unit and **Use in session** restricts the current selection without writing an archive list.

The scanner descends through a Galactic-coordinate directory (numeric longitude and signed latitude, optional G prefix), then a safe band component, including nested directories. This retains evidence of misplaced files and previously configured bands. It uses directory descriptors and no-follow opens, leaves inputs in place and never traverses symlinks. The first two path components supply the source location and band hints even for deeply nested files.

The [pilot validation rules](#evidence-and-grouping-policy) apply to the original headers. Stable IDs use the same exact OBJECT and verified transition as the pinned inventory. Directory names cannot fill missing molecule, rest frequency or identity information. The registry maps the unique frequency-identified transition to its required `sub_cat`. Discrepant MOLECULE values remain inspectable and contribute to the catalogue count. Unknown lines and misplaced observations go to review. A change to the mapping never moves files. A label spanning different source directories goes to review across the whole generation. Distinct labels retain separate dataset IDs. Eligible labels in one source, band and transition form a single viewer collection. Equal MJDs remain separate occurrences ordered by relative path.

A live band-level `flagged_obs.dat` applies to the band's direct and nested members using the [existing exact basename rules](#desktop-220-and-online-matching). One key excludes every matching occurrence. Each candidate in a shared scope records the list digest, including candidates with zero matches. Only exact matches exclude observations. Without a band list, a nested list can apply when all members share its directory. Competing lists, a local list spanning only part of a candidate, unsafe sidecars and malformed lists withhold affected datasets for review. Unmatched names are reported. Complete exclusion fails on open. The next refresh captures additions, changes or removal of a sidecar. Every open verifies the indexed bytes, admits even excluded FITS and initializes the normal **Flags** controls. A running workspace retains its original observations and session-only flag edits across refreshes. Reopening starts from the new generation's archived flags.

### Integrated verification on 19 December 2026

Firefox opened Archive at `/` and compared the full read-only live index with **401 datasets in 331 numerically ordered source rows**. Search and band switching produced zero FITS opens, sidecar opens, spectrum loads or revision changes. Searching `XCePa` selected X on the same row as M. Searching `S252` selected `188.946+0.886`, whose review-only X band was absent.

The shared-header regression found one header and theme selector on all three tabs and in both standalone apps. Firefox restored Light after a reload and opened both tools in that theme. Switching to Dark and back changed the plot colors while preserving both frame documents, viewer revision, selected observation, viewer zoom, LHC pair 2, the accepted first pair and the reducer's horizontal and vertical zoom. The searches `109.871+2.114`, `G109.871+2.114` and `g109.871+2.114` each showed only the Cep A directory. Searching `ch3oh 12178` matched the rows containing that transition and selected X.

Each open sent the selected ID in one form POST without uploading FITS. The test compared the opened filenames in order and the actual excluded occurrences with the selected entry and its own sidecar.

| Directory | Band | OBJECT | Active | Archived exclusions |
| --- | --- | --- | ---: | ---: |
| 109.871+2.114 | X | xcepa | 24 | 7 |
| 109.871+2.114 | M | cepa | 1,548 | 7 |
| 27.365-0.166 | M | g27p365 | 50 | 0 |
| 27.365-0.166 | M | g27p36 | 51 | 0 |
| 107.29+5.64 | M | g107p29 | 3,338 | 1 |

The test accepted LHC pair 1 of the genuine frequency-switch RAW fixture and left pair 2 in progress. Switching through all three tabs preserved that decision and scan, the viewer revision, selected observation and zoom. Opening another dataset left SSDDR intact. Standalone SSDDR also prepared the observation and accepted the first pair. Standalone viewer upload and glob, pinned snapshots, failed replacement and disposable live refresh passed.

A separate Firefox check used two disposable pinned entries with unresolved directories. Both stayed visible, and mixed-case searches for an approved alias and catalogue identifier selected the intended entry without file reads. In a disposable live archive, adding a nested file and refreshing raised the displayed count from two to three. Returning to the viewer kept the two original observations and revision. Reopening loaded all three.

Repeat the [Firefox check](../tests/browser_archive.py) with the local index and reviewed pinned pair. The test uses disposable reducer storage, disables background calibration downloads and needs the local astronomy cache.

```sh
uv run --locked python tests/browser_archive.py \
  --root "$root" --live-index "$index" \
  --manifest build/rt4-archive-flags/manifest.json \
  --approvals build/operator-approvals.json \
  --raw ../ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2
```

All **185 application tests** and three Node suites passed. Both pip and uv wheel installations served the catalogue, viewer and mounted reducer. The full Firefox run also passed with the pip-installed launchers.

### SSDDR handoff verification

The Firefox command above now also completes a real reduction in integrated mode and repeats it in standalone SSDDR. The [handoff comparison](ssddr-online.md#integrated-fits-handoff) verified the stored FITS, native grid, UTC MJD and all four polarization arrays. A stale request and a separate session could not replace the viewer. The disposable catalogue IDs and index bytes stayed unchanged. All **193 application tests** and three Node suites passed. Both pip and uv wheel installations included the action and route.

### Live verification on 19 December 2026

The enable-all check used the existing local ZIP read-only. Firefox compared every catalogue ID with the current generation and listed **401 eligible datasets**. Searching for `g107p29` and `cepa` produced zero FITS opens, sidecar opens, spectrum loads or revision changes. The two opens used the existing form POST without uploading files. G107 had 3,338 active observations and one archived exclusion. Cep A had 1,548 active observations and seven exclusions.

Repeat with the following command using the initialized `root` and `index`. The optional `--live-index` adds the full catalogue check to the existing pinned, disposable live and standalone browser tests.

```sh
uv run --locked python tests/browser_archive.py \
  --root "$root" --live-index "$index" \
  --manifest build/rt4-archive-flags/manifest.json \
  --approvals build/operator-approvals.json
```

All **183 application tests** passed after the enable-all change. The disposable tests checked CLI and factory configuration, conflicting settings, admission limits, integrity failures and refreshes that added, removed and withheld IDs. Direct open requests agreed with catalogue visibility throughout. Both pip and uv wheel installations listed the full generation.

### Initial live index verification

The read-only smoke scan of the supplied root produced **401 datasets, 56,622 candidate observations, 2,714 review files and 35 flag review items**. All 401 dataset entries matched the existing flagged pilot manifest, including order, metadata, hashes and sidecar declarations. The first run took about 111 seconds. The next run reused **59,336 of 59,336 FITS** and took about 3.6 seconds on this machine. The live Flask client opened G107 with 3,338 active observations and one exclusion, then Cep A with 1,548 active observations and seven exclusions.

The [Firefox test](../tests/browser_archive.py) uses a disposable tree and the actual refresh CLI while Waitress stays running. It opened three indexed observations with one archived exclusion. Adding direct and nested files with equal MJDs and one malformed file yielded five indexed observations and one review file. The recent list showed both new names. The original viewer kept two active observations and the same revision. Reopening produced four active observations with the archived exclusion restored. Each open sent one form-encoded request without an upload. A failed refresh retained the previous index bytes and a changed FITS failed opening without replacing the viewer.

Repeat the [Archive screen verification commands](#archive-screen-verification) with the existing pinned pilot inputs. The browser script includes live, pinned, failed replacement, standalone upload and CLI glob checks. Run `uv run --locked python -m pytest -q tests/test_archive_live.py` for the [live regressions](../tests/test_archive_live.py), including publication during open, unreadable file retry, ambiguous lists, conflicts, restored mtimes and failed traversal or replacement. All **177 application tests** and **12 Node tests** passed. Pip with locked dependencies and an offline uv wheel installation passed dependency checks, refreshed the live index and served both catalogue modes. Firefox passed the live and flagged pinned workflows with the pip-installed launcher. The historical unflagged G107 regression and the full standalone browser smoke suite also passed.

## Open approved snapshots in RT4SV++ Online

The candidate manifest describes what the dry run found. A separate operator-maintained JSON file grants access to specific snapshots. Only entries in that file appear in **Archive** or can be opened through the server.

### Migrate the G107 pilot

Keep the existing `--archive-root` and `--archive-manifest` paths. Replace `--archive-dataset ID` with `--archive-approvals FILE`. For `create_app(config=...)`, keep `ARCHIVE_ROOT` and `ARCHIVE_MANIFEST` and replace `ARCHIVE_DATASETS` with `ARCHIVE_APPROVALS`, a path to the approvals file. The old ID-only configuration is rejected.

The [checked-in example](rt4-archive-approvals.example.json) combines the original unflagged G107 pin and a flagged Cep A pin. It cannot be used directly with either complete local pilot manifest. The server rejects a mismatch even when another entry matches. Use the [reviewed flagged pair](#manifest-and-operator-migration) for both datasets. To reproduce the original **unflagged** G107 pilot from the repository, use the historical single-entry file shown under [Approvals file format](#approvals-file-format).

```sh
original=$(mktemp)
git show c2686e1:docs/rt4-archive-approvals.example.json > "$original"
uv run --locked rt4fv \
  --archive-root /home/michu/Data/metvar_archive/fits_sources \
  --archive-manifest build/rt4-archive-pilot/manifest.json \
  --archive-approvals "$original"
```

The launcher defaults to `http://127.0.0.1:5000/`. Omit all three archive options for standalone mode. Run `uv run --locked rt4fv` for the welcome screen and browser upload, or `uv run --locked rt4fv 'sample_data/*.fits'` for a launcher-expanded glob. Archive controls are absent and both `/archive` and `/archive/open` return 404 in standalone mode.

### Browse the Archive

In integrated mode start at the application root. In viewer mode open **Archive** from the welcome screen or viewer header, or visit `/archive` directly. The [Archive page](../src/rt4_online/templates/archive.html) lists source directories on the left and shows the selected dataset on the right. On narrow screens the scrollable list sits above the summary.

* Each Galactic-coordinate directory gets one row, ordered by numeric longitude, signed latitude and finally the exact directory spelling. The directory defines the intended source grouping for loading. It does not certify physical identity. The recorded file paths must agree on a directory. Unresolved or conflicting datasets keep individual rows marked **Source directory unavailable** at the end. No filesystem lookup is needed.
* Select a band tab to see its eligible datasets. The catalogue derives the tabs from the enabled or approved choices. A missing or conflicting band is marked **Band unavailable**. When several transitions share a band, use **Transition** to select one. The selector stays hidden for a single choice. Pinned choices within a band retain approval order.
* **Object filter** appears when a transition has several eligible OBJECT labels. **All aliases** is the default. Check individual labels or use **Select all** and **Clear selection**. Counts, dates, equipment, coordinates and recent observations follow the selection. Counts precede exclusions, which appear separately when indexed. Opening requires at least one selection.
* Search ignores case and matches directory labels, original OBJECT values, display names, transitions, approved aliases and catalogue identifiers. The initial `G` is optional in Galactic labels such as `G109.871+2.114`. Search compares label text only and performs no sky-region calculation. An exact label takes priority over a substring. For example, `xcepa` selects X at `109.871+2.114`, while `cepa` selects M. Other eligible bands in the same row remain accessible. Tab to the source list and use the arrow keys to select a row. In the band tabs use Left, Right, Home or End. Tab through the available selectors and then **Open in RT4SV++ Online**. Searching for an alias locates its collection with all aliases selected.

For pinned snapshots the [server](../src/rt4_online/archive.py) builds summaries at startup after verifying each approved entry digest. Live summaries come from the current cached index generation. The [browser](../src/rt4_online/static/scripts/archive.js) filters and switches summaries locally. No FITS or flag file is read and no revision is created while browsing. A direct visit also defers any CLI seed until the viewer is visited. In viewer mode, **Back to viewer** or browser Back returns to the mounted plots with the current observation, zoom and revision intact. A full reload recreates the page from the session's current revision.

* One selected label shows its display name or literal FITS OBJECT. A combined selection shows the transition and all selected labels. Each dataset ID retains its own membership and flags. Neither the title nor a coordinate or filename match establishes physical identity. In particular, `cepa` and `xcepa` remain independent.
* The page groups distinct recorded `SRC_RA` and `SRC_DEC` pairs with their declared frame and equinox, showing occurrence counts and warning when records differ. An observation with two different HDU declarations contributes once to each. Neither AZ nor Z supplies source coordinates. Equinox 2000.0 alone does not establish a frame.
* Where no explicit molecule field exists, the summary displays the label preceding a final numeric transition suffix. This presentation hint never determines acceptance. The page preserves the full transition and individual rest settings in Hz. Telescope and instrument come from explicit snapshot fields or recorded TELESCOP and INSTRUME cards. Missing information is marked **Unavailable**. The two local entries lack frame, telescope, instrument, approved aliases and catalogue identifiers.
* The count, inclusive UTC range and latest five observations are **manifest** or **indexed observations before flag filtering**. The page uses the validated observation order, newest first for the table, retaining equal epochs. It shows DATE-OBS or the recorded UTC MJD when the ISO card is absent. Only basenames reach the table.

Only **Open in RT4SV++ Online** opens a snapshot. The browser sends the selected dataset IDs, session CSRF token and expected revision in one form-encoded POST to `/archive/open`. The server verifies one authorized collection, sorts the union by UTC MJD and relative path and runs admission, integrity and flag checks together. Direct single-ID references still open only that entry. See [scientific compatibility and selection limits](archive-unified-source-loading-a3-1.md#scientific-consistency). Success replaces the session workspace and opens the viewer. Failure leaves the selected summary and error on screen and the previous workspace available. There is no FITS upload.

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

Use a UTF-8 JSON object with `schema` equal to `rt4-archive-approvals-v1` and a nonempty `approvals` array. Use one object per approved dataset, in the desired catalogue order. Unknown fields and duplicate JSON keys are rejected.

| Field | Requirement | Meaning |
| --- | --- | --- |
| `dataset_id` | Required, unique, nonblank string | Exact candidate ID. It must match one and only one manifest entry. |
| `entry_sha256` | Required, 64 lowercase hexadecimal digits | Expected SHA-256 of that complete candidate entry, including ordered membership, metadata, file sizes, file hashes and any declared flag file. |
| `display_label` | Optional, nonblank string | Catalogue title only. The literal source label, transition and observation count remain visible. It does not alter FITS metadata, source identity or the digest. |
| `aliases`, `catalogue_ids` | Optional arrays of nonblank strings | Operator-approved, searchable display metadata for this entry only. They do not change the pin, membership or original OBJECT. |

The ID persists across membership changes. The digest selects one snapshot of that ID. The [server and inspection command](../src/rt4_online/archive.py) both hash the UTF-8 bytes of `json.dumps(entry, sort_keys=True, separators=(",", ":"), allow_nan=False)` with Python's default ASCII escaping. This preserves the original pilot serialization for valid JSON. Array order matters, including the order of equal-MJD observations. Object key order and JSON file formatting do not affect the result. The SHA-256 of the entire manifest recorded below identifies the inventory run and cannot be used as an entry pin.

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

On open, the [workspace route](../src/rt4_online/main/routes.py) checks the selected ID against the same approved collection used by the catalogue. The [admission path](../src/rt4_online/datasets.py) enforces load concurrency, memory, temporary space, file, byte and sample limits. This Linux pilot opens relative paths beneath the configured root without following links. It checks regular-file type, byte count and SHA-256, then stages those same bytes one file at a time for SALSA and verifies the decoded UTC MJD. Only after every member passes and the expected revision still matches does the server replace the workspace. Archive paths stay server-side. The viewer reads only the approved FITS and any explicitly pinned flag file. It never follows paths in flag records or consults nearby lists, aliases or review files.

### Archive screen verification

On 19 December 2026 the existing operator file approved both M-band entries in the flagged manifest. The following [Firefox test](../tests/browser_archive.py) used that pair unchanged. The optional screenshots directory receives the wide and narrow views.

```sh
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
uv run --locked python tests/browser_archive.py \
  --root /home/michu/Data/metvar_archive/fits_sources \
  --manifest build/rt4-archive-flags/manifest.json \
  --approvals build/operator-approvals.json \
  --screenshots /tmp/rt4-archive-screen
```

A test-only Python audit hook in the launcher recorded FITS and sidecar opens. The harness also recorded successful workspace replacements. In Firefox 162.0 the event log stayed unchanged during browsing from welcome and again from an active G107 revision. Both runs switched between summaries by mouse and keyboard, checked the five most recent timestamps and basenames, and exercised narrow-screen search and an empty result. **Zero FITS opens, zero sidecar opens and zero revision changes** occurred in either interval. The unapproved `xcepa` entry was absent and a direct POST with its candidate ID returned 404 without a file open or replacement.

| Approved entry | Distinct source positions | Manifest observations | Pinned exclusions | Viewer observations |
| --- | ---: | ---: | ---: | ---: |
| G107 / 6.7 GHz (`g107p29`) | 3 | 3,339 | 1 | 3,338 |
| Cep A / 6.7 GHz (`cepa`) | 2 | 1,555 | 7 | 1,548 |

Each action sent one form-encoded POST with the selected ID and no upload. The audit recorded the pinned sidecar once, all manifest FITS in order and one new revision for each open. Firefox checked the archived exclusions and active counts. The G107 RT4B comparisons and temporary flag changes described below also passed. A missing member under a disposable empty root left the error on the summary and preserved the seeded viewer's revision, selection and zoom. Separate standalone launches opened all five sample files via upload and CLI glob with no Archive navigation.

All **162 application tests** and three Node suites passed. The [Flask regressions](../tests/test_archive.py) also cover disabled routes, escaping, incomplete and conflicting metadata, direct navigation, stale revisions and unapproved IDs. Pip with locked dependencies and an offline uv wheel installation passed dependency checks and served the approved catalogue with the packaged assets. The Firefox archive run also passed against the pip-installed launcher. The full standalone Firefox smoke suite passed, including replacement failures, shortcuts and downloads.

### Verification of the original unflagged pilot

```sh
original=$(mktemp)
git show c2686e1:docs/rt4-archive-approvals.example.json > "$original"
uv run --locked python -m pytest -q
uv run --locked python tests/browser_archive.py \
  --root /home/michu/Data/metvar_archive/fits_sources \
  --manifest build/rt4-archive-pilot/manifest.json \
  --approvals "$original"
uv run --locked python tests/browser_smoke.py
```

All **140 application tests passed**, including [39 archive access checks](../tests/test_archive.py). The chooser listed two disposable datasets in approval order. Both opened, a third candidate remained hidden and unavailable, and the optional display title left the original FITS label intact. Changes to membership, metadata, ordering or a per-file hash failed with the old pin. Explicitly updating that pin allowed startup. A mismatched file hash still stopped the open. Changes to an unapproved entry left the approved selection available. A separate mixed check opened a temporary copy of G107 and a synthetic dataset in one session, then rejected a second synthetic candidate without changing the workspace. G107 was the only real entry in the historical example.

[Firefox 162.0 verification](../tests/browser_archive.py) used a disposable profile and the ordinary local launcher. The archive action issued one form-encoded POST with no FITS upload. G107 opened with 3,339 distinct observation IDs and 3,338 distinct UTC MJDs. The browser session's revision-scoped manifest and native RT4B responses matched a direct load of the same ordered paths. Filenames, ISO timestamps, MJDs, native velocity grids and **6,838,272 amplitude samples per polarization** agreed exactly for I, V, LHC and RHC.

Zoom and reset worked. The chooser independently selected `g107p29_59813202.fits` and `g107p29_59813noedt.fits` at UTC MJD 59813.19805555556, then the final observation. A missing member under a disposable empty root preserved a seeded workspace's revision, selection and zoom. Separate launches without archive options opened all five sample files via browser upload and CLI glob. The pip and uv wheel installations passed dependency checks. The pip-installed launcher also passed the real G107 check and the full standalone Firefox smoke suite, including replacement failures, plotting, downloads and resource limits.

## Archived observation flags

### Desktop 2.20 and Online matching

The reference was the local Desktop tag `2.20` at `5c4a3b8f91e8a17c22dbd86469270536a6723077`. See [observation_flags.cpp](../../rt4svpp/data/observation_flags.cpp) for resolution and parsing, [spectral_container.cpp](../../rt4svpp/data/spectral_container.cpp) for load and append, and [observation_io.cpp](../../rt4svpp/data/observation_io.cpp) for input order.

* Desktop looks beside the first resolved input for the default `flagged_obs.dat`. An absent default means no exclusions. Desktop can also accept a manually chosen list. Its flag action appends a basename for subsequent loads.
* On Linux, split on LF, remove one trailing CR per line, skip empty lines and take the final component after `/`. Compare **exact, case-sensitive basenames**. Spaces and tabs matter. There is no comment syntax, suffix substitution, alias resolution, MJD comparison, time unit or tolerance. A final newline is optional.
* Duplicate keys are redundant. One key excludes every occurrence with that name. Equal MJDs with different filenames remain independent. Unmatched names, even numeric strings, exclude nothing. A list excluding the entire selection fails. An embedded byte below 32 other than TAB after line splitting and CR removal invalidates the list.
* Online uses the [existing upload parser](../src/rt4_online/flags.py) with its 1 MiB maximum and strict UTF-8. Linux Desktop accepted an invalid UTF-8 byte in a test record as an unmatched byte string. Online rejects it to avoid interpreting a damaged name. Empty files are valid. Standalone uploads retain their optional flag chooser and pre-decode exclusions. CLI globs do not search for flags.

### Manifest and operator migration

The `rt4-archive-pilot-v1` dataset entry may now contain this additional field. The G107 example uses the full root-relative path and the digest of the original 22 bytes.

```json
{
  "flag_file": {
    "path": "107.29+5.64/m_band/flagged_obs.dat",
    "size_bytes": 22,
    "sha256": "ff76feb70015b1826c7b3cc4e6faa22b698345842fb7435b376df2521b2c35fd"
  }
}
```

The [initializer](../src/rt4_online/archive_pilot.py) keeps every FITS occurrence in the manifest. For automatic association all members must share a directory with the exact sidecar. In a directory with several candidate groups or literal OBJECT labels, each candidate needs an exact basename match to receive that file. A single unambiguous directory can have a list with no matches. The record pins the whole file, including unmatched lines. Parent directories, neighboring bands and possible aliases supply no defaults. Multiple directories, shared folders with no matching name, orphan lists, malformed lists, unmatched keys and fully excluded candidates need review. Check both `review.json` fields `flag_files` and `skipped` before approval.

**Omission means unflagged**, even if a file appears later on disk. A declared record must name `flagged_obs.dat` beside the first manifest member. The original entry serialization includes that entire record. A change to the path, size or digest changes the entry pin while preserving the dataset ID. Old manifests continue to work with their original approvals.

1. [Run the initializer](#run-the-initializer) into a fresh output directory. Review the sidecar bytes, matches and leftovers alongside the full membership diff using [the inspection procedure](#review-a-candidate-and-update-a-pin). Use `manifest=build/rt4-archive-flags/manifest.json` for the flagged run on this machine.
2. If accepted, put the new entry digest in the operator-owned approvals file manually. For this G107 run the inspected entry digest was `25caddc8e5ed9e409c1c30af26039d1d0cc7332bbe0e6093c0465d1a1f800079`. The shipped example still pins the original unflagged entry. Neither the viewer nor the inspector edits approvals.
3. Restart with the reviewed pair. For example, with operator approvals at `build/operator-approvals.json`, run the following command.

```sh
uv run --locked rt4fv \
  --archive-root /home/michu/Data/metvar_archive/fits_sources \
  --archive-manifest build/rt4-archive-flags/manifest.json \
  --archive-approvals build/operator-approvals.json
```

### Workspace behavior

Opening verifies the declared sidecar through the same no-follow file access as FITS. The parser receives exactly the bytes checked against its size and SHA-256. A missing, changed, unreadable or malformed declared file fails the open. Startup reads only configuration and manifest data. Every FITS, including an excluded occurrence, still passes integrity checks, resource limits and admission so that it can be restored. Desktop skips decoding excluded observations. Online retains them in memory and publishes only the active ordered selection to the existing science services.

### Session and permanent flags

**Flag selected observation** in the Dynamic Spectrum context menu excludes the current selection even if the pointer is over a different epoch. The next surviving observation in dataset order becomes active, falling back to the preceding one at the end. Duplicate MJDs retain separate IDs. The last active observation cannot be excluded.

**Flags (N)…** lists original observations, marks the archived exclusions and lets you search and edit the current checkboxes. **Use in session** applies a local selection. **Restore archived flags** discards pending changes and restores the baseline from the last open or successful publication. **Unsaved changes** means the active exclusions differ from that baseline. Reopening the dataset starts from the archive again. Pinned snapshots, CLI inputs, uploads and SSDDR products support session changes only. The latter three can restore all admitted observations. Files filtered before upload admission remain outside the workspace.

A session change issues a new revision on the existing decoded collection. Only the active IDs feed the science services. The viewer reloads the manifest and linked plots in place, retains the requested radio velocity even when the new epoch lacks coverage, and keeps polarization, palette, log scale, gap mask and the physical camera within the new grid limits. Collected curves, analysis bounds, diagnostics, integrations and periodicity snapshots belong to the previous revision. The viewer clears them and computes fresh diagnostics when needed. A rejected selection leaves the old revision intact.

**Permanent writes are off by default.** With `RT4_ARCHIVE_ALLOW_FLAG_WRITES=1`, every client admitted to the pilot can publish unless an [optional operator network restriction](dachstud-pilot.md#optional-operator-flag-writes) narrows access. On a writable live archive, **Apply flags…** first makes any checklist edits effective locally. Review the source, band, added, restored and total counts. Cancel preserves the local selection. Only the final **Apply flags** confirmation sends a persistent request. Success updates the current baseline without changing its active science revision. Future opens see the new list. Other open sessions keep their own decoded selection and baseline. Keep immutable publication data on an independent tree if it must remain reproducible across live edits.

The signed workspace, CSRF token and expected revision govern the revision-scoped `archive-flags` selection endpoint and `archive-flags/apply`. The latter also checks the integrated listener's origin boundary and any configured operator networks. It takes the pending selection from the server. The browser never supplies a path. The equivalent local selection endpoint for non-archive data is `session-flags`.

### Publication and recovery

The [publisher](../src/rt4_online/archive_write.py) checks every selected dataset ID, ordered indexed membership and original sidecar digest, including absence. The live index records a per-band digest of relative FITS paths and stat fingerprints. Apply checks this band before and after staging, including review files, without reading FITS contents. Refresh older indexes before the first write. A stale digest or membership requires a new open, with an operator refresh first if the files changed externally. Reconcile pending edits before reopening. A busy publisher returns a retryable conflict.

A band list covers its nested observations. In the absence of a list, a single-folder dataset uses its own folder and a multi-folder dataset uses the band. Competing or partially applicable lists are refused. Changes remove every matching record for a restored basename and append new basenames, preserving other lines, whitespace, path prefixes, blank lines and CRLF bytes. Desktop treats comment-looking text as ordinary records. If a changed basename would affect another occurrence, all matches in its flag scope must be in the selection and undergo the same change. Otherwise keep the edit local. A cleared list may remain as a zero-byte file.

When a selection spans independent local lists, the dialog reports the number of scopes. Each list applies only to its own members. Apply journals all affected lists in one transaction. Restoration preserves other aliases, transitions, comments and unmatched entries. If creating a band-wide list would conflict with existing local lists, the publisher rejects the change.

Refresh and Apply share the exclusive index directory lock at publication. Apply may proceed while refresh is scanning. Apply rewrites the ZIP through a temporary file, updating affected dataset records, review metadata and generation identity. Unrelated records and the validation cache stream through without FITS revalidation. Both the ZIP and sidecar use synced temporary files followed by atomic replacement. A private `index.zip.flags-pending` journal stores the previous bytes, mode, target directory and transaction identity for each affected sidecar before any write. **Index replacement is the commit point.** If publication fails before that point each old sidecar is restored and any newly created ones are removed. The next catalogue snapshot, startup or refresh takes the lock and resolves any interrupted transaction using the published transaction ID. A committed update stays in place. If the response was lost, reopen to check the published state.

Use one private, operator-owned state directory and index per writable tree on a filesystem with reliable advisory locks, rename and directory sync. External Desktop writers and separate index directories do not participate in this lock. Coordinate them manually. Readers outside the app can observe the brief interval between renames. If recovery detects an unexpected index or conflicting external edit, stop writers, retain the journal, reconcile the files against backups and the indexed digest, and retry recovery. Never discard a pending journal blindly. New lists use mode 0600. Replacement preserves existing permission bits, with the service account as owner. Check site-specific group and ACL requirements.

### Interactive flag verification

On 20 December 2026 the full Python suite passed **323 tests** and Node passed **17 tests** in four files. The [persistence tests](../tests/test_archive_write.py) use disposable trees and cover shared files, unmatched records, nested names, stale operators, read-only files, authorization, membership changes, overlapping refresh, failed replacements and simulated interruption on both sides of the commit point. Offline pip and uv wheel checks covered startup, dependency consistency and packaged assets.

Headless Firefox 162.0 exercised the integrated launcher on loopback. The [browser test](../tests/browser_flags.py) checks selected versus pointed observations, consecutive edits, equal times, the final-observation guard, restoration, plot state, invalidation, cancellation and a fresh cookie session. The genuine G107 M-band input was copied into a temporary archive. Its index contained 3,339 eligible observations, initially 3,338 active. FITS checksums were unchanged and the test observed no new dataset decode during session edits or Apply.

| G107 operation | Browser elapsed time |
| --- | --- |
| Context-menu click to first animation frame with the new three plots ready | 620, 597 and 610 ms, median 610 ms |
| Final confirmation to first frame with the success dialog closed | 300 ms for one publication |

These are local timings for a G107-only index, excluding initial admission, operator review time and reopening. The ZIP rewrite cost depends on total index size. No full-archive publication, production network, power-loss test or remote deployment was performed. The separate archive Firefox regression covered the read-only pinned catalogue, standalone uploads and globs, live refresh and the SSDDR handoff.

```sh
uv run --offline --locked python -m pytest -q -rs
node --test tests/*.test.cjs
uv run --offline --locked python tests/browser_flags.py
uv run --offline --locked python tests/browser_flags.py --g107 /home/michu/Data/metvar_archive/fits_sources/107.29+5.64/m_band
uv run --offline --locked python tests/browser_smoke.py
uv run --offline --locked python tests/browser_smoke.py --polish-only
uv run --offline --locked python tests/browser_native_grids.py
uv run --offline --locked python tests/browser_periodicity.py
uv run --offline --locked python tests/browser_renderer.py --ranges --duplicate-epochs
```


### Flag verification on the supplied copy

The dry run in `build/rt4-archive-flags/` produced manifest SHA-256 `0b356549fe34d16770c8fcfdee910991dd60787e5147029e1e3e041f885463ec`. Removing only `flag_file` from the 401 entries reproduced every previous entry exactly. Of 140 lists, 137 attached to 137 candidates. There were 35 review items across candidates and files, comprising 18 shared-folder cases without a match, 16 lists with unmatched keys and one folder without a candidate. The three unassigned lists were in `108.184+5.519/m_band`, `25.411+0.105/m_band` and `45.467+0.053/m_band`. Historical names cannot safely identify which aliases or reprocessed files the observer intended.

For **g107p29 / CH3OH 6668**, the one M-band record matched `g107p29_59967885.fits` (occurrence 3,111, UTC MJD 59967.880428240744). **Zero leftovers**. The X-band records `xc107p29_59597272.fits` and `xc107p29_59682896.fits` belong to a separate file and were outside this selection. Only G107 M-band received a disposable test approval.

A local C++ probe linked the tagged Desktop data sources, passed all 3,339 manifest paths in order to `spectral_container::load` and printed each surviving `observation(i).filename`. Online returned the identical ordered 3,338 filenames and preserved both equal-MJD observations. In the [disposable comparison](../tests/test_archive_flags.py), four identical-epoch inputs named `tie.fits`, `tie.fits`, `other.fits` and `spaced .fits` yielded only the last two in both loaders. Path-prefixed and repeated keys excluded both copies. Case differences, leading whitespace, numeric text and an unknown name stayed unmatched. Both rejected embedded NUL, a second CR and complete exclusion.

Repeat the Firefox check using the reviewed approvals file. Optionally add `--desktop-filenames FILE` with the ordered Desktop output, one surviving basename per line.

```sh
uv run --locked python tests/browser_archive.py \
  --root /home/michu/Data/metvar_archive/fits_sources \
  --manifest build/rt4-archive-flags/manifest.json \
  --approvals build/operator-approvals.json
```

Firefox opened G107 without uploading FITS, selected both tied epochs, zoomed and reset. Restoring the archived occurrence brought the total to 3,339. Excluding the first occurrence then left 3,338. Before and after this swap the ordered IDs in the scientific responses, times, native grids and 6,836,224 samples per polarization agreed with the respective selections and direct FITS loads.

All **158 application tests** passed, including 62 archive checks. Three Node test suites passed. Tests checked independent sessions, restoring individual copies, reopening the original selection, stale revisions and CSRF. They verified active IDs in the native map, light curve, diagnostics, mean and integration responses and the row count in integrated CSV. Missing, linked, resized, hash-mismatched or unusable sidecars preserved the active workspace. A change to the sidecar alone required explicit reapproval. Pairing the original example approval with the new G107 manifest also failed at startup as expected.

The pip-installed wheel with locked dependencies and the offline uv wheel installation passed dependency checks. Firefox exercised both the new flagged and original unflagged snapshots, failed replacement with an intact selection and zoom, standalone upload, CLI glob and the full standalone browser smoke suite. A repeat inventory produced all five reports byte for byte. Before and after verification, all 59,821 archive files had identical paths, sizes, modification times, inodes and SHA-256 values. Checksums also agreed for the original manifest, example approvals and five bundled FITS.

## Run the initializer

From the viewer repository on Linux, choose a **new output directory** with an existing parent outside the input tree.

```sh
uv run --locked rt4-archive-init --dry-run \
  --root /home/michu/Data/metvar_archive/fits_sources \
  --output-dir build/rt4-archive-flags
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

Each FITS was 25,920 bytes, totaling 1,537,989,120 bytes. The other 485 files included 320 `lista`, 140 `flagged_obs.dat`, other lists, ASCII exports and Python scripts. Four files were at the root and one `lista` directly under `109.871+2.114`. The scan uses the [viewer suffix rule](../src/rt4_online/flags.py) for FITS candidates, including compressed inputs. Only the exact auxiliary name `flagged_obs.dat` is parsed. The initializer never executes scripts.

## Evidence and grouping policy

The historical inventory used the [initializer](../src/rt4_online/archive_pilot.py), the [viewer’s HDU conventions](../src/rt4_online/datasets.py) and the SALSA reader at `f4bac30279d120b29acb9d840cd32f215eccd5a5`. It validates each complete spectrum independently. The [archive model](architecture_audit.md#7-archive-and-catalog-model) separates file sightings, labels and reviewed sources.

- **Source.** Use the exact HDU 1 `OBJECT` returned by the reader. Preserve spelling and case. Retain `SRC_RA`, `SRC_DEC`, `EQUINOX` separately from `AZ` and `Z`. No coordinate conversion, alias lookup or pointing match establishes identity. An unresolved label or one label spanning several source directories triggers review. The dry-run snapshot initializer also sends conflicting filename prefixes to review. [Live discovery](#discovery-grouping-and-flags) records that discrepancy as a warning. Different labels in one band directory keep separate dataset IDs.
- **Time.** Keep HDU 1 `DATE-OBS` and SALSA’s UTC MJD in days. SALSA parses ISO time in UTC. All supplied `TIME` cards matched `DATE-OBS`. A conflicting `TIME`, non-UTC `TIMESYS`, or `MJD-OBS` differing by more than 10⁻⁹ day triggers review. No filename or filesystem time fallback is used.
- **Transition.** Require HDU 1 `MOLECULE` and `FREQ`. The [SALSA reader](https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/fits_spectrum.py) uses RT4 `FREQ` as rest Hz in the Doppler calculation. The [writer](https://github.com/dachshund-ncu/ncu-salsa-rt4/blob/f4bac30279d120b29acb9d840cd32f215eccd5a5/ncu_salsa_rt4/reduced_fits.py) distinguishes that setting from `FRQ_BEG`, `FRQ_MID`, `FRQ_END` and bandwidth `FRQ_RANG` in MHz. In this copy every `FREQ` equaled `RESTFRQ` exactly. For example, 347 different `FRQ_MID` values accompanied the single 6,668,518,000 Hz setting. Center frequency cannot identify the line.
- **Consistency.** Compare all supplied `RESTFRQ`, `RESTFREQ`, `FREQ1` and `FREQ2` values with `FREQ` at SALSA’s 10⁻⁵ Hz tolerance. Check primary declarations against the extension, repeated selected cards, incomplete polarization rest pairs, SALSA polarization grid conflicts and known band hints. Missing required cards, unsupported products, unknown lines and decoding failures go to review. Path hints can raise questions but never fill in a missing card.

The [archive registry](../configs/transitions.yaml) uses [16 setting-specific inclusive FREQ ranges](archive-transitions-rt4-009.md#approved-settings) after independent scientific validation. A valid MOLECULE is required as provenance. Only a unique numerical match establishes the canonical line. Both discrete and legacy restrictions are optional and absent from the shipped rules. See the [current settings](archive-configuration.md) and [SALSA integration](salsa-0-3-0-integration.md).

The table below records the earlier pilot policy and inventory. Under A.3.4 the last pairing identifies CH3OH 12178 with a label diagnostic. Its 270 Hz offset still prevents joint analysis with 12,178,595,000 Hz.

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
| `manifest.json` | `rt4-archive-pilot-v1`, shared evidence rules and accepted datasets sorted by exact `object`, then `transition`. Each has `dataset_id`, null `physical_source_id`, `rest_frequencies_hz`, `observation_count`, inclusive `first_mjd_utc` and `last_mjd_utc`, `observations` and an optional `flag_file`. |
| `datasets.csv` | Complete one-row-per-label-and-transition summary with counts, MJD limits and dataset IDs. |
| `review.json` | Excluded `files` with relative paths, available evidence and `reasons`. `flag_files` records sidecar issues separately. `skipped` covers traversal exceptions. `multiple_locations` and `multiple_labels` expose source conflicts and possible aliases. The latter is advisory. |
| `copies.json` | Every repeated FITS SHA-256 and its sorted paths across candidates and review. No preferred copy is chosen. |
| `inventory.json` | Counts, direct FITS counts per directory including zeros, exact object histograms and auxiliary paths. |

An observation contains a root-relative POSIX `path`, original `size_bytes` and `sha256`, selected HDU 1 cards under `header`, any selected HDU 0 cards under `primary`, `mjd_utc` and an optional `filename_label` hint. New entries also record `identified_transition`, `rest_frequency_hz`, `identification_method`, `identification_policy`, `transition_digest` and any warnings separately from the original header. Members sort by numeric MJD, then path. Each path counts once, including copies. Equal MJD never combines members. The dataset ID is `rt4-v1-` followed by the lowercase SHA-256 of compact ASCII JSON `[object,transition]` with escaped non-ASCII characters. It identifies the proposal across membership changes. Use the manifest digest to distinguish snapshots.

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

All **31 equal-MJD pairs** within candidates remained in the manifest. Twenty-seven pairs differed in bytes, four matched exactly. The four matching pairs span `g11p034`, `g11p904`, `g174p201` and `g183p34`. There were 59,332 distinct FITS digests overall. All 59,336 paths were accounted for exactly once between manifest and review. Independent checks of byte counts and hashes agreed with the input copy. The original unflagged manifest SHA-256 was `1899a8dfee6fb72d94286b07413b37f6c65ea95e83732a5dad920c4aff8d6eab`.

For the original inventory, the locked CLI and a pip-installed wheel using the same pinned dependencies produced byte-identical copies of all five reports. All 101 application tests passed. Run `uv run --locked python -m pytest -q tests/test_archive_pilot.py` for the focused regressions. Use `diff -r` on two fresh output directories to compare complete runs.
