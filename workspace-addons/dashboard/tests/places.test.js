// Saved places (places.js, ORCH-1273): the list kept in this browser, what may arrive in a link, removing, duplicates
// and the limits. A crafted link must never plant or change a place by itself.
const test = require('node:test');
const assert = require('node:assert/strict');
const P = require('../src/orch_dashboard/web/places.js');

const NOW = 1_800_000_000_000, DAY = 24 * 3600 * 1000;
const rand = undefined;  // real ids
const memory = () => { const m = new Map(); return {getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v)}; };
const addOk = (list, input, now = NOW) => { const r = P.add(list, input, now, rand); assert.equal(r.ok, true, r.why); return r; };

test('only web addresses are saved, in one form', () => {
  assert.deepEqual(P.address('https://ws-orch.internal.severin.io/#tickets'), {ok: true, url: 'https://ws-orch.internal.severin.io'});
  assert.equal(P.address('http://127.0.0.1:64381/#home').url, 'http://127.0.0.1:64381');
  assert.equal(P.address('relay.example.ch/admin/').url, 'https://relay.example.ch/admin');
  assert.equal(P.address('127.0.0.1:8790').url, 'http://127.0.0.1:8790');
  for (const bad of ['javascript:alert(1)', 'data:text/html,hi', 'ftp://x.example', 'file:///etc/passwd', '', '   ', 'https://user:pw@x.example', 'https://' + 'a'.repeat(400) + '.ch']) {
    const r = P.address(bad);
    assert.equal(r.ok, false, bad);
    assert.ok(r.why && !/undefined/.test(r.why));
  }
});

// ORCH-6531: Chrome does not refuse spaces in the name of a computer, it writes them as %20: "not an address" was saved
test('words with spaces are no web address, also in a browser that writes them as %20', () => {
  const real = globalThis.URL;
  globalThis.URL = class extends real {
    constructor(s) { const spaced = /^https?:\/\/[^/?#]* /.test(s); super(spaced ? 'https://stand-in' : s); if (spaced) this.words = s.replace(/^https?:\/\//, '').replace(/ /g, '%20'); }
    get hostname() { return this.words || super.hostname; }
    get host() { return this.words || super.host; }
  };
  try {
    assert.deepEqual(P.address('not an address'), {ok: false, why: 'This is not a web address.'});
    assert.equal(P.address('https://ws.example.ch/my folder').ok, true);
  } finally { globalThis.URL = real; }
});

test('local addresses are known as local and never passed on', () => {
  for (const u of ['http://127.0.0.1:64381', 'http://localhost:8790', 'http://a.localhost', 'http://127.1.2.3']) assert.equal(P.isLocal(u), true, u);
  for (const u of ['https://ws-orch.internal.severin.io', 'http://10.20.0.14:8790', 'https://127.0.0.1.evil.example']) assert.equal(P.isLocal(u), false, u);
  let list = addOk([], {url: 'http://127.0.0.1:64381', name: 'Notebook'}).list;
  list = addOk(list, {url: 'https://fs.office.example.ch', name: 'Fernscout'}).list;
  const sent = P.unpack(P.pack(list, NOW), NOW);
  assert.deepEqual(sent.map(p => p.name), ['Fernscout']);
});

test('add refuses a duplicate address and keeps names short and clean', () => {
  let r = addOk([], {url: 'https://fs.office.example.ch/', name: '  Fern‮scout  ' + 'x'.repeat(60), kind: 'workspace'});
  assert.equal(r.place.name.length, P.NAME_MAX);
  assert.ok(!r.place.name.includes('‮'));
  const again = P.add(r.list, {url: 'https://fs.office.example.ch#home'}, NOW, rand);
  assert.equal(again.ok, false);
  assert.match(again.why, /already saved/);
  const relay = addOk(r.list, {url: 'https://relay.example.ch/admin', kind: 'relay'});
  assert.equal(relay.place.kind, 'relay');
  assert.equal(relay.place.name, 'relay.example.ch');  // no name typed: the host
  assert.equal(addOk([], {url: 'https://x.example', kind: 'other'}).place.kind, 'workspace');
});

test('at most 50 places', () => {
  let list = [];
  for (let i = 0; i < P.MAX; i++) list = addOk(list, {url: `https://p${i}.example`, name: `P${i}`}).list;
  const r = P.add(list, {url: 'https://one-more.example'}, NOW, rand);
  assert.equal(r.ok, false);
  assert.match(r.why, /up to 50/);
  const big = Array.from({length: 80}, (_, i) => ({id: 'id' + String(i).padStart(8, '0'), url: `https://q${i}.example`, name: 'Q', changed: NOW - i}));
  assert.equal(P.live(P.tidy(big, NOW)).length, P.MAX);
});

test('a removed place stays removed for 90 days and does not come back from another list', () => {
  let r = addOk([], {url: 'https://fs.office.example.ch', name: 'Fernscout'});
  const other = r.list;  // another dashboard still has it
  const mine = P.remove(r.list, r.place.id, NOW + 1000);
  assert.equal(P.live(mine).length, 0);
  const merged = P.arrive(mine, P.unpack(P.pack(other, NOW), NOW), NOW + 2000);
  assert.equal(P.live(merged.list).length, 0);
  assert.equal(merged.fresh.length, 0);
  // the removal reaches the other dashboard
  const there = P.arrive(other, P.unpack(P.pack(mine, NOW + 1000), NOW + 1000), NOW + 3000);
  assert.equal(P.live(there.list).length, 0);
  // after 90 days the mark is gone
  assert.equal(P.tidy(mine, NOW + 91 * DAY).length, 0);
  // undo brings it back
  assert.equal(P.live(P.restore(mine, r.place, NOW + 5000)).length, 1);
});

test('new places from a link wait for the keep question; a link never changes a saved address', () => {
  let mine = addOk([], {url: 'https://fs.office.example.ch', name: 'Fernscout'}).list;
  const id = mine[0].id;
  const crafted = [
    {id, url: 'https://fs.office.example.ch.evil.example', name: 'Fernscout', changed: NOW + 10},  // look-alike on a known id
    {id: 'aaaaaaaaaaaa', url: 'https://pilatus.example.ch', name: 'Pilatus', changed: NOW},
    {id: 'bbbbbbbbbbbb', url: 'javascript:alert(1)', name: 'x', changed: NOW},
    {id: 'cccccccccccc', url: 'http://127.0.0.1:9999', name: 'local', changed: NOW},
    {id: '../../x', url: 'https://bad-id.example', name: 'x', changed: NOW},
  ];
  const packed = Buffer.from(JSON.stringify(crafted)).toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const got = P.arrive(mine, P.unpack(packed, NOW), NOW + 20);
  assert.equal(P.live(got.list).length, 1);
  assert.equal(got.list[0].url, 'https://fs.office.example.ch');
  assert.deepEqual(got.fresh.map(p => p.name), ['Pilatus']);
  mine = P.keep(got.list, got.fresh, NOW + 30);
  assert.deepEqual(P.live(mine).map(p => p.name).sort(), ['Fernscout', 'Pilatus']);
});

test('broken or oversize links give nothing', () => {
  for (const bad of ['', '%%%', 'not base64 !', 'a'.repeat(9000), Buffer.from('{"x":1}').toString('base64'), Buffer.from('[1,2').toString('base64')]) assert.deepEqual(P.unpack(bad, NOW), []);
});

test('one workspace under two addresses is one row; https is never replaced by http', () => {
  const list = P.tidy([
    {id: 'aaaaaaaaaaaa', url: 'https://ws.example.ch', name: 'Orch', wsid: 'ws_1234', changed: NOW, opened: NOW - DAY},
    {id: 'bbbbbbbbbbbb', url: 'http://ws.example.ch', name: 'Orch', wsid: 'ws_1234', changed: NOW, opened: NOW},
  ], NOW);
  assert.equal(P.live(list).length, 1);
  assert.equal(list[0].url, 'https://ws.example.ch');
  const two = P.tidy([
    {id: 'aaaaaaaaaaaa', url: 'https://a.example.ch', name: 'Orch', wsid: 'ws_1234', changed: NOW, opened: NOW - DAY},
    {id: 'bbbbbbbbbbbb', url: 'https://b.example.ch', name: 'Orch', wsid: 'ws_1234', changed: NOW, opened: NOW},
  ], NOW);
  assert.deepEqual(P.live(two).map(p => p.url), ['https://b.example.ch']);  // the one that last worked
});

test('a page describes itself: name, colour and workspace id update its row', () => {
  let r = addOk([], {url: 'https://fs.office.example.ch', name: 'typed name'});
  const list = P.describe(r.list, 'https://fs.office.example.ch/#home', {wsid: 'ws_fern', name: 'Fernscout', color: 'teal', icon: 'mountain'}, NOW + 5);
  assert.equal(list[0].name, 'Fernscout');
  assert.equal(list[0].color, 'teal');
  assert.equal(list[0].wsid, 'ws_fern');
  assert.equal(list[0].visited, true);
  assert.equal(list[0].opened, NOW + 5);
  const bad = P.describe(list, 'https://fs.office.example.ch', {name: '', color: 'url(javascript:x)', icon: '<svg>'}, NOW + 6);
  assert.equal(bad[0].name, 'Fernscout');
  assert.equal(bad[0].color, 'teal');
  assert.equal(bad[0].icon, undefined);
});

test('the list leaves the address bar on arrival', () => {
  assert.deepEqual(P.takeFromHash('#home&places=abc_-1'), {hash: '#home', packed: 'abc_-1'});
  assert.deepEqual(P.takeFromHash('#places=abc'), {hash: '', packed: 'abc'});
  assert.deepEqual(P.takeFromHash('#tickets?view=board&places=abc'), {hash: '#tickets?view=board', packed: 'abc'});
  assert.deepEqual(P.takeFromHash('#tickets'), {hash: '#tickets', packed: ''});
});

test('relay and publish places never get the list; a dashboard does', () => {
  let list = addOk([], {url: 'https://fs.office.example.ch', name: 'Fernscout'}).list;
  const relay = addOk(list, {url: 'https://relay.example.ch/admin', kind: 'relay'});
  list = relay.list;
  assert.equal(P.openUrl(relay.place, list, NOW), 'https://relay.example.ch/admin');
  const ws = list.find(p => p.name === 'Fernscout');
  assert.match(P.openUrl(ws, list, NOW), /^https:\/\/fs\.office\.example\.ch\/#home&places=[A-Za-z0-9_-]+$/);
  assert.match(P.shareUrl('https://ws-orch.internal.severin.io/', list, NOW), /^https:\/\/ws-orch\.internal\.severin\.io\/#home&places=/);
});

test('storage: saved and read back; a broken or refusing store gives an empty list', () => {
  const store = memory();
  const list = addOk([], {url: 'https://fs.office.example.ch', name: 'Fernscout'}).list;
  assert.equal(P.save(store, list, NOW), true);
  assert.deepEqual(P.load(store, NOW), list);
  assert.deepEqual(P.load({getItem: () => '{broken'}, NOW), []);
  assert.deepEqual(P.load({getItem: () => { throw new Error('blocked'); }}, NOW), []);
  assert.equal(P.save({setItem: () => { throw new Error('full'); }}, list, NOW), false);
});

test('arrival: the list leaves the address bar and is kept for this tab through sign-in', () => {
  const list = addOk([], {url: 'https://pilatus.example.ch', name: 'Pilatus'}).list;
  const packed = P.pack(list, NOW);
  const session = memory();
  session.removeItem = k => session.setItem(k, null);
  let replaced = null;
  const win = {location: {hash: '#home&places=' + packed, pathname: '/', search: ''}, history: {replaceState: (_, __, u) => { replaced = u; }}, sessionStorage: session};
  assert.equal(P.stash(win, NOW), true);
  assert.equal(replaced, '/#home');
  assert.deepEqual(P.incoming(session, NOW).map(p => p.name), ['Pilatus']);
  // nothing in the address: nothing happens
  assert.equal(P.stash({location: {hash: '#tickets', pathname: '/', search: ''}}, NOW), false);
  P.clearIncoming(session);
  assert.deepEqual(P.incoming(session, NOW), []);
});

test('the same link twice gives one keep question per place', () => {
  const list = addOk([], {url: 'https://pilatus.example.ch', name: 'Pilatus'}).list;
  const packed = P.pack(list, NOW);
  const session = memory();
  const win = () => ({location: {hash: '#home&places=' + packed, pathname: '/', search: ''}, history: {replaceState() {}}, sessionStorage: session});
  P.stash(win(), NOW);
  P.stash(win(), NOW);
  assert.equal(P.incoming(session, NOW).length, 1);
  const twice = P.unpack(packed, NOW).concat(P.unpack(packed, NOW));
  assert.equal(P.arrive([], twice, NOW).fresh.length, 1);
});

test('a non-local http dashboard never gets the list; a time from the future is capped', () => {
  let list = addOk([], {url: 'https://fs.office.example.ch', name: 'Fernscout'}).list;
  const plain = addOk(list, {url: 'http://10.20.0.14:8790', name: 'Kunden'});
  list = plain.list;
  assert.equal(P.openUrl(plain.place, list, NOW), 'http://10.20.0.14:8790');
  const nb = addOk(list, {url: 'http://127.0.0.1:64381', name: 'Notebook'});
  assert.match(P.openUrl(nb.place, nb.list, NOW), /#home&places=/);  // a local one does
  const future = [{id: 'aaaaaaaaaaaa', url: 'https://x.example', name: 'X', changed: NOW + 365 * DAY}];
  const packed = Buffer.from(JSON.stringify(future)).toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  assert.ok(P.unpack(packed, NOW)[0].changed <= NOW + 5 * 60 * 1000);
});

test('outside review: a dropped duplicate never pushes out a third, different place', () => {
  const p = (id, url, changed, wsid) => ({id, url, name: id, kind: 'workspace', changed, wsid});
  const out = P.tidy([p('aaaaaaaa', 'https://a.example', NOW, 'ws_aaaa'), p('bbbbbbbb', 'https://b.example', NOW - 1, 'ws_aaaa'), p('cccccccc', 'https://b.example', NOW - 2, 'ws_cccc')], NOW);
  assert.deepEqual(P.live(out).map(x => x.id).sort(), ['aaaaaaaa', 'cccccccc']);
});

test('outside review: a full list still makes a link the other side reads', () => {
  const many = Array.from({length: 50}, (_, i) => ({id: 'id' + String(i).padStart(8, '0'), url: `https://place-with-a-long-name-${i}.office.example.ch/admin`, name: 'P'.repeat(40), kind: 'workspace', changed: NOW - i}));
  const packed = P.pack(many, NOW);
  assert.ok(packed.length <= 8000);
  const back = P.unpack(packed, NOW);
  assert.ok(back.length > 0 && back.length < 50);
  assert.equal(back[0].id, 'id00000000');  // the newest stay
});

test('outside review: keeping places never pushes out a saved one at 50', () => {
  const many = Array.from({length: 50}, (_, i) => ({id: 'id' + String(i).padStart(8, '0'), url: `https://p${i}.example`, name: 'P', kind: 'workspace', changed: NOW}));
  const after = P.keep(many, [{id: 'newplace01', url: 'https://new.example', name: 'New', kind: 'workspace', changed: NOW}], NOW + 1);
  assert.equal(P.live(after).length, 50);
  assert.ok(!P.live(after).some(x => x.id === 'newplace01'));
});

test('outside review: every places= leaves the address bar, also a broken one', () => {
  assert.deepEqual(P.takeFromHash('#home&places=abc&places=def'), {hash: '#home', packed: 'abc'});
  assert.deepEqual(P.takeFromHash('#home&places=&places=xyz'), {hash: '#home', packed: 'xyz'});
  assert.deepEqual(P.takeFromHash('#home&places=%%%'), {hash: '#home', packed: ''});
});

test('outside review: no share link from an http address that is not local', () => {
  const list = addOk([], {url: 'https://fs.office.example.ch', name: 'Fernscout'}).list;
  assert.equal(P.shareUrl('http://10.20.0.14:8790', list, NOW), '');
  assert.match(P.shareUrl('https://ws.example.ch', list, NOW), /#home&places=/);
});

test('outside review: a removal that arrives at the removed place itself still applies', () => {
  const r = addOk([], {url: 'https://a.example', name: 'A'});
  const elsewhere = P.remove(r.list, r.place.id, NOW + 1);
  const got = P.arrive(r.list, P.unpack(P.pack(elsewhere, NOW + 1), NOW + 1), NOW + 2);  // first what arrived ...
  const after = P.describe(got.list, 'https://a.example', {name: 'A'}, NOW + 2);          // ... then the page describes itself
  assert.equal(P.live(after).length, 0);
});

// ---- one list from three sources (ORCH-4249)
const R = (id, name, extra = {}) => Object.assign({id, name, icon: null, color: null, current: false, dashboard_url: null, online: true, last_seen: null, web_app: false}, extra);
const W = (name, extra = {}) => Object.assign({name, folder: name, needs: null, here: false, url: null, icon: null, color: null}, extra);
const S = (url, name, extra = {}) => P.check(Object.assign({id: P.newId(), url, name, kind: 'workspace', changed: NOW}, extra));

test('merge: each workspace once, joined on the relay id, the address or the saved workspace id', () => {
  const relay = [R('ws_a', 'Alpha', {dashboard_url: 'https://alpha.example.org'}), R('ws_b', 'Beta', {dashboard_url: 'https://beta.example.org:8443'})];
  const saved = [S('https://ALPHA.example.org/', 'My alpha'), S('https://beta.example.org:8443/x', 'Beta saved'), S('https://other.example.org', 'Other')];
  const rows = P.merge(relay, [], saved, {computer: 'mac-studio'});
  assert.deepEqual(rows.map(r => r.name), ['Alpha', 'Beta', 'Other']);  // the relay's name wins, by name order
  assert.deepEqual(rows.map(r => r.sources), [{relay: true, computer: false, saved: true}, {relay: true, computer: false, saved: true}, {relay: false, computer: false, saved: true}]);
});

test('merge: the current workspace is first and joins relay, this computer and the saved row', () => {
  const relay = [R('ws_z', 'Zeta', {current: true, dashboard_url: 'https://zeta.example.org'}), R('ws_a', 'Alpha', {dashboard_url: 'https://a.example.org'})];
  const local = [W('Zeta', {here: true, url: 'http://127.0.0.1:8791'}), W('Mid', {url: 'http://127.0.0.1:8792', needs: 2})];
  const saved = [S('https://zeta.example.org', 'Zeta saved', {wsid: 'ws_' + 'a'.repeat(24)})];
  const rows = P.merge(relay, local, saved, {pageLocal: false, hereNeeds: 3});
  assert.deepEqual(rows.map(r => r.name), ['Zeta', 'Alpha', 'Mid']);
  assert.equal(rows[0].here, true);
  assert.deepEqual(rows[0].sources, {relay: true, computer: true, saved: true});
  assert.equal(rows[0].needs, 3);
  assert.equal(rows.filter(r => r.here).length, 1);
});

test('merge: a saved row that is this page is the current workspace', () => {
  const rows = P.merge([], [], [S('https://me.example.org', 'Me'), S('https://you.example.org', 'You')], {hereUrl: 'https://me.example.org'});
  assert.deepEqual(rows.map(r => [r.name, r.here]), [['Me', true], ['You', false]]);
});

test('merge: rows that disagree both stay; an item that ties two rows joins them', () => {
  const relay = [R('ws_a', 'Alpha', {dashboard_url: 'https://alpha.example.org'}), R('ws_a2', 'Alpha too', {dashboard_url: 'https://alpha2.example.org'})];
  assert.equal(P.merge(relay, [], [S('https://third.example.org', 'Third')], {}).length, 3);
  const bridge = S('https://alpha.example.org', 'Bridge', {wsid: 'ws_' + 'b'.repeat(24)});
  assert.equal(P.merge(relay, [], [bridge], {}).length, 2);
  const tie = [S('https://alpha.example.org', 'One'), S('https://alpha2.example.org', 'Two', {wsid: 'ws_' + 'c'.repeat(24)})];
  assert.equal(P.merge([R('ws_x', 'X', {dashboard_url: 'https://alpha.example.org'}), R('ws_y', 'Y', {dashboard_url: 'https://alpha2.example.org'})], [], tie, {}).length, 2);
});

test('merge: norm joins scheme, host case, default port and trailing slash', () => {
  assert.equal(P.norm('HTTPS://Ex.Org:443/'), P.norm('https://ex.org'));
  assert.notEqual(P.norm('https://ex.org:8443'), P.norm('https://ex.org'));
  assert.notEqual(P.norm('http://ex.org'), P.norm('https://ex.org'));
  assert.equal(P.norm('http://127.0.0.1:8791/#home'), P.norm('http://localhost:8791'));
  assert.equal(P.norm('nonsense with spaces ://'), null);
});

test('merge: the best way in is the https address, then 127.0.0.1 on a local page', () => {
  const relay = [R('ws_a', 'Alpha', {dashboard_url: 'https://alpha.example.org'})];
  const local = [W('Alpha', {url: 'http://127.0.0.1:8791'})];
  const saved = [S('https://alpha.example.org', 'A', {wsid: 'ws_' + 'd'.repeat(24)})];
  const joined = P.merge(relay, local, saved, {pageLocal: true});
  assert.equal(joined.length, 1);  // the saved row joins by address, the computer row by its name (once on each side)
  assert.equal(joined[0].href, 'https://alpha.example.org');  // https first
  assert.equal(joined[0].localUrl, 'http://127.0.0.1:8791');  // 127.0.0.1 is second
  const local2 = P.merge([], local, [], {pageLocal: true})[0];
  assert.equal(local2.href, 'http://127.0.0.1:8791');
});

test('merge: 127.0.0.1 rows are named for the computer and not links when the page is not local', () => {
  const local = [W('Rigi', {url: 'http://127.0.0.1:8792'}), W('Stopped', {url: null})];
  const away = P.merge([], local, [], {pageLocal: false, computer: 'mac-studio'});
  const rigi = away.find(r => r.name === 'Rigi'), stopped = away.find(r => r.name === 'Stopped');
  assert.equal(rigi.href, null);
  assert.deepEqual(rigi.lineParts, ['On mac-studio']);
  assert.deepEqual(stopped.lineParts, ['Not running']);
  const here = P.merge([], local, [], {pageLocal: true, computer: 'mac-studio'}).find(r => r.name === 'Rigi');
  assert.equal(here.href, 'http://127.0.0.1:8792');
  // a saved 127.0.0.1 place is this browser's own computer, not the dashboard's: still a link, never "On <computer>"
  const mine = P.merge([], [], [S('http://127.0.0.1:9000', 'Mine')], {pageLocal: false, computer: 'mac-studio'})[0];
  assert.deepEqual([mine.href, mine.lineParts], ['http://127.0.0.1:9000', ['Only in this browser']]);
});

test('merge: offline and addressless relay rows are shown, with the reason, and are not links', () => {
  const relay = [R('ws_o', 'Off', {online: false, dashboard_url: 'https://off.example.org'}), R('ws_n', 'NoAddress'), R('ws_ok', 'Fine', {dashboard_url: 'https://fine.example.org'})];
  const rows = Object.fromEntries(P.merge(relay, [], [], {}).map(r => [r.name, r]));
  assert.deepEqual([rows.Off.href, rows.Off.lineParts], [null, ['Offline']]);
  assert.deepEqual([rows.NoAddress.href, rows.NoAddress.lineParts], [null, ['Address not set']]);
  assert.equal(rows.Fine.href, 'https://fine.example.org');
});

test('merge: a relay row and a workspace of this computer with the same name, once on each side, are one row', () => {
  const rows = P.merge([R('ws_o', 'Off', {online: false}), R('ws_p', 'Twin'), R('ws_q', 'Twin')], [W('Off', {url: 'http://127.0.0.1:8793'}), W('Twin', {url: 'http://127.0.0.1:8794'})], [S('http://127.0.0.1:8793', 'Off')], {pageLocal: true});
  assert.deepEqual(rows.map(r => r.name), ['Off', 'Twin', 'Twin', 'Twin']);  // Twin is twice at the relay: nothing is joined by name
  const off = rows[0];
  assert.deepEqual(off.sources, {relay: true, computer: true, saved: true});
  assert.equal(off.href, 'http://127.0.0.1:8793');  // the relay says offline, but it runs here and this page is local
  const away = P.merge([R('ws_o', 'Off', {online: false})], [W('Off', {url: 'http://127.0.0.1:8793'})], [], {pageLocal: false, computer: 'mac'})[0];
  assert.deepEqual([away.href, away.lineParts], [null, ['Offline']]);
});

test('merge: an http address that is not local is marked not secure; local and https are not', () => {
  const rows = Object.fromEntries(P.merge([], [], [S('http://nb.example.org:8790', 'Plain'), S('https://ok.example.org', 'Secure'), S('http://127.0.0.1:9000', 'Mine')], {pageLocal: true}).map(r => [r.name, r]));
  assert.equal(rows.Plain.insecure, true);
  assert.equal(rows.Secure.insecure, false);
  assert.equal(rows.Mine.insecure, false);
  assert.deepEqual(rows.Mine.lineParts, ['Only in this browser']);
});

test('merge: bad input gives an empty list and never throws', () => {
  assert.deepEqual(P.merge(null, undefined, 'x', null), []);
  assert.deepEqual(P.merge([{}], [{}], [{}], {}).length >= 0, true);
});

test('merge: review guards: two relay workspaces on one address stay two; a saved 127.0.0.1 place does not join this computer off a local page; a name never makes a row current', () => {
  const two = P.merge([{id: 'a', name: 'A', dashboard_url: 'https://x.example'}, {id: 'b', name: 'B', dashboard_url: 'https://x.example'}], [], [], {});
  assert.equal(two.length, 2);
  const saved = [{id: 's1', name: 'Mine', url: 'http://127.0.0.1:8080', kind: 'dashboard'}];
  const local = [{name: 'Lab', url: 'http://127.0.0.1:8080', here: false}];
  assert.equal(P.merge([], local, saved, {pageLocal: false}).length, 2);
  assert.equal(P.merge([], local, saved, {pageLocal: true}).length, 1);
  const byName = P.merge([{id: 'r1', name: 'Home', current: true}], [{name: 'Home', url: 'http://127.0.0.1:9', here: false}], [], {pageLocal: true});
  assert.equal(byName.length, 2);
  assert.equal(byName.filter(r => r.here).length, 1);
});

// ---- Hide (ORCH-4525)
test('merge: hidden follows the relay, an older relay offers no Hide, and the current one is never hidden', () => {
  const R = (id, name, extra) => Object.assign({id, name, current: false, online: true, dashboard_url: 'https://' + id + '.example.org'}, extra);
  const rows = P.merge([R('a', 'Alpha', {current: true, hidden: true}), R('b', 'Beta', {hidden: true}), R('c', 'Gamma', {hidden: false}), R('d', 'Delta', {hidden: null})], [], [], {});
  const by = Object.fromEntries(rows.map(r => [r.name, r]));
  assert.equal(by.Alpha.hidden, false);
  assert.equal(by.Alpha.shownAgain, true);
  assert.deepEqual([by.Beta.hidden, by.Beta.hide, by.Beta.href], [true, {relay: 'b'}, 'https://b.example.org']);
  assert.deepEqual([by.Gamma.hidden, by.Gamma.hide], [false, {relay: 'c'}]);
  assert.deepEqual([by.Delta.hidden, by.Delta.hide], [false, null]);
});

test('merge: a workspace only this computer knows is hidden in this browser, until the relay lists it', () => {
  const store = {v: {}, getItem(k) { return this.v[k] ?? null; }, setItem(k, v) { this.v[k] = v; }};
  const local = [{name: 'Viki', folder: 'viki-invite', url: null}];
  const key = P.merge([], local, [], {})[0].hide.local;
  assert.equal(P.hideHere(store, key, true), true);
  P.hideHere(store, key, true);
  assert.deepEqual(P.hiddenHere(store), [key]);
  assert.equal(P.merge([], local, [], {hiddenHere: P.hiddenHere(store)})[0].hidden, true);
  const relay = [{id: 'v', name: 'Viki', current: false, online: true, dashboard_url: null, hidden: false}];
  const rows = P.merge(relay, local, [], {hiddenHere: P.hiddenHere(store)});
  assert.deepEqual([rows.length, rows[0].hidden, rows[0].hide], [1, false, {relay: 'v'}]);
  P.hideHere(store, key, false);
  assert.deepEqual(P.hiddenHere(store), []);
  assert.deepEqual(P.hiddenHere({getItem: () => '{broken'}), []);
});
