# Integrated RT4 archive pilot on Linux

For optional [maintenance and disaster recovery](archive-maintenance.md), use `./start_archive.sh maintenance setup` as the pilot user. No timers or backups are enabled by startup. The astronomy-only profile needs no backup storage. Keep
`configs/maintenance.toml` private to the pilot user (0600). For a rejected
command, check the [diagnostic codes and repair steps](archive-maintenance.md#diagnosing-a-rejected-command).
A verified manual IERS A/B update, including `UNCHANGED`, advances the
[monitoring history](archive-maintenance.md#job-results-and-resource-health)
without activating any timer.

## Quick start

Every successful pilot scan publishes a [private MOLECULE audit](molecule.md). The same guide covers standalone reports, dry runs, selective approval and restoration.

Use a regular Linux account with Git, uv and read access to an existing FITS archive. In a new installation run

```sh
git clone https://github.com/dachshund-ncu/rt4-online.git
cd rt4-online
uv sync --locked --python 3.13
cp -n configs/archive.conf.example configs/archive.conf
nano configs/archive.conf
```

Set **`RT4_ARCHIVE_ROOT`** to your archive directory. This single line is sufficient for a local installation. Replace the example path with an absolute path without symlinks.

```ini
RT4_ARCHIVE_ROOT=/path/to/fits_sources
```

Save the file. On this and subsequent launches run

```sh
./start_archive.sh
```

Wait for **Archive ready** and open <http://127.0.0.1:8090/> on the server. Archive, RT4SV++ Online and SSDDR Online share one listener. The first launch may take several minutes to prepare astronomy resources and build the index. Check for **SSDDR offline astronomy initialization verified** before reducing RAW data. Use `./start_archive.sh status` for readiness and `./start_archive.sh stop` for shutdown.

The managed server [refreshes the archive hourly](#automatic-archive-refresh) without restarting. No cron entry or additional service is needed.

For [trusted LAN access](#trusted-network-access), add the server’s interface address, network opt-in and your client subnet to `archive.conf`. The default allows local access only.

### Keep or migrate an existing configuration

No move is required. The launcher still reads a root `archive.conf` or the older `~/.config/rt4-pilot/archive.conf` if higher-priority files are absent. To opt in to the new location, copy only the currently active file. For example, for an installation using the root file, run

```sh
cp -n archive.conf configs/archive.conf
nano configs/archive.conf
```

Check the archive path, listener, approved hostnames, client networks and any custom state path. Save any active results, then run `./start_archive.sh restart` and `./start_archive.sh status`. Check the printed configuration path and environment overrides. The old files can remain in place. Removing the selected file makes the next available file active.

### Migrate an installation that used the old built-in FITS path

There is no default archive directory. If you have a configuration file, add `RT4_ARCHIVE_ROOT` there, keeping the other settings. If you have no file, copy [archive.conf.example](../configs/archive.conf.example) to `configs/archive.conf` and edit it as in the quick start. Set the actual directory that supplied the current index. The launcher never creates the scientific archive. Missing or unreadable roots block startup, restart and refresh. You can still check or stop an existing server using the same state directory.

### Update an existing pilot

For 0.5.0 use the [Dachstud upgrade and rollback instructions](rt4-online-0-5-0-migration.md#dachstud-upgrade). You can keep the original checkout name. For [A.3.4](archive-frequency-identification-a3-4.md#production-upgrade), finish pending writes under the old software first. Startup upgrades the live ZIP in place. A downgrade needs a matching v1 index.

After the changes reach the deployment branch, save active products and run the following in the checkout as the serving account. Complete the one-time configuration steps above before restarting. Keep any environment overrides in effect.

```sh
./start_archive.sh stop
git pull --ff-only
uv sync --locked --python 3.13
./start_archive.sh start
./start_archive.sh status
```

Wait for each command to succeed before continuing. Git ignores the operator’s `archive.conf`. Restarts clear sessions, batch progress and temporary reductions. To confirm the scientific result separately for monitoring, use `./start_archive.sh check-astronomy`.

### Move to another operator account

1. Save current results. The old operator runs `./start_archive.sh stop` in the original checkout with its original state setting.
2. Give the new operator read and directory traversal access to the FITS tree. Follow the quick start under that account with a fresh checkout and virtual environment. You can copy the trusted `archive.conf` instead of the example.
3. Review all paths. Remove any old account’s `RT4_ARCHIVE_STATE` override to use the new account’s default, or select a fresh private directory. Review cache environment variables as well. Leave PID records, locks, workspaces, logs and the original index with the old account.
4. Run `./start_archive.sh` under the new account. The launcher prepares the new account’s caches and builds its index.

## Prerequisites and migration

Use an unprivileged Linux account with Bash, a local filesystem supporting advisory locks, access to its own processes in `/proc`, and Linux process file descriptors (`pidfd_open`, normally Linux 5.3 or later). Use Git for revision reporting, uv for setup and GNU core utilities including `tail` for log following. The initial sync requires the locked Git dependencies and package artifacts or a populated uv cache. The operator needs free disk space for the index, temporary generation, workspaces, upload buffering and caches.

The package allows Python 3.11 and newer. That range previously allowed uv to select an interpreter where SALSA's checked tar member lacked `TarInfo.replace`. RAW validation failed while canonicalizing a member name. The repository [Python pin](../.python-version) selects 3.13 for uv. The [launcher](../start_archive.sh) checks the repository environment, interpreter version, method and console scripts before indexing. The direct integrated CLI checks for the method. The lockfile now includes CPU ONNX Runtime. The package range, standalone viewer support and SALSA revision `f4bac30279d120b29acb9d840cd32f215eccd5a5` are unchanged.

For a Python migration, stop any existing service using its own launcher before replacing its environment. Deactivate other virtual environments and unset conflicting uv interpreter or project environment overrides. Run `uv python install 3.13` and `uv sync --locked --python 3.13` in the checkout, then start with the reviewed configuration. uv can recreate the repository's `.venv` without changing the system Python. The launcher always uses that checkout's `.venv`, regardless of the calling directory. It never syncs at startup.

### SSDDR astronomy and calibration

Every managed start and restart checks the port and ownership, then runs [astronomy setup](../src/rt4_online/astronomy.py) before publishing the archive index and starting Waitress. The launcher uses the serving account, the checkout's Python 3.13 environment and the same Astropy configuration as the SSDDR preparation worker. A separate process keeps the astronomy tables out of the web server and archive scanner.

On a cold start, allow outbound HTTPS to the configured IERS sources (normally `datacenter.iers.org` and `hpiers.obspm.fr`) and `naif.jpl.nasa.gov`. The console names the resource, attempt and received byte count. Astropy uses a 20-second socket timeout and up to two attempts, with a one-second pause. Each attempt has a wall-clock deadline of 90 seconds for a table and 600 seconds for DE430. A setting that disables Astropy internet access remains in force. No curl or wget is needed.

Setup asks the pinned SALSA initializer to identify any missing or invalid resource. It stages replacements in private temporary storage, verifies the combination offline with SALSA, imports validated files with Astropy's cache API, then rechecks the published cache in a clean Python process. SALSA verifies the official DE430 SHA-256 and kernel segments. It uses cached IERS B for both polar motion and the UT1 merge. The [explicit snapshot workflow](ssddr-online.md#local-astronomy-resources) retains its separate merge table.

The launcher prints the Astropy cache path. With the locked Astropy 8 release the default is usually `~/.cache/astropy`, with support for an existing legacy `~/.astropy/cache`. Astropy honors `ASTROPY_CACHE_DIR` and `XDG_CACHE_HOME`. Use absolute directories outside the archive. Keep the cache persistent across restarts. Allow roughly 123 MiB for the four published resources plus temporary space for the staged downloads and cache import. The cache is separate from the archive index and temporary observation workspaces. While the pilot is running, the helper commands reuse its recorded cache and config environment.

A warm launch verifies local resources offline. It has no scheduled astronomy refresh and never replaces an accepted file because of age. Watch the reported UT1 and polar motion coverage, leap-second expiry and warnings for expired or old predictions. Successful initialization does not guarantee coverage for every observation. Review stale inputs with the scientific maintainer. There is no substitute ephemeris or per-reduction astronomy download.

**Recovery.** If setup fails, Archive and RT4SV++ Online can still start. The console reports SSDDR scientific operations as unavailable. The existing RAW worker rejects preparation if it cannot initialize its offline tables. Inspect `refresh.log` for the failed resource, check connectivity, TLS, the cache permissions and available space, then run the following under the serving account.

```sh
./start_archive.sh setup-astronomy
./start_archive.sh check-astronomy
./start_archive.sh status
```

The first two commands also work with the server stopped. Neither starts a listener or refreshes the archive. After a successful repair, retry **Start reduction** in SSDDR. Manual preparation starts a fresh process. Automatic jobs reuse a worker. If replacing astronomy resources that a worker already loaded, save active work and restart to load the new snapshot. The operator lock serializes lifecycle changes, and a separate lock on the Astropy cache prevents competing pilot setups from different state directories. Retry a busy setup after the other operation finishes.

The [calibration cache](ssddr-online.md#shared-calibration-cache) remains under `$XDG_CACHE_HOME/ssddr-online/calibration` or `~/.cache/ssddr-online/calibration`. Valid pairs persist across restarts. The background refresh needs access to the configured table sources when pairs are missing or due. A failed transfer preserves an existing validated pair. Check cache permissions and availability before a calibrated run. The usual import, manual coefficient and uncalibrated choices remain available. No launcher option changes the scientific defaults.

#### Updating IERS tables

Use the serving account and the same pilot state directory. A running pilot supplies its recorded FITS root and Astropy environment. With the pilot stopped, use the same cache and configuration directories as at startup. The configured FITS root can be offline. Schedule a quiet interval without new RAW preparations, including other clients sharing this cache.

1. Run `./start_archive.sh check-astronomy`. This offline check makes no repairs. If a resource is missing or invalid, run `./start_archive.sh setup-astronomy` first. Setup retains valid tables even when their predictions are old.
2. Run `./start_archive.sh update-astronomy` to fetch **both** IERS A and IERS B from the configured Astropy sources even if both pass validation. The equivalent commands are `rt4-online update-astronomy` and `python -m rt4_online update-astronomy`. The update uses the transfer limits above and leaves DE430, leap seconds and other cache entries alone.
3. Compare the before and after cache paths, UT1 and polar motion MJD ranges, prediction age in days since the start of IERS A predictions and leap-second expiry. Exit 0 means the final offline check passed. Identical downloads leave the corresponding files untouched. A warning after success can mean even the available source is stale. Check the observation dates and consult the scientific maintainer before relying on expired predictions or leap seconds. The configured age limit stays in force.
4. Run `./start_archive.sh check-astronomy` again. If tables changed, **save active sessions and results before restarting a running pilot** with `./start_archive.sh restart`. A resident SSDDR worker may still hold the previous tables. Restart clears sessions and runs normal startup including index refresh. The update itself never starts or restarts the server, triggers indexing or edits FITS.

The operator and cache locks serialize participating writers through final verification. The updater keeps private copies of both original tables, stages downloads in private temporary storage and checks the pair offline with SALSA against cached leap seconds and DE430 in a separate interpreter. It rejects a shorter end date for either range. After importing changed entries separately through Astropy, a fresh interpreter verifies the actual cache with the worker's default SALSA call.

**Failures return nonzero.** Participating workers and offline checks take a shared lock while initializing. The updater holds the exclusive lock for publication, verification and rollback. Other cache writers and disk failures remain outside that protection. For transfer errors, failed verification or a pending recovery marker, follow [publication and recovery](archive-maintenance.md#publication-and-recovery).

#### Updating leap seconds

For an expired readable table run `./start_archive.sh update-leap-seconds`, then `./start_archive.sh check-astronomy`. This on-demand operation downloads only the leap-second file. It accepts a later expiry with identical historical offsets. The weekly IERS job leaves it alone. Compare expiry dates, check the offline result and save work before any requested reload. See the [resource lifecycle and monitoring guide](archive-maintenance.md#astronomy-resource-lifecycle).

### SSDDR automatic reduction

The usual locked sync installs the CPU runtime. The two factory models and manifest ship in the checkout and wheel. No separate installation, GPU, external inference service or change to the host, DNS, LAN configuration, archive or launch command is required. Workers verify the packaged checksums on first automatic use. If validation fails, restore the packaged files, check the locked environment and restart after saving work. Manual reduction and the other applications remain available.

In SSDDR use **Auto reduce selected** or **Reduce all**. New entries default to calibration on, with strict table coverage for automatic processing. Wait for the shared cache to populate before a calibrated batch. Only opt in to nearest endpoints when scientifically appropriate. **Resume reduction** opens the full editor. See the [operator and scientific guide](ssddr-online-automation.md) for cancellation, review and attribution.

One automatic batch reserves one of the 32 queue positions and processes at most one observation at a time. The default remains one science worker. Manual starts take priority and automatic workspaces rotate between observations. In-flight batches hold their private workspace idle lease. The service discards temporary work at shutdown. Budget for the existing 49 MiB reservation per observation plus transient work, uploads and exports. The [local CPU measurements](ssddr-online-automation-benchmarks.md) cover 200 repeated observations and 15 simultaneous signed sessions. They do not measure throughput on Dachstud.

## Operator settings

The launcher resolves its own directory, including when started through a symlink or from another directory. It reports the selected file and names the environment overrides. Settings take precedence in this order, highest first.

1. Explicit environment variables.
2. `configs/archive.conf` in the checkout.
3. `archive.conf` beside `start_archive.sh`.
4. `~/.config/rt4-pilot/archive.conf`.
5. Portable built-in defaults.

The first file found supplies all file settings. Even an empty file suppresses later files. An invalid or unreadable selected file stops the command. Without a file, an environment variable alone can supply the root, for example `RT4_ARCHIVE_ROOT=/path/to/fits_sources ./start_archive.sh`. One-command overrides expire with the command. Keep the same state directory for every lifecycle command.

| Variable | Default | Meaning |
| --- | --- | --- |
| `RT4_ARCHIVE_ROOT` | Required for start, restart and refresh | Readable, searchable FITS tree |
| `RT4_ARCHIVE_STATE` | `~/.local/state/rt4-pilot` | Dedicated operator-owned directory outside the tree |
| `RT4_ARCHIVE_HOST` | `127.0.0.1` | Literal bind address or `localhost` |
| `RT4_ARCHIVE_PORT` | `8090` | Decimal TCP port from 1 to 65535 |
| `RT4_ARCHIVE_REFRESH_INTERVAL` | `3600` | Seconds between automatic archive refreshes. Use `0` for startup and manual refresh only |
| `RT4_ARCHIVE_ALLOW_NETWORK` | `0` | Set to `1` to permit a non-loopback listener |
| `RT4_ARCHIVE_ALLOWED_HOSTS` | unset | Optional comma-separated exact DNS names accepted in the HTTP Host header |
| `RT4_ARCHIVE_ALLOWED_CIDRS` | unset | Optional comma-separated direct client networks. Requires network opt-in |
| `RT4_ARCHIVE_MAX_UPLOAD_FILES` | `3000` | Maximum files per archive import, an integer from 1 through 10000. The byte limits still apply. |
| `RT4_ARCHIVE_ALLOW_UPLOADS` | `0` | Set to `1` for [confirmed FITS imports](#optional-observation-imports) by every admitted client |
| `RT4_ARCHIVE_ALLOW_REPLACEMENTS` | `0` | Allow [versioned replacement](#optional-observation-replacement) by all admitted uploaders. Requires uploads. |
| `RT4_ARCHIVE_ALLOW_FLAG_WRITES` | `0` | Set to `1` for confirmed flag publication on the integrated live archive |
| `RT4_ARCHIVE_FLAG_WRITE_CIDRS` | unset | Optional additional restriction on writes by direct client IP. Omit to include every admitted client |

### Configuration and private state

The [example](../configs/archive.conf.example) documents all settings. Use one literal `KEY=value` per line and whole-line `#` comments. Omit unused keys. The parser rejects empty settings, unknown file keys and command substitution. Shell quoting and variable expansion are unsupported. A leading `~` in the root or state path expands to the serving account’s home directory.

**No `chmod 600` or matching file owner is required for `archive.conf`.** All three locations accept readable regular files, including hard links and symlinks to regular files. Broken links, directories and special files are invalid. The launcher never writes the file or changes its permissions or ownership. Keep secrets out of it. The administrator must protect the trusted checkout, file and any link targets against unauthorized changes. A change could expose a listener or select a different archive.

Use absolute root and state paths without symlink components. Keep a separate private state directory for each operator and archive, outside the FITS tree. The launcher sets umask 077 and creates missing state directories for startup. Existing state must be operator-owned and private (0700). PID records, locks, index and logs remain private, single-link regular files (0600). To move state, stop the old instance **before** changing the state setting.

## Trusted network access

**There is no user authentication or transport encryption.** Anyone with access can browse eligible observations, create workspaces and submit data. A party able to observe or modify HTTP traffic could obtain cookies, uploads or results. Use only a trusted, isolated network. **Binding to 0.0.0.0 exposes every IPv4 interface, including any public interface.** It imposes no LAN boundary. Prefer a specific interface and the smallest suitable client networks. There is no proxy or TLS configuration here.

To allow other computers on a trusted LAN, keep `RT4_ARCHIVE_ROOT` and replace the listener settings in `archive.conf`. Substitute your server’s actual IP address, approved client subnet and optional DNS name. Include the server’s own address in the subnet for readiness checks.

```ini
RT4_ARCHIVE_HOST=192.168.10.20
RT4_ARCHIVE_PORT=8090
RT4_ARCHIVE_ALLOW_NETWORK=1
RT4_ARCHIVE_ALLOWED_CIDRS=192.168.10.0/24
# RT4_ARCHIVE_ALLOWED_HOSTS=archive.example.org
```

Run `./start_archive.sh` for a new instance or `./start_archive.sh restart` to apply the change. With those example settings clients would open `http://192.168.10.20:8090/`. Opt-in alone leaves the bind address on loopback. Omitting CIDRs allows every reachable peer to use a network listener. Use canonical CIDR prefixes matching the listener’s IP family. For a single client use `/32` or `/128`. A wildcard selects an allowed local IPv4 address for the readiness probe, preferring 127.0.0.1. No peer gets an implicit allowlist exception.

The underlying foreground interface is `rt4fv --integrated --allow-network --host ADDRESS --allowed-cidrs NETWORKS` plus the [usual archive arguments](rt4-archive-pilot.md#integrated-rt4-prototype). The managed launcher supplies `--no-browser`, `--archive-root`, `--archive-index` and `--archive-enable-all`. No second HTTP service, debug server, administrative URL or system service is installed.

### Enable a DNS name on the existing pilot

The browser sends the name typed in the URL as the HTTP Host, even when DNS resolves it to an accepted IP. The pilot makes three independent checks.

* `RT4_ARCHIVE_HOST` (`--host`) selects the interface to bind. A non-loopback address still requires explicit network opt-in.
* `RT4_ARCHIVE_ALLOWED_HOSTS` (`--allowed-hosts`) adds exact DNS names to the accepted HTTP authorities. The port comes from the listener. Existing interface IPs remain available. Neither authorization nor the local readiness probe resolves these names.
* `RT4_ARCHIVE_ALLOWED_CIDRS` (`--allowed-cidrs`) limits direct client addresses, including clients using approved names. A Host header alone cannot establish client identity.

To accept a short name and a fully qualified name, use a single assignment such as `RT4_ARCHIVE_ALLOWED_HOSTS=archive,archive.example.org`. Replace these examples with names that resolve to the server for your clients. Keep the existing bind address, port and CIDRs. The equivalent foreground option is `--allowed-hosts archive,archive.example.org`. Names are case-insensitive. Surrounding spaces and duplicates are ignored. Use plain ASCII DNS labels without a trailing dot. Empty entries, wildcards, controls, IP addresses, URLs and explicit ports are invalid. Omitting the setting preserves the original Host policy.

Run `./start_archive.sh restart` after changing the list. Invalid names are rejected before stopping a verified running instance. Open the approved URL directly, for example `http://archive.example.org:8090/`. Use the same address for the whole session. The short name, FQDN and literal IP are separate browser origins even if they reach the same server.

### Request boundary and remaining risks

* One Waitress listener serves the integrated shell, viewer, reducer, downloads, handoffs and static assets. [The shared middleware](../src/rt4_online/network.py) checks the direct socket peer before dispatch to either Flask app. Forwarded addresses confer no permission. A disallowed peer gets HTTP 403.
* Host must match an accepted IP or explicit name and the listening port. Wildcard binds admit concrete local IPv4 addresses enumerated at startup. Remote peers cannot use loopback Host values. Restart after interface changes. Forwarded Host headers are ignored. Origin and Referer must agree with the actual request authority when present. Cross-origin Fetch Metadata signals are rejected, framing is same-origin only and the application grants no CORS access. A link from another site may therefore fail.
* Header checks supplement the existing CSRF checks. Separate signed, HttpOnly, SameSite Strict cookies scope viewer and reducer workspaces. FITS downloads require an owned, current reference. Single and bulk handoffs check both sessions, CSRF values, revisions and product currency before publishing. Cookies are shared across ports on the same host. Avoid unrelated, untrusted applications on that host.
* Network launches reject positional FITS paths and globs. HTTP clients can upload contents or select an eligible dataset ID. The server controls destinations, index publication and approvals. Opening uses existing integrity, resource and archived flag checks. Session exclusions are private. Existing FITS bytes remain immutable. Appending observations and publishing flag changes have separate opt-ins below.
* The existing viewer uses resource-aware memory, temporary disk and concurrency admission. It has no default fixed file, byte, sample or viewer idle limit. Integrated Waitress uses up to eight request threads and an effectively unbounded body ceiling by default. **Waitress can buffer requests before the WSGI network and application checks.** An allowlist cannot prevent connection or buffering exhaustion. Monitor disk and memory and restrict reachability to trusted users.
* SSDDR still enforces a 16 MiB RAW limit plus 64 KiB multipart overhead, 64 MiB expanded limit, 12 GiB workspace and 64 GiB server budgets, 32 waiting starts and one default science slot. See [the full queue and disk policy](ssddr-online.md#workspace-storage-and-the-reduction-queue). The standalone reducer's Waitress limits apply to its own listener.

## Optional observation imports

**Setting `RT4_ARCHIVE_ALLOW_UPLOADS=1` grants permanent FITS import capability to every client admitted to the pilot.** This includes [finalized products from SSDDR Online](archive-ingestion.md#direct-ssddr-staging). Both entry points require **Confirm addition** for additions. Replacements have a separate permission and confirmation. There is no separate upload allowlist. Uploads include the initial `flagged_obs.dat` for newly created bands. The flag-write switch and its optional CIDRs govern later flag edits. Leave uploads disabled on a read-only installation.

For an existing writable live pilot, add the upload switch to `archive.conf` or the launch environment. A minimal loopback configuration is

```ini
RT4_ARCHIVE_ROOT=/srv/rt4/fits_sources
RT4_ARCHIVE_ALLOW_UPLOADS=1
RT4_ARCHIVE_MAX_UPLOAD_FILES=3000
```

The file count is optional. Its default allows one selection of 3,000 normal RT4 observations. The importer queues the work automatically and presents a single review. Each original and expanded FITS must fit within 4 MiB. Up to 32 optional Desktop lists of at most 1 MiB each count towards the 256 MiB aggregate budget and have their own slots. These settings apply only to archive FITS imports.

Substitute the real absolute root. Use `./start_archive.sh restart` for a running pilot or `./start_archive.sh` if stopped. Review [filesystem requirements, limits and recovery](archive-ingestion.md) first. **Archive → Add observations…** stages reduced observations privately. Existing unambiguous datasets still use Ready. A new source or missing verified band requires one additional confirmation per OBJECT and transition. Check directory names and [assign each original flag list](archive-ingestion.md#importing-flagged_obsdat) before publishing. Existing lists cannot be replaced by import. See [source review and optional historical evidence](archive-ingestion.md#new-sources-and-missing-bands). An import immediately updates the catalogue. Explicitly reopen to replace an active dataset.

## Optional observation replacement

**Every admitted uploader can supersede existing observations when enabled.** Check the trusted network boundary, save active work, and budget for permanent history under `$RT4_ARCHIVE_STATE/index.zip.versions/`. Keep the same operator, archive, state and index. In the active configuration set

```ini
RT4_ARCHIVE_ALLOW_UPLOADS=1
RT4_ARCHIVE_ALLOW_REPLACEMENTS=1
```

Check environment overrides. Run `./start_archive.sh restart` and `./start_archive.sh status`. Choose **Add observations → Inspect** to compare eligible reductions. **Add all new** never replaces anything. A separate **Confirm replacement** saves every previous FITS before publication. Set the replacement switch back to `0` and restart to disable it. History stays private and is never purged automatically. See [failure handling and restoration](archive-replacement-a3-report.md#recovery-and-restoration).

## Optional operator flag writes

Permanent flag writes are disabled by default. **With `RT4_ARCHIVE_ALLOW_FLAG_WRITES=1` and no `RT4_ARCHIVE_FLAG_WRITE_CIDRS`, every client admitted to the pilot can publish flags on writable live datasets.** This does not change the listener, allowed networks or accepted hosts. Context-menu edits and **Use in session** stay local. Publication always requires confirmation in **Flags → Apply flags**.

On an existing pilot, add just the write switch to `archive.conf` or set it in the launch environment. A minimal configuration with the default loopback listener looks like this. Replace the root with your absolute archive path.

```ini
RT4_ARCHIVE_ROOT=/path/to/fits_sources
RT4_ARCHIVE_ALLOW_FLAG_WRITES=1
```

To restrict publication to one workstation on an existing LAN pilot, keep the current network configuration and use these two settings. The normal access policy must already admit the workstation.

```ini
RT4_ARCHIVE_ALLOW_FLAG_WRITES=1
RT4_ARCHIVE_FLAG_WRITE_CIDRS=192.168.10.42/32
```

List multiple direct client networks with commas. Empty values, malformed CIDRs and zero-length prefixes are rejected. To remove the extra restriction, omit the key from the selected file and unset the environment variable. Set the switch to `0` to return to session-only flagging. Apply changes with `./start_archive.sh restart` or `./start_archive.sh` if stopped.

**Every user sharing an authorized address can write.** A proxy, shared NAT or SSH forward can make multiple users appear to originate from one permitted host. Do not authorize such an address for untrusted users. The pilot has no login or TLS and ignores forwarded IPs. Protect the checkout, configuration, archive directories and private state. Use a single shared index for all publishers of a tree. The service needs permission to replace the sidecar in its directory and to publish the index in private state. Keep FITS protected against removal and modification by filesystem policy. Atomic replacement needs directory write permission, which may also allow a compromised process to rename other files there.

Startup refreshes the index. For a direct `rt4fv --integrated` live launch, refresh an older index once and append `--allow-flag-writes`. Optionally add `--flag-write-cidrs 192.168.10.42/32`. The application factory takes `ARCHIVE_ALLOW_FLAG_WRITES=True` and an optional `ARCHIVE_FLAG_WRITE_CIDRS` string, defaulting to `None`. See [flag behavior, recovery and verification](rt4-archive-pilot.md#session-and-permanent-flags).

## Transition changes

Startup reports the registry path and SHA-256. The [tracked YAML](../configs/transitions.yaml) supplies canonical transition labels, rest-frequency intervals in Hz and destination directories. [RT4-009](archive-transitions-rt4-009.md#dachstud-deployment) adds 13 settings. An external `RT4_ARCHIVE_TRANSITIONS_FILE` keeps its own rules until the operator updates it. See [configuration, migration and recovery](archive-configuration.md) before editing. The first startup refresh migrates older indexes. Keep `index.zip` and any recovery journals in place.

After a registry edit, run `./start_archive.sh refresh` or let the timer refresh it. The serving process retains the last valid catalogue if validation fails. Check `refresh.log` in the private state directory, correct the named entry and retry. A change to operator settings still requires a restart.

## Automatic archive refresh

The default installation needs no configuration change. Follow the [usual update procedure](#update-an-existing-pilot) once. Later archive refreshes preserve active sessions.

For a different schedule, set a positive whole number of seconds in `archive.conf` before starting or restarting. Environment overrides follow the same precedence as the other settings. For example, the following setting requests a scan every 15 minutes.

```ini
RT4_ARCHIVE_REFRESH_INTERVAL=900
```

Zero disables the timer. Empty, negative and non-integer values are invalid. Startup still performs its usual incremental scan and requires a successful result. The first automatic scan is due one interval after the integrated HTTP readiness check succeeds. The next interval starts when an attempt finishes. A successful `./start_archive.sh refresh` also resets the timer. Use this command for an immediate update. If a scan is already running, the command reports busy. There is no queue of missed scans.

One server thread waits on a monotonic clock. It starts one lower-priority Python process per scan and reaps it on completion or shutdown. Only the managed live launcher enables this timer. Direct viewer launches and pinned installations keep their existing behavior. Use the managed refresh command to reset the timer. A separate `rt4-archive-refresh` invocation uses the same scan lock but does not manage the timer.

Use `./start_archive.sh status` for the running interval, next estimated UTC time, current activity, last success, duration and most recent failure. The failure timestamp remains visible after recovery. Compare it with the last success. The private `refresh.json` holds this history. A failed scan leaves the previous catalogue available and the next automatic attempt scheduled. Check `refresh.log`, the mount, read permissions and free space. If the archive unexpectedly appears empty, restore the mount before retrying. To intentionally start over with an empty collection, use a fresh state directory after stopping the server.

For external transfers, stage a complete file under an unrecognized extension such as `.part` and rename it into place on the same filesystem. See the [transfer limitations](rt4-archive-pilot.md#refresh-index) and [local verification and benchmarks](archive-refresh-verification.md).

## Optional SQLite comparison on an isolated copy

The managed pilot always refreshes ZIP v2. Operators can add files while it is stopped. Transfer to a name ending in `.part` with rsync or scp, verify completion, then rename to the final FITS name on the same filesystem. A paused transfer directly to a final name can look like a stable invalid FITS. Check the mount and finish transfers before comparing indexes.

On a separate test tree with private state and a copy of the transition YAML, run `./start_archive.sh index init` once for a new database and `./start_archive.sh index build` for the initial projection or a one-time upgrade from B5 evidence to format 3. After each successful startup, manual or automatic ZIP refresh, run `./start_archive.sh index refresh` and `./start_archive.sh index compare-reads` while inputs are stable. Expect `equivalent`. With the timer disabled, run `./start_archive.sh refresh` explicitly after changes. Shadow commands share the scan lock and leave the timer and `refresh.json` alone. A busy result calls for a later retry.

Follow [B5.5 validation and fallback](rt4-078/b5.5.md) before testing. Keep a verified B5 backup with the previous software. Use `index verify` for an explicit full check, `index compare` for ZIP equivalence and `index compare-reads` for application behavior. A refresh reports `validation=certified` or `validation=full`. Missing local verification evidence can make the next run slower. Never transfer `db/archive.db.verified` or edit it by hand. Keep SQLite journals with their database. Stop the comparison on any unexplained difference. The web service needs no SQLite initialization.

## Lifecycle and refresh

| Command | Effect |
| --- | --- |
| `./start_archive.sh` or `./start_archive.sh start` | Check settings, root, port and ownership, prepare astronomy, refresh the index and start in the background |
| `./start_archive.sh status` | Verify process identity, listener and integrated HTTP response. Report refresh status and offline astronomy separately. Exit status tracks HTTP readiness |
| `./start_archive.sh setup-astronomy` | Repair missing or invalid cache inputs and verify offline. Exit nonzero on failure |
| `./start_archive.sh update-astronomy` | Force IERS A and B downloads, check coverage and verify offline. Requires a valid cache |
| `./start_archive.sh update-leap-seconds` | Refresh only the leap-second table on demand and verify offline. A readable expired table is accepted as the starting point |
| `./start_archive.sh check-astronomy` | Read-only offline SALSA check. Exit 0 on success, nonzero if unavailable |
| `./start_archive.sh refresh` | Scan immediately and publish changes without restarting |
| `./start_archive.sh logs` | Follow both logs across rotations. Ctrl+C stops following |
| `./start_archive.sh restart` | Stop a verified instance and start again. Active sessions are lost |
| `./start_archive.sh stop` | Send SIGTERM to the verified process and wait up to 15 seconds |

Start, restart and refresh require an existing, readable archive. Status, stop, log following and the read-only astronomy check work without a configured root. Astronomy repair and update use the running server's recorded root or, when stopped, the configured path to keep the cache outside the FITS tree. Both work while the archive is offline.

Restart checks the configuration, root, state and requested listener before stopping a verified instance. A different archive needs its own state directory. A successful preflight cannot guarantee that a later refresh, bind or readiness check will succeed. Save active work first.

Wait for startup to finish before disconnecting. The controller creates a detached session with closed terminal input. Ordinary terminal disconnects leave the server running where account policy permits. Logout policies can still terminate processes. There is no boot startup or crash supervisor. A stopped process loses its viewer and reduction sessions. Download important products first. The managed reducer creates private run directories under `$RT4_ARCHIVE_STATE/ssddr-online/workspaces` and cleans them up on orderly shutdown.

The launcher serializes lifecycle operations with `operation.lock`. The child retains `server.lock` for its lifetime. Its private `rt4fv.pid` record contains the PID, process creation time, launch arguments and lock descriptor. Control operations validate the UID, start time, arguments, state index and inherited lock. Stop pins the process with a pidfd and rechecks identity before signaling. A port number or a stale PID alone cannot authorize a signal.

Startup tests a bind before scanning. After spawning, it retries for 60 seconds with individually bounded Python HTTP probes. Readiness requires HTTP 200, the active live Archive and both embedded modules, plus a listening socket on the requested address and port owned by the child. Failed readiness stops the new child. No curl, tmux or screen is required.

Startup and refresh call the same [live index publisher](../src/rt4_online/archive_live.py) as `rt4-archive-refresh`. It reuses unchanged observations and atomically replaces `index.zip` only after a complete scan. A failed scan retains the last good generation and fails the command. Startup never falls back to serving an older generation. A running server continues serving its last good index after a failed refresh.

Return to Archive or click its active tab to fetch the latest catalogue. The search, source and band stay selected when available. Review occurrences and withheld datasets remain excluded. The viewer keeps its decoded observations, selection, zoom, analyses and pending flags. SSDDR uploads, decisions, queue and products stay in the same sessions. Opening a dataset explicitly uses the latest published membership and replaces the current viewer workspace. Reconcile local flags before reopening. See [live index grouping and flags](rt4-archive-pilot.md#live-observational-archive).

## Private logs

The launcher reports the index and log paths. Under the state directory, each UTF-8 log rotates at 5 MiB and retains up to four previous files (`.1` through `.4`). Budget about 50 MiB total for both logs. Use the built-in rotation.

* `refresh.log` records UTC start time, trigger (`startup`, `manual` or `automatic`), Git revision, interpreter, process ID and elapsed seconds. Completed scans include process CPU seconds and peak RSS in KiB, discovered, scanned and reused FITS counts, additions, modifications, removals, flag changes, eligible datasets, review and withheld counts, publication result and ZIP publication time. A failed attempt reports the reason. Counts are unavailable when discovery cannot finish. It also records astronomy setup and update attempts, sizes, validation results and failures. Read-only astronomy checks write no logs.
* `rt4fv.log` records UTC startup, revision, Python, PID, mode, listener, Waitress thread count and orderly shutdown. It includes FITS load timings, archive-open, viewer upload, RAW validation and handoff outcomes, preparation times and Flask error responses including queue or resource rejections. For example, look for `main.open_archive`, `review_add`, `handoff_single`, `handoff_bulk` and status 429 or 507.
* Import review, request, completion, rejection and recovery events carry transaction identifiers and counts. Check both logs for recovery after interruption. See [the import guide](archive-ingestion.md#publication-and-recovery).
* Each successful flag publication adds an `archive_flags_published` entry to `rt4fv.log` with the UTC timestamp, direct client IP, stable archive dataset ID, observing band, added exclusions, restored observations and resulting exclusion count. Direct CLI launches without a managed log write these events to standard error.
* The application logs registered endpoint names and status codes. Unexpected exceptions retain the type and up to six file basenames, functions and line numbers. Raw exception text, URLs, request headers and bodies, credentials, cookies, product references, filenames and samples are excluded. Standard output and error from the running app and workers pass through a classifier for known diagnostics. Unknown free text is discarded. Very early import failures can precede logging. Keep the controller's terminal error when troubleshooting.
* These are operational logs. They do not trace every reduction step, identify individual observers or constitute an access log. Requests rejected before Flask dispatch, including middleware denials, may have no entry. A sudden process death may lack a shutdown record.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Missing environment, wrong Python or missing `replace` | Run the explicit migration above. Verify the repository `.venv` and both `rt4fv` and `rt4-archive-refresh` scripts. |
| Archive root is not configured | Check the selected file and environment overrides printed by the launcher. Set `RT4_ARCHIVE_ROOT` explicitly. A local file suppresses every setting in the legacy file. |
| Root or state rejected | Check the absolute paths, ownership, permissions and symlink components. Keep the root readable and state private and separate. Use a fresh state location for a different root. |
| Port busy or bind failure | Inspect `ss -ltn 'sport = :8090'` and the selected local address. Leave unrelated listeners alone. |
| Already running, busy or stale record | Check `status`, the configured state directory and any operation in progress. A stale record can be superseded on start when the server lock is free. Never delete a lock to bypass a live instance. |
| Refresh failure | Check `refresh.log`, read permissions and free space. Correct the cause and retry `refresh` or `start`. |
| HTTP 400 Invalid Host | Check the exact hostname and port in the URL. List each approved name separately, check environment overrides and restart after changes. DNS resolution alone grants no permission. |
| HTTP 403 | Check the direct peer against the CIDRs. Enter the URL directly and stay on one origin. For a rejected action check the owning session and CSRF credentials. |
| Probe failure | Check the literal address, port, access to the child in `/proc` and `rt4fv.log`. Include a permitted local probe address. |
| RAW preparation fails | Run `check-astronomy` as the serving account. For missing or invalid inputs run `setup-astronomy`. For a cache metadata or permission error inspect the reported cache and its ownership before retrying. Verify mode and BBCs for the observation. Calibration retrieval has separate cache and connectivity requirements. |
| Session disappears after logout | Check host policy with the operator. There is no automatic login-session exemption. |

## Portable configuration verification on 20 December 2026

The locked Python 3.13.18 suite passed **303 tests** with `uv run --offline --locked python -m pytest -q -rs`. All three Node test files passed. The [launcher regressions](../tests/test_pilot.py) used disposable homes, checkouts, caches, state directories and FITS copies.

* A symlink to the launcher invoked from a different directory selected the checkout’s 0664 file over both a conflicting legacy file and an invalid file in the caller’s directory. With only `RT4_ARCHIVE_ROOT` specified, the integrated application indexed one FITS file and passed readiness on `127.0.0.1:8090`. It retained its PID through invalid restarts, reported status with the root setting removed and stopped with the archive offline.
* Tests covered 0600, 0640, 0644 and 0664 settings, simulated different ownership, symlinks, hard links, unreadable and malformed files, directories, a FIFO and a local socket. Separate checks retained private runtime permissions, verified PID ownership, exercised LAN and DNS rules and confirmed Git ignores the operator file.
* Separate offline pip and uv wheel installs with locked dependencies passed dependency checks, refreshed one copied FITS file and followed logs without a root setting. Tests used local loopback and simulated network settings. No remote deployment or operator data was involved.

## Local verification on 19 December 2026

All measurements below came from the local Linux checkout based on `197531c7257e` with these changes. No remote deployment, real LAN listener, server login or live calibration download was tested. The local archive and sibling RAW fixtures were read-only inputs. Test environments, deployment copy, index, logs and workspaces used private disposable directories under the ignored `build/` tree. Existing operator state and the development virtual environment were left intact.

* uv 0.13.10 installed a private Python 3.13.18. Fresh `uv sync --locked` selected 3.13.18. Separate Python 3.11.18 environments migrated with the explicit procedure and with ordinary locked sync. The launcher interpreter exposed `TarInfo.replace`. Python 3.14 was rejected by the managed launcher. Installed versions included SALSA 0.2.2, Flask 3.1.3, Waitress 3.0.2, fitsio 1.4.2 and psutil 7.2.2. The 0.2.0 wheel passed pip and uv dependency, import and route checks in separate 3.13 environments with locked dependencies.
* With an explicitly configured local FITS archive and a private `RT4_ARCHIVE_STATE`, the default command served a single `127.0.0.1:8090` socket. First startup took 117.80 s including 115.024 s for 59,336 scanned FITS, zero reused. The live refresh during viewing took 3.582 s, zero rescanned and 59,336 reused. The generation had 56,622 candidate occurrences, 401 eligible datasets in 331 source rows, 2,714 review files, 35 flag review items and zero withheld datasets. Separate fixture tests covered withheld entries.
* Firefox 162.0 matched the landing page's full dataset ID set to the index. G107 M opened 3,338 active observations with one archived exclusion, Cep A M opened 1,548 with seven. Logged FITS loading times were 6.374 s and 3.031 s on the first run. The G107 revision and interactive selection survived refresh. The managed launch, archive opens and handoff passed again on a warm index.
* A genuine `g30p398_20160517.tar.bz2` passed upload validation, uncalibrated reduction and single-result handoff. The first handoff took 0.014 s server-side. The Firefox regression compared UTC MJD, native velocities and 2,048 samples per polarization against a direct FITS load. Other checks covered pinned and live archive modes, session-only flags, separate browser sessions, private downloads, bulk transfer, stale products, standalone glob, uploads and reducer downloads. External calibration traffic was blocked for the managed run. Local astronomy data were available.
* A disposable Linux network namespace created with `unshare --user --map-root-user --net` had only loopback and synthetic addresses 192.0.2.10 and 192.0.2.20. Both `--host 192.0.2.10` and `--host 0.0.0.0` with `--allow-network --allowed-cidrs 192.0.2.10/32` passed readiness, status, single-listener and stop checks. Direct HTTP probes across all three modules and static assets returned 200 from .10, 403 from .20 even with forged forwarding headers, 400 for a foreign Host and 403 for foreign origins. The regression suite also rejected malformed CIDRs and missing opt-in.
* [Launcher tests](../tests/test_pilot.py) covered missing environment and root, occupied port before scanning, conflicting operations, stale PID, duplicate start, refresh, restart, stop, a wrong HTTP service, forced readiness timeout and failed scan. A restricted PATH contained no curl. Mode 0600 logs survived restart. Crossing 5 MiB with the server running produced a backup and further events in the new log. Synthetic cookie, authorization, CSRF, identifier, filename and exception payloads stayed out of the logs. All test listeners were stopped.

The final Python run passed **237 tests in 26.53 s**. All three JavaScript tests passed under Node 22.23.4. The following are the regression invocations from the checkout, with the private 3.13 environment selected and the archive paths set as above. The archive test additionally requires the existing local pinned manifest and approvals. The Firefox tests use the sibling SALSA fixtures and local astronomy cache.

```sh
uv run --locked python -m pytest -q -p no:cacheprovider
node --test tests/*.test.cjs
uv run --locked python tests/browser_smoke.py
uv run --locked python tests/browser_archive.py \
  --root "$RT4_ARCHIVE_ROOT" --live-index "$RT4_ARCHIVE_STATE/index.zip" \
  --manifest build/rt4-archive-flags/manifest.json --approvals build/operator-approvals.json \
  --raw ../ncu-salsa-rt4/tests/data/archives/g30p398_20160517.tar.bz2
uv run --locked python tests/browser_ssddr_bulk.py
uv run --locked python tests/browser_ssddr_controls.py
uv run --locked python tests/browser_ssddr_baseline.py
```

## Automatic astronomy verification

Local Linux tests on 19 December 2026 used Python 3.13.18, Astropy 8.0.1, astropy-iers-data 0.2026.7.27.0.56.29 and the locked SALSA 0.2.2 revision. The test checkout used private temporary state and cache directories. The operator's existing cache, FITS tree and any existing listener were left alone.

A timed `./start_archive.sh setup-astronomy` against an empty cache took **149.51 seconds** including transfer, SALSA validation, Astropy cache import and offline verification in a fresh process. The official sources delivered the following sizes in that run.

| Resource | Bytes |
| --- | ---: |
| IERS A | 3,784,440 |
| IERS B | 5,190,810 |
| Leap seconds | 1,352 |
| JPL DE430 | 119,741,440 |

The four objects plus Astropy URL metadata used 128,718,272 logical bytes and 128,741,376 allocated bytes on the test filesystem. DE430 was downloaded once. SALSA reported UT1 MJD 41684–61763, polar motion MJD 37665–61363 and leap-second expiry on 28 June 2027. These describe the tested cache only.

* In a network namespace with only loopback, warm `setup-astronomy` took 1.958 s, `check-astronomy` took 1.782 s and a complete warm start with five small FITS took 2.563 s. Status, restart and stop passed on the isolated 127.0.0.1:8090. A separate Python audit hook counted **zero** URL requests, DNS lookups and socket connects during warm astronomy setup. The SALSA verification itself took 0.607 s in that run. Calibration traffic is independent.
* [Cache tests](../tests/test_astronomy.py) covered missing, partial and corrupted data, repeated use, failed or interrupted transfers, validation before replacement, stale warnings, competing initialization and explicit snapshot selection. An additional real SALSA check repaired a damaged IERS A and missing kernel from local copies of the verified downloads. An explicit five-file snapshot also prepared a genuine RAW successfully. The [launcher tests](../tests/test_pilot.py) verified a failing read-only check on an empty cache, private setup diagnostics, continued HTTP service when offline with missing resources and separate readiness reports.
* The host's port 8090 was occupied. A managed pilot on a free loopback port served Firefox 162.0 using the automatically populated cache. The genuine frequency-switch archive `g30p398_20160517.tar.bz2` completed uncalibrated reduction and handoff. The standalone and integrated Firefox control and baseline regressions passed. The integrated comparison with the direct FITS matched UTC MJD 57525.98121527778 and all 2,048 velocities and samples per polarization. The explicit snapshot test emitted numerical runtime warnings from the existing SALSA scan code and completed successfully.
* `uv run --locked python -m pytest -q -p no:cacheprovider` passed **241 tests** after a test-only fix to await the second session's queued preparation before teardown. The Firefox commands were `uv run --locked python tests/browser_ssddr_controls.py` and `uv run --locked python tests/browser_ssddr_baseline.py`. Separate pip and uv wheel installations passed dependency and offline initialization checks.

These checks cover the local environment. The serving account's network access, storage and actual resource coverage on Dachstud still need operator verification.

## Local DNS hostname verification

On 19 December 2026 the full Python 3.13 suite passed **271 tests** with `uv run --locked python -m pytest -q -p no:cacheprovider`. The [pilot tests](../tests/test_pilot.py) cover config precedence, DNS-free matching, invalid entries, an unconfigured launcher rejecting a new name, a failed restart preserving the current process and a successful config-only restart. Separate pip and uv wheel installations passed dependency, CLI and Host checks.

The managed launcher ran in an isolated Linux network namespace containing only loopback and synthetic addresses. Waitress accepted the literal IP, `dachstud:8090`, mixed case and the illustrative FQDN with HTTP 200. Unlisted names, suffixes, malformed authorities and wrong ports returned 400. A denied peer and requests using another approved origin in Origin or Referer returned 403. Forwarding headers changed no decision. The probes sent the names as HTTP headers over connections to a synthetic IP.

Firefox 162.0 mapped `rt4-pilot.test` to loopback in a disposable profile. Archive, RT4SV++ Online, SSDDR Online, static assets, a spectrum export, a FITS download and single and bulk handoffs stayed on the named origin. The bulk test also checked independent sessions and stale products. No institutional DNS or remote server was used.
