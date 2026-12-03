/* Western Pass & Wind Report: the live map.
   Draws NWS warning zones, closures/chains/crashes and each pass (status colour, wind arrow, gusts).
   Tap a state (or pick it in the list) to zoom to it; the rest of the map dims. Pinch or scroll to zoom.
   Reads map.json (written by build.py every few minutes) and the outlines in shapes/. */
(function () {
  var el = document.getElementById('map');
  if (!el || !window.maplibregl) return;
  var base = el.dataset.base || '';
  var start = el.dataset.state || '';
  var pick = document.getElementById('map-pick');
  var info = document.getElementById('map-info');
  var NAMES = {CA:'California',OR:'Oregon',WA:'Washington',NV:'Nevada',ID:'Idaho',UT:'Utah',AZ:'Arizona',MT:'Montana',WY:'Wyoming',CO:'Colorado',NM:'New Mexico'};
  var WEST = [[-125.5, 31], [-102, 49.5]];
  var STATUS = {'CLOSED':'#ff6b5e','HIGH WIND':'#ff6b5e','CHAINS':'#f2a33a','RESTRICTED':'#f2a33a','WINDY':'#f2a33a','CAUTION':'#f2a33a','NO REPORTS':'#4fc38a','NO ROAD DATA':'#8e9fae'};
  var KIND = {closure:'#ff6b5e', chains:'#7cc4ff', crash:'#ff9f43', restriction:'#c792ea', lanes:'#f2d03a', incident:'#ff9f43'};
  var LABEL = {closure:'Closed', chains:'Chains', crash:'Crash', restriction:'Restriction', lanes:'Lanes closed', incident:'Incident'};
  var RED = ['High Wind Warning','Extreme Wind Warning','Blizzard Warning','Dust Storm Warning','Blowing Dust Warning','Ice Storm Warning','Avalanche Warning','Flash Flood Warning'];
  var ORANGE = ['Winter Storm Warning','High Wind Watch','Wind Advisory','Blowing Dust Advisory'];

  var map = new maplibregl.Map({container: el, style: 'https://tiles.openfreemap.org/styles/dark', bounds: WEST,
    fitBoundsOptions: {padding: 10}, attributionControl: {compact: true}, dragRotate: false, pitchWithRotate: false});
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibregl.NavigationControl({showCompass: false}), 'top-right');

  function esc(s) { var d = document.createElement('div'); d.textContent = s == null ? '' : String(s); return d.innerHTML; }
  function load(u) { return fetch(base + u, {cache: 'no-cache'}).then(function (r) { return r.json(); }); }
  function bbox(g) {
    var b = [180, 90, -180, -90];
    (function walk(c) { if (typeof c[0] === 'number') { b[0] = Math.min(b[0], c[0]); b[1] = Math.min(b[1], c[1]); b[2] = Math.max(b[2], c[0]); b[3] = Math.max(b[3], c[1]); } else c.forEach(walk); })(g.coordinates);
    return [[b[0], b[1]], [b[2], b[3]]];
  }
  function rings(g) { return g.type === 'Polygon' ? [g.coordinates[0]] : g.coordinates.map(function (p) { return p[0]; }); }

  // an arrow drawn once, tinted per pass by its gusts
  function arrow() {
    var s = 48, c = document.createElement('canvas'); c.width = c.height = s;
    var x = c.getContext('2d'); x.fillStyle = '#fff'; x.beginPath();
    x.moveTo(s / 2, 4); x.lineTo(s - 12, s - 8); x.lineTo(s / 2, s - 16); x.lineTo(12, s - 8); x.closePath(); x.fill();
    return x.getImageData(0, 0, s, s);
  }

  // ---------- moving wind streaks (NOAA GFS 10 m wind, wind.json) ----------
  function startWind() {
    var btn = document.getElementById('wind-toggle');
    var calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    load('wind.json').then(function (w) {
      var cv = document.createElement('canvas');
      cv.style.cssText = 'position:absolute;left:0;top:0;pointer-events:none';
      map.getCanvasContainer().appendChild(cv);
      var ctx = cv.getContext('2d'), dpr = Math.min(window.devicePixelRatio || 1, 2);
      var on = !calm, moving = false, parts = [], raf = 0;
      var la1 = w.la0 + (w.ny - 1) * w.d, lo1 = w.lo0 + (w.nx - 1) * w.d;
      var COLORS = ['rgba(124,196,255,0.55)', 'rgba(200,230,255,0.8)', 'rgba(242,163,58,0.95)', 'rgba(255,107,94,1)'];
      function bucket(mph) { return mph < 15 ? 0 : mph < 30 ? 1 : mph < 45 ? 2 : 3; }
      function wind(lon, lat) {              // bilinear, m/s; null outside the grid
        var x = (lon - w.lo0) / w.d, y = (lat - w.la0) / w.d;
        if (x < 0 || y < 0 || x >= w.nx - 1 || y >= w.ny - 1) return null;
        var i = Math.floor(x), j = Math.floor(y), fx = x - i, fy = y - j, k = j * w.nx + i;
        function b(a) { return a[k] * (1 - fx) * (1 - fy) + a[k + 1] * fx * (1 - fy) + a[k + w.nx] * (1 - fx) * fy + a[k + w.nx + 1] * fx * fy; }
        return [b(w.u), b(w.v)];
      }
      function size() {
        var c = map.getCanvas();
        cv.width = c.clientWidth * dpr; cv.height = c.clientHeight * dpr;
        cv.style.width = c.clientWidth + 'px'; cv.style.height = c.clientHeight + 'px';
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      }
      function seed(p) {
        var c = map.getCanvas();
        p.x = Math.random() * c.clientWidth; p.y = Math.random() * c.clientHeight;
        p.age = Math.floor(Math.random() * 80);
      }
      function reset() {
        size(); ctx.clearRect(0, 0, cv.width, cv.height);
        var c = map.getCanvas(), n = Math.round(Math.min(3500, c.clientWidth * c.clientHeight / 260));
        parts = []; for (var i = 0; i < n; i++) { var p = {}; seed(p); parts.push(p); }
      }
      function frame() {
        raf = 0;
        if (!on || moving) return;
        var c = map.getCanvas(), W = c.clientWidth, H = c.clientHeight;
        ctx.globalCompositeOperation = 'destination-in';
        ctx.fillStyle = 'rgba(0,0,0,0.9)'; ctx.fillRect(0, 0, W, H);
        ctx.globalCompositeOperation = 'source-over';
        var paths = [[], [], [], []];
        for (var i = 0; i < parts.length; i++) {
          var p = parts[i];
          if (++p.age > 90) { seed(p); continue; }
          var ll = map.unproject([p.x, p.y]), uv = wind(ll.lng, ll.lat);
          if (!uv) { seed(p); continue; }
          var mph = Math.sqrt(uv[0] * uv[0] + uv[1] * uv[1]) * 2.237;
          var nx = p.x + uv[0] * 0.22, ny = p.y - uv[1] * 0.22;
          paths[bucket(mph)].push(p.x, p.y, nx, ny);
          p.x = nx; p.y = ny;
          if (nx < 0 || ny < 0 || nx > W || ny > H) seed(p);
        }
        ctx.lineWidth = 1.6;
        for (var b = 0; b < 4; b++) {
          var a = paths[b]; if (!a.length) continue;
          ctx.strokeStyle = COLORS[b]; ctx.beginPath();
          for (var j = 0; j < a.length; j += 4) { ctx.moveTo(a[j], a[j + 1]); ctx.lineTo(a[j + 2], a[j + 3]); }
          ctx.stroke();
        }
        raf = requestAnimationFrame(frame);
      }
      function go() { if (!raf && on && !moving) raf = requestAnimationFrame(frame); }
      map.on('movestart', function () { moving = true; ctx.clearRect(0, 0, cv.width, cv.height); });
      map.on('moveend', function () { moving = false; reset(); go(); });
      map.on('resize', function () { reset(); });
      function label() { if (btn) { btn.textContent = on ? 'Wind animation: on' : 'Wind animation: off'; btn.setAttribute('aria-pressed', on); } }
      if (btn) {
        btn.hidden = false;
        btn.addEventListener('click', function () { on = !on; label(); if (!on) ctx.clearRect(0, 0, cv.width, cv.height); else { reset(); go(); } });
      }
      var note = document.getElementById('wind-note');
      if (note) note.textContent = 'Moving streaks: wind from NOAA\u2019s GFS model (' + w.model + '). Blue calm, white 15+, orange 30+, red 45+ mph.';
      document.addEventListener('visibilitychange', function () { if (!document.hidden) go(); });
      label(); reset(); go();
    }).catch(function () {});
  }

  // the map may finish loading before or after the data: wait for both
  var ready = new Promise(function (res) { map.on('load', res); });
  Promise.all([load('map.json'), load('shapes/states.json'), ready]).then(function (r) {
    var data = r[0], states = r[1], zones = {features: data.zoneShapes || []};
    var stateGeom = {};
    states.features.forEach(function (f) { stateGeom[f.properties.id] = f.geometry; });

    // warning zones: worst warning per zone
    var worst = {};
    data.alerts.forEach(function (a) {
      var rank = RED.indexOf(a.event) >= 0 ? 3 : ORANGE.indexOf(a.event) >= 0 ? 2 : 1;
      a.zones.forEach(function (z) { if (!worst[z] || worst[z].rank < rank) worst[z] = {rank: rank, a: a}; });
    });
    var zf = zones.features.filter(function (f) { return worst[f.properties.id]; }).map(function (f) {
      var w = worst[f.properties.id];
      return {type: 'Feature', geometry: f.geometry, properties: {event: w.a.event, ends: w.a.ends || '', area: w.a.area,
        color: w.rank === 3 ? '#ff6b5e' : w.rank === 2 ? '#f2a33a' : '#e8d36a'}};
    });

    (function () {
      map.addImage('arrow', arrow(), {sdf: true});
      map.addSource('zones', {type: 'geojson', data: {type: 'FeatureCollection', features: zf}});
      map.addLayer({id: 'zones', type: 'fill', source: 'zones', paint: {'fill-color': ['get', 'color'], 'fill-opacity': 0.22}});
      map.addLayer({id: 'zones-edge', type: 'line', source: 'zones', paint: {'line-color': ['get', 'color'], 'line-opacity': 0.5, 'line-width': 0.6}});

      map.addSource('states', {type: 'geojson', data: states});
      map.addLayer({id: 'states-hit', type: 'fill', source: 'states', paint: {'fill-color': '#000', 'fill-opacity': 0}});
      map.addLayer({id: 'states-line', type: 'line', source: 'states', paint: {'line-color': '#9fb0c0', 'line-width': 1.2, 'line-opacity': 0.8}});

      map.addSource('mask', {type: 'geojson', data: {type: 'FeatureCollection', features: []}});
      map.addLayer({id: 'mask', type: 'fill', source: 'mask', paint: {'fill-color': '#05080b', 'fill-opacity': 0.72}});

      map.addSource('events', {type: 'geojson', data: {type: 'FeatureCollection', features: data.events.map(function (e) {
        return {type: 'Feature', geometry: {type: 'Point', coordinates: [e.lo, e.la]},
          properties: {kind: e.k, color: KIND[e.k] || '#ff9f43', road: e.r, text: e.t, state: e.s, src: e.src}};
      })}});
      map.addLayer({id: 'events', type: 'circle', source: 'events', paint: {
        'circle-color': ['get', 'color'], 'circle-stroke-color': '#101418', 'circle-stroke-width': 1.5,
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 4, 4, 9, 8]}});

      map.addSource('passes', {type: 'geojson', data: {type: 'FeatureCollection', features: data.passes.map(function (p) {
        return {type: 'Feature', geometry: {type: 'Point', coordinates: [p.lon, p.lat]}, properties: p};
      })}});
      map.addLayer({id: 'pass-dot', type: 'circle', source: 'passes', paint: {
        'circle-color': ['match', ['get', 'status']].concat([].concat.apply([], Object.keys(STATUS).map(function (k) { return [k, STATUS[k]]; }))).concat(['#4fc38a']),
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 4, 7, 9, 12], 'circle-stroke-color': '#fff', 'circle-stroke-width': 2}});
      map.addLayer({id: 'pass-wind', type: 'symbol', source: 'passes', filter: ['has', 'dir'], layout: {
        'icon-image': 'arrow', 'icon-size': ['interpolate', ['linear'], ['zoom'], 4, 0.45, 9, 0.8],
        'icon-rotate': ['+', ['get', 'dir'], 180], 'icon-rotation-alignment': 'map', 'icon-allow-overlap': true,
        'icon-offset': [0, -46]}, paint: {'icon-color': ['case', ['>=', ['get', 'gust'], 50], '#ff6b5e', ['>=', ['get', 'gust'], 40], '#f2a33a', '#e8edf2']}});
      map.addLayer({id: 'pass-label', type: 'symbol', source: 'passes', minzoom: 5.2, layout: {
        'text-field': ['concat', ['get', 'name'], '\n', ['get', 'gustText']], 'text-size': 13, 'text-offset': [0, 1.4],
        'text-anchor': 'top', 'text-font': ['Noto Sans Bold']}, paint: {'text-color': '#fff', 'text-halo-color': '#101418', 'text-halo-width': 1.6}});

      // weather radar (NOAA, public domain), refreshed every 5 minutes; under the dots
      var slot = Math.floor(Date.now() / 300000);
      map.addSource('radar', {type: 'raster', tileSize: 256, attribution: 'Radar: NOAA/NWS',
        tiles: ['https://mapservices.weather.noaa.gov/eventdriven/rest/services/radar/radar_base_reflectivity/MapServer/export?bbox={bbox-epsg-3857}&bboxSR=3857&imageSR=3857&size=256,256&format=png32&transparent=true&f=image&t=' + slot]});
      map.addLayer({id: 'radar', type: 'raster', source: 'radar', paint: {'raster-opacity': 0.55}}, 'zones');
      setInterval(function () {
        slot = Math.floor(Date.now() / 300000);
        var src = map.getSource('radar');
        if (src && src.setTiles) src.setTiles([src.tiles[0].replace(/t=\d+$/, 't=' + slot)]);
      }, 300000);
      var rb = document.querySelector('input[data-radar]');
      if (rb) rb.addEventListener('change', function () { map.setLayoutProperty('radar', 'visibility', rb.checked ? 'visible' : 'none'); });

      function popup(lngLat, html) { new maplibregl.Popup({maxWidth: '320px'}).setLngLat(lngLat).setHTML(html).addTo(map); }

      // truck stops, rest areas, weigh stations, truck parking (OpenStreetMap); shown from zoom 5.5
      var PL = {truckstop: ['#4fc38a', 'T', 'Truck stop'], rest: ['#7cc4ff', 'R', 'Rest area'],
                weigh: ['#c792ea', 'W', 'Weigh station / port of entry'], parking: ['#e8d36a', 'P', 'Truck parking']};
      map.addSource('places', {type: 'geojson', data: {type: 'FeatureCollection', features: (data.places || []).map(function (p) {
        return {type: 'Feature', geometry: {type: 'Point', coordinates: [p.lo, p.la]}, properties: {
          k: p.k, n: p.n, b: p.b || '', cap: p.cap || 0, sh: !!p.sh, cat: !!p.cat, closed: p.closed || '', src: p.src || '', osm: p.osm || ''}};
      })}});
      Object.keys(PL).forEach(function (k) {
        map.addLayer({id: 'pl-' + k, type: 'circle', source: 'places', minzoom: 5.5, filter: ['==', ['get', 'k'], k],
          layout: {visibility: k === 'parking' ? 'none' : 'visible'}, paint: {
          'circle-color': ['case', ['!=', ['get', 'closed'], ''], '#ff6b5e', PL[k][0]],
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 5.5, 5, 10, 10], 'circle-stroke-color': '#101418', 'circle-stroke-width': 1.5}}, 'events');
        map.addLayer({id: 'pl-' + k + '-t', type: 'symbol', source: 'places', minzoom: 7.5, filter: ['==', ['get', 'k'], k],
          layout: {visibility: k === 'parking' ? 'none' : 'visible', 'text-field': PL[k][1], 'text-size': 11,
            'text-font': ['Noto Sans Bold'], 'text-allow-overlap': true}, paint: {'text-color': '#101418'}}, 'events');
        map.on('click', 'pl-' + k, function (e) {
          if (e.originalEvent._done) return;
          var p = e.features[0].properties;
          var lines = ['<b>' + esc(p.n) + '</b>', esc(PL[p.k][2]) + (p.b && p.b !== p.n ? ' · ' + esc(p.b) : '')];
          if (p.closed) lines.push('<b style="color:#ff6b5e">Reported closed</b>: ' + esc(p.closed) + ' <span style="color:#8e9fae">(' + esc(p.src) + ')</span>');
          if (p.cap) lines.push('Truck spaces: about ' + esc(p.cap));
          if (p.cat) lines.push('Truck scale on site');
          if (p.sh) lines.push('Showers');
          lines.push('<span style="color:#8e9fae">From OpenStreetMap; may be out of date.</span>');
          popup(e.lngLat, lines.join('<br>'));
          e.originalEvent._done = true;
        });
        map.on('mouseenter', 'pl-' + k, function () { map.getCanvas().style.cursor = 'pointer'; });
        map.on('mouseleave', 'pl-' + k, function () { map.getCanvas().style.cursor = ''; });
      });
      Array.prototype.forEach.call(document.querySelectorAll('input[data-layer]'), function (cb) {
        cb.addEventListener('change', function () {
          var v = cb.checked ? 'visible' : 'none';
          map.setLayoutProperty('pl-' + cb.dataset.layer, 'visibility', v);
          map.setLayoutProperty('pl-' + cb.dataset.layer + '-t', 'visibility', v);
        });
      });

      // taps
      map.on('click', 'pass-dot', function (e) {
        var p = e.features[0].properties;
        popup(e.lngLat, '<b>' + esc(p.name) + '</b> · ' + esc(p.road) + '<br><b style="color:' + STATUS[p.status] + '">' + esc(p.status) + '</b><br>' +
          esc(p.why || '') + (p.why ? '<br>' : '') + 'Wind ' + esc(p.windText) + ', gusts ' + esc(p.gustText) +
          '<br><a href="' + base + 'passes/' + esc(p.slug) + '.html">Details</a>');
        e.preventDefault && e.preventDefault(); e.originalEvent._done = true;
      });
      map.on('click', 'events', function (e) {
        if (e.originalEvent._done) return;
        var p = e.features[0].properties;
        popup(e.lngLat, '<b>' + esc(LABEL[p.kind] || p.kind) + '</b> · ' + esc(p.road) + '<br>' + esc(p.text) + '<br><span style="color:#8e9fae">' + esc(p.src) + '</span>');
        e.originalEvent._done = true;
      });
      map.on('click', 'zones', function (e) {
        if (e.originalEvent._done) return;
        var p = e.features[0].properties;
        if (selected) {
          popup(e.lngLat, '<b>' + esc(p.event) + '</b><br>' + esc(p.area.length > 200 ? p.area.slice(0, 197) + '...' : p.area));
          e.originalEvent._done = true;
        }
      });
      map.on('click', 'states-hit', function (e) {
        if (e.originalEvent._done) return;
        var id = e.features[0].properties.id;
        if (id !== selected) select(id);
      });
      ['pass-dot', 'events', 'states-hit'].forEach(function (l) {
        map.on('mouseenter', l, function () { map.getCanvas().style.cursor = 'pointer'; });
        map.on('mouseleave', l, function () { map.getCanvas().style.cursor = ''; });
      });

      var selected = '';
      function select(id) {
        selected = id || '';
        if (pick) pick.value = selected;
        if (!selected) {
          map.getSource('mask').setData({type: 'FeatureCollection', features: []});
          map.fitBounds(WEST, {padding: 10});
          if (info) info.innerHTML = summary(null);
          return;
        }
        var g = stateGeom[selected];
        var world = [[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]];
        map.getSource('mask').setData({type: 'Feature', geometry: {type: 'Polygon', coordinates: [world].concat(rings(g))}});
        map.fitBounds(bbox(g), {padding: 24, duration: 900});
        if (info) info.innerHTML = summary(selected);
      }
      function summary(st) {
        var ev = data.events.filter(function (e) { return !st || e.s === st; });
        var count = function (k) { return ev.filter(function (e) { return e.k === k; }).length; };
        var al = data.alerts.filter(function (a) { return !st || a.states.indexOf(st) >= 0; });
        var ps = data.passes.filter(function (p) { return (!st || p.state === st) && p.status !== 'NO REPORTS' && p.status !== 'NO ROAD DATA'; });
        var name = st ? NAMES[st] : 'All western states';
        return '<b>' + esc(name) + '</b>: ' + count('closure') + ' closures, ' + count('chains') + ' chain controls, ' +
          count('crash') + ' crashes, ' + al.length + ' weather warnings, ' + ps.length + ' passes with something to watch.' +
          (st ? ' <a href="' + base + 'states/' + st.toLowerCase() + '.html">' + esc(NAMES[st]) + ' details</a>' : '');
      }
      startWind();
      if (pick) pick.addEventListener('change', function () { select(pick.value); });
      var back = document.getElementById('map-all');
      if (back) back.addEventListener('click', function () { select(''); });
      select(start);
    })();
  }).catch(function (err) {
    if (window.console) console.error(err);
    el.innerHTML = '<p style="padding:16px">The map could not load. The lists below still work.</p>';
  });
})();
