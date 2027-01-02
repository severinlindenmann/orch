// The click-through runner itself (ORCH-490). g-github failed on unrelated pull requests: after it turned the Pull
// requests add-on off, the page (whose own state lags the server by a poll) still warmed that add-on's view once and
// Chromium logged the 404 as a console error. addonOff accepts exactly that one 404; any other 404 still fails.
// A timeout names the line of the click-through it waited on, so a red run says which step it was.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { EventEmitter } = require('node:events');
const { recorder, where, runEnv } = require('../clickthrough/run.cjs');

const BASE = 'http://127.0.0.1:1';
function fakePage() {
  const page = new EventEmitter();
  page.answer = (status, url, method = 'GET') => page.emit('response', {
    status: () => status, url: () => BASE + url, request: () => ({ method: () => method, headers: () => ({}), postData: () => '' }) });
  page.consoleError = text => page.emit('console', { type: () => 'error', text: () => text });
  return page;
}
const NOT_FOUND = 'Failed to load resource: the server responded with a status of 404 (Not Found)';

test('the 404 of the view of an add-on the click-through turned off is not an error, once', () => {
  const page = fakePage(), rec = recorder(page, BASE);
  rec.offAddons.add('pull-requests');
  page.answer(404, '/api/addon/pull-requests');
  page.consoleError(NOT_FOUND);
  assert.deepEqual(rec.errors, []);
  page.consoleError(NOT_FOUND);  // a second 404 with no matching answer still counts
  assert.equal(rec.errors.length, 1);
});

test('a 404 of another add-on or another address is still an error', () => {
  const page = fakePage(), rec = recorder(page, BASE);
  rec.offAddons.add('pull-requests');
  page.answer(404, '/api/addon/automation');
  page.consoleError(NOT_FOUND);
  page.answer(404, '/api/file');
  page.consoleError(NOT_FOUND);
  assert.equal(rec.errors.length, 2);
  assert.match(rec.errors[0], /404 GET \/api\/addon\/automation/);
});

test('a preparation put off on a busy computer (422) is no error; a refused Start still is (ORCH-4837)', () => {
  const page = fakePage(), rec = recorder(page, BASE);
  const refused = args => {
    page.emit('response', { status: () => 422, url: () => BASE + '/api/act', text: async () => 'busy',
      request: () => ({ method: () => 'POST', headers: () => ({}), postData: () => JSON.stringify({ op: 'run.start', args }) }) });
    page.consoleError('Failed to load resource: the server responded with a status of 422 (Unprocessable Content)');
  };
  refused({ ticket: 't_1', prepare: true });
  assert.deepEqual(rec.errors, []);
  refused({ ticket: 't_1' });
  assert.equal(rec.errors.length, 1);
});

test('a failed step names the line of the click-through it waited on', () => {
  const file = path.join(__dirname, '..', 'clickthrough', 'features', 'f-session-new.cjs');
  const e = new Error('locator.waitFor: Timeout 20000ms exceeded.');
  e.stack = `${e.message}\n    at Object.run (${file}:31:30)\n    at async main (/x/run.cjs:340:9)`;
  assert.match(where(e), /^ \(at f-session-new\.cjs:31: .+\)$/);
  assert.equal(where(new Error('no stack frame in a feature')), '');
});

// ORCH-1132: a click-through that fails by chance no longer turns the job red; it is tried once more on a fresh server
// and named in the summary. One that hangs is stopped by its time limit.
const { runAll, withTimeout } = require('../clickthrough/run.cjs');
const ct = file => ({ file, name: file });
const pass = c => ({ c, problems: [] });
const fail = c => ({ c, problems: ['boom'] });

test('a click-through that fails once and passes on the second try counts as passed and is named', async () => {
  const freshCalls = [], log = [];
  let between = 0;
  const { results, secondTry } = await runAll([ct('a.cjs'), ct('b.cjs'), ct('c.cjs')], {
    first: async c => (c.file === 'b.cjs' ? fail(c) : pass(c)),
    fresh: async c => { freshCalls.push(c.file); assert.equal(between, 1, 'the second try runs after the shared server stopped'); return pass(c); },
    between: async () => { between++; },
    log: l => log.push(l),
  });
  assert.deepEqual(freshCalls, ['b.cjs'], 'only the failed one is tried again');
  assert.deepEqual(secondTry, ['b.cjs']);
  assert.deepEqual(results.map(r => r.problems.length), [0, 0, 0]);
  assert.deepEqual(results.map(r => r.c.file), ['a.cjs', 'b.cjs', 'c.cjs'], 'the order stays');
});

test('a click-through that fails twice stays failed', async () => {
  const { results, secondTry } = await runAll([ct('a.cjs'), ct('b.cjs')], {
    first: async c => (c.file === 'a.cjs' ? fail(c) : pass(c)),
    fresh: async c => fail(c),
    log: () => {},
  });
  assert.deepEqual(secondTry, []);
  assert.deepEqual(results.filter(r => r.problems.length).map(r => r.c.file), ['a.cjs']);
});

test('more failures than the limit are a real break: none is tried again', async () => {
  let fresh = 0;
  const log = [];
  const { results } = await runAll(['a', 'b', 'c'].map(f => ct(f + '.cjs')), {
    first: async c => fail(c), fresh: async c => { fresh++; return pass(c); }, maxRetries: 2, log: l => log.push(l),
  });
  assert.equal(fresh, 0);
  assert.equal(results.filter(r => r.problems.length).length, 3);
  assert.match(log.join('\n'), /3 click-throughs failed: more than 2/);
});

test('five failures get a second try, one that fails twice stays red; nine are a real break (ORCH-4837)', async () => {
  const { verdict } = require('../clickthrough/run.cjs');
  const todo = n => Array.from({ length: n }, (_, i) => ct(`w${i}.cjs`));
  const run = async (n, broken) => {
    const tried = [];
    const { results, secondTry } = await runAll(todo(n), { first: async c => fail(c), log: () => {},
      fresh: async c => { tried.push(c.file); return broken.includes(c.file) ? fail(c) : pass(c); } });
    return { tried, secondTry, v: verdict(results, null) };
  };
  const chance = await run(5, []);
  assert.equal(chance.tried.length, 5, 'all five are tried again');
  assert.equal(chance.v.code, 0);
  const real = await run(5, ['w2.cjs']);
  assert.equal(real.secondTry.length, 4);
  assert.equal(real.v.code, 1, 'the run is red');
  assert.deepEqual(real.v.failed.map(r => r.c.file), ['w2.cjs']);
  const broken = await run(9, []);
  assert.deepEqual([broken.tried.length, broken.v.code], [0, 1]);
});

test('a known unsteady failure does not count toward the limit and is not tried again (ORCH-1629, ORCH-1652)', async () => {
  const fresh = [];
  const { results, secondTry } = await runAll(['a', 'b', 'u'].map(f => ct(f + '.cjs')), {
    first: async c => fail(c), fresh: async c => { fresh.push(c.file); return pass(c); }, maxRetries: 2,
    unsteady: { 'u.cjs': 'ORCH-1' }, log: () => {},
  });
  assert.deepEqual(fresh, ['a.cjs', 'b.cjs'], 'two counted failures are within the limit; the unsteady one takes no server');
  assert.deepEqual(secondTry, ['a.cjs', 'b.cjs']);
  assert.deepEqual(results.filter(r => r.problems.length).map(r => r.c.file), ['u.cjs']);
});

// ORCH-1652 (run 45082995989): the first round took 12 of the job's 15 minutes and no failure got a second try.
// Second tries now run side by side on the lanes and each gets only the time left before the job's end.
test('second tries run on the lanes at once, each limited to the time left', async () => {
  const live = { now: 0, max: 0 }, limits = [];
  const { secondTry } = await runAll(['a', 'b', 'c'].map(f => ct(f + '.cjs')), {
    lanes: 2, first: async c => fail(c), end: 100000, now: () => 40000, log: () => {},
    fresh: async (c, limitMs) => {
      limits.push(limitMs);
      live.now++; live.max = Math.max(live.max, live.now);
      await new Promise(r => setTimeout(r, 10));
      live.now--;
      return pass(c);
    },
  });
  assert.equal(live.max, 2, 'two second tries at once');
  assert.deepEqual(limits, [60000, 60000, 60000], 'each gets the 60 seconds left, not the full 3 minutes');
  assert.deepEqual(secondTry.sort(), ['a.cjs', 'b.cjs', 'c.cjs']);
});

test('no second try starts when too little time is left', async () => {
  let fresh = 0;
  const log = [];
  const { results } = await runAll([ct('a.cjs')], {
    first: async c => fail(c), fresh: async c => { fresh++; return pass(c); }, end: 100000, now: () => 80000,
    log: l => log.push(l),
  });
  assert.equal(fresh, 0);
  assert.equal(results[0].problems.length, 1);
  assert.match(log.join('\n'), /no time left for a second try of a\.cjs/);
});

test('no second try starts after the deadline', async () => {
  let fresh = 0;
  const { results } = await runAll([ct('a.cjs')], {
    first: async c => fail(c), fresh: async c => { fresh++; return pass(c); }, deadline: 10, now: () => 11, log: () => {},
  });
  assert.equal(fresh, 0);
  assert.equal(results[0].problems.length, 1);
});

test('a hang is stopped by the time limit with a message that names it', async () => {
  await assert.rejects(withTimeout(new Promise(() => {}), 20, 'x-hang.cjs'), /x-hang\.cjs took longer than 0s and was stopped/);
  assert.equal(await withTimeout(Promise.resolve(7), 1000, 'quick'), 7);
});

// ORCH-1132: a known unsteady click-through still runs and is printed, but its failure does not make the run red.
const { verdict, UNSTEADY } = require('../clickthrough/run.cjs');
const fs = require('node:fs');

test('the known unsteady list is short and every entry names the ticket that fixes it and an existing file', () => {
  const entries = Object.entries(UNSTEADY);
  assert.ok(entries.length <= 3, `at most 3 known unsteady click-throughs, found ${entries.length}`);
  for (const [file, ticket] of entries) {
    assert.match(ticket, /^ORCH-\d+$/, `${file} names its ticket`);
    assert.ok(fs.existsSync(path.join(__dirname, '..', 'clickthrough', 'features', file)), `${file} exists`);
  }
});

test('a failed known unsteady click-through does not count, nor do the features only it covers', () => {
  const shaky = { file: 'r-x.cjs', covers: ['op:a', 'op:b'] }, good = { file: 'a.cjs', covers: ['op:b', 'op:c'] };
  const v = verdict([{ c: good, problems: [] }, { c: shaky, problems: ['404'] }], ['op:a', 'op:b', 'op:c'], { 'r-x.cjs': 'ORCH-1' });
  assert.equal(v.code, 0);
  assert.deepEqual(v.unsteady.map(r => r.c.file), ['r-x.cjs']);
  assert.deepEqual(v.missing, []);
  assert.deepEqual(v.excused, ['op:a']);
});

test('any other failure, or a feature nobody did, still makes the run red', () => {
  const v = verdict([{ c: { file: 'a.cjs', covers: ['op:a'] }, problems: ['boom'] }], ['op:a'], { 'r-x.cjs': 'ORCH-1' });
  assert.equal(v.code, 1);
  assert.deepEqual(v.failed.map(r => r.c.file), ['a.cjs']);
  assert.equal(verdict([{ c: { file: 'a.cjs', covers: [] }, problems: [] }], ['op:z'], {}).code, 1);
});

// ORCH-1402: the first round runs on several servers at once; each lane takes the next click-through when it is free,
// the results keep the list's order, and the second try still runs after every lane's server stopped.
test('lanes run the first round at once and keep the order', async () => {
  const seen = [], live = { now: 0, max: 0 };
  let between = 0;
  const { results, secondTry } = await runAll(['a', 'b', 'c', 'd', 'e'].map(f => ct(f + '.cjs')), {
    lanes: 2,
    first: async (c, k) => {
      live.now++; live.max = Math.max(live.max, live.now);
      await new Promise(r => setTimeout(r, c.file === 'a.cjs' ? 30 : 5));
      live.now--; seen.push([c.file, k]);
      return c.file === 'd.cjs' ? fail(c) : pass(c);
    },
    fresh: async c => { assert.equal(between, 1, 'the second try runs after the lanes stopped'); return pass(c); },
    between: async () => { between++; },
    log: () => {},
  });
  assert.equal(live.max, 2, 'two at once');
  assert.deepEqual(new Set(seen.map(x => x[1])), new Set([0, 1]), 'both lanes worked');
  assert.equal(seen.find(x => x[0] === 'a.cjs')[1], 0);
  assert.ok(seen.filter(x => x[1] === 1).length >= 3, 'the free lane took the next ones while a.cjs was slow');
  assert.deepEqual(results.map(r => r.c.file), ['a.cjs', 'b.cjs', 'c.cjs', 'd.cjs', 'e.cjs'], 'the order stays');
  assert.deepEqual(secondTry, ['d.cjs']);
});

test('more lanes than click-throughs start only as many as needed', async () => {
  const lanesUsed = new Set();
  await runAll([ct('a.cjs')], { lanes: 4, first: async (c, k) => { lanesUsed.add(k); return pass(c); }, fresh: async c => pass(c), log: () => {} });
  assert.deepEqual([...lanesUsed], [0]);
});

test("GitHub's 4-processor Linux runs three lanes, everything else two, the variable wins", () => {
  const { lanesFor } = require('../clickthrough/run.cjs');
  assert.equal(lanesFor({ GITHUB_ACTIONS: 'true' }, 4, 'linux'), 3);
  assert.equal(lanesFor({ GITHUB_ACTIONS: 'true' }, 2, 'linux'), 2);
  assert.equal(lanesFor({ GITHUB_ACTIONS: 'true' }, 10, 'darwin'), 2);
  assert.equal(lanesFor({}, 16, 'linux'), 2);
  assert.equal(lanesFor({ CLICKTHROUGH_LANES: '1', GITHUB_ACTIONS: 'true' }, 4, 'linux'), 1);
});

// ORCH-1652: d-private left a git folder with no commit in the shared lane workspace, so k-copies-cleanup made no copy
// whenever both landed on the same lane. After each click-through the lane gets its seeded git folder and settings back.
test('after a click-through the lane workspace gets its seeded git folder and settings of this computer back', () => {
  const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
  const { seedState, restoreSeed } = require('../clickthrough/run.cjs');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ct-seed-'));
  try {
    fs.mkdirSync(path.join(dir, 'Pilatus'), { recursive: true });
    fs.mkdirSync(path.join(dir, 'orch'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'orch', 'copies.json'), '{"a": {"diag_enabled": true}}');
    const srv = { dir }, seed = seedState(srv), log = [];
    assert.deepEqual(restoreSeed(srv, seed, 'quiet.cjs', l => log.push(l)), [], 'nothing changed: nothing put back');
    fs.mkdirSync(path.join(dir, 'Pilatus', '.git', 'objects'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'orch', 'copies.json'), '{"a": {"copies": "always"}}');
    const put = restoreSeed(srv, seed, 'd-private.cjs', l => log.push(l));
    assert.equal(put.length, 2);
    assert.ok(!fs.existsSync(path.join(dir, 'Pilatus', '.git')), 'the git folder it made is gone');
    assert.equal(fs.readFileSync(path.join(dir, 'orch', 'copies.json'), 'utf8'), '{"a": {"diag_enabled": true}}');
    assert.match(log.join('\n'), /after d-private\.cjs: removed the git folder/);
    fs.rmSync(path.join(dir, 'orch', 'copies.json'));
    restoreSeed(srv, seed, 'x.cjs', () => {});
    assert.ok(fs.existsSync(path.join(dir, 'orch', 'copies.json')), 'a removed settings file comes back');
    const none = seedState({ dir: fs.mkdtempSync(path.join(dir, 'n-')) });
    fs.mkdirSync(path.join(none.copies, '..'), { recursive: true });
    fs.writeFileSync(none.copies, '{}');
    restoreSeed({ dir: path.dirname(path.dirname(none.copies)) }, none, 'y.cjs', () => {});
    assert.ok(!fs.existsSync(none.copies), 'a settings file the seed did not have is removed');
    // the Chat as seeded: a day file written by a click-through goes, a changed one gets its seeded text back
    const chat = path.join(dir, 'Pilatus', '.orch', 'chat');
    fs.mkdirSync(path.join(chat, 'dm'), { recursive: true });
    fs.writeFileSync(path.join(chat, '2026-11-20.json'), '{"messages": []}');
    const withChat = seedState(srv);
    fs.writeFileSync(path.join(chat, '2026-11-20.json'), '{"messages": [1]}');
    fs.writeFileSync(path.join(chat, '2026-11-23.json'), '{"messages": [2]}');
    fs.writeFileSync(path.join(chat, 'dm', 'x.json'), '{}');
    const lines = [];
    assert.deepEqual(restoreSeed(srv, withChat, 'e-chat.cjs', l => lines.push(l)), ['put the Chat back as it was']);
    assert.match(lines.join('\n'), /after e-chat\.cjs: put the Chat back/);
    assert.ok(!fs.existsSync(path.join(chat, '2026-11-23.json')), 'the new day of messages is gone');
    assert.equal(fs.readFileSync(path.join(chat, '2026-11-20.json'), 'utf8'), '{"messages": []}');
    assert.ok(fs.existsSync(path.join(chat, 'dm', 'x.json')), 'only the day files of the workspace Chat are put back');
    assert.deepEqual(restoreSeed(srv, withChat, 'quiet.cjs', () => {}), [], 'the Chat as seeded: nothing put back');
    fs.rmSync(chat, { recursive: true, force: true });
    restoreSeed(srv, withChat, 'z.cjs', () => {});
    assert.equal(fs.readFileSync(path.join(chat, '2026-11-20.json'), 'utf8'), '{"messages": []}', 'a removed Chat folder comes back');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

// ORCH-4758: a Space left open took in later click-throughs' new tickets (Automatic), Away mode stayed on, and the person
// stayed Anna: b-answer, new-ticket, p-review-propose and e-chat-work were red only when the whole part ran.
test('after a click-through the settings, the person, helpers and open Spaces are as seeded', () => {
  const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
  const { seedState, restoreSeed } = require('../clickthrough/run.cjs');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ct-left-'));
  try {
    const orch = path.join(dir, 'Pilatus', '.orch'), space = id => path.join(orch, 'spaces', id + '.json');
    fs.mkdirSync(path.join(orch, 'spaces'), { recursive: true });
    fs.mkdirSync(path.join(dir, 'orch'), { recursive: true });
    fs.writeFileSync(path.join(orch, 'config.toml'), '[workspace]\n');
    fs.writeFileSync(space('s_seeded'), '{}');
    const runs = path.join(orch, 'run', 'tickets');
    fs.mkdirSync(runs, { recursive: true });
    fs.writeFileSync(path.join(runs, 't_gone.json'), '{"run": "r1", "pid": 99999999}');
    const srv = { dir }, seed = seedState(srv), finished = [];
    const restore = file => restoreSeed(srv, seed, file, () => {}, (_, ids) => finished.push(...ids));
    assert.deepEqual(restore('quiet.cjs'), [], 'nothing changed: nothing put back');
    fs.writeFileSync(path.join(orch, 'config.toml'), '[workspace]\n[workflow]\naway = true\n');
    fs.writeFileSync(path.join(dir, 'orch', 'people.json'), '{"x": "Anna"}');
    fs.writeFileSync(space('s_left'), '{}');
    fs.writeFileSync(space('s_done'), '{"finished_at": "2026-12-22T12:00:00Z"}');
    assert.deepEqual(restore('f-rules-page.cjs'), ['put the workspace settings back', 'put who the person is back', 'finished 1 Space it left open']);
    assert.equal(fs.readFileSync(path.join(orch, 'config.toml'), 'utf8'), '[workspace]\n');
    assert.ok(!fs.existsSync(path.join(dir, 'orch', 'people.json')), 'nobody is chosen again');
    assert.deepEqual(finished, ['s_left'], 'not the seeded one, not one that is finished already');
    fs.rmSync(space('s_left'));
    fs.writeFileSync(path.join(runs, 't_live.json'), JSON.stringify({ run: 'r2', pid: process.pid }));
    assert.deepEqual(restore('a.cjs'), ['stopped 1 helper it left running'], 'the ended one is not counted');
    const said = [];
    assert.deepEqual(restoreSeed(srv, seed, 'b.cjs', l => said.push(l), () => { throw new Error('no'); }), []);
    assert.match(said.join(), /after b\.cjs: helpers or Spaces it left could not be ended: no/);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('--part: the parts share the click-throughs out and each checks only its own features (ORCH-1118)', () => {
  const { part, partFeatures } = require('../clickthrough/run.cjs');
  const all = [{ file: 'a', covers: ['x'] }, { file: 'b', covers: ['y'] }, { file: 'c', covers: ['x', 'z'] }];
  const p1 = part(all, { n: 1, of: 2 });
  const p2 = part(all, { n: 2, of: 2 });
  assert.deepEqual(p1.map(c => c.file), ['a', 'c']);
  assert.deepEqual(p2.map(c => c.file), ['b']);
  const features = ['x', 'y', 'z', 'nobody'];
  assert.deepEqual(partFeatures(all, all, features, null), features);   // no part: every feature
  assert.deepEqual(partFeatures(all, p1, features, { n: 1, of: 2 }), ['x', 'z', 'nobody']);   // part 1 names the unclaimed one
  assert.deepEqual(partFeatures(all, p2, features, { n: 2, of: 2 }), ['y']);
});

test('a lane whose browser was left logged out gets a fresh context; a logged-in one is kept (#2456)', async () => {
  const { stayLoggedIn } = require('../clickthrough/run.cjs');
  const base = 'http://127.0.0.1:5000';
  const ctx = (ok, secret) => ({
    closed: false,
    request: { get: async () => ({ ok: () => ok }) },
    storageState: async () => ({ origins: [{ origin: base, localStorage: secret ? [{ name: 'orch_page_secret', value: secret }] : [] }] }),
    async close() { this.closed = true; },
  });
  const log = console.log;
  console.log = () => {};
  try {
    const fresh = ctx(true, 's2');
    const good = ctx(true, 's1');
    assert.equal(await stayLoggedIn(good, base, async () => fresh), good);
    assert.equal(good.closed, false);
    for (const bad of [ctx(false, 's1'), ctx(true, null)]) {   // refused reads (403), or the page secret is gone
      assert.equal(await stayLoggedIn(bad, base, async () => fresh, 'm-signin-card.cjs'), fresh);
      assert.equal(bad.closed, true);
    }
  } finally { console.log = log; }
});

// ORCH-2363: quarantined click-throughs are out of every default run (so out of the merge queue) and run alone with
// --quarantined, nightly; the features only they cover are not asked for in a default run.
test('a default run leaves the quarantined click-throughs out, --quarantined runs only them, --only still names one', () => {
  const { pick } = require('../clickthrough/run.cjs');
  const all = ['a.cjs', 'f-x.cjs', 'q.cjs'].map(file => ({ file }));
  const parked = { 'f-x.cjs': 'ORCH-1' };
  const names = list => list.map(c => c.file);
  assert.deepEqual(names(pick(all, {}, parked)), ['a.cjs', 'q.cjs']);
  assert.deepEqual(names(pick(all, { quarantined: true }, parked)), ['f-x.cjs']);
  assert.deepEqual(names(pick(all, { only: new Set(['f-x']) }, parked)), ['f-x.cjs']);
});

test('with nothing quarantined, --quarantined picks nothing and a default run picks every click-through', () => {
  const { pick } = require('../clickthrough/run.cjs');
  const all = ['a.cjs', 'f-x.cjs'].map(file => ({ file }));
  assert.deepEqual(pick(all, { quarantined: true }, {}), []);
  assert.deepEqual(pick(all, {}, {}).map(c => c.file), ['a.cjs', 'f-x.cjs']);
});

test('a --quarantined run with nothing quarantined ends green at once, without a server or a browser', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'clickthrough', 'run.cjs'), 'utf8');
  const main = src.slice(src.indexOf('async function main()'));
  const early = main.indexOf("if (o.quarantined && !picked.length) { console.log('No click-through is quarantined.'); return 0; }");
  assert.ok(early > 0 && early < main.indexOf('browse('));
});

test('a default run does not ask for a feature only a quarantined click-through covers', () => {
  const { notQuarantined } = require('../clickthrough/run.cjs');
  const all = [{ file: 'a.cjs', covers: ['op:a', 'op:b'] }, { file: 'f-x.cjs', covers: ['op:b', 'op:x'] }];
  assert.deepEqual(notQuarantined(all, ['op:a', 'op:b', 'op:x', 'op:nobody'], { 'f-x.cjs': 'ORCH-1' }), ['op:a', 'op:b', 'op:nobody']);
});

test('the quarantine list names the flaky click-throughs, each an existing file with its ticket', () => {
  const { QUARANTINED } = require('../clickthrough/run.cjs');
  // ORCH-2427: the three of 27 Nov are back in the default run
  for (const back of ['a-board-families.cjs', 'f-sync-page.cjs', 'q-automation-repeats.cjs']) assert.ok(!QUARANTINED[back], back);
  for (const [file, ticket] of Object.entries(QUARANTINED)) {
    assert.match(ticket, /^ORCH-\d+$/, `${file} names its ticket`);
    assert.ok(fs.existsSync(path.join(__dirname, '..', 'clickthrough', 'features', file)), `${file} exists`);
  }
});

// ORCH-3515: a lane whose start hung in its sign-in held a whole part until the job's 15 minutes ran out.
const { startLane } = require('../clickthrough/run.cjs');
const fakeServer = name => ({ name, stopped: 0, stop() { this.stopped++; } });

test('a lane whose sign-in hangs stops that server and starts a fresh one, once', async () => {
  const made = [], said = [];
  let n = 0;
  const lane = await startLane('browser', {
    serve: async () => { const s = fakeServer(`s${++n}`); made.push(s); return s; },
    signIn: async (b, srv) => (srv.name === 's1' ? new Promise(() => {}) : { ctx: srv.name }),
    limit: 30, log: l => said.push(l),
  });
  assert.equal(lane.srv.name, 's2');
  assert.deepEqual(lane.ctx, { ctx: 's2' });
  assert.equal(made[0].stopped, 1);
  assert.equal(made[1].stopped, 0);
  assert.match(said.join('\n'), /the sign-in took longer than 0s and was stopped\): starting a fresh one/);
});

test('a lane that fails its start twice is a plain error, and no server is left running', async () => {
  const made = [];
  await assert.rejects(startLane('browser', {
    serve: async () => { const s = fakeServer('s'); made.push(s); return s; },
    signIn: async () => { throw new Error('no token'); },
    limit: 1000, log: () => {},
  }), /no token/);
  assert.equal(made.length, 2);
  assert.ok(made.every(s => s.stopped === 1));
});

test('a server that comes up only after the start limit is stopped too', async () => {
  const late = fakeServer('late');
  let n = 0;
  const lane = await startLane('browser', {
    serve: () => (++n === 1 ? new Promise(ok => setTimeout(() => ok(late), 60)) : Promise.resolve(fakeServer('quick'))),
    signIn: async () => 'ctx', limit: 20, log: () => {},
  });
  assert.equal(lane.srv.name, 'quick');
  await new Promise(ok => setTimeout(ok, 100));
  assert.equal(late.stopped, 1);
});

// ORCH-4007: a click-through run takes one host browser slot first; the holder child keeps it until the run ends.
test('browserSlot waits for the holder child to say "held", and never runs on GitHub\'s machines', async () => {
  const { browserSlot } = require('../clickthrough/run.cjs');
  let argv = null;
  const fake = (cmd, args) => {
    argv = [cmd, ...args];
    const c = new EventEmitter();
    c.stdout = new EventEmitter(); c.stderr = new EventEmitter();
    setImmediate(() => c.stdout.emit('data', 'held\n'));
    return c;
  };
  const got = await browserSlot({ spawnIt: fake, log: () => {}, env: {} });
  assert.ok(got, 'the holder child comes back once it holds the slot');
  assert.deepEqual(argv.slice(3, 5), ['hold', 'browser']);
  assert.match(argv[2], /workspace[\\/]src[\\/]orch[\\/]hostslots\.py$/);
  assert.equal(await browserSlot({ spawnIt: () => { throw new Error('must not start'); }, env: { RUNNER_ENVIRONMENT: 'github-hosted' } }), null);
  const failing = await browserSlot({ spawnIt: () => { throw new Error('no python3'); }, log: () => {}, env: {} });
  assert.equal(failing, null, 'no python3: the run goes on without a slot');
});

test('the demo workspace never holds a start back because the computer is busy (ORCH-4802)', () => {
  assert.equal(runEnv(path.join('x', 'y')).ORCH_NO_LOAD_HOLD, '1');
});

test('the played customer computer marks the throw-away home, never this computer as kept for another job (ORCH-5363)', () => {
  const dir = path.join('x', 'y');
  assert.equal(runEnv(dir).ORCH_MACHINE_DIR, path.join(dir, 'machine'));
});

test('a start that may be refused is forgiven once, and only for that reason (ORCH-4802)', async () => {
  const REFUSED = 'Failed to load resource: the server responded with a status of 422 (Unprocessable Content)';
  const page = fakePage(), rec = recorder(page, BASE);
  const refuse = text => {
    page.emit('response', { status: () => 422, url: () => BASE + '/api/act', text: async () => text,
      request: () => ({ method: () => 'POST', headers: () => ({ 'x-orch-op': 'run.start' }), postData: () => '' }) });
    page.consoleError(REFUSED);
  };
  rec.mayRefuse.set('run.start', /is prepared when a helper is free/);
  refuse('PIL-5 is prepared when a helper is free: the disk is almost full');
  await new Promise(setImmediate);
  assert.deepEqual(rec.errors, []);
  refuse('PIL-5 is prepared when a helper is free: the disk is almost full');  // a second one counts
  assert.equal(rec.errors.length, 1);
  rec.mayRefuse.set('run.start', /is prepared when a helper is free/);
  refuse('No helper is set yet');
  await new Promise(setImmediate);
  assert.match(rec.errors.at(-1), /refused for another reason: No helper/);
});

// 24 Dec: s-home-start-here left a route on the lane's context, and the sign-in of s-server-signin never came back
test('a click-through leaves no route on the context for the next one, also when it failed', async () => {
  const { runOne } = require('../clickthrough/run.cjs');
  const srv = { base: 'http://127.0.0.1:1', dir: '/tmp/x' };
  for (const [run, problems] of [[async () => {}, []], [async () => { throw new Error('broken'); }, ['broken']]]) {
    const did = [];
    const page = { on() {}, close: async () => { did.push('page closed'); } };
    const ctx = { newPage: async () => page, unrouteAll: async () => { did.push('routes off'); } };
    const r = await runOne(ctx, srv, { file: 'x.cjs', name: 'x', run }, {});
    assert.deepEqual(r.problems.map(p => p.split(' (at')[0]), problems);
    assert.deepEqual(did, ['page closed', 'routes off']);
  }
});

// 25 Dec, group #6650: f-pinned-merge had passed, its stand-in still read an /api/state answer when the page and context
// closed: "apiResponse.json: Response has been disposed" ended the whole runner, with no word on which one it was
test('an error nobody waited for fails its own click-through by name, a page closed under a stand-in only says so', async () => {
  const { runOne, lateError } = require('../clickthrough/run.cjs');
  const page = { on() {}, close: async () => {} }, ctx = { newPage: async () => page, unrouteAll: async () => {} };
  const start = (file, run = async () => {}) => runOne(ctx, { base: 'http://127.0.0.1:1', dir: '/tmp/x' }, { file, name: file, run }, {});
  const told = [], tell = (...x) => told.push(x);
  const error = (text, file) => Object.assign(new Error(text), { stack: `${text}\n    at /w/clickthrough/features/${file}:19:28` });
  const DISPOSED = 'apiResponse.json: Response has been disposed', said = [], log = l => said.push(l);
  const passed = await start('f-late.cjs'), other = await start('f-other.cjs');
  lateError(error(DISPOSED, 'f-late.cjs'), log);
  lateError(error('"route.fetch: Request context disposed.', 'f-late.cjs'), log);
  assert.deepEqual(passed.problems, []);
  assert.match(said.join(), /after f-late\.cjs: its page closed while a stand-in was at work \(at f-late\.cjs:19\)/);
  lateError(error('its stand-in is broken', 'f-late.cjs'), log, tell);
  assert.match(passed.problems.join(), /nobody waited for: its stand-in is broken \(at f-late\.cjs:19\)/);
  assert.match(said.at(-1), /^FAILED {2}f-late\.cjs: /);
  assert.deepEqual(told, [['f-late.cjs', passed.problems.at(-1)]], 'run.cjs is told too: it holds the answer');
  const during = await start('f-during.cjs', async () => lateError(error(DISPOSED, 'f-during.cjs'), log));
  assert.match(during.problems.join(), /Response has been disposed/, 'while it runs the same error counts');
  assert.deepEqual(other.problems, []);
  assert.throws(() => lateError(new Error('of the runner itself'), log), /of the runner itself/);
});

// 25 Dec, group #6555: a tab d-addon-own-kit left open when it failed took the one answer of z-update's update
test('the next click-through of a lane starts on a new context: no tab, no page state of the one before', async () => {
  const { cleanContext } = require('../clickthrough/run.cjs');
  const did = [], login = { cookies: [], origins: [] }, next = {};
  const browser = { newContext: async o => { did.push(['new', o.storageState]); return next; } };
  const old = tabs => ({ pages: () => Array(tabs).fill({}), close: async () => { did.push(['closed']); } });
  const said = [];
  assert.equal(await cleanContext(browser, old(1), login, 'd-addon-own-kit.cjs', l => said.push(l)), next);
  assert.deepEqual(did, [['closed'], ['new', login]], 'the old one is closed first, the new one keeps the login');
  assert.match(said.join(), /after d-addon-own-kit\.cjs: closed 1 tab it left open/);
  await cleanContext(browser, old(0), login, 'quiet.cjs', l => said.push(l));
  assert.equal(said.length, 1, 'nothing left open: nothing said');
});

test('after a click-through every file of the demo home is as seeded, except what the running server owns', () => {
  const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
  const { seedState, restoreSeed } = require('../clickthrough/run.cjs');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ct-home-'));
  const at = f => path.join(dir, ...f.split('/'));
  const write = (f, text) => { fs.mkdirSync(path.dirname(at(f)), { recursive: true }); fs.writeFileSync(at(f), text); };
  const read = f => (fs.existsSync(at(f)) ? fs.readFileSync(at(f), 'utf8') : null);
  try {
    const ticket = 'Pilatus/.orch/tickets/t_lunch1.json';
    write(ticket, '{"title": "Plan the team lunch"}');
    write('Pilatus/.orch/ticket-counter.json', '{"next": 5}');
    write('orch/keys/k/dashboard-sessions.json', 'old');
    const srv = { dir }, seed = seedState(srv), log = [];
    const restore = () => restoreSeed(srv, seed, 'a-middle-width.cjs', l => log.push(l), () => {});
    assert.deepEqual(restore(), [], 'nothing changed: nothing put back');
    write(ticket, '{"title": "Plan the team lunch", "status": "done"}');
    fs.rmSync(at('Pilatus/.orch/ticket-counter.json'));
    write('Pilatus/.orch/tickets/t_lunch2.json', '{"title": "Plan the team lunch on Friday"}');
    write('Pilatus/.orch/run/relay/webhook-log.json', '{"m_mid": {}}');
    const server = ['orch/keys/k/dashboard-sessions.json', 'Pilatus/.orch/run/bg/service.json', 'Pilatus/.orch/run/dashboard/last-state.gz', 'fake-agent.log'];
    for (const f of server) write(f, 'new');
    assert.deepEqual(restore(), ['put 4 files back']);
    assert.match(log.join(), /after a-middle-width\.cjs: put 4 files back/);
    assert.equal(read(ticket), '{"title": "Plan the team lunch"}');
    assert.equal(read('Pilatus/.orch/ticket-counter.json'), '{"next": 5}', 'a removed file comes back');
    assert.equal(read('Pilatus/.orch/tickets/t_lunch2.json'), null, 'a ticket it made is gone');
    assert.equal(read('Pilatus/.orch/run/relay/webhook-log.json'), null, 'the calls of its webhook are gone');
    for (const f of server) assert.equal(read(f), 'new', f + ' is the running server\'s own');
    assert.deepEqual(restore(), [], 'as seeded again');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('turning an add-on on does not stop the clock of the other lane', { skip: process.platform === 'win32' }, async () => {
  const { tools } = require('../clickthrough/run.cjs');
  const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ct-addon-'));
  try {
    fs.mkdirSync(path.join(dir, 'Pilatus'));
    fs.mkdirSync(path.join(dir, 'bin'));
    // a stand-in uv: only the add-on's own setup is slow
    fs.writeFileSync(path.join(dir, 'bin', 'uv'), '#!/bin/sh\ncase " $* " in *" addon add browse "*) sleep 1; echo ready ;; *" addon add broken "*) exit 3 ;; esac\n', { mode: 0o755 });
    const t = tools({}, { dir, base: 'http://127.0.0.1:1', ids: {} }, {});
    let ticks = 0;
    const turning = t.addonOn('browse'), clock = setInterval(() => { ticks++; }, 50);
    try { assert.equal((await turning).trim(), 'ready'); } finally { clearInterval(clock); }
    assert.ok(ticks >= 5, `the other lane's clock went on meanwhile: ${ticks} ticks`);
    await assert.rejects(t.addonOn('broken'), 'an add-on that does not turn on still fails the click-through');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

// Issue 6242: m-setup-link-door began a wait of 15 s before the reload; a reload slower than that failed it (and once
// ended the whole run), although the answer came
test('reloadFor waits for the answer from the end of the reload, however slow the reload is', async () => {
  const { tools } = require('../clickthrough/run.cjs');
  const later = ms => new Promise(done => setTimeout(done, ms));
  const page = ({ reload, answers }) => {
    const seen = new Set();
    return { seen, on: (_, f) => seen.add(f), off: (_, f) => seen.delete(f), waitForTimeout: later, waitForFunction: async () => {}, evaluate: async () => null,
      locator: () => ({ count: async () => 0, first() { return this; } }),
      reload: async () => {
        await later(reload);
        for (const [at, ms] of answers) setTimeout(() => { for (const f of seen) f({ url: () => `http://127.0.0.1:1${at}`, ok: () => true }); }, ms);
      } };
  };
  const t = p => tools(p, { dir: '/tmp/x', base: 'http://127.0.0.1:1', ids: {} }, { pages: new Set() });
  const slow = page({ reload: 1200, answers: [['/api/state', 0], ['/session/me?x=1', 100]] });
  const got = await t(slow).reloadFor('/session/me', 1);
  assert.equal(got.url(), 'http://127.0.0.1:1/session/me?x=1');
  assert.equal(slow.seen.size, 0, 'it stops listening');
  const never = page({ reload: 0, answers: [['/api/state', 0]] });
  await assert.rejects(t(never).reloadFor('/session/me', 0.1), /did not ask \/session\/me/);
  assert.equal(never.seen.size, 0);
});

// ORCH-6962: the lanes share one process, and a walk that runs many orch commands in a row stops it for seconds. A wait
// of 5 s on the runner's clock then ran out, although the page had closed the message after 0.2 s.
test('soon counts its seconds in the page: a runner that stood still meanwhile is no failure', async () => {
  const { tools } = require('../clickthrough/run.cjs');
  const vm = require('node:vm');
  const t = tools({ evaluate: async code => {
    const said = await vm.runInNewContext(code, { performance, setTimeout, left: 0 });
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 400);   // the other lane's commands
    return said;
  } }, { dir: '/tmp/x', base: 'http://127.0.0.1:1', ids: {} }, {});
  // eslint-disable-next-line no-undef
  await t.soon(n => left < n, 1, 'the message to close', 0.2);
  // eslint-disable-next-line no-undef
  await assert.rejects(t.soon(n => left > n, 1, 'the message to close', 0.2), /waited 0.2 s in the page for the message to close/);
});

// Issue 7588: orch's answer swaps Wait for Full page; it came between the look and the click
test('a new ticket opens on its full page also when Wait goes away before the click on it', async () => {
  const { tools } = require('../clickthrough/run.cjs');
  const pressed = [], dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'ct-hold-'));
  const hold = () => fs.readFileSync(path.join(dir, 'hold-start'), 'utf8');  // ORCH-7021: not started meanwhile
  let phase = 'writing', setup = true;
  const part = key => ({
    isVisible: async () => key === (phase === 'writing' ? 'wait' : 'full'),
    waitFor: async ({ state } = {}) => { if (state === 'detached' && setup) throw new Error('still the set-up view'); },
    click: async ({ timeout = 30000 } = {}) => {
      if (key === 'wait') { phase = 'held'; throw new Error(`locator.click: Timeout ${timeout}ms exceeded: element was detached`); }
      if (phase !== 'held') throw new Error('Full page is not there');
      pressed.push(key); setup = false;
    },
  });
  const rec = { ops: [], refusedOk: new Set(), pages: new Set() };
  const t = tools({ waitForTimeout: async () => {}, waitForFunction: async () => {}, evaluate: async () => true,
    locator: q => part(/setup-wait/.test(q) ? 'wait' : /setup-full/.test(q) ? 'full' : 'view') }, { dir, base: 'http://127.0.0.1:1', ids: {} }, rec);
  await t.act('ticket.new', async () => { assert.equal(hold(), 'on'); rec.ops.push({ op: 'ticket.new', status: 200, text: '' }); });
  assert.deepEqual(pressed, ['full']);
  assert.equal(hold(), 'off');
});

/** runLanes with a stand-in browser, server and uv: {results, secondTry} of the walks given as file -> source.
 *  `orch slow` takes 2 s and leaves slow-began and slow-ended in `marks`. */
async function standInLanes(walks) {
  const { runLanes } = require('../clickthrough/run.cjs');
  const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'ct-lanes-'));
  const was = { PATH: process.env.PATH, PW_DIR: process.env.PW_DIR };
  for (const d of ['bin', 'features', 'playwright']) fs.mkdirSync(path.join(dir, d));
  fs.writeFileSync(path.join(dir, 'bin', 'uv'), `#!/bin/sh
case " $* " in
  *server.py*) for a; do home=$port; port=$a; done   # its last words: the home and the port
    mkdir "$home/Pilatus"; echo 'ready http://127.0.0.1:1 {}'
    while read -r l; do case "$l" in token) echo 'token x' ;; end-webhooks) echo 'ended webhooks' ;; esac; done ;;
  *" orch slow "*) touch '${dir}/slow-began'; sleep 2; touch '${dir}/slow-ended' ;;
esac
`, { mode: 0o755 });
  fs.writeFileSync(path.join(dir, 'playwright', 'index.js'), `
    const any = more => new Proxy(more, { get: (o, k) => (k in o ? o[k] : k === 'then' ? undefined : async () => {}) });
    const page = () => any({ on() {} });
    const ctx = () => any({ newPage: async () => page(), pages: () => [], request: { get: async () => ({ ok: () => true }) },
      storageState: async () => ({ origins: [{ origin: 'http://127.0.0.1:1', localStorage: [{ name: 'orch_page_secret', value: 'x' }] }] }) });
    exports.chromium = { launch: async () => any({ newContext: async () => ctx() }) };`);
  const todo = Object.entries(walks).map(([file, run]) => {
    const at = path.join(dir, 'features', file);
    fs.writeFileSync(at, `const fs = require('node:fs'); const marks = ${JSON.stringify(dir)};
      const later = ms => new Promise(done => setTimeout(done, ms));
      module.exports = { name: '${file}', covers: [], ${run} };`);
    return { file, at, ...require(at) };
  });
  Object.assign(process.env, { PATH: `${path.join(dir, 'bin')}${path.delimiter}${was.PATH}`, PW_DIR: dir });
  try {
    return await runLanes(todo, { out: null, words: [] }, Date.now(), todo.length);
  } finally {
    for (const [k, v] of Object.entries(was)) if (v === undefined) delete process.env[k]; else process.env[k] = v;
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

// ORCH-6965: 'orch slow' in one lane stopped the clock of the other lane for its whole 2 s: a short wait there ran out
// although its page was ready
test('an orch command in one lane does not stop the clock of the other lane', { skip: process.platform === 'win32' }, async () => {
  const { results, secondTry } = await standInLanes({
    'a-slow.cjs': "async run({ orch }) { await later(300); orch('slow'); }",
    'b-wait.cjs': `async run({ must }) {
      let last = Date.now(), gap = 0, during = 0;
      for (const end = last + 10000; !fs.existsSync(marks + '/slow-ended') && Date.now() < end;) {
        await later(20);
        gap = Math.max(gap, Date.now() - last); last = Date.now();
        if (fs.existsSync(marks + '/slow-began')) during++;
      }
      must(gap < 1000, 'the clock stood still for ' + gap + ' ms');
      must(during > 10, 'the slow command did not run beside this one');
    }`,
  });
  assert.deepEqual(results.map(r => [r.c.file, r.problems]), [['a-slow.cjs', []], ['b-wait.cjs', []]]);
  assert.deepEqual(secondTry, [], 'green on the first try');
});

test('an error that comes after its walk answered still counts against that walk', { skip: process.platform === 'win32' }, async () => {
  const { results, secondTry } = await standInLanes({
    'a-late.cjs': `async run() {
      if (fs.existsSync(marks + '/once')) return;
      fs.writeFileSync(marks + '/once', '');
      setTimeout(() => Promise.reject(new Error('left behind')), 500);
    }`,
    'b-long.cjs': 'async run() { await later(1500); }',
  });
  assert.deepEqual(secondTry, ['a-late.cjs'], 'its first try counts as failed');
  assert.deepEqual(results.map(r => r.problems), [[], []]);
});

test('a lane that ends by itself ends the run as an error, and the other lane with it', { skip: process.platform === 'win32' }, async () => {
  await assert.rejects(standInLanes({
    'a-dies.cjs': 'async run() { process.exit(7); }',
    'b-long.cjs': 'async run() { await later(1000); }',
  }), /a lane of the click-throughs ended by itself \(exit 7\)/);
});
