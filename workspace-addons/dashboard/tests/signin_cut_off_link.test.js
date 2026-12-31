// ORCH-4883: a sign-in link whose code is cut off, too long or has other characters left the page on "Loading…" for
// good: session.js did not take it and login.js left it to session.js. Both real scripts run here, as on the page.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const session = fs.readFileSync(path.join(web, 'session.js'), 'utf8');
const login = fs.readFileSync(path.join(web, 'login.js'), 'utf8');

const BAD = {'too short': 'abc', 'longer than 64': 'a'.repeat(70), 'other characters': 'abc.def%20ghi'};
const DID_NOT_WORK = /^This sign-in link did not work\. Part of it may be missing/;
const wait = () => new Promise(r => setTimeout(r, 30));

// signedIn: what the server says about this browser; password: the workspace's door asks for name and password
async function open(hash, {signedIn = false, password = false, me = {login:'link'}, meStatus = 0} = {}) {
  const asked = [], doors = [], listeners = {};
  const answer = (status, body) => ({status, ok:status < 400, text:async () => body, json:async () => body, clone() { return this; }});
  const location = {hash, pathname:'/', search:'', origin:'http://127.0.0.1:1', href:'http://127.0.0.1:1/', reload() {}};
  const node = (kind, o) => ({kind, notice:o.notice, dataset:{}, remove() { doors.splice(doors.indexOf(this), 1); }});
  const store = () => { const kept = {}; return {getItem:k => kept[k] ?? null, setItem:(k, v) => { kept[k] = v; }, removeItem:k => { delete kept[k]; }}; };
  const ctx = {
    location, URL, Headers, Request, setTimeout, CustomEvent:class {}, dispatchEvent() {},
    history:{replaceState:(_s, _t, url) => { location.hash = url.includes('#') ? url.slice(url.indexOf('#')) : ''; }},
    localStorage:store(), sessionStorage:store(),
    document:{readyState:'complete', currentScript:null, documentElement:{hasAttribute:a => !signedIn && a === 'data-signin-only'},
      body:{append:n => doors.push(n)}, getElementById:() => null, querySelectorAll:() => []},
    addEventListener:(name, fn) => { listeners[name] = listeners[name] || fn; },
    UI:{doorLogin:o => node('card', o), doorPassword:o => node('password', o)},
    fetch:async url => {
      asked.push(url);
      if (url === '/session') return answer(403, 'This sign-in link was already used or has ended. Sign in again.');
      if (url === '/session/me' && meStatus) return answer(meStatus, 'Server error');
      if (url === '/session/me') return signedIn ? answer(200, me) : answer(401, 'Sign in to see this.');
      if (url === '/signin/door') return answer(200, {password});
      throw new Error('not expected: ' + url);
    },
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(session, ctx);
  vm.runInContext(login, ctx);
  await wait();
  const paste = async next => {
    const ev = {stopped:false, stopImmediatePropagation() { this.stopped = true; }};
    location.hash = next;
    listeners.hashchange(ev);
    await wait();
    return ev;
  };
  return {asked, doors, location, paste};
}

for (const [what, code] of Object.entries(BAD)) {
  test(`a code that is ${what}: the sign-in page says the link did not work`, async () => {
    const p = await open('#launch=' + code);
    assert.equal(p.doors.length, 1);
    assert.match(p.doors[0].notice, DID_NOT_WORK);
    assert.equal(p.location.hash, '', 'the code leaves the address bar');
    assert.ok(!p.asked.includes('/session'), 'a broken code is never sent');
  });

  test(`a code that is ${what}: the password sign-in says it too`, async () => {
    const p = await open('#launch=' + code, {password:true});
    assert.deepEqual(p.doors.map(d => d.kind), ['password']);
    assert.match(p.doors[0].notice, DID_NOT_WORK);
  });

  test(`a code that is ${what}: a signed-in browser keeps its dashboard`, async () => {
    const p = await open('#ticket/ORCH-1&launch=' + code, {signedIn:true});
    assert.equal(p.doors.length, 0);
    assert.equal(p.location.hash, '#ticket/ORCH-1');
  });
}

test('a bad link pasted into an open tab: signed in nothing changes, signed out the line shows', async () => {
  const inside = await open('#home', {signedIn:true});
  assert.equal((await inside.paste('#launch=abc')).stopped, true);  // the app never routes to "Page not found"
  assert.equal(inside.doors.length, 0);
  const outside = await open('');
  assert.ok(!outside.doors[0].notice);
  await outside.paste('#launch=abc');
  assert.equal(outside.doors.length, 1);
  assert.match(outside.doors[0].notice, DID_NOT_WORK);
});

test('a whole code the server refuses: the line shows signed out, a signed-in browser keeps its dashboard', async () => {
  const hash = '#launch=' + 'x'.repeat(43);
  for (const password of [false, true]) {
    const out = await open(hash, {password});
    assert.equal(out.doors.length, 1);
    assert.equal(out.doors[0].notice, 'This sign-in link was already used or has ended. Ask the person who sent it for a new one.');
    assert.equal((await open(hash, {password, signedIn:true})).doors.length, 0);
  }
});

test('a browser that only reads is told the link did not work', async () => {
  const p = await open('#launch=abc', {signedIn:true, me:{login:null}});
  assert.equal(p.doors.length, 1);
  assert.match(p.doors[0].notice, DID_NOT_WORK);
});

test('the server errs on who is signed in: no card over a dashboard, the sign-in page still says the line', async () => {
  assert.equal((await open('#launch=abc', {signedIn:true, meStatus:500})).doors.length, 0);
  const out = await open('#launch=abc', {meStatus:500});
  assert.match(out.doors[0].notice, DID_NOT_WORK);
});
