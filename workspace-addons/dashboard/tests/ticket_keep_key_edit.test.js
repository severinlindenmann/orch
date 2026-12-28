// ORCH-4312: a ticket's title, note or done-when refused on the ticket page for one password or token keeps its box
// under the same offer as New ticket (draft A): one press keeps the value as a key for this ticket and saves the text;
// Remove it myself opens the box again with what was typed; Cancel keeps the old text.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const block = src.slice(src.indexOf('// ORCH-4312: a text refused'), src.indexOf('// A small calendar'));

class Node {
  constructor(tag, className = '', text = '') { Object.assign(this, {tag, className, textContent:text, children:[], listeners:{}, dataset:{}, value:''}); }
  append(...xs) { for (const x of xs) if (x && typeof x === 'object') x.parent = this; this.children.push(...xs); }
  replaceChildren(...xs) { for (const x of xs) if (x && typeof x === 'object') x.parent = this; this.children = xs; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(x => x !== this); }
  addEventListener(k, fn) { this.listeners[k] = fn; }
  setAttribute() {}
  focus() { this.focused = true; }
  setSelectionRange(a, b) { this.selected = [a, b]; }
  get scrollHeight() { return 0; }
  get clientHeight() { return 0; }
}
const walk = n => [n, ...(n.children || []).flatMap(walk)];
const text = n => walk(n).map(x => x.children.length ? '' : x.textContent).join(' ');

function setup(answers) {
  const acts = [], toasts = [], locks = new Set(), host = new Node('span');
  host.dataset.key = 'inline-note-t_one';
  const t = {id:'t_one', note:'Old note', revision:3};
  const c = vm.createContext({
    MULTILINE:['note'], FIELD_NAME:{note:'Note'}, FIELD_LABEL:{note:'the note'}, propsAdding:new Map(), locks, capitalise:x => x, name:x => x, clean:x => x,
    render() { c.rendered = (c.rendered || 0) + 1; }, ticketOf:() => t,
    el:(tag, cls, words) => new Node(tag, cls, words),
    button:(words, cls, fn) => { const b = new Node('button', cls, words); b.click = async () => fn(); return b; },
    changeError:r => r.text, ownerChoices() {},
    actRetry:async (op, args) => { const a = args(); acts.push([op, a]); return answers.shift(); },
    act:async (op, a) => { acts.push([op, a]); return answers.shift(); },
    window:{addEventListener() {}, removeEventListener() {}, orch:{toast:(...x) => toasts.push(x)}, innerHeight:800, DashHelpers:{scrubText:x => x}},
  });
  // saveField (the real one) sits just above this block in ticket.js
  vm.runInContext(src.slice(src.indexOf('async function saveField'), src.indexOf('// ORCH-4312: a text refused')) + block, c);
  c.startInline({dataset:{ticket:'t_one', field:'note'}, parentElement:host});
  const input = host.children[0];
  return {c, host, input, acts, toasts, locks,
    async enter(value) { input.value = value; input.listeners.keydown({key:'Enter', shiftKey:false, preventDefault() {}}); await new Promise(r => setTimeout(r, 5)); }};
}
const REFUSED = {ok:false, status:422, text:'The ticket has an API key in its note on line 2, so nothing was saved.', keepKey:'shop-hook'};
const TYPED = 'Test the hook\nhttps://shop.example.com/hook?token=Qz7Xp2mK9-vL4zR8sT-Wn5d';

test('a refused note keeps the box under the offer; one press sends keep_key and saves', async () => {
  const s = setup([REFUSED, {ok:true}]);
  await s.enter(TYPED);
  assert.match(text(s.host), /so nothing was saved\./);
  assert.match(text(s.host), /The text says \[key shop-hook\] instead, and this ticket’s helper can use it\./);
  assert.ok(s.locks.has('inline-note-t_one'), 'the box stays locked: a redraw does not drop the offer');
  assert.equal(s.toasts.length, 0, 'no error toast beside it');
  const keep = walk(s.host).find(n => n.textContent === 'Keep it as a key and save');
  assert.ok(keep && /primary/.test(keep.className));
  await keep.click();
  assert.deepEqual(JSON.parse(JSON.stringify(s.acts.at(-1))), ['ticket.edit', {ticket:'t_one', note:TYPED, keep_key:'shop-hook', if_revision:3}]);
  assert.equal(s.locks.size, 0);
  assert.match(s.toasts.at(-1)[0], /Kept the key shop-hook/);
});
test('Remove it myself opens the box again with what was typed and the refused line selected', async () => {
  const s = setup([REFUSED]);
  await s.enter(TYPED);
  await walk(s.host).find(n => n.textContent === 'Remove it myself').click();
  const box = s.host.children[0];
  assert.equal(box.tag, 'textarea'); assert.equal(box.value, TYPED);
  assert.deepEqual(box.selected, [14, TYPED.length]);
  assert.ok(s.locks.has('inline-note-t_one'));
});
test('Change name sends the new name', async () => {
  const s = setup([REFUSED, {ok:true}]);
  await s.enter(TYPED);
  await walk(s.host).find(n => n.textContent === 'Change name').click();
  const name = walk(s.host).find(n => n.tag === 'input');
  name.value = 'Shop Order'; name.listeners.input();
  assert.match(text(s.host), /\[key shop-order\]/);
  await walk(s.host).find(n => n.textContent === 'Keep it as a key and save').click();
  assert.equal(s.acts.at(-1)[1].keep_key, 'shop-order');
});
test('Cancel keeps the old text; a refusal without a name is an error toast as before', async () => {
  const s = setup([REFUSED]);
  await s.enter(TYPED);
  await walk(s.host).find(n => n.textContent === 'Cancel').click();
  assert.equal(s.acts.length, 1, 'nothing more was sent'); assert.equal(s.locks.size, 0);
  const plain = setup([{ok:false, status:422, text:'The ticket has two secrets, so nothing was saved.'}]);
  await plain.enter(TYPED);
  assert.equal(plain.toasts[0][0], 'The ticket has two secrets, so nothing was saved.');
  assert.equal(plain.host.children[0].value, TYPED, 'the box stays open to take them out (ORCH-6592)');
});
