'use strict';
// ORCH-4280: a long paste in Ticket chat, Chat and Live chat is never cut. The kit's message box (composer.js, option
// longText) hands a text over the limit on whole, as a markdown file with the message, as New ticket keeps note.md;
// every page box with files gets it from FEEDBACK_BOX (ticket.js). A box without files keeps its own limit.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const SRC = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/composer.js'), 'utf8');
const PAGES = path.join(__dirname, '../src/orch_dashboard/web/pages');
const tick = () => new Promise(r => setTimeout(r, 0));

// Just enough of a page for the composer: every part it looks up is one stand-in element.
function fakeEl() {
  return {value:'', textContent:'', innerHTML:'', dataset:{}, style:{}, children:[], attrs:{}, hidden:false, classList:{add() {}, remove() {}, toggle() {}},
    append(...k) { this.children.push(...k); }, replaceChildren(...k) { this.children = k; }, addEventListener() {},
    setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; }, toggleAttribute(k, on) { this.attrs[k] = !!on; },
    hasAttribute(k) { return !!this.attrs[k]; }, focus() {}, dispatchEvent() {}, querySelector() { return null; }, querySelectorAll() { return []; }};
}
function load(more = {}) {
  const ctx = {...more, window:{UI:{}}, document:{createElement:() => fakeEl(), addEventListener() {}}, TextEncoder, btoa, setTimeout, clearTimeout, Date, Event:class {}};
  ctx.UI = ctx.window.UI;
  vm.createContext(ctx); vm.runInContext(SRC, ctx);
  return ctx.UI;
}
function mount(UI, options) {
  const root = fakeEl(), parts = {};
  root.id = 'box';
  root.querySelector = s => (parts[s] ||= fakeEl());
  const sent = [];
  const comp = UI.composer(root, {onSend:async m => { sent.push(m); return {ok:true, text:''}; }, ...options});
  const field = parts.textarea;
  const type = text => { field.value = text; field.oninput(); };
  const send = async () => { parts.form.onsubmit({preventDefault() {}}); await tick(); await tick(); };
  return {root, parts, field, sent, type, send, comp};
}
const decode = url => Buffer.from(url.slice(url.indexOf(',') + 1), 'base64').toString('utf8');
const LONG = ('A long paste, Zeile ä 🙂; ' + 'x'.repeat(60) + '\n').repeat(120);  // about 10000 characters

test('the file of a long text holds every character, emoji and line end included, named by the day', () => {
  const UI = load();
  const f = UI.composerLongFile(LONG, new Date(2026, 11, 16, 9, 30));
  assert.equal(f.name, 'message-2026-12-16.md');
  assert.equal(f.type, 'text/markdown');
  assert.ok(f.url.startsWith('data:text/markdown;base64,'));
  assert.equal(decode(f.url), LONG);
  assert.equal(f.size, Buffer.byteLength(LONG));
});

test('a box with files and longText takes any length and sends a long text whole as a file', async () => {
  const UI = load();
  const box = mount(UI, {longText:1500, maxLength:2000, accept:['md', 'png']});
  assert.doesNotMatch(box.root.innerHTML, /maxlength/, 'the browser never cuts the paste');
  box.type(LONG);
  await box.send();
  assert.equal(box.sent.length, 1);
  const m = box.sent[0];
  assert.equal(m.text, '', 'the words are in the file, not cut into the message');
  assert.equal(m.files.length, 1);
  assert.match(m.files[0].name, /^message-\d{4}-\d{2}-\d{2}\.md$/);
  assert.equal(decode(m.files[0].url), LONG);
  assert.equal(box.field.value, '', 'the box is empty after the send');
});

test('at or under the limit the words go as words', async () => {
  const UI = load();
  const box = mount(UI, {longText:1500, accept:['md']});
  box.type('y'.repeat(1500));
  await box.send();
  assert.equal(box.sent[0].text, 'y'.repeat(1500));
  assert.equal(box.sent[0].files.length, 0);
});

test('a failed send of a long text puts the whole text back in the box (optimistic box)', async () => {
  const UI = load();
  const root = fakeEl(), parts = {};
  root.id = 'box'; root.querySelector = s => (parts[s] ||= fakeEl());
  UI.composer(root, {longText:1500, optimistic:true, accept:['md'], onSend:async () => ({ok:false, text:'Not sent.'})});
  parts.textarea.value = LONG; parts.textarea.oninput();
  parts.form.onsubmit({preventDefault() {}}); await tick(); await tick();
  assert.equal(parts.textarea.value, LONG);
});

test('the text\'s file keeps the file size limit: too large says so and sends nothing', async () => {
  const UI = load();
  const box = mount(UI, {longText:1500, maxBytes:5000, accept:['md']});
  box.type(LONG);
  await box.send();
  assert.equal(box.sent.length, 0);
  assert.match(box.parts['[role=alert]'].textContent, /larger than/);
  assert.equal(box.field.value, LONG, 'the words stay');
});

test('a box without files keeps its own limit: no file is made there', async () => {
  const UI = load();
  const box = mount(UI, {longText:1500, maxLength:2000, attach:false});
  assert.match(box.root.innerHTML, /maxlength="2000"/);
  box.type('z'.repeat(1800));
  await box.send();
  assert.equal(box.sent[0].text, 'z'.repeat(1800));
  assert.equal(box.sent[0].files.length, 0);
});

// The pages: every box with files spreads FEEDBACK_BOX, so each gets longText; the helper is told to read the file.
test('Ticket chat, Chat, Live chat and Keep working boxes all get longText from FEEDBACK_BOX', () => {
  const ticket = fs.readFileSync(path.join(PAGES, 'ticket.js'), 'utf8');
  assert.match(ticket, /const FEEDBACK_BOX = \{[^}]*longText:TALK_TYPED_MAX/);
  for (const [file, rx] of [
    ['chat.js', /window\.UI\.composer\(host, \{\.\.\.box,/],         // Chat and Ticket chat (chatBox, mountChatBoxes)
    ['livegroups.js', /window\.UI\.composer\(root, \{\.\.\.box,/],   // Live chat
    ['ticket.js', /window\.UI\.composer\(box, \{\.\.\.FEEDBACK_BOX,/],  // Keep working on the ticket
    ['review.js', /window\.UI\.composer\(box, \{\.\.\.FEEDBACK_BOX,/],  // Keep working on Review
  ]) assert.match(fs.readFileSync(path.join(PAGES, file), 'utf8'), rx, file);
  assert.match(fs.readFileSync(path.join(PAGES, 'chat.js'), 'utf8'), /box = typeof FEEDBACK_BOX === 'object' \? FEEDBACK_BOX/);
  assert.match(fs.readFileSync(path.join(PAGES, 'livegroups.js'), 'utf8'), /box = typeof FEEDBACK_BOX === 'object' \? FEEDBACK_BOX/);
});

test('the helper is told to read the file the long text went into', () => {
  const ctx = {window:{DashHelpers:{scrubText:s => s}}, h:() => ({}), array:v => Array.isArray(v) ? v : []};
  vm.createContext(ctx);
  const src = fs.readFileSync(path.join(PAGES, 'ticket.js'), 'utf8');
  const start = src.indexOf('const TALK_SEND_MAX'), end = src.indexOf('const talkFailed');
  vm.runInContext(src.slice(start, end) + ';this.ticketTalkText = ticketTalkText;', ctx);
  const said = ctx.ticketTalkText('', ['message-2026-12-16.md']);
  assert.equal(said, 'I added a file to this ticket: message-2026-12-16.md. Read it and carry on.');
  assert.ok(said.length < 2000, 'well inside run.send and chat.say (actions.MAX_TEXT)');
});

test('a voice note joined into a box without a limit is not cut at 2000', () => {
  const V = require(path.join(PAGES, 'livevoice.js'));
  assert.ok(V.liveVoiceJoin('x'.repeat(3000), 'y', -1).startsWith('x'.repeat(3000) + ' y\n'));
  assert.equal(V.liveVoiceJoin('x'.repeat(1990), 'y'.repeat(50)).length, 2000, 'no box given: run.send\'s limit as before');
});

// ORCH-4802: draftKey keeps the typed words in the tab's store until they are sent.
function store() {
  const m = new Map();
  return {m, getItem:k => m.has(k) ? m.get(k) : null, setItem:(k, v) => m.set(k, String(v)), removeItem:k => m.delete(k)};
}
function withStore(s) {
  const ctx = {window:{UI:{}}, document:{createElement:() => fakeEl(), addEventListener() {}}, TextEncoder, btoa, setTimeout, clearTimeout, Date, Event:class {}, sessionStorage:s};
  ctx.UI = ctx.window.UI; vm.createContext(ctx); vm.runInContext(SRC, ctx); return ctx.UI;
}

test('ORCH-4802: typed words come back in the next box with the same draftKey and go once they are sent', async () => {
  const s = store(), UI = withStore(s);
  mount(UI, {draftKey:'drop:t_1'}).type('Grüße 🙂 half written');
  assert.equal(s.getItem('orch.draft.drop:t_1'), 'Grüße 🙂 half written');
  assert.equal(mount(UI, {draftKey:'drop:t_2'}).field.value, '', 'never on another ticket');
  const seen = [], again = mount(UI, {draftKey:'drop:t_1', onDraft:v => seen.push(v)});
  assert.equal(again.field.value, 'Grüße 🙂 half written');
  assert.deepEqual(seen, ['Grüße 🙂 half written'], 'the page hears what came back');
  await again.send();
  assert.equal(s.getItem('orch.draft.drop:t_1'), null);
});

test('ORCH-4802: a failed send keeps the words; words refused as a password or key are not kept', async () => {
  for (const optimistic of [false, true]) {
    const s = store(), UI = withStore(s);
    let answer = {ok:false, text:'Not sent. Try again.'};
    const box = mount(UI, {draftKey:'chat:c1', optimistic, onSend:async () => answer});
    box.type('hello'); await box.send();
    assert.equal(s.getItem('orch.draft.chat:c1'), 'hello', 'kept after a failure');
    answer = {ok:false, text:'This looks like a password, so nothing was saved.'}; await box.send();
    assert.equal(s.getItem('orch.draft.chat:c1'), null, 'a refused password is not kept');
    box.type('hello again with it'); assert.equal(s.getItem('orch.draft.chat:c1'), null);
    box.type(''); box.type('something new'); assert.equal(s.getItem('orch.draft.chat:c1'), 'something new');
  }
});

test('ORCH-4802: a store that throws never breaks the box; draftFill lets the kept words win; dropDraft forgets', async () => {
  const broken = {getItem() { throw new Error('no'); }, setItem() { throw new Error('no'); }, removeItem() { throw new Error('no'); }};
  const box = mount(withStore(broken), {draftKey:'x'}); box.type('words'); await box.send(); assert.equal(box.sent.length, 1);
  const s = store(), UI = withStore(s);
  mount(UI, {draftKey:'review:r1'}).type('my own words');
  const sheet = mount(UI, {draftKey:'review:r1', draft:'What is left', draftFill:true});
  assert.equal(sheet.field.value, 'my own words');
  sheet.comp.dropDraft();
  assert.equal(s.getItem('orch.draft.review:r1'), null);
});

test('ORCH-4802: words on their way are not put in a second box, but survive a reload', async () => {
  const s = store(), UI = withStore(s);
  let done;
  const box = mount(UI, {draftKey:'chat:c2', optimistic:true, onSend:() => new Promise(r => { done = r; })});
  box.type('sent words'); await box.send();
  assert.equal(mount(UI, {draftKey:'chat:c2'}).field.value, '', 'no second send');
  assert.equal(mount(withStore(s), {draftKey:'chat:c2'}).field.value, 'sent words', 'a reload mid-send keeps them');
  done({ok:true}); await tick(); await tick();
  assert.equal(s.getItem('orch.draft.chat:c2'), null);
});

test('ORCH-4802: while a box without optimistic sending is on its way, a second box stays empty', async () => {
  const s = store(), UI = withStore(s);
  let done;
  const box = mount(UI, {draftKey:'drop:t_3', onSend:() => new Promise(r => { done = r; })});
  box.type('one time only'); await box.send();
  assert.equal(mount(UI, {draftKey:'drop:t_3'}).field.value, '', 'no second send');
  done({ok:true}); await tick(); await tick();
  assert.equal(s.getItem('orch.draft.drop:t_3'), null);
});

test('ORCH-6537: a one-row box is as high as its hint where the browser leaves the hint cut off (Safari)', () => {
  const looks = [];
  const UI = load({getComputedStyle:() => ({paddingBottom:'9px'}), ResizeObserver:class { constructor(fn) { this.fn = fn; } observe(el) { looks.push([this.fn, el]); } }});
  const box = mount(UI, {layout:'row', label:'Message your helper about this ticket'});
  const [[look, field]] = looks;
  assert.equal(field, box.field);
  Object.assign(field, {offsetHeight:40, clientHeight:38, scrollHeight:49});  // measured in WebKit at 390
  look();
  assert.equal(field.style.minHeight, '60px', 'both lines of the hint and the room under them');
  box.type('Yes');
  assert.equal(field.style.minHeight, '', 'with words the box follows the words');
  box.type(''); Object.assign(field, {offsetHeight:60, clientHeight:58, scrollHeight:58});  // Chrome grows by itself
  look();
  assert.equal(field.style.minHeight, '');
});

test('a row box that takes no files shows no clip and no drop words; one that takes files keeps both (ORCH-6736)', () => {
  const UI = load();
  const dragOver = options => {
    const on = {}, target = {...fakeEl(), addEventListener(kind, fn) { on[kind] = fn; }};
    const box = mount(UI, {layout:'row', dropTarget:target, ...options});
    let kept = false;
    on.dragenter({dataTransfer:{types:['Files']}, preventDefault() { kept = true; }});
    return {html:box.root.innerHTML, words:!target.children[0].hidden, kept};
  };
  const group = dragOver({attach:false}), own = dragOver({});
  assert.doesNotMatch(group.html, /data-attach|type="file"/, 'no button that takes a file and does nothing');
  assert.equal(group.words, false, 'no "Drop to add"');
  assert.equal(group.kept, true, 'a dropped file never opens in place of the page');
  assert.match(group.html, /<textarea /);
  assert.match(own.html, /data-attach/);
  assert.equal(own.words, true);
});
