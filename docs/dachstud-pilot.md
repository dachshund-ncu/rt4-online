# Integrated RT4 archive pilot on Linux

## Operator quick start for Dachstud

Run these commands as the operator in the root of the deployed checkout. The default assumes the FITS root below is readable and there is no LAN override. For the first setup or a migration from Python 3.11 use the explicit interpreter selection.

```sh
uv python install 3.13
uv sync --locked --python 3.13
./start_archive.sh
./start_archive.sh status
```

For a fresh checkout with uv and Python 3.13 available the ordinary workflow is enough.

```sh
uv sync --locked
./start_archive.sh
```

Wait for **SSDDR offline astronomy initialization verified** and **Archive ready**. The first launch may take several minutes while it downloads the astronomy data and builds the archive index. Open <http://127.0.0.1:8090/> on the server. Archive is the landing page. RT4SV++ Online and SSDDR Online share that listener. A remote browser's loopback address belongs to the browser's own computer. See [trusted network access](#trusted-network-access) before enabling remote users.

### Update an existing pilot

After the maintainer has published the changes to the deployment branch, run the following from the existing checkout as the same operator. Check that the working tree is clean and save any active reductions first. Stopping loses active sessions. Retain the existing private configuration and any exported launch settings.

```sh
git pull --ff-only
uv sync --locked --python 3.13
./start_archive.sh restart
```

Wait for each command to succeed before continuing. Restart clears batch progress and temporary reductions. The normal start performs astronomy setup. To confirm the scientific result separately for monitoring, use `./start_archive.sh check-astronomy`.

## Prerequisites and migration

Use an unprivileged Linux account with Bash, a local filesystem supporting advisory locks, access to its own processes in `/proc`, and Linux process file descriptors (`pidfd_open`, normally Linux 5.3 or later). Use Git for revision reporting, uv for setup and GNU core utilities including `tail` for log following. The initial sync requires the locked Git dependencies and package artifacts or a populated uv cache. The operator needs free disk space for the index, temporary generation, workspaces, upload buffering and caches.

The package allows Python 3.11 and newer. That range previously allowed uv to select an interpreter where SALSA's checked tar member lacked `TarInfo.replace`. RAW validation failed while canonicalizing a member name. The repository [Python pin](../.python-version) selects 3.13 for uv. The [launcher](../start_archive.sh) checks the repository environment, interpreter version, method and console scripts before indexing. The direct integrated CLI checks for the method. The lockfile now includes CPU ONNX Runtime. The package range, standalone viewer support and SALSA revision `f4bac30279d120b29acb9d840cd32f215eccd5a5` are unchanged.

For a Python migration, stop any existing service using its own launcher before replacing its environment. Deactivate other virtual environments and unset conflicting uv interpreter or project environment overrides. Run the first command block above. uv can recreate the repository's `.venv` without changing the system Python. The launcher always uses that checkout's `.venv`, regardless of the calling directory. It never syncs at startup.

### SSDDR astronomy and calibration

Every managed start and restart checks the port and ownership, then runs [astronomy setup](../src/rt4_simple_fits_viewer/astronomy.py) before publishing the archive index and starting Waitress. The launcher uses the serving account, the checkout's Python 3.13 environment and the same Astropy configuration as the SSDDR preparation worker. A separate process keeps the astronomy tables out of the web server and archive scanner.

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

### SSDDR automatic reduction

The usual locked sync installs the CPU runtime. The two factory models and manifest ship in the checkout and wheel. No separate installation, GPU, external inference service or change to the host, DNS, LAN configuration, archive or launch command is required. Workers verify the packaged checksums on first automatic use. If validation fails, restore the packaged files, check the locked environment and restart after saving work. Manual reduction and the other applications remain available.

In SSDDR use **Auto reduce selected** or **Reduce all**. New entries default to calibration on, with strict table coverage for automatic processing. Wait for the shared cache to populate before a calibrated batch. Only opt in to nearest endpoints when scientifically appropriate. **Resume reduction** opens the full editor. See the [operator and scientific guide](ssddr-online-automation.md) for cancellation, review and attribution.

One automatic batch reserves one of the 32 queue positions and processes at most one observation at a time. The default remains one science worker. Manual starts take priority and automatic workspaces rotate between observations. In-flight batches hold their private workspace idle lease. The service discards temporary work at shutdown. Budget for the existing 49 MiB reservation per observation plus transient work, uploads and exports. The [local CPU measurements](ssddr-online-automation-benchmarks.md) cover 200 repeated observations and 15 simultaneous signed sessions. They do not measure throughput on Dachstud.

## Operator settings

Environment variables override the optional private file, then the built-in defaults apply.

| Variable | Default | Meaning |
| --- | --- | --- |
| `RT4_ARCHIVE_ROOT` | `/home/mdurjasz/git/maser-archive-dashboard/metvar_archive/fits_sources` | Readable, searchable FITS tree |
| `RT4_ARCHIVE_STATE` | `~/.local/state/rt4-pilot` | Dedicated operator-owned directory outside the tree |
| `RT4_ARCHIVE_HOST` | `127.0.0.1` | Literal bind address or `localhost` |
| `RT4_ARCHIVE_PORT` | `8090` | Decimal TCP port from 1 to 65535 |
| `RT4_ARCHIVE_ALLOW_NETWORK` | `0` | Set to `1` to permit a non-loopback listener |
| `RT4_ARCHIVE_ALLOWED_HOSTS` | unset | Optional comma-separated exact DNS names accepted in the HTTP Host header |
| `RT4_ARCHIVE_ALLOWED_CIDRS` | unset | Optional comma-separated direct client networks. Requires network opt-in |

Use absolute root and state directories without symlink components. A leading `~` expands to the home directory. Keep a separate state directory per root. The launcher sets umask 077 and creates missing state directories. Existing state must be private (0700), with owner-only regular files (0600). Keep the same state setting across commands.

To install the [example configuration](../rt4-pilot.conf.example) once without overwriting an existing file, run the following in the checkout.

```sh
umask 077
mkdir -p "$HOME/.config/rt4-pilot"
config="$HOME/.config/rt4-pilot/archive.conf"
if [ ! -e "$config" ] && [ ! -L "$config" ]; then
    install -m 600 rt4-pilot.conf.example "$config"
fi
```

Edit that file as its owner. Use one literal `KEY=value` per line and whole-line `#` comments. Replace existing assignments. Omit unused keys. The parser rejects empty settings and unknown file keys. It executes no shell code and does no shell quoting or variable substitution. Use `./start_archive.sh restart` after changing listener settings. To move state, stop the old instance **before** changing the state setting.

## Trusted network access

**There is no user authentication or transport encryption.** Anyone with access can browse eligible observations, create workspaces and submit data. A party able to observe or modify HTTP traffic could obtain cookies, uploads or results. Use only a trusted, isolated network. **Binding to 0.0.0.0 exposes every IPv4 interface, including any public interface.** It imposes no LAN boundary. Prefer a specific interface and the smallest suitable client networks. There is no proxy or TLS configuration here.

The old operator script requested a wildcard while the integrated CLI required loopback. Now both the script and CLI default to loopback. Granting permission alone leaves the bind address unchanged. For a specific interface, replace both example addresses with the actual listener IP and trusted subnet. Use `start` instead of `restart` for a stopped instance if preferred.

```sh
RT4_ARCHIVE_ALLOW_NETWORK=1 \
RT4_ARCHIVE_HOST=192.168.10.20 \
RT4_ARCHIVE_ALLOWED_CIDRS=192.168.10.0/24 \
./start_archive.sh restart
```

With those example settings clients would open `http://192.168.10.20:8090/`. Enter the URL directly or use a bookmark. For a deliberately chosen wildcard, the following example allows a loopback probe and one example subnet. Replace that subnet before use.

```sh
RT4_ARCHIVE_ALLOW_NETWORK=1 \
RT4_ARCHIVE_HOST=0.0.0.0 \
RT4_ARCHIVE_ALLOWED_CIDRS=127.0.0.1/32,192.168.10.0/24 \
./start_archive.sh restart
```

The same assignments can go in the private file without backslashes. One-shot environment settings do not persist across later starts. With the CIDR list omitted every reachable peer can use a network listener. Use canonical CIDR prefixes with network bits only, matching the listener's IP family. For a single client use `/32` or `/128`. Include the server's own bind address in the allowed networks for the local probe. A wildcard selects an allowed local IPv4 address, preferring 127.0.0.1. No peer gets an implicit allowlist exception.

The underlying foreground interface is `rt4fv --integrated --allow-network --host ADDRESS --allowed-cidrs NETWORKS` plus the [usual archive arguments](rt4-archive-pilot.md#integrated-rt4-prototype). The managed launcher supplies `--no-browser`, `--archive-root`, `--archive-index` and `--archive-enable-all`. No second HTTP service, debug server, administrative URL or system service is installed.

### Enable a DNS name on the existing pilot

The browser sends the name typed in the URL as the HTTP Host, even when DNS resolves it to an accepted IP. The pilot makes three independent checks.

* `RT4_ARCHIVE_HOST` (`--host`) selects the interface to bind. A non-loopback address still requires explicit network opt-in.
* `RT4_ARCHIVE_ALLOWED_HOSTS` (`--allowed-hosts`) adds exact DNS names to the accepted HTTP authorities. The port comes from the listener. Existing interface IPs remain available. Neither authorization nor the local readiness probe resolves these names.
* `RT4_ARCHIVE_ALLOWED_CIDRS` (`--allowed-cidrs`) limits direct client addresses, including clients using approved names. A Host header alone cannot establish client identity.

For a pilot already using the wildcard on port 8090, the relevant lines of `~/.config/rt4-pilot/archive.conf` can look like this. Keep the existing CIDRs and other settings. If using a specific interface, keep that address.

```ini
RT4_ARCHIVE_ALLOW_NETWORK=1
RT4_ARCHIVE_HOST=0.0.0.0
RT4_ARCHIVE_PORT=8090
RT4_ARCHIVE_ALLOWED_HOSTS=dachstud
```

For both a short name and a fully qualified name, use a single assignment such as `RT4_ARCHIVE_ALLOWED_HOSTS=dachstud,dachstud.example.org`. Replace the illustrative FQDN with the real approved name. The equivalent foreground option is `--allowed-hosts dachstud,dachstud.example.org`. Names are case-insensitive. Surrounding spaces and duplicates are ignored. Use plain ASCII DNS labels without a trailing dot. Empty entries, wildcards, controls, IP addresses, URLs and explicit ports are invalid. Omitting the setting preserves the original Host policy.

For **this hostname-only update**, once the patch is on the tracked branch, run the following from the clean, already synced checkout as the serving account. Save active work first. This update changes no dependencies. Keep the existing network and state settings in effect. The commands add a hostname setting only if one is missing. To change an existing list, edit its assignment instead.

```sh
git status --short
git pull --ff-only
umask 077
mkdir -p "$HOME/.config/rt4-pilot"
config="$HOME/.config/rt4-pilot/archive.conf"
unset RT4_ARCHIVE_ALLOWED_HOSTS
if ! grep -qs '^[[:space:]]*RT4_ARCHIVE_ALLOWED_HOSTS=' "$config"; then
    printf '\nRT4_ARCHIVE_ALLOWED_HOSTS=dachstud\n' >> "$config"
fi
./start_archive.sh restart
./start_archive.sh status
```

Environment settings take precedence over the file. Subsequent hostname changes require only `./start_archive.sh restart`. Invalid names are rejected before stopping a verified running instance. Open `http://dachstud:8090/` directly from an allowed client whose resolver knows that name. Use the same address for the whole session. The short name, FQDN and literal IP are separate browser origins even if they reach the same server.

### Request boundary and remaining risks

* One Waitress listener serves the integrated shell, viewer, reducer, downloads, handoffs and static assets. [The shared middleware](../src/rt4_simple_fits_viewer/network.py) checks the direct socket peer before dispatch to either Flask app. Forwarded addresses confer no permission. A disallowed peer gets HTTP 403.
* Host must match an accepted IP or explicit name and the listening port. Wildcard binds admit concrete local IPv4 addresses enumerated at startup. Remote peers cannot use loopback Host values. Restart after interface changes. Forwarded Host headers are ignored. Origin and Referer must agree with the actual request authority when present. Cross-origin Fetch Metadata signals are rejected, framing is same-origin only and the application grants no CORS access. A link from another site may therefore fail.
* Header checks supplement the existing CSRF checks. Separate signed, HttpOnly, SameSite Strict cookies scope viewer and reducer workspaces. FITS downloads require an owned, current reference. Single and bulk handoffs check both sessions, CSRF values, revisions and product currency before publishing. Cookies are shared across ports on the same host. Avoid unrelated, untrusted applications on that host.
* Network launches reject positional FITS paths and globs. HTTP clients can upload contents or select an eligible dataset ID. They cannot choose filesystem paths, rebuild the index or change approvals. Opening uses existing integrity, resource and archived flag checks. Flag overrides are private to the viewer revision. The source FITS and sidecars remain read-only.
* The existing viewer uses resource-aware memory, temporary disk and concurrency admission. It has no default fixed file, byte, sample or viewer idle limit. Integrated Waitress uses up to eight request threads and an effectively unbounded body ceiling by default. **Waitress can buffer requests before the WSGI network and application checks.** An allowlist cannot prevent connection or buffering exhaustion. Monitor disk and memory and restrict reachability to trusted users.
* SSDDR still enforces a 16 MiB RAW limit plus 64 KiB multipart overhead, 64 MiB expanded limit, 12 GiB workspace and 64 GiB server budgets, 32 waiting starts and one default science slot. See [the full queue and disk policy](ssddr-online.md#workspace-storage-and-the-reduction-queue). The standalone reducer's Waitress limits apply to its own listener.

## Lifecycle and refresh

| Command | Effect |
| --- | --- |
| `./start_archive.sh` or `./start_archive.sh start` | Check settings, root, port and ownership, prepare astronomy, refresh the index and start in the background |
| `./start_archive.sh status` | Verify process identity, listener and integrated HTTP response and report offline astronomy separately. Exit status tracks HTTP readiness |
| `./start_archive.sh setup-astronomy` | Repair missing or invalid cache inputs and verify offline. Exit nonzero on failure |
| `./start_archive.sh check-astronomy` | Read-only offline SALSA check. Exit 0 on success, nonzero if unavailable |
| `./start_archive.sh refresh` | Publish an updated live index without restarting |
| `./start_archive.sh logs` | Follow both logs across rotations. Ctrl+C stops following |
| `./start_archive.sh restart` | Stop a verified instance and start again. Active sessions are lost |
| `./start_archive.sh stop` | Send SIGTERM to the verified process and wait up to 15 seconds |

Wait for startup to finish before disconnecting. The controller creates a detached session with closed terminal input. Ordinary terminal disconnects leave the server running where account policy permits. Logout policies can still terminate processes. There is no boot startup or crash supervisor. A stopped process loses its viewer and reduction sessions. Download important products first. The managed reducer creates private run directories under `$RT4_ARCHIVE_STATE/ssddr-online/workspaces` and cleans them up on orderly shutdown.

The launcher serializes lifecycle operations with `operation.lock`. The child retains `server.lock` for its lifetime. Its private `rt4fv.pid` record contains the PID, process creation time, launch arguments and lock descriptor. Control operations validate the UID, start time, arguments, state index and inherited lock. Stop pins the process with a pidfd and rechecks identity before signaling. A port number or a stale PID alone cannot authorize a signal.

Startup tests a bind before scanning. After spawning, it retries for 60 seconds with individually bounded Python HTTP probes. Readiness requires HTTP 200, the active live Archive and both embedded modules, plus a listening socket on the requested address and port owned by the child. Failed readiness stops the new child. No curl, tmux or screen is required.

Startup and refresh call the same [live index publisher](../src/rt4_simple_fits_viewer/archive_live.py) as `rt4-archive-refresh`. It reuses unchanged observations and atomically replaces `index.zip` only after a complete scan. A failed scan retains the last good generation and fails the command. Startup never falls back to serving an older generation. A running server continues serving its last good index after a failed refresh. No watcher runs.

Return to Archive after a successful refresh. All eligible datasets in the current generation appear automatically. Review occurrences and withheld datasets remain excluded. An open viewer keeps its existing membership and flag overrides. Opening again uses the new generation. See [live index grouping and flags](rt4-archive-pilot.md#live-observational-archive).

## Private logs

The launcher reports the index and log paths. Under the state directory, each UTF-8 log rotates at 5 MiB and retains up to four previous files (`.1` through `.4`). Budget about 50 MiB total for both logs. Use the built-in rotation.

* `refresh.log` records UTC start time, Git revision, interpreter, elapsed seconds, scan and reuse counts, eligible datasets, review, flag issues and withheld totals or failure diagnostics. It also records astronomy setup attempts, sizes, validation results and failures. Read-only astronomy checks write no logs.
* `rt4fv.log` records UTC startup, revision, Python, PID, mode, listener, Waitress thread count and orderly shutdown. It includes FITS load timings, archive-open, viewer upload, RAW validation and handoff outcomes, preparation times and Flask error responses including queue or resource rejections. For example, look for `main.open_archive`, `review_add`, `handoff_single`, `handoff_bulk` and status 429 or 507.
* The application logs registered endpoint names and status codes. Unexpected exceptions retain the type and up to six file basenames, functions and line numbers. Raw exception text, URLs, request headers and bodies, credentials, cookies, product references, filenames and samples are excluded. Standard output and error from the running app and workers pass through a classifier for known diagnostics. Unknown free text is discarded. Very early import failures can precede logging. Keep the controller's terminal error when troubleshooting.
* These are operational logs. They do not trace every reduction step, identify individual observers or constitute an access log. Requests rejected before Flask dispatch, including middleware denials, may have no entry. A sudden process death may lack a shutdown record.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Missing environment, wrong Python or missing `replace` | Run the explicit migration above. Verify the repository `.venv` and both `rt4fv` and `rt4-archive-refresh` scripts. |
| Root or state rejected | Check the absolute paths, ownership, permissions and symlink components. Keep the root readable and state private and separate. Use a fresh state location for a different root. |
| Port busy or bind failure | Inspect `ss -ltn 'sport = :8090'` and the selected local address. Leave unrelated listeners alone. |
| Already running, busy or stale record | Check `status`, the configured state directory and any operation in progress. A stale record can be superseded on start when the server lock is free. Never delete a lock to bypass a live instance. |
| Refresh failure | Check `refresh.log`, read permissions and free space. Correct the cause and retry `refresh` or `start`. |
| HTTP 400 Invalid Host | Check the exact hostname and port in the URL. List each approved name separately, check environment overrides and restart after changes. DNS resolution alone grants no permission. |
| HTTP 403 | Check the direct peer against the CIDRs. Enter the URL directly and stay on one origin. For a rejected action check the owning session and CSRF credentials. |
| Probe failure | Check the literal address, port, access to the child in `/proc` and `rt4fv.log`. Include a permitted local probe address. |
| RAW preparation fails | Run `check-astronomy` as the serving account. For missing or invalid inputs run `setup-astronomy`. For a cache metadata or permission error inspect the reported cache and its ownership before retrying. Verify mode and BBCs for the observation. Calibration retrieval has separate cache and connectivity requirements. |
| Session disappears after logout | Check host policy with the operator. There is no automatic login-session exemption. |

## Local verification on 19 December 2026

All measurements below came from the local Linux checkout based on `197531c7257e` with these changes. No remote deployment, real LAN listener, server login or live calibration download was tested. The local archive and sibling RAW fixtures were read-only inputs. Test environments, deployment copy, index, logs and workspaces used private disposable directories under the ignored `build/` tree. Existing operator state and the development virtual environment were left intact.

* uv 0.13.10 installed a private Python 3.13.18. Fresh `uv sync --locked` selected 3.13.18. Separate Python 3.11.18 environments migrated with the explicit procedure and with ordinary locked sync. The launcher interpreter exposed `TarInfo.replace`. Python 3.14 was rejected by the managed launcher. Installed versions included SALSA 0.2.2, Flask 3.1.3, Waitress 3.0.2, fitsio 1.4.2 and psutil 7.2.2. The 0.2.0 wheel passed pip and uv dependency, import and route checks in separate 3.13 environments with locked dependencies.
* With `RT4_ARCHIVE_ROOT=/home/michu/Data/metvar_archive/fits_sources` and a private `RT4_ARCHIVE_STATE`, the default command served a single `127.0.0.1:8090` socket. First startup took 117.80 s including 115.024 s for 59,336 scanned FITS, zero reused. The live refresh during viewing took 3.582 s, zero rescanned and 59,336 reused. The generation had 56,622 candidate occurrences, 401 eligible datasets in 331 source rows, 2,714 review files, 35 flag review items and zero withheld datasets. Separate fixture tests covered withheld entries.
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
