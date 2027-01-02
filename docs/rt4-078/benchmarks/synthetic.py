"""Invented identities and verification states only. No scientific or filesystem input."""

from hashlib import sha256
import json

LINE = "CH3OH 6668"
X_LINE = "CH3OH 12178"
SCENARIOS = [
    # epoch, telescope, day, owner, scope, project access, M2O, release
    ("R1", "RT4", 60000, "A", "team", None, None, None),
    ("J1", "iMet", 60000, "B", "team", None, "M2O", None),
    ("H1", "HartRAO", 60000, "B", "shared", "P", "M2O", None),
    ("R2", "RT4", 60001, "A", "team", None, "M2O", None),
    ("H2", "HartRAO", 60002, "B", "team", None, None, None),
    ("J2", "iMet", 60003, "B", "team", None, None, "2028-01-01T00:00:00Z"),
    ("R3", "RT4", 60004, "A", None, None, None, None),
]
TELESCOPE = {obs: telescope for obs, telescope, *_ in SCENARIOS}


def digest(value):
    return sha256(value.encode()).hexdigest()


def product(db, key, *, supersedes=None, unit="Jy", frequency=6668518000):
    obs, version = key.split("-")
    db.execute("""INSERT INTO product VALUES
        (?,?,?,?,?,?,?,?, 'radio LSRK','{"private":"not-for-export"}')""",
               (key, obs, version, digest(key), supersedes, unit, frequency, frequency))


def live_file(db, key, dataset, day, name, inode, *, line=LINE, frequency=6668518000, serve=True):
    path = dataset + "/" + name
    db.execute("""INSERT INTO physical_file VALUES
        (?,?,?,1,?,100,1,1,?,NULL,?,'cepa',?,?,'{}','{}','[]',?)""",
               (path, name, dataset, inode, digest(key), key, day, frequency, line))
    db.execute("INSERT INTO membership VALUES (?,?,?)", (dataset, path, day))
    if serve:
        db.execute("""INSERT INTO product_location(product_id,dataset_id,live_path,status)
                      VALUES (?,?,?,'verified')""", (key, dataset, path))


def seed(db):
    db.execute("INSERT INTO registry VALUES (?,?)", (digest("{}"), "{}"))
    db.execute("""INSERT INTO generation VALUES
        (1,'g1',NULL,NULL,'2027-01-01T00:00:00Z','demo','copy',?,
         'fits-rest-frequency-v1','full','fixture','{}','{}')""", (digest("{}"),))
    db.execute("INSERT INTO band VALUES ('M','m_band'),('X','x_band')")
    db.execute("INSERT INTO transition VALUES (?,'M',6652518000,6684518000,'{}')", (LINE,))
    db.execute("INSERT INTO transition VALUES (?,'X',12170000000,12190000000,'{}')", (X_LINE,))
    db.execute("INSERT INTO project VALUES ('P','Monitor')")
    db.execute("INSERT INTO source VALUES ('cep','Cep A','fixture'),('hidden','Private X','fixture')")
    for team in ("A", "B"):
        db.execute("INSERT INTO team VALUES (?,?)", (team, team))
        db.execute("INSERT INTO policy.responsible VALUES (?,?)", (team, team + "@example.invalid"))
    for site, telescope in (("Piwnice", "RT4"), ("Ibaraki", "iMet"), ("Hartebeesthoek", "HartRAO")):
        db.execute("INSERT INTO observatory VALUES (?,?)", (site, site))
        db.execute("INSERT INTO telescope VALUES (?,?,?)", (telescope, site, telescope))
        db.execute("INSERT INTO receiver VALUES (?,'C','M','{}')", (telescope,))
        db.execute("INSERT INTO dataset VALUES (?,?, 'cepa',?,'109.871+2.114','M')", (telescope, telescope, LINE))
    for n, (obs, telescope, day, owner, scope, project, group, release) in enumerate(SCENARIOS):
        key = obs + "-v1"
        db.execute("""INSERT INTO observation VALUES
            (?,?,?,'C','P',?,'cep',?,'MJD','UTC','mid',60,1,?,'fixture')""",
                   (obs, telescope, "scan-" + obs[1:], owner, str(day), day))
        product(db, key, unit="K" if obs == "R2" else "Jy")
        live_file(db, key, telescope, day, obs + ".fits", n)
        db.execute("INSERT INTO approved_product VALUES (?,'internal',?,?)", (obs, key, "internal-" + key))
        if obs == "R1":
            db.execute("INSERT INTO approved_product VALUES ('R1','public','R1-v1','public-R1-v1')")
        db.execute("INSERT INTO alias VALUES (?,'Cep A','cepa',1)", (key,))
        if scope:
            db.execute("INSERT INTO policy.binding VALUES (?,'v1',?,?,?,?,?,?,?,?,0)",
                       (key, digest(key), obs, telescope, owner, scope, project, group, release))
    db.execute("UPDATE observation SET config_id=NULL WHERE obs_id='R3'")
    db.execute("INSERT INTO alias VALUES ('H2-v1','Hidden alias','hidden',0)")
    db.execute("INSERT INTO flag_list VALUES ('sidecar',?,'[]')", (digest("flags"),))
    db.execute("INSERT INTO dataset_flag VALUES ('HartRAO','sidecar')")
    db.executescript("""
        INSERT INTO flag_record VALUES ('sidecar',1,'H2.fits'),('sidecar',2,'absent.fits');
        INSERT INTO finding(kind,reason,details_json) VALUES ('review','unknown','{}');
        INSERT INTO policy.publication VALUES ('Paper', '10.0000/example');
        INSERT INTO policy.published_product VALUES ('Paper','R1-v1','full',1);
        INSERT INTO policy.membership VALUES
            ('a','team','A',0),('b','team','B',0),('member','agreement','M2O',0),
            ('partner','project','P',0),('former','agreement','M2O',1);
        INSERT INTO policy.permission(actor,product_id,revoked) VALUES ('external','R2-v1',0),('former','R2-v1',1);
    """)
    # A separate, unbound band exercises search isolation and the current X policy.
    db.execute("INSERT INTO receiver VALUES ('RT4','CX','X','{}')")
    db.execute("INSERT INTO dataset VALUES ('RT4-X','RT4','cepa',?,'109.871+2.114','X')", (X_LINE,))
    db.execute("""INSERT INTO observation VALUES
        ('X1','RT4','scan-X','CX','P','A','hidden','60005','MJD','UTC','mid',60,1,60005,'fixture')""")
    product(db, "X1-v1", unit="K", frequency=12178000000)
    live_file(db, "X1-v1", "RT4-X", 60005, "X1.fits", 10, line=X_LINE, frequency=12178000000)
    db.execute("INSERT INTO approved_product VALUES ('X1','internal','X1-v1','decision-X1')")
    db.execute("INSERT INTO enabled_dataset SELECT dataset_id FROM dataset")


def private_version(db, version, predecessor, *, live=False):
    key = "R1-" + version
    product(db, key, supersedes=predecessor)
    db.execute("""INSERT INTO policy.binding VALUES
        (?,?,?,'R1','RT4','A','team',NULL,NULL,NULL,0)""", (key, version, digest(key)))
    if live:
        live_file(db, key, "RT4", 60000, "private.fits", 20)
        db.execute("INSERT INTO alias VALUES (?,'Cep A','cepa',1)", (key,))
        db.execute("INSERT INTO alias VALUES (?,'Recalibrated','private',0)", (key,))
    else:
        db.execute("""INSERT INTO product_location(product_id,dataset_id,history_ref,history_order_key,
                   history_mjd_utc,history_basename,status) VALUES (?,'RT4',?,?,60000,?,'verified')""",
                   (key, "receipt-" + key, "RT4/" + key + ".fits", key + ".fits"))


def register_artifact(db, key):
    db.execute("""INSERT INTO calibration_artifact VALUES (?,'verified')
                  ON CONFLICT(sha256) DO NOTHING""", (digest(key),))


def reduction(db, key, calibration, *, salsa="demo-1", order=2, state="applied"):
    run = "run-" + key
    raw = [("signal", "on", "[1,2]"), ("reference", "off", "[3]")]
    tables = [("gain", calibration), ("correction", "D")] if calibration else []
    if not key.startswith("R1-"):
        raw = [("signal", "raw-" + key, "[1]")]
    db.execute("""INSERT INTO reduction VALUES
        (?,?,?,1,?,'verified',?,'SSDDR Online','demo-1','automatic',?,?,?,?,1)""",
               (run, key, digest(key), digest("manifest-" + key), salsa,
                json.dumps({"order": order}), state, len(raw), len(tables)))
    for n, (role, raw_id, scans) in enumerate(raw, 1):
        db.execute("INSERT INTO reduction_raw VALUES (?,?,?,?,?)", (run, n, raw_id, role, scans))
    for n, (role, version) in enumerate(tables, 1):
        db.execute("""INSERT INTO reduction_calibration(reduction_id,ordinal,calibration_id,role)
                      VALUES (?,?,?,?)""", (run, n, version, role))


def provenance(db):
    for raw_id in ("on", "off", "raw-R2-v1", "raw-X1-v1"):
        db.execute("INSERT INTO raw_input VALUES (?,?,'verified')", (raw_id, digest("raw-" + raw_id)))
    db.execute("INSERT INTO calibration_table VALUES ('gain','RT4','C','M'),('correction','RT4','C','M')")
    for version, artifact, table in (("A", "A", "gain"), ("B", "B", "gain"),
                                     ("B-reissued", "B", "gain"), ("D", "D", "correction")):
        register_artifact(db, artifact)
        db.execute("""INSERT INTO calibration_version VALUES
            (?,?,?,?,?,'fixture','2026-01-01T00:00:00Z','2023-01-01T00:00:00Z','2024-01-01T00:00:00Z')""",
                   (version, table, version, digest(artifact), table + ".dat"))
    reduction(db, "R1-v1", "A")
    reduction(db, "R2-v1", None, state="skipped")
    reduction(db, "X1-v1", None, state="not_applicable")


def recalibrate(db):
    private_version(db, "v2", "R1-v1", live=True)
    reduction(db, "R1-v2", "B")


def variants(db):
    private_version(db, "v3", "R1-v2")
    private_version(db, "v4", "R1-v3")
    reduction(db, "R1-v3", "B", salsa="demo-2")
    reduction(db, "R1-v4", "B", order=3)


def replace(db):
    # Synthetic receipt from the original membership, before reusing its basename.
    db.execute("""UPDATE product_location SET
                  (history_order_key,history_mjd_utc,history_basename)=
                      (SELECT path,mjd_utc,basename FROM member WHERE path=live_path),
                  live_path=NULL,history_ref='receipt-old' WHERE product_id='R1-v1'""")
    db.execute("DELETE FROM product_location WHERE product_id='R1-v2'")
    db.execute("DELETE FROM membership WHERE path='RT4/private.fits'")
    db.execute("DELETE FROM physical_file WHERE path='RT4/private.fits'")
    db.execute("UPDATE physical_file SET product_id='R1-v2',sha256=? WHERE path='RT4/R1.fits'", (digest("R1-v2"),))
    db.execute("""INSERT INTO product_location(product_id,dataset_id,live_path,status)
                  VALUES ('R1-v2','RT4','RT4/R1.fits','verified')""")


def approve_internal(db):
    db.execute("""UPDATE approved_product SET product_id='R1-v2',decision_ref='internal-R1-v2'
                  WHERE obs_id='R1' AND catalogue='internal'""")
    db.execute("UPDATE generation SET parent_token=token,token='g2'")
