// The Chat tab of a repeating ticket (ORCH-6542, full test 28 Dec): the box was 48 px high at every width, and it opened at
// its end, so a question that leads there ("Answer") showed only its last line.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const role = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/role.js'), 'utf8');
const css = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');

test('the chat box is as high as its words: the general rule gives a chat a base height of 0 to fill its frame', () => {
  assert.match(css, /\.live-chat\{[^}]*flex:1 1 0/, 'the general rule');
  assert.match(css, /\.role-chat>\.live-chat\{[^}]*flex:0 1 auto;[^}]*max-height:50vh/);
});

test('it opens at its end, but at the first words of a question that is higher than the box', () => {
  const c = vm.createContext({});
  vm.runInContext(role.match(/function roleThreadTop[\s\S]*?\n\}/)?.[0] || 'function roleThreadTop(box) { return box.scrollHeight; }', c);
  assert.match(role, /stayAtEnd\?\.\(box, \{end:\(\) => Math\.min\(box\.scrollHeight - box\.clientHeight, roleThreadTop\(box\)\)\}\)/);
  const box = ask => ({scrollHeight:764, scrollTop:0, getBoundingClientRect:() => ({top:350}), querySelector:q => q === '.ticket-question' ? ask : null});
  assert.equal(c.roleThreadTop(box(null)), 764);
  assert.equal(c.roleThreadTop(box({getBoundingClientRect:() => ({top:652})})), 302);
});

test('a repeat held by its open question promises no next run (ORCH-6729)', () => {
  const c = vm.createContext({state:{paused:false}, snapshot:false});
  const pick = re => role.match(re)[0];
  vm.runInContext(pick(/const ROLE_HOLDS = \{[\s\S]*?\n\};/) + pick(/function roleHold\(t, sc\)[\s\S]*?\n\}/) + pick(/function roleNextStep[\s\S]*?\n\}/)
    + ';globalThis.hold = roleHold; globalThis.step = roleNextStep;', c);
  assert.equal(c.hold({}, {running:true, asks:true}).none, 'After your answer');
  assert.equal(c.hold({}, {running:true, asks:false}), null);
  assert.equal(c.hold({}, {running:false, asks:true}).id, 'stopped');
  const failed = {outcome:'failed', findings:[]};
  assert.equal(c.step(failed, true), 'It tries again after your answer.');
  assert.equal(c.step(failed), 'The next run tries again.');
});
