// ORCH-4941: the web app's chat at 390 (a phone: touch) and 1280 (a computer): an https address in a helper's text is a
// link that opens in a new tab and nothing else becomes one; a picture I sent has a preview that opens large; a file I
// sent opens; the message box takes several lines. Run it with run.sh next to it (ONLY=chat). Pictures go to OUT.
import { createRequire } from 'module';
const require = createRequire(process.env.PW_DIR + '/');
const { chromium } = require('playwright');
import headless from '../../../e2e/headless.cjs'; // the keychain options (ORCH-615)
import fs from 'fs';
import { createHash } from 'crypto';
import { makePerson, webSignIn } from './signin.mjs';

const PUB = process.env.PUB, ADM = process.env.ADM, TOK = process.env.ADMIN_TOKEN, OUT = process.env.OUT;
const must = (c, m) => { if (!c) { console.error('FAIL: ' + m); process.exit(1); } else console.log('ok  ' + m); };
const admin = async (method, path, body) => {
  const r = await fetch(ADM + path, { method, headers: { 'X-Orch-Admin': TOK, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  return { s: r.status, j: r.status === 204 ? null : await r.json() };
};
const rid = (p) => p + Array.from({ length: 16 }, () => 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)]).join('');
const wsH = (ws) => ({ 'X-Orch-Workspace': ws.id, Authorization: 'Bearer ' + ws.token, 'Content-Type': 'application/json' });
const wsSend = async (ws, msg) => {
  const m = { schema: 'orch.msg/1', id: rid('m_'), from: ws.id, created_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), ...msg };
  const r = await fetch(PUB + '/v1/messages', { method: 'POST', headers: wsH(ws), body: JSON.stringify(m) });
  if (r.status >= 300) throw new Error('send ' + r.status + ' ' + (await r.text()));
};
// a file as `orch relay send <browser> ["text"] --file x` sends it: an orch.msg/2 item in the workspace's own chat
const sendFile = async (ws, text, name, bytes) => {
  const b = await fetch(PUB + '/v1/blobs', { method: 'POST', headers: { ...wsH(ws), 'Content-Type': 'application/octet-stream' }, body: bytes });
  if (b.status >= 300) throw new Error('blob ' + b.status + ' ' + (await b.text()));
  const blob = await b.json(), chat = 'c_' + createHash('sha256').update(ws.id + '/general').digest('hex').slice(0, 16);
  await wsSend(ws, { schema: 'orch.msg/2', to: 'person', chat, kind: 'message', subtype: 'file', summary: text || name, summary_source: 'first_line', attachments: [{ kind: 'file', id: blob.blob_id, name, size: bytes.length, sha256: blob.sha256 }] });
};

(async () => {
  const a = await admin('POST', '/admin/api/workspaces', { name: 'Offer desk', description: 'd', tags: ['x'] });
  const ws = { id: a.j.id || a.j.workspace?.id, token: a.j.token };
  await fetch(PUB + '/v1/whoami', { headers: wsH(ws) }); // online
  must((await admin('PUT', `/admin/api/workspaces/${ws.id}/web-app`, { on: true })).s === 200, 'web app on');
  const mia = await makePerson('Mia', { [ws.id]: 'member' });
  const browser = await headless.launch(chromium, {});
  const errors = [];

  for (const width of [390, 1280]) {
    const phone = width === 390;
    const ctx = await browser.newContext({ viewport: { width, height: phone ? 844 : 800 }, hasTouch: phone, isMobile: phone, acceptDownloads: true });
    await ctx.route('https://example.com/**', (r) => r.fulfill({ contentType: 'text/plain', body: 'the offer' }));
    await ctx.addInitScript(() => { // a microphone that is always there, no real one
      navigator.mediaDevices.getUserMedia = async () => ({ getTracks: () => [{ stop() {} }] });
      window.MediaRecorder = class { static isTypeSupported() { return true; } start() {} stop() { setTimeout(() => { this.ondataavailable({ data: new Blob(['x']) }); this.onstop(); }, 50); } };
    });
    const page = await ctx.newPage();
    page.on('pageerror', (e) => errors.push(String(e)));
    await page.goto(PUB + '/app');
    await webSignIn(page, mia);
    await page.locator('body[data-state=app]').waitFor();
    const link = `https://example.com/offers/meier-${width}.pdf`;
    await wsSend(ws, { to: 'phones', type: 'text', body: { text: `The offer is at ${link} - not at http://example.com/old or javascript:alert(1), <b>ok</b>?` } });
    await wsSend(ws, { to: 'phones', type: 'question', ticket: 't_aaaaaa', key: 'O-1', body: { question_id: 'q' + width, text: `Is https://example.com/price-${width} right?`, options: ['Yes', 'No'], recommended: 'Yes' } });
    await page.locator(`[data-open-chat="${ws.id}"]`).click();

    // Send while it listens ends the recording and writes the words down; its hint is read in full (ORCH-5784)
    await page.route('**/v1/phone/transcribe', (q) => q.fulfill({ contentType: 'application/json', body: '{"text":"Three laptops for the office"}' }));
    await page.locator('#b-thread [data-mic]').click();
    const hint = page.locator('#b-thread .x-rec .grow');
    await hint.waitFor();
    must(await hint.evaluate((el) => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().right <= innerWidth), `${width}: the listening hint is readable in full: ${await hint.innerText()}`);
    await page.screenshot({ path: `${OUT}/chat-listening-${width}.png` });
    await page.getByRole('button', { name: 'Send' }).click();
    await page.waitForFunction(() => document.querySelector('#b-thread [data-composer] [name=text]').value === 'Three laptops for the office\n\n(Voice transcript: some words may be misheard.)');
    must(!(await hint.count()), `${width}: Send while it listens ends the recording and writes the words into the box`);
    await page.locator('#b-thread [data-composer] [name=text]').fill('');

    // links
    const bubble = page.locator('.msg-bubble', { hasText: `meier-${width}` }).first();
    await bubble.locator('a').waitFor({ timeout: 20000 });
    const hrefs = await bubble.locator('a').evaluateAll((l) => l.map((x) => [x.getAttribute('href'), x.target, x.rel]));
    must(JSON.stringify(hrefs) === JSON.stringify([[link, '_blank', 'noopener noreferrer']]), `${width}: only the https address is a link, in a new tab: ${JSON.stringify(hrefs)}`);
    must((await bubble.textContent()).includes('javascript:alert(1), <b>ok</b>?'), `${width}: the rest stays plain text`);
    const [tab] = await Promise.all([ctx.waitForEvent('page'), bubble.locator('a').click()]);
    await tab.waitForURL(link);
    must(true, `${width}: a tap opens the address in a new tab`);
    await tab.close();
    await page.locator(`.qcard a[href="https://example.com/price-${width}"]`).waitFor({ timeout: 20000 });
    must(true, `${width}: an address in a question is a link`);

    // the box takes several lines
    const box = page.locator('#b-thread [data-composer] textarea[name=text]');
    // read in one go: the chat is drawn again when something new comes, and a box found a moment earlier, then
    // replaced, measures 0 px (ORCH-5839)
    const boxNow = () => page.evaluate(() => { const el = document.querySelector('#b-thread [data-composer] textarea[name=text]'); return { value: el.value, height: el.getBoundingClientRect().height }; });
    const height = async () => (await boxNow()).height;
    const one = await height();
    await box.click();
    await page.keyboard.type('Compare with https://example.com/competitor first.');
    await page.keyboard.press(phone ? 'Enter' : 'Shift+Enter');
    await page.keyboard.type('Second line.');
    must((await box.inputValue()).includes('.\nSecond'), `${width}: ${phone ? 'Enter' : 'Shift+Enter'} starts a new line`);
    for (let i = 0; i < 12; i++) await page.keyboard.press(phone ? 'Enter' : 'Shift+Enter');
    const full = await height();
    must(full > one + 40 && full < 180, `${width}: the box grew from ${Math.round(one)} to ${Math.round(full)} px and stops there`);
    await box.fill('Compare with https://example.com/competitor first.\nSecond line.');
    await page.screenshot({ path: `${OUT}/chat-typing-${width}.png` });

    // send a picture and a file with it
    const pic = await page.screenshot({ clip: { x: 0, y: 0, width: 320, height: 240 } });
    await page.locator('#b-thread [data-attach]').setInputFiles([
      { name: `Foto Zürich ${width}.png`, mimeType: 'image/png', buffer: pic },
      { name: `notes-${width}.txt`, mimeType: 'text/plain', buffer: Buffer.from('the old offer\n') },
    ]);
    must((await box.inputValue()).includes('Second line.'), `${width}: the typed words stay while files are added`);
    // a slow line: while the files go up this chat says so (ORCH-5839)
    let goOn; const slow = new Promise((ok) => { goOn = ok; });
    await page.route('**/v1/phone/blobs', async (q) => { await slow; await q.continue().catch(() => {}); });
    if (phone) await page.getByRole('button', { name: 'Send' }).click();
    else { await box.click(); await page.keyboard.press('Enter'); }
    await page.locator('#b-thread [data-note]', { hasText: 'Your 2 files are going up…' }).waitFor();
    must((await box.inputValue()).includes('Second line.'), `${width}: while files go up the chat says so and keeps the words`);
    await page.screenshot({ path: `${OUT}/chat-goes-up-${width}.png` });
    goOn(); await page.unroute('**/v1/phone/blobs');
    const mine = page.locator('.msg-row.mine', { has: page.locator(`[data-name="notes-${width}.txt"]`) }).first();
    await mine.waitFor({ timeout: 20000 });
    must((await mine.locator('.thread-line-text').innerText()).includes('first.\nSecond line.'), `${width}: the line break is in the sent message${phone ? '' : ' (Enter sent it)'}`);
    // the bubble can arrive over the live connection a moment before the send's own answer empties the box
    await page.waitForFunction(() => document.querySelector('#b-thread [data-composer] [name=text]').value === '', null, { timeout: 20000 });
    const after = await boxNow();
    must(after.value === '' && Math.abs(after.height - one) < 2, `${width}: the box is empty and small again: ${JSON.stringify(after)}, before ${one} px`);
    must((await mine.locator('.thread-line-text a').getAttribute('href')) === 'https://example.com/competitor', `${width}: my own address is a link too`);

    // the picture: a preview that opens large, with Download
    const img = mine.locator('.msg-pic img');
    await img.waitFor({ timeout: 20000 });
    await img.evaluate((el) => el.decode());
    must((await img.evaluate((el) => el.naturalWidth)) === (await page.evaluate(() => 320 * devicePixelRatio)), `${width}: the sent picture has a preview`);
    // the chat had to scroll and the box was several lines high: what I sent still stands in view, down to its end
    const gap = (sel) => page.locator(sel).evaluate((el) => Math.round(el.scrollHeight - el.clientHeight - el.scrollTop));
    must((await gap('#b-thread .b-scroll')) < 5, `${width}: the chat shows the end of what I sent (${await gap('#b-thread .b-scroll')} px left below)`);
    await page.screenshot({ path: `${OUT}/chat-sent-${width}.png` });
    await mine.locator('.msg-pic').click();
    const dlg = page.locator('#picture[open]');
    await dlg.locator('img').waitFor();
    await page.screenshot({ path: `${OUT}/chat-picture-${width}.png` });
    const [d1] = await Promise.all([page.waitForEvent('download'), dlg.getByRole('button', { name: 'Download' }).click()]);
    must(d1.suggestedFilename() === `Foto Zürich ${width}.png` && fs.readFileSync(await d1.path()).equals(pic), `${width}: the picture opens large and downloads as it was sent`);
    await dlg.getByRole('button', { name: 'Close' }).click();
    await page.waitForFunction(() => !document.querySelector('#picture img').getAttribute('src') && !document.querySelector('#picture h2').textContent);
    must(true, `${width}: the closed large view keeps neither the picture nor its name`);

    // the file opens
    const [d2] = await Promise.all([page.waitForEvent('download'), mine.locator('button.msg-file').click()]);
    must(d2.suggestedFilename() === `notes-${width}.txt` && fs.readFileSync(await d2.path(), 'utf8') === 'the old offer\n', `${width}: the sent file opens`);
    must(!(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)), `${width}: no sideways scroll`);

    // a file and a picture the helper sends stand under its words and open
    await sendFile(ws, `The overview ${width}.`, `Angebot-${width}.txt`, Buffer.from('total 42\n'));
    await sendFile(ws, null, `Skizze-${width}.png`, pic);
    const theirs = page.locator('#b-thread .msg-row:not(.mine)', { hasText: `The overview ${width}.` });
    await theirs.locator('button.msg-file').waitFor({ timeout: 20000 });
    const [d3] = await Promise.all([page.waitForEvent('download'), theirs.locator('button.msg-file').click()]);
    must(d3.suggestedFilename() === `Angebot-${width}.txt` && fs.readFileSync(await d3.path(), 'utf8') === 'total 42\n', `${width}: a file the helper sent opens`);
    const sketch = page.locator('#b-thread .msg-row:not(.mine)', { has: page.locator(`.msg-pic[data-name="Skizze-${width}.png"]`) });
    await sketch.locator('img').waitFor({ timeout: 20000 });
    must((await sketch.innerText()).split(`Skizze-${width}.png`).length === 2, `${width}: a picture the helper sent has a preview, its name is said once`);
    await page.locator('#b-thread .b-scroll').evaluate((el) => { el.scrollTop = el.scrollHeight; });
    await page.screenshot({ path: `${OUT}/chat-helper-files-${width}.png` });

    // a ticket read to its end stays there when the page is drawn again (a new text comes in)
    const steps = Array.from({ length: 30 }, (_, i) => ({ text: `Step ${i + 1}`, done: false }));
    const note = (text) => wsSend(ws, { to: 'phones', type: 'text', ticket: 't_long' + width, key: 'O-2', body: { text, update: { kind: 'note', title: 'Long list ' + width }, ticket_view: { title: 'Long list ' + width, status: 'active', running: true, checklist: steps, done: 0, total: 30, history_tail: [], attachments: [] } } });
    await note('The list is ready.');
    if (phone) await page.locator('[data-back]').first().click();
    await page.locator(phone ? '#tabbar [data-tab=tickets]' : '.x-filter [data-tab=tickets]').click();
    await page.locator('[data-open-ticket]', { hasText: 'Long list ' + width }).click({ timeout: 20000 });
    await page.locator('#b-thread .msg-row', { hasText: 'The list is ready.' }).waitFor({ timeout: 20000 });
    await page.locator('#b-thread .b-scroll').evaluate((el) => { el.scrollTop = el.scrollHeight; });
    await note('One more thing.');
    await page.locator('#b-thread .msg-row', { hasText: 'One more thing.' }).waitFor({ timeout: 20000 });
    must((await gap('#b-thread .b-scroll')) < 5, `${width}: a ticket read to its end stays there when a text comes in (${await gap('#b-thread .b-scroll')} px left below)`);
    if (!phone) { await page.setViewportSize({ width: 1920, height: 1080 }); await page.screenshot({ path: `${OUT}/chat-sent-1920.png` }); }
    await ctx.close();
  }
  must(!errors.length, 'no page errors: ' + errors.join(' | '));
  await browser.close();
})();
