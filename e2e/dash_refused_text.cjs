// R21 browser half (ORCH-5122): a text and a task the relay refused, in Chat > the other workspace, like a person
// sees them: "Not sent" with the reason, never "Sent" or "Waiting for <Name>".
// usage: PW_DIR=<node_modules holding playwright> node dash_refused_text.cjs <dashboard url> <sign-in link>
//          <workspace id> <the refused text> <the refused task's title> [shots dir]
//   Pictures at 1280, 1920 and 390 wide when a shots folder is given.
// Prints one JSON line with what it saw; exits 1 on a failed step (the message says which).
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');  // waits out the sign-in page's reload (ORCH-4056)
const [base, launch, ws, text, task, shots] = process.argv.slice(2);
const T = 30000;
const WIDTHS = [[1280, 800], [1920, 1080], [390, 844]];

function check(cond, msg) { if (!cond) throw new Error(msg); }

(async () => {
  const out = { errors: [], steps: [], noOverflow: true, shots: [], lines: {} };
  const b = await headless.launch(chromium);
  const p = await b.newPage({ viewport: { width: 1280, height: 800 } });
  p.on('pageerror', e => out.errors.push(e.message));
  const wide = () => p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1).catch(() => true);
  try {
    await signIn(p, launch);  // sign in the way a person does
    await p.goto(base + '/#chat/' + ws);
    const line = words => p.locator('.chat-message').filter({ hasText: words }).last();
    await line(text).waitFor({ timeout: T });
    await p.waitForTimeout(800);
    for (const [w, h] of WIDTHS) {
      await p.setViewportSize({ width: w, height: h });
      await p.waitForTimeout(400);
      await line(text).scrollIntoViewIfNeeded();
      if (!(await wide())) out.noOverflow = false;
      if (shots) {
        const file = `${shots}/refused-text-chat-${w}.png`;
        await p.screenshot({ path: file });
        out.shots.push(path.basename(file));
      }
    }
    await p.setViewportSize({ width: 1280, height: 800 });
    out.lines.text = (await line(text).innerText()).replace(/\s+/g, ' ');
    out.lines.task = (await line(task).innerText()).replace(/\s+/g, ' ');
    check(/Not sent: .* is not in your list yet/.test(out.lines.text), `the refused text does not say Not sent with the reason: ${out.lines.text}`);
    check(!/Sent$|Delivered$/.test(out.lines.text.trim()), `the refused text reads as sent: ${out.lines.text}`);
    check(/Not sent/.test(out.lines.task) && !/Waiting for/.test(out.lines.task), `the refused task does not say Not sent: ${out.lines.task}`);
    out.steps.push('chat');
  } catch (e) {
    out.errors.push(String(e && e.message || e));
    console.log(JSON.stringify(out));
    await b.close();
    process.exit(1);
  }
  console.log(JSON.stringify(out));
  await b.close();
})();
