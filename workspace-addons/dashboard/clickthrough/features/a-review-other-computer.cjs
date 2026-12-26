// ORCH-5833: a card with a click that acts, brought here with files from another computer, says so on Review and on its
// ticket. The card itself is one like any other: the person can still answer it.
module.exports = {
  name: 'Review: a command card that came from another computer says so',
  covers: ['page:review', 'page:ticket'],
  async run({ page, open, must, orch, python, workspace, shot }) {
    const out = orch('ticket', 'new', 'Other computer: list the settings', '--json');
    const id = JSON.parse(out).id;
    orch('ask', id, 'List the settings of this workspace?', '--run', 'orch config list');
    const line = page.getByText('This card came from another computer. It was not asked on this one.');
    await open('#review?card=' + encodeURIComponent('core:q:' + id + ':q1'));
    await page.locator('.swipe-card').first().waitFor({ timeout: 20000 });
    must(!(await line.count()), 'a card asked here says it came from elsewhere');
    python('import json, sys; from pathlib import Path; from orch import arrived, tickets; r = Path(sys.argv[1]); arrived.note(r, sys.argv[2], None, tickets.load(r, sys.argv[2]))', workspace, id);
    await open('#ticket/' + id);
    await line.first().waitFor({ timeout: 20000 });
    await shot('ticket', line.first());
    await open('#review?card=' + encodeURIComponent('core:q:' + id + ':q1'));
    await line.first().waitFor({ timeout: 30000 });
    await shot('review', line.first());
  },
};
