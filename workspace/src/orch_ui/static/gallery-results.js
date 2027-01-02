/* gallery.html: the result widgets section (results.js). Demo content only, nothing here is product data.
   Size and state come from the switches, or from the address for screenshots: gallery.html?rw=lg,error#result-widgets */
(() => {
  'use strict';
  const q = s => document.querySelector(s);
  const LOG = ['15:04:01 node --test tests/insights.test.js', '15:04:02 ✔ counts skills per day (41 ms)', '15:04:02 ✔ counts keys that were never used (9 ms)',
    '15:04:03 ✔ empty workspace shows zero, not an error (6 ms)', '15:04:03 ✔ week view adds up to the day view (17 ms)', '15:04:03 ℹ tests 14 · pass 14 · fail 0'].join('\n');
  const CODE = ['def keep_name(old, new):', '    # the first name stays, links keep working', '    if old.name == new.name:', '        return old.name',
    '    return unique(new.name)', '', 'def unique(name):', '    stem, ext = split(name)', '    return f"{stem}-2{ext}"'].join('\n');
  const MD = ['# Release notes, week 46', 'Two changes are ready for review. Nothing needs a decision from you.', '',
    '- Phone pages no longer scroll sideways.', '- Files and notes can be added to a ticket.', '- The Steer button is on every working ticket.', '',
    '## Known gaps', 'The usage chart is still a draft. The newsletter waits for a date.'].join('\n');
  const DATA = JSON.stringify({theme: 'dark', widths: [1280, 1920, 390], limits: {file_mb: 25, live_helpers: 6}, phone: {questions: true, until: '10:50'}}, null, 2);
  const CSV = 'Plan,Per month,Per year\nStarter,19,190\nTeam,49,490\nCompany,129,1290\nExtra seat,9,90\nNonprofit,0,0\n';
  const S = 'samples/';
  const ITEMS = [
    {type: 'md', name: 'release-notes.md', meta: 'Document · 9 lines', text: MD, download: S + 'sample-notes.md'},
    {type: 'text', name: 'test-run.log', meta: 'Log · 6 lines', text: LOG, download: S + 'sample-message.txt'},
    {type: 'code', name: 'attach.py', meta: 'Code · 9 lines', text: CODE},
    {type: 'data', name: 'settings.json', meta: 'Data · 4 keys', text: DATA, download: S + 'sample-hours.json'},
    {type: 'table', name: 'price-list.csv', meta: 'Table · 3 columns · 6 rows', text: CSV, numeric: [1, 2], download: S + 'sample-responses.csv'},
    {type: 'page', name: 'phone-widths.html', meta: 'Web page', src: S + 'sample-page.html', href: S + 'sample-page.html'},
    {type: 'pdf', name: 'offer-acme.pdf', meta: 'PDF · 1 page', pages: 1, src: S + 'sample-summary.pdf', href: S + 'sample-summary.pdf', download: S + 'sample-summary.pdf'},
    {type: 'picture', name: 'invoices-october.svg', meta: 'Picture · 680 × 380', width: 680, height: 380, src: S + 'sample-poster.svg', alt: 'October invoices with the Export CSV button', href: S + 'sample-poster.svg', download: S + 'sample-poster.svg'},
    {type: 'video', name: 'walkthrough.webm', meta: 'Video · 0:02', duration: '0:02', src: S + 'sample-clip.webm', poster: S + 'sample-poster.svg', download: S + 'sample-clip.webm'},
    {type: 'audio', name: 'voice-note.wav', meta: 'Audio · 0:01', duration: '0:01', src: S + 'sample-tone.wav', transcript: 'Please keep the old file name, and add a note for the support team.', download: S + 'sample-tone.wav'},
    {type: 'chart', name: 'Uses by day', meta: 'Chart · 7 days', labels: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'], values: [41, 56, 38, 72, 88, 12, 9], labelName: 'Day', unit: 'Uses'},
    {type: 'change', name: 'Phone width fix', meta: 'Change · 4 files', checks: '3 of 12 green',
      files: [['dashboard/static/home.css', 48, 12], ['dashboard/static/shell.css', 31, 9], ['dashboard/pages/home.js', 22, 14], ['tests/test_phone_width.py', 23, 3]],
      diff: '@@ home.css @@\n- .home { min-width: 480px; }\n+ .home { min-width: 0; }\n+ .home .card { overflow-wrap: anywhere; }'},
    {type: 'pr', name: 'Pull request 1318', meta: 'Pull request · draft', status: 'draft', title: 'Phone pages no longer scroll sideways', href: '#result-widgets',
      checks: [{name: 'Tests on Linux', state: 'pass'}, {name: 'Tests on Windows', state: 'pass'}, {name: 'Tests on macOS', state: 'pass'}, {name: 'Page check', state: 'run'}, {name: 'Word check', state: 'fail'}]},
    {type: 'archive', name: 'export-november.zip', meta: 'Archive · 14 files', total: 14, download: S + 'sample-print.zip',
      files: [['tickets.csv', '48 KB'], ['files/home-390.png', '212 KB'], ['files/offer-acme.pdf', '1.1 MB'], ['files/release-notes.md', '3 KB']]},
    {type: 'link', name: 'Notes on phone widths', meta: 'wiki.example.com', href: 'https://wiki.example.com/phone-widths'},
    {type: 'file', name: 'layout-v3.sketch', meta: 'File · 4.2 MB', size: 4404019, download: S + 'sample-print.zip'}
  ];
  const STATES = ['ready', 'empty', 'loading', 'error', 'large'];
  // too big: the text kinds keep a first part to show; the rest shows the sentence only
  const bigItem = it => Object.assign({}, it, {shown: 3, state: 'large'});
  const emptyItem = it => Object.assign({}, it, {text: '', rows: undefined, values: [], files: [], checks: it.type === 'pr' ? [] : it.checks, href: it.type === 'link' ? '' : it.href, state: 'empty'});
  function shape(it, state) { return state === 'large' ? bigItem(it) : state === 'empty' ? emptyItem(it) : Object.assign({}, it, {state}); }

  function render(size, state) {
    const host = q('#rw-grid'); if (!host || !window.UI || !UI.result) return;
    host.className = 'result-grid' + (size === 'lg' ? ' big' : '');
    const list = ITEMS.map(it => shape(it, state));
    host.replaceChildren(...list.map((it, i) => UI.result(it, {size, list, index: i, onRetry: () => UI.toast?.('Trying again (demo).')})));
    const say = q('#rw-say'); if (say) say.textContent = '16 widgets · ' + (size === 'lg' ? 'big' : 'small') + ' · ' + {ready: 'loaded', empty: 'empty', loading: 'loading', error: 'error', large: 'too big'}[state];
  }
  function strip() {
    const host = q('#rw-states'); if (!host) return;
    ['table', 'picture', 'pr'].forEach(type => {
      const it = ITEMS.find(x => x.type === type), row = document.createElement('div'); row.className = 'result-grid';
      STATES.forEach(st => row.append(UI.result(shape(it, st), {size: 'sm'})));
      host.append(row);
    });
    // ORCH-6751: a file that was deleted since the list was read: nothing to open or download
    const gone = document.createElement('div'); gone.className = 'result-grid';
    gone.append(UI.result({type: 'md', name: 'Price check', meta: 'price-check.md', state: 'gone'}, {size: 'sm'}));
    host.append(gone);
    // ORCH-2347: a pull request card says the reference's live state word; a conflict says when its checks start
    const pr = ITEMS.find(x => x.type === 'pr'), live = document.createElement('div'); live.className = 'result-grid';
    ['conflict', 'checks failed', 'ready to merge'].forEach(status => live.append(UI.result(Object.assign({}, pr, {status, checks: [], meta: 'Pull request · ' + status}), {size: 'sm'})));
    host.append(live);
    // ORCH-5078: a page served on the workspace's own computer, seen from another device: words, no link
    const far = document.createElement('div'); far.className = 'result-links';
    far.append(UI.result({type: 'link', plain: true, name: '127.0.0.1:8765/draft', meta: 'Runs on the workspace\'s computer'}, {size: 'sm'}));
    host.append(far);
  }
  // ORCH-3564: a helper's own subagents as one small card each
  function subagents() {
    const host = q('#rw-subagent');
    if (!host || !UI.subagent) return;
    const md = window.FileViewer && window.FileViewer.renderMd ? t => window.FileViewer.renderMd(t) : null;
    const ago = s => new Date(Date.now() - s * 1000).toISOString();
    const time = t => t ? new Date(t).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hour12: false}) : '';
    const report = '**DEV factory dlh-da-chn-dev-adf01**\n\n- Pipeline `Copy_Binary_MENDIX_to_Datahublz`: confirmed. Only user of `Sink_Binary_Mendix`.\n- Trigger `Daily_mendix_04_55`: confirmed, runs at 03:55 UTC.\n- Linked service `OldAzureBlobStorageMendix`: confirmed.';
    host.append(
      UI.subagent({name: 'Verify ADF slice (PROD)', engine: 'Claude', state: 'running', at: ago(178), since: ago(178)}, {key: 'g-sub-run'}),
      UI.subagent({name: 'Verify ADF slice (DEV)', engine: 'Claude', state: 'done', at: '2026-12-09T10:38:00Z', end: '2026-12-09T10:44:00Z',
        teaser: 'DEV factory dlh-da-chn-dev-adf01 Pipeline Copy_Binary_MENDIX_to_Datahublz: confirmed. Only user of Sink_Binary_Mendix. Trigger Daily_mendix_04_55: confirmed, runs at 03:55 UTC.',
        text: report, tech: {task: 'abead45a137a7875a', tool: 'toolu_0155P4MX9PiEipTD9KBi4Y55', file: '…/tasks/abead45a137a7875a.output'}},
        {key: 'g-sub-done', md, time, onAsk: () => {}}),
      UI.subagent({name: 'Review of the change', engine: 'Codex', state: 'failed', at: '2026-12-09T10:46:00Z',
        teaser: 'Ended without output: could not write the report file.', text: 'The run ended without output. It could not write review.md (the folder is read-only).', tech: {task: 'b77e'}},
        {key: 'g-sub-fail', md, time}));
  }
  // ORCH-3273: the same results inside a chat answer
  function chat() {
    const act = q('#rw-activity'), host = q('#rw-chat');
    if (!act || !host || !UI.activity) return;
    const ok = [
      {id: 'a1', words: 'Read picks.html', state: 'ok'},
      {id: 'a2', words: 'Edited picks.css', state: 'ok', plus: 12, minus: 3, cmd: '', out: ''},
      {id: 'a3', words: 'Ran pytest', state: 'ok', cmd: 'uv run pytest -q tests/test_picks.py', out: '......................................\n38 passed in 2.41s', test: {passed: 38, failed: 0, names: []}},
      {id: 'a4', words: 'Ran gh pr create', state: 'ok', cmd: 'gh pr create --fill', out: 'https://github.com/example/travel/pull/33'}];
    const bad = [ok[0], ok[1],
      {id: 'b3', words: 'Ran pytest', state: 'failed', exit: 1, cmd: 'uv run pytest -q tests/test_picks.py', out: '....F\nFAILED tests/test_picks.py::test_phone_width - 412 != 390\n1 failed, 37 passed in 2.38s', out_lines: 3, test: {passed: 37, failed: 1, names: ['tests/test_picks.py::test_phone_width']}}];
    const run = [ok[0], {id: 'c2', words: 'Ran npm test', state: 'running', cmd: 'npm test'}];
    act.append(UI.activity(ok, {pictures: 3}), UI.activity(bad, {open: true}), UI.activity(run, {more: 12}));
    const pics = ITEMS.filter(x => x.type === 'picture').concat([Object.assign({}, ITEMS.find(x => x.type === 'picture'), {name: 'picks-390.svg', meta: 'Phone, 390 wide'})]);
    const pr = ITEMS.find(x => x.type === 'pr'), grid = document.createElement('div'); grid.className = 'result-grid';
    grid.append(UI.result(Object.assign({}, pr, {href: 'https://github.com/example/travel/pull/33'}), {size: 'sm', copy: true}));
    const rows = document.createElement('div'); rows.className = 'result-rows';
    rows.append(UI.resultRow({kind: 'pr', href: 'https://github.com/example/travel/pull/33'}), UI.resultRow({kind: 'link', href: 'https://publish.example.org/f/f_8k2#k=demo', name: 'picks.html'}),
      UI.resultRow({kind: 'preview', href: 'http://127.0.0.1:8789/picks.html', name: 'Preview of picks.html'}));
    host.append(UI.resultStrip(pics), grid, rows);
  }
  // ORCH-3275: the Chat's own widgets, one sample each
  function chatWidgets() {
    const host = q('#rw-chatw');
    if (!host || !UI.plan) return;
    const PR = 'https://github.com/example/travel/pull/33', IMG = (ITEMS.find(x => x.type === 'picture') || {}).src;
    host.append(
      UI.saidNo({kind: 'refused', why: 'Merges go through the merge queue here.'}, {what: 'gh pr merge 33', next: 'Put pull request 33 in the merge queue'}),
      UI.plan([{text: 'Build the picks page', done: true, chips: [{label: 'Pull request 33', icon: 'pull', href: PR}, {label: '3 pictures', icon: 'image'}]},
        {text: 'First deploy', doing: true}, {text: 'An old idea', wont: true}, {text: 'Look at the live page'}], {meta: 'ticks as steps finish'}),
      UI.prCard({url: PR, title: 'Picks page', checks: 'Failed', failed: ['Phone layout'], queued: false, merge: 'Blocked'}),
      UI.prCard({url: PR, title: 'Picks page', checks: 'Running', queued: true, waiting: true}),
      UI.prCard({url: PR, title: 'Picks page', merged: true, mergedAt: '10:04'}),
      UI.ticketChange({what: 'moved', ticket: 'PER-66', to: 'review'}, UI.ticketChip({key: 'PER-66', title: 'Lisbon trip: book the flights', href: '#'})),
      UI.handover({chip: UI.ticketChip({key: 'PER-29', href: '#'}), open: 2, href: '#'}),
      UI.secondOpinion({by: 'Codex', findings: [{sev: 'high', text: 'The deploy runs even when the build failed', fixed: true}, {sev: 'medium', text: 'The nightly run has no lock, two could overlap'},
        {sev: 'low', text: 'A comment names the wrong folder'}]}),
      UI.compare([{label: 'Computer 1280', before: IMG, after: IMG}, {label: 'Phone 390', before: IMG, after: IMG}], {name: 'Home: before and after'}),
      UI.forYou({title: 'Usage stopped a step', text: 'No room for Reviews: over today’s limit of 5. The helper did not spend it.', actions: [{label: 'Open Usage', href: '#'}]}),
      UI.service({id: 'web', name: 'Preview of the map draft', state: 'failing', question: {text: 'It stopped 10 times in 10 minutes: another program uses its address.'}}, {onStart: () => UI.toast?.('Starting (demo).'), href: '#'}),
      // ORCH-7008: the review card inside the chat: with a picture, one that is not finished, put off, Done with Undo open
      UI.chatResult({id: 'g1', label: 'Result · today 14:10', title: 'Trip page with a hotel', text: 'Now with a hotel near the port for the night of 6 May.', open: '#',
        got: [{text: 'Two hotels near the port', note: 'Albergo Molo €96, Casa Cala €82'}, {text: 'Both free on 6 May'}, {text: 'The rest of the page as before'}, {text: 'The map shows both'}],
        shots: ITEMS.filter(x => x.type === 'picture').concat(ITEMS.filter(x => x.type === 'picture')).map((x, i) => ({label: i ? 'On a phone' : 'The page', src: x.src, type: 'img'})), onDone: () => {}, onLater: () => {}}),
      UI.chatResult({id: 'g2', label: 'Result · today 14:10', title: 'Online booking page', got: [{text: 'People can book a table'}, {text: 'A mail confirms it', state: 'missing'}], open: '#',
        left: {tone: 'warn', title: '1 part has no evidence yet'}, then: 'Closes with 1 step not done. Nothing else starts.', done: 'Done, leave 1 open', onDone: () => {}, onLater: () => {}}),
      UI.chatResult({id: 'g5', label: 'Result · yesterday 18:40', title: 'The merge queue check no longer slows this computer down while several helpers work on other tickets at the same time',
        text: 'The Reviewer checked: you answered Use it on 1 Jan, one picture of the built result came after that, the pull request was merged with every check green and every step has its evidence. Nothing else is left to look at here.', open: '#',
        got: [{text: 'While the queue checks a group on this computer with helpers at work, the load stays under 24', note: 'First round in what-makes-the-load-2026-12-31.md: 6 of 7 checks stayed at 24 or below; only the browser page step with 11 helpers went over. Since then all ten checks passed in 121 to 574 seconds.'}],
        blocked: 'A question still waits for your answer in this chat. After that you can press Done.', onDone: () => {}, onLater: () => {}}),
      UI.chatResult({id: 'g3', title: 'Trip page with a hotel', state: 'later', onShow: () => {}}),
      UI.chatResult({id: 'g4', title: 'Trip page with a hotel', state: 'saving'}),
      UI.chatResult({id: 'g6', title: 'Trip page with a hotel', state: 'done', onAgain: () => {}}),
      // ORCH-7038: every card you decide on or look at inside the chat, then an older one, one put off, and the answered lines
      ...chatCards(),
      // ORCH-7039: what only you can do and where a helper is stuck, then an act taken back and a way taken
      ...chatActs(),
      // ORCH-7040: under the message you wrote: what happens with it
      ...chatSays(),
      UI.activity([{id: 'q1', words: 'Ran git push', state: 'ok', note: {kind: 'push', branch: 'feat/picks', new: true}}, {id: 'q2', words: 'Ran orch secret scan', state: 'ok', note: {kind: 'secret', ok: true}},
        {id: 'q3', words: 'Ran orch lessons add', state: 'ok', note: {kind: 'lesson', text: 'The travel deploy needs the sync key'}}, {id: 'q4', words: 'Ran orch relay send', state: 'ok', note: {kind: 'sent', to: 'Management'}},
        {id: 'q5', words: 'Ran orch ticket new', state: 'ok', note: {kind: 'ticket', what: 'made', ticket: 'PER-71', title: 'Map of the picks'}}], {open: true, cost: 0.42, model: 'opus'}));
  }
  function chatSays() {
    const no = () => {}, act = (key, label, say) => ({key, label, say, onClick: no}), undo = act('undo', 'Undo, back to Done', 'The helper stops and the ticket is Done again. Your message stays in the chat.'), stop = act('stop', 'Stop', 'Stop the helper. The ticket stays open.'), again = act('work', 'Start the work again');
    return [{text: 'That was your answer: Day ferry.', acts: [act('undo', 'Undo')]}, {text: 'Nothing starts. Your message is saved in the chat.', acts: [again]}, {text: 'The work starts again\u2026', busy: true, acts: [undo]},
      {text: 'Your helper works on it.', busy: true, acts: [stop, undo]}, {text: 'The work starts again when a helper is free.', acts: [undo]}, {text: 'The helper stopped. Your message is kept.', acts: [again, undo]},
      {text: 'Taken back. The ticket is Done again and nothing runs.', acts: [again]}, {text: 'Sent to your helper. Only the button on the card does it.'}].map((x, i) => UI.chatSaid({id: 's' + i, ...x}));
  }
  function chatActs() {
    const no = () => {}, act = {onArm: no, onDisarm: no, onNow: no, onLater: no, onNo: no, open: '#', when: 'today 14:10', holds: 'only you can', family: 'only'}, needs = {family: 'needs', when: 'today 14:10', open: '#', onLater: no};
    const live = {kind: 'live', label: 'Put it live', title: 'Put the trip page online?', text: 'You approved the page yesterday.', act: {label: 'Put it live', icon: 'globe'}, now: 'Put it live now', noWord: 'Don\u2019t do it', links: [{label: 'Open it', url: 'https://example.com/trip'}],
      facts: [{name: 'Then', text: 'I publish it and send you the address'}, {name: 'Undo', text: 'Not possible here once you press it.'}], step: 'This is the real step: your helper goes ahead right after your yes, and orch cannot take it back.', ...act};
    const run = {kind: 'run', label: 'Run it', title: 'Turn on the second look?', act: {label: 'Run it', icon: 'play'}, now: 'Run it now', noWord: 'Leave it off for now', step: 'This is the real step: it runs on this computer right away. You can undo it afterwards.',
      facts: [{name: 'What it changes', text: 'The Reviewer gives bigger finished work a second look'}, {name: 'Undo', text: 'Possible afterwards: The Reviewer no longer gives bigger finished work a second look'}], ...act};
    const tries = {kind: 'try', label: 'Try it yourself', holds: 'needs your hands', title: 'Please try the card reader once.', text: 'I cannot reach the reader from here.', steps: ['Switch the reader on', 'Hold a card to it', 'Look for the green light'], ticked: new Set([0, 1]), then: 'The helper goes on.', onTick: no, onOk: no, onNo: no, onWrite: no, ...needs};
    return [{id: 'a1', ...live}, {id: 'a2', ...live, armed: true}, {id: 'a3', ...live, busy: 'Putting it live\u2026'}, {id: 'a4', ...run}, {id: 'a5', ...run, act: {label: 'Run it again', icon: 'play'}, error: 'It ended with exit code 1.', output: 'The setting is locked by the owner.'},
      {id: 'a6', ...tries}, {id: 'a7', ...tries, asking: true},
      {id: 'a8', kind: 'blocked', label: 'Blocked', title: 'Write the trip report', text: 'The helper stopped before the work was finished.', notes: ['Stopped at: Collect the receipts'], then: 'Continue goes on where it left off.', ways: [{label: 'Continue', onClick: no}, {label: 'Start fresh', onClick: no}], onSay: no, ...needs},
      {id: 'a9', kind: 'run', family: 'only', title: 'Turn on the second look?', state: 'done', did: 'You ran it', when: 'today 14:10', act: {label: 'Undo'}, onArm: no},
      {id: 'a10', kind: 'run', family: 'only', title: 'Turn on the second look?', state: 'done', did: 'You ran it', when: 'today 14:10', act: {label: 'Undo'}, armed: true, step: 'This is the real step: The Reviewer no longer gives bigger finished work a second look.', now: 'Undo now', onArm: no, onDisarm: no, onNow: no},
      {id: 'a11', kind: 'blocked', family: 'needs', title: 'Write the trip report', state: 'done', did: 'Reminded today 14:10', again: {label: 'Another way', onClick: no}}].map(UI.chatAct);
  }
  function chatCards() {
    const PIC = (ITEMS.find(x => x.type === 'picture') || {}).src, no = () => {}, decide = {onWrite: no, onDiscard: no, open: '#', when: 'today 14:10'}, look = {family: 'look', onLater: no, onOk: no, onWrite: no, open: '#', when: 'today 14:10'};
    const IDEAS = ['Show the ferry on a map', 'Add the weather', 'A packing list', 'Opening times of the museum', 'A page for the phone'];
    return [
      {id: 'c1', label: 'Question', holds: 'Work waits', title: 'Which ferry should I book?', facts: ['The night ferry costs €148 for two.', 'The day ferry costs €104.'], why: 'Suggested because: you save one hotel night.', answers: [{id: 'a', label: 'Night ferry', suggested: true}, {id: 'b', label: 'Day ferry'}], ...decide},
      {id: 'c2', kind: 'choice', label: 'Choice', quiet: true, title: 'The colour of the trip page', answers: [{id: 'A', label: 'Deep blue', button: 'Use A', src: PIC}, {id: 'B', label: 'Sea green', button: 'Use B', src: PIC, suggested: true}], then: 'I use it on every page', thenWord: 'Then', ...decide},
      {id: 'c3', kind: 'ideas', label: 'Ideas', quiet: true, title: 'Which ideas should I keep?', ideas: IDEAS, onSorting: no, onLater: no, ...decide},
      {id: 'c4', kind: 'ideas', label: 'Ideas', quiet: true, title: 'Which ideas should I keep?', ideas: IDEAS, sorting: true, sorted: {1: 'Keep', 2: 'No'}, onSort: no, onSave: no, onLater: no, ...decide},
      {id: 'c5', kind: 'before_after', label: 'Before and after', quiet: true, title: 'The header of the trip page', pair: [{label: 'Before', src: PIC}, {label: 'After', src: PIC}], pairNote: 'The header is darker.', okWord: 'Use it', noWord: 'Keep the old one', onOk: no, onNo: no, ...decide},
      {id: 'c6', kind: 'changed_words', label: 'Changed words', quiet: true, title: 'The mail to guests', changes: [{from: 'Your booking is confirmed.', to: 'Your table is booked for 5 May at 19:30.'}, {from: 'Click the link to pay.', to: 'You pay at the restaurant.'}, {from: 'Regards', to: 'See you soon'}], okWord: 'Use the new words', noWord: 'Keep the old', onOk: no, onNo: no, ...decide},
      {id: 'c7', kind: 'pictures', label: 'Pictures', title: 'The trip page', shots: [1, 2, 3, 4].map(i => ({label: 'Picture ' + i, src: PIC})), shotsTotal: 30, okWord: 'Looks good', then: 'I put the page online for you', thenWord: 'Looks good', ...look},
      {id: 'c8', kind: 'document', label: 'Document', title: 'Plan for the trip', doc: {heading: 'trip-plan.md', lines: ['We take the night ferry, so the first day starts in Palermo.', 'The hotel is six minutes from the port and serves breakfast from seven.'], size: '41 words', preview: {type: 'doc', heading: 'trip-plan.md', paras: ['We take the night ferry, so the first day starts in Palermo.']}}, okWord: 'Looks good', ...look},
      {id: 'c9', kind: 'numbers', label: 'Numbers', title: 'What the trip costs', text: 'The trip costs €412 for two', chart: {unit: ' €', bars: [{label: 'Ferry', value: 148}, {label: 'Hotel', value: 192}, {label: 'Museum', value: 24}]}, okWord: 'Looks good', ...look},
      {id: 'c10', label: 'Changed words', title: 'The mail to guests', state: 'line', onShow: no},
      {id: 'c11', label: 'Ideas', title: 'Which ideas should I keep?', state: 'later', onShow: no},
      {id: 'c12', title: 'Which ferry should I book?', state: 'saving', did: 'You answered: Day ferry', when: 'today 14:10'},
      {id: 'c13', title: 'Which ferry should I book?', state: 'done', did: 'You answered: Day ferry', when: 'today 14:10', again: {label: 'Change', onClick: no}},
      {id: 'c14', title: 'The trip page', state: 'done', did: 'You answered: Looks good', when: 'today 14:10', again: {label: 'Open again', onClick: no}}].map(UI.chatCard);
  }
  function start() {
    if (!q('#rw-grid')) return;
    const p = (new URLSearchParams(location.search).get('rw') || '').split(',');
    let size = p.includes('lg') ? 'lg' : 'sm', state = STATES.find(s => p.includes(s)) || 'ready';
    document.querySelectorAll('input[name=rw-size]').forEach(r => { r.checked = r.value === size; r.addEventListener('change', () => { size = r.value; render(size, state); }); });
    document.querySelectorAll('input[name=rw-state]').forEach(r => { r.checked = r.value === state; r.addEventListener('change', () => { state = r.value; render(size, state); }); });
    render(size, state); strip();
    q('#rw-open')?.addEventListener('click', () => UI.resultOverlay(ITEMS, 0));
    q('#rw-open-loading')?.addEventListener('click', () => UI.resultOverlay([Object.assign({}, ITEMS[4], {state: 'loading'})], 0));
    q('#rw-open-error')?.addEventListener('click', () => UI.resultOverlay([Object.assign({}, ITEMS[6], {state: 'error'})], 0, {onRetry: () => UI.toast?.('Trying again (demo).')}));
    q('#rw-open-large')?.addEventListener('click', () => UI.resultOverlay([bigItem(ITEMS[1]), bigItem(ITEMS[8])], 0));
    chat();
    subagents();
    chatWidgets();
    const ov = new URLSearchParams(location.search).get('rwov');
    if (ov !== null) UI.resultOverlay(ITEMS, Number(ov) || 0);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
