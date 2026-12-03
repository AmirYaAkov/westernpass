"""Truck stops, rest areas, weigh stations / ports of entry and truck parking for the
11 western states, from OpenStreetMap (Overpass API). Writes places.json; run weekly
by .github/workflows/places.yml (OSM data, (c) OpenStreetMap contributors, ODbL).

    python3 tools/make_places.py
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATES = ["CA", "OR", "WA", "NV", "ID", "UT", "AZ", "MT", "WY", "CO", "NM"]
TRUCK_BRANDS = r"^(Love's|Love’s|Pilot|Flying J|Pilot Flying J|TA|TravelCenters of America|TA Express|Petro|Petro Stopping Center|Sapp Bros\.?|Town Pump|Bosselman|Little America|Road Ranger|AMBEST|Roady's|Kenly 95|Iowa 80)$"
SERVERS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
UA = "WesternPassReport/0.1 (weekly places refresh)"


def query(st):
    return f"""[out:json][timeout:240];
area["ISO3166-2"="US-{st}"]->.a;
(
  nwr["amenity"="fuel"]["hgv"~"^(yes|designated)$"](area.a);
  nwr["amenity"="fuel"]["brand"~"{TRUCK_BRANDS}"](area.a);
  nwr["highway"="rest_area"](area.a);
  nwr["amenity"="weighbridge"](area.a);
  nwr["highway"="weigh_station"](area.a);
  nwr["amenity"="parking"]["hgv"="designated"](area.a);
);
out center tags;"""


def fetch(st):
    body = urllib.parse.urlencode({"data": query(st)}).encode()
    last = None
    for attempt in range(4):
        for url in SERVERS:
            try:
                req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=300) as r:
                    return json.load(r)["elements"]
            except Exception as x:                             # noqa: BLE001
                last = x
                time.sleep(20 * (attempt + 1))
    raise RuntimeError(f"{st}: {last}")


def kind(t):
    if t.get("amenity") == "weighbridge" or t.get("highway") == "weigh_station":
        return "weigh"
    if t.get("highway") == "rest_area":
        return "rest"
    if t.get("amenity") == "fuel":
        return "truckstop"
    return "parking"


STATE_SCALE = re.compile(r"weigh|inspection|port of entry|\bPOE\b|platform scale|scale house|CHP|ODOT|WSDOT|WSP|state patrol|DOT\b|department of transportation|highway patrol|MCS|MDT", re.I)
CAT = re.compile(r"\bCAT\b|certified automated truck|public scale", re.I)


def classify_scale(t):
    """'weigh' (a state weigh station / port of entry), 'cat' (a CAT or public scale), or None (private: landfill, grain)."""
    text = " ".join(t.get(k, "") for k in ("name", "operator", "brand", "description"))
    if t.get("highway") == "weigh_station" or STATE_SCALE.search(text):
        return "weigh"
    if CAT.search(text):
        return "cat"
    if not t.get("name") and not t.get("operator"):
        return "maybe"                                    # unnamed: decided in tidy() by where it is
    return None


def km(a, b):
    import math
    dy = (a[0] - b[0]) * 111.2
    dx = (a[1] - b[1]) * 111.2 * math.cos(math.radians(a[0]))
    return (dx * dx + dy * dy) ** 0.5


def tidy(out):
    """One dot per place: merge pieces of the same weigh station / rest area / truck stop that OSM maps
    as several objects, and put CAT scales on the truck stop they belong to."""
    stops0 = [p for p in out if p["k"] == "truckstop"]
    for p in out:                                         # unnamed scale: at a truck stop = its scale, else a weigh station
        if p["k"] == "maybe":
            at_stop = any(km((p["la"], p["lo"]), (q["la"], q["lo"])) < 0.4 for q in stops0)
            p["k"], p["n"] = ("cat", "Truck scale") if at_stop else ("weigh", "Weigh station")
    cats = [p for p in out if p["k"] == "cat"]
    keep = []
    for k, r in (("weigh", 0.8), ("rest", 0.3), ("truckstop", 0.2), ("parking", 0.2)):
        group = sorted((p for p in out if p["k"] == k), key=lambda p: (p["n"] in ("Weigh station", "Rest area", "Truck stop", "Truck parking"), p["n"]))
        for p in group:                                   # named ones first, so they win the merge
            if any(q["k"] == k and km((p["la"], p["lo"]), (q["la"], q["lo"])) < r for q in keep):
                continue
            keep.append(p)
    stops = [p for p in keep if p["k"] == "truckstop"]
    for c in cats:
        near = min(stops, key=lambda p: km((p["la"], p["lo"]), (c["la"], c["lo"])), default=None)
        if near and km((near["la"], near["lo"]), (c["la"], c["lo"])) < 0.5:
            near["cat"] = True
    return keep


def num(s):
    m = re.match(r"\s*(\d+)", s or "")
    return int(m.group(1)) if m else None


def main():
    out, seen, failed = [], set(), []
    try:                                              # a state that fails keeps last week's places
        old = json.load(open(os.path.join(HERE, "places.json")))
    except (OSError, ValueError):
        old = []
    cache = os.path.join(HERE, ".places-cache")
    os.makedirs(cache, exist_ok=True)
    for st in STATES:
        cf = os.path.join(cache, st + ".json")
        if os.path.exists(cf) and time.time() - os.path.getmtime(cf) < 6 * 3600:
            els = json.load(open(cf))
        else:
            try:
                els = fetch(st)
            except Exception as x:                        # noqa: BLE001
                print(st, "FAILED:", x, flush=True)
                failed.append(st)
                out += [p for p in old if p["s"] == st]
                continue
            json.dump(els, open(cf, "w"))
        n = 0
        for e in els:
            t = e.get("tags", {})
            lat = e.get("lat") or (e.get("center") or {}).get("lat")
            lon = e.get("lon") or (e.get("center") or {}).get("lon")
            if lat is None or (e["type"], e["id"]) in seen:
                continue
            seen.add((e["type"], e["id"]))
            k = kind(t)
            if k == "weigh":
                k = classify_scale(t)
                if k is None:
                    continue
            if k == "parking" and t.get("access") in ("private", "no"):
                continue
            name = t.get("name") or t.get("brand") or {"weigh": "Weigh station", "rest": "Rest area",
                                                        "truckstop": "Truck stop", "parking": "Truck parking", "cat": "CAT scale", "maybe": "Scale"}[k]
            if k == "weigh" and name == "Weigh station" and re.search(r"port of entry", t.get("description", ""), re.I):
                name = "Port of entry"
            out.append({"k": k, "s": st, "n": name[:80], "b": t.get("brand", "")[:40],
                        "la": round(lat, 5), "lo": round(lon, 5),
                        "cap": num(t.get("capacity:hgv")) or (num(t.get("capacity")) if k == "parking" else None),
                        "sh": t.get("shower") in ("yes", "hot") or None,
                        "ref": (t.get("addr:street") or t.get("ref") or "")[:60],
                        "osm": f"{e['type'][0]}{e['id']}"})
            n += 1
        print(st, n, flush=True)
        time.sleep(5)
    fresh = [p for p in out if p["s"] not in failed]
    out = tidy(fresh) + [p for p in out if p["s"] in failed]
    out = [{k: v for k, v in p.items() if v not in (None, "")} for p in out]
    json.dump(out, open(os.path.join(HERE, "places.json"), "w"), separators=(",", ":"))
    if failed:
        print("kept last week's places for:", ", ".join(failed))
    print("places:", len(out), {k: sum(1 for p in out if p["k"] == k) for k in ("truckstop", "rest", "weigh", "parking")})


if __name__ == "__main__":
    sys.exit(main())
