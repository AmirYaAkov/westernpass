# Western Pass & Wind Report

A public page for truck drivers: chain controls, closures, pass conditions and high-wind
warnings in CA, OR, WA, NV, ID, UT, AZ, MT, WY, CO and NM, rebuilt every 5 minutes.

- `feeds.py`: one reader per public feed, standard library only.
- `passes.json`: the passes shown, with their road and position.
- `build.py`: fetches everything, decides each pass's status, writes `site/`
  (`index.html`, `states/`, `passes/`, `data.json`, `status.json`).
- `.github/workflows/update.yml`: runs `build.py` every 5 minutes and publishes `site/` with GitHub Pages.

Run it locally: `python3 build.py`, then open `site/index.html`. `python3 build.py --offline`
re-renders from the last `site/data.json` without fetching.

Settings (GitHub repo > Settings > Variables > Actions): `SITE_URL` (the site's address, for the
sitemap) and `DONATE_URL` (shows a "buy a coffee" link when set).

## Feeds

| State | Source | Covers | Key |
|---|---|---|---|
| CA | Caltrans CWWP2, CHP | chain controls, closures, lane closures, crashes | none |
| OR | TripCheck map data (`INCD.js`) | incidents, chain notices | none; official TripCheck API key preferred later |
| WA | WSDOT pass pages | pass restrictions and road surface | none; official access code preferred later |
| CO | COtrip map data | closures, chain/traction law, restrictions | none; official `data.cotrip.org` key preferred later |
| NV UT ID AZ | each 511's WZDx feed | closures and lane work only | none; each 511's keyed API adds crashes |
| NM | NMDOT `nmroads.json` (CC0) | closures, alerts, driving conditions | none |
| MT | MDT published GeoJSON | events, restrictions, construction | none |
| WY | none public | link to wyoroad.info | needs WYDOT data access |
| all | NWS alerts, Open-Meteo | warnings, wind and gusts at each pass | none |
