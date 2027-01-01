'use strict';
// ORCH-6913: Home where another workspace asks, and Home of the workspace that asked.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, f), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs:attrs || {}, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => typeof n === 'string' ? n : (n?.children || []).map(text).join('');
const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
const part = name => read('pages/home.js').match(new RegExp('(?:const|function) ' + name + '\\b[\\s\\S]*?\\n(?=(?:const|function|//|async) ?)'))[0];
function home(all, joined = []) {
  const c = vm.createContext({h, array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), iconEl:() => '', snapshot:false, href:id => '#ticket/' + id,
    state:{groups:{joined}}, tickets:() => all, ticketOf:id => all.find(t => t.id === id), questions:t => (t.questions || []).filter(q => q.answer == null),
    window:{DashHelpers:{keyTag:() => ''}}, reviewCardOf:() => null, needAddress:id => '#review?card=' + id, answersHere:() => false});
  for (const name of ['shortQuestion', 'fullName', 'needItemRow', 'askedThere', 'needQuestionRow']) vm.runInContext(part(name), c);
  return (ticket, question) => c.needQuestionRow({ticket, question}, false);
}
const ask = 'What would you change before this ships?';

test('the asked workspace: the question, who asks about what, and Answer opens the group', () => {
  const t = {id:'t_ask001', title:'Your view: Online booking page · Build', status:'waiting', questions:[{id:'q1', kind:'relay:question', answer:null,
    text:ask + '\n\nStudio asks. Your answer goes to Studio.', request:{who:'Studio', said:ask, group:'grp_t_view01'}}]};
  const row = home([t], [{id:'grp_t_view01', asks:{ticket:t.id}}])(t.id, 'q1');
  assert.match(text(row), /^What would you change before this ships\?Studio asks · Online booking pageAnswer$/);
  assert.equal(nodes(row).find(n => n.tag === 'a').attrs.href, '#chat/grp_t_view01');
  assert.equal(nodes(home([t])(t.id, 'q1')).find(n => n.tag === 'a').attrs.href, '#ticket/t_ask001', 'no group page: its ticket');
});

test('the workspace that asked: its own decision says that Printshop was asked', () => {
  const order = {id:'t_order1', title:'Online booking page', status:'waiting', questions:[{id:'q1', answer:null, text:'Stop at build. Decide: Board layout (your taste)\nChecked: all'}]};
  const sub = {id:'t_ask001', parent:'t_order1', title:'Your view', status:'waiting', questions:[{id:'q1', answer:null, text:ask, asked_of:{ws:'ws_print00001', name:'Printshop'}}]};
  const said = all => text(home(all)('t_order1', 'q1'));
  assert.equal(said([order, sub]), 'Stop at build. Decide: Board layoutOnline booking page · Printshop was asked, no answer yetOpen to decide');
  sub.questions[0].answer = 'A bigger date field';
  assert.equal(said([order, sub]), 'Stop at build. Decide: Board layoutOnline booking pageOpen to decide');
});
