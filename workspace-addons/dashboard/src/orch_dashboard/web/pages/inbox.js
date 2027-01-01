'use strict';
// Inbox (#inbox, ORCH-4002): everything dropped (phone share, this page, `orch inbox drop`, outside ways in) waits here
// until a person puts it on a ticket. The owner's look M on ORCH-3997 (11 Dec): one card per drop with big tiles, the
// proposal line (ticket, how sure, one reason), ONE main button that names the ticket (without a proposal: Make
// ticket and start, ORCH-4702), Other ticket beside it, New ticket and Delete in the … menu with Undo; tap a tile to pick it ("3 of 4 selected"); a slim "4 put by themselves
// today · See · Undo" strip; Waiting / Put on tickets / Bin (ORCH-4548, owner picked A: every item put on a ticket in
// the last 7 days, by you or by itself, with its ticket; before, items put by hand showed nowhere). Only pictures
// show on the page; every other file is a download (server: /api/inbox/file). Nothing here is read by a helper until it is on a ticket.
// Data: /api/inbox?view=waiting|put|bin (`orch inbox list --json`); clicks: ops inbox.put/new/delete/restore/back/drop/forward.
// Forward (ORCH-6211, relay on): the workspaces in `forward_to`; a proposed one (guess.forward) sends with one click
// ("Send to …", owner 26 Dec), Forward opens the window to pick, say why and add the whole mail. Nothing goes by itself.
// ORCH-6223 (the owner picked look B, 26 Dec): Waiting is one list in groups, a row per drop: the Gatekeeper (its switch
// and what it blocked), Needs your click, With a space, then Came in (per space: where each item went, Undo, and Suggest
// or Sort). A row has one main button and "Somewhere else" (spaces, tickets, new ticket, Forward, Delete). After a give
// to a space the row offers "Always for this sender". Put on tickets and Bin keep their cards.
// Settings › Inbox (inboxSettingsPanel, drawn by pages/settings.js): one switch and level per source (op inbox.sort).
const INBOX_VIEWS = [['waiting', 'Waiting'], ['mine', 'Put on tickets'], ['bin', 'Bin']];
const INBOX_START = 'Make ticket and start';
const INBOX_DROP_MAX = 20 * 1024 * 1024;  // one dropped file; the server allows 25 MB (sent as base64)
const inboxUi = {view:'waiting', data:new Map(), loading:new Set(), failed:new Set(), q:'', picked:new Set(), busy:new Set(), seen:-1, dragging:false, again:new Set(), note:'', find:new Map(), offer:null, follow:0};
const INBOX_ITEM = /^m_[a-z0-9]{16}$/, INBOX_GROUP = /^b_[a-z0-9]{6,32}$/;

const inboxArr = v => Array.isArray(v) ? v : [];
// the view's data from the server: 'mine' (put on tickets, by you or by itself) is the put list
const inboxServerView = view => view === 'mine' ? 'put' : view;
async function inboxLoad(view, force = false) {
  const v = inboxServerView(view);
  // one read at a time per view; a forced read asked during one runs after it (an action's result is never lost),
  // and a view that failed waits for Try again instead of asking again on every draw
  if (inboxUi.loading.has(v)) { if (force) inboxUi.again.add(v); return; }
  if (!force && (inboxUi.data.has(v) || inboxUi.failed.has(v))) return;
  inboxUi.loading.add(v);
  try {
    const res = await fetch('/api/inbox?view=' + encodeURIComponent(v), {cache:'no-store'});
    if (!res.ok) throw new Error(String(res.status));
    inboxUi.data.set(v, await res.json());
    inboxUi.failed.delete(v);
  } catch (_) { inboxUi.failed.add(v); }
  finally { inboxUi.loading.delete(v); }
  if (inboxUi.again.delete(v)) { inboxLoad(view, true); return; }
  if (route().kind === 'inbox' || (route().kind === 'settings' && settingsTab === 'inbox')) render();
}
function inboxReload() { for (const v of [...inboxUi.data.keys()]) inboxLoad(v, true); }
// the menu's number changed (a drop came in, a helper put something): read what is shown again
function inboxFollow() {
  const n = state?.inbox?.waiting;
  if (typeof n !== 'number') return;
  if (inboxUi.seen >= 0 && n !== inboxUi.seen) inboxReload();
  inboxUi.seen = n;
}

// ---- words
const inboxKind = it => {
  const f = inboxArr(it.files)[0];
  if (!f) return 'note';
  const m = String(f.mime || '');
  return m.startsWith('image/') ? 'photo' : m.startsWith('audio/') ? 'voice' : 'file';
};
const INBOX_WORDS = {photo:['a photo', 'photos'], voice:['a voice note', 'voice notes'], note:['a note', 'notes'], file:['a file', 'files']};
function inboxGroupTitle(g) {
  const n = {};
  for (const it of inboxArr(g.items)) n[inboxKind(it)] = (n[inboxKind(it)] || 0) + 1;
  const parts = ['photo', 'voice', 'note', 'file'].filter(k => n[k]).map(k => n[k] === 1 ? INBOX_WORDS[k][0] : n[k] + ' ' + INBOX_WORDS[k][1]);
  const s = parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] : parts[0] || 'a drop';
  return s.charAt(0).toUpperCase() + s.slice(1);
}
const INBOX_OUTSIDE = {mail:['Mail', 'mail'], webhook:['Website form', 'form'], tool:['Other apps', 'apps'], workspace:['Other workspace', 'workspace']};
function inboxFrom(g) {
  if (g.source === 'phone') return ['from your phone', null];
  if (g.source === 'computer') return [g.from && g.from !== 'you' ? 'from ' + clean(g.from) : 'dropped by you', null];
  const o = INBOX_OUTSIDE[g.source] || ['Outside', 'page'];
  const who = clean(g.from_name || g.from || '');
  return ['From outside: ' + o[0] + (who && who.toLowerCase() !== String(g.source) ? ' · ' + who : ''), o[1]];
}
function inboxSize(n) {
  const b = Number(n) || 0;
  return b >= 1024 * 1024 ? (b / 1024 / 1024).toFixed(1) + ' MB' : b >= 1024 ? Math.round(b / 1024) + ' KB' : b + ' bytes';
}
const inboxType = f => {
  const m = String(f?.mime || ''), ext = (/\.([a-z0-9]{1,6})$/i.exec(String(f?.name || '')) || [])[1];
  if (m.startsWith('image/')) return 'Picture';
  if (m.startsWith('audio/')) return 'Voice note';
  if (m === 'application/pdf') return 'PDF';
  return ext ? ext.toUpperCase() : 'File';
};
// "Taken today 14:02 · 47.3769, 8.5417 · iPhone 17": the picture's own clock and place, never moved to another zone
function inboxTaken(meta) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(meta?.taken || ''));
  if (!m) return '';
  const today = new Date(), d = new Date(+m[1], +m[2] - 1, +m[3]);
  const same = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  const y = new Date(today); y.setDate(y.getDate() - 1);
  const day = same(d, today) ? 'today' : same(d, y) ? 'yesterday' : d.toLocaleDateString('en-GB', {day:'numeric', month:'short', ...(d.getFullYear() !== today.getFullYear() ? {year:'numeric'} : {})});
  return day + ' ' + m[4] + ':' + m[5];
}
const inboxPlace = meta => meta?.place && Number.isFinite(meta.place.lat) && Number.isFinite(meta.place.lon) ? meta.place.lat.toFixed(4) + ', ' + meta.place.lon.toFixed(4) : '';
function inboxItemName(it) {
  const f = inboxArr(it.files)[0];
  if (!f) return 'Note';
  if (inboxKind(it) === 'voice') return 'Voice note';
  const n = clean(f.name || it.summary || 'File');
  return inboxKind(it) === 'photo' ? n.replace(/\.(jpe?g|png|heic|heif|webp|gif)$/i, '') : n;  // a photo is named by its words, a file keeps its type
}
// the same for a screen reader, where every pasted text would be "Note": its first words tell them apart (ORCH-5422)
function inboxItemSay(it) {
  const name = inboxItemName(it), words = inboxArr(it.files)[0] ? '' : clean(it.text || it.summary || '').replace(/\s+/g, ' ').trim();
  return words ? name + ': ' + (words.length > 60 ? words.slice(0, 59).trimEnd() + '…' : words) : name;
}
function inboxItemMeta(it) {
  const f = inboxArr(it.files)[0];
  if (!f) { const lines = String(it.text || it.summary || '').split('\n').filter(Boolean).length || 1; return 'Text · ' + lines + (lines === 1 ? ' line' : ' lines'); }
  const meta = f.meta || {}, taken = inboxTaken(meta);
  if (taken) return [(inboxKind(it) === 'voice' ? 'Recorded ' : 'Taken ') + taken, inboxPlace(meta) || clean(meta.camera || '')].filter(Boolean).join(' · ');
  return [inboxType(f), inboxSize(f.size), f.inline || !f.here || inboxShows(it, f) ? '' : 'download'].filter(Boolean).join(' · ');
}
const inboxFileUrl = (it, f, download) => '/api/inbox/file/' + encodeURIComponent(it.id) + '/' + encodeURIComponent(f.name) + (download ? '?download=1' : '');

// ORCH-6720: what the item's dialog shows of its file. Text is told by the content (the mime the Inbox read), never
// by the name, and is only ever added as text
const INBOX_TEXT_MAX = 1024 * 1024;
const inboxIsText = (it, f) => String(f?.mime || '').startsWith('text/') && !it.secret;
const inboxShows = (it, f) => inboxIsText(it, f) || (!it.secret && /^(application\/pdf$|audio\/)/.test(String(f?.mime || '')));
function inboxFileView(it, f, name) {
  if (!f.here) return null;
  if (f.inline) return h('img', {className:'item-view', src:inboxFileUrl(it, f), alt:name});
  const say = words => h('p', {className:'meta'}, words);
  if (it.secret) return say('A password or key may be in this, so it is not shown here.');
  const mime = String(f.mime || '');
  if (mime === 'application/pdf' && !snapshot) return h('div', {},
    h('object', {className:'item-view', type:mime, data:inboxFileUrl(it, f), 'aria-label':name}, say('This browser cannot show the PDF here.')),
    h('a', {className:'btn ghost sm', href:inboxFileUrl(it, f), target:'_blank', rel:'noopener'}, 'Open in new tab'));
  if (mime.startsWith('audio/') && !snapshot) return h('audio', {className:'item-view', controls:'', preload:'metadata', src:inboxFileUrl(it, f), 'aria-label':name});
  if (!inboxIsText(it, f) || snapshot) return say('There is no preview for this kind of file.');
  if (Number(f.size) > INBOX_TEXT_MAX) return say('This file is too large to show here.');
  const box = h('pre', {className:'item-words', tabindex:'0', role:'region', 'aria-label':name}, 'Loading…');
  fetch(inboxFileUrl(it, f)).then(r => r.ok ? r.text() : Promise.reject(new Error('gone')))
    .then(text => { box.textContent = text || 'This file is empty.'; })
    .catch(() => { box.textContent = 'This file cannot be shown here.'; });
  return box;
}

// ---- what is shown
// one drop can sit on several tickets: a card per ticket, so its line and Take back are about that ticket only.
// `drop` is the drop's own id (what inboxDo marks busy); `batch` names the card
function inboxByTicket(g) {
  const by = new Map();
  for (const it of g.items) { const id = it.ticket?.id || ''; by.set(id, [...(by.get(id) || []), it]); }
  return by.size < 2 ? [g] : [...by].map(([id, items]) => ({...g, drop:g.batch, batch:g.batch + '-' + id, items}));
}
function inboxGroups(view, all = false) {
  const d = inboxUi.data.get(inboxServerView(view));
  let groups = inboxArr(d?.groups).map(g => ({...g, items:inboxArr(g.items)}));
  if (view === 'mine') groups = groups.flatMap(inboxByTicket);
  const q = all ? '' : inboxUi.q.trim().toLowerCase();
  if (q) groups = groups.filter(g => [inboxGroupTitle(g), inboxFrom(g)[0], ...g.items.flatMap(it => [it.summary, it.text, ...inboxArr(it.files).map(f => f.name)])].join(' ').toLowerCase().includes(q));
  return groups;
}
// the group's proposal: the surest guess that names a ticket, else a guess of "no ticket fits", else none
function inboxProposal(items) {
  const gs = items.map(it => it.guess).filter(g => g && typeof g === 'object');
  const named = gs.filter(g => g.ticket?.id).sort((a, b) => (b.score || 0) - (a.score || 0))[0];
  if (named) {
    const t = ticketOf(named.ticket.id);
    return {kind:'ticket', id:named.ticket.id, key:clean(named.ticket.key || t?.key || ''), title:clean(t?.title || ''), score:Number(named.score) || 0, why:clean(named.why || '')};
  }
  if (gs.length) return {kind:'none', why:clean(gs[0].why || 'No open ticket is about this.')};
  return {kind:'empty', why:items.every(it => inboxKind(it) === 'photo') ? 'A picture without words gives orch nothing to go on.' : 'orch has not proposed a ticket for this yet.'};
}
// the workspaces that can take a forward (none while the relay is off), and the proposed ones these items did not go to
const inboxForwardTo = () => inboxArr(inboxUi.data.get('waiting')?.forward_to).filter(w => w.ok);
const inboxSentNames = items => [...new Set(items.flatMap(it => inboxArr(it.forwarded).filter(f => f.state !== 'failed').map(f => clean(f.name) + (f.state === 'waiting' ? ' (waits to be sent)' : ''))))];
function inboxSuggested(items) {
  const open = new Map(inboxForwardTo().map(w => [w.id, w]));
  const gone = new Set(items.flatMap(it => inboxArr(it.forwarded).filter(f => f.state !== 'failed').map(f => f.to)));
  const ids = [...new Set(items.flatMap(it => inboxArr(it.guess?.forward).map(w => w.id)))];
  return ids.filter(id => open.has(id) && !gone.has(id)).map(id => open.get(id));
}
const inboxAnd = names => names.length < 2 ? names.join('') : names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
const inboxTicketWords = p => [p.key, p.title].filter(Boolean).join(' ');
const inboxPickedOf = g => g.items.filter(it => inboxUi.picked.has(it.id));

// ---- the page
const INBOX_HASH = {waiting:'#inbox', mine:'#inbox/put', bin:'#inbox/bin'};
function inboxShow(view) {
  if (inboxUi.view !== view) inboxUi.picked.clear();
  if (location.hash !== INBOX_HASH[view]) location.hash = INBOX_HASH[view]; else { inboxUi.view = view; render(); }
}

function inboxPage(at) {
  if (at && at !== inboxUi.view) { inboxUi.view = at; inboxUi.picked.clear(); }
  const view = inboxUi.view, d = inboxUi.data.get(inboxServerView(view)), waiting = inboxUi.data.get('waiting');
  inboxLoad(view);
  if (view !== 'waiting') inboxLoad('waiting');
  const counts = (waiting || d)?.counts || {};
  inboxLoad('put');  // the tab's number and the strip's Undo
  const tabs = h('nav', {className:'segmented', 'aria-label':'Show', 'data-key':'inbox-views'},
    INBOX_VIEWS.map(([id, label]) => {
      const n = id === 'waiting' ? counts.waiting : id === 'bin' ? counts.bin : id === 'mine' ? inboxGroups('mine').reduce((a, g) => a + g.items.length, 0) : null;
      return h('a', {className:'btn', href:INBOX_HASH[id], 'aria-current':view === id ? 'true' : null, 'data-key':'inbox-view-' + id},
        label, typeof n === 'number' ? h('span', {className:'count'}, String(n)) : null);
    }));
  // ORCH-4802: nothing waiting, put or in the bin: no tabs, search or hint, one empty state with the one step
  if (view === 'waiting' && d && inboxUi.data.has('put') && !inboxUi.q.trim() && !counts.waiting && !counts.bin && !inboxGroups('mine').length) {
    return fragment(h('div', {className:'inbox-page stack', 'data-key':'inbox-page', 'data-inbox-page':'', 'data-dragging':String(inboxUi.dragging)},
      heading('Inbox', 'What you dropped waits here until you put it on a ticket.', {settings:'#settings/inbox'}),
      h('section', {className:'card pad empty-state stack-sm', 'data-key':'inbox-empty-all'},
        h('strong', {}, 'Drop a mail, file or link here, or share from your phone.'),
        h('p', {className:'muted'}, 'Nothing here is read by a helper until you put it on a ticket.'),
        snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-inbox-act':'choose', 'data-key':'inbox-choose'}, 'Choose files'))));
  }
  const search = h('input', {type:'search', className:'input inbox-search', placeholder:'Search', 'aria-label':'Search the Inbox', 'data-inbox-search':'', 'data-key':'inbox-search', value:inboxUi.q});
  if (view === 'waiting') { inboxLoad('came'); inboxWatch(); }
  const groups = inboxGroups(view);
  const body = !d && inboxUi.failed.has(inboxServerView(view))
    ? pageNotice({tone:'error', what:'Can’t show the Inbox right now.', still:'Nothing was changed.', action:h('button', {type:'button', className:'btn primary sm', 'data-inbox-act':'retry'}, 'Try again'), dataKey:'inbox-error'})
    : !d ? h('div', {className:'drop-wall', 'data-key':'inbox-loading', 'aria-busy':'true'}, skeletonFor('section'))
    : view === 'waiting' ? inboxList(groups)
    : groups.length ? h('div', {className:'drop-wall', 'data-key':'inbox-wall-' + view}, groups.map(g => inboxCard(g, view)))
    : inboxEmpty(view);
  return fragment(h('div', {className:'inbox-page stack', 'data-key':'inbox-page', 'data-inbox-page':'', 'data-dragging':String(inboxUi.dragging)},
    heading('Inbox', 'What comes in waits here until it is on a ticket or in a space.', {settings:'#settings/inbox'}),
    h('div', {className:'inbox-tools', 'data-key':'inbox-tools'}, tabs, search),
    view === 'bin' ? null : inboxStrip(counts),
    body,
    view === 'waiting' ? h('p', {className:'inbox-drop-hint', 'data-key':'inbox-hint'}, 'Drop files anywhere on this page. Undo takes an item off its ticket and puts it back here.') : null,
    inboxBar()));
}
function inboxEmpty(view) {
  const q = inboxUi.q.trim();
  const words = q ? ['Nothing matches “' + clean(q) + '”.', 'Try another word.']
    : view === 'bin' ? ['The bin is empty.', 'Deleted drops stay here for 7 days.']
    : view === 'mine' ? ['Nothing was put on a ticket lately.', 'What goes on a ticket shows here for 7 days, with its ticket.']
    : ['Nothing waits in the Inbox.', 'Share from your phone, or drop files on this page.'];
  return h('section', {className:'card pad empty-state stack-sm', 'data-key':'inbox-empty-' + view}, h('strong', {}, words[0]), h('p', {className:'muted'}, words[1]));
}
function inboxStrip(counts) {
  const n = counts.put_by_itself_today || 0;
  if (!n) return null;
  return h('div', {className:'inbox-strip', role:'status', 'data-key':'inbox-strip'}, iconEl('check'),
    h('strong', {}, n + ' put by ' + (n === 1 ? 'itself' : 'themselves') + ' today'),
    h('button', {type:'button', className:'btn ghost sm', 'data-inbox-act':'view', 'data-view':'mine', 'data-key':'inbox-strip-see'}, 'See'),
    h('button', {type:'button', className:'btn ghost sm', 'data-inbox-act':'undo-today', 'data-key':'inbox-strip-undo'}, 'Undo'),
    h('a', {className:'inbox-strip-end', href:'#settings/inbox', 'data-key':'inbox-strip-settings'}, 'Settings › Inbox'));
}
// today's items put by themselves (the strip's Undo takes them all back)
// what the strip's Undo takes back: every guess put today (the day here), whatever the search box says
function inboxPutToday() {
  const day = new Date().toDateString();
  const groups = inboxArr(inboxUi.data.get('put')?.groups);
  return groups.flatMap(g => inboxArr(g.items)).filter(it => it.reason === 'guess' && it.at && new Date(it.at).toDateString() === day).map(it => it.id);
}

function inboxCard(g, view) {
  const wide = g.items.length > 1, [from, fromIcon] = inboxFrom(g), busy = inboxUi.busy.has(g.drop || g.batch);
  const head = h('div', {className:'drop-head'},
    h('div', {className:'drop-title'}, h('h2', {}, inboxGroupTitle(g)),
      h('span', {className:'drop-from'}, clean(time(g.came_at)), ' · ', fromIcon ? iconEl(fromIcon) : null, from)),
    null);
  return h('article', {className:'card drop-card' + (wide ? ' wide' : ''), 'data-key':'drop-' + g.batch, 'data-drop':g.batch, 'aria-busy':busy ? 'true' : null, 'aria-label':inboxGroupTitle(g)},
    head,
    h('div', {className:'drop-tiles', role:'group', 'aria-label':'Items'}, g.items.map(it => inboxTile(g, it, view))),
    view === 'mine' ? inboxPutLine(g, busy) : inboxBinLine(g, busy));
}
// the tile picks (a button of its own); Open sits beside it, never inside it
function inboxTile(g, it, view) {
  const f = inboxArr(it.files)[0], on = inboxUi.picked.has(it.id), name = inboxItemName(it);
  let media;
  if (f && f.inline && f.here) media = h('span', {className:'drop-tile-media'}, h('img', {src:inboxFileUrl(it, f), alt:name, loading:'lazy', decoding:'async'}));
  else if (!f || it.text) media = h('span', {className:'drop-tile-media is-text'}, h('span', {className:'drop-tile-text'}, clean(it.text || it.summary || '')));
  else media = h('span', {className:'drop-tile-media drop-tile-file'}, iconEl(inboxKind(it) === 'voice' ? 'mic' : 'file'));
  const warn = it.secret ? 'A secret in it is hidden' : it.leaves_soon ? 'Leaves the Inbox tomorrow' : '';
  const pickable = view === 'waiting';
  const body = [media,
    h('span', {className:'drop-tile-foot'}, h('strong', {}, name), h('small', {}, inboxItemMeta(it)), warn ? h('small', {className:'drop-warn'}, warn) : null),
    pickable ? h('span', {className:'drop-tile-check', 'aria-hidden':'true'}, iconEl('check')) : null];
  return h('div', {className:'drop-tile-wrap', 'data-key':'tile-' + it.id},
    pickable
      ? h('button', {type:'button', className:'drop-tile', 'aria-pressed':String(on), 'aria-label':(on ? 'Selected: ' : 'Select ') + inboxItemSay(it), 'data-inbox-act':'pick', 'data-item':it.id}, ...body)
      : h('div', {className:'drop-tile', 'data-item':it.id}, ...body),
    h('button', {type:'button', className:'btn icon sm drop-tile-open', 'aria-label':'Open ' + inboxItemSay(it), 'data-inbox-act':'open', 'data-item':it.id, 'data-drop':g.batch, 'data-key':'open-' + it.id}, iconEl('expand')));
}
// ---- the list (look B): what came, where it goes and why, the click
const inboxSpaces = () => inboxArr(inboxUi.data.get('waiting')?.spaces);
const inboxMay = op => typeof ownerMay !== 'function' || ownerMay(typeof ownerOnly === 'object' ? ownerOnly?.may : null, op);
const inboxSay = v => { const t = clean(v || '').trim(); return t ? t.charAt(0).toUpperCase() + t.slice(1) + (/[.!?…]$/.test(t) ? '' : '.') : ''; };
const inboxSpaceName = sp => h('span', {className:'sp-name'}, h('span', {className:'space-icon sm', 'aria-hidden':'true'}, clean(sp.icon || '') || iconEl('space')), clean(sp.name || ''));
// which group of the list an item is in
function inboxState(it) {
  if (it.keeper?.verdict === 'blocked') return 'blocked';
  return it.space && ['waiting', 'limit'].includes(it.space.state) ? 'space' : 'click';
}
// one drop can be in several states (one file blocked, the rest not): a row per state and space
function inboxByState(g) {
  const by = new Map();
  for (const it of g.items) { const k = inboxState(it) + (it.space ? '-' + it.space.id + '-' + it.space.state : ''); by.set(k, [...(by.get(k) || []), it]); }
  return by.size < 2 ? [g] : [...by].map(([k, items]) => ({...g, drop:g.batch, batch:g.batch + '-' + k, items}));
}
function inboxRowTitle(g) {
  if (g.items.length > 1) return inboxGroupTitle(g);
  const it = g.items[0];
  if (inboxArr(it.files)[0]) return inboxKind(it) === 'voice' ? 'Voice note' : clean(inboxArr(it.files)[0].name || it.summary || 'File');
  return clean(it.text || it.summary || '').split('\n').map(x => x.trim()).find(Boolean) || 'Note';
}
function inboxRowFrom(g) {
  const o = INBOX_OUTSIDE[g.source], who = clean(g.from_name || g.from || '');
  if (!o) return inboxFrom(g)[0];
  const to = inboxMailTo(g);  // the address says more than the script that handed the mail in
  if (to) return o[0] + ' · to ' + to;
  return o[0] + (who && who.toLowerCase() !== String(g.source) ? ' · ' + who : '');
}
function inboxWhat(g, view) {
  const one = g.items.length === 1 ? g.items[0] : null, title = inboxRowTitle(g), f = one && inboxArr(one.files)[0];
  const n = g.items.filter(it => inboxArr(it.files).length).length;
  const words = one ? clean(one.text || '').trim() : '', rest = f ? words : words.startsWith(title) ? words.slice(title.length).trim() : words;
  const warn = g.items.some(it => it.secret) ? 'A secret in it is hidden' : view === 'waiting' && g.items.some(it => it.leaves_soon) ? 'Leaves the Inbox tomorrow' : '';
  const pic = f && f.inline && f.here ? h('img', {className:'ib-thumb', src:inboxFileUrl(one, f), alt:'', loading:'lazy', decoding:'async'}) : null;
  const name = one ? h('button', {type:'button', className:'ib-title', title, 'data-inbox-act':'open', 'data-item':one.id, 'data-key':'open-' + view + '-' + one.id, 'aria-label':'Open ' + title}, title) : h('strong', {className:'ib-title', title}, title);
  return h('div', {className:'ib-what'}, pic, h('div', {className:'ib-words'}, name,
    h('span', {className:'meta'}, [clean(time(g.came_at)), inboxRowFrom(g), n ? n + (n === 1 ? ' file' : ' files') : ''].filter(Boolean).join(' · ')),
    rest ? h('span', {className:'ib-quote'}, rest) : null, warn ? h('span', {className:'drop-warn'}, warn) : null));
}
// where the items go and why, and the buttons: for a row, the picked part of a drop, or one item's window
function inboxPlan(g, items, k, busy) {
  const ids = items.map(it => it.id).join(' '), n = items.length, count = n > 1 ? (n === g.items.length ? 'all ' + n + ' ' : n + ' ') : '';
  const btn = (cls, act, label, more = {}) => h('button', {type:'button', className:'btn ' + cls + ' sm', 'data-inbox-act':act, 'data-items':ids, disabled:busy, 'data-key':act + '-' + (more['data-ticket'] || more['data-space'] || '') + '-' + k, ...more}, h('span', {}, label));
  const put = (cls, t, label) => btn(cls, 'put', label, {'data-ticket':t.id, 'data-label':clean(t.key || '')});
  const named = t => { const tk = ticketOf(t.id); return {id:t.id, key:clean(t.key || tk?.key || ''), title:clean(tk?.title || '')}; };
  const eyebrow = t => h('span', {className:'eyebrow'}, t), target = t => h('span', {className:'drop-target'}, h('span', {className:'mono'}, t.key), t.title || null);
  const chip = (t, cls = '') => h('span', {className:'chip' + (cls ? ' ' + cls : '')}, t);
  const first = items[0], state = inboxState(first), sp = first.space, blocked = state === 'blocked' || sp?.state === 'waiting', other = blocked ? null : inboxElse(ids, k, busy);
  if (state === 'blocked') {
    const why = [...new Set(items.map(it => clean(it.keeper?.words || '')).filter(Boolean))].join(', '), may = inboxMay('inbox.through');
    return {line:[h('span', {className:'chip warning'}, iconEl('shield'), 'Blocked by Gatekeeper')], why:[inboxSay(why), 'Nothing was done with it.', may ? '' : 'Only the owner lets it through.'].filter(Boolean).join(' '),
      acts:[may ? btn('outline', 'through', 'Let it through') : null, btn('outline', 'delete', 'Delete')]};
  }
  if (sp && sp.state === 'waiting') return {line:[eyebrow('In'), inboxSpaceName(sp), h('span', {className:'drop-sure'}, h('span', {className:'spinner', 'aria-hidden':'true'}), 'Sorting')], why:clean(sp.name) + ' looks where it fits.', acts:[btn('outline', 'space', 'Take it back')]};
  if (sp && sp.state === 'limit') return {line:[eyebrow('In'), inboxSpaceName(sp), chip('Waits until tomorrow')], why:inboxSay(sp.why), acts:[other]};
  if (sp && sp.state === 'suggested') {
    const t = sp.to?.id ? named(sp.to) : null;
    return {line:[eyebrow(clean(sp.name) + ' suggests'), t ? target(t) : h('span', {className:'drop-target'}, 'New ticket: ' + clean(sp.title || ''))], why:inboxSay(sp.why),
      acts:[t ? put('primary', t, 'Put ' + count + 'on ' + (t.key || t.title)) : btn('primary', 'new', 'Make this ticket', {'data-title':sp.title || ''}), other]};
  }
  if (sp && sp.state === 'unsure') {
    const maybe = inboxArr(sp.maybe).map(named);
    return {line:[eyebrow('In'), inboxSpaceName(sp), chip('Not sure', 'warning')], why:clean(sp.name) + ' is not sure' + (sp.why ? ': ' + clean(sp.why).replace(/[.]$/, '') : '') + '.' + (sp.lead === 'has' ? ' Its lead helper looks at it. You can decide too.' : ''),
      acts:[...maybe.map((t, i) => put(i ? 'outline' : 'primary', t, inboxTicketWords(t))), other]};
  }
  if (sp && sp.state === 'error') return {line:[eyebrow('In'), inboxSpaceName(sp), chip('Not sorted', 'warning')], why:inboxSay(sp.why || 'Sorting did not work'), acts:[btn('primary', 'space', 'Try again', {'data-space':sp.id}), other]};
  // no space has it: a proposed ticket, a proposed workspace, a proposed space, or none
  const p = inboxProposal(items), to = inboxSuggested(items), toNames = inboxAnd(to.map(w => clean(w.name)));
  const fits = [...new Set(items.map(it => it.space_proposed?.id || ''))], fit = fits.length === 1 ? inboxSpaces().find(x => x.id === fits[0]) : null;
  const send = cls => btn(cls, 'send', 'Send to ' + toNames, {'data-to':to.map(w => w.id).join(' ')});
  const it = to.length ? ' It may be for ' + toNames + '. Send sends what is shown here.' : '';
  if (p.kind === 'ticket') return {line:[eyebrow('Proposed'), target(p), h('span', {className:'drop-sure'}, inboxMeter(p.score, p.score + '% sure'), p.score + '% sure')], why:inboxSay(p.why) + it,
    acts:[put('primary', p, 'Put ' + count + 'on ' + (p.key || p.title)), to.length ? send('outline') : null, other]};
  if (to.length) return {line:[eyebrow('Proposed'), h('span', {className:'drop-target'}, toNames)], why:it.trim(), acts:[send('primary'), other]};
  if (fit) return {line:[eyebrow('Proposed'), inboxSpaceName(fit)], why:'Its words fit this space.', acts:[btn('primary', 'space', 'Put ' + count + 'in ' + clean(fit.name), {'data-space':fit.id}), other]};
  // ORCH-4702 (owner picked F, 22 Dec): with nothing proposed one click makes the ticket and starts it
  return {line:p.kind === 'none' ? [eyebrow('Proposed'), h('span', {className:'drop-target'}, 'New ticket')] : [eyebrow('No proposal')], why:p.why, acts:[btn('primary', 'start', INBOX_START), other]};
}
// "Somewhere else": spaces and tickets with one search, then the other ways out
function inboxElse(ids, k, busy) {
  const has = inboxSpaces().length, words = has ? 'Search spaces and tickets' : 'Search tickets';
  return h('details', {className:'menu menu-layer ib-other', 'data-key':'else-' + k}, h('summary', {className:'btn outline sm', 'aria-disabled':busy ? 'true' : null}, 'Somewhere else', h('span', {className:'chev', 'aria-hidden':'true'})),
    h('div', {className:'menu-pop menu-pop-wide', role:'dialog', 'aria-label':'Somewhere else'},
      h('input', {type:'search', className:'input', placeholder:words, 'aria-label':words, autocomplete:'off', 'data-inbox-else':k, 'data-items':ids, 'data-key':'else-find-' + k, value:inboxUi.find.get(k) || ''}),
      h('div', {className:'ib-else-list', 'data-key':'else-list-' + k}, inboxElseRows(ids, inboxUi.find.get(k) || ''))));
}
function inboxElseRows(ids, query) {
  const q = query.trim().toLowerCase(), list = ids.split(' '), items = inboxGroups('waiting', true).flatMap(g => g.items).filter(it => list.includes(it.id));
  const row = (act, more, ...kids) => h('button', {type:'button', className:'menu-item', 'data-inbox-act':act, 'data-items':ids, ...more}, ...kids);
  const inIt = new Set(items.map(it => it.space?.state === 'limit' ? it.space.id : '')), fit = new Set(items.map(it => it.space_proposed?.id).filter(Boolean));
  const spaces = inboxSpaces().filter(s => !inIt.has(s.id) && (!q || clean(s.name).toLowerCase().includes(q))).sort((a, b) => fit.has(b.id) - fit.has(a.id));
  const p = inboxProposal(items), best = !q && p.kind === 'ticket' ? [{id:p.id, key:p.key, title:p.title}] : [];
  const found = typeof chatPickTickets === 'function' ? chatPickTickets(q).rows : [];
  const tks = [...best, ...found.filter(t => !best.some(b => b.id === t.id))].slice(0, 5);
  const head = t => h('p', {className:'eyebrow'}, t);
  if (q && !spaces.length && !tks.length) return [h('p', {className:'meta'}, 'Nothing matches. Try another word.')];
  return [
    spaces.length ? head('Spaces') : null,
    ...spaces.map(s => row('space', {'data-space':s.id, 'data-key':'else-space-' + s.id}, inboxSpaceName(s), fit.has(s.id) ? h('span', {className:'chip active'}, 'Proposed') : null)),
    tks.length ? head('Tickets') : null,
    ...tks.map(t => row('put', {'data-ticket':t.id, 'data-label':clean(t.key || t.title), 'data-key':'else-ticket-' + t.id}, h('span', {}, h('span', {className:'mono'}, clean(t.key || '')), clean(t.title || '')))),
    ...(q ? [] : [head('Or'), row('start', {}, INBOX_START), row('new', {}, 'New ticket'), inboxForwardTo().length ? row('forward', {}, 'Forward') : null,
      items.length && items.every(it => it.space && it.space.state !== 'undone') ? row('space', {}, 'Take it back') : null, row('delete', {}, 'Delete')])].filter(Boolean);
}
// ORCH-7007: the own address a mail came to ('' when it does not say, or orch cannot read it)
const INBOX_UNREADABLE = '?';  // inbox_drop.UNREADABLE
function inboxMailTo(g) {
  const [to, ...rest] = new Set(inboxArr(g?.items).map(it => clean(it.mail_to || '')));
  return !to || rest.length || to === INBOX_UNREADABLE ? '' : to;
}
const INBOX_RULED = {mail:'Mail', webhook:'What comes', workspace:'What comes', tool:'What comes', phone:'What comes'};  // inbox_space.RULE_SOURCES
function inboxOffer(g) {
  const o = inboxUi.offer;
  if (!o || !g.items.some(it => it.id === o.item)) return null;
  const who = h('strong', {}, o.who), what = INBOX_RULED[o.source] + (o.to ? ' to ' : ' from ');
  return h('div', {className:'ib-under'}, o.done
    ? h('div', {className:'sp-offer is-done', role:'status', 'data-key':'offer'}, iconEl('check'), h('p', {className:'grow'}, 'From now on ' + what.charAt(0).toLowerCase() + what.slice(1), who, o.only ? [' from ', h('strong', {}, o.sender)] : null, ' goes to ' + o.name + '.'),
      h('button', {type:'button', className:'btn ghost sm', 'data-inbox-act':'not-always', 'data-key':'offer-undo'}, 'Undo'))
    : h('div', {className:'sp-offer', 'data-key':'offer'}, h('p', {className:'grow'}, 'Next time too? ' + what, who, ' then goes to ' + o.name + ' without a click.'),
      h('button', {type:'button', className:'btn primary sm', 'data-inbox-act':'always', 'data-key':'offer-always'}, o.to ? 'Always for this address' : 'Always for this sender'),
      o.to && o.sender ? h('button', {type:'button', className:'btn outline sm', title:'Only mail from ' + o.sender, 'data-inbox-act':'always', 'data-only':'true', 'data-key':'offer-only'}, 'Only from this sender') : null,
      h('button', {type:'button', className:'btn ghost sm', 'data-inbox-act':'offer-close', 'data-key':'offer-close'}, 'Not now')));
}
function inboxRow(g) {
  const busy = inboxUi.busy.has(g.drop || g.batch), click = inboxState(g.items[0]) === 'click', title = inboxRowTitle(g), many = g.items.length > 1;
  const picked = click ? inboxPickedOf(g) : [], items = picked.length ? picked : g.items, p = inboxPlan(g, items, g.batch, busy), sent = inboxSentNames(g.items);
  const box = h('input', {type:'checkbox', 'data-inbox-pick':g.items.map(it => it.id).join(' '), 'aria-label':'Select ' + title, 'data-key':'pick-' + g.batch, checked:picked.length === g.items.length ? '' : null});
  box.indeterminate = picked.length > 0 && picked.length < g.items.length;
  return h('article', {className:'ib-row', 'data-key':'drop-' + g.batch, 'data-drop':g.batch, 'aria-busy':busy ? 'true' : null, 'aria-label':title},
    h('div', {className:'ib-lead'}, click && window.UI?.bulkBar ? h('label', {className:'row-pick'}, box) : null, inboxWhat(g, 'waiting')),
    h('div', {className:'ib-where'}, h('span', {className:'ib-line'}, p.line, picked.length && many ? h('span', {className:'drop-picked', role:'status'}, picked.length + ' of ' + g.items.length + ' selected') : null),
      p.why ? h('span', {className:'meta'}, p.why) : null, sent.length ? h('span', {className:'meta'}, 'Forwarded to ' + inboxAnd(sent)) : null),
    h('div', {className:'ib-acts'}, p.acts),
    many ? h('div', {className:'ib-under drop-tiles', role:'group', 'aria-label':'Items'}, g.items.map(it => inboxTile(g, it, click ? 'waiting' : 'held'))) : null,
    inboxOffer(g));
}
function inboxGate(rows) {
  const on = inboxUi.data.get('waiting')?.gatekeeper === true, may = inboxMay('inbox.gatekeeper');
  return h('section', {className:'card ib-card keeper-card', 'aria-label':'Gatekeeper', 'data-on':String(on), 'data-blocked':String(rows.length), 'data-key':'gatekeeper'},
    h('div', {className:'card-row keeper-head'}, h('span', {className:'keeper-ic'}, iconEl('shield')),
      h('div', {className:'grow'}, h('h2', {}, 'Gatekeeper'), h('p', {className:'meta'}, on ? 'Checks everything from outside before a space or a helper takes it.' : 'Off: a space only suggests where things from outside go. You click.')),
      h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'),
      h('button', {type:'button', className:'switch', role:'switch', 'aria-label':'Gatekeeper', 'aria-checked':String(on), disabled:!may || inboxUi.busy.has('keeper'), title:may ? null : 'Only the owner changes this.', 'data-inbox-act':'keeper', 'data-on':String(!on), 'data-key':'keeper-switch'})),
    rows.map(inboxRow));
}
const INBOX_CAME_MAX = 8;
// ORCH-6224: what became of the helper a space set to Sort and start may start
const inboxStarted = sp => ({started:'Its helper started.', woke:'Its helper got it.', waits:'Its helper starts when there is room.',
  no:'No helper started' + (sp.start_why ? ': ' + clean(sp.start_why).replace(/[.]$/, '') : '') + '.'})[sp.start] || '';
function inboxLevelSay(s) {
  const name = clean(s.name), d = inboxUi.data.get('waiting') || {};
  if (s.level === 'suggest') return name + ' shows where it would go. You click.';
  if (s.level !== 'start') return name + ' puts it on a ticket or makes a new ticket in Backlog. It starts no helper.';
  if (d.starts === false) return name + ' puts it on a ticket. No helper starts while Start tickets by themselves is off.';
  return name + ' puts it on a ticket and starts its helper, at most 10 a day. When it is not sure, its lead helper decides.' + (d.gatekeeper === true ? '' : ' From outside only with the Gatekeeper on.');
}
function inboxCameRow(g) {
  const it = g.items[0], t = it.ticket?.id ? it.ticket : null, tk = t && ticketOf(t.id), busy = inboxUi.busy.has(g.drop || g.batch);
  return h('article', {className:'came-row', 'data-key':'came-' + g.batch, 'data-came':g.batch, 'aria-label':inboxRowTitle(g)}, inboxWhat(g, 'came'),
    h('div', {className:'ib-where'}, h('span', {className:'ib-line'}, t ? [it.space.new ? h('span', {className:'chip info'}, 'New ticket') : null,
      h('a', {className:'came-to', href:'#ticket/' + encodeURIComponent(t.id)}, h('span', {className:'mono'}, clean(t.key || tk?.key || '')), clean(tk?.title || ''))] : h('span', {className:'chip'}, 'Nothing to do')),
      it.space.why || it.space.start ? h('span', {className:'meta'}, [inboxSay(it.space.why), t ? inboxStarted(it.space) : ''].filter(Boolean).join(' ')) : null),
    h('div', {className:'ib-acts'}, h('button', {type:'button', className:'btn ghost sm', 'data-inbox-act':t ? 'back' : 'space', 'data-items':g.items.map(x => x.id).join(' '), disabled:busy, 'aria-label':'Undo ' + inboxRowTitle(g), 'data-key':'came-undo-' + g.batch}, iconEl('undo'), 'Undo')),
    inboxOffer(g));
}
function inboxCame() {
  const rows = inboxGroups('came').flatMap(g => inboxByState({...g, items:g.items.filter(it => it.space && (it.ticket?.id || it.space.state === 'nothing'))}).flatMap(inboxByTicket)).filter(g => g.items.length);
  const spaces = inboxSpaces(), q = inboxUi.q.trim(), of = s => rows.filter(g => g.items[0].space.id === s.id), may = inboxMay('inbox.level');
  if (!spaces.length) return null;
  const head = (s, n, cls) => h('div', {className:cls, 'data-key':'came-h-' + s.id}, inboxSpaceName(s),
    h('span', {className:'meta grow'}, inboxLevelSay(s)),
    h('span', {className:'segmented', role:'radiogroup', 'aria-label':'What ' + clean(s.name) + ' does'}, [['suggest', 'Suggest'], ['sort', 'Sort'], ['start', 'Sort and start']].map(([v, label]) =>
      h('button', {type:'button', className:'btn', role:'radio', 'aria-checked':String(s.level === v), disabled:!may || inboxUi.busy.has('level-' + s.id), title:may ? null : 'Only the owner changes this.', 'data-inbox-act':'level', 'data-space':s.id, 'data-level':v, 'data-key':'level-' + s.id + '-' + v}, label))));
  const full = spaces.filter(s => of(s).length), empty = q ? [] : spaces.filter(s => !of(s).length);
  if (!full.length && !empty.length) return null;
  return [h('h2', {className:'section-title', 'data-key':'came-title'}, 'Came in', rows.length ? h('span', {className:'count-n'}, String(rows.length)) : null),
    ...full.map(s => { const all = of(s), shown = q ? all : all.slice(0, INBOX_CAME_MAX);
      return h('section', {className:'card ib-card', 'aria-label':'Came in to ' + clean(s.name), 'data-key':'came-space-' + s.id}, head(s, all.length, 'card-h came-h'), shown.map(inboxCameRow),
        all.length > shown.length ? h('p', {className:'meta came-none'}, 'The newest ' + shown.length + ' of ' + all.length + '. Search finds the rest.') : null); }),
    empty.length ? h('section', {className:'card ib-card', 'aria-label':'Spaces with nothing yet', 'data-key':'came-empty'}, empty.map(s => head(s, 0, 'card-row came-h'))) : null];
}
function inboxList(groups) {
  const rows = groups.flatMap(inboxByState), of = st => rows.filter(g => inboxState(g.items[0]) === st), click = of('click'), space = of('space');
  const group = (title, list, k) => list.length ? [h('h2', {className:'section-title', 'data-key':'title-' + k}, title, h('span', {className:'count-n'}, String(list.reduce((n, g) => n + g.items.length, 0)))), h('section', {className:'card ib-card', 'aria-label':title, 'data-key':'list-' + k}, list.map(inboxRow))] : null;
  return h('div', {className:'ib-list', 'data-key':'inbox-wall-waiting'}, inboxGate(of('blocked')),
    group('Needs your click', click, 'click'), group('With a space', space, 'space'),
    rows.length ? null : inboxEmpty('waiting'), inboxCame());
}
// while a space sorts, the page asks again until it is done (the menu's number does not change when it only suggests)
function inboxWatch() {
  if (inboxUi.follow || !inboxArr(inboxUi.data.get('waiting')?.groups).some(g => inboxArr(g.items).some(it => it.space?.state === 'waiting' && it.keeper?.verdict !== 'blocked'))) return;
  inboxUi.follow = setTimeout(() => { inboxUi.follow = 0; if (route().kind === 'inbox' && inboxUi.view === 'waiting') { inboxLoad('waiting', true); inboxLoad('came', true); } }, 4000);
}
// one item's window: the same line and buttons
function inboxDecide(g, items, busy) {
  const p = inboxPlan(g, items, 'one-' + items[0].id, busy), sent = inboxSentNames(items);
  return h('div', {className:'drop-decide'},
    h('div', {className:'drop-proposal'}, h('div', {className:'drop-proposal-line'}, p.line), p.why ? h('p', {className:'drop-why'}, p.why) : null,
      sent.length ? h('p', {className:'drop-state'}, 'Forwarded to ' + inboxAnd(sent)) : null),
    h('div', {className:'drop-actions'}, p.acts));
}
function inboxMeter(value, label) {
  const bar = h('span', {className:'progress', role:'img', 'aria-label':label}, h('span'));
  bar.style.setProperty('--value', Math.max(0, Math.min(100, Number(value) || 0)) + '%');
  return bar;
}
// put by a person (Put, Other ticket, New ticket, on the phone too) or by itself (a guess, a helper, the rules on
// arrival); an old line without `by` counts as a person's when its reason is a put by hand
const inboxPutByYou = it => { const by = String(it?.by || ''); return by ? by.startsWith('human:') : it?.reason === 'put'; };
function inboxPutLine(g, busy) {
  const first = g.items[0], t = first?.ticket || {}, tk = ticketOf(t.id), mine = inboxPutByYou(first), score = mine ? null : first?.guess?.score;
  const ids = g.items.map(it => it.id).join(' ');
  return h('div', {className:'drop-decide'},
    h('div', {className:'drop-proposal'}, h('div', {className:'drop-proposal-line'}, h('span', {className:'eyebrow'}, 'On'),
      h('a', {className:'drop-target', href:'#ticket/' + encodeURIComponent(t.id || '')}, h('span', {className:'mono'}, clean(t.key || tk?.key || '')), clean(tk?.title || '')),
      typeof score === 'number' ? h('span', {className:'drop-sure'}, inboxMeter(score, score + '% sure'), score + '% sure') : null),
    h('p', {className:'drop-why'}, 'Put there by ' + (mine ? 'you ' : 'itself ') + clean(time(first?.at)) + (!mine && first?.guess?.why ? ' · ' + clean(first.guess.why) : ''))),
    h('div', {className:'drop-actions'}, h('button', {type:'button', className:'btn outline sm', 'data-inbox-act':'back', 'data-items':ids, disabled:busy, 'data-key':'back-' + g.batch}, 'Take back into the Inbox')));
}
function inboxBinLine(g, busy) {
  const until = g.items.map(it => it.bin_until).filter(Boolean).sort()[0];
  return h('div', {className:'drop-decide'},
    h('p', {className:'drop-state'}, until ? 'In the bin until ' + clean(time(until)) + '. Then it is gone.' : 'In the bin.'),
    h('div', {className:'drop-actions'}, h('button', {type:'button', className:'btn outline sm', 'data-inbox-act':'restore', 'data-items':g.items.map(it => it.id).join(' '), disabled:busy, 'data-key':'restore-' + g.batch}, 'Put back in the Inbox')));
}
// the bar of picked items (several drops at once): Put N on the first one's proposed ticket, Other ticket, New ticket, Delete
// picked, and still waiting for a click (one the Gatekeeper blocked or a space took since then is no longer in the bar)
const inboxPickable = it => inboxUi.picked.has(it.id) && inboxState(it) === 'click';
function inboxBar() {
  if (inboxUi.view !== 'waiting' || !inboxUi.picked.size || !window.UI?.bulkBar) return null;
  const items = inboxGroups('waiting').flatMap(g => g.items).filter(inboxPickable);
  if (!items.length) return null;
  // picks from drops that propose different tickets get no main ticket: one guess must not carry the others along
  const byDrop = inboxGroups('waiting').map(g => g.items.filter(inboxPickable)).filter(l => l.length);
  const aims = new Set(byDrop.map(l => { const q = inboxProposal(l); return q.kind === 'ticket' ? q.id : q.kind; }));
  const ids = items.map(it => it.id).join(' '), p = aims.size > 1 ? {kind:'mixed'} : inboxProposal(items), n = items.length;
  const actions = [
    p.kind === 'ticket' ? h('button', {type:'button', className:'btn primary sm', 'data-inbox-act':'put', 'data-items':ids, 'data-ticket':p.id, 'data-label':p.key, 'data-key':'bar-put'}, 'Put ' + n + ' on ' + p.key) : null,
    inboxForwardTo().length ? h('button', {type:'button', className:'btn outline sm bar-wide', 'data-inbox-act':'forward', 'data-items':ids, 'data-key':'bar-forward'}, 'Forward') : null,
    h('button', {type:'button', className:'btn ' + (p.kind === 'ticket' ? 'outline bar-wide' : 'primary') + ' sm', 'data-inbox-act':'other', 'data-items':ids, 'data-key':'bar-other'}, p.kind === 'ticket' ? 'Somewhere else' : 'Put…'),
    h('button', {type:'button', className:'btn outline sm bar-wide', 'data-inbox-act':'start', 'data-items':ids, 'data-key':'bar-start'}, INBOX_START),
    h('button', {type:'button', className:'btn outline sm bar-wide', 'data-inbox-act':'new', 'data-items':ids, 'data-key':'bar-new'}, 'New ticket'),
    h('button', {type:'button', className:'btn ghost sm bar-wide', 'data-inbox-act':'delete', 'data-items':ids, 'data-key':'bar-delete'}, 'Delete'),
    // a phone has room for the main button: Other ticket, New ticket and Delete wait in a menu that opens upwards
    h('details', {className:'menu bar-narrow', 'data-key':'bar-more'}, h('summary', {className:'btn icon sm ghost', 'aria-label':'More for the selected items'}, iconEl('more')),
      h('div', {className:'menu-pop', role:'menu'},
        p.kind === 'ticket' ? h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-inbox-act':'other', 'data-items':ids, 'data-key':'bar-more-other'}, 'Somewhere else') : null,
        inboxForwardTo().length ? h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-inbox-act':'forward', 'data-items':ids, 'data-key':'bar-more-forward'}, 'Forward') : null,
        h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-inbox-act':'start', 'data-items':ids, 'data-key':'bar-more-start'}, INBOX_START),
        h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-inbox-act':'new', 'data-items':ids, 'data-key':'bar-more-new'}, 'New ticket'),
        h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-inbox-act':'delete', 'data-items':ids, 'data-key':'bar-more-delete'}, 'Delete')))].filter(Boolean);
  const bar = window.UI.bulkBar({count:n, actions, clear:{label:'Clear', onClick:() => { inboxUi.picked.clear(); render(); }}, label:'Selected items', key:'inbox-bar'});
  return bar;
}

// ---- clicks
const inboxIds = node => String(node?.dataset?.items || '').split(' ').filter(x => INBOX_ITEM.test(x));
const inboxBatchOf = id => [...inboxUi.data.values()].flatMap(d => inboxArr(d?.groups)).find(g => inboxArr(g.items).some(it => it.id === id))?.batch;
async function inboxDo(op, args, ids, said, undo, then) {
  const batches = new Set(ids.map(inboxBatchOf).filter(Boolean));
  for (const b of batches) inboxUi.busy.add(b);
  render();
  const r = await act(op, args);
  for (const b of batches) inboxUi.busy.delete(b);
  if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); render(); return false; }
  for (const id of ids) inboxUi.picked.delete(id);
  inboxReload();
  if (then) { await then(r); return true; }
  window.orch.toast(said, 'ok', undo || undefined);
  return true;
}
const inboxPut = (ids, ticket, label) => inboxDo('inbox.put', {items:ids, ticket}, ids, (ids.length > 1 ? ids.length + ' items put on ' : 'Put on ') + (label || 'the ticket'), () => inboxDo('inbox.back', {items:ids}, ids, 'Back in the Inbox'));
// the new ticket stays when its items go back, so the toast offers "Take back", not "Undo"
const inboxNew = (ids, title = '') => inboxDo('inbox.new', {items:ids, ...(title ? {title} : {})}, ids, 'Made a new ticket from ' + (ids.length > 1 ? ids.length + ' items' : 'it'),
  Object.assign(() => inboxDo('inbox.back', {items:ids}, ids, 'Back in the Inbox. The new ticket stays.'), {label:'Take back'}));
// ORCH-4702: the ticket is made, then its helper starts (the same two ops as New ticket and Start). A start that waits
// in line is no failure; a start that failed leaves the ticket, and the toast says so
const inboxStart = ids => inboxDo('inbox.new', {items:ids}, ids, '', null, async r => {
  const id = r.state?.created?.id;
  const run = id ? await act('run.start', {ticket:id}, {quiet:true}) : {ok:false, text:''};
  const key = clean(ticketOf(id)?.key || 'the ticket');
  if (run.ok) window.orch.toast('Made ' + key + ' and started it', 'ok');
  else if (run.queued) window.orch.toast('Made ' + key + '. Every helper is busy: it starts when one is free.', 'ok');
  else window.orch.toast('Made ' + key + ', but it did not start. ' + (run.text || 'Open it and press Start.'), 'error');
});
const inboxDelete = ids => inboxDo('inbox.delete', {items:ids}, ids, (ids.length > 1 ? ids.length + ' items' : 'It') + ' moved to the bin for 7 days', () => inboxDo('inbox.restore', {items:ids}, ids, 'Back in the Inbox'));
// ORCH-6223: into a space (or out of it: space ''), and what a person decides about the Gatekeeper and the spaces
async function inboxGive(ids, space) {
  const s = inboxSpaces().find(x => x.id === space), name = clean(s?.name || 'the space');
  const g = [...inboxUi.data.values()].flatMap(d => inboxArr(d?.groups)).find(x => inboxArr(x.items).some(it => it.id === ids[0]));
  if (!space) { if (await inboxDo('inbox.space', {items:ids, space:null}, ids, 'Back in the Inbox') && inboxUi.offer && ids.includes(inboxUi.offer.item)) inboxUi.offer = null; return; }
  const same = g && ids.every(id => inboxArr(g.items).some(it => it.id === id));
  const to = inboxMailTo(g), from = clean(inboxArr(g?.items)[0]?.mail_from || ''), lost = !to && inboxArr(g?.items).some(it => it.mail_to);  // no one address: no offer
  const ruled = g && inboxArr(inboxUi.data.get('waiting')?.rules).some(r => r.source === g.source && r.space === space && (to ? r.to === to && (!r.sender || r.sender === from) : !r.to && r.from === g.from));
  const ok = await inboxDo('inbox.space', {items:ids, space}, ids, (ids.length > 1 ? ids.length + ' items' : 'It') + ' went to ' + name, () => inboxUndoGive(ids));
  if (ok && same && !ruled && !lost && g.from && INBOX_RULED[g.source] && inboxMay('inbox.rule')) { inboxUi.offer = {item:ids[0], source:g.source, who:to || clean(g.from_name || g.from), to, sender:from, space, name, done:false}; render(); }
}
// the toast's Undo: the space may have put it on a ticket meanwhile
async function inboxUndoGive(ids) {
  await inboxLoad('came', true);
  const on = inboxArr(inboxUi.data.get('came')?.groups).some(g => inboxArr(g.items).some(it => ids.includes(it.id) && it.ticket?.id));
  return on ? inboxDo('inbox.back', {items:ids}, ids, 'Back in the Inbox') : inboxGive(ids, '');
}
async function inboxSet(key, op, args, said) {
  if (inboxUi.busy.has(key)) return;
  inboxUi.busy.add(key); render();
  const r = await act(op, args);
  inboxUi.busy.delete(key);
  if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); render(); return false; }
  await inboxLoad('waiting', true);
  render();
  if (said) window.orch.toast(said, 'ok');
  return true;
}
async function inboxAlways(on, only) {
  const o = inboxUi.offer;
  if (!o || !await inboxSet('rule', 'inbox.rule', {item:o.item, space:on ? o.space : null, ...(only ? {only_sender:true} : {})}, on ? '' : 'Not any more')) return;
  inboxUi.offer = on ? {...o, only, done:true} : null;
  render();
}
// Forward: the one-click Send of a proposal, and the window behind the Forward button
async function inboxSend(ids, to, more = {}) {
  const names = inboxAnd(to.map(id => clean(inboxForwardTo().find(w => w.id === id)?.name || id)));
  const ok = await inboxDo('inbox.forward', {items:ids, to, ...more}, ids, 'Sent to ' + names + (more.delete ? '. Moved to the bin here.' : ''));
  if (!ok) inboxReload();  // a part may have gone out: the card says which workspace has it
  return ok;
}
function inboxForwardDialog(ids) {
  const items = inboxGroups('waiting', true).flatMap(g => g.items).filter(it => ids.includes(it.id));
  const {d, actions} = dialog('Forward', 'dialog sheet-phone');
  const all = inboxArr(inboxUi.data.get('waiting')?.forward_to), proposed = new Set(inboxSuggested(items).map(w => w.id));
  const boxes = all.map(w => {
    const box = h('input', {type:'checkbox', value:w.id, disabled:!w.ok, 'data-key':'forward-to-' + w.id});
    box.checked = w.ok && proposed.has(w.id);
    const extra = !w.ok ? ' (' + clean(w.why_not || 'takes no files') + ')' : w.partner ? ' (another company: ' + clean(w.partner) + ')' : '';
    return {box, row:h('label', {className:'check-label'}, box, h('span', {}, clean(w.name), extra ? h('span', {className:'meta'}, extra) : null))};
  });
  const why = h('input', {type:'text', className:'input', maxLength:500, 'data-key':'forward-why'});
  const more = h('textarea', {className:'input', rows:4, maxLength:200000, 'data-key':'forward-more'});  // actions.INBOX_CONTEXT_MAX
  const bin = h('input', {type:'checkbox', 'data-key':'forward-delete'});
  const files = items.flatMap(it => inboxArr(it.files).map(f => clean(f.name)));
  const field = (label, input) => h('label', {className:'field'}, h('span', {}, h('span', {}, label), ' ', h('span', {className:'meta'}, '(optional)')), input);
  const send = button('Send', 'primary', async () => {
    const to = boxes.filter(b => b.box.checked).map(b => b.box.value);
    if (!to.length) return;
    send.disabled = true;
    // the window stays until it went out: what was pasted into it is never lost by a send that failed
    if (await inboxSend(ids, to, {...(why.value.trim() ? {note:why.value.trim()} : {}), ...(more.value.trim() ? {context:more.value.trim()} : {}), ...(bin.checked ? {delete:true} : {})})) await window.orch.close(d);
    else send.disabled = false;
  });
  const ready = () => { send.disabled = !boxes.some(b => b.box.checked); };
  for (const b of boxes) b.box.addEventListener('change', ready);
  ready();
  actions.append(send);
  d.append(h('div', {className:'stack-sm dialog-body'},
    h('fieldset', {className:'check-block'}, h('legend', {}, 'To'), boxes.map(b => b.row)),
    field('Why they get it', why),
    field(items.some(it => inboxArr(inboxUi.data.get('waiting')?.groups).some(g => g.source === 'mail' && inboxArr(g.items).includes(it))) ? 'The whole mail, when only its first lines are here' : 'More to send along', more),
    h('p', {className:'meta'}, 'They get ' + (ids.length > 1 ? 'these ' + ids.length + ' items' : 'this item') + ' with every word' + (files.length ? ' and ' + inboxAnd(files) : '') + '. It waits in their Inbox.'),
    h('label', {className:'check-label'}, bin, ' Delete it here after sending')), actions);
  window.orch.open(d);
}
// Other ticket / Put on…: the open tickets, the proposed ones first (pages/chat.js chatPickTickets)
function inboxPick(ids) {
  const spaces = inboxSpaces(), {d, actions} = dialog('Put ' + (ids.length > 1 ? ids.length + ' items' : 'it') + (spaces.length ? '' : ' on'), 'dialog sheet-phone');
  d.classList.add('chat-page', 'chat-contacts');
  const search = h('input', {type:'search', className:'input', 'data-key':'inbox-pick-search', placeholder:spaces.length ? 'Search spaces and tickets' : 'Search tickets', autocomplete:'off'});
  const list = h('div', {className:'chat-contact-list stack', 'data-key':'inbox-pick-list'});
  const items = inboxGroups('waiting', true).flatMap(g => g.items).filter(it => ids.includes(it.id));
  const p = inboxProposal(items);
  let query = '';
  const row = (t, k) => {
    const b = h('button', {type:'button', className:'chat-contact', 'data-key':'inbox-pick-' + k}, h('strong', {}, clean(t.title || t.key)), h('small', {className:'chat-muted'}, clean(t.key || '')));
    b.addEventListener('click', async () => { await window.orch.close(d); inboxPut(ids, t.id, clean(t.key || t.title)); });
    return b;
  };
  const paint = () => {
    const found = typeof chatPickTickets === 'function' ? chatPickTickets(query).rows : [];
    const best = !query && p.kind === 'ticket' ? [{id:p.id, key:p.key, title:p.title}] : [];
    const rows = [...best, ...found.filter(t => !best.some(b => b.id === t.id))].slice(0, query ? 8 : 5);
    const sps = spaces.filter(s => !query || clean(s.name).toLowerCase().includes(query)).map(s => { const b = h('button', {type:'button', className:'chat-contact', 'data-key':'inbox-pick-' + s.id}, inboxSpaceName(s)); b.addEventListener('click', async () => { await window.orch.close(d); inboxGive(ids, s.id); }); return b; });
    list.replaceChildren(...(rows.length || sps.length ? [...sps, ...rows.map(t => row(t, t.id))] : [h('p', {className:'chat-muted'}, query ? 'Nothing matches. Try another word.' : 'No open tickets.')]));
  };
  search.addEventListener('input', () => { query = String(search.value || '').trim().toLowerCase(); paint(); });
  paint();
  d.append(h('label', {className:'field'}, spaces.length ? 'Which space or ticket?' : 'Which ticket?', search), list, actions);
  window.orch.open(d);
  search.focus();
}
// one item opened: the picture big (only pictures show here), then Time, Place, Camera, From and File, its proposal and buttons
function inboxOpen(id) {
  // a row under Came in is in the came list only
  const views = inboxUi.view === 'waiting' ? ['waiting', 'came'] : [inboxServerView(inboxUi.view)];
  const g = views.flatMap(v => inboxArr(inboxUi.data.get(v)?.groups)).find(x => inboxArr(x.items).some(it => it.id === id));
  const it = inboxArr(g?.items).find(x => x.id === id);
  if (!it) return;
  const f = inboxArr(it.files)[0], meta = f?.meta || {}, name = inboxItemName(it), [from] = inboxFrom(g);
  const {d} = dialog(name, 'dialog item-dialog sheet-phone');
  const view = f ? inboxFileView(it, f, name) : h('p', {className:'item-words'}, clean(it.text || it.summary || ''));
  const words = f && it.text ? h('p', {className:'item-words'}, clean(it.text)) : null;
  const fact = (k, v) => v ? h('div', {}, h('dt', {}, k), h('dd', {}, v)) : null;
  const facts = h('dl', {className:'item-facts'},
    fact('Time', inboxTaken(meta) || clean(time(it.came_at))), fact('Place', inboxPlace(meta)), fact('Camera', clean(meta.camera || '')),
    fact('From', from.replace(/^from /, '').replace(/^./, c => c.toUpperCase())),
    fact('File', f ? inboxType(f) + ' · ' + inboxSize(f.size) : 'Text'));
  const file = f && f.here && !f.inline ? h('a', {className:'btn outline sm', href:inboxFileUrl(it, f), download:clean(f.name || 'file'), 'data-key':'item-download'}, 'Download ' + clean(f.name || 'file')) : null;
  const decide = inboxUi.view === 'waiting' && !it.ticket?.id ? inboxDecide(g, [it], inboxUi.busy.has(g.batch)) : null;
  const note = inboxUi.view === 'waiting' && g.items.length > 1 ? h('p', {className:'meta'}, 'One of ' + g.items.length + ' in this drop. The buttons here move only this one.') : null;
  d.append(...[view, words, facts, file, decide, note].filter(Boolean));
  d.addEventListener('click', e => { if (e.target.closest('[data-inbox-act]')) window.orch.close(d); }, true);
  window.orch.open(d);
}
document.addEventListener('click', e => {
  const c = e.target.closest?.('[data-inbox-act]');
  if (!c || c.getAttribute('aria-disabled') === 'true' || c.disabled) return;
  const a = c.dataset.inboxAct, ids = inboxIds(c);
  if (a === 'pick') {
    if (e.target.closest('.drop-tile-open')) return;
    const id = c.dataset.item; inboxUi.picked.has(id) ? inboxUi.picked.delete(id) : inboxUi.picked.add(id); render(); return;
  }
  e.preventDefault();
  c.closest('details.menu')?.removeAttribute('open');
  if (a === 'view') { inboxShow(c.dataset.view); return; }
  if (a === 'choose') {  // a picker of its own: a redraw of the page cannot take it away while it is open
    const pick = document.createElement('input');
    pick.type = 'file'; pick.multiple = true;
    pick.onchange = () => inboxDropFiles([...pick.files], '');
    pick.click(); return;
  }
  if (a === 'retry') { inboxUi.failed.clear(); inboxLoad(inboxUi.view, true); return; }
  if (a === 'open') { e.stopPropagation(); inboxOpen(c.dataset.item); return; }
  if (a === 'put') { inboxPut(ids, c.dataset.ticket, c.dataset.label); return; }
  if (a === 'other') { inboxPick(ids); return; }
  if (a === 'send') { inboxSend(ids, String(c.dataset.to || '').split(' ').filter(Boolean)); return; }
  if (a === 'forward') { inboxForwardDialog(ids); return; }
  if (a === 'new') { inboxNew(ids, c.dataset.title); return; }
  if (a === 'space') { inboxGive(ids, c.dataset.space || ''); return; }
  if (a === 'through') { inboxDo('inbox.through', {items:ids}, ids, 'Let through. It waits like any other item.'); return; }
  if (a === 'keeper') { inboxSet('keeper', 'inbox.gatekeeper', {on:c.dataset.on === 'true'}, 'Gatekeeper ' + (c.dataset.on === 'true' ? 'on' : 'off')); return; }
  if (a === 'level') { inboxSet('level-' + c.dataset.space, 'inbox.level', {space:c.dataset.space, level:c.dataset.level}); return; }
  if (a === 'always' || a === 'not-always') { inboxAlways(a === 'always', a === 'always' ? c.dataset.only === 'true' : inboxUi.offer?.only === true); return; }
  if (a === 'offer-close') { inboxUi.offer = null; render(); return; }
  if (a === 'forget') { inboxSet('rule', 'inbox.rule', {forget:[c.dataset.source, c.dataset.from]}, 'It waits in the Inbox from now on'); return; }
  if (a === 'start') { inboxStart(ids); return; }
  if (a === 'delete') { inboxDelete(ids); return; }
  if (a === 'restore') { inboxDo('inbox.restore', {items:ids}, ids, 'Back in the Inbox'); return; }
  if (a === 'back') { inboxDo('inbox.back', {items:ids}, ids, 'Back in the Inbox, waiting'); return; }
  if (a === 'undo-today') { const t = inboxPutToday(); if (t.length) inboxDo('inbox.back', {items:t}, t, t.length + ' back in the Inbox'); return; }
  if (a === 'sort') { inboxSortSet(c); return; }
});
document.addEventListener('change', e => {
  const to = e.target?.dataset?.inboxAddress;
  if (to) {
    const sender = e.target.dataset.sender, space = e.target.value || null;
    inboxSet('rule', 'inbox.rule', {address:to, space, ...(sender ? {sender} : {})}, space ? 'Mail to ' + to + (sender ? ' from ' + sender : '') + ' goes to ' + e.target.selectedOptions[0].textContent : sender ? 'It goes where the rest goes' : 'It waits in the Inbox from now on');
    return;
  }
  const ids = e.target?.dataset?.inboxPick;
  if (!ids) return;
  for (const id of ids.split(' ')) e.target.checked ? inboxUi.picked.add(id) : inboxUi.picked.delete(id);
  render();
});
// a menu that closes forgets its search
document.addEventListener('toggle', e => {
  const box = !e.target?.open && e.target?.matches?.('details.ib-other') ? e.target.querySelector('[data-inbox-else]') : null;
  if (box && inboxUi.find.delete(box.dataset.inboxElse)) { box.value = ''; render(); }
}, true);
document.addEventListener('input', e => {
  const find = e.target?.dataset?.inboxElse;
  if (find) {
    inboxUi.find.set(find, String(e.target.value || ''));
    e.target.nextElementSibling?.replaceChildren(...inboxElseRows(e.target.dataset.items, String(e.target.value || '')));
    return;
  }
  if (!e.target?.matches?.('[data-inbox-search]')) return;
  inboxUi.q = String(e.target.value || '');
  render();
});

// ---- drag and drop onto the page: the files (and dropped words) become one drop of the person's
const inboxDragHas = e => !snapshot && route().kind === 'inbox' && [...(e.dataTransfer?.types || [])].some(t => t === 'Files' || t === 'text/plain');
document.addEventListener('dragover', e => {
  if (!inboxDragHas(e)) return;
  e.preventDefault();
  if (!inboxUi.dragging) { inboxUi.dragging = true; document.querySelector('[data-inbox-page]')?.setAttribute('data-dragging', 'true'); }
});
document.addEventListener('dragleave', e => {
  if (!inboxUi.dragging || (e.relatedTarget && document.documentElement.contains(e.relatedTarget))) return;
  inboxUi.dragging = false; document.querySelector('[data-inbox-page]')?.setAttribute('data-dragging', 'false');
});
document.addEventListener('drop', async e => {
  if (!inboxDragHas(e)) return;
  e.preventDefault();
  inboxUi.dragging = false;
  document.querySelector('[data-inbox-page]')?.setAttribute('data-dragging', 'false');
  const files = [...(e.dataTransfer.files || [])], text = files.length ? '' : String(e.dataTransfer.getData('text/plain') || '').trim();
  await inboxDropFiles(files, text);
});
async function inboxDropFiles(files, text) {
  const big = files.filter(f => f.size > INBOX_DROP_MAX);
  if (big.length) { window.orch.toast(clean(big[0].name) + ' is over 20 MB. Drop a smaller file.', 'error'); return; }
  if (!files.length && !text) return;
  const read = f => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result || '')); r.onerror = no; r.readAsDataURL(f); });
  let list;
  try { list = await Promise.all(files.map(async f => { const url = await read(f); return {name:f.name, data:url.slice(url.indexOf(',') + 1)}; })); }
  catch (_) { window.orch.toast('Those files could not be read. Drop them again.', 'error'); return; }
  const r = await act('inbox.drop', {...(text ? {text} : {}), ...(list.length ? {files:list} : {})});
  if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); return; }
  inboxShow('waiting');
  inboxReload();
  const failed = inboxArr(r.state?.drop_result?.failed);  // ORCH-6226: some went in, some did not: said, never "3 files in the Inbox"
  if (failed.length) { window.orch.toast(`${failed.length} of ${files.length + (text ? 1 : 0)} not added: ${clean(failed[0])}`, 'error'); return; }
  window.orch.toast(files.length ? (files.length === 1 ? clean(files[0].name) : files.length + ' files') + ' in the Inbox' : 'In the Inbox', 'ok');
}

// ---- Settings › Inbox: one row per source, its switch and level (ORCH-4547: open from the start). codeOnly: only a
// clear booking code goes by itself (the owner's pick A on ORCH-4499), so there is no level to choose.
const INBOX_SOURCES = [
  {key:'phone', sources:['phone'], name:'Your phone', icon:'phone'},
  {key:'computer', sources:['computer'], name:'This computer', icon:'monitor'},
  {key:'mail', sources:['mail'], name:'Mail', icon:'mail', outside:true, codeOnly:true},
  {key:'webhook', sources:['webhook'], name:'Website forms', icon:'note', outside:true, codeOnly:true},
  {key:'apps', sources:['tool', 'workspace'], name:'Other apps', icon:'cards', outside:true}];
const INBOX_LEVELS = [60, 70, 80, 90];
const INBOX_LOWER_AFTER = 30;  // decisions before orch suggests a lower level
// shown once, in its row, right after a source from outside is turned on (the same words: inbox_drop.OUTSIDE_NOTE)
const INBOX_OUTSIDE_NOTE = 'A sender can be faked. What orch puts on a ticket stays marked as from outside, and a helper on that ticket may read it.';
function inboxSettingsPanel() {
  const d = inboxUi.data.get('waiting');
  inboxLoad('waiting');
  if (!d) return h('div', {'data-key':'inbox-settings-loading', 'aria-busy':'true'}, skeletonFor('section'));
  const dec = d.decisions || {}, on = new Set(inboxArr(d.sort_on)), sure = d.sure || {};
  const rows = INBOX_SOURCES.map(s => {
    const done = s.sources.reduce((a, x) => a + (dec[x]?.decided || 0), 0), ok = s.sources.reduce((a, x) => a + (dec[x]?.accepted || 0), 0);
    const own = s.sources.find(x => sure.by_source?.[x] != null);  // a row of two sources: the level is kept for one of them
    const isOn = s.sources.every(x => on.has(x)), level = Number(own ? sure.by_source[own] : sure.default ?? 80);
    const busy = inboxUi.busy.has('sort-' + s.key);
    const count = done ? 'You accepted ' + ok + ' of ' + done + ' proposal' + (done === 1 ? '' : 's') : 'No decisions yet';
    const levels = h('span', {className:'segmented', role:'radiogroup', 'aria-label':'How sure for ' + s.name},
      INBOX_LEVELS.map(v => h('button', {type:'button', className:'btn', role:'radio', 'aria-checked':String(v === level), disabled:busy,
        'data-inbox-act':'sort', 'data-source':s.key, 'data-on':String(isOn), 'data-sure':String(v), 'data-key':'sure-' + s.key + '-' + v}, v + '%')));
    const sw = h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':String(isOn), disabled:busy, 'aria-label':'Put on the proposed ticket by itself: ' + s.name,
      'data-inbox-act':'sort', 'data-source':s.key, 'data-on':String(!isOn), 'data-key':'switch-' + s.key});
    const lower = !s.codeOnly && done >= INBOX_LOWER_AFTER && ok / done >= 0.9 && level > INBOX_LEVELS[0] ? level - 10 : 0;
    const more = isOn && inboxUi.note === s.key
      ? h('span', {className:'source-more', role:'status'}, INBOX_OUTSIDE_NOTE)
      : lower ? h('span', {className:'source-more'}, 'You accepted most proposals from ' + (s.key === 'phone' ? 'your phone' : s.name.toLowerCase()) + '. You could lower the level.',
        h('button', {type:'button', className:'btn outline sm', 'data-inbox-act':'sort', 'data-source':s.key, 'data-on':String(isOn), 'data-sure':String(lower), disabled:busy, 'data-key':'lower-' + s.key}, 'Set ' + lower + '%')) : null;
    return h('div', {className:'source-row', 'data-key':'source-' + s.key}, iconEl(s.icon),
      h('span', {className:'source-name'}, h('strong', {}, s.name), h('small', {}, (s.outside ? 'From outside · ' : '') + count)),
      s.codeOnly ? h('span', {className:'source-level'}, 'Only a clear booking code') : h('span', {className:'source-level'}, 'When at least', levels, 'sure'),
      h('span', {className:'source-switch'}, h('span', {'aria-hidden':'true'}, isOn ? 'On' : 'Off'), sw), more);
  });
  return h('div', {className:'stack', 'data-key':'inbox-settings'},
    h('div', {className:'stack-sm'}, h('p', {className:'muted'}, 'A drop that names its ticket goes there at once. For the rest orch proposes a ticket and you decide.')),
    h('div', {className:'stack-sm'}, h('h3', {}, 'Put on the proposed ticket by itself'), h('p', {className:'meta'}, 'Per source: turn it on and say how sure orch has to be. Below that level the drop waits in the Inbox.')),
    h('div', {className:'source-rows'}, rows),
    inboxAddresses(d),
    inboxRules(d),
    h('ul', {className:'meta stack-sm'}, h('li', {}, 'It only adds a note to a ticket that exists. It never makes a ticket and never starts a helper.'),
      h('li', {}, 'From mail, website forms and tools only a clear booking code goes by itself. For the rest you decide.'),
      h('li', {}, 'Everything put by itself shows at the top of the Inbox, with Undo. Today: ' + (d.counts?.put_by_itself_today || 0) + '. ', h('a', {href:'#inbox'}, 'Back to the Inbox'))));
}
// ORCH-7007: each own mail address with a rule or waiting mail, and where its mail goes; one sender there under it
function inboxAddresses(d) {
  const list = inboxArr(d.addresses), lost = Number(d.unreadable_to) || 0, may = inboxMay('inbox.rule'), off = !may || inboxUi.busy.has('rule');
  if (!list.length && !lost) return null;
  const pick = (to, now, sender) => {
    const spaces = inboxArr(d.spaces).map(s => [s.id, clean(s.name)]);
    if (now && !spaces.some(s => s[0] === now)) spaces.unshift([now, clean(inboxArr(d.rules).find(r => r.space === now)?.name || 'A finished space')]);
    const s = h('select', {className:'input', 'aria-label':'Where mail to ' + to + (sender ? ' from ' + sender : '') + ' goes', 'data-inbox-address':to, 'data-sender':sender || null,
      disabled:off, title:may ? null : 'Only the owner changes this.', 'data-key':'address-pick-' + to + '-' + (sender || '')},
    h('option', {value:''}, sender ? 'Same as the rest' : 'You choose'), spaces.map(([v, words]) => h('option', {value:v}, words)));
    s.value = now || '';
    return s;
  };
  const row = (to, sender, now, small) => h('div', {className:'source-row', 'data-key':'address-' + to + '-' + (sender || '')}, iconEl(sender ? 'user' : 'mail'),
    h('span', {className:'source-name'}, h('strong', {}, sender || to), h('small', {}, small)), h('span', {className:'source-level'}, now ? 'goes to' : ''), h('span', {className:'source-switch'}, pick(to, now, sender)));
  return h('div', {className:'stack-sm', 'data-key':'inbox-addresses'}, h('h3', {}, 'Your mail addresses'),
    h('p', {className:'meta'}, 'Say where mail to each address goes. Mail to a new address waits in the Inbox until you choose.'),
    list.length ? h('div', {className:'source-rows'}, list.flatMap(a => [row(clean(a.to), '', a.space, a.waiting ? a.waiting + (a.waiting === 1 ? ' mail waits' : ' mails wait') : 'Nothing waits'),
      ...inboxArr(a.senders).map(x => row(clean(a.to), clean(x.sender), x.space, 'Only this sender, to ' + clean(a.to)))])) : null,
    Number(d.addresses_more) ? h('p', {className:'meta'}, 'And ' + d.addresses_more + ' more. Their mail waits in the Inbox.') : null,
    lost ? h('p', {className:'meta'}, (lost === 1 ? '1 mail waits' : lost + ' mails wait') + ' with an address orch cannot read.') : null);
}
// ORCH-6223: "Always for this sender", each with a way back
function inboxRules(d) {
  const rules = inboxArr(d.rules).filter(r => !r.to), may = inboxMay('inbox.rule');
  if (!rules.length) return null;
  return h('div', {className:'stack-sm', 'data-key':'inbox-rules'}, h('h3', {}, 'Always to a space'),
    h('div', {className:'source-rows'}, rules.map(r => h('div', {className:'source-row', 'data-key':'rule-' + r.source + '-' + r.from}, iconEl((INBOX_OUTSIDE[r.source] || ['', 'phone'])[1]),
      h('span', {className:'source-name'}, h('strong', {}, clean(r.from)), h('small', {}, (INBOX_OUTSIDE[r.source] || ['Your phone'])[0])),
      h('span', {className:'source-level'}, (r.bare_only ? 'only mail without an address goes to ' : 'goes to ') + clean(r.name)),
      h('span', {className:'source-switch'}, h('button', {type:'button', className:'btn outline sm', 'data-inbox-act':'forget', 'data-source':r.source, 'data-from':r.from, disabled:!may || inboxUi.busy.has('rule'), title:may ? null : 'Only the owner changes this.', 'data-key':'forget-' + r.source + '-' + r.from}, 'Remove'))))));
}
async function inboxSortSet(c) {
  const s = INBOX_SOURCES.find(x => x.key === c.dataset.source);
  if (!s) return;
  const args = {sources:s.sources, on:c.dataset.on === 'true', ...(c.dataset.sure ? {sure:Number(c.dataset.sure)} : {})};
  inboxUi.busy.add('sort-' + s.key); render();
  const r = await act('inbox.sort', args);
  inboxUi.busy.delete('sort-' + s.key);
  if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); render(); return; }
  if (c.getAttribute('role') === 'switch') inboxUi.note = args.on && s.outside ? s.key : '';
  await inboxLoad('waiting', true);
  window.orch.toast(s.name + ': ' + (args.on ? 'put by itself' + (args.sure ? ' when at least ' + args.sure + '% sure' : '') : 'proposals only'), 'ok');
}
