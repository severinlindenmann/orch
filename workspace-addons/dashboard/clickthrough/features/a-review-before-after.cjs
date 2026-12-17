// ORCH-4328 (owner picked plan A on ORCH-3588): a finished visual ticket shows its before picture first and its after
// picture right beside it on the Review card, and one moved on with --no-picture says so in red. The helper's own moves (pictures on a
// task, status done) go through this checkout's orch, so the refusal of a before-only ticket is real too.
const PNG = `
import struct, sys, zlib
def png(path, w, h, hint):
    def px(x, y):
        row = y * 20 // h
        if hint and row == 18 and x < w // 2:
            return 200
        return 70 if row % 3 == 0 and x < w * 3 // 4 else 235
    raw = b"".join(b"\\0" + bytes(px(x, y) for x in range(w)) for y in range(h))
    ck = lambda t, b: struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))
    head = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    open(path, "wb").write(b"\\x89PNG\\r\\n\\x1a\\n" + ck(b"IHDR", head) + ck(b"IDAT", zlib.compress(raw)) + ck(b"IEND", b""))
png(sys.argv[1], 320, 400, False)
png(sys.argv[2], 320, 400, True)
`;

module.exports = {
  name: 'Review: before and after side by side; no picture of the result in red',
  covers: ['page:review'],
  async run({ page, open, reload, orch, orchAsPerson, python, until, must, shot }) {
    const made = [];
    try { await walk(); } finally { for (const tid of made) { try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* closed */ } } }
    async function walk() {
      const mk = title => python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', title).trim();
      const pair = mk('Left menu: hint when only More is cut off');
      made.push(pair);
      python(PNG, 'menu-before-1280.png', 'menu-after-1280.png');
      orch('check', 'add', pair, 'Show the hint when the More row is cut off');
      orch('check', 'done', pair, 'c1', '--file', 'menu-before-1280.png', '--role', 'support', '--title', 'Before: More (1) hidden');
      orch('ticket', 'summary', pair, 'The left menu now says More below when only the More row is cut off.');
      let refused = '';
      try { orch('ticket', 'status', pair, 'done'); } catch (e) { refused = String(e.stdout || '') + String(e.stderr || ''); }
      must(/no task shows a picture of the result/.test(refused), 'a ticket with only its before picture moved to Review');
      orch('check', 'done', pair, 'c1', '--file', 'menu-after-1280.png', '--title', 'After: More below shows');
      orch('ticket', 'status', pair, 'done');

      const ci = mk('Phone: pinned tickets row');
      made.push(ci);
      orch('check', 'add', ci, 'Pin the row on the phone');
      orch('check', 'done', ci, 'c1', '--file', 'menu-before-1280.png', '--role', 'support', '--title', 'Before');
      orch('ticket', 'summary', ci, 'The phone keeps pinned tickets in one row; built and tested in CI only.');
      orch('ticket', 'status', ci, 'done', '--no-picture', 'ci-only');

      await page.setViewportSize({ width: 1280, height: 800 });
      await open('#home');
      await until(s => made.every(id => (s.review?.cards || []).some(c => c.id === 'core:review:' + id)), 'both results wait for review', 120);
      await open('#review?card=' + encodeURIComponent('core:review:' + pair));
      const tiles = page.locator('.swipe-card .swipe-files .swipe-file');
      await tiles.nth(1).waitFor({ timeout: 15000 });
      await reload();
      await tiles.nth(1).waitFor({ timeout: 15000 });
      const two = await tiles.evaluateAll(fs => fs.slice(0, 2).map(f => {
        const i = f.querySelector('img'), r = f.getBoundingClientRect();
        return { name: (f.querySelector('.swipe-file-name') || {}).textContent || '', ok: !!i && i.complete && i.naturalWidth > 0, top: Math.round(r.top), left: Math.round(r.left) };
      }));
      must(two.length === 2 && two.every(x => x.ok), 'the before and after pictures are not both shown: ' + JSON.stringify(two));
      must(/^Before/.test(two[0].name) && /^After/.test(two[1].name), 'before and after are not first, in that order: ' + JSON.stringify(two));
      must(two[0].top === two[1].top && two[1].left > two[0].left, 'before and after are not side by side: ' + JSON.stringify(two));
      await shot('before-after', tiles.first());

      await open('#review?card=' + encodeURIComponent('core:review:' + ci));
      const chip = page.getByText('No picture of the result: built in CI only').first();
      await chip.waitFor({ timeout: 15000 });
      must(await chip.isVisible(), 'the no-picture line is not shown on the card');
      await shot('no-picture', chip);
    }
  },
};
