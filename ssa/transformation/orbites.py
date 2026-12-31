"""Régimes orbitaux, statut des objets et densité spatiale."""
import math

RT = 6378.137  # rayon équatorial de la Terre, km
REGIMES = ["LEO", "MEO", "GTO", "GEO", "Autres orbites", "Orbite non publiée"]
GROUPES = ["Satellites actifs", "Satellites inactifs et étages", "Débris et non identifiés"]


def regime(apogee, perigee, inclinaison=0):
    if apogee is None or perigee is None:
        return "Orbite non publiée"
    if apogee <= 2000:
        return "LEO"
    if perigee >= 35286 and apogee <= 36286:
        return "GEO"
    if perigee >= 2000 and apogee < 35286:
        return "MEO"
    # au-delà de 55°, une orbite de cette forme est de type Molnia, pas un transfert vers GEO
    if perigee < 2000 and 32000 <= apogee <= 40000 and (inclinaison or 0) <= 55:
        return "GTO"
    return "Autres orbites"


def groupe(type_, actif):
    """Indice dans GROUPES. Est actif un objet que DISCOS dit actif et qui n'est ni étage ni débris."""
    if type_ in ("PAYLOAD", "UNKNOWN") and actif == 1:
        return 0
    return 1 if type_ in ("PAYLOAD", "ROCKET BODY") else 2


def part_sous(r, a, e):
    """Part du temps passée à moins de `r` du centre de la Terre (équation de Kepler)."""
    if r >= a * (1 + e):
        return 1.0
    if r <= a * (1 - e):
        return 0.0
    x = math.acos(max(-1.0, min(1.0, (1 - r / a) / e)))  # borné : arrondis
    return (x - e * math.sin(x)) / math.pi


def densite(orbites, bas, haut, pas):
    """Objets par milliard de km³, par tranche d'altitude et par groupe.

    Chaque orbite (périgée, apogée, groupe) compte dans chaque tranche au prorata du temps
    qu'elle y passe : un objet en orbite elliptique est réparti entre toutes celles qu'il traverse.
    """
    n = (haut - bas) // pas
    total = [[0.0] * len(GROUPES) for _ in range(n)]
    for perigee, apogee, g in orbites:
        a, e = RT + (apogee + perigee) / 2, (apogee - perigee) / (2 * RT + apogee + perigee)
        i = max(0, int((perigee - bas) // pas))
        if apogee < bas or i >= n:
            continue
        avant = part_sous(RT + bas + i * pas, a, e)
        while i < n and avant < 1:
            apres = part_sous(RT + bas + (i + 1) * pas, a, e)
            total[i][g] += apres - avant
            avant, i = apres, i + 1
    sortie = []
    for i, valeurs in enumerate(total):
        r = RT + bas + i * pas
        volume = 4 / 3 * math.pi * ((r + pas) ** 3 - r ** 3) / 1e9
        sortie.append({"alt": bas + i * pas, **{f"g{g}": round(v / volume, 5) for g, v in enumerate(valeurs)}})
    return sortie
