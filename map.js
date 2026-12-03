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

      // taps
      function popup(lngLat, html) { new maplibregl.Popup({maxWidth: '320px'}).setLngLat(lngLat).setHTML(html).addTo(map); }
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
