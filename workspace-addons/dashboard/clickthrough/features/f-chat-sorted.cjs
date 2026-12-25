// Sorted for you in Chat (ORCH-3060, owner pick: draft A). Two texts came in from the phone and were kept in Chat:
// one orch put on a ticket, one orch is not sure about. Under the first, one quiet line says where it went and why,
// with Move; the person moves it to another ticket in one click and the line follows after a reload. The second has
// one "Where does this go?" card with its tickets, New ticket and Keep in Chat, and "1 needs you" above the message
// box; Keep in Chat answers it and the card is gone after a reload. The items are seeded with this checkout's orch
// (the router's own list, inbox_sorted), as the relay would write them.
module.exports = {
  name: 'Chat: sorted items show where they went, Move in one click, one card for an unsure item',
  covers: ['chat.move'],
  async run({ page, open, reload, act, must, text, python, shot }) {
    const seeded = JSON.parse(python([
      'import json',
      'from pathlib import Path',
      'from orch import chat, inbox_place, inbox_sorted, tickets',
      'root = Path.cwd()',
      'gid = tickets.ensure_general(root, "human:you")',
      'lunch = tickets.create(root, "Team lunch at the Linde", "human:you")',
      'budget = tickets.create(root, "Budget for next year", "human:you")',
      'report = tickets.create(root, "Monthly sales report", "human:you")',
      'def item(mid, words):',
      '    m = {"schema": "orch.msg/1", "id": mid, "type": "text", "from": "ph_iphone0001", "body": {"text": words}}',
      '    (root / ".orch" / "inbox").mkdir(parents=True, exist_ok=True)',
      '    (root / ".orch" / "inbox" / f"{mid}.json").write_text(json.dumps(m), encoding="utf-8")',
      '    chat.record(root, mid, "you", "phone", words)',
      '    inbox_sorted.record(root, m, gid, "chat")',
      '    return next(e for e in inbox_sorted.items(root) if e["id"] == mid)',
      'a = item("m_sorted00000001", "The Linde sent the menu for Friday, twelve people")',
      'inbox_sorted.guess(root, a, {"id": lunch["id"], "key": lunch.get("key")}, 92, "mentions the Linde", by="model")',
      'inbox_place.put(root, a["id"], lunch["id"], how="guess", by="orch")',
      'b = item("m_sorted00000002", "Numbers for next year, first draft")',
      'inbox_sorted.guess(root, b, {"id": budget["id"], "key": budget.get("key")}, 55, "mentions next year", by="model")',
      'print(json.dumps({"lunch": lunch["id"], "budget": budget["id"], "report": report["id"], "report_title": report["title"]}))',
    ].join('\n')).trim().split('\n').pop());

    await open('#chat');
    await page.locator('.chat-page').waitFor();
    const line = page.locator('[data-key="sorted-m_sorted00000001"]');
    await line.waitFor();
    // The page reads its state while the items above are still being written, one after the other: its first picture can
    // hold only the first one (group 6495). Wait until it has the second one's card and the chip too.
    const card = page.locator('[data-unsure="m_sorted00000002"]'), chip = page.locator('[data-chat-action="jump-unsure"]');
    await card.first().waitFor({ timeout: 20000 }).catch(() => {});
    await chip.first().waitFor({ timeout: 20000 }).catch(() => {});
    await line.locator('.chip', { hasText: 'best guess' }).waitFor({ timeout: 20000 }).catch(() => {});
    must(/Added to Team lunch at the Linde/.test(await line.innerText()), 'the line does not say where the item went');
    must(/best guess/.test(await line.innerText()), 'a guess by the small model has no best guess chip');
    must(await card.count() === 1, 'the unsure item has no Where does this go card');
    must(/Budget for next year/.test(await card.innerText()), 'the card does not offer the guessed ticket');
    must(await chip.count() === 1, 'no "1 needs you" chip above the message box');
    await shot('chat-sorted');

    // Move: one click opens the picker, one click on a ticket moves it
    await line.getByRole('button', { name: /^Move/ }).click();
    await shot('move-picker');
    await page.getByRole('dialog').getByRole('searchbox').fill('monthly');
    await act('chat.move', () => page.getByRole('dialog').locator(`[data-key="move-${seeded.report}"]`).click());
    await reload();
    await page.locator('[data-key="sorted-m_sorted00000001"]').waitFor();
    const after = await page.locator('[data-key="sorted-m_sorted00000001"]').innerText();
    must(/Added to Monthly sales report/.test(after) && /moved by you/.test(after), 'the line does not follow the Move after a reload: ' + after);
    await shot('after-move');

    // the card: Keep in Chat answers it, the card and the chip are gone
    await act('chat.move', () => page.locator('[data-unsure="m_sorted00000002"]').getByRole('button', { name: 'Keep in Chat' }).click());
    await reload();
    await page.locator('[data-key="sorted-m_sorted00000002"]').waitFor();
    must(await page.locator('[data-unsure]').count() === 0, 'the card is still there after Keep in Chat');
    must(await page.locator('[data-chat-action="jump-unsure"]').count() === 0, 'the needs-you chip is still there');
    must((await text()).includes('kept in Chat by you'), 'the line does not say it was kept in Chat');
  },
};
