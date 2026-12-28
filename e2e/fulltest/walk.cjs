#!/usr/bin/env node
// The walk helper of the full test (README.md): opens pages in Chromium and in WebKit (Safari's engine) at 390, 1280 and
// 1920 px, takes pictures, and writes down what a person would see as broken (look.cjs), the cheap rules of the UX
// checklist (workspace/src/orch_ui/tests/ux_checks.cjs), console errors and failed requests.
//
//   kit.sh walk <env> --out <folder>                       every part of the environment's area that has an address
//   kit.sh walk design --area A11 --keys --out <folder>    the design pages, with the keyboard and reduced motion
//     --part <ID>[,<ID>]        only these parts
//     --page <ID>=<address>     another address for a part (again for more): #tickets, lea:#home, relay-admin:#people
//     --do <file.cjs>           clicks before the look: module.exports = async ({ page, part, address, width, engine }) => { ... }
//     --engines chromium,webkit   --widths 390,1280,1920   --wait <ms> (extra, for slow parts)
//
// An address is "<where>:<what>": where is the workspace (left out: the first one), "lea" (the first workspace, as the
// person who may only write), relay, relay-admin, publish, publish-admin or design; {question} and the like are the
// sample ids of the environment. Writes <out>/walk-<…>.json and <out>/pictures/;
// walks into one folder (Chromium and WebKit side by side) are read together by kit.sh draft. Exit 0 also with problems: a walk reports.
//
// One walk is one browser at a time. At most FULLTEST_WALKS (3) walks run at once on this computer; the next one waits.
'use strict';
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const headless = require('../headless.cjs');
const { signIn } = require('../signin.cjs');
const { look, bring } = require('./look.cjs');
const REPO = path.join(__dirname, '..', '..');
const ux = require(path.join(REPO, 'workspace/src/orch_ui/tests/ux_checks.cjs'));

const STATIC = path.join(REPO, 'workspace/src/orch_ui/static');
const HEIGHT = { 390: 844, 320: 700, 1920: 1080 };
const TALLEST = 6000;   // px of a page in one picture
const SHOTS_PER_PAGE = 60;   // close pictures of problems, per page and width
const WAIT_MINUTES = 45;

function args(argv) {
  const o = { engines: ['chromium', 'webkit'], widths: [390, 1280, 1920], pages: [], parts: null, wait: 0, keys: false, area: null, env: null, design: false, commit: '' };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i], next = () => { if (argv[i + 1] === undefined) throw new Error(`${a} needs a value`); return argv[++i]; };
    if (a === '--design') o.design = true;
    else if (a === '--keys') o.keys = true;
    else if (a === '--env') { const f = next(); o.env = { ...JSON.parse(fs.readFileSync(f, 'utf8')), folder: path.dirname(path.resolve(f)) }; }
    else if (a === '--area') o.area = next();
    else if (a === '--commit') o.commit = next();
    else if (a === '--part') o.parts = next().split(',');
    else if (a === '--page') { const v = next(), at = v.indexOf('='); if (at < 1) throw new Error('--page wants <ID>=<address>'); o.pages.push({ id: v.slice(0, at), open: v.slice(at + 1) }); }
    else if (a === '--do') o.act = require(path.resolve(next()));
    else if (a === '--engines') o.engines = next().split(',');
    else if (a === '--widths') o.widths = next().split(',').map(Number);
    else if (a === '--wait') o.wait = Number(next());
    else if (a === '--out') o.out = path.resolve(next());
    else throw new Error(`unknown option ${a}`);
  }
  if (!o.out) throw new Error('--out <folder> is missing');
  if (o.engines.some(e => !['chromium', 'webkit'].includes(e)) || o.widths.some(w => !(w >= 280 && w <= 4000))) throw new Error('engines are chromium and webkit; widths are 280 to 4000');
  o.area = o.area || (o.env && o.env.area);
  return o;
}

/** The parts to look at, in groups that share an address: a page is opened once per engine and width. */
function pagesOf(o, all) {
  const known = id => { const p = all.parts.find(x => x.id === id); if (!p) throw new Error(`there is no part ${id}`); return p; };
  let list = o.pages.map(p => ({ ...known(p.id), open: p.open }));
  if (!list.length || o.parts) list = [...list, ...(o.parts ? o.parts.map(known) : all.parts.filter(p => p.area === o.area)).filter(p => !o.pages.some(q => q.id === p.id))];
  const groups = new Map();
  for (const p of list.filter(x => x.open)) groups.set(p.open, [...(groups.get(p.open) || []), p]);
  return { groups: [...groups].map(([open, parts]) => ({ open, parts })), byHand: list.filter(x => !x.open).map(x => x.id) };
}

/** Which part a problem belongs to: the first whose selector holds the marked element, else the group's part without one. */
const ownerOf = (parts, matches) => (parts.find(p => p.select && matches.includes(p.id)) || parts.find(p => !p.select) || parts[0]).id;

/** One of the walks this computer can take at once; waits in line for it. */
async function slot(most = Number(process.env.FULLTEST_WALKS || 3)) {
  return (await inLine(path.join(os.userInfo().homedir, '.orch-test', 'fulltest-walks'), 'walk', most, 3000, `${most} walks run already`)).number;
}

/** One of `most` places in a line of processes on this computer: a file with the process number, free again when that process ends. */
async function inLine(dir, name, most, pause, waiting) {
  fs.mkdirSync(dir, { recursive: true });
  const end = Date.now() + WAIT_MINUTES * 60000;
  for (let said = false; ; said = true) {
    for (let i = 1; i <= most; i++) {
      const f = path.join(dir, `${name}-${i}`), leave = () => fs.rmSync(f, { force: true });
      try { process.kill(Number(fs.readFileSync(f, 'utf8')), 0); } catch (e) { if (e.code !== 'EPERM') leave(); }
      try { fs.writeFileSync(f, String(process.pid), { flag: 'wx' }); } catch { continue; }
      process.on('exit', leave);
      return { number: i, leave: () => { process.off('exit', leave); leave(); } };
    }
    if (Date.now() > end) throw new Error(`${waiting} after ${WAIT_MINUTES} minutes; try again later`);
    if (!said) console.log(`${waiting}: waiting in line`);
    await new Promise(r => setTimeout(r, pause));
  }
}

function person(env, ...words) {
  const ws = env.workspaces[env.first];
  const e = Object.entries(env.env).map(([k, v]) => `${k}=${v}`);
  return JSON.parse(execFileSync('env', ['-i', ...e, env.python, path.join(__dirname, 'person.py'), ws.path, ...words], { cwd: ws.path, encoding: 'utf8' }));
}

/** Opens signed-in browser windows for the places an address can name; one sign-in per place and engine. */
function doors(browser, env, design) {
  const states = new Map();
  async function context(where, options) {
    if (where === 'design') {
      const ctx = await browser.newContext(options);
      // the Updating page asks for its files where the dashboard serves them
      await ctx.route('**/orch-updating/*', r => {
        const file = path.join(STATIC, path.basename(new URL(r.request().url()).pathname));
        if (fs.existsSync(file)) return r.fulfill({ path: file });   // its question how far the update is stays open: it goes on asking
      });
      return { ctx, base: design };
    }
    const server = env.servers[where];
    if (server) {
      const ctx = await browser.newContext(options);
      if (server.key) await ctx.addInitScript(k => { try { sessionStorage.setItem('orch_admin', k); } catch { /* no storage here */ } }, server.key);
      return { ctx, base: server.url };
    }
    const ws = env.workspaces[where === 'lea' ? env.first : where];
    if (!ws) throw new Error(`this environment has no "${where}"`);
    if (!states.has(where)) {
      const first = await browser.newContext(options), page = await first.newPage();
      if (where === 'lea') {
        const s = person(env, 'as', env.ids.writer);
        await first.addCookies([{ ...s.cookie, url: ws.url }]);
        await page.goto(ws.url + '/');
        await page.evaluate(k => localStorage.setItem('orch_page_secret', k), s.page);
      } else {
        const own = { ...env, first: where };
        // a new sign-in link replaces the one before it, so walks of one environment sign in one after another
        const turn = await inLine(env.folder, `sign-in-${where}`, 1, 200, 'another walk is at the sign-in');
        try { await signIn(page, person(own, 'open', new URL(ws.url).port).url, 30000); } finally { turn.leave(); }
      }
      states.set(where, await first.storageState());
      await first.close();
    }
    return { ctx: await browser.newContext({ ...options, storageState: states.get(where) }), base: ws.url };
  }
  return { context };
}

/** The page has its content: nothing says it is still loading. False when it never got there. */
const settled = page => page.waitForFunction(() => ![...document.querySelectorAll('main [aria-busy=true], main .skeleton, main .loading')]
  .some(e => e.getClientRects().length), null, { timeout: 15000 }).then(() => true, () => false);

async function picture(page, file, options = {}) {
  try { await page.screenshot({ path: file, type: 'jpeg', quality: 78, animations: 'disabled', ...options }); return true; } catch { return false; }
}

/** The picture of one part on a page that shows many: its first example, with the block around it. */
async function partPicture(page, part, file) {
  const mark = await page.evaluate(sel => {
    const el = [...document.querySelectorAll(sel)].find(e => { const r = e.getBoundingClientRect(); return r.width > 20 && r.height > 8 && r.top + scrollY >= 0 && !e.matches('.skip-link') && e.checkVisibility(); });
    if (!el) return false;
    let box = el;
    while (box.parentElement && !box.parentElement.matches('section.spec-section, main, body') && box.parentElement.getBoundingClientRect().height < 700) box = box.parentElement;
    document.querySelector('[data-ft-part]')?.removeAttribute('data-ft-part');
    box.setAttribute('data-ft-part', '');
    return true;
  }, part.select);
  return mark && closePicture(page, '[data-ft-part]', file, 8, 900);
}

/** A picture of the place around one element; `frame` draws a red frame around it for the picture. */
async function closePicture(page, selector, file, margin, tallest = 600, frame = false) {
  const box = await page.evaluate(({ selector, margin, tallest, frame }) => {
    const el = document.querySelector(selector);
    if (!el) return null;
    window.ftBring(el);
    const r = el.getBoundingClientRect(), x = Math.max(0, r.left - margin), y = Math.max(0, r.top - margin);
    if (frame) {
      const f = document.createElement('div');
      f.id = 'ft-frame';
      Object.assign(f.style, { position: 'fixed', left: `${r.left - 3}px`, top: `${r.top - 3}px`, width: `${r.width + 6}px`, height: `${r.height + 6}px`, boxSizing: 'border-box', border: '2px solid red', pointerEvents: 'none', zIndex: 2147483647 });
      (el.closest('dialog[open]') || document.body).append(f);
    }
    return { x, y, width: Math.min(innerWidth, r.right + margin) - x, height: Math.min(innerHeight, r.bottom + margin, y + tallest) - y };
  }, { selector, margin, tallest, frame });
  const ok = !!box && box.width > 1 && box.height > 1 && await picture(page, file, { clip: box });
  if (frame) await page.evaluate(() => document.getElementById('ft-frame')?.remove());
  return ok;
}

async function main() {
  if (process.argv.includes('--help')) { console.log(fs.readFileSync(__filename, 'utf8').split('\n').filter(l => l.startsWith('//')).map(l => l.slice(3)).join('\n')); return; }
  const o = args(process.argv.slice(2));
  const { groups, byHand } = pagesOf(o, JSON.parse(fs.readFileSync(path.join(__dirname, 'parts.json'), 'utf8')));
  if (!groups.length) throw new Error('nothing to open: these parts have no address (name one: --page <ID>=<address>)');
  fs.mkdirSync(path.join(o.out, 'pictures'), { recursive: true });
  const pw = playwright();
  const mine = await slot();
  const design = groups.some(g => g.open.startsWith('design:')) ? await ux.serve(STATIC) : null;
  const began = Date.now(), parts = {}, pages = [];
  for (const g of groups) for (const p of g.parts) parts[p.id] = { address: g.open, pictures: [], problems: [], notes: [], ...(!p.select && p.id !== ownerOf(g.parts, []) ? { same_page_as: ownerOf(g.parts, []) } : {}) };
  try {
    for (const engine of o.engines) {
      const browser = await headless.launch(pw[engine]);
      try {
        const door = doors(browser, o.env, design && `http://127.0.0.1:${design.address().port}/`);
        for (const g of groups) for (const width of o.widths) pages.push(await onePage({ o, door, g, width, engine, parts }));
      } finally { await browser.close(); }
    }
  } finally { if (design) design.close(); }
  const doc = { schema: 'orch.fulltest-walk/1', area: o.area, commit: o.commit, engines: o.engines, widths: o.widths, started: new Date(began).toISOString(),
    seconds: Math.round((Date.now() - began) / 1000), place_in_line: mine, load: os.loadavg().map(n => Math.round(n * 10) / 10), by_hand: byHand, pages, parts };
  const file = path.join(o.out, `walk-${began}-${process.pid}.json`);   // several walks may write into one folder
  fs.writeFileSync(file, JSON.stringify(doc, null, 1));
  const n = Object.values(parts).reduce((s, p) => s + p.problems.length, 0);
  console.log(`${pages.length} pages in ${doc.seconds} s, ${n} problems to look at, load ${doc.load[0]}: ${file}`);
  if (byHand.length) console.log(`by hand, no address: ${byHand.join(', ')}`);
}

async function onePage({ o, door, g, width, engine, parts }) {
  const t0 = Date.now(), at = { engine, width };
  const [, where, what] = /^(?:([A-Za-z][\w-]*):)?(.*)$/.exec(g.open);
  const place = where || (o.env && o.env.first);
  const file = (id, more = '') => `pictures/${id}-${engine}-${width}${more}.jpg`;
  const to = (id, problem) => parts[id].problems.push({ ...problem, ...at, address: g.open });
  const lead = ownerOf(g.parts, []);
  let ctx;
  const page_ = { address: g.open, ...at };
  try {
    let base;
    ({ ctx, base } = await door.context(place, { viewport: { width, height: HEIGHT[width] || 800 }, ...(width <= 480 ? { hasTouch: true } : {}) }));
    await ctx.addInitScript(`window.ftBring = ${bring}`);
    const page = await ctx.newPage(), heard = [];
    let looking = false;
    // taking a picture puts a style of its own into the page, which WebKit reports as refused by the page's rules
    page.on('console', m => { if (m.type() === 'error' && !(looking && /^Refused to apply a stylesheet/.test(m.text()))) heard.push(['console error', m.text()]); });
    // WebKit reports a page that only looks whether it may read a closed frame; the page itself goes on
    page.on('pageerror', e => { if (!/^Blocked a frame .* from accessing a frame/.test(e.message)) heard.push(['console error', `uncaught: ${e.message}`]); });
    page.on('requestfailed', r => { if (!/abort|cancel/i.test(r.failure()?.errorText || '')) heard.push(['failed request', `${r.method()} ${r.url().replace(base.replace(/\/$/, ''), '')} ${r.failure()?.errorText || ''}`]); });
    page.on('response', r => { if (r.status() >= 400) heard.push(['failed request', `${r.request().method()} ${r.url().replace(base.replace(/\/$/, ''), '')} answered ${r.status()}`]); });
    const address = what.replace(/\{(\w+)\}/g, (all, k) => { if (!o.env || !o.env.ids[k]) throw new Error(`this environment has no {${k}}`); return o.env.ids[k]; });
    await page.goto(base.replace(/\/$/, '') + '/' + address.replace(/^\//, ''), { waitUntil: 'load', timeout: 45000 });
    await page.waitForTimeout(500);
    if (place !== 'design' && !(await settled(page))) to(lead, { kind: 'still loading', text: 'After 15 seconds the page still shows that it is loading.' });
    await page.waitForTimeout(300 + o.wait);
    if (o.act) await o.act({ page, part: g.parts[0].id, address: g.open, width, engine });
    looking = true;
    const tall = await page.evaluate(() => document.documentElement.scrollHeight);
    for (const p of g.parts) {
      if (parts[p.id].same_page_as) continue;
      const f = file(p.id);
      const ok = p.select ? await partPicture(page, p, path.join(o.out, f))
        : await picture(page, path.join(o.out, f), tall > TALLEST ? {} : { fullPage: true });
      if (ok) parts[p.id].pictures.push({ file: f, ...at }); else parts[p.id].notes.push(`no picture in ${engine} at ${width}: nothing of it shows there`);
    }
    await page.evaluate(() => window.scrollTo(0, 0));
    const rules = await page.evaluate(ux.layoutProblems);
    const seen = await page.evaluate(look, { ignore: place === 'design' ? 'p.reading, .sample-label' : '' });
    const owners = await page.evaluate(({ marks, sels }) => Object.fromEntries(marks.map(m => { const el = document.querySelector(`[data-ft="${m}"]`);
      return [m, el ? sels.filter(s => el.closest(s.select)).map(s => s.id) : []]; })), { marks: seen.problems.map(p => p.mark), sels: g.parts.filter(p => p.select).map(p => ({ id: p.id, select: p.select })) });
    const shot = new Map();
    for (const p of seen.problems) {
      const id = ownerOf(g.parts, owners[p.mark]);
      if (!shot.has(p.mark) && shot.size < SHOTS_PER_PAGE) { const f = file(id, `-${p.mark}`); if (await closePicture(page, `[data-ft="${p.mark}"]`, path.join(o.out, f), 220, 460, true)) shot.set(p.mark, f); }
      to(id, { kind: p.kind, text: p.text, at: p.at, ...(shot.has(p.mark) ? { picture: shot.get(p.mark) } : {}) });
    }
    // the page scrolls sideways is look()'s own finding too; the rules name an element only in words
    for (const text of rules.filter(t => !t.startsWith('page scrolls sideways'))) {
      const said = text.split('"')[0];
      to(ownerOf(g.parts, g.parts.filter(p => p.select && p.select.split(',').some(s => /^\.[\w-]+$/.test(s) && new RegExp(`\\${s}(?![\\w-])`).test(said))).map(p => p.id)), { kind: 'UX rule', text });
    }
    parts[lead].notes.push(...seen.notes.map(n => `${engine} ${width}: ${n}`));
    if (o.keys && engine === 'chromium' && width === 1280) for (const text of await keys(page, door, place, page.url())) to(lead, { kind: 'keyboard and motion', text });
    for (const [kind, text] of heard) to(lead, { kind, text: text.slice(0, 300) });
    Object.assign(page_, { controls: seen.controls, lines: seen.lines, height: tall });
  } catch (e) {
    to(lead, { kind: 'walk stopped', text: String(e.message || e).split('\n')[0].slice(0, 300) });
  } finally { if (ctx) await ctx.close().catch(() => {}); }
  return { ...page_, ms: Date.now() - t0 };
}

/** The keyboard path and reduced motion, in Chromium only: WebKit's Tab key leaves out buttons and links unless the Mac says otherwise. */
async function keys(page, door, place, url) {
  const out = [], seen = new Set();
  await page.goto(url, { waitUntil: 'load' });
  await page.waitForTimeout(500);
  for (let i = 0; i < 60; i++) {
    await page.keyboard.press('Tab');
    const f = await page.evaluate(ux.focusMark);
    if (f && !seen.has(f.name)) { seen.add(f.name); if (!f.ok) out.push(`no focus mark on ${f.name}`); }
  }
  await ux.keyboardPath(page, t => out.push(t));
  const { ctx } = await door.context(place, { viewport: { width: 1280, height: 800 }, reducedMotion: 'reduce' });
  try {
    const still = await ctx.newPage();
    await still.goto(url, { waitUntil: 'load' });
    await still.waitForTimeout(500);
    for (const t of new Set(await still.evaluate(() => document.getAnimations().filter(a => a.playState === 'running' && a.effect && a.effect.getTiming().duration > 0)
      .map(a => `${a.animationName || a.transitionProperty || 'animation'} on ${a.effect.target ? a.effect.target.tagName.toLowerCase() + '.' + a.effect.target.className : '?'}`)))) out.push(`still moves with reduced motion: ${t}`);
  } finally { await ctx.close(); }
  return [...new Set(out)];
}

function playwright() {
  for (const p of [process.env.PW_DIR, path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules')]) if (p) try { return require(path.join(p, 'playwright')); } catch { /* the next place */ }
  try { return require('playwright'); } catch { /* global */ }
  return require(path.join(execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim(), 'playwright'));
}

module.exports = { args, pagesOf, ownerOf, slot, playwright };
if (require.main === module) main().catch(e => { console.error(`walk: ${e.message}`); process.exit(1); });
