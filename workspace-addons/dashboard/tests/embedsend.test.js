const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const marker = source.slice(source.indexOf('// A shipped add-on page'));
const ORIGIN = 'http://127.0.0.1:8000';
// Plan the run / Ask for changes on a Factory draft: the dashboard sends the words as the person's message (run.send,
// proven by the page) and starts the agent when none works. Everything the handler touches is faked.
function setup({shipped = true, kind = 'page', snapshot = false, status = 'ready', ext = {factory:{role:'order'}}, results = {}} = {}) {
  const calls = {acts:[], posts:[]};
  const frameWindow = {postMessage:(m, o) => calls.posts.push([m, o])};
  const frame = {contentWindow:frameWindow};
  const tickets = [{id:'t_order01', title:'Hours page', status, ext}, {id:'t_other01', title:'Other', status:'ready', ext:{sync:{}}}];
  const ctx = {snapshot, location:{origin:ORIGIN}, array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''),
    route:() => ({kind, id:'factory'}), addons:() => [{name:'factory', shipped}], ticketOf:id => tickets.find(t => t.id === id),
    document:{querySelector:() => frame}, act:async (op, args) => { calls.acts.push([op, args]); return results[op] || {ok:true, status:200, state:op === 'run.send' ? {send_result:{id:'i_1', delivered:0, state:'none'}} : {}}; },
    addEventListener(){}, window:{orch:{toast(){}}}};
  ctx.orchFrameChan = () => 'ab'.repeat(16);  // the shown frame's per-frame code (settings.js, ORCH-186)
  ctx.navigator = {userActivation:{isActive:true}};  // the person just clicked (ORCH-186 review M2)
  vm.createContext(ctx); vm.runInContext(marker, ctx);
  return {ctx, calls, frameWindow};
}
const msg = (frameWindow, extra = {}) => ({origin:ORIGIN, source:frameWindow, data:{type:'orch.send', id:'abcdefgh1234', ticket:'t_order01', text:'Now plan the run.', ...extra}});
const plain = v => JSON.parse(JSON.stringify(v));

test('only the shown shipped add-on frame of this origin, for a ticket of its own add-on, may ask', () => {
  const {ctx, frameWindow} = setup();
  assert.equal(ctx.embedSendRequest(msg(frameWindow)).ticket, 't_order01');
  assert.equal(ctx.embedSendRequest({...msg(frameWindow), origin:'https://evil.example'}), null);
  // ORCH-186: the shown shipped frame is sandboxed (origin "null"): it must carry its per-frame code
  assert.equal(ctx.embedSendRequest({...msg(frameWindow), origin:'null'}), null);
  const coded = {...msg(frameWindow), origin:'null'}; coded.data = {...coded.data, chan:'ab'.repeat(16)};
  assert.notEqual(ctx.embedSendRequest(coded), null);
  assert.equal(ctx.embedSendRequest({...coded, data:{...coded.data, chan:'cd'.repeat(16)}}), null);
  assert.equal(ctx.embedSendRequest({...coded, source:{}}), null);  // ...and come from that frame
  assert.equal(ctx.embedSendRequest({...msg(frameWindow), source:{}}), null);
  assert.equal(ctx.embedSendRequest({...msg(frameWindow), source:null}), null);
  for (const bad of [{type:'orch.idea'}, {type:'orch.send.done'}, {id:'x'}, {ticket:'t_other01'}, {ticket:'t_zzzzzz'}, {ticket:'../x'}, {text:5}, {text:'  \n '}]) assert.equal(ctx.embedSendRequest(msg(frameWindow, bad)), null);
  let s = setup({shipped:false}); assert.equal(s.ctx.embedSendRequest(msg(s.frameWindow)), null);
  s = setup({kind:'ticket'}); assert.equal(s.ctx.embedSendRequest(msg(s.frameWindow)), null);
  s = setup({snapshot:true}); assert.equal(s.ctx.embedSendRequest(msg(s.frameWindow)), null);
  s = setup({ext:null}); assert.equal(s.ctx.embedSendRequest(msg(s.frameWindow)), null);
});

test('hidden characters go, line breaks stay', () => {
  const {ctx, frameWindow} = setup();
  assert.equal(ctx.embedSendRequest(msg(frameWindow, {text:'Change: shorter\nadd a map‮​\u0007'})).text, 'Change: shorter\nadd a map');
});

test("the click sends the person's message with the dashboard's own run.send, then starts the agent", async () => {
  const {ctx, calls, frameWindow} = setup();
  await ctx.sendEmbedMessage(ctx.embedSendRequest(msg(frameWindow)));
  assert.deepEqual(plain(calls.acts), [['run.send', {ticket:'t_order01', text:'Now plan the run.'}], ['run.start', {ticket:'t_order01'}]]);
  assert.deepEqual(plain(calls.posts), [[{type:'orch.send.done', ticket:'t_order01', delivered:false, queued:true, started:true, busy:false, id:'abcdefgh1234'}, '*']]);  // the frame is sandboxed (opaque origin): sent to that frame only
});

test('an agent already working gets the message without a second start', async () => {
  const {ctx, calls, frameWindow} = setup({status:'active', results:{'run.send':{ok:true, status:200, state:{send_result:{id:'i_9', delivered:0, state:'working'}}}}});
  await ctx.sendEmbedMessage(ctx.embedSendRequest(msg(frameWindow)));
  assert.deepEqual(calls.acts.map(a => a[0]), ['run.send']);
  assert.equal(calls.posts[0][0].type, 'orch.send.done');
});

test('a refused send (no page session: watch-only) starts nothing and tells the page why', async () => {
  const {ctx, calls, frameWindow} = setup({results:{'run.send':{ok:false, status:403, text:'Sign in to do this: run orch login in your own terminal, or click Open dashboard in the orch menu.'}}});
  await ctx.sendEmbedMessage(ctx.embedSendRequest(msg(frameWindow)));
  assert.deepEqual(calls.acts.map(a => a[0]), ['run.send']);
  assert.deepEqual(plain(calls.posts), [[{type:'orch.send.failed', error:'Sign in to do this: run orch login in your own terminal, or click Open dashboard in the orch menu.', id:'abcdefgh1234'}, '*']]);  // the frame is sandboxed (opaque origin): sent to that frame only
});

test('too long is refused before any act; a second click while sending sends once', async () => {
  let s = setup();
  await s.ctx.sendEmbedMessage(s.ctx.embedSendRequest(msg(s.frameWindow, {text:'x'.repeat(2001)})));
  assert.equal(s.calls.acts.length, 0); assert.equal(s.calls.posts[0][0].type, 'orch.send.failed');
  s = setup();
  const req = s.ctx.embedSendRequest(msg(s.frameWindow));
  await Promise.all([s.ctx.sendEmbedMessage(req), s.ctx.sendEmbedMessage(req)]);
  assert.equal(s.calls.acts.filter(a => a[0] === 'run.send').length, 1);
});

test('"Sent" needs orch to say delivered or queued: a bare 200 is an error and starts nothing', async () => {
  for (const state of [{}, {send_result:{id:null, delivered:0, state:'idle'}}, {send_result:{id:'', delivered:'2'}}]) {
    const {ctx, calls, frameWindow} = setup({results:{'run.send':{ok:true, status:200, state}}});
    await ctx.sendEmbedMessage(ctx.embedSendRequest(msg(frameWindow)));
    assert.equal(calls.posts[0][0].type, 'orch.send.failed');
    assert.match(calls.posts[0][0].error, /did not confirm/);
    assert.deepEqual(calls.acts.map(a => a[0]), ['run.send']);
  }
});

test('delivered into the idle live session: done with delivered, no second start while Working', async () => {
  const {ctx, calls, frameWindow} = setup({status:'active', results:{'run.send':{ok:true, status:200, state:{send_result:{id:'i_2', delivered:1, state:'idle'}}}}});
  await ctx.sendEmbedMessage(ctx.embedSendRequest(msg(frameWindow)));
  assert.deepEqual(plain(calls.posts[0][0]), {type:'orch.send.done', ticket:'t_order01', delivered:true, queued:true, started:false, busy:true, id:'abcdefgh1234'});
  assert.deepEqual(calls.acts.map(a => a[0]), ['run.send']);
});

test('a start that waits in line says a helper is busy; a refused start does not (ORCH-5116)', async () => {
  for (const queued of [true, false]) {
    const {ctx, calls, frameWindow} = setup({results:{'run.start':{ok:false, status:422, text:'x', queued}}});
    await ctx.sendEmbedMessage(ctx.embedSendRequest(msg(frameWindow)));
    assert.equal(calls.posts[0][0].started, false);
    assert.equal(calls.posts[0][0].busy, queued);
  }
});

test('no extra run.start when a live session holds the words (only state "none" starts one)', async () => {
  for (const send_result of [{id:'i_3', delivered:0, state:'idle'}, {id:'i_4', delivered:0, state:'working'}, {id:'i_5', delivered:1, state:'idle'}]) {
    const {ctx, calls, frameWindow} = setup({status:'ready', results:{'run.send':{ok:true, status:200, state:{send_result}}}});
    await ctx.sendEmbedMessage(ctx.embedSendRequest(msg(frameWindow)));
    assert.deepEqual(calls.acts.map(a => a[0]), ['run.send'], JSON.stringify(send_result));
    assert.equal(calls.posts[0][0].type, 'orch.send.done');
  }
});


// ORCH-186 review M2: nothing is done for a script alone, only right after the person's click.
test('without a click of the person nothing is sent or started', async () => {
  const {ctx, calls, frameWindow} = setup();
  ctx.navigator.userActivation.isActive = false;
  await ctx.sendEmbedMessage(ctx.embedSendRequest(msg(frameWindow)));
  assert.equal(JSON.stringify(calls).includes('"orch.send.failed"'), true);
  assert.equal((calls.acts || []).length, 0);
});
