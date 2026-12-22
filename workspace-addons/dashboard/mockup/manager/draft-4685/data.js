/* ORCH-4685 drafts: one set of sample data for A, B and C. May: off | tell | ask | alone. */
window.MGR = {
  words: { off: 'Off', tell: 'Tells me', ask: 'Asks first', alone: 'Alone' },
  kinds: {
    software: {
      name: 'ORCH Development', letter: 'O', limit: 6, spent: 1.03,
      groups: [
        ['Helpers', [
          { id: 'hang', n: 'Helpers that hang', may: 'alone', when: 'Every 5 minutes', last: 'Restarted 1 helper at 08:40', cost: 0, say: 'When a helper shows no progress for 20 minutes, restart it.' },
          { id: 'ready', n: 'Ready work runs low', may: 'ask', when: 'When fewer than 3 tickets are ready', last: 'Moved 4 tickets at 07:30', cost: 0.42, yes: 18, say: 'When fewer than 3 tickets are ready, pick the next ones from the Backlog.' }]],
        ['Pull requests and releases', [
          { id: 'pr', n: 'Pull requests that are stuck', may: 'ask', when: 'When one waits longer than 4 hours', last: '1 waits for your answer', cost: 0.61, say: 'When a pull request waits longer than 4 hours, find out why and fix it.' },
          { id: 'red', n: 'Checks that turn red', may: 'alone', when: 'When it happens', last: 'Nothing since Sunday', cost: 0, say: 'When the checks turn red twice, open one ticket and start a helper on it.' },
          { id: 'rel', n: 'Releases', may: 'tell', when: 'Every 30 minutes', last: 'Release 97 is waiting for a fix', cost: 0, say: 'When a release is ready, prepare it with a list of what changed.' }]],
        ['Money and computer', [
          { id: 'acc', n: 'Accounts and limits', may: 'tell', when: 'Every hour', last: 'lindenmann is at 81 % this week', cost: 0, say: 'When an account runs out before its reset, say so and name the one with room.' },
          { id: 'disk', n: 'Disk space and leftovers', may: 'alone', when: 'Every day at 03:00', last: 'Freed 6 GB last night', cost: 0, say: 'Remove old working copies whose pull request is merged.' }]]],
      needs: [
        { id: 'n1', task: 'pr', t: 'Pull request 5521 has a conflict since yesterday', p: 'A helper can solve it in about 20 minutes, for about $2.', yes: 'Start the helper', no: 'Leave it' },
        { id: 'n2', task: 'ready', t: 'Only 2 tickets are ready', p: 'I would move these up: Health row on Home, Daily summary card, Usage order.', yes: 'Move 3 tickets', no: 'Not now' }],
      done: [
        { id: 'd1', task: 'hang', at: '08:40', t: 'Restarted the helper on Companion wave 2', p: 'It showed no progress for 24 minutes.', cost: 0, undo: false },
        { id: 'd2', task: 'ready', at: '07:30', t: 'Moved 4 tickets from Backlog to Ready', p: 'You said yes at 07:28.', cost: 0.42, undo: true },
        { id: 'd3', task: 'disk', at: '03:00', t: 'Removed 3 old working copies', p: 'Their pull requests are merged. 6 GB free again.', cost: 0, undo: false }],
      saw: [
        { id: 's1', task: 'acc', t: 'lindenmann reaches its limit tomorrow', p: 'At this speed about 7 hours before its reset. ALTYCA has room.', act: 'Use ALTYCA first' },
        { id: 's2', task: 'rel', t: 'Release 97 waits for a security fix', p: 'The fix has its own ticket. Nobody works on it.', act: 'Start a helper' }],
      add: 'Every Friday, tell me which tickets nobody touched for two weeks'
    },
    office: {
      name: 'Customers', letter: 'C', limit: 2, spent: 0.25,
      groups: [
        ['Requests', [
          { id: 'sort', n: 'New requests', may: 'ask', when: 'When one arrives', last: 'Sorted 3 this morning', cost: 0.21, yes: 12, say: 'When a new request arrives, make a ticket and suggest who takes it.' },
          { id: 'late', n: 'Answers that take too long', may: 'tell', when: 'Every day at 08:00', last: '1 customer waits for 3 days', cost: 0.04, say: 'When a customer waits longer than 2 days, tell me.' }]],
        ['Dates', [
          { id: 'due', n: 'Promised dates', may: 'tell', when: 'Every day at 08:00', last: '2 are due this week', cost: 0, say: 'Two days before a promised date, tell me what is still open.' },
          { id: 'week', n: 'Weekly report', may: 'alone', when: 'Fridays at 15:00', last: 'Written on Friday', cost: 0, say: 'On Fridays at 15:00, write the weekly report as a file.' }]]],
      needs: [
        { id: 'n1', task: 'sort', t: 'New request from Huber AG: change of address', p: 'I would make a ticket for Anna, due on Thursday.', yes: 'Make the ticket', no: 'Leave it' }],
      done: [
        { id: 'd1', task: 'week', at: 'Friday', t: 'Wrote the weekly report', p: '14 requests, 12 answered. The file is on the ticket.', cost: 0.13, undo: false },
        { id: 'd2', task: 'sort', at: '08:10', t: 'Made 2 tickets from new requests', p: 'You said yes at 08:09.', cost: 0.08, undo: true }],
      saw: [
        { id: 's1', task: 'late', t: 'Meier GmbH waits for an answer for 3 days', p: 'The ticket is with Anna.', act: 'Remind Anna' }],
      add: 'On the first of the month, list all customers without an answer'
    }
  },
  always: [
    ['money', 'Spend more than the limit'], ['prod', 'Change something in production'], ['del', 'Delete real data'],
    ['out', 'Send something outside this workspace'], ['self', 'Change its own rights or limit']]
};
