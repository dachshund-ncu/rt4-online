-- Phase A, empty disposable database only. One current image, no spectral arrays.
PRAGMA foreign_keys = ON;
BEGIN;
PRAGMA user_version = 4;

CREATE TABLE registry (
    digest TEXT PRIMARY KEY NOT NULL CHECK (length(digest) = 64),
    document_json TEXT NOT NULL
);
CREATE TABLE generation (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    token TEXT NOT NULL UNIQUE,
    parent_token TEXT,
    transaction_id TEXT UNIQUE,
    published_utc TEXT NOT NULL,
    archive_namespace TEXT NOT NULL,
    root_identity TEXT NOT NULL,
    registry_digest TEXT NOT NULL REFERENCES registry,
    identification_policy TEXT NOT NULL,
    spectral_policy TEXT NOT NULL,
    decoder_version TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    validation_json TEXT NOT NULL,
    CHECK (token <> parent_token)
);

CREATE TABLE observatory (
    site_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL
);
CREATE TABLE telescope (
    telescope_id TEXT PRIMARY KEY NOT NULL,
    site_id TEXT NOT NULL REFERENCES observatory,
    name TEXT NOT NULL
);
CREATE TABLE band (
    band_id TEXT PRIMARY KEY NOT NULL,
    sub_cat TEXT NOT NULL UNIQUE
);
CREATE TABLE receiver (
    telescope_id TEXT NOT NULL REFERENCES telescope,
    config_id TEXT NOT NULL,
    band_id TEXT REFERENCES band,
    setup_json TEXT NOT NULL,
    PRIMARY KEY (telescope_id, config_id),
    UNIQUE (telescope_id, config_id, band_id)
);
CREATE TABLE team (team_id TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL);
CREATE TABLE project (project_id TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL);
CREATE TABLE source (
    source_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    association_evidence TEXT NOT NULL
);
-- Active projection of the validated registry. Different lines can share one band.
CREATE TABLE transition (
    line_id TEXT PRIMARY KEY NOT NULL,
    band_id TEXT NOT NULL REFERENCES band,
    min_hz REAL NOT NULL CHECK (min_hz > 0),
    max_hz REAL NOT NULL CHECK (max_hz >= min_hz),
    settings_json TEXT NOT NULL
);
CREATE TABLE observation (
    obs_id TEXT PRIMARY KEY NOT NULL,
    telescope_id TEXT NOT NULL REFERENCES telescope,
    provider_key TEXT NOT NULL,
    config_id TEXT,
    project_id TEXT REFERENCES project,
    team_id TEXT REFERENCES team,
    source_id TEXT REFERENCES source,
    time_original TEXT NOT NULL,
    time_format TEXT NOT NULL,
    time_scale TEXT,
    epoch_reference TEXT,
    duration_s REAL CHECK (duration_s >= 0),
    precision_s REAL CHECK (precision_s >= 0),
    mjd_utc REAL,
    time_rule TEXT,
    UNIQUE (telescope_id, provider_key),
    FOREIGN KEY (telescope_id, config_id) REFERENCES receiver(telescope_id, config_id)
);
CREATE INDEX source_time ON observation(source_id, mjd_utc, obs_id);

CREATE TABLE product (
    product_id TEXT PRIMARY KEY NOT NULL,
    obs_id TEXT NOT NULL REFERENCES observation,
    version_key TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    supersedes TEXT,
    native_unit TEXT,
    declared_rest_hz REAL,
    reduction_rest_hz REAL,
    axis_convention TEXT,
    provenance_json TEXT NOT NULL,
    UNIQUE (obs_id, version_key),
    UNIQUE (obs_id, product_id),
    UNIQUE (product_id, sha256),
    FOREIGN KEY (obs_id, supersedes) REFERENCES product(obs_id, product_id),
    CHECK (product_id <> supersedes)
) STRICT;

CREATE TRIGGER product_identity BEFORE UPDATE OF product_id, obs_id, version_key, sha256 ON product
BEGIN SELECT RAISE(ABORT, 'immutable product identity'); END;

-- Independent decisions across datasets. Neither row grants read access.
CREATE TABLE approved_product (
    obs_id TEXT NOT NULL,
    catalogue TEXT NOT NULL CHECK (catalogue IN ('public','internal')),
    product_id TEXT NOT NULL,
    decision_ref TEXT NOT NULL CHECK (length(trim(decision_ref)) > 0),
    PRIMARY KEY (obs_id, catalogue),
    FOREIGN KEY (obs_id, product_id) REFERENCES product(obs_id, product_id)
) STRICT;
-- A private alias on the same physical source must not affect public search.
CREATE TABLE alias (
    product_id TEXT NOT NULL REFERENCES product,
    label TEXT NOT NULL,
    search_key TEXT NOT NULL,
    public_label INTEGER NOT NULL DEFAULT 0 CHECK (public_label IN (0,1)),
    PRIMARY KEY (product_id, label)
);
CREATE INDEX alias_search ON alias(search_key, product_id);

-- Rebuildable evidence from immutable manifests. Status describes local verification.
CREATE TABLE raw_input (
    raw_id TEXT PRIMARY KEY NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    status TEXT NOT NULL CHECK (status IN ('verified','missing','mismatch','unverified'))
) STRICT;
CREATE TRIGGER raw_identity BEFORE UPDATE OF raw_id, sha256 ON raw_input
BEGIN SELECT RAISE(ABORT, 'immutable RAW identity'); END;

CREATE TABLE calibration_artifact (
    sha256 TEXT PRIMARY KEY NOT NULL CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    status TEXT NOT NULL CHECK (status IN ('verified','missing','mismatch','unverified'))
) STRICT;
CREATE TRIGGER artifact_identity BEFORE UPDATE OF sha256 ON calibration_artifact
BEGIN SELECT RAISE(ABORT, 'immutable artifact identity'); END;
CREATE TABLE calibration_table (
    table_id TEXT PRIMARY KEY NOT NULL,
    telescope_id TEXT REFERENCES telescope,
    config_id TEXT,
    band_id TEXT REFERENCES band,
    CHECK (config_id IS NULL OR telescope_id IS NOT NULL),
    FOREIGN KEY (telescope_id, config_id) REFERENCES receiver(telescope_id, config_id),
    FOREIGN KEY (telescope_id, config_id, band_id) REFERENCES receiver(telescope_id, config_id, band_id)
) STRICT;
CREATE TRIGGER table_identity BEFORE UPDATE ON calibration_table
BEGIN SELECT RAISE(ABORT, 'immutable calibration table identity'); END;
CREATE TABLE calibration_version (
    calibration_id TEXT PRIMARY KEY NOT NULL,
    table_id TEXT NOT NULL REFERENCES calibration_table,
    version_key TEXT NOT NULL,
    sha256 TEXT NOT NULL REFERENCES calibration_artifact,
    filename TEXT,
    source TEXT,
    created_utc TEXT CHECK (created_utc IS NULL OR
        strftime('%Y-%m-%dT%H:%M:%SZ', created_utc) IS created_utc),
    valid_from_utc TEXT CHECK (valid_from_utc IS NULL OR
        strftime('%Y-%m-%dT%H:%M:%SZ', valid_from_utc) IS valid_from_utc),
    valid_until_utc TEXT CHECK (valid_until_utc IS NULL OR
        strftime('%Y-%m-%dT%H:%M:%SZ', valid_until_utc) IS valid_until_utc),
    UNIQUE (table_id, version_key),
    CHECK (valid_until_utc > valid_from_utc)
) STRICT;
CREATE INDEX artifact_versions ON calibration_version(sha256, calibration_id);
CREATE TRIGGER calibration_identity BEFORE UPDATE ON calibration_version
BEGIN SELECT RAISE(ABORT, 'immutable calibration version'); END;

-- Each indexed run describes one exact output. Older FITS can lack a run entirely.
CREATE TABLE reduction (
    reduction_id TEXT PRIMARY KEY NOT NULL,
    product_id TEXT NOT NULL UNIQUE,
    output_sha256 TEXT NOT NULL,
    manifest_version INTEGER NOT NULL CHECK (manifest_version > 0),
    manifest_sha256 TEXT NOT NULL UNIQUE
        CHECK (length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'),
    manifest_status TEXT NOT NULL CHECK (manifest_status IN ('verified','missing','mismatch','unverified')),
    salsa_version TEXT NOT NULL CHECK (length(trim(salsa_version)) > 0),
    application TEXT NOT NULL CHECK (length(trim(application)) > 0),
    application_version TEXT NOT NULL CHECK (length(trim(application_version)) > 0),
    mode TEXT NOT NULL CHECK (length(trim(mode)) > 0),
    parameters_json TEXT NOT NULL CHECK (json_valid(parameters_json) AND json_type(parameters_json)='object'),
    calibration_state TEXT NOT NULL CHECK (calibration_state IN ('applied','skipped','not_applicable','unknown')),
    raw_count INTEGER NOT NULL CHECK (raw_count > 0),
    calibration_count INTEGER NOT NULL CHECK (calibration_count >= 0),
    environment_verified INTEGER NOT NULL CHECK (environment_verified IN (0,1)),
    CHECK ((calibration_state='applied') = (calibration_count > 0)),
    UNIQUE (reduction_id, calibration_state),
    FOREIGN KEY (product_id, output_sha256) REFERENCES product(product_id, sha256)
) STRICT;
CREATE TRIGGER reduction_identity BEFORE UPDATE OF reduction_id, product_id, output_sha256,
    manifest_version, manifest_sha256, salsa_version, application, application_version,
    mode, parameters_json, calibration_state, raw_count, calibration_count ON reduction
BEGIN SELECT RAISE(ABORT, 'immutable reduction manifest'); END;
-- Only trusted, understood manifests may supply user-facing provenance or input grants.
CREATE VIEW verified_reduction AS
    SELECT * FROM reduction WHERE manifest_version=1 AND manifest_status='verified';

CREATE TABLE reduction_raw (
    reduction_id TEXT NOT NULL REFERENCES reduction,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    raw_id TEXT NOT NULL REFERENCES raw_input,
    role TEXT NOT NULL CHECK (length(trim(role)) > 0),
    scans_json TEXT NOT NULL CHECK (json_valid(scans_json) AND json_type(scans_json)='array'
                                     AND json_array_length(scans_json) > 0),
    PRIMARY KEY (reduction_id, ordinal)
) STRICT;
CREATE TRIGGER raw_position BEFORE INSERT ON reduction_raw
WHEN NEW.ordinal > (SELECT raw_count FROM reduction WHERE reduction_id=NEW.reduction_id)
BEGIN SELECT RAISE(ABORT, 'unexpected raw position'); END;
CREATE TRIGGER raw_usage BEFORE UPDATE ON reduction_raw
BEGIN SELECT RAISE(ABORT, 'immutable RAW usage'); END;
CREATE TABLE reduction_calibration (
    reduction_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    calibration_id TEXT NOT NULL REFERENCES calibration_version,
    role TEXT NOT NULL CHECK (length(trim(role)) > 0),
    calibration_state TEXT NOT NULL DEFAULT 'applied' CHECK (calibration_state='applied'),
    PRIMARY KEY (reduction_id, ordinal),
    FOREIGN KEY (reduction_id, calibration_state) REFERENCES reduction(reduction_id, calibration_state)
) STRICT;
CREATE INDEX calibration_usage ON reduction_calibration(calibration_id, reduction_id);
CREATE TRIGGER calibration_position BEFORE INSERT ON reduction_calibration
WHEN NEW.ordinal > (SELECT calibration_count FROM reduction WHERE reduction_id=NEW.reduction_id)
BEGIN SELECT RAISE(ABORT, 'unexpected calibration position'); END;
CREATE TRIGGER calibration_usage_identity BEFORE UPDATE ON reduction_calibration
BEGIN SELECT RAISE(ABORT, 'immutable calibration usage'); END;

-- Includes rejected, unreadable and withheld inputs. Only active paths appear here.
CREATE TABLE physical_file (
    path TEXT PRIMARY KEY NOT NULL,
    basename TEXT NOT NULL,
    folder TEXT NOT NULL,
    dev INTEGER NOT NULL,
    ino INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    mtime_ns INTEGER NOT NULL,
    ctime_ns INTEGER NOT NULL,
    sha256 TEXT CHECK (length(sha256) = 64),
    spectral_sha256 TEXT,
    product_id TEXT,
    fits_object TEXT,
    mjd_utc REAL,
    freq_hz REAL,
    cards_json TEXT,
    audit_json TEXT,
    validation_json TEXT NOT NULL,
    line_id TEXT REFERENCES transition,
    UNIQUE (path, product_id),
    CHECK (product_id IS NULL OR sha256 IS NOT NULL),
    FOREIGN KEY (product_id, sha256) REFERENCES product(product_id, sha256)
);
CREATE INDEX file_digest ON physical_file(sha256);
CREATE INDEX file_spectrum ON physical_file(spectral_sha256);
CREATE INDEX file_product ON physical_file(product_id);
CREATE INDEX replacement_candidates ON physical_file(fits_object, line_id, mjd_utc);

CREATE TABLE dataset (
    dataset_id TEXT PRIMARY KEY NOT NULL,
    namespace TEXT NOT NULL,
    fits_object TEXT NOT NULL,
    line_id TEXT NOT NULL REFERENCES transition,
    directory TEXT NOT NULL,
    band_id TEXT NOT NULL REFERENCES band,
    UNIQUE (namespace, fits_object, line_id)
);
CREATE INDEX collection ON dataset(directory, band_id, line_id, dataset_id);
CREATE TABLE flag_list (
    path TEXT PRIMARY KEY NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    fingerprint_json TEXT NOT NULL
);
CREATE TABLE flag_record (
    list_path TEXT NOT NULL REFERENCES flag_list,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    basename TEXT NOT NULL,
    PRIMARY KEY (list_path, ordinal)
);
CREATE INDEX flag_match ON flag_record(list_path, basename);
CREATE TABLE dataset_flag (
    dataset_id TEXT PRIMARY KEY NOT NULL REFERENCES dataset,
    list_path TEXT NOT NULL REFERENCES flag_list
);
CREATE INDEX shared_list ON dataset_flag(list_path, dataset_id);
CREATE TABLE membership (
    dataset_id TEXT NOT NULL REFERENCES dataset,
    path TEXT NOT NULL UNIQUE REFERENCES physical_file,
    mjd_utc REAL NOT NULL,
    UNIQUE (dataset_id, path),
    PRIMARY KEY (dataset_id, mjd_utc, path)
);
-- At most one verified serving copy. History references are opaque manifest entries.
CREATE TABLE product_location (
    product_id TEXT PRIMARY KEY NOT NULL REFERENCES product,
    dataset_id TEXT NOT NULL REFERENCES dataset,
    live_path TEXT UNIQUE,
    history_ref TEXT UNIQUE CHECK (length(trim(history_ref)) > 0),
    history_order_key TEXT,
    history_mjd_utc REAL,
    history_basename TEXT CHECK (length(history_basename)>0 AND instr(history_basename,'/')=0),
    status TEXT NOT NULL DEFAULT 'unverified' CHECK (status IN ('verified','missing','mismatch','unverified')),
    CHECK ((live_path IS NULL) <> (history_ref IS NULL)),
    CHECK ((history_ref IS NULL) = (history_order_key IS NULL)),
    CHECK ((history_ref IS NULL) = (history_mjd_utc IS NULL)),
    CHECK ((history_ref IS NULL) = (history_basename IS NULL)),
    FOREIGN KEY (live_path, product_id) REFERENCES physical_file(path, product_id),
    FOREIGN KEY (dataset_id, live_path) REFERENCES membership(dataset_id, path)
) STRICT;

CREATE INDEX locations_by_dataset ON product_location(dataset_id, product_id);

-- Internal file inventory. Never serve, aggregate or paginate this view directly.
CREATE VIEW member AS
    SELECT m.dataset_id, m.path, m.mjd_utc, f.product_id, f.basename, f.sha256,
           f.size_bytes, f.freq_hz, d.list_path,
           EXISTS (SELECT 1 FROM flag_record r
                   WHERE r.list_path = d.list_path AND r.basename = f.basename) AS excluded
    FROM membership m JOIN physical_file f ON f.path = m.path
    LEFT JOIN dataset_flag d ON d.dataset_id = m.dataset_id;

-- Reuse the original filename and the current list assigned to its dataset.
-- The history storage name and any old exclusion evidence are irrelevant here.
CREATE VIEW catalogue_member AS
    SELECT l.product_id, l.dataset_id, coalesce(m.mjd_utc, l.history_mjd_utc) AS mjd_utc,
           EXISTS (SELECT 1 FROM flag_record r
                   WHERE r.list_path=d.list_path
                     AND r.basename=coalesce(l.history_basename, f.basename)) AS excluded
    FROM product_location l
    LEFT JOIN membership m ON m.path=l.live_path AND m.dataset_id=l.dataset_id
    LEFT JOIN physical_file f ON f.path=l.live_path AND f.product_id=l.product_id
    LEFT JOIN dataset_flag d ON d.dataset_id=l.dataset_id
    WHERE l.status='verified' AND ((m.path IS NOT NULL AND f.path IS NOT NULL) OR l.history_ref IS NOT NULL);

-- May concern skipped paths, absent lists, rejected rows or withheld groups.
CREATE TABLE finding (
    finding_id INTEGER PRIMARY KEY,
    path TEXT,
    dataset_key TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('warning','review','skipped','flag','location','molecule')),
    reason TEXT NOT NULL,
    details_json TEXT NOT NULL
);
CREATE INDEX review_queue ON finding(kind, path);
COMMIT;
