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
    return 'working';
  }

  // The Tickets tab: three groups in this order; a group with nothing in it is left out. Inside a group the newest first.
  const GROUPS = [['needs', 'Needs you'], ['working', 'Working'], ['done', 'Done']];
  function ticketGroups(tickets) {
    const by = { needs: [], working: [], done: [] };
    for (const t of tickets) by[t.status === 'review' ? 'needs' : t.status].push(t);
    const at = (t) => Date.parse(t.at || 0) || 0;
    return GROUPS.map(([k, title]) => ({ key: k, title, items: by[k].slice().sort((a, b) => at(b) - at(a)) })).filter((g) => g.items.length);
  }

  // The one line under a ticket's title in the list.
  function ticketFact(t) {
    if (t.status === 'needs') return t.review ? 'a draft to look at' : 'a question for you';
    if (t.status === 'review') return 'ready for your look';
    const v = t.view || {};
    if (t.status === 'working' && typeof v.total === 'number' && v.total > 0) return 'step ' + Math.min(v.total, (v.done || 0) + 1) + ' of ' + v.total;
    if (t.status === 'done') return 'done';
    return 'working';
  }

  // The words on a ticket's status badge (one word set for list and page).
  const STATUS_WORD = { needs: 'Needs you', review: 'Review', working: 'Working', done: 'Done' };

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
    if (screen === 'tickets') return 'tickets';
    return 'chats';
  }

  // A review card's buttons (review_card kinds, message.schema.json): the yes word the workspace gave, "Ask for
  // changes" (with a comment) and, on a run card, its own fixed no word. A plain review question (Is this done?)
  // has Looks good and Ask for changes.
  function reviewButtons(card) {
    const c = card || {};
    const out = [{ verdict: 'ok', label: c.ok_label || 'Looks good', primary: true }];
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
    return (w.length === 1 ? w[0].slice(0, 1) : w[0].slice(0, 1) + w[1].slice(0, 1)).toUpperCase();
  }

  const api = { ticketStatus, ticketGroups, ticketFact, STATUS_WORD, installMode, tabOf, reviewButtons, presence, initials, FRESH_MS };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.OrchWebRules = api;
})(typeof window !== 'undefined' ? window : globalThis);
