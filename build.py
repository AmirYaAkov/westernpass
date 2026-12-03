"""Build the Western Pass & Wind Report into site/ from the live feeds.

    python3 build.py            # fetch everything, write site/
    python3 build.py --offline  # rebuild pages from site/data.json without fetching

Writes index.html, one page per state and per pass, data.json (everything
shown) and status.json (which feeds answered: Vesper watches this).
A feed that fails is listed as down on the page; the rest still build.
"""
import datetime as dt
import html
import json
import math
import os
import sys
import time
import traceback

import feeds

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "site")
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
DONATE_URL = os.environ.get("DONATE_URL", "")
TITLE = "Western Pass & Wind Report"

STATES = {"CA": "California", "OR": "Oregon", "WA": "Washington", "NV": "Nevada", "ID": "Idaho", "UT": "Utah",
          "AZ": "Arizona", "MT": "Montana", "WY": "Wyoming", "CO": "Colorado", "NM": "New Mexico"}
# which reader covers which state's closures and incidents (weather and wind cover all of them)
READERS = {"caltrans": ("CA", "Caltrans"), "chp": ("CA", "CHP"), "oregon": ("OR", "ODOT TripCheck"),
           "colorado": ("CO", "CDOT COtrip"), "nevada": ("NV", "NDOT"), "utah": ("UT", "UDOT"),
           "idaho": ("ID", "ITD"), "arizona": ("AZ", "ADOT"), "new_mexico": ("NM", "NMDOT"), "montana": ("MT", "MDT")}
NO_ROAD_DATA = {"WY"}         # wind only: the pass card says so instead of a green "no reports"
PARTIAL = {"NV", "UT", "ID", "AZ"}   # work zones and closures only until their keyed 511 feeds are connected
NEAR_KM = 15                 # an event this close to a pass, on its road, counts for the pass
REACH_KM = {"chains": 70, "closure": 30}   # chain controls and closures cover long stretches
GUST_HIGH, GUST_WINDY = 50, 40


def km(a, b):
    x = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    return 6371 * math.hypot(x, math.radians(b[0] - a[0]))


# ---------- gather ----------

def gather():
    passes = json.load(open(os.path.join(HERE, "passes.json")))
    status, events = {}, []

    def run(name, fn, *a):
        t = time.time()
        try:
            r = fn(*a)
            status[name] = {"ok": True, "count": len(r) if hasattr(r, "__len__") else None,
                            "seconds": round(time.time() - t, 1)}
            return r
        except Exception as x:                                    # noqa: BLE001
            status[name] = {"ok": False, "error": f"{type(x).__name__}: {x}"[:300]}
            traceback.print_exc()
            return None

    for name in READERS:
        events += run(name, getattr(feeds, name)) or []
    alerts = run("nws", feeds.nws_alerts, list(STATES)) or []
    windgrid = run("gfs-wind", feeds.gfs_wind)
    for p in passes:
        p["wind"] = run(f"wind-{p['slug']}", feeds.nws_wind, p["grid"])
        if p.get("wsdot"):
            p["wsdot_report"] = run(f"wsdot-{p['wsdot']}", feeds.wsdot_pass, p["wsdot"])
    for e in events:
        e["lat"], e["lon"] = feeds.num(e.get("lat")), feeds.num(e.get("lon"))
    events = [e for e in events if e["lat"] is not None and e["lon"] is not None
              and 30 <= e["lat"] <= 50 and -126 <= e["lon"] <= -100]      # the western states, roughly
    return {"built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "passes": passes, "events": events, "alerts": alerts, "status": status, "windgrid": windgrid}


# ---------- places: truck stops, rest areas, weigh stations (OpenStreetMap, refreshed weekly) ----------

import re as _re
PLACE_CLOSED = {"rest": _re.compile(r"rest (area|stop)", _re.I),
                "weigh": _re.compile(r"weigh station|port of entry|\bPOE\b|scale house|inspection station", _re.I)}
SHUT = _re.compile(r"\bclosed\b|closure", _re.I)


def places_with_status(events):
    """places.json, each rest area and weigh station marked closed when a state feed says so nearby."""
    try:
        places = json.load(open(os.path.join(HERE, "places.json")))
    except (OSError, ValueError):
        return []
    for e in events:
        for k, rx in PLACE_CLOSED.items():
            if rx.search(e["text"]) and SHUT.search(e["text"]):
                near = [p for p in places if p["k"] == k and p["s"] == e["state"]]
                if not near:
                    continue
                best = min(near, key=lambda p: km((p["la"], p["lo"]), (e["lat"], e["lon"])))
                if km((best["la"], best["lo"]), (e["lat"], e["lon"])) <= 8:
                    best["closed"] = e["text"][:200]
                    best["src"] = e["source"]
    return places


# ---------- decide ----------

RANK = ["CLOSED", "CHAINS", "HIGH WIND", "RESTRICTED", "WINDY", "CAUTION", "NO REPORTS", "NO ROAD DATA"]
TONE = {"CLOSED": "red", "CHAINS": "amber", "HIGH WIND": "red", "RESTRICTED": "amber", "WINDY": "amber",
        "CAUTION": "amber", "NO REPORTS": "green", "NO ROAD DATA": "grey"}


def judge(p, events):
    """Status words and the reasons, for one pass."""
    near = [e for e in events if e["state"] == p["state"] and e["road"] == p["road"]
            and km((p["lat"], p["lon"]), (e["lat"], e["lon"])) <= REACH_KM.get(e["kind"], NEAR_KM)]
    found, why = set(), []
    for e in near:
        if e["kind"] == "closure":
            found.add("CLOSED")
        elif e["kind"] == "chains":
            found.add("CHAINS")
        elif e["kind"] in ("restriction",):
            found.add("RESTRICTED")
        elif e["kind"] in ("crash", "incident", "lanes"):
            found.add("CAUTION")
        else:
            continue
        why.append(e)
    rep = p.get("wsdot_report")
    if rep:
        words = " ".join(rep["restrictions"]).lower()
        if "closed" in words:
            found.add("CLOSED")
        if "chains required" in words:
            found.add("CHAINS")
        elif "prohibited" in words or "advised" in words:
            found.add("RESTRICTED")
    w = p.get("wind") or {}
    g = w.get("wind_gusts_10m")
    if g is not None:
        if g >= GUST_HIGH:
            found.add("HIGH WIND")
        elif g >= GUST_WINDY:
            found.add("WINDY")
    status = min(found, key=RANK.index) if found else "NO ROAD DATA" if p["state"] in NO_ROAD_DATA else "NO REPORTS"
    return status, why


COMPASS = "N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split()


def wind_text(w):
    if not w or w.get("wind_speed_10m") is None:
        return "unknown", "?"
    d = COMPASS[round((w.get("wind_direction_10m") or 0) / 22.5) % 16] if w.get("wind_direction_10m") is not None else ""
    g = w.get("wind_gusts_10m")
    return f"{d} {w['wind_speed_10m']:.0f} mph".strip(), (f"{g:.0f} mph" if g is not None else "?")


# ---------- render ----------

def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)


def when(iso):
    """'Thu 2:00 PM' in the time's own offset."""
    try:
        t = dt.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    return t.strftime("%a %-I:%M %p")


CSS = """
:root{color-scheme:dark}
body{margin:0;background:#101418;color:#e8edf2;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;font-size:18px;line-height:1.4}
a{color:#7cc4ff}a:hover{color:#b3dcff}
.wrap{max-width:1120px;margin:0 auto;padding:20px 16px 48px;display:flex;flex-direction:column;gap:26px}
header{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-end;gap:12px;border-bottom:1px solid #2a323b;padding-bottom:18px}
h1{margin:0;font-size:38px;line-height:1.05;color:#fff}h1 a{color:#fff;text-decoration:none}
h2{margin:0 0 12px;font-size:28px;color:#fff}
.sub{margin:4px 0 0;color:#c3cfda}.muted{color:#9fb0c0}.small{font-size:15px}
.upd{text-align:right}.upd b{color:#fff;font-size:20px}
nav{display:flex;flex-wrap:wrap;gap:8px}
nav a{min-height:44px;box-sizing:border-box;padding:9px 16px;border-radius:22px;border:1px solid #3a4652;color:#e8edf2;text-decoration:none}
nav a.on{background:#f2a33a;border-color:#f2a33a;color:#101418;font-weight:700}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.card{background:#182029;border:1px solid #2a323b;border-radius:12px;padding:16px;display:flex;flex-direction:column;gap:8px}
.card h3{margin:0;font-size:22px}.card h3 a{color:#fff;text-decoration:none}
.top{display:flex;justify-content:space-between;gap:10px;align-items:flex-start}
.badge{flex-shrink:0;padding:5px 10px;border-radius:6px;font-weight:800;font-size:15px;white-space:nowrap}
.red{background:#ff6b5e;color:#1a0b09}.amber{background:#f2a33a;color:#1a1206}.green{background:#4fc38a;color:#06170f}.grey{background:#3a4652;color:#e8edf2}
.why{margin:0;padding-left:18px;color:#e8edf2;font-size:16px}
.row{display:flex;flex-wrap:wrap;gap:6px 18px;color:#c3cfda}.row b{color:#fff}
.alert{display:flex;flex-wrap:wrap;justify-content:space-between;gap:6px 16px;padding:14px 16px;background:#182029;border:1px solid #2a323b;border-radius:10px;margin-bottom:8px}
.alert strong{color:#ffd08a;font-size:19px}
.tbl{overflow-x:auto;border:1px solid #2a323b;border-radius:10px}
table{width:100%;min-width:620px;border-collapse:collapse;font-size:16px}
th{background:#1c232b;text-align:left;color:#c3cfda;padding:10px 12px}td{padding:10px 12px;border-top:1px solid #2a323b;vertical-align:top}
td.r{font-weight:700;color:#fff;white-space:nowrap}
.ad{min-height:100px;border:2px dashed #2f3944;border-radius:12px;display:flex;align-items:center;justify-content:center;color:#6f8091}
.down{padding:12px 16px;border-radius:8px;background:#2a1d14;color:#ffd08a}
.give{display:inline-block;min-height:44px;box-sizing:border-box;padding:10px 18px;border-radius:8px;background:#7cc4ff;color:#101418;font-weight:700;text-decoration:none}
.maptools{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:10px}
.maptools select,.maptools button{min-height:44px;font-size:17px;border-radius:8px;border:1px solid #3a4652;background:#182029;color:#e8edf2;padding:0 12px}
#map{height:62vh;min-height:380px;border-radius:12px;border:1px solid #2a323b;background:#0b0f13}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:8px;color:#c3cfda}.legend i{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:6px;vertical-align:-1px}
.maplibregl-popup .maplibregl-popup-content{background:#182029;color:#e8edf2;font-size:16px;line-height:1.4;border:1px solid #3a4652;padding:12px 30px 12px 14px}
.maplibregl-popup .maplibregl-popup-content a{color:#7cc4ff}.maplibregl-popup-close-button{color:#e8edf2;font-size:22px;width:30px;height:30px}
.maplibregl-popup-tip{border-top-color:#182029!important;border-bottom-color:#182029!important}
.layers label{display:flex;align-items:center;gap:8px;min-height:44px;padding:0 12px;border:1px solid #3a4652;border-radius:8px;background:#182029}
.layers input{width:20px;height:20px}
footer{border-top:1px solid #2a323b;padding-top:18px;color:#9fb0c0;font-size:15px;display:flex;flex-direction:column;gap:6px}
"""

AGO_JS = """<script>
(function(){var e=document.getElementById('ago');if(!e)return;var t=Date.parse(e.dataset.t);
function f(){var m=Math.round((Date.now()-t)/60000);e.textContent=m<1?'just now':m<60?m+' min ago':Math.floor(m/60)+' h '+(m%60)+' min ago';
if(m>30){e.textContent+=' (stale: check the state sites)';}}f();setInterval(f,30000);})();
</script>"""


def page(title, desc, body, built, path, depth=0):
    up = "../" * depth
    canon = f'<link rel="canonical" href="{esc(SITE_URL + "/" + path)}">' if SITE_URL else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><meta name="description" content="{esc(desc)}">{canon}
<meta http-equiv="refresh" content="300">
<link rel="stylesheet" href="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css">
<link rel="stylesheet" href="{up}style.css">
<script src="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.js" defer></script>
<script src="{up}map.js" defer></script>
</head><body><div class="wrap">
<header><div><h1><a href="{up}index.html">{esc(TITLE)}</a></h1>
<p class="sub">Chains, closures and wind for trucks in the western states</p></div>
<div class="upd"><span class="muted">Updated</span><br><b id="ago" data-t="{esc(built)}">{esc(built[:16].replace('T', ' '))} UTC</b></div></header>
{body}
<footer><p>Not an official source. Always check the state's 511 and the road signs before you commit to a pass.</p>
<p>Data: Caltrans, CHP, ODOT TripCheck, WSDOT, CDOT COtrip, NDOT, UDOT, ITD, ADOT, MDT, NMDOT, National Weather Service. Map, truck stops, rest areas and weigh stations: OpenFreeMap and © OpenStreetMap contributors (ODbL). Wind: NOAA GFS. Radar: NOAA/NWS.</p>
{f'<p><a class="give" href="{esc(DONATE_URL)}" rel="noopener">Buy the driver who built this a coffee</a></p>' if DONATE_URL else ''}
</footer></div>{AGO_JS}</body></html>
"""


def nav(on, depth):
    up = "../" * depth
    links = [f'<a href="{up}index.html"{" class=\"on\"" if on == "all" else ""}>All states</a>']
    for k, v in STATES.items():
        links.append(f'<a href="{up}states/{k.lower()}.html"{" class=\"on\"" if on == k else ""}>{v}</a>')
    return '<nav aria-label="States">' + "".join(links) + "</nav>"


def map_html(depth, state=""):
    up = "../" * depth
    opts = "".join(f'<option value="{k}"{" selected" if k == state else ""}>{v}</option>' for k, v in STATES.items())
    legend = "".join(f'<span><i style="background:{c}"></i>{t}</span>' for t, c in (
        ("Closed", "#ff6b5e"), ("Chains", "#7cc4ff"), ("Crash or incident", "#ff9f43"), ("Restriction", "#c792ea"),
        ("Lanes closed", "#f2d03a")))
    return f"""<section><h2>Live map</h2>
<div class="maptools"><label for="map-pick">Zoom to</label>
<select id="map-pick"><option value="">All states</option>{opts}</select>
<button type="button" id="map-all">Show all states</button>
<button type="button" id="wind-toggle" aria-pressed="true" hidden>Wind animation: on</button></div>
<div class="maptools layers" role="group" aria-label="Show on the map">
<label><input type="checkbox" data-radar checked> Radar (rain/snow)</label>
<label><input type="checkbox" data-layer="truckstop" checked> Truck stops</label>
<label><input type="checkbox" data-layer="rest" checked> Rest areas</label>
<label><input type="checkbox" data-layer="weigh" checked> Weigh stations</label>
<label><input type="checkbox" data-layer="parking"> Truck parking lots</label></div>
<div id="map" data-base="{up}" data-state="{state}" role="region" aria-label="Map of road conditions"></div>
<p id="map-info" class="small"></p>
<div class="legend small"><span class="muted">Passes: dot colour is the status, arrow points where the wind blows (orange 40+ mph gusts, red 50+). Shaded areas: weather warnings.</span></div>
<div class="legend small">{legend}</div>
<p class="muted small" id="wind-note"></p>
<p class="muted small">Tap a state to zoom in; tap a dot for details. Pinch or scroll to zoom.</p></section>"""


def pass_card(p, depth):
    up = "../" * depth
    st, why = p["status"], p["why"]
    wind, gust = wind_text(p.get("wind"))
    items, seen = [], set()
    for e in why:
        t = e["text"] if len(e["text"]) <= 160 else e["text"][:157].rsplit(" ", 1)[0] + "..."
        if t.lower() not in seen:
            seen.add(t.lower())
            items.append(esc(t))
    rep = p.get("wsdot_report")
    if rep:
        items = [esc(r) for r in rep["restrictions"]] + ([esc(rep["road"])] if rep["road"] else []) + items
    lis = "".join(f"<li>{i}</li>" for i in items[:4]) + (f'<li class="muted">and {len(items) - 4} more</li>' if len(items) > 4 else "")
    return f"""<article class="card"><div class="top"><div><h3><a href="{up}passes/{p['slug']}.html">{esc(p['name'])}</a></h3>
<span class="muted small">{esc(p['road'])} · {esc(STATES[p['state']])} · {p['ft']:,} ft</span></div>
<span class="badge {TONE[st]}">{esc(st)}</span></div>
{f'<ul class="why">{lis}</ul>' if lis else ''}
<div class="row"><span>Wind <b>{esc(wind)}</b></span><span>Gusts <b>{esc(gust)}</b></span></div></article>"""


def alerts_html(alerts):
    if not alerts:
        return '<p class="muted">No wind, winter storm or dust warnings in effect.</p>'
    rows = []
    for a in alerts[:40]:
        area = a["area"] if len(a["area"]) < 160 else a["area"][:157] + "..."
        rows.append(f'<div class="alert"><div><strong>{esc(a["event"])}</strong><br><span class="small">{esc(area)}</span></div>'
                    f'<span class="small muted">{"until " + esc(when(a["ends"])) if a.get("ends") else ""}</span></div>')
    return "".join(rows)


LABEL = {"closure": "Closed", "lanes": "Lanes closed", "chains": "Chains", "crash": "Crash", "incident": "Incident",
         "restriction": "Restriction", "roadwork": "Roadwork", "conditions": "Conditions", "facility": "Facility closed"}


def events_html(events, with_state):
    keep = [e for e in events if e["road"].startswith(("I-", "US-"))
            and (e["major"] or e["kind"] == "lanes" and e["road"].startswith("I-"))
            and e["kind"] not in ("conditions", "roadwork", "facility")]
    keep.sort(key=lambda e: (e["state"], int(e["road"].split("-")[1]) if e["road"].split("-")[1].isdigit() else 0,
                             e["road"], e["kind"]))
    if not keep:
        return '<p class="muted">No closures, crashes or chain controls reported on interstates and US highways.</p>'
    head = "<tr>" + ("<th>State</th>" if with_state else "") + "<th>Road</th><th>What</th><th>Details</th><th>Source</th></tr>"
    rows = "".join("<tr>" + (f"<td>{e['state']}</td>" if with_state else "") +
                   f'<td class="r">{esc(e["road"])}</td><td>{esc(LABEL[e["kind"]])}</td><td>{esc(e["text"])}</td>'
                   f'<td class="small muted">{esc(e["source"])}</td></tr>' for e in keep[:150])
    return f'<div class="tbl"><table><thead>{head}</thead><tbody>{rows}</tbody></table></div>'


def places_html(places, many):
    if not places:
        return ""
    shut = [p for p in places if p.get("closed")]
    count = lambda k: sum(1 for p in places if p["k"] == k)                     # noqa: E731
    rows = "".join(f'<tr>{f"<td>{p[chr(115)]}</td>" if many else ""}<td class="r">{esc(p["n"])}</td>'
                   f'<td>{"Rest area" if p["k"] == "rest" else "Weigh station"}</td><td>{esc(p["closed"])}</td>'
                   f'<td class="small muted">{esc(p.get("src", ""))}</td></tr>' for p in shut)
    head = ("<th>State</th>" if many else "") + "<th>Name</th><th>Type</th><th>Reported</th><th>Source</th>"
    table = (f'<div class="tbl"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>' if shut else
             '<p class="muted">No rest area or weigh station closures reported by the states right now.</p>')
    return (f'<section><h2>Rest areas and weigh stations</h2>{table}'
            f'<p class="muted small">On the map: {count("truckstop")} truck stops, {count("rest")} rest areas, '
            f'{count("weigh")} weigh stations and ports of entry, {count("parking")} truck parking lots, from OpenStreetMap. '
            f'Closed only when a state reports it; weigh station open/closed status is mostly not published.</p></section>')


def down_html(status, states=None):
    covered = {k for k, (st, _) in READERS.items() if states is None or st in states}
    bad = [k for k in covered if not status.get(k, {}).get("ok")]
    if not status.get("nws", {}).get("ok"):
        bad.append("nws")
    if not bad:
        return ""
    names = {**{k: v[1] for k, v in READERS.items()}, "nws": "National Weather Service"}
    return f'<p class="down">Not answering right now: {esc(", ".join(names.get(b, b) for b in bad))}. Their data is missing below.</p>'


def no_feed_note(states):
    notes = []
    if "WY" in states:
        notes.append('Wyoming does not publish its road data yet: for I-80 closures and high-profile vehicle '
                     'restrictions check <a href="https://www.wyoroad.info/" rel="noopener">wyoroad.info</a>. '
                     'Wind and warnings below cover Wyoming.')
    part = [STATES[s] for s in states if s in PARTIAL]
    if part:
        notes.append(f'{esc(", ".join(part))}: closures and lane work shown; crashes not connected yet.')
    if "WA" in states:
        notes.append('Washington: pass restrictions shown on the pass cards; highway alerts not connected yet.')
    return "".join(f'<p class="muted small">{n}</p>' for n in notes)


def render(d):
    built, events, alerts, status = d["built"], d["events"], d["alerts"], d["status"]
    for p in d["passes"]:
        p["status"], p["why"] = judge(p, events)
    d["places"] = places_with_status(events)
    os.makedirs(os.path.join(OUT, "states"), exist_ok=True)
    os.makedirs(os.path.join(OUT, "passes"), exist_ok=True)
    open(os.path.join(OUT, "style.css"), "w").write(CSS)
    ad = '<div class="ad" aria-hidden="true"></div>'

    def body(on, states, depth):
        ps = [p for p in d["passes"] if p["state"] in states]
        ps.sort(key=lambda p: (RANK.index(p["status"]), list(STATES).index(p["state"])))
        al = [a for a in alerts if set(a["states"]) & set(states)]
        ev = [e for e in events if e["state"] in states]
        return (nav(on, depth) + down_html(status, states) + map_html(depth, "" if on == "all" else on) +
                f'<section><h2>Mountain passes</h2><div class="grid">{"".join(pass_card(p, depth) for p in ps)}</div></section>'
                + ad + f'<section><h2>Wind, winter storm and dust warnings</h2>{alerts_html(al)}</section>'
                + f'<section><h2>Closures, crashes and chain controls</h2>{no_feed_note(states)}{events_html(ev, len(states) > 1)}</section>'
                + places_html([p for p in d["places"] if p["s"] in states], len(states) > 1))

    allst = list(STATES)
    open(os.path.join(OUT, "index.html"), "w").write(page(
        f"{TITLE}: chains, closures and wind for truckers",
        "Live chain controls, pass conditions, closures and high-wind warnings for truck drivers in CA, OR, WA, NV, ID, "
        "UT, AZ, MT, WY, CO and NM, on one page.", body("all", allst, 0), built, "index.html"))
    for k, v in STATES.items():
        open(os.path.join(OUT, "states", f"{k.lower()}.html"), "w").write(page(
            f"{v} road conditions for truckers: passes, chains, wind | {TITLE}",
            f"{v} mountain passes, chain controls, closures and wind warnings for truck drivers, updated every few minutes.",
            body(k, [k], 1), built, f"states/{k.lower()}.html", 1))
    for p in d["passes"]:
        ev = [e for e in events if e["state"] == p["state"] and e["road"] == p["road"]
              and km((p["lat"], p["lon"]), (e["lat"], e["lon"])) <= 80]
        al = [a for a in alerts if p["state"] in a["states"]]
        b = (nav(p["state"], 1) + f'<section><h2>{esc(p["name"])} on {esc(p["road"])}</h2><div class="grid">{pass_card(p, 1)}</div></section>'
             + map_html(1, p["state"])
             + ad + f'<section><h2>Within 50 miles on {esc(p["road"])}</h2>{events_html(ev, False)}</section>'
             + f'<section><h2>Warnings in {esc(STATES[p["state"]])}</h2>{alerts_html(al)}</section>')
        open(os.path.join(OUT, "passes", f"{p['slug']}.html"), "w").write(page(
            f"{p['name']} ({p['road']}) conditions: chains, closures, wind | {TITLE}",
            f"Is {p['name']} on {p['road']} open? Chain controls, closures, wind and gusts for truck drivers.",
            b, built, f"passes/{p['slug']}.html", 1))
    write_map(d)
    if SITE_URL:
        urls = ["index.html"] + [f"states/{k.lower()}.html" for k in STATES] + [f"passes/{p['slug']}.html" for p in d["passes"]]
        open(os.path.join(OUT, "sitemap.xml"), "w").write(
            '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<url><loc>{esc(SITE_URL + '/' + u)}</loc></url>" for u in urls) + "</urlset>")
        open(os.path.join(OUT, "robots.txt"), "w").write(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n")


MAP_KINDS = ("closure", "chains", "crash", "restriction", "lanes", "incident")


def write_map(d):
    """map.json: only what the map draws, kept small for slow phone connections; plus map.js and shapes/."""
    import shutil
    ev = [e for e in d["events"] if e["kind"] in MAP_KINDS and (e["major"] or e["road"].startswith(("I-", "US-")))]
    passes = []
    for p in d["passes"]:
        w = p.get("wind") or {}
        wt, gt = wind_text(w)
        passes.append({"slug": p["slug"], "name": p["name"], "road": p["road"], "state": p["state"],
                       "lat": p["lat"], "lon": p["lon"], "status": p["status"],
                       "why": (p["why"][0]["text"][:160] if p.get("why") else
                               "; ".join((p.get("wsdot_report") or {}).get("restrictions", []))[:160]),
                       "windText": wt, "gustText": gt, "gust": w.get("wind_gusts_10m") or 0,
                       **({"dir": w["wind_direction_10m"]} if w.get("wind_direction_10m") is not None else {})})
    m = {"built": d["built"], "passes": passes,
         "events": [{"k": e["kind"], "s": e["state"], "r": e["road"], "t": e["text"][:200], "la": round(e["lat"], 4),
                     "lo": round(e["lon"], 4), "src": e["source"]} for e in ev],
         "alerts": [{"event": a["event"], "zones": a.get("zones", []), "states": a["states"], "ends": a.get("ends"),
                     "area": a["area"]} for a in d["alerts"]]}
    m["places"] = d.get("places", [])
    # the shapes of only the zones under a warning right now (all 800 zones would be 4 MB)
    want = {z for a in d["alerts"] for z in a.get("zones", [])}
    try:
        allz = json.load(open(os.path.join(HERE, "shapes", "zones.json")))["features"]
    except OSError:
        allz = []
    m["zoneShapes"] = [f for f in allz if f["properties"]["id"] in want]
    json.dump(m, open(os.path.join(OUT, "map.json"), "w"), separators=(",", ":"))
    if d.get("windgrid"):
        json.dump(d["windgrid"], open(os.path.join(OUT, "wind.json"), "w"), separators=(",", ":"))
    shutil.copy(os.path.join(HERE, "map.js"), os.path.join(OUT, "map.js"))
    os.makedirs(os.path.join(OUT, "shapes"), exist_ok=True)
    for f in ("states.json",):
        src = os.path.join(HERE, "shapes", f)
        if os.path.exists(src):
            shutil.copy(src, os.path.join(OUT, "shapes", f))


def main(argv):
    os.makedirs(OUT, exist_ok=True)
    if "--offline" in argv:
        d = json.load(open(os.path.join(OUT, "data.json")))
    else:
        d = gather()
    render(d)
    slim = {**{k: v for k, v in d.items() if k != "windgrid"}, "passes": [{k: v for k, v in p.items() if k != "why"} for p in d["passes"]]}
    json.dump(slim, open(os.path.join(OUT, "data.json"), "w"), separators=(",", ":"))
    json.dump({"built": d["built"], "feeds": d["status"]}, open(os.path.join(OUT, "status.json"), "w"), indent=1)
    bad = [k for k, v in d["status"].items() if not v["ok"]]
    print(f"built {d['built']}: {len(d['events'])} events, {len(d['alerts'])} alerts, "
          f"{len(d['passes'])} passes; feeds down: {', '.join(bad) or 'none'}")


if __name__ == "__main__":
    main(sys.argv[1:])
