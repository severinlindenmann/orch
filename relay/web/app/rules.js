/* The web app's rules (ORCH-4141): what the screens decide from data, with no page and no network, so the same cases
   run under node (contracts/vectors/web-app-rules-v1.json, rules.test.js) and, later, in the phone app's Swift tests. Plain
   functions on plain values; the page reads them as window.OrchWebRules. */
(function (root) {
  'use strict';

  // A ticket's place in the Tickets list. open = questions or cards that wait for this person on it.
  //   needs   a question or card waits for the person
  //   review  the ticket waits for the person's look (status review)
  //   done    done or dropped
  //   working everything else
  function ticketStatus(view, open) {
    if (open > 0) return 'needs';
    const s = view && view.status;
    if (s === 'review') return 'review';
    if (s === 'done' || s === 'dropped') return 'done';
    // ORCH-6737, as the phone app: started, and no helper works on it now (stopped, or none came after an answer)
    if (view && view.started === true && (s === 'ready' || s === 'open' || (s === 'active' && view.running === false))) return 'paused';
    return 'working';
  }

  // The Tickets tab: three groups in this order; a group with nothing in it is left out. Inside a group the newest first.
  const GROUPS = [['needs', 'Needs you'], ['working', 'Working'], ['paused', 'Paused'], ['done', 'Done']];
  function ticketGroups(tickets) {
    const by = { needs: [], working: [], paused: [], done: [] };
    // read = its open questions were marked as read here (ORCH-6352): it no longer stands under Needs you
    for (const t of tickets) by[t.read ? 'working' : t.status === 'review' ? 'needs' : t.status].push(t);
    const at = (t) => Date.parse(t.at || 0) || 0;
    return GROUPS.map(([k, title]) => ({ key: k, title, items: by[k].slice().sort((a, b) => at(b) - at(a)) })).filter((g) => g.items.length);
  }

  // The filter of the Tickets list (ORCH-6353), the same as on the phone (TicketFilter.swift). f = {show: all | active |
  // needs, ws: [workspace ids, none = every one]}; shown = the workspaces that are on the lists. A picked one that is hidden
  // or gone filters nothing. open = its entries on Needs you, without those
  // marked as read; a ticket in review stands under Needs you in the list too.
  const TICKET_SHOW = [['all', 'All'], ['active', 'Active'], ['needs', 'Needs you']];
  function ticketPicked(f, shown) { return ((f && f.ws) || []).filter((id) => shown.includes(id)); }
  function ticketFilter(tickets, f, shown) {
    const only = ticketPicked(f, shown), show = f && f.show;
    return tickets.filter((t) => shown.includes(t.ws) && (!only.length || only.includes(t.ws))
      && (show === 'active' ? t.status !== 'done' : show === 'needs' ? t.open > 0 || (t.status === 'review' && !t.read) : true));
  }
  // "Active · Pilatus and Home"; names = the picked workspaces' names
  function namesLine(l) { return l.length < 2 ? l.join('') : l.length < 4 ? l.slice(0, -1).join(', ') + ' and ' + l[l.length - 1] : `${l[0]}, ${l[1]} and ${l.length - 2} more`; }
  function filterHides(f, names, count) {
    const show = f && f.show !== 'all' ? (TICKET_SHOW.find(([k]) => k === f.show) || [])[1] : '';
    return `The filter ${[show, namesLine(names)].filter(Boolean).join(' · ')} hides ${count === 1 ? '1 ticket' : count + ' tickets'}.`;
  }

  // What is kept of an entry marked as read: its words, so a changed question comes back (FNV-1a, 32 bit).
  function stampOf(words) {
    let h = 0x811c9dc5;
    for (const c of new TextEncoder().encode(JSON.stringify(words))) h = Math.imul(h ^ c, 0x01000193) >>> 0;
    return h.toString(16);
  }

  // The first step still open, as on the phone (TicketStepWords.swift, ORCH-6362): "step 2 of 4: Read the export file".
  // Declined steps ("Won't do") do not count. '' = no steps, all done, or the page does not carry every step.
  function stepWords(v) {
    const all = v && Array.isArray(v.checklist) ? v.checklist : [];
    if (!all.length || (typeof v.total === 'number' && v.total !== all.length)) return '';
    const steps = all.filter((s) => s.done || !s.wont_do), i = steps.findIndex((s) => !s.done);
    if (i < 0) return '';
    const name = String(steps[i].text || '').split(/\s+/).filter(Boolean).join(' ');
    return 'step ' + (i + 1) + ' of ' + steps.length + (name ? ': ' + name : '');
  }
  const NOT_REACHABLE = 'Computer not reachable';
  // Above the message box of a ticket; since = the time in words ('05:57', 'yesterday'), '' = never seen.
  const awayWords = (since) => 'Not reachable' + (since ? ' since ' + since : '') + '. It reads your text when it is back.';

  // The one line under a ticket's title in the list. away = the computer of its workspace is not reachable.
  function ticketFact(t, away) {
    if (t.status === 'needs') return t.review ? 'a draft to look at' : 'a question for you';
    if (t.status === 'review') return 'ready for your look';
    if (t.status === 'working' && away) return NOT_REACHABLE;
    const v = t.view || {}, step = t.status === 'working' ? stepWords(v) : '';
    if (step) return step;
    if (t.status === 'working' && typeof v.total === 'number' && v.total > 0) return 'step ' + Math.min(v.total, (v.done || 0) + 1) + ' of ' + v.total;
    if (t.status === 'done') return 'done';
    if (t.status === 'paused') return 'the helper stopped';
    return 'working';
  }

  // ---- Needs you as one walk (ORCH-6361), the same rules as on the phone (WalkRules.swift, TicketStepWords.swift) ----
  // Why an answer is suggested: "Suggested: TIMESTAMP. The old files carry a time of day." No reason, no line.
  function suggestion(option, because) {
    const why = typeof because === 'string' ? because.split(/\s+/).filter(Boolean).join(' ') : '';
    if (!option || !why) return null;
    return { lead: 'Suggested: ' + option + (/[.!?]$/.test(option) ? '' : '.'), reason: [...why].length > 200 ? [...why].slice(0, 199).join('') + '…' : why };
  }
  // The one file of a result: only a whole list says so, made after the result was asked about.
  function oneFile(view, listAt, asked) {
    const v = view || {}, files = Array.isArray(v.attachments) ? v.attachments : [];
    return files.length === 1 && v.files_total === 1 && !(v.away || []).length && Date.parse(listAt) >= Date.parse(asked) ? files[0] : null;
  }
  // After an answer in the chat `here` ("<workspace>/<ticket>"): the next entry of Needs you and how many are left. null =
  // none, or that chat still asks something itself: it comes first.
  function nextNeed(items, here) {
    if (!items.length || items.some((it) => it.place === here)) return null;
    return { next: items[0], left: items.length, words: items.length === 1 ? '1 more needs you' : items.length + ' more need you' };
  }
  // An empty Needs you: what is worked on now and what was finished today, three of each at most. since = the start of today.
  function idleLists(tickets, away, since) {
    const at = (t) => Date.parse(t.at || 0) || 0, list = tickets.slice().sort((a, b) => at(b) - at(a));
    const line = (t) => (away.includes(t.ws) ? NOT_REACHABLE : ['Working', stepWords(t.view)].filter(Boolean).join(' · '));
    return {
      working: list.filter((t) => (t.view || {}).status === 'active' && t.status === 'working').slice(0, 3).map((t) => ({ id: t.id, line: line(t) })),
      finished: list.filter((t) => (t.view || {}).status === 'done' && at(t) >= since).slice(0, 3).map((t) => ({ id: t.id, line: 'Done' })),
    };
  }

  // The words on a ticket's status badge (one word set for list and page).
  const STATUS_WORD = { needs: 'Needs you', review: 'Review', working: 'Working', paused: 'Paused', done: 'Done', accepted: 'Accepted' };

  // The install row: 'button' = an Install button (the browser offered its install prompt: Chrome, Edge, Android),
  // 'share' = the one line for iPhone and iPad Safari (Share, then Add to Home Screen), 'none' = nothing (already
  // installed, dismissed, or a browser that cannot install).
  function installMode(env) {
    if (!env || env.standalone || env.dismissed) return 'none';
    if (env.prompt) return 'button';
    const ua = String(env.ua || '');
    const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && env.touch === true);
    const safari = /Safari\//.test(ua) && !/CriOS|FxiOS|EdgiOS|OPiOS|GSA\//.test(ua);
    return ios && safari ? 'share' : 'none';
  }

  // The phone's bottom bar: which tab is lit for the screen that is open.
  function tabOf(screen) {
    if (screen === 'ticket') return 'tickets';
    if (screen === 'settings') return 'settings';
    if (screen === 'needs') return 'needs';
    if (screen === 'start') return 'start';
    if (screen === 'tickets') return 'tickets';
    return 'chats';
  }

  // A ticket page after one more update (ORCH-5602): a light one (ticket_view.light) changes only these fields of the
  // last full page (message-standard.md §6.6), so the tasks and files stay; a full one replaces it.
  const LIGHT_FIELDS = ['title', 'status', 'started', 'running', 'summary', 'agent', 'updated_at'];
  function ticketView(old, view) {
    if (!view) return old || null;
    if (!old || view.light !== true) return view;
    const out = { ...old };
    for (const k of LIGHT_FIELDS) if (k in view) out[k] = view[k];
    if (view.run) out.run = view.run; else delete out.run; // no run named = no helper to stop (ORCH-5928)
    return out;
  }

  // The Stop of a working helper on a ticket (ORCH-5928, message-standard.md §5.7), the same on the phone (StopRules).
  // run: the run the ticket page names; cmd: the newest Stop of this ticket {run, state, age}; o: {online: the
  // workspace answers now, later: the person wrote after it, closed: the ticket is done, ran: the last run the ticket named}. What stands there:
  // working (Stop) · stopping · waiting (the computer is off) · again (it did not work: Stop again) · stopped
  // (Continue) · null (nothing).
  function stopView(run, cmd, o) {
    if (cmd && (run ? cmd.run === run.id : !o.ran || cmd.run === o.ran)) {
      if (cmd.state === 'finished') return run || (!o.later && !o.closed) ? 'stopped' : null;
      if (['refused', 'failed', 'expired', 'taken_back'].includes(cmd.state)) return run ? 'again' : null;
      if (!o.online) return 'waiting';
      // a workspace that is there answers in seconds; without an answer the button comes back
      if (cmd.age > 120 && cmd.state !== 'started') return run ? 'again' : null;
      return 'stopping';
    }
    return run ? 'working' : null;
  }

  // The files of a ticket page (ORCH-5924). Only the page that answers an opened ticket names all of them (`files_total`);
  // the next page of a result or a chat line keeps them, as on the phone (Models.swift keepingLoadedFiles).
  function keepFiles(old, view) {
    if (!old || !view || view.light === true || old.files_total === undefined || view.files_total !== undefined) return view;
    const own = Array.isArray(view.attachments) ? view.attachments : [], ids = new Set(own.map((a) => a.id));
    const more = (Array.isArray(old.attachments) ? old.attachments : []).filter((a) => a.id && !ids.has(a.id));
    return { ...view, attachments: own.concat(more).slice(0, 50), away: old.away, files_total: old.files_total };
  }
  // The answer to a tap on the name of a file on the computer: {file} it came, {why} it may not come, null = not
  // answered yet (this page may be the answer to an earlier ask). `had` = the ids that were on the page at the tap.
  function askedFile(view, row, had) {
    const v = view || {}, same = (x) => x.name === row.name && (!row.at || x.at === row.at);
    const came = (v.attachments || []).filter((a) => a.blob_id && a.name === row.name && !had.includes(a.id));
    if (came.length) return { file: came.find(same) || came[0] };
    const now = (v.away || []).find(same);
    return now && now.why !== row.why && ['secret', 'size', 'unreadable'].includes(now.why) ? { why: now.why } : null;
  }
  // Still no file some seconds after a newer page came: what the page itself says about it.
  function askedLast(view, row) {
    const now = ((view && view.away) || []).find((x) => x.name === row.name && (!row.at || x.at === row.at));
    return !now ? 'gone' : now.why === 'size' ? 'size' : 'old';
  }
  const FILE_WHY = {
    secret: 'It may hold a password or key, so it stays on the computer.', size: 'It is too big to send. Open it on the computer.',
    unreadable: 'This kind of file stays on the computer.', old: 'This computer needs a newer orch to send it.',
    gone: 'This file is no longer on the ticket.', silent: 'Computer not reachable. Try again.', relay: 'This relay needs an update to send single files.',
  };
  // What the browser plays itself: [kind, type] by the file's name.
  const MEDIA = { mp4: 'video/mp4', m4v: 'video/mp4', mov: 'video/quicktime', mp3: 'audio/mpeg', m4a: 'audio/mp4', aac: 'audio/aac', wav: 'audio/wav' };
  function mediaOf(name) { const ext = String(name || '').split('.').pop().toLowerCase(), type = Object.hasOwn(MEDIA, ext) && MEDIA[ext]; return type ? [type.split('/')[0], type] : null; }

  // One name for the click that puts something live, as on the Review page (review.js liveWord, ORCH-4896). Only the
  // word that shows: the answer that is sent keeps the card's own label.
  const liveWord = (w, link) => (/^merge$/i.test(w) || (link && /^(looks good|publish)$/i.test(w)) ? 'Put it live' : w);

  // A review card's buttons (review_card kinds, message.schema.json): the yes word the workspace gave, "Ask for
  // changes" (with a comment) and, on a run card, its own fixed no word. A plain review question (Is this done?)
  // has Looks good and Ask for changes.
  function reviewButtons(card) {
    const c = card || {};
    const out = [{ verdict: 'ok', label: liveWord(c.ok_label || 'Looks good', c.kind === 'link'), primary: true }];
    if (c.kind === 'run') out.push({ verdict: 'no', label: c.no_label || 'Not now' });
    out.push({ verdict: 'talk', label: 'Ask for changes', note: true });
    return out;
  }

  // "Last seen 14:02" or "Online": a workspace counts as online while it was seen in the last 5 minutes.
  const FRESH_MS = 5 * 60 * 1000;
  function presence(lastSeen, now) {
    const t = Date.parse(lastSeen || '');
    if (!t) return { online: false, word: 'Not seen yet' };
    if (now - t <= FRESH_MS) return { online: true, word: 'Online' };
    return { online: false, word: 'Last seen', at: lastSeen };
  }

  // The letters on a workspace's badge: the first letters of the first two words ("orch development" -> "OD").
  function initials(name) {
    const w = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!w.length) return '?';
    const first = (x) => [...x][0]; // a whole character: an emoji is two code units
    return (w.length === 1 ? first(w[0]) : first(w[0]) + first(w[1])).toUpperCase();
  }

  // ---- step 4 (ORCH-4143): groups, team chat, the Start tab, comment pins, location, read aloud ----

  // What an answer to a result ("Is this done?") says in the ticket chat (ORCH-6358): null = accepted, a text = the
  // changes asked for, undefined = nothing to show (another question, or no words: they go to the chat by themselves).
  function reviewSaid(qb, body) {
    if (!qb || qb.review !== true) return undefined;
    const v = body.verdict, word = String(body.answer || '').trim();
    if (v ? v.verdict === 'ok' : word.toLowerCase() === 'accept') return null;
    const text = v ? (((v.note || {}).words || {}).text || '').trim() : word.toLowerCase() === 'changes' ? '' : word;
    return text || undefined;
  }

  // The word at the top of a ticket after an Accept here (ORCH-6383, the phone's isAcceptedSince): the page that says Review is
  // from before it, so the top says Accepted until the workspace sends the next one. accepts = the times of the Accepts.
  function topWord(word, pageAt, accepts) {
    return word === 'review' && accepts.some((at) => Date.parse(at) >= Date.parse(pageAt)) ? 'accepted' : word;
  }

  // A group's receive rules, the parts a browser can check (the phone app's GroupStore.accept): the sender is a
  // workspace on this list and the group's host (G3), the group belongs to the sender's ticket (G1), seq in range
  // (G12), 1..8 different members with the host among them and a title of 1..120 characters (limit). null = kept.
  const SEQ_MAX = 2147483647;
  function groupDrop(m, workspaces) {
    const msg = (m && m.message) || {}, body = msg.body || {}, g = body.group;
    if (!g || typeof g !== 'object') return null;
    const inRange = (n) => n == null || (Number.isInteger(n) && n >= 1 && n <= SEQ_MAX);
    if (!inRange(g.seq) || !inRange(body.group_event && body.group_event.from_seq)) return 'G12';
    if (!/^ws_/.test(msg.from || '') || !(msg.from in workspaces) || msg.from !== g.host) return 'G3';
    if (!msg.ticket || g.id !== 'grp_' + msg.ticket) return 'G1';
    const list = Array.isArray(g.members) ? g.members : [];
    // a member is an object with its workspace id; anything else in the list (null, a bare id) drops the group
    if (list.some((x) => !x || typeof x !== 'object' || typeof x.ws !== 'string' || !x.ws)) return 'limit';
    const ids = list.map((x) => x.ws);
    const title = typeof g.title === 'string' ? [...g.title].length : 0;
    if (!ids.length || ids.length > 8 || new Set(ids).size !== ids.length || !ids.includes(g.host) || title < 1 || title > 120) return 'limit';
    return null;
  }

  // A name as shown: control and format characters out, spaces folded, at most 40 characters ("Workspace" if empty).
  function cleanName(s) {
    // eslint-disable-next-line no-control-regex
    const t = String(s == null ? '' : s).normalize('NFKC').replace(/[\u0000-\u001f\u007f-\u009f­؜ᅟᅠ឴឵᠎​-‏‪-‮⁠-⁯⠀ㅤ﻿ﾠ￰-￿]/g, '').split(/\s+/).filter(Boolean).join(' ');
    if (!t) return 'Workspace';
    const c = [...t];
    return c.length > 40 ? c.slice(0, 39).join('') + '…' : t;
  }

  // The host's group texts that came through the one feed (orch.msg/2, ORCH-6736), in the form groupsOf reads. The words
  // are the summary and what the sender left of the text; a cut summary stands whole in the details.
  function groupText(m) {
    const s = m.summary || '', d = m.details || '';
    return !d ? (s === '(no text)' ? '' : s) : s.endsWith('…') ? d : s + '\n' + d;
  }
  const groupBody = (m) => (m && m.kind === 'message' && m.body && m.body.group && typeof m.body.group === 'object' ? m.body : null);
  function groupItems(rows) {
    return (rows || []).filter(groupBody).map((m) => ({ message: { id: m.id, from: m.from, to: m.to, ticket: (m.ticket || {}).id, created_at: m.created_at, body: { ...m.body, text: groupText(m) } } }));
  }

  // The groups of a list of phone texts (newest or oldest first, any order): kept messages per group in seq order
  // (texts without seq by time, after the seq they follow), its newest copy's title and members, closed or not.
  // workspaces: {ws id: name} of this browser's list. own: this device's id, or the ids of all devices of its person
  // (their texts are "you"; any other device is someone else, chat-groups.md G4). origin: the id of the text a line is
  // the host's copy of; a second copy of the same text is left out (G7).
  function groupsOf(items, workspaces, own) {
    const by = new Map(), seen = new Set(), origins = new Set(), mine = new Set([].concat(own || []));
    for (const it of items || []) {
      const m = it && it.message, b = m && m.body, g = b && b.group;
      if (!g || seen.has(m.id) || groupDrop(it, workspaces)) continue;
      seen.add(m.id);
      const k = g.host + '/' + g.id, from = b.origin && b.origin.id ? k + '/' + b.origin.id : null;
      if (from && origins.has(from)) continue;
      if (from) origins.add(from);
      if (!by.has(k)) by.set(k, { key: k, host: g.host, id: g.id, ticket: m.ticket, msgs: [] });
      by.get(k).msgs.push(m);
    }
    const out = [];
    for (const x of by.values()) {
      x.msgs.sort((a, b) => {
        const sa = a.body.group.seq, sb = b.body.group.seq;
        if (sa != null && sb != null) return sa - sb || (a.id < b.id ? -1 : 1);
        return String(a.created_at || '').localeCompare(String(b.created_at || '')) || (a.id < b.id ? -1 : 1);
      });
      const newest = x.msgs.reduce((a, b) => ((b.body.group.seq || 0) >= (a.body.group.seq || 0) ? b : a));
      const g = newest.body.group, hostName = cleanName(workspaces[x.host] || 'Workspace');
      const names = {}, externals = [];
      for (const mb of g.members) {
        const known = mb.ws in workspaces, n = cleanName(known ? workspaces[mb.ws] : mb.name);
        names[mb.ws] = !known && mb.ws !== x.host ? n + ' · via ' + hostName : n;
        if (!known && mb.ws !== x.host) externals.push(mb.ws);
      }
      const closed = x.msgs.some((m) => m.body.group_event && m.body.group_event.kind === 'closed');
      const lines = x.msgs.map((m) => {
        const b = m.body, by = b.by;
        const sender = by === 'you' ? ((b.origin && (mine.has(b.origin.from) || b.origin.from === 'dashboard')) ? 'you' : 'other') : by && by !== x.host ? 'member:' + by : 'host:' + x.host;
        // the files the host shared with the group (chat-groups.md, shared_files): only those it names
        const ids = Array.isArray(b.shared_files) ? b.shared_files : [], atts = b.ticket_view && Array.isArray(b.ticket_view.attachments) ? b.ticket_view.attachments : [];
        const files = atts.filter((a) => a && a.blob_id && ids.includes(a.blob_id)).map((a) => ({ blob_id: a.blob_id, name: a.name || a.title, size: a.size, ...(a.mime ? { mime: a.mime } : {}) }));
        return { id: m.id, at: m.created_at, seq: b.group.seq == null ? null : b.group.seq, sender, text: b.text || '', ...(b.origin && b.origin.id ? { origin: b.origin.id } : {}), event: b.group_event || null, task: b.task || null, ...(files.length ? { files } : {}), quiet: !!(b.update && ['ack', 'working', 'note'].includes(b.update.kind)), to: m.to, from: m.from };
      });
      // a file that came with a person's text (echo_of names that text) stands in the bubble of its words; a text
      // that was only a file is one bubble, without the file's name as its words
      for (const m of x.msgs) {
        const of = m.body.echo_of, l = lines.find((n) => n.id === m.id);
        if (!of || !l || !l.files) continue;
        const words = lines.find((n) => n !== l && n.origin === of);
        if (!words) { l.origin = of; l.text = ''; continue; }
        words.files = [...(words.files || []), ...l.files];
        lines.splice(lines.indexOf(l), 1);
      }
      const lastText = [...lines].reverse().find((l) => !l.quiet && !l.event && l.text);
      const who = (l) => (l.sender === 'you' ? 'You' : l.sender === 'other' ? 'Someone else' : names[l.sender.split(':')[1]] || 'Workspace');
      out.push({ key: x.key, host: x.host, id: x.id, ticket: x.ticket, title: cleanName(g.title).slice(0, 120), members: g.members.map((mb) => ({ ws: mb.ws, name: names[mb.ws], added_by: mb.added_by || null, joined_at: mb.joined_at || null })), hostName, names, externals, closed, lines, last: lastText ? { at: lastText.at, text: who(lastText) + ': ' + String(lastText.text).split('\n')[0] } : null, at: lines.length ? lines[lines.length - 1].at : null });
    }
    return out.sort((a, b) => String(b.at || '').localeCompare(String(a.at || '')));
  }

  // The line a group event shows in the room (GroupRoomRules.eventText).
  function groupEventText(ev, hostName, name, ownAnswer) {
    const mode = ev.mode === 'always' ? 'always' : 'once';
    switch (ev.kind) {
      case 'created': return hostName + ' started this group';
      case 'member_added': return hostName + ' added ' + name + ' to this group';
      case 'member_left': return name + ' left this group';
      case 'approved': return ownAnswer ? 'You allowed ' + name + ' ' + mode : name + ' allowed ' + hostName + ' ' + mode;
      case 'denied': return ownAnswer ? 'You said no to ' + name : name + ' said no';
      case 'closed': return 'This group is done';
      default: return '';
    }
  }
  // A task's state as words (GroupRoomRules.taskLabel); the host's waiting state (waiting_ + the person's yes) reads
  // as waiting for a yes.
  function taskLabel(status, name) {
    if (/^waiting_/.test(String(status || ''))) return 'Waiting for a yes';
    return { queued: 'Queued', working: 'Working', done: 'Done', failed: 'Failed', denied: 'No' }[status] || 'Waiting for ' + name + ' to start';
  }
  // A reply in a group goes to the host's newest text to the person's devices (GroupStore.replyTarget).
  // ORCH-6737: a workspace that does not accept a text answers it with the reason. The ids of the texts answered so:
  // their bubble says "Not accepted", never "Sent" alone. `replies`: {from, text, reply_to} of one workspace.
  const NOT_ACCEPTED = 'The workspace did not accept it';
  function refusedIds(replies) {
    return new Set(replies.filter((r) => r.reply_to && String(r.text || '').startsWith(NOT_ACCEPTED)).map((r) => r.reply_to));
  }
  function groupReplyTo(group) {
    if (!group || group.closed) return null;
    for (let i = group.lines.length - 1; i >= 0; i--) { const l = group.lines[i]; if (l.from === group.host && (l.to === 'phones' || l.to === 'person')) return l.id; }
    return null;
  }

  // Team chat (TeamChatRules): who is in a ticket chat, the line above it, whom Add may offer, the Add text.
  function teamMembers(group, ws, wsName) {
    if (!group || group.closed) return [{ ws, name: wsName }];
    const host = group.members.find((m) => m.ws === ws) || { ws, name: wsName };
    return [host].concat(group.members.filter((m) => m.ws !== ws));
  }
  function stripText(names) {
    if (!names.length) return '';
    if (names.length === 1) return names[0];
    if (names.length <= 3) return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
    return names.slice(0, 2).join(', ') + ' and ' + (names.length - 2) + ' more';
  }
  // Only workspaces on this list that the relay admin lets talk with the host (its talks_with), not yet inside.
  function teamCandidates(workspaces, members, host) {
    const inside = new Set(members.map((m) => m.ws));
    const h = workspaces.find((w) => w.id === host), allowed = new Set((h && h.talks_with) || []);
    return workspaces.filter((w) => allowed.has(w.id) && !inside.has(w.id) && w.id !== host);
  }
  const addText = (name) => 'Add ' + name + ' to this chat';
  function addedLine(m, host, hostName) {
    if (m.ws === host) return "This ticket's workspace";
    const who = m.added_by === 'you' ? 'you' : m.added_by === host ? hostName : null;
    const d = m.joined_at && !isNaN(Date.parse(m.joined_at)) ? new Date(m.joined_at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' }) : null;
    if (who && d) return 'Added by ' + who + ' · ' + d;
    if (who) return 'Added by ' + who;
    if (d) return 'Added ' + d;
    return 'In this chat';
  }

  // The @ picker (MentionRules): the word being typed after @, the names that match, the text with a name put in,
  // and the picked workspaces still named as "@Name" when it is sent (at most 7).
  function mentionQuery(text) {
    const s = String(text || ''), at = s.lastIndexOf('@');
    if (at < 0 || (at > 0 && !/\s/.test(s[at - 1]))) return null;
    const q = s.slice(at + 1);
    return /\n/.test(q) || [...q].length > 30 || / $/.test(q) ? null : q;
  }
  function mentionMatches(all, q) {
    const l = String(q || '').toLowerCase();
    return all.filter((m) => !l || m.name.toLowerCase().startsWith(l) || m.name.toLowerCase().includes(' ' + l));
  }
  function mentionInsert(name, text) {
    const s = String(text || ''), at = s.lastIndexOf('@');
    return (at < 0 ? s : s.slice(0, at)) + '@' + name + ' ';
  }
  function mentionsKept(tagged, text, all) {
    const esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return tagged.filter((id) => {
      const m = all.find((x) => x.ws === id);
      return m && new RegExp('@' + esc(m.name) + '(?![\\p{L}\\p{N}_-])', 'u').test(text);
    }).slice(0, 7);
  }

  // The Start tab (StartRules): per workspace its dashboard (https, host and port only) and its pins (file or app,
  // http(s) without a user part, a one-line title). A published file with its key opens in the viewer here; anything
  // else in a new tab. Only workspaces with something to open are shown.
  function safeUrl(raw) {
    try { const u = new URL(String(raw)); return (u.protocol === 'https:' || u.protocol === 'http:') && u.host && !u.username && !u.password ? u : null; } catch (_) { return null; }
  }
  function dashboardUrl(raw) {
    const u = safeUrl(raw);
    return u && u.protocol === 'https:' && !u.search && !u.hash && (u.pathname === '/' || u.pathname === '') ? u.origin : null;
  }
  function publishLink(raw) {
    const u = safeUrl(raw);
    if (!u) return null;
    const parts = u.pathname.split('/').filter(Boolean);
    if (parts.length < 2 || parts[0] !== 'f' || !/^[A-Za-z0-9_-]{1,64}$/.test(parts[1]) || !u.hash.startsWith('#k=')) return null;
    const k = u.hash.slice(3);
    if (!/^[A-Za-z0-9_-]{43}$/.test(k)) return null;
    return { blob: u.origin + '/f/' + parts[1] + '/blob', key: k };
  }
  function startRows(workspaces) {
    return workspaces.map((w) => ({
      id: w.id, name: w.name, dashboard: dashboardUrl(w.dashboard_url),
      tiles: (Array.isArray(w.pins) ? w.pins : []).slice(0, 50).map((p, i) => {
        if (!p || (p.kind !== 'file' && p.kind !== 'app')) return null;
        const u = safeUrl(p.url), title = String(p.title || '').split(/[\r\n]+/).join(' ').trim();
        if (!u || !title) return null;
        return { id: w.id + '#' + i, title: [...title].slice(0, 80).join(''), kind: p.kind, url: u.href, open: publishLink(u.href) ? 'viewer' : 'tab' };
      }).filter(Boolean),
    })).filter((r) => r.dashboard || r.tiles.length);
  }

  // Your workspaces (ORCH-4249, the relay page /login): every workspace the person has a right on (GET /app/places),
  // in the relay's order. Each row: its state ('open' with a dashboard address and heard from lately, 'offline', or
  // 'noaddress'), how many things need the person there (`needs`: a number for the workspaces the web app shows,
  // else null = not known here), its pins as Start tiles, and a plain link to its dashboard on its own computer
  // while it is online and sent its port. `needsOf(id)` gives the count or null. `hidden`: the person hid it (ORCH-4525),
  // it stands under Hidden (N) and still counts in the summary line, so nothing that waits is lost.
  // Why there is nothing to open (ORCH-6781). `places`: every workspace the person has a right on, null when the relay did not say.
  const noWorkspace = (places) => (Array.isArray(places) && !places.length
    ? { title: 'No workspace yet', text: 'Your relay admin gives you the workspaces you may open.' }
    : { title: 'No workspace is open for the web app yet', text: 'Your relay admin turns it on for a workspace.' });
  function placeRows(places, needsOf) {
    const rows = (Array.isArray(places) ? places : []).slice(0, 200).filter((p) => p && typeof p.id === 'string' && typeof p.name === 'string').map((p) => {
      const dash = dashboardUrl(p.dashboard_url), online = p.online === true;
      const port = Number.isInteger(p.local_port) && p.local_port >= 1024 && p.local_port <= 65535 ? p.local_port : null;
      const n = needsOf ? needsOf(p.id) : null;
      return {
        id: p.id, name: [...p.name.split(/[\r\n]+/).join(' ').trim()].slice(0, 80).join(''), icon: p.icon || null, color: p.color || null,
        state: !dash ? 'noaddress' : online ? 'open' : 'offline', dashboard: dash, last_seen: p.last_seen || null,
        needs: Number.isInteger(n) && n >= 0 ? n : null, hidden: p.hidden === true,
        local: online && port ? 'http://127.0.0.1:' + port + '/' : null,
        tiles: startRows([{ id: p.id, name: p.name, dashboard_url: null, pins: p.pins }]).flatMap((r) => r.tiles),
      };
    });
    const busy = rows.filter((r) => r.needs > 0);
    const total = busy.reduce((a, r) => a + r.needs, 0);
    const summary = !total ? '' : total + (total === 1 ? ' thing needs' : ' things need') + ' you in ' + busy.length + (busy.length === 1 ? ' workspace.' : ' workspaces.');
    return { rows, summary };
  }

  // Comment pins (AnchorMaker): a spot on a picture as millionths from the top-left, clamped; a spot on a page as a
  // selector and/or quote with the scroll offset and the page's width. The feedback that is sent (message.schema.json
  // feedback): approve with no pins, or changes with at least one.
  const e6 = (v) => Math.round(Math.min(1, Math.max(0, Number(v) || 0)) * 1e6);
  function imageAnchor(fx, fy) { return { type: 'image', x_e6: e6(fx), y_e6: e6(fy) }; }
  function htmlAnchor(selector, quote, offset, width) {
    const s = selector ? String(selector).slice(0, 500) : '', q = quote ? [...String(quote).trim()].slice(0, 160).join('') : '';
    if (!s && !q) return null;
    const a = { type: 'html' };
    if (s) a.selector = s;
    if (q) a.quote = q;
    a.offset = Math.max(0, Math.round(Number(offset) || 0));
    a.viewport_w = Math.max(1, Math.round(Number(width) || 1));
    return a;
  }
  function feedbackOf(artifactId, rev, pins) {
    if (!/^a_[0-9a-f]{12}$/.test(artifactId || '') || !/^[A-Za-z0-9._:-]{1,128}$/.test(rev || '')) return null;
    const list = (pins || []).filter((p) => p && p.anchor && String(p.text || '').trim()).slice(0, 50).map((p, i) => ({ n: i + 1, anchor: p.anchor, text: [...String(p.text).trim()].slice(0, 2000).join('') }));
    return { artifact_id: artifactId, artifact_rev: rev, verdict: list.length ? 'changes' : 'approve', pins: list };
  }
  function feedbackText(title, fb) {
    if (fb.verdict === 'approve') return 'Looks good: ' + title;
    return 'Comments on ' + title + ':\n' + fb.pins.map((p) => p.n + '. ' + p.text).join('\n');
  }

  // A location sent once, after a click: whole millionths of a degree (msgsig.md, numbers with a fraction).
  function locationOf(lat, lon) {
    if (typeof lat !== 'number' || typeof lon !== 'number' || !isFinite(lat) || !isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
    return { lat_e6: Math.round(lat * 1e6), lon_e6: Math.round(lon * 1e6) };
  }
  // A map link for a location in the chat (OpenStreetMap, no key, opened in a new tab).
  function mapLink(loc) {
    const lat = loc.lat_e6 != null ? loc.lat_e6 / 1e6 : loc.lat, lon = loc.lon_e6 != null ? loc.lon_e6 / 1e6 : loc.lon;
    if (typeof lat !== 'number' || typeof lon !== 'number') return null;
    return 'https://www.openstreetmap.org/?mlat=' + lat.toFixed(6) + '&mlon=' + lon.toFixed(6) + '#map=16/' + lat.toFixed(6) + '/' + lon.toFixed(6);
  }

  // Read aloud: a helper's text can be played when the person's setting allows it (auto = the helper suggested it).
  function canSpeak(body, setting) {
    if (setting === 'never' || !body || !String(body.text || body.summary || '').trim()) return false;
    return setting === 'always' || !!body.speak;
  }

  // A text cut into plain pieces and links (ORCH-4941). Only https addresses become links; punctuation that ends the
  // sentence, or a bracket that was opened before the address, is not part of it.
  function linkParts(text) {
    const s = String(text == null ? '' : text), out = [];
    const re = /https:\/\/[^\s<>"'`]+/gi;
    const PAIR = { ')': '(', ']': '[', '}': '{' };
    let at = 0, m;
    while ((m = re.exec(s))) {
      if (m.index && /[\p{L}\p{N}+]/u.test(s[m.index - 1])) continue; // inside another word or scheme
      // Each bracket is counted once and the count goes down as the end is cut, so a long run of closing brackets
      // costs one pass, not one pass per bracket (ORCH-4998: 64 KiB of ")" kept the page busy for 18 s).
      const left = { '(': 0, ')': 0, '[': 0, ']': 0, '{': 0, '}': 0 };
      for (let i = 0; i < m[0].length; i++) if (m[0][i] in left) left[m[0][i]]++;
      let end = m[0].length;
      for (; end > 0; end--) {
        const c = m[0][end - 1], open = PAIR[c];
        if (open && left[c] > left[open]) left[c]--;
        else if (!/[.,;:!?*…»“”‘’]/.test(c)) break;
      }
      const url = m[0].slice(0, end);
      let ok = false;
      try { const u = new URL(url); ok = u.protocol === 'https:' && !!u.hostname && !u.username && !u.password; } catch (_) { /* not an address */ }
      if (!ok || m[0][end] === '…') continue; // cut or without its key (ORCH-5778): it opens nowhere, plain words
      if (m.index > at) out.push({ text: s.slice(at, m.index) });
      out.push({ text: url, href: url });
      at = m.index + url.length;
    }
    if (at < s.length) out.push({ text: s.slice(at) });
    return out;
  }

  // General chat (ORCH-6216): "Got it", "working" and where a text was put are marks on my own text, never lines of the chat.
  const isMark = (b) => !!b && !!((b.update && ['ack', 'working'].includes(b.update.kind)) || b.sorted);

  // The helper's words while it writes its answer (ORCH-7021). `words`: workspace -> {reply_to, text, until}. The relay
  // sends them again every 30 s, so words nobody renews go; an empty text is the end: the words stay a moment for the
  // answer itself to take their place.
  const WORDS_KEPT = 90000, WORDS_GAP = 3000;
  function wordsPut(words, d, now) {
    const old = words.get(d.workspace);
    if (d.text) words.set(d.workspace, { reply_to: d.reply_to, text: d.text, until: now + WORDS_KEPT });
    else if (old) old.until = Math.min(old.until, now + WORDS_GAP);
  }
  // What to show after the chat's `rows` ({id, reply_to, helper}, oldest first), or null: an answer to that text, or any
  // line of the helper after it, stands there already.
  function wordsNow(w, rows, now) {
    if (!w || now >= w.until) return null;
    const at = rows.findIndex((r) => r.id === w.reply_to);
    return rows.some((r, i) => r.helper && (r.reply_to === w.reply_to || (at >= 0 && i > at))) ? null : w.text;
  }

  const api = { wordsPut, wordsNow, WORDS_KEPT, WORDS_GAP, suggestion, oneFile, nextNeed, idleLists, stepWords, awayWords, NOT_REACHABLE, reviewSaid, topWord, isMark, keepFiles, askedFile, askedLast, FILE_WHY, mediaOf, linkParts, ticketStatus, ticketGroups, TICKET_SHOW, ticketPicked, ticketFilter, namesLine, filterHides, stampOf, ticketFact, STATUS_WORD, installMode, tabOf, ticketView, stopView, liveWord, reviewButtons, presence, initials, FRESH_MS,
    groupDrop, cleanName, groupText, groupBody, groupItems, groupsOf, groupEventText, taskLabel, groupReplyTo, teamMembers, stripText, teamCandidates, addText, addedLine,
    mentionQuery, mentionMatches, mentionInsert, mentionsKept, dashboardUrl, publishLink, startRows, placeRows, imageAnchor, htmlAnchor, feedbackOf,
    feedbackText, locationOf, mapLink, canSpeak, refusedIds, noWorkspace };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.OrchWebRules = api;
})(typeof window !== 'undefined' ? window : globalThis);
