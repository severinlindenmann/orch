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

// ORCH-FOUND: found by reading. A group's member list comes from another workspace: it is data, never trusted.
test('groupsOf: a group whose member list holds something that is no member is dropped, the other groups stay', () => {
  const ws = { ws_a: 'Fernscout', ws_b: 'Personal' };
  const msg = (id, host, members) => ({ message: { id, from: host, to: 'phones', ticket: 't_' + id, created_at: '2026-12-20T10:00:00Z',
    body: { text: 'hello', group: { id: 'grp_t_' + id, host, seq: 1, title: 'Plan', members } } } });
  const good = msg('m1', 'ws_a', [{ ws: 'ws_a', name: 'Fernscout' }, { ws: 'ws_b', name: 'Personal' }]);
  for (const junk of [null, 'ws_b', 7, {}, { ws: 5 }]) {
    const bad = msg('m2', 'ws_b', [{ ws: 'ws_b', name: 'Personal' }, junk]);
    let groups;
    assert.doesNotThrow(() => { groups = R.groupsOf([good, bad], ws, 'ph_me'); }, 'the list is still drawn: ' + JSON.stringify(junk));
    assert.strictEqual(R.groupDrop(bad, ws), 'limit', 'refused: ' + JSON.stringify(junk));
    assert.deepStrictEqual(groups.map((g) => g.key), ['ws_a/grp_t_m1']);
  }
});

// ORCH-FOUND: a name that starts with an emoji or another character outside the basic plane keeps it whole.
test('initials: a first character that takes two code units is not cut in half', () => {
  assert.strictEqual(R.initials('🚀 Rocket'), '🚀R');
  assert.strictEqual(R.initials('𝒪rch'), '𝒪');
  assert.strictEqual(R.initials('orch development'), 'OD');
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

// ORCH-6781: a person without a workspace reads why, not that the web app is off
test('noWorkspace: nothing given yet, or given and the web app is off there', () => {
  assert.strictEqual(R.noWorkspace([]).title, 'No workspace yet');
  assert.strictEqual(R.noWorkspace([]).text, 'Your relay admin gives you the workspaces you may open.');
  // a workspace is given (also one hidden here), or the relay did not say: as before
  for (const places of [[{ id: 'ws_a' }], [{ id: 'ws_a', hidden: true }], null, undefined]) assert.strictEqual(R.noWorkspace(places).title, 'No workspace is open for the web app yet');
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
// ORCH-5778: one message of each kind of address a helper sends, the same cases as the sender's test and the iPhone app.
// Only https addresses are links here; an address that was cut ("…" at its end) opens nowhere and stays plain words.
for (const c of require(path.join(__dirname, '../../../contracts/vectors/message-links-v1.json')).cases) {
  test(`message links: ${c.name}`, () => {
    const parts = R.linkParts(c.text);
    assert.deepStrictEqual(parts.filter((p) => p.href).map((p) => p.href), c.links.filter((l) => l.startsWith('https:')));
    assert.strictEqual(parts.map((p) => p.text).join(''), c.text, 'no word is lost');
  });
}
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

test('a text the workspace did not accept is marked, a normal reply is not (ORCH-6737)', () => {
  const ids = R.refusedIds([
    { reply_to: 'm_a', text: 'The workspace did not accept it: this browser is not tied to a person yet.' },
    { reply_to: 'm_b', text: 'Got it' },
    { text: 'The workspace did not accept it' },
  ]);
  assert.deepEqual([...ids], ['m_a']);
});

// ORCH-5400: the button that puts something live has one name, as on the Review page (review.js liveWord)
test('reviewButtons: Merge, and a plain yes on a link card, say Put it live', () => {
  const yes = (c) => R.reviewButtons(c)[0].label;
  assert.strictEqual(yes({ kind: 'link', ok_label: 'Merge' }), 'Put it live');
  assert.strictEqual(yes({ kind: 'draft', ok_label: 'Merge' }), 'Put it live');
  assert.strictEqual(yes({ kind: 'link' }), 'Put it live');
  assert.strictEqual(yes({ kind: 'link', ok_label: 'Send it' }), 'Send it');
  assert.strictEqual(yes({ kind: 'draft', ok_label: 'Publish' }), 'Publish');
});
// ORCH-5399, ORCH-5459: the host's copies of a person's texts
test('groupsOf: my devices are me, another person is not, a second copy is left out', () => {
  const host = 'ws_aaaaaaaaaa', group = { id: 'grp_t_abc123', host, title: 'Launch', members: [{ ws: host, name: 'Alpha' }] };
  const copy = (id, seq, origin) => ({ message: { id, from: host, to: 'phones', ticket: 't_abc123', created_at: '2026-12-15T10:0' + seq + ':00Z', body: { text: 'Text ' + seq, by: 'you', group: { ...group, seq }, origin } } });
  const items = [copy('m1', 1, { id: 'o1', from: 'ph_browser' }), copy('m2', 2, { id: 'o2', from: 'ph_myphone' }), copy('m3', 3, { id: 'o3', from: 'ph_ben' }), copy('m4', 4, { id: 'o1', from: 'ph_browser' })];
  const lines = R.groupsOf(items, { [host]: 'Alpha' }, ['ph_browser', 'ph_myphone'])[0].lines;
  assert.deepStrictEqual(lines.map((l) => [l.sender, l.origin]), [['you', 'o1'], ['you', 'o2'], ['other', 'o3']]);
});

// ORCH-6583: every member gets the file, and an app shows it with the words it came with
test('groupsOf: a file stands in the bubble of its words, a file without words is one bubble', () => {
  const host = 'ws_aaaaaaaaaa', group = { id: 'grp_t_abc123', host, title: 'Launch', members: [{ ws: host, name: 'Alpha' }] };
  const item = (seq, body) => ({ message: { id: 'm' + seq, from: host, to: 'phones', ticket: 't_abc123', created_at: '2026-12-28T10:0' + seq + ':00Z', body: { by: 'you', group: { ...group, seq }, ...body } } });
  const file = (seq, text, name) => item(seq, { text: name, echo_of: text, origin: { id: 'f' + seq, from: 'ph_ben' }, shared_files: ['b_' + seq], update: { kind: 'note' }, ticket_view: { attachments: [{ blob_id: 'b_' + seq, name, size: 9 }] } });
  const items = [file(3, 'o1', 'b.pdf'), item(1, { text: 'Two bills', origin: { id: 'o1', from: 'ph_ben' } }), file(2, 'o1', 'a.pdf'), file(4, 'o4', 'alone.pdf')];
  const lines = R.groupsOf(items, { [host]: 'Alpha' }, ['ph_me'])[0].lines;
  assert.deepStrictEqual(lines.map((l) => [l.origin, l.text, l.files.map((f) => f.name)]), [['o1', 'Two bills', ['a.pdf', 'b.pdf']], ['o4', '', ['alone.pdf']]]);
});

// ORCH-6736: since the one feed a group's lines come as orch.msg/2 to `person`, and no group showed
test('groupItems: the group from the one feed, its file, the reply to it, and next to lines of the old form', () => {
  const host = 'ws_aaaaaaaaaa', bank = 'ws_bbbbbbbbbb', group = { id: 'grp_t_abc123', host, title: 'Launch', members: [{ ws: host, name: 'Alpha' }, { ws: bank, name: 'Bank' }] };
  const row = (seq, m, body) => ({ schema: 'orch.msg/2', id: 'm' + seq, kind: 'message', subtype: 'note', from: host, to: 'person', ticket: { id: 't_abc123', owner: host }, created_at: '2026-12-30T10:0' + seq + ':00Z', ...m, ...(body ? { body: { group: { ...group, seq }, by: host, ...body } } : {}) });
  const long = 'a'.repeat(300);
  const rows = [
    row(1, { summary: 'Hello', details: 'all of you' }, {}), row(2, { summary: 'a'.repeat(199) + '…', details: long }, { by: bank, origin: { id: 'o1', from: bank } }),
    row(3, { summary: 'The offer' }, { by: bank, update: { kind: 'note' }, shared_files: ['b_1'], ticket_view: { attachments: [{ blob_id: 'b_1', name: 'offer.pdf', size: 9 }, { blob_id: 'b_2', name: 'private.pdf' }] } }),
    row(4, { summary: 'No group' }), row(5, { kind: 'state', subtype: 'item' }, {}), row(6, { summary: 'from another workspace', from: bank }, {}),
  ];
  const [g, ...none] = R.groupsOf(R.groupItems(rows), { [host]: 'Alpha' }, ['ph_me']);
  assert.strictEqual(none.length, 0);
  assert.deepStrictEqual(g.lines.map((l) => [l.id, l.sender, l.text]), [['m1', 'host:' + host, 'Hello\nall of you'], ['m2', 'member:' + bank, long], ['m3', 'member:' + bank, 'The offer']]);
  assert.deepStrictEqual(g.lines[2].files.map((f) => f.name), ['offer.pdf']);
  assert.strictEqual(R.groupReplyTo(g), 'm3');
  const old = { message: { id: 'm0', from: host, to: 'phones', ticket: 't_abc123', created_at: '2026-12-01T10:00:00Z', body: { text: 'Before', by: host, group: { ...group, seq: 0 + 1 } } } };
  assert.strictEqual(R.groupsOf([old].concat(R.groupItems(rows)), { [host]: 'Alpha' }, ['ph_me'])[0].lines.length, 4);
});

// ORCH-6756: the same examples the phone app replays, so both read a group's lines alike
test('group-feed-v1.json: who wrote each line, its words, its files, and whether an answer may name it', () => {
  const vec = JSON.parse(require('fs').readFileSync(require('path').join(__dirname, '../../../contracts/vectors/group-feed-v1.json'), 'utf8'));
  for (const c of vec.cases) {
    const [g] = R.groupsOf(R.groupItems([c.item]), vec.workspaces, vec.own_devices);
    if (!c.expect) { assert.strictEqual(g, undefined, c.name); continue; }
    const l = g.lines[0], [kind, ws] = l.sender.split(':');
    assert.deepStrictEqual({ sender: kind === 'member' ? 'member:' + ws : kind, text: l.text, files: (l.files || []).map((f) => f.name), reply: R.groupReplyTo(g) === c.item.id, ...(l.event ? { event: l.event.kind } : {}) }, c.expect, c.name);
    assert.deepStrictEqual(g.names, vec.names, c.name);
  }
  // ORCH-6785: a member's question that names its group is a card of the member, never a line of the group
  for (const c of vec.questions) assert.deepStrictEqual(R.groupItems([c.item]), [], c.name);
});

// ORCH-5924: a tap on the name of a file that is still on the computer
test('askedFile: the page that brings the file, one that says why not, and one that answers an earlier ask', () => {
  const row = { name: 'shot.png', at: '2026-12-25T09:00:00Z', why: 'local' }, had = ['a_1'];
  const shot = { id: 'a_2', name: 'shot.png', at: row.at, blob_id: 'b_1', kind: 'image' };
  assert.deepStrictEqual(R.askedFile({ attachments: [shot] }, row, had), { file: shot });
  assert.strictEqual(R.askedFile({ attachments: [{ ...shot, id: 'a_1' }], away: [row] }, row, had), null, 'another file of that name was there before');
  assert.strictEqual(R.askedFile({ away: [row] }, row, had), null, 'the answer to an earlier ask');
  assert.deepStrictEqual(R.askedFile({ away: [{ ...row, why: 'secret' }] }, row, had), { why: 'secret' });
  assert.strictEqual(R.askedLast({ away: [row] }, row), 'old');
  assert.strictEqual(R.askedLast({ away: [{ ...row, why: 'size' }] }, row), 'size');
  assert.strictEqual(R.askedLast({ away: [] }, row), 'gone');
  for (const w of ['secret', 'size', 'old', 'gone', 'silent', 'unreadable']) assert.ok(R.FILE_WHY[w], w);
});
test('keepFiles: a result page keeps the files of the page the person opened', () => {
  const old = { attachments: [{ id: 'a_1' }, { id: 'a_2' }], away: [{ name: 'x.png', why: 'local' }], files_total: 3 };
  const got = R.keepFiles(old, { title: 'T', attachments: [{ id: 'a_2' }, { id: 'a_3' }] });
  assert.deepStrictEqual(got.attachments.map((a) => a.id), ['a_2', 'a_3', 'a_1']);
  assert.deepStrictEqual([got.away, got.files_total, got.title], [old.away, 3, 'T']);
  const page = { attachments: [], files_total: 0 };
  assert.strictEqual(R.keepFiles(old, page), page, 'a page that names all files replaces them');
});
test('mediaOf: what the browser plays itself', () => {
  assert.deepStrictEqual(['walk.MP4', 'memo.m4a', 'a.mp3', 'a.pdf', 'a.zip', ''].map((n) => (R.mediaOf(n) || [null])[0]), ['video', 'audio', 'audio', null, null, null]);
});

// ORCH-7021: the helper's words while it writes its answer
test('live words: shown after the text they answer, until the answer stands there or nobody renews them', () => {
  const words = new Map(), me = { id: 'm_1', helper: false }, older = { id: 'm_0', helper: true };
  const put = (text, now, reply_to = 'm_1') => R.wordsPut(words, { workspace: 'ws_a', reply_to, text }, now);
  const now = (rows, t) => R.wordsNow(words.get('ws_a'), rows, t);
  assert.strictEqual(now([older, me], 0), null);
  put('Two are open.', 0); put('Two are open.\nFlour first.', 400);
  assert.strictEqual(now([older, me], 500), 'Two are open.\nFlour first.');
  assert.strictEqual(now([older], 500), 'Two are open.\nFlour first.', 'the text itself is not drawn yet');
  assert.strictEqual(now([older, me, { id: 'm_2', reply_to: 'm_1', helper: true }], 500), null, 'its answer');
  assert.strictEqual(now([older, me, { id: 'm_2', helper: true }], 500), null, 'an answer that names no text');
  assert.strictEqual(now([older, me, { id: 'm_2', helper: false }], 500), 'Two are open.\nFlour first.', 'my next text');
  put('', 1000);
  assert.ok(now([older, me], 1000 + R.WORDS_GAP - 1), 'no gap before the answer comes');
  assert.strictEqual(now([older, me], 1000 + R.WORDS_GAP), null);
  put('More.', 5000);
  assert.strictEqual(now([older, me], 5000 + R.WORDS_KEPT), null, 'the workspace went away');
  R.wordsPut(words, { workspace: 'ws_b', reply_to: 'm_9', text: '' }, 0);
  assert.strictEqual(words.has('ws_b'), false);
});
