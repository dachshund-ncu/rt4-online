"""Reproduce the relational examples and plans. All inputs are synthetic."""

from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

HERE = Path(__file__).resolve().parent
DOC = HERE.parent
LINE = "CH3OH 6668"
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


def digest(value):
    return sha256(value.encode()).hexdigest()


def seed(db):
    db.execute("INSERT INTO registry VALUES (?,?)", (digest("{}"), "{}"))
    db.execute("""INSERT INTO generation VALUES
        (1,'g1',NULL,NULL,'2027-01-01T00:00:00Z','demo','copy',?,
         'fits-rest-frequency-v1','full','fixture','{}','{}')""", (digest("{}"),))
    db.execute("INSERT INTO band VALUES ('M','m_band')")
    db.execute("INSERT INTO transition VALUES (?,'M',6652518000,6684518000,'{}')", (LINE,))
    db.execute("INSERT INTO project VALUES ('P','Monitor')")
    db.execute("INSERT INTO source VALUES ('cep','Cep A','fixture')")
    db.execute("INSERT INTO alias VALUES ('cep','Cep A','cepa')")
    for team in ("A", "B"):
        db.execute("INSERT INTO team VALUES (?,?)", (team, team))
        db.execute("INSERT INTO policy.responsible VALUES (?,?)", (team, team + "@example.invalid"))
    for site, telescope in (("Piwnice", "RT4"), ("Ibaraki", "iMet"), ("Hartebeesthoek", "HartRAO")):
        db.execute("INSERT INTO observatory VALUES (?,?)", (site, site))
        db.execute("INSERT INTO telescope VALUES (?,?,?)", (telescope, site, telescope))
        db.execute("INSERT INTO receiver VALUES (?,'C','M','{}')", (telescope,))
        db.execute("INSERT INTO dataset VALUES (?,?, 'cepa',?,'109.871+2.114','M')", (telescope, telescope, LINE))
    for n, (obs, telescope, day, owner, scope, project, group, release) in enumerate(SCENARIOS):
        product = obs + "-v1"
        path = telescope + "/" + obs + ".fits"
        db.execute("""INSERT INTO observation VALUES
            (?,?,?,'C','P',?,'cep',?,'MJD','UTC','mid',60,1,?,'fixture')""",
                   (obs, telescope, "scan-" + obs[1:], owner, str(day), day))
        db.execute("""INSERT INTO product VALUES
            (?,?,'v1',?,NULL,'demo','cal-1','Jy',6668518000,6668518000,'radio LSRK','{}')""",
                   (product, obs, digest(product)))
        db.execute("""INSERT INTO physical_file VALUES
            (?,?,?,1,?,100,1,1,?,NULL,?,'cepa',?,6668518000,'{}','{}','[]',?)""",
                   (path, obs + ".fits", telescope, n, digest(product), product, day, LINE))
        db.execute("INSERT INTO membership VALUES (?,?,?)", (telescope, path, day))
        if scope:
            db.execute("INSERT INTO policy.binding VALUES (?,?,?,?,?,?,?,?,?,0)",
                       (product, digest(product), obs, telescope, owner, scope, project, group, release))
    db.execute("UPDATE observation SET config_id=NULL WHERE obs_id='R3'")
    db.execute("INSERT INTO flag_list VALUES ('sidecar',?,'[]')", (digest("flags"),))
    db.execute("INSERT INTO dataset_flag VALUES ('HartRAO','sidecar')")
    db.execute("INSERT INTO flag_record VALUES ('sidecar',1,'H2.fits'),('sidecar',2,'absent.fits')")
    db.execute("INSERT INTO finding(kind,reason,details_json) VALUES ('review','unknown','{}')")
    db.execute("INSERT INTO policy.publication VALUES ('Paper', '10.0000/example')")
    db.execute("INSERT INTO policy.published_product VALUES ('Paper','R1-v1','full',1)")
    db.executescript("""
        INSERT INTO policy.membership VALUES
            ('a','team','A',0),('b','team','B',0),('member','agreement','M2O',0),
            ('partner','project','P',0),('former','agreement','M2O',1);
        INSERT INTO policy.permission VALUES ('external','R2-v1',0),('former','R2-v1',1);
    """)


def validate(db):
    db.executescript((DOC / "schema.sql").read_text())
    db.executescript((HERE / "policy-fixture.sql").read_text())
    seed(db)
    sql = dict(re.findall(r"^-- name: (\w+)\n([^;]+);", (DOC / "queries.sql").read_text(), re.M))
    args = dict(alias="cepa", directory="109.871+2.114", band="M", line=LINE, dataset="HartRAO",
                second="RT4", digest=digest("R1-v1"), label="cepa", time=60000, source="cep", telescope="iMet")

    def query(name):
        return db.execute(sql[name], args).fetchall()

    def visible(actor):
        db.execute("UPDATE context SET actor=?", (actor,))
        return [r[0] for r in query("by_source")]

    matrix = {}
    for actor, expected in [(None, "R1"), ("a", "R1 R2"), ("b", "H1 J1 R1 H2 J2"),
                            ("partner", "H1 R1"), ("external", "R1 R2"), ("former", "R1"),
                            ("member", "H1 J1 R1 R2")]:
        result = visible(actor)
        assert result == expected.split()
        matrix[actor or "guest"] = result
        assert query("export") == [(len(result) - int("H2" in result), int(len(result) > 1))]
        assert sum(r[1] for r in query("counts")) == len(result)
    results = {name: query(name) for name in sql}
    assert [r[0] for r in results["series"]] == matrix["member"]
    assert results["telescope"] == [("J1",)]
    assert results["without_hartrao"] == [("J1",), ("R1",), ("R2",)]
    assert results["common_line"] == [("HartRAO", 1), ("RT4", 2), ("iMet", 1)]
    assert results["simultaneous"] == [("H1", "J1"), ("H1", "R1"), ("R1", "J1")]
    assert len(results["replacement"]) == 3 and len(results["duplicate"]) == 1
    assert [r[0] for r in results["open"]] == ["HartRAO/H1.fits"]
    assert [r[2] for r in results["downloads"]] == ["H1.fits", "R1.fits", "R2.fits", "H2.fits", "R3.fits"]
    assert [r[4] for r in results["downloads"]] == [0, 0, 0, 1, 0]
    assert results["series"][2][-2:] == ("Paper", 0)
    assert all(r[-1] for r in results["series"] if r[0] != "R1")
    assert db.execute("PRAGMA user_version").fetchone() == (1,)
    assert results["alias"] == [("cep",)] and len(results["groups"]) == 3
    assert results["generation"][0][0] == "g1" and len(results["review"]) == 1
    plans = {name: [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + text, args)] for name, text in sql.items()}

    # Test a policy change without rebuilding the archive, and a scoped exception.
    db.execute("UPDATE policy.membership SET revoked=1 WHERE actor='member'")
    assert visible("member") == ["R1"]
    db.execute("INSERT INTO policy.permission VALUES ('member','R2-v1',0)")
    assert visible("member") == ["R1", "R2"]
    db.execute("UPDATE policy.permission SET revoked=1 WHERE actor IN ('external','member')")
    assert visible("external") == visible("member") == ["R1"]
    db.execute("UPDATE policy.membership SET revoked=1 WHERE actor='partner'")
    assert visible("partner") == ["R1"]
    db.execute("UPDATE context SET now_utc='2028-01-01T00:00:00Z'")
    assert visible(None) == ["R1", "J2"] and query("export") == [(2, 1)]
    db.execute("UPDATE policy.published_product SET extent='interval'")
    assert visible(None) == ["J2"]
    db.execute("UPDATE policy.published_product SET extent='full'")
    db.execute("UPDATE policy.binding SET telescope_id='iMet' WHERE obs_id='R1'")
    assert visible(None) == ["J2"]
    db.execute("UPDATE policy.binding SET telescope_id='RT4' WHERE obs_id='R1'")
    db.execute("UPDATE policy.binding SET scope='public' WHERE obs_id='H2'")
    assert visible(None) == ["R1", "H2", "J2"] and query("export") == [(2, 1)]

    # Same input, a new unbound epoch, a correction and a scientific rollback.
    db.execute("""INSERT INTO observation SELECT * FROM observation WHERE obs_id='R1'
                  ON CONFLICT(telescope_id,provider_key) DO NOTHING""")
    assert db.execute("SELECT changes()").fetchone()[0] == 0
    assert "R3" not in visible("a")
    db.execute("INSERT INTO flag_record VALUES ('sidecar',3,'H2.fits')")
    assert query("downloads") == results["downloads"]
    db.execute("""INSERT INTO product(product_id,obs_id,version_key,sha256,supersedes,provenance_json)
                  VALUES ('R1-v2','R1','v2',?,'R1-v1','{}')""", (digest("R1-v2"),))
    for version in ("R1-v2", "R1-v1"):
        db.execute("UPDATE physical_file SET product_id=?,sha256=? WHERE product_id LIKE 'R1-%'",
                   (version, digest(version)))
        assert ("R1" in visible(None)) == (version == "R1-v1")
        assert "R2" not in visible("external")
    for statement in (
        "UPDATE policy.binding SET release_utc='' WHERE obs_id='J1'",
        "UPDATE product SET supersedes='R1-v1' WHERE product_id='J1-v1'",
        "UPDATE physical_file SET product_id='J1-v1' WHERE product_id='R1-v1'",
        "INSERT INTO membership SELECT * FROM membership LIMIT 1",
    ):
        try:
            db.execute(statement)
        except sqlite3.IntegrityError:
            continue
        raise AssertionError(statement)
    for name in ("main", "policy"):
        assert db.execute(f"PRAGMA {name}.integrity_check").fetchall() == [("ok",)]
        assert not db.execute(f"PRAGMA {name}.foreign_key_check").fetchall()
    return dict(sqlite=sqlite3.sqlite_version, visibility=matrix, results=results, plans=plans)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable assertions")
    with closing(sqlite3.connect(":memory:")) as connection:
        print(json.dumps(validate(connection), indent=2))
