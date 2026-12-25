/* ORCH-4228 drafts: Spaces on the iPhone. Shared demo data and pieces for drafts a, b and c.
   Looks come from ../phone/phone.css; only what is new sits in draft.css. Demo data only, no network.
   The phone gets only Space names, icon, goal, counts and chat lines (plus open questions): no files, notes or to-do lists. */
window.S = (function () {
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

const P = {
  back: '<path d="M15 4l-8 8 8 8"/>',
  next: '<path d="M9 5l7 7-7 7"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
  send: '<path d="M4 12l16-8-6 16-3-6z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
  checks: '<path d="M2 12.5l4.5 4.5L15 8"/><path d="M11 16l1.5 1.5L22 8"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  undo: '<path d="M8 5L4 9l4 4"/><path d="M4 9h10a5 5 0 0 1 0 10h-3"/>',
  chats: '<path d="M4 6a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2H9l-4 3v-3.5A2 2 0 0 1 4 11z"/><path d="M19 9a2 2 0 0 1 1.5 2v4a2 2 0 0 1-1 1.7V20l-3.5-3H12"/>',
  offline: '<path d="M4 4l16 16M2.5 9a14 14 0 0 1 4-2.6M10 5.2A14 14 0 0 1 21.5 9M6 12.5a8.5 8.5 0 0 1 3-1.9M14 10.4a8.500 8.500 0 0 1 4 2.100M9.500 16a3.600 3.600 0 0 1 5 0"/><path d="M12 19.500v.2"/>'
};
const ic = (n, c = '') => `<svg class="ic ${c}" viewBox="0 0 24 24" aria-hidden="true">${P[n]}</svg>`;

/* ---------- demo data ---------- */
const WS = [
  { id: 'fern', name: 'Fernscout', ini: 'F', hue: 'b', time: '11:05', chats: [
    { key: 'FERN-12', title: 'Map of the Alpstein', st: 'work', stw: 'Helper is working', pv: 'The winter paths are drawn in. Checking the legend now.', time: '10:12' },
    { key: 'FERN-9', title: 'Newsletter for January', st: 'done', stw: 'Finished', pv: 'The newsletter is ready to read.', time: 'Yesterday' }] },
  { id: 'orch', name: 'ORCH Development', ini: 'OD', hue: 'a', time: '10:48', chats: [
    { key: 'ORCH-2516', title: 'iPhone app redo', st: 'ask', stw: 'Waiting for your answer', pv: 'Keep search at the top of the Workspaces list?', time: '10:31' },
    { key: 'ORCH-2301', title: 'Nightly report', st: 'done', stw: 'Finished', pv: '37 tickets were accepted for you since yesterday.', time: '07:00' }] },
  { id: 'pers', name: 'Personal', ini: 'P', hue: 'e', time: 'Mon', chats: [
    { key: 'ME-4', title: 'Tax papers 2026', st: 'done', stw: 'Finished', pv: 'All 14 papers are sorted by month.', time: 'Mon' }] },
  { id: 'huber', name: 'Bakery Huber', ini: 'BH', hue: 'd', time: 'Yesterday', offline: '08:12', chats: [
    { key: 'BH-3', title: 'Opening hours on the website', st: 'done', stw: 'Finished', pv: 'The new hours are on the website.', time: 'Tue' }] }
];
const SPACES = [
  { id: 'winter', ws: 'fern', name: 'Winter launch', icon: '🎿', hue: 'b', goal: 'Winter tours bookable in the shop by 15 January', ends: '15 Jan', open: 9, done: 5, working: 3, lead: 'working', time: '11:05', msgs: [
    { k: 'day', text: 'Today' },
    { k: 'lead', time: '09:02', text: 'Good morning. Where we are today: 3 of 5 winter tours are in the shop, with prices in German and English. 3 helpers are working.' },
    { k: 'report', tag: 'Finished', key: 'FERN-31', title: 'Price page in English', time: '09:40', text: 'The English price page is ready in the preview. All 5 tours have a price.' },
    { k: 'q', q: 'q1' },
    { k: 'me', time: '10:52', tick: 'read', text: 'Can you also make the picture page work without internet, for the screen in the shop?' },
    { k: 'lead', time: '10:53', text: 'Yes. It is small. I send a helper on it as soon as the upload is done.' },
    { k: 'report', tag: 'Finished', key: 'FERN-36', title: 'Picture page without internet', time: '11:04', text: 'It is finished and in Review (4 of 4 steps done).' },
    { k: 'q', q: 'q2' },
    { k: 'working', text: 'Lead helper is working…' }] },
  { id: 'camp', ws: 'fern', name: 'Summer camp 2027', icon: '⛺', hue: 'e', goal: 'One week in Braunwald for 40 children, sold out by May', ends: '12 Jul', open: 5, done: 1, working: 1, lead: 'idle', time: '09:15', msgs: [] },
  { id: 'app', ws: 'orch', name: 'Phone app 2.0', icon: '📱', hue: 'a', goal: 'Spaces, voice and search in the iPhone app before spring', ends: '31 Mar', open: 8, done: 15, working: 2, lead: 'working', time: '10:48', msgs: [
    { k: 'day', text: 'Today' },
    { k: 'lead', time: '10:20', text: 'Two helpers are on the voice messages. Search is next, I start it when one of them is free.' },
    { k: 'report', tag: 'Finished', key: 'ORCH-4190', title: 'Voice messages play in the chat', time: '10:48', text: 'Play, pause and the written text work on the phone.' }] },
  { id: 'trip', ws: 'pers', name: 'World Trip 2027', icon: '🌍', hue: 'c', goal: 'Six months around the world, leaving on 1 March', ends: '1 Mar', open: 0, done: 0, working: 0, lead: 'idle', time: '', msgs: [] },
  { id: 'wengen', ws: 'huber', name: 'Second shop in Wengen', icon: '🥐', hue: 'd', goal: 'Open the second shop on 1 February', ends: '1 Feb', open: 3, done: 6, working: 0, lead: 'idle', time: 'Yesterday', msgs: [
    { k: 'day', text: 'Yesterday' },
    { k: 'lead', time: '16:20', text: 'The rent contract is checked and the sign is ordered. The oven is the last open thing before the opening.' },
    { k: 'q', q: 'q4' },
    { k: 'day', text: 'Today' },
    { k: 'me', time: '08:30', tick: 'wait', text: 'Please ask the electrician for a date in January.' }] }
];
const QS = {
  q1: { space: 'winter', ws: 'fern', key: 'FERN-34', title: 'Payments in the shop', time: '10:42', text: 'Which way to pay goes in first? Twint is what Swiss shops expect, Stripe is faster to build.', opts: ['Twint first', 'Stripe first'] },
  q2: { space: 'winter', ws: 'fern', key: 'FERN-37', title: 'Launch mail', time: '11:05', text: 'Send the launch mail to all 1,240 customers on 10 January?', opts: ['Yes', 'No'] },
  q3: { space: 'camp', ws: 'fern', key: 'FERN-41', title: 'Camp flyer', time: '09:15', text: 'Print the flyer in German only, or in German and French?', opts: ['German only', 'German and French'] },
  q4: { space: 'wengen', ws: 'huber', key: 'BH-7', title: 'Oven for Wengen', time: '16:31', text: 'Order the bigger oven for CHF 4,800?', opts: ['Yes', 'No'] },
  q5: { space: null, ws: 'orch', key: 'ORCH-2516', title: 'iPhone app redo', time: '10:31', text: 'Keep search at the top of the Workspaces list?', opts: ['Yes', 'No'] }
};

Object.keys(QS).forEach(id => { QS[id].id = id; });
const state = { ans: {}, reply: null };
let cfg = {}, timers = [];
const ws = id => WS.find(w => w.id === id) || WS[0];
const space = id => SPACES.find(s => s.id === id) || SPACES[0];
const spacesOf = id => SPACES.filter(s => s.ws === id);
const open = f => Object.keys(QS).filter(id => !state.ans[id] && (!f || f(QS[id])));
const openOf = sid => open(q => q.space === sid);
const openWs = wid => open(q => q.ws === wid);
const waiting = n => `${n} waiting`;
const now = () => '9:41';

/* ---------- pieces ---------- */
const av = (w, cls = '') => `<span class="w-av w-hue-${w.hue} ${cls}">${esc(w.ini)}</span>`;
const sav = (s, cls = '') => `<span class="w-av s-av w-hue-${s.hue} ${cls} ${ws(s.ws).offline ? 'w-off' : ''}" aria-hidden="true">${s.icon}</span>`;
const backLink = (href, label = '') => `<a class="w-back" href="${href}" aria-label="Back">${ic('back')}${label ? `<span>${esc(label)}</span>` : ''}</a>`;
const tick = t => t === 'read' ? `<span class="w-tk w-read" aria-label="Read">${ic('checks')}</span>` : t === 'sent' ? `<span class="w-tk" aria-label="Sent">${ic('check')}</span>` : t === 'wait' ? `<span class="w-tk" aria-label="Waiting to send">${ic('clock')}</span>` : '';
const facts = s => [s.ends ? 'Ends ' + s.ends : '', s.open ? s.open + ' open' : '', s.done ? s.done + ' done' : '', s.working ? (s.working === 1 ? '1 helper working' : s.working + ' helpers working') : ''].filter(Boolean);
function leadLine(s) {
  if (ws(s.ws).offline) return 'Computer not reachable';
  if (!s.lead) return 'No lead helper yet';
  return s.msgs.some(m => m.k === 'working') ? 'Lead helper · <span class="w-typing">working…</span>' : 'Lead helper';
}
function lastLine(s) {
  for (let i = s.msgs.length - 1; i >= 0; i--) {
    const m = s.msgs[i];
    if (m.k === 'lead') return 'Lead helper: ' + esc(m.text);
    if (m.k === 'me') return tick(m.tick) + esc(m.text);
    if (m.k === 'report') return `${esc(m.tag)}: ${esc(m.title)}`;
    if (m.k === 'q') return state.ans[m.q] ? tick('read') + esc(state.ans[m.q].text || 'Discarded') : esc(QS[m.q].text);
  }
  return s.lead ? 'Nothing said yet' : 'No lead helper yet';
}
const banner = (w, chat) => w.offline ? `<div class="w-banner">${ic('offline')}<span><b>Computer not reachable</b> since ${w.offline}. ${chat ? 'Your messages and answers wait here and send by themselves when it is back.' : 'You can read everything. New messages wait here and send when it is back.'}</span></div>` : '';

function tabs(on) {
  const list = cfg.tabs || [['needs', '#/needs', 'Needs you', () => open().length], ['home', '#/', 'Workspaces'], ['inbox', '#/inbox', 'Inbox']];
  return `<nav class="w-tabs ${list.length > 3 ? 's-tabs4' : ''}">${list.map(([id, href, label, n]) => `<a href="${href}" class="${on === id ? 'on' : ''}">${label}${n && n() ? `<span class="w-ub">${n()}</span>` : ''}</a>`).join('')}</nav>`;
}

/* a question as a Needs you card (same card as the Needs you screen of the phone mockup) */
function needCard(id, o = {}) {
  const q = QS[id], s = q.space && space(q.space), href = cfg.qHref(q), own = cfg.replyHref(q);
  const where = o.inSpace ? q.key : [ws(q.ws).name, s ? s.name : q.key].join(' · ');
  return `<div class="w-card w-need w-holds"><a href="${href}"><small class="w-warn">Question · ${esc(where)}</small><b>${esc(q.title)}</b></a><p>${esc(q.text)}</p><div class="w-needbtns">${q.opts.map((l, i) => `<button class="w-btn ${i ? 'w-ghost' : ''}" data-act="ans" data-q="${id}" data-i="${i}">${esc(l)}</button>`).join('')}</div><div class="w-needfoot">${own ? `<a href="${own}">Write your own</a>` : ''}<button data-act="discard" data-q="${id}">Discard</button><time>${q.time}</time></div></div>`;
}
const needList = (ids, empty, o) => ids.length ? ids.map(id => needCard(id, o)).join('') : `<p class="w-foot">${empty}</p>`;

/* ---------- the Space's one chat ---------- */
function qBubble(id) {
  const q = QS[id], a = state.ans[id];
  const body = a ? `<div class="w-qdone">${ic('check')}<span>${a.discard ? 'You discarded this question' : `You answered: <b>${esc(a.text)}</b>`} · ${a.wait ? 'Waiting to send' : 'Sent'}</span><button data-act="undo" data-q="${id}">${ic('undo')}Undo</button></div>`
    : `<div class="w-qopts w-two">${q.opts.map((l, i) => `<button class="w-qb ${i ? '' : 'w-prim'}" data-act="ans" data-q="${id}" data-i="${i}">${esc(l)}</button>`).join('')}</div><div class="w-qopts w-two"><button class="w-qb w-qno" data-act="reply" data-q="${id}">Write your own</button><button class="w-qb w-qno" data-act="discard" data-q="${id}">Discard</button></div>`;
  let h = `<div class="w-m in tail" data-q="${id}"><div class="w-bb w-q"><span class="w-qtag">Question</span><div class="w-nm s-from">${q.key} · ${esc(q.title)}</div><p>${esc(q.text)}</p><span class="w-mt">${q.time}</span>${body}</div></div>`;
  if (a && !a.discard) h += `<div class="w-m out tail"><div class="w-bb"><div class="w-quote"><b>${q.key}</b><span>${esc(q.text)}</span></div><p>${esc(a.text)}</p><span class="w-mt">${a.time}${tick(a.wait ? 'wait' : 'read')}</span></div></div>`;
  return h;
}
function msgHTML(s, m, i) {
  if (m.k === 'day') return `<div class="w-day"><span>${m.text}</span></div>`;
  if (m.k === 'working') return `<div class="w-m in"><div class="w-bb w-wk"><span class="w-dots"><i></i><i></i><i></i></span><span>${esc(m.text)}</span></div></div>`;
  if (m.k === 'q') return qBubble(m.q);
  if (m.k === 'report') return `<div class="w-m in tail"><div class="w-bb s-rep"><span class="w-qtag ${m.tag === 'Finished' ? 'w-qfin' : ''}">${m.tag === 'Finished' ? ic('check') : ''}${esc(m.tag)}</span><div class="w-nm s-from">${m.key} · ${esc(m.title)}</div><p>${esc(m.text)}</p><span class="w-mt">${m.time}</span></div></div>`;
  const out = m.k === 'me', n = s.msgs[i + 1], tail = !n || n.k !== m.k ? 'tail' : '';
  return `<div class="w-m ${out ? 'out' : 'in'} ${tail}"><div class="w-bb"><p>${esc(m.text)}</p><span class="w-mt">${m.time}${out ? tick(m.tick) : ''}</span></div>${out && m.tick === 'wait' ? `<div class="w-after">${ic('clock', 'w-pi')}Waiting to send</div>` : ''}</div>`;
}
function thread(s) {
  if (!s.msgs.length) {
    const t = s.lead ? ['Nothing said yet', 'Tell the lead helper what you need. It keeps this one chat for the whole Space.']
      : ['No lead helper yet', 'Start the lead helper of this Space on your computer. Then you can talk to it here.'];
    return `<div class="w-body" id="thread"><div class="w-empty">${sav(s, 'xl')}<h2>${t[0]}</h2><p>${t[1]}</p></div></div>`;
  }
  return `<div class="w-body w-wall" id="thread">${s.msgs.map((m, i) => msgHTML(s, m, i)).join('')}</div>`;
}
function composer(s) {
  if (!s.lead) return '';
  const r = state.reply && QS[state.reply].space === s.id && !state.ans[state.reply] ? state.reply : null;
  const bar = r ? `<div class="w-reply"><div class="w-quote"><span><b>Answering:</b> ${esc(QS[r].text)}</span></div><button data-act="noreply" aria-label="Cancel">${ic('x')}</button></div>` : '';
  return `${bar}<footer class="w-cp"><label class="w-cpf"><input id="msg" type="text" data-space="${s.id}" placeholder="${r ? 'Type your answer' : 'Tell the lead helper what you need'}" aria-label="Message" autocomplete="off"></label><button class="w-cpb w-cpsend" id="sendbtn" data-act="send" aria-label="Voice message">${ic('mic')}</button></footer>`;
}
const chatHead = (s, back, label, idHref) => `<header class="w-cb">${backLink(back, label)}<${idHref ? `a href="${idHref}" aria-label="About this Space"` : 'div'} class="w-cbid">${sav(s, 'sm')}<span><b>${esc(s.name)}</b><small>${leadLine(s)}</small></span></${idHref ? 'a' : 'div'}></header>`;

/* ---------- screens every draft has ---------- */
function scrHome() {
  const rows = WS.map(w => {
    const n = openWs(w.id).length, c = w.chats[0];
    const pv = w.offline ? `<span class="w-warn">${ic('offline', 'w-pi')}Computer not reachable</span><br><span class="w-who">${esc(c.title)}</span>` : cfg.wsPreview ? cfg.wsPreview(w) : `<span class="w-who">${esc(c.title)}:</span> ${esc(c.pv)}`;
    return `<a class="w-row" href="#/ws/${w.id}">${av(w, w.offline ? 'w-off' : '')}<span class="w-rc"><span class="w-r1"><b>${esc(w.name)}</b><time class="${n ? 'hot' : ''}">${w.time}</time></span><span class="w-r2"><span class="w-pv">${pv}</span>${n ? `<span class="w-ub">${n}</span>` : ''}</span></span></a>`;
  }).join('');
  return `<div class="w-scr"><header class="w-nb"><div class="w-nbrow"></div><h1 class="w-lt">Workspaces</h1></header><div class="w-body"><div class="w-list">${rows}</div></div>${tabs('home')}</div>`;
}
function scrWs(id, o = {}) {
  const w = ws(id);
  const rows = w.chats.map(c => `<button class="w-row" data-act="toast" data-msg="Ticket chats stay as they are today."><span class="w-av w-hue-${w.hue}">${esc(c.title[0])}</span><span class="w-rc"><span class="w-r1"><b>${esc(c.title)}</b><time>${c.time}</time></span><span class="w-r15"><span class="w-key">${c.key}</span><span class="w-st w-st-${c.st}">${c.stw}</span></span><span class="w-r2"><span class="w-pv one">${esc(c.pv)}</span></span></span></button>`).join('');
  return `<div class="w-scr"><header class="w-nb"><div class="w-nbrow">${backLink('#/', 'Workspaces')}</div><h1 class="w-lt">${esc(w.name)}</h1></header>
  <div class="w-body">${banner(w)}${o.top || ''}<div class="w-list">${o.pinned || ''}${rows}</div></div></div>`;
}
function scrNeeds() {
  const ids = open();
  return `<div class="w-scr"><header class="w-nb"><div class="w-nbrow"></div><h1 class="w-lt">Needs you</h1></header><div class="w-body">${ids.length ? '<h3 class="w-needh">Holds up work</h3>' : ''}${needList(ids, 'Nothing needs you.')}</div>${tabs('needs')}</div>`;
}
const scrInbox = () => `<div class="w-scr"><header class="w-nb"><div class="w-nbrow"></div><h1 class="w-lt">Inbox</h1></header><div class="w-body"><p class="w-foot">Nothing waits in the Inbox.</p></div>${tabs('inbox')}</div>`;

/* ---------- router ---------- */
function parse() {
  const h = location.hash.replace(/^#\/?/, ''), i = h.indexOf('?');
  return { seg: (i < 0 ? h : h.slice(0, i)).split('/').filter(Boolean).map(decodeURIComponent), q: new URLSearchParams(i < 0 ? '' : h.slice(i + 1)) };
}
function render(keep) {
  const app = $('#app'), r = parse();
  const old = $('#thread', app), oldTop = keep && old ? old.scrollTop : null, draft = keep && $('#msg') ? $('#msg').value : '';
  if (!keep) state.reply = r.q.get('reply') && QS[r.q.get('reply')] ? r.q.get('reply') : null;
  let html = cfg.route(r.seg, r.q);
  if (html == null) html = r.seg[0] === 'needs' ? scrNeeds() : r.seg[0] === 'inbox' ? scrInbox() : r.seg[0] === 'ws' ? scrWs(r.seg[1]) : scrHome();
  app.innerHTML = html;
  const t = $('#thread', app);
  if (t) t.scrollTop = oldTop !== null ? oldTop : r.q.get('at') === 'top' ? 0 : t.scrollHeight;
  if (draft && $('#msg')) { $('#msg').value = draft; syncSend(); }
  if (state.reply && $('#msg') && !keep) $('#msg').focus({ preventScroll: true });
  drawIndex();
}
function drawIndex() {
  const ix = $('#ix'), cur = location.hash || '#/';
  if (!ix) return;
  ix.innerHTML = `<p class="w-ixk">ORCH-4228 · DRAFT ${cfg.letter}</p><h2>${esc(cfg.title)}</h2><p class="w-ixp">${esc(cfg.intro)} Demo data, everything clickable.</p><div><a href="../index.html">All three drafts</a></div>` +
    cfg.index.map(g => `<h3>${g[0]}</h3><div>${g[1].map(s => `<a href="${s[1]}" class="${s[1] === cur ? 'on' : ''}">${s[0]}</a>`).join('')}</div>`).join('');
}
function syncSend() {
  const b = $('#sendbtn'), v = $('#msg');
  if (!b || !v) return;
  const on = v.value.trim().length > 0;
  b.classList.toggle('on', on);
  b.innerHTML = ic(on ? 'send' : 'mic');
  b.setAttribute('aria-label', on ? 'Send' : 'Voice message');
}
function toast(msg) {
  let t = $('#w-toast');
  if (!t) { t = document.createElement('div'); t.id = 'w-toast'; t.className = 'w-toast'; t.setAttribute('role', 'status'); $('#phone').appendChild(t); }
  t.textContent = msg; t.classList.add('on');
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('on'), 2200);
}

/* ---------- what a tap does ---------- */
function answer(id, text, discard) {
  const off = !!ws(QS[id].ws).offline;
  state.ans[id] = { text, discard, time: now(), wait: off };
  if (state.reply === id) state.reply = null;
  toast(discard ? 'Question discarded' : off ? 'Your answer waits here until the computer is back' : 'Answer sent');
}
function send() {
  const inp = $('#msg'), text = inp ? inp.value.trim() : '';
  if (!text) return toast('Hold to talk. Voice is not part of this draft.');
  const s = space(inp.dataset.space), off = !!ws(s.ws).offline;
  inp.value = '';
  if (state.reply && QS[state.reply].space === s.id) { answer(state.reply, text); return render(true), scrollEnd(); }
  const m = { k: 'me', text, time: now(), tick: off ? 'wait' : 'sent' };
  if (!s.msgs.length) s.msgs.push({ k: 'day', text: 'Today' });
  const i = s.msgs.findIndex(x => x.k === 'working');
  if (i >= 0) s.msgs.splice(i, 0, m); else s.msgs.push(m);
  s.time = now();
  render(true); scrollEnd();
  if (off) return;
  const again = () => { if ($('#msg') && $('#msg').dataset.space === s.id) { render(true); scrollEnd(); } };
  timers.push(setTimeout(() => { m.tick = 'read'; if (i < 0) s.msgs.push({ k: 'working', text: 'Lead helper is thinking…', mine: true }); again(); }, 800));
  timers.push(setTimeout(() => {
    const reply = { k: 'lead', time: now(), text: 'Got it. I look into it and tell you here what I found.' };
    const j = s.msgs.findIndex(x => x.k === 'working');
    if (j >= 0 && s.msgs[j].mine) s.msgs.splice(j, 1, reply); else if (j >= 0) s.msgs.splice(j, 0, reply); else s.msgs.push(reply);
    again();
  }, 2600));
}
function scrollEnd() { const t = $('#thread'); if (t) t.scrollTop = t.scrollHeight; }

function start(c) {
  cfg = c;
  if (new URLSearchParams(location.search).has('phone')) document.body.classList.add('phone-only');
  document.addEventListener('click', e => {
    const el = e.target.closest('[data-act]');
    if (!el) return;
    const act = el.dataset.act, id = el.dataset.q;
    if (act === 'ans') { answer(id, QS[id].opts[+el.dataset.i]); render(true); }
    else if (act === 'discard') { answer(id, '', true); render(true); }
    else if (act === 'undo') { delete state.ans[id]; toast('Taken back'); render(true); }
    else if (act === 'reply') { state.reply = id; render(true); $('#msg') && $('#msg').focus({ preventScroll: true }); }
    else if (act === 'noreply') { state.reply = null; render(true); }
    else if (act === 'send') send();
    else if (act === 'toast') toast(el.dataset.msg);
    else if (act === 'go') location.hash = el.dataset.href;
  });
  document.addEventListener('input', e => { if (e.target.id === 'msg') syncSend(); });
  document.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.id === 'msg') { e.preventDefault(); send(); } });
  window.addEventListener('hashchange', () => render(false));
  render(false);
}

return { start, esc, ic, WS, SPACES, QS, state, ws, space, spacesOf, open, openOf, openWs, waiting, av, sav, backLink, facts, leadLine, lastLine, banner, tabs, needCard, needList, thread, composer, chatHead, scrWs, toast };
})();
