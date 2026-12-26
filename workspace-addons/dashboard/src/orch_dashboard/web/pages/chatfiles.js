'use strict';
// Files and links of a chat (ORCH-4589, the owner's pick: draft E of ORCH-4569, round 6 point 16, screens e-files
// and e-work). "Files and links" in the chat's top line with a count opens a panel:
//   - Key files: what the helper changed or made first, then what it read, and the files of the chat's messages;
//     a plain name first, the folder in grey with what happened ("Changed · 3 lines"); a changed file has
//     See change. Each opens big (pictures, sound, video, PDF, text, documents, tables: the master viewers).
//   - Pages: a page the helper made as a file, shown in a frame that runs no script; a page it serves on the workspace's
//     computer (http://127.0.0.1:<port>) opens in a new tab only when the dashboard is open on that same computer.
//     Elsewhere that address means the viewer's own device, so it is plain text (ORCH-4849, the rule of places.js).
//   - Links: the links of its answers, the web pages it read, its pull requests; title, the real site, one line.
// The panel lies over the chat, beside it from 1600 px, a sheet from below on a phone; it and the terminal
// of ORCH-4586 (pages/chatlive.js: its .chat-term-open and term-close button) take turns. Escape closes the top layer only and focus goes back to where it came from.
// Where it comes from: the chat's messages (state.chat, helperchats.js) and the helper's own saved conversation
// (GET /api/talk/<the chat's ticket>: each step's file, tool and page, secrets hidden by the server). A workspace
// file and a change are read on the click (GET /api/chat-file/<ticket>, only what the session touched). Nothing is
// stored. A step belongs to the chat of the newest message before it: the one chat helper answers one message at a
// time, so the time order says which chat it worked for. Built on chat.js and helperchats.js through their hooks.

const CHF_READ_MAX = 12;   // files it only read, shown before "Show N more"
const CHF_PAGES_MAX = 4;   // pages with a live preview
const CHF_RANK = {read:0, pr:1, link:2, answer:3};  // the order of links: what it read, its pull requests, shared, linked

// ---------------------------------------------------------------- the model (plain data, tests/chat_files.test.js)
const chfMs = at => { const ms = Date.parse(at || ''); return Number.isFinite(ms) ? ms : NaN; };
const chfHttp = u => { try { const x = new URL(String(u || '')); return /^https?:$/.test(x.protocol) ? x : null; } catch { return null; } };
const chfLoop = u => { const x = chfHttp(u); return !!x && /^(127\.0\.0\.1|localhost|\[::1\])$/.test(x.hostname); };
// The same address once: no #part, no "/" at the end, no utm_ parts.
function chfUrlKey(u) {
  const x = chfHttp(u);
  if (!x) return '';
  x.hash = '';
  [...x.searchParams.keys()].filter(k => /^utm_/i.test(k)).forEach(k => x.searchParams.delete(k));
  return x.href.replace(/\/$/, '');
}
// "build-plan_2026-12-20.md" -> "Build plan 2026-12-20": the plain name of a file.
function chfPlain(name) {
  const base = String(name || '').split('/').pop() || '';
  const stem = base.replace(/\.[A-Za-z0-9]{1,8}$/, '') || base;
  const words = stem.replace(/[_.]+/g, ' ').replace(/(?<!\d)-|-(?!\d)/g, ' ').replace(/\s+/g, ' ').trim();
  return words ? words[0].toUpperCase() + words.slice(1) : base;
}
// The kind of a file by its name (the master's own rule when it is loaded: UI.result.kindOf).
const CHF_KINDS = [[/\.(md|markdown)$/i, 'md'], [/\.(txt|log)$/i, 'text'], [/\.(csv|tsv)$/i, 'table'], [/\.html?$/i, 'page'], [/\.pdf$/i, 'pdf'],
  [/\.(png|jpe?g|gif|webp)$/i, 'picture'], [/\.(mp4|webm|mov)$/i, 'video'], [/\.(mp3|wav|m4a|ogg)$/i, 'audio'], [/\.(json|ya?ml|toml)$/i, 'data']];
const chfKindOf = name => {
  const ui = typeof globalThis === 'object' ? globalThis.UI : null;
  if (ui?.result?.kindOf) return ui.result.kindOf(name);
  const hit = CHF_KINDS.find(([re]) => re.test(String(name || '')));
  return hit ? hit[1] : /\.[a-z]{1,6}$/i.test(String(name || '')) ? 'code' : 'file';
};
// Which chat each step and result belongs to: the chat of the newest message at or before it.
function chfOwner(marks, at) {
  const t = chfMs(at);
  let who = null;
  for (const m of marks) { if (m.t <= t) who = m.chat; else break; }
  return who;
}
const chfMarks = messages => (Array.isArray(messages) ? messages : [])
  .filter(m => m && typeof m.chat === 'string' && Number.isFinite(chfMs(m.at)))
  .map(m => ({t:chfMs(m.at), chat:m.chat})).sort((a, b) => a.t - b.t);
// Links written in an answer: [title](address) and bare addresses.
// An address may hold one pair of brackets (…/Mercury_(planet)); Markdown stars around a bare one are not part of it.
const CHF_MD_LINK = /\[([^\]\n]{1,200})\]\((https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)/g;
function chfTextLinks(text) {
  const out = [], s = String(text || '');
  for (const m of s.matchAll(CHF_MD_LINK)) out.push({title:m[1], url:m[2]});
  const bare = s.replace(CHF_MD_LINK, ' ');
  for (const m of bare.matchAll(/https?:\/\/(?:[^\s<>"'`()\]}]|\([^\s<>"'`()]*\))+/g)) out.push({title:'', url:m[0].replace(/[.,:;!?*]+$/, '')});
  return out;
}
// Everything of one chat: {files, pages, links}. `messages`: every known helper-chat message ({id, chat, by, at,
// text, files}), `talk`: GET /api/talk, `chat`: the chat's id, `tid`: the chat's ticket.
function chfModel(messages, talk, chat, tid) {
  const marks = chfMarks(messages), mine = at => chfOwner(marks, at) === chat;
  const files = new Map(), pages = new Map(), links = new Map();
  const link = (url, title, line, kind) => {
    const key = chfUrlKey(url), x = chfHttp(url);
    if (!key || chfLoop(url)) return;
    const had = links.get(key);
    if (had) {  // the same address again: the title it had in an answer stays, "it read this page" says more
      if (!had.title && title) had.title = title;
      if (CHF_RANK[kind] < CHF_RANK[had.kind]) { had.kind = kind; had.line = line; }
      return;
    }
    // no title: the plain name of the address's last part ("…/newsletter" -> "Newsletter"), else the site
    const raw = x.pathname.split('/').filter(Boolean).pop() || '';
    let last = raw;
    try { last = decodeURIComponent(raw); } catch { /* a broken %-escape: the part as written */ }
    last = last.slice(0, 80);
    links.set(key, {key, url:x.href, site:x.hostname.replace(/^www\./, ''), title:String(title || '').trim(), name:last ? chfPlain(last) : '', line, kind});
  };
  const ticketFile = (where, name, by, at) => {
    const key = 'tf:' + where + '/' + name;
    if (files.has(key) || pages.has(key)) return;
    const item = {key, name:String(name).split('/').pop(), plain:chfPlain(name), dir:'', how:by === 'you' ? 'added' : 'made', at, ticket:{tid, kind:where, name}, kind:chfKindOf(name)};
    if (item.kind === 'page') pages.set(key, {...item, src:'/view/' + tid + '/' + where + '/' + String(name).split('/').map(encodeURIComponent).join('/')});
    else files.set(key, item);
  };
  // the files of the chat's messages (yours and the helper's): the ticket's own folder
  for (const m of Array.isArray(messages) ? messages : []) {
    if (m?.chat !== chat) continue;
    for (const f of Array.isArray(m.files) ? m.files : []) if (f && typeof f.name === 'string' && f.name && tid) ticketFile('artifacts', f.name, m.by, m.at);
    if (m.by !== 'you') for (const l of chfTextLinks(m.text)) link(l.url, l.title, 'Linked in an answer.', 'answer');
  }
  for (const turn of Array.isArray(talk?.turns) ? talk.turns : []) {
    if (!turn || turn.w !== 'h') continue;
    for (const s of Array.isArray(turn.steps) ? turn.steps : []) {
      if (!s || !mine(s.at) || s.state === 'failed') continue;
      if (s.url) link(s.url, '', 'The helper read this page.', 'read');
      const f = s.file;
      if (!f || typeof f.path !== 'string' || !f.path) continue;
      const tool = String(s.tool || ''), how = tool === 'Write' ? 'made' : /Edit$/.test(tool) ? 'changed' : 'read';
      const key = 'wf:' + (f.key || f.path), had = files.get(key);
      const item = had || {key, name:f.path.split('/').pop(), plain:chfPlain(f.path), dir:f.outside ? '' : f.path.split('/').slice(0, -1).join('/'),
        path:f.path, outside:!!f.outside, locked:!!f.locked, how, lines:0, plus:0, minus:0, changes:[], at:s.at, kind:chfKindOf(f.path)};
      if (had && how !== 'read' && item.how === 'read') item.how = how;
      if (had && how === 'made' && item.how === 'changed') item.how = 'made';
      if (how !== 'read') { item.plus += Math.max(0, Number(s.plus) || 0); item.minus += Math.max(0, Number(s.minus) || 0); item.lines = item.plus; }
      if (s.change && s.id) item.changes.push(s.id);
      item.at = s.at;
      files.set(key, item);
    }
    for (const r of Array.isArray(turn.out) ? turn.out : []) {
      if (!r || !mine(r.at)) continue;
      if (r.kind === 'file' && typeof r.name === 'string') ticketFile(r.where === 'evidence' ? 'evidence' : 'artifacts', r.name, 'helper', r.at);
      else if (r.kind === 'preview' && chfLoop(r.url)) { const k = chfUrlKey(r.url); if (!pages.has(k)) pages.set(k, {key:k, name:chfHttp(r.url).host + chfHttp(r.url).pathname.replace(/\/$/, ''), how:'serves', url:r.url, src:r.url, at:r.at, kind:'page'}); }
      else if (r.kind === 'pr') link(r.url, 'Pull request ' + ((String(r.url).match(/\/(?:pull|issues)\/(\d+)/) || [])[1] ? '#' + String(r.url).match(/\/(?:pull|issues)\/(\d+)/)[1] : ''), 'A pull request the helper opened or named.', 'pr');
      else if (r.kind === 'link') link(r.url, '', 'A link orch made for sharing.', 'link');
    }
  }
  // a web page the helper wrote in the workspace is a page too (its text through the file pass, no script)
  for (const [k, f] of files) if (f.kind === 'page' && f.how !== 'read' && !f.outside) { files.delete(k); pages.set(k, {...f}); }
  const order = {made:0, changed:0, added:1, read:2};
  const list = [...files.values()].filter(f => !(f.outside && f.how === 'read'))
    .sort((a, b) => (order[a.how] - order[b.how]) || (chfMs(b.at) - chfMs(a.at)));
  // links: the pages the helper read first, then its pull requests, links orch made, and the links of its answers
  return {files:list, pages:[...pages.values()].sort((a, b) => chfMs(b.at) - chfMs(a.at)), links:[...links.values()].sort((a, b) => CHF_RANK[a.kind] - CHF_RANK[b.kind])};
}
// Is the dashboard open on the workspace's own computer? (its address is 127.0.0.1 or localhost: places.js isLocal)
const chfHere = origin => globalThis.OrchPlaces?.isLocal(origin) === true;
// The grey line under a file's name: folder · what happened · lines. `here`: chfHere, for a page the helper serves.
function chfMeta(f, here = false) {
  const how = {made:'Made', changed:'Changed', read:'Read', added:'Added by you', serves:here ? 'Shown on this computer' : 'Runs on the workspace\'s computer'}[f.how] || '';
  // a change says what it added and removed (as See change does), a new file how long it is
  const lines = f.how === 'changed' && (f.plus || f.minus) ? '+' + (f.plus || 0) + ' −' + (f.minus || 0)
    : f.lines ? f.lines + (f.lines === 1 ? ' line' : ' lines') : '';
  return [f.outside ? 'Outside this workspace' : f.dir ? f.dir + '/' + f.name : f.name, how, lines, f.locked ? 'Not shown here' : ''].filter(Boolean).join(' · ');
}
// A page the helper serves on an address of the workspace's computer: the dashboard frames only its own pages, so a card
// that opens it, or its address as plain text when the dashboard is open anywhere else.
function chfServedRow(p, origin) {
  const here = chfHere(origin);
  return h('div', {className:'chat-fl-row', 'data-key':'chf-page-' + p.key}, iconEl('page'),
    h('span', {className:'grow chat-fl-t'}, h('span', {className:'truncate'}, clean(p.name)), h('span', {className:'meta'}, clean(chfMeta(p, here))),
      here ? h('a', {className:'btn ghost xs chat-fl-tab', href:p.url, target:'_blank', rel:'noopener noreferrer'}, 'Open in a new tab') : null));
}
const chfCount = m => m.files.length + m.pages.length + m.links.length;

if (typeof module === 'object' && module.exports) {
  module.exports = {chfModel, chfPlain, chfUrlKey, chfTextLinks, chfMeta, chfCount, chfOwner, chfMarks, chfLoop, chfServedRow};
} else if (typeof chatPage === 'function') {
  // --- the page ---
  const chfUi = {open:false, talk:null, key:'', busy:false, all:false, from:null, sheet:null, termWas:false};
  const chfTid = () => { const t = state?.chat?.ticket; return typeof t === 'string' && /^t_[a-z0-9]{6,16}$/.test(t) ? t : ''; };
  const chfOn = () => typeof hcOn === 'function' && hcOn() && !!chfTid() && !snapshot;
  const chfChat = () => typeof hcSelected === 'function' ? hcSelected() : '';
  const chfPhone = () => typeof matchMedia === 'function' && matchMedia('(max-width: 720px)').matches;
  function chfMessages() {
    const seen = new Set(), out = [];
    const add = m => { if (m && typeof m.id === 'string' && !seen.has(m.id)) { seen.add(m.id); out.push(m); } };
    chatObjects(state?.chat?.messages).forEach(add);
    if (typeof hcMessages === 'function') hcMessages(chfChat()).forEach(add);
    return out;
  }
  // The conversation is read once per change of the chat (a new message, the helper starts or stops), never polled.
  function chfLoad() {
    const tid = chfTid(), msgs = chatObjects(state?.chat?.messages);
    const key = tid + '|' + chfChat() + '|' + msgs.length + '|' + (msgs.at(-1)?.at || '') + '|' + !!state?.chat?.running;
    if (!tid || chfUi.busy || key === chfUi.key) return;
    chfUi.busy = true;
    fetch('/api/talk/' + tid, {cache:'no-cache'}).then(r => r.ok ? r.json() : null).catch(() => null).then(d => {
      chfUi.busy = false; chfUi.key = key;
      if (d && Array.isArray(d.turns)) chfUi.talk = d;
      render();
    });
  }
  const chfData = () => chfModel(chfMessages(), chfUi.talk, chfChat(), chfTid());

  // ---- opening big
  async function chfGet(params) {
    try {
      const r = await fetch('/api/chat-file/' + chfTid() + '?' + new URLSearchParams(params), {cache:'no-store'});
      return r.ok ? await r.json() : null;
    } catch { return null; }
  }
  const chfFail = () => window.orch?.toast?.('This file cannot be shown here.', 'error');
  async function chfOpenFile(f, list) {
    if (f.ticket) {
      const tf = list.filter(x => x.ticket).map(x => x.ticket), i = tf.findIndex(x => x.name === f.ticket.name && x.kind === f.ticket.kind);
      if (window.FileViewer?.open) window.FileViewer.open({files:tf, index:Math.max(0, i)});
      return;
    }
    if (f.outside) return chfFail();
    const kind = f.kind;
    if (['picture', 'video', 'audio', 'pdf'].includes(kind)) {
      const src = '/api/chat-file/' + chfTid() + '?' + new URLSearchParams({p:f.path});
      return window.UI?.resultOverlay?.([{type:kind, name:f.name, src, w:'lg'}], 0, {});
    }
    const d = await chfGet({p:f.path});
    if (!d?.found) return chfFail();
    const type = d.kind === 'page' ? 'page' : ['md', 'table', 'code', 'text'].includes(d.kind) ? d.kind : 'text';
    const item = type === 'page' ? {type, name:f.name, src:'/api/chat-file/' + chfTid() + '?' + new URLSearchParams({p:f.path, raw:'1'}), w:'lg'} : {type, name:f.name, text:d.text + (d.cut ? '\n…' : ''), w:'lg'};
    window.UI?.resultOverlay?.([item], 0, {});
  }
  async function chfSeeChange(f) {
    const parts = [];
    for (const id of f.changes.slice(-5)) { const d = await chfGet({s:id}); if (d?.found) parts.push(d.text + (d.cut ? '\n…' : '')); }
    if (!parts.length) return chfFail();
    const diff = parts.join('\n@@\n'), lines = diff.split('\n');
    const add = lines.filter(l => l.startsWith('+')).length, del = lines.filter(l => l.startsWith('-')).length;
    window.UI?.resultOverlay?.([{type:'change', name:'What changed in ' + f.name, files:[[f.path || f.name, add, del]], diff, w:'lg'}], 0, {});
  }
  function chfLinkBig(l, from) {
    const d = h('dialog', {className:'dialog chat-fl-linkd', 'aria-label':l.title || l.name || l.site, 'data-key':'chf-link-big'});
    const copy = h('button', {type:'button', className:'btn outline sm'}, iconEl('copy'), h('span', {}, 'Copy link'));
    copy.addEventListener('click', async () => { if (await window.UI?.copyText?.(l.url)) window.orch?.toast?.('Link copied', 'ok'); else window.UI?.showLink?.(l.url); });
    d.append(h('div', {className:'chat-fl-linkh'}, iconEl('globe'), h('div', {className:'grow'}, h('h2', {}, clean(l.title || l.name || l.site)), h('span', {className:'meta'}, clean(l.site)))),
      h('p', {}, clean(l.line)), h('pre', {className:'code-block chat-fl-addr'}, clean(l.url)),
      h('div', {className:'actions'}, copy, h('a', {className:'btn primary sm', href:l.url, target:'_blank', rel:'noopener noreferrer'}, h('span', {}, 'Open in a new tab'))));
    document.body.append(d);
    d.addEventListener('close', () => { d.remove(); from?.focus?.({preventScroll:true}); });
    d.addEventListener('click', e => { if (e.target === d) d.close(); });
    d.showModal();
  }

  // ---- the panel
  function chfFileRow(f, list) {
    const icon = window.UI?.result?.TYPES?.find(t => t.id === f.kind)?.icon || 'file';
    const main = h('button', {type:'button', className:'chat-fl-main', 'data-key':'chf-file-' + f.key, disabled:(f.outside || f.locked) && !f.ticket},
      iconEl(icon), h('span', {className:'grow chat-fl-t'}, h('span', {className:'truncate'}, clean(f.plain || f.name)), h('span', {className:'meta chat-fl-line'}, clean(chfMeta(f)))));
    main.addEventListener('click', () => chfOpenFile(f, list));
    const see = f.changes?.length && !f.outside ? h('button', {type:'button', className:'btn ghost xs', 'data-key':'chf-change-' + f.key}, 'See change') : null;
    see?.addEventListener('click', () => chfSeeChange(f));
    return h('div', {className:'chat-fl-row chat-fl-file'}, main, see);
  }
  function chfPage(p) {
    if (p.url) return chfServedRow(p, location.origin);
    // a page it wrote: shown as itself in a frame that runs no script and loads nothing from outside (the server's rule)
    const src = p.path ? '/api/chat-file/' + chfTid() + '?' + new URLSearchParams({p:p.path, raw:'1'}) : p.src;
    if (!window.UI?.result || !src) return null;
    const item = {type:'page', name:p.name, src, meta:chfMeta(p)};
    const card = window.UI.result({...item, w:'sm'}, {size:'sm', onOpen:() => window.UI.resultOverlay([{...item, w:'lg'}], 0, {})});
    card.dataset.key = 'chf-page-' + p.key;
    return card;
  }
  function chfLinkRow(l) {
    const row = h('button', {type:'button', className:'chat-fl-row link-card', 'data-key':'chf-link-' + l.key},
      iconEl(l.kind === 'pr' ? 'pull' : 'globe'),
      h('span', {className:'grow chat-fl-t'}, h('span', {className:'truncate'}, clean(l.title || l.name || l.site)), h('span', {className:'meta truncate'}, clean(l.site)), h('span', {className:'meta chat-fl-line'}, clean(l.line))));
    row.addEventListener('click', () => chfLinkBig(l, row));
    return row;
  }
  function chfPanel(m) {
    const sect = (name, key, kids) => kids.length ? h('section', {className:'chat-fl-s', 'data-key':'chf-s-' + key}, h('h3', {className:'eyebrow'}, name), ...kids) : null;
    const changed = m.files.filter(f => f.how !== 'read'), read = m.files.filter(f => f.how === 'read');
    const shownRead = chfUi.all ? read : read.slice(0, CHF_READ_MAX);
    const more = read.length - shownRead.length;
    const rows = [...changed, ...shownRead].map(f => chfFileRow(f, m.files));
    if (more > 0) rows.push(h('button', {type:'button', className:'btn ghost sm', 'data-chf':'all', 'data-key':'chf-more'}, 'Show ' + more + ' more'));
    const body = [sect('Key files', 'files', rows), sect('Pages', 'pages', m.pages.slice(0, CHF_PAGES_MAX).map(chfPage).filter(Boolean)), sect('Links', 'links', m.links.map(chfLinkRow))].filter(Boolean);
    return h('aside', {className:'chat-fl', 'aria-label':'Files and links of this chat', 'data-key':'chf-panel'},
      h('div', {className:'chat-fl-h'}, iconEl('folder'), h('strong', {className:'grow'}, 'Files and links'),
        h('button', {type:'button', className:'btn ghost icon sm', 'data-chf':'close', 'aria-label':'Close files and links', title:'Close (Esc)', 'data-key':'chf-close'}, iconEl('x'))),
      h('div', {className:'chat-fl-b'}, body.length ? body : chatText('p', 'meta chat-fl-none', 'No files or links yet. What the helper reads, makes or opens in this chat shows up here.')));
  }
  function chfOpen(from) {
    chfUi.open = true; chfUi.from = from || document.activeElement;
    document.querySelector('.chat-page.chat-term-open :is([data-clw="term-close"], [data-cw="term-close"])')?.click();  // the terminal makes room
    chfUi.focus = true;
    render();
  }
  function chfClose() {
    if (!chfUi.open) return;
    chfUi.open = false; chfUi.all = false;
    const s = chfUi.sheet; chfUi.sheet = null;
    if (s?.open) s.close();
    render();
    const back = chfUi.from?.isConnected ? chfUi.from : document.querySelector('.chat-page [data-key="chf-btn"]');
    back?.focus?.({preventScroll:true});
  }
  function chfClick(event) {
    const b = event.target.closest?.('[data-chf]');
    if (!b) return;
    const what = b.dataset.chf;
    if (what === 'open') { if (chfUi.open) chfClose(); else chfOpen(b); }
    else if (what === 'close') chfClose();
    else if (what === 'all') { chfUi.all = true; render(); }
  }
  function chfKey(event) {
    // Escape closes the panel only when nothing is open over it (a dialog closes itself first)
    if (event.key !== 'Escape' || !chfUi.open || chfPhone() || document.querySelector('dialog[open]')) return;
    if (event.target.closest?.('.chat-fl') || event.target.closest?.('[data-key="chf-btn"]')) { event.preventDefault(); chfClose(); }
  }

  // ---- the hooks
  const chfHeaderBefore = chatHeader;
  chatHeader = function (g) {
    const head = chfHeaderBefore(g);
    if (g || !chfOn() || chfChat() === 'new') return head;
    const n = chfCount(chfData());
    const btn = h('button', {type:'button', className:'btn ghost sm chat-fl-btn', 'data-chf':'open', 'data-key':'chf-btn', 'aria-expanded':String(chfUi.open), 'aria-label':'Files and links' + (n ? ', ' + n : '')},
      iconEl('folder'), h('span', {className:'chat-fl-word'}, 'Files and links'), n ? h('span', {className:'meta'}, String(n)) : null);
    const menu = head.querySelector?.('[data-key="hc-chat-menu"]');
    if (menu) menu.before(btn); else head.querySelector?.('.chat-head-top')?.append(btn);
    return head;
  };
  const chfPageBefore = chatPage;
  chatPage = function () {
    if (!chfOn() || chfChat() === 'new') { chfUi.open = false; return chfPageBefore(); }
    chfLoad();
    const out = chfPageBefore();
    const sec = out?.classList?.contains?.('chat-page') ? out : out?.querySelector?.('.chat-page');
    if (!sec) return out;
    // the terminal opened while the panel was open: they take turns, the newer wins
    const term = sec.classList.contains('chat-term-open');
    if (term && !chfUi.termWas && chfUi.open) chfUi.open = false;
    chfUi.termWas = term;
    sec.addEventListener('click', chfClick);
    sec.addEventListener('keydown', chfKey);
    if (!chfUi.open) { if (chfUi.sheet?.open) { const s = chfUi.sheet; chfUi.sheet = null; s.close(); } return out; }
    const panel = chfPanel(chfData());
    if (chfPhone()) {
      // a sheet from below (the master's phone sheet); kept across redraws, its panel replaced
      const over = !chfUi.sheet?.open && document.querySelector('dialog[open]:not(.chat-fl-sheet)');
      if (over) { over.addEventListener('close', () => render(), {once:true}); return out; }  // never on top of a big view
      if (!chfUi.sheet?.open) {
        const s = h('dialog', {className:'dialog sheet-phone ui-bottom-close chat-fl-sheet', 'aria-label':'Files and links of this chat', 'data-key':'chf-sheet'});
        s.addEventListener('close', () => { s.remove(); if (chfUi.sheet === s) { chfUi.sheet = null; chfClose(); } });
        s.addEventListener('click', e => { if (e.target === s) s.close(); else chfClick(e); });
        document.body.append(s); s.showModal(); chfUi.sheet = s; chfUi.focus = true;
      }
      chfUi.sheet.replaceChildren(panel);
      if (chfUi.focus) { chfUi.focus = false; panel.querySelector('[data-key="chf-close"]')?.focus({preventScroll:true}); }
    } else {
      if (chfUi.sheet?.open) { const s = chfUi.sheet; chfUi.sheet = null; s.close(); }  // from a phone to a wide window
      sec.classList.add('chat-fl-open');
      sec.append(panel);
      if (chfUi.focus) { chfUi.focus = false; queueMicrotask(() => document.querySelector('.chat-page [data-key="chf-close"]')?.focus({preventScroll:true})); }
    }
    return out;
  };
  // the window turns narrow or wide: the same panel as a sheet or beside the chat
  if (typeof matchMedia === 'function') matchMedia('(max-width: 720px)').addEventListener?.('change', () => { if (chfUi.open) { chfUi.focus = true; render(); } });
}
