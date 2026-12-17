// The workspace switcher after a sign-in through the relay (ORCH-4249): one list of all the person's workspaces (the
// relay's list, this computer and the saved places, each workspace once), the find field from 7 rows on, the marks that
// say where a row comes from, rows that are offline or have no address shown but not clickable, the not secure
// explanation, "All my workspaces", and a menu that scrolls inside at phone width. The relay's list is stood in at
// /api/places (the server's own answer is tested in tests/test_relaylogin.py).
module.exports = {
  name: 'Workspace switcher: one list with the relay workspaces, find, source marks and rows that cannot be opened',
  covers: ['page:home'],
  async run({ page, open, must }) {
    const R = (id, name, extra) => Object.assign({ id, name, icon: null, color: null, current: false, dashboard_url: null, online: true, last_seen: null, web_app: false }, extra);
    const relay = [
      R('ws_here', 'Kitchen', { current: true, color: 'teal', dashboard_url: 'https://kitchen.example.org' }),
      R('ws_fern', 'Fernscout', { color: 'cyan', dashboard_url: 'https://fs.office.example.ch' }),
      R('ws_mgmt', 'Management', { color: 'amber', dashboard_url: 'https://mgmt.example.org' }),
      R('ws_demo', 'Demo dashboard', { color: 'green', dashboard_url: 'https://demo.example.org' }),
      R('ws_pers', 'Personal', { color: 'violet', online: false, dashboard_url: 'https://me.example.org' }),
      R('ws_pub', 'Publish site', { color: 'indigo' }),
      R('ws_lab', 'Lab', { color: 'red', dashboard_url: 'https://lab.example.org' }),
    ];
    await page.route('**/api/places', route => route.fulfill({ json: { relay, relay_name: 'relay.example.org', relay_url: 'https://relay.example.org', computer: 'mac-studio' } }));
    // Saved: Fernscout (the same address: joins the relay row, one row), a plain http address (not secure), and a place this browser only knows
    await open('#home');
    await page.evaluate(() => {
      const P = window.OrchPlaces, t = Date.now();
      P.save(null, P.tidy([
        { id: 'fernscout001', url: 'https://fs.office.example.ch', kind: 'workspace', name: 'Fernscout saved', changed: t },
        { id: 'notebook0001', url: 'http://nb.example.org:8790', kind: 'workspace', name: 'Notebook', changed: t },
      ], t), t);
    });
    await page.reload();
    const box = page.getByTestId('ws-switch');
    const menu = page.getByTestId('ws-menu');
    await box.click();
    await menu.waitFor();
    await menu.getByRole('group', { name: 'Your workspaces' }).waitFor();
    const rows = menu.getByTestId('ws-item');
    must(await rows.count() === 8, 'the list is not 7 relay rows plus the not secure saved one, each once (' + await rows.count() + ')');
    must(await menu.getByText('Fernscout', { exact: true }).count() === 1, 'Fernscout is listed more than once');
    must(await rows.first().getAttribute('aria-current') === 'true' && /Kitchen/.test(await rows.first().innerText()), 'the current workspace is not first');

    // each row says where it comes from, in words (title and spoken name), not by a picture alone
    const fern = rows.filter({ hasText: 'Fernscout' });
    must(await fern.locator('[aria-label="From your relay"]').count() === 1 && await fern.locator('[aria-label="Saved in this browser"]').count() === 1, 'Fernscout does not say it is from the relay and saved');
    must((await fern.locator('[aria-label="From your relay"]').getAttribute('title')) === 'From your relay', 'a source mark has no title');
    must(await fern.getAttribute('href') === 'https://fs.office.example.ch', 'the https address is not the way in');

    // offline and without an address: shown with the reason, not links
    const off = rows.filter({ hasText: 'Personal' });
    must(/Offline/.test(await off.innerText()) && await off.getAttribute('href') === null && await off.getAttribute('aria-disabled') === 'true', 'an offline workspace is a link or does not say Offline');
    const none = rows.filter({ hasText: 'Publish site' });
    must(/Address not set/.test(await none.innerText()) && await none.getAttribute('href') === null, 'a workspace without an address does not say so or is a link');

    // not secure: marked and explained
    const plain = rows.filter({ hasText: 'Notebook' });
    must((await plain.locator('.badge.attn').getAttribute('title')) === 'This address is not encrypted (http). Others on the network could read it.', 'the not secure mark does not explain itself');

    // find (7 rows or more): narrows the list, says when nothing fits, the + opens Add place
    const find = menu.getByRole('searchbox', { name: 'Find a workspace' });
    await find.fill('fern');
    must(await menu.locator('.sw-row:not([hidden])').count() === 1, 'find "fern" did not narrow the list to one row');
    await find.fill('zzz');
    await menu.getByText('Nothing found.').waitFor();
    await find.fill('');
    must(await menu.locator('.sw-row:not([hidden])').count() === 8 && !(await menu.getByText('Nothing found.').isVisible()), 'clearing find did not bring the list back');
    await menu.getByRole('button', { name: 'Add place' }).click();
    await menu.getByLabel('Address').waitFor();
    await menu.getByRole('button', { name: 'Cancel' }).click();
    must(await menu.getByRole('link', { name: 'All my workspaces' }).getAttribute('href') === 'https://relay.example.org/login', 'All my workspaces does not open the relay');

    // phone width: the menu is capped and scrolls inside, so the main menu below it stays on the first screen
    await page.keyboard.press('Escape');
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await page.locator('.sidebar').evaluate(e => e.setAttribute('data-open', 'true'));  // the side menu, as after a tap on More
    await box.click();
    await menu.waitFor();
    const size = await menu.evaluate(m => ({ h: m.getBoundingClientRect().height, scrolls: m.scrollHeight > m.clientHeight, vh: innerHeight }));
    must(size.h <= size.vh * 0.41 && size.scrolls, 'the menu at phone width is not capped and scrolling (' + JSON.stringify(size) + ')');
    await page.setViewportSize({ width: 1280, height: 800 });
  },
};
