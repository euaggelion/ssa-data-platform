"""Stockage SQLite : dernier état connu, historique quotidien et journal des collectes."""
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS objects(
  norad INTEGER PRIMARY KEY, name TEXT, cospar TEXT, type TEXT, country TEXT,
  launch TEXT, site TEXT, decay TEXT, period REAL, inclination REAL,
  apogee REAL, perigee REAL, rcs TEXT, gp_epoch TEXT, first_seen TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS discos(
  satno INTEGER PRIMARY KEY, discos_id TEXT, object_class TEXT, mass REAL,
  shape TEXT, xsect_avg REAL, fetched TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fragmentations(
  id INTEGER PRIMARY KEY, epoch TEXT, event_type TEXT, altitude REAL, latitude REAL,
  longitude REAL, comment TEXT, fetched TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fragmentation_objects(
  fragmentation_id INTEGER, discos_id TEXT, satno INTEGER, name TEXT,
  PRIMARY KEY(fragmentation_id, discos_id));
CREATE INDEX IF NOT EXISTS fragmentation_objects_satno ON fragmentation_objects(satno);
CREATE TABLE IF NOT EXISTS geo(
  norad INTEGER PRIMARY KEY, longitude REAL, inclination REAL, drift REAL,
  tle_epoch TEXT, computed TEXT);
CREATE TABLE IF NOT EXISTS tip(
  norad INTEGER PRIMARY KEY, msg_epoch TEXT, decay_epoch TEXT, window_min REAL,
  lat REAL, lon REAL);
CREATE TABLE IF NOT EXISTS cdm(
  cdm_id TEXT PRIMARY KEY, created TEXT, tca TEXT, range_m REAL, pc REAL,
  sat1 INTEGER, name1 TEXT, type1 TEXT, sat2 INTEGER, name2 TEXT, type2 TEXT);
CREATE TABLE IF NOT EXISTS snapshots(
  day TEXT, metric TEXT, value REAL, PRIMARY KEY(day, metric));
CREATE TABLE IF NOT EXISTS fetch_log(
  source TEXT, at TEXT, ok INTEGER, rows INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS history(
  norad INTEGER PRIMARY KEY, upto TEXT NOT NULL, sets INTEGER, done INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT);
"""

# Colonnes ajoutées après la première version : complétées dans les bases existantes.
ADDED = {
    "objects": {"rcs_value": "REAL", "comment": "TEXT", "comment_code": "TEXT",
                "launch_year": "INTEGER", "launch_num": "INTEGER", "launch_piece": "TEXT",
                "file": "INTEGER", "updated": "TEXT"},
    "discos": {"cospar": "TEXT", "vimpel_id": "INTEGER", "name": "TEXT", "width": "REAL",
               "height": "REAL", "depth": "REAL", "diameter": "REAL", "span": "REAL",
               "xsect_max": "REAL", "xsect_min": "REAL", "first_epoch": "TEXT", "mission": "TEXT",
               "pred_decay": "TEXT", "active": "INTEGER", "fragments": "INTEGER",
               "fragments_on_orbit": "INTEGER"},
}
NEVER = "1970-01-01T00:00:00Z"  # fiche DISCOS incomplète, à relire


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)  # plusieurs services écrivent dans la base
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    migrate(con)
    return con


def migrate(con):
    have = lambda table: {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
    if all(have(t) >= set(cols) for t, cols in ADDED.items()):
        return
    with con:
        con.execute("BEGIN IMMEDIATE")  # un autre service peut démarrer en même temps
        for table, cols in ADDED.items():
            missing = [c for c in cols if c not in have(table)]
            for c in missing:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {c} {cols[c]}")
            if missing and table == "discos":
                con.execute("UPDATE discos SET fetched=?", (NEVER,))


def log(con, source, ok, rows=0, detail=""):
    con.execute("INSERT INTO fetch_log VALUES(?,?,?,?,?)",
                (source, iso(now()), int(ok), rows, detail[:300]))
    con.commit()


def last_ok(con, source):
    r = con.execute("SELECT max(at) FROM fetch_log WHERE source=? AND ok=1", (source,)).fetchone()[0]
    return datetime.strptime(r, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) if r else None


def get_state(con, key, default=None):
    r = con.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def set_state(con, key, value):
    con.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, str(value)))


def backup(con, folder, keep=14):
    """Copie cohérente de la base, une par jour, en gardant les `keep` dernières."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"ssa-{iso(now())[:10]}.sqlite"
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    dst = sqlite3.connect(tmp)
    con.backup(dst)
    dst.close()
    tmp.replace(path)
    for old in sorted(folder.glob("ssa-*.sqlite"))[:-keep]:
        old.unlink()
    return path
