// Sign in to a service for the helpers (ORCH-4619): the window's steps, and the request of a shipped add-on page.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const WEB = path.join(__dirname, '../src/orch_dashboard/web/');
const SRC = ['pages/renew.js', 'pages/serversignin.js'].map(f => fs.readFileSync(WEB + f, 'utf8'));
const ID = '0123456789abcdef', LINK = 'https://login.example/authorize?state=s';

function node(tag) {
  return {tag, children:[], dataset:{}, attrs:{}, listeners:{}, hidden:false, disabled:false, value:'', open:false, className:'',
    append(...c) { this.children.push(...c.filter(x => x != null)); }, prepend(...c) { this.children.unshift(...c); },
    replaceChildren(...c) { this.children = c.filter(x => x != null); },
    setAttribute(k, v) { this.attrs[k] = String(v); }, addEventListener(t, f) { (this.listeners[t] ||= []).push(f); },
    focus() {}, click() { return Promise.all((this.listeners.click || []).map(f => f({}))); },
    showModal() { this.open = true; }, get firstChild() { return this.children[0]; },
    get all() { return [this, ...this.children.flatMap(c => typeof c === 'string' ? [] : c.all)]; },
    get text() { return [this.textContent || '', ...this.children.map(c => typeof c === 'string' ? c : c.text)].join(''); }};
}
function setup(answers, {popup = true} = {}) {
  const calls = [], timers = [], opened = [], dialogs = [], accepted = [];
  const h = (tag, attrs = {}, ...kids) => { const n = node(tag); for (const [k, v] of Object.entries(attrs)) { if (['className', 'hidden', 'id'].includes(k)) n[k] = v; else n.attrs[k] = v; } n.append(...kids.flat().map(k => typeof k === 'string' ? Object.assign(node('#text'), {textContent:k}) : k)); return n; };
  const button = (text, cls, click) => { const b = node('button'); b.textContent = text; b.className = 'btn ' + cls; b.addEventListener('click', click); return b; };
  const close = d => { d.open = false; (d.listeners.close || []).forEach(f => f()); };
  const dialog = title => { const d = node('dialog'); d.title = title; const actions = node('div'); actions.append(button('Cancel', 'ghost', () => close(d))); dialogs.push(d); return {d, actions}; };
  const fetch = async (url, opts) => {
    const body = JSON.parse(opts.body); calls.push(body);
    const a = answers(body);
    return typeof a === 'string' ? {status:422, text:async () => a} : {status:200, json:async () => ({signin_result:{name:'docs', id:ID, ...a}})};
  };
  const c = vm.createContext({h, button, dialog, fetch, snapshot:false, clean:v => String(v ?? ''), state:{settings:{ws_name:'Pilatus'}}, accept:x => accepted.push(x),
    setTimeout:f => { timers.push(f); return timers.length; }, clearTimeout() { timers.length = 0; }, JSON,
    location:{origin:'https://ws-orch.example.org'}, window:{DashHelpers:require(WEB + 'helpers.js'), orch:{close}, UI:{clock:() => '11:26'},
      open:() => { if (!popup) return null; const w = {opener:1, location:{replace:u => opened.push(u)}}; return w; }}});
  for (const s of SRC) vm.runInContext(s, c);
  const press = t => { const b = dialogs[0].all.find(n => (n.tag === 'button' || n.tag === 'a') && n.text === t); assert.ok(b, `no ${t} in: ${dialogs[0].text}`); return b.click(); };
  return {c, calls, timers, opened, dialogs, accepted, press, tick:async () => { const f = timers.splice(0); for (const x of f) await x(); await flush(); }};
}
const flush = () => new Promise(r => setImmediate(r));
const ops = calls => calls.map(c => c.op.replace('mcp.signin.', ''));

test('the page opens, the browser comes back, the person confirms the account', async () => {
  let now = {state:'link', link:LINK};
  let finished = 0;
  const s = setup(b => b.op.endsWith('keep') ? {state:'done'} : now);
  s.c.serverSignin({name:'docs', label:'Migros Online', ticket:'ORCH-12'}, {done:() => finished++});
  await flush();
  const d = s.dialogs[0];
  assert.equal(d.title, 'Sign in to Migros Online');
  assert.deepEqual(s.opened, [LINK]);
  assert.match(d.text, /Sign in on the Migros Online page that just opened, then come back here\./);
  assert.match(d.text, /Does the last page show an error\? That is normal\./);
  now = {state:'confirm', account:'severin@example.ch'};
  await s.tick();
  assert.match(d.text, /Is this the right account\? Helpers in Pilatus will use it\.Mseverin@example\.ch/);
  assert.equal(s.timers.length, 0);  // nothing is polled while the person decides
  await s.press('Use this account');
  await flush();
  assert.deepEqual(s.calls.at(-1), {op:'mcp.signin.keep', args:{name:'docs', id:ID}});
  assert.match(d.text, /Signed in to Migros Online\. The helper goes on with ORCH-12\./);
  assert.equal(finished, 1);
  assert.equal(s.accepted.length, 1);
  await s.press('Done');
  assert.ok(!ops(s.calls).includes('cancel'));
});

test('a pasted address: a wrong one is named, the right one goes on, it is sent once', async () => {
  let wrong = true;
  const s = setup(b => b.op.endsWith('paste') ? (wrong ? 'That is the address of another page.' : {state:'confirm'}) : {state:'link', link:LINK});
  s.c.serverSignin({name:'docs', label:'Docs'});
  await flush();
  const d = s.dialogs[0], input = () => d.all.find(n => n.tag === 'input');
  await s.press('Finish sign-in');
  assert.ok(!ops(s.calls).includes('paste'));
  assert.match(d.text, /Sign in on the other page first/);
  input().value = 'https://login.example/done';
  await s.press('Finish sign-in');
  assert.match(d.text, /another page/);
  assert.equal(input().attrs['aria-invalid'], 'true');
  await s.tick();  // the poll says "link" still: what the person typed stays
  assert.equal(input().value, 'https://login.example/done');
  wrong = false;
  input().value = ' http://127.0.0.1:1/callback?code=c&state=s ';
  await s.press('Finish sign-in');
  assert.deepEqual(s.calls.at(-1).args, {name:'docs', id:ID, value:'http://127.0.0.1:1/callback?code=c&state=s'});
  assert.match(d.text, /Did you just sign in yourself\?/);
  assert.match(d.text, /Account not shown/);
  assert.match(d.text, /Sign-in started by you at 11:26\./);
  assert.ok(d.all.find(n => n.text === 'Yes, use it').className.includes('outline'));
});

test('a browser that blocks the page gets a button for it', async () => {
  const s = setup(() => ({state:'link', link:LINK}), {popup:false});
  s.c.serverSignin({name:'docs', label:'Docs'});
  await flush();
  const a = s.dialogs[0].all.find(n => n.text === 'Open the sign-in page');
  assert.equal(a.attrs.href, LINK);
  assert.match(a.attrs.rel, /noopener/);
  await a.click();
  for (const f of s.timers.slice()) f();
  await flush();
  assert.match(s.dialogs[0].text, /Waiting for you to sign in/);
});

test('the window names the host of the sign-in page, with and without a press (ORCH-5830)', async () => {
  for (const more of [{}, {direct:true}]) for (const popup of [true, false]) {
    const s = setup(() => ({state:'link', link:LINK, host:'login.example', ...more}), {popup});
    s.c.serverSignin({name:'docs', label:'Docs'});
    await flush();
    assert.match(s.dialogs[0].text, /You sign in at login\.example\./);
  }
  const old = setup(() => ({state:'link', link:LINK}));  // an older core does not say it
  old.c.serverSignin({name:'docs', label:'Docs'});
  await flush();
  assert.doesNotMatch(old.dialogs[0].text, /You sign in at/);
});

test('Cancel ends it, Use another account starts again, a failure says why', async () => {
  let now = {state:'link', link:LINK};
  let s = setup(() => now);
  s.c.serverSignin({name:'docs'});
  await flush();
  await s.press('Cancel');
  assert.deepEqual(s.calls.at(-1), {op:'mcp.signin.cancel', args:{name:'docs', id:ID}});
  s = setup(() => now);
  s.c.serverSignin({name:'docs'});
  await flush();
  now = {state:'confirm', account:'bo@example.ch'};
  await s.tick();
  await s.press('Use another account');
  await flush();
  assert.deepEqual(s.calls.at(-1), {op:'mcp.signin.start', args:{name:'docs', at:'https://ws-orch.example.org', another:true}});
  now = {state:'failed', error:'This server answered without a sign-in: it needs none.'};
  s = setup(() => now);
  s.c.serverSignin({name:'docs'});
  await flush();
  assert.match(s.dialogs[0].text, /it needs none/);
  assert.equal(s.timers.length, 0);
});

test('an add-on page asks by name only, right after a click, from the shown shipped frame', () => {
  const source = fs.readFileSync(WEB + 'pages/ticket.js', 'utf8');
  const marker = source.slice(source.indexOf('// A shipped add-on page'));
  const posts = [], asked = [], origin = 'http://127.0.0.1:8000', win = {postMessage:m => posts.push(m)};
  let shipped = true, active = true;
  const ctx = {snapshot:false, location:{origin}, array:v => v || [], clean:v => String(v ?? ''), route:() => ({kind:'page', id:'skills'}),
    addons:() => [{name:'skills', shipped}], ticketOf:() => null, document:{querySelector:q => q.startsWith('iframe') ? {contentWindow:win} : null}, act:async () => ({}),
    get navigator() { return {userActivation:{isActive:active}}; }, addEventListener() {}, window:{orch:{toast() {}}},
    serverSignin:(item, opts) => { asked.push(JSON.parse(JSON.stringify(item))); opts.done(); }};
  vm.createContext(ctx); vm.runInContext(marker, ctx);
  const msg = (extra = {}) => ({origin, source:win, data:{type:'orch.signin', id:'abcdefgh1234', server:'migros_online', label:'Migros online', ...extra}});
  for (const bad of [{server:'../x'}, {server:'-x'}, {server:5}, {server:''}, {id:'x'}, {type:'orch.act'}]) assert.equal(ctx.embedSigninRequest(msg(bad)), null, JSON.stringify(bad));
  assert.equal(ctx.embedSigninRequest(msg({label:'a\u202eb'})).label, 'migros_online');
  ctx.runEmbedSignin(ctx.embedSigninRequest(msg()));
  assert.deepEqual(asked, [{name:'migros_online', label:'Migros online'}]);
  assert.equal(posts[0].type, 'orch.act.done');
  active = false;
  ctx.runEmbedSignin(ctx.embedSigninRequest(msg()));
  assert.equal(asked.length, 1);
  assert.equal(posts[1].type, 'orch.act.failed');
  shipped = false;
  assert.equal(ctx.embedSigninRequest(msg()), null);
});

test('Allow on a waiting service: only a click in the shown shipped page, with the version it showed', async () => {
  const source = fs.readFileSync(WEB + 'pages/ticket.js', 'utf8');
  const marker = source.slice(source.indexOf('// A shipped add-on page'));
  const posts = [], asked = [], origin = 'http://127.0.0.1:8000', win = {postMessage:m => posts.push(m)};
  let shipped = true, active = true, result = {ok:true};
  const ctx = {snapshot:false, location:{origin}, array:v => v || [], clean:v => String(v ?? ''), route:() => ({kind:'page', id:'skills'}),
    addons:() => [{name:'skills', shipped}], ticketOf:() => null, document:{querySelector:q => q.startsWith('iframe') ? {contentWindow:win} : null},
    act:async (op, args) => { asked.push(JSON.parse(JSON.stringify({op, args}))); return result; },
    get navigator() { return {userActivation:{isActive:active}}; }, addEventListener() {}, window:{orch:{toast() {}}}, serverSignin() {}};
  vm.createContext(ctx); vm.runInContext(marker, ctx);
  const msg = (extra = {}) => ({origin, source:win, data:{type:'orch.allow', id:'abcdefgh1234', server:'wiki', seen:'0123456789abcdef', ...extra}});
  for (const bad of [{server:'../x'}, {server:5}, {seen:''}, {seen:'--json'}, {seen:undefined}, {id:'x'}, {type:'orch.act'}]) assert.equal(ctx.embedAllowRequest(msg(bad)), null, JSON.stringify(bad));
  await ctx.runEmbedAllow(ctx.embedAllowRequest(msg()));
  assert.deepEqual(asked, [{op:'mcp.ok', args:{name:'wiki', seen:'0123456789abcdef'}}]);
  assert.equal(posts[0].type, 'orch.act.done');
  result = {ok:false, text:'The service changed.'};
  await ctx.runEmbedAllow(ctx.embedAllowRequest(msg()));
  assert.deepEqual([posts[1].type, posts[1].error], ['orch.act.failed', 'The service changed.']);
  active = false;
  await ctx.runEmbedAllow(ctx.embedAllowRequest(msg()));
  assert.equal(asked.length, 2);
  assert.equal(posts[2].type, 'orch.act.failed');
  shipped = false;
  assert.equal(ctx.embedAllowRequest(msg()), null);
});

test('an https way back: nothing to paste, the window goes on by itself, the start says where the page is open', async () => {
  let now = {state:'link', link:LINK, direct:true};
  const s = setup(() => now);
  s.c.serverSignin({name:'docs', label:'Docs'});
  await flush();
  assert.deepEqual(s.calls[0], {op:'mcp.signin.start', args:{name:'docs', at:'https://ws-orch.example.org'}});
  const d = s.dialogs[0];
  assert.match(d.text, /Waiting for you to sign in/);
  assert.doesNotMatch(d.text, /error|paste|phones/i);
  assert.ok(!d.all.find(n => n.tag === 'input') && !d.all.find(n => n.text === 'Finish sign-in'));
  assert.ok(d.all.find(n => n.text === 'Open the page again'));
  now = {state:'confirm', account:'bo@example.ch'};
  await s.tick();
  assert.match(d.text, /bo@example\.ch/);
  await s.press('Use another account');
  assert.deepEqual(s.calls.at(-1).args, {name:'docs', at:'https://ws-orch.example.org', another:true});
});

test('Sign in again: Home, the ticket and its chat say who waits and until when; a shared copy says nothing', () => {
  const s = setup(() => ({state:'link', link:LINK}));
  const soon = new Date(Date.now() + 200000).toISOString(), past = new Date(Date.now() - 1000).toISOString();
  const T = {id:'t_abcdef', key:'ORCH-12', title:'Order the food', status:'in_progress'};
  Object.assign(s.c, {array:v => Array.isArray(v) ? v : [], tickets:() => [T], href:id => '#ticket/' + id,
    blockedRow:(key, kind, what, why, action) => { const n = node('div'); n.append(what, ...[why].flat().filter(Boolean).map(x => typeof x === 'string' ? Object.assign(node('#text'), {textContent:x}) : x), action); return n; }});
  const row = (until, waiting = true) => ({name:'shop', label:'Migros Online', waits:[{ticket:T.id, until, waiting}]});
  s.c.state.signins = [row(soon)];
  const home = s.c.serverSigninRow(s.c.serverSignins()[0]);
  assert.match(home.text, /Migros Online needs you to sign in again\.A helper waits until 11:26: .*Order the food.*Sign in again/);
  assert.match(s.c.serverSigninNotices(T)[0].text, /The helper waits until 11:26\. After that it goes on without Migros Online\./);
  assert.match(s.c.serverSigninNotices(T, {chat:true})[0].text, /Your answer goes on as soon as you sign in\./);
  assert.equal(s.c.serverSigninNotices({...T, id:'t_other1'}).length, 0);
  assert.equal(s.c.serverSigninNotices({...T, status:'done'}).length, 0);
  s.c.state.signins = [row(past)];  // the time is over and the page was not read again yet
  assert.match(s.c.serverSigninNotices(T)[0].text, /The helper went on without it at 11:26\. Sign in, and it can use Migros Online again\./);
  assert.match(s.c.serverSigninRow(row(past)).text, /The helper went on without it/);
  s.c.snapshot = true;
  assert.equal(s.c.serverSigninNotices(T).length, 0);
});
