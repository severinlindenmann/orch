// The side menu names only the three Spaces used last (ORCH-6221): opening a Space puts it first, a long name stays on
// one line, the order is still there after a reload, and clicking Spaces shows every Space. A question in a Space that
// is not in the menu counts on the Spaces row.
const LONG = 'Sommerlager für die Kinder von Zürich und Winterthur with a long name';

module.exports = {
  name: 'Side menu: the three Spaces used last, the rest behind Spaces',
  covers: ['page:space'],
  async run({ page, open, reload, must, orch, until, shot }) {
    const make = name => JSON.parse(orch('space', 'new', name, '--json')).space.id;
    const first = make(LONG), ids = [first, make('Menu two'), make('Menu three'), make('Menu four'), make('Menu five')];
    const tid = JSON.parse(orch('ticket', 'new', 'Book the hall', '--space', ids[1], '--json')).id;
    orch('ask', tid, 'Book the hall now?', '--option', 'Book it', '--option', 'Wait');
    await open('#home');
    await until(s => (s.spaces || []).some(x => x.id === ids[4]), 'the Spaces');
    const menu = () => page.locator('.sidebar a.nav-sub-item').evaluateAll(a => a.map(x => x.getAttribute('href').replace('#space/', '')));
    const spacesRow = page.locator('.sidebar a.nav-item[href="#spaces"]');

    for (const id of [ids[3], ids[2], first]) {
      await open('#space/' + id);
      await page.locator(`.sidebar a.nav-sub-item[aria-current="page"][href="#space/${id}"]`).waitFor();
    }
    await reload();
    const want = [first, ids[2], ids[3]];
    must(JSON.stringify(await menu()) === JSON.stringify(want), 'the menu does not show the three Spaces used last, newest first: ' + (await menu()).join(', '));
    const oneLine = await page.locator(`.sidebar a.nav-sub-item[href="#space/${first}"] .nav-label`).evaluate(l => getComputedStyle(l).whiteSpace === 'nowrap' && getComputedStyle(l).textOverflow === 'ellipsis' && l.scrollWidth > l.clientWidth);
    must(oneLine, 'the long Space name is not cut off on one line');
    // "Menu two" is not in the menu, its question counts on the Spaces row
    must((await spacesRow.locator('.count').innerText()).trim() === '1', 'the Spaces row does not count what waits in a Space the menu leaves out');
    await shot('menu');

    await spacesRow.click();
    for (const id of ids) await page.locator(`#content a[href="#space/${id}"]`).first().waitFor();
  },
};
