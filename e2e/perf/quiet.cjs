// The idle Home minute starts when the dashboard rests (ORCH-4942): a state build that was still running when the
// minute began (the one after the add-ons started) put its processor time and the page's next read into it.
// Only the start waits. A build that begins inside the minute counts as before, and a dashboard that never rests is
// measured after `most` seconds anyway, so it still fails its limit.
'use strict';
const BUSY = 30;  // percent of one processor: a build takes about 100, an idle dashboard about 5
/** Wait until used() (processor seconds so far, null = cannot be read) stayed under BUSY for `calm` seconds in a row,
 *  at most `most` seconds. Returns {waited, calm}: the seconds waited and whether it came to rest (null: not known). */
async function quiet(used, sleep, { calm = 5, most = 60 } = {}) {
  let before = used(), still = 0, waited = 0;
  if (before == null) return { waited, calm: null };
  while (still < calm && waited < most) {
    await sleep(1000);
    waited++;
    const now = used();
    if (now == null) return { waited, calm: null };
    still = (now - before) * 100 < BUSY ? still + 1 : 0;
    before = now;
  }
  return { waited, calm: still >= calm };
}
module.exports = { quiet };
