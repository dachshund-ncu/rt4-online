-- Adjacent step on an empty, private staging image only.
ALTER TABLE dataset ADD COLUMN summary_digest TEXT NOT NULL CHECK (length(summary_digest) = 64);

CREATE TABLE dataset_summary (
    dataset_id TEXT PRIMARY KEY NOT NULL REFERENCES dataset,
    observation_count INTEGER NOT NULL CHECK (observation_count > 0),
    excluded_count INTEGER NOT NULL CHECK (excluded_count BETWEEN 0 AND observation_count),
    filename_mismatches INTEGER NOT NULL CHECK (filename_mismatches BETWEEN 0 AND observation_count),
    molecule_mismatches INTEGER NOT NULL CHECK (molecule_mismatches BETWEEN 0 AND observation_count),
    first_mjd REAL NOT NULL,
    last_mjd REAL NOT NULL CHECK (last_mjd >= first_mjd),
    first_utc TEXT NOT NULL,
    upload_folder TEXT NOT NULL,
    molecule TEXT,
    details_json TEXT NOT NULL
) STRICT;
