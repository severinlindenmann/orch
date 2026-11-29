// O-10 improved (owner, 28 Nov after clicking the preview: "there should still be an option to big preview or list;
// challenge the view itself, it's not good enough and also not detailed enough"; earlier: "it should feel more like a
// solid file explorer"). On a real ticket with a presentation and its three slide pictures, a task's evidence and a
// file the person attached: List groups the files (Result, Evidence for tasks, Added by you), puts the slides under the
// presentation, says who added each file and from which helper run, and a click opens the file viewer. Big preview
// shows the list as a narrow column and the picked file large beside it; the presentation shows its slides with a strip
// to step through; ↑ ↓ in the list pick the next file. The choice holds after a reload, and both views fit at 1440 and
// 1920, above the Live bar, beside the Focus panel at 40 % (menu open and closed) and at 390.
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const SESSION = 't_files0001';
// a small real PNG (one colour), so the browser draws the slide pictures
function png(rgb) {
  const crc = b => { let c, k = -1; for (let n = 0; n < b.length; n++) { c = (k ^ b[n]) & 255; for (let i = 0; i < 8; i++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; k = (k >>> 8) ^ c; } return (k ^ -1) >>> 0; };
  const chunk = (type, data) => { const len = Buffer.alloc(4); len.writeUInt32BE(data.length); const td = Buffer.concat([Buffer.from(type), data]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([len, td, c]); };
  const w = 64, h = 40, ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  const raw = Buffer.concat(Array.from({ length: h }, () => Buffer.concat([Buffer.from([0]), Buffer.concat(Array.from({ length: w }, () => Buffer.from(rgb)))])));
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}

module.exports = {
  name: 'Ticket page: Files as an explorer, List or Big preview, the slides under their presentation',
  covers: ['page:ticket'],
  async run({ page, open, settle, must, orch, python, workspace }) {
    const tid = idOf(orch('ticket', 'new', 'Spring catalogue slides'));
    orch('check', 'add', tid, 'Draft the slides');
    orch('check', 'add', tid, 'Write the speaker notes');
    const notes = path.join(workspace, 'speaker-notes.md');
    fs.writeFileSync(notes, '# Speaker notes\n\nWelcome, three shops, one catalogue.\n');
    orch('check', 'done', tid, 'c2', '--summary', 'Notes for every slide.', '--note', 'Speaker notes written.', '--file', 'speaker-notes.md', '--title', 'Speaker notes');
    const deck = Buffer.concat([Buffer.from('PK\x03\x04', 'latin1'), zlib.deflateSync(Buffer.from('slides '.repeat(200)))]);
    // `orch ticket attach` reads the file from its input, as a helper (or a person, --by human:…) sends it
    const attach = (name, bytes, by) => {
      const f = path.join(workspace, '..', 'attach-' + name); fs.writeFileSync(f, bytes);
      return python('import subprocess, sys\nsys.exit(subprocess.run([sys.executable, "-I", "-m", "orch", "ticket", "attach", sys.argv[1], "--name", sys.argv[2], "--by", sys.argv[4]], stdin=open(sys.argv[3], "rb")).returncode)',
        tid, name, f, by);
    };
    attach('Spring catalogue.pptx', deck, 'agent:standin');
    for (const [i, rgb] of [[59, 130, 246], [217, 119, 6], [22, 163, 74]].entries()) attach(`slide-${i + 1}.png`, png(rgb), 'agent:standin');
    attach('shop-photo.png', png([200, 200, 200]), 'human:Anna');
    const sess = { id: SESSION, key: '', title: 'Plain terminal', kind: 'terminal', name: null, pinned: true, parent: null, small: [], status: 'idle', word: 'Open',
      detail: '', waiting_on: [], question: null, tool: '', model: '', mode: 'live', opened_at: null, open_seconds: 600, idle_seconds: 180, closes_in_seconds: null,
      last_at: null, lines: [], open: true };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json(), into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
        if (!st.delta || 'sessions' in into) into.sessions = [...(into.sessions || []), { id: SESSION, kind: 'terminal', title: 'Plain terminal', open: true }];
      }
      route.fulfill({ response: res, json: st });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [sess] } }));
    await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));

    const files = async () => { await open('#ticket/' + tid + '?tab=files'); await settle(); await page.locator('#ticket-panel-files .files-row').first().waitFor({ timeout: 15000 }); };
    await page.setViewportSize({ width: 1440, height: 900 });
    await files();
    await page.evaluate(() => localStorage.removeItem('orch.ticket.files.view'));
    await page.reload(); await settle(); await files();
    const panel = page.locator('#ticket-panel-files');

    // ---- List: groups, the slides under the presentation, who added it, the viewer on a click
    const heads = (await panel.locator('.files-group-h').allInnerTexts()).map(s => s.replace(/\s+/g, ' ').trim());
    must(/^Result/.test(heads[0]) && heads.some(x => /^Evidence for tasks/.test(x)) && /^Added by you/.test(heads[heads.length - 1]), 'the groups are ' + heads.join(' | '));
    const order = await panel.locator('.files-row').evaluateAll(rs => rs.map(r => r.dataset.key.replace(/^file-item-\w+-/, '') + (r.classList.contains('files-child') ? ' (under)' : '')));
    const at = order.indexOf('Spring catalogue.pptx');
    must(at >= 0 && order.slice(at + 1, at + 4).join('|') === 'slide-1.png (under)|slide-2.png (under)|slide-3.png (under)', 'the slides are not under the presentation: ' + order.join(' | '));
    const deckRow = panel.locator('[data-key="file-item-artifacts-Spring catalogue.pptx"]');
    must(/3 pictures/.test(await deckRow.innerText()), 'the presentation does not count its pictures');
    must(/shop-photo\.png/.test(await panel.locator('.files-row').last().innerText()), 'the file the person added is not in the last group');
    const head = (await panel.locator('.files-head').innerText()).replace(/\s+/g, ' ');
    must(/Added by/.test(head), 'no "Added by" column: ' + head);
    await deckRow.click();
    await page.locator('dialog.fv[open]').waitFor({ timeout: 5000 });
    await page.keyboard.press('Escape');
    await page.locator('dialog.fv[open]').waitFor({ state: 'detached', timeout: 5000 }).catch(() => {});

    // ---- Big preview: the list as a narrow column, the picked file large beside it
    await page.locator('[data-key="files-view-preview"]').click();
    await page.locator('#ticket-panel-files .files-pair').waitFor();
    await deckRow.click();
    const big = page.locator('[data-key="files-big-' + tid + '"]');
    await page.waitForFunction(id => document.querySelector('[data-key="files-big-' + id + '"]')?.dataset.kind === 'image', tid, { timeout: 10000 });
    must(await big.locator('.fv-strip .fv-thumb').count() === 3, 'the presentation does not show its three slides to step through');
    await big.locator('.fv-strip .fv-thumb').nth(1).click();
    await page.waitForFunction(id => /slide-2\.png/.test(document.querySelector('[data-key="files-big-' + id + '"] .fv-image img')?.getAttribute('src') || ''), tid, { timeout: 5000 });
    must(/Download/.test(await page.locator('[data-key="files-preview-' + tid + '"]').innerText()), 'the big preview has no Download');
    // ↑ ↓ in the list pick the next file
    await deckRow.focus();
    await page.keyboard.press('ArrowDown');
    await page.waitForFunction(() => /slide-1\.png/.test(document.querySelector('#ticket-panel-files .files-row[aria-selected="true"]')?.dataset.key || ''), null, { timeout: 5000 });
    // the choice holds after a reload
    await page.reload(); await settle(); await files();
    must(await page.locator('#ticket-panel-files .files-pair').count() === 1, 'Big preview did not hold after a reload');

    // ---- every layout, both views
    const problems = [];
    const layout = async (w, h, mode, side) => {
      await page.setViewportSize({ width: w, height: h });
      await open('#home');
      await page.evaluate(([id, width, m, s]) => {
        /* eslint-disable no-undef */
        const key = liveLayerKey(String(state.workspace || ''));
        if (m === 'none') localStorage.removeItem(key);
        else localStorage.setItem(key, JSON.stringify({ mode: m, last: m, back: m, width, panes: [id], cur: id }));
        localStorage.setItem('orch.nav.side', s);
        /* eslint-enable no-undef */
      }, [SESSION, Math.round(w * 0.4), mode, side]);
      await page.reload(); await settle();
      for (const view of ['list', 'preview']) {
        await page.evaluate(v => localStorage.setItem('orch.ticket.files.view', v), view);
        await page.reload(); await settle(); await files(); await page.waitForTimeout(400);
        const m = await page.evaluate(() => {
          const main = document.querySelector('main').getBoundingClientRect(), box = document.querySelector('#ticket-panel-files .files-mid, #ticket-panel-files .files-pair').getBoundingClientRect();
          const big = document.querySelector('.fv-inline'), b = big && big.getBoundingClientRect();
          return { out: box.right > main.right + 1 || box.left < main.left - 1, sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            big: b ? { w: Math.round(b.width), h: Math.round(b.height), right: b.right <= main.right + 1 } : null };
        });
        const at = `${w} ${mode}${mode === 'right' ? ' menu ' + (side === 'wide' ? 'open' : 'closed') : ''} ${view}: `;
        if (m.out) problems.push(at + 'the files reach past the page area');
        if (m.sideways > 1) problems.push(at + `the window scrolls sideways by ${m.sideways} px`);
        if (view === 'preview' && (!m.big || m.big.w < 280 || m.big.h < 300 || !m.big.right)) problems.push(at + 'the big preview is missing or small: ' + JSON.stringify(m.big));
        if (process.env.FILES_SHOTS) await page.screenshot({ path: `${process.env.FILES_SHOTS}/${at.replace(/[^a-z0-9]+/gi, '-')}.png` });
      }
    };
    for (const [w, h] of [[1440, 900], [1920, 1080]]) {
      await layout(w, h, 'none', 'wide'); await layout(w, h, 'bar', 'wide');
      await layout(w, h, 'right', 'wide'); await layout(w, h, 'right', 'rail');
    }
    await layout(390, 844, 'none', 'wide');
    await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0 || k === 'orch.nav.side' || k === 'orch.ticket.files.view').forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
    must(!problems.length, `${problems.length} layout problems on the Files tab:\n  ${problems.join('\n  ')}`);
  },
};
