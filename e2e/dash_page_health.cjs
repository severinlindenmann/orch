// Page health (ORCH-80; ORCH-310 adds tap size and the one-row top bar; CI job page-smoke runs it on every pull request): every main dashboard page at 1280, 1920, 390 and 320 px and at 150% zoom (960x600), on fake
// data, before a release.
// The same checks the daily Dashboard tester role runs on the real workspace: no page error, the page shows its
// content (the loading shape goes away), nothing scrolls sideways at phone width, no button or link is cut off at
// the right edge, no word from the never-list (docs/wording.md) on buttons, tabs, headings or labels, and no program
// value (undefined, NaN, null, [object Object]) in the page text. At phone width the open menu (More) is checked too:
// top-bar items do not overlap and every menu row can be scrolled above the bottom bar; at 150% zoom the icon rail
// does not draw its list under its foot (report r-1117-1256-ws-2). The state is the crowded case: a development build,
// phone mode on, a full add-on list and a result with a Done-when part that has no task.
// ORCH-5731: the phone widths also open New ticket, Pulse, Inbox, Spaces and a Space, Rules, Add-ons, the Board and the
// Queue, and the layers over a page: More, the search window and New repeat. A target is measured by what takes the tap
// (padding, a ::after over its card), not by the drawn box alone.
// Real dashboard web files in Chromium (own browser, mock keychain), every request answered in memory.
// ONLY_WIDTHS=390,320 opens just those widths (so a run can be split over several at once); VIEWS_AT_ALL_WIDTHS=1 takes
// the pictures of the phone's extra pages at the other widths too.
// usage: [PW_DIR=..] [SHOTS_DIR=..] [ONLY_WIDTHS=..] node --test e2e/dash_page_health.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || path.join(os.tmpdir(), 'dash-page-health');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const VIEW = path.join(__dirname, '..', 'contracts', 'examples', 'addon-view', 'valid-lessons-page.json');
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};

const WIDTHS = [{name: 'desktop', width: 1280, height: 800}, {name: 'wide', width: 1920, height: 1080}, {name: 'phone', width: 390, height: 844},
  {name: 'small phone', width: 320, height: 700}, {name: 'zoom 150%', width: 960, height: 600}].map(v => ({...v, label: `${v.name} ${v.width}px`}))
  .filter(v => !process.env.ONLY_WIDTHS || process.env.ONLY_WIDTHS.split(',').includes(String(v.width)));
// Smallest tap target at phone width, in CSS px (the master --touch size; WCAG 2.5.8 asks 24 x 24).
const TAP_MIN = 44;
// Smallest text in a field a person types in at phone width, in CSS px: under it iPhone Safari zooms the whole page
// in on a tap and stays zoomed (ORCH-5730).
const FIELD_FONT_MIN = 16;
const PHONE = vp => vp.width <= 720;
// The never-list comes from its one source, docs/wording.md (last column of the table). Entries that only make sense
// in a sentence (with a note in brackets, quotes or a placeholder) are left to the wording test in brand/.
const WORDING = path.join(__dirname, '..', 'docs', 'wording.md');
function neverList() {
  const words = new Set();
  for (const line of fs.readFileSync(WORDING, 'utf8').split('\n')) {
    const cells = line.split('|').map(c => c.trim());
    if (cells.length < 6 || !cells[1] || /^-+$/.test(cells[1]) || cells[1] === 'Thing') continue;
    for (const w of cells[cells.length - 2].split(',').map(x => x.trim())) {
      if (w && !/[()"'<>`]/.test(w) && w !== '-') words.add(w);
    }
  }
  return [...words];
}
const SPACE = 's_marketing1';
// The pages and layers opened at phone width only: [name, address, what to click there, what must be on screen then].
const PHONE_VIEWS = [
  ['new', '#new'], ['pulse', '#pulse', null, '.pulse-tr .pulse-mark'], ['inbox', '#inbox', null, '.drop-wall'], ['spaces', '#spaces', null, '.space-grid'],
  ['space', '#space/' + SPACE, null, '.plan-row'], ['rules', '#rules', null, '.rlog-item'], ['addons', '#addons'],
  ['board', '#tickets?layout=board', null, '.ticket-tile'], ['queue', '#tickets?shelf=queue', null, '.queue-row a.queue-t'],
  ['more', '#home', '#tabbar [data-tab="more"]', '.sidebar[data-open=true] .nav-sub-item'], ['search', '#home', '#topbar-search', 'dialog.palette[open]'],
  ['new-repeat', '#addon/automation', '[data-native="repeat"]', 'dialog.repeat-dialog[open]'],
];
// What the pages above read from the server, in the shapes their own readers take.
function answers(state) {
  const [a, b, c, d] = state.tickets.filter(t => t.status === 'open'), iso = min => new Date(Date.now() - min * 60_000).toISOString();
  const q = (t, more) => ({id: t.id, key: t.key, title: t.title, ...more});
  const row = (t, more) => ({kind: 'ticket', id: t.id, key: t.key, title: t.title, stage: 'next', status: 'open', steps: {done: 1, total: 3}, ...more});
  const space = {id: SPACE, name: 'Marketing', goal: 'The spring campaign is out', icon: '', updated_at: iso(30)};
  const helper = {kind: 'helper', name: 'Claude'}, person = {kind: 'person', name: 'Anna'};
  const line = (id, min, kind, text, who, more) => ({schema: 'orch.feed/1', id, at: iso(min), kind, text, who, data: {}, needs_you: false,
    ticket: {id: a.id, key: a.key, title: a.title, state: 'active'}, ...more});
  return {
    '/api/queue': {running: [q(a, {state: 'working', left: 20})], line: [q(b, {place: 1, priority: 'normal', at: 15, source: 'line'}), q(c, {place: 2, priority: 'normal', at: 40, source: 'line'})],
      after: [q(d, {on: b.id, on_key: b.id, on_title: b.title, event: 'review'})], timed: [], needs: [], wont: [], built: [], waits: [], backlog: 2, settings: {dispatcher: true, auto_max: 3}, target: {target: 3}},
    '/api/spaces': {spaces: [{...space, tickets: [a.id, b.id], counts: {tickets: 2, tickets_open: 2, todos: 1, todos_open: 1}}]},
    ['/api/space/' + SPACE]: {...space, tickets: [{id: a.id, files: 1}, {id: b.id}], files: [], links: [],
      rows: [row(a), row(b, {stage: 'later'}), {kind: 'todo', id: 'd1', text: 'Order the flyers', stage: 'next', files: []}]},
    '/api/inbox': {counts: {waiting: 2, bin: 0}, groups: [{batch: 'b_abcdef12', source: 'phone', at: iso(9), items: [
      {id: 'm_abcdefgh12345678', summary: 'Ask the printer for a price', text: 'Ask the printer for a price', files: []}, {id: 'm_abcdefgh12345679', summary: 'Colours', text: 'Colours', files: []}]}]},
    '/api/rules': {started: iso(9000), week_start: iso(4000), areas: [{id: 'limits', label: 'Limits', now: '3 helpers at once', who: 'You', page: '#settings/limits', page_label: 'Change limits'}],
      changes: [{at: iso(50), area: 'limits', what: 'Helpers at once: 3', before: '2', after: '3', by: 'human:anna', who_kind: 'person', who_name: 'Anna', kind: 'change'}]},
    // four lines that matter, the middle two a few minutes apart: their marks stand closer than a finger is wide
    '/api/activity': [line('f1', 50, 'state', 'Anna moved it to Working', person, {data: {to: 'active'}}), line('f2', 40, 'step', 'Claude read brief.md', helper),
      line('f3', 26, 'task', 'Claude finished a task: Draft', helper, {data: {how: 'done'}}), line('f4', 24, 'note', 'Anna wrote a note', person),
      line('f5', 4, 'state', 'Claude moved it to Review', helper, {data: {to: 'review'}})],
  };
}
const LEAK = String.raw`\b(undefined|NaN|null)\b|\[object Object\]`;

function pages(state) {
  const by = s => state.tickets.find(t => t.status === s)?.id;
  return ['#home', '#tickets', '#review', '#chat', '#settings', '#settings/agent', '#settings/phone', '#settings/addons', '#settings/about',
    '#ticket/' + by('active'), '#ticket/' + by('review'), '#ticket/' + by('waiting'), '#addon/lessons'];
}

// Runs in the page: what a person would see as broken.
function look({never, leak, phone, tapMin, fieldMin}) {
  const vw = window.innerWidth, out = {small: [], tiny: [], rows: 0, sideways: document.documentElement.scrollWidth - vw, cut: [], words: [], leaks: [], text: 0};
  const main = document.querySelector('main');
  // The box a tap reaches: from the middle of the drawn box as far as the same control answers, at most `tapMin` counted.
  const reach = el => {
    el.scrollIntoView({block: 'center', inline: 'nearest'});
    const r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    const mine = (px, py) => { const e = document.elementFromPoint(px, py); return !!e && (e === el || el.contains(e)); };
    const far = (dx, dy) => { let n = 0; while (n < tapMin && mine(x + dx * n, y + dy * n)) n++; return n; };
    return {width: Math.max(r.width, far(-1, 0) + far(1, 0) - 1), height: Math.max(r.height, far(0, -1) + far(0, 1) - 1)};
  };
  out.text = main ? main.innerText.trim().length : 0;
  const shown = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const inScroller = el => { for (let q = el.parentElement; q && q !== document.body; q = q.parentElement) { const o = getComputedStyle(q).overflowX; if (o === 'auto' || o === 'scroll' || o === 'hidden') return true; } return false; };
  for (const el of document.querySelectorAll('main button, main a, main h1, main h2, main h3, main label, main input, main [role=tab], header button, header a, dialog[open] :is(button, a, label, input)')) {
    if (!shown(el)) continue;
    if (el.getBoundingClientRect().right > vw + 2 && !inScroller(el)) out.cut.push((el.innerText || el.getAttribute('aria-label') || el.tagName).trim().slice(0, 40));
  }
  // The top bar stays on one row: every shown item sits at about the same height.
  const bar = [...document.querySelectorAll('.topbar > *, .topbar-actions > *')].filter(e => !e.matches('.topbar-actions') && shown(e)).map(e => { const r = e.getBoundingClientRect(); return (r.top + r.bottom) / 2; });
  if (bar.length) out.rows = Math.max(...bar) - Math.min(...bar);
  // Tap size at phone width: buttons, tabs and form fields (a link inside running text is exempt, as in WCAG 2.5.8).
  // In an open window only its own controls can be tapped; with More open, the menu and the bars.
  const layer = [...document.querySelectorAll('dialog[open]')].pop();
  const all = 'button, a, input:not([type=hidden]), select, summary, [role=tab], [role=option]';
  const taps = layer ? [...layer.querySelectorAll(all)] : [...document.querySelectorAll(`main :is(${all}), header :is(button, a), #tabbar :is(button, a), .sidebar[data-open=true] :is(${all}), .more-below.more-page`)];
  // The More below pill goes away as soon as the page moves, so it never covers what is scrolled to; it is measured itself.
  const pill = document.querySelector('.more-below.more-page');
  if (phone) for (const el of taps) {
    if (!shown(el) || !el.checkVisibility()) continue;  // not what a closed menu still holds
    if (pill) pill.style.visibility = el === pill ? '' : 'hidden';
    if (el.matches('a') && el.closest('p, li, td, dd') && el.parentElement && el.parentElement.childNodes.length > 1 && !el.matches('.btn, [role=button]')) continue;
    let r = el.getBoundingClientRect();
    if (r.width <= 2) continue;  // a native select kept behind its own control
    // a checkbox or radio is tapped through its label or row: that is the target
    if (el.matches('input[type=checkbox], input[type=radio]')) { const t = el.closest('label, li, tr, .row') ; if (t && t.getBoundingClientRect().height >= tapMin) continue; }
    if (r.width < tapMin - 0.5 || r.height < tapMin - 0.5) r = reach(el);
    if (r.width < tapMin - 0.5 || r.height < tapMin - 0.5) out.tiny.push(`${(el.innerText || el.getAttribute('aria-label') || el.tagName).trim().replace(/\s+/g, ' ').slice(0, 30)} (${Math.round(r.width)}x${Math.round(r.height)})`);
  }
  if (pill) pill.style.visibility = '';
  if (phone) window.scrollTo(0, 0);
  // Field text at phone width, anywhere on the page (an open window too): a typed-in field under 16 px zooms an iPhone.
  if (phone) for (const el of document.querySelectorAll('input:not([type=hidden], [type=checkbox], [type=radio], [type=range], [type=file], [type=color], [type=button], [type=submit], [type=reset], [type=image]), textarea, select')) {
    if (!shown(el) || el.getBoundingClientRect().width <= 2) continue;  // a native select kept behind its own control
    const size = parseFloat(getComputedStyle(el).fontSize);
    if (size < fieldMin) out.small.push(`${(el.getAttribute('aria-label') || el.placeholder || el.name || el.id || el.className || el.tagName).trim().slice(0, 40)} (${size} px)`);
  }
  const chrome = [...document.querySelectorAll('button, [role=tab], nav a, h1, h2, h3, label, th')].filter(shown).map(e => (e.innerText || '').trim()).filter(Boolean);
  for (const w of never) {
    const re = new RegExp('(^|[^A-Za-z])' + w.replace(/-/g, '\\-') + '([^A-Za-z]|$)');
    const hit = chrome.find(t => re.test(t.replace(/\bSign[ -]in\b/g, '')));  // the page login keeps its words, Sign-in tab too (docs/wording.md, ORCH-3032)
    if (hit) out.words.push(w + ' in "' + hit.slice(0, 60) + '"');
  }
  const re = new RegExp(leak);
  for (const line of (main ? main.innerText : '').split('\n')) if (re.test(line)) out.leaks.push(line.trim().slice(0, 80));
  return out;
}

// Runs in the page with the phone menu open: overlapping top-bar items, menu rows the bottom bar keeps covering.
function menuLook() {
  const shown = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const out = {overlap: [], covered: [], sideways: document.documentElement.scrollWidth - window.innerWidth};
  const top = [...document.querySelectorAll('.topbar > *, .topbar-actions > *')].filter(e => !e.matches('.topbar-actions') && shown(e));
  for (let i = 0; i < top.length; i++) for (let j = i + 1; j < top.length; j++) {
    const a = top[i].getBoundingClientRect(), b = top[j].getBoundingClientRect();
    if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1)
      out.overlap.push((top[i].innerText || top[i].getAttribute('aria-label') || top[i].id).trim().slice(0, 30) + ' / ' + (top[j].innerText || top[j].getAttribute('aria-label') || top[j].id).trim().slice(0, 30));
  }
  window.scrollTo(0, document.documentElement.scrollHeight);
  const bar = document.getElementById('tabbar')?.getBoundingClientRect().top ?? window.innerHeight;
  for (const el of document.querySelectorAll('.sidebar[data-open=true] :is(a.nav-item, summary.nav-item, .mm-toggle, .person-switch)')) {
    if (shown(el) && el.getBoundingClientRect().bottom > bar + 1) out.covered.push((el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 30));
  }
  window.scrollTo(0, 0);
  return out;
}

// Runs in the page at 150% zoom: the rail list must end above its foot, or scroll.
function railLook() {
  const list = document.querySelector('.sidebar-scroll'), foot = document.querySelector('.side-foot');
  if (!list || !foot || !foot.getClientRects().length) return {under: []};
  const scrolls = ['auto', 'scroll'].includes(getComputedStyle(list).overflowY);
  const top = foot.getBoundingClientRect().top;
  const under = scrolls ? [] : [...list.querySelectorAll('.nav-item')].filter(e => e.getClientRects().length && e.getBoundingClientRect().bottom > top + 1).map(e => e.getAttribute('aria-label') || e.innerText.trim());
  return {under};
}

// Taps every mark of the first trace, in the middle and 8 px to the side away from its neighbour: that mark's line opens.
async function pulseTaps(page) {
  const out = [], n = await page.locator('.pulse-tr[data-tk] .pulse-mark').count();
  for (let i = 0; i < n; i++) for (const side of [0, 1]) {
    const at = await page.evaluate(({i, side}) => {
      const marks = [...document.querySelectorAll('.pulse-tr[data-tk] .pulse-mark')], mid = m => { const r = m.getBoundingClientRect(); return r.left + r.width / 2; };
      marks[i].scrollIntoView({block: 'center'});
      const x = mid(marks[i]), near = marks.filter((_, k) => k !== i).map(mid).sort((p, q) => Math.abs(p - x) - Math.abs(q - x))[0], r = marks[i].getBoundingClientRect();
      return {id: marks[i].dataset.id, x: x + (side ? (near > x ? -8 : 8) : 0), y: r.top + r.height / 2};
    }, {i, side});
    await page.mouse.click(at.x, at.y);
    await page.waitForTimeout(120);
    const got = await page.evaluate(() => document.querySelector('.pulse-mark.is-sel')?.dataset.id || 'none');
    if (got !== at.id) out.push(`a tap on mark ${i + 1}${side ? ', 8 px beside its middle,' : ''} picks another one`);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(120);
  }
  if (n < 3) out.push(`only ${n} marks drawn`);
  return out;
}

test('page health: every main page at 1280, 1920 and 390 px', {timeout: 420_000}, async () => {
  const {chromium} = require(path.join(PW, 'playwright'));
  fs.mkdirSync(OUT, {recursive: true});
  const view = JSON.parse(fs.readFileSync(VIEW, 'utf8'));
  const state = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete state._note; delete state.chat_activity; delete state.act_answer;
  state.addons.push({name: 'lessons', dashboard: {label: 'Lessons', icon: 'book', order: 50, title: 'Lessons', subtitle: 'What your helpers learned.'}});
  // the crowded case of report r-1117-1256-ws-2: every add-on in the menu, the build badge, an uncovered Done-when part
  for (const [name, icon] of [['contacts', 'phone'], ['factory', 'pen'], ['focus', 'target'], ['insights', 'chart'], ['sync', 'cloud'], ['publish', 'link']])
    state.addons.push({name, dashboard: name === 'contacts' ? {label: 'Relay', icon, panel: 'phone'} : {label: name[0].toUpperCase() + name.slice(1), icon}});
  // a live page (Pulse is there with it), a Space, and one task so a Board card shows its count
  state.addons.push({name: 'terminals', dashboard: {label: 'Live', icon: 'terminal'}, page: {live_session: true}});
  state.spaces = [{id: SPACE, name: 'Marketing', icon: ''}];
  state.build = 'development';
  const result = state.tickets.find(t => t.status === 'review');
  result.proof = {...(result.proof || {}), uncovered: ['The owner has approved the result']};
  const reads = answers(state);
  const never = neverList();
  assert.ok(never.length > 20, 'never-list read from docs/wording.md');
  const problems = [];
  const browser = await headless.launch(chromium);
  try {
    for (const vp of WIDTHS) {
      const context = await browser.newContext({viewport: {width: vp.width, height: vp.height}});
      await context.route('**/*', async route => {
        const url = new URL(route.request().url());
        const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
        if (url.origin !== BASE) return route.abort();
        if (url.pathname === '/api/state') return json(state);
        if (url.pathname === '/api/addon/lessons') return json({state: 'ok', view});
        if (url.pathname === '/api/act') return json(state);
        if (url.pathname === '/api/events') return route.fulfill({status: 204, body: ''});
        if (url.pathname === '/api/activity') return route.fulfill({status: 200, contentType: 'text/event-stream', body: reads[url.pathname].map(e => `event: activity\ndata: ${JSON.stringify(e)}\n\n`).join('')});
        if (reads[url.pathname]) return json(reads[url.pathname]);
        if (url.pathname.startsWith('/api/')) return route.fulfill({status: 404, body: ''});
        const rel = url.pathname === '/' ? 'index.html' : path.normalize(url.pathname).replace(/^[/\\]+/, '');
        const kit = rel.startsWith('kit' + path.sep);
        const file = kit ? path.join(KIT, rel.slice(4)) : path.join(WEB, rel);
        if (!file.startsWith(kit ? KIT : WEB) || !fs.existsSync(file)) return route.fulfill({status: 404, body: ''});
        return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream',
          headers: {'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; style-src 'self'"}, body: fs.readFileSync(file)});
      });
      const page = await context.newPage();
      let here = '';
      page.on('pageerror', e => problems.push(`${vp.label} ${here}: page error ${String(e).slice(0, 120)}`));
      const report = (o, at) => {
        if (PHONE(vp) && o.sideways > 4) problems.push(`${vp.label} ${at}: scrolls sideways (${o.sideways} px too wide)`);
        if (o.rows > 12) problems.push(`${vp.label} ${at}: top bar on two rows (${Math.round(o.rows)} px apart)`);
        for (const t of o.tiny) problems.push(`${vp.label} ${at}: tap target too small: ${t}`);
        for (const f of o.small) problems.push(`${vp.label} ${at}: field text under ${FIELD_FONT_MIN} px (an iPhone zooms the page): ${f}`);
        for (const c of o.cut) problems.push(`${vp.label} ${at}: cut off at the right edge: ${c}`);
        for (const w of o.words) problems.push(`${vp.label} ${at}: never-list word ${w} (a plain word in docs/wording.md counts on every page; to ban it in one place only, add a note in brackets there)`);
        for (const l of o.leaks) problems.push(`${vp.label} ${at}: program value on screen: ${l}`);
      };
      for (const hash of pages(state)) {
        here = hash;
        await page.goto('about:blank');
        await page.goto(BASE + '/' + hash);
        const ready = await page.waitForFunction(() => {
          const m = document.querySelector('main');
          return m && !m.querySelector('.skeleton-page[aria-busy="true"]') && m.innerText.trim().length > 20;
        }, null, {timeout: 15_000}).then(() => true, () => false);
        await page.waitForTimeout(300);
        await page.screenshot({path: path.join(OUT, `${vp.name.replace(/\W+/g, "-")}-${hash.replace(/\W+/g, '-').replace(/^-/, '')}.png`)});
        if (!ready) { problems.push(`${vp.label} ${hash}: shows nothing within 15 s`); continue; }
        const o = await page.evaluate(look, {never, leak: LEAK, phone: PHONE(vp), tapMin: TAP_MIN, fieldMin: FIELD_FONT_MIN});
        report(o, hash);
        if (vp.name === 'zoom 150%') for (const n of (await page.evaluate(railLook)).under) problems.push(`${vp.label} ${hash}: menu item under the menu foot: ${n}`);
        if (PHONE(vp) && hash === '#home') {
          await page.click('#tabbar [data-tab="more"]');
          await page.waitForTimeout(300);
          await page.screenshot({path: path.join(OUT, `${vp.name.replace(/\W+/g, '-')}-menu.png`)});
          const m = await page.evaluate(menuLook);
          if (m.sideways > 4) problems.push(`${vp.label} menu: scrolls sideways (${m.sideways} px too wide)`);
          for (const x of m.overlap) problems.push(`${vp.label} menu: top-bar items overlap: ${x}`);
          for (const x of m.covered) problems.push(`${vp.label} menu: behind the bottom bar: ${x}`);
          if (!await page.locator('#report-problem').isVisible()) problems.push(`${vp.label} menu: no Report a problem`);
          await page.click('#tabbar [data-tab="more"]');
          // the search window (the top bar's Search icon): its field is typed in too
          await page.click('#topbar-search');
          const open = await page.waitForSelector('dialog.palette[open] .palette-q', {timeout: 5_000}).then(() => true, () => false);
          await page.screenshot({path: path.join(OUT, `${vp.name.replace(/\W+/g, '-')}-search.png`)});
          if (!open) problems.push(`${vp.label} search: the Search icon opens no search window`);
          else for (const f of (await page.evaluate(look, {never: [], leak: LEAK, phone: true, tapMin: 0, fieldMin: FIELD_FONT_MIN})).small) problems.push(`${vp.label} search: field text under ${FIELD_FONT_MIN} px (an iPhone zooms the page): ${f}`);
          await page.keyboard.press('Escape');
        }
      }
      if (PHONE(vp) || process.env.VIEWS_AT_ALL_WIDTHS) for (const [name, hash, click, shows] of PHONE_VIEWS) {
        here = name;
        if (['more', 'search'].includes(name) && !PHONE(vp)) continue;  // the phone's own bars
        await page.goto('about:blank');
        await page.goto(BASE + '/' + hash);
        try {
          await page.waitForFunction(() => { const m = document.querySelector('main'); return m && !m.querySelector('.skeleton-page[aria-busy="true"]') && m.innerText.trim().length > 20; }, null, {timeout: 15_000});
          if (click) await page.locator(click).filter({visible: true}).first().click({timeout: 5000});
          if (shows) await page.locator(shows).first().waitFor({timeout: 5000});
        } catch (e) { problems.push(`${vp.label} ${name}: does not open: ${String(e).split('\n')[0].slice(0, 120)}`); }
        await page.waitForTimeout(400);
        await page.screenshot({path: path.join(OUT, `${vp.name.replace(/\W+/g, '-')}-view-${name}.png`)});
        if (PHONE(vp)) {
          // Pulse names a ticket with no work now "Quiet" (the owner's pick, ORCH-4232); the word is banned for Home's counts
          const o = await page.evaluate(look, {never: name === 'pulse' ? never.filter(w => w !== 'Quiet') : never, leak: LEAK, phone: true, tapMin: TAP_MIN, fieldMin: FIELD_FONT_MIN});
          report(name === 'more' ? {...o, rows: 0} : o, name);  // with More open the bar may take a second row (320 px, style.css)
        }
        // Pulse: marks closer than a finger share the room, so a tap beside one picks the nearest (ORCH-5731)
        if (PHONE(vp) && name === 'pulse') for (const p of await pulseTaps(page)) problems.push(`${vp.label} pulse: ${p}`);
        if (PHONE(vp) && name === 'board') {
          const card = page.locator('.ticket-tile').first(), id = await card.getAttribute('data-ticket');
          await card.evaluate(el => el.scrollIntoView({block: 'center'}));  // on a small phone it can start behind the bottom bar (ORCH-4985)
          const box = await card.boundingBox();
          await page.mouse.click(box.x + box.width / 3, box.y + 6);  // the card's upper edge, above the words
          if (!(await page.evaluate(() => location.hash)).includes(id)) problems.push(`${vp.label} board: a tap on a card does not open its ticket`);
        }
      }
      await context.close();
    }
  } finally { await browser.close(); }
  assert.deepEqual([...new Set(problems)], [], 'screenshots in ' + OUT);
});
