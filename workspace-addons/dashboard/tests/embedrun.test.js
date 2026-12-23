const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const marker = source.slice(source.indexOf('// A shipped add-on page'));
const ORIGIN = 'http://127.0.0.1:8000';
// Start helper on a Factory order whose helper stopped before the first draft (ORCH-5051).
function setup({shipped = true, kind = 'page', snapshot = false, clicked = true, foreign = false, result = {ok:true}} = {}) {
  const calls = {acts:[], posts:[]};
  const frameWindow = {postMessage:(m, o) => calls.posts.push([m, o])};
  const tickets = {t_aaaaaa:{id:'t_aaaaaa', status:'ready', ext:foreign ? {other:{}} : {factory:{}}}};
  const ctx = {snapshot, location:{origin:ORIGIN}, array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''),
    route:() => ({kind, id:'factory'}), addons:() => [{name:'factory', shipped}], ticketOf:id => tickets[id] || null,
    document:{querySelector:() => ({contentWindow:frameWindow})}, addEventListener(){},
    act:async (...args) => { calls.acts.push(args); return result; },
    window:{orch:{toast(){}}}, navigator:{userActivation:{isActive:clicked}}};
  vm.createContext(ctx); vm.runInContext(marker, ctx);
  return {ctx, calls, frameWindow};
}
const msg = (frameWindow, extra = {}) => ({origin:ORIGIN, source:frameWindow, data:{type:'orch.run', id:'abcdefgh1234', ticket:'t_aaaaaa', ...extra}});
const plain = v => JSON.parse(JSON.stringify(v));
const press = async opts => { const s = setup(opts); await s.ctx.startEmbedHelper(s.ctx.embedRunRequest(msg(s.frameWindow))); return plain(s.calls); };

test('only the shown shipped add-on frame may ask, for a ticket of its own', () => {
  const {ctx, frameWindow} = setup();
  assert.equal(ctx.embedRunRequest(msg(frameWindow)).ticket, 't_aaaaaa');
  assert.equal(ctx.embedRunRequest({...msg(frameWindow), origin:'https://evil.example'}), null);
  assert.equal(ctx.embedRunRequest({...msg(frameWindow), source:{}}), null);
  for (const bad of [{type:'orch.start'}, {id:'X'}, {ticket:'../x'}, {ticket:5}, {ticket:'t_zzzzzz'}]) assert.equal(ctx.embedRunRequest(msg(frameWindow, bad)), null);
  for (const o of [{shipped:false}, {kind:'ticket'}, {snapshot:true}, {foreign:true}]) { const s = setup(o); assert.equal(s.ctx.embedRunRequest(msg(s.frameWindow)), null); }
});

test('one click is the same start as Start helper on the ticket', async () => {
  const calls = await press();
  assert.deepEqual(calls.acts, [['run.start', {ticket:'t_aaaaaa'}, {quiet:true}]]);
  assert.deepEqual(calls.posts, [[{type:'orch.run.done', ticket:'t_aaaaaa', queued:false, id:'abcdefgh1234'}, '*']]);
});

test('a start in line is no failure; a refused one says why; without a click nothing starts', async () => {
  assert.deepEqual((await press({result:{ok:false, queued:true, text:'waits in line'}})).posts[0][0], {type:'orch.run.done', ticket:'t_aaaaaa', queued:true, id:'abcdefgh1234'});
  assert.deepEqual((await press({result:{ok:false, text:'The workspace is paused.'}})).posts[0][0], {type:'orch.run.failed', error:'The workspace is paused.', id:'abcdefgh1234'});
  const none = await press({clicked:false});
  assert.equal(none.acts.length, 0);
  assert.equal(none.posts[0][0].error, 'Click the button again to do this.');
});

test('two clicks at once start one helper', async () => {
  const {ctx, calls, frameWindow} = setup();
  const req = ctx.embedRunRequest(msg(frameWindow));
  await Promise.all([ctx.startEmbedHelper(req), ctx.startEmbedHelper(req)]);
  assert.equal(calls.acts.length, 1);
});
