/* ORCH-4506 drafts: motion for Space tabs. One script for the three drafts (body[data-draft]):
   a Glide, b Settle, c Lift. Draft only: nothing is saved, the data is made up from the owner's pictures.
   Motion rules kept here: durations and curves come from the tokens (--dur-*, --ease-*), nothing above 240 ms,
   transform and opacity only (one height morph on the panel wrapper), nothing moves at idle, and with
   prefers-reduced-motion every change is instant. */
(() => {
  'use strict';
  const D = document.body.dataset.draft || 'a';
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const reduce = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  const css = n => getComputedStyle(document.body).getPropertyValue(n).trim();
  const ms = n => { const v = css(n); return v.endsWith('ms') ? parseFloat(v) : parseFloat(v) * 1000; };
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

  /* the overview page: fit each preview to its card */
  if (D === 'index') {
    const fit = () => $$('.d-frame').forEach(f => f.style.setProperty('--z', String(f.clientWidth / 1280)));
    addEventListener('resize', fit); fit();
    const say = m => $$('.d-frame iframe').forEach(f => f.contentWindow.postMessage(Object.assign({ d4506: 1 }, m), '*'));
    const tabs = $$('[data-all]');
    tabs.forEach(b => b.addEventListener('click', () => {
      tabs.forEach(x => x.setAttribute('aria-pressed', String(x === b)));
      say({ tab: b.dataset.all });
    }));
    const slowB = $('[data-all-slow]');
    slowB.addEventListener('click', () => { const on = slowB.getAttribute('aria-pressed') !== 'true'; slowB.setAttribute('aria-pressed', String(on)); say({ slow: on }); });
    return;
  }

  const root = document.getElementById('d-root');

  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const k in attrs || {}) {
      const v = attrs[k];
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    }
    kids.flat().forEach(c => { if (c != null && c !== false) el.append(c); });
    return el;
  }
  const ICONS = {
    grip: '<circle cx="9" cy="6" r="1.2"/><circle cx="15" cy="6" r="1.2"/><circle cx="9" cy="12" r="1.2"/><circle cx="15" cy="12" r="1.2"/><circle cx="9" cy="18" r="1.2"/><circle cx="15" cy="18" r="1.2"/>',
    ticket: '<path d="M4 6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v3a3 3 0 0 0 0 6v3a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-3a3 3 0 0 0 0-6z"/><path d="M10 9h4m-4 3h4m-4 3h2"/>',
    epic: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    down: '<path d="m6 9 6 6 6-6"/>',
    dots: '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    file: '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5"/>',
    back: '<path d="m15 18-6-6 6-6"/>',
    close: '<path d="M6 6l12 12M18 6 6 18"/>',
    link: '<path d="M10 14a4 4 0 0 0 6 .5l3-3a4 4 0 0 0-6-6l-1 1"/><path d="M14 10a4 4 0 0 0-6-.5l-3 3a4 4 0 0 0 6 6l1-1"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a1 1 0 0 1 1-1h10"/>',
    get: '<path d="M12 4v11m-5-5 5 5 5-5M5 20h14"/>',
    circle: '<circle cx="12" cy="12" r="8"/>',
  };
  function ic(name) {
    const s = h('span', { class: 'ic-wrap' });
    s.innerHTML = '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + ICONS[name] + '</svg>';
    return s;
  }
  const sep = () => h('span', { class: 'dot-sep', 'aria-hidden': 'true' }, '·');

  /* ---------- motion kit of the draft ---------- */
  let slow = 1;                 // draft control: Slow motion x4
  let take = [];                // what the last action played, for Replay
  const begin = () => { take = []; };
  function run(el, frames, dur, ease, o = {}) {
    const end = () => {
      if (o.hold && --o.hold._n <= 0) { o.hold._n = 0; o.hold.classList.remove('d-morph'); }
      if (o.temp) el.remove();
      if (o.done) o.done();
    };
    if (reduce() || !el.animate) { if (o.temp) el.remove(); if (o.done) o.done(); return Promise.resolve(); }
    if (o.hold) { o.hold._n = (o.hold._n || 0) + 1; o.hold.classList.add('d-morph'); }
    if (o.start) o.start();
    const a = el.animate(frames, { duration: ms(dur), easing: css(ease), delay: o.delay || 0, fill: 'both', pseudoElement: o.pseudo });
    a.playbackRate = 1 / slow;
    return a.finished.then(() => { a.cancel(); end(); }, () => { end(); });
  }
  function play(el, frames, dur, ease, o = {}) {
    if (o.rec !== false) take.push({ el, frames, dur, ease, o });
    return run(el, frames, dur, ease, o);
  }
  function replay() {
    take.slice().forEach(r => {
      if (r.o.temp && !r.el.isConnected) r.o.temp.append(r.el);
      if (r.el.isConnected) run(r.el, r.frames, r.dur, r.ease, r.o);
    });
  }
  /* CSS transitions and animations of the kit (menu, progress, hover) follow the slow motion control too */
  const pace = () => { if (document.getAnimations) document.getAnimations().forEach(a => { if (!a.id) a.playbackRate = 1 / slow; }); };
  document.addEventListener('transitionrun', pace, true);
  document.addEventListener('animationstart', pace, true);

  /* per draft: how a panel or a page leaves and enters. dir: 1 = to the right in tab order or deeper, -1 = back */
  const MOTION = {
    a: { size: '--dur-slow', flip: '--dur-slow',
      out: dir => [[{ opacity: 1, transform: 'none' }, { opacity: 0, transform: `translateX(${-16 * dir}px)` }], '--dur-fast', '--ease-exit'],
      in: dir => [[{ opacity: 0, transform: `translateX(${16 * dir}px)` }, { opacity: 1, transform: 'none' }], '--dur-base', '--ease-enter'],
      enter: [{ opacity: 0, transform: 'translateX(-12px)' }, { opacity: 1, transform: 'none' }],
      leave: [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateX(16px)' }] },
    b: { size: '--dur-settle', flip: '--dur-settle', stagger: true,
      out: () => [[{ opacity: 1 }, { opacity: 0 }], '--dur-fast', '--ease-exit'],
      in: dir => [[{ opacity: 0, transform: `translateY(${4 * dir}px)` }, { opacity: 1, transform: 'none' }], '--dur-base', '--ease-enter'],
      enter: [{ opacity: 0, transform: 'translateY(4px)' }, { opacity: 1, transform: 'none' }],
      leave: [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(-4px)' }] },
    c: { size: '--dur-slow', flip: '--dur-slow',
      out: () => [[{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'scale(.985)' }], '--dur-fast', '--ease-exit'],
      in: () => [[{ opacity: 0, transform: 'scale(.985)' }, { opacity: 1, transform: 'none' }], '--dur-base', '--ease-enter'],
      enter: [{ opacity: 0, transform: 'scale(.97)' }, { opacity: 1, transform: 'none' }],
      leave: [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(-8px) scale(.97)' }] },
  };
  const M = MOTION[D];

  /* Swap what a host shows: the old one stays where it was and leaves, the new one enters, and the host's height
     goes from the old to the new one, so nothing below jumps. */
  function swap(host, oldEl, newEl, dir, kind, lift = 0) {
    host.getAnimations({ subtree: true }).forEach(a => a.cancel());
    [...host.children].forEach(c => { if (c !== oldEl && c !== newEl) c.remove(); });
    const h0 = host.getBoundingClientRect().height;
    newEl.classList.remove('d-out'); newEl.inert = false; newEl.style.top = '';
    if (!oldEl || oldEl === newEl || reduce()) {
      if (oldEl && oldEl !== newEl) oldEl.remove();
      host.append(newEl);
      return;
    }
    oldEl.classList.add('d-out'); oldEl.inert = true;
    if (lift) oldEl.style.top = -lift + 'px';
    host.append(newEl);
    const h1 = host.getBoundingClientRect().height;
    if (kind !== 'page' && Math.abs(h1 - h0) > 1) play(host, [{ height: h0 + 'px' }, { height: h1 + 'px' }], M.size, '--ease-move', { hold: host });
    const o = M.out(kind === 'page' && D === 'b' ? -dir : dir), i = M.in(dir);
    play(oldEl, o[0], o[1], o[2], { temp: host, hold: kind === 'page' ? null : host });
    play(newEl, i[0], i[1], i[2], { delay: 70, hold: kind === 'page' ? null : host });
    if (M.stagger) $$('[data-st]', newEl).filter(e => !e.closest('.d-out')).slice(0, 6).forEach((e, n) =>
      play(e, [{ opacity: 0, transform: 'translateY(4px)' }, { opacity: 1, transform: 'none' }], '--dur-fast', '--ease-enter', { delay: 70 + n * 14 }));
  }

  /* FLIP: where everything marked data-flip was, and a move from there to where it is now */
  const rects = () => new Map($$('[data-flip]', root).map(e => [e.dataset.flip, e.getBoundingClientRect()]));
  function flip(before, o = {}) {
    $$('[data-flip]', root).forEach(e => {
      const b = before.get(e.dataset.flip); if (!b) return;
      const a = e.getBoundingClientRect(), dx = b.left - a.left, dy = b.top - a.top;
      if (Math.abs(dx) < .5 && Math.abs(dy) < .5) return;
      const fly = e.dataset.flip === o.fly;
      play(e, [{ transform: `translate(${dx}px,${dy}px)` }, { transform: 'none' }], fly ? '--dur-slow' : M.flip, '--ease-move',
        fly ? { start: () => e.classList.add('d-fly'), done: () => e.classList.remove('d-fly') } : {});
      if (fly && D === 'c') {                      // Lift: a soft trail where the row came from
        const t = h('div', { class: 'd-trail', 'aria-hidden': 'true', style: `left:${b.left}px;top:${b.top}px;width:${b.width}px;height:${b.height}px` });
        document.body.append(t);
        play(t, [{ opacity: .9, transform: 'none' }, { opacity: 0, transform: `translate(${-dx * .5}px,${-dy * .5}px)` }], '--dur-slow', '--ease-move', { temp: document.body });
      }
    });
  }
  function enter(el) {
    play(el, M.enter, '--dur-base', '--ease-enter');
    if (D === 'c' && el.classList.contains('plan-row')) {
      const g = h('span', { class: 'd-glow', 'aria-hidden': 'true' }); el.append(g);
      play(g, [{ opacity: .8 }, { opacity: 0 }], '--dur-slow', '--ease-move', { temp: el });
    }
  }
  /* take el out of the flow now; it fades where it was and then goes */
  function leave(el) {
    const r = el.getBoundingClientRect(), hr = root.getBoundingClientRect();
    el.remove();
    if (reduce()) return;
    el.classList.add('d-gone'); el.inert = true; el.removeAttribute('data-flip');
    Object.assign(el.style, { left: (r.left - hr.left) + 'px', top: (r.top - hr.top) + 'px', width: r.width + 'px', height: r.height + 'px' });
    root.append(el);
    play(el, M.leave, '--dur-exit', '--ease-exit', { temp: root });
  }

  /* numbers: A changes them at once, B rolls them, C lets every place that shows the number answer together */
  const NUMS = {}, V = {};
  function num(key) {
    const el = h('span', { class: 'd-num', 'data-n': key }, h('span', {}, V[key] == null ? '' : String(V[key])));
    (NUMS[key] = NUMS[key] || []).push(el);
    return el;
  }
  function setNum(key, v) {
    v = String(v);
    if (V[key] === v) return;
    const up = Number(v) > Number(V[key]), first = V[key] == null;
    V[key] = v;
    (NUMS[key] || []).forEach(el => {
      const inner = el.firstChild, old = inner.textContent;
      inner.textContent = v;
      if (first || !el.isConnected) return;
      if (D === 'b') {
        const y = up ? -70 : 70, g = h('span', { class: 'd-num-ghost', 'aria-hidden': 'true' }, old);
        el.append(g);
        play(g, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: `translateY(${y}%)` }], '--dur-exit', '--ease-exit', { temp: el });
        play(inner, [{ opacity: 0, transform: `translateY(${-y}%)` }, { opacity: 1, transform: 'none' }], '--dur-settle', '--ease-enter');
      } else if (D === 'c') {
        play(el, [{ transform: 'scale(1)' }, { transform: 'scale(1.2)', offset: .4 }, { transform: 'scale(1)' }], '--dur-settle', '--ease-move');
      }
    });
  }
  const BARS = [];
  function bar(key) { const s = h('span'); BARS.push([s, key]); return h('span', { class: 'progress' }, s); }

  /* ---------- tabs: one builder for the Space and for the small ticket page ---------- */
  function Tabs({ key, label, tabs, panel, onChange }) {
    const pill = D === 'c';
    const list = h('div', { class: pill ? 'd-seg' : 'tabs space-tabs d-tabs', role: 'tablist', 'aria-label': label });
    const ink = pill
      ? h('span', { class: 'd-hl', 'aria-hidden': 'true' }, h('i', { class: 'd-hl-l' }), h('i', { class: 'd-hl-m' }), h('i', { class: 'd-hl-r' }))
      : h('span', { class: 'd-ink', 'aria-hidden': 'true' });
    list.append(ink);
    const host = h('div', { class: 'd-host' }), stage = h('div', { class: 'd-stage' }, host);
    const btns = {}, panels = {}, order = tabs.map(t => t.id);
    let cur = null, at = null;
    tabs.forEach(t => {
      btns[t.id] = h('button', { type: 'button', role: 'tab', id: `${key}-tab-${t.id}`, 'aria-selected': 'false', 'aria-controls': `${key}-panel-${t.id}`, tabindex: '-1', onclick: () => select(t.id) }, t.label, t.count);
      list.append(btns[t.id]);
    });
    function get(id) {
      if (!panels[id]) {
        const p = panel(id);
        p.classList.add('d-panel'); p.id = `${key}-panel-${id}`;
        p.setAttribute('role', 'tabpanel'); p.setAttribute('aria-labelledby', `${key}-tab-${id}`);
        panels[id] = p;
      }
      return panels[id];
    }
    const spot = () => { const b = btns[cur]; return { x: b.offsetLeft, w: b.offsetWidth }; };
    const parts = p => pill
      ? [[ink, `translateX(${p.x}px)`], [ink.children[1], `scaleX(${(p.w - 14) / 100})`], [ink.children[2], `translateX(${p.w - 8}px)`]]
      : [[ink, `translateX(${p.x}px) scaleX(${p.w / 100})`]];
    function mark(animate) {
      if (!cur || !list.isConnected) return;
      const to = spot(), from = at; at = to;
      parts(to).forEach(([el, t]) => { el.style.transform = t; });
      if (!animate || !from || (from.x === to.x && from.w === to.w)) return;
      if (D === 'b') {                               // Settle: the line fades from one tab to the other
        const g = ink.cloneNode(); g.style.transform = parts(from)[0][1]; list.append(g);
        play(g, [{ opacity: 1 }, { opacity: 0 }], '--dur-fast', '--ease-exit', { temp: list });
        play(ink, [{ opacity: 0 }, { opacity: 1 }], '--dur-base', '--ease-enter');
      } else {                                       // Glide and Lift: it travels and changes its width on the way
        const f = parts(from);
        parts(to).forEach(([el, t], n) => play(el, [{ transform: f[n][1] }, { transform: t }], '--dur-slow', '--ease-move'));
      }
    }
    /* a phone: the picked tab comes into view in the row of tabs */
    function show(b, instant) {
      const x = b.offsetLeft + b.offsetWidth / 2 - list.clientWidth / 2;
      if (list.scrollWidth > list.clientWidth + 1) list.scrollTo({ left: x, behavior: instant || reduce() ? 'auto' : 'smooth' });
    }
    function select(id, o = {}) {
      if (!btns[id] || id === cur) return;
      const prev = cur; cur = id;
      const dir = prev ? Math.sign(order.indexOf(id) - order.indexOf(prev)) : 1;
      if (!o.instant) begin();
      order.forEach(k => { btns[k].setAttribute('aria-selected', String(k === id)); btns[k].tabIndex = k === id ? 0 : -1; });
      mark(!o.instant && !!prev);
      if (o.instant || !prev) {
        host.getAnimations({ subtree: true }).forEach(a => a.cancel());
        const p = get(id); p.classList.remove('d-out'); p.inert = false;
        host.replaceChildren(p);
      } else {
        const stuck = list.closest('.d-top') && D === 'b' ? list.closest('.d-top') : list;
        const y0 = scrollY, over = Math.max(0, Math.round(stuck.getBoundingClientRect().bottom + parseFloat(css('--d-gap')) - host.getBoundingClientRect().top));
        swap(host, panels[prev], get(id), dir, 'tab', over);
        if (over) scrollTo(0, y0 - over);
      }
      show(btns[id], o.instant);
      if (onChange) onChange(id, o);
    }
    list.addEventListener('keydown', e => {
      const n = order.indexOf(cur);
      const to = e.key === 'ArrowRight' ? order[(n + 1) % order.length] : e.key === 'ArrowLeft' ? order[(n + order.length - 1) % order.length]
        : e.key === 'Home' ? order[0] : e.key === 'End' ? order[order.length - 1] : null;
      if (!to) return;
      e.preventDefault(); select(to); btns[to].focus();
    });
    return { list, stage, host, btns, select, place: () => { at = null; mark(false); }, fit: () => mark(true), get cur() { return cur; } };
  }

  /* ---------- the data (made up, from the owner's pictures of World Trip 2027) ---------- */
  const STAGES = [['now', 'Now'], ['next', 'Next'], ['later', 'Later'], ['idea', 'Ideas']];
  const HIDDEN_DONE = 17;
  const S = {
    seq: 0,
    rows: [
      { id: 't30', kind: 'epic', key: 'PER-30', title: 'Travel Planning 2027', sub: '17 of 18', state: 'Waiting', files: 4, stage: 'now' },
      { id: 't165', kind: 'ticket', key: 'PER-165', title: 'Insurance check for the 2027 sabbatical trip and ETI contract request to Anett', sub: '13 of 13 steps', asks: true, files: 3, stage: 'now' },
      { id: 't173', kind: 'ticket', key: 'PER-173', title: 'Best cards to pay on the 2027 world trip: compare Cumulus, Revolut, Yuh, Alpian and others', sub: '5 of 6 steps', asks: true, files: 2, stage: 'now' },
      { id: 'd1', kind: 'todo', title: 'Book the vaccination appointments', stage: 'next' },
      { id: 'x1', kind: 'todo', title: 'Renew both passports', files: 1, stage: 'now', done: true },
      { id: 'x2', kind: 'ticket', key: 'PER-110', title: 'Planungskarte: Fragen, Ablage und Entscheide beantworten', sub: '4 of 4 steps', stage: 'now', done: true },
      { id: 'x3', kind: 'todo', title: 'Tell the landlord about the sublet', stage: 'now', done: true },
    ],
    questions: [
      { id: 'q1', row: 't165', key: 'PER-165', from: 'Insurance check for the 2027 sabbatical trip', q: 'Ask Anett for the ETI contract now, or wait for the insurer\'s offer?',
        text: 'The insurer answers by 8 Jan. Asking now saves about two weeks; the contract may need one change after the offer.', opts: ['Ask Anett now', 'Wait for the offer'] },
      { id: 'q2', row: 't173', key: 'PER-173', from: 'Best cards to pay on the 2027 world trip', q: 'Which two cards should come on the trip?',
        text: 'Revolut and Yuh cost the least across the 14 countries on the route. Alpian is better only for larger cash withdrawals.', opts: ['Revolut and Yuh', 'Revolut and Alpian', 'Show me the table first'] },
    ],
    answered: [],
    files: [
      { row: 't30', name: 'route-map-2027.png', size: '1.2 MB', when: '2 days ago', day: 'This week', kind: 'map' },
      { row: 't30', name: 'travel-budget-2027.xlsx', size: '48 KB', when: '2 days ago', day: 'This week', kind: 'table', lines: [['Month', 'Budget'], ['February, Japan', 'CHF 6,400'], ['March, Vietnam', 'CHF 3,900'], ['April, New Zealand', 'CHF 7,200']] },
      { row: 't30', name: 'packing-list-2026-12-10.md', size: '3 KB', when: '8 days ago', day: 'Earlier', kind: 'text', lines: ['Packing list', 'Two backpacks of 40 litres, nothing checked in.', 'Papers: passports, vaccination cards, two copies of each.', 'One warm layer each for New Zealand and Patagonia.'] },
      { row: 't30', name: 'visa-rules-by-country.pdf', size: '220 KB', when: '9 days ago', day: 'Earlier', kind: 'text', lines: ['Visa rules by country', 'Japan, New Zealand, Chile, Argentina: no visa for stays under 90 days.', 'Vietnam: e-visa, ask 3 weeks before arrival.', 'Australia: electronic permit, ask 1 week before arrival.'] },
      { row: 't165', name: 'insurance-offers-compared.pdf', size: '310 KB', when: 'yesterday', day: 'Yesterday', kind: 'text', lines: ['Three offers for six months away', 'Offer 1: full health cover abroad, CHF 148 a month.', 'Offer 2: health cover with CHF 500 own share, CHF 96 a month.', 'Offer 3: answer expected by 8 Jan.'] },
      { row: 't165', name: 'eti-contract-request.md', size: '2 KB', when: 'yesterday', day: 'Yesterday', kind: 'text', lines: ['Request to Anett', 'Please extend the ETI contract to cover 4 Feb to 1 Sep 2027.', 'Both travellers, worldwide, with return transport.'] },
      { row: 't165', name: 'coverage-table.csv', size: '6 KB', when: '3 days ago', day: 'This week', kind: 'table', lines: [['Cover', 'Offer 1', 'Offer 2'], ['Health abroad', 'Full', 'CHF 500 own share'], ['Luggage', 'CHF 4,000', 'CHF 2,000'], ['Cancellation', 'Yes', 'Yes']] },
      { row: 't173', name: 'card-fees-compared.csv', size: '4 KB', when: '3 days ago', day: 'This week', kind: 'table', lines: [['Card', 'Paying abroad', 'Cash abroad'], ['Revolut', '0%', '2% above CHF 200'], ['Yuh', '0.95%', 'CHF 4.90'], ['Alpian', '0.2%', 'Free'], ['Cumulus', '1.7%', 'CHF 5']] },
      { row: 't173', name: 'card-pick-note-2026-12-15.md', size: '2 KB', when: '3 days ago', day: 'This week', kind: 'text', lines: ['Which cards to take', 'Revolut for paying, Yuh as the second card.', 'Keep Cumulus at home: highest fee on every route.'] },
      { row: 'x1', name: 'passport-form-filled.pdf', size: '140 KB', when: '3 weeks ago', day: 'Earlier', kind: 'text', lines: ['Passport renewal', 'Both forms filled and signed.', 'Appointment at the passport office: done on 27 Nov.'] },
    ],
  };
  const ORDER = ['yesterday', '2 days ago', '3 days ago', '8 days ago', '9 days ago', '3 weeks ago'];
  S.files.sort((a, b) => ORDER.indexOf(a.when) - ORDER.indexOf(b.when));
  S.links = [
    { row: 't165', name: 'ETI travel cover', at: 'example-assist.ch/travel/long-stay', when: 'yesterday', day: 'Yesterday' },
    { row: 't165', name: 'Offer 2, health cover abroad', at: 'example-insurance.ch/offers/long-stay-2027', when: 'yesterday', day: 'Yesterday' },
    { row: 't173', name: 'Yuh fees', at: 'example-bank.ch/fees/abroad', when: '3 days ago', day: 'This week' },
    { row: 't173', name: 'Revolut cash limits', at: 'example-cards.com/limits', when: '3 days ago', day: 'This week' },
    { row: 't30', name: 'Japan rail pass prices', at: 'example-rail.jp/pass/prices', when: '8 days ago', day: 'Earlier' },
    { row: 't30', name: 'Vietnam e-visa form', at: 'example-visa.vn/apply', when: '9 days ago', day: 'Earlier' },
  ];
  S.chat = [
    { me: true, when: 'yesterday 18:20', text: 'What is still open before we can book the second flight?' },
    { when: 'yesterday 18:24', text: 'Two things. The insurance: two offers are in, the third comes by 8 Jan. And the two cards for the trip. Both wait for you on Review.' },
    { me: true, when: 'yesterday 18:31', text: 'Good. Please put the visa dates next to the flights as well.' },
    { when: 'yesterday 19:02', text: 'Done. The visa dates are in travel-budget-2027.xlsx, one line per country.' },
  ];
  const TICKETS = {
    t30: { about: 'Everything for the 2027 trip in one place: the route, the budget, visas, insurance and what to pack.', earlier: 12,
      steps: [['Route through 14 countries agreed', 1], ['Budget per month set', 1], ['Visa rules checked for every country', 1], ['First flight booked', 1], ['Cards for the trip picked', 1], ['Insurance picked', 0]] },
    t165: { about: 'Find the insurance that covers six months away and ask Anett for the matching ETI contract.',
      steps: ['Read the current household and travel policies', 'List what the sabbatical changes', 'Ask three insurers for a long-stay offer', 'Compare the health cover abroad', 'Compare luggage and cancellation cover', 'Check the ETI rules for six months away', 'Draft the ETI contract request', 'Check the request against the 2027 rules', 'Put the offers in one table', 'Mark the cheapest full cover', 'Write the summary', 'Attach the three offers', 'Ask which way to go'].map(t => [t, 1]) },
    t173: { about: 'Compare what each card costs for paying and for cash in the 14 countries, and pick two.',
      steps: [['List the cards we have', 1], ['Collect the fees for paying abroad', 1], ['Collect the fees for cash abroad', 1], ['Compare them across the 14 countries', 1], ['Write the short note', 1], ['Order the two picked cards', 0]] },
    x2: { about: 'Answer the open questions on the planning card and put every file in its place.',
      steps: [['Collect the open questions', 1], ['Sort the files into the trip folder', 1], ['Write down each decision', 1], ['Answer the planning card', 1]] },
  };
  const rowOf = id => S.rows.find(r => r.id === id);
  const kindWord = r => r.kind === 'epic' ? 'Epic' : r.kind === 'ticket' ? 'Ticket' : 'To-do';

  /* ---------- the Space page ---------- */
  let space = null, spaceTabs = null, ticket = null, onTicket = null, savedScroll = 0;
  const lists = {}, rowEls = {};
  let doneList, addInput, cardsEl, reviewHost, waitingEl, answeredEl, reviewNav, waitWrap, qWord, tabCount, deck = 'waiting';

  function kindChip(r) {
    return h('span', { class: 'task-kind', 'data-kind': r.kind }, ic(r.kind === 'todo' ? 'check' : r.kind), kindWord(r), r.key ? h('span', { class: 'key' }, ' ' + r.key) : null);
  }
  function rowEl(r) {
    const title = h('button', { type: 'button', class: 'plan-row-t', 'data-row-t': r.id, onclick: e => openTicket(r, e.currentTarget) }, r.title);
    const sub = h('p', { class: 'meta plan-row-sub' }, kindChip(r));
    const add = (...x) => sub.append(sep(), ...x);
    if (r.sub) add(r.sub);
    if (r.asks && !r.done) add(h('a', { class: 'plan-ask', href: '#review', onclick: e => { e.preventDefault(); spaceTabs.select('review'); } }, 'Asks you'));
    else if (r.state && !r.done) add(r.state);
    if (r.files) add(r.files === 1 ? '1 file' : r.files + ' files');
    const lead = r.kind === 'todo'
      ? h('label', { class: 'plan-row-tick' }, h('input', { type: 'checkbox', checked: r.done, 'aria-label': (r.done ? 'Not done after all: ' : 'Mark done: ') + r.title, onchange: e => tick(r, e.currentTarget.checked) }))
      : h('span', { class: 'plan-row-glyph', 'data-kind': r.done ? 'done' : r.kind, title: 'Finished on its own ticket' }, ic(r.done ? 'check' : r.kind));
    const stageName = STAGES.find(s => s[0] === r.stage)[1];
    const chip = r.done ? null : h('details', { class: 'menu stage-chip' },
      h('summary', { class: 'stage-chip-btn', 'aria-label': `Stage: ${stageName}. Move it`, 'aria-haspopup': 'menu' }, h('span', { class: 'chip' }, stageName, ic('down'))),
      h('div', { class: 'menu-pop menu-right', role: 'menu' }, h('p', { class: 'eyebrow' }, 'Move to'),
        STAGES.map(([id, name]) => h('button', { type: 'button', class: 'menu-item', role: 'menuitem', 'aria-current': id === r.stage ? 'true' : null, onclick: e => { shut(e); moveTo(r, id); } },
          name, id === r.stage ? [h('span', { class: 'grow' }), ic('check')] : null))));
    const menu = h('details', { class: 'menu plan-row-menu' },
      h('summary', { class: 'btn ghost sm icon', 'aria-label': 'More for ' + r.title, 'aria-haspopup': 'menu' }, ic('dots')),
      h('div', { class: 'menu-pop menu-right', role: 'menu' },
        h('button', { type: 'button', class: 'menu-item', role: 'menuitem', onclick: e => { shut(e); openTicket(r, title); } }, r.key ? 'Open ' + r.key : 'Open it'),
        h('button', { type: 'button', class: 'menu-item', role: 'menuitem', onclick: e => { shut(e); takeOut(r); } }, 'Take it out of the space')));
    return h('li', { class: 'plan-row' + (r.done ? ' is-done' : ''), 'data-flip': 'row-' + r.id, 'data-st': true },
      h('span', { class: 'plan-row-grip', 'aria-hidden': 'true', title: r.done ? null : 'Drag to another place or stage' }, r.done ? null : ic('grip')),
      lead, h('div', { class: 'plan-row-main' }, title, sub),
      h('span', { class: 'plan-row-cells' }, r.done ? null : h('span', { class: 'plan-row-who' }, h('span', { class: 'who-chip none' }, 'Nobody yet')), chip),
      menu);
  }
  /* put a row's fresh element where its state says it belongs */
  function place(r, o = {}) {
    const old = rowEls[r.id], el = rowEl(r), list = r.done ? doneList : lists[r.stage];
    if (old && old.parentNode === list && !o.move) old.replaceWith(el);
    else { if (old) old.remove(); r.done ? list.prepend(el) : list.append(el); }
    rowEls[r.id] = el;
    return el;
  }

  function sync() {
    const open = S.rows.filter(r => !r.done).length, done = HIDDEN_DONE + S.rows.filter(r => r.done).length, q = S.questions.length;
    setNum('open', open); setNum('done', done); setNum('total', open + done); setNum('q', q); setNum('ans', S.answered.length || '');
    STAGES.forEach(([id]) => setNum('st-' + id, S.rows.filter(r => !r.done && r.stage === id).length));
    BARS.forEach(([el, key]) => { if (key === 'space') el.style.setProperty('--p', String(done / (open + done))); });
    if (qWord) qWord.textContent = q === 1 ? ' question waits for you' : ' questions wait for you';
    if (waitWrap) waitWrap.hidden = !q;
    if (tabCount && tabCount.hidden !== !q) { tabCount.hidden = !q; spaceTabs.fit(); }
    const side = $('[data-d-side]'); if (side) { side.textContent = String(q); side.hidden = !q; }
    if (cardsEl) $$('.qcard2', cardsEl).forEach((c, n) => $$('.d-acts .btn', c).forEach((b, m) => { b.className = 'btn sm ' + (n === 0 && m === 0 ? 'primary' : 'outline'); }));
  }

  function relayout(mut, o = {}) { begin(); const before = rects(); mut(); sync(); flip(before, o); }
  function moveTo(r, stage) {
    if (r.stage === stage) return;
    relayout(() => { r.stage = stage; place(r, { move: true }); }, { fly: 'row-' + r.id });
    $('summary', rowEls[r.id].querySelector('.stage-chip')).focus({ preventScroll: true });
  }
  function tick(r, done) {
    relayout(() => { r.done = done; place(r, { move: true }); }, { fly: 'row-' + r.id });
    $('input', rowEls[r.id]).focus({ preventScroll: true });
  }
  function addTask(title, stage) {
    const r = { id: 'n' + (++S.seq), kind: 'todo', title, stage };
    relayout(() => { S.rows.push(r); place(r); });
    enter(rowEls[r.id]);
  }
  function takeOut(r) {
    begin();
    const before = rects();
    leave(rowEls[r.id]); delete rowEls[r.id];
    S.rows.splice(S.rows.indexOf(r), 1);
    sync(); flip(before);
  }

  function spaceHead() {
    qWord = h('span', {}, ' questions wait for you');
    waitWrap = h('span', {}, h('a', { class: 'space-wait', href: '#review', onclick: e => { e.preventDefault(); spaceTabs.select('review'); } },
      h('span', { class: 'sdot', 'aria-hidden': 'true' }), h('span', {}, num('q'), qWord)), ' · ');
    return h('section', { class: 'space-head', 'aria-label': 'About this space' },
      h('span', { class: 'space-icon', 'aria-hidden': 'true' }, '🌍'),
      h('div', { class: 'space-head-main' },
        h('h1', { class: 'space-name' }, 'World Trip 2027'),
        h('p', { class: 'space-goal' }, 'The World Trip is over'),
        h('p', { class: 'meta' }, waitWrap, 'Ends 1 Sep 2027 · ', num('open'), ' open · No helper at work'),
        h('p', { class: 'meta' }, 'Its tickets are hidden on the Tickets list · ', h('a', { href: '#tickets' }, 'Show them'))),
      h('div', { class: 'progress-labeled space-head-prog' }, bar('space'), h('span', { class: 'progress-text' }, h('span', {}, num('done'), ' of ', num('total'), ' done'))),
      h('div', { class: 'space-head-acts' },
        h('button', { type: 'button', class: 'btn outline sm', onclick: () => { spaceTabs.select('work'); addInput.focus(); } }, ic('plus'), 'Add a task'),
        h('details', { class: 'menu' }, h('summary', { class: 'btn ghost sm icon', 'aria-label': 'More for this space', title: 'More for this space', 'aria-haspopup': 'menu' }, ic('dots')),
          h('div', { class: 'menu-pop menu-right', role: 'menu' },
            h('button', { type: 'button', class: 'menu-item', role: 'menuitem', onclick: shut }, 'Change name, goal or end'),
            h('button', { type: 'button', class: 'menu-item', role: 'menuitem', onclick: shut }, 'Its tickets on Tickets'),
            h('button', { type: 'button', class: 'menu-item', role: 'menuitem', onclick: shut }, 'Finish space')))));
  }

  function workPanel() {
    addInput = h('input', { class: 'input', id: 'd-add-in', placeholder: 'Add a task and press Enter. A pasted screenshot goes with it.', autocomplete: 'off', maxlength: '300' });
    const to = h('select', { class: 'select plan-add-to', id: 'd-add-to' }, STAGES.map(([id, name]) => h('option', { value: id, selected: id === 'next' }, name)));
    const form = h('form', { class: 'plan-add', onsubmit: e => { e.preventDefault(); const t = addInput.value.trim(); if (!t) { addInput.focus(); return; } addInput.value = ''; addTask(t, to.value); } },
      h('label', { class: 'sr-only', for: 'd-add-in' }, 'Add a task'), addInput,
      h('label', { class: 'sr-only', for: 'd-add-to' }, 'Where it lands'), to,
      h('button', { type: 'submit', class: 'btn outline' }, ic('plus'), 'Add'));
    const group = h('section', { class: 'plan-group', 'aria-label': 'Plan' },
      h('header', { class: 'plan-group-h' }, h('h2', {}, 'Plan'), h('span', { class: 'meta' }, num('done'), ' of ', num('total'), ' done')),
      form,
      h('div', { class: 'plan-cols', 'aria-hidden': 'true' }, h('span', {}, 'Task'), h('span', { class: 'plan-cols-ws' }, h('span', {}, 'Who'), h('span', {}, 'Stage')), h('span')),
      STAGES.map(([id, name]) => {
        lists[id] = h('ul', { class: 'plan-list' });
        return h('section', { class: 'plan-stage', 'aria-label': name }, h('h3', { class: 'plan-stage-h', 'data-flip': 'stage-' + id }, name, h('span', { class: 'count-n' }, num('st-' + id))), lists[id]);
      }));
    doneList = h('ul', { class: 'plan-list' });
    group.append(h('details', { class: 'plan-done', open: true },
      h('summary', { 'data-flip': 'done-h' }, ic('check'), h('span', {}, 'Done'), h('span', { class: 'count-n' }, num('done')), h('span', { class: 'grow' }), ic('down')),
      doneList, h('p', { class: 'meta plan-done-more', 'data-flip': 'done-more' }, HIDDEN_DONE + ' more')));
    S.rows.filter(r => !r.done).forEach(r => place(r));
    S.rows.filter(r => r.done).reverse().forEach(r => place(r));
    return h('div', { class: 'stack' }, group);
  }

  function qCard(q) {
    return h('article', { class: 'qcard2', 'data-flip': 'q-' + q.id, 'data-st': true, 'aria-label': q.q },
      h('p', { class: 'meta plan-row-sub' }, kindChip({ kind: 'ticket', key: q.key }), sep(), q.from),
      h('h3', {}, q.q), h('p', { class: 'd-soft' }, q.text),
      h('div', { class: 'd-acts' }, q.opts.map(o => h('button', { type: 'button', class: 'btn sm outline', onclick: () => answer(q, o) }, o))));
  }
  function upToDate() {
    return h('section', { class: 'card pad d-up', 'data-flip': 'q-none', 'aria-label': 'Nothing waits' }, h('strong', {}, 'You\'re up to date'),
      h('p', { class: 'd-soft' }, 'New cards appear here when a helper needs you.'),
      h('button', { type: 'button', class: 'btn sm outline', onclick: () => showDeck('answered') }, 'See answers'));
  }
  function answeredRow(a) {
    return h('div', { class: 'card-row', 'data-st': true }, h('span', { class: 'grow' }, h('p', {}, a.q.q), h('p', { class: 'meta' }, 'Ticket ' + a.q.key)), h('span', { class: 'chip' }, a.answer));
  }
  function fillAnswered() {
    answeredEl.replaceChildren(S.answered.length
      ? h('section', { class: 'card', 'aria-label': 'Answered' }, S.answered.map(answeredRow))
      : h('section', { class: 'card pad d-up' }, h('strong', {}, 'No answers yet'), h('p', { class: 'd-soft' }, 'What you answer in this space is listed here.')));
  }
  function showDeck(id) {
    if (id === deck) return;
    begin();
    const from = deck === 'waiting' ? waitingEl : answeredEl, to = id === 'waiting' ? waitingEl : answeredEl;
    deck = id;
    $$('button', reviewNav).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.show === id)));
    swap(reviewHost, from, to, id === 'answered' ? 1 : -1, 'sub');
  }
  function answer(q, text) {
    begin();
    const before = rects();
    leave($(`[data-flip="q-${q.id}"]`, cardsEl));
    S.questions.splice(S.questions.indexOf(q), 1);
    S.answered.unshift({ q, answer: text });
    const r = rowOf(q.row); if (r) { r.asks = false; r.state = 'Working'; if (rowEls[r.id]) place(r); }
    let none = null;
    if (!S.questions.length) { none = upToDate(); cardsEl.append(none); }
    fillAnswered(); sync(); flip(before);
    if (none) enter(none);
    const next = $('.qcard2 .btn', cardsEl) || $('.btn', cardsEl); if (next) next.focus({ preventScroll: true });
  }
  function reviewPanel() {
    cardsEl = h('div', { class: 'd-cards' }, S.questions.map(qCard));
    const first = $('.d-acts .btn', cardsEl); if (first) first.className = 'btn sm primary';
    waitingEl = h('div', {}, cardsEl);
    answeredEl = h('div', {}); fillAnswered();
    reviewHost = h('div', { class: 'd-host' }, waitingEl);
    reviewNav = h('nav', { class: 'segmented', 'aria-label': 'Show' },
      h('button', { class: 'btn sm', type: 'button', 'data-show': 'waiting', 'aria-pressed': 'true', onclick: () => showDeck('waiting') }, 'Waiting ', h('span', { class: 'meta' }, num('q'))),
      h('button', { class: 'btn sm', type: 'button', 'data-show': 'answered', 'aria-pressed': 'false', onclick: () => showDeck('answered') }, 'Answered ', h('span', { class: 'meta' }, num('ans'))));
    return h('div', { class: 'stack d-review' }, reviewNav, reviewHost);
  }

  function fileRow(f) {
    const name = h('a', { class: 'space-file-name', href: '#' + f.name, onclick: e => { e.preventDefault(); openPreview(f, e.currentTarget); } }, f.name);
    return h('div', { class: 'space-file', role: 'listitem', 'data-st': true }, h('span', { class: 'space-file-ic' }, ic('file')), name,
      h('span', { class: 'meta space-file-size' }, f.size), h('span', { class: 'meta space-file-when' }, f.when),
      h('button', { type: 'button', class: 'btn ghost sm', 'aria-label': 'Download ' + f.name }, 'Download'));
  }
  const COLS = { files: ['Name', 'Ticket', 'Size', 'Added'], links: ['Title or address', 'Ticket', 'Added'] };
  function place4(row) {
    const r = rowOf(row);
    return h('div', { class: 'space-list-places' }, h('span', { class: 'space-list-ticket truncate', title: r.title }, r.key ? [h('span', { class: 'key' }, r.key), ' '] : null,
      h('a', { href: '#ticket/' + r.id, onclick: e => { e.preventDefault(); openTicket(r, e.currentTarget); } }, r.title)));
  }
  function fileLine(f) {
    const cut = Math.max(1, f.name.length - 8);
    return h('div', { class: 'space-file space-list-row space-list-grid', role: 'listitem', 'data-st': true, 'data-find': f.name },
      h('span', { class: 'space-file-ic' }, ic('file')),
      h('a', { class: 'space-file-name space-list-fname', href: '#' + f.name, title: f.name, onclick: e => { e.preventDefault(); openPreview(f, e.currentTarget); } }, h('span', { class: 'space-list-fname-a' }, f.name.slice(0, cut)), h('span', { class: 'space-list-fname-b' }, f.name.slice(cut))),
      h('div', { class: 'space-list-facts' }, place4(f.row), h('span', { class: 'meta space-list-size' }, f.size), h('span', { class: 'meta space-list-when' }, f.when)),
      h('button', { type: 'button', class: 'btn ghost sm icon space-list-act', 'aria-label': 'Download ' + f.name, title: 'Download' }, ic('get')));
  }
  function linkLine(l) {
    const say = h('span', { class: 'sr-only', role: 'status' });
    const copy = h('button', { type: 'button', class: 'btn ghost sm icon space-list-act space-list-copy', 'aria-label': 'Copy link to ' + l.name, title: 'Copy link', onclick: () => {
      begin(); copy.replaceChildren(ic('check')); say.textContent = 'Copied'; play(copy.firstChild, M.enter, '--dur-base', '--ease-enter');
      setTimeout(() => { copy.replaceChildren(ic('copy')); say.textContent = ''; }, 1600);
    } }, ic('copy'));
    return h('div', { class: 'space-file space-list-row space-list-grid', role: 'listitem', 'data-st': true, 'data-find': l.name + ' ' + l.at },
      h('span', { class: 'space-file-ic' }, ic('link')),
      h('div', { class: 'space-list-main' }, h('div', { class: 'space-list-main-top' }, h('a', { class: 'space-list-title truncate', href: '#links', title: l.at, onclick: e => e.preventDefault() }, l.name)), h('span', { class: 'meta truncate space-list-addr' }, l.at)),
      h('div', { class: 'space-list-facts' }, place4(l.row), h('span', { class: 'meta space-list-when' }, l.when)), h('span', {}, copy, say));
  }
  function listPanel(tab, say, items, line) {
    const one = tab.slice(0, -1), count = h('span', { class: 'meta space-list-count', role: 'status' }, items.length + ' ' + tab);
    const days = [];
    items.forEach(x => { const day = x.day; let g = days.find(d => d.day === day); if (!g) days.push(g = { day, items: [] }); g.items.push(x); });
    const boxes = days.map(g => [h('h2', { class: 'rlog-day' }, g.day), h('div', { role: 'list' }, g.items.map(line))]);
    const none = h('p', { class: 'meta d-pad', hidden: true }, 'Nothing found. Try another word.');
    const find = h('input', { type: 'search', class: 'input', placeholder: 'Search ' + tab, 'aria-label': 'Search ' + tab, autocomplete: 'off', oninput: () => {
      const q = find.value.trim().toLowerCase(); let n = 0;
      boxes.forEach(([head, box]) => { let any = 0; [...box.children].forEach(x => { x.hidden = !x.dataset.find.toLowerCase().includes(q); x.style.display = x.hidden ? 'none' : ''; if (!x.hidden) any++; }); head.hidden = !any; n += any; });
      count.textContent = n + ' ' + (n === 1 ? one : tab); none.hidden = !!n;
    } });
    return h('div', { class: 'stack' }, h('p', { class: 'meta d-say' }, say),
      h('div', { class: 'list-tools space-list-tools' }, count, h('div', { class: 'space-list-find' }, find)),
      h('section', { class: 'plan-group space-list', 'data-tab': tab, 'aria-label': tab === 'files' ? 'Files' : 'Links' },
        h('div', { class: 'files-head space-list-head space-list-grid', 'aria-hidden': 'true' }, h('span'), COLS[tab].map(c => h('span', {}, c)), h('span')), boxes.flat(), none));
  }
  const filesPanel = () => listPanel('files', 'Every file of its to-dos and tickets, linked, not copied. Add one to a task in Work.', S.files, fileLine);
  const linksPanel = () => listPanel('links', 'Every link of its tickets: on a ticket, as evidence of a step, or written in a note.', S.links, linkLine);

  function chatMsg(m) {
    return h('div', { class: 'live-chat-msg', 'data-w': m.me ? 'y' : 'h', 'data-st': true }, h('span', { class: 'meta' }, (m.me ? 'You' : 'Lead helper') + ' · ' + m.when), h('p', {}, m.text));
  }
  function chatPanel() {
    const log = h('div', { class: 'live-chat', role: 'log', 'aria-label': 'Messages of the lead helper', tabindex: '0' }, S.chat.map(chatMsg));
    const text = h('textarea', { id: 'd-chat-in', class: 'textarea input', rows: '1', placeholder: 'Tell the lead helper what you need', onkeydown: e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } } });
    function send() {
      const t = text.value.trim(); if (!t) { text.focus(); return; }
      begin(); text.value = '';
      const m = chatMsg({ me: true, when: 'just now', text: t }); m.removeAttribute('data-st'); log.append(m); log.scrollTop = log.scrollHeight;
      play(m, D === 'a' ? [{ opacity: 0, transform: 'translateX(12px)' }, { opacity: 1, transform: 'none' }] : D === 'b' ? [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }] : M.enter, '--dur-base', '--ease-enter');
    }
    return h('div', { class: 'stack' }, h('section', { class: 'plan-group d-chat', 'aria-label': 'Chat with the lead helper' },
      h('header', { class: 'plan-group-h' }, h('h2', {}, 'Lead helper'), h('span', { class: 'meta' }, 'No helper at work')), log,
      h('form', { class: 'd-say-it', onsubmit: e => { e.preventDefault(); send(); } }, h('label', { class: 'sr-only', for: 'd-chat-in' }, 'Message to the lead helper'), text, h('button', { type: 'submit', class: 'btn primary' }, 'Send'))));
  }

  /* a file opens: A from the side, B rises in the middle, C grows out of its row */
  function openPreview(f, from) {
    begin();
    const body = f.kind === 'table'
      ? h('table', { class: 'data-table' }, h('thead', {}, h('tr', {}, f.lines[0].map(c => h('th', {}, c)))), h('tbody', {}, f.lines.slice(1).map(l => h('tr', {}, l.map(c => h('td', {}, c))))))
      : h('div', { class: 'd-doc' }, f.kind === 'map' ? mapPic() : f.lines.map((l, n) => n ? h('p', {}, l) : h('strong', {}, l)));
    const dlg = h('dialog', { class: (D === 'a' ? 'sheet' : 'dialog dialog-read') + ' d-prev', 'aria-label': f.name },
      h('div', { class: 'sheet-h' }, h('h2', {}, f.name), h('button', { type: 'button', class: 'btn ghost sm icon', 'aria-label': 'Close', onclick: () => close() }, ic('close'))),
      h('p', { class: 'meta' }, `${f.size} · ${f.when} · ${rowOf(f.row) ? rowOf(f.row).title : ''}`), body,
      h('div', { class: 'actions' }, h('button', { type: 'button', class: 'btn outline', onclick: () => close() }, 'Download')));
    document.body.append(dlg); dlg.showModal();
    let frames, dur = '--dur-slow', ease = '--ease-enter';
    if (D === 'a') frames = [{ opacity: 0, transform: 'translateX(24px)' }, { opacity: 1, transform: 'none' }];
    else if (D === 'b') { frames = [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }]; dur = '--dur-settle'; }
    else {
      const r = (from.closest('.space-file') || from).getBoundingClientRect(), d = dlg.getBoundingClientRect();
      frames = [{ opacity: 0, transform: `translate(${r.left + r.width / 2 - d.left - d.width / 2}px,${r.top + r.height / 2 - d.top - d.height / 2}px) scale(${r.width / d.width},${r.height / d.height})` }, { opacity: 1, transform: 'none' }];
      ease = '--ease-move';
    }
    play(dlg, frames, dur, ease);
    play(dlg, [{ opacity: 0 }, { opacity: 1 }], dur, '--ease-enter', { pseudo: '::backdrop' });
    let closing = false;
    function close() {
      if (closing) return; closing = true; begin();
      const out = D === 'a' ? 'translateX(24px)' : D === 'b' ? 'translateY(8px)' : 'scale(.96)';
      run(dlg, [{ opacity: 1 }, { opacity: 0 }], '--dur-exit', '--ease-exit', { pseudo: '::backdrop' });
      run(dlg, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: out }], '--dur-exit', '--ease-exit', { done: () => { dlg.close(); dlg.remove(); from.focus({ preventScroll: true }); } });
    }
    dlg.addEventListener('cancel', e => { e.preventDefault(); close(); });
    dlg.addEventListener('click', e => { if (e.target === dlg) close(); });
  }
  function mapPic() {
    const s = h('div', { role: 'img', 'aria-label': 'The route on a map: Zurich, Tokyo, Hanoi, Sydney, Auckland, Santiago, Buenos Aires, Zurich' });
    s.innerHTML = '<svg viewBox="0 0 480 200" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><path d="M60 70c80-50 200-50 300 0 40 30 50 60 30 90-90 20-150 10-190-10-70-10-120-30-140-80z" stroke-dasharray="3 6"/><circle cx="60" cy="70" r="4"/><circle cx="360" cy="70" r="4"/><circle cx="330" cy="100" r="4"/><circle cx="390" cy="160" r="4"/><circle cx="430" cy="170" r="4"/><circle cx="200" cy="150" r="4"/><circle cx="170" cy="130" r="4"/></svg>';
    return s;
  }

  function buildSpace() {
    V.q = null;
    spaceTabs = Tabs({ key: 'sp', label: 'This space', onChange: id => { history.replaceState(null, '', '#' + id); },
      tabs: [
        { id: 'work', label: 'Work', count: h('sup', {}, num('open')) },
        { id: 'review', label: 'Review', count: tabCount = h('span', { class: 'count', title: 'Need you' }, num('q')) },
        { id: 'files', label: 'Files', count: h('sup', {}, String(S.files.length)) },
        { id: 'links', label: 'Links', count: h('sup', {}, String(S.links.length)) },
        { id: 'chat', label: 'Chat' },
      ],
      panel: id => ({ work: workPanel, review: reviewPanel, files: filesPanel, links: linksPanel, chat: chatPanel })[id]() });
    const mini = D === 'b' ? h('div', { class: 'd-mini', 'aria-hidden': 'true' },
      h('span', { class: 'd-mini-l' }, h('span', { class: 'space-icon sm' }, '🌍'), h('strong', {}, 'World Trip 2027')),
      h('span', { class: 'meta d-mini-r' }, num('done'), ' of ', num('total'), ' done')) : null;
    space = h('div', { class: 'd-view', 'data-view': 'space' }, h('div', { class: 'd-top' }, spaceHead(), spaceTabs.list, mini), spaceTabs.stage);
    space._tabs = spaceTabs;
    workPanel0();
  }
  /* the Work panel holds the rows the head counts, so it is built before the first number is shown */
  function workPanel0() { spaceTabs.select('work', { instant: true }); sync(); }

  /* ---------- the small ticket page: its own head and tabs, the same motion ---------- */
  const ticketViews = {};
  function buildTicket(r) {
    const t = TICKETS[r.id] || { about: 'A to-do of this space. It has no steps of its own.', steps: [] };
    const files = S.files.filter(f => f.row === r.id), all = t.steps.length + (t.earlier || 0), done = t.steps.filter(s => s[1]).length + (t.earlier || 0);
    const back = h('button', { type: 'button', class: 'page-back', onclick: () => openSpace() }, ic('back'), 'World Trip 2027');
    const title = h('h1', { class: 'space-name', 'data-shared': true }, r.title);
    const prog = h('span', { class: 'progress' }, h('span', { style: `--p:${all ? done / all : 0}` }));
    const head = h('section', { class: 'space-head', 'aria-label': 'About this ' + kindWord(r).toLowerCase() },
      h('span', { class: 'space-icon', 'aria-hidden': 'true' }, ic(r.kind === 'todo' ? 'check' : r.kind)),
      h('div', { class: 'space-head-main' }, back, title,
        h('p', { class: 'meta' }, kindWord(r), r.key ? ' ' + r.key : '', ' · ', r.done ? 'Done' : r.asks ? 'Asks you' : r.state || 'Open', ' · No helper at work')),
      all ? h('div', { class: 'progress-labeled space-head-prog' }, prog, h('span', { class: 'progress-text' }, h('span', {}, `${done} of ${all} steps`))) : null);
    const tabs = Tabs({ key: 'tk-' + r.id, label: 'This ' + kindWord(r).toLowerCase(),
      tabs: [{ id: 'overview', label: 'Overview' }, { id: 'steps', label: 'Steps', count: h('sup', {}, String(all)) }, { id: 'files', label: 'Files', count: h('sup', {}, String(files.length)) }],
      panel: id => id === 'overview'
        ? h('div', { class: 'stack' },
          h('section', { class: 'plan-group', 'aria-label': 'About' }, h('header', { class: 'plan-group-h' }, h('h2', {}, 'What it is for')), h('p', { class: 'd-pad d-soft' }, t.about)),
          h('section', { class: 'plan-group', 'aria-label': 'Latest' }, h('header', { class: 'plan-group-h' }, h('h2', {}, 'Latest')),
            [[r.asks ? 'The helper asked you a question' : r.done ? 'Marked done' : 'Waiting for the next step', 'yesterday'], [files.length ? files[0].name + ' added' : 'Added to World Trip 2027', '3 days ago'], ['Added to World Trip 2027', '2 weeks ago']]
              .map(l => h('div', { class: 'card-row', 'data-st': true }, h('span', { class: 'grow' }, l[0]), h('span', { class: 'meta' }, l[1])))))
        : id === 'steps'
          ? h('div', { class: 'stack' }, h('section', { class: 'plan-group', 'aria-label': 'Steps' },
            h('header', { class: 'plan-group-h' }, h('h2', {}, 'Steps'), h('span', { class: 'meta' }, `${done} of ${all} done`)),
            t.earlier ? h('p', { class: 'meta d-pad' }, t.earlier + ' earlier ones are done') : null,
            t.steps.length ? t.steps.map(s => h('div', { class: 'card-row', 'data-st': true }, h('span', { class: 'd-step-ic', 'data-done': s[1] ? true : null }, ic(s[1] ? 'check' : 'circle')), h('span', { class: 'grow' }, s[0]), h('span', { class: 'meta' }, s[1] ? 'Done' : 'Open')))
              : (t.earlier ? null : h('p', { class: 'meta d-pad' }, 'No steps yet.'))))
          : h('div', { class: 'stack' }, h('section', { class: 'plan-group', 'aria-label': 'Files' },
            h('header', { class: 'plan-group-h' }, h('h2', {}, 'Files'), h('span', { class: 'count-n' }, String(files.length))),
            files.length ? h('div', { role: 'list' }, files.map(fileRow)) : h('p', { class: 'meta d-pad' }, 'No files yet.'))) });
    const mini = D === 'b' ? h('div', { class: 'd-mini', 'aria-hidden': 'true' },
      h('span', { class: 'd-mini-l' }, h('span', { class: 'space-icon sm' }, ic(r.kind === 'todo' ? 'check' : r.kind)), h('strong', {}, r.key || 'To-do')),
      all ? h('span', { class: 'meta d-mini-r' }, `${done} of ${all} steps`) : null) : null;
    const v = h('div', { class: 'd-view', 'data-view': 'ticket' }, h('div', { class: 'd-top' }, head, tabs.list, mini), tabs.stage);
    v._tabs = tabs; v._title = title; v._back = back;
    tabs.select('overview', { instant: true });
    return v;
  }

  /* Lift: the title is one thing that travels between the row and the page head */
  function shareTitle(fromRect, toEl) {
    if (D !== 'c' || reduce() || !fromRect || !toEl) return;
    const to = toEl.getBoundingClientRect(), g = toEl.cloneNode(true);
    g.classList.add('d-ghost'); g.setAttribute('aria-hidden', 'true'); g.removeAttribute('data-row-t');
    Object.assign(g.style, { left: to.left + 'px', top: to.top + 'px', width: to.width + 'px' });
    const s = fromRect.height / to.height;
    play(g, [{ transform: `translate(${fromRect.left - to.left}px,${fromRect.top - to.top}px) scale(${clamp(s, .5, 2)})` }, { transform: 'none' }], '--dur-slow', '--ease-move',
      { temp: document.body, start: () => { document.body.append(g); toEl.style.visibility = 'hidden'; }, done: () => { toEl.style.visibility = ''; } });
  }
  function go(from, to, dir, y) {
    const y0 = scrollY;
    swap(root, from, to, dir, 'page');
    if (!reduce() && from.isConnected) from.style.top = (y - y0) + 'px';
    scrollTo(0, y);
    to._tabs.place(); fitB();
  }
  function openTicket(r, titleEl) {
    if (ticket) return;
    begin();
    const fromRect = titleEl && titleEl.isConnected ? titleEl.getBoundingClientRect() : null;
    savedScroll = scrollY; onTicket = r;
    ticket = ticketViews[r.id] = buildTicket(r);
    go(space, ticket, 1, 0);
    shareTitle(fromRect, ticket._title);
    history.replaceState(null, '', '#ticket/' + r.id);
    ticket._back.focus({ preventScroll: true });
  }
  function openSpace() {
    if (!ticket) return;
    begin();
    const fromRect = ticket._title.getBoundingClientRect(), old = ticket, r = onTicket;
    ticket = null; onTicket = null;
    go(old, space, -1, savedScroll);
    const t = $(`[data-row-t="${r.id}"]`, space);
    shareTitle(fromRect, t);
    history.replaceState(null, '', '#' + spaceTabs.cur);
    if (t) t.focus({ preventScroll: true });
  }

  /* ---------- Settle: head and tabs fold into one bar with the scroll ---------- */
  const view = () => ticket || space;
  function fitB() {
    const v = view(); if (D !== 'b' || !v) return;
    const top = $('.d-top', v), tabs = $('.d-tabs', v), mini = $('.d-mini-l', v), tb = $('.topbar');
    const barH = tb && getComputedStyle(tb).position === 'sticky' ? tb.offsetHeight : 0;
    top.style.setProperty('--d-bar', barH + 'px');
    top.style.setProperty('--d-fold', tabs.offsetTop + 'px');
    top.style.setProperty('--d-mini-w', (mini.offsetWidth + 16) + 'px');
    v._b = { top, barH, fold: tabs.offsetTop };
    onScroll();
  }
  function onScroll() {
    const v = view(); if (D !== 'b' || !v || !v._b) return;
    const stuck = v.getBoundingClientRect().top + scrollY - v._b.barH + v._b.fold;   // the scroll position where the bar is folded
    let k = clamp((scrollY - (stuck - 40)) / 40, 0, 1);
    if (reduce()) k = k >= 1 ? 1 : 0;
    v._b.top.style.setProperty('--k', k.toFixed(3));
  }

  /* ---------- menus: one open at a time, Esc and a click outside close them, a short fade out ---------- */
  function shut(e) { const d = e.currentTarget.closest('details'); if (d) d.open = false; }
  function closeMenu(d, focus) {
    if (!d.open || d._closing) return;
    d._closing = true;
    run($('.menu-pop', d), [{ opacity: 1 }, { opacity: 0 }], '--dur-exit', '--ease-exit', { done: () => { d.open = false; d._closing = false; } });
    if (focus) $('summary', d).focus();
  }
  document.addEventListener('click', e => {
    $$('details.menu[open]').forEach(d => {
      if (!d.contains(e.target)) closeMenu(d);
      else if (e.target.closest('summary') && e.target.closest('details') === d) { e.preventDefault(); closeMenu(d); }
    });
  }, true);
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    const d = $('details.menu[open]');
    if (d) { e.preventDefault(); closeMenu(d, true); }
  });

  /* ---------- draft-only control: Replay and Slow motion ---------- */
  let slowBtn = null;
  function setSlow(on) { slow = on ? 4 : 1; if (slowBtn) slowBtn.setAttribute('aria-pressed', String(on)); }
  function control() {
    slowBtn = h('button', { type: 'button', class: 'btn sm ghost', 'aria-pressed': 'false', onclick: () => setSlow(slow === 1) }, 'Slow motion');
    if (self !== top) return;                       // inside the overview its own buttons drive the drafts
    root.before(h('div', { class: 'd-ctl', role: 'group', 'aria-label': 'Draft controls' }, h('span', { class: 'meta' }, 'Draft ' + D.toUpperCase()),
      h('button', { type: 'button', class: 'btn sm ghost', onclick: replay }, 'Replay'), slowBtn,
      h('a', { class: 'btn sm ghost', href: 'index.html' }, 'All drafts')));
  }

  /* ---------- start ---------- */
  buildSpace();
  root.append(space);
  control();
  const route = (hash, instant) => {
    const m = /^#ticket\/(.+)$/.exec(hash), id = hash.slice(1);
    if (m && rowOf(m[1])) { if (ticket) openSpace(); openTicket(rowOf(m[1]), $(`[data-row-t="${m[1]}"]`, space)); }
    else if (['work', 'review', 'files', 'links', 'chat'].includes(id)) { if (ticket) openSpace(); spaceTabs.select(id, { instant }); }
  };
  route(location.hash, true);
  begin();
  const refit = () => { view()._tabs.place(); if (view() !== space) space._tabs.place(); fitB(); };
  refit();
  addEventListener('resize', refit);
  addEventListener('scroll', onScroll, { passive: true });
  addEventListener('message', e => {
    const m = e.data; if (!m || !m.d4506) return;
    if ('slow' in m) setSlow(m.slow);
    if (m.tab) { if (ticket) openSpace(); spaceTabs.select(m.tab); }
  });
  addEventListener('hashchange', () => route(location.hash, false));
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(refit);
})();
