// ORCH-5635: the Recording calls card of Meetings, drawn by the page's own code for each setup the server gives.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_personal/web/personal.js'), 'utf8');
const code = src.slice(src.indexOf('  const COMPANION_PAGE'), src.indexOf('  function openService(url)'));

const SERVICE = {set: false, url: null, from: null, off: false, relay: false};

function draw(setup) {
  const acts = [];
  const node = (tag, text, kids) => ({tag, text, kids: kids.filter(Boolean), append(...more) { this.kids.push(...more.filter(Boolean)); }});
  const ctx = vm.createContext({
    Object,
    el: (tag, cls, ...kids) => node(tag, '', kids),
    button: (label, cls, click) => ({tag: 'button', text: label, kids: [], click}),
    link: (href, cls, label) => ({tag: 'a', text: label, href, kids: []}),
    meetAct: (op, args) => acts.push([op, args]),
    openService: () => {},
  });
  const card = vm.runInContext(code + '\nrecordingCard(setup);', Object.assign(ctx, {setup}));
  const all = [];
  (function walk(n) { if (typeof n === 'string') all.push({tag: 'text', text: n}); else if (n) { all.push(n); (n.kids || []).forEach(walk); } })(card);
  return {
    words: all.filter(n => n.tag === 'text').map(n => n.text).join(' | '),
    buttons: all.filter(n => n.tag === 'button' || n.tag === 'a'),
    acts,
  };
}
const labels = d => d.buttons.map(b => b.text);

test('a workspace that is not on a Mac says orch Companion needs a Mac and offers nothing to turn on', () => {
  for (const companion of ['missing', 'off', 'on', 'changed']) {
    const d = draw({companion, companion_seen: false, mac: false, service: SERVICE});
    assert.match(d.words, /Needs a Mac/);
    assert.deepEqual(labels(d), [], companion);
    assert.doesNotMatch(d.words, /this Mac|your Mac/);
  }
});

test('on a Mac the card offers Add and turn on, as before', () => {
  const d = draw({companion: 'missing', companion_seen: false, mac: true, service: SERVICE});
  assert.deepEqual(labels(d), ['Add and turn on', 'Connect…']);
  assert.doesNotMatch(d.words, /Needs a Mac/);
});

test('a way in stopped by a change offers Turn on again, not the download', () => {
  const d = draw({companion: 'changed', companion_seen: false, mac: true, service: SERVICE});
  assert.match(d.words, /it changed since you turned it on/);
  assert.deepEqual(labels(d), ['Turn on', 'Connect…']);
  d.buttons[0].click();
  assert.deepEqual(d.acts.map(a => a[0]), ['meet_companion']);
});

test('turned on and unchanged, but the app is not open: the download stays', () => {
  const d = draw({companion: 'on', companion_seen: false, mac: true, service: SERVICE});
  assert.deepEqual(labels(d), ['Download orch Companion', 'Connect…']);
});
