-- name: generation
SELECT token, registry_digest, validation_json FROM generation WHERE singleton=1;

-- name: alias
SELECT source_id FROM alias WHERE search_key=:alias ORDER BY source_id;

-- name: groups
SELECT dataset_id, fits_object FROM dataset
WHERE directory=:directory AND band_id=:band AND line_id=:line ORDER BY dataset_id;

-- name: open
SELECT path, mjd_utc, product_id, sha256 FROM member
WHERE dataset_id=:dataset AND NOT excluded ORDER BY mjd_utc, path;

-- name: downloads
SELECT path, mjd_utc, basename, sha256, excluded, list_path FROM member
WHERE dataset_id IN (:dataset,:second) ORDER BY mjd_utc, path;

-- name: duplicate
SELECT path, product_id FROM physical_file WHERE sha256=:digest;

-- name: replacement
SELECT path, sha256 FROM physical_file
WHERE fits_object=:label AND line_id=:line AND mjd_utc=:time;

-- name: review
SELECT reason, path FROM finding WHERE kind='review' ORDER BY path LIMIT 50;

-- name: by_source
SELECT obs_id FROM visible WHERE source_id=:source ORDER BY mjd_utc, obs_id;

-- name: without_hartrao
SELECT obs_id FROM visible WHERE source_id=:source AND telescope_id<>'HartRAO'
ORDER BY mjd_utc, obs_id;

-- name: telescope
SELECT obs_id FROM visible WHERE telescope_id=:telescope ORDER BY mjd_utc, obs_id;

-- name: common_line
SELECT telescope_id, count(*) FROM visible
WHERE source_id=:source AND line_id=:line GROUP BY telescope_id ORDER BY telescope_id;

-- name: simultaneous
WITH selected AS (SELECT * FROM visible WHERE source_id=:source AND line_id=:line)
SELECT l.obs_id, r.obs_id FROM selected l JOIN selected r
ON l.mjd_utc=r.mjd_utc AND l.telescope_id<r.telescope_id ORDER BY l.obs_id, r.obs_id;

-- name: series
SELECT obs_id, mjd_utc, telescope_id, config_id, product_id, sha256,
       calibration_version, native_unit, time_original, time_scale, epoch_reference,
       line_id, reduction_rest_hz, axis_convention, reduction_version, provenance_json,
       owner, contact, citations, needs_coauthorship
FROM visible WHERE source_id=:source AND line_id=:line AND NOT excluded
ORDER BY mjd_utc, obs_id, product_id;

-- name: export
SELECT count(*), max(needs_coauthorship) FROM visible
WHERE source_id=:source AND line_id=:line AND NOT excluded;

-- name: counts
SELECT dataset_id, count(*) AS originals, sum(1-excluded) AS to_open
FROM visible GROUP BY dataset_id ORDER BY dataset_id;
