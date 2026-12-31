// ORCH-4898: the first day. A workspace with no ticket and a helper that never signed in shows "Start here" on Home:
// Sign in opens orch's own sign-in window, the step is then done, New ticket writes the first ticket, and the card is
// gone, also after a reload. The demo's tickets are set aside for the walk and put back at the end.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Home: Start here until the first ticket exists',
  covers: ['page:home', 'logins.status', 'logins.code', 'ticket.new'],
  async run({ page, base, home, workspace, open, reload, act, must, orch, orchAsPerson, until, shot }) {
    const tickets = path.join(workspace, '.orch', 'tickets'), aside = path.join(workspace, '.orch', 'tickets-aside');
    const card = page.locator('[data-key="start-here"]');
    const filled = () => page.locator('main .btn.primary:visible').allInnerTexts();
    await page.context().route(u => !u.href.startsWith(base + '/'), r => r.abort());  // the sign-in link is never loaded
    // a built-in helper tool (its stand-in program) that never signed in here
    const agents = JSON.parse(orch('logins', '--json')).items.filter(i => i.helper && i.renew);
    must(agents.length, 'no stand-in helper tool with a sign-in');
    const pick = agents.find(i => i.worked === false) || agents[0];  // another walk may have done a sign-in before
    const word = pick.worked === false ? 'Sign in' : 'Renew';
    const tool = pick.helper, mark = path.join(home, `standin-logged-in-${tool}`);
    const signedIn = fs.existsSync(mark) ? fs.readFileSync(mark) : null;
    fs.renameSync(tickets, aside);
    fs.mkdirSync(tickets);
    try {
      if (signedIn) fs.unlinkSync(mark);
      orchAsPerson('config', 'agent', tool);
      orch('logins');
      await open('#home');
      await until(s => !s.tickets.length && (s.logins?.items || []).some(i => i.chosen && i.helper === tool && i.state === 'renew'), 'no ticket and a helper that is not signed in');
      await reload();
      await card.waitFor({ timeout: 20000 });
      const first = await card.innerText();
      must(/1 of 3 done/.test(first) && /orch is set up in/.test(first) && /Write your first ticket/.test(first), `the three steps are not there: ${first}`);
      const blocked = page.locator('[data-key="blocked"]');
      must(!(await blocked.count()), 'the sign-in is said a second time in Blocked now: ' + (await blocked.allInnerTexts()).join(' '));
      must((await filled()).join() === word, `not one filled button, ${word}: ${await filled()}`);
      for (const [width, height] of [[1280, 800], [390, 844]]) {
        await page.setViewportSize({ width, height });
        const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
        must(wide <= 0, `the page scrolls sideways at ${width}`);
        const cut = await card.locator('.short-fact').evaluateAll(els => els.filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent));
        must(!cut.length, `words cut off at ${width}: ${cut}`);
      }
      await page.setViewportSize({ width: 1280, height: 900 });
      await shot('not-signed-in');

      await act('logins.renew', () => card.getByRole('button', { name: new RegExp('^' + word) }).click());
      const dlg = page.locator('dialog[open]');
      const link = dlg.getByRole('link', { name: 'Open the sign-in page' });
      await link.waitFor({ timeout: 30000 });
      await page.evaluate(() => document.addEventListener('click', e => { if (e.target.closest('a[target=_blank]')) e.preventDefault(); }, true));
      await link.click();
      await dlg.locator('input').fill('standin-code-4898');
      await act('logins.code', () => dlg.getByRole('button', { name: 'Continue' }).click());
      await dlg.getByRole('button', { name: 'Done' }).click({ timeout: 60000 });
      orch('logins');
      await until(s => (s.logins?.items || []).some(i => i.chosen && i.helper === tool && i.state === 'works'), 'the helper signed in');
      await reload();
      await card.getByText('2 of 3 done').waitFor({ timeout: 20000 });
      must((await filled()).join() === 'New ticket', `not one filled button, New ticket: ${await filled()}`);
      await shot('signed-in');

      await card.getByRole('button', { name: 'New ticket' }).click();
      await page.waitForFunction(() => location.hash === '#new');
      const form = page.locator('.new-ticket-page');
      await form.getByPlaceholder(/What should the helper do/).fill('Write the welcome note');
      await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click());
      await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 15000 });
      await open('#home');
      await reload();
      await page.locator('[data-key="needs-card"]').waitFor({ timeout: 20000 });
      must(!(await card.count()), 'Start here is still there after the first ticket');
    } finally {
      orchAsPerson('config', 'agent', 'standin');
      fs.rmSync(tickets, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
      fs.renameSync(aside, tickets);
      if (signedIn) fs.writeFileSync(mark, signedIn); else fs.rmSync(mark, { force: true });
      orch('logins');
      await until(s => s.tickets.length > 1, 'the demo tickets back');
    }
  },
};
