// A Space's Chat tab (ORCH-4227, Spaces 6, the owner's draft D2): a helper on a ticket of the space asks a question,
// the lead's chat shows its report card and the person answers it there; the person starts the lead helper, writes
// to it with a file; swaps the two panes, shows one, goes back to side by side, adds a pane, switches a pane to the
// terminal and picks the space's ticket in a pane's picker, which starts a helper there. Every change is still there
// after a reload.
module.exports = {
  name: 'Space Chat tab: report card answered, lead started and told with a file, panes swapped, one pane, picker starts a helper',
  covers: ['space.lead'],
  async run({ page, open, reload, act, must, seen, orch }) {
    const sp = JSON.parse(orch('space', 'new', 'Shop camera', '--goal', 'A camera that shows the shelf', '--json')).space;
    const tk = JSON.parse(orch('ticket', 'new', 'Pick the payment provider', '--space', sp.id, '--json'));
    const tid = tk.id || tk.ticket?.id;
    must(/^t_/.test(tid || ''), 'the ticket of the space was not made');
    orch('ticket', 'new', 'Stripe as the second step', '--space', sp.id);
    orch('ask', tid, 'Which payment provider first?', '--option', 'Twint first', '--option', 'Stripe first', '--recommend', 'Twint first');
    // after a reload the Space is read again, behind a skeleton reload() does not know: wait for the panes themselves,
    // else they are counted while there are none yet (ORCH-5879)
    const again = async () => { await reload(); await page.locator('.space-chat-area .pane').first().waitFor(); };

    await open('#space/' + sp.id + '/chat');
    await seen(['Lead helper', 'Which payment provider first?']);
    must(await page.locator('.space-chat-area .pane').count() === 2, 'the Chat tab does not open with two panes at 1280');

    // the report card answers the ticket's own question
    // the chat draws again once the lead's conversation is read (a second after it opens): answer after that
    await page.waitForFunction(() => !!document.querySelector('.space-chat-area [data-live-chat]')?.liveChatSigs);
    await page.waitForTimeout(1500);
    const card = page.locator('.report-card', { hasText: 'Which payment provider first?' });
    await act('answer', () => card.getByRole('button', { name: 'Twint first' }).click());
    await again();
    await seen(['Answered: Twint first']);

    // start the lead helper, then write to it with a file
    await act('space.lead', () => page.getByRole('button', { name: 'Start the lead helper' }).first().click());
    const box = page.locator('.space-chat-area .pane').first().locator('.live-msg');
    await box.locator('input[type=file]').setInputFiles({ name: 'shelf.png', mimeType: 'image/png',
      buffer: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64') });
    await box.getByRole('textbox').fill('The shelf is on the left wall.');
    // the lead works on its start: Stop stands in place of Send (ORCH-6911), Enter still sends
    await act('run.send', () => box.getByRole('textbox').press('Enter'));
    await again();
    await seen(['The shelf is on the left wall.']);

    // Swap sides: the terminal goes left
    const views = async () => page.locator('.space-chat-area .pane').evaluateAll(ps => ps.map(p => p.querySelector('[aria-pressed=true]')?.textContent || ''));
    must((await views()).join(',') === 'Chat,Terminal', 'the panes are not chat left, terminal right');
    await page.getByRole('button', { name: 'Swap sides' }).click();
    await again();
    must((await views()).join(',') === 'Terminal,Chat', 'Swap sides did not stay after a reload');

    // One pane, then side by side again
    await page.getByRole('button', { name: 'One pane' }).click();
    await again();
    must(await page.locator('.space-chat-area .pane').count() === 1, 'One pane did not stay after a reload');
    await page.getByRole('button', { name: 'Side by side' }).click();
    await again();
    must(await page.locator('.space-chat-area .pane').count() === 2, 'Side by side did not come back');

    // the first pane shows the chat again
    await page.locator('.space-chat-area .pane').first().getByRole('button', { name: 'Chat' }).click();
    await again();
    must((await views())[0] === 'Chat', 'the pane did not keep Chat after a reload');

    // the picker of the second pane: the space's second ticket has no helper yet, a click starts one there
    const second = page.locator('.space-chat-area .pane').nth(1);
    await second.locator('.pane-pick > summary').click();
    await seen(['Start a helper here']);
    await act('run.start', () => second.getByRole('menuitem', { name: /Stripe as the second step/ }).click());
    await again();
    must((await page.locator('.space-chat-area .pane').nth(1).locator('.pane-pick > summary').innerText()).includes('Stripe as the second step'),
      'the picked ticket is not in the second pane after a reload');
  },
};
