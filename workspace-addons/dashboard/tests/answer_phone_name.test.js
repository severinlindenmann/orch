// ORCH-4722 (the owner picked the full version, 22 Dec 2026): an answer from a phone says which phone it was, so
// nobody is asked the same thing again because it was not clear who had answered.
const test = require('node:test');
const assert = require('node:assert/strict');
const DashHelpers = require('../src/orch_dashboard/web/helpers.js');
const {livePinDone} = require('../src/orch_dashboard/web/pages/livepinned.js');

const asked = {id:'q1', text:'Which colour?', answer:'Blue', answered_by:'human:sam', answered_at:'2026-12-22T09:00:00Z'};

// ORCH-4701: the one chat draws a ticket's conversation in every place, so its answered line names the phone
test('the ticket chat names the phone, and says "the phone" when it has no name', () => {
  const line = q => livePinDone({...asked, ...q}, 'human:sam').text;
  assert.equal(line({via:'phone', device:'Viki iPhone'}), 'You answered: Blue · on Viki iPhone');
  assert.equal(line({via:'phone'}), 'You answered: Blue · on the phone');
  assert.equal(line({via:'dashboard'}), 'You answered: Blue');
});

test('an answer that was first names its phone', () => {
  const win = q => DashHelpers.winningAnswer([{id:'t_1', questions:[{id:'q1', answer:'Yes', answered_by:'human:sam', ...q}]}], 't_1', 'q1').via;
  assert.equal(win({via:'phone', device:'Viki iPhone'}), 'Viki iPhone');
  assert.equal(win({via:'phone'}), 'phone');
  assert.equal(win({via:'cli'}), 'cli');
});
