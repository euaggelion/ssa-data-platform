"""Collecte DISCOSweb : masse, forme et section des objets en orbite.

L'API est paginée (100 par page) et limitée en débit. On ne demande donc que les
objets en orbite dont la fiche manque ou a vieilli, par lots de 100 numéros SATNO.
Si le serveur refuse ce filtre, on parcourt le catalogue page par page et on
reprend au même endroit à l'exécution suivante.
"""
import time
from datetime import timedelta

import requests

from . import db
from .spacetrack import SourceError, num

PAGE = 100


class Discos:
    def __init__(self, cfg):
        if not cfg.discos_token:
            raise SourceError("DISCOS_TOKEN non défini")
        self.cfg, self.left = cfg, cfg.discos_max_requests
        self.http = requests.Session()
        self.http.headers.update({"Authorization": f"Bearer {cfg.discos_token}",
                                  "DiscosWeb-Api-Version": "2"})

    def get(self, **params):
        for _ in range(5):
            self.left -= 1
            r = self.http.get(self.cfg.discos_url + "/api/objects", params=params, timeout=120)
            wait = r.headers.get("Retry-After")
            if r.status_code == 429:
                time.sleep(float(wait or 60) + 1)
                continue
            if r.status_code == 200 and r.headers.get("X-Ratelimit-Remaining") == "0":
                time.sleep(float(wait or 60) + 1)
            return r
        raise SourceError("limite de débit DISCOS persistante")


def check(r):
    if r.status_code in (401, 403):
        raise SourceError(f"jeton DISCOS refusé (HTTP {r.status_code})")
    if r.status_code != 200:
        raise SourceError(f"HTTP {r.status_code} sur objects")
    return r.json()


def store(con, data):
    stamp, rows = db.iso(db.now()), []
    for d in data:
        a = d["attributes"]
        if a.get("satno") is not None:
            rows.append((int(a["satno"]), str(d["id"]), a.get("objectClass"), num(a.get("mass")),
                         a.get("shape"), num(a.get("xSectAvg")), stamp))
    con.executemany("INSERT OR REPLACE INTO discos VALUES(?,?,?,?,?,?,?)", rows)
    return len(rows)


def wanted(con, cfg):
    cutoff = db.iso(db.now() - timedelta(days=cfg.discos_refresh_days))
    return [r[0] for r in con.execute(
        """SELECT o.norad FROM objects o LEFT JOIN discos d ON d.satno=o.norad
           WHERE o.decay IS NULL AND (d.satno IS NULL OR d.fetched < ?)
           ORDER BY d.fetched IS NOT NULL, d.fetched, o.norad""", (cutoff,))]


def by_satno(con, api, ids):
    """Renvoie le nombre de fiches lues, ou None si le filtre est refusé."""
    n = 0
    for i in range(0, len(ids), PAGE):
        if api.left <= 0:
            break
        batch = ids[i:i + PAGE]
        r = api.get(**{"filter": f"in(satno,({','.join(map(str, batch))}))", "page[size]": PAGE})
        if r.status_code == 400 and i == 0:
            return None
        data = check(r)["data"]
        found = {d["attributes"].get("satno") for d in data}
        if not found <= set(batch):  # filtre ignoré par le serveur
            return None
        with con:
            n += store(con, data)
            # objets inconnus de DISCOS : on le note pour ne pas les redemander chaque jour
            con.executemany("INSERT OR REPLACE INTO discos(satno,fetched) VALUES(?,?)",
                            [(s, db.iso(db.now())) for s in batch if s not in found])
    return n


def by_page(con, api):
    n, page = 0, int(db.get_state(con, "discos_page", 1))
    while api.left > 0:
        body = check(api.get(**{"page[size]": PAGE, "page[number]": page}))
        last = body["meta"]["pagination"]["totalPages"]
        page = page + 1 if page < last else 1
        with con:
            n += store(con, body["data"])
            db.set_state(con, "discos_page", page)
        if page == 1:
            break
    return n


def collect(con, cfg, report):
    try:
        ids = wanted(con, cfg)
        if not ids:
            report("discos : rien à demander")
            return True
        api = Discos(cfg)
        n = by_satno(con, api, ids)
        if n is None:
            report("discos : filtre SATNO refusé, parcours page par page")
            n = by_page(con, api)
        left = len(wanted(con, cfg))
        db.log(con, "discos", True, n, f"{left} fiches restantes")
        report(f"discos : {n} fiches lues, {left} restantes")
        return True
    except (SourceError, requests.RequestException, KeyError, ValueError) as e:
        db.log(con, "discos", False, detail=f"{type(e).__name__}: {e}")
        report(f"discos : ÉCHEC ({e})")
        return False
