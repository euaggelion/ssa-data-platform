"""Historique TLE (classe gp_history), quelques satellites par exécution.

Space-Track demande de ne télécharger l'historique d'un objet qu'une seule fois. La table
`history` retient donc, par satellite, la date jusqu'à laquelle il est acquis : une série
complète n'est jamais redemandée, une série interrompue reprend où elle en était.
"""
import fcntl
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import requests

from .. import db, tle
from .spacetrack import QueryTooLarge, RateLimited, SourceError, SpaceTrack, exclusive

FIRST_DAY = date(1957, 10, 1)  # avant Spoutnik 1 : couvre tout le catalogue
# Limites du compte, toutes classes confondues : moins de 30 requêtes par minute et de 300 par
# heure. On reste à 200 par heure, régulièrement espacées, pour laisser de la place au reste.
MAX_PER_HOUR = 200
PAUSE = 3600 / MAX_PER_HOUR  # 18 s entre deux requêtes, même d'une exécution à l'autre
SESSION = 50  # requêtes par connexion, avant que la session n'expire
MAX_FAILURES = 3  # échecs consécutifs avant l'arrêt
MIN_WINDOW = 30  # jours


def candidates(con, wanted):
    """Satellites demandés, puis séries commencées, puis catalogue par numéro NORAD."""
    done = {r[0] for r in con.execute("SELECT norad FROM history WHERE done=1")}
    rest = [r[0] for r in con.execute(
        """SELECT o.norad FROM objects o LEFT JOIN history h USING(norad)
           ORDER BY h.norad IS NULL, o.norad""")]
    return [n for n in dict.fromkeys([*wanted, *rest]) if n not in done]


def show(con, cfg, report):
    """Liste les satellites dont l'historique est téléchargé, en entier ou en partie."""
    rows = con.execute("""SELECT h.*, o.name FROM history h LEFT JOIN objects o USING(norad)
                          ORDER BY h.norad""").fetchall()
    report(f"{'NORAD':>9}  {'Nom':<24}  {'État':<8}  {'Acquis jusqu’au':<15}  {'TLE ajoutés':>11}  Dernier téléchargement")
    empty = 0
    for r in rows:
        state = "partiel" if not r["done"] else "complet"
        if r["done"] and not tle.path(cfg.tle_dir, r["norad"]).exists():
            state, empty = "sans TLE", empty + 1
        report(f"{r['norad']:>9}  {(r['name'] or '?')[:24]:<24}  {state:<8}  "
               f"{min(r['upto'], r['at'][:10]):<15}  {r['sets']:>11}  {r['at']}")
    done = sum(r["done"] for r in rows)
    report(f"{done - empty} complets, {empty} sans TLE, {len(rows) - done} partiels")


@contextmanager
def single(cfg):
    """Une seule exécution à la fois : deux en parallèle demanderaient les mêmes séries."""
    with open(cfg.data_dir / "history.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SourceError("un téléchargement d'historique est déjà en cours") from None
        yield


def recent(con):
    """Requêtes gp_history de la dernière heure, réussies ou non."""
    return con.execute("SELECT count(*) FROM fetch_log WHERE source='gp_history' AND at > ?",
                       (db.iso(db.now() - timedelta(hours=1)),)).fetchone()[0]


def wait_turn(con, pause, report):
    """Attend que la prochaine requête respecte l'intervalle et le plafond horaire."""
    if recent(con) >= MAX_PER_HOUR:
        report("gp_history : plafond horaire atteint, attente")
        while recent(con) >= MAX_PER_HOUR:
            time.sleep(30)
    last = con.execute("SELECT max(at) FROM fetch_log WHERE source='gp_history'").fetchone()[0]
    if last and pause:
        elapsed = time.time() - datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp()
        time.sleep(min(pause, max(0, pause + 1 - elapsed)))  # + 1 : l'heure est notée à la seconde


def fetch(con, st, norad, budget, pause, report):
    """Télécharge une série par périodes. Renvoie (terminé, TLE ajoutés)."""
    row = con.execute("SELECT upto FROM history WHERE norad=?", (norad,)).fetchone()
    start = date.fromisoformat(row["upto"]) if row else FIRST_DAY
    end = db.now().date() + timedelta(days=1)
    window, added = max(1, (end - start).days), 0
    while start < end:
        if budget["left"] <= 0:
            return False, added
        stop = min(end, start + timedelta(days=window))
        budget["left"] -= 1
        wait_turn(con, pause, report)
        # verrou limité à la requête et à son enregistrement : la collecte horaire peut passer
        # entre deux requêtes d'un long téléchargement
        with exclusive(st.cfg):
            try:
                text = st.text(f"gp_history/NORAD_CAT_ID/{norad}/EPOCH/{start}--{stop}/orderby/EPOCH%20asc")
                pairs, bad = tle.parse("" if "NO RESULTS" in text[:200].upper() else text)
                if bad and not pairs:
                    raise SourceError(f"réponse inattendue : {text[:100]!r}")
            except QueryTooLarge as e:
                db.log(con, "gp_history", False, detail=f"{norad} {start}--{stop} : {e}")
                if window <= MIN_WINDOW:
                    raise SourceError(f"requête refusée même sur {window} jours ({e})")
                window = (stop - start).days // 2  # la même requête échouerait encore
                continue
            except (SourceError, requests.RequestException) as e:
                db.log(con, "gp_history", False, detail=f"{norad} {start}--{stop} : {e}")
                raise
            n = tle.add(st.cfg.tle_dir, norad, pairs)
            added += n
            con.execute(
                """INSERT INTO history VALUES(?,?,?,?,?) ON CONFLICT(norad) DO UPDATE SET
                     upto=excluded.upto, sets=sets+excluded.sets, done=excluded.done, at=excluded.at""",
                (norad, stop.isoformat(), n, int(stop >= end), db.iso(db.now())))
            db.log(con, "gp_history", True, len(pairs),
                   f"{norad} {start}--{stop}" + (f", {bad} lignes ignorées" if bad else ""))
        start = stop
    return True, added


def collect(con, cfg, report, satellites=(), count=None, pause=PAUSE):
    """Télécharge les satellites demandés, ou les prochains jusqu'à obtenir `count`
    séries (les objets sans TLE ne comptent pas), ou à défaut autant que le
    permet HISTORY_MAX_REQUESTS."""
    try:
        with single(cfg):
            return _collect(con, cfg, report, satellites, count, pause)
    except (SourceError, requests.RequestException, OSError) as e:
        report(f"gp_history : ÉCHEC, arrêt ({e})")
        return False


def _collect(con, cfg, report, satellites, count, pause):
    todo = candidates(con, satellites or cfg.history_satellites)
    if satellites:  # demande explicite : ces satellites et aucun autre
        for n in set(satellites) - set(todo):
            report(f"gp_history/{n} : déjà complet, pas de requête")
        todo = [n for n in todo if n in set(satellites)]
    if not todo:
        report("gp_history : rien à demander")
        return True
    if count:
        budget = {"left": float("inf")}  # wait_turn attend si le plafond horaire est atteint
        report(f"gp_history : {min(count, len(todo))} satellites, au moins "
               f"{min(count, len(todo)) * pause / 60:.0f} min")
    else:
        budget = {"left": min(cfg.history_max_requests, MAX_PER_HOUR - recent(con))}
        if budget["left"] <= 0:
            report("gp_history : plafond de requêtes atteint, réessayer dans une heure")
            return True
    cfg.tle_dir.mkdir(parents=True, exist_ok=True)
    ok, complete, failures, queue = True, 0, 0, iter(todo)
    finished = lambda: budget["left"] <= 0 or (count and complete >= count)
    norad = next(queue, None)
    while norad is not None and not finished():
        with SpaceTrack(cfg) as st:
            used = 0
            while norad is not None and not finished() and used < SESSION:
                used += 1
                try:
                    done, n = fetch(con, st, norad, budget, pause, report)
                    empty = done and not tle.path(cfg.tle_dir, norad).exists()
                    complete, failures = complete + (done and not empty), 0
                    report((f"[{complete}/{count}] " if count else "") + f"gp_history/{norad} : "
                           + ("aucun TLE publié" if empty else f"{n} TLE ajoutés")
                           + ("" if done else ", série à poursuivre"))
                except RateLimited:
                    raise
                except SourceError as e:  # propre à ce satellite : on passe au suivant
                    ok, failures = False, failures + 1
                    report(f"gp_history/{norad} : ÉCHEC ({e})")
                    if failures >= MAX_FAILURES:
                        raise SourceError(f"{failures} échecs de suite") from None
                norad = next(queue, None)
    report(f"gp_history : {len(candidates(con, ()))} satellites du catalogue sans historique complet")
    return ok
