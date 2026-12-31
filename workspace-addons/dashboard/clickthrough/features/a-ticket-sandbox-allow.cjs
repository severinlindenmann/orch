// ORCH-4383 (owner picked look A): the sandbox stopped the helper at a folder and an address. Both stand on one card at
// the top of the ticket. A folder that is not there offers Check again; Allow for this ticket on the address moves it to
// "Allowed for this ticket", also after a reload; Take back ends it. Review answers the same question. The helper itself cannot allow anything.
// ORCH-6767: from the keyboard. Enter twice on a slow line sends one answer, and the keyboard stays with the card: on the
// next button, else on the heading. Someone who is not the owner reads on the card why its buttons are grey.
const { LEGACY } = require('./m-owner-only.cjs');

module.exports = {
  name: 'Ticket: Allow for this ticket, Take back',
  covers: ['answer', 'answer.take_back', 'review.answer'],
  async run({ page, open, reload, act, until, must, orch, orchAsPerson, shot, python, workspace }) {
    const id = JSON.parse(orchAsPerson('ticket', 'new', 'Add photos of the new shop', '--json')).id;
    orchAsPerson('config', 'set', 'sandbox.network', 'list');
    orchAsPerson('config', 'set', 'sandbox.mode', 'on');
    try {
      orch('ask', id, 'Two photos of the new shop for the first page.', '--folder', '~/No such folder/Shop photos');
      orch('ask', id, 'The shop keeps its cover pictures there.', '--address', 'photos.example.com');
      let refused = false;
      try { orch('answer', id, 'q2', 'Allow for this ticket', '--via', 'dashboard', '--by', 'human:anna'); } catch (_) { refused = true; }
      must(refused, 'a helper cannot answer it, whatever name it gives');

      await open('#ticket/' + id);
      const card = page.locator(`section[data-key="sandbox-ask-${id}"]`);
      await card.waitFor({ timeout: 20000 });
      must(/May your helper use these for this ticket\?/.test(await card.innerText()), 'one card asks for both');
      const folder = card.locator('[data-key="sandbox-q1"]'), address = card.locator('[data-key="sandbox-q2"]');
      must(/can’t find this folder/.test(await folder.innerText()), 'the folder that is not there says so');
      await shot('asked', null, [[1280, 900], [1920, 1080], [390, 844]]);
      await folder.getByRole('button', { name: 'Check again' }).click();
      must(await folder.getByRole('button', { name: 'Allow for this ticket' }).count() === 0, 'a missing folder cannot be allowed');
      const hasKeyboard = async (locator, msg) => {
        await locator.waitFor({ timeout: 15000 });
        await page.waitForFunction(el => el === document.activeElement, await locator.elementHandle(), { timeout: 5000 })
          .catch(() => must(false, msg));
      };
      const allow = address.getByRole('button', { name: 'Allow for this ticket' });
      await folder.getByRole('button', { name: 'Don’t allow' }).focus();
      await act('answer', () => page.keyboard.press('Enter'));
      await folder.waitFor({ state: 'detached', timeout: 15000 });
      await hasKeyboard(allow, 'after Don’t allow the keyboard is on the next button');

      let sent = 0;
      await page.route('**/api/act', async route => { sent++; await new Promise(done => setTimeout(done, 1500)); await route.continue(); });
      await page.waitForTimeout(1200);  // Enter answers nothing for a second after the keyboard moved (the unit test)
      await act('answer', async () => {
        await page.keyboard.press('Enter');
        await page.waitForTimeout(300);
        await page.keyboard.press('Enter');
      });
      await page.getByText('Allowed for this ticket').first().waitFor({ timeout: 15000 });
      must(sent === 1, `Enter twice sent ${sent} answers`);
      must(await page.getByText('is already answered').count() === 0, 'no refusal for the second Enter');
      await page.unroute('**/api/act');
      await hasKeyboard(page.getByRole('heading', { name: 'Allowed for this ticket' }), 'after the last Allow the keyboard is on the heading');
      const held = page.locator(`[data-key="sandbox-allowed-${id}"]`);
      await held.waitFor({ timeout: 15000 });
      await card.waitFor({ state: 'detached', timeout: 15000 });
      await reload();
      await held.waitFor({ timeout: 20000 });
      // ORCH-6781: with the sandbox off nothing is closed, so the list is not there; on again it stands as before
      orchAsPerson('config', 'set', 'sandbox.mode', 'off');
      await reload();
      await page.locator(`[data-key="ticket-page-${id}"]`).waitFor({ timeout: 20000 });
      const gone = await held.waitFor({ state: 'detached', timeout: 15000 }).then(() => true, () => false);
      await shot('sandbox-off', null, [[1280, 900], [390, 844]]);
      must(gone, 'with the sandbox off the ticket still says what is allowed');
      orchAsPerson('config', 'set', 'sandbox.mode', 'on');
      await reload();
      await held.waitFor({ timeout: 20000 });
      must(/photos\.example\.com/.test(await held.innerText()), 'what is allowed stands after a reload');
      await shot('allowed', null, [[1280, 900], [1920, 1080], [390, 844]]);
      await held.getByRole('button', { name: 'Take back' }).focus();
      await act('answer.take_back', () => page.keyboard.press('Enter'));
      await held.waitFor({ state: 'detached', timeout: 15000 });
      await hasKeyboard(page.locator('.ticket-page h1'), 'after Take back the keyboard is on the ticket’s heading');
      await reload();
      await page.locator(`[data-key="ticket-page-${id}"]`).waitFor({ timeout: 20000 });
      must(await held.count() === 0, 'taken back stays taken back');

      orch('ask', id, 'The voucher pictures are there.', '--address', 'cards.example.com');
      const review = 'core:q:' + id + ':q3';
      await until(s => (s.review?.cards || []).some(c => c.id === review), 'the question is on Review', 120);
      await open('#review?card=' + encodeURIComponent(review));
      const swipe = page.locator('.swipe-card:not([aria-hidden])').first();
      await swipe.getByText('cards.example.com').first().waitFor({ timeout: 20000 });
      await shot('review', null, [[1280, 900], [1920, 1080], [390, 844]]);
      await act('review.answer', async () => {
        await swipe.getByText('Allow for this ticket').first().click();
        await page.getByRole('button', { name: /Use Allow for this ticket/ }).click();
      });
      await open('#ticket/' + id);
      await held.waitFor({ timeout: 20000 });
      must(/cards\.example\.com/.test(await held.innerText()), 'allowed on Review, it stands on the ticket');

      orch('ask', id, 'The price list is there.', '--address', 'prices.example.com');
      const base = new URL(page.url()).origin, ctx = page.context(), cookies = await ctx.cookies();
      const secret = await page.evaluate(() => localStorage.getItem('orch_page_secret'));
      try {
        const old = JSON.parse(python(LEGACY, workspace));
        await ctx.clearCookies();
        await ctx.addCookies([{ name: old.name, value: old.cookie, url: base }]);
        await page.evaluate(v => { localStorage.setItem('orch_page_secret', v); sessionStorage.removeItem('orch_page_secret'); }, old.page);
        await reload();
        await card.getByText('Only the owner can answer this. Ask the owner.').waitFor({ timeout: 20000 });
        await held.getByText('Only the owner can take this back. Ask the owner.').waitFor({ timeout: 20000 });
        must(await card.getByRole('button', { name: 'Allow for this ticket' }).isDisabled(), 'the button is grey for Clara');
        await shot('not-the-owner', card, [[1280, 900], [1920, 1080], [390, 844]]);
      } finally {
        await ctx.clearCookies();
        await ctx.addCookies(cookies);
        await page.evaluate(v => localStorage.setItem('orch_page_secret', v || ''), secret);
        await reload();
      }
    } finally {
      orchAsPerson('config', 'set', 'sandbox.mode', 'off');
      orchAsPerson('config', 'set', 'sandbox.network', 'open');
    }
  },
};
