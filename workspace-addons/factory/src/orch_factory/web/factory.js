/* Read-only Factory. All workspace content is inserted as text, never HTML. */
(() => {
  'use strict';
  const prefix = document.documentElement.dataset.prefix || '';
  const view = document.getElementById('factory-view');
  const notices = document.getElementById('notices');
  const said = document.getElementById('factory-said');  // says once where an update moved you (ORCH-2046)
  const validId = id => typeof id === 'string' && /^t_[a-z0-9]{6,16}$/.test(id);
  const validVersion = value => /^[1-9][0-9]*$/.test(String(value)) && Number.isSafeInteger(Number(value));
  const array = value => Array.isArray(value) ? value : [];
  const text = value => value === null || value === undefined ? '—' : String(value);
  const node = (tag, value, className) => {
    const el = document.createElement(tag);
    if (value !== undefined && value !== null) el.textContent = text(value);
    if (className) el.className = className;
    return el;
  };
  const group = (className, ...children) => { const el = node('div', null, className); el.append(...children); return el; };
  const p = value => node('p', value);
  const meta = value => node('p', value, 'meta');
  const badge = value => node('span', value, 'badge');
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const pad = n => String(n).padStart(2, '0');
  function parseWhen(value) {
    if (typeof value !== 'string') return null;
    const day = /^(\d{4})-(\d\d)-(\d\d)$/.exec(value);
    if (day) return {date: new Date(+day[1], +day[2] - 1, +day[3]), dateOnly: true};
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : {date, dateOnly: false};
  }
  function dayWord(date) {
    const now = new Date();
    const diff = Math.round((new Date(date.getFullYear(), date.getMonth(), date.getDate()) - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
    if (diff === 0) return 'today';
    if (diff === 1) return 'tomorrow';
    if (diff === -1) return 'yesterday';
    return date.getDate() + ' ' + MONTHS[date.getMonth()] + (date.getFullYear() === now.getFullYear() ? '' : ' ' + date.getFullYear());
  }
  const hhmm = date => pad(date.getHours()) + ':' + pad(date.getMinutes());
  // Local, human time: "today 18:30", "tomorrow 09:00", "16 Nov 19:18". Never a raw ISO string.
  function when(value) {
    const t = parseWhen(value);
    if (!t) return '—';
    return dayWord(t.date) + (t.dateOnly ? '' : ' ' + hhmm(t.date));
  }
  function whenRange(from, to) {
    const a = parseWhen(from), b = parseWhen(to);
    if (!a || !b) return when(from || to);
    if (a.date.toDateString() === b.date.toDateString() && !a.dateOnly && !b.dateOnly) return dayWord(a.date) + ' ' + hhmm(a.date) + '–' + hhmm(b.date);
    return when(from) + ' – ' + when(to);
  }
  const noIso = value => text(value).replace(/agent:factory/g, 'your helper').replace(/\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)/g, m => when(m));
  function duration(min) {
    const n = Math.round(Number(min));
    if (!Number.isFinite(n)) return '—';
    const h = Math.floor(n / 60), m = n % 60;
    return [h ? h + ' h' : '', m || !h ? m + ' min' : ''].filter(Boolean).join(' ');
  }
  const capital = value => { const t = text(value).replace(/[-_]/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); };
  // the same words as the question text the core shows (render.TAG_WORDS)
  const tagWord = tag => ({taste: 'your call', 'cant-undo': "can't be undone"})[tag] || text(tag).replace(/[-_]/g, ' ');
  // The proposal's own label when it gave one, else the capitalized stage name; the ship stage is always a question.
  const stageLabel = item => item.label || (item.stage === 'ship' ? 'Put it live?' : capital(item.stage));
  const stageName = (order, stage) => stageLabel(array(order?.line).find(x => x.stage === stage) || {stage});
  const yourTime = min => Number.isFinite(Number(min)) && min !== null ? 'about ' + min + ' min of your time' : '';
  function link(label, href, primary = false) {
    const el = node('a', label, primary ? 'btn primary' : 'btn outline sm');
    el.classList.add('f-btn');
    el.href = href;
    if (href.startsWith('/#')) el.target = '_top';
    return el;
  }
  // The optional address of the app running for the test: only a plain http(s) address becomes a link.
  function previewLink(value) {
    if (typeof value !== 'string' || value.length > 300 || !/^https?:\/\/\S+$/.test(value)) return null;
    let url; try { url = new URL(value); } catch { return null; }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
    const el = link('Open the preview', url.href); el.target = '_blank'; el.rel = 'noopener noreferrer'; return el;
  }
  function ticket(id, label = 'Answer in the ticket', primary = true) {
    return validId(id) ? link(label, '/#ticket/' + id, primary) : meta('This ticket cannot be opened.');
  }
  const validQuestion = q => typeof q === 'string' && /^q[A-Za-z0-9_-]{0,31}$/.test(q);
  const embedded = () => { try { return window.top !== window; } catch (_) { return true; } };
  // Inside the dashboard a decision asks it to open its own question card for this order's open question (the page itself
  // never answers). Outside the dashboard, or with nothing open, it stays a link to the ticket.
  function decide(order, label = 'Answer', primary = true, question = order.open?.q) {
    if (!embedded() || !question || !validId(order.id) || !validQuestion(question)) return ticket(order.id, label, primary);
    const b = node('button', label, primary ? 'btn primary f-btn' : 'btn outline sm f-btn');
    b.type = 'button';
    b.addEventListener('click', () => {
      b.disabled = true;
      window.parent.postMessage({type: 'orch.question', ticket: order.id, question, chan: (window.OrchFrame || {}).chan}, location.origin);
      setTimeout(() => { b.disabled = false; }, 1500);
    });
    return b;
  }
  window.addEventListener('message', e => {
    const d = e.data;
    if (e.source !== window.parent || e.origin !== location.origin || !d || d.type !== 'orch.question.done' || !validId(d.ticket) || !validQuestion(d.question)) return;
    render();
  });
  function orderLink(order, label = 'Open order', suffix = '') {
    return validId(order.id) ? link(label, '#/order/' + order.id + suffix) : meta('This order cannot be opened.');
  }
  function card(title, ...children) {
    const el = node('section', null, 'card f-card');
    el.append(node('h2', title), ...children);
    return el;
  }
  function list(values, empty = 'None recorded.') {
    if (!array(values).length) return meta(empty);
    const el = node('ul', null, 'f-list');
    for (const value of values) el.append(node('li', value));
    return el;
  }
  // One top for every page (owner D1, ORCH-2282): the master page top (kit components.css .page-top, as UI.pageTop draws
  // it): the name and one sentence, the buttons on the right. A page inside another page has '← <parent>' above its name.
  function heading(title, subtitle, ...actions) {
    document.title = text(title) + ' · Factory';
    const h1 = node('h1', title); h1.tabIndex = -1;
    const top = group('page-heading page-top', group('page-top-text', h1, node('p', subtitle, 'muted')));
    if (actions.length) top.append(group('page-heading-actions', ...actions));
    return top;
  }
  // D6 (ORCH-2315): Factory's one Settings button, the master's (kit widgets.js UI.settingsButton), first on the right of
  // its own top. It moves the dashboard (target _top) to Settings › Add-ons › Factory.
  const settingsButton = () => window.UI?.settingsButton ? [window.UI.settingsButton({href: '/#settings/addons/factory', top: true})] : [];
  function inner(top, label, href) {
    const a = node('a', null, 'page-back'); a.href = href; a.dataset.key = 'page-back';
    const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'path');
    svg.setAttribute('class', 'ic'); svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
    path.setAttribute('d', 'M19 12H5m6-6-6 6 6 6'); svg.append(path);
    a.append(svg, node('span', label));
    top.querySelector('.page-top-text')?.prepend(a);
    return top;
  }
  const toOrder = (top, order) => validId(order?.id) ? inner(top, text(order.title) || 'Order', '#/order/' + order.id) : inner(top, 'Factory', '#/');
  // The questions your helper asked on the order (the draft's open questions): one card each, its options and its
  // suggestion shown, the answer given in the dashboard's own question card (the page never answers).
  function questionCards(order) {
    const rows = array(order.questions).filter(x => validQuestion(x?.q));
    if (!rows.length) return [];
    return rows.map(x => {
      const c = card(x.text || 'A question for you');
      if (array(x.options).length) c.append(meta('Options: ' + array(x.options).join(' · ')));
      if (x.recommended) c.append(meta('Your helper suggests: ' + x.recommended));
      c.append(tail(decide(order, 'Answer', true, x.q)));
      c.classList.add('f-attention'); return c;
    });
  }
  // One review per stage (ORCH-335, owner 17 Nov): the stage's built result in a few lines (pictures of the built
  // screens, a short demo, the tests, whether the code is merged) and ONE Looks good / Change for the whole stage.
  // The pictures open big in the kit's result overlay; nothing here opens a ticket.
  // Results you just said Looks good to stay away even when the page's next answer is a slow, older one (ORCH-419).
  const answered = new Set();
  const reviews = order => array(order.reviews).filter(r => array(r?.tickets).some(t => validId(t) && !answered.has(t)));
  const RESULT_NAME = /^[A-Za-z0-9._-]{1,80}\.(png|jpg|jpeg|webp|gif|mp4|webm)$/;
  function resultSrc(order, file) {
    if (!file || !validId(order.id) || !validId(file.ticket) || !RESULT_NAME.test(String(file.name)) || String(file.name).includes('..')) return null;
    const src = prefix + '/api/order/' + order.id + '/result/' + file.ticket + '/' + encodeURIComponent(file.name);
    return window.OrchFrame ? window.OrchFrame.url(src) : src;  // the frame pass in the dashboard's sandboxed frame
  }
  function shown(order, review) {
    const items = [];
    const demo = review.demo, demoSrc = resultSrc(order, demo);
    if (demoSrc) items.push(/\.gif$/i.test(demo.name)
      ? {type: 'picture', name: 'Short demo', src: demoSrc, alt: 'Short demo of ' + text(demo.title || 'the built screens'), meta: 'Demo', demo: true}
      : {type: 'video', name: 'Short demo', src: demoSrc, meta: 'Demo', demo: true});
    for (const pic of array(review.pictures)) {
      const src = resultSrc(order, pic);
      if (src) items.push({type: 'picture', name: text(pic.title || pic.task), src, alt: text(pic.title || pic.task) + ' · ' + text(pic.task), meta: text(pic.task), ticket: pic.ticket});
    }
    return items;
  }
  function factPill(kind, words) { const el = node('span', null, kind ? 'pill ' + kind : 'pill'); el.append(node('span', words)); return el; }
  // A task's (or the stage's) facts as pills: tests passed / failed, merged / not merged yet (no code: no pill).
  function facts(tests, code) {
    const failed = Number(tests?.failed) || 0, passed = Number(tests?.passed) || 0;
    const merged = Number(code?.merged) || 0, waiting = Number(code?.waiting) || 0;
    const out = [failed ? factPill('failed', plural(failed, 'test failed', 'tests failed')) : passed ? factPill('done', 'Tests passed') : factPill('', 'No tests recorded')];
    if (waiting) out.push(factPill('working', 'Not merged yet'));
    else if (merged) out.push(factPill('done', 'Merged'));
    return group('row', ...out);
  }
  // A small picture that opens the stage's pictures big (kit overlay, arrows through all of them).
  function thumb(items, index, label) {
    const b = node('button', null, 'btn ghost'); b.type = 'button'; b.setAttribute('aria-label', label);
    const img = node('img', null, 'thumbnail'); img.alt = ''; img.loading = 'lazy'; img.src = items[index].src;
    img.addEventListener('error', () => img.replaceWith(meta('No picture')), {once: true});
    b.append(img);
    b.addEventListener('click', () => { if (window.UI && UI.resultOverlay) UI.resultOverlay(items, index); });
    return b;
  }
  // The stage's result in a few lines: the short demo, then one row per built task (a picture, what it is, its
  // tests and whether it is merged), the stage together, and ONE Looks good / Change. No per-task ticket button.
  function reviewCard(order, review, withOrder) {
    const tickets = array(review.tickets).filter(validId), tasks = array(review.tasks);
    const c = card(stageName(order, review.stage) + ': what your crew built',
      meta(withOrder ? text(order.title) + ' · ' + plural(tasks.length, 'task', 'tasks') + ' built' : plural(tasks.length, 'task', 'tasks') + ' built'));
    const items = shown(order, review), rows = group('card f-review-rows');
    const demoAt = items.findIndex(x => x.demo);
    if (demoAt >= 0) {
      const posterAt = items.findIndex(x => !x.demo);
      const play = node('button', 'Play the demo', 'btn outline sm'); play.type = 'button';
      play.addEventListener('click', () => { if (window.UI && UI.resultOverlay) UI.resultOverlay(items, demoAt); });
      rows.append(group('list-row', ...(posterAt >= 0 ? [thumb(items, posterAt, 'Open the short demo')] : []),
        group('grow stack', node('strong', 'Short demo'), meta('A few seconds of the built screens in use.'), group('actions', play))));
    }
    for (const task of tasks) {
      const at = items.findIndex(x => x.ticket === task.ticket && !x.demo);
      const failing = array(review.tests?.failing).filter(f => f.task === task.title).map(f => text(f.step));
      rows.append(group('list-row', at >= 0 ? thumb(items, at, 'Open the pictures of ' + text(task.title)) : meta('No picture'),
        group('grow stack', node('strong', task.title), ...(failing.length ? [meta('Failed: ' + failing.join('; '))] : []),
          facts(task.tests, task.code))));
    }
    c.append(rows);
    if (!items.length) c.append(meta('Nothing to show: no pictures or demo were added to this stage.'));
    if (tasks.length > 1) c.append(group('row', meta('Together:'), facts(review.tests, review.code)));
    c.append(reviewActions(order, review, tickets, withOrder ? [orderLink(order, 'Review order')] : []));
    c.classList.add('f-attention'); return c;
  }
  // Looks good = the same Looks good as on each ticket, for all of the stage's results at once (the dashboard does it).
  // Change = your words to the helper on the order ("Change at <stage>: ..."), sent as your own message.
  function reviewActions(order, review, tickets, more = []) {
    const box = group('stack f-review-actions');
    if (!embedded() || !validId(order.id)) { box.append(meta('Open Factory in the dashboard to say Looks good or ask for a change with one click.'), ...(more.length ? [tail(...more)] : [])); return box; }
    const ok = node('button', 'Looks good', 'btn primary'); ok.type = 'button';
    const change = node('button', 'Change', 'btn outline sm'); change.type = 'button';
    const buttons = group('actions', ok, change, ...more);
    const area = node('textarea', null, 'text-input'); area.rows = 3; area.maxLength = NOTE_MAX; area.style.width = '100%';
    const label = node('label', 'What should change?'); label.append(area);
    const send = node('button', 'Send', 'btn primary sm'); send.type = 'button';
    const back = node('button', 'Cancel', 'btn ghost sm'); back.type = 'button';
    const changeBox = group('stack', label, group('actions', send, back)); changeBox.hidden = true;
    const status = meta(''); status.setAttribute('role', 'status'); status.hidden = true;
    const say = words => { status.textContent = words; status.hidden = false; };
    ok.addEventListener('click', async () => {
      ok.disabled = change.disabled = true; say('Saving…');  // the click shows at once (ORCH-419)
      const result = await askDashboard({type: 'orch.looksgood', tickets}, 20000);
      if (result.error === undefined) { for (const t of tickets) answered.add(t); return render(); }
      say(result.error || 'Looks good could not be saved. Reload the page and try again.'); ok.disabled = change.disabled = false;
    });
    change.addEventListener('click', () => { buttons.hidden = true; changeBox.hidden = false; area.focus(); });
    back.addEventListener('click', () => { changeBox.hidden = true; buttons.hidden = false; change.focus(); });
    send.addEventListener('click', async () => {
      const words = area.value.trim();
      if (!words) { area.focus(); return; }
      send.disabled = true; status.hidden = true;
      const result = await toAgent(order.id, 'Change at ' + stageName(order, review.stage) + ': ' + words);
      send.disabled = false;
      if (result.error !== undefined) { say((result.error || "That didn't work.") + ' Nothing was sent.'); return; }
      area.value = ''; changeBox.hidden = true; buttons.hidden = false;
      say('Sent. Your helper changes it and shows you the new result here.');
    });
    box.append(buttons, changeBox, status);
    return box;
  }
  // The run goes on by itself; until its next step has started, say so instead of showing nothing.
  const startingNote = order => order.starting && !waitWords(order) ? [meta('Starting the ' + stageName(order, order.starting) + ' stage…')] : [];
  // Why no helper works on a started run right now (ORCH-277): the server says what holds it, the page words it.
  // "starting" is said by startingNote; null = a helper works on it.
  function waitWords(order) {
    const w = order.waiting, task = w && w.task ? ' · ' + text(w.task) : '';
    if (!w || typeof w !== 'object' || w.kind === 'starting') return '';
    // one line: why nothing moves, then what moves it on (owner, ORCH-277)
    if (w.kind === 'you' && w.paused) return 'Nothing moves on until you answer' + task + ' and automation is turned on again.';
    if (w.kind === 'you') return 'Nothing moves on until you answer' + task + '. Your answer moves it on.';
    if (w.kind === 'time' && parseWhen(w.until)) return 'Waiting until ' + when(w.until) + task + '. It goes on by itself then.';
    if (w.kind === 'time' || w.kind === 'ticket') return 'Waiting for another task to finish' + task + '. It goes on by itself then.';
    // how it is turned on again is in the notice above (pausedNotice())
    if (w.kind === 'paused') return 'Automation is paused, so nothing moves on right now. The run goes on by itself when automation is turned on again.';
    if (w.kind === 'held') return 'Your helper has not started yet' + (w.why ? ': ' + noIso(w.why) : '.');
    // the same plain reason on the list and the order; what to do is said once, in the notice above (stopped())
    if (w.kind === 'watcher') return "The workspace's Factory process is not running, so the run cannot advance.";
    if (w.kind === 'stuck') return 'No helper is working on it, and starting it again did not help. Write to your helper on the order to move it on.';
    return 'No helper is working on it right now. Factory starts your helper again in a few minutes.';
  }
  const waitNote = order => { const words = waitWords(order); return words ? [meta(words)] : []; };
  function answer(order) {
    return group('stack', group('actions', decide(order)), meta(embedded() && order.open ? 'Your answer opens in a card here, where orch confirms it\'s you.' : "You answer on the order's ticket, where orch confirms it's you."));
  }
  function stages(order) {
    const el = node('ol', null, 'f-stage'); el.setAttribute('aria-label', 'Order stages');
    for (const stage of array(order.line)) {
      const done = ['done', 'complete', 'completed', 'passed'].includes(stage.state);
      const li = node('li', (done ? '✓ ' : stage.stop ? '◇ ' : '') + stageLabel(stage), done ? 'complete' : '');
      if (stage.stage === order.stage) li.setAttribute('aria-current', 'step');
      el.append(li);
    }
    return el.children.length ? el : meta('The stages are not planned yet.');
  }
  function nextStop(order) {
    const stop = array(order.line).find(x => x.stop && x.state !== 'done');
    if (!stop) return null;
    const need = yourTime(order.owner_min);
    const at = order.next_stop_at ? 'around ' + when(order.next_stop_at) : '';
    return meta(['Next pause: ' + stageLabel(stop), at, need].filter(Boolean).join(' · '));
  }
  // Plain title for an open question, from the structured stop/change data.
  function openTitle(order, open) {
    const data = open.data || {};
    if (open.kind === 'stop') return data.stage === 'ship' ? 'Put it live?' : 'Check at ' + stageName(order, data.stage);
    if (open.kind === 'change') return 'Add “' + text(data.title) + '”?';
    if (open.kind === 'autopilot') return 'Start autopilot?';
    return 'Start this run?';
  }
  function openBody(order, open, full) {
    const data = open.data || {}, parts = [];
    if (open.kind === 'stop') {
      const items = array(data.items);
      if (items.length) parts.push(list(items.map(i => text(i.title) + ' (' + tagWord(i.tag) + ')')));
      const checked = array(data.checked).length, not = array(data.not_checked).length;
      if (checked || not) parts.push(meta('Your helper checked ' + plural(checked, 'thing', 'things') + ' · ' + not + ' not checked'));
      if (full && not) parts.push(meta('Not checked: ' + array(data.not_checked).join(', ')));
    } else if (open.kind === 'change') {
      parts.push(meta('+' + text(data.adds_min) + ' min' + (data.new_eta ? ' · new ETA ' + when(data.new_eta) : '')));
      if (data.what) parts.push(p(data.what));
    } else {
      const need = yourTime(order.owner_min);
      if (need) parts.push(meta(capital(need)));
    }
    return parts;
  }
  // The answers you can give, shown plainly under the question (no Details toggle; the items are listed above it).
  const choices = open => array(open.options).length ? [meta('You can answer: ' + listWords(open.options.map(text)))] : [];
  function budget(order) {
    const b = order.budget || {};
    const used = Number(b.used), cap = Number(b.cap);
    if (b.used == null || b.cap == null || !Number.isFinite(used) || !Number.isFinite(cap) || cap <= 0) return meta('Budget health: not known yet.');
    const percent = Math.max(0, Math.round(used / cap * 100));
    const bar = node('progress'); bar.max = 100; bar.value = Math.min(100, percent);
    bar.setAttribute('aria-label', 'Active time budget used');
    bar.setAttribute('aria-valuetext', percent + '% · ' + used + ' of ' + cap + ' minutes');
    return group('f-budget', group('row between', meta('Budget health'), meta(percent + ' % used')), bar,
      meta(used + ' of ' + cap + ' min of helper time used · time waiting for you does not count'),
      ...(b.warn ? [meta('The time limit is nearly used up. Open the order to decide what happens next.')] : []));
  }
  const tail = (...nodes) => group('actions', ...nodes);
  // The page never writes by itself. "Change in Chat" (Pauses) opens Chat with a suggestion in the draft (you press Send
  // there). The idea box asks the dashboard to file the idea as YOUR click (orch.idea): the dashboard checks this frame and
  // runs the person's action with your page session; it answers orch.idea.done {id, order} or orch.idea.failed {id, error}.
  function toChat(message) {
    window.parent.postMessage({type: 'orch.say', text: message, chan: (window.OrchFrame || {}).chan}, location.origin);
  }
  const IDEA_MAX = 500, NOTE_MAX = 1000;
  // the length the server counts: spaces and line breaks run together into one space
  const ideaLength = value => String(value).split(/\s+/).filter(Boolean).join(' ').length;
  // A request to the dashboard waits for its answer by a random id: orch.idea.* and orch.send.* (see below).
  const asked = new Map();  // request id -> callback
  window.addEventListener('message', e => {
    const d = e.data;
    if (e.source !== window.parent || e.origin !== location.origin || !d || typeof d.id !== 'string' || !asked.has(d.id)) return;
    if (d.type === 'orch.idea.done' && validId(d.order)) asked.get(d.id)({order: d.order});
    else if (d.type === 'orch.send.done' && validId(d.ticket)) {
      // "Sent" only when orch says the words were delivered to the agent or queued for it; anything else is an error
      if (d.delivered === true || d.queued === true) asked.get(d.id)({ticket: d.ticket, delivered: d.delivered === true, started: d.started === true, busy: d.busy !== false});  // no busy: an older dashboard
      else asked.get(d.id)({error: 'orch did not confirm that your message was saved.'});
    }
    else if (d.type === 'orch.ask.done' && ['delivered', 'queued', 'partial'].includes(d.state)) asked.get(d.id)({state: d.state, said: typeof d.said === 'string' ? d.said.slice(0, 300) : ''});
    else if (d.type === 'orch.looksgood.done') asked.get(d.id)({moved: Number.isInteger(d.moved) ? d.moved : 0});
    else if (d.type === 'orch.start.done' && validQuestion(d.question)) asked.get(d.id)({question: d.question});
    else if (d.type === 'orch.run.done' && validId(d.ticket)) asked.get(d.id)({ticket: d.ticket, queued: d.queued === true});
    else if (d.type === 'orch.run.failed') asked.get(d.id)({error: typeof d.error === 'string' ? d.error.slice(0, 300) : ''});
    else if (d.type === 'orch.idea.failed' || d.type === 'orch.send.failed' || d.type === 'orch.ask.failed' || d.type === 'orch.looksgood.failed' || d.type === 'orch.start.failed') asked.get(d.id)({error: typeof d.error === 'string' ? d.error.slice(0, 300) : ''});
  });
  function askDashboard(message, wait = 30000) {
    return new Promise(resolve => {
      const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), b => (b % 36).toString(36)).join('');
      const timer = setTimeout(() => finish({error: ''}), wait);  // an older dashboard never answers
      function finish(result) { clearTimeout(timer); asked.delete(id); resolve(result); }
      asked.set(id, finish);
      window.parent.postMessage({...message, id, chan: (window.OrchFrame || {}).chan}, location.origin);  // the code: the dashboard's per-frame check
    });
  }
  // Ask another workspace at a stop (816 A): one click; the dashboard runs the add-on's ask act as the person.
  const askWorkspace = target => askDashboard({type: 'orch.ask', target}, 120000);
  const fileIdea = textValue => askDashboard({type: 'orch.idea', text: textValue});
  // Plan the run / Ask for changes on a draft: the dashboard sends the words to the agent on the order as YOUR message
  // (its own proven "send to the agent" click, the same as typing on the ticket) and starts the agent when none works.
  const PLAN_TEXT = 'Now plan the run: propose the whole run for this order (orch factory propose).';
  const toAgent = (order, words) => askDashboard({type: 'orch.send', ticket: order, text: words});
  // One word for an order's state on every Factory page (ORCH-5112): your Not now to a run reads Saved for later.
  const phaseWord = phase => phase === 'parked' ? 'Saved for later' : capital(phase);
  // Start on a parked order (ORCH-277): one click asks the dashboard to run the add-on's start act as YOU; Factory asks
  // the same proposal again and the dashboard opens that question in its own card, where you press Start.
  function parkedCard(order) {
    const c = card('Saved for later', meta('You said Not now to this run. Start it when you are ready.'));
    if (!embedded() || !validId(order.id)) { c.append(meta('Open Factory in the dashboard to start it with one click.')); return c; }
    const go = node('button', 'Start', 'btn primary'); go.type = 'button';
    const status = node('p', null, 'meta'); status.setAttribute('role', 'status'); status.hidden = true;
    go.addEventListener('click', async () => {
      go.disabled = true; status.hidden = true;
      const result = await askDashboard({type: 'orch.start', order: order.id});
      go.disabled = false;
      if (result.question) { render(); return; }
      status.textContent = (result.error ? result.error + ' ' : "That didn't work. ") + 'Nothing was changed.'; status.hidden = false;
    });
    c.append(tail(go), status);
    return c;
  }
  function draftActions(order, onSent) {
    const box = group('stack f-draft-actions');
    if (!validId(order.id)) return box;
    if (!embedded()) { box.append(meta('Open Factory in the dashboard to plan the run or ask for changes with one click.'), tail(ticket(order.id, 'Open the ticket', false))); return box; }
    const plan = node('button', 'Plan the run', 'btn primary'); plan.type = 'button';
    const change = node('button', 'Ask for changes', 'btn outline sm'); change.type = 'button';
    const note = node('textarea', null, 'text-input'); note.rows = 3; note.maxLength = NOTE_MAX; note.style.width = '100%';
    note.setAttribute('aria-label', 'What should change'); note.placeholder = 'For example: shorter, and add a map'; note.hidden = true;
    const send = node('button', 'Send', 'btn primary sm'); send.type = 'button'; send.hidden = true; send.disabled = true;
    const cancel = node('button', 'Cancel', 'btn ghost sm'); cancel.type = 'button'; cancel.hidden = true;
    const status = node('p', null, 'meta'); status.setAttribute('role', 'status'); status.hidden = true;
    const say = value => { status.textContent = value; status.hidden = !value; };
    const writing = on => { note.hidden = send.hidden = cancel.hidden = !on; plan.hidden = change.hidden = on; if (on) note.focus(); };
    const busy = on => { for (const b of [plan, change, send, cancel]) b.disabled = on || (b === send && !note.value.trim()); note.readOnly = on; };
    // What happened to your words (ORCH-5116): a helper took them, this click started one, a helper is busy, or none could start.
    async function go(words, doing) {
      busy(true); say('Sending…');
      const result = await toAgent(order.id, words);
      busy(false);
      if (result.ticket) {
        const stuck = !result.delivered && !result.started && !result.busy;
        note.value = ''; writing(false); plan.hidden = change.hidden = true;
        say(result.delivered ? 'Sent. Your helper is ' + doing : result.started ? 'Sent. Your helper has started and is ' + doing
          : stuck ? 'Saved, but no helper could start. Open the ticket to start one.' : 'Saved. Your helper gets it as soon as it is free.');
        if (stuck) box.append(tail(ticket(order.id, 'Open the ticket', false)));  // stays until you open it: no redraw takes it away
        else if (onSent) setTimeout(onSent, 8000);
        return;
      }
      say((result.error ? result.error + ' ' : "That didn't work. ") + 'Nothing was sent.');
    }
    note.addEventListener('input', () => { send.disabled = !note.value.trim(); });
    plan.addEventListener('click', () => go(PLAN_TEXT, 'planning the run; the proposal shows up here.'));
    change.addEventListener('click', () => { say(''); writing(true); });
    cancel.addEventListener('click', () => { writing(false); say(''); });
    send.addEventListener('click', () => { const words = note.value.trim(); if (words) go('Change the draft: ' + words, 'changing the draft.'); });
    box.append(group('actions', plan, change), note, group('actions', send, cancel), status);
    return box;
  }
  // A draft waits for you only once the agent filed its own version (agent_draft) and its turn ended (not working).
  // ORCH-4755: signed out, no helper started: the page says so with Sign in; core starts the helper after it.
  const draftNote = o => {
    if (!o.signin) return meta(o.planning ? 'Your helper is planning the run.' : o.working ? 'Your helper is working on the draft.' : 'Waiting for your helper to write the first draft.');
    const el = group('row', meta('Your helper is not signed in yet. It writes the first draft after you sign in.'));
    if (embedded()) el.append(link('Sign in', '/#sign-in'));
    return el;
  };
  // ORCH-5051: no helper is on the order and the first draft is not written: say so, with the same Start helper as on
  // the ticket (the dashboard runs it as the person's click).
  // `more`: the card's own links, in the same row as the button.
  const draftState = (o, ...more) => o.needs_helper ? [startHelper(o, more)] : [draftNote(o), ...(more.length ? [tail(...more)] : [])];
  function startHelper(order, more) {
    const box = group('stack', meta('No helper is working on the first draft. Start your helper to go on.'));
    if (!validId(order.id)) { if (more.length) box.append(tail(...more)); return box; }
    if (!embedded()) { box.append(tail(ticket(order.id, 'Open the ticket', false), ...more)); return box; }
    const go = node('button', 'Start helper', 'btn outline sm'); go.type = 'button';
    const status = node('p', null, 'meta'); status.setAttribute('role', 'status'); status.hidden = true;
    const say = words => { status.textContent = words; status.hidden = false; };
    go.addEventListener('click', async () => {
      go.disabled = true; say('Starting your helper…');
      // ORCH-5398: longer than the 180 seconds the dashboard gives the start (a slow computer waits for the copy
      // step's lock), so its answer is never thrown away and a start still going is never called failed.
      const result = await askDashboard({type: 'orch.run', ticket: order.id}, 200000);
      if (!result.ticket) { go.disabled = false; say(result.error || 'Your helper did not start. Try again.'); return; }
      say(result.queued ? 'Your helper waits in line for a free place.' : 'Your helper is starting.');
      setTimeout(() => { go.disabled = false; render(true); }, 8000);  // the page then says what the record says
    });
    box.append(tail(go, ...more), status);
    return box;
  }
  const draftWaiting = o => o.phase === 'draft' && o.agent_draft === true && !o.working && !o.closed;
  function ideaBox() {
    const el = card('Start with an idea', meta('Describe something you want built. Factory plans it and builds it step by step.'));
    const field = node('textarea', null, 'text-input'); field.rows = 3; field.setAttribute('aria-label', 'Your idea');
    // No maxLength: the browser would cut a long paste without a word (bug hunt 17 Nov: 15000 pasted, 14500 dropped).
    // A counter shows near and over the limit; over it, Start is off and Chat is offered for the long text.
    field.placeholder = 'For example: a page that shows our opening hours'; field.style.width = '100%';
    const go = node('button', 'Start with this idea', 'btn primary'); go.type = 'button'; go.disabled = true;
    // D5 (ORCH-3746): a disabled button says why, next to it.
    const why = node('span', 'Write your idea first.', 'meta f-idea-why'); why.id = 'f-idea-why'; go.setAttribute('aria-describedby', why.id);
    const status = node('p', null, 'meta f-idea-status'); status.setAttribute('role', 'status'); status.hidden = true;
    const fallback = node('button', 'Send it to your helper in Chat instead', 'btn outline sm'); fallback.type = 'button'; fallback.hidden = true;
    const say = value => { status.textContent = value; status.hidden = !value; };
    const count = node('p', null, 'meta f-idea-count'); count.setAttribute('aria-live', 'polite'); count.hidden = true;
    field.addEventListener('input', () => {
      const n = ideaLength(field.value), over = n > IDEA_MAX;
      go.disabled = !field.value.trim() || over; why.hidden = !!field.value.trim(); fallback.hidden = !over; say('');
      count.hidden = n < IDEA_MAX * 0.8;
      count.textContent = over ? 'Too long for an idea here: ' + n + ' of ' + IDEA_MAX + ' characters. Shorten it, or send it to your helper in Chat.' : n + ' of ' + IDEA_MAX + ' characters';
    });
    fallback.addEventListener('click', () => { if (field.value.trim()) toChat('Factory: ' + field.value.trim()); });
    go.addEventListener('click', async () => {
      const idea = field.value.trim();
      if (!idea) return;
      if (!embedded()) { say('Open Factory in the dashboard to start an idea with one click.'); return; }
      go.disabled = true; field.readOnly = true; fallback.hidden = true; say('Saving your idea…');
      const result = await fileIdea(idea);
      field.readOnly = false;
      if (result.order) { field.value = ''; say(''); location.hash = '#/order/' + result.order + '/draft'; return; }
      go.disabled = false;
      say((result.error ? result.error + ' ' : "That didn't work. ") + 'Your idea is still here.');
      fallback.hidden = false;
    });
    // D4 (26 Nov): the idea box is the master's empty-page look (.page-empty): one sentence, the first step right there.
    const step = group('page-empty-step'); step.append(field, count, group('row', go, why, fallback), status);
    el.append(step); el.classList.add('f-idea', 'page-empty'); return el;
  }
  // One idea box for the whole page: it is on screen before the order list has been read, and what you type in it
  // stays when the list arrives.
  let idea = null;
  const theIdea = () => idea || (idea = ideaBox());
  // Pauses (ORCH-2065): the row says what the record says today and saves nothing. Change in Chat only opens Chat with
  // a suggestion; the dashboard keeps a draft you already typed there (then the suggestion is not added) and never sends.
  // An active Autopilot has limits (routine pauses only, its own orders and end date; never putting it live or
  // anything that can't be undone), so the row never says an order runs without pauses.
  function askRow(auto) {
    const on = !!auto?.on, row = group('setting-row f-pauses');
    const hint = meta('Opens Chat. Nothing is sent until you press Send.'); hint.id = 'f-pauses-hint';
    const value = on
      ? group('row-value', p('Autopilot may answer routine pauses until ' + when(auto.until) + '.'),
        meta("Putting it live, and anything that can't be undone, still waits for your OK."), hint)
      : group('row-value', p('Factory waits for your OK at every pause.'), hint);
    let change;
    if (embedded()) {
      change = node('button', 'Change in Chat', 'btn outline sm f-btn'); change.type = 'button';
      change.addEventListener('click', () => toChat(on ? 'Factory: I would like to be asked at every pause again.'
        : 'Factory: I would like Autopilot to answer routine pauses. What would it cover?'));
    } else change = link('Change in Chat', '/#chat');
    change.setAttribute('aria-describedby', hint.id);
    row.append(node('div', 'Pauses', 'row-label'), value, group('row-action', change));
    return group('card', row);
  }
  // Every card of one order on home carries its id, so a background update can find your place again, and its
  // actions say which order they are for ("Open order: Online booking page"), not only "Open order" (ORCH-2046).
  function of(o, el) {
    if (!validId(o.id)) return el;
    el.dataset.order = o.id;
    const title = text(o.title).trim();
    for (const x of el.querySelectorAll('a.btn, button.btn')) {
      const words = x.textContent.trim();
      if (words && !x.hasAttribute('aria-label') && !words.includes(title)) x.setAttribute('aria-label', words + ': ' + title);
    }
    return el;
  }
  function home(data) {
    const orders = array(data.orders), auto = data.autopilot;
    const needing = orders.filter(o => o.open || draftWaiting(o) || reviews(o).length);
    const minutes = needing.reduce((sum, o) => sum + (o.open && Number.isFinite(Number(o.owner_min)) && o.owner_min !== null ? Number(o.owner_min) : 0), 0);
    // one thing per card below (ORCH-6729): an order can wait with a question and with its crew's work at once
    const things = orders.reduce((n, o) => n + (draftWaiting(o) ? 1 : 0) + (o.open || o.phase === 'proposed' ? 1 : 0) + reviews(o).length, 0);
    // D3 B (ORCH-2284): one name, Factory, and the words every page uses: Needs you
    view.append(heading('Factory', things
      ? plural(things, 'thing in Factory needs you', 'things in Factory need you') + '.' + (minutes ? ' About ' + minutes + ' min of your time.' : '')
      : 'Turn an idea into finished work, step by step.', ...settingsButton()));
    // What waits for you comes first, in one block; a kind with nothing in it gets no section of its own (owner
    // 16 Nov, ORCH-72): the missing kinds are named once in a quiet line at the end, not as a wall of empty sections.
    const kinds = [
      ['drafts', orders.filter(draftWaiting), o => {
        const c = card(o.title, meta('Read the draft, then plan the run or ask for changes.'),
          tail(orderLink(o, 'Read draft', '/draft')), draftActions(o, render));
        c.classList.add('f-attention'); return of(o, c);
      }],
      ['proposals', orders.filter(o => o.phase === 'proposed'), o => {
        const need = yourTime(o.owner_min);
        const c = card(o.title, meta('Your helper planned the run. Read it, then start it or say not now.'),
          ...(need ? [meta(capital(need))] : []), tail(orderLink(o, 'Read proposal', '/proposal')));
        c.classList.add('f-attention'); return of(o, c);
      }],
      ['stops', orders.filter(o => o.open && o.phase !== 'proposed'), o => {
        const c = card(o.title, node('h3', openTitle(o, o.open)), ...openBody(o, o.open, false),
          tail(decide(o, 'Answer', true), orderLink(o, 'Review order')));
        c.classList.add('f-attention'); return of(o, c);
      }],
      ['results', orders.filter(o => reviews(o).length), o => reviews(o).map(r => of(o, reviewCard(o, r, true)))],
    ];
    const waiting = kinds.flatMap(([, rows, paint]) => rows.flatMap(paint));
    if (waiting.length) {
      const block = node('section', null, 'f-section f-waits');
      const mark = badge('Needs you'); mark.classList.add('attn');
      block.setAttribute('aria-label', 'Needs you'); block.append(mark, ...waiting); view.append(block);
    }
    // D4: with nothing in Factory yet the idea box IS the page: no switch, no lines about what is missing.
    const empty = !orders.length && !auto?.on;
    const box = theIdea(), boxTitle = box.querySelector('h2');
    if (boxTitle) boxTitle.textContent = empty ? 'No ideas yet. Start with one' : 'Start with an idea';
    if (empty) { view.append(box); return; }
    view.append(box, askRow(auto));
    if (auto?.on) {
      const days = Math.max(0, Math.ceil((Date.parse(auto.until) - Date.now()) / 864e5));
      const autoCard = card('Autopilot on · ' + (days > 1 ? days + ' days left' : days === 1 ? '1 day left' : 'ends today'),
        meta('Ends ' + when(auto.until) + ' · ' + plural(Number(auto.decided_today) || 0, 'decision', 'decisions') + ' today'),
        tail(link('What it decided', '#/autopilot')));
      autoCard.classList.add('f-autopilot'); view.append(autoCard);
    } else if (auto) view.append(tail(link('What it decided', '#/autopilot')));
    const primary = group('stack'), secondary = group('stack');
    const section = (parent, title, rows, paint) => {
      if (!rows.length) return;
      const el = node('section', null, 'f-section'); el.append(node('h2', title), ...rows.map(o => of(o, paint(o)))); parent.append(el);
    };
    const running = orders.filter(o => o.phase === 'started');
    section(primary, 'Running', running, o => o.kind === 'autopilot'
      ? card(o.title, meta('Autopilot order'), p('Your helper answers routine pauses. Putting it live still asks you.'), tail(link('What it decided', '#/autopilot')))
      : card(o.title, stages(o), ...waitNote(o), ...startingNote(o), budget(o), ...(o.next_stop_at ? [meta('Next pause around ' + when(o.next_stop_at))] : []), ...(o.eta ? [meta('Ready around ' + when(o.eta))] : []), tail(orderLink(o))));
    // The summary contract has no shipped timestamp. Do not infer a week from due dates.
    const shipped = orders.filter(o => o.phase === 'shipped');
    section(secondary, 'Shipped', shipped, o => card('✓ ' + text(o.title), badge('Shipped'), tail(orderLink(o))));
    if (shipped.length) secondary.append(meta('Shipped orders are listed from the workspace record; shipment dates are not available yet.'));
    section(secondary, 'Saved ideas', orders.filter(o => (o.phase === 'draft' && !draftWaiting(o)) || ['edit','parked','cancelled','broken'].includes(o.phase)),
      o => card(o.title, ...(o.phase === 'draft' ? draftState(o, orderLink(o)) : [badge(phaseWord(o.phase)), tail(orderLink(o))])));
    const filled = [primary, secondary].filter(col => col.childNodes.length);
    if (filled.length === 2) view.append(group('f-grid', primary, secondary));
    else if (filled.length) view.append(filled[0]);
    const none = [...kinds.filter(([, rows]) => !rows.length).map(([name]) => name), ...(running.length ? [] : ['running orders'])].map(w => w === 'stops' ? 'pauses' : w);
    if (none.length) view.append(meta((waiting.length || filled.length ? 'Nothing else in Factory right now: no ' : 'Nothing in Factory right now: no ')
      + listWords(none) + '. They show here when they come.'));
    // Budget health lives on the cards of running orders; with none running, one quiet line says where it will show,
    // so the page never hides it without a word (owner 18 Nov, ORCH-480).
    if (!running.length) view.append(meta('Budget health: shows here once an order runs.'));
  }
  // ["drafts", "stops", "results"] -> "drafts, stops or results"
  const listWords = words => words.length < 2 ? words.join('') : words.slice(0, -1).join(', ') + ' or ' + words[words.length - 1];
  function line(items) {
    const el = node('ol', null, 'f-line');
    for (const item of array(items)) {
      const li = node('li', (item.stop ? '◇ ' : '') + stageLabel(item), item.stop ? 'stop' : '');
      li.append(node('small', item.why)); el.append(li);
    }
    return el;
  }
  const roles = {manager: 'Manager', builder: 'Builder', reviewer: 'Reviewer'};
  const roleName = role => roles[role] || capital(role);
  // the tool by its name as people write it, capitalised, not the lower-case command (report r-1118-0907)
  const toolName = agent => capital(text(agent));
  function crewPlan(crew) {
    return list(array(crew).map(c => roleName(c.role) + ' · ' + toolName(c.agent) + ' — ' + text(c.why)));
  }
  function limits(data) {
    data = data || {};
    const rows = [];
    if (data.days != null) rows.push('Runs for ' + plural(Number(data.days), 'day', 'days') + '. Then your helper stops and asks you to renew.');
    if (data.max_orders != null) rows.push('At most ' + plural(Number(data.max_orders), 'order', 'orders') + ' at once.');
    if (data.active_min_per_day != null) rows.push('Target: ' + duration(data.active_min_per_day) + ' of active work a day. You get a heads-up when it is reached; Autopilot keeps going.');
    if (data.api_usd_per_day != null) rows.push('Target: $' + text(data.api_usd_per_day) + ' of AI cost a day · not enforced yet');
    return list(rows);
  }
  const mayDecide = {routine: 'Routine improvements', taste: 'Taste decisions within your house rules'};
  const alwaysAsks = ['Shipping: the final Ship stop.', 'Anything that cannot be undone.', 'Scope changes and budget beyond the limits.', 'New logins, connections or keys.', 'Anything touching another workspace.', 'Creating, renewing or widening Autopilot.'];
  // The proposal's Time + budget card: only the rows that have a value (never "$—" or "Ready around —"). Your time is
  // in the summary line above, so the card does not say it again (report r-1119-2059, ORCH-965).
  function timeBudget(time, b) {
    const has = v => v !== null && v !== undefined && v !== '';
    const rows = [], first = [];
    if (has(time.active_min)) first.push('~' + duration(time.active_min) + ' active');
    if (has(b.api_usd_target)) first.push('AI cost about $' + text(b.api_usd_target));
    if (first.length) rows.push(['p', first.join(' · ')]);
    if (has(time.eta_from) || has(time.eta_to)) rows.push(['p', 'Ready around ' + whenRange(time.eta_from, time.eta_to)]);
    if (has(b.preset)) rows.push(['meta', 'Budget · ' + capital(b.preset)]);
    const limit = has(b.active_min_cap) ? 'Time limit (active time): ' + duration(b.active_min_cap) + '.' : '';
    const target = has(b.api_usd_target) ? 'AI cost is a target, not a limit.' : '';
    if (limit || target) rows.push(['meta', [limit, target].filter(Boolean).join(' ')]);
    if (!rows.length) rows.push(['meta', 'Time and budget are not planned yet.']);
    return rows;
  }
  function proposal(order) {
    const data = order.proposal;
    if (!data) {
      view.append(toOrder(heading(order.title, 'Run proposal'), order),
        card('No plan yet', p('This order has no run proposal yet. The order page says what comes next.'), group('actions', orderLink(order))));
      return;
    }
    const about = data.kind === 'autopilot' ? 'Autopilot proposal · ' + text(data.goal) : 'Run proposal' + (order.open ? ' · review the whole run before answering' : '');
    view.append(toOrder(heading(data.title || order.title, about + (order.phase === 'parked' ? ' · ' + phaseWord('parked') : ''), orderLink(order, 'Run details')), order));
    // The page ends with what you can do now: answer the open question, or start a run you saved for later; else nothing.
    const next = order.open ? [answer(order)] : order.phase === 'parked' ? [parkedCard(order)] : [];
    if (data.kind === 'autopilot') {
      const l = data.limits || {};
      const parts = [];
      if (l.days != null) parts.push(plural(Number(l.days), 'day', 'days'));
      if (l.max_orders != null) parts.push('at most ' + plural(Number(l.max_orders), 'order', 'orders') + ' at once');
      if (data.report_at) parts.push('daily report at ' + data.report_at);
      view.append(node('p', parts.join(' · '), 'f-summary'),
        group('grid-2', card('May decide', list(array(data.may_decide).map(x => mayDecide[x] || capital(x))), ...(array(data.examples).length ? [meta('Examples: ' + array(data.examples).join('; '))] : [])),
          card('Always asks you', list(alwaysAsks))),
        card('Limits & duration', limits(data.limits)), card('Done means', list(data.done_means)), ...next); return;
    }
    // the planned time only while the run waits for your Start or runs, as order.eta (ORCH-5112)
    const time = {...data.time, ...(['proposed', 'started'].includes(order.phase) ? {} : {eta_from: null, eta_to: null})}, b = data.budget || {};
    view.append(p(data.goal));
    const summary = [];
    if (time.active_min != null) summary.push('~' + duration(time.active_min));
    if (b.api_usd_target != null) summary.push('AI cost about $' + text(b.api_usd_target));
    if (time.owner_min != null) summary.push(yourTime(time.owner_min));
    if (time.eta_from || time.eta_to) summary.push('ready around ' + whenRange(time.eta_from, time.eta_to));
    if (summary.length) view.append(node('p', summary.join(' · '), 'f-summary'));
    view.append(group('f-three', card('Stages', line(data.line)),
      card('Time + budget', ...timeBudget(time, b).map(([kind, words]) => kind === 'p' ? p(words) : meta(words))),
      card('Team + what it needs', crewPlan(data.crew), list(array(data.needs).map(n => (n.ready ? '✓ Ready · ' : 'Needs you · ') + text(n.what) + (!n.ready && n.fix ? ' — ' + n.fix : '')), 'No additional needs recorded.'))));
    for (const h of array(order.handover)) {
      const tiles = group('actions', ...array(h.files).map(f => badge(f.split('/').pop())));
      view.append(card(text(h.name) + ' does this', p(text(h.name) + ' makes ' + text(h.title) + (h.minutes ? ' · about ' + h.minutes + ' min' : '')), meta(h.why),
        p('They get: this brief' + (array(h.files).length ? ' and ' + plural(array(h.files).length, 'file', 'files') + ':' : '')), ...(array(h.files).length ? [tiles] : []),
        meta(text(h.name) + '’s time is not counted here. Everything else stays here, and ' + text(h.name) + ' allows it on their side.')));
    }
    view.append(group('grid-2', card('Done means', list(data.done_means)), card('Won’t do', list(data.wont_do), node('h3','What putting it live does'), p(data.ship?.does), meta('Undo: ' + text(data.ship?.undo)))));
    const assumptions = card('Assumptions');
    for (const a of array(data.assumptions)) assumptions.append(group('row', ...(a.uncertain ? [badge('Unsure')] : []), p(a.text)));
    if (!array(data.assumptions).length) assumptions.append(meta('No assumptions recorded.'));
    assumptions.append(meta('Resolve unsure assumptions on the ticket before Start.'));
    view.append(assumptions, ...next);
    // The whole plan, shown plainly lower down (no Details toggle); stages and team are in the cards above.
    const plan = card('The whole plan', node('h3', 'Tasks'), list(array(data.tasks).map(t => text(t.title) + ' · ' + roleName(t.role) + ' · ' + capital(t.stage)), 'No tasks planned yet.'));
    if (array(data.skipped).length) plan.append(node('h3', 'Skipped stages'), list(data.skipped.map(s => capital(s.stage) + ' — ' + text(s.why))));
    if (array(data.handovers).length) plan.append(node('h3', 'Handed to other workspaces'), list(data.handovers.map(h => text(h.task) + ' → ' + text(h.workspace) + ' — ' + text(h.why))));
    view.append(plan);
  }
  // A task handed to another workspace that nobody has picked up for a day: one click asks your helper to propose "Do it here instead".
  const DAY = 24 * 3600 * 1000, handoverOpen = ['waiting_start', 'waiting_allow', 'queued'];
  const waitedADay = w => handoverOpen.includes(w.state) && w.since && Date.now() - Date.parse(w.since) > DAY;
  function doItHere(order, c) {
    const button = node('button', 'Ask Helper to do it here', 'btn outline sm'); button.type = 'button';
    const status = node('span', null, 'meta'); status.setAttribute('role', 'status');
    button.addEventListener('click', async () => {
      button.disabled = true; status.textContent = ' Sending…';
      const result = await toAgent(order.id, 'Propose a change "Do it here instead" for the task "' + text(c.title) + '": ' + text(c.with.name) + ' has not finished it after a day.');
      status.textContent = result.ticket ? ' Sent. Your helper proposes the change; you decide.' : ' That didn’t work. Nothing was sent.';
      if (!result.ticket) button.disabled = false;
    });
    return group('actions', button, status);
  }
  function tiny(order) { return card('Changed during the run', list(array(order.tiny).map(t => text(t.what) + ' · +' + text(t.minutes) + ' min'), 'Nothing changed during the run.')); }
  // Every ticket status in plain words (ORCH-5112); one this page does not know shows no word, never the raw one.
  const statusWord = {open: 'not started', todo: 'not started', ready: 'to do', doing: 'working', active: 'working', waiting: 'waiting', review: 'in review', done: 'done', dropped: "won't do", blocked: 'blocked'};
  // ORCH-5055: an order that is still an idea or a draft shows only what has content; one line names what comes later.
  const andWords = names => names.length < 2 ? names.join('') : names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
  function orderPage(order, idea) {
    const isDraft = order.phase === 'draft', later = [];
    const has = (name, filled) => { if (isDraft && !filled && !later.includes(name)) later.push(name); return !isDraft || filled; };
    const phase = order.phase === 'started' ? (waitWords(order) ? 'Waiting' : 'Running') : phaseWord(order.phase);
    view.append(inner(heading(order.title, [phase, order.stage && order.phase !== 'shipped' ? 'Stage: ' + stageName(order, order.stage) : '', order.eta ? 'Ready around ' + when(order.eta) : ''].filter(Boolean).join(' · '), ...(order.proposal ? [orderLink(order, 'Read proposal', '/proposal')] : [])), 'Factory', '#/'));
    if (order.kind === 'autopilot') {
      view.append(card('Autopilot order', p('Your helper answers routine pauses. Putting it live still asks you.'),
        group('actions', link('What it decided', '#/autopilot'), ticket(order.id, 'Open order ticket', false))));
    }
    const lineCard = card('Stages', stages(order), ...waitNote(order), ...startingNote(order), ...(order.kind === 'run' && order.phase === 'started' ? [nextStop(order)].filter(Boolean) : []));
    // the stage review sits right under the line (ORCH-335): on a phone it comes before the long lists, not after them
    const b = order.budget || {};
    const main = group('stack', ...(has('stages', array(order.line).length || waitWords(order) || order.starting) ? [lineCard] : []), ...reviews(order).map(r => reviewCard(order, r, false)),
      ...(has('time and budget', (b.used != null && Number(b.cap) > 0) || order.due) ? [card('Time + budget', budget(order), ...(order.due ? [meta('Due ' + when(order.due))] : []))] : []));
    const crew = card('Team now');
    for (const c of array(order.crew)) {
      const label = c.with ? [roleName(c.role), c.with.name, c.with.words].filter(Boolean).join(' · ') : [roleName(c.role), c.agent ? toolName(c.agent) : '', statusWord[c.status]].filter(Boolean).join(' · ');
      const row = group('f-record f-crew');
      if (validId(c.ticket)) { const a = link(label + ' ↗', '/#ticket/' + c.ticket); a.className = 'f-crewlink'; a.title = c.title || ''; row.append(a); } else row.append(node('span', label));
      row.append(meta(c.title));
      if (c.with && waitedADay(c.with) && embedded() && validId(order.id)) row.append(doItHere(order, c));
      crew.append(row);
    }
    if (!array(order.crew).length) crew.append(meta('Nobody assigned yet.'));
    if (has('team', array(order.crew).length)) main.append(crew);
    if (has('changes', array(order.tiny).length)) main.append(tiny(order));
    const timeline = node('ol', null, 'f-timeline');
    for (const a of array(order.activity)) { const li = node('li'); li.append(meta(when(a.at)), p(noIso(a.text))); timeline.append(li); }
    if (has('activity', timeline.children.length)) main.append(card('Activity', timeline.children.length ? timeline : meta('No activity recorded.')));
    const aside = group('stack');
    if (order.phase === 'draft') {  // the same rule as Factory home and the draft page (draftWaiting)
      const c = draftWaiting(order)
        ? card('Your draft is ready', meta('Read the draft, then plan the run or ask for changes.'),
          tail(orderLink(order, 'Read draft', '/draft')), draftActions(order, render))
        : card('Draft', ...draftState(order, ...(validId(order.id) && !order.needs_helper ? [ticket(order.id, 'Open the ticket', false)] : [])));
      if (draftWaiting(order)) c.classList.add('f-attention');
      aside.append(c);
    }
    if (order.phase === 'parked') aside.append(parkedCard(order));
    if (order.open) {
      const question = card('Needs you', node('h3', openTitle(order, order.open)), ...openBody(order, order.open, true), ...choices(order.open), answer(order));
      question.classList.add('f-attention'); aside.append(question);
    }
    aside.append(...questionCards(order));
    if (order.problem) aside.append(card('Something is wrong with this order', p(order.problem), group('actions', ticket(order.id, 'Open order ticket', false))));
    const changes = card('Changes');
    for (const c of array(order.changes)) changes.append(group('f-record', badge(capital(c.state)), node('h3', c.title), meta('+' + text(c.adds_min) + ' min'), ...(c.state === 'open' ? [group('actions', decide(order))] : [])));
    if (!array(order.changes).length) changes.append(meta('No changes proposed.'));
    if (has('changes', array(order.changes).length)) aside.append(changes);
    const stops = card('Pauses');
    const stateWord = {open: 'waiting for you', decided: 'decided by your helper', answered: 'answered', ignored: 'not counted'};
    for (const s of array(order.stops)) if (validVersion(s.n)) stops.append(group('f-record', orderLink(order, stageName(order, s.stage) + ' · round ' + s.n, '/stop/' + s.n), meta([stateWord[s.state] || s.state, s.answer].filter(Boolean).join(' · '))));
    if (!stops.querySelector('a')) stops.append(meta('No checks yet.'));
    if (has('pauses', stops.querySelector('a'))) aside.append(stops);
    const own = String(idea?.text || '').trim(), first = array(order.drafts).find(d => Number(d.v) === 1);
    aside.append(own
      ? card('Your idea', p(own), meta(['Version 1', first?.at ? when(first.at) : ''].filter(Boolean).join(' · ')))
      : card('Drafts', draftTabs(order)));
    if (!isDraft) { view.append(group('f-order', main, aside)); return; }
    // one column: where it stands first, then whatever the order already has
    view.append(group('stack', ...aside.children, ...main.children));
    if (later.length) view.append(meta(capital(andWords(later)) + ' show here once ' + (draftWaiting(order) ? 'the run is planned.' : 'the draft is there.')));
  }
  function imageName(value) {
    // The API also accepts an explicit stop-round folder (for example s1/before.png).
    // No arbitrary directories, URLs, encoded separators or traversal.
    return typeof value === 'string' && /^(?:s[1-9][0-9]{0,3}\/)?[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,79}\.(png|jpg|jpeg|webp|gif)$/i.test(value) && !value.includes('..');
  }
  function preview(order, label, value) {
    const figure = node('figure'); figure.append(node('figcaption', label));
    if (validId(order.id) && imageName(value)) {
      const src = prefix + '/api/order/' + order.id + '/file/' + value.split('/').map(encodeURIComponent).join('/');
      // in the dashboard's sandboxed frame a picture address carries the frame pass (kit/frame.js, ORCH-186)
      const img = node('img'); img.alt = label + ' review image'; img.src = window.OrchFrame ? window.OrchFrame.url(src) : src;
      img.addEventListener('error', () => img.replaceWith(meta(label + ' image unavailable.')), {once:true}); figure.append(img);
    } else figure.append(meta(value ? 'Picture unavailable.' : 'No picture for this one yet.'));
    return figure;
  }
  const picturesOf = item => [item.before, item.after].filter(imageName);
  // Look options at a taste item (#949): 2-3 pictures side by side in the kit's decision tiles, each opens big in the
  // kit's result overlay. The pick is the helper's plain question on the order whose options are the look titles:
  // "Choose a look" opens the dashboard's own question card for it (the page never answers).
  function lookQuestion(order, looks) {
    const titles = looks.map(l => l.title);
    return array(order.questions).find(x => validQuestion(x?.q) && titles.every(t => array(x.options).includes(t))) || null;
  }
  function lookCards(order, item) {
    const looks = array(item.looks).filter(l => l && typeof l.title === 'string' && l.title).slice(0, 3);
    if (looks.length < 2) return [];
    const grid = group('decision-shown');
    const big = [];
    for (const [i, look] of looks.entries()) {
      const name = 'Look ' + 'ABC'[i] + ': ' + look.title;
      if (!validId(order.id) || !imageName(look.picture)) { grid.append(group('stack', node('b', name), meta('Picture unavailable.'))); continue; }
      const raw = prefix + '/api/order/' + order.id + '/file/' + look.picture.split('/').map(encodeURIComponent).join('/');
      const src = window.OrchFrame ? window.OrchFrame.url(raw) : raw;
      const index = big.push({type: 'picture', name, src, alt: name}) - 1;
      const shot = node('button', null, 'decision-shot'); shot.type = 'button';
      shot.setAttribute('aria-label', 'Open big · ' + name);
      const thumb = node('span', null, 'opt-thumb');
      const img = node('img'); img.alt = name; img.src = src;
      img.addEventListener('error', () => thumb.replaceChildren(meta('Picture unavailable.')), {once: true});
      thumb.append(img); shot.append(thumb, node('b', name));
      shot.addEventListener('click', () => { if (window.UI?.resultOverlay) window.UI.resultOverlay(big, index); });
      grid.append(shot);
    }
    const q = lookQuestion(order, looks);
    const out = [node('h3', 'Pick a look'), grid];
    out.push(q ? tail(decide(order, 'Choose a look', false, q.q)) : meta('Say which look you want when you answer this pause.'));
    return out;
  }
  const askState = {queued: 'Queued', delivered: 'Delivered', answered: 'Answered', failed: 'Failed', partial: 'Partly sent', closed: 'Closed'};
  const askPill = state => { const el = node('span', null, 'pill ' + ({answered: 'done', failed: 'needs', partial: 'needs', queued: 'todo'}[state] || 'working')); el.append(node('span', askState[state] || state)); return el; };
  // "Maya says" / "Design's helper says": text from another workspace is data, shown as plain text and cut to a few lines.
  function replyBlock(a, r, retry) {
    const row = group('list-row', askPill('answered'), group('grow', node('strong', r.by === 'helper' ? a.ws_name + "'s helper says: " : a.ws_name + ' says: '), document.createTextNode(text(r.text)), ...(r.more ? [meta(' …more on the ask ticket')] : [])), meta(r.at ? when(r.at) : ''));
    const add = node('button', 'Add to my comments', 'btn ghost sm'); add.type = 'button';
    add.addEventListener('click', async () => {
      const quoted = a.ws_name + ' wrote: "' + text(r.text).replace(/\s+/g, ' ') + '"';
      try { await navigator.clipboard.writeText(quoted); add.textContent = 'Copied · paste it into your comments'; } catch (_) { add.textContent = 'Could not copy'; }
    });
    row.append(add);
    return row;
  }
  function otherViews(order, stop, openAskDialog) {
    const c = card('Other views', meta('They advise. You decide.'));
    for (const a of array(stop.asks)) {
      const replies = array(a.replies);
      if (replies.length) for (const r of replies) c.append(replyBlock(a, r));
      else {
        const note = {queued: a.ws_name + ' is offline. Your question goes out when it is back.', failed: a.note || 'Not delivered to ' + a.ws_name + '.', partial: a.note || 'Only part of it reached ' + a.ws_name + '.', closed: 'Asked ' + a.ws_name + ' · closed when you answered', delivered: 'Asked ' + a.ws_name + ' · no answer yet'}[a.state] || 'Asked ' + a.ws_name;
        const row = group('list-row', askPill(a.state), group('grow', document.createTextNode(note)), meta(a.at ? when(a.at) : ''));
        if ((a.state === 'failed' || a.state === 'partial') && openAskDialog) { const again = node('button', 'Send again', 'btn outline sm'); again.type = 'button'; again.addEventListener('click', () => openAskDialog(a)); row.append(again); }
        c.append(row);
      }
    }
    return c;
  }
  // The dialog: who, exactly what leaves this computer (the line and the items you tick), a check for passwords and keys.
  function askDialog(order, stop, reach) {
    const items = array(stop.data?.items);
    const d = node('dialog', null, 'dialog'); d.setAttribute('aria-labelledby', 'ask-title');
    const select = node('select', null, 'input'); select.setAttribute('aria-label', 'Who');
    for (const w of reach) { const o = node('option', w.name + (w.description ? ' · ' + w.description : '')); o.value = w.ws; select.append(o); }
    const who = node('label', 'Who', 'field'); who.append(select);
    const ticks = items.map((item, i) => {
      const n = picturesOf(item).length;
      const box = node('input'); box.type = 'checkbox'; box.checked = true;
      // one text block, so a "not sent" note added later flows with the item's words instead of a column of its own
      const words = node('span'); words.append(document.createTextNode(' ' + text(item.title) + (n ? ' · before and after (' + plural(n, 'picture', 'pictures') + ')' : '')));
      const label = node('label', null, 'check-label'); label.append(box, words);
      return {box, label, words, i, name: text(item.title), text: words.firstChild, suffix: n ? ' · before and after (' + plural(n, 'picture', 'pictures') + ')' : '', pictures: n};
    });
    const checked = meta('Checking for passwords and keys…');
    const excluded = group('stack');
    const selected = meta('');
    // one status region: the check's result, the items it kept here and what is still ticked, read out when it changes
    const status = group('stack', checked, excluded, selected); status.setAttribute('role', 'status');
    // a long item name is shown whole on its tick box; the summary lines keep it short
    const short = name => '“' + (name.length > 60 ? name.slice(0, 59).trimEnd() + '…' : name) + '”';
    const quoted = items => items.map(t => short(text(t)));
    const names = list => list.length < 2 ? list.join('') : list.slice(0, -1).join(', ') + ' and ' + list[list.length - 1];
    const showSelected = () => {
      const on = ticks.filter(t => t.box.checked);
      // zero items is not zero content: the card title, the line and the question still go
      selected.textContent = on.length
        ? 'Still sent: ' + (on.length <= 3 ? names(quoted(on.map(t => t.name))) + ' (' + on.length + ' of ' + plural(ticks.length, 'item', 'items') + ')' : on.length + ' of ' + plural(ticks.length, 'item', 'items')) + ', plus the title, the line and the question above.'
        : 'No items ticked. Send still sends the title, the line and the question above.';
    };
    for (const t of ticks) t.box.addEventListener('change', showSelected);
    showSelected();
    const preview = group('stack', meta('Reading what will be sent…'));
    const problem = p(''); problem.hidden = true; problem.setAttribute('role', 'alert');
    const cancel = node('button', 'Cancel', 'btn'); cancel.type = 'button'; cancel.addEventListener('click', () => d.close());
    const send = node('button', 'Send', 'btn primary'); send.type = 'button'; send.disabled = true;
    const close = node('div', null, 'row between'); close.append(node('h2', 'Ask another workspace'));
    close.firstChild.id = 'ask-title';
    d.append(close, who, node('h3', 'What leaves this computer'), preview, ...ticks.map(t => t.label),
      p('Not sent: other orders, crew logs, budget, chat, anything you untick.'), status, problem, group('actions actions-end', cancel, send));
    // the check runs when the dialog opens, before Send: an item with a picture that has a hit, or that could not be
    // checked, is unticked and disabled; the status says which item stays here, why, and what is still ticked
    read('/api/order/' + order.id + '/stop/' + stop.n + '/scan').then(scan => {
      let kept = 0;
      // exactly what the add-on sends, built by the one function that sends it: card title, line, question, item texts
      preview.replaceChildren(node('strong', text(scan.title)), p('“' + text(scan.line) + '”'), meta('Question: ' + text(scan.question)));
      for (const row of array(scan.items)) { const t = ticks[row.i]; if (t) { t.name = text(row.check); t.text.nodeValue = ' ' + t.name + t.suffix; } }
      for (const row of array(scan.items)) {
        const t = ticks[row.i]; const bad = array(row.files).filter(f => f.ok === false);
        if (!t || !bad.length) continue;
        kept += 1;
        t.box.checked = false; t.box.disabled = true;
        // a known hit (the scan found something) reads differently from a picture that could not be checked at all
        const found = bad.some(f => f.found === true);
        t.words.append(node('strong', found ? ' · not sent: password or key found' : ' · not sent: could not check'));
        const why = bad.map(f => text(f.name) + ' ' + (f.why ? text(f.why) : 'could not be checked') + '.');
        const rest = t.pictures > 1 ? 'The item and its ' + plural(t.pictures, 'picture', 'pictures') + ' stay here.' : 'The item and its picture stay here.';
        excluded.append(group('banner attn', group('grow', node('strong', (found ? 'Password or key found' : 'Could not check') + ' · ' + short(t.name) + ' is not sent'), p(why.join(' ') + ' ' + rest))));
      }
      checked.textContent = 'Checked for passwords and keys: nothing found.'; checked.hidden = kept > 0;
      showSelected();
      send.disabled = false;
    }).catch(() => { checked.textContent = 'Could not check for passwords and keys now. Send checks again before anything leaves.'; send.disabled = false; });
    send.addEventListener('click', async () => {
      send.disabled = true; cancel.disabled = true; problem.hidden = true;
      const picked = ticks.filter(t => t.box.checked).map(t => t.i);
      const result = await askWorkspace(order.id + ':s' + stop.n + ':' + select.value + ':' + (picked.length ? picked.join(',') : '-'));
      if (result.state) { d.close(); render(); return; }  // partial: the row on the stop says what went out
      problem.textContent = result.error || 'It was not sent. Nothing left this computer. Try again.'; problem.hidden = false;
      send.disabled = false; cancel.disabled = false;
    });
    d.addEventListener('close', () => d.remove());
    document.body.append(d);
    d.showModal();
  }
  // Beside Ship it: what it does and how to undo it (R7.3), from the proposal the person started, as on the question card.
  function shipWords(order, stop) {
    const ship = stop.stage === 'ship' ? order.proposal?.ship : null;
    return ship ? [group('banner', group('grow', node('strong', 'What putting it live does'), p(ship.does), meta('Undo: ' + text(ship.undo))))] : [];
  }
  function stopPage(order, round, reach = []) {
    const stop = array(order.stops).find(s => String(s.n) === round);
    if (!stop) throw Object.assign(new Error('Stop not found'), {gone: true});
    const data = stop.data || {};
    const canAsk = stop.state === 'open' && embedded() && reach.length > 0 && validId(order.id);
    const ask = canAsk ? node('button', 'Ask another workspace', 'btn outline sm f-btn') : null;
    if (ask) { ask.type = 'button'; ask.addEventListener('click', () => askDialog(order, stop, reach)); }
    view.append(toOrder(heading(stageName(order, stop.stage) + ' · your check', order.title, ...(ask ? [ask] : []), orderLink(order)), order), meta([({open: 'Waiting for you', decided: 'Decided by your helper', answered: 'Answered', ignored: 'Not counted'})[stop.state] || stop.state, stop.answer].filter(Boolean).join(' · ')));
    for (const [index, item] of array(data.items).entries()) {
      const looks = item.tag === 'taste' ? lookCards(order, item) : [];
      const compare = group('f-compare', preview(order, 'Before', item.before), preview(order, 'After', item.after));
      const c = card(item.title, badge(tagWord(item.tag)), ...(looks.length && !item.before && !item.after ? [] : [compare]), ...looks);
      if (imageName(item.before) && imageName(item.after)) {
        const label = node('label', 'Compare before / after', 'stack');
        const range = node('input', null, 'f-range'); range.type = 'range'; range.min = '15'; range.max = '85'; range.value = '50';
        range.setAttribute('aria-label', 'Before and after comparison balance · item ' + (index + 1));
        range.addEventListener('input', () => { const split = Number(range.value); compare.style.gridTemplateColumns = 'minmax(0,' + split + 'fr) minmax(0,' + (100 - split) + 'fr)'; });
        label.append(range); c.append(label);
      }
      const tryIt = previewLink(item.preview);
      if (tryIt) c.append(group('actions', tryIt));
      if (item.recommend) c.append(meta('Your helper suggests: ' + item.recommend));
      c.append(meta('Review images and pins are view-only here. Add feedback on the order ticket.')); view.append(c);
    }
    if (array(stop.asks).length) view.append(otherViews(order, stop, canAsk ? () => askDialog(order, stop, reach) : null));
    if (stop.autopilot_waits) view.append(p('Autopilot waits for you on this stop, because you asked for a view.'));
    view.append(group('grid-2', card('Checked', list(data.checked)), card('Not checked', list(data.not_checked))),
      card('Changed during the run', list(data.changed_during_run)), ...shipWords(order, stop), answer(stop.state === 'open' ? order : {...order, open: null}));
  }
  function autopilot(data) {
    view.append(inner(heading('Autopilot', 'What your helper may decide on its own. Putting it live still asks you.'), 'Factory', '#/'));
    const grants = card('What you allowed');
    for (const grant of array(data.grants)) grants.append(group('f-record', node('h3', (grant.live ? 'Active until ' : 'Ended ') + when(grant.until)),
      node('h3', 'May decide'), list(array(grant.may).map(x => mayDecide[x] || capital(x))), node('h3', 'Limits'), limits(grant.limits), group('actions', ticket(grant.order, 'Open order ticket', false))));
    if (!array(data.grants).length) grants.append(meta('Nothing yet. Your helper asks you at every pause.'));
    const decisions = card('What it decided');
    for (const d of array(data.decisions)) decisions.append(group('f-record', node('h3', d.answer), p('Decided by your helper · ' + noIso(d.why)), meta(when(d.at)), group('actions', ticket(d.order, 'Open order ticket', false))));
    if (!array(data.decisions).length) decisions.append(meta('Your helper has not decided anything on its own yet.'));
    view.append(group('grid-2', grants, card('Always asks you', list(alwaysAsks))), decisions);
  }
  // ORCH-6599: the draft as a normal page (the kit's one safe Markdown view: HTML stays text)
  const draftText = text => window.FileViewer?.renderMd ? window.FileViewer.renderMd(text) : node('p', text, 'preserve-lines');
  function draftTabs(order, selected) {
    const nav = node('nav', null, 'f-tabs'); nav.setAttribute('aria-label', 'Draft versions');
    for (const d of array(order.drafts)) if (validVersion(d.v)) {
      const a = orderLink(order, 'Version ' + d.v, '/draft/' + d.v);
      if (String(d.v) === selected) a.setAttribute('aria-current','page');
      if (d.at) a.title = when(d.at); nav.append(a);
    }
    if (!nav.children.length) nav.append(meta('No draft versions yet.'));
    return nav;
  }
  async function read(path, signal) {
    const response = await fetch(prefix + path, {signal});
    if (!response.ok) throw Object.assign(new Error('Read failed'), {status: response.status});
    const data = await response.json();
    if (!data || typeof data !== 'object' || data.error) throw new Error('Read failed');
    return data;
  }
  let request = 0, controller;
  // Factory's process is off (ORCH-1857): where and by whom it is started again, and what that wakes. No button: the
  // dashboard's Start starts every add-on of the workspace, and starting Factory can start helpers (keep it deliberate).
  function stopped(workspace) {
    const named = typeof workspace === 'string' && workspace.trim();
    const what = p(); what.append(node('strong', 'Factory is not running in ' + (named ? 'the workspace “' + workspace.trim() + '”.' : 'this workspace.')));
    const how = p('Whoever runs orch for that workspace can start it again there with ');
    how.append(node('code', 'orch factory start'), '. Factory then starts helpers again on its started runs.');
    const box = group('f-banner stack', what, how);
    box.dataset.key = 'factory-stopped';
    return box;
  }
  // Automation is paused in this workspace (ORCH-5113): the same words as the dashboard's own line on Home, and the way
  // there: its Turn on is the one control, Factory has no second one.
  function pausedNotice(paused) {
    const why = text(paused.reason || '').replace(/[.\s]+$/, '');
    const what = p(); what.append(node('strong', 'Automation is paused' + (why ? ': ' + why : '') + '.'), ' Nothing starts by itself.');
    const box = group('banner attn', group('grow', what), link('Turn it on from Home', '/#home'));
    box.dataset.key = 'factory-paused';
    return box;
  }
  // The notices are a live region: they are replaced only when their words change, so an update never says them again.
  function showNotices(homeData, ...data) {
    const next = [];
    if (homeData.day_limit?.warning) next.push(node('p', homeData.day_limit.warning, 'f-banner'));
    if (homeData.paused) next.push(pausedNotice(homeData.paused));
    if (homeData.watcher === false) next.push(stopped(homeData.workspace));
    if ([homeData, ...data].some(d => d?.stale === true)) next.push(node('p', 'This may not show the latest changes yet. It updates by itself when Factory answers again.', 'f-banner'));
    if (next.map(n => n.textContent).join('\n') !== [...notices.children].map(n => n.textContent).join('\n')) notices.replaceChildren(...next);
  }
  // Your place on the page (ORCH-2046): the focused action, the order card and part of the page it is in, and where it
  // sits on screen. A background update draws the page anew and puts you back on the same action, where it was.
  const partOf = el => { const s = el.closest('section.f-section'); return s ? s.getAttribute('aria-label') || s.querySelector('h2')?.textContent || '' : ''; };
  const orderOf = el => el.closest('[data-order]')?.dataset.order || '';
  const actionOf = el => [el.tagName, el.getAttribute('aria-label') || '', el.textContent.trim()].join('\n');
  const sameAction = (a, b) => actionOf(a) === actionOf(b) && (a.getAttribute('href') || '') === (b.getAttribute('href') || '');
  const FOCUSABLE = 'a[href], button:not([disabled]), summary, input:not([disabled]), select:not([disabled]), textarea';
  function placeNow() {
    const el = document.activeElement, y = window.scrollY;
    if (!el || !view.contains(el) || el === view || el.tagName === 'H1') return {y};
    const boxes = [...view.querySelectorAll('[data-order]')], box = el.closest('[data-order]');
    const twins = [...view.querySelectorAll(el.tagName)].filter(x => sameAction(x, el) && orderOf(x) === orderOf(el) && partOf(x) === partOf(el));
    const r = el.getBoundingClientRect();
    return {y, el, nth: twins.indexOf(el), order: orderOf(el), part: partOf(el), at: boxes.indexOf(box), orders: boxes.map(b => b.dataset.order),
      top: r.bottom > 0 && r.top < window.innerHeight ? r.top : null};
  }
  function putBack(place, before) {
    window.scrollTo(0, place.y);
    if (!place.el) return;
    const old = place.el, all = sel => [...view.querySelectorAll(sel)];
    const usable = x => x && !x.matches(':disabled') && !x.closest('[hidden]');
    // 1 the same action of the same order in the same part, 2 the same action of that order anywhere on the page
    const same = all(old.tagName).filter(x => sameAction(x, old) && orderOf(x) === place.order);
    const here = same.filter(x => partOf(x) === place.part);
    let target = [here[Math.min(place.nth, here.length - 1)], ...here, ...same].find(usable), words = '';
    if (!target && place.order) {
      // 3 it is gone: the order that came after it (or else before it), on the same action when it has one
      const near = [...place.orders.slice(place.at + 1), ...place.orders.slice(0, Math.max(place.at, 0)).reverse()].filter(id => id !== place.order);
      for (const id of near) {
        const box = view.querySelector('[data-order="' + CSS.escape(id) + '"]');
        if (!box) continue;
        const links = [...box.querySelectorAll(FOCUSABLE)].filter(usable);
        target = links.find(x => x.tagName === old.tagName && x.textContent.trim() === old.textContent.trim()) || links[0];
        if (target) { words = '“' + text(before.get(place.order)) + '” is no longer here. You are on “' + text(titles.get(id)) + '”.'; break; }
      }
      if (!target) words = '“' + text(before.get(place.order)) + '” is no longer here. You are at the top of the page.';
    } else if (!target) words = 'This part of the page changed. You are at the top of the page.';
    target = target || view.querySelector('h1');
    if (!target) return;
    target.focus({preventScroll: true});
    if (target.tagName === 'H1') target.scrollIntoView({block: 'nearest'});
    else if (place.top !== null) window.scrollBy(0, target.getBoundingClientRect().top - place.top);
    if (words) said.textContent = words;  // said once; an update that keeps your place says nothing
  }
  let titles = new Map(), following = false, refreshFailed = false;
  const updating = node('p', 'Updating…', 'meta');
  updating.setAttribute('role', 'status');
  function keepWhileUpdating() {
    refreshFailed = true;
    if (!notices.contains(updating)) notices.append(updating);
  }
  // What could not be shown. Gone (404, an unknown address): reading it again cannot help, so the way back is the one
  // step. Anything else: Try again, and the way back when this is not the Factory home (ORCH-5112).
  function failed(error) {
    const back = primary => link('Back to Factory', '#/', primary), atHome = ['', '#/', '#content'].includes(location.hash);
    // on the Factory home itself the way back leads nowhere, so there it is always Try again
    if ((error?.gone || error?.status === 404) && !atHome) return error.order
      ? card('This order no longer exists', p('It was deleted, or the link is wrong. Factory shows every order there is.'), group('actions', back(true)))
      : card('This page does not exist', p('The link is old or wrong. Factory shows every order there is.'), group('actions', back(true)));
    const retry = node('button', 'Try again', 'btn primary'); retry.type = 'button'; retry.addEventListener('click', render);
    return card('Factory could not load this page', p('Factory did not answer in time. Try again.'), group('actions', retry, ...(atHome ? [] : [back(false)])));
  }
  // render() is a deliberate visit (a link, Back, Try again): the loading frame, the motion, focus on the heading.
  // render(true) is a background update: the page stays as it is while it reads, then changes in place (ORCH-2046).
  async function render(quiet) {
    quiet = quiet === true;
    const serial = ++request;
    controller?.abort(); controller = new AbortController();
    const signal = controller.signal;
    const controllerForRequest = controller;
    const timeout = setTimeout(() => controllerForRequest.abort(), 15000);
    following = quiet;
    if (!quiet) {
      view.setAttribute('aria-busy', 'true'); notices.replaceChildren(); said.textContent = '';
      const skeletons = names => names.map(c => { const el = node('div', null, 'skeleton ' + c); el.setAttribute('aria-hidden','true'); return el; });
      if (location.hash === '' || location.hash === '#/' || location.hash === '#content') {
        // the page frame and the idea box at once; the order list follows (skeleton) when it has been read
        view.replaceChildren(heading('Factory', 'Loading your runs…', ...settingsButton()), theIdea(), group('f-loading', ...skeletons(['title', 'thumb'])));
      } else view.replaceChildren(group('f-loading', node('p', 'Loading…'), ...skeletons(['title','thumb','thumb'])));
    }
    try {
      // Always begin with home, including deep links, to get watcher/stale status.
      const homeData = await read('/api/home', signal);
      if (serial !== request) return;
      const seen = JSON.stringify({...homeData, generated_at: null});
      // a visit shows the notices at once; an update shows them with the page, when it really draws
      let noticeData = [homeData];
      const showNoticesNow = (...d) => { noticeData = d; if (!quiet) showNotices(...d); };
      if (!quiet) lastHome = seen;
      showNoticesNow(homeData);
      const hash = location.hash || '#/';
      let draw;
      if (hash === '#/' || hash === '#content') draw = () => home(homeData);
      else if (hash === '#/autopilot') {
        const data = await read('/api/autopilot', signal);
        if (serial !== request) return;
        showNoticesNow(homeData, data); draw = () => autopilot(data);
      } else {
        const match = /^#\/order\/(t_[a-z0-9]{6,16})(?:\/(proposal)|\/(stop)\/([1-9][0-9]*)|\/(draft)(?:\/([1-9][0-9]*))?)?$/.exec(hash);
        if (!match || !validId(match[1]) || (match[4] && !validVersion(match[4])) || (match[6] && !validVersion(match[6]))) throw Object.assign(new Error('Unknown route'), {gone: true});
        const order = await read('/api/order/' + match[1], signal).catch(error => { error.order = true; throw error; });
        if (serial !== request) return;
        if (order.id !== match[1]) throw new Error('Order reference mismatch');
        showNoticesNow(homeData, order);
        if (match[2]) draw = () => proposal(order);
        else if (match[3] === 'stop') {
          const reach = await read('/api/reach', signal).catch(() => []);  // empty when the relay is off: no button then
          if (serial !== request) return;
          draw = () => stopPage(order, match[4], array(reach));
        }
        else if (match[5] === 'draft') {
          // without a version the newest one opens, and it moves on by itself when your helper files a newer one
          const newest = array(order.drafts).reduce((n, x) => validVersion(x.v) ? Math.max(n, Number(x.v)) : n, 0);
          const version = match[6] || String(newest || 1);
          const draft = await read('/api/order/' + match[1] + '/draft/' + version, signal);
          if (serial !== request) return;
          showNoticesNow(homeData, order, draft);
          // an empty draft says so in words, never an empty box (bug hunt 17 Nov)
          const body = typeof draft.text === 'string' && draft.text.trim() ? group('card f-draft', draftText(draft.text)) : card('This draft is empty', meta('Nothing has been written in this version yet.'));
          draw = () => view.append(toOrder(heading(order.title, 'Draft · version ' + version, orderLink(order)), order), draftTabs(order, version), ...questionCards(order), body, ...(draft.truncated ? [meta('This draft is too long to show in full here. The end is cut off.')] : []), ...(draftWaiting(order) ? [draftActions(order)] : order.phase === 'draft' ? draftState(order) : []));
        } else {
          // ORCH-5055: while there is no draft from your helper yet, the page shows your own words (version 1)
          const own = order.phase === 'draft' && order.agent_draft !== true && array(order.drafts).some(d => Number(d.v) === 1)
            ? await read('/api/order/' + match[1] + '/draft/1', signal).catch(() => null) : null;
          if (serial !== request) return;
          draw = () => orderPage(order, own);
        }
      }
      if (serial !== request) return;
      const before = titles;
      titles = new Map(array(homeData.orders).filter(o => validId(o?.id)).map(o => [o.id, o.title]));
      if (!quiet) {
        refreshFailed = false;
        view.replaceChildren(); draw(); view.classList.add('page-enter');
        if (serial > 1) view.querySelector('h1')?.focus({preventScroll:true});
        return;
      }
      // an update waits while you type, write or have a dialog open (you may have started while it read): next tick
      if (busy()) { titles = before; return; }
      const place = placeNow();
      refreshFailed = false;
      lastHome = seen; showNotices(...noticeData);
      view.replaceChildren(); draw();  // no loading frame, no entry motion, no focus on the heading
      putBack(place, before);
    } catch (error) {
      if (serial !== request) return;
      if (quiet) { keepWhileUpdating(); return; }
      if (error.status === 403) {  // opened by its own address, not through the dashboard (ORCH-4975)
        view.replaceChildren(card('Sign in to see Factory', p('Open Factory from the orch dashboard with your sign-in link.')));
        return;
      }
      const box = failed(error); box.setAttribute('role','alert');
      view.replaceChildren(box);
    } finally {
      clearTimeout(timeout);
      if (serial === request) { view.setAttribute('aria-busy','false'); following = false; }
    }
  }
  document.querySelector('.skip-link').addEventListener('click', event => {
    event.preventDefault(); document.getElementById('content').focus();
  });
  window.addEventListener('hashchange', render);
  // An open page follows the workspace: every 15 s (only while visible) home is read again, and the page is drawn anew
  // only when something changed and you are not in the middle of something (typing, a box with text, a request waiting).
  let lastHome = null;
  const busy = () => asked.size > 0 || ['TEXTAREA', 'INPUT'].includes(document.activeElement?.tagName)
    || [...view.querySelectorAll('textarea')].some(t => t.value.trim()) || !!document.querySelector('dialog[open]');
  async function follow() {
    if (document.visibilityState !== 'visible' || busy() || following || view.getAttribute('aria-busy') === 'true') return;
    const serial = request;
    try {
      const data = await read('/api/home');
      if (serial !== request) return;
      // a link or button with focus never holds an update back: the update keeps you on it (ORCH-2046)
      if (lastHome !== null && (refreshFailed || JSON.stringify({...data, generated_at: null}) !== lastHome) && !busy() && !following && view.getAttribute('aria-busy') !== 'true') render(true);
    } catch (_) { if (serial === request && lastHome !== null) keepWhileUpdating(); }
  }
  setInterval(follow, 15000);
  render();
})();
