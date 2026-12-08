'use strict';
// ORCH-3022 (owner picked draft A): the ticket's Keys row. Names only; Remove takes a key away from this ticket through
// the one ticket.key op, and the toast's Undo keeps it for the ticket again.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const nodes = n => n && typeof n === 'object' ? [n, ...(n.children || []).flatMap(nodes)] : [];

function ctx(snapshot = false) {
  const calls = [], toasts = [];
  const c = {h, snapshot, calls, toasts,
    ticketButton:(label, cls, click, attrs = {}) => { const b = h('button', {className:'btn ' + cls, ...attrs}, label); b.onclick = click; return b; },
    act:async (op, args) => { calls.push({op, args}); return {ok:true}; },
    window:{orch:{toast:(...x) => toasts.push(x)}}};
  vm.createContext(c);
  vm.runInContext(src.slice(src.indexOf('function keysField'), src.indexOf('// Created and updated (or finished)')), c);
  return c;
}
test('the Keys row lists names only with Remove, and says how they are used', () => {
  const c = ctx();
  const row = c.keysField({id:'t_a00001', keys:['shop-hook']});
  assert.match(text(row), /^shop-hookRemoveThis ticket’s helper can use it; every use is listed in Activity\.$/);
  const remove = nodes(row).find(n => n.tag === 'button');
  assert.equal(remove.attrs['aria-label'], 'Remove the key shop-hook');
  assert.match(text(c.keysField({id:'t_a00001', keys:['a-b', 'c-d']})), /can use them;/);
  assert.equal(nodes(ctx(true).keysField({id:'t_a00001', keys:['x-y']})).filter(n => n.tag === 'button').length, 0, 'a shared copy has no Remove');
});
test('Remove sends ticket.key; the toast Undo keeps it again', async () => {
  const c = ctx();
  const remove = nodes(c.keysField({id:'t_a00001', keys:['shop-hook']})).find(n => n.tag === 'button');
  await remove.onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(c.calls[0])), {op:'ticket.key', args:{ticket:'t_a00001', name:'shop-hook'}});
  assert.equal(c.toasts[0][0], 'Key shop-hook removed from this ticket');
  await c.toasts[0][2]();
  assert.deepEqual(JSON.parse(JSON.stringify(c.calls[1])), {op:'ticket.key', args:{ticket:'t_a00001', name:'shop-hook', keep:true}});
});
