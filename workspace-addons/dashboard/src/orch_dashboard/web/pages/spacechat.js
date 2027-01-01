'use strict';
// A Space's Chat tab (#space/<id>/chat, ORCH-4227; draft D2 that Severin approved on ORCH-4202): a work area of panes.
// Each pane shows one helper session of the space as its chat or as its terminal: the lead helper (orch.spacelead, its
// hidden ticket) or a helper on one of the space's tickets. Panes sit side by side (kit UI.paneSplit): drag the line
// between them, or a side by its top; Swap sides, One pane, Add a pane (2 on a laptop, 3 from 1600 px, 1 under 1000 px).
// The picker in a pane's head lists every helper of the space, then its tickets with no helper ("Start a helper
// here"). A chat is the Live chat (pages/livechat.js) with the kit message box (pasted and dropped files); the lead's
// chat also holds report cards from helpers sent off (their answers answer the ticket's own question, R2.5); a
// terminal is the Live terminal (pages/liveterm.js) on the terminal bridge. The layout is kept per browser and space.
// Drawn once into its host and kept across redraws (app.js mounts); each redraw only fills it again.
const SC_KEY = 'orch.space.panes';
const SC_MAX_PANES = 3;
const SC_TEXT_MAX = 20000;
const scUi = {mounted:new Map(), boxes:new Map(), cards:new Map(), leads:new Map()};
const scArr = v => Array.isArray(v) ? v : [];

// ---- layout (kept per browser and space)
function scFresh() { return {panes:[{s:'lead', v:'chat'}, {s:'lead', v:'term'}], sizes:[1, 1, 1], one:false}; }
function scClean(L) {
  if (!L || typeof L !== 'object' || !Array.isArray(L.panes) || !L.panes.length) return scFresh();
  const panes = L.panes.filter(p => p && typeof p.s === 'string' && /^(lead|t_[a-z0-9]{6,16})$/.test(p.s)).slice(0, SC_MAX_PANES)
    .map(p => ({s:p.s, v:p.v === 'term' ? 'term' : 'chat'}));
  const sizes = scArr(L.sizes).map(Number).filter(n => Number.isFinite(n) && n > 0).slice(0, SC_MAX_PANES);
  while (sizes.length < SC_MAX_PANES) sizes.push(1);
  return panes.length ? {panes, sizes, one:L.one === true} : scFresh();
}
function scRead(sid) {
  try { return scClean(JSON.parse(localStorage.getItem(SC_KEY + '.' + sid) || 'null')); } catch (_) { return scFresh(); }
}
function scWrite(sid, L) { try { localStorage.setItem(SC_KEY + '.' + sid, JSON.stringify(L)); } catch (_) { /* private mode: kept until reload */ } }
const scMost = () => window.UI?.paneSplit ? window.UI.paneSplit.most(window.innerWidth || 1280) : 2;
const scShown = L => L.one ? 1 : Math.min(L.panes.length, scMost());

// ---- who can be in a pane
const SC_DONE = ['done', 'dropped'];
function scLead(d) { return d?.lead?.state || {id:null, running:false}; }
// Every session of the space for the picker: the lead, then a helper per ticket with a run, then the open tickets
// that have none yet (a click starts one there).
function scSessions(d) {
  const lead = scLead(d), out = [{s:'lead', tid:lead.id, name:'Lead helper', meta:'The space · ' + (lead.running ? 'Working' : lead.id ? 'Stopped' : 'Not started'), state:lead.running ? 'working' : lead.id ? 'stopped' : 'off', group:''}];
  const rows = scArr(d?.tickets).map(x => ticketOf(x.id) || x).filter(Boolean);
  const runs = typeof state === 'object' && state ? state.runs || {} : {};
  for (const t of rows) {
    const run = runs[t.id];
    if (!run?.running) continue;
    const st = window.DashHelpers?.helperState ? window.DashHelpers.helperState(run, t) : null;
    const you = st?.state === 'you' || scArr(t.questions).some(q => q && q.answer == null);
    out.push({s:t.id, tid:t.id, key:t.key || '', name:clean(t.title) || 'Untitled', meta:'Helper · ' + (you ? 'Needs you' : st?.word || 'Working'), state:you ? 'you' : 'working', group:'Helpers'});
  }
  for (const t of rows) {
    if (runs[t.id]?.running || SC_DONE.includes(t.status)) continue;
    out.push({s:t.id, tid:t.id, key:t.key || '', name:clean(t.title) || 'Untitled', meta:'Start a helper here', state:'none', group:'No helper yet', start:true});
  }
  return out;
}
const scSessOf = (d, s) => scSessions(d).find(x => x.s === s) || (s === 'lead' ? scSessions(d)[0] : (t => t ? {s, tid:s, key:t.key || '', name:clean(t.title) || 'Untitled', meta:SC_DONE.includes(t.status) ? 'Done' : 'No helper', state:'none', group:''} : null)(ticketOf(s)));
const scLabel = x => x ? (x.key ? x.key + ' ' : '') + x.name : 'this helper';
function scAvatar(x) {
  return h('span', {className:'avatar helper sm', 'data-state':x?.state || null, 'aria-hidden':'true'}, x?.s === 'lead' ? iconEl('spark') : iconEl(x?.start ? 'ticket' : 'spark'));
}

// ---- the tab (a host the mount fills; the redraw keeps it)
function spaceChatTab(d, finished) {
  const sid = d.id, L = scRead(sid), n = scShown(L), most = scMost();
  if (finished) return h('div', {className:'empty', role:'tabpanel', 'data-key':'space-chat-finished'}, h('strong', {}, 'This space is finished'), h('p', {}, 'Its chats stay on its tickets. Open it again to talk to its helpers.'));
  const say = most === 1 ? 'Shows one helper\u2019s chat or its terminal. Pick another helper at the top.' : 'Each side shows one helper\u2019s chat or its terminal. Drag the line between them, or a side by its top.';
  const tools = h('div', {className:'pane-tools', 'data-key':'space-chat-tools'}, h('p', {className:'meta'}, say),
    most === 1 ? null : h('div', {className:'row'},
      n > 1 ? h('button', {type:'button', className:'btn ghost sm', 'data-sc-act':'swap', 'data-key':'space-chat-swap'}, iconEl('swap'), 'Swap sides') : null,
      L.panes.length > 1 || L.one ? h('button', {type:'button', className:'btn ghost sm', 'data-sc-act':'one', 'aria-pressed':String(!!L.one), 'data-key':'space-chat-one'}, L.one ? 'Side by side' : 'One pane') : null,
      !L.one && n < most ? h('button', {type:'button', className:'btn outline sm', 'data-sc-act':'add', 'data-key':'space-chat-add'}, iconEl('plus'), 'Add a pane') : null));
  return h('div', {className:'stack space-chat', role:'tabpanel', 'data-sc-space':sid, 'data-key':'space-chat'}, tools,
    h('div', {className:'space-chat-area', 'data-space-chat':sid, 'data-key':'space-chat-area-' + sid}));
}

// Called after every redraw of a Space page: the area is drawn once and filled again; the panes are drawn anew only
// when what they show changed (layout, a helper started or stopped), so a terminal, a draft and the scroll stay.
function mountSpaceChat(main) {
  for (const host of main.querySelectorAll('[data-space-chat]')) {
    const sid = host.dataset.spaceChat, d = spUi.data.get(sid);
    if (!d) continue;
    if (!mounts.has(host)) mounts.set(host, {destroy:() => scUi.mounted.delete(sid)});
    scUi.mounted.set(sid, host);
    scUi.leads.set(d.lead?.ticket?.id || '', d);
    for (const c of scArr(d.lead?.cards)) if (c && c.id) scUi.cards.set(c.id, {...c, space:sid});
    scDraw(host, d);
    if (Date.now() - (spUi.at.get(sid) || 0) > 5000) spaceLoad(sid, true);  // report cards and the lead's state
  }
}
function scSig(d, L) {
  const n = scShown(L);
  return [n, L.one, L.sizes.join(','), ...L.panes.slice(0, n).map(p => { const x = scSessOf(d, p.s); return [p.s, p.v, x?.tid || '', x?.state || ''].join(':'); }),
    scSessions(d).map(x => x.s + x.state).join('|')].join('/');
}
function scDraw(host, d) {
  const sid = d.id, L = scRead(sid), n = scShown(L), sig = scSig(d, L);
  if (host.dataset.sig !== sig) {
    host.dataset.sig = sig;
    const panes = L.panes.slice(0, n).map((p, i) => scPane(d, p, i, n));
    // the hidden slots take the average share, so a pane added later gets an even part
    const split = window.UI.paneSplit({panes, sizes:L.sizes.slice(0, n), label:'Helpers of this space',
      onResize:z => { const M = scRead(sid), avg = z.reduce((a, v) => a + v, 0) / (z.length || 1); M.sizes = M.sizes.map((v, i) => i < z.length ? z[i] : avg); scWrite(sid, M); host.dataset.sig = scSig(d, M); },
      onMove:n > 1 ? (from, to) => { const M = scRead(sid), [p] = M.panes.splice(from, 1); M.panes.splice(to, 0, p); scWrite(sid, M); scRedraw(sid); } : null});
    const open = [...host.querySelectorAll('.pane-pick[open]')].map(x => x.dataset.key);  // a picker the person opened stays open
    if (typeof liveChatPlacesKeep === 'function') liveChatPlacesKeep(host);  // as the panel does (ORCH-6874)
    host.replaceChildren(split.el);
    for (const k of open) host.querySelector(`.pane-pick[data-key="${k}"]`)?.setAttribute('open', '');
  }
  scFit(host);
  scFill(host, d);
  scStops();
  if (typeof liveChatPlacesDone === 'function') liveChatPlacesDone();
}
function scRedraw(sid) {
  const host = scUi.mounted.get(sid), d = spUi.data.get(sid);
  if (host && d && host.isConnected) { host.dataset.sig = ''; scDraw(host, d); }
  if (typeof render === 'function') render();
}
// The panes fill the screen under the tabs (at least 420 px; a long page scrolls on a short window).
function scFit(host) {
  const top = host.getBoundingClientRect().top + (window.scrollY || 0);
  // what stays fixed at the foot of the window (the phone's tab bar, the Live bar) keeps its own room
  const bar = [...document.querySelectorAll('.tabbar, #live-dock .live-bar')].reduce((n, el) => Math.max(n, el.getClientRects().length ? el.getBoundingClientRect().height : 0), 0);
  host.style.setProperty('--pane-h', Math.max(420, Math.round((window.innerHeight || 800) - top - bar - 16)) + 'px');
}
// The live parts: each chat reads its rows again, each terminal shows its screen.
function scFill(host, d) {
  for (const box of host.querySelectorAll('[data-live-chat]')) if (typeof liveChatFill === 'function') liveChatFill(box);
  for (const t of host.querySelectorAll('[data-sc-term]')) {
    if (t.dataset.on === '1' && typeof liveTermMount === 'function') liveTermMount(t, t.dataset.scTerm, t.dataset.label);
  }
}

// ---- one pane
function scPane(d, p, i, n) {
  const x = scSessOf(d, p.s), label = scLabel(x), on = x?.state === 'working' || x?.state === 'you';
  const head = h('div', {className:'row grow'}, scPicker(d, p, i, x),
    h('span', {className:'grow'}),
    x?.tid ? h('span', {className:'segmented', role:'group', 'aria-label':'View'},
      h('button', {type:'button', className:'btn sm', 'aria-pressed':String(p.v === 'chat'), 'data-sc-act':'view', 'data-pane':String(i), 'data-view':'chat'}, iconEl('comment'), 'Chat'),
      h('button', {type:'button', className:'btn sm', 'aria-pressed':String(p.v === 'term'), 'data-sc-act':'view', 'data-pane':String(i), 'data-view':'term'}, iconEl('terminal'), 'Terminal')) : null,
    h('span', {className:'live-term-tools', 'data-live-term-tools':x?.tid || ''}),
    n > 1 ? h('button', {type:'button', className:'btn ghost icon sm', 'data-sc-act':'close', 'data-pane':String(i), 'aria-label':'Close this pane', title:'Close this pane'}, iconEl('x')) : null);
  return {el:scBody(d, p, x, label, on, i), head, label};
}
function scPicker(d, p, i, x) {
  const all = scSessions(d), groups = [...new Set(all.map(o => o.group))];
  const opt = o => h('button', {type:'button', className:'btn menu-item pane-pick-o', 'data-sc-act':'pick', 'data-pane':String(i), 'data-s':o.s, 'aria-current':o.s === p.s ? 'true' : null},
    scAvatar(o), h('span', {className:'pane-pick-t'}, h('strong', {}, o.key ? h('span', {className:'key'}, o.key) : null, o.key ? ' ' : null, o.name), h('span', {className:'meta' + (o.start ? ' pane-pick-start' : '')}, o.meta)),
    o.s === p.s ? iconEl('check') : null);
  return h('details', {className:'menu pane-pick', 'data-key':'space-pick-' + i},
    h('summary', {'aria-label':'Show another helper here: now ' + scLabel(x)}, scAvatar(x),
      h('span', {className:'pane-pick-t'}, h('strong', {}, x?.s === 'lead' ? 'Lead helper' : scLabel(x)), h('span', {className:'meta'}, x?.meta || '')), iconEl('chevron-down')),
    h('div', {className:'menu-pop', role:'menu'}, ...groups.flatMap(g => [g ? h('p', {className:'pane-pick-g'}, g) : null, ...all.filter(o => o.group === g).map(opt)])));
}
function scBody(d, p, x, label, on, i = 0) {
  const sid = d.id, tid = x?.tid || '';
  if (p.v === 'term') {
    if (tid && on) return h('div', {className:'live-pb space-pane-b', 'data-live-body':tid, 'data-live-view':'term'}, h('div', {className:'space-term', 'data-sc-term':tid, 'data-label':label, 'data-on':'1'}));
    return h('div', {className:'live-pb space-pane-b'}, scNotOn(d, x, 'The terminal shows while a helper works here.'));
  }
  if (!tid) return h('div', {className:'live-pb space-pane-b'}, scNotOn(d, x, 'The lead helper keeps one chat for this space. Start it to plan, ask and send helpers.'));
  const box = h('div', {className:'live-chat', 'data-live-chat':tid, role:'log', 'aria-label':'Messages of ' + label, tabindex:'0'});
  return h('div', {className:'live-pb space-pane-b', 'data-live-body':tid, 'data-live-view':'chat'},
    on ? null : scNotOn(d, x, x.s === 'lead' ? 'The lead helper is stopped. Its chat stays; a message starts it again.' : 'No helper works here now. A message starts one.', true),
    box, scComposer(sid, x, label, i));
}
function scNotOn(d, x, words, slim = false) {
  const lead = x?.s === 'lead';
  const go = h('button', {type:'button', className:'btn ' + (slim ? 'outline' : 'primary') + ' sm', 'data-sc-act':lead ? 'lead-start' : 'start', 'data-s':x?.s || '', 'data-key':'space-chat-start'}, lead ? 'Start the lead helper' : 'Start a helper here');
  if (slim) return h('div', {className:'row space-pane-note', role:'status'}, h('p', {className:'meta grow'}, words), go);
  return h('div', {className:'empty', role:'status'}, h('p', {}, words), x ? go : null);
}

// ---- the message box (kit composer, kept per session so a draft and its files stay across redraws)
function scComposer(sid, x, label, i = 0) {
  const key = sid + ':' + x.s + ':' + (x.tid || '') + ':' + i;  // one box per pane (the same helper may show in two)
  const was = scUi.boxes.get(key), mine = x.tid || key;  // ORCH-4701: the words typed are the ticket's one draft (onechat.js)
  if (was) {
    const f = was.scComposer?.field, words = liveMsgDraft.get(mine) || '';
    if (f && f !== document.activeElement && f.value !== words) f.value = words;
    scStops();
    return was;
  }
  const root = h('div', {className:'live-msg composer-pill', 'data-key':'space-msg-' + x.s + '-' + i, 'data-toast-clear':''});
  const box = typeof FEEDBACK_BOX === 'object' ? FEEDBACK_BOX : {};
  const composer = window.UI.composer(root, {...box, voice:false, layout:'row', interrupt:false, enterSends:true, optimistic:true, sendingText:'',
    label:'Message to ' + label, placeholder:x.s === 'lead' ? 'Tell the lead helper what you need' : 'Message the helper on ' + (x.key || 'this ticket'),
    attachLabel:'Add files', sendStyle:'outline', sendLabel:'Send', maxLength:SC_TEXT_MAX, emptyError:'Write something or add a file.', dropLabel:'Drop to add to the message',
    draft:liveMsgDraft.get(mine) || '', onDraft:v => oneDraft(mine, v, root.scComposer?.field || null),
    fieldAttrs:{'data-sc-text':x.s, 'data-live-msg-text':mine}, sendAttrs:{'data-key':'space-msg-send'},
    onStop:x.tid ? async () => { const r = await window.boxStop(x.tid); await spaceLoad(sid, true); return r; } : null,
    onSend:message => scSend(sid, x.s, message)});
  root.scComposer = composer; root.scWrites = !x.tid ? null : x.s === 'lead' ? () => scLead(spUi.data.get(sid)).working === true : () => !!window.boxWriting?.(x.tid);
  scUi.boxes.set(key, root);
  scStops();
  return root;
}
// ORCH-6911: Stop in place of Send while the pane's helper writes (the lead is in no session list: its state says it).
function scStops() { for (const root of scUi.boxes.values()) if (root.scWrites) root.scComposer?.writing?.(root.scWrites()); }
async function scSend(sid, s, message) {
  const d = spUi.data.get(sid), x = d && scSessOf(d, s);
  if (!x) return {ok:false, text:'This helper is no longer in the space.'};
  if (s !== 'lead') {  // a ticket's helper: the ticket's own send (files on the ticket; a stopped one starts and reads it)
    const r = await ticketTalkSend(x.tid, message);
    if (r.ok) scSaid(x.tid, r.said || message.text);
    spaceLoad(sid, true);
    return r.ok ? {ok:true, text:''} : r;
  }
  let lead = scLead(d);
  if (!lead.id) {  // the lead's ticket is made by its first start; the message then waits in its input
    const r = await act('space.lead', {space:sid, cmd:'start'});
    if (!r.ok) return {ok:false, text:r.text || 'The lead helper could not start. Try again.'};
    await spaceLoad(sid, true);
    lead = scLead(spUi.data.get(sid));
    if (!lead.id) return {ok:false, text:'The lead helper is starting. Send it again in a moment.'};
  }
  const r = await liveSessionSend({id:lead.id}, message);
  if (!r.ok) return r;
  scSaid(lead.id, r.said || message.text);
  if (!lead.running) {
    const go = await act('space.lead', {space:sid, cmd:'start'});
    if (!go.ok) { spaceLoad(sid, true); return {ok:true, text:'Saved for the lead helper. It reads it when it starts.'}; }
  }
  spaceLoad(sid, true);
  return {ok:true, text:''};
}

// the message shows in the chat at once as Sent (orch's own list takes over on the next read)
function scSaid(tid, text) {
  if (typeof liveChatNote === 'function') liveChatNote(tid, text, {done:true});
  document.querySelectorAll('.space-chat-area [data-live-chat]').forEach(b => { if (b.dataset.liveChat === tid && typeof liveChatFill === 'function') liveChatFill(b); });
}

// ---- report cards in the lead's chat (the rows liveChatModel makes of the lead's report lines)
const scHooks = typeof window === 'object' ? window : {};
scHooks.liveExtraTicket = id => scUi.leads.get(id)?.lead?.ticket || null;
scHooks.liveReportSig = r => { const c = scUi.cards.get(r.report?.id); return c ? [c.ticket?.status, c.question?.answered, c.question?.answer].join(':') : ''; };
const SC_EVENT = {asked:'Asks you', finished:'Done'};
scHooks.liveReportRow = (r, tid) => {
  const c = scUi.cards.get(r.report?.id) || {id:r.report?.id, event:r.report?.event, text:r.text, ticket:ticketOf(r.report?.ticket) || null, question:null};
  const t = c.ticket, q = c.question, open = !!q && !q.answered, stamp = typeof time === 'function' ? time(r.at) : '';
  const chip = open ? h('span', {className:'chip warning'}, SC_EVENT.asked) : t?.status === 'review' ? h('span', {className:'chip'}, 'In Review') : t?.status === 'done' ? h('span', {className:'chip success'}, 'Done') : null;
  const choose = open ? scArr(q.options).map(o => h('button', {type:'button', className:'btn sm ' + (o === q.recommended ? 'primary' : 'outline'),
    'data-sc-act':'answer', 'data-sc-ticket':t.id, 'data-sc-q':q.id, 'data-answer':o, 'data-space':c.space || ''}, o)) : [];
  return h('div', {className:'live-chat-msg', 'data-w':'h', 'data-key':'report-' + c.id},
    h('span', {className:'meta'}, 'Helper' + (t?.key ? ' on ' + t.key : '') + ' reports back' + (stamp ? ' · ' + stamp : '')),
    h('article', {className:'report-card', 'data-asks':open ? '' : null, 'data-key':'report-card-' + c.id},
      h('div', {className:'report-card-h'}, t?.key ? h('span', {className:'key'}, t.key) : null, h('strong', {}, t ? clean(t.title) : ''), chip),
      scSame(q ? q.text : c.text, t?.title) ? null : h('p', {className:'report-card-q'}, q ? clean(q.text) : c.text),
      q && q.answered ? h('p', {className:'meta'}, 'Answered: ' + String(q.answer)) : null,
      h('div', {className:'row'}, ...choose, h('span', {className:'grow'}), t ? h('a', {className:'btn ghost sm', href:href(t.id)}, 'Open') : null)));
};
// the question says nothing more than the title above it: it is left out (the card does not say it twice)
const scSame = (a, b) => { const k = v => String(v || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim(); return !!k(a) && k(a) === k(b); };
async function scAnswer(b) {
  const tid = b.dataset.scTicket, qid = b.dataset.scQ, q = scArr(ticketOf(tid)?.questions).find(x => x.id === qid);
  if (!q) { window.orch.toast('This question is no longer open. Open the ticket to see it.', 'error'); return; }
  b.closest('.report-card')?.querySelectorAll('button').forEach(x => { x.disabled = true; });
  const r = await act('answer', {ticket:tid, question:qid, digest:q.digest, answer:b.dataset.answer});
  if (!r.ok) { window.orch.toast(r.text || 'The answer did not go. Try again.', 'error'); b.closest('.report-card')?.querySelectorAll('button').forEach(x => { x.disabled = false; }); return; }
  window.orch.toast('Answered: ' + b.dataset.answer, 'ok', undefined, {name:b.dataset.answer});
  if (b.dataset.space) spaceLoad(b.dataset.space, true);
}

// ---- clicks
async function scStart(sid, s, btn) {
  if (btn) btn.disabled = true;
  const starter = window.UI?.startStarter;
  const r = await (starter ? starter.start(s, [['run.start', {ticket:s}]], startSend) : act('run.start', {ticket:s}));
  if (btn) btn.disabled = false;
  if (r?.queued) window.orch.toast('The ticket waits in line for a free helper place.', 'info');
  else if (r && !r.ok && !r.again) window.orch.toast(r.text || 'The helper did not start. Try again.', 'error');
  spaceLoad(sid, true);
}
if (typeof document === 'object' && !(typeof module === 'object' && module.exports)) {
  document.addEventListener('click', async e => {
    const b = e.target.closest?.('[data-sc-act]');
    if (!b) return;
    const sid = b.closest('[data-sc-space]')?.dataset.scSpace || b.closest('[data-space-chat]')?.dataset.spaceChat || b.dataset.space;
    if (!sid) return;
    const a = b.dataset.scAct, i = Number(b.dataset.pane), L = scRead(sid);
    if (a === 'answer') return scAnswer(b);
    if (a === 'swap') { const n = scShown(L); L.panes = [...L.panes.slice(0, n).reverse(), ...L.panes.slice(n)]; }
    else if (a === 'one') L.one = !L.one;
    else if (a === 'add') { const cur = L.panes.slice(0, scShown(L)).map(p => p.s), next = scSessions(spUi.data.get(sid)).find(o => !o.start && !cur.includes(o.s)); L.panes.splice(scShown(L), 0, {s:next ? next.s : 'lead', v:'chat'}); L.one = false; }
    else if (a === 'close' && L.panes.length > 1) L.panes.splice(i, 1);
    else if (a === 'view' && L.panes[i]) L.panes[i].v = b.dataset.view === 'term' ? 'term' : 'chat';
    else if (a === 'pick' && L.panes[i]) {
      b.closest('details')?.removeAttribute('open');
      L.panes[i].s = b.dataset.s;
      const x = scSessOf(spUi.data.get(sid), b.dataset.s);
      if (x?.start) { scWrite(sid, L); scRedraw(sid); return scStart(sid, b.dataset.s, null); }
    } else if (a === 'start') return scStart(sid, b.dataset.s, b);
    else if (a === 'lead-start') {
      b.disabled = true;
      const r = await act('space.lead', {space:sid, cmd:'start'});
      b.disabled = false;
      if (!r.ok) window.orch.toast(r.text || 'The lead helper did not start. Try again.', 'error');
      spaceLoad(sid, true);
      return;
    } else return;
    scWrite(sid, L);
    scRedraw(sid);
  });
  // a pane with a message box takes files dropped anywhere on it
  document.addEventListener('dragover', e => { if ([...(e.dataTransfer?.types || [])].includes('Files') && e.target.closest?.('.space-chat-area .pane')?.querySelector('.live-msg')) e.preventDefault(); });
  document.addEventListener('drop', e => {
    const pane = e.target.closest?.('.space-chat-area .pane'), msg = pane?.querySelector('.live-msg');
    if (!msg || e.defaultPrevented || !e.dataTransfer?.files?.length) return;
    e.preventDefault();
    msg.scComposer?.add(e.dataTransfer.files);
  });
  window.addEventListener('orch:live-sessions', scStops);
  // the number of panes follows the width (a phone, a tablet and half a window show one)
  let scWas = 0;
  window.addEventListener('resize', () => { const m = scMost(); if (m !== scWas) { scWas = m; for (const sid of scUi.mounted.keys()) scRedraw(sid); } });
}
if (typeof module === 'object' && module.exports) module.exports = {scClean, scFresh, scSessions, scShown};
