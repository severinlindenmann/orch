// Settings > About & updates: Restart dashboard (ORCH-3781). One click asks the server to restart itself, the page
// waits for a NEW run (X-Orch-Boot) and opens again; a refused click or no new run shows the "did not start" state.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const block = src.slice(src.indexOf('// Restart dashboard (ORCH-3781)'), src.indexOf('async function autoUpdateSwitch() {'));
function node(tag, attrs = {}, children = []) {
  // like the page's h(): data-* into dataset, disabled as a property
  const dataset = Object.fromEntries(Object.entries(attrs).filter(([k]) => k.startsWith('data-')).map(([k, v]) => [k.slice(5), v]));
  return {tag, attrs, children:children.flat(Infinity).filter(c => c != null && c !== false), dataset, disabled:attrs.disabled === true};
}
const text = n => n == null ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join(' ').replace(/\s+/g, ' ').trim();
const find = (n, f) => !n || typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...(n.children || []).flatMap(x => find(x, f))];

function context({answer = 202, boots = [], snapshot = false, notOk = false} = {}) {
  const posts = [], reloads = [];
  let quiet = 0;
  const c = vm.createContext({
    state:{dashboard_started:1765350720}, snapshot, h:(tag, attrs, ...kids) => node(tag, attrs || {}, kids),
    settingsText:(tag, attrs, v) => node(tag, attrs || {}, [v]), render() {},
    setTimeout:fn => setImmediate(fn), location:{reload:() => reloads.push(1)},
    window:{UI:{stamp:v => 'stamp:' + v}, orchBoot:() => 'old', orchQuietFor:() => { quiet++; return () => { quiet--; }; },
      DashHelpers:{answerText:(code, body) => body}},
    fetch:async (url, opt) => {
      if (url === '/api/act') { posts.push(JSON.parse(opt.body)); return {status:answer, text:async () => 'The dashboard is already restarting.'}; }
      const b = boots.length ? boots.shift() : 'old';
      if (b === null) throw new Error('refused');
      return {ok:!notOk, status:notOk ? 401 : 200, headers:{get:() => b}};
    },
  });
  vm.runInContext(block, c);
  return {c, posts, reloads, quiet:() => quiet};
}
const press = async c => { const card = c.dashRestartCard(); await find(card, n => n.tag === 'button')[0].onclick(); };

test('shows the running dashboard, its start and one Restart dashboard button', () => {
  const {c} = context();
  const card = c.dashRestartCard(), t = text(card);
  assert.equal(card.attrs['data-key'], 'settings-dashboard-restart');
  assert.match(t, /Dashboard Running since stamp:1765350720000/);
  assert.match(t, /Your helpers keep their work/);
  const b = find(card, n => n.tag === 'button');
  assert.deepEqual(b.map(text), ['Restart dashboard']);
  assert.equal(b[0].dataset.key, 'dashboard-restart');
});

test('a snapshot has no Restart dashboard', () => {
  assert.equal(context({snapshot:true}).c.dashRestartCard(), null);
});

test('click: asks once, waits for a new run, then opens the page again', async () => {
  const {c, posts, reloads, quiet} = context({boots:[null, 'old', 'new']});
  await press(c);
  assert.deepEqual(posts, [{op:'dashboard.restart', args:{}}]);
  assert.equal(reloads.length, 1);
  assert.equal(quiet(), 0);  // the page polls again afterwards
});

test('while it restarts: a spinner, the words, and a disabled button', () => {
  const {c} = context();
  vm.runInContext("dashUi.phase = 'running'", c);
  const card = c.dashRestartCard();
  assert.match(text(card), /Restarting… About 10 seconds\. This page opens again by itself\./);
  const b = find(card, n => n.tag === 'button')[0];
  assert.equal(text(b), 'Restarting…'); assert.equal(b.disabled, true);
});

test('no new run within the wait: did not start again, with Try again', async () => {
  const {c, reloads} = context({boots:Array(60).fill('old')});
  await press(c);
  assert.equal(reloads.length, 0);
  const card = c.dashRestartCard();
  assert.match(text(card), /The dashboard did not start again\. An old copy of it is still running\./);
  assert.match(text(card), /orch dashboard restart/);
  assert.deepEqual(find(card, n => n.tag === 'button').map(text), ['Try again']);
});

test('a refused click says why and does not wait', async () => {
  const {c, reloads} = context({answer:503, boots:['new']});
  await press(c);
  assert.equal(reloads.length, 0);
  assert.match(text(c.dashRestartCard()), /The dashboard is already restarting\./);  // the server's own words
});

test('already restarting (another tab): waits for the new run too', async () => {
  const {c, reloads} = context({answer:409, boots:['old', 'new']});
  await press(c);
  assert.equal(reloads.length, 1);
});

test('a new run that asks for the sign-in first still counts as back', async () => {
  const {c, reloads} = context({boots:['new'], notOk:true});
  await press(c);
  assert.equal(reloads.length, 1);
});
