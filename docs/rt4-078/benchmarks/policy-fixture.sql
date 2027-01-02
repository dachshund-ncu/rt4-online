-- Disposable stand-in for a future users.db. No accounts or application integration.
ATTACH DATABASE ':memory:' AS policy;
CREATE TABLE policy.responsible (
    team_id TEXT PRIMARY KEY NOT NULL,
    contact TEXT NOT NULL
);
CREATE TABLE policy.binding (
    product_id TEXT PRIMARY KEY NOT NULL,
    version_key TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    obs_id TEXT NOT NULL,
    telescope_id TEXT NOT NULL,
    owner TEXT NOT NULL REFERENCES responsible,
    scope TEXT NOT NULL CHECK (scope IN ('team','shared','public')),
    project_id TEXT,
    agreement TEXT,
    release_utc TEXT CHECK (release_utc IS NULL OR
        strftime('%Y-%m-%dT%H:%M:%SZ', release_utc) IS release_utc),
    revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0,1))
);
CREATE TABLE policy.membership (
    actor TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('team','project','agreement')),
    group_id TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0,1)),
    PRIMARY KEY (actor, kind, group_id)
);
CREATE TABLE policy.permission (
    actor TEXT NOT NULL,
    product_id TEXT NOT NULL REFERENCES binding,
    revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0,1)),
    PRIMARY KEY (actor, product_id)
);
CREATE TABLE policy.publication (
    paper_id TEXT PRIMARY KEY NOT NULL,
    doi TEXT UNIQUE
);
CREATE TABLE policy.published_product (
    paper_id TEXT NOT NULL REFERENCES publication,
    product_id TEXT NOT NULL REFERENCES binding,
    extent TEXT NOT NULL CHECK (extent IN ('full','interval')),
    approved INTEGER NOT NULL CHECK (approved IN (0,1)),
    PRIMARY KEY (paper_id, product_id)
);
CREATE TEMP TABLE context (singleton INTEGER PRIMARY KEY CHECK (singleton=1), actor TEXT, now_utc TEXT NOT NULL);
INSERT INTO context VALUES (1,NULL,'2027-01-02T00:00:00Z');

CREATE INDEX policy.products_in_papers ON published_product(product_id, approved, extent);
CREATE TABLE policy.input_permission (
    actor TEXT NOT NULL,
    product_id TEXT NOT NULL REFERENCES binding,
    kind TEXT NOT NULL CHECK (kind IN ('raw','calibration')),
    input_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0,1)),
    PRIMARY KEY (actor, product_id, kind, input_id, sha256)
);
CREATE TEMP TABLE enabled_dataset (dataset_id TEXT PRIMARY KEY NOT NULL);

-- Match the full durable identity even for internal publication dependency reports.
CREATE TEMP VIEW bound_product AS
SELECT p.product_id, p.obs_id, p.version_key, p.sha256, o.telescope_id,
       o.source_id, o.config_id, o.project_id, o.time_original, o.time_format,
       o.time_scale, o.epoch_reference, p.native_unit, p.axis_convention, p.reduction_rest_hz,
       b.owner, b.scope, b.project_id AS shared_project, b.agreement, b.release_utc, b.revoked
FROM product p JOIN observation o USING (obs_id)
JOIN policy.binding b ON b.product_id=p.product_id AND b.version_key=p.version_key
    AND b.sha256=p.sha256 AND b.obs_id=p.obs_id AND b.telescope_id=o.telescope_id;

-- Eligibility for exact retrieval does not depend on the current scientific default.
CREATE TEMP VIEW authorized_product AS
SELECT b.product_id, b.obs_id, b.version_key, b.sha256, b.telescope_id, b.source_id,
       b.config_id, b.project_id, b.time_original, b.time_format, b.time_scale, b.epoch_reference,
       b.native_unit, b.axis_convention, b.reduction_rest_hz, b.owner, t.contact, l.dataset_id
FROM bound_product b
JOIN product_location l USING (product_id)
JOIN enabled_dataset e USING (dataset_id)
JOIN policy.responsible t ON t.team_id=b.owner
JOIN context c ON c.singleton=1
WHERE b.revoked=0 AND (
    b.scope='public' OR b.release_utc<=c.now_utc
    OR EXISTS (SELECT 1 FROM policy.published_product pp
               WHERE pp.product_id=b.product_id AND pp.approved=1 AND pp.extent='full')
    OR EXISTS (SELECT 1 FROM policy.permission g
               WHERE g.product_id=b.product_id AND g.actor=c.actor AND g.revoked=0)
    OR EXISTS (SELECT 1 FROM policy.membership u
               WHERE u.actor=c.actor AND u.revoked=0 AND (
                   (u.kind='team' AND u.group_id=b.owner)
                   OR (u.kind='project' AND b.scope='shared' AND u.group_id=b.shared_project)
                   OR (u.kind='agreement' AND u.group_id=b.agreement)))
);

-- No fallback to a different version or path. Only allowlisted metadata leaves the service.
CREATE TEMP VIEW visible AS
SELECT a.*, m.mjd_utc, m.excluded, d.line_id, d.fits_object, d.band_id
FROM authorized_product a
JOIN approved_product s ON s.obs_id=a.obs_id AND s.product_id=a.product_id
JOIN product_location l ON l.product_id=a.product_id
JOIN member m ON m.path=l.live_path AND m.product_id=a.product_id
JOIN dataset d ON d.dataset_id=a.dataset_id;

-- One scalar list per authorized output. Multiple papers and inputs cannot create points.
CREATE TEMP VIEW scientific_point AS
SELECT v.*, r.reduction_id, r.salsa_version, r.application, r.application_version,
       coalesce(r.calibration_state,'unknown') AS calibration_state,
       (SELECT json_group_array(json_object('paper',paper_id,'doi',doi)) FROM (
           SELECT p.paper_id, p.doi FROM policy.published_product pp
           JOIN policy.publication p USING (paper_id)
           WHERE pp.product_id=v.product_id AND pp.approved=1 AND pp.extent='full'
           ORDER BY p.paper_id
       )) AS citations,
       NOT EXISTS (SELECT 1 FROM policy.published_product pp
                   WHERE pp.product_id=v.product_id AND pp.approved=1 AND pp.extent='full')
           AS needs_coauthorship
FROM visible v
LEFT JOIN verified_reduction r ON r.product_id=v.product_id
WHERE NOT v.excluded;

-- A grant is scoped to one exact input of an independently readable FITS.
CREATE TEMP VIEW permitted_input AS
SELECT a.product_id, a.sha256 AS output_sha256, i.kind, i.input_id, i.sha256
FROM authorized_product a JOIN context c ON c.singleton=1
JOIN policy.input_permission i ON i.actor=c.actor AND i.product_id=a.product_id AND i.revoked=0;
