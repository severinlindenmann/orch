// The Inbox page and Settings › Inbox (ORCH-4002, the owner's look M on ORCH-3997). Drops are seeded with this
// checkout's orch (inbox_drop, as the phone and `orch inbox drop` write them), one with a proposal. The person:
// sees the waiting number in the menu, picks two tiles of a drop ("2 of 3 selected"), puts all of the drop on the
// proposed ticket with the one main button and takes it back with the toast's Undo; makes a new ticket from a note
// and finds it, with what went on tickets by hand before, under Put on tickets (ORCH-4548);
// deletes a drop (bin) and puts it back from the bin; drops a file onto the page; opens Settings › Inbox, turns the
// phone on and sets its level, and turns Mail on with no decisions yet (ORCH-4547): its safety note shows once.
module.exports = {
  name: 'Inbox: put a drop on its proposed ticket, Undo, new ticket, bin and back, drop a file, Settings › Inbox',
  covers: ['page:inbox', 'page:settings/inbox', 'inbox.put', 'inbox.back', 'inbox.new', 'run.start', 'inbox.delete', 'inbox.restore', 'inbox.drop', 'inbox.sort'],
  async run({ page, open, reload, act, must, python, shot, orchAsPerson }) {
    // ORCH-4802: an Inbox with nothing in it is one empty state; Choose files makes a drop. Only while this shared
    // server's Inbox holds nothing (it does when this runs alone)
    await open('#inbox');
    const choose = page.locator('[data-key="inbox-choose"]');
    if (await choose.waitFor({ timeout: 5000 }).then(() => true, () => false)) {
      must(await page.locator('[data-key="inbox-views"], [data-key="inbox-search"]').count() === 0, 'the empty Inbox still shows its tabs or search');
      const [picker] = await Promise.all([page.waitForEvent('filechooser'), choose.click()]);
      await act('inbox.drop', () => picker.setFiles({ name: 'first.txt', mimeType: 'text/plain', buffer: Buffer.from('First drop') }));
      await page.getByText('first.txt').first().waitFor();
      await act('inbox.delete', async () => {
        const card = page.locator('article[data-drop]').filter({ hasText: 'first.txt' });
        await card.locator('details.menu > summary').click();
        await card.locator('[data-inbox-act="delete"]').click();
      });
    }
    const seeded = JSON.parse(python([
      'import json',
      'from pathlib import Path',
      'from orch import inbox_drop, inbox_sorted, tickets',
      'root = Path.cwd()',
      'ME = "human:you"',
      'k = tickets.create(root, "Kitchen offer Meier", ME)',
      'for i in range(30):  # 30 earlier phone proposals the person accepted',
      '    d = inbox_drop.drop(root, text=f"earlier note {i}", source="phone", by=ME)',
      '    e = next(x for x in inbox_sorted.items(root) if x["id"] == d["items"][0]["id"])',
      '    inbox_sorted.guess(root, e, {"id": k["id"], "key": k.get("key")}, 90, "kitchen")',
      '    inbox_drop.put(root, [e["id"]], k["id"], how="person", by=ME)',
      'png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000" + "1f15c4890000000d49444154789c6360000002000105fe02fea70000000049454e44ae426082")',
      'g = inbox_drop.drop(root, [("left wall.png", png), ("counter.png", png + b"\\x00")], text="Counter three metres twenty", source="phone", by=ME)',
      'for it in g["items"]:',
      '    e = next(x for x in inbox_sorted.items(root) if x["id"] == it["id"])',
      '    inbox_sorted.guess(root, e, {"id": k["id"], "key": k.get("key")}, 72, "Same place as the site visit")',
      'n = inbox_drop.drop(root, text="Idea: remind customers two days before", source="phone", by=ME)',
      's = inbox_drop.drop(root, text="Print the price list", source="mail", frm="Reports", by="agent:tool")',
      'b = inbox_drop.drop(root, text="Old flyer text, not needed", source="computer", by=ME)',
      'print(json.dumps({"ticket": k["id"], "key": k.get("key"), "group": g["batch"], "items": [x["id"] for x in g["items"]], "note": n["batch"], "go": s["batch"], "bin": b["batch"]}))',
    ].join('\n')).trim().split('\n').pop());

    // the menu says how many wait
    await open('#inbox');
    await reload();  // the state the page had came before the seed
    await page.locator('[data-inbox-page]').waitFor();
    const count = page.locator('.sidebar a[href="#inbox"] .count');
    // the first read of the state can come a moment before the seed shows in it; the menu takes the next one
    await page.waitForFunction(() => document.querySelector('.sidebar a[href="#inbox"] .count')?.textContent.trim() === '6', null, { timeout: 5000 }).catch(() => {});
    must(Number((await count.innerText()).trim()) === 6, 'the menu does not show the 6 waiting items beside Inbox: ' + await count.innerText().catch(() => 'no number'));
    const card = page.locator(`article[data-drop="${seeded.group}"]`);
    await card.waitFor();
    must(/Kitchen offer Meier/.test(await card.innerText()) && /72% sure/.test(await card.innerText()), 'the drop shows no proposal with its sureness');

    // tap two tiles: "2 of 3 selected", the main button names the count and the ticket
    const tiles = card.locator('.drop-tile');
    await tiles.nth(0).click();
    await tiles.nth(1).click();
    must(/2 of 3 selected/.test(await card.innerText()), 'picking two tiles does not say "2 of 3 selected"');
    must(await card.getByRole('button', { name: /^Put 2 on/ }).count() === 1, 'the main button does not name the picked count');
    must(await page.locator('.bulk-bar').count() === 1, 'no bar for the picked items');
    await shot('inbox-picked');
    await tiles.nth(1).click();  // a second tap unpicks it
    must(/1 of 3 selected/.test(await card.innerText()), 'a second tap does not unpick the tile');
    await page.locator('.bulk-bar').getByRole('button', { name: 'Clear' }).click();

    // the one main button: all 3 on the proposed ticket, then the toast's Undo takes them back
    await act('inbox.put', () => card.getByRole('button', { name: /^Put all 3 on/ }).click());
    await page.locator(`article[data-drop="${seeded.group}"]`).waitFor({ state: 'detached' });
    await act('inbox.back', () => page.locator('.ui-toast').getByRole('button', { name: 'Undo' }).click());
    await reload();
    await page.locator(`article[data-drop="${seeded.group}"]`).waitFor();

    // ORCH-4702: Make ticket and start is one click: the ticket is made and its start is asked for
    const go = page.locator(`article[data-drop="${seeded.go}"]`);
    await shot('inbox-make-and-start');
    const startAsked = page.waitForRequest(r => r.url().endsWith('/api/act') && /"op":"run\.start"/.test(r.postData() || ''));
    await act('inbox.new', () => go.getByRole('button', { name: 'Make ticket and start' }).click());
    const asked = JSON.parse((await startAsked).postData()).args.ticket;
    try {
      must(/^t_[a-z0-9]+$/.test(asked), 'the start names no ticket: ' + asked);
      await page.locator('.ui-toast', { hasText: /^\s*Made / }).waitFor();
      must(/Print the price list/.test(orchAsPerson('ticket', 'show', asked)), 'the started ticket is not the one made from the drop');
    } finally { try { orchAsPerson('run', 'stop', asked); } catch (e) { /* no helper ran */ } }
    await reload();
    must(await go.count() === 0, 'the drop still waits after Make ticket and start');

    // New ticket (Somewhere else) from the note: made, not started
    await page.locator(`article[data-drop="${seeded.note}"]`).getByText('Somewhere else', { exact: true }).click();
    await act('inbox.new', () => page.locator(`article[data-drop="${seeded.note}"]`).getByRole('button', { name: 'New ticket', exact: true }).click());
    await reload();
    must(await page.locator(`article[data-drop="${seeded.note}"]`).count() === 0, 'the note still waits after New ticket');

    // ORCH-4548: Put on tickets shows what a person put on a ticket too, with the ticket (before: only guesses)
    await page.locator('[data-key=inbox-views]').getByRole('link', { name: /^Put on tickets/ }).click();
    must(page.url().endsWith('#inbox/put'), 'Put on tickets has no address of its own: ' + page.url());
    const madeNew = page.locator(`article[data-drop="${seeded.note}"]`);
    await madeNew.waitFor();
    must(/Put there by you/.test(await madeNew.innerText()), 'the note put on a new ticket does not say it was put there by you');
    const earlier = page.locator('article.drop-card', { hasText: 'earlier note 0' }).first();
    must(/Kitchen offer Meier/.test(await earlier.innerText()) && /Put there by you/.test(await earlier.innerText()), 'a note put by hand does not show its ticket');
    await shot('inbox-put-on-tickets');
    await page.locator('[data-key=inbox-views]').getByRole('link', { name: /^Waiting/ }).click();

    // Delete (Somewhere else) moves the drop to the bin; Put back in the Inbox from the Bin
    const old = page.locator(`article[data-drop="${seeded.bin}"]`);
    await old.getByText('Somewhere else', { exact: true }).click();
    await act('inbox.delete', () => old.getByRole('button', { name: 'Delete', exact: true }).click());
    await reload();
    must(await page.locator(`article[data-drop="${seeded.bin}"]`).count() === 0, 'a deleted drop still waits');
    await page.locator('[data-key=inbox-views]').getByRole('link', { name: /^Bin/ }).click();
    must(page.url().endsWith('#inbox/bin'), 'the Bin has no address of its own: ' + page.url());
    await page.locator(`article[data-drop="${seeded.bin}"]`).waitFor();
    await act('inbox.restore', () => page.locator(`article[data-drop="${seeded.bin}"]`).getByRole('button', { name: 'Put back in the Inbox' }).click());
    await page.locator('[data-key=inbox-views]').getByRole('link', { name: /^Waiting/ }).click();
    await page.locator(`article[data-drop="${seeded.bin}"]`).waitFor();

    // a file dropped onto the page becomes a drop of its own
    const dropPrices = () => act('inbox.drop', () => page.evaluate(() => {
      const dt = new DataTransfer();
      dt.items.add(new File(['Prices: oak 214, walnut 260'], 'prices.txt', { type: 'text/plain' }));
      const target = document.querySelector('[data-inbox-page]');
      target.dispatchEvent(new DragEvent('dragover', { dataTransfer: dt, bubbles: true, cancelable: true }));
      target.dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }));
    }));
    await dropPrices();
    await reload();
    const prices = page.locator('article.ib-row', { hasText: 'prices.txt' });
    await prices.first().waitFor();
    // ORCH-5465: dropped again after Delete it waits again, once
    await prices.getByText('Somewhere else', { exact: true }).click();
    await act('inbox.delete', () => prices.getByRole('button', { name: 'Delete', exact: true }).click());
    await reload();
    must(await prices.count() === 0, 'the deleted file still waits');
    await dropPrices();
    await reload();
    await prices.first().waitFor();
    must(await prices.count() === 1, 'a file dropped again after Delete does not wait exactly once');
    await shot('inbox-after');

    // ORCH-6720: a file with no type in its name opens as its text, and goes on a ticket as .txt
    const forms = JSON.parse(python([
      'import json',
      'from pathlib import Path',
      'from orch import inbox_drop',
      'words = b\'{"rating": 5, "words": "The photo book is lovely, <b>thank you</b>"}\\n\'',
      't = inbox_drop.drop(Path.cwd(), [("answer", words)], source="webhook", frm="Website form", by="human:you")',
      'o = inbox_drop.drop(Path.cwd(), [("export", b"\\x00\\x01\\x02\\x03")], source="webhook", frm="Website form", by="human:you")',
      'print(json.dumps({"text": t["batch"], "other": o["batch"]}))',
    ].join('\n')).trim().split('\n').pop());
    await reload();
    const formCard = page.locator(`article[data-drop="${forms.text}"]`);
    await formCard.locator('button.ib-title').click();
    const item = page.locator('dialog.item-dialog[open]');
    await page.waitForFunction(() => document.querySelector('dialog.item-dialog pre.item-words')?.textContent.includes('photo book'), null, { timeout: 5000 });
    must(/<b>thank you<\/b>/.test(await item.locator('pre.item-words').innerText()), 'the text is not shown as it is written');
    await shot('inbox-text-preview');
    await page.keyboard.press('Escape');
    await page.locator(`article[data-drop="${forms.other}"] button.ib-title`).click();
    await item.getByText('There is no preview for this kind of file.').waitFor();
    await shot('inbox-no-preview');
    await page.keyboard.press('Escape');
    // ORCH-6720: a PDF opens in the window and a recording gets a player that can read its length
    const media = JSON.parse(python([
      'import json, struct',
      'from pathlib import Path',
      'from orch import inbox_drop',
      'n = 8000',
      'wav = b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 8000, 1, 8) + b"data" + struct.pack("<I", n) + bytes([128]) * n',
      'v = inbox_drop.drop(Path.cwd(), [("memo.wav", wav)], source="computer", by="human:you")',
      'p = inbox_drop.drop(Path.cwd(), [("offer.pdf", b"%PDF-1.4\\n1 0 obj<<>>endobj\\ntrailer<<>>\\n%%EOF\\n")], source="computer", by="human:you")',
      'print(json.dumps({"voice": v["batch"], "pdf": p["batch"]}))',
    ].join('\n')).trim().split('\n').pop());
    await reload();
    await page.locator(`article[data-drop="${media.voice}"] button.ib-title`).click();
    await page.waitForFunction(() => document.querySelector('dialog.item-dialog audio')?.duration === 1, null, { timeout: 5000 });
    await shot('inbox-voice');
    await page.keyboard.press('Escape');
    await page.locator(`article[data-drop="${media.pdf}"] button.ib-title`).click();
    await item.locator('object[type="application/pdf"]').waitFor({ state: 'attached' });
    await item.getByRole('link', { name: 'Open in new tab' }).waitFor();
    await shot('inbox-pdf');
    await page.keyboard.press('Escape');

    await formCard.getByText('Somewhere else', { exact: true }).click();
    await act('inbox.new', () => formCard.getByRole('button', { name: 'New ticket', exact: true }).click());
    await formCard.waitFor({ state: 'detached' });
    const typed = python(['from pathlib import Path', 'print([p.name for p in Path(".orch/tickets").glob("*/artifacts/answer.txt")])'].join('\n'));
    must(/answer\.txt/.test(typed), 'the file without a type is not on the new ticket: ' + typed);
    await reload();

    // ORCH-4692: a zip another workspace sent goes on a ticket too (before: "That kind of file cannot be attached")
    const zip = JSON.parse(python([
      'import json',
      'from pathlib import Path',
      'from orch import inbox_drop',
      'z = inbox_drop.drop(Path.cwd(), [("handover.zip", b"PK\\x03\\x04handover")], source="workspace", frm="Werkhof", by="human:you")',
      'print(json.dumps({"group": z["batch"]}))',
    ].join('\n')).trim().split('\n').pop());
    await reload();
    const zipCard = page.locator(`article[data-drop="${zip.group}"]`);
    await zipCard.getByText('Somewhere else', { exact: true }).click();
    await act('inbox.new', () => zipCard.getByRole('button', { name: 'New ticket', exact: true }).click());
    await zipCard.waitFor({ state: 'detached' });
    const kept = python(['from pathlib import Path', 'print([p.name for p in Path(".orch/tickets").glob("*/artifacts/handover.zip")])'].join('\n'));
    must(/handover\.zip/.test(kept), 'the zip is not on the new ticket: ' + kept);
    await reload();
    must(await zipCard.count() === 0, 'the zip still waits in the Inbox');
    await open('#inbox/put');
    await page.getByText('handover.zip').first().waitFor();
    await shot('inbox-zip-on-ticket');

    // Settings › Inbox: every source can be turned on, also with no decisions
    await open('#settings/inbox');
    const phone = page.locator('[data-key="source-phone"]');
    await phone.waitFor();
    // our 30 at least: other click-throughs on this server decide phone proposals too
    const said = /You accepted (\d+) of (\d+) proposals/.exec(await phone.innerText());
    must(said && +said[1] >= 30 && +said[2] >= +said[1], 'the phone row does not say how many proposals were accepted');
    await act('inbox.sort', () => phone.getByRole('switch').click());
    await reload();
    await page.locator('[data-key="source-phone"]').waitFor();
    must(await page.locator('[data-key="source-phone"]').getByRole('switch').getAttribute('aria-checked') === 'true', 'the phone is not on after a reload');
    await act('inbox.sort', () => page.locator('[data-key="source-phone"]').getByRole('radio', { name: '70%' }).click());
    await reload();
    await page.locator('[data-key="source-phone"]').waitFor();
    must(await page.locator('[data-key="source-phone"]').getByRole('radio', { name: '70%' }).getAttribute('aria-checked') === 'true', 'the level 70% is not kept');
    // ORCH-5418: the row Other apps is two sources, and shows the level that was saved
    const apps = page.locator('[data-key="source-apps"]');
    await act('inbox.sort', () => apps.getByRole('radio', { name: '70%' }).click());
    await reload();
    await apps.waitFor();
    must(await apps.getByRole('radio', { name: '70%' }).getAttribute('aria-checked') === 'true', 'the level 70% of Other apps does not show after a reload');
    const mail = page.locator('[data-key="source-mail"]');
    must(!/can be faked/.test(await mail.innerText()), 'the safety note shows before Mail is on');
    await act('inbox.sort', () => mail.getByRole('switch').click());
    await mail.getByText('A sender can be faked.').waitFor();
    must(await mail.getByRole('switch').getAttribute('aria-checked') === 'true', 'Mail is not on');
    await shot('settings-inbox');
    await reload();
    await mail.waitFor();
    must(await mail.getByRole('switch').getAttribute('aria-checked') === 'true', 'Mail is not on after a reload');
    must(!/can be faked/.test(await mail.innerText()), 'the safety note shows a second time');
  },
};
