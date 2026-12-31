"""Faux serveurs Space-Track et DISCOS : données inventées, pour les essais uniquement."""
import json
import random
import re
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, unquote, urlparse

NOW = datetime.now(timezone.utc)
d = lambda n: (NOW + timedelta(days=n)).strftime("%Y-%m-%d")
ts = lambda n: (NOW + timedelta(days=n)).strftime("%Y-%m-%d %H:%M:%S")


def catalogue(n=3000, seed=1):
    R, out = random.Random(seed), []
    for i in range(1, n + 1):
        t = R.choices(["PAYLOAD", "ROCKET BODY", "DEBRIS", "UNKNOWN"], [50, 8, 40, 2])[0]
        reg = R.choices(["leo", "geo", "meo", "heo"], [86, 6, 3, 5])[0]
        a = {"leo": R.choice([R.gauss(550, 30), R.gauss(800, 90), R.gauss(1200, 120)]),
             "geo": 35786 + R.uniform(-60, 60), "meo": R.gauss(20200, 500), "heo": R.uniform(5000, 39000)}[reg]
        p = R.uniform(250, 1500) if reg == "heo" else max(200, a - R.uniform(0, 20))
        year = min(NOW.year, int(1960 + (NOW.year - 1960) * R.random() ** .4))
        gone = R.random() < .15
        out.append({
            "NORAD_CAT_ID": str(i), "SATNAME": f"SIMULE-{i}", "INTLDES": f"{year}-{i % 999:03d}A",
            "OBJECT_TYPE": t, "COUNTRY": R.choices(["US", "CIS", "PRC", "FR", "JPN", "IND", "ESA"], [50, 18, 15, 5, 4, 4, 4])[0],
            "LAUNCH": f"{year}-01-05" if i % 40 else d(-R.randint(1, 25)), "SITE": "XXX",
            "DECAY": d(-R.randint(1, 60)) if gone else None, "PERIOD": "95.0", "INCLINATION": "53.0",
            "APOGEE": str(round(a)), "PERIGEE": str(round(p)), "RCS_SIZE": "LARGE",
            "RCSVALUE": "0", "COMMENT": None, "COMMENTCODE": "4", "LAUNCH_YEAR": str(year),
            "LAUNCH_NUM": str(i % 999), "LAUNCH_PIECE": "A", "FILE": "9000", "CURRENT": "Y"})
    return out


def tle(norad, year, day):
    """TLE inventé, au bon format (sans somme de contrôle exacte)."""
    return (f"1 {norad:05d}U 98067A   {year % 100:02d}{day:012.8f}  .00000000  00000-0  00000-0 0  9990",
            f"2 {norad:05d}  53.0000 000.0000 0001000 000.0000 000.0000 15.00000000000010")


class Fake:
    """État modifiable par les tests ; `log` garde les chemins demandés."""

    def __init__(self, filter_ok=True):
        self.cat, self.log, self.filter_ok = catalogue(), [], filter_ok
        self.broken, self.throttle = set(), 0
        self.events = 150  # fragmentations
        self.gp_day, self.max_days = 100, 10 ** 6  # jour des TLE courants ; période maximale servie
        fake = self

        class H(BaseHTTPRequestHandler):
            log_message = lambda *a: None

            def send(self, body, code=200, **h):
                b = json.dumps(body).encode()
                self.send_response(code)
                for k, v in h.items():
                    self.send_header(k.replace("_", "-"), v)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def send_text(self, text):
                self.send_response(200 if text else 204)  # comme Space-Track
                self.end_headers()
                self.wfile.write(text.encode())

            def do_POST(self):
                q = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                self.send("" if q["password"] == ["bon"] else {"Login": "Failed"})

            def do_GET(self):
                u = urlparse(self.path)
                fake.log.append(unquote(u.path))
                if u.path == "/api/fragmentations":
                    if "fragmentations" in fake.broken:
                        return self.send({}, 500)
                    return self.send(fake.fragmentations(parse_qs(u.query)))
                if u.path.startswith("/api/objects"):
                    return self.discos(parse_qs(u.query))
                m = re.search("/class/([a-z_]+)/", u.path)
                if not m:
                    return self.send("")
                c = m[1]
                if c == "gp_history":
                    return self.send_text(fake.gp_history(unquote(u.path)))
                if c in fake.broken:
                    return self.send([{"error": "panne"}], 500)
                self.send(getattr(fake, c)())

            def discos(self, q):
                if self.headers["Authorization"] != "Bearer jeton":
                    return self.send({"errors": []}, 401)
                if fake.throttle:
                    fake.throttle -= 1
                    return self.send({}, 429, Retry_After="0")
                ids, page = [int(r["NORAD_CAT_ID"]) for r in fake.cat], int(q.get("page[number]", ["1"])[0])
                if "filter" in q:
                    if not fake.filter_ok:
                        return self.send({"errors": []}, 400)
                    want = {int(x) for x in re.findall(r"\d+", q["filter"][0])}
                    ids = [i for i in ids if i in want and i % 10]  # 1 sur 10 inconnu de DISCOS
                sel = ids[(page - 1) * 100:page * 100]
                self.send({"data": [{"id": str(10 ** 5 + i), "type": "object", "attributes": {
                    "satno": i, "objectClass": "Payload", "mass": 50.0 + i, "shape": "Box", "xSectAvg": 2.0,
                    "name": f"DISCOS-{i}", "span": 4.5, "mission": "Civil", "active": True, "cataloguedFragments": 3}}
                    for i in sel], "meta": {"pagination": {"totalPages": -(-len(ids) // 100)}}})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        Thread(target=self.srv.serve_forever, daemon=True).start()

    def satcat(self):
        return self.cat

    def gp(self):
        return [{"NORAD_CAT_ID": r["NORAD_CAT_ID"], "PERIOD": "95", "INCLINATION": r["INCLINATION"],
                 "APOAPSIS": r["APOGEE"], "PERIAPSIS": r["PERIGEE"], "EPOCH": d(-1) + "T00:00:00",
                 **dict(zip(("TLE_LINE1", "TLE_LINE2"), tle(int(r["NORAD_CAT_ID"]), 2026, self.gp_day)))}
                for r in self.cat if not r["DECAY"]]

    def fragmentations(self, q):
        """Même structure que la réponse réelle ; l'événement k concerne les objets k et k + 1."""
        page, ids = int(q["page[number]"][0]), range(1, self.events + 1)
        sel = ids[(page - 1) * 100:page * 100]
        return {
            "data": [{"type": "fragmentation", "id": str(k), "attributes": {
                "epoch": "1979-12-15", "comment": None, "latitude": "72.5", "longitude": None,
                "altitude": 789, "eventType": "Unknown"}, "relationships": {"objects": {
                    "data": [{"type": "object", "id": str(10 ** 5 + n)} for n in (k, k + 1)]}}} for k in sel],
            "included": [{"type": "object", "id": str(10 ** 5 + n), "attributes": {
                "satno": n, "name": f"DISCOS-{n}"}} for n in {n for k in sel for n in (k, k + 1)}],
            "meta": {"pagination": {"totalPages": -(-self.events // 100)}}}

    def gp_history(self, path):
        """Un TLE par an de 1960 à 2025, au 1er janvier ; le satellite 3 n'en a aucun."""
        m = re.search(r"NORAD_CAT_ID/(\d+)/EPOCH/([\d-]{10})--([\d-]{10})/.*format/tle$", path)
        a, b = (datetime.fromisoformat(x) for x in m.groups()[1:])
        if (b - a).days > self.max_days:
            return "# ERROR: query timeout"
        if m[1] == "3":
            return ""
        return "".join("\r\n".join(tle(int(m[1]), y, 1)) + "\r\n" for y in range(1960, 2026)
                       if a <= datetime(y, 1, 1) <= b)

    def tip(self):
        return [{"NORAD_CAT_ID": str(i), "MSG_EPOCH": ts(-.1), "DECAY_EPOCH": ts(i / 2), "WINDOW": str(60 * i),
                 "LAT": "1", "LON": "2"} for i in range(1, 7)]

    def cdm_public(self):
        return [{"CDM_ID": str(k), "CREATED": ts(-1 + k / 100), "TCA": ts(1 + (k % 15) / 5).replace(" ", "T") + ".000000",
                 "MIN_RNG": str(50 + 37 * k), "PC": str(10 ** -(3 + (k % 15) / 4)), "SAT_1_ID": str(k % 15 + 1),
                 "SAT_1_NAME": f"SIMULE-{k % 15 + 1}", "SAT1_OBJECT_TYPE": "PAYLOAD", "SAT_2_ID": str(k % 15 + 100),
                 "SAT_2_NAME": "</script><b>X" if k == 0 else f"SIMULE-{k % 15 + 100}",
                 "SAT2_OBJECT_TYPE": "DEBRIS"} for k in range(30)]
