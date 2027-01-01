// One lane of the click-throughs: a Node process of its own with its own browser and demo server (ORCH-6965). The lanes
// used to share one process, and every orch(...), python(...) or git(...) of a walk stopped it: the clock of the walk in
// the other lane stood still, and its short waits ran out although its page was ready.
//
// run.cjs starts it (openLane) with the words of its own command line and asks one thing at a time: {n, what, more};
// the answer is {n, got} or {n, error}. `late` tells of an error nobody waited for in a walk that already answered.
'use strict';
const run = require('./run.cjs');

const o = run.args(process.argv.slice(2));
let browser = null, srv = null, ctx = null, seed = null, savedLogin = null;
const up = new Set();   // the servers to stop: this lane's own, and the fresh ones of its second tries
const stop = () => { for (const one of up) { up.delete(one); one.stop(); } };

const does = {
  /** the browser, the server and the sign-in */
  async start() {
    browser = await run.launch();
    ({ srv, ctx } = await run.startLane(browser));
    up.add(srv);
    savedLogin = await ctx.storageState();   // for its next contexts
    seed = run.seedState(srv);
  },
  /** a walk of the first round; then the lane is made clean for its next one */
  async first(c) {
    const r = await run.runOne(ctx, srv, walk(c), o);
    await run.withTimeout(srv.endWebhooks(), 10000, 'ending the webhooks').catch(() => {});
    const put = run.restoreSeed(srv, seed, c.file);
    ctx = await run.cleanContext(browser, ctx, savedLogin, c.file);
    ctx = await run.stayLoggedIn(ctx, srv.base, async () => {
      const again = await run.signIn(browser, srv);
      savedLogin = await again.storageState();
      return again;
    }, c.file);
    // the server reads what was put back now, not in its next background build under the next click-through
    if (put.length) await ctx.request.get(`${srv.base}/api/state?fresh=1`).catch(() => {});
    return { problems: r.problems, secs: r.secs };
  },
  /** the first round is over */
  async rest() {
    await ctx.close().catch(() => {});
    stop();
  },
  /** the second try: a new throw-away home and server and a new browser context. Its server start and sign-in count
   *  toward the time it got, so it still ends in time; its server is stopped at the end (that takes seconds, and the
   *  second tries have little time) */
  async fresh(c, limitMs) {
    const t0 = Date.now();
    const starting = run.serve();
    let one = null;
    try {
      one = await run.withTimeout(starting, limitMs, 'starting a fresh server');
      up.add(one);
      const fctx = await run.withTimeout(run.signIn(browser, one), Math.max(1000, limitMs - (Date.now() - t0)), 'the sign-in');
      const left = Math.min(run.STEP_LIMIT_MS, limitMs - (Date.now() - t0));
      try {
        if (left < 10000) return { problems: ['no time left for the second try after its server started'] };
        const r = await run.runOne(fctx, one, walk(c), { ...o, limit: left });
        return { problems: r.problems, secs: r.secs };
      } finally { await fctx.close().catch(() => {}); }
    } catch (e) {
      if (!one) starting.then(late => up.add(late), () => {});   // a server that came up too late is stopped too
      return { problems: [`the second try did not start: ${String(e.message).split('\n')[0]}`] };
    }
  },
  async end() {
    if (browser) await browser.close();
    stop();
  },
};

/** the click-through itself: a function cannot be sent, so its file is read here */
const walk = ({ file, at }) => ({ file, ...require(at) });

process.on('unhandledRejection', e => run.lateError(e, console.log, (file, problem) => process.send({ late: file, problem })));
process.on('message', async ({ n, what, more }) => {
  let answer;
  try { answer = { n, got: await does[what](...more) }; } catch (e) { answer = { n, error: String(e && e.stack || e) }; }
  if (process.connected) process.send(answer);
});
// run.cjs let go, or is gone. However this process ends, its servers and their throw-away homes go too
process.on('disconnect', () => process.exit());
process.on('exit', stop);
