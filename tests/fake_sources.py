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
            "APOGEE": str(round(a)), "PERIGEE": str(round(p)), "RCS_SIZE": "LARGE"})
    return out


class Fake:
    """État modifiable par les tests ; `log` garde les chemins demandés."""

    def __init__(self, filter_ok=True):
        self.cat, self.log, self.filter_ok = catalogue(), [], filter_ok
        self.broken, self.throttle = set(), 0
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

            def do_POST(self):
                q = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                self.send("" if q["password"] == ["bon"] else {"Login": "Failed"})

            def do_GET(self):
                u = urlparse(self.path)
                fake.log.append(unquote(u.path))
                if u.path.startswith("/api/objects"):
                    return self.discos(parse_qs(u.query))
                m = re.search("/class/([a-z_]+)/", u.path)
                if not m:
                    return self.send("")
                c = m[1]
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
                    "satno": i, "objectClass": "Payload", "mass": 50.0 + i, "shape": "Box", "xSectAvg": 2.0}}
                    for i in sel], "meta": {"pagination": {"totalPages": -(-len(ids) // 100)}}})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        Thread(target=self.srv.serve_forever, daemon=True).start()

    def satcat(self):
        return self.cat

    def gp(self):
        return [{"NORAD_CAT_ID": r["NORAD_CAT_ID"], "PERIOD": "95", "INCLINATION": r["INCLINATION"],
                 "APOAPSIS": r["APOGEE"], "PERIAPSIS": r["PERIGEE"], "EPOCH": d(-1) + "T00:00:00"}
                for r in self.cat if not r["DECAY"]]

    def tip(self):
        return [{"NORAD_CAT_ID": str(i), "MSG_EPOCH": ts(-.1), "DECAY_EPOCH": ts(i / 2), "WINDOW": str(60 * i),
                 "LAT": "1", "LON": "2"} for i in range(1, 7)]

    def cdm_public(self):
        return [{"CDM_ID": str(k), "CREATED": ts(-1 + k / 100), "TCA": ts(1 + (k % 15) / 5).replace(" ", "T") + ".000000",
                 "MIN_RNG": str(50 + 37 * k), "PC": str(10 ** -(3 + (k % 15) / 4)), "SAT_1_ID": str(k % 15 + 1),
                 "SAT_1_NAME": f"SIMULE-{k % 15 + 1}", "SAT1_OBJECT_TYPE": "PAYLOAD", "SAT_2_ID": str(k % 15 + 100),
                 "SAT_2_NAME": "</script><b>X" if k == 0 else f"SIMULE-{k % 15 + 100}",
                 "SAT2_OBJECT_TYPE": "DEBRIS"} for k in range(30)]
