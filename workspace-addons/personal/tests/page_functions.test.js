// ORCH-6558: Calendar never opened, because a second function sourcesCard (Mail) silently replaced the one of Calendar.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_personal/web/personal.js'), 'utf8');

test('no two functions of the page have the same name', () => {
  const names = [...src.matchAll(/^  (?:async )?function (\w+)\(/gm)].map(m => m[1]);
  assert.ok(names.length > 50);
  assert.deepEqual(names.filter((n, i) => names.indexOf(n) !== i), []);
});

test('Calendar draws its sources with the week and the levels it read', () => {
  const screen = src.slice(src.indexOf('async function calendarScreen()'), src.indexOf('// --- Meetings ---'));
  const [, name] = screen.match(/(\w+)\(w, d\.levels\)/);
  const at = src.lastIndexOf(`function ${name}(`);
  assert.match(src.slice(at, at + 400), /w\.calendars/);
});
