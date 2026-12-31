// ORCH-3569: a browser with an old or ended session stayed on "Still loading" for good after a dashboard restart.
// A 401 opens the sign-in at once (whatever its words), and a late state asks whether this browser is still signed in.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const app = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');
const from = app.indexOf('function toSignIn('), to = app.indexOf('function dialog(');
assert.ok(from >= 0 && to > from, 'the slice of app.js this test runs is still there');
const part = app.slice(from, to);

function context(answers, {state = null} = {}) {
  const calls = [], timers = [];
  const els = {connection:{hidden:true, dataset:{}}, 'side-menu':{removeAttribute:k => calls.push('busy-off:' + k)}};
  const ctx = {
    state, snapshot:false, signedOut:false, fetching:false, writing:0, mutation:0, refreshAgain:false, served:null, saving:new Map(), savedOver:false, wantFull:false,
    lastFetch:0, lastOk:0, calls, timers,
    main:{replaceChildren:() => calls.push('main-cleared')},
    document:{getElementById:id => els[id] || null},
    window:{orchQuiet:() => false, orchLogin:{showLogin:() => calls.push('sign-in')}, DashHelpers:{}, DiagTrail:null},
    fetch:url => { calls.push('fetch:' + url.split('?')[0]); const a = answers[url.split('?')[0]]; return a instanceof Promise ? a : Promise.resolve(a); },
    setTimeout:(fn, ms) => { timers.push({fn, ms}); return timers.length; },
    clearTimeout:() => {},
    connectionNotice:(c, had, kind) => { c.hidden = false; c.dataset.kind = kind; calls.push('notice:' + kind); },
    slowNote:(key, note) => calls.push('slow:' + key + ':' + (note ? 'on' : 'off')),
    holdChanges:() => {}, paintUpdated:() => {}, noteBoot:() => {}, noteOld:() => false, oldChanged:false, accept:next => { ctx.state = next; calls.push('accepted'); },
  };
  ctx.els = els;
  vm.createContext(ctx);
  vm.runInContext(part + '\nthis.refresh = refresh; this.toSignIn = toSignIn; this.get = () => ({signedOut, state});', ctx);
  return ctx;
}

test('a 401 on the state opens the sign-in at once, with any words, and clears the loading shapes', async () => {
  const ctx = context({'/api/state': {status:401, ok:false, text:async () => 'Unauthorized'}});
  await ctx.refresh();
  assert.ok(ctx.calls.includes('sign-in'));
  assert.ok(ctx.calls.includes('main-cleared'));
  assert.equal(ctx.els.connection.hidden, true);
  assert.equal(ctx.get().signedOut, true);
  ctx.calls.length = 0;
  await ctx.refresh();  // signed out: no more polls
  assert.deepEqual(ctx.calls, []);
});

test('a late state asks /session/me; a 401 there opens the sign-in instead of an endless Still loading', async () => {
  let never;
  const ctx = context({'/api/state': new Promise(r => { never = r; }), '/session/me': {status:401, ok:false}});
  const pending = ctx.refresh();
  const late = ctx.timers.find(t => t.ms === 4000);
  assert.ok(late, 'the Still loading timer is set');
  late.fn();
  assert.ok(ctx.calls.includes('notice:slow'));
  await new Promise(r => setImmediate(r));
  assert.ok(ctx.calls.includes('fetch:/session/me'));
  assert.ok(ctx.calls.includes('sign-in'));
  assert.equal(ctx.els.connection.hidden, true, 'Still loading is gone');
  never({status:200, ok:true, headers:{get:() => null}, json:async () => ({rev:'r1', tickets:[]})});
  await pending;
  assert.ok(!ctx.calls.includes('accepted'), 'a state that comes after all does not paint under the sign-in');
});

test('a late state for a browser that is still signed in keeps waiting (no sign-in)', async () => {
  let done;
  const ctx = context({'/api/state': new Promise(r => { done = r; }), '/session/me': {status:200, ok:true}});
  const pending = ctx.refresh();
  ctx.timers.find(t => t.ms === 4000).fn();
  await new Promise(r => setImmediate(r));
  assert.ok(!ctx.calls.includes('sign-in'));
  done({status:200, ok:true, headers:{get:() => null}, json:async () => ({rev:'r1', tickets:[]})});
  await pending;
  assert.ok(ctx.calls.includes('accepted'));
});

test('a late check and then the refused state open the sign-in once', async () => {
  let refuse;
  const ctx = context({'/api/state': new Promise(r => { refuse = r; }), '/session/me': {status:401, ok:false}});
  const pending = ctx.refresh();
  ctx.timers.find(t => t.ms === 4000).fn();
  await new Promise(r => setImmediate(r));
  refuse({status:401, ok:false, text:async () => 'Sign in to do this'});
  await pending;
  assert.equal(ctx.calls.filter(c => c === 'sign-in').length, 1);
});

test('no late check where nobody signs in', async () => {
  let done;
  const ctx = context({'/api/state': new Promise(r => { done = r; }), '/session/me': {status:401, ok:false}});
  ctx.window.orchLogin.available = () => false;
  const pending = ctx.refresh();
  ctx.timers.find(t => t.ms === 4000).fn();
  await new Promise(r => setImmediate(r));
  assert.ok(!ctx.calls.includes('fetch:/session/me') && !ctx.calls.includes('sign-in'));
  done({status:200, ok:true, headers:{get:() => null}, json:async () => ({rev:'r1', tickets:[]})});
  await pending;
});
