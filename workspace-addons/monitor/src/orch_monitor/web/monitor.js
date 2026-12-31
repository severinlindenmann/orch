// The Monitor page (ORCH-3562, owner picked page C on 9 Dec, Lean numbers): one plain sentence first, the four numbers
// of a computer with their trend (processor, memory, disk, helpers) and the rest behind Details, helpers by ticket,
// what can go, what happened, the rules with their last action, and with more than one computer a switch plus the
// every-computer overview. It only reads its own server (GET api/page); words come ready from the page model
// (page.py / words.py), so the page, Home and the phone say the same. A click (stop, remove, rule on or off) is
// `orch monitor act <verb> -- <target>`, run by the dashboard as the person (postMessage `orch.act`).
// All text is set with textContent; the look is the master kit only (widgets.css, Monitor).
(() => {
  'use strict';
  const P = document.documentElement.dataset.prefix || '';
  const $ = id => document.getElementById(id);
  const embedded = window.parent !== window;
  const TONE = {near: 'is-near', full: 'is-full'};
  const WHAT = {stop: 'Stopped', lower: 'Slowed down', raise: 'Full speed again', clean: 'Removed', on: 'Rule turned on', off: 'Rule turned off'};
  let model = null, busy = false, sel = null, seenAt = 0, span = 'hour';
  const SPANS = [['hour', 'Hour', 'Last hour'], ['day', 'Day', 'Last 24 hours'], ['month', 'Month', 'Last 30 days']];

  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === 'className') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : v);
    }
    n.append(...kids.flat().filter(x => x != null && x !== false));
    return n;
  }
  const stamp = v => (window.UI?.stamp ? window.UI.stamp(v) : String(v || ''));
  const ticketLink = (key, title) => {
    const a = h('a', {href: '/#ticket/' + encodeURIComponent(key), target: embedded ? '_top' : null});
    a.append(h('span', {className: 'key', text: key}), title ? ' ' + title : '');
    return a;
  };
  // a ticket key inside a sentence becomes its link; the rest stays plain text
  function withKeys(text) {
    const out = [];
    let last = 0;
    for (const m of String(text || '').matchAll(/\b[A-Z][A-Z0-9]{1,9}-\d{1,6}\b/g)) {
      if (m.index > last) out.push(text.slice(last, m.index));
      out.push(ticketLink(m[0]));
      last = m.index + m[0].length;
    }
    out.push(text.slice(last));
    return out;
  }

  // ---- talking to the dashboard ----
  const asked = new Map();
  addEventListener('message', e => {
    const d = e.data;
    if ((e.origin !== location.origin && !(window.OrchFrame || {}).on) || e.source !== window.parent || !d || typeof d !== 'object' || !asked.has(d.id)) return;
    if (d.type === 'orch.act.done') asked.get(d.id)({ok: true, answer: d.answer});
    else if (d.type === 'orch.act.failed') asked.get(d.id)({ok: false, error: typeof d.error === 'string' ? d.error.slice(0, 300) : ''});
  });
  function ask(msg, ms) {
    return new Promise(resolve => {
      const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), b => (b % 36).toString(36)).join('');
      const timer = setTimeout(() => finish({ok: false, error: 'The dashboard did not answer. Reload the page and try again.'}), ms);
      function finish(r) { clearTimeout(timer); asked.delete(id); resolve(r); }
      asked.set(id, finish);
      window.parent.postMessage({...msg, id, chan: (window.OrchFrame || {}).chan}, location.origin);
    });
  }
  function say(text, kind) {
    $('local-feedback').textContent = text;
    if (window.UI?.toast) window.UI.toast(text, null, kind);
  }
  async function act(a, control) {
    if (!embedded) { say('Open Monitor from the dashboard to change it.', 'error'); return; }
    if (busy) return;
    busy = true;
    if (control) control.disabled = true;
    const r = await ask({type: 'orch.act', verb: a.verb, target: a.target}, 60000);
    busy = false;
    if (r.ok) say((WHAT[a.verb] || 'Done') + '.');
    else say(r.error || 'That did not work. Nothing was changed.', 'error');
    await load(true);
  }
  const button = (a, cls) => a.show
    ? h('button', {className: cls, type: 'button', text: a.label, onclick: () => showPart(a.show)})
    : h('button', {className: cls, type: 'button', 'data-owner-act': '', text: a.label, onclick: e => act(a, e.currentTarget)});
  function showPart(id) {
    const part = document.getElementById(id);
    if (!part) return;
    part.scrollIntoView({block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
    part.querySelector('h2')?.focus?.({preventScroll: true});
  }

  // ---- drawing ----
  function meter(b) {
    const bar = h('div', {className: 'progress ' + (TONE[b.tone] || ''), role: 'progressbar', 'aria-label': b.label,
      'aria-valuenow': String(b.pct), 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuetext': b.value});
    bar.style.setProperty('--value', b.pct + '%');
    bar.append(h('span'));
    return h('div', {className: 'mon-meter'},
      h('div', {className: 'progress-text'}, h('strong', {text: b.label}), h('span', {text: b.value})),
      b.pct == null ? null : bar);
  }
  function switcher(m) {
    if (m.computers.length < 2) return null;
    const pick = id => () => { sel = id; draw(model); };
    const row = h('div', {className: 'segmented', role: 'group', 'aria-label': 'Computer'},
      m.computers.map(c => h('button', {className: 'btn', type: 'button', text: c.name, 'aria-pressed': String(sel === c.id), onclick: pick(c.id)})),
      h('button', {className: 'btn', type: 'button', text: 'All ' + m.computers.length, 'aria-pressed': String(sel === '*'), onclick: pick('*')}));
    return row;
  }
  function sentenceCard(s) {
    const acts = s.actions.map(a => button(a, a.primary ? 'btn primary sm' : 'btn outline sm'));
    return h('section', {className: 'card', 'aria-label': 'Now'}, h('div', {className: 'pad stack-sm'},
      h('p', {className: 'mon-say'}, h('strong', {text: s.say})),
      s.more ? h('p', {className: 'muted'}, withKeys(s.more)) : null,
      acts.length ? h('div', {className: 'row'}, acts) : null));
  }
  // The live card (ORCH-3681, owner 10 Dec: charts on the live numbers, challenged once): per number a big value, one
  // state word and an area chart on a fixed scale with the rule's limit dashed; Hour, Day or Month redraws the charts
  // (the big numbers stay "now"). Disk in the Hour view is a capacity bar: it hardly moves in an hour.
  // ORCH-4802: the kit's one date and time format (24 h), never the browser language's
  const dayName = t => window.UI.stamp(new Date(t * 1000), {time: false});
  const tfmt = t => (span === 'month' ? dayName(t) : span === 'day' ? window.UI.stamp(new Date(t * 1000)) : window.UI.clock(new Date(t * 1000)));
  function unitFmt(n) {
    if (n.chart.key === 'disk_free_gb') return v => (v < 10 ? v.toFixed(1) : Math.round(v)) + ' GB free';
    if (n.chart.key === 'helpers') return v => Math.round(v) + ' running';
    return v => Math.round(v) + '%';
  }
  function capacity(n) {
    const used = 100 - Math.max(0, Math.min(100, (Number(n.chart.now) || 0) / Math.max(1e-9, n.chart.max) * 100));
    const bar = h('div', {className: 'mon-cap ' + (TONE[n.tone] || ''), role: 'img', 'aria-label': n.label + ': ' + n.value + (n.sub ? ', ' + n.sub : '')});
    bar.style.setProperty('--used', used.toFixed(1) + '%');
    if (n.chart.limit && n.chart.max > n.chart.limit) bar.style.setProperty('--limit', (100 - n.chart.limit / n.chart.max * 100).toFixed(1) + '%');
    bar.append(h('span'));
    return bar;
  }
  function tile(n, r) {
    const head = h('div', {className: 'mon-tile-h'}, h('span', {className: 'mon-tile-label', text: n.label}),
      h('span', {className: 'mon-state ' + (TONE[n.tone] || ''), text: n.state}));
    const big = h('p', {className: 'mon-big'}, h('strong', {text: n.big}), ' ', h('span', {text: n.unit}));
    const box = h('div', {className: 'mon-tile'}, head, big, h('p', {className: 'mon-sub', text: n.sub || '\u00a0'}));
    if (!n.chart) return box;
    if (n.chart.key === 'disk_free_gb' && span === 'hour') { box.append(capacity(n)); return box; }
    if (!r || !window.UI?.areaChart) return box;
    const pts = r.points.map(p => ({t: p.t, v: p[n.chart.key]}));
    const max = n.chart.key === 'helpers' ? Math.max(n.chart.max, ...pts.map(p => p.v || 0)) : n.chart.max;
    box.append(window.UI.areaChart(pts, {start: r.start, end: r.end, step: r.step || 0, gap: r.step ? 0 : 300, max, limit: n.chart.limit, tone: n.tone,
      label: n.label + ', ' + SPANS.find(x => x[0] === span)[2].toLowerCase(), fmt: unitFmt(n), tfmt}));
    return box;
  }
  function axis(r) {
    if (!r) return null;
    const startWord = span === 'hour' ? '60 min ago' : span === 'day' ? '24 hours ago' : '30 days ago';
    const late = r.first && r.first - r.start > (span === 'hour' ? 120 : span === 'day' ? 3600 : 86400);
    return h('div', {className: 'mon-axis'},
      h('span', {text: late ? 'History starts ' + (span === 'month' ? dayName(r.first) : window.UI.stamp(new Date(r.first * 1000))) : startWord}),
      h('span', {text: 'now'}));
  }
  function numbersCard(v) {
    if (!v.numbers.length) return null;
    const ranges = v.ranges || null;
    const r = ranges ? ranges[span] : null;
    const pick = id => () => { span = id; draw(model); };
    const switcher = ranges ? h('div', {className: 'segmented', role: 'group', 'aria-label': 'Time span'},
      SPANS.map(([id, word]) => h('button', {className: 'btn sm', type: 'button', text: word, 'aria-pressed': String(span === id), onclick: pick(id)}))) : null;
    const card = h('section', {className: 'card'},
      h('div', {className: 'card-h'}, h('h2', {text: ranges ? SPANS.find(x => x[0] === span)[2] : 'Now'}), h('span', {className: 'grow'}),
        h('span', {className: 'meta', text: 'Updated ' + stamp(model.generated_at)}), switcher),
      h('div', {className: 'pad'}, h('div', {className: 'mon-live'}, v.numbers.map(n => tile(n, r))), axis(r)));
    if (v.details.length) {
      // E2E r12 #23: the facts show plainly under the numbers, no "Details" toggle (owner rule)
      card.append(h('div', {className: 'mon-details'},
        h('dl', {className: 'mon-facts'}, v.details.map(f => h('div', null, h('dt', {text: f.label}), h('dd', {text: f.value}))))));
    }
    return card;
  }
  function helpersCard(hp, name) {
    const rows = hp.rows.map(r => h('div', {className: 'mon-ticket'},
      h('div', null, h('h3', {className: 'truncate'}, ticketLink(r.ticket, r.title)),
        h('p', {className: 'meta', text: r.programs + (r.left_over ? ' · left over, its run ended' : '') + (r.note ? ' · ' + r.note : '')})),
      r.action ? button(r.action, 'btn outline sm') : h('span', {className: 'meta nowrap', text: r.since ? 'since ' + stamp(r.since) : ''}),
      h('div', {className: 'mon-bars'}, r.bars.map(meter))));
    if (!rows.length) rows.push(h('div', {className: 'mon-ticket'}, h('p', {className: 'muted', text: 'No helper works on ' + (name || 'this computer') + ' now.'})));
    if (hp.other) rows.push(h('div', {className: 'mon-ticket'},
      h('div', null, h('h3', {text: hp.other.title}), h('p', {className: 'meta', text: hp.other.text})),
      h('span', {className: 'meta nowrap', text: hp.other.tag})));
    return h('section', {className: 'card'},
      h('div', {className: 'card-h'}, h('h2', {text: name ? 'Helpers on ' + name : 'Helpers on this computer'}), h('span', {className: 'grow'}), h('span', {className: 'meta', text: hp.meta})),
      rows);
  }
  function canGoCard(list) {
    if (!list.length) return null;
    return h('section', {className: 'card', id: 'can-go'},
      h('div', {className: 'card-h'}, h('h2', {text: 'What can go', tabindex: '-1'})),
      list.map(c => h('div', {className: 'list-row'},
        h('div', {className: 'grow'}, h('p', {text: c.text + ' · ' + c.size}), h('p', {className: 'meta', text: c.note})),
        c.action ? button(c.action, 'btn outline sm') : null)));
  }
  function feedCard(list) {
    const rows = list.map(f => h('div', {className: 'list-row'}, h('span', {className: 'mon-when', text: stamp(f.at)}), h('span', {className: 'grow'}, withKeys(f.text), f.times > 1 ? h('span', {className: 'meta', text: ' · ' + f.times + '×'}) : null)));
    if (!rows.length) rows.push(h('div', {className: 'list-row'}, h('span', {className: 'muted', text: 'Nothing happened yet. Monitor writes here what its rules do.'})));
    return h('section', {className: 'card'}, h('div', {className: 'card-h'}, h('h2', {text: 'What happened'})), h('div', {className: 'mon-feed'}, rows));
  }
  function rulesCard(r) {
    const rows = r.rows.map(x => h('div', {className: 'mon-rule'},
      h('div', null, h('h3', {text: x.title}),
        x.then ? h('p', {className: 'mon-then', text: x.then}) : null,
        x.last ? h('p', {className: 'mon-then'}, 'Last: ' + stamp(x.last.at) + ', ', ...withKeys(x.last.text)) : null,
        x.who ? h('p', {className: 'mon-then'}, ...withKeys(x.who)) : null),
      h('div', {className: 'mon-rule-act'}, h('span', {className: 'pill ' + (x.pill_tone || ''), text: x.pill}),
        x.action ? button(x.action, 'btn outline sm') : null)));
    if (!rows.length) rows.push(h('div', {className: 'mon-rule'}, h('p', {className: 'muted', text: 'No rules yet.'})));
    return h('section', {className: 'card', id: 'rules'},
      h('div', {className: 'card-h'}, h('h2', {text: 'Rules'}), h('span', {className: 'grow'}), h('span', {className: 'meta', text: r.meta})), rows,
      r.more ? h('div', {className: 'mon-rule-more'}, h('p', {className: 'meta', text: r.more})) : null);
  }
  function overview(m) {
    const cards = m.overview.map(c => {
      const head = h('div', {className: 'mon-host-h'}, h('strong', {text: c.name}),
        h('span', {className: 'pill ' + (!c.up ? '' : c.tone === 'calm' ? 'done' : c.tone === 'unknown' ? '' : 'needs'), text: c.pill}));
      const body = [head, h('p', {className: 'meta', text: c.line})];
      if (!c.up) body.push(h('p', {className: 'meta', text: c.note + (c.last_seen ? ' Last seen ' + stamp(c.last_seen) + '.' : '')}));
      else body.push(...c.bars.map(meter));
      body.push(h('p', {className: 'meta', text: c.may}));
      const card = h('section', {className: 'card pad mon-host' + (c.up ? '' : ' is-off')}, body);
      return card;
    });
    return h('div', {className: 'mon-hosts'}, cards);
  }

  function draw(m) {
    if (!sel || (sel !== '*' && !m.views[sel])) sel = m.computers[0]?.id || null;
    const root = $('loaded');
    const parts = [switcher(m)];
    if (!sel) {
      parts.push(window.UI?.pageEmpty ? window.UI.pageEmpty({title: 'Nothing to watch yet', text: 'Monitor shows this computer here once its first check ran, in about 10 seconds.'})
        : h('p', {className: 'muted', text: 'Monitor shows this computer here once its first check ran.'}));
    } else if (sel === '*') {
      parts.push(overview(m));
    } else {
      const v = m.views[sel];
      parts.push(sentenceCard(v.sentence), numbersCard(v),
        h('div', {className: 'mon-grid'},
          h('div', {className: 'mon-col'}, helpersCard(v.helpers, sel === 'this' ? '' : m.computers.find(c => c.id === sel)?.name), canGoCard(v.can_go)),
          h('div', {className: 'mon-col'}, feedCard(v.feed))),
        rulesCard(m.rules));
    }
    const keep = document.activeElement && root.contains(document.activeElement) ? document.activeElement.textContent : null;
    root.replaceChildren(...parts.filter(Boolean));
    if (keep) [...root.querySelectorAll('button')].find(b => b.textContent === keep)?.focus({preventScroll: true});
  }

  function show(which) {
    for (const id of ['loading', 'error', 'loaded']) $(id).hidden = id !== which;
    $('view-region').setAttribute('aria-busy', String(which === 'loading'));
  }
  // the sentence for a failed read, never the server's raw answer or the browser's own words (ORCH-4856)
  const failText = (status, said, other) => window.UI?.failText ? window.UI.failText(status, said, other) : other || 'orch did not answer. Try again in a moment.';
  async function load(fresh) {
    let status = 0, said = '';
    try {
      const r = await fetch(P + '/api/page' + (fresh ? '?fresh=1' : ''), {cache: 'no-store'});
      status = r.status;
      if (!r.ok) { said = await r.text(); throw new Error('refused'); }
      model = await r.json();
      seenAt = Date.now();
      draw(model);
      show('loaded');
    } catch (e) {
      if (model) return;  // keep the last good page; the next look tries again
      console.error(e);
      $('error-text').textContent = failText(status, said) + ' Monitor keeps checking meanwhile.';
      show('error');
    }
  }
  $('retry').addEventListener('click', () => { show('loading'); load(true); });
  load(false);
  // a fresh look every 10 s (the checks run every 10 s), never while a click is on its way or the page is hidden
  setInterval(() => { if (!busy && !document.hidden && Date.now() - seenAt > 9000) load(false); }, 10000);
})();
