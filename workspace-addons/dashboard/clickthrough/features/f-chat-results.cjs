// Results right in the Chat (ORCH-3273, look "cards"): a helper's real conversation shows, under each answer, what it
// did folded into one line that names the outcome (a failed test in red; opened, the steps as a timeline with the
// failed step open) and what came out: pictures as a strip that opens big, an HTML draft big in its safe frame, the
// pull request as its one card with Copy link (ORCH-3275), a private publish link and a preview on this computer as rows with
// Open and Copy link. A long answer shows its first lines with Show all, which reads the whole answer. Nothing needs
// the Terminal view. The conversation is a real transcript file (the helper tool whose conversation files hold chat lines) in the throw-away home (no helper can run
// here); the ticket remembers its session, so the dashboard reads it through GET /api/talk/<ticket> like a live one.
const fs = require('node:fs');
const path = require('node:path');

const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const SID = '3273c0de-0000-4000-8000-00000000c4a7';
const PR = 'https://github.com/standin/lunch/pull/33';
const TOKEN_LINK = 'https://publish.example.org/a/game/?token=demo-4f9c2b81e07d';

module.exports = {
  name: 'Chat: steps fold into one line, results as cards under the answer, long answers fold',
  covers: ['page:home'],
  async run({ page, home, workspace, open, must, python, orchAsPerson, shot }) {
    const tid = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])',
      'Picks page for the lunch site').trim();
    // the helper tool whose saved conversations are "chat" lines, and where its file for this session goes (read
    // from the adapter data: no tool is named here)
    const tool = JSON.parse(python('import json, sys; from orch import agentsdata\n'
      + 'for n, a in agentsdata.load()["adapters"].items():\n'
      + '    h = (a.get("session") or {}).get("chat_files") or {}\n'
      + '    if h.get("lines") == "chat":\n'
      + '        print(json.dumps({"name": n, "file": h["home"] + "/" + h["glob"].replace("*", "-lunch").replace("{session}", sys.argv[1])})); break', SID));
    python('import sys; from pathlib import Path; from orch import tickets; tickets.record_session(Path.cwd(), sys.argv[1], sys.argv[2], sys.argv[3], "here")', tid, tool.name, SID);
    const art = path.join(workspace, '.orch', 'tickets', tid, 'artifacts');
    fs.mkdirSync(art, { recursive: true });
    const png = await page.evaluate(() => [1280, 1920, 390].map(w => {
      const c = document.createElement('canvas'); c.width = w; c.height = 800;
      const x = c.getContext('2d'); x.fillStyle = '#1f4d45'; x.fillRect(0, 0, w, 800);
      x.fillStyle = '#f3efe6'; x.font = '40px sans-serif'; x.fillText('Our picks · ' + w, 24, 80);
      return c.toDataURL('image/png').split(',')[1];
    }));
    [1280, 1920, 390].forEach((w, i) => fs.writeFileSync(path.join(art, 'picks-' + w + '.png'), Buffer.from(png[i], 'base64')));
    fs.writeFileSync(path.join(art, 'picks.html'), '<!doctype html><title>Picks</title><h1>Our picks for Lisbon</h1><p>Three days, chosen by the family vote.</p>');
    const rel = '.orch/tickets/' + tid + '/artifacts/';
    let n = 0;
    const at = () => new Date(Date.UTC(2026, 11, 6, 9, 0, n++)).toISOString();
    const use = (id, name, input) => ({ type: 'assistant', timestamp: at(), uuid: 'a' + id, message: { content: [{ type: 'tool_use', id, name, input }] } });
    const res = (id, text, err) => ({ type: 'user', timestamp: at(), uuid: 'r' + id, message: { content: [{ type: 'tool_result', tool_use_id: id, content: text, is_error: !!err }] } });
    const say = (uuid, text) => ({ type: 'assistant', timestamp: at(), uuid, message: { content: [{ type: 'text', text }] } });
    const long = ['Here is what changed, file by file:'].concat(Array.from({ length: 40 }, (_, i) => '- line ' + (i + 1) + ' of the long answer')).join('\n');
    const rows = [
      { type: 'user', timestamp: at(), uuid: 'u0', message: { content: 'Put the new picks page on the lunch site.' } },
      use('c1', 'Bash', { command: 'uv run pytest -q tests/test_picks.py' }),
      res('c1', 'Exit code 1\n....F\nFAILED tests/test_picks.py::test_phone_width - 412 != 390\n1 failed, 37 passed in 2.38s', true),
      use('c2', 'Edit', { file_path: '/ws/picks.css', old_string: 'width:412px', new_string: 'width:100%' }),
      res('c2', 'The file was updated.'),
      use('c3', 'Bash', { command: 'uv run pytest -q tests/test_picks.py' }),
      res('c3', '......\n38 passed in 2.41s'),
      use('c4', 'Bash', { command: 'node shoot.js && cp shots/*.png ' + rel + 'picks-1280.png ' + rel + 'picks-1920.png ' + rel + 'picks-390.png' }),
      res('c4', 'saved 3 pictures'),
      use('c5', 'Write', { file_path: '/ws/' + rel + 'picks.html', content: '<h1>Our picks</h1>' }),
      res('c5', 'File created successfully'),
      use('c6', 'Bash', { command: 'gh pr create --fill' }),
      res('c6', 'Creating pull request for feat/picks into develop\n\n' + PR + '\n'),
      use('c7', 'Bash', { command: 'orch publish ' + rel + 'picks.html' }),
      res('c7', 'Shared: https://publish.example.org/f/f_8k2pq#k=demo-key\n'),
      use('c8', 'Bash', { command: 'orch services share ' + rel }),
      res('c8', 'Open http://127.0.0.1:8789/picks.html\n'),
      say('t1', 'The picks page is ready. It looks like the drawing you sent, and the tests pass. Game link: ' + TOKEN_LINK),
      { type: 'user', timestamp: at(), uuid: 'u1', message: { content: 'What changed exactly?' } },
      say('t2', long),
    ];
    const file = path.join(home, tool.file);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, rows.map(r => JSON.stringify(r)).join('\n') + '\n');

    const sess = { id: tid, key: '', title: 'Picks page for the lunch site', kind: null, name: null, pinned: true, parent: null, small: [],
      status: 'idle', word: 'Idle', detail: '', waiting_on: [], question: null, tool: 'Helper', model: 'Opus', mode: 'live', opened_at: null,
      open_seconds: 600, idle_seconds: 60, closes_in_seconds: null, last_at: null, lines: [], open: true, running: true };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const r = await route.fetch();
      if (r.status() !== 200) return route.fulfill({ response: r });
      const st = await r.json(), into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
      }
      route.fulfill({ response: r, json: st });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [sess] } }));
    await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    try {
      await open('#home');
      await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
      await page.evaluate(id => window.LiveLayer.open(id), tid);
      const chat = page.locator(`#live-dock [data-live-chat="${tid}"]`);
      const answer = chat.locator('.live-chat-msg[data-w="h"]').filter({ hasText: 'The picks page is ready' });
      await answer.waitFor({ timeout: 20000 });
      // ORCH-6743: a link with a token shows and opens as it is, nothing masked
      must((await answer.locator(`a[href="${TOKEN_LINK}"]`).innerText()) === TOKEN_LINK, 'the link with a token is not shown whole');
      await page.waitForFunction(() => { const im = document.querySelector('#live-dock .chat-compare img'); return im?.complete && im.naturalWidth > 0; }, null, { timeout: 15000 });

      // the folded line names the outcome: 8 things, the test result, 3 pictures; it starts closed
      const line = answer.locator('details.activity > summary');
      const said = (await line.innerText()).replace(/\s+/g, ' ');
      must(/Did 8 things/.test(said) && /38 tests passed/.test(said) && /3 pictures/.test(said), 'the folded line does not name the outcome: ' + said);
      must(!(await answer.locator('details.activity').evaluate(d => d.open)), 'the steps are open before a click');
      await line.click();
      const failed = answer.locator('details.activity-step[data-state="failed"]');
      await failed.waitFor();
      must(await failed.evaluate(d => d.open), 'the failed step is not open in the timeline');
      must((await failed.innerText()).includes('test_phone_width'), 'the failed step does not name the failing test');
      must((await answer.locator('.activity-step').count()) === 8, 'the timeline does not list every step');
      await shot?.('chat-results-steps', answer.locator('details.activity'));

      // results: the same page at three widths is ONE picture with the widths as tabs (ORCH-3275), the draft shows in
      // its frame, the pull request is a card with Copy link
      const widths = answer.locator('.chat-compare');
      must(/Picks at 3 widths/.test(await widths.innerText()), 'the three widths are not one picture with tabs');
      must((await widths.locator('.chat-compare-tabs button').count()) === 3, 'the widths are not tabs');
      await widths.locator('.chat-compare-tabs button', { hasText: 'Phone 390' }).click();
      must((await widths.locator('img').getAttribute('src')).includes('picks-390.png'), 'the phone tab does not show the phone picture');
      must((await answer.locator('.result[data-type="page"] iframe').count()) === 1, 'the HTML draft is not shown big in its frame');
      const prCard = answer.locator('.chat-pr');  // ORCH-3275: ONE pull request card that grows (checks, merge line, merged)
      must((await prCard.innerText()).includes('Pull request 33'), 'the pull request is not a card');
      must(await prCard.getByRole('button', { name: /Copy link/ }).isVisible(), 'the pull request card has no Copy link');
      const rows = answer.locator('.result-row');
      must((await rows.count()) === 2, 'the publish link and the preview are not rows');
      const pub = rows.filter({ hasText: 'Private link' });
      must(await pub.getByRole('link', { name: /Open/ }).getAttribute('href') === 'https://publish.example.org/f/f_8k2pq#k=demo-key', 'the publish row does not open the link');
      await pub.getByRole('button', { name: /Copy link/ }).click();
      await page.locator('.ui-toast').first().waitFor();
      must(/Preview of picks\.html[\s\S]*Runs on the computer with orch · port 8789/.test(await rows.filter({ hasText: 'Preview' }).innerText()), 'the preview does not say what it is and where it runs');

      // a long answer shows its first lines and Show all
      const longMsg = chat.locator('.live-chat-msg[data-w="h"]').filter({ hasText: 'Here is what changed' });
      must(!(await longMsg.innerText()).includes('line 40 of the long answer'), 'the long answer is not folded');
      await longMsg.getByRole('button', { name: 'Show all' }).click();
      await longMsg.getByText('line 40 of the long answer').waitFor();
      await answer.locator('details.activity > summary').click();  // folded again: the answer and its cards
      await shot?.('chat-results', answer.locator('.chat-compare'));
      await shot?.('chat-token-link', answer.locator(`a[href="${TOKEN_LINK}"]`));
      await shot?.('chat-results-links', answer.locator('.result-rows'));

      // after a reload everything comes back from the transcript
      await page.reload();
      await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
      await page.evaluate(id => window.LiveLayer.open(id), tid);
      await page.locator(`#live-dock [data-live-chat="${tid}"] .chat-pr`).waitFor({ timeout: 20000 });
    } finally {
      // leave the page first: an open chat would read the files again while they are taken away (a 404 in its frame)
      await page.goto('about:blank').catch(() => {});
      try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* already closed */ }
      for (const f of fs.readdirSync(art)) fs.rmSync(path.join(art, f));
    }
  },
};
