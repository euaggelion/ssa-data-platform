"""python -m ssa daily | discos | gp | history | report | backup"""
import argparse
import random
import sys
import time

from . import config, db
from .collecte import discos, history, spacetrack
from .transformation import geo, report


def every_hour(job):
    """Répète `job` à minute fixe, loin de :00 et :30 comme le demande Space-Track."""
    minute = random.choice([*range(7, 24), *range(37, 54)])
    print(f"collecte chaque heure à la minute {minute}", flush=True)
    while True:
        job()
        time.sleep((minute * 60 - time.time()) % 3600 or 3600)


def main():
    p = argparse.ArgumentParser(prog="ssa")
    p.add_argument("command", choices=["daily", "discos", "gp", "history", "report", "backup"],
                   help="daily : collecte puis page ; discos : fiches et fragmentations DISCOS seules ; gp : TLE du moment, dans les fichiers et la base ; "
                        "history : quelques séries TLE historiques ; report : page seule, sans réseau ; "
                        "backup : copie de la base")
    p.add_argument("satellites", nargs="*", type=int, help="history : numéros NORAD à télécharger")
    p.add_argument("--hourly", action="store_true", help="gp : recommence chaque heure, sans s'arrêter")
    p.add_argument("--count", type=int, metavar="X",
                   help="history : télécharge l'historique des X prochains satellites, au rythme "
                        "permis par Space-Track")
    p.add_argument("--list", action="store_true",
                   help="history : liste les historiques déjà téléchargés, sans réseau")
    p.add_argument("--data", help="dossier de la base et de la page (défaut : SSA_DATA_DIR ou ./data)")
    p.add_argument("--simulated", action="store_true", help="marque la page comme données simulées")
    a = p.parse_args()
    if a.satellites and a.command != "history" or a.hourly and a.command != "gp" \
            or a.list and (a.command != "history" or a.satellites):
        p.error("les numéros NORAD vont avec history, --hourly avec gp, --list avec history seul")
    if a.count is not None and (a.command != "history" or a.satellites or a.list or a.count < 1):
        p.error("--count X (au moins 1) va avec history, sans numéros NORAD")
    cfg = config.load(a.data)
    con = db.connect(cfg.db_path)
    if a.command == "backup":
        print(f"sauvegarde : {db.backup(con, cfg.data_dir / 'backups')}")
        return
    ok = True
    say = lambda m: print(m, flush=True)
    if a.command == "gp":
        def job():
            ok = spacetrack.collect(con, cfg, say, only=["gp"])
            say("geo : %d objets placés, %d sans TLE récent" % geo.update(con, cfg))
            return ok
        if a.hourly:
            every_hour(job)
        sys.exit(0 if job() else 1)
    if a.list:
        return history.show(con, cfg, say)
    if a.command == "discos":
        sys.exit(0 if discos.collect(con, cfg, say) else 1)
    if a.command == "history":
        try:
            sys.exit(0 if history.collect(con, cfg, say, a.satellites, a.count) else 1)
        except KeyboardInterrupt:
            sys.exit("Interrompu : ce qui est téléchargé est conservé, relancer pour continuer.")
    if a.command == "daily":
        ok = spacetrack.collect(con, cfg, say)
        ok = discos.collect(con, cfg, say) and ok
    if not con.execute("SELECT 1 FROM objects LIMIT 1").fetchone():
        sys.exit("Aucune donnée collectée : page non écrite.")
    say("geo : %d objets placés, %d sans TLE récent" % geo.update(con, cfg))
    report.write(con, cfg, a.simulated)
    print(f"page : {cfg.page_path}")
    sys.exit(0 if ok else 1)  # page à jour avec les dernières données valides, mais échec signalé


main()
