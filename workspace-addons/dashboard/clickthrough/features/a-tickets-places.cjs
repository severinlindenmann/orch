// ORCH-4985 (owner picked A on ORCH-4961): the Tickets list shows what is built, not started and waiting. The chips carry
// the number of tickets a click shows; Built, waits for the merge is folded and its number is the Queue tab's; a broken
// pull request stands apart; Waiting is one folded line per reason, and a wait that cannot end says so until the ticket
// in Backlog moves to To do. Pictures at 1280, 1920 and 390 with --out.
const PUT = `import sys, json
from pathlib import Path
from orch import tickets as c
r = Path.cwd()
for title, status, pull, wait, days in json.loads(sys.argv[1]):
    t = c.create(r, title, by="human:Test")
    p = r / ".orch" / "tickets" / (t["id"] + ".json")
    d = json.loads(p.read_text(encoding="utf-8"))
    d["status"] = status
    if pull:
        d["refs"] = [{"kind": "github-pr", "url": "https://github.com/standin/lunch/pull/" + str(pull[0]), "status": pull[1]}]
    if wait:
        d["waiting_on"] = wait
    if days:
        d["updated_at"] = d["created_at"] = "2026-01-05T09:00:00Z"
        d["history"] = []
    p.write_text(json.dumps(d), encoding="utf-8")
    print(d["key"], d["id"])
`;
module.exports = {
  name: 'Tickets: the list shows what is built, not started and waiting, with numbers',
  covers: ['page:tickets'],
  async run({ page, open, reload, must, orchAsPerson, python, shot }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    const put = rows => python(PUT, JSON.stringify(rows)).trim().split('\n').map(l => l.split(' '));
    const hold = { kind: 'external', ref: 'Too busy: This computer load_per_core 1.5', hold: 'watcher' };
    const [[backlogKey, backlog]] = put([['Places: pick the greeting', 'open', null, null, 0]]);
    const ids = put([
      ['Places: built one', 'ready', [901, 'draft'], null, 0], ['Places: built two', 'review', [902, 'checks running'], null, 0],
      ['Places: broken one', 'ready', [903, 'checks failed'], null, 0], ['Places: not started', 'ready', null, null, 0],
      ['Places: print the greeting', 'waiting', null, { kind: 'ticket', ref: backlogKey, on: 'review' }, 0],
      ['Places: when it has room', 'waiting', null, hold, 0], ['Places: forgotten', 'ready', null, null, 1],
    ]).map(([, id]) => id);
    const [built, , broken, fresh, stuck, busy, old] = ids;
    const n = async id => Number(/(\d+)$/.exec((await k('view-chip-' + id).innerText()).trim())?.[1]);
    const rows = () => page.locator('table tr[data-key^="tree-"]').count();

    await open('#tickets?layout=list');
    await k('group-built').waitFor({ timeout: 15000 });
    must(await k('group-toggle-built').getAttribute('aria-expanded') === 'false', 'Built is not folded at first');
    must(await k('tree-' + built).count() === 0, 'a built ticket shows while its group is folded');
    must(await k('tree-' + fresh).count() === 1, 'a ticket that is not started is not in the list');
    must(/Pull request #903 has failed checks/.test(await k('tree-' + broken).innerText()), 'the broken pull request does not say what is wrong');
    const line = k('part-wait:ticket');
    must(/can never start/.test(await line.innerText()) && await line.locator('.is-warn').count() === 1, 'the wait that cannot end has no warning');
    must(new RegExp('Cannot start: ' + backlogKey + ' is in Backlog').test(await k('tree-' + stuck).innerText()), 'the row does not say why it cannot start');
    must(await k('tree-' + busy).count() === 0, 'the line for the busy computer is not folded');
    await k('part-toggle-wait:computer').click();
    await k('tree-' + busy).waitFor({ timeout: 5000 });
    must(!/load_per_core/.test(await page.locator('main').innerText()), 'the raw words of the hold show');
    await shot('places');

    // every chip shows as many tickets as it says
    for (const id of ['built', 'todo', 'waiting', 'quiet', 'backlog']) {
      const says = await n(id);
      await k('view-chip-' + id).click();
      await page.waitForFunction(x => document.querySelector(`[data-key="view-chip-${x}"]`)?.getAttribute('aria-current') === 'true', id, { timeout: 5000 });
      for (let i = 0; i < 20 && await rows() !== says; i++) await page.waitForTimeout(250);  // the list redraws after the chip
      must(await rows() === says, `the chip ${id} says ${says}, the list shows ${await rows()}`);
      if (id === 'built') must(await k('tree-' + built).count() === 1, 'the Built chip does not show the built ticket');
      if (id === 'waiting') await shot('waiting', null, [[1280, 800], [390, 844]]);
      if (id === 'quiet') must(await k('tree-' + old).count() === 1, 'the ticket nobody touched for months is not under Quiet for a week');
    }
    // the same number on the Queue tab
    await k('view-chip-all').click();
    const says = await n('built');
    await open('#tickets?shelf=queue');
    await k('queue-built-sum').waitFor({ timeout: 15000 });
    must(new RegExp('merge \\(' + says + '\\)').test(await k('queue-built-sum').innerText()), `the list says ${says} built, the Queue tab: ` + await k('queue-built-sum').innerText());

    // To do for the ticket in Backlog: the wait can end, the warning goes
    orchAsPerson('ticket', 'status', backlog, 'ready');
    await open('#tickets?layout=list');
    await reload();
    await page.waitForFunction(() => { const x = document.querySelector('[data-key="part-wait:ticket"]'); return x && !/can never start/.test(x.innerText); }, null, { timeout: 15000 });
    // the phone: the same groups as short rows
    await page.setViewportSize({ width: 390, height: 844 });
    await k('short-blocked').waitFor({ timeout: 5000 });
    must(await k('short-wait:computer').count() === 1, 'the phone has no line for the busy computer');
    must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the page scrolls sideways at 390');
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const id of [backlog, ...ids]) orchAsPerson('ticket', 'status', id, 'dropped');
  },
};
