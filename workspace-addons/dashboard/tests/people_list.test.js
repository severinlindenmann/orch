'use strict';
// ORCH-1161: people of the person list act as human:pr_<id>; history shows their name, old names stay.
const test = require('node:test');
const assert = require('node:assert');
const H = require('../src/orch_dashboard/web/helpers.js');

test('person ids read as the name; old actors keep theirs', () => {
  H.setPersonNames({pr_k3f9q2m1xa: 'Lea', pr_aaaaaaaaaa: 'Max (removed)', bad: 'x'});
  assert.strictEqual(H.historyWho('human:pr_k3f9q2m1xa', null), 'Lea');
  assert.strictEqual(H.historyWho('human:pr_aaaaaaaaaa', null), 'Max (removed)');
  assert.strictEqual(H.personName('human:pr_k3f9q2m1xa', {}), 'Lea');
  assert.strictEqual(H.plainNames('Changed by human:pr_k3f9q2m1xa'), 'Changed by Lea');
  assert.strictEqual(H.historyWho('human:lume', null), 'Lume');  // an old line keeps its old name
  assert.strictEqual(H.historyWho('agent:claude', null), 'Claude');
  H.setPersonNames(null);
  assert.strictEqual(H.historyWho('human:pr_k3f9q2m1xa', null), 'Someone');  // no list here (a shared copy)
});

test('a password or relay sign-in id reads as the current name; an unknown one as Someone (ORCH-3473)', () => {
  H.setPersonNames({'pw.p_1a2b3c4d5e6f': 'Jürg Müller', 'relay.rp_k3f9q2m1xa0b7c5d': 'Anna', 'pw.evil': 'x'});
  assert.strictEqual(H.historyWho('human:pw.p_1a2b3c4d5e6f', null), 'Jürg Müller');
  assert.strictEqual(H.historyWho('human:relay.rp_k3f9q2m1xa0b7c5d', null), 'Anna');
  assert.strictEqual(H.personName('human:relay.rp_k3f9q2m1xa0b7c5d', {}), 'Anna');
  assert.strictEqual(H.plainNames('Answered by human:pw.p_1a2b3c4d5e6f'), 'Answered by Jürg Müller');
  assert.strictEqual(H.listedName('human:pw.evil'), null);  // not an id: never in the list
  assert.strictEqual(H.plainNames('agent:pw.p_1a2b3c4d5e6f'), 'Pw.p_1a2b3c4d5e6f');  // an agent label never reads as a person
  H.setPersonNames({'relay.rp_k3f9q2m1xa0b7c5d': 'Anna Renamed'});
  assert.strictEqual(H.historyWho('human:relay.rp_k3f9q2m1xa0b7c5d', null), 'Anna Renamed');  // a rename shows at once
  assert.strictEqual(H.historyWho('human:pw.p_1a2b3c4d5e6f', null), 'Someone');  // no name here: never the raw id
  assert.strictEqual(H.personName('human:pw.p_1a2b3c4d5e6f', {}), 'Someone');
  assert.strictEqual(H.historyWho('human:Severin Lindenmann', null), 'Severin Lindenmann');  // an old line as written
  H.setPersonNames(null);
});

test('a stamped line reads as the stamped person, a rename shows at once', () => {
  H.setPersonNames({pr_aaaaaaaaaa: 'Sev'});
  const rows = H.historyView([{at: '2026-11-21T10:00:00Z', by: 'human:lume', person: 'pr_aaaaaaaaaa', device: 'machine', text: 'Created'}], [], null);
  assert.strictEqual(rows[0].who, 'Sev');
  const old = H.historyView([{at: '2026-11-21T10:00:00Z', by: 'human:lume', text: 'Created'}], [], null);
  assert.strictEqual(old[0].who, 'Lume');  // an old line without a person keeps its name
  H.setPersonNames({pr_aaaaaaaaaa: 'Severin'});
  assert.strictEqual(H.historyView([{at: '2026-11-21T10:00:00Z', by: 'human:lume', person: 'pr_aaaaaaaaaa', text: 'Created'}], [], null)[0].who, 'Severin');
  H.setPersonNames(null);
});

test('listedName: a person id or a phone line stamp reads as the name; anything else is not listed (ORCH-1164)', () => {
  H.setPersonNames({pr_k3f9q2m1xa: 'Lea'});
  assert.strictEqual(H.listedName('human:pr_k3f9q2m1xa'), 'Lea');  // an answer's answered_by
  assert.strictEqual(H.listedName('pr_k3f9q2m1xa'), 'Lea');  // a line's person stamp
  assert.strictEqual(H.listedName('agent:relay from ph_aaaaaaaaaa'), null);
  assert.strictEqual(H.listedName(undefined), null);
  H.setPersonNames(null);
  assert.strictEqual(H.listedName('pr_k3f9q2m1xa'), null);
});


test('refusal history names devices, keeps newest first and has an empty state', () => {
  const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
  const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
  const start = source.indexOf('function peopleRefusals(');
  const code = source.slice(start, source.indexOf('// Phones and browsers', start));
  const h = (tag, attrs, ...children) => ({tag, attrs, children});
  const ctx = vm.createContext({h, settingsText:h, array:x => Array.isArray(x) ? x : [], window:{UI:{stamp:x => x}}});
  vm.runInContext(code, ctx);
  assert.strictEqual(ctx.peopleRefusals({}), null);
  const result = ctx.peopleRefusals({phones:[{id:'ph_known', name:'Browser'}], refused:[
    {device:'ph_known', why:'Not tied', at:'2026-12-06T10:00:00Z'},
    {device:'ph_unknown', why:'Cut off', at:'2026-12-06T11:00:00Z'},
  ]});
  const text = JSON.stringify(result);
  assert.ok(text.includes('Browser') && text.includes('Unlisted device') && text.includes('try again'));
  assert.ok(text.indexOf('Cut off') < text.indexOf('Not tied'));
  assert.ok(!text.includes('ph_unknown'));
});

test('a login with an umlaut: lines under today\'s and the earlier spelling are the person\'s own (ORCH-5509)', () => {
  H.setPersonNames(null);
  const st = {login: 'jürg', login_before: 'j_rg', me: 'human:Jürg Müller', people: {me: 'Jürg Müller'}};
  for (const by of ['human:jürg', 'human:j_rg']) {
    assert.strictEqual(H.personName(by, st), 'Jürg Müller', by);
    assert.strictEqual(H.isOwnLine(by, st), true, by);
  }
  assert.strictEqual(H.isOwnLine('human:', st), false);
  assert.strictEqual(H.isOwnLine('human:anna', st), false);
  assert.strictEqual(H.personName('human:anna', st), 'anna');
  assert.strictEqual(H.isOwnLine('human:j_rg', {login: 'jürg', me: 'human:jürg'}), false);  // no earlier spelling
});

// ORCH-6531: the name stayed in the field after "Added Max.", and pressing again was refused as a double
test('Add person empties the field once the person is added, and keeps the name when it was refused', async () => {
  const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
  const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
  const start = source.indexOf('async function peopleAction(');
  assert.ok(start > 0);
  const field = {value: ' Max ', focus() {}}, said = [];
  let answer = {ok: false};
  const ctx = {state: {settings: {people_list: {revision: 1, people: []}}}, array: v => v || [], render() {},
    document: {querySelector: q => (q.includes('settings-people-name') ? field : null)}, settingsSend: async () => answer,
    window: {orch: {toast: t => said.push(t)}}, peopleRenaming: null, peopleRemoving: null, peopleCutting: null};
  vm.runInNewContext(source.slice(start, source.indexOf('async function peopleRight(')) + ';this.run = peopleAction;', ctx);
  await ctx.run('people-add', {dataset: {}});
  assert.strictEqual(field.value, ' Max ');
  answer = {ok: true};
  await ctx.run('people-add', {dataset: {}});
  assert.deepStrictEqual(said, ['Added Max.']);
  assert.strictEqual(field.value, '');
});
