'use strict';
// ORCH-4383 (owner picked look A): what the sandbox stopped the helper at, one card with Allow for this ticket per place,
// and what is allowed with Take back.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];
const buttons = n => nodes(n).filter(x => x.tag === 'button');

function page({snapshot = false, answer = {ok:true}, whole = null} = {}) {
  const calls = [], toasts = [];
  const c = {h, snapshot, calls, toasts, render() {}, array:x => Array.isArray(x) ? x : [], clean:x => String(x ?? ''),
    name:x => String(x || '').replace(/^human:/, ''), time:() => '12:31',
    questions:t => t.questions.filter(q => q.answer == null),
    loadFullTicket:async () => whole,
    ticketButton:(label, cls, click, attrs = {}) => ({...h('button', {className:'btn ' + cls, ...attrs}, label), onclick:click}),
    act:async (op, args) => { calls.push(JSON.parse(JSON.stringify({op, args}))); return answer; },
    window:{orch:{toast:(...x) => toasts.push(x)}}};
  vm.createContext(c);
  vm.runInContext(src.slice(src.indexOf('// A folder comes and goes'), src.indexOf('// ORCH-4722: what the person should know')) + ';this.ask = sandboxAsk;', c);
  return c;
}
const ticket = (stopped, allowed = []) => ({id:'t_a00001', revision:4, status:'waiting', sandbox:{stopped, allowed},
  questions:[{id:'q1', kind:'sandbox:allow', digest:'newer'}, {id:'q2', kind:'sandbox:allow', digest:'newer'}, {id:'q3', text:'Which one?'}]});
const FOLDER = {question:'q1', kind:'folder', what:'/Users/anna/Pictures/Shop photos', shown:'Pictures/Shop photos', why:'Two photos.', state:'ok', digest:'d1'};
const ADDRESS = {question:'q2', kind:'address', what:'photos.example.com', shown:'photos.example.com', why:'Cover pictures.', state:'ok', digest:'d2'};

test('one card for all places; each is allowed on its own, with the digest the page showed', async () => {
  const c = page(), t = ticket([FOLDER, ADDRESS]), card = c.ticketStopped(t);
  assert.match(text(card), /use these for this ticket\?orch stopped it at 2 places/);
  assert.match(text(card), /Folder “Shop photos”Pictures\/Shop photos · look only, it can’t change or delete anything · opens when the helper starts next/);
  assert.match(text(card), /Address photos\.example\.comInternet · what the helper knows from this ticket can also be sent there/);
  await buttons(card)[2].onclick();
  await buttons(card)[1].onclick();
  assert.deepEqual(c.calls, [
    {op:'answer', args:{ticket:'t_a00001', question:'q2', digest:'d2', answer:'Allow for this ticket'}},
    {op:'answer', args:{ticket:'t_a00001', question:'q1', digest:'d1', answer:"Don't allow"}}]);
  assert.deepEqual(t.questions.map(q => c.ask(t, q)), [true, true, false], 'the plain question card shows only the other one');
});
test('a folder that is gone, never opens or has changed words has no Allow', () => {
  const words = x => buttons(page().ticketStopped(ticket([{...FOLDER, ...x}]))).map(text);
  assert.deepEqual(words({state:'gone'}), ['Check again', 'Don’t allow']);
  assert.deepEqual(words({state:'never', note:'Holds keys.'}), ['OK, hide this']);
  const c = page(), card = c.ticketStopped(ticket([{question:'q1', state:'changed'}]));
  assert.deepEqual(buttons(card).map(text), ['OK, hide this']);
});
test('a refused Allow looks again, and what it found stands until the ticket changes', async () => {
  const t = ticket([FOLDER]), c = page({answer:{ok:false, text:'orch can’t find this folder.'}, whole:{revision:4, sandbox:{stopped:[{...FOLDER, state:'gone'}], allowed:[]}}});
  await buttons(c.ticketStopped(t))[0].onclick();
  assert.deepEqual(c.toasts[0], ['orch can’t find this folder.', 'error']);
  assert.equal(text(buttons(c.ticketStopped(t))[0]), 'Check again');
  assert.equal(text(buttons(c.ticketStopped({...t, revision:5}))[0]), 'Allow for this ticket');
});
test('what is allowed has Take back; a shared copy and a finished ticket show neither', async () => {
  const held = [{...FOLDER, by:'human:Anna', at:'2026-12-28T12:31:00Z'}], c = page(), box = c.ticketAllowed(ticket([], held));
  assert.match(text(box), /^Allowed for this ticketEnds when the ticket is doneFolder “Shop photos”Pictures\/Shop photos · look only · allowed by Anna, 12:31Take back$/);
  await buttons(box)[0].onclick();
  assert.deepEqual(c.calls, [{op:'answer.take_back', args:{ticket:'t_a00001', question:'q1'}}]);
  assert.equal(page({snapshot:true}).ticketAllowed(ticket([], held)), null);
  assert.equal(page({snapshot:true}).ticketStopped(ticket([FOLDER])), null);
  assert.equal(c.ticketStopped({...ticket([FOLDER]), status:'done'}), null);
  assert.equal(c.ticketStopped(ticket([])), null);
});
