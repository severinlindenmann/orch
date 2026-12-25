'use strict';
// MCP Apps in Chat (ORCH-4614, step ORCH-4671): the frame and the message bridge for the small app a connected MCP
// server offers with a tool answer (spec 2026-01-26, JSON-RPC 2.0 over postMessage).
// - The app page comes from /api/mcp-app/<id> (mcpapps.py): the frame is sandbox="allow-scripts" with no other
//   flag, so the app has an opaque origin ("null"): no cookie, no storage, no reach into this page or /api.
// - A message counts only when it comes from that very frame (event.source) with the origin "null"; it must be a
//   JSON-RPC 2.0 message of a known method and not too big. Requests orch does not offer get an error, never silence.
// - The app may: start (ui/initialize), say its height, ask to open an https link (the person says yes each time),
//   suggest words for the box (shown as a suggestion, never sent by itself), and call its own server's app tools
//   (caServerCall: orch checks and logs every call, orch.mcpapps; a tool that may change something asks the person
//   each time). Nothing else, and only one question to the person at a time.
// - A busy app (too many messages) is stopped; at most CA_LIVE frames run on one page.
// Design note: ORCH-4669 mcp-apps-design-2026-12-21.md (section 8 wins). Plain parts tested in tests/chatapp.test.js.

const CA_PROTOCOL = '2026-01-26';
const CA_MIN_H = 80, CA_MAX_H = 640;
const CA_LIVE = 4;                       // frames running at once on one page
const CA_MAX_MSG = 256 * 1024;           // characters of one message from the app
const CA_RATE = {perSec: 50, overSecs: 3, toolsPerMin: 10};
const CA_SUGGEST_MAX = 2000;
const CA_REQUESTS = new Set(['ui/initialize', 'ui/open-link', 'ui/message', 'ui/request-display-mode', 'ui/update-model-context', 'tools/call', 'resources/read', 'ping']);
const CA_NOTES = new Set(['ui/notifications/initialized', 'ui/notifications/size-changed', 'notifications/message']);
const CA_ERR = {method: -32601, params: -32602, refused: -32000};

// ---------------------------------------------------------------- plain data
// One message from the app, checked: {kind:'request'|'note'|'answer'|'big', id?, method?, params?} or null (dropped).
// Only what JSON can say (plain objects, lists, texts, numbers, yes/no and nothing), and no more of it than one message
// may hold: every value and every character counts, so shared or empty parts cannot make the work grow.
function caPlain(v, left = {n: CA_MAX_MSG}, deep = 0) {
  if ((left.n -= 1) < 0 || deep > 100) return false;
  if (typeof v === 'string') return (left.n -= v.length) >= 0;
  if (v === null || v === undefined || typeof v === 'number' || typeof v === 'boolean') return true;
  if (Array.isArray(v)) return (left.n -= v.length) >= 0 && v.every(x => caPlain(x, left, deep + 1));
  if (typeof v !== 'object' || Object.prototype.toString.call(v) !== '[object Object]') return false;
  for (const k of Object.keys(v)) if ((left.n -= k.length) < 0 || !caPlain(v[k], left, deep + 1)) return false;
  return true;
}
function caCheck(data) {
  if (!data || typeof data !== 'object' || Array.isArray(data) || data.jsonrpc !== '2.0') return null;
  if (!caPlain(data)) return {kind: 'big'};  // a buffer or a map counts as {} below: no app needs one either
  let size = 0;
  try { size = JSON.stringify(data).length; } catch { return null; }
  if (size > CA_MAX_MSG) return {kind: 'big'};  // no app needs this: it is stopped
  const hasId = typeof data.id === 'number' || (typeof data.id === 'string' && data.id.length <= 64);
  const params = data.params === undefined ? {} : data.params;
  if (params === null || typeof params !== 'object' || Array.isArray(params)) return null;
  if (typeof data.method === 'string') {
    if (hasId) return {kind: 'request', id: data.id, method: data.method, params, known: CA_REQUESTS.has(data.method)};
    return CA_NOTES.has(data.method) ? {kind: 'note', method: data.method, params} : null;
  }
  if (hasId && ('result' in data || 'error' in data)) return {kind: 'answer', id: data.id};
  return null;
}

// The height the frame gets for what the app asked (px), or null for a bad value.
function caHeight(h) {
  const n = Number(h);
  if (!Number.isFinite(n) || n <= 0) return null;
  return Math.round(Math.min(CA_MAX_H, Math.max(CA_MIN_H, n)));
}

// An address the app may ask to open: https only, no user@host. {url, shown} or null.
function caLink(raw) {
  if (typeof raw !== 'string' || raw.length > 2048) return null;
  let u;
  try { u = new URL(raw); } catch { return null; }
  if (u.protocol !== 'https:' || u.username || u.password || !u.hostname) return null;
  // the whole address as the browser will open it: a look-alike name shows as xn--..., never as its look-alike letters
  return {url: u.href, host: u.hostname, shown: u.href};
}

// Words an app suggests for the box: text only, at most CA_SUGGEST_MAX, and nothing the person cannot see but a helper
// would read (control, direction-changing, zero-width, tag, filler and private characters; an emoji keeps its one U+FE0F).
function caSuggest(params) {
  const c = params && params.content;
  const parts = Array.isArray(c) ? c : c ? [c] : [];
  const text = parts.filter(p => p && p.type === 'text' && typeof p.text === 'string').map(p => p.text).join('\n');
  const clean = text.replace(/[^\P{C}\n\t]|[\u2028\u2029\u2800]|[^\P{Default_Ignorable_Code_Point}\uFE0F]|(?<!\p{Extended_Pictographic})\uFE0F/gu, '').trim();
  return clean ? clean.slice(0, CA_SUGGEST_MAX) : null;
}

// What orch tells the app when it starts: who orch is, the look, the place it has, what it may ask.
function caInitResult(ctx) {
  const c = ctx || {};
  return {
    protocolVersion: CA_PROTOCOL,
    hostInfo: {name: 'orch', version: c.version || '1'},
    hostCapabilities: {openLinks: {}, serverTools: c.server ? {} : undefined, serverResources: c.server ? {} : undefined, message: {text: {}}},
    hostContext: caContext(c),
  };
}
function caContext(c) {
  return {
    theme: c.theme === 'dark' ? 'dark' : 'light',
    displayMode: 'inline', availableDisplayModes: ['inline'],
    containerDimensions: {width: c.width || 640, maxHeight: CA_MAX_H},
    locale: c.locale || 'en', timeZone: c.timeZone || 'UTC', platform: 'web',
    toolInfo: c.tool ? {tool: {name: c.tool, inputSchema: {type: 'object'}}} : undefined,  // the spec's library refuses a tool without a schema
  };
}

// A rate keeper per frame: {take(now) -> 'ok'|'drop'|'stop', tool(now) -> bool}.
function caBudget(rate) {
  const r = rate || CA_RATE;
  let sec = -1, n = 0, over = 0, lastOver = -1;
  const tools = [];
  return {
    take(now) {
      const s = Math.floor(now / 1000);
      if (s !== sec) { sec = s; n = 0; }
      n += 1;
      if (n <= r.perSec) return 'ok';
      if (lastOver !== s) { over = lastOver === s - 1 ? over + 1 : 1; lastOver = s; }
      return over >= r.overSecs ? 'stop' : 'drop';
    },
    tool(now) {
      while (tools.length && now - tools[0] > 60000) tools.shift();
      if (tools.length >= r.toolsPerMin) return false;
      tools.push(now); return true;
    },
  };
}

// ---------------------------------------------------------------- the frame (browser only)
const caLive = new Set();
const caCanMount = () => caLive.size < CA_LIVE;

// One call of an app to its own server through the dashboard: the MCP result, {ask: {tool, title}} when the person must
// say yes first, or an error with a text the app may show. The dashboard knows the server and its tools from the app's
// id, never from what the app says.
async function caServerCall(app, method, name, args, yes) {
  const r = await window.orchAct('mcp-app.call', {app: app.id, ticket: app.ticket, answer: app.answer, method, name, arguments: args, yes: yes === true}, {quiet: true});
  const got = r && r.ok && r.state && r.state.mcp_app_result;
  if (!got) throw new Error((r && !r.ok && r.text) || 'The server did not answer.');
  return got;
}

// Start one app in `box`. app: {id, server, tool, title, input, result; ticket, answer: where it stands, for its calls}. hooks (all optional):
// ctx() -> {theme, width, locale, timeZone}; confirmLink(link) -> Promise<bool>; suggest(text, app);
// server(app, method, name, args, yes) -> Promise<{result}|{ask}> (caServerCall; none = no calls);
// confirmTool({tool, title, arguments}, app) -> Promise<bool>, for exactly these arguments; onReady(); onSize(px); onStop(why). Without a confirm hook the answer is no.
// Returns {frame, stop(why), context(), fill(on)} (fill: the frame takes the height of its place, not the app's) or null when CA_LIVE frames already run.
function caMount(box, app, hooks) {
  if (!caCanMount() || !app || !/^[0-9a-f]{64}$/.test(app.id || '')) return null;
  const hk = hooks || {};
  const frame = document.createElement('iframe');
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.setAttribute('allow', '');
  frame.setAttribute('referrerpolicy', 'no-referrer');
  frame.title = app.title || ('App from ' + (app.server || 'a connected server'));
  frame.className = 'chat-app-frame';
  frame.style.height = CA_MIN_H + 'px';
  frame.src = '/api/mcp-app/' + app.id;
  const budget = caBudget();
  let started = false, ready = false, stopped = false, filled = false, high = CA_MIN_H, closing = false, asking = false, seq = 0, sizeAsk = null;
  const waiting = new Map();
  const send = msg => { if (!stopped && frame.contentWindow) frame.contentWindow.postMessage(msg, '*'); };
  const answer = (id, result) => send({jsonrpc: '2.0', id, result});
  const fail = (id, code, message) => send({jsonrpc: '2.0', id, error: {code, message}});
  const ctx = () => Object.assign({tool: app.tool}, hk.ctx ? hk.ctx() : {});
  // One question to the person at a time: an app cannot pile them up. Anything but a clear yes is a no.
  const person = async (hook, ...what) => {
    if (asking) throw new Error('One question at a time');
    asking = true;
    let yes = false;
    try { yes = hook ? await hook(...what) : false; } catch { /* closed without an answer: no */ } finally { asking = false; }
    if (yes !== true || closing) throw new Error('The person said no');
  };
  async function onServer(m) {
    const tool = m.method === 'tools/call', name = tool ? m.params.name : m.params.uri, args = tool ? m.params.arguments || {} : {};
    let got = await hk.server(app, m.method, name, args, false);
    if (got && got.ask) {
      await person(hk.confirmTool, {...got.ask, arguments: args}, app);
      got = await hk.server(app, m.method, name, args, true);
    }
    if (!got || !got.result) throw new Error('The server did not answer.');
    return got.result;
  }
  const fill = on => { filled = !!on; frame.style.height = filled ? '' : high + 'px'; live.context(); };
  const live = {frame, stop, fill, context: () => { if (ready) send({jsonrpc: '2.0', method: 'ui/notifications/host-context-changed', params: caContext(ctx())}); }};

  function onMessage(ev) {
    if (stopped || ev.source !== frame.contentWindow || ev.origin !== 'null') return;
    const verdict = budget.take(Date.now());
    if (verdict === 'stop') return stop('busy');
    if (verdict === 'drop') return;
    const m = caCheck(ev.data);
    if (!m) return;
    if (m.kind === 'big') return stop('busy');
    if (m.kind === 'answer') { const w = waiting.get(m.id); if (w) { waiting.delete(m.id); w(); } return; }
    if (closing) return;  // it was told to end: only its answer to that still counts
    if (m.kind === 'note') return onNote(m);
    if (!m.known) return fail(m.id, CA_ERR.method, 'Not offered by orch');
    if (m.method === 'ui/initialize') {
      started = true;
      return answer(m.id, caInitResult(Object.assign({server: !!hk.server}, ctx())));
    }
    if (!started) return fail(m.id, CA_ERR.refused, 'Call ui/initialize first');
    if (m.method === 'ping') return answer(m.id, {});
    if (m.method === 'ui/open-link') {
      const link = caLink(m.params.url);
      if (!link) return fail(m.id, CA_ERR.params, 'Only https links');
      return person(hk.confirmLink, link).then(() => {
        window.open(link.url, '_blank', 'noopener,noreferrer');
        answer(m.id, {});
      }).catch(e => fail(m.id, CA_ERR.refused, e.message));
    }
    if (m.method === 'ui/message') {
      const text = caSuggest(m.params);
      if (!text || !hk.suggest) return fail(m.id, CA_ERR.params, 'Text only');
      hk.suggest(text, app);
      return answer(m.id, {});
    }
    if (m.method === 'tools/call' || m.method === 'resources/read') {
      if (!hk.server) return fail(m.id, CA_ERR.refused, 'Not available here');
      if (!budget.tool(Date.now())) return fail(m.id, CA_ERR.refused, 'Too many calls, wait a minute');
      return onServer(m).then(r => answer(m.id, r)).catch(e => fail(m.id, CA_ERR.refused, String((e && e.message) || 'Refused').slice(0, 200)));
    }
    // ui/request-display-mode: inline only; ui/update-model-context: no hidden words for the helper in phase 1
    if (m.method === 'ui/request-display-mode') return answer(m.id, {mode: 'inline'});
    return fail(m.id, CA_ERR.refused, 'Not offered by orch');
  }

  function onNote(m) {
    if (m.method === 'ui/notifications/initialized' && started && !ready) {
      ready = true;
      send({jsonrpc: '2.0', method: 'ui/notifications/tool-input', params: {arguments: app.input || {}}});
      if (app.result && app.result.cancelled) send({jsonrpc: '2.0', method: 'ui/notifications/tool-cancelled', params: {reason: 'The call did not finish'}});
      else if (app.result) send({jsonrpc: '2.0', method: 'ui/notifications/tool-result', params: app.result});
      if (hk.onReady) hk.onReady();
    } else if (m.method === 'ui/notifications/size-changed') {
      const h = caHeight(m.params.height);
      if (h == null) return;
      if (sizeAsk == null) {
        const raf = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : f => setTimeout(f, 16);
        raf(() => { const px = sizeAsk; sizeAsk = null; if (stopped || px == null || px === high) return; high = px; if (!filled) frame.style.height = px + 'px'; if (hk.onSize) hk.onSize(px); });
      }
      sizeAsk = h;
    }
    // notifications/message (the app's log) is dropped
  }

  function stop(why) {
    const now = why === 'busy' || why === 'now';  // no goodbye: it is too busy, or its place is gone
    if (stopped || (closing && !now)) return;
    closing = true;
    const id = 'teardown-' + (++seq);
    const done = () => {
      if (stopped) return;
      stopped = true; caLive.delete(live);
      window.removeEventListener('message', onMessage);
      frame.remove();
      if (hk.onStop) hk.onStop(why || 'closed');
    };
    if (ready && !now) {
      waiting.set(id, done);
      send({jsonrpc: '2.0', id, method: 'ui/resource-teardown', params: {}});
      setTimeout(done, 500);
    } else done();
  }

  window.addEventListener('message', onMessage);
  caLive.add(live);
  box.append(frame);
  return live;
}

if (typeof module === 'object' && module.exports) {
  module.exports = {caCheck, caHeight, caLink, caSuggest, caInitResult, caContext, caBudget, caMount, CA_MIN_H, CA_MAX_H, CA_LIVE, CA_SUGGEST_MAX};
}
