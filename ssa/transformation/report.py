"""Calcule la situation en orbite et écrit la page HTML autonome."""
import json
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from .. import db
from .orbites import GROUPES, REGIMES, densite, groupe, regime

TYPES = ["PAYLOAD", "ROCKET BODY", "DEBRIS", "UNKNOWN"]
SOURCES = ["satcat", "gp", "tip", "cdm", "discos", "fragmentations"]


def kind(t):
    return t if t in TYPES else "UNKNOWN"


def latest_objects(con, overall=200, per_country=50):
    """Derniers numéros NORAD attribués, avec assez de lignes pour filtrer sur chaque pays."""
    return [list(r) for r in con.execute(
        """SELECT norad, name, cospar, type, coalesce(country,'?'), launch, decay FROM
             (SELECT *, row_number() OVER (ORDER BY norad DESC) n,
                     row_number() OVER (PARTITION BY coalesce(country,'?') ORDER BY norad DESC) c FROM objects)
           WHERE n <= ? OR c <= ? ORDER BY norad DESC""", (overall, per_country))]


def latest_launches(con, limit=20):
    """Un lancement par désignation COSPAR (AAAA-NNN), le plus récent d'abord."""
    out = []
    for r in con.execute(
            """SELECT substr(cospar,1,8) id, max(launch) day, max(site) site, count(*) objects,
                      sum(type='PAYLOAD') payloads FROM objects
               WHERE launch IS NOT NULL AND length(cospar) >= 8
               GROUP BY 1 ORDER BY day DESC, id DESC LIMIT ?""", (limit,)).fetchall():
        items = con.execute(
            """SELECT name, coalesce(country,'?') country FROM objects WHERE substr(cospar,1,8)=?
               ORDER BY type<>'PAYLOAD', norad""", (r["id"],)).fetchall()
        out.append({**dict(r), "main": items[0]["name"], "countries": list(dict.fromkeys(i["country"] for i in items))})
    return out


def situation(con):
    t = db.now()
    today = db.iso(t)[:10]
    ago = lambda n: db.iso(t - timedelta(days=n))[:10]
    orbit = con.execute(
        """SELECT o.*, d.mass, d.active FROM objects o LEFT JOIN discos d ON d.satno=o.norad
           WHERE o.decay IS NULL""").fetchall()
    types, states = Counter(), defaultdict(Counter)
    regimes, countries = defaultdict(Counter), defaultdict(Counter)
    mass = with_mass = unknown = 0
    orbits, points = [], {"alt": [], "inc": [], "g": [], "id": [], "name": []}
    for o in orbit:
        k = kind(o["type"])
        reg = regime(o["apogee"], o["perigee"], o["inclination"])
        g = groupe(k, o["active"])
        types[k] += 1
        regimes[reg][k] += 1
        countries[o["country"] or "?"][k] += 1
        if o["mass"]:
            mass += o["mass"]
            with_mass += 1
            regimes[reg]["mass"] += o["mass"]
        states[reg]["actifs" if g == 0 else "inactifs"] += 1
        unknown += k == "PAYLOAD" and o["active"] is None
        if o["apogee"] is not None and o["perigee"] is not None:
            low, high = sorted((o["perigee"], o["apogee"]))
            orbits.append((low, high, g))
            if o["inclination"] is not None:
                for key, v in (("alt", round((low + high) / 2)), ("inc", round(o["inclination"], 2)),
                               ("g", g), ("id", o["norad"]), ("name", o["name"])):
                    points[key].append(v)

    with con:
        for m, v in [("total", len(orbit)), ("mass", mass), *types.items()]:
            con.execute("INSERT OR REPLACE INTO snapshots VALUES(?,?,?)", (today, m, v))

    rows = lambda q, *a: [dict(r) for r in con.execute(q, a)]
    base = con.execute("SELECT min(first_seen) FROM objects").fetchone()[0]
    launches = rows(
        """SELECT substr(launch,1,4) y, count(*) n FROM objects
           WHERE type='PAYLOAD' AND launch IS NOT NULL GROUP BY y ORDER BY y""")
    # une seule ligne par paire et par TCA proche : le message le plus récent
    seen, conj = set(), []
    for c in rows("SELECT * FROM cdm WHERE tca > ? ORDER BY created DESC", db.iso(t)):
        key = (*sorted((c["sat1"], c["sat2"])), c["tca"][:10])
        if key not in seen:
            seen.add(key)
            conj.append(c)
    conj.sort(key=lambda c: -(c["pc"] or 0))
    status = []
    for s in SOURCES:
        ok = con.execute("SELECT at, rows, detail FROM fetch_log WHERE source=? AND ok=1 "
                         "ORDER BY at DESC LIMIT 1", (s,)).fetchone()
        last = con.execute("SELECT ok, detail FROM fetch_log WHERE source=? "
                           "ORDER BY rowid DESC LIMIT 1", (s,)).fetchone()
        status.append({"source": s, "at": ok["at"] if ok else None, "rows": ok["rows"] if ok else 0,
                       "error": last["detail"] if last and not last["ok"] else None})
    return {
        "generated": db.iso(t), "total": len(orbit), "types": types,
        "fresh": sum(1 for o in orbit if o["gp_epoch"] and o["gp_epoch"][:10] >= ago(10)),
        "mass": mass, "with_mass": with_mass,
        "catalogued": con.execute("SELECT count(*) FROM objects").fetchone()[0],
        "groups": GROUPES,
        "states": [{"name": x, "actifs": states[x]["actifs"], "inactifs": states[x]["inactifs"]} for x in REGIMES],
        "unknown_status": unknown,
        "density": densite(orbits, 200, 2000, 20),
        "density_far": densite(orbits, 0, 40000, 200),
        "points": points,
        "geo": [[r["norad"], r["name"], r["country"], groupe(kind(r["type"]), r["active"]), r["longitude"],
                 r["inclination"], r["drift"], r["tle_epoch"]] for r in con.execute(
            """SELECT g.*, o.name, o.type, coalesce(o.country,'?') country, d.active FROM geo g
               JOIN objects o USING(norad) LEFT JOIN discos d ON d.satno=g.norad ORDER BY g.longitude""")],
        "geo_missing": int(db.get_state(con, "geo_missing", 0)),
        "geo_at": con.execute("SELECT max(computed) FROM geo").fetchone()[0],
        "catalogue": latest_objects(con),
        "country_counts": dict(con.execute("SELECT coalesce(country,'?'), count(*) FROM objects GROUP BY 1").fetchall()),
        "latest_launches": latest_launches(con),
        "regimes": [{"name": r, **regimes[r]} for r in
                    REGIMES if r in regimes],
        "countries": [{"code": c, "total": n.total(), **n} for c, n in
                      sorted(countries.items(), key=lambda x: -x[1].total())[:10]],
        "launches": launches,
        "trend": rows("SELECT day, value FROM snapshots WHERE metric='total' ORDER BY day DESC LIMIT 365")[::-1],
        "conjunctions": conj[:12], "conj_total": len(conj),
        "reentry_forecast": rows(
            """SELECT t.*, o.name, o.type, d.mass FROM tip t LEFT JOIN objects o USING(norad)
               LEFT JOIN discos d ON d.satno=t.norad WHERE t.decay_epoch > ? AND o.decay IS NULL
               ORDER BY t.decay_epoch LIMIT 100""", t.strftime("%Y-%m-%d %H:%M:%S")),
        "reentry_discos": rows(
            """SELECT o.norad, o.name, o.type, o.country, o.apogee, o.perigee, d.mass, d.pred_decay
               FROM objects o JOIN discos d ON d.satno=o.norad
               WHERE o.decay IS NULL AND d.pred_decay BETWEEN ? AND ?
                 AND o.norad NOT IN (SELECT norad FROM tip WHERE decay_epoch > ?)
               ORDER BY d.pred_decay, o.norad""", today, db.iso(t + timedelta(days=90))[:10],
            t.strftime("%Y-%m-%d %H:%M:%S")),
        "reentered": rows(
            """SELECT o.norad, o.name, o.type, o.country, o.decay, d.mass FROM objects o
               LEFT JOIN discos d ON d.satno=o.norad WHERE o.decay BETWEEN ? AND ?
               ORDER BY o.decay DESC, o.norad DESC""", ago(14), today)[:12],
        "reentered_30": con.execute("SELECT count(*) FROM objects WHERE decay BETWEEN ? AND ?",
                                    (ago(30), today)).fetchone()[0],
        "launched_30": con.execute("SELECT count(*) FROM objects WHERE type='PAYLOAD' AND launch BETWEEN ? AND ?",
                                   (ago(30), today)).fetchone()[0],
        "new_objects": rows(
            """SELECT norad, name, cospar, type, country, first_seen FROM objects
               WHERE first_seen > ? AND first_seen >= ? ORDER BY first_seen DESC, norad DESC LIMIT 12""",
            base or today, ago(7)),
        "status": status,
    }


def write(con, cfg, simulated=False):
    data = situation(con)
    data["simulated"] = simulated
    # "<" échappé : un nom d'objet ne peut pas fermer la balise <script>
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    html = Path(__file__).with_name("dashboard.html").read_text("utf-8").replace("__DATA__", blob)
    tmp = cfg.page_path.with_suffix(".tmp")
    tmp.write_text(html, "utf-8")
    tmp.replace(cfg.page_path)
    return data
