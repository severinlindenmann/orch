/* ORCH-4520 Queue tab (owner approved draft B3 on ORCH-4507): made-up data for the mockup.
   Friday 18 Dec, 10:20. Five helpers work, the helper limit is 5, six tickets wait in line.
   Every time is an estimate and is shown with "about". Nothing here is read from a real workspace. */
window.QMOCK = {
  nowMin: 10 * 60 + 20,
  /* limit 11 = no limit */
  settings: { auto: true, target: 3, share: 100, limit: 5, prepare: true },
  budget: { used: 45, reset: 'Mon 08:00', pace: 'behind', room: true },
  prepareLimit: 20,
  tickets: {
    'ORCH-4398': 'Phone: share to orch from any app',
    'ORCH-4399': 'Phone: pictures for the store page',
    'ORCH-4400': 'Documentation: how to share from the phone',
    'ORCH-4502': 'New ticket page: speak what needs doing',
    'ORCH-4503': 'New ticket page: show the words while you speak',
    'ORCH-4504': 'New ticket page: a help line for speaking',
    'ORCH-4471': 'Release notes for 18 Dec',
    'ORCH-4472': 'Send the release notes to the test group',
    'ORCH-4466': 'Backup: say plainly when the last copy was made',
    'ORCH-4489': 'Review page: bigger pictures on a phone',
    'ORCH-4510': 'Fix: the Search window opens twice',
    'ORCH-4495': 'Contacts: show who can send files',
    'ORCH-4496': 'Contacts: the same list on a phone',
    'ORCH-4480': 'Welcome tour: write the third step',
    'ORCH-4477': 'Price list: check the December numbers',
    'ORCH-4431': 'Tidy the old help pages',
    'ORCH-4452': 'Try a calmer colour for warnings',
    'ORCH-4508': 'Check that last night\u2019s backup ran',
    'ORCH-4440': 'Weekly numbers for the team',
    'ORCH-4455': 'Pick a name for the new plan page',
    'ORCH-4420': 'Move the documentation pictures to the new look',
    'ORCH-4462': 'Import old tickets from a sheet',
    'ORCH-4390': 'Ideas for the summer release',
    'ORCH-4391': 'Vote on the summer ideas',
    'ORCH-4516': 'Settings: one place for all sounds',
    'ORCH-4517': 'Search finds words inside pictures',
    'ORCH-4518': 'Home: the greeting fits the time of day',
    'ORCH-4519': 'Tidy the pictures nobody uses',
    'ORCH-4410': 'Contacts: a picture for each contact',
    'ORCH-4411': 'Print a ticket on one page',
    'ORCH-4412': 'Review page: keyboard keys for the answers',
    'ORCH-4413': 'Faster start on an old computer',
    'ORCH-4414': 'Files: open a folder with one click',
    'ORCH-4415': 'Shorter words on the welcome page',
    'ORCH-4416': 'Phone: a new look for the lock screen',
    'ORCH-4417': 'Release 27: everything for the new phone app',
    'ORCH-4418': 'Backup: copy to a second disk',
    'ORCH-4441': 'Clean up old drafts',
    'ORCH-4442': 'Look for broken links'
  },
  /* signal: working | command (its own command runs, e.g. tests) | quiet (idle, no estimate). left = minutes, an estimate. */
  running: [
    { key: 'ORCH-4471', signal: 'command', says: 'A test run is going', step: [5, 6], left: 15 },
    { key: 'ORCH-4398', signal: 'working', says: 'Working', step: [4, 6], left: 30 },
    { key: 'ORCH-4502', signal: 'working', says: 'Working', step: [2, 5], left: 50 },
    { key: 'ORCH-4466', signal: 'working', says: 'Working', step: [1, 4], left: 75 },
    { key: 'ORCH-4489', signal: 'quiet', says: 'Quiet for 12 min', step: [3, 4], left: null }
  ],
  /* in the order orch picks: your own Start, priority, work of a run, due date, oldest */
  line: [
    { key: 'ORCH-4510', prio: 'high', you: true },
    { key: 'ORCH-4495', prio: 'high' },
    { key: 'ORCH-4480', prio: 'normal', base: 'run', run: 'Welcome tour' },
    { key: 'ORCH-4477', prio: 'normal', base: 'due', due: 'today 17:00' },
    { key: 'ORCH-4431', prio: 'normal', base: 'oldest' },
    { key: 'ORCH-4516', prio: 'normal', trouble: 'its pull request has failed checks' },
    { key: 'ORCH-4517', prio: 'normal' },
    { key: 'ORCH-4518', prio: 'normal' },
    { key: 'ORCH-4519', prio: 'low' },
    { key: 'ORCH-4452', prio: 'low' }
  ],
  /* "Start after a ticket": key waits until `on` is in Review or is Done */
  after: [
    { key: 'ORCH-4503', on: 'ORCH-4502', when: 'review' },
    { key: 'ORCH-4504', on: 'ORCH-4503', when: 'done' },
    { key: 'ORCH-4472', on: 'ORCH-4471', when: 'done' },
    { key: 'ORCH-4399', on: 'ORCH-4398', when: 'review' },
    { key: 'ORCH-4400', on: 'ORCH-4398', when: 'review' },
    { key: 'ORCH-4496', on: 'ORCH-4495', when: 'review' },
    { key: 'ORCH-4391', on: 'ORCH-4390', when: 'done' }
  ],
  /* ORCH-4982: the work is done, only the merge is left */
  built: [{ key: 'ORCH-4410' }, { key: 'ORCH-4411' }, { key: 'ORCH-4412' }],
  /* what a ticket waits for that is no ticket and no time: computer | tickets | pr | review | other */
  waits: [
    { key: 'ORCH-4413', reason: 'computer' }, { key: 'ORCH-4414', reason: 'computer' }, { key: 'ORCH-4415', reason: 'computer' },
    { key: 'ORCH-4417', reason: 'tickets' },
    { key: 'ORCH-4418', reason: 'pr', says: 'pull request #512' },
    { key: 'ORCH-4416', reason: 'review' }
  ],
  timed: [
    { key: 'ORCH-4508', at: 'Today 14:00', atMin: 14 * 60 },
    { key: 'ORCH-4440', at: 'Mon 21 Dec 08:00', repeat: 'Every Monday 08:00' },
    { key: 'ORCH-4441', at: 'Mon 21 Dec 09:00' },
    { key: 'ORCH-4442', at: 'Tue 22 Dec 08:00' }
  ],
  /* why: answer | hold | stopped | backlog */
  skipped: [
    { key: 'ORCH-4455', why: 'answer' },
    { key: 'ORCH-4420', why: 'hold' },
    { key: 'ORCH-4462', why: 'stopped' },
    { key: 'ORCH-4390', why: 'backlog' }
  ]
};

/* The one schedule all three drafts show. Every start takes the next helper that gets free, one ticket per helper,
   and never more helpers than the limit. In order: the line as it stands (your own Start first); a ticket that waited
   for another one joins when that ticket is in Review, ahead of the others of its priority, and then waits for a free
   helper like everyone else. Nobody knows how long a ticket that has not started will take, or when you move one to
   Done, so everything after those has no time: at = null ("time not known yet").
   Gives { key: { at: minutes from now | null, helper: key of the running ticket whose helper it takes, place, off } }. */
window.QMOCK.schedule = function (M, limit, aim) {
  const out = {}, rank = { high: 0, normal: 1, low: 2 }, pend = [];
  const ev = M.running.filter(r => r.left != null).map(r => ({ t: r.left, key: r.key })).sort((a, b) => a.t - b.t);
  M.line.forEach((x, i) => {
    const cap = x.you ? limit : (M.s.auto ? aim : 0);
    out[x.key] = { place: i + 1, at: null };
    if (!cap) out[x.key].off = true; else pend.push({ key: x.key, ready: 0, cap, pos: i });
  });
  M.after.forEach(a => {
    out[a.key] = { at: null };
    const r = M.running.find(y => y.key === a.on);
    if (a.when !== 'review' || !r || r.left == null) return;
    let pos = M.line.findIndex(x => !x.you && rank[x.prio] >= rank.normal);
    if (pos < 0) pos = M.line.length;
    pend.push({ key: a.key, ready: r.left, cap: limit, pos: pos - 0.5 + r.left / 10000 });
  });
  pend.sort((a, b) => a.pos - b.pos);
  const times = [0].concat(ev.map(e => e.t), pend.map(p => p.ready)).filter((v, n, all) => all.indexOf(v) === n).sort((a, b) => a - b);
  let count = M.running.length, i = 0;
  const pool = [];
  times.forEach(t => {
    while (i < ev.length && ev[i].t <= t) { count--; pool.push(ev[i].key); i++; }
    for (let go = true; go;) {
      go = false;
      for (const p of pend) {
        if (p.done || p.ready > t || count >= p.cap) continue;
        p.done = true; count++; out[p.key].at = t; out[p.key].helper = pool.shift() || null; go = true; break;
      }
    }
  });
  return out;
};

