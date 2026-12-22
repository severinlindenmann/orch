// ORCH-4722 (the owner picked the full version, 22 Dec 2026): an answer from a phone says which phone it was, so
// nobody is asked the same thing again because it was not clear who had answered.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const DashHelpers = require('../src/orch_dashboard/web/helpers.js');

const web = path.join(__dirname, '../src/orch_dashboard/web');
const chat = fs.readFileSync(path.join(web, 'pages/ticketchat.js'), 'utf8');
const at = chat.indexOf('function tcAnsweredWhere(');
const c = vm.createContext({clean:v => String(v ?? '')});
vm.runInContext(chat.slice(at, chat.indexOf('\n}', at) + 2), c);

test('the ticket chat names the phone, and says "the phone" when it has no name', () => {
  assert.equal(c.tcAnsweredWhere({via:'phone', device:'Viki iPhone'}), 'Answered on Viki iPhone');
  assert.equal(c.tcAnsweredWhere({via:'phone'}), 'Answered on the phone');
  assert.equal(c.tcAnsweredWhere({via:'dashboard'}), 'Answered in the workspace');
});

test('an answer that was first names its phone', () => {
  const win = q => DashHelpers.winningAnswer([{id:'t_1', questions:[{id:'q1', answer:'Yes', answered_by:'human:sam', ...q}]}], 't_1', 'q1').via;
  assert.equal(win({via:'phone', device:'Viki iPhone'}), 'Viki iPhone');
  assert.equal(win({via:'phone'}), 'phone');
  assert.equal(win({via:'cli'}), 'cli');
});
