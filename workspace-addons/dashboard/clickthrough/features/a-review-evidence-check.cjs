// ORCH-4329 (owner picked plan A on ORCH-3588, Part C): when a helper moves its ticket to Review, orch checks the
// evidence the kind of work needs. Code work with a pull request and no check that ran is sent back at once with the
// list; with the check it moves on and its Review card says "Evidence check: 3 of 3 shown". After two send-backs the
// work goes to Review anyway, with the missing point in red on the card. The helper's moves go through this
// checkout's orch, so the refusals are real.
const PULL = 'https://github.com/acme/lunch/pull/9';  // not the stand-in's repository: no merge row, the plain result card

module.exports = {
  name: 'Review: the evidence check sends missing evidence back and shows its points on the card',
  covers: ['page:review'],
  async run({ page, open, reload, orch, orchAsPerson, python, until, must, shot }) {
    const made = [];
    try { await walk(); } finally { for (const tid of made) { try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* closed */ } } }
    function refusal(tid) {
      try { orch('ticket', 'status', tid, 'done'); } catch (e) { return String(e.stdout || '') + String(e.stderr || ''); }
      return '';
    }
    async function walk() {
      const mk = title => python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', title).trim();
      const good = mk('Lunch poll: close the vote at noon');
      made.push(good);
      orch('ticket', 'tidy', good, 'Lunch poll: close the vote at noon', '--description', 'The poll closes itself at 12:00.', '--done-when', 'The vote closes at noon');
      orch('check', 'add', good, 'Close the vote at noon', '--covers', 'The vote closes at noon');
      orch('check', 'done', good, 'c1', '--pr', PULL, '--summary', 'The vote closes at 12:00.');
      orch('ticket', 'summary', good, 'The lunch poll closes its vote at noon by itself.');
      const first = refusal(good);
      must(/evidence check \(code work\)/.test(first) && /a check or test that ran: missing/.test(first), 'code work with no check that ran moved to Review: ' + first);
      orch('check', 'done', good, 'c1', '--command', 'npm test', '--summary', 'Tests pass.');
      orch('ticket', 'status', good, 'done');

      const stuck = mk('Lunch poll: remember the last choice');
      made.push(stuck);
      orch('check', 'add', stuck, 'Remember the last choice');
      orch('check', 'done', stuck, 'c1', '--pr', PULL, '--summary', 'Remembers it.');
      orch('ticket', 'summary', stuck, 'The poll remembers what each person picked last time.');
      must(/send-back 1 of 2/.test(refusal(stuck)), 'the first send-back is not counted');
      must(/send-back 2 of 2/.test(refusal(stuck)), 'the second send-back is not counted');
      orch('ticket', 'status', stuck, 'done');  // out of rounds: the person's now, never blocked

      await page.setViewportSize({ width: 1280, height: 800 });
      await open('#home');
      await until(s => made.every(id => (s.review?.cards || []).some(c => c.id === 'core:review:' + id)), 'both results wait for review', 120);

      await open('#review?card=' + encodeURIComponent('core:review:' + good));
      const ok = page.getByText('Evidence check: 3 of 3 shown').first();
      await ok.waitFor({ timeout: 15000 });
      await reload();
      await ok.waitFor({ timeout: 15000 });
      must(await ok.isVisible(), 'the evidence check points are not on the card');
      await shot('shown', ok);

      await open('#review?card=' + encodeURIComponent('core:review:' + stuck));
      const bad = page.getByText('Evidence check: 1 missing').first();
      await bad.waitFor({ timeout: 15000 });
      must(await bad.isVisible(), 'the missing evidence is not on the card');
      await shot('missing', bad);
    }
  },
};
