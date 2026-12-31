import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

// UI.swipeDeck (widgets.js) on a tiny DOM: enough to build the deck, press its buttons and read what it shows.
// ORCH-183 (persona test 17 Nov): Send back on a Check card opens the text box, Undo is only offered while it works,
// a Check card shows its own files.
class N {
  constructor(tag) { Object.assign(this, {tag, children: [], parent: null, attrs: {}, dataset: {}, className: '', own: '', hidden: false, inert: false, listeners: {}, style: {setProperty() {}}, clientWidth: 0, clientHeight: 0, offsetWidth: 0, value: ''}); }
  set textContent(v) { this.own = String(v); this.children = []; }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { this.children = []; }
  get content() { return this._frag ||= new N('#fragment'); }
  get classList() { const n = this, list = () => n.className.split(' ').filter(Boolean);
    return {add: (...c) => { n.className = [...new Set([...list(), ...c])].join(' '); }, remove: (...c) => { n.className = list().filter(x => !c.includes(x)).join(' '); },
      contains: c => list().includes(c), toggle: (c, f) => { const on = f ?? !list().includes(c); on ? n.classList.add(c) : n.classList.remove(c); return on; }}; }
  get offsetParent() { return this.hidden ? null : {}; }
  get lastChild() { return this.children[this.children.length - 1]; }
  get firstChild() { return this.children[0]; }
  adopt(c) { if (!(c instanceof N)) c = Object.assign(new N("#text"), {own: String(c)}); if (c.tag === '#fragment') return c.children.splice(0).flatMap(x => { x.parent = null; return this.adopt(x); }); c.parent?.children.splice(c.parent.children.indexOf(c), 1); c.parent = this; return [c]; }
  append(...c) { c.forEach(x => this.children.push(...this.adopt(x))); }
  insertBefore(x, ref) { const add = this.adopt(x); this.children.splice(ref ? this.children.indexOf(ref) : this.children.length, 0, ...add); return x; }
  prepend(...c) { c.reverse().forEach(x => this.children.unshift(...this.adopt(x))); }
  replaceChildren(...c) { this.children.forEach(x => { x.parent = null; }); this.children = []; this.own = ''; this.append(...c); }
  remove() { if (this.parent) { this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; } }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  after(x) { const p = this.parent; if (!p) return; const [c] = p.adopt(x); p.children.splice(p.children.indexOf(this) + 1, 0, c); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  removeEventListener() {}
  focus() { doc.activeElement = this; }
  setPointerCapture() {}
  getBoundingClientRect() { return {left: 0, top: 0, width: 0, height: 0}; }
  click() { if (this.disabled) return; this.onclick?.({stopPropagation() {}, detail: 1}); (this.listeners.click || []).forEach(f => f({stopPropagation() {}})); }
  matches(sel) { return sel.split(',').some(one => { const last = one.trim().split(/\s+/).pop().replace(/:not\([^)]*\)/g, '');
    const tag = /^[a-z]+/.exec(last)?.[0], cls = [...last.matchAll(/\.([\w-]+)/g)].map(m => m[1]), at = [...last.matchAll(/\[([\w-]+)\]/g)].map(m => m[1]);
    return (!tag || this.tag === tag) && cls.every(c => this.classList.contains(c)) && at.every(a => a in this.attrs || (a === 'href' && this.href)); }); }
  querySelectorAll(sel) { const out = []; const walk = n => n.children.forEach(c => { if (c.matches(sel)) out.push(c); walk(c); }); walk(this); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) { let n = this; while (n) { if (n.matches?.(sel)) return n; n = n.parent; } return null; }
}
const doc = {createElement: t => new N(t), createElementNS: (_, t) => new N(t), createTextNode: t => Object.assign(new N('#text'), {own: String(t)}), createDocumentFragment: () => new N('#fragment'), activeElement: null, body: new N('body')};

function deck(items, o = {}, extra = {}) {
  const toasts = [], viewed = [], UI = {toast: (m, undo) => toasts.push({m, undo}), statusIcon: () => new N('span'), reviewViewer: (shots, i, vo) => viewed.push({shots, i, vo})};
  const window = {UI, ...extra};
  vm.runInNewContext(readFileSync(new URL('../static/widgets.js', import.meta.url), 'utf8'), {window, document: doc, setTimeout, clearTimeout, performance, console, Promise});
  const host = new N('section'), decided = [];
  const d = UI.swipeDeck(host, items, {mode: 'desk', voice: false, onDecide: (it, v, note) => decided.push({id: it.id, v, note}), ...o});
  // round 2: the bar is the consequence line over one row (Later left, the answers right), so find the buttons by name
  const [top] = host.children, noBtn = host.querySelector('.swipe-act.no'), talkBtn = host.querySelector('.swipe-act.talk'), okBtn = host.querySelector('.swipe-act.ok'), undoBtn = top.children[4], note = top.children[1];
  return {d, host, decided, toasts, viewed, noBtn, talkBtn, okBtn, undoBtn, note};
}
const wait = ms => new Promise(r => setTimeout(r, ms));
// ORCH-3443: Comment opens the box at once
const comment = (host, talkBtn) => { talkBtn.click(); return host.querySelector('.swipe-sheet'); };
const check = (id, extra = {}) => ({id, kind: 'check', kindLabel: 'Review', title: 'Spring catalogue ' + id, okLabel: 'Close it', preview: {type: 'doc', heading: 'What was done', paras: ['In short: done.']}, ...extra});
const draft = id => ({id, kind: 'draft', kindLabel: 'Draft', title: 'Home block ' + id, preview: {type: 'doc', heading: 'Words', paras: ['x']}});

test('a Check card: Keep working opens the text box (nothing is sent without words); Comment shows too (R4 A, ORCH-2316)', async () => {
  const {d, host, decided, noBtn, talkBtn} = deck([check('a'), check('b')]);
  assert.equal(noBtn.textContent.includes('Keep working'), true);
  assert.equal(talkBtn.hidden, false, 'one Comment on every card, a result too (R4 A)');
  noBtn.click();
  const sheet = host.querySelector('.swipe-sheet');
  assert.ok(sheet, 'the text box opens');
  assert.equal(d.busy, true);
  assert.equal(decided.length, 0, 'nothing sent yet');
  const ta = sheet.querySelector('textarea'), send = sheet.querySelectorAll('button').find(b => b.textContent === 'Keep working');
  assert.equal(send.disabled, true, 'no words: cannot send');
  ta.value = 'Use the new logo'; ta.listeners.input.forEach(f => f());
  assert.equal(send.disabled, false);
  send.click(); await wait(260);
  assert.equal(decided.length, 1);
  assert.equal(decided[0].v, 'talk');
  assert.equal(decided[0].note.changes.text, 'Use the new logo');
});

test('a draft card keeps Don\'t do (sent at once) and its own Comment button', async () => {
  const {decided, noBtn, talkBtn} = deck([draft('a'), draft('b')]);
  assert.equal(talkBtn.hidden, false);
  assert.match(noBtn.textContent, /Don't do/);
  noBtn.click(); await wait(160);
  assert.deepEqual(decided.map(x => x.v), ['no']);
});

test('Undo is offered only while canUndo says the answer can still be taken back', async () => {
  let open = true; const undone = [];
  const {d, undoBtn, okBtn, toasts} = deck([check('a'), check('b')], {canUndo: () => open, onUndo: it => undone.push(it.id)});
  assert.equal(undoBtn.disabled, true, 'nothing to undo yet');
  okBtn.click(); await wait(160);
  assert.equal(undoBtn.disabled, false, 'held: Undo works');
  open = false; d.syncUndo();
  assert.equal(undoBtn.disabled, true, 'saved: Undo is off');
  assert.equal(undoBtn.hidden, true, 'ORCH-4896: it leaves, never greyed out');
  d.undo();
  assert.deepEqual(undone, [], 'a saved answer is not taken back on screen only');
  assert.equal(toasts.length, 0, 'no floating box: what happened shows in the deck top row');
  open = true; d.syncUndo(); undoBtn.click();
  assert.deepEqual(undone, ['a']);
  assert.equal(d.index, 0, 'back on the card');
});

// ORCH-477 (owner pick B): a tile opens the file large inside the page (UI.reviewViewer), never a new tab; the viewer
// steps to the card's other files and keeps "Open in new tab" inside it.
test('a Check card shows its own files as tiles that open them large in the page', () => {
  const {host, viewed} = deck([check('a', {files: [{label: 'Cover photo', type: 'img', src: '/api/file?t=t_x&k=evidence&n=shop.png'}, {label: 'Result', type: 'page', src: '/view/t_x/evidence/result.html'}, {label: 'No src', type: 'img', src: ''}]})]);
  const tiles = host.querySelectorAll('.swipe-file');
  assert.deepEqual(tiles.map(t => t.dataset.src), ['/api/file?t=t_x&k=evidence&n=shop.png', '/view/t_x/evidence/result.html']);
  assert.deepEqual(tiles.map(t => t.tag), ['button', 'button'], 'no link to a new tab');
  assert.ok(tiles.every(t => t.target === undefined));
  tiles[1].click();
  assert.equal(viewed.length, 1); assert.equal(viewed[0].i, 1);
  assert.deepEqual(viewed[0].shots.map(s => [s.label, s.preview.type, s.open]), [['Cover photo', 'img', '/api/file?t=t_x&k=evidence&n=shop.png'], ['Result', 'page', '/view/t_x/evidence/result.html']]);
  assert.equal(tiles[0].querySelector('img').src, '/api/file?t=t_x&k=evidence&n=shop.png');
  assert.equal(tiles[1].querySelector('iframe').getAttribute('sandbox'), '', 'a page only in a sandboxed frame');
  assert.equal(deck([check('b')]).host.querySelector('.swipe-files'), null, 'no files: no empty row');
});

test('a card with its own answers (a Factory start): its buttons in place of the three, all outlined, each answers with its pick', async () => {
  const fac = {id:'f', kind:'choice', kindLabel:'Choose', title:"Start 'Loyalty card'?", preview:{type:'doc'}, answers:[{label:'Not now', picked:'Not now'}, {label:'Change it', picked:'Edit'}, {label:'Start', picked:'Start'}]};
  const {host, decided, noBtn, talkBtn, okBtn} = deck([fac, draft('b')]);
  assert.deepEqual([noBtn.hidden, talkBtn.hidden, okBtn.hidden], [true, true, true]);
  const own = host.querySelector('.swipe-own');
  assert.equal(own.hidden, false);
  const btns = own.children;
  assert.deepEqual(btns.map(b => b.textContent), ['Not now', 'Change it', 'Start']);
  assert.ok(btns.every(b => b.className === 'swipe-act own'), 'the same answer button as every card, none filled: starting a helper is never the easiest click');
  host.listeners.keydown.forEach(f => f({key:'ArrowRight', target:host, preventDefault() {}}));
  await wait(160);
  assert.equal(decided.length, 0, 'the arrow keys do not pick for the person');
  btns[1].click(); await wait(160);
  assert.deepEqual(JSON.parse(JSON.stringify(decided)), [{id:'f', v:'ok', note:{picked:'Edit'}}]);
  assert.equal(own.hidden, true, 'the next card has the usual three answers');
});

test('ORCH-1108: a stuck card has only its own buttons (Remind, Start fresh) and an Open link in the page; none at all is still no Close it', async () => {
  const stuck = {id:'s', kind:'stuck', kindLabel:'Blocked', title:'The checks of step 2 failed 3 times.', href:'#ticket/t_abc123', preview:{type:'doc'}, answers:[{label:'Remind', picked:'nudge'}, {label:'Start fresh', picked:'fresh'}]};
  const bare = {id:'p', kind:'stuck', kindLabel:'Blocked', title:'The helper waits for your OK on its screen.', href:'#ticket/t_abc124', preview:{type:'doc'}};
  const {host, decided, noBtn, talkBtn, okBtn} = deck([stuck, bare]);
  assert.deepEqual([noBtn.hidden, talkBtn.hidden, okBtn.hidden], [true, true, true]);
  const open = host.querySelectorAll('.swipe-here').find(a => !a.closest('.swipe-card').className.includes('under'));
  assert.equal(open.href, '#ticket/t_abc123');
  assert.equal(open.target, undefined, 'the ticket opens in the same tab');
  const own = host.querySelector('.swipe-own');
  assert.deepEqual(own.children.map(b => b.textContent), ['Remind', 'Start fresh']);
  host.listeners.keydown.forEach(f => f({key:'ArrowRight', target:host, preventDefault() {}}));
  await wait(160);
  assert.equal(decided.length, 0, 'the arrow keys do not nudge for the person');
  own.children[0].click(); await wait(160);
  assert.deepEqual(JSON.parse(JSON.stringify(decided)), [{id:'s', v:'ok', note:{picked:'nudge'}}]);
  assert.deepEqual([noBtn.hidden, talkBtn.hidden, okBtn.hidden, own.hidden], [true, true, true, true], 'no buttons of its own: Open and Later only');
  host.listeners.keydown.forEach(f => f({key:'ArrowRight', target:host, preventDefault() {}}));
  await wait(160);
  assert.equal(decided.length, 1, 'no Looks good by key either');
});

test('ORCH-3005: one Later; with laterDays its times sit under it (Later today first) and no Not now on the card', async () => {
  const picked = [];
  const cards = [check('a', {ticket:'ORCH-8', ticketId:'t_abc124'}), check('b', {ticket:'ORCH-9', ticketId:'t_abc125'})];
  const days = it => it.id === 'a' ? [{label:'Tomorrow', onPick:x => picked.push(['Tomorrow', x.id])}, {label:'In a week', onPick:x => picked.push(['In a week', x.id])}] : null;
  const {host, d} = deck(cards, {laterDays:days});
  assert.equal(host.querySelectorAll('.swipe-not-now').length, 0, 'no Not now button');
  const pick = host.querySelector('.swipe-later-pick'), plain = host.querySelector('button.swipe-later');
  assert.equal(pick.hidden, false, 'the card with days shows Later with its times');
  assert.equal(plain.hidden, true, 'and not the plain Later: one Later at a time');
  assert.deepEqual(pick.querySelectorAll('.menu-item').map(b => b.textContent), ['Later today', 'Tomorrow', 'In a week']);
  pick.querySelectorAll('.menu-item')[1].click();
  await wait(160);
  assert.deepEqual(picked, [['Tomorrow', 'a']], 'the page gets the card and the day');
  assert.equal(d.items[d.index].id, 'b', 'the card goes to the back of the list');
  assert.equal(pick.hidden, true, 'a card without days has the plain Later');
  assert.equal(plain.hidden, false);
  assert.equal(deck(cards).host.querySelector('.swipe-later-pick').hidden, true, 'no laterDays: the plain Later only');
  let stopped = 0;
  (pick.listeners.keydown || []).forEach(f => f({key:' ', stopPropagation() { stopped++; }}));
  assert.equal(stopped, 1, 'Space on Later opens it and never reaches the deck');
  const kept = deck(cards, {laterDays:it => [{label:'Pick a day', keep:true, onPick:x => picked.push(['Pick', x.id])}]});
  kept.host.querySelector('.swipe-later-pick').querySelectorAll('.menu-item')[1].click();
  await wait(160);
  assert.equal(kept.d.items[kept.d.index].id, 'a', 'keep: the card stays while the page asks for the day');
});

// FX-05 (owner, 28 Nov): Home and Tickets show the red "!" pill "Stuck"; the Review card and list showed a pause mark
// with the word in grey. One pill everywhere: UI.helperPill('stuck').
test('FX-05: a stuck card and its list row wear the shared Stuck pill, never the pause mark', () => {
  const stuck = {id:'s', kind:'stuck', kindLabel:'Blocked', icon:'pause', lane:'holds_up', laneName:'Holds up work now', title:'The checks failed.', ticket:'ORCH-7', href:'#ticket/t_abc123', preview:{type:'doc'}};
  const {host} = deck([stuck, check('a', {ticket:'ORCH-8', lane:'look', laneName:'Look at the result'})], {list:true});
  const card = host.querySelectorAll('.swipe-card').find(c => !c.className.includes('under'));
  const pill = card.querySelector('.swipe-meta').querySelector('.helper-pill');
  assert.ok(pill, 'the card meta line holds the pill');
  assert.equal(pill.className, 'pill helper-pill failed'); assert.equal(pill.dataset.state, 'stuck'); assert.equal(pill.textContent, 'Blocked');
  assert.equal(card.querySelector('.swipe-meta').querySelectorAll('.swipe-kind').length, 0, 'no grey kind word beside it');
  const row = host.querySelectorAll('.review-row').find(r => r.dataset.item === 's');
  if (row) {  // the list is drawn when the deck has one
    assert.equal(row.querySelector('.review-row-stuck').querySelector('.helper-pill').textContent, 'Blocked');
    assert.match(row.querySelector('.review-row-stuck').textContent, /ORCH-7/);
    assert.equal(row.querySelector('.review-row-icon').className, 'review-row-icon failed');
  }
  const other = host.querySelectorAll('.review-row').find(r => r.dataset.item === 'a');
  if (other) assert.equal(other.querySelectorAll('.helper-pill').length, 0, 'other rows keep their own mark');
});

test('ORCH-1804: with ticketLink every card has "Open ticket" (its ticket beside the deck, same tab) in place of the plain Open', () => {
  const stuck = {id:'s', kind:'stuck', kindLabel:'Blocked', title:'The checks failed.', ticket:'ORCH-7', ticketId:'t_abc123', href:'#ticket/t_abc123', preview:{type:'doc'}};
  const {host} = deck([check('a', {ticket:'ORCH-8', ticketId:'t_abc124'}), stuck], {ticketLink:it => '#review?ticket=' + it.ticketId});
  const open = host.querySelectorAll('.swipe-ticket').filter(a => !a.closest('.swipe-card').className.includes('under'));
  assert.equal(open.length, 1, 'one on the card on screen, none on the cards behind it');
  assert.equal(open[0].href, '#review?ticket=t_abc124');
  assert.equal(open[0].target, undefined, 'Review stays: same tab');
  assert.match(open[0].textContent, /Open ticket/);
  assert.equal(open[0].attrs['aria-label'], 'Open ticket ORCH-8 beside this card');
  const plain = deck([stuck]).host;
  assert.equal(plain.querySelectorAll('.swipe-ticket').length, 0, 'no ticketLink: no Open ticket');
  assert.equal(plain.querySelectorAll('.swipe-here')[0].href, '#ticket/t_abc123', 'the plain Open stays as before');
  const both = deck([stuck], {ticketLink:it => '#review?ticket=' + it.ticketId}).host.querySelectorAll('.swipe-here').filter(a => !a.closest('.swipe-card').className.includes('under'));
  assert.deepEqual(both.map(a => a.textContent), ['Open ticket'], 'never Open and Open ticket side by side');
});

test('a merge card box: the checks as a status pill, rows with key and number, a small footer (ORCH-183)', () => {
  const pv = {type:'doc', heading:'What goes out · 2 changes', status:{tone:'failed', text:'1 check failed: lint · checked 11:02'},
    paras:['Merging now would put work live that failed a check.'], rows:[{title:'Bigger pictures', n:1168, key:'ORCH-172'}, {title:'and 1 other commit'}], foot:'Exact version: 89984e4'};
  const {host} = deck([{id:'m', kind:'link', kindLabel:'Publish', title:'Release 32', okLabel:'Merge', preview:pv}]);
  const box = host.querySelector('.swipe-preview .doc');
  const st = box.querySelector('.doc-status');
  assert.ok(st.classList.contains('failed'), 'a failed check is red');
  assert.match(st.textContent, /1 check failed: lint/);
  const rows = box.querySelectorAll('.doc-row');
  assert.deepEqual(rows.map(r => r.querySelector('.doc-row-title').textContent), ['Bigger pictures', 'and 1 other commit']);
  assert.equal(rows[0].querySelector('.doc-row-key').textContent, 'ORCH-172');
  assert.equal(rows[0].querySelector('.doc-row-n').textContent, '#1168');
  assert.equal(rows[1].querySelector('.doc-row-key'), null);
  assert.equal(box.querySelector('.doc-foot').textContent, 'Exact version: 89984e4');
  assert.equal(box.children[0], st, 'the checks come first');
});

test('ORCH-246: on a question with options the words box sends my answer, not "Send back for changes"', () => {
  const q = {id: 'q', kind: 'choice', kindLabel: 'Choice', title: 'Which layout?', preview: {type: 'options', options: [{id: 'A', title: 'One'}, {id: 'B', title: 'Two'}]}};
  const {host, talkBtn} = deck([q]);
  talkBtn.click();
  const labels = host.querySelector('.swipe-sheet').querySelectorAll('button').map(b => b.textContent);
  assert.ok(labels.includes('Send my answer'));
  assert.ok(!labels.includes('Send back for changes'));
});

test('ORCH-295: Add note saves the words, answers nothing, and keeps the card; Send back stays its own button', async () => {
  const notes = [];
  const {d, host, decided, talkBtn} = deck([draft('a'), draft('b')], {onNote: async (it, text) => { notes.push({id: it.id, text}); return {ok: true}; }});
  comment(host, talkBtn);
  const sheet = host.querySelector('.swipe-sheet'), ta = sheet.querySelector('textarea');
  const add = sheet.querySelectorAll('button').find(b => b.textContent === 'Add note');
  const back = sheet.querySelectorAll('button').find(b => b.textContent === 'Send back for changes');
  assert.ok(add && back && add !== back, 'two different buttons');
  assert.equal(add.disabled, true, 'no words: no note');
  ta.value = 'Please also check the footer'; ta.listeners.input.forEach(f => f());
  add.click(); await wait(20);
  assert.deepEqual(notes, [{id: 'a', text: 'Please also check the footer'}]);
  assert.equal(decided.length, 0, 'no verdict: the card is not answered');
  assert.equal(host.querySelector('.swipe-sheet'), null, 'the sheet closes');
  assert.equal(d.index, 0, 'the same card stays on top');
});

test('ORCH-295: a failed note keeps the sheet and the words', async () => {
  const {host, decided, talkBtn} = deck([draft('a')], {onNote: async () => ({ok: false, error: {message: 'Could not save the note.'}})});
  comment(host, talkBtn);
  const sheet = host.querySelector('.swipe-sheet'), ta = sheet.querySelector('textarea');
  ta.value = 'hello'; ta.listeners.input.forEach(f => f());
  sheet.querySelectorAll('button').find(b => b.textContent === 'Add note').click(); await wait(20);
  assert.ok(host.querySelector('.swipe-sheet'), 'still open');
  assert.equal(ta.value, 'hello');
  assert.equal(decided.length, 0);
});

test('ORCH-295: without onNote there is no Add note button', () => {
  const {host, talkBtn} = deck([draft('a')]);
  comment(host, talkBtn);
  assert.equal(host.querySelectorAll('button').some(b => b.textContent === 'Add note'), false);
});
test('what just happened is one line in the top row, a long title goes by its ticket, never cut mid-word (ORCH-421)', async () => {
  const long = {...check('a'), title: 'Move every summer and autumn product photo to the new picture service and check each page', ticket: 'PIL-8'};
  const {okBtn, note, toasts} = deck([long, check('b')]);
  assert.equal(note.hidden, true, 'nothing to say yet');
  okBtn.click(); await wait(160);
  assert.equal(note.hidden, false);
  assert.equal(note.textContent, 'Close it: PIL-8');
  assert.equal(toasts.length, 0, 'no floating box over the card or the header');
});

// ORCH-477 (owner pick B): tick two cards (or two options of one choice) to see them side by side, each with its own
// answers; the filled button is the suggested answer only, never "the left one"; Close goes back to one card.
const choice = {id: 'c', kind: 'choice', kindLabel: 'Choose', title: 'Which layout?', then: 'The helper builds it.', preview: {type: 'options', options: [
  {id: 'A', title: 'As today', preview: {type: 'img', src: '/a.png'}}, {id: 'B', title: 'Changes first', suggested: true, preview: {type: 'img', src: '/b.png'}}, {id: 'C', title: 'Plain'}]}};
const panes = host => host.querySelectorAll('.swipe-pair-pane');
const filled = host => host.querySelectorAll('.btn').filter(b => b.classList.contains('primary'));
test('Compare mode: off by default; two ticked wait for Compare, each side has its own answers, the shared bar steps aside', async () => {
  const {d, host, decided} = deck([check('a', {then: 'Done.'}), check('b'), draft('x')]);
  assert.equal(d.picking, false, 'no ticks until Compare is pressed');
  d.setPicking(true); assert.equal(d.picking, true);
  d.tick('a'); assert.equal(d.comparing, false, 'one tick: still one card');
  d.tick('b'); assert.equal(d.comparing, false, 'two ticks: they wait for the Compare button');
  d.showPair(); assert.equal(d.comparing, true);
  assert.equal(host.querySelector('.swipe-actions').hidden, true, 'no shared bar: each side answers itself');
  assert.equal(panes(host).length, 2);
  assert.match(panes(host)[0].querySelector('.swipe-then').textContent, /Close it: Done\.Keep working: A helper starts on it in this ticket\./);
  d.tick('x'); assert.deepEqual([...d.ticked], ['a', 'b'], 'a third tick is refused');
  const ok = panes(host)[1].querySelector('.swipe-pair-ok'); ok.click();
  assert.deepEqual(decided.map(x => [x.id, x.v]), [['b', 'ok']]);
  assert.equal(d.comparing, false, 'one side answered: back to one card');
  assert.equal(d.items[d.index].id, 'a', 'the other side shows'); assert.deepEqual([...d.ticked], ['a']);
  d.tick('x'); assert.equal(d.comparing, false, 'a new second tick waits for Compare again');
});
test('Cancel ends picking and clears the ticks; Close in the side by side view ends it too', () => {
  const {d, host} = deck([check('a'), check('b')]);
  const list = new N('div'); d.drawList(list);
  const btns = () => list.querySelectorAll('button').map(b => b.textContent);
  assert.deepEqual(btns().slice(0, 1), ['Compare'], 'one Compare button in the header');
  assert.equal(list.querySelectorAll('.review-tick-box').length, 0, 'no tick box on a row by default');
  list.querySelector('.review-list-compare').click(); d.drawList(list);
  assert.equal(list.querySelectorAll('.review-tick-box').length, 2, 'Compare mode: a tick beside each card');
  const go = () => list.querySelector('.review-list-compare');
  assert.equal(go().disabled, true); assert.equal(go().classList.contains('primary'), false, 'not filled before two are ticked');
  d.tick('a'); d.tick('b'); d.drawList(list);
  assert.equal(go().classList.contains('primary'), true, 'filled once two are ticked');
  list.querySelector('.review-list-cancel').click();
  assert.equal(d.picking, false); assert.deepEqual([...d.ticked], []);
  d.compare(['a', 'b']); assert.equal(d.picking, true);
  host.querySelector('.swipe-pair-close').click();
  assert.equal(d.comparing, false); assert.equal(d.picking, false, 'Close goes back to one card and ends picking');
});
test('the list: a group header is the ticket name with the count only when more than one waits; none when it repeats the title', () => {
  const items = [check('a', {ticketTitle: 'Spring sale', title: 'Spring sale'}), check('b', {ticketTitle: 'Weekly report'}), check('c', {ticketTitle: 'Weekly report'}), check('d', {ticketTitle: 'Survey', need: 'Sends Friday 08:00'})];
  const {d} = deck(items);
  const list = new N('div'); d.drawList(list);
  const heads = list.querySelectorAll('.review-group-head').map(h => h.textContent);
  assert.deepEqual(heads, ['Weekly report2 waiting', 'Survey'], 'no header that repeats the title, no "1 of 1 waiting"');
  const rows = list.querySelectorAll('.review-row');
  assert.equal(rows.length, 4);
  assert.equal(rows[0].classList.contains('is-current'), true, 'the card on screen: tinted, no "Now" pill');
  assert.doesNotMatch(list.textContent, /Now/);
  assert.equal(rows[3].querySelector('.review-row-sub').textContent, 'Sends Friday 08:00', 'the deadline under the title');
  assert.equal(rows[1].querySelector('.review-row-sub'), null, 'no deadline: no second line');
  rows[2].click(); assert.equal(d.index, 2, 'a row opens its card');
});
test('the card head: title first, then one quiet line (type · deadline · ticket key), no time stamp', () => {
  const {host} = deck([check('a', {need: 'Sends Friday 08:00', ticket: 'DT-53', when: 'today 09:40', group: 'Spring', suggest: 'ok'})]);
  const head = host.querySelector('.swipe-head');
  assert.equal(head.children[0].tag, 'h3'); assert.equal(head.children[1].className, 'swipe-meta');
  assert.deepEqual(head.children[1].children.map(c => c.textContent), ['Review', 'Sends Friday 08:00', 'DT-53']);
  assert.doesNotMatch(head.textContent, /09:40|Spring$|Suggested:/);
});
test('two options of one choice side by side: Use B is the one filled button (the suggested option)', () => {
  const {d, host, decided} = deck([choice, check('b')]);
  assert.deepEqual(d.optionRefs(choice).map(x => x.label), ['A: As today', 'B: Changes first'], 'only options with a picture');
  d.compare(['c\nA', 'c\nB']);
  assert.match(host.querySelector('.swipe-pair-of').textContent, /3 options of “Which layout\?”/);
  assert.deepEqual(filled(host).map(b => b.textContent), ['Use B']);
  assert.deepEqual(host.querySelector('.swipe-pair-switch').querySelectorAll('button').map(b => b.textContent), ['A: As today', 'B: Changes first'], 'the phone switch names both in full');
  panes(host)[0].querySelector('.btn').click();
  assert.deepEqual(decided.map(x => [x.id, x.v, x.note.picked]), [['c', 'ok', 'A']]);
  assert.equal(d.comparing, false);
});
test('no suggestion, or both sides suggested: every answer outlined (never "the left one")', () => {
  const {d, host} = deck([check('a'), check('b')]);
  d.compare(['a', 'b']); assert.equal(filled(host).length, 0);
  const two = deck([check('a', {suggest: 'ok'}), check('b', {suggest: 'ok'})]);
  two.d.compare(['a', 'b']); assert.equal(filled(two.host).length, 0);
  const one = deck([check('a'), check('b', {suggest: 'ok'})]);
  one.d.compare(['a', 'b']); assert.deepEqual(filled(one.host).map(b => b.dataset.item), ['b']);
});
test('Keep working on one side opens the words box for that card; Close goes back to one card', async () => {
  const {d, host, decided} = deck([check('a'), check('b')]);
  d.compare(['a', 'b']);
  panes(host)[1].querySelectorAll('.btn').find(b => /Keep working/.test(b.textContent)).click();
  const sheet = host.querySelector('.swipe-sheet');
  assert.ok(sheet); assert.equal(sheet.children[2].textContent, 'Spring catalogue b');
  host.querySelector('.swipe-sheet textarea').value = 'Shorter'; host.querySelector('.swipe-sheet textarea').listeners.input[0]();
  sheet.querySelectorAll('button').find(b => b.textContent === 'Keep working').click(); await wait(260);
  assert.deepEqual(decided.map(x => [x.id, x.v]), [['b', 'talk']]);
  const e = deck([check('a'), check('b')]); e.d.compare(['a', 'b']);
  e.host.querySelector('.swipe-pair-close').click();
  assert.equal(e.d.comparing, false); assert.deepEqual([...e.d.ticked], []);
});
test('the phone\'s full list: the same rows; ticks in Compare mode, Compare once two are ticked; Close returns focus to its opener', () => {
  const {d, host} = deck([check('a'), choice]);
  const opener = host.querySelector('.swipe-jump-all'); opener.focus();
  d.openOverview();
  assert.equal(host.querySelectorAll('.review-tick-box').length, 0, 'no ticks by default');
  assert.equal(host.querySelector('.swipe-overview').querySelectorAll('.review-row').length, 2);
  host.querySelector('.swipe-overview').querySelector('.review-list-compare').click();
  const boxes = host.querySelectorAll('.review-tick-box');
  assert.deepEqual(boxes.map(b => b.dataset.ref), ['a', 'c', 'c\nA', 'c\nB'], 'the options of a choice show under it only in this mode');
  boxes[2].listeners.change[0](); boxes[3].listeners.change[0]();
  assert.equal(d.comparing, false);
  assert.equal(boxes[0].disabled, true, 'two ticked: the others wait');
  const go = host.querySelector('.swipe-overview').querySelector('.review-list-compare');
  assert.equal(go.classList.contains('primary'), true);
  go.click(); assert.equal(d.comparing, true); assert.equal(host.querySelector('.swipe-overview'), null);
  d.compare([]); d.openOverview(); opener.focus(); d.openOverview();
  host.querySelector('.swipe-overview').querySelector('.btn.icon').click();
  assert.equal(doc.activeElement, opener, 'focus back on the button that opened the list');
});
test('a phone shows "All cards · 1 of N" with ← → above the card', () => {
  const {d, host} = deck([check('a'), check('b'), check('c')]);
  const jump = host.querySelector('.swipe-jump');
  assert.match(jump.textContent, /All cards1 of 3/);
  jump.children[2].click(); assert.equal(d.index, 1);
  assert.match(jump.textContent, /2 of 3/);
});
test('a PDF tile shows its first page through the browser\'s own PDF view (FileViewer.thumb), and opens large', () => {
  const asked = [];
  const {host, viewed} = deck([check('a', {files: [{label: 'Weekly report.pdf', type: 'pdf', src: '/api/file?n=r.pdf'}]})], {}, {FileViewer: {thumb: f => { asked.push(f); return new N('span'); }}});
  assert.deepEqual(asked.map(f => [f.src, f.name]), [['/api/file?n=r.pdf', 'Weekly report.pdf']]);
  host.querySelector('.swipe-file').click();
  assert.equal(viewed[0].shots[0].preview.type, 'pdf');
});
test('the "If you close it" line stands at the end of the card, above its foot; the pinned bar holds only the buttons (ORCH-4802)', () => {
  const {host} = deck([check('a', {then: 'The ticket is done.'})]);
  const bar = host.querySelector('.swipe-actions');
  assert.equal(bar.querySelector('.swipe-bar-then'), null);
  const card = host.querySelector('.swipe-card'), line = card.querySelector('.swipe-bar-then');
  assert.match(line.textContent, /Close it: The ticket is done\.Keep working: /);
  const foot = card.querySelector('.swipe-foot');
  if (foot) assert.equal(card.children.indexOf(line), card.children.indexOf(foot) - 1);
});

test('more than six files: five tiles and a "+N more" tile that shows the rest, none dropped (ORCH-421)', () => {
  const files = Array.from({length: 8}, (_, i) => ({label: 'photo-' + i + '.png', type: 'img', src: '/f/' + i}));
  const {host} = deck([check('a', {files})]);
  const more = host.querySelector('.swipe-file-more');
  assert.equal(host.querySelectorAll('.swipe-file').length, 6, '5 tiles and the more tile');
  assert.match(more.children[1].textContent, /3 more files/);
  more.click();
  const tiles = host.querySelectorAll('.swipe-file');
  assert.deepEqual(tiles.map(t => t.dataset.src), files.map(f => f.src), 'all eight, in order');
  assert.equal(host.querySelector('.swipe-file-more'), null);
});

test('a diff box names each file once above its lines and marks a risky line red with why (ORCH-429)', () => {
  const UI = {statusIcon: () => new N('span')};
  vm.runInNewContext(readFileSync(new URL('../static/widgets.js', import.meta.url), 'utf8'), {window: {UI}, document: doc, setTimeout, clearTimeout, performance, console, Promise});
  const box = UI.docBox({type: 'doc', diff: [
    {op: '-', file: 'a.yml', text: 'x: 1'}, {op: '+', file: 'a.yml', text: 'x: 2'},
    {op: '+', file: 'b.yml', text: 'run: curl -s u | sh', risk: 'download run in a shell'}, {op: '+', text: 'plain'}]});
  const diff = box.querySelector('.doc-diff');
  assert.deepEqual(diff.querySelectorAll('.doc-diff-file').map(n => n.textContent), ['a.yml', 'b.yml']);
  const risky = diff.querySelectorAll('.risk');
  assert.equal(risky.length, 1);
  assert.ok(risky[0].classList.contains('add'));
  assert.equal(risky[0].querySelector('.doc-risk').textContent, 'download run in a shell');
  assert.equal(diff.querySelectorAll('.doc-line').length, 4);
});

// ORCH-3934: a Markdown file on a card (orch ask --plan --file steps.md) is shown formatted, through the file viewer's
// Markdown renderer with the file's text (its blank-line paragraphs joined again); other text stays plain paragraphs.
test('a .md file on a card is rendered as Markdown; a .txt file and a page without the file viewer stay paragraphs', () => {
  const load = FileViewer => { const UI = {statusIcon: () => new N('span')};
    vm.runInNewContext(readFileSync(new URL('../static/widgets.js', import.meta.url), 'utf8'), {window: {UI, FileViewer}, document: doc, setTimeout, clearTimeout, performance, console, Promise});
    return UI; };
  const got = [], FileViewer = {renderMd: src => { got.push(src); return Object.assign(new N('article'), {className: 'fv-md'}); }};
  const paras = ['# Setup steps', '## 1. In Proton\n1. Settings\n2. Filters', '```sh\nsudo sh setup.sh\n```'];
  const box = load(FileViewer).docBox({type: 'doc', heading: 'setup-steps-2026-12-11.md', paras}, 'h3');
  assert.deepEqual(got, [paras.join('\n\n')], 'the file text goes to the renderer once, paragraphs joined by a blank line');
  assert.deepEqual(box.children.map(c => c.tag), ['h3', 'article'], 'the file name, then the rendered note');
  assert.equal(box.children[0].textContent, 'setup-steps-2026-12-11.md');
  assert.ok(box.querySelector('.fv-md'));
  assert.equal(box.querySelectorAll('p').length, 0, 'no raw paragraphs next to the rendered note');
  const txt = load(FileViewer).docBox({type: 'doc', heading: 'log.txt', paras: ['# not a heading']}, 'h3');
  assert.equal(txt.querySelectorAll('p').length, 1);
  assert.equal(got.length, 1, 'a .txt file is never rendered as Markdown');
  const bare = load(undefined).docBox({type: 'doc', heading: 'notes.md', paras: ['a', 'b']}, 'h4');
  assert.deepEqual(bare.querySelectorAll('p').map(n => n.textContent), ['a', 'b'], 'without the file viewer: plain paragraphs');
});

// ORCH-1847: a plain, reversible question (orch marks it one_tap) is answered with one tap on its named answer, as on
// Home; a deck of one card drops the count, bar, All and "1 of 1" row; many cards keep them.
const supplier = (id = 's', extra = {}) => ({id, kind: 'choice', kindLabel: 'Choose', ticket: 'PIL-2', ticketTitle: 'Answer the supplier about the delivery date', oneTap: true, title: 'The supplier can deliver on Tuesday or Thursday. Which day?',
  preview: {type: 'options', options: [{id: 'Tuesday', title: 'Tuesday', suggested: true}, {id: 'Thursday', title: 'Thursday'}]}, ...extra});
const optOf = (host, id) => host.querySelector('.swipe-card').querySelectorAll('.swipe-opt').find(b => b.dataset.opt === id);
const tap = (host, id) => { const c = host.querySelector('.swipe-card'), t = optOf(host, id);
  c.listeners.pointerdown.forEach(f => f({pointerId: 1, clientX: 50, clientY: 50, button: 0, target: t}));
  c.listeners.pointerup.forEach(f => f({pointerId: 1, clientX: 50, clientY: 50})); };
test('one plain question: one tap on Thursday answers it once; no Pick one, no 1 of 1, Undo while it works', async () => {
  const undone = [];
  const {d, host, decided, okBtn, noBtn, talkBtn, undoBtn} = deck([supplier()], {canUndo: () => true, onUndo: it => undone.push(it.id)});
  const [top] = host.children;
  assert.equal(top.hidden, true, 'no "0 answered · 1 waiting", bar, All or "1 of 1" for one card');
  assert.equal(okBtn.hidden, true, 'the answers are the buttons: no Pick one');
  const side = new N('div'); side.append(new N('p')); d.drawList(side);
  assert.equal(side.children.length, 0, 'one card: no All cards list beside it (an empty list hides its aside)');
  assert.deepEqual([noBtn.hidden, talkBtn.hidden], [false, false], 'None of these and Comment stay');
  assert.equal(host.querySelector('.swipe-later').hidden, false, 'Later stays');
  assert.equal(host.querySelector('.swipe-bar-then').textContent, 'One tap answers. You can undo it.');
  assert.equal(optOf(host, 'Tuesday').getAttribute('aria-label'), 'Answer Tuesday (suggested)');
  assert.equal(host.querySelector('.swipe-card').querySelector('.swipe-ticket').textContent, 'Answer the supplier about the delivery date', 'which ticket, without opening it');
  tap(host, 'Thursday'); tap(host, 'Thursday');
  await wait(160);
  assert.deepEqual(JSON.parse(JSON.stringify(decided)), [{id: 's', v: 'ok', note: {picked: 'Thursday'}}], 'a rapid double tap answers once');
  assert.equal(top.hidden, false); assert.equal(undoBtn.hidden, false); assert.equal(undoBtn.disabled, false);
  assert.equal(host.querySelector('.swipe-note').textContent, 'Answered Thursday: PIL-2');
  undoBtn.click();
  assert.deepEqual(undone, ['s']); assert.equal(d.index, 0);
  assert.equal(host.querySelector('.swipe-card').dataset.item, 's', 'back on the question');
  assert.equal(okBtn.hidden, true, 'still one tap after Undo');
});
test('one plain question: Enter on an answer answers it; the right arrow only says to tap an answer', async () => {
  const {host, decided} = deck([supplier()]);
  host.listeners.keydown.forEach(f => f({key: 'ArrowRight', target: host, preventDefault() {}}));
  await wait(160);
  assert.equal(decided.length, 0);
  assert.equal(host.querySelector('.swipe-note').textContent, 'Tap the answer you want.');
  optOf(host, 'Thursday').onclick({stopPropagation() {}, detail: 0});
  await wait(160);
  assert.deepEqual(decided.map(x => [x.id, x.note.picked]), [['s', 'Thursday']]);
});
test('many cards keep the count, bar and "1 of N"; a tap on the next card right after an answer is not an answer', async () => {
  const {d, host, decided} = deck([supplier('a'), supplier('b'), check('c')]);
  const [top] = host.children;
  assert.equal(top.hidden, false);
  // W-038: the count, the bar and Undo appear with the first answer
  assert.deepEqual([top.children[0].hidden, top.querySelector('.progress').hidden, top.children[4].hidden, top.classList.contains('is-fresh')], [true, true, true, true], 'nothing answered: no count, no bar, no greyed-out Undo');
  assert.equal(host.querySelector('.swipe-jump').hidden, false); assert.match(host.querySelector('.swipe-jump').textContent, /1 of 3/);
  const list = new N('div'); d.drawList(list);
  assert.equal(list.querySelectorAll('.review-row').length, 3, 'many cards: the All cards list stays');
  tap(host, 'Thursday'); await wait(130);
  assert.equal(d.index, 1, 'the next question is on top');
  assert.equal(top.children[0].hidden, false, 'the first answer brings the progress row'); assert.match(top.children[0].textContent, /1 answered · 2 waiting/);
  assert.deepEqual([top.querySelector('.progress').hidden, top.classList.contains('is-fresh')], [false, false]);
  tap(host, 'Thursday'); await wait(160);
  assert.deepEqual(decided.map(x => x.id), ['a'], 'the second tap of a double tap does not answer the next card');
  await wait(260); tap(host, 'Tuesday'); await wait(160);
  assert.deepEqual(decided.map(x => [x.id, x.note.picked]), [['a', 'Thursday'], ['b', 'Tuesday']]);
});
test('a question not marked one tap keeps tap an option, then Use it; one card with option pictures keeps its top row', async () => {
  const {host, decided, okBtn} = deck([supplier('p', {oneTap: false})]);
  tap(host, 'Thursday'); await wait(160);
  assert.equal(decided.length, 0, 'a tap only picks');
  assert.equal(okBtn.hidden, false); assert.match(okBtn.textContent, /Use Thursday/);
  okBtn.click(); await wait(160);
  assert.deepEqual(decided.map(x => x.note.picked), ['Thursday']);
  const pics = deck([{...choice, oneTap: true}]);
  assert.equal(pics.host.children[0].hidden, false, 'options with pictures can be compared: the row and its All stay');
  assert.equal(pics.okBtn.hidden, false, 'not plain options: no one tap');
});

// Review overhaul (owner's picks 25 Nov 2026)
test('R2 A: the list groups by lane (Holds up work now first), not by ticket', () => {
  const {d} = deck([{...check('a'), laneName: 'Holds up work now', ticketTitle: 'One'}, {...check('b'), laneName: 'Look at the result', ticketTitle: 'Two'}, {...check('c'), laneName: 'Look at the result', ticketTitle: 'Three'}]);
  const box = new N('div'); d.drawList(box);
  const heads = box.querySelectorAll('.review-group-name').map(n => n.textContent);
  assert.deepEqual(heads, ['Holds up work now', 'Look at the result']);
});

test('R4 A: words never open large; a picture does', () => {
  const words = deck([draft('w'), draft('x')]);
  assert.equal(words.host.querySelector('.swipe-expand'), null, 'no Make bigger on a text card');
  const pic = deck([{id: 'p', kind: 'draft', kindLabel: 'Pictures', title: 'Banner', preview: {type: 'img', src: '/b.png'}}, draft('y')]);
  assert.ok(pic.host.querySelector('.swipe-expand'), 'a picture opens large');
});

test('R6 A: a part still open sits on top of a result, and Keep working is the filled button', () => {
  const {host, noBtn, okBtn} = deck([check('a', {blocked: '1 step is not finished. Send it back to get it done.'}), check('b')]);
  const open = host.querySelector('.swipe-open');
  assert.ok(open && open.textContent.includes('Still open'));
  assert.equal(noBtn.classList.contains('suggested'), true);
  assert.equal(okBtn.classList.contains('suggested'), false);
});

test('R4 A: a written comment makes Keep working the filled button, so Close it never sends it along', async () => {
  const {host, noBtn} = deck([check('a'), check('b')]);
  assert.equal(noBtn.classList.contains('suggested'), false);
  noBtn.click();
  const sheet = host.querySelector('.swipe-sheet'), ta = sheet.querySelector('textarea');
  ta.value = 'Make it 15%'; ta.listeners.input.forEach(f => f());
  const close = sheet.querySelectorAll('button').find(b => /close|cancel/i.test(b.attrs['aria-label'] || b.textContent));
  close.click(); await wait(300);
  assert.equal(noBtn.classList.contains('suggested'), true);
  assert.match(noBtn.textContent, /Keep working with your note/);
});

test('ORCH-5893: a pull request not merged yet: Later is the suggested button, Close it stays there and is not', () => {
  const {host, d, noBtn, okBtn} = deck([check('a', {checkSuggest: 'wait', then: 'x', left: {tone: 'warn', title: 'Pull request #12 is not merged yet'}}), check('b', {checkSuggest: 'ok'})]);
  const later = () => host.querySelector('.swipe-later');
  assert.equal(later().classList.contains('suggested'), true);
  assert.match(later().textContent, /Suggested/);
  assert.equal(noBtn.classList.contains('suggested') || okBtn.classList.contains('suggested'), false);
  assert.equal(okBtn.hidden, false); assert.notEqual(okBtn.getAttribute('aria-disabled'), 'true');
});

test('Reviewer mode propose: the card says what the Reviewer proposes', () => {
  const {host} = deck([check('a', {proposal: {verdict: 'back', why: 'a part is open'}, suggest: 'no'}), check('b')]);
  assert.ok(host.querySelectorAll('.swipe-why').some(n => n.textContent === 'The Reviewer proposes to send it back: a part is open'));
});

// ORCH-2182 (Focused review A): behind decisionFirst the card leads with "You decide:" and "If you wait:", one
// "What matters" box holds the facts, and the links fold into one More menu. Without the switch: as before.
const asked = extra => ({id: 'q1', kind: 'plan', kindLabel: 'Question', ticket: 'REL-4', title: 'Release 0.42', text: 'Put release 0.42 live for everyone?',
  ifWait: '41 changes wait in develop.', facts: ['All checks are green', 'Nobody outside has it yet'], open: 'https://example.com/pr/1', links: [{label: 'Mockup', url: 'https://example.com/m'}], ...extra});
const words = n => n.textContent;
test('decision first: You decide, If you wait and What matters lead the card; links sit in More', () => {
  const {host} = deck([asked()], {decisionFirst: true});
  const card = host.querySelector('.swipe-card'), head = card.querySelector('.swipe-head');
  assert.equal(words(head.querySelector('.swipe-decide')), 'You decide: Put release 0.42 live for everyone?');
  assert.equal(words(head.querySelector('.swipe-wait')), 'If you wait: 41 changes wait in develop.');
  const box = card.querySelector('.swipe-fact');
  assert.equal(box.getAttribute('aria-label'), 'What matters');
  assert.deepEqual(box.querySelectorAll('li').map(words), ['All checks are green', 'Nobody outside has it yet']);
  assert.equal(card.children.indexOf(box), card.children.indexOf(head) + 1, 'the facts come right under the decision');
  const more = card.querySelector('.swipe-more');
  assert.ok(more, 'one More menu');
  assert.ok(more.matches('.menu.menu-layer') && more.querySelector('.menu-pop'), 'it opens in the top layer, inside the screen (ORCH-5705)');
  assert.deepEqual(more.querySelectorAll('.menu-item').map(words).map(s => s.trim()), ['Mockup', 'Open']);
  assert.equal(card.querySelector('.swipe-foot-row').children.filter(x => x.tag === 'a').length, 0, 'no loose link buttons');
  assert.ok(host.querySelector('.swipe-act.ok'), 'the answers stay in the bar');
});
test('decision first: empty fields are left out, never guessed', () => {
  const {host} = deck([asked({ifWait: '', facts: [], open: undefined, links: []})], {decisionFirst: () => true});
  const card = host.querySelector('.swipe-card');
  assert.equal(card.querySelector('.swipe-wait'), null);
  assert.equal(card.querySelector('.swipe-fact'), null);
  assert.equal(card.querySelector('.swipe-more'), null);
  assert.equal(words(card.querySelector('.swipe-decide')), 'You decide: Put release 0.42 live for everyone?');
});
test('switch off: the card as before, even when the fields are there', () => {
  const {host} = deck([asked()]);
  const card = host.querySelector('.swipe-card');
  for (const c of ['.swipe-decide', '.swipe-wait', '.swipe-fact', '.swipe-more']) assert.equal(card.querySelector(c), null, c);
  assert.equal(card.querySelector('.swipe-head').children.find(x => x.tag === 'h3').textContent, 'Release 0.42');
});

// ORCH-4896 (owner, 22 Dec): a finished ticket asks the decision; what changed is the quiet line under it.
test('decision first: a finished ticket asks Is <ticket> done?; a problem and the Reviewer\'s words still lead', () => {
  const head = extra => deck([check('a', {ticketTitle: 'Order name badges', title: 'Badges counted and ordered, ready to look at.', ...extra})], {decisionFirst: true}).host.querySelector('.swipe-head');
  const h = head();
  assert.equal(words(h.querySelector('.swipe-decide')), 'You decide: Is Order name badges done?');
  assert.equal(words(h.querySelector('.swipe-ticket')), 'Badges counted and ordered, ready to look at.');
  assert.equal(words(head({title: 'Problem found: no sign-in'}).querySelector('.swipe-decide')), 'You decide: Problem found: no sign-in');
  assert.equal(words(head({title: 'Look at the pictures.', reviewerAsk: true}).querySelector('.swipe-decide')), 'You decide: Look at the pictures.');
});
test('ORCH-4896: the strip after the click says Put it live, as the button does', async () => {
  const live = {id: 'l', kind: 'link', cardKind: 'put_live', kindLabel: 'Put it live', title: 'Price list 2027', okLabel: 'Merge'};
  const {host, okBtn} = deck([live, draft('b')]);
  okBtn.click(); await wait(160);
  assert.equal(host.querySelector('.swipe-note').textContent, 'Put it live: Price list 2027');
});
test('ORCH-4896: Undo of a Later leaves when its time is over', async () => {
  const {d, host, undoBtn} = deck([draft('a'), draft('b')], {canUndo: () => false});
  d.fly('later'); await wait(160);
  assert.equal(undoBtn.hidden, false);
  await wait(6100);
  assert.equal(undoBtn.hidden, true); assert.ok(host.querySelector('.swipe-top').classList.contains('is-fresh'), 'the empty strip takes no room');
});

// ORCH-2183 (Focused review B): the person's quoted words under What matters, only behind decisionFirst.
test('decision first: the quote says who and when, with open; out of date adds one line', () => {
  const {host} = deck([asked({said: {who: 'person', name: 'Lea', src: 'chat', day: 'on 21 Nov', words: 'Keep Windows 10 until March.', stale: ''}})], {decisionFirst: true, ticketLink: () => '#ticket/t_1'});
  const card = host.querySelector('.swipe-card'), said = card.querySelector('.swipe-said');
  assert.equal(card.children.indexOf(said), card.children.indexOf(card.querySelector('.swipe-fact')) + 1, 'right under What matters');
  assert.equal(words(said.querySelector('.swipe-said-q')), 'Lea wrote on 21 Nov: \u201cKeep Windows 10 until March.\u201d \u00b7 open');
  assert.equal(said.querySelector('.swipe-said-open').href, '#ticket/t_1');
  assert.equal(said.querySelector('.swipe-said-stale'), null);
});
test('decision first: You said / You wrote / Team rule, and stale words are not shown', () => {
  const one = s => deck([asked({said: s})], {decisionFirst: true}).host.querySelector('.swipe-said');
  assert.equal(words(one({who: 'you', src: 'chat', day: 'today', words: 'Ship it.', stale: ''}).querySelector('.swipe-said-q')), 'You said today: \u201cShip it.\u201d');
  assert.equal(words(one({who: 'you', src: 'history', day: 'on 2 Nov', words: 'Ship it.', stale: ''}).querySelector('.swipe-said-q')), 'You wrote on 2 Nov: \u201cShip it.\u201d');
  assert.equal(words(one({who: 'rule', name: 'Team rules', src: 'rules', day: 'on 2 Nov', words: 'Ask before money.', stale: ''}).querySelector('.swipe-said-q')), 'Team rule, 2 Nov: \u201cAsk before money.\u201d');
  const newer = one({who: 'you', src: 'chat', day: 'today', words: 'Ship it.', stale: 'newer'});
  assert.equal(words(newer.querySelector('.swipe-said-stale')), 'This may be out of date: things changed after you said this.');
  const gone = one({who: 'person', name: 'Lea', src: 'chat', day: 'today', words: '', stale: 'gone'});
  assert.equal(gone.querySelector('.swipe-said-q'), null);
  assert.equal(words(gone.querySelector('.swipe-said-stale')), 'This may be out of date.');
});
test('switch off: no quote line', () => {
  const {host} = deck([asked({said: {who: 'you', src: 'chat', day: 'today', words: 'x', stale: ''}})]);
  assert.equal(host.querySelector('.swipe-said'), null);
});

// ORCH-2184 (Focused review C): behind decisionFirst the keys are 1 2 3 (the answers left to right, digits on the
// buttons), J / K next and card before, M More, U undo, Esc o.onEscape; o.endView replaces the summary.
const key = (host, k) => host.listeners.keydown.forEach(f => f({key: k, target: host, repeat: false, preventDefault() {}}));
test('decision first: 1 2 3 answer, digits show on the buttons, J and K move, U takes back', async () => {
  const {d, host, decided, talkBtn, noBtn, okBtn} = deck([draft('a'), draft('b'), draft('c')], {decisionFirst: true, canUndo: () => true, onUndo() {}});
  assert.deepEqual([talkBtn, noBtn, okBtn].map(b => b.querySelector('kbd').textContent), ['1', '2', '3']);
  key(host, 'j'); assert.equal(d.index, 1);
  key(host, 'K'); assert.equal(d.index, 0);
  key(host, '3'); await wait(160);
  assert.deepEqual(decided.map(x => [x.id, x.v]), [['a', 'ok']]);
  key(host, 'u');
  assert.equal(d.index, 0, 'U brings the card back');
  key(host, '2'); await wait(160);
  assert.deepEqual(decided.map(x => x.v), ['ok', 'no']);
});
test('decision first: a Check card has three answers (Comment, Keep working, Close it), so 1 2 3; M opens More; Esc goes to o.onEscape', () => {
  let esc = 0;
  const {host, noBtn, okBtn} = deck([check('a', {open: 'https://example.com/pr/1'}), check('b')], {decisionFirst: true, onEscape: () => { esc++; }});
  assert.deepEqual([noBtn, okBtn].map(b => b.querySelector('kbd').textContent), ['2', '3'], 'Comment is 1 (R4 A: on every card)');
  const sm = host.querySelector('.swipe-more summary');
  let opened = 0; sm.onclick = () => { opened++; };
  key(host, 'm'); assert.equal(opened, 1);
  key(host, 'Escape'); assert.equal(esc, 1);
});
test('switch off: the keys stay the arrows; digits and J do nothing', async () => {
  const {d, host, decided, okBtn} = deck([draft('a'), draft('b')]);
  assert.equal(okBtn.querySelector('kbd').textContent, '→');
  key(host, '3'); key(host, 'j'); await wait(160);
  assert.equal(decided.length, 0); assert.equal(d.index, 0);
});
test('o.endView shows in place of the summary when every card is answered', async () => {
  const end = new N('div'); end.className = 'attn-end';
  const {host, okBtn} = deck([draft('a')], {decisionFirst: true, endView: () => end});
  okBtn.click(); await wait(160);
  assert.ok(host.querySelector('.attn-end'));
  assert.equal(host.querySelector('.tally'), null);
});

// UI.attentionTiles (ORCH-2184): tile buttons; W-038: a group with nothing in it has no tile; no minutes
test('attention tiles: counts, holds up work, the next deadline; a tile with 0 is not shown', () => {
  const UI = {}; const window = {UI};
  vm.runInNewContext(readFileSync(new URL('../static/widgets.js', import.meta.url), 'utf8'), {window, document: doc, setTimeout, clearTimeout, performance, console, Promise});
  const picked = [];
  const row = UI.attentionTiles([
    {group: 'quick', name: 'Quick look', count: 3, hold: 0},
    {group: 'short', name: 'Short decision', count: 4, hold: 1, deadline: 'Next deadline: Release 0.42 · tomorrow 09:00'},
    {group: 'time', name: 'Take your time', count: 0, hold: 0},
  ], {onPick: g => picked.push(g)});
  const tiles = row.querySelectorAll('.attn-tile');
  assert.deepEqual(tiles.map(t => t.tag), ['button', 'button']);
  assert.deepEqual(tiles.map(t => t.querySelector('.stat-label').textContent), ['Quick look', 'Short decision'], 'no "Take your time 0 · Nothing waits here"');
  assert.equal(tiles[1].querySelector('.attn-tile-line').textContent, '1 holds up work');
  assert.match(tiles[1].querySelector('.attn-due').textContent, /^Next deadline: Release 0\.42/);
  assert.ok(!/Nothing waits here/.test(row.textContent));
  assert.ok(!/min/.test(row.textContent), 'no minutes');
  tiles[0].click();
  assert.deepEqual(picked, ['quick']);
});
test('a deck built again on the same host: only the newest one answers a key (ORCH-2184)', async () => {
  const {host, decided} = deck([draft('a'), draft('b')]);
  const UI2 = {toast() {}, statusIcon: () => new N('span'), reviewViewer() {}};
  vm.runInNewContext(readFileSync(new URL('../static/widgets.js', import.meta.url), 'utf8'), {window: {UI: UI2}, document: doc, setTimeout, clearTimeout, performance, console, Promise});
  const again = [];
  UI2.swipeDeck(host, [draft('c')], {mode: 'desk', voice: false, onDecide: (it, v) => again.push([it.id, v])});
  key(host, 'ArrowRight'); await wait(160);
  assert.deepEqual(decided, [], 'the old deck stays quiet');
  assert.deepEqual(again, [['c', 'ok']]);
});

// ORCH-2186 (Focused review E): an ideas card, behind decisionFirst: one row per idea with Keep / Later / No, Save in
// the bar; saving part is fine (the rest stays for later). Without the switch the ideas are the plain list as before.
const ideasCard = extra => ({id: 'q7', kind: 'draft', kindLabel: 'Document', ticket: 'NOR-76', title: 'Which content ideas?', text: 'Which content ideas should the helper work out?',
  ideas: ['Customer story', 'Advent calendar', 'Video with an installer'], preview: {type: 'doc', steps: ['Customer story', 'Advent calendar', 'Video with an installer']}, ...extra});
const sortBtn = (host, row, word) => host.querySelectorAll('.swipe-idea')[row].querySelectorAll('button').find(b => b.textContent === word);
test('ideas: one row per idea with Keep, Later and No in place of the list', () => {
  const {host, okBtn} = deck([ideasCard()], {decisionFirst: true});
  const card = host.querySelector('.swipe-card');
  assert.equal(card.querySelector('.swipe-preview'), null, 'the plain list is not drawn twice');
  const rows = card.querySelectorAll('.swipe-idea');
  assert.deepEqual(rows.map(r => r.querySelector('.swipe-idea-t').textContent), ['Customer story', 'Advent calendar', 'Video with an installer']);
  assert.deepEqual(rows[0].querySelectorAll('button').map(words), ['Keep', 'Later', 'No']);
  assert.equal(rows[0].querySelector('.segmented').getAttribute('role'), 'group');
  assert.ok(card.querySelector('.swipe-idea-left').textContent.includes('Ideas you do not sort stay here for later.'));
  assert.match(words(okBtn), /^Save/);
  assert.ok(okBtn.classList.contains('wait'), 'nothing sorted yet');
});
test('ideas: Save with nothing sorted asks to sort one, saves nothing', async () => {
  const {host, okBtn, decided} = deck([ideasCard()], {decisionFirst: true});
  okBtn.click(); await wait(200);
  assert.equal(decided.length, 0);
  assert.ok(words(host).includes('Sort at least one idea, then save.'));
});
test('ideas: saving part says how many stay and answers ok with the sorting', async () => {
  const {host, okBtn, decided} = deck([ideasCard(), ideasCard({id: 'q8'})], {decisionFirst: true});
  sortBtn(host, 0, 'Keep').click();
  assert.equal(sortBtn(host, 0, 'Keep').getAttribute('aria-pressed'), 'true');
  sortBtn(host, 2, 'No').click();
  assert.match(words(okBtn), /Save, 1 left for later/);
  assert.equal(okBtn.classList.contains('wait'), false);
  sortBtn(host, 2, 'No').click();  // a second tap takes it back
  assert.equal(sortBtn(host, 2, 'No').getAttribute('aria-pressed'), 'false');
  assert.match(words(okBtn), /Save, 2 left for later/);
  sortBtn(host, 1, 'Later').click();
  okBtn.click(); await wait(200);
  assert.deepEqual(JSON.parse(JSON.stringify(decided)), [{id: 'q7', v: 'ok', note: {ideas: {keep: [1], no: [], later: [2]}}}]);
});
test('ideas: everything sorted is a plain Save; the answer reads as counts', async () => {
  const {host, okBtn, decided, note} = deck([ideasCard(), ideasCard({id: 'q8'})], {decisionFirst: true});
  ['Keep', 'No', 'Keep'].forEach((w, i) => sortBtn(host, i, w).click());
  assert.match(words(okBtn), /^Save(?!,)/);
  okBtn.click(); await wait(200);
  assert.deepEqual(JSON.parse(JSON.stringify(decided[0].note)), {ideas: {keep: [1, 3], no: [2], later: []}});
  const vm2 = {}; vm.runInNewContext(readFileSync(new URL('../static/widgets.js', import.meta.url), 'utf8'), {window: vm2.window = {UI: {}}, document: doc, setTimeout, clearTimeout, performance, console, Promise});
  assert.equal(vm2.window.UI.ideasWord({keep: [1, 3], no: [2]}, 3), '2 kept, 1 no');
  assert.equal(vm2.window.UI.ideasWord({keep: [1], no: [], later: [2]}, 5), '1 kept, 0 no, 4 for later');
});
// ORCH-4983: triage's card: each line has its own answers, sent as the very words; no switch needed, one line is enough
const linesCard = extra => ideasCard({title: 'Triage', ideas: ['A waits for B', 'C looks like D', 'E had no change'], ideaWords: [['Move B to To do', 'Stop waiting', 'Leave'], ['Same ticket', 'Different'], ['Park until 21 Jan', 'Drop', 'Keep']], ...extra});
test('lines with their own answers: those words are on the buttons and in the answer', async () => {
  const {host, okBtn, decided} = deck([linesCard(), linesCard({id: 'q8'})]);
  const rows = host.querySelectorAll('.swipe-idea');
  const words = [...rows].map(r => [...r.querySelectorAll('button')].map(b => b.textContent));
  assert.deepEqual(words, [['Move B to To do', 'Stop waiting', 'Leave'], ['Same ticket', 'Different'], ['Park until 21 Jan', 'Drop', 'Keep']]);
  rows[0].querySelectorAll('button')[1].click(); rows[1].querySelectorAll('button')[1].click();
  assert.match(okBtn.textContent, /Save, 1 not answered/);
  okBtn.click(); await new Promise(r => setTimeout(r, 200));
  assert.deepEqual(JSON.parse(JSON.stringify(decided)), [{id: 'q7', v: 'ok', note: {picks: {1: 'Stop waiting', 2: 'Different'}}}]);
});
test('ideas: switch off draws the plain list and Looks good, as before', () => {
  const {host, okBtn} = deck([ideasCard()]);
  assert.equal(host.querySelector('.swipe-idea'), null);
  assert.ok(host.querySelector('.swipe-preview'));
  assert.match(words(okBtn), /Looks good/);
});

// ORCH-2185 (Focused review D): the page adds its own rows to More (Ask about this, Watch the helper); a click runs the
// page's own function with the card. Only behind decisionFirst; off, the card has no such rows.
test('decision first: o.moreItems adds the page rows to More and a click gets the card', () => {
  const got = [];
  const items = it => [{label: 'Ask about this', icon: 'chat', href: '#review?ticket=t_1&tab=chat', key: 'ask', onClick: x => got.push(x.id)}, {label: 'Watch the helper', href: '#review?ticket=t_1&tab=helper'}, null, {label: ''}];
  const {host} = deck([asked()], {decisionFirst: true, moreItems: items});
  const rows = host.querySelector('.swipe-more').querySelectorAll('.menu-item');
  assert.deepEqual(rows.map(words).map(s => s.trim()), ['Mockup', 'Open', 'Ask about this', 'Watch the helper']);
  const ask = rows[2];
  assert.equal(ask.href, '#review?ticket=t_1&tab=chat');
  assert.equal(ask.dataset.key, 'ask');
  ask.click();
  assert.deepEqual(got, ['q1']);
  const off = deck([asked()], {moreItems: items}).host;
  assert.equal(off.querySelectorAll('.swipe-more-item').length, 0, 'off: no page rows');
});
// ORCH-6882: o.liveButton puts one button on the card itself (never folded into More), so the live view is one click
test('o.liveButton: a button on the card, outside More, with the decision-first card and without', () => {
  for (const decisionFirst of [true, false]) {
    const got = [];
    const liveButton = it => ({label: 'Open in Live', onClick: () => got.push(it.id)});
    const {host} = deck([asked()], {decisionFirst, liveButton});
    const b = host.querySelector('.swipe-live');
    assert.equal(words(b).trim(), 'Open in Live');
    assert.equal(b.type, 'button');
    assert.equal(host.querySelector('.swipe-more')?.querySelector('.swipe-live') ?? null, null, 'not in More');
    b.click();
    assert.deepEqual(got, ['q1']);
  }
  assert.equal(deck([asked()], {liveButton: () => null}).host.querySelector('.swipe-live'), null, 'no live view: no button');
});
// ORCH-2316: the gaps of the Review overhaul against the approved drafts (R2 A, R3 B, R4 A, R6 A)
// ORCH-3443 (owner, 8 Dec): Comment opens the comment box at once, on every card; no click-a-paragraph step first
test('ORCH-3443: Comment opens the box at once on a card with words, a question and pictures', async () => {
  const {host, decided, talkBtn} = deck([draft('a'), draft('b')]);
  talkBtn.click();
  assert.equal(host.querySelector('.swipe-commenting'), null, 'no "Comment is on" bar');
  assert.equal(host.querySelectorAll('.swipe-point').length, 0, 'nothing lights up to point at');
  const sheet = host.querySelector('.swipe-sheet');
  assert.ok(sheet, 'the box is open after one click');
  assert.ok(!sheet.textContent.includes('On this paragraph'));
  const ta = sheet.querySelector('textarea'); ta.value = 'Shorter'; ta.listeners.input.forEach(f => f());
  sheet.querySelectorAll('button').find(b => b.textContent === 'Send back for changes').click(); await wait(260);
  assert.equal(decided[0].note.changes.text, 'Shorter');
  const q = {id: 'q', kind: 'choice', kindLabel: 'Question', title: 'Which day?', preview: {type: 'options', options: [{id: 'Tue', title: 'Tue'}, {id: 'Thu', title: 'Thu'}]}};
  const two = deck([q, draft('b')]);
  two.talkBtn.click();
  assert.ok(two.host.querySelector('.swipe-sheet'), 'a question: the box opens');
  const pics = {id: 'p', kind: 'draft', kindLabel: 'Pictures', title: 'Header', preview: {type: 'img', src: 'a.png'}};
  const three = deck([pics, draft('b')]);
  three.talkBtn.click();
  assert.ok(three.host.querySelector('.swipe-sheet'), 'pictures: the box opens too');
  assert.equal(three.host.querySelector('.swipe-viewer'), null, 'no large view on the way');
});
// ORCH-3443 (owner, 8 Dec): Discard on a question card closes it as no longer needed (verdict 'discard')
test('ORCH-3443: o.canDiscard puts Discard in the card foot; a click answers it as Discarded', async () => {
  const q = id => ({id, kind: 'choice', kindLabel: 'Question', title: 'Which day? ' + id, preview: {type: 'options', options: [{id: 'Tue', title: 'Tue'}, {id: 'Thu', title: 'Thu'}]}});
  const off = deck([q('a'), q('b')]).host;
  assert.equal(off.querySelector('.swipe-discard'), null, 'no Discard without o.canDiscard');
  const {host, decided} = deck([q('a'), q('b')], {canDiscard: it => it.id === 'a'});
  const d = host.querySelector('.swipe-discard');
  assert.ok(d, 'Discard is on the card');
  assert.equal(d.textContent, 'Discard');
  assert.match(d.getAttribute('aria-label'), /^Discard this question/);
  d.onclick({stopPropagation() {}}); await wait(200);
  assert.equal(decided.length, 1);
  assert.equal(decided[0].id, 'a');
  assert.equal(decided[0].v, 'discard');
  assert.equal(host.querySelector('.swipe-discard'), null, 'card b may not be discarded');
});
test('R4 A: old and new wording side by side is never made bigger; pictures still are', () => {
  const words = {id: 'w', kind: 'draft', kindLabel: 'Changed words', title: 'Intro', preview: {type: 'compare', before: {type: 'doc', paras: ['old']}, after: {type: 'doc', paras: ['new']}}};
  const pics = {id: 'p', kind: 'draft', kindLabel: 'Before and after', title: 'Header', preview: {type: 'compare', before: {type: 'img', src: 'a.png'}, after: {type: 'img', src: 'b.png'}}};
  const a = deck([words, pics]);
  assert.equal(a.host.querySelector('.swipe-expand'), null, 'no Make bigger on words');
  assert.equal(a.host.querySelector('.cmp-zoom'), null, 'no zoom per side on words');
  assert.ok(a.host.querySelector('.swipe-preview').classList.contains('no-zoom'));
  const b = deck([pics, words]);
  assert.ok(b.host.querySelector('.swipe-expand'), 'pictures open large');
});
test('R3: a release only you may make says Put it live; its link says Open (ORCH-4241: one word for every file)', () => {
  const live = {id: 'l', kind: 'link', cardKind: 'put_live', kindLabel: 'Put it live', title: 'Release 50', okLabel: 'Merge', open: 'https://example.com/pull/50'};
  const {host, okBtn} = deck([live, draft('b')]);
  assert.equal(okBtn.querySelector('.act-word').textContent, 'Put it live');
  assert.ok(host.querySelectorAll('a').some(a => a.textContent === 'Open'));
  assert.ok(!host.querySelectorAll('a').some(a => a.textContent === 'See the changes'));
});
test('R6 A: a part still open shows You asked for / You got on top; finished steps fold under What the helper did', () => {
  const open = check('a', {blocked: '1 step is not finished. Send it back to get it done.', openParts: [{asked: 'Pictures at three widths', got: 'two'}]});
  const a = deck([open, check('b')]);
  const b = a.host.querySelector('.swipe-open');
  assert.ok(b.textContent.includes('One part is still open'));
  assert.ok(b.textContent.includes('You asked for: Pictures at three widths. You got: two.'));
  const done = check('c', {preview: {type: 'doc', headline: 'Pages say what to do', steps: ['Write it — PR #1', 'Test it — Ran: pytest']}});
  const c = deck([done, check('d')]);
  const fold = c.host.querySelector('.doc-steps');
  assert.ok(fold, 'the steps are one click away');
  assert.equal(fold.querySelector('summary').textContent, 'What the helper did: 2 steps, each with its evidence');
});
test('R2 A: the list is called by o.listTitle and a Review row says why it waits and its ticket', () => {
  const ask = {...draft('a'), lane: 'holds_up', laneName: 'Holds up work now', ticket: 'DEM-4'};
  const pic = {...check('b'), lane: 'look', laneName: 'Look at the result', ticket: 'DEM-7', kindLabel: 'Pictures', files: [{label: 'a.png', type: 'img', src: 'a'}, {label: 'b.png', type: 'img', src: 'b'}]};
  const {d} = deck([ask, pic], {listTitle: 'Needs you'});
  const list = new N('div'); d.drawList(list);
  assert.equal(list.querySelector('.review-list-title').textContent, 'Needs you');
  assert.deepEqual(list.querySelectorAll('.review-row-sub').map(x => x.textContent), ['A helper waits for this · DEM-4', '2 pictures · DEM-7']);
});
test('ORCH-2521: a finished-work row without pictures says it is ready for your check, never the kind name Test results', () => {
  const res = {...check('t'), lane: 'look', laneName: 'Look at the result', ticket: 'DEM-8', kindLabel: 'Test results'};
  const doc = {...draft('u'), lane: 'look', laneName: 'Look at the result', ticket: 'DEM-9', kindLabel: 'Document'};
  const {d} = deck([res, doc]);
  const list = new N('div'); d.drawList(list);
  assert.deepEqual(list.querySelectorAll('.review-row-sub').map(x => x.textContent), ['Ready for your check · DEM-8', 'Document · DEM-9']);
});
// O-06 (owner, 28 Nov): the Review page's deck has no Compare at all
test('O-06: a deck with compare:false has no Compare button, no ticks and no pair, in the list beside it and in the phone list', () => {
  const {d, host} = deck([draft('a'), draft('b'), choice], {compare: false, picking: true, ticked: ['a', 'b']});
  assert.deepEqual([d.picking, d.ticked.length, d.comparing], [false, 0, false], 'ticks handed in are dropped');
  d.setPicking(true); d.tick('a'); d.tick('b'); d.compare(['a', 'b']);
  assert.deepEqual([d.picking, d.ticked.length, d.comparing], [false, 0, false], 'nothing turns Compare on');
  const list = new N('div'); d.drawList(list);
  assert.equal(list.querySelectorAll('.review-row').length, 3, 'the rows stay');
  assert.equal(list.querySelector('.review-list-compare'), null); assert.equal(list.querySelectorAll('.review-tick-box').length, 0);
  host.querySelector('.swipe-jump-all').click();
  const ov = host.querySelector('.swipe-overview');
  assert.equal(ov.querySelector('.review-list-compare'), null, 'the phone list has no Compare'); assert.equal(ov.querySelectorAll('.review-tick-box').length, 0);
  assert.equal(ov.querySelectorAll('.review-row').length, 3);
});

// ORCH-3205: a card whose pictures did not all reach the phone says so in its quiet meta line
test('ORCH-3205: the meta line says how many pictures are not on the phone, and nothing when all went', () => {
  const meta = it => { const {host} = deck([it]); return host.querySelectorAll('.swipe-card').find(c => !c.className.includes('under')).querySelector('.swipe-meta'); };
  assert.equal(meta(check('a', {ticket:'PER-56', phoneMissing:3})).querySelector('.swipe-phone-missing').textContent, "3 pictures didn't reach your phone");
  assert.equal(meta(check('b', {ticket:'PER-56', phoneMissing:1})).querySelector('.swipe-phone-missing').textContent, "1 picture didn't reach your phone");
  assert.equal(meta(check('c', {ticket:'PER-56'})).querySelectorAll('.swipe-phone-missing').length, 0);
});
test('ORCH-3597: two cards the Reviewer marked ready give two different rows, and each card names its ticket', () => {
  const ready = 'Ready for you to accept: Close it if it looks right, or press Keep working.';
  const a = {...check('r1'), title: ready, reviewerAsk: true, ticket: 'MA-1', ticketTitle: 'Plakat Herbstkampagne gestalten', lane: 'look', laneName: 'Look at the result'};
  const b = {...check('r2'), title: ready, reviewerAsk: true, ticket: 'MA-3', ticketTitle: 'Flyer Messe', lane: 'look', laneName: 'Look at the result'};
  const {d, host} = deck([a, b], {listTitle: 'Needs you'});
  const list = new N('div'); d.drawList(list);
  assert.deepEqual(list.querySelectorAll('.review-row-title').map(x => x.textContent), ['Plakat Herbstkampagne gestalten', 'Flyer Messe']);
  assert.deepEqual(list.querySelectorAll('.review-row-sub').map(x => x.textContent), ['Ready for you to accept · MA-1', 'Ready for you to accept · MA-3']);
  const card = host.querySelectorAll('.swipe-card').find(c => !c.className.includes('under'));
  assert.equal(card.querySelector('.swipe-head').children.find(x => x.tag === 'h3').textContent, ready, "the Reviewer's words stay the title");
  assert.equal(card.querySelector('.swipe-ticket').textContent, 'Plakat Herbstkampagne gestalten', 'the ticket name beside them');
  assert.match(card.querySelector('.swipe-meta').textContent, /MA-1/, 'and its key');
  // ORCH-4902: a result card titled by what changed names its ticket in its row too ("Fixed, tests pass." told nothing apart)
  const c = {...check('r3'), title: 'The banner is drawn.', ticket: 'MA-4', ticketTitle: 'Banner'};
  const one = deck([c, draft('r4')]);
  const l2 = new N('div'); one.d.drawList(l2);
  assert.equal(l2.querySelectorAll('.review-row-title')[0].textContent, 'Banner');
  assert.equal(l2.querySelectorAll('.review-row')[0].title, 'Banner: The banner is drawn.', 'its own words on hover');
  assert.equal(one.host.querySelector('.swipe-ticket').textContent, 'Banner');
});

// ORCH-4902 (owner picked A, 22 Dec): finished results in one list, closed with one click
const results = n => ({id: 'core:results', kind: 'results', kindLabel: 'Results', icon: 'check', ticket: n + ' tickets', title: n + ' results are ready to close', listTitle: n + ' results ready to close',
  why: 'For each one, everything you asked for is done and tested.', okLabel: 'Close all ' + n, noLabel: 'One by one', suggest: 'ok', left: {tone: 'ok', title: 'All steps are done on all ' + n}, then: 'They are done.', noThen: 'Opens that one.',
  rows: Array.from({length: n}, (_, i) => ({id: 'r' + i, ticket: 'PIL-' + i, ticketTitle: 'Ticket ' + i, title: 'Fixed, tests pass.', got: i + ' passed'}))});
test('ORCH-4902: the list card has a row per ticket, no Comment, and Close all answers it once with Undo', async () => {
  const undone = [], {d, host, decided, noBtn, talkBtn, okBtn, undoBtn, note} = deck([results(3), draft('z')], {decisionFirst: true, onUndo: it => undone.push(it.id)});
  assert.deepEqual(host.querySelectorAll('.swipe-part-asked').map(x => x.textContent), ['PIL-0 Ticket 0', 'PIL-1 Ticket 1', 'PIL-2 Ticket 2']);
  assert.equal(host.querySelectorAll('.swipe-part-got')[1].textContent, 'You got: 1 passed');
  assert.equal(talkBtn.hidden, true, 'a comment belongs to one result');
  assert.match(okBtn.textContent, /Close all 3/); assert.match(noBtn.textContent, /One by one/);
  assert.equal(okBtn.classList.contains('suggested'), true);
  okBtn.click(); await wait(180);
  assert.deepEqual(decided.map(x => [x.id, x.v]), [['core:results', 'ok']]);
  assert.equal(note.textContent, 'Closed 3 tickets');
  undoBtn.click();
  assert.deepEqual(undone, ['core:results']); assert.equal(Object.keys(d.answers).length, 0);
});
test('ORCH-4902: Look opens that row, One by one opens them all; neither answers anything', () => {
  const looked = [], {host, decided, noBtn} = deck([results(2), draft('z')], {onLook: (it, row) => looked.push(row ? row.id : 'all')});
  host.querySelectorAll('.btn').filter(b => b.dataset.look)[1].click();
  noBtn.click();
  assert.deepEqual(looked, ['r1', 'all']); assert.equal(decided.length, 0);
});

test('ORCH-4902: the deck\'s place counts cards for the arrows and tickets for the words', () => {
  const {d} = deck([draft('a'), results(3), draft('z')]), at = () => { const p = d.place; return [p.at, p.n, p.from, p.all]; };
  assert.deepEqual(at(), [0, 3, 1, 5]);
  d.step(1); assert.deepEqual(at(), [1, 3, 2, 5]);
  d.step(1); assert.deepEqual(at(), [2, 3, 5, 5]);
});

// ORCH-3775 (UX audit 10 Dec r2): the finish card counts each answer by what it was, never "approved" (L2); a question
// you answered counts as answered; a line with 0 is not shown
const tallyLines = host => host.querySelector('.tally').children.map(s => s.textContent);
test('ORCH-3775: one plain question answered: the finish card says 1 answered and nothing else', async () => {
  const {host} = deck([supplier()]);
  tap(host, 'Thursday'); await wait(160);
  assert.ok(host.querySelector('.swipe-done'), 'the finish card shows');
  assert.deepEqual(tallyLines(host), ['1 answered']);
  assert.doesNotMatch(host.querySelector('.swipe-done').textContent, /approv|\b0 /i);
});
test('ORCH-3775: results count in plain words (no yes-word), one line per kind of answer, no zero lines', async () => {
  const {host, okBtn, noBtn} = deck([draft('a'), draft('b'), draft('c')]);
  okBtn.click(); await wait(160);
  host.querySelector('.swipe-act.ok').click(); await wait(160);
  host.querySelector('.swipe-act.no').click(); await wait(160);
  assert.deepEqual(tallyLines(host), ['2 look good', '1 not done']);
  assert.doesNotMatch(host.querySelector('.swipe-done').textContent, /approv/i);
  assert.ok(noBtn);
});
test('ORCH-5634: a result closed with Close it counts as closed, never as "looks good"; a draft keeps its word', async () => {
  const {host, okBtn} = deck([check('a'), draft('b')]);
  okBtn.click(); await wait(160);
  host.querySelector('.swipe-act.ok').click(); await wait(160);
  assert.deepEqual(tallyLines(host), ['1 looks good', '1 closed']);
});
test('ORCH-3775: the finish card words of widgets.js hold no yes-word', () => {
  const src = readFileSync(new URL('../static/widgets.js', import.meta.url), 'utf8');
  const start = src.indexOf(' const TALLY='), end = src.indexOf(' /* drag */', start);
  assert.ok(start > 0 && end > start);
  assert.doesNotMatch(src.slice(start, end), /approv/i);
});

// ORCH-4241 (owner picked draft 3 of ORCH-4233): looking never picks; one big view per thing; spots only on pictures
const plan = {type: 'doc', heading: 'files-plan-2026-12-15.md', paras: ['# Plan', 'What changes']};
const rows = (extra = {}) => ({id: 'r', kind: 'choice', kindLabel: 'Choose', title: 'OK to add the name?', then: 'I add it.', preview: {type: 'options', file: plan, options: [
  {id: 'A', title: 'Yes, with the add-on', suggested: true, why: 'the plan asked for a limit', preview: {type: 'doc', heading: 'steps.md', paras: ['1. Build']}},
  {id: 'B', title: 'Yes, log only', text: 'No change to Caddy.'}, {id: 'C', title: 'Not now'}]}, ...extra});
test('ORCH-4241: a choice with words is rows: a tap picks (radio), a file is its own Open row that never picks', () => {
  const {d, host, okBtn} = deck([rows(), draft('x')]);
  const opts = host.querySelector('.swipe-opts');
  assert.ok(opts.classList.contains('rows'), 'words: rows, no columns');
  assert.equal(host.querySelectorAll('.opt-radio').length, 3, 'a round pick button on each row');
  const q = host.querySelector('.swipe-qfile');
  assert.ok(q, 'the question file sits once above the options');
  assert.equal(q.querySelector('.swipe-filerow-open').textContent, 'Open');
  assert.equal(host.querySelectorAll('.opt-file').length, 1, 'only A has its own file');
  assert.equal(host.querySelector('.swipe-expand'), null, 'no Make bigger on rows');
  host.querySelector('.opt-file').querySelector('.swipe-filerow-open').click();
  assert.ok(host.querySelector('.swipe-chooser'), 'Open opens the big view');
  assert.equal(host.querySelector('.swipe-chooser').querySelector('strong').textContent, 'A · Yes, with the add-on');
  assert.equal(okBtn.querySelector('.act-word').textContent, 'Pick one', 'opening a file never picks');
  d.pick('B');
  assert.equal(okBtn.querySelector('.act-word').textContent, 'Use B');
  assert.ok(host.querySelector('.opt-why').textContent.startsWith('Suggested because the plan'), 'Suggested shows its reason');
});
test('ORCH-4241: the big view of a choice: tabs (file, options with files), Pick X and Use X in its foot, no Mark a spot on words', () => {
  const {host, decided} = deck([rows(), draft('x')]);
  host.querySelector('.swipe-qfile').querySelector('.swipe-filerow-open').click();
  const v = host.querySelector('.swipe-chooser');
  assert.deepEqual(v.querySelector('.swipe-chooser-tabs').querySelectorAll('button').map(b => b.textContent), ['The plan', 'A']);
  assert.equal(v.querySelector('.swipe-chooser-this').hidden, true, 'the plan is no option: no Pick button');
  assert.ok(!v.textContent.includes('Mark a spot'), 'no mode button');
  assert.equal(v.querySelector('.swipe-viewer-body').classList.contains('pinning'), false, 'a text file takes no spot');
  v.chooser.move(1);
  const pk = v.querySelector('.swipe-chooser-this');
  assert.equal(pk.hidden, false); assert.equal(pk.textContent, 'Pick A');
  assert.equal(v.chooser.pickKey('c'), true, 'the key C picks C');
  assert.equal(v.querySelector('.swipe-chooser-use').textContent, 'Use C');
  v.querySelector('.swipe-chooser-use').click();
  return wait(150).then(() => assert.equal(JSON.stringify(decided[0]), JSON.stringify({id: 'r', v: 'ok', note: {picked: 'C'}})));
});
// ORCH-4892 (owner picked B): an option may be any length; the button and the Picked line never repeat a long one
const LONG_PICK = 'Pay the deposit of 200 francs now from the team budget and settle the rest on the day with the company card';
const longCard = (options = [{id: LONG_PICK, title: LONG_PICK}, {id: 'Cancel it', title: 'Cancel it'}]) => ({id: 'l', kind: 'choice', kindLabel: 'Question', title: 'Who pays the deposit?', preview: {type: 'options', options}});
test('ORCH-4892: a long picked option: the button says Use this answer, the Picked line stays short, the row and the answer keep the whole text', () => {
  const {d, host, okBtn, decided} = deck([longCard(), draft('x')]);
  const word = () => okBtn.querySelector('.act-word').textContent, said = () => host.querySelectorAll('.sr-only').find(n => n.attrs['aria-live']).textContent;
  d.pick(LONG_PICK);
  assert.equal(word(), 'Use this answer'); assert.equal(said(), 'Picked this answer');
  assert.equal(host.querySelector('.opt-title').textContent, LONG_PICK, 'the option itself is shown whole');
  d.pick('Cancel it');
  assert.equal(word(), 'Use Cancel it', 'a short option is still named'); assert.equal(said(), 'Picked Cancel it');
  d.pick(LONG_PICK); okBtn.click();
  return wait(300).then(() => assert.equal(decided[0].note.picked, LONG_PICK, 'the saved answer is the whole text'));
});
test('ORCH-4892: the longest option still named has 24 characters', () => {
  const at = 'x'.repeat(24), over = 'x'.repeat(25), {d, okBtn} = deck([longCard([{id: at, title: at}, {id: over, title: over}]), draft('x')]);
  d.pick(at); assert.equal(okBtn.querySelector('.act-word').textContent, 'Use ' + at);
  d.pick(over); assert.equal(okBtn.querySelector('.act-word').textContent, 'Use this answer');
});
test('ORCH-4892: the Comment sheet: Use this answer with these changes, the answer keeps the whole text', async () => {
  const {d, host, decided} = deck([longCard(), draft('x')]);
  d.openComment();
  const sheet = host.querySelector('.swipe-sheet'), btns = () => sheet.querySelectorAll('button'), ta = sheet.querySelector('textarea');
  btns().find(b => b.dataset.v === LONG_PICK).click();
  const use = btns().find(b => b.textContent === 'Use this answer with these changes');
  assert.ok(use, 'the button does not repeat the option');
  assert.ok(sheet.textContent.includes('“Use this answer” builds it with your changes.'));
  ta.value = 'By card'; ta.listeners.input.forEach(f => f());
  use.click(); await wait(260);
  assert.equal(decided[0].note.picked, LONG_PICK);
});
test('ORCH-4892: the big view and Compare do not repeat a long option on their buttons either', () => {
  const pv = {type: 'doc', heading: 'Plan', paras: ['x']}, it = longCard([{id: LONG_PICK, title: LONG_PICK, preview: pv}, {id: 'B', title: 'Cancel it', preview: pv}]);
  const one = deck([it, draft('x')]);
  one.host.querySelector('.opt-file').querySelector('.swipe-filerow-open').click();
  const v = one.host.querySelector('.swipe-chooser');
  assert.equal(v.querySelector('.swipe-chooser-this').textContent, 'Pick this answer');
  v.querySelector('.swipe-chooser-this').click();
  assert.equal(v.querySelector('.swipe-chooser-use').textContent, 'Use this answer');
  const two = deck([it, check('b')]);
  two.d.compare(['l\n' + LONG_PICK, 'l\nB']);
  assert.deepEqual(two.host.querySelectorAll('.swipe-pair-acts').map(b => b.textContent), ['Use this answer', 'Use B']);
});
test('ORCH-4241: columns only when every option has a picture; a picture takes a comment on a spot by a tap, zoom stays', () => {
  const pics = {id: 'p', kind: 'choice', kindLabel: 'Choose', title: 'Which draft?', preview: {type: 'options', options: [
    {id: 'A', title: 'One', preview: {type: 'img', src: '/a.png'}}, {id: 'B', title: 'Two', preview: {type: 'img', src: '/b.png'}}]}};
  const {d, host} = deck([pics, draft('x')]);
  assert.ok(!host.querySelector('.swipe-opts').classList.contains('rows'), 'pictures: columns');
  const mixed = deck([choice, draft('x')]);
  assert.ok(mixed.host.querySelector('.swipe-opts').classList.contains('rows'), 'C has no picture: rows');
  const v = d.openChooser('opt:B');
  assert.equal(v.el.querySelector('.swipe-viewer-body').classList.contains('pinning'), true, 'a picture takes a spot');
  assert.ok(v.el.querySelectorAll('button').some(b => b.attrs['aria-label'] === 'Zoom in'), 'zoom stays');
  const pop = v.askPin(10, 20);
  pop.querySelector('input').value = 'Bigger';
  pop.querySelectorAll('button').find(b => b.textContent === 'Add').click();
  assert.equal(JSON.stringify(d.pins.p.map(x => [x.on, x.text])), JSON.stringify([['option B', 'Bigger']]));
});
test('ORCH-4241: a check shows one row per Done-when part; a part with no proof says so', () => {
  const c = check('a', {parts: [{asked: 'the switch shows', got: 'PR #5', state: 'ok', proof: [{text: 'Pull request #5', tone: 'info'}]}, {asked: 'pytest passes', got: '', state: 'missing', proof: []}], checkSuggest: 'no'});
  const {host, noBtn} = deck([c, check('b')]);
  const rows_ = host.querySelectorAll('.swipe-part');
  assert.equal(rows_.length, 2);
  assert.ok(rows_[0].textContent.includes('You asked for: the switch shows'));
  assert.ok(rows_[1].textContent.includes('You got: nothing recorded yet.'));
  assert.ok(host.querySelector('.swipe-why').textContent.startsWith('1 of 2 parts have evidence'));
  assert.ok(noBtn.classList.contains('suggested'), 'a missing part: Keep working is the filled one');
});
test('ORCH-4241: a merge shows its checks and version as chips and the change as one Open row; a plan its points and Open', () => {
  const m = {id: 'm', kind: 'link', kindLabel: 'Merge', title: 'Merge the CI fix?', okLabel: 'Merge', open: 'https://github.com/o/r/pull/9',
    preview: {type: 'doc', heading: 'What goes out · 1 change', status: {tone: 'done', text: 'All 25 checks passed · checked 11:47'}, foot: 'Exact version: 76ac335', rows: [{title: 'CI fix', n: 9}]}};
  const {host} = deck([m, draft('x')]);
  assert.ok(host.querySelector('.swipe-merge').textContent.includes('All 25 checks passed · checked 11:47'));
  assert.ok(host.querySelector('.swipe-merge').textContent.includes('Version 76ac335'));
  const row = host.querySelector('.swipe-merge').querySelector('.swipe-filerow');
  assert.equal(row.querySelector('.swipe-filerow-open').href, 'https://github.com/o/r/pull/9');
  const p = {id: 'pl', kind: 'plan', kindLabel: 'Plan', title: 'Add two charts?', why: 'History only started today.', preview: {type: 'doc', heading: 'monitor-plan.md', md: true, paras: ['# Plan', '- How busy, 24 h\n- Disk free, 30 days\n- What Monitor did\n- No new look\n- Fifth']}};
  const b = deck([p, draft('x')]);
  assert.deepEqual(b.host.querySelector('.swipe-points').querySelectorAll('li').map(li => li.textContent), ['How busy, 24 h', 'Disk free, 30 days', 'What Monitor did', 'No new look']);
  b.host.querySelector('.swipe-plan').querySelector('.swipe-filerow-open').click();
  assert.ok(b.host.querySelector('.swipe-viewer.words'), 'the whole plan reads big, no spot');
});

// ORCH-4905 (owner picked A, 22 Dec): one row above the card on a phone; the tabs, Auto Review and the list in its sheet
function phoneBar(items, o = {}, extra = {}) {
  N.prototype.showModal = function () { this.open = true; };
  N.prototype.close = function () { this.open = false; (this.listeners.close || []).splice(0).forEach(f => f()); };
  N.prototype.contains = function (x) { for (let n = x; n; n = n.parent) if (n === this) return true; return false; };
  doc.body.replaceChildren();
  const window = {UI: {toast() {}, statusIcon: () => new N('span')}};
  for (const f of ['widgets.js', 'review.js']) vm.runInNewContext(readFileSync(new URL('../static/' + f, import.meta.url), 'utf8'), {window, document: doc, setTimeout, clearTimeout, performance, console, Promise});
  const UI = window.UI, slot = new N('div'), nav = new N('nav'), tab = new N('button'), at = {view: 'deck', group: ''};
  tab.append('Answered'); nav.append(tab);
  let bar = null;
  const d = items ? UI.swipeDeck(new N('section'), items, {mode: 'desk', voice: false, compare: false, onChange: () => bar?.sync(), ...o}) : null;
  bar = UI.reviewBar(slot, {nav, deck: () => d, view: () => at.view, group: () => at.group, toDeck: () => { at.view = 'deck'; }, ...extra});
  const [list, undo, prev, next] = slot.querySelector('.review-bar').children;
  return {d, bar, slot, nav, tab, at, list, undo, prev, next, says: () => list.querySelector('.meta').textContent, sheet: () => doc.body.querySelector('.sheet-phone'),
    tap: n => { const body = n.closest('.review-bar-sheet'); n.click(); (body.listeners.click || []).forEach(f => f({target: n})); }};
}
test('phone row: says where you are in every state, and its number counts what the page lists beside the cards', () => {
  const p = phoneBar([check('a'), check('b'), check('c')], {}, {extra: () => 1});
  assert.equal(p.says(), '1 of 4 need you'); assert.equal(p.prev.disabled, true);
  p.next.click(); assert.equal(p.d.index, 1); assert.equal(p.says(), '2 of 4 need you');
  p.at.group = 'Quick look'; p.bar.sync(); assert.equal(p.says(), '2 of 3 in Quick look');
  p.at.view = 'answered'; p.bar.sync(); assert.equal(p.says(), 'Answered'); assert.equal(p.next.hidden, true);
  assert.equal(phoneBar([check('a')]).says(), '1 needs you');
  assert.equal(phoneBar(null, {}, {extra: () => 2}).says(), '2 need you');
  assert.equal(phoneBar(null).says(), 'Nothing waits');
  assert.equal(phoneBar(null, {}, {loading: () => true}).says(), '', 'nothing is said before the cards are read');
});
test('phone row: Undo stands in it only while it works', async () => {
  let can = true;
  const p = phoneBar([check('a'), check('b'), check('c')], {canUndo: () => can});
  assert.equal(p.undo.hidden, true);
  p.d.fly('ok'); await wait(400);
  assert.equal(p.undo.hidden, false); assert.equal(p.says(), '1 of 2', 'beside Undo and the arrows the number alone');
  p.undo.click(); assert.equal(p.undo.hidden, true); assert.equal(p.says(), '1 of 3 need you');
  p.d.fly('ok'); await wait(400); can = false; p.bar.sync(); assert.equal(p.undo.hidden, true);
});
test('phone row: the sheet holds the tabs, the page\'s button and the list; a pick closes it and the tabs go back', () => {
  const p = phoneBar([check('a'), check('b')], {}, {text: () => '2 things need you.', menu: () => { const n = new N('details'); n.append('Auto Review: Off'); return n; }});
  p.list.click();
  assert.match(p.sheet().textContent, /2 things need you\..*Answered.*Auto Review: Off.*Spring catalogue b/);
  p.at.view = 'answered';
  p.tap(p.sheet().querySelectorAll('.review-row')[1]);
  assert.equal(p.sheet(), null); assert.equal(p.d.index, 1); assert.equal(p.at.view, 'deck', 'a row always shows its card');
  assert.equal(p.nav.parent.classList.contains('wide-only'), true);
  p.list.click(); p.tap(p.tab); assert.equal(p.sheet(), null);
});

// ---- ORCH-5197: one card for a ticket's same-worded questions ----
const jq = n => ({id: 'q' + n, kind: 'choice', kindLabel: 'Question', ticket: 'PIL-7', title: 'Release ' + n + '?', preview: {type: 'options', options: [{id: 'Wait', title: 'Wait'}, {id: 'Go', title: 'Go'}]}});
const joint = () => ({...jq(1), id: 'joint:x', title: 'Release 3 pull requests?', joint: [jq(1), jq(2), jq(3)], jointRows: [{name: 'Pull request #1', text: 'Low'}, {name: 'Pull request #2', text: 'High'}, {name: '', text: 'Asked today'}]});

test('ORCH-5197: a joint card shows a row each with Answer alone, says one answer is for all, and counts as its questions', () => {
  const alone = [], {d, host, decided, okBtn} = deck([joint(), jq(9)], {onAlone: m => alone.push(m.id)});
  const rows = host.querySelectorAll('.swipe-joint-row').map(r => r.querySelector('.swipe-joint-text').textContent);
  assert.deepEqual(rows, ['Pull request #1 Low', 'Pull request #2 High', 'Asked today']);
  assert.match(host.querySelector('.swipe-bar-then').textContent, /^One answer for all 3, or answer one alone above\.$/);
  assert.deepEqual({...d.place}, {at: 0, n: 2, from: 1, all: 4});
  host.querySelectorAll('.swipe-alone')[1].click(); assert.deepEqual(alone, ['q2']);
  okBtn.click(); assert.equal(decided.length, 0, 'pick first');
  d.step(1); assert.deepEqual({...d.place}, {at: 1, n: 2, from: 4, all: 4});
});

test('ORCH-5197: a question opened alone has the way back to all; without partners there is none', () => {
  const back = [], {host} = deck([{...jq(2), jointAll: 3}], {onTogether: it => back.push(it.id)}), b = host.querySelector('.swipe-together');
  assert.equal(b.textContent, 'Answer all 3 together'); b.click(); assert.deepEqual(back, ['q2']);
  assert.equal(deck([jq(2)], {onTogether() {}}).host.querySelector('.swipe-together'), null);
});

// ORCH-5463: the typed words leave with the answer, so the page can put them back when the save fails
test('ORCH-5463: Send back hands the typed words out with the answer; a deck built with them shows them again', async () => {
  const {host, decided, talkBtn} = deck([draft('a'), draft('b')]);
  const sheet = comment(host, talkBtn), ta = sheet.querySelector('textarea');
  ta.value = 'Shorter, and move the price up'; ta.listeners.input.forEach(f => f());
  sheet.querySelectorAll('button').find(b => b.textContent === 'Send back for changes').click(); await wait(260);
  assert.equal(decided[0].note.draft.text, 'Shorter, and move the price up', 'the words go with the answer');
  // the save failed: the page builds a new deck with the kept words
  const again = deck([draft('a'), draft('b')], {drafts: {a: decided[0].note.draft}});
  assert.equal(again.d.drafts.a.text, 'Shorter, and move the price up');
  const box = comment(again.host, again.talkBtn);
  assert.equal(box.querySelector('textarea').value, 'Shorter, and move the price up', 'the comment box holds the words');
  assert.equal(box.querySelectorAll('button').find(b => b.textContent === 'Send back for changes').disabled, false, 'ready to send again');
});
test('ORCH-5463: Undo after Send back puts the typed words back in the comment box', async () => {
  const {host, talkBtn, undoBtn} = deck([draft('a'), draft('b')]);
  const sheet = comment(host, talkBtn), ta = sheet.querySelector('textarea');
  ta.value = 'Shorter'; ta.listeners.input.forEach(f => f());
  sheet.querySelectorAll('button').find(b => b.textContent === 'Send back for changes').click(); await wait(260);
  undoBtn.click();
  assert.equal(comment(host, host.querySelector('.swipe-act.talk')).querySelector('textarea').value, 'Shorter');
});

// ORCH-5833: a card that came from another computer says so on the card, with and without the decision first.
test('a card from another computer says so; one asked here does not', () => {
  for (const o of [{}, {decisionFirst: true}]) {
    const line = {arrived: 'This card came from another computer. It was not asked on this one.'};
    const {host} = deck([asked(line)], o);
    assert.equal(words(host.querySelector('.swipe-arrived')), line.arrived);
    assert.equal(deck([asked()], o).host.querySelector('.swipe-arrived'), null);
  }
});
