// Forward from the Inbox (ORCH-6211), relay on with the stand-in relay's workspace "Kitchen". A mail with a proposed
// workspace shows "Send to Kitchen": one click sends it, and the card says so after a reload. Somewhere else, Forward opens
// the window: pick the workspace, say why, add the whole mail, delete it here after sending.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Inbox: send a proposed forward with one click, and forward with the window',
  covers: ['inbox.forward'],
  async run({ page, open, reload, act, must, python, orchAsPerson, workspace, standins, until, shot }) {
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    orchAsPerson('relay', 'refresh');
    const seeded = JSON.parse(python([
      'import json, time',
      'from pathlib import Path',
      'from orch import inbox_drop, inbox_sorted',
      'root = Path.cwd()',
      'b = inbox_drop.drop(root, [("menu.txt", b"soup, bread\\n")], text="Menu for the party", source="computer", by="human:you")',
      'time.sleep(1.1)  # the proposed one is newer: its card comes first',
      'a = inbox_drop.drop(root, text="The vegetable order for Friday", source="mail", frm="Farm", by="agent:tool")',
      'e = next(x for x in inbox_sorted.items(root) if x["id"] == a["items"][0]["id"])',
      'inbox_sorted.guess(root, e, None, 90, "about the lunch", forward=[{"id": "ws_kitchen001", "name": "Kitchen"}])',
      'print(json.dumps({"proposed": a["batch"], "other": b["batch"]}))',
    ].join('\n')).trim().split('\n').pop());
    await open('#home');
    await until(s => (s.addons || []).some(x => x.dashboard?.panel === 'phone'), 'the relay turned on');
    await open('#inbox');
    await reload();

    const proposed = page.locator(`article[data-drop="${seeded.proposed}"]`);
    await proposed.getByRole('button', { name: 'Send to Kitchen' }).waitFor();
    await shot('inbox-forward-proposed');
    await act('inbox.forward', () => proposed.getByRole('button', { name: 'Send to Kitchen' }).click());
    await reload();
    await proposed.getByText('Forwarded to Kitchen').waitFor();
    await shot('inbox-forward-sent');
    must(await proposed.getByRole('button', { name: 'Send to Kitchen' }).count() === 0, 'it still proposes to send it');

    const other = page.locator(`article[data-drop="${seeded.other}"]`);
    await other.getByText('Somewhere else', { exact: true }).click();
    await other.getByRole('button', { name: 'Forward', exact: true }).click();
    const win = page.locator('dialog[open]');
    must(await win.getByRole('button', { name: 'Send', exact: true }).isDisabled(), 'Send is on with no workspace picked');
    await win.getByLabel('Kitchen', { exact: true }).check();
    await win.locator('[data-key="forward-why"]').fill('You cook it');
    await win.locator('[data-key="forward-more"]').fill('Twelve people, no nuts.');
    await win.getByLabel('Delete it here after sending').check();
    await shot('inbox-forward-window');
    await act('inbox.forward', () => win.getByRole('button', { name: 'Send', exact: true }).click());
    await reload();
    must(await other.count() === 0, 'the drop is still here although it was to be deleted');
    // the sent one stays in the Inbox, and Inbox items are not put back after a click-through: g-inbox counts them
    python(['from pathlib import Path', 'from orch import inbox_drop',
      `inbox_drop.delete(Path.cwd(), [${JSON.stringify(seeded.proposed)}], by="human:you")`].join('\n'));
    orchAsPerson('addon', 'remove', 'relay');
  },
};
