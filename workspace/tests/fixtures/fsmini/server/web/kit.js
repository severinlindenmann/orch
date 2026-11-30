/* fernscout-mini mockup kit: shared data loading, map, snake, privacy simulation.
   Every concept page uses this so they all show the same real data. */
(function () {
  const M = (window.Mini = {});

  /* ---------- data ---------- */
  const cache = {};
  M.index = () => cache.idx || (cache.idx = fetch(rel('data/index.json')).then(r => r.json()));
  M.trip = id => cache[id] || (cache[id] = fetch(rel(`data/trips/${id}.json`)).then(r => r.json()));
  M.plan = () => cache.plan || (cache.plan = fetch(rel('data/plan-2027.json')).then(r => r.json()));
  M.img = src => rel(src);
  function rel(p) { return (window.MINI_ROOT || '../') + p; }
  M.rel = rel;

  /* the "live" demo: we pretend this trip is happening now and the last day is today */
  M.LIVE_TRIP = 'thailand-2025';

  /* ---------- formatting ---------- */
  M.fmtDate = (d, opts = { day: 'numeric', month: 'short' }) =>
    new Date(d + 'T12:00:00').toLocaleDateString('de-CH', opts);
  M.fmtRange = (a, b) => `${M.fmtDate(a)} – ${M.fmtDate(b, { day: 'numeric', month: 'short', year: 'numeric' })}`;
  M.chf = n => 'CHF ' + Math.round(n).toLocaleString('de-CH');
  M.dayCost = e => (e.costs || []).reduce((s, c) => s + (c.amount || 0), 0);
  M.flag = cc => cc ? String.fromCodePoint(...[...cc.toUpperCase()].map(c => 0x1f1a5 + c.charCodeAt(0))) : '';
  M.nights = t => Math.round((new Date(t.to) - new Date(t.from)) / 864e5) + 1;

  /* transport modes: label, glyph, colour (snake segments), dashed? */
  M.MODES = {
    flight: { de: 'Flug', g: '✈', c: '#d13b2e', dash: '6 6' },
    plane: { de: 'Flug', g: '✈', c: '#d13b2e', dash: '6 6' },
    car: { de: 'Auto', g: '🚗', c: '#d13b2e' },
    taxi: { de: 'Taxi', g: '🚕', c: '#d13b2e' },
    bus: { de: 'Bus', g: '🚌', c: '#d13b2e' },
    train: { de: 'Zug', g: '🚆', c: '#d13b2e', dash: '1 5' },
    boat: { de: 'Boot', g: '⛴', c: '#2e6fd1', dash: '2 6' },
    ferry: { de: 'Fähre', g: '⛴', c: '#2e6fd1', dash: '2 6' },
    walk: { de: 'zu Fuss', g: '🚶', c: '#d13b2e', dash: '1 4' },
    on_foot: { de: 'zu Fuss', g: '🚶', c: '#d13b2e', dash: '1 4' },
    bike: { de: 'Velo', g: '🚲', c: '#d13b2e' },
    motorbike: { de: 'Töff', g: '🛵', c: '#d13b2e' },
  };
  M.mode = m => M.MODES[m] || { de: m || 'unterwegs', g: '•', c: '#d13b2e' };

  /* open-meteo WMO weather codes */
  M.weather = w => {
    if (!w) return null;
    const c = w.code;
    const [g, de] = c === 0 ? ['☀️', 'klar'] : c <= 2 ? ['🌤', 'heiter'] : c === 3 ? ['☁️', 'bedeckt'] :
      c <= 48 ? ['🌫', 'Nebel'] : c <= 57 ? ['🌦', 'Niesel'] : c <= 67 ? ['🌧', 'Regen'] :
      c <= 77 ? ['🌨', 'Schnee'] : c <= 82 ? ['🌧', 'Schauer'] : ['⛈', 'Gewitter'];
    return { g, de, max: Math.round(w.tempMax), min: Math.round(w.tempMin), rain: w.precipitation };
  };

  /* ---------- map (severin.io style: Leaflet + Natural Earth, no tiles) ---------- */
  M.palette = dark => dark
    ? { sea: '#0b0d10', land: '#1a1d24', line: '#2c313a', accent: '#ff6b5a', visited: 'rgba(255,107,90,.22)', bg: '#0f1115', text: '#e9ecf1' }
    : { sea: '#eef2f6', land: '#ffffff', line: '#d5dbe1', accent: '#d13b2e', visited: 'rgba(209,59,46,.14)', bg: '#ffffff', text: '#16181d' };

  let world;
  M.world = () => world || (world = fetch(rel('lib/countries-50m.json')).then(r => r.json())
    .then(t => topojson.feature(t, t.objects.countries)));

  /* ISO numeric → alpha2 for the countries we touch (enough for visited fills) */
  const N2A = { 764: 'TH', 348: 'HU', 620: 'PT', 752: 'SE', 724: 'ES', 250: 'FR', 276: 'DE', 380: 'IT', 756: 'CH', 826: 'GB', 300: 'GR', 376: 'IL', 56: 'BE', 246: 'FI', 40: 'AT', 704: 'VN', 116: 'KH', 418: 'LA', 458: 'MY', 702: 'SG', 360: 'ID', 392: 'JP', 410: 'KR', 156: 'CN', 604: 'PE', 152: 'CL', 32: 'AR', 68: 'BO', 218: 'EC', 170: 'CO', 484: 'MX', 840: 'US', 554: 'NZ', 36: 'AU', 608: 'PH', 524: 'NP', 356: 'IN', 144: 'LK', 496: 'MN' };

  /** Create a map in el. opts: {dark, visited:[cc], interactive, zoomControl} */
  M.map = async (el, opts = {}) => {
    const p = M.palette(opts.dark);
    el.style.background = p.sea;
    const map = L.map(el, {
      zoomSnap: 0.25, minZoom: 1, maxZoom: 12, attributionControl: false,
      zoomControl: opts.zoomControl !== false, scrollWheelZoom: !!opts.scrollZoom,
      dragging: opts.interactive !== false, touchZoom: opts.interactive !== false,
      doubleClickZoom: opts.interactive !== false, renderer: L.canvas({ padding: 0.5 }),
      worldCopyJump: false,
    }).setView([30, 20], 2);
    const geo = await M.world();
    const visited = new Set(opts.visited || []);
    L.geoJSON(geo, {
      style: f => ({
        color: p.line, weight: 0.8, fillOpacity: 1,
        fillColor: visited.has(N2A[+f.id]) ? mix(p) : p.land,
      }),
      interactive: false,
    }).addTo(map);
    map._mini = { p };
    return map;
  };
  function mix(p) { return p.accent === '#d13b2e' ? '#f9e1df' : '#3a2423'; }

  /** Build the ordered route of a trip: track segments if present, else entry coordinates.
      Returns [{pts:[[lat,lng]...], mode, day}] */
  M.route = trip => {
    if (trip.track && trip.track.length) {
      return trip.track.filter(s => s.pts.length > 1).map(s => ({ pts: s.pts, mode: s.mode || 'car', day: s.day }));
    }
    const stops = trip.entries.filter(e => e.ll);
    const segs = [];
    for (let i = 1; i < stops.length; i++) {
      const a = stops[i - 1].ll, b = stops[i].ll;
      if (Math.abs(a[0] - b[0]) < 1e-4 && Math.abs(a[1] - b[1]) < 1e-4) continue;
      const mode = (stops[i].transport && stops[i].transport.mode) || guessMode(a, b);
      segs.push({ pts: isFlight(mode) ? arc(a, b) : [a, b], mode, day: stops[i].date });
    }
    return segs;
  };
  const isFlight = m => m === 'flight' || m === 'plane';
  function guessMode(a, b) { return dist(a, b) > 600 ? 'flight' : 'car'; }
  function dist(a, b) {
    const R = 6371, r = Math.PI / 180, dl = (b[0] - a[0]) * r, dn = (b[1] - a[1]) * r;
    const h = Math.sin(dl / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(dn / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(h));
  }
  M.dist = dist;
  function arc(a, b, bend = 0.18, n = 40) {
    const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, dx = b[1] - a[1], dy = b[0] - a[0];
    const cx = mx + dx * bend, cy = my - dy * bend;
    const out = [];
    for (let i = 0; i <= n; i++) {
      const t = i / n, u = 1 - t;
      out.push([u * u * a[0] + 2 * u * t * cx + t * t * b[0], u * u * a[1] + 2 * u * t * cy + t * t * b[1]]);
    }
    return out;
  }
  M.arc = arc;
  M.km = segs => Math.round(segs.reduce((s, g) => s + g.pts.reduce((k, p, i) => i ? k + dist(g.pts[i - 1], p) : 0, 0), 0));

  /**
   * The snake: draws the route progressively, like a snake following the travellers.
   * snake.setProgress(0..1) or snake.play(ms). Head = pulsing dot with the transport glyph.
   */
  M.snake = (map, segs, opts = {}) => {
    const p = map._mini.p;
    const flat = [];
    segs.forEach((s, si) => s.pts.forEach((pt, i) => flat.push({ pt, si, first: i === 0 })));
    const total = flat.length;
    const lines = segs.map(s => L.polyline([], {
      color: opts.color || M.mode(s.mode).c || p.accent, weight: isFlight(s.mode) ? 2 : 3.2,
      opacity: 0.9, dashArray: M.mode(s.mode).dash, lineCap: 'round', lineJoin: 'round', interactive: false,
    }).addTo(map));
    const ghost = opts.ghost !== false ? segs.map(s => L.polyline(s.pts, {
      color: p.accent, weight: 1.5, opacity: 0.18, dashArray: '2 5', interactive: false,
    }).addTo(map)) : [];
    ghost.forEach(g => g.bringToBack());
    const head = L.marker(flat.length ? flat[0].pt : [0, 0], {
      icon: L.divIcon({ className: 'mini-head', html: '<span class="mini-pulse"></span><b></b>', iconSize: [30, 30], iconAnchor: [15, 15] }),
      interactive: false, zIndexOffset: 1000,
    });
    if (opts.head !== false && total) head.addTo(map);
    let raf, prog = 0;
    function set(x) {
      prog = Math.max(0, Math.min(1, x));
      const n = Math.max(1, Math.round(prog * total));
      const per = segs.map(() => []);
      for (let i = 0; i < n; i++) per[flat[i].si].push(flat[i].pt);
      lines.forEach((l, i) => l.setLatLngs(per[i]));
      const cur = flat[n - 1];
      if (cur) {
        head.setLatLng(cur.pt);
        const el = head.getElement();
        if (el) el.querySelector('b').textContent = M.mode(segs[cur.si].mode).g;
        if (opts.follow) map.panTo(cur.pt, { animate: false });
      }
      opts.onProgress && opts.onProgress(prog, cur && segs[cur.si]);
    }
    function play(ms = 6000, from = 0) {
      cancelAnimationFrame(raf);
      const t0 = performance.now();
      const step = t => {
        const x = from + (1 - from) * Math.min(1, (t - t0) / ms);
        set(easeInOut(x));
        if (x < 1) raf = requestAnimationFrame(step);
      };
      raf = requestAnimationFrame(step);
    }
    set(opts.start != null ? opts.start : 1);
    return { set, play, stop: () => cancelAnimationFrame(raf), get progress() { return prog; }, lines, head, segs };
  };
  const easeInOut = x => x < 0.5 ? 2 * x * x : 1 - (-2 * x + 2) ** 2 / 2;

  M.fit = (map, segs, pad = [30, 30]) => {
    const all = segs.flatMap(s => s.pts);
    if (all.length) map.fitBounds(L.latLngBounds(all), { padding: pad, maxZoom: 9 });
  };

  /** small stop dots for entries */
  M.stops = (map, entries, onClick) => {
    const p = map._mini.p;
    return entries.filter(e => e.ll).map(e => L.circleMarker(e.ll, {
      radius: 4.5, color: p.accent, weight: 2, fillColor: p.bg, fillOpacity: 1,
    }).addTo(map).on('click', () => onClick && onClick(e)));
  };

  /* ---------- privacy simulation (mockup only: localStorage, no server) ---------- */
  const K = 'fernscout-mini-demo';
  const st = () => JSON.parse(localStorage.getItem(K) || '{}');
  const save = s => localStorage.setItem(K, JSON.stringify(s));
  M.DEMO_GUEST_CODE = 'balaton';
  M.DEMO_PRIVATE_CODE = 'lavendel';
  M.guest = () => st().guest || null;               // {name, fp}
  M.isPrivate = () => !!st().priv;
  M.unlockGuest = (code, name) => {
    if (code.trim().toLowerCase() !== M.DEMO_GUEST_CODE) return false;
    const s = st(); s.guest = { name: name || 'Gast', fp: fingerprint(), since: Date.now() }; save(s); return true;
  };
  M.unlockPrivate = code => {
    if (code.trim().toLowerCase() !== M.DEMO_PRIVATE_CODE) return false;
    const s = st(); s.priv = true; save(s); return true;
  };
  M.lock = () => save({});
  M.comments = id => (st().comments || {})[id] || seedComments(id);
  M.addComment = (id, text) => {
    const s = st(); s.comments = s.comments || {};
    s.comments[id] = [...(s.comments[id] || seedComments(id)), { who: (s.guest || {}).name || 'Gast', text, at: Date.now() }];
    save(s);
  };
  function seedComments(id) {
    const h = [...id].reduce((a, c) => a + c.charCodeAt(0), 0);
    const pool = [
      { who: 'Mami', text: 'Wunderschön! Passt auf euch auf ❤️' },
      { who: 'Anikó', text: 'Nagyon szép! Hiányoztok 🥰' },
      { who: 'Lukas', text: 'Neid. Pures Neid. 😅' },
      { who: 'Grosi', text: 'Hesch dr Sunnecreme dabi?' },
      { who: 'Andreas', text: 'Das Essen sieht genial aus!' },
    ];
    return h % 3 === 0 ? [] : [pool[h % 5], pool[(h + 2) % 5]].slice(0, 1 + (h % 2)).map((c, i) => ({ ...c, at: Date.now() - (i + 1) * 36e5 * (h % 9 + 1) }));
  }
  function fingerprint() {
    const s = [navigator.userAgent, screen.width, screen.height, Intl.DateTimeFormat().resolvedOptions().timeZone, navigator.language].join('|');
    let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) | 0;
    return 'fp-' + (h >>> 0).toString(36);
  }
  M.ago = t => {
    const m = Math.round((Date.now() - t) / 6e4);
    return m < 60 ? `vor ${m} Min.` : m < 1440 ? `vor ${Math.round(m / 60)} Std.` : `vor ${Math.round(m / 1440)} Tagen`;
  };

  /* demo private content: mark some photos/days as "private" so the extra password has something to show */
  M.isHidden = (item, idx) => item.vis === 'private' || (idx % 7 === 5);

  /* ---------- shared CSS injected once ---------- */
  const css = `
  .mini-head{position:relative}
  .mini-head b{position:absolute;inset:4px;display:grid;place-items:center;background:#fff;border:2px solid #d13b2e;border-radius:50%;font-size:12px;line-height:1;box-shadow:0 2px 6px rgba(0,0,0,.25)}
  .mini-pulse{position:absolute;inset:0;border-radius:50%;background:rgba(209,59,46,.35);animation:miniPulse 1.8s ease-out infinite}
  @keyframes miniPulse{0%{transform:scale(.5);opacity:1}100%{transform:scale(1.6);opacity:0}}
  .leaflet-container{font:inherit}
  .mini-demo-bar{position:fixed;left:50%;bottom:10px;transform:translateX(-50%);z-index:9999;background:#16181d;color:#fff;border-radius:999px;padding:6px 8px 6px 14px;font:12px/1.2 -apple-system,system-ui,sans-serif;display:flex;gap:8px;align-items:center;box-shadow:0 6px 24px rgba(0,0,0,.3);white-space:nowrap}
  .mini-demo-bar a,.mini-demo-bar button{color:#fff;background:#2b2f37;border:0;border-radius:999px;padding:5px 10px;font:inherit;cursor:pointer;text-decoration:none}
  .mini-demo-bar .dot{width:8px;height:8px;border-radius:50%;background:#3ccf6e;display:inline-block}`;
  const s = document.createElement('style'); s.textContent = css; document.head.appendChild(s);

  /** floating "mockup" bar: back to overview + reset demo state */
  M.demoBar = (label) => {
    const b = document.createElement('div');
    b.className = 'mini-demo-bar';
    b.innerHTML = `<span class="dot"></span><span>Mockup · ${label}</span><a href="${rel('index.html')}">Übersicht</a><button>Zurücksetzen</button>`;
    b.querySelector('button').onclick = () => { M.lock(); location.reload(); };
    document.body.appendChild(b);
  };
})();

/* ================= r2 additions: override rough edges of the round-1 kit ================= */
(function () {
  const M = window.Mini;
  const N2A = { 764: 'TH', 348: 'HU', 620: 'PT', 752: 'SE', 724: 'ES', 250: 'FR', 276: 'DE', 380: 'IT', 756: 'CH', 826: 'GB', 300: 'GR', 376: 'IL', 56: 'BE', 246: 'FI', 40: 'AT', 704: 'VN', 156: 'CN', 158: 'TW', 604: 'PE', 392: 'JP', 484: 'MX', 188: 'CR' };
  const ACCENT = '#d13b2e';
  /* stand-in: CARTO light_all now answers with an API-key placeholder tile, so use OSM tiles, desaturated by CSS (real app: Protomaps/OpenFreeMap) */
  const TILES = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';

  /* mode -> Lucide icon name */
  M.modeIcon = m => ({ flight: 'plane', plane: 'plane', car: 'car', taxi: 'car-taxi-front', bus: 'bus', train: 'train-front',
    boat: 'ship', ferry: 'ship', walk: 'footprints', on_foot: 'footprints', bike: 'bike', motorbike: 'bike' }[m] || 'navigation');
  M.wxIcon = c => c == null ? 'cloud' : c === 0 ? 'sun' : c <= 2 ? 'cloud-sun' : c === 3 ? 'cloud' : c <= 48 ? 'cloud-fog' :
    c <= 57 ? 'cloud-drizzle' : c <= 67 ? 'cloud-rain' : c <= 77 ? 'cloud-snow' : c <= 82 ? 'cloud-rain' : 'cloud-lightning';
  M.wxText = c => c == null ? '' : c === 0 ? 'klar' : c <= 2 ? 'heiter' : c === 3 ? 'bedeckt' : c <= 48 ? 'Nebel' :
    c <= 57 ? 'Niesel' : c <= 67 ? 'Regen' : c <= 77 ? 'Schnee' : c <= 82 ? 'Schauer' : 'Gewitter';

  /* map: country shapes below, CARTO street tiles fade in from zoom 8, no emoji, no zoom buttons */
  M.map = async (el, opts = {}) => {
    el.style.background = '#eef2f6';
    const map = L.map(el, {
      zoomSnap: 0.25, minZoom: 1.5, maxZoom: 15, attributionControl: false, zoomControl: false,
      scrollWheelZoom: true, renderer: L.canvas({ padding: 0.5, tolerance: 8 }), worldCopyJump: false,
    }).setView([30, 20], 2);
    map.createPane('land').style.zIndex = 150;
    map.getPane('tilePane').style.zIndex = 250;
    const tp = map.getPane('tilePane');
    tp.style.opacity = 0; tp.style.transition = 'opacity .5s ease';
    const tiles = L.tileLayer(TILES, { minZoom: 7, maxZoom: 15, detectRetina: false, attribution: '© OpenStreetMap' }).addTo(map);
    L.control.attribution({ prefix: false, position: 'topright' }).addTo(map);
    const attr = el.querySelector('.leaflet-control-attribution');
    const fade = () => {
      const o = Math.max(0, Math.min(1, (map.getZoom() - 7.25) / 1.25));
      tp.style.opacity = o; if (attr) attr.style.opacity = o;
    };
    map.on('zoom zoomend', fade); fade();
    const geo = await M.world();
    const landR = L.canvas({ pane: 'land', padding: 0.5 });
    const state = { visited: new Set(opts.visited || []) };
    const land = L.geoJSON(geo, {
      pane: 'land', renderer: landR, interactive: false,
      style: f => ({ color: '#d5dbe1', weight: 0.8, fillOpacity: 1, fillColor: state.visited.has(N2A[+f.id]) ? '#fbebe8' : '#ffffff' }),
    }).addTo(map);
    map.setVisited = list => { state.visited = new Set(list || []); land.setStyle(land.options.style); };
    map._mini = { p: M.palette(false) };
    return map;
  };

  /* bounds of the trip region: stops near the median, so a flight from home does not zoom out */
  M.region = trip => {
    const pts = trip.entries.filter(e => e.ll).map(e => e.ll);
    if (!pts.length) return null;
    const med = a => { const s = [...a].sort((x, y) => x - y); return s[Math.floor(s.length / 2)]; };
    const c = [med(pts.map(p => p[0])), med(pts.map(p => p[1]))];
    let near = pts.filter(p => M.dist(p, c) < 1500);
    if (near.length < pts.length * 0.7) near = pts;
    return L.latLngBounds(near).pad(0.08);
  };

  /* the thread: per-day progress mapping, destroyable, head = white disc with Lucide transport icon */
  M.thread = (map, trip, opts = {}) => {
    const segs = M.route(trip).filter(s => s.pts && s.pts.length > 1);
    const info = []; let acc = 0;
    segs.forEach(s => {
      const start = acc, cum = [acc];
      for (let i = 1; i < s.pts.length; i++) { acc += M.dist(s.pts[i - 1], s.pts[i]); cum.push(acc); }
      info.push({ s, start, end: acc, cum });
    });
    const total = acc;
    const n = trip.entries.length;
    const dated = info.every(x => typeof x.s.day === 'string' && /^\d{4}-/.test(x.s.day));
    let ends = trip.entries.map((e, i) => {
      if (!dated) return n > 1 ? total * i / (n - 1) : total;
      let d = 0; info.forEach(x => { if (x.s.day <= e.date) d = x.end; }); return d;
    });
    ends = ends.map((d, i) => Math.max(d, i ? 0 : 0));
    for (let i = 1; i < n; i++) ends[i] = Math.max(ends[i], ends[i - 1]);
    if (n) ends[n - 1] = total;
    const flight = m => m === 'flight' || m === 'plane';
    const group = L.layerGroup().addTo(map);
    const ghosts = info.map(x => L.polyline(x.s.pts, { color: ACCENT, weight: 1.4, opacity: 0.2, dashArray: '2 5', interactive: false }).addTo(group));
    const lines = info.map(x => L.polyline([], {
      color: ACCENT, weight: flight(x.s.mode) ? 2.2 : 3.4, opacity: 0.95, dashArray: flight(x.s.mode) ? '7 7' : null,
      lineCap: 'round', lineJoin: 'round', interactive: false,
    }).addTo(group));
    const head = L.marker(info.length ? info[0].s.pts[0] : (trip.entries.find(e => e.ll) || { ll: [0, 0] }).ll, {
      icon: L.divIcon({ className: 'head', html: '<span class="pulse"></span><i class="disc"></i>', iconSize: [34, 34], iconAnchor: [17, 17] }),
      interactive: false, zIndexOffset: 1000,
    }).addTo(group);
    let curMode = null, dist = 0, day = 0, raf = 0;
    function setMode(m) {
      if (m === curMode) return; curMode = m;
      const d = head.getElement() && head.getElement().querySelector('.disc');
      if (d) d.innerHTML = Icon.svg(M.modeIcon(m), 15, 2.1);
    }
    function setDist(d) {
      dist = Math.max(0, Math.min(total, d));
      let pos = info.length ? info[0].s.pts[0] : head.getLatLng(), mode = info.length ? info[0].s.mode : 'car';
      info.forEach((x, i) => {
        if (dist <= x.start) { lines[i].setLatLngs([]); return; }
        if (dist >= x.end) { lines[i].setLatLngs(x.s.pts); pos = x.s.pts[x.s.pts.length - 1]; mode = x.s.mode; return; }
        const pts = []; let k = 0;
        while (k < x.cum.length - 1 && x.cum[k + 1] <= dist) { pts.push(x.s.pts[k]); k++; }
        pts.push(x.s.pts[k]);
        const a = x.s.pts[k], b = x.s.pts[k + 1], span = x.cum[k + 1] - x.cum[k] || 1, f = (dist - x.cum[k]) / span;
        const p = [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
        pts.push(p); lines[i].setLatLngs(pts); pos = p; mode = x.s.mode;
      });
      head.setLatLng(pos); setMode(mode);
      opts.onMove && opts.onMove(L.latLng(pos));
    }
    function setDay(x) {
      day = Math.max(0, Math.min(n - 1, x));
      const i = Math.floor(day), f = day - i;
      const a = ends[i] || 0, b = ends[Math.min(i + 1, n - 1)] || 0;
      setDist(a + (b - a) * f);
    }
    const ease = x => x < 0.5 ? 2 * x * x : 1 - (-2 * x + 2) ** 2 / 2;
    function tween(from, to, ms, onDay, done, easing) {
      cancelAnimationFrame(raf);
      if (ms <= 0 || from === to) { setDay(to); onDay && onDay(to); done && done(); return; }
      const t0 = performance.now();
      const step = t => {
        const k = Math.min(1, (t - t0) / ms), x = from + (to - from) * (easing ? ease(k) : k * (2 - k));
        setDay(x); onDay && onDay(x);
        if (k < 1) raf = requestAnimationFrame(step); else done && done();
      };
      raf = requestAnimationFrame(step);
    }
    const api = {
      setDay, get day() { return day; }, n, total, info,
      to: (x, ms = 380) => tween(day, x, ms),
      play: (ms, onDay, done) => tween(0, n - 1, ms, onDay, done, true),
      stop: () => cancelAnimationFrame(raf),
      destroy: () => { cancelAnimationFrame(raf); group.remove(); },
      headLatLng: () => head.getLatLng(),
    };
    setDay(opts.start != null ? opts.start : n - 1);
    return api;
  };

  /* small stop dots */
  M.dots = (map, entries, onClick) => {
    const g = L.layerGroup().addTo(map), seen = [];
    entries.forEach((e, i) => {
      if (!e.ll || seen.some(p => M.dist(p, e.ll) < 0.4)) return; seen.push(e.ll);
      L.circleMarker(e.ll, { radius: 3.6, color: ACCENT, weight: 1.6, fillColor: '#fff', fillOpacity: 1 })
        .addTo(g).on('click', () => onClick && onClick(i));
    });
    return g;
  };
})();

/* lib/icons.js stores each icon with its own unclosed <svg ...> opener: keep only the inner paths */
(function () {
  const raw = Icon.svg.bind(Icon);
  Icon.svg = (n, s = 18, w = 1.75) => {
    const p = (Icon.paths[n] || Icon.paths['map-pin']).replace(/^\s*<svg[^>]*>/, '').replace(/<\/svg>\s*$/, '');
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${p}</svg>`;
  };
})();
