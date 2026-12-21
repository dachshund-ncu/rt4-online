# Changelog

## 0.5.0 — Unreleased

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
- Separated historical discrete archive tests from the shipped inclusive ±16 MHz rules. Added boundary and interoperability coverage. See the [S.T3 report](docs/salsa-0-3-0-integration.md).
