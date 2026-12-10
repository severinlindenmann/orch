// ORCH-3709: Settings > Sign-in > Invite someone. The dialog closed before the invite was sent, so a refusal or a
// cancelled code (step-up) lost the typed name. It stays open until the invite link is made.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const settings = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const i = settings.indexOf('function pwInvite()'), j = settings.indexOf('function pwPersonRow(', i);

function load(answer) {
  const log = {closed:0, shown:0, posted:[]};
  let submit;
  const el = (tag, attrs) => ({tag, ...(attrs || {}), value:'', checked:false, disabled:false,
    append(){}, focus(){}, addEventListener(ev, fn){ if (ev === 'submit') submit = fn; }});
  const c = vm.createContext({setTimeout:() => 0, log,
    h:el, dialog:() => ({d:el('dialog'), actions:el('div')}),
    pwPost: async (p, body) => { log.posted.push(body); return answer(); },
    pwShowLink: () => { log.shown++; }, pwLoad: () => {},
    window:{orch:{close: async () => { log.closed++; }, open(){}}}});
  vm.runInContext(settings.slice(i, j) + '\nthis.pwInvite = pwInvite;', c);
  return {c, log, submit: async name => { c.lastName.value = name; await submit({preventDefault(){}}); }};
}

test('a refused invite or a cancelled code keeps the dialog and the name', async () => {
  const t = load(() => null);
  const h = t.c.h; t.c.h = (tag, attrs) => { const n = h(tag, attrs); if (attrs?.id === 'pw-invite-name') t.c.lastName = n; return n; };
  t.c.pwInvite();
  await t.submit('Lea Müller');
  assert.equal(t.log.posted[0].name, 'Lea Müller');
  assert.equal(t.log.closed, 0, 'still open');
  assert.equal(t.c.lastName.value, 'Lea Müller');
  assert.equal(t.log.shown, 0);
});

test('a made invite closes the dialog and shows the link', async () => {
  const t = load(() => ({fragment:'#x'}));
  const h = t.c.h; t.c.h = (tag, attrs) => { const n = h(tag, attrs); if (attrs?.id === 'pw-invite-name') t.c.lastName = n; return n; };
  t.c.pwInvite();
  await t.submit('Lea');
  assert.equal(t.log.closed, 1);
  assert.equal(t.log.shown, 1);
});
