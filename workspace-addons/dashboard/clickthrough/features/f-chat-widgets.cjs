// The Chat's own widgets (ORCH-3275), found in 7 days of helper chats and kept by the owner: orch said no and what
// the helper did instead; the plan that ticks with chips on done steps; ONE pull request card (failing check open, the
// merge queue line); ticket mentions as chips and a line when the helper changed another ticket; the handover as one
// line; a second opinion with open findings in full and fixed ones as a count; before and after as a slider with the
// widths as tabs; Usage only when it blocks (a For you card); a service that stopped, with Start again; quiet lines in
// the fold (pushed, secret check, lesson, message sent, new ticket, cost). The conversation is a real transcript of the helper tool
// file in the throw-away home, read through GET /api/talk/<ticket> like a live one (no helper runs here).
const fs = require('node:fs');
const path = require('node:path');

const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const SERVICES = { name: 'services', label: 'Services', icon: 'power', active: true, removable: true, shipped: false,
  description: 'Background jobs.' };
const SID = '3275c0de-0000-4000-8000-00000000c4a7';
const PR = 'https://github.com/standin/lunch/pull/33';

module.exports = {
  name: 'Chat widgets: orch said no, live plan, one pull request card, chips, handover, second opinion, before/after, Usage, service, quiet lines',
  covers: ['page:home'],
  async run({ page, home, workspace, open, must, python, orchAsPerson, shot }) {
    const make = title => JSON.parse(python('import sys, json; from pathlib import Path; from orch import tickets; t = tickets.create(Path.cwd(), sys.argv[1], "agent:standin"); print(json.dumps({"id": t["id"], "key": t.get("key") or t["id"]}))', title).trim());
    const t = make('Picks page for the lunch site');
    const other = make('Lisbon trip: book the flights');
    const tid = t.id;
    // the helper tool whose saved conversations are "chat" lines, where its file for this session goes, and another
    // built-in tool that gives the second opinion (read from the adapter data: no tool is named here)
    const tool = JSON.parse(python('import json, sys; from orch import adapters, agentsdata\n'
      + 'reg = agentsdata.load()["adapters"]\n'
      + 'for n, a in reg.items():\n'
      + '    h = (a.get("session") or {}).get("chat_files") or {}\n'
      + '    if h.get("lines") == "chat":\n'
      + '        r = next(x for x in adapters.builtin_names() if x not in (n, "generic"))\n'
      + '        print(json.dumps({"name": n, "file": h["home"] + "/" + h["glob"].replace("*", "-lunch").replace("{session}", sys.argv[1]), "reviewer": r, "reviewerLabel": adapters.load(r)["label"]})); break', SID));
    python('import sys; from pathlib import Path; from orch import tickets; tickets.record_session(Path.cwd(), sys.argv[1], sys.argv[2], sys.argv[3], "here")', tid, tool.name, SID);
    orchAsPerson('check', 'add', tid, 'Build the picks page');
    orchAsPerson('check', 'add', tid, 'First deploy');
    orchAsPerson('check', 'add', tid, 'Look at the live page');
    orchAsPerson('check', 'done', tid, 'c1', '--pr', PR, '--summary', 'Picks page built');
    const art = path.join(workspace, '.orch', 'tickets', tid, 'artifacts');
    fs.mkdirSync(art, { recursive: true });
    const png = await page.evaluate(() => ['#7a4a2a', '#1f4d45'].map(bg => [1280, 390].map(w => {
      const c = document.createElement('canvas'); c.width = w; c.height = 700;
      const x = c.getContext('2d'); x.fillStyle = bg; x.fillRect(0, 0, w, 700);
      x.fillStyle = '#f3efe6'; x.font = '36px sans-serif'; x.fillText('Lunch home · ' + w, 24, 72);
      return c.toDataURL('image/png').split(',')[1];
    })));
    const names = [];
    ['before', 'after'].forEach((ba, i) => [1280, 390].forEach((w, j) => {
      const n = 'home-' + ba + '-' + w + '.png';
      names.push(n);
      fs.writeFileSync(path.join(art, n), Buffer.from(png[i][j], 'base64'));
    }));
    const rel = '.orch/tickets/' + tid + '/artifacts/';
    let n = 0;
    const at = () => new Date(Date.UTC(2026, 11, 6, 9, 0, n++)).toISOString();
    const use = (id, name, input) => ({ type: 'assistant', timestamp: at(), uuid: 'a' + id, message: { id: 'm' + id, model: 'opus-5-5',
      usage: { input_tokens: 2000, cache_read_input_tokens: 40000, output_tokens: 1500 }, content: [{ type: 'tool_use', id, name, input }] } });
    const res = (id, text, err) => ({ type: 'user', timestamp: at(), uuid: 'r' + id, message: { content: [{ type: 'tool_result', tool_use_id: id, content: text, is_error: !!err }] } });
    const say = (uuid, text) => ({ type: 'assistant', timestamp: at(), uuid, message: { id: 'm' + uuid, model: 'opus-5-5',
      usage: { input_tokens: 2000, output_tokens: 800 }, content: [{ type: 'text', text }] } });
    const review = ['Findings, most serious first:', '1. **High** - picks.css:12 the phone layout keeps three columns',
      '2. [Medium] The nightly deploy has no lock, two runs could overlap', '- Low: a comment names the wrong folder'].join('\n');
    const rows = [
      { type: 'user', timestamp: at(), uuid: 'u0', message: { content: 'Put the new picks page on the lunch site.' } },
      use('c1', 'Bash', { command: 'orch services restart web' }),
      res('c1', 'Refused: A helper shell cannot change services here while helpers are active; use orch ask to ask the person.'),
      use('c2', 'Bash', { command: 'orch ask ' + tid + ' "Restart the preview?" --option Yes --option No' }),
      res('c2', 'Asked q1, waiting.'),
      use('c3', 'Bash', { command: 'git diff origin/develop... | ' + tool.reviewer + ' exec "Review this diff for bugs."' }),
      res('c3', review),
      use('c4', 'Edit', { file_path: '/ws/picks.css', old_string: 'columns:3', new_string: 'columns:1' }),
      res('c4', 'The file was updated.'),
      use('c5', 'Bash', { command: 'orch secret scan --file report.md' }),
      res('c5', 'No secrets found.'),
      use('c6', 'Bash', { command: 'git push -u origin feat/picks' }),
      res('c6', 'To github.com:standin/lunch.git\n * [new branch]      feat/picks -> feat/picks'),
      use('c7', 'Bash', { command: 'gh pr create --fill' }),
      res('c7', 'Creating pull request for feat/picks into develop\n\n' + PR + '\n'),
      use('c8', 'Bash', { command: 'orch pull-requests queue add ' + PR + ' --ticket ' + tid }),
      res('c8', 'In line: 2nd.'),
      use('c9', 'Bash', { command: 'orch ticket new "Map of the picks" --parent ' + tid }),
      res('c9', 'Created ORCH-971 "Map of the picks" [t_mapmap1]'),
      use('c10', 'Bash', { command: 'orch ticket status ' + other.key + ' review' }),
      res('c10', other.key + ' is in Review now.'),
      use('c11', 'Bash', { command: 'orch lessons add "The lunch deploy needs the sync key; run it from the run card" --ticket ' + tid }),
      res('c11', 'Saved. Helpers read it from their next start.'),
      use('c12', 'Bash', { command: 'orch relay send Management "Are the two DNS records right?"' }),
      res('c12', 'Message sent to Management.\nWhat left this machine: the text (31 characters).'),
      use('c13', 'Bash', { command: 'orch usage ask Reviews' }),
      res('c13', 'Exit code 3\nNo room for Reviews: over today\'s limit of 5.', true),
      use('c14', 'Bash', { command: 'node shoot.js && cp shots/*.png ' + names.map(x => rel + x).join(' ') }),
      res('c14', 'saved 4 pictures'),
      use('c15', 'Bash', { command: 'orch ticket summary ' + tid + ' "Picks page built and in the merge queue; deploy and a look are left."' }),
      res('c15', 'Summary saved.'),
      say('t1', 'The picks page is ready and in the merge queue. I moved ' + other.key + ' along, since the flights are booked.'),
    ];
    const file = path.join(home, tool.file);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, rows.map(r => JSON.stringify(r)).join('\n') + '\n');

    const sess = { id: tid, key: '', title: 'Picks page for the lunch site', kind: null, name: null, pinned: true, parent: null, small: [],
      status: 'idle', word: 'Idle', detail: '', waiting_on: [], question: null, tool: 'Helper', model: 'Opus', mode: 'live', opened_at: null,
      open_seconds: 600, idle_seconds: 60, closes_in_seconds: null, last_at: null, lines: [], open: true, running: true };
    // the Pull requests add-on's fields on the ticket (its refresh writes them; no add-on runs here)
    const prExt = { pr: '#33', checks: 'Failed', failed: ['Phone layout'], merge: 'Blocked' };
    const withExt = x => (x && x.id === tid ? { ...x, ext: { ...(x.ext || {}), 'pull-requests': prExt } } : x);
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const r = await route.fetch();
      if (r.status() !== 200) return route.fulfill({ response: r });
      const st = await r.json(), into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name && a.name !== SERVICES.name), LIVE, SERVICES];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
        if (Array.isArray(into.tickets)) into.tickets = into.tickets.map(withExt);
        if (Array.isArray(st.upsert)) st.upsert = st.upsert.map(withExt);  // a changed ticket comes as a delta row
      }
      route.fulfill({ response: r, json: st });
    });
    await page.route(/\/api\/ticket\/t_[a-z0-9]+(\?.*)?$/, async route => {
      const r = await route.fetch();
      if (r.status() !== 200) return route.fulfill({ response: r });
      const body = await r.json();
      route.fulfill({ response: r, json: body && body.ticket ? { ...body, ticket: withExt(body.ticket) } : withExt(body) });
    });
    await page.route(/\/api\/addon-read\?addon=services&verb=list/, route => route.fulfill({ json: { services: [{ id: 'web', name: 'Preview of the picks page',
      state: 'failing', auto: true, since: '2026-12-06T09:00:30Z', made_by: { ticket: tid },
      question: { text: 'It stopped 10 times in the last 10 minutes: another program uses its address.' } }], unreadable: [] } }));
    const started = [];
    await page.route(/\/api\/act$/, async route => {
      const body = JSON.parse(route.request().postData() || '{}');
      if (body.op === 'addon.act' && body.args?.addon === 'services') { started.push(body.args); return route.fulfill({ json: { ok: true, text: 'Started.' } }); }
      return route.fallback();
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

      // ORCH-4519: your own message can be marked (the highlight is not the bubble's colour) and copied in one click
      const mine = chat.locator('.live-chat-msg[data-w="y"]').filter({ hasText: 'Put the new picks page' });
      const words = mine.locator('p');
      await words.click({ clickCount: 3 });
      must(/Put the new picks page/.test(await page.evaluate(() => String(getSelection()))), 'your own message cannot be marked');
      const colours = await words.evaluate(e => ({ mark: getComputedStyle(e, '::selection').backgroundColor, bubble: getComputedStyle(e).backgroundColor }));
      must(colours.mark !== colours.bubble, 'the marking has the colour of the bubble, so it does not show: ' + colours.mark);
      await shot?.('chat-marked', mine);
      await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
      await mine.getByRole('button', { name: 'Copy message' }).click();
      must(await page.evaluate(() => navigator.clipboard.readText()) === 'Put the new picks page on the lunch site.', 'Copy message did not copy the message');
      await page.evaluate(() => getSelection().removeAllRanges());

      // the plan ticks: 1 of 3 done, the done step carries its pull request as a chip; no separate step-done row
      const plan = chat.locator('.chat-plan');
      await plan.waitFor();
      must(/1 of 3 done/.test(await plan.innerText()), 'the plan does not say how far it is');
      must(await plan.locator('.chat-plan-step[data-state="done"] .chip', { hasText: 'Pull request 33' }).count() === 1, 'the done step has no chip for its pull request');
      must(!(await chat.innerText()).includes('Step 1 done'), 'a separate step-done row is still there');
      await shot?.('chat-widgets-plan', plan);

      // orch said no: the command, the reason and what the helper did instead
      const no = answer.locator('.chat-note[data-kind="refused"]');
      const noText = (await no.innerText()).replace(/\s+/g, ' ');
      must(/orch said no to orch services restart web: A helper shell cannot change services/.test(noText), 'the refusal does not say what and why: ' + noText);
      must(/What the helper did instead: Asked you a question on the ticket/.test(noText), 'the refusal does not say what the helper did instead: ' + noText);

      // a second opinion: open findings in full, most serious first; the one whose file was changed counts as fixed
      const rev = answer.locator('.chat-review');
      const revText = (await rev.innerText()).replace(/\s+/g, ' ');
      must(revText.includes('by ' + tool.reviewerLabel + ' · 2 open findings · 1 likely fixed'), 'the second opinion does not count open and fixed: ' + revText);
      must((await rev.locator('.chat-review-list').first().locator('.badge').first().innerText()) === 'Medium', 'open findings are not most serious first');

      // Usage only when it blocks: a For you card that opens Usage
      const you = answer.locator('.chat-foryou');
      must(/Usage stopped a step[\s\S]*No room for Reviews/.test(await you.innerText()), 'Usage that blocked is no For you card');
      must(await you.getByRole('link', { name: 'Open Usage' }).getAttribute('href') === '#addon/usage', 'the For you card does not open Usage');
      await shot?.('chat-widgets-notes', no);

      // another ticket changed: a line with its chip; its key in the words is a chip that opens it
      const moved = answer.locator('.chat-note[data-kind="ticket"]');
      must((await moved.innerText()).replace(/\s+/g, ' ').includes('Moved ' + other.key + ' to Review'), 'the change of another ticket is not shown');
      const chip = answer.locator('.live-talk-words a.ticket-chip', { hasText: other.key });
      must(await chip.getAttribute('href') === '#ticket/' + encodeURIComponent(other.id), 'the ticket key in the answer is no chip that opens it');

      // ONE pull request card: the failing check open, the merge queue line
      const pr = answer.locator('.chat-pr');
      must(await pr.count() === 1, 'the pull request is not one card');
      await pr.filter({ hasText: 'Phone layout' }).waitFor({ timeout: 15000 }).catch(() => {});  // the add-on's fields come with the ticket
      const prText = (await pr.innerText()).replace(/\s+/g, ' ');
      must(/Pull request 33/.test(prText) && /Phone layout/.test(prText) && /In the merge queue/.test(prText), 'the pull request card misses its checks or its line: ' + prText);
      await shot?.('chat-widgets-pr', pr);

      // before and after: a slider, the two widths as tabs
      const cmp = answer.locator('.chat-compare');
      must(/Home: before and after/.test(await cmp.innerText()), 'the before and after pictures are not one slider');
      const tabs = cmp.locator('.chat-compare-tabs button');
      must(await tabs.count() === 2, 'the widths are not tabs on the slider');
      await cmp.locator('input[type="range"]').fill('25');
      must(await cmp.locator('.chat-compare-pair').evaluate(e => e.style.getPropertyValue('--cut')) === '25%', 'the slider does not move');
      await tabs.nth(1).click();
      must(await tabs.nth(1).getAttribute('aria-pressed') === 'true', 'the phone tab does not open');
      must((await cmp.locator('.chat-compare-before').getAttribute('src')).includes('home-before-390.png'), 'the phone tab does not show the phone pictures');
      await page.waitForFunction(() => { const im = document.querySelector('#live-dock .chat-compare-after'); return im?.complete && im.naturalWidth > 0; }, null, { timeout: 15000 });
      await shot?.('chat-widgets-compare', cmp);

      // the handover is one line that opens the ticket
      const hand = answer.locator('.chat-note[data-kind="handover"]');
      must(/Handover written on[\s\S]*2 things still open/.test(await hand.innerText()), 'the handover is not one line with what is open');

      // quiet lines in the fold: pushed, secret check, lesson, sent, new ticket, cost
      await answer.locator('details.activity > summary').click();
      await answer.locator('details.activity[open] .activity-cost').waitFor({ timeout: 10000 });
      const fold = (await answer.locator('details.activity').innerText()).replace(/\s+/g, ' ');
      for (const w of ['Pushed commits to feat/picks (a new branch)', 'Secret check: nothing found', 'Saved a lesson for later helpers', 'Sent a message to the workspace Management',
        'Made a new ticket ORCH-971: Map of the picks', 'Put pull request 33 in the merge queue', 'This answer cost about $']) must(fold.includes(w), 'the fold misses the quiet line: ' + w + ' in: ' + fold);
      await shot?.('chat-widgets-fold', answer.locator('details.activity'));
      await answer.locator('details.activity > summary').click();

      // a service of this ticket that keeps stopping: Start again
      const svc = chat.locator('.chat-service');
      await svc.waitFor({ timeout: 20000 });
      must(/Preview of the picks page keeps stopping/.test(await svc.innerText()), 'the stopped service is not shown');
      await svc.getByRole('button', { name: 'Start again' }).click();
      for (let i = 0; i < 20 && !started.length; i++) await page.waitForTimeout(100);
      must(started.length === 1 && started[0].verb === 'start' && started[0].target === 'web', 'Start again did not ask Services to start it');
      await shot?.('chat-widgets', answer);

      // after a reload everything comes back from the transcript and the ticket
      await page.reload();
      await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
      await page.evaluate(id => window.LiveLayer.open(id), tid);
      await page.locator(`#live-dock [data-live-chat="${tid}"] .chat-pr`).waitFor({ timeout: 20000 });
      await page.locator(`#live-dock [data-live-chat="${tid}"] .chat-plan`).waitFor({ timeout: 20000 });
    } finally {
      // the open chat stays remembered in this browser (the lane's next click-throughs share it): forget it, or the
      // next one's Home opens it again and asks for the pictures removed below (404, ORCH-3900)
      await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith('orch.live.layer')).forEach(k => localStorage.removeItem(k))).catch(() => {});
      await page.goto('about:blank').catch(() => {});
      for (const x of [tid, other.id]) { try { orchAsPerson('ticket', 'status', x, 'dropped'); } catch (e) { /* already closed */ } }
      for (const f of fs.readdirSync(art)) fs.rmSync(path.join(art, f));
    }
  },
};
