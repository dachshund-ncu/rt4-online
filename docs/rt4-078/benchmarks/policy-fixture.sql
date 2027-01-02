-- Disposable stand-in for a future users.db. No accounts or application integration.
ATTACH DATABASE ':memory:' AS policy;
CREATE TABLE policy.responsible (
    team_id TEXT PRIMARY KEY NOT NULL,
    contact TEXT NOT NULL
);
CREATE TABLE policy.binding (
    product_id TEXT PRIMARY KEY NOT NULL,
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

-- Synthetic query model only. One row per active product/path, even with multiple grants.
CREATE TEMP VIEW visible AS
WITH papers AS (
    SELECT b.product_id, group_concat(p.paper_id) AS citations
    FROM policy.published_product b JOIN policy.publication p USING (paper_id)
    WHERE b.approved=1 AND b.extent='full'
    GROUP BY b.product_id
)
SELECT m.*, o.obs_id, o.telescope_id, o.source_id, o.config_id,
       o.time_original, o.time_scale, o.epoch_reference, d.line_id,
       p.native_unit, p.calibration_version, p.reduction_version, p.axis_convention,
       p.reduction_rest_hz, p.provenance_json, b.owner, t.contact, a.citations,
       a.citations IS NULL AS needs_coauthorship
FROM member m
JOIN dataset d ON d.dataset_id=m.dataset_id
JOIN product p ON p.product_id=m.product_id
JOIN observation o ON o.obs_id=p.obs_id
JOIN policy.binding b ON b.product_id=p.product_id AND b.sha256=m.sha256
                     AND b.obs_id=o.obs_id AND b.telescope_id=o.telescope_id
JOIN policy.responsible t ON t.team_id=b.owner
LEFT JOIN papers a ON a.product_id=b.product_id
JOIN context c ON c.singleton=1
WHERE b.revoked=0 AND (
    a.citations IS NOT NULL OR b.scope='public' OR b.release_utc<=c.now_utc
    OR EXISTS (SELECT 1 FROM policy.permission g
               WHERE g.product_id=b.product_id AND g.actor=c.actor AND g.revoked=0)
    OR EXISTS (SELECT 1 FROM policy.membership u
               WHERE u.actor=c.actor AND u.revoked=0 AND (
                   (u.kind='team' AND u.group_id=b.owner)
                   OR (u.kind='project' AND b.scope='shared' AND u.group_id=b.project_id)
                   OR (u.kind='agreement' AND u.group_id=b.agreement)))
);
