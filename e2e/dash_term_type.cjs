// V2-F4 browser half (ORCH-2508): a person opens a helper's session in the dashboard, shows its Terminal, clicks into
// the screen and types. The Python half then reads what the helper received.
// usage: PW_DIR=<node_modules holding playwright> node dash_term_type.cjs <dashboard url> <sign-in link> <ticket id> <text>
// Prints one JSON line with what it saw; exits 1 on a failed step (the message says which).
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const [base, launch, tid, text] = process.argv.slice(2);
const T = 30000;

(async () => {
  const out = { errors: [], steps: [], posts: [] };
  const b = await headless.launch(chromium);
  const p = await b.newPage({ viewport: { width: 1280, height: 800 } });
  p.on('pageerror', e => out.errors.push(e.message));
  p.on('response', r => { if (/\/api\/term\/(input|typing|size)$/.test(r.url())) out.posts.push(`${r.url().split('/').pop()} ${r.status()}`); });
  const pane = `#live-dock .live-pane[data-session="${tid}"]`;
  const term = `${pane} .term`;
  const state = () => p.evaluate(s => { const t = document.querySelector(s); return t ? { state: t.dataset.state, typing: t.dataset.typing, say: t.closest('.live-pane')?.querySelector('.term-say')?.textContent || '', focus: !!t.contains(document.activeElement) } : null; }, term);
  try {
    await p.goto(launch);  // sign in the way a person does
    await p.waitForFunction(() => !location.hash.includes('launch=') && !!localStorage.length, null, { timeout: 15000 });
    await p.goto(base + '/#addon/focus/t/' + tid);  // what `orch focus open <ticket>` prints
    await p.waitForSelector(pane, { timeout: T });
    out.steps.push('the session pane');
    if (await p.isVisible(`${pane} [data-key="live-view-term"]`)) await p.click(`${pane} [data-key="live-view-term"]`);
    else { await p.click(`${pane} [data-key="live-pane-more"]`); await p.click(`${pane} [data-key="live-more-view"]`); }
    await p.waitForSelector(`${term}[data-state="live"] .xterm-screen`, { timeout: T });
    out.steps.push('the terminal shows the screen');
    // a click into the screen types there: the screen takes the keyboard, no switch
    await p.click(`${term} .term-screen`);
    await p.waitForFunction(s => document.querySelector(s)?.dataset.typing === 'on', term, { timeout: 10000 }).catch(async () => {
      throw new Error('a click into the screen did not turn typing on: ' + JSON.stringify(await state()) + ' ' + out.posts.join(', '));
    });
    const st = await state();
    if (!st.focus) throw new Error('typing is on but the keyboard is not in the screen: ' + JSON.stringify(st));
    out.steps.push('a click turned typing on');
    await p.keyboard.type(text, { delay: 15 });
    await p.keyboard.press('Enter');
    out.steps.push('typed');
    await p.waitForTimeout(1500);  // the last keys go out (one request at a time)
    out.state = await state();
  } catch (e) {
    out.errors.push(String(e && e.message || e));
    out.state = await state().catch(() => null);
    console.log(JSON.stringify(out));
    await b.close();
    process.exit(1);
  }
  console.log(JSON.stringify(out));
  await b.close();
})();
