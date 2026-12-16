// Connection speed chip (ORCH-3592): Settings > About & updates > Debug turns it on for this browser; the top bar
// shows a dot and a real delay, a click opens the details (one sentence why, delay split, last page load, data,
// connection, Details, Copy for a problem report); a reload keeps it on; off hides it and the pings stop.
module.exports = {
  name: 'Connection speed chip: Debug switch, chip and its details',
  covers: ['page:settings/about'],
  async run({ page, open, reload, must }) {
    const pings = [];
    page.on('request', r => { if (new URL(r.url()).pathname === '/api/ping') pings.push(Date.now()); });
    await open('#settings/about');
    const sw = page.locator('[data-key="settings-switch-speed"]');
    await sw.waitFor({ timeout: 30000 });
    must((await sw.getAttribute('aria-checked')) === 'false', 'the speed switch starts on');
    const chip = page.locator('#speed-chip');
    must(await chip.isHidden(), 'the speed chip shows while the switch is off');
    must(pings.length === 0, 'the page pinged while the switch is off');
    await sw.click();
    await page.waitForFunction(() => /\d+ ms|\d\.\d s/.test(document.querySelector('#speed-chip summary')?.textContent || ''), null, { timeout: 15000 });
    must(await chip.isVisible(), 'the speed chip does not show after the switch is on');
    must((await sw.getAttribute('aria-checked')) === 'true', 'the switch did not flip');
    await chip.locator(':scope > summary').click();
    const pop = chip.locator('.speed-pop');
    await pop.waitFor({ state: 'visible', timeout: 5000 });
    const words = await pop.innerText();
    for (const want of ['Delay', 'on the way', 'workspace', 'Last page load', 'files', 'Data since opened', 'received', 'sent', 'Connection', 'This computer', 'Copy for a problem report'])
      must(words.includes(want), 'the speed details miss "' + want + '"');
    await pop.getByText('Details', { exact: true }).click();
    must((await pop.innerText()).includes('Slowest answer, last minute'), 'Details does not open');
    await page.keyboard.press('Escape');
    await reload();
    await page.waitForFunction(() => !document.getElementById('speed-chip')?.hidden, null, { timeout: 15000 });
    await open('#settings/about');
    await sw.waitFor({ timeout: 30000 });
    must((await sw.getAttribute('aria-checked')) === 'true', 'the speed switch did not stay on after a reload');
    await sw.click();
    await page.waitForFunction(() => document.getElementById('speed-chip')?.hidden === true, null, { timeout: 5000 });
    const off = pings.length;
    await page.waitForTimeout(6000);
    must(pings.length === off, 'the page still pings after the switch is off');
  },
};
