import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

const read = f => readFileSync(new URL('../static/' + f, import.meta.url), 'utf8');

// A tiny DOM: enough for review.js to build its page, records and states.
class N {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.dataset = {}; this.style = {}; this.className = ''; this.own = ''; this.hidden = false; this.listeners = {}; }
  set textContent(v) { this.own = String(v); this.children = []; }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(''); }
  get classList() { const n = this; return {add: c => { if (!n.className.split(' ').includes(c)) n.className = (n.className + ' ' + c).trim(); }, contains: c => n.className.split(' ').includes(c)}; }
  get lastChild() { return this.children[this.children.length - 1]; }
  append(...c) { c.forEach(x => this.children.push(typeof x === 'string' ? Object.assign(new N('#text'), {own: x}) : x)); }
  replaceChildren(...c) { this.children = []; this.own = ''; this.append(...c); }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  get content() { return new N('#fragment'); }  // a <template>'s
  focus() {}
  showModal() { this.open = true; }
  fire(t, e = {}) { (this.listeners[t] || []).forEach(f => f({preventDefault() {}, ...e})); }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.all(pred, out)); return out; }
  byClass(c) { return this.all(n => n.className.split(' ').includes(c)); }
  querySelector(sel) { const c = /\.([\w-]+)/.exec(sel)?.[1]; return c ? this.byClass(c)[0] || null : null; }
}

function load() {
  const toasts = [], decks = [];
  const UI = {
    toast: (m, u, k) => toasts.push({m, k}),
    state: o => { const n = new N('div'); n.className = 'state ' + o.kind; n.append(Object.assign(new N('strong'), {own: o.title || ''}), Object.assign(new N('p'), {own: o.text || ''})); n.opts = o; return n; },
    swipeDeck: (host, items, o) => { const d = {host, items, o, answers: {}, pins: {}, later: new Set(o.later || []), index: o.start || 0, busy: false}; decks.push(d); host.replaceChildren(); return d; },
  };
  const document = {createElement: t => new N(t), visibilityState: 'visible', body: new N('body')};
  const window = {UI};
  vm.runInNewContext(read('widgets.js').match(/^UI\.pickedWord=.*$/m)[0], {UI});  // the page's own words (widgets.js)
  vm.runInNewContext(read('review.js'), {window, document, setInterval, clearInterval, setTimeout, clearTimeout, console});
  return {UI, toasts, decks, document};
}

const NOW = new Date(2026, 10, 15, 12, 0);
const card = (id, extra = {}) => ({
  id, ticket: 'T-1', key: 'DT-41', digest: 'd-' + id, since: new Date(2026, 10, 15, 9, 12).toISOString(),
  card: {kind: 'draft', title: 'Home block ' + id, why: 'Because', need: 'Blocks Home', then: 'The helper builds it.', ok_label: 'Build it',
    open: 'javascript:alert(1)', preview: {type: 'compare', before: {type: 'page', src: 'reviewed/abc123def456/before.html'}, after: {type: 'img', src: 'reviewed/abc123def456/after.png'}}},
  ...extra,
});
const fakeApi = (stacks, answer) => {
  let n = 0;
  return {stack: async () => stacks[Math.min(n++, stacks.length - 1)], answered: async () => [], answer: answer || (async () => ({ok: true})),
    fileUrl: (c, ref) => '/f/' + c.ticket + '/' + ref, calls: () => n};
};
const flush = () => new Promise(r => setTimeout(r, 5));
const mount = async (api, o = {}) => {
  const env = load(), host = new N('main');
  const page = env.UI.reviewPage(host, api, {poll: 0, now: NOW, hold: 0, ...o});
  await flush();
  return {...env, host, page};
};

test('mapCard maps a stack card to the widget item and turns file refs into urls', () => {
  const {UI} = load();
  const it = UI.review.mapCard(card('a'), fakeApi([[]]), NOW);
  assert.equal(it.id, 'a'); assert.equal(it.okLabel, 'Build it'); assert.equal(it.kindLabel, 'Draft');
  assert.equal(it.ticket, 'DT-41'); assert.equal(it.when, 'today 09:12'); assert.equal(it.digest, 'd-a');
  assert.equal(it.preview.before.src, '/f/T-1/reviewed/abc123def456/before.html');
  assert.equal(it.preview.after.src, '/f/T-1/reviewed/abc123def456/after.png');
  assert.equal(it.open, undefined, 'only http(s) links are kept');
});

test('mapCard carries the round and the task so the card can say About', () => {
  const {UI} = load();
  const it = UI.review.mapCard(card('x', {ticket: 't_abc', ticket_title: 'Home update', about: 'Draw the block', task: 'c1'}), fakeApi([[]]), NOW);
  assert.equal(it.about, 'Draw the block');
  assert.equal(it.ticketTitle, 'Home update');
  assert.equal(it.ticketId, 't_abc');
  assert.equal(UI.review.mapCard(card('y'), fakeApi([[]]), NOW).about, undefined);
});
test('ORCH-2182: mapCard carries If you wait and the facts, and leaves out what is empty or not text', () => {
  const {UI} = load();
  const it = UI.review.mapCard(card('f', {if_wait: 'The release waits.', facts: ['14 links point at it', '', 7, 'a', 'b', 'c']}), fakeApi([[]]), NOW);
  assert.equal(it.ifWait, 'The release waits.');
  assert.deepEqual([...it.facts], ['14 links point at it', 'a', 'b', 'c']);
  const none = UI.review.mapCard(card('g'), fakeApi([[]]), NOW);
  assert.equal(none.ifWait, ''); assert.equal(none.facts.length, 0);
});
test('ORCH-2186: mapCard carries the ideas (text only, at most 12); Save sends how they were sorted', async () => {
  const {UI} = load();
  const it = UI.review.mapCard(card('i', {ideas: ['Customer story', '', 7, ...Array.from({length: 14}, (_, n) => 'idea ' + n)]}), fakeApi([[]]), NOW);
  assert.equal(it.ideas.length, 12); assert.equal(it.ideas[0], 'Customer story');
  assert.equal(UI.review.mapCard(card('j'), fakeApi([[]]), NOW).ideas.length, 0);
  const sent = [];
  const {decks} = await mount(fakeApi([[card('a', {ideas: ['A', 'B', 'C']})]], async b => { sent.push(b); return {ok: true}; }));
  decks[0].o.onDecide(decks[0].items[0], 'ok', {ideas: {keep: [1], no: [3], later: []}});
  await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(sent[0])), {id: 'a', digest: 'd-a', verdict: 'ok', picked: null, note: {ideas: {keep: [1], no: [3], later: []}}});
});
test('ORCH-4983: mapCard carries the answers of each line only when they fit; Save sends the words', async () => {
  const {UI} = load(), ideas = ['A', 'B'], idea_words = [['Drop', 'Keep'], ['Same ticket', 'Different']];
  const map = x => JSON.parse(JSON.stringify(UI.review.mapCard(card('w', x), fakeApi([[]]), NOW).ideaWords ?? null));
  assert.deepEqual(map({ideas, idea_words}), idea_words);
  assert.equal(map({ideas}), null); assert.equal(map({ideas: ['A', ''], idea_words}), null); assert.equal(map({ideas, idea_words: [['Drop']]}), null);
  const sent = [];
  const {decks} = await mount(fakeApi([[card('a', {ideas, idea_words})]], async b => { sent.push(b); return {ok: true}; }));
  decks[0].o.onDecide(decks[0].items[0], 'ok', {picks: {1: 'Keep'}});
  await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(sent[0].note)), {picks: {1: 'Keep'}});
});
test('ORCH-2183: mapCard carries the quote with its day; words taken away or changed are dropped', () => {
  const {UI} = load();
  const at = new Date(NOW.getTime() - 5 * 864e5);
  const it = UI.review.mapCard(card('s', {said: {who: 'person', name: 'Lea', src: 'chat', at: at.toISOString(), words: 'Keep it.', stale: null}}), fakeApi([[]]), NOW);
  assert.equal(it.said.who, 'person'); assert.equal(it.said.name, 'Lea'); assert.equal(it.said.words, 'Keep it.');
  assert.match(it.said.day, /^on \d+ [A-Z][a-z]{2}$/); assert.equal(it.said.stale, '');
  const today = UI.review.mapCard(card('t', {said: {who: 'you', src: 'history', at: NOW.toISOString(), words: 'x'}}), fakeApi([[]]), NOW);
  assert.equal(today.said.day, 'today');
  const gone = UI.review.mapCard(card('g', {said: {who: 'you', src: 'chat', at: NOW.toISOString(), words: 'old', stale: 'changed'}}), fakeApi([[]]), NOW);
  assert.equal(gone.said.words, ''); assert.equal(gone.said.stale, 'changed');
  assert.equal(UI.review.mapCard(card('n', {said: {who: 'agent', words: 'made up'}}), fakeApi([[]]), NOW).said, undefined);
  assert.equal(UI.review.mapCard(card('m'), fakeApi([[]]), NOW).said, undefined);
});
test('ORCH-1108: mapCard names a stuck card Stuck and keeps only a link inside the page as its Open', () => {
  const {UI} = load();
  const c = card('s', {href: '#ticket/t_abc123', answers: [{label: 'Remind', picked: 'nudge'}]}); c.card = {kind: 'stuck', title: 'The helper is idle.'};
  const it = UI.review.mapCard(c, fakeApi([[]]), NOW);
  assert.equal(it.kindLabel, 'Blocked'); assert.equal(it.icon, 'pause'); assert.equal(it.href, '#ticket/t_abc123');
  assert.deepEqual(JSON.parse(JSON.stringify(it.answers)), [{label: 'Remind', picked: 'nudge'}]);
  for (const bad of ['javascript:alert(1)', 'https://x.example/t', '//evil', '#ticket/<b>']) assert.equal(UI.review.mapCard(card('b', {href: bad}), fakeApi([[]]), NOW).href, undefined, bad);
});
test('mapCard keeps option previews and picks a kind label', () => {
  const {UI} = load();
  const c = card('o'); c.card = {kind: 'choice', title: 'Which?', preview: {type: 'options', options: [{id: 'A', title: 'As today', preview: {type: 'page', src: 'reviewed/aa/a.html'}}, {id: 'B', title: 'New', suggested: true}]}};
  const it = UI.review.mapCard(c, fakeApi([[]]), NOW);
  assert.equal(it.kindLabel, 'Choose'); assert.equal(it.preview.options[0].preview.src, '/f/T-1/reviewed/aa/a.html');
  assert.equal(it.preview.options[1].suggested, true);
});

test('mapCard carries the question text, the set, the suggestion and a choice\'s Today picture (ORCH-65)', () => {
  const {UI} = load();
  const c = card('o'); Object.assign(c, {text: 'Now: three counts. Proposal: one.', group: 'Home look', recommended: 'B'});
  c.card = {kind: 'choice', title: 'Which?', preview: {type: 'options', before: {type: 'img', src: 'reviewed/aa/t.png'}, options: [{id: 'A', title: 'One'}, {id: 'B', title: 'Two'}]}};
  const it = UI.review.mapCard(c, fakeApi([[]]), NOW);
  assert.equal(it.text, 'Now: three counts. Proposal: one.'); assert.equal(it.group, 'Home look');
  assert.equal(it.preview.options[1].suggested, true); assert.equal(it.preview.options[0].suggested, false);
  assert.equal(it.preview.before.src, '/f/T-1/reviewed/aa/t.png'); assert.equal(it.suggest, undefined);
  const l = card('l'); l.links = [{label: 'Mockup', url: 'http://127.0.0.1:8780/a.html'}, {label: 'Bad', url: 'javascript:x'}]; l.card = {kind: 'draft', title: 'B'};
  assert.equal(JSON.stringify(UI.review.mapCard(l, fakeApi([[]]), NOW).links), JSON.stringify([{label: 'Mockup', url: 'http://127.0.0.1:8780/a.html'}]));
  const d = card('d'); d.recommended = 'ok'; d.card = {kind: 'draft', title: 'Block'};
  assert.equal(UI.review.mapCard(d, fakeApi([[]]), NOW).suggest, 'ok');
});

test('the deck is text only by default: voice is off', async () => {
  const {decks} = await mount(fakeApi([[card('a')]]));
  assert.equal(decks[0].o.voice, false);
  const w = read('widgets.js');
  assert.match(w, /if\(o\.voice\)voice\.append\(mic,wave\)/);
  assert.match(w, /if\(o\.voice&&!box\)sh\.append\(voice,clips\)/);  // the feedback box (o.attach) brings its own Record
  assert.match(w, /clips:o\.voice\?dr\.clips\.slice\(\):\[\]/);
});

test('an answer is sent with id, digest, verdict, picked and the words', async () => {
  const sent = [];
  const {decks} = await mount(fakeApi([[card('a')]], async b => { sent.push(b); return {ok: true}; }));
  const d = decks[0];
  d.o.onDecide(d.items[0], 'talk', {about: 'C', changes: {text: 'Bigger', clips: [], pins: [{x: 10, y: 20, on: 'after', text: 'here'}]}});
  await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(sent[0])), {id: 'a', digest: 'd-a', verdict: 'talk', picked: 'C', note: {text: 'Bigger', pins: [{n: 1, on: 'after', x: 10, y: 20, text: 'here'}]}});
  d.o.onDecide(d.items[0], 'ok', null);
  await flush();
  assert.equal(sent[1].verdict, 'ok'); assert.equal(sent[1].note, null);
});

test('ORCH-422: with api.attach the sheet gets the feedback box; files land on the ticket before the answer, named in the note', async () => {
  const sent = [], attached = [];
  const api = {...fakeApi([[card('a')]], async b => { sent.push(JSON.parse(JSON.stringify(b))); return {ok: true}; }),
    box: {voice: true, accept: ['png', 'webm']},
    attach: async ({ticket, files}) => { attached.push([ticket, files.map(f => f.name)]); return {ok: true, names: ['shot (2).png', 'voice-note-0931.webm']}; }};
  const {decks} = await mount(api);
  const d = decks[0];
  assert.equal(d.o.attach.voice, true, 'the comment sheet gets the box with Record');
  const files = [{name: 'shot.png', url: 'data:image/png;base64,iVBO'}, {name: 'voice-note-0931.webm', url: 'data:audio/webm;base64,GkXf'}];
  d.o.onDecide(d.items[0], 'talk', {changes: {text: 'Bigger', clips: [], pins: [], files}});
  await flush(); await flush();
  assert.deepEqual(JSON.parse(JSON.stringify(attached)), [['T-1', ['shot.png', 'voice-note-0931.webm']]]);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].files, undefined, 'the files are never sent with the answer');
  assert.match(sent[0].note.text, /^Bigger\n\nI added 2 files to this ticket: shot \(2\)\.png, voice-note-0931\.webm\. Read them first\.$/);
  // files alone, no words: still a note naming them
  d.o.onDecide(d.items[0], 'talk', {changes: {text: '', clips: [], pins: [], files: files.slice(0, 1)}});
  await flush(); await flush();
  assert.match(sent[1].note.text, /^I added 2 files to this ticket/);
});

test('ORCH-422: files that could not be added: no answer is saved, the card comes back', async () => {
  const sent = [];
  const api = {...fakeApi([[card('a')]], async b => { sent.push(b); return {ok: true}; }), box: {voice: true},
    attach: async () => ({ok: false, error: {code: 'error', message: 'x.pdf: no'}})};
  const {decks, toasts} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'talk', {changes: {text: 'see', clips: [], pins: [], files: [{name: 'x.pdf', url: 'data:,x'}]}});
  await flush(); await flush();
  assert.equal(sent.length, 0);
  assert.equal(toasts[0].m, 'x.pdf: no'); assert.equal(toasts[0].k, 'error');
});

test('changed: toast, reload the stack and show the new version', async () => {
  const api = fakeApi([[card('a')], [card('a', {digest: 'd-new'})]], async () => ({ok: false, error: {code: 'changed', message: 'x'}}));
  const {decks, toasts} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'ok', null);
  await flush(); await flush();
  assert.equal(toasts[0].m, 'This card changed. Showing the new version.');
  assert.equal(decks.length, 2);
  assert.equal(decks[1].items[0].digest, 'd-new');
});

test('needs_person: plain sign-in message, error toast, the card returns', async () => {
  const api = fakeApi([[card('a')]], async () => ({ok: false, error: {code: 'needs_person', message: 'x'}}));
  const {decks, toasts} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'ok', null);
  await flush(); await flush();
  assert.match(toasts[0].m, /Sign in to answer: run orch review in your terminal/); assert.equal(toasts[0].k, 'error');
  assert.equal(decks.length, 2); assert.equal(decks[1].items.length, 1);
});

test('needs_person with the server sign-in words (dashboard): shows them, never the terminal (#1918)', async () => {
  const words = 'Sign in to do this: open the dashboard with a sign-in link from orch.';
  const api = fakeApi([[card('a')]], async () => ({ok: false, error: {code: 'needs_person', message: words}}));
  const {decks, toasts} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'ok', null);
  await flush(); await flush();
  assert.equal(toasts[0].m, words); assert.equal(toasts[0].k, 'error');
  assert.doesNotMatch(toasts[0].m, /terminal/);
  assert.equal(decks.length, 2); assert.equal(decks[1].items.length, 1);
});

test('other errors show the message and bring the card back', async () => {
  const api = fakeApi([[card('a')]], async () => ({ok: false, error: {code: 'refused', message: 'Not allowed.'}}));
  const {decks, toasts} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'no', null);
  await flush(); await flush();
  assert.equal(toasts[0].m, 'Not allowed.'); assert.equal(decks.length, 2);
});

test('ORCH-4882: a refused answer opens its own card again, not the next one', async () => {
  const api = fakeApi([[card('a'), card('b'), card('c')]], async () => ({ok: false, error: {code: 'refused', message: 'Pick an option again.'}}));
  const {decks} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'ok', null);
  decks[0].answers.a = {}; decks[0].index = 1;  // the deck moved on to b while the answer was saved
  await flush(); await flush();
  const last = decks[decks.length - 1];
  assert.equal(last.items[last.o.start].id, 'a');
});

// ORCH-5463: a save that fails or is refused must not cost the person the words they typed
test('ORCH-5463: a refused answer brings the card back with the typed words and files, and says so', async () => {
  const api = {...fakeApi([[card('a')]], async () => ({ok: false, error: {code: 'error', message: 'A note is at most 8 KB.'}})), box: {voice: true},
    attach: async () => ({ok: true, names: ['shot.png']})};
  const {decks, toasts} = await mount(api);
  const files = [{name: 'shot.png', url: 'data:image/png;base64,iVBO'}], typed = {text: 'Bigger', clips: [], files};
  decks[0].o.onDecide(decks[0].items[0], 'talk', {changes: {text: 'Bigger', clips: [], pins: [], files}, draft: typed});
  await flush(); await flush();
  assert.equal(toasts[0].m, 'A note is at most 8 KB. Your words are kept.'); assert.equal(toasts[0].k, 'error');
  assert.equal(decks.length, 2); assert.equal(decks[1].items.length, 1);
  assert.deepEqual(JSON.parse(JSON.stringify(decks[1].o.drafts)), {a: {text: 'Bigger', clips: [], files}}, 'the new deck gets the words and files as typed');
});

test('ORCH-5463: no connection, a changed card or a missing sign-in keep the words too; an answer with no words says nothing about them', async () => {
  for (const [answer, said] of [
    [async () => { throw new Error('offline'); }, 'Could not reach orch. Your words are kept.'],
    [async () => ({ok: false, error: {code: 'changed', message: 'x'}}), 'This card changed. Showing the new version. Your words are kept.'],
    [async () => ({ok: false, error: {code: 'needs_person', message: 'Sign in to do this: open the dashboard.'}}), 'Sign in to do this: open the dashboard. Your words are kept.'],
  ]) {
    const {decks, toasts} = await mount(fakeApi([[card('a')]], answer));
    decks[0].o.onDecide(decks[0].items[0], 'talk', {changes: {text: 'Bigger', clips: [], pins: []}, draft: {text: 'Bigger', clips: []}});
    await flush(); await flush();
    assert.equal(toasts[0].m, said);
    assert.equal(decks[1].o.drafts.a.text, 'Bigger');
  }
  const {decks, toasts} = await mount(fakeApi([[card('a')]], async () => ({ok: false, error: {code: 'refused', message: 'Not allowed.'}})));
  decks[0].o.onDecide(decks[0].items[0], 'no', null);
  await flush(); await flush();
  assert.equal(toasts[0].m, 'Not allowed.'); assert.deepEqual(Object.keys(decks[1].o.drafts), []);
});

test('ORCH-5463: words kept in a closed comment box live on when a new card redraws the stack; a card decided elsewhere keeps none', async () => {
  const api = fakeApi([[card('a')], [card('a'), card('b')]]);
  const {decks, page} = await mount(api);
  decks[0].drafts = {a: {text: 'Half a thought', clips: []}, gone: {text: 'x', clips: []}};
  page.reload(); await flush();
  assert.equal(decks.length, 2);
  assert.deepEqual(JSON.parse(JSON.stringify(decks[1].o.drafts)), {a: {text: 'Half a thought', clips: []}});
  const two = await mount(fakeApi([[card('a')], []], async () => ({ok: false, error: {code: 'decided', message: 'Answered on the phone.'}})));
  two.decks[0].o.onDecide(two.decks[0].items[0], 'talk', {changes: {text: 'Bigger', clips: [], pins: []}, draft: {text: 'Bigger', clips: []}});
  await flush(); await flush();
  assert.equal(two.toasts[0].m, 'Answered on the phone.');
});

test('ORCH-2182: the deck is drawn again when the decision-first switch changes (settings that came late too)', async () => {
  let on = false;
  const api = fakeApi([[card('a')]]);
  const {decks, page} = await mount(api, {decisionFirst: () => on});
  await page.tick(); await flush();
  assert.equal(decks.length, 1, 'same stack, same switch: no rebuild');
  on = true;
  await page.tick(); await flush();
  assert.equal(decks.length, 2, 'the switch turned on: drawn again');
  await page.tick(); await flush();
  assert.equal(decks.length, 2);
});
test('polling keeps the deck while nothing changed and while a sheet is open', async () => {
  const api = fakeApi([[card('a')], [card('a')], [card('a'), card('b')], [card('a'), card('b')]]);
  const {decks, page} = await mount(api);
  await page.tick(); await flush();
  assert.equal(decks.length, 1, 'same stack: no rebuild');
  decks[0].busy = true;
  await page.tick(); await flush();
  assert.equal(decks.length, 1, 'open sheet: the deck stays');
  decks[0].busy = false;
  await page.tick(); await flush();
  assert.equal(decks.length, 2); assert.equal(decks[1].items.length, 2);
});

test('empty stack, no sign-in and unreachable states', async () => {
  let m = await mount(fakeApi([[]]));
  assert.match(m.host.textContent, /You're up to date/);
  // ORCH-2094: the empty deck has one next step, See answers, which opens the Answered view
  const st = m.host.all(n => n.opts && n.opts.kind === 'empty')[0];
  assert.equal(st.opts.action.label, 'See answers');
  st.opts.action.onClick(); await flush();
  assert.equal(m.host.all(n => n.attrs['aria-label'] === 'Answered')[0].hidden, false);
  assert.equal(m.host.all(n => n.attrs['aria-label'] === 'Review deck')[0].hidden, true);
  m = await mount({...fakeApi([[]]), stack: async () => { throw Object.assign(new Error('x'), {code: 'needs_person'}); }});
  assert.match(m.host.textContent, /Sign in/); assert.match(m.host.textContent, /run orch review in your terminal/i);
  m = await mount({...fakeApi([[]]), stack: async () => { throw new Error('down'); }});
  assert.match(m.host.textContent, /Can't reach orch/);
});

const entry = (decision, extra = {}) => ({
  id: 'core:q:T-1:q4', ticket: 'T-1', by: 'Severin', via: 'phone', at: new Date(2026, 10, 15, 10, 42).toISOString(),
  card: {kind: 'choice', title: 'Home: which layout?', preview: {type: 'options', options: [{id: 'A', title: 'As today', preview: {type: 'page', src: 'reviewed/aa/a.html'}}, {id: 'C', title: 'Questions first', preview: {type: 'page', src: 'reviewed/aa/c.html'}}]}},
  shown: {digest: 'x', copy: 'reviewed/aa/', files: {'c.html': 'h'}},
  decision, ...extra,
});

test('answerRecord: a sent-back Check says what happens next', () => {
  const {UI} = load();
  const t = UI.answerRecord(entry({action: 'send_back', changes: ['Add shipping']}, {card: {kind: 'check', title: 'Result'}}), {now: NOW}).textContent;
  assert.match(t, /Your note went to the helper for a new version\./); assert.doesNotMatch(t, /Kept exactly/);
});

test('answerRecord: title, verdict words, by · via · time, taken option, pins and words', () => {
  const {UI} = load();
  const rec = UI.answerRecord(entry({action: 'use_with_changes', picked: 'C', changes: ['Put questions on top', 'Show the month'],
    words: {text: 'Take C, but questions on top.', voice: []}, pins: [{n: 1, on: 'option C', x: 30, y: 62, text: 'Show the month here'}]}), {fileUrl: (e, r) => '/f/' + r, now: NOW});
  const t = rec.textContent;
  assert.match(t, /Home: which layout\?/); assert.match(t, /Use C with 2 changes/);
  assert.match(t, /Severin · phone · today 10:42/);
  assert.match(t, /A · As today/); assert.match(t, /C · Questions first/);
  assert.equal(rec.byClass('taken').length, 1); assert.equal(rec.byClass('dim').length, 1);
  assert.equal(rec.byClass('taken')[0].children[0].byClass('swipe-pin').length, 1, 'the pin sits on the taken option');
  assert.match(t, /Take C, but questions on top\./); assert.match(t, /Spot 1 on option C: Show the month here/);
  assert.match(t, /View reviewed version/); assert.match(t, /Kept exactly as you saw it\./);
  const link = rec.byClass('btn').find(n => n.tag === 'a'); assert.equal(link.href, '/f/reviewed/aa/c.html');
  assert.ok(rec.byClass('decision-verdict')[0].className.includes('ok'));
});

test('ORCH-4896: Put it live is the one name in Answered; Kept exactly only where a file or picture was shown', () => {
  const {UI} = load();
  const said = (d, extra) => UI.answerRecord(entry(d, extra), {now: NOW}).textContent;
  const live = said({action: 'approve', allows: 'Merge'}, {card: {kind: 'link', title: 'Price list 2027', ok_label: 'Merge'}});
  assert.match(live, /Put it live/); assert.doesNotMatch(live, /Merge/);
  assert.match(said({action: 'approve', allows: 'Send it'}, {card: {kind: 'link', title: 'Mail', ok_label: 'Send it'}}), /Send it/);
  const plain = said({action: 'use', picked: 'Seehaus'}, {shown: {}, card: {kind: 'choice', title: 'Which restaurant?', preview: {type: 'options', options: [{id: 'Seehaus', title: 'Seehaus'}]}}});
  assert.match(plain, /Use Seehaus/); assert.doesNotMatch(plain, /Kept exactly/);
});

test('answerRecord: a plain question (options without pictures) shows no empty tiles and no doubled names (ORCH-110)', () => {
  const {UI} = load();
  const plain = {kind: 'choice', title: 'Which name for the export?', preview: {type: 'options', options: [{id: 'Export', title: 'Export'}, {id: 'Download', title: 'Download'}]}};
  const rec = UI.answerRecord(entry({action: 'use', picked: 'Export'}, {card: plain, shown: null}), {now: NOW});
  assert.equal(rec.byClass('opt-thumb').length, 0); assert.equal(rec.byClass('decision-shown').length, 0);
  assert.match(rec.textContent, /Use Export/); assert.doesNotMatch(rec.textContent, /Export · Export/);
  assert.equal(UI.cardShown({card: plain, ticket: 'T-1'}), null, 'the ticket page shows no empty picture tiles either');
});

test('ORCH-4884: an ideas answer under Answered says how it was sorted, not "Looks good"', () => {
  const {UI} = load();
  vm.runInNewContext(read('widgets.js').match(/^UI\.ideasWord=.*$/m)[0], {UI});  // the page's own words (widgets.js)
  const rec = d => UI.answerRecord(entry({action: 'approve', ...d}, {card: {kind: 'draft', title: 'Which ideas?'}}), {now: NOW}).byClass('decision-verdict')[0].textContent;
  assert.equal(rec({ideas: {keep: ['A'], no: ['B'], later: ['C']}}), '1 kept, 1 no, 1 for later');
  assert.equal(rec({ideas: {keep: ['A', 'B'], no: [], later: []}}), '2 kept, 0 no');
  assert.equal(rec({}), 'Looks good');
});

test('ORCH-4983: a card whose lines have their own answers says under Answered how many were answered', () => {
  const {UI} = load();
  vm.runInNewContext(read('widgets.js').match(/^UI\.picksWord=.*$/m)[0], {UI});
  const rec = UI.answerRecord(entry({action: 'approve', picks: {1: 'Drop', 3: 'Keep'}}, {card: {kind: 'draft', title: 'Triage'}}), {now: NOW});
  assert.equal(rec.byClass('decision-verdict')[0].textContent, '2 answered');
});
test('answerRecord: words per action, text via textContent, relation lines', () => {
  const {UI} = load();
  const w = (a, k) => UI.review.verdictWord({card: k || {kind: 'draft', ok_label: 'Build it'}, decision: a});
  assert.equal(w({action: 'approve'}), 'Build it'); assert.equal(w({action: 'send_back'}), 'Sent back for changes');
  assert.equal(w({action: 'dont'}), "Don't do"); assert.equal(w({action: 'dont'}, {kind: 'check'}), 'Keep working');
  assert.equal(w({action: 'none_of_these'}), 'None of these'); assert.equal(w({action: 'use', picked: 'B'}), 'Use B');
  const evil = '<img src=x onerror=alert(1)>';
  const rec = UI.answerRecord(entry({action: 'send_back', words: {text: evil}, replaced_by: 'q5'}), {now: NOW});
  assert.ok(rec.byClass('decision-words')[0].children[0].textContent === evil);
  assert.match(rec.textContent, /Replaced by a later answer\./); assert.ok(rec.classList.contains('replaced'));
  assert.ok(rec.byClass('decision-verdict')[0].className.includes('talk'));
  assert.match(UI.answerRecord(entry({action: 'approve', replaces: 'q3'}), {now: NOW}).textContent, /Replaces your earlier answer\./);
});

test('own words on a question are an answer, never "Sent back for changes" (ORCH-5102)', () => {
  const {UI} = load(), words = 'Neither. ' + 'x'.repeat(1491);
  const d = {action: 'send_back', summary: words, changes: [words], words: {text: words}};
  for (const card of [{}, null, {kind: 'choice', title: 'Which size?'}]) {
    const rec = UI.answerRecord(entry(d, {card}), {now: NOW});
    assert.equal(rec.byClass('decision-verdict')[0].textContent, 'Answered in your words');
    assert.equal(rec.byClass('decision-words')[0].children[0].textContent, words);
    const now = UI.appliesNow([entry(d, {card})], {});
    assert.match(now.textContent, /Answered in your words/); assert.equal(now.textContent.split(words).length, 2, 'the words once');
  }
  assert.equal(UI.review.verdictWord(entry(d, {card: {kind: 'draft'}})), 'Sent back for changes');
  assert.equal(UI.review.verdictWord(entry(d, {card: {}, ideas: ['A', 'B']})), 'Sent back for changes');
});

test('appliesNow: the newest answer nobody replaced, with its changes', () => {
  const {UI} = load();
  assert.equal(UI.appliesNow([]), null);
  const old = entry({action: 'send_back', summary: 'Sent back', replaced_by: 'q5'}, {at: new Date(2026, 10, 14, 9, 0).toISOString()});
  const cur = entry({action: 'use_with_changes', picked: 'C', summary: 'Use “Questions first” (C) with 2 changes', changes: ['One', 'Two']});
  const s = UI.appliesNow([old, cur], {});
  assert.match(s.textContent, /What applies now/); assert.match(s.textContent, /Use “Questions first” \(C\) with 2 changes/);
  assert.match(s.textContent, /One/); assert.doesNotMatch(s.textContent, /Sent back/);
});

test('reviewFetchApi: urls for files, 401 means sign in, answer errors are data', async () => {
  const {UI} = load();
  const calls = [];
  const f = async (u, init) => { calls.push([u, init]); if (u === '/api/stack') return {ok: false, status: 401, json: async () => ({})};
    if (u === '/api/answer') return {ok: false, status: 409, json: async () => ({ok: false, error: {code: 'changed', message: 'c'}})};
    return {ok: true, status: 200, json: async () => ({workspace: 'Demo', cards: [1]})}; };
  const api = UI.reviewFetchApi('', f);
  assert.equal(api.fileUrl({ticket: 'T 1'}, 'reviewed/abc123/a b.png'), '/api/file?t=T%201&c=abc123&n=a%20b.png');
  assert.equal(api.fileUrl({ticket: 'T'}, 'etc/passwd'), '');
  await assert.rejects(api.stack(), e => e.code === 'needs_person');
  assert.deepEqual(JSON.parse(JSON.stringify(await api.answer({id: 'a'}))), {ok: false, error: {code: 'changed', message: 'c'}});
  assert.equal(calls.at(-1)[1].method, 'POST');
  const f2 = async () => ({ok: true, status: 200, json: async () => ({workspace: 'Demo', cards: [1]})});
  const api2 = UI.reviewFetchApi('', f2); assert.deepEqual(await api2.stack(), [1]); assert.equal(api2.workspace, 'Demo');
  // ORCH-2187 (Focused review F): the page served by orch follows the workspace's switch, read with every list
  assert.equal(api2.decisionFirst, false, 'no key: the card as before');
  let on = true;
  const api3 = UI.reviewFetchApi('', async () => ({ok: true, status: 200, json: async () => ({workspace: 'Demo', cards: [], ...(on ? {decision_first: true} : {})})}));
  assert.equal(api3.decisionFirst, false); await api3.stack(); assert.equal(api3.decisionFirst, true);
  on = false; await api3.stack(); assert.equal(api3.decisionFirst, false, 'turned off: back at the next list');
  assert.match(read('review-boot.js'), /decisionFirst:\(\)=>api\.decisionFirst===true/, 'orch review passes it to the page');
});

test('review.html has no inline script, inline handler or external url', () => {
  const h = read('review.html') + read('review-boot.js');
  assert.ok(!/<script(?![^>]*\bsrc=)[^>]*>/.test(read('review.html')), 'no inline script');
  assert.ok(!/\son[a-z]+\s*=/.test(read('review.html')), 'no inline handlers');
  assert.ok(!/https?:\/\//.test(h.replace(/http:\/\/www\.w3\.org\/2000\/svg/g, '')), 'no external url');
});

test('onChange: called with the deck when it is built and after every move or answer (the dashboard side list)', async () => {
  const seen = [];
  const {decks} = await mount(fakeApi([[card('a'), card('b')]]), {onChange: d => seen.push(d.items.length)});
  assert.deepEqual(seen, [2]);
  decks[0].o.onChange();
  assert.deepEqual(seen, [2, 2]);
});

// ORCH-183 A2: Undo in the deck took the card back on screen while the answer was already saved. An answer now waits
// (o.hold) before it is sent; Undo in that time means nothing is saved; leaving the page saves what waits.
test('an answer waits before it is saved: Undo in that time sends nothing', async () => {
  const sent = [];
  const {decks, page} = await mount(fakeApi([[card('a'), card('b')]], async b => { sent.push(b); return {ok: true}; }), {hold: 40});
  const d = decks[0];
  d.o.onDecide(d.items[0], 'ok', null);
  await flush();
  assert.equal(sent.length, 0, 'not saved yet');
  assert.equal(d.o.canUndo(d.items[0]), true, 'the deck may offer Undo');
  d.o.onUndo(d.items[0]);
  await new Promise(r => setTimeout(r, 60));
  assert.equal(sent.length, 0, 'Undo took it back for real');
  assert.equal(d.o.canUndo(d.items[0]), false);
  assert.equal(page.held, 0);
});

test('a held answer is saved when its time is up, and Undo is no longer offered', async () => {
  const sent = [];
  const {decks} = await mount(fakeApi([[card('a')]], async b => { sent.push(b); return {ok: true}; }), {hold: 20});
  const d = decks[0];
  let synced = 0; d.syncUndo = () => { synced++; };
  d.o.onDecide(d.items[0], 'no', null);
  await new Promise(r => setTimeout(r, 40));
  assert.equal(sent.length, 1); assert.equal(sent[0].verdict, 'no');
  assert.equal(d.o.canUndo(d.items[0]), false, 'saved: no Undo');
  assert.equal(synced, 1, 'the deck is told to turn its Undo button off');
});

test('leaving the page saves every answer that still waits', async () => {
  const sent = [];
  const {decks, page} = await mount(fakeApi([[card('a'), card('b')]], async b => { sent.push(b); return {ok: true}; }), {hold: 60000});
  decks[0].o.onDecide(decks[0].items[0], 'ok', null);
  decks[0].o.onDecide(decks[0].items[1], 'talk', {changes: {text: 'Shorter', pins: []}});
  page.destroy();
  await flush();
  assert.deepEqual(sent.map(b => b.id).sort(), ['a', 'b']);
});

test('a held answer keeps its card out of a refreshed stack; after Undo the card may come back', async () => {
  const api = fakeApi([[card('a'), card('b')], [card('a'), card('b')], [card('a'), card('b'), card('c')]]);
  const {decks, page} = await mount(api, {hold: 60000});
  decks[0].answers.a = {verdict: 'ok', item: decks[0].items[0]}; decks[0].o.onDecide(decks[0].items[0], 'ok', null);  // as the deck does
  await page.tick(); await flush();
  assert.equal(decks.length, 1, 'same open cards: no rebuild');
  delete decks[0].answers.a; decks[0].o.onUndo(decks[0].items[0]);
  await page.tick(); await flush();
  assert.equal(decks.length, 2, 'a new card arrived');
  assert.deepEqual(decks[1].items.map(i => i.id), ['a', 'b', 'c'], 'the card taken back is waiting again');
});

// ORCH-183 A3: a Test results card shows its own files (a picture, a page) as tiles.
test('mapCard: the files of a Check card become tiles with urls; unknown types are plain files; no url, no tile', () => {
  const {UI} = load();
  const c = {id: 'core:review:t_x', ticket: 'T-1', key: 'review', digest: 'd', card: {kind: 'check', title: 'Done', then: 'x',
    files: [{name: 'Cover photo', type: 'img', ref: 'evidence/shop.png'}, {name: 'Result', type: 'page', ref: 'evidence/result.html'},
      {name: 'Catalogue', type: 'zip', ref: 'evidence/c.pdf'}, {name: '', type: 'img', ref: 'evidence/x.png'}, {name: 'Bad', ref: 7}]}};
  const it = UI.review.mapCard(c, {fileUrl: (k, ref) => ref === 'evidence/c.pdf' ? '' : '/f/' + ref}, NOW);
  assert.deepEqual(JSON.parse(JSON.stringify(it.files)), [{label: 'Cover photo', type: 'img', src: '/f/evidence/shop.png'}, {label: 'Result', type: 'page', src: '/f/evidence/result.html'}]);
  assert.equal(UI.review.mapCard(card('a'), fakeApi([[]]), NOW).files.length, 0);
});

test('mapCard: own answer buttons pass through (label and pick, at most 4)', () => {
  const {UI} = load();
  const it = UI.review.mapCard(card('a', {answers:[{label:'Not now', picked:'Not now'}, {label:'', picked:'x'}, {label:'Start', picked:7}, {label:'Start', picked:'Start'}]}), fakeApi([[]]), NOW);
  assert.equal(JSON.stringify(it.answers), JSON.stringify([{label:'Not now', picked:'Not now'}, {label:'Start', picked:'Start'}]));
  assert.equal(UI.review.mapCard(card('b'), fakeApi([[]]), NOW).answers.length, 0);
});

test('answerRecord: every card names its ticket and a title, never a bare "Answered" (ORCH-172)', () => {
  const {UI} = load();
  const untitled = {kind: 'choice', preview: {type: 'options', options: [{id: 'Yes', title: 'Yes'}, {id: 'No', title: 'No'}]}};
  const long = 'Which helper should the always-on session in Focus be? A: the Chat helper itself, shown in Focus with its screen and a terminal command, or B: a separate manager.';
  const rec = UI.answerRecord(entry({action: 'use', picked: 'No'}, {card: untitled, ticket_key: 'ORCH-147', ticket_title: 'Focus: always-on manager', text: long, shown: null}), {now: NOW, ticketHref: id => '#ticket/' + id});
  const h3 = rec.all(n => n.tag === 'h3')[0].textContent;
  assert.notEqual(h3, 'Answered'); assert.match(h3, /^Which helper should the always-on session/); assert.ok(h3.length <= 121 && h3.endsWith('…'));
  const link = rec.all(n => n.tag === 'a' && n.href === '#ticket/T-1')[0];
  assert.ok(link, 'the ticket key and title link to the ticket'); assert.equal(link.textContent, 'ORCH-147 · Focus: always-on manager');
  assert.equal(UI.answerRecord(entry({action: 'approve'}, {card: {}, ticket_title: 'Fix the date', shown: null}), {now: NOW}).all(n => n.tag === 'h3')[0].textContent, 'Fix the date');
  const own = UI.answerRecord(entry({action: 'approve'}, {ticket_key: 'ORCH-147', ticket_title: 'Focus'}), {now: NOW, showTicket: false});
  assert.doesNotMatch(own.textContent, /ORCH-147/, 'the ticket page does not repeat its own key');
});

test('answerRecord: a card with nothing to show gets no empty "Reviewed" tile (ORCH-172)', () => {
  const {UI} = load();
  const rec = UI.answerRecord(entry({action: 'approve'}, {card: {kind: 'draft', preview: {type: 'doc'}}, shown: null}), {now: NOW});
  assert.equal(rec.byClass('decision-shown').length, 0); assert.doesNotMatch(rec.textContent, /Reviewed/);
  const words = UI.answerRecord(entry({action: 'approve'}, {card: {kind: 'check', title: 'Done', preview: {type: 'doc', heading: 'What was done', paras: ['Fixed it.']}}, shown: null}), {now: NOW});
  assert.equal(words.byClass('decision-shot').length, 1, 'a words preview keeps its tile');
});

test('a click on a tile opens it large with the card\'s other tiles a step away (ORCH-172)', () => {
  const {UI, document} = load();
  const rec = UI.answerRecord(entry({action: 'approve'}, {card: {kind: 'draft', title: 'Tickets board', preview: {type: 'compare', before: {type: 'img', src: 'reviewed/aa/before.png'}, after: {type: 'img', src: 'reviewed/aa/after.png'}}}}), {fileUrl: (e, r) => '/f/' + r, now: NOW});
  const tiles = rec.byClass('decision-shot');
  assert.equal(tiles.length, 2); assert.equal(tiles[1].attrs['aria-label'], 'Open After large');
  assert.equal(tiles[0].children[0].children[0].alt, 'Before', 'every picture has a name');
  tiles[1].fire('click');
  const d = document.body.children.at(-1);
  assert.equal(d.tag, 'dialog'); assert.ok(d.open); assert.ok(d.className.includes('review-viewer'));
  assert.match(d.textContent, /After/); assert.match(d.textContent, /2 of 2/);
  assert.equal(d.byClass('review-viewer-body')[0].children[0].src, '/f/reviewed/aa/after.png');
  d.fire('keydown', {key: 'ArrowLeft'});
  assert.match(d.textContent, /1 of 2/); assert.equal(d.byClass('review-viewer-body')[0].children[0].src, '/f/reviewed/aa/before.png');
});

test('a words preview opens in full in the large view, not cut (ORCH-172)', () => {
  const {UI, document} = load();
  const paras = ['In short: helpers waiting for checks no longer take a place.', 'Merged on green with tests.', 'Third paragraph the tile does not show.'];
  const rec = UI.answerRecord(entry({action: 'approve'}, {card: {kind: 'check', title: 'Helpers waiting', preview: {type: 'doc', heading: 'What was done', paras}}, shown: null}), {now: NOW});
  assert.doesNotMatch(rec.textContent, /Third paragraph/);
  rec.byClass('decision-shot')[0].fire('click');
  const d = document.body.children.at(-1);
  paras.forEach(p => assert.ok(d.textContent.includes(p)));
});

test('the large view of a words box uses the card\'s own words box when the kit has it (steps, rows, status) (ORCH-183)', () => {
  const {UI, document} = load();
  let got = null;
  UI.docBox = (pv, tag) => { got = [pv, tag]; const n = document.createElement('div'); n.className = 'doc'; n.textContent = 'BOX'; return n; };
  const pv = {type: 'doc', heading: 'What goes out · 2 changes', rows: [{title: 'One', n: 1}], steps: ['a']};
  UI.reviewViewer([{label: 'Release', preview: pv}], 0, {title: 'Release 32'});
  const d = document.body.children.at(-1);
  assert.equal(got[0], pv); assert.equal(got[1], 'h3');
  assert.match(d.textContent, /BOX/);
});

// ORCH-477 (owner pick B): a result's PDF is a PDF tile (its first page shows), and every file opens large in the page:
// a PDF in the browser's own view without its toolbar, with "Open in new tab" inside the viewer.
test('mapCard: a PDF file is a pdf tile, by its type or its name', () => {
  const {UI} = load();
  const c = {id: 'core:review:t_x', ticket: 'T-1', key: 'review', digest: 'd', card: {kind: 'check', title: 'Done',
    files: [{name: 'Weekly report.pdf', type: 'file', ref: 'evidence/r.pdf'}, {name: 'Flyer', type: 'pdf', ref: 'evidence/f.pdf'}, {name: 'notes.md', type: 'file', ref: 'evidence/n.md'}]}};
  const it = UI.review.mapCard(c, {fileUrl: (k, ref) => '/f/' + ref}, NOW);
  assert.deepEqual(it.files.map(f => f.type), ['pdf', 'pdf', 'file']);
});
test('the large view shows a PDF in the browser\'s own view and keeps "Open in new tab" inside', () => {
  const {UI, document} = load();
  UI.reviewViewer([{label: 'Weekly report.pdf', src: '/f/r.pdf', open: '/f/r.pdf', preview: {type: 'pdf'}}, {label: 'notes.md', src: '/f/n.md', open: '/f/n.md', preview: {type: 'file'}}], 0, {title: 'Weekly report'});
  const d = document.body.children.at(-1), body = d.byClass('review-viewer-body')[0];
  assert.equal(body.children[0].tag, 'object'); assert.equal(body.children[0].type, 'application/pdf');
  const out = d.all(n => n.tag === 'a')[0];
  assert.equal(out.textContent, 'Open in new tab'); assert.equal(out.href, '/f/r.pdf'); assert.equal(out.target, '_blank'); assert.equal(out.hidden, false);
  d.fire('keydown', {key: 'ArrowRight'});
  assert.match(body.textContent, /cannot be shown here/); assert.equal(out.href, '/f/n.md');
});

// ORCH-848: Run it now cards in the deck
const runRow = (id, extra = {}) => card(id, {phone_run: true, run_last: {exit: 1, output: 'x', error: 'e'},
  card: {kind: 'run', title: 'Turn on the second look', ok_label: 'I ran it', no_label: 'Leave it off for now',
    run: {v: 1, command: 'orch config set workflow.reviewer_look on', argv: ['orch'], cwd: '~/w', class: 'orch', exe: 'orch', changes: 'c', undo: 'u'}}, ...extra});

test('a run card maps to a Run item with its command, its other answer and the phone flag', () => {
  const {UI} = load();
  const it = UI.review.mapCard(runRow('r'), fakeApi([[]]), NOW);
  assert.equal(it.kind, 'run'); assert.equal(it.kindLabel, 'Run'); assert.equal(it.icon, 'code');
  assert.equal(it.run.command, 'orch config set workflow.reviewer_look on');
  assert.equal(it.noLabel, 'Leave it off for now'); assert.equal(it.okLabel, 'I ran it');
  assert.equal(it.phoneRun, true); assert.equal(it.runLast.exit, 1);
  assert.equal(UI.review.mapCard(card('d'), fakeApi([[]]), NOW).run, undefined);
});

test('the deck gets api.run for a run card and an answer made by running is not sent again', async () => {
  const runs = [], answers = [];
  const api = fakeApi([[runRow('r')]], async b => { answers.push(b); return {ok: true}; });
  api.run = async x => { runs.push(x); return {ok: true, exit: 0, output: 'done'}; };
  const {decks} = await mount(api);
  const d = decks[0];
  const res = await d.o.onRun(d.items[0], {confirmed: true});
  assert.equal(res.ok, true);
  assert.deepEqual(JSON.parse(JSON.stringify(runs)), [{id: 'r', digest: 'd-r', confirmed: true}]);
  d.o.onDecide(d.items[0], 'ok', {ran: true});
  await flush();
  assert.equal(answers.length, 0, 'Run it now already answered the card');
});

test('the other answer of a run card goes the usual way', async () => {
  const answers = [];
  const {decks} = await mount(fakeApi([[runRow('r')]], async b => { answers.push(b); return {ok: true}; }));
  decks[0].o.onDecide(decks[0].items[0], 'no', null);
  await flush();
  assert.equal(answers.length, 1); assert.equal(answers[0].verdict, 'no');
});

test('without api.run the card says it cannot run', async () => {
  const {decks} = await mount(fakeApi([[runRow('r')]]));
  const res = await decks[0].o.onRun(decks[0].items[0], {});
  assert.equal(res.ok, false);
});

test('UI.moreText: a text of more than three lines is cut; o.node (an editable field) is cut the same way (ORCH-1696)', () => {
  const {UI, document} = load();
  const short = UI.moreText('One line.');
  assert.ok(!short.classList.contains('clamped'));
  const lines = UI.moreText('a\nb\nc\nd');
  assert.ok(lines.classList.contains('clamped'), 'four short lines are cut');
  const field = document.createElement('button');
  const w = UI.moreText('x'.repeat(400), {node: field});
  assert.equal(w.children[0], field, 'the field shows, not a plain line');
  assert.ok(w.classList.contains('clamped'));
  assert.equal(w.children[1].textContent, 'Show more');
});
// ORCH-1847: orch marks a plain reversible question one_tap; the page passes it on and saves the tap as the usual answer
const plainQ = (extra = {}) => card('core:q:t_1:q1', {key: 'q1', ticket_key: 'PIL-2', recommended: 'Tuesday', one_tap: true, text: 'The supplier can deliver on Tuesday or Thursday. Which day?',
  card: {kind: 'choice', title: 'The supplier can deliver on Tuesday or Thursday. Which day?', preview: {type: 'options', options: [{id: 'Tuesday', title: 'Tuesday'}, {id: 'Thursday', title: 'Thursday'}]}}, ...extra});
test('one tap: mapCard passes one_tap only for a choice; the tap is saved once as the plain answer, after the Undo time', async () => {
  const {UI} = load();
  assert.equal(UI.review.mapCard(plainQ(), fakeApi([[]]), NOW).oneTap, true);
  assert.equal(UI.review.mapCard(plainQ({one_tap: 'yes'}), fakeApi([[]]), NOW).oneTap, false);
  assert.equal(UI.review.mapCard(card('a', {one_tap: true}), fakeApi([[]]), NOW).oneTap, false, 'not a choice: never one tap');
  const sent = [];
  const {decks} = await mount(fakeApi([[plainQ()]], async b => { sent.push(b); return {ok: true}; }), {hold: 20});
  decks[0].o.onDecide(decks[0].items[0], 'ok', {picked: 'Thursday'});
  await flush();
  assert.equal(sent.length, 0, 'held for Undo first');
  await new Promise(r => setTimeout(r, 40));
  assert.deepEqual(JSON.parse(JSON.stringify(sent)), [{id: 'core:q:t_1:q1', digest: 'd-core:q:t_1:q1', verdict: 'ok', picked: 'Thursday', note: null}]);
});
// ORCH-3005: Review lists plain choices with the suggested one first, as Home and the ticket page (QuestionCard) do;
// options with pictures keep their asked order (A, B, C)
test('plain choices: the suggested one first; picture options keep their order', () => {
  const {UI} = load();
  const ids = c => UI.review.mapCard(c, fakeApi([[]]), NOW).preview.options.map(o => o.id);
  assert.deepEqual(ids(plainQ({recommended: 'Thursday'})), ['Thursday', 'Tuesday'], 'suggested first');
  assert.deepEqual(ids(plainQ()), ['Tuesday', 'Thursday'], 'already first: unchanged');
  assert.deepEqual(ids(plainQ({recommended: ''})), ['Tuesday', 'Thursday'], 'no suggestion: asked order');
  const pics = card('core:q:t_1:q2', {recommended: 'B', card: {kind: 'choice', title: 'Which layout?', preview: {type: 'options', options: [{id: 'A', title: 'As today', preview: {type: 'doc'}}, {id: 'B', title: 'New', preview: {type: 'doc'}}]}}});
  assert.deepEqual(ids(pics), ['A', 'B'], 'lettered options with pictures keep A, B');
});
test('one tap on a question answered elsewhere (Home, the phone): says so and reloads; a stale one shows the new version', async () => {
  const api = fakeApi([[plainQ()], []], async () => ({ok: false, error: {code: 'decided', message: 'Answered already on Home by severin.'}}));
  const {decks, toasts} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'ok', {picked: 'Thursday'});
  await flush(); await flush();
  assert.equal(toasts[0].m, 'Answered already on Home by severin.');
  const st = fakeApi([[plainQ()], [plainQ({digest: 'd-new'})]], async () => ({ok: false, error: {code: 'changed', message: 'x'}}));
  const b = await mount(st);
  b.decks[0].o.onDecide(b.decks[0].items[0], 'ok', {picked: 'Thursday'});
  await flush(); await flush();
  assert.equal(b.toasts[0].m, 'This card changed. Showing the new version.');
  assert.equal(b.decks[1].items[0].digest, 'd-new');
});

// Review overhaul (owner's picks 25 Nov 2026): the twelve card names, what holds up work first, the result card's title.
test('R3 B: a card shows the name orch gave its kind; a card without one gets its lane from its plain kind', () => {
  const {UI} = load();
  const q = UI.review.mapCard(card('q', {card_kind: {family: 'answer', kind: 'question', name: 'Question', lane: 'holds_up'}}), fakeApi([[]]), NOW);
  assert.equal(q.kindLabel, 'Question'); assert.equal(q.icon, 'comment'); assert.equal(q.lane, 'holds_up'); assert.equal(q.laneName, 'Holds up work now');
  const old = UI.review.mapCard(card('o'), fakeApi([[]]), NOW);
  assert.equal(old.kindLabel, 'Draft'); assert.equal(old.lane, 'look');
  const stuck = UI.review.mapCard(card('s', {card: {kind: 'stuck', title: 'x'}}), fakeApi([[]]), NOW);
  assert.equal(stuck.lane, 'holds_up');
  const bad = UI.review.mapCard(card('b', {card_kind: {name: 'X', lane: 'nowhere'}}), fakeApi([[]]), NOW);
  assert.equal(bad.lane, 'look', 'an unknown lane is never trusted');
});

test('Test results keeps its check icon with the current and legacy card kind', () => {
  const {UI} = load();
  for (const kind of ['test_results', 'check_result']) {
    const result = UI.review.mapCard(card('result', {card_kind: {family: 'look', kind, name: 'Test results', lane: 'look'}}), fakeApi([[]]), NOW);
    assert.equal(result.kindLabel, 'Test results');
    assert.equal(result.icon, 'check');
    assert.equal(result.lane, 'look');
  }
});

test('R2 A: the deck gets what holds up work first, the stack order inside a lane', async () => {
  const look = (id) => card(id, {card_kind: {family: 'look', kind: 'pictures', name: 'Pictures', lane: 'look'}});
  const ask = (id) => card(id, {card_kind: {family: 'answer', kind: 'question', name: 'Question', lane: 'holds_up'}});
  const live = (id) => card(id, {card_kind: {family: 'click', kind: 'put_live', name: 'Put it live', lane: 'click'}});
  const {decks} = await mount(fakeApi([[look('l1'), ask('a1'), live('p1'), look('l2'), ask('a2')]]));
  assert.deepEqual(decks.at(-1).items.map(i => i.id), ['a1', 'a2', 'p1', 'l1', 'l2']);
});

test('R6 A: a finished-work card says what changed as its title, the ticket stays in the quiet line', () => {
  const {UI} = load();
  const c = card('r', {ticket_title: 'Spring sale', card: {kind: 'check', title: 'Spring sale', preview: {type: 'doc', headline: 'The spring sale email is written, with a phone version.', paras: ['x']}}});
  const it = UI.review.mapCard(c, fakeApi([[]]), NOW);
  assert.equal(it.title, 'The spring sale email is written, with a phone version.');
  assert.equal(it.ticketTitle, 'Spring sale');
  assert.equal(it.preview.headline, undefined, 'the headline is not shown twice');
});

test('ORCH-2521: a headline in helper shorthand (pull request number, port, item code) is no title; the ticket name is', () => {
  const {UI} = load();
  for (const head of ['O-02 A built in draft PR 3487: a click beside a dialog closes it', '201 sketches + 12 wording options live at :8783.', 'Merged pull request #3501']) {
    const c = card('r', {ticket_title: 'Dialogs close only with Esc', card: {kind: 'check', title: 'Dialogs close only with Esc', preview: {type: 'doc', headline: head, paras: ['x']}}});
    const it = UI.review.mapCard(c, fakeApi([[]]), NOW);
    assert.equal(it.title, 'Dialogs close only with Esc', head);
    assert.equal(it.preview.headline, head, 'the headline stays inside the card');
  }
  const ok = card('s', {ticket_title: 'Plan', card: {kind: 'check', title: 'Plan', preview: {type: 'doc', headline: 'The top-10 list sends at 08:00.', paras: ['x']}}});
  assert.equal(UI.review.mapCard(ok, fakeApi([[]]), NOW).title, 'The top-10 list sends at 08:00.', 'plain words with numbers stay the title');
});

test('Reviewer mode propose: the card carries the proposal and suggests its button', () => {
  const {UI} = load();
  const c = card('p', {recommended: 'ok', proposal: {verdict: 'accept', why: 'every part has evidence'}, card: {kind: 'check', title: 'T'}});
  const it = UI.review.mapCard(c, fakeApi([[]]), NOW);
  assert.deepEqual({...it.proposal}, {verdict: 'accept', why: 'every part has evidence'});
  assert.equal(it.suggest, 'ok');
  assert.equal(UI.review.mapCard(card('z', {proposal: {verdict: 'merge'}}), fakeApi([[]]), NOW).proposal, undefined);
});

// ORCH-2184 (Focused review C) / W-038 improved 28 Nov (owner: "still add Waiting / Answered and add Quick look, Short
// decision and Take your time as well"): the groups are filters in the Waiting / Answered row
const grp = (id, g, extra = {}) => card(id, {attention: {group: g, why: 'x'}, ...extra});
const mountTiles = async (stack, o = {}) => {
  const env = load(), host = new N('main');
  const answers = [];
  const api = fakeApi([stack], async b => { answers.push(b); return {ok: true}; });
  const page = env.UI.reviewPage(host, api, {poll: 0, now: NOW, hold: 0, ...o});
  await flush();
  const nav = () => host.byClass('segmented')[0];
  const btn = key => nav().children.find(b => (b.dataset.group || b.dataset.show) === key);
  const shown = () => nav().children.filter(b => !b.hidden).map(b => b.textContent.trim());
  return {...env, host, page, nav, btn, shown, answers};
};
test('ORCH-2184: mapCard carries the group (unknown is a Short decision, never quick) and a real due time', () => {
  const {UI} = load(), m = c => JSON.parse(JSON.stringify(UI.review.mapCard(c, fakeApi([[]]), NOW)));
  assert.deepEqual(m(grp('a', 'quick')).attention, {group: 'quick', name: 'Quick look', why: 'x'});
  assert.equal(m(grp('a', 'fast')).attention.group, 'short');
  assert.equal(m(card('a')).attention.group, 'short');
  assert.equal(m(card('a', {due: '2026-11-16T08:00:00Z'})).due, '2026-11-16T08:00:00Z');
  assert.equal(m(card('a', {due: 'Friday'})).due, '');
  assert.equal(UI.review.fmtDue('2026-11-16T08:00:00', NOW), 'tomorrow 08:00');
});
test('W-038: Waiting, the three groups with their counts and Answered stand in one row; a group shows only its cards', async () => {
  const stack = [grp('q1', 'quick'), grp('q2', 'quick'), grp('s1', 'short'), grp('s2', 'short'), grp('s3', 'short'), grp('s4', 'short'), grp('s5', 'short'), grp('s6', 'short'),
    grp('t1', 'time'), card('u1')];
  const {decks, btn, shown, page} = await mountTiles(stack);
  assert.deepEqual(shown(), ['Waiting 10', 'Quick look 2', 'Short decision 7', 'Take your time 1', 'Answered'], 'a card without a group is a Short decision');
  assert.equal(decks.at(-1).items.length, 10, 'Waiting: every card');
  assert.equal(btn('deck').attrs['aria-pressed'], 'true');
  btn('short').onclick();
  const d = decks.at(-1);
  assert.deepEqual([...d.items.map(i => i.id)], ['s1', 's2', 's3', 's4', 's5', 's6', 'u1'], 'only the group, every card of it');
  assert.equal(page.group, 'short');
  assert.equal(btn('short').attrs['aria-pressed'], 'true');
  assert.equal(btn('deck').attrs['aria-pressed'], 'false');
  assert.equal(btn('deck').textContent.trim(), 'Waiting 10', 'Waiting still counts every card');
  assert.equal(typeof d.o.onEscape, 'function');
  d.o.onEscape();
  assert.equal(decks.at(-1).items.length, 10, 'Esc: every card again');
  assert.equal(page.group, '');
  btn('quick').onclick(); assert.equal(page.group, 'quick');
  btn('quick').onclick(); assert.equal(page.group, '', 'a click on the group on screen shows all again');
  btn('time').onclick(); btn('deck').onclick(); assert.equal(page.group, '', 'Waiting shows all again');
  btn('time').onclick(); btn('answered').onclick(); assert.equal(page.group, '', 'Answered leaves the group');
});
test('ORCH-6592: What you decided names the answer the person picked, never Looks good', async () => {
  const stack = ['q1', 'q2', 'q3', 'q4'].map(id => grp(id, 'quick'));
  const {decks, btn} = await mountTiles(stack);
  btn('quick').onclick();
  const d = decks.at(-1), [one, big, own, plain] = d.items;
  one.oneTap = true; own.answers = [{label:'Do it now', picked:'now'}];
  d.o.onDecide(one, 'ok', {picked:'Rot'});
  d.o.onDecide(big, 'ok', {picked:'B', changes:{text:'a bit wider'}});
  d.o.onDecide(own, 'ok', {picked:'now'});
  d.o.onDecide(plain, 'ok', null);
  await flush();
  assert.deepEqual(d.o.endView().byClass('attn-decided-row').map(r => r.textContent),
    ['Home block q1Rot', 'Home block q2Use B with changes', 'Home block q3Do it now', 'Home block q4Build it']);
});
test('W-038: a group answered to its end: What you decided, Still waiting, Next: <group>, All waiting; nothing is answered by itself', async () => {
  const stack = [grp('q1', 'quick'), grp('q2', 'quick'), grp('q3', 'quick'), grp('s1', 'short'), grp('s2', 'short'), grp('s3', 'short')];
  const {decks, btn, shown, answers} = await mountTiles(stack);
  btn('quick').onclick();
  const d = decks.at(-1);
  assert.equal(answers.length, 0, 'picking a group answers nothing');
  d.o.onDecide(d.items[0], 'ok'); d.o.onDecide(d.items[1], 'no'); d.o.onDecide(d.items[2], 'ok');
  await flush();
  assert.equal(answers.length, 3, 'only the three answers the person gave');
  assert.deepEqual(shown(), ['Waiting 3', 'Quick look', 'Short decision 3', 'Answered'], 'the group on screen keeps its button at its end');
  const end = d.o.endView();
  assert.match(end.textContent, /^What you decided/);
  assert.deepEqual(end.byClass('attn-decided-row').map(r => r.textContent), ['Home block q1Build it', "Home block q2Don't do", 'Home block q3Build it']);
  assert.equal(end.byClass('attn-still')[0].textContent, 'Still waiting: 3 in Short decision');
  const [next, back] = end.byClass('attn-end-acts')[0].children;
  assert.equal(next.textContent, 'Next: Short decision');
  assert.equal(back.textContent, 'All waiting');
  next.onclick();
  assert.deepEqual(decks.at(-1).items.map(i => i.id), ['s1', 's2', 's3']);
});
test('W-038: a group with 0 has no button; the groups show with the decision-first switch on or off', async () => {
  const few = await mountTiles([grp('a', 'quick'), grp('b', 'short')]);
  assert.deepEqual(few.shown(), ['Waiting 2', 'Quick look 1', 'Short decision 1', 'Answered']);
  const on = await mountTiles([grp('a', 'time')], {decisionFirst: true});
  assert.deepEqual(on.shown(), ['Waiting 1', 'Take your time 1', 'Answered']);
  const none = await mountTiles([]);
  assert.deepEqual(none.shown(), ['Waiting', 'Answered'], 'nothing waits: no group');
});

test('ORCH-2316: the groups use the draft words, a card keeps its kind and the open parts of a result', () => {
  const {UI} = load();
  assert.equal(Object.values(UI.review.LANES).slice(0, 4).join('|'), 'Holds up work now|Put it live|Try it yourself|Look at the result');
  const live = UI.review.mapCard(card('l', {card: {kind: 'link', title: 'Release', ok_label: 'Merge'}, card_kind: {family: 'click', kind: 'put_live', name: 'Put it live', lane: 'click'}}), fakeApi([[]]), NOW);
  assert.equal(live.cardKind, 'put_live'); assert.equal(live.laneName, 'Put it live');
  const run = UI.review.mapCard(card('r', {card: {kind: 'run', title: 'Sign in'}}), fakeApi([[]]), NOW);
  assert.equal(run.lane, 'help', 'a plain run card sits with Try it yourself');
  const res = UI.review.mapCard(card('c', {card: {kind: 'check', title: 'x', blocked: 'open', open_parts: [{asked: 'Three widths', got: 'two'}, {asked: 5}]}}), fakeApi([[]]), NOW);
  assert.equal(JSON.stringify(res.openParts), JSON.stringify([{asked: 'Three widths', got: 'two'}]));
  assert.equal(UI.review.laneOf({card_kind: {name: 'Question', kind: 'question', lane: 'holds_up'}}), 'holds_up');
});

// The server can know the linked card before the dashboard's next state update.
test('a linked card arriving after the first deck is selected once, including index zero', async () => {
  for (const items of [[card('target'), card('a')], [card('a'), card('target')]]) {
    const {page} = await mount(fakeApi([[card('a')], items, items]), {startId:'target'});
    assert.equal(page.deck.items[page.deck.index].id, 'a');
    await page.reload();
    assert.equal(page.deck.items[page.deck.index].id, 'target');
    page.deck.index = items.findIndex(i => i.id === 'a');
    await page.reload();
    assert.equal(page.deck.items[page.deck.index].id, 'a');
    page.destroy();
  }
});
// ORCH-3205: the pictures of a card the phone did not get; the page passes the count on (0 = say nothing)
test('phone_missing: mapCard passes a positive whole count, capped, and 0 for anything else', () => {
  const {UI} = load();
  const m = x => UI.review.mapCard(plainQ(x), fakeApi([[]]), NOW).phoneMissing;
  assert.equal(m({phone_missing: 3}), 3);
  assert.equal(m({phone_missing: 500}), 99);
  assert.equal(m({}), 0);
  assert.equal(m({phone_missing: '3'}), 0);
  assert.equal(m({phone_missing: -1}), 0);
  assert.equal(m({phone_missing: 1.5}), 0);
});
// ORCH-3400: the helper's reason for its suggested answer is that option's line on the Review card
test('the helper\'s reason (because) is the line under the suggested option, never under another', () => {
  const {UI} = load();
  const opts = c => UI.review.mapCard(c, fakeApi([[]]), NOW).preview.options;
  const with_ = opts(plainQ({recommended: 'Thursday', because: '  The supplier has a van free then. '}));
  assert.deepEqual(with_.map(o => [o.id, o.why]), [['Thursday', 'The supplier has a van free then.'], ['Tuesday', undefined]]);
  assert.deepEqual(opts(plainQ({recommended: 'Thursday'})).map(o => o.why), [undefined, undefined], 'no reason: no line');
  assert.deepEqual(opts(plainQ({recommended: '', because: 'No suggestion to stand under'})).map(o => o.why), [undefined, undefined], 'no suggestion: no line');
  const own = card('core:q:t_1:q3', {recommended: 'B', because: 'Fits the top.', card: {kind: 'choice', title: 'Which?', preview: {type: 'options', options: [{id: 'A', title: 'One'}, {id: 'B', title: 'Two', text: 'Its own words.'}]}}});
  assert.equal(opts(own).find(o => o.id === 'B').text, 'Its own words.', 'an option with its own words keeps them');
});

test('ORCH-3597: mapCard marks a result card that leads with the Reviewer\'s words', () => {
  const {UI} = load();
  const ready = 'Ready for you to accept: Close it if it looks right, or press Keep working.';
  const c = card('r', {ticket_title: 'Plakat', card: {kind: 'check', title: 'Plakat', ask: ready, preview: {type: 'doc', headline: ready, paras: ['x']}}});
  const it = UI.review.mapCard(c, fakeApi([[]]), NOW);
  assert.equal(it.title, ready);
  assert.equal(it.ticketTitle, 'Plakat');
  assert.equal(it.reviewerAsk, true);
  const plain = card('s', {ticket_title: 'Plan', card: {kind: 'check', title: 'Plan', preview: {type: 'doc', headline: 'The list sends at 08:00.', paras: ['x']}}});
  assert.equal(UI.review.mapCard(plain, fakeApi([[]]), NOW).reviewerAsk, false);
});

test('ORCH-5059: with what really waits from the core the list groups by it, and a row says what it holds', () => {
  const {UI} = load();
  const ck = {family: 'answer', kind: 'question', name: 'Question', lane: 'holds_up'};
  const work = UI.review.mapCard(card('w', {card_kind: ck, waits: {group: 'work', name: 'Work waits', holds: 'holds a release'}}), fakeApi([[]]), NOW);
  assert.equal(work.laneName, 'Work waits'); assert.equal(work.waits, 'work'); assert.equal(work.holds, 'holds a release'); assert.equal(work.lane, 'holds_up', 'the lane itself stays');
  const idle = UI.review.mapCard(card('i', {card_kind: ck, waits: {group: 'can_wait', name: 'Can wait', holds: ''}}), fakeApi([[]]), NOW);
  assert.equal(idle.laneName, 'Can wait');
  const bad = UI.review.mapCard(card('b', {card_kind: ck, waits: {group: 'soon'}}), fakeApi([[]]), NOW);
  assert.equal(bad.laneName, 'Holds up work now', 'an unknown group is never trusted: the lane as before'); assert.equal(bad.waits, '');
  assert.equal(Object.values(UI.review.WAITS).join('|'), 'Work waits|Look at the result|Can wait');
});

test('ORCH-5059: the line under each number names what waits', () => {
  const { UI } = load(), { waitsLine } = UI.review, c = (holds, key) => ({ holds, key });
  assert.equal(waitsLine('work', [c('holds a release', 'A-1'), c('holds a release', 'A-1'), c('holds #59', 'A-2'), c('holds 3 tickets', 'A-3'), c('holds a task', 'A-4')]),
    'Releases, pull request #59, 3 waiting tickets and open tasks on 1 ticket.');
  assert.equal(waitsLine('work', [c('holds A-9', 'A-1'), c('work stopped', 'A-2')]), 'A-9 and stopped work.');
  assert.equal(waitsLine('work', [c('holds 2 tickets', 'A-1'), c('holds 2 tickets', 'A-1')]), '2 waiting tickets.', 'two cards of one ticket count its waiting tickets once');
  assert.equal(waitsLine('work', []), 'Nothing holds up work.');
  assert.equal(waitsLine('result', ['A-1', 'A-2', 'A-3', 'A-4', 'A-5'].map(k => c('', k))), 'A-1, A-2, A-3 and 2 more.');
  assert.equal(waitsLine('result', []), 'No result waits.');
  // docs/wording.md: a person looking at a result is Review, never "check" (ORCH-5393)
  assert.equal(waitsLine('result', [c('', '')]), 'Finished work for you to look at.');
  assert.equal(waitsLine('can_wait', [c('', 'A-1')]), 'Nothing else waits on these.');
});

// ---- ORCH-5197 (owner picked A on ORCH-5059): one ticket's same-worded questions are one card with one answer for all ----
const same = (n, pr, extra = {}) => ({id: 'core:q:t_1:q' + n, ticket: 't_1', ticket_key: 'PIL-7', key: 'q' + n, digest: 'd' + n, since: NOW.toISOString(), text: 'Pull request #' + pr + ' has a problem. Release anyway?', facts: ['Medium: finding ' + n, 'Pull request: https://github.com/a/b/pull/' + pr], one_tap: true, recommended: 'Wait',
  card: {kind: 'choice', title: 'Pull request #' + pr + ' has a problem. Release anyway?', preview: {type: 'options', options: [{id: 'Wait', title: 'Wait'}, {id: 'Release anyway', title: 'Release anyway'}]}},
  joint: {key: 't_1:abc', name: 'Pull request #' + pr, noun: 'pull request', words: {text: ['', ' has a problem. Release anyway?'], because: [''], if_wait: ['']}}, ...extra});
const four = () => [same(1, 5903), same(2, 5899), same(3, 5730), same(4, 5522)];
const plain = x => JSON.parse(JSON.stringify(x));

test('ORCH-5197: four same-worded questions are one card with a row each; a question without a partner stays as it is', async () => {
  const {decks, page} = await mount(fakeApi([[...four(), plainQ()]]));
  const items = decks[0].items, j = items.find(i => i.joint);
  assert.equal(items.length, 2);
  assert.equal(j.title, 'Each of 4 pull requests has a problem. Release anyway?'); assert.equal(j.id, 'joint:t_1:abc');
  assert.deepEqual(plain(j.jointRows[0]), {name: 'Pull request #5903', text: 'Medium: finding 1'}, 'the address alone is no fact');
  assert.equal(j.oneTap, false, 'one tap never answers several');
  page.destroy();
  const lone = await mount(fakeApi([[same(1, 5903)]]));
  assert.equal(lone.decks[0].items[0].joint, undefined); lone.page.destroy();
});

test('ORCH-5197: one answer for all sends one answer per question, each with its own digest; holds and Undo cover all', async () => {
  const sent = [], held = [], back = [];
  const api = Object.assign(fakeApi([four()], async b => { sent.push(b); return {ok: true}; }), {hold: it => held.push(it.id), release: it => back.push(it.id)});
  const {decks, page} = await mount(api, {hold: 30}), d = decks[0], j = d.items[0];
  d.o.onDecide(j, 'ok', {picked: 'Wait'});
  assert.equal(held.length, 4); assert.equal(d.o.canUndo(j), true);
  d.o.onUndo(j); await new Promise(r => setTimeout(r, 50));
  assert.equal(sent.length, 0, 'Undo takes all four back, nothing was saved'); assert.equal(back.length, 4);
  d.o.onDecide(j, 'ok', {picked: 'Wait'}); await new Promise(r => setTimeout(r, 60));
  assert.deepEqual(plain(sent).map(b => [b.id, b.digest, b.verdict, b.picked]), [1, 2, 3, 4].map(n => ['core:q:t_1:q' + n, 'd' + n, 'ok', 'Wait']));
  page.destroy();
});

test('ORCH-5197: a question that arrived after the card was drawn is not answered with it', async () => {
  const sent = [], api = fakeApi([four(), [...four(), same(5, 6001)]], async b => { sent.push(b.id); return {ok: true}; });
  const {decks, page} = await mount(api), d = decks[0], j = d.items[0];
  d.busy = true; page.tick(); await flush();  // the fifth is read while the person answers: the card on screen stays
  d.o.onDecide(j, 'ok', {picked: 'Wait'}); await flush();
  assert.equal(sent.length, 4); assert.ok(!sent.includes('core:q:t_1:q5'));
  page.destroy();
});

test('ORCH-5197: what was refused or answered meanwhile is named, the rest stays saved', async () => {
  const answer = async b => b.id.endsWith('q2') ? {ok: false, error: {code: 'decided', message: 'Lea answered it at 09:10.'}} : b.id.endsWith('q3') ? {ok: false, error: {code: 'changed', message: 'x'}} : {ok: true};
  const {decks, page, toasts} = await mount(fakeApi([four(), [same(3, 5730, {digest: 'new'})]], answer));
  decks[0].o.onDecide(decks[0].items[0], 'ok', {picked: 'Wait'}); await flush(); await flush();
  assert.deepEqual(plain(toasts), [{m: 'Pull request #5899: Lea answered it at 09:10. Pull request #5730: the question changed, look at it again. The other 2 answers are saved.', k: 'error'}]);
  assert.deepEqual([...decks.at(-1).items].map(i => i.id), ['core:q:t_1:q3'], 'the changed one waits again');
  page.destroy();
});

test('ORCH-4882: a refused joint card is the one on screen again, not the next one', async () => {
  const answer = async () => ({ok: false, error: {code: 'refused', message: 'Pick an option again.'}});
  const {decks, page} = await mount(fakeApi([[...four(), plainQ()]], answer));
  decks[0].o.onDecide(decks[0].items[0], 'ok', {picked: 'Wait'});
  decks[0].answers[decks[0].items[0].id] = {}; decks[0].index = 1;  // the deck moved on while the answers were saved
  await flush(); await flush();
  const last = decks.at(-1);
  assert.equal(last.items[last.o.start].id, 'joint:t_1:abc');
  page.destroy();
});

test('ORCH-5463: a joint card with one answer not saved gives the typed words to the one question that comes back', async () => {
  const no = {ok: false, error: {code: 'error', message: 'A note is at most 8 KB.'}}, typed = {text: 'Wait for Lea', clips: []};
  const decide = d => d.o.onDecide(d.items.find(i => i.joint), 'talk', {changes: {text: 'Wait for Lea', clips: [], pins: []}, draft: typed});
  const {decks, page, toasts} = await mount(fakeApi([[same(1, 5903), same(2, 5899)]], async b => b.id.endsWith('q2') ? no : {ok: true}));
  decide(decks[0]); await flush(); await flush();
  assert.equal(toasts[0].m, 'Pull request #5899: A note is at most 8 KB. The other answer is saved. Your words are kept.');
  assert.deepEqual([...decks.at(-1).items].map(i => i.id), ['core:q:t_1:q2']);
  assert.deepEqual(plain(decks.at(-1).o.drafts), {'core:q:t_1:q2': typed}); page.destroy();
  // two of three not saved: still a joint card, the words stay on it
  const two = await mount(fakeApi([[same(1, 5903), same(2, 5899), same(3, 5730)]], async b => b.id.endsWith('q1') ? {ok: true} : no));
  decide(two.decks[0]); await flush(); await flush();
  assert.deepEqual(plain(two.decks.at(-1).o.drafts), {'joint:t_1:abc': typed}); two.page.destroy();
  // a question of the same set opened alone was not part of the answer: the words go to the one that failed
  const apart = await mount(fakeApi([[same(1, 5903), same(2, 5899), same(3, 5730)]], async b => b.id.endsWith('q3') ? no : {ok: true}));
  apart.decks[0].o.onAlone(apart.decks[0].items[0].joint[0]);
  decide(apart.decks.at(-1)); await flush(); await flush();
  assert.deepEqual(plain(apart.decks.at(-1).o.drafts), {'core:q:t_1:q3': typed}); apart.page.destroy();
});

test('ORCH-5463: words typed on a joint card stay when its other question is answered elsewhere', async () => {
  const {decks, page} = await mount(fakeApi([[same(1, 5903), same(2, 5899)], [same(2, 5899)]]));
  decks[0].drafts = {'joint:t_1:abc': {text: 'Half a thought', clips: []}};
  page.reload(); await flush();
  assert.deepEqual(plain(decks.at(-1).o.drafts), {'core:q:t_1:q2': {text: 'Half a thought', clips: []}}); page.destroy();
});

test('ORCH-5197: files and words of one comment are uploaded once and go with every answer', async () => {
  const sent = [], ups = [], api = Object.assign(fakeApi([four()], async b => { sent.push(b); return {ok: true}; }), {attach: async x => { ups.push(x); return {ok: true, names: ['a.png']}; }});
  const {decks, page} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'talk', {changes: {text: 'Wait for Lea', pins: [], files: [{name: 'a.png'}]}}); await flush();
  assert.equal(ups.length, 1); assert.equal(sent.length, 4);
  assert.ok(sent.every(b => b.note.text.startsWith('Wait for Lea') && b.note.text.includes('a.png')));
  page.destroy();
});

test('ORCH-5197: one opened out of the joint card is answered alone; the others stay together, and there is a way back', async () => {
  const sent = [], {decks, page} = await mount(fakeApi([four()], async b => { sent.push(b.id); return {ok: true}; }));
  decks[0].o.onAlone(decks[0].items[0].joint[1]);
  let d = decks.at(-1);
  assert.deepEqual(d.items.map(i => i.joint ? i.joint.length : i.id), [3, 'core:q:t_1:q2']); assert.equal(d.o.start, 1); assert.equal(d.items[1].jointAll, 4);
  d.o.onTogether(d.items[1]); d = decks.at(-1);
  assert.deepEqual(d.items.map(i => i.joint?.length), [4]);
  d.o.onAlone(d.items[0].joint[1]); d = decks.at(-1);
  d.o.onDecide(d.items[1], 'ok', {picked: 'Wait'}); await flush();
  assert.deepEqual(sent, ['core:q:t_1:q2']);
  page.destroy();
});

test('ORCH-5197: every number counts questions; a link to one question opens the card that holds it', async () => {
  const {host, decks, page} = await mount(fakeApi([[plainQ(), ...four()]]), {startId: 'core:q:t_1:q3'});
  assert.equal(host.all(n => n.dataset.show === 'deck')[0].lastChild.textContent, '5');
  assert.ok(decks[0].items[decks[0].o.start].joint);
  assert.equal(host.all(n => n.dataset.group === 'short')[0].lastChild.textContent, '5');
  page.destroy();
});

test('ORCH-5197: a row shows every fact; only the address of the pull request it names is left out, and only in one repository', () => {
  const {UI} = load(), rows = (...f) => plain(UI.review.joinItems([same(1, 5, {facts: f[0]}), same(2, 6, {facts: f[1]})].map(c => UI.review.mapCard(c, fakeApi([[]]), NOW)))[0].jointRows.map(r => r.text));
  const at = (repo, n) => 'Pull request: https://github.com/' + repo + '/pull/' + n;
  assert.deepEqual(rows([at('a/b', 5), 'Low'], [at('a/b', 6), 'High']), ['Low', 'High']);
  assert.deepEqual(rows(['Preview: https://example.com/a'], ['Preview: https://example.com/b']), ['Preview: https://example.com/a', 'Preview: https://example.com/b'], 'another address stays');
  assert.deepEqual(rows([at('a/b', 9)], [at('a/b', 6)]), [at('a/b', 9), ''], 'the address of another pull request stays');
  assert.deepEqual(rows([at('a/b', 5)], [at('c/d', 6)]), [at('a/b', 5), at('c/d', 6)], 'two repositories: both stay');
});

test('ORCH-5197: with one question opened alone, answering the others keeps their Undo while the page polls', async () => {
  const sent = [], {decks, page} = await mount(fakeApi([four()], async b => { sent.push(b.id); return {ok: true}; }), {hold: 60});
  decks[0].o.onAlone(decks[0].items[0].joint[1]);
  const d = decks.at(-1), j = d.items.find(i => i.joint);
  d.answers[j.id] = {verdict: 'ok', item: j}; d.o.onDecide(j, 'ok', {picked: 'Wait'});
  page.tick(); await flush();
  assert.equal(decks.at(-1), d, 'the same deck'); assert.equal(sent.length, 0); assert.equal(d.o.canUndo(j), true);
  page.destroy();
});

// ORCH-4902 (owner picked A, 22 Dec): finished results in one list, closed with one click
const done = (n, extra = {}) => card('core:review:t_' + n, {ticket: 't_' + n, ticket_key: 'PIL-' + n, ticket_title: 'Ticket ' + n, closes_in_list: {got: n + ' passed', tested: true}, attention: {group: 'time'},
  card: {kind: 'check', title: 'Ticket ' + n, suggest: 'ok', ok_label: 'Close it', left: {tone: 'ok', title: 'All steps are done'}, then: 'The ticket is done.'}, ...extra});
const last = decks => decks[decks.length - 1], ids = d => d.items.map(i => i.id);
const tick = ms => new Promise(r => setTimeout(r, ms));
test('ORCH-4902: two or more results fold into one card; one alone, and one not marked, stay their own', async () => {
  const {UI} = load(), api = fakeApi([[]]), map = l => l.map(c => UI.review.mapCard(c, api, NOW));
  const own = done('9', {closes_in_list: undefined});
  assert.deepEqual(UI.review.foldResults(map([done('1'), own]), new Set()).map(i => i.id), ['core:review:t_1', 'core:review:t_9']);
  const [list, rest] = UI.review.foldResults(map([done('1'), own, done('2'), done('3')]), new Set());
  assert.deepEqual([list.title, list.okLabel, list.rows.map(r => r.ticket).join(), rest.id], ['3 results are ready to close', 'Close all 3', 'PIL-1,PIL-2,PIL-3', 'core:review:t_9']);
  assert.match(list.why, /done and tested/);
  const [soft] = UI.review.foldResults(map([done('1'), done('2', {closes_in_list: {got: 'x', tested: false}})]), new Set());
  assert.doesNotMatch(soft.why, /tested/, 'tested is said only when a check ran on every one');
});
test('ORCH-4902: the phone\'s row counts tickets like the menu badge, not cards', () => {
  const words = (place, group = '', extra = 0) => { const {UI} = load(), slot = new N('div');
    UI.reviewBar(slot, {nav: new N('nav'), deck: () => ({place}), view: () => 'deck', group: () => group, extra: () => extra}); return slot.byClass('meta')[0].textContent; };
  assert.equal(words({at: 1, n: 3, from: 2, all: 5}), '2 of 5 need you');
  assert.equal(words({at: 2, n: 3, from: 5, all: 5}, '', 1), '5 of 6 need you');
  assert.equal(words({at: 0, n: 1, from: 1, all: 3}), '3 need you', 'the list alone');
  assert.equal(words({at: 0, n: 1, from: 1, all: 3}, 'Quick look'), '3 in Quick look');
  assert.equal(words({at: 0, n: 1, from: 1, all: 1}, 'Quick look'), '1 of 1 in Quick look');
  assert.equal(words({at: 1, n: 13}), '2 of 13 need you', 'a deck that says no tickets counts its cards');
  assert.equal(words({at: 0, n: 1, from: 1, all: 1}), '1 needs you');
});
test('ORCH-4902: Close all sends one answer per ticket after the Undo time, each with its own digest; Undo sends none', async () => {
  const sent = [], held = [], back = [];
  const api = {...fakeApi([[done('1'), done('2'), done('3')]], async b => { sent.push(b); return {ok: true}; }), hold: i => held.push(i.id), release: i => back.push(i.id)};
  const {decks, page} = await mount(api, {hold: 30}), d = last(decks), it = d.items[0];
  d.o.onDecide(it, 'ok', null); assert.equal(sent.length, 0); assert.equal(held.length, 3);
  d.o.onUndo(it); await tick(50);
  assert.equal(sent.length, 0); assert.equal(back.length, 3);
  d.o.onDecide(it, 'ok', null); await tick(60);
  assert.deepEqual(sent.map(b => [b.id, b.digest, b.verdict]), ['1', '2', '3'].map(n => ['core:review:t_' + n, 'd-core:review:t_' + n, 'ok']));
  page.destroy();
});
test('ORCH-4902: a ticket that is refused waits again, the others stay closed', async () => {
  const api = fakeApi([[done('1'), done('2'), done('3')]], async b => b.id.endsWith('2') ? {ok: false, error: {code: 'changed', message: 'changed'}} : {ok: true});
  const {decks, toasts, page} = await mount(api, {hold: 5});
  last(decks).o.onDecide(last(decks).items[0], 'ok', null); await tick(40);
  assert.deepEqual(toasts.map(t => t.m), ['PIL-2 is not closed and waits again. It changed after you saw it.']);
  assert.deepEqual(ids(last(decks)), ['core:review:t_2']);
  page.destroy();
});
test('ORCH-4902: Look takes one out as its own card, One by one all of them; a link to one result opens that one', async () => {
  const stack = [done('1'), done('2'), done('3')], {decks, page} = await mount(fakeApi([stack]), {});
  const d = last(decks); d.o.onLook(d.items[0], d.items[0].rows[1]);
  assert.deepEqual(ids(last(decks)), ['core:results', 'core:review:t_2']); assert.equal(last(decks).o.start, 1);
  last(decks).o.onLook(last(decks).items[0], null);
  assert.deepEqual(ids(last(decks)), ['core:review:t_1', 'core:review:t_2', 'core:review:t_3']);
  page.destroy();
  const linked = await mount(fakeApi([stack]), {startId: 'core:review:t_3'});
  assert.deepEqual(ids(last(linked.decks)), ['core:results', 'core:review:t_3']); assert.equal(last(linked.decks).o.start, 1);
  linked.page.destroy();
});
test('ORCH-4902: leaving the page sends every answer of the list at once, not three and then nothing', async () => {
  const sent = [], five = ['1', '2', '3', '4', '5'].map(n => done(n));
  const {decks, page} = await mount(fakeApi([five], b => { sent.push(b.id); return new Promise(() => {}); }), {hold: 60000});
  last(decks).o.onDecide(last(decks).items[0], 'ok', null); assert.equal(sent.length, 0);
  page.destroy();
  await tick(5); assert.equal(sent.length, 5);
});
test('ORCH-4902: a result that got a picture while Undo was open is not closed; it waits as its own card', async () => {
  const sent = [], after = [done('1'), done('2', {closes_in_list: undefined}), done('3')];
  const {decks, toasts, page} = await mount(fakeApi([[done('1'), done('2'), done('3')], after], async b => { sent.push(b.id); return {ok: true}; }), {hold: 40});
  last(decks).o.onDecide(last(decks).items[0], 'ok', null); await page.reload(); await tick(80);
  assert.deepEqual(sent, ['core:review:t_1', 'core:review:t_3']);
  assert.match(toasts[0].m, /^PIL-2 is not closed and waits again/);
  assert.ok(ids(last(decks)).includes('core:review:t_2'));
  page.destroy();
});
test('ORCH-5197, ORCH-4902: the list of results stands with the results, after work that waits, and beside a joint card every number adds up', async () => {
  const w = group => ({waits: {group, name: UIW[group], holds: ''}}), UIW = {work: 'Work waits', result: 'Look at the result', can_wait: 'Can wait'};
  const stack = [done('1', w('result')), {...plainQ(), ...w('can_wait')}, done('2', w('result')), ...four().map(c => ({...c, ...w('work')}))];
  const {host, decks, page} = await mount(fakeApi([stack])), items = decks[0].items;
  assert.deepEqual([...items].map(i => i.joint ? 'joint' : i.rows ? 'results' : 'one'), ['joint', 'results', 'one']);
  assert.equal(items[1].waits, 'result'); assert.equal(items[1].raw.waits.group, 'result', 'the page\'s own list reads it there');
  assert.equal(host.all(n => n.dataset.show === 'deck')[0].lastChild.textContent, '7');
  page.destroy();
});

// ORCH-6431: the page follows every click and every change
test('ORCH-6431: a card decided elsewhere is settled, never released back into the counts', async () => {
  const gone = [], back = [];
  const api = {...fakeApi([[card('a'), card('b')]], async () => ({ok: false, error: {code: 'decided', message: 'You answered it on your phone.'}})), settled: it => gone.push(it.id), release: it => back.push(it.id)};
  const {decks, toasts} = await mount(api);
  decks[0].o.onDecide(decks[0].items[0], 'ok', null);
  await flush(); await flush();
  assert.deepEqual([gone, back], [['a'], []]);
  assert.match(toasts[0].m, /on your phone/);
});
test('ORCH-6431: an answer that waits for Undo while its card left the list is sent at once, so the page says who was first', async () => {
  const sent = [];
  const api = fakeApi([[card('core:q:a'), card('core:q:b')], [card('core:q:b')]], async b => { sent.push(b.id); return {ok: false, error: {code: 'decided', message: 'Answered on the phone.'}}; });
  const {decks, toasts, page} = await mount(api, {hold: 60000});
  const d = decks[0], it = d.items[0];
  d.answers[it.id] = {verdict: 'ok', item: it}; d.index = 1; d.o.onDecide(it, 'ok', null);
  assert.deepEqual(sent, []);
  page.tick(); await flush(); await flush();
  assert.deepEqual(sent, ['core:q:a']);
  assert.match(toasts[0].m, /Answered on the phone/);
  page.destroy();
});
test('ORCH-6431: the card on screen was answered elsewhere: the one after it comes, not the first of the list', async () => {
  const {decks, page} = await mount(fakeApi([[card('a'), card('b'), card('c')], [card('a'), card('c')]]));
  decks[0].index = 1;
  page.tick(); await flush();
  assert.equal(decks[1].items[decks[1].o.start].id, 'c');
  page.destroy();
});

// ORCH-7015: a run card follows its command without a new deck, and one that worked stays until Next card.
const runCardRow = (id, extra = {}) => card(id, {run_here: true, run_terminal: true, ...extra, card: {kind: 'run', title: 'Run ' + id, ok_label: 'I ran it', run: {command: 'sh x.sh', cwd: '~/w', class: 'copy'}}});
const runDeck = async (stacks, more = {}) => {
  const api = {...fakeApi(stacks), ...more}, env = await mount(api), d = env.decks[0], seen = [];
  const node = {dataset: {state: 'live'}, runUpdate: x => { seen.push(x); if (x.ran) node.dataset.state = 'done'; }};
  d.o.runNodes.set('a@d-a', node);
  return {...env, d, node, seen, poll: async () => { env.page.tick(); await flush(); }};
};

test('ORCH-7015: the state of a run reaches the card on screen, with no new deck', async () => {
  const {decks, seen, poll} = await runDeck([[runCardRow('a')], [runCardRow('a', {run_login: {state: 'running', terminal: 't_term02'}})], [runCardRow('a', {run_last: {exit: 1, error: 'x'}})]]);
  await poll(); await poll();
  assert.equal(decks.length, 1);
  assert.equal(seen[0].underway.state, 'running');
  assert.equal(seen[1].last.exit, 1);
});

test('ORCH-7015: a command that worked stays on screen until Next card, also when another card comes', async () => {
  const {decks, d, seen, poll} = await runDeck([[runCardRow('a')], [], [card('b')]], {ranOf: async () => ({at: 'x', exit: 0, output: 'ok'})});
  await poll(); await poll(); await poll();
  assert.equal(seen.at(-1).ran.output, 'ok');
  const now = decks.at(-1);
  assert.deepEqual([...now.items.map(i => i.id)].sort(), ['a', 'b']);
  assert.equal(now.items[now.index].id, 'a', 'the card being read moved away');
  now.o.onDecide(now.items[now.index], 'ok', {ran: true});
  now.answers = {a: {}};
  await poll();
  assert.ok(!decks.at(-1).items.some(i => i.id === 'a') || decks.at(-1).answers.a);
  assert.ok(d);
});

test('ORCH-7015: a card answered another way while its terminal was open leaves', async () => {
  const {decks, poll} = await runDeck([[runCardRow('a'), card('b')], [card('b')]], {ranOf: async () => null});
  await poll(); await poll();
  assert.deepEqual([...decks.at(-1).items.map(i => i.id)], ['b']);
});

test('ORCH-7015: a card that left with no answer (taken back) does not stay for ever', async () => {
  const {decks, poll} = await runDeck([[runCardRow('a'), card('b')], [card('b')]], {ranOf: async () => { throw new Error('not answered yet'); }});
  for (let i = 0; i < 6; i++) await poll();
  assert.deepEqual([...decks.at(-1).items.map(i => i.id)], ['b']);
});

test('ORCH-7015: a card whose It worked is being saved stays, though the page no longer lists it', async () => {
  const {decks, node, poll} = await runDeck([[runCardRow('a')], [card('b')]]);
  node.dataset = {state: 'failed', saying: '1'};
  await poll();
  assert.ok(decks.at(-1).items.some(i => i.id === 'a'));
});
