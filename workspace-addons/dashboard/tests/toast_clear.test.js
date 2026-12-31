'use strict';
// ORCH-1359: a toast never covers what a page marks [data-toast-clear] near the bottom of the screen (the Focus bar,
// a layer's message box). UI.toastPlace in the kit (workspace/src/orch_ui/static/components.js) moves it up.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const KIT = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/components.js'), 'utf8');
const VH = 800;
const rect = (top, height, width = 1000) => ({top, bottom:top + height, left:0, right:width, width, height});

// host: the toast stack (bottom 24 px by its CSS, 50 px high unless a page rule moved it up); marks: rects of the
// [data-toast-clear] elements.
function place(marks, {hostTop = VH - 24 - 50, inDialog = false, error = false, room = null, wide = null} = {}) {
  const vars = {};
  const body = {dataset:{}, style:{setProperty:(k, v) => { vars[k] = v; }, removeProperty:k => { delete vars[k]; }}};
  const host = {firstChild:{}, parentElement:inDialog ? {} : body, style:{bottom:''}, toggleAttribute(name, on) { this[name] = on; },
    querySelector:s => (s === '.ui-toast.error' && error ? {} : null),
    getBoundingClientRect() { const b = parseFloat(this.style.bottom); return b ? rect(VH - b - 50, 50, 400) : rect(hostTop, 50, 400); }};
  const els = marks.map(r => ({dataset:{toastClear:r.box ? 'box' : ''}, getBoundingClientRect:() => r}));
  const document = {body, documentElement:{clientHeight:VH, clientWidth:1000}, addEventListener() {},
    querySelector:s => s === '#ui-toasts' ? host : null,
    querySelectorAll:s => s === '[data-toast-clear]' ? els : []};
  const c = {window:{}, document, navigator:{}, setTimeout, clearTimeout, innerHeight:VH};
  vm.createContext(c); vm.runInContext(KIT, c);
  c.window.UI.toastPlace();
  if (wide) Object.assign(wide, {left:host.style.left, right:host.style.right, fit:host['data-fit']});
  if (room) Object.assign(room, {at:body.dataset.toastRoom || null, px:vars['--toast-room'] || null});
  return host.style.bottom;
}

test('the toast moves up above the Focus bar at the bottom', () => {
  assert.equal(place([rect(VH - 44, 44)]), 44 + 8 + 'px');
});

test('with the bottom panel open it sits just above the message box, over the panel, never over the page (ORCH-1616)', () => {
  assert.equal(place([rect(VH - 44, 44), rect(VH - 44 - 360, 360), rect(VH - 44 - 90, 80)]), 44 + 90 + 8 + 'px');
  assert.equal(place([rect(VH - 44, 44), rect(VH - 44 - 150, 150)]), 44 + 150 + 8 + 'px', 'a small panel is still cleared');
  const beside = {top:VH - 44 - 90, bottom:VH - 44 - 10, left:500, right:900, width:400, height:80};  // the message box, not under the toast
  assert.equal(place([rect(VH - 44, 44), beside]), 44 + 8 + 'px', 'a message box beside the toast is not cleared');
});

test('a full-height panel is left out: the toast goes just above the message box', () => {
  // full screen: the bar at the top, the panel fills the screen, the message box at the bottom
  assert.equal(place([rect(0, 44), rect(44, VH - 44), rect(VH - 110, 100)]), 110 + 8 + 'px');
});

test('nothing near the bottom, a toast at the top or in a dialog: it stays where its CSS puts it', () => {
  assert.equal(place([]), '');
  assert.equal(place([rect(VH / 2 - 20, 40)]), '', 'the side tab in the middle of the screen');
  assert.equal(place([rect(VH - 44, 44)], {hostTop:16}), '', 'a page rule put the toast at the top');
  assert.equal(place([rect(VH - 44, 44)], {inDialog:true}), '', 'a toast inside an open dialog');
});

test('the toast places itself when shown and when the window changes size', () => {
  assert.match(KIT, /host\.append\(box\);UI\.toastPlace\(\);/);
  assert.match(KIT, /addEventListener\('resize',\(\)=>UI\.toastPlace\(\)\)/);
});

// ORCH-2485: an error toast stays, so the page makes room for it (interaction.css reads body[data-toast-room])
test('an error toast that stays gives the page room where it sits; a toast that goes away gives none', () => {
  const r = {};
  place([rect(VH - 44, 44)], {error:true, room:r});
  assert.deepEqual(r, {at:'bottom', px:50 + 16 + 'px'}, 'at the bottom: room at the end of the page');
  place([rect(VH - 44, 44)], {error:true, hostTop:64, room:r});
  assert.deepEqual(r, {at:'top', px:50 + 8 + 'px'}, 'at the top: the page starts under it');
  place([rect(VH - 44, 44)], {room:r});
  assert.deepEqual(r, {at:null, px:null}, 'a toast that goes away by itself');
  place([rect(VH - 44, 44)], {error:true, inDialog:true, room:r});
  assert.deepEqual(r, {at:null, px:null}, 'a toast inside an open dialog');
  assert.match(KIT, /x\.onclick=\(\)=>\{host\.replaceChildren\(\);UI\.toastPlace\(\)\}/, 'Dismiss gives the room back');
});

// ORCH-6586: in Chat a message lay on Send. The page's own message box ("box") is cleared however tall it is.
test('above the message box of Chat: never on Send, as wide as the box', () => {
  const box = (top, height) => ({top, bottom:top + height, left:260, right:960, width:700, height, box:true}), wide = {};
  assert.equal(place([box(VH - 16 - 126, 126)], {wide}), 142 + 8 + 'px');
  assert.deepEqual(wide, {left:'260px', right:'40px', fit:true});
  assert.equal(place([box(VH - 16 - 300, 300)]), 316 + 8 + 'px', 'a long text or files make the box tall');
  place([rect(VH - 44, 44)], {wide});
  assert.deepEqual(wide, {left:'', right:'', fit:false}, 'above a bar it keeps its own width');
  // a red line over the box (the helper is not signed in) stays readable: above both, still as wide as the box
  assert.equal(place([rect(VH - 16 - 190, 190), box(VH - 16 - 126, 126)], {wide}), 206 + 8 + 'px');
  assert.deepEqual(wide, {left:'260px', right:'40px', fit:true});
  // at 1280x800 the two are 205 px high, more than a quarter of the screen: cleared all the same, as the page's own box
  assert.equal(place([box(VH - 16 - VH / 4 - 5, VH / 4 + 5), box(VH - 16 - 126, 126)], {wide}), 16 + VH / 4 + 5 + 8 + 'px');
  const chat = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/chat.js'), 'utf8');
  assert.match(chat, /className:'chat-composer-area', 'data-toast-clear':banner \? 'box' : null/);
  assert.match(chat, /className:'chat-box-host'[^]{0,300}'data-toast-clear':'box'/);
});
