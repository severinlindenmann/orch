// Signed-in sites on the Browser page (ORCH-4537): forget one sign-in with one click, then all of them after one more
// look. A click-through keeps no real browser signed in, so the two calls of the list are answered here; the server
// (test_browseview.py) and the real browser (the add-on's test_signins.py) are proven in tests.
module.exports = {
  name: 'Browser page: the signed-in sites, forget one, then all',
  covers: [],  // an add-on's page is no feature of the catalogue
  async run({ page, open, must, addonOn, addonOff, until, shot }) {
    await open('#home');
    await addonOn('browse');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'browser'), 'the Browser tab');
    let sites = ['google.com', 'partner-portal.example'];
    const sent = [];
    await page.route('**/api/browse/signins', route => {
      const req = route.request();
      if (req.method() === 'POST') {
        const body = req.postDataJSON();
        sent.push(body);
        sites = body.all ? [] : sites.filter(s => s !== body.site);
      }
      const doc = req.method() === 'POST' ? { sites } : { on: true, shared: true, sites };
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify(doc) });
    });
    try {
      await open('#addon/browse');
      const card = page.locator('[data-key="browse-signins"]');
      await card.getByText('google.com').waitFor({ timeout: 30000 });
      if (shot) await shot('list');
      await card.getByRole('button', { name: 'Forget sign-in for google.com' }).click();
      await card.getByText('google.com').waitFor({ state: 'detached', timeout: 10000 });
      must(await card.getByText('partner-portal.example').count(), 'forgetting one site took another');
      await card.getByRole('button', { name: 'Forget all' }).click();
      await card.getByText('You would sign in again on every site.').waitFor();
      must(sent.length === 1, 'Forget all did not ask first');
      await card.getByRole('button', { name: 'Forget all' }).click();
      await card.getByText('No sign-in kept').waitFor({ timeout: 10000 });
      must(JSON.stringify(sent[1]) === JSON.stringify({ site: '', all: true }), 'Forget all did not ask for all: ' + JSON.stringify(sent));
    } finally {
      await page.unroute('**/api/browse/signins');
      await addonOff('browse');
    }
  },
};
