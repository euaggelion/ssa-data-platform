import math

import pytest

from ssa import db
from ssa.transformation import report
from ssa.transformation.orbites import RT, densite, groupe, part_sous, regime
from test_platform import env, run  # noqa: F401


@pytest.mark.parametrize("apogee, perigee, inc, attendu", [
    (550, 540, 53, "LEO"), (20200, 20150, 55, "MEO"), (35790, 35780, 0, "GEO"), (35700, 250, 7, "GTO"),
    (39700, 600, 63.4, "Autres orbites"), (120000, 300, 28, "Autres orbites"), (None, None, None, "Orbite non publiée")])
def test_regime(apogee, perigee, inc, attendu):
    assert regime(apogee, perigee, inc) == attendu


def test_groupe():
    assert [groupe("PAYLOAD", 1), groupe("UNKNOWN", 1)] == [0, 0]
    assert [groupe("PAYLOAD", 0), groupe("PAYLOAD", None), groupe("ROCKET BODY", 1)] == [1, 1, 1]
    assert [groupe("DEBRIS", 1), groupe("UNKNOWN", None)] == [2, 2]


def test_densite_conserve_les_objets():
    volume = lambda alt, pas: 4 / 3 * math.pi * ((RT + alt + pas) ** 3 - (RT + alt) ** 3) / 1e9
    orbites = [(550, 550, 0), (500, 1500, 1), (799.9999, 800.0001, 2), (300, 5000, 2)]
    d = densite(orbites, 200, 6000, 20)
    total = [sum(r[f"g{g}"] * volume(r["alt"], 20) for r in d) for g in range(3)]
    assert total == pytest.approx([1, 1, 2], abs=.01)
    assert next(r for r in d if r["g0"])["alt"] == 540
    haut, bas = (next(r["g1"] for r in d if r["alt"] == a) for a in (1480, 1000))
    assert haut > bas  # un objet passe plus de temps près de son apogée
    assert part_sous(RT + 1000, RT + 1000, .05) < .5


def test_page_data(env):
    fake, cfg, con, _ = env
    run(env)
    for i in range(60):  # pays rare, dont les objets sont loin derrière les derniers numéros
        con.execute("UPDATE objects SET country='RARE' WHERE norad=?", (i + 1,))
    d = report.situation(con)
    assert d["catalogued"] == 3000
    assert sum(s["actifs"] + s["inactifs"] for s in d["states"]) == d["total"] == len(d["points"]["id"])
    nums = [r[0] for r in d["catalogue"]]
    assert nums == sorted(nums, reverse=True) and nums[:200] == list(range(3000, 2800, -1))
    assert [r[0] for r in d["catalogue"] if r[4] == "RARE"] == list(range(60, 10, -1))
    days = [r["day"] for r in d["latest_launches"]]
    assert len(days) == 20 and days == sorted(days, reverse=True)
    today = db.iso(db.now())
    assert d["reentry_forecast"] and all(r["decay_epoch"].replace(" ", "T") > today[:19] for r in d["reentry_forecast"])
    gone = {int(r["NORAD_CAT_ID"]) for r in fake.cat if r["DECAY"]}
    assert not gone & {r["norad"] for r in d["reentry_forecast"]}
