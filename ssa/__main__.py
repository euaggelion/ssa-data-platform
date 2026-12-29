"""python -m ssa daily | report | backup"""
import argparse
import sys

from . import config, db, discos, report, spacetrack


def main():
    p = argparse.ArgumentParser(prog="ssa")
    p.add_argument("command", choices=["daily", "report", "backup"],
                   help="daily : collecte puis page ; report : page seule, sans réseau ; "
                        "backup : copie de la base")
    p.add_argument("--data", help="dossier de la base et de la page (défaut : SSA_DATA_DIR ou ./data)")
    p.add_argument("--simulated", action="store_true", help="marque la page comme données simulées")
    a = p.parse_args()
    cfg = config.load(a.data)
    con = db.connect(cfg.db_path)
    if a.command == "backup":
        print(f"sauvegarde : {db.backup(con, cfg.data_dir / 'backups')}")
        return
    ok = True
    if a.command == "daily":
        say = lambda m: print(m, flush=True)
        ok = spacetrack.collect(con, cfg, say)
        ok = discos.collect(con, cfg, say) and ok
    if not con.execute("SELECT 1 FROM objects LIMIT 1").fetchone():
        sys.exit("Aucune donnée collectée : page non écrite.")
    report.write(con, cfg, a.simulated)
    print(f"page : {cfg.page_path}")
    sys.exit(0 if ok else 1)  # page à jour avec les dernières données valides, mais échec signalé


main()
