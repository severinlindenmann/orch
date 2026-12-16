// The drop place on a ticket page (ORCH-4281, owner picked draft A): a slim box under the ticket's buttons. The person
// pastes a supplier's mail somewhere on the page (not into a field) and it lands in the box; drops a price list onto the
// page and it is a tile in the box; presses Add to ticket: ONE note with the words and the file is on the ticket, the
// line says it was not sent to the helper, and Undo takes it back into the box. On a closed ticket the same Add keeps
// the ticket closed and says so. No Ticket chat is opened for any of it.
const MAIL = 'From: Marta Keller\nSubject: Autumn prices for recycled paper\n\nHi Anna,\nfrom 1 October the 120 g recycled paper costs CHF 38.50 per 500 sheets.';
module.exports = {
  name: 'Ticket: drop a mail and a file on the ticket page, Undo, and on a closed ticket',
  covers: ['inbox.drop', 'inbox.back', 'inbox.delete'],
  async run({ page, open, reload, act, must, python, orchAsPerson, shot }) {
    const made = JSON.parse(python([
      'import json',
      'from pathlib import Path',
      'from orch import tickets',
      'root = Path.cwd()',
      'w = tickets.create(root, "Plan the autumn newsletter", "human:you")',
      'd = tickets.create(root, "Order the paper for the autumn newsletter", "human:you")',
      'print(json.dumps({"open": w["id"], "closed": d["id"]}))',
    ].join('\n')).trim().split('\n').pop());
    orchAsPerson('ticket', 'status', made.closed, 'done');
    const ticket = id => JSON.parse(python([
      'import json, sys',
      'from pathlib import Path',
      't = json.loads((Path.cwd() / ".orch" / "tickets" / (sys.argv[1] + ".json")).read_text())',
      'files = [p.name for p in (Path.cwd() / ".orch" / "tickets" / sys.argv[1]).rglob("*") if p.is_file()]',
      'print(json.dumps({"status": t.get("status"), "history": [str(h.get("text", "")) for h in t.get("history", [])], "files": files}))',
    ].join('\n'), id).trim().split('\n').pop());

    await open('#ticket/' + made.open);
    const strip = page.locator(`[data-ticket-drop="${made.open}"]`);
    const box = strip.locator('textarea');
    await box.waitFor({ timeout: 20000 });
    must(await strip.getByRole('button', { name: 'Add to ticket' }).isHidden(), 'at rest the strip shows Add to ticket');
    await shot('ticket-drop-rest', strip);

    // a paste on the page (not in a field) lands in the box
    await page.evaluate(text => {
      const dt = new DataTransfer();
      dt.setData('text/plain', text);
      document.querySelector('main').dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
    }, MAIL);
    must(await box.inputValue() === MAIL, 'a paste on the page did not land in the box: ' + JSON.stringify(await box.inputValue()));

    // a file dropped anywhere on the page is a tile in the box
    await page.evaluate(() => {
      const dt = new DataTransfer();
      dt.items.add(new File(['Recycled 120 g: CHF 38.50 / 500 sheets'], 'price-list-autumn.txt', { type: 'text/plain' }));
      const at = document.querySelector('main');
      at.dispatchEvent(new DragEvent('dragenter', { dataTransfer: dt, bubbles: true, cancelable: true }));
      at.dispatchEvent(new DragEvent('dragover', { dataTransfer: dt, bubbles: true, cancelable: true }));
      at.dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }));
    });
    await strip.locator('.attachment-tile', { hasText: 'price-list-autumn.txt' }).waitFor();
    must(await strip.getAttribute('data-drag') === null, 'the strip stays marked after the drop');
    await shot('ticket-drop-filled', strip);

    await act('inbox.drop', () => strip.getByRole('button', { name: 'Add to ticket' }).click());
    const done = strip.locator('.drop-strip-done');
    await done.waitFor();
    must(/Added to Plan the autumn newsletter\. Not sent to the helper\./.test(await done.innerText()), 'the line after Add is wrong: ' + await done.innerText());
    must(await box.inputValue() === '', 'the box is not empty after Add');
    let got = ticket(made.open);
    for (let i = 0; i < 40 && !got.files.includes('price-list-autumn.txt'); i++) { await page.waitForTimeout(250); got = ticket(made.open); }
    must(got.files.includes('price-list-autumn.txt'), 'the file is not on the ticket: ' + got.files.join(', '));
    must(got.history.filter(x => x.includes('Autumn prices for recycled paper')).length === 1, 'the mail is not ONE note on the ticket');
    await shot('ticket-drop-added', strip);

    // Undo: back in the box, the note leaves the ticket's items
    await act('inbox.back', () => done.getByRole('button', { name: 'Undo' }).click());
    for (let i = 0; i < 40 && await box.inputValue() !== MAIL; i++) await page.waitForTimeout(250);
    must(await box.inputValue() === MAIL, 'Undo did not put the mail back in the box');
    must(await strip.locator('.attachment-tile', { hasText: 'price-list-autumn.txt' }).count() === 1, 'Undo did not put the file back in the box');
    must(await done.isHidden(), 'the line after Add stays after Undo');
    await reload();
    await page.locator(`[data-ticket-drop="${made.open}"] textarea`).waitFor({ timeout: 20000 });

    // a closed ticket stays closed
    await open('#ticket/' + made.closed);
    const shut = page.locator(`[data-ticket-drop="${made.closed}"]`);
    await shut.locator('textarea').waitFor({ timeout: 20000 });
    await shut.locator('textarea').fill('Teams, Ben: the paper arrived, 6 boxes in the store room.');
    await act('inbox.drop', () => shut.getByRole('button', { name: 'Add to ticket' }).click());
    await shut.locator('.drop-strip-done').waitFor();
    must(/The ticket stays closed\./.test(await shut.locator('.drop-strip-done').innerText()), 'a closed ticket does not say it stays closed');
    must(ticket(made.closed).status === 'done', 'adding to a closed ticket opened it: ' + ticket(made.closed).status);
    await shot('ticket-drop-closed', shut);
  },
};
