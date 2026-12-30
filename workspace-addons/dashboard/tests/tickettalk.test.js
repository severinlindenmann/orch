// ORCH-238: "Add to this ticket" on the ticket page. The files go on the ticket first (ticket.attach), then the helper is
// told (run.send; run.start when nothing is on the ticket; the same in Review, ORCH-4701). Everything the code touches is faked.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const start = source.indexOf('// ORCH-238 (owner, 17 Nov)'), end = source.indexOf('async function ticketSendChanges');
const part = source.slice(start, end);
const plain = v => JSON.parse(JSON.stringify(v));

function setup({status = 'active', alive = true, snapshot = false, results = {}} = {}) {
  const acts = [];
  const tickets = [{id:'t_talk0001', title:'Fix the toolbar', status}];
  const ctx = {snapshot, mounts:new Map(), artifactData:new Map(), state:{runs:{t_talk0001:{running:alive}}}, array:v => Array.isArray(v) ? v : [],
    ticketOf:id => tickets.find(t => t.id === id), render(){},
    h:(tag, attrs, ...kids) => ({tag, attrs, kids}),
    act:async (op, args) => {
      acts.push([op, args]);
      if (results[op]) return results[op];
      return {ok:true, status:200, state:op === 'run.send' ? {send_result:alive ? {id:'p_1', delivered:1, state:'idle'} : {id:'p_1', delivered:0, state:'none'}} : {}};
    },
    window:{DashHelpers:{helperAlive:(t, run) => !!run?.running, scrubText:s => s}}};
  vm.createContext(ctx); vm.runInContext(part, ctx);
  return {ctx, acts};
}
const shot = {name:'Screenshot 14-02.png', size:10, type:'image/png', url:'data:image/png;base64,iVBORw0KGgo='};
const log = {name:'feedback.md', size:5, type:'text/markdown', url:'data:text/markdown;base64,aGVsbG8='};

test('the helper is told the words and the files by name', () => {
  const {ctx} = setup();
  assert.equal(ctx.ticketTalkText('The save button is cut off', []), 'The save button is cut off');
  assert.equal(ctx.ticketTalkText('  See these  ', ['a.png', 'b.md']), 'See these\n\nI added 2 files to this ticket: a.png, b.md. Read them first.');
  assert.equal(ctx.ticketTalkText('', ['a.png']), 'I added a file to this ticket: a.png. Read it and carry on.');
  // long names never push the message over run.send's limit
  const long = ctx.ticketTalkText('x'.repeat(1500), Array.from({length:10}, (_, i) => 'n'.repeat(200) + i + '.png'));
  assert.ok(long.length <= 2000, long.length);
  assert.match(long, /I added 10 files to this ticket\. Read them first\.$/);
});

test('ORCH-1755: a helper without a ticket is told the folder its files are in', () => {
  const {ctx} = setup();
  assert.equal(ctx.ticketTalkText('Look', ['a.png'], '.orch/tickets/t_mgr001/artifacts'), 'Look\n\nI added a file to .orch/tickets/t_mgr001/artifacts: a.png. Read it first.');
});

test('files land on the ticket first, then a working helper gets the message', async () => {
  const {ctx, acts} = setup();
  const result = await ctx.ticketTalkSend('t_talk0001', {text:'User feedback, round 2', files:[shot, log]});
  assert.deepEqual(plain(acts), [
    ['ticket.attach', {ticket:'t_talk0001', files:[{name:'Screenshot 14-02.png', data:'iVBORw0KGgo='}, {name:'feedback.md', data:'aGVsbG8='}]}],
    ['run.send', {ticket:'t_talk0001', text:'User feedback, round 2\n\nI added 2 files to this ticket: Screenshot 14-02.png, feedback.md. Read them first.'}]]);
  // said: the words as sent, so the Focus chat can show them (and their files) at once (ORCH-695)
  assert.deepEqual(plain(result), {ok:true, said:'User feedback, round 2\n\nI added 2 files to this ticket: Screenshot 14-02.png, feedback.md. Read them first.', text:'Sent. The helper reads it now.'});
});

test('with no helper on the ticket the message is queued and a helper starts', async () => {
  const {ctx, acts} = setup({status:'ready', alive:false});
  const result = await ctx.ticketTalkSend('t_talk0001', {text:'Go on', files:[]});
  assert.deepEqual(plain(acts).map(a => a[0]), ['run.send', 'run.start']);
  assert.equal(result.ok, true);
  assert.equal(result.text, 'Sent. A helper starts and reads it first.');
});

test('ORCH-3531: the box is free once the message is saved; a start that does not go says so afterwards', async () => {
  let finish;
  const toasts = [];
  const {ctx, acts} = setup({status:'ready', alive:false});
  ctx.window.orch = {toast:(text, kind) => toasts.push([text, kind])};
  ctx.act = async (op, args) => {
    acts.push([op, args]);
    if (op === 'run.start') return new Promise(res => { finish = res; });  // a start that takes seconds
    return {ok:true, status:200, state:{send_result:{id:'p_1', delivered:0, state:'none'}}};
  };
  const result = await ctx.ticketTalkSend('t_talk0001', {text:'Go on', files:[]});
  assert.equal(result.text, 'Sent. A helper starts and reads it first.');  // answered while the start still runs
  assert.deepEqual(plain(acts).map(a => a[0]), ['run.send', 'run.start']);
  assert.deepEqual(toasts, []);
  finish({ok:false, status:422, text:'The tool is not signed in.'});
  await new Promise(res => setImmediate(res));
  assert.deepEqual(toasts, [['Saved on the ticket. Start the helper to go on.', 'info']]);
});

test('a busy helper keeps the message for later, without a second start', async () => {
  const {ctx, acts} = setup({results:{'run.send':{ok:true, status:200, state:{send_result:{id:'p_2', delivered:0, state:'working'}}}}});
  const result = await ctx.ticketTalkSend('t_talk0001', {text:'Also this', files:[]});
  assert.deepEqual(plain(acts).map(a => a[0]), ['run.send']);
  assert.equal(result.text, 'Sent. The helper reads it when it finishes what it is doing.');
});

test('ORCH-4701: a message on a ticket in Review reaches the helper and never sends the ticket back (its own button does)', async () => {
  const {ctx, acts} = setup({status:'review'});
  const result = await ctx.ticketTalkSend('t_talk0001', {text:'Two more points', files:[shot]});
  assert.deepEqual(plain(acts).map(a => a[0]).slice(0, 2), ['ticket.attach', 'run.send']);
  assert.ok(!acts.some(a => a[0] === 'ticket.changes'));
  assert.equal(acts[1][1].text, 'Two more points\n\nI added a file to this ticket: Screenshot 14-02.png. Read it first.');
  assert.equal(result.ok, true);
});

test('a refused file sends nothing and keeps the draft', async () => {
  const {ctx, acts} = setup({results:{'ticket.attach':{ok:false, status:422, text:'x.pdf: only text files and pictures can be added.'}}});
  const result = await ctx.ticketTalkSend('t_talk0001', {text:'See file', files:[shot]});
  assert.deepEqual(plain(acts).map(a => a[0]), ['ticket.attach']);
  assert.deepEqual(plain(result), {ok:false, text:'x.pdf: only text files and pictures can be added.'});
});

test('files on the ticket but the message refused: the text stays, the files are not added twice', async () => {
  const {ctx} = setup({results:{'run.send':{ok:false, status:422, text:'That message is too long.'}}});
  const result = await ctx.ticketTalkSend('t_talk0001', {text:'See file', files:[shot]});
  assert.equal(result.ok, false);
  assert.equal(result.dropFiles, true);
  assert.match(result.text, /^The files are on the ticket, but the helper was not told: That message is too long\.$/);
});

test('orch unreachable says so in plain words', async () => {
  const {ctx} = setup({results:{'run.send':{ok:false, status:0, text:''}}});
  const result = await ctx.ticketTalkSend('t_talk0001', {text:'Hi', files:[]});
  assert.deepEqual(plain(result), {ok:false, dropFiles:false, text:"Can't reach orch. Nothing was sent; try again in a moment."});
});
