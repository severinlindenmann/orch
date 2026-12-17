/* ORCH-4412 (draft D the owner picked on ORCH-4410): one Review per Space. The card, its answers, the Waiting / group / Answered switch and the list
   are the master's (UI.swipeDeck, UI.answerRecord, .review-*), driven as mockup/review/review.html drives them.
   SpaceReviewMock.mount({items, answered, list, spaces, spacesAs}):
     list      'rail'  the Needs you list beside the card (a phone: after the card), as the main Review today
               'none'  no list: the card alone in its column
               'rows'  a list of the questions first; a click opens that question in place under its row
     spaces    the Spaces with waiting questions, for the main Review
     spacesAs  'line'  one line after the list   'group' a group in the list   'block' their own card under the list
               (chips are plain markup in the page)
   Nothing is saved: an answered card only leaves the counts. */
(() => {
  const mk = (tag, cls, txt) => { const n = document.createElement(tag); if (cls) n.className = cls; if (txt != null) n.textContent = txt; return n; };
  const btn = (cls, txt, fn) => { const b = mk('button', cls, txt); b.type = 'button'; b.onclick = fn; return b; };
  const spaceHref = s => 'space-review.html' + (s.key === 'trip' ? '' : '?space=' + s.key);
  const spaceKey = () => { const k = new URLSearchParams(location.search).get('space'); return window.SpaceReviewData.spaces[k] ? k : 'trip'; };

  /* a Space page shows the Space named in the address (space-review.html?space=wedding) */
  function fillSpace() {
    const sp = window.SpaceReviewData.spaces[spaceKey()], n = sp.items.length;
    document.querySelectorAll('[data-f]').forEach(el => {
      const f = el.dataset.f;
      if (f === 'name') el.textContent = sp.name;
      if (f === 'icon') el.textContent = sp.icon;
      if (f === 'goal') el.textContent = sp.goal;
      if (f === 'n') el.textContent = String(n);
      if (f === 'trip-only') el.hidden = sp.key !== 'trip';
    });
    if (sp.key !== 'trip') {
      document.title = sp.name + ' · Spaces · orch (mockup)';
      document.querySelectorAll('.nav-sub-item').forEach(a => a.dataset.space === sp.key ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
      document.querySelectorAll('[data-tab-other]').forEach(a => { a.setAttribute('href', '#'); const s = a.querySelector('sup'); if (s) s.remove(); });
    }
    return sp;
  }

  function mount(o) {
    const items = o.items, GN = UI.review.GROUPS, gOf = it => (it.attention && it.attention.group) || 'short';
    const lay = document.querySelector('.review-layout'), deckHost = document.getElementById('deck'), ans = document.getElementById('answered');
    const q = document.getElementById('queue'), next = document.getElementById('review-next'), rowsEl = document.getElementById('rows');
    const navEl = document.querySelector('.review-main nav.segmented'), bWait = navEl.querySelector('[data-show="deck"]'), bAns = navEl.querySelector('[data-show="answered"]');
    const doneIds = new Set(), left = () => items.filter(it => !doneIds.has(it.id));
    let deck = null, round = null, deckOpts = null;

    /* the "In Spaces" pointers of the main Review */
    const spaceLink = (s, cls) => { const a = mk('a', cls); a.href = spaceHref(s); a.setAttribute('aria-label', s.name + ', ' + s.items.length + ' waiting. Open its Review'); return a; };
    function spacesLine() {
      const p = mk('p', 'meta grow in-spaces-line'); p.append('In Spaces: ');
      o.spaces.forEach((s, i) => { const a = spaceLink(s, ''); a.textContent = s.name + ' (' + s.items.length + ')'; if (i) p.append(' · '); p.append(a); });
      const r = mk('div', 'card-row'); r.append(p); return r;
    }
    function spacesGroup() {
      const g = mk('div', 'review-group in-spaces-group'), h = mk('p', 'eyebrow', 'In Spaces'); g.setAttribute('role', 'list'); g.setAttribute('aria-label', 'In Spaces');
      g.append(h);
      o.spaces.forEach(s => {
        const w = mk('div', 'review-queue-item'), a = spaceLink(s, 'btn ghost review-queue-row'), n = s.items.length; w.setAttribute('role', 'listitem');
        const t = mk('span', 'review-queue-title'); t.append(mk('span', 'nav-sub-ic', s.icon), ' ' + s.name);
        const m = mk('span', 'meta in-spaces-go'); m.append(n + ' waiting', mk('span', 'ic-wrap'));
        m.lastChild.innerHTML = icon('chevron-right', 14);
        a.append(t, m); w.append(a); g.append(w);
      });
      return g;
    }

    /* the Spaces as their own small block, under the Needs you list (a phone: right under the answers) */
    let blockEl = null;
    function spacesBlock() {
      if (blockEl) return blockEl;
      blockEl = mk('section', 'card in-spaces'); blockEl.setAttribute('aria-label', 'In Spaces');
      const h = mk('div', 'card-h'); h.append(mk('h2', null, 'In Spaces')); blockEl.append(h);
      o.spaces.forEach(s => {
        const a = spaceLink(s, 'card-row in-spaces-row'), n = s.items.length, t = mk('span', 'grow'), m = mk('span', 'meta in-spaces-go');
        t.append(mk('span', 'nav-sub-ic', s.icon), ' ' + s.name); m.append(n + ' waiting', mk('span', 'ic-wrap')); m.lastChild.innerHTML = icon('chevron-right', 14);
        a.append(t, m); blockEl.append(a);
      });
      return blockEl;
    }

    /* the list beside the card (mockup/review/review.html drawSide, without the cause rows and the paging: few cards here) */
    function drawSide() {
      drawStep();
      if (!deck || o.list === 'none') return;
      const wait = deck.items.map((it, i) => ({it, i, now: i === deck.index})).filter(x => !deck.answers[x.it.id]);
      if (o.list === 'rows') return drawRows(wait);
      const list = mk('div', 'review-group'); list.setAttribute('role', 'list'); list.setAttribute('aria-label', 'Waiting');
      wait.forEach(x => {
        const w = mk('div', 'review-queue-item'), b = btn('btn ghost review-queue-row' + (x.now ? ' is-now' : ''), null, () => deck.jump(x.i));
        w.setAttribute('role', 'listitem'); b.title = x.it.title; if (x.now) b.setAttribute('aria-current', 'true');
        b.append(mk('span', 'review-queue-title', x.it.title), mk('span', 'meta', x.it.ticket)); w.append(b); list.append(w);
      });
      const head = mk('div', 'review-list-head'); head.append(mk('h2', 'review-list-title', 'Needs you'), mk('span', 'review-group-count', wait.length + ' waiting'));
      const body = mk('div', 'review-list-groups'); if (wait.length > 1 || o.spacesAs === 'group') body.append(list);
      if (o.spacesAs === 'group') body.append(spacesGroup());
      const kids = [head, ...(body.childElementCount ? [body] : []), ...(o.spacesAs === 'line' ? [spacesLine()] : [])];
      const narrow = matchMedia('(max-width:720px)').matches;
      lay.querySelector('.review-side').hidden = narrow; next.hidden = !narrow || deckHost.hidden;
      if (narrow) lay.dataset.narrow = 'yes'; else delete lay.dataset.narrow;
      (narrow ? q : next).replaceChildren(); (narrow ? next : q).replaceChildren(...kids);
      if (o.spacesAs === 'block') { const b = spacesBlock(); if (narrow) deckHost.after(b); else lay.querySelector('.review-rail').append(b); b.hidden = narrow && deckHost.hidden; }
    }

    /* list first: every waiting question is a row; the one on screen stands open under its row */
    function drawRows(wait) {
      const held = deckHost; held.remove(); rowsEl.replaceChildren();
      wait.forEach(x => {
        const r = mk('div', 'rv-row' + (x.now ? ' is-open' : ''));
        if (x.now) { r.append(held); rowsEl.append(r); return; }/* the open question is its card, in the row's place */
        const b = btn('short-row rv-row-h', null, () => deck.jump(x.i)); b.setAttribute('aria-expanded', 'false');
        const ic = mk('span', 'short-ic'); ic.dataset.tone = 'attn'; ic.innerHTML = icon('comment', 16);
        const g = mk('span', 'grow'), f = mk('span', 'short-fact'); f.append(mk('span', 'key', x.it.ticket), ' ' + x.it.ticketTitle + ' · ' + x.it.when);
        g.append(mk('span', 'short-title', x.it.title), f);
        const sug = ((x.it.preview || {}).options || []).find(op => op.suggested);
        b.append(ic, g); if (sug) b.append(mk('span', 'meta rv-row-sug', 'Suggested: ' + sug.id));
        b.append(mk('span', 'chev')); r.append(b); rowsEl.append(r);
      });
      if (!held.isConnected) rowsEl.append(held);/* all answered: the deck's own end view */
      rowsEl.dataset.n = String(wait.length);
    }

    /* no list: "1 of 3" with back and on, beside the switch */
    function drawStep() {
      const st = document.getElementById('stepper'); if (!st || !deck) return;
      const wait = deck.items.map((it, i) => ({it, i})).filter(x => !deck.answers[x.it.id]), at = wait.findIndex(x => x.i === deck.index);
      st.replaceChildren(); st.hidden = wait.length < 2 || deckHost.hidden; if (st.hidden) return;
      const go = (d, name, ic) => { const b = btn('btn ghost icon sm', null, () => deck.jump(wait[(at + d + wait.length) % wait.length].i)); b.setAttribute('aria-label', name); b.title = name; b.innerHTML = icon(ic, 16); return b; };
      st.append(go(-1, 'Question before', 'chevron-left'), mk('span', 'meta', (at + 1) + ' of ' + wait.length), go(1, 'Next question', 'chevron-right'));
    }

    const bGroups = Object.keys(GN).map(g => {
      const b = btn('btn sm', GN[g] + ' ', () => round && round.group === g ? toStart() : startRound(g)); b.dataset.group = g; b.hidden = true;
      b.append(mk('span', 'meta')); bAns.before(b); return b;
    });
    function drawAttn() {
      const all = left(), isAns = !ans.hidden;
      bGroups.forEach(b => { const n = all.filter(i => gOf(i) === b.dataset.group).length; b.hidden = !n && !(round && round.group === b.dataset.group); b.lastChild.textContent = n ? String(n) : ''; b.setAttribute('aria-pressed', String(!isAns && !!round && round.group === b.dataset.group)); });
      bWait.setAttribute('aria-pressed', String(!isAns && !round)); bAns.setAttribute('aria-pressed', String(isAns));
      const m = bWait.querySelector('.meta'); if (m) m.textContent = all.length ? String(all.length) : '';
      document.querySelectorAll('[data-live-n],.sidebar [aria-current="page"] .count,.tabbar [aria-current="page"] .count').forEach(n => { n.textContent = String(all.length); n.hidden = !all.length; });
    }
    function roundEnd() {
      const d = mk('div', 'swipe-done attn-end'); d.append(mk('h3', null, 'What you decided'));
      if (round.decided.length) { const ul = mk('ul', 'attn-decided'); round.decided.forEach(x => { const li = mk('li', 'attn-decided-row'); li.append(mk('span', 'grow', x.title), mk('span', 'meta', x.word)); ul.append(li); }); d.append(ul); }
      const rest = left(), l = Object.keys(GN).map(g => [g, rest.filter(i => gOf(i) === g).length]).filter(x => x[1]);
      if (l.length) d.append(mk('p', 'attn-still', 'Still waiting: ' + l.map(([g, n]) => n + ' in ' + GN[g]).join(', ')));
      const row = mk('div', 'row attn-end-acts'), nx = l[0];
      if (nx) row.append(btn('btn primary', 'Next: ' + GN[nx[0]], () => startRound(nx[0]))); row.append(btn('btn outline', 'All waiting', toStart)); d.append(row);
      drawAttn(); return d;
    }
    function mkDeck(list) {
      deckHost.replaceChildren(); deck = UI.swipeDeck(deckHost, list, {...deckOpts, ...(round ? {endView: roundEnd, onEscape: toStart} : {})});
      drawAttn(); setTimeout(drawSide);
    }
    function showDeck() { deckHost.hidden = false; ans.hidden = true; if (rowsEl) rowsEl.hidden = false; }
    function startRound(g) { round = {group: g, decided: []}; showDeck(); mkDeck(left().filter(i => gOf(i) === g)); }
    function toStart() { round = null; showDeck(); mkDeck(left()); }
    const decided = (it, v) => { doneIds.add(it.id); setTimeout(drawAttn); if (round) round.decided.push({title: it.title, word: v === 'ok' ? 'Picked' : v === 'no' ? 'None of these' : 'Comment'}); };

    deckOpts = {mode: 'desk', listTitle: 'Needs you', compare: false,
      laterDays: it => it.ticketId ? ['Tomorrow', 'Next Monday', 'In a week'].map(label => ({label, onPick: () => UI.toast('Put off: back ' + label.toLowerCase() + '.')})) : null,
      canDiscard: it => !!it.ticketId, onDecide: decided, onNote: async () => ({ok: true}),
      attach: {voice: false, accept: ['png', 'jpg', 'jpeg', 'pdf', 'txt', 'md'], maxFiles: 10, maxBytes: 25 * 1024 * 1024, attachLabel: 'Add file'},
      ticketLink: it => it.ticketId ? '../ticket/ticket-question.html' : '', onChange: () => setTimeout(drawSide)};

    (o.answered || []).forEach(e => ans.append(UI.answerRecord(e, {fileUrl: () => '', ticketHref: () => '../ticket/ticket-question.html'})));
    if (!(o.answered || []).length) ans.append(UI.pageEmpty({title: 'Nothing answered yet', text: 'Your answers show here.'}));
    [bWait, bAns].forEach(b => b.onclick = () => {
      const v = b.dataset.show; if (round) { round = null; mkDeck(left()); }
      deckHost.hidden = v !== 'deck'; ans.hidden = v !== 'answered'; if (rowsEl) rowsEl.hidden = v !== 'deck'; drawAttn(); drawSide();
    });
    addEventListener('resize', drawSide);
    /* no list: the rail stays empty, so the master lays the page out in one column */
    mkDeck(left());
    return {get deck() { return deck; }};
  }

  window.SpaceReviewMock = {mount, fillSpace, spaceKey, spaceHref};
})();
