"""Archive TLE : un fichier gp_<NORAD>.txt par satellite, trié par époque, sans doublon.

Chaque TLE occupe exactement 140 octets (deux lignes de 69 caractères et leurs fins de
ligne). La fin du fichier suffit donc pour savoir si un TLE est nouveau, et une écriture
interrompue se voit à la taille : le fichier est alors réparé à l'ajout suivant.
"""
SIZE = 140


def clean(line1, line2):
    """Renvoie la paire normalisée, ou None si ce n'est pas un TLE."""
    a, b = (line1 or "").rstrip(), (line2 or "").rstrip()
    if not (a.startswith("1 ") and b.startswith("2 ") and a[2:7] == b[2:7]
            and a.isascii() and b.isascii() and 68 <= len(a) <= 69 and 68 <= len(b) <= 69):
        return None
    try:
        epoch((a, b))
    except ValueError:
        return None
    return a.ljust(69), b.ljust(69)  # somme de contrôle parfois absente des anciens TLE


def epoch(pair):
    year = int(pair[0][18:20])
    return (1900 if year >= 57 else 2000) + year, float(pair[0][20:32])


def parse(text):
    """Renvoie les TLE valides et le nombre de lignes non reconnues."""
    lines = [x for x in text.splitlines() if x.strip()]
    pairs, bad, i = [], 0, 0
    while i < len(lines):
        pair = clean(lines[i], lines[i + 1]) if i + 1 < len(lines) else None
        if pair:
            pairs.append(pair)
        else:
            bad += 1
        i += 2 if pair else 1
    return pairs, bad


def path(folder, norad):
    return folder / f"gp_{int(norad)}.txt"


def last(folder, norad):
    """Dernier TLE du fichier, ou None."""
    p = path(folder, norad)
    if not p.exists():
        return None
    with open(p, "rb") as f:
        size = f.seek(0, 2)
        f.seek(max(0, size - 3 * SIZE))  # marge : la fin peut être tronquée
        pairs, _ = parse(f.read().decode("ascii", "replace"))
    return pairs[-1] if pairs else None


def add(folder, norad, pairs):
    """Ajoute les TLE absents du fichier et renvoie leur nombre."""
    new = sorted(set(pairs), key=lambda p: (epoch(p), p))
    if not new:
        return 0
    p = path(folder, norad)
    size = p.stat().st_size if p.exists() else 0
    if size and size % SIZE == 0:
        with open(p, "rb+") as f:
            f.seek(-SIZE, 2)
            tail, _ = parse(f.read().decode("ascii", "replace"))
            if tail and new == tail:
                return 0
            if tail and epoch(new[0]) > epoch(tail[0]):  # cas courant : simple ajout à la fin
                f.write(_text(new))
                return len(new)
    old = set(parse(p.read_text("ascii", "replace"))[0]) if size else set()
    merged = old | set(new)
    if len(merged) > len(old) or size != SIZE * len(old):
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(_text(sorted(merged, key=lambda q: (epoch(q), q))))
        tmp.replace(p)
    return len(merged) - len(old)


def _text(pairs):
    return "".join(f"{a}\n{b}\n" for a, b in pairs).encode("ascii")
