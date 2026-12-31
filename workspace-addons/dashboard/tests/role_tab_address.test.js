'use strict';
// ORCH-6547: the tab of a self-running ticket is in the address (?tab=runs), so a reload or a link opens it, as on any ticket.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const WEB = path.join(__dirname, '../src/orch_dashboard/web/pages');
const role = fs.readFileSync(path.join(WEB, 'role.js'), 'utf8'), ticket = fs.readFileSync(path.join(WEB, 'ticket.js'), 'utf8');
const c = {ticketTabs:new Map(), href:id => '#ticket/' + id, location:{hash:''}, URLSearchParams};
vm.createContext(c);
vm.runInContext([/const ROLE_TABS = .*/.exec(role)[0], /\nfunction roleSelectedTab[\s\S]*?\n}\n/.exec(role)[0], /\nfunction tabFromAddress[\s\S]*?\n}\n/.exec(ticket)[0]].join('\n'), c);

test('the address opens the tab of a self-running ticket, also right after a reload', () => {
  const at = (hash, kept) => {
    c.location.hash = hash;
    c.ticketTabs.clear();
    if (kept) c.ticketTabs.set('t_a', kept);
    return c.roleSelectedTab({id:'t_a'});
  };
  for (const tab of ['runs', 'schedule', 'chat', 'files', 'tasks', 'activity']) assert.equal(at('#ticket/t_a?tab=' + tab), tab);
  assert.equal(at('#ticket/t_a?tab=runs', 'tasks'), 'runs', 'a link wins over the tab that was open before');
  assert.equal(at('#ticket/t_a?tab=history'), 'activity');
  assert.equal(at('#ticket/t_a?tab=conversation'), 'overview', 'a tab this page does not have');
  assert.equal(at('#ticket/t_a'), 'overview');
  assert.equal(at('#ticket/t_b?tab=runs', 'chat'), 'chat', "another ticket's address says nothing");
});
