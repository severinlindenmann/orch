// The Work part of Usage (ORCH-4795, owner picked draft A "Two tabs" on 22 Dec): what the helpers did. By person, the
// last 7 days, and the skills and connections used. Nothing is asked for before Work is opened: these reads take
// seconds in a workspace with a long record, and Accounts must stay quick (ORCH-4438). Each card asks and fails on
// its own. The page only reads; all text is set with textContent; the look is the master kit only.
(() => {
  'use strict';
  const P = document.documentElement.dataset.prefix || '';
  const $ = id => document.getElementById(id);
  const embedded = window.parent !== window;
  const tabs = [...document.querySelectorAll('[role=tab][data-tab]')];
  const FOLD_AT = 4;  // this many not-used rows or more are folded into one row
  const AGAIN = 3000;  // a first read that is still running is asked for again
  const CHOICES = [['skills', 'Skills'], ['connections', 'Connections'], ['keys', 'Keys']];
  const BADGE = {look: 'badge attn', working: 'badge done', new: 'badge working'};
  const EMPTY = 'Your helpers’ work shows here after the first one has run.';
  let open = false, choice = 'skills', timer = 0;
  const unfolded = new Set();
  const seen = {}, failed = {}, asking = new Set();  // per card: its last good answer, why its last read failed

  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === 'className') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : v);
    }
    n.append(...kids.flat().filter(x => x != null && x !== false && x !== ''));
    return n;
  }
  const count = (n, one, many) => n + ' ' + (n === 1 ? one : many || one + 's');
  const cell = (label, value) => h('td', {className: 'numeric', 'data-label': label, text: String(value)});
  const head = (title, id, ...rest) => h('div', {className: 'card-h'}, h('h2', {id, text: title}), rest);
  // a ticket's title (a link inside the dashboard) and its key
  function ticket(t, strong) {
    const name = strong ? h('strong', {text: t.title || t.key}) : t.title || t.key;
    return h('div', {className: 'grow truncate', title: [t.title, t.key].filter(Boolean).join(' · ')},
      embedded && t.id ? h('a', {href: '/#ticket/' + encodeURIComponent(t.id), target: '_top'}, name) : name,
      t.key && t.title ? h('span', {className: 'meta', text: ' · ' + t.key}) : null);
  }

  // ---- the cards: each answers its nodes for a good answer ----
  function people(v) {
    const row = (p, total) => h('tr', {className: total ? 'is-total' : null}, h('td', {text: p.name}), cell('Finished', p.finished), cell('Open', p.open), cell('Helper time', p.time), cell('Cost at list price', p.cost));
    const names = ['Finished', 'Open', 'Helper time', 'Cost at list price'];
    return [head('By person', 'people-h', h('span', {className: 'meta', text: 'Last 30 days'})),
      v.people.length ? h('div', {className: 'table-wrap'}, h('table', {className: 'blk-table data-table'},
        h('caption', {className: 'sr-only', text: 'Tickets, helper time and cost by person, last 30 days'}),
        h('thead', {}, h('tr', {}, h('th', {scope: 'col', text: 'Person'}), names.map(n => h('th', {scope: 'col', className: 'numeric', text: n})))),
        h('tbody', {}, v.people.map(p => row(p)), row(v.everyone, true)))) : h('p', {className: 'meta pad', text: 'No tickets in the last 30 days.'}),
      v.tickets.length ? [h('div', {className: 'list-row is-head'}, h('strong', {className: 'grow', text: 'Cost most'}), h('span', {className: 'meta', text: 'Not a bill: work on a subscription costs nothing extra'})),
        v.tickets.map(t => h('div', {className: 'list-row'}, ticket(t), h('span', {text: t.cost})))] : null];
  }
  function week(v) {
    const top = head('Last 7 days', 'week-h', embedded ? h('a', {className: 'btn ghost sm push', href: '/#tickets', target: '_top', text: 'See all tickets'}) : null);
    if (v.empty) return [top, h('p', {className: 'meta pad', text: v.text})];
    const than = v.done_text.charAt(0).toLowerCase() + v.done_text.slice(1);
    const took = v.typical ? (v.done === 1 ? ' It took ' : ' Each took ') + v.typical + ' from new to done.' : '';
    return [top,
      h('p', {className: 'pad'}, h('strong', {text: v.done ? count(v.done, 'ticket') + ' done' : 'No ticket done'}), ', ' + than + '.' + took),
      v.done_rows.length ? h('div', {role: 'list', 'data-density': 'compact'}, v.done_rows.map(t => h('div', {className: 'list-row', role: 'listitem'}, ticket(t, true)))) : null,
      v.more ? h('p', {className: 'meta pad', text: 'and ' + v.more + ' more'}) : null,
      h('div', {className: 'list-row is-head'}, h('strong', {className: 'grow', text: 'Blocked now'}), h('span', {className: 'meta', text: v.stuck ? String(v.stuck) : 'Nothing is blocked'})),
      v.stuck_rows.map(t => h('div', {className: 'list-row'}, ticket(t, true), h('span', {className: 'badge attn', text: t.why}))),
      v.stuck_more ? h('p', {className: 'meta pad', text: 'and ' + v.stuck_more + ' more'}) : null];
  }
  function lastUsed(r) {
    if (r.last_seen) return window.UI.stamp(r.last_seen, {time: false});
    return r.health === 'unknown' ? 'Can’t tell yet' : '–';
  }
  function used(v) {
    const rows = v[choice], idle = rows.filter(r => r.health === 'idle');
    const fold = idle.length >= FOLD_AT && idle.length < rows.length && !unfolded.has(choice);
    const line = r => h('tr', {tabindex: '-1', 'data-name': r.name},
      h('td', {}, h('strong', {text: r.name}), r.note ? h('span', {className: 'subline', text: r.note}) : null),
      h('td', {'data-label': 'From', text: r.from}), h('td', {'data-label': 'Last used', text: lastUsed(r)}),
      cell('Used', r.uses == null ? '–' : r.uses), h('td', {'data-label': 'State'}, h('span', {className: BADGE[r.health] || 'badge', text: r.state})));
    const none = choice === 'connections' && !v.connections_known ? 'Not measured yet.' : 'None used in the last 30 days.';
    return [head('Skills and connections used', 'used-h', h('span', {className: 'meta', text: 'Last 30 days'}),
      h('div', {className: 'segmented push', role: 'group', 'aria-label': 'Show'}, CHOICES.map(([id, label]) =>
        h('button', {type: 'button', className: 'btn', 'data-pick': id, 'aria-pressed': String(id === choice), onclick: () => { choice = id; draw('used'); document.querySelector('[data-pick=' + id + ']').focus(); }},
          label + ' ', h('span', {className: 'seg-count', text: String(v[id].length)}))))),
      v.lost || v.partial ? h('p', {className: 'meta pad', text: v.lost || v.partial}) : null,
      rows.length ? h('div', {className: 'table-wrap'}, h('table', {className: 'blk-table data-table'},
        h('caption', {className: 'sr-only', text: 'What helpers used in the last 30 days'}),
        h('thead', {}, h('tr', {}, ['Name', 'From', 'Last used'].map(n => h('th', {scope: 'col', text: n})), h('th', {scope: 'col', className: 'numeric', text: 'Used'}), h('th', {scope: 'col', text: 'State'}))),
        h('tbody', {}, rows.filter(r => !fold || r.health !== 'idle').map(line),
          fold ? h('tr', {}, h('td', {colspan: '5'}, h('button', {type: 'button', className: 'btn ghost sm', text: 'Show ' + idle.length + ' not used in 30 days', onclick: () => {
            unfolded.add(choice);
            draw('used');
            [...$('used').querySelectorAll('tr[data-name]')].find(r => r.dataset.name === idle[0].name)?.focus();
          }}))) : null))) : h('p', {className: 'meta pad', text: none})];
  }
  const CARDS = {people: [people, 'By person'], week: [week, 'Last 7 days'], used: [used, 'Skills and connections used']};

  function draw(name) {
    const [build, title] = CARDS[name], v = seen[name], box = $(name);
    box.setAttribute('aria-busy', String(!v && !failed[name]));
    const trouble = failed[name] ? h('div', {className: 'banner attn', role: 'alert'}, h('p', {className: 'grow', text: failed[name] + (v ? ' These are the last ones it read.' : '')}),
      h('button', {type: 'button', className: 'btn outline sm', text: 'Try again', onclick: () => read(name)})) : null;
    if (v) box.replaceChildren(...[trouble, ...build(v)].flat(3).filter(Boolean));
    else box.replaceChildren(head(title, name + '-h'), trouble || h('div', {className: 'pad stack loading-mask', 'aria-hidden': 'true'},
      h('div', {className: 'skeleton line'}), h('div', {className: 'skeleton line'}), h('div', {className: 'skeleton line short'})));
    first();
  }
  // nothing recorded at all: one sentence instead of three empty cards
  function first() {
    const none = !!(seen.used?.first_day && seen.people && !seen.people.tickets.length && seen.week?.empty);
    for (const name of Object.keys(CARDS)) $(name).hidden = none;
    $('work-empty').hidden = !none;
  }

  async function read(name) {
    if (asking.has(name)) return;
    asking.add(name);
    let again = false;
    try {
      const r = await fetch(P + '/api/work/' + name, {cache: 'no-store'});
      if (!r.ok) throw new Error(r.status === 403 ? (await r.text()).slice(0, 200) : '');
      const answer = await r.json();
      if (answer.busy) again = true;
      else if (answer.error) throw new Error(answer.error);
      else { seen[name] = answer; delete failed[name]; }
    } catch (e) {
      failed[name] = e.message && !(e instanceof TypeError) ? e.message : 'Usage did not answer.';
    }
    asking.delete(name);
    if (again) { if (open) setTimeout(() => { if (open) read(name); }, AGAIN); return; }
    // a redraw never takes the focus from a control of this card
    const f = document.activeElement, keep = $(name).contains(f) ? f.dataset.pick || f.closest('tr')?.dataset.name : null;
    draw(name);
    if (keep) ([...$(name).querySelectorAll('[data-pick],tr[data-name]')].find(n => (n.dataset.pick || n.dataset.name) === keep))?.focus({preventScroll: true});
  }
  const readAll = () => { for (const name of Object.keys(CARDS)) read(name); };

  function show(tab) {
    const work = tab === 'work';
    for (const b of tabs) {
      const on = b.dataset.tab === (work ? 'work' : 'accounts');
      b.setAttribute('aria-selected', String(on));
      b.tabIndex = on ? 0 : -1;
    }
    $('p-accounts').hidden = work;
    $('p-work').hidden = !work;
    $('accounts-actions').hidden = work;
    if (work === open) return;
    open = work;
    clearInterval(timer);
    if (!open) return;
    if (!$('people')) {
      $('p-work').append(...Object.keys(CARDS).map(name => h('section', {className: 'card', id: name, 'aria-labelledby': name + '-h'})),
        h('section', {className: 'card pad', id: 'work-empty', hidden: true}, h('p', {text: EMPTY})));
      Object.keys(CARDS).forEach(draw);
    }
    readAll();
    timer = setInterval(() => { if (!document.hidden) readAll(); }, 30000);
  }
  // the tab is a place of its own (#work): the dashboard keeps it in the address, so Back and a link lead to it
  const place = () => show(location.hash === '#work' ? 'work' : 'accounts');
  const go = tab => { location.hash = tab === 'work' ? 'work' : 'accounts'; place(); };
  for (const b of tabs) {
    b.addEventListener('click', () => go(b.dataset.tab));
    b.addEventListener('keydown', e => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
      e.preventDefault();
      const to = e.key === 'Home' ? tabs[0] : e.key === 'End' ? tabs.at(-1) : tabs.find(t => t !== b);
      to.focus();
      go(to.dataset.tab);
    });
  }
  addEventListener('hashchange', place);
  place();
})();
