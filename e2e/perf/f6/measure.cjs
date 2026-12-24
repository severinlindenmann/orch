// F6 speed job (10-f6-focus): pages, polls, idle and work measurements on two seeded workspaces. Never committed.
// usage: node e2e/perf/f6/measure.cjs pages|phone|polls|idle|work [seconds]
'use strict';
const path = require('node:path');
const fs = require('node:fs');
const zlib = require('node:zlib');
const { execFileSync, spawn } = require('node:child_process');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('../../headless.cjs');

const T = process.env.T, OUT = path.join(process.env.BT, 'out');
const SETUP = JSON.parse(fs.readFileSync(path.join(OUT, 'setup.json'), 'utf8'));
const WS = { A: SETUP.A.ws, B: SETUP.B.ws };
const phase = process.argv[2], ARG = Number(process.argv[3] || 0);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
const save = (name, doc) => fs.writeFileSync(path.join(OUT, name), JSON.stringify(doc, null, 1));
fs.mkdirSync(path.join(OUT, 'shots'), { recursive: true });
fs.mkdirSync(path.join(OUT, 'traces'), { recursive: true });

function launchUrl(ws) {
  const r = execFileSync('orch', ['start', '--print-launch-url', '--no-open', '--json'], { cwd: ws, encoding: 'utf8', timeout: 300000 });
  const doc = JSON.parse(r);
  return { url: doc.launch.find(x => x.addon === 'dashboard').url, doc };
}

// ---- processes of this test home: cpu seconds and memory, from /proc --------------------------------------------
const MARK = 'ORCH_HOME=' + T + '/orch-home';
function procs() {
  const out = [];
  for (const name of fs.readdirSync('/proc')) {
    if (!/^\d+$/.test(name)) continue;
    try {
      const env = fs.readFileSync(`/proc/${name}/environ`, 'utf8');
      if (!env.includes(MARK)) continue;
      const stat = fs.readFileSync(`/proc/${name}/stat`, 'utf8');
      const f = stat.slice(stat.lastIndexOf(')') + 2).split(' ');
      const cmd = fs.readFileSync(`/proc/${name}/cmdline`, 'utf8').replace(/\0/g, ' ').trim();
      let rss = 0, pss = 0;
      try {
        const roll = fs.readFileSync(`/proc/${name}/smaps_rollup`, 'utf8');
        rss = Number((/^Rss:\s+(\d+)/m.exec(roll) || [])[1] || 0); pss = Number((/^Pss:\s+(\d+)/m.exec(roll) || [])[1] || 0);
      } catch (_) { rss = Number(f[21]) * 4; }
      out.push({ pid: Number(name), ppid: Number(f[1]), cpu: (Number(f[11]) + Number(f[12])) / 100, rss, pss, thr: Number(f[17]), cmd: cmd.slice(0, 260) });
    } catch (_) { /* gone, or not ours */ }
  }
  return out;
}
function kind(p) {
  const c = p.cmd;
  if (/headless_shell|chrome|chromium/.test(c)) return 'browser';
  if (/measure\.cjs|work\.py|phases\.sh/.test(c)) return 'harness';
  if (/^tmux|tmux /.test(c)) return 'tmux';
  if (/fake-agent\.sh|^sleep |^sh -c|^\/bin\/sh|^bash/.test(c)) return 'helper-standin';
  let m = /orch_([a-z_]+)/.exec(c) || /-m orch\.([a-z_.]+)/.exec(c) || /orch[ \/]+(?:addon\s+)?([a-z-]+)/.exec(c);
  return 'orch:' + (m ? m[1] : c.split(' ').slice(-2).join(' ').slice(-40));
}
// cpu seconds per kind between two snapshots (processes that ended in between are lost: fine for long-lived ones)
function cpuDelta(a, b) {
  const before = new Map(a.map(p => [p.pid, p.cpu])), by = {};
  for (const p of b) { const d = p.cpu - (before.has(p.pid) ? before.get(p.pid) : 0); const k = kind(p); by[k] = Math.round(((by[k] || 0) + d) * 100) / 100; }
  return by;
}
const memBy = snap => { const by = {}; for (const p of snap) { const k = kind(p); by[k] = (by[k] || 0) + Math.round(p.pss / 1024); } return by; };

// ---- what the browser saw -----------------------------------------------------------------------------------------
const INIT = () => {
  window.__f6 = { lt: [], paint: {}, lcp: 0, ev: [] };
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) window.__f6.lt.push([Math.round(e.startTime), Math.round(e.duration)]); }).observe({ type: 'longtask', buffered: true }); } catch (_) {}
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) window.__f6.paint[e.name] = Math.round(e.startTime); }).observe({ type: 'paint', buffered: true }); } catch (_) {}
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) window.__f6.lcp = Math.round(e.startTime); }).observe({ type: 'largest-contentful-paint', buffered: true }); } catch (_) {}
  try { new PerformanceObserver(l => { for (const e of l.getEntries()) window.__f6.ev.push([e.name, Math.round(e.duration)]); }).observe({ type: 'event', buffered: true, durationThreshold: 104 }); } catch (_) {}
};
const norm = u => {
  let p = u; try { const x = new URL(u); p = x.pathname + (x.search ? '?' + x.search.slice(1).split('&').map(s => s.split('=')[0]).join('&') : ''); } catch (_) {}
  return p.replace(/t_[a-z0-9]{6,16}/g, 't_ID').replace(/[A-Z]{2,6}-\d+/g, 'KEY').replace(/[0-9a-f]{16,}/g, 'HEX').replace(/\d{5,}/g, 'N');
};
function meter(cdp, tag) {
  const m = { tag, reqs: [], open: new Map(), sse: {}, bytes: 0 };
  cdp.on('Network.requestWillBeSent', e => m.open.set(e.requestId, { u: e.request.url, method: e.request.method, t0: Date.now(), type: e.type }));
  cdp.on('Network.responseReceived', e => { const r = m.open.get(e.requestId); if (r) { r.status = e.response.status; r.ttfb = Date.now() - r.t0; r.cached = !!e.response.fromDiskCache; } });
  const end = (e, failed) => {
    const r = m.open.get(e.requestId); if (!r) return; m.open.delete(e.requestId);
    m.bytes += e.encodedDataLength || 0;
    m.reqs.push({ p: norm(r.u), raw: r.u.replace(/^https?:\/\/[^/]+/, '').slice(0, 160), method: r.method, t0: r.t0, ms: Date.now() - r.t0, ttfb: r.ttfb, status: failed ? 'failed' : r.status, bytes: e.encodedDataLength || 0, type: r.type, tag: m.tag });
  };
  cdp.on('Network.loadingFinished', e => end(e, false));
  cdp.on('Network.loadingFailed', e => end(e, true));
  cdp.on('Network.eventSourceMessageReceived', e => {
    const r = m.open.get(e.requestId); const k = (r ? norm(r.u) : '?') + ' :: ' + (e.eventName || 'message');
    const s = m.sse[k] || (m.sse[k] = { n: 0, bytes: 0 }); s.n++; s.bytes += (e.data || '').length; m.bytes += (e.data || '').length;
  });
  cdp.on('Network.webSocketFrameReceived', e => { const s = m.sse['websocket'] || (m.sse['websocket'] = { n: 0, bytes: 0 }); s.n++; s.bytes += (e.response.payloadData || '').length; });
  return m;
}
const SHOWN = () => {
  const m = document.querySelector('main') || document.body;
  const busy = m ? [...m.querySelectorAll('[aria-busy="true"]')].some(x => x.getClientRects().length > 0) : true;
  return !!m && !busy && m.innerText.trim().length > 20;
};
// usable: the loading shape is gone and text is shown; for an add-on page in a frame, the same inside its frame
async function usable(page, limit = 60000) {
  const deadline = Date.now() + limit;
  const how = await page.waitForFunction(() => {
    const m = document.querySelector('main') || document.body;
    if (m && m.querySelector('iframe.embed')) return 'frame';
    const busy = [...(m ? m.querySelectorAll('[aria-busy="true"]') : [])].some(x => x.getClientRects().length > 0);
    return !!m && !busy && m.innerText.trim().length > 20 ? 'page' : false;
  }, null, { timeout: limit, polling: 25 });
  if ((await how.jsonValue()) === 'page') return 'page';
  const handle = await page.$('main iframe.embed');
  let frame = null;
  while (!frame && Date.now() < deadline) { frame = handle && await handle.contentFrame(); if (!frame) await sleep(25); }
  if (!frame) throw new Error('the add-on frame never loaded');
  await frame.waitForFunction(SHOWN, null, { timeout: Math.max(1000, deadline - Date.now()), polling: 25 });
  return 'frame';
}
async function metrics(cdp) {
  const r = await cdp.send('Performance.getMetrics').catch(() => ({ metrics: [] }));
  const m = Object.fromEntries(r.metrics.map(x => [x.name, x.value]));
  return { task: m.TaskDuration || 0, script: m.ScriptDuration || 0, layout: m.LayoutDuration || 0, style: m.RecalcStyleDuration || 0, heapMb: Math.round((m.JSHeapUsedSize || 0) / 1048576 * 10) / 10, nodes: m.Nodes || 0, listeners: m.JSEventListeners || 0 };
}
const mdiff = (a, b) => ({ task: +(b.task - a.task).toFixed(2), script: +(b.script - a.script).toFixed(2), layout: +(b.layout - a.layout).toFixed(2), style: +(b.style - a.style).toFixed(2), heapMb: b.heapMb, heapGrewMb: +(b.heapMb - a.heapMb).toFixed(1), nodes: b.nodes, nodesGrew: b.nodes - a.nodes, listeners: b.listeners });

async function signedIn(browser, ws, viewport, tag) {
  const ctx = await browser.newContext({ viewport });
  await ctx.addInitScript(INIT);
  if (process.env.F6_SELMAP) await ctx.addInitScript(() => { const orig = Map.prototype.set; Map.prototype.set = function (k, v) { if (typeof HTMLSelectElement === 'function' && k instanceof HTMLSelectElement) (window.__selMaps = window.__selMaps || new Set()).add(this); return orig.call(this, k, v); }; });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(String(e.message).slice(0, 200)));
  page.on('console', msg => { if (msg.type() === 'error') errors.push('console: ' + msg.text().slice(0, 200)); });
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('Network.enable'); await cdp.send('Performance.enable');
  const m = meter(cdp, tag);
  const { url } = launchUrl(ws);
  const base = url.split('#')[0].replace(/\/$/, '');
  const t0 = Date.now();
  await page.goto(url);
  await page.waitForFunction(() => !location.hash.includes('launch='), null, { timeout: 120000 });
  let first = null, err = null;
  try { await usable(page, 120000); first = Date.now() - t0; } catch (e) { err = String(e.message).split('\n')[0]; }
  return { ctx, page, cdp, m, base, errors, first, err, t0 };
}

// ---- the trace: which code ran in each long main-thread task ---------------------------------------------------------
function readTrace(buf, minMs) {
  let doc; try { doc = JSON.parse(buf.toString('utf8')); } catch (_) { return { error: 'trace not readable' }; }
  const ev = doc.traceEvents || doc;
  const mains = new Set(ev.filter(e => e.ph === 'M' && e.name === 'thread_name' && e.args && e.args.name === 'CrRendererMain').map(e => e.pid + ':' + e.tid));
  const x = ev.filter(e => e.ph === 'X' && mains.has(e.pid + ':' + e.tid) && e.dur);
  const tops = x.filter(e => (e.name === 'RunTask' || e.name === 'ThreadControllerImpl::RunTask') && e.dur >= minMs * 1000).sort((a, b) => a.ts - b.ts);
  const start = ev.reduce((s, e) => (e.ts && e.ts < s ? e.ts : s), Infinity);
  const tasks = [];
  for (const t of tops) {
    if (tasks.some(o => o.key === t.pid + ':' + t.tid && t.ts >= o.ts && t.ts + t.dur <= o.ts + o.dur)) continue;  // nested
    const inside = x.filter(e => e !== t && e.pid === t.pid && e.tid === t.tid && e.ts >= t.ts && e.ts + e.dur <= t.ts + t.dur && e.dur >= 3000);
    const what = {};
    for (const e of inside) {
      const d = (e.args && (e.args.data || e.args.beginData)) || {};
      let k = e.name;
      if (e.name === 'FunctionCall') k = 'fn ' + (d.functionName || '(anonymous)') + ' ' + String(d.url || '').replace(/^https?:\/\/[^/]+/, '') + ':' + ((d.lineNumber || 0) + 1);
      else if (e.name === 'EvaluateScript' || e.name === 'v8.compile' || e.name === 'v8.produceCache') k = e.name + ' ' + String(d.url || '').replace(/^https?:\/\/[^/]+/, '');
      else if (e.name === 'TimerFire' || e.name === 'EventDispatch' || e.name === 'XHRReadyStateChange' || e.name === 'ParseHTML' || e.name === 'Layout' || e.name === 'UpdateLayoutTree' || e.name === 'Paint' || e.name === 'PrePaint' || e.name === 'Layerize' || e.name === 'MinorGC' || e.name === 'MajorGC' || e.name === 'V8.GC_MC_BACKGROUND_MARKING' || e.name === 'RunMicrotasks' || e.name === 'ParseAuthorStyleSheet' || e.name === 'FireAnimationFrame' || e.name === 'HitTest' || e.name === 'Commit') k = e.name + (d.type ? ' ' + d.type : '');
      else continue;
      what[k] = Math.max(what[k] || 0, 0) + e.dur / 1000;
    }
    const top = Object.entries(what).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([k, v]) => [k, Math.round(v)]);
    tasks.push({ key: t.pid + ':' + t.tid, ts: t.ts, dur: t.dur, atMs: Math.round((t.ts - start) / 1000), ms: Math.round(t.dur / 1000), top });
  }
  return { tasks: tasks.map(({ atMs, ms, top }) => ({ atMs, ms, top })) };
}

async function openPage(s, hash, limit = 60000) {
  await s.page.goto('about:blank').catch(() => {});
  const n0 = s.m.reqs.length, t0 = Date.now();
  let ms = null, err = null, how = null, firstText = null;
  try {
    await s.page.goto(s.base + '/' + hash);
    const ft = s.page.waitForFunction(() => { const m = document.querySelector('main'); return !!m && m.innerText.trim().length > 20; }, null, { timeout: limit, polling: 25 }).then(() => { firstText = Date.now() - t0; }).catch(() => {});
    how = await usable(s.page, limit);
    ms = Date.now() - t0;
    await Promise.race([ft, sleep(how === 'frame' ? 300 : limit)]);
  } catch (e) {
    err = String(e.message || e).split('\n')[0];
    err += ' ' + await s.page.evaluate(() => { const m = document.querySelector('main') || document.body; const busy = [...m.querySelectorAll('[aria-busy="true"]')].filter(x => x.getClientRects().length > 0).slice(0, 5).map(x => x.dataset.key || x.id || x.className || x.tagName); return busy.length ? 'still loading: ' + busy.join(', ') : 'shows ' + m.innerText.trim().length + ' characters'; }).catch(() => '');
  }
  await sleep(1500);
  const seen = await s.page.evaluate(() => ({ ...window.__f6, title: document.title, crumb: (document.getElementById('crumb') || {}).textContent || '', h1: (document.querySelector('main h1, main h2') || {}).textContent || '', notfound: /not found/i.test((document.querySelector('main') || document.body).innerText.slice(0, 300)), nodes: document.getElementsByTagName('*').length, text: (document.querySelector('main') || document.body).innerText.trim().length })).catch(() => ({}));
  const reqs = s.m.reqs.slice(n0).map(r => ({ ...r, at: r.t0 - t0 }));
  return { hash, ms, firstText, how, err, fcp: seen.paint && seen.paint['first-contentful-paint'], lcp: seen.lcp, lt: seen.lt || [], crumb: seen.crumb, h1: String(seen.h1).slice(0, 60), notfound: seen.notfound, nodes: seen.nodes, text: seen.text, nreq: reqs.length, bytes: reqs.reduce((a, r) => a + r.bytes, 0), slow: reqs.filter(r => r.type !== 'EventSource').sort((a, b) => b.ms - a.ms).slice(0, 6).map(r => [r.method + ' ' + r.p, r.ms, r.ttfb, r.bytes, r.at]), failed: reqs.filter(r => r.status === 'failed' || r.status >= 400).map(r => [r.p, r.status]) };
}

async function pageList(s, ws) {
  await s.page.goto(s.base + '/#home'); await usable(s.page).catch(() => {});
  const links = await s.page.evaluate(() => [...new Set([...document.querySelectorAll('.sidebar a[href^="#"], nav a[href^="#"]')].map(a => a.getAttribute('href')))].filter(h => h && h.length > 1));
  const dir = path.join(ws, '.orch', 'tickets'), live = fs.readdirSync(path.join(ws, '.orch', 'run', 'tickets')).filter(f => /^t_.*\.json$/.test(f)).map(f => f.replace('.json', ''));
  let done = null, waiting = null;
  for (const f of fs.readdirSync(dir).sort()) {
    if (!/^t_.*\.json$/.test(f)) continue;
    try { const t = JSON.parse(fs.readFileSync(path.join(dir, f), 'utf8')); if (!done && t.status === 'done') done = t.key || t.id; if (!waiting && t.status === 'waiting' && (t.questions || []).length) waiting = t.id; } catch (_) {}
    if (done && waiting) break;
  }
  const fixed = ['#home', '#tickets?layout=list', '#tickets?layout=board', '#tickets?q=invoice', '#review', '#chat', '#inbox', '#new', '#settings', '#docs', '#spaces', '#rules', '#pulse', '#addons'];
  if (live[0]) fixed.push('#ticket/' + live[0]);
  if (done) fixed.push('#ticket/' + done);
  if (waiting) fixed.push('#ticket/' + waiting);
  const ADDON = ['factory', 'files', 'focus', 'insights', 'personal', 'skills', 'usage', 'lessons', 'pull-requests', 'services', 'automation', 'monitor'].map(a => '#addon/' + a);
  let all = [...new Set([...fixed, ...links, ...ADDON])];
  if (process.env.F6_ONLY === 'addons') all = ADDON;
  return { all, links, live, done, waiting };
}

const name = h => h.replace(/[^a-z0-9]+/gi, '_').replace(/^_|_$/g, '').slice(0, 50);

async function pagesPhase(width, tag = '') {
  const browser = await headless.launch(chromium, {});
  const result = { width, rows: [], top: [] };
  for (const w of ['A', 'B']) {
    const s = await signedIn(browser, WS[w], { width, height: width < 500 ? 844 : 800 }, w);
    result['first_' + w] = { ms: s.first, err: s.err, reqs: s.m.reqs.length, bytes: s.m.bytes, slow: s.m.reqs.filter(r => r.type !== 'EventSource').sort((a, b) => b.ms - a.ms).slice(0, 8).map(r => [r.method + ' ' + r.p, r.ms, r.bytes]), paint: await s.page.evaluate(() => window.__f6).catch(() => null) };
    log(w, 'first load', s.first, s.err || '');
    const list = await pageList(s, WS[w]);
    result['pages_' + w] = list;
    const hashes = w === 'A' ? list.all : (tag ? [] : ['#home', '#tickets?layout=list', '#review', '#chat']);
    for (const h of hashes) {
      const cold = await openPage(s, h), warm = await openPage(s, h);
      let trace = null;
      if (width >= 500) {
        // third open with the browser's own performance trace: which code ran in each long main-thread task
        await s.page.goto('about:blank').catch(() => {});
        await browser.startTracing(s.page, { categories: ['devtools.timeline', 'disabled-by-default-devtools.timeline', 'v8.execute', 'loading', 'blink.user_timing', 'toplevel'] });
        try { await s.page.goto(s.base + '/' + h); await usable(s.page, 60000); } catch (_) {}
        await sleep(1200);
        const buf = await browser.stopTracing();
        trace = readTrace(buf, 50);
        const worst = Math.max(0, ...(trace.tasks || []).map(t => t.ms));
        if (worst >= 200) fs.writeFileSync(path.join(OUT, 'traces', `${w}-${name(h)}.json.gz`), zlib.gzipSync(buf));
        if (trace.tasks) trace = { total50: trace.tasks.reduce((a, t) => a + t.ms, 0), n50: trace.tasks.length, tasks: trace.tasks.filter(t => t.ms >= 100) };
      }
      await s.page.screenshot({ path: path.join(OUT, 'shots', `${w}-${name(h)}-${width}.png`) }).catch(() => {});
      result.rows.push({ ws: w, cold, warm, trace });
      log(w, h.padEnd(34), 'cold', cold.ms, 'warm', warm.ms, 'fcp', warm.fcp, 'text', warm.firstText, 'lt', JSON.stringify(warm.lt.filter(x => x[1] >= 100)), cold.err || warm.err || '', warm.notfound ? 'NOT FOUND' : '');
      save(`pages-${width}${tag}.json`, result);
    }
    // in-app page changes (a click in the menu): no reload, the app is already running
    if (width >= 500 && w === 'A' && !tag) {
      result.switches = [];
      await s.page.goto(s.base + '/#home'); await usable(s.page).catch(() => {});
      await sleep(1000);
      const seq = ['#tickets?layout=list', '#tickets?layout=board', '#review', '#chat', '#home', '#ticket/' + (list.live[0] || list.done), '#tickets?layout=list', '#settings', '#home', '#inbox', '#home'];
      for (let round = 0; round < 2; round++) for (const h of seq) {
        const n0 = s.m.reqs.length;
        const before = await s.page.evaluate(() => { window.__f6.lt = []; return performance.now(); });
        const t0 = Date.now();
        let ms = null, err = null;
        try {
          await s.page.evaluate(x => { location.hash = x; }, h);
          await s.page.waitForFunction(x => { try { if (typeof renderedRoute !== 'undefined' && renderedRoute.split('?')[0] !== x.split('?')[0]) return false; } catch (_) {} const m = document.querySelector('main'); const busy = [...m.querySelectorAll('[aria-busy="true"]')].some(y => y.getClientRects().length > 0); return !busy && m.innerText.trim().length > 20; }, h, { timeout: 30000, polling: 16 });
          ms = Date.now() - t0;
        } catch (e) { err = String(e.message).split('\n')[0]; }
        await sleep(700);
        const lt = await s.page.evaluate(b => window.__f6.lt.filter(x => x[0] >= b).map(x => x[1]), before).catch(() => []);
        const reqs = s.m.reqs.slice(n0);
        result.switches.push({ to: h, round, ms, err, lt, nreq: reqs.length, slow: reqs.filter(r => r.type !== 'EventSource').sort((a, b) => b.ms - a.ms).slice(0, 3).map(r => [r.method + ' ' + r.p, r.ms]) });
        log('switch', h.padEnd(30), ms, 'lt', JSON.stringify(lt), err || '');
      }
      // typing in the ticket search: how long one key press holds the page
      try {
        await s.page.evaluate(() => { location.hash = '#tickets?layout=list'; }); await sleep(1500);
        const box = await s.page.$('main input[type="search"], main input[placeholder*="earch"], input[type="search"]');
        if (box) {
          await s.page.evaluate(() => { window.__f6.lt = []; window.__f6.ev = []; });
          await box.click(); await s.page.keyboard.type('invoice report', { delay: 60 }); await sleep(1500);
          result.typing = await s.page.evaluate(() => ({ lt: window.__f6.lt.map(x => x[1]), ev: window.__f6.ev }));
          log('typing', JSON.stringify(result.typing));
        } else result.typing = { err: 'no search box found' };
      } catch (e) { result.typing = { err: String(e.message).split('\n')[0] }; }
    }
    result['errors_' + w] = [...new Set(s.errors)].slice(0, 20);
    result.top.push(...s.m.reqs.filter(r => r.type !== 'EventSource'));
    await s.ctx.close();
  }
  result.top = result.top.sort((a, b) => b.ms - a.ms).slice(0, 25).map(r => ({ ws: r.tag, req: r.method + ' ' + r.p, raw: r.raw, ms: r.ms, ttfb: r.ttfb, bytes: r.bytes, status: r.status }));
  save(`pages-${width}${tag}.json`, result);
  await browser.close();
}

// ---- what a page asks for while nobody touches it -----------------------------------------------------------------
async function pollsPhase(seconds) {
  const browser = await headless.launch(chromium, {});
  const s = await signedIn(browser, WS.A, { width: 1280, height: 800 }, 'A');
  const list = await pageList(s, WS.A);
  const result = { seconds, rows: [] };
  for (const h of list.all) {
    await s.page.goto('about:blank').catch(() => {});
    try { await s.page.goto(s.base + '/' + h); await usable(s.page, 60000); } catch (_) {}
    await sleep(6000);
    await s.page.evaluate(() => { window.__f6.lt = []; }).catch(() => {});
    const n0 = s.m.reqs.length, sse0 = JSON.parse(JSON.stringify(s.m.sse)), m0 = await metrics(s.cdp), p0 = procs(), t0 = Date.now();
    await sleep(seconds * 1000);
    const m1 = await metrics(s.cdp), p1 = procs(), secs = (Date.now() - t0) / 1000;
    const by = {};
    for (const r of s.m.reqs.slice(n0)) { const k = r.method + ' ' + r.p; const b = by[k] || (by[k] = { n: 0, bytes: 0, ms: 0, max: 0 }); b.n++; b.bytes += r.bytes; b.ms += r.ms; b.max = Math.max(b.max, r.ms); }
    const sse = {};
    for (const [k, v] of Object.entries(s.m.sse)) { const d = v.n - ((sse0[k] || {}).n || 0); if (d > 0) sse[k] = { n: d, bytes: v.bytes - ((sse0[k] || {}).bytes || 0) }; }
    const open = [...s.m.open.values()].map(r => r.type + ' ' + norm(r.u));
    const lt = await s.page.evaluate(() => window.__f6.lt.map(x => x[1])).catch(() => []);
    const row = { hash: h, secs, reqs: Object.entries(by).sort((a, b) => b[1].n - a[1].n).map(([k, v]) => ({ req: k, perMin: +(v.n * 60 / secs).toFixed(1), n: v.n, kb: +(v.bytes / 1024).toFixed(1), avgMs: Math.round(v.ms / v.n), maxMs: v.max })), sse, open, browser: mdiff(m0, m1), lt, serverCpu: cpuDelta(p0, p1) };
    row.mainBusyPct = +(row.browser.task / secs * 100).toFixed(1);
    result.rows.push(row);
    log(h.padEnd(34), 'req/min', row.reqs.reduce((a, r) => a + r.perMin, 0).toFixed(0), 'main busy %', row.mainBusyPct, 'server cpu s', JSON.stringify(row.serverCpu), 'lt', JSON.stringify(lt.filter(x => x >= 100)));
    save('polls.json', result);
  }
  await browser.close();
}

// ---- a long look: every process of the instance, every `every` seconds -----------------------------------------------
async function watch(tag, seconds, every, tabs, extra) {
  const file = path.join(OUT, `${tag}-samples.jsonl`);
  const start = Date.now(); let prev = procs(), prevT = start, prevM = {};
  for (const [k, t] of Object.entries(tabs)) prevM[k] = await metrics(t.cdp);
  const first = prev;
  fs.appendFileSync(file, JSON.stringify({ t: 0, procs: prev.map(p => ({ pid: p.pid, kind: kind(p), cmd: p.cmd.slice(0, 200), pss: p.pss, rss: p.rss, cpu: p.cpu, thr: p.thr })) }) + '\n');
  while (Date.now() - start < seconds * 1000) {
    await sleep(every * 1000);
    const now = procs(), tNow = Date.now(), dt = (tNow - prevT) / 1000;
    const row = { t: Math.round((tNow - start) / 1000), dt, cpu: cpuDelta(prev, now), memMb: memBy(now), nproc: now.length, load: fs.readFileSync('/proc/loadavg', 'utf8').split(' ')[0] };
    for (const [k, t] of Object.entries(tabs)) {
      const m = await metrics(t.cdp); row['tab_' + k] = mdiff(prevM[k], m); prevM[k] = m;
      row['lt_' + k] = await t.page.evaluate(() => { const x = window.__f6.lt.map(y => y[1]); window.__f6.lt = []; return x; }).catch(() => []);
      row['req_' + k] = t.m.reqs.length; row['bytes_' + k] = t.m.bytes;
    }
    if (extra) Object.assign(row, await extra(row.t));
    fs.appendFileSync(file, JSON.stringify(row) + '\n');
    prev = now; prevT = tNow;
  }
  const last = procs();
  return { seconds: (Date.now() - start) / 1000, cpuTotal: cpuDelta(first, last), memStart: memBy(first), memEnd: memBy(last), procsEnd: last.map(p => ({ pid: p.pid, kind: kind(p), cmd: p.cmd.slice(0, 200), pssMb: Math.round(p.pss / 1024), cpu: p.cpu, thr: p.thr })) };
}
const reqSummary = (m, secs) => {
  const by = {};
  for (const r of m.reqs) { const k = r.method + ' ' + r.p; const b = by[k] || (by[k] = { n: 0, bytes: 0, ms: 0, max: 0 }); b.n++; b.bytes += r.bytes; b.ms += r.ms; b.max = Math.max(b.max, r.ms); }
  return { reqs: Object.entries(by).sort((a, b) => b[1].n - a[1].n).slice(0, 25).map(([k, v]) => ({ req: k, perMin: +(v.n * 60 / secs).toFixed(2), n: v.n, kb: +(v.bytes / 1024).toFixed(1), avgMs: Math.round(v.ms / v.n), maxMs: v.max })), sse: m.sse, bytes: m.bytes };
};

async function idlePhase(seconds) {
  const result = { seconds };
  const browser = await headless.launch(chromium, {});
  const a = await signedIn(browser, WS.A, { width: 1280, height: 800 }, 'A');
  const b = await signedIn(browser, WS.B, { width: 1280, height: 800 }, 'B');
  await sleep(20000);
  a.m.reqs.length = 0; b.m.reqs.length = 0; a.m.sse = {}; b.m.sse = {}; a.m.bytes = 0; b.m.bytes = 0;
  log('idle with Home open in both workspaces for', seconds, 's');
  result.open = await watch('idle', seconds, 15, { A: a, B: b });
  result.open.tabA = reqSummary(a.m, result.open.seconds); result.open.tabB = reqSummary(b.m, result.open.seconds);
  result.errors = [...new Set([...a.errors, ...b.errors])].slice(0, 20);
  save('idle.json', result);
  await browser.close();
  await sleep(10000);
  log('idle with no page open for 300 s');
  result.closed = await watch('idle-closed', 300, 15, {});
  save('idle.json', result);
}

async function workPhase(seconds) {
  const result = { seconds };
  const cli = () => {
    const out = {};
    for (const c of [['ticket', 'list'], ['needs'], ['counts'], ['run', 'list']]) {
      const t0 = Date.now(); let ok = true;
      try { execFileSync('orch', c, { cwd: WS.A, encoding: 'utf8', timeout: 120000, stdio: ['ignore', 'pipe', 'pipe'] }); } catch (_) { ok = false; }
      out[c.join(' ')] = (ok ? 1 : -1) * (Date.now() - t0);
    }
    return out;
  };
  result.cliBefore = [cli(), cli()];
  log('cli before', JSON.stringify(result.cliBefore));
  const browser = await headless.launch(chromium, {});
  const a = await signedIn(browser, WS.A, { width: 1280, height: 800 }, 'A');
  const b = await signedIn(browser, WS.B, { width: 1280, height: 800 }, 'B');
  const list = await pageList(a, WS.A);
  const worker = spawn(process.env.ORCH_PY, [path.join(__dirname, 'work.py'), String(seconds)], { stdio: ['ignore', fs.openSync(path.join(OUT, 'work.log'), 'a'), fs.openSync(path.join(OUT, 'work.log'), 'a')] });
  await sleep(45000);  // the helpers start
  const started = JSON.parse(fs.readFileSync(path.join(OUT, 'work-started.json'), 'utf8'));
  result.started = started;
  const liveHash = (list.links.find(h => /live|session/i.test(h)) || '#home');
  const walk = ['#home', '#ticket/' + (started.tickets[0] || list.live[0]), '#tickets?layout=list', liveHash, '#review', '#tickets?layout=board'];
  let i = 0; result.walk = [];
  a.m.reqs.length = 0; b.m.reqs.length = 0; a.m.sse = {}; b.m.sse = {}; a.m.bytes = 0; b.m.bytes = 0;
  result.run = await watch('work', seconds - 60, 10, { A: a, B: b }, async t => {
    // every 30 s the person goes to another page, as someone watching work does
    if (Math.floor(t / 30) === i) return {};
    i = Math.floor(t / 30);
    const h = walk[i % walk.length], t0 = Date.now(); let ms = null;
    try {
      await a.page.evaluate(x => { location.hash = x; }, h);
      await a.page.waitForFunction(x => { try { if (typeof renderedRoute !== 'undefined' && renderedRoute.split('?')[0] !== x.split('?')[0]) return false; } catch (_) {} const m = document.querySelector('main'); const busy = [...m.querySelectorAll('[aria-busy="true"]')].some(y => y.getClientRects().length > 0); return !busy && m.innerText.trim().length > 20; }, h, { timeout: 30000, polling: 16 });
      ms = Date.now() - t0;
    } catch (_) {}
    result.walk.push({ t, to: h, ms });
    const c = i % 3 === 0 ? cli() : null;
    if (i === 2) await a.page.screenshot({ path: path.join(OUT, 'shots', 'work-ticket-1280.png') }).catch(() => {});
    if (i === 4) await a.page.screenshot({ path: path.join(OUT, 'shots', 'work-live-1280.png') }).catch(() => {});
    return { walk: [h, ms], ...(c ? { cli: c } : {}) };
  });
  result.run.tabA = reqSummary(a.m, result.run.seconds); result.run.tabB = reqSummary(b.m, result.run.seconds);
  result.slowest = [...a.m.reqs, ...b.m.reqs].filter(r => r.type !== 'EventSource').sort((x, y) => y.ms - x.ms).slice(0, 15).map(r => ({ ws: r.tag, req: r.method + ' ' + r.p, ms: r.ms, ttfb: r.ttfb, bytes: r.bytes }));
  result.errors = [...new Set([...a.errors, ...b.errors])].slice(0, 20);
  save('work.json', result);
  await browser.close();
  await new Promise(r => { worker.on('exit', r); setTimeout(r, 120000); });
  save('work.json', result);
}


// ---- clicks on Review cards, one after the other as a person does ---------------------------------------------------
async function clicksPhase() {
  const result = { cli: {}, rounds: [] };
  for (const c of [['review', 'list', '--json'], ['needs', '--json'], ['ticket', 'list', '--json'], ['review', 'list', '--json']]) {
    const t0 = Date.now(); let out = '';
    try { out = execFileSync('orch', c, { cwd: WS.A, encoding: 'utf8', timeout: 120000, maxBuffer: 1 << 28, stdio: ['ignore', 'pipe', 'pipe'] }); } catch (e) { out = 'ERR ' + String(e.message).slice(0, 200); }
    let n = null; try { const d = JSON.parse(out); n = Array.isArray(d) ? d.length : (d.cards || d.rows || d.tickets || []).length; } catch (_) {}
    result.cli[c.join(' ') + ' #' + Object.keys(result.cli).length] = { ms: Date.now() - t0, bytes: out.length, n };
  }
  log('cli', JSON.stringify(result.cli));
  const browser = await headless.launch(chromium, {});
  const s = await signedIn(browser, WS.A, { width: 1280, height: 800 }, 'A');
  await s.page.goto(s.base + '/#review'); await usable(s.page).catch(() => {});
  await sleep(2500);
  await s.page.screenshot({ path: path.join(OUT, 'shots', 'clicks-review-before-1280.png') }).catch(() => {});
  const top = () => s.page.evaluate(() => {
    const host = document.querySelector('[data-key="review-host"]') || document.querySelector('main');
    const card = host.querySelector('article.swipe-card:not(.under):not(.under2)') || host;
    return { cards: host.querySelectorAll('article.swipe-card').length, title: ((card.querySelector('h1,h2,h3,strong') || {}).textContent || '').slice(0, 80), buttons: [...card.querySelectorAll('button')].filter(b => b.getClientRects().length && !b.disabled).map(b => b.textContent.trim().replace(/\s+/g, ' ').slice(0, 40)), text: host.innerText.slice(0, 200) };
  }).catch(e => ({ err: String(e.message).slice(0, 100) }));
  const SKIP = /comment|later|skip|open|more|undo|back|close$|^$|copy|show|details|snooze|not now|talk|ask|change/i;
  const n0 = s.m.reqs.length; const tStart = Date.now();
  for (let i = 0; i < 10; i++) {
    const seen = await top();
    const pick = (seen.buttons || []).find(b => !SKIP.test(b));
    const round = { i, at: Date.now() - tStart, cards: seen.cards, title: seen.title, buttons: seen.buttons, pick };
    result.rounds.push(round);
    if (!pick) { round.note = 'no answer button found'; log('click', i, JSON.stringify(seen).slice(0, 300)); break; }
    try {
      const host = s.page.locator('[data-key="review-host"]');
      await host.locator('article.swipe-card:not(.under):not(.under2) button').filter({ hasText: pick.slice(0, 20) }).first().click({ timeout: 4000 });
      await sleep(250);
      const use = s.page.locator('.swipe-chooser-use, [data-key="review-host"] button:has-text("Use ")').first();
      if (await use.count() && await use.isVisible().catch(() => false)) { await use.click({ timeout: 3000 }).catch(() => {}); round.used = true; }
    } catch (e) { round.err = String(e.message).split('\n')[0].slice(0, 160); }
    log('click', i, 'cards', seen.cards, 'pick', pick, round.err || '');
    await sleep(1200);  // a person reads the next card for a second
  }
  // wait until every click was answered (or 4 minutes)
  const end = Date.now() + 240000;
  while (Date.now() < end && [...s.m.open.values()].some(r => /\/api\/act/.test(r.u))) await sleep(500);
  await sleep(6500);  // the undo time of the last answer
  while (Date.now() < end && [...s.m.open.values()].some(r => /\/api\/act/.test(r.u))) await sleep(500);
  result.acts = s.m.reqs.slice(n0).filter(r => /\/api\/act/.test(r.p)).map(r => ({ at: r.t0 - tStart, ms: r.ms, status: r.status, bytes: r.bytes }));
  result.stillOpen = [...s.m.open.values()].filter(r => /\/api\/act/.test(r.u)).map(r => Date.now() - r.t0);
  result.otherSlow = s.m.reqs.slice(n0).filter(r => r.type !== 'EventSource' && !/\/api\/act/.test(r.p)).sort((a, b) => b.ms - a.ms).slice(0, 8).map(r => [r.method + ' ' + r.p, r.ms]);
  result.after = await top();
  result.errors = [...new Set(s.errors)].slice(0, 10);
  await s.page.screenshot({ path: path.join(OUT, 'shots', 'clicks-review-after-1280.png') }).catch(() => {});
  log('acts', JSON.stringify(result.acts));
  save('clicks.json', result);
  await browser.close();
}

// keep: does the page give its nodes and listeners back? Walk Home <> Tickets, force a clean-up, count.
async function keepPhase(rounds) {
  const browser = await headless.launch(chromium, {});
  const s = await signedIn(browser, WS.A, { width: 1280, height: 800 }, 'keep');
  await cdpReady(s);
  const rows = [];
  const count = async label => {
    for (let i = 0; i < 3; i++) { await s.cdp.send('HeapProfiler.collectGarbage'); await sleep(400); }
    const m = await metrics(s.cdp);
    const live = await s.page.evaluate(() => document.getElementsByTagName('*').length);
    rows.push({ label, nodes: m.nodes, listeners: m.listeners, heapMb: m.heapMb, inDocument: live });
    log('keep', label, JSON.stringify(rows[rows.length - 1]));
  };
  await s.page.evaluate(() => { location.hash = '#home'; }); await sleep(3000);
  await count('start home');
  const walks = { tickets: ['#tickets?layout=list', '#home'], board: ['#tickets?layout=board', '#home'], review: ['#review', '#home'], rest: ['#home'] };
  for (const [name, hashes] of Object.entries(walks)) {
    for (let r = 1; r <= rounds; r++) {
      for (const h of hashes) { await s.page.evaluate(x => { location.hash = x; }, h); await sleep(name === 'rest' ? 6000 : 2500); }
      if (r % 5 === 0 || r === rounds) await count(name + ' x' + r + ' (on home)');
    }
  }
  save('keep.json', { rounds, rows, errors: [...new Set(s.errors)].slice(0, 10) });
  await browser.close();
}
async function cdpReady(s) { await s.cdp.send('HeapProfiler.enable').catch(() => {}); }

// keep2: which object keeps the left pages? Maps keyed by a select element are recorded (init script); after the
// walk the selects no longer in the document are dropped from them and the count is taken again.
async function keep2Phase(rounds) {
  process.env.F6_SELMAP = '1';
  const browser = await headless.launch(chromium, {});
  const s = await signedIn(browser, WS.A, { width: 1280, height: 800 }, 'keep2');
  await cdpReady(s);
  const rows = [];
  const count = async label => {
    for (let i = 0; i < 3; i++) { await s.cdp.send('HeapProfiler.collectGarbage'); await sleep(400); }
    const m = await metrics(s.cdp);
    const sel = await s.page.evaluate(() => ({ inDocument: document.getElementsByTagName('*').length, selectsInDocument: document.querySelectorAll('select').length,
      maps: [...(window.__selMaps || [])].map(mp => ({ size: mp.size, notInDocument: [...mp.keys()].filter(k => !k.isConnected).length, treeNodesHeld: [...mp.keys()].filter(k => !k.isConnected).reduce((a, k) => { let r = k; while (r.parentNode) r = r.parentNode; return a.add(r); }, new Set()).size })) }));
    rows.push({ label, nodes: m.nodes, listeners: m.listeners, heapMb: m.heapMb, ...sel });
    log('keep2', JSON.stringify(rows[rows.length - 1]));
  };
  await s.page.evaluate(() => { location.hash = '#home'; }); await sleep(3000);
  await count('start home');
  for (let r = 1; r <= rounds; r++) {
    for (const h of ['#tickets?layout=list', '#home']) { await s.page.evaluate(x => { location.hash = x; }, h); await sleep(2500); }
    if (r % 5 === 0 || r === rounds) await count('tickets x' + r + ' (on home)');
  }
  const dropped = await s.page.evaluate(() => { let n = 0; for (const mp of (window.__selMaps || [])) for (const k of [...mp.keys()]) if (!k.isConnected) { mp.delete(k); n++; } return n; });
  await count('after dropping ' + dropped + ' selects that are not in the document from the map');
  save('keep2.json', { rounds, rows, errors: [...new Set(s.errors)].slice(0, 10) });
  await browser.close();
}

// snap: a heap snapshot after 4 visits of the Tickets list (on Home, after a forced clean-up), for heapwho.py
async function snapPhase(rounds) {
  const browser = await headless.launch(chromium, {});
  const s = await signedIn(browser, WS.A, { width: 1280, height: 800 }, 'snap');
  await cdpReady(s);
  await s.page.evaluate(() => { location.hash = '#home'; }); await sleep(3000);
  for (let r = 1; r <= rounds; r++) for (const h of ['#tickets?layout=list', '#home']) { await s.page.evaluate(x => { location.hash = x; }, h); await sleep(2500); }
  for (let i = 0; i < 3; i++) { await s.cdp.send('HeapProfiler.collectGarbage'); await sleep(400); }
  log('snap', JSON.stringify(await metrics(s.cdp)));
  const file = fs.createWriteStream(path.join(OUT, 'heap.heapsnapshot'));
  s.cdp.on('HeapProfiler.addHeapSnapshotChunk', e => file.write(e.chunk));
  await s.cdp.send('HeapProfiler.takeHeapSnapshot', { reportProgress: false, captureNumericValue: false });
  await new Promise(r => file.end(r));
  log('snap saved', fs.statSync(path.join(OUT, 'heap.heapsnapshot')).size);
  await browser.close();
}

(async () => {
  log('phase', phase, 'load', fs.readFileSync('/proc/loadavg', 'utf8').trim());
  if (phase === 'pages') await pagesPhase(1280);
  else if (phase === 'phone') await pagesPhase(390);
  else if (phase === 'polls') await pollsPhase(ARG || 90);
  else if (phase === 'idle') await idlePhase(ARG || 1800);
  else if (phase === 'work') await workPhase(ARG || 720);
  else if (phase === 'clicks') await clicksPhase();
  else if (phase === 'snap') await snapPhase(ARG || 4);
  else if (phase === 'keep2') await keep2Phase(ARG || 10);
  else if (phase === 'keep') await keepPhase(ARG || 10);
  else if (phase === 'addons') { process.env.F6_ONLY = 'addons'; await pagesPhase(1280, '-addons'); }
  else if (phase === 'procs') console.log(JSON.stringify(procs().map(p => [p.pid, kind(p), Math.round(p.pss / 1024), p.cpu, p.cmd.slice(0, 150)]), null, 0).replace(/\],\[/g, '],\n['));
  log('phase', phase, 'done');
})().catch(e => { console.error(e); process.exit(1); });
