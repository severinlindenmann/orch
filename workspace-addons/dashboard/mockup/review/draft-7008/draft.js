/* ORCH-7008: four drafts of "Review inside the chat". One data block, one engine, four layouts (body data-draft a|b|c|d).
   Everything here is invented demo data and a simulation: no helper runs, nothing is saved. */
(function () {
  'use strict';
  const DRAFT = document.body.dataset.draft || 'a';
  const root = document.getElementById('d7008');
  const ic = (n, s) => window.icon(n, s || 16);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const STEP_MS = 1000;

  /* ---------- the demo data (the same in all four drafts) ---------- */
  const tripParts = () => [
    { id: 'pic', type: 'pic', label: 'the picture', url: 'Trip page', cap: 'Naples to Palermo · 5 May · for 2' },
    { id: 'night', type: 'row', label: 'the night ferry', name: 'Night ferry', say: '20:15 to 06:30 · cabin for 2', price: '€148', badge: 'Pick',
      ask: 'The cabin is an inside cabin with two beds. One with a window costs €24 more.' },
    { id: 'day', type: 'row', label: 'the day ferry', name: 'Day ferry', say: '09:00 to 19:10 · two seats', price: '€104',
      ask: 'The day ferry has seats only, and you arrive at 19:10.' },
    { id: 'flight', type: 'row', label: 'the flight', name: 'Flight', say: '1 h 05 · one bag each', price: '€166',
      ask: 'The bags are €20 each and already in the €166.' },
    { id: 'pick', type: 'text', label: 'the pick', head: 'Pick', text: 'Night ferry with a cabin. You sleep on board and save one hotel night.',
      ask: 'I picked it because it saves a hotel night, about €90.' },
  ];
  const hotelPart = () => ({ id: 'hotel', type: 'rows', label: 'the hotel', head: 'Hotel near the port', fresh: true,
    rows: [['Albergo Molo', '6 minutes on foot · breakfast', '€96', 'Pick'], ['Casa Cala', '9 minutes on foot', '€82', '']],
    ask: 'Both hotels have a free room for the night of 6 May.' });

  const ITEMS = {
    t: {
      id: 't', kind: 'ticket', kindWord: 'Ticket', key: 'PIL-21', title: 'Trip page: Naples to Palermo', who: 'Helper', when: '10:42', state: 'yours',
      results: [{ n: 1, say: 'Two ferries and a flight, with prices for 2 and a pick.', parts: tripParts() }],
      chat: [
        { k: 'me', text: 'Find a ferry or a flight from Naples to Palermo on 5 May, for two. Make a page with prices and your pick.', t: 'yesterday 17:20' },
        { k: 'work', state: 'done', took: '6 min', steps: [1, 2, 3, 4, 5] },
        { k: 'h', text: 'The trip page is ready: two ferries and a flight, prices for two, and my pick.' },
        { k: 'card', n: 1 },
      ],
    },
    e: {
      id: 'e', kind: 'epic', kindWord: 'Epic', key: 'PIL-40', title: 'New Home page', who: 'Lead helper', when: '09:58', state: 'yours',
      tickets: [['PIL-41', 'Words for the page'], ['PIL-42', 'Pictures of the page today'], ['PIL-43', 'Two layouts drawn'], ['PIL-44', 'Build the layout']],
      route: [[/word|text|line/i, 'PIL-41'], [/picture|photo/i, 'PIL-42'], [/draw|draft/i, 'PIL-43']], routeTo: 'PIL-44',
      q: { key: 'PIL-44', text: 'Which layout do we build?', picked: null, opts: [
        { id: 'a', name: 'Layout A', say: 'Three columns', img: '../assets/layout-a.png', sug: true },
        { id: 'b', name: 'Layout B', say: 'One list', img: '../assets/layout-b.png' }] },
      results: [{ n: 1, say: 'Three parts are finished. One question is open.', parts: [
        { id: 'p41', type: 'line', label: 'the words', key: 'PIL-41', name: 'Words for the page', say: 'Three short lines, ready to use', st: 'done' },
        { id: 'p42', type: 'line', label: 'the pictures', key: 'PIL-42', name: 'Pictures of the page today', say: 'Taken at three sizes', st: 'done' },
        { id: 'p43', type: 'line', label: 'the layouts', key: 'PIL-43', name: 'Two layouts drawn', say: 'Both as pictures', st: 'done' },
        { id: 'p44', type: 'line', label: 'the build', key: 'PIL-44', name: 'Build the layout', say: 'Waits for your answer', st: 'needs' },
      ] }],
      chat: [
        { k: 'h', text: 'Three parts are finished. One question is open before PIL-44 can build.' },
        { k: 'card', n: 1 },
      ],
    },
    s: {
      id: 's', kind: 'space', kindWord: 'Space', key: 'Shop move', title: 'Shop move', who: 'Lead helper', when: '08:15', state: 'yours', busy: 'Asking the landlord when the keys are ready',
      tickets: [['PIL-51', 'Compare movers'], ['PIL-52', 'Keys from the landlord'], ['PIL-53', 'Tell customers the new address']],
      route: [[/key|landlord/i, 'PIL-52'], [/address|customer/i, 'PIL-53']], routeTo: 'PIL-51',
      results: [{ n: 1, say: 'Three movers compared, with a pick.', parts: [
        { id: 'm1', type: 'row', label: 'Blitz Move', name: 'Blitz Move', say: 'One day · packs for you', price: 'CHF 2,100', badge: 'Pick' },
        { id: 'm2', type: 'row', label: 'Keller Transport', name: 'Keller Transport', say: 'Two days · packs for you', price: 'CHF 1,850' },
        { id: 'm3', type: 'row', label: 'Nord Cargo', name: 'Nord Cargo', say: 'One day · you pack', price: 'CHF 1,640' },
        { id: 'mp', type: 'text', label: 'the pick', head: 'Pick', text: 'Blitz Move. The shop is closed for one day only.' },
        { id: 'live', type: 'live', label: 'the keys', key: 'PIL-52', text: 'Still working: asking the landlord when the keys are ready' },
      ] }],
      chat: [
        { k: 'h', text: 'The movers are compared: three quotes, and my pick is Blitz Move. I am still asking the landlord about the keys.' },
        { k: 'card', n: 1 },
      ],
    },
    c: {
      id: 'c', kind: 'ticket', kindWord: 'Ticket', key: 'PIL-12', title: 'New business cards', who: 'Helper', when: 'yesterday', state: 'closed',
      results: [{ n: 1, say: '250 cards ordered. They arrive on 9 Jan.', parts: [
        { id: 'b1', type: 'text', label: 'the order', head: 'Ordered', text: '250 cards, matte, same look as the old ones. They arrive on 9 Jan.' },
      ] }],
      chat: [
        { k: 'me', text: 'Order 250 business cards like the old ones.', t: 'Mon 14:05' },
        { k: 'h', text: 'Ordered: 250 cards, matte. They arrive on 9 Jan.' },
        { k: 'card', n: 1 },
        { k: 'note', text: 'Done for now · yesterday' },
      ],
    },
  };
  const ORDER = ['t', 'e', 's', 'c'];
  const ui = { sel: 't', text: {}, force: {}, point: {}, view: {}, toast: null, fresh: null, tab: 'result', menu: null, fold: {}, bottom: {} };
  let frozen = false; // pictures of the "working" state do not tick

  /* ---------- small helpers ---------- */
  const item = (id) => ITEMS[id];
  const latest = (it) => it.results[it.results.length - 1];
  const shown = (it) => it.results.find((r) => r.n === (ui.view[it.id] || latest(it).n)) || latest(it);
  const yours = () => ORDER.filter((id) => ITEMS[id].state === 'yours');
  const countWords = () => { const n = yours().length; return n === 0 ? 'Nothing waits for you' : n === 1 ? '1 waits for you' : n + ' wait for you'; };
  const now = () => { const d = new Date(); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); };
  const working = (it) => it.chat.some((m) => m.k === 'work' && m.state === 'run');
  const kindIcon = (it) => ic(it.kind === 'ticket' ? 'ticket' : it.kind === 'epic' ? 'cards' : 'space');
  const turnWord = (it) => it.state === 'yours' ? 'Your turn' : it.state === 'theirs' ? (it.who === 'Helper' ? 'Helper’s turn' : 'Lead’s turn') : 'Done for now';

  /* what Send would do with these words */
  function guess(it, text) {
    const t = text.trim();
    if (!t) return { mode: 'ask', empty: true };
    if (/^(thanks|thank you|thx|ok|okay|great|perfect|nice|super|good|cool|👍)[\s.!]*(thanks|thank you)?[\s.!]*$/i.test(t)) return { mode: 'none' };
    if (it.q && !it.q.picked) {
      const low = t.toLowerCase().replace(/[.!]/g, '');
      const hit = it.q.opts.find((o, i) => low.includes(o.name.toLowerCase()) || low === o.id || low === 'the ' + (i ? 'second' : 'first') || low === (i ? 'second' : 'first'));
      if (hit) return { mode: 'answer', opt: hit };
    }
    if (ui.force[it.id]) return { mode: ui.force[it.id] };
    const ask = /\?\s*$/.test(t) || /^(is|are|was|were|do|does|did|can|could|would|will|what|why|how|which|when|where|who)\b/i.test(t);
    return { mode: ask ? 'ask' : 'change' };
  }
  function sayOf(it, g) {
    if (g.empty) return 'A question gets an answer. A change makes a new result.';
    if (g.mode === 'none') return 'Send says thanks. Nothing starts.';
    if (g.mode === 'answer') return 'Send answers the question: ' + g.opt.name + '.';
    if (g.mode === 'ask') return 'Send asks. The result stays as it is.';
    return (it.state === 'closed' ? 'Send opens this again and starts work on Result ' : 'Send starts work on Result ') + (latest(it).n + 1) + '.';
  }
  function routeOf(it, text) {
    if (!it.tickets) return null;
    const hit = (it.route || []).find((r) => r[0].test(text));
    return hit ? hit[1] : it.routeTo;
  }

  /* ---------- actions ---------- */
  function send(id) {
    const it = item(id); const text = (ui.text[id] || '').trim();
    if (!text) return;
    const g = guess(it, text);
    const about = ui.point[id] ? latest(it).parts.find((p) => p.id === ui.point[id]) : null;
    const me = { k: 'me', text, t: now(), mode: g.mode, about: about ? about.label : null, sent: g.mode === 'none' ? null : routeOf(it, text) };
    ui.text[id] = ''; ui.force[id] = null; ui.point[id] = null; ui.bottom[id] = true;
    if (it.state === 'closed' && g.mode !== 'none') { it.chat.push({ k: 'note', text: 'Open again' }); it.state = 'yours'; }
    it.chat.push(me);
    if (g.mode === 'none') { later(() => { it.chat.push({ k: 'h', text: 'You’re welcome.' }); ui.bottom[id] = true; render(); }, 500); }
    else if (g.mode === 'answer') { pick(id, g.opt.id, true); }
    else if (g.mode === 'ask') { later(() => { it.chat.push({ k: 'h', text: answerTo(it, text, about) }); ui.bottom[id] = true; render(); }, 700); }
    else startWork(it, me, text, about);
    render();
  }
  function answerTo(it, text, about) {
    if (about && about.ask) return about.ask;
    if (/night ferry/i.test(text) && /cheap|price|cost/i.test(text)) return 'No: the night ferry is €148 for two with a cabin, the day ferry €104. But it saves one hotel night, about €90, so the whole trip comes out about €46 cheaper.';
    if (about) return 'About ' + about.label + ': that is how it stands in the result today. Write what to change and I start.';
    return 'From the result as it stands: I see nothing that speaks against it. If you want it changed, write what, and I start.';
  }
  function later(fn, ms) { if (frozen) fn(); else setTimeout(fn, ms); }
  function startWork(it, me, text, about) {
    const hotel = it.id === 't' && /hotel/i.test(text);
    const steps = hotel
      ? ['Looked for hotels a short walk from the port', 'Compared two hotels for the night of 6 May', 'Added the hotel to the trip page', 'Checked that the page opens']
      : ['Read your message', about ? 'Changed ' + about.label : 'Changed the result', 'Checked the result', 'Wrote down what changed'];
    const w = { k: 'work', state: 'run', at: 0, steps, n: latest(it).n + 1, hotel, text, about: about ? about.id : null, prev: it.state };
    me.work = w; it.chat.push(w); it.state = 'theirs';
    tick(it, w);
  }
  function tick(it, w) {
    if (frozen) return;
    w.timer = setTimeout(() => {
      if (w.state !== 'run') return;
      w.at += 1;
      if (w.at >= w.steps.length) finish(it, w); else { render(); tick(it, w); }
    }, STEP_MS);
  }
  function finish(it, w) {
    const prev = latest(it);
    const parts = prev.parts.map((p) => Object.assign({}, p, { fresh: false }));
    let say = prev.say;
    if (w.hotel) { parts.push(hotelPart()); say = 'Now with a hotel near the port for the night of 6 May.'; }
    else if (w.about) { const p = parts.find((x) => x.id === w.about); p.fresh = true; p.note = 'Changed as you wrote: “' + w.text + '”'; say = 'Changed: ' + p.label + '.'; }
    else { parts.push({ id: 'x' + w.n, type: 'text', label: 'the change', head: 'Changed', text: 'Worked in: “' + w.text + '”', fresh: true }); say = 'Changed as you wrote.'; }
    it.results.push({ n: w.n, say, parts });
    w.state = 'done'; ui.view[it.id] = null; it.use = null;
    it.chat.push({ k: 'h', text: w.hotel ? 'Added a hotel near the port: Albergo Molo, 6 minutes on foot, €96 for the night of 6 May.' : 'Done. Result ' + w.n + ' has your change.', w });
    it.chat.push({ k: 'card', n: w.n });
    it.state = 'yours'; ui.bottom[it.id] = true;
    if (DRAFT === 'c') ui.fresh = { id: it.id, n: w.n };
    render();
  }
  function stop(id, wi) {
    const it = item(id); const w = it.chat[wi]; if (!w || w.state !== 'run') return;
    clearTimeout(w.timer); w.state = 'stopped'; it.state = w.prev === 'closed' ? 'yours' : w.prev; render();
  }
  function undoWork(id, wi) {
    const it = item(id); const w = it.chat[wi]; if (!w) return;
    if (w.state === 'run') { clearTimeout(w.timer); }
    if (w.state === 'done') {
      it.results = it.results.filter((r) => r.n !== w.n);
      it.chat = it.chat.filter((m) => !(m.k === 'card' && m.n === w.n) && m.w !== w);
      ui.view[id] = null; if (ui.fresh && ui.fresh.id === id) ui.fresh = null;
    }
    w.state = 'undone'; it.state = 'yours'; render();
  }
  function pick(id, optId, quiet) {
    const it = item(id); const o = it.q.opts.find((x) => x.id === optId); if (!o || it.q.picked) return;
    it.q.picked = optId; it.q.prev = it.state;
    const line = latest(it).parts.find((p) => p.key === it.q.key);
    if (line) { line.st = 'working'; line.say = 'Building ' + o.name; }
    it.chat.push({ k: 'picked', text: 'You picked ' + o.name, q: true });
    it.chat.push({ k: 'h', text: o.name + ' it is. ' + it.q.key + ' builds it now.', q: true });
    it.state = 'theirs'; ui.bottom[id] = true;
    if (!quiet) render();
  }
  function unpick(id) {
    const it = item(id); if (!it.q.picked) return;
    it.q.picked = null; it.chat = it.chat.filter((m) => !m.q);
    const line = latest(it).parts.find((p) => p.key === it.q.key);
    if (line) { line.st = 'needs'; line.say = 'Waits for your answer'; }
    it.state = 'yours'; render();
  }
  function done(id) {
    const it = item(id); if (it.state === 'closed') return;
    const list = yours(); const at = list.indexOf(id);
    const next = list[at + 1] || list.find((x) => x !== id) || null;
    it.prev = it.state; it.state = 'closed';
    it.chat.push({ k: 'note', text: 'Done for now', doneNote: true });
    ui.toast = { text: 'Done for now: ' + it.title, undo: id, from: ui.sel };
    clearTimeout(ui.toastTimer); if (!frozen) ui.toastTimer = setTimeout(() => { ui.toast = null; render(); }, 8000);
    if (next && DRAFT !== 'c') ui.sel = next;
    render();
  }
  function undone(id) {
    const it = item(id);
    it.state = it.prev || 'yours'; it.chat = it.chat.filter((m) => !m.doneNote);
    if (ui.toast) ui.sel = ui.toast.from; ui.toast = null; render();
  }
  function useAgain(id, n) { const it = item(id); it.use = n; it.chat.push({ k: 'note', text: 'Result ' + n + ' is in use again', useNote: true }); ui.bottom[id] = true; render(); }

  /* ---------- pieces every draft shares ---------- */
  function resBar(it) {
    const cur = shown(it), last = latest(it);
    if (it.results.length < 2) return '<span class="badge d-resn">Result 1</span>';
    const tabs = it.results.map((r) => '<button type="button" class="btn sm" data-act="view" data-id="' + it.id + '" data-arg="' + r.n + '" aria-pressed="' + (r.n === cur.n) + '">Result ' + r.n +
      (it.use === r.n ? ' · in use' : r.n === last.n && !it.use ? ' · newest' : '') + '</button>').join('');
    const again = cur.n !== last.n && it.use !== cur.n ? '<button type="button" class="btn outline sm" data-act="use" data-id="' + it.id + '" data-arg="' + cur.n + '">Use this one again</button>' : '';
    return '<span class="d-resbar"><span class="segmented" role="group" aria-label="Which result">' + tabs + '</span>' + again + '</span>';
  }
  const picSvg = () => '<svg class="d-map" viewBox="0 0 320 132" role="img" aria-label="Map: the sea route from Naples to Palermo">' +
    '<rect class="d-map-sea" width="320" height="132"/>' +
    '<path class="d-map-land" d="M0 0h150l-8 14 22 10 14 22-20 6-30-18-34 4-30-14-64 6z"/><path class="d-map-land" d="M196 96l30-8 40 4 54-10v50H180z"/>' +
    '<path class="d-map-route" d="M150 38c30 10 54 28 66 54"/>' +
    '<circle class="d-map-dot" cx="150" cy="38" r="5"/><circle class="d-map-dot" cx="216" cy="92" r="5"/>' +
    '<text class="d-map-t" x="162" y="34">Naples</text><text class="d-map-t" x="228" y="112">Palermo</text>' +
    '<g class="d-map-ship" transform="translate(176 56)"><path d="M0 8h26l-5 8H5z"/><path d="M7 8V2h10v6"/></g></svg>';
  function partInner(p) {
    const note = p.note ? '<span class="meta d-part-note">' + esc(p.note) + '</span>' : '';
    const fresh = p.fresh ? '<span class="badge active d-new">New</span>' : '';
    if (p.type === 'pic') return '<span class="d-prev"><span class="d-prev-bar"><i></i><i></i><i></i><span class="meta">' + esc(p.url) + '</span></span>' + picSvg() + '<span class="d-prev-cap">' + esc(p.cap) + '</span></span>' + note;
    if (p.type === 'row') return '<span class="d-row"><span class="d-row-t"><strong>' + esc(p.name) + '</strong>' + (p.badge ? '<span class="badge done">' + esc(p.badge) + '</span>' : '') + fresh + '</span><span class="d-row-p">' + esc(p.price) + '</span><span class="meta d-row-s">' + esc(p.say) + '</span></span>' + note;
    if (p.type === 'rows') return '<span class="d-sub"><span class="d-sub-h"><strong>' + esc(p.head) + '</strong>' + fresh + '</span>' + p.rows.map((r) =>
      '<span class="d-row"><span class="d-row-t"><strong>' + esc(r[0]) + '</strong>' + (r[3] ? '<span class="badge done">' + esc(r[3]) + '</span>' : '') + '</span><span class="d-row-p">' + esc(r[2]) + '</span><span class="meta d-row-s">' + esc(r[1]) + '</span></span>').join('') + '</span>' + note;
    if (p.type === 'line') return '<span class="d-line"><span class="d-line-i ' + p.st + '">' + (p.st === 'done' ? ic('check') : p.st === 'working' ? '<span class="spinner"></span>' : ic('comment')) + '</span><span class="d-line-t"><strong>' + esc(p.name) + '</strong><span class="meta">' + esc(p.key) + ' · ' + esc(p.say) + '</span></span>' + fresh + '</span>' + note;
    if (p.type === 'live') return '<span class="d-line"><span class="d-line-i working"><span class="spinner"></span></span><span class="d-line-t"><strong>' + esc(p.text) + '</strong><span class="meta">' + esc(p.key) + '</span></span></span>' + note;
    return '<span class="d-text"><span class="d-sub-h"><strong>' + esc(p.head) + '</strong>' + fresh + '</span><span>' + esc(p.text) + '</span></span>' + note;
  }
  /* the result itself; point=true makes every part a button (draft B) */
  function resView(it, o) {
    o = o || {}; const r = shown(it); const isLast = r.n === latest(it).n;
    const w = it.chat.find((m) => m.k === 'work' && m.state === 'run');
    const list = isLast ? r.parts.filter((p) => p.fresh).concat(r.parts.filter((p) => !p.fresh)) : r.parts; // what is new comes first
    const parts = list.map((p) => {
      const cls = 'd-part d-part--' + p.type + (p.fresh && isLast ? ' is-new' : '') + (ui.point[it.id] === p.id ? ' is-pointed' : '') + (w && w.about === p.id ? ' is-working' : '');
      const q = Object.assign({}, p, { fresh: p.fresh && isLast });
      return o.point && isLast
        ? '<button type="button" class="' + cls + '" data-act="point" data-id="' + it.id + '" data-arg="' + p.id + '" aria-pressed="' + (ui.point[it.id] === p.id) + '" aria-label="Say something about ' + esc(p.label) + '">' + '<span class="d-cue-b">' + partInner(q) + '</span><span class="d-cue" aria-hidden="true">' + ic('comment', 14) + '</span></button>'
        : '<div class="' + cls + '">' + partInner(q) + '</div>';
    });
    const pic = parts.filter((x, i) => list[i].type === 'pic').join('');
    const rest = parts.filter((x, i) => list[i].type !== 'pic').join('');
    const adding = w && !w.about && o.point ? '<div class="d-part is-working d-part--adding"><span class="d-line"><span class="d-line-i working"><span class="spinner"></span></span><span class="d-line-t"><strong>' + esc(w.steps[Math.min(w.at, w.steps.length - 1)]) + '</strong><span class="meta">Result ' + w.n + ' appears here</span></span></span></div>' : '';
    return '<div class="d-res' + (pic ? ' has-pic' : '') + '" data-res="' + it.id + '">' + (pic ? '<div class="d-res-pic">' + pic + '</div>' : '') + '<div class="d-res-body">' + adding + rest + '</div></div>';
  }
  /* the open question with its pictures */
  function decisionFull(it) {
    if (!it.q) return '';
    const q = it.q;
    return '<div class="d-q" role="group" aria-label="' + esc(q.text) + '"><p class="d-q-t"><span class="muted">You decide: </span>' + esc(q.text) + '</p><div class="d-q-opts">' + q.opts.map((o) =>
      '<button type="button" class="d-opt' + (q.picked === o.id ? ' is-picked' : '') + '" data-act="pick" data-id="' + it.id + '" data-arg="' + o.id + '" aria-pressed="' + (q.picked === o.id) + '"' + (q.picked && q.picked !== o.id ? ' disabled' : '') + '>' +
      '<img src="' + o.img + '" alt="' + esc(o.name + ': ' + o.say) + '" loading="eager"><span class="d-opt-t"><strong>' + esc(o.name) + '</strong><span class="meta">' + esc(o.say) + '</span>' +
      (q.picked === o.id ? '<span class="badge done">' + ic('check', 12) + 'Picked</span>' : o.sug && !q.picked ? '<span class="badge active">Suggested</span>' : '') + '</span></button>').join('') + '</div></div>';
  }
  /* the same question, one line, pinned above the box until answered */
  function decisionStrip(it) {
    if (!it.q || it.q.picked) return '';
    return '<div class="d-pinq" role="group" aria-label="Question for you"><span class="d-pinq-t">' + ic('pin', 14) + '<strong>' + esc(it.q.text) + '</strong></span><span class="d-pinq-o">' + it.q.opts.map((o) =>
      '<button type="button" class="btn outline sm" data-act="pick" data-id="' + it.id + '" data-arg="' + o.id + '">' + esc(o.name) + (o.sug ? '<span class="meta">suggested</span>' : '') + '</button>').join('') + '</span></div>';
  }
  function workBlock(it, w, wi) {
    if (w.state === 'done' || w.state === 'undone') {
      const n = w.steps.length;
      return '<article class="chat-answer chat-message"><div class="work" data-state="done"><div class="work-top"><span class="btn ghost sm work-h"><span class="work-i"><span class="ic-wrap">' + ic('check') + '</span></span><span>Worked for ' + (w.took || n + ' s') + ' · ' + n + ' steps</span></span></div></div></article>';
    }
    const stopped = w.state === 'stopped';
    const li = w.steps.map((s, i) => { const st = i < w.at ? 'done' : i === w.at && !stopped ? 'now' : 'todo';
      return st === 'todo' && !stopped ? '' : '<li class="work-step' + (st === 'now' ? ' is-new' : '') + '" data-s="' + (st === 'todo' ? '' : st) + '"><div class="work-step-b"><span class="ic-wrap">' + (st === 'now' ? '<span class="spinner"></span>' : st === 'done' ? ic('check') : ic('minus')) + '</span><span class="grow work-step-w">' + esc(s) + '</span></div></li>'; }).join('');
    return '<article class="chat-answer chat-message"><div class="work" data-state="' + (stopped ? 'stopped' : 'run') + '"><div class="work-top"><span class="btn ghost sm work-h"><span class="work-i"><span class="ic-wrap">' + (stopped ? ic('stop') : '<span class="spinner"></span>') + '</span></span><span>' + (stopped ? 'Stopped' : 'Working on Result ' + w.n) + '</span></span>' +
      (stopped ? '' : '<button type="button" class="btn outline sm" data-act="stop" data-id="' + it.id + '" data-arg="' + wi + '">' + ic('stop', 14) + 'Stop</button>') + '</div><ol class="work-l">' + li + '</ol></div></article>';
  }
  /* the line under your own message: what happened with it */
  function afterLine(it, m) {
    const bits = [];
    if (m.about) bits.push('About ' + esc(m.about));
    if (m.sent) {
      bits.push('Sent to ' + esc(m.sent) + ' · <details class="menu d-route" data-menu="r' + it.chat.indexOf(m) + '"' + (ui.menu === 'r' + it.chat.indexOf(m) ? ' open' : '') + '><summary class="btn ghost xs" aria-haspopup="menu">Change</summary><div class="menu-pop" role="menu">' +
        it.tickets.map((t) => '<button type="button" class="menu-item" role="menuitem" data-act="route" data-id="' + it.id + '" data-arg="' + it.chat.indexOf(m) + ':' + t[0] + '">' + (m.sent === t[0] ? '<span class="menu-tick">' + ic('check', 14) + '</span>' : '<span class="menu-tick"></span>') + '<span>' + esc(t[0]) + ' · ' + esc(t[1]) + '</span></button>').join('') + '</div></details>');
    }
    const w = m.work, wi = w ? it.chat.indexOf(w) : -1;
    const undo = '<button type="button" class="btn ghost xs" data-act="undowork" data-id="' + it.id + '" data-arg="' + wi + '">Undo</button>';
    if (w && w.state === 'run') bits.push('Started on it · ' + undo);
    else if (w && w.state === 'done') bits.push('Result ' + w.n + ' is ready · ' + undo);
    else if (w && w.state === 'stopped') bits.push('Stopped · Result ' + (w.n - 1) + ' stays');
    else if (w && w.state === 'undone') bits.push('Undone · Result ' + (w.n - 1) + ' is back');
    else if (m.mode === 'ask') bits.push('Just asked · the result stays');
    else if (m.mode === 'none') bits.push('Nothing started');
    else if (m.mode === 'answer') bits.push('Answered the question');
    return bits.length ? '<div class="meta d-after">' + bits.map((b) => '<span>' + b + '</span>').join('<span aria-hidden="true">·</span>') + '</div>' : '';
  }
  function cardMsg(it, m) {
    const last = latest(it);
    if (m.n !== last.n) return '<p class="meta d-note">Result ' + m.n + ' · <button type="button" class="btn ghost xs" data-act="view" data-id="' + it.id + '" data-arg="' + m.n + '">Show</button></p>';
    return '<article class="chat-answer chat-message d-cardmsg"><div class="card d-card" data-card="' + it.id + '"><header class="d-card-h"><span class="d-kind">' + kindIcon(it) + '<span>' + esc(it.kindWord + ' · ' + it.key) + '</span></span>' + resBar(it) + '</header>' +
      '<div class="d-card-b"><h3>' + esc(it.title) + '</h3><p class="muted">' + esc(shown(it).say) + '</p>' + decisionFull(it) + resView(it) + '</div></div></article>';
  }
  /* o.card: the result is a message (draft A). o.from: leave out the first messages (draft C shows only replies). */
  function chatLog(it, o) {
    o = o || {}; let list = it.chat.map((m, i) => [m, i]);
    if (o.replies) { const at = it.chat.findIndex((m) => m.k === 'card'); list = list.slice(at + 1); }
    return list.map(([m, i]) => {
      if (m.k === 'me') return '<article class="thread-line msg-row mine chat-message chat-out"><div class="chat-mine"><div class="msg-bubble"><div class="thread-line-text chat-message-text">' + esc(m.text) + '</div><span class="msg-time">' + esc(m.t) + '</span></div></div></article>' + afterLine(it, m);
      if (m.k === 'h') return '<article class="chat-answer chat-message">' + (it.who !== 'Helper' ? '<span class="meta">' + esc(it.who) + '</span>' : '') + '<div class="thread-line-text chat-message-text"><article class="fv-md"><p>' + esc(m.text) + '</p></article></div></article>';
      if (m.k === 'work') return workBlock(it, m, i);
      if (m.k === 'picked') return '<p class="meta d-note d-note--ok">' + ic('check', 14) + esc(m.text) + ' · <button type="button" class="btn ghost xs" data-act="unpick" data-id="' + it.id + '">Undo</button></p>';
      if (m.k === 'note') return '<p class="meta d-note">' + esc(m.text) + (m.doneNote ? ' · <button type="button" class="btn ghost xs" data-act="undone" data-id="' + it.id + '">Undo</button>' : '') + '</p>';
      if (m.k === 'card') return o.card ? cardMsg(it, m) : (m.n > 1 ? '<p class="meta d-note">Result ' + m.n + ' is ready</p>' : '');
      return '';
    }).join('');
  }
  function sendSay(it) {
    const g = guess(it, ui.text[it.id] || '');
    if (g.mode === 'none' || g.mode === 'answer') return ''; // nothing to choose
    const on = (m) => (!g.empty && g.mode === m) + '';
    return '<div class="segmented d-switch" role="group" aria-label="What Send does"><button type="button" class="btn sm" data-act="force" data-id="' + it.id + '" data-arg="ask" aria-pressed="' + on('ask') + '">Just ask</button><button type="button" class="btn sm" data-act="force" data-id="' + it.id + '" data-arg="change" aria-pressed="' + on('change') + '">Change it</button></div>';
  }
  function composer(it, o) {
    o = o || {}; const id = 'box-' + it.id; const g = guess(it, ui.text[it.id] || '');
    const about = ui.point[it.id] ? latest(it).parts.find((p) => p.id === ui.point[it.id]) : null;
    const ph = o.ph || (it.state === 'closed' ? 'Write, and it is live again' : 'Ask, or say what to change');
    return '<div class="chat-composer-area d-box' + (o.small ? ' d-box--small' : '') + ((ui.text[it.id] || '').trim() ? ' has-text' : '') + '" data-box="' + it.id + '">' + (o.noStrip ? '' : decisionStrip(it)) +
      '<div class="chat-box-host attachment-composer composer-box"><form data-form="' + it.id + '">' +
      (about ? '<div class="staged-files d-about" role="group" aria-label="Your message is about"><span class="chip active">About ' + esc(about.label) + '<button type="button" class="btn ghost icon xs" data-act="point" data-id="' + it.id + '" data-arg="' + about.id + '" aria-label="Not about ' + esc(about.label) + '">' + ic('x', 12) + '</button></span></div>' : '') +
      '<label class="sr-only" for="' + id + '">Message about ' + esc(it.title) + '</label>' +
      '<textarea class="composer-field" id="' + id + '" rows="' + (o.small ? 1 : 2) + '" placeholder="' + esc(ph) + '" data-text="' + it.id + '">' + esc(ui.text[it.id] || '') + '</textarea>' +
      '<div class="composer-foot"><button class="btn ghost icon sm d-attach" type="button" aria-label="Attach" title="Attach">' + ic('clip') + '</button><span data-say="' + it.id + '">' + sendSay(it) + '</span><span class="grow"></span>' +
      '<button class="btn primary sm" type="submit" data-key="send" data-send="' + it.id + '" data-state="' + ((ui.text[it.id] || '').trim() ? 'ready' : 'empty') + '">Send</button></div></form></div>' +
      '<p class="meta d-hint" data-hint="' + it.id + '" role="status">' + esc(sayOf(it, g)) + '</p></div>';
  }
  function doneBtn(it) {
    if (it.state === 'closed') return '<span class="meta d-closed">' + ic('check', 14) + 'Done for now</span>';
    return '<button type="button" class="btn ghost sm d-done" data-act="done" data-id="' + it.id + '">Done for now</button>';
  }
  function stateDot(it) { return it.state === 'yours' ? '<span class="dot needs" role="img" aria-label="Waits for you"></span>' : it.state === 'theirs' ? '<span class="dot working" role="img" aria-label="The helper is working"></span>' : '<span class="dot idle" role="img" aria-label="Done for now"></span>'; }
  function toast() {
    if (!ui.toast) return '';
    return '<div class="d-donebar" role="status">' + ic('check', 14) + '<span class="truncate">' + esc(ui.toast.text) + '</span><button type="button" class="btn ghost sm" data-act="undone" data-id="' + ui.toast.undo + '">Undo</button></div>';
  }
  function stepper(it) {
    const list = yours(); const at = list.indexOf(it.id);
    const next = list[(at + 1) % (list.length || 1)];
    const to = (id) => id && id !== it.id ? ' data-act="sel" data-id="' + id + '"' : ' disabled';
    const prev = list[(at - 1 + list.length) % (list.length || 1)];
    return '<span class="d-step"><button type="button" class="btn ghost icon sm" aria-label="The one before"' + to(at < 0 ? list[0] : prev) + '>' + ic('chevron-left') + '</button><span class="d-step-n">' + (at >= 0 ? (at + 1) + ' of ' + list.length + '<span class="d-step-w"> wait for you</span>' : countWords()) + '</span><button type="button" class="btn ghost icon sm" aria-label="The next one"' + to(at < 0 ? list[0] : next) + '>' + ic('chevron-right') + '</button></span>';
  }
  function allMenu() {
    return '<details class="menu d-all" data-menu="all"' + (ui.menu === 'all' ? ' open' : '') + '><summary class="btn ghost sm" aria-haspopup="menu">' + ic('list') + '<span>All</span></summary><div class="menu-pop" role="menu">' +
      ORDER.map((id) => '<button type="button" class="menu-item" role="menuitem" data-act="sel" data-id="' + id + '"' + (id === ui.sel ? ' aria-current="true"' : '') + '>' + stateDot(item(id)) + '<span class="grow truncate">' + esc(item(id).title) + '</span><span class="meta">' + esc(turnWord(item(id))) + '</span></button>').join('') + '</div></details>';
  }
  function chatHead(it, extra) {
    return '<header class="chat-thread-head"><div class="chat-head-top"><span class="presence"><span class="avatar chat-avatar chat-helper-pic" aria-hidden="true"><span class="ic-wrap">' + kindIcon(it) + '</span></span><span class="presence-dot ' + (it.state === 'theirs' || it.busy ? 'working' : '') + '" aria-hidden="true"></span></span>' +
      '<div class="chat-head-text"><h2 class="truncate">' + esc(it.title) + '</h2><div class="chat-head-meta"><span>' + esc(it.kindWord + (it.kind === 'space' ? '' : ' · ' + it.key)) + '</span><span>' + esc(turnWord(it)) + (it.busy ? ' · the lead is still working on something else' : '') + '</span></div></div>' + (extra || '') + doneBtn(it) + '</div></header>';
  }

  /* ---------- A: chat with the card in it ---------- */
  function layoutA() {
    const it = item(ui.sel);
    const row = (id) => { const x = item(id); return '<button type="button" class="chat-list-row d-qrow" data-act="sel" data-id="' + id + '"' + (id === ui.sel ? ' aria-current="true"' : '') + '><span class="d-qrow-i">' + kindIcon(x) + '</span><span class="chat-row-text"><strong>' + esc(x.title) + '</strong><small class="chat-row-preview">' + esc(x.kindWord + (x.kind === 'space' ? '' : ' · ' + x.key)) + '</small><small class="chat-row-preview">' + esc(x.q && !x.q.picked ? x.q.text : latest(x).say) + '</small></span>' + stateDot(x) + '</button>'; };
    const group = (name, ids) => ids.length ? '<h2 class="chat-hist-day">' + name + '</h2>' + ids.map(row).join('') : '';
    return '<section class="chat-page chat-frame chat-thread-open dA"><aside class="chat-list" aria-label="Review"><div class="chat-list-head"><h1 class="chat-list-title">Review</h1><span class="badge needs" data-count>' + countWords() + '</span></div>' +
      '<nav class="chat-hist-list d-queue" aria-label="Review">' + group('Waiting for you', yours()) + group('Helpers working', ORDER.filter((x) => item(x).state === 'theirs')) + group('Done for now', ORDER.filter((x) => item(x).state === 'closed')) + '</nav></aside>' +
      '<div class="chat-main"><div class="d-strip">' + stepper(it) + allMenu() + '</div>' + chatHead(it) + '<div class="chat-log" role="log" aria-live="polite" aria-label="Messages" data-log="' + it.id + '" tabindex="0">' + chatLog(it, { card: true }) + '</div>' + composer(it) + '</div></section>';
  }

  /* ---------- B: point at the result ---------- */
  /* phone: the newest reply stays beside the result */
  function lastSay(it) {
    const at = it.chat.map((m) => m.k).lastIndexOf('me'); const m = it.chat.slice(at + 1).filter((x) => x.k === 'h').pop();
    return m && it.chat[at] && it.chat[at].mode ? '<button type="button" class="dB-last" data-act="tab" data-arg="points">' + ic('comment', 14) + '<span>' + esc(m.text) + '</span></button>' : '';
  }
  function layoutB() {
    const it = item(ui.sel);
    const canPoint = shown(it).n === latest(it).n;
    return '<section class="dB" data-tab="' + ui.tab + '"><header class="dB-bar">' + stepper(it) + allMenu() + '<div class="dB-title"><span class="d-kind">' + kindIcon(it) + '<span>' + esc(it.kindWord + (it.kind === 'space' ? '' : ' · ' + it.key)) + '</span></span><h1 class="truncate">' + esc(it.title) + '</h1></div>' +
      '<span class="grow"></span>' + resBar(it) + doneBtn(it) + '</header>' +
      '<div class="dB-body"><div class="dB-stage" data-scroll="stage"><div class="dB-sheet"><p class="meta dB-tip">' + ic('target', 14) + (canPoint ? 'Click any part and write what you think of it.' : 'This is an older result. The newest one can be pointed at.') + '</p><p class="dB-say">' + esc(shown(it).say) + '</p>' + decisionFull(it) + resView(it, { point: true }) + '</div></div>' +
      '<aside class="chat-page d-chat dB-side" aria-label="Chat"><div class="chat-main"><h2 class="dB-side-h">Chat</h2><div class="chat-log" role="log" aria-live="polite" aria-label="Messages" data-log="' + it.id + '" tabindex="0">' + (chatLog(it) || '') + '</div>' + '<nav class="segmented dB-tabs" aria-label="Show"><button type="button" class="btn sm" data-act="tab" data-arg="result" aria-pressed="' + (ui.tab === 'result') + '">Result</button><button type="button" class="btn sm" data-act="tab" data-arg="points" aria-pressed="' + (ui.tab === 'points') + '">Chat</button></nav>' + lastSay(it) + composer(it, { ph: it.state === 'closed' ? 'Write, and it is live again' : 'Click a part, or write here' }) + '</div></aside></div></section>';
  }

  /* ---------- C: one running conversation ---------- */
  function layoutC() {
    const order = ORDER.slice();
    const post = (id) => {
      const it = item(id); const closed = it.state === 'closed'; const replies = chatLog(it, { replies: true });
      return '<article class="card dC-post" data-post="' + id + '" data-state="' + it.state + '"><header class="dC-post-h"><span class="avatar chat-avatar chat-helper-pic" aria-hidden="true"><span class="ic-wrap">' + kindIcon(it) + '</span></span><div class="dC-post-t"><h2>' + esc(it.title) + '</h2><span class="meta">' + esc(it.who + ' · ' + it.kindWord + (it.kind === 'space' ? '' : ' ' + it.key) + ' · ' + it.when) + '</span></div>' +
        '<span class="badge ' + (it.state === 'yours' ? 'needs' : it.state === 'theirs' ? 'working' : 'paused') + '">' + esc(turnWord(it)) + '</span>' + (closed ? '' : doneBtn(it)) + '</header>' +
        '<div class="dC-post-in"><div class="dC-post-b"><div class="dC-res-h"><p>' + esc(shown(it).say) + '</p>' + resBar(it) + '</div>' + (closed ? '' : decisionFull(it) + resView(it)) + '</div>' +
        (replies ? '<div class="chat-page d-chat dC-replies"><div class="chat-log" role="log" aria-live="polite" aria-label="Replies">' + replies + '</div></div>' : '') +
        '<div class="chat-page d-chat dC-boxwrap">' + composer(it, { small: true }) + '</div></div></article>';
    };
    const fresh = ui.fresh ? '<button type="button" class="btn primary sm dC-new" data-act="fresh">' + ic('up', 14) + '1 new · Result ' + ui.fresh.n + ' of ' + esc(item(ui.fresh.id).title) + '</button>' : '';
    return '<section class="dC" data-scroll="stream"><div class="dC-col"><header class="dC-top"><h1>Review</h1><span class="badge needs" data-count>' + countWords() + '</span></header>' + fresh + order.map(post).join('') + '<p class="meta dC-end">That is all. New results show up here by themselves.</p></div></section>';
  }

  /* ---------- D: your turn / their turn ---------- */
  function layoutD() {
    const it = item(ui.sel); const list = yours(); const next = list.find((x) => x !== it.id && list.indexOf(x) > list.indexOf(it.id)) || list.find((x) => x !== it.id);
    const why = it.state === 'yours' ? (it.q && !it.q.picked ? 'The lead needs one answer from you.' : it.who + ' finished Result ' + latest(it).n + '. Ask, change it, or leave it.')
      : it.state === 'theirs' ? (working(it) ? it.who + ' is working on what you wrote.' : it.who + ' goes on with your answer.') : 'Quiet since yesterday. Write and it is live again.';
    return '<section class="dD" data-turn="' + it.state + '"><div class="dD-turn"><span class="dD-turn-w">' + (it.state === 'theirs' ? '<span class="spinner"></span>' : it.state === 'yours' ? '<span class="dot needs"></span>' : '<span class="dot idle"></span>') + '<strong>' + esc(turnWord(it)) + '</strong></span><span class="dD-turn-why">' + esc(why) + '</span><span class="grow"></span>' +
      '<span class="dD-next"><span class="meta" data-count>' + countWords() + '</span>' + allMenu() + (next ? '<button type="button" class="btn outline sm" data-act="sel" data-id="' + next + '"><span class="truncate">Next<span class="dD-next-t">: ' + esc(item(next).title) + '</span></span>' + ic('chevron-right', 14) + '</button>' : '') + '</span></div>' +
      '<header class="dD-head"><div class="dD-head-t"><span class="d-kind">' + kindIcon(it) + '<span>' + esc(it.kindWord + (it.kind === 'space' ? '' : ' · ' + it.key) + (it.tickets ? ' · ' + it.tickets.length + ' tickets' : '')) + '</span></span><h1 class="truncate">' + esc(it.title) + '</h1></div><span class="grow"></span>' +
      (it.state === 'closed' ? '' : '<span class="meta dD-quiet">Goes quiet by itself on 8 Jan</span>') + doneBtn(it) + '</header>' +
      '<div class="dD-body"><section class="card dD-pin" aria-label="The result" data-scroll="pin"><header class="d-card-h"><span class="d-kind">' + ic('pinned', 14) + '<span>' + esc(shown(it).say) + '</span></span>' + resBar(it) + '<button type="button" class="btn ghost icon sm" data-act="fold" data-id="' + it.id + '" aria-expanded="' + !ui.fold[it.id] + '" aria-label="' + (ui.fold[it.id] ? 'Show the result' : 'Fold the result') + '">' + ic(ui.fold[it.id] ? 'chevron-down' : 'chevron-up') + '</button></header>' + (ui.fold[it.id] ? '' : '<div class="dD-pin-b">' + decisionFull(it) + resView(it) + '</div>') + '</section>' +
      '<div class="chat-page d-chat dD-chat"><div class="chat-main"><div class="chat-log" role="log" aria-live="polite" aria-label="Messages" data-log="' + it.id + '" tabindex="0">' + chatLog(it) + '</div>' + composer(it) + '</div></div></div></section>';
  }

  /* ---------- render ---------- */
  const LAYOUT = { a: layoutA, b: layoutB, c: layoutC, d: layoutD };
  /* to the newest line; a result card shows from its top */
  function toEnd(el) {
    const c = el.lastElementChild;
    el.scrollTop = c && c.classList.contains('d-cardmsg') ? el.scrollTop + c.getBoundingClientRect().top - el.getBoundingClientRect().top - 12 : el.scrollHeight;
  }
  let down = false, waiting = false; // never swap the page under a finger: a click that spans a redraw would be lost
  root.addEventListener('pointerdown', () => { down = true; }, true);
  ['pointerup', 'pointercancel'].forEach((n) => window.addEventListener(n, () => { down = false; if (waiting) { waiting = false; setTimeout(render, 0); } }, true));
  function render() {
    if (down) { waiting = true; return; }
    const act = document.activeElement;
    const focus = act && act.dataset && act.dataset.text ? { id: act.id, s: act.selectionStart, e: act.selectionEnd } : null;
    const keep = {};
    root.querySelectorAll('[data-log],[data-scroll]').forEach((el) => { keep[el.dataset.log ? 'l' + el.dataset.log : 's' + el.dataset.scroll] = el.scrollTop; });
    root.innerHTML = toast() + LAYOUT[DRAFT]();
    root.querySelectorAll('[data-log]').forEach((el) => {
      const id = el.dataset.log;
      if (ui.bottom[id] || keep['l' + id] == null) toEnd(el); else el.scrollTop = keep['l' + id];
    });
    root.querySelectorAll('[data-scroll]').forEach((el) => { if (keep['s' + el.dataset.scroll] != null) el.scrollTop = keep['s' + el.dataset.scroll]; });
    if (DRAFT === 'b') { const n = root.querySelector('.d-part.is-new, .d-part--adding'); if (n && ui.bottom[ui.sel]) n.scrollIntoView({ block: 'nearest' }); }
    ui.bottom = {};
    if (focus) { const el = document.getElementById(focus.id); if (el) { el.focus({ preventScroll: true }); try { el.setSelectionRange(focus.s, focus.e); } catch (e) { /* not a text field */ } } }
    frame();
  }
  /* the menu count and, in draft D, the menu entry itself */
  function frame() {
    const n = yours().length; const word = DRAFT === 'd' ? 'Your turn' : 'Review';
    document.querySelectorAll('#side-nav a[href$="review/review.html"], #tabbar a[data-tab="review"], [data-d7008-nav]').forEach((a) => {
      a.setAttribute('aria-label', word + ', ' + countWords().toLowerCase());
      const l = a.querySelector('.nav-label, .tab-label'); if (l) l.textContent = word;
      const c = a.querySelector('.count'); if (c) { c.textContent = n; c.hidden = n === 0; c.title = countWords(); c.setAttribute('aria-label', countWords()); }
      a.setAttribute('href', location.pathname.split('/').pop()); a.dataset.d7008Nav = '1';
    });
    const crumb = document.getElementById('crumb');
    if (crumb) crumb.textContent = DRAFT === 'd' ? (item(ui.sel).kind === 'space' ? 'Spaces · ' : 'Tickets · ') + item(ui.sel).key : 'Review';
  }

  /* ---------- events ---------- */
  root.addEventListener('click', (ev) => {
    const open = root.querySelector('details[data-menu][open]');
    if (open && !open.contains(ev.target)) { open.open = false; ui.menu = null; }
    const b = ev.target.closest('[data-act]'); if (!b || b.disabled) return;
    const id = b.dataset.id, arg = b.dataset.arg;
    switch (b.dataset.act) {
      case 'sel': ui.sel = id; ui.menu = null; ui.bottom[id] = true; ui.tab = 'result'; render(); { const t = document.getElementById('box-' + id); if (t && matchMedia('(min-width:721px)').matches) t.focus({ preventScroll: true }); } break;
      case 'force': ui.force[id] = arg; updateSay(id); { const t = document.getElementById('box-' + id); if (t) t.focus({ preventScroll: true }); } break;
      case 'pick': pick(id, arg); break;
      case 'unpick': unpick(id); break;
      case 'done': done(id); break;
      case 'fold': ui.fold[id] = !ui.fold[id]; ui.bottom[id] = true; render(); break;
      case 'undone': undone(id); break;
      case 'stop': stop(id, +arg); break;
      case 'undowork': undoWork(id, +arg); break;
      case 'view': ui.view[id] = +arg; render(); break;
      case 'use': useAgain(id, +arg); break;
      case 'tab': ui.tab = arg; ui.bottom[ui.sel] = true; render(); break;
      case 'point': ui.point[id] = ui.point[id] === arg ? null : arg; render(); { const t = document.getElementById('box-' + id); if (t && ui.point[id]) t.focus({ preventScroll: true }); } break;
      case 'route': { const [mi, key] = arg.split(':'); item(id).chat[+mi].sent = key; ui.menu = null; render(); break; }
      case 'fresh': { const p = root.querySelector('[data-post="' + ui.fresh.id + '"]'); ui.fresh = null; render(); const q = p && root.querySelector('[data-post="' + p.dataset.post + '"]'); if (q) q.scrollIntoView({ block: 'start', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); break; }
    }
  });
  root.addEventListener('toggle', (ev) => { const d = ev.target; if (d.dataset && d.dataset.menu) ui.menu = d.open ? d.dataset.menu : (ui.menu === d.dataset.menu ? null : ui.menu); }, true);
  function updateSay(id) {
    const it = item(id); const g = guess(it, ui.text[id] || '');
    root.querySelectorAll('[data-say="' + id + '"]').forEach((el) => { el.innerHTML = sendSay(it); });
    root.querySelectorAll('[data-box="' + id + '"]').forEach((el) => { el.classList.toggle('has-text', !!(ui.text[id] || '').trim()); });
    root.querySelectorAll('[data-send="' + id + '"]').forEach((el) => { el.dataset.state = (ui.text[id] || '').trim() ? 'ready' : 'empty'; });
    root.querySelectorAll('[data-hint="' + id + '"]').forEach((el) => { el.textContent = sayOf(it, g); });
  }
  root.addEventListener('input', (ev) => { const t = ev.target; if (!t.dataset.text) return; ui.text[t.dataset.text] = t.value; updateSay(t.dataset.text); });
  root.addEventListener('keydown', (ev) => {
    const t = ev.target; if (!t.dataset || !t.dataset.text) return;
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); send(t.dataset.text); }
  });
  root.addEventListener('submit', (ev) => { ev.preventDefault(); const f = ev.target.closest('[data-form]'); if (f) send(f.dataset.form); });

  /* ---------- a state by address, for pictures: ?s=start|asked|working|result2|epic|answered|space|closed|done|new, &t=words in the box, &p=part pointed at ---------- */
  function preset(s) {
    frozen = true;
    const say = (id, text) => { ui.text[id] = text; send(id); };
    if (s === 'asked' || s === 'working' || s === 'result2') say('t', 'Is the night ferry cheaper?');
    if (s === 'working' || s === 'result2') {
      say('t', 'Add a hotel near the port');
      const w = item('t').chat.find((m) => m.k === 'work' && m.state === 'run');
      if (s === 'working') w.at = 2; else finish(item('t'), w);
    }
    if (s === 'epic' || s === 'answered') { ui.sel = 'e'; if (s === 'answered') { say('e', 'Make the words shorter'); const w = item('e').chat.find((m) => m.k === 'work' && m.state === 'run'); finish(item('e'), w); pick('e', 'a', true); } }
    if (s === 'space') ui.sel = 's';
    if (s === 'closed') ui.sel = 'c';
    if (s === 'done') done('t');
    if (s === 'new') { say('s', 'Ask Blitz Move for a Saturday'); finish(item('s'), item('s').chat.find((m) => m.k === 'work' && m.state === 'run')); }
    ui.fresh = s === 'new' ? ui.fresh : null;
    frozen = s === 'working';
  }
  const s = new URLSearchParams(location.search).get('s');
  if (s && s !== 'start') preset(s);
  const typed = new URLSearchParams(location.search).get('t'); // words already in the box, for pictures
  if (typed) ui.text[ui.sel] = typed;
  const pointed = new URLSearchParams(location.search).get('p'); // a part already pointed at (draft B), for pictures
  if (pointed) ui.point[ui.sel] = pointed;
  render();
  if (DRAFT === 'c' && s && { epic: 'e', answered: 'e', space: 's', closed: 'c' }[s]) { const p = root.querySelector('[data-post="' + { epic: 'e', answered: 'e', space: 's', closed: 'c' }[s] + '"]'); if (p) p.scrollIntoView({ block: 'start' }); }
  const stick = () => root.querySelectorAll('[data-log]').forEach(toEnd);
  window.addEventListener('load', stick); if (document.fonts && document.fonts.ready) document.fonts.ready.then(stick);
  window.d7008 = { ITEMS, ui, yours }; // for the click-through script
})();
