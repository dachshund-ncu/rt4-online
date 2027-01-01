# Archive A.3 — Controlled observation replacement

[RT4-056 operator procedure](molecule.md#recovery) covers restoration of MOLECULE corrections through a separate versioned transaction.

RT4 Online 0.5.0 can retain previous reduced FITS and publish a reviewed batch in one live catalogue generation. This opt-in operation shares the [ingestion workspace](archive-ingestion.md), private staging and SSDDR handoff. It leaves the transition registry, SALSA science, exports and immutable publication datasets unchanged.

## Operator procedure

1. Use the existing pilot account, live root and index. Check the [active configuration](archive-configuration.md), network access, backup policy and available space on both state and FITS volumes. Every admitted uploader gains replacement access. This switch adds no authentication or network restriction.
2. With the updated software installed, save open work and finish active imports. Set both values in the active file (normally `configs/archive.conf`). Check for environment overrides.

   ```ini
   RT4_ARCHIVE_ALLOW_UPLOADS=1
   RT4_ARCHIVE_ALLOW_REPLACEMENTS=1
   ```

3. Run `./start_archive.sh restart` and `./start_archive.sh status`. Check the reported configuration, archive, state and registry. Restart clears sessions. No index initialization or archive migration is needed. A direct integrated live launch takes both `--allow-uploads` and `--allow-replacements`.
4. To suspend replacement, set the second value to `0` and restart. This is the default. Enabling replacement alone fails validation. Permanent flag publication remains independently configured.

Use one serving installation and one shared index for a root. Keep operator state private and outside the live tree. As for ingestion, use Linux with /proc, O_TMPFILE, working advisory locks, durable file and directory sync and atomic local renames. The two volumes can be separate. Exclude unmanaged writers during publication.

## Review and eligibility

Open **Archive → Add observations** or send a reduced result from SSDDR. Wait for validation and check the counts. **Inspect** compares the verified pair on demand. Check both names, UTC and MJD, source and transition, BBC, effective REST and declarations, calibration, units, channels, producer, hashes and current exclusion. Missing cards remain unavailable. A file digest covers the supplied bytes. The cached spectral digest includes the grid, units and polarization data. A separate comparison hashes both native polarization columns including edge channels and their data types. Matching samples alone cannot establish identity or equivalent calibration.

| Review result | Decision |
| --- | --- |
| Ready | Add to the established destination. New sources and bands retain their own review. |
| Duplicate | Identical file SHA-256 in the index or batch. Skip without saving history. A duplicate of a superseded original stays skipped for that batch. |
| Replacement available | Different bytes, one eligible indexed member, one incoming candidate and exact evidence below. |
| Possible re-reduction | Shared time evidence with insufficient proof. Review outside the replacement action. |
| Filename conflict | Incompatible or competing destination. The basename confers no authority. |
| Ambiguous | Multiple possible observations, competing candidates or uncertain mapping. Resolve and review again. |
| Invalid or Requires review | Admission, registry, permission, flag or destination checks prevent publication. |

The archive must establish a unique enabled source location, exact FITS OBJECT, the same [frequency-identified transition](archive-frequency-identification-a3-4.md), registered band, identical validated UTC MJD and matching DATE-OBS. There is no time tolerance. Review both original MOLECULE values, Hz settings and the discrepancy warning. A shared archive transition does not establish a shared numerical grid. The version manifest records the canonical identity, policy, registry digest and both header snapshots. Counts include cache entries with usable identity even when withheld. Equal-time observations of the same identity stay blocked even with a matching basename. A renamed candidate can qualify only with an unambiguous original and no incompatible collision. Its destination is always the original path. Cached lookup tables avoid scanning the whole index per file. Review does not decode every existing spectrum.

Choose **Replace (1)** for one row, **Select all replacements** and adjust the selection before **Replace selected**, or use **Replace all**. Verify the affected paths and retained flags before **Confirm replacement**. Watch saving, replacement and indexing progress. **Add all new** only adds. For mixed batches, confirm the two operations separately in either order and check the remaining rows against the new generation. This keeps the existing additive recovery policy separate from replacement rollback. A stale review requires a fresh review and confirmation. The server checks session, CSRF, both permissions, revision, selected IDs and operation.

Flagged and unflagged observations retain their basenames and flag associations. Replacement never writes a flag list and accepts no sidecar assignment. Comments, order and unmatched names survive byte for byte. Uploaded lists remain subject to the existing new-band rules. Temporary workspace flags stay local. Already opened scientific revisions keep their original data. Reopen after publication to load the new reductions. An open racing publication can fail verification and require a retry.

## Private history

For the pilot index the layout is

```text
$RT4_ARCHIVE_STATE/
  index.zip
  index.zip.import-pending                 # during publication or recovery
  index.zip.versions/
    <transaction>/
      <staged-id>.fits
      manifest.json
      outcome.json
```

A custom index uses its own filename plus `.versions`. This is separate from optional historical index evidence. Transaction directories are private (0700), with one exact previous payload (0600) per selected observation. The backup suffix is internal. Use the recorded destination for the original name and encoding. The manifest records transaction, UTC, root, application version and registry digest. Each observation records dataset ID and relative destination as the stable reference, incoming name, flag state, directory and file evidence, mode, backup name and previous/new sizes, file and spectral SHA-256 where available, UTC MJD and selected FITS cards from both HDUs. Each revision has a new directory. No web history endpoint or automatic purge exists.

Budget for every superseded file, allocation rounding, manifests, staging, scratch files and index publication. Also allow for retained aborted attempts. Preflight estimates free space by device. Quotas, inode exhaustion and concurrent allocations can still cause failure. Back up the entire state and live tree together while quiescent. History on the same host alone cannot protect against device loss.

## Publication and recovery

1. Hold the refresh and exclusive publication locks shared with scheduled and manual refresh, ingestion and flag publication. Recheck the reviewed generation, registry, membership, mapping, permissions, flags, staging hashes and original targets. An incremental preflight that publishes unrelated changes invalidates the plan. Check storage before backup.
2. Copy, sync and verify **all** originals. Sync the manifest, then persist the pending import journal binding the transaction to the root, old index fingerprint and manifest digest. No live swaps precede this step.
3. For each file verify and stream incoming bytes into an unnamed temporary file in the destination directory. Sync, recheck the original hash and file identity, link the temporary file and atomically rename over the original. Sync the directory. Directory descriptors and no-follow checks protect the path. Unsafe, multiply linked and non-regular targets are rejected. The ordinary permission bits are preserved. Ownership, ACLs and extended attributes are not copied.
4. Incrementally index the changed files once. Verify the expected destinations, datasets, new digests, change counts, auxiliary state and registry. **Atomic publication of the ZIP with the transaction ID commits the batch.** Record the outcome and sync removal of the journal.

This provides a coordinated catalogue boundary. External filesystem readers may see intermediate files between renames. Uncoordinated writers can race final filesystem operations. Application readers use the published generation and verify opened content. A competing writer can be busy or have a stale plan after waiting.

## Recovery and restoration

Use `./start_archive.sh history --product a.fits` or `./start_archive.sh history --show "$TX"` to [inspect retained versions](molecule.md#find-a-transaction-after-closing-the-terminal). The **Previous** digest belongs to the retained backup, **Recorded** to the incoming version and **Live** to the current file. Check the transaction ID, relative destination, backup name and outcome together. Full replacements always require separate review. History never runs journal recovery.

- Before the journal, failure may leave partial private backups with no outcome. Live originals remain intact. Preserve these directories for reconciliation. Never infer a commit from a backup alone.
- With a journal, normal error handling or subsequent archive access, startup or refresh checks the manifest and ZIP. Before commit it skips originals already in place and atomically restores only recognized new content from verified backups. After commit it keeps the new generation. Recovery records `rolled_back` or `committed` in `outcome.json` with UTC. It can resume without the upload session. A later refresh can update file fingerprints after rollback.
- On a persistent error stop writers, preserve the current files, logs, ZIP, journal and history together and check mounts, account, permissions, space and inodes. **Do not remove the journal, reinitialize the index or force a retry of the upload.** Restore access to the same paths and run `./start_archive.sh refresh` under the same configuration. Check the outcome, catalogue, flag lists and live hashes before resuming. Unexpected index, manifest, directory or content changes can block recovery. Keep service stopped for operator reconciliation against a consistent backup if they persist.
- For an intentional restoration, locate a committed transaction by dataset ID and relative path. Compare `sha256sum` of its backup with `previous.sha256`. Check the live file against `new.sha256` and trace any later transactions before proceeding. Copy the verified backup to private scratch under its original basename. Submit through **Add observations**, inspect and confirm the eligible replacement. Check the new outcome, hash and flag state. This preserves the intervening reduction as another version. Stop for manual review on identity, digest or eligibility disagreement. There is no graphical rollback.

## Verification

All writes used disposable roots and state. No deployed service was contacted. On Python 3.13 with the locked dependencies, local astronomy resources and loopback networking, 495 Python tests and 17 Node tests passed. The Python suite ran in a separate network namespace with loopback enabled to isolate listener tests. The A.3 cases cover both mixed orders, unchanged duplicates, repeated and renamed replacements, modified samples and metadata, flag bytes, competing matches, stale files, registry, permissions, staging, symlinks, storage and backup failures, index failure, concurrent publication and refresh, open sessions and historical isolation. Interruption tests inject an exception outside normal error handling after one swap and after ZIP publication, then exercise recovery. These simulate process interruption, not hardware power loss. A separate disposable check used tmpfs state and Btrfs FITS storage.

```sh
uv lock --check
uv sync --locked --python 3.13
uv pip check
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
archive="$HOME/Data/metvar_archive/fits_sources"
for suite in rest ssddr_automation ssddr_controls ssddr_baseline ssddr_bulk native_grids smoke transitions flags replacement
do
    uv run --locked python "tests/browser_$suite.py"
done
for suite in refresh import archive_handoff
do
    uv run --locked python "tests/browser_$suite.py" --archive "$archive"
done
uv run --locked python tests/browser_archive_handoff.py --archive "$archive" --replacements
# Use the private compatibility fixture described in the S.T3 report.
uv run --locked python tests/browser_archive.py --root "$private_copy" \
    --manifest "$test_manifest" --approvals "$test_approvals" \
    --raw "$PWD/../ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2"
```

All 14 offline Firefox suites passed, including the [historical archive compatibility run](salsa-0-3-0-integration.md) using its disposable manifest and approvals in place of the unavailable original snapshot. The additional handoff run reduced genuine G30 RAW, added the FITS, detected a duplicate, published a metadata variant and restored the SSDDR result through direct replacement. It verified both historical versions and the final bytes.

The mixed-batch test also read the full Stokes I array through the revision-scoped API before and after the swaps. The original viewer kept identical samples. A fresh viewer returned the changed spectrum matching SALSA on the supplied file.

### Packaging

The source distribution and its wheel matched all 127 package files byte for byte, including the rebuilt Tailwind stylesheet. The packaged registry matched the checkout. Both distributions excluded private archive configuration. Two independent Python 3.13 environments used locked production dependencies, then pip and uv respectively installed the wheel offline. Both passed dependency checks, the six console commands, module startup, registry and model loading, standalone and integrated loopback launches, asset retrieval and the Firefox replacement test. External calibration downloads were blocked for these local runs.

```sh
# Use fresh scratch paths and a populated offline package cache.
work=$(mktemp -d)
uv build --offline --python 3.13 --out-dir "$work/dist"
for kind in pip uv
do
    UV_PROJECT_ENVIRONMENT="$work/$kind" uv sync --offline --locked --no-install-project --no-dev --python 3.13
done
pip --python "$work/pip/bin/python" install --no-index --no-deps "$work"/dist/*.whl
pip --python "$work/pip/bin/python" check
uv pip install --offline --python "$work/uv/bin/python" --no-deps "$work"/dist/*.whl
uv pip check --python "$work/uv/bin/python"
repo=$PWD
for kind in pip uv
do
    (cd "$work" && PATH="$work/$kind/bin:/usr/bin" "$work/$kind/bin/python" "$repo/tests/browser_replacement.py")
done
```

## Large-batch measurement

```sh
mkdir -p build/a3-scratch
TMPDIR="$PWD/build/a3-scratch" uv run --locked python -u tests/benchmark_replacement.py --archive "$archive"
```

One local Btrfs run used a disposable G107 monitoring band, a separate Waitress process, two concurrent loopback uploads and 3,000 genuine observations with a changed primary VERSION card. Setup, initial indexing and generating the inputs were outside the timed interval. This measures metadata-only publication on local storage. It excludes RAW reduction and remote transfer.

| Measure | Result |
| --- | ---: |
| Upload and validation | 11.292 s |
| Review request | 0.479 s |
| Total to ready | 11.771 s |
| Publication including incremental update | 21.612 s |
| Incremental update and completion within publication | 5.982 s |
| Peak server RSS | 193.45 MiB |
| History files including manifest and outcome | 82,941,258 bytes |
| Allocated blocks excluding directories | 91,201,536 bytes |
| Successful / skipped / rejected | 3,000 / 0 / 0 |

The benchmark checked one index publication, 3,000 incremental reads, every backup against the original bytes and SHA-256, every live file against its input and a subsequent no-change refresh. Timings depend on the filesystem, sync latency, archive size and load.
