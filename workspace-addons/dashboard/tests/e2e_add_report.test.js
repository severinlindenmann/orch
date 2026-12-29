// ORCH-6466: the Marketplace walk (e2e/mkt_dash.cjs) says which add did not finish and what the page showed.
const test = require('node:test');
const assert = require('node:assert');
const {addReport} = require('../../../e2e/add_report.cjs');

// a page as addReport sees it: texts by selector (no waiting), the run's answer and the address
const page = (texts, job) => ({
  locator: css => ({allInnerTexts: async () => texts[css.split(/[:[,]/)[0] || css] || []}),
  evaluate: async () => { if (job instanceof Error) throw job; return job; },
  url: () => 'http://127.0.0.1:1/#settings',
});

test('a closed add window: the add-on, the page and the run are named', async () => {
  const r = await addReport(page({'.banner': ['1 add-on is on'], body: ['Settings']}, {state: 'finished'}), 'browse', 1);
  assert.equal(r.line, 'browse: the add did not finish. Window closed, 1 reload(s). Run: finished. Page: 1 add-on is on');
  assert.match(r.full, /add window: closed/);
});

test('an open add window: its own words are what the page showed', async () => {
  const r = await addReport(page({dialog: ['Browse could not be added'], body: ['x']},
    {state: 'failed', failed: 'browse', reason: 'download refused'}), 'browse', 0);
  assert.match(r.line, /Window open.*Run: failed browse download refused\. Page: Browse could not be added/);
});

test('long words stay within the reason line, and a server that does not answer is said', async () => {
  const long = 'word '.repeat(400);
  const r = await addReport(page({body: [long]}, new Error(long)), 'pull-requests', 12);
  // e2e/main.py cuts at 300; "browser half mkt_dash.cjs failed: " takes 34 of them
  assert.ok(r.line.length <= 266, String(r.line.length));
  assert.match(r.line, /^pull-requests: .*Run: not readable/);
});
