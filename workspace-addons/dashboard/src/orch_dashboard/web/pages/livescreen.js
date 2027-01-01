'use strict';
// The workspace's one browser in the dashboard, Watch or Control (ORCH-4536): the kit's UI.screenView on the server's
// view (screenview.py). A view: POST /api/browse/screen/pass {mode, ticket, move} gives a one-time pass, GET
// /api/browse/screen/stream spends it (header X-Orch-Pass, never in an address) and sends parts down: one byte kind (0
// picture bytes, 1 JSON), four bytes length, the part. What the viewer says goes up in order, one POST
// /api/browse/screen/input {stream, n, data} at a time; Give back and Stop are POST /api/browse/screen/act. In control an
// empty input every 20 s says this page is still here.
// Places: the ticket whose helper has a page there, above its steps, and the Browser page. GET /api/browse/list says so
// (`screen` {tickets, control}); only the owner gets it. One view per page: there is one browser.
// A Mac (`screen.pictures`, ORCH-7003): each picture is a part of its own (kind 2), and in control what goes with it
// (the person's pages, a drop-down list) is kind 3.
const SCREEN_RENEW_EVERY = 20000;
const liveScreen = {ui:null, ticket:'', hidden:new Set()};

const screenOn = () => (browseOn() && browseList.doc?.screen) || null;
const screenHere = id => { const s = screenOn(); return !!s && (s.tickets || []).includes(id); };
const screenPost = (what, body, signal) => fetch('/api/browse/screen/' + what, {method:'POST', signal, headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
const screenBase64 = bytes => { let s = ''; for (let i = 0; i < bytes.length; i += 8192) s += String.fromCharCode(...bytes.subarray(i, i + 8192)); return btoa(s); };

// Bytes in, whole parts out: part(kind, bytes) for each.
function screenParts(part) {
  let have = new Uint8Array(0);
  return chunk => {
    if (have.length) { const both = new Uint8Array(have.length + chunk.length); both.set(have); both.set(chunk, have.length); have = both; } else have = chunk;
    let at = 0;
    while (have.length - at >= 5) {
      const n = new DataView(have.buffer, have.byteOffset + at + 1, 4).getUint32(0);
      if (have.length - at - 5 < n) break;
      part(have[at], have.slice(at + 5, at + 5 + n));
      at += 5 + n;
    }
    have = have.subarray(at);
  };
}

function screenConnect(ticket, mode, move, on) {
  const stop = new AbortController();
  let stream = '', n = 0, busy = false, over = false, out = [], renew = 0;
  const end = d => { if (over) return; over = true; clearInterval(renew); stop.abort(); on.end(d); };
  async function flush(empty) {
    if (busy || over || !stream || (!out.length && !empty)) return;
    busy = true;
    const size = out.reduce((a, b) => a + b.length, 0), all = new Uint8Array(size);
    let at = 0;
    for (const b of out) { all.set(b, at); at += b.length; }
    out = [];
    try {
      const r = await screenPost('input', {stream, n, data:screenBase64(all)}, stop.signal);   // ends with the view: a late one is refused
      n += 1;
      if (!r.ok) { end({why:(await r.text()).slice(0, 200)}); return; }
    } catch (e) { end({why:'The dashboard could not be reached. Try again.'}); return; }
    busy = false;
    if (out.length) flush();
  }
  const read = screenParts((kind, bytes) => {
    if (over) return;
    if (kind === 0) { on.data(bytes); return; }
    if (kind === 2) { on.picture(bytes); return; }
    const d = liveBrowseJSON(new TextDecoder().decode(bytes)) || {};
    if (kind === 3) { on.page(d); return; }
    if (d.type === 'hello') { stream = d.stream; if (mode === 'control') renew = setInterval(() => flush(true), SCREEN_RENEW_EVERY); flush(); }
    else if (d.type === 'control') on.control(d);
    else if (d.type === 'end') end({why:d.why || ''});
  });
  (async () => {
    try {
      const p = await screenPost('pass', {mode, ticket, move:!!move});
      if (!p.ok) { end({why:(await p.text()).slice(0, 200)}); return; }
      const r = await fetch('/api/browse/screen/stream', {headers:{'X-Orch-Pass':(await p.json()).pass}, cache:'no-store', signal:stop.signal});
      if (!r.ok) { end({why:(await r.text()).slice(0, 200)}); return; }
      const body = r.body.getReader();
      for (;;) { const {done, value} = await body.read(); if (done) break; read(value); }
      end({why:''});
    } catch (e) { end({why:'The connection to the browser was lost.'}); }
  })();
  return {
    send:bytes => { if (bytes.length) { out.push(bytes); flush(); } },
    act:async (action, epoch) => {
      try { const r = await screenPost('act', {stream, action, epoch}); return {ok:r.ok, text:r.ok ? '' : (await r.text()).slice(0, 200)}; }
      catch (e) { return {ok:false, text:'The dashboard could not be reached. Try again.'}; }
    },
    close:() => { over = true; clearInterval(renew); stop.abort(); },
  };
}

function screenHide(ticket, on) { if (on) liveScreen.hidden.add(ticket); else liveScreen.hidden.delete(ticket); render(); }
// The view's place in the ticket, above its steps; after Hide one quiet button.
function screenHost(id) {
  if (!screenHere(id)) return null;
  if (liveScreen.hidden.has(id)) return h('div', {'data-key':'screen-off-' + id}, h('button', {type:'button', className:'btn ghost sm', 'data-screen-show':id}, 'Watch the browser'));
  const view = h('div', {className:'bview-host', 'data-live-screen':id, 'data-key':'screen-' + id});
  const note = typeof browseFirstNote === 'function' ? browseFirstNote() : null;  // before the first sign-in (ORCH-4537)
  return note ? h('div', {className:'stack-sm', 'data-key':'screen-first-' + id}, note, view) : view;
}
function screenSection() {
  if (!screenOn()) return null;
  return h('section', {className:'stack', 'data-key':'screen-section', 'aria-labelledby':'screen-title'}, h('h2', {id:'screen-title'}, 'The shared browser'),
    typeof browseFirstNote === 'function' ? browseFirstNote() : null,
    h('div', {className:'bview-host', 'data-live-screen':'', 'data-key':'screen-all'}));
}
// Called after each paint: the one view moves into the place on screen, and ends when there is none.
function mountLiveScreen() {
  if (typeof document !== 'object' || !window.UI?.screenView) return;
  const host = document.querySelector('[data-live-screen]'), s = liveScreen;
  if (s.ui && (!host || s.ticket !== host.dataset.liveScreen)) { s.ui.dispose(); s.ui = null; }
  if (!host) return;
  const ticket = host.dataset.liveScreen;
  if (!s.ui) {
    s.ticket = ticket;
    s.ui = window.UI.screenView({label:'The shared browser', pictures:!!screenOn()?.pictures, onHide:ticket ? () => screenHide(ticket, true) : null, load:() => import(new URL('kit/novnc.js', document.baseURI).href),
      connect:(mode, move, on) => screenConnect(ticket, mode, move, on)});
  }
  if (s.ui.el.parentNode !== host) host.replaceChildren(s.ui.el);
  if (typeof mounts === 'object' && !mounts.has(host)) mounts.set(host, {destroy() {}});
}
if (typeof document === 'object') document.addEventListener('click', e => { const b = e.target.closest?.('[data-screen-show]'); if (b) screenHide(b.dataset.screenShow, false); });
if (typeof module === 'object' && module.exports) module.exports = {liveScreen, screenParts, screenConnect, screenHere, screenHost, screenSection, screenHide, mountLiveScreen, SCREEN_RENEW_EVERY};
