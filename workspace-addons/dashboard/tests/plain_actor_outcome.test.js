'use strict';
// ORCH-3739 (UX audit 10 Dec, finding 8): Activity names the workspace a relayed line came from, never "Relay from
// ws_<id>"; a finished note never shows orch command text or a dangling "reply to ." where a message id was.
const test = require('node:test');
const assert = require('node:assert');
const H = require('../src/orch_dashboard/web/helpers.js');

const relayed = {ext: {relay: {from: 'ws_jp0vr5xh06', from_name: 'Management'}}};

test('a relayed line names the sending workspace, never its id', () => {
  assert.strictEqual(H.historyWho('agent:relay from ws_jp0vr5xh06', null, {}, relayed), 'Management');
  // no name on the ticket: the group member's name, else plain words
  const st = {groups: {joined: [{members: [{ws: 'ws_abcdefghij', name: 'Sales'}]}]}};
  assert.strictEqual(H.historyWho('agent:relay from ws_abcdefghij', null, st, {}), 'Sales');
  assert.strictEqual(H.historyWho('agent:relay from ws_zzzzzzzzzz', null, {}, null), 'Another workspace');
  assert.strictEqual(H.relaySender('ph_abcdef1234', {}, relayed), 'Phone');
  const rows = H.historyView([{at: '2026-12-10T13:10:28Z', by: 'agent:relay from ws_jp0vr5xh06', text: 'Created'}], [], null, {}, relayed);
  assert.strictEqual(rows[0].who, 'Management');
  assert.doesNotMatch(rows[0].who, /ws_/);
});

test('ORCH-5760: another workspace\'s line on Activity holds its words, not the log\'s notes on where it landed', () => {
  const line = (text, by = 'agent:relay from ws_jp0vr5xh06') => H.historyView([{at: '2026-12-10T13:10:28Z', by, text}], [], null, {}, relayed)[0].line;
  assert.strictEqual(line('Message from Management: Thanks (all of you) (landed here: answer to your message)'), 'Message from Management: Thanks (all of you)');
  assert.strictEqual(line('File from Management: a.md - the list (on this ticket as a (2).md) (landed here: it names this ticket)'), 'File from Management: a.md - the list');
  assert.strictEqual(line('File from Management: a.exe (the file is not on this ticket: orch relay download m_5o7yi5rg85hmnzp8) (landed in Chat: no ticket found)'), 'File from Management: a.exe');
  assert.match(line('Message from Management: x (landed here: y)', 'agent:claude'), /landed here/, 'only core\'s own line is shortened');
});

test('a finished note drops orch command text and the message id with its words', () => {
  const note = 'Checked with git: PR 4472 is in main. Sent via orch relay send Management as reply to m_5o7yi5rg85hmnzp8.';
  const out = H.cleanOutcome(note);
  assert.match(out, /Sent to Management as a reply\.$/);
  assert.doesNotMatch(out, /\borch\b|m_|reply to/);
  assert.strictEqual(H.cleanOutcome('Answered the question via orch ask.'), 'Answered the question.');
  assert.strictEqual(H.cleanOutcome('Recorded it with `orch check record c1 --exit 0`.'), 'Recorded it.');
  assert.strictEqual(H.cleanOutcome('Sent via orch relay send to the team.'), 'Sent to the team.');
  // plain words stay as written
  assert.strictEqual(H.cleanOutcome('Release 79 runs on battlebox.'), 'Release 79 runs on battlebox.');
  assert.strictEqual(H.outcome({done: true, evidence: [{type: 'note', ref: note}]}).includes('orch relay'), false);
});

// ORCH-5471: only real command text goes; a plain sentence that happens to say "with orch" keeps every word
test('plain sentences about orch keep their words', () => {
  for (const said of [
    'Works with orch on Windows and macOS.',
    'Tested with orch and the relay on the spare Mac.',
    'The page connects through orch to the relay.',
    'Built using orch for the whole team.',
  ]) assert.strictEqual(H.cleanOutcome(said), said);
  // a real command after the same words still goes, and takes none of the words behind it
  assert.strictEqual(H.cleanOutcome('Asked via orch ask and went on.'), 'Asked and went on.');
  assert.strictEqual(H.cleanOutcome('Marked it with orch check done for the first step.'), 'Marked it for the first step.');
  assert.strictEqual(H.cleanOutcome('Set it through orch ticket status.'), 'Set it.');
});

test('a backticked command a sentence is about stays as its name, so the sentence still reads right', () => {
  assert.strictEqual(H.cleanOutcome('The command `orch doctor` shows what is wrong.'), 'The command orch doctor shows what is wrong.');
  assert.strictEqual(H.cleanOutcome('Added a test that `orch start` says so.'), 'Added a test that orch start says so.');
  // its arguments, ids and flags never show
  assert.strictEqual(H.cleanOutcome('I ran `orch check record c1 --exit 0` and it was green.'), 'I ran orch check record and it was green.');
  assert.strictEqual(H.cleanOutcome('`orch ticket show ORCH-12` lists the tasks.'), 'orch ticket show lists the tasks.');
  // "with `orch ...`" names only the tool used: it goes as a whole, as before
  assert.strictEqual(H.cleanOutcome('Checked it using `orch doctor --json`.'), 'Checked it.');
});
