"""Collecte DISCOSweb : fiche de chaque objet catalogué et liste des fragmentations.

L'API est paginée (100 par page) et limitée en débit. On ne demande donc que les
objets dont la fiche manque ou a vieilli, par lots de 100 numéros SATNO.
Si le serveur refuse ce filtre, on parcourt le catalogue page par page et on
reprend au même endroit à l'exécution suivante.
"""
import time
from datetime import timedelta

import requests

from .. import db
from .spacetrack import SourceError, num

PAGE = 100


class Discos:
    def __init__(self, cfg, resource="objects"):
        if not cfg.discos_token:
            raise SourceError("DISCOS_TOKEN non défini")
        self.cfg, self.left = cfg, cfg.discos_max_requests
        self.url = f"{cfg.discos_url}/api/{resource}"
        self.http = requests.Session()
        self.http.headers.update({"Authorization": f"Bearer {cfg.discos_token}",
                                  "DiscosWeb-Api-Version": "2"})

    def get(self, **params):
        for _ in range(5):
            self.left -= 1
            r = self.http.get(self.url, params=params, timeout=120)
            wait = r.headers.get("Retry-After")
            if r.status_code == 429:
                time.sleep(float(wait or 60) + 1)
                continue
            if r.status_code == 200 and r.headers.get("X-Ratelimit-Remaining") == "0":
                time.sleep(float(wait or 60) + 1)
            return r
        raise SourceError("limite de débit DISCOS persistante")


def check(r, resource="objects"):
    if r.status_code in (401, 403):
        raise SourceError(f"jeton DISCOS refusé (HTTP {r.status_code})")
    if r.status_code != 200:
        raise SourceError(f"HTTP {r.status_code} sur {resource}")
    return r.json()


FIELDS = {  # colonne : attribut DISCOS
    "cospar": "cosparId", "vimpel_id": "vimpelId", "name": "name", "object_class": "objectClass",
    "mass": "mass", "shape": "shape", "width": "width", "height": "height", "depth": "depth",
    "diameter": "diameter", "span": "span", "xsect_max": "xSectMax", "xsect_min": "xSectMin",
    "xsect_avg": "xSectAvg", "first_epoch": "firstEpoch", "mission": "mission",
    "pred_decay": "predDecayDate", "active": "active", "fragments": "cataloguedFragments",
    "fragments_on_orbit": "onOrbitCataloguedFragments"}


def store(con, data):
    stamp = db.iso(db.now())
    rows = [(int(d["attributes"]["satno"]), str(d["id"]), stamp,
             *(d["attributes"].get(a) for a in FIELDS.values()))
            for d in data if d["attributes"].get("satno") is not None]
    con.executemany(f"""INSERT OR REPLACE INTO discos(satno,discos_id,fetched,{",".join(FIELDS)})
                        VALUES(?,?,?{",?" * len(FIELDS)})""", rows)
    return len(rows)


def wanted(con, cfg):
    """Fiches manquantes ou incomplètes, puis fiches anciennes des objets en orbite.

    Un objet rentré n'évolue plus : sa fiche n'est lue qu'une fois.
    """
    cutoff = db.iso(db.now() - timedelta(days=cfg.discos_refresh_days))
    return [r[0] for r in con.execute(
        """SELECT o.norad FROM objects o LEFT JOIN discos d ON d.satno=o.norad
           WHERE d.satno IS NULL OR d.fetched = ? OR (o.decay IS NULL AND d.fetched < ?)
           ORDER BY o.decay IS NOT NULL, d.fetched IS NOT NULL, d.fetched, o.norad""",
        (db.NEVER, cutoff))]


def fragmentations(con, api):
    """Relit toute la liste (quelques pages) : les événements passés sont parfois corrigés."""
    events, objects, page, last = {}, {}, 1, 1
    while page <= last:
        body = check(api.get(include="objects", sort="id", **{"page[size]": PAGE, "page[number]": page}),
                     "fragmentations")
        last, page = body["meta"]["pagination"]["totalPages"], page + 1
        events.update({e["id"]: e for e in body["data"]})
        objects.update({o["id"]: o["attributes"] for o in body.get("included", []) if o["type"] == "object"})
    if not events:
        raise SourceError("aucune fragmentation reçue")
    stamp = db.iso(db.now())
    links = [(int(i), o["id"], objects.get(o["id"], {}).get("satno"), objects.get(o["id"], {}).get("name"))
             for i, e in events.items() for o in e["relationships"]["objects"].get("data") or []]
    with con:  # remplacement complet, ou rien en cas d'échec
        con.execute("DELETE FROM fragmentations")
        con.execute("DELETE FROM fragmentation_objects")
        for i, e in events.items():
            a = e["attributes"]
            con.execute("INSERT INTO fragmentations VALUES(?,?,?,?,?,?,?,?)",
                        (int(i), a.get("epoch"), a.get("eventType"), num(a.get("altitude")),
                         num(a.get("latitude")), num(a.get("longitude")), a.get("comment"), stamp))
        con.executemany("INSERT OR REPLACE INTO fragmentation_objects VALUES(?,?,?,?)", links)
    return len(events)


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
    ok = collect_fragmentations(con, cfg, report)
    return collect_objects(con, cfg, report) and ok


def collect_fragmentations(con, cfg, report):
    last = db.last_ok(con, "fragmentations")
    if last and db.now() - last < timedelta(hours=20):
        report("discos/fragmentations : déjà à jour, pas de requête")
        return True
    try:
        n = fragmentations(con, Discos(cfg, "fragmentations"))
        db.log(con, "fragmentations", True, n)
        report(f"discos/fragmentations : {n} événements")
        return True
    except (SourceError, requests.RequestException, KeyError, ValueError) as e:
        db.log(con, "fragmentations", False, detail=f"{type(e).__name__}: {e}")
        report(f"discos/fragmentations : ÉCHEC ({e})")
        return False


def collect_objects(con, cfg, report):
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
