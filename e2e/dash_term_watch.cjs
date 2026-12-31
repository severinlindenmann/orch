// V2-F5 browser half (ORCH-2461): with typing off in Settings (watch only) a person opens a helper's session in the
// dashboard and shows its Terminal. The page never types, but its pane's size goes to the helper, so the helper's wide
// screen (200 columns) is drawn for the pane and does not wrap there. The Python half reads the helper's window size.
// usage: PW_DIR=<node_modules holding playwright> node dash_term_watch.cjs <dashboard url> <sign-in link> <ticket id> <width> <height> [<shots dir>]
// A shots dir gets a picture of the page. Prints one JSON line with what it saw; exits 1 on a failed step.
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');  // waits out the sign-in page's reload (ORCH-4056)
const [base, launch, tid, w, h, shots] = process.argv.slice(2);
const T = 30000;

(async () => {
  const width = Number(w) || 1440, height = Number(h) || 900;
  const out = { errors: [], steps: [], posts: [], sizes: [], width };
  const b = await headless.launch(chromium);
  const p = await b.newPage({ viewport: { width, height } });
  p.on('pageerror', e => out.errors.push(e.message));
  p.on('response', r => {
    if (!/\/api\/term\/(input|typing|size)$/.test(r.url())) return;
    const what = r.url().split('/').pop();
    out.posts.push(`${what} ${r.status()}`);
    if (what === 'size' && r.status() === 200) out.sizes.push(r.request().postDataJSON());
  });
  const pane = `.live-pane[data-session="${tid}"]`;
  const term = `${pane} .term`;
  const look = () => p.evaluate(([s, pn]) => {
    const t = document.querySelector(s), box = t && t.querySelector('.term-screen'), x = box && box.querySelector('.xterm-screen');
    const pb = document.querySelector(pn)?.getBoundingClientRect();
    if (!t || !box || !x) return null;
    const sb = box.getBoundingClientRect(), xb = x.getBoundingClientRect();
    return { left: pb ? Math.round(pb.left) : 0, state: t.dataset.state, typing: t.dataset.typing, pane: pb ? Math.round(pb.width) : 0, box: box.clientWidth,
      over: box.scrollWidth - box.clientWidth, right: Math.round(xb.right - sb.right), out: pb ? Math.round(sb.right - pb.right) : 0 };
  }, [term, pane]);
  try {
    await signIn(p, launch);  // sign in the way a person does
    await p.goto(base + '/#addon/focus/t/' + tid);  // what `orch focus open <ticket>` prints
    await p.waitForSelector(pane, { timeout: T });
    out.steps.push('the session pane');
    // Terminal in the pane's header, or More > Show terminal in a narrow pane. The page still settles right after it
    // opened, and any step of the layer puts an open More away: look again which of the two is there and open More
    // again, as a person would (ORCH-5302).
    const press = sel => p.locator(`${pane} ${sel}`).click({ timeout: 2000 }).then(() => true, () => false);
    const there = sel => p.isVisible(`${pane} ${sel}`);
    const TERMINAL = '[data-key="live-view-term"]', MORE = '[data-key="live-pane-more"]', SHOW = '[data-key="live-more-view"][data-live-view="term"]';
    for (const end = Date.now() + T; !(await p.isVisible(term));) {
      if (Date.now() > end) throw new Error('the Terminal view could not be opened from the pane');
      const go = (await there(TERMINAL)) ? TERMINAL : (await there(SHOW)) ? SHOW : '';
      if (go) { if (await press(go)) await p.waitForSelector(term, { timeout: 3000 }).catch(() => {}); }
      else if ((await p.getAttribute(`${pane} ${MORE}`, 'aria-expanded', { timeout: T })) !== 'true') await press(MORE);
      await p.waitForTimeout(100);
    }
    await p.waitForSelector(`${term}[data-state="live"] .xterm-screen`, { timeout: T });
    out.steps.push('the terminal shows the screen');
    // watching only: nobody clicked into the screen, and the page may not type
    const st = await look();
    if (!st || st.typing === 'on') throw new Error('the terminal types without a click: ' + JSON.stringify(st));
    // the pane's size goes to the helper while watching, also with typing off (ORCH-2461)
    const until = Date.now() + 10000;
    while (!out.sizes.length && Date.now() < until) await p.waitForTimeout(200);
    if (!out.sizes.length) throw new Error('no size went to the helper while watching: ' + out.posts.join(', '));
    out.steps.push('the pane size went to the helper');
    await p.waitForTimeout(1500);  // the bridge answers with the new size; the page draws it
    out.look = await look();
    if (out.look.over > 1 || out.look.right > 1 || out.look.out > 1) throw new Error('the terminal is wider than its pane: ' + JSON.stringify(out.look));
    if (out.posts.some(x => /^(input|typing) /.test(x))) throw new Error('a watching page sent keys or took the typing: ' + out.posts.join(', '));
    if (shots) await p.screenshot({ path: path.join(shots, `v2-f5-watch-${width}.png`) });
  } catch (e) {
    out.errors.push(String(e && e.message || e));
    out.look = await look().catch(() => null);
    out.found = await p.evaluate(id => [...document.querySelectorAll(`[data-session="${id}"]`)].slice(0, 6).map(n => n.outerHTML.slice(0, 160)), tid).catch(() => null);
    if (shots) await p.screenshot({ path: path.join(shots, `v2-f5-failed-${width}.png`) }).catch(() => {});
    console.log(JSON.stringify(out));
    await b.close();
    process.exit(1);
  }
  console.log(JSON.stringify(out));
  await b.close();
})();
