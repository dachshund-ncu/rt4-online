# NCU RT4 simple spectrum viewer

A local browser viewer for reduced FITS observations from the Nicolaus Copernicus University 32-meter radio telescope.

## Start Archive, RT4SV++ Online and SSDDR Online together

On Linux with Git and uv, run these commands for a new installation. The checkout selects Python 3.13.

```sh
git clone https://github.com/dachshund-ncu/rt4-simple-fits-viewer.git
cd rt4-simple-fits-viewer
uv sync --locked
cp -n configs/archive.conf.example configs/archive.conf
nano configs/archive.conf
```

Set **`RT4_ARCHIVE_ROOT`** to the absolute path of your existing FITS archive. This is the only required setting. Start the pilot now and on subsequent visits with

```sh
./start_archive.sh
```

Wait for **Archive ready** and open <http://127.0.0.1:8090/> on the server. First startup builds the index and prepares astronomy resources. Use `./start_archive.sh status` to check readiness and `./start_archive.sh stop` to stop.

Git ignores `configs/archive.conf` and the older root `archive.conf`. The launcher selects the first available file in that order, falling back to `~/.config/rt4-pilot/archive.conf`. Environment variables override individual settings. Files are never merged. Existing installations that relied on a built-in archive path must now set the root explicitly. See the [pilot guide](docs/dachstud-pilot.md) for trusted LAN access, migration, updates and per-user state.

[Molecular transitions](configs/transitions.yaml) determine archive acceptance and the band directory. The supplied rules cover both historical settings for `CH3OH 6668`, `CH3OH 12178` and `H2O 22235`. After editing the registry, run `./start_archive.sh refresh` or wait for the next scheduled scan. Keep the existing index. See the [configuration guide](docs/archive-configuration.md) and [migration measurements](docs/archive-transitions-verification.md).

## Install

For the standalone viewer use Python 3.11 or newer and Git. The scientific dependency and its astronomy dependency are pinned to specific Git revisions. The initial install needs access to those revisions and the Python package artifacts. Once installed, the viewer can load FITS files and display plots offline.

With uv:

```sh
uv sync --locked
uv run rt4fv
```

With pip in a virtual environment:

```sh
python -m pip install .
rt4fv
```

## Load and explore spectra

Start with `rt4fv` and choose one or more reduced RT4 FITS files, or launch with local files already selected:

```sh
rt4fv 'sample_data/*.fits'
```

The server listens on `127.0.0.1:5000` by default. Use `--port` to select another port or `--no-browser` to open the viewer manually.

Select an observation with **Choose observation…**, the dynamic spectrum, or the light curve. Clicking the dynamic or single spectrum selects a radio velocity. The light curve uses the covered native channel and SALSA noise estimate from each observation. The dynamic spectrum uses physical UTC MJD and masks cadence gaps longer than 30 days by default. Zooming it also updates the visible range of the corresponding companion plot. [Workspace layout and trace controls](docs/rt4svpp-online-workspace-layout.md) · [Native grids, integration and exports](docs/rt4svpp-online-native-grids.md)

Use **Replace Dataset** to load a different series. If any file fails validation, the active dataset stays open. Use **Close Dataset** to release it immediately. Datasets belong to the current browser session and are held in memory while the server is running.

See the [Phase 1A implementation record](docs/architecture_audit.md#phase-1a-implementation) for API routes, scientific policies, limits and verification.

## Integrated RT4 prototype

With a live index or approved snapshots configured, add `--integrated` to `rt4fv` to start on Archive and switch between RT4SV++ Online and SSDDR Online. See the [launch command and catalogue guide](docs/rt4-archive-pilot.md#integrated-rt4-prototype).

## SSDDR Online

Run `uv run --locked ssddr-online` and open `http://127.0.0.1:5001/` for the standalone reducer. Add RAW archives and choose manual review, **Auto reduce selected** or **Reduce all**. You can inspect and edit automatic results before use. Download its confirmed FITS directly or download all completed products as a ZIP. See the [reducer guide](docs/ssddr-online.md) and [Desktop 1.41 automatic workflow](docs/ssddr-online-automation.md).

## Tests

```sh
uv run --locked python -m pytest -q
```

## Noise estimator

New dataset revisions use the pooled standard deviation. Choose **Historical
RMS** in the upload form or send `noise_estimator=desktop_about_zero_n_minus_1_v1`
in the multipart request to reproduce historical response and download values.
The selected mode lasts for the dataset revision. API packets expose
`noise_estimator`, `noise_region_policy` and `noise_window_reference`. SALSA FITS
metadata and live nearest-velocity previews use `salsa_fits_edges_25_300_v1`.
Desktop-compatible color, diagnostics and exports use
`rt4svpp_native_noise_windows_v1` with their established native or common-width
domain. Download responses identify the estimator and domain in
`RT4-Noise-Estimator`, `RT4-Noise-Region-Policy` and
`RT4-Noise-Window-Reference` headers. These headers preserve existing TXT, CSV
and ZIP table layouts. Automated clients can persist them with a download.

Use the locked NCU-SALSA v0.3.0 distribution. The [integration report](docs/salsa-0-3-0-integration.md)
covers the SSDDR rest frequency preference, FITS provenance, archive rules and joint analysis limits.
See the [changelog](CHANGELOG.md).


## addidtional: ssh tunnel (for researchers)
type:
```bash
ssh -N -L 127.0.0.1:8090:127.0.0.1:8090 username@server
```
