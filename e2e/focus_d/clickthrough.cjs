#!/usr/bin/env node
// The click-through of the new Focus (draft D, ORCH-261). The steps live in e2e/focus_d/steps.cjs.
//
//   node e2e/focus_d/clickthrough.cjs [--out DIR]               ready steps in the real dashboard, pending ones listed
//   node e2e/focus_d/clickthrough.cjs --target draft [--repo P] the reference pictures of every step in the draft D mockup
//   node e2e/focus_d/clickthrough.cjs --only 1,2,9               only these step numbers
//   node e2e/focus_d/clickthrough.cjs --shard 2/2                every second ready step, starting with the second (CI
//                                                                runs the parts in jobs of their own, ORCH-1654)
//   node e2e/focus_d/clickthrough.cjs --lanes 2                  the widths of a step side by side in 2 lanes, each with
//                                                                its own dashboard server and browser (ORCH-6997)
//   node e2e/focus_d/clickthrough.cjs --only 18 --video          also a recording of each step: <out>/<picture>-<width>.webm
//   node e2e/focus_d/clickthrough.cjs --list                     print the click-through, no browser
//   node e2e/focus_d/clickthrough.cjs --write-md                 write e2e/focus_d/CLICKTHROUGH.md from the steps
//   node e2e/focus_d/clickthrough.cjs --axe [axe.min.js]         also run axe-core on every step and width: a serious or
//                                                                critical finding fails the step (ORCH-1360). Found in
//                                                                AXE_CORE_JS, PW_DIR or e2e/full/web/node_modules.
//
// Dashboard target: the real dashboard server and today's Focus server, each on fake data in a throw-away home under
// ~/.orch-test, started with `env -i` (HOME, USERPROFILE and ORCH_HOME in that folder, ORCH_HOME_STRICT=1), so the
// orch of this computer is never touched. Chromium runs in a fresh context (no profile folder) with --use-mock-keychain
// --password-store=basic (no keychain window). Pictures: <out>/<step picture>-<width>.png (draft: <key>-<width>-draft.png),
// plus <out>/report.md. Exit 0 = every ready step passed at every width; pending steps never fail the run.
'use strict';
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const headless = require('../headless.cjs'); // the keychain options (ORCH-615)
const { spawn, execFileSync } = require('node:child_process');
const { STEPS, SIZES, toastCovers } = require('./steps.cjs');

const REPO = path.resolve(__dirname, '..', '..');
const MD = path.join(__dirname, 'CLICKTHROUGH.md');
const MOCKUP = 'workspace-addons/dashboard/mockup/focus/focus-v4d.html';
// Runs in the page: the filled buttons a person sees on the screen (UX checklist B2: one at most, as in draft D).
const FILLED = () => [...document.querySelectorAll('.btn.primary')].filter(b => {
  const r = b.getBoundingClientRect(), cs = getComputedStyle(b);
  return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
}).map(b => `"${(b.getAttribute('aria-label') || b.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 40)}"`);

function args(argv) {
  const o = { target: 'dashboard', out: path.join(os.tmpdir(), 'focus-d-clickthrough'), repo: REPO, only: null, lanes: 1 };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--list') o.list = true;
    else if (a === '--write-md') o.writeMd = true;
    else if (a === '--target') o.target = argv[++i];
    else if (a === '--out') o.out = path.resolve(argv[++i].replace(/^~/, os.homedir()));
    else if (a === '--repo') o.repo = path.resolve(argv[++i].replace(/^~/, os.homedir()));
    else if (a === '--only') o.only = new Set(argv[++i].split(',').map(Number));
    else if (a === '--shard') {
      const m = /^(\d+)\/(\d+)$/.exec(argv[++i] || '');
      if (!m || +m[1] < 1 || +m[1] > +m[2]) throw new Error('--shard is <part>/<parts>, such as 1/2');
      o.shard = [+m[1], +m[2]];
    }
    else if (a === '--video') o.video = true;
    else if (a === '--lanes') {
      o.lanes = Number(argv[++i]);
      if (!Number.isInteger(o.lanes) || o.lanes < 1) throw new Error('--lanes is a number from 1 up, such as 2');
    }
    else if (a === '--axe') o.axe = argv[i + 1] && !argv[i + 1].startsWith('--') ? path.resolve(argv[++i]) : 'find';
    else throw new Error(`unknown option ${a}`);
  }
  if (!['dashboard', 'draft'].includes(o.target)) throw new Error(`--target is dashboard or draft, not ${o.target}`);
  return o;
}

// SMOKE_PROGRESS (set by e2e/focus_insights_smoke.cjs): the step running now, so a run that is stopped for time can
// name it (ORCH-1654)
const progress = what => { if (process.env.SMOKE_PROGRESS) try { fs.writeFileSync(process.env.SMOKE_PROGRESS, what); } catch { /* only a hint */ } };

/** The steps to click (todo) and the steps to report (listed: todo plus the pending and skipped ones). --shard k/n
 *  takes every n-th ready step from the k-th (the long and short steps spread evenly); part 1 also lists the rest. */
function pick(o) {
  const steps = STEPS.filter(s => !o.only || o.only.has(s.n));
  const ready = o.target === 'draft' ? steps.filter(s => s.draft) : steps.filter(s => !s.waits && s.run);
  const [k, n] = o.shard || [1, 1];
  const todo = ready.filter((s, i) => i % n === k - 1);
  return { todo, listed: steps.filter(s => todo.includes(s) || (k === 1 && !ready.includes(s))) };
}

/** Runs fn(size, lane) for every size: the sizes are dealt to the lanes in order (first half, second half), the lanes
 *  run side by side and one lane runs its sizes one after the other. Resolves to fn's answers in the order of `sizes`. */
async function sideBySide(sizes, lanes, fn) {
  const per = Math.ceil(sizes.length / lanes.length);
  const out = new Array(sizes.length);
  const done = await Promise.allSettled(lanes.map(async (lane, l) => {
    for (let i = l * per; i < Math.min(sizes.length, (l + 1) * per); i++) out[i] = await fn(sizes[i], lane);
  }));
  const broke = done.find(d => d.status === 'rejected'); // only once every lane has stopped
  if (broke) throw broke.reason;
  return out;
}

const shot = (s, w, draft) => `${s.pic}-${w}${draft ? '-draft' : ''}.png`;

/** The click-through as Markdown: what testers read, and what --write-md keeps in the repo. */
function markdown() {
  const ready = STEPS.filter(s => !s.waits).length;
  const out = [
    '# Click-through: the new Focus (draft D)',
    '',
    'Generated from `e2e/focus_d/steps.cjs` by `node e2e/focus_d/clickthrough.cjs --write-md`; do not edit by hand.',
    `${STEPS.length} steps: ${ready} ready (the script clicks them), ${STEPS.length - ready} pending (not built yet).`,
    '',
    'For every step take one picture at each width: ' + SIZES.map(([w]) => w).join(', ') + '. The name is given per step;',
    'the runner saves them as `<name>-<width>.png`, and `--target draft` saves the draft D picture beside it as',
    '`<name>-<width>-draft.png`.',
    '',
    'How to run: see `e2e/focus_d/README.md`.',
    '',
  ];
  for (const s of STEPS) {
    out.push(`## ${s.n}. ${s.title}`, '');
    out.push(`- Part: ${s.area}${s.feature.length ? ` (draft D feature ${s.feature.join(', ')})` : ''}`);
    out.push(`- State: ${s.waits ? `pending, waits for: ${s.waits}` : 'ready, clicked by the script'}`);
    if (s.reduce) out.push('- Reduced motion on for this step.');
    out.push(`- Pictures: ${SIZES.map(([w]) => '`' + shot(s, w) + '`').join(', ')}`, '');
    out.push('Do:', '', ...s.do.map((x, i) => `${i + 1}. ${x}`), '');
    out.push('Must be seen:', '', ...s.see.map(x => `- ${x}`), '');
  }
  return out.join('\n');
}

function playwright() {
  for (const p of [process.env.PW_DIR, path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules')]) {
    if (p) try { return require(path.join(p, 'playwright')); } catch (e) { /* next */ }
  }
  try { return require('playwright'); } catch (e) { /* global */ }
  return require(path.join(execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim(), 'playwright'));
}

const freePort = () => new Promise((ok, no) => {
  const s = net.createServer();
  s.once('error', no);
  s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => ok(p)); });
});

/** A fixture server in its own throw-away home. Resolves { base, stop }; stop kills only this child and its folder. */
async function serve(project, script, tag) {
  const root = path.join(os.homedir(), '.orch-test');
  fs.mkdirSync(root, { recursive: true });
  const dir = fs.mkdtempSync(path.join(root, `${tag}-`));
  const port = await freePort();
  const env = { HOME: dir, USERPROFILE: dir, ORCH_HOME: path.join(dir, 'orch'), ORCH_HOME_STRICT: '1', PATH: process.env.PATH,
    UV_CACHE_DIR: process.env.UV_CACHE_DIR || path.join(os.homedir(), '.cache', 'uv') };
  const child = spawn('env', ['-i', ...Object.entries(env).map(([k, v]) => `${k}=${v}`),
    'uv', 'run', '--project', project, 'python', script, dir, String(port)], { cwd: REPO, stdio: ['ignore', 'pipe', 'pipe'] });
  let log = '';
  child.stderr.on('data', d => { log += d; });
  const stop = () => {
    try { process.kill(child.pid); } catch (e) { /* gone */ }
    if (path.dirname(dir) === root && path.basename(dir).startsWith(`${tag}-`)) fs.rmSync(dir, { recursive: true, force: true });
  };
  try {
    await new Promise((ok, no) => {
      child.stdout.on('data', d => { if (String(d).includes('ready')) ok(); });
      child.once('exit', c => no(new Error(`${tag} server exited (${c}): ${log.slice(-800)}`)));
      setTimeout(() => no(new Error(`${tag} server did not start: ${log.slice(-800)}`)), 120000);
    });
  } catch (e) { stop(); throw e; }
  return { base: `http://127.0.0.1:${port}`, stop };
}

// axe-core for --axe: the file given, AXE_CORE_JS, or the package next to Playwright / in e2e/full/web.
function axeSource(want) {
  if (want !== 'find') return fs.readFileSync(want, 'utf8');
  if (process.env.AXE_CORE_JS) return fs.readFileSync(process.env.AXE_CORE_JS, 'utf8');
  const paths = [process.env.PW_DIR, path.join(REPO, 'e2e/full/web/node_modules'), REPO].filter(Boolean);
  try { return fs.readFileSync(require.resolve('axe-core/axe.min.js', { paths }), 'utf8'); } catch (e) {
    throw new Error('--axe: axe-core not found (npm i axe-core@4.10.2 in e2e/full/web, or set AXE_CORE_JS)');
  }
}

// Serious and critical axe-core findings on the page as it is now, one line each.
async function axeProblems(page, src) {
  await page.evaluate(src);  // evaluate, not a script tag: the dashboard's content policy refuses inline scripts
  const found = await page.evaluate(async () => {
    // A button partly under an open popover or menu is not a size problem: the person uses the menu then, and axe
    // already skips a button the menu hides whole (ORCH-3274: the status pill's popover over a pinned question card).
    const pops = [...document.querySelectorAll('.live-pop, .menu-pop')].map(p => [p, p.getBoundingClientRect()]).filter(([, r]) => r.width && r.height);
    const underPop = sel => {
      const el = document.querySelector(sel), r = el?.getBoundingClientRect();
      return !!r && pops.some(([p, q]) => !p.contains(el) && r.left < q.right && r.right > q.left && r.top < q.bottom && r.bottom > q.top);
    };
    // The same for a button of a message scrolled half under the line that stays at the top of its chat (ORCH-4701):
    // scrolling on shows it whole. Only when the whole button is large enough.
    const underLine = sel => {
      const el = document.querySelector(sel), line = el?.closest('.live-chat')?.querySelector(':scope > .live-chat-src');
      if (!line || line.contains(el)) return false;
      const r = el.getBoundingClientRect(), q = line.getBoundingClientRect();
      return r.width >= 24 && r.height >= 24 && r.top < q.bottom && r.bottom > q.top;
    };
    return (await window.axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa', 'best-practice'] }))
      .violations.filter(v => v.impact === 'serious' || v.impact === 'critical')
      .map(v => v.id === 'target-size' ? { ...v, nodes: v.nodes.filter(n => !(n.target.length === 1 && (underPop(n.target[0]) || underLine(n.target[0])))) } : v)
      .filter(v => v.nodes.length)
      .map(v => `axe ${v.id} (${v.impact}): ${v.nodes.slice(0, 3).map(n => n.target.join(' ')).join(', ')}`);
  });
  return found;
}

// ORCH-3733: a phone has ONE bottom bar; the Live bar is put away behind the Live tab (body[data-live-tab=shut]) and a
// page change puts it away again. A person taps that tab before using the bar, so on a phone a wait for the bar or a
// click in it taps the tab first when the bar is put away. Waits for a hidden or gone bar and plain looks ($,
// isVisible) are left as they are, so a step can still check that the bar is away. "The layer went back to the bar"
// (#live-dock[data-mode="bar"] alone) is the put-away bar on a phone: the wait is for the dock in that mode, not shown.
const DOCK_AT_BAR = '#live-dock[data-mode="bar"]';
function phoneLiveTab(page) {
  const wants = s => typeof s === 'string' && /#live-bar\b|\[data-key="live-open"\]/.test(s);  // the bar, its Open
  const click = page.click.bind(page);
  async function open() {
    const tab = await page.waitForFunction(() => {
      const d = document.body?.dataset;
      if (d?.liveTab) return d.liveTab;
      return document.getElementById('live-bar')?.getClientRects().length ? 'shown' : false;
    }, null, { timeout: 10000 }).then(h => h.jsonValue()).catch(() => null);
    if (tab !== 'shut') return;
    await click('#tabbar [data-tab="live"]');
    await page.waitForFunction(() => document.body.dataset.liveTab === 'open', null, { timeout: 5000 });
  }
  for (const name of ['waitForSelector', 'click', 'fill']) {
    const real = page[name].bind(page);
    page[name] = async (sel, ...rest) => {
      const away = name === 'waitForSelector' && ['hidden', 'detached'].includes(rest[0]?.state);
      if (name === 'waitForSelector' && sel === DOCK_AT_BAR && !rest[0]?.state) return real(sel, { ...rest[0], state: 'attached' });
      if (wants(sel) && !away) await open();
      // the first line of an error is the step's problem: it names what was waited for or clicked
      return real(sel, ...rest).catch(e => { e.message = `${name} ${sel}: ${e.message}`; throw e; });
    };
  }
}

/** One step at one width. Returns a list of problems (empty = passed). */
async function runOne(ctx, step, [w, h], o, urls) {
  const page = await ctx.newPage();
  const problems = [];
  page.on('pageerror', e => problems.push(`page error: ${String(e.message).slice(0, 200)}`));
  // a step may name console lines it causes on purpose (okConsole: a refusal the page shows as a plain message)
  // a failed address is named, so a "Failed to load resource" console line can be traced to its request
  page.on('response', r => { if (r.status() >= 400 && !(step.okConsole && step.okConsole.test(`status of ${r.status()}`))) problems.push(`failed request: ${r.status()} ${r.url().replace(/^https?:\/\/[^/]+/, '')}`); });
  page.on('console', m => { if (m.type() === 'error' && !(step.okConsole && step.okConsole.test(m.text()))) problems.push(`console error: ${m.text().slice(0, 200)}`); });
  try {
    // The steps dress the page's state (/api/state) with their stand-in data. A poll that holds a revision gets only
    // what changed (ORCH-517), and that answer cannot be dressed: once the test server's own settings move, the page
    // would take them (Preview off) a few minutes into the run. So the page always asks for the whole state here.
    // (set on the browser, so a second tab a step opens asks the same way: see main)
    await page.setViewportSize({ width: w, height: h });
    if (w <= 720) phoneLiveTab(page);
    if (step.reduce) await page.emulateMedia({ reducedMotion: 'reduce' });
    if (o.target === 'draft') {
      await page.goto(urls.draft + step.draft.q);
      await page.waitForSelector('body[data-mw-boot], #mw-page *', { state: 'attached', timeout: 10000 });
      if (step.draft.act) await step.draft.act(page);
    } else {
      await step.run({ page, dash: urls.dash, width: w });
    }
    await page.waitForTimeout(400); // let any move end before the picture
    if (o.target !== 'draft') { const hit = await toastCovers(page); if (hit) problems.push(hit); }
    // one filled button on a screen, as in draft D (UX checklist B2, ORCH-1357): built and draft alike
    const filled = await page.evaluate(FILLED);
    if (filled.length > 1) problems.push(`${filled.length} filled buttons on one screen: ${filled.join(', ')}`);
    await page.screenshot({ path: path.join(o.out, shot(step, w, o.target === 'draft')), fullPage: false });
    if (o.axeSrc) problems.push(...await axeProblems(page, o.axeSrc));
  } catch (e) {
    const at = /steps\.cjs:(\d+)/.exec(e.stack || '');
    problems.push(String(e.message).split('\n')[0] + (at ? ` (steps.cjs:${at[1]})` : ''));
  } finally {
    await page.close();
    // --video: the page's recording lands beside its picture once the page is closed
    if (o.video && page.video()) await page.video().saveAs(path.join(o.out, shot(step, w, o.target === 'draft').replace(/\.png$/, '.webm'))).catch(() => {});
  }
  return problems;
}

async function main() {
  const o = args(process.argv.slice(2));
  if (o.list) { console.log(markdown()); return 0; }
  if (o.writeMd) { fs.writeFileSync(MD, markdown() + '\n'); console.log(`wrote ${path.relative(REPO, MD)}`); return 0; }

  if (o.axe) o.axeSrc = axeSource(o.axe);
  const { todo, listed } = pick(o);
  const draftUrls = {};
  const servers = [];
  if (o.target === 'draft') {
    const file = path.join(o.repo, MOCKUP);
    if (!fs.existsSync(file)) {
      console.log(`draft D mockup not found at ${file}: nothing to picture (pass --repo with a checkout that has it)`);
      return 0;
    }
    draftUrls.draft = 'file://' + file;
  }
  fs.mkdirSync(o.out, { recursive: true });
  const results = [];
  const lanes = [];
  let profile;
  try {
    const { chromium } = playwright();
    profile = fs.mkdtempSync(path.join(os.tmpdir(), 'focus-d-prof-'));
    // The steps change what the server holds (pins, names, answers), so every lane has a server of its own, and a
    // browser of its own (the clipboard is one per browser).
    for (let l = 0; l < Math.min(o.lanes, SIZES.length); l++) {
      const lane = { urls: { ...draftUrls } };
      lanes.push(lane);
      if (o.target === 'dashboard' && todo.length) {
        const server = await serve('workspace-addons/dashboard', 'e2e/focus_insights/dashboard_server.py', 'focus-d-dash');
        servers.push(server);
        lane.urls.dash = server.base;
      }
      // a fake microphone that is always allowed (step 19 speaks into the message box with it, ORCH-696)
      // launch() + newContext(), never a profile folder: with one macOS may show a keychain window (AGENTS.md, 20 Nov)
      lane.chrome = await headless.launch(chromium, { headless: true, args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] });
      lane.browser = await lane.chrome.newContext(o.video ? { recordVideo: { dir: path.join(profile, 'video'), size: { width: 1280, height: 800 } } } : {});
      if (o.target !== 'draft') await lane.browser.addInitScript(() => {
        const f = window.fetch;
        window.fetch = (u, opts) => f(typeof u === 'string' && u.startsWith('/api/state') ? u.replace(/([?&])have=[^&]*&?/, '$1').replace(/[?&]$/, '') : u, opts);
      });
    }
    for (const s of listed) {
      if (!todo.includes(s)) {
        const why = s.waits ? `waits for: ${s.waits}` : 'not in draft D, today\'s page only';
        results.push({ s, state: s.waits ? 'pending' : 'skipped' });
        console.log(`${s.n}. ${s.waits ? 'PENDING' : 'skipped'}  ${s.title} (${why})`);
        continue;
      }
      const per = await sideBySide(SIZES, lanes, async (size, lane) => {
        progress(`Focus click-through step ${s.n} "${s.title}" at ${size[0]} px`);
        return { w: size[0], problems: await runOne(lane.browser, s, size, o, lane.urls) };
      });
      const bad = per.filter(p => p.problems.length);
      results.push({ s, state: bad.length ? 'failed' : 'passed', per });
      console.log(`${s.n}. ${bad.length ? 'FAILED ' : 'passed '}  ${s.title}`);
      for (const b of bad) console.log(`     ${b.w}: ${[...new Set(b.problems)].join(' | ')}`);
    }
  } finally {
    for (const lane of lanes) {
      if (lane.browser) await lane.browser.close();
      if (lane.chrome) await lane.chrome.close();
    }
    servers.forEach(x => x.stop());
    if (profile) fs.rmSync(profile, { recursive: true, force: true });
  }
  const count = st => results.filter(r => r.state === st).length;
  const draft = o.target === 'draft';
  const lines = [`# Focus draft D click-through: ${draft ? 'draft pictures' : 'dashboard run'}`, '',
    `${count('passed')} passed, ${count('failed')} failed, ${count('pending')} pending.`, '',
    '| Step | State | Pictures |', '| --- | --- | --- |',
    ...results.map(r => `| ${r.s.n}. ${r.s.title} | ${r.state} | ${!r.per ? '' : SIZES.map(([w]) => shot(r.s, w, draft)).join(' ')} |`)];
  fs.writeFileSync(path.join(o.out, 'report.md'), lines.join('\n') + '\n');
  console.log(`\n${count('passed')} passed, ${count('failed')} failed, ${count('pending')} pending. Pictures and report.md in ${o.out}`);
  return count('failed') ? 1 : 0;
}

module.exports = { markdown, pick, args, sideBySide };
if (require.main === module) main().then(c => process.exit(c), e => { console.error(e); process.exit(1); });
