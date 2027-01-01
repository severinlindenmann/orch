const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web');
const src = fs.readFileSync(path.join(web, 'pages/settings.js'), 'utf8');
const app = fs.readFileSync(path.join(web, 'app.js'), 'utf8');
const panel = src.slice(src.indexOf('function phonePanel('), src.indexOf('async function relayReconnect'));

// owner feedback 14 Nov (fb11/fb24): "Set up relay" opened "This page cannot do that yet" and Pair a phone was greyed
test('no "cannot do that yet" dialog and no dead "Set up relay" button anywhere', () => {
  assert.ok(!/cannot do that yet/.test(src));
  assert.ok(!/relaySetupDialog|relay-setup/.test(src + app));
  assert.ok(!/Set up relay/.test(panel));
});

test('not connected: the next step is written inline; pairing is not offered in the workspace', () => {
  assert.match(panel, /phone-relay-steps/);
  // ORCH-1693: the line is pasted here and Connect runs it; no terminal step
  const paste = src.slice(src.indexOf('function relayPaste('), src.indexOf('async function relayReconnect'));
  assert.doesNotMatch(panel + paste, /terminal/i);
  assert.match(panel, /Paste the whole text here/);
  assert.match(paste, /'data-key':'phone-relay-line'/);
  assert.match(paste, /act\('relay\.connect', \{line\}\)/);
  assert.match(app, /action === 'relay-connect'\) \{ await relayConnect\(\)/);
  assert.ok(!/disabled:true/.test(panel), 'no disabled pair button');
  assert.ok(!/Pair a phone/.test(src + app), 'no pairing entry point in the workspace');
  assert.ok(!/phonePairDialog|'phone-pair'/.test(src + app));
  // ORCH-6954: a phone is added by signing in on it; no code, no link
  assert.match(panel, /sign in with that account/);
  assert.doesNotMatch(panel, /phone code|scan/i);
  assert.match(panel, /phone-relay-admin/);
});

test('connected: no setup steps are shown', () => {
  assert.match(panel, /connected \? null : relayPaste\(\)/);
});

test('RP1: a multi-line paste box, a note for the admin, the error shown inline, no Phone link name', () => {
  assert.match(src, /h\('textarea', \{rows:4/);
  assert.match(panel, /Copy a note for my admin/);
  assert.match(panel, /Your admin chooses who you can write to/);
  assert.match(src, /relayUi\.error = /);
  assert.ok(!/Phone link/.test(panel));
});

// ORCH-5547: the workspace moved to another computer: the old one said "Connected" with no way to connect again
test('refused by the relay: the reason and the paste box, never "Connected"', () => {
  const info = new Function('state', 'array', 'clean', src.slice(src.indexOf('function relayInfo('), src.indexOf('// Web app (ORCH-4190)')) + 'return relayInfo({name:"relay"});');
  const of = detail => info({settings:{addons:[{name:'relay', active:true, detail}]}}, v => Array.isArray(v) ? v : [], v => String(v ?? '').trim());
  assert.equal(of({connected:true}).refused, '');
  const got = of({connected:false, refused:'The relay no longer accepts it.', workspaces:[{name:'Office', online:true}]});
  assert.equal(got.connected, false);
  assert.equal(got.refused, 'The relay no longer accepts it.');
  assert.match(panel, /refused \? settingsText\('p', \{className:'meta', role:'status', 'data-key':'phone-relay-refused'\}/);
});
