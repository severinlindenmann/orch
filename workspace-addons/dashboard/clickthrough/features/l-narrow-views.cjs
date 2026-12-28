// Narrow windows: a state word in Settings stays whole on a phone (#5780).
module.exports = {
  name: 'Narrow windows: Connected stays one word in Settings',
  covers: ['page:settings/addons'],
  async run({ page, open, orchAsPerson, addonOff, standins, until, must, reload, shot }) {
    const p = standins.publish, was = page.viewportSize(), problems = [];
    orchAsPerson('addon', 'add', 'publish', '--yes');
    orchAsPerson('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
    try {
      await open('#home');
      await until(s => (s.addons || []).some(a => a.name === 'publish'), 'Publish turned on');
      await reload();
      for (const width of [320, 390, 1280]) {
        await page.setViewportSize({ width, height: 844 });
        await open('#settings/addons/publish');
        const word = page.locator('[data-key="addon-detail-status"]');
        await word.waitFor({ timeout: 20000 });
        const seen = await word.evaluate(e => {
          const r = document.createRange(); r.selectNodeContents(e);
          return { text: e.innerText.trim(), lines: r.getClientRects().length, wide: document.documentElement.scrollWidth - innerWidth };
        });
        if (seen.text !== 'Connected' || seen.lines !== 1) problems.push(`${width} px: "${seen.text}" stands on ${seen.lines} lines`);
        if (seen.wide > 0) problems.push(`${width} px: Settings scrolls sideways by ${seen.wide} px`);
      }
      await shot('publish-connected');
    } finally {
      await page.setViewportSize(was);
      await addonOff('publish');
    }
    must(!problems.length, problems.join('\n'));
  },
};
