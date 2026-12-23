// Review > Answered > "Done by itself" (ORCH-4904): a release that waits for a security fix is one line, never a card.
// Release anyway is the person's click: it is their answer on the same question, and the line says what they chose.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Review: what orch did by itself, and Release anyway',
  covers: ['review.undo'],
  async run({ page, open, reload, act, must, orchAsPerson, workspace }) {
    // other cards wait: the line must come although the cards stay the same
    for (const [title, text] of [['Plan the lunch', 'Which day?'], ['Order the paper', 'Which paper?']]) {
      const other = JSON.parse(orchAsPerson('ticket', 'new', title, '--json')).id;
      orchAsPerson('ask', other, text, '--option', 'One', '--option', 'Two', '--recommend', 'One');
    }
    const tid = JSON.parse(orchAsPerson('ticket', 'new', 'Release keeper', '--json')).id;
    // the line as the release keeper writes it (tickets.did_itself), put into the ticket file
    const file = path.join(workspace, '.orch', 'tickets', tid + '.json');
    const t = JSON.parse(fs.readFileSync(file, 'utf8'));
    const at = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
    t.questions = [{ id: 'q1', text: 'Releases wait: the security review of pull request #5670 found a problem. They go out when it is fixed.',
      options: ['Keep waiting for the fix', 'Release anyway'], recommended: 'Keep waiting for the fix', answer: 'Keep waiting for the fix',
      answered_by: 'agent:release-keeper', via: 'orch', facts: ['Medium: a sign-in link works a second time.', 'Pull request: https://github.com/acme/app/pull/5670'],
      asked_at: at, asked_by: 'agent:release-keeper', at, answered_at: at, itself: { stays: true } }];
    fs.writeFileSync(file, JSON.stringify(t, null, 2) + '\n');

    await open('#review');
    await reload();
    must(await page.locator('[data-review-row]', { hasText: 'Releases wait' }).count() === 0, 'the line is a waiting card');
    await page.locator('[data-review-look]').first().click();
    const row = page.locator(`[data-key^="review-accepted-${tid}-q1"]`).first();
    await row.waitFor();
    const words = await row.innerText();
    must(words.includes('pull request #5670') && words.includes('a sign-in link works a second time'), 'the line does not say what waits and why');
    await act('review.undo', () => row.getByRole('button', { name: 'Release anyway' }).click());
    await reload();
    await page.locator('[data-review-nav] button[data-show="answered"]').click();
    must((await row.innerText()).includes('You chose: Release anyway'), 'the line does not say what was chosen after a reload');
    must(await row.getByRole('button').count() === 0, 'the button is still there');
    const q = JSON.parse(orchAsPerson('ticket', 'show', tid, '--json')).questions[0];
    must(q.answer === 'Release anyway' && q.answered_by.startsWith('human:'), 'the answer is not the person\'s');
  },
};
