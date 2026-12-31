import pytest

from fake_sources import tle as make
from ssa import db, tle
from ssa.collecte import history, spacetrack
from test_platform import age, env  # noqa: F401


def lines(cfg, norad):
    return tle.path(cfg.tle_dir, norad).read_text().splitlines()


def gp(env):
    fake, cfg, con, out = env
    return spacetrack.collect(con, cfg, out.append, only=["gp"])


def hist(env, *sats):
    fake, cfg, con, out = env
    return history.collect(con, cfg, out.append, sats, pause=0)


def asked(fake):
    return [p for p in fake.log if "gp_history" in p]


def test_add_sorts_dedupes_and_repairs(tmp_path):
    a, b, c = (make(8820, y, 5) for y in (1976, 1999, 2026))
    assert tle.add(tmp_path, 8820, [c]) == 1
    assert tle.add(tmp_path, 8820, [c]) == 0
    assert tle.add(tmp_path, 8820, [b, a, b, c]) == 2  # historique ajouté après coup, siècles compris
    f = tmp_path / "gp_8820.txt"
    assert f.read_text().splitlines() == [*a, *b, *c]
    f.write_bytes(f.read_bytes()[:-30])  # coupure pendant une écriture
    assert tle.add(tmp_path, 8820, [c]) == 1
    assert f.read_text().splitlines() == [*a, *b, *c]
    assert [p.name for p in tmp_path.iterdir()] == ["gp_8820.txt"]


def test_clean_rejects_garbage():
    a, b = make(5, 2020, 1)
    assert tle.clean(a, b) and tle.clean(a[:68], b)
    assert not tle.clean(None, None) and not tle.clean(b, a) and not tle.clean(a, make(6, 2020, 1)[1])
    assert not tle.clean(a[:18] + "xx" + a[20:], b)


def test_gp_appends_only_new_sets(env):
    fake, cfg, con, _ = env
    alive = [int(r["NORAD_CAT_ID"]) for r in fake.cat if not r["DECAY"]]
    assert gp(env)
    assert len(list(cfg.tle_dir.iterdir())) == len(alive)
    assert gp(env) and len([p for p in fake.log if "/gp/" in p]) == 1  # moins d'une heure
    age(con, 1)
    assert gp(env)  # mêmes TLE
    assert len(lines(cfg, alive[0])) == 2
    age(con, 1)
    fake.gp_day = 101
    assert gp(env)
    assert lines(cfg, alive[0]) == [*make(alive[0], 2026, 100), *make(alive[0], 2026, 101)]
    assert not any(c in p for p in fake.log for c in ("satcat", "tip", "cdm"))


def test_history_is_downloaded_once_and_merged(env):
    fake, cfg, con, _ = env
    n = next(int(r["NORAD_CAT_ID"]) for r in fake.cat if not r["DECAY"])
    gp(env)
    assert hist(env, n)
    got = lines(cfg, n)
    assert len(got) == 2 * 67 and got[:2] == list(make(n, 1960, 1)) and got[-2:] == list(make(n, 2026, 100))
    assert hist(env, n)
    assert len(asked(fake)) == 1


def test_history_batches_follow_catalogue(env):
    fake, cfg, con, _ = env
    spacetrack.collect(con, cfg, print)
    cfg.history_max_requests, cfg.history_satellites = 3, [8820]
    hist(env)
    hist(env)
    ids = [p.split("NORAD_CAT_ID/")[1].split("/")[0] for p in asked(fake)]
    assert ids == ["8820", "1", "2", "3", "4", "5"]
    assert con.execute("SELECT done, sets FROM history WHERE norad=3").fetchone()[:] == (1, 0)


def test_history_narrows_then_resumes(env):
    fake, cfg, con, _ = env
    fake.max_days, cfg.history_max_requests = 10000, 3
    assert hist(env, 7)
    assert con.execute("SELECT done FROM history WHERE norad=7").fetchone()[0] == 0
    for _ in range(3):
        hist(env, 7)
    assert con.execute("SELECT done FROM history WHERE norad=7").fetchone()[0] == 1
    assert len(lines(cfg, 7)) == 2 * 66
    served = [p.split("EPOCH/")[1].split("/")[0] for p in asked(fake)]
    assert len(served) == len(set(served))  # aucune période redemandée


def test_history_hourly_ceiling(env):
    fake, cfg, con, out = env
    for _ in range(history.MAX_PER_HOUR):
        db.log(con, "gp_history", True)
    assert hist(env, 7)
    assert asked(fake) == [] and "plafond" in out[-1]


def test_history_unexpected_answer_is_not_recorded(env):
    fake, cfg, con, out = env
    fake.gp_history = lambda path: "<html>maintenance</html>"
    assert not hist(env, 7)
    assert not con.execute("SELECT 1 FROM history").fetchone()


@pytest.mark.parametrize("text", ["You've violated your query rate limit"])
def test_history_stops_on_rate_limit(env, text):
    fake, cfg, con, _ = env
    fake.gp_history = lambda path: text
    assert not hist(env, 7, 8, 9)
    assert len(asked(fake)) == 1


def test_history_list(env):
    fake, cfg, con, out = env
    fake.max_days, cfg.history_max_requests = 10000, 3
    hist(env, 7)  # trop longue : reste partielle
    fake.max_days = 10 ** 6
    hist(env, 8)
    out.clear()
    history.show(con, cfg, out.append)
    assert "7 " in out[1] and "partiel" in out[1]
    assert "8 " in out[2] and "complet" in out[2] and " 66 " in out[2]
    assert out[-1] == "1 complets, 0 sans TLE, 1 partiels"


@pytest.mark.parametrize("only", [["gp"], tuple(spacetrack.STEPS)])  # services gp et daily
def test_daily_sets_extend_history(env, only):
    fake, cfg, con, out = env
    n = next(int(r["NORAD_CAT_ID"]) for r in fake.cat if not r["DECAY"])
    hist(env, n)
    before = lines(cfg, n)
    for fake.gp_day in (100, 101):
        age(con, 24)
        assert spacetrack.collect(con, cfg, out.append, only=only)
    assert lines(cfg, n) == [*before, *make(n, 2026, 100), *make(n, 2026, 101)]


def test_history_count(env, monkeypatch):
    fake, cfg, con, out = env
    fake.cat[2]["DECAY"] = "1958-04-14"  # le 3 est rentré : pas de TLE du jour non plus
    spacetrack.collect(con, cfg, out.append)
    monkeypatch.setattr(history, "SESSION", 2)  # reconnexion en cours de route
    cfg.history_max_requests = 1  # sans effet sur une demande chiffrée
    assert history.collect(con, cfg, out.append, count=5, pause=0)
    assert [r[0] for r in con.execute("SELECT norad FROM history WHERE done=1")] == [1, 2, 3, 4, 5, 6]
    assert len(asked(fake)) == 6  # le 3, sans TLE, ne compte pas dans les 5


@pytest.fixture
def clock(monkeypatch):
    """Horloge simulée : sleep avance le temps sans attendre."""
    import datetime as dt
    t = [dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)]
    monkeypatch.setattr(db, "now", lambda: t[0])
    monkeypatch.setattr(history.time, "time", lambda: t[0].timestamp())
    monkeypatch.setattr(history.time, "sleep", lambda s: t.__setitem__(0, t[0] + dt.timedelta(seconds=s)))
    return t


def test_history_respects_spacetrack_limits(env, clock):
    fake, cfg, con, out = env
    con.executemany("INSERT INTO objects(norad, first_seen) VALUES(?, '2026-01-01')",
                    [(i,) for i in range(1, 451)])
    times = []
    answer = fake.gp_history
    fake.gp_history = lambda path: times.append(clock[0].timestamp()) or answer(path)
    for _ in range(3):  # trois exécutions enchaînées : l'intervalle tient aussi entre elles
        assert history.collect(con, cfg, out.append, count=150)
    assert len(times) == 450
    assert min(b - a for a, b in zip(times, times[1:])) >= history.PAUSE
    assert max(sum(t <= u < t + 3600 for u in times) for t in times) <= 200
    assert max(sum(t <= u < t + 60 for u in times) for t in times) < 30


def test_history_waits_at_hourly_ceiling(env, clock):
    fake, cfg, con, out = env
    for _ in range(history.MAX_PER_HOUR):
        db.log(con, "gp_history", True)
    con.execute("INSERT INTO objects(norad, first_seen) VALUES(1, '2026-01-01')")
    con.commit()
    start = clock[0]
    assert history.collect(con, cfg, out.append, count=1)
    assert (clock[0] - start).total_seconds() >= 3600 and len(asked(fake)) == 1


def test_history_stops_after_repeated_failures(env):
    fake, cfg, con, out = env
    fake.gp_history = lambda path: "<html>maintenance</html>"
    assert not hist(env, 1, 2, 4, 5, 6)
    assert len(asked(fake)) == history.MAX_FAILURES


def test_history_runs_alone(env):
    fake, cfg, con, out = env
    with history.single(cfg):
        assert not hist(env, 7)
    assert asked(fake) == [] and "déjà en cours" in out[-1]


def test_history_objects_without_tle_are_not_failures(env):
    fake, cfg, con, out = env
    fake.gp_history = lambda path: ""
    assert hist(env, 1, 2, 3, 4, 5)  # plus que MAX_FAILURES
    assert con.execute("SELECT sum(done) FROM history").fetchone()[0] == 5
    assert list(cfg.tle_dir.iterdir()) == []
    assert hist(env, 1, 2, 3, 4, 5) and len(asked(fake)) == 5  # jamais redemandés
    history.show(con, cfg, out.append)
    assert out[-1] == "0 complets, 5 sans TLE, 0 partiels"
