// MSG-O browser half (ORCH-5126): after a handed-over task came back, the asking workspace's dashboard like a person
// sees it.
// usage: PW_DIR=<node_modules holding playwright> node dash_hand_over_result.cjs <dashboard url> <sign-in link>
//          <ticket id> <the other workspace's id> [shots dir]
//   The ticket's Conversation: who handed the task over, the other workspace's words and its file, in plain words.
//   Overview: the same in "Latest". Files: the result file. Activity: who handed it over, no empty bracket.
//   Chat: a click on the file chip of the conversation saves the file.
//   Pictures at 1280, 1920 and 390 wide when a shots folder is given.
// Prints one JSON line with what it saw; exits 1 on a failed step (the message says which).
const fs = require('fs');
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');  // waits out the sign-in page's reload (ORCH-4056)
const [base, launch, tid, peer, shots] = process.argv.slice(2);
const T = 30000;
const WIDTHS = [[1280, 800], [1920, 1080], [390, 844]];

function check(cond, msg) { if (!cond) throw new Error(msg); }

(async () => {
  const out = { errors: [], steps: [], noOverflow: true, shots: [], saved: '' };
  const b = await headless.launch(chromium);
  const ctx = await b.newContext({ viewport: { width: 1280, height: 800 }, acceptDownloads: true });
  const p = await ctx.newPage();
  p.on('pageerror', e => out.errors.push(e.message));
  const wide = () => p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1).catch(() => true);
  const pictures = async name => {
    for (const [w, h] of WIDTHS) {
      await p.setViewportSize({ width: w, height: h });
      await p.waitForTimeout(400);
      if (!(await wide())) out.noOverflow = false;
      if (shots) {
        const file = `${shots}/hand-over-${name}-${w}.png`;
        await p.screenshot({ path: file, fullPage: true });
        out.shots.push(path.basename(file));
      }
    }
    await p.setViewportSize({ width: 1280, height: 800 });
  };
  try {
    await signIn(p, launch);  // sign in the way a person does

    // 1. the Conversation: the hand-over, their words, their file
    await p.goto(base + '/#ticket/' + tid + '?tab=conversation');
    const conv = p.locator('#ticket-panel-conversation');
    const theirs = conv.locator('[data-key^="history-peer-"]');
    await theirs.first().waitFor({ timeout: T });
    // the ticket's files are read after the page shows: their file is in its message once they are there
    await theirs.locator('.file-row').first().waitFor({ timeout: T });
    const said = await conv.innerText();
    check(/handed a task to Fernscout/.test(said), `the Conversation does not say who handed the task over: ${said}`);
    check(/Finished: O make the plant list/.test(said), `the Conversation does not show Fernscout's result: ${said}`);
    check(!/landed here|File from|Message from|m_[a-z0-9]{16}/.test(said), `the Conversation speaks in log words: ${said}`);
    const fileMsg = theirs.filter({ has: p.locator('.file-row') });
    check(await fileMsg.count() === 1, `Fernscout's file is not one message of the Conversation: ${said}`);
    check(/Fernscout[\s\S]*result\.md/.test(await fileMsg.innerText()), 'the file message does not name Fernscout and its file');
    out.steps.push('conversation');
    await pictures('conversation');

    // 2. the Overview's Latest names it too
    await p.goto(base + '/#ticket/' + tid + '?tab=overview');
    const latest = p.locator('[data-key^="overview-latest-"]');
    await latest.waitFor({ timeout: T });
    check(/Fernscout/.test(await latest.innerText()), `the Overview's Latest does not name Fernscout: ${await latest.innerText()}`);
    out.steps.push('overview');
    await pictures('overview');

    // 3. Files lists the result file
    await p.goto(base + '/#ticket/' + tid + '?tab=files');
    const files = p.locator('#ticket-panel-files');
    await files.getByText('result.md', { exact: false }).first().waitFor({ timeout: T });
    out.steps.push('files');
    await pictures('files');

    // 4. Activity: who handed it over, and no empty bracket
    await p.goto(base + '/#ticket/' + tid + '?tab=activity');
    const act = p.locator('#ticket-panel-activity');
    await act.locator('.ticket-event').filter({ hasText: 'Handed to Fernscout' }).first().waitFor({ timeout: T });
    const handed = await act.locator('.ticket-event').filter({ hasText: 'Handed to Fernscout' }).first().innerText();
    check(/^\s*e2e · Handed to Fernscout/i.test(handed), `the hand-over line does not name the helper that did it: ${handed}`);
    const lines = await act.innerText();
    check(!/, \)|\( *\)/.test(lines), `a line of Activity has an empty bracket: ${lines}`);
    out.steps.push('activity');
    await pictures('activity');

    // 5. Chat: one click on the file chip saves the file
    await p.goto(base + '/#chat/' + peer);
    const chip = p.locator('a.chat-file-chip').filter({ hasText: 'result.md' });
    await chip.first().waitFor({ timeout: T });
    await pictures('chat');
    const [download] = await Promise.all([p.waitForEvent('download', { timeout: T }), chip.first().click()]);
    check(download.suggestedFilename() === 'result.md', `the file is saved as ${download.suggestedFilename()}`);
    out.saved = fs.readFileSync(await download.path(), 'utf8');
    out.steps.push('chat chip');
  } catch (e) {
    out.errors.push(String(e && e.message || e));
    console.log(JSON.stringify(out));
    await b.close();
    process.exit(1);
  }
  console.log(JSON.stringify(out));
  await b.close();
})();
