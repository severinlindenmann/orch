// ORCH-3569 (owner: Review slow over the private address): the first state read starts in session.js, beside the
// ~90 script files, and app.js takes that answer once instead of asking again after the last script.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const app = fs.readFileSync(path.join(web, 'app.js'), 'utf8');
const session = fs.readFileSync(path.join(web, 'session.js'), 'utf8');
const from = app.indexOf('function toSignIn('), to = app.indexOf('function dialog(');
assert.ok(from >= 0 && to > from, 'the slice of app.js this test runs is still there');
const part = app.slice(from, to);

const ok = rev => ({status:200, ok:true, headers:{get:() => null}, json:async () => ({rev, tickets:[]})});

function appContext(early) {
  const calls = [];
  const ctx = {
    state:null, snapshot:false, signedOut:false, fetching:false, writing:0, mutation:0, refreshAgain:false, wantFull:false,
    lastFetch:0, lastOk:0, calls,
    main:{replaceChildren:() => {}},
    document:{getElementById:() => ({hidden:true, dataset:{}})},
    window:{orchQuiet:() => false, orchLogin:{}, DashHelpers:{}, DiagTrail:null, orchFirstState:early},
    fetch:url => { calls.push('fetch:' + url); return Promise.resolve(ok('r-late')); },
    setTimeout:() => 1, clearTimeout:() => {},
    connectionNotice:() => calls.push('notice'), slowNote:() => {},
    holdChanges:() => {}, paintUpdated:() => {}, noteBoot:() => {}, accept:next => { ctx.state = next; calls.push('accepted:' + next.rev); },
  };
  vm.createContext(ctx);
  vm.runInContext(part + '\nthis.refresh = refresh;', ctx);
  return ctx;
}

test('the first read takes the answer session.js asked for, once; the next read asks again', async () => {
  const ctx = appContext(Promise.resolve(ok('r-early')));
  await ctx.refresh();
  assert.deepEqual(ctx.calls, ['accepted:r-early']);
  assert.equal(ctx.window.orchFirstState, null);
  await ctx.refresh();
  assert.deepEqual(ctx.calls, ['accepted:r-early', 'fetch:/api/state?have=r-early', 'accepted:r-late']);
});

test('an early read that failed is asked again at once', async () => {
  const failed = Promise.reject(new Error('offline'));
  failed.catch(() => {});
  const ctx = appContext(failed);
  await ctx.refresh();
  assert.deepEqual(ctx.calls, ['fetch:/api/state', 'accepted:r-late']);
});

function sessionRun({src = 'https://x/session.js', signinOnly = false} = {}) {
  const fetched = [];
  const ctx = {
    location:{hash:'', pathname:'/', search:'', protocol:'https:'}, history:{replaceState() {}},
    localStorage:{getItem:() => 'secret', setItem() {}}, sessionStorage:{getItem:() => '', setItem() {}, removeItem() {}},
    document:{cookie:'', currentScript:{src}, readyState:'loading', documentElement:{hasAttribute:a => signinOnly && a === 'data-signin-only'},
      addEventListener() {}},
    addEventListener() {},
    Headers, URL, Request,
  };
  ctx.window = ctx;
  ctx.fetch = (url, init) => { fetched.push([String(url), init && init.cache]); return Promise.resolve(ok('r')); };
  vm.createContext(ctx);
  vm.runInContext(session, ctx);
  return {ctx, fetched};
}

test('session.js starts the state read on the live page only', () => {
  const live = sessionRun();
  assert.deepEqual(live.fetched.map(f => f[0]), ['/api/state']);
  assert.equal(live.fetched[0][1], 'no-store');
  assert.ok(live.ctx.orchFirstState);
  assert.deepEqual(sessionRun({src:''}).fetched, [], 'a shared copy (inline scripts) asks nothing');
  assert.deepEqual(sessionRun({signinOnly:true}).fetched, [], 'the sign-in page asks nothing');
});
