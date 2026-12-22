// ORCH-4722 (owner, 22 Dec: the full version of "fewer and clearer questions"): one card asks about several tasks
// that are not needed, one yes marks them all, and an answer given on a phone says which phone it was.
module.exports = {
  name: "Question: one yes for several tasks, and the phone's name on an answer",
  covers: ['page:ticket', 'answer'],
  async run({ page, open, reload, must, orch, python, workspace, until, shot }) {
    const tid = JSON.parse(orch('ticket', 'new', 'Newsletter for spring', '--json')).id;
    for (const step of ['Write the text', 'Print it on paper', 'Send it by post']) orch('check', 'add', tid, step);
    orch('ask', tid, 'Which colour for the header?', '--option', 'Green', '--option', 'Blue', '--recommend', 'Green');
    python('import sys; from pathlib import Path; from orch import tickets\n' +
      'with tickets.answered_on("Viki iPhone"):\n' +
      '    tickets.answer(Path(sys.argv[1]), sys.argv[2], "q1", "Green", "human:Viki", "phone")', workspace, tid);
    const q = "Mark steps c2 and c3 as won't do?";
    orch('ask', tid, q, '--option', 'yes', '--option', 'No, do them next week', '--check', 'c2', '--check', 'c3');
    await open('#home');
    const mine = s => (s.tickets || []).find(t => t.id === tid);
    await until(s => (mine(s)?.questions || []).some(x => x.id === 'q2' && x.answer == null), 'the open question');

    await open('#ticket/' + tid + '?tab=conversation');
    await page.getByText('on Viki iPhone').first().waitFor({ timeout: 20000 })
      .catch(() => { throw new Error('the answer does not name the phone'); });
    await shot('phone-name');

    await open('#ticket/' + tid);
    for (const words of [q, 'Print it on paper', 'Send it by post']) {  // the card says what the tasks are
      await page.getByText(words).first().waitFor({ timeout: 20000 }).catch(() => { throw new Error('the card does not show: ' + words); });
    }
    await shot('one-card');
    await page.getByRole('button', { name: /^yes/i }).first().click();
    await until(s => { const c = mine(s)?.checklist || []; return c[1]?.wont_do && c[2]?.wont_do && !c[0]?.wont_do; }, 'both tasks marked won\'t do');
    await reload();
    must(JSON.parse(orch('ticket', 'show', tid, '--json')).questions.every(x => x.answer != null), 'a question is still open');
  },
};
