# RT4 Observatory maintenance

Local implementation for [RT4-053](https://github.com/dachshund-ncu/rt4-docs/issues/41) and [RT4-028](https://github.com/dachshund-ncu/rt4-docs/issues/28). Deployment requires the PI and the administrator. The following installation commands are for a future approved change window. No existing pilot needs these timers to run.

## First run as the pilot user

Use the [pilot quick start](dachstud-pilot.md) to prepare the locked Python 3.13 checkout and configs/archive.conf. Start the pilot with `./start_archive.sh` or build the first index with `./start_archive.sh refresh`. The archive needs neither maintenance configuration nor Restic. Without configs/maintenance.toml all jobs are off. No scheduler is installed by startup or setup.

Run `./start_archive.sh maintenance setup` from a terminal to create the file interactively. Alternatively, copy the [example](../configs/maintenance.toml.example) once with mode 0600, edit and run setup. The wizard respects an existing file. Never put secrets in it. Use literal absolute paths, integer limits and TOML booleans. Pick one of these complete profiles.

### A · No maintenance

```toml
backup_enabled = false
restore_test_enabled = false
astronomy_check_enabled = false
astronomy_update_enabled = false
health_check_enabled = false
```

### B · Astronomy and local monitoring

```toml
backup_enabled = false
restore_test_enabled = false
astronomy_check_enabled = true
astronomy_update_enabled = true
health_check_enabled = true
prediction_days = 30
polar_lag_days = 90
```

Use `./start_archive.sh setup-astronomy` separately to provision missing cache resources. Approve outbound access before provisioning or weekly updates. Set health_check_enabled to false for astronomy alone. No backup resources are accessed in either case.

### C · All jobs

```toml
backup_enabled = true
backup_directory = "/mnt/backup/rt4"
restore_test_enabled = true
astronomy_check_enabled = true
astronomy_update_enabled = true
health_check_enabled = true
```

### D · Manual backups

```toml
backup_enabled = true
backup_directory = "/mnt/backup/rt4"
restore_test_enabled = false
astronomy_check_enabled = false
astronomy_update_enabled = false
health_check_enabled = false
```

Leave timers uninstalled or run `maintenance disable` on an existing user schedule. The switch authorizes the command itself. A separate recovery-only installation may turn backup off and restore-test on for an existing repository. An old complete configuration with mount, repository, repository_id, password_file and work and no switches retains all five jobs. When adding switches, set all five explicitly. Omitted switches default to false in new profiles. DISABLED returns 0 before job dependencies, preserves previous results and sends no alarm. Re-enabling restores real age checks.

### Diagnosing a rejected command

The optional `configs/maintenance.toml` belongs to the pilot user. Use a
regular file with one hard link and mode `0600`. Keep the path free of
symbolic links. The pilot checks the owner and rejects group or other
permission bits before reading any switches. Profile B uses the same checks.
It needs no Restic executable, password, repository, backup mount or sudo.
Missing configuration disables jobs. An unreadable or invalid configuration
is an error.

A failed `./start_archive.sh maintenance install` in a terminal can look like this.

```text
Maintenance install failed during configuration (FILE_MODE).
Check configs/maintenance.toml
Group or other permission bits are set.
Current mode 0644. Required mode 0600.
Verify ownership. For your own file use chmod 0600. For a managed file contact the administrator.
No maintenance timers were installed.
```

Check the directory and file first with
`stat -c '%U %a %F %h %n' configs configs/maintenance.toml`.
If this is your own trusted regular file, correct its mode with
`chmod 0600 configs/maintenance.toml`. Leave administrator-managed
files to the administrator. Check `maintenance schedule` after correcting
the problem. Installation and activation are separate operations.

Use `./start_archive.sh maintenance install --json` for automation.
The same failure returns exit 1 and one JSON document on stdout.

```json
{
    "action": "Verify ownership. For your own file use chmod 0600. For a managed file contact the administrator.",
    "current_mode": "0644",
    "detail": "Group or other permission bits are set.",
    "effect": "No maintenance timers were installed.",
    "error": "ValueError",
    "errors": 1,
    "field": "configs/maintenance.toml",
    "job": "install",
    "reason_code": "FILE_MODE",
    "required_mode": "0600",
    "stage": "configuration",
    "status": "ERROR"
}
```

Redirected failures still use JSON. Existing scripts can continue to
read `job`, `status`, `errors`, `error` and `action`. Use `reason_code`
for the specific cause. Optional fields include `stage`, `field`, `detail`,
`effect`, modes and the one-based TOML `line` and `column` when available.
An absent location can indicate an error at the end of the document.
Diagnostics omit offending values and unknown key names. A failed
preflight leaves existing units alone. If a systemd command fails after
changes begin, inspect the schedule before retrying.

For archive configuration failures, check `source` before editing the file.
For example, `INVALID_REFRESH_INTERVAL` with `field` set to
`RT4_ARCHIVE_REFRESH_INTERVAL`, `source=file` and `line=3` points to the
third line of the selected archive.conf. With `source=environment`, correct
or unset the override in the launching environment. There is no file line
for an override or a built-in default.

For state errors, `field=RT4_ARCHIVE_STATE` identifies the location.
Check `resource_type` and `resource` before changing anything. For example,
these are selected fields from `./start_archive.sh maintenance status --json`.

| reason_code | resource_type | resource | current_mode | required_mode |
| --- | --- | --- | --- | --- |
| `STATE_PERMISSIONS` | `directory` | `state` | `0755` | `0700` |
| `FILE_MODE` | `file` | `operation.lock` | `0644` | `0600` |
| `FILE_MODE` | `file` | `maintenance/health.json` | `0644` | `0600` |

Keep the state directory and its maintenance subdirectory at **0700**.
Only private files use **0600**. Directories need the owner's search bit.
Verify ownership first. Do not remove lock files or follow links to repair
them. The first failed check stops validation. Run status again after
addressing it. Resource names are logical labels under the state directory.
Unrecognized log suffixes and record names use a generic label to avoid
disclosing private text.

| Reason | Cause | Operator action |
| --- | --- | --- |
| `FILE_MODE` | Group or other access | Verify ownership before correcting mode |
| `FILE_OWNER` | UID differs from the pilot user | Check the service account with the administrator |
| `FILE_TYPE`, `FILE_LINKS`, `FILE_SYMLINK` | Unexpected type or links | Provision a private regular file with one link |
| `MISSING_PATH`, `PERMISSION_DENIED` | Required file missing or inaccessible | Check the named input and directory traversal permissions |
| `TOML_SYNTAX`, `CONFIG_ENCODING` | Invalid TOML or encoding | Check quotes and brackets at the reported position and save as UTF-8 |
| `UNKNOWN_SETTING`, `INVALID_BOOLEAN`, `INVALID_LIMIT` | Unexpected key, quoted switch or invalid threshold | Compare with the example, use bare booleans and positive integers |
| `NOTIFY_CONFIG` | Incomplete notification settings | Set an absolute executable and recipient together |
| `ARCHIVE_CONFIG`, `INVALID_PATH`, `INVALID_CONFIG_PATH` | Missing root or unsafe path | Check archive.conf, environment overrides and absolute paths without symlinks |
| `INVALID_REFRESH_INTERVAL` | Invalid refresh period | Use a nonnegative integer in seconds |
| `INVALID_UPLOAD_LIMIT` | Invalid upload count | Use 1 through 10000 with at most five digits |
| `ARCHIVE_SYNTAX`, `ARCHIVE_UNKNOWN_KEY`, `ARCHIVE_EMPTY`, `ARCHIVE_LITERAL` | Invalid setting | Use a known key and a nonempty literal value as in configs/archive.conf.example |
| `ARCHIVE_READ`, `ARCHIVE_FILE_TYPE`, `ARCHIVE_TARGET` | Cannot open archive.conf | Check that the selected target is a readable regular file and parent directories are accessible |
| `STATE_OWNER`, `STATE_TYPE` | Wrong directory owner or object type | Verify the pilot account and directory with the administrator |
| `INVALID_STATE_RECORD` | Unreadable JSON content | Review the named maintenance record with the administrator |
| `STATE_PERMISSIONS`, `STATE_OVERLAP` | Unsafe state directory | Keep operator-owned state (0700) separate from the archive |
| `SETUP_REQUIRED`, `REPOSITORY_ID`, `MOUNT_MISSING`, `PATH_OVERLAP` | Missing storage settings, volume or separation | Verify the original repository identity and mount, keep the password off the backup volume |
| `BUSY` | Another operation owns the lock | Wait and retry. Never remove the lock file |
| `SYSTEMD_USER_UNAVAILABLE`, `SYSTEMD_USER_FAILED` | User manager unavailable or command failed | Check the user bus and `systemctl --user status`. Manual jobs remain available |
| `RESTIC_MISSING` | An active storage operation requires Restic | Follow the verified installation procedure below |

A disabled job exits 0. A failed or cancelled operation exits 1.
A degraded rescue backup retains its dedicated exit 65 when notification
has not failed. See the history alarms below before retrying a backup.

### Encrypted storage for C and D

1. Ask for a writable private directory on an already mounted independent volume. Check the volume with the infrastructure owner. By default backup_directory must exist. Setup uses its restic/ child or recognizes a repository directly in that directory by its config file. For a custom layout specify mount and repository explicitly. Use an explicit mount when nested mounts are possible. Never accept a fallback directory. Setup checks the mount, device and opened directory descriptor. It requires a device separate from FITS, state and work.
2. If Restic is missing, choose an [official release](https://github.com/restic/restic/releases) for your CPU. Follow the [official binary verification procedure](https://restic.readthedocs.io/en/stable/020_installation.html), independently verify the signing key and check SHA256SUMS.asc and the compressed file against SHA256SUMS. For example, in a private download directory on Linux x86-64, for the tested release, after authenticating the key and obtaining the three files, run the following once. Use an approved current version when deploying.

```sh
gpg --verify SHA256SUMS.asc SHA256SUMS &&
grep '  restic_0.18.1_linux_amd64.bz2$' SHA256SUMS | sha256sum -c - &&
bzip2 -dk restic_0.18.1_linux_amd64.bz2 &&
mkdir -p "$HOME/.local/bin" &&
test ! -e "$HOME/.local/bin/restic" &&
install -m 0700 restic_0.18.1_linux_amd64 "$HOME/.local/bin/restic"
```

3. Run `./start_archive.sh maintenance setup`. Confirm the displayed mount and new empty repository explicitly. Enter a strong password twice. Existing repositories require their original password only if the local file is absent. The wizard tests access before writing it exclusively to ~/.config/rt4/restic-password (0600 under 0700). It pins the full decrypted identity and paths in the pilot's private maintenance/repository.json. The default work directory is a private sibling of pilot state with suffix -maintenance-work. Keep the password and a copy of the identity record independently off-host. If interrupted, preserve the repository, verify the media and repeat setup. An identity mismatch, missing pinned repository or wrong password requires investigation. Never initialize over recovery evidence.
4. For backup-enabled profiles run `./start_archive.sh maintenance backup`, then `./start_archive.sh maintenance verify` and `./start_archive.sh maintenance snapshots`. For C also run `./start_archive.sh maintenance restore-test`. Use the index and archive consistency rules below.

### User timers

For B and C run these commands from the same checkout and environment as the pilot.

```sh
./start_archive.sh maintenance install
./start_archive.sh maintenance enable
./start_archive.sh maintenance schedule
./start_archive.sh maintenance status
```

Installation writes only RT4 units in `$XDG_CONFIG_HOME/systemd/user` (default ~/.config/systemd/user) and reloads the user manager. Enable reconciles timers to current switches. Re-run enable after edits to start newly enabled timers and stop disabled ones. Every invocation rereads TOML, even if a disabled timer remains active. No pilot restart or reinstall is needed for switches. Units preserve the checkout, pilot overrides and Astropy environment at installation and use the launcher's .venv plus ~/.local/bin and standard system directories. After moving the checkout or changing environment overrides, uninstall from the old environment and reinstall. Private units with changed content, other origins or drop-ins require manual review. Keep the optional system schedule off. User enable refuses a detected system schedule or an unverifiable system manager.

Check the scheduler and linger diagnostics. With [linger](https://man7.org/linux/man-pages/man1/loginctl.1.html) off, jobs may stop after the final logout or wait for login after boot. Ask the administrator whether `loginctl enable-linger USERNAME` is appropriate. A user manager is optional for manual jobs. Use `journalctl --user -u 'rt4-maintenance@*'`. Run `./start_archive.sh maintenance disable` to stop timers. Allow active services to finish. Run `./start_archive.sh maintenance uninstall` to remove owned units. Configuration, state, keys and snapshots remain.

### Browse and recover

```sh
./start_archive.sh maintenance snapshots
./start_archive.sh maintenance mount
# From another terminal, or press Ctrl+C in the first
./start_archive.sh maintenance unmount
./start_archive.sh maintenance restore --target "$HOME/rt4-one" --include 'SOURCE/m_band/product.fits'
./start_archive.sh maintenance restore --target "$HOME/rt4-band" --include 'SOURCE/m_band'
./start_archive.sh maintenance restore --target "$HOME/rt4-restored"
```

Mount runs in the foreground at ~/rt4-backup-view or a new --target, read-only. It requires accessible /dev/fuse and fusermount3 or fusermount. The view can expose all versions including rescue points. Unmount checks the recorded FUSE mount and Restic process identity. Without FUSE use restore. Use the actual literal path relative to the FITS root without wildcards. The menu resolves a number to a full checked ID. Return selects the newest checked snapshot. An unambiguous ID prefix of at least eight characters works with --snapshot. Interactive extraction requires confirmation. Without a terminal supply --target and expect the latest checked point unless specified. Always use a new directory under a trusted existing parent outside the checkout, archive, state, scratch and backup volume. Results are under data/fits. Full restore verifies the inventory, history and rebuilt index as in the trial. A failed operation may leave partial files for diagnosis. Do not serve them. Unprivileged accounts cannot always restore original owners, groups or site ACLs. A numeric ownership or mode mismatch fails validation and may require infrastructure support.

### Coverage and verification

An active backup takes a fresh consistent capture and validates products, flags, catalogue and history every time. The newest checked snapshot must have a matching digest tag and a matching decrypted manifest. The digest covers relative names, empty directories, modes, numeric owners, hashes, effective settings, overrides, registry, environment versions, revision and logical results. It excludes job paths, clocks and audit duration. ZIP container metadata, index generation time and scan/change counters are ignored. All other index fields, including file identities, and every other member's uncompressed bytes remain significant. A legacy manifest without this evidence requires a new baseline. A failed comparison never authorizes a skip.

UNCHANGED means a full repository read succeeded, the same checked ID is still present, and no backup or retag ran. It still costs local staging, CPU and I/O. There is no separate recovery point for each identical day. Calendar retention operates on distinct points. The report separates snapshot_utc, verified_utc, coverage_utc and restore_utc. The default max_backup_hours of 30 applies to the last confirmed source capture. An old snapshot can still protect today's data. A standalone check or rescue never refreshes coverage. Health takes another private capture for comparison and warns about UNPROTECTED_CHANGES without extending coverage. Status reports the last comparison and checks live storage. It never schedules a backup.

## Infrastructure checklist

1. Confirm the [pilot account, checkout, listener, environment and state](dachstud-pilot.md) against [RT4-001](https://github.com/dachshund-ncu/rt4-docs/issues/1). Use a clean pinned checkout, Python 3.13, `uv sync --locked --python 3.13`, Linux with /proc, GNU cp and flock. Only scheduled jobs need systemd. Only storage operations need Restic. Local testing used 0.18.1. Test the distribution's supported version before deployment. Keep a recoverable copy of the exact source revision and dependencies outside the server.
2. Require one serving installation per root, a populated private state (0700), a current index and a regular [archive.conf](archive-configuration.md). Check the active transitions file and the pilot account's Astropy paths. Use the same literal RT4 settings and overrides in manual and scheduled jobs. Review and finish [pending imports](archive-ingestion.md#publication-and-recovery), flag writes and [replacements](archive-replacement-a3-report.md#publication-and-recovery) with the original installation first.
3. For backups provision a separate mounted POSIX filesystem and dedicated repository. Require a real mount point with a device distinct from FITS, state and scratch. A same-device bind mount is unsuitable. Use protected storage, restricted directory access and an independent offline or immutable replica. A compromised writer can damage its repository. Check quotas, inodes, filesystem and mount identity independently. Never leave a fallback repository under the mount. Avoid nested mounts, symlinks, special files and overlapping directories. Use a private local work directory (0700) outside both trees, ideally on the same CoW filesystem as the archive. Keep the pilot UID/GID and groups able to preserve ownership and modes. Capture site ACLs, security contexts and service accounts separately.
4. Arrange an operator-owned random password file (0600, one link) outside the checkout, archive, state, work and backup mount. Escrow a recovery copy independently, test access from a recovery machine and restrict the service and journal. Losing all keys and passwords can make recovery impossible. Keep notification secrets in the adapter's own protected configuration. The plaintext scratch data requires equivalent protection to the archive.
5. Size storage using uncompressed FITS **plus** all superseded originals, other files, flags, ZIPs, configuration, file allocation overhead and space for growth. Allow one local full staging copy and space for the manifest, or twice the latest snapshot's logical size for the monthly trial, whichever is larger. Also reserve the configured free-space floor. The destination preflight conservatively allows another full logical copy plus the floor when creating a snapshot. Deduplication savings depend on the input. Check I/O and memory during full verification and indexing. Inspect any abandoned private work after a crash before reclaiming it.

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

`status` reports live disk space, the latest checked ID, backup age, last job results, last tested ID, resource states and reload requirement. It sends no notification. `schedule` shows checkout defaults, configuration, installation, active user timers and next runs. Use --json with status, snapshots or schedule. Status retains JSON when redirected. To repeat an older trial use `restore-test --snapshot FULL_ID` in place of `restore-test`. A trial always uses a new private directory and removes it on normal completion. `verify` reads every repository pack. A successful integrity check alone does not establish recoverability.

The private state subdirectory `maintenance/` contains one atomically replaced JSON result per job. stdout provides structured journal history. OK and UNCHANGED mean success. WARNING is a completed job requiring review, including stale predictions even on exit 0. ERROR or failed notification exits nonzero. A previous successful backup time and last tested ID survive a failed attempt. Count errors as failed validation stages, stopping at the first failure. A killed job can leave RUNNING. Use systemd supervision and independent monitoring for a missing health heartbeat, service timeout, unreadable configuration, failed adapter or host outage.

### Astronomy resource lifecycle

Run these commands from the Online checkout as the pilot user. With a running pilot, the launcher reuses its Astropy environment. With a stopped pilot, keep the same account, cache and configuration overrides. Manual commands work without a maintenance configuration, scheduler, sudo or backup credentials.

| Command after `./start_archive.sh` | Downloads | When it runs |
|---|---|---|
| `setup-astronomy` | Only missing or invalid IERS A, IERS B, leap seconds or DE430 | Manual. Managed start and restart use the same initialization. A warm cache is checked offline. |
| `check-astronomy` | None. Offline SALSA verification and coverage report | Manual. The optional daily `maintenance check-astronomy` also assesses health. |
| `update-astronomy` | IERS A and B only | Manual, even for readable tables |
| `maintenance update-astronomy` | IERS A and B only | When enabled, by hand or via the existing weekly timer |
| `update-leap-seconds` | Only the configured IERS leap-second file | Manual only. No timer. |

#### Expiration and worker reload

An expired but readable table can pass SALSA initialization. Setup keeps it. For `LEAPS_EXPIRED`, first check the host UTC clock. Run the following with the pilot running or stopped.

```sh
./start_archive.sh update-leap-seconds
./start_archive.sh check-astronomy
```

Compare the cache path and UTC expiry before and after. The updater uses Astropy's `iers.conf.iers_leap_second_auto_url` and the same cache key as SALSA. It checks finite entries, calendar dates against MJD, chronological order, ERFA compatibility and the cached and bundled TAI−UTC history. Expiry must be in the future and must not regress. Extending the validity of the same entries is sufficient. Byte-identical valid data returns `UNCHANGED` without replacing the file. An identical expired file fails.

If a running pilot reports `RELOAD_REQUIRED`, save active sessions and results, wait for reductions to finish and coordinate `./start_archive.sh restart`. Restart clears sessions. Recheck offline. A repeated unchanged download does not clear an outstanding reload for the same pilot. No update interrupts sessions or restarts workers.

#### Job results and resource health

Read `maintenance status --json` and `maintenance health --json` together.
The latest A/B attempt and last successful verification share the private
`maintenance/update-astronomy.json` record. Its `success` can precede
`started` after a failed attempt. Use the following distinctions.

| Result | Meaning for IERS A/B |
| --- | --- |
| `NEVER` | Enabled, with no recorded A/B attempt. An offline check alone cannot create a success |
| `OK` | A verified update with changes advances the success time |
| `UNCHANGED` | Both tables verified without changed bytes. The success time advances |
| `WARNING` | Verification completed with warnings. Check coverage and any reload requirement |
| `ERROR` | The attempt failed. A previous success remains available even when the surviving cache passes offline checks |
| `DISABLED` | The maintenance switch is off. History is preserved and direct manual updates can still succeed |

With updates enabled, a missing success or one older than eight days
triggers `MISSED_UPDATE_ASTRONOMY`. A failed latest attempt can instead
give `FAILED_UPDATE_ASTRONOMY` with a recent success. Re-enabling the job
uses the stored age. A manual success clears the overdue condition without
starting a timer. The `maintenance` source identifies the entry point
shared by the service and an operator invoking that command. It does not
prove that a timer fired. Check `maintenance schedule` for activation,
`resources` for the latest observed table health and `iers_update` for
the attempt. Neither `check-astronomy` nor `update-leap-seconds` resets
the A/B deadline.

Both A/B commands read `configs/maintenance.toml` on each invocation. The
prediction age limit is the smaller of `prediction_days` (default 30) and
Astropy's maximum age if set. The allowed lag for IERS B is
`polar_lag_days` (default 90). The direct command prints the effective
monitoring limits after the cache diagnostics. A successful download can
still report `STALE_PREDICTIONS` or `POLAR_COVERAGE`.

Direct `update-astronomy` works without a maintenance file, timer or backup
configuration. With a file present it validates the options before any
transfer. Setting `astronomy_update_enabled = false` disables the maintenance
entry point only. Explicit manual updates still use the configured [alert
adapter](#alarms) on warnings or errors. A delivery failure returns a nonzero
exit code and preserves any verified update. Check `notification` in the
private `maintenance/update-astronomy.json` record. Reading status sends
no alert.

Both A/B commands write the same update record under the job and pilot locks.
Read `iers_update` in `maintenance status --json` for the latest attempt
(`started`, `finished`), its outcome, `changed` and the last verified
`success`. The source is `manual` for direct repair and `maintenance` for
the scheduled entry point, including when invoked by hand. Older records can
lack a source. A busy lock leaves the active record alone. An interrupted or
failed transfer preserves the preceding success. Check `error`, any
`failure_reason` and the private log. A subsequent successful repair replaces
the failed update alarm. A disabled maintenance job stays DISABLED even after
direct repair. Check `schedule` for timer activation, resource diagnostics
for files on disk and `RELOAD_REQUIRED` for the running pilot.

* A verified A/B job advances its `success` timestamp and retains `changed`, coverage and age. If only the leap table has expired, the job completes with `WARNING`, zero errors and exit 0 under normal notification handling. The leap resource remains `ERROR` with `LEAPS_EXPIRED` and the repair command. Failed initialization, missing UT1 coverage and transfer failures still fail the job.
* The direct offline check warns on expiration. The enabled maintenance check continues to report `ASTRONOMY_INVALID` and exit nonzero for expiry. Health and status show `expires` in UTC. A successful manual refresh records the verified expiry separately in private `maintenance/leap-seconds.json`. It supersedes older leap diagnostics without advancing the A/B job or clearing unrelated warnings. A later maintenance observation takes precedence.
* Job history still shows the last actual run. After repair, repeat `./start_archive.sh maintenance check-astronomy` if enabled to replace a previous failed check, then inspect `./start_archive.sh maintenance status --json`. Disabled jobs remain disabled.

#### Publication and recovery

The pilot operation lock and cache lock serialize writers. Each operation stages only its own inputs and validates them in a fresh offline SALSA process against the remaining cached resources. The A/B transaction also rejects shorter coverage. Fresh worker initialization and offline checks use a shared publication lock. An exclusive lock protects the Astropy imports, fresh offline check and any rollback. These locks cover cooperating processes. External cache tools must stay idle.

1. For a transfer or candidate rejection, the existing entries remain in place. Check `refresh.log`, connectivity, TLS, UTC and available space. Retry the affected command. If the offline check reports missing or invalid inputs, run `./start_archive.sh setup-astronomy` and check again. Avoid clearing the cache.
2. On write or verification failure the updater restores attempted entries from private copies and checks offline again. Look for `[ROLLBACK]` and run `./start_archive.sh check-astronomy`. A rollback may restore a readable but expired table. A leap failure leaves published A/B data intact.
3. After a hard interruption or failed rollback, pause new RAW work. Preserve the cache, logs and the indicated directory, `.rt4-leaps-pending` (previous leap table) or `.rt4-iers-pending` (both previous IERS tables). Readers and writers refuse an unresolved marker. Under exclusive maintenance, have the scientific maintainer validate the saved files with the locked SALSA environment and reconcile the affected cache keys only. Archive the marker outside the cache only after reconciliation. Verify offline before resuming work.

#### Historical time and continuous UTC

[28th CGPM Resolution 5](https://www.bipm.org/en/cgpm-2026/resolution-5) makes UTC continuous from 20 May 2027 and raises the limit on |UT1−UTC| to 3,600 seconds. Earth orientation and polar motion still require IERS A/B. Historical UTC, TAI and TT conversions still need the offsets across every past boundary. The [IERS file](https://hpiers.obspm.fr/iers/bul/bulc/Leap_Second.dat) observed on 28 December 2026 cited Bulletin 72 and listed an expiry of 28 June 2027. That date belongs to that publication.

Expiration checks continue across the transition. If future publications change format or cease extending validity, review the upstream guidance and locked libraries with the scientific maintainer. The current ERFA validator used by SALSA accepts positive unit steps in the modern series. Any unsupported adjustment, including a negative step, requires a compatibility review. Keep the historical table and the normal time-scale conversions.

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

`maintenance status --json` and the alert include the last history result, transaction count, number of originals verified, elapsed history time and available IDs. `last_snapshot`, `point_utc` and `success` still refer to the last good backup after a rescue. `last_restore` identifies the last successful trial. `last_degraded_snapshot` remains available for investigation even after a later good backup. `technical_status` describes the backup job independently of `history_status`. If a technical failure prevents validation, the previous validation fields can remain visible. Review the error and latest job status together.

1. For HISTORY_REVIEW_REQUIRED record both IDs. Protect the last checked point and the last tested point. If neither exists, escalate immediately and locate an independent trusted replica. A pre-upgrade checked tag only documents the checks available at creation. Repeat the trial before relying on such a point.
2. Pause external writers and preserve the original tree, ZIP, history, logs and any pending journals. Inspect the private transaction directories on an isolated copy. Check missing manifest.json, outcome.json and original files, mismatched hashes, rollback outcomes and the final active version. A staging interruption can leave an incomplete folder even without a pending journal. Never invent outcomes, remove partial history automatically or promote a rescue by hand.
3. For forensic extraction use Restic with the exact rescue ID and a new private destination. Reconcile against independently verified evidence with the archive owner. Follow the [replacement recovery procedure](archive-replacement-a3-report.md#publication-and-recovery) for actual pending writes. After approved remediation, run `backup`, `restore-test`, then `health`. Confirm checked coverage, matching successful trial and no history alarm.

A completed rescue exits 65. The updated service excludes this code from immediate restarts. Deploy the changed unit with the code. Later runs with the same captured content fingerprint recheck and reuse the rescue, including after a notification failure. Technical failures and failed alert delivery still exit 1 for the bounded retry policy. The next calendar run remains scheduled.

## Optional administrator-managed alternative

Use this only instead of the user units. Disable the user timers before enabling any system timer.

Only after acceptance, adapt the [service](../deploy/systemd/rt4-maintenance@.service) with a root-managed drop-in for User, WorkingDirectory and optional EnvironmentFile (pilot environment overrides only). Use a trusted checkout. As administrator, review the destination for existing local units, then run in Bash

```bash
systemd-analyze verify --man=no deploy/systemd/*
install -m 0644 deploy/systemd/rt4-maintenance@.service deploy/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now rt4-maintenance@{check-astronomy,update-astronomy,backup,health,restore-test}.timer
systemctl list-timers --all 'rt4-maintenance@*'
```

UTC defaults are daily 00:15 offline check, Sunday 00:30 update and offline verification, daily 01:00 backup, daily 06:00 health and first day of each month 07:00 trial. Each new point covers the full archive logically. A Sunday check can confirm the existing point. Each timer has up to two minutes of jitter and [Persistent catch-up](https://man7.org/linux/man-pages/man5/systemd.timer.5.html). A missed interval triggers one catch-up, without replaying every date. Storage jobs share a nonblocking lock. Astronomy uses the pilot's operation lock and its separate cache locks. Backups and astronomy have independent units. No timer refreshes the live index. The service timeout is 3 hours with 90 seconds to stop, 15 minutes between failures and a limit of three starts per instance in 12 hours. Tune these limits with measured restore time. For supervised manual execution in this system-wide variant use `systemctl start rt4-maintenance@backup.service`. Direct CLI jobs run once without the systemd timeout or retry policy.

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

* Check `journalctl -u 'rt4-maintenance@*' --since yesterday` and `maintenance status`. For UNPROTECTED_CHANGES check recent transfers and configuration changes, refresh the index, run backup, then repeat health. For MISSED, FAILED, RUNNING or BACKUP_TOO_OLD check host time, mount, journal, service rate limit, previous errors and locks. Wait for active operations. After remediation run the missed job, then health. Use `systemctl reset-failed` on the specific instance only when warranted.
* For LOW_SPACE, TARGET_DEVICE, MOUNT_MISSING, WRONG_REPOSITORY or permissions failures, suspend backup retries, confirm volume identity, capacity, quotas and account. Never initialize on a fallback path. For RESTIC errors preserve evidence, check the trusted repository and independent replica. Coordinate stale-lock removal only after proving no writers remain. For INDEX_OUT_OF_SYNC or archive transaction failures follow the pilot's recovery procedures, then retry.
* For stale IERS A or coverage warnings, check UTC, SALSA limits and observation dates. Use `./start_archive.sh update-astronomy` for A/B. IERS B commonly trails UTC. Its lag threshold is operational only. Retain the scientific coverage checks for each scan. For `LEAPS_EXPIRED`, use [the independent leap-second procedure](#expiration-and-worker-reload).
* `retention` computes a [Restic dry-run](https://restic.readthedocs.io/en/stable/060_forget.html) with the configured calendar counts. No candidates without a successfully tested point. The latest and last tested IDs are protected. Never automate deletion from a saved plan. A separately authorized operator must repeat verification, validate the independent replica, review explicit eligible IDs and use Restic for any expiration and pruning. Never delete packs or shared data by hand.

## Emergency recovery

1. Halt scheduling, isolate affected storage, stop external writers and coordinate a pilot shutdown. Preserve failed state, pending files, logs, configuration and media for investigation. Obtain the escrowed password, known repository ID, exact application revision and locked dependencies on an isolated recovery host.
2. Attach the trusted replica. On the recovery host use a fresh configuration, existing empty FITS root, private state and the original repository identity record. Configure the approved mount and repository and enable only restore-test. Use maintenance setup to verify the escrowed password, then maintenance snapshots and maintenance restore --target "$HOME/rt4-recovery". Check the selected point and coverage against the required RPO.

3. Inspect the private manifest. Recreate numeric users, groups, permissions and site security policy. Compare the source revision, package list and uv.lock. From the matching trusted checkout run the isolated `maintenance restore-test --snapshot "$APPROVED_SNAPSHOT_ID"` using a fresh lab pilot configuration with existing separate root, private state and scratch. This repeats extraction and validates the snapshot independently. Stop on any discrepancy.
4. Provision a **new** root from data/fits and fresh private state. Review the saved configuration, overrides, flag lists and registry. Begin with loopback only and all writes disabled. Retain the old ZIP separately as evidence. Run the existing pilot refresh on the new root and blank index, compare counters, representative datasets and exclusions. Recreate cache resources with setup and check offline. Never copy PID, locks, worker pickles, sessions, staging, uploads, old audit pointers or pending transactions.
5. Keep original history intact and private. Check outcomes, registry generations and old/new digests against each destination. Reconcile any incomplete directories separately. A moved root or changed inode invalidates old write preconditions. Never edit manifests to bypass them. Preserve original evidence separately when paths change. Require a fresh reviewed [replacement](archive-replacement-a3-report.md) or [MOLECULE operation](molecule.md) against current identities to reintroduce a previous product. Require administrator and PI sign-off before reconnecting clients or writers. Take and test a new baseline, then re-enable scheduling.
