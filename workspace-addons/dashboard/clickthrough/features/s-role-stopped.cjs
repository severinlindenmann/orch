// Role page while Automation is stopped, and repeats of scripts (ORCH-5369). A ticket that repeats a script is on, but
// the background work that starts every repeat is stopped: the page promises no next run, says "Automation is stopped"
// where it names the next run, and Start Automation starts it. The script fails (ls of a folder that is not there):
// the run says the script failed and leads to what it printed, with no word of a helper. A repeat of scripts only has
// no Helper strength. On the phone each number of "What repeats found" has its name. A paused workspace (orch pause)
// promises no next run either, and offers to turn Automation on.
module.exports = {
  name: 'Role page: Automation stopped, a failed script run, scripts without Helper strength',
  covers: ['addon.start', 'pause.resume'],
  async run({ page, open, reload, act, must, text, orchAsPerson, addonOn, addonOff, until, shot }) {
    addonOn('automation');
    try { orchAsPerson('automation', 'stop'); } catch (_) { /* it was not running */ }
    const title = 'List the wine cellar';
    const tid = JSON.parse(orchAsPerson('ticket', 'new', title, '--json')).id;
    orchAsPerson('automation', 'script', 'add', 'list-cellar', '--', 'ls', 'no-such-cellar-folder');
    orchAsPerson('automation', 'repeat', tid, 'monthly 1 03:00', '--script', 'list-cellar');
    orchAsPerson('automation', 'act', 'run', tid);
    let role = {};
    for (let i = 0; i < 40 && !((role.runs || [])[0]?.files || []).length; i++) {
      await page.waitForTimeout(500);
      role = JSON.parse(orchAsPerson('automation', 'role', tid, '--json'));
    }
    must((role.runs || []).length === 1 && role.runs[0].outcome === 'failed', 'the failed script made no failed run: ' + JSON.stringify(role).slice(0, 400));
    must(role.schedule.running === false, 'Automation runs, this click-through needs it stopped: ' + JSON.stringify(role.schedule));
    const listed = orchAsPerson('automation', 'list');
    must(/Automation is stopped: nothing starts by itself\. Start it: orch automation start/.test(listed), 'orch automation list does not say Automation is stopped:\n' + listed);

    // Overview: no promise of a next run; the header and the Next run strip say why, each with Start Automation
    await open('#home');
    await until(s => (s.addons || []).some(a => a.name === 'automation'), 'Automation on');
    await open('#ticket/' + tid);
    const strip = page.locator('[data-key="ticket-strip-' + tid + '"]');
    await strip.locator('[data-key="role-held"]').waitFor({ timeout: 30000 });
    const head = await strip.innerText();
    must(/Automation is stopped/.test(head) && !/Nobody has to start it/.test(head), 'the header still promises it starts by itself: ' + head);
    must(await strip.getByRole('button', { name: 'Start Automation' }).isVisible(), 'the header has no Start Automation');
    const next = page.locator('[data-key="role-next"]');
    must(/None while Automation is stopped/.test(await next.innerText()) && !/\bin \d+ (min|h|days)/.test(await next.innerText()), 'Next run still names a time: ' + await next.innerText());
    must(await next.getByRole('button', { name: 'Start Automation' }).isVisible(), 'Next run has no Start Automation');
    const last = page.locator('[data-key="role-last"]');
    await last.getByText('Run 1').waitFor({ timeout: 20000 });
    must(/the script failed/.test(await last.innerText()) && !/helper/i.test(await last.innerText()), 'Last run does not say the script failed: ' + await last.innerText());
    // the longer words and the second button never squeeze "Repeats" into a column one letter wide: the row wraps
    const wide = await next.locator('.role-fact.grow').evaluate(el => el.getBoundingClientRect().width);
    must(wide >= 150, 'the Repeats fact of the Next run strip is squeezed to ' + wide + ' px');
    await shot('overview');

    // Runs: the script failed, and one button opens what it printed
    await page.getByRole('tab', { name: /^Runs/ }).click();
    const run1 = page.locator('[data-key="role-run-1"]');
    const said = await run1.innerText();
    must(/Run 1 · the script failed/.test(said) && /The script list-cellar failed \(exit code \d+\)/.test(said), 'the run does not say the script failed: ' + said);
    must(!/helper|stopped early/i.test(said), 'the run of a script still speaks of a helper: ' + said);
    await shot('runs');
    await run1.getByRole('button', { name: 'What it printed' }).click();
    const viewer = page.locator('dialog[open]');
    await viewer.getByText(/no-such-cellar-folder/).first().waitFor({ timeout: 20000 });
    await page.keyboard.press('Escape');

    // Repeats: no next times, Start Automation in their place; a script repeat has no Helper strength
    await page.getByRole('tab', { name: 'Repeats' }).click();
    const sched = page.locator('[data-key="role-schedule"]');
    must(/None while Automation is stopped/.test(await sched.innerText()), 'Repeats still names next runs: ' + await sched.innerText());
    must(await sched.getByRole('button', { name: 'Start Automation' }).isVisible(), 'Next runs has no Start Automation');
    must(await page.locator('[data-key="role-setting-model"]').count() === 0, 'a repeat of one script shows Helper strength');
    await shot('repeats');

    // a repeat of two scripts: no helper runs, so no Helper strength either
    orchAsPerson('automation', 'script', 'add', 'cellar-good', '--', 'echo', 'good');
    orchAsPerson('automation', 'script', 'add', 'cellar-second', '--', 'echo', 'second');
    const groupTid = JSON.parse(orchAsPerson('ticket', 'new', 'Two cellar scripts', '--json')).id;
    orchAsPerson('automation', 'repeat', groupTid, 'monthly 1 04:00', '--script', 'cellar-good=monthly 1 04:10', '--script', 'cellar-second=monthly 1 04:20');
    await open('#ticket/' + groupTid);
    await page.locator('[data-key="ticket-strip-' + groupTid + '"]').locator('[data-key="role-held"]').waitFor({ timeout: 30000 });
    await page.getByRole('tab', { name: 'Repeats' }).click();
    await page.locator('[data-key="role-setting-next"]').waitFor({ timeout: 20000 });
    must(await page.locator('[data-key="role-setting-model"]').count() === 0, 'a repeat of two scripts shows Helper strength');
    must(await page.locator('[data-key="role-setting-limit"]').count() === 0, 'a repeat of two scripts shows a time limit');
    await shot('two-scripts');
    orchAsPerson('automation', 'repeat', groupTid, '--off');

    // the phone: every number of What repeats found has its name (the row is one line without the column names)
    const was = page.viewportSize();
    await page.setViewportSize({ width: 390, height: 844 });
    await open('#addon/automation');
    const found = page.locator('tr', { hasText: title }).filter({ hasText: 'finding' });
    await found.first().waitFor({ timeout: 30000 }).catch(async () => { throw new Error('What repeats found has no row:\n' + (await text()).slice(0, 800)); });
    const row = (await found.first().innerText()).replace(/\s+/g, ' ');
    must(/1 run\b/.test(row) && /0 findings/.test(row) && /no tickets/.test(row) && /files?\b/.test(row), 'a number has no name on the phone: ' + row);
    must(!/\bnone\b/.test(row), 'the row still reads "none" without saying of what: ' + row);
    await page.setViewportSize(was);
    await shot('found', found.first());

    // Start Automation on the role page: the next run is named again, also after a reload
    await open('#ticket/' + tid);
    await strip.getByRole('button', { name: 'Start Automation' }).waitFor({ timeout: 30000 });
    await act('addon.start', () => strip.getByRole('button', { name: 'Start Automation' }).click());
    await strip.locator('[data-key="role-held"]').waitFor({ state: 'detached', timeout: 60000 });
    await reload();
    await next.getByText('Next run').waitFor({ timeout: 30000 });
    for (let i = 0; i < 40 && /Automation is stopped/.test(await next.innerText()); i++) await page.waitForTimeout(500);
    must(!/Automation is stopped/.test(await next.innerText()) && /Nobody has to start it/.test(await strip.innerText()), 'after Start Automation the page still says stopped: ' + await next.innerText());
    await shot('started');

    // the whole workspace paused: no next run either, and one click turns it on again
    orchAsPerson('pause');
    await reload();
    await strip.locator('[data-key="role-held"]').getByText('Automation is paused').waitFor({ timeout: 30000 });
    must(/None while Automation is paused/.test(await next.innerText()), 'Next run still names a time while paused: ' + await next.innerText());
    must(!/Nobody has to start it/.test(await strip.innerText()), 'the header still promises it starts by itself while paused');
    await shot('paused');
    await act('pause.resume', () => strip.getByRole('button', { name: 'Turn on Automation' }).click());
    await strip.locator('[data-key="role-held"]').waitFor({ state: 'detached', timeout: 60000 });

    orchAsPerson('automation', 'repeat', tid, '--off');
    try { orchAsPerson('automation', 'stop'); } catch (_) { /* already stopped */ }
    await addonOff('automation');
  },
};
