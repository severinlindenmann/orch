// ORCH-6586: "zuerich" finds Zürich, and the word found is marked as it is written.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_files/web/files.js'), 'utf8');

const part = (from, to) => src.slice(src.indexOf(from), src.indexOf(to, src.indexOf(from)));
const el = (tag, cls, text) => ({tag, text: text || '', kids: [], textContent: '', append(...k) { this.kids.push(...k); }});
const marked = new Function('el', part('  const fold = s =>', '  // Hidden technical folders') + part('  function marked(', '  function markInside(') + 'return marked;')(el);
const marks = (text, ...words) => marked(text, words, '').kids.filter(k => k.tag === 'mark').map(k => k.text);
const whole = (text, ...words) => marked(text, words, '').kids.map(k => typeof k === 'string' ? k : k.text).join('');

test('the umlaut word is marked for ae, oe, ue, and as before', () => {
  assert.deepEqual(marks('Preisliste Zürich.pdf', 'zuerich'), ['Zürich']);
  assert.deepEqual(marks('Bär und Öl in Zürich', 'zuerich', 'baer'), ['Bär', 'Zürich']);
  assert.deepEqual(marks('Preisliste Zürich.pdf', 'zurich'), ['Zürich']);
  assert.deepEqual(marks('neutral', 'neue'), []);
});
test('no letter is lost around a mark', () => assert.equal(whole('Die Bäckerei Zürich öffnet', 'zuerich', 'oeff'), 'Die Bäckerei Zürich öffnet'));
