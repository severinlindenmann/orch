/* ORCH-4511 drafts: what the three drafts share (search, the order and where it is kept, the words for sizes and
   times, the cells and rows). Each draft page draws its own list in a small script at its end. Mockup only.
   Icons come from the kit's icons.js (window.icon). */
(function () {
  'use strict';
  var D = window.D4511, NOW = D.now, MIN = 60000, DAY = 86400000;

  /* ---------- small helpers ---------- */
  function h(tag, attrs, kids) {
    var e = document.createElement(tag), k, v;
    for (k in (attrs || {})) {
      v = attrs[k];
      if (v === false || v == null) continue;
      if (k === 'class') e.className = v;
      else if (k === 'text') e.textContent = v;
      else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? '' : v);
    }
    [].concat(kids || []).forEach(function (c) { if (c != null && c !== false) e.append(c); });
    return e;
  }
  /* The kit's icon() gives fixed markup for a known name; nothing typed by a person goes through here. */
  function icon(name) {
    var s = h('span', { class: 'ic-wrap' });
    s.append(document.createRange().createContextualFragment(window.icon(name, 16)));
    return s;
  }
  function toast(text) {
    var box = document.querySelector('.toasts') || document.body.appendChild(h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' }));
    var t = h('div', { class: 'toast', text: text });
    box.append(t);
    setTimeout(function () { t.remove(); }, 2500);
  }

  /* Small drawn pictures that stand in for the real screenshots. */
  function thumb(kind) {
    var body = {
      list: '<rect width="160" height="100" fill="#f4f1ea"/><rect width="160" height="14" fill="#1f3a5f"/>' +
        [22, 40, 58, 76].map(function (y) { return '<rect x="10" y="' + y + '" width="96" height="5" rx="2" fill="#2b2b2b"/><rect x="10" y="' + (y + 8) + '" width="60" height="3" rx="1" fill="#9a958a"/><rect x="128" y="' + y + '" width="22" height="9" rx="3" fill="#2f7d5b"/>'; }).join(''),
      phone: '<rect width="160" height="100" fill="#20242b"/><rect x="56" y="6" width="48" height="88" rx="6" fill="#f4f1ea"/>' +
        [16, 32, 48, 64, 80].map(function (y) { return '<rect x="61" y="' + y + '" width="30" height="4" rx="2" fill="#2b2b2b"/><rect x="61" y="' + (y + 6) + '" width="20" height="2" rx="1" fill="#9a958a"/>'; }).join(''),
      mail: '<rect width="160" height="100" fill="#ffffff"/><rect width="160" height="18" fill="#e9eef6"/><circle cx="14" cy="34" r="7" fill="#c2532d"/><rect x="28" y="29" width="70" height="4" rx="2" fill="#2b2b2b"/><rect x="28" y="37" width="44" height="3" rx="1" fill="#9a958a"/>' +
        [52, 61, 70, 79].map(function (y) { return '<rect x="12" y="' + y + '" width="' + (y === 79 ? 70 : 134) + '" height="3" rx="1" fill="#6c6a64"/>'; }).join(''),
      photo: '<rect width="160" height="100" fill="#c9d6df"/><circle cx="80" cy="40" r="18" fill="#e7c3a4"/><path d="M44 100c0-22 16-34 36-34s36 12 36 34z" fill="#34506b"/><path d="M62 36c0-14 8-20 18-20s18 6 18 20c-4-8-10-10-18-10s-14 2-18 10z" fill="#5b4636"/>'
    }[kind] || '';
    return 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 100">' + body + '</svg>');
  }

  /* ---------- words for size and time ---------- */
  function sizeText(b) {
    if (b < 1024) return b + ' bytes';
    if (b < 1048576) return Math.round(b / 1024) + ' KB';
    return (b / 1048576).toFixed(1) + ' MB';
  }
  function dayStart(t) { var d = new Date(t); d.setHours(0, 0, 0, 0); return d.getTime(); }
  var TODAY = dayStart(NOW), MONDAY = TODAY - ((new Date(NOW).getDay() + 6) % 7) * DAY;
  var MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  function two(n) { return (n < 10 ? '0' : '') + n; }
  function clock(t) { var d = new Date(t); return two(d.getHours()) + ':' + two(d.getMinutes()); }
  function dateText(t) { var d = new Date(t); return d.getDate() + ' ' + MON[d.getMonth()]; }
  function fullWhen(t) { var d = new Date(t); return WD[d.getDay()] + ' ' + dateText(t) + ' ' + d.getFullYear() + ', ' + clock(t); }
  function ageText(t) {
    var m = Math.round((NOW - t) / MIN);
    if (t >= TODAY) return m < 60 ? m + ' min ago' : Math.floor(m / 60) + ' h ago';
    if (t >= TODAY - DAY) return 'Yesterday';
    return dateText(t);
  }
  function timeInDay(t) { return t >= TODAY - DAY ? clock(t) : WD[new Date(t).getDay()] + ' ' + dateText(t); }
  function bucket(t) { return t >= TODAY ? 'Today' : t >= TODAY - DAY ? 'Yesterday' : t >= MONDAY ? 'This week' : 'Earlier'; }

  /* ---------- what each file and link is ---------- */
  var KINDS = { files: ['Pictures', 'Documents', 'Other'], links: ['Pages', 'Documents', 'Published', 'Pull requests'] };
  var ONE = { Pictures: 'Picture', Documents: 'Document', Other: 'Other', Pages: 'Page', Published: 'Published', 'Pull requests': 'Pull request' };
  var KIND_ICON = { Pages: 'globe', Documents: 'text', Published: 'share', 'Pull requests': 'pull' };
  function fileKind(name) {
    var ext = name.slice(name.lastIndexOf('.') + 1).toLowerCase();
    if (/^(png|jpe?g|gif|webp|heic)$/.test(ext)) return 'Pictures';
    if (/^(pdf|docx?|md|txt|odt|rtf)$/.test(ext)) return 'Documents';
    return 'Other';
  }
  function linkKind(l) {
    if (l.site === 'docs.google.com') return 'Documents';
    if (l.site === 'publish.severin.io') return 'Published';
    if (l.site === 'github.com' && /\/pull\/\d+/.test(l.url)) return 'Pull requests';
    return 'Pages';
  }
  D.files.forEach(function (f) {
    f.when = NOW - f.min * MIN; f.kind = fileKind(f.name); f.t = D.tickets[f.ticket]; f.places = [{ ticket: f.ticket }];
    f.src = f.pic ? thumb(f.pic) : '';
  });
  D.links.forEach(function (l) {
    l.on.sort(function (a, b) { return a.min - b.min; });
    l.places = l.on; l.min = l.on[0].min; l.when = NOW - l.min * MIN; l.t = D.tickets[l.on[0].ticket];
    l.site = new URL(l.url).hostname.replace(/^(www|ch)\./, '');
    l.kind = linkKind(l);
    l.addr = l.url.replace(/^https?:\/\/(www\.)?/, '').replace(/\/$/, '');
    /* An address with no title gets one from its site, so no row starts with a bare address. */
    l.name = l.title || (/(^|\.)(jobs\.ch|indeed\.com|jobup\.ch)$/.test(l.site) ? 'Job ad' : ONE[l.kind]) + ' on ' + l.site;
  });

  /* ---------- columns, order, and where the order is kept ---------- */
  var COLS = {
    files: [{ key: 'name', label: 'Name' }, { key: 'ticket', label: 'Ticket' }, { key: 'size', label: 'Size', first: 'desc' }, { key: 'added', label: 'Added', first: 'desc' }],
    links: [{ key: 'name', label: 'Title or address' }, { key: 'ticket', label: 'Ticket' }, { key: 'added', label: 'Added', first: 'desc' }]
  };
  var MENU = {
    files: [['added:desc', 'Newest first'], ['added:asc', 'Oldest first'], ['name:asc', 'Name A to Z'], ['name:desc', 'Name Z to A'], ['ticket:asc', 'Ticket'], ['size:desc', 'Biggest first']],
    links: [['added:desc', 'Newest first'], ['added:asc', 'Oldest first'], ['name:asc', 'Title A to Z'], ['name:desc', 'Title Z to A'], ['ticket:asc', 'Ticket']]
  };
  var SAID = { name: ['A to Z', 'Z to A'], ticket: ['', 'highest first'], size: ['smallest first', 'biggest first'], added: ['oldest first', 'newest first'] };
  function ticketNo(t) { return t.todo ? 99999 : parseInt(t.key.split('-')[1], 10); }
  var VAL = {
    name: function (x) { return x.name.toLowerCase(); },
    ticket: function (x) { return ticketNo(x.t); },
    size: function (x) { return x.bytes; },
    added: function (x) { return x.when; }
  };
  function sorted(list, sort) {
    var val = VAL[sort.key], sign = sort.dir === 'asc' ? 1 : -1;
    return list.slice().sort(function (a, b) {
      var x = val(a), y = val(b), c = typeof x === 'string' ? x.localeCompare(y, 'de') : x - y;
      return c ? c * sign : b.when - a.when;
    });
  }
  /* Search looks at the title or name, the address, and every ticket's key and title. */
  function matches(x, q) {
    if (!q) return true;
    var hay = [x.name, x.title || '', x.url || ''];
    x.places.forEach(function (p) { var t = D.tickets[p.ticket]; hay.push(t.key, t.title); });
    hay = hay.join('\n').toLowerCase();
    return q.toLowerCase().split(/\s+/).every(function (w) { return hay.indexOf(w) >= 0; });
  }
  function keep(name, value) {
    try {
      if (value === undefined) return JSON.parse(localStorage.getItem('orch-d4511-' + name));
      localStorage.setItem('orch-d4511-' + name, JSON.stringify(value));
    } catch (e) { /* a private window: the order just starts over */ }
    return null;
  }

  /* ---------- the cells every draft uses ---------- */
  function fileIcon(f) {
    return f.src ? h('img', { class: 'space-file-pic d4-pic', src: f.src, alt: '', loading: 'lazy' })
      : h('span', { class: 'space-file-ic' }, icon('file'));
  }
  function linkIcon(l) { return h('span', { class: 'space-file-ic', title: ONE[l.kind] }, icon(KIND_ICON[l.kind])); }
  /* The name is cut in the middle: the last letters and the ending (.pdf) always show. */
  function fileName(f) {
    var dot = f.name.lastIndexOf('.'), cut = Math.max(0, dot - 3);
    return h('a', { class: 'space-file-name d4-fname', href: 'file.html?f=' + encodeURIComponent(f.name), target: '_blank', rel: 'noopener', title: f.name, 'aria-label': f.name }, [
      h('span', { class: 'd4-fname-a', text: f.name.slice(0, cut) }), h('span', { class: 'd4-fname-b', text: f.name.slice(cut) })
    ]);
  }
  function download(f) {
    return h('a', { class: 'btn ghost sm icon d4-act', href: f.src || 'data:text/plain;charset=utf-8,' + encodeURIComponent(f.name + ' (a file of the mockup)'),
      download: f.name.split('/').pop(), 'aria-label': 'Download ' + f.name, title: 'Download' }, icon('download'));
  }
  function copy(l) {
    return h('button', { type: 'button', class: 'btn ghost sm icon d4-act d4-copy', 'aria-label': 'Copy link to ' + l.name, title: 'Copy link',
      onclick: function () {
        var done = function () { toast('Link copied'); };
        try { navigator.clipboard.writeText(l.url).then(done, done); } catch (e) { done(); }
      } }, icon('copy'));
  }
  function ticketRef(id) {
    var t = D.tickets[id];
    if (t.todo) return h('span', { class: 'd4-ticket truncate', title: t.title }, [h('span', { class: 'task-kind', 'data-kind': 'todo' }, [icon('check'), 'To-do']), ' ', t.title]);
    return h('span', { class: 'd4-ticket truncate', title: t.key + ' ' + t.title }, [h('span', { class: 'key', text: t.key }), ' ', h('a', { href: '#ticket/' + t.key, text: t.title })]);
  }
  function fromText(p) {
    return p.from === 'proof' ? 'Proof of the step "' + p.step + '"' : p.from === 'note' ? 'In the note' : 'Link on the ticket';
  }
  /* Ticket cell: the ticket on one line; for a link a second line: where it came from, who, and its other tickets. */
  function ticketCell(x) {
    var p = x.places[0], cell = h('div', { class: 'd4-places' }, ticketRef(p.ticket)), line, also;
    if (!x.url) return cell;
    line = h('span', { class: 'meta d4-from' }, h('span', { class: 'truncate', title: fromText(p) + ' · ' + p.who, text: fromText(p) + ' · ' + p.who }));
    if (x.places.length > 1) {
      also = h('span', { class: 'd4-also', text: '· also on ' });
      x.places.slice(1).forEach(function (o, i) {
        var t = D.tickets[o.ticket];
        also.append(i ? ', ' : '', h('a', { href: '#ticket/' + t.key, title: t.title, text: t.key }));
      });
      line.append(also);
    }
    cell.append(line);
    return cell;
  }
  function stateBadge(l) { return l.state === 'merged' ? h('span', { class: 'badge done', text: 'Merged' }) : null; }
  function linkMain(l) {
    return h('div', { class: 'd4-main' }, [
      h('div', { class: 'd4-main-top' }, [h('a', { class: 'd4-link-title truncate', href: l.url, target: '_blank', rel: 'noopener', title: l.url, text: l.name }), stateBadge(l)]),
      h('span', { class: 'meta truncate d4-addr', text: l.addr })
    ]);
  }
  function when(x, text) { return h('span', { class: 'meta d4-when', title: fullWhen(x.when), text: text || ageText(x.when) }); }

  /* ---------- B and C: one row and the column head on the same grid ---------- */
  function row(x, api, o) {
    o = o || {};
    var files = api.tab === 'files';
    return h('div', { class: 'space-file d4-row d4-grid', role: 'listitem' }, [
      files ? fileIcon(x) : linkIcon(x),
      files ? fileName(x) : linkMain(x),
      h('div', { class: 'd4-facts' }, [
        o.tag ? h('span', { class: 'd4-tag' }, h('span', { class: 'badge', text: ONE[x.kind] })) : null,
        ticketCell(x),
        files ? h('span', { class: 'meta d4-size', text: sizeText(x.bytes) }) : null,
        when(x, o.time)
      ]),
      files ? download(x) : copy(x)
    ]);
  }
  function head(api, o) {
    var r = h('div', { class: 'files-head d4-head d4-grid' }, h('span'));
    api.cols.forEach(function (c) {
      if (o && o.tag && c.key === 'ticket') r.append(h('span', { class: 'd4-tag', text: 'Kind' }));
      r.append(api.headButton(c));
    });
    r.append(h('span'));
    return r;
  }

  /* ---------- one page: search, order, the phone's Sort menu, the "Sorted by" line, the empty state ---------- */
  function page(opts) {
    var tab = opts.tab, all = tab === 'files' ? D.files : D.links, cols = COLS[tab];
    var out = document.getElementById('d4-list'), input = document.getElementById('d4-q');
    var menu = document.getElementById('d4-sort'), count = document.getElementById('d4-count');
    var line = document.getElementById('d4-sorted');
    var DEFAULT = { key: 'added', dir: 'desc' };
    var saved = keep(opts.draft + '-sort');
    var st = { q: '', sort: saved && cols.some(function (c) { return c.key === saved.key; }) ? saved : DEFAULT };
    function col(key) { return cols.filter(function (c) { return c.key === key; })[0]; }

    MENU[tab].forEach(function (o) { menu.append(h('option', { value: o[0], text: 'Sort: ' + o[1] })); });
    line.querySelector('button').addEventListener('click', function () {
      api.setSort('added', 'desc');
      var b = document.querySelector('[role=tabpanel] [data-sort=added]');
      (b && b.offsetParent ? b : input).focus();
    });

    var api = {
      tab: tab, cols: cols, all: all, kinds: KINDS[tab],
      get q() { return st.q; },
      get sort() { return st.sort; },
      get newestFirst() { return st.sort.key === 'added' && st.sort.dir === 'desc'; },
      found: function () { return all.filter(function (x) { return matches(x, st.q); }); },
      setSort: function (key, dir) {
        if (!dir) dir = st.sort.key === key ? (st.sort.dir === 'asc' ? 'desc' : 'asc') : (col(key).first || 'asc');
        st.sort = { key: key, dir: dir };
        keep(opts.draft + '-sort', st.sort);
        draw();
      },
      aria: function (key) { return st.sort.key !== key ? 'none' : st.sort.dir === 'asc' ? 'ascending' : 'descending'; },
      /* A column head as the kit draws it: a button with the one chevron. `on` says which element carries aria-sort. */
      headButton: function (c, on) {
        var b = h('button', { type: 'button', 'data-sort': c.key, title: 'Sort by ' + c.label.toLowerCase(),
          onclick: function () { api.setSort(c.key); refocus('[data-sort="' + c.key + '"]'); } }, [c.label, h('span', { class: 'chev', 'aria-hidden': 'true' })]);
        (on || b).setAttribute('aria-sort', api.aria(c.key));
        return b;
      },
      refocus: refocus,
      draw: draw
    };
    function refocus(sel) { var e = document.querySelector('[role=tabpanel] ' + sel); if (e) e.focus(); }

    function draw() {
      var list = api.found(), word = tab === 'files' ? 'file' : 'link', said;
      if (opts.filter) list = list.filter(opts.filter);
      list = sorted(list, st.sort);
      menu.value = st.sort.key + ':' + st.sort.dir;
      if (menu.selectedIndex < 0) menu.value = st.sort.key + ':' + (col(st.sort.key).first || 'asc');
      count.textContent = (list.length === all.length ? all.length : list.length + ' of ' + all.length) + ' ' + word + 's';
      said = SAID[st.sort.key][st.sort.dir === 'asc' ? 0 : 1];
      line.hidden = api.newestFirst;
      line.querySelector('span').textContent = 'Sorted by ' + (st.sort.key === 'name' && tab === 'links' ? 'title' : col(st.sort.key).label.toLowerCase()) + (said ? ', ' + said : '');
      out.replaceChildren();
      if (opts.before) opts.before(api, list);
      if (!list.length) {
        out.append(h('div', { class: 'card' }, h('div', { class: 'empty' }, [
          h('p', { text: st.q ? 'No ' + word + 's match \u2018' + st.q + '\u2019' : 'No ' + word + 's of this kind yet.' }),
          st.q ? h('button', { type: 'button', class: 'btn outline sm', text: 'Clear', onclick: function () { input.value = ''; st.q = ''; draw(); input.focus(); } }) : null
        ])));
        return;
      }
      opts.render(out, list, api);
    }
    input.addEventListener('input', function () { st.q = input.value.trim(); draw(); });
    menu.addEventListener('change', function () { var v = menu.value.split(':'); api.setSort(v[0], v[1]); });
    if (opts.setup) opts.setup(api);
    draw();
    return api;
  }

  window.D4 = { h: h, icon: icon, page: page, row: row, head: head, sizeText: sizeText, timeInDay: timeInDay, bucket: bucket,
    fileIcon: fileIcon, linkIcon: linkIcon, fileName: fileName, download: download, copy: copy, ticketCell: ticketCell,
    linkMain: linkMain, when: when, keep: keep };
})();
