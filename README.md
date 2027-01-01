# RT4 Online

RT4 Online is an integrated platform for managing, reducing and analyzing spectral observations from the Nicolaus Copernicus University 32-m radio telescope. Archive, RT4SV++ Online, SSDDR Online and Tools share a browser window and theme.

### Archive

[Archive selection and source FITS](docs/rt4-120.md) explains the counts beside Open and Download, separate addition and replacement reviews, and returning to SSDDR from the viewer.

Use [Download FITS](docs/archive-download.md) to retrieve original observations by epoch or UTC date range directly from Archive. ZIPs preserve the archive source and band folders and include persistent flags for the selected files when applicable.

[Operator maintenance](docs/archive-maintenance.md) covers offline astronomy checks, Restic snapshots, restore trials and optional Linux timers.

Find a previous FITS by time, source or filename with [transaction history](docs/molecule.md#find-a-transaction-after-closing-the-terminal). Run `./start_archive.sh history` to preview a numbered choice or `./start_archive.sh history --list --json` for read-only automation.

The pilot automatically [audits MOLECULE against effective REST](docs/molecule.md). Run `./start_archive.sh molecule-report` for a private report without HTTP. Use `./start_archive.sh normalize-molecule` to preview. [Interactive application](docs/molecule.md#review-and-apply) uses `--apply` and asks before writing.

Search by source directory, FITS OBJECT or transition. Open [all eligible aliases or a selected subset](docs/archive-unified-source-loading-a3-1.md) for one source, band and verified transition together in RT4SV++ Online. Each observation keeps its original label, native grid and archive flags. The live index refreshes incrementally. Operators can enable [controlled replacement with retained FITS history](docs/archive-replacement-a3-report.md) for trusted uploaders. They can configure [observation ingestion](docs/archive-ingestion.md) and [permanent flag management](docs/rt4-archive-pilot.md) separately.

The Archive [identifies transitions by FITS rest frequency](docs/archive-frequency-identification-a3-4.md). Search using one of the [16 shipped transition labels](docs/archive-transitions-rt4-009.md#approved-settings) or the configured operator labels. **Observation Properties** shows the original MOLECULE, effective Hz and any discrepancy. You can open [multiple REST settings of one verified transition](docs/rt4svpp-online-native-grids.md#mixed-rest-frequencies) together from Archive or local files. Choose **Integrate velocity** for different grids. Use **Flags** to limit the session to a compatible subset for operations sharing channels. Operators upgrading from A.3.3 should [finish pending writes before upgrading the live index](docs/archive-frequency-identification-a3-4.md#production-upgrade).

The live Archive counts [historical filenames that differ from FITS OBJECT](docs/archive-filename-compatibility-a3-3.md). Inspect the original label in **Observation Properties**. An ordinary refresh admits otherwise valid observations with these differences. New uploads retain their existing review requirements.

### RT4SV++ Online

Use [Rotate in Dynamic Spectrum](docs/spectrum-rotation.md) to shift one native spectrum or an explicit range, undo changes and download verified FITS copies. Session edits never update the live archive.

Explore linked dynamic spectra, single spectra and light curves in physical velocity coordinates. Compare epochs, inspect RMS and system temperature, integrate velocity intervals and run [period analysis](docs/rt4svpp-online-periodicity.md). Scientific exports retain the selected observations and native measurements.

Historical observations with missing amplitude units can accompany one declared unit. Check **Choose observation** for counts and **Observation Properties** for each hand. The viewer keeps native samples and leaves the common unit unspecified when coverage is incomplete. See the [unit audit and selection rules](docs/archive-amplitude-unit-audit-a3-2.md).

### SSDDR Online

Reduce RAW archives with interactive scan stacking, baseline fitting and calibration. Choose manual review, automatic processing or **Reduce all** for a batch. Select a REST handling policy before preparation. Export FITS products individually or as a ZIP, open them in the viewer or submit them for archive review when ingestion is enabled. See the [reducer guide](docs/ssddr-online.md) and [automatic workflow](docs/ssddr-online-automation.md).

### Tools

[AVR → FITS](docs/avr.md) converts one or more historical reduced spectra. Preview observation metadata and download a verified FITS file or a ZIP with a per-file report. No archive or viewer selection is required.

## Install with uv

For a new installation use Git and uv. Python 3.11+ is supported by the package. The managed Linux pilot requires Python 3.13. Existing installations should follow the [0.5.0 migration guide](docs/rt4-online-0-5-0-migration.md).

```sh
git clone https://github.com/dachshund-ncu/rt4-online.git
cd rt4-online
uv sync --locked --python 3.13
```

The locked SALSA and barycorrpy revisions use ordinary Git. If an earlier setup exported `UV_GIT_LFS`, remove that setting from your shell profile.

The lock pins [SALSA 1.0.0](https://github.com/dachshund-ncu/ncu-salsa-rt4/commit/a5fe46c17f13f18e5b0d0da926eb61cda0c31169) with the RT4-082 native profile API and RT4-101 RAW Tsys policy. The initial sync needs the dependencies or a populated cache. Reduced FITS viewing works offline. RAW reduction requires the [astronomy resources](docs/dachstud-pilot.md). The [S.T3 report](docs/salsa-0-3-0-integration.md) covers REST provenance, transition validation and compatibility checks. Individual observations can have different native grids. Operations sharing channels still require compatible grids.

SSDDR Online accepts a numeric nonfinite Tsys at upload for diagnosis.
A bad reading excludes its pair only on the affected BBC slot. Other RAW
fields and archive limits are checked as usual. New RAW exports report
`TSYS1` (LHC) and `TSYS2` (RHC) in kelvin. SALSA averages both original
measurements from every accepted pair on each hand's selected slot.
Existing FITS files retain their recorded metadata.

## Start the integrated pilot

In a new checkout create the operator file and set `RT4_ARCHIVE_ROOT` to the absolute path of an existing reduced FITS archive.

```sh
cp -n configs/archive.conf.example configs/archive.conf
nano configs/archive.conf
uv run --locked rt4-online start
```

Wait for **Archive ready** and open <http://127.0.0.1:8090/>. Startup prepares astronomy resources and refreshes the index. The pilot runs in the background with an hourly refresh by default. It binds to loopback and leaves ingestion, replacement and permanent flag writes disabled by default. There is no public authentication or built-in TLS. Restrict access to trusted users and networks.

From the checkout, `uv run --locked python -m rt4_online` and `./start_archive.sh` use the same pilot. The script resolves its own directory from any working directory. With no action all three start the pilot. Use `status`, `logs`, `refresh`, `restart` or `stop` for the archive.

For SSDDR, `check-astronomy` verifies the cache offline and `setup-astronomy` repairs missing or invalid resources. If valid IERS predictions are old, run **`./start_archive.sh update-astronomy`**, `rt4-online update-astronomy` or `python -m rt4_online update-astronomy` under the serving account. This downloads IERS A and B only, with the pilot running or stopped. For an expired leap table run **`./start_archive.sh update-leap-seconds`** separately, then check offline. See the [resource lifecycle](docs/archive-maintenance.md#astronomy-resource-lifecycle). Review the [coverage, warnings and recovery procedure](docs/dachstud-pilot.md#updating-iers-tables). If the tables changed, save active work and restart a running pilot to reload persistent workers.

The first available file wins in this order — `configs/archive.conf`, `archive.conf`, then `~/.config/rt4-pilot/archive.conf`. Environment settings override individual values. Keep the same state directory and index across upgrades. See [operator setup and trusted LAN access](docs/dachstud-pilot.md) and [transition configuration](docs/archive-configuration.md).

## Standalone and foreground commands

```sh
uv run --locked rt4fv --no-browser
uv run --locked ssddr-online
```

Run each in a separate terminal. The viewer defaults to <http://127.0.0.1:5000/> and opens a browser unless disabled. `python run.py` in the activated environment calls the same viewer. The reducer listens at <http://127.0.0.1:5001/>. For a foreground integrated server use [rt4fv --integrated with explicit archive options](docs/rt4-archive-pilot.md#integrated-rt4-prototype).

The [archive utilities](docs/rt4-archive-pilot.md) include `rt4-archive-refresh` for live indexes, `rt4-archive-init` for snapshot inventory and `rt4-archive-inspect` for manifest entries. Use `--help` for their arguments.

## Load and explore spectra

Start with `rt4fv` and choose one or more reduced RT4 FITS files, or launch with local files already selected.

```sh
uv run --locked rt4fv 'sample_data/*.fits'
```

The server listens on `127.0.0.1:5000` by default. Use `--port` to select another port or `--no-browser` to open the viewer manually.

Select an observation with **Choose observation…**, the dynamic spectrum, or the light curve. Clicking the dynamic or single spectrum selects a radio velocity. The light curve uses the covered native channel and SALSA noise estimate from each observation. The dynamic spectrum uses physical UTC MJD and masks cadence gaps longer than 30 days by default. Zooming it also updates the visible range of the corresponding companion plot. [Workspace layout and trace controls](docs/rt4svpp-online-workspace-layout.md) · [Native grids, integration and exports](docs/rt4svpp-online-native-grids.md)

Once the map loads, switching between I, V, LHC and RHC works locally. The first map includes both circular polarizations and may take longer to load. Stokes V uses (RHC − LHC) / 2.

Use **Display…** for log colors, gap masking and the palette. **D/G** set
the lower and upper physical limits and **L/P** set the first and last
epoch. **Reset Zoom** or **B** keeps these limits. **Analysis bounds →
Reset analysis range** keeps the camera. **Integrate reference channels**
uses one-based inclusive channels on compatible grids. The readout names
the reference epoch. **Integrate km/s** selects native centers in the
physical interval on each grid. Check **Sampled ranges…** in Diagnostics
or on the selected interval curve. See the [control guide and verification](docs/rt4-119.md).

Use **Export native table…** in Dynamic Spectrum to download all active epochs or the current **Analysis bounds** as CSV tables in a ZIP. In **Single Spectrum**, use **Compare** to type a reference velocity or click the plot. Each visible trace reports its own channel, actual velocity, amplitude and unit. [Instructions, screenshots and column definitions](docs/rt4-066-067/README.md)

When collecting or directly exporting a light curve, **Full time range** includes every observation even while zoomed. Choose **Current viewport** for visible time cells or **Custom range** for inclusive UTC MJD limits. Check the actual dates and observation count before confirming. In **Light Curve**, hover for precise dates and use Export to download one numbered curve or the whole collection. Each curve retains its own observations for downloads and periodicity. [Time selection, screenshots and verification](docs/rt4-126.md)

Choose **Add flux & profile curves…** in Dynamic Spectrum. Set the velocity window, time range and polarization, then choose any combination of integrated flux density (default), velocity centroid, FWHM and peak velocity. Each becomes a separate Light Curve trace. To reuse a physical interval, choose **Integrate velocity** and use **Add flux & profile curves…** in Diagnostics. Repeat for other windows. [Selection rules, numerical checks and examples](docs/rt4-050-051.md)

For I, LHC and RHC a finite, strictly positive native peak must reach five times the
RMS. At zero RMS a positive peak qualifies, while a maximum of zero in a
negative spectrum gives `zero_signal`. Invalid noise gives `missing_rms`
when signal samples exist. In the absence of finite samples, the status is
`unavailable`. Signed Stokes V retains its own diagnostics. Keep the signed
area and peak amplitude when using the exported profile status.

For blended lines, centroid and width describe the observed profile within the window. The dominant peak can switch components. A missing half-height crossing leaves FWHM unavailable for that epoch. Click a numbered legend entry or select a trace in **Manage traces…** to analyze its period. Velocity diagnostics use unweighted GLS even when experimental intervals are displayed. Integrated flux retains propagated uncertainty and optional weighting.

**Experimental profile intervals (RT4-069).** In Light Curve, select a centroid,
FWHM or peak velocity in **Manage traces…** and choose **Intervals…**. Choose
the covariance model in Diagnostics. Request Fieller and local delta σ for
the centroid or Gaussian perturbations of the observed row for any profile.
Pick the nominal mass and, for simulations, draws and seed. **Calculate**
runs one polarization in cancellable batches. Closing the panel stops further
batches and requests cancellation of the current one. The server checks
between epochs and simulation blocks. A failed attempt can be retried.
Only a fully completed calculation replaces the previous plot and CSV.
A completed result stays with this trace until removal, replacement or a
model change. Select **Export intervals CSV** inside this dialog to save
the snapshot with its original observation IDs, MJD and diagnostics.
Regular exports and period searches retain their original semantics.

The viewer assigns a fresh 32-character lowercase hex `job` to each interval
GET. Send DELETE to the same revision's `integrated-light-curve/<job>`
with the session CSRF header to stop an active batch. The operation is
idempotent and uses no science slot. Closing or replacing a revision also
retires all its jobs. The viewer's Waitress launcher allows one request of
lookahead to detect direct disconnects. Proxies may keep the upstream socket
open. Explicit cancellation needs a free HTTP thread and can race request
startup. Older clients without a token retain bounded batches. With a finite
`SCIENCE_CONCURRENCY` callers can receive HTTP 503 until a slot is released.

For Monte Carlo FWHM, the bar is hidden when the measured width falls
outside the ordered interval beyond floating-point roundoff. The measured
point stays in the plot and in automatic scaling. Hover to inspect the
endpoints and the reason. The CSV keeps both endpoints, the estimator
status and a separate `measurement_outside_interval` flag. Hidden endpoints
do not expand the axes. Check for competing peaks and missing crossings.

Bars show absolute endpoints in km/s. Simulation quantiles condition on
detection and validity and can miss the observed value. Perturbing noisy
data is a sensitivity test. A nominal mass does not guarantee confidence
coverage. Unstable ratios, split sets and missing intervals have no bar.
Inspect the status, roots, valid count and detection count in the CSV.
Peak sets use one-based channel numbers. Channel counts divided by
detections give selection probabilities. A stable peak channel does not
resolve sub-channel velocity. These experiments condition on the baseline
and omit calibration and rest-frequency errors.

Use **Replace Dataset** to load a different series. If any file fails validation, the active dataset stays open. Use **Close Dataset** to release it immediately. Datasets belong to the current browser session and are held in memory while the server is running.

See the [Phase 1A implementation record](docs/architecture_audit.md#phase-1a-implementation) for API routes, scientific policies, limits and verification.

### Compare light curves on a shared MJD axis

In **Light Curve**, choose **Layout → Stacked** to compare single-channel
and velocity-average flux densities with integrated flux. **Side by side**
uses one row, and **Grid** expands in two columns. Scroll within the
figure on smaller screens. **Single** is the default and keeps its own
zoom. Click a numbered key or use **Manage traces…** to select the
**Analysis** source. **Curve tools…** contains the legend switch, Remove
Last and Clear. **Analyze periodicity… → Compute → Expand phase** gives the
folded curve more room. **Export tables (ZIP)** saves the periodogram,
spectral window and phase-folded samples. Use **Export figure…** in Light
Curve for PNG or PDF.

Automatic panels separate quantities and different declared units.
Fully undeclared measurements share a labelled unknown scale within a
quantity. Incomplete, malformed or conflicting declarations get separate
axes. No amplitude units are inferred. Centroid and peak velocity share
**Line position** in km/s. FWHM has a separate **Line width** scale in km/s.
Use **Export all…** for an ordered ZIP of distinct selections, including
hidden curves. One selection downloads directly as CSV or TXT.

Collect two integrated curves and choose **Manage panels…**. Select the
second **Curve** and **Split into new panel**, then **Side by side**.
Edit titles, change order with **Up** and **Down**, or uncheck **Show
panel** to hide other groups. You can also create a panel and move
curves into empty or compatible panels. Removing a panel returns its
curves to a compatible or newly created group. **Automatic groups**
restores grouping and fits the figure. These actions preserve individual
curve visibility and analysis selection.

Wheel zoom, box zoom and pan in any panel. Time is shared and each
vertical scale is independent. Use **Reset time** for the visible MJD
union, **Reset Y** to fit one panel including finite errors, or the
workspace **Reset zoom** for both. The cursor reports nearby finite
samples within eight CSS pixels of the cursor time. Compare the actual
MJDs shown for each series. The readout leaves gaps unfilled.

The heading shows the quantity, units and keys for visible curves.
Hover temporarily replaces the first line with sample readings. If a
large key exceeds the available rows, **Manage traces…** lists all
series. Year appears above the first row and MJD below the last.
When the panels scroll vertically, each retains its MJD labels.

Use **Export figure…** for the entire enabled layout, including panels
outside the viewport. Choose a high-resolution PNG or a single-page PDF
and optionally use **White background**. Both replay the Canvas renderer
at up to three times logical resolution. PDF embeds a lossless raster.
Both formats include all visible series keys even if **Show legend**
is off. A long key increases only its own row’s height. The PNG button
on an individual plot also includes both time axes and omits the cursor.
See [RT4-049 visual checks](docs/rt4-049-light-curve-density.md).
Very large figures may require fewer enabled panels. The layout belongs
to the current Light Curve collection. Scientific data exports and
periodicity plots keep their existing controls.

## Tests

```sh
uv run --locked python -m pytest -q
node --test tests/*.test.cjs
```

## Native measurements and noise

Use the locked SALSA 1.0.0 dependency. Remove any development source
override before syncing. Start a fresh viewer process and reload the original
FITS selection when comparing measurements across versions.

FITS ingestion zeros 24 channels on each edge. Channel ranges are one-based
and inclusive. For 1205–1252 integration includes 48 centers. Physical
intervals include native centers on each grid with explicit coverage. A
singleton supports an arithmetic mean and retains the per-epoch RMS, while
area and propagated error require at least two valid centers.

New revisions use `mad3x5_pooled_within_region_std_v1`. Each polarization
uses channels 26–300 and N−299 through N−25 at its own native width.
Below 600 channels the default RMS is unavailable. Within each window,
discard nonfinite samples and repeat the median and 1.482602218505602 × MAD
calculation on survivors. Reject only deviations above 3σ. Stop at a stable
mask or five passes. Pool the squared residuals about the two surviving
regional means with total count minus two degrees of freedom. Empty regions
or no degrees of freedom give NaN. Observation Properties and RMS CSV
show clipping diagnostics. The upload form retains the old pooled and
historical RMS choices. They reproduce the noise algorithms only.

### Integrated errors (RT4-068)

In standalone and archive workspaces choose **Diagnostics → Integrated Light
Curve → Errors**. The choice applies to collected integrals too. Hover a point
for its model, reason and signed S/N. Model changes reuse the two sets of
scalar errors in memory. Reopen periodicity on an affected trace for new
weights and folds. A new workspace starts in Auto.

* **Auto** accepts a unique HDU 1 `RT4SMTH=HANN1FULL` card, written by SALSA
  for new full-rate single-pass RAW reductions. It also recognizes the
  PI-confirmed historical RT4 convention, including AVR conversions,
  on original 2048-row Pol 1/Pol 2 tables with TELESCOP=RT4, MYLOVE if
  specified and full-band coordinates. No file edits or settings are needed.
  Exports report `rt4_native_pi_hanning_v1` and `pi_confirmed_rt4_history`.
  Unverified geometry and other observatories without a declaration give
  `fallback_unknown` and independent errors.
* **Hanning ×1** explicitly assumes this history for unknown history.
  Conflicts and incompatible smoothing, decimation or resampling in either
  header block Hanning. The historical
  **Independent** option retains all weights including the zeroed edges.
* Only the analytical model drops noise weights for the 24 deterministic
  channels on each edge. Both use native trapezoids and the existing RMS.
  Errors are conditional on the fitted baseline and exclude flux calibration.

The integration GET and export POST accept `integration_model` as `auto`,
`independent_trapezoid_v1` or `hanning_single_pass_trapezoid_v1`. RT4B v1
retains `rms` as effective error. Look up `model_choices[integration_model][smoothing[i]]`
for each epoch. Request `models=1` for extra binary `independent`, `hanning`
and `channel_rms` arrays. Integration tables append model, smoothing, reason
and all three quantities. The Hanning column for unknown history is a
conditional comparison. RMS is in native amplitude units, integrated errors
in amplitude times km/s. Model-bearing periodicity snapshots are checked
against the dataset. Legacy snapshots retain their submitted errors.

In I, LHC and RHC, a positive peak at or above 5 RMS passes the emission
test. Stokes V retains signed diagnostics. With unavailable RMS or a flat
zero signal, all three velocity diagnostics are unavailable. RT4B carries
`profile_status`, `profile.peak_flux` and `profile.noise` alongside the
three quantities in km/s. Profile tables include status, noise and the
`profile_method` identifier. An emission peak below 5 RMS yields
`below_5sigma`. A single channel can meet the test independently of FWHM,
resolution or adjacent samples. Missing
values break curves, remain in tables as nan and retain observation IDs.
Periodograms use eligible measurements. Download headers identify the
estimator, region policy and window reference.

See the [changelog](CHANGELOG.md) for release history.

## SSH tunnel for researchers

For an authorized account on a loopback-only pilot, forward the port from your workstation.

```sh
ssh -N -L 127.0.0.1:8090:127.0.0.1:8090 username@server
```
