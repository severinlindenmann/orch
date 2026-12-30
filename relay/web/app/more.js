/* more (ORCH-4143, web app step 4): read aloud with the browser's media controls, groups and team chat with @, the
   Start tab, the file viewer with comment pins (pages in a sandboxed frame) and the location after a click. The rules
   these use are in rules.js (shared cases in contracts/vectors/web-app-rules-v1.json). */
  Object.assign(V, { view: null, pins: [], pinMode: false, pinEdit: null, mentions: [], mq: null, teamFor: null, groupsOpen: false, locating: false });

  // ---- read aloud: GET /v1/phone/speech/<message id> into one <audio>, with the lock screen and media keys ----
  const S = { audio: null, id: null, url: null, title: '', who: '', busy: false };
  const speakSetting = () => (V.settings && V.settings.speak) || 'auto';
  const speakBtn = (id, title, who) => `<button type="button" class="btn ghost xs x-speak" data-speak="${esc(id)}" data-speak-title="${esc(firstLine(title).slice(0, 80))}" data-speak-who="${esc(who || '')}" aria-pressed="${S.id === id}">${ic(S.id === id && S.audio && !S.audio.paused ? 'pause' : 'wave', 14)}${S.id === id && S.busy ? 'Getting the voice…' : S.id === id && S.audio && !S.audio.paused ? 'Pause' : 'Read aloud'}</button>`;
  async function speak(id, title, who) {
    if (S.id === id && S.audio) { if (S.audio.paused) S.audio.play().catch(() => {}); else S.audio.pause(); return playerRender(); }
    speakStop();
    S.id = id; S.title = title || 'A helper text'; S.who = who || ''; S.busy = true; playerRender(); redraw();
    try {
      const r = await fetch('/v1/phone/speech/' + encodeURIComponent(id), { headers: webHeaders(), credentials: 'same-origin', cache: 'no-store' });
      if (r.status === 401) throw new Cut();
      if (!r.ok) {
        let e = {}; try { e = await r.json(); } catch (_) { /* no body */ }
        const code = typeof e.error === 'string' ? e.error : '';
        throw new Error(code === 'tts_cap_reached' ? 'This month\'s limit for reading aloud is reached. You can raise it in Settings.'
          : code === 'tts_off' ? 'Reading aloud is not set up on this relay.'
          : r.status === 429 ? ((e.error && e.error.message) || e.message || 'Many readings in a short time. Try again in a few minutes.')
          : r.status === 404 ? 'This text cannot be read aloud.' : 'The voice could not be fetched. Try again.');
      }
      if (S.id !== id) return;
      S.url = URL.createObjectURL(await r.blob());
      S.audio = new Audio(S.url);
      S.audio.addEventListener('play', () => { mediaState('playing'); playerRender(); redraw(); });
      S.audio.addEventListener('pause', () => { mediaState('paused'); playerRender(); redraw(); });
      S.audio.addEventListener('ended', () => speakStop());
      S.busy = false;
      mediaSession();
      await S.audio.play();
    } catch (x) {
      if (x instanceof Cut) return cut();
      if (S.id !== id) return; // another text is read by now: this one's failure is not its end
      speakStop(); toast(x.message, true);
    }
  }
  function speakStop() {
    if (S.audio) { try { S.audio.pause(); } catch (_) { /* gone */ } S.audio = null; }
    if (S.url) { URL.revokeObjectURL(S.url); S.url = null; }
    S.id = null; S.busy = false; mediaState('none');
    playerRender(); redraw();
  }
  // The Media Session: the reading shows on the lock screen and in the browser's media controls; the keys work.
  function mediaSession() {
    const ms = navigator.mediaSession;
    if (!ms) return;
    try {
      ms.metadata = new MediaMetadata({ title: S.title, artist: S.who || 'orch', album: 'orch', artwork: [{ src: '/app/icon-192.png', sizes: '192x192', type: 'image/png' }, { src: '/app/icon-512.png', sizes: '512x512', type: 'image/png' }] });
      const on = (a, f) => { try { ms.setActionHandler(a, f); } catch (_) { /* this browser has no such key */ } };
      on('play', () => S.audio && S.audio.play());
      on('pause', () => S.audio && S.audio.pause());
      on('stop', () => speakStop());
      on('seekbackward', () => { if (S.audio) S.audio.currentTime = Math.max(0, S.audio.currentTime - 10); });
      on('seekforward', () => { if (S.audio) S.audio.currentTime = Math.min(S.audio.duration || 0, S.audio.currentTime + 10); });
    } catch (_) { /* no media session here */ }
  }
  function mediaState(s) { try { if (navigator.mediaSession) navigator.mediaSession.playbackState = s; } catch (_) { /* old browser */ } }
  function playerRender() {
    const box = $('#b-player');
    if (!box) return;
    box.hidden = !S.id;
    if (!S.id) { box.innerHTML = ''; return; }
    const playing = S.audio && !S.audio.paused;
    box.innerHTML = `<span class="x-player-ic" aria-hidden="true">${ic('wave', 16)}</span><span class="grow x-player-t"><strong class="truncate">${esc(S.title)}</strong><span class="meta truncate">${esc(S.busy ? 'Getting the voice…' : (S.who ? S.who + ' · ' : '') + (playing ? 'Reading aloud' : 'Paused'))}</span></span>
      <button type="button" class="btn ghost icon" data-player="toggle" aria-label="${playing ? 'Pause' : 'Play'}"${S.busy ? ' disabled' : ''}>${ic(playing ? 'pause' : 'play', 18)}</button><button type="button" class="btn ghost icon" data-player="stop" aria-label="Stop reading">${ic('stop', 18)}</button>`;
  }

  // ---- groups: chats with several workspaces, held by one workspace's ticket (phone app GroupStore) ----
  function wsNames() { const o = {}; for (const w of D.ws) o[w.id] = w.name; return o; }
  let GC = { src: null, ws: null, rows: null, n: 0, out: [] };
  function groupList() {
    if (GC.src !== D.messages || GC.ws !== D.ws || GC.rows !== F.rows || GC.n !== F.rows.length) GC = { src: D.messages, ws: D.ws, rows: F.rows, n: F.rows.length, out: R.groupsOf(D.messages.concat(R.groupItems(F.rows)), wsNames(), [...ownIds()]) };
    return GC.out;
  }
  const groupByKey = (k) => groupList().find((g) => g.key === k);
  const ticketGroup = (ws, ticket) => groupList().find((g) => g.host === ws && g.id === 'grp_' + ticket);
  function groupMuted(g) { const s = V.settings; const m = s && Array.isArray(s.group_mutes) && s.group_mutes.find((x) => x.host === g.host && x.id === g.id); return m ? m.until || m.muted_until || 'forever' : null; }
  function groupsListHtml() {
    const all = groupList().filter((g) => !isHiddenHere(g.host)), open = all.filter((g) => !g.closed), done = all.filter((g) => g.closed);
    if (!open.length && !done.length) return '';
    const row = (g) => `<button type="button" class="b-row x-chat" role="listitem" data-open-group="${esc(g.key)}" aria-current="${V.kind === 'group' && V.id === g.key}"><span class="wsb s32 x-grp" aria-hidden="true">${ic('users', 16)}</span>
      <span class="grow"><span class="x-line"><strong class="truncate">${esc(g.title)}</strong>${g.at ? `<time class="meta">${esc(when(g.at))}</time>` : ''}</span>
      <span class="x-line"><span class="truncate muted">${esc(g.last ? g.last.text : R.stripText(g.members.map((m) => m.name)))}</span></span>
      <span class="x-line"><span class="meta truncate">${esc(g.hostName)} · ${g.members.length} workspaces${groupMuted(g) ? ' · muted' : ''}</span></span></span></button>`;
    return `<h2 class="x-eyebrow">Groups</h2><div class="b-group" role="list">${open.map(row).join('')}</div>
      ${done.length ? `<details class="x-fold"${V.groupsOpen ? ' open' : ''} data-groups-done><summary class="btn ghost sm">${ic('check', 14)}Finished groups <span class="count">${done.length}</span></summary><div class="b-group" role="list">${done.map(row).join('')}</div></details>` : ''}`;
  }
  function groupPane(g) {
    const items = [];
    for (const l of g.lines) {
      // quiet = helpers among themselves. The host marks its copy of a person's text quiet too, but a person's words
      // stay: without this my own text went away as soon as the host had it (ORCH-5399)
      if (l.quiet && !l.task && !l.files && l.sender !== 'you' && l.sender !== 'other') continue;
      if (l.event) { const t = R.groupEventText(l.event, g.hostName, g.names[l.event.ws] || 'Workspace', null); if (t) items.push(`<p class="sys-line">${esc(t)}</p>`); continue; }
      if (l.task) items.push(`<p class="sys-line">${esc((g.names[l.task.ws] || 'Workspace') + ': ' + (l.task.title ? l.task.title + ' · ' : '') + R.taskLabel(l.task.status, g.names[l.task.ws] || 'Workspace'))}</p>`);
      // my own text knows all its files and its place, also a file the group did not get (ORCH-6537)
      const own = l.sender === 'you' && l.origin ? D.messages.find((it) => it.message.id === l.origin) : null, sent = (own && own.message.body) || {};
      const files = sentFiles(sent.attachments && sent.attachments.length ? sent.attachments : (l.files || []).map((f) => ({ ...f, mime: f.mime || picMime(f.name) }))) + (sent.location ? locationChip(sent.location) : '');
      if (!l.text && !files) continue;
      const mine = l.sender === 'you', ws = l.sender.split(':')[1];
      const who = mine ? '' : l.sender === 'other' ? SOMEONE : (g.names[ws] || 'Workspace');
      items.push(`<div class="thread-line msg-row${mine ? ' mine' : ''}">${mine ? '' : `<span class="avatar helper" aria-hidden="true">${ic('spark', 14)}</span>`}<div class="msg-bubble">${who ? `<span class="msg-from">${esc(who)}</span>` : ''}${l.text ? `<span class="thread-line-text">${rich(l.text)}</span>` : ''}${files ? `<div class="msg-files">${files}</div>` : ''}<div class="x-foot"><span class="msg-time">${esc(when(l.at))}</span></div></div></div>`);
    }
    // own texts the host has not echoed yet: its copy names the text it came from (the words may differ, ORCH-5399)
    for (const it of D.messages) { const m = it.message; if (isDev(m.from) && m.to === g.host && m.ticket === g.ticket && !(m.body && m.body.load) && !g.lines.some((l) => (l.origin ? l.origin === m.id : l.sender === 'you' && l.text === (m.body && m.body.text)))) items.push(bubble({ k: 'me', at: m.created_at, text: (m.body && m.body.text) || '', files: m.body && m.body.attachments, location: m.body && m.body.location, delivered: it.delivered_at, id: m.id })); }
    // texts on their way from here (ORCH-5839, ORCH-5462), shown as in every other chat until the relay's list or the host's copy has them
    for (const o of outLines(g.host, g.ticket)) if (!D.messages.some((it) => it.message.id === o.id) && !g.lines.some((l) => (l.origin ? l.origin === o.id : l.sender === 'you' && l.text === o.text))) items.push(bubble(o));
    const mute = groupMuted(g), reply = R.groupReplyTo(g);
    return `<header class="b-thread-h"><button type="button" class="btn ghost icon b-back" data-back aria-label="Back to chats">${ic('chevron-right', 18)}</button><span class="wsb s32 x-grp" aria-hidden="true">${ic('users', 16)}</span>
      <div class="grow"><h1 class="truncate">${esc(g.title)}</h1><span class="meta truncate" data-group-members>${esc(R.stripText(g.members.map((m) => m.name)))}</span></div>
      <label class="sr-only" for="gm-${esc(g.id)}">Notifications for this group</label><select class="input x-select" id="gm-${esc(g.id)}" data-group-mute="${esc(g.key)}">${MUTES.map(([k, t]) => `<option value="${k}"${(!mute && !k) || (mute === 'forever' && k === 'forever') ? ' selected' : ''}>${esc(t)}</option>`).join('')}${mute && mute !== 'forever' ? `<option value="keep" selected>Muted until ${esc(when(mute))}</option>` : ''}</select></header>
      <div class="b-scroll" tabindex="0" role="log" aria-label="Group ${esc(g.title)}"><div class="x-log"><p class="meta x-note">${esc('Members see the group\'s messages from when they joined, and the files shared before that. They do not see the rest of the ' + g.hostName + ' ticket.')}</p>${items.join('') || '<p class="meta">Nothing written here yet.</p>'}</div></div>
      <div class="b-compose">${g.closed ? '<p class="meta x-note">This group is done. Its messages stay here.</p>' : reply ? composerHtml(wsById(g.host) || { id: g.host, name: g.hostName, last_seen: new Date().toISOString() }, null, { group: g }) : `<p class="meta x-note">${esc('You can answer once ' + g.hostName + ' wrote to you here.')}</p>`}</div>`;
  }

  // ---- team chat: who is in a ticket chat, Add a workspace, @ a member (TeamChatRules, MentionRules) ----
  function teamOf(t, w) {
    const g = ticketGroup(t.ws, t.ticket), members = R.teamMembers(g, t.ws, w.name);
    return { g, members, candidates: R.teamCandidates(D.ws, members, t.ws) };
  }
  function teamStrip(t, w) {
    // only when a second workspace takes part; the first one is added from the button in the head (ORCH-6362)
    const { members, candidates } = teamOf(t, w);
    if (members.length < 2) return '';
    return `<div class="x-team" data-team><span class="x-team-ic" aria-hidden="true">${ic('users', 16)}</span><span class="grow truncate"><span class="meta">In this chat:</span> ${esc(R.stripText(members.map((m) => m.name)))}</span><button type="button" class="btn outline sm" data-team-open="${esc(t.id)}">${candidates.length ? ic('plus', 14) + 'Add' : 'Who is here'}</button></div>`;
  }
  function teamAddButton(t, w) {
    const { members, candidates } = teamOf(t, w);
    return members.length < 2 && candidates.length ? `<button type="button" class="btn ghost icon" data-team-open="${esc(t.id)}" aria-label="Add to this chat">${ic('users', 18)}</button>` : '';
  }
  function teamDialog() {
    const t = tById(V.teamFor), w = t && wsById(t.ws);
    const dlg = $('#team');
    if (!t || !w) { if (dlg.open) dlg.close(); return; }
    const { members, candidates } = teamOf(t, w);
    $('#team-body').innerHTML = `<ul class="x-members">${members.map((m) => `<li class="card-row"><span class="grow"><strong>${esc(m.name)}</strong><br><span class="meta">${esc(R.addedLine(m, t.ws, w.name))}</span></span></li>`).join('')}</ul>
      ${candidates.length ? `<h3 class="x-h3">Add a workspace</h3><p class="meta">They see this ticket and the earlier messages in this chat, including places, voice notes and file names. If you remove them later, what they already got stays with them.</p>
        <div class="pick-list">${candidates.map((c) => `<button type="button" class="pick-row" data-team-add="${esc(c.id)}"><span class="grow"><strong>${esc(c.name)}</strong></span>${ic('plus', 16)}</button>`).join('')}</div>`
        : `<p class="meta">${esc('No other workspace can be added. Only workspaces the admin lets talk with ' + w.name + ' show here.')}</p>`}`;
    if (!dlg.open) dlg.showModal();
  }
  async function teamAdd(wsId) {
    const t = tById(V.teamFor), c = wsById(wsId);
    if (!t || !c) return;
    $('#team').close();
    try {
      const how = await sendText(t.ws, { text: R.addText(c.name), ticket: t.ticket, team: { add: wsId } }, []).then(outcome);
      if (how !== 'refused') toast(how === 'queued' ? QUEUED_WORDS : 'Asked ' + ((wsById(t.ws) || {}).name || 'the workspace') + ' to add ' + c.name + '. It shows here once it is in.');
      await refresh();
    } catch (x) { sendError(x); }
  }
  // The members the @ list offers in a ticket chat with more than one workspace.
  function mentionables() {
    const t = V.kind === 'ticket' ? tById(V.id) : null, w = t && wsById(t.ws);
    if (!t || !w) return [];
    const { members } = teamOf(t, w);
    return members.length > 1 ? members : [];
  }
  function mentionList() {
    const box = $('#b-thread [data-mention-list]');
    if (!box) return;
    const all = mentionables(), inp = $('#b-thread [data-composer] [name=text]');
    const q = inp && all.length ? R.mentionQuery(inp.value) : null;
    const hits = q == null ? [] : R.mentionMatches(all, q);
    box.hidden = !hits.length;
    box.innerHTML = hits.map((m, i) => `<button type="button" class="menu-item" role="option" id="b-mention-${i}" data-mention="${esc(m.ws)}" aria-selected="${i === 0}">${ic('users', 14)}${esc(m.name)}</button>`).join('');
    if (inp) { inp.setAttribute('aria-expanded', String(!!hits.length)); mentionMark(inp, box, 0); }
  }
  // the marked name: Enter puts it in, the arrow keys move it (as in the dashboard's Chat)
  function mentionMark(inp, box, at) {
    const all = [...box.querySelectorAll('[data-mention]')];
    all.forEach((b, i) => b.setAttribute('aria-selected', String(i === at)));
    if (all[at]) { inp.setAttribute('aria-activedescendant', all[at].id); all[at].scrollIntoView?.({ block: 'nearest' }); } else inp.removeAttribute('aria-activedescendant');
  }
  function mentionKey(e) {
    const box = $('#b-thread [data-mention-list]:not([hidden])'), all = box ? [...box.querySelectorAll('[data-mention]')] : [];
    if (!all.length || e.isComposing) return;
    const at = Math.max(0, all.findIndex((b) => b.getAttribute('aria-selected') === 'true'));
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); mentionPick(all[at].dataset.mention); }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); mentionMark(e.target, box, (at + (e.key === 'ArrowDown' ? 1 : all.length - 1)) % all.length); }
  }
  function mentionPick(wsId) {
    const m = mentionables().find((x) => x.ws === wsId), inp = $('#b-thread [data-composer] [name=text]');
    if (!m || !inp) return;
    inp.value = R.mentionInsert(m.name, inp.value);
    if (!V.mentions.includes(wsId)) V.mentions.push(wsId);
    draftKeep();
    mentionList(); inp.focus();
  }
  // What a ticket text carries for the team: the picked members still named in it.
  function teamField(text) {
    const all = mentionables(), kept = text ? R.mentionsKept(V.mentions, text, all) : [];
    return kept.length ? { team: { mentions: kept } } : {};
  }

  // ---- the Start tab: pinned pages and apps of each workspace, its dashboard in a new tab ----
  function tilesHtml(tiles) {
    return `<div class="x-tiles">${tiles.map((t) => (t.open === 'viewer'
      ? `<button type="button" class="x-tile" data-view-pub="${esc(t.url)}" data-title="${esc(t.title)}"><span class="x-tile-ic" aria-hidden="true">${ic('page', 18)}</span><span class="truncate">${esc(t.title)}</span></button>`
      : `<a class="x-tile" href="${esc(t.url)}" target="_blank" rel="noopener noreferrer"><span class="x-tile-ic" aria-hidden="true">${ic(t.kind === 'file' ? 'page' : 'globe', 18)}</span><span class="truncate">${esc(t.title)}</span>${ic('external', 14)}</a>`)).join('')}</div>`;
  }
  // ORCH-4249 "Your workspaces" (the relay page /login): every workspace the person has a right on, as even tiles:
  // what needs them there, Open dashboard, its pins; Offline and Address not set say why it does not open.
  function placesHtml() {
    const { rows, summary } = R.placeRows(D.places, (id) => (wsById(id) && !isHiddenHere(id) ? wsNeeds(id) : null));
    if (!rows.length) return `<div class="empty-state"><span class="ico">${ic('pinned', 20)}</span><strong>No workspace yet</strong><p>Your relay admin gives you the workspaces you may open.</p></div>`;
    const at = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '');
    const badge = (r) => {
      const w = wsById(r.id) || { name: r.name, c: COLORS[rows.indexOf(r) % COLORS.length], last_seen: r.state === 'open' ? new Date().toISOString() : r.last_seen };
      return wsb(r.state === 'open' ? w : { ...w, last_seen: null });
    };
    const subOf = (r) => (r.state === 'offline' ? 'Offline' : r.state === 'noaddress' ? 'Address not set' : r.needs > 0 ? r.needs + ' need you' : r.needs === 0 ? 'Nothing waiting' : '');
    const subHtml = (r) => (subOf(r) ? `<span class="meta${r.needs > 0 && r.state === 'open' ? ' x-start-busy' : ''}">${esc(subOf(r))}</span>` : '');
    const shown = rows.filter((r) => !r.hidden), away = rows.filter((r) => r.hidden);
    return (summary ? `<p class="muted x-start-sum">${esc(summary)}</p>` : '') + `<div class="x-start-grid">${shown.map((r) => {
      const why = r.state === 'offline' ? (r.last_seen ? 'Not heard from since ' + at(r.last_seen) : 'Not heard from yet') : r.state === 'noaddress' ? 'Your relay admin can set it' : '';
      return `<section class="card x-start${r.state === 'open' ? '' : ' is-off'}" aria-label="${esc(r.name)}"><div class="card-h x-start-h">${badge(r)}<span class="grow x-start-name"><strong class="truncate">${esc(r.name)}</strong>${subHtml(r)}</span><details class="dropdown x-start-more" data-place-menu="${esc(r.id)}"${V.placeMenu === r.id ? ' open' : ''}><summary class="btn ghost icon sm" aria-label="More for ${esc(r.name)}">⋯</summary><div class="menu-pop"><button type="button" class="menu-item" data-place-hide="${esc(r.id)}">Hide</button></div></details></div>
        <div class="x-start-body">${r.state === 'open'
          ? `<a class="btn outline x-start-open" href="${esc(r.dashboard)}" target="_blank" rel="noopener noreferrer" data-dashboard>${ic('external', 14)}Open dashboard</a>${r.local ? `<a class="meta x-start-local" href="${esc(r.local)}" target="_blank" rel="noopener noreferrer" title="${esc(r.local)}">Open on its own computer</a>` : ''}`
          : `<p class="meta">${esc(why)}</p>`}</div>
        ${r.state === 'open' && r.tiles.length ? tilesHtml(r.tiles) : ''}</section>`;
    }).join('')}</div>${away.length ? `<details class="x-fold x-away"${V.hiddenOpen ? ' open' : ''} data-places-hidden><summary class="btn ghost sm"><span class="chev" aria-hidden="true"></span>Hidden (${away.length})</summary><div class="card" role="list">${away.map((r) => `<div class="x-away-row" role="listitem">${badge(r)}<span class="grow x-start-name"><strong class="truncate">${esc(r.name)}</strong>${subHtml(r)}</span>${r.state === 'open' ? `<a class="btn ghost sm" href="${esc(r.dashboard)}" target="_blank" rel="noopener noreferrer" data-dashboard aria-label="Open dashboard of ${esc(r.name)}">${ic('external', 14)}<span class="wide-only">Open dashboard</span></a>` : ''}<button type="button" class="btn outline sm" data-place-show="${esc(r.id)}" aria-label="Show ${esc(r.name)}">Show</button></div>`).join('')}</div></details>` : ''}<p class="meta x-list-note">A dashboard opens in a new tab and asks for its own sign-in. Some are only on the private network.</p>`;
  }
  // Hide and Show (ORCH-4525): the relay keeps it for this person, so the dashboards and the phone show the same list.
  // The list changes at once; when the relay does not take it, the row goes back and a line says so.
  async function placeHide(id, hidden) {
    const set = (v) => { const p = (D.places || []).find((x) => x.id === id); if (p) p.hidden = v; V.hideN++; V.placeMenu = null; render(); return p; };
    const p = set(hidden);
    if (!p) return;
    const press = {}, latest = () => placeHide.last[id] === press;
    placeHide.last = { ...placeHide.last, [id]: press };
    const next = $('[data-places-hidden] > summary'); if (next) next.focus(); // the pressed button is gone
    try {
      // one after the other, so the relay ends with the last press; only the last press speaks or goes back
      const sent = (placeHide.sent || Promise.resolve()).catch(() => {}).then(() => api('POST', '/app/places/hidden', { workspace: id, hidden }));
      placeHide.sent = sent;
      await sent;
      if (latest()) toast(p.name + (hidden ? ' is hidden. You find it under Hidden.' : ' is shown again.'));
    } catch (x) { if (x instanceof Cut) return cut(); if (!latest()) return; set(!hidden); toast('The change was not saved. Try again.', true); }
  }
  // What is open stays open when the list is drawn again; a click elsewhere or Escape closes the menu.
  document.addEventListener('toggle', (e) => {
    const el = e.target;
    if (!el.dataset || !el.isConnected) return;
    if (el.dataset.placesHidden !== undefined) V.hiddenOpen = el.open;
    else if (el.dataset.hiddenHere !== undefined) V.hereOpen = el.open;
    else if (el.dataset.needsRead !== undefined) V.readOpen = el.open;
    else if (el.dataset.placeMenu) { if (el.open) V.placeMenu = el.dataset.placeMenu; else if (V.placeMenu === el.dataset.placeMenu) V.placeMenu = null; }
  }, true);
  const placeMenus = (keep) => $$('[data-place-menu][open]').forEach((x) => { if (x !== keep) x.open = false; });
  document.addEventListener('click', (e) => placeMenus(e.target.closest('[data-place-menu]')));
  document.addEventListener('keydown', (e) => {
    const m = e.key === 'Escape' && $('[data-place-menu][open]');
    if (m) { m.open = false; m.querySelector('summary').focus(); }
  });

  // ---- Read all and Hide in this browser (ORCH-6215): the ⋯ of a chat row, the same two as the phone's swipe ----
  // Hiding is this browser's own choice, kept here: nothing is deleted, no computer and no other device hears of it, and
  // only the person brings a workspace back, never a new message. The relay keeps a mute per browser: hiding uses it to
  // keep the notifications away, and Show puts back the mute from before. A shared computer keeps the choice only while
  // the page is open and gets no notifications, so nothing is muted there. Not `hidden` of the Start tab (ORCH-4525),
  // which is the person's on every device.
  const HERE = 'orch.app.here';
  const H = { dev: null, hidden: {}, restoring: {}, read: {}, filter: { show: 'all', ws: [] } }; // hidden, restoring: workspace -> its mute from before ('' = none)
  // read: entry of Needs you -> what it said when it was marked as read (ORCH-6352); filter: of the Tickets list (ORCH-6353)
  const READ_MAX = 1000;
  const filterOf = (f) => ({ show: R.TICKET_SHOW.some(([k]) => k === (f || {}).show) ? f.show : 'all', ws: Array.isArray((f || {}).ws) ? f.ws.filter((x) => typeof x === 'string') : [] });
  function hereLoad() {
    if (!DEV || H.dev === DEV.id) return H;
    let k = null; try { k = JSON.parse(lsGet(HERE) || 'null'); } catch (_) { /* not ours */ }
    if (!k || k.dev !== DEV.id) k = {};
    const map = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});
    Object.assign(H, { dev: DEV.id, hidden: map(k.hidden), restoring: map(k.restoring), read: map(k.read), filter: filterOf(k.filter) });
    F.readAll = { marks: map(k.marks), news: map(k.news) };
    return H;
  }
  function hereSave() {
    const plain = H.filter.show === 'all' && !H.filter.ws.length;
    const all = { dev: H.dev, hidden: H.hidden, restoring: H.restoring, read: H.read, ...(plain ? {} : { filter: H.filter }), marks: F.readAll.marks, news: F.readAll.news };
    const empty = plain && !['hidden', 'restoring', 'read', 'marks', 'news'].some((k) => Object.keys(all[k]).length);
    lsSet(HERE, SHARED || empty || !H.dev ? null : JSON.stringify(all));
  }
  // signed out: nothing of it stays
  // another tab of this browser changed it: take its state, or the next save here would undo it
  window.addEventListener('storage', (e) => { if (e.key === HERE && H.dev) { H.dev = null; redraw(); } });
  function hereForget() { clearTimeout(V.readTimer); V.readTimer = null; V.readUndo = null; toast.undo = null; Object.assign(H, { dev: null, hidden: {}, restoring: {}, read: {}, filter: filterOf() }); F.readAll = { marks: {}, news: {} }; lsSet(HERE, null); }
  const isHiddenHere = (ws) => hereLoad().hidden[ws] !== undefined;
  const shownWs = () => D.ws.filter((w) => !isHiddenHere(w.id));
  function hideHere(ws) {
    const w = wsById(ws); if (!w || isHiddenHere(ws)) return;
    // hidden again before the old mute was back: that one still counts, not the silence of the hiding
    H.hidden[ws] = H.restoring[ws] !== undefined ? H.restoring[ws] : w.muted_until || '';
    delete H.restoring[ws]; hereSave();
    V.placeMenu = null;
    if ((V.kind === 'chat' && V.id === ws) || (['ticket', 'group'].includes(V.kind) && String(V.id).startsWith(ws + '/')) || (V.kind === 'group' && (groupByKey(V.id) || {}).host === ws)) { V.kind = null; V.id = null; V.picked0 = true; } // no other chat opens by itself: that would read it
    render();
    const line = $('[data-hidden-here] > summary'); if (line) line.focus({ preventScroll: true }); // the pressed button is gone
    toast(w.name + ' is hidden in this browser only. No notifications here, nothing deleted.', false, () => showHere(ws, true));
    hereSync();
  }
  function showHere(ws, quiet) {
    if (!isHiddenHere(ws)) return;
    H.restoring[ws] = H.hidden[ws]; delete H.hidden[ws]; hereSave();
    render();
    const row = $(`[data-open-chat="${CSS.escape(ws)}"]`); if (row) row.focus({ preventScroll: true });
    if (!quiet) toast(((wsById(ws) || {}).name || 'The workspace') + ' is shown again.');
    hereSync();
  }
  // the ⋯ of a chat row
  const chatMenu = (w, unread) => `<details class="dropdown x-row-more" data-place-menu="${esc(w.id)}"${V.placeMenu === w.id ? ' open' : ''}><summary class="btn ghost icon sm" aria-label="More for ${esc(w.name)}">⋯</summary><div class="menu-pop">${unread ? `<button type="button" class="menu-item" data-read-all="${esc(w.id)}">Read all</button>` : ''}<button type="button" class="menu-item" data-hide-here="${esc(w.id)}">Hide in this browser</button></div></details>`;
  // the quiet line at the end of Chats; open by itself when nothing else is left to show
  function hiddenHereHtml() {
    const away = D.ws.filter((w) => isHiddenHere(w.id)).sort((a, b) => a.name.localeCompare(b.name));
    if (!away.length) return '';
    const open = V.hereOpen || away.length === D.ws.length;
    return `<details class="x-fold x-away"${open ? ' open' : ''} data-hidden-here><summary class="btn ghost sm"><span class="chev" aria-hidden="true"></span>${away.length} hidden in this browser</summary>
      <p class="meta x-list-note">Hidden only in this browser: the chats, tickets and questions, with no notifications. Nothing is deleted, and your phone and computer still show them.</p>
      <div class="card" role="list">${away.map((w) => `<div class="x-away-row" role="listitem">${wsb(w)}<strong class="grow truncate">${esc(w.name)}</strong><button type="button" class="btn outline sm" data-show-here="${esc(w.id)}" aria-label="Show ${esc(w.name)}">Show</button></div>`).join('')}</div></details>`;
  }

  function ticketFilterSet(f, sel) {
    H.filter = filterOf(f); hereSave(); render();
    const b = $(sel); if (b) b.focus({ preventScroll: true }); // the pressed button was drawn again
  }

  // Read all: every chat of the workspace is read here at once. The read marks and the seen news, which the
  // person's phone and other browsers take over, go out when the Undo is over: a mark never moves back there.
  // tid: Mark as read of one ticket (null = the workspace's own chat); not given = the whole workspace. Both take the entries
  // out of Needs you; nothing is answered. Opening a ticket is not this: its question stays on the list.
  function readAll(ws, tid) {
    const w = wsById(ws); if (!w) return;
    const one = tid !== undefined, here = (t) => !one || (t || null) === tid;
    readUndoEnd();
    const top = {}, R0 = F.readAll, marks = {}, news = {};
    for (const m of F.rows) if (wsOfItem(m) === ws && here(tidOf(m)) && !isDev(m.from) && !isStop(m) && m.chat && Number.isInteger(m.seq)) top[m.chat] = Math.max(top[m.chat] || 0, m.seq);
    for (const [chat, upto] of Object.entries(top)) if (upto > readUpTo(chat)) marks[chat] = { ws, upto };
    for (const n of (V.settings && V.settings.ticket_news) || []) if (n.workspace === ws && here(n.ticket) && newsLeft(ws, n.ticket)) news[ws + '/' + n.ticket] = { ws, ticket: n.ticket, unseen: n.unseen };
    const read = needsItems().filter((it) => it.ws === ws && here(it.ticket)).map((it) => [it.id, R.stampOf(it.words)]);
    V.placeMenu = null;
    if (Object.keys(marks).length + Object.keys(news).length + read.length) {
      V.readUndo = { ws, tid, read, marks: Object.keys(marks).map((k) => [k, R0.marks[k]]), news: Object.keys(news).map((k) => [k, R0.news[k]]) };
      Object.assign(R0.marks, marks); Object.assign(R0.news, news);
      H.read = Object.fromEntries(Object.entries(H.read).filter(([k]) => !read.some(([id]) => id === k)).concat(read).slice(-READ_MAX)); hereSave();
      V.readTimer = setTimeout(() => { readUndoEnd(); hereSync(); }, UNDO_MS);
    }
    render();
    const more = one ? $('[data-needs-read] > summary') : $(`[data-place-menu="${CSS.escape(ws)}"] > summary`); if (more) more.focus({ preventScroll: true });
    toast(one ? ((tid && (tById(ws + '/' + tid) || {}).title) || w.name) + ' is read. Nothing was answered.' : 'Everything in ' + w.name + ' is read.', false, V.readUndo ? readAllUndo : null);
  }
  function readAllUndo() {
    const u = V.readUndo; if (!u) return;
    clearTimeout(V.readTimer); V.readTimer = null; V.readUndo = null;
    for (const part of ['marks', 'news']) for (const [k, was] of u[part]) { if (was) F.readAll[part][k] = was; else delete F.readAll[part][k]; }
    for (const [id] of u.read) delete H.read[id];
    hereSave(); render();
    const more = u.tid !== undefined ? $(`[data-mark-read="${CSS.escape(u.ws + '/' + (u.tid || ''))}"]`) : $(`[data-place-menu="${CSS.escape(u.ws)}"] > summary`); if (more) more.focus({ preventScroll: true }); // the pressed button is gone
  }
  function readUndoEnd() {
    const u = V.readUndo; clearTimeout(V.readTimer); V.readTimer = null; V.readUndo = null;
    if (u) noticesClear(u.ws, u.tid);
  }
  // the notifications of a workspace that are already shown go too
  async function noticesClear(ws, tid) {
    try { for (const n of await P.reg.getNotifications()) { const id = String(((n.data || {}).open || {}).id || ''); if (tid !== undefined ? id === (tid ? ws + '/' + tid : ws) : id === ws || id.startsWith(ws + '/')) n.close(); } } catch (_) { /* no notifications here */ }
  }

  // Tells the relay what this browser decided: the mutes of hidden and shown workspaces, and the marks of Read all.
  // Quiet: what does not get through stays and goes with the next read of the page.
  function hereSync() {
    if (!DEV || P.offline) return Promise.resolve();
    hereLoad();
    if (hereSync.now) { hereSync.again = true; return hereSync.now; }
    const run = hereSync.now = (async () => { do { hereSync.again = false; await hereTell(DEV); } while (hereSync.again && DEV); })()
      .catch((x) => { if (x instanceof Cut) cut(); }).finally(() => { hereSync.now = null; });
    return run;
  }
  const passes = (x) => !x.status || x.status >= 500 || x.status === 429; // try again later
  async function hereTell(dev) {
    const mute = async (ws, until) => {
      await api('PATCH', '/v1/phone/workspaces/' + encodeURIComponent(ws), { muted_until: until });
      const w = DEV === dev && wsById(ws); if (w) w.muted_until = until;
    };
    const before = (v) => (v === 'forever' || Date.parse(v) > Date.now() ? v : null);
    for (const ws of Object.keys(H.hidden)) {
      const w = wsById(ws); if (!w) continue;
      noticesClear(ws);
      const want = SHARED ? before(H.hidden[ws]) : 'forever';
      if ((w.muted_until === 'forever') === (want === 'forever')) continue;
      try { await mute(ws, want); } catch (x) { if (x instanceof Cut) throw x; if (passes(x)) break; }
      if (DEV !== dev) return;
    }
    for (const [ws, was] of Object.entries(H.restoring)) {
      if (!wsById(ws)) continue;
      try { await mute(ws, before(was)); } catch (x) { if (x instanceof Cut) throw x; if (passes(x)) break; }
      if (DEV !== dev) return;
      if (H.restoring[ws] === was) { delete H.restoring[ws]; hereSave(); }
    }
    const held = new Set(V.readUndo ? [...V.readUndo.marks, ...V.readUndo.news].map(([k]) => k) : []);
    let told = 0;
    for (const [chat, r] of Object.entries(F.readAll.marks)) {
      if (held.has(chat) || r.told || F.filling) continue;
      let done = personMark(chat) >= r.upto;
      if (!done && DKEY) try { await sendMark(r.ws, chat, r.upto); done = true; } catch (x) { if (x instanceof Cut) throw x; if (passes(x)) break; r.told = true; } // refused: it stays read here
      if (DEV !== dev) return;
      if (done && F.readAll.marks[chat] === r) delete F.readAll.marks[chat];
      told++;
    }
    for (const [k, r] of Object.entries(F.readAll.news)) {
      if (held.has(k) || !V.settings) continue;
      const n = newsOf(r.ws, r.ticket);
      if (n && n.unseen && n.unseen <= r.unseen) try { await newsPatch(r, { seen: true }); } catch (x) { if (x instanceof Cut) throw x; if (passes(x)) break; }
      if (DEV !== dev) return;
      if (F.readAll.news[k] === r) delete F.readAll.news[k];
      told++;
    }
    if (told) { hereSave(); redraw(); }
  }
  // a shared computer keeps nothing for the next start: the marks go now
  window.addEventListener('pagehide', () => { if (SHARED && V.readUndo) { readUndoEnd(); hereSync(); } });
  function startHtml() {
    if (Array.isArray(D.places)) return placesHtml();
    const rows = R.startRows(D.ws);
    if (!rows.length) return `<div class="empty-state"><span class="ico">${ic('pinned', 20)}</span><strong>Nothing pinned yet</strong><p>Pin pages in Publish on the computer. A workspace's dashboard shows here once your relay admin set its address.</p></div>`;
    return rows.map((r) => {
      const w = wsById(r.id) || { name: r.name, c: '' };
      return `<section class="card x-start" aria-label="${esc(r.name)}"><div class="card-h x-start-h">${wsb(w)}<strong class="grow truncate">${esc(r.name)}</strong>${r.dashboard ? `<a class="btn outline sm" href="${esc(r.dashboard)}" target="_blank" rel="noopener noreferrer" data-dashboard>${ic('external', 14)}Dashboard</a>` : ''}</div>
        ${r.tiles.length ? tilesHtml(r.tiles) : '<p class="meta x-start-none">Nothing pinned. Pin pages in Publish on the computer.</p>'}</section>`;
    }).join('') + '<p class="meta x-list-note">A dashboard opens in a new tab and asks for its own sign-in. Some are only on the private network.</p>';
  }

  // ---- the viewer: a picture, a page or a published file, with comment pins sent as feedback ----
  // view = {title, kind: image|html|pub, blob, url, artifact, rev, ticket (ws/ticket id), src (object URL)}
  function openView(v) {
    if (V.view && V.view.src) URL.revokeObjectURL(V.view.src);
    V.view = v; V.pins = []; V.pinMode = false; V.pinEdit = null; V.backTo = V.kind === 'view' ? V.backTo : { kind: V.kind, id: V.id };
    go('view', v.blob || v.url || v.title);
    if (v.blob) loadViewBlob(v);
  }
  async function loadViewBlob(v) {
    try {
      // an old browser link signs in with its token, as for every other file (cards.js loadBlob)
      const h = DEV.web ? webHeaders() : { 'X-Orch-Phone': DEV.id, Authorization: 'Bearer ' + DEV.token };
      const r = await fetch('/v1/phone/blobs/' + encodeURIComponent(v.blob), { headers: h, credentials: DEV.web ? 'same-origin' : 'omit', cache: 'no-store' });
      if (r.status === 401) throw new Cut();
      if (!r.ok) throw new Error();
      if (V.view !== v) return;
      if (v.kind === 'image') { v.src = URL.createObjectURL(await r.blob()); render(); }
      else if (v.mime) { v.src = URL.createObjectURL(new Blob([await r.arrayBuffer()], { type: v.mime })); render(); }
      else { v.html = await r.text(); frameSend(); }
    } catch (x) { if (x instanceof Cut) return cut(); if (V.view === v) { v.failed = true; render(); } }
  }
  const canComment = (v) => !!(v && v.artifact && v.rev && v.ticket && R.feedbackOf(v.artifact, v.rev, []));
  function viewPane() {
    const v = V.view;
    if (!v) return '';
    let body;
    if (v.failed) body = `<div class="empty-state"><span class="ico">${ic('x', 20)}</span><strong>This could not be opened</strong><p>The link may be wrong or the file gone. Open it on the computer.</p></div>`;
    else if (v.kind === 'image') body = v.src ? `<div class="x-view-img${V.pinMode ? ' x-pinning' : ''}" data-pin-surface><img src="${esc(v.src)}" alt="${esc(v.title)}" class="x-view-pic">${V.pins.map((p) => `<button type="button" class="x-pinmark" data-pin-edit="${p.n}" data-x="${p.place.x}" data-y="${p.place.y}" aria-label="Comment ${p.n}">${p.n}</button>`).join('')}</div>` : '<span class="skeleton x-view-wait" aria-busy="true" aria-label="Loading"></span>';
    else if (v.mime) body = v.src ? `<div class="x-view-img"><${v.kind} class="x-view-pic" src="${esc(v.src)}" controls playsinline aria-label="${esc(v.title)}"></${v.kind}></div>` : '<span class="skeleton x-view-wait" aria-busy="true" aria-label="Loading"></span>';
    else body = `<iframe class="x-view-frame" src="/app/frame" title="${esc(v.title)}" sandbox="allow-scripts" referrerpolicy="no-referrer" data-frame></iframe>`;
    const pins = V.pins.length ? `<ol class="x-pins">${V.pins.map((p) => `<li class="card-row"><span class="x-pinmark static" aria-hidden="true">${p.n}</span><span class="grow">${V.pinEdit === p.n ? `<textarea class="input x-comment" data-pin-text="${p.n}" rows="2" maxlength="2000" aria-label="Comment ${p.n}" placeholder="What should change here?">${esc(p.text)}</textarea>` : esc(p.text || '(no words yet)')}</span>${V.pinEdit === p.n ? `<button type="button" class="btn outline sm" data-pin-save="${p.n}">Done</button>` : `<button type="button" class="btn ghost sm" data-pin-edit="${p.n}">Change</button>`}<button type="button" class="btn ghost icon" data-pin-del="${p.n}" aria-label="Delete comment ${p.n}">${ic('x', 16)}</button></li>`).join('')}</ol>` : '';
    const n = V.pins.filter((p) => String(p.text || '').trim()).length;
    const foot = canComment(v) && !v.failed ? `<div class="x-view-foot">${pins}<div class="actions"><button type="button" class="btn ${V.pinMode ? 'primary' : 'outline'}" data-pin-mode aria-pressed="${V.pinMode}">${ic('comment', 16)}${V.pinMode ? 'Click where it should change' : 'Add a comment'}</button><span class="grow"></span>${n ? `<button type="button" class="btn primary" data-feedback="changes">Send comments (${n})</button>` : `<button type="button" class="btn outline" data-feedback="approve"${(v.kind === 'image' && !v.src) ? ' disabled' : ''}>${ic('check', 16)}Looks good</button>`}</div></div>` : '';
    return `<header class="b-thread-h"><button type="button" class="btn ghost icon b-back" data-view-close aria-label="Close">${ic('chevron-right', 18)}</button>
      <div class="grow"><h1 class="truncate">${esc(v.title)}</h1><span class="meta truncate">${esc(v.kind === 'image' ? 'Picture' : v.kind === 'video' ? 'Video' : v.kind === 'audio' ? 'Sound' : v.kind === 'pub' ? 'Published page' : 'Page')}${canComment(v) ? ' · comments go to the ticket' : ''}</span></div>${v.url ? `<a class="btn ghost sm" href="${esc(v.url)}" target="_blank" rel="noopener noreferrer">${ic('external', 14)}<span class="x-send-word">New tab</span></a>` : ''}</header>
      <div class="b-scroll x-view"><div class="x-view-box">${body}</div></div>${foot ? `<div class="b-compose">${foot}</div>` : ''}`;
  }
  // Drawn again without the frame: the page inside stays where it is, only the header and the comments change.
  function viewRefresh() {
    const tmp = document.createElement('div'); tmp.innerHTML = viewPane();
    const pane = $('#b-thread');
    const h = tmp.querySelector('.b-thread-h'), c = tmp.querySelector('.b-compose');
    pane.querySelector('.b-thread-h').replaceWith(h);
    const old = pane.querySelector('.b-compose');
    if (old && c) old.replaceWith(c); else if (old) old.remove(); else if (c) pane.appendChild(c);
  }
  // The settings once at the start: the read-aloud choice decides which texts get the button.
  function settingsOnce() { if (DEV && DEV.web && D.loaded && !V.settingsAsked) { V.settingsAsked = true; loadSettings(); } }

  // The frame (/app/frame): its own sandbox and rules; it gets the page (or the published file's address and key)
  // by message, draws it without its scripts, and says where a click landed while comments are on.
  function frameSend() {
    const f = $('#b-thread [data-frame]'), v = V.view;
    if (!f || !v || !f.contentWindow || !f.dataset.ready) return;
    const msg = v.kind === 'pub' ? { kind: 'pub', blob: v.pub.blob, key: v.pub.key } : v.html != null ? { kind: 'html', html: v.html } : null;
    if (msg) f.contentWindow.postMessage(msg, '*');
    f.contentWindow.postMessage({ kind: 'mode', on: V.pinMode }, '*');
    f.contentWindow.postMessage({ kind: 'pins', pins: V.pins.map((p) => ({ n: p.n, x: p.place.x, y: p.place.y })) }, '*');
  }
  window.addEventListener('message', (e) => {
    const f = $('#b-thread [data-frame]');
    if (!f || e.source !== f.contentWindow || !e.data || typeof e.data !== 'object') return;
    const d = e.data;
    if (d.kind === 'ready') { f.dataset.ready = '1'; return frameSend(); }
    if (d.kind === 'failed' && V.view) { V.view.failed = true; return render(); }
    if (d.kind === 'place' && V.pinMode && V.pins.length < 50) {
      const a = R.htmlAnchor(typeof d.selector === 'string' ? d.selector : '', typeof d.quote === 'string' ? d.quote : '', d.offset, d.width);
      if (!a || !isFinite(d.x) || !isFinite(d.y)) return;
      addPin(a, { x: Math.min(1e6, Math.max(0, Math.round(d.x))), y: Math.min(1e6, Math.max(0, Math.round(d.y))) });
    }
  });
  function addPin(anchor, place) {
    const n = V.pins.length + 1;
    V.pins.push({ n, anchor, place, text: '' }); V.pinEdit = n; V.pinMode = false;
    render();
    const t = $(`[data-pin-text="${n}"]`); if (t) t.focus();
  }
  function placePinOnImage(e) {
    const img = $('#b-thread .x-view-pic');
    if (!img || !V.pinMode) return false;
    const r = img.getBoundingClientRect();
    const fx = (e.clientX - r.left) / r.width, fy = (e.clientY - r.top) / r.height;
    if (fx < 0 || fx > 1 || fy < 0 || fy > 1 || V.pins.length >= 50) return false;
    addPin(R.imageAnchor(fx, fy), { x: fx, y: fy });
    return true;
  }
  function pinsPlace() {
    // Inline styles are blocked by the page's rules: the marks on a picture are placed through the DOM.
    for (const el of $$('#b-thread .x-view-img .x-pinmark')) { el.style.left = (Number(el.dataset.x) * 100) + '%'; el.style.top = (Number(el.dataset.y) * 100) + '%'; }
    frameSend();
  }
  function pinTextSave(n) {
    const box = $(`[data-pin-text="${n}"]`), p = V.pins.find((x) => x.n === n);
    if (p && box) p.text = box.value.trim();
    if (p && !p.text) { V.pins = V.pins.filter((x) => x !== p); V.pins.forEach((x, i) => { x.n = i + 1; }); }
    V.pinEdit = null;
  }
  async function sendFeedback(kind) {
    const v = V.view, t = v && tById(v.ticket);
    if (!t || V.sending) return;
    if (V.pinEdit) pinTextSave(V.pinEdit);
    const fb = R.feedbackOf(v.artifact, v.rev, kind === 'approve' ? [] : V.pins);
    if (!fb) return;
    V.sending = true;
    try {
      const how = await sendText(t.ws, { text: R.feedbackText(v.title, fb), ticket: t.ticket, feedback: fb }, []).then(outcome);
      V.sending = false;
      if (how === 'refused') return; // said already; the comments stay on the page
      toast(how === 'queued' ? QUEUED_WORDS : fb.verdict === 'approve' ? 'Sent: looks good.' : 'Your comments went to the ticket.');
      if (V.view === v) { V.pins = []; V.pinEdit = null; closeView(); } // the person may be in another chat by now
      await refresh();
    } catch (x) { sendError(x); }
  }
  function closeView() {
    if (V.view && V.view.src) URL.revokeObjectURL(V.view.src);
    const back = V.backTo || {};
    V.view = null; V.pins = []; V.pinMode = false; V.pinEdit = null;
    if (back.kind && back.kind !== 'view') go(back.kind, back.id); else { V.kind = null; render(); }
  }
  // A ticket's result as something the viewer opens, or null (links, pull requests and other files open as before).
  function viewOf(a, t) {
    const base = { title: a.title || a.name || 'Result', artifact: a.id || null, rev: a.rev || null, ticket: t ? t.id : null };
    if (a.kind === 'image' && a.blob_id) return { ...base, kind: 'image', blob: a.blob_id };
    if (a.kind === 'file' && a.blob_id && /\.html?$/i.test(a.name || '')) return { ...base, kind: 'html', blob: a.blob_id };
    const media = a.kind === 'file' && a.blob_id ? R.mediaOf(a.name) : null;
    if (media) return { ...base, artifact: null, kind: media[0], mime: media[1], blob: a.blob_id }; // played, no comment pins
    const pub = (a.kind === 'html' || a.kind === 'file' || a.kind === 'link') && a.url ? R.publishLink(a.url) : null;
    if (pub) return { ...base, kind: 'pub', pub, url: a.url };
    return null;
  }

  // ---- the files of a ticket (ORCH-5924, ORCH-5925): opening a ticket asks its computer for the whole page, a click on
  // the name of a file that is still there asks for that one file; the page that answers brings it (relay-api.md Load on open)
  const pageOf = (t) => { const f = (F.tview.get(t.id) || {}).full; return f && f.view.files_total !== undefined ? f : null; };
  function withFiles(t) {
    const v = t.view || {}, p = pageOf(t);
    return p ? { ...v, attachments: p.view.attachments || [], away: p.view.away || [], files_total: p.view.files_total } : v;
  }
  const PAGE_ASKED = new Map(), FILE_ASKED = new Map(); // ticket -> when; ticket + row -> 'wait' or why not
  const rowKey = (t, f) => t.id + '|' + f.name + '|' + (f.at || '');
  async function askPage(t, file) {
    const req = { to: t.ws, client_id: cid(), ticket: t.ticket, load: true };
    if (file) req.load_file = { name: file.name, ...(file.at ? { at: file.at } : {}) };
    await api('POST', '/v1/phone/send', DKEY ? await signedText(req, []) : req);
  }
  function loadPage(t) {
    if (!t || Date.now() - (PAGE_ASKED.get(t.id) || 0) < 60000) return;
    PAGE_ASKED.set(t.id, Date.now());
    askPage(t).catch((x) => { PAGE_ASKED.delete(t.id); if (x instanceof Cut) cut(); }); // what is here stays
  }
  function awayHtml(v, t) {
    const rows = Array.isArray(v.away) ? v.away : [], rest = (v.files_total || 0) - (v.attachments || []).filter((a) => a.blob_id).length - rows.length;
    if (!rows.length) return '';
    const row = (f, i) => {
      const s = FILE_ASKED.get(rowKey(t, f)), huge = f.size > 25 * 1024 * 1024, never = f.why === 'secret' || f.why === 'unreadable' || huge;
      const words = s === 'wait' ? 'Fetching it from the computer…' : R.FILE_WHY[s || (huge ? 'size' : never ? f.why : '')] || 'On the computer · tap to open';
      return `<button type="button" class="file-chip msg-file" data-fetch="${i}" data-fetch-ticket="${esc(t.id)}"${never || s === 'wait' ? ' disabled' : ''}${s === 'wait' ? ' aria-busy="true"' : ''}><span class="file-type">${esc((String(f.name).split('.').pop() || 'file').slice(0, 4).toUpperCase())}</span><span class="x-file-words"><strong class="truncate">${esc(f.name)}</strong><span class="meta">${esc(words)}</span></span></button>`;
    };
    return `<section class="x-sec" aria-labelledby="aw-h"><h2 id="aw-h" class="x-h2">On the computer</h2><div class="msg-files">${rows.map(row).join('')}</div>${rest > 0 ? `<p class="meta">${rest} older ${rest === 1 ? 'file is' : 'files are'} only on the computer.</p>` : ''}</section>`;
  }
  async function fetchFile(t, f) {
    const k = rowKey(t, f), gen = V.gen;
    if (FILE_ASKED.get(k) === 'wait') return;
    // the page as it stands: from the feed (by revision), or from the list of an older workspace (by its newest update)
    const look = () => { const n = tById(t.id) || t, p = pageOf(n); return { view: withFiles(n), mark: p ? 'r' + p.rev : 'a' + n.at, full: !!p || (n.view || {}).files_total !== undefined }; };
    const was = look(), had = (was.view.attachments || []).map((a) => a.id);
    const say = (s) => { if (s) FILE_ASKED.set(k, s); else FILE_ASKED.delete(k); render(); };
    say('wait');
    try {
      await askPage(t, f);
      for (const end = Date.now() + 90000, seen = { at: 0 }; Date.now() < end;) {
        await new Promise((r) => setTimeout(r, 250));
        if (F.conn !== 'live' && !F.filling) await feedCatchUp();
        const p = look();
        if (p.mark === was.mark || !p.full) continue;
        const got = R.askedFile(p.view, f, had);
        if (got && got.why) return say(got.why);
        if (got) {
          say('');
          if (V.gen !== gen) return; // the person went on: the file waits on the ticket
          const v = viewOf(got.file, t); if (v) openView(v); else { toast(got.file.name + ' is here. Tap it to open it.'); }
          return;
        }
        seen.at = seen.at || Date.now();
        if (Date.now() - seen.at > 8000) return say(R.askedLast(p.view, f));
      }
      say('silent');
    } catch (x) { say(x && x.status === 422 ? 'relay' : 'silent'); if (x instanceof Cut) cut(); }
  }

  // ---- location: asked only after a click, sent once ----
  const geoOk = () => !!(navigator.geolocation && window.isSecureContext);
  const geoButton = () => (geoOk() ? `<button type="button" class="btn ghost icon" data-locate aria-label="Share my location"${V.locating ? ' aria-busy="true" disabled' : ''}>${ic('target', 18)}</button>` : '');
  function locate() {
    if (V.locating) return;
    const t = V.kind === 'ticket' ? tById(V.id) : null, g = V.kind === 'group' ? groupByKey(V.id) : null;
    const to = g ? g.host : t ? t.ws : V.id;
    if (!to) return;
    V.locating = true; render();
    navigator.geolocation.getCurrentPosition(async (p) => {
      V.locating = false;
      const loc = R.locationOf(p.coords.latitude, p.coords.longitude);
      if (!loc) { render(); return toast('The location could not be read. Try again.', true); }
      try {
        const fields = { location: loc, ...(g ? { ticket: g.ticket, reply_to: R.groupReplyTo(g) } : t ? { ticket: t.ticket } : { general: true }) }; // General chat, like a text there (ORCH-6216)
        const how = await sendText(to, fields, []).then(outcome);
        if (how !== 'refused') toast(how === 'queued' ? QUEUED_WORDS : 'Your location was sent once. It is not followed.');
        await refresh();
      } catch (x) { sendError(x); }
      render();
    }, (err) => {
      V.locating = false; render();
      toast(err && err.code === 1 ? 'This browser may not share the location. Allow it in the browser to send it.' : 'The location could not be read. Try again.', true);
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  }
  const locationChip = (loc) => { const href = R.mapLink(loc); return href ? `<a class="file-chip x-loc" href="${esc(href)}" target="_blank" rel="noopener noreferrer"><span class="file-type">${ic('target', 14)}</span><span><strong>Location</strong><br><span class="meta">${esc(loc.label || 'Open the map')}</span></span></a>` : ''; };

  // ---- clicks of this step (main.js asks first) ----
  function moreClick(e, el, d) {
    if (d.speak) { speak(d.speak, d.speakTitle, d.speakWho); return true; }
    if (d.player) { if (d.player === 'stop') speakStop(); else if (S.audio) { if (S.audio.paused) S.audio.play().catch(() => {}); else S.audio.pause(); } return true; }
    if (d.openGroup) { go('group', d.openGroup); return true; }
    if (d.teamOpen) { V.teamFor = d.teamOpen; teamDialog(); return true; }
    if (d.placeHide) { placeHide(d.placeHide, true); return true; }
    if (d.placeShow) { placeHide(d.placeShow, false); return true; }
    if (d.readAll) { readAll(d.readAll); return true; }
    if (d.markRead) { const i = d.markRead.indexOf('/'); readAll(d.markRead.slice(0, i), d.markRead.slice(i + 1) || null); return true; }
    if (d.ticketShow) { ticketFilterSet({ ...hereLoad().filter, show: d.ticketShow }, `[data-ticket-show="${d.ticketShow}"]`); return true; }
    if (d.ticketWs !== undefined) { const f = hereLoad().filter, id = d.ticketWs; ticketFilterSet({ ...f, ws: !id ? [] : f.ws.includes(id) ? f.ws.filter((x) => x !== id) : f.ws.concat(id) }, `[data-ticket-ws="${CSS.escape(id)}"]`); return true; }
    if (d.ticketShowAll !== undefined) { ticketFilterSet(filterOf(), '[data-ticket-show="all"]'); return true; }
    if (d.hideHere) { hideHere(d.hideHere); return true; }
    if (d.showHere) { showHere(d.showHere); return true; }
    if (d.toastUndo !== undefined) { const undo = toast.undo; toast.undo = null; $('.toasts').innerHTML = ''; if (undo) undo(); return true; }
    if (d.teamAdd) { teamAdd(d.teamAdd); return true; }
    if (d.mention) { mentionPick(d.mention); return true; }
    if (d.viewPub) { const pub = R.publishLink(d.viewPub); if (pub) openView({ title: d.title || 'Page', kind: 'pub', pub, url: d.viewPub }); return true; }
    if (d.view) { const t = tById(d.viewTicket), a = t && (withFiles(t).attachments || [])[Number(d.view)]; const v = a && viewOf(a, t); if (v) openView(v); return true; }
    if (d.fetch) { const t = tById(d.fetchTicket), f = t && (withFiles(t).away || [])[Number(d.fetch)]; if (f) fetchFile(t, f); return true; }
    if (d.viewClose !== undefined) { closeView(); return true; }
    if (d.pinMode !== undefined) { if (V.pinEdit) pinTextSave(V.pinEdit); V.pinMode = !V.pinMode; render(); return true; }
    if (d.pinEdit) {
      // saving the open comment can take it away (no words) and number the rest anew: the pressed one is found again
      const p = V.pins.find((x) => x.n === Number(d.pinEdit));
      if (V.pinEdit) pinTextSave(V.pinEdit);
      V.pinEdit = p && V.pins.includes(p) ? p.n : null; render();
      const t = V.pinEdit ? $(`[data-pin-text="${V.pinEdit}"]`) : null; if (t) t.focus(); return true;
    }
    if (d.pinSave) { pinTextSave(Number(d.pinSave)); render(); return true; }
    if (d.pinDel) { V.pins = V.pins.filter((p) => p.n !== Number(d.pinDel)); V.pins.forEach((p, i) => { p.n = i + 1; }); V.pinEdit = null; render(); return true; }
    if (d.feedback) { sendFeedback(d.feedback); return true; }
    if (d.locate !== undefined) { locate(); return true; }
    return false;
  }
  // a click on the picture while comments are on places a pin
  document.addEventListener('click', (e) => { if (V.kind === 'view' && V.pinMode && e.target.closest('.x-view-pic')) placePinOnImage(e); });
  document.addEventListener('toggle', (e) => { if (e.target.matches && e.target.matches('[data-groups-done]')) V.groupsOpen = e.target.open; }, true);
  document.addEventListener('input', (e) => { if (e.target.matches('#b-thread [data-composer] [name=text]')) mentionList(); if (e.target.matches('[data-pin-text]')) { const p = V.pins.find((x) => x.n === Number(e.target.dataset.pinText)); if (p) p.text = e.target.value; } });
  document.addEventListener('keydown', (e) => {
    if (e.target.matches('#b-thread [data-composer] [name=text]')) mentionKey(e);
    if (e.key === 'Escape' && V.kind === 'view' && !e.target.closest('dialog')) { if (V.pinMode) { V.pinMode = false; render(); } }
  });
  document.addEventListener('change', (e) => {
    const t = e.target;
    if (!t.matches('[data-group-mute]') || t.value === 'keep') return;
    const g = groupByKey(t.dataset.groupMute); if (!g) return;
    const until = muteUntil(t.value);
    api('PATCH', '/v1/phone/groups/' + encodeURIComponent(g.host) + '/' + encodeURIComponent(g.id), { muted_until: until })
      .then(() => { toast(until ? 'This group is muted.' : 'This group rings again.'); return loadSettings(); })
      .catch((x) => { if (x instanceof Cut) return cut(); toast(x.message, true); render(); });
  });
