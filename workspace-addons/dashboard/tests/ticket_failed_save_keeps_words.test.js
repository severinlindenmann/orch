// ORCH-6592: a title, note or add-on field whose save failed (orch away, a refused change) went back to the old value
// and the typed words were gone. The box stays open with them; Enter tries again, Esc keeps the old value.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const cut = (from, to) => src.slice(src.indexOf(from), src.indexOf(to));

class Node {
  constructor(tag) { Object.assign(this, {tag, children:[], listeners:{}, dataset:{}, style:{}, value:'', isConnected:true}); }
  append(...xs) { this.children.push(...xs); }
  replaceChildren(...xs) { this.children = xs; }
  addEventListener(k, fn) { this.listeners[k] = fn; }
  setAttribute() {}
  setSelectionRange() {}
  after() {}
  focus() {}
}
const tick = () => new Promise(r => setTimeout(r, 5));

function setup(field, answers) {
  const sent = [], toasts = [], locks = new Set(), host = new Node('span'), page = {};
  const t = {id:'t_one', owner:'Anna', title:'Old title', note:'Old note', revision:3, ext:{crm:{customer:'Old customer'}}};
  host.dataset.key = 'inline-' + field + '-t_one';
  const answer = async a => { sent.push(a); return answers.shift(); };
  const c = vm.createContext({
    MULTILINE:['note'], FIELD_NAME:{title:'Title'}, FIELD_LABEL:{title:'title'}, propsAdding:new Map(), locks, state:{}, tickets:() => [], h:tag => new Node(tag), capitalise:x => x, name:x => x, clean:x => x,
    array:x => Array.isArray(x) ? x : [], addons:() => [{name:'crm', ticket_fields:{fields:[{key:'customer', title:'Customer', type:'text'}]}}],
    render() { c.drawn = (c.drawn || 0) + 1; }, ticketOf:() => t, el:tag => new Node(tag), button:() => new Node('button'),
    changeError:r => r.text, ownerChoices() {}, actRetry:(op, args) => answer(args()), act:(op, a) => answer(a),
    window:{orch:{toast:(...x) => toasts.push(x)}, innerHeight:800, DashHelpers:{scrubText:x => x, ownerName:x => x},
      addEventListener:(k, fn) => { page[k] = fn; }, removeEventListener:(k, fn) => { if (page[k] === fn) delete page[k]; }},
  });
  vm.runInContext(cut('async function saveAddonField', 'function liveLinkFor') + cut('async function saveField', '// A small calendar'), c);
  const open = () => field === 'customer'
    ? c.startAddonField({dataset:{ticket:'t_one', addon:'crm', field}, parentElement:host})
    : c.startInline({dataset:{ticket:'t_one', field}, parentElement:host});
  open();
  const box = () => host.children[0];
  return {host, box, sent, toasts, locks, page, open, drawn:() => c.drawn || 0,
    async press(key) { box().listeners.keydown({key, preventDefault() {}}); await tick(); },
    async leave() { box().listeners.blur(); await tick(); }};
}
const AWAY = {ok:false, status:500, text:'orch did not answer. Try again in a moment.'};

for (const field of ['title', 'note', 'customer']) {
  test('a failed save keeps the typed words in the box: ' + field, async () => {
    const s = setup(field, [AWAY, {ok:true}]);
    s.box().value = 'My new words';
    await s.press('Enter');
    assert.deepEqual(s.toasts, [[AWAY.text, 'error']]);
    assert.equal(s.box().value, 'My new words');
    assert.ok(s.locks.has(s.host.dataset.key), 'a redraw leaves the box alone');
    assert.equal(s.drawn(), 0);
    await s.press('Enter');  // again: it is saved and the box closes
    assert.equal(s.sent.length, 2);
    assert.equal(s.sent[1].value ?? s.sent[1][field], 'My new words');
    assert.equal(s.locks.size, 0);
    assert.equal(s.drawn(), 1);
    assert.deepEqual(Object.keys(s.page), [], 'nothing keeps listening');
  });
  test('Esc after a failed save keeps the old value: ' + field, async () => {
    const s = setup(field, [AWAY]);
    s.box().value = 'My new words';
    await s.leave();
    await s.press('Escape');
    assert.equal(s.sent.length, 1);
    assert.equal(s.locks.size, 0);
    assert.equal(s.drawn(), 1);
  });
  test('leaving the page frees the field: ' + field, async () => {
    const s = setup(field, [AWAY]);
    s.box().value = 'My new words';
    await s.leave();
    s.page.hashchange();  // another tab of the same ticket: the box is still there
    assert.equal(s.locks.size, 1);
    s.host.isConnected = false;
    s.page.hashchange();
    assert.equal(s.locks.size, 0);
    assert.deepEqual(Object.keys(s.page), []);
  });
}
test('a save that fails after the page was left does not hold the field', async () => {
  const s = setup('title', [AWAY]);
  s.box().value = 'My new words';
  s.host.isConnected = false;
  await s.leave();
  assert.equal(s.locks.size, 0);
});
test('the owner goes back to the saved name, as before (O-08)', async () => {
  const s = setup('owner', [AWAY]);
  s.box().value = 'Bert';
  await s.press('Enter');
  assert.deepEqual(s.toasts, [[AWAY.text, 'error']]);
  assert.equal(s.locks.size, 0);
  assert.equal(s.drawn(), 1);
});
