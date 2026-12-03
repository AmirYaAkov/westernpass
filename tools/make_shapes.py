"""One-time setup (rerun only to refresh): download and shrink the shapes the map draws,
and find each pass's National Weather Service grid point.

    python3 tools/make_shapes.py

Writes shapes/states.json (the 11 states' outlines), shapes/zones.json (NWS forecast
zones, for colouring warnings) and adds "grid" to each pass in passes.json.
Sources: US Census state outlines (public domain, via PublicaMundi's GeoJSON) and api.weather.gov.
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import feeds                                                     # noqa: E402

STATES = {"CA": "California", "OR": "Oregon", "WA": "Washington", "NV": "Nevada", "ID": "Idaho", "UT": "Utah",
          "AZ": "Arizona", "MT": "Montana", "WY": "Wyoming", "CO": "Colorado", "NM": "New Mexico"}


def thin(ring, step):
    """Keep every step-th point (and the closing one), rounded: plenty for a state-level map."""
    pts = [[round(x, 3), round(y, 3)] for x, y in ring[::step]]
    if pts[-1] != pts[0]:
        pts.append(pts[0])
    return pts if len(pts) >= 4 else [[round(x, 3), round(y, 3)] for x, y in ring]


def shrink(geom, step):
    if geom["type"] == "Polygon":
        return {"type": "Polygon", "coordinates": [thin(r, step) for r in geom["coordinates"]]}
    return {"type": "MultiPolygon", "coordinates": [[thin(r, step) for r in poly] for poly in geom["coordinates"]]}


def states():
    d = feeds.get("https://raw.githubusercontent.com/PublicaMundi/MappingAPI/master/data/geojson/us-states.json")
    by_name = {v: k for k, v in STATES.items()}
    out = [{"type": "Feature", "properties": {"id": by_name[f["properties"]["name"]], "name": f["properties"]["name"]},
            "geometry": shrink(f["geometry"], 1)} for f in d["features"] if f["properties"]["name"] in by_name]
    json.dump({"type": "FeatureCollection", "features": out}, open(os.path.join(HERE, "shapes", "states.json"), "w"),
              separators=(",", ":"))
    print("states:", len(out))


def zones():
    out = []
    for st in STATES:
        ids = [f["properties"]["id"] for f in feeds.get(f"https://api.weather.gov/zones?type=forecast&area={st}")["features"]]
        for z in ids:
            for attempt in range(3):
                try:
                    g = feeds.get(f"https://api.weather.gov/zones/forecast/{z}")["geometry"]
                    break
                except Exception:                              # noqa: BLE001
                    time.sleep(2)
            else:
                print("no shape for", z)
                continue
            if g:
                out.append({"type": "Feature", "properties": {"id": z}, "geometry": shrink(g, 4)})
        print(st, len(ids), "zones")
    json.dump({"type": "FeatureCollection", "features": out}, open(os.path.join(HERE, "shapes", "zones.json"), "w"),
              separators=(",", ":"))
    print("zones:", len(out))


def grids():
    path = os.path.join(HERE, "passes.json")
    passes = json.load(open(path))
    for p in passes:
        pr = feeds.get(f"https://api.weather.gov/points/{p['lat']:.4f},{p['lon']:.4f}")["properties"]
        p["grid"] = f"{pr['gridId']}/{pr['gridX']},{pr['gridY']}"
    with open(path, "w") as f:
        f.write("[\n" + ",\n".join("  " + json.dumps(p) for p in passes) + "\n]\n")
    print("grids:", len(passes))


if __name__ == "__main__":
    os.makedirs(os.path.join(HERE, "shapes"), exist_ok=True)
    for step in sys.argv[1:] or ["states", "grids", "zones"]:
        globals()[step]()
