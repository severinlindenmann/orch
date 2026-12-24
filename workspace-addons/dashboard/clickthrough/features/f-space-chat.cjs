// A Space's Chat tab (ORCH-4227, Spaces 6, the owner's draft D2): a helper on a ticket of the space asks a question,
// the lead's chat shows its report card and the person answers it there; the person starts the lead helper, writes
// to it with a file; swaps the two panes, shows one, goes back to side by side, adds a pane, switches a pane to the
// terminal and picks the space's ticket in a pane's picker, which starts a helper there. Every change is still there
// after a reload. A command a helper suggests in that chat has a working Run here and Stop.
module.exports = {
  name: 'Space Chat tab: report card answered, lead started and told with a file, panes swapped, one pane, picker starts a helper',
  covers: ['space.lead'],
  async run({ page, open, reload, act, must, seen, orch, orchAsPerson, python }) {
    const sp = JSON.parse(orch('space', 'new', 'Shop camera', '--goal', 'A camera that shows the shelf', '--json')).space;
    const tk = JSON.parse(orch('ticket', 'new', 'Pick the payment provider', '--space', sp.id, '--json'));
    const tid = tk.id || tk.ticket?.id;
    must(/^t_/.test(tid || ''), 'the ticket of the space was not made');
    orch('ticket', 'new', 'Stripe as the second step', '--space', sp.id);
    orch('ask', tid, 'Which payment provider first?', '--option', 'Twint first', '--option', 'Stripe first', '--recommend', 'Twint first');

    await open('#space/' + sp.id + '/chat');
    await seen(['Lead helper', 'Which payment provider first?']);
    must(await page.locator('.space-chat-area .pane').count() === 2, 'the Chat tab does not open with two panes at 1280');

    // the report card answers the ticket's own question
    // the chat draws again once the lead's conversation is read (a second after it opens): answer after that
    await page.waitForFunction(() => !!document.querySelector('.space-chat-area [data-live-chat]')?.liveChatSigs);
    await page.waitForTimeout(1500);
    const card = page.locator('.report-card', { hasText: 'Which payment provider first?' });
    await act('answer', () => card.getByRole('button', { name: 'Twint first' }).click());
    await reload();
    await seen(['Answered: Twint first']);

    // start the lead helper, then write to it with a file
    await act('space.lead', () => page.getByRole('button', { name: 'Start the lead helper' }).first().click());
    const box = page.locator('.space-chat-area .pane').first().locator('.live-msg');
    await box.locator('input[type=file]').setInputFiles({ name: 'shelf.png', mimeType: 'image/png',
      buffer: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64') });
    await box.getByRole('textbox').fill('The shelf is on the left wall.');
    await act('run.send', () => box.getByRole('button', { name: 'Send' }).click());
    await reload();
    await seen(['The shelf is on the left wall.']);

    // Swap sides: the terminal goes left
    const views = async () => page.locator('.space-chat-area .pane').evaluateAll(ps => ps.map(p => p.querySelector('[aria-pressed=true]')?.textContent || ''));
    must((await views()).join(',') === 'Chat,Terminal', 'the panes are not chat left, terminal right');
    await page.getByRole('button', { name: 'Swap sides' }).click();
    await reload();
    must((await views()).join(',') === 'Terminal,Chat', 'Swap sides did not stay after a reload');

    // One pane, then side by side again
    await page.getByRole('button', { name: 'One pane' }).click();
    await reload();
    must(await page.locator('.space-chat-area .pane').count() === 1, 'One pane did not stay after a reload');
    await page.getByRole('button', { name: 'Side by side' }).click();
    await reload();
    must(await page.locator('.space-chat-area .pane').count() === 2, 'Side by side did not come back');

    // the first pane shows the chat again
    await page.locator('.space-chat-area .pane').first().getByRole('button', { name: 'Chat' }).click();
    await reload();
    must((await views())[0] === 'Chat', 'the pane did not keep Chat after a reload');

    // the picker of the second pane: the space's second ticket has no helper yet, a click starts one there
    const second = page.locator('.space-chat-area .pane').nth(1);
    await second.locator('.pane-pick > summary').click();
    await seen(['Start a helper here']);
    await act('run.start', () => second.getByRole('menuitem', { name: /Stripe as the second step/ }).click());
    await reload();
    must((await page.locator('.space-chat-area .pane').nth(1).locator('.pane-pick > summary').innerText()).includes('Stripe as the second step'),
      'the picked ticket is not in the second pane after a reload');

    // a command its helper suggests: Run here opens the terminal under it, Stop ends it (as in the Live panes)
    python(`
import sys, datetime
from pathlib import Path
from orch import tickets
root = Path.cwd()
tid = next(t["id"] for t in tickets.list_all(root) if t["title"] == sys.argv[1])
t = tickets.load(root, tid)
t.setdefault("history", []).append({"at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"), "by": "agent:standin",
  "chat_message": True, "text": "You can check it yourself:\\n\`echo space-run-here\`"})
tickets._write(root, t)
`, 'Stripe as the second step');
    try {
      await reload();
      const pane = page.locator('.space-chat-area .pane').nth(1);
      await pane.getByRole('button', { name: 'Chat', exact: true }).click();
      const cmd = page.locator('.space-chat-area .pane').nth(1).locator('[data-live-here]');
      await cmd.waitFor({ timeout: 15000 });
      await act('chat.term', () => cmd.locator('[data-key="live-here-run"]').click());
      await cmd.locator('.run-term-live').waitFor({ timeout: 30000 });
      await act('chat.term.stop', () => cmd.locator('[data-key="live-here-stop"]').click());
      // stopped before Enter: nothing ran, so the terminal goes and Run here is back (the chat read the change itself)
      await cmd.locator('[data-key="live-here-run"]').waitFor({ timeout: 30000 });
      must(!(await cmd.locator('.run-term-live').count()), 'the terminal stays open after Stop');
    } finally {
      try { orchAsPerson('session', 'end', 'terminal'); } catch (e) { /* not open */ }
      try { orchAsPerson('config', 'set', 'focus.terminal_typing', 'off'); } catch (e) { /* never turned on */ }
    }
  },
};
