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

test('a week that crosses a month or a year names both', () => {
  const at = src.indexOf('const weekTitle ='), day = src.match(/const fmtDay = .*/)[0], of = src.match(/const dayOf = .*/)[0];
  assert.ok(at > 0);
  const title = new Function(`${of}\n${day}\n${src.slice(at, src.indexOf('const weekNo', at))}\nreturn weekTitle;`)();
  assert.equal(title('2027-01-04', '2027-01-10'), '4 to 10 Jan 2027');
  assert.equal(title('2027-03-29', '2027-04-04'), '29 Mar to 4 Apr 2027');
  assert.equal(title('2026-12-28', '2027-01-03'), '28 Dec 2026 to 3 Jan 2027');
});
