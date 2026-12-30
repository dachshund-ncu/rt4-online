# Changelog

## SALSA 1.0.0 (unreleased)

- Updated the [scientific backend](https://github.com/dachshund-ncu/ncu-salsa-rt4/commit/a5fe46c17f13f18e5b0d0da926eb61cda0c31169) for RT4 Online and SSDDR Online. The RAW reader now keeps complete pairs when the last scan has no partner and normalizes historical right ascension fields with 60 seconds. Existing observing mode controls are unchanged.

## RT4-069 (unreleased)

- Online uses [SALSA 0.8.0](https://github.com/dachshund-ncu/ncu-salsa-rt4/releases/tag/v0.8.0) for optional centroid, FWHM and peak velocity intervals on native profiles. Existing measurements and time-series weights are unchanged.
- Light Curve retains measured widths and flags Monte Carlo intervals that exclude them. Hover and CSV keep the endpoints and status even when the bar is hidden.

## RT4-073 (unreleased)

- SSDDR derives continuum defaults from the actual scan or stack and selected mode. Review shows effective support, origin and extrapolation. Explicit refitting can regenerate defaults. Automatic jobs report rejected support and preserve model masks.
- G111.25 on 2017-03-18 is the PI-confirmed frequency-switch reference. Forced ON/OFF remains a computational stress test. The baseline corrections were introduced in [SALSA 0.7.1](https://github.com/dachshund-ncu/ncu-salsa-rt4/releases/tag/v0.7.1).

## RT4-068 (unreleased)

- Integrated curves in Auto use confirmed Hanning provenance, including the PI-confirmed historical native RT4 and AVR convention. Diagnostics switches models locally. Exports append the alternatives and decision per epoch. New RAW products carry the SALSA smoothing card.

## 0.5.0 — Unreleased

- [RT4-044](docs/rt4-044-integrated-light-curves.md) adds integrated flux density curves for editable radio velocity and epoch ranges. Light Curve separates dimensions, exports mixed collections and supports periodicity on the selected integral with propagated uncertainty.

- [RT4-012 and RT4-013](docs/rt4-012-013-trace-management.md) add batch removal to Light Curve and Single Spectrum. Removing the active trace clears its selection. Late periodicity snapshots are released. Set default range fits visible, valid samples on each native axis, including light-curve uncertainties.

- [RT4-009](docs/archive-transitions-rt4-009.md) extends the default archive registry to 16 settings aligned with NCU-SALSA 0.3.1. M, X and K keep their directories. HI, OH, exOH, H213CO and H2CO use 13 new directories. The two H213CO settings stay separate. Archive tabs wrap and the summary recognizes decimal label suffixes. Review external registry overrides separately.

- The Archive now [identifies transitions by effective FITS rest frequency](docs/archive-frequency-identification-a3-4.md). Historical MOLECULE discrepancies appear in the catalogue, import review and Observation Properties. The first refresh upgrades the live index from cached evidence. Joint operations retain their independent REST and grid tolerances.

- [Historical filename differences](docs/archive-filename-compatibility-a3-3.md) now appear in the live Archive summary and Observation Properties. An ordinary refresh recovers otherwise valid observations and keeps exact basename flags, independent review reasons, upload checks and pinned memberships intact.

- [Historical FITS amplitude units](docs/archive-amplitude-unit-audit-a3-2.md) can be missing alongside a consistent declared unit. Viewer counts, per-hand Properties and exports show incomplete coverage. Conflicting declarations still block joint analysis. Session flags support selecting a compatible subset.

- [Archive collections and OBJECT filtering](docs/archive-unified-source-loading-a3-1.md) open authorized aliases for the same source directory, band and transition in one viewer revision. Added exclusion counts, combined summaries and coordinated publication for independent flag lists. Existing IDs, approvals and replacement evidence are unchanged.

- Added [controlled observation replacement](docs/archive-replacement-a3-report.md) for explicitly authorized live imports, including SSDDR transfers. Review and compare individual or bulk selections. Keep original FITS versions, paths and flags, with recovery tied to index publication. Replacement defaults to disabled.

- Renamed the integrated project to RT4 Online. The distribution stays `rt4-online`. Update Python imports to `rt4_online`. The [migration guide](docs/rt4-online-0-5-0-migration.md) covers existing installations and rollback.
- Added `rt4-online` and `python -m rt4_online` for the managed Linux pilot. Preserved the shell launcher, standalone commands, archive utilities, operator settings and archive generations.
- Updated wheel resources, worker and refresh subprocesses, browser titles and development tools. Newly exported SSDDR FITS products report the installed release in the primary VERSION card.

- Integrated NCU-SALSA 0.3.0. SSDDR Online saves REST handling with each prepared observation and shows transition and tuning details. Manual FITS now include selection diagnostics. Corrected the worker’s installed distribution lookup.
- RT4SV++ Online displays recorded REST provenance in Observation Properties and marks missing history as unknown.
- Separated historical discrete archive tests from the original M, X and K inclusive ±16 MHz rules. Added boundary and interoperability coverage. See the [S.T3 report](docs/salsa-0-3-0-integration.md).
