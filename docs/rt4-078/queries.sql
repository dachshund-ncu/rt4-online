-- User operations. Server-owned context and enabled_dataset come from the policy fixture.
-- name: discovery
SELECT DISTINCT dataset_id, fits_object, band_id, line_id FROM visible
ORDER BY dataset_id LIMIT :page_size OFFSET :offset;

-- name: groups
SELECT DISTINCT v.dataset_id, v.fits_object FROM visible v JOIN dataset d USING (dataset_id)
WHERE d.directory=:directory AND v.band_id=:band AND v.line_id=:line ORDER BY v.dataset_id;

-- name: search
SELECT DISTINCT s.source_id, s.name FROM visible v JOIN source s USING (source_id)
WHERE s.name=:name ORDER BY s.source_id;

-- name: alias
SELECT DISTINCT v.source_id, a.label FROM visible v JOIN alias a USING (product_id)
WHERE a.search_key=:alias AND v.source_id IS NOT NULL
  AND (a.public_label=1 OR v.catalogue='internal') ORDER BY v.source_id, a.label;

-- name: metadata
SELECT obs_id, telescope_id, dataset_id, fits_object, line_id, mjd_utc, product_id,
       version_key, sha256, catalogue, decision_ref, native_unit, excluded FROM visible WHERE obs_id=:obs;

-- name: counts
SELECT dataset_id, count(*) AS originals, sum(1-excluded) AS to_open
FROM visible GROUP BY dataset_id ORDER BY dataset_id;

-- Current file-level exclusions apply to Open. Pinned analyses replay their own masks.
-- name: open
SELECT v.obs_id, v.product_id, v.version_key, v.sha256, r.reduction_id, v.catalogue, v.decision_ref, v.mjd_utc
FROM visible v JOIN product_location l USING (product_id)
LEFT JOIN verified_reduction r USING (product_id)
WHERE v.dataset_id=:dataset AND NOT v.excluded ORDER BY v.mjd_utc, coalesce(l.live_path,l.history_order_key), v.obs_id;

-- Keep authorized originals, including flagged files, in bulk downloads.
-- name: downloads
SELECT v.obs_id, v.product_id, v.version_key, v.sha256, r.reduction_id, v.catalogue, v.decision_ref, v.excluded
FROM visible v JOIN product_location l USING (product_id)
LEFT JOIN verified_reduction r USING (product_id)
WHERE v.dataset_id IN (:dataset,:second,:third) ORDER BY v.mjd_utc, coalesce(l.live_path,l.history_order_key), v.obs_id;

-- Exact handles are revalidated before streaming. Return no storage locators.
-- name: direct_fits
SELECT product_id, sha256 FROM authorized_product WHERE product_id=:product AND sha256=:digest;

-- name: historical
SELECT a.obs_id, a.telescope_id, a.product_id, a.version_key, a.sha256, r.reduction_id,
       coalesce(r.calibration_state,'unknown') AS calibration_state
FROM authorized_product a LEFT JOIN verified_reduction r ON r.product_id=a.product_id
WHERE a.obs_id=:obs AND a.telescope_id=:instrument AND a.product_id=:product
  AND a.version_key=:version AND a.sha256=:digest
  AND (:paper IS NULL OR EXISTS (SELECT 1 FROM policy.published_product pp
       WHERE pp.product_id=a.product_id AND pp.paper_id=:paper AND pp.approved=1 AND pp.extent='full'));

-- name: by_source
SELECT obs_id FROM visible WHERE source_id=:source ORDER BY mjd_utc, obs_id;

-- name: without_hartrao
SELECT obs_id FROM visible WHERE source_id=:source AND telescope_id<>'HartRAO'
ORDER BY mjd_utc, obs_id;

-- name: telescope
SELECT obs_id FROM visible WHERE telescope_id=:telescope ORDER BY mjd_utc, obs_id;

-- name: common_line
SELECT telescope_id, count(*) AS points FROM scientific_point
WHERE source_id=:source AND line_id=:line GROUP BY telescope_id ORDER BY telescope_id;

-- name: simultaneous
WITH selected AS (
    SELECT obs_id, telescope_id, mjd_utc, product_id, sha256, reduction_id, catalogue, decision_ref
    FROM scientific_point WHERE source_id=:source AND line_id=:line
)
SELECT l.obs_id AS first_obs, r.obs_id AS second_obs,
       l.product_id AS first_product, r.product_id AS second_product,
       l.sha256 AS first_sha256, r.sha256 AS second_sha256,
       l.reduction_id AS first_reduction, r.reduction_id AS second_reduction,
       l.catalogue AS first_catalogue, r.catalogue AS second_catalogue,
       l.decision_ref AS first_decision, r.decision_ref AS second_decision
FROM selected l JOIN selected r
ON l.mjd_utc=r.mjd_utc AND l.telescope_id<r.telescope_id ORDER BY l.obs_id, r.obs_id;

-- name: series
SELECT obs_id, catalogue, decision_ref, mjd_utc, telescope_id, config_id, product_id, version_key, sha256,
       time_original, time_scale, epoch_reference, line_id, native_unit, reduction_rest_hz,
       axis_convention, reduction_id, salsa_version, calibration_state, owner, contact,
       citations, needs_coauthorship
FROM scientific_point WHERE source_id=:source AND line_id=:line ORDER BY mjd_utc, obs_id;

-- name: export
SELECT obs_id, catalogue, decision_ref, product_id, version_key, sha256, source_id, telescope_id, config_id, project_id,
       line_id, mjd_utc, time_original, time_format, time_scale, epoch_reference, excluded,
       native_unit, reduction_rest_hz, axis_convention, reduction_id, salsa_version,
       application, application_version, calibration_state, owner, contact, citations, needs_coauthorship
FROM scientific_point WHERE source_id=:source AND line_id=:line ORDER BY mjd_utc, obs_id;

-- name: raw_access
SELECT DISTINCT i.input_id, i.sha256 FROM permitted_input i JOIN verified_reduction r USING (product_id)
JOIN reduction_raw u USING (reduction_id) JOIN raw_input a USING (raw_id)
WHERE i.product_id=:product AND i.output_sha256=:digest AND i.kind='raw' AND i.input_id=a.raw_id
  AND i.sha256=a.sha256 AND a.status='verified' ORDER BY i.input_id;

-- name: calibration_access
SELECT DISTINCT i.input_id, i.sha256 FROM permitted_input i JOIN verified_reduction r USING (product_id)
JOIN reduction_calibration u USING (reduction_id) JOIN calibration_version v USING (calibration_id)
JOIN calibration_artifact a ON a.sha256=v.sha256
WHERE i.product_id=:product AND i.output_sha256=:digest AND i.kind='calibration'
  AND i.input_id=v.calibration_id AND i.sha256=v.sha256 AND a.status='verified' ORDER BY i.input_id;

-- INTERNAL ONLY. Unrestricted audit, maintenance and reduction evidence. Never API results.
-- name: generation
SELECT token, registry_digest, validation_json FROM generation WHERE singleton=1;

-- name: duplicate
SELECT path, product_id FROM physical_file WHERE sha256=:digest ORDER BY path;

-- name: replacement
SELECT path, sha256 FROM physical_file
WHERE fits_object=:label AND line_id=:line AND mjd_utc=:time ORDER BY path;

-- name: review
SELECT reason, path FROM finding WHERE kind='review' ORDER BY path LIMIT 50;

-- name: raw_inputs
SELECT r.reduction_id, u.ordinal, u.role, u.scans_json, a.raw_id, a.sha256, a.status
FROM reduction r JOIN reduction_raw u USING (reduction_id) JOIN raw_input a USING (raw_id)
WHERE r.product_id=:product AND r.output_sha256=:digest ORDER BY u.ordinal;

-- name: calibration_inputs
SELECT r.reduction_id, u.ordinal, u.role, v.table_id, v.calibration_id, v.version_key,
       v.sha256, v.filename, v.valid_from_utc, v.valid_until_utc, a.status
FROM reduction r JOIN reduction_calibration u USING (reduction_id)
JOIN calibration_version v USING (calibration_id) JOIN calibration_artifact a USING (sha256)
WHERE r.product_id=:product AND r.output_sha256=:digest ORDER BY u.ordinal;

-- name: artifact_products
SELECT DISTINCT r.product_id, r.output_sha256 FROM calibration_version v
JOIN reduction_calibration u USING (calibration_id) JOIN reduction r USING (reduction_id)
WHERE v.sha256=:artifact ORDER BY r.product_id;

-- name: published_dependencies
SELECT DISTINCT p.paper_id, p.doi, pp.extent, b.product_id, b.version_key, b.sha256
FROM reduction_calibration u JOIN reduction r USING (reduction_id)
JOIN bound_product b USING (product_id) JOIN policy.published_product pp USING (product_id)
JOIN policy.publication p USING (paper_id)
WHERE u.calibration_id=:calibration AND pp.approved=1 ORDER BY p.paper_id, b.product_id;

-- name: differences
WITH runs AS (
    SELECT * FROM reduction WHERE (product_id=:product AND output_sha256=:digest)
                               OR (product_id=:other AND output_sha256=:other_digest)
), facts(side, field, value) AS (
    SELECT product_id, 'software', json_array(salsa_version, application, application_version) FROM runs
    UNION ALL SELECT product_id, 'mode', mode FROM runs
    UNION ALL SELECT product_id, 'state', calibration_state FROM runs
    UNION ALL SELECT product_id, 'parameter/' || j.key, json_array(j.type, j.value)
              FROM runs, json_each(parameters_json) j
    UNION ALL SELECT product_id, 'calibration/' || u.ordinal, json_array(u.role, v.calibration_id, v.sha256)
              FROM runs JOIN reduction_calibration u USING (reduction_id)
              JOIN calibration_version v USING (calibration_id)
)
SELECT k.field, l.value AS original, r.value AS revised
FROM (SELECT DISTINCT field FROM facts) k
LEFT JOIN facts l ON l.side=:product AND l.field=k.field
LEFT JOIN facts r ON r.side=:other AND r.field=k.field
WHERE (SELECT count(*) FROM runs)=2 AND l.value IS NOT r.value ORDER BY k.field;

-- name: reproducibility
WITH evidence AS (
    SELECT p.product_id, coalesce(l.status='verified',0) AS fits_available,
           r.reduction_id, r.manifest_version, r.manifest_status, r.environment_verified,
           coalesce(r.calibration_state,'unknown') AS calibration_state,
           r.raw_count, r.calibration_count,
           (SELECT count(*) FROM reduction_raw u JOIN raw_input a USING (raw_id)
            WHERE u.reduction_id=r.reduction_id AND a.status='verified') AS verified_raw,
           (SELECT count(*) FROM reduction_calibration u JOIN calibration_version v USING (calibration_id)
            JOIN calibration_artifact a USING (sha256)
            WHERE u.reduction_id=r.reduction_id AND a.status='verified') AS verified_calibration
    FROM product p LEFT JOIN product_location l USING (product_id) LEFT JOIN reduction r USING (product_id)
    WHERE p.product_id=:product AND p.sha256=:digest
)
SELECT *, coalesce(manifest_version=1 AND manifest_status='verified' AND environment_verified=1
                   AND calibration_state<>'unknown' AND verified_raw=raw_count
                   AND verified_calibration=calibration_count, 0) AS ready_to_rerun
FROM evidence;
