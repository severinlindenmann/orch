// ORCH-4503: speak into the New ticket box. With the relay on (the relay add-on on and connected, as Settings reads
// it), Speak sits in the box's corner; the strip says Listening with the time inside the box, so Create ticket does not
// move; Stop sends the sound to POST /api/voice/words (answered here as the dashboard does with the local relay
// stand-in) and the words land after what is typed, with the line under the box. Nothing is saved by itself; Save
// ticket keeps the words, and the ticket is in the list after a reload. With the relay off there is no Speak at all.
// The fake microphone of the browser speaks (run.cjs starts Chromium with a fake media stream).
const SHOTS = process.env.CT_SHOTS || '';  // a folder: pictures at 1280, 1920 and 390 (for the pull request)
async function shoot(page, name) {
  if (!SHOTS) return;
  const size = page.viewportSize();
  for (const [w, h] of [[1280, 800], [1920, 1080], [390, 844]]) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(250);
    await page.screenshot({ path: `${SHOTS}/${name}-${w}.png` });
  }
  await page.setViewportSize(size);
}
module.exports = {
  name: 'New ticket: speak what needs doing',
  covers: ['ticket.new', 'page:new'],
  async run({ page, open, reload, act, must, text, failOk }) {
    let relayOn = false, broken = false;
    const heard = [];
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch(), st = await res.json();
      const relay = { name: 'relay', label: 'Relay', active: relayOn, detail: relayOn ? { connected: true, address: 'https://relay.example', workspaces: [] } : null };
      st.settings = { ...(st.settings || {}), addons: [...((st.settings || {}).addons || []).filter(a => a.name !== 'relay'), relay] };
      route.fulfill({ response: res, json: st });
    });
    await page.route('**/api/voice/words', async route => {
      const r = route.request(), kind = (r.headers()['content-type'] || '').split(';')[0];
      heard.push({ kind, size: (r.postDataBuffer() || Buffer.alloc(0)).length });
      if (!/^audio\/(webm|ogg|mp4|m4a|wav)$/.test(kind) || !heard[heard.length - 1].size) return route.fulfill({ status: 415, contentType: 'text/plain', body: 'no' });
      if (broken) return route.fulfill({ status: 502, contentType: 'text/plain', body: 'Your words could not be written down right now; try again or type them.' });
      route.fulfill({ json: { text: 'list every job application with the day it was sent.' } });
    });
    const form = '.new-ticket-page', mic = `${form} [data-key="voice-field-mic"]`, strip = `${form} [data-key="voice-field-strip"]`;
    const box = page.locator(form).getByPlaceholder(/What should the helper do/);

    // relay off: the box alone, no microphone, no hint (R1.1)
    await open('#new');
    await box.waitFor();
    must(!(await page.$(mic)), 'Speak shows while the relay is off');

    // relay on: Speak in the box's corner
    relayOn = true;
    await reload();
    await box.waitFor();
    await page.waitForSelector(mic, { timeout: 10000 });
    const b = await box.boundingBox(), m = await page.locator(mic).boundingBox();
    must(m.x > b.x + b.width / 2 && m.y > b.y && m.y + m.height <= b.y + b.height + 1, 'Speak is not in the bottom right corner of the box');
    await box.fill('In the space Job Bewerbungen:');
    await shoot(page, 'new-ticket-voice-speak');
    const saveAt = (await page.getByRole('button', { name: 'Create ticket' }).boundingBox()).y;
    await page.click(mic);
    await page.waitForFunction(s => /Listening \d:\d\d/.test(document.querySelector(s)?.textContent || ''), strip, { timeout: 10000 });
    must(!(await page.isVisible(mic)), 'Speak still shows while listening');
    must(Math.abs((await page.getByRole('button', { name: 'Create ticket' }).boundingBox()).y - saveAt) < 2, 'Create ticket moved while listening');
    await page.waitForTimeout(1300);
    await shoot(page, 'new-ticket-voice-listening');
    await page.click(`${strip} [data-key="voice-field-stop"]`);
    await page.waitForFunction(() => /Job Bewerbungen: list every job application/.test(document.querySelector('.new-ticket-page .new-ticket-text')?.value || ''), null, { timeout: 10000 });
    must(heard.length === 1 && heard[0].size > 0, 'the sound did not reach /api/voice/words');
    must((await text()).includes('From your voice. Check the words, change what is wrong, then save or start.'), 'the line under the box is missing');
    must(/new-ticket|#new/.test(await page.evaluate(() => location.hash)), 'the page left #new by itself: nothing may be saved by itself');
    await shoot(page, 'new-ticket-voice-words');

    // ORCH-7056: whoever reads the words knows that they were spoken
    must((await box.inputValue()).endsWith('\n\n(Voice transcript: some words may be misheard.)'), 'the words do not say that they are a transcript');

    // ORCH-7056: words that could not be written down are not lost: Try again sends the same recording once more
    broken = true;
    failOk('POST /api/voice/words');
    await page.click(mic);
    await page.waitForFunction(s => /Listening \d:\d\d/.test(document.querySelector(s)?.textContent || ''), strip, { timeout: 10000 });
    await page.waitForTimeout(1300);
    await page.click(`${strip} [data-key="voice-field-stop"]`);
    const again = `${form} [data-key="voice-field-again"]`;
    await page.waitForSelector(again, { timeout: 10000 });
    await shoot(page, 'new-ticket-voice-again');
    broken = false;
    await page.click(again);
    await page.waitForFunction(() => (document.querySelector('.new-ticket-page .new-ticket-text')?.value.match(/list every job application/g) || []).length === 2, null, { timeout: 10000 });
    must(heard.length === 3 && heard[1].size === heard[2].size, 'Try again did not send the same recording');
    must((await box.inputValue()).split('(Voice transcript').length === 2, 'the transcript line stands there twice');

    // Cancel drops the recording: nothing is sent, the box keeps what it had
    await page.click(mic);
    await page.waitForFunction(s => /Listening/.test(document.querySelector(s)?.textContent || ''), strip, { timeout: 10000 });
    await page.click(`${strip} [data-key="voice-field-cancel"]`);
    await page.waitForSelector(mic, { timeout: 5000 });
    must(heard.length === 3, 'Cancel still sent the sound');

    await act('ticket.new', () => page.getByRole('button', { name: 'Create ticket' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 15000 });
    await open('#tickets');
    await reload();
    must((await text()).includes('Job Bewerbungen'), 'the spoken ticket is not in the list after a reload');
  },
};
