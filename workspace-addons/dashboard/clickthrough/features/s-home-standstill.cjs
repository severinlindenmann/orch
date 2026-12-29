// ORCH-4920 (owner picked A, 22 Dec): Home says when the helper line or the merge queue stands still. A ticket waits in
// line for 100 minutes with free places: Blocked now says it and Start the next one starts it. Pull requests wait and
// nothing was merged for three hours: Blocked now says it and Open Pull requests opens the page. After a merge the row is
// gone and the Health card carries the numbers.
const fs = require('node:fs');
const path = require('node:path');

const ago = min => new Date(Date.now() - min * 60000).toISOString().slice(0, 19) + 'Z';
const entry = (n, state, added, more = {}) => ({ id: 'walk' + n, url: `https://github.com/standin/lunch/pull/${n}`, repo: 'standin/lunch', number: n,
  base: 'main', state, why: 'waiting in line', added: ago(added), ...more });

module.exports = {
  name: 'Home: says when the helper line or the merge queue stands still',
  covers: ['page:home', 'run.start'],
  async run({ page, open, reload, act, must, orch, python, workspace, until, addonOn, addonOff, shot }) {
    const tid = JSON.parse(orch('ticket', 'new', 'Standstill walk: order the name badges', '--json')).id;
    python('import sys, time; from pathlib import Path; from orch import limitstop, runs, runs_live\n' +
      'root, tid = Path(sys.argv[1]), sys.argv[2]\n' +
      // a usage limit holds every start orch makes by itself, never a person's: the line stands until the click
      'limitstop.note(root, tid, {"until": time.time() + 7200})\n' +
      'runs_live._queue_for_slot(root, tid, "agent:walk", "Start when a place is free.")\n' +
      'items = runs._pending_read(root, tid)\n' +
      'for i in items: i["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 6000))\n' +
      'with runs.locked(root, tid): runs._pending_write(root, tid, items)\n' +
      // earlier walks started helpers a moment ago: as if that was this morning
      'import json\n' +
      'for f in (runs.run_dir(root) / "tickets").glob("t_*.json"):\n' +
      '    d = json.loads(f.read_text()); d["started_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 9000)); f.write_text(json.dumps(d))', workspace, tid);
    await open('#home');
    await until(s => s.start_line?.stands?.next === tid, 'the standing line in the page state');
    await reload();
    const blocked = page.locator('[data-key="blocked"]'), row = blocked.locator('[data-key="line-stands"]');
    await row.waitFor({ timeout: 15000 });
    const said = await row.innerText();
    must(/No helper has started for 1 h 4\d min\./.test(said) && /\d+ tickets? waits? in line · (\d+ of \d+ places (is|are) free · )?orch says: the (usage limit is reached|computer is )/.test(said), 'the row does not say how long and how many: ' + said);
    must(await page.locator('[data-key="start-line"]').count() === 0, 'the line banner shows beside its row');
    const n = (await blocked.locator('[data-key="blocked-count"]').innerText()).trim();
    must((await page.locator('main').innerText()).includes(`${n} blocked`), 'the heading does not count the Blocked now card: ' + n);
    must((/Blocked: (\d+)/.exec(orch('counts')) || [])[1] === n, 'orch counts says another Blocked number than the card');
    must(/Helpers: No helper has started for/.test(orch('status')), 'orch status does not say the line stands still');
    await shot('line');
    await act('run.start', () => row.getByRole('button', { name: 'Start the next one' }).click());
    python('import sys; from pathlib import Path; from orch import limitstop; limitstop.forget(Path(sys.argv[1]), [sys.argv[2]])', workspace, tid);
    await until(s => !s.start_line?.stands, 'the line moving after Start the next one');
    await row.waitFor({ state: 'detached', timeout: 15000 });

    const queue = path.join(workspace, '.orch', 'addons', 'pull-requests');
    fs.mkdirSync(queue, { recursive: true });
    const write = rows => fs.writeFileSync(path.join(queue, 'queue.json'), JSON.stringify({ entries: rows }));
    const merged = () => write([entry(1, 'merged', 60, { ended: ago(12) })]);
    merged();
    addonOn('pull-requests');
    try {
      // a normal day first: Home keeps the Health card for a minute or two, so it is read before anything stands
      await until(s => (s.addons || []).some(a => a.name === 'pull-requests'), 'Pull requests on');
      await open('#home');
      await reload();
      const health = page.locator('[data-key="home-addon-pull-requests-0"]');
      await health.getByText(/Merge queue: nobody waiting, last merge 1\d min ago/).waitFor({ timeout: 30000 });
      must(/Helpers: (\d+|none) working/.test(await health.innerText()) && /Merge queue: nobody waiting, last merge 1\d min ago/.test(await health.innerText()), 'Health does not carry the numbers: ' + await health.innerText());
      await shot('normal-day');

      write([entry(1, 'merged', 400, { ended: ago(190) }), entry(2, 'waiting', 1145), entry(3, 'waiting', 300)]);
      await until(s => (s.needs || []).some(r => r.kind === 'pull-requests:standstill'), 'the standing merge queue in the page state');
      await reload();
      const stands = blocked.locator('[data-need-row^="pull-requests:standstill"]');
      await stands.waitFor({ timeout: 15000 });
      const words = await stands.innerText();
      must(/The merge queue has merged nothing for 3 h 1\d min\./.test(words) && /2 pull requests wait · the longest for 19 h/.test(words), 'the row does not say how long, how many and the longest: ' + words);
      must(/Merge queue: The merge queue has merged nothing/.test(orch('status')), 'orch status does not say the queue stands still');
      for (const [width, height] of [[1920, 1080], [390, 844]]) {
        await page.setViewportSize({ width, height });
        await stands.waitFor();
        must(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth) <= 1, `at ${width} Home scrolls sideways`);
      }
      await shot('queue');
      await page.setViewportSize({ width: 1280, height: 900 });
      await stands.getByRole('link', { name: 'Open Pull requests' }).click();
      await page.waitForFunction(() => location.hash.startsWith('#addon/pull-requests'), null, { timeout: 10000 });

      // something was just merged: the row goes
      merged();
      await open('#home');
      await until(s => !(s.needs || []).some(r => r.kind === 'pull-requests:standstill'), 'the row leaving after a merge');
      await reload();
      must(await stands.count() === 0 && await row.count() === 0, 'a standstill row shows on a normal day');
    } finally {
      fs.rmSync(path.join(queue, 'queue.json'), { force: true });
      await addonOff('pull-requests');
    }
  },
};
