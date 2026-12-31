"""Objets GEO : longitude, inclinaison et dérive, calculées depuis le dernier TLE et gardées en base.

La longitude est la longitude moyenne (nœud ascendant + argument du périgée + anomalie moyenne
- temps sidéral de Greenwich) : le centre de l'oscillation quotidienne de l'objet, et non sa
position instantanée. Toutes sont ramenées à la même date grâce à la dérive.
"""
import math
from datetime import datetime, timedelta, timezone

from .. import db, tle
from .orbites import RT, regime

MU = 398600.4418  # km³/s²
J2 = 1.08262668e-3
ROTATION = 360.98564736629  # rotation de la Terre, degrés par jour
J2000 = datetime(2000, 1, 1, 12, tzinfo=timezone.utc)
AGE_MAX = 30  # jours ; au-delà, la position extrapolée n'a plus de sens


def elements(pair):
    """(époque, longitude moyenne à l'époque, inclinaison, dérive en °/jour) d'un TLE.

    Longitude dans [-180, 180[, positive vers l'est ; dérive positive vers l'est.
    """
    l2 = pair[1]
    inc, node, peri, anomaly = (float(l2[a:b]) for a, b in ((8, 16), (17, 25), (34, 42), (43, 51)))
    ecc, motion = float("0." + l2[26:33].strip().replace(" ", "0")), float(l2[52:63])
    year, day = tle.epoch(pair)
    at = datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=day - 1)
    sidereal = 280.46061837 + ROTATION * ((at - J2000) / timedelta(days=1))
    # aplatissement terrestre : le nœud et le périgée tournent, d'environ 0,013 °/jour au total
    a = (MU / (motion * 2 * math.pi / 86400) ** 2) ** (1 / 3)
    k, c = 1.5 * J2 * (RT / (a * (1 - ecc ** 2))) ** 2 * motion * 360, math.cos(math.radians(inc))
    drift = motion * 360 - ROTATION - k * c + k / 2 * (5 * c * c - 1)
    return at, wrap(node + peri + anomaly - sidereal), inc, drift


def wrap(angle):
    return (angle + 180) % 360 - 180


def update(con, cfg):
    """Recalcule toute la table et renvoie (objets placés, objets GEO sans TLE récent)."""
    now, rows, missing = db.now(), [], 0
    for o in con.execute("SELECT norad, apogee, perigee, inclination FROM objects WHERE decay IS NULL").fetchall():
        if regime(o["apogee"], o["perigee"], o["inclination"]) != "GEO":
            continue
        pair = tle.last(cfg.tle_dir, o["norad"])
        at, lon, inc, drift = elements(pair) if pair else (None,) * 4
        age = (now - at) / timedelta(days=1) if at else None
        if age is None or age > AGE_MAX:
            missing += 1
            continue
        rows.append((o["norad"], round(wrap(lon + drift * age), 3), round(inc, 4), round(drift, 4),
                     db.iso(at), db.iso(now)))
    with con:
        con.execute("DELETE FROM geo")
        con.executemany("INSERT INTO geo VALUES(?,?,?,?,?,?)", rows)
        db.set_state(con, "geo_missing", missing)
    return len(rows), missing
