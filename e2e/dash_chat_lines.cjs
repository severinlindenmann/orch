// MSG-CHAT-UI browser half (ORCH-5124): one visit of one person to the Chat conversation with another workspace,
// in the real dashboard. The scenario (e2e/scenarios_w2w.py flow_chat_ui) makes one visit per step and runs the
// workspaces' automation passes in between, so the two dashboards talk over the local relay like two people.
// usage: PW_DIR=<node_modules holding playwright> node dash_chat_lines.cjs <dashboard url> <sign-in link>
//          <other workspace id> <send|look|move> <text> [shots dir] [picture name]
//   send  type <text> in the message box and press Send; wait until it is in the conversation and has left
//   look  wait until <text> is in the conversation
//   move  press Move under the line with <text>, pick New ticket, wait until the line says where it went
// Pictures of the conversation and of Home at 1280, 1920 and 390 wide when a shots folder and a name are given.
// Prints one JSON line: {errors, noOverflow, lines: [{text, mine, sorted, state}], home: <Home's text>, shots}.
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');
const [base, launch, peer, action, text, shots, name] = process.argv.slice(2);
const T = 30000;
const WIDTHS = [[1280, 800], [1920, 1080], [390, 844]];

function check(cond, msg) { if (!cond) throw new Error(msg); }

(async () => {
  const out = { errors: [], noOverflow: true, lines: [], home: '', shots: [] };
  const b = await headless.launch(chromium);
  const p = await b.newPage({ viewport: { width: 1280, height: 800 } });
  p.on('pageerror', e => out.errors.push(e.message));
  const wide = () => p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1).catch(() => true);
  const pictures = async what => {
    for (const [w, h] of WIDTHS) {
      await p.setViewportSize({ width: w, height: h });
      await p.waitForTimeout(500);
      if (!(await wide())) out.noOverflow = false;
      if (shots && name) {
        const file = `${shots}/${name}${what}-${w}.png`;
        await p.screenshot({ path: file });
        out.shots.push(path.basename(file));
      }
    }
    await p.setViewportSize({ width: 1280, height: 800 });
  };
  try {
    await signIn(p, launch);
    await p.goto(base + '/#chat/' + peer);
    const area = p.locator(`[data-key="composer-${peer}"]`);
    const box = area.getByPlaceholder(/^Message /);
    await box.waitFor({ timeout: T });
    const line = p.locator('.chat-log article.chat-message').filter({ hasText: text }).last();
    if (action === 'send') {
      await box.fill(text);
      await area.getByRole('button', { name: 'Send' }).click();
      await line.waitFor({ timeout: T });
      await p.waitForFunction(t => {
        const rows = [...document.querySelectorAll('.chat-log article.chat-message')].filter(a => a.innerText.includes(t));
        return rows.length && !/Sending…/.test(rows[rows.length - 1].innerText);
      }, text, { timeout: T });
      check(!/Not sent/.test(await line.innerText()), 'the typed line was not sent: ' + await line.innerText());
    } else if (action === 'look') {
      await line.waitFor({ timeout: T });
    } else if (action === 'move') {
      await line.waitFor({ timeout: T });
      await line.locator('[data-chat-action="move-pick"]').click();
      await p.locator('[data-key="move-new"]').click({ timeout: T });
      await line.locator('.chat-sorted').filter({ hasText: 'Added to' }).waitFor({ timeout: T });
    } else check(false, 'unknown action ' + action);
    await p.waitForTimeout(600);
    out.lines = await p.locator('.chat-log article.chat-message').evaluateAll(rows => rows.map(a => ({
      text: (a.querySelector('.chat-message-text') || {}).innerText || '',
      mine: a.classList.contains('chat-out'),
      sorted: (a.querySelector('.chat-sorted') || {}).innerText || '',
      state: [...a.querySelectorAll('.msg-state')].map(x => x.innerText).join(' | '),
    })));
    await pictures('');
    await p.goto(base + '/#home');
    await p.locator('#content').waitFor({ timeout: T });
    await p.waitForTimeout(1500);
    out.home = (await p.locator('#content').innerText()).slice(0, 4000);
    await pictures('-home');
  } catch (e) {
    out.errors.push(String(e && e.message || e).slice(0, 600));
    if (shots) await p.screenshot({ path: `${shots}/${name || action}-failed.png` }).catch(() => {});
  } finally {
    await b.close();
  }
  console.log(JSON.stringify(out));
  process.exit(out.errors.length ? 1 : 0);
})();
