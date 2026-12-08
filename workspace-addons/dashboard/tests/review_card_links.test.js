// ORCH-3486: a web address in a review card's words (made a link by FileViewer.linkify) must open on click. The card's
// swipe handler captures the pointer on pointerdown, which sent the click to the card, so the owner had to copy it.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const kit = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.js'), 'utf8');

test('the review card does not capture the pointer when a link is pressed', () => {
  const wire = kit.slice(kit.indexOf('const wire=c=>'), kit.indexOf('c.setPointerCapture(id)', kit.indexOf('const wire=c=>')));
  assert.ok(wire.length > 0, 'the card swipe handler is where it was');
  assert.match(wire, /e\.target\.closest\('a\[href\]'\)\)return;/);
});

test('the card words are still turned into links', () => {
  assert.match(kit, /window\.FileViewer\?\.linkify\?\.\(c\);return c\}/);
});
