# SSDDR Online

Run the standalone reducer and open `http://127.0.0.1:5001/`. The command also installs with pip. The spectral viewer still starts with `uv run rt4fv` or `python run.py`.

```sh
uv sync --locked
uv run --locked ssddr-online
```

To use the reducer alongside Archive and RT4SV++ Online, follow the [integrated launch instructions](rt4-archive-pilot.md#integrated-rt4-prototype). Select **SSDDR Online** in the top navigation. Switching tabs keeps the current scan and reduction decisions in place under the usual workspace lifetime. When the reduction is complete you can [open its FITS in the viewer](#open-a-completed-reduction-in-the-viewer) or download it. On a writable pilot with imports enabled you can also [stage the finalized FITS in Archive](#add-reductions-to-archive).

Choose **Light** or **Dark** beside the NCU logo in the top bar. The integrated page shares one theme across all three tabs. The standalone reducer uses the same control and keeps **File**, **Advanced** and **Help** beside its title. Changing the theme redraws the current plots without restarting the reduction. The [Firefox regression](rt4-archive-pilot.md#integrated-verification-on-19-december-2026) covers the active scan, zoom and accepted pair during a theme change.

Use **Add observation archives…** or drop one or more complete RT4 RAW `.tar.bz2` archives onto **Observational Workspace**. The bar above the workspace list shows bytes transferred for the current archive, then **Validating archives…** at 100% while the server checks it. Valid archives appear as workspace rows with a status icon and label. Rejected files appear in the error list. Select an entry and click **Start reduction** for manual review or use the automatic controls below. For instance-wide BBC defaults use `uv run --locked ssddr-online --bbcs 3 2` or `create_app(config={"SSDDR_BBC_DEFAULTS": (3, 2)})`. Slots are listed LHC first. The built-in defaults are 3 and 4. An unavailable or incompatible default requires an explicit selection. Use **Advanced → BBC for LHC/RHC** to override it for this observation.

## Observing mode

**Auto** runs SALSA separately on the original pairs of every RAW, before fitting or folding. Hover over the mode label for the request, detector suggestion, reason and BBC evidence. **FS · Auto fallback** means the evidence was indeterminate. Few usable pairs or conflicting evidence can prevent a decision. Check the observing log. A detector error stops preparation. Tsys limits still apply.

In **Advanced → Observing mode** choose **FS**, **ON/OFF** or return to **Auto**. A **detector conflict** is advisory. Changing only the decision source keeps the work. If the geometry changes, cancel to keep your work or confirm discarding edits, stack decisions, calibration and results. Review both polarizations again. Previous download links expire. FITS records the reduction geometry. A manual choice or fallback cannot establish how the data were acquired.

**Reduce all** and selected jobs use the job default unless the archive has its own setting. Choose **Use job default (Auto)** for an unstarted row or explicitly select Auto to detect that row even in a forced job. Resuming a live workspace retains the request and decision. The workspace still expires under the usual session limits.

The standalone server accepts `--mode auto|frequency-switch|on-off` for new uploads (`SSDDR_MODE` in the factory). The default is `auto`. Use the same values for `mode` in `POST /review`, the automation job and individual entries in its `entries` list. A per-entry value takes precedence. The revision-checked command `observing_mode` changes a prepared observation. A 409 response with `kind=discard_mode` requires confirmation before retrying with `discard=true`. Inspect `mode_info` in the state and job updates for the full SALSA decision and detector diagnostics.

## Rest frequency handling

Choose a preference in **Observation workspace** before starting manual or automatic reduction. **Historical — bounded** is the default. It applies the historical settings only inside SALSA’s correction ranges. **Native — RAW declaration** leaves the settings unchanged. **Historical — exact replay** uses the old integer-MHz substitutions. All three produce modern FITS metadata.

The browser remembers your choice. Existing and queued observations retain their original settings, including during automatic replacement. To change one, choose the new preference, select **Reset reduction…**, confirm that the decisions, calibration and FITS may be discarded, then start again from the retained RAW.

Open **Advanced → Observation properties** or the properties button on Final spectra for the first-scan declarations, effective values, signed corrections, reference frequencies, matches and warnings. The historical M-band value is 1200 Hz below the laboratory center. See the [scientific and archive details](salsa-0-3-0-integration.md).

## Pair decisions and resume

**Accept pair** (K) adds the current contribution and **Reject pair** (D) rejects it. Both advance. **Remove from stack** rejects an accepted pair and keeps it in view. Accepted counts stack members, decided includes rejections and pending counts pairs without a decision. Editing samples may return a pair to pending. Use **Next pending** to skip decided pairs, wrapping at the end. The arrows still reach every pair.

**Back to workspace** and a refresh in the same live session preserve decisions. **Resume reduction** offers a pending pair in the active polarization during scan review. With a nonempty stack, **Review stack** opens the summary. **Confirm LHC** and **Confirm RHC** approve the results. Reopening a completed product shows Final spectra. Download your FITS before closing the session or restarting the server. A FITS file does not restore an editable draft.

## Automatic reduction with the Desktop 1.41 models

Choose **Auto reduce selected** for one observation or **Reduce all** for all pending observations. Review the counts, modes, LHC and RHC BBC slots, calibration and factory version before starting. The default protects finished work and unfinished manual reviews. To rerun initialized entries, check **Replace existing reductions**. A failed or cancelled replacement leaves the earlier reduction and downloads intact. The manual editor's **Automatic mode** still uses an amplitude threshold.

The batch total counts targeted entries. Successful, With warnings, Failed and Cancelled are separate outcomes. Skipped entries are outside this total. **Needs review** shows problems across the workspace, including failures, cancellations and warnings. **All observations** restores the full list. Filtering never changes the scope of **Reduce all**.

Choose **Review RHC**, **Review LHC** or **Review issue** for the failed attempt. Check the effective mode, the BBC slot and each Tsys reading against the limit. A failed candidate has no editable draft. For an unprepared RAW, start manual reduction from LHC. Only confirming LHC unlocks RHC. When a replacement fails, the previous work remains available. Download successful products independently.

[RT4-118 verification and screenshots](rt4-118.md)

New observations start with calibration enabled. Automatic reduction requires table coverage by default. Allow nearest endpoints explicitly or choose K if appropriate. Each failure shows on its own row. Check the batch summary and retry pending entries after correcting the cause. You can change application tabs or reload during a batch. **Cancel batch** keeps published results. A running batch holds the workspace open until it ends, then the ordinary idle timeout applies.

Successful rows have a FITS file immediately. Use **Resume reduction** and **Automatic decisions** to compare model labels and support with the current scans, fits, stack and calibration. Manual corrections take precedence. Reconfirm after changes to obtain the updated FITS. Use the existing ZIP and viewer actions for collections. No result is added to Archive.

The CPU models ship with the application and initialize on first automatic use. See [settings, model identity, review and scientific verification](ssddr-online-automation.md) and [local automatic capacity measurements](ssddr-online-automation-benchmarks.md).

## Return from RT4SV++ Online

In the integrated viewer select an observation and choose **Back to source FITS**. SSDDR checks the original reduction and opens its final spectra, even if another row was active. This action is available for products opened directly from SSDDR. If the reference has expired or changed, review the reduction again in SSDDR.

Viewer rotations and analysis stay in the viewer. To publish the original FITS, stage it in SSDDR and verify the Archive review separately.

## Add reductions to Archive

These actions appear in the integrated pilot when [archive ingestion](archive-ingestion.md#operator-setup) is enabled and writable. They use the FITS already prepared by manual confirmation or automatic reduction. No download step is needed.

1. On **Final spectra**, choose **Add to archive…** for the current finalized reduction. In **Observational Workspace**, check any combination of rows and choose **Add selected to archive…**. **Add all reduced to archive…** uses the completed observations in the workspace, including results of **Reduce all**. Neither action runs a reduction.
2. Check the counts for a partial selection. Continue with the ready observations or cancel. With no ready observations the button stays disabled. Finish unfinished reductions, inspect failed jobs or use **Download FITS** to renew an expired link. Reselect any result whose reduction changed.
3. For an existing staged batch, choose **Append to batch**, **Discard previous batch** or **Cancel**. Discard replaces the previous staging only when the new transfer succeeds. Appending checks the combined selection for conflicts.
4. Archive opens **Add observations** in the same window. Check filenames, intensity units, calibration warnings and proposed destinations. Use **Inspect** for the full FITS cards and any calibration coverage details. Verify new source names and approve each new source or band. You can add a [Desktop flag list](archive-ingestion.md#importing-flagged_obsdat) for a new band. Rejected RAW scans and stack decisions never create archive exclusions.
5. For an eligible new reduction of a live observation, follow the separate [replacement review](archive-ingestion.md#replace-existing-observations). Staging alone never replaces live data. For additions choose **Add selected** or **Add all new**, check the exact selection and choose **Confirm addition** to publish. **Keep for later** closes review and preserves the private batch for up to 30 minutes idle. **Cancel** discards the staging. The original reductions remain available under their ordinary expiry rules in either case.

The archive batch owns its snapshot. If you change a reduction afterwards, remove its old staged copy and transfer the new result explicitly. A transfer error leaves you in SSDDR. Return to the mounted reduction or viewer with the top bar. Explicitly opening an archive dataset replaces the current viewer revision. See [handoff verification and timings](archive-handoff-verification.md).

## Open a completed reduction in the viewer

In integrated mode, confirm both polarization summaries and resolve any unit or grid requirements. On **Final spectra**, SSDDR prepares the FITS once using its ordinary export operation. When the file is ready, **Open in RT4SV++ Online** appears next to **Download FITS**. Only the integrated page offers this action. Standalone SSDDR prepares manual FITS on demand. Automatic reductions in both modes already have a stored FITS.

Click **Open in RT4SV++ Online** to replace your current viewer dataset with this single observation. The application switches to **RT4SV++ Online** only after successful admission. Select **SSDDR Online** to return to the same final spectra and decisions. **Download FITS** remains available. A failed open leaves the current viewer in place and shows the error in SSDDR.

The [handoff](../src/rt4_online/handoff.py) uses one form POST to `/ssddr/review/<identifier>/viewer`. The two signed session cookies, both CSRF values, the reduction and viewer revisions and the current product token must agree. The server opens the owned product, passes its stream and download name to the viewer's standard FITS admission and rechecks the product before publishing the new revision. The browser sends no paths or FITS bytes. Opening runs no reduction, FITS writer, download, ZIP creation or archive operation. There is no separate transfer store.

| Lifetime | What stays available |
| --- | --- |
| SSDDR product reference | The viewer action and download link use the same token, valid for 15 minutes by default (`SSDDR_DOWNLOAD_TTL`). The button disappears on expiry. **Download FITS** can issue a fresh reference while the stored product remains current. Opening in the viewer neither renews nor consumes the link. |
| SSDDR observation | The stored FITS belongs to the reduction workspace. Changes to export inputs revoke it. Removal, idle expiry (60 minutes by default) or server shutdown release it. |
| Admitted viewer revision | The viewer holds decoded spectra independently. Later SSDDR edits, removal and expiry leave this revision intact. It remains private to the signed viewer session until closed, replaced, expired under a configured `WORKSPACE_TTL` or lost on server shutdown. The default viewer has no idle timeout. |

### Open several completed reductions together

In integrated **SSDDR Online**, return to **Observation workspace**. Check the boxes beside the RAW filenames you want to compare, or use **Select all completed** to select every eligible observation in the workspace, including rows outside the visible area. The count shows the size of the selection. Clicking a row still chooses the observation for reduction. Checking a box leaves that choice alone.

The viewer requires a completed observation with a stored FITS and a live product reference for every selected row. On pilots with archive ingestion enabled, the shared checkboxes also allow mixed selections for archive review. An unfinished or unavailable selection disables the viewer action. If a completed entry has no FITS yet, revisit **Final spectra** and wait for the viewer action to appear. **Download FITS** can renew an expired link while the product is still current.

Click **Open selected in RT4SV++ Online** to open the selection as one viewer dataset. Returning to SSDDR keeps the selection and reduction work. Equal UTC MJDs and identical filenames remain separate observations. The viewer orders observations by UTC MJD and keeps request order for ties.

* The viewer checks the decoded FITS using its [native series rules](../src/rt4_online/api/services.py). Choose one amplitude unit, K or Jy. The transition, rest frequencies, velocity convention and polarization grids must be compatible. Different observations keep their own native velocity grids. No conversion or resampling takes place. Different OBJECT labels retain the viewer's source warning.
* If a checked result changes or expires, the transfer stops and SSDDR identifies the affected observation. Use **Clear selection** to choose a new subset or **Select all completed** to explicitly replace the selection with the currently eligible set. A compatibility or resource-limit error also leaves the previous viewer revision intact.

The integrated workspace reads current product references from `GET /ssddr/review/products`. Selecting rows never creates or renews products. One form POST to `/ssddr/review/viewer` carries both sessions' CSRF credentials, the expected viewer revision and each selected observation's ID, reduction revision and token. The [shared handoff](../src/rt4_online/handoff.py) opens the private results together, runs viewer admission once and rechecks every product under the reducer lock before publishing. The browser transfers no FITS bytes. There is no ZIP, repeat reduction or archive operation. Standalone SSDDR retains its existing download controls.

## Manual workflow

In the two-column view the left column stays 240 CSS pixels wide. Use it for
scan navigation, decisions, Tsys limits, fitting, channel edits and calibration.
Choose the observing mode and BBCs in **Advanced**. The status line above the
plots shows the applied fit and the current Tsys checks. **Review extrapolation**
stays visible while the affected fit is displayed. Check the ends of the band
before accepting the scan. The same area shows the threshold preview or the
reason a polarization cannot be confirmed.

On short screens, scroll the tools below the pair decisions and the auxiliary
plots separately. The active spectrum comes first in compact mode. In a very
narrow window, the controls follow the plots.

Open **Interval bounds…** for continuum fitting or channel removal. Select
pairs on the plot or choose **Add numerical interval**. A click fills the
first missing bound in row order, starting with **First**. For example, type
321 in **First** and click channel 330 to complete that row. You can also
click first, open the editor and type **Last**. A single click supplies the
nearest native channel or its velocity. Two plot clicks select the channel
centres inside the closed interval between the actual press positions.
A new click starts another row once all rows are complete. **Drag range**
appends a separate interval and leaves unfinished rows intact. Complete or
remove those rows before applying the operation.

Use **Tab** to move between **First** and **Last** and check the markers as
you type. Scan channels start at 1. Both endpoints include channel centres on
the boundary. Enter velocities in km/s on the final spectrum. The **×** beside
a row removes it.
The **×** in the heading keeps the draft and closes the editor. **Escape**
or **Cancel interval edits** restores the draft from when the editor opened.
**Enter** in a field runs the active operation.

[Compact layout measurements and editor screenshots](../img/rt4-116/README.md)

[Before and after screenshots and geometry measurements](../img/rt4-115/README.md)

The reference is SSDDR Desktop `v1.40` at `8d977c7a6bdda296189aa783262b388b8150d93e`. The implementation started on `main` at `f5447ecba4e62195e5efae220d5dd5f1e51d5108` with the earlier online reducer in the working tree. The tagged Desktop application ran with the SALSA revision declared in its own project metadata, `f68ea4c5e3d05420b35ca39b388b2f452aa71cfb`. Online uses SALSA `0.2.2` at `f4bac30279d120b29acb9d840cd32f215eccd5a5`.

| View | State and transitions |
| --- | --- |
| Observation workspace | The picker validates each archive and lists failures individually. A row identifies one live observation, including when filenames match. **Start reduction** shows **Queued**, then **Preparing observation…** while the worker prepares the observation and first scan. You can select another entry while you wait. A preparation error leaves the entry available for retry. **Back to workspace** keeps that entry's decisions and calibration available for **Resume reduction**. **Remove entry** cancels a queued start or discards the selected observation after confirmation for prepared observations. |
| Scan selection | Inspect the full difference, fit detail, residual, running stack, Tsys and amplitude together. The scan counter and arrows revisit pairs. An uncached preview shows the selected scan and polarization while it loads and offers a retry on failure. **Advanced → Inspect pair members** shows native ON and OFF or the two frequency-switch scans. **Fit polynomial mode** and **Remove channels** use **Click channel bounds** by default. Choose **Drag range** to use a pointer drag, or **Interval bounds…** to enter precise values. **Perform Polyfit** and **Perform Removal** update the SALSA previews. Scan bounds select one-based inclusive channel centers. Press **T** to apply a degree-10 fit with the active continuum bounds. |
| Running stack | **Accept pair** and **Reject pair** advance the active scan during review. Select **Automatic mode** or press **I**. A live crosshair on the original scan amplitude plot follows the pointer for the selected BBC. Click to preview a threshold. **A** or **Apply threshold** accepts undecided scans strictly below the line in archive order and rejects the remaining undecided scans. Existing decisions are kept. On the first review, resolving the last undecided scan opens the summary when there is an accepted stack. An all-rejected set stays in review with an explanation. **Remove from stack** revises the current accepted scan. Membership and acceptance order are tracked independently for each polarization. Refitting or removing channels on an accepted scan takes it out of the stack until it is added again. |
| Polarization summary | **Review stack** can open the stack before every decision is made. Both channel selection methods are available on the radio LSR velocity plot in km/s. Clicked pairs include the native channel centers inside the closed interval. Press **T** to apply a degree-10 fit with the active continuum bounds or the initial ranges for this stack. Successful removal clears its temporary markers. Toggle fit samples, the fitted polynomial, or applied removals from the legend. **Abandon changes** restores the stack with its selected calibration. When calibration is enabled, opening the summary applies a matching available table for that BBC and polarization. If the matching pair needs to be retrieved, **Download calibration tables** opens in a dialog and applies the coefficient on success. A failed transfer can be retried there. The applied coefficient appears in both plot legends. Manual Jy/K entry and **Turn calibration off** remain available. Confirm LHC to open RHC. |
| Revisit | Use **Return to scan edit** or the polarization actions to modify earlier decisions. Reopen the summary explicitly from scan review. **Confirm RHC** can confirm a ready summary again. Changing a decision revokes its current export, and changing a stack also clears dependent summary edits. Changing a BBC clears scientific settings dependent on that converter. |
| Final spectra | The confirmed spectra show I, V, LHC and RHC. FITS requires both confirmations and a common amplitude unit. For different BBC grids of compatible channel count, Desktop’s channel-index combination requires explicit acknowledgment. Individual spectra retain their native velocity axes. **Download FITS** prepares and downloads the current product. In the workspace, **Download all FITS** delivers a ZIP of the completed entries' current products. Changing a decision or its FITS inputs revokes that observation's old download. |

Use the wheel to zoom, **Zoom** or a secondary-button drag to pan, and **Set default range** to reset the summary. Scan overview and fit detail share their horizontal viewport. Scan selection overlays follow the selected bounds. **Advanced → Save scans to json** exports prepared scan samples with the active edits. The online reducer leaves missing samples as JSON `null` in that export.

The Advanced BBC controls always list LHC before RHC. **Download all FITS** asks for confirmation when the workspace contains both ready and unfinished observations. The dialog gives the number of FITS files in the ZIP and the number of observations it will skip. An all-ready workspace downloads directly. An empty or all-unfinished workspace shows a readiness message.

### Review the Tsys limit

In scan review, both original readings must pass for the active BBC slot.
SALSA uses each member's REST identification. The inclusive maximum is
70 K for CH₃OH 6668 and 300 K otherwise, including unidentified lines.
Read the scan numbers, measurements, limits, origins and reasons under
**Tsys limit**. Enter a positive value in K and choose **Apply** to override
this polarization. Use **Automatic** or apply zero to restore the defaults.
Changing the limit rechecks stack members and invalidates confirmation.
Review discarded pairs before adding them again. Nonpositive, nonfinite
and substituted values remain ineligible. A rejected pair remains available
for diagnosis. Switch BBC slots if none pass.

### Choose continuum samples

Set the observing mode from the observing record before preparing the RAW file. Check **Fit samples** separately on both polarizations. The support line shows the applied source (Default, Manual, Model or Saved), polynomial order, usable count, first and last one-based channels and the fraction outside the fitted span. Internal gaps can protect emission. A warning calls for checking both ends of the band, narrowing the excluded regions or lowering the order. The graph includes the effect of the additional edge cut and finite sample selection.

FS protects two line positions before folding. An unfolded ON/OFF pair and the final stack use a single central gap scaled to the current length. These editable starting points can include displaced lines. Mark line-free regions explicitly if needed. The summary opens without an extra fit. Reapplying a degree uses current intervals. **Refit with default continuum** explicitly replaces them at the current order and edge setting. An older saved decision without origin keeps its literal selection, including the historical null final decision (zero-based [10,900) and [1100,2038)). Review it before reuse. Private worker files stay within one installation.

### Recover from a rejected baseline fit

If SALSA rejects a fit, **Fit rejected** appears beside the scan detail or final spectrum with the polarization and diagnostic. For example, “Baseline order 10 is rank deficient on the selected samples.” means those samples cannot determine all the coefficients of the requested polynomial. SSDDR keeps the last valid spectrum, applied fit and stack. Your attempted bounds stay selected for correction. SSDDR never lowers the order automatically.

Open **Interval bounds…** and choose a lower **Fit order** or widen the fitting interval. Retry with **Perform Polyfit** on a scan or **Perform Fit** on a polarization summary. The alert clears on a successful refit or when you leave that view.

### Change calibration or restart an observation

**Turn calibration off** applies to both polarizations of the selected observation. Use it in the workspace, during scan review, on a polarization summary or on **Final spectra**. SSDDR saves the preference with the observation. Clearing the checkbox enables the usual table lookup on the summary. If you explicitly apply a manual coefficient or table while automatic lookup is off, the workspace shows **Override**. Turning calibration off again clears that override.

**Disable calibration for all observations** applies to every entry currently in your workspace, including queued, preparing and unstarted observations. The server selects the entries from your signed session. Reloading the page keeps the settings. New uploads still default to calibration on.

Turning calibration off removes applied coefficients and coverage warnings. It keeps the BBC selections, accepted and rejected scans, stack order, fits and channel edits. SALSA computes the spectrum in K from the corrected, unscaled stack. A change to a confirmed spectrum requires confirmation again. A previously completed calibrated observation shows **Needs finalization**. Resume it and confirm the affected polarization summaries to produce a new FITS. Already uncalibrated completed products stay current.

**Reset reduction…** opens a confirmation dialog for the selected observation. Cancel to continue working. Confirm to return that entry to **Not started**. This discards its preparation, scan decisions, edits, calibration coefficients, derived results and current FITS. The RAW, workspace row, observing mode and calibration preference remain. Choose **Start reduction** to prepare it again without uploading. Other observations keep their progress.

Reset and changes to FITS inputs revoke the previous download and viewer reference. The observation drops out of **Download all FITS** until it is complete again. A product already opened in RT4SV++ keeps its [independent viewer lifetime](#open-a-completed-reduction-in-the-viewer). The server checks the observation revision before publishing scientific work. Reset also cancels a queued start and prevents a running preparation from publishing into a restarted observation. Manual preparation takes the latest preference when it saves the initial scan. Changing the preference during automatic processing invalidates that candidate.

### Workspace storage and the reduction queue

A signed browser session owns one private workspace. The picker uploads and validates one archive at a time, showing transfer progress and separate validation for each file. It can add at least 200 entries in one selection. SALSA prepares paired samples when an entry reaches a manual or automatic worker. It retains responsibility for fitting, interpolation, frequency-switch folding, stacking, calibration and FITS writing.

The standard launcher stores RAW archives, prepared arrays, committed decisions and current FITS files in a private run directory under `$XDG_STATE_HOME/ssddr-online/workspaces` or `~/.local/state/ssddr-online/workspaces`. It keeps the original RAW bytes after preparation. A reload in the same signed browser session reopens saved decisions, including after the numerical preview cache is removed. Idle workspaces expire after 60 minutes. Upload activity and queued or running work protect the workspace from expiration. Removing an entry releases its files. The launcher removes its run directory during orderly shutdown. Sessions and their queues are scoped to that server run.

Disk admission reserves up to **49 MiB per entry**. This covers 16 MiB for compressed RAW, 24 MiB for the prepared snapshot and optional numerical cache, 4 MiB each for saved decisions and the initial scan response, and 1 MiB for a current FITS file. The default **12 GiB per workspace** and **64 GiB per server** budgets admit up to 250 entries in one workspace and 1,337 across the server with these reservations. A separate 256-entry per-workspace ceiling also applies. Actual disk use depends on the files. Transient files for incoming requests and work in progress have separate limits. The RAW validator allows up to 64 MiB expanded, 1 MiB per tar member, 256 tar headers and 128 scans. FITS download links expire after 15 minutes. The current FITS can be downloaded again while its entry and the underlying scientific decisions remain current.

The queue accepts **32 waiting starts** and uses **one science slot by default**. The first slot also serves serialized interactive work. Use `--workers 2` or `--workers 4` to opt in to additional queued-start slots for local comparisons. Opening an entry responds immediately and polls its current status. Duplicate starts for the same entry share its job. A full queue returns HTTP 429. Removing a queued entry cancels it, and an in-flight result can publish only to its original live entry. Preparation runs in a subprocess, and the same slot computes the first preview with its own SALSA view worker. Preparation and view operations each have a three-minute execution timeout. Queue wait is independent of those timeouts.

An automatic batch reserves one queue position for its lifetime. The scheduler takes one observation per workspace per turn, with priority for manual starts. A single worker shares time with interactive previews between observations. Additional workers leave the first slot available for manual use. Automatic preparation and inference reuse the slot’s worker subprocess. The 3-minute timeout applies separately to preparation and processing.

The server keeps entry summaries and job metadata in memory between requests. Each scientific operation loads its saved decisions and one snapshot from disk. Its optional numerical cache is stored on disk within the 24 MiB snapshot budget. A browser keeps up to 32 scan previews for the observation it is reviewing. The standalone listener uses eight HTTP threads and a finite 128-connection limit. It spills Waitress input at 64 KiB and output at 256 KiB into the workspace filesystem. A multipart request carries at most one RAW archive, and multipart file parts also spool to disk. The HTTP body ceiling is 16 MiB plus 64 KiB of multipart overhead. Imported calibration tables retain their 64 KiB per-file limit.

Flask deployments can configure `SSDDR_WORKSPACE_DIR`, `SSDDR_WORKSPACE_ENTRIES`, `SSDDR_WORKSPACE_BYTES`, `SSDDR_GLOBAL_BYTES`, `SSDDR_REVIEW_TTL`, `SSDDR_QUEUE_CAPACITY` and `SSDDR_WORKERS` through `create_app(config=...)`.

### Shared calibration cache

The service stores one validated pair per band in `$XDG_CACHE_HOME/ssddr-online/calibration`, or `~/.cache/ssddr-online/calibration` when `XDG_CACHE_HOME` is unset. Set `--calibration-cache-dir /path/to/caltabs` on the launcher or `SSDDR_CALIBRATION_CACHE_DIR` in the Flask app configuration to choose a persistent directory. The cache is separate from the temporary observation sessions.

The service loads cached pairs at startup and fetches missing or due pairs in the background. Each successful download sets the next refresh 24 hours later. A failed background refresh is retried in one hour. Concurrent requests within the service share a download per band. Both files must pass SALSA validation before the replacement is published atomically. The last valid pair remains available during a refresh and after a failed transfer or validation. A reduction keeps the table pair it already selected. Fresh pairs are reused across restarts and when a summary opens.

Online fetches public tables from Desktop's configured PIONIER Box shares and allows up to 2 MiB per downloaded table. It selects by the active BBC rest frequency using the open M-band range (5.9–7 GHz). The service ignores old CALTAB_X cache files. Each selected BBC outside the supported range, including X, K and L bands, defaults to K in manual review and in automatic batches that inherit the archive settings. For Jy, supply a manual Jy/K coefficient for each polarization. An explicit request for the retired table or a factor derived from it fails with recovery instructions. Historical FITS products stay unchanged. In manual review SALSA uses Desktop’s nearest-endpoint rule for dates outside coverage. In automatic reduction this requires the explicit nearest-endpoint policy or retention of a previously applied endpoint. [Current calibration sources](../src/rt4_online/ssddr/calibration_tables.py)

When SALSA uses the nearest endpoint for a date outside the table range, the polarization summary shows the observation date, table coverage, and the dated entry used beside the calibration plot. The **Stage / FITS / Warning** cell also identifies the affected polarizations, including after finishing the reduction. Both views follow the calibration actually applied. An observation at either endpoint is in range.

## Parity checklist

| Status | Desktop comparison |
| --- | --- |
| Manual workflow (1.40) | Multi-file observation selection, manual frequency switching and ON–OFF, BBC selection, scan and stack review, continuum and channel operations, uncalibrated/manual/table calibration paths, polarization confirmation and final FITS. The browser resumes independent live observations and revokes superseded exports. |
| Platform adaptation | Browser file selection and downloads replace filesystem dialogs. The CSS and Canvas renderer use the Desktop layout, assets and color roles. The captures show browser font and plot tick/grid differences. The browser also offers a precision interval editor and a native-pair inspection dialog. |
| Automatic workflow (1.41) | Factory annotation, independent scan decisions, unattended reduction and editable results. [Three genuine RAW comparisons](ssddr-online-automation.md#verification-on-20-december-2026) cover frequency switching and ON–OFF. |
| Excluded | Model management and Desktop session JSON import. Frozen capture data is used offline by regression tests. |
| Outside the live workspace | Persistent archive queues and output records, and Qt plot menus. Numerical parity covers the verified sequences and calibration inputs. |

### Desktop and Firefox at 1366 × 820

| Manual step | Desktop 1.40 | Firefox |
| --- | --- | --- |
| Open `g30p398` | [Workspace](ssddr-parity/desktop-workspace.png) | [Workspace](ssddr-parity/web-frequency-switch-workspace.png) |
| Inspect the initial pair | [Scan](ssddr-parity/desktop-scan.png) | [Scan](ssddr-parity/web-frequency-switch-scan.png) |
| Select continuum intervals | [Selection](ssddr-parity/desktop-selection.png) | [Selection](ssddr-parity/web-frequency-switch-selection.png) |
| Add and inspect the next scan beside the stack | [Running stack](ssddr-parity/desktop-stack.png) | [Running stack](ssddr-parity/web-frequency-switch-stack.png) |
| Open the LHC summary | [Summary](ssddr-parity/desktop-summary.png) | [Summary](ssddr-parity/web-frequency-switch-summary.png) |
| Inspect the calibrated spectrum | [Calibration](ssddr-parity/desktop-calibrated.png) | [Calibration](ssddr-parity/web-frequency-switch-calibrated.png) |
| Review both polarizations | [Final spectra](ssddr-parity/desktop-final.png) | [Final spectra](ssddr-parity/web-frequency-switch-final.png) |

## Local capacity regression

The capacity report records the original baseline, the 200-file workspace and 15-session disk-backed tests, and the opt-in worker comparison. [SSDDR Online capacity tests](ssddr-online-capacity.md)

## Verification

### Interval editing, baseline rejection and recovery

Run `uv run --locked python tests/browser_ssddr_intervals.py` with the same
local astronomy resources and G30.398 fixture as the baseline test. Firefox
checks the standalone and integrated editors and compares submitted bounds
and plot data for numerical, graphical and mixed input. The test exercises
both fitting and removal on the scan and the final velocity spectrum.

Run `uv run --locked python tests/browser_ssddr_baseline.py` with the sibling SALSA fixtures and [local astronomy resources](#local-astronomy-resources). In standalone and integrated Firefox, the [regression](../tests/browser_ssddr_baseline.py) fitted order 2 on LHC scan 1 of `g30p398_20160517`, then requested order 10 on channels 2000–2020. SALSA rejected the fit. The scientific operation returned HTTP 422 with `kind=baseline_rejected` and the original diagnostic. The alert appeared next to the plot. The applied order, spectrum, revision and selected bounds stayed intact. An explicit order-1 fit succeeded and cleared the alert.

The test repeated rejection and recovery on the final spectrum and checked that a delayed preview error stayed off a different scan. The [server tests](../tests/test_ssddr_online.py) also checked that rejection preserved an accepted stack and that a generic error with identical text did not trigger a baseline alert.

### Bulk FITS handoff

Run the [bulk Firefox test](../tests/browser_ssddr_bulk.py) with the sibling SALSA RAW fixtures and [local astronomy resources](#local-astronomy-resources). It starts the existing launchers on loopback with temporary storage and a disposable archive.

```sh
uv run --locked python tests/browser_ssddr_bulk.py
uv run --locked python tests/browser_ssddr_controls.py
uv run --locked python -m pytest -q
```

Firefox reduced two copies of `g30p398_20160517` with different accepted pairs, completed `g12p89_20160517` and left `g23p207_20180120` in scan review. The two G30 results shared a FITS filename and UTC MJD. Selecting them preserved the active G23 row. Both appeared with distinct observation IDs. The two-result subset matched a direct load of the exact stored FITS for all 4,096 velocities and amplitudes per polarization (I, V, LHC and RHC).

Selecting all three initially mixed K and Jy. The viewer kept the two-observation revision. After disabling calibration and confirming G12 again in K, **Select all completed** opened all three, matching all 6,144 velocities and amplitudes per polarization. The unfinished observation retained its scan and accepted pair across tab changes. Each successful transfer used a single form POST without a file upload or download. The archive files and index bytes stayed unchanged.

A reset from another request in the same session blocked the whole selection and named G12. An independent Firefox session received HTTP 404 for both the original references and the private viewer revision. A separate three-second expiry check disabled the transfer and identified the expired entry. The standalone and integrated [single-result checks](../tests/browser_ssddr_controls.py) passed. All **216 application tests** passed, including [handoff tests](../tests/test_handoff.py) for changes during decoding, expired and renewed tokens, resource limits and incompatible declarations. The pip and uv wheel installations passed dependency and route checks.

### Calibration and reset controls

Run the [Firefox workflow test](../tests/browser_ssddr_controls.py) from this repository with the [local astronomy resources](#local-astronomy-resources) and the sibling SALSA test archives available. It uses disposable workspaces and disables background table downloads.

```sh
uv run --locked python tests/browser_ssddr_controls.py
uv run --locked python -m pytest -q
```

In standalone and integrated Firefox, the same workspace held a completed `g30p398` reduction, an unfinished `g12p89` and an unstarted `g23p207`. The workspace action persisted across reload. A mid-review change preserved an accepted pair with edited channels and a rejected pair. Cancel kept the reduction intact. Confirmed resets from scan review and Final spectra allowed restart with the original RAW.

For `g30p398`, the test applied a manual 2 Jy/K coefficient to both polarizations. After disabling calibration and confirming again, the LHC and RHC plot samples and FITS columns agreed exactly with a fresh SALSA reduction started with calibration off. Both columns used K, all calibration cards agreed and `CALMETH1` and `CALMETH2` were `NONE`. Turning calibration off on an edited summary also preserved the edit and restored the K samples. Obsolete download URLs and integrated viewer requests returned HTTP 404.

Firefox also opened the newly finalized K product through **Open in RT4SV++ Online**. The viewer matched the downloaded FITS for UTC MJD 57525.98121527778, the native velocity grid and all 2,048 samples per polarization for I, V, LHC and RHC.

All **200 application tests** passed, including [workspace tests](../tests/test_ssddr_online.py) for session isolation, table and manual coefficients, queued and running preparations, stale exports and ZIP eligibility. Both pip and uv wheel installations passed dependency and control checks.

### Integrated FITS handoff

The [Firefox archive and reducer test](../tests/browser_archive.py) with [the RAW fixture option](rt4-archive-pilot.md#integrated-verification-on-19-december-2026) completed a genuine frequency-switch reduction of `g30p398_20160517.tar.bz2` with calibration off and pair 1 accepted for each polarization. A deliberately stale viewer revision left the previous dataset and zoom intact. The successful action sent one form POST, admitted one file, and switched tabs without a FITS download or upload. On returning to the final spectra, a separate **Download FITS** produced the same bytes as the stored file. The viewer matched the direct load for `g30p398` at UTC MJD **57525.98121527778**, including every native velocity and all **2,048 samples per polarization** for I, V, LHC and RHC.

A separate Firefox run opened a reduction before the first viewer visit. With a three-second test link lifetime, the action disappeared on expiry, the existing viewer API still served the same revision and **Download FITS** remained enabled.

Fresh signed sessions with their own valid CSRF credentials received HTTP 404 for both the original product and the viewer dataset. The disposable index bytes and catalogue IDs were unchanged. Standalone SSDDR downloaded a readable FITS and standalone viewer upload and glob passed. The [handoff tests](../tests/test_handoff.py) also cover resource limits, malformed FITS, expiry, token renewal, removal and changes during decoding. Run `uv run --locked python -m pytest -q tests/test_handoff.py` for these checks.

### Standalone reducer verification

The Firefox test checks that `rt4fv` still serves the spectral viewer. It opens the separate SSDDR Online launcher, rejects an invalid archive, checks the configured BBCs and an RHC override, zooms and pans, selects a continuum interval on the plot, edits a channel range, and exports FITS using only RAW and the manual workspace. It then changes LHC stack membership, verifies the recalculated stack with the active scan beside it, confirms and exports again. RHC samples remain exact, LHC changes, and the previous download yields HTTP 404. The test reopens the products and verifies the scan JSON and table calibration controls. SALSA assigns a new observation identifier on every preparation, so the comparator checks each pair's order, RAW member names and UTC timestamps across the two runs.

For `g30p398_20160517` processed with frequency switching and `g111p25_20170205` processed with forced ON/OFF (acquisition unverified), the browser FITS matched independent Desktop 1.40 reductions with the same manual settings and astronomy inputs. The HDU and column structures, units, science headers, spectra, masks, readback I/V/LHC/RHC and velocity grid, UTC timestamp and MJD matched exactly. Only `VERSION` differed. The PI confirms frequency switching for `g111p25_20170318`. Its frozen forced ON/OFF computational stress test also passed with exact samples, masks and readback axes, the normal `VERSION` difference and a two-ULP difference in `DOPP_VSU`. All 67 Python tests and the local wheel checks with pip and uv passed.

To reproduce, extract both exact reference revisions inside this repository. `--desktop-python` can point at a Desktop-compatible Python if its checkout has no `.venv`. The FITS comparator uses the web's locked Python libraries for both runs and injects each run’s corresponding SALSA source. It uses the IERS and leap-second snapshots from the reference fixture manifest and checks the supplied DE430 digest.

```sh
mkdir -p .venv/ssddr-parity/{desktop,desktop-salsa,temp}
git -C ../simpleSingleDishDataReductor archive v1.40 | tar -xf - -C .venv/ssddr-parity/desktop
git -C ../ncu-salsa-rt4 archive f68ea4c5e3d05420b35ca39b388b2f452aa71cfb ncu_salsa_rt4 \
  | tar -xf - -C .venv/ssddr-parity/desktop-salsa
uv lock --check
uv run --locked python -m pytest -q
export TMPDIR="$PWD/.venv/ssddr-parity/temp"
uv run --locked python tests/browser_ssddr.py --mode frequency-switch --de430 /path/to/de430.bsp \
  --desktop-source .venv/ssddr-parity/desktop --desktop-salsa .venv/ssddr-parity/desktop-salsa
uv run --locked python tests/browser_ssddr.py --mode on-off --de430 /path/to/de430.bsp \
  --desktop-source .venv/ssddr-parity/desktop --desktop-salsa .venv/ssddr-parity/desktop-salsa
uv build --wheel --out-dir .venv/ssddr-parity/wheel
```

Add `--screenshots docs/ssddr-parity` to capture Firefox. For Desktop, run `tests/capture_ssddr_desktop.py` with the tagged Desktop and its SALSA on `PYTHONPATH`, using the Desktop PyQt environment. Set `QT_QPA_PLATFORM=offscreen` for headless capture. Pass `--archive` with the same genuine RAW path, `--astronomy` with the local snapshots below, `--de430`, `--scratch` inside this repository and `--screenshots docs/ssddr-parity`. The Desktop script captures the actual Qt views and uses their manual controls with the same numerical settings as the browser run.

Add `--workspace` to the frequency-switch command to exercise the multi-observation workflow. Firefox selects three genuine archives and one invalid file in a single picker operation. Two archives share a filename. The test verifies independent review, out-of-order automatic summaries after a last rejection and a last acceptance, an all-rejected stack, and removal during calibration while a preview is pending. It reopens a direct Jy FITS and a ZIP containing that product and an explicitly uncalibrated K product. Changing a decision revokes only the affected FITS. For `g30p398_20160517`, the LHC and RHC coefficients were 2.519753016975 and 3.519753016975 Jy/K. The corrected canvas samples used those factors once, including after reapplying the table. The FITS columns matched the canvas samples after FITS serialization and matched Desktop 1.40 exactly for the same tables and decisions. Desktop assigns its calibration cache a UUID. Online records a digest of the paired table bytes. All 70 application tests and the local wheel smoke checks with pip and uv passed.

Add `--followups` to the frequency-switch command to test the shortcuts, final removal, delayed previews, and a throttled archive drop in Firefox. This test contacts Desktop's live calibration source and uses the Desktop PyQt environment for the T comparison. The fit and corrected traces from real T keystrokes on `g30p398_20160517` differed by at most 1.27 × 10⁻⁸ K. The final removal check covers failure, a newer selection and independent fit markers on the canvas. The threshold check uses the original BBC amplitude diagnostic and applies the preview with A. Delayed scan requests exercise rapid navigation, obsolete replies and retry. The upload exposes measured byte progress before validation and reports both valid and invalid files.

The same browser test starts with an empty calibration cache, fetches the M-band pair and reuses it for RHC. SALSA returns 14.902710956104 Jy/K for LHC and 16.449729466420 Jy/K for RHC. The plotted samples equal the unscaled samples times their coefficient, and the downloaded Jy FITS columns equal the serialized preview samples. An independent Desktop 1.40 reduction with the live tables matches the FITS samples, masks, axes, and observation time exactly. The producer version and calibration cache identifiers differ. The frozen scientific regression, both genuine-observation comparisons, and the multi-observation Firefox workflow also passed.

For the Desktop 1.41 acceptance checks, add `--acceptance-141` to the frequency-switch command and point `--desktop-source` at revision `9cd1f5f`. Omit `--desktop-salsa` because that Desktop revision declares the same SALSA pin as Online. The test starts the ordinary launcher in a fresh Firefox session. It fetches the exact Desktop 1.40 M-band sources through the summary button and compares every Jy canvas sample and the downloaded FITS with an independent Desktop 1.41 reduction. For `g30p398_20160517`, BBC 3 uses 14.902710956104 Jy/K for LHC and BBC 2 uses 16.449729466420 Jy/K for RHC, both using the nearest table endpoint at MJD 59140. The second polarization reuses the acquired pair. HTTP transfer failure, table parsing failure and an uncovered BBC produce distinct errors. The same browser run checks the painted Automatic mode crosshair and verifies click and drag selection in both scan and final-spectrum fit and removal.

The acceptance run checks the cold-cache dialog, a failed request and retry, and successful automatic application after one live download. It reopens a calibrated summary and verifies cache reuse across polarizations and observations. It also checks both plot legends, manual coefficient preservation and both channel bounds with real pointer drift. **Click channel bounds** places one marker at the channel nearest the initial press if the pointer stays within 18 CSS pixels of that point. Moving farther away cancels the click even if the pointer comes back before release. A cancelled pointer also leaves no marker.

Add `--cache-workspace` to the frequency-switch browser command to check startup acquisition and reuse across a service restart. It also checks a due refresh, an interrupted calibration source, the picker and drop progress, the workspace status icons, and the crosshair during Final Spectrum panning.

Add `--summary-ux` to verify the preparation indicator, duplicate-start guard, retry, and first-scan transition in Firefox. The test uses a genuine RAW observation and disposable tables covering epochs before, within, after, and exactly on the table endpoints. It also completes a valid reduction, returns from Final spectra and finishes again, then changes a decision and confirms the updated result.

### Scan-review latency and Desktop 1.40

The loopback benchmark used Firefox 162, Waitress and the genuine 15-pair frequency-switch observation `g30p398_20160517` with BBCs 3 and 2. Each row has 20 warm repeats on the same local i5-11400F. The before tree was `49a4dc2`. Timings in milliseconds are median / p95. Feedback is an in-browser paint check after the click, drag movement or wheel event. For stack decisions this checks the updating feedback. The current-result check waits for the selected spectrum and any required stack, then allows a frame for painting. Both checks are quantized by the browser's frame cadence. The three local plot interactions leave the scientific selection unchanged.

| Action | Feedback before | Feedback after | Current result before | Current result after | Requests and response body |
| --- | ---: | ---: | ---: | ---: | --- |
| Previous scan | 33 / 34 | 33 / 34 | 767 / 771 | 50 / 50 | 1, 859 kB → 0 |
| Next scan | 33 / 35 | 33 / 34 | 767 / 783 | 50 / 51 | 1, 858 kB → 0 |
| Switch to RHC | 33 / 34 | 33 / 34 | 766 / 768 | 50 / 51 | 1, 727 kB → 0 |
| Switch to LHC | 33 / 34 | 34 / 34 | 767 / 768 | 50 / 51 | 1, 836 kB → 0 |
| Accept and advance | 33 / 34 | 33 / 34 | 1,517 / 1,585 | 50 / 51 | 2, 1,695 kB → 1, 88 kB |
| Remove an accepted scan | 33 / 34 | 33 / 35 | 783 / 883 | 50 / 51 | 2, 843 kB → 1, 87 kB |
| Drag an interval | 33 / 34 | 30 / 32 | — | — | 0 → 0 |
| Wheel zoom | 33 / 34 | 31 / 32 | — | — | 0 → 0 |
| Pan | 33 / 34 | 31 / 32 | — | — | 0 → 0 |

The baseline view subprocess took 715 / 765 ms. Separate probes on this prepared observation measured about 510 ms for imports, 19 ms for snapshot processing and serialization, 1.8 ms for the SALSA fit, and 0.04 ms for stacking. The reused process took 3.4 / 5.9 ms across the final run, with a single initial launch of 534 ms. For Next, total synchronous Canvas drawing fell from 17 / 18 to 5 / 6 ms and response body consumption and JSON parsing fell from 6 / 7 ms to zero. Drag drawing fell from 7 / 9 to 2 / 3 ms. Zoom, pan and drag use the browser's frame scheduler.

Scan traces and stacks have independent cache keys based on the inputs that affect their samples. A warm revisit uses the browser's copy. A cold selection uses the prepared snapshot and requests only the missing plot data. Pair members load when inspection opens. During a cold burst, the browser allows one active preview and follows it with the latest selection still missing data. In a separate eight-click burst, the baseline issued 14 requests, including 12 HTTP 409 busy replies, and painted the last selection 1,504 ms after its click. The patched viewer issued five successful requests and painted it after 74 ms. A Firefox regression also holds an obsolete scan response and a stack mutation response to verify that the browser presents the current selection while the superseded data is pending.

Desktop 1.40's manual scan traces use cyan for samples inside the fit and gray outside it in the dark theme, including undecided, accepted and rejected scans. The diagnostic amplitude points use blue, green and coral for those respective decisions. The default dark-theme screenshots compare the same scan and explicit continuum fit at 1366 × 820 logical pixels and at device scales 1 and 1.5. The plot bounds use Desktop green and orange dashes with a two-device-pixel stroke and 10 pixels on, 2 off. The cursor and active diagnostic markers use solid strokes. Firefox verified actual trace and marker pixels, fit and removal dragging, the full **Fit polynomial mode** and **Set cal coeff manually** labels at both scales, and native pair inspection. The frozen FITS regression and both genuine-observation comparisons in the previous section passed with the patched application.

Use the existing Desktop capture command with `--scan-review` and `QT_SCALE_FACTOR=1` or `1.5`. For the corresponding Firefox captures, add `--scan-review-only --scale 1` or `--scale 1.5` to the frequency-switch browser command.

After the multi-observation changes, 20 further Firefox repeats on the same observation measured 50 / 51 ms through the current-result paint check for warm Previous, Next, LHC, RHC, Accept and Remove from stack. Warm navigation and polarization changes issued zero requests. Each measured stack decision issued one request. The axis-wheel and marker checks also passed at 100% and 150%.

The follow-up benchmark repeated those actions 20 times on the same observation. Warm navigation and polarization changes took 33 / 34 ms for feedback and 49–50 / 51 ms for the current result, with zero requests. Accept and Remove from stack took 33 / 34 ms for feedback and 50 / 51 ms for the current stack, with one request each. Drag, wheel zoom and pan stayed local and painted within 32 ms at p95.

After the Desktop 1.41 interaction changes, 20 further Firefox repeats measured 50 / 51 ms for the current result on warm Previous, Next, LHC and RHC with zero requests. Accept and Remove from stack took 50 / 51 ms with one request each. Drag, zoom and pan stayed local and painted within 32 ms at p95.

### Local astronomy resources

For the [managed integrated pilot](dachstud-pilot.md#ssddr-astronomy-and-calibration), `./start_archive.sh` automatically prepares and verifies the serving account's Astropy cache before launching the HTTP application. Startup reports scientific readiness separately. On a working cache, astronomy initialization is entirely offline. Keep the cache across restarts. The operator can verify or repair it independently from the checkout.

```sh
./start_archive.sh check-astronomy
./start_archive.sh setup-astronomy
```

The first command is read-only and returns nonzero if SALSA cannot initialize. The second downloads only missing or invalid inputs, validates them and verifies the published cache offline. Both use the managed Python 3.13 environment. Neither launches a server. After a successful repair, retry preparation of the affected observation. Scientific requests themselves never fetch astronomy resources. Calibration tables continue to follow their [separate cache policy](#shared-calibration-cache).

SALSA uses the exact Astropy keys for IERS A (`iers.conf.iers_auto_url`), IERS B (`iers.IERS_B_URL`), leap seconds (`iers.conf.iers_leap_second_auto_url`) and the pinned official NAIF DE430 URL. With cached resources it uses the same B table for polar motion and UT1. Warnings about table coverage or age do not cause automatic replacement.

Standalone `ssddr-online` and direct `rt4fv --integrated` continue to expect prepared local resources. An explicit `ssddr-online --astronomy-dir /path/to/astronomy` or factory setting `SSDDR_ASTRONOMY_DIR` selects an operator-managed snapshot. It contains `finals2000A.all`, `eopc04.1962-now`, `bundled-eopc04.1962-now` for the UT1 merge, `Leap_Second.dat` and `de430.bsp`. The cache commands never populate or modify that snapshot. See the [pilot verification results](dachstud-pilot.md#automatic-astronomy-verification).
