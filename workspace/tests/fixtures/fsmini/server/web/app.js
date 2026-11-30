/* fernscout-mini r2: one calm design. The map is the page, scrolling is time, rows are the logbook. */
(async function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const I = (n, s = 18, w = 1.75) => Icon.svg(n, s, w);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  /* no emoji anywhere: strip them from every piece of content text */
  const EMO = /[\p{Extended_Pictographic}\u{1F1E6}-\u{1F1FF}️‍]/gu;
  const clean = s => esc(String(s == null ? '' : s).replace(EMO, '').replace(/[ \t]{2,}/g, ' ').trim());
  const TODAY = '2026-11-28', DELAY_H = 6, LIVE = Mini.LIVE_TRIP;
  const desktop = () => matchMedia('(min-width:900px)').matches;

  /* ---------- state ---------- */
  const KEY = 'fernscout-mini-r2';
  const defaults = () => ({ guest: null, lang: 'de', local: false, as: 'guest', synced: false, likes: {}, comments: {}, seen: {} });
  let S = defaults();
  try { S = { ...defaults(), ...JSON.parse(localStorage.getItem(KEY) || '{}') }; } catch (e) {}
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) {} };
  const q = new URLSearchParams(location.search);
  if (q.get('local') === '1') { S.local = true; save(); }
  const access = () => S.local ? S.as : (S.guest ? 'guest' : 'public');
  const isGuest = () => access() === 'guest';
  const myName = () => (S.guest && S.guest.name) || 'Sevi';
  /* the visitor's last visit: entries after this date are new */
  const LAST_VISIT = '2025-09-11';

  /* ---------- formatting ---------- */
  const loc = () => S.lang === 'en' ? 'en-GB' : 'de-CH';
  const fd = (d, o) => new Date(d + 'T12:00:00').toLocaleDateString(loc(), o || { day: 'numeric', month: 'short' });
  const fdl = d => fd(d, { weekday: 'short', day: 'numeric', month: 'short' });
  const chf = n => 'CHF ' + Math.round(n).toLocaleString('de-CH');
  const chf2 = n => n.toLocaleString('de-CH', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const num = n => Math.round(n).toLocaleString('de-CH');
  const rangeTxt = t => `${fd(t.from)} – ${fd(t.to, { day: 'numeric', month: 'short', year: 'numeric' })}`;
  const title = e => clean(S.lang === 'en' && e.title_en ? e.title_en : e.title);
  const body = e => clean(S.lang === 'en' && e.text_en ? e.text_en : e.text);
  const placeShort = e => clean((e.place || '').split(',')[0]);
  const COUNTRY = { CH: 'Schweiz', TH: 'Thailand' };

  /* ---------- sun (NOAA) ---------- */
  function sunTimes(lat, lon, dateStr, tz) {
    const r = Math.PI / 180, [y, m, d] = dateStr.split('-').map(Number);
    const jd = Date.UTC(y, m - 1, d, 12) / 864e5 + 2440587.5, jc = (jd - 2451545) / 36525;
    const L0 = (280.46646 + jc * (36000.76983 + jc * 0.0003032)) % 360;
    const Mn = 357.52911 + jc * (35999.05029 - 0.0001537 * jc);
    const ec = 0.016708634 - jc * (0.000042037 + 0.0000001267 * jc);
    const C = Math.sin(Mn * r) * (1.914602 - jc * (0.004817 + 0.000014 * jc)) + Math.sin(2 * Mn * r) * (0.019993 - 0.000101 * jc) + Math.sin(3 * Mn * r) * 0.000289;
    const om = 125.04 - 1934.136 * jc, app = L0 + C - 0.00569 - 0.00478 * Math.sin(om * r);
    const ob = 23 + (26 + (21.448 - jc * (46.815 + jc * (0.00059 - jc * 0.001813))) / 60) / 60 + 0.00256 * Math.cos(om * r);
    const decl = Math.asin(Math.sin(ob * r) * Math.sin(app * r)) / r;
    const yy = Math.tan(ob * r / 2) ** 2;
    const eq = 4 * (yy * Math.sin(2 * L0 * r) - 2 * ec * Math.sin(Mn * r) + 4 * ec * yy * Math.sin(Mn * r) * Math.cos(2 * L0 * r) - 0.5 * yy * yy * Math.sin(4 * L0 * r) - 1.25 * ec * ec * Math.sin(2 * Mn * r)) / r;
    const cosH = Math.cos(90.833 * r) / (Math.cos(lat * r) * Math.cos(decl * r)) - Math.tan(lat * r) * Math.tan(decl * r);
    if (Math.abs(cosH) > 1) return null;
    const ha = Math.acos(cosH) / r, noon = 720 - 4 * lon - eq, base = Date.UTC(y, m - 1, d);
    const f = min => new Date(base + min * 6e4).toLocaleTimeString('de-CH', { hour: '2-digit', minute: '2-digit', timeZone: tz || 'UTC' });
    return { rise: f(noon - ha * 4), set: f(noon + ha * 4) };
  }
  const CO2 = { flight: 150, plane: 150, car: 90, taxi: 120, bus: 30, train: 15, boat: 120, ferry: 120, motorbike: 70, bike: 0, walk: 0, on_foot: 0 };
  const MODE_DE = { flight: 'Flug', plane: 'Flug', car: 'Auto', taxi: 'Taxi', bus: 'Bus', train: 'Zug', boat: 'Boot', ferry: 'Fähre', walk: 'zu Fuss', on_foot: 'zu Fuss', bike: 'Velo', motorbike: 'Töff' };

  /* ---------- map ---------- */
  const mapEl = $('#map');
  const map = await Mini.map(mapEl, {});
  function asLive(t) {
    if (t.id !== LIVE) return t;
    const e = t.entries.slice();
    while (e.length > 1 && e[e.length - 1].cc === 'CH') e.pop();
    return { ...t, entries: e, track: null, to: e[e.length - 1].date };
  }
  let TRIP = null, thread = null, dots = null, worldLayer = null, planLayer = null, replaying = false;
  let mapMode = 'trip'; // trip | world | plan
  let curIdx = 0, tab = 'days', openIdx = -1, tripMode = 'list';
  let ignoreUntil = 0, INDEX = null, PLAN = null, ALL = null;

  function pads() {
    const mr = mapEl.getBoundingClientRect(), pr = $('#panel').getBoundingClientRect();
    if (desktop()) return { tl: [40, 60], br: [Math.round(mr.right - pr.left) + 30, 120] };
    return { tl: [28, 56], br: [28, Math.max(30, Math.round(mr.bottom - pr.top) + 56)] };
  }
  function fitB(b, o = {}) {
    if (!b) return; const p = pads();
    map.fitBounds(b, { paddingTopLeft: p.tl, paddingBottomRight: p.br, maxZoom: o.maxZoom || 9, animate: o.animate !== false });
  }
  function ensureVisible(ll, force) {
    const p = pads(), sz = map.getSize(), pt = map.latLngToContainerPoint(ll);
    const x0 = p.tl[0], y0 = p.tl[1], x1 = sz.x - p.br[0], y1 = sz.y - p.br[1];
    if (!force && pt.x > x0 && pt.x < x1 && pt.y > y0 && pt.y < y1) return;
    map.panBy([pt.x - (x0 + x1) / 2, pt.y - (y0 + y1) / 2], { animate: !replaying, duration: 0.5 });
  }
  const clearOverlays = () => {
    [worldLayer, planLayer].forEach(l => l && l.remove()); worldLayer = planLayer = null;
    if (thread) { thread.destroy(); thread = null; } if (dots) { dots.remove(); dots = null; }
  };

  function drawPlan(strong) {
    const g = L.layerGroup().addTo(map), pts = PLAN.map(s => [s.lat, s.lon]);
    for (let i = 1; i < pts.length; i++) {
      const far = Mini.dist(pts[i - 1], pts[i]) > 400;
      L.polyline(far ? Mini.arc(pts[i - 1], pts[i], 0.12, 30) : [pts[i - 1], pts[i]],
        { color: '#d13b2e', weight: strong ? 1.8 : 1.3, opacity: strong ? 0.55 : 0.32, dashArray: '3 7', interactive: false }).addTo(g);
    }
    PLAN.forEach(s => L.circleMarker([s.lat, s.lon], { radius: strong ? 3.5 : 2.4, color: '#d13b2e', weight: 1.2, fillColor: '#fff', fillOpacity: 1, opacity: strong ? 0.7 : 0.45 })
      .bindTooltip(clean(s.n), { direction: 'top', offset: [0, -4] }).addTo(g));
    return g;
  }

  async function showTrip(animateIn) {
    clearOverlays(); mapMode = 'trip';
    map.setVisited(TRIP.countries || []);
    dots = Mini.dots(map, TRIP.entries, i => { selectDay(i, true); });
    thread = Mini.thread(map, TRIP, { start: TRIP.entries.length - 1, onMove: ll => { if (thread && thread._follow) ensureVisible(ll); } });
    thread._follow = false;
    fitB(Mini.region(TRIP), { animate: false });
    if (TRIP.id === LIVE) { PLAN && (planLayer = drawPlan(false)); }
    setPlayIcon(false);
    if (animateIn && !matchMedia('(prefers-reduced-motion:reduce)').matches) replay(); else updateDayUI(TRIP.entries.length - 1, true);
  }
  async function showWorld() {
    clearOverlays(); mapMode = 'world';
    ALL = ALL || await Promise.all(INDEX.trips.map(t => Mini.trip(t.id)));
    if (mapMode !== 'world') return;
    map.setVisited([...new Set(INDEX.trips.flatMap(t => t.countries || []))]);
    worldLayer = L.layerGroup().addTo(map);
    const all = [];
    ALL.forEach(t => {
      const st = t.entries.filter(e => e.ll).map(e => e.ll); if (st.length < 1) return; all.push(...st);
      let pts = [];
      st.forEach((p, i) => { if (!i) { pts.push(p); return; } pts.push(...(Mini.dist(st[i - 1], p) > 600 ? Mini.arc(st[i - 1], p, 0.18, 24) : [p])); });
      if (pts.length < 2) pts = [pts[0], [pts[0][0] + 0.02, pts[0][1] + 0.02]];
      const ln = L.polyline(pts, { color: '#d13b2e', weight: 1.6, opacity: 0.55, lineJoin: 'round', interactive: true, bubblingMouseEvents: false }).addTo(worldLayer);
      ln.bindTooltip(clean(t.title), { sticky: true });
      ln.on('mouseover', () => ln.setStyle({ weight: 3.4, opacity: 0.95 })).on('mouseout', () => ln.setStyle({ weight: 1.6, opacity: 0.55 }));
      ln.on('click', () => { openTrip(t.id); });
    });
    planLayer = drawPlan(false);
    fitB(L.latLngBounds(all.concat(PLAN.map(s => [s.lat, s.lon]))), { maxZoom: 5 });
  }
  function showPlan() {
    clearOverlays(); mapMode = 'plan'; map.setVisited([]);
    planLayer = drawPlan(true);
    fitB(L.latLngBounds(PLAN.map(s => [s.lat, s.lon])), { maxZoom: 5 });
  }

  /* ---------- play / replay ---------- */
  function setPlayIcon(on) { replaying = on; $('#replay').innerHTML = I(on ? 'pause' : 'play', 20, 2); $('#replay').setAttribute('aria-label', on ? 'Anhalten' : 'Route abspielen'); }
  function replay() {
    if (!thread || mapMode !== 'trip') return;
    if (replaying) { thread.stop(); setPlayIcon(false); return; }
    setPlayIcon(true); thread._follow = true;
    thread.play(Math.min(6000, 2000 + TRIP.entries.length * 150), x => updateDayUI(x, false), () => { setPlayIcon(false); if (thread) { thread._follow = false; updateDayUI(TRIP.entries.length - 1, true); } fitB(Mini.region(TRIP)); });
  }
  $('#replay').onclick = replay;
  $('#fit').innerHTML = I('globe', 18) + 'Ganze Route';
  $('#fit').onclick = () => {
    if (mapMode !== 'trip') return;
    const b = L.latLngBounds(thread.info.flatMap(x => x.s.pts).concat(TRIP.entries.filter(e => e.ll).map(e => e.ll)));
    fitB(b, { maxZoom: 8 });
  };

  /* ---------- selecting a day (scroll = time) ---------- */
  function updateDayUI(x, immediate) {
    const n = TRIP.entries.length, i = Math.max(0, Math.min(n - 1, Math.round(x)));
    if (i !== curIdx || immediate) {
      curIdx = i;
      $$('.row').forEach(r => r.classList.toggle('cur', +r.dataset.i === i));
      $('#dayno').textContent = `Tag ${i + 1} von ${n}`;
    }
    const f = n > 1 ? x / (n - 1) : 1;
    $('#scrubFill').style.width = f * 100 + '%'; $('#scrubHandle').style.left = f * 100 + '%';
  }
  function selectDay(i, scrollList) {
    if (!thread) return;
    if (replaying) { thread.stop(); setPlayIcon(false); }
    thread._follow = true; thread.to(i, 420); setTimeout(() => thread && (thread._follow = false), 600);
    updateDayUI(i, true);
    const e = TRIP.entries[i];
    if (e && e.ll) ensureVisible(e.ll);
    if (scrollList) { ignoreUntil = performance.now() + 800; setTab('days'); const r = $('#d' + i); if (r) $('#pbody').scrollTo({ top: r.offsetTop - 4, behavior: 'smooth' }); }
  }

  /* ---------- header ---------- */
  function renderHead() {
    document.body.dataset.mode = mapMode;
    const world = mapMode === 'world', plan = mapMode === 'plan';
    $('#title').textContent = world ? 'Alle Reisen' : plan ? 'Weltreise 2027' : TRIP.title;
    $('#range').textContent = world ? `${INDEX.trips.length} Reisen seit 2018` : plan ? planRange() : `${rangeTxt(TRIP)}, ${TRIP.entries.length} Tage`;
    $('#dayno').style.display = world || plan ? 'none' : '';
    $$('#langSeg button').forEach(b => b.classList.toggle('on', b.dataset.l === S.lang));
    $$('#tabs button').forEach(b => { const on = b.dataset.t === tab; b.classList.toggle('on', on); b.setAttribute('aria-selected', on); });
    const a = $('#acc');
    if (S.local) { a.hidden = true; } else {
      a.hidden = false;
      a.innerHTML = S.guest ? `${I('map-pin', 16)}${esc(S.guest.name)}` : `${I('lock', 16)}Gast`;
      a.title = S.guest ? 'Abmelden' : 'Als Gast anmelden';
    }
    renderNow();
  }
  function planRange() { return `ab 1. März 2027, in ${daysTo('2027-03-01')} Tagen`; }
  const daysTo = d => Math.round((new Date(d + 'T12:00:00') - new Date(TODAY + 'T12:00:00')) / 864e5);
  function renderNow() {
    const el = $('#now');
    if (mapMode !== 'trip' || TRIP.id !== LIVE) { el.innerHTML = ''; el.style.display = 'none'; return; }
    el.style.display = '';
    if (!isGuest()) { el.innerHTML = `<div class="lock">${I('lock', 16)}<span>Position nur für Gäste</span></div>`; return; }
    const e = TRIP.entries[TRIP.entries.length - 1], w = e.weather, tz = e.tz || 'Europe/Zurich';
    const time = new Date().toLocaleTimeString('de-CH', { hour: '2-digit', minute: '2-digit', timeZone: tz });
    el.innerHTML = `<div class="l1"><span class="dot"></span><b>Jetzt</b><span>${clean(e.place.split(',')[0])}</span><span>${time}</span>` +
      (w ? `<span class="w">${I(Mini.wxIcon(w.code), 16)}${Math.round(w.tempMax)}° ${Mini.wxText(w.code)}</span>` : '') +
      `</div><div class="l2">vor ${DELAY_H} Std., ${DELAY_H} Std. verzögert</div>`;
  }

  /* ---------- tabs ---------- */
  function setTab(t) {
    if (tab === t && !(t !== 'trips' && mapMode !== 'trip')) { renderTab(); renderHead(); return; }
    tab = t;
    if (t !== 'trips' && mapMode !== 'trip') { showTrip(false).then(() => { renderHead(); renderTab(); }); return; }
    renderHead(); renderTab();
  }
  $$('#tabs button').forEach(b => b.onclick = () => setTab(b.dataset.t));
  function renderTab() {
    const pb = $('#pbody'); pb.scrollTop = 0;
    if (tab === 'days') renderDays(); else if (tab === 'budget') renderBudget(); else renderTrips();
  }

  /* ---------- days (logbook) ---------- */
  const isNew = e => TRIP.id === LIVE && e.date > LAST_VISIT && !S.seen[e.id];
  function renderDays(keepScroll) {
    const pb = $('#pbody'), st = pb.scrollTop, E = TRIP.entries;
    pb.innerHTML = E.map((e, i) => rowHTML(e, i)).join('');
    $$('.rowhead', pb).forEach(h => h.onclick = () => toggleRow(+h.closest('.row').dataset.i));
    if (openIdx >= 0 && E[openIdx]) fillRow(openIdx, true);
    updateDayUI(curIdx, true);
    ignoreUntil = performance.now() + 300;
    if (keepScroll) pb.scrollTop = st; else pb.scrollTop = pb.scrollHeight;
  }
  function rowHTML(e, i) {
    const w = Mini.weather(e.weather), tm = e.transport && e.transport.mode, cost = Mini.dayCost(e), n = (e.media || []).length;
    const d = new Date(e.date + 'T12:00:00');
    return `<article class="row" id="d${i}" data-i="${i}"><button class="rowhead" aria-expanded="false">
      <span class="rd"><b>${d.getDate()}</b><small>${d.toLocaleDateString(loc(), { month: 'short' }).replace('.', '')}</small></span>
      <span class="rm"><span class="rt"><span>${title(e)}</span>${isNew(e) ? '<i class="new" title="Neu seit deinem letzten Besuch" aria-label="Neu seit deinem letzten Besuch"></i>' : ''}</span>
      <span class="rp">${placeShort(e)}${e.cc ? ', ' + esc(e.cc) : ''}</span>
      <span class="rn"><span class="wx">${w ? I(Mini.wxIcon(e.weather.code), 16) + w.max + '°' : ''}</span><span class="tr">${tm ? I(Mini.modeIcon(tm), 16) : ''}</span><span class="ch">${cost ? chf(cost) : ''}</span><span class="ph">${n ? n + (n === 1 ? ' Foto' : ' Fotos') : ''}</span></span></span>
    </button><div class="rowbody" hidden></div></article>`;
  }
  function toggleRow(i) {
    const was = openIdx; if (was >= 0) closeRow(was);
    if (was === i) { openIdx = -1; return; }
    openIdx = i; fillRow(i); selectDay(i, false);
    const e = TRIP.entries[i]; if (!S.seen[e.id]) { S.seen[e.id] = 1; save(); const dot = $('#d' + i + ' .new'); dot && dot.remove(); }
    ignoreUntil = performance.now() + 900; const r = $('#d' + i); setTimeout(() => $('#pbody').scrollTo({ top: r.offsetTop - 4, behavior: 'smooth' }), 30);
  }
  function closeRow(i) { const r = $('#d' + i); if (!r) return; $('.rowbody', r).hidden = true; $('.rowhead', r).setAttribute('aria-expanded', 'false'); }
  function fillRow(i, quiet) {
    const e = TRIP.entries[i], r = $('#d' + i), bd = $('.rowbody', r); if (!r) return;
    $('.rowhead', r).setAttribute('aria-expanded', 'true');
    const media = e.media || [];
    let h = '';
    if (media.length) h += `<div class="strip">${media.map((m, k) => `<button data-k="${k}" aria-label="Foto ${k + 1} öffnen"><img loading="lazy" src="${Mini.img(m.src)}" alt=""></button>`).join('')}</div>`;
    h += `<div class="txt">${body(e)}</div>`;
    if (S.lang === 'hu') h += `<div class="note">nicht übersetzt</div>`;
    h += details(e, i);
    if (isGuest()) h += social(e);
    bd.innerHTML = h; bd.hidden = false;
    $$('.strip button', bd).forEach(b => b.onclick = ev => { ev.stopPropagation(); lightbox(media, +b.dataset.k); });
    const lk = $('.like', bd); if (lk) lk.onclick = () => { S.likes[e.id] = !S.likes[e.id]; save(); lk.outerHTML = likeHTML(e); fillLike(bd, e); };
    fillLike(bd, e);
    const f = $('form', bd);
    if (f) f.onsubmit = ev => {
      ev.preventDefault(); const inp = $('input', f), t = inp.value.trim(); if (!t) return;
      const list = comments(e); list.push({ who: myName(), text: t, at: Date.now() }); S.comments[e.id] = list; save();
      fillRow(i);
    };
  }
  function fillLike(bd, e) { const lk = $('.like', bd); if (lk) lk.onclick = () => { S.likes[e.id] = !S.likes[e.id]; save(); const b = $('.acts', bd); b.innerHTML = likeHTML(e); fillLike(bd, e); }; }
  function details(e, i) {
    let h = '';
    if (e.ll) {
      const s = sunTimes(e.ll[0], e.ll[1], e.date, e.tz);
      if (s) h += `<div>${I('sunrise', 16)}<span>Sonnenaufgang ${s.rise}, Sonnenuntergang ${s.set}</span></div>`;
    }
    const t = e.transport;
    if (t && t.mode) {
      let prev = null; for (let k = i - 1; k >= 0; k--) if (TRIP.entries[k].ll) { prev = TRIP.entries[k].ll; break; }
      const km = prev && e.ll ? Mini.dist(prev, e.ll) : 0;
      const co2 = km >= 3 ? ` ca. ${num(km * (CO2[t.mode] || 0) / 1000)} kg CO₂ pro Person` : '';
      h += `<div>${I(Mini.modeIcon(t.mode), 16)}<span>${MODE_DE[t.mode] || t.mode}${t.from ? ', ' + clean(t.from) + ' nach ' + clean(t.to) : ''}${km >= 3 ? ', ' + num(km) + ' km,' + co2 : ''}</span></div>`;
    }
    if ((e.costs || []).length) h += `<div>${I('wallet', 16)}<div class="costs">${e.costs.map(c => `<div><span>${clean(c.label)}</span><span>${chf2(c.amount)}</span></div>`).join('')}</div></div>`;
    return h ? `<div class="det">${h}</div>` : '';
  }
  const seedC = id => {
    const h = [...id].reduce((a, c) => a + c.charCodeAt(0), 0);
    const pool = [['Mami', 'Wunderschön, passt auf euch auf.'], ['Anikó', 'Nagyon szép, hiányoztok.'], ['Lukas', 'Neid. Pures Neid.'], ['Grosi', 'Hesch dr Sunnecreme dabi?'], ['Andreas', 'Das sieht genial aus.']];
    if (h % 3 === 0) return [];
    return [pool[h % 5], pool[(h + 2) % 5]].slice(0, 1 + (h % 2)).map(([who, text], k) => ({ who, text, at: Date.now() - (k + 1) * 36e5 * (h % 9 + 2) }));
  };
  const comments = e => S.comments[e.id] || (S.comments[e.id] = seedC(e.id));
  const ago = t => { const m = Math.max(1, Math.round((Date.now() - t) / 6e4)); return m < 60 ? `vor ${m} Min.` : m < 1440 ? `vor ${Math.round(m / 60)} Std.` : `vor ${Math.round(m / 1440)} Tagen`; };
  const likeCount = e => ([...e.id].reduce((a, c) => a + c.charCodeAt(0), 0) % 5) + (S.likes[e.id] ? 1 : 0);
  const likeHTML = e => `<button class="like ${S.likes[e.id] ? 'on' : ''}" aria-pressed="${!!S.likes[e.id]}" aria-label="Gefällt mir">${I('heart', 18, 1.9)}<span>${likeCount(e)}</span></button>`;
  function social(e) {
    const cs = comments(e);
    return `<div class="acts">${likeHTML(e)}</div><div class="cm">${cs.map(c => `<div class="c"><b>${esc(c.who)}</b>${clean(c.text)} <small>${ago(c.at)}</small></div>`).join('')}
      <form><input type="text" placeholder="Kommentar schreiben" aria-label="Kommentar schreiben" maxlength="300"><button class="btn dark" type="submit">Senden</button></form></div>`;
  }

  /* scroll = time */
  let raf = 0;
  $('#pbody').addEventListener('scroll', () => {
    if (performance.now() < ignoreUntil || tab !== 'days' || !thread || mapMode !== 'trip' || raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0; const pb = $('#pbody'), rows = $$('.row', pb), top = pb.getBoundingClientRect().top;
      let idx = rows.length - 1;
      if (pb.scrollTop + pb.clientHeight < pb.scrollHeight - 6) idx = Math.max(0, rows.findIndex(r => r.getBoundingClientRect().bottom > top + 70));
      if (idx === curIdx || idx < 0) return;
      if (replaying) { thread.stop(); setPlayIcon(false); }
      thread._follow = true; thread.to(idx, 380); setTimeout(() => thread && (thread._follow = false), 520);
      updateDayUI(idx, true);
    });
  }, { passive: true });

  /* ---------- budget ---------- */
  function renderBudget() {
    const pb = $('#pbody');
    if (!isGuest()) { pb.innerHTML = `<div class="bud lockbox"><div class="lockline">${I('lock', 18)}<span>Das Budget sehen nur Gäste.</span></div><button class="btn dark" id="goGate">Als Gast anmelden</button></div>`; $('#goGate').onclick = openGate; return; }
    const E = TRIP.entries, tot = E.reduce((s, e) => s + Mini.dayCost(e), 0), plan = TRIP.budget && TRIP.budget.total, days = (TRIP.budget && TRIP.budget.days) || E.length;
    const per = E.map(Mini.dayCost), perPlan = plan ? plan / days : 0;
    const cum = []; per.reduce((s, v, i) => (cum[i] = s + v), 0);
    const CAT = { flights: 'Flüge', accommodation: 'Unterkunft', food: 'Essen', activities: 'Aktivitäten', transport: 'Transport', other: 'Sonstiges' };
    const cats = {}; E.forEach(e => (e.costs || []).forEach(c => cats[c.category] = (cats[c.category] || 0) + c.amount));
    const catRows = Object.entries(cats).sort((a, b) => b[1] - a[1]);
    let h = `<div class="bud"><div class="big">${chf(tot)}${plan ? `<small>von ${chf(plan)}</small>` : ''}</div>`;
    if (plan) h += `<div class="bar"><i style="width:${Math.min(100, tot / plan * 100)}%"></i></div><div class="muted" style="font-size:13.5px">${Math.round(tot / plan * 100)} % verbraucht, pro Tag ${chf(tot / E.length)}, Plan ${chf(perPlan)}</div>`;
    h += `<h3>Verlauf</h3>${lineChart(cum, plan, E)}<h3>Pro Tag</h3>${barChart(per, perPlan, E)}<h3>Kategorien</h3>`;
    h += catRows.map(([k, v]) => `<div class="cat"><span>${CAT[k] || k}</span><span class="b"><i style="width:${v / catRows[0][1] * 100}%"></i></span><span class="v">${num(v)}</span></div>`).join('');
    /* per country and place */
    const byC = {};
    E.forEach(e => { const c = e.country || e.cc || '?', p = placeShort(e) || '?'; const o = byC[c] = byC[c] || { days: 0, cost: 0, places: {} }; const cost = Mini.dayCost(e); o.days++; o.cost += cost; const pl = o.places[p] = o.places[p] || { days: 0, cost: 0 }; pl.days++; pl.cost += cost; });
    h += `<h3>Länder und Orte</h3><table><tr><th></th><th>Tage</th><th>CHF</th></tr>`;
    Object.entries(byC).sort((a, b) => b[1].cost - a[1].cost).forEach(([c, o]) => {
      h += `<tr class="c"><td>${clean(c)}</td><td>${o.days}</td><td>${num(o.cost)}</td></tr>`;
      Object.entries(o.places).filter(([, p]) => p.cost > 0).sort((a, b) => b[1].cost - a[1].cost).slice(0, 4).forEach(([p, v]) => { h += `<tr class="p"><td>${esc(p)}</td><td>${v.days}</td><td>${num(v.cost)}</td></tr>`; });
    });
    pb.innerHTML = h + '</table></div>';
  }
  function lineChart(cum, plan, E) {
    const W = 340, H = 130, pl = 34, pr = 6, pt = 8, pb = 18, max = Math.max(plan || 0, cum[cum.length - 1] || 1) * 1.04, n = cum.length;
    const X = i => pl + (n > 1 ? i / (n - 1) : 1) * (W - pl - pr), Y = v => pt + (1 - v / max) * (H - pt - pb);
    let s = `<svg class="ch" viewBox="0 0 ${W} ${H}" role="img" aria-label="Ausgaben im Verlauf">`;
    [0, 0.5, 1].forEach(f => { const v = max * f; s += `<line x1="${pl}" x2="${W - pr}" y1="${Y(v)}" y2="${Y(v)}" stroke="#e7e5e1"/><text class="ax" x="${pl - 6}" y="${Y(v) + 3.5}" text-anchor="end">${num(v / 100) * 100}</text>`; });
    if (plan) s += `<line x1="${X(0)}" y1="${Y(0)}" x2="${X(n - 1)}" y2="${Y(plan)}" stroke="#6b7079" stroke-dasharray="4 4"/>`;
    s += `<polyline fill="none" stroke="#16181d" stroke-width="2" stroke-linejoin="round" points="${cum.map((v, i) => `${X(i)},${Y(v)}`).join(' ')}"/>`;
    s += `<text class="ax" x="${pl}" y="${H - 3}">${fd(E[0].date)}</text><text class="ax" x="${W - pr}" y="${H - 3}" text-anchor="end">${fd(E[n - 1].date)}</text></svg>`;
    return s;
  }
  function barChart(per, planDay, E) {
    const W = 340, H = 110, pl = 34, pr = 6, pt = 8, pb = 18, max = Math.max(planDay * 1.1, ...per, 1), n = per.length, bw = (W - pl - pr) / n;
    const Y = v => pt + (1 - v / max) * (H - pt - pb);
    let s = `<svg class="ch" viewBox="0 0 ${W} ${H}" role="img" aria-label="Ausgaben pro Tag">`;
    s += `<line x1="${pl}" x2="${W - pr}" y1="${Y(0)}" y2="${Y(0)}" stroke="#e7e5e1"/>`;
    per.forEach((v, i) => { if (v > 0) s += `<rect x="${pl + i * bw + bw * 0.18}" width="${bw * 0.64}" y="${Y(v)}" height="${Y(0) - Y(v)}" fill="#16181d" rx="1"/>`; });
    if (planDay) s += `<line x1="${pl}" x2="${W - pr}" y1="${Y(planDay)}" y2="${Y(planDay)}" stroke="#6b7079" stroke-dasharray="4 4"/><text class="ax" x="${pl - 6}" y="${Y(planDay) + 3.5}" text-anchor="end">${num(planDay)}</text>`;
    return s + '</svg>';
  }

  /* ---------- trips ---------- */
  function renderTrips() {
    const pb = $('#pbody'), live = TRIP.id;
    const hasPlan = PLAN && PLAN.length;
    let h = `<div class="tt"><div class="seg" role="group" aria-label="Ansicht"><button data-v="list" class="${tripMode === 'list' ? 'on' : ''}">Liste</button><button data-v="world" class="${tripMode === 'world' ? 'on' : ''}">Weltkarte</button></div></div>`;
    if (hasPlan) h += `<button class="trip ${mapMode === 'plan' ? 'on' : ''}" data-plan="1"><span class="ph">${I('globe', 22)}</span><span class="m"><b>Weltreise 2027</b><small>ab 1. März, in ${daysTo('2027-03-01')} Tagen</small></span></button>`;
    h += INDEX.trips.map(t => `<button class="trip ${t.id === live && mapMode === 'trip' ? 'on' : ''}" data-id="${t.id}">
      ${t.cover ? `<img loading="lazy" alt="" src="${Mini.img(t.cover)}">` : `<span class="ph">${I('map-pin', 20)}</span>`}
      <span class="m"><b>${clean(t.title)}</b><small>${rangeTxt(t)}</small><br><small>${t.days} Tage${t.photos ? ', ' + t.photos + ' Fotos' : ''}</small></span></button>`).join('');
    pb.innerHTML = h;
    $$('[data-v]', pb).forEach(b => b.onclick = async () => { tripMode = b.dataset.v; if (tripMode === 'world') { await showWorld(); } else { await showTrip(false); } renderHead(); renderTab(); });
    $$('[data-id]', pb).forEach(b => b.onclick = () => openTrip(b.dataset.id));
    const pl = $('[data-plan]', pb); if (pl) pl.onclick = () => { showPlan(); renderHead(); renderTab(); collapse(); };
  }
  async function openTrip(id) {
    TRIP = asLive(await Mini.trip(id)); curIdx = TRIP.entries.length - 1; openIdx = -1; tab = 'days'; tripMode = 'list';
    renderHead(); renderDays(); window._buildTicks(); await showTrip(true); renderHead();
    if (!desktop()) collapse();
  }

  /* ---------- sheet (phone) ---------- */
  const expand = on => { document.body.classList.toggle('exp', on); setTimeout(() => map.invalidateSize(), 400); };
  const collapse = () => expand(false);
  (function () {
    const g = $('.trow'), gr = $('#grab'); let y0 = 0, t0 = 0, moved = false, on = false, startTop = 0;
    const down = e => { if (desktop() || e.target.closest('button')) return; on = true; moved = false; y0 = e.clientY; startTop = $('#panel').getBoundingClientRect().top; document.body.classList.add('drag'); };
    const move = e => { if (!on) return; const dy = e.clientY - y0; if (Math.abs(dy) > 4) moved = true; if (moved) document.body.style.setProperty('--sheet-top', Math.max(60, startTop + dy) + 'px'); };
    const up = e => { if (!on) return; on = false; document.body.classList.remove('drag'); document.body.style.removeProperty('--sheet-top');
      const dy = e.clientY - y0; if (!moved) expand(!document.body.classList.contains('exp')); else expand(dy < 0 ? true : (dy > 40 ? false : document.body.classList.contains('exp'))); };
    [gr, $('#phead')].forEach(el => el.addEventListener('pointerdown', ev => { if (ev.target.closest('#tabs,#now,.tools')) return; down(ev); }));
    addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', up);
  })();

  /* ---------- scrubber (desktop) ---------- */
  (function () {
    const tr = $('#scrubTrack'); let dragging = false;
    const build = () => { $$('.tick', tr).forEach(t => t.remove()); const n = TRIP.entries.length; for (let i = 0; i < n; i++) { const t = document.createElement('i'); t.className = 'tick'; t.style.left = (n > 1 ? i / (n - 1) : 0) * 100 + '%'; tr.appendChild(t); } };
    window._buildTicks = build;
    const at = e => { const r = tr.getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)); };
    const apply = e => {
      if (!thread || mapMode !== 'trip') return; if (replaying) { thread.stop(); setPlayIcon(false); }
      const n = TRIP.entries.length, x = at(e) * (n - 1); thread.setDay(x); updateDayUI(x, false);
      const i = Math.round(x), en = TRIP.entries[i]; const tip = $('#scrubTip'); tip.textContent = `Tag ${i + 1}, ${fd(en.date)}`; tip.style.left = at(e) * 100 + '%'; tip.hidden = false;
      const row = $('#d' + i); if (row && tab === 'days') { ignoreUntil = performance.now() + 150; $('#pbody').scrollTop = row.offsetTop - 4; }
      ensureVisible(thread.headLatLng());
    };
    tr.addEventListener('pointerdown', e => { dragging = true; tr.setPointerCapture(e.pointerId); apply(e); });
    tr.addEventListener('pointermove', e => { if (dragging) apply(e); });
    tr.addEventListener('pointerup', () => { dragging = false; setTimeout(() => { $('#scrubTip').hidden = true; }, 700); });
    $('#scrubTip').hidden = true;
    $('#scrubHandle').addEventListener('keydown', e => { if (!/Arrow/.test(e.key)) return; e.preventDefault(); selectDay(Math.max(0, Math.min(TRIP.entries.length - 1, curIdx + (e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : -1))), true); });
  })();

  /* ---------- lightbox ---------- */
  function lightbox(media, k) {
    const lb = $('#lb'); let cur = k;
    lb.innerHTML = `<button id="lbClose" aria-label="Schliessen">${I('x', 24, 1.8)}</button><div id="lbCount"></div>
      <button class="lbn" id="lbPrev" style="left:16px" aria-label="Zurück">${I('chevron-left', 24)}</button><button class="lbn" id="lbNext" style="right:16px" aria-label="Weiter">${I('chevron-right', 24)}</button>
      <div id="lbTrack">${media.map(m => `<div class="slide"><img src="${Mini.img(m.src)}" alt=""><p>${clean(m.caption)}</p></div>`).join('')}</div>`;
    lb.hidden = false;
    const tr = $('#lbTrack'), upd = () => { cur = Math.round(tr.scrollLeft / tr.clientWidth); $('#lbCount').textContent = `${cur + 1} / ${media.length}`; };
    tr.scrollLeft = k * tr.clientWidth; upd();
    tr.addEventListener('scroll', upd, { passive: true });
    const go = d => tr.scrollTo({ left: Math.max(0, Math.min(media.length - 1, cur + d)) * tr.clientWidth, behavior: 'smooth' });
    $('#lbPrev').onclick = () => go(-1); $('#lbNext').onclick = () => go(1);
    const close = () => { lb.hidden = true; lb.innerHTML = ''; document.removeEventListener('keydown', key); };
    const key = e => { if (e.key === 'Escape') close(); if (e.key === 'ArrowLeft') go(-1); if (e.key === 'ArrowRight') go(1); };
    document.addEventListener('keydown', key); $('#lbClose').onclick = close; $('#lbClose').focus();
  }

  /* ---------- sheets: gate, sync ---------- */
  function openSheet(html) { $('#sheet').innerHTML = html; $('#sheet').hidden = false; $('#veil').hidden = false; }
  function closeSheet() { $('#sheet').hidden = true; $('#veil').hidden = true; $('#sheet').innerHTML = ''; }
  $('#veil').onclick = closeSheet;
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#sheet').hidden) closeSheet(); });
  function openGate(prefill) {
    openSheet(`<h2>Als Gast anmelden</h2><form id="gf"><label for="gc">Familiencode</label><input id="gc" type="text" autocomplete="off" autocapitalize="none" value="${esc(prefill || '')}"><div class="err" id="ge" hidden>Der Code stimmt nicht.</div>
      <div class="hint">Demo: balaton</div><div class="acts2"><button class="btn dark" type="submit">Weiter</button><button class="btn line" type="button" id="gx">Abbrechen</button></div></form>`);
    $('#gc').focus(); $('#gx').onclick = closeSheet;
    $('#gf').onsubmit = e => { e.preventDefault(); if ($('#gc').value.trim().toLowerCase() === Mini.DEMO_GUEST_CODE) askName(); else $('#ge').hidden = false; };
  }
  function askName() {
    openSheet(`<h2>Willkommen</h2><form id="nf"><label for="gn">Vorname</label><input id="gn" type="text" autocomplete="given-name" maxlength="30"><div class="acts2"><button class="btn dark" type="submit">Fertig</button></div></form>`);
    $('#gn').focus();
    $('#nf').onsubmit = e => { e.preventDefault(); const n = $('#gn').value.trim(); if (!n) return; S.guest = { name: n }; save(); closeSheet();
      if (q.has('code')) history.replaceState(null, '', location.pathname); refreshAll(); };
  }
  $('#acc').onclick = () => {
    if (!S.guest) return openGate();
    openSheet(`<h2>${esc(S.guest.name)}</h2><div class="muted">Als Gast angemeldet</div><div class="acts2"><button class="btn dark" id="lo">Abmelden</button><button class="btn line" id="lx">Schliessen</button></div>`);
    $('#lo').onclick = () => { S.guest = null; save(); closeSheet(); refreshAll(); }; $('#lx').onclick = closeSheet;
  };

  const CHANGED = () => {
    const E = TRIP && TRIP.id === LIVE ? TRIP : null; const last = (E || { entries: [] }).entries.slice(-2);
    const slug = e => e.id;
    const med = (E ? E.entries.slice(-3, -2).flatMap(e => e.media) : []).slice(0, 4).map(m => 'media/' + TRIP.id + '/' + m.src.split('/').pop());
    return { entries: last.map(e => `entries/${slug(e)}.json`), media: med };
  };
  function ownerBar() {
    const on = S.local; document.body.classList.toggle('local', on); $('#owner').hidden = !on;
    $('#mLocal').textContent = on ? 'Lokale Vorschau aus' : 'Lokale Vorschau an';
    if (!on) return;
    $('#ownerText').textContent = S.synced ? 'Lokale Vorschau, alles synchronisiert' : 'Lokale Vorschau, 2 neue Tage, 33 Fotos, Einstellungen geändert';
    $('#syncBtn').disabled = false; $('#syncBtn').style.opacity = S.synced ? .6 : 1;
    $$('#asSeg button').forEach(b => b.classList.toggle('on', b.dataset.as === S.as));
  }
  $$('#asSeg button').forEach(b => b.onclick = () => { S.as = b.dataset.as; save(); refreshAll(); });
  $('#syncBtn').onclick = () => {
    const c = CHANGED();
    openSheet(`<h2>Synchronisieren</h2><div class="muted">35 Dateien, 28 MB</div>
      <ul class="files">${c.entries.map(f => `<li><span>${esc(f)}</span><span>neu</span></li>`).join('')}<li><span>config.json</span><span>geändert</span></li>
      ${c.media.map(f => `<li><span>${esc(f)}</span><span>neu</span></li>`).join('')}<li><span>media/*.jpg</span><span>28 weitere</span></li></ul>
      <div class="prog" hidden><i></i></div><div id="sdone" class="muted" style="margin-top:12px" hidden></div>
      <div class="acts2"><button class="btn dark" id="sgo">${S.synced ? 'Nochmals hochladen' : 'Hochladen'}</button><button class="btn line" id="sx">Schliessen</button></div>`);
    $('#sx').onclick = closeSheet;
    $('#sgo').onclick = () => {
      const bar = $('.prog'), fill = $('.prog i'); bar.hidden = false; $('#sgo').disabled = true; $('#sgo').style.opacity = .5;
      let p = 0; const iv = setInterval(() => { p += 7 + Math.random() * 9; fill.style.width = Math.min(100, p) + '%';
        if (p >= 100) { clearInterval(iv); $('#sdone').hidden = false; $('#sdone').innerHTML = '<b style="color:var(--ink)">Fertig.</b> 35 Dateien, 28 MB'; S.synced = true; save(); ownerBar(); } }, 140);
    };
  };

  /* ---------- mockup chip ---------- */
  $('#mockBtn').onclick = () => { const m = $('#mockMenu'); m.hidden = !m.hidden; $('#mockBtn').setAttribute('aria-expanded', !m.hidden); };
  document.addEventListener('click', e => { if (!e.target.closest('#mock')) { $('#mockMenu').hidden = true; } });
  $('#mLocal').onclick = () => { S.local = !S.local; save(); $('#mockMenu').hidden = true; refreshAll(); setTimeout(() => map.invalidateSize(), 50); };
  $('#mReset').onclick = () => { try { localStorage.removeItem(KEY); } catch (e) {} location.href = location.pathname; };

  /* language */
  $$('#langSeg button').forEach(b => b.onclick = () => { S.lang = b.dataset.l; save(); refreshAll(); });

  function refreshAll() {
    ownerBar(); renderHead();
    if (tab === 'days') renderDays(true); else if (tab === 'budget') renderBudget(); else renderTrips();
    map.invalidateSize();
  }
  addEventListener('resize', () => { map.invalidateSize(); });

  /* ---------- boot ---------- */
  INDEX = await Mini.index(); PLAN = await Mini.plan();
  TRIP = asLive(await Mini.trip(LIVE)); curIdx = TRIP.entries.length - 1; tab = 'days';
  ownerBar(); renderHead(); renderDays();
  window._buildTicks();
  await showTrip(true);
  renderHead();
  window.__r2 = { get thread() { return thread; }, get S() { return S; }, openTrip, setTab, map, get mapMode() { return mapMode; } };
  if (q.has('code') && !S.guest) { if ((q.get('code') || '').toLowerCase() === Mini.DEMO_GUEST_CODE) askName(); else openGate(q.get('code')); }
})();
