const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
// ORCH-4320: an add-on's Home card ([[home_card]]) and ticket panel ([[ticket_panel]]), pages/addon-places.js.
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/addon-places.js'), 'utf8');

function page({list, snapshot = false, store = {}, answers = {}} = {}) {
  const el = (tag, props, ...kids) => {
    const n = {tag, props: props || {}, kids: kids.flat().filter(k => k != null), append(...k) { this.kids.push(...k); }};
    Object.defineProperty(n, 'childNodes', {get() { return this.kids; }});
    return n;
  };
  const asked = [], renders = [];
  const c = vm.createContext({
    snapshot, h: el, fragment: (...k) => el('#frag', {}, ...k), array: v => Array.isArray(v) ? v : [], clean: x => String(x),
    iconEl: n => el('icon', {name: n}), addons: () => list || [], render: () => renders.push(1),
    OrchBlocks: {render: blocks => el('blocks', {types: blocks.map(b => b.type).join(',')})},
    localStorage: {getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; }},
    fetch: url => { asked.push(url); return Promise.resolve({ok: true, json: () => Promise.resolve(answers[url] || {state: 'ok', view: {blocks: [{type: 'stat'}]}})}); },
    window: {}, module: {},
  });
  vm.runInContext(src + '\nthis.cards = homeAddonCards; this.panels = ticketAddonPanels; this.fits = ticketPanelFits; this.placeViews = placeViews;', c);
  return {c, asked, renders, store};
}
const text = n => n == null ? '' : typeof n === 'string' ? n : (n.kids || []).map(text).join('');
const find = (n, pred) => !n || typeof n !== 'object' ? [] : [...(pred(n) ? [n] : []), ...(n.kids || []).flatMap(k => find(k, pred))];
const all = nodes => ({tag: 'root', props: {}, kids: nodes || []});
const PRINTER = {name: 'printer', dashboard: {label: 'Printer'}, home_card: [
  {title: 'Printer', args: ['card'], size: 'small', refresh: 120},
  {title: 'Ink', args: ['ink'], size: 'small', refresh: 300},
  {title: 'Queue', args: ['queue'], size: 'wide', refresh: 300},
], ticket_panel: [{title: 'Printing', args: ['panel', '{ticket}'], when: ['bug']}, {title: 'Its jobs', args: ['jobs', '{ticket}'], when: 'ext'}]};

test('Home: each card asks its own place once, shows Loading, then repaints with the answer', async () => {
  const p = page({list: [PRINTER]});
  const out = all(p.c.cards());
  assert.deepEqual(p.asked, ['/api/addon-place?addon=printer&place=home&i=0', '/api/addon-place?addon=printer&place=home&i=1', '/api/addon-place?addon=printer&place=home&i=2']);
  assert.equal(find(out, n => n.props['data-key'] === 'home-addon-printer-0-loading').length, 1);
  await new Promise(r => setTimeout(r, 0));
  assert.equal(p.renders.length, 3);
  const again = all(p.c.cards());
  assert.equal(p.asked.length, 3, 'not asked again before its refresh time');
  assert.equal(find(again, n => n.tag === 'blocks').length, 3);
  // two small cards share a row, the wide one stands alone; the card names its add-on
  const rows = again.kids;
  assert.equal(rows[0].props.className, 'grid-2');
  assert.equal(rows[0].kids.length, 2);
  assert.equal(rows[1].props['data-key'], 'home-addon-printer-2');
  assert.match(text(rows[1]), /^QueuePrinter/);
});

test('Home: Move down and Hide are kept in this browser; a hidden card comes back with Show', () => {
  const p = page({list: [PRINTER]});
  const button = (out, key) => find(all(out), n => n.props['data-key'] === key)[0];
  const first = button(p.c.cards(), 'home-addon-printer-0-up');
  assert.equal(first, undefined, 'the first card cannot move up');
  button(p.c.cards(), 'home-addon-printer-0-down').onclick({preventDefault() {}});
  assert.deepEqual(JSON.parse(p.store['orch.home.addonCards']).order, ['printer#1', 'printer#0', 'printer#2']);
  const moved = all(p.c.cards());
  assert.deepEqual(find(moved, n => n.props['data-addon-card']).map(n => n.props['data-addon-card']), ['printer#1', 'printer#0', 'printer#2']);
  button(p.c.cards(), 'home-addon-printer-2-hide').onclick({preventDefault() {}});
  const hidden = all(p.c.cards());
  assert.equal(find(hidden, n => n.props['data-addon-card'] === 'printer#2').length, 0);
  assert.match(text(hidden), /1 add-on card is hidden\.Show/);
  button(p.c.cards(), 'home-addon-show').onclick();
  assert.equal(find(all(p.c.cards()), n => n.props['data-addon-card']).length, 3);
});

test('Home: no add-on card in a shared read-only copy, and none when no add-on has one', () => {
  assert.equal(page({list: [PRINTER], snapshot: true}).c.cards(), null);
  assert.equal(page({list: [{name: 'sync'}]}).c.cards(), null);
});

test('Home: bad saved choices are ignored', () => {
  const p = page({list: [PRINTER], store: {'orch.home.addonCards': '{"hidden":["<x>", 3],"order":"no"}'}});
  assert.equal(find(all(p.c.cards()), n => n.props['data-addon-card']).length, 3);
  assert.equal(page({list: [PRINTER], store: {'orch.home.addonCards': 'not json'}}).c.cards().length, 2);
});

test('Ticket: a panel shows when its kind is listed or the ticket holds the add-on data, asking with the ticket id', () => {
  const p = page({list: [PRINTER]});
  assert.equal(p.c.panels({id: 't_abc123', kind: {name: 'feature'}}), null);
  const bug = p.c.panels({id: 't_abc123', kind: {name: 'bug', by: 'x'}});
  assert.equal(bug.length, 1);
  assert.equal(bug[0].props['data-addon-panel'], 'printer#0');
  assert.deepEqual(p.asked, ['/api/addon-place?addon=printer&place=ticket&i=0&ticket=t_abc123']);
  const ext = p.c.panels({id: 't_def456', kind: {name: 'bug'}, ext: {printer: {job: 1}}});
  assert.deepEqual(ext.map(n => n.props['data-addon-panel']), ['printer#0', 'printer#1']);
  assert.match(text(ext[1]), /^Its jobsPrinter/);
  assert.equal(p.c.panels({id: '../x', kind: {name: 'bug'}}), null);
  assert.equal(page({list: [PRINTER], snapshot: true}).c.panels({id: 't_abc123', kind: {name: 'bug'}}), null);
});

test('a place that does not answer says so in plain words, never the add-on text as markup', async () => {
  const p = page({list: [PRINTER], answers: {'/api/addon-place?addon=printer&place=home&i=0': {state: 'error', view: null, message: 'It took too long to answer.'}}});
  p.c.cards();
  await new Promise(r => setTimeout(r, 0));
  const out = all(p.c.cards());
  assert.equal(text(find(out, n => n.props['data-key'] === 'home-addon-printer-0-error')[0]), 'It took too long to answer.');
});

test('a failed read keeps the last answer and says it is old', async () => {
  const p = page({list: [PRINTER]});
  p.c.cards();
  await new Promise(r => setTimeout(r, 0));
  const entry = [...p.c.placeViews.values()][0];
  entry.at = 0;   // its refresh time has come
  p.c.fetch = () => Promise.resolve({ok: false});
  p.c.cards();
  await new Promise(r => setTimeout(r, 0));
  const out = all(p.c.cards());
  assert.equal(text(find(out, n => n.props['data-key'] === 'home-addon-printer-0-stale')[0]), 'It did not answer.');
  assert.equal(find(out, n => n.tag === 'blocks').length, 3, 'the old numbers stay');
});

// ORCH-4922: cards of several add-ons with the same title are one card; an optional card shows only with something to say
const chips = (...labels) => ({state: 'ok', view: {blocks: labels.length ? [{type: 'chips', items: labels.map(label => ({label}))}] : []}});
const HEALTH = [{name: 'pulls', dashboard: {label: 'Pull requests'}, home_card: [{title: 'Health', args: ['health'], size: 'wide', refresh: 60}]},
  {name: 'watch', dashboard: {label: 'Monitor'}, home_card: [{title: 'Health', args: ['health'], size: 'wide', refresh: 60, optional: true}]}];
const askUrl = name => '/api/addon-place?addon=' + name + '&place=home&i=0';
async function healthPage(list, answers, store) {
  const p = page({list, answers, store});
  p.c.OrchBlocks.render = blocks => ({tag: 'blocks', props: {}, kids: blocks.flatMap(b => (b.items || []).map(i => i.label + ';'))});
  const first = all(p.c.cards());
  await new Promise(r => setTimeout(r, 0));
  return {p, first, out: all(p.c.cards())};
}
test('Home: two add-ons with a Health card share one card, all chips in one row; Hide and Move act on both', async () => {
  const {p, first, out} = await healthPage([...HEALTH, PRINTER], {[askUrl('pulls')]: chips('Relay: works'), [askUrl('watch')]: chips('Computers: 1 of 2 answers')});
  assert.match(text(first), /^HealthPull requestsMove down/, 'until Monitor answered the card is as before');
  const cards = find(out, n => n.props['data-addon-card']);
  assert.equal(cards.filter(n => /^Health/.test(text(n))).length, 1);
  assert.match(text(cards[0]), /^HealthPull requests · Monitor/);
  const rows = find(cards[0], n => n.tag === 'blocks');
  assert.equal(rows.length, 1);
  assert.equal(text(rows[0]), 'Relay: works;Computers: 1 of 2 answers;');
  const b = k => find(all(p.c.cards()), n => n.props['data-key'] === k)[0];
  b('home-addon-pulls-0-down').onclick({preventDefault() {}});
  assert.deepEqual(JSON.parse(p.store['orch.home.addonCards']).order, ['printer#0', 'pulls#0', 'watch#0', 'printer#1', 'printer#2']);
  b('home-addon-pulls-0-hide').onclick({preventDefault() {}});
  assert.deepEqual(JSON.parse(p.store['orch.home.addonCards']).hidden, ['pulls#0', 'watch#0']);
  assert.match(text(all(p.c.cards())), /1 add-on card is hidden/);
});
test('Home: an optional card with nothing to say is not there, also while it loads', async () => {
  const none = await healthPage([HEALTH[1]], {[askUrl('watch')]: chips()});
  assert.equal(text(none.first), ''); assert.equal(text(none.out), '');
  const alone = await healthPage([HEALTH[1]], {[askUrl('watch')]: chips('Computers: 2 of 2 answer')});
  assert.match(text(alone.out), /^HealthMonitorHide this cardComputers: 2 of 2 answer;$/);
  const both = await healthPage(HEALTH, {[askUrl('pulls')]: chips('Relay: works'), [askUrl('watch')]: chips()});
  assert.match(text(both.out), /^HealthPull requestsHide this cardRelay: works;$/);
});
test('Home: one part of a shared card that cannot be read says so by name, the other still shows', async () => {
  const {out} = await healthPage(HEALTH, {[askUrl('pulls')]: {state: 'error', view: null, message: 'It took too long to answer.'}, [askUrl('watch')]: chips('Computers: 2 of 2 answer')});
  assert.match(text(out), /Pull requests: It took too long to answer\.Computers: 2 of 2 answer;$/);
});
test('Home: a kept answer with a newer one on its way is asked again in 3 seconds until it is there, not after a minute (ORCH-4922)', async () => {
  const answers = {[askUrl('pulls')]: {...chips('Relay: works'), renewing: true}};
  const p = page({list: [HEALTH[0]], answers});
  const waits = [];
  p.c.setTimeout = (_, ms) => waits.push(ms);
  const ask = async () => { p.c.cards(); await new Promise(r => setTimeout(r, 0)); };
  const later = ms => { p.c.placeViews.get('home-addon-pulls-0').at -= ms; };
  await ask();
  await ask(); assert.equal(p.asked.length, 1);
  for (let n = 0; n < 5; n++) { later(3000); await ask(); }  // a read slower than 3 seconds: still the kept answer
  assert.equal(p.asked.length, 6);
  assert.deepEqual(waits, [3050, 3050, 3050, 3050, 3050, 60050], 'at most five in a row');
  answers[askUrl('pulls')] = chips('Relay: works');  // the newer one is there: back to the card's own pace
  later(60000); await ask();
  assert.equal(waits.at(-1), 60050);
});
