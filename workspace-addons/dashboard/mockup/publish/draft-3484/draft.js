// ORCH-3484 drafts A, B, C: a compact Publish page with pins. Draft code, not product code.
// Pins: the product keeps them in the workspace, so the phone and every other browser see the same pins.
// Here a pin lives in memory only (data.js sets five to start with) and is gone after a reload.
(function () {
  'use strict';
  var D = window.PUBLISH_DRAFT_DATA, NOW = D.now, DAY = 86400000;
  var ITEMS = D.files.concat(D.apps);
  var root = document.getElementById('pp');
  var DRAFT = root.getAttribute('data-draft');
  var phoneQ = window.matchMedia('(max-width:720px)');
  var S = {
    q: new URLSearchParams(location.search).get('q') || '',
    kind: 'all',                       // A and C: all | file | app
    sort: 'new', dir: -1,              // new | name | ends
    tab: 'files', chip: 'all',         // B
    limit: DRAFT === 'a' ? 50 : 20,    // rows shown before "Show more" (A: at every width, B: on a phone)
    all: {}                            // C: sections shown in full
  };
  var STEP = DRAFT === 'a' ? 50 : 20, SECTION_ROWS = 6, STICKY_MAX = 6;

  // ---------- words ----------
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function words() { return S.q.toLowerCase().split(/\s+/).filter(Boolean); }
  function hl(s) {
    var w = words(); s = String(s);
    if (!w.length) return esc(s);
    var re = new RegExp('(' + w.map(function (x) { return x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }).join('|') + ')', 'ig');
    return s.split(re).map(function (p, i) { return i % 2 ? '<mark>' + esc(p) + '</mark>' : esc(p); }).join('');
  }
  function day0(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); }
  function daysLeft(it) { return it.ends ? Math.round((day0(it.ends) - day0(NOW)) / DAY) : null; }
  function endsText(it) {
    var d = daysLeft(it);
    return d === null ? 'Kept until you delete it' : d <= 0 ? 'Ends today' : d === 1 ? 'Ends tomorrow' : 'Ends in ' + d + ' days';
  }
  function isSoon(it) { var d = daysLeft(it); return d !== null && d <= 3; }
  var WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'], MO = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function p2(n) { return (n < 10 ? '0' : '') + n; }
  function whenText(it, withTime) {
    var t = it.when, time = p2(t.getHours()) + ':' + p2(t.getMinutes());
    if (day0(t) === day0(NOW)) return 'today ' + time;
    if (t.getFullYear() !== NOW.getFullYear()) return t.getDate() + ' ' + MO[t.getMonth()] + ' ' + t.getFullYear();
    return WD[t.getDay()] + ' ' + t.getDate() + ' ' + MO[t.getMonth()] + (withTime ? ' ' + time : '');
  }
  function cap(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
  var STATE = { running: 'Running', sleeping: 'Sleeping', stopped: 'Stopped' };
  var STATE_LONG = { running: 'Running', sleeping: 'Sleeping, starts on the next visit', stopped: 'Stopped' };
  var WHO = { 'private': 'Private network', anyone: 'Anyone with the link' };
  var WHO_LONG = { 'private': 'People on your private network with the link', anyone: 'Anyone with the link' };
  function hay(it) {
    return (it.type === 'file'
      ? [it.name, it.note, it.ticket, it.ticketTitle, 'file']
      : [it.name, it.kind, STATE[it.state], WHO[it.who], 'app']).join(' ').toLowerCase();
  }
  function matches(it) { var h = hay(it); return words().every(function (w) { return h.indexOf(w) >= 0; }); }
  function byId(id) { return ITEMS.filter(function (x) { return x.id === id; })[0]; }
  function sorted(list, key, dir) {
    key = key || S.sort; dir = dir || S.dir;
    return list.slice().sort(function (a, b) {
      if (key === 'ends') {
        if (!a.ends || !b.ends) return a.ends ? -1 : b.ends ? 1 : b.when - a.when;
        return (a.ends - b.ends) * dir || a.name.localeCompare(b.name);
      }
      return (b.when - a.when) * (dir < 0 ? 1 : -1);
    });
  }
  function byName(list, dir) { return list.slice().sort(function (a, b) { return a.name.localeCompare(b.name) * (dir < 0 ? 1 : -1); }); }
  function order(list, key, dir) { key = key || S.sort; dir = dir || S.dir; return key === 'name' ? byName(list, dir) : sorted(list, key, dir); }

  // ---------- small parts ----------
  var IC = {
    file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    app: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/><path d="M7 6.5h.01M10 6.5h.01"/>',
    pin: '<path d="M9 3h6l-1 6 4 4H6l4-4z"/><path d="M12 13v8"/>',
    more: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>',
    open: '<path d="M14 4h6v6"/><path d="M20 4 10 14"/><path d="M19 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M19 5l-2 2M7 17l-2 2"/>',
    stop: '<circle cx="12" cy="12" r="9"/><path d="m6 6 12 12"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>'
  };
  function ic(n, cls) { return '<svg class="ic' + (cls ? ' ' + cls : '') + '" viewBox="0 0 24 24" aria-hidden="true">' + IC[n] + '</svg>'; }
  function typeIco(it) { return '<span class="pp-ico">' + ic(it.type) + '<span class="sr-only">' + (it.type === 'app' ? 'App' : 'Shared file') + '</span></span>'; }
  function pinBtn(it) {
    var w = (it.pinned ? 'Unpin ' : 'Pin ') + it.name;
    return '<button type="button" class="btn ghost icon xs pp-pin" data-act="pin" data-id="' + it.id + '" aria-pressed="' + it.pinned +
      '" aria-label="' + esc(w) + '" title="' + (it.pinned ? 'Unpin' : 'Pin') + '">' + ic('pin') + '</button>';
  }
  function moreBtn(it) {
    return '<button type="button" class="btn ghost icon xs pp-more" data-act="more" data-id="' + it.id + '" aria-haspopup="dialog" aria-label="More for ' +
      esc(it.name) + '" title="More">' + ic('more') + '</button>';
  }
  function copyBtn(it) { return '<button type="button" class="btn outline xs pp-desk" data-act="copy" data-id="' + it.id + '">Copy link</button>'; }
  function canOpen(it) { return !(it.type === 'app' && it.state === 'stopped'); }
  function nameLink(it) { return '<a class="pp-name truncate" href="#" data-act="open" data-id="' + it.id + '" title="' + esc(it.name) + '">' + hl(it.name) + '</a>'; }
  function stateHtml(it) { return it.type === 'app' ? '<span class="pp-st" title="' + STATE_LONG[it.state] + '"><span class="dot pp-dot-' + it.state + '" aria-hidden="true"></span>' + STATE[it.state] + '</span>' : ''; }
  function endsHtml(it, plain) {
    var d = daysLeft(it);
    if (d === null) return '<span class="pp-kept" title="Kept until you delete it">Kept</span>';
    if (d <= 1) return plain ? '<span class="pp-warn">' + endsText(it) + '</span>' : '<span class="chip warning">' + endsText(it) + '</span>';
    return endsText(it);
  }
  // an app that anyone with the link can open stands out; files are always open to anyone with the link
  function whoHtml(it) { return it.who === 'anyone' ? '<span class="chip warning pp-any">' + hl(WHO.anyone) + '</span>' : hl(WHO[it.who]); }
  function noteHtml(it) { return it.note ? '“' + hl(it.note) + '”' : '<span class="pp-none">No note</span>'; }
  function ticketHtml(it) { return '<span class="pp-tk">' + hl(it.ticket) + '</span> ' + hl(it.ticketTitle); }
  function aboutHtml(it) {
    return it.type === 'file' ? noteHtml(it) + ' · ' + ticketHtml(it)
      : (DRAFT === 'c' ? stateHtml(it) + ' · ' : '') + (it.who === 'anyone' ? whoHtml(it) + ' · ' : '') + hl(it.kind) + ' · Published ' + whenText(it, true) + (it.who === 'anyone' ? '' : ' · ' + whoHtml(it));
  }
  function aboutPlain(it) {
    return it.type === 'file' ? (it.note ? '“' + it.note + '”' : 'No note') + ' · ' + it.ticket + ' ' + it.ticketTitle
      : it.kind + ' · Published ' + whenText(it, true) + ' · ' + WHO_LONG[it.who];
  }
  // the second line of a row on a phone
  function subHtml(it) {
    return it.type === 'file'
      ? endsHtml(it, true) + ' · ' + hl(it.ticket) + (it.note ? ' · ' + hl(it.note) : '')
      : stateHtml(it) + ' · ' + endsHtml(it, true) + (it.who === 'anyone' ? ' ' : ' · ') + whoHtml(it);
  }
  function row(it) {
    return '<div class="pp-row' + (it.pinned ? ' is-pinned' : '') + '" role="listitem" data-id="' + it.id + '">' + pinBtn(it) + typeIco(it) + nameLink(it) +
      '<span class="pp-about truncate" title="' + esc(aboutPlain(it)) + '">' + aboutHtml(it) + '</span>' +
      '<span class="pp-state">' + stateHtml(it) + '</span><span class="pp-ends">' + endsHtml(it) + '</span>' +
      '<span class="pp-acts">' + copyBtn(it) + moreBtn(it) + '</span>' +
      '<span class="pp-sub truncate' + (it.who === 'anyone' ? ' pp-sub-wrap' : '') + '">' + subHtml(it) + '</span></div>';
  }
  function emptyHtml() {
    return '<div class="empty"><h3>Nothing found for “' + esc(S.q) + '”</h3><p>Try a name, a word from the note or a ticket.</p>' +
      '<button type="button" class="btn outline sm" data-act="clear">Clear search</button></div>';
  }
  function moreRowsBtn(left) {
    return '<button type="button" class="btn ghost pp-showmore" data-act="show-more">Show ' + Math.min(STEP, left) + ' more <span class="meta">' + left + ' left</span></button>';
  }
  function seg(v, label, n, cur) {
    return '<button class="btn" type="button" data-act="kind" data-v="' + v + '" aria-pressed="' + (cur === v) + '">' + label + ' <span class="pp-n">' + n + '</span></button>';
  }
  function kindButtons(pool) {
    var f = pool.filter(function (x) { return x.type === 'file'; }).length;
    return seg('all', 'All', pool.length, S.kind) + seg('file', 'Files', f, S.kind) + seg('app', 'Apps', pool.length - f, S.kind);
  }
  function searchInput(big) {
    return '<label class="pp-find' + (big ? ' pp-find-lg' : '') + '">' + ic('search') + '<span class="sr-only">Find by name, note or ticket</span>' +
      '<input class="input" type="search" id="pp-q" placeholder="Find by name, note or ticket" autocomplete="off" value="' + esc(S.q) + '">' +
      '</label>';
  }
  function $(sel) { return root.querySelector(sel); }

  // ---------- draft A: pinned tiles on top, one list ----------
  function tile(it) {
    return '<div class="pp-tile" role="listitem" data-id="' + it.id + '">' + typeIco(it) + nameLink(it) +
      '<span class="pp-tile-meta truncate">' + (it.type === 'app' ? stateHtml(it) + (it.ends ? ' · ' + endsHtml(it, true) : '') : endsHtml(it, true)) + '</span>' +
      '<span class="pp-tile-acts"><button type="button" class="btn ghost icon xs pp-desk" data-act="copy" data-id="' + it.id + '" aria-label="Copy link of ' + esc(it.name) + '" title="Copy link">' + ic('copy') + '</button>' + pinBtn(it) + '</span></div>';
  }
  function mountA() {
    root.innerHTML =
      '<section class="pp-pins" aria-labelledby="pp-pins-h"><h2 class="eyebrow" id="pp-pins-h">Pinned</h2><div class="pp-tiles" role="list" id="pp-tiles"></div></section>' +
      '<section class="pp-all" aria-label="Everything you share">' +
      '<div class="list-tools pp-tools"><div class="segmented" role="group" aria-label="Show" id="pp-kind"></div>' +
      '<div class="pp-tools-r">' + searchInput() + '<label class="pp-sort"><span class="sr-only">Sort</span><select class="input" id="pp-sort">' +
      '<option value="new">Newest first</option><option value="name">Name</option><option value="ends">Ends soonest</option></select></label></div></div>' +
      '<div class="card pp-card"><div><div class="pp-row pp-head" aria-hidden="true"><span></span><span></span><span>Name</span><span>About</span><span>State</span><span>Ends</span><span></span></div>' +
      '<div role="list" id="pp-list" aria-label="Shared files and apps"></div></div></div></section>';
  }
  function renderA() {
    var pins = byName(ITEMS.filter(function (x) { return x.pinned; }), 1);
    $('#pp-pins-h').textContent = pins.length ? 'Pinned · ' + pins.length : 'Pinned';
    $('#pp-tiles').innerHTML = pins.length ? pins.map(tile).join('')
      : '<p class="pp-tile pp-tile-hint" role="listitem">' + ic('pin') + '<span>Nothing pinned yet. Pin what you open often and it stays here.</span></p>';
    var pool = ITEMS.filter(matches);
    $('#pp-kind').innerHTML = kindButtons(pool);
    var list = order(pool.filter(function (x) { return S.kind === 'all' || x.type === S.kind; }));
    var shown = list.slice(0, S.limit);  // the page scrolls, no box inside it
    $('#pp-list').innerHTML = list.length ? shown.map(function (x) { return row(x); }).join('') + (shown.length < list.length ? moreRowsBtn(list.length - shown.length) : '') : emptyHtml();
    $('.pp-head').hidden = !list.length;
  }

  // ---------- draft B: two tabs, pinned rows stay on top ----------
  function mountB() {
    root.innerHTML =
      '<div class="tabs" role="tablist" aria-label="What you share" id="pp-tabs"></div>' +
      '<div class="list-tools pp-tools"><div class="pp-chips" role="group" aria-label="Quick filters" id="pp-chips"></div>' + searchInput() + '</div>' +
      '<div class="table-wrap pp-scroll" id="pp-scroll" role="tabpanel"></div>';
  }
  function th(key, label) {
    var on = S.sort === key;
    return '<th scope="col" aria-sort="' + (on ? (S.dir < 0 ? 'descending' : 'ascending') : 'none') + '"><button type="button" class="pp-th" data-act="th" data-v="' + key + '">' + label + '<span class="chev" aria-hidden="true"></span></button></th>';
  }
  function trow(it, i, last, sticky) {
    var file = it.type === 'file';
    return '<tr class="pp-tr' + (it.pinned ? ' is-pinned' : '') + (last ? ' is-last-pin' : '') + (sticky ? ' is-sticky' : '') + '" data-id="' + it.id + '">' +
      '<td class="pp-c-pin">' + pinBtn(it) + '</td>' +
      '<td class="pp-c-name"><span class="pp-namecell">' + nameLink(it) + '<span class="pp-sub truncate' + (it.who === 'anyone' ? ' pp-sub-wrap' : '') + '">' + subHtml(it) + '</span></span></td>' +
      (file
        ? '<td title="' + esc(it.note) + '">' + noteHtml(it) + '</td><td title="' + esc(it.ticket + ' ' + it.ticketTitle) + '">' + ticketHtml(it) + '</td><td>' + cap(whenText(it)) + '</td>'
        : '<td>' + hl(it.kind) + '</td><td>' + stateHtml(it) + '</td><td title="' + WHO_LONG[it.who] + '">' + whoHtml(it) + '</td><td>' + cap(whenText(it, true)) + '</td>') +
      '<td>' + endsHtml(it) + '</td><td class="pp-c-acts"><span class="pp-acts">' + copyBtn(it) + moreBtn(it) + '</span></td></tr>';
  }
  var CHIPS = {
    files: [['all', 'All'], ['soon', 'Ending soon'], ['kept', 'No end date']],
    apps: [['all', 'All'], ['running', 'Running'], ['sleeping', 'Sleeping'], ['stopped', 'Stopped'], ['soon', 'Ending soon']]
  };
  function chipTest(c) {
    return function (x) { return c === 'all' || (c === 'soon' ? isSoon(x) : c === 'kept' ? !x.ends : x.state === c); };
  }
  function renderB() {
    var found = { files: D.files.filter(matches), apps: D.apps.filter(matches) };
    $('#pp-tabs').innerHTML = [['files', 'Files'], ['apps', 'Apps']].map(function (t) {
      return '<button type="button" role="tab" data-act="tab" data-v="' + t[0] + '" aria-selected="' + (S.tab === t[0]) + '">' + t[1] + '<sup>' + found[t[0]].length + '</sup></button>';
    }).join('');
    var pool = found[S.tab];
    $('#pp-chips').innerHTML = CHIPS[S.tab].map(function (c) {
      return '<button type="button" class="chip-btn' + (S.chip === c[0] ? ' sel' : '') + '" data-act="chip" data-v="' + c[0] + '" aria-pressed="' + (S.chip === c[0]) + '">' + c[1] +
        ' <span class="n">' + pool.filter(chipTest(c[0])).length + '</span></button>';
    }).join('');
    var list = order(pool.filter(chipTest(S.chip)));
    var pins = list.filter(function (x) { return x.pinned; }), rest = list.filter(function (x) { return !x.pinned; });
    var all = pins.concat(rest), shown = phoneQ.matches ? all.slice(0, S.limit) : all;
    var sticky = !phoneQ.matches && pins.length <= STICKY_MAX;
    var other = S.tab === 'files' ? 'apps' : 'files';
    var box = $('#pp-scroll');
    box.setAttribute('aria-label', S.tab === 'files' ? 'Shared files' : 'Apps');
    if (!all.length) {
      box.innerHTML = S.q ? '<div class="empty"><h3>No ' + (S.tab === 'files' ? 'file' : 'app') + ' found for “' + esc(S.q) + '”</h3>' +
        (found[other].length ? '<button type="button" class="btn outline sm" data-act="tab" data-v="' + other + '">' + found[other].length + ' in ' + cap(other) + '</button>' : '<p>Try a name, a word from the note or a ticket.</p>') +
        '<button type="button" class="btn ghost sm" data-act="clear">Clear search</button></div>'
        : '<div class="empty"><h3>Nothing here</h3><button type="button" class="btn outline sm" data-act="chip" data-v="all">Show all</button></div>';
      return;
    }
    var file = S.tab === 'files';
    box.innerHTML = '<table class="data-table pp-table pp-table-' + S.tab + '"><caption class="sr-only">' + (file ? 'Shared files' : 'Apps') + ', pinned first</caption>' +
      '<colgroup><col class="pp-w-pin"><col class="pp-w-name">' + (file ? '<col><col class="pp-w-ticket"><col class="pp-w-when">' : '<col class="pp-w-kind"><col class="pp-w-state"><col><col class="pp-w-when2">') + '<col class="pp-w-ends"><col class="pp-w-acts"></colgroup>' +
      '<thead><tr><th scope="col"><span class="sr-only">Pin</span></th>' + th('name', 'Name') +
      (file ? '<th scope="col">Note</th><th scope="col">Ticket</th>' + th('new', 'Shared') : '<th scope="col">Kind</th><th scope="col">State</th><th scope="col">Who can open it</th>' + th('new', 'Published')) +
      th('ends', 'Ends') + '<th scope="col"><span class="sr-only">Actions</span></th></tr></thead><tbody>' +
      shown.map(function (x, i) { return trow(x, i, x.pinned && i === pins.length - 1 && rest.length > 0, sticky && x.pinned); }).join('') + '</tbody></table>' +
      (shown.length < all.length ? moreRowsBtn(all.length - shown.length) : '');
    // pinned rows stay in sight while the table scrolls: each one sticks where it stands
    box.scrollTop = 0;
    box.querySelectorAll('tr.is-sticky').forEach(function (tr) { tr.style.setProperty('--pp-t', tr.offsetTop + 'px'); });
  }

  // ---------- draft C: search first, grouped ----------
  function mountC() {
    root.innerHTML = '<div class="pp-top">' + searchInput(true) + '<div class="segmented" role="group" aria-label="Show" id="pp-kind"></div></div><div class="pp-groups" id="pp-groups"></div>';
  }
  function section(key, title, hint, list, fold) {
    if (!list.length) return '';
    var full = S.all[key] || !fold || list.length <= SECTION_ROWS + 1;
    var shown = full ? list : list.slice(0, key === 'rest' ? 0 : SECTION_ROWS);
    var toggle = fold && list.length > SECTION_ROWS + 1
      ? '<button type="button" class="btn ghost xs pp-fold" data-act="fold" data-v="' + key + '" aria-expanded="' + !!S.all[key] + '">' + (S.all[key] ? 'Show less' : 'Show all ' + list.length) + '</button>' : '';
    return '<section class="card pp-card pp-group" aria-labelledby="pp-g-' + key + '"><header class="card-h"><h2 id="pp-g-' + key + '">' + title + '</h2><span class="pp-n">' + list.length + '</span>' +
      (hint ? '<span class="meta pp-desk">' + hint + '</span>' : '') + '<span class="grow"></span>' +
      (key === 'rest' && S.all.rest ? '<label class="pp-sort"><span class="sr-only">Sort</span><select class="input" id="pp-sort">' +
        [['new', 'Newest first'], ['name', 'Name'], ['ends', 'Ends soonest']].map(function (o) { return '<option value="' + o[0] + '"' + (S.sort === o[0] ? ' selected' : '') + '>' + o[1] + '</option>'; }).join('') + '</select></label>' : '') +
      toggle + '</header>' +
      (shown.length ? '<div role="list">' + shown.map(function (x) { return row(x); }).join('') + '</div>' : '') + '</section>';
  }
  function renderC() {
    var found = ITEMS.filter(matches);
    $('#pp-kind').innerHTML = kindButtons(found);
    var pool = found.filter(function (x) { return S.kind === 'all' || x.type === S.kind; });
    var box = $('#pp-groups');
    if (S.q) {
      box.innerHTML = pool.length ? '<section class="card pp-card pp-group" aria-labelledby="pp-g-found"><header class="card-h"><h2 id="pp-g-found">Found</h2><span class="pp-n">' + pool.length + '</span></header>' +
        '<div role="list">' + sorted(pool, 'new', -1).sort(function (a, b) { return (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0); }).map(function (x) { return row(x); }).join('') + '</div></section>'
        : '<section class="card pp-card">' + emptyHtml() + '</section>';
      return;
    }
    // every row stands in one group only: the first one that fits
    var pins = [], soon = [], week = [], rest = [];
    pool.forEach(function (x) { (x.pinned ? pins : isSoon(x) ? soon : NOW - x.when < 7 * DAY ? week : rest).push(x); });
    box.innerHTML =
      (pins.length ? section('pins', 'Pinned', '', byName(pins, 1), false)
        : '<p class="pp-tile pp-tile-hint">' + ic('pin') + '<span>Nothing pinned yet. Pin what you open often and it stays here.</span></p>') +
      section('soon', 'Ending soon', 'in the next 3 days', sorted(soon, 'ends', 1), true) +
      section('week', 'Shared this week', '', sorted(week, 'new', -1), true) +
      section('rest', 'Everything else', '', order(rest), true);
  }

  // ---------- menu (a small panel on a computer, a sheet from the bottom on a phone) ----------
  var menu = document.createElement('dialog'); menu.className = 'pp-menu';
  var confirmBox = document.createElement('dialog'); confirmBox.className = 'dialog pp-confirm';
  var toasts = document.createElement('div'); toasts.className = 'toasts'; toasts.setAttribute('role', 'status'); toasts.setAttribute('aria-live', 'polite');
  document.body.append(menu, confirmBox, toasts);
  var back = null;  // what gets the focus back after the next draw
  function mi(act, it, icon, label, cls) {
    return '<button type="button" class="menu-item' + (cls ? ' ' + cls : '') + '" data-act="' + act + '" data-id="' + it.id + '" data-from="menu">' + ic(icon) + label + '</button>';
  }
  function openMenu(it, anchor) {
    var file = it.type === 'file';
    menu.setAttribute('aria-label', it.name);
    menu.innerHTML = '<div class="pp-menu-h">' + typeIco(it) + '<strong class="truncate">' + esc(it.name) + '</strong>' +
      '<button type="button" class="btn ghost icon xs pp-menu-x" data-act="close" aria-label="Close">×</button></div>' +
      '<dl class="facts pp-facts">' + (file
        ? '<dt>Note</dt><dd>' + (it.note ? '“' + esc(it.note) + '”' : 'No note') + '</dd><dt>Ticket</dt><dd>' + esc(it.ticket + ' ' + it.ticketTitle) + '</dd><dt>Shared</dt><dd>' + cap(whenText(it, true)) + '</dd>'
        : '<dt>Kind</dt><dd>' + it.kind + '</dd><dt>Published</dt><dd>' + cap(whenText(it, true)) + '</dd><dt>State</dt><dd>' + STATE_LONG[it.state] + '</dd><dt>Who can open it</dt><dd>' + WHO_LONG[it.who] + '</dd>') +
      '<dt>End</dt><dd>' + endsText(it) + '</dd></dl><div class="pp-menu-acts">' +
      (canOpen(it) ? mi('open', it, 'open', 'Open') : '') + mi('copy', it, 'copy', 'Copy link') +
      (file ? mi('extend', it, 'clock', 'Extend') : mi('settings', it, 'gear', 'Settings')) +
      mi('pin', it, 'pin', it.pinned ? 'Unpin' : 'Pin', it.pinned ? 'is-pinned' : '') +
      (file ? '<hr class="pp-sep">' + mi('stop', it, 'stop', 'Stop sharing', 'danger') : '') + '</div>';
    back = anchor && anchor.dataset.act ? { act: anchor.dataset.act, id: it.id } : { act: 'more', id: it.id };
    menu.showModal();
    if (!phoneQ.matches && anchor) {
      var r = anchor.getBoundingClientRect(), w = menu.offsetWidth, h = menu.offsetHeight;
      var x = Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8));
      var y = r.bottom + 4 + h > window.innerHeight - 8 ? Math.max(8, r.top - h - 4) : r.bottom + 4;
      menu.style.setProperty('--pp-x', x + 'px'); menu.style.setProperty('--pp-y', y + 'px');
    }
    var first = menu.querySelector('.menu-item'); if (first) first.focus();
  }
  menu.addEventListener('click', function (e) { if (e.target === menu) menu.close(); });
  function toast(text, undo) {
    var t = document.createElement('div'); t.className = 'toast';
    t.innerHTML = '<span class="grow">' + esc(text) + '</span>';
    if (undo) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'btn ghost xs'; b.textContent = 'Undo';
      b.onclick = function () { undo(); t.remove(); }; t.append(b);
    }
    toasts.replaceChildren(t);
    setTimeout(function () { t.remove(); }, 4000);
  }
  function askStop(it) {
    confirmBox.innerHTML = '<h2>Stop sharing ' + esc(it.name) + '?</h2><p class="muted">Anyone with the link will lose access. The original file stays in your workspace.</p>' +
      '<div class="actions"><button type="button" class="btn outline" data-act="close-confirm" autofocus>Keep sharing</button><button type="button" class="btn danger" data-act="stop-yes" data-id="' + it.id + '">Stop sharing</button></div>';
    confirmBox.showModal();
  }

  // ---------- drawing and clicks ----------
  var VIEW = { a: [mountA, renderA], b: [mountB, renderB], c: [mountC, renderC] }[DRAFT];
  function fit() {
    var box = document.getElementById('pp-scroll');
    if (!box) return;
    // the list takes the room the screen has left: everything above it and below it stays in sight
    var r = box.getBoundingClientRect(), main = document.querySelector('main').getBoundingClientRect();
    box.style.setProperty('--pp-top', Math.round(r.top + window.scrollY) + 'px');
    box.style.setProperty('--pp-below', Math.round(main.bottom - r.bottom) + 'px');
  }
  function render() {
    var f = document.activeElement, key = back || (f && f.dataset && f.dataset.act && f.dataset.id ? { act: f.dataset.act, id: f.dataset.id } : null);
    back = null;
    VIEW[1]();
    document.getElementById('pp-q').placeholder = phoneQ.matches && DRAFT === 'a' ? 'Name, note or ticket' : 'Find by name, note or ticket';
    fit();
    if (key) {
      var el = root.querySelector('[data-act="' + key.act + '"][data-id="' + key.id + '"]') || root.querySelector('[data-act="more"][data-id="' + key.id + '"]');
      if (el) el.focus({ preventScroll: false });
    }
  }
  function setPin(it, on, quiet) {
    it.pinned = on;
    render();
    if (!quiet) toast(on ? 'Pinned ' + it.name + '. It stays at the top.' : 'Unpinned ' + it.name + '.', function () { setPin(it, !on, true); });
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-act]');
    if (!b) {
      // on a phone a touch anywhere on a row opens its sheet
      var r = phoneQ.matches && e.target.closest('.pp-row[data-id],.pp-tr,.pp-tile[data-id]');
      if (r && !e.target.closest('button,a')) openMenu(byId(r.dataset.id), r.querySelector('[data-act="more"]') || r.querySelector('[data-act="pin"]'));
      return;
    }
    var act = b.dataset.act, it = b.dataset.id ? byId(b.dataset.id) : null, fromMenu = b.dataset.from === 'menu';
    if (b.tagName === 'A') e.preventDefault();
    if (fromMenu || act === 'close') menu.close();
    if (act === 'pin') setPin(it, !it.pinned);
    else if (act === 'more') openMenu(it, b);
    else if (act === 'open') {
      if (phoneQ.matches && !fromMenu) openMenu(it, b.closest('[data-id]').querySelector('[data-act="more"]') || b);
      else toast('Opens ' + it.name + ' in a new tab (not in this draft).');
    }
    else if (act === 'copy') toast('Link of ' + it.name + ' copied.');
    else if (act === 'settings') toast('Opens the settings of ' + it.name + ', as today (not in this draft).');
    else if (act === 'extend') {
      it.ends = new Date((it.ends ? it.ends.getTime() : NOW.getTime()) + 7 * DAY); render();
      toast(it.name + ': 7 days more. ' + endsText(it) + '.');
    }
    else if (act === 'stop') askStop(it);
    else if (act === 'close-confirm') confirmBox.close();
    else if (act === 'stop-yes') {
      confirmBox.close();
      var list = it.type === 'file' ? D.files : D.apps, at = list.indexOf(it), at2 = ITEMS.indexOf(it);
      list.splice(at, 1); ITEMS.splice(at2, 1); back = null; render();
      toast('Stopped sharing ' + it.name + '.', function () { list.splice(at, 0, it); ITEMS.splice(at2, 0, it); render(); });
    }
    else if (act === 'kind') { S.kind = b.dataset.v; S.limit = STEP; render(); focusAct('kind', S.kind); }
    else if (act === 'tab') { S.tab = b.dataset.v; S.chip = 'all'; S.limit = STEP; render(); focusAct('tab', S.tab); }
    else if (act === 'chip') { S.chip = b.dataset.v; S.limit = STEP; render(); focusAct('chip', S.chip); }
    else if (act === 'th') {
      var k = b.dataset.v;
      if (S.sort === k) S.dir = -S.dir; else { S.sort = k; S.dir = k === 'new' ? -1 : 1; }
      render(); focusAct('th', k);
    }
    else if (act === 'fold') { S.all[b.dataset.v] = !S.all[b.dataset.v]; render(); focusAct('fold', b.dataset.v); }
    else if (act === 'show-more') { S.limit += STEP; render(); }
    else if (act === 'clear') { S.q = ''; var q = document.getElementById('pp-q'); q.value = ''; render(); q.focus(); }
  });
  function focusAct(act, v) { var el = root.querySelector('[data-act="' + act + '"][data-v="' + v + '"]'); if (el) el.focus(); }
  root.addEventListener('input', function (e) { if (e.target.id === 'pp-q') { S.q = e.target.value.trim(); S.limit = STEP; render(); } });
  root.addEventListener('change', function (e) {
    if (e.target.id === 'pp-sort') { S.sort = e.target.value; S.dir = S.sort === 'new' ? -1 : 1; render(); var sel = document.getElementById('pp-sort'); if (sel) sel.focus(); }
  });
  document.addEventListener('keydown', function (e) {
    var q = document.getElementById('pp-q');
    if (e.key === '/' && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) && !menu.open && !confirmBox.open) { e.preventDefault(); q.focus(); q.select(); }
    else if (e.key === 'Escape' && document.activeElement === q && S.q) { S.q = ''; q.value = ''; render(); }
  });
  phoneQ.addEventListener('change', render);
  window.addEventListener('resize', fit);

  if (DRAFT === 'b') { S.sort = 'new'; S.dir = -1; }
  VIEW[0]();
  render();
  // for the screenshots: ?menu=<name> opens that row's menu, ?tab=apps opens the Apps tab
  var P = new URLSearchParams(location.search);
  if (P.get('tab') === 'apps' && DRAFT === 'b') { S.tab = 'apps'; render(); }
  if (P.get('menu')) {
    var m = ITEMS.filter(function (x) { return x.name === P.get('menu'); })[0];
    if (m) { var a = root.querySelector('[data-act="more"][data-id="' + m.id + '"]'); if (a) { a.scrollIntoView({ block: 'nearest' }); openMenu(m, a); } }
  }
})();
