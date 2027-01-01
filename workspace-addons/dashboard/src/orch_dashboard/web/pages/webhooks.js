'use strict';
// Webhooks (#webhooks, ORCH-4577, the owner picked draft E on ORCH-4575): every webhook of this workspace in one list,
// the addresses other services call to start work here (coming in) and what this workspace sends to others (going
// out), newest event first. A call that waits for a person is a card on top with Drop and Release; every webhook is a
// drawer with its last 3 calls of the last 3 days. Data: /api/webhooks (`orch relay webhook view --json`, kept by the
// server for a minute). Writes: only existing paths: Drop and Release answer the held call's question card on its
// ticket (op answer, as the signed-in person), Turn off is op webhook.off (`orch relay webhook delete`).
// Text from outside (a call's preview, a file name, a delivery's words, a name) is set as text only, never as markup,
// and no link in it is clickable (the core already writes https:// as https[:]//).
const WH_STALE_MS = 20000;  // read again on a page draw when older; the server keeps the relay's answer for a minute
const WH_LOOK_MS = 3000;  // ORCH-6918: while the page is open it looks this often; the server answers from what it keeps until a webhook was made
const WH_NEW_MS = 5 * 60000;  // a webhook made this short ago, not called yet, is marked New
const whUi = {data:null, at:0, loading:false, again:false, failed:false, filter:'all', q:'', opened:null, more:new Set(), openCalls:new Set(), quotes:new Set(), busy:new Set(), answered:new Set()};
const whArr = v => Array.isArray(v) ? v : [];
// the calls that wait for the person; one just answered here is gone at once, whatever an older list says (ORCH-6731)
const whHeld = d => whArr(d?.held).filter(x => !whUi.answered.has(x.message));
const WH_DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const WH_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const WH_REASONS = {
  ai_instruction:'words aimed at an AI helper', command:'commands to run', secret_request:'asks for keys, passwords or files',
  hidden_text:'hidden text', fetch_link:'links a helper should open', model_flagged:'the small model found it suspicious',
  check_failed:'the check could not run', check_cap:'today’s checks are used up'};
const WH_NOT_CHECKED = ['check_failed', 'check_cap'];  // a held call whose check did not happen: nobody looked at it
const WH_KIND_SHORT = {inbox:'Files to the Inbox', once:'One call only'};
const WH_KINDS = ['updates', 'questions', 'results', 'files'];
const WH_REFUSED = {http_4xx:'The receiver refused it', http_5xx:'The receiver had a problem', http_other:'The receiver gave an answer orch did not expect',
  timeout:'The receiver did not answer in time', refused:'The address is not allowed', no_answer:'Its address did not answer'};

// ---- data
// `quiet`: a look by itself, which draws the page only when something is new
async function webhooksLoad(fresh = false, quiet = false) {
  if (whUi.loading) { if (fresh) whUi.again = true; return; }
  whUi.loading = true;
  const began = Date.now();
  try {
    const res = await fetch('/api/webhooks' + (fresh ? '?fresh=1' : ''), {cache:'no-store'});
    if (!res.ok) throw new Error(String(res.status));
    whUi.data = await res.json();
    whUi.failed = false;
  } catch (_) { whUi.failed = true; }
  whUi.at = Date.now();
  whUi.took = whUi.at - began;
  whUi.loading = false;
  if (whUi.again) { whUi.again = false; return webhooksLoad(true); }
  if (route().kind === 'webhooks' && !(quiet && whSeen() === whUi.seen)) render();
}
const whIsNew = w => w.state === 'active' && !w.last_call_at && Date.now() - whMs(w.created_at) < WH_NEW_MS;
// what the page shows, without the time of the answer (`whUi.seen`: when it was last drawn)
const whSeen = () => JSON.stringify([whUi.failed, {...whUi.data, at:0}, whArr(whUi.data?.incoming).filter(whIsNew).map(w => w.id)]);
// A look every few seconds while the page is open and seen: a slow or failed answer is not asked for again at once.
function whLook() {
  if (route().kind !== 'webhooks') { clearInterval(whUi.timer); whUi.timer = 0; return; }
  if (document.hidden || whUi.loading || Date.now() - whUi.at < (whUi.failed ? WH_STALE_MS : Math.min(whUi.took || 0, WH_STALE_MS))) return;
  webhooksLoad(false, true);
}

// ---- words
const whTwo = n => String(n).padStart(2, '0');
// "Today 09:42", "Yesterday 18:02", "Thu 17 Dec 13:02": the person's own clock
function whWhen(iso) {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return '';
  const now = new Date(), day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const gap = Math.round((day(d) - day(now)) / 864e5);
  const head = gap === 0 ? 'Today' : gap === -1 ? 'Yesterday' : WH_DAYS[d.getDay()] + ' ' + d.getDate() + ' ' + WH_MONTHS[d.getMonth()];
  return head + ' ' + whTwo(d.getHours()) + ':' + whTwo(d.getMinutes());
}
const whLow = s => s.replace(/^(Today|Yesterday)/, m => m.toLowerCase());
const whDay = iso => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? '' : d.getDate() + ' ' + WH_MONTHS[d.getMonth()]; };
const whMs = iso => { const t = Date.parse(iso || ''); return Number.isNaN(t) ? 0 : t; };
function whSize(n) {
  if (typeof n !== 'number' || n < 0) return '';
  return n >= 1024 * 1024 ? (n / 1024 / 1024).toFixed(1) + ' MB' : n >= 1024 ? Math.round(n / 1024) + ' KB' : n + ' bytes';
}
const whReasonWords = reasons => whArr(reasons).map(r => WH_REASONS[r] || WH_REASONS.model_flagged).join(', ') || WH_REASONS.model_flagged;
const whFrom = w => w.verify === 'github' ? 'GitHub' : w.verify === 'stripe' ? 'Stripe' : 'Outside service';
const whCount = (n, one, many) => n + ' ' + (n === 1 ? one : many) + ' in 3 days';
function whIncomingName(w) {
  const t = clean(w.ticket_title || '');
  return t || (w.kind === 'inbox' ? 'Inbox address' : w.kind === 'once' ? 'One-call address' : 'Webhook');
}
function whGets(o) {
  const k = WH_KINDS.filter(x => o.kinds && o.kinds[x]);
  const list = k.length > 1 ? k.slice(0, -1).join(', ') + ' and ' + k[k.length - 1] : k[0] || 'updates';
  return 'Gets ' + list + ' from this workspace';
}
const whTicketLink = w => w.ticket
  ? h('a', {href:'#ticket/' + encodeURIComponent(w.ticket), title:clean([w.ticket_key, w.ticket_title].filter(Boolean).join(' · '))},
    w.ticket_key ? h('span', {className:'key'}, clean(w.ticket_key)) : null, w.ticket_key && w.ticket_title ? ' ' : null, clean(w.ticket_title || ''))
  : null;

// ---- one model for the page: every webhook as an item, its events newest first
function whItems(d) {
  const calls = whArr(d?.calls), held = whHeld(d), cut = Date.now() - 3 * 24 * 3600 * 1000;
  const byHook = new Map();
  for (const c of calls) { if (!byHook.has(c.webhook)) byHook.set(c.webhook, []); byHook.get(c.webhook).push(c); }
  const items = [];
  for (const w of whArr(d?.incoming)) {
    const ev = whArr(byHook.get(w.id)).slice().sort((a, b) => whMs(b.at) - whMs(a.at));
    const last = Math.max(whMs(ev[0]?.at), whMs(w.last_call_at));
    items.push({dir:'in', id:w.id, name:whIncomingName(w), w, events:ev, last, stamp:last || whMs(w.created_at) || whMs(w.off_at), waiting:held.filter(x => x.webhook === w.id).length});
  }
  for (const o of whArr(d?.outgoing)) {
    const ev = whArr(o.deliveries).filter(x => whMs(x.at) >= cut).sort((a, b) => whMs(b.at) - whMs(a.at));
    const last = Math.max(whMs(ev[0]?.at), whMs(o.last_at));
    items.push({dir:'out', id:o.id, name:clean(o.name || 'Receiver'), w:o, events:ev, last, stamp:last || whMs(o.created_at), waiting:0});
  }
  return items.sort((a, b) => b.stamp - a.stamp);
}
const whShown = items => items.filter(it => (whUi.filter === 'all' || it.dir === whUi.filter)
  && (!whUi.q.trim() || (it.name + ' ' + clean(it.w.ticket_key || '')).toLowerCase().includes(whUi.q.trim().toLowerCase())));

// ---- the badges and words of a call
const whBadge = (cls, text) => h('span', {className:'badge ' + cls}, text);
function whCheckOf(c) {
  // a held call whose check did not happen is shown as "could not be checked", whatever else the record says
  return whArr(c.reasons).some(r => WH_NOT_CHECKED.includes(r)) && c.check === 'suspicious' ? 'failed' : c.check;
}
function whCheckBadge(c) {
  const k = whCheckOf(c);
  return k === 'safe' ? whBadge('done', 'Safe') : k === 'suspicious' ? whBadge('needs', 'Suspicious') : k === 'failed' ? whBadge('paused', 'Check could not run')
    : k === 'none' ? whBadge('dashed', 'Not checked') : whBadge('dashed', 'Not known');
}
function whDid(c, w) {
  const key = clean(w?.ticket_key || '') || 'the ticket';
  return c.did === 'woke' ? 'Woke ' + key : c.did === 'held' ? 'Held for you' : c.did === 'released' ? 'Released by you, woke ' + key
    : c.did === 'dropped' ? 'Dropped by you' : c.did === 'stopped' ? 'Not woken: the check could not run' : c.did === 'inbox' ? 'In the Inbox' : 'Came in';
}
function whStateBadge(it) {
  const w = it.w;
  if (it.dir === 'out') return w.state === 'failing' ? whBadge('failed', 'Failing · ' + (w.fails_in_a_row || 0) + ' in a row') : w.state === 'reading' ? whBadge('done', 'Reads by itself') : whBadge('done', 'Delivering');
  if (it.waiting && (w.state === 'active' || w.state === 'used')) return whBadge('needs', it.waiting + ' waiting for you');  // a turned-off one says so
  return w.state === 'used' ? whBadge('paused', 'Used once') : w.state === 'off' ? whBadge('paused', 'Turned off') : w.state === 'gone' ? whBadge('paused', 'Removed') : whIsNew(w) && !it.events.length ? whBadge('done', 'New') : whBadge('done', 'Active');
}

// ---- what was sent: outside text, plain and quoted; capped to a few lines until "Show all of it"
function whQuote(id, text) {
  if (!text) return null;
  const open = whUi.quotes.has(id);
  return h('figure', {className:'wh-quote', 'data-q':id},
    h('figcaption', {className:'meta'}, 'What was sent · from outside, shown as plain text'),
    h('div', {className:'wh-quote-box'}, h('blockquote', {className:open ? '' : 'is-capped'}, String(text))),
    h('button', {type:'button', className:'btn ghost sm wh-quote-more', 'data-wh-quote':id, hidden:true}, open ? 'Show less' : 'Show all of it'));
}
// the button shows only where the text is really cut (the cap is in lines, the width decides)
function whCapCheck() {
  for (const f of document.querySelectorAll?.('.wh-quote') || []) {
    const b = f.querySelector('blockquote'), btn = f.querySelector('button');
    if (!b || !btn || !b.clientHeight) continue;
    btn.hidden = !(whUi.quotes.has(f.dataset.q) || b.scrollHeight > b.clientHeight + 2);
  }
}

// ---- a held call: the one thing that needs the person
const whHeldActs = id => {
  const busy = whUi.busy.has(id);
  return [h('button', {type:'button', className:'btn outline sm', 'data-wh-act':'drop', 'data-message':id, disabled:busy, 'data-key':'wh-drop-' + id}, 'Drop'),
    h('button', {type:'button', className:'btn outline sm', 'data-wh-act':'release', 'data-message':id, disabled:busy, 'data-key':'wh-release-' + id}, 'Release')];
};
function whHeldCard(x) {
  const notChecked = whArr(x.reasons).some(r => WH_NOT_CHECKED.includes(r));
  const why = notChecked
    ? (whArr(x.reasons).includes('check_cap') ? 'Today’s checks are used up' : 'The check could not run') + ', so nobody has looked at what was sent.'
    : 'Why: ' + whReasonWords(x.reasons) + '.';
  const link = whTicketLink({ticket:x.ticket, ticket_key:x.ticket_key, ticket_title:x.ticket_title});
  const hook = whItems(whUi.data).find(it => it.id === x.webhook);
  return h('article', {className:'banner attn wh-held', 'aria-label':'A call is waiting for you', 'data-key':'wh-held-' + x.message, id:'held-' + x.message},
    h('div', {className:'grow stack-sm'},
      h('span', {className:'eyebrow'}, 'Waiting for you · ' + (hook ? hook.name : 'Webhook') + ' · ' + whLow(whWhen(x.at))),
      h('h3', {}, notChecked ? 'This call could not be checked' : 'This call looks suspicious'),
      h('p', {className:'muted'}, why + ' ', 'It has not woken ', link || 'its ticket', '.'),
      whQuote(x.message, x.preview),
      h('div', {className:'actions'}, whHeldActs(x.message)),
      h('p', {className:'meta'}, 'Release lets the helper read this message as data; links in it stay unclickable.')));
}

// ---- the rows of a drawer
const whFact = (label, ...value) => h('div', {className:'rlog-fact'}, h('span', {className:'muted'}, label), h('span', {className:'grow'}, ...value));
function whCallRow(it, c) {
  const w = it.w, held = c.did === 'held' && whHeld(whUi.data).some(x => x.message === c.id);
  const problem = whCheckOf(c) !== 'safe' && whCheckOf(c) !== 'none';
  const link = whTicketLink(w);
  const check = whCheckOf(c);
  const doText = c.did === 'woke' ? ['Woke ', link || 'the ticket'] : c.did === 'released' ? ['Released by you. Woke ', link || 'the ticket']
    : c.did === 'held' ? ['Nothing yet. It waits for you.'] : c.did === 'dropped' ? ['Dropped by you. The ticket was not woken.']
    : c.did === 'stopped' ? ['Not woken: the check could not run.'] : c.did === 'inbox' ? ['Waits in the Inbox.', link ? ' A ticket is only suggested: ' : '', link] : ['Came in.'];
  const checkText = check === 'safe' ? 'Safe' : check === 'suspicious' ? 'Suspicious. ' + whReasonWords(c.reasons)
    : check === 'failed' ? 'The check could not run, so nobody has looked at what was sent' : check === 'none' ? 'This webhook is not checked first' : 'Not known';
  const size = whSize(c.size);
  return h('details', {className:'rlog-item' + (problem ? '' : ' rlog-did'), 'data-wh-call':c.id, 'data-who':held ? 'person' : null, open:whUi.openCalls.has(c.id) ? true : null},
    h('summary', {},
      h('span', {className:'rlog-dot', 'aria-hidden':'true'}),
      h('span', {className:'meta'}, whWhen(c.at)),
      h('span', {className:'rlog-what'}, whDid(c, w) + (c.file ? ' · ' + clean(c.file) : '')),
      whCheckBadge(c),
      h('span', {className:'rlog-who'}, size),
      h('span', {className:'chev', 'aria-hidden':'true'})),
    h('div', {className:'rlog-more'},
      whFact('From', whFrom(w)),
      c.kind === 'file' ? whFact('File', clean(c.file || 'file') + (size ? ' · ' + size : '')) : size ? whFact('Size', size) : null,
      whFact('Check', checkText),
      whFact('What it did', ...doText),
      c.preview ? h('div', {className:'rlog-fact'}, whQuote(c.id, c.preview)) : null,
      held ? h('div', {className:'rlog-acts'}, h('span', {className:'row'}, whHeldActs(c.id))) : null));
}
// after its last retry the relay gives up; then only the admin can start it again (an older relay does not say it)
const whAgain = o => o.stopped === true ? 'The relay stopped trying. Your admin must start it again.' : 'orch tries again by itself.';
function whDeliveryRow(it, dv, i) {
  const o = it.w, ok = dv.ok === true, id = o.id + ':' + dv.at + ':' + i;
  return h('details', {className:'rlog-item' + (ok ? ' rlog-did' : ''), 'data-wh-call':id, open:whUi.openCalls.has(id) ? true : null},
    h('summary', {},
      h('span', {className:'rlog-dot', 'aria-hidden':'true'}),
      h('span', {className:'meta'}, whWhen(dv.at)),
      h('span', {className:'rlog-what'}, clean(dv.what || 'Delivery')),
      ok ? whBadge('done', 'Delivered') : whBadge('failed', 'Not delivered'),
      h('span', {className:'rlog-who'}),
      h('span', {className:'chev', 'aria-hidden':'true'})),
    h('div', {className:'rlog-more'},
      whFact('Sent to', clean(it.name)),
      whFact('What', clean(dv.what || '')),
      whFact('Result', ok ? 'Delivered' : (WH_REFUSED[dv.status] || 'It was not delivered') + '. ' + whAgain(o)),
      whFact('Who decides', 'Your admin decides who receives what.')));
}

// ---- one webhook: its row and its drawer
function whItem(it) {
  const open = whUi.opened.has(it.id), all = whUi.more.has(it.id), w = it.w, out = it.dir === 'out';
  const shown = all ? it.events : it.events.slice(0, 3);
  const last = it.last ? (out ? 'last delivery ' : 'last call ') + whLow(Number.isNaN(new Date(it.last).getTime()) ? '' : whWhen(new Date(it.last).toISOString()))
    : w.state === 'off' ? 'turned off on ' + whDay(w.off_at) : out ? 'no deliveries yet' : whIsNew(w) ? 'made just now' : 'no calls yet';
  const kindShort = !out && WH_KIND_SHORT[w.kind] ? WH_KIND_SHORT[w.kind] + ' · ' : '';
  const goes = out ? h('span', {}, whGets(w)) : h('span', {className:'truncate'}, whTicketLink(w) || 'No ticket');
  const counts = out ? whCount(it.events.length, 'delivery', 'deliveries') : whCount(it.events.length, 'call', 'calls');
  const acts = out ? h('span', {className:'meta'}, 'Your admin decides')
    : [w.ticket ? h('a', {className:'btn outline sm', href:'#ticket/' + encodeURIComponent(w.ticket), 'data-key':'wh-ticket-' + it.id}, 'Open ticket') : null,
      w.state === 'active' || w.state === 'used' ? h('button', {type:'button', className:'btn ghost sm', 'data-wh-off':it.id, 'data-key':'wh-off-' + it.id}, 'Turn off') : null];
  const body = it.events.length
    ? [shown.map((e, i) => out ? whDeliveryRow(it, e, i) : whCallRow(it, e)),
      it.events.length > 3 ? h('div', {className:'wh-more-row'}, h('button', {type:'button', className:'btn ghost sm', 'data-wh-more':it.id, 'data-key':'wh-more-' + it.id}, all ? 'Show less' : 'Show more (' + (it.events.length - 3) + ' more in 3 days)')) : null]
    : h('p', {className:'meta wh-none'}, out ? 'No deliveries in the last 3 days.' + (w.stopped === true ? ' ' + whAgain(w) : '') : (w.last_call_at || w.state === 'off' ? 'No calls in the last 3 days.' : 'No calls yet.'));
  return h('section', {className:'card wh-item', 'aria-label':it.name, 'data-key':'wh-' + it.id, 'data-wh':it.id},
    h('header', {className:'wh-head', 'data-wh-toggle':it.id},
      h('button', {type:'button', className:'wh-tog', 'aria-expanded':String(open), 'aria-controls':'wh-drawer-' + it.id, 'data-key':'wh-tog-' + it.id},
        h('span', {className:'chev', 'aria-hidden':'true'}),
        h('span', {className:'wh-dir', 'data-dir':it.dir, 'aria-hidden':'true'}, iconEl(!out && w.kind === 'inbox' ? 'inbox' : 'webhook')),
        h('span', {className:'wh-tog-t'}, h('strong', {}, it.name), h('span', {className:'meta'}, (out ? 'Going out' : 'Coming in') + ' · ' + last))),
      h('div', {className:'wh-goes'}, goes, h('span', {className:'meta'}, kindShort + counts)),
      whStateBadge(it),
      h('div', {className:'wh-acts'}, acts)),
    h('div', {className:'wh-drawer', id:'wh-drawer-' + it.id, hidden:!open}, body));
}

// ---- the page
function webhooksPage() {
  if (!whUi.timer && typeof setInterval === 'function') whUi.timer = setInterval(whLook, WH_LOOK_MS);
  if (!whUi.loading && Date.now() - whUi.at > WH_STALE_MS) webhooksLoad();
  const d = whUi.data;
  whUi.seen = whSeen();
  const ask = h('a', {className:'btn outline sm', href:'#chat', 'data-key':'wh-ask'}, iconEl('chat'), 'Ask a helper to make one');
  if (!d) {
    const top = heading('Webhooks', 'Addresses other services call to start work here, and what this workspace sends out.');
    return fragment(top, whUi.failed
      ? pageNotice({tone:'error', what:'Can’t show the webhooks right now.', still:'Nothing was changed.', action:h('button', {type:'button', className:'btn primary sm', 'data-wh-retry':'', 'data-key':'wh-error'}, 'Try again'), dataKey:'wh-error-notice'})
      : h('div', {className:'stack', 'data-key':'wh-loading', 'aria-busy':'true'}, skeletonFor('section')));
  }
  const all = whItems(d), held = whHeld(d).sort((a, b) => whMs(b.at) - whMs(a.at));
  if (!whUi.opened) whUi.opened = new Set(all.slice(0, 2).map(it => it.id));
  const empty = !all.length && !held.length;
  // ORCH-4802: a relay never connected is no error: one empty page with its one step (R1.1)
  if (empty && d.relay === 'not-connected') return fragment(heading('Webhooks', 'Addresses other services call to start work here, and what this workspace sends out.'),
    window.UI?.pageEmpty ? window.UI.pageEmpty({title:'Connect the relay to use webhooks', dataKey:'wh-connect',
      text:'A webhook is an address another service calls to start work here, for example when a payment arrives or a form is sent.',
      step:{label:'Connect the relay', href:'#addon/relay'}}) : h('p', {className:'muted'}, h('a', {href:'#addon/relay'}, 'Connect the relay to use webhooks')));
  const top = heading('Webhooks', 'Addresses other services call to start work here, and what this workspace sends out.', {actions:empty ? null : ask});
  const notice = d.relay === 'offline' ? pageNotice({what:'The relay could not be reached.', still:'These are the last lists it gave.', dataKey:'wh-offline'})
    : d.relay === 'not-connected' ? pageNotice({what:'The relay is not connected.', still:'These calls arrived before.', dataKey:'wh-not-connected',
      action:h('a', {className:'btn outline sm', href:'#addon/relay', 'data-key':'wh-notice-connect'}, 'Connect the relay')}) : null;
  if (empty) {
    return fragment(top, notice, window.UI?.pageEmpty ? window.UI.pageEmpty({title:'No webhooks yet', dataKey:'wh-empty',
      text:'A webhook is an address another service calls to start work here, for example when a payment arrives or a form is sent. Helpers make them, and every call shows up on this page.',
      step:{label:'Ask a helper to make one', href:'#chat'}}) : h('p', {className:'muted'}, 'No webhooks yet.'));
  }
  const list = whShown(all), nOpen = list.filter(it => whUi.opened.has(it.id)).length, anyOpen = nOpen * 2 > list.length;
  const n = f => all.filter(it => f === 'all' || it.dir === f).length;
  const tools = h('div', {className:'list-tools', 'data-key':'wh-tools'},
    h('div', {className:'segmented', role:'group', 'aria-label':'Show'},
      [['all', 'All'], ['in', 'Coming in'], ['out', 'Going out']].map(([k, l]) =>
        h('button', {type:'button', className:'btn', 'data-wh-filter':k, 'aria-pressed':String(whUi.filter === k), 'data-key':'wh-filter-' + k}, l, h('span', {className:'seg-count'}, String(n(k)))))),
    h('span', {className:'row wh-tools-r'},
      h('span', {className:'meta wh-order'}, 'Newest event first'),
      h('button', {type:'button', className:'btn ghost sm', 'data-wh-all':anyOpen ? 'close' : 'open', 'data-key':'wh-all'}, anyOpen ? 'Close all' : 'Open all'),
      h('input', {type:'search', className:'input', placeholder:'Search webhooks', 'aria-label':'Search webhooks', 'data-wh-search':'', 'data-key':'wh-search', value:whUi.q})));
  const body = list.length ? h('div', {className:'wh-list', 'data-key':'wh-list'}, list.map(whItem))
    : h('p', {className:'muted', 'data-key':'wh-nomatch'}, 'No webhook matches. ', h('button', {type:'button', className:'btn ghost sm', 'data-wh-filter':'all', 'data-wh-clear':''}, 'Show all'));
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(whCapCheck);
  return fragment(top, notice,
    h('div', {className:'stack', 'data-key':'wh-page', 'data-wh-page':''},
      held.map(whHeldCard), tools, body,
      d.outgoing_shown === false ? h('p', {className:'meta', 'data-key':'wh-out-hidden'}, 'Going out: your relay does not show these yet.') : null,
      h('p', {className:'meta'}, 'The webhook with the newest call or delivery is first; the top two start open. An open one shows its last 3 calls of the last 3 days. Coming in: a helper made the address for a ticket. Going out: your admin decides who receives what.')));
}

// ---- clicks
// Drop and Release answer the call's question card on its ticket, as the signed-in person: the same op as a click on the card
async function whAnswer(message, word) {
  const x = whHeld(whUi.data).find(k => k.message === message);
  const q = whArr(ticketOf(x?.ticket)?.questions).find(k => k.id === x?.question);
  if (!x || !q?.digest) { window.orch.toast('This call was already answered. The page shows the newest state.', 'error'); await webhooksLoad(true); return; }
  whUi.busy.add(message); render();
  const r = await act('answer', {ticket:x.ticket, question:x.question, digest:q.digest, answer:word});
  whUi.busy.delete(message);
  if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); await webhooksLoad(true); render(); return; }
  whUi.answered.add(message); render();
  window.orch.toast(word === 'Drop' ? 'Dropped. The ticket is not woken.' : 'Released. The helper reads it as data.', 'ok');
  await webhooksLoad(true);
}
function whAskOff(id) {
  const it = whItems(whUi.data).find(k => k.id === id);
  if (!it) return;
  const {d, actions} = dialog('Turn off ' + it.name + '?', 'dialog');
  const yes = h('button', {type:'button', className:'btn danger', 'data-wh-off-yes':id, 'data-key':'wh-off-yes'}, 'Turn off');
  const keep = h('button', {type:'button', className:'btn outline', 'data-key':'wh-off-keep'}, 'Keep it on');
  keep.addEventListener('click', () => window.orch.close(d));
  yes.addEventListener('click', async () => {
    yes.disabled = true;
    const r = await act('webhook.off', {id});
    if (!r.ok) { yes.disabled = false; window.orch.toast(r.text || 'That did not work. Try again.', 'error'); return; }
    await window.orch.close(d);
    window.orch.toast(it.name + ' is turned off', 'ok');
    await webhooksLoad(true);
  });
  actions.replaceChildren(yes, keep);
  d.append(h('p', {className:'muted'}, 'Its address stops working at once and is deleted. The service can no longer start work here. To use it again, a helper makes a new address.'), actions);
  window.orch.open(d);
  keep.focus();
}
document.addEventListener('click', e => {
  const t = e.target, q = t.closest?.('[data-wh-quote]');
  if (q) {
    const id = q.dataset.whQuote, on = !whUi.quotes.has(id);
    on ? whUi.quotes.add(id) : whUi.quotes.delete(id);
    for (const f of document.querySelectorAll('.wh-quote[data-q="' + id + '"]')) {
      f.querySelector('blockquote').classList.toggle('is-capped', !on);
      f.querySelector('button').textContent = on ? 'Show less' : 'Show all of it';
    }
    whCapCheck();
    return;
  }
  if (!t.closest?.('[data-wh-page], [data-key="wh-error-notice"]')) return;
  const act1 = t.closest('[data-wh-act]');
  if (act1) { e.preventDefault(); whAnswer(act1.dataset.message, act1.dataset.whAct === 'drop' ? 'Drop' : 'Release'); return; }
  const off = t.closest('[data-wh-off]');
  if (off) { e.preventDefault(); e.stopPropagation(); whAskOff(off.dataset.whOff); return; }
  if (t.closest('[data-wh-retry]')) { whUi.failed = false; webhooksLoad(true); render(); return; }
  const f = t.closest('[data-wh-filter]');
  if (f) { whUi.filter = f.dataset.whFilter; if (f.hasAttribute('data-wh-clear')) whUi.q = ''; render(); return; }
  const all = t.closest('[data-wh-all]');
  if (all) { for (const it of whShown(whItems(whUi.data))) all.dataset.whAll === 'close' ? whUi.opened.delete(it.id) : whUi.opened.add(it.id); render(); return; }
  const more = t.closest('[data-wh-more]');
  if (more) { const id = more.dataset.whMore; whUi.more.has(id) ? whUi.more.delete(id) : whUi.more.add(id); render(); return; }
  const head = t.closest('[data-wh-toggle]');
  if (head && !t.closest('a, .wh-acts button')) {
    const id = head.dataset.whToggle;
    whUi.opened.has(id) ? whUi.opened.delete(id) : whUi.opened.add(id);
    render();
    document.querySelector('[data-wh-toggle="' + id + '"] .wh-tog')?.focus();
  }
});
document.addEventListener('input', e => {
  if (!e.target?.matches?.('[data-wh-search]')) return;
  whUi.q = String(e.target.value || '');
  render();
});
document.addEventListener('toggle', e => {
  const d = e.target;
  if (d?.matches?.('details[data-wh-call]')) d.open ? whUi.openCalls.add(d.dataset.whCall) : whUi.openCalls.delete(d.dataset.whCall);
  whCapCheck();
}, true);
// opened: the lists are read now, so a webhook made a moment ago is there (the page kept them for 20 seconds)
window.addEventListener?.('hashchange', () => { if (route().kind === 'webhooks') webhooksLoad(); });
window.addEventListener?.('resize', () => whCapCheck());
