// The Health check card on the Skills tab (ORCH-4795; it was on the Insights page): a helper reads the last 30 days
// and proposes fixes; the person tests, accepts, undoes or dismisses each one. Read from GET api/health, on its own, so
// the list never waits for it. Every click is one of Skills' own acts (`health-…`), run by the dashboard as the person.
// A helper wrote the titles, words and files: always text nodes. window.SkillsHealth({ask, say, h, P, embedded, onUsage})
// gives {node, load}; onUsage(on) says whether the page with the counts is on here.
'use strict';
window.SkillsHealth = ({ask, say, h, P, embedded, onUsage, looksOnly = () => false}) => {
  const STATE = {
    proposed: ['Not tested', ''], tested: ['Tested', ' working'], accepted: ['Accepted', ' done'],
    rolled_back: ['Undone', ' paused'], stale: ['Out of date', ' attn'], sent_to_admin: ['Sent to your admin', ''],
  };
  const SLOW = 65000;  // a start and a test take a while; the dashboard itself gives an act 60 s
  const LOOK_AGAIN = 5000;
  const node = h('section', {className: 'card', id: 'health', 'aria-labelledby': 'health-h', hidden: true});
  let view = null, busy = '', timer = 0;
  let held = null;  // the button the keyboard was on when the card was drawn again: {key, row, nth}

  const when = iso => {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(undefined, {weekday: 'short', hour: '2-digit', minute: '2-digit', hour12: false});
  };
  // `answered` (ORCH-5050): true = the helper said it is done, false = it ended without that, null = not known
  const stopped = () => !view.running && !!view.last && view.last.answered === false;
  function emptyLine() {
    if (view.running) return 'The helper is looking for things to improve. What it finds shows up here.';
    if (stopped()) return 'There is no result yet. Run it again to look for things to improve.';
    if (view.last && view.last.answered) return 'Nothing to propose right now.';
    return view.last ? 'Run a health check to look for things to improve.' : '';
  }
  function lastLine() {
    if (view.running) return 'A health check is running.';  // no result before there is one
    const what = 'A helper reads the last 30 days and proposes fixes.', at = view.last ? when(view.last.at) : '';
    if (stopped()) return what + ' The last run' + (at ? ' (' + at + ')' : '') + ' stopped before it was finished.';
    // only a run a person started writes this time, so beside a Monday switch that is on it says whose run it was
    return at ? what + ' Last run ' + (view.weekly === 'on' ? 'by hand ' : '') + at + '.' : what;
  }

  // One click: the act runs, then the card is read again whatever happened.
  async function click(label, verb, target, done) {
    if (busy) return;
    if (!embedded) return say('Open Skills from the dashboard to change it.', 'error');
    busy = label;
    draw();
    const r = await ask(verb, target, SLOW);
    busy = '';
    if (!r.ok) say(r.error || 'That did not work. Nothing was changed.', 'error');
    else if (r.answer?.changed === false) say('A health check is already running.');
    else if (done) say(done);
    await load(true);
  }
  const button = (text, cls, onclick, key) => h('button', {type: 'button', 'data-hold': key, 'data-owner-act': '', className: 'btn ' + cls, disabled: !!busy, text, onclick});

  function weekly() {
    const off = view.weekly === 'unavailable';
    const box = h('input', {className: 'switch', type: 'checkbox', role: 'switch', 'aria-label': 'Every Monday 07:00', 'data-hold': 'weekly', disabled: off || !!busy || looksOnly()});
    box.checked = view.weekly === 'on';
    box.addEventListener('change', () => click('Saving…', 'health-weekly', box.checked ? 'on' : 'off', box.checked ? 'It runs every Monday at 07:00.' : 'It no longer runs by itself.'));
    const row = h('label', {className: 'row check-row'}, box, h('span', {text: 'Every Monday 07:00'}), off ? h('span', {className: 'meta', text: 'Needs Automation'}) : null);
    if (!off || !embedded) return row;  // only the dashboard has the add-ons page
    return h('div', {className: 'row'}, row, h('a', {className: 'btn ghost sm', href: '/#addons', target: '_top', text: 'See add-ons'}));
  }
  function head() {
    const ticket = (view.running || stopped()) && view.last ? view.last.ticket : '';
    return h('div', {className: 'card-h card-h-split'},
      h('div', {className: 'grow'}, h('h2', {id: 'health-h', text: 'Health check'}), h('p', {className: 'meta', role: 'status', text: busy || lastLine()})),
      weekly(),
      ticket && embedded ? h('a', {className: 'btn ghost sm', href: '/#ticket/' + encodeURIComponent(ticket), target: '_top', text: 'See the ticket'}) : null,
      h('button', {type: 'button', className: 'btn outline', 'data-owner-act': '', 'data-hold': 'start', disabled: !!busy || view.running, text: view.running ? 'Checking…' : stopped() ? 'Run it again' : 'Run a health check',
        onclick: () => click('Starting…', 'health-start', 'health', 'A health check starts. It takes about 10 minutes.')}));
  }

  const askAdmin = p => p.target.source === 'admin' || p.kind === 'key.ask_admin';
  const canTest = p => !askAdmin(p) && p.kind !== 'note' && p.kind !== 'connection.fix';
  const didNotPass = p => p.tests.state === 'failed' || p.tests.state === 'error';
  function badge(p) {
    if (p.status === 'proposed' && !canTest(p)) return null;  // nothing to test: no state to show
    if (p.status === 'proposed' && didNotPass(p)) return h('span', {className: 'badge failed', text: 'Did not pass'});
    const [text, cls] = STATE[p.status] || STATE.proposed;
    return h('span', {className: 'badge' + cls, text});
  }
  function mainButton(p) {
    if (!canTest(p)) return null;
    if (p.status === 'proposed') return button(didNotPass(p) ? 'Test again' : 'Test it', 'outline sm', () => click('Trying it in a copy…', 'health-test', p.id), 'main');
    if (p.status === 'tested') return button('Accept', 'outline sm', () => openAccept(p), 'main');
    if (p.status === 'accepted') return button('Undo', 'outline sm', () => click('Undoing…', 'health-undo', p.id, 'Undone.'), 'main');
    return null;
  }
  // ORCH-6599: a fix that did not pass says what it would change and why the test failed; the other rows stay short
  const lower = t => /^[A-Z][a-z]* /.test(t) ? t[0].toLowerCase() + t.slice(1) : t;
  function whatItAdds(p) {
    const line = String(p.plain || '').split('\n')[0].trim();
    const cut = line.length > 160 ? line.slice(0, 160).replace(/\s+\S*$/, '') + '…' : line;
    return cut ? h('p', {className: 'meta', text: cut}) : null;
  }
  function whyNot(p) {
    const why = p.tests.why ? lower(p.tests.why) : 'no reason was given. Test it again.';
    return h('p', {className: 'run-reason', text: (p.tests.state === 'error' ? 'The test could not run: ' : 'The test failed: ') + why});
  }
  function row(p) {
    const missed = p.status === 'proposed' && canTest(p) && didNotPass(p);
    const more = askAdmin(p) ? 'Ask your admin' : p.status === 'stale' ? 'The skill changed since this was proposed. Run a new health check.' : p.likely ? 'The cause is a guess' : '';
    return h('div', {className: 'card-row row-split', 'data-state': p.status, 'data-proposal': p.id},
      h('div', {className: 'grow'}, h('h3', {text: p.title}), more ? h('p', {className: 'meta', text: more}) : null,
        missed ? whatItAdds(p) : null, missed ? whyNot(p) : null),
      badge(p),
      p.status === 'proposed' || p.status === 'tested' ? button('Dismiss', 'ghost sm', () => click('Dismissing…', 'health-dismiss', p.id, 'Dismissed.'), 'dismiss') : null,
      mainButton(p));
  }

  const change = f => h('div', {className: 'stack'}, h('p', {className: 'meta', text: f.path}),
    f.before_text === null ? null : h('pre', {className: 'code-block dim', text: f.before_text}),
    h('pre', {className: 'code-block after', text: f.after === null ? '(file removed)' : f.after}));
  // Accept shows what will happen first: the helper's words, and the change behind one small click.
  async function openAccept(p) {
    if (busy) return;
    const from = {key: 'main', row: p.id, nth: view.proposals.indexOf(p)};
    let shown;
    try {
      const r = await fetch(P + '/api/health/' + encodeURIComponent(p.id), {cache: 'no-store'});
      if (!r.ok) throw new Error();
      shown = await r.json();
    } catch (_) { return say('This proposal could not be read. Reload the page and try again.', 'error'); }
    const cancel = h('button', {type: 'button', className: 'btn ghost', text: 'Cancel', onclick: () => sheet.close()});
    const yes = h('button', {type: 'button', className: 'btn primary', text: 'Accept', onclick: () => { sheet.close(); held = from; click('Accepting…', 'health-accept', p.id, 'Accepted. You can undo it.'); }});
    const sheet = window.UI.sheet(p.title, h('div', {className: 'stack'}, h('p', {text: shown.plain}),
      shown.diff.length ? h('details', {className: 'disclosure'}, h('summary', {text: 'Show the change'}), shown.diff.map(change)) : null,
      h('div', {className: 'row actions-end'}, cancel, yes)));
  }

  // ORCH-6733: every click draws the card again (twice: all off while it runs, then the answer) and the keyboard was on
  // nothing. It goes back to the same button, else to the next one of that proposal, else to the row that took its place.
  function hold() {
    const at = document.activeElement;
    if (!at || !node.contains(at)) return;
    const row = at.closest('[data-proposal]');
    held = {key: at.dataset.hold, row: row?.dataset.proposal, nth: row ? [...node.querySelectorAll('[data-proposal]')].indexOf(row) : -1};
  }
  function giveBack() {
    if (!held) return;
    if (busy) return;  // all off until the answer is here
    const at = document.activeElement;
    if (at && at !== document.body && !node.contains(at)) { held = null; return; }  // the person went on
    const rows = [...node.querySelectorAll('[data-proposal]')], same = rows.find(r => r.dataset.proposal === held.row);
    const row = same || (held.nth < 0 ? null : rows[Math.min(held.nth, rows.length - 1)]);
    const own = held.row && !same ? null : (same || node).querySelector('[data-hold="' + held.key + '"]');
    // the same button is where it was: the look every 5 seconds never moves the page
    if (own && !own.disabled) own.focus({preventScroll: true});
    else window.UI?.handBack?.(...(row ? [...row.querySelectorAll('button')].reverse() : []), node.querySelector('[data-hold=start]'), ...node.querySelectorAll('a,button'));
    held = null;
  }
  function draw() {
    node.hidden = !(view && view.available);
    if (node.hidden) return;
    const rows = view.proposals.map(row), empty = emptyLine();
    hold();
    node.replaceChildren(head(), ...(rows.length ? rows : empty ? [h('p', {className: 'muted pad', text: empty})] : []));
    giveBack();
  }
  async function load(fresh) {
    clearTimeout(timer);
    try {
      const r = await fetch(P + '/api/health' + (fresh ? '?fresh=1' : ''), {cache: 'no-store'});
      if (!r.ok) throw new Error();
      view = await r.json();
    } catch (_) { view = null; }  // the list below still works; the next open tries again
    draw();
    onUsage(!!(view && view.usage));
    if (view && view.available && view.running) timer = setTimeout(load, LOOK_AGAIN, true);
  }
  return {node, load, again: () => { if (view) draw(); }};
};
