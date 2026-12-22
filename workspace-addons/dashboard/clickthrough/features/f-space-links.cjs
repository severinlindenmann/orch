// ORCH-4511 (owner picked draft C): a Space's Links tab lists every link of its tickets (a link on a ticket, an evidence
// link of a step, an address in a note), one row per address with its other tickets. Files and Links have a search,
// are newest first under day headings, and order by a column on a click; the order is kept after a reload and
// "Back to newest first" brings the day headings back. Space notes fold to one line with their first words.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Spaces: Links tab, search and order by column on Files and Links',
  covers: ['page:space'],
  async run({ page, open, reload, must, orch, workspace, shot }) {
    const stamp = Date.now().toString(36);
    const sid = JSON.parse(orch('space', 'new', 'Walk links: shop search ' + stamp, '--json')).space.id;
    const a = JSON.parse(orch('ticket', 'new', 'Walk links: first shop list ' + stamp, '--space', sid, '--json')).id;
    const b = JSON.parse(orch('ticket', 'new', 'Walk links: bigger shop list ' + stamp, '--space', sid, '--json')).id;
    orch('ref', 'add', a, 'https://www.jobs.ch/de/stellenangebote/detail/walk-1');
    orch('ref', 'add', b, 'https://www.jobs.ch/de/stellenangebote/detail/walk-1');
    orch('ref', 'add', b, 'https://docs.google.com/document/d/walk-cv/edit');
    orch('ticket', 'edit', a, '--note', 'Pay check: https://lohnrechner.bfs.admin.ch/');
    orch('check', 'add', b, 'Share the list as a page');
    orch('check', 'done', b, 'c1', '--url', 'https://publish.example.ch/p/walk-list', '--summary', 'Shared');
    orch('space', 'notes', sid, 'For Mama: cleaning and kitchen jobs.\nNormal pay only.');

    await open('#space/' + sid + '/links');
    const list = page.locator('section.space-list[data-tab=links]');
    await list.waitFor();
    const rows = list.locator('.space-list-row');
    must(await rows.count() === 4, 'the Links tab does not show the four addresses once each (got ' + await rows.count() + ')');
    must(await list.locator('.rlog-day', { hasText: 'Today' }).count() === 1, 'newest first has no Today heading');
    const both = rows.filter({ hasText: 'jobs.ch/de/stellenangebote/detail/walk-1' });
    must(await both.count() === 1 && (await both.innerText()).includes('also on'), 'the address on two tickets is not one row with "also on"');
    must((await rows.filter({ hasText: 'publish.example.ch' }).innerText()).includes('Evidence of the step “Share the list as a page”'), 'the evidence link does not say its step');
    must((await rows.filter({ hasText: 'lohnrechner' }).innerText()).includes('In the note'), 'the note address does not say it came from the note');
    must((await page.locator('.space-notes-fold > summary').innerText()).includes('For Mama: cleaning and kitchen jobs.'), 'the folded notes do not show their first line');

    await shot('links', list);

    // search
    await page.getByRole('searchbox', { name: 'Search links' }).fill('docs.google');
    await page.waitForFunction(() => document.querySelectorAll('.space-list-row').length === 1);
    must((await page.locator('.space-list-count').innerText()).startsWith('1 of 4'), 'the count does not say 1 of 4 while searching');
    await page.getByRole('searchbox', { name: 'Search links' }).fill('nothing like this');
    await page.getByRole('button', { name: 'Clear' }).click();
    await page.waitForFunction(() => document.querySelectorAll('.space-list-row').length === 4);

    // order by a column: plain list, "Sorted by" line, kept after a reload; Back to newest first
    await page.locator('.space-list-head button[data-col=name]').click();
    await page.locator('.space-list-sorted').waitFor();
    must(await page.locator('.space-list .rlog-day').count() === 0, 'a list ordered by title still has day headings');
    must(await page.locator('.space-list-head button[data-col=name]').getAttribute('aria-sort') === 'ascending', 'the title head does not say ascending');
    await reload();
    await page.locator('.space-list-sorted').waitFor();
    must((await page.locator('.space-list-sorted').innerText()).includes('Sorted by title, A to Z'), 'the order is not kept after a reload');
    await shot('links-sorted', page.locator('.space-list-sorted'));
    await page.getByRole('button', { name: 'Back to newest first' }).click();
    await page.locator('.space-list .rlog-day').first().waitFor();

    // Files: a file on a ticket brings the same tools
    const dir = orch('ticket', 'artifacts-dir', a).trim().split('\n')[0];
    fs.mkdirSync(path.resolve(workspace, dir), { recursive: true });
    fs.writeFileSync(path.join(path.resolve(workspace, dir), 'walk-links-cv.pdf'), '%PDF-1.4 walk');
    await page.getByRole('tab', { name: /Files/ }).click();
    await page.waitForFunction(() => location.hash.endsWith('/files'));
    await reload();
    await page.getByRole('searchbox', { name: 'Search files' }).waitFor();
    must(await page.locator('section.space-list[data-tab=files] .space-list-row', { hasText: 'walk-links-cv.pdf' }).count() === 1, 'the ticket file is not on the Files tab');
    await shot('files', page.locator('section.space-list'));
  },
};
