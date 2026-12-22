'use strict';
// ORCH-5010: six bugs in the dashboard's browser code, found by reading. One test each; each failed before its fix.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const web = path.join(__dirname, '../src/orch_dashboard/web');
const H = require(path.join(web, 'helpers.js'));
const F = require(path.join(web, 'pages/results-feed.js'));
const E = require(path.join(web, 'pages/live-end.js'));

test('a change that takes out a "-- comment" line still counts every line of the file', () => {
  // the removed SQL comment reads "--- the old index" in the diff: a line of the change, not the name of a file
  const diff = ['diff --git a/db/schema.sql b/db/schema.sql', '--- a/db/schema.sql', '+++ b/db/schema.sql', '@@ -1,3 +1,3 @@',
    ' create table t (id int);', '--- the old index', '-create index a on t (id);', '+create index b on t (id);', '+-- the new index', ''].join('\n');
  assert.deepEqual(F.resultsDiffFiles(diff), [['db/schema.sql', 2, 2]]);
  // an added "++ x" line is a line too, and the next file of the same change still starts at its own header
  const two = ['diff --git a/a.txt b/a.txt', '--- a/a.txt', '+++ b/a.txt', '@@ -1 +1,2 @@', ' one', '+++ two',
    'diff --git a/b.txt b/b.txt', '--- a/b.txt', '+++ b/b.txt', '@@ -1,2 +1 @@', '--- gone', ' kept', ''].join('\n');
  assert.deepEqual(F.resultsDiffFiles(two), [['a.txt', 1, 0], ['b.txt', 0, 1]]);
  // a change without "diff --git" lines (a plain unified diff) reads as before
  const plain = '--- a/x.md\n+++ b/x.md\n@@ -1 +1 @@\n-a\n+b\n--- a/y.md\n+++ b/y.md\n@@ -0,0 +1 @@\n+c\n';
  assert.deepEqual(F.resultsDiffFiles(plain), [['x.md', 1, 1], ['y.md', 1, 0]]);
});

test('a file named login on the helper\'s screen is not a changed login', () => {
  for (const line of ['Read workspace-addons/dashboard/src/orch_dashboard/web/login.js', 'Edited app/login/page.tsx', 'GET https://example.com/login 200', '● Update(src/login-form.js)']) {
    assert.equal(E.liveEndLogin([line]), false, line);
  }
  const m = E.liveEndModel({id:'t_abc123', kind:'', status:'working', word:'Working', lines:['Read web/login.js']});
  assert.deepEqual([m.busy, m.hung, m.login, m.stuck], [true, false, false, false], 'the helper works: Stop stays, no "Its login changed" line');
  // the tool's own words still count
  for (const line of ['  ⎿ API Error: 401 · Please run /login', 'Please run /login.', 'Run /login to sign in again', '/login', 'Your login has expired']) {
    assert.equal(E.liveEndLogin([line]), true, line);
  }
});

test('a repeat every minute reads "Every minute"; a time that does not exist stays as written', () => {
  assert.equal(H.cronHuman('*/1 * * * *'), 'Every minute');
  assert.equal(H.cronHuman('*/5 * * * *'), 'Every 5 minutes');
  assert.equal(H.ongoingLine({status:'active', repeat:{cron:'*/1 * * * *'}}), 'Every minute');
  assert.equal(H.cronHuman('99 99 * * *'), '99 99 * * *', 'never "Every day at 99:99"');
  assert.equal(H.cronHuman('0 24 * * *'), '0 24 * * *');
  assert.equal(H.cronHuman('75 * * * *'), '75 * * * *', 'never "Every hour at :75"');
  assert.equal(H.cronHuman('0 9 32 * *'), '0 9 32 * *');
  assert.equal(H.cronHuman('30 7 * * *'), 'Every day at 07:30');
  assert.equal(H.cronHuman('0 9 31 * *'), 'Every month on day 31 at 09:00');
});

test('linking a task to Done when after the ticket was finished does not move its finish time', () => {
  const t = {id:'a', status:'done', done_at:'2026-11-13T08:00:00Z', updated_at:'2026-11-13T08:05:00Z', history:[
    {at:'2026-11-13T08:00:00Z', text:'Status review -> done'}, {at:'2026-11-13T08:05:00Z', text:'Linked c2 to Done when'}]};
  assert.equal(H.doneAt(t), '2026-11-13T08:00:00Z');
  assert.equal(H.doneAt({id:'b', done_at:'2026-11-12T07:00:00Z', history:[{at:'2026-11-13T08:05:00Z', text:'Linked c1 to Done when'}]}), '2026-11-12T07:00:00Z');
  assert.equal(H.doneAt({history:[{at:'x', text:'Lea moved it to Done'}]}), 'x', 'a move to Done still counts');
});

test('almost a day reads "1 day", never "24 h"', () => {
  const now = Date.parse('2026-12-20T12:00:00Z'), ago = min => new Date(now - min * 60000).toISOString();
  assert.equal(H.ago(ago(23 * 60 + 40), now), '1 day ago');
  assert.equal(H.ago(ago(23 * 60 + 20), now), '23 h ago');
  assert.equal(H.ageWords((23 * 60 + 45) * 60), '1 day');
  assert.equal(H.ageWords(1107 * 60), '18 h');
  assert.equal(H.ago(ago(36 * 60), now), '2 days ago');
  assert.match(H.agentLine({id:'t', sessions:[{agent:'x', last_used:ago(23 * 60 + 50)}]}, null, now, null, {}).status, /^last worked 1 day ago$/);
});

// The person block with a fake page, as tests/people_switch.test.js does.
function people(answer) {
  const mk = tag => ({tag, children:[], attrs:{}, className:'', hidden:false, textContent:'', dataset:{},
    append(...n) { this.children.push(...n.flat()); }, replaceChildren() { this.children = []; }, setAttribute(k, v) { this.attrs[k] = v; },
    querySelector() { return null; }, addEventListener(n, f) { (this.on = this.on || {})[n] = f; }, focus() {}});
  const root = mk('div'), said = [];
  const doc = {getElementById: id => id === 'side-person' ? root : null, createElement: mk, addEventListener() {}};
  const win = {listeners:{}, addEventListener(n, f) { this.listeners[n] = f; }, orchAct: async () => answer, orch:{toast: t => said.push(t)}};
  class Form { constructor(form) { this.form = form; } get() { return this.form.typed; } }
  vm.runInNewContext(fs.readFileSync(path.join(web, 'people.js'), 'utf8'), {fetch: async () => ({ok:false}), document:doc, window:win, FormData:Form, JSON});
  const find = (n, f) => typeof n === 'string' ? [] : [...(f(n) ? [n] : []), ...(n.children || []).flatMap(k => find(k, f))];
  return {root, said, find, state: p => win.listeners['orch:state']({detail:{people:p}}),
    click: sel => root.on.click({target:{closest: s => s === sel ? {dataset:{}} : null}}),
    submit: typed => root.on.submit({preventDefault() {}, target:{typed}})};
}

test('a refused Add person keeps the name that was typed', async () => {
  const c = people({ok:false, text:'Anna is already here.'});
  c.state({me:'Anna', people:['Anna']});
  c.click('[data-person-add]');
  const field = () => c.find(c.root, n => n.tag === 'input')[0];
  assert.ok(field(), 'the name field shows');
  assert.ok(!field().value, 'empty at first');
  c.submit('Anna');
  assert.equal(field().value, 'Anna', 'while it is saved');
  await new Promise(r => setTimeout(r, 10));
  assert.deepEqual(c.said, ['Anna is already here.']);
  assert.equal(field().value, 'Anna', 'after the refusal: the person corrects the name, not types it again');
  // Add person again after a saved name starts empty
  const ok = people({ok:true});
  ok.state({me:'Anna', people:['Anna']});
  ok.click('[data-person-add]');
  ok.submit('Ben');
  await new Promise(r => setTimeout(r, 10));
  assert.equal(ok.find(ok.root, n => n.tag === 'input').length, 0, 'saved: the field is gone');
  ok.click('[data-person-add]');
  assert.ok(!ok.find(ok.root, n => n.tag === 'input')[0].value);
});
