// ORCH-6751: a rule that was not saved goes back to what is saved; Personal comes back by itself when it answers again;
// calendars of another source are called by its name.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = fs.readFileSync(path.join(__dirname, '../src/orch_personal/web/personal.js'), 'utf8');
const CSS = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');

function node(tag) {
  let value = '';
  const n = {tag, className: '', children: [], attrs: {}, dataset: {}, hidden: false, textContent: '', on: {}, style: {setProperty() {}},
    append(...k) { this.children.push(...k.filter(c => c != null)); },
    replaceChildren(...k) { this.children = k.filter(c => c != null); },
    setAttribute(a, v) { this.attrs[a] = v; }, addEventListener(t, f) { this.on[t] = f; },
    get firstChild() { return this.children[0] || {}; }, get lastChild() { return this.children.at(-1) || {}; }, get childNodes() { return this.children; },
    focus() {}, prepend() {}, querySelector: () => null,
    get text() { return this.textContent + this.children.map(c => typeof c === 'string' ? c : c.text || '').join(' '); },
    get value() { return tag === 'select' ? value || (this.children.find(o => o.selected) || {}).value || '' : value; }, set value(v) { value = v; }};
  return n;
}
const all = (n, ok, out = []) => { if (n && typeof n === 'object') { if (ok(n)) out.push(n); (n.children || []).forEach(c => all(c, ok, out)); } return out; };
const tick = () => new Promise(r => setTimeout(r, 15));
const button = (root, label) => all(root, n => n.tag === 'button' && n.text.trim() === label)[0];

// web: {down, saves, get}: is the server away, does a write work, more answers by path
async function page(hash, web, parts = []) {
  const ids = {}, timers = [], hooks = {}, said = [], drawn = {syncs: 0};
  const document = {documentElement: {dataset: {prefix: ''}}, getElementById: id => ids[id] || (ids[id] = node(id)), createElement: node,
    querySelectorAll: () => [], activeElement: null};
  const today = {parts, can_add: [], needs_you: [], activity: [], ways: [], soon: [], later: []};
  const fetch = async (url, init) => {
    if (web.down) throw new TypeError('Failed to fetch');
    if (init && init.method === 'POST') return web.saves ? {ok: true, status: 200, json: async () => ({result: {helpers: true}})} : {ok: false, status: 503, json: async () => ({error: 'Not saved.'})};
    const more = Object.entries(web.get || {}).find(([p]) => url.includes(p));
    return {ok: true, status: 200, json: async () => structuredClone(more ? more[1] : today)};
  };
  const UI = {toast: t => said.push(t), select: {sync: () => drawn.syncs++}};
  const ctx = vm.createContext({document, fetch, UI, window: {UI}, addEventListener(t, f) { hooks[t] = f; }, location: {pathname: '/', hash},
    AbortSignal: {timeout: () => undefined}, Node: Object, decodeURIComponent, clearTimeout: id => { timers[id - 1] = null; },
    setTimeout: (f, ms) => (ms >= 1000 ? timers.push(f) : setTimeout(f, ms)), Date, Math, matchMedia: () => ({matches: false})});
  vm.runInContext(SRC, ctx);
  await tick();
  return {view: ids.view, said, drawn, hooks, timers};
}

const RULES = {notes: {on: true, folder: '/n', read: 'attached', write: 'never'}, read: {never: 'Never', attached: 'Attached', all: 'All'}, write: {never: 'Never', add: 'Add'}};
const NOTES = {notes: [{id: 'a', title: 'One', group: '', changed: '2026-12-01T10:00:00Z', links: ['b'], linked_from: []},
    {id: 'b', title: 'Two', group: '', changed: '2026-12-01T10:00:00Z', links: ['a'], linked_from: ['a']}], total: 2, titles: {}, folder: 'Notes'};
const CAL = {on: true, levels: {nothing: 'Nothing', busy: 'Busy times'}, moves_words: {never: 'Never', suggest: 'Suggest'},
  week: {from: '2026-11-16', days: 7, zone: 'Europe/Zurich', read_at: '2026-11-16T08:00:00Z', events: [], overlaps: [], moves: 'never', note: null,
    calendars: [{id: 'w', title: 'Work', account: 'Office', color: 0, level: 'nothing'}]}};

async function change(p, label, to) {
  const sel = all(p.view, n => n.tag === 'select' && n.attrs['aria-label'] === label)[0];
  assert.ok(sel, label);
  sel.value = to;
  await sel.on.change();
  return sel;
}

for (const [hash, part, label, was, to, get] of [
  ['#notes', 'notes', 'Read notes', 'attached', 'never', {'/api/rules': RULES, '/api/notes': NOTES}],
  ['#calendar', 'calendar', 'Helpers can use from Work', 'nothing', 'busy', {'/api/calendar': CAL}],
  ['#calendar', 'calendar', 'Add or move an event', 'never', 'suggest', {'/api/calendar': CAL}],
]) test(`${label}: not saved goes back to what is saved, also as it is drawn`, async () => {
  const web = {saves: false, get};
  const p = await page(hash, web, [{part, label: part, uses: ''}]);
  let sel = await change(p, label, to);
  assert.equal(sel.value, was);
  assert.equal(p.drawn.syncs, 1);
  assert.deepEqual(p.said, ['Not saved.']);
  if (part !== 'notes') return;  // Calendar draws itself again after a save
  web.saves = true;
  sel = await change(p, label, to);
  assert.equal(sel.value, to);
  web.saves = false;
  sel = await change(p, label, 'all');
  assert.equal(sel.value, to);  // the last saved one, not the one the page opened with
});

test('two quick changes: the field ends on what is saved, whichever answer comes first', async () => {
  const body = SRC.slice(SRC.indexOf('  function savesItself('), SRC.indexOf('  const count = '));
  const savesItself = new Function('say', 'window', `${body}\nreturn savesItself;`)(() => {}, {});
  for (const [order, answers, end] of [[[1, 0], [true, false], 'all'], [[0, 1], [true, true], 'never'], [[1, 0], [true, true], 'never'], [[0, 1], [false, false], 'attached']]) {
    const ends = [], field = {type: 'select-one', value: 'attached', addEventListener(_t, f) { this.change = f; }};
    savesItself(field, () => new Promise(r => ends.push(r)));
    field.value = 'all'; const a = field.change();
    field.value = 'never'; const b = field.change();
    for (const i of order) { ends[i](answers[i]); await tick(); }
    await Promise.all([a, b]);
    assert.equal(field.value, end);
  }
});

test('away: Try again, a look every 10 seconds, and when the line is back', async () => {
  const web = {down: true};
  const p = await page('', web, [{part: 'notes', label: 'Notes', line: '2 notes', uses: 'nothing'}]);
  assert.match(p.view.text, /can’t be shown right now/);
  assert.ok(button(p.view, 'Try again'));
  assert.doesNotMatch(p.view.text, /Reload the page/);
  assert.equal(p.timers.filter(Boolean).length, 1);
  await p.timers.findLast(Boolean)();
  assert.match(p.view.text, /can’t be shown right now/);
  web.down = false;
  await p.hooks.online();
  await tick();
  assert.match(p.view.text, /2 notes/);
  assert.doesNotMatch(p.view.text, /can’t be shown/);
});

test('away: the button and the timer bring it back too', async () => {
  for (const how of ['button', 'timer']) {
    const web = {down: true};
    const p = await page('', web, [{part: 'notes', label: 'Notes', line: '2 notes', uses: 'nothing'}]);
    web.down = false;
    await (how === 'button' ? button(p.view, 'Try again').on.click() : p.timers.findLast(Boolean)());
    await tick();
    assert.match(p.view.text, /2 notes/, how);
    p.hooks.online();  // nothing waits any more: no second drawing
  }
});

test('one link is 1 link', async () => {
  const p = await page('#notes', {get: {'/api/rules': RULES, '/api/notes': NOTES}}, [{part: 'notes', label: 'Notes', uses: ''}]);
  assert.match(p.view.text, /1 link(?!s)/);
  assert.match(p.view.text, /2 links/);
});

test('calendars of another source are called by its name', async () => {
  const parts = [{part: 'calendar', label: 'Calendar', uses: '', way: 'Outlook calendar'}];
  const p = await page('#calendar', {get: {'/api/calendar': {...CAL, week: {...CAL.week, way: 'Outlook calendar'}}}}, parts);
  assert.match(p.view.text, /read from Outlook calendar/);
  assert.match(p.view.text, /through Outlook calendar/);
  assert.doesNotMatch(p.view.text, /Calendar app/);
  const add = await page('#parts', {}, parts);
  assert.match(add.view.text, /Outlook calendar/);
  const own = await page('#calendar', {get: {'/api/calendar': CAL}}, [{part: 'calendar', label: 'Calendar', uses: ''}]);
  assert.match(own.view.text, /read from your Calendar app/);
});

test('a long sender is cut and leaves the subject the larger part', async () => {
  const p = await page('', {}, [{part: 'mail', label: 'Mail', line: '1 needs you', uses: '', rows: [{title: 'Offer', from: 'x'.repeat(60)}]}]);
  const side = all(p.view, n => n.text === 'x'.repeat(60) && /\bside\b/.test(n.className))[0];
  assert.match(side.className, /\btruncate\b/);
  assert.match(CSS, /\.glance \.side\.truncate\{flex:0 1 auto;min-width:0;max-width:40%\}/);
});
