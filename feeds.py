"""Readers for the public road and weather feeds. Each reader returns a list of
events, all in one shape:

    {id, state, kind, major, road, text, lat, lon, source}

kind is one of: closure, lanes, chains, crash, incident, restriction, roadwork, conditions,
facility (a rest area or weigh station closed: not a road closure).
A feed that fails raises; build.py records it and carries on with the rest.
Standard library only, so the GitHub Actions job needs no installs.
"""
import datetime as dt
import gzip
import html
import json
import os
import re
import urllib.parse
import urllib.request

UA = os.environ.get("ROADSITE_UA", "WesternPassReport/0.1 (road conditions for truck drivers)")
TIMEOUT = 45


def get(url, raw=False, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip", **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        body = r.read()
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    text = body.decode("utf-8-sig", "replace")
    return text if raw else json.loads(text)


def plain(s):
    """HTML fragment -> one line of text."""
    s = re.sub(r"<script.*?</script>|<style.*?</style>", " ", s or "", flags=re.S)
    s = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()
    return re.sub(r"\s+([.,;:])", r"\1", s)


ROAD = re.compile(r"\b(I|IH|US|SR|CA|OR|WA|NV|UT|ID|CO|AZ|MT|WY|NM)[- ]?(\d{1,3})\b", re.I)


def road_of(*texts):
    """'I-80', 'US-50', 'SR-20'... from free text; '' if none."""
    for t in texts:
        m = ROAD.search(t or "")
        if m:
            p = m.group(1).upper()
            p = "I" if p in ("I", "IH") else "US" if p == "US" else "SR"
            return f"{p}-{int(m.group(2))}"
    return ""


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def ev(**kw):
    kw.setdefault("road", "")
    kw.setdefault("major", kw.get("kind") in ("closure", "chains", "crash", "restriction"))
    kw["text"] = (kw.get("text") or "").strip()[:300]
    return kw


# ---------- California: Caltrans chain controls and lane closures, CHP incidents ----------

CT_DISTRICTS = range(1, 13)
CT_NO_CHAINS = (4, 5, 12)


def caltrans():
    out, now = [], dt.datetime.now(dt.timezone.utc).timestamp()
    for d in CT_DISTRICTS:
        D = f"{d:02d}"
        if d not in CT_NO_CHAINS:
            for r in get(f"https://cwwp2.dot.ca.gov/data/d{d}/cc/ccStatusD{D}.json")["data"]:
                c, s = r["cc"], r["cc"]["statusData"]
                st = s["status"].strip().upper()
                if c.get("inService") != "true" or st not in ("R-1", "R-2", "R-3", "TS", "ROAD CLOSED"):
                    continue                 # R-0 is no control; other values are data errors
                loc = c["location"]
                out.append(ev(id="cc:" + c["index"], state="CA", kind="closure" if st == "ROAD CLOSED" else "chains",
                              road=road_of(loc["route"]),
                              lat=num(loc["latitude"]), lon=num(loc["longitude"]), source="Caltrans",
                              level=st, text=(f"Closed at {loc['locationName']}" if st == "ROAD CLOSED" else
                                              f"{'Truck screening for chains' if st == 'TS' else st + ' chain control'} at "
                                              f"{loc['locationName']}" + ("" if st == "TS" else f": {s['statusDescription']}"))))
        for r in get(f"https://cwwp2.dot.ca.gov/data/d{d}/lcs/lcsStatusD{D}.json")["data"]:
            c, b = r["lcs"]["closure"], r["lcs"]["location"]["begin"]
            t = c["closureTimestamp"]
            try:
                start = int(t["closureStartEpoch"])
                end = 2 ** 40 if t.get("isClosureEndIndefinite") == "true" else int(t["closureEndEpoch"] or 0)
            except ValueError:
                continue
            if not (start <= now <= end):
                continue
            full = c["typeOfClosure"] == "Full"
            if c["facility"] == "Rest Area":
                if full:                     # not a road closure: build.py marks the rest area itself closed
                    out.append(ev(id="lcs:" + r["lcs"]["index"], state="CA", kind="facility", major=False,
                                  road=road_of(b["beginRoute"]), lat=num(b["beginLatitude"]), lon=num(b["beginLongitude"]),
                                  source="Caltrans", text=f"Rest area near {b['beginNearbyPlace']} closed ({c['typeOfWork'].lower()})"))
                continue
            if c["facility"] == "Conventional Hwy" and not full:
                continue                     # two-lane highways: full closures only
            if c["facility"] not in ("Mainline", "Conventional Hwy"):
                continue
            road = road_of(b["beginRoute"])
            if not full and not re.search(r"\d", c.get("lanesClosed") or ""):
                continue                     # shoulder-only work does not slow a truck
            if full is False and not road.startswith(("I-", "US-")):
                continue                     # lane work on state routes: too much noise for this page
            out.append(ev(id="lcs:" + r["lcs"]["index"], state="CA", kind="closure" if full else "lanes",
                          major=full, road=road, lat=num(b["beginLatitude"]), lon=num(b["beginLongitude"]),
                          source="Caltrans",
                          text=f"{r['lcs']['location']['travelFlowDirection']}bound near {b['beginNearbyPlace']}: "
                               f"{'full closure' if full else 'lanes ' + c['lanesClosed'] + ' closed'} "
                               f"({c['typeOfWork'].lower()})"))
    return out


CHP_WORTH = re.compile(r"collision|hazard|closure|sig ?alert|fire|spill|disabled.*(lane|truck)|wrong.?way", re.I)


def chp():
    out = []
    xml = get("https://media.chp.ca.gov/sa_xml/sa.xml", raw=True)
    for lid, body in re.findall(r"<Log ID ?= ?\"([^\"]+)\">(.*?)</Log>", xml, re.S):
        f = {k: v.strip().strip('"') for k, v in re.findall(r"<(\w+)>([^<]*)</\1>", body)}
        kind = f.get("LogType", "")
        m = re.fullmatch(r"(\d+):(\d+)", f.get("LATLON", ""))
        if not m or not CHP_WORTH.search(kind):
            continue
        what = re.sub(r"^\d+-", "", kind).split("-")[0].strip()
        loc = f.get("Location", "")
        out.append(ev(id="chp:" + lid, state="CA", kind="crash" if "ollision" in kind else "incident",
                      major=True, road=road_of(loc), lat=int(m.group(1)) / 1e6, lon=-int(m.group(2)) / 1e6,
                      source="CHP", text=f"{what} at {loc}"))
    return out


# ---------- Oregon: TripCheck incidents ----------

def oregon():
    out = []
    d = get("https://www.tripcheck.com/Scripts/map/data/INCD.js")
    for f in d["features"]:
        a = f["attributes"]
        cat, sub = a.get("odotCategoryDescript") or "", a.get("eventSubTypeName") or ""
        sev = a.get("odotSeverityID") or 0
        if a.get("startLatitude") is None:
            continue
        closed = "clos" in (sub + cat).lower() and "lane" not in (sub + cat).lower()
        kind = ("closure" if closed else "crash" if "crash" in sub.lower() else
                "restriction" if "restrict" in (sub + cat).lower() or "chain" in (sub + cat).lower() else
                "roadwork" if "construction" in cat.lower() or "maint" in cat.lower() else "incident")
        if "chain" in (sub + (a.get("comments") or "")).lower():
            kind = "chains"
        out.append(ev(id=f"OR:{a['incidentId']}", state="OR", kind=kind, major=closed or sev >= 3 or kind == "chains",
                      road=road_of(a.get("route")), lat=a["startLatitude"], lon=a["startLongitude"],
                      source="ODOT TripCheck",
                      text=f"{sub or cat} at {a.get('locationName') or a.get('beginMarker') or ''}. "
                           f"{plain(a.get('comments'))}".strip(" .")))
    return out


# ---------- Washington: WSDOT mountain passes ----------

def wsdot_pass(pid):
    d = get(f"https://wsdot.com/Travel/Real-time/Service/api/MountainPass/Details/{pid}")
    c = d.get("condition") or {}
    rs = [r for r in (c.get("restrictionOne"), c.get("restrictionTwo")) if r and r.get("publicPage")]
    return {"weather": plain(c.get("weather")), "road": plain(c.get("roadCondition")),
            "restrictions": [f"{r['travelDirectionName']}: {plain(r['publicPage'])}" for r in rs],
            "temp": c.get("temperature"), "updated": c.get("displayDate")}


# ---------- Colorado: COtrip events ----------

def colorado():
    out = []
    for e in get("https://cotg.carsprogram.org/events_v1/api/eventMapFeatures"):
        g = e.get("geometry") or {}
        c = g.get("coordinates") or []
        pts = {"Point": lambda c: [c], "LineString": lambda c: c,
               "MultiLineString": lambda c: [p for line in c for p in line]}.get(g.get("type"), lambda c: [])(c)
        if not pts:
            continue
        image = (e.get("representation", {}).get("iconProperties") or {}).get("image", "")
        kind = next((k for w, k in (("lane_closure", "lanes"), ("closure", "closure"), ("roadwork", "roadwork"),
                                    ("restriction", "restriction"), ("waze", "incident")) if w in image), "incident")
        text = plain(e.get("tooltip"))
        if kind == "closure" and not re.search(r"\bclosed\b|closure", text, re.I):
            kind = "restriction"             # the closure icon is also used for height and width limits
        if re.search(r"chain law|traction law", text, re.I):
            kind = "chains"
        elif kind == "incident" and re.search(r"icy|snow packed|slush|wet|dry|spots of ice|snow with", text, re.I) \
                and not re.search(r"crash|crash|accident|closed|stalled", text, re.I):
            kind = "conditions"
        out.append(ev(id="CO:" + str(e["id"]), state="CO", kind=kind,
                      major=e.get("priority", 9) <= 3 or kind in ("closure", "chains") or "trucker" in text.lower(),
                      road=road_of(text), lat=pts[0][1], lon=pts[0][0], source="CDOT COtrip", text=text))
    return out


# ---------- weather: NWS alerts and Open-Meteo wind at each pass ----------

TRUCK_ALERTS = ("High Wind Warning", "Wind Advisory", "High Wind Watch", "Blizzard Warning", "Winter Storm Warning",
                "Ice Storm Warning", "Dust Storm Warning", "Blowing Dust Warning", "Blowing Dust Advisory",
                "Extreme Wind Warning", "Winter Weather Advisory", "Freezing Rain Advisory", "Dense Fog Advisory",
                "Avalanche Warning", "Flash Flood Warning")


def nws_alerts(states):
    d = get("https://api.weather.gov/alerts/active?area=" + ",".join(states),
            headers={"Accept": "application/geo+json"})
    out = []
    for f in d["features"]:
        p = f["properties"]
        if p["event"] not in TRUCK_ALERTS or p.get("status") != "Actual":
            continue
        out.append({"id": p["id"], "event": p["event"], "area": p.get("areaDesc", ""),
                    "states": sorted({c[:2] for c in p.get("geocode", {}).get("UGC", [])}),
                    "zones": p.get("geocode", {}).get("UGC", []),
                    "ends": p.get("ends") or p.get("expires"), "headline": p.get("headline") or "",
                    "severity": p.get("severity")})
    order = {e: i for i, e in enumerate(TRUCK_ALERTS)}
    out.sort(key=lambda a: order[a["event"]])
    return out


def nws_wind(grid):
    """Wind, gusts (mph), direction and temperature for this hour at an NWS grid point ('STO/87,93').
    National Weather Service data: public domain, fine for a site with ads (Open-Meteo's free tier is not)."""
    p = get(f"https://api.weather.gov/gridpoints/{grid}", headers={"Accept": "application/geo+json"})["properties"]
    now = dt.datetime.now(dt.timezone.utc)

    def at(field):
        for v in (p.get(field) or {}).get("values", []):
            start, _, dur = v["validTime"].partition("/")
            t0 = dt.datetime.fromisoformat(start)
            m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?", dur)
            hours = (int(m.group(1) or 0) * 24 + int(m.group(2) or 0)) if m else 1
            if t0 <= now < t0 + dt.timedelta(hours=hours):
                return v["value"]
        return None
    kmh = lambda v: None if v is None else v / 1.609                    # noqa: E731
    t = at("temperature")
    return {"wind_speed_10m": kmh(at("windSpeed")), "wind_gusts_10m": kmh(at("windGust")),
            "wind_direction_10m": at("windDirection"), "temperature_2m": None if t is None else t * 9 / 5 + 32,
            "source": "NWS forecast, this hour"}


def winds(points):
    """Current wind and gusts (mph) at each (lat, lon), one Open-Meteo request."""
    q = urllib.parse.urlencode({"latitude": ",".join(f"{p[0]:.4f}" for p in points),
                                "longitude": ",".join(f"{p[1]:.4f}" for p in points),
                                "current": "wind_speed_10m,wind_gusts_10m,wind_direction_10m,temperature_2m",
                                "wind_speed_unit": "mph", "temperature_unit": "fahrenheit"})
    d = get("https://api.open-meteo.com/v1/forecast?" + q)
    d = d if isinstance(d, list) else [d]
    return [x["current"] for x in d]


# ---------- WZDx work-zone feeds (NV, UT, ID, AZ unkeyed; official, closures and lane work only) ----------

WZDX = {"NV": "https://www.nvroads.com/api/wzdx", "UT": "https://udottraffic.utah.gov/api/wzdx",
        "ID": "https://511.idaho.gov/api/wzdx", "AZ": "https://az511.gov/api/wzdx"}
SOURCE = {"NV": "NDOT", "UT": "UDOT", "ID": "ITD", "AZ": "ADOT", "NM": "NMDOT", "MT": "MDT"}


def first_point(g):
    c = (g or {}).get("coordinates") or []
    t = (g or {}).get("type")
    p = c if t == "Point" else c[0] if t in ("LineString", "MultiPoint") else c[0][0] if t == "MultiLineString" else None
    return (p[1], p[0]) if p else (None, None)


def active(start, end, now):
    try:
        s = dt.datetime.fromisoformat(start) if start else None
        e = dt.datetime.fromisoformat(end) if end else None
    except ValueError:
        return True
    return (s is None or s <= now) and (e is None or now <= e)


def wzdx(state):
    out, now = [], dt.datetime.now(dt.timezone.utc)
    for f in get(WZDX[state])["features"]:
        p = f["properties"]
        cd = p.get("core_details") or {}
        impact = p.get("vehicle_impact") or cd.get("vehicle_impact") or ""
        if impact not in ("all-lanes-closed", "some-lanes-closed", "alternating-one-way"):
            continue
        if not active(p.get("start_date"), p.get("end_date"), now):
            continue
        if re.search(r"\bramps?\b", cd.get("description") or "", re.I) or "ramp" in " ".join(cd.get("road_names") or []).lower():
            continue                         # ramp closures: noise for a page about the highways themselves
        road = road_of(*(cd.get("road_names") or []), cd.get("description"))
        closed = impact == "all-lanes-closed"
        if not closed and not road.startswith(("I-", "US-")):
            continue
        lat, lon = first_point(f.get("geometry"))
        desc = plain(cd.get("description"))
        desc = re.split(r"\.?\s+Start time:", desc)[0]
        out.append(ev(id=f"{state}:wz:{p.get('road_event_id') or f.get('id')}", state=state,
                      kind="closure" if closed else "lanes", major=closed, road=road, lat=lat, lon=lon,
                      source=SOURCE[state], text=desc))
    return out


def nevada():
    return wzdx("NV")


def utah():
    return wzdx("UT")


def idaho():
    return wzdx("ID")


def arizona():
    return wzdx("AZ")


# ---------- New Mexico: NMDOT's own feed (CC0) ----------

def new_mexico():
    out, now = [], dt.datetime.now(dt.timezone.utc)
    for f in get("https://nmroads.com/nmroads.json")["features"]:
        p = f["properties"]
        cd = p.get("core_details") or {}
        t, desc = cd.get("event_type") or "", plain(cd.get("description"))
        if not active(p.get("start_date"), p.get("end_date"), now):
            continue
        if t in ("Closure", "Seasonal Closure"):
            kind = "closure"
        elif re.search(r"chain", desc, re.I):
            kind = "chains"
        elif t == "Alert":
            kind = "crash" if re.search(r"crash|accident|collision", desc, re.I) else "incident"
        elif t in ("Difficult Driving Conditions", "Fair Driving Conditions"):
            kind = "conditions"
        elif re.search(r"\bclosed\b", desc, re.I):
            kind = "lanes"
        else:
            continue
        lat, lon = first_point(f.get("geometry"))
        out.append(ev(id=f"NM:{f.get('id') or p.get('road_event_id') or hash(desc)}", state="NM", kind=kind,
                      major=kind in ("closure", "chains", "crash") or t == "Difficult Driving Conditions",
                      road=road_of(*(cd.get("road_names") or []), desc), lat=lat, lon=lon, source="NMDOT",
                      text=f"{cd.get('name') or t}: {desc}" if t in ("Difficult Driving Conditions",) else desc))
    return out


# ---------- Montana: MDT's published map data ----------

def montana():
    out = []
    base = "https://mt.cdn.iteris-atis.com/geojson/icons/metadata/icons.{}.geojson"
    for layer in ("events", "restrictions", "construction"):
        for f in get(base.format(layer))["features"]:
            p = f["properties"]
            text = plain(p.get("report"))
            head = plain(p.get("headline"))
            blob = f"{head} {text}"
            if re.search(r"\bclosed\b|closure", blob, re.I) and not re.search(r"lane closed|lanes? closure|shoulder", blob, re.I):
                kind = "closure"
            elif re.search(r"chain", blob, re.I):
                kind = "chains"
            elif layer == "restrictions":
                kind = "restriction"
            elif layer == "construction":
                kind = "roadwork" if not re.search(r"lane", blob, re.I) else "lanes"
            else:
                kind = "crash" if re.search(r"crash|accident", blob, re.I) else "incident"
            lat, lon = first_point(f.get("geometry"))
            out.append(ev(id=f"MT:{p.get('event_id')}", state="MT", kind=kind, road=road_of(p.get("route")),
                          lat=lat, lon=lon, source="MDT",
                          text=f"{p.get('location_description', '')}: {text}"))
    return out


# ---------- wind grid for the animation: NOAA GFS 0.25 degree, 10 m wind (public domain) ----------

def grib2_simple(data):
    """Decode a GRIB2 file of simple-packed fields (what NOMADS' filter returns) into
    [(shortName-ish, ni, nj, lat1, lon1, dlat, dlon, scan_north, values)], no libraries."""
    import struct
    out, i = [], 0
    while True:
        i = data.find(b"GRIB", i)
        if i < 0:
            return out
        total = struct.unpack(">Q", data[i + 8:i + 16])[0]
        msg, j = data[i:i + total], 16
        grid = rep = None
        param = None
        while j < len(msg) - 4:
            ln, num = struct.unpack(">IB", msg[j:j + 5])
            sec = msg[j:j + ln]
            if num == 3:
                ni, nj = struct.unpack(">II", sec[30:38])
                la1, lo1 = struct.unpack(">ii", sec[46:54])
                di, dj = struct.unpack(">II", sec[63:71])
                scan = sec[71]
                grid = (ni, nj, la1 / 1e6, lo1 / 1e6, dj / 1e6, di / 1e6, bool(scan & 0x40))
            elif num == 4:
                param = (sec[9], sec[10])                      # (category, number): (2, 2) = U, (2, 3) = V
            elif num == 5:
                r = struct.unpack(">f", sec[11:15])[0]
                def s16(b):
                    v = struct.unpack(">H", b)[0]
                    return -(v & 0x7FFF) if v & 0x8000 else v
                rep = (r, s16(sec[15:17]), s16(sec[17:19]), sec[19], struct.unpack(">H", sec[9:11])[0])
                if rep[4] != 0:
                    raise ValueError(f"GRIB2 packing template {rep[4]} not supported")
            elif num == 7:
                r, e, d, nb, _ = rep
                n = grid[0] * grid[1]
                bits = int.from_bytes(sec[5:], "big")
                total_bits = (ln - 5) * 8
                vals = []
                scale, dec = 2.0 ** e, 10.0 ** d
                for k in range(n):
                    x = (bits >> (total_bits - (k + 1) * nb)) & ((1 << nb) - 1) if nb else 0
                    vals.append((r + x * scale) / dec)
                out.append((param, *grid, vals))
            j += ln
        i += total


def gfs_wind(step=2):
    """Latest GFS 10 m wind over the western states, every `step` x 0.25 degrees.
    Returns {la0, lo0, d, nx, ny, u, v, valid}: rows from south to north, m/s."""
    now = dt.datetime.now(dt.timezone.utc)
    for back in range(0, 30, 6):                           # newest cycle that is out (about 4 h after its time)
        cyc = (now - dt.timedelta(hours=back + 4)).replace(minute=0, second=0, microsecond=0)
        cyc = cyc.replace(hour=cyc.hour - cyc.hour % 6)
        fh = round((now - cyc).total_seconds() / 3600)
        url = ("https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl?"
               f"dir=%2Fgfs.{cyc:%Y%m%d}%2F{cyc:%H}%2Fatmos&file=gfs.t{cyc:%H}z.pgrb2.0p25.f{fh:03d}"
               "&var_UGRD=on&var_VGRD=on&lev_10_m_above_ground=on&subregion=&toplat=50&leftlon=234&rightlon=259&bottomlat=30")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                data = r.read()
        except Exception:                                     # noqa: BLE001  not out yet: try the cycle before
            continue
        fields = {p: rest for p, *rest in grib2_simple(data)}
        if (2, 2) not in fields or (2, 3) not in fields:
            continue
        ni, nj, la1, lo1, dla, dlo, north, uu = fields[(2, 2)]
        vv = fields[(2, 3)][-1]
        rows = range(0, nj, step)
        cols = range(0, ni, step)
        pick = lambda a: [round(a[r * ni + c], 1) for r in rows for c in cols]      # noqa: E731
        la0 = la1 if north else la1 - (nj - 1) * dla
        if not north:                                       # make rows run south to north
            uu = [x for r in reversed(range(nj)) for x in uu[r * ni:(r + 1) * ni]]
            vv = [x for r in reversed(range(nj)) for x in vv[r * ni:(r + 1) * ni]]
        return {"la0": la0, "lo0": lo1 - 360 if lo1 > 180 else lo1, "d": dla * step, "nx": len(cols), "ny": len(rows),
                "u": pick(uu), "v": pick(vv), "valid": (cyc + dt.timedelta(hours=fh)).isoformat(),
                "model": f"GFS {cyc:%Y-%m-%d %H}z +{fh} h"}
    raise RuntimeError("no GFS cycle answered")
