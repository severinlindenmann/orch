/* Insights check-up card: last check-up, Run a check-up, the Monday switch and the proposals.
   Agent text (titles, plain, files) is data: always inserted as text nodes. A click goes through the page's one
   act() (settings.js, window.insightsAct); a check-up click is one plain action (no proof). */
'use strict';
(() => {
  const prefix = document.documentElement.dataset.prefix || '';
  const byId = id => document.getElementById(id);
  const STATE = {
    proposed: ['Not tested', ''], tested: ['Tested', 'working'], accepted: ['Accepted', 'done'],
    rolled_back: ['Undone', 'paused'], stale: ['Out of date', 'attn'], sent_to_admin: ['Sent to your admin', ''],
  };
  let view = null, busy = false, timer = 0;
  const note = byId('checkup-note');  // lives inside #checkup; render() keeps it after the card

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text !== undefined && text !== null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  function when(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleString(undefined, {weekday: 'short', hour: '2-digit', minute: '2-digit', hour12: false});
  }
  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

  function say(text) { note.textContent = text || ''; note.hidden = !text; }
  function fail(error) {
    say(error.message);
    if (window.UI && UI.toast) UI.toast(error.message, undefined, 'error');
  }

  async function read(path) {
    const response = await fetch(`${prefix}${path}`, {signal: AbortSignal.timeout(20000)});
    if (!response.ok) throw new Error('That could not be read.');
    return response.json();
  }

  // One click: `run` does the act() call; the card is read again afterwards whatever happened.
  async function click(label, run, done) {
    if (busy) return;
    busy = true;
    say(label);
    render();
    try {
      const result = await run();
      say('');
      if (done) done(result);
    } catch (error) { fail(error); }
    busy = false;
    await load();
  }

  const act = (op, args) => window.insightsAct(op, args);
  const ticketHref = ticket => (prefix ? `/#ticket/${encodeURIComponent(ticket)}` : null);

  function ticketLink(ticket) {
    const href = ticket && ticketHref(ticket);
    if (!href) return null;
    const link = node('a', 'See the ticket', 'btn ghost sm');
    link.href = href;
    link.target = '_top';
    return link;
  }

  // `answered`: true = the helper said it is done, false = it ended without that, null = not known
  const stopped = () => !view.running && !!view.last && view.last.answered === false;

  function emptyLine() {
    if (view.running) return 'The helper is looking for things to improve. What it finds shows up here.';
    if (stopped()) return 'The last health check stopped before it was finished, so there is no result. Run it again.';
    if (view.last && view.last.answered) return 'Nothing to propose right now.';
    return 'Run a health check to look for things to improve.';
  }

  function lastLine() {
    const last = view.last;
    if (view.running) return 'A health check is running';  // no result before there is one (ORCH-5050)
    if (!last) return 'No health check yet';
    // ORCH-1687: the runs and tickets the check read are an old count beside the tiles' current ones ("helpers worked
    // 4 times" above "Times helpers worked 5"); the line says only what the check found
    const bits = [];
    if (stopped()) bits.push('stopped before it was finished');
    if (last.found !== null) bits.push(plural(last.found, 'proposal'));
    // ORCH-1694: only Run a health check writes this time (a weekly run does not), so beside a weekly switch that is
    // off it reads as that switch's run; say whose run it was
    return [`Last health check (run by hand): ${when(last.at)}`, ...bits].join(' · ');
  }

  function weeklySwitch() {
    const row = node('label', undefined, 'row check-row');
    const box = node('input', undefined, 'switch');
    box.type = 'checkbox';
    box.setAttribute('role', 'switch');
    box.checked = view.weekly === 'on';
    box.disabled = view.weekly === 'unavailable' || busy;
    box.addEventListener('change', () => click('Saving…', () => act('checkup.weekly', {value: box.checked ? 'on' : 'off'})));
    row.append(box, node('span', 'Every Monday 07:00'));
    if (view.weekly !== 'unavailable') return row;
    row.append(node('span', 'Needs the Automation add-on', 'meta'));
    if (!prefix) return row;  // only the dashboard has the add-ons page
    const both = node('div', undefined, 'row'), link = node('a', 'See add-ons', 'btn ghost sm');
    link.href = '/#addons';
    link.target = '_top';
    both.append(row, link);  // beside the label, not in it: a click on it is no click on the switch
    return both;
  }

  function head() {
    const section = node('div', undefined, 'card-h card-h-split');
    const title = node('div', undefined, 'grow');
    title.append(node('h2', 'Health check'), node('p', lastLine(), 'meta'));
    const run = node('button', view.running ? 'Checking…' : stopped() ? 'Run it again' : 'Run a health check', 'btn');  // starts a paid helper: not the page's main action (ORCH-1694)
    run.type = 'button';
    run.disabled = busy || view.running;
    run.addEventListener('click', () => click('Starting…', () => act('checkup.start', {}), result => {
      if (result.result === 'busy') say('A health check is already running.');
    }));
    section.append(title, weeklySwitch());
    const link = view.running || stopped() ? ticketLink(view.last && view.last.ticket) : null;
    if (link) section.append(link);
    section.append(run);
    return section;
  }

  function chips(proposal) {
    const box = node('span', undefined, 'row');
    if (proposal.likely) box.append(node('span', 'likely', 'chip outline'));
    if (proposal.status === 'proposed' && !canTest(proposal)) return box;  // nothing to test: no state to show
    const tests = proposal.tests;
    if (proposal.status === 'proposed' && (tests.state === 'failed' || tests.state === 'error')) {
      box.append(node('span', 'Did not pass', 'badge failed'));
    } else {
      const [text, kind] = STATE[proposal.status] || STATE.proposed;
      box.append(node('span', text, `badge ${kind}`.trim()));
    }
    return box;
  }

  function canTest(proposal) {
    const ask = proposal.target.source === 'admin' || proposal.kind === 'key.ask_admin';
    return !ask && proposal.kind !== 'note' && proposal.kind !== 'connection.fix';
  }

  function mainButton(proposal) {
    if (!canTest(proposal)) return null;
    const make = (text, cls, fn) => {
      const button = node('button', text, `btn ${cls}`);
      button.type = 'button';
      button.disabled = busy;
      button.addEventListener('click', fn);
      return button;
    };
    const id = proposal.id;
    if (proposal.status === 'proposed') {
      const again = proposal.tests.state === 'failed' || proposal.tests.state === 'error';
      return make(again ? 'Test again' : 'Test it', 'outline', () =>
        click('Trying it safely…', () => act('checkup.test', {id}), () => UI.toast && UI.toast('Tested')));
    }
    if (proposal.status === 'tested') return make('Accept', 'primary', () => openAccept(proposal));
    if (proposal.status === 'accepted') {
      return make('Undo', 'outline', () =>
        click('Undoing…', () => act('checkup.rollback', {id}), () => UI.toast && UI.toast('Undone')));
    }
    return null;
  }

  function dismissButton(proposal) {
    if (proposal.status !== 'proposed' && proposal.status !== 'tested') return null;
    const button = node('button', 'Dismiss', 'btn ghost sm');
    button.type = 'button';
    button.disabled = busy;
    button.addEventListener('click', () => click('Dismissing…', () => act('checkup.reject', {id: proposal.id})));
    return button;
  }

  function proposal(proposal) {
    const row = node('div', undefined, 'card-row row-split');
    row.dataset.state = proposal.status;
    const text = node('div', undefined, 'grow');
    text.append(node('h3', proposal.title));
    if (proposal.target.source === 'admin' || proposal.kind === 'key.ask_admin') {
      text.append(node('p', 'Ask your admin', 'meta'));
    } else if (proposal.status === 'stale') {
      text.append(node('p', 'The skill changed since this was proposed. Run a new health check.', 'meta'));
    }
    row.append(text, chips(proposal));
    const dismiss = dismissButton(proposal), main = mainButton(proposal);
    if (dismiss) row.append(dismiss);
    if (main) row.append(main);
    return row;
  }

  function diffBlock(file) {
    const box = node('div', undefined, 'stack');
    box.append(node('p', file.path, 'meta'));
    if (file.before_text !== null) box.append(node('pre', file.before_text, 'code-block dim'));
    box.append(node('pre', file.after === null ? '(file removed)' : file.after, 'code-block after'));
    return box;
  }

  async function openAccept(proposal) {
    if (busy) return;
    let shown;
    try { shown = await read(`/api/checkup/${encodeURIComponent(proposal.id)}`); } catch (error) { return fail(error); }
    const content = node('div', undefined, 'stack checkup-sheet');
    content.append(node('p', shown.plain));
    if (shown.diff.length) {
      const fold = node('details', undefined, 'disclosure');
      fold.append(node('summary', 'Show the change'));
      for (const file of shown.diff) fold.append(diffBlock(file));
      content.append(fold);
    }
    const buttons = node('div', undefined, 'row actions-end');
    const cancel = node('button', 'Cancel', 'btn ghost');
    const accept = node('button', 'Accept', 'btn primary');
    cancel.type = accept.type = 'button';
    buttons.append(cancel, accept);
    content.append(buttons);
    const sheet = UI.sheet(proposal.title, content);
    cancel.addEventListener('click', () => sheet.close());
    accept.addEventListener('click', () => {
      sheet.close();
      click('Accepting…', () => act('checkup.accept', {id: proposal.id}), () => UI.toast && UI.toast('Accepted. You can undo it.'));
    });
  }

  function render() {
    const host = byId('checkup');
    if (!view || !view.available) { host.hidden = true; return; }
    host.hidden = false;
    const card = node('div', undefined, 'card');
    card.append(head());
    if (view.proposals.length) {
      for (const proposal of view.proposals) card.append(proposal(proposal));
    } else {
      card.append(node('p', emptyLine(), 'muted pad'));
    }
    host.replaceChildren(card, note);
  }

  async function load() {
    clearTimeout(timer);
    try { view = await read('/api/checkup'); } catch { view = {available: false}; }
    render();
    if (view.available && view.running) timer = setTimeout(load, 5000);
  }

  load();
})();
