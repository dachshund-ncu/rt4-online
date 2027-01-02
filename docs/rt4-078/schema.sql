-- Phase A, empty disposable database only. One current image, no spectral arrays.
PRAGMA foreign_keys = ON;
BEGIN;
PRAGMA user_version = 1;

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
    PRIMARY KEY (telescope_id, config_id)
);
CREATE TABLE team (team_id TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL);
CREATE TABLE project (project_id TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL);
CREATE TABLE source (
    source_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    association_evidence TEXT NOT NULL
);
CREATE TABLE alias (
    source_id TEXT NOT NULL REFERENCES source,
    label TEXT NOT NULL,
    search_key TEXT NOT NULL,
    PRIMARY KEY (source_id, label)
);
CREATE INDEX alias_search ON alias(search_key, source_id);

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
    FOREIGN KEY (telescope_id, config_id) REFERENCES receiver
);
CREATE INDEX source_time ON observation(source_id, mjd_utc, obs_id);

CREATE TABLE product (
    product_id TEXT PRIMARY KEY NOT NULL,
    obs_id TEXT NOT NULL REFERENCES observation,
    version_key TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    supersedes TEXT,
    reduction_version TEXT,
    calibration_version TEXT,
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
);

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
    PRIMARY KEY (dataset_id, mjd_utc, path)
);
CREATE VIEW member AS
    SELECT m.dataset_id, m.path, m.mjd_utc, f.product_id, f.basename, f.sha256,
           f.size_bytes, f.freq_hz, d.list_path,
           EXISTS (SELECT 1 FROM flag_record r
                   WHERE r.list_path = d.list_path AND r.basename = f.basename) AS excluded
    FROM membership m JOIN physical_file f ON f.path = m.path
    LEFT JOIN dataset_flag d ON d.dataset_id = m.dataset_id;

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
