"""Run Phase A catalogue, policy and provenance regressions on synthetic inputs."""

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from synthetic import (
    LINE, TELESCOPE, approve_internal, digest, live_file, product, provenance, recalibrate,
    register_artifact, replace, seed, variants,
)

HERE = Path(__file__).resolve().parent
DOC = HERE.parent
SQL = dict(re.findall(r"^-- name: (\w+)\n([^;]+);", (DOC / "queries.sql").read_text(), re.M))
ARGS = dict(alias="cepa", name="Cep A", directory="109.871+2.114", band="M", line=LINE,
            dataset="HartRAO", second="RT4", third="iMet", label="cepa", time=60000, source="cep",
            telescope="iMet", page_size=20, offset=0, obs="R1", instrument="RT4", version="v1",
            product="R1-v1", digest=digest("R1-v1"), paper="Paper", calibration="A",
            artifact=digest("A"), other="R1-v2", other_digest=digest("R1-v2"))


def exact(key):
    return dict(product=key, digest=digest(key))


def actor(db, user, catalogue="internal"):
    db.execute("UPDATE context SET actor=?, catalogue=?", (user, catalogue if user else "public"))


def rejected(db, statement):
    try:
        db.execute(statement)
    except sqlite3.IntegrityError:
        return
    raise AssertionError(statement)


def constraints(db):
    invalid = {
        "embargo": "UPDATE policy.binding SET release_utc='' WHERE obs_id='J1'",
        "predecessor": "UPDATE product SET supersedes='R1-v1' WHERE product_id='J1-v1'",
        "file_identity": "UPDATE physical_file SET product_id='J1-v1' WHERE product_id='R1-v1'",
        "membership": "INSERT INTO membership SELECT * FROM membership LIMIT 1",
        "approval": "UPDATE approved_product SET product_id='J1-v1' WHERE obs_id='R1'",
        "duplicate_internal": "INSERT INTO approved_product VALUES ('R1','internal','R1-v2','other')",
        "duplicate_public": "INSERT INTO approved_product VALUES ('R1','public','R1-v2','other')",
        "invalid_catalogue": "INSERT INTO approved_product VALUES ('R1','auto','R1-v2','other')",
        "missing_receipt": "UPDATE product_location SET history_basename=NULL WHERE product_id='R1-v3'",
        "wrong_copy": "UPDATE product_location SET live_path='RT4/extra.fits' WHERE product_id='R1-v2'",
        "two_copies": """INSERT INTO product_location(product_id,dataset_id,live_path)
                         VALUES ('R1-v1','RT4','RT4/extra.fits')""",
        "dataset": "UPDATE product_location SET dataset_id='iMet' WHERE product_id='R1-v1'",
        "history_and_live": "UPDATE product_location SET history_ref='tx' WHERE product_id='R1-v1'",
        "product_identity": "UPDATE product SET version_key='changed' WHERE product_id='R1-v1'",
        "raw_identity": "UPDATE raw_input SET sha256=lower(hex(zeroblob(32))) WHERE raw_id='on'",
        "bad_digest": "INSERT INTO raw_input VALUES ('bad',printf('%064d',0)||'x','verified')",
        "artifact": "UPDATE calibration_artifact SET sha256='bad'",
        "version": "UPDATE calibration_version SET filename='new' WHERE calibration_id='A'",
        "interval": """INSERT INTO calibration_version SELECT 'invalid',table_id,'invalid',sha256,
            filename,source,created_utc,valid_until_utc,valid_from_utc
            FROM calibration_version WHERE calibration_id='A'""",
        "calendar": """INSERT INTO calibration_version SELECT 'invalid',table_id,'invalid',sha256,
            filename,source,'yesterday',NULL,NULL FROM calibration_version WHERE calibration_id='A'""",
        "configuration": "INSERT INTO calibration_table VALUES ('wrong','RT4','C','X')",
        "output": """INSERT INTO reduction SELECT 'bad','J1-v1',output_sha256,1,lower(hex(zeroblob(32))),
            'verified','s','app','1','mode','{}','skipped',1,0,1 FROM reduction WHERE product_id='R1-v1'""",
        "missing_applied": """INSERT INTO reduction SELECT 'bad','J1-v1',sha256,1,lower(hex(zeroblob(32))),
            'verified','s','app','1','mode','{}','applied',1,0,1 FROM product WHERE product_id='J1-v1'""",
        "manifest": "UPDATE reduction SET parameters_json='{}'",
        "raw_order": "INSERT INTO reduction_raw VALUES ('run-R1-v1',1,'on','signal','[1]')",
        "raw_range": "INSERT INTO reduction_raw VALUES ('run-R1-v1',3,'on','signal','[1]')",
        "applied_only": "INSERT INTO reduction_calibration VALUES ('run-X1-v1',1,'A','gain','applied')",
        "calibration_usage": "UPDATE reduction_calibration SET calibration_id='B' WHERE calibration_id='A'",
        "unknown_run": "INSERT INTO reduction_calibration VALUES ('absent',1,'A','gain','applied')",
    }
    for statement in invalid.values():
        rejected(db, statement)
    return list(invalid)


def duplicates(db, query):
    actor(db, "a")

    def compare(expected):
        # The previous path-based view joined every accessible version to every copy.
        before, = db.execute("""SELECT count(*) FROM member m JOIN authorized_product a USING (product_id)
                                WHERE a.obs_id='R1' AND NOT m.excluded""").fetchone()
        points = [p["product_id"] for p in query("series") if p["obs_id"] == "R1"]
        assert before == expected and points == ["R1-v1"]
        return {"before": before, "after": len(points)}

    def copy():
        live_file(db, "R1-v1", "RT4", 60000, "extra.fits", 21, serve=False)

    db.execute("SAVEPOINT copy_only")
    copy()
    copies = compare(2)
    db.execute("ROLLBACK TO copy_only")
    db.execute("RELEASE copy_only")
    recalibrate(db)
    versions = compare(2)
    copy()
    variants(db)
    combined = compare(3)
    assert len(query("duplicate")) == 2
    assert len(query("replacement")) == 5
    assert query("historical", **exact("R1-v2"), version="v2", paper=None)
    assert not query("historical", **exact("R1-v2"), version="v2")
    return dict(versions=versions, copies=copies, combined=combined)


def matrix(db, query):
    results = {}
    for user, expected in [(None, "R1"), ("ordinary", "R1"), ("a", "R1 R2"), ("b", "H1 J1 R1 H2 J2"),
                           ("partner", "H1 R1"), ("external", "R1 R2"), ("former", "R1"),
                           ("member", "H1 J1 R1 R2")]:
        actor(db, user)
        ids = expected.split()
        active = [obs for obs in ids if obs != "H2"]
        datasets = sorted({TELESCOPE[obs] for obs in ids})
        assert [r["obs_id"] for r in query("by_source")] == ids
        for operation in ("groups", "discovery", "counts"):
            assert [r["dataset_id"] for r in query(operation)] == datasets
        pages = [query("discovery", page_size=1, offset=n) for n in range(len(datasets) + 1)]
        assert pages == [[row] for row in query("discovery")] + [[]]
        assert query("search") == [dict(source_id="cep", name="Cep A")]
        assert query("alias") == [dict(source_id="cep", label="Cep A")]
        assert not query("search", name="Private X") and not query("alias", alias="private")
        assert bool(query("alias", alias="hidden")) == ("H2" in ids)
        assert not query("metadata", obs="X1") and not query("direct_fits", **exact("X1-v1"))
        for obs in TELESCOPE:
            assert bool(query("metadata", obs=obs)) == (obs in ids)
            assert bool(query("direct_fits", **exact(obs + "-v1"))) == (obs in ids)
        assert bool(query("direct_fits", **exact("R1-v2"))) == (user == "a")
        for dataset in sorted(set(TELESCOPE.values())):
            opened = query("open", dataset=dataset)
            assert [r["obs_id"] for r in opened] == [obs for obs in active if TELESCOPE[obs] == dataset]
        for row in query("counts"):
            members = [obs for obs in ids if TELESCOPE[obs] == row["dataset_id"]]
            assert row["originals"] == len(members) and row["to_open"] == len(set(members) & set(active))
        downloads = query("downloads")
        assert sorted(r["obs_id"] for r in downloads) == sorted(ids)
        assert [r["obs_id"] for r in downloads if r["excluded"]] == (["H2"] if "H2" in ids else [])
        assert [r["obs_id"] for r in query("series")] == active
        assert sum(r["points"] for r in query("common_line")) == len(active)
        exported = query("export")
        assert [r["obs_id"] for r in exported] == active
        for row in exported:
            obs = row["obs_id"]
            owner = "A" if obs.startswith("R") else "B"
            assert row["owner"] == owner and row["contact"] == owner + "@example.invalid"
            assert row["sha256"] == digest(obs + "-v1") and row["needs_coauthorship"] == (obs != "R1")
            papers = [{"paper": "Paper", "doi": "10.0000/example"}] if obs == "R1" else []
            assert json.loads(row["citations"]) == papers
        results[user or "guest"] = dict(visible=ids, datasets=datasets, opened=active,
                                        downloaded=len(downloads),
                                        coauthorship=any(r["needs_coauthorship"] for r in exported))
    assert query("telescope") == [{"obs_id": "J1"}]
    assert [r["obs_id"] for r in query("without_hartrao")] == ["J1", "R1", "R2"]
    assert [(r["telescope_id"], r["points"]) for r in query("common_line")] == [
        ("HartRAO", 1), ("RT4", 2), ("iMet", 1)]
    assert [(r["first_obs"], r["second_obs"]) for r in query("simultaneous")] == [
        ("H1", "J1"), ("H1", "R1"), ("R1", "J1")]
    return results


def selection(db, query):
    actor(db, "a")
    before = query("series")
    for table in ("observation", "product", "physical_file", "membership", "approved_product", "product_location"):
        db.execute(f"INSERT INTO {table} SELECT * FROM {table} WHERE true ON CONFLICT DO NOTHING")
        assert db.execute("SELECT changes()").fetchone()[0] == 0
    assert query("series") == before
    db.execute("SAVEPOINT unavailable")
    db.execute("DELETE FROM product_location WHERE product_id='R1-v1'")
    assert not query("metadata") and not query("historical")
    assert [r["obs_id"] for r in query("series")] == ["R2"]
    db.execute("ROLLBACK TO unavailable")
    db.execute("RELEASE unavailable")
    db.execute("SAVEPOINT missing")
    db.execute("DELETE FROM approved_product WHERE obs_id='R1'")
    rejected(db, "INSERT INTO approved_product VALUES ('R1','internal','R1-v1','d1'),('R1','internal','R1-v2','d2')")
    assert [r["obs_id"] for r in query("series")] == ["R2"]
    assert not query("metadata") and query("historical")
    db.execute("ROLLBACK TO missing")
    db.execute("RELEASE missing")
    assert query("series") == before
    actor(db, "b")
    downloads = query("downloads")
    db.execute("INSERT INTO flag_record VALUES ('sidecar',3,'H2.fits')")
    assert query("downloads") == downloads
    actor(db, None)
    db.execute("INSERT INTO policy.publication VALUES ('Paper2',NULL)")
    db.execute("INSERT INTO policy.published_product VALUES ('Paper2','R1-v1','full',1)")
    export, = query("export")
    assert len(json.loads(export["citations"])) == 2
    db.execute("DELETE FROM policy.published_product WHERE paper_id='Paper2'")
    db.execute("DELETE FROM enabled_dataset WHERE dataset_id='RT4'")
    assert not any(query(k) for k in ("discovery", "groups", "search", "alias", "metadata", "counts",
                                      "open", "direct_fits", "historical", "downloads", "series", "export"))
    db.execute("INSERT INTO enabled_dataset VALUES ('RT4')")


def evidence(db, query):
    def ready(key="R1-v1"):
        row, = query("reproducibility", **exact(key))
        return row

    def diff(a, b):
        return [r["field"] for r in query("differences", **exact(a), other=b, other_digest=digest(b))]

    inputs = query("raw_inputs")
    assert [(r["ordinal"], r["role"], r["scans_json"]) for r in inputs] == [
        (1, "signal", "[1,2]"), (2, "reference", "[3]")]
    raw = [(r["raw_id"], r["sha256"], r["scans_json"], r["role"]) for r in inputs]
    for version in ("R1-v2", "R1-v3", "R1-v4"):
        assert [(r["raw_id"], r["sha256"], r["scans_json"], r["role"])
                for r in query("raw_inputs", **exact(version))] == raw
    original = query("calibration_inputs")
    newer = query("calibration_inputs", **exact("R1-v2"))
    assert [r["calibration_id"] for r in original] == ["A", "D"]
    assert [r["calibration_id"] for r in newer] == ["B", "D"]
    assert original[0]["filename"] == newer[0]["filename"] and original[0]["sha256"] != newer[0]["sha256"]
    assert diff("R1-v1", "R1-v2") == ["calibration/1"]
    assert diff("R1-v2", "R1-v3") == ["software"]
    assert diff("R1-v2", "R1-v4") == ["parameter/order"]
    assert [r["product_id"] for r in query("artifact_products", artifact=digest("B"))] == [
        "R1-v2", "R1-v3", "R1-v4"]
    assert [r["product_id"] for r in query("published_dependencies")] == ["R1-v1"]
    assert not query("published_dependencies", calibration="B")
    for key, state, value in (("R1-v1", "applied", 1), ("R2-v1", "skipped", 1),
                              ("J1-v1", "unknown", 0), ("X1-v1", "not_applicable", 1)):
        row = ready(key)
        assert row["fits_available"] and row["calibration_state"] == state and row["ready_to_rerun"] == value
        assert bool(query("calibration_inputs", **exact(key))) == (state == "applied")
    assert db.execute("SELECT native_unit FROM product WHERE product_id='X1-v1'").fetchone()[0] == "K"
    register_artifact(db, "B")
    artifacts, = db.execute("SELECT count(*) FROM calibration_artifact").fetchone()
    versions, = db.execute("SELECT count(*) FROM calibration_version").fetchone()
    assert (artifacts, versions) == (3, 4)

    actor(db, None)
    cases = {}
    for status in ("missing", "mismatch", "unverified"):
        db.execute("UPDATE calibration_artifact SET status=? WHERE sha256=?", (status, digest("A")))
        row = ready()
        assert row["fits_available"] and not row["ready_to_rerun"] and query("historical")
        assert ready("R1-v2")["ready_to_rerun"]
        cases[status] = {k: row[k] for k in ("fits_available", "ready_to_rerun")}
    db.execute("UPDATE calibration_artifact SET status='verified'")
    for change in ("UPDATE raw_input SET status='missing' WHERE raw_id='on'",
                   "DELETE FROM reduction_raw WHERE reduction_id='run-R1-v1' AND ordinal=1",
                   "DELETE FROM reduction_calibration WHERE calibration_id='A'",
                   "UPDATE reduction SET manifest_status='mismatch'",
                   "UPDATE reduction SET environment_verified=0"):
        db.execute("SAVEPOINT incomplete")
        db.execute(change)
        assert not ready()["ready_to_rerun"] and query("historical")
        db.execute("ROLLBACK TO incomplete")
        db.execute("RELEASE incomplete")
    assert query("direct_fits") and not query("raw_access") and not query("calibration_access")
    actor(db, "a")
    assert not query("raw_access") and not query("calibration_access")
    for kind, key, checksum in (("raw", "on", digest("raw-on")), ("calibration", "A", digest("A"))):
        db.execute("INSERT INTO policy.input_permission VALUES ('a','R1-v1',?,?,?,0)", (kind, key, checksum))
        assert query(kind + "_access") == [dict(input_id=key, sha256=checksum)]
        assert not query(kind + "_access", **exact("R1-v2"))
    db.execute("UPDATE reduction SET manifest_status='mismatch' WHERE product_id='R1-v1'")
    assert not query("raw_access") and not query("calibration_access")
    assert query("historical")[0]["calibration_state"] == "unknown"
    assert query("export")[0]["reduction_id"] is None
    db.execute("UPDATE reduction SET manifest_status='verified' WHERE product_id='R1-v1'")
    db.execute("UPDATE policy.input_permission SET revoked=1")
    assert not query("raw_access") and not query("calibration_access")
    return dict(availability_and_readiness=cases, salsa_change=diff("R1-v2", "R1-v3"),
                parameter_change=diff("R1-v2", "R1-v4"), artifacts=artifacts, versions=versions)


def access_rings(db, query):
    db.execute("SAVEPOINT rings")
    public = selected(db, query, None)
    assert public == selected(db, query, "ordinary") == ["R1-v1"]
    covered = selected(db, query, "member")
    assert covered == ["H1-v1", "J1-v1", "R1-v1", "R2-v1"]
    assert not db.execute("SELECT 1 FROM policy.permission WHERE actor='member'").fetchall()

    # Newly admitted epoch. Only the validated agreement association opens access.
    db.execute("""INSERT INTO observation VALUES
        ('R4','RT4','scan-4','C','P','A','cep','60006','MJD','UTC','mid',60,1,60006,'fixture')""")
    product(db, "R4-v1")
    live_file(db, "R4-v1", "RT4", 60006, "R4.fits", 40)
    db.execute("INSERT INTO approved_product VALUES ('R4','internal','R4-v1','internal-R4')")
    assert not query("direct_fits", **exact("R4-v1"))
    db.execute("""INSERT INTO policy.binding VALUES
        ('R4-v1','v1',?,'R4','RT4','A','team',NULL,NULL,NULL,0)""", (digest("R4-v1"),))
    assert not query("metadata", obs="R4")
    db.execute("UPDATE policy.binding SET agreement='M2O' WHERE product_id='R4-v1'")
    joined = selected(db, query, "member")
    assert joined == covered + ["R4-v1"]
    assert query("export")[-1]["needs_coauthorship"]
    assert not db.execute("SELECT 1 FROM policy.permission WHERE actor='member'").fetchall()
    for role in ("archive_user", "data_admin", "archive_admin"):
        db.execute("UPDATE context SET operational_role=?", (role,))
        assert selected(db, query, "ordinary") == public
        assert not query("direct_fits", **exact("R4-v1"))
        assert selected(db, query, "member") == joined
        assert not query("metadata", obs="R3") and not query("metadata", obs="J2")
        assert selected(db, query, "member", "public") == public

    # An exception outside M2O adds one product. Its expiry/revocation is independent.
    db.execute("INSERT INTO policy.permission VALUES ('member','J2-v1',0,'2027-01-03T00:00:00Z')")
    extra = selected(db, query, "member")
    assert extra == covered + ["J2-v1", "R4-v1"]
    db.execute("UPDATE context SET now_utc='2027-01-03T00:00:00Z'")
    assert selected(db, query, "member") == joined and not query("direct_fits", **exact("J2-v1"))
    db.execute("UPDATE policy.permission SET expires_utc=NULL WHERE actor='member'")
    assert selected(db, query, "member") == extra
    db.execute("UPDATE policy.permission SET revoked=1 WHERE actor='member'")
    assert selected(db, query, "member") == joined and query("historical")
    assert selected(db, query, "external") == ["R1-v1", "R2-v1"]
    db.execute("ROLLBACK TO rings")
    db.execute("RELEASE rings")
    return dict(public=public, m2o=covered, after_import=joined, with_exception=extra, after_revocation=joined)


def public_snapshot(db, query):
    actor(db, None)
    data = {k: query(k, dataset="RT4") for k in (
        "discovery", "groups", "search", "alias", "metadata", "counts", "open", "direct_fits",
        "downloads", "series", "export", "common_line", "by_source", "historical",
    )}
    assert all(len(rows) == 1 for rows in data.values())
    assert not query("discovery", offset=1) and not query("alias", alias="private")
    assert not query("metadata", obs="R2") and not query("direct_fits", **exact("R1-v2"))
    for name in ("open", "downloads", "metadata", "series", "export"):
        row, = data[name]
        assert row["catalogue"] == "public" and row["decision_ref"] == "public-R1-v1"
        assert row["product_id"] == "R1-v1" and row["sha256"] == digest("R1-v1")
    for secret in ("R1-v2", "internal-", "receipt-old", ".fits", "history_ref", "private", "order_key"):
        assert secret not in json.dumps(data)
    return data


def approve_public(db, obs, key, decision):
    # Demonstration of the writer-side eligibility check. Readers check it again.
    result = db.execute("""INSERT INTO approved_product(obs_id,catalogue,product_id,decision_ref)
        SELECT obs_id,'public',product_id,? FROM rights JOIN catalogue_member USING (product_id)
        WHERE obs_id=? AND product_id=? AND public_ok
        ON CONFLICT(obs_id,catalogue) DO UPDATE SET
            product_id=excluded.product_id, decision_ref=excluded.decision_ref""",
                        (decision, obs, key))
    return result.rowcount == 1


def selected(db, query, user, catalogue="internal"):
    actor(db, user, catalogue)
    rows = query("series")
    assert len({r["obs_id"] for r in rows}) == len(rows)
    return [r["product_id"] for r in rows]


def stage(db, query, public, internal):
    decisions = dict(db.execute("SELECT catalogue,product_id FROM approved_product WHERE obs_id='R1'"))
    assert decisions == dict(public=public, internal=internal)
    for user, mode, key in [(None, "public", public), ("ordinary", "internal", public),
                            ("a", "internal", internal), ("a", "public", public)]:
        assert selected(db, query, user, mode)[0] == key
        for operation in ("metadata", "open", "downloads", "export"):
            rows = query(operation, dataset="RT4")
            chosen, = [r for r in rows if r["obs_id"] == "R1"]
            assert chosen["product_id"] == key and chosen["sha256"] == digest(key)
            if operation != "metadata":
                assert chosen["reduction_id"] == "run-" + key
        assert query("alias") == [dict(source_id="cep", label="Cep A")]
        if mode == "public" or user == "ordinary":
            assert not query("alias", alias="private")
        row = query("export")[0]
        scope = "internal" if user == "a" and mode == "internal" else "public"
        assert row["catalogue"] == scope and row["decision_ref"] == scope + "-" + key
        assert row["reduction_id"] == "run-" + key and row["sha256"] == digest(key)
        assert row["needs_coauthorship"] == (key == "R1-v2")
        assert json.loads(row["citations"]) == ([{"paper": "Paper", "doi": "10.0000/example"}]
                                               if key == "R1-v1" else [])
        reference = dict(product=row["product_id"], digest=row["sha256"])
        assert not query("raw_access", **reference) and not query("calibration_access", **reference)
        # Resolve dependencies internally from this exact result, never via another default.
        assert [r["raw_id"] for r in query("raw_inputs", **reference)] == ["on", "off"]
        assert [r["calibration_id"] for r in query("calibration_inputs", **reference)] == [
            "A" if key == "R1-v1" else "B", "D"]
    return decisions


def history_checks(db, query, baseline):
    assert public_snapshot(db, query) == baseline
    assert not db.execute("SELECT 1 FROM physical_file WHERE product_id='R1-v1'").fetchall()
    assert query("duplicate", digest=digest("R1-v2")) == [dict(path="RT4/R1.fits", product_id="R1-v2")]
    assert not approve_public(db, "R1", "R1-v2", "public-R1-v2")
    # Stale/invalid public approval is withheld even if this caller owns the private version.
    db.execute("SAVEPOINT invalid")
    db.execute("UPDATE approved_product SET product_id='R1-v2' WHERE obs_id='R1' AND catalogue='public'")
    for user in (None, "a"):
        assert not selected(db, query, user, "public") and query("historical")
    db.execute("ROLLBACK TO invalid")
    db.execute("RELEASE invalid")

    for key in ("R1-v1", "R1-v2"):
        for status in ("missing", "mismatch", "unverified"):
            db.execute("UPDATE product_location SET status=? WHERE product_id=?", (status, key))
            user = None if key == "R1-v1" else "a"
            assert key not in selected(db, query, user)
            assert not query("metadata") and not query("direct_fits", **exact(key))
            assert not query("reproducibility", **exact(key))[0]["fits_available"]
            if user is None:
                assert not query("historical") and not query("discovery")
                assert query("published_dependencies")[0]["product_id"] == key
            else:
                assert public_snapshot(db, query) == baseline
        db.execute("UPDATE product_location SET status='verified' WHERE product_id=?", (key,))

    # Both versions now have the same original filename in the same list scope.
    db.execute("SAVEPOINT flags")
    db.execute("INSERT INTO dataset_flag VALUES ('RT4','sidecar')")
    db.execute("INSERT INTO flag_record VALUES ('sidecar',4,'r1.fits'),('sidecar',5,'receipt-old')")
    assert public_snapshot(db, query) == baseline
    pinned = tuple((r["product_id"], r["sha256"], r["excluded"]) for r in query("downloads"))
    db.execute("INSERT INTO flag_record VALUES ('sidecar',6,'R1.fits'),('sidecar',7,'R1.fits')")
    assert selected(db, query, "a") == ["R2-v1"]
    assert query("downloads")[0]["excluded"] and query("direct_fits", **exact("R1-v2"))
    assert not selected(db, query, None) and not query("open", dataset="RT4")
    assert query("downloads")[0]["excluded"] and query("direct_fits")
    assert query("counts") == [dict(dataset_id="RT4", originals=1, to_open=0)]
    replay = [key for key, sha, masked in pinned if not masked and query("direct_fits", product=key, digest=sha)]
    assert replay == ["R1-v1"] and not query("series")
    assert query("historical")[0]["sha256"] == pinned[0][1]
    db.execute("DELETE FROM flag_record WHERE ordinal IN (6,7)")
    assert public_snapshot(db, query) == baseline
    assert selected(db, query, "a") == ["R1-v2", "R2-v1"]
    db.execute("ROLLBACK TO flags")
    db.execute("RELEASE flags")


def prototype(db):
    # Keep the Phase A disposable v4 envelope around the shared relational model.
    ddl = (DOC / "schema.sql").read_text()
    db.executescript(f"PRAGMA foreign_keys=ON; BEGIN; PRAGMA user_version=4;\n{ddl}\nCOMMIT;")


def rebuild(db):
    # Replay synthetic source facts and decisions into an empty index. Never copy policy.
    with closing(sqlite3.connect(":memory:")) as fresh:
        prototype(fresh)
        fresh.executescript((HERE / "policy-fixture.sql").read_text())
        seed(fresh)
        provenance(fresh)
        recalibrate(fresh)
        variants(fresh)
        replace(fresh)
        approve_internal(fresh)
        fresh.execute("UPDATE generation SET parent_token=token,token='rebuilt'")
        fresh.commit()
        check(fresh, "main")
        db.commit()
        fresh.backup(db)


def lifecycle(db, query, baseline, stages):
    db.execute("DELETE FROM membership WHERE path='RT4/extra.fits'")
    db.execute("DELETE FROM physical_file WHERE path='RT4/extra.fits'")
    # The same replacement with an existing flag must leave the list untouched.
    db.execute("SAVEPOINT flagged_replace")
    db.execute("INSERT INTO dataset_flag VALUES ('RT4','sidecar')")
    db.execute("INSERT INTO flag_record VALUES ('sidecar',4,'R1.fits')")
    records = db.execute("SELECT * FROM flag_record ORDER BY ordinal").fetchall()

    def flags():
        return dict(db.execute("SELECT product_id,excluded FROM catalogue_member"))

    assert flags()["R1-v1"] == 1 and flags()["R1-v2"] == 0
    assert flags()["H2-v1"] == 1 and flags()["R2-v1"] == 0
    db.execute("INSERT INTO flag_record VALUES ('sidecar',5,'J1.fits')")
    assert flags()["J1-v1"] == 0
    db.execute("DELETE FROM flag_record WHERE ordinal=5")
    replace(db)
    assert flags()["R1-v1"] == flags()["R1-v2"] == 1
    assert db.execute("SELECT * FROM flag_record ORDER BY ordinal").fetchall() == records
    db.execute("ROLLBACK TO flagged_replace")
    db.execute("RELEASE flagged_replace")
    replace(db)
    assert selected(db, query, "a")[0] == "R1-v1"
    approve_internal(db)
    stages["C"] = stage(db, query, "R1-v1", "R1-v2")
    history_checks(db, query, baseline)
    stages["C_public"] = public_snapshot(db, query)
    assert selected(db, query, "a")[0] == "R1-v2" and query("alias", alias="private")
    assert selected(db, query, "a", "public") == ["R1-v1"] and not query("alias", alias="private")
    actor(db, "a")
    stages["C_owner_export"] = query("export")[0]
    stages["C_series"] = {
        user or "guest": selected(db, query, user) for user in (None, "ordinary", "a", "partner", "member")
    }
    assert stages["C_series"]["member"] == ["H1-v1", "J1-v1", "R1-v1", "R2-v1"]
    assert [r["catalogue"] for r in query("export")] == ["internal", "internal", "public", "internal"]
    pairs = query("simultaneous")
    assert len(pairs) == 3
    assert pairs[1]["second_product"] == "R1-v1" and pairs[1]["second_reduction"] == "run-R1-v1"
    assert pairs[1]["second_catalogue"] == "public" and pairs[1]["first_catalogue"] == "internal"
    assert selected(db, query, "member", "public") == ["R1-v1"]
    assert selected(db, query, "partner") == ["H1-v1", "R1-v1"]
    db.execute("INSERT INTO policy.permission(actor,product_id,revoked) VALUES ('partner','R1-v2',0)")
    stages["C_series"]["partner_with_grant"] = selected(db, query, "partner")
    assert stages["C_series"]["partner_with_grant"] == ["H1-v1", "R1-v2"]
    db.execute("UPDATE policy.permission SET revoked=1 WHERE actor='partner'")
    assert selected(db, query, "partner") == ["H1-v1", "R1-v1"]
    assert not query("historical", **exact("R1-v2"), version="v2", paper=None)
    stages["C_series"]["partner_revoked"] = selected(db, query, "partner")
    rebuild(db)
    assert selected(db, query, "partner") == ["H1-v1", "R1-v1"]
    assert not query("direct_fits", **exact("R1-v2"))
    assert public_snapshot(db, query) == baseline
    stages["rebuilt"] = stage(db, query, "R1-v1", "R1-v2")
    db.execute("UPDATE policy.binding SET release_utc='2027-06-01T00:00:00Z' WHERE product_id='R1-v2'")
    db.execute("UPDATE context SET now_utc='2027-06-01T00:00:00Z'")
    stages["D"] = stage(db, query, "R1-v1", "R1-v2")
    actor(db, None)
    assert query("direct_fits", **exact("R1-v2"))
    assert approve_public(db, "R1", "R1-v2", "public-R1-v2")
    stages["E"] = stage(db, query, "R1-v2", "R1-v2")
    assert query("historical") == baseline["historical"]
    assert not query("historical", **exact("R1-v2"), version="v2")
    db.execute("UPDATE policy.binding SET release_utc=NULL WHERE product_id='R1-v2'")
    assert not selected(db, query, None) and not query("downloads") and query("historical")
    assert not query("alias") and not query("counts") and not query("metadata")
    assert not query("direct_fits", **exact("R1-v2"))
    assert selected(db, query, "a")[0] == "R1-v2"
    assert approve_public(db, "R1", "R1-v1", "reconfirmed-v1")
    db.execute("DELETE FROM approved_product WHERE obs_id='R1' AND catalogue='internal'")
    assert selected(db, query, "a")[0] == "R1-v1"  # public-only approval
    assert query("metadata")[0]["decision_ref"] == "reconfirmed-v1"


def rollback(db, query, baseline, stages):
    # Take only the scientific image. Current attached policy survives the restore.
    db.commit()
    with closing(sqlite3.connect(":memory:")) as original:
        db.backup(original)
        lifecycle(db, query, baseline, stages)
        db.execute("UPDATE policy.membership SET revoked=1 WHERE actor IN ('member','partner')")
        actor(db, "member")
        assert query("by_source") == [{"obs_id": "R1"}]
        db.execute("INSERT INTO policy.permission(actor,product_id,revoked) VALUES ('member','R2-v1',0)")
        assert query("by_source") == [{"obs_id": "R1"}, {"obs_id": "R2"}]
        db.execute("UPDATE policy.permission SET revoked=1 WHERE actor IN ('external','member')")
        actor(db, None)
        published, = query("historical")
        assert published["product_id"] == "R1-v1" and query("direct_fits")
        reference = dict(product=published["product_id"], digest=published["sha256"])
        used = query("calibration_inputs", **reference)
        assert used[0]["reduction_id"] == published["reduction_id"]
        assert [r["calibration_id"] for r in used] == ["A", "D"]
        assert not query("calibration_access", **reference) and not query("raw_access", **reference)
        actor(db, "a")
        db.execute("UPDATE policy.input_permission SET revoked=0 WHERE kind='calibration'")
        assert query("calibration_access", **reference) == [dict(input_id="A", sha256=digest("A"))]
        assert not query("raw_access", **reference)
        db.execute("UPDATE policy.input_permission SET revoked=1")
        assert not query("calibration_access", **reference) and query("historical") == [published]
        actor(db, None)
        for mismatch in (dict(version="v2"), dict(digest=digest("R1-v2")), dict(paper="Paper2"),
                         dict(instrument="iMet"), dict(obs="J1")):
            assert not query("historical", **mismatch)
        db.execute("DELETE FROM product_location WHERE product_id='R1-v1'")
        assert not query("historical") and not query("direct_fits")
        assert query("published_dependencies")[0]["product_id"] == "R1-v1"
        assert not query("reproducibility")[0]["fits_available"]
        db.commit()
        # Reconcile the older scientific snapshot with the latest public decision
        # before serving it. The fixture stands in for the independent decision manifest.
        original.execute("""UPDATE approved_product SET decision_ref='reconfirmed-v1'
                            WHERE obs_id='R1' AND catalogue='public' AND product_id='R1-v1'""")
        assert original.execute("SELECT changes()").fetchone()[0] == 1
        original.commit()
        original.backup(db)
    db.execute("UPDATE generation SET parent_token='rebuilt',token='g3'")
    for user in ("external", "member", "partner", None):
        actor(db, user)
        assert query("by_source") == [{"obs_id": "R1"}]
        assert query("metadata")[0]["decision_ref"] == "reconfirmed-v1"
        assert query("historical") == [published] and not query("direct_fits", **exact("R2-v1"))
        assert not query("direct_fits", **exact("R1-v2"))
        assert [r["product_id"] for r in query("downloads")] == ["R1-v1"]
    assert query("calibration_inputs")[0]["calibration_id"] == "A"
    return dict(internal_before="R1-v2", published=published, calibration=[r["calibration_id"] for r in used],
                restored=query("metadata")[0]["product_id"],
                revoked_users=["external", "member", "partner"])


def policy_changes(db, query):
    actor(db, None)
    db.execute("UPDATE context SET now_utc='2028-01-01T00:00:00Z'")
    assert [r["obs_id"] for r in query("export")] == ["R1"]
    assert query("direct_fits", **exact("J2-v1"))
    assert approve_public(db, "J2", "J2-v1", "public-J2-v1")
    assert [r["obs_id"] for r in query("export")] == ["R1", "J2"]
    assert query("export")[1]["needs_coauthorship"]
    db.execute("UPDATE policy.published_product SET extent='interval'")
    assert query("by_source") == [{"obs_id": "J2"}] and not query("historical")
    db.execute("UPDATE policy.published_product SET extent='full'")
    for change in ("telescope_id='iMet'", "version_key='v2'", "revoked=1", "sha256='bad'"):
        db.execute("SAVEPOINT binding")
        db.execute(f"UPDATE policy.binding SET {change} WHERE product_id='R1-v1'")
        assert not query("historical") and not query("direct_fits") and not query("metadata")
        db.execute("ROLLBACK TO binding")
        db.execute("RELEASE binding")
    db.execute("UPDATE policy.binding SET scope='public' WHERE obs_id='H2'")
    assert not query("metadata", obs="H2")
    assert approve_public(db, "H2", "H2-v1", "public-H2-v1")
    assert [r["obs_id"] for r in query("by_source")] == ["R1", "H2", "J2"]
    assert len(query("export")) == 2 and query("direct_fits", **exact("H2-v1"))


def check(db, schema):
    assert [r[0] for r in db.execute(f"PRAGMA {schema}.integrity_check")] == ["ok"]
    assert not db.execute(f"PRAGMA {schema}.foreign_key_check").fetchall()
    return dict(integrity_check="ok", foreign_key_check=[])


def validate(db):
    db.row_factory = sqlite3.Row
    prototype(db)
    db.executescript((HERE / "policy-fixture.sql").read_text())
    seed(db)
    provenance(db)

    def query(operation, **params):
        return [dict(row) for row in db.execute(SQL[operation], ARGS | params)]

    assert db.execute("PRAGMA user_version").fetchone()[0] == 4
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert len(query("replacement")) == 3 and len(query("duplicate")) == 1
    assert query("generation")[0]["token"] == "g1" and len(query("review")) == 1
    baseline = public_snapshot(db, query)
    stages = {"A": stage(db, query, "R1-v1", "R1-v1")}
    counts = duplicates(db, query)
    stages["B"] = stage(db, query, "R1-v1", "R1-v1")
    assert public_snapshot(db, query) == baseline
    invalid = constraints(db)
    rings = access_rings(db, query)
    visibility = matrix(db, query)
    results = {name: query(name) for name in SQL}
    for name in SQL:
        if name == "generation":  # Start of internal-only examples.
            break
        for row in results[name]:
            assert not {"path", "basename", "list_path", "live_path", "history_ref", "provenance_json"} & row.keys()
            assert "not-for-export" not in str(row)
    plans = {name: [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, ARGS)] for name, sql in SQL.items()}
    selection(db, query)
    proof = evidence(db, query)
    restore = rollback(db, query, baseline, stages)
    policy_changes(db, query)
    db.commit()
    checks = {name: check(db, name) for name in ("main", "policy")}
    return dict(sqlite=sqlite3.sqlite_version, lifecycle=stages, rings=rings, duplicates=counts, visibility=visibility,
                provenance=proof, rollback=restore, rejected=invalid, checks=checks, results=results, plans=plans)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable assertions")
    with closing(sqlite3.connect(":memory:")) as connection:
        report = validate(connection)
    with TemporaryDirectory() as directory:
        path = Path(directory) / "archive.db"
        with closing(sqlite3.connect(path)) as connection:
            assert validate(connection) == report
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            report["reopened"] = check(connection, "main")
            assert connection.execute("SELECT token FROM generation").fetchone() == ("g3",)
    report["validated"] = ["memory", "empty_file"]
    print(json.dumps(report, indent=2))
