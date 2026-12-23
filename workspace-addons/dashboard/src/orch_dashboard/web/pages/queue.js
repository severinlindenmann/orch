'use strict';
// The Queue tab of the Tickets page (#tickets?shelf=queue, ORCH-4520; owner approved draft B3 on ORCH-4507, words q1-q3):
// one sentence on top (how many work, how many wait, the next start and about when), the start settings as one bar
// (Start tickets by themselves, Helpers at once; More settings: Never more than, Use of the weekly budget, Prepare new
// tickets right away, the week's budget, How orch picks the next ticket), then Needs you, Working now and Next in line,
// each running or waiting ticket with the chain of tickets that start after it as a tree (when in Review / when Done,
// starts in about), At a set time, and Won't start by itself folded.
// Data: /api/queue (queueview.py: one schedule that keeps to the helper limits; no time where nobody knows one).
// Clicks: the existing ops (setting.set, live.set, prepare.set, run.start, run.stop, ticket.edit, ticket.patch) and
// ticket.wait. Every change needs the signed-in person (the server refuses a helper or a shared copy).
// Kit: .queue-*, .chain*, .num-step (widgets.css, gallery "Queue tab").
const qUi = {data:null, at:0, loading:false, failed:false, again:false, sig:'', chain:'', wont:false};
const qArr = v => Array.isArray(v) ? v : [];
const qPlural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
const qDur = m => m < 60 ? m + ' min' : Math.floor(m / 60) + ' h' + (m % 60 ? ' ' + (m % 60) + ' min' : '');
const qName = x => String(x?.title || x?.key || x?.id || '');
const qQuote = x => '“' + qName(x) + '”';
// the number on the Queue tab: the tickets in line, as the sentence on top says (null before the first read)
function queueInLine() { return qUi.data ? qArr(qUi.data.line).length : null; }

// ---- reading
async function queueLoad(force = false) {
  if (snapshot) return;
  if (qUi.loading) { if (force) qUi.again = true; return; }
  if (!force && (qUi.data || qUi.failed)) return;
  qUi.loading = true;
  try {
    const res = await fetch('/api/queue', {cache:'no-store'});
    if (!res.ok) throw new Error(String(res.status));
    qUi.data = await res.json(); qUi.failed = false;
  } catch (_) { qUi.failed = true; }
  finally { qUi.at = Date.now(); qUi.loading = false; if (qUi.again) { qUi.again = false; queueLoad(true); } }
  if (route().kind === 'tickets' && ticketShelf === 'queue') render();
}
// The live state moved on (a helper started or finished, a ticket changed): read the queue again, and at least every
// 20 s while it is open (the estimates move with the clock).
function queueFollow() {
  const runs = qArr(state.runs).map(r => [r?.ticket, r?.state, r?.live?.state].join(':')).join('|');
  const sig = runs + '#' + tickets().map(t => [t.id, t.status, t.revision].join(':')).join('|');
  const was = qUi.sig;
  qUi.sig = sig;
  if ((was && was !== sig) || Date.now() - qUi.at > 20000) queueLoad(true);
}

// ---- the sentence on top
function queueSay(d) {
  const run = qArr(d.running).length, line = qArr(d.line).length, next = d.next && queueFind(d, d.next.id);
  const lead = h('strong', {}, qPlural(run, 'helper is', 'helpers are') + ' working, ' + qPlural(line, 'ticket is', 'tickets are') + ' in line.');
  return h('p', {className:'queue-say', role:'status', 'data-key':'queue-say'}, lead,
    next ? fragment(' Next to start: ', h('a', {href:href(next.id), 'data-key':'queue-say-next'}, qName(next)), ', in about ' + qDur(d.next.at) + '.') : null);
}
const queueFind = (d, id) => [...qArr(d.running), ...qArr(d.line), ...qArr(d.after), ...qArr(d.timed), ...qArr(d.needs), ...qArr(d.wont)].find(x => x.id === id) || null;

// ---- settings: one bar, the rest under More settings
const Q_LIVE = [2, 3, 4, 5, 6, 7, 8, 9, 10, null];  // Never more than: null is no limit
function qStep(id, label, value, words, less, more, lessOff, moreOff) {
  const b = (dir, aria, off, icon) => h('button', {type:'button', className:'btn outline icon sm', 'data-action':'queue-step', 'data-set':id, 'data-dir':dir, 'data-key':'queue-step-' + id + dir, 'aria-label':aria, 'aria-disabled':String(!!off), disabled:snapshot}, iconEl(icon));
  return h('span', {className:'num-step', role:'group', 'aria-label':label}, b('-1', less, lessOff, 'minus'), h('output', {className:'num-step-v', 'data-key':'queue-v-' + id}, words), b('1', more, moreOff, 'plus'));
}
const qSwitch = (id, label, on) => h('button', {type:'button', className:'switch', role:'switch', 'aria-label':label, 'aria-checked':String(!!on), 'data-action':'queue-switch', 'data-set':id, 'data-key':'queue-switch-' + id, disabled:snapshot});
function queueSettings(d) {
  const s = d.settings || {}, t = d.target || {}, b = d.budget;
  const item = (label, ctl) => h('div', {className:'queue-set-item'}, h('span', {className:'queue-set-l'}, label), ctl);
  const row = (label, ctl) => h('div', {className:'queue-pop-row'}, h('strong', {}, label), ctl);
  const auto = s.auto_max || 3, live = s.live_max ?? null, cap = s.budget_cap || 100;
  // the budget start aims lower now: say how many and why, beside the number the person set
  const now = s.dispatcher && Number.isInteger(t.target) && t.target < auto ? h('span', {className:'meta muted', 'data-key':'queue-aim'}, (t.held ? 'none now: ' + t.held : t.target + ' now: ' + (b?.word ? b.word + ' this week' : t.why || ''))) : null;
  const li = Q_LIVE.indexOf(live);
  const resets = b?.resets_at ? window.DashHelpers.stamp(b.resets_at, Date.now()) : '';
  const budget = b && Number.isFinite(Number(b.used)) ? fragment(
    h('p', {className:'meta muted'}, Math.round(b.used) + ' % of this week used' + (resets ? ' · resets ' + resets : '')),
    h('div', {className:'progress queue-budget', role:'progressbar', 'aria-label':'This week’s budget', 'aria-valuemin':'0', 'aria-valuemax':'100', 'aria-valuenow':String(Math.round(b.used))},
      (() => { const bar = h('span'); bar.style.setProperty('--value', Math.max(0, Math.min(100, b.used)) + '%'); return bar; })())) : null;
  return h('section', {className:'card queue-set', 'aria-label':'Settings', 'data-key':'queue-set'},
    h('div', {className:'queue-set-row'},
      item('Start tickets by themselves', qSwitch('dispatcher', 'Start tickets by themselves', s.dispatcher)),
      item('Helpers at once', qStep('auto', 'Helpers at once', auto, String(auto), 'Fewer helpers at once', 'More helpers at once', auto <= 1, auto >= 10)),
      now, h('span', {className:'grow'}),
      h('details', {className:'menu menu-layer queue-more', 'data-key':'queue-more'},
        h('summary', {className:'btn ghost sm', 'data-key':'queue-more-btn'}, 'More settings'),
        h('div', {className:'menu-pop menu-pop-wide queue-pop', role:'dialog', 'aria-label':'More settings'},
          row('Never more than', qStep('live', 'Never more than', live, live == null ? 'No limit' : String(live), 'Lower the helper limit', 'Raise the helper limit', li <= 0, li < 0 || live == null)),
          row('Use of the weekly budget', qStep('cap', 'Use of the weekly budget', cap, 'up to ' + cap + ' %', 'Use less of the weekly budget', 'Use more of the weekly budget', cap <= 50, cap >= 100)),
          row('Prepare new tickets right away', qSwitch('prepare', 'Prepare new tickets right away', s.prepare_on_save)),
          h('div', {className:'queue-pop-foot'}, budget,
            h('button', {type:'button', className:'btn ghost sm', 'data-action':'queue-how', 'data-key':'queue-how'}, 'How orch picks the next ticket'))))));
}

// ---- rows
// a ticket this workspace cannot open (gone, or in another workspace) has a name but no link
const qLink = x => x.nolink ? h('span', {className:'queue-t', title:qName(x)}, qName(x)) : h('a', {className:'queue-t', href:href(x.id), 'data-key':'queue-open-' + x.id, title:qName(x)}, qName(x));
function qRow(x, o = {}) {
  return h('div', {className:'queue-row', 'data-key':'queue-row-' + x.id},
    o.n ? h('span', {className:'queue-n', 'aria-label':'Place ' + o.n + ' in line'}, String(o.n)) : null,
    h('div', {className:'queue-main'}, qLink(x), h('span', {className:'queue-st' + (o.warn ? ' is-warn' : '')}, o.st || '')),
    o.end || null);
}
const qItem = (act, x, label, arg) => h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-action':'queue-act', 'data-act':act, 'data-ticket':x.id, 'data-arg':arg ?? null, disabled:snapshot}, label);
const qRadio = (x, p, label) => h('button', {type:'button', className:'menu-item', role:'menuitemradio', 'aria-checked':String(x.priority === p), 'data-action':'queue-act', 'data-act':'prio', 'data-ticket':x.id, 'data-arg':p, disabled:snapshot}, label, h('span', {className:'grow'}), x.priority === p ? iconEl('check') : null);
function qMenu(x, kind, d) {
  const items = [];
  if (kind === 'line') {
    items.push(d.full ? qItem('first', x, 'Put first in line') : qItem('start', x, 'Start now'));
    items.push(h('p', {className:'eyebrow queue-sep'}, 'Priority'), qRadio(x, 'high', 'High'), qRadio(x, 'normal', 'Normal'), qRadio(x, 'low', 'Low'));
    items.push(h('button', {type:'button', className:'menu-item queue-sep', 'data-action':'queue-wait', 'data-ticket':x.id, disabled:snapshot}, 'Change what it waits for'));
  } else if (kind === 'after') {
    items.push(qItem('nowait-start', x, 'Start without waiting'),
      h('button', {type:'button', className:'menu-item', 'data-action':'queue-wait', 'data-ticket':x.id, disabled:snapshot}, 'Change what it waits for'),
      qItem('nowait', x, 'Don’t wait'));
  } else if (kind === 'timed') items.push(qItem('nowait-start', x, 'Start now'));
  items.push(qItem('off', x, 'Don’t start by itself', kind));
  return h('details', {className:'menu menu-layer queue-menu', 'data-key':'queue-menu-' + x.id},
    h('summary', {className:'btn ghost icon sm', 'aria-label':'More for ' + qName(x), 'data-key':'queue-menu-btn-' + x.id}, iconEl('more')),
    h('div', {className:'menu-pop', role:'menu'}, items));
}
const qOn = a => a.on || a.on_key;
const qKids = (d, id) => qArr(d.after).filter(a => qOn(a) === id);
const qBelow = (d, id, seen = new Set()) => qKids(d, id).reduce((all, a) => { if (seen.has(a.id)) return all; seen.add(a.id); return all.concat(a.id, qBelow(d, a.id, seen)); }, []);
// The ticket a waiting one follows when it has no row on this page (in Backlog or Review, waits itself): its name comes
// with the waiting row, never its id (ORCH-4959)
const qFollowed = a => ({id:qOn(a), title:a.on_title || 'Another ticket', nolink:!a.on});
function qTree(d, id, depth = 0) {
  const kids = qKids(d, id);
  if (!kids.length || depth > 20) return null;
  return h('ul', {className:'chain-tree', 'aria-label':'Starts after ' + qName(queueFind(d, id) || qFollowed(kids[0]))},
    kids.map(a => h('li', {'data-key':'queue-li-' + a.id},
      h('div', {className:'chain-row'},
        h('div', {className:'chain-main'}, qLink(a),
          h('span', {className:'chain-sub'}, h('span', {className:'chip outline'}, a.event === 'done' ? 'when Done' : 'when in Review'),
            a.at != null ? h('span', {className:'queue-st'}, 'starts in about ' + qDur(a.at)) : null)),
        qMenu(a, 'after', d)),
      qTree(d, a.id, depth + 1))));
}
function qChain(d, x, rowNode, num) {
  const kids = qKids(d, x.id).length > 0;
  return h('div', {className:'chain' + (kids ? ' has-kids' : '') + (num ? ' is-num' : '') + (kids && qUi.chain === x.id ? ' is-on' : ''), role:'listitem', 'data-key':'queue-chain-' + x.id,
    'data-chain':x.id}, rowNode, qTree(d, x.id));
}
function qCard(id, title, n, follow, rows, tail, warn) {
  return h('section', {className:'card queue-card', 'aria-labelledby':'queue-h-' + id, 'data-key':'queue-card-' + id},
    h('div', {className:'card-h'}, warn ? (() => { const dot = h('span', {className:'sdot', 'aria-hidden':'true'}); dot.style.setProperty('--c', 'var(--warning)'); return dot; })() : null,
      h('h2', {id:'queue-h-' + id}, title), h('span', {className:'count-n'}, String(n)),
      follow ? h('span', {className:'muted'}, '+ ' + follow + ' that ' + (follow === 1 ? 'follows' : 'follow')) : null),
    h('div', {role:'list'}, rows.length ? rows : h('p', {className:'queue-row muted'}, 'None')), tail || null);
}
const qRunSays = r => r.state === 'quiet' ? 'no progress for ' + (r.quiet_min ?? '?') + ' min' : r.left != null ? 'about ' + qDur(r.left) + ' left' : r.state === 'attention' ? 'waits for your OK' : 'working';
function qLineSays(x, d) {
  if (x.off === 'auto_off') return 'waits while Start tickets by themselves is off';
  if (x.off === 'held') return 'waits: ' + (d.target?.held || 'no new start now');
  return x.at != null ? 'starts in about ' + qDur(x.at) : '';
}
function qTimedSays(x) {
  const when = x.at ? window.DashHelpers.stamp(x.at, Date.now()) : '';
  // a repeat with no plain words says only that it repeats, never the cron line (ORCH-4959)
  if (x.repeat) { const every = window.DashHelpers.cronHuman(x.repeat); return (every && every !== x.repeat.trim() ? every.charAt(0).toLowerCase() + every.slice(1) : 'repeats') + (when ? ' · next ' + when : ''); }
  return when ? 'starts by itself ' + when : '';
}
const Q_WONT = {stopped:['stopped by you', 'resume', 'Resume'], person:['a person holds it', '', 'Open'], run:['its run is not active', '', 'Open'], schedule:['runs on its own schedule', '', 'Open'], other:['', '', 'Open']};

function queueBody(d) {
  const sum = list => list.reduce((n, x) => n + qBelow(d, x.id).length, 0);
  const running = qArr(d.running), line = qArr(d.line), timed = qArr(d.timed);
  // a helper with no progress keeps its chain under Working now; a ticket with a question has it here
  const asking = qArr(d.needs).filter(x => !running.some(r => r.id === x.id));
  const needRow = x => qRow(x, x.why === 'question'
    ? {st:'orch has a question', end:h('a', {className:'btn primary sm', href:href(x.id), 'aria-label':'Answer: ' + qName(x), 'data-key':'queue-answer-' + x.id}, 'Answer')}
    : {st:'no progress for ' + (x.quiet_min ?? '?') + ' min', warn:true, end:h('a', {className:'btn outline sm', href:href(x.id), 'aria-label':'Open ' + qName(x)}, 'Open')});
  const needs = qArr(d.needs).map(x => asking.includes(x) ? qChain(d, x, needRow(x)) : needRow(x));
  const shown = new Set([...running, ...line, ...timed, ...asking].flatMap(x => [x.id, ...qBelow(d, x.id)]));
  const lost = qArr(d.after).filter(a => !shown.has(a.id) && !qArr(d.after).some(b => b.id === a.on && !shown.has(b.id)));
  const heads = [...new Map(lost.map(a => [qOn(a), a])).values()];  // each followed ticket once, all that wait for it under it
  const timedTail = timed.length ? h('div', {className:'queue-group', 'data-key':'queue-timed'}, h('h3', {className:'eyebrow'}, 'At a set time'),
    h('div', {role:'list'}, timed.map(x => qChain(d, x, qRow(x, {st:qTimedSays(x), end:x.repeat ? null : qMenu(x, 'timed', d)}))))) : null;
  const backlog = d.backlog || 0;
  const wontRow = x => { const w = Q_WONT[x.kind] || Q_WONT.other;
    return qRow(x, {st:w[0] || x.why, end:w[1] ? h('button', {type:'button', className:'btn outline sm', 'data-action':'queue-act', 'data-act':w[1], 'data-ticket':x.id, 'aria-label':w[2] + ': ' + qName(x), disabled:snapshot}, w[2]) : h('a', {className:'btn ghost sm', href:href(x.id), 'aria-label':'Open ' + qName(x)}, 'Open')}); };
  // one that others wait for stands with them, not a second time in the fold
  const wont = qArr(d.wont).filter(x => !heads.some(a => qOn(a) === x.id)), wontRows = wont.map(wontRow);
  return h('div', {className:'queue-body', 'data-key':'queue-body'},
    needs.length ? qCard('need', 'Needs you', needs.length, 0, needs, null, true) : null,
    qCard('run', 'Working now', running.length, sum(running), running.map(r => qChain(d, r, qRow(r, {st:qRunSays(r), warn:r.state === 'quiet'})))),
    qCard('next', 'Next in line', line.length, sum(line), line.map(x => qChain(d, x, qRow(x, {n:x.place, st:qLineSays(x, d), end:qMenu(x, 'line', d)}), true)), timedTail),
    lost.length ? qCard('after', 'Waits for a ticket that is not in line', lost.length, 0, heads.map(a => {
      const own = qArr(d.wont).find(x => x.id === a.on), on = own || qFollowed(a);
      return qChain(d, on, own ? wontRow(own) : qRow(on));
    })) : null,
    wont.length || backlog ? h('details', {className:'card queue-wont', 'data-key':'queue-wont', open:qUi.wont ? '' : null},
      h('summary', {'data-key':'queue-wont-sum'}, 'Won’t start by itself (' + (wont.length + backlog) + ')', h('span', {className:'chev', 'aria-hidden':'true'})),
      h('div', {role:'list'}, wontRows),
      backlog ? h('p', {className:'queue-wont-foot meta'}, qPlural(backlog, 'ticket is', 'tickets are') + ' in Backlog: they start when you move them to To do. ',
        h('a', {href:'#tickets?view=backlog', 'data-key':'queue-backlog'}, 'Show Backlog')) : null) : null);
}

function queuePage() {
  if (snapshot) return window.UI.state({kind:'empty', title:'The queue is not in a shared copy', text:'Open the dashboard on the workspace’s computer to see what runs and what starts next.'});
  queueFollow();
  const d = qUi.data;
  if (!d && qUi.failed) return h('div', {className:'card', 'data-key':'queue-error'}, window.UI.state({kind:'error', title:'The queue did not load', text:'Your tickets and helpers are not touched. Load it again.', action:{label:'Load again', onClick:() => { qUi.failed = false; queueLoad(true); render(); }}}));
  if (!d) return h('div', {className:'skeleton-page', 'aria-busy':'true', 'aria-label':'Loading', 'data-key':'queue-loading'},
    h('span', {className:'skeleton line short'}), ...[5, 4].map(n => h('div', {className:'card', 'aria-hidden':'true'}, h('div', {className:'card-h'}, h('span', {className:'skeleton line short'})),
      ...Array.from({length:n}, (_, i) => h('div', {className:'list-row'}, h('span', {className:'skeleton line' + (i % 2 ? ' short' : '')}))))));
  const empty = !(qArr(d.running).length + qArr(d.line).length + qArr(d.after).length + qArr(d.timed).length + qArr(d.needs).length + qArr(d.wont).length + (d.backlog || 0));
  const chains = qArr(d.after).length > 0;
  return h('div', {className:'queue-page', 'data-key':'queue-page'},
    empty ? null : queueSay(d),
    chains ? h('p', {className:'meta muted queue-legend', 'data-key':'queue-legend'}, h('span', {'aria-hidden':'true'}, '↳'), ' starts by itself when the ticket above is in Review or Done') : null,
    queueSettings(d),
    empty ? h('section', {className:'card page-empty', 'data-key':'queue-empty'}, h('h2', {}, 'Nothing is working and nothing is waiting.'),
      h('p', {}, d.settings?.dispatcher ? 'orch starts the next To do ticket by itself.' : 'orch does not start tickets by itself right now. Turn it on, or press Start on a ticket.'),
      h('div', {className:'page-empty-step'}, d.settings?.dispatcher ? h('a', {className:'btn outline', href:'#new'}, 'New ticket')
        : h('button', {type:'button', className:'btn primary', 'data-action':'queue-switch', 'data-set':'dispatcher', 'data-key':'queue-auto-on', disabled:snapshot}, 'Start tickets by themselves')))
      : queueBody(d));
}

// ---- clicks
async function queueDo(op, args, said, undo) {
  const r = await act(op, args);
  if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); queueLoad(true); return null; }
  if (said) window.orch.toast(said, 'ok', undo || undefined);
  queueLoad(true);
  return r;
}
const qRev = id => ticketOf(id)?.revision ?? queueFind(qUi.data || {}, id)?.revision;
const qPatch = (id, data) => actRetry('ticket.patch', () => ({ticket:id, data, if_revision:qRev(id)}), () => !!ticketOf(id));
const qPrio = (id, p) => actRetry('ticket.edit', () => ({ticket:id, priority:p, if_revision:qRev(id)}), () => !!ticketOf(id));
async function queueSet(id, value) {
  const s = qUi.data?.settings || {}, said = {
    dispatcher:v => v ? 'orch now starts tickets by itself, up to ' + qPlural(s.auto_max || 3, 'helper', 'helpers') + ' at once.' : 'orch no longer starts tickets by itself. Helpers at work go on.',
    auto:v => 'orch now starts no more helpers by itself while ' + qPlural(v, 'helper works', 'helpers work') + '.',
    live:v => v == null ? 'No helper limit: as many helpers as needed may work at once.' : 'Never more than ' + qPlural(v, 'helper', 'helpers') + ' at once.',
    cap:v => 'orch now aims to use up to ' + v + ' % of this week’s budget.',
    prepare:v => v ? 'New tickets are prepared right away when you save them.' : 'New tickets stay as you wrote them until you press Start.'}[id];
  const was = {dispatcher:!!s.dispatcher, auto:s.auto_max, live:s.live_max ?? null, cap:s.budget_cap, prepare:!!s.prepare_on_save}[id];
  const send = v => id === 'dispatcher' ? act('setting.set', {key:'workflow.dispatcher', value:v ? 'on' : 'off'})
    : id === 'auto' ? act('setting.set', {key:'workspace.auto_max', value:v})
    : id === 'cap' ? act('setting.set', {key:'workflow.budget_cap_percent', value:v})
    : id === 'live' ? act('live.set', {max:v})
    : act('prepare.set', {on:v});
  if (qUi.data) {  // shown at once; the read after the answer says what holds
    const key = {dispatcher:'dispatcher', auto:'auto_max', live:'live_max', cap:'budget_cap', prepare:'prepare_on_save'}[id];
    qUi.data = {...qUi.data, settings:{...s, [key]:value}}; render();
  }
  const r = await send(value);
  if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); queueLoad(true); return; }
  window.orch.toast(said(value), 'ok', () => { send(was).then(() => queueLoad(true)); });
  queueLoad(true);
}
function queueHow() {
  const {d: sheet} = dialog('How orch picks the next ticket', 'sheet');
  sheet.append(h('div', {className:'queue-sheet'},
    h('p', {}, 'Each helper that gets free takes one ticket, the next To do ticket in this order:'),
    h('ol', {}, h('li', {}, 'A ticket you started yourself'), h('li', {}, 'High priority first, low priority last'), h('li', {}, 'Work that belongs to a run'), h('li', {}, 'The nearest due date'), h('li', {}, 'The oldest ticket')),
    h('p', {className:'muted'}, 'A ticket that waits for another one starts by itself when that ticket is in Review or Done.'),
    h('p', {className:'muted'}, 'It never starts a ticket that waits for your answer, that a person holds, whose helper you stopped, that has its own schedule or that is in Backlog.'),
    h('p', {className:'muted'}, 'How many helpers: Helpers at once, fewer while the week’s budget goes too fast, and never more than the helper limit. Your own Start always goes, up to the helper limit.')));
  window.orch.open(sheet);
}
// Change what it waits for: nothing (it waits in line), or a ticket that runs or waits, and whether that one must be in Review or Done
function queueWait(id) {
  const d = qUi.data || {}, x = queueFind(d, id); if (!x) return;
  const a = qArr(d.after).find(y => y.id === id) || null, no = new Set([id, ...qBelow(d, id)]);
  const can = [...qArr(d.running), ...qArr(d.line), ...qArr(d.after)].filter(y => !no.has(y.id));
  const {d: sheet} = dialog('Change what it waits for', 'sheet');
  const pick = (label, on, attrs) => h('button', {type:'button', className:'menu-item', role:'radio', 'aria-checked':String(!!on), disabled:snapshot, ...attrs}, label, h('span', {className:'grow'}), on ? iconEl('check') : null);
  const body = h('div', {className:'queue-sheet'},
    h('p', {className:'muted'}, qQuote(x) + ' starts by itself after the ticket you pick here.'),
    h('div', {className:'queue-wait', role:'radiogroup', 'aria-label':'Start after'},
      pick('Nothing: it waits in line', !a, {'data-wait-to':''}),
      can.map(c => pick(qName(c), a && a.on === c.id, {'data-wait-to':c.key || c.id}))),
    a ? h('p', {}, h('strong', {}, 'Start when that ticket')) : null,
    a ? h('div', {className:'segmented', role:'group', 'aria-label':'Start when that ticket'},
      [['review', 'is in Review'], ['done', 'is Done']].map(([ev, label]) => h('button', {type:'button', className:'btn', 'aria-pressed':String(a.event === ev), 'data-wait-event':ev, disabled:snapshot}, label))) : null);
  sheet.append(body);
  body.addEventListener('click', async e => {
    const b = e.target.closest('[data-wait-to],[data-wait-event]'); if (!b || b.disabled) return;
    window.orch.close(sheet);
    if (b.dataset.waitEvent) { const ev = b.dataset.waitEvent; if (a.event !== ev) await queueDo('ticket.wait', {ticket:id, on:a.on_key || a.on, event:ev}, qQuote(x) + ' now starts when the other ticket ' + (ev === 'done' ? 'is Done.' : 'is in Review.')); return; }
    const to = b.dataset.waitTo;
    if (!to) { if (a) await queueDo('ticket.wait', {ticket:id, clear:true}, qQuote(x) + ' no longer waits. It is in To do.'); return; }
    const target = can.find(c => (c.key || c.id) === to);
    await queueDo('ticket.wait', {ticket:id, on:to, event:a ? a.event : 'review'}, qQuote(x) + ' now starts after ' + qQuote(target) + '.');
  });
  window.orch.open(sheet);
}
// Sets the waits of a row again (its put_back, queueview.py): straight from Backlog to Waiting, never through To do,
// where it could be started at once. A wait that cannot be set again is said, and nothing after it is tried.
async function queueWaitAgain(id, back) {
  for (const [i, w] of back.entries()) {
    const r = w.until ? await qPatch(id, {status:'waiting', waiting_on:{kind:'time', ...w}}) : await act('ticket.wait', {ticket:id, ...w, ...(i ? {also:true} : {})});
    if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); break; }
  }
  return queueLoad(true);
}
async function queueRowAct(act0, id, arg) {
  const d = qUi.data || {}, x = queueFind(d, id) || {id};
  if (act0 === 'start' || act0 === 'resume') return queueDo('run.start', {ticket:id}, qQuote(x) + ' started.');
  if (act0 === 'first') {
    if (x.source === 'line') { const was = x.priority; const r = await qPrio(id, 'high'); if (r.ok) window.orch.toast(qQuote(x) + ' is first in line: it starts when a helper is free.', 'ok', () => { qPrio(id, was).then(() => queueLoad(true)); }); else window.orch.toast(r.text || 'That did not work.', 'error'); return queueLoad(true); }
    return queueDo('run.start', {ticket:id, priority:'high'}, qQuote(x) + ' is first in line. Every helper is busy: it starts when one is free.');
  }
  if (act0 === 'prio') { const was = x.priority; if (was === arg) return; const r = await qPrio(id, arg);
    if (!r.ok) { window.orch.toast(r.text || 'That did not work.', 'error'); return queueLoad(true); }
    window.orch.toast(qQuote(x) + ' is ' + arg + ' priority now.', 'ok', () => { qPrio(id, was).then(() => queueLoad(true)); }); return queueLoad(true); }
  if (act0 === 'nowait') return queueDo('ticket.wait', {ticket:id, clear:true}, qQuote(x) + ' no longer waits. It is in To do and starts in line.');
  if (act0 === 'nowait-start') { const r = await act('ticket.wait', {ticket:id, clear:true}); if (!r.ok) { window.orch.toast(r.text || 'That did not work.', 'error'); return queueLoad(true); }
    return queueDo('run.start', {ticket:id}, qQuote(x) + ' no longer waits and starts now.'); }
  if (act0 === 'off') {
    // out of the line, no wait, and in Backlog: nothing starts it by itself until a person moves it to To do
    if (arg === 'line' && x.source === 'line') { const r = await act('run.stop', {ticket:id}); if (!r.ok) { window.orch.toast(r.text || 'That did not work.', 'error'); return queueLoad(true); } }
    if (arg === 'after' || arg === 'timed') { const r = await act('ticket.wait', {ticket:id, clear:true}); if (!r.ok) { window.orch.toast(r.text || 'That did not work.', 'error'); return queueLoad(true); } }
    const r = await qPatch(id, {status:'open'});
    if (!r.ok) { window.orch.toast(r.text || 'That did not work.', 'error'); return queueLoad(true); }
    // Undo: back in To do; a ticket that waited waits again on all it waited for, or there is no Undo (ORCH-4846)
    const waited = arg === 'after' || arg === 'timed', back = qArr(x.put_back);
    const undo = waited ? () => queueWaitAgain(id, back) : () => { qPatch(id, {status:'ready'}).then(() => queueLoad(true)); };
    window.orch.toast(qQuote(x) + ' will not start by itself. It is in Backlog now.', 'ok', waited && !back.length ? undefined : undo);
    return queueLoad(true);
  }
  return null;
}
// app.js hands every data-action click on the Tickets page that starts with "queue-" here first
function queueAction(action, control) {
  const menu = control.closest('details.menu');
  if (control.getAttribute('aria-disabled') === 'true' || control.disabled) return true;
  if (menu && action !== 'queue-step') { menu.removeAttribute('open'); menu.querySelector('summary')?.focus({preventScroll:true}); }
  if (action === 'queue-how') { queueHow(); return true; }
  if (action === 'queue-wait') { queueWait(control.dataset.ticket); return true; }
  if (action === 'queue-switch') { const id = control.dataset.set, s = qUi.data?.settings || {}; queueSet(id, !(id === 'dispatcher' ? s.dispatcher : s.prepare_on_save)); return true; }
  if (action === 'queue-step') {
    const id = control.dataset.set, dir = Number(control.dataset.dir), s = qUi.data?.settings || {};
    if (id === 'auto') queueSet(id, Math.max(1, Math.min(10, (s.auto_max || 3) + dir)));
    else if (id === 'cap') queueSet(id, Math.max(50, Math.min(100, (s.budget_cap || 100) + 5 * dir)));
    else if (id === 'live') { const i = Q_LIVE.indexOf(s.live_max ?? null), j = Math.max(0, Math.min(Q_LIVE.length - 1, (i < 0 ? Q_LIVE.length - 1 : i) + dir)); if (j !== i) queueSet(id, Q_LIVE[j]); }
    return true;
  }
  if (action === 'queue-act') { queueRowAct(control.dataset.act, control.dataset.ticket, control.dataset.arg); return true; }
  return false;
}
// A click or tap on a chain (not on its link, button or menu) keeps it lit; hover and keyboard focus light it by
// themselves (widgets.css). The folded Won't start by itself list keeps its state across reads.
if (typeof document === 'object' && document.addEventListener) {
  document.addEventListener('click', e => {
    const c = e.target?.closest?.('.queue-body .chain.has-kids');
    if (!c || e.target.closest('a,button,details,summary,input')) return;
    qUi.chain = qUi.chain === c.dataset.chain ? '' : c.dataset.chain;
    document.querySelectorAll('.queue-body .chain').forEach(n => n.classList.toggle('is-on', !!qUi.chain && n.dataset.chain === qUi.chain));
  });
  document.addEventListener('toggle', e => { if (e.target?.matches?.('details.queue-wont')) qUi.wont = e.target.open; }, true);
}
