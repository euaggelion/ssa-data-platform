"""Collecte Space-Track.

Fréquences publiées sur https://www.space-track.org/documentation : GP 1/heure,
SATCAT 1/jour (après 17:00 UTC), TIP 1/heure, CDM 3/jour. MIN_AGE_H empêche de
redemander une classe trop tôt, même si le programme est relancé à la main :
le non-respect de ces limites peut faire suspendre le compte.
"""
import fcntl
from contextlib import contextmanager
from datetime import timedelta

import requests

from .. import db, tle

# gp : 54 minutes, car l'âge se compte depuis la fin de la collecte précédente ; avec 1 h
# pile, un service horaire sauterait une collecte sur deux.
MIN_AGE_H = {"satcat": 20, "gp": 0.9, "tip": 1, "cdm": 8}


class SourceError(RuntimeError):
    pass


class QueryTooLarge(SourceError):
    """Requête interrompue par le serveur : à refaire sur une période plus courte."""


class RateLimited(SourceError):
    """Limite de débit atteinte : ne plus rien demander."""


@contextmanager
def exclusive(cfg):
    """Un seul service à la fois sur Space-Track : les limites valent pour tout le compte."""
    with open(cfg.data_dir / "spacetrack.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def day(v):
    return v[:10] if v else None


class SpaceTrack:
    def __init__(self, cfg):
        self.cfg, self.http = cfg, requests.Session()

    def __enter__(self):
        if not (self.cfg.st_user and self.cfg.st_password):
            raise SourceError("SPACETRACK_USER / SPACETRACK_PASSWORD non définis")
        r = self.http.post(self.cfg.st_url + "/ajaxauth/login", timeout=60,
                           data={"identity": self.cfg.st_user, "password": self.cfg.st_password})
        if r.status_code != 200 or "Failed" in r.text[:200]:
            raise SourceError(f"connexion Space-Track refusée (HTTP {r.status_code})")
        return self

    def __exit__(self, *_):
        try:
            self.http.get(self.cfg.st_url + "/ajaxauth/logout", timeout=30)
        except requests.RequestException:
            pass
        self.http.close()

    def query(self, path):
        url = f"{self.cfg.st_url}/basicspacedata/query/class/{path}/format/json"
        r = self.http.get(url, timeout=300)
        if r.status_code != 200:
            raise SourceError(f"HTTP {r.status_code} sur {path.split('/')[0]}")
        rows = r.json()
        if not isinstance(rows, list) or (rows and "error" in rows[0]):
            raise SourceError(f"réponse inattendue : {str(rows)[:150]}")
        return rows

    def text(self, path):
        """Requête au format TLE, bien plus compact que JSON pour les longues séries."""
        url = f"{self.cfg.st_url}/basicspacedata/query/class/{path}/format/tle"
        try:
            r = self.http.get(url, timeout=300)
        except requests.ReadTimeout:
            raise QueryTooLarge("pas de réponse en 300 s") from None
        if r.status_code == 204:  # aucun TLE pour cet objet ou cette période
            return ""
        head = r.text[:500]
        if r.status_code == 429 or "rate limit" in head.lower():
            raise RateLimited("limite de débit Space-Track atteinte")
        if "# ERROR" in r.text:  # peut arriver après un début de réponse valide
            raise QueryTooLarge(r.text[r.text.index("# ERROR"):][:150].strip())
        if r.status_code != 200:
            raise SourceError(f"HTTP {r.status_code} sur {path.split('/')[0]}")
        return r.text


def store_satcat(con, st, since):
    rows = st.query("satcat/CURRENT/Y/orderby/NORAD_CAT_ID")
    if len(rows) < 100:  # un catalogue presque vide signale un incident, pas la réalité
        raise SourceError(f"SATCAT anormalement court ({len(rows)} lignes)")
    today = db.iso(db.now())[:10]
    whole = lambda v: int(v) if v not in (None, "") else None
    records = [{
        "norad": int(r["NORAD_CAT_ID"]), "name": r.get("SATNAME") or r.get("OBJECT_NAME"),
        "cospar": r.get("INTLDES"), "type": r.get("OBJECT_TYPE") or "UNKNOWN",
        "country": r.get("COUNTRY"), "launch": day(r.get("LAUNCH")), "site": r.get("SITE"),
        "decay": day(r.get("DECAY")), "period": num(r.get("PERIOD")),
        "inclination": num(r.get("INCLINATION")), "apogee": num(r.get("APOGEE")),
        "perigee": num(r.get("PERIGEE")), "rcs": r.get("RCS_SIZE"), "rcs_value": num(r.get("RCSVALUE")),
        "comment": r.get("COMMENT"), "comment_code": r.get("COMMENTCODE"),
        "launch_year": whole(r.get("LAUNCH_YEAR")), "launch_num": whole(r.get("LAUNCH_NUM")),
        "launch_piece": r.get("LAUNCH_PIECE"), "file": whole(r.get("FILE")),
        "updated": today, "first_seen": today} for r in rows]
    cols = list(records[0])
    con.executemany(
        f"""INSERT INTO objects({",".join(cols)}) VALUES({",".join(":" + c for c in cols)})
            ON CONFLICT(norad) DO UPDATE SET
            {",".join(f"{c}=excluded.{c}" for c in cols if c not in ("norad", "first_seen"))}""", records)
    return len(rows)


def store_gp(con, st, since):
    """Orbites fraîches (< 10 jours) : archive les TLE dans les fichiers, puis met la base à jour.

    Ne crée pas d'objet en base, le SATCAT fait foi.
    """
    rows = st.query("gp/decay_date/null-val/epoch/%3Enow-10/orderby/norad_cat_id")
    folder = st.cfg.tle_dir
    folder.mkdir(parents=True, exist_ok=True)
    for r in rows:
        pair = tle.clean(r.get("TLE_LINE1"), r.get("TLE_LINE2"))
        if pair:  # pas de TLE au-delà du numéro 339999
            tle.add(folder, r["NORAD_CAT_ID"], [pair])
    con.executemany(
        """UPDATE objects SET period=?, inclination=?, apogee=?, perigee=?, gp_epoch=?
           WHERE norad=?""",
        [(num(r["PERIOD"]), num(r["INCLINATION"]), num(r["APOAPSIS"]), num(r["PERIAPSIS"]),
          r["EPOCH"], int(r["NORAD_CAT_ID"])) for r in rows])
    return len(rows)


def store_tip(con, st, since):
    rows = st.query(f"tip/INSERT_EPOCH/%3Enow-{since}/orderby/MSG_EPOCH%20asc")
    con.executemany(
        "INSERT OR REPLACE INTO tip VALUES(?,?,?,?,?,?)",  # tri croissant : le dernier message gagne
        [(int(r["NORAD_CAT_ID"]), r.get("MSG_EPOCH"), r.get("DECAY_EPOCH"), num(r.get("WINDOW")),
          num(r.get("LAT")), num(r.get("LON"))) for r in rows])
    return len(rows)


def store_cdm(con, st, since):
    rows = st.query(f"cdm_public/CREATED/%3Enow-{since}/orderby/CREATED%20asc")
    con.executemany(
        "INSERT OR REPLACE INTO cdm VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        [(str(r["CDM_ID"]), r.get("CREATED"), r.get("TCA"), num(r.get("MIN_RNG")), num(r.get("PC")),
          int(r["SAT_1_ID"]), r.get("SAT_1_NAME"), r.get("SAT1_OBJECT_TYPE"),
          int(r["SAT_2_ID"]), r.get("SAT_2_NAME"), r.get("SAT2_OBJECT_TYPE")) for r in rows])
    con.execute("DELETE FROM cdm WHERE tca < ?", (db.iso(db.now() - timedelta(days=30)),))
    return len(rows)


STEPS = {"satcat": store_satcat, "gp": store_gp, "tip": store_tip, "cdm": store_cdm}


def collect(con, cfg, report, only=tuple(STEPS)):
    with exclusive(cfg):
        return _collect(con, cfg, report, only)


def _collect(con, cfg, report, only):
    due = {}
    for name in only:
        last = db.last_ok(con, name)
        age = (db.now() - last).total_seconds() / 3600 if last else None
        if age is not None and age < MIN_AGE_H[name]:
            report(f"space-track/{name} : déjà à jour ({age:.1f} h), pas de requête")
        else:
            # rattrape les jours manqués, avec une journée de marge, dans la limite de 7 jours
            due[name] = 7 if age is None else min(7, int(age // 24) + 2)
    if not due:
        return True
    ok = True
    try:
        with SpaceTrack(cfg) as st:
            for name, since in due.items():
                try:
                    with con:
                        n = STEPS[name](con, st, since)
                    db.log(con, name, True, n)
                    report(f"space-track/{name} : {n} lignes")
                except (SourceError, requests.RequestException, KeyError, ValueError, OSError) as e:
                    ok = False
                    db.log(con, name, False, detail=f"{type(e).__name__}: {e}")
                    report(f"space-track/{name} : ÉCHEC ({e})")
    except (SourceError, requests.RequestException) as e:
        ok = False
        for name in due:
            db.log(con, name, False, detail=str(e))
        report(f"space-track : ÉCHEC ({e})")
    return ok
