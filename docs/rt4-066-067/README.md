# Native tables and amplitude comparison

## Export a dynamic spectrum

Open local FITS files or an archive series. In **Dynamic Spectrum** choose **Export native table…**. This produces numerical CSV tables. The plot download button saves an image and the Archive download preserves original FITS.

- **Entire active dataset** includes every native channel in every active observation.
- **Selected analysis bounds** uses the first and last observations and radio velocities from **Analysis bounds**. Click a sample and use **L** or **P** to set the first or last epoch, **D** or **G** to set the lower or upper velocity. Both endpoints are included. Use **Choose observation…** to distinguish simultaneous observations. **B** restores the full bounds.

Review the epoch numbers, UTC dates and unrounded velocity interval, then choose **Download CSV tables (.zip)**. Cancel an active transfer in the browser's download manager. The server validates ownership, revision and endpoint IDs. A changed revision requires a fresh selection. An in-progress download stays on the revision it started with.

![Export scope and current analysis bounds](native-export.png)

## Read the ZIP

The archive contains UTF-8 comma-separated tables with headers and a JSON description. Preserve full floating-point precision when importing. With pandas use `float_precision="round_trip"` and read `observation_id` as text. With Python's standard library you can read one row at a time.

```python
import csv
import io
import zipfile

with zipfile.ZipFile("dynamic_spectrum_epochs_1_to_5.zip") as archive:
    with archive.open("samples.csv") as data:
        for row in csv.DictReader(io.TextIOWrapper(data, encoding="utf-8", newline="")):
            if row["edge_zeroed"] == "0":
                print(row["observation_id"], int(row["channel"]), float(row["I"]), row["unit"])
```

**samples.csv** follows the Desktop native long-table order. It retains the ISO column and carries units in a dedicated column. The number of rows per epoch can vary.

| Fields | Meaning |
|---|---|
| `nr`, `observation_id` | One-based position in the active revision and stable ID in this dataset. IDs distinguish equal MJDs. They can change on a new upload. |
| `time_in_isoformat`, `MJD`, `year` | Original UTC ISO time, UTC modified Julian date in days and decimal Gregorian year. |
| `channel`, `V_lsr (km/s)` | One-based index on the decoded native axis and actual radio LSRK velocity of that center. |
| `I`, `V`, `LHC`, `RHC` | Unrounded SALSA amplitudes. I = (LHC + RHC) / 2 and signed V = (RHC − LHC) / 2 at the admitted precision. |
| `I_error`, `V_error`, `LHC_error`, `RHC_error` | Per-epoch, per-polarization noise repeated for every channel, in the amplitude unit. |
| `rest_frequency_hz`, `unit` | Original REST in Hz and observation unit diagnostic. Undeclared, partial or malformed units carry no assumed calibration. |
| `coverage`, `edge_zeroed` | Selection coverage as below. 1 marks one of the 24 channels zeroed at either edge on admission. These zeros are placeholders. An interior measured zero has 0 here. |

**observations.csv** includes one row per selected epoch, even when it contributed no centers. It repeats observation identity, UTC ISO, MJD, REST, unit, coverage and the four noise values. Join by `observation_id` within the same revision.

| Additional fields | Meaning |
|---|---|
| `filename`, `OBJECT`, `axis_policy` | Input basename, original FITS observation label and SALSA axis convention. OBJECT alone does not establish physical identity. |
| `archived_flag` | 1 for an originally excluded member restored in this session. Active session exclusions never enter either table. A local upload list can remove files before admission. |
| `native_count`, `first_channel`, `last_channel`, `count` | Native width, inclusive local channel limits and number of selected centers. Empty intervals have blank channel limits and count 0. |
| `noise_windows` | JSON array of zero-based half-open index pairs on the entire native spectrum. Empty for unavailable clipped windows. |
| `I_rejected_passes`, `V_rejected_passes`, `LHC_rejected_passes`, `RHC_rejected_passes` | JSON array of [rejected count, passes] per window for clipped noise. Blank for historical estimators. |

**selection.json** records format `rt4-native-1`, dataset and revision, Online and SALSA versions, inclusive first and last epochs, `inclusive_centers_kms` (null for full native), time and velocity conventions, zeroed edge width and noise estimator, policy, window reference and method.

### Coverage and noise

Rows follow active epoch order, then increasing local channel number, even for a descending axis. Full native exports use `full_native`. A bounded export tests each physical center independently with no tolerance. `covered` means both limits lie within the outer centers and at least one center is selected. `partial` includes only the available centers when a limit extends beyond that span. `unavailable` means zero matching centers, including an interval between centers. Even an entirely empty interval gets an observation summary. Epochs outside the time selection are omitted.

The reader retains each observation's calibration, including the RT4 full-band BW/N rule and historical REST differences. No resampling, display decimation, gap filling, color mapping or detection cut enters the table. The 30-day time mask affects the image only. The reader rejects invalid FITS hands at admission. Non-finite decoded values or unavailable noise are written as `nan` independently in each field. No replacement channel is used.

The default [SALSA noise estimator](../../README.md#native-measurements-and-noise) uses native windows `[25:300]` and `[-300:-25]` for N ≥ 600, separately clipping at 3σ using median and scaled MAD for at most five passes. It pools the surviving within-window residuals with corrected degrees of freedom. Clipping only affects noise. An explicit historical estimator uses the same native-width policy as Diagnostics and records its windows. The profile detection threshold of 5σ never filters ordinary amplitudes.

## Compare visible spectra

1. Select an observation and polarization in Dynamic Spectrum. Right-click the map and choose **Add to Single Spectrum View**. Repeat for other observations. The active observation determines the added spectrum.
2. Open **Single Spectrum** and choose **Compare**. Enter a radio velocity in km/s or click inside the plot. The dashed marker follows the requested coordinate within the current view. Dragging still zooms or pans.
3. Match rows to traces by color, epoch and polarization. **Manage traces…** lets you hide, restore, remove or change the polarization of an individual observation. An epoch mean retains its collected polarization and shows the endpoint IDs. Choose **Compare** again to collapse the table.

![Comparison at a shared requested velocity with two simultaneous epochs and one uncovered spectrum](compare.png)

Each visible spectrum uses its own native grid. Internal midpoints belong to the higher physical velocity, including on a reversed axis. Both outer half-channel edges are included. Outside these edges the row reports **Outside coverage**. At a zeroed edge or non-finite sample the selected channel and velocity remain visible with the reason in the amplitude column. No neighboring sample replaces it. The table shows Δv = native velocity − requested velocity. It never moves the requested coordinate to a different grid.

Compare signed amplitudes only in compatible known units. The table reports unknown units and warns when a common unit is unavailable. Existing joint-map checks still block conflicting declared units or incompatible transitions. The comparison uses collected samples in the browser and leaves the live selection alone. No amplitude ratios or differences are calculated.
