// ORCH-4587: speak a message in the Chat box (draft E round 6, picked by the owner). With the relay on (the relay
// add-on on and connected, as Settings reads it), the microphone sits in the box next to Send. One click: the box
// becomes the recording (the sound as bars, the time, Listening, Cancel, Done); Done sends the sound to POST
// /api/voice/words (answered here as the dashboard does with the local relay stand-in) and the words land after what
// was typed, with the line under the box. Nothing is sent by itself: the person changes the words and presses Send.
// Cancel and Escape drop the recording; a failed writing-down keeps it for Try again. With the relay off (and no
// speech on this computer, as in every test browser) there is no microphone at all. The browser's fake microphone
// speaks (run.cjs starts Chromium with a fake media stream).
const SHOTS = process.env.CT_SHOTS || '';  // a folder: pictures at 1280, 1920 and 390 (for the pull request)
async function shoot(page, name) {
  if (!SHOTS) return;
  const size = page.viewportSize();
  for (const [w, h] of [[1280, 800], [1920, 1080], [390, 844]]) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${SHOTS}/${name}-${w}.png` });
  }
  await page.setViewportSize(size);
}
module.exports = {
  name: 'Chat: speak a message, check the words, then send',
  covers: ['chat.say', 'page:chat'],
  async run({ page, open, reload, act, must, until, failOk }) {
    let relayOn = false, fail = 0;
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
      if (fail > 0) { fail--; return route.fulfill({ status: 502, json: { error: 'Your words could not be written down right now; try again or type them.' } }); }
      route.fulfill({ json: { text: 'what do I still owe the accountant for October?' } });
    });
    const box = '.chat-page .composer-box', mic = `${box} [data-key="voice-box-mic"]`, panel = `${box} [data-key="voice-box"]`;
    const field = page.locator('.chat-page textarea[data-thread]');

    // relay off: the box alone, no microphone (R1.1)
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await field.waitFor();
    must(!(await page.isVisible(mic)), 'the microphone shows while the relay is off');

    // relay on: the microphone in the box, next to Send
    relayOn = true;
    await reload();
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await field.waitFor();
    await page.waitForSelector(mic, { state: 'visible', timeout: 10000 });
    const m = await page.locator(mic).boundingBox(), s = await page.locator(`${box} [data-key="send"]`).boundingBox();
    must(Math.abs(m.y + m.height / 2 - (s.y + s.height / 2)) < 4 && m.x < s.x, 'the microphone is not next to Send');
    await field.fill('Two things.');
    await shoot(page, 'chat-voice-mic');

    // speak: the box is the recording, with the time; Done writes the words into the box
    await page.click(mic);
    await page.waitForFunction(s => /Listening/.test(document.querySelector(s)?.textContent || '') && document.querySelector(s + ' .live-voice-t'), panel, { timeout: 10000 });
    must(!(await field.isVisible()), 'the text box still shows while listening');
    must((await page.locator(`${panel} [data-key="voice-box-words"]`).innerText()).includes('when you press Done'), 'the line for words after Done is missing');
    await page.waitForTimeout(1300);
    must(/0:0[1-9]/.test(await page.locator(`${panel} .live-voice-t`).innerText()), 'the time does not run');
    await shoot(page, 'chat-voice-listening');
    // the words can be hidden and shown with a click on the sound
    await page.click(`${panel} [data-key="voice-box-sound"]`);
    must((await page.locator(`${panel} [data-key="voice-box-sound"]`).getAttribute('aria-pressed')) === 'true' && !(await page.isVisible(`${panel} [data-key="voice-box-words"]`)), 'the words did not hide');
    await page.click(`${panel} [data-key="voice-box-sound"]`);
    await page.click(`${panel} [data-key="voice-box-done"]`);
    await page.waitForFunction(() => /^Two things\. what do I still owe the accountant/.test(document.querySelector('.chat-page textarea[data-thread]')?.value || ''), null, { timeout: 10000 });
    must(heard.length === 1 && heard[0].size > 0, 'the sound did not reach /api/voice/words');
    must((await page.locator('.chat-page [data-key="voice-box-hint"]').innerText()).includes('From your voice. Check the words'), 'the line under the box is missing');
    must(await page.isVisible(mic), 'the microphone is not back after Done');
    must(!(await page.locator('.chat-page .chat-log .msg, .chat-page [data-msg]').count()), 'something was sent by itself');
    await shoot(page, 'chat-voice-words');

    // Cancel drops the recording: nothing goes out, the box keeps what it had
    await page.click(mic);
    await page.waitForFunction(s => /Listening/.test(document.querySelector(s)?.textContent || ''), panel, { timeout: 10000 });
    await page.click(`${panel} [data-key="voice-box-cancel"]`);
    await page.waitForSelector(mic, { state: 'visible', timeout: 5000 });
    must(heard.length === 1, 'Cancel still sent the sound');
    // Escape drops it too
    await page.click(mic);
    await page.waitForFunction(s => /Listening/.test(document.querySelector(s)?.textContent || ''), panel, { timeout: 10000 });
    await page.keyboard.press('Escape');
    await page.waitForSelector(mic, { state: 'visible', timeout: 5000 });
    must(heard.length === 1, 'Escape still sent the sound');

    // the writing-down fails once: the recording is kept, Try again writes it down
    fail = 1;
    failOk('POST /api/voice/words');
    await page.click(mic);
    await page.waitForFunction(s => /Listening/.test(document.querySelector(s)?.textContent || ''), panel, { timeout: 10000 });
    await page.waitForTimeout(700);
    await page.click(`${panel} [data-key="voice-box-done"]`);
    await page.waitForFunction(s => /could not be written down/.test(document.querySelector(s)?.textContent || ''), panel, { timeout: 10000 });
    must((await page.locator(`${panel} [data-key="voice-box-cancel"]`).innerText()).includes('Drop it'), 'the failed state has no Drop it');
    await shoot(page, 'chat-voice-failed');
    await page.click(`${panel} [data-key="voice-box-again"]`);
    await page.waitForFunction(() => /accountant.*accountant/.test(document.querySelector('.chat-page textarea[data-thread]')?.value || ''), null, { timeout: 10000 });
    must(heard.length === 3 && heard[1].size === heard[2].size, 'Try again did not send the same recording again');

    // the person changes the words, then sends: the message is what they wrote
    await field.fill('What do I still owe the accountant for October?');
    await act('chat.say', () => page.locator(`${box} [data-key="send"]`).click());
    await until(st => (st.chat?.chats || []).some(c => c.title === 'What do I still owe the accountant for October?'), 'the spoken message in its chat');
  },
};
