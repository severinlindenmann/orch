'use strict';
// ORCH-6911: Stop stands in place of Send while the helper writes (kit UI.composer onStop + writing), in every chat.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const KIT = path.join(__dirname, '../../../workspace/src/orch_ui/static/composer.js');
const {liveEndWriting} = require(path.join(WEB, 'pages/live-end.js'));

// the kit's composer on just enough of a page: one element per selector it asks for
function box(options) {
  const el = () => ({hidden:false, disabled:false, value:'', textContent:'', innerHTML:'', dataset:{}, style:{}, files:[], append(){}, replaceChildren(){}, setAttribute(){}, focus() { el.focused = this; },
    classList:{add(){}, toggle(){}}, addEventListener(type, fn) { this['on_' + type] = fn; }});
  const parts = {}, root = Object.assign(el(), {id:'b', toggleAttribute(){}, querySelector(sel) {
    if (sel === '[data-composer-stop]' && !this.innerHTML.includes('data-composer-stop')) return null;
    if (['[data-voice-slot]', '[data-interrupt]', '[data-attach]', '.composer-hint'].includes(sel)) return null;
    return parts[sel] ||= el();
  }});
  const document = {activeElement:null, createElement:el, addEventListener(){}}, timers = [];
  const c = vm.createContext({window:{UI:{pastedFiles:() => []}, icon:() => ''}, document, sessionStorage:{getItem:() => '', setItem(){}, removeItem(){}}, setTimeout:fn => timers.push(fn), clearTimeout(){}, parseFloat, getComputedStyle:() => ({})});
  c.UI = c.window.UI;
  vm.runInContext(fs.readFileSync(KIT, 'utf8'), c);
  const made = c.UI.composer(root, {layout:'box', hint:'Enter to send', enterSends:true, attach:false, optimistic:true, ...options});
  return {made, timers, stop:parts['[data-composer-stop]'], send:parts['[type=submit]'], field:parts.textarea, form:parts.form, error:parts['[role=alert]'], keys:() => parts['.composer-keys']};
}

test('Stop takes the place of Send and its hint in an empty box, and leaves typed words alone', async () => {
  let stops = 0;
  const b = box({onStop:async () => { stops++; return {ok:true}; }, onSend:async () => ({ok:true})});
  b.made.writing(true);
  assert.deepEqual([b.stop.hidden, b.send.hidden, b.keys().hidden], [false, true, true]);
  b.field.value = 'Zweite';
  assert.match(b.stop.innerHTML, /<span>Stop<\/span>/);
  const pressed = b.stop.onclick({detail:1});
  assert.equal(b.stop.disabled, true);
  assert.match(b.stop.innerHTML, /Stopping/);
  b.stop.onclick({detail:1});
  await pressed;
  assert.equal(stops, 1, 'one press, one stop');
  b.made.writing(false);
  assert.deepEqual([b.stop.hidden, b.send.hidden, b.keys().hidden, b.field.value], [true, false, false, 'Zweite']);
});

test('typed words can always be sent with the button: Send comes back beside Stop, and goes when the box is empty', async () => {
  const sent = [], b = box({onStop:async () => ({ok:true}), onSend:async m => { sent.push(m.text); return {ok:true}; }});
  b.made.writing(true);
  const type = v => { b.field.value = v; b.field.oninput(); };
  type('Use the short intro.');
  assert.deepEqual([b.stop.hidden, b.send.hidden], [false, false]);
  type('  ');
  assert.equal(b.send.hidden, true, 'nothing to send');
  type('Use the short intro.');
  b.form.onsubmit({preventDefault(){}});
  assert.deepEqual(sent, ['Use the short intro.']);
  assert.deepEqual([b.stop.hidden, b.send.hidden], [false, true], 'the box is empty again');
  const kept = box({onStop:async () => ({ok:true}), draft:'Kept words'});
  kept.made.writing(true);
  assert.equal(kept.send.hidden, false, 'words that were there before it began to write');
});

test('a stop that did not work says why and can be pressed again; so can one the helper did not follow', async () => {
  const b = box({onStop:async () => ({ok:false, text:'Nothing is running.'})});
  b.made.writing(true);
  await b.stop.onclick({detail:1});
  assert.equal(b.error.textContent, 'Nothing is running.');
  assert.equal(b.stop.disabled, false);
  const slow = box({onStop:async () => ({ok:true})});
  slow.made.writing(true);
  await slow.stop.onclick({detail:1});
  assert.equal(slow.stop.disabled, true);
  slow.timers.at(-1)();
  assert.equal(slow.stop.disabled, false, 'still writing: Stop is back');
});

test('Enter still sends while Stop shows; the second click of a double click on Send stops nothing', async () => {
  let stops = 0; const sent = [];
  const b = box({onStop:async () => { stops++; return {ok:true}; }, onSend:async m => { sent.push(m.text); return {ok:true}; }});
  b.made.writing(true);
  await b.stop.onclick({detail:2});
  assert.equal(stops, 0);
  b.field.value = 'Zweite';
  b.field.on_keydown({key:'Enter', preventDefault(){}});
  assert.deepEqual(sent, ['Zweite']);
});

test('a box without a helper has no Stop: a group, another workspace, a shared chat', () => {
  const b = box({});
  b.made.writing(true);
  assert.equal(b.stop, undefined);
  assert.equal(b.send.hidden, false);
});

test('the box shows Stop only while a helper really works', () => {
  const s = (status, more = {}) => ({id:'t_abcdef', kind:'', status, lines:[], ...more});
  assert.equal(liveEndWriting(s('working')), true);
  for (const status of ['idle', 'needs-you', 'in-line', 'closed']) assert.equal(liveEndWriting(s(status)), false, status);
  assert.equal(liveEndWriting(s('working', {kind:'terminal'})), false);
  assert.equal(liveEndWriting(s('working', {lines:['Please log in']})), false);
  assert.equal(liveEndWriting(s('working'), {claim:{hand:true}}), false, 'a claim made by hand');
  assert.equal(liveEndWriting(null), false);
});
