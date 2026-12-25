// Pictures in the chat message (ORCH-3603; the owner picked draft A on ORCH-3413). The phone sends photos and a PDF to
// a ticket (written as the relay writes them: the files in the ticket's files folder, the lines "Photo: ..." in its
// chat), the person added a screenshot here, the helper names a plan file. The person opens the ticket chat: the
// photos are in the message in their own shape (two side by side, a grid from three on), never a line with a file
// path; a file is one row with its name and size. Chat info lists the same pictures (Media) and files (Files). A click opens a picture large with Previous and Next over every
// picture of the chat; Esc closes it. At phone width nothing sticks out of the chat. All of it after a reload too.
module.exports = {
  name: 'Chats page: pictures and files in the message',
  covers: ['page:chat'],
  async run({ page, open, reload, must, python, shot }) {
    const tid = JSON.parse(python([
      'import json, struct, zlib',
      'from pathlib import Path',
      'from orch import tickets',
      'root = Path.cwd()',
      'def png(w, h, a, b):',
      '    rows = b"".join(b"\\x00" + b"".join(bytes(a if (x // 40 + y // 40) % 2 else b) for x in range(w)) for y in range(h))',
      '    chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d) & 0xffffffff)',
      '    return b"\\x89PNG\\r\\n\\x1a\\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")',
      't = tickets.create(root, "Flyer stand at the entrance", "human:you")',
      'tid = t["id"]',
      'files = root / ".orch" / "tickets" / tid / "files"',
      'files.mkdir(parents=True, exist_ok=True)',
      'art = root / ".orch" / "tickets" / tid / "artifacts"',
      'art.mkdir(parents=True, exist_ok=True)',
      'shots = {"photo-1.png": png(480, 640, (46, 125, 90), (220, 214, 200)), "photo-2.png": png(640, 480, (40, 70, 120), (230, 230, 225)),',
      '         "door-1.png": png(400, 400, (150, 90, 40), (240, 220, 190)), "door-2.png": png(400, 300, (90, 60, 130), (230, 220, 240)),',
      '         "door-3.png": png(300, 400, (30, 110, 120), (210, 235, 235))}',
      'for n, raw in shots.items(): (files / n).write_bytes(raw)',
      '(files / "price-list.pdf").write_bytes(b"%PDF-1.4\\n" + b"0" * 98000)',
      '(art / "Screenshot 21-09.png").write_bytes(png(800, 500, (20, 20, 24), (60, 160, 120)))',
      '(art / "stand-plan.pdf").write_bytes(b"%PDF-1.4\\n" + b"0" * 4000)',
      'F = ".orch/tickets/" + tid + "/files/"',
      'lines = [',
      '  ("agent:relay from ph_iphone0001", "phone", "From iPhone: Here are two photos of the flyer stand. Does the logo read well from the door?\\nPhoto: " + F + "photo-1.png\\nPhoto: " + F + "photo-2.png"),',
      '  ("agent:relay from ph_iphone0001", "phone", "From iPhone: Three more from the door, and the price list\\nPhoto: " + F + "door-1.png\\nPhoto: " + F + "door-2.png\\nPhoto: " + F + "door-3.png\\nFile: " + F + "price-list.pdf"),',
      '  ("human:you", None, "Maybe this one as well\\n\\nI added a file to this ticket: Screenshot 21-09.png. Read it first."),',
      '  ("agent:helper", None, "Both photos read well from the door. The plan is in .orch/tickets/" + tid + "/artifacts/stand-plan.pdf"),',
      ']',
      'for by, via, text in lines:',
      '    tickets.apply_op(root, tid, lambda tk, by=by, via=via, text=text: tickets.add_history(tk, by, text, via, chat=True), by=by)',
      'print(json.dumps({"tid": tid}))',
    ].join('\n')).trim().split('\n').pop()).tid;

    const check = async (when) => {
      const log = page.locator('.one-chat .live-chat');
      await log.locator('.msg-pic').first().waitFor({ timeout: 20000 });
      // the helper's file shows once the ticket's file list is read (a moment after the first paint)
      await log.locator('.msg-file', { hasText: 'stand-plan.pdf' }).waitFor({ timeout: 20000 });
      must((await log.locator('.msg-pic').count()) === 6, when + ': the chat does not show its 6 pictures in the messages');
      const words = await log.innerText();
      must(!words.includes('/files/') && !words.includes('/artifacts/'), when + ': a file still shows as a line with a file path');
      must(words.includes('The plan is in stand-plan.pdf'), when + ': the helper\'s words do not name the file plainly');
      const shared = page.locator('[data-key="ticket-chat-shared"]');
      must(/Media, links and files · 8/.test(await shared.innerText()), when + ': Chat info does not count the 6 pictures and 2 files of the chat');
      must((await shared.locator('.msg-pic').count()) === 6, when + ': Chat info Media does not show the chat\'s pictures');
      must(words.includes('Here are two photos of the flyer stand.'), when + ': the words of the phone message are gone');
      must((await log.locator('.msg-pics[data-count="2"] .msg-pic').count()) === 2, when + ': two photos do not stand side by side');
      must((await log.locator('.msg-pics.grid .msg-pic').count()) === 3, when + ': three photos are not a grid');
      const rows = await log.locator('.msg-file').allInnerTexts();
      must(rows.some(r => /price-list\.pdf/.test(r) && /96 KB/.test(r)), when + ': the PDF from the phone is not a row with name and size: ' + rows.join(' | '));
      must(rows.some(r => /stand-plan\.pdf/.test(r) && /KB/.test(r)), when + ': the file the helper names is not a row under its words');
      // the picture's file loads a moment after its box is drawn: wait for it, a broken one still fails below
      const pic = await log.locator('.msg-pic img').first().evaluate(async i => {
        for (let n = 0; n < 100 && !i.naturalWidth; n++) await new Promise(r => setTimeout(r, 100));
        return { w: i.naturalWidth, shown: i.getBoundingClientRect().width };
      });
      must(pic.w > 0 && pic.shown > 100, when + ': the first picture did not load');
    };

    await open('#chat/' + tid);
    await page.locator(`[data-key="ticket-chat-${tid}"]`).waitFor();
    await check('first look');
    await shot('pictures', page.locator('.chat-page'));

    // a click opens it large among every picture of the chat; Next goes on, Esc goes back
    await page.locator('.one-chat .live-chat .msg-pic').first().click();
    const viewer = page.locator('dialog.review-viewer[open]');
    await viewer.waitFor();
    must(/photo-1\.png/.test(await viewer.innerText()) && /1 of 6/.test(await viewer.innerText()), 'the large view is not the first of the 6 pictures of the chat');
    await shot('open', viewer);
    await viewer.getByRole('button', { name: 'Next →' }).click();
    must(/photo-2\.png/.test(await viewer.innerText()) && /2 of 6/.test(await viewer.innerText()), 'Next does not go to the second picture');
    await page.keyboard.press('Escape');
    await viewer.waitFor({ state: 'detached' });

    await reload();
    await check('after a reload');
    // your own line and the helper's: the words, then the picture or the file row (shot at 1280, 1920 and 390)
    await page.locator('.one-chat .live-chat').evaluate(l => { l.scrollTop = l.scrollHeight; });
    await shot('pictures-own-and-helper', page.locator('.chat-page'));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.one-chat .live-chat .msg-pic').first().scrollIntoViewIfNeeded();
    const out = await page.evaluate(() => [...document.querySelectorAll('.one-chat .live-chat .msg-pics, .one-chat .live-chat .msg-pic:not([hidden]), .one-chat .live-chat .msg-file')].some(m => {
      const r = m.getBoundingClientRect(), bubble = m.closest('.live-chat-msg').getBoundingClientRect();
      return r.right > bubble.right + 1 || r.left < bubble.left - 1;
    }));
    must(!out, 'at 390 a picture or a file row sticks out of its message');
    await page.setViewportSize({ width: 1280, height: 800 });
  },
};
