/* screens (draft A "Messenger", ORCH-4141): on a computer the list at the left (Chats / Tickets / Needs you) and the
   open chat, ticket, new ticket or settings at the right; on a phone one pane at a time with the bottom bar Chats /
   Tickets / Needs you / Settings, and an open chat, ticket or new ticket takes the whole screen. */
  const wsb = (w) => `<span class="presence"><span class="wsb s32" data-c="${esc(w.c)}" aria-hidden="true"><b>${esc(R.initials(w.name))}</b></span><span class="presence-dot${reachable(w) ? ' ready' : ''}"></span></span>`;
  const presenceWord = (w) => { const p = P.offline && w.last_seen ? { word: 'Last seen', at: w.last_seen } : R.presence(w.last_seen, relayNow()); return p.at ? p.word + ' ' + when(p.at) : p.word; };
  const badge = (st) => st === 'accepted' ? `<span class="badge done">${ic('check', 12)}${esc(STATUS[st])}</span>` : `<span class="badge ${st}">${esc(STATUS[st])}</span>`;
  const fileChip = (f) => `<span class="file-chip"><span class="file-type">${esc(((f.name || '').split('.').pop() || 'file').slice(0, 4).toUpperCase())}</span><span><strong>${esc(f.name)}</strong><br><span class="meta">${esc(size(f.size))}</span></span></span>`;
  const size = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round((n || 0) / 1024)) + ' KB');
  // A file I sent, in my bubble: a picture with a preview that opens large, any other file a row that opens it.
  function sentFiles(files) {
    const pics = [], rest = [];
    for (const f of files) (f.blob_id && IMG_MIME.has(f.mime) && blobUrl(f.blob_id) !== null ? pics : rest).push(f);
    const data = (f) => `data-name="${esc(f.name)}"`;
    const pic = (f) => { const u = blobUrl(f.blob_id); return `<button type="button" class="msg-pic" data-picture="${esc(f.blob_id)}" ${data(f)}>${u ? `<img src="${esc(u)}" alt="">` : '<span class="skeleton"></span>'}<span class="x-pic-cap meta">${esc(f.name)} · ${esc(size(f.size))} · tap to open</span></button>`; };
    const row = (f) => (f.blob_id ? `<button type="button" class="file-chip msg-file" data-download="${esc(f.blob_id)}" ${data(f)}><span class="file-type">${esc(((f.name || '').split('.').pop() || 'file').slice(0, 4).toUpperCase())}</span><span class="x-file-words"><strong class="truncate">${esc(f.name)}</strong><span class="meta">${esc(size(f.size))} · tap to open</span></span></button>` : fileChip(f));
    return (pics.length ? `<div class="msg-pics" data-count="${pics.length}">${pics.map(pic).join('')}</div>` : '') + rest.map(row).join('');
  }
  // The files of an orch.msg/2 item, shown like my own. Its workspace names no file type: a picture is known by its name.
  const picMime = (n) => ({ png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', gif: 'image/gif' })[String(n || '').split('.').pop().toLowerCase()];
  const v2Files = (m) => (Array.isArray(m.attachments) ? m.attachments : []).filter((a) => a && /^b_/.test(a.id || '')).map((a) => ({ blob_id: a.id, name: a.name, size: a.size, mime: a.mime || picMime(a.name) }));
  const firstLine = (s) => String(s || '').split('\n')[0].trim();

  // ---- what waits for the person, from every workspace ----
  function openQs() { return D.questions.filter((q) => !V.answered[q.message.id] && wsById(q.message.from)); }
  // Each entry knows its workspace, its ticket (null = the workspace's own chat) and what is kept of it once it is marked as read.
  function needsOpen() {
    const out = openQs().map((q) => { const b = q.message.body || {}, x = b.question || b; return { at: q.message.created_at, q, id: q.message.id, ws: q.message.from, ticket: q.message.ticket || null, words: [x.text, x.options] }; });
    for (const m of F.rows) if (isCard(m) && wsById(wsOfItem(m)) && cardOpen(m)) out.push({ at: m.created_at, m, id: m.id, ws: wsOfItem(m), ticket: tidOf(m) || null, words: [m.summary, m.details, (m.request || {}).options, (m.command || {}).title, (m.command || {}).task] });
    return out.sort((a, b) => Date.parse(b.at || 0) - Date.parse(a.at || 0));
  }
  const isRead = (it) => { const was = hereLoad().read[it.id]; return was !== undefined && was === R.stampOf(it.words); };
  // the list, the red number and the icon: without what was marked as read in this browser (ORCH-6352)
  const needsItems = () => needsOpen().filter((it) => !isHiddenHere(it.ws) && !isRead(it));
  const needsRead = () => needsOpen().filter((it) => !isHiddenHere(it.ws) && isRead(it));
  const wsNeeds = (ws) => needsOpen().filter((it) => it.ws === ws && !isRead(it)).length;
  function ticketsShown() {
    const open = new Map(), read = new Set(needsRead().map((it) => it.ws + '/' + it.ticket));
    for (const it of needsItems()) open.set(it.ws + '/' + it.ticket, (open.get(it.ws + '/' + it.ticket) || 0) + 1);
    return D.tickets.filter((t) => wsById(t.ws) && !isHiddenHere(t.ws)).map((t) => ({ ...t, status: status(t), open: open.get(t.id) || 0, read: read.has(t.id) && !open.has(t.id), review: D.questions.some((q) => q.message.from === t.ws && q.message.ticket === t.ticket && isReviewQ(q) && !V.answered[q.message.id]) }));
  }

  // The newest line of a workspace, its own chat and its tickets together, as the phone's chat list shows it.
  function chatLast(ws) {
    let best = wsLast(ws);
    for (const t of D.tickets) if (t.ws === ws && t.last && (!best || Date.parse(t.at || 0) > Date.parse(best.at || 0))) best = { at: t.at, text: firstLine(t.last), me: false };
    for (const q of openQs()) if (q.message.from === ws && (!best || Date.parse(q.message.created_at) >= Date.parse(best.at || 0))) { const b = q.message.body || {}; best = { at: q.message.created_at, text: (b.question || b).text, me: false }; }
    return best;
  }

  // The newest line of a workspace's own chat (no ticket), as the phone's list shows it (ORCH-3183): without it a
  // new note from the workspace was invisible in the list until the chat was opened. Old texts and feed items both. A group's text stands in its
  // own room, here as in the open chat (ORCH-5891).
  function wsLast(ws) {
    let best = null;
    const take = (at, text, me, who) => {
      text = String(text || '').split('\n')[0].trim();
      if (text && (!best || Date.parse(at) > Date.parse(best.at))) best = { at, text, me, who };
    };
    for (const it of D.messages) {
      const m = it && it.message;
      if (m && !m.ticket && !(m.body && m.body.group) && !(m.from === ws && R.isMark(m.body)) && (m.from === ws || (isDev(m.from) && m.to === ws))) take(m.created_at, m.body && m.body.text, m.from !== ws);
    }
    for (const m of v2Of(ws, null)) {
      if (m.kind !== 'message' || ['answer', 'decision', 'receipt'].includes(m.subtype)) continue; // a card's label
      take(m.created_at, m.summary || (m.body && m.body.text), isDev(m.from) && isMine(m.from), isDev(m.from) ? SOMEONE : '');
    }
    return best;
  }


  // ---- the list ----
  const LOADING = '<div class="stack" aria-busy="true" aria-label="Loading"><span class="skeleton line short"></span>' + '<span class="skeleton sk-row"></span>'.repeat(4) + '</div>';
  function listHtml(needN) {
    const tab = V.tab === 'settings' ? V.lastList || 'chats' : V.tab;
    const heading = { chats: 'Chats', tickets: 'Tickets', needs: 'Needs you', start: 'Your workspaces' }[tab];
    // one h1 on the screen: next to an open pane (a computer) the list's heading is the second level
    const hl = V.kind && !matchMedia('(max-width:720px)').matches ? 'h2' : 'h1';
    let h = `<div class="x-list-h"><${hl} class="x-h">${heading}</${hl}>${D.ws.length ? `<button type="button" class="btn outline sm" data-go="new">${ic('pencil', 16)}New ticket</button>` : ''}</div>
      <div class="segmented wide-only x-filter" role="group" aria-label="Show">${['chats', 'tickets', 'needs', 'start'].map((k) => `<button type="button" class="btn" data-tab="${k}" aria-pressed="${tab === k}">${{ chats: 'Chats', tickets: 'Tickets', needs: 'Needs you', start: 'Start' }[k]}${k === 'needs' && needN ? ` <span class="count">${needN}</span>` : ''}</button>`).join('')}</div>`;
    if (tab === 'chats') { const row = installRow(); h += row || notifyRow(); }
    if (!D.loaded) return h + LOADING;
    // ORCH-4249: Your workspaces lists every right, also where the web app is off
    if (tab === 'start' && Array.isArray(D.places)) return h + startHtml();
    const none = R.noWorkspace(D.places);
    if (!D.ws.length) return h + `<div class="empty-state"><span class="ico">${ic('chat', 20)}</span><strong>${none.title}</strong><p>${none.text}</p></div>`;
    if (F.filling && !F.kept) h += `<span class="badge" role="status" data-feed-loading><span class="dot working" aria-hidden="true"></span> Loading messages…</span>`;
    if (tab === 'chats') return h + chatsHtml() + groupsListHtml() + hiddenHereHtml();
    if (tab === 'tickets') return h + ticketsHtml();
    if (tab === 'start') return h + startHtml();
    return h + needsHtml();
  }
  // the chats, the newest first, without the ones hidden in this browser (more.js)
  const chatOrder = () => shownWs().map((w) => ({ w, last: chatLast(w.id) })).sort((a, b) => Date.parse((b.last && b.last.at) || 0) - Date.parse((a.last && a.last.at) || 0));
  function chatsHtml() {
    const rows = chatOrder();
    if (!rows.length) return '<p class="muted x-list-note" data-all-hidden>All workspaces are hidden in this browser.</p>';
    return `<div class="b-group" role="list">${rows.map(({ w, last }) => {
      const n = unreadOf(w.id, null) + D.tickets.filter((t) => t.ws === w.id).reduce((a, t) => a + unreadOf(t.ws, t.ticket), 0), need = wsNeeds(w.id);
      return `<div class="x-chat-row" role="listitem"><button type="button" class="b-row x-chat" data-open-chat="${esc(w.id)}" aria-current="${V.kind === 'chat' && V.id === w.id}">${wsb(w)}
        <span class="grow"><span class="x-line"><strong class="truncate">${esc(w.name)}</strong>${last ? `<time class="meta">${esc(when(last.at))}</time>` : ''}</span>
        <span class="x-line"><span class="truncate muted">${last ? esc((last.me ? 'You' : last.who || 'Helper') + ': ' + last.text) : 'Write here at any time.'}</span>${n ? `<span class="count" aria-label="${n} new">${n}</span>` : ''}</span>
        <span class="x-line"><span class="meta">${esc(presenceWord(w))}</span>${need ? `<span class="badge needs">Needs you ${need}</span>` : ''}</span></span></button>${chatMenu(w, n || need)}</div>`;
    }).join('')}</div>`;
  }
  function ticketsHtml() {
    const all = ticketsShown(), f = hereLoad().filter, ids = shownWs().map((w) => w.id), groups = R.ticketGroups(R.ticketFilter(all, f, ids));
    if (!groups.length && all.length) return ticketFilterHtml() + `<div class="empty-state"><span class="ico">${ic('ticket', 20)}</span><strong>Nothing here</strong><p>${esc(R.filterHides(f, R.ticketPicked(f, ids).map((id) => wsById(id).name), all.length))}</p><button type="button" class="btn outline" data-ticket-show-all>Show all tickets</button></div>`;
    if (!groups.length) return D.ws.length && !ids.length ? '<p class="muted x-list-note">All workspaces are hidden in this browser.</p>' : `<div class="empty-state"><span class="ico">${ic('ticket', 20)}</span><strong>No tickets yet</strong><p>Write what you need under New ticket, and a helper starts on it.</p></div>`;
    return ticketFilterHtml() + groups.map((g) => `<section class="card short-group" aria-label="${esc(g.title)}"><div class="card-h x-group-h"><strong>${esc(g.title)}</strong><span class="count">${g.items.length}</span></div>
      ${g.items.map((t) => { const w = wsById(t.ws), v = t.view || {}, away = t.status === 'working' && awayNow(w), tone = t.read ? 'info' : t.status === 'needs' || t.status === 'review' ? 'attn' : t.status === 'done' ? 'ok' : 'info';
        const side = away ? '' : t.status === 'working' && v.total ? `<span class="progress-steps x-steps" role="img" aria-label="${v.done || 0} of ${v.total} steps done">${Array.from({ length: Math.min(v.total, 8) }, (_, i) => `<span class="${i < (v.done || 0) ? 'done' : i === (v.done || 0) ? 'doing' : ''}"></span>`).join('')}</span>` : t.read ? '<span class="badge">Read</span>' : badge(t.status === 'needs' && t.review ? 'review' : t.status);
        return `<button type="button" class="short-row" data-open-ticket="${esc(t.id)}" aria-current="${V.kind === 'ticket' && V.id === t.id}"><span class="short-ic" data-tone="${tone}">${ic(t.status === 'needs' ? (t.review ? 'cards' : 'comment') : t.status === 'done' ? 'check' : 'bolt', 16)}</span>
          <span class="grow"><span class="short-title">${t.key ? `<span class="key">${esc(t.key)}</span> ` : ''}${esc(t.title)}</span><span class="short-fact${t.status === 'working' ? ' wrap' : ''}">${esc((w ? w.name + ' · ' : '') + R.ticketFact(t, away))}</span></span><span class="short-side">${side}</span></button>`; }).join('')}</section>`).join('');
  }
  // The filter on top of Tickets (ORCH-6353). The last choice is there at the next start: no setting beside it.
  function ticketFilterHtml() {
    const f = hereLoad().filter, all = shownWs().slice().sort((a, b) => a.name.localeCompare(b.name)), picked = R.ticketPicked(f, all.map((w) => w.id));
    const words = picked.length ? R.namesLine(picked.map((id) => wsById(id).name)) : 'All workspaces';
    const row = (id, name, on) => `<button type="button" class="menu-item" role="menuitemcheckbox" aria-checked="${on}" data-ticket-ws="${esc(id)}"><span class="x-tick${on ? ' done' : ''}" aria-hidden="true">${on ? ic('check', 14) : ''}</span><span class="grow truncate">${esc(name)}</span></button>`;
    return `<div class="x-ticket-filter"><div class="segmented" role="group" aria-label="Show tickets">${R.TICKET_SHOW.map(([k, t]) => `<button type="button" class="btn" data-ticket-show="${k}" aria-pressed="${f.show === k}">${t}</button>`).join('')}</div>${all.length > 1 ? `
      <details class="dropdown" data-place-menu="tickets"${V.placeMenu === 'tickets' ? ' open' : ''}><summary class="btn ghost sm" aria-label="Workspaces: ${esc(words)}"><span class="truncate">${esc(words)}</span>${ic('chevron-down', 14)}</summary><div class="menu-pop" role="menu" aria-label="Workspaces">${row('', 'All workspaces', !picked.length)}${all.map((w) => row(w.id, w.name, picked.includes(w.id))).join('')}</div></details>` : ''}</div>`;
  }
  // one entry of Needs you; `can`: with Mark as read under it (the whole ticket is read, nothing is answered)
  const needsCard = (it, can) => `<div class="x-needs-v2">${it.q ? questionCard(it.q, 'needs') : `<p class="meta">${esc((wsById(it.ws) || {}).name || '')}</p>${v2Html(it.m)}`}${can ? `<button type="button" class="btn ghost sm" data-mark-read="${esc(it.ws + '/' + (it.ticket || ''))}">${ic('check', 14)}Mark as read</button>` : ''}</div>`;
  // the way back to what was marked as read: a quiet line at the end
  function needsReadHtml() {
    const items = needsRead();
    return items.length ? `<details class="x-fold x-away" data-needs-read${V.readOpen ? ' open' : ''}><summary class="btn ghost sm"><span class="chev" aria-hidden="true"></span>${items.length} read, still open</summary>
      <p class="meta x-list-note">Reading answers nothing: these are still open on their tickets and on your computer.</p><div class="x-needs">${items.map((it) => needsCard(it, false)).join('')}</div></details>` : '';
  }
  // nothing waits: what is going on, in the rows of the Tickets list (ORCH-6361)
  function idleHtml() {
    const day = new Date(); day.setHours(0, 0, 0, 0);
    const l = R.idleLists(ticketsShown(), shownWs().filter(awayNow).map((w) => w.id), day.getTime());
    const part = (title, rows, icon, tone) => (!rows.length ? '' : `<section class="card short-group" aria-label="${title}" data-idle><div class="card-h x-group-h"><strong>${title}</strong></div>${rows.map((r) => {
      const t = tById(r.id), w = wsById(t.ws);
      return `<button type="button" class="short-row" data-open-ticket="${esc(t.id)}"><span class="short-ic" data-tone="${tone}">${ic(icon, 16)}</span><span class="grow"><span class="short-title">${t.key ? `<span class="key">${esc(t.key)}</span> ` : ''}${esc(t.title)}</span><span class="short-fact wrap">${esc([w && w.name, r.line].filter(Boolean).join(' · '))}</span></span><span class="short-side"><time class="meta">${esc(when(t.at))}</time></span></button>`;
    }).join('')}</section>`);
    return part('Working now', l.working, 'bolt', 'info') + part('Finished today', l.finished, 'check', 'ok');
  }
  // After an answer in an open chat: the next one that waits for the person (ORCH-6361). Another chat, or the x, ends it.
  function walked(ws, tid) {
    const here = V.kind === 'ticket' ? V.id : V.kind === 'chat' ? V.id + '/' : null;
    if (here !== null && here === ws + '/' + (V.kind === 'ticket' ? tid || '' : '')) V.walk = here;
  }
  function nextBar() {
    const here = V.kind === 'ticket' ? V.id : V.kind === 'chat' ? V.id + '/' : null;
    if (here === null || V.walk !== here) return '';
    if (V.tab === 'needs' && !matchMedia('(max-width:720px)').matches) return ''; // the list itself stands beside the chat
    // in a workspace's own chat the cards of its tickets show too: they come first there
    const n = R.nextNeed(needsItems().map((it) => ({ ...it, place: V.kind === 'chat' && it.ws === V.id ? here : it.ws + '/' + (it.ticket || '') })), here);
    if (!n) return '';
    const it = n.next, said = it.q ? ((it.q.message.body || {}).question || it.q.message.body || {}) : { title: it.m.summary };
    const t = it.ticket && tById(it.ws + '/' + it.ticket), w = wsById(it.ws) || {}, kind = it.q ? (isReviewQ(it.q) ? 'Result' : 'Question') : it.m.kind === 'command' ? 'Permission' : it.m.subtype === 'review' ? 'Result' : 'Question', title = t ? t.title : said.title || said.text || w.name;
    return `<div class="banner" data-next-bar><div class="grow"><strong>${esc(n.words)}</strong><p class="truncate">${esc(title)}</p><span class="meta">${esc(kind + ' · ' + (w.name || ''))}</span></div>
      <div class="actions"><button type="button" class="btn outline sm" ${t ? `data-open-ticket="${esc(t.id)}"` : `data-open-chat="${esc(it.ws)}"`}>Next</button><button type="button" class="btn ghost icon sm" data-next-close aria-label="Close">${ic('x', 14)}</button></div></div>`;
  }
  function needsHtml() {
    const items = needsItems();
    if (!items.length) return `<div class="empty-state"><span class="ico">${ic('check', 20)}</span><strong>Nothing waits for you</strong><p>Questions and results that wait for you show here, from every workspace.</p></div>${idleHtml()}${needsReadHtml()}`;
    return `<div class="x-needs">${items.map((it) => needsCard(it, true)).join('')}</div>${needsReadHtml()}
      <p class="meta x-list-note">Questions and results that wait for you, from every workspace. Answer them here.</p>`;
  }

  // ---- the install row (rules.js installMode): an Install button where the browser offers it, the Share line only on
  // iPhone and iPad Safari, nothing once installed or dismissed ----
  function installRow() {
    const mode = R.installMode({ ua: navigator.userAgent, touch: navigator.maxTouchPoints > 1, standalone: matchMedia('(display-mode: standalone)').matches || navigator.standalone === true, prompt: !!V.installPrompt, dismissed: installDismissed() });
    if (mode === 'none') return '';
    return `<div class="banner x-install" data-install="${mode}"><div class="grow"><p><strong>Install orch on this device:</strong> notifications and a home screen icon.${mode === 'share' ? ' Tap Share, then Add to Home Screen.' : ''}</p></div>
      <div class="actions">${mode === 'button' ? '<button type="button" class="btn outline sm" data-install-go>Install</button>' : ''}<button type="button" class="btn ghost sm" data-install-no>Not now</button></div></div>`;
  }
  const INSTALL_NO = 'orch.app.install-no';
  function installDismissed() { if (V.installHidden) return true; try { return localStorage.getItem(INSTALL_NO) === '1'; } catch (_) { return true; } }
  function installDismiss() { try { if (!SHARED) localStorage.setItem(INSTALL_NO, '1'); } catch (_) { /* private window */ } V.installHidden = true; }

  // ---- a chat: a workspace's own conversation, with the open questions of its tickets as cards ----
  function bubble(it) {
    const mine = it.k === 'me', other = it.k === 'other'; // other = another person, named (ORCH-5459)
    const files = (mine ? sentFiles(it.files || []) : (it.files || []).map((f) => fileChip(f)).join('')) + (it.location ? locationChip(it.location) : '');
    const state = !mine ? '' : it.refused ? `<span class="msg-state x-wait" data-refused>${ic('x', 12)} Not accepted</span>` : it.read ? '<span class="msg-state sent">Read</span>' : it.queued ? `<span class="msg-state x-wait" data-queued>${ic('clock', 12)} ${it.waits ? 'Waits for the connection' : 'Waiting to send'}</span>` : it.delivered ? '<span class="msg-state sent">Delivered</span>' : '<span class="msg-state saved">Sent</span>'; // the iPhone's words (Receipts.swift)
    return `<div class="thread-line msg-row${mine ? ' mine' : ''}"${it.writing ? ' data-writing aria-busy="true"' : ''}>${mine ? '' : other ? personAvatar(it.who) : `<span class="avatar helper" aria-hidden="true">${ic('spark', 14)}</span>`}<div class="msg-bubble">${mine ? '' : `<span class="msg-from">${other ? esc(it.who) + (it.typed ? ' · not signed in' : '') : it.result ? 'Result' : 'Helper'}</span>`}
      ${it.text ? `<span class="thread-line-text">${rich(it.text)}</span>` : ''}${files ? `<div class="msg-files">${files}</div>` : ''}<div class="x-foot">${!mine && it.id && it.speak && DEV.web ? speakBtn(it.id, it.text, it.who) : ''}${state}<span class="msg-time">${it.writing ? 'Writing…' : esc(when(it.at))}</span></div></div></div>`;
  }
  const personAvatar = (who) => `<span class="avatar" aria-hidden="true">${esc(R.initials(who))}</span>`;
  function cardLine(inner, at) { return `<div class="thread-line msg-row"><span class="avatar helper" aria-hidden="true">${ic('spark', 14)}</span><div class="msg-bubble is-card">${inner}<span class="msg-time">${esc(when(at))}</span></div></div>`; }
  function v2Html(m, told) {
    if (m.kind === 'request') return requestCard(m, told);
    if (m.kind === 'command') return commandCard(m);
    if (m.subtype === 'update') return `<p class="sys-line">${rich(m.summary || '')}</p>`;
    const fl = v2Files(m), files = fl.length ? `<div class="msg-files">${sentFiles(fl)}</div>` : '';
    const words = fl.some((f) => f.name === m.summary) ? '' : `<span class="thread-line-text">${rich(m.summary || '')}</span>`; // a file sent without words: its name is said once
    const more = detailsFold(m) + files;
    if (isDev(m.from) && !isMine(m.from)) return `<div class="thread-line msg-row">${personAvatar(SOMEONE)}<div class="msg-bubble"><span class="msg-from">${SOMEONE}</span>${words}${more}<span class="msg-time">${esc(when(m.created_at))}</span></div></div>`;
    if (isDev(m.from)) return `<div class="thread-line msg-row mine"><div class="msg-bubble">${words}${more}<div class="x-foot"><span class="msg-state sent">${m.from === DEV.id ? 'Sent' : m.via && m.via.by === 'browser' ? 'From another browser' : 'From the phone'}</span><span class="msg-time">${esc(when(m.created_at))}</span></div></div></div>`;
    const sp = DEV.web && R.canSpeak({ text: m.summary, speak: m.body && m.body.speak }, speakSetting()) ? speakBtn(m.id, m.summary, (wsById(wsOfItem(m)) || {}).name) : '';
    return `<div class="thread-line msg-row"><span class="avatar helper" aria-hidden="true">${ic('spark', 14)}</span><div class="msg-bubble"><span class="msg-from">${m.subtype === 'result' ? 'Result' : 'Helper'}</span>${words}${more}${sp ? `<div class="x-foot">${sp}<span class="msg-time">${esc(when(m.created_at))}</span></div>` : `<span class="msg-time">${esc(when(m.created_at))}</span>`}</div></div>`;
  }

  // The lines of one conversation: a ticket (ws/ticket id) or a workspace's own chat.
  function lines(t, ws) {
    const out = [], old = (l) => l.slice().reverse(); // the relay lists the newest first; lines of one second keep its order (ORCH-5844)
    if (t) {
      const wn = (wsById(t.ws) || {}).name;
      // a group's host sends each text of a person back to every device: my own stands here already (ORCH-5399)
      const byId = new Map(D.messages.map((it) => [it.message.id, it.message]));
      const echo = (id) => { const b = (byId.get(id) || {}).body; return b && b.group && b.by === 'you' && b.origin ? b.origin : null; };
      for (const u of old(D.thread)) {
        if (u.kind === 'note' && u.text === 'Ticket on your workspace') continue; // only its page: the answer to an opened ticket or a tapped file
        const o = echo(u.id);
        if (o && byId.has(o.id)) continue;
        if (o) { out.push({ k: o.from === 'dashboard' || isMine(o.from) ? 'me' : 'other', at: u.at, text: u.text, id: u.id, who: SOMEONE, delivered: true }); continue; }
        out.push({ k: u.kind === 'ack' || u.kind === 'working' ? 'sys' : 'helper', at: u.at, text: u.text, id: u.id, result: u.kind === 'result', speak: R.canSpeak({ text: u.text, speak: u.speak }, speakSetting()), who: wn });
      }
      for (const it of old(D.messages)) { const m = it.message; if (isDev(m.from) && m.to === t.ws && m.ticket === t.ticket && !(m.body && m.body.load)) out.push({ k: 'me', at: m.created_at, text: (m.body && m.body.text) || '', files: m.body && m.body.attachments, location: m.body && m.body.location, delivered: it.delivered_at, id: m.id }); }
    } else {
      // "working" or an answer names the text a helper has read (ORCH-6216)
      const read = new Set();
      for (const { message: m } of D.messages) if (m.from === ws && !m.ticket && m.reply_to && (!R.isMark(m.body) || (m.body.update && m.body.update.kind === 'working'))) read.add(m.reply_to);
      for (const it of old(D.messages)) {
        const m = it.message;
        if (m.ticket || (m.from === ws && R.isMark(m.body))) continue;
        if (m.body && m.body.group) continue; // a group's text stands in its own room
        if (isDev(m.from) && m.to === ws) out.push({ k: 'me', at: m.created_at, text: (m.body && m.body.text) || '', files: m.body && m.body.attachments, location: m.body && m.body.location, delivered: it.delivered_at, read: read.has(m.id), id: m.id });
        else if (m.from === ws) out.push({ k: 'helper', at: m.created_at, text: (m.body && m.body.text) || '', id: m.id, reply_to: m.reply_to, speak: R.canSpeak(m.body, speakSetting()), who: (wsById(ws) || {}).name });
      }
    }
    out.push(...outLines(t ? t.ws : ws, t ? t.ticket : null));
    for (const m of v2Of(ws, t ? t.ticket : null)) {
      if (m.kind === 'message' && ['answer', 'decision', 'receipt'].includes(m.subtype)) continue; // shown as the card's label
      const g = R.groupBody(m), o = g && g.by === 'you' && g.origin; // the group's copy of a person's text (ORCH-6736): as above
      if (o) {
        const mine = o.from === 'dashboard' || isMine(o.from);
        if (!D.messages.some((it) => it.message.id === o.id || it.message.id === g.echo_of)) out.push({ k: mine ? 'me' : 'other', at: m.created_at, text: R.groupText(m), id: m.id, who: SOMEONE, delivered: true });
        continue;
      }
      out.push({ k: 'v2', at: m.created_at, id: m.id, m });
    }
    const wsId = t ? t.ws : ws;
    const refused = R.refusedIds([
      ...D.messages.filter((i) => i.message.from === wsId).map((i) => ({ text: i.message.body && i.message.body.text, reply_to: i.message.reply_to })),
      ...(t ? D.thread.map((u) => ({ text: u.text, reply_to: u.reply_to })) : []),
      ...F.rows.filter((m) => wsOfItem(m) === wsId && !isDev(m.from)).map((m) => ({ text: m.summary, reply_to: m.reply_to }))]);
    for (const x of out) if (x.k === 'me' && refused.has(x.id)) x.refused = true;
    const seen = new Set();
    return out.filter((x) => (seen.has(x.id) ? false : seen.add(x.id))).sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  }
  function othersRead(chat) {
    let best = null;
    for (const x of (F.marks.get(chat) || new Map()).values()) if (!x.mine && (!best || x.upto > best.upto)) best = x;
    return best;
  }
  function linesHtml(items) {
    const readAt = new Map();
    for (const it of items) { const m = it.m, o = m && m.chat && Number.isInteger(m.seq) ? othersRead(m.chat) : null; if (o && m.seq <= o.upto) readAt.set(m.chat, { id: m.id, o }); }
    let h = '', day = '';
    for (const it of items) {
      const d = new Date(it.at).toDateString();
      if (d !== day) { day = d; h += `<p class="day-line"><span>${esc(dayWord(it.at))}</span></p>`; }
      if (it.k === 'v2') {
        h += isCard(it.m) ? cardLine(v2Html(it.m, it.told), it.at) : v2Html(it.m);
        const r = readAt.get(it.m.chat);
        if (r && r.id === it.id) h += `<p class="meta x-read" data-read-mark>${ic('check', 12)} Read ${esc(PLACE[r.o.where] || 'elsewhere')}</p>`;
      } else if (it.k === 'q') h += cardLine(questionCard(it.q, it.where), it.at);
      else if (it.k === 'sys') h += `<p class="sys-line">${esc(it.text)}</p>`;
      else h += bubble(it);
    }
    return h;
  }
  function dayWord(iso) {
    const d = new Date(iso), now = new Date(), y = new Date(now); y.setDate(now.getDate() - 1);
    if (d.toDateString() === now.toDateString()) return 'Today';
    if (d.toDateString() === y.toDateString()) return 'Yesterday';
    return d.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' });
  }

  function chatPane(w) {
    const items = lines(null, w.id);
    // the open questions of this workspace (its tickets' too) stand in its chat, answered right there
    const qs = D.questions.filter((q) => q.message.from === w.id);
    for (const q of Object.values(V.answeredQ)) if (q.message.from === w.id && !qs.some((x) => x.message.id === q.message.id)) qs.push(q);
    for (const q of qs) items.push({ k: 'q', at: q.message.created_at, id: q.message.id, q, where: 'chat' });
    for (const m of F.rows) if (isCard(m) && wsOfItem(m) === w.id && tidOf(m) && cardOpen(m)) items.push({ k: 'v2', at: m.created_at, id: m.id, m });
    items.sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
    const now = R.wordsNow(F.words.get(w.id), items.map((x) => ({ id: x.id, reply_to: x.reply_to || (x.m && x.m.reply_to), helper: x.k === 'helper' || (x.k === 'v2' && !isDev(x.m.from)) })), Date.now());
    if (now) items.push({ k: 'helper', at: new Date().toISOString(), text: now, writing: true });
    let h = '';
    if (!reachable(w)) h += `<div class="banner attn x-banner" role="status"><div class="grow"><strong>${esc(w.name)} is not reachable right now</strong><p>The computer it runs on may be asleep. Your messages wait here and go out when it is back.</p></div></div>`;
    h += olderRow();
    h += items.length ? linesHtml(items) : Older.next ? '' : `<div class="empty-state"><span class="ico">${ic('chat', 20)}</span><strong>Nothing here yet</strong><p>Write here at any time. Your helper answers, and makes a ticket when there is work to do.</p></div>`;
    return `<header class="b-thread-h"><button type="button" class="btn ghost icon b-back" data-back aria-label="Back to chats">${ic('chevron-right', 18)}</button>${wsb(w)}
      <div class="grow"><h1 class="truncate">General chat</h1><span class="meta">${esc(w.name)} · ${esc(presenceWord(w))}</span></div></header>
      <div class="b-scroll" tabindex="0" role="log" aria-label="General chat with ${esc(w.name)}"><div class="x-log">${h}</div></div><div class="b-compose">${composerHtml(w, null)}</div>`;
  }

  // "05:57", "yesterday 18:40", "Mon 18:40", as on the phone
  const sinceWords = (iso) => { if (!iso) return ''; const day = when(iso), at = clockOf(iso); return day === at ? at : (day === 'Yesterday' ? 'yesterday' : day) + ' ' + at; };
  function composerHtml(w, t, o) {
    const g = o && o.group, up = V.up[V.kind + ':' + V.id]; // up: its files go up right now; other chats stay free
    const note = up ? upWords(up) : t && !g && awayNow(w) ? R.awayWords(sinceWords(w.last_seen)) : !reachable(w) ? 'Not reachable. Your message waits until it is back.' : g ? 'Everyone in this group reads it.' : !t ? 'Your helper answers here. For a piece of work use New ticket.' : status(t) === 'done' ? 'Saved for the next run.' : mentionables().length ? 'Your helper reads it after the current step. Type @ to ask another workspace in this chat.' : 'Your helper reads it after the current step.';
    const label = g ? 'Write to the group' : t ? 'Write about this ticket' : 'Write a message';
    const hint = 'Write a message'; // a longer one is cut at phone width (ORCH-4939); the title says where it goes
    const bar = g ? '' : nextBar();
    return `${bar ? `<div class="x-col">${bar}` : ''}<form class="x-composer" data-composer${g ? ` data-group="${esc(g.key)}"` : ''}><div class="menu-pop x-mentions" role="listbox" aria-label="Workspaces in this chat" data-mention-list hidden></div><div class="x-staged" data-staged>${V.staged.map((f, i) => `<span class="x-chip">${fileChip(f)}<button type="button" class="btn ghost icon xs" data-unstage="${i}" aria-label="Remove ${esc(f.name)}">${ic('x', 14)}</button></span>`).join('')}</div>
      <div class="x-composer-line"><label class="btn icon ghost" aria-label="Add files or photos">${ic('clip', 18)}<input type="file" class="sr-only" data-attach multiple></label>
      <textarea class="input" name="text" rows="1" autocomplete="off" maxlength="20000" aria-label="${esc(label)}" placeholder="${esc(hint)}"${up ? ' readonly' : ''}${t && mentionables().length ? ' role="combobox" aria-autocomplete="list" aria-expanded="false"' : ''}></textarea>
      ${geoButton()}${micButton('composer')}
      <button class="btn primary" type="submit" aria-label="Send"${up ? ' disabled aria-busy="true"' : ''}>${ic('send', 16)}<span class="x-send-word">Send</span></button></div>
      ${V.rec === 'composer' ? recBar() : ''}<p class="meta" data-note${up ? ' role="status"' : ''}>${up ? '<span class="spinner x-spin" aria-hidden="true"></span> ' : ''}${esc(note)}</p></form>${bar ? '</div>' : ''}`;
  }
  // Voice: recorded in this tab, written out by the relay (POST /v1/phone/transcribe), put in the box to check first.
  const micOk = () => !!(window.MediaRecorder && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const micButton = (where) => (micOk() ? `<button type="button" class="btn ghost icon" data-mic="${where}" aria-pressed="${V.rec === where}" aria-label="Say it instead of typing">${ic('mic', 18)}</button>` : '');
  const recBar = () => `<div class="live-voice x-rec" data-rec role="status"><span class="live-voice-wave" aria-hidden="true">${'<i></i>'.repeat(9)}</span><span class="grow">${V.recBusy ? 'Writing down what you said…' : 'Listening… press again when you are done.'}</span><button type="button" class="btn ghost sm" data-rec-cancel>Delete</button></div>`;

  // ---- a ticket: the review card, steps, results and the ticket chat ----
  // The helper at work and its Stop (ORCH-5928): one row on top of the ticket, the same words as on the phone.
  function stopRow(t, w, chat) {
    const run = t.view && t.view.run, cmd = lastStop(t.ws, t.ticket);
    const later = !!cmd && chat.some((x) => (x.k === 'me' || (x.k === 'v2' && isDev(x.m.from))) && Date.parse(x.at) > Date.parse(cmd.at || cmd.sent));
    const now = R.stopView(run || null, cmd, { online: reachable(w), later, closed: status(t) === 'done', ran: cmd && cmd.ran });
    if (!now) return '';
    const at = (iso) => (iso && !isNaN(Date.parse(iso)) ? when(iso) : ''), stopped = cmd ? at(cmd.at) : ''; // a time today, else the day
    const doing = run ? [run.doing, at(run.since) && 'since ' + at(run.since), 'on ' + w.name].filter(Boolean).join(' · ') : '';
    const busy = !!F.busy['stop|' + t.id], stop = `<button type="button" class="btn outline" data-stop-run="${esc(t.id)}"${busy || !DKEY ? ' disabled' : ''}>Stop</button>`;
    const [head, text, button] = {
      working: [awayNow(w) ? R.NOT_REACHABLE : 'The helper is working', doing, stop], // nobody knows that it works; a Stop waits for it
      stopping: ['Stopping…', doing, ''],
      waiting: ['Will stop when the computer is back.', doing, ''],
      again: ['Not stopped', cmd && cmd.reason ? cmd.reason : 'No answer yet. Press Stop again.', stop],
      stopped: [!stopped ? 'Stopped' : /\d:\d/.test(stopped) ? 'Stopped at ' + stopped : 'Stopped · ' + stopped, 'What is done stays done.', `<button type="button" class="btn outline" data-continue-run="${esc(t.id)}"${V.sending ? ' disabled' : ''}>Continue</button>`],
    }[busy ? 'stopping' : now];
    return `<div class="banner" data-stop-row="${busy ? 'stopping' : now}"><div class="grow" role="status"><strong>${esc(head)}</strong>${text ? `<p>${esc(text)}</p>` : ''}</div>${button}</div>`;
  }
  function ticketPane(t, w) {
    const v = withFiles(t), st = status(t);
    const qs = D.questions.filter((q) => q.message.from === t.ws && q.message.ticket === t.ticket);
    for (const q of Object.values(V.answeredQ)) if (q.message.from === t.ws && q.message.ticket === t.ticket && !qs.some((x) => x.message.id === q.message.id)) qs.push(q);
    const reviews = qs.filter((q) => isReviewQ(q) && !(V.answered[q.message.id] && reviewed[q.message.id])), asks = qs.filter((q) => !isReviewQ(q));
    const v2open = v2Of(t.ws, t.ticket).filter((m) => isCard(m) && cardOpen(m));
    let h = reviews.map((q) => reviewCard(q, 'ticket')).join('') + asks.map((q) => questionCard(q, 'ticket')).join('') + v2open.map((m) => v2Html(m)).join('');
    const steps = Array.isArray(v.checklist) ? v.checklist : [];
    if (steps.length) {
      h += `<section class="card" aria-labelledby="st-h"><div class="card-h"><h2 id="st-h">Steps</h2><span class="muted">${v.done || 0} of ${v.total || steps.length} done</span></div>
        <ul class="x-ticks">${steps.map((s, i) => { const doing = !s.done && !s.wont_do && steps.findIndex((x) => !x.done && !x.wont_do) === i && v.running && !awayNow(w); return `<li class="card-row"><span class="x-tick${s.done ? ' done' : ''}" aria-hidden="true">${s.done ? ic('check', 14) : ''}</span><span class="grow${s.wont_do ? ' x-wont' : ''}">${esc(s.text)}</span><span class="meta">${s.done ? 'done' : s.wont_do ? "won't do" : doing ? 'working on it' : ''}</span></li>`; }).join('')}</ul></section>`;
    }
    const files = Array.isArray(v.attachments) ? v.attachments : [];
    if (files.length) {
      h += `<section class="x-sec" aria-labelledby="rs-h"><h2 id="rs-h" class="x-h2">Results</h2><div class="result-grid">${files.map((a, i) => resultCard(a, t, i)).join('')}</div></section>`;
    }
    h += awayHtml(v, t);
    // open cards stand at the top; once settled they are lines of the ticket chat
    const chat = lines(t, t.ws).filter((x) => !(x.k === 'v2' && isCard(x.m) && cardOpen(x.m)));
    for (const x of Array.isArray(v.history_tail) ? v.history_tail : []) {
      // a line that also came as a message stands here already (its id is the message's); a person's line with a typed
      // name is somebody else's and carries that name, as on the phone (Conversation.swift chatLines, ORCH-5459)
      if (!x.chat || (x.id && chat.some((c) => c.id === x.id))) continue;
      chat.push({ k: x.role !== 'person' ? 'helper' : x.name ? 'other' : 'me', at: x.at, text: x.text, id: 'h_' + (x.id || x.at), who: x.name, typed: true, delivered: true });
    }
    for (const x of chat) if (x.k === 'v2') x.told = reviewTold(x.m);
    chat.push(...reviewedLines(t, chat)); // an answered result is a line of the chat, no longer a card on top
    chat.sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
    const stop = stopRow(t, w, chat);
    h = stop + h;
    h += `<section class="x-sec" aria-labelledby="tc-h"><h2 id="tc-h" class="x-h2">Ticket chat</h2><div class="x-log">${olderRow()}${chat.length ? linesHtml(chat) : Older.next ? '' : '<p class="meta">Nothing written here yet.</p>'}</div></section>`;
    const word = reviews.some((q) => !V.answered[q.message.id]) ? 'review' : R.topWord(st, t.at, chat.filter((c) => c.accepted).map((c) => c.at)), away = st !== 'done' && awayNow(w);
    return `<header class="b-thread-h"><button type="button" class="btn ghost icon b-back" data-back aria-label="Back to tickets">${ic('chevron-right', 18)}</button>
      <div class="grow"><h1 class="x-title-2">${esc(t.title)}</h1><span class="meta truncate">${away ? `<span class="warn">${R.NOT_REACHABLE}</span> · ` : ''}${t.key ? esc(t.key) + ' · ' : ''}${esc(w.name)}</span></div>${word === 'working' && (away || stop.includes('data-stop-row="stopped"')) ? '' : badge(word)}${teamAddButton(t, w)}</header>
      ${newsRow(t)}${teamStrip(t, w)}<div class="b-scroll" tabindex="0" aria-label="Ticket ${esc(t.title)}"><div class="x-col">${h}</div></div><div class="b-compose">${composerHtml(w, t)}</div>`;
  }
  function resultCard(a, t, i) {
    const kind = a.kind === 'image' ? 'Picture' : a.kind === 'file' ? 'File' : a.kind === 'html' ? 'Page' : a.label || (a.kind === 'pr' ? 'Pull request' : a.kind === 'commit' ? 'Commit' : 'Link');
    const thumb = a.kind === 'image' && a.blob_id ? blobImg({ blob_id: a.blob_id, name: a.name || a.title || 'picture', mime: 'image/png' }, a.title || a.name) : `<span class="page-thumb"><b>${esc(a.title || a.name || 'Result')}</b></span>`;
    const href = a.url && /^https:\/\//.test(a.url) ? a.url : '';
    const inner = `<span class="thumb">${thumb}</span><span class="body"><strong>${esc(a.title || a.name || 'Result')}</strong><span class="row"><span class="badge">${esc(kind)}</span>${a.size ? `<span class="meta">${esc(size(a.size))}</span>` : ''}</span></span>`;
    // a picture, a page or a published file opens in the viewer (comment pins); the rest as before
    if (t && viewOf(a, t)) return `<button type="button" class="result-card" data-view="${i}" data-view-ticket="${esc(t.id)}">${inner}</button>`;
    if (href) return `<a class="result-card" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${inner}</a>`;
    if (a.blob_id) return `<button type="button" class="result-card" data-download="${esc(a.blob_id)}" data-name="${esc(a.name || a.title || 'file')}">${inner}</button>`;
    return `<div class="result-card">${inner}</div>`;
  }

  // ---- new ticket ----
  function newPane() {
    const none = R.noWorkspace(D.places), can = shownWs(), pick = can.some((w) => w.id === V.newWs) ? V.newWs : (can.find(reachable) || can[0] || {}).id;
    if (!can.length) return `<header class="b-thread-h"><button type="button" class="btn ghost icon b-back" data-back aria-label="Back to chats">${ic('chevron-right', 18)}</button><div class="grow"><h1>New ticket</h1></div></header><div class="b-scroll"><div class="empty-state">${D.ws.length ? '<strong>All workspaces are hidden in this browser</strong><p>Show one again at the end of Chats, then start a ticket there.</p>' : `<strong>${none.title}</strong><p>${none.text}</p>`}</div></div>`;
    return `<header class="b-thread-h"><button type="button" class="btn ghost icon b-back" data-back aria-label="Back to chats">${ic('chevron-right', 18)}</button><div class="grow"><h1>New ticket</h1></div></header>
      <div class="b-scroll"><form class="x-col x-new" data-new>
        <fieldset class="x-fs"><legend>Workspace</legend><div class="pick-list x-picklist">${can.map((w) => `<label class="pick-row"><input type="radio" name="ws" value="${esc(w.id)}"${w.id === pick ? ' checked' : ''}><span class="grow"><strong>${esc(w.name)}</strong><br><span class="meta">${reachable(w) ? 'Online' : esc(presenceWord(w)) + '. It starts when the workspace is back.'}</span></span></label>`).join('')}</div></fieldset>
        ${micOk() ? `<div class="x-talk"><button type="button" class="x-mic" data-mic="new" aria-pressed="${V.rec === 'new'}" aria-label="Say what you need">${ic('mic', 32)}</button><p><strong>${V.rec === 'new' ? (V.recBusy ? 'Writing it down…' : 'Listening… tap again when you are done') : 'Say what you need'}</strong><br><span class="meta">Tap, talk, tap again. You see the words before you send.</span></p></div>` : ''}
        <div class="field"><label for="new-text">${micOk() ? 'Or type it' : 'What do you need?'}</label><textarea class="input" id="new-text" name="text" rows="4" maxlength="20000" placeholder="For example: check the prices of three laptops for the office"></textarea></div>
        <div class="row"><label class="btn outline">${ic('image', 16)}Add photos or files<input type="file" class="sr-only" data-attach multiple></label></div>
        <div class="x-staged" data-staged>${V.staged.map((f, i) => `<span class="x-chip">${fileChip(f)}<button type="button" class="btn ghost icon xs" data-unstage="${i}" aria-label="Remove ${esc(f.name)}">${ic('x', 14)}</button></span>`).join('')}</div>
        <fieldset class="x-fs"><legend>Who looks at the result?</legend><div class="segmented x-seg"><label><input type="radio" name="review" value="1" class="sr-only" checked>I look at it first</label><label><input type="radio" name="review" value="0" class="sr-only">The helper finishes by itself</label></div></fieldset>
        <div class="actions"><button type="submit" class="btn primary lg"${V.up['new:null'] ? ' disabled aria-busy="true"' : ''}>Start ticket</button><span class="meta" role="status" data-up>${V.up['new:null'] ? esc(upWords(V.up['new:null'])) : ''}</span></div>
      </form></div>`;
  }

  // ---- settings ----
  const MUTES = [['', 'On'], ['1h', 'Muted for 1 hour'], ['eve', 'Muted until 18:00'], ['morning', 'Muted until tomorrow 08:00'], ['forever', 'Muted until I turn it on']];
  function muteValue(until) {
    if (!until) return '';
    if (until === 'forever') return 'forever';
    return 'set';
  }
  // The workspaces of Settings stand behind one line (ORCH-6362); a single one needs no line.
  function muteRows() {
    const all = shownWs(), rows = all.map((w) => { const u = w.muted_until, val = muteValue(u); return `<div class="card-row x-set"><label class="grow" for="mu-${esc(w.id)}"><span class="title">${esc(w.name)}</span>${val === 'set' ? `<p class="meta">Muted until ${esc(when(u))}</p>` : ''}</label><select class="input x-select" id="mu-${esc(w.id)}" data-mute="${esc(w.id)}">${MUTES.map(([k, t]) => `<option value="${k}"${(val === 'forever' && k === 'forever') || (!val && !k) ? ' selected' : ''}>${esc(t)}</option>`).join('')}${val === 'set' ? `<option value="keep" selected>Muted until ${esc(when(u))}</option>` : ''}</select></div>`; }).join('');
    if (all.length < 2) return rows;
    const muted = all.filter((w) => muteValue(w.muted_until)).length;
    return `<details class="x-fold" data-fold="settings-ws"><summary class="card-row"><div class="grow"><span class="title">${all.length} workspaces</span><p class="meta">${muted ? muted + ' muted' : 'Mute one of them'}</p></div><span class="chev" aria-hidden="true"></span></summary>${rows}</details>`;
  }
  function settingsPane() {
    const s = V.settings, me = DEV.name || 'This browser';
    const sw = (on, attr, label) => `<button type="button" role="switch" class="switch" aria-checked="${!!on}" ${attr} aria-label="${esc(label)}"${s ? '' : ' disabled'}></button>`;
    const fp = DKEY && DKEY.kid ? DKEY.kid.toUpperCase().match(/.{1,4}/g) : null;
    return `<header class="b-thread-h"><div class="grow"><h1>Settings</h1><span class="meta truncate">${esc(me)}</span></div></header>
      <div class="b-scroll"><div class="x-col">
      <section class="card" aria-labelledby="se-n"><div class="card-h"><h2 id="se-n">Notifications</h2></div>
        ${DEV.web ? notifySetting() : ''}
        <div class="card-row x-set"><span class="grow"><span class="title">Mute all</span><p class="meta">Nothing rings for this browser until you turn this off.</p></span>${sw(s && s.mute_all_until, 'data-set="mute_all"', 'Mute all')}</div>
        ${muteRows()}
      </section>
      <section class="card" aria-labelledby="se-v"><div class="card-h"><h2 id="se-v">Voice</h2></div>
        <div class="card-row x-set"><label class="grow" for="se-speak"><span class="title">Read aloud</span><p class="meta">Whether a helper's text can be read to you.</p></label><select class="input x-select" id="se-speak" data-set="speak"${s ? '' : ' disabled'}>${[['auto', 'When the helper suggests it'], ['always', 'Always'], ['never', 'Never']].map(([k, t]) => `<option value="${k}"${s && s.speak === k ? ' selected' : ''}>${t}</option>`).join('')}</select></div>
        <div class="card-row x-set"><span class="grow"><span class="title">Swiss German</span><p class="meta">Voice messages are written down as Swiss German.</p></span>${sw(s && s.swiss_german, 'data-set="swiss_german"', 'Swiss German')}</div>
        <div class="card-row x-set"><label class="grow" for="se-cap"><span class="title">Read aloud limit</span><p class="meta">${s ? `Used this month: $${Number(s.tts_used_usd_month || 0).toFixed(2)}` : 'How much reading aloud may cost in a month.'}</p></label><select class="input x-select" id="se-cap" data-set="tts_cap_usd"${s ? '' : ' disabled'}>${[0, 5, 10, 20, 50].map((n) => `<option value="${n}"${s && Number(s.tts_cap_usd) === n ? ' selected' : ''}>${n ? '$' + n + ' a month' : 'Off'}</option>`).join('')}</select></div>
      </section>
      <section class="card" aria-labelledby="se-b"><div class="card-h"><h2 id="se-b">This browser</h2></div>
        <div class="card-row x-set"><span class="grow"><span class="title">Name</span><p class="meta">${esc(me)}. Your relay admin sees this name next to this browser.</p></span></div>
        ${fp ? `<div class="card-row x-set"><span class="grow"><span class="title">This browser's key</span><p class="meta">Your relay admin sees the same letters next to this browser.</p></span><span class="fingerprint sm" aria-label="Key letters">${fp.map((x) => `<span>${esc(x)}</span>`).join('')}</span></div>` : ''}
        ${DEV.web ? `<div class="card-row x-set"><span class="grow"><span class="title">This is a shared computer</span><p class="meta">Keep nothing here: no messages, no files, no key. You are signed out when the browser closes.</p></span>${`<button type="button" role="switch" class="switch" aria-checked="${SHARED}" data-shared-set aria-label="This is a shared computer"></button>`}</div>` : ''}
        <div class="card-row x-set"><span class="grow"><span class="title">Sign out</span><p class="meta">You sign in again with your name, password and code.</p></span><button type="button" class="btn outline" data-signout>Sign out</button></div>
        ${DEV && DEV.web ? `<div class="card-row x-set"><span class="grow"><span class="title">Sign out on every browser</span><p class="meta">This browser, your other browsers and the dashboards you opened with your relay account sign out. Your phone stays signed in.</p></span><button type="button" class="btn danger" data-signout-all>Sign out all browsers</button></div>` : ''}
      </section>
      </div></div>`;
  }
  async function loadSettings() {
    try { V.settings = await api('GET', '/v1/phone/settings'); } catch (x) { if (x instanceof Cut) return cut(); V.settings = null; }
    redraw();
  }

  // ---- the frame ----
  function render() {
    const needN = needsItems().length;
    // what is open on the right (a computer) or on top (a phone)
    if (V.kind === 'chat' && !wsById(V.id)) V.kind = null;
    if (V.kind === 'ticket' && !tById(V.id)) V.kind = null;
    if (V.kind === 'group' && !groupByKey(V.id)) V.kind = null;
    if (V.kind === 'view' && !V.view) V.kind = null;
    const wide = !matchMedia('(max-width:720px)').matches;
    if (!V.kind && wide && D.loaded && !V.picked0 && shownWs().length && V.tab !== 'start') { V.picked0 = true; V.kind = 'chat'; V.id = chatOrder()[0].w.id; }
    document.body.dataset.view = V.kind || 'list';
    document.body.dataset.pane = V.kind && (V.kind !== 'settings' || V.tab === 'settings' || wide) ? 'thread' : 'list';
    document.body.dataset.tab = V.tab;
    const tab = R.tabOf(V.kind === 'ticket' ? 'ticket' : V.kind === 'settings' ? 'settings' : V.kind === 'view' && V.tab === 'start' ? 'start' : V.tab);
    $$('#tabbar [data-tab]').forEach((b) => { if (b.dataset.tab === tab) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current'); });
    const nc = $('[data-needs-count]'); if (nc) { nc.hidden = !needN; nc.textContent = needN; nc.setAttribute('aria-label', needN + ' waiting'); }
    if (D.loaded && DEV && DEV.web) badgeSet(needN);

    // the list keeps an answer being typed and the scroll while it is drawn again
    const list = $('#b-list'), lscroll = list.scrollTop, lfocus = document.activeElement && list.contains(document.activeElement) ? keepFocus(list) : null;
    const listTyped = keepTyped(list);
    list.innerHTML = listHtml(needN);
    listTyped();
    list.scrollTop = lscroll; if (lfocus) lfocus();
    const off = shownWs().filter((w) => !reachable(w));
    $('#b-reach').innerHTML = off.length === 1 ? `<span class="badge"><span class="dot idle" aria-hidden="true"></span> ${esc(off[0].name)} is not reachable</span>` : off.length > 1 ? `<span class="badge"><span class="dot idle" aria-hidden="true"></span> ${off.length} workspaces are not reachable</span>` : '';
    connRender();

    const key = V.kind + ':' + V.id, pane = $('#b-thread');
    const scroll = V.shown === key ? $('#b-thread .b-scroll') : null;
    const keep = scroll && scroll.scrollTop + scroll.clientHeight < scroll.scrollHeight - 4 ? scroll.scrollTop : null;
    // at the end: a chat opens there, and a ticket read down to its end stays there when it is drawn again
    const atEnd = keep == null && (V.kind === 'chat' || V.kind === 'group' || !!(scroll && scroll.scrollTop > 0));
    const pfocus = V.shown === key && document.activeElement && pane.contains(document.activeElement) ? keepFocus(pane) : null;
    if (V.shown === key) { const o = $('#b-thread details[data-more][open]'); F.moreOpen = o ? o.dataset.more : null; }
    const firstDraw = V.shown !== key;
    // Details somebody opened stay open while the pane is drawn again (ORCH-4939)
    const folds = new Set(firstDraw ? [] : $$('details[data-fold][open]', pane).map((d) => d.dataset.fold));
    const typed = firstDraw ? null : keepTyped(pane);
    V.shown = key;
    const t = V.kind === 'ticket' ? tById(V.id) : null, w = V.kind === 'chat' ? wsById(V.id) : t ? wsById(t.ws) : null;
    if (V.kind === 'view') { if (firstDraw || !pane.querySelector('[data-frame], video, audio')) pane.innerHTML = viewPane(); else viewRefresh(); }
    else if (V.kind === 'group' && groupByKey(V.id)) pane.innerHTML = groupPane(groupByKey(V.id));
    else if (V.kind === 'chat' && w) pane.innerHTML = chatPane(w);
    else if (V.kind === 'ticket' && t && w) pane.innerHTML = ticketPane(t, w);
    else if (V.kind === 'new') { if (firstDraw || !pane.querySelector('[data-new]')) pane.innerHTML = newPane(); else refreshNew(); }
    else if (V.kind === 'settings') pane.innerHTML = settingsPane();
    else pane.innerHTML = `<div class="x-pick"><div class="empty-state"><span class="ico">${ic('chat', 20)}</span><strong>Pick a chat on the left</strong><p>Or start something new.</p><button type="button" class="btn outline" data-go="new">${ic('pencil', 16)}New ticket</button></div></div>`;
    $$('details[data-fold]', pane).forEach((d) => { if (folds.has(d.dataset.fold)) d.open = true; });
    // Inline style attributes are blocked by the page's content rules; the workspace colours are set through the DOM.
    $$('[data-c]').forEach((el) => el.style.setProperty('--c', el.dataset.c));
    $$('#b-thread [data-ic], #tabbar [data-ic]').forEach((el) => { if (!el.firstChild) el.innerHTML = ic(el.dataset.ic, 20); });
    const ns = $('#b-thread .b-scroll');
    if (ns && atEnd) ns.scrollTop = ns.scrollHeight;
    else if (ns && keep != null) ns.scrollTop = keep;
    if (typed) typed();
    if (firstDraw) draftShow();
    growBox();
    if (ns && atEnd) ns.scrollTop = ns.scrollHeight;
    // one filled button per screen: Send steps back while a card in the pane has its own main button
    const send = pane.querySelector('[data-composer] button[type=submit]');
    if (send) { const quiet = !!pane.querySelector('.b-scroll .btn.primary'); send.classList.toggle('primary', !quiet); send.classList.toggle('outline', quiet); }
    if (ns) ns._top = ns.scrollTop; // where this drawing put it (loadOlder waits for the person's own scroll)
    if (pfocus) pfocus();
    if (V.kind === 'view') pinsPlace();
    mentionList(); playerRender(); settingsOnce();
    const me = DEV.name || 'This browser';
    $('#me-name').textContent = me; $('#me-letter').textContent = me.charAt(0).toUpperCase(); $('#me-line').textContent = 'Signed in as ' + me + (SHARED ? ' · shared computer' : '');
    sendReadMarks(); newsSeen();
  }
  // The new-ticket form is drawn once and then only its parts that change, so what the person typed stays.
  function refreshNew() {
    const box = $('#b-thread [data-new] [data-staged]');
    if (box) box.innerHTML = V.staged.map((f, i) => `<span class="x-chip">${fileChip(f)}<button type="button" class="btn ghost icon xs" data-unstage="${i}" aria-label="Remove ${esc(f.name)}">${ic('x', 14)}</button></span>`).join('');
    const talk = $('#b-thread [data-new] .x-talk');
    if (talk) { const b = talk.querySelector('[data-mic]'); b.setAttribute('aria-pressed', String(V.rec === 'new')); talk.querySelector('p strong').textContent = V.rec === 'new' ? (V.recBusy ? 'Writing it down…' : 'Listening… tap again when you are done') : 'Say what you need'; }
    const go = $('#b-thread [data-new] [type=submit]'); if (go) { const up = V.up['new:null']; go.disabled = !!up; go.setAttribute('aria-busy', String(!!up)); $('#b-thread [data-new] [data-up]').textContent = up ? upWords(up) : ''; }
  }
  // The message box is as high as its words (up to the style's about five lines); empty, as high as its hint needs.
  function growBox() {
    const el = $('#b-thread [data-composer] [name=text]');
    if (!el) return;
    const empty = !el.value;
    if (empty) el.value = el.placeholder;
    el.style.height = 'auto';
    el.style.height = el.scrollHeight + el.offsetHeight - el.clientHeight + 'px';
    if (empty) el.value = '';
  }
  // Words typed but not sent (the message box, a comment, an own answer) stay when the pane is drawn again, also when
  // the focus is elsewhere (a Send that failed, a new item arriving).
  function keepTyped(root) {
    const got = [];
    for (const el of root.querySelectorAll('[data-composer] [name=text], [data-comment], [data-own] textarea, [data-pin-text]')) {
      if (!el.value) continue;
      const own = el.closest('[data-own]');
      const sel = el.dataset.pinText ? `[data-pin-text="${CSS.escape(el.dataset.pinText)}"]` : el.dataset.comment ? `[data-comment="${CSS.escape(el.dataset.comment)}"]` : own ? `[data-own="${CSS.escape(own.dataset.own)}"] textarea` : '[data-composer] [name=text]';
      got.push([sel, el.value, el.readOnly]);
    }
    return () => { for (const [sel, v] of got) { const n = root.querySelector(sel); if (n && !n.value) n.value = v; } };
  }
  // A field the person is typing in keeps its words, place and focus across a redraw (matched by id or data key).
  // Anything else the keyboard is on (a button, a fold, the messages) is found again by what it is for; null when nothing
  // tells it apart (ORCH-6537: every redraw put the keyboard back at the start of the page).
  function placeOf(el) {
    const own = (e) => (e && Object.keys(e.dataset).length ? e.tagName.toLowerCase() + Object.keys(e.dataset).map((k) => `[data-${k.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase())}="${CSS.escape(e.dataset[k])}"]`).join('') : null);
    const inside = (e, s) => { const o = own(e); return o && o + ' ' + s; };
    return own(el) || (el.tagName === 'SUMMARY' ? inside(el.parentElement, '> summary') : el.type === 'submit' ? inside(el.closest('form'), '[type="submit"]') : el.matches('.b-scroll') ? '.b-scroll' : null);
  }
  function keepFocus(root) {
    const el = document.activeElement;
    const sel = el.id ? '#' + CSS.escape(el.id) : el.name && el.closest('form') && el.closest('form').dataset.own ? `[data-own="${CSS.escape(el.closest('form').dataset.own)}"] [name="${el.name}"]` : el.dataset.comment ? `[data-comment="${CSS.escape(el.dataset.comment)}"]` : el.dataset.pinText ? `[data-pin-text="${CSS.escape(el.dataset.pinText)}"]` : el.name ? `[data-composer] [name="${el.name}"]` : null;
    if (!sel || !('value' in el)) {
      const place = placeOf(el); if (!place) return null;
      const nth = Math.max(0, [...root.querySelectorAll(place)].indexOf(el));
      return () => { const n = root.querySelectorAll(place)[nth]; if (n) n.focus({ preventScroll: true }); };
    }
    const v = el.value, s = el.selectionStart, e = el.selectionEnd;
    return () => { const n = root.querySelector(sel); if (!n) return; n.value = v; n.focus(); try { n.setSelectionRange(s, e); } catch (_) { /* not a text field */ } };
  }

  // undo: what the toast's Undo button does; that toast stays UNDO_MS, any other 5 seconds
  const UNDO_MS = 8000;
  function toast(text, bad, undo) {
    const box = $('.toasts');
    toast.undo = undo || null;
    box.innerHTML = `<div class="toast${bad ? ' bad' : ''}">${ic(bad ? 'x' : 'check', 16)}<span class="grow">${esc(text)}</span>${undo ? '<button type="button" class="btn ghost sm" data-toast-undo>Undo</button>' : ''}</div>`;
    clearTimeout(toast.t); toast.t = setTimeout(() => { box.innerHTML = ''; toast.undo = null; }, undo ? UNDO_MS : 5000);
  }
