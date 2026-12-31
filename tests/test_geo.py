from datetime import timedelta

import pytest

from ssa import db, tle
from ssa.transformation import geo, report
from test_platform import env, run  # noqa: F401


def geo_tle(norad, at, longitude, inclination=0.05, motion=1.00271):
    """TLE quasi circulaire dont la longitude moyenne vaut `longitude` à la date `at`."""
    day = at.timetuple().tm_yday + (at.hour * 3600 + at.minute * 60 + at.second) / 86400
    sidereal = 280.46061837 + geo.ROTATION * ((at - geo.J2000) / timedelta(days=1))
    return (f"1 {norad:05d}U 98067A   {at.year % 100:02d}{day:012.8f}  .00000000  00000-0  00000-0 0  9990",
            f"2 {norad:05d} {inclination:8.4f} 100.0000 0002000 050.0000 "
            f"{(longitude + sidereal - 150) % 360:8.4f} {motion:11.8f}000010")


@pytest.mark.parametrize("longitude", [19.2, -75.2, 179.99, -179.99])
def test_elements(longitude):
    at = db.now().replace(microsecond=0)
    pair = tle.clean(*geo_tle(5, at, longitude))
    when, lon, inc, drift = geo.elements(pair)
    assert abs((when - at).total_seconds()) < 1
    assert abs(geo.wrap(lon - longitude)) < .01 and inc == .05
    assert abs(drift) < .01  # mouvement moyen typique d'un satellite à poste
    assert geo.elements(tle.clean(*geo_tle(5, at, 0, motion=1.01271)))[3] == pytest.approx(3.6, abs=.02)


def test_update(env):
    fake, cfg, con, _ = env
    run(env)
    geos = [r[0] for r in con.execute(
        "SELECT norad FROM objects WHERE decay IS NULL AND perigee>=35286 AND apogee<=36286 ORDER BY norad")]
    now = db.now().replace(microsecond=0)
    for f in cfg.tle_dir.iterdir():
        f.unlink()
    tle.add(cfg.tle_dir, geos[0], [tle.clean(*geo_tle(geos[0], now - timedelta(days=2), 179, motion=1.01271))])
    tle.add(cfg.tle_dir, geos[1], [tle.clean(*geo_tle(geos[1], now - timedelta(days=40), 10))])  # trop ancien
    leo = con.execute("SELECT norad FROM objects WHERE decay IS NULL AND apogee<2000").fetchone()[0]
    tle.add(cfg.tle_dir, leo, [tle.clean(*geo_tle(leo, now, 10))])
    assert geo.update(con, cfg) == (1, len(geos) - 1)
    row = con.execute("SELECT * FROM geo").fetchone()
    assert row["norad"] == geos[0] and row["longitude"] == pytest.approx(-173.8, abs=.1)  # 179 + 2 × 3,6
    d = report.situation(con)
    assert [r[0] for r in d["geo"]] == [geos[0]] and d["geo_missing"] == len(geos) - 1
    con.execute("UPDATE objects SET decay='2026-01-01' WHERE norad=?", (geos[0],))
    assert geo.update(con, cfg)[0] == 0  # un objet sorti de GEO quitte la table


def test_last_survives_truncated_file(tmp_path):
    a, b = (tle.clean(*geo_tle(5, db.now() - timedelta(days=n), 10)) for n in (2, 1))
    tle.add(tmp_path, 5, [a, b])
    f = tmp_path / "gp_5.txt"
    assert tle.last(tmp_path, 5) == b and tle.last(tmp_path, 6) is None
    f.write_bytes(f.read_bytes()[:-30])
    assert tle.last(tmp_path, 5) == a
