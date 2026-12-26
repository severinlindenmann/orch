// Run here in the Live chat (ORCH-4307, owner picked draft A on ORCH-4303). A helper's message suggests commands; each
// gets Run here, a fallback the helper offers "only if" gets a quiet label. The person clicks Run here: typing into
// the plain terminal turns on (their click), a small terminal opens right under the command with the plain line above
// it, the command typed and waiting for Enter (nothing ran yet). The person presses Enter there (here: a key sent to
// that window, as the person would type it): it runs, and when it ends the block folds to one line "Ran at .. · exit 0"
// with Show output; a reload keeps it. A password prompt is answered in the terminal line and never kept. A failure
// says so in one plain sentence. With pictures of each state at 1280, 1920 and 390 when the run keeps pictures.
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };

module.exports = {
  name: 'Live chat: Run here runs a helper\'s command in a terminal under it',
  covers: ['chat.term', 'chat.term.stop'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, python, workspace, shot }) {
    fs.mkdirSync(path.join(workspace, 'tools'), { recursive: true });
    fs.writeFileSync(path.join(workspace, 'tools', 'ask-pass.sh'), 'printf "Password: "\nstty -echo\nread pw\nstty echo\necho\necho\n[ "$pw" = "s3cret" ] && echo "All stored."\n');
    fs.writeFileSync(path.join(workspace, 'tools', 'status.sh'), 'echo "Not logged in."\nexit 1\n');
    fs.writeFileSync(path.join(workspace, 'tools', 'slow.sh'), 'echo "==> Upgrading 1 outdated package:"\necho "ripgrep 14.1.0 -> 14.1.1"\necho "==> Downloading ripgrep-14.1.1-arm64.bottle.tar.gz"\nsleep 40\n');
    const tid = idOf(orch('ticket', 'new', 'Install the search tool'));
    must(tid, 'no ticket was made');
    // the helper's words in the chat, as a running helper writes them (one chat line with its commands)
    python(`
import sys, datetime
from pathlib import Path
from orch import tickets
root, tid = Path.cwd(), sys.argv[1]
t = tickets.load(root, tid)
now = datetime.datetime.now(datetime.UTC)
def at(m): return (now - datetime.timedelta(minutes=m)).isoformat(timespec="seconds")
t.setdefault("history", []).extend([
  {"at": at(4), "by": "agent:standin", "chat_message": True,
   "text": "The search tool is installed, but I cannot tell whether it is signed in. You can check it yourself:\\n\`sh tools/status.sh\`"},
  {"at": at(3), "by": "agent:standin", "chat_message": True,
   "text": "To unblock it, type this here:\\n\`echo orch-4307-ran\`\\nIf macOS answers \\"Permission denied\\", this one does the same with your password:\\n\`sh tools/ask-pass.sh\`"},
  {"at": at(2), "by": "agent:standin", "chat_message": True,
   "text": "Then bring it up to date. It takes about a minute:\\n\`sh tools/slow.sh\`"}])
tickets._write(root, t)
`, tid);
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
      route.fulfill({ response: res, json: st });
    });
    // the helper is at work on the ticket (its pane shows the chat, not the Start choice): the sessions list says so
    const sess = { id: tid, key: '', title: 'Install the search tool', kind: null, name: null, pinned: true, parent: null, small: [],
      status: 'idle', word: 'Idle', detail: '', waiting_on: [], question: null, tool: 'Helper', model: 'Opus', mode: 'live', opened_at: null,
      open_seconds: 600, idle_seconds: 60, closes_in_seconds: null, last_at: null, lines: [], open: true, running: true };
    await page.route(/\/api\/sessions(\?.*)?$/, async route => {
      const r = await route.fetch();
      if (r.status() !== 200) return route.fulfill({ response: r });
      const d = await r.json();
      d.sessions = [...(d.sessions || []).filter(x => x && x.id !== tid), sess];
      route.fulfill({ response: r, json: d });
    });
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
    const tmux = (term, ...args) => spawnSync('tmux', ['-L', term.tmux.socket, ...args], { encoding: 'utf8', env: { ...process.env, TMUX: '' } });
    const termNow = () => (JSON.parse(orchAsPerson('session', 'list', '--json')).sessions || []).find(x => x && x.kind === 'terminal' && x.open && x.tmux);
    // the newest window Run here opened (an earlier one may still say "Press Enter to close this window")
    const win = term => {
      const rows = (tmux(term, 'list-windows', '-t', '=' + term.tmux.session, '-F', '#{window_index} #{window_name}').stdout || '').trim().split('\n');
      const last = rows.filter(r => / card-run$/.test(r)).pop();
      return '=' + term.tmux.session + ':' + (last ? last.split(' ')[0] : 'card-run');
    };
    const screenOf = term => tmux(term, 'capture-pane', '-p', '-t', win(term)).stdout || '';
    const waitScreen = async (term, text) => {
      let s = '';
      for (let i = 0; i < 40 && !s.includes(text); i++) { s = screenOf(term); if (!s.includes(text)) await page.waitForTimeout(500); }
      must(s.includes(text), 'the terminal does not show "' + text + '": ' + s.trim().slice(-300));
      return s;
    };
    const keys = (term, ...k) => tmux(term, 'send-keys', '-t', win(term), ...k);
    const openPane = async () => {
      await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready && document.getElementById('live-dock'), null, { timeout: 15000 });
      await page.evaluate(id => window.LiveLayer.open(id), tid);
      await page.locator('#live-dock [data-live-here]').first().waitFor({ timeout: 15000 });
    };
    const block = cmd => page.locator('#live-dock [data-live-here]').filter({ has: page.locator('code', { hasText: cmd }) }).first();
    const pictures = (name, el) => shot(name, el || page.locator('#live-dock [data-live-here]').last());
    try {
      await open('#home');
      await openPane();
      const first = block('echo orch-4307-ran');
      must(/^Run here$/.test((await first.locator('[data-key="live-here-run"]').innerText()).trim()), 'the command has no Run here');
      must(!(await first.locator('.live-here-if').count()), 'the next step is marked as a fallback');
      const fb = block('sh tools/ask-pass.sh');
      must(/Only if needed/.test(await fb.innerText()), 'the fallback the helper offers with "If ..." has no label');
      await first.locator('[data-key="live-run"]').click();
      must(await first.getByRole('menuitem', { name: 'Type into the side terminal' }).isVisible(), 'the menu lost Type into the side terminal');
      await first.locator('[data-key="live-run"]').click();
      await pictures('before');

      // Run here: the terminal opens right under the command, the command typed, waiting for Enter
      await act('chat.term', () => first.locator('[data-key="live-here-run"]').click());
      await page.locator('#live-dock [data-live-here][data-state="waiting"], #live-dock [data-live-here] .run-error').first().waitFor({ timeout: 30000 });
      const said = await first.locator('.run-error').first().textContent({ timeout: 500 }).catch(() => '');
      must(!said, 'Run here did not open the terminal: ' + said);
      const opened = await first.innerText();
      must(/orch did not check this command/.test(opened), 'no plain line above the terminal');
      must(opened.indexOf('orch did not check') < opened.indexOf('Terminal in this chat'), 'the plain line is not above the terminal');
      must(await first.locator('.term-h [data-key="live-here-stop"]').count() === 1, 'no Stop in the terminal header');
      await page.waitForTimeout(800);  // the smooth scroll to the plain line
      must(await first.locator('.live-here-say').isVisible() && await first.locator('.live-here-say').evaluate(e => { const r = e.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; }),
        'the plain line above the terminal is not in view after Run here');
      must(await first.locator('.run-term-live').count() === 1, 'the live terminal is not under the command');
      const term = termNow();
      must(term, 'the plain terminal is not open');
      const screen = await waitScreen(term, '$ echo orch-4307-ran');
      must(!screen.split('\n').some(l => l.trim() === 'orch-4307-ran'), 'the command ran before Enter');
      await page.waitForTimeout(1500);
      await pictures('waiting', first);
      keys(term, 'Enter');  // the person's Enter
      await first.locator('.live-here-ran[data-st="done"]').waitFor({ timeout: 30000 });
      must(/Ran at \d\d:\d\d · exit 0/.test(await first.locator('.live-here-ran').innerText()), 'the block does not fold to "Ran at .. · exit 0"');
      must(!(await first.locator('.run-term-live').count()), 'the terminal stays open after it ended');
      await first.getByRole('button', { name: 'Show output' }).click();
      await first.locator('.live-job-out').filter({ hasText: 'orch-4307-ran' }).waitFor({ timeout: 5000 });
      await pictures('done', first);
      await reload();
      await openPane();
      await block('echo orch-4307-ran').locator('.live-here-ran[data-st="done"]').waitFor({ timeout: 15000 });

      // a password prompt is answered in the terminal line; the password is never kept
      const pw = block('sh tools/ask-pass.sh');
      await act('chat.term', () => pw.locator('[data-key="live-here-run"]').click());
      await pw.locator('.run-term-live').waitFor({ timeout: 30000 });
      const t2 = termNow();
      await waitScreen(t2, '$ sh tools/ask-pass.sh');
      keys(t2, 'Enter');
      await waitScreen(t2, 'Password:');
      await pw.locator('[data-live-here][data-state="running"], .run-term:not(.is-waiting)').first().waitFor({ timeout: 10000 }).catch(() => {});
      await page.waitForTimeout(1500);
      await pictures('password', pw);
      keys(t2, 's3cret', 'Enter');
      await pw.locator('.live-here-ran[data-st="done"]').waitFor({ timeout: 30000 });
      await pw.getByRole('button', { name: 'Show output' }).click();
      const out = await pw.locator('.live-job-out').innerText();
      must(/All stored\./.test(out) && !/s3cret/.test(out), 'the password run did not end well or kept the password: ' + out);
      must(!/s3cret/.test(orchAsPerson('ticket', 'show', tid, '--json')), 'the password is on the ticket');

      // a failure says so in one plain sentence; the helper is told
      const st = block('sh tools/status.sh');
      await act('chat.term', () => st.locator('[data-key="live-here-run"]').click());
      await st.locator('.run-term-live').waitFor({ timeout: 30000 });
      const t3 = termNow();
      await waitScreen(t3, '$ sh tools/status.sh');
      keys(t3, 'Enter');
      await st.locator('.live-here-ran[data-st="failed"]').waitFor({ timeout: 30000 });
      must(/It did not work: Not logged in\. The helper is told/.test(await st.innerText()), 'the failure has no plain sentence');
      await pictures('failed', st);

      // several commands in a row (ORCH-5216): one Run here, one Enter, and it stops at the first that fails
      python(`
import sys, datetime
from pathlib import Path
from orch import tickets
root, tid = Path.cwd(), sys.argv[1]
t = tickets.load(root, tid)
t.setdefault("history", []).append({"at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"), "by": "agent:standin", "chat_message": True,
  "text": "Last, check all of it:\\n\`\`\`bash\\necho row-one\\nsh tools/status.sh\\necho row-three\\n\`\`\`"})
tickets._write(root, t)
`, tid);
      await reload();
      await openPane();
      const row = block('echo row-one');
      await row.waitFor({ timeout: 15000 });
      must(await row.locator('[data-key="live-here-run"]').count() === 1, 'the row of commands has not one Run here');
      must(/3 commands, one after the other\. It stops at the first that fails\./.test(await row.innerText()), 'the row does not say how it runs');
      must((await row.locator('.live-cmd code').innerText()).trim() === 'echo row-one &&\nsh tools/status.sh &&\necho row-three', 'the row is not shown one command per line');
      await pictures('row-before', row);
      await act('chat.term', () => row.locator('[data-key="live-here-run"]').click());
      await row.locator('.run-term-live').waitFor({ timeout: 30000 });
      const t5 = termNow();
      await waitScreen(t5, '$ echo row-one');
      await page.waitForTimeout(1500);
      await pictures('row-waiting', row);
      keys(t5, 'Enter');
      await row.locator('.live-here-ran[data-st="failed"]').waitFor({ timeout: 30000 });
      must(/One of them did not work, so the ones after it did not run: Not logged in\./.test(await row.innerText()), 'the row does not say that the rest did not run');
      await row.getByRole('button', { name: 'Show output' }).click();
      const ran = (await row.locator('.live-job-out').innerText()).split('\n').map(x => x.trim());
      must(ran.includes('row-one') && !ran.includes('row-three'), 'the row did not stop at the first that failed: ' + ran.join(' / '));
      await pictures('row-failed', row);

      // messages follow the command and the chat stands at its end: the plain line stays in view over the terminal, also
      // after the panel was drawn again for the new session (ORCH-5303)
      const pass = block('sh tools/ask-pass.sh'), chat = page.locator('#live-dock [data-live-chat]').first();
      const size = page.viewportSize();
      orchAsPerson('session', 'end', 'terminal');  // Run here opens it: that new session draws the panel again
      await page.setViewportSize({ width: 1280, height: 720 });
      await reload();
      await openPane();
      await page.waitForTimeout(1000);
      await chat.evaluate(b => { b.scrollTop = b.scrollHeight; });
      await page.waitForTimeout(300);
      await act('chat.term', () => pass.locator('[data-key="live-here-run"]').evaluate(b => b.click()));  // no scrolling of Playwright's own
      await pass.locator('.run-term-live').waitFor({ timeout: 30000 });
      await page.waitForTimeout(2500);
      const at = await pass.locator('.live-here-say').evaluate(e => { const r = e.getBoundingClientRect(), b = e.closest('[data-live-chat]').getBoundingClientRect(); return { above: Math.round(b.top - r.top), below: Math.round(r.bottom - b.bottom) }; });
      must(at.above <= 0 && at.below <= 0, 'the plain line above the terminal is outside the chat\'s view: ' + JSON.stringify(at));
      await pictures('messages-follow', chat);
      await act('chat.term.stop', () => pass.locator('[data-key="live-here-stop"]').click());
      await pass.locator('.live-here-ran').waitFor({ timeout: 30000 });
      await page.setViewportSize(size);

      // a long one shows Running, and Stop in the terminal header stops it
      const slow = block('sh tools/slow.sh');
      await act('chat.term', () => slow.locator('[data-key="live-here-run"]').click());
      await slow.locator('.run-term-live').waitFor({ timeout: 30000 });
      const t4 = termNow();
      await waitScreen(t4, '$ sh tools/slow.sh');
      keys(t4, 'Enter');
      await waitScreen(t4, 'Downloading');
      await slow.locator('[data-state="running"]').or(page.locator('#live-dock [data-live-here][data-state="running"]')).first().waitFor({ timeout: 15000 });
      await page.waitForTimeout(1000);
      await pictures('running', slow);
      await act('chat.term.stop', () => slow.locator('[data-key="live-here-stop"]').click());
      await slow.locator('.live-here-ran[data-st="stopped"]').waitFor({ timeout: 30000 });
      await pictures('stopped', slow);
      const hist = orchAsPerson('ticket', 'show', tid, '--json');
      must(/You ran from the chat: echo orch-4307-ran/.test(hist), 'the ticket does not say the command ran');
    } finally {
      try { orchAsPerson('session', 'end', 'terminal'); } catch (e) { /* not open */ }
      try { orchAsPerson('config', 'set', 'focus.terminal_typing', 'off'); } catch (e) { /* never turned on */ }
    }
  },
};
