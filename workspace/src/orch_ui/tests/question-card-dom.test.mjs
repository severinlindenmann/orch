import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require = createRequire(import.meta.url);

// A tiny DOM: enough for question-card.js to build its card and click an option.
class Node_ {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attrs = {}; this.dataset = {}; this.className = ''; this.textContent = ''; this.hidden = false; }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.children = c; }
  get childNodes() { return this.children; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  click() { (this.listeners.click || []).forEach(f => f({})); }
  remove() {}
  contains() { return false; }
  focus() {}
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.all && c.all(pred, out)); return out; }
}
const doc = {createElement: tag => new Node_(tag), activeElement: null};

function mountWith(kindOneTap, kind) {
  const w = {};
  globalThis.window = w;
  delete require.cache[require.resolve('../static/question-card-state.js')];
  delete require.cache[require.resolve('../static/question-card.js')];
  w.QuestionCardState = require('../static/question-card-state.js');
  require('../static/question-card.js');
  const host = new Node_('div'); host.ownerDocument = doc;
  const sent = [];
  const storage = {getItem: () => null, setItem() {}, removeItem() {}};
  const question = {ticket: 't_1', id: 'q1', title: 'Allow it?', text: '', options: [{text: 'Yes'}], oneTap: kindOneTap, kind};
  const mounted = w.QuestionCard.mount(host, question, {storage, send: async a => { sent.push(a); return {status: 200}; }});
  const yes = host.all(n => n.tag === 'button' && n.children.some(c => c.textContent === 'Yes'))[0];
  return {mounted, yes, sent};
}

test('a plain question (oneTap) sends the option at once', async () => {
  const {mounted, yes, sent} = mountWith(true);
  yes.click(); await Promise.resolve(); await Promise.resolve();
  assert.deepEqual(sent, ['Yes']);
  assert.notEqual(mounted.state.getState().phase, 'pending');
  mounted.destroy();
});

test('a question with a kind (permission and add-on questions) keeps the Undo wait', async () => {
  for (const flag of [false, undefined]) {
    const {mounted, yes, sent} = mountWith(flag);
    yes.click(); await Promise.resolve();
    assert.deepEqual(sent, []);
    assert.equal(mounted.state.getState().phase, 'pending');
    assert.equal(mounted.state.getState().secondsLeft, 5);
    mounted.destroy();
  }
});

test('a focus:permission question never sends in one tap, even when the caller asks for it', async () => {
  for (const kind of ['focus:permission', 'schedules:run', 'plain']) {
    const {mounted, yes, sent} = mountWith(true, kind);
    yes.click(); await Promise.resolve();
    assert.deepEqual(sent, [], kind);
    assert.equal(mounted.state.getState().phase, 'pending', kind);
    mounted.destroy();
  }
});

// ORCH-2140 W3: on the ticket page the question shows once; the card adds no Needs you line or second title.
// ORCH-2388: its choices are the answer tiles Home shows (one look), Suggested on its tile, a written answer under them.
test('plain: no meta line, the title is for screen readers only, the choices are answer tiles with Suggested on its tile', () => {
  const w = {};
  globalThis.window = w;
  delete require.cache[require.resolve('../static/question-card-state.js')];
  delete require.cache[require.resolve('../static/question-card.js')];
  w.QuestionCardState = require('../static/question-card-state.js');
  require('../static/question-card.js');
  const storage = {getItem: () => null, setItem() {}, removeItem() {}};
  const question = {ticket: 't_1', id: 'q1', title: 'Which day?', text: '', options: [{text: 'Tuesday', suggested: true}, {text: 'Thursday'}]};
  const host = new Node_('div'); host.ownerDocument = doc;
  w.QuestionCard.mount(host, question, {storage, plain: true, send: async () => ({status: 200})});
  assert.equal(host.all(n => n.className === 'row qmeta').length, 0);
  const h3 = host.all(n => n.tag === 'h3')[0];
  assert.equal(h3.className, 'sr-only');
  assert.equal(h3.textContent, 'Your answer');
  assert.equal(host.all(n => n.tag === 'p' && n.className === 'muted').length, 0);
  const options = host.all(n => n.tag === 'button' && /answer-option/.test(n.className));
  assert.deepEqual(options.map(n => n.className), ['answer-option suggested', 'answer-option']);
  const words = n => (n.textContent || '') + (n.children || []).map(words).join('');
  assert.deepEqual(options.map(words), ['TuesdaySuggested', 'Thursday']);
  assert.equal(host.all(n => n.tag === 'button' && /qoption/.test(n.className)).length, 0, 'no second look');
  assert.equal(host.all(n => n.className === 'suggested-label').length, 0);
  const own = host.all(n => n.tag === 'button' && /answer-own/.test(n.className));
  assert.deepEqual(own.map(n => [n.textContent, n.className]), [['Write your own…', 'btn ghost sm answer-own']]);
  assert.equal(host.all(n => n.className === 'answer-options')[0].children.includes(own[0]), false, 'under the tiles, not one of them');
  const other = new Node_('div'); other.ownerDocument = doc;
  w.QuestionCard.mount(other, question, {storage, send: async () => ({status: 200})});
  assert.equal(other.all(n => n.className === 'row qmeta').length, 1);
  assert.equal(other.all(n => n.tag === 'h3')[0].textContent, 'Which day?');
  assert.deepEqual(other.all(n => n.tag === 'button' && /qoption/.test(n.className)).map(n => n.className), ['btn qoption suggested', 'btn qoption']);
});

// ORCH-3069: Discard closes a question that no longer matters, in one click, without an answer
function mountDiscard(discard) {
  const w = {};
  globalThis.window = w;
  delete require.cache[require.resolve('../static/question-card-state.js')];
  delete require.cache[require.resolve('../static/question-card.js')];
  w.QuestionCardState = require('../static/question-card-state.js');
  require('../static/question-card.js');
  const host = new Node_('div'); host.ownerDocument = doc;
  const sent = [];
  const storage = {getItem: () => null, setItem() {}, removeItem() {}};
  const question = {ticket: 't_1', id: 'q1', title: 'Spesen?', text: '', options: [{text: 'Yes'}]};
  const mounted = w.QuestionCard.mount(host, question, {storage, discard, send: async a => { sent.push(a); return {status: 200}; }});
  const drop = host.all(n => n.tag === 'button' && n.textContent === 'Discard')[0];
  const status = host.all(n => String(n.className).startsWith('qstatus'))[0];
  return {mounted, drop, status, sent};
}

test('Discard shows only when the page can discard, and sends no answer', async () => {
  assert.equal(mountDiscard(undefined).drop, undefined);
  let calls = 0;
  const {mounted, drop, status, sent} = mountDiscard(async () => { calls++; return {ok: true}; });
  assert.ok(drop);
  assert.equal(drop.attrs['aria-label'], 'Discard this question: it no longer matters');
  drop.click(); drop.click(); await Promise.resolve(); await Promise.resolve();
  assert.equal(calls, 1);  // a double click discards once
  assert.deepEqual(sent, []);
  assert.equal(status.textContent, 'Discarding…');
  mounted.destroy();
});

test('a Discard that fails says why and can be tried again', async () => {
  const {mounted, drop, status} = mountDiscard(async () => ({ok: false, text: 'q1 is already answered, so it cannot be taken back.'}));
  drop.click(); await Promise.resolve(); await Promise.resolve();
  assert.equal(status.textContent, 'q1 is already answered, so it cannot be taken back.');
  assert.equal(drop.disabled, false);
  mounted.destroy();
});

// ORCH-3400: the helper's reason for its suggested answer stands under that choice, on the tile (plain) and in the row
test('because: one quiet line under the suggested choice only, in both looks; none without a suggestion', () => {
  const w = {};
  globalThis.window = w;
  delete require.cache[require.resolve('../static/question-card-state.js')];
  delete require.cache[require.resolve('../static/question-card.js')];
  w.QuestionCardState = require('../static/question-card-state.js');
  require('../static/question-card.js');
  const storage = {getItem: () => null, setItem() {}, removeItem() {}};
  const because = '  Sales has not seen the prices. ';
  const question = {ticket: 't_1', id: 'q1', title: 'Send now?', text: '', because, options: [{text: 'Send now'}, {text: 'Wait for sales', suggested: true}]};
  const why = host => host.all(n => /answer-why/.test(n.className));
  const plain = new Node_('div'); plain.ownerDocument = doc;
  w.QuestionCard.mount(plain, question, {storage, plain: true, send: async () => ({status: 200})});
  const tiles = plain.all(n => n.tag === 'button' && /answer-option/.test(n.className));
  assert.equal(why(plain).length, 1);
  assert.equal(why(plain)[0].textContent, 'Sales has not seen the prices.');
  assert.equal(why(plain)[0].tag, 'small');
  assert.ok(tiles[0].children.includes(why(plain)[0]), 'on the suggested tile');
  assert.equal(tiles[0].className, 'answer-option suggested');
  const row = new Node_('div'); row.ownerDocument = doc;
  w.QuestionCard.mount(row, question, {storage, send: async () => ({status: 200})});
  const rows = row.all(n => n.className === 'qopt');
  assert.equal(why(row).length, 1);
  assert.ok(rows[0].children.includes(why(row)[0]), 'in the suggested row');
  assert.equal(rows[0].children[0].className, 'btn qoption suggested');
  const none = new Node_('div'); none.ownerDocument = doc;
  w.QuestionCard.mount(none, {...question, options: [{text: 'Send now'}, {text: 'Wait for sales'}]}, {storage, plain: true, send: async () => ({status: 200})});
  assert.equal(why(none).length, 0, 'no suggested choice: no reason');
  const empty = new Node_('div'); empty.ownerDocument = doc;
  w.QuestionCard.mount(empty, {...question, because: '  '}, {storage, plain: true, send: async () => ({status: 200})});
  assert.equal(why(empty).length, 0, 'an empty reason: no line');
});

test('ORCH-3902: the compact card (Home Needs you row) is its choices as small buttons, only the suggested one filled with fill, 5 s Undo, one send', async () => {
  const w = {};
  globalThis.window = w;
  delete require.cache[require.resolve('../static/question-card-state.js')];
  delete require.cache[require.resolve('../static/question-card.js')];
  w.QuestionCardState = require('../static/question-card-state.js');
  require('../static/question-card.js');
  const storage = {getItem: () => null, setItem() {}, removeItem() {}};
  const question = {ticket: 't_1', id: 'q1', title: 'Which login button should stay?', text: 'long words', options: [{text: 'E-mail'}, {text: 'Google', suggested: true}]};
  const draw = fill => {
    const host = new Node_('div'); host.ownerDocument = doc;
    const sent = [];
    const mounted = w.QuestionCard.mount(host, question, {storage, compact: true, fill, send: async a => { sent.push(a); return {status: 200}; }});
    const buttons = host.all(n => n.tag === 'button');
    return {host, mounted, sent, buttons};
  };
  const {host, mounted, sent, buttons} = draw(true);
  assert.equal(host.children[0].className, 'qcard qcompact');
  assert.deepEqual(buttons.map(b => [b.textContent, b.className]), [['Google', 'btn sm primary'], ['E-mail', 'btn sm outline']], 'the suggested one first and filled');
  assert.ok(!host.all(n => n.textContent === 'long words' || /answer-own|qdiscard|Write your own/.test(n.className + n.textContent)).length, 'no text, no Write your own, no Discard');
  assert.equal(host.all(n => n.tag === 'h3')[0].className, 'sr-only', 'the question stays for screen readers');
  buttons[0].click(); await Promise.resolve();
  assert.deepEqual(sent, [], 'the 5 s Undo first');
  const undo = host.all(n => n.tag === 'button')[0];
  assert.equal(undo.textContent, 'Undo 5'); assert.equal(undo.className, 'btn outline sm');
  mounted.destroy();
  const quiet = draw(false);
  assert.deepEqual(quiet.buttons.map(b => b.className), ['btn sm outline', 'btn sm outline'], 'without fill nothing is filled');
  // ORCH-4890: the suggested choice says so on its button, filled or not; the others say nothing
  const marks = list => list.map(b => b.children.map(c => [c.className, c.textContent]));
  assert.deepEqual(marks(buttons), [[['badge', 'Suggested']], []]);
  assert.deepEqual(marks(quiet.buttons), [[['badge', 'Suggested']], []]);
  quiet.mounted.destroy();
  const one = new Node_('div'); one.ownerDocument = doc;  // a result's lone Close it has nothing to stand out from
  const lone = w.QuestionCard.mount(one, {...question, options: [{text: 'Close it', suggested: true}]}, {storage, compact: true, send: async () => ({status: 200})});
  assert.deepEqual(marks(one.all(n => n.tag === 'button')), [[]]);
  lone.destroy();
});

// ORCH-6599: a decision with facts reads as a list; its main answer is filled, the quiet ways stand under the answers
test('facts: a title, label and value rows, the rest behind one click, the main answer filled', () => {
  const w = {};
  globalThis.window = w;
  delete require.cache[require.resolve('../static/question-card-state.js')];
  delete require.cache[require.resolve('../static/question-card.js')];
  w.QuestionCardState = require('../static/question-card-state.js');
  require('../static/question-card.js');
  const host = new Node_('div'); host.ownerDocument = doc;
  const facts = {rows: [['Goal', ['Book <b>online</b>']], ['Done when', ['One', 'Two']]], more: [['Team', ['builder']]]};
  const mounted = w.QuestionCard.mount(host, {ticket: 't_1', id: 'q1', title: 'Start this order?', text: '', facts, kind: 'factory:start',
    options: [{text: 'Start', primary: true}, {text: 'Edit'}, {text: 'Not now'}]},
  {storage: {getItem: () => null, setItem() {}, removeItem() {}}, send: async () => ({status: 200}), discard: async () => ({ok: true})});
  const texts = tag => host.all(n => n.tag === tag).map(n => n.textContent);
  assert.deepEqual(texts('h3'), ['Start this order?']);
  assert.deepEqual(texts('dt'), ['Goal', 'Done when', 'Team']);
  assert.ok(host.all(n => n.tag === 'div' && n.textContent === 'Book <b>online</b>').length, 'the words stay text');
  assert.deepEqual(texts('summary'), ['The whole plan']);
  const options = host.all(n => /\bqoption\b/.test(n.className));
  assert.deepEqual(options.map(n => /\bprimary\b/.test(n.className)), [true, false, false]);
  const quiet = host.all(n => /answer-more/.test(n.className))[0];
  assert.deepEqual(quiet.children.map(n => n.textContent), ['Something else...', 'Discard']);
  assert.ok(!host.all(n => n.textContent === 'Needs you').length);
  mounted.destroy();
});

// ORCH-6592: words typed as an own answer were gone after a reload and after another page
function mountOwn(drafts, send = async () => ({status: 200}), more = {}, plain = true) {
  const w = {};
  globalThis.window = w;
  delete require.cache[require.resolve('../static/question-card-state.js')];
  delete require.cache[require.resolve('../static/question-card.js')];
  w.QuestionCardState = require('../static/question-card-state.js');
  require('../static/question-card.js');
  const host = new Node_('div'); host.ownerDocument = doc;
  const storage = {getItem: () => null, setItem() {}, removeItem() {}}, later = [];
  const clock = {setTimeout: f => later.push(f), clearTimeout: id => { later[id - 1] = null; }, now: () => 0};
  const question = {ticket: 't_1', id: 'q1', title: 'Which colour?', text: '', options: [{text: 'Blue'}, {text: 'Red'}], ...more};
  const mounted = w.QuestionCard.mount(host, question, {plain, storage, drafts, clock, send});
  const one = tag => host.all(n => n.tag === tag).at(-1);
  const type = text => { const box = one('textarea'); box.value = text; box.listeners.input.forEach(f => f({})); };
  const submit = () => one('form').listeners.submit[0]({preventDefault() {}});
  const fire = async () => { later.filter(Boolean).at(-1)(); for (let i = 0; i < 6; i++) await Promise.resolve(); };
  return {mounted, host, one, type, submit, fire, press: text => host.all(n => n.tag === 'button' && n.textContent.startsWith(text))[0].click()};
}
const tabStore = () => { const m = new Map(); return {m, getItem: k => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: k => m.delete(k)}; };

test('an own answer not sent yet is still there, and open, when the card is built again', () => {
  const tab = tabStore(), first = mountOwn(tab);
  assert.equal(first.one('form').hidden, true);
  first.type('Green & "Yellow"');
  first.mounted.destroy();
  const again = mountOwn(tab);
  assert.equal(again.one('textarea').value, 'Green & "Yellow"');
  assert.equal(again.one('form').hidden, false);
  again.type('');
  assert.equal(tab.m.size, 0);
});

test('Undo brings the own answer back open; once sent it is forgotten', async () => {
  const tab = tabStore(), card = mountOwn(tab);
  card.type('Green'); card.submit(); card.press('Undo');
  assert.equal(card.one('textarea').value, 'Green');
  assert.equal(card.one('form').hidden, false);
  card.submit(); await card.fire();
  assert.equal(card.mounted.state.getState().phase, 'sent');
  assert.equal(tab.m.size, 0);
});

test('words refused as a password are not kept, and a tile card keeps none', async () => {
  const tab = tabStore(), card = mountOwn(tab, async () => ({status: 0, message: 'This looks like a password.'}));
  card.type('hunter2'); card.submit(); await card.fire();
  assert.equal(card.mounted.state.getState().phase, 'error');
  assert.equal(tab.m.size, 0);
  const tiles = mountOwn(tab, undefined, {tiles: true, change: {text: 'Take it', prefix: ''}});
  tiles.type('Take it later');
  assert.equal(tab.m.size, 0);
  assert.equal(tiles.one('form').hidden, true);
});

// ORCH-6916: Send back at a Factory stop went at once; the helper had to guess what was wrong
for (const plain of [true, false]) {
  test('a choice with a field opens it first; empty sends the choice, words go behind its prefix' + (plain ? ' (ticket page)' : ''), async () => {
    const sent = [], ask = {label: 'What should change? You can leave it empty.', prefix: 'Send back: '};
    const mount = () => {
      const card = mountOwn(tabStore(), async a => { sent.push(a); return {status: 200}; }, {options: [{text: 'Ship it'}, {text: 'Send back', ask}]}, plain);
      const back = () => card.host.all(n => n.tag === 'button' && n.children.some(c => c.textContent === 'Send back' || c.children.some(x => x.textContent === 'Send back')))[0];
      const form = () => card.host.all(n => n.tag === 'form' && n.id.includes('-ask'))[0];
      return {...card, back, form, send: () => form().listeners.submit[0]({preventDefault() {}}), phase: () => card.mounted.state.getState().phase};
    };
    let card = mount();
    assert.equal(card.form().hidden, true);
    card.back().click();
    assert.equal(card.form().hidden, false);
    assert.equal(card.back().attrs['aria-expanded'], 'true');
    assert.notEqual(card.phase(), 'pending', 'the first press sends nothing');
    assert.equal(card.form().children[0].textContent, ask.label);
    card.send(); await card.fire();
    assert.deepEqual(sent, ['Send back']);
    card = mount();
    card.back().click();
    const input = card.form().children[1];
    input.value = ' ship it '; input.listeners.input[0]();
    card.send(); card.press('Undo');
    assert.equal(card.form().children[1].value, ' ship it ', 'Undo brings the words back');
    assert.equal(card.form().hidden, false);
    card.send(); await card.fire();
    assert.deepEqual(sent, ['Send back', 'Send back: ship it']);
  });
}

test('facts with a warning: the Needs you line, the question, what cannot be undone, then the rows (ORCH-6916)', () => {
  const facts = {warn: 'This cannot be undone.', asks: true, rows: [['Undo', ['Call the printer']]]};
  const card = mountOwn(tabStore(), undefined, {title: 'Send it?', facts}, false);
  const words = card.host.children[0].children.map(n => n.textContent || n.tag);
  assert.deepEqual(words.slice(0, 4), ['div', 'Send it?', 'This cannot be undone.', 'dl']);
  assert.ok(card.host.all(n => n.textContent === 'Needs you').length);
  const none = mountOwn(tabStore(), undefined, {title: 'Send it?', facts: {rows: []}}, false);
  assert.equal(none.host.all(n => n.tag === 'dl').length, 0);
});
