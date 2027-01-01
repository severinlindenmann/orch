#!/usr/bin/env node
// Page smoke test (CI job `page-smoke`): loads EVERY screen of e2e/focus_insights_shots.cjs (SCREENS: the Work
// part of Usage and the dashboard screens) in headless Chromium at 1280 wide against its fixture server, and FAILS on:
//   - any console error or uncaught exception (pageerror),
//   - any failed request (script, stylesheet, fetch) or HTTP status >= 400,
// A page that throws at load must never reach develop (#525 lost holdText; nothing caught it).
// Then it runs the UX checks of the master gallery (workspace/src/orch_ui/tests/ux_checks.cjs: self-test first, then
// sideways scroll, target size, focus mark, reduced motion, text contrast), and the click-through of the new Focus
// (e2e/focus_d/clickthrough.cjs: its ready steps at three widths), and the dashboard browser tests (e2e/dash_*.cjs:
// Lessons, Run now, Allow script, Sync card, page health at 1280/1920/390/320, same numbers on every page, Live bar
// room, Focus summary label after a reload, the Work part of Usage). They run here
// because the CI job `page-smoke` is the one that has Chromium. The dashboard click-throughs (every dashboard feature)
// have their own job, `dashboard-clickthroughs` (they no longer fit in this job's 10 minutes).
//
// CI runs it in three parts, each a job of its own (ORCH-1654: all in one job grew to its 10 minutes and was cancelled):
//   node e2e/focus_insights_smoke.cjs                  everything (exit 0 = all clean)
//   node e2e/focus_insights_smoke.cjs --part pages     the screens, the UX checks and the dashboard tests
//   node e2e/focus_insights_smoke.cjs --part focus-1   the first half of the Focus click-through (focus-2: the second)
// AXE_CORE_JS=<axe.min.js>: the Focus click-through also runs axe-core and fails on a serious or critical finding.
// Side by side (ORCH-6997): the pages part runs the screens and UX checks beside the dashboard tests, and a Focus part
// runs the click-through in two processes, each with half the widths (own dashboard server and browser). SMOKE_LANES=1: one after the other (a computer that runs all parts at once).
// SMOKE_BUDGET_S=<seconds>: stop with the page, test or click-through step that was running when the time is up, before
// the CI job's own limit cancels it without a word (a cancelled job gives develop no verdict).
'use strict';
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn, execFileSync } = require('node:child_process');
const { SCREENS, startExtra, playwright } = require('./focus_insights_shots.cjs');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const { laneWidths } = require('./focus_d/clickthrough.cjs');

process.env.FOCUS_SHOTS_SETTLE_MS = process.env.FOCUS_SHOTS_SETTLE_MS || '2500';
const FOCUS_PARTS = 2;
const PARTS = ['all', 'pages', ...Array.from({ length: FOCUS_PARTS }, (_, i) => `focus-${i + 1}`)];
const DASH_TESTS = ['dash_lessons', 'dash_run_now', 'dash_allow_script', 'dash_sync_card', 'dash_page_health', 'dash_same_numbers', 'dash_live_room', 'dash_live_narrow', 'dash_focus_summary_label', 'dash_more_below', 'dash_chat_read_once', 'dash_helper_row', 'dash_usage_work', 'dash_at_once'];

const argv = process.argv.slice(2);
const part = argv[0] === '--part' ? argv[1] : argv.length ? null : 'all';
if (!PARTS.includes(part) || argv.length > 2) {
  console.error(`usage: node e2e/focus_insights_smoke.cjs [--part ${PARTS.join('|')}]`);
  process.exit(2);
}

const LANES = Number(process.env.SMOKE_LANES || 2);

// The time guard: what runs now (a screen, a test file, a click-through step through SMOKE_PROGRESS), one entry per
// lane, and the children to stop when the time is up.
const started = Date.now();
const progressDir = fs.mkdtempSync(path.join(os.tmpdir(), 'smoke-progress-')); // one file per lane
const progressFile = lane => path.join(progressDir, `${lane}.txt`);
process.on('exit', () => fs.rmSync(progressDir, { recursive: true, force: true }));
const now = new Map(); // lane -> what it runs
const children = new Map(); // child -> the output it holds back
let stopServers = () => {}; // the screens' fixture servers, while they run in this process
const budget = Number(process.env.SMOKE_BUDGET_S || 0);
const running = () => [...now.values()].join('; and in ') || 'starting';
if (budget > 0) {
  setTimeout(() => {
    let step = '';
    try { step = fs.readdirSync(progressDir).map(f => fs.readFileSync(path.join(progressDir, f), 'utf8').trim()).join('; and at '); } catch { /* the children wrote none */ }
    // the child's whole process group: its fixture servers and its browser too, not only the node script
    // (Chromium ends by itself when its control pipe closes with the process that started it)
    for (const [child, held] of children) {
      if (held.length) fs.writeSync(1, Buffer.concat(held));
      try { process.kill(-child.pid, 'SIGKILL'); } catch { child.kill('SIGKILL'); }
    }
    console.error(`\nPAGE SMOKE OUT OF TIME: stopped after ${budget} s (SMOKE_BUDGET_S) in ${running()}${step ? `, at ${step}` : ''}.`);
    try { stopServers(); } catch { /* exiting anyway */ }
    process.exit(1);
  }, budget * 1000).unref();
}
const at = (what, lane = 'main') => {
  now.set(lane, what);
  try { fs.rmSync(progressFile(lane), { force: true }); } catch { /* only a hint */ }
};
const elapsed = () => `${Math.round((Date.now() - started) / 1000)} s`;

/** Runs a node script with the job's output; resolves to its exit code. `whole`: its output is held back and written
 *  in one piece when it ends, so two lanes do not mix their lines. */
function run(args, env, whole = false, lane = 'main') {
  return new Promise(resolve => {
    const held = [];
    // a process group of its own (detached), so the time guard can stop everything it started
    const child = spawn(process.execPath, args, { stdio: whole ? ['ignore', 'pipe', 'pipe'] : 'inherit', detached: process.platform !== 'win32', env: { ...process.env, SMOKE_PROGRESS: progressFile(lane), ...env } });
    children.set(child, held);
    for (const out of [child.stdout, child.stderr]) if (out) out.on('data', d => held.push(d));
    child.on(whole ? 'close' : 'exit', code => {
      children.delete(child);
      if (held.length) process.stdout.write(Buffer.concat(held));
      resolve(code === null ? 1 : code);
    });
  });
}

async function screens() {
  const { chromium } = playwright();
  const servers = await startExtra(SCREENS);
  stopServers = () => Object.values(servers).forEach(x => x.stop());
  const browser = await headless.launch(chromium);
  const problems = [];
  try {
    for (const s of SCREENS) {
      at(`screen ${s.name}`);
      const srv = servers[s.server];
      const page = await browser.newPage({ viewport: { width: s.smokeWidth || 1280, height: 900 } });
      const note = what => problems.push(`${s.name}: ${what}`);
      page.on('console', m => { if (m.type() === 'error') note(`console error: ${m.text().slice(0, 300)}`); });
      page.on('pageerror', e => note(`uncaught exception: ${String(e.message).slice(0, 300)}`));
      page.on('requestfailed', r => {
        const err = r.failure() && r.failure().errorText;
        // A poll that sends its tag back (If-None-Match) and gets 304 shows in headless Chromium as
        // net::ERR_ABORTED, not as a response (ORCH-1620 sessions poll, ORCH-1640): unchanged, not a failure.
        if (err === 'net::ERR_ABORTED' && r.headers()['if-none-match']) return;
        note(`request failed: ${r.url().replace(srv.base, '')} (${err})`);
      });
      page.on('response', r => { if (r.status() >= 400) note(`HTTP ${r.status()}: ${r.url().replace(srv.base, '')}`); });
      try {
        await page.goto(srv.base + s.url);
        if (s.wait) await page.waitForSelector(s.wait, { timeout: 20000 });
        await s.setup(page, srv.base);
      } catch (e) {
        note(`screen did not load: ${String(e.message).split('\n')[0]}`);
      } finally { await page.close(); }
      console.log(`${s.name}: ${problems.some(p => p.startsWith(s.name + ':')) ? 'PROBLEM' : 'ok'}`);
    }
  } finally { await browser.close(); stopServers(); stopServers = () => {}; }
  if (problems.length) {
    console.error('\nPAGE SMOKE FAILED:\n' + [...new Set(problems)].map(p => '  - ' + p).join('\n'));
    return false;
  }
  console.log(`page smoke ok: ${SCREENS.length} screens`);
  const ux = path.join(__dirname, '../workspace/src/orch_ui/tests/ux_checks.cjs');
  for (const extra of [['--selftest'], []]) {
    at(`UX checks of the master gallery${extra.length ? ' (self-test)' : ''}`);
    if (await run([ux, ...extra]) !== 0) return false;
  }
  at('Dialog close lifecycle (ORCH-2060): Cancel, Escape, nested, trigger gone, next dialog, file viewer');
  if (await run([path.join(__dirname, '../workspace/src/orch_ui/tests/dialog_close.cjs')]) !== 0) return false;
  at('Portal look picker (ORCH-2462): Icon and colour chips use the master look');
  if (await run([path.join(__dirname, 'look_picker_chips.cjs')]) !== 0) return false;
  at('Toast room (ORCH-2485): an error toast that stays hides no control of the page, at 1440 and 390');
  if (await run([path.join(__dirname, '../workspace/src/orch_ui/tests/toast_room.cjs')]) !== 0) return false;
  at('Notifications (ORCH-6881): long text, several, a growing message box, a dialog, the keyboard and time, at 1280, 1920 and 390');
  if (await run([path.join(__dirname, '../workspace/src/orch_ui/tests/notify.cjs')]) !== 0) return false;
  at('More below on the page (ORCH-3527): the pill never lies on a Review card action, at 1280, 1440, 1920 and 390');
  if (await run([path.join(__dirname, '../workspace/src/orch_ui/tests/more_below_page.cjs')]) !== 0) return false;
  at('Review by keyboard (ORCH-5119): focus ring, focus after an answer, nothing focused under the answer bar, at 1280, 640x400 and 360');
  if (await run([path.join(__dirname, '../workspace/src/orch_ui/tests/review_keyboard.cjs')]) !== 0) return false;
  at('Split card head (ORCH-3092): the title breaks no word beside wide controls, at 320, 390, 617, 1280 and 1920');
  if (await run([path.join(__dirname, '../workspace/src/orch_ui/tests/card_head_split.cjs')]) !== 0) return false;
  at('The shared components fit (ORCH-6513): nothing cut off or out of reach in the gallery, at 320, 390, 1280 and 1920');
  if (await run([path.join(__dirname, '../workspace/src/orch_ui/tests/gallery_fits.cjs')]) !== 0) return false;
  at('Add-on menu icons (ORCH-2463): every allowed icon name draws');
  if (await run([path.join(__dirname, '../workspace/src/orch_ui/tests/icons_draw.cjs')]) !== 0) return false;
  return true;
}

// The click-through of the new Focus (draft D, e2e/focus_d): every ready step at every width; `shard` = k/n. One
// process per lane: the steps keep the stand-in server's state in the process, so lanes cannot share one.
async function focus(shard) {
  const out = fs.mkdtempSync(path.join(os.tmpdir(), 'focus-d-'));
  // AXE_CORE_JS (CI sets it): axe-core on every step and width too, a serious or critical finding fails (#2420)
  const axe = process.env.AXE_CORE_JS ? ['--axe', process.env.AXE_CORE_JS] : [];
  const lanes = laneWidths(LANES);
  const codes = await Promise.all(lanes.map((widths, l) => {
    const lane = lanes.length > 1 ? `lane-${l + 1}` : 'main';
    at(`Focus click-through${shard ? ` part ${shard}` : ''} at ${widths.join(' and ')} px`, lane);
    return run([path.join(__dirname, 'focus_d', 'clickthrough.cjs'), '--out', path.join(out, lane), ...(shard ? ['--shard', shard] : []), '--widths', widths.join(','), ...axe], {}, lanes.length > 1, lane);
  }));
  fs.rmSync(out, { recursive: true, force: true });
  return codes.every(code => code === 0);
}

// The dashboard tests (node --test files). They find Playwright through PW_DIR: the global install of the job.
async function dashboard(whole) {
  const PW_DIR = process.env.PW_DIR || execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim();
  const shots = fs.mkdtempSync(path.join(os.tmpdir(), 'dash-e2e-'));
  const failed = [];
  for (const name of DASH_TESTS) {
    at(`dashboard test e2e/${name}.cjs`, 'dashboard');
    if (await run(['--test', path.join(__dirname, name + '.cjs')], { PW_DIR, SHOTS_DIR: path.join(shots, name) }, whole, 'dashboard') !== 0) failed.push(name);
  }
  now.delete('dashboard');
  fs.rmSync(shots, { recursive: true, force: true });
  if (failed.length) console.error('DASHBOARD E2E FAILED: ' + failed.join(', '));
  return !failed.length;
}

// The screens and UX checks, and the dashboard tests: side by side (each starts its own servers on free ports), or
// one after the other with SMOKE_LANES=1. Side by side both run to their end, so one run names every failure.
async function pages() {
  if (LANES < 2) return await screens() && await dashboard(false);
  const done = await Promise.all([screens().then(ok => { now.delete('main'); return ok; }), dashboard(true)]);
  return done.every(Boolean);
}

(async () => {
  let ok = true;
  if (part.startsWith('focus-')) ok = await focus(`${part.slice(6)}/${FOCUS_PARTS}`);
  else ok = await pages();
  if (ok && part === 'all') ok = await focus(null);
  console.log(`page smoke part ${part}: ${ok ? 'ok' : 'FAILED'} in ${elapsed()}`);
  process.exit(ok ? 0 : 1);
})().catch(e => { console.error(`${e && e.stack || e}\n(in ${running()})`); process.exit(1); });
