# Changelog

## 0.5.0 — Unreleased

- Renamed the integrated project to RT4 Online. The distribution stays `rt4-online`. Update Python imports to `rt4_online`. The [migration guide](docs/rt4-online-0-5-0-migration.md) covers existing installations and rollback.
- Added `rt4-online` and `python -m rt4_online` for the managed Linux pilot. Preserved the shell launcher, standalone commands, archive utilities, operator settings and archive generations.
- Updated wheel resources, worker and refresh subprocesses, browser titles and development tools. Newly exported SSDDR FITS products report the installed release in the primary VERSION card.

- Integrated NCU-SALSA 0.3.0. SSDDR Online saves REST handling with each prepared observation and shows transition and tuning details. Manual FITS now include selection diagnostics. Corrected the worker’s installed distribution lookup.
- RT4SV++ Online displays recorded REST provenance in Observation Properties and marks missing history as unknown.
- Separated historical discrete archive tests from the shipped inclusive ±16 MHz rules. Added boundary and interoperability coverage. See the [S.T3 report](docs/salsa-0-3-0-integration.md).
