// ORCH-4020 (owner picked draft C): Report ready shows the report first and the workspace's health check apart,
// sorted by what to do: Needs you (what to do, one button), Nothing to do (harmless, could not check, OK).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const report = fs.readFileSync(path.join(WEB, 'pages/report.js'), 'utf8');

function load(relayLabel) {
  const src = report.slice(report.indexOf('const REPORT_NAMES'), report.indexOf('function reportOpen()'));
  const h = (tag, attrs, ...kids) => ({tag, attrs: attrs || {}, kids: kids.flat().filter(k => k != null && k !== false)});
  const ctx = {
    h, array: v => (Array.isArray(v) ? v : []), clean: v => String(v), capitalise: v => String(v).replace(/^./, c => c.toUpperCase()),
    href: id => '#ticket/' + id, addons: () => (relayLabel ? [{name: 'relay', label: relayLabel}] : []),
  };
  vm.createContext(ctx);
  vm.runInContext(src.replace(/^const /gm, 'var ') + ';this.reportChecks=reportChecks;', ctx);
  return ctx.reportChecks;
}
const text = n => (n == null ? '' : typeof n === 'string' ? n : n.kids.map(text).join(''));
const all = (n, ok, out = []) => {
  if (n && typeof n === 'object') { if (ok(n)) out.push(n); n.kids.forEach(k => all(k, ok, out)); }
  return out;
};
const key = (n, k) => all(n, x => x.attrs['data-key'] === k);

const CASE = [
  {name: 'idle_working_no_question', verdict: 'problem', fact: 'a helper stopped with its ticket Working and nothing asked',
    evidence: ['t_l1bn1z - run r_9ddhxc97 idle for 156 s, ticket Working, no open question']},
  {name: 'relay_refused', verdict: 'problem', fact: 'the relay answers but refused some sends', evidence: ['24 refused']},
  {name: 'relay_unreachable', verdict: 'problem', fact: 'the relay is not taking messages', evidence: ['1 message(s) waiting']},
  {name: 'clock_skew', verdict: 'ok', fact: 'timestamps agree'},
  {name: 'disk_low', verdict: 'ok', fact: '820491 MB free'},
  {name: 'sync_state', verdict: 'cannot_check', fact: 'no sync'},
];

test('the health check stands apart and says it is not about the report', () => {
  const view = load('Contacts')(CASE);
  assert.equal(view.attrs['data-key'], 'report-checks');
  assert.match(text(view), /^Health check of this workspaceNot about your report\. Checked just now\./);
});

test('problems that need the person come first, each with what to do and at most one button', () => {
  const view = load('Contacts')(CASE);
  const needs = key(view, 'report-needs');
  assert.equal(needs.length, 2);
  assert.match(text(view), /Needs you 2/);
  assert.match(text(needs[0]), /^A helper stopped with its ticket Working and nothing asked\.Open the ticket and start the helper again/);
  const open = needs.map(n => key(n, 'report-needs-open'));
  assert.deepEqual(open.map(o => o.length), [1, 1]);
  assert.equal(open[0][0].attrs.href, '#ticket/t_l1bn1z');
  assert.equal(text(open[0][0]), 'Open ticket');
  assert.equal(open[1][0].attrs.href, '#addon/relay');
  assert.equal(text(open[1][0]), 'Open Contacts', 'the button says the page name of the menu');
});

test('harmless problems, what could not be checked and the good news go under Nothing to do', () => {
  const t = text(load('Contacts')(CASE));
  const nothing = t.indexOf('Nothing to do');
  assert.ok(nothing > t.indexOf('Needs you'));
  assert.ok(t.indexOf('The relay turned down some messages. Harmless: the relay works.') > nothing);
  assert.ok(t.indexOf('Couldn’t check: Sync state.') > nothing);
  assert.ok(t.indexOf('OK: Clock, Disk space.') > nothing);
});

test('with no problem it says Nothing needs you; with no checks there is no section', () => {
  const view = load()(CASE.filter(c => c.verdict === 'ok'));
  assert.equal(key(view, 'report-needs').length, 0);
  assert.equal(key(view, 'report-nothing').length, 1);
  assert.doesNotMatch(text(view), /Needs you \d/);
  assert.equal(load()([]), null);
});

test('a ticket problem with no ticket in its evidence asks for a helper, a fact with its own full stop gets no second', () => {
  const view = load()([{name: 'idle_working_no_question', verdict: 'problem', fact: 'a helper stopped.', evidence: ['no id here']},
    {name: 'clock_skew', verdict: 'cannot_check', fact: 'nothing to compare'}]);
  const row = key(view, 'report-needs')[0];
  assert.equal(text(row), 'A helper stopped.Ask a helper to investigate: it reads this report.');
  assert.equal(load()([{name: 'clock_skew', verdict: 'cannot_check'}, {name: 'disk_low', verdict: 'ok'}]).kids.map(text).join('|').includes('No problem found in what could be checked.'), true);
});

test('a problem without its own advice still says what to do and shows no button', () => {
  const view = load()([{name: 'dead_lock_holder', verdict: 'problem', fact: 'a lock is held by a gone process', evidence: []}]);
  const row = key(view, 'report-needs')[0];
  assert.match(text(row), /Ask a helper to investigate: it reads this report\./);
  assert.equal(key(row, 'report-needs-open').length, 0);
});

// ORCH-6531: the good news line said "Addon terminal env" and "Idle working no question"
test('every check of orch diag has a plain name', () => {
  const dir = path.join(__dirname, '../../../workspace/src/orch/diag_checks');
  const names = fs.readdirSync(dir).filter(f => /^[a-z].*\.py$/.test(f)).map(f => f.slice(0, -3));
  assert.ok(names.length > 10);
  const without = names.filter(n => !new RegExp('\\b' + n + ":'").test(report.slice(report.indexOf('const REPORT_NAMES'), report.indexOf('const reportName '))));
  assert.deepEqual(without, []);
});
