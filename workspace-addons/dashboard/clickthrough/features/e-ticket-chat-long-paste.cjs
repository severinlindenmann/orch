// A long paste is kept whole (ORCH-4280). The person pastes about 6000 characters into a ticket's chat and presses
// Enter: nothing is cut. The whole text lands on the ticket as message-<day>.md, the chat line names that file (the
// helper is told to read it), and after a reload the chat still shows the file row under that line.
module.exports = {
  name: 'Ticket chat: a long paste goes whole as a file',
  covers: ['page:chat'],
  async run({ page, open, reload, must, python }) {
    const tid = JSON.parse(python([
      'import json',
      'from pathlib import Path',
      'from orch import tickets',
      't = tickets.create(Path.cwd(), "Menu text for the summer", "human:you")',
      'print(json.dumps({"tid": t["id"]}))',
    ].join('\n')).trim().split('\n').pop()).tid;
    const text = ('Starter: cold cucumber soup with dill, Zürich style; ' + 'x'.repeat(40) + '\n').repeat(64).trim();
    must(text.length > 5000, 'the paste is not long');

    await open('#chat/' + tid);
    const box = page.locator(`[data-one-chat="${tid}"] [data-live-msg-text]`);
    await box.waitFor({ timeout: 20000 });
    await box.focus();
    await page.keyboard.insertText(text);  // the browser's own edit: a maxlength would cut it here, as for a person
    must((await box.inputValue()).length === text.length, 'the box cut the paste: ' + (await box.inputValue()).length + ' of ' + text.length);
    await page.keyboard.press('Enter');

    const read = () => JSON.parse(python([
      'import json',
      'from pathlib import Path',
      'base = Path.cwd() / ".orch" / "tickets" / ' + JSON.stringify(tid),
      'found = sorted(p for p in base.rglob("message-*.md"))',
      't = json.loads((Path.cwd() / ".orch" / "tickets" / (' + JSON.stringify(tid) + ' + ".json")).read_text())',
      'said = [h.get("text", "") for h in t.get("history", []) if "message-" in str(h.get("text", ""))]',
      'print(json.dumps({"files": [p.read_text(encoding="utf-8") for p in found], "said": said}))',
    ].join('\n')).trim().split('\n').pop());
    let got = read();
    const told = g => g.said.some(s => /Read it and carry on/.test(s));
    for (let i = 0; i < 60 && !(got.files.length && told(got)); i++) { await page.waitForTimeout(250); got = read(); }
    must(got.files.length === 1, 'the long text is not on the ticket as one message file: ' + got.files.length);
    must(got.files[0] === text, 'the file does not hold the whole paste: ' + got.files[0].length + ' of ' + text.length);
    must(got.said.some(s => /Read it and carry on/.test(s) && s.length < 2000), 'the chat line does not tell the helper to read the file');

    await reload();
    await page.locator('.one-chat .live-chat .msg-file', { hasText: 'message-' }).first().waitFor({ timeout: 20000 });
  },
};
