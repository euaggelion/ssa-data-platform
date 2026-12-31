import sqlite3

from ssa import db
from ssa.collecte import discos, spacetrack
from ssa.transformation import report
from test_platform import age, env, run  # noqa: F401


def one(con, sql, *a):
    return tuple(con.execute(sql, a).fetchone())


def test_all_satcat_fields_are_stored_and_updated(env):
    fake, cfg, con, _ = env
    run(env)
    q = "SELECT name, rcs_value, comment_code, launch_num, launch_piece, file, first_seen FROM objects WHERE norad=5"
    today = db.iso(db.now())[:10]
    assert one(con, q) == ("SIMULE-5", 0.0, "4", 5, "A", 9000, today)
    con.execute("UPDATE objects SET first_seen='2020-01-01', updated='2020-01-01'")
    age(con, 24)
    fake.cat[4].update(SATNAME="RENOMME", FILE="9001")
    run(env)
    assert one(con, q) == ("RENOMME", 0.0, "4", 5, "A", 9001, "2020-01-01")
    assert one(con, "SELECT count(*) FROM objects WHERE updated<>?", today) == (0,)


def test_discos_covers_every_object_once_if_decayed(env):
    fake, cfg, con, _ = env
    run(env)
    assert one(con, "SELECT count(*) FROM discos") == (3000,)
    gone = next(int(r["NORAD_CAT_ID"]) for r in fake.cat if r["DECAY"] and int(r["NORAD_CAT_ID"]) % 10)
    assert one(con, "SELECT name, span, mission, active, fragments FROM discos WHERE satno=?", gone) \
        == (f"DISCOS-{gone}", 4.5, "Civil", 1, 3)
    con.execute("UPDATE discos SET fetched='2020-01-01T00:00:00Z'")
    want = discos.wanted(con, cfg)
    assert len(want) == sum(not r["DECAY"] for r in fake.cat) and gone not in want


def test_fragmentations(env):
    fake, cfg, con, _ = env
    run(env)
    assert one(con, "SELECT epoch, event_type, altitude, latitude, longitude FROM fragmentations WHERE id=150") \
        == ("1979-12-15", "Unknown", 789.0, 72.5, None)
    assert [tuple(r) for r in con.execute(
        "SELECT satno, name FROM fragmentation_objects WHERE fragmentation_id=150")] == [(150, "DISCOS-150"), (151, "DISCOS-151")]
    n = len(fake.log)
    run(env)
    assert len(fake.log) == n  # pas redemandé le même jour
    age(con, 24)
    fake.events = 120  # un événement retiré à la source disparaît aussi ici
    run(env)
    assert one(con, "SELECT count(*), (SELECT count(*) FROM fragmentation_objects) FROM fragmentations") == (120, 240)
    age(con, 24)
    fake.broken = {"fragmentations"}
    assert not run(env)  # échec signalé, données gardées
    assert one(con, "SELECT count(*) FROM fragmentations") == (120,)
    assert {s["source"]: s for s in report.situation(con)["status"]}["fragmentations"]["error"]


def test_old_database_is_migrated(tmp_path):
    path = tmp_path / "ssa.sqlite"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE objects(norad INTEGER PRIMARY KEY, name TEXT, cospar TEXT, type TEXT, country TEXT,
          launch TEXT, site TEXT, decay TEXT, period REAL, inclination REAL, apogee REAL, perigee REAL,
          rcs TEXT, gp_epoch TEXT, first_seen TEXT NOT NULL);
        CREATE TABLE discos(satno INTEGER PRIMARY KEY, discos_id TEXT, object_class TEXT, mass REAL,
          shape TEXT, xsect_avg REAL, fetched TEXT NOT NULL);
        INSERT INTO objects(norad, name, first_seen) VALUES(5, 'VANGUARD 1', '2020-01-01');
        INSERT INTO discos VALUES(5, '5', 'Payload', 1.5, 'Sphere', 0.1, '2099-01-01T00:00:00Z');""")
    old.commit()
    old.close()
    for _ in range(2):  # sans effet la deuxième fois
        con = db.connect(path)
    assert one(con, "SELECT name, first_seen, rcs_value FROM objects") == ("VANGUARD 1", "2020-01-01", None)
    assert one(con, "SELECT mass, fetched, span FROM discos") == (1.5, db.NEVER, None)
