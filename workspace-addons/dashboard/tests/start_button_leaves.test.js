'use strict';
// ORCH-5752: a row that leaves the page gives its Start button back. The page's leaveMount calls the mount's destroy,
// which did nothing, so the kit's one starter kept every button of every Tickets list ever shown (12,000 nodes a visit).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, f), 'utf8');

test('destroying the mount of a Start button destroys the button', () => {
  const live = new Set(), mounts = new Map(), ticket = {id:'t_row001', title:'A row', sessions:[]};
  const UI = {startButton() { const b = {update() {}, destroy() { live.delete(b); }}; live.add(b); return b; }};
  const c = {window:{DashHelpers:require(path.join(WEB, 'helpers.js')), UI}, state:{runs:{}, settings:{}, logins:{}}, snapshot:false,
    array:v => Array.isArray(v) ? v : [], clean:v => String(v ?? ''), act:async () => ({ok:true}), mounts, ticketOf:() => ticket, h:() => null, module:{exports:{}}};
  vm.createContext(c); vm.runInContext(read('pages/start.js'), c);
  const hosts = Array.from({length:3}, (_, i) => ({dataset:{startHost:ticket.id, key:'row-' + i}}));
  c.module.exports.startMount({querySelectorAll:() => hosts});
  assert.equal(live.size, 3);
  for (const m of mounts.values()) m.destroy();
  assert.equal(live.size, 0);
});

test('the page destroys the mounts it takes away: on a page change and when a row is gone after a draw', () => {
  const app = read('app.js');
  assert.match(app, /if \(main\.contains\(host\)\) leaveMount\(host, mounted\)/);
  assert.match(app, /if \(!host\.isConnected\) leaveMount\(host, mounted\)/);
  assert.match(read('pages/ticket.js'), /function leaveMount\(host, mounted\) \{[\s\S]*?mounted\.destroy\(\);\s*mounts\.delete\(host\);/);
});

test('the starter keeps no send of its own: every page that starts without a button hands it the page\'s', () => {
  const calls = fs.readdirSync(path.join(WEB, 'pages')).filter(f => f.endsWith('.js'))
    .flatMap(f => (read('pages/' + f).match(/\bstarter\.start\(.*/g) || []).map(line => [f, line]));
  assert.equal(calls.length, 3);
  for (const [f, line] of calls) assert.match(line, /^starter\.start\(\w+, \[\['run\.start', \{ticket:\w+\}\]\], startSend\)/, f);
});
