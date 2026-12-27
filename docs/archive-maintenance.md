# RT4 Observatory maintenance

Local implementation for [RT4-053](https://github.com/dachshund-ncu/rt4-docs/issues/41) and [RT4-028](https://github.com/dachshund-ncu/rt4-docs/issues/28). Deployment requires the PI and the administrator. The following installation commands are for a future approved change window. No existing pilot needs these timers to run.

## Before installation

1. Confirm the [pilot account, checkout, listener, environment and state](dachstud-pilot.md) against [RT4-001](https://github.com/dachshund-ncu/rt4-docs/issues/1). Use a clean pinned checkout, Python 3.13, `uv sync --locked --python 3.13`, Linux with /proc, GNU cp, flock and systemd. Supply Restic on the service PATH. Local testing used 0.18.1. Test the distribution's supported version before deployment. Keep a recoverable copy of the exact source revision and dependencies outside the server.
2. Require one serving installation per root, a populated private state (0700), a current index and a regular [archive.conf](archive-configuration.md). Check the active transitions file and the pilot account's Astropy paths. Use the same literal RT4 settings and overrides in manual and scheduled jobs. Review and finish [pending imports](archive-ingestion.md#publication-and-recovery), flag writes and [replacements](archive-replacement-a3-report.md#publication-and-recovery) with the original installation first.
3. Provision a separate mounted POSIX filesystem and dedicated repository. Require a real mount point with a device distinct from FITS, state and scratch. A same-device bind mount is unsuitable. Use protected storage, restricted directory access and an independent offline or immutable replica. A compromised writer can damage its repository. Check quotas, inodes, filesystem and mount identity independently. Never leave a fallback repository under the mount. Avoid nested mounts, symlinks, special files and overlapping directories. Use a private local work directory (0700) outside both trees, ideally on the same CoW filesystem as the archive. Keep the pilot UID/GID and groups able to preserve ownership and modes. Capture site ACLs, security contexts and service accounts separately.
4. Arrange an operator-owned random password file (0600, one link) outside the checkout, archive, state, work and backup mount. Escrow a recovery copy independently, test access from a recovery machine and restrict the service and journal. Losing all keys and passwords can make recovery impossible. Keep notification secrets in the adapter's own protected configuration. The plaintext scratch data requires equivalent protection to the archive.
5. Size storage using uncompressed FITS **plus** all superseded originals, other files, flags, ZIPs, configuration, file allocation overhead and space for growth. Allow one local full staging copy and space for the manifest, or twice the latest snapshot's logical size for the monthly trial, whichever is larger. Also reserve the configured free-space floor. The destination preflight conservatively allows another full logical copy plus the floor on every run. Deduplication savings depend on the input. Check I/O and memory during full verification and indexing. Inspect any abandoned private work after a crash before reclaiming it.

### One-time preparation

Use the approved pilot identity and substitute the actual paths. Initialize **only a new empty repository** after verifying the mounted volume. For an existing repository use only the identity check.

```sh
umask 077
cd /opt/rt4-online
mountpoint -q /mnt/rt4-backup || exit 1
export RESTIC_REPOSITORY=/mnt/rt4-backup/rt4
export RESTIC_PASSWORD_FILE=/var/lib/rt4-keys/restic-password
restic init
restic cat config
install -d -m 0700 /var/lib/rt4-maintenance/work
test -e configs/maintenance.toml || install -m 0600 configs/maintenance.toml.example configs/maintenance.toml
```

Set the full repository ID and paths in [maintenance.toml](../configs/maintenance.toml.example). Use the operator's real mount point. The wrapper passes the pinned directory descriptor to Restic, checks the decrypted ID before use and discards inherited Restic options. It never creates or initializes a repository. The account must have a writable state and work directory. Check `./start_archive.sh status` and initialize missing resources with `./start_archive.sh setup-astronomy` during provisioning. Approve outbound access before a setup or weekly update. Confirm the current index through the pilot's existing refresh procedure.

## Manual acceptance and operation

Run from the checkout as the pilot user. Each command runs a single job. On the first pass, expect warnings for jobs that have never run. Use a local test sink for notification acceptance.

```sh
./start_archive.sh maintenance schedule
./start_archive.sh maintenance check-astronomy
./start_archive.sh maintenance backup
./start_archive.sh maintenance verify
./start_archive.sh maintenance restore-test
./start_archive.sh maintenance update-astronomy
./start_archive.sh maintenance health
./start_archive.sh maintenance status
./start_archive.sh maintenance retention
```

`status` reports live disk space, the latest checked ID, backup age, last job results, last tested ID, resource states and reload requirement. It sends no notification. `schedule` reads checkout defaults. Run `systemctl list-timers --all 'rt4-maintenance@*'` after installation for actual next runs. To repeat an older trial use `restore-test --snapshot FULL_ID` in place of `restore-test`. A trial always uses a new private directory and removes it on normal completion. `verify` reads every repository pack. A successful integrity check alone does not establish recoverability.

The private state subdirectory `maintenance/` contains one atomically replaced JSON result per job. stdout provides structured journal history. OK and UNCHANGED mean success. WARNING is a completed job requiring review, including stale predictions even on exit 0. ERROR or failed notification exits nonzero. A previous successful backup time and last tested ID survive a failed attempt. Count errors as failed validation stages, stopping at the first failure. A killed job can leave RUNNING. Use systemd supervision and independent monitoring for a missing health heartbeat, service timeout, unreadable configuration, failed adapter or host outage.

### Storage and publication

The backup takes the existing scan lock, then the read-only publication guard. Conflicting writes or pending journals stop the run. The guard prevents recovery in the backup process. Only local staging and its preflight occur under the locks. Cooperating external writers must use the same lock order and index, or the administrator must suspend transfers and configuration changes from before the pilot refresh through capture. This includes rsync. Never transfer into an active tree during a snapshot. A reflink-capable filesystem reduces copying. Measure contention on the real device.

Inside each encrypted snapshot, `manifest.json` records the UTC capture point, paths, effective settings and overrides, versions, file hashes, numeric owners, modes and catalogue summary. `data/` holds the entire physical FITS tree, original archive.conf, active transitions.yaml, uv.lock, index.zip, optional index.zip.history and index.zip.versions with originals, manifests, MOLECULE transactions and outcomes. A successful transfer and [full repository read](https://restic.readthedocs.io/en/stable/045_working_with_repos.html) establish technical integrity. RT4 also checks the captured history on every backup and again on every trial. Unmarked partial runs are excluded. Verification reads the entire repository, so damage to an older pack also blocks acceptance. Investigate with a separate healthy replica.

The trial compares every restored path, mode, owner, size and digest. It validates configuration, history and previous FITS, then rebuilds a fresh isolated index with the restored registry, verifies membership, flags and counters and opens representative datasets through the viewer's SALSA load and exclusion paths. Observation DATE-OBS and MJD are independent of the snapshot time. Any old device, inode, index generation and absolute root in a journal or history describe the original installation. EVIDENCE_ONLY means the old bytes are available. No in-place transaction replay or automatic write authorization has been certified.

### Snapshot tags and history alarms

After both locks close, the backup checks the private capture. It validates transaction IDs, manifests and outcomes, decodes originals with SALSA, compares sizes, observation times and SHA-256, follows changes per destination and checks the active digest. Committed operations advance the expected version. A rollback must retain its pre-image. A MOLECULE restore must refer to a committed normalization for the same product. The validator never edits live files or replays a transaction.

| Result | Operator interpretation |
|---|---|
| `rt4-checked` | Transfer, full repository check, catalogue and history checks passed. History is EMPTY or VALID. Automatic trials choose the newest checked point. Explicit trial IDs must also be checked. |
| `rt4-degraded` | Technically verified rescue copy with INCOMPLETE or CORRUPT history. The job reports ERROR and HISTORY_REVIEW_REQUIRED. The rescue is excluded from automatic recovery, explicit trials and the retention plan. |
| No accepted point | FAILED covers technical or other prerequisite failures. UNSAFE / ABORTED stops a hazardous history structure or path. Do not bypass these guards. |

`maintenance status` and the alert include the last history result, transaction count, number of originals verified, elapsed history time and available IDs. `last_snapshot`, `point_utc` and `success` still refer to the last good backup after a rescue. `last_restore` identifies the last successful trial. `last_degraded_snapshot` remains available for investigation even after a later good backup. `technical_status` describes the backup job independently of `history_status`. If a technical failure prevents validation, the previous validation fields can remain visible. Review the error and latest job status together.

1. For HISTORY_REVIEW_REQUIRED record both IDs. Protect the last checked point and the last tested point. If neither exists, escalate immediately and locate an independent trusted replica. A pre-upgrade checked tag only documents the checks available at creation. Repeat the trial before relying on such a point.
2. Pause external writers and preserve the original tree, ZIP, history, logs and any pending journals. Inspect the private transaction directories on an isolated copy. Check missing manifest.json, outcome.json and original files, mismatched hashes, rollback outcomes and the final active version. A staging interruption can leave an incomplete folder even without a pending journal. Never invent outcomes, remove partial history automatically or promote a rescue by hand.
3. For forensic extraction use Restic with the exact rescue ID and a new private destination. Reconcile against independently verified evidence with the archive owner. Follow the [replacement recovery procedure](archive-replacement-a3-report.md#publication-and-recovery) for actual pending writes. After approved remediation, run `backup`, `restore-test`, then `health`. Confirm a fresh checked ID, matching successful trial and no history alarm.

A completed rescue exits 65. The updated service excludes this code from immediate restarts. Deploy the changed unit with the code. Later runs with the same captured content fingerprint recheck and reuse the rescue, including after a notification failure. Technical failures and failed alert delivery still exit 1 for the bounded retry policy. The next calendar run remains scheduled.

## Install, change or disable timers

Only after acceptance, adapt the [service](../deploy/systemd/rt4-maintenance@.service) with a root-managed drop-in for User, WorkingDirectory and optional EnvironmentFile (pilot environment overrides only). Use a trusted checkout. As administrator, review the destination for existing local units, then run in Bash

```bash
systemd-analyze verify --man=no deploy/systemd/*
install -m 0644 deploy/systemd/rt4-maintenance@.service deploy/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now rt4-maintenance@{check-astronomy,update-astronomy,backup,health,restore-test}.timer
systemctl list-timers --all 'rt4-maintenance@*'
```

UTC defaults are daily 00:15 offline check, Sunday 00:30 update and offline verification, daily 01:00 backup, daily 06:00 health and first day of each month 07:00 trial. Each deduplicated point includes the entire archive logically, including Sundays. Each timer has up to two minutes of jitter and [Persistent catch-up](https://man7.org/linux/man-pages/man5/systemd.timer.5.html). A missed interval triggers one catch-up, without replaying every date. Storage jobs share a nonblocking lock. Astronomy uses the pilot's operation lock and its separate cache locks. Backups and astronomy have independent units. No timer refreshes the live index. The service timeout is 3 hours with 90 seconds to stop, 15 minutes between failures and a limit of three starts per instance in 12 hours. Tune these limits with measured restore time. For supervised manual execution use e.g. `systemctl start rt4-maintenance@backup.service`. Direct CLI jobs run once without the systemd timeout or retry policy.

Use `systemctl edit rt4-maintenance@backup.timer` to replace the calendar, for example

```ini
[Timer]
OnCalendar=
OnCalendar=*-*-* 02:20:00 UTC
```

Reload the manager and restart only the changed timer. For shutdown or an upgrade, stop scheduling first

```bash
systemctl disable --now rt4-maintenance@{check-astronomy,update-astronomy,backup,health,restore-test}.timer
systemctl list-units 'rt4-maintenance@*.service'
```

Let running work finish. Preserve state, configuration, registry, secrets and existing snapshots. Follow the [pilot upgrade procedure](dachstud-pilot.md) with a coordinated session drain for application changes. Load the new worker code before allowing scheduled IERS publication. Sync the locked environment, reconcile the example keys and drop-ins, repeat static checks and manual acceptance, then reinstall reviewed units and enable timers. Keep them disabled to suspend automation. Restore the previously approved checkout, lock and units together if acceptance fails.

## Alarms

Configure `notify` as an absolute local executable and `recipient` as a routing name. On each failure or warning it receives JSON on stdin containing the recipient, job, completion time, status, warning codes and optional error/action. It has a minimal PATH, a 20 s deadline and must exit 0 on delivery. There is no shell interpolation. With no adapter, use journal monitoring. Test by directing a private lab configuration to a file sink, simulating a missing test mount and checking the JSON. Test the external heartbeat monitor separately. Keep product names, raw stderr, contents and credentials out of alerts.

* Check `journalctl -u 'rt4-maintenance@*' --since yesterday` and `maintenance status`. For MISSED, FAILED, RUNNING or BACKUP_TOO_OLD check host time, mount, journal, service rate limit, previous errors and locks. Wait for active operations. After remediation run the missed job, then health. Use `systemctl reset-failed` on the specific instance only when warranted.
* For LOW_SPACE, TARGET_DEVICE, MOUNT_MISSING, WRONG_REPOSITORY or permissions failures, suspend backup retries, confirm volume identity, capacity, quotas and account. Never initialize on a fallback path. For RESTIC errors preserve evidence, check the trusted repository and independent replica. Coordinate stale-lock removal only after proving no writers remain. For INDEX_OUT_OF_SYNC or archive transaction failures follow the pilot's recovery procedures, then retry.
* For stale IERS A, coverage or expired leap seconds check UTC, SALSA limits and the observation dates. Check connectivity, run the manual update and check offline. IERS B commonly trails UTC. Its configurable lag threshold is operational only. Retain the scientific coverage checks for each scan. Setup repairs missing or invalid objects, including DE430 when necessary. Escalate an expired but parseable leap table for supervised replacement with verified data.
* Weekly updates stage and validate A/B together. Publication is two Astropy imports with rollback. A shared lock covers fresh worker initialization, an exclusive lock covers swaps and offline verification. Existing reductions proceed. A hard interruption can leave `.rt4-iers-pending` in the cache. Block new RAW work, preserve that directory and the cache, verify both pre-images with the approved environment, repair both entries under exclusive maintenance and archive the marker outside the cache only after reconciliation. Recheck offline. For RELOAD_REQUIRED save results, let sessions and reductions finish, coordinate a manual `./start_archive.sh restart`, then repeat the check. No job restarts the server.
* `retention` computes a [Restic dry-run](https://restic.readthedocs.io/en/stable/060_forget.html) with the configured calendar counts. No candidates without a successfully tested point. The latest and last tested IDs are protected. Never automate deletion from a saved plan. A separately authorized operator must repeat verification, validate the independent replica, review explicit eligible IDs and use Restic for any expiration and pruning. Never delete packs or shared data by hand.

## Emergency recovery

1. Halt scheduling, isolate affected storage, stop external writers and coordinate a pilot shutdown. Preserve failed state, pending files, logs, configuration and media for investigation. Obtain the escrowed password, known repository ID, exact application revision and locked dependencies on an isolated recovery host.
2. Mount a trusted replica and confirm its identity. Set the two Restic environment variables above. Select a known good tagged point using the last test report. Check the actual capture time against the required RPO. Use a fresh private destination outside the active installation, for example

```sh
umask 077
restic cat config
restic snapshots --tag rt4-checked
restic check --read-data || exit 1
trial=$(mktemp -d /srv/rt4-recovery/trial.XXXXXXXX) || exit 1
restic restore "$APPROVED_SNAPSHOT_ID" --target "$trial" --verify
```

3. Inspect the private manifest. Recreate numeric users, groups, permissions and site security policy. Compare the source revision, package list and uv.lock. From the matching trusted checkout run the isolated `maintenance restore-test --snapshot "$APPROVED_SNAPSHOT_ID"` using a fresh lab pilot configuration with existing separate root, private state and scratch. This repeats extraction and validates the snapshot independently. Stop on any discrepancy.
4. Provision a **new** root from data/fits and fresh private state. Review the saved configuration, overrides, flag lists and registry. Begin with loopback only and all writes disabled. Retain the old ZIP separately as evidence. Run the existing pilot refresh on the new root and blank index, compare counters, representative datasets and exclusions. Recreate cache resources with setup and check offline. Never copy PID, locks, worker pickles, sessions, staging, uploads, old audit pointers or pending transactions.
5. Keep original history intact and private. Check outcomes, registry generations and old/new digests against each destination. Reconcile any incomplete directories separately. A moved root or changed inode invalidates old write preconditions. Never edit manifests to bypass them. Preserve original evidence separately when paths change. Require a fresh reviewed [replacement](archive-replacement-a3-report.md) or [MOLECULE operation](molecule.md) against current identities to reintroduce a previous product. Require administrator and PI sign-off before reconnecting clients or writers. Take and test a new baseline, then re-enable scheduling.
