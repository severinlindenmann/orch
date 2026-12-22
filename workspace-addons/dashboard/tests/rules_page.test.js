'use strict';
// ORCH-4802 (uxcore-11): with nothing changed yet the Rules page is one card, what helpers may do here, and says
// "No changes yet" once.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/rules.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const all = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(all)] : [];

test('nothing changed yet: one card with every area and one "No changes yet", no banner and no empty box', () => {
  const c = {h, clean:String, iconEl:() => null, fragment:(...k) => h('fragment', {}, k), heading:(t, s) => h('header', {}, t, ' ', s),
    snapshot:false, route:() => ({kind:'rules'}), render(){}, now:() => new Date('2026-12-22T12:00:00Z'), parse:v => v ? new Date(v) : null,
    date:String, tickets:() => [], RULES_PAGE_NAME:'Rules', document:{addEventListener(){}}, window:{}, fetch:async () => { throw new Error('no fetch'); }};
  vm.createContext(c);
  vm.runInContext(src + '\nthis.rlUi = rlUi;', c);
  c.rlUi.data = {started:'2026-12-01T10:00:00Z', week_start:'2026-12-21T00:00:00Z', changes:[], areas:[
    {id:'ask', label:'When helpers must ask', now:'Helpers ask first.', page:'#settings/rules', page_label:'Change in Settings'},
    {id:'browse', label:'Web pages helpers may read', now:'None.', page:'#addon/browse', page_label:'Change on Browse page'}]};
  c.rlUi.at = Date.now();
  const page = c.rulesPage(), said = text(page);
  assert.match(said, /^Rules What helpers may do here, and who changed itWhat helpers may do hereNo changes yetWhen helpers must askHelpers ask first\.Change in Settings →/);
  assert.equal(said.split('No changes yet').length, 2);
  assert.doesNotMatch(said, /Nothing has changed|recorded|areas?\b.*this week/);
  assert.equal(all(page).filter(n => n.attrs?.['data-key'] === 'rules-strip').length, 0);
});
