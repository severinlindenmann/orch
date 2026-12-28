// ORCH-6583: a table of a Swiss or German Excel (semicolons or tabs, Windows letters) shows real columns in every viewer
// of the master: the file viewer (tickets, Review) and the result widget (chat, Files).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const read = name => fs.readFileSync(new URL('../static/' + name, import.meta.url), 'utf8');
class El {
  constructor(tag) { this.tag = tag; this.value = ''; this.children = []; this.style = {}; this.dataset = {}; this.classList = {add() {}, remove() {}, toggle() {}}; }
  set textContent(v) { this.words = String(v); }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.children = c; }
  setAttribute() {}
  addEventListener() {}
  all(tag) { return [...(this.tag === tag ? [this] : []), ...this.children.flatMap(c => c?.all ? c.all(tag) : [])]; }
  get said() { return (this.words || '') + this.children.map(c => c?.said ?? String(c ?? "")).join(''); }
}
// Node 20 (the light check) reads windows-1252 in one go as latin1: byte 0x80 stays 0x80 instead of €. Browsers and newer Node
// do not. Read as a stream Node 20 is right too, and for one byte per letter that is the same thing.
class BrowserDecoder extends TextDecoder {
  decode(bytes, how) { return super.decode(bytes, this.encoding === 'windows-1252' ? {...how, stream: true} : how); }
}
function load(bytes) {
  const window = {}, document = {addEventListener() {}, querySelectorAll: () => [], createElement: t => new El(t), createElementNS: (_, t) => new El(t), createTextNode: t => t};
  const fetch = async () => ({ok: true, status: 200, arrayBuffer: async () => bytes.buffer, text: async () => new TextDecoder().decode(bytes)});
  const c = vm.createContext({window, document, TextDecoder: BrowserDecoder, Uint8Array, fetch, addEventListener() {}, location: {href: 'http://x/'}});
  for (const f of ['components.js', 'fileviewer.js', 'results.js']) vm.runInContext(read(f), c);
  return window;
}
const latin = s => Uint8Array.from(s, c => c === '€' ? 0x80 : c.charCodeAt(0));

test('what parts the columns: semicolon, tab or comma', () => {
  const {tableSep} = load(latin('')).UI;
  assert.equal(tableSep('Name;Betrag\r\nAnna;120,50\r\nJürg;95,00\r\n', 'a.csv'), ';');
  assert.equal(tableSep('Name;Betrag, CHF\nAnna;120\n', 'a.csv'), ';');
  assert.equal(tableSep('"Müller; Söhne",Betrag\n"a;b",3\n', 'a.csv'), ',');
  assert.equal(tableSep('Name,Note\nAnna,one; two; three\n', 'a.csv'), ',');
  assert.equal(tableSep('Name\tBetrag\nAnna\t120\n', 'a.csv'), '\t');
  assert.equal(tableSep('Name, first, last\tCHF\nKeller, Anna, Dr\t5\n', 'a.tsv'), '\t');
  assert.equal(tableSep('Name'), ',');
  assert.equal(tableSep(), ',');
});

test('Windows letters are read, UTF-8 stays as it is', () => {
  const {textOf} = load(latin('')).UI, utf8 = s => new TextEncoder().encode(s);
  assert.equal(textOf(latin('Jürg;€ 95')), 'Jürg;€ 95');
  assert.equal(textOf(utf8('Jürg €')), 'Jürg €');
  assert.equal(textOf(utf8('J\ufffdrg')), 'J\ufffdrg');
  assert.equal(textOf(utf8('abcü').subarray(0, 4), true), 'abc');
  assert.equal(textOf(new Uint8Array([...utf8('Zürich '), 0xfc])), 'Zürich \ufffd');
});

test('the file viewer and the result widget show the columns', async () => {
  const w = load(latin('Name;Betrag\r\nJürg;95\r\n'));
  const cells = box => box.all('td').concat(box.all('th')).map(n => n.said);
  const inline = w.UI.result({type: 'table', name: 'umsatz.csv', text: 'Name;Betrag\nJürg;95\n'}, {size: 'sm'});
  for (const word of ['Name', 'Betrag', 'Jürg', '95']) assert.ok(cells(inline).includes(word), word + ' has its own cell');
  const stage = new El('div');
  w.FileViewer.inline(stage, {files: [{tid: 't_x', kind: 'artifacts', name: 'umsatz.csv', title: 'umsatz.csv', size: 20}]});
  await new Promise(r => setTimeout(r, 5));
  for (const word of ['Name', 'Betrag', 'Jürg', '95']) assert.ok(cells(stage).includes(word), word + ' has its own cell in the viewer: ' + cells(stage));
});
