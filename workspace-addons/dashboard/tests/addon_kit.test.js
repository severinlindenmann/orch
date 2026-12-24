'use strict';
// ORCH-4744: the building kit of an add-on's page (headline, meter, board, columns) and what an own page may say back.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const web = f => path.join(__dirname, '../src/orch_dashboard/web', f);
const sample = JSON.parse(fs.readFileSync(path.join(__dirname, '../../../contracts/examples/addon-view/valid-kit-page.json'), 'utf8'));

class El {
  constructor(tag) { this.tagName = tag; this.className = ''; this.dataset = {}; this.attrs = {}; this.kids = []; this.text = ''; this.vars = {}; this.style = {setProperty: (k, v) => { this.vars[k] = v; }}; }
  get classList() { return {add: c => { this.className = (this.className + ' ' + c).trim(); }, contains: c => this.className.split(' ').includes(c)}; }
  setAttribute(k, v) { this.attrs[k] = String(v); } getAttribute(k) { return this.attrs[k] ?? null; }
  set textContent(v) { this.text = String(v); this.kids = []; } get textContent() { return this.text + this.kids.map(k => k.textContent).join(''); }
  append(...c) { for (const x of c) { if (x && x.tagName === '#frag') this.kids.push(...x.kids); else this.kids.push(typeof x === 'object' ? x : Object.assign(new El('#text'), {text: String(x)})); } }
  get childNodes() { return this.kids; }
  all() { return this.kids.flatMap(k => [k, ...k.all()]); }
  has(cls) { return this.all().filter(n => n.className.split(' ').includes(cls)); }
}
global.document = {createElement: t => new El(t), createElementNS: (_, t) => new El(t), createDocumentFragment: () => new El('#frag')};
const B = require(web('blocks.js'));
const {ownCheck, ownQuestion} = require(web('pages/addon-own.js'));

test('columns: what stands before them is wide, each block goes to its own column', () => {
  const root = B.render(sample.blocks, {layout: 'side'});
  const cols = root.has('vb-cols')[0];
  assert.ok(cols.className.includes('is-side'));
  assert.equal(cols.kids.length, 2);
  assert.ok(cols.kids[0].textContent.includes('Office printer') && cols.kids[1].textContent.includes('Black'));
  assert.ok(root.kids[0].className === 'vb-line' && root.kids[1].className === 'stats', 'the sentence and the numbers stand on top');
  assert.equal(B.render(sample.blocks, {}).has('vb-cols').length, 0, 'one column without a layout');
});

test('a level says itself in words, is never drawn past its edge, and only a warning changes its colour', () => {
  const root = B.render([{type: 'meter', look: 'dials', items: [{label: 'Ink', value: 140}, {label: 'Memory', value: 6, max: 32}, {label: 'Cyan', value: 9, text: '9% left', tone: 'warn'}]}]);
  const [ink, mem, cyan] = root.has('vb-ring');
  assert.equal(ink.vars['--p'], '100.0');
  assert.equal(mem.attrs['aria-label'], 'Memory: 6 of 32');
  assert.ok(cyan.className.includes('is-near') && !mem.className.includes('is-near') && cyan.attrs['aria-label'] === 'Cyan: 9% left');
});

test('a board button only ever names its own item, and asks first when the view says so', () => {
  const item = {id: 'a', title: 'A', state: {label: 'Ready'}, actions: [
    {label: 'Restart', action: {op: 'addon.act', args: {verb: 'restart', target: 'a'}}, confirm: {title: 'Restart A?', lines: ['It stops.']}},
    {label: 'Other', action: {op: 'addon.act', args: {verb: 'restart', target: 'b'}}}]};
  const buttons = B.render([{type: 'board', items: [item]}]).all().filter(n => n.tagName === 'button');
  assert.deepEqual(buttons.map(b => [b.textContent, b.dataset.target, b.dataset.confirm]), [['Restart', 'a', 'Restart A?']]);
  assert.deepEqual(B.viewButtons([{type: 'board', items: [item]}]).map(b => b.verb + ' ' + b.target), ['restart a']);
});

test('orch reads what is wrong from the normal blocks, worst first', () => {
  const st = (title, label, tone) => ({title, state: {label, tone}});
  const w = B.viewWrong([{type: 'headline', title: 'All good', tone: 'good'}, {type: 'board', items: [st('A', 'Ink low', 'warn'), st('B', 'Failed', 'bad'), st('C', 'Ready', 'good')]}]);
  assert.deepEqual(w, {any: true, tone: 'bad', words: ['B: Failed', 'A: Ink low']});
  assert.deepEqual(B.viewWrong([{type: 'headline', title: 'x'}]).words, []);
  assert.deepEqual(B.viewWrong([{type: 'headline', title: 'Two failed', tone: 'bad'}]).words, ['Two failed']);
});

test('an own page can say four things, everything else is dropped; a press is asked unless it changes nothing', () => {
  for (const bad of [null, 'ready', {}, {orch: 'open', url: 'https://x'}, {orch: 'height', px: '9'}, {orch: 'height', px: NaN}, {orch: 'act', verb: 'x'}, {orch: 'shown'}]) assert.equal(ownCheck(bad), null);
  assert.equal(ownCheck({orch: 'height', px: 1e9}).px, 4000);
  assert.deepEqual(ownCheck({orch: 'act', verb: 'restart', target: 'a', confirm: false}), {kind: 'act', verb: 'restart', target: 'a'});
  assert.equal(ownQuestion({label: 'Check again', title: 'A', safe: true}), null);
  assert.equal(ownQuestion({label: 'Restart', title: 'A'}).title, 'Restart: A?');
});

test('of two buttons with the same verb and target the one that asks first wins', () => {
  const {ownButton} = require(web('pages/addon-own.js')), m = {verb:'restart', target:'a'};
  const safe = {verb:'restart', target:'a', safe:true}, asks = {verb:'restart', target:'a'};
  assert.equal(ownButton([safe, asks], m), asks);
  assert.equal(ownButton([safe], m), safe);
  assert.equal(ownButton([asks], {verb:'erase', target:'a'}), null);
});
