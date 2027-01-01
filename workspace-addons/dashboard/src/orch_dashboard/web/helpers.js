'use strict';
// Pure helpers of the dashboard page (no DOM), so node can test them.
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.DashHelpers = api;
})(typeof self !== 'undefined' ? self : this, function () {
  const arr = v => Array.isArray(v) ? v : [];
  const STATUS_WORD = {open: 'Backlog', ready: 'To do', active: 'Working', waiting: 'Needs you', review: 'Review', done: 'Done', dropped: "Won't do"};
  /* The ONE source of status words and order (board columns, Home, ticket page, Move to, history, lists).
     Lifecycle order. New tickets land in Backlog ("open"); To do ("ready") is what comes next, and paused or sent-back
     work; "waiting" shows as "Needs you". ORCH-152 (owner, 17 Nov): Backlog, To do, Waiting, Won't do, Superseded. */
  const STATUS_ORDER = ['open', 'ready', 'active', 'waiting', 'review', 'done'];
  const statusWord = (status, started) => (status === 'open' || status === 'ready') && started === true ? 'Paused' : STATUS_WORD[status] || 'Backlog';
  // A person's Send back that is not yet worked: Ready + a task made from their words (origin change_request) still open.
  // Derived, like the core's changes_asked: Undo and finishing the task clear it. Same rule, same word.
  const changesAsked = t => !!t && t.status === 'ready' && arr(t.checklist).some(c => c && c.origin === 'change_request' && !c.done && !c.wont_do);
  const columnOf = status => status;
  const STATUS_CHOICES = STATUS_ORDER.map(s => [s, STATUS_WORD[s]]);
  /* The board's lanes, left to right. "blocked" = Waiting: waits for a date, another ticket or the outside, with no
     open question. "superseded" = Won't do because another ticket replaces it (superseded_by). */
  const LANES = [['open', 'Backlog'], ['ready', 'To do'], ['active', 'Working'], ['waiting', 'Needs you'], ['blocked', 'Waiting'],
    ['review', 'Review'], ['done', 'Done'], ['dropped', "Won't do"], ['superseded', 'Superseded']];
  /* "Move to" (ticket page, list, board card) offers every lane but Needs you, which only a helper's question makes.
     Waiting asks for its date and reason, Superseded for the ticket that replaces it (ORCH-235: the same places
     everywhere). */
  const MOVE_CHOICES = LANES.filter(([lane]) => lane !== 'waiting');
  /* The lane of a ticket. `status` is the status as shown (a live helper that needs the person shows as waiting);
     `asks` is true while the ticket has an open question. */
  function laneOf(t, status, asks) {
    const s = status || (t && t.status) || 'open';
    if (s === 'dropped') return t && t.superseded_by ? 'superseded' : 'dropped';
    if (s === 'done') return 'done';
    if (asks) return 'waiting';
    if (s === 'waiting') return ((t && t.waiting_on) || {}).kind === 'question' ? 'waiting' : 'blocked';
    return STATUS_WORD[s] ? s : 'open';
  }
  /* What a move to a lane writes: {status[, waiting_on | superseded_by]}, or null when the lane needs more first
     (Waiting asks for a date, Superseded for the ticket that replaces it). */
  function laneMove(lane, extra) {
    const x = extra || {};
    if (lane === 'blocked') return x.until ? {status: 'waiting', waiting_on: {kind: 'time', until: x.until}} : null;
    if (lane === 'superseded') return x.by ? {status: 'dropped', superseded_by: x.by} : null;
    if (lane === 'dropped') return {status: 'dropped', superseded_by: null};
    return STATUS_WORD[lane] ? {status: lane} : null;
  }
  /* ORCH-5470: the ticket of another workspace a ticket waits on (waiting_on.workspace), as the CLI says it:
     "MKT-7 of Marketing". `wait_workspace` is that workspace's name from the server; a key here that reads the same
     is a different ticket. Only the key is shown: a ref that is no key (a hand-edited file) is "a ticket". */
  function waitOf(t) {
    const w = (t && t.waiting_on) || {}, ref = typeof w.ref === 'string' ? w.ref.trim() : '';
    const name = t && typeof t.wait_workspace === 'string' ? t.wait_workspace.trim() : '';
    return (/^[A-Z0-9]{2,4}-[1-9][0-9]{0,8}$/.test(ref) ? ref : 'a ticket') + ' of ' + (name || 'another workspace');
  }
  /* ORCH-235: what a Waiting ticket waits for, in one line: "Waits until Mon 09:00 · The price list",
     "Waits for ORCH-12", "Waits: the supplier". `all` finds the other ticket, `stamp(at)` says a time. '' = nothing known. */
  // ORCH-5105: the ticket's own link to the pull request it waits on: that very number, never /pull/90 for /pull/9
  function prOf(t, ref) {
    const want = String(ref || '').toLowerCase();
    return arr(t && t.refs).find(r => { const u = String((r && r.url) || '').trim().toLowerCase(); return want !== '' && u.startsWith(want) && !/^\d/.test(u.slice(want.length)); }) || null;
  }
  function waitWords(t, all, stamp, startsWaits) {
    const head = oneWaitWords(t, all, stamp, startsWaits), more = head && moreWaitWords(t, all, stamp, startsWaits);
    if (more) return head + ', or ' + more;
    // ORCH-6418: a workspace that is off: say so, and that nothing is lost. One that runs says Delivered in seconds.
    const off = typeof t?.wait_unreceived === 'string' && Date.now() - Date.parse(t.wait_unreceived) > 60000;
    return head && off && t.waiting_on?.kind === 'external' ? head + ', which has not received this yet. It arrives by itself when that workspace runs again' : head;
  }
  /* ORCH-5705: every wait a Waiting ticket keeps, the shown one (waiting_on) first. Several (`orch wait --also`,
     ORCH-4656) are in `waits` and any one of them starts it; a question or a held start is no such wait (the core's
     tickets.active_waits). */
  function waitsOf(t) {
    const plain = w => !!w && ['time', 'ticket', 'pr', 'external'].includes(w.kind) && w.start !== true && w.signin !== true && (w.kind === 'time' || typeof w.hold !== 'string');
    const head = t && t.waiting_on;
    if (!t || t.status !== 'waiting' || !plain(head)) return [];
    const same = w => ['kind', 'ref', 'until', 'on', 'workspace'].every(k => (w[k] || '') === (head[k] || ''));
    return [head, ...arr(t.waits).filter(w => plain(w) && !same(w))];
  }
  // The waits beside the shown one, to go on a sentence: "starts when ORCH-12 is Done, or for pull request #7". '' = none.
  function moreWaitWords(t, all, stamp, startsWaits) {
    const name = w => w.workspace && w.workspace === t.waiting_on.workspace ? t.wait_workspace : null;
    return waitsOf(t).slice(1).map(w => oneWaitWords({...t, waiting_on:w, wait_workspace:name(w)}, all, stamp, startsWaits))
      .filter(Boolean).map(x => x.replace(/^Waits: /, 'for ').replace(/^Waits /, '').replace(/^[SDC]/, c => c.toLowerCase())).join(', or ');
  }
  function oneWaitWords(t, all, stamp, startsWaits) {
    const w = (t && t.waiting_on) || {}, ref = typeof w.ref === 'string' ? w.ref.trim() : '';
    if (w.kind === 'ticket' && ref) {
      // ORCH-5470: a ticket of another workspace is named with that workspace, never looked up among the tickets here
      if (w.workspace) return (w.on === 'review' || w.on === 'done' ? 'Starts when ' : 'Waits for ') + waitOf(t) + (w.on === 'done' ? ' is Done' : w.on === 'review' ? ' is in Review' : '');
      const other = arr(all).find(o => o && (o.id === ref || (o.key && String(o.key).toLowerCase() === ref.toLowerCase())));
      if (other?.status === 'dropped') return 'Waits for ' + (other.key || other.title) + ', which was dropped';
      // ORCH-4061: a wait with an event says when it starts: "Starts when ORCH-12 is in Review"
      // ORCH-5105: startsWaits false = nothing starts it by itself here, so no promise
      const over = other && (other.status === 'done' || (other.status === 'review' && w.on === 'review'));
      if (w.on === 'review' || w.on === 'done') return (startsWaits === false && !w.workspace ? (over ? 'Can start now: ' : 'Waits until ') : 'Starts when ') + (other ? other.key || other.title : /^t_[a-z0-9]+$/.test(ref) ? 'another ticket' : ref) + (w.on === 'done' ? ' is Done' : ' is in Review');
      return 'Waits for ' + (other ? other.key || other.title : 'another ticket');
    }
    // ORCH-4302: an epic waits for its sub-tickets and moves to Review by itself after the last one
    if (w.kind === 'tickets') {
      const kids = arr(all).filter(o => o && t && o.parent === t.id), done = kids.filter(o => o.status === 'done' || o.status === 'dropped').length;
      return 'Waits for its sub-tickets' + (kids.length ? ' (' + done + ' of ' + kids.length + ' done)' : '');
    }
    // ORCH-4959: a pull request by its number, never its address
    if (w.kind === 'pr') {
      const n = /\/pull\/(\d+)/.exec(ref), name = n ? 'pull request #' + n[1] : 'a pull request';
      return startsWaits === false && ['merged', 'closed'].includes(prOf(t, ref)?.status) ? 'Can start now: ' + name + ' is ' + prOf(t, ref).status : 'Waits for ' + name;
    }
    // ORCH-2523: a wake time that has passed is due now, never "Waits until" a time that is gone
    if (w.kind === 'time' && w.until && Date.parse(w.until) <= Date.now()) return 'Due now, set for ' + (stamp ? stamp(w.until) : w.until) + (ref ? ' · ' + ref : '');
    if (w.kind === 'time' && w.until) return 'Waits until ' + (stamp ? stamp(w.until) : w.until) + (ref ? ' · ' + ref : '');
    // ORCH-1688: a helper that could not start says so in plain words, never the tool's own text ("Please run /login")
    // ORCH-3774: no helper started because it is signed out: the core's one plain line, as it is
    if (w.signin === true && ref) return ref;
    if (w.start === true) return 'Waits: the helper could not start, ' + plainStartReason(ref);
    if (w.kind === 'external' && ref) return 'Waits: ' + ref;
    return '';
  }
  // ORCH-4985: the lines a Waiting group is split into (reason of orch.standing.wait_reason, name), in this order; the
  // Tickets list and the Queue tab say them the same
  const WAIT_LINES = [['computer', 'The computer is busy'], ['ticket', 'For another ticket'], ['tickets', 'For its sub-tickets'], ['pr', 'For a pull request'],
    ['time', 'At a set time'], ['signin', 'Its account is logged out'], ['review', 'For a review'], ['other', 'For something else']];
  const WAIT_NOTE = n => n === 1 ? 'it starts by itself when it has room' : 'they start by themselves when it has room';
  const FIELD_WORD = {title: 'the title', owner: 'the owner', due: 'the due day', note: 'the note', summary: 'the summary',
    status: 'the status', done_when: 'the Done when line', waiting_on: 'what it waits for', superseded_by: 'the ticket that replaces it'};

  /* Due dates (G1). `due` is "YYYY-MM-DD" (a day) or "YYYY-MM-DDTHH:MM" (local wall time, no zone). Only a due with a
     time gets words here: "Due 18:30" (today), "Due Mon 16 Nov, 18:30" (within a week), "Due 14 Nov 2026, 18:30" (further),
     and "Late since ..." once it has passed on an active ticket. A day-only due returns '' (callers keep their day
     wording). The same words as orch.tickets.due_label (the CLI). */
  const DUE_DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const DUE_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const dueTime = due => { const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(String(due || '')); return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) : null; };
  const dueKey = d => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  const dueClock = d => String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  /* A local time in plain words: "18:30" (today), "Mon 18:30" (within a week), "14 Nov 2026, 18:30" (further).
     The same words as orch.tickets._when_words. */
  function whenWords(at, now) {
    const gap = Math.round((new Date(at.getFullYear(), at.getMonth(), at.getDate()) - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
    return gap === 0 ? dueClock(at) : Math.abs(gap) < 7 ? DUE_DAYS[at.getDay()] + ' ' + dueClock(at) : at.getDate() + ' ' + DUE_MONTHS[at.getMonth()] + ' ' + at.getFullYear() + ', ' + dueClock(at);
  }
  function dueWords(due, status, now) {
    const at = dueTime(due);
    if (!at) return '';
    now = now || new Date();
    const gap = Math.round((new Date(at.getFullYear(), at.getMonth(), at.getDate()) - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
    // ORCH-240: within a week the day of the month too ("Due Mon 16 Nov, 18:30"), never a bare weekday
    const words = gap !== 0 && Math.abs(gap) < 7 ? DUE_DAYS[at.getDay()] + ' ' + at.getDate() + ' ' + DUE_MONTHS[at.getMonth()] + ', ' + dueClock(at) : whenWords(at, now);
    return (at < now && status !== 'done' && status !== 'dropped' ? 'Late since ' : 'Due ') + words;
  }
  /* G2: "Quiet since 09:20" for a Working ticket quiet for 6 h. `since` is `quiet_since` (UTC ISO, computed once by
     orch.tickets.quiet_since); shown in local time. '' when the ticket is not quiet. The same words as
     orch.tickets.quiet_label (the CLI). */
  function quietWords(since, now) {
    const at = since ? new Date(since) : null;
    return at && !isNaN(at) ? 'Quiet since ' + whenWords(at, now || new Date()) : '';
  }
  /* Past its day (day-only) or its time (with a time), on a ticket that is not closed. */
  function dueLate(due, status, now) {
    if (!due || status === 'done' || status === 'dropped') return false;
    now = now || new Date();
    const at = dueTime(due);
    return at ? at < now : String(due) < dueKey(now);
  }

  /* One plain line for a history entry. The common words the CLI writes become sentences; anything else is shown as
     written (the caller still strips ids). */
  /* The one place a raw actor id inside a line ("agent:<name>", "human:<name>") becomes the name a person reads. */
  function plainNames(text) {
    // a person's id reads as their name only after human: (an agent: label never borrows a person's name)
    return String(text ?? '').replace(/\b(agent|human):([A-Za-z0-9_.@-]+)/g, (_, kind, n) => (kind === 'human' && NAMES[n]) || n.charAt(0).toUpperCase() + n.slice(1));
  }
  /* ORCH-1161: people of the workspace's person list act as human:pr_<id>; the page shows their name (a rename shows
     everywhere at once, a removed person reads "Lea (removed)"). Old lines keep their old names.
     ORCH-3473: a password or relay sign-in acts under its stable id (human:pw.p_<id>, human:relay.rp_<id>), shown the
     same way by the person's current name. */
  const PERSON_ID = /^(?:pr_[a-z0-9]{10}|pw\.p_[a-f0-9]{12}|relay\.rp_[A-Za-z0-9_-]{4,57})$/;
  let NAMES = {};
  function setPersonNames(map) {
    NAMES = {};
    for (const [id, name] of Object.entries(map && typeof map === 'object' ? map : {})) {
      if (PERSON_ID.test(id) && typeof name === 'string' && name) NAMES[id] = name;
    }
  }
  const listedName = by => NAMES[String(by || '').replace(/^human:/, '')] || null;

  /* A task finished by the agent is written twice (orch's own "Check c1 done" and the agent's own note): both read
     "Finished a task: ...". Within two minutes the longer of two equal-or-prefix lines stays, once. Original order kept. */
  /* ORCH-185: the old and new text of a note edit, when the line carries them ("Edited note (was: ... | now: ...)"). */
  /* ORCH-240: also the title, owner, due day and a renamed task. */
  function historyChange(entry) {
    const text = String((entry && entry.text) || '').trim();
    const m = /^(?:Edited (note|done_when|owner|due)|(Title) changed|Renamed (c\d+)) \(was: ([\s\S]*) \| now: ([\s\S]*)\)$/.exec(text);
    return m ? {field: m[1] || (m[2] ? 'title' : 'task'), was: m[4], now: m[5]} : null;
  }
  function dedupeHistory(entries, checklist) {
    const list = Array.isArray(entries) ? entries : [], drop = new Set(), last = [];
    const order = list.map((e, i) => [e, i]).sort((a, b) => (Date.parse(a[0] && a[0].at) || 0) - (Date.parse(b[0] && b[0].at) || 0) || a[1] - b[1]);
    for (const [e] of order) {
      const line = historyLine(e, checklist), at = Date.parse(e && e.at) || 0;
      const dup = last.find(p => !(historyChange(e) && historyChange(p.e)) && Math.abs(at - p.at) <= 120000 && (p.line === line || line.startsWith(p.line + ':') || p.line.startsWith(line + ':')));
      if (!dup) { last.push({e, line, at}); continue; }
      if (line.length > dup.line.length) { drop.add(dup.e); Object.assign(dup, {e, line, at}); } else drop.add(e);
    }
    return list.filter(e => !drop.has(e));
  }

  /* The sidebar footer: empty unless something is wrong, i.e. the relay add-on's saved connection is lost
     (the same fact Settings shows as "Connected"). A shared copy says so. */
  function footerState(state, snapshot) {
    if (snapshot) return 'Shared copy';
    const relay = ((state && state.settings && state.settings.addons) || []).find(a => a && a.name === 'relay' && a.active && a.detail);
    return relay && !relay.detail.connected ? 'Not connected' : '';
  }

  // what core adds to the end of such a line, in its own words (relay.py landed_why, _route_peer_text)
  const LANDED_NOTE = /\s*\(landed (?:here|in Chat): [^()]*\)$/;
  const FILE_NOTE = /\s*\((?:on this ticket as .+?|the file is not on this ticket: [^()]*)\)$/;
  function historyLine(entry, checklist) {
    const text = String((entry && entry.text) ?? '').trim();
    let m;
    // the lines orch writes itself (same words as the CLI): a task line names the task, add-on settings their add-on
    const task = id => { const c = (Array.isArray(checklist) ? checklist : []).find(x => x && x.id === id); return c && c.text ? ': ' + c.text : ''; };
    const addon = key => key.replace(/-/g, ' ').replace(/^./, c => c.toUpperCase());
    if ((m = /^Added check (c\d+)$/.exec(text))) return 'Added a task' + task(m[1]);
    if ((m = /^Marked (c\d+) as won't do$/.exec(text))) return "Marked as won't do" + task(m[1]);
    if ((m = /^Check (c\d+) done$/.exec(text))) return 'Finished a task' + task(m[1]);
    // ORCH-240: never a raw task id ("Reopened c1"); the old and new text show below the line (historyChange)
    if ((m = /^Reopened (c\d+)(?: \(old evidence: [\s\S]*\))?$/.exec(text))) return 'Opened a task again' + task(m[1]);
    if ((m = /^Renamed (c\d+)( \(was: [\s\S]* \| now: [\s\S]*\))?$/.exec(text))) return 'Renamed a task' + (m[2] ? '' : task(m[1]));
    if ((m = /^Linked (c\d+) to Done when$/.exec(text))) return 'Linked a task to Done when' + task(m[1]);
    if ((m = /^Removed step c\d+ '([\s\S]*)' \((?:was done|was open)(?:; evidence: [\s\S]*)?\)$/.exec(text))) return 'Removed a task: ' + m[1];
    if (/^Title changed(?: \(was: [\s\S]* \| now: [\s\S]*\))?$/.test(text)) return 'Changed the title';
    if ((m = /^Set ext\.([a-z][a-z0-9-]*)$/.exec(text))) return 'Updated ' + addon(m[1]) + ' settings';
    if ((m = /^Removed ext\.([a-z][a-z0-9-]*)(\.[\w-]+)?$/.exec(text))) return 'Removed ' + addon(m[1]) + ' settings';
    if (/^Created under t_\w+$/.test(text)) return 'Created as a sub-ticket';
    if ((m = /^Recorded a check run for (c\d+)(?: \(exit (\d+)\))?$/.exec(text))) return 'Ran a check' + task(m[1]) + (m[2] == null ? '' : m[2] === '0' ? ' (passed)' : ' (failed)');
    if ((m = /^Moved (c\d+) after c\d+$/.exec(text))) return 'Moved a task' + task(m[1]);
    if ((m = /^Created under (.+)$/.exec(text))) return 'Created under ' + m[1];
    if (/^Created/.test(text)) return /under /.test(text) ? 'Created as a sub-ticket' : 'Ticket created';
    if ((m = /^Edited ([a-z_, ]+?)(?: \(was: [\s\S]* \| now: [\s\S]*\))?$/.exec(text)) || (m = /^Edited (.+)$/.exec(text))) {
      const parts = m[1].split(/,\s*/).map(f => FIELD_WORD[f.trim()] || f.trim());
      return 'Changed ' + (parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] : parts[0]);
    }
    if (/^Asked\b/.test(text)) return 'Asked a question';
    if (/^Answered q\d+/.test(text)) return 'Answered a question';
    if ((m = /^(?:Patched status \(status|Status) \w+ -> (\w+)/.exec(text))) return 'Moved to ' + (STATUS_WORD[m[1]] || m[1]);
    if ((m = /^Patched ([a-z_, ]+?)(?: \(status \w+ -> \w+\))?$/.exec(text))) return historyLine({text: 'Edited ' + m[1]}, checklist);
    if (/^Summary/.test(text)) return 'Updated the summary';
    if ((m = /^Added (?:task|check)[:\s]+(.+)$/i.exec(text))) return 'Added a task: ' + m[1];
    if ((m = /^Finished a (?:task|step)[:\s]+(.+)$/i.exec(text))) return 'Finished a task: ' + m[1];
    if (/^(Updated|Removed) .+ settings$/.test(text)) return text;
    if (/^Check c\d+ done/i.test(text) || /^(Checked|Done)\b.*\bc\d+/.test(text) || /^Task .* done/i.test(text)) return 'Finished a task';
    if (/^Added task|^Added check/i.test(text)) return 'Added a task';
    if (/^Linked|^Link added/i.test(text)) return 'Added a link';
    // ORCH-5760: another workspace's message or file: its words, without the log's own notes on where it landed
    if (/^agent:relay from ws_/.test(String((entry && entry.by) || '')) && /^(?:Message|File) from /.test(text)) return text.replace(LANDED_NOTE, '').replace(FILE_NOTE, '');
    // ORCH-2140: one word for this step, also on older history lines that said Check
    return plainNames(text).replace(/ moved it to Review$/, ' sent it to Review').replace(/ sent it to Check\b/, ' sent it to Review').replace(/the owner's Check$/, "the owner's review");
  }

  /* Plain words for a failure or notice: never a raw ticket id, an internal actor name (agent:/human:) or a UTC time.
     A conflict ("was changed by agent:<name> at 12:08") becomes "<Name> just changed this ticket - updated." */
  function titleCase(n) { return String(n || '').replace(/[_.-]+/g, ' ').trim().replace(/^./, c => c.toUpperCase()); }
  function scrubText(text) {
    const raw = String(text ?? '');
    const m = /\bchanged by (?:(agent|human):)?([A-Za-z0-9_.@ -]*?)(?: at \d{1,2}:\d{2})?\s*\.?(?:\s|$)/.exec(raw);
    if (/\bwas changed by\b/.test(raw) && m) return (m[2] && m[1] !== 'human' ? titleCase(m[2]) : 'Someone') + ' just changed this ticket — updated.';
    return plainNames(raw)
      .replace(/\s+(?:at|since|on)\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:UTC|Z))?/g, '')
      .replace(/\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?Z?/g, '')
      .replace(/\bt_[A-Za-z0-9]+\b/g, 'this ticket')
      .replace(/\s*Reload the page and try again\./g, '')
      .replace(/\s{2,}/g, ' ').trim();
  }

  /* Who a history line is about: "You" for the current person, the display name otherwise. */
  /* A person's name for a "by": a line recorded under the computer's login ("human:lume") is the person who picked
     their name in "You: ..." (people.me), never the login (ORCH-184). Agents and other people keep their own name. */
  /* The computer's login as lines carry it: today's spelling, and the dashboard's spelling before ORCH-5509
     (state.login_before: jürg was j_rg), so lines already stored stay the person's own. */
  function isLogin(name, st) {
    const s = st || {}, n = String(name || '');
    return !!n && (n === String(s.login || '') || n === String(s.login_before || ''));
  }
  function personName(by, st) {
    if (listedName(by)) return listedName(by);
    const b = String(by || '').replace(/^(?:agent|human):/, ''), s = st || {};
    // people on: the login is the computer's own person, not whoever signed in to this browser
    const me = s.machine_person || (s.people && s.people.me);
    if (/^human:/.test(String(by || '')) && PERSON_ID.test(b)) return 'Someone';  // an id without its name
    return /^human:/.test(String(by || '')) && me && isLogin(b, s) ? me : b;
  }

  /* ORCH-3006: a line the person viewing did themselves: stamped as the one acting from this page (state.me), or
     under the computer's login (the terminal) while this page acts as the local person (no other browser profile).
     Only on the live page: a shared copy has no state.me.
     Both read "You", so a step done in the terminal and a move done here name the person the same way. */
  function isOwnLine(by, st) {
    const b = String(by || ''), s = st || {}, me = String(s.me || ''), login = String(s.login || '');
    if (!/^human:/.test(b) || !me) return false;  // a shared copy (no "me") never says "You"
    if (b === me) return true;
    const local = 'human:' + ((s.people && s.people.me) || login);
    return !!login && isLogin(b.slice(6), s) && me === local;
  }

  /* ORCH-1836: the owner field holds what was typed or the computer's login ("lume"); a page shows the person's name
     (state.who, the "You: ..." pick) for the login and for the placeholder "owner", any other owner as written. */
  function ownerName(owner, st) {
    const low = v => String(v || '').trim().toLowerCase().replace(/^[a-z]+:/, '').trim(), s = st || {};
    const o = low(owner), me = typeof s.who === 'string' ? s.who : '', login = low(s.login);
    const raw = String(owner || '').trim().replace(/^(?:human|agent):/, '');
    return listedName(owner) || (me && o && (o === 'owner' || (login && o === login)) ? me : raw);
  }
  /* From an hour on: "18 h" up to 23 h, then days. 23 h 40 min is "1 day", never "24 h" (ORCH-5010). */
  const hoursOrDays = m => { const hrs = Math.round(m / 60); return hrs < 24 ? hrs + ' h' : (d => d + (d === 1 ? ' day' : ' days'))(Math.max(1, Math.round(m / 1440))); };
  /* A time since something began, as a person says it: "5 min", "18 h", "3 days" (never 1107 min). */
  function ageWords(seconds) {
    const n = Number(seconds);
    if (!Number.isFinite(n) || n < 0) return '';
    const m = Math.max(1, Math.floor(n / 60));
    return m < 60 ? m + ' min' : hoursOrDays(m);
  }

  /* ORCH-3739: a line another workspace's message made ("agent:relay from ws_<id>") names that workspace: the name core
     stored with the ticket (ext.relay.from_name), else the name of the group member or contact, else "Another
     workspace"; a phone's text reads "Phone". Never the raw id. */
  function relaySender(id, st, ticket) {
    const rel = ticket && ticket.ext && ticket.ext.relay, s = st || {};
    if (/^ph_/.test(id)) return 'Phone';
    if (rel && rel.from === id && typeof rel.from_name === 'string' && rel.from_name.trim()) return rel.from_name.trim().slice(0, 100);
    const groups = s.groups && typeof s.groups === 'object' ? s.groups : {};
    const known = ['hosted', 'joined'].flatMap(k => arr(groups[k])).flatMap(g => [...arr(g && g.members), ...arr(g && g.connectable)])
      .find(m => m && m.ws === id && typeof m.name === 'string' && m.name.trim());
    return known ? known.name.trim().slice(0, 100) : 'Another workspace';
  }
  function historyWho(by, me, st, ticket) {
    const b = String(by || '');
    const relay = /^agent:relay from (\S+)$/.exec(b);
    if (relay) return relaySender(relay[1], st, ticket);
    if ((me && b === me) || isOwnLine(b, st)) return 'You';
    if (listedName(b)) return listedName(b);
    if (st && st.machine_person && /^human:/.test(b) && isLogin(b.slice(6), st)) return st.machine_person;  // as personName
    if (/^human:/.test(b) && PERSON_ID.test(b.slice(6))) return 'Someone';  // an id without its name (a shared copy)
    return titleCase(b.replace(/^(?:agent|human):/, '')) || 'Someone';
  }
  /* The history of a ticket as plain rows {entry, who, line, sentence}. Person actions on the status or fields become one
     sentence ("You asked for changes: <note>"); the "Change: <note>" task that went with it is folded into that sentence. */
  function historyView(entries, checklist, me, st, ticket) {
    const list = dedupeHistory(entries, checklist), out = [];
    const noteFor = (entry) => {
      const at = Date.parse(entry && entry.at) || 0;
      for (const e of list) {
        const m = /^Added check (c\d+)$/.exec(String((e && e.text) || '').trim());
        const c = m && (Array.isArray(checklist) ? checklist : []).find(x => x && x.id === m[1]);
        if (c && /^Change: /.test(c.text || '') && Math.abs((Date.parse(e.at) || 0) - at) <= 120000) return {entry: e, note: c.text.slice(8)};
      }
      return null;
    };
    const hidden = new Set();
    // a replaced ticket is stored as Won't do: the last move there that names a replacement was to Superseded. The page
    // writes one line ("Patched status, superseded_by ..."), the terminal "Superseded by ..." and then the status line.
    const textOf = e => String((e && e.text) || '').trim();
    const replaced = ticket && ticket.status === 'dropped' && ticket.superseded_by
      ? [...list].reverse().find((e, i, back) => /^Patched [a-z_, ]*superseded_by[a-z_, ]* \(status \w+ -> dropped\)$/.test(textOf(e))
        || (/^Status \w+ -> dropped$/.test(textOf(e)) && /^Superseded by /.test(textOf(back[i + 1])))) : null;
    for (const e of list) {
      const text = String((e && e.text) || '').trim(), by = String((e && e.by) || '');
      // a line stamped with a person (people list on) reads as that person's name; "You" stays "You"
      const who = (me && by === me) ? 'You' : (listedName(e && e.person) || historyWho(by, me, st, ticket));
      let sentence = null, m;
      if (by.startsWith('human:')) {
        if ((m = /^Asked for changes(?:: ([\s\S]*))?$/.exec(text))) {
          const n = noteFor(e);
          if (n) hidden.add(n.entry);
          const note = m[1] || (n && n.note) || '';
          sentence = who + ' asked for changes' + (note ? ': ' + note : '');
        } else
        if (e === replaced) sentence = who + ' moved it to Superseded';
        else if ((m = /^(?:Patched status \(status|Status) (\w+) -> (\w+)\)?$/.exec(text))) {
          if (m[1] === 'review' && m[2] === 'active') {
            const n = noteFor(e);
            if (n) hidden.add(n.entry);
            sentence = who + ' asked for changes' + (n && n.note ? ': ' + n.note : '');
          } else if (m[2] === 'done') sentence = who + ' marked it Done';
          else sentence = who + ' moved it to ' + (STATUS_WORD[m[2]] || m[2]);
        } else if ((m = /^Patched ([a-z_, ]+?)(?: \(status \w+ -> (\w+)\))?$/.exec(text))) {
          const parts = m[1].split(/,\s*/).map(f => FIELD_WORD[f.trim()] || f.trim());
          sentence = who + ' changed ' + (parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts[parts.length - 1] : parts[0]) + (m[2] ? ' and moved it to ' + (STATUS_WORD[m[2]] || m[2]) : '');
        }
      }
      out.push({entry: e, who, line: historyLine(e, checklist), sentence});
    }
    return out.filter(r => !hidden.has(r.entry));
  }

  /* The answer that is already there for a question (someone else was first). Null when it is still open. */
  function winningAnswer(tickets, ticketId, questionId) {
    const t = arr(tickets).find(x => x && x.id === ticketId);
    const q = arr(t && t.questions).find(x => x && x.id === questionId);
    if (!q || q.answer == null) return null;
    return {text: String(q.answer), who: q.answered_by || '', via: (q.via === 'phone' && q.device) || q.via || ''};
  }

  /* The rows of "Needs you", each thing that needs the person exactly once: the same row id, or the same question of
     the same ticket (a core row and an add-on row for it), counts once. The Home badge and the list use this one list. */
  function uniqueNeeds(rows) {
    const seen = new Set(), out = [];
    for (const r of arr(rows)) {
      if (!r) continue;
      const q = r.answer && r.answer.question;
      const key = r.ticket && q ? 'q:' + r.ticket + ':' + q : 'id:' + r.id;
      if (seen.has(key)) continue;
      seen.add(key); out.push(r);
    }
    return out;
  }

  /* The short hint beside the helper limits (ORCH-4737): only when Monitor holds new helpers because the processor or
     the memory is full (its own row in state.needs); a full disk is no busy computer, an old answer
     (stale) says nothing. '' = no hint. */
  function computerBusy(rows) {
    return arr(rows).some(r => r?.kind === 'monitor:hold' && !r.stale && /\b(load_per_core|cpu_pct|memory_pct)\b/.test(String(r.text || '')))
      ? 'This computer is busy: new helpers wait.' : '';
  }

  /* A row that only tells the person something and needs no answer (an add-on's note that offers just an OK, or a
     warning with no button): it stays reachable on Home as one quiet line and is never counted. */
  function isNotice(row) {
    const r = row || {}, acts = arr(r.actions);
    if (r.answer && r.answer.question && !acts.some(a => a && String(a.label).toLowerCase() === 'ok')) return false;
    if (!r.source || r.source === 'core' || r.kind === 'overdue-wait' || r.kind === 'addon:not-running') return false;
    // an OK beside another choice (Leave deleted | OK) is a question, never a note (ORCH-6972)
    const ok = a => !!a && String(a.label).toLowerCase() === 'ok';
    if (acts.some(ok)) return acts.every(a => ok(a) || !!a?.later);
    return !r.answer && !acts.length && r.tone === 'warn';
  }
  /* A helper's changes waiting to be added: shown as "Changes to add" from the ticket, not as a second row. */
  const isBringBack = row => !!row && row.kind === 'copies:bring-back';
  /* The open questions plus the results to check, the same things the Review page shows as cards (owner, 16 Nov,
     ORCH-63). The dashboard's one "Needs you" number (needsYouTotal) adds the rows of work that stopped (ORCH-705).
     One per question (a ticket with two open questions counts two); a ticket that only waits for another ticket, a
     helper idle at its prompt and other rows without a question are shown on Home but not counted here (a failed start
     is added by needsToday, ORCH-1687).
     results is a number or a list. */
  function needsYouCount(rows, results = 0) {
    const asked = new Set(arr(rows).filter(r => r && r.ticket && r.answer && r.answer.question && r.kind !== 'sync:deleted' && !isNotice(r) && !isBringBack(r))
      .map(r => r.ticket + ':' + r.answer.question)).size;
    return asked + (Array.isArray(results) ? results.length : Number(results) || 0);
  }
  /* A Factory draft that is ready for Plan the run (Factory's own row, kind factory:draft, ORCH-479): it waits for the
     person like a question, so it is listed and counted on Home and Review the same as on the Factory page. */
  function isFactoryDraft(row) {
    return !!row && row.source === 'factory' && row.kind === 'factory:draft' && typeof row.ticket === 'string' && /^t_[a-z0-9]{6,16}$/.test(row.ticket);
  }
  /* One per order (the newest version's row). */
  function factoryDrafts(rows) {
    const seen = new Set();
    return arr(rows).filter(r => isFactoryDraft(r) && !seen.has(r.ticket) && seen.add(r.ticket));
  }
  /* The words Plan the run and Ask for changes send to the agent on the order, as the person's message: the same as the
     Factory page sends (workspace-addons/factory/src/orch_factory/web/factory.js, PLAN_TEXT), so the agent gets one wording. */
  const FACTORY_DRAFT_WORDS = {
    plan: 'Now plan the run: propose the whole run for this order (orch factory propose).',
    change: words => 'Change the draft: ' + String(words || '').trim(),
  };

  /* ORCH-476: the core's one count (state.counts, made by orch/counts.py from the same tickets and runs the page draws).
     needsYouFrom: the needs-you items minus the ones this page hides for a moment (an answer being sent, a "Not now"
     for today), so the number always equals the rows shown. null with an older core: the page counts as before. */
  // ORCH-5711: work that stopped; a result the Reviewer left for the person (reviewer:unsure) is a result to review
  const workStopped = i => !!i && !i.question && !!i.stopped && i.stopped !== 'reviewer:unsure';
  function needsYouFrom(counts, hiddenRows) {
    const n = counts && counts.needs_you;
    if (!n || !Array.isArray(n.items)) return null;
    const hidden = new Set(arr(hiddenRows).filter(r => r && r.ticket && r.answer && r.answer.question).map(r => r.ticket + ':' + r.answer.question));
    const hiddenRowIds = new Set(arr(hiddenRows).filter(r => r && r.id).map(r => r.id));
    const items = n.items.filter(i => i && !(i.question && hidden.has(i.ticket + ':' + i.question)) && !(i.row && hiddenRowIds.has(i.row)));
    // ORCH-1687: a failed start is its own part (the page lists it from the ticket, with Try again), never a result
    const questions = items.filter(i => i.question).length, failed = items.filter(i => !i.question && i.start).length;
    // #2385: work that stopped (a row of Home's list) is the core's too; null from an older core (the page adds it)
    const stopped = typeof n.stopped === 'number' ? items.filter(workStopped).length : null;
    return {count: items.length, questions, results: items.length - questions - failed - (stopped || 0), failed, stopped, items};
  }
  const countsOf = (counts, t) => (counts && counts.tickets && t && counts.tickets[t.id]) || null;
  /* "Step n of total" of a ticket: the core's step (every task counts, a won't-do one too; the task being done, else
     the first open one). The same rule here for an older core. */
  function stepOf(counts, t) {
    const c = countsOf(counts, t);
    if (c) return c.step || null;
    if (!t || ['done', 'dropped'].includes(t.status)) return null;
    const tasks = arr(t.checklist).filter(Boolean), open = tasks.map((c, i) => [c, i]).filter(([c]) => !c.done && !c.wont_do);
    const at = (open.find(([c]) => c.state === 'doing') || open[0] || [])[1];
    return at == null ? null : {n: at + 1, of: tasks.length};
  }
  /* {done, wont_do, doing, todo, finished, total} of a ticket's tasks: the core's progress, the same rule for an older core. */
  function progressOf(counts, t) {
    const c = countsOf(counts, t);
    if (c && c.progress) return c.progress;
    const tasks = arr(t && t.checklist).filter(Boolean);
    const done = tasks.filter(c => c.done && !c.wont_do).length, wont = tasks.filter(c => c.wont_do).length;
    const doing = tasks.filter(c => !c.done && !c.wont_do && c.state === 'doing').length;
    return {done, wont_do: wont, doing, todo: tasks.length - done - wont - doing, finished: done + wont, total: tasks.length};
  }
  const WONT_DO = "Won't do";  // the one word for a task that will not be done (never "skipped")

  /* True when "Needs you" already lists a question of this ticket (the question text is shown there only). */
  function inNeeds(rows, ticketId) {
    return arr(rows).some(r => r && r.ticket === ticketId && r.answer && r.answer.question);
  }

  /* The one button of a "Needs you" row. kind: answer (opens the question card), review (an add-on's own question),
     run (start the work again) or open (the ticket). */
  function needAction(row) {
    const r = row || {};
    const answerable = !!r.answer && r.kind !== 'overdue-wait';
    if (answerable && /^[a-z][a-z0-9-]*:/.test(String(r.kind || ''))) return {label: 'Review', kind: 'review'};
    if (answerable) return {label: 'Answer', kind: 'answer'};
    if (r.kind === 'addon:not-running' && !r.ticket) return {label: 'Start', kind: 'start'};  // a background add-on that stopped
    if (r.kind === 'overdue-wait' && r.ticket) return {label: 'Continue', kind: 'run'};  // ORCH-255: a passed wake time with no helper
    if (r.tone === 'bad' && r.ticket) return {label: 'Run again', kind: 'run'};
    return {label: 'Open', kind: 'open'};
  }

  /* Agents card: who works, who waits for the person, who is idle. Working comes from `runs`, idle from the
     tickets' sessions (newest session per agent that is not working now). */
  function agentRows(tickets, runs, nowMs) {
    const out = [], busy = new Set();
    for (const [tid, run] of Object.entries(runs || {})) {
      if (!run || (run.running !== true && run.state !== 'maybe-stale')) continue;
      const t = arr(tickets).find(x => x.id === tid);
      const agent = (run.claim && (run.claim.agent || run.claim.by)) || 'agent';
      const asks = arr(t && t.questions).some(q => q && q.answer == null);
      busy.add(String(agent).replace(/^(agent|human):/, ''));
      const idle = !asks && run.state !== 'maybe-stale' && run.claim && run.claim.live && run.claim.live.state === 'idle';  // a live session waiting for a message
      out.push({agent: String(agent).replace(/^(agent|human):/, ''), state: run.state === 'maybe-stale' ? 'stuck' : asks ? 'needs' : idle ? 'idle' : run.claim && run.claim.live && run.claim.live.state === 'starting' ? 'starting' : 'working',
        ticket: tid, since: idle ? run.claim.live.since : run.claim && run.claim.started_at});
    }
    const last = new Map();
    for (const t of arr(tickets)) for (const s of arr(t.sessions)) {
      const at = Date.parse(s && s.last_used);
      if (!s || !s.agent || Number.isNaN(at) || busy.has(s.agent)) continue;
      if (!last.has(s.agent) || at > last.get(s.agent).at) last.set(s.agent, {at, ticket: t.id});
    }
    for (const [agent, v] of last) if (nowMs - v.at >= 0) out.push({agent, state: 'idle', ticket: v.ticket, since: new Date(v.at).toISOString()});
    const rank = {needs: 0, stuck: 1, working: 2, starting: 2, idle: 3};
    return out.sort((a, b) => rank[a.state] - rank[b.state]);
  }

  /* ORCH-61: the ONE state of a running helper, as the core words it (orch run status "helper"):
     {state: working|starting|you|waiting|idle|stuck|limit, word, detail}; null when no helper runs. An older core without
     the field: the same words from the claim, so the page never shows a second set. */
  const HELPER_WORDS = {working: 'Working', starting: 'Starting', you: 'Needs you', waiting: 'Waiting', idle: 'Idle', stuck: 'Blocked', limit: 'Stopped: usage limit'};
  function helperState(run, ticket) {
    const r = run || null;
    if (!r || (r.running !== true && r.state !== 'maybe-stale')) return null;
    const h = r.helper;
    if (h && typeof h === 'object' && HELPER_WORDS[h.state]) return {state: h.state, word: HELPER_WORDS[h.state], detail: typeof h.detail === 'string' ? h.detail : ''};
    if (r.state === 'maybe-stale') return {state: 'stuck', word: 'Blocked', detail: 'No update for a while'};
    const live = (r.claim && r.claim.live) || {}, asks = arr(ticket && ticket.questions).some(q => q && q.answer == null);
    const key = live.state === 'attention' || (asks && live.state !== 'working') ? 'you' : live.state === 'starting' ? 'starting' : live.state === 'idle' ? 'idle' : 'working';
    const ok = 'Your OK on the screen' + (typeof live.asks === 'string' && live.asks ? ': ' + live.asks : '');  // ORCH-1808: the call it waits on
    return {state: key, word: HELPER_WORDS[key], detail: key === 'you' ? (asks ? 'Your answer' : ok) : ''};
  }
  /* Rows of the Helpers list (Home side panel; the live add-on page draws the same widget): one per running helper, in the order
     working, starting, needs you, waiting, idle, stuck, stopped on the usage limit. Each: {ticket, state, word, detail, step, minutes, idle, finished}. */
  const HELPER_ORDER = ['working', 'starting', 'you', 'waiting', 'idle', 'stuck', 'limit'];
  function helperRows(tickets, runs, counts) {
    const out = [];
    for (const t of arr(tickets)) {
      const run = runs && runs[t.id], st = helperState(run, t);
      if (!st) continue;
      // the core's step (stepOf): every task counts, a won't-do one too, so "Step 4 of 4" sits beside "3 of 4 tasks"
      out.push({ticket: t, ...st, step: stepOf(counts, t),
        minutes: Number.isFinite(run.age_seconds) ? Math.floor(run.age_seconds / 60) : null,
        idle: Number.isFinite(run.idle_seconds) ? Math.floor(run.idle_seconds / 60) : null,
        finished: ['review', 'done', 'dropped'].includes(t.status)});
    }
    return out.sort((a, b) => HELPER_ORDER.indexOf(a.state) - HELPER_ORDER.indexOf(b.state));
  }
  /* CX-01 (28 Nov: Home said "1 helper working" above a Stuck row with Stop for work that was finished): ONE reading of
     a Helpers row, for the row and for the number beside it. A row on a ticket that is not finished is the core's
     state as it is (Remind on an idle or stuck one). On a finished ticket: nothing running is "Finished" with Open
     ticket (no Stuck, no Stop); a process that still runs says so and keeps Stop; a run that cannot be read says so.
     -> {state, word, meta (null = the widget's own line), act: 'open' | 'stop' | 'remind' | null}. */
  function helperShown(row) {
    const r = row || {}, quiet = r.state === 'idle' || r.state === 'stuck';
    if (!r.finished || r.state === 'you' || r.state === 'limit') return {state: r.state, word: r.word, meta: null, act: !r.finished && quiet ? 'remind' : null};
    if (['working', 'starting', 'waiting'].includes(r.state)) return {state: r.state, word: r.word, meta: 'Ticket finished; helper still running', act: 'stop'};
    // the core says since when nothing runs (idle minutes, or "Nothing running for 27 min"); without either it is not known
    const known = r.state === 'idle' || r.idle != null || /^nothing running/i.test(r.detail || '');
    if (!known) return {state: 'unknown', word: 'Not known', meta: 'Ticket finished; orch cannot tell if a helper still runs', act: 'stop'};
    return {state: 'finished', word: 'Finished', meta: /^nothing running/i.test(r.detail || '') ? r.detail : 'Nothing running', act: 'open'};
  }
  /* How many helpers work now: the rows of the Helpers list that say Working or Starting, so the number and the list agree. */
  const helpersWorking = rows => arr(rows).filter(r => ['working', 'starting'].includes(helperShown(r).state)).length;
  /* Links to other running pages of this workspace (label and address come from the services data). */
  function serviceLinks(services, ownOrigin) {
    return arr(services).filter(s => s && s.running === true && typeof s.url === 'string' && /^http:\/\/(127\.0\.0\.1|localhost):\d{1,5}\/?$/.test(s.url)
      && !s.url.startsWith(ownOrigin) && /^[a-z][a-z0-9-]{1,31}$/.test(String(s.addon || s.name)))
      .map(s => ({label: String(s.addon || s.name), url: s.url}));
  }

  const noPrefix = v => String(v || '').replace(/^(agent|human):/, '');
  const capital = v => String(v || '').charAt(0).toUpperCase() + String(v || '').slice(1);
  const minutes = ms => Math.max(0, Math.round(ms / 60000));
  const span = ms => { const m = minutes(ms); return m < 1 ? 'just now' : m < 60 ? m + ' min' : hoursOrDays(m); };

  function agentLabel(settings, claim = {}) {
    claim = claim || {};
    const agents = arr(settings && settings.agents).filter(Boolean);
    const match = agents.find(a => a.name === claim.agent);
    const chosen = agents.find(a => a.chosen);
    return asWritten(noPrefix(claim.label || match?.label || claim.agent || chosen?.label || chosen?.name || agents[0]?.label || agents[0]?.name || 'Helper'), agents);
  }
  /* ORCH-4159: a person's own helper keeps the name they gave it ("r12crash", "demo-helper", never "R12crash"): its
     saved entry has the label it was named with, or the name has digits or punctuation. Only a bare one-word tool name
     ("helper", a built-in tool's id) gets its capital. Tool names stay out of this file (test_adapters). */
  function asWritten(name, agents) {
    const own = agents.some(a => a.name === name && a.label === name) || !/^[a-z]+$/.test(name);
    return own ? name : capital(name);
  }
  /* ORCH-2023: who asked a question: the agent orch ask stored on it (asked_by "agent:copilot" -> "Copilot"), else the
     agent of the run on the ticket, else "Helper"; never the workspace's chosen agent as a guess. */
  function askerLabel(settings, q, claim, ticket) {
    const by = String((q && q.asked_by) || '');
    // ORCH-2167: a task another workspace sent was asked by that workspace, never by a helper here. Its name is the
    // label core stored with the task (ext.relay.from_name); without one it is "Another workspace", never a raw id.
    if ((q && q.kind === 'relay:allow') || /^agent:relay from /.test(by)) {
      const name = ticket && ticket.ext && ticket.ext.relay && ticket.ext.relay.from_name;
      return typeof name === 'string' && name.trim() ? name.trim().slice(0, 100) : 'Another workspace';
    }
    if (/^agent:[A-Za-z0-9_.@ -]{1,64}$/.test(by)) return agentLabel(settings, {agent:noPrefix(by)});
    return claim && (claim.agent || claim.label) ? agentLabel(settings, claim) : 'Helper';
  }
  const matchesTicket = (ref, t) => !!ref && (ref === t.id || (!!t.key && String(ref).toLowerCase() === String(t.key).toLowerCase()));
  // Creation order (the plan order): the key number counts up with every new ticket; created_at only breaks ties.
  const keyNumber = c => Number(String(c && c.key || '').split('-').pop()) || 0;
  const creationOrder = (x, y) => keyNumber(x) - keyNumber(y) || (Date.parse(x.created_at) || 0) - (Date.parse(y.created_at) || 0) || String(x.id).localeCompare(String(y.id));
  function childrenOf(all, t) {
    const seen = new Set();
    return arr(all).filter(c => c && c.id !== t.id && (matchesTicket(c.parent, t) || arr(t.children).includes(c.id)) && !seen.has(c.id) && seen.add(c.id)).sort(creationOrder);
  }
  function parentOf(all, t) {
    return arr(all).find(p => p && p.id !== t.id && matchesTicket(t.parent, p)) ||
      arr(all).find(p => p && p.id !== t.id && arr(p.children).includes(t.id)) || null;
  }
  /* ORCH-156: the tickets a ticket can be put under ("Part of" in Edit ticket): not itself, not one of its own
     sub-tickets (a loop), not closed (its current parent stays listed). Releases, epics, then tickets that already
     hold others, then the rest; newest first inside each group. */
  /* parentOf for every ticket of one list in one pass (ORCH-522): parentOf per ticket read the whole list each time,
     2.5 million comparisons for the Part of choices at 1,600 open tickets (most of a second per ticket page).
     Same answer as parentOf(list, x): the first match in list order, by parent reference, else by a children list. */
  function parentIndex(list) {
    const put = (map, k, i) => { const a = map.get(k); if (!a) map.set(k, [i]); else if (a[a.length - 1] !== i) a.push(i); };
    const byId = new Map(), byKey = new Map(), byChild = new Map();
    list.forEach((p, i) => {
      put(byId, p.id, i);
      if (p.key) put(byKey, String(p.key).toLowerCase(), i);
      for (const c of arr(p.children)) put(byChild, c, i);
    });
    const first = (x, ...lists) => {
      let best = -1;
      for (const a of lists) for (const i of a || []) if (list[i].id !== x.id && (best < 0 || i < best)) { best = i; break; }
      return best;
    };
    // every ticket a reference names (by id, or by key in any case), in list order
    const named = ref => !ref ? [] : [...new Set([...(byId.get(ref) || []), ...(byKey.get(String(ref).toLowerCase()) || [])])];
    return {
      named,
      of(x) {
        let i = x.parent ? first(x, byId.get(x.parent), byKey.get(String(x.parent).toLowerCase())) : -1;
        if (i < 0) i = first(x, byChild.get(x.id));
        return i < 0 ? null : list[i];
      },
    };
  }
  function parentChoices(all, t) {
    const list = arr(all).filter(x => x && x.id), inside = new Set([t.id]), index = parentIndex(list);
    // its own sub-tickets at any depth: a ticket whose parent reference names one already inside
    const kids = new Map();
    for (const x of list) for (const i of index.named(x.parent)) { const id = list[i].id; if (!kids.has(id)) kids.set(id, []); kids.get(id).push(x); }
    for (const queue = [t.id]; queue.length;) for (const x of kids.get(queue.pop()) || []) if (!inside.has(x.id)) { inside.add(x.id); queue.push(x.id); }
    const current = parentOf(list, t), holds = new Set(list.map(x => (index.of(x) || {}).id).filter(Boolean));
    const rank = x => x.release ? 0 : x.epic ? 1 : holds.has(x.id) ? 2 : 3;  // ORCH-37: releases first
    return list.filter(x => !inside.has(x.id) && (!['done', 'dropped'].includes(x.status) || (current && x.id === current.id)))
      .sort((x, y) => rank(x) - rank(y) || creationOrder(y, x));
  }
  /* ORCH-156: the order inside one board lane. A ticket the person placed in this lane (lane_order) keeps its
     place; tickets that came in since (no place in this lane) stay on top in the order given, newest news first. */
  const lanePlace = (t, lane) => t && t.lane_order && t.lane_order.lane === lane && Number.isFinite(t.lane_order.n) ? t.lane_order.n : null;
  function laneSorted(list, lane) {
    const all = arr(list), fresh = all.filter(t => lanePlace(t, lane) == null);
    const placed = all.filter(t => lanePlace(t, lane) != null).map((t, i) => [t, i]).sort((x, y) => lanePlace(x[0], lane) - lanePlace(y[0], lane) || x[1] - y[1]).map(x => x[0]);
    return [...fresh, ...placed];
  }
  /* The lane's ids after `moved` goes right before `before` (null: to the end of the lane). */
  function laneReorder(ids, moved, before) {
    if (moved === before) return arr(ids).slice();  // dropped onto itself: nothing moves
    const rest = arr(ids).filter(id => id !== moved), at = before == null ? -1 : rest.indexOf(before);
    rest.splice(at < 0 ? rest.length : at, 0, moved);
    return rest;
  }
  /* The menu's add-on pages (O-34). `pins` is what the person chose, in their order (it keeps add-ons that are turned
     off now); `names` is what exists. menuShown: the pages in the menu, in the person's order. menuStep: the choice
     after `name` moved one place up (-1) or down (1) among the pages shown. */
  const menuShown = (pins, names) => [...new Set(arr(pins))].filter(n => arr(names).includes(n));
  function menuStep(pins, names, name, dir) {
    const shown = menuShown(pins, names), at = shown.indexOf(name), to = at + (dir < 0 ? -1 : 1);
    if (at < 0 || to < 0 || to >= shown.length) return arr(pins).slice();
    return laneReorder(arr(pins), name, dir < 0 ? shown[to] : (shown[to + 1] ?? null));
  }
  const plainFileName = value => String(value || '').split(/[\\/]/).pop().replace(/\.[^.]+$/, '').replace(/[-_]+/g, ' ').replace(/^./, c => c.toUpperCase());
  /* ORCH-3739: a note never shows orch command text. "Sent via orch relay send Management as reply to m_<id>." reads
     "Sent to Management as a reply."; any other command a helper names ("ran `orch check done`", "via orch ask") is
     left out with its "via"/"with". A message id after "reply to" goes with it (never a dangling "reply to ."). */
  /* ORCH-5471: command text is left out, plain words stay. Without backticks only a real command counts ("via orch
     ask", "with orch check record"), so "works with orch on Windows" keeps every word. A backticked command that a
     sentence needs as its subject or object ("the command `orch doctor` shows ...") stays as its name, with no
     backticks, ids or flags; only "with `orch ...`" and the like go as a whole. */
  const ORCH_COMMAND_WORDS = new RegExp('\\s*\\b(?:via|with|using|through|by running)\\s+orch\\s+'
    + '(?:ask|answer|wait|needs|check|ticket|relay|publish|ref|ext|run|start|doctor|update|login|addon|pause|init|log|triage|tokens|work-check)'
    + '(?:\\s+(?:send|reply|done|add|record|show|new|status|summary|claim|list|set|remove|move|note|tree|queue))?'
    + '(?![\\w-])', 'g');
  const plainCommands = value => String(value || '')
    .replace(/\b(?:via|with|using|through|by)\s+`?orch relay send\s+([A-Z][\w-]*)`?/g, 'to $1')
    .replace(/\s+as (?:a )?reply to(?:\s+(?:message\s+)?m_[a-z0-9]{4,})?(?=\s*(?:[.,;:)]|$))/g, ' as a reply')
    .replace(/\s*\b(?:via|with|using|through|by running)\s+`orch\s[^`]*`/g, '')
    .replace(/`(orch(?:\s+[a-z][a-z-]*(?![\w.\/-])){1,3})[^`]*`/g, '$1')
    .replace(ORCH_COMMAND_WORDS, '')
    .replace(/\s+([.,;:])/g, '$1');
  const cleanOutcome = value => plainCommands(value).replace(/\b\d+(?:\.\d+)?\s*(?:[KMGT]?i?B|bytes?)\b/gi, '').replace(/(?:[\w-]+\/)*[\w-]+\.(?:md|txt|html?|csv|json|pdf|png|jpe?g|webp)\b/gi, name => plainFileName(name)).replace(/^[\s✓✔·—,:;-]+|[\s·—,:;-]+$/g, '').replace(/\s+/g, ' ').trim();
  const resolved = task => !!(task.done || task.wont_do);
  function outcome(task) {
    if (task.wont_do) return "";
    const said = arr(task.evidence).slice().reverse().map(ev => cleanOutcome(ev.summary) || cleanOutcome(ev.text) || (ev.type === 'note' ? cleanOutcome(ev.ref) : '')).find(Boolean);
    return said || (task.done ? 'Completed.' : task.state === 'doing' ? 'Working on this task.' : 'Not started yet.');
  }

  /* The cause of a failed agent start in plain words ("the agent program was not found"), from waiting_on.ref. */
  function plainStartReason(ref) {
    const s = String(ref || '');
    const missing = /No such file or directory:?\s*'([^']+)'/i.exec(s) || /\[Errno 2\][^']*'([^']+)'/.exec(s);
    const program = missing && missing[1].split(/[\\/]/).pop();
    if (program && /^[A-Za-z0-9._-]{1,40}$/.test(program)) return 'the ' + program + ' program was not found';
    if (/Errno 13|Permission denied/i.test(s)) return 'it is not allowed to run';
    // ORCH-1688: the tool's login ended ("Not logged in · Please run /login", "API Error: 401"): the wording.md word
    if (/not logged in|\/login\b|log ?in again|\b401\b|unauthori[sz]ed|authentication/i.test(s)) return 'its login needs renewing';
    // a slow start (runs_live.check_starting: the tool may still come up): it never said it was up, it did not stop
    if (/has not started up after/i.test(s)) return 'it is taking too long to start';
    // ORCH-3658: the start check ran out of time with no other cause found: it did not stop, it did not come up
    if (/did not start in time|no agent session appeared/i.test(s)) return 'it did not start in time';
    return 'it stopped right away';  // anything else (paths, commands, tokens) is never shown
  }

  /* {agent, reason, text} when the ticket waits because the agent could not be started (waiting_on.start), else null. */
  function startFailure(ticket, run, settings) {
    const t = ticket || {}, w = t.waiting_on;
    if (t.status !== 'waiting' || !w || w.start !== true || (run && run.running === true)) return null;
    // ORCH-4159: the helper that ran and stopped (core keeps it on waiting_on), never the chosen one as a guess
    const ran = typeof w.agent === 'string' && w.agent.trim() ? {agent: w.agent.trim()} : null;
    const agent = agentLabel(settings, ran || (run && run.claim) || {}), reason = plainStartReason(w.ref);
    return {agent, reason, text: agent + ' could not start: ' + reason};
  }

  /* The ONE agent line under the ticket title. state: working | starting | background | stuck | needs | failed | resume | new.
     primary = the main action {label, op, args} (op is a dashboard op, or "open" with a url); items = the rest, under "...". */
  function agentLine(ticket, run, nowMs, liveLink, settings) {
    const t = ticket || {}, r = run || null, id = t.id;
    const sessions = arr(t.sessions).slice().sort((a, b) => Date.parse(b.last_used || 0) - Date.parse(a.last_used || 0));
    const claim = (r && r.claim) || {};
    const agent = agentLabel(settings, claim);
    const asks = arr(t.questions).some(q => q && q.answer == null);
    const start = (label, extra) => ({label, op: 'run.start', args: {ticket: id, ...(extra || {})}});
    const stop = {label: 'Stop', op: 'run.stop', args: {ticket: id}};
    const fresh = {label: 'Start fresh', op: 'run.start', args: {ticket: id, fresh: true}};
    const since = claim.started_at ? ' · ' + span(nowMs - Date.parse(claim.started_at)) : '';
    // core: running is state == "alive"; a claim nobody renewed for a while is state "maybe-stale" with running false
    if (r && r.state === 'maybe-stale') return {state: 'stuck', agent, status: 'may be blocked · quiet for a while' + since,
      primary: start('Start anyway', {take_over: true}), items: [stop]};
    if (r && r.running === true) {
      const by = claim.by ? ' · started by ' + noPrefix(claim.by) : '';
      if (asks) return {state: 'needs', agent, status: 'needs your answer' + since, primary: {label: 'Answer', op: 'answer'}, items: [stop, fresh]};
      const waits = claim.live && claim.live.state === 'attention' ? (plainWhy(claim.live.why, agent) || (typeof claim.live.asks === 'string' && claim.live.asks ? 'waiting for your OK on the screen: ' + claim.live.asks : 'waiting for your OK in the live session')) : '';
      if (waits) return {state: 'needs', agent, status: waits, primary: liveLink ? {label: 'Open ' + liveLink.label, op: 'open', url: liveLink.url} : stop,
        items: liveLink ? [stop] : []};
      const live = liveLink ? {label: 'Open ' + liveLink.label, op: 'open', url: liveLink.url} : null;
      const hold = typeof r.hold === 'string' ? r.hold.replace(/\s+/g, ' ').trim().slice(0, 200) : '';
      if (hold) return {state: 'working', agent, status: hold, hold, primary: live || stop, items: live ? [stop] : []};  /* the core's words, as is */
      if (claim.live && claim.live.state === 'starting') return {state: 'starting', agent, status: 'Starting…', primary: live || stop, items: live ? [stop] : []};
      // "no live view" only when there is nothing to watch: never next to a Watch button (report r-1118-0907)
      if (claim.mode === 'oneshot') return {state: 'background', agent, status: 'works in the background' + (live ? '' : ', nothing to watch live') + since,
        primary: live ? {...live, label: 'Watch in ' + liveLink.label} : stop, items: live ? [stop] : []};
      if (claim.live && claim.live.state === 'idle') return {state: 'idle', agent, status: 'live session open, waiting for a message' + by, primary: live || stop, items: live ? [stop] : []};
      return {state: 'working', agent, status: 'working' + by + since, primary: live || stop, items: live ? [stop] : []};
    }
    const sf = startFailure(t, r, settings);
    if (sf) return {state: 'failed', agent, status: sf.text, startFailed: true, primary: start('Try again'), items: []};
    if (r && r.state === 'dead') return {state: 'failed', agent, status: 'the last run ended without finishing',
      primary: start('Try again'), items: [fresh]};
    if (asks) return {state: 'needs', agent, status: 'needs your answer', primary: {label: 'Answer', op: 'answer'}, items: [fresh]};
    if (sessions[0]) {
      const when = Date.parse(sessions[0].last_used);
      return {state: 'resume', agent, status: 'last worked ' + (Number.isNaN(when) ? 'earlier' : span(nowMs - when) === 'just now' ? 'just now' : span(nowMs - when) + ' ago'),
        primary: start('Continue'), items: [fresh]};
    }
    // a ticket already waiting for the person's check has no run to start: no Start button
    if (t.status === 'review') return {state: 'new', agent, status: 'ready for you to review', primary: null, items: []};
    return {state: 'new', agent, status: 'not started yet', primary: start('Start'), items: []};
  }

  /* A Factory start question (kind factory:start) in a few lines for Home (ORCH-60). The question's text is the frozen
     proposal Factory wrote ("Start '<title>'? ~10 h · AI cost about $5 · you're needed for ~15 min. Goal: … . Done means: …
     Time limit: 13 h active. …"); Home shows its title, goal and time only and links to the whole proposal. Null when the
     text is not in that shape (the card then shows the question as it always did). */
  function factoryStart(text) {
    const m = /^Start '(.+?)'\? ~([^.]+?)\. Goal: (.+?)\.? Done means: /s.exec(String(text || ''));
    if (!m) return null;
    const head = m[2].split(' · '), cap = /\. Time limit: (.+?) active\. /.exec(String(text))?.[1];
    const usd = head.map(x => /^(?:target|AI cost about) \$([0-9.]+)$/.exec(x)?.[1]).find(Boolean);
    const owner = head.map(x => /^you're needed for ~(.+)$/.exec(x)?.[1]).find(Boolean);
    const meta = ['Runs about ' + head[0], owner ? 'needs you for about ' + owner : '', usd ? 'about $' + usd : '', cap ? 'up to ' + cap + ' of helper time' : ''];
    return {title: m[1], goal: /[.!?…]$/.test(m[3]) ? m[3] : m[3] + '.', meta: meta.filter(Boolean).join(' · ')};
  }
  /* The whole start question as label and value rows (ORCH-6599): {rows, more}. `rows` is what the person decides on, `more`
     the rest of the plan (behind one click). Null when a part cannot be told apart for sure: the card then shows the whole
     text as before. A hand-over names every file that leaves this computer, so it always stands in `rows`. */
  /* The text of a Factory card cut at its labels: {from, ...parts by label}, or null when a label stands twice, not at the
     start of a sentence or out of order: a text inside the plan looks like a part of it. `from`: where the first one starts. */
  function factoryParts(all, labels, start, end) {
    const at = labels.map(k => {
      const n = all.split(k + ': ').length - 1, i = all.indexOf(k + ': ');
      return !n ? {k, from:-1} : n > 1 || !/[.?!…] $/.test(all.slice(0, i)) ? null : {k, from:i - 2, to:i + k.length + 2};
    });
    if (at.includes(null)) return null;
    const there = at.filter(x => x.from >= 0), cut = i => i + (all[i] === '.' ? 0 : 1);
    if (there[0]?.from < start || there.some((x, i) => i && x.from < there[i - 1].to)) return null;
    const part = {};
    there.forEach((x, i) => { part[x.k] = all.slice(x.to, there[i + 1] ? cut(there[i + 1].from) : end).trim(); });
    return {part, first:there.length ? cut(there[0].from) : end};
  }
  const START_PARTS = ['Done means', 'Pauses', 'Tasks', 'Team', 'Time limit', 'Goes live', "Won't do", 'Handover', 'Unsure'];
  function factoryStartFacts(text) {
    const all = String(text || ''), end = / \(Proposal \d+\)$/.exec(all), top = /^Start '[^\n]+?'\? ~((?:[^.\n]|\.\d)+?)\. Goal: /.exec(all);
    if (!top || !end || all.split("'? ~").length !== 2 || all.split('Goal: ').length !== 2) return null;
    const got = factoryParts(all, START_PARTS, top[0].length, end.index), part = got?.part;
    if (!part || START_PARTS.slice(0, 6).some(k => !(k in part))) return null;
    const head = top[1].split(' · '), goal = all.slice(top[0].length, got.first);
    const usd = head.map(x => /^AI cost about \$([0-9.]+)$/.exec(x)?.[1]).find(Boolean), you = head.map(x => /^you're needed for ~(.+)$/.exec(x)?.[1]).find(Boolean);
    const long = t => t.replace(/(\d+) h\b/, (_, n) => n + (n === '1' ? ' hour' : ' hours')).replace(/(\d+) min\b/, (_, n) => n + (n === '1' ? ' minute' : ' minutes'));
    const items = t => t.split('; ').filter(Boolean), up = t => t.charAt(0).toUpperCase() + t.slice(1);
    // a pause comes when the work of its stage is there to look at; the last one is before it goes live
    const stops = part.Pauses.split(', ').filter(Boolean).map(x => x === 'ship' ? 'before it goes live' : 'after ' + x);
    const asks = stops.length > 1 ? stops.slice(0, -1).join(', ') + ' and ' + stops.at(-1) : stops[0] || 'not during the run';
    const wont = items(part["Won't do"] || ''), no = wont.length && wont.every(x => /^No \S/.test(x));
    const rows = [['Takes', [['About ' + long(head[0]), usd ? 'about $' + usd : '', you ? long(you) + ' of you' : ''].filter(Boolean).join(', ')]],
      ['Goal', [goal]], ['Done when', items(part['Done means'])], ['Asks you', [up(asks)]]];
    if (wont.length) rows.push(['Not included', no ? [up(wont.map(x => x.slice(3)).join(', '))] : wont]);
    if (part.Handover) rows.push(['Goes to another workspace', items(part.Handover)]);
    if (part.Unsure) rows.push(['Unsure', items(part.Unsure)]);
    const more = [['Tasks', items(part.Tasks)], ['Team', part.Team.split(', ')], ['Time limit', [long(part['Time limit'])]], ['Goes live', [part['Goes live']]]];
    return {title:'Start this order?', rows, more};
  }
  /* Its buttons as drawn (owner, 16 Nov): Not now, Change it, Start, Start last; each sends Factory's own option word. */
  const FACTORY_START_ORDER = ['Not now', 'Edit', 'Start'], FACTORY_START_LABEL = {Edit: 'Change it'};
  function factoryStartOptions(options) {
    const opts = arr(options);
    return opts.slice().sort((a, b) => (FACTORY_START_ORDER.indexOf(a) + 1 || 99) - (FACTORY_START_ORDER.indexOf(b) + 1 || 99))
      .map(o => ({answer: o, label: FACTORY_START_LABEL[o] || o}));
  }

  /* The question of a stop as a short list (ORCH-6916): {title, warn, rows}; null, as above, when its text cannot be cut for
     sure. One thing to decide is the title itself; several are the first row, each with its own note. */
  const STOP_PARTS = ['Ship it', 'Undo', 'Checked', 'Not checked', 'Changed during run'], NO_UNDO = "can't be undone";
  function factoryStopFacts(text) {
    const all = String(text || ''), end = / \(Stop \d+\)$/.exec(all), top = /^Stop at ([^.\n]+)\. Decide: /.exec(all);
    const got = top && end && all.split('Decide: ').length === 2 ? factoryParts(all, STOP_PARTS, top[0].length, end.index) : null;
    // what Ship it does stands at the last stop only, always with its Undo: elsewhere these are a title's own words
    if (!got || ('Ship it' in got.part) !== ('Undo' in got.part) || ('Ship it' in got.part && top[1] !== 'ship')) return null;
    const {part} = got, up = t => t.charAt(0).toUpperCase() + t.slice(1), list = t => t.split('; ').filter(Boolean);
    const items = list(all.slice(top[0].length, got.first)).map(x => {
      const m = / \(((?:your call|can't be undone|suggested: [^(),]+)(?:, suggested: [^(),]+)?)\)$/.exec(x);
      return {all:x, name:m ? x.slice(0, m.index) : x, notes:m ? m[1].split(', ') : []};
    });
    if (!items.length || items.some(x => / \((?:taste|routine|cant-undo)\b[^()]*\)$/.test(x.all))) return null;  // asked by an earlier release, in its own tags
    const lost = items.filter(x => x.notes.includes(NO_UNDO)).length, one = items.length === 1 ? items[0] : null, rows = [];
    if (all.split(NO_UNDO).length - 1 !== lost) return null;  // said somewhere else too: never left out of the warning
    if (one) {
      const said = one.notes.filter(x => x !== NO_UNDO).join(', ');
      if (top[1] !== 'ship') rows.push(['Step', [up(top[1])]]);
      if (said) rows.push(['Note', [up(said)]]);
    } else rows.push(['Decide', items.map(x => x.all)]);
    for (const k of STOP_PARTS) if (part[k]) {
      const lines = k === 'Ship it' || k === 'Undo' ? [part[k]] : list(part[k]);
      // a few single words stand in one line
      rows.push([k, lines.length > 1 && lines.every(x => x.length <= 24 && !x.includes(',')) ? [lines.join(', ')] : lines]);
    }
    return {title:one ? one.name + (/[.?!…]$/.test(one.name) ? '' : '?') : top[1] === 'ship' ? 'Put it live?' : 'Check at ' + up(top[1]),
      warn:!lost ? '' : lost === items.length ? 'This cannot be undone.' : 'Part of this cannot be undone.', rows, asks:true};
  }
  /* ORCH-6916: Send back at a stop asks what should change. The words go out behind "Send back: ", so words like "ship it"
     are never taken for that button; Factory hands the helper only the words (flow.SENT_BACK). */
  function factoryStopOptions(options) {
    return arr(options).map(o => o.text === 'Send back' ? {...o, ask:{label:'What should change? You can leave it empty.', prefix:'Send back: '}} : o);
  }

  /* The line under an agent's "waiting" chip, in plain words: no command text, a login named as signing in. */
  function plainWhy(why, label) {
    const w = String(why || '');
    if (/wants a login|log in to|login method/i.test(w)) return (label || 'The helper') + ' needs you to sign in';
    return plainNames(w).replace(/\s*(Open the live session[^:]*:\s*)?orch run attach\s+\S+/gi, '').replace(/\s+/g, ' ').trim().replace(/[.:]$/, '');
  }

  /* The sentence to show for a refused answer (R8.4). orch's server answers a plain sentence; anything else (an empty
     answer, a web page of a proxy in between, a program's trace) is never shown: one plain sentence by kind instead.
     `status` 0 = no answer. A JSON answer passes unchanged (a page that reads it, e.g. Review, parses it itself). */
  const FAIL_OFFLINE = 'orch did not answer. Try again in a moment.';
  const FAIL_REFUSED = 'That did not work. Try again.';
  function answerText(status, body, fallback) {
    const s = String(body == null ? '' : body).trim();
    const raw = !s || /^</.test(s) || /<\/?(html|head|body|title|h1|pre|center)\b/i.test(s) || /Traceback \(most recent call last\)|^\s*File "/m.test(s)
      || /^(TypeError|SyntaxError|NetworkError|Failed to fetch|Load failed)\b/i.test(s);
    if (!raw) return s;
    return fallback || (!status || status >= 500 ? FAIL_OFFLINE : FAIL_REFUSED);
  }

  /* One line of the question a ticket waits on (the first open one), for under its title; '' when none. */
  function questionPreview(ticket) {
    const q = arr(ticket && ticket.questions).find(x => x && x.answer == null && x.text);
    const text = q ? String(q.text).replace(/\s+/g, ' ').trim() : '';
    // never cut through a link: half of one opens nowhere (ORCH-6867)
    return text.length > 90 ? (/\s/.test(text[89]) ? text.slice(0, 89) : text.slice(0, 89).replace(/\s?https?:\/\/\S*$/, '')) + '…' : text;
  }

  /* When a ticket was finished: the history entry that marked it done, else done_at, else the last change. Every page
     (Home, Tickets, the board, the ticket) takes the day and time from here, so one ticket never has two dates (ORCH-184). */
  /* "Linked c2 to Done when" names the Done when line, not a move to Done (ORCH-5010). */
  function doneAt(ticket) {
    const t = ticket || {}, event = arr(t.history).slice().reverse().find(e => e && (e.kind === 'done' || /(?:->|to) done\b(?! when\b)|^Done\b/i.test(e.text || '')));
    return (event && event.at) || t.done_at || t.completed_at || t.updated_at || '';
  }

  /* When a ticket's question was asked: the time Home shows for it (the oldest open row of that ticket), else the last
     change. Home, Tickets and the ticket page say the same wait (ORCH-184). */
  function askedAt(ticket, rows) {
    const id = ticket && ticket.id, times = arr(rows).filter(r => r && r.ticket === id && Number.isFinite(Date.parse(r.since))).map(r => Date.parse(r.since));
    return times.length ? new Date(Math.min(...times)).toISOString() : (ticket && ticket.updated_at) || '';
  }

  /* One state per ticket: a ticket the agent cannot go on with (live state attention) is Waiting, never Working. */
  function shownStatus(ticket, run) {
    const t = ticket || {}, live = run && run.claim && run.claim.live;
    return t.status === 'active' && live && live.state === 'attention' ? 'waiting' : t.status;
  }

  /* True while the yellow "Needs you" chip shows (an open question, or the agent needs you): the plain
     Waiting status chip is then left out, so the ticket shows one chip. */
  function showsAnswerChip(ticket, run) {
    const t = ticket || {}, live = run && run.claim && run.claim.live;
    return arr(t.questions).some(q => q && q.answer == null) || !!(live && live.state === 'attention');
  }

  /* Tickets tab tree: parents with their children (N of M done), children beyond 3 collapsed, a child whose parent is
     missing is shown as a top-level ticket. Input order is kept. */
  function treeRows(tickets) {
    const all = arr(tickets), byId = new Map(all.map(t => [t.id, t]));
    const byKey = new Map(all.filter(t => t.key).map(t => [String(t.key).toLowerCase(), t.id]));
    // `parent` is a ticket id, but real data may carry the key ("PIL-2"): both name the same parent
    const pid = t => t.parent && (byId.has(t.parent) ? t.parent : byKey.get(String(t.parent).toLowerCase())) || null;
    const kids = new Map();
    for (const t of all) if (pid(t) && pid(t) !== t.id) {
      if (!kids.has(pid(t))) kids.set(pid(t), []);
      kids.get(pid(t)).push(t);
    }
    // Children in the order they were made (the order of the work), not the order the page lists tickets.
    const made = t => Date.parse(t.created_at) || 0;
    for (const list of kids.values()) list.sort((a, b) => made(a) - made(b) || String(a.id).localeCompare(String(b.id)));
    const seen = new Set(), out = [];
    const walk = (t, depth, idx) => {
      if (seen.has(t.id)) return;
      seen.add(t.id);
      const ch = kids.get(t.id) || [];
      const done = ch.filter(c => c.status === 'done').length;
      out.push({ticket: t, depth, children: ch.length, done, parentMissing: !!t.parent && !pid(t), late: depth > 0 && idx >= 3});
      ch.forEach((c, i) => walk(c, depth + 1, i));
    };
    for (const t of all) if (!pid(t) || pid(t) === t.id) walk(t, 0, 0);
    for (const t of all) walk(t, 0, 0);  // a parent cycle still shows its tickets
    return out;
  }

  /* What helpers need (ORCH-45; look and words chosen by the owner on ORCH-43): the last check of every tool login,
     connection and key (state.logins = orch.health.last). States: works | soon | renew | unreachable | unchecked (a
     connection the helper tool did not test: listed with a plain chip, never a warning, ORCH-3154). */
  const NEED_KINDS = ['login', 'connection', 'key', 'tool'];
  const needKind = item => NEED_KINDS.includes(item && item.kind) ? item.kind : 'login';
  /* "GitHub login", "Company wiki connection", "Payments key" (a label that already ends in its kind keeps it). */
  function needName(item) {
    const label = String((item && (item.label || item.name)) || '').trim(), kind = needKind(item);
    return label.toLowerCase() === kind || label.toLowerCase().endsWith(' ' + kind) ? label : (label + ' ' + kind).trim();
  }
  /* The name in the list: a login says so ("GitHub login"); a connection or key shows its own name, the kind is below. */
  const needListName = item => needKind(item) === 'login' ? needName(item) : String((item && (item.label || item.name)) || '').trim();
  const needKindWord = item => ({login:'Login', connection:'Connection', key:'Key', tool:'Tool'})[needKind(item)];
  /* A workspace check file that waits for the person (#1549): new or changed, with what it runs and its content hash. */
  const needApprove = item => !!item && ['new', 'changed'].includes(item.approve) && typeof item.runs === 'string' && /^[0-9a-f]{32}$/.test(item.hash || '');
  const LONG_DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const LONG_MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const endOf = item => { const d = item && item.ends_at ? new Date(item.ends_at) : null; return d && !isNaN(d) ? d : null; };
  /* "Monday 16 November at 22:24" (local time), '' without an end time. */
  function needEnds(item) {
    const d = endOf(item);
    return d ? LONG_DAYS[d.getDay()] + ' ' + d.getDate() + ' ' + LONG_MONTHS[d.getMonth()] + ' at ' + dueClock(d) : '';
  }
  /* A login that fails and never passed its check here (ORCH-3402, core health.never_signed_in): "Not signed in yet",
     never "stopped working" or "Needs renewing". A row from before has no `worked` and keeps the old words. */
  const needNever = item => !!item && item.state === 'renew' && needKind(item) === 'login' && item.worked === false;
  /* The state chip: {word, tone} with the kit badge tone. */
  function needState(item) {
    const d = endOf(item), short = d ? ' · ' + DUE_DAYS[d.getDay()] + ' ' + d.getDate() + ' ' + DUE_MONTHS[d.getMonth()] : '';
    const s = item && item.state;
    if (item && ['new', 'changed'].includes(item.approve)) return {word:'Not allowed yet', tone:'needs'};
    if (item && item.approve === 'broken') return {word:'Cannot be read', tone:'error'};
    if (s === 'unchecked') return {word:'Not checked', tone:''};
    if (needNever(item)) return {word:'Not signed in yet', tone:'needs'};
    return s === 'works' ? {word:'✓ Works', tone:'done'} : s === 'soon' ? {word:'Runs out soon' + short, tone:'needs'}
      : s === 'renew' ? {word:'Needs renewing', tone:'error'} : {word:'Cannot be reached', tone:'error'};
  }
  /* What the red banner says after the name: "… waits for you to allow it", "… cannot be reached", "… stopped working". */
  const needStoppedWord = item => needApprove(item) ? ' waits for you to allow it' : item && item.approve === 'broken' ? ' cannot be read'
    : item && item.state === 'unreachable' ? ' cannot be reached' : ' stopped working';
  const needStopsWord = n => n ? 'Stops ' + n + (n === 1 ? ' ticket' : ' tickets') : '';
  /* Terminal commands a helper wrote in backticks in a question (ORCH-218: "Sign in again with `az login`"): at most two,
     each a tool name and at least one more word in plain characters, so a quoted name or `c1` is never one. */
  const questionCommands = text => [...new Set([...String(text || '').matchAll(/`([^`\n]{3,120})`/g)].map(m => m[1].trim())
    .filter(c => /^[a-z][a-z0-9._-]{0,31}( [A-Za-z0-9._:=\/@,'"+-]+)+$/.test(c)))].slice(0, 2);
  /* The question as shown: the backticks around those commands dropped (the command itself stays in the words). */
  const questionWords = text => { const cmds = questionCommands(text); return cmds.reduce((t, c) => t.split('`' + c + '`').join(c), String(text ?? '')); };
  /* The whole red-banner sentence: "Azure is not signed in yet." or "The Azure login stopped working." */
  const needStoppedLine = item => needNever(item) ? String(item.label || item.name || '').trim() + ' is not signed in yet.' : 'The ' + needName(item) + needStoppedWord(item) + '.';
  const needOwnStep = item => item && item.state !== 'works' && !item.renew && !item.key && !needApprove(item);
  /* The terminal command that signs in again (ORCH-218: 'az login'), shown with a Copy button under the words. */
  const needSignIn = item => needOwnStep(item) && typeof item.sign_in === 'string' && /^[A-Za-z0-9][A-Za-z0-9 ._:=\/@,'"+-]{0,119}$/.test(item.sign_in) ? item.sign_in : '';
  /* What the person does to renew when orch cannot start it (ORCH-48): the check's own plain step, else the lead line of
     its sign-in command; none when a Renew or Replace button is there or it works. */
  const needHow = item => !needOwnStep(item) ? '' : typeof item.how === 'string' && item.how ? item.how : needSignIn(item) ? 'Open a terminal and run:' : '';
  /* The same step as one sentence for a line without a Copy button ("Open a terminal and run az login."); '' when a
     Renew or Replace button does it, or there is no step. */
  const needFix = item => { const how = needHow(item), cmd = needSignIn(item); return cmd ? how.replace(/:$/, '') + ' ' + cmd + '.' : how ? how.replace(/[.:]?$/, '.') : ''; };
  /* The rows of the last check, cleaned: [{name, label, kind, state, ends_at, chosen, stops:[{id, key, title}]}]. */
  function needItems(logins) {
    return arr(logins && logins.items).filter(i => i && ['works', 'soon', 'renew', 'unreachable', 'unchecked'].includes(i.state))
      .map(i => ({...i, kind:needKind(i), stops:arr(i.stops).filter(t => t && t.id)}));
  }
  /* ORCH-3732: the one sentence for a helper tool that is not signed in, the same on Home, Chat, ticket, New ticket,
     Live and Usage ("<tool> is not signed in yet. Helpers start no new work until you sign in."), always next to the one
     Sign in action (pages/renew.js signInAction). It never names a terminal or a command. */
  const SIGN_IN_WHY = 'Helpers start no new work until you sign in.';
  // The helper tool's own failed login (the chosen one, or the named helper's), else null.
  const helperSignedOut = (logins, helper = '') => needItems(logins).find(i => i.helper && (helper ? i.helper === helper : i.chosen)
    && ['renew', 'unreachable'].includes(i.state)) || null;
  // Only a helper's own failed login blocks a start; unrelated connections do not.
  // ORCH-3743 (R7.5): it says "Your helper", never the tool's name; the sign-in window names the tool.
  function helperStartReason(logins, helper = '') {
    const item = helperSignedOut(logins, helper);
    if (needNever(item)) return 'Your helper is not signed in yet. ' + SIGN_IN_WHY;
    return item ? (item.state === 'unreachable' ? 'Your helper cannot be reached.' : 'Your helper\'s sign-in stopped working.') : '';
  }
  /* Home: what runs out soon (a row in Needs you) and what stopped working (the red banner). */
  function needWarnings(logins) {
    const items = needItems(logins);
    return {soon:items.filter(i => i.state === 'soon'), stopped:items.filter(i => i.state === 'renew' || i.state === 'unreachable')};
  }
  /* The tickets a set of items stops, each once. */
  function needTickets(items) {
    const seen = new Map();
    for (const i of arr(items)) for (const t of arr(i.stops)) if (!seen.has(t.id)) seen.set(t.id, t);
    return [...seen.values()];
  }

  /* "just now" under a minute, else "5 min ago" / "2 h ago" / "3 days ago"; "" for no date. */
  function ago(iso, nowMs) {
    const when = Date.parse(iso);
    if (Number.isNaN(when)) return '';
    const s = span(nowMs - when);
    return s === 'just now' ? s : s + ' ago';
  }
  /* When something was added, in the person's own time: "today 16:05", "yesterday 09:12", "Mon 08:00", "5 Nov 2026, 09:12". */
  function stamp(iso, nowMs) {
    const d = new Date(iso), now = new Date(nowMs);
    if (!iso || Number.isNaN(d.getTime()) || Number.isNaN(now.getTime())) return '';
    const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const diff = Math.round((day(now) - day(d)) / 86400000);
    const two = n => String(n).padStart(2, '0'), time = two(d.getHours()) + ':' + two(d.getMinutes());
    if (diff === 0) return 'today ' + time;
    if (diff === 1) return 'yesterday ' + time;
    if (diff > -7 && diff < 7) return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d.getDay()] + ' ' + time;  // same format as the kit's UI.stamp
    const month = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getMonth()];
    return d.getDate() + ' ' + month + ' ' + d.getFullYear() + ', ' + time;
  }
  /* A file proof: its title or file name, the size core saved in `text`, and when it was added ("hello.txt · 1 KB · today 16:05"). */
  function fileProofLabel(ev, nowMs) {
    const e = ev || {}, base = String(e.ref || '').split(/[\\/]/).pop();
    return [e.title || base || 'File', e.text, e.at && nowMs != null ? stamp(e.at, nowMs) : ''].filter(Boolean).join(' · ');
  }
  /* FO-14: who stands behind a proof. */
  function proofMark(ev) {
    return String((ev && ev.by) || '').startsWith('human:') ? {mark: '●', label: 'You'} : {mark: '○', label: 'Helper says'};
  }
  /* Leaving the page: every answer still in its Undo window is sent now. entries: [{state, send}]. Returns how many. */
  function flushPending(entries) {
    let n = 0;
    for (const e of arr(entries)) {
      const st = e && e.state && e.state.getState ? e.state.getState() : null;
      if (!st || st.phase !== 'pending' || typeof e.send !== 'function') continue;
      const answer = st.answer;
      e.state.reset();
      e.send(answer);
      n++;
    }
    return n;
  }
  /* A cron line in plain words for the common shapes (else the line itself): "30 7 * * *" -> "Every day at 07:30". */
  function cronHuman(value) {
    const raw = String(value == null ? '' : value).trim(), f = raw.split(/\s+/);
    if (f.length !== 5) return raw;
    // a number in its own range: a minute to 59, an hour to 23, a day of the month 1 to 31 (ORCH-5010: never "at 99:99")
    const [mi, hr, dom, mon, dow] = f, num = (x, lo = 0, hi = 59) => /^\d{1,2}$/.test(x) && +x >= lo && +x <= hi;
    const at = () => String(hr).padStart(2, '0') + ':' + String(mi).padStart(2, '0');
    const days = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
    const every = /^\*\/(\d{1,2})$/.exec(mi);
    if (every && num(every[1], 1) && hr === '*' && dom === '*' && mon === '*' && dow === '*') return +every[1] === 1 ? 'Every minute' : 'Every ' + +every[1] + ' minutes';
    if (num(mi) && hr === '*' && dom === '*' && mon === '*' && dow === '*') return 'Every hour at :' + String(mi).padStart(2, '0');
    const hours = /^\*\/(\d{1,2})$/.exec(hr), step = hours ? +hours[1] : 0;
    if (num(mi) && step && 24 % step === 0 && step < 24 && dom === '*' && mon === '*' && dow === '*') return (step === 1 ? 'Every hour' : 'Every ' + step + ' hours') + ' at :' + String(mi).padStart(2, '0');
    if (!num(mi) || !num(hr, 0, 23) || mon !== '*') return raw;
    if (dom === '*' && dow === '*') return 'Every day at ' + at();
    if (dom === '*' && dow === '1-5') return 'Weekdays at ' + at();
    if (dom === '*' && /^[0-7]$/.test(dow)) return 'Every ' + days[+dow] + ' at ' + at();
    if (num(dom, 1, 31) && dow === '*') return 'Every month on day ' + +dom + ' at ' + at();
    return raw;
  }

  /* ORCH-2581 (owner picked draft B, 30 Nov): tickets that never finish live under Ongoing on the Tickets page, not
     among the work. 'repeating' = it repeats by itself (the server's `repeat`, paused or not), 'kept' = a person
     marked it Keep open, '' = work. A finished ticket (Done, Won't do) is work again: it shows with the finished ones. */
  function ongoingKind(t) {
    if (!t || ['done', 'dropped', 'superseded'].includes(t.status)) return '';
    if (t.repeat && typeof t.repeat === 'object') return 'repeating';
    return t.kept_open === true ? 'kept' : '';
  }
  /* ORCH-3737: how many tickets the Tickets page's Work list holds with no filter, the one number Home's "All N tickets"
     and the list's "Ticket · N" both show. Dropped tickets and Ongoing ones are left out (an Ongoing ticket that needs
     the person stays: `needsYou`); finished tickets count with the server's total, since older ones load on demand. */
  function workCount(rows, counts, needsYou) {
    const work = (Array.isArray(rows) ? rows : []).filter(t => t && t.status !== 'dropped' && (!ongoingKind(t) || (typeof needsYou === 'function' && needsYou(t))));
    const done = work.filter(t => t.status === 'done').length, all = Number(counts?.by_status?.done);
    return work.length - done + (counts?.by_status && Number.isFinite(all) ? Math.max(done, all) : done);
  }
  /* The one line an Ongoing ticket shows: "Next today 07:25 · every 5 minutes", "Paused" or "Kept open". The next run
     comes first, so a short card or phone row that cuts the line keeps it. */
  function ongoingLine(t, stampFn) {
    const kind = ongoingKind(t);
    if (kind === 'kept') return 'Kept open';
    if (kind !== 'repeating') return '';
    const rep = t.repeat;
    if (rep.paused === true) return 'Paused';
    const every = rep.cron ? cronHuman(rep.cron) : '';
    const next = typeof rep.next_run !== 'string' ? '' : typeof stampFn === 'function' ? stampFn(rep.next_run) : stamp(rep.next_run, Date.now());
    const often = every ? every.charAt(0).toLowerCase() + every.slice(1) : '';
    return next ? 'Next ' + next + (often ? ' · ' + often : '') : every || 'Repeats';
  }

  /* A text from the phone, as the workspace wrote it into the history (relay `_describe`), split into parts the page can
     show: {head, text, parts:[{type:'voice'|'photo'|'sound'|'file'|'location'|'feedback'|'pin'|'note', ...}]}.
     Files are only trusted when they sit in this ticket's files folder. */
  // ORCH-4701: a chat line that came from a paired phone. Both marks together: how it came in (via) and the relay's own
  // author, which the core accepts only with the relay's proof. A helper can set via for its own command and a workspace
  // picks its own name, so neither alone makes a line the person's.
  const fromPhone = e => !!e && e.via === 'phone' && /^agent:relay from ph_[A-Za-z0-9_-]+$/.test(String(e.by || ''));
  function phoneParts(text, tid) {
    const lines = String(text ?? '').split('\n');
    const first = /^From ([^:]{1,100}): (.*)$/.exec(lines[0] || '');
    if (!first) return null;
    const folder = '.orch/tickets/' + tid + '/files/';
    const out = {who: first[1], text: '', parts: []};
    const fileOf = rel => rel.startsWith(folder) && !rel.slice(folder.length).includes('..') && rel.length < 300 ? rel.slice(folder.length) : null;
    let m;
    for (const [i, raw] of [first[2], ...lines.slice(1)].entries()) {
      const line = raw.trimEnd();
      if (!line.trim()) continue;
      if ((m = /^Voice message \(([^)]*)\): "([\s\S]*)"$/.exec(line))) out.parts.push({type:'voice', lang:m[1], transcript:m[2]});
      else if (/^Voice message \(nothing could be understood\)$/.test(line)) out.parts.push({type:'voice', lang:'', transcript:''});
      else if ((m = /^(Photo|Voice recording|File): (\.orch\/\S.*)$/.exec(line)) && fileOf(m[2])) {
        const name = fileOf(m[2]);
        out.parts.push({type:m[1] === 'Photo' ? 'photo' : m[1] === 'Voice recording' ? 'sound' : 'file', name});
      } else if ((m = /^(Photo|Voice recording|File)(?: .*)?: could not be downloaded\.$/.exec(line)) || line === 'A file could not be saved.') out.parts.push({type:'note', text:'A file could not be loaded.'});
      else if ((m = /^Location: (-?[\d.]+), (-?[\d.]+)(?: \((.*)\))? - (https:\/\/maps\.apple\.com\/\?\S+)$/.exec(line))) out.parts.push({type:'location', lat:m[1], lon:m[2], label:m[3] || '', url:m[4]});
      else if ((m = /^Feedback on (.*?)(?: \(([A-Za-z0-9._:-]{1,12})\))?: (?:(\u{1F44D}) Looks good|changes wanted)$/u.exec(line))) out.parts.push({type:'feedback', title:m[1], rev:m[2] || '', approve:!!m[3]});
      else if ((m = /^ {2}(\d+|-)\. (.*)$/.exec(line))) {
        const w = /^(".*?"(?=: |$)|the page|page \d+|a page|the picture[^:]*)(?:: (.*))?$/.exec(m[2]);
        out.parts.push({type:'pin', n:m[1], where:w ? w[1] : '', said:w ? w[2] || '' : m[2]});
      } else if (/^ {2}\(\+\d+ more .* not shown\)$/.test(line) || /^\(Phone message /.test(line) || /^ {2}\(the rest is not shown\)$/.test(line)) continue;
      else if (i === 0) out.text = line === '(empty)' ? '' : line;  // the words the person typed
      else out.parts.push({type:'note', text:line.trim()});
    }
    return out;
  }

  // Narrow board: which column opens first, and the quiet label of a column chip.
  function firstColumnWithTickets(counts) {
    const keys = Object.keys(counts || {});
    return keys.find(k => counts[k] > 0) || keys[0] || '';
  }
  /* Watch live and Stop exist only while a helper is at work: a ticket waiting for the person's check (or finished)
     has nothing to watch or stop, even when its live session is still open. */
  // The ticket page's line for a helper that works without a screen (ORCH-2391): why, and what to do (R8.4).
  // The core says why on the run (no_live); words that fit from any computer, never "this computer" (R4.1a).
  // One line per reason core keeps on the run (runs.NO_LIVE, r-1128-1616-ws): Focus puts it above the helper's log.
  const NO_LIVE_WORDS = {
    // ORCH-2503: since ORCH-2483 Windows has a live terminal; only a Windows before 10 version 1809 (no pseudo
    // console) and runs started before that still carry this reason.
    'windows': 'This Windows has no live terminal (it needs Windows 10 version 1809 or later), so the helper works one step at a time.',
    'no-tmux': 'No live terminal because tmux is not installed; install it (on a Mac: brew install tmux) and start the helper again.',
    'agent': 'This tool works one step at a time, so it has no live terminal.',
    'api-key': 'A helper on an API key works one step at a time, so it has no live terminal.',
    'retry': 'The live terminal did not take the last message, so the helper works one step at a time now.',
    'scheduled': 'The automation started this helper to work one step at a time, so it has no live terminal.',
    'asked': 'This start asked for one step at a time, so there is no live terminal.',
    'prepare': 'Preparing the ticket runs in one step, with no live terminal.',
  };
  const noLiveWhy = why => (typeof why === 'string' && Object.prototype.hasOwnProperty.call(NO_LIVE_WORDS, why) ? NO_LIVE_WORDS[why] : '');
  const backgroundWhy = claim => noLiveWhy(claim && claim.no_live)
    || 'The helper works in the background; its screen is not shown here.';
  const helperAlive = (ticket, run) => !!run && run.running === true && !['review', 'done'].includes(ticket && ticket.status);
  const needsYou = n => n + (n === 1 ? ' needs you' : ' need you');  // same words as the phone
  const columnChipLabel = (label, n) => n > 0 ? label + ' ' + n : label;
  // ORCH-58: the short ticket number people talk in (ORCH-58) goes before the title wherever a ticket shows.
  // `make` is the page's element maker h(); the result is [<span class="key">ORCH-58</span>, ' '] or null.
  const ticketKey = t => t && typeof t.key === 'string' ? t.key.trim() : '';
  const keyTag = (t, make) => { const k = ticketKey(t); return k ? [make('span', {className:'key'}, k), ' '] : null; };
  // ORCH-906 (owner picked it, 20 Nov): an epic or a release says so wherever the ticket shows, not only on its board
  // card. `make` is the page's h(); the result is [' ', <span class="chip kind">Epic</span>] or null for a plain ticket.
  const kindWord = t => t && t.release ? 'Release' : t && t.epic ? 'Epic' : '';
  const kindTag = (t, make) => { const w = kindWord(t); return w ? [' ', make('span', {className:'chip kind', 'data-key':'kind-' + w.toLowerCase()}, w)] : null; };
  // "x of y tasks": one pattern for every task counter (owner, 17 Nov: the to-do lines are "tasks" everywhere).
  const stepsText = (done, total) => (Number(done) || 0) + ' of ' + (Number(total) || 0) + (Number(total) === 1 ? ' task' : ' tasks');
  // Topbar freshness: when /api/state last answered. Under a minute is "just now".
  function updatedText(at, nowMs) {
    const t = typeof at === 'number' ? at : Date.parse(at);
    if (!Number.isFinite(t)) return '';
    const min = Math.floor(Math.max(0, (Number(nowMs) || Date.now()) - t) / 60000);
    if (min < 1) return 'Updated just now';
    if (min < 60) return 'Updated ' + min + ' min ago';
    const hours = Math.floor(min / 60);
    return hours < 24 ? 'Updated ' + hours + (hours === 1 ? ' hour ago' : ' hours ago') : 'Updated ' + Math.floor(hours / 24) + (hours < 48 ? ' day ago' : ' days ago');
  }

  // ORCH-189 manager view. Helper time and money at list price: "1 h 40 min · $3.10"; "" without any.
  function durationWords(seconds) {
    const n = Number(seconds) || 0, m = Math.round(n / 60);
    if (n <= 0) return '';
    if (m < 1) return 'under 1 min';
    return m >= 60 ? Math.floor(m / 60) + ' h' + (m % 60 ? ' ' + (m % 60) + ' min' : '') : m + ' min';
  }
  // ORCH-4920, ORCH-5734: the one line of Home and Review about results whose pull request is on its way in (in the
  // merge queue, being repaired for it, or its checks only just passed; true with no merge queue too): how many and since when
  // the longest (since: counts.needs_you.queue_since; an older core or a queue that does not say it: the number alone).
  function mergeWaitWords(n, since, nowMs = Date.now()) {
    const m = since ? Math.floor((nowMs - Date.parse(since)) / 60000) : NaN, hours = Math.floor(m / 60);
    const long = !(m >= 1) ? '' : hours < 1 ? m + ' min' : hours < 48 ? hours + ' h' : Math.floor(hours / 24) + ' days';
    return n + (n === 1 ? ' waits' : ' wait') + ' to be merged' + (long ? ' · ' + (n === 1 ? 'for ' : 'longest ') + long : '');
  }
  const moneyWords = cost => '$' + (Number(cost) || 0).toFixed(2);
  function spendWords(spend) {
    if (!spend || typeof spend !== 'object') return '';
    const time = durationWords(spend.seconds), cost = Number(spend.cost) || 0;
    return [time, cost > 0 ? moneyWords(cost) : ''].filter(Boolean).join(' · ');
  }
  function spendTotal(items) {
    return (items || []).reduce((sum, t) => ({cost:sum.cost + (Number(t?.spend?.cost) || 0), seconds:sum.seconds + (Number(t?.spend?.seconds) || 0)}), {cost:0, seconds:0});
  }
  // The ticket page's Time · cost: the helper's first-run estimate beside what it took so far (ORCH-189).
  function costLine(t) {
    const est = t && t.estimate, parts = [];
    if (est && typeof est === 'object') {
      // ORCH-740/742: a range keeps the high end in minutes / cost and the low end in minutes_low / cost_low
      const okM = v => Number.isInteger(v) && v > 0, okC = v => typeof v === 'number' && v >= 0;
      const m = okM(est.minutes) ? (okM(est.minutes_low) && est.minutes_low < est.minutes ? durationWords(est.minutes_low * 60) + '–' : '') + durationWords(est.minutes * 60) : '';
      const c = okC(est.cost) ? (okC(est.cost_low) && est.cost_low < est.cost ? moneyWords(est.cost_low) + '–' : '') + moneyWords(est.cost) : '';
      if (m || c) parts.push('Estimate: about ' + [m, c].filter(Boolean).join(' · '));
    }
    if (!parts.length && t && !t.spend && typeof t.range === 'string' && t.range) parts.push('Before Start: ' + t.range);  // ORCH-297
    const so = spendWords(t && t.spend);
    if (so) parts.push('So far: ' + so);
    return parts.join(' — ');
  }
  // The one line above a start (UX D2, ORCH-415): the model, the ticket's estimate and what it used so far; a start is never free.
  function startCostWords(t, model) {
    const est = t && t.estimate, spent = Number(t && t.spend && t.spend.cost) || 0;
    const parts = [];
    if (est && typeof est.cost === 'number' && est.cost >= 0.005) parts.push('estimate about ' + moneyWords(est.cost));
    else if (!spent && t && typeof t.range === 'string' && t.range) parts.push(t.range);  // before the first start (ORCH-297)
    if (spent >= 0.005) parts.push(moneyWords(spent) + ' used so far');
    const money = parts.length ? parts.join(', ') : 'a start uses paid helper time';
    return model ? 'On ' + model + ' · ' + money : money.charAt(0).toUpperCase() + money.slice(1);
  }
  // The one line under a stuck ticket (the core's reason; a stuck helper says its own words).
  function stuckWords(t, nowMs = Date.now()) {
    const why = t && t.stuck;
    if (why === 'question') {
      const open = (t.questions || []).filter(q => q && q.answer == null && !q.taken_back).map(q => Date.parse(q.asked_at || q.sent_at || q.at)).filter(Number.isFinite);
      const days = open.length ? Math.floor((nowMs - Math.min(...open)) / 86400000) : 1;
      return 'Question waits ' + (days <= 1 ? '1 day' : days + ' days');
    }
    if (why === 'quiet') {
      const at = Date.parse(t.quiet_since || '');
      return Number.isFinite(at) ? 'Quiet for ' + Math.floor((nowMs - at) / 3600000) + ' h' : 'Quiet for a day';
    }
    if (why === 'overdue') return 'Past its due date';
    return '';
  }
  // This week = Monday 00:00 to Sunday 23:59 local. A ticket is "this week" when it is due by Sunday and not
  // finished, works now, or finished since Monday.
  function weekStart(nowMs = Date.now()) {
    const d = new Date(nowMs); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() - ((d.getDay() + 6) % 7)); return d.getTime();
  }
  function inThisWeek(t, status, nowMs = Date.now()) {
    const start = weekStart(nowMs), end = start + 7 * 86400000;
    if (status === 'active') return true;
    if (status === 'done') { const at = Date.parse(t.done_at || t.updated_at); return Number.isFinite(at) && at >= start; }
    if (status === 'dropped' || !t.due) return false;
    const due = /T/.test(t.due) ? new Date(t.due).getTime() : new Date(t.due + 'T00:00').getTime();
    return Number.isFinite(due) && due < end;
  }
  /* ORCH-1081 (owner picked draft C): the Tickets calendar. Weeks as rows (Mon-Fri plus one Weekend cell), late
     tickets leave their day for one Late list, a day with 5 or more tickets shows 3 and "+N more". Days are local
     "YYYY-MM-DD" strings: a due "2026-11-20T18:30" is local wall time and lands on the 20th. `due` counts, and a
     Waiting ticket without one sits on the day it waits until (never late: it has no due date). */
  const CAL_DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const CAL_DOW_LONG = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  const CAL_MONTHS_LONG = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const calDate = s => { const [y, m, d] = String(s).split('-').map(Number); return new Date(y, m - 1, d, 12); };
  const calAdd = (s, n) => { const d = calDate(s); d.setDate(d.getDate() + n); return dueKey(d); };
  const calDow = s => (calDate(s).getDay() + 6) % 7;
  const calMonday = s => calAdd(s, -calDow(s));
  const calOkDay = v => /^\d{4}-\d{2}-\d{2}$/.test(String(v || '')) && dueKey(calDate(v)) === v ? v : '';
  const calDayOf = due => { const m = /^(\d{4}-\d{2}-\d{2})(?:T([01]\d|2[0-3]):[0-5]\d)?$/.exec(String(due || '')); return m && calOkDay(m[1]) ? m[1] : ''; };  // a broken time (T99:99) is not on the calendar
  const calTime = due => { const m = /T((?:[01]\d|2[0-3]):[0-5]\d)$/.exec(String(due || '')); return m ? m[1] : ''; };
  /* ORCH-4346: where a ticket sits on the calendar: its due date, else the time a Waiting ticket waits until (its
     wake time, as local "YYYY-MM-DDTHH:MM"). `status` is the status as shown. '' = not on the calendar. */
  const calWake = (t, status) => {
    const w = (t && t.waiting_on) || {};
    if ((status || (t && t.status)) !== 'waiting' || w.kind !== 'time' || !w.until) return '';
    const at = new Date(w.until);
    return Number.isFinite(at.getTime()) ? dueKey(at) + 'T' + String(at.getHours()).padStart(2, '0') + ':' + String(at.getMinutes()).padStart(2, '0') : '';
  };
  // ORCH-5663: the wake time of a ticket on the calendar has passed (the wait line then reads "Due now", ORCH-2523)
  const calWakeDue = (t, status, now = Date.now()) => !!calWake(t, status) && Date.parse(t.waiting_on.until) <= now;
  const calAt = (t, status) => calDayOf(t && t.due) ? t.due : calWake(t, status);
  const calNum = s => calDate(s).getDate();
  const calDayShort = s => CAL_DOW[calDow(s)] + ' ' + calNum(s) + ' ' + DUE_MONTHS[calDate(s).getMonth()];
  const calDayLong = s => CAL_DOW_LONG[calDow(s)] + ' ' + calNum(s) + ' ' + CAL_MONTHS_LONG[calDate(s).getMonth()];
  // "16 – 22 Nov", "26 Oct – 1 Nov"
  const calRange = mon => { const a = calDate(mon), b = calDate(calAdd(mon, 6)); return a.getDate() + (a.getMonth() === b.getMonth() ? '' : ' ' + DUE_MONTHS[a.getMonth()]) + ' – ' + b.getDate() + ' ' + DUE_MONTHS[b.getMonth()]; };
  // The weeks (their Mondays) that hold a day of the month of `day`.
  const calMonthWeeks = day => { const first = day.slice(0, 8) + '01', out = []; for (let m = calMonday(first); m.slice(0, 7) <= first.slice(0, 7); m = calAdd(m, 7)) out.push(m); return out; };
  // One rule for a full day everywhere: from five tickets on, three show and the rest sit behind "+N more".
  const calCut = list => list.length > 4 ? list.slice(0, 3) : list;
  const calTitle = (mode, day) => { if (mode === 'week') { const mon = calMonday(day); return calRange(mon) + ' ' + calDate(calAdd(mon, 6)).getFullYear(); } return CAL_MONTHS_LONG[calDate(day).getMonth()] + ' ' + calDate(day).getFullYear(); };
  // Previous / next: a week or a month; a month that holds today opens on today.
  function calStep(mode, day, dir, today) {
    if (mode === 'week') return calAdd(day, 7 * dir);
    const d = calDate(day.slice(0, 8) + '01'); d.setMonth(d.getMonth() + dir);
    const next = dueKey(d);
    return today && next.slice(0, 7) === today.slice(0, 7) ? today : next;
  }
  /* What the calendar shows. `items`: the tickets after the page's filters. o.now (Date), o.mode 'month'|'week',
     o.day (a day of the shown month or week, '' = today), o.statusOf(t) the status as shown. */
  function calendarPlan(items, o = {}) {
    const now = o.now || new Date(), today = dueKey(now), thisMon = calMonday(today), mode = o.mode === 'week' ? 'week' : 'month';
    const day = calOkDay(o.day) || today, statusOf = o.statusOf || (t => t.status);
    const late = t => dueLate(t.due, statusOf(t), now), done = t => statusOf(t) === 'done';
    const at = t => calAt(t, statusOf(t));
    const order = (a, b) => done(a) - done(b) || (calTime(at(a)) || '99').localeCompare(calTime(at(b)) || '99') ||
      String(a.key || a.id || '').localeCompare(String(b.key || b.id || ''), 'en', {numeric:true});
    const dated = arr(items).filter(t => calDayOf(at(t))), byDay = new Map();
    for (const t of dated) { const d = calDayOf(at(t)); if (!byDay.has(d)) byDay.set(d, []); byDay.get(d).push(t); }
    const name = mon => mon === thisMon ? 'This week' : mon === calAdd(thisMon, 7) ? 'Next week' : mon === calAdd(thisMon, -7) ? 'Last week' : calRange(mon);
    const when = mon => mon < thisMon ? 'past' : mon === thisMon ? 'now' : mon === calAdd(thisMon, 7) ? 'next' : 'later';
    const weeks = (mode === 'week' ? [calMonday(day)] : calMonthWeeks(day)).map(mon => {
      const days = Array.from({length:7}, (_, i) => calAdd(mon, i)), all = days.flatMap(d => byDay.get(d) || []);
      const nLate = all.filter(late).length, nDone = all.filter(done).length, nOpen = all.length - nLate - nDone;
      return {mon, when:when(mon), name:name(mon), range:calRange(mon),
        counts:[nLate && nLate + ' late', nOpen && nOpen + ' open', nDone && nDone + ' done'].filter(Boolean).join(', ') || 'Nothing due',
        days:days.map(d => ({day:d, today:d === today, all:(byDay.get(d) || []).length, items:(byDay.get(d) || []).filter(t => !late(t)).sort(order)}))};
    });
    const lateList = dated.filter(late).sort((a, b) => String(a.due).localeCompare(String(b.due)) || order(a, b));
    return {mode, day, today, title:calTitle(mode, day), weeks, late:lateList, noDue:arr(items).filter(t => !done(t) && !calDayOf(at(t))).length};
  }
  const calendar = {plan:calendarPlan, at:calAt, wake:calWake, wakeDue:calWakeDue, cut:calCut, step:calStep, title:calTitle, dayOf:calDayOf, time:calTime, okDay:calOkDay, monday:calMonday, add:calAdd,
    dow:calDow, num:calNum, dayShort:calDayShort, dayLong:calDayLong, range:calRange, DOW:CAL_DOW};
  // ORCH-517: a poll that held a recent revision gets only what changed (state_delta.py). Returns the new state,
  // or null when the delta does not fit the state held (the caller then fetches the whole state). Unchanged
  // tickets stay the same objects.
  function applyStateDelta(state, d) {
    if (!state || !d || d.delta !== true || !state.rev || d.base !== state.rev || !Array.isArray(d.keys)) return null;
    const next = {};
    for (const k of d.keys) next[k] = Object.prototype.hasOwnProperty.call(d.set || {}, k) ? d.set[k] : state[k];
    // ORCH-524: a top-level object (runs, settings) as only its changed entries and fields
    for (const [k, p] of Object.entries(d.patch && typeof d.patch === 'object' ? d.patch : {})) {
      const old = state[k];
      if (!d.keys.includes(k) || !old || typeof old !== 'object' || Array.isArray(old) || !p || typeof p !== 'object') return null;
      const v = {...old};
      for (const sk of arr(p.drop)) delete v[sk];
      Object.assign(v, p.set && typeof p.set === 'object' ? p.set : {});
      for (const [sk, f] of Object.entries(p.fields && typeof p.fields === 'object' ? p.fields : {})) {
        const o = v[sk];
        if (!o || typeof o !== 'object' || Array.isArray(o) || !f || typeof f !== 'object') return null;
        v[sk] = {...o, ...f};
      }
      next[k] = v;
    }
    const byId = new Map(arr(state.tickets).map(t => [t && t.id, t]));
    for (const id of arr(d.remove)) byId.delete(id);
    for (const row of arr(d.upsert)) {
      if (!row || typeof row.id !== 'string') return null;
      const old = byId.get(row.id);
      const t = old ? {...old, ...row} : {...row};
      const append = row['~append'] && typeof row['~append'] === 'object' ? row['~append'] : {};
      for (const k of Object.keys(append)) {
        if (!old || !Array.isArray(old[k])) return null;
        t[k] = [...old[k], ...arr(append[k])];
      }
      for (const k of arr(row['~drop'])) delete t[k];
      delete t['~drop']; delete t['~append'];
      byId.set(row.id, t);
    }
    const held = arr(state.tickets).map(t => t && t.id);
    let order = held.filter(id => byId.has(id));
    if (Array.isArray(d.order)) {  // ORCH-524: pieces of the held order ([start, count]) and single ids
      order = [];
      for (const part of d.order) {
        if (typeof part === 'string') { order.push(part); continue; }
        if (!Array.isArray(part) || part.length !== 2 || !Number.isInteger(part[0]) || !Number.isInteger(part[1]) || part[0] < 0 || part[1] < 1 || part[0] + part[1] > held.length) return null;
        for (let i = part[0]; i < part[0] + part[1]; i++) order.push(held[i]);
      }
    }
    if (order.length !== byId.size || order.some(id => !byId.has(id))) return null;
    next.tickets = order.map(id => byId.get(id));
    return next;
  }
  // E2E r12 #24: the phone bar marks ONE tab. An open side menu (More) or an open live sheet sits over the page, so its
  // tab is the marked one and the page's own tab is not; otherwise the tab of the page shown.
  // live: the live page's tab ({key, current, expanded, ...}) or null. Returns {home, tickets, review, live, more}.
  function phoneTabMarks(here, menuOpen, live) {
    const liveOpen = !!(live && live.expanded) && !menuOpen, over = !!menuOpen || liveOpen;
    const liveHere = !!(live && live.current) && !over;
    const page = k => !over && !liveHere && here === '#' + k;
    return {home: page('home'), tickets: page('tickets'), inbox: page('inbox'), review: page('review'), live: liveOpen || liveHere,
      more: !!menuOpen || (!over && !!here && !liveHere && !['#home', '#tickets', '#inbox', '#review'].includes(here))};
  }
  return {fromPhone, menuShown, menuStep, calendar, historyChange, applyStateDelta, waitWords, waitsOf, waitOf, durationWords, moneyWords, spendWords, costLine, startCostWords, spendTotal, stuckWords, weekStart, inThisWeek, ticketKey, keyTag, kindWord, kindTag, helperState, helperRows, helperShown, helpersWorking, HELPER_WORDS, dueWords, quietWords, dueLate, stepsText, updatedText, resolved, agentLabel, askerLabel, childrenOf, creationOrder, parentOf, parentChoices, laneSorted, laneReorder, plainFileName, cleanOutcome, outcome, plainNames, scrubText, relaySender, historyWho, historyView, dedupeHistory, footerState, STATUS_WORD, STATUS_ORDER, STATUS_CHOICES, MOVE_CHOICES, LANES, laneOf, laneMove, statusWord, changesAsked, columnOf, helperAlive, backgroundWhy, needsYou, needsYouCount, isNotice, isBringBack, isFactoryDraft, factoryDrafts, FACTORY_DRAFT_WORDS, uniqueNeeds, computerBusy, inNeeds, firstColumnWithTickets, columnChipLabel, phoneParts, cronHuman, ongoingKind, ongoingLine, workCount, flushPending, historyLine, winningAnswer, needAction, agentRows, serviceLinks, agentLine, startFailure, plainStartReason, plainWhy, answerText, factoryStart, factoryStartFacts, factoryStartOptions, factoryStopFacts, factoryStopOptions, questionPreview, shownStatus, personName, isOwnLine, ownerName, ageWords, listedName, setPersonNames, doneAt, askedAt, showsAnswerChip, treeRows, proofMark, fileProofLabel, stamp, ago, needName, needListName, needKindWord, needApprove, needNever, needStoppedWord, needStoppedLine, needFix, needEnds, needState, needStopsWord, needHow, needSignIn, questionCommands, questionWords, needItems, helperStartReason, helperSignedOut, SIGN_IN_WHY, needWarnings, needTickets, needsYouFrom, countsOf, stepOf, progressOf, WONT_DO, noLiveWhy, NO_LIVE_WORDS, phoneTabMarks, WAIT_LINES, WAIT_NOTE, workStopped, prOf, mergeWaitWords};
});
