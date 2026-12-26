// Dashboard at size (ORCH-518): per page the time until it is usable, the bytes it fetched, the bytes of an idle
// minute on Home and the browser memory, on a real dashboard started on a seeded workspace.
// usage: PW_DIR=<folder holding node_modules/playwright> node e2e/perf/measure_dash.cjs <sign-in link> <ticket id>
//          [--idle-seconds 60] [--cpu-pid <the dashboard's process id> [--closed-seconds 60]] [--out result.json]
//          [--addons factory,files,...] [--warm]
// --addons (ORCH-3584, e2e/perf/page_times.py): every core page and these add-on pages instead of the short list.
// --warm: each page is opened a second time right after the first, as the row "<page> (warm)".
// Every row lists the reads and add-on files that answered 400 or more (`failed`: [path, status]).
// The sign-in link comes from `orch start --print-launch-url --no-open` in the seeded workspace (throwaway home).
// "Usable": the page's loading shape is gone and it shows text; for an add-on page the same inside its frame.
// Bytes: what came over the wire (encoded) and unpacked (decoded), counted with the browser's network events.
// Processor (ORCH-2507, with --cpu-pid): the share of one processor the dashboard process and its child processes
// used during the idle Home minute (the tab shown), and with --closed-seconds during that long with no page open.
// The time with no page open comes last, after every page: in the middle it made the state copy older than the
// dashboard's 120 s safety rebuild, and that rebuild then ran during the page loads measured after it.
// Kept (ORCH-5752, with the idle minute): what the browser still holds on Home after KEEP_VISITS visits of the Tickets
// list and a forced clean-up, next to what it held before the first one ("kept" in --out). A page that gives its
// rows back ends where it began; on 24 Dec it held 85 times the nodes after ten visits.
// Prints one table line per page and writes the rows as JSON to --out.
'use strict';
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const { execFileSync } = require('node:child_process');

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const { chromium } = require(path.join(PW, 'playwright'));
const headless = require('../headless.cjs');  // the keychain options (ORCH-615)
const { quiet } = require('./quiet.cjs');

const args = process.argv.slice(2);
const opt = (name, dflt) => { const i = args.indexOf(name); return i < 0 ? dflt : args[i + 1]; };
const [launch, ticketId] = args;
const IDLE = Number(opt('--idle-seconds', '60'));
const OUT = opt('--out', '');
const CPU_PID = Number(opt('--cpu-pid', '0')) || 0;
const CLOSED = CPU_PID ? Number(opt('--closed-seconds', '0')) || 0 : 0;
const LIMIT_MS = Number(opt('--timeout-ms', '120000'));
const ADDONS = (opt('--addons', '') || '').split(',').filter(Boolean);
const WARM = args.includes('--warm');
const KEEP_VISITS = 5;
if (!launch || !ticketId) { console.error('usage: node measure_dash.cjs <sign-in link> <ticket id>'); process.exit(2); }
const base = launch.split('#')[0].replace(/\/$/, '');

const PAGES = [
  ['Home', '#home'],
  ['Tickets list', '#tickets?layout=list'],
  ['Tickets board', '#tickets?layout=board'],
  ['Search', '#tickets?q=invoice'],
  ['Review', '#review'],
  ['One ticket', '#ticket/' + ticketId],
  ['Focus', '#addon/focus'],
  ['Factory', '#addon/factory'],
  ['Insights', '#addon/insights'],
];
// --addons: every page a person opens from the menu (ORCH-3584)
const CORE = [
  ['Home', '#home'],
  ['Tickets list', '#tickets?layout=list'],
  ['Tickets board', '#tickets?layout=board'],
  ['Search', '#tickets?q=invoice'],
  ['Review', '#review'],
  ['One ticket', '#ticket/' + ticketId],
  ['Chat', '#chat'],  // the Live page is the Focus add-on's row (#addon/focus)
  ['Settings', '#settings'],
  ['Documentation', '#docs'],
];
const label = a => a.charAt(0).toUpperCase() + a.slice(1).replace(/-/g, ' ');
const OPEN = ADDONS.length ? [...CORE, ...ADDONS.map(a => [label(a), '#addon/' + a])] : PAGES;

// Processor seconds used so far by process `pid` and its child processes (the dashboard's reader workers), or null
// when it cannot be read (no such process, Windows). Linux: /proc, in hundredths of a second, with the time of
// child processes that already ended; elsewhere `ps`.
function cpuSeconds(pid) {
  if (!pid) return null;
  try {
    let total = 0, found = false;
    if (process.platform === 'linux') {
      for (const name of fs.readdirSync('/proc')) {
        if (!/^\d+$/.test(name)) continue;
        let stat;
        try { stat = fs.readFileSync(`/proc/${name}/stat`, 'utf8'); } catch (_) { continue; }
        const f = stat.slice(stat.lastIndexOf(')') + 2).split(' ');  // from the state on: ppid 1, utime 11, stime 12
        const own = Number(name) === pid;
        if (!own && Number(f[1]) !== pid) continue;
        total += (Number(f[11]) + Number(f[12]) + (own ? Number(f[13]) + Number(f[14]) : 0)) / 100;
        found = found || own;
      }
      return found ? total : null;
    }
    if (process.platform === 'win32') return null;
    for (const line of execFileSync('ps', ['-axo', 'pid=,ppid=,time='], { encoding: 'utf8' }).split('\n')) {
      const [id, parent, time] = line.trim().split(/\s+/);
      if (!time || (Number(id) !== pid && Number(parent) !== pid)) continue;
      const [rest, days] = time.includes('-') ? time.split('-').reverse() : [time, '0'];
      total += rest.split(':').reduce((sum, part) => sum * 60 + Number(part), 0) + Number(days) * 86400;
      found = found || Number(id) === pid;
    }
    return found ? total : null;
  } catch (_) { return null; }
}
// percent of one processor between two cpuSeconds() readings `seconds` apart, one decimal; null without both
const cpuPct = (a, b, seconds) => (a == null || b == null ? null : Math.max(0, Math.round((b - a) / seconds * 1000) / 10));

function meter(cdp) {
  const m = { enc: 0, dec: 0, reqs: 0, byPath: {}, reads: [], all: [], failed: [] };
  const urls = new Map(), began = new Map();
  cdp.on('Network.requestWillBeSent', e => { urls.set(e.requestId, e.request.url); began.set(e.requestId, Date.now()); m.reqs++; });
  cdp.on('Network.dataReceived', e => { m.dec += e.dataLength; });
  // a read or an add-on file that answered 400 or more (ORCH-3584: Files answered 502 and showed nothing)
  cdp.on('Network.responseReceived', e => {
    let p = e.response.url; try { p = new URL(p).pathname; } catch (_) { /* keep */ }
    if (e.response.status >= 400 && /^\/(api|addon)\//.test(p)) m.failed.push([p, e.response.status, Date.now()]);
  });
  cdp.on('Network.loadingFinished', e => {
    m.enc += e.encodedDataLength;
    const u = urls.get(e.requestId) || '';
    let p = u; try { p = new URL(u).pathname; } catch (_) { /* data: urls */ }
    m.byPath[p] = (m.byPath[p] || 0) + e.encodedDataLength;
    // when each read and page began and ended, so a slow page shows what it waited for (ORCH-2288)
    if (/^\/(api|addon)\//.test(p)) m.reads.push([p, began.get(e.requestId), Date.now()]);
    m.all.push([p, began.get(e.requestId), Date.now()]);  // the files too: a first load fetches every one (ORCH-2391)
  });
  cdp.on('Network.webSocketFrameReceived', e => { m.enc += (e.response.payloadData || '').length; m.dec += (e.response.payloadData || '').length; });
  // an event stream never finishes loading, so loadingFinished never counts it: count each message as it arrives
  cdp.on('Network.eventSourceMessageReceived', e => {
    const n = (e.data || '').length;
    m.dec += n; m.enc += n;
    let p = urls.get(e.requestId) || ''; try { p = new URL(p).pathname; } catch (_) { /* keep */ }
    m.byPath[p] = (m.byPath[p] || 0) + n;
    const t = Date.now();
    m.reads.push(['event ' + (e.eventName || '') + ' ' + (e.data || '').slice(0, 120), t, t]);  // what the page was told
  });
  return m;
}
const snap = m => ({ enc: m.enc, dec: m.dec, reqs: m.reqs, byPath: { ...m.byPath } });
const diff = (a, b) => {
  const byPath = {};
  for (const [k, v] of Object.entries(b.byPath)) { const d = v - (a.byPath[k] || 0); if (d > 0) byPath[k] = d; }
  return { enc: b.enc - a.enc, dec: b.dec - a.dec, reqs: b.reqs - a.reqs, byPath };
};

// a part still loading counts only when it is on screen: a tab panel that is not shown keeps its skeleton until that
// tab opens (Settings > About, ORCH-3584)
const SHOWN = () => {
  const m = document.querySelector('main') || document.body;
  const busy = m ? [...m.querySelectorAll('[aria-busy="true"]')].some(x => x.getClientRects().length > 0) : true;
  return !!m && !busy && m.innerText.trim().length > 20;
};

// "Page not found" shows its text at once: without this an address that is no page any more counted as a fast page
async function found(page) {
  if (await page.$('main [data-key="not-found"]')) throw new Error('the dashboard says Page not found');
}

async function usable(page, isAddon) {
  if (!isAddon) { await page.waitForFunction(SHOWN, null, { timeout: LIMIT_MS, polling: 50 }); return found(page); }
  // An add-on page runs in a frame on its own port (another origin), or the dashboard draws it itself (Focus, the
  // live wall: no frame, ORCH-526 / ORCH-2271). Wait for whichever comes: a frame, or the page shown without one.
  const deadline = Date.now() + LIMIT_MS;
  const how = await page.waitForFunction(() => {  // SHOWN, plus the frame (a page function cannot call SHOWN)
    const m = document.querySelector('main') || document.body;
    if (m && m.querySelector('iframe.embed')) return 'frame';  // the add-on's frame, not a result preview on the wall
    const busy = [...(m ? m.querySelectorAll('[aria-busy="true"]') : [])].some(x => x.getClientRects().length > 0);
    return !!m && !busy && m.innerText.trim().length > 20 ? 'page' : false;
  }, null, { timeout: LIMIT_MS, polling: 50 });
  if ((await how.jsonValue()) === 'page') return found(page);
  const handle = await page.$('main iframe.embed');
  if (!handle) throw new Error('the add-on frame went away');
  let frame = null;
  while (!frame && Date.now() < deadline) { frame = await handle.contentFrame(); if (!frame) await page.waitForTimeout(50); }
  if (!frame) throw new Error('the add-on frame never loaded');
  await frame.waitForFunction(SHOWN, null, { timeout: Math.max(1000, deadline - Date.now()), polling: 50 });
}

async function heapMb(cdp) {
  const r = await cdp.send('Runtime.getHeapUsage').catch(() => null);
  return r ? Math.round(r.usedSize / 1048576) : null;
}

// the nodes and listeners the browser holds after its own clean-up, those no longer in the document included
async function held(cdp) {
  for (let i = 0; i < 3; i++) { await cdp.send('HeapProfiler.collectGarbage'); await new Promise(r => setTimeout(r, 300)); }
  const got = Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics.map(x => [x.name, x.value]));
  return { nodes: got.Nodes, listeners: got.JSEventListeners };
}
async function visit(page, hash) {
  await page.evaluate(h => { location.hash = h; }, hash);
  await page.waitForTimeout(500);
  await usable(page, false);
  await page.waitForTimeout(1500);  // the Start buttons of the rows fill in after the page shows
}

(async () => {
  const browser = await headless.launch(chromium, {});
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Performance.enable');
  const m = meter(cdp);
  const rows = [];
  let kept = null;
  // first load: sign in, then the first Home with a cold cache
  let t0 = Date.now(), s0 = snap(m);
  let firstErr = null;
  try {
    await page.goto(launch);
    await page.waitForFunction(() => !location.hash.includes('launch='), null, { timeout: LIMIT_MS });
    await usable(page, false);
  } catch (e) { firstErr = String(e.message || e).split('\n')[0]; }
  // every request of the first load with when it began and ended (ms from the start), files included: the row
  // sat at its limit with nothing to show what it waited for (ORCH-2391)
  const firstMs = firstErr ? null : Date.now() - t0;
  const firstReads = m.all.filter(r => r[1] >= t0).map(([p, a, b]) => [p, a - t0, b - t0]);
  rows.push({ page: 'First load', ms: firstMs, err: firstErr, ...diff(s0, snap(m)), reads: firstReads, heapMb: await heapMb(cdp) });
  if (firstErr) {  // the state is still being built: wait for it once more, so the other pages measure a built state
    try { await usable(page, false); } catch (_) { /* the pages below report their own time */ }
  }
  const opens = OPEN.flatMap(([n, h]) => (WARM ? [[n, h], [n + ' (warm)', h]] : [[n, h]]));
  for (const [name, hash] of opens) {
    // A fresh page each time: the time a person waits when opening it by its link. The page before is left
    // first, outside the time: going to the link from it and then reloading counted that page's own switch
    // and teardown (0.5 to 1.5 s after Tickets or Review at 10,000 tickets) on top of the load (ORCH-2289).
    await page.goto('about:blank').catch(() => {});
    s0 = snap(m); t0 = Date.now();
    let ms = null, err = null;
    try {
      await page.goto(base + '/' + hash);
      await usable(page, hash.startsWith('#addon/'));
      ms = Date.now() - t0;
    } catch (e) {
      err = String(e.message || e).split('\n')[0];
      // what kept the page loading: the parts still marked busy, or how little text it shows (ORCH-3584)
      const why = await page.evaluate(() => {
        const m = document.querySelector('main') || document.body;
        if (!m) return 'no page';
        const busy = [...m.querySelectorAll('[aria-busy="true"]')].filter(x => x.getClientRects().length > 0).slice(0, 5).map(x => x.dataset.key || x.id || x.className || x.tagName);
        return busy.length ? 'still loading: ' + busy.join(', ') : 'shows ' + m.innerText.trim().length + ' characters';
      }).catch(() => '');
      if (why) err += ' (' + why + ')';
    }
    await page.waitForTimeout(500);
    const reads = m.reads.filter(r => r[1] >= t0).map(([p, a, b]) => [p, a - t0, b - t0]);
    const failed = m.failed.filter(r => r[2] >= t0).map(([p, status]) => [p, status]);
    rows.push({ page: name, ms, err, ...diff(s0, snap(m)), reads, failed, heapMb: await heapMb(cdp) });
  }
  // an idle minute on Home: nothing clicked, the tab shown (--idle-seconds 0: page times only, ORCH-2370)
  if (IDLE > 0) {
    await page.goto('about:blank').catch(() => {});
    await page.goto(base + '/#home');
    await usable(page, false).catch(() => {});
    await page.waitForTimeout(3000);
    const rest = await quiet(() => cpuSeconds(CPU_PID), ms => page.waitForTimeout(ms));  // no build still running
    s0 = snap(m);
    const c0 = cpuSeconds(CPU_PID);
    await page.waitForTimeout(IDLE * 1000);
    const withPage = cpuPct(c0, cpuSeconds(CPU_PID), IDLE);
    const idle = diff(s0, snap(m));
    const top = Object.entries(idle.byPath).sort((a, b) => b[1] - a[1]).slice(0, 5);
    const row = { page: `Idle Home ${IDLE} s`, ms: null, ...idle, byPath: Object.fromEntries(top), heapMb: await heapMb(cdp) };
    if (CPU_PID) { row.cpuPct = withPage; row.rest = rest; }
    rows.push(row);
    try {
      const before = await held(cdp);
      for (let i = 0; i < KEEP_VISITS; i++) { await visit(page, '#tickets?layout=list'); await visit(page, '#home'); }
      kept = { visits: KEEP_VISITS, before, after: await held(cdp) };
    } catch (e) { kept = { visits: KEEP_VISITS, err: String(e.message || e).split('\n')[0] }; }
  }
  await browser.close();
  let cpuNoPagePct = null;
  if (CLOSED > 0) {
    // no page open: the browser is closed, and a build that was running gets 10 s to end first
    await new Promise(r => setTimeout(r, 10000));
    const c0 = cpuSeconds(CPU_PID);
    await new Promise(r => setTimeout(r, CLOSED * 1000));
    cpuNoPagePct = cpuPct(c0, cpuSeconds(CPU_PID), CLOSED);
    const idleRow = rows.find(r => r.page.startsWith('Idle Home'));
    if (idleRow) idleRow.cpuNoPagePct = cpuNoPagePct;  // one run measures both: the idle row carries both
  }
  const kb = n => (n / 1024).toFixed(0).padStart(8) + ' KB';
  for (const r of rows) {
    console.log(`${r.page.padEnd(22)} ${r.ms == null ? (r.err ? 'FAILED' : '   -   ').padStart(9) : (r.ms / 1000).toFixed(2).padStart(7) + ' s'}  wire ${kb(r.enc)}  unpacked ${kb(r.dec)}  ${String(r.reqs).padStart(4)} req  heap ${r.heapMb} MB${r.err ? '  ' + r.err : ''}${(r.failed || []).length ? '  failed: ' + r.failed.map(f => f.join(' ')).join(', ') : ''}`);
  }
  const cpu = rows.find(r => r.cpuPct != null);
  if (cpu) console.log(`Idle dashboard, Home open: ${cpu.cpuPct}% of one processor (measured ${cpu.rest.waited} s later${cpu.rest.calm === false ? ', it never came to rest' : ''})`);
  if (cpuNoPagePct != null) console.log(`Idle dashboard, no page open: ${cpuNoPagePct}% of one processor`);
  if (kept) console.log(`Kept after ${kept.visits} visits of Tickets: ${kept.err || `${kept.before.nodes} -> ${kept.after.nodes} nodes, ${kept.before.listeners} -> ${kept.after.listeners} listeners`}`);
  if (errors.length) console.log('page errors:', [...new Set(errors)].slice(0, 5).join(' | '));
  if (OUT) fs.writeFileSync(OUT, JSON.stringify({ rows, errors: [...new Set(errors)], cpuNoPagePct, kept }, null, 1));
})().catch(e => { console.error(e); process.exit(1); });
