// ORCH-3461 (owner picked A, 8 Dec): a parent ticket's Files tab also lists its sub-tickets' files, in the groups it
// already has, each with a "From <sub-ticket>" link; linked, never copied (each file keeps its own ticket's address).
const kitState = require('./kit_state.js');
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const startSource = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/start.js'), 'utf8');
const helpers = require('../src/orch_dashboard/web/helpers.js');

const h = (tag, attrs = {}, ...kids) => ({tag, attrs, children:kids.flat(Infinity).filter(x => x != null && x !== false), append(...more){ this.children.push(...more); },
  setAttribute(k, v){ this.attrs[k] = v; }, addEventListener(){}, focus(){}, contains(){ return false; }});
const nodes = n => typeof n === 'object' && n ? [n, ...n.children.flatMap(nodes)] : [];
const text = n => nodes(n).flatMap(x => x.children.filter(c => typeof c !== 'object')).join('');
const byKey = (tree, key) => tree.find(n => n.attrs && n.attrs['data-key'] === key);

// files: ticket id -> its result files (what /api/artifacts gives)
function page(all, files) {
  const find = id => all.find(t => t.id === id || t.key === id) || null;
  const loaded = [];
  const ctx = {repeatsAddon:() => null, window:{UI:{...kitState}, DashHelpers:helpers, orch:{toast(){}}}, document:{addEventListener(){}}, addEventListener(){}, h,
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), name:v => String(v || '').replace(/^(human|agent):/, ''), route:() => ({kind:'ticket', id:all[0].id}), render(){},
    el:(tag, cls, txt) => h(tag, {className:cls}, txt), fragment:(...kids) => h('fragment', {}, kids), button:(label, cls) => h('button', {className:cls}, label),
    card:(key, title, suffix, kids) => h('section', {'data-key':key}, title, suffix, kids), emptyRow:txt => h('p', {}, txt),
    questions:() => [], capitalise:v => v, date:() => '', dueText:() => '', time:() => '', ticketTabs:new Map(), addons:() => [], tickets:() => all, ticketOf:find,
    statusChip:() => h('span', {}, 'Working'), chip:txt => h('span', {}, txt), href:id => '#ticket/' + id, MOVE_CHOICES:[], locks:new Set(),
    fullMissing:new Set(), loadFullTicket:id => { loaded.push(id); }};
  vm.createContext(ctx); vm.runInContext(source, ctx); vm.runInContext(startSource, ctx);
  ctx.snapshot = false; ctx.state = {settings:{agents:[]}, runs:{}};
  ctx.files = files; ctx.loaded = loaded;
  vm.runInContext("inlineField = (t,f) => t[f]; agentBar = () => null; addTaskRow = () => h('form', {'data-key':'add-form'});" +
    "for (const [id, list] of Object.entries(files)) artifactData.set(id, {at:Date.now(), data:{files:list}});", ctx);
  return ctx;
}

const tree3 = () => [
  {id:'t_epic01', key:'PWS-40', title:'Decommission the old API', status:'active', checklist:[]},
  {id:'t_part01', key:'PWS-41', title:'Inventory the four targets', status:'active', parent:'t_epic01', slim:true,
    checklist:[{id:'c2', text:'Map what depends on what', done:true, evidence:[{type:'file', ref:'.orch/tickets/t_part01/evidence/deps.png', at:'2026-12-09T10:50:00Z'}]}]},
  {id:'t_sub001', key:'PWS-50', title:'Ask the owners', status:'review', parent:'t_part01', checklist:[]},
  {id:'t_drop01', key:'PWS-44', title:'Old idea', status:'dropped', parent:'t_epic01', checklist:[]},
];

test('a parent lists its sub-tickets\' files (every level below, dropped ones left out) in its own groups, each with a From link', () => {
  const all = tree3();
  const ctx = page(all, {t_epic01:[{name:'concept.png', size:10, mtime:'2026-12-08T10:26:00Z'}], t_part01:[{name:'inventory.xlsx', size:20, mtime:'2026-12-09T11:02:00Z'}],
    t_sub001:[{name:'owner-ok.pdf', size:30, mtime:'2026-12-10T15:40:00Z'}], t_drop01:[{name:'never.md', size:1}]});
  const entries = vm.runInContext('treeFileEntries(ticketOf("t_epic01"))', ctx);
  assert.deepEqual(Array.from(entries, f => f.tid + '/' + f.name).sort(),
    ['t_epic01/concept.png', 't_part01/deps.png', 't_part01/inventory.xlsx', 't_sub001/owner-ok.pdf']);
  assert.equal(vm.runInContext('ticketFileCount(ticketOf("t_epic01"))', ctx), 4, 'the tab count is what the list shows');
  const tree = nodes(ctx.detail(all[0]));
  const heads = nodes(tree.find(n => n.attrs.id === 'ticket-panel-files')).filter(n => n.attrs.className === 'files-group-h');
  assert.deepEqual(heads.map(text), ['Result3', 'Evidence for tasks1'], 'no new group: sub-ticket files sit in Result and Evidence');
  const link = byKey(tree, 'file-source-t_sub001-artifacts-owner-ok.pdf');
  assert.equal(link.attrs.href, '#ticket/t_sub001');
  assert.equal(text(link), 'From PWS-50 Ask the owners ›');
  assert.ok(byKey(tree, 'file-source-t_part01-evidence-deps.png'), 'evidence of a sub-ticket says where it is from too');
  assert.equal(byKey(tree, 'file-source-t_epic01-artifacts-concept.png'), undefined, 'the parent\'s own files have no From line');
  assert.ok(byKey(tree, 'file-item-t_sub001-artifacts-owner-ok.pdf'), 'a sub-ticket file row carries its ticket in its key');
  assert.ok(byKey(tree, 'file-item-artifacts-concept.png'), 'the parent\'s own rows keep their key');
});

test('sub-ticket files keep their own address; the search finds them by the sub-ticket', () => {
  const all = tree3();
  const ctx = page(all, {t_epic01:[], t_part01:[{name:'inventory.xlsx', size:20}], t_sub001:[], t_drop01:[]});
  const f = vm.runInContext('treeFileEntries(ticketOf("t_epic01")).find(f => f.name === "inventory.xlsx")', ctx);
  assert.equal(f.tid, 't_part01');
  assert.match(vm.runInContext('fileUrl(' + JSON.stringify(f.tid) + ', "artifacts", "inventory.xlsx")', ctx), /t=t_part01&/);
  vm.runInContext("filesUI.q = 'pws-41'", ctx);
  const s = vm.runInContext('fileSections(ticketOf("t_epic01"), treeFileEntries(ticketOf("t_epic01")))', ctx);
  assert.deepEqual(Array.from(s.sections.flatMap(x => x.files.map(y => y.name))).sort(), ['deps.png', 'inventory.xlsx']);
  vm.runInContext("filesUI.q = ''", ctx);
});

test('with the Files tab open the page reads a sub-ticket\'s whole ticket once it is a cut-short row; a saved copy shows its own files only', () => {
  const all = tree3();
  const ctx = page(all, {t_epic01:[], t_part01:[], t_sub001:[], t_drop01:[]});
  vm.runInContext('loadArtifacts = () => {}; loadSubTicketFiles(ticketOf("t_epic01"), false)', ctx);
  assert.deepEqual([...ctx.loaded], [], 'on another tab nothing of the sub-tickets is read');
  vm.runInContext('loadSubTicketFiles(ticketOf("t_epic01"), true)', ctx);
  assert.deepEqual([...ctx.loaded], ['t_part01'], 'only the slim row is read whole; a dropped one is never read');
  ctx.snapshot = true;
  assert.deepEqual(vm.runInContext('treeFileEntries(ticketOf("t_epic01")).length', ctx), 0);
});
