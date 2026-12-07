// ORCH-3406 (persona walk 7 Dec, 09-live.png): no helper ever ran, yet Live said "4 sessions" and two tickets read
// "closed, you can continue it later". A helper elsewhere (a chat helper, the manager, a script in a helper's shell)
// writing on a ticket is no session. Through the real server: a ticket only a helper wrote on is not in the sessions
// list; a ticket that keeps a helper session is, as one that ran before. The page's words and count for a ticket
// nobody started are in tests/live_wall.test.js.
module.exports = {
  name: 'Live: a ticket a helper only wrote on is no session; one that ran before still is',
  covers: ['page:home'],
  async run({ page, open, orch, orchAsPerson, python, must }) {
    const made = [];
    try {
      const never = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])',
        'Pricing page: update the three plans').trim();
      made.push(never);
      orch('check', 'add', never, 'Write the new prices');
      const ran = python('import sys; from pathlib import Path; from orch import tickets; t = tickets.create(Path.cwd(), sys.argv[1], "agent:standin"); '
        + 'tickets.record_session(Path.cwd(), t["id"], "standin", "s3406ran", "host"); print(t["id"])', 'Quarterly budget report').trim();
      made.push(ran);
      orch('check', 'add', ran, 'Add the numbers');
      await open('#home');
      const read = () => page.evaluate(async ids => {
        const st = await (await fetch('/api/state')).json();
        const s = await (await fetch('/api/sessions')).json();
        const seen = (st.tickets || []).filter(t => ids.includes(t.id)).length;
        return { seen, sessions: (s.sessions || []).filter(x => ids.includes(x.id)).map(x => ({ id: x.id, status: x.status, word: x.word, started: x.started })) };
      }, made);
      let got = await read();
      for (let i = 0; i < 40 && (got.seen < 2 || !got.sessions.some(x => x.id === ran)); i++) { await page.waitForTimeout(500); got = await read(); }
      must(got.seen === 2, 'the two tickets never reached the page state');
      must(!got.sessions.some(x => x.id === never), 'a ticket only a helper wrote on is listed as a session: ' + JSON.stringify(got.sessions));
      const r = got.sessions.find(x => x.id === ran);
      must(r && r.status === 'closed' && r.started === true && r.word === 'No session', 'a ticket that ran before is not a closed session: ' + JSON.stringify(got.sessions));
    } finally {
      // closed again, so later click-throughs find the lists they expect
      for (const tid of made) { try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* already closed */ } }
    }
  },
};
