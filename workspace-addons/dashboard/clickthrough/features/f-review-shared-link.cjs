// ORCH-2765 (report from a workspace, 2 Dec): a review card for a page this workspace shared (orch publish file, then
// orch ask --link --open <the whole link>) must open that page. The ticket keeps the link without its key (#k=…,
// R5.1); before, Open went to that keyless address and the page could not be read. Now the card's Open and its Link
// line carry the whole link again, also after a reload, while the ticket file still holds no key.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Review: a shared page card opens with the whole link',
  covers: ['page:review'],
  async run({ page, open, reload, must, orch, orchAsPerson, standins, home, workspace, until, addonOff, shot }) {
    const p = standins.publish;
    await open('#home');   // a page first: the clean-up below asks it whether Publish is off again
    orch('addon', 'add', 'publish', '--yes');
    try {
      orch('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
      // In the workspace: a file under a dot folder (the test home is ~/.orch-test/...) is left out by name (ORCH-4024).
      const file = path.join(workspace, 'page-review.html');
      fs.writeFileSync(file, '<!doctype html><title>Page review</title><p>Spring offer</p>\n');
      const shared = JSON.parse(orch('publish', 'file', file, '--json'));
      const link = String(shared.link || '');
      must(/\/f\/[A-Za-z0-9_-]+#k=[A-Za-z0-9_-]{16,}$/.test(link), 'orch publish file gave no link with a key: ' + link);
      const tid = JSON.parse(orchAsPerson('ticket', 'new', 'Spring page', '--json')).id;
      orch('ask', tid, 'Is the spring page ready to go out?', '--link', 'Spring page review', '--open', link,
        '--then', 'The page goes out to the customers.');
      const raw = fs.readFileSync(path.join(workspace, '.orch', 'tickets', tid + '.json'), 'utf8');
      const key = link.split('#k=')[1];
      must(!raw.includes(key), 'the ticket file holds the key of the shared link');

      await until(s => (s.review?.cards || []).some(c => c.ticket === tid), 'the review card is on the page');
      const card = () => page.locator('.swipe-card:not(.under):not(.under2)', { hasText: 'Spring page review' }).first();
      const shown = async () => {
        await open('#review?card=' + encodeURIComponent('core:q:' + tid + ':q1'));
        await page.locator('.swipe-card:not(.under):not(.under2)').first().waitFor();
        if (!(await card().count())) {
          if (await page.locator('.review-side [data-review-more="all"]').count()) await page.locator('.review-side [data-review-more="all"]').click();
          await page.locator('.review-side').getByText(/Spring page/).first().click();
        }
        await card().waitFor();
      };
      const openerOf = () => card().locator('a.btn[target="_blank"], .swipe-more a.menu-item[target="_blank"]').first();
      const check = async (when) => {
        // the card's Open button (a link card says "See the changes"): the one button that opens a new tab; the
        // focused review (on by default since ORCH-2408) keeps it in the card's More menu
        const opener = openerOf();
        await opener.waitFor({ state: 'attached', timeout: 15000 });
        const href = await opener.getAttribute('href');
        must(href === link, `${when}: Open goes to ${href}, not the whole shared link`);
        must((await card().innerText()).includes(link), `${when}: the Link line does not show the whole link to copy`);
        const line = card().locator('a:not(.btn)', { hasText: 'f/' }).first();
        if (await line.count()) must((await line.getAttribute('href')) === link, `${when}: the Link line goes to ${await line.getAttribute('href')}`);
      };
      await shown();
      await check('first load');
      // pressing Open opens a new tab at the whole link, the # part included
      if (await card().locator('.swipe-more > summary').count()) await card().locator('.swipe-more > summary').click();
      const [tab] = await Promise.all([page.context().waitForEvent('page'), openerOf().click()]);
      await tab.waitForLoadState('domcontentloaded').catch(() => {});
      must(tab.url() === link, 'Open opened ' + tab.url() + ', not the whole shared link');
      await tab.close();
      await shot('card', card());
      await reload();
      await shown();
      await check('after a reload');
      must(!fs.readFileSync(path.join(workspace, '.orch', 'tickets', tid + '.json'), 'utf8').includes(key), 'the ticket file got the key');
    } finally {
      await addonOff('publish');   // off again, as the next click-through expects
    }
  },
};
