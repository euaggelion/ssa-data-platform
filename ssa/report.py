"""Calcule la situation en orbite et écrit la page HTML autonome."""
import json
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from . import db

TYPES = ["PAYLOAD", "ROCKET BODY", "DEBRIS", "UNKNOWN"]
SOURCES = ["satcat", "gp", "tip", "cdm", "discos"]


def kind(t):
    return t if t in TYPES else "UNKNOWN"


def regime(apogee, perigee):
    if apogee is None or perigee is None:
        return "Orbite non publiée"
    if apogee <= 2000:
        return "LEO"
    if perigee >= 35286 and apogee <= 36286:
        return "GEO"
    if perigee >= 2000 and apogee < 35286:
        return "MEO"
    return "Elliptique et autres"


def situation(con):
    t = db.now()
    today = db.iso(t)[:10]
    ago = lambda n: db.iso(t - timedelta(days=n))[:10]
    orbit = con.execute(
        """SELECT o.*, d.mass FROM objects o LEFT JOIN discos d ON d.satno=o.norad
           WHERE o.decay IS NULL""").fetchall()
    types, bins = Counter(), defaultdict(Counter)
    regimes, countries = defaultdict(Counter), defaultdict(Counter)
    mass = with_mass = 0
    for o in orbit:
        k = kind(o["type"])
        reg = regime(o["apogee"], o["perigee"])
        types[k] += 1
        regimes[reg][k] += 1
        countries[o["country"] or "?"][k] += 1
        if o["mass"]:
            mass += o["mass"]
            with_mass += 1
            regimes[reg]["mass"] += o["mass"]
        if reg == "LEO":
            alt = (o["apogee"] + o["perigee"]) / 2
            if alt >= 200:
                bins[min(int(alt // 50) * 50, 1950)][k] += 1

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
        "bins": [{"alt": a, **bins[a]} for a in range(200, 2000, 50)],
        "regimes": [{"name": r, **regimes[r]} for r in
                    ["LEO", "MEO", "GEO", "Elliptique et autres", "Orbite non publiée"] if r in regimes],
        "countries": [{"code": c, "total": n.total(), **n} for c, n in
                      sorted(countries.items(), key=lambda x: -x[1].total())[:10]],
        "launches": launches,
        "trend": rows("SELECT day, value FROM snapshots WHERE metric='total' ORDER BY day DESC LIMIT 365")[::-1],
        "conjunctions": conj[:12], "conj_total": len(conj),
        "reentry_forecast": rows(
            """SELECT t.*, o.name, o.type, d.mass FROM tip t LEFT JOIN objects o USING(norad)
               LEFT JOIN discos d ON d.satno=t.norad WHERE t.decay_epoch > ?
               ORDER BY t.decay_epoch LIMIT 12""", t.strftime("%Y-%m-%d %H:%M:%S")),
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
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    html = Path(__file__).with_name("dashboard.html").read_text("utf-8").replace("__DATA__", blob)
    tmp = cfg.page_path.with_suffix(".tmp")
    tmp.write_text(html, "utf-8")
    tmp.replace(cfg.page_path)
    return data
