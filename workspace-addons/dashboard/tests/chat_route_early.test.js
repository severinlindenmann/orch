// ORCH-3519: chat.js and ticketchat.js listen for hashchange as soon as they load, but route() comes from app.js, the
// last script of the page. A hash change while the page still loads (a slow machine, the reload after sign-in) must
// not throw "route is not defined"; the DOMContentLoaded run after app.js does the work instead.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const WS = 'ws_abcdefghij';
function context(hash) {
  const listeners = {};
  const on = (name, fn) => { (listeners[name] = listeners[name] || []).push(fn); };
  const h = (tag, attrs, ...children) => ({tag, attrs, style:{}, children:children.flat(Infinity).filter(c => c != null),
    append(){}, prepend(){}, addEventListener(){}, querySelectorAll:() => []});
  const c = vm.createContext({h, fragment:(...children) => h('fragment', {}, children), iconEl:() => null,
    array:v => Array.isArray(v) ? v : [], clean:v => String(v || ''), snapshot:false, state:{}, ticketOf:() => null,
    time:() => '', date:v => v, MutationObserver:class {observe(){}}, CSS:{supports:() => false},
    document:{documentElement:{}, hidden:false, visibilityState:'visible', addEventListener:on, querySelector:() => null},
    window:{addEventListener:on, orch:{toast(){}}}, location:{hash}, history:{replaceState(){}},
    setTimeout:() => 0, clearTimeout(){}, fetch:async () => ({ok:false})});
  // Only the two chat scripts, as on a page where app.js has not run yet: no route(), no render().
  for (const f of ['chat.js', 'ticketchat.js']) vm.runInContext(fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages', f), 'utf8'), c);
  const fire = name => { for (const fn of listeners[name] || []) fn({}); };
  return {c, fire};
}

for (const hash of ['#tickets', '#chat/' + WS, '#chat/' + WS + '/m_0123456789abcdef', '#chat/t_abc123']) {
  test(`a hash change to ${hash} before app.js runs throws nothing`, () => {
    const {c, fire} = context(hash);
    assert.equal(vm.runInContext('typeof route', c), 'undefined');
    for (const name of ['hashchange', 'orch:state', 'visibilitychange']) assert.doesNotThrow(() => fire(name), name);
  });
}

test('once app.js is in, DOMContentLoaded opens the conversation the early hash asked for', () => {
  const {c, fire} = context('#chat/' + WS);
  fire('hashchange');
  let renders = 0;
  c.route = () => ({kind:'chat'}); c.render = () => { renders++; };
  fire('DOMContentLoaded');
  assert.equal(vm.runInContext('chatUi.open', c), WS);
  assert.ok(renders > 0, 'the chat page renders');
});
