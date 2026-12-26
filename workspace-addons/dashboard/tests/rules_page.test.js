'use strict';
// ORCH-5446: the Rules page (pages/rules.js) in a fake DOM, against a small copy of what the core answers (the newest
// 200 changes and the newest 200 rows of what the rules did): one change under many "did" rows still shows and counts,
// rows from "Load earlier" stay after the re-read, and every area has its own icon.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/rules.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const walk = (n, f, out = []) => { if (n && typeof n === 'object') { if (f(n)) out.push(n); (n.children || []).forEach(c => walk(c, f, out)); } return out; };
const byKey = (n, k) => walk(n, x => x.attrs?.['data-key'] === k);
const NOW = new Date('2026-12-23T12:00:00Z');
const at = s => new Date(NOW - s * 1000).toISOString().slice(0, 19) + 'Z';
const change = (what, s) => ({at:at(s), area:'review', what, by:'human:Severin', kind:'change', who_kind:'person', who_name:'Severin'});
const did = (i, s) => ({at:at(s), area:'computer', what:'Held ' + i, by:'orch:computer', kind:'did', who_kind:'orch', who_name:'orch itself'});
const AREAS = ['ask', 'review', 'protected', 'contacts', 'skills', 'spending', 'computer', 'web'].map(id => ({id, label:id, last:id === 'review' ? {} : null}));

function page(log) {
  const c = {log, asked:[], h, clean:v => String(v ?? ''), iconEl:name => h('icon', {name}), fragment:(...k) => h('frag', {}, ...k), heading:t => h('h1', {}, t),
    skeletonFor:() => h('skeleton'), pageNotice:o => h('notice', o, o.what), RULES_PAGE_NAME:'Rules', snapshot:false, route:() => ({kind:'rules'}), render() {},
    now:() => NOW, parse:v => v ? new Date(v) : null, date:v => String(v).slice(0, 10), tickets:() => [], sameTicket:() => false,
    document:{addEventListener() {}}, window:{UI:{pageEmpty:o => h('empty', {'data-key':o.dataKey}, o.title)}, orch:{toast() {}}},
    fetch:async url => {
      c.asked.push(url);
      const before = new URL(url, 'http://x').searchParams.get('before'), n = {change:0, did:0};
      const changes = [...c.log].sort((a, b) => a.at < b.at ? 1 : a.at > b.at ? -1 : 0).filter(r => (!before || r.at <= before) && ++n[r.kind] <= 200);
      return {ok:true, json:async () => ({started:at(9e6), week_start:'2026-12-21T00:00:00Z', changes, areas:AREAS})};
    }};
  vm.createContext(c);
  vm.runInContext(src + '\nthis.rlUi = rlUi;', c);
  c.whats = () => walk(c.rulesPage(), x => x.attrs?.['data-key'] === 'rules-row').map(r => text(walk(r, x => x.attrs?.className === 'rlog-what')[0].children[0]));
  c.held = () => Array.from(c.rlUi.data.changes, r => r.what);
  return c;
}
const many = (n, from = 0, step = 10) => Array.from({length:n}, (_, i) => did(from + i, 60 + (from + i) * step));

test('one change under 200 newer rows of what the rules did shows, and counts for the week', async () => {
  const c = page([...many(200), change('Away mode: on', 5000)]);
  await c.rulesLoad();
  const p = c.rulesPage();
  assert.equal(byKey(p, 'rules-empty').length, 0);
  assert.match(text(byKey(p, 'rules-strip')[0]), /1 change this week/);
  assert.deepEqual(c.whats(), ['Away mode: on']);
});

test('rows from Load earlier stay after the re-read, with the new ones on top', async () => {
  const c = page([...many(250), change('Away mode: on', 5000)]);
  await c.rulesLoad();
  assert.equal(byKey(c.rulesPage(), 'rules-more').length, 0, 'every change is here already');
  c.rlUi.did = true;
  assert.equal(byKey(c.rulesPage(), 'rules-more').length, 1);
  await c.rulesMore();
  assert.equal(c.held().length, 251);
  assert.equal(byKey(c.rulesPage(), 'rules-more').length, 0, 'nothing older is left');
  c.log.push(did('new', 1));
  await c.rulesLoad(true);
  assert.equal(c.held().length, 252);
  assert.equal(c.held()[0], 'Held new');
  assert.equal(new Set(c.held()).size, 252);
  assert.ok(c.held().includes('Held 249'));
  assert.equal(byKey(c.rulesPage(), 'rules-more').length, 0);
});

test('Load earlier walks through both kinds without a hole', async () => {
  const log = [...many(650), ...Array.from({length:450}, (_, i) => change('C' + i, 65 + i * 37))], c = page(log);
  c.rlUi.did = true;
  await c.rulesLoad();
  for (let i = 0; i < 20 && byKey(c.rulesPage(), 'rules-more').length; i++) await c.rulesMore();
  assert.deepEqual(c.held().sort(), log.map(r => r.what).sort());
  const times = Array.from(c.rlUi.data.changes, r => r.at);
  assert.deepEqual(times, [...times].sort().reverse());
});

test('changes loaded while the switch was off leave no hole in what the rules did', async () => {
  const log = [...many(650), ...Array.from({length:450}, (_, i) => change('C' + i, 65 + i * 37))], c = page(log);
  await c.rulesLoad();
  await c.rulesMore();
  assert.equal(c.held().filter(w => w[0] === 'C').length > 200, true);
  c.rlUi.did = true;
  for (let i = 0; i < 20 && byKey(c.rulesPage(), 'rules-more').length; i++) await c.rulesMore();
  assert.deepEqual(c.held().sort(), log.map(r => r.what).sort());
});

test('more than a full read of new rows since the last one: the older rows go, and Load earlier brings them back', async () => {
  const c = page(many(50, 300));
  c.rlUi.did = true;
  await c.rulesLoad();
  c.log.push(...many(300));
  await c.rulesLoad(true);
  assert.equal(c.held().length, 200);
  await c.rulesMore();
  assert.equal(c.held().length, 350);
  assert.equal(byKey(c.rulesPage(), 'rules-more').length, 0);
});

test('200 rows in one second end Load earlier instead of asking for ever', async () => {
  const c = page(Array.from({length:300}, (_, i) => did(i, 60)));
  c.rlUi.did = true;
  await c.rulesLoad();
  await c.rulesMore();
  assert.equal(byKey(c.rulesPage(), 'rules-more').length, 0);
});

test('every area has its own icon, and the kit has it', async () => {
  const c = page([change('Away mode: on', 5000)]);
  await c.rulesLoad();
  const p = c.rulesPage(), icon = id => walk(byKey(p, 'rules-nohist-' + id)[0], x => x.tag === 'icon')[0].attrs.name;
  assert.deepEqual(['spending', 'computer', 'web'].map(icon), ['chart', 'monitor', 'globe']);
  const kit = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/icons.js'), 'utf8');
  for (const id of ['spending', 'computer', 'web']) assert.match(kit, new RegExp('^\\s*' + icon(id) + ':', 'm'));
  // the ids are the ones the add-ons declare
  const ids = ['usage', 'monitor', 'browse'].map(a => /\[rule_area\]\s*id = "([^"]+)"/.exec(fs.readFileSync(path.join(__dirname, `../../${a}/src/orch_${a}/orch-addon.toml`), 'utf8'))[1]);
  assert.deepEqual(ids, ['spending', 'computer', 'web']);
});

test('ORCH-5903: with only rows of what the rules did, the switch is there and shows them', async () => {
  const c = page(many(3));
  await c.rulesLoad();
  let p = c.rulesPage();
  assert.match(text(p), /No changes yet/, 'no person or helper changed a rule');
  assert.equal(byKey(p, 'rules-did').length, 1);
  c.rlUi.did = true;
  p = c.rulesPage();
  assert.doesNotMatch(text(p), /No changes yet/);
  assert.equal(c.whats().length, 3);
  const none = page([]);
  await none.rulesLoad();
  assert.equal(byKey(none.rulesPage(), 'rules-did').length, 0, 'nothing at all: nothing to filter');
});

test('ORCH-5904: the first look shows the answer the dashboard kept, and reads a fresh one at once', async () => {
  const c = page([change('Away mode: on', 60)]), asked = c.fetch, tick = () => new Promise(done => setImmediate(done));
  let down = false;
  c.fetch = async url => {
    if (url.includes('kept=1')) { const r = await asked(url), d = await r.json(); return {ok:true, json:async () => ({...d, kept:true})}; }
    if (down) throw new TypeError('Failed to fetch');
    return asked(url);
  };
  await c.rulesLoad(); await tick();
  assert.deepEqual(c.asked, ['/api/rules?kept=1', '/api/rules']);
  assert.equal(c.rlUi.data.kept, undefined);
  // the fresh read fails: the page says so, it never leaves the older answer standing as today's
  down = true; c.rlUi.data = null;
  await c.rulesLoad(); await tick();
  assert.equal(byKey(c.rulesPage(), 'rules-row').length, 0);
  assert.equal(c.rlUi.failed, true);
});

test('ORCH-4802: nothing changed yet: one card with every area and one "No changes yet", no banner and no empty box', () => {
  const c = {h, clean:String, iconEl:() => null, fragment:(...k) => h('fragment', {}, k), heading:(t, s) => h('header', {}, t, ' ', s),
    snapshot:false, route:() => ({kind:'rules'}), render(){}, now:() => new Date('2026-12-22T12:00:00Z'), parse:v => v ? new Date(v) : null,
    date:String, tickets:() => [], RULES_PAGE_NAME:'Rules', document:{addEventListener(){}}, window:{}, fetch:async () => { throw new Error('no fetch'); }};
  vm.createContext(c);
  vm.runInContext(src + '\nthis.rlUi = rlUi;', c);
  c.rlUi.data = {started:'2026-12-01T10:00:00Z', week_start:'2026-12-21T00:00:00Z', changes:[], areas:[
    {id:'ask', label:'When helpers must ask', now:'Helpers ask first.', page:'#settings/rules', page_label:'Change in Settings'},
    {id:'browse', label:'Web pages helpers may read', now:'None.', page:'#addon/browse', page_label:'Change on Browse page'}]};
  c.rlUi.at = Date.now();
  const p = c.rulesPage(), said = text(p);
  assert.match(said, /^Rules What helpers may do here, and who changed itWhat helpers may do hereNo changes yetWhen helpers must askHelpers ask first\.Change in Settings →/);
  assert.equal(said.split('No changes yet').length, 2);
  assert.doesNotMatch(said, /Nothing has changed|recorded|areas?\b.*this week/);
  assert.equal(byKey(p, 'rules-strip').length, 0);
});
