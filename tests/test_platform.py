import json
import re

import pytest

from fake_sources import Fake
from ssa import config, db
from ssa.collecte import discos, spacetrack
from ssa.transformation import report


@pytest.fixture
def env(tmp_path):
    fake = Fake()
    cfg = config.load(tmp_path)
    cfg.st_url = cfg.discos_url = fake.url
    cfg.st_user, cfg.st_password, cfg.discos_token = "moi", "bon", "jeton"
    return fake, cfg, db.connect(cfg.db_path), []


def run(env):
    fake, cfg, con, out = env
    a = spacetrack.collect(con, cfg, out.append)
    return discos.collect(con, cfg, out.append) and a


def age(con, hours):
    con.execute("UPDATE fetch_log SET at=strftime('%Y-%m-%dT%H:%M:%SZ', at, ?)", (f"-{hours} hours",))
    con.commit()


def test_full_run_and_page(env):
    fake, cfg, con, _ = env
    assert run(env)
    data = report.write(con, cfg)
    alive = [r for r in fake.cat if not r["DECAY"]]
    assert data["total"] == len(alive) == data["fresh"]
    assert data["mass"] == sum(50 + int(r["NORAD_CAT_ID"]) for r in alive if int(r["NORAD_CAT_ID"]) % 10)
    assert sum(sum(r.get(t, 0) for t in report.TYPES) for r in data["regimes"]) == data["total"]
    assert data["conj_total"] == 15  # 30 messages, 2 par rencontre : seul le plus récent compte
    html = cfg.page_path.read_text()
    blob = re.search(r'id="data">(.*?)</script>', html, re.S)[1]
    assert json.loads(blob)["total"] == data["total"]


def test_no_refetch_before_minimum_age(env):
    fake, cfg, con, _ = env
    run(env)
    fake.log.clear()
    assert run(env)
    assert fake.log == []


def test_next_day_detects_new_and_decayed(env):
    fake, cfg, con, _ = env
    run(env)
    age(con, 24)
    con.execute("UPDATE objects SET first_seen=date('now','-1 day')")
    con.commit()
    fake.cat.append({**fake.cat[0], "NORAD_CAT_ID": "100001", "SATNAME": "NOUVEAU", "DECAY": None})
    alive = next(r for r in fake.cat if not r["DECAY"])
    alive["DECAY"] = db.iso(db.now())[:10]
    run(env)
    data = report.situation(con)
    assert [o["norad"] for o in data["new_objects"]] == [100001]
    assert int(alive["NORAD_CAT_ID"]) in [o["norad"] for o in data["reentered"]]
    assert len([p for p in fake.log if "satcat" in p]) == 2


def test_partial_failure_keeps_old_data(env):
    fake, cfg, con, _ = env
    run(env)
    before = report.situation(con)["total"]
    age(con, 24)
    fake.broken = {"satcat"}
    assert not run(env)
    data = report.situation(con)
    assert data["total"] == before
    st = {s["source"]: s for s in data["status"]}
    assert st["satcat"]["error"] and st["satcat"]["at"] and not st["gp"]["error"]


def test_bad_credentials(env):
    fake, cfg, con, out = env
    cfg.st_password, cfg.discos_token = "faux", "faux"
    assert not run(env)
    assert not any("/class/" in p for p in fake.log)
    assert "faux" not in " ".join(out)


def test_discos_budget_resumes(env):
    fake, cfg, con, _ = env
    cfg.discos_max_requests = 5
    run(env)
    first = con.execute("SELECT count(*) FROM discos").fetchone()[0]
    assert first == 500
    discos.collect(con, cfg, print)
    assert con.execute("SELECT count(*) FROM discos").fetchone()[0] == 1000


def test_discos_page_walk_when_filter_refused(env):
    fake, cfg, con, _ = env
    fake.filter_ok = False
    assert run(env)
    assert discos.wanted(con, cfg) == []


def test_discos_429(env):
    fake, cfg, con, _ = env
    fake.throttle = 1
    assert run(env)


def test_backup_rotates(env, tmp_path):
    import sqlite3
    _, _, con, _ = env
    run(env)
    folder = tmp_path / "backups"
    folder.mkdir()
    for i in range(1, 21):
        (folder / f"ssa-2020-01-{i:02d}.sqlite").touch()
    path = db.backup(con, folder)
    assert len(list(folder.iterdir())) == 14 and path.exists()
    assert sqlite3.connect(path).execute("SELECT count(*) FROM objects").fetchone()[0] == 3000
