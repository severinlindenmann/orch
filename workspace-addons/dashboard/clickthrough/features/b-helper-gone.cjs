// ORCH-5709: a helper that ends by itself with tasks open. Before, its ticket went back to To do with one history
// line and no list named it. Now Home's "Blocked now" has one row for it ("The helper stopped before the work was
// finished ...") that counts in the Review number, and its one button, Continue, starts the helper again.
// The stand-in helper (server.py) ends by itself after 20 s and finishes nothing: the clean end with open tasks.
// The automation add-on is off here, so nothing continues the ticket by itself first.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Helper gone with tasks open: one row on Home with Continue',
  covers: ['run.start', 'page:home'],
  async run({ page, open, reload, act, must, text, orch, orchAsPerson, until, workspace, shot }) {
    const tid = JSON.parse(orchAsPerson('ticket', 'new', 'Write the trip report', '--json')).id;
    orchAsPerson('check', 'add', tid, 'Collect the receipts');
    orchAsPerson('check', 'add', tid, 'Write the summary');
    const gone = s => (s.needs || []).some(r => r.kind === 'helper:gone' && r.ticket === tid);
    const ticket = s => (s.tickets || []).find(t => t.id === tid) || {};

    await open('#ticket/' + tid);
    await act('run.start', () => page.getByRole('button', { name: 'Start helper', exact: true }).click());
    await until(s => s.runs?.[tid]?.running === true, 'the helper running');
    // the helper ends by itself with both tasks open: the ticket is To do again
    await until(s => ticket(s).status === 'ready' && s.runs?.[tid]?.running !== true, 'the helper gone and the ticket in To do', 90);
    // a helper gone for under 30 s may be a start on its way, and for 90 s the row waits for orch's own Continue where
    // automation runs: make the stop two minutes old instead of waiting that long
    const file = path.join(workspace, '.orch', 'tickets', tid + '.json');
    const t = JSON.parse(fs.readFileSync(file, 'utf8'));
    t.updated_at = new Date(Date.now() - 120000).toISOString().replace(/\.\d+Z$/, 'Z');
    fs.writeFileSync(file, JSON.stringify(t, null, 2) + '\n');
    const s = await until(gone, 'the row for the helper that is gone');
    const items = s.counts?.needs_you?.items || [];
    must(items.some(i => i.ticket === tid && i.stopped === 'helper:gone'), 'the Review number does not count the ticket: ' + JSON.stringify(items));

    await open('#home');
    await reload();
    const row = page.locator(`main [data-key="blocked"] [data-need-row="core:gone:${tid}"]`);
    await row.waitFor({ timeout: 20000 }).catch(async () => { throw new Error('no row for the stopped work on Home:\n' + (await text()).slice(0, 800)); });
    must(/The helper stopped before the work was finished\. Continue goes on where it left off\. 2 tasks open\./.test(await row.innerText()), 'the row says: ' + await row.innerText());
    must(/Write the trip report/.test(await row.innerText()), 'the row does not name the ticket');
    await shot('row', row);
    const go = row.getByRole('button', { name: 'Continue', exact: true });
    must(await go.count() === 1, 'the row has no Continue button');
    await act('run.start', () => go.click());
    await until(s => s.runs?.[tid]?.running === true && !gone(s), 'the helper running again and the row gone');
    await reload();
    must(await row.count() === 0, 'the row is still on Home while the helper works again');
    await shot('continued');
    orchAsPerson('run', 'stop', tid);  // the person's own stop: no row for that
    await until(s => s.runs?.[tid]?.running !== true, 'the helper stopped');
    t.updated_at = new Date(Date.now() - 120000).toISOString().replace(/\.\d+Z$/, 'Z');
    const now = JSON.parse(fs.readFileSync(file, 'utf8'));
    fs.writeFileSync(file, JSON.stringify({ ...now, updated_at: t.updated_at }, null, 2) + '\n');
    await page.waitForTimeout(1500);
    must(!gone(await until(() => true, 'the state')), "a person's own Stop shows as work that stopped");
  },
};
