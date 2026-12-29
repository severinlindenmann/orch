'use strict';
// ORCH-4229 (owner picked draft B on ORCH-4219): the Relay page's workspace contact cards. Each workspace is a card
// with its badge, colour, description, tags and the four rights in the page's own words; a tag filters the cards;
// the phones sit in a row below; no workspace = the empty state. Text from the add-on never becomes markup.
const test = require('node:test');
const assert = require('node:assert/strict');

class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.className = ''; this.dataset = {}; this.attrs = {}; this.kids = []; this.text = ''; this.hidden = false; this.style = {}; this.parent = null; this.on = {}; }
  get classList() { const self = this; return {add: c => { self.className = (self.className + ' ' + c).trim(); }, contains: c => self.className.split(' ').includes(c)}; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; }
  set textContent(v) { this.text = String(v); this.kids = []; }
  get textContent() { return this.text + this.kids.map(k => k.textContent).join(''); }
  set href(v) { this.attrs.href = v; } get href() { return this.attrs.href; } set type(v) { this.attrs.type = v; }
  set innerHTML(_) { throw new Error('innerHTML used'); }
  append(...c) { for (const x of c) { const n = typeof x === 'string' ? Object.assign(new El('#text'), {text: x}) : x; n.parent = this; this.kids.push(n); } }
  replaceChildren(...c) { this.kids = []; this.append(...c); }
  get childNodes() { return this.kids; }
  addEventListener(ev, fn) { this.on[ev] = fn; }
  all() { return this.kids.flatMap(k => [k, ...k.all()]); }
  cls(c) { return this.all().filter(n => n.className.split(' ').includes(c)); }
  querySelectorAll(sel) { return this.all().filter(n => n.tagName === sel.toUpperCase()); }
  closest(sel) { let n = this; const k = sel.replace(/^\[data-|\]$/g, ''); while (n && !(k in n.dataset)) n = n.parent; return n; }
}
global.document = {createElement: t => new El(t), createElementNS: (_, t) => new El(t), createDocumentFragment: () => new El('#frag')};
global.location = {hash: '#addon/relay'};
global.matchMedia = () => ({matches: false});
global.window = {innerWidth: 1440};
const B = require('../src/orch_dashboard/web/blocks.js');

const block = () => ({
  type: 'workspaces', title: 'Workspaces you can talk to',
  own: {name: 'ORCH Development', icon: 'code', color: 'indigo', description: 'Where orch is built.', tags: ['orch', 'dev']},
  items: [
    {id: 'ws_aaaaaaaaaa', name: 'Fernscout', icon: 'globe', color: 'teal', online: true, tags: ['fernscout', 'web'],
      description: '<b>Runs</b> fernscout.ch', messages: 'both', you: {tasks: 'no', work: 'no'}, they: {tasks: 'ask', work: 'ask'},
      link: 'app:chat/ws_aaaaaaaaaa', last: 'yesterday 19:42'},
    {id: 'ws_bbbbbbbbbb', name: 'Management', icon: null, color: null, online: false, seen: 'today 08:10', tags: ['servers'],
      messages: 'out', you: {tasks: 'yes', work: 'no'}, they: {tasks: 'always', work: 'ask'}, link: 'app:chat/ws_bbbbbbbbbb'},
  ],
  phones: [{name: 'iPhone', kind: 'phone', online: false, seen: 'yesterday 12:03', days_left: 7}],
});
const draw = b => B.render([b], {});
const words = n => n.textContent;

test('every workspace is a card with its own words, colour and rights', () => {
  const root = draw(block());
  const cards = root.cls('wsc-card');
  assert.equal(cards.length, 2);
  const [f, m] = cards;
  assert.match(words(f), /Fernscout/);
  assert.match(words(f), /<b>Runs<\/b> fernscout\.ch/);   // as text, never markup
  assert.match(words(f), /Messages and files: both ways/);
  assert.match(words(f), /You may.*Give tasks.*Not allowed.*Start work.*Not allowed.*Your admin decides\./);
  assert.match(words(f), /Fernscout may.*Give tasks.*Asked each time/);
  assert.equal(f.cls('wsc-card-f')[0].kids[0].href, '#chat/ws_aaaaaaaaaa');
  assert.match(words(f), /Last message yesterday 19:42/);
  assert.match(words(m), /Last seen today 08:10/);
  assert.match(words(m), /No description yet\. The admin sets it\./);
  assert.match(words(m), /Always allowed/);
  assert.match(words(m), /only from here/);
  assert.equal(f.cls('wsc-admin').length, 1);   // "Your admin decides." only under a side with nothing allowed
  assert.equal(m.cls('wsc-admin').length, 0);
  const st = root.cls('wsc-st').map(s => s.dataset.st);
  assert.deepEqual([...new Set(st)].sort(), ['always', 'ask', 'no', 'yes']);
  assert.match(words(root.cls('wsc-me')[0]), /This workspace · what the others see.*ORCH Development.*Where orch is built\./);
});

test('a tag shows only the cards with it, and All shows every card again', () => {
  const root = draw(block());
  const cards = root.cls('wsc-card');
  const seg = root.cls('segmented')[0];
  assert.deepEqual(seg.kids.map(b => b.dataset.filter), ['', 'fernscout', 'web', 'servers']);
  seg.kids[3].on.click();
  assert.deepEqual(cards.map(c => c.hidden), [true, false]);
  assert.match(words(root.cls('wsc-filtered')[0]), /Showing 1 of 2: the ones with the tag servers\./);
  assert.equal(seg.kids[3].attrs['aria-pressed'], 'true');
  // a tag on a card does the same
  const tag = cards[0].cls('wsc-tag')[1];
  root.cls('wsc-grid')[0].on.click({target: tag});
  assert.deepEqual(cards.map(c => c.hidden), [false, true]);
  seg.kids[0].on.click();
  assert.deepEqual(cards.map(c => c.hidden), [false, false]);
});

test('the phones sit in a row below the cards', () => {
  const root = draw(block());
  const ph = root.cls('wsc-phone');
  assert.equal(ph.length, 1);
  assert.match(words(ph[0]), /iPhone.*Phone · last seen yesterday 12:03.*Ends in 7 days unless used.*Open in Chat/);
});

// ORCH-4703: the add-on page puts a card around every block; this one brings its own cards, so its heading sat on the border.
test('the add-on page puts no second card around the workspaces block', () => {
  const src = require('node:fs').readFileSync(require('node:path').join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
  assert.match(src, /querySelectorAll\('\.blk:not\(\.blk-above, \.blk-wsc\)'\)\.forEach\(n => n\.classList\.add\('card'\)\)/);
});

test('no workspace yet: this workspace and the empty state, no filter', () => {
  const b = block(); b.items = []; b.phones = []; b.empty = {title: 'No other workspaces yet', text: 'Your admin chooses who this workspace can talk to.'};
  const root = draw(b);
  assert.equal(root.cls('wsc-card').length, 0);
  assert.equal(root.cls('segmented').length, 0);
  assert.match(words(root), /No other workspaces yet/);
  assert.equal(root.cls('wsc-me').length, 1);
});

test('the card says texts apart from files, and none only when neither is allowed', () => {
  const said = (messages, files) => {
    const b = block();
    b.items = [{...b.items[0], messages, ...(files && {files})}];
    return words(draw(b).cls('wsc-both')[0]);
  };
  assert.equal(said('both', 'none'), 'Messages: both ways · No files');
  assert.equal(said('out', 'none'), 'Messages: only from here · No files');
  assert.equal(said('in', 'none'), 'Messages: only to here · No files');
  assert.equal(said('none', 'out'), 'Files: only from here · No messages');
  assert.equal(said('both', 'out'), 'Messages: both ways · Files: only from here');
  assert.equal(said('none'), 'No messages or files yet');
});

test('with the relay away no card and no phone says online or offline (ORCH-5125)', () => {
  const root = draw({...block(), unreachable: true});
  assert.equal(root.cls('wsc-seen').length, 0);
  assert.equal(root.cls('wsc-card').length, 2);   // the cards and their rights stay
  assert.doesNotMatch(words(root), /Online|Offline|Last seen/);
});

test('what a workspace may do here has Always allow or Take back, and You may has no button (ORCH-4462)', async () => {
  const b = block();
  b.items[1].always = {tasks: ['g_0123456789abcdef', 'not-an-id']};
  const calls = [];
  window.orchAct = async (op, args) => { calls.push([op, args]); return {ok: true}; };
  window.orch = {toast: () => {}};
  const [f, m] = draw(b).cls('wsc-card');
  const buttons = card => card.cls('wsc-rights')[1].querySelectorAll('button');
  assert.equal(f.cls('wsc-rights')[0].querySelectorAll('button').length, 0);
  assert.deepEqual(buttons(f).map(words), ['Always allow', 'Always allow']);
  assert.deepEqual(buttons(m).map(words), ['Take back', 'Always allow']);
  await buttons(f)[1].on.click();
  await buttons(m)[0].on.click();
  assert.deepEqual(calls, [
    ['contact.give_always', {peer: 'ws_aaaaaaaaaa', action: 'start_ticket'}],
    ['contact.take_back', {grant: 'g_0123456789abcdef'}],
  ]);
});

test('a right the admin does not allow has no Always button, and a shared copy has none at all', () => {
  const b = block();
  b.items[0].they = {tasks: 'no', work: 'no'};
  assert.equal(draw(b).cls('wsc-card')[0].querySelectorAll('button').filter(x => /Always|Take/.test(words(x))).length, 0);
  window.ORCH_SNAPSHOT = {};
  try {
    assert.equal(draw(block()).querySelectorAll('button').filter(x => /Always allow|Take back/.test(words(x))).length, 0);
  } finally { delete window.ORCH_SNAPSHOT; }
});
