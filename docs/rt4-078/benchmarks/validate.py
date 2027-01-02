"""Run Phase A synthetic selection, authorization and provenance regressions A–S."""

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from synthetic import LINE, TELESCOPE, digest, live_file, private_version, provenance, register_artifact, seed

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


def actor(db, user):
    db.execute("UPDATE context SET actor=?", (user,))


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
        "duplicate_default": "INSERT INTO approved_product VALUES ('R1','R1-v2','other')",
        "wrong_copy": "UPDATE product_location SET live_path='RT4/extra.fits' WHERE product_id='R1-v2'",
        "two_copies": "INSERT INTO product_location VALUES ('R1-v1','RT4','RT4/extra.fits',NULL)",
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
    private_version(db, "v2", "R1-v1", live=True)
    versions = compare(2)
    copy()
    provenance(db)
    combined = compare(3)
    assert len(query("duplicate")) == 2
    assert len(query("replacement")) == 5
    assert query("historical", **exact("R1-v2"), version="v2", paper=None)
    assert not query("historical", **exact("R1-v2"), version="v2")
    return dict(versions=versions, copies=copies, combined=combined)


def matrix(db, query):
    results = {}
    for user, expected in [(None, "R1"), ("a", "R1 R2"), ("b", "H1 J1 R1 H2 J2"),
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
    rejected(db, "INSERT INTO approved_product VALUES ('R1','R1-v1','d1'),('R1','R1-v2','d2')")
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


def rollback(db, query):
    # Take only the scientific image. Current attached policy survives the restore.
    db.commit()
    with closing(sqlite3.connect(":memory:")) as original:
        db.backup(original)
        db.execute("UPDATE policy.membership SET revoked=1 WHERE actor IN ('member','partner')")
        actor(db, "member")
        assert query("by_source") == [{"obs_id": "R1"}]
        db.execute("INSERT INTO policy.permission VALUES ('member','R2-v1',0)")
        assert query("by_source") == [{"obs_id": "R1"}, {"obs_id": "R2"}]
        db.execute("UPDATE policy.permission SET revoked=1 WHERE actor IN ('external','member')")
        db.commit()

        # The replacement keeps the original basename. The previous bytes move to history.
        db.execute("UPDATE product_location SET live_path=NULL,history_ref='receipt-old' WHERE product_id='R1-v1'")
        db.execute("DELETE FROM product_location WHERE product_id='R1-v2'")
        db.execute("DELETE FROM membership WHERE path='RT4/private.fits'")
        db.execute("DELETE FROM physical_file WHERE path='RT4/private.fits'")
        db.execute("UPDATE physical_file SET product_id='R1-v2',sha256=? WHERE path='RT4/R1.fits'", (digest("R1-v2"),))
        db.execute("INSERT INTO product_location VALUES ('R1-v2','RT4','RT4/R1.fits',NULL)")
        db.execute("UPDATE approved_product SET product_id='R1-v2',decision_ref='new' WHERE obs_id='R1'")
        db.execute("UPDATE generation SET parent_token=token,token='g2'")
        actor(db, "a")
        assert query("metadata")[0]["product_id"] == "R1-v2" and query("alias", alias="private")
        assert query("series")[0]["product_id"] == "R1-v2"
        assert query("export")[0]["needs_coauthorship"] == 1
        assert query("export")[0]["citations"] == "[]"
        actor(db, None)
        assert not any(query(k) for k in ("discovery", "groups", "search", "alias", "metadata", "counts",
                                          "downloads", "series", "export", "common_line", "simultaneous"))
        assert not query("open", dataset="RT4") and not query("alias", alias="private")
        assert not query("direct_fits", **exact("R1-v2"))
        assert not query("historical", **exact("R1-v2"), version="v2", paper=None)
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
        original.backup(db)
    db.execute("UPDATE generation SET parent_token='g2',token='g3'")
    for user in ("external", "member", "partner", None):
        actor(db, user)
        assert query("by_source") == [{"obs_id": "R1"}]
        assert query("historical") == [published] and not query("direct_fits", **exact("R2-v1"))
        assert [r["product_id"] for r in query("downloads")] == ["R1-v1"]
    assert query("calibration_inputs")[0]["calibration_id"] == "A"
    return dict(private_default="R1-v2", published=published, calibration=[r["calibration_id"] for r in used],
                restored=query("metadata")[0]["product_id"],
                revoked_users=["external", "member", "partner"])


def policy_changes(db, query):
    actor(db, None)
    db.execute("UPDATE context SET now_utc='2028-01-01T00:00:00Z'")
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
    assert [r["obs_id"] for r in query("by_source")] == ["R1", "H2", "J2"]
    assert len(query("export")) == 2 and query("direct_fits", **exact("H2-v1"))


def check(db, schema):
    assert [r[0] for r in db.execute(f"PRAGMA {schema}.integrity_check")] == ["ok"]
    assert not db.execute(f"PRAGMA {schema}.foreign_key_check").fetchall()
    return dict(integrity_check="ok", foreign_key_check=[])


def validate(db):
    db.row_factory = sqlite3.Row
    db.executescript((DOC / "schema.sql").read_text())
    db.executescript((HERE / "policy-fixture.sql").read_text())
    seed(db)

    def query(operation, **params):
        return [dict(row) for row in db.execute(SQL[operation], ARGS | params)]

    assert db.execute("PRAGMA user_version").fetchone()[0] == 2
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert len(query("replacement")) == 3 and len(query("duplicate")) == 1
    assert query("generation")[0]["token"] == "g1" and len(query("review")) == 1
    counts = duplicates(db, query)
    invalid = constraints(db)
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
    restore = rollback(db, query)
    policy_changes(db, query)
    db.commit()
    checks = {name: check(db, name) for name in ("main", "policy")}
    return dict(sqlite=sqlite3.sqlite_version, duplicates=counts, visibility=visibility, provenance=proof,
                rollback=restore, rejected=invalid, checks=checks, results=results, plans=plans)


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
