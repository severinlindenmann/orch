// ORCH-6881 (owner picked look A, corner stack): notifications on the real pages. A very long pasted task is said in two
// lines with Show more and Copy; several at once stay a small pile; on every page, wide and on the phone, they stand on the
// screen and never on the message box, the bar at the bottom or the menu bar. The rest is workspace/src/orch_ui/tests/notify.cjs.
const LONG = 'Call the printer about the menu cards and ask for the thick paper, because the thin one bent last time. '.repeat(4).trim();
const SIZES = [[1280, 800], [1920, 1080], [390, 844]];

module.exports = {
  name: 'Notifications: a long text stays small and in its place on every page',
  covers: ['check.add'],
  async run({ page, open, act, must, orchAsPerson, shot, soon }) {
    const id = JSON.parse(orchAsPerson('ticket', 'new', 'Order the new menu cards', '--json')).id;
    const pile = () => page.evaluate(() => {
      const host = document.getElementById('ui-toasts'), h = host.getBoundingClientRect(), out = [];
      if (h.top < 0 || h.left < 0 || h.right > innerWidth + 1 || h.bottom > innerHeight + 1) out.push('leaves the screen');
      if (h.height > innerHeight * .4 + 2) out.push('is ' + Math.round(h.height) + ' px high');
      for (const el of document.querySelectorAll('[data-toast-clear="box"], #live-bar, #tabbar')) {
        const r = el.getBoundingClientRect();
        if (r.width && r.height && getComputedStyle(el).visibility !== 'hidden' && h.bottom > r.top + 1 && h.top < r.bottom - 1 && h.right > r.left && h.left < r.right) out.push('lies on ' + (el.id || el.className));
      }
      return out;
    });
    const fewer = n => soon(n => document.querySelectorAll('.ui-toast').length < n, n, 'the message to close after its x');
    await open('#ticket/' + id + '?tab=tasks');
    const field = page.locator('#ticket-panel-tasks').getByLabel('Add a task');
    await field.waitFor({ timeout: 8000 });
    await act('check.add', async () => { await field.fill(LONG); await field.press('Enter'); });
    const said = page.locator('.ui-toast', { hasText: 'Added:' });
    await said.waitFor({ timeout: 10000 });
    must(/^Added: Call the printer.* … .*last time\.$/.test(await said.locator('.ui-toast-title').innerText()), 'a long task is said with its start and its end');
    must((await said.boundingBox()).height < 130, 'and stays small');
    await said.getByRole('button', { name: 'Show more' }).click();
    must((await pile()).length === 0, 'opened it stays in its place: ' + await pile());
    must((await said.innerText()).includes(LONG), 'opened it says everything');
    await said.getByRole('button', { name: 'Dismiss' }).click();
    await soon(() => ![...document.querySelectorAll('.ui-toast')].some(n => n.textContent.includes('Added:')), null, 'the message to close after its x');

    const start = page.viewportSize();
    try {
      for (const [width, height] of SIZES) {
        await page.setViewportSize({ width, height });
        for (const at of ['#home', '#tickets', '#ticket/' + id, '#chat', '#settings/agent']) {
          await open(at);
          await page.mouse.move(2, 2);
          await page.evaluate(long => {
            window.orch.toast('Moved to Done', 'ok', () => {});
            window.orch.toast('Could not save the task: ' + long, 'error', null, { name: long });
          }, LONG);
          await page.waitForTimeout(400);
          const wrong = await pile();
          await shot('at-' + width + '-' + at.replace(/^#|\/.*/g, ''), null, [[width, height]]);
          must(!wrong.length, `at ${width} on ${at.split('/')[0]} the pile ${wrong.join(', ')}`);
          must(await page.locator('.ui-toast').count() === 2, `at ${width} on ${at.split('/')[0]} both show`);
          for (let n = 2; n; n--) { await page.locator('.ui-toast .ui-toast-x').first().click(); await fewer(n); }
        }
      }
    } finally { await page.setViewportSize(start); }
  },
};
