// The web app's screen rules against the shared cases (contracts/vectors/web-app-rules-v1.json). Run: node --test
// relay/web/app/rules.test.js (relay/tests/browser-page/run.sh runs it in CI).
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const R = require('./rules.js');
const V = require(path.join(__dirname, '../../../contracts/vectors/web-app-rules-v1.json'));

for (const c of V.cases) {
  test(`${c.fn}: ${c.why}`, () => {
    assert.strictEqual(typeof R[c.fn], 'function', 'rules.js has ' + c.fn);
    assert.deepStrictEqual(R[c.fn](...c.args), c.want);
  });
}

// Follow-up to ORCH-4141: a message sent over the relay is also a chat line of the ticket, with the same id
test('newChatLines: a message the page shows already is not added a second time', () => {
  const shown = [{ id: 'm_aaaaaaaaaaaaaaaa', k: 'me', text: 'Use the blue one' }, { id: 'm_bbbbbbbbbbbbbbbb', k: 'helper', text: 'Done, it is blue' }];
  const tail = [
    { chat: true, role: 'person', id: 'm_aaaaaaaaaaaaaaaa', text: 'Use the blue one' },
    { chat: true, role: 'agent', id: 'm_bbbbbbbbbbbbbbbb', text: 'Done, it is blue' },
    { chat: true, role: 'person', id: 'm_cccccccccccccccc', text: 'Use the blue one' }, // written on the computer: a message of its own
    { chat: true, role: 'person', text: 'Use the blue one' }, // an old line without an id
    { chat: true, role: 'agent', text: 'Use the blue one' }, // the same words from the other side
    { role: 'agent', text: 'Moved to Review' }, // no chat line
  ];
  assert.deepStrictEqual(R.newChatLines(tail, shown), [tail[2], tail[4]]);
  assert.deepStrictEqual(R.newChatLines(undefined, shown), []);
});

test('the ticket page asks newChatLines before it adds the chat lines', () => {
  const src = require('node:fs').readFileSync(path.join(__dirname, 'screens.js'), 'utf8');
  const from = src.indexOf('  function ticketPane('), body = src.slice(from, src.indexOf('\n  function ', from + 10));
  const V0 = { answeredQ: {}, answered: {} }, D0 = { questions: [] }, w = { id: 'ws_a', name: 'Print desk' };
  const said = [{ id: 'm_aaaaaaaaaaaaaaaa', k: 'me', at: '2026-12-24T08:00:00Z', text: 'Use the blue one' }];
  const deps = { V: V0, D: D0, R, status: () => 'working', isReviewQ: () => false, isCard: () => false, cardOpen: () => false, v2Of: () => [], lines: () => said,
    linesHtml: (l) => l.map((x) => '[' + x.text + ']').join(''), esc: String, ic: () => '', badge: () => '', teamStrip: () => '', composerHtml: () => '' };
  const ticketPane = new Function(...Object.keys(deps), body + '\n  return ticketPane;')(...Object.values(deps));
  const html = ticketPane({ ws: 'ws_a', ticket: 't_1', title: 'Quote', view: { history_tail: [{ chat: true, role: 'person', id: said[0].id, at: said[0].at, text: said[0].text }] } }, w);
  assert.strictEqual(html.split('[Use the blue one]').length - 1, 1);
});

// ORCH-4249: Your workspaces (placeRows)
test('placeRows: state, needs, local link, pins and the summary line', () => {
  const pins = [{ kind: 'app', title: 'Bookings', url: 'https://pub.example/a/x' }, { kind: 'evil', title: 'x', url: 'javascript:alert(1)' }];
  const places = [
    { id: 'ws_a', name: 'Fernscout', dashboard_url: 'https://fern.example.com', online: true, local_port: 64381, pins },
    { id: 'ws_b', name: 'ORCH\nDevelopment', dashboard_url: 'https://orch.example.com', online: true, local_port: 80 },
    { id: 'ws_c', name: 'Personal', dashboard_url: 'https://p.example.com', online: false, local_port: 64000, last_seen: '2026-12-16T09:12:00Z' },
    { id: 'ws_d', name: 'Publish site', dashboard_url: null, online: true },
    { id: 'ws_e', name: 'Bad address', dashboard_url: 'http://plain.example.com', online: true },
    { id: 5, name: 'no id' },
  ];
  const needs = { ws_a: 7, ws_b: 3, ws_d: 0 };
  const { rows, summary } = R.placeRows(places, (id) => (id in needs ? needs[id] : null));
  assert.deepStrictEqual(rows.map((r) => [r.id, r.state, r.needs]), [
    ['ws_a', 'open', 7], ['ws_b', 'open', 3], ['ws_c', 'offline', null], ['ws_d', 'noaddress', 0], ['ws_e', 'noaddress', null],
  ]);
  assert.strictEqual(rows[0].local, 'http://127.0.0.1:64381/');
  assert.strictEqual(rows[1].local, null, 'a port under 1024 is not taken');
  assert.strictEqual(rows[2].local, null, 'offline: no local link');
  assert.strictEqual(rows[1].name, 'ORCH Development');
  assert.deepStrictEqual(rows[0].tiles.map((t) => t.title), ['Bookings']);
  assert.strictEqual(summary, '10 things need you in 2 workspaces.');
  assert.strictEqual(R.placeRows([{ id: 'x', name: 'X', dashboard_url: 'https://x.example', online: true }], () => 1).summary, '1 thing needs you in 1 workspace.');
  assert.strictEqual(R.placeRows([], () => 0).summary, '');
  assert.deepStrictEqual(R.placeRows(null).rows, []);
  // ORCH-4525: hidden ones are marked and still counted; an older relay says nothing = shown
  const h = R.placeRows([{ id: 'x', name: 'X', dashboard_url: 'https://x.example', online: true, hidden: true }, { id: 'y', name: 'Y' }], (id) => (id === 'x' ? 2 : null));
  assert.deepStrictEqual(h.rows.map((r) => r.hidden), [true, false]);
  assert.strictEqual(h.summary, '2 things need you in 1 workspace.');
});

// ORCH-4941: links in chat (linkParts)
test('linkParts: only https becomes a link, without the sentence around it', () => {
  const links = (s) => R.linkParts(s).filter((p) => p.href).map((p) => p.href);
  assert.deepStrictEqual(links('Online at https://example.com/offers/meier-2027.pdf - please check.'), ['https://example.com/offers/meier-2027.pdf']);
  assert.deepStrictEqual(links('See (https://example.com/a_(b)), then https://example.com/?q=1&x=2.'), ['https://example.com/a_(b)', 'https://example.com/?q=1&x=2']);
  for (const no of ['http://example.com', 'javascript:alert(1)', 'data:text/html,x', 'ftp://example.com', 'www.example.com', 'mail@example.com', 'https://', 'git+https://example.com', 'https://example.com@other.example/x']) assert.deepStrictEqual(links(no), [], no);
  assert.strictEqual(R.linkParts('a https://x.example "q" <b>').map((p) => p.text).join(''), 'a https://x.example "q" <b>');
  assert.deepStrictEqual(links('<https://x.example> "https://y.example"'), ['https://x.example', 'https://y.example']);
});
// ORCH-4998: a long run of closing brackets after an address is cut in one pass (it took 18 s at 64 KiB before).
test('linkParts: a 64 KiB run of closing brackets does not freeze the page', () => {
  for (const tail of [')'.repeat(65536), ')]}'.repeat(21845), '.)'.repeat(32768), '(' + ')'.repeat(65535)]) {
    const t0 = process.hrtime.bigint();
    const parts = R.linkParts('see https://x.ch/' + tail);
    const ms = Number(process.hrtime.bigint() - t0) / 1e6;
    assert.ok(ms < 500, `took ${Math.round(ms)} ms for ${tail.slice(0, 4)}...`);
    assert.strictEqual(parts.map((p) => p.text).join(''), 'see https://x.ch/' + tail);
    assert.deepStrictEqual(parts.filter((p) => p.href).map((p) => p.href), [tail[0] === '(' ? 'https://x.ch/()' : 'https://x.ch/']);
  }
});
