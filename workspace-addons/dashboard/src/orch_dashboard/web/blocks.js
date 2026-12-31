'use strict';
// Add-on view blocks (contract: orch.addon-view/1). Builds DOM with textContent only: add-on text never becomes HTML.
// Links: a ticket id opens the ticket here, an https URL opens in a new tab. Nothing else is ever a link.
const OrchBlocks = (() => {
  const SVG = 'http://www.w3.org/2000/svg';
  const TONES = ['neutral', 'good', 'warn', 'needs-you', 'bad'];
  const TONE_WORD = {good: 'OK', warn: 'Check', 'needs-you': 'Needs you', bad: 'Failed', neutral: ''};
  const tone = t => TONES.includes(t) ? t : 'neutral';
  const TICKET = /^t_[a-z0-9]{6,16}$/;
  const HTTPS = /^https:\/\/[^\s<>"'`]+$/;
  const arr = v => Array.isArray(v) ? v : [];
  const picked = new Map();   // a table's chosen tab and Show more, kept over repaints (title|filter column)
  const ADDON = /^addon:([a-z][a-z0-9-]{1,31})(\/[A-Za-z0-9_./-]{0,100})?$/;
  const OWN = /^addon:(?![/\\])(?!.*\.\.)([A-Za-z0-9_./?=&%-]{0,300})$/;   // a page of the add-on whose view this is
  // a page of the dashboard (hash route); also the conversation with a workspace in Chat, or one message of it (O-26, W-055)
  const APP = /^app:(?:(home|tickets|notes|chat|settings|addon)(\/[a-z][a-z0-9-]{0,31}){0,2}|chat\/ws_[a-z0-9]{10}(\/m_[a-z0-9]{16})?)$/;
  const FILE = /^f_[a-z0-9]+$/;
  const APP_NAME = /^[a-z0-9-]{2,40}$/;
  const LOCAL = /^http:\/\/(127\.0\.0\.1|localhost):\d{1,5}\/?$/;
  const shownAll = new Set();   // tables whose "Show more" was pressed (by title), kept while the page is open
  let opts = {};   // {addonUrl(name) -> local page address or null}, set per render()
  const openLogs = new Set();   // ids whose whole log is open: kept when the page refreshes (ORCH-1130)
  const VERB = /^[a-z][a-z-]{0,20}$/;
  const HIDDEN = /[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]/;
  const ITEM = /^[a-z]{1,2}_[a-z0-9]{6,16}$/;   // the id of one thing an add-on keeps (a ticket t_…, a lesson l_…); one or two letters

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null && text !== '') e.textContent = String(text);
    return e;
  }
  // A ticket number (ORCH-1197) never breaks at its dash on a narrow screen (daily look 23 Nov: '(ORCH-' / '1197)').
  const REF = /\b[A-Z][A-Z0-9]{1,9}-\d+\b/g;
  function keepRefs(text) {
    const s = String(text ?? ''), out = [];
    let at = 0;
    for (const m of s.matchAll(REF)) {
      if (m.index > at) out.push(s.slice(at, m.index));
      out.push(el('span', 'nobreak', m[0])); at = m.index + m[0].length;
    }
    if (at < s.length) out.push(s.slice(at));
    return out;
  }
  // The place in line in words: 1st, 2nd, 3rd, 11th (daily look 23 Nov: a bare '1' before '#2661').
  function ordinal(n) {
    const end = n % 100 >= 11 && n % 100 <= 13 ? 'th' : ({1: 'st', 2: 'nd', 3: 'rd'})[n % 10] || 'th';
    return n + end;
  }
  // Icons come from the kit's one set (kit/icons.js, trusted constants, parsed as SVG, never as page HTML); an unknown
  // name draws an empty icon instead of a stray glyph.
  function icon(id, cls) {
    const markup = window.icon ? window.icon(id === 'chevron' ? 'chevron-right' : id, 16, cls || '') : '';
    // the kit's markup has no xmlns: without it the parsed <svg> is in no namespace and draws nothing (ORCH-3484)
    const ns = markup ? markup.replace(/^<svg(?![^>]*\sxmlns=)/, '<svg xmlns="' + SVG + '"') : '';
    const svg = ns ? new DOMParser().parseFromString(ns, 'image/svg+xml').documentElement : null;
    if (svg && svg.localName === 'svg') return document.importNode(svg, true);
    const s = document.createElementNS(SVG, 'svg');
    s.setAttribute('class', 'ic' + (cls ? ' ' + cls : '')); s.setAttribute('aria-hidden', 'true');
    return s;
  }
  // Wrap `child` in a link when `link` is a ticket id, an https URL or a local app address; otherwise return it as is.
  function linked(cls, link, child) {
    const l = typeof link === 'string' ? link : '';
    if (APP.test(l)) { const a = el('a', cls); a.href = '#' + l.slice(4); a.append(...child); return a; }  // a page of the dashboard itself
    const own = opts.self ? OWN.exec(l) : null;
    const am = own ? [l, opts.self, own[1] ? '/' + own[1] : ''] : ADDON.exec(l);
    if (am && !am[2]?.includes('..')) {
      // `addon:<name>/<path>`: that add-on's own page when it runs here, else a Start button (the page starts it).
      const base = typeof opts.addonUrl === 'function' ? opts.addonUrl(am[1]) : null;
      const inApp = typeof base === 'string' && LOCAL.test(base) && typeof opts.inApp === 'function' ? opts.inApp(am[1]) : null;
      if (inApp) { const a = el('a', cls); a.href = inApp(am[2] || '/'); a.append(...child); return a; }  // the add-on's page inside this app
      if (typeof base === 'string' && LOCAL.test(base)) {
        const a = el('a', cls); a.href = base.replace(/\/$/, '') + (am[2] || '/'); a.target = '_blank'; a.rel = 'noopener noreferrer'; a.append(...child);
        a.append(el('span', 'sr-only', ' (opens in a new tab)'));
        return a;
      }
      const b = el('button', cls + ' btn outline sm'); b.type = 'button'; b.dataset.action = 'start'; b.append(...child);
      b.append(el('span', '', ' · Start ' + am[1]));
      return b;
    }
    if (TICKET.test(l)) { const a = el('a', cls); a.href = '#ticket/' + encodeURIComponent(l); a.append(...child); return a; }
    if (HTTPS.test(l) || LOCAL.test(l)) {  // an https page, or an app on this computer (http://127.0.0.1:<port>)
      const a = el('a', cls); a.href = l; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.append(...child);
      const sr = el('span', 'sr-only', ' (opens in a new tab)'); a.append(sr);
      return a;
    }
    const d = el('div', cls); d.append(...child);
    return d;
  }
  const toneDot = t => { const d = el('span', 'tdot t-' + tone(t)); d.setAttribute('role', 'img'); d.setAttribute('aria-label', TONE_WORD[tone(t)] || 'Normal'); return d; };
  const toneTag = t => TONE_WORD[tone(t)] ? el('span', 'tone-word t-' + tone(t), TONE_WORD[tone(t)]) : null;
  const chip = c => { const s = el('span', 'chip' + (c.tone && c.tone !== 'neutral' ? ' t-' + tone(c.tone) : ''), c.label); return s; };
  const CHIP_TONE = {good: 'success', warn: 'warning', 'needs-you': 'attn', bad: 'danger', neutral: ''};
  const toneChip = (t, text, extra) => el('span', ['chip', CHIP_TONE[tone(t)], extra].filter(Boolean).join(' '), text);
  const shownLink2 = l => typeof l === 'string' && (TICKET.test(l) || HTTPS.test(l) || APP.test(l));
  const on = (node, ev, fn) => { if (node && typeof node.addEventListener === 'function') node.addEventListener(ev, fn); };
  const NICE = [2, 4, 6, 8, 10, 20, 30, 40, 50, 60, 80, 100, 150, 200, 300, 400, 500, 1000];   // even: the middle line is a whole number
  const nice = v => NICE.find(x => x >= v) || Math.ceil(v / 1000) * 1000;
  const pct = (v, max) => Math.max(0, Math.min(100, max > 0 ? v / max * 100 : 0)).toFixed(1) + '%';
  const parseDate = v => { const d = new Date(/^\d{4}-\d{2}-\d{2}$/.test(v) ? v + 'T00:00:00' : v); return Number.isNaN(d.getTime()) ? null : d; };
  const hm = d => typeof window !== 'undefined' && window.UI?.clock ? window.UI.clock(d) : d.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit', hour12: false});
  const dayLabel = d => typeof window !== 'undefined' && window.UI?.stamp ? window.UI.stamp(d, {time: false}) : d.toLocaleDateString('en-GB', {weekday: 'short', day: 'numeric', month: 'short'});
  function duration(sec) {
    if (!Number.isFinite(Number(sec))) return '';
    // rounded first, to the unit shown last: rounding the rest alone read "59 min 60 s" and "1 h 60 min"
    const n = Math.round(Number(sec));
    if (n < 60) return n + ' s';
    if (n < 3600) return Math.floor(n / 60) + ' min' + (n % 60 ? ' ' + n % 60 + ' s' : '');
    const m = Math.round(n / 60);
    return Math.floor(m / 60) + ' h ' + m % 60 + ' min';
  }
  function cell(col, v) {
    const td = el('td');
    // cell-none: no value; a compact row at phone width leaves it out instead of a lone dash
    if (v == null) { td.className = 'cell-none'; td.textContent = '—'; return td; }
    if (col.type === 'number') { td.className = 'num'; td.textContent = String(v); }
    else if (col.type === 'duration') { const d = duration(v); td.className = d ? 'num' : 'num cell-none'; td.textContent = d || '—'; }
    else if (col.type === 'date') { const d = parseDate(String(v)); td.textContent = d ? (/T/.test(String(v)) ? dayLabel(d) + ' ' + hm(d) : dayLabel(d)) : '—'; }
    else if (col.type === 'tone') { td.append(toneDot(String(v))); const w = toneTag(String(v)); if (w) td.append(' ', w); }
    else td.textContent = String(v);
    return td;
  }

  // An action is only drawn when it is the one generic add-on op with a plain verb and a ticket id as target.
  // The page (not this file) turns the data attributes into a request: the DOM carries no code.
  function actionAttrs(node, a, label) {
    const args = a && a.args || {};
    if (a && a.op === 'addon.edit' && TICKET.test(String(args.target))) { node.dataset.addonEdit = String(args.target); return true; }
    // shared-link ops only on the page of the add-on with the `links` panel (opts.links)
    const nat = a && /^link\.(copy|extend|stop|pin|unpin|unpreview)$/.exec(String(a.op));
    if (nat && opts.links === true && FILE.test(String(args.id))) { node.dataset.native = 'link-' + nat[1]; node.dataset.linkId = String(args.id); node.textContent = LINK_LABEL[a.op]; node.setAttribute('aria-label', LINK_LABEL[a.op]); return true; }   // always orch's words
    // a published app's Copy link and Settings, on the same page: the DOM carries only the checked app name
    const app = a && /^app\.(copy|open|settings|pin|unpin)$/.exec(String(a.op));
    if (app && opts.links === true && APP_NAME.test(String(args.name))) { node.dataset.native = 'app-' + app[1]; node.dataset.appName = String(args.name); node.textContent = LINK_LABEL[a.op]; node.setAttribute('aria-label', LINK_LABEL[a.op] + ' of ' + String(args.name)); return true; }
    // A schedule that came by sync: "Allow on this computer" (the page signs it with the sync add-on; DOM = ticket id only)
    if (a && a.op === 'addon.allow' && TICKET.test(String(args.target))) { node.dataset.syncAllow = String(args.target); node.textContent = 'Allow on this computer'; node.setAttribute('aria-label', 'Allow on this computer'); return true; }   // always orch's words
    // One text line in a small window (addon.prompt): the dialog is the page's; here only checked plain text goes into the DOM.
    if (a && a.op === 'addon.prompt' && VERB.test(String(args.verb)) && ITEM.test(String(args.target)) && typeof args.value === 'string' && args.value.length <= 200 && !HIDDEN.test(args.value) && typeof args.label === 'string' && args.label.length >= 1 && args.label.length <= 40 && !HIDDEN.test(args.label)) {
      node.dataset.addonPrompt = String(args.target); node.dataset.verb = String(args.verb); node.dataset.value = args.value; node.dataset.promptLabel = args.label;
      return true;
    }
    const ok = a && a.op === 'addon.act' && VERB.test(String(args.verb)) && ITEM.test(String(args.target));
    if (!ok) return false;
    node.dataset.addonAct = 'true'; node.dataset.verb = String(args.verb); node.dataset.target = String(args.target);
    if (args.review === true) node.dataset.review = 'true';   // the page shows what the add-on says it does before the click
    if (label) node.dataset.label = label;
    return true;
  }
  const LINK_LABEL = {'link.copy': 'Copy link', 'link.extend': 'Extend', 'link.stop': 'Stop sharing', 'link.pin': 'Pin', 'link.unpreview': 'Remove preview', 'link.unpin': 'Unpin', 'app.copy': 'Copy link', 'app.open': 'Open', 'app.settings': 'Settings', 'app.pin': 'Pin', 'app.unpin': 'Unpin'};
  const rowButton = (a, cls) => {
    const ghost = a.action && (a.action.op === 'addon.edit' || a.action.op === 'addon.prompt' || a.action.op === 'link.extend' || a.action.op === 'link.stop' || a.action.op === 'link.unpreview' || a.action.op === 'app.settings' || a.action.op === 'app.open');
    const fixed = a.action && LINK_LABEL[a.action.op];   // a link op always says what it does, in orch's own words
    const b = el('button', 'btn ' + (ghost && a.tone !== 'bad' ? 'ghost' : 'outline') + ' sm' + (a.tone === 'bad' ? ' danger' : '') + (cls ? ' ' + cls : ''), fixed || a.label); b.type = 'button';
    if (a.confirm) b.dataset.confirm = String(a.confirm);
    return actionAttrs(b, a.action, a.label) ? b : null;
  };
  // A shared link also gets "Open" (owner 15 Nov, fb4): same checked link id, the page opens the link in a new tab.
  const openFirst = b => {
    if (b.dataset.native !== 'link-copy') return [b];
    const o = el('button', 'btn ghost sm', 'Open'); o.type = 'button'; o.dataset.native = 'link-open'; o.dataset.linkId = b.dataset.linkId; o.setAttribute('aria-label', 'Open link');
    return [o, b];
  };
  // Heading row of a block: the title, then quiet text (`meta`, or the `count`) at the right.
  function blkHead(b, tag) {
    const quiet = b.meta || (Number.isInteger(b.count) ? String(b.count) : '');
    if (!quiet) return b.title ? el(tag || 'h2', 'blk-title', b.title) : null;
    const d = el('div', 'blk-head'); if (b.title) d.append(el(tag || 'h2', 'blk-title', b.title));
    d.append(el('span', 'meta', quiet));
    return d;
  }
  const shownLink = to => typeof to === 'string' && (APP.test(to) || TICKET.test(to) || HTTPS.test(to) || LOCAL.test(to));  // LOCAL: an app on this computer (ORCH-846)
  const MARKS = {arrow: '\u2197', repeat: '\u21ba', dash: '\u2014'};
  function emptyState(e) {
    // The one master empty state (UI.state); the buttons stay real links checked by shownLink.
    // D4 (26 Nov): the master's one empty page (UI.pageEmpty): what is missing, one sentence, the first step right there.
    let d;
    if (typeof window !== 'undefined' && window.UI && window.UI.pageEmpty) {
      d = window.UI.pageEmpty({title: e.title, text: e.text}); d.classList.add('blk-empty');
      const x = e.button && shownLink(e.button.to) ? ['button', 'btn primary sm'] : e.link && shownLink(e.link.to) ? ['link', 'btn outline sm'] : null;
      if (x) { const a = linked(x[1], e[x[0]].to, [e[x[0]].label]); a.className = x[1]; const step = el('div', 'page-empty-step'); step.append(a); d.append(step); }
      return d;
    }
    if (typeof window !== 'undefined' && window.UI && window.UI.state) { d = window.UI.state({kind: 'empty', title: e.title, text: e.text}); d.classList.add('blk-empty'); }
    else { d = el('div', 'empty blk-empty'); const mark = el('span', 'empty-mark', MARKS[e.mark] || MARKS.arrow); mark.setAttribute('aria-hidden', 'true'); d.append(mark, el('h3', '', e.title)); if (e.text) d.append(el('p', '', e.text)); }
    for (const [key, cls] of [['button', 'btn primary sm'], ['link', 'btn outline sm']]) {
      const x = e[key]; if (!x || !shownLink(x.to)) continue;
      const a = linked(cls, x.to, [x.label + (key === 'link' ? ' \u2192' : '')]);
      a.className = cls; d.append(a);
    }
    return d;
  }
  // "Send a message" opens its workspace thread in Chat via messageSend. The DOM carries only the checked peer id.
  const PEER = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
  function sendButton(it) {
    const a = arr(it.actions).find(x => x && x.action && x.action.op === 'message.send' && x.action.args && PEER.test(String(x.action.args.workspace)));
    if (!a) return null;
    const b = el('button', 'btn outline sm send-msg', a.label || 'Send a message'); b.type = 'button';
    b.dataset.sendTo = String(a.action.args.workspace); b.dataset.who = String(it.title || '');
    b.setAttribute('aria-label', (a.label || 'Send a message') + ' to ' + String(it.title || ''));
    return b;
  }
  function toggleEl(t) {
    if (t && t.action && /^link\./.test(String(t.action.op))) return null;   // a switch never carries a shared-link op
    const b = el('button', 'switch'); b.type = 'button';
    b.setAttribute('role', 'switch'); b.setAttribute('aria-checked', t.on ? 'true' : 'false'); b.setAttribute('aria-label', String(t.label));
    return actionAttrs(b, t.action, t.label) ? b : null;
  }
  function detailList(rows) {
    const dl = el('dl', 'acc-detail');
    for (const r of rows) {
      const d = el('div'), dt = el('dt', '', r.label), dd = el('dd', r.tone ? 't-' + tone(r.tone) : '');
      if (arr(r.lines).length) arr(r.lines).forEach(l => dd.append(el('p', 'acc-line', l)));
      else dd.append(String(r.value ?? ''));  // Copy only exists for the value that is shown
      if (r.copy && r.value && !arr(r.lines).length) {
        const c = el('button', 'btn ghost xs', 'Copy'); c.type = 'button'; c.dataset.copyText = String(r.value);
        c.setAttribute('aria-label', 'Copy ' + r.label); dd.append(' ', c);
      }
      d.append(dt, dd); dl.append(d);
    }
    return dl;
  }
  function ticketLinks(items) {
    const box = el('div', 'acc-tickets');
    for (const t of items) {
      const a = el('a', 'acc-ticket'); a.href = '#ticket/' + encodeURIComponent(t.id);
      a.append(el('span', 'li-title', t.title));
      if (t.key) a.append(el('span', 'mono', t.key));
      if (t.status) a.append(chip(t.status));
      box.append(a);
    }
    return box;
  }
  function accordionItem(it, key) {
    const li = el('li', 'acc-li'), sw = it.toggle ? toggleEl(it.toggle) : null;
    const sendBtn = sendButton(it);
    const buttons = arr(it.actions).filter(a => !(a && a.action && a.action.op === 'message.send')).map(a => {
      const b = el('button', 'btn outline sm' + (a.tone === 'bad' ? ' danger' : ''), a.label); b.type = 'button';
      if (a.confirm) b.dataset.confirm = String(a.confirm);
      return actionAttrs(b, a.action, a.label) ? b : null;
    }).filter(Boolean);
    const expandable = arr(it.detail).length || arr(it.tickets).length;
    // A switch says what it turns on: the add-on's short words sit beside it (bug hunt 17 Nov: a bare On/Off).
    const swText = sw && it.toggle.text ? el('span', 'switch-text', it.toggle.text) : null;
    if (swText) swText.setAttribute('aria-hidden', 'true');
    const finish = () => { if (sendBtn) li.append(sendBtn); if (swText) li.append(swText); if (sw) li.append(sw); return li; };
    const main = el('span', 'li-main'), liTitle = el('span', 'li-title'); liTitle.append(...keepRefs(it.title)); main.append(liTitle);
    if (it.subtitle) main.append(el('small', 'li-sub', it.subtitle));
    if (arr(it.chips).length) { const c = el('span', 'tags'); c.append(...it.chips.map(chip)); main.append(c); }
    if (!expandable) {  // nothing to open: the buttons stay visible at the end of the row (#863)
      const row = el('div', 'li-row grow'); row.append(toneDot(it.tone), main); li.append(row);
      if (buttons.length) { const acts = el('div', 'row-acts'); acts.append(...buttons); li.append(acts); }
      return finish();
    }
    const d = el('details', 'acc grow'); d.dataset.key = key;
    const sum = el('summary', 'li-row'); sum.append(el('span', 'chev'), toneDot(it.tone), main);
    const panel = el('div', 'acc-panel');
    if (arr(it.detail).length) panel.append(detailList(it.detail));
    if (arr(it.tickets).length) panel.append(ticketLinks(it.tickets));
    if (buttons.length) { const row = el('div', 'row acc-actions'); row.append(...buttons); panel.append(row); }
    d.append(sum, panel); li.append(d);
    return finish();
  }

  // The room the page has (W-001): under 900 px of page area (beside the right panel, or a small window) a row with
  // buttons is drawn as the master's short row (kit .short-row): the name, one quiet line, and the buttons and the
  // switch always in view (W-051, O-25, owner 28 Nov). A phone-width window (up to 720 px) keeps its own card form.
  const ROOM_NARROW = 900, PHONE = 720;
  function roomNarrow() {
    if (typeof window === 'undefined') return false;
    const w = Number(window.innerWidth) || 0;
    if (w && w <= PHONE) return false;
    const room = window.UI && window.UI.pageRoom;
    return room && typeof room.under === 'function' ? !!room.under(ROOM_NARROW) : !!w && w < ROOM_NARROW;
  }
  // One short row: {title, link, hover, facts: [text | node], said: [text], side: [node], below: [node]}. `said` is the
  // quiet line's hover text when a fact's node holds more than its words (a link's hidden note). `side` stays at the right of
  // the name (a switch, one or two buttons); `below` is a line of whole buttons under the quiet line (never squeezed
  // beside the name, never broken inside a word).
  function shortRow(o) {
    const row = el('div', 'short-row'), grow = el('span', 'grow');
    const t = linked('short-title', o.link, keepRefs(o.title));
    t.title = String(o.hover || o.title);
    grow.append(t);
    const facts = arr(o.facts).filter(x => x != null && x !== '');
    if (facts.length) {
      const f = el('span', 'short-fact');
      facts.forEach((x, i) => { if (i) f.append(' · '); f.append(x); });
      f.title = (o.said || facts.map(x => typeof x === 'string' ? x : x.textContent)).join(' · ');
      grow.append(f);
    }
    if (arr(o.below).length) { const acts = el('div', 'row'); acts.append(...o.below); grow.append(acts); }
    row.append(grow);
    if (arr(o.side).length) { const side = el('span', 'short-side'); side.append(...o.side); row.append(side); }
    return row;
  }
  // One line per row: the title, quiet cells, and the actions that show on hover or keyboard focus.
  // O-25 (owner 28 Nov): the same row in a page area under 900 px: the name, its note and facts on one quiet line, then
  // the buttons on a line of their own (whole buttons that wrap, never a word broken letter by letter).
  function compactShort(it) {
    const acts = [];
    for (const a of arr(it.actions)) { const b = rowButton(a); if (b) acts.push(...openFirst(b)); }
    const facts = [it.subtitle, ...arr(it.meta)].map(x => String(x ?? '').trim()).filter(Boolean);
    const row = shortRow({title: it.title, link: it.link, facts, below: acts, side: arr(it.chips).slice(0, 1).map(c => toneChip(c.tone, String(c.label)))});
    row.setAttribute('role', 'listitem');
    return row;
  }
  function compactItem(it) {
    const li = el('li', 'compact-li'), row = el('div', 'compact-row');
    const t = linked('li-title compact-title', it.link, keepRefs(it.title));
    t.title = String(it.title);
    if (it.subtitle) { const main = el('div', 'li-main'); main.append(t, el('small', 'li-sub', it.subtitle)); row.append(main); }   // a note under the name (publish rows)
    else row.append(t);
    for (const m of arr(it.meta)) row.append(el('span', 'meta', m));
    for (const c of arr(it.chips).slice(0, 1)) row.append(toneChip(c.tone, String(c.label)));   // e.g. "Ends tomorrow", marked
    const box = el('div', 'compact-actions');
    for (const a of arr(it.actions)) { const b = rowButton(a); if (b) box.append(...openFirst(b)); }
    row.append(box); li.append(row);
    return li;
  }


  // ---- List and panel (split, ORCH-326): a slim list on the left, the chosen item in full on the right; on a phone the
  // list first, then the panel with a way back (kit .split-view). The chosen item has an address: #<page>?<param>=<id>.
  // Every action of an item may only name that item's own id as its target; anything else is not drawn.
  const SPLIT_ID = /^[a-z0-9][a-z0-9_.:-]{0,63}$/;
  const PARAM = /^[a-z]{1,12}$/;
  const splitParam = b => PARAM.test(String(b.param)) ? String(b.param) : 'item';
  const hashBase = () => typeof location !== 'undefined' ? String(location.hash || '').split('?')[0] : '';
  function splitChosen(param) {
    if (typeof location === 'undefined') return null;
    const q = String(location.hash || '').split('?')[1];
    const v = q ? new URLSearchParams(q).get(param) : null;
    return v && SPLIT_ID.test(v) ? v : null;
  }
  const STATE_DOT = {good: 'dot-ok', bad: 'dot-err', 'needs-you': 'dot-err', warn: 'dot-warn', neutral: 'dot-off'};
  const stateDot = t => { const d = el('span', STATE_DOT[tone(t)]); d.setAttribute('aria-hidden', 'true'); return d; };
  const STATE_PILL = {good: 'pill done', bad: 'pill failed', 'needs-you': 'pill failed', warn: 'pill needs', neutral: 'pill'};
  const statePill = c => { const p = el('span', STATE_PILL[tone(c.tone)]); p.append(stateDot(c.tone), String(c.label)); return p; };
  // One button of an item: its own add-on verb (target = this item) or a link. `cls` is the kit look.
  function splitButton(x, it, cls) {
    if (!x || typeof x.label !== 'string') return null;
    const a = x.action, args = a && a.args || {};
    if (a) {
      if (!(a.op === 'addon.act' && VERB.test(String(args.verb)) && args.target === it.id)) return null;
      const b = el('button', cls, x.label); b.type = 'button';
      b.dataset.addonAct = 'true'; b.dataset.verb = String(args.verb); b.dataset.target = it.id; b.dataset.label = x.label;
      b.setAttribute('aria-label', x.label + ' ' + it.title);
      const c = x.confirm;   // ask once before it is sent (a job marked important): the shared dialog, no typed word
      if (c && typeof c.title === 'string' && arr(c.lines).length) {
        b.dataset.confirm = c.title; b.dataset.confirmLines = arr(c.lines).join('\n'); b.dataset.keep = c.keep || 'Keep it';
      }
      return b;
    }
    if (shownLink(x.link)) { const l = linked(cls, x.link, [x.label]); l.className = cls; return l; }
    return null;
  }
  function splitRow(it, cur, param) {
    const row = el('div', 'list-row' + (cur ? ' cur' : '')); row.dataset.splitRow = it.id;
    const a = el('a', 'grow plain-link'); a.href = hashBase() + '?' + param + '=' + encodeURIComponent(it.id);
    a.dataset.splitPick = it.id; if (cur) a.setAttribute('aria-current', 'true');
    const name = el('span'); name.append(...keepRefs(it.title)); a.append(name, el('span', 'subline', it.state.label));
    row.append(stateDot(it.state.tone), a);
    if (!it.question) { const b = splitButton(it.action, it, 'btn outline sm'); if (b) row.append(b); }
    return row;
  }
  function splitFacts(facts, it) {
    const dl = el('dl', 'split-facts');
    for (const f of arr(facts)) {
      const d = el('div'), dd = el('dd');
      if (f.switch && f.switch.action) {
        const a = f.switch.action, args = a.args || {};
        if (a.op === 'addon.act' && VERB.test(String(args.verb)) && args.target === it.id) {
          const label = el('label', 'row'), sw = el('button', 'switch'); sw.type = 'button';
          sw.setAttribute('role', 'switch'); sw.setAttribute('aria-checked', f.switch.on ? 'true' : 'false'); sw.setAttribute('aria-label', String(f.switch.label));
          sw.dataset.addonAct = 'true'; sw.dataset.verb = String(args.verb); sw.dataset.target = it.id; sw.dataset.label = String(f.switch.label);
          label.append(sw, el('span', '', f.value || '')); dd.append(label);
        } else dd.append(String(f.value || ''));
      } else {
        if (f.tone) dd.append(stateDot(f.tone), ' ');
        dd.append(f.link && shownLink(f.link) ? linked('', f.link, [String(f.value || f.link)]) : String(f.value || ''));
      }
      d.append(el('dt', '', f.label), dd); dl.append(d);
    }
    return dl;
  }
  function splitLog(log, it) {
    const box = el('div', 'log-lines'); box.dataset.log = it.id; box.tabIndex = -1;
    box.setAttribute('role', 'group'); box.setAttribute('aria-label', (log.title || 'Last log lines') + ' of ' + it.title);
    box.append(el('div', 'log-lines-h', log.title || 'Last log lines'));
    if (arr(log.lines).length) {
      const ol = el('ol'); arr(log.lines).forEach(l => ol.append(el('li', '', l))); box.append(ol);
      if (arr(log.lines).length > 6) { box.classList.add(openLogs.has(it.id) ? 'log-full' : 'log-short'); box.dataset.long = '1'; } // Open log shows every line
      else if (openLogs.has(it.id)) box.classList.add('log-full');
    }
    else box.append(el('p', 'meta', log.empty || 'Nothing written yet.'));
    return box;
  }
  function splitPanel(it, shown, label) {
    const p = it.panel || {}, s = el('section', 'split-panel stack-lg'); s.dataset.splitPanel = it.id; s.tabIndex = -1;
    s.setAttribute('aria-label', String(it.title)); if (!shown) s.hidden = true;
    const back = el('div', 'phone-only'), bb = el('button', 'btn ghost sm', '← All ' + String(label || 'items').toLowerCase()); bb.type = 'button'; bb.dataset.splitPick = '';
    back.append(bb); s.append(back);
    const head = el('div'), top = el('div', 'row'); top.append(el('h2', 't-sect grow', it.title), statePill(it.state)); head.append(top);
    if (p.text) head.append(el('p', 'muted', p.text));
    s.append(head);
    const row = el('div', 'row');
    if (it.question) row.append(el('span', 'muted', 'The question above is about this one.'));
    else arr(p.buttons).forEach((x, i) => { const b = splitButton(x, it, 'btn sm ' + (x.primary ? 'primary' : 'outline')); if (b) row.append(b); });
    if (p.log) { const w = openLogs.has(it.id) ? 'Close log' : 'Open log', o = el('button', 'btn ghost sm', w); o.type = 'button'; o.dataset.splitLog = it.id; o.setAttribute('aria-label', w + ' of ' + it.title); row.append(o); }
    if (row.childNodes.length) s.append(row);
    if (arr(p.facts).length) s.append(splitFacts(p.facts, it));
    if (p.note) s.append(el('p', 'muted', p.note));
    if (arr(p.meters).length) s.append(levels(p.meters, p.look));
    if (p.log) s.append(splitLog(p.log, it));
    const dg = p.danger, da = dg && dg.action, dargs = da && da.args || {};
    if (dg && da && da.op === 'addon.act' && VERB.test(String(dargs.verb)) && dargs.target === it.id && dg.confirm && arr(dg.confirm.lines).length) {
      const foot = el('div', 'row between quiet-note'), b = el('button', 'btn danger sm', dg.label); b.type = 'button';
      b.dataset.addonAct = 'true'; b.dataset.verb = String(dargs.verb); b.dataset.target = it.id; b.dataset.label = dg.label;
      b.dataset.confirm = String(dg.confirm.title); b.dataset.confirmLines = arr(dg.confirm.lines).join('\n'); b.dataset.keep = dg.confirm.keep || 'Keep it';
      b.setAttribute('aria-label', dg.label + ' ' + it.title);
      foot.append(el('span', 'meta', dg.note || ''), b); s.append(foot);
    }
    return s;
  }
  function splitQuestion(it) {
    const q = it.question, box = el('div', 'banner attn'), g = el('div', 'grow stack');
    g.setAttribute('role', 'group'); g.setAttribute('aria-label', 'Question about ' + it.title);
    const words = el('div'); words.append(el('strong', '', q.title)); if (q.text) words.append(el('p', 'muted', q.text));
    const row = el('div', 'row');
    arr(q.buttons).forEach((x, i) => { const b = splitButton(x, it, 'btn sm ' + (i === 0 ? 'primary' : x.link ? 'ghost' : 'outline')); if (b) row.append(b); });
    g.append(words, row); box.append(g);
    return box;
  }
  function drawSplit(b) {
    const s = el('section', 'blk blk-above blk-split'), param = splitParam(b);
    s.dataset.splitParam = param;
    const groups = arr(b.groups).map(g => ({...g, items: arr(g.items).filter(it => it && SPLIT_ID.test(String(it.id)) && it.state && typeof it.title === 'string')})).filter(g => g.items.length);
    const all = groups.flatMap(g => g.items);
    if (!all.length) {   // the empty state is its own card (D4): never a second one around it
      if (b.empty) s.append(emptyState(b.empty));
      else { const c = el('div', 'card'); c.append(el('p', 'blk-none', 'Nothing here.')); s.append(c); }
      return s;
    }
    const asked = all.filter(it => it.question && arr(it.question.buttons).length);
    asked.forEach(it => s.append(splitQuestion(it)));
    const want = splitChosen(param), picked = all.some(it => it.id === want) ? want : null, shown = picked || all[0].id;
    const grid = el('div', 'split-view'); if (picked) grid.dataset.picked = 'true';
    const nav = el('nav', 'split-list focus-list'); nav.setAttribute('aria-label', String(b.title || 'List'));
    for (const g of groups) {
      const h = el('div', 'card-h'); h.append(el('h2', '', g.title), el('span', 'grow'));
      if (g.meta) { const m = el('span', 'meta', g.meta); m.setAttribute('role', 'status'); h.append(m); }
      nav.append(h);
      g.items.forEach(it => nav.append(splitRow(it, it.id === shown, param)));
    }
    grid.append(nav, ...all.map(it => splitPanel(it, it.id === shown, b.title)));
    s.append(grid);
    return s;
  }
  // The page calls this on a click on [data-split-pick]: show that item (or the list again on a phone, id ''), keep the
  // address, move the focus. No re-render, no request.
  function splitPick(section, id) {
    if (!section) return;
    const param = section.dataset.splitParam || 'item', grid = section.querySelector('.split-view');
    const panels = [...section.querySelectorAll('[data-split-panel]')];
    const target = id ? panels.find(p => p.dataset.splitPanel === id) : null;
    if (id && !target) return;
    const base = String(location.hash || '').split('?')[0];
    history.replaceState(null, '', base + (id ? '?' + param + '=' + encodeURIComponent(id) : ''));
    if (target) { panels.forEach(p => { p.hidden = p !== target; }); grid.dataset.picked = 'true'; }
    else delete grid.dataset.picked;
    const on = target ? id : (panels.find(p => !p.hidden) || {}).dataset?.splitPanel;
    section.querySelectorAll('[data-split-row]').forEach(r => {
      const cur = r.dataset.splitRow === on; r.classList.toggle('cur', cur);
      const a = r.querySelector('[data-split-pick]'); if (a) { if (cur) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current'); }
    });
    if (target) target.focus({preventScroll: !matchMedia('(max-width:720px)').matches});
    else section.querySelector('[data-split-row].cur [data-split-pick]')?.focus();
  }
  function splitLogShow(section, id) {
    const l = section && [...section.querySelectorAll('[data-log]')].find(n => n.dataset.log === id);
    if (!l) return;
    const open = !l.classList.contains('log-full');
    if (open) openLogs.add(id); else openLogs.delete(id);
    l.classList.toggle('log-full', open); l.classList.toggle('log-short', !open && l.dataset.long === '1');
    for (const b of section.querySelectorAll('[data-split-log]')) if (b.dataset.splitLog === id) { b.textContent = open ? 'Close log' : 'Open log'; b.setAttribute('aria-label', (open ? 'Close log of ' : 'Open log of ') + (b.getAttribute('aria-label') || '').replace(/^(Open|Close) log of /, '')); }
    l.scrollIntoView({block: 'nearest'}); l.focus({preventScroll: true});
  }

  // Compact week (calendar `compact`, ORCH-537): the frequent repeats as one line of small pills, then one row per day
  // with its starts side by side on single lines; a run of empty days folds into one quiet row ("Thu 5 – Tue 10").
  function compactWeek(s, box, days, bands, banded, today) {
    box.classList.add('week-compact');
    if (bands.length) {
      const row = el('div', 'week-pills');
      for (const x of bands) {
        const a = linked('run pill t-' + tone(x.tone), x.link, [el('time', 'every', x.every), el('span', '', x.title)]);
        a.title = x.full || x.title; row.append(a);
      }
      box.append(row);
    }
    const label = d => d.toLocaleDateString('en-GB', {weekday: 'short'}) + ' ' + d.getDate();
    const ol = el('ol', 'week-rows');
    // repeats on the pill line run all week: with only those, the week is not "Nothing planned"
    const anyItem = days.some(d => arr(d.items).some(it => !banded(it)));
    for (let i = 0; i < days.length;) {
      if (bands.length && !anyItem) break;
      const d = parseDate(days[i].date), items = arr(days[i].items).filter(it => !banded(it));
      const isToday = d.toDateString() === today;
      if (!items.length) {
        let j = i; while (j + 1 < days.length && !arr(days[j + 1].items).filter(it => !banded(it)).length) j++;
        const li = el('li', 'week-row none' + (isToday ? ' today' : ''));
        li.append(el('span', 'week-day', j > i ? label(d) + ' \u2013 ' + label(parseDate(days[j].date)) : label(d)), el('span', 'week-none', bands.length ? 'Only the repeats above' : 'Nothing planned'));
        ol.append(li); i = j + 1; continue;
      }
      const li = el('li', 'week-row' + (isToday ? ' today' : '')), runs = el('div', 'week-runs');
      li.append(el('span', 'week-day', isToday ? 'Today' : label(d)));
      for (const it of items) {
        const a = linked('run line t-' + tone(it.tone), it.link, [el('time', '', it.time || ''), el('span', '', it.title)]);
        a.title = it.full || it.title; runs.append(a);
      }
      li.append(runs); ol.append(li); i++;
    }
    if (anyItem || !bands.length) box.append(ol);
    s.append(box);
    return s;
  }

  // ---- Conversations (RP5): one thread per workspace. The workspaces are the master's list-and-panel (.split-view, the
  // same choosing and phone-width back as the split block); a message is the master's .thread-line, a handed-over task a
  // small .banner card, a file a .file-chip. What a message says about itself (Sent, Passed on to <ticket>, Delivered,
  // No answer for N days, Not sent yet, Waiting for <Name>) is the add-on's answer, drawn as it is. Only the checked workspace id goes into a data attribute.
  const WS_ID = /^ws_[a-z0-9]{10}$/;
  const convDrafts = new Map();   // what was typed in a thread's box, kept over repaints (workspace id -> text)
  const initial = name => (String(name || '?').trim()[0] || '?').toUpperCase();
  function convMessage(m, who, prev) {
    const mine = m.who === 'you', same = prev && prev.who === m.who;
    const line = el('article', 'thread-line' + (same ? ' cont' : '')); line.dataset.message = String(m.id);
    const av = el('span', 'avatar', initial(mine ? 'You' : who)); av.setAttribute('aria-hidden', 'true');
    const body = el('div', 'thread-line-body');
    if (!same) { const head = el('div', 'thread-line-head', mine ? 'You' : who); head.append(el('span', 'meta', m.at)); body.append(head); }
    if (m.text) body.append(el('div', 'thread-line-text', m.text));
    if (m.file) body.append(el('span', 'file-chip', m.file.name + (m.file.size ? ' · ' + m.file.size : '')));
    if (m.task) {
      const card = el('div', 'banner'), grow = el('div', 'grow'), stack = el('div', 'stack-sm');
      stack.append(el('span', 'eyebrow', mine ? 'Task you handed over' + (m.task.from ? ' · from ticket ' + m.task.from : '') : 'Task from ' + who),
        el('strong', '', m.task.title));
      if (m.task.note) stack.append(el('p', '', m.task.note));
      grow.append(stack); card.append(grow);
      if (m.state && m.state.tone !== 'good') card.append(el('span', 'badge needs', m.state.label));
      body.append(card);
    }
    if (m.note) body.append(el('span', 'handoff', m.note));
    if (m.state && !(m.task && m.state.tone !== 'good')) {
      const ok = m.state.tone === 'good';
      body.append(el('span', 'handoff' + (ok ? ' answered' : ''), (ok ? '✓ ' : '') + m.state.label + (m.state.label === 'Not sent yet' ? '. Goes out by itself when the connection is back.' : '')));
    }
    line.append(av, body);
    return line;
  }
  function convPanel(c, shown, label) {
    const s = el('section', 'split-panel stack-lg'); s.dataset.splitPanel = c.id; s.tabIndex = -1;
    s.setAttribute('aria-label', c.name); if (!shown) s.hidden = true;
    const back = el('div', 'phone-only'), bb = el('button', 'btn ghost sm', '← All ' + label.toLowerCase()); bb.type = 'button'; bb.dataset.splitPick = '';
    back.append(bb); s.append(back);
    const head = el('div', 'row between'), t = el('h2', 't-sect', c.name); head.append(t);
    if (c.about) head.append(el('span', 'meta', c.about));
    s.append(head);
    const thread = el('div', 'stack'); thread.setAttribute('role', 'log'); thread.setAttribute('aria-label', 'Messages with ' + c.name);
    if (!arr(c.messages).length) thread.append(el('p', 'muted', 'No messages yet. Write the first one below.'));
    arr(c.messages).forEach((m, i) => thread.append(convMessage(m, c.name, arr(c.messages)[i - 1])));
    s.append(thread);
    if (c.offline) s.append(el('p', 'handoff', c.offline));
    const form = el('div', 'row conv-send'), input = el('input', 'input grow');
    input.type = 'text'; input.maxLength = 2000; input.autocomplete = 'off'; input.placeholder = 'Write to ' + c.name + '…';
    input.setAttribute('aria-label', 'Message to ' + c.name); input.dataset.convInput = c.id; input.value = convDrafts.get(c.id) || ''; input.addEventListener('input', () => convDraft(c.id, input.value));
    const send = el('button', 'btn primary', 'Send'); send.type = 'button'; send.dataset.convSend = c.id; send.dataset.who = c.name;
    form.append(input, send); s.append(form);
    return s;
  }
  // Workspace contact cards (ORCH-4229, owner picked draft B on ORCH-4219): this workspace's own card, the tag filter,
  // one card per workspace (its icon and colour, description, tags, You may / They may) and the phones below. Every
  // word for a right is said here; the add-on gives only checked values. Text goes in with textContent only.
  const WSC_ST = {yes: ['Allowed', 'check'], always: ['Always allowed', 'pinned'], ask: ['Asked each time', 'bell'], no: ['Not allowed', 'lock']};
  const WSC_RIGHTS = [['tasks', 'Give tasks', 'ticket'], ['work', 'Start work', 'play']];
  const wscTag = new Map();   // the chosen tag per block title, kept over repaints
  function wscBadge(w, size, cls) {
    const L = window.OrchLook, look = {icon: w.icon || null, color: w.color || null};
    const b = L ? L.badge(look, w.name, size) : el('span', 'wsb s' + size, String(w.name || '?').slice(0, 1).toUpperCase());
    if (cls) b.className += ' ' + cls;
    b.setAttribute('aria-hidden', 'true');   // the name is said beside it
    if (L) { b.removeAttribute('role'); b.removeAttribute('aria-label'); }
    return b;
  }
  const wscColor = w => window.OrchLook ? window.OrchLook.resolve({icon: w.icon || null, color: w.color || null}, w.name).color : null;
  function wscState(k, long) {
    const [word, ic] = WSC_ST[k] || WSC_ST.no, s = el('span', 'wsc-st');
    s.dataset.st = WSC_ST[k] ? k : 'no';
    s.append(icon(ic), long && k === 'no' ? word + ' (your admin decides)' : word);
    return s;
  }
  // ORCH-4462: on "<name> may" the person gives or takes back the Always for one right. The server takes these two
  // only with the signed-in person's grant; the block's ids are checked here and again there.
  const WSC_ACTION = {tasks: 'make_ticket', work: 'start_ticket'};
  async function wscAlways(btn, w, k, ids) {
    btn.disabled = true;
    let ok = true, why = '';
    try {
      const calls = ids.length ? ids.map(g => ['contact.take_back', {grant: g}]) : [['contact.give_always', {peer: w.id, action: WSC_ACTION[k]}]];
      for (const [op, args] of calls) {
        const r = await window.orchAct(op, args);
        if (r?.ok) continue;
        ok = false;
        try { why = String(JSON.parse(r?.text || '{}').error || ''); } catch { why = ''; }  // the server's own reason
      }
    } catch { ok = false; }
    if (!ok) { btn.disabled = false; window.orch.toast(why && why.length <= 160 ? why : 'Could not change it. Try again.', 'error'); return; }
    window.orch.toast(ids.length ? w.name + ' asks you again.' : w.name + ' no longer asks you for this.', 'ok');
  }
  function wscAlwaysButton(w, k, label) {
    if (typeof window.ORCH_SNAPSHOT !== 'undefined') return null;   // a read-only copy changes nothing
    const ids = arr((w.always || {})[k]).filter(g => /^g_[a-z0-9]{16}$/.test(String(g)));
    const state = (w.they || {})[k];
    if (!ids.length && state !== 'ask' && state !== 'yes') return null;
    const btn = el('button', 'btn outline sm', ids.length ? 'Take back' : 'Always allow'); btn.type = 'button';
    btn.setAttribute('aria-label', (ids.length ? 'Take back: ' : 'Always allow: ') + label + ' by ' + w.name);
    on(btn, 'click', () => wscAlways(btn, w, k, ids));
    return btn;
  }
  function wscRights(title, set, w) {
    const box = el('div', 'wsc-rights'), ul = el('ul');
    box.append(el('h4', 'eyebrow', title));
    for (const [k, label, ic] of WSC_RIGHTS) {
      const li = el('li', 'wsc-right'), l = el('span', 'wsc-right-l');
      l.append(icon(ic), label); li.append(l, wscState((set || {})[k]));
      const act = w && wscAlwaysButton(w, k, label);
      if (act) li.append(act);
      ul.append(li);
    }
    box.append(ul);
    if (WSC_RIGHTS.every(([k]) => (set || {})[k] === 'no')) box.append(el('p', 'meta wsc-admin', 'Your admin decides.'));
    return box;
  }
  function wscOnline(on, seen, kind) {
    const p = el('p', 'meta wsc-seen'), dot = el('span', 'dot ' + (on ? 'ok' : 'idle')); dot.setAttribute('aria-hidden', 'true');
    const st = on ? 'online' : seen ? 'last seen ' + seen : 'offline';
    p.append(dot, kind ? kind + ' · ' + st : st[0].toUpperCase() + st.slice(1));
    return p;
  }
  const WSC_MSG = {both: 'Messages and files: both ways', out: 'Messages and files: only from here', in: 'Messages and files: only to here', none: 'No messages or files yet'};
  const WSC_WAY = {both: 'both ways', out: 'only from here', in: 'only to here'};
  // ORCH-5368: `files` is sent only when files go another way than messages
  function wscMsg(w) {
    const m = WSC_WAY[w.messages] ? w.messages : 'none', f = w.files === undefined ? m : WSC_WAY[w.files] ? w.files : 'none';
    if (m === f) return WSC_MSG[m];
    if (f === 'none') return 'Messages: ' + WSC_WAY[m] + ' · No files';
    if (m === 'none') return 'Files: ' + WSC_WAY[f] + ' · No messages';
    return 'Messages: ' + WSC_WAY[m] + ' · Files: ' + WSC_WAY[f];
  }
  function drawWorkspaces(b) {
    const s = el('section', 'blk blk-wsc panel-stack'), items = arr(b.items), phones = arr(b.phones), key = String(b.title || 'workspaces');
    if (b.own && b.own.name) {
      const me = el('div', 'card pad wsc-me'), t = el('div', 'wsc-me-text');
      const c = wscColor(b.own); if (c) me.dataset.c = c;
      t.append(el('p', 'eyebrow', 'This workspace · what the others see'), el('h3', '', b.own.name));
      if (b.own.description) t.append(el('p', 'muted', b.own.description));
      me.append(wscBadge(b.own, 46), t);
      if (arr(b.own.tags).length) { const tg = el('div', 'wsc-tags'); tg.append(...b.own.tags.map(x => el('span', 'chip', x))); me.append(tg); }
      s.append(me);
    }
    const head = el('div', 'wsc-head'), h = el('h2', '', b.title || 'Workspaces you can talk to'), count = el('span', 'meta');
    h.append(count); head.append(h); s.append(head);
    if (!items.length) {
      const card = el('div', 'card'); card.append(emptyState(b.empty || {title: 'No other workspaces yet'})); s.append(card);
    } else {
      const tags = [...new Set(items.flatMap(w => arr(w.tags)))];
      const seg = el('div', 'segmented'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', 'Show workspaces by tag');
      if (tags.length) head.append(seg);
      const legendRow = el('div', 'wsc-legend-row'), legend = el('ul', 'wsc-legend'); legend.setAttribute('aria-label', 'What the words mean');
      for (const k of Object.keys(WSC_ST)) { const li = el('li'); li.append(wscState(k, true)); legend.append(li); }
      legendRow.append(legend, el('span', 'meta', 'Your admin decides what each may do.'));
      const filtered = el('p', 'meta wsc-filtered'), ftext = el('span'), all = el('button', 'wsc-more', 'Show all'); all.type = 'button';
      filtered.append(ftext, ' ', all);
      const grid = el('div', 'wsc-grid'), none = el('p', 'muted', 'No workspace has this tag.');
      const cards = items.map(w => {
        const card = el('article', 'card wsc-card'); card.setAttribute('aria-label', w.name); card.dataset.tags = arr(w.tags).join(' ');
        const c = wscColor(w); if (c) card.dataset.c = c;
        const hd = el('header', 'wsc-card-h'), nm = el('div', 'grow');
        nm.append(el('h3', '', w.name));
        if (!b.unreachable) nm.append(wscOnline(w.online, w.seen));
        hd.append(wscBadge(w, 46, 'wsc-tile'), nm);
        const body = el('div', 'wsc-card-b');
        body.append(el('p', w.description ? 'wsc-desc' : 'wsc-desc muted', w.description || 'No description yet. The admin sets it.'));
        const tg = el('div', 'wsc-tags');
        if (arr(w.tags).length) for (const x of w.tags) { const t = el('button', 'chip wsc-tag', x); t.type = 'button'; t.dataset.tag = x; t.setAttribute('aria-label', 'Show workspaces with the tag ' + x); tg.append(t); }
        else tg.append(el('span', 'badge dashed', 'No tags yet'));
        const all2 = w.messages === 'both' && (w.files === undefined || w.files === 'both');
        const both = el('p', 'wsc-both' + (all2 ? '' : ' is-not'));
        if (!(w.messages === 'none' && w.files && w.files !== 'none')) both.append(icon('send'));
        if (w.files !== 'none') both.append(icon('file'));
        both.append(el('span', '', wscMsg(w)));
        const two = el('div', 'wsc-rights2'); two.append(wscRights('You may', w.you), wscRights(w.name + ' may', w.they, w));
        body.append(tg, both, two);
        if (w.last) { const p = el('p', 'meta wsc-last'); p.append(shownLink2(w.link) ? linked('', w.link, ['Last message ' + w.last]) : 'Last message ' + w.last); body.append(p); }
        const foot = el('footer', 'wsc-card-f');
        if (shownLink2(w.link)) foot.append(linked('btn outline sm', w.link, ['Open in Chat']));
        card.append(hd, body);
        if (foot.childNodes.length) card.append(foot);
        return card;
      });
      grid.append(...cards);
      const show = tag => {
        if (tag && !tags.includes(tag)) tag = '';
        wscTag.set(key, tag);
        let n = 0;
        cards.forEach(cd => { const on = !tag || cd.dataset.tags.split(' ').includes(tag); cd.hidden = !on; if (on) n++; });
        seg.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', String(x.dataset.filter === tag)));
        count.textContent = tag ? n + ' of ' + items.length : String(items.length);
        none.hidden = n > 0; filtered.hidden = !tag;
        ftext.textContent = tag ? 'Showing ' + n + ' of ' + items.length + ': the ones with the tag ' + tag + '.' : '';
      };
      for (const t of ['', ...tags]) {
        const x = el('button', 'btn', t || 'All'); x.type = 'button'; x.dataset.filter = t;
        x.append(el('span', 'seg-count', String(t ? items.filter(w => arr(w.tags).includes(t)).length : items.length)));
        on(x, 'click', () => show(t)); seg.append(x);
      }
      on(all, 'click', () => show(''));
      on(grid, 'click', e => { const t = e.target.closest('[data-tag]'); if (t) show(t.dataset.tag); });
      s.append(legendRow, filtered, grid, none);
      show(wscTag.get(key) || '');
    }
    if (phones.length) {
      const ph = el('div', 'wsc-head'), h2 = el('h2', '', 'Your phones');
      h2.append(el('span', 'meta', String(phones.length)));
      ph.append(h2, el('span', 'meta', 'A phone of yours may send messages and files, give tasks and start work.'));
      const pg = el('div', 'wsc-phones');
      for (const p of phones) {
        const card = el('article', 'card pad wsc-phone'); card.setAttribute('aria-label', p.name);
        const badge = el('span', 'wsb s46'); badge.setAttribute('aria-hidden', 'true'); badge.append(icon(p.kind === 'browser' ? 'monitor' : 'phone'));
        const g = el('div', 'grow'); g.append(el('h3', '', p.name));
        if (!b.unreachable) g.append(wscOnline(p.online, p.seen, p.kind === 'browser' ? 'A browser' : 'Phone'));
        if (Number.isInteger(p.days_left)) g.append(el('p', 'meta', p.days_left === 1 ? 'Ends in 1 day unless used' : 'Ends in ' + p.days_left + ' days unless used'));
        card.append(badge, g, linked('btn outline sm', 'app:chat', [icon('chat'), 'Open in Chat']));
        pg.append(card);
      }
      s.append(ph, pg);
    }
    return s;
  }
  function drawConversations(b) {
    const items = arr(b.items).filter(c => c && WS_ID.test(String(c.id)) && typeof c.name === 'string' && c.name);
    const s = el('section', 'blk blk-above blk-split'), param = 'chat';
    s.dataset.splitParam = param;
    if (!items.length) return s;
    const label = String(b.title || 'Workspaces'), want = splitChosen(param);
    const picked = items.some(c => c.id === want) ? want : null, shown = picked || items[0].id;
    const grid = el('div', 'split-view'); if (picked) grid.dataset.picked = 'true';
    const nav = el('nav', 'split-list focus-list'); nav.setAttribute('aria-label', label);
    const h = el('div', 'card-h'); h.append(el('h2', '', label)); nav.append(h);
    for (const c of items) {
      const row = el('div', 'list-row' + (c.id === shown ? ' cur' : '')); row.dataset.splitRow = c.id;
      const a = el('a', 'grow plain-link'); a.href = hashBase() + '?' + param + '=' + encodeURIComponent(c.id);
      a.dataset.splitPick = c.id; if (c.id === shown) a.setAttribute('aria-current', 'true');
      a.append(el('span', '', c.name)); if (c.last) a.append(el('span', 'subline', c.last));
      row.append(a); if (c.badge) row.append(chip(c.badge));
      nav.append(row);
    }
    grid.append(nav, ...items.map(c => convPanel(c, c.id === shown, label)));
    s.append(grid);
    return s;
  }
  function convDraft(id, text) { if (WS_ID.test(String(id))) convDrafts.set(String(id), String(text).slice(0, 2000)); }
  function convSent(id) { convDrafts.delete(String(id)); }

  // ---- The building kit (ORCH-4744, the owner picked draft D): one sentence on top, levels as bars or dials, a board
  // of things as rows, tiles, bars or dials, and the add-on's own piece in a closed frame (pages/addon-own.js).
  // A level always says itself in words; only warn and bad change its colour.
  const LEVEL = {warn: ' is-near', 'needs-you': ' is-near', bad: ' is-full'};
  function level(m, look) {
    const max = Number(m.max) > 0 ? Number(m.max) : 100, share = Math.max(0, Math.min(100, Number(m.value) / max * 100)) || 0;
    const words = m.text || (max === 100 ? m.value + '%' : m.value + ' of ' + max), d = el('div', look === 'dials' ? 'vb-dial' : 'vb-bar');
    const near = LEVEL[tone(m.tone)] || '';
    const mark = look === 'dials' ? el('div', 'vb-ring' + near) : el('div', 'progress' + near), inner = el('span', '', look === 'dials' ? Math.round(share) + '%' : '');
    mark.setAttribute('role', 'img'); mark.setAttribute('aria-label', m.label + ': ' + words);
    if (look === 'dials') mark.style.setProperty('--p', share.toFixed(1)); else inner.style.setProperty('--value', share.toFixed(1) + '%');
    mark.append(inner);
    const name = el(look === 'dials' ? 'strong' : 'span', '', m.label), said = el('span', 'vb-words', words);
    d.append(...(look === 'dials' ? [mark, name, said] : [name, mark, said]));
    return d;
  }
  function levels(items, look) {
    const box = el('div', look === 'dials' ? 'vb-dials' : 'vb-bars');
    box.append(...arr(items).map(m => level(m, look)));
    return box;
  }
  const STATE_KIT = {good: 'ok', warn: 'warn', 'needs-you': 'warn', bad: 'bad', neutral: 'idle'};
  const vbState = c => { const s = el('span', 'vb-st'), d = el('span', 'dot ' + STATE_KIT[tone(c.tone)]); d.setAttribute('aria-hidden', 'true'); s.append(d, el('span', '', c.label)); return s; };
  const boardButtons = it => arr(it.actions).map(x => splitButton(x, it, 'btn outline sm')).filter(Boolean);
  function boardItem(it, look) {
    const tile = look === 'tiles', row = el(tile ? 'article' : 'li', tile ? 'card vb-tile' : look === 'rows' ? 'vb-row' : 'vb-thing');
    row.dataset.tone = tone(it.state.tone);
    const ic = iconNode(it.icon, 'vb-ic'), name = el('div', 'vb-name');
    name.append(el('h3', '', it.title)); if (it.subtitle) name.append(el('span', 'subline', it.subtitle));
    const acts = boardButtons(it), foot = el('div', 'vb-acts'); foot.append(...acts);
    const text = it.text ? el('p', 'vb-text', it.text) : null, note = it.note ? el('span', 'meta', it.note) : null;
    const many = arr(it.meters).length ? levels(it.meters, look === 'dials' ? 'dials' : 'bars') : null;
    if (many && it.old) many.classList.add('is-old');
    if (tile) {
      const top = el('header', 'vb-tile-top'), body = el('div', 'vb-tile-body');
      top.append(vbState(it.state)); if (ic) top.append(ic);
      body.append(name); if (text) body.append(text);
      row.append(top, body);
      if (note || acts.length) { const f = el('footer', 'vb-tile-foot'); if (note) f.append(note); f.append(...acts); row.append(f); }
      return row;
    }
    const head = look === 'rows' ? row : el('div', 'vb-head');
    head.append(ic || el('span', 'vb-ic is-none'), name, vbState(it.state));
    if (look === 'rows') { if (text || note) { const w = el('div', 'vb-say'); if (text) w.append(text); if (note) w.append(note); row.append(w); } if (acts.length) row.append(foot); return row; }
    row.append(head); if (text) row.append(text); if (many) row.append(many); if (note) row.append(note); if (acts.length) row.append(foot);
    return row;
  }
  function drawBoard(b) {
    const look = ['tiles', 'bars', 'dials'].includes(b.look) ? b.look : 'rows', tiles = look === 'tiles';
    const s = el('section', 'blk vb-board' + (tiles ? ' blk-above' : '')), head = blkHead(b), all = arr(b.items).filter(it => it && it.state && typeof it.title === 'string');
    if (head) s.append(head);
    if (!all.length) { const none = b.empty ? emptyState(b.empty) : el('p', 'blk-none', 'Nothing here yet.'), c = tiles ? el('div', 'card') : null; if (c) c.append(none); s.append(c || none); return s; }
    const box = el(tiles ? 'div' : 'ul', tiles ? 'vb-tiles' : 'vb-list');
    box.append(...all.map(it => boardItem(it, look))); s.append(box);
    if (b.more > 0) s.append(el('p', 'blk-more', `+${b.more} more`));
    return s;
  }
  function drawMeter(b) {
    const s = el('section', 'blk'), head = blkHead(b), box = el('div', 'vb-pad');
    if (head) s.append(head);
    if (!arr(b.items).length) { s.append(b.empty ? emptyState(b.empty) : el('p', 'blk-none', 'Nothing here yet.')); return s; }
    box.append(levels(b.items, b.look)); s.append(box);
    if (b.more > 0) s.append(el('p', 'blk-more', `+${b.more} more`));
    return s;
  }
  // Every button of a view as {verb, target, label, title, confirm, safe}: the only things an own page can press.
  function viewButtons(blocks) {
    const out = [], take = (x, it) => {
      const a = x && x.action, args = a && a.args || {};
      if (a && a.op === 'addon.act' && VERB.test(String(args.verb)) && it.id != null && args.target === it.id) out.push({verb: args.verb, target: it.id, label: String(x.label), title: String(it.title), confirm: x.confirm || null, safe: x.safe === true});
    };
    for (const b of arr(blocks)) {
      if (b.type === 'board') arr(b.items).forEach(it => arr(it.actions).forEach(x => take(x, it)));
      if (b.type === 'split') arr(b.groups).flatMap(g => arr(g.items)).forEach(it => [it.action, ...arr(it.question && it.question.buttons), ...arr(it.panel && it.panel.buttons)].forEach(x => take(x, it)));
    }
    return out;
  }
  // What the normal blocks call wrong, in words, worst first: orch writes it above an own page, which cannot hide it.
  function viewWrong(blocks) {
    const rank = {bad: 0, 'needs-you': 1, warn: 1}, seen = new Map();
    let any = false;
    const put = (t, words) => { any = true; if (rank[tone(t)] != null && !seen.has(words)) seen.set(words, tone(t)); };
    for (const b of arr(blocks)) {
      if (b.type === 'board') arr(b.items).forEach(it => { put(it.state.tone, it.title + ': ' + it.state.label); if (rank[tone(it.state.tone)] == null) arr(it.meters).forEach(m => { if (m.tone) put(m.tone, it.title + ': ' + m.label + ' ' + (m.text || m.value)); }); });
      if (b.type === 'split') arr(b.groups).flatMap(g => arr(g.items)).forEach(it => put(it.state.tone, it.title + ': ' + it.state.label));
      if (b.type === 'stat' && b.tone) put(b.tone, b.label + ': ' + b.value);
      if (b.type === 'meter') arr(b.items).forEach(m => { if (m.tone) put(m.tone, m.label + ': ' + (m.text || m.value)); });
      if (b.type === 'chips') arr(b.items).forEach(c => put(c.tone, c.label));
      if (b.type === 'list') arr(b.items).forEach(it => { if (it.tone) put(it.tone, it.title); arr(it.chips).forEach(c => put(c.tone, it.title + ': ' + c.label)); });
    }
    if (!seen.size) for (const b of arr(blocks)) if (b.type === 'headline') put(b.tone, b.title);
    const words = [...seen].sort((x, y) => rank[x[1]] - rank[y[1]]);
    return {any, tone: words.length ? words[0][1] : 'good', words: words.map(w => w[0])};
  }

  const draw = {
    headline(b) {
      const d = el('div', 'vb-line');
      d.append(el('h2', '', b.title));
      if (b.text) d.append(b.tone && b.tone !== 'neutral' ? vbState({label: b.text, tone: b.tone}) : el('p', 'muted', b.text));
      return d;
    },
    meter: drawMeter,
    board: drawBoard,
    own(b) {   // drawn empty here; the page starts the frame in it (a redraw keeps a running one, by its key)
      const s = el('section', 'blk'), head = blkHead(b), box = el('div', 'vb-own');
      if (head) s.append(head);
      box.dataset.ownFile = String(b.file); box.dataset.key = 'own-' + b.file;
      box.setAttribute('role', 'group'); box.setAttribute('aria-label', String(b.title || 'Own piece'));
      s.append(box);
      return s;
    },
    stat(b) {
      const d = el('div', 'stat t-' + tone(b.tone));
      const v = el('span', 'stat-value' + (String(b.value).length > 12 ? ' is-long' : ''), b.value);
      d.append(v, el('span', 'stat-label', b.label));
      if (b.text) d.append(el('span', 'stat-text', b.text));
      return d;
    },
    list(b) {
      const bare = !arr(b.items).length && b.empty;   // the empty state is the card: the title sits above it, no box in a box
      const s = el('section', 'blk' + (b.compact ? ' blk-compact' : '') + (b.above || bare ? ' blk-above' : '')), head = blkHead(b), ul = el('ul', 'blk-list');
      if (head) s.append(head);
      if (bare) { s.append(emptyState(b.empty)); return s; }
      const host = b.above ? el('div', 'blk-card card') : s;
      if (b.above) s.append(host);
      if (!arr(b.items).length) ul.append(el('li', 'blk-none', 'Nothing here.'));
      if (b.compact && arr(b.items).length && roomNarrow()) {
        const box = el('div', 'blk-short cal-list'); box.setAttribute('role', 'list');   // kit .cal-list: no line above the first short row
        box.append(...arr(b.items).map(compactShort)); host.append(box);
        if (b.more > 0) host.append(el('p', 'blk-more', `+${b.more} more`));
        return s;
      }
      arr(b.items).forEach((it, n) => {
        if (b.compact) { ul.append(compactItem(it)); return; }
        if (arr(it.detail).length || arr(it.tickets).length || arr(it.actions).length || it.toggle) {
          ul.append(accordionItem(it, 'acc-' + String(b.title).slice(0, 30) + '-' + (n + (b.at || 0)))); return;
        }
        const body = el('span', 'li-main'); body.append(el('span', 'li-title', it.title));
        if (it.subtitle) body.append(el('small', 'li-sub', it.subtitle));
        if (arr(it.chips).length) { const c = el('span', 'tags'); c.append(...it.chips.map(chip)); body.append(c); }
        const li = el('li'), row = linked('li-row t-' + tone(it.tone), it.link, [toneDot(it.tone), body]);
        if (row.tagName === 'A') row.append(icon('chevron', 'go'));
        li.append(row); ul.append(li);
      });
      host.append(ul);
      if (b.more > 0) host.append(el('p', 'blk-more', `+${b.more} more`));
      return s;
    },
    split: drawSplit,
    conversations: drawConversations,
    workspaces: drawWorkspaces,
    // Bars per label (e.g. per day), side by side or stacked; each column says its numbers on hover or focus.
    chart(b) {
      const s = el('section', 'blk card blk-chart'), head = blkHead(b); if (head) s.append(head);
      const labels = arr(b.labels), series = arr(b.series).slice(0, 3), n = labels.length;
      const val = (x, i) => { const v = Number(arr(x.values)[i]); return Number.isFinite(v) && v > 0 ? v : 0; };
      const tops = labels.map((_, i) => b.stacked ? series.reduce((a, x) => a + val(x, i), 0) : Math.max(0, ...series.map(x => val(x, i))));
      const top = Math.max(0, ...tops);
      if (!top && b.empty) { s.append(emptyState(b.empty)); return s; }
      const legend = el('div', 'chart-legend');
      for (const x of series) { const k = el('span', 'chart-key c-' + tone(x.tone)); k.append(el('i', 'chart-sw'), String(x.name)); legend.append(k); }
      s.append(legend);
      const max = nice(Math.max(1, top));
      const box = el('div', 'chart' + (n > 16 ? ' dense' : '')); box.setAttribute('role', 'group'); box.setAttribute('aria-label', String(b.title || 'Chart'));
      const axis = el('div', 'chart-axis'); axis.setAttribute('aria-hidden', 'true');
      axis.append(el('span', '', String(max)), el('span', '', String(max / 2)), el('span', '', '0'));
      const plot = el('div', 'chart-plot'), tip = el('div', 'chart-tip'); tip.hidden = true; tip.setAttribute('aria-hidden', 'true');
      labels.forEach((lab, i) => {
        const said = String(lab) + ': ' + series.map(x => x.name + ' ' + val(x, i)).join(', ');
        const back = n - 1 - i, step = n > 16 ? 3 : n > 9 ? 2 : 1;  // the dates count back from today; a small chart leaves out the spare ones
        const col = el('div', 'chart-col'); col.tabIndex = 0; col.setAttribute('role', 'img'); col.setAttribute('aria-label', said);
        const bars = el('div', 'chart-bars' + (b.stacked ? ' stacked' : ''));
        for (const x of (b.stacked ? [...series].reverse() : series)) {
          const bar = el('span', 'chart-bar c-' + tone(x.tone)); bar.style.height = pct(val(x, i), max); bars.append(bar);
        }
        col.append(bars, el('span', 'chart-label' + (back % step ? ' quiet' : back % (2 * step) ? ' spare' : ''), lab));
        const show = () => {
          tip.replaceChildren(el('strong', '', lab));
          for (const x of series) { const k = el('span', 'chart-key c-' + tone(x.tone)); k.append(el('i', 'chart-sw'), x.name + ': ' + val(x, i)); tip.append(k); }
          tip.hidden = false;
          const w = tip.offsetWidth || 0, pw = plot.clientWidth || 0, cx = (col.offsetLeft || 0) + (col.offsetWidth || 0) / 2;
          tip.style.left = Math.max(0, Math.min(pw - w, cx - w / 2)) + 'px';
        };
        on(col, 'pointerenter', show); on(col, 'focus', show);
        on(col, 'pointerleave', () => { tip.hidden = true; }); on(col, 'blur', () => { tip.hidden = true; });
        plot.append(col);
      });
      plot.append(tip); box.append(axis, plot); s.append(box);
      return s;
    },
    // Work moving left to right through a few stages (a merge queue: being checked -> in line -> merged lately).
    flow(b) {
      const s = el('section', 'blk card blk-flow'), d = el('div', 'blk-head');
      const title = el('h2', 'blk-title'); title.append(shownLink2(b.link) ? linked('flow-title', b.link, [String(b.title)]) : String(b.title));
      d.append(title); if (b.meta) d.append(el('span', 'meta', b.meta)); s.append(d);
      const row = el('div', 'flow-stages');
      for (const st of arr(b.stages).slice(0, 4)) {
        const box = el('div', 'flow-stage' + (st.active ? ' active' : '') + (st.tone && st.tone !== 'neutral' ? ' t-' + tone(st.tone) : ''));
        const h = el('div', 'flow-head'); h.append(el('span', 'meta', st.label), el('strong', 'flow-value', st.value)); box.append(h);
        if (st.text) box.append(el('span', 'flow-text', st.text));
        const go = st.button && rowButton(st.button); if (go) box.append(go);
        const items = arr(st.items);
        if (items.length) {
          const chips = el('div', 'flow-items');
          for (const it of items) {
            const parts = [];
            if (Number.isInteger(it.place) && it.place > 0) parts.push(el('span', 'flow-place', ordinal(it.place) + ':'));
            parts.push(String(it.label));
            const cls = ['chip', 'flow-chip', st.active && (!it.tone || it.tone === 'neutral') ? 'info' : CHIP_TONE[tone(it.tone)]].filter(Boolean).join(' ');
            const c = shownLink2(it.link) ? linked(cls, it.link, parts) : (() => { const x = el('span', cls); x.append(...parts); return x; })();
            if (it.hint) c.title = String(it.hint);
            chips.append(c);
          }
          if (st.more > 0) chips.append(el('span', 'chip outline flow-chip', '+' + st.more));
          box.append(chips);
        }
        const p = st.progress;
        if (p && Number(p.max) > 0) {
          const bar = el('progress', 'flow-progress'); bar.max = Number(p.max); bar.value = Math.min(Number(p.value) || 0, Number(p.max));
          bar.setAttribute('aria-label', String(p.label)); box.append(bar);
        }
        const bars = arr(st.bars);
        if (bars.length) {
          const most = Math.max(1, ...bars.map(x => Number(x.value) || 0));
          const g = el('div', 'flow-bars'); g.setAttribute('role', 'img'); g.setAttribute('aria-label', String(st.bars_label || st.label));
          for (const x of bars) { const k = el('span', 'flow-bar t-' + tone(x.tone)); k.style.height = pct(Math.max(Number(x.value) || 0, most / 8), most); if (x.hint) k.title = String(x.hint); g.append(k); }
          box.append(g);
        }
        row.append(box);
      }
      s.append(row);
      return s;
    },
    footnote(b) {
      const p = el('p', 'blk-footnote'); p.append(el('span', '', b.text));
      if (b.link && shownLink(b.link.to)) p.append(linked('', b.link.to, [b.link.label + ' \u2192']));
      return p;
    },
    settings(b) {
      const s = el('section', 'blk blk-settings'), head = el('header', 'card-h'); head.append(el('h3', '', b.title)); s.append(head);
      for (const r of arr(b.rows)) {
        const row = el('div', 'setting-row'), val = el('div', 'row-value' + (r.tone && r.tone !== 'neutral' ? ' t-' + tone(r.tone) : '')), act = el('div', 'row-action');
        val.append(String(r.value)); if (r.note) val.append(el('p', 'meta', r.note));
        if (r.button) { const b2 = rowButton({label: r.button.label, action: r.button.action}); if (b2) act.append(b2); }
        row.append(el('div', 'row-label', r.label), val, act); s.append(row);
      }
      return s;
    },
    radio(b) {
      const s = el('section', 'blk blk-radio'); s.setAttribute('aria-label', String(b.title));
      const head = el('header', 'card-h'); head.append(el('h3', '', b.title)); s.append(head);
      const box = el('div', 'sync-options'); box.setAttribute('role', 'radiogroup'); box.setAttribute('aria-label', String(b.title));
      const name = 'radio-' + String(b.title).toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 30);
      for (const o of arr(b.options)) {
        const label = el('label'), input = el('input'); input.type = 'radio'; input.name = name; input.checked = o.selected === true; input.dataset.selected = o.selected === true ? 'true' : 'false';
        const a = o.action || {}, args = a.args || {};
        if (a.op === 'addon.act' && VERB.test(String(args.verb)) && /^[a-z][a-z0-9-]{0,20}$/.test(String(args.target))) { input.dataset.radioVerb = String(args.verb); input.dataset.radioTarget = String(args.target); }
        else if (typeof o.link === 'string' && APP.test(o.link)) input.dataset.radioGo = o.link.slice(4);
        else input.disabled = true;
        label.append(input, String(o.label)); box.append(label);
      }
      s.append(box);
      return s;
    },
    calendar(b) {
      const s = el('section', 'blk blk-above'), strip = el('ol', 'week-strip'), head = blkHead(b);
      if (head) s.append(head);
      const box = el('div', 'blk-card card strip-panel');
      const today = new Date().toDateString();
      const days = arr(b.days).filter(day => parseDate(day.date));
      // A repeat that shows up on several days in a row ("Every 2 hours") is ONE band across those days, not a card per day.
      const bands = [];
      days.forEach((day, i) => {
        for (const it of arr(day.items)) {
          if (!it.every) continue;
          const last = bands.find(x => x.link === it.link && x.every === it.every && x.to === i);
          if (last) last.to = i + 1; else bands.push({link: it.link, every: it.every, title: it.title, full: it.full, tone: it.tone, from: i, to: i + 1});
        }
      });
      const banded = it => it.every && bands.some(x => x.link === it.link && x.every === it.every);
      if (b.compact) return compactWeek(s, box, days, bands, banded, today);
      if (bands.length) {
        const row = el('div', 'week-bands');
        for (const x of bands) {
          const a = linked('run band t-' + tone(x.tone), x.link, [el('time', 'every', x.every), el('span', '', x.title)]);
          if (x.full) a.title = x.full;
          a.style.gridColumn = (x.from + 1) + ' / ' + (x.to + 1);
          row.append(a);
        }
        box.append(row);
      }
      for (const day of days) {
        const d = parseDate(day.date);
        const items = arr(day.items).filter(it => !banded(it));
        const li = el('li', 'day' + (d.toDateString() === today ? ' today' : '') + (items.length ? ' has' : ' empty'));
        const head = el('div', 'day-head'); head.append(el('span', '', d.toLocaleDateString('en-GB', {weekday: 'short'})), el('b', '', d.getDate()));
        li.append(head);
        for (const it of items) {
          const parts = [el('time', '', it.time || ''), el('span', '', it.title)];
          if (it.note) parts.push(el('small', 'run-note', it.note));
          const a = linked('run t-' + tone(it.tone), it.link, parts);
          if (it.full) a.title = it.full;
          li.append(a);
        }
        strip.append(li);
      }
      box.append(strip); s.append(box);
      return s;
    },
    timeline(b) {
      const s = el('section', 'blk'), head = blkHead(b); if (head) s.append(head);
      const ol = el('ol', 'blk-timeline');
      for (const it of arr(b.items)) {
        const d = parseDate(it.at);
        const when = el('time', '', d ? dayLabel(d) + ' ' + hm(d) : ''); if (d) when.dateTime = it.at;
        const li = el('li', 'tl t-' + tone(it.tone)), body = linked('tl-text', it.link, [el('span', '', typeof window !== 'undefined' && window.DashHelpers ? window.DashHelpers.plainNames(it.text) : it.text)]);
        li.append(toneDot(it.tone), body, when); ol.append(li);
      }
      s.append(ol);
      return s;
    },
    chips(b) {
      const s = el('section', 'blk'), head = blkHead(b); if (head) s.append(head);
      const c = el('div', 'chips'); c.append(...arr(b.items).map(chip)); s.append(c);
      return s;
    },
    table(b) {
      const s = el('section', 'blk' + (b.filter || b.compact ? ' card' : '')), head = blkHead(b); if (head) s.append(head);
      const wrap = el('div', 'table-wrap'), t = el('table', 'blk-table data-table' + (b.compact ? ' compact' : '')), cols = arr(b.columns);
      const hr = el('tr');
      const rowsList = arr(b.rows), hasActions = rowsList.some(r => arr(r.actions).length), hasToggle = rowsList.some(r => r.toggle);
      if (b.compact && (hasActions || hasToggle) && !b.filter && !b.fold && roomNarrow()) return shortTable(s, b, cols, rowsList);
      // The switch column is named by what it turns on (the add-on's `text`, e.g. Repeats); at phone width the same
      // words sit beside each switch on its card.
      const toggleText = String((rowsList.find(r => r.toggle && r.toggle.text) || {toggle:{}}).toggle.text || 'On');
      for (const c of cols) { const th = el('th', c.type === 'number' || c.type === 'duration' ? 'num' : '', c.label); th.scope = 'col'; hr.append(th); }
      if (hasActions) { const th = el('th', '', 'Actions'); th.scope = 'col'; hr.append(th); }
      if (hasToggle) { const th = el('th', '', toggleText); th.scope = 'col'; hr.append(th); }
      const thead = el('thead'); thead.append(hr); t.append(thead);
      const tb = el('tbody'), key = String(b.title || cols.map(c => c.key).join(','));
      const trs = [];
      // `show`: the first rows, the rest behind one "Show N more" button; opened stays opened across refreshes.
      // A table with tabs or a fold hides its rows itself, so `show` applies only without them.
      const show = !b.filter && !b.fold && Number.isInteger(b.show) && b.show > 0 && rowsList.length > b.show && !shownAll.has(key) ? b.show : rowsList.length;
      const later = [];
      // compact: the row's own column (where its link goes) and long text columns end in an ellipsis
      const long = new Set(cols.filter(c => c.type === 'text' && rowsList.some(r => String((r.cells || {})[c.key] ?? '').length > 40)).map(c => c.key));
      rowsList.forEach((r, n) => {
        const tr = el('tr'), links = r.links && typeof r.links === 'object' ? r.links : {}, tones = r.tones && typeof r.tones === 'object' ? r.tones : {};
        if (n >= show) { tr.hidden = true; later.push(tr); }
        // the row's link sits on its first cell that has no link of its own
        const mainKey = (cols.find(c => !(Object.prototype.hasOwnProperty.call(links, c.key) && shownLink2(links[c.key]))) || cols[0] || {}).key;
        cols.forEach((c, i) => {
          const v = (r.cells || {})[c.key];
          const td = cell(c, v); td.dataset.label = c.label || '';
          if (c.type === 'text' && v != null && TONES.includes(tones[c.key])) td.replaceChildren(toneChip(tones[c.key], String(v)));
          if (b.compact && c.type === 'text' && typeof v === 'string') td.title = v;
          const own = Object.prototype.hasOwnProperty.call(links, c.key) ? links[c.key] : null;
          if (own != null && shownLink2(own)) {
            const a = linked(i === 0 ? 'cell-link' : 'cell-ref', own, [...td.childNodes]); td.replaceChildren(a);
          } else if (c.key === mainKey && typeof r.link === 'string' && (TICKET.test(r.link) || HTTPS.test(r.link))) {
            const a = linked('cell-link', r.link, [...td.childNodes]); td.replaceChildren(a);
          }
          if (b.compact && c.key === mainKey) td.className = (td.className + ' cell-main').trim();
          else if (b.compact && long.has(c.key)) td.className = (td.className + ' cell-long').trim();
          if (c.key === mainKey && r.subtitle) td.append(el('span', 'subline', r.subtitle));
          if (b.compact && c.key === mainKey) td.title = String(v ?? '') + (r.subtitle ? ' \u00b7 ' + r.subtitle : '');
          tr.append(td);
        });
        if (hasActions) {
          const td = el('td', 'cell-actions'), box = el('div', 'row');
          for (const a of arr(r.actions)) { const btn = rowButton(a); if (btn) box.append(...openFirst(btn)); }
          td.append(box); tr.append(td);
        }
        if (hasToggle) {
          const td = el('td', 'cell-toggle'), sw = r.toggle ? toggleEl(r.toggle) : null;
          if (sw) { td.dataset.label = toggleText; td.append(sw); }
          tr.append(td);
        }
        tb.append(tr); trs.push([tr, r]);
      });
      t.append(tb);
      // Tabs by one text column (All, then each value with its count) and a fold under All: plain show/hide of rows.
      const fcol = cols.find(c => c.key === b.filter && c.type === 'text');
      const fold = Number.isInteger(b.fold) && b.fold > 0 ? b.fold : 0;
      const foot = el('div', 'blk-table-foot');
      // The page is painted again on every poll and the dashboard keeps the nodes already shown (with the
      // listeners of the first paint), so the handlers read rows and tabs from the live page, never from this
      // paint's records, and the chosen tab and "Show more" outlive a repaint (picked, per table).
      const tkey = `${b.title || ''}|${b.filter || ''}`;
      const mem = picked.get(tkey) || {pick: null, open: false};
      if (fcol) for (const [tr, r] of trs) tr.dataset.f = String((r.cells || {})[fcol.key] ?? '');
      if (mem.pick != null && !trs.some(([tr]) => tr.dataset.f === mem.pick)) mem.pick = null;  // that tab is gone
      const apply = (box, pick, open) => {
        const rows = [...box.querySelectorAll('tbody > tr')];
        let shown = 0;
        for (const tr of rows) {
          const hit = pick == null || tr.dataset.f === pick;
          const fits = hit && (pick != null || open || !fold || shown < fold);
          tr.hidden = !fits; if (fits) shown += 1;
        }
        const left = pick == null && fold && !open ? rows.length - shown : 0;
        const ft = box.querySelector('.blk-table-foot') || foot;
        ft.replaceChildren();
        if (left > 0) {
          const m = el('button', 'btn ghost sm', `Show ${left} more`); m.type = 'button';
          on(m, 'click', () => { const now = picked.get(tkey) || {pick: null, open: false}; now.open = true; picked.set(tkey, now); apply(m.closest('.blk') || box, now.pick, true); });
          ft.append(m);
        }
        ft.hidden = !left;
      };
      if (fcol) {
        const counts = new Map();
        for (const [, r] of trs) { const k = String((r.cells || {})[fcol.key] ?? ''); if (k) counts.set(k, (counts.get(k) || 0) + 1); }
        const tabs = el('div', 'tabs blk-tabs'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', String(fcol.label));
        const tab = (label, n, key) => {
          const x = el('button'); x.type = 'button'; x.setAttribute('role', 'tab'); x.setAttribute('aria-selected', key === mem.pick ? 'true' : 'false');
          if (key != null) x.dataset.f = key;
          // the count is its own word for a screen reader ("Checks failed 1", not "Checks failed1")
          x.append(String(label), el('sup', '', String(n))); x.setAttribute('aria-label', `${label} ${n}`);
          on(x, 'click', () => {
            const box = x.closest('.blk') || s, now = picked.get(tkey) || {pick: null, open: false};
            now.pick = 'f' in x.dataset ? x.dataset.f : null; picked.set(tkey, now);
            for (const y of x.parentNode.childNodes) y.setAttribute('aria-selected', y === x ? 'true' : 'false');
            apply(box, now.pick, now.open);
          });
          return x;
        };
        tabs.append(tab('All', trs.length, null));
        for (const [k, n] of counts) tabs.append(tab(k, n, k));
        s.append(tabs);
      }
      wrap.append(t); s.append(wrap);
      if (fold || mem.pick != null) { s.append(foot); apply(s, mem.pick, mem.open); }
      if (!fold) foot.hidden = true;
      if (show < rowsList.length) {
        const btn = el('button', 'btn ghost sm blk-show', `Show ${rowsList.length - show} more`);
        btn.type = 'button';
        btn.onclick = () => { shownAll.add(key); later.forEach(x => { x.hidden = false; }); btn.remove(); };
        s.append(btn);
      }
      if (b.more > 0) s.append(el('p', 'blk-more', `+${b.more} more`));
      return s;
    },
  };

  // W-051 (owner 28 Nov): a compact table whose rows have buttons or a switch, in a page area under 900 px: each row is
  // two lines (the name, then the other cells as one quiet line that ends in "…", so the last cell drops first), with
  // the buttons and the switch always in view at the right. The first quiet cell stands alone (the plan); the ones
  // after it carry their column's name ("Next time: …").
  function shortTable(s, b, cols, rowsList) {
    const list = el('div', 'blk-short'), key = String(b.title || cols.map(c => c.key).join(','));
    const show = Number.isInteger(b.show) && b.show > 0 && rowsList.length > b.show && !shownAll.has(key) ? b.show : rowsList.length;
    const later = [];
    rowsList.forEach((r, n) => {
      const links = r.links && typeof r.links === 'object' ? r.links : {}, tones = r.tones && typeof r.tones === 'object' ? r.tones : {};
      const ownLink = c => Object.prototype.hasOwnProperty.call(links, c.key) && shownLink2(links[c.key]);
      const main = cols.find(c => !ownLink(c)) || cols[0] || {};
      const facts = [], saids = [];
      for (const c of cols) {
        if (c.key === main.key) continue;
        const td = cell(c, (r.cells || {})[c.key]), text = td.textContent;
        if (!text || /cell-none/.test(td.className)) continue;
        const said = facts.length ? c.label + ': ' + text : text;
        const fact = c.type === 'text' && TONES.includes(tones[c.key]) ? toneChip(tones[c.key], said) : said;
        // ORCH-5656: a cell keeps its own link here too (contracts/addon-manifest.md: a link of its own per cell)
        facts.push(ownLink(c) ? linked('cell-ref', links[c.key], [fact]) : fact);
        saids.push(said);
      }
      if (r.subtitle) { facts.push(String(r.subtitle)); saids.push(String(r.subtitle)); }
      const side = [];
      for (const a of arr(r.actions)) { const btn = rowButton(a); if (btn) side.push(...openFirst(btn)); }
      const sw = r.toggle ? toggleEl(r.toggle) : null;
      if (sw) side.push(sw);
      const title = String((r.cells || {})[main.key] ?? '');
      // every cell has a link of its own: the name keeps its own, as in the wide table
      const rowLink = ownLink(main) ? links[main.key] : typeof r.link === 'string' && (TICKET.test(r.link) || HTTPS.test(r.link)) ? r.link : null;
      const row = shortRow({title, link: rowLink, hover: title + (r.subtitle ? ' · ' + r.subtitle : ''), facts, said: saids, side});
      if (n >= show) { row.hidden = true; later.push(row); }
      list.append(row);
    });
    s.append(list);
    if (show < rowsList.length) {
      const btn = el('button', 'btn ghost sm blk-show', `Show ${rowsList.length - show} more`);
      btn.type = 'button';
      btn.onclick = () => { shownAll.add(key); later.forEach(x => { x.hidden = false; }); btn.remove(); };
      s.append(btn);
    }
    if (b.more > 0) s.append(el('p', 'blk-more', `+${b.more} more`));
    return s;
  }

  // ---- A list with a row menu, fold, sort and the view's search (ORCH-3484, the shared-links page, draft C) ----------------
  // `menu`: one line per row (pin button, icon, title, one quiet line, the end, one visible action, "…"); the "…" opens
  // the row's facts (`detail`) and every action, beside the button on a computer and as a sheet from the bottom in a
  // narrow page. `fold`: the list's pages joined, the first N rows, then "Show all". `sort`: Newest / Name / Ends soonest.
  // State kept while the page is open (the view is drawn again after every action): what is opened, sorted and searched.
  const opened = new Set(), sortOf = new Map(), found = {q: '', tag: ''};
  let focusKey = null;   // the control to focus after the next draw (a pin moves its row to another group)
  const PIN_OP = /^(link|app)\.(pin|unpin)$/;
  // a phone window or a page area under 720 px: two lines per row, the menu as a sheet, a tap on a row opens it
  const tight = () => typeof window !== 'undefined' && ((Number(window.innerWidth) || 0) <= PHONE || !!(window.UI && window.UI.pageRoom && typeof window.UI.pageRoom.under === 'function' && window.UI.pageRoom.under(PHONE)));
  const isPin = a => !!(a && a.action && PIN_OP.test(String(a.action.op)));
  const SORTS = [['new', 'Newest first'], ['name', 'Name'], ['ends', 'Ends soonest']];
  const whenOf = (it, k) => { const v = it && it.when && it.when[k]; return typeof v === 'string' ? Date.parse(v) || null : null; };
  function sorted(items, by) {
    const list = items.slice(), name = (a, b) => String(a.title).localeCompare(String(b.title));
    if (by === 'name') return list.sort(name);
    if (by === 'ends') return list.sort((a, b) => { const x = whenOf(a, 'ends'), y = whenOf(b, 'ends'); return x === y ? name(a, b) : x === null ? 1 : y === null ? -1 : x - y; });
    return list;   // 'new': the order the add-on sent (newest first)
  }
  // a kit icon by a checked name, through icon() above (parsed as SVG); an unknown name draws nothing
  function iconNode(id, cls) {
    if (typeof window === 'undefined' || !window.icon || !/^[a-z][a-z-]{0,23}$/.test(String(id)) || !/<(path|rect|circle|polyline|line|ellipse)\b/.test(window.icon(id, 16, ''))) return null;   // a name the kit does not have draws nothing
    const s = el('span', cls); s.setAttribute('aria-hidden', 'true'); s.append(icon(id));
    return s;
  }
  const keyOf = (b, what) => what + ':' + (b.dataset.linkId || b.dataset.appName || '');
  function pinButton(a, title) {
    const b = el('button', 'btn ghost icon sm mrow-pin'); b.type = 'button';
    if (!actionAttrs(b, a.action, a.label)) return null;
    const on = /unpin$/.test(String(a.action.op));
    b.textContent = ''; const i = iconNode('pinned'); if (i) b.append(i);   // the kit's pushpin; filled while pinned (CSS)
    // one fixed name, aria-pressed says whether it is pinned ("Pin x, toggle button, pressed"; never "Unpin" + pressed)
    b.setAttribute('aria-pressed', String(on)); b.setAttribute('aria-label', 'Pin ' + title); b.title = on ? 'Unpin' : 'Pin';
    b.dataset.fkey = keyOf(b, 'pin');
    b.addEventListener('click', () => {
      focusKey = b.dataset.fkey;   // the row moves; its pin keeps the focus
      // show the new state at once (ORCH-3530); the refresh after the action redraws the row from the real answer
      const now = b.getAttribute('aria-pressed') !== 'true';
      b.setAttribute('aria-pressed', String(now)); b.title = now ? 'Unpin' : 'Pin';
      const row = b.closest && b.closest('.mrow'); if (row) row.classList.toggle('is-pinned', now);
    });
    return b;
  }
  // What each row's menu is about now, by the key on its "…" button. A redraw keeps the row nodes on screen and gives them
  // new texts and attributes, also when the order changed, but never new handlers: a handler asks here by the button's
  // key of now, so "More for A" never opens the menu of the row that stood there before (ORCH-5476).
  const menuItems = new Map();
  function menuRow(it, menuFor) {
    const acts = arr(it.actions), pinA = acts.find(isPin), first = acts.find(a => !isPin(a));
    const li = el('li', 'mrow' + (pinA && /unpin$/.test(pinA.action.op) ? ' is-pinned' : ''));
    const pin = pinA ? pinButton(pinA, String(it.title)) : null;
    li.append(pin || el('span', 'mrow-pin-none'));
    li.append(iconNode(it.icon, 'mrow-ico') || el('span', 'mrow-ico'));
    const t = el('span', 'mrow-title truncate', it.title); t.title = String(it.title); li.append(t);
    const line = el('span', 'mrow-line');   // the quiet line and the end: two columns on a computer, one line on a phone
    // the end column holds the end: the first meta cell, else the last chip ("Ends tomorrow"); other chips
    // ("Anyone with the link") lead the quiet line, so they never squeeze the end
    const chips = arr(it.chips).slice(0, 2), metas = arr(it.meta).slice(0, 1);
    const endChip = !metas.length && chips.length ? chips[chips.length - 1] : null;
    const sub = el('span', 'mrow-sub truncate'); if (it.subtitle) sub.title = String(it.subtitle);
    for (const c of chips) if (c !== endChip) sub.append(toneChip(c.tone, String(c.label)), ' ');
    sub.append(String(it.subtitle || ''));
    const end = el('span', 'mrow-end');
    if (endChip) end.append(toneChip(endChip.tone, String(endChip.label)));
    for (const m of metas) end.append(el('span', 'meta', m));
    line.append(sub, end); li.append(line);
    const box = el('span', 'mrow-acts');
    let vis = first ? rowButton(first, 'mrow-main') : null;
    // The row's button opens the link; Copy link is in the menu (ORCH-6888)
    if (vis) { vis = openFirst(vis)[0]; if (/-open$/.test(String(vis.dataset.native))) vis.className = 'btn outline sm mrow-main'; }
    if (vis) { vis.dataset.fkey = keyOf(vis, 'main'); box.append(vis); }
    const more = el('button', 'btn ghost icon sm mrow-more'); more.type = 'button';
    const mi = iconNode('more'); if (mi) more.append(mi); else more.textContent = '…';
    more.setAttribute('aria-haspopup', 'dialog'); more.setAttribute('aria-label', 'More for ' + it.title); more.title = 'More';
    more.dataset.fkey = 'more:' + (pin ? pin.dataset.fkey.slice(4) : vis && keyOf(vis, '') !== ':' ? keyOf(vis, '') : String(it.title));
    menuItems.set(more.dataset.fkey, it);
    const openMenu = () => menuFor(menuItems.get(more.dataset.fkey) || it, more);
    more.onclick = openMenu;
    box.append(more); li.append(box);
    // a narrow page: a tap on the row (not on a button) opens its menu, the thumb's way in
    li.onclick = e => { if (tight() && !e.target.closest('button,a,select,input')) openMenu(); };
    return li;
  }
  // The row menu: a modal dialog (focus goes in, Esc and a click beside it close, focus goes back to "…").
  function openRowMenu(it, from) {
    if (typeof document === 'undefined' || !document.body) return;
    // ui-bottom-close: the menu has its own small × in its heading, so the kit adds no second "× Close" row (Esc closes)
    const d = el('dialog', 'row-menu ui-bottom-close' + (tight() ? ' is-sheet' : '')); d.setAttribute('aria-label', String(it.title));
    const head = el('div', 'row-menu-h'); const hi = iconNode(it.icon, 'mrow-ico'); if (hi) head.append(hi);
    head.append(el('strong', 'truncate', it.title));
    const x = el('button', 'btn ghost icon sm', '×'); x.type = 'button'; x.setAttribute('aria-label', 'Close'); x.onclick = () => d.close();
    head.append(x); d.append(head);
    if (arr(it.detail).length) {
      const dl = el('dl', 'facts row-menu-facts');
      for (const f of arr(it.detail).slice(0, 12)) { dl.append(el('dt', '', f.label)); dl.append(el('dd', '', f.value != null ? f.value : arr(f.lines).join(' · '))); }
      d.append(dl);
    }
    const list = el('div', 'row-menu-acts'); list.setAttribute('role', 'group');
    const items = [];
    for (const a of arr(it.actions)) {
      const b = rowButton(a); if (!b) continue;
      for (const n of openFirst(b)) {
        n.className = 'menu-item' + (a.tone === 'bad' ? ' danger' : '') + (isPin(a) && /unpin$/.test(a.action.op) ? ' is-pinned' : '');
        const ic = iconNode({'link-open': 'external', 'app-open': 'external', 'link-copy': 'copy', 'app-copy': 'copy', 'link-extend': 'clock', 'app-settings': 'settings', 'link-stop': 'x', 'link-unpreview': 'image'}[n.dataset.native] || (isPin(a) ? 'pinned' : ''));
        if (ic) n.prepend(ic);
        if (isPin(a)) { n.textContent = /unpin$/.test(a.action.op) ? 'Unpin' : 'Pin'; if (ic) n.prepend(ic); }
        items.push([a, n]);
      }
    }
    for (const [a, n] of items) { if (a.tone === 'bad') list.append(el('hr', 'row-menu-sep')); list.append(n); }
    d.append(list);
    // the page binds the buttons (it does the work); the dialog closes first and focus goes back to the row. A click
    // beside it does nothing (O-02, owner 28 Nov, every dialog): × and Esc close it
    const back = from && from.dataset.fkey;
    d.addEventListener('click', e => {
      const b = e.target.closest('.menu-item'); if (!b) return;
      if (/-(pin|unpin)$/.test(String(b.dataset.native))) focusKey = back;
      d.close();
    }, true);   // capture: the menu closes before the button's own handler runs (it may stop the click, and its
                // confirm window must not open on top of the still open menu)
    d.addEventListener('close', () => {
      d.remove();
      // the list may have been drawn again while the menu was open: then the row's new "…" (same key) takes the focus
      const to = from && from.isConnected ? from : back && [...document.querySelectorAll('[data-fkey]')].find(n => n.dataset.fkey === back);
      if (to) to.focus();
    }, {once: true});
    document.body.append(d);
    if (opts.bind) opts.bind(d);
    if (typeof d.showModal === 'function') d.showModal(); else d.setAttribute('open', '');
    if (!d.classList.contains('is-sheet') && from && from.getBoundingClientRect) {
      const r = from.getBoundingClientRect(), w = d.offsetWidth, h = d.offsetHeight, vw = window.innerWidth, vh = window.innerHeight;
      d.style.left = Math.max(8, Math.min(r.right - w, vw - w - 8)) + 'px';
      d.style.top = (r.bottom + 4 + h > vh - 8 ? Math.max(8, r.top - h - 4) : r.bottom + 4) + 'px';
    }
    const firstItem = d.querySelector('.menu-item'); if (firstItem) firstItem.focus();
  }
  // One list of a `menu`/`fold` list's joined pages.
  function menuList(b, items, isFound) {
    const s = el('section', 'blk blk-compact blk-menu card'), title = String(b.title || '');
    s.dataset.key = 'mlist:' + title;   // its fold and sort handlers are for this list, also when a list above it goes (ORCH-5074)
    const head = el('div', 'blk-head');
    const h = el('h2', 'blk-title', b.title); head.append(h);
    head.append(el('span', 'blk-count meta', String(Number.isInteger(b.count) && !isFound ? b.count : items.length)));
    if (b.meta && !isFound) head.append(el('span', 'meta blk-hint', b.meta));
    head.append(el('span', 'grow'));
    const folds = !isFound && Number.isInteger(b.fold) && items.length > b.fold;
    const open = !folds || opened.has(title);
    if (b.sort && open && items.length > 1) {
      const sel = el('select', 'input sm blk-sort'); sel.setAttribute('aria-label', 'Sort ' + title);
      for (const [v, label] of SORTS) { const o = el('option', '', label); o.value = v; if ((sortOf.get(title) || 'new') === v) o.selected = true; sel.append(o); }
      sel.onchange = () => { sortOf.set(title, sel.value); focusKey = 'sort:' + title; repaint(); };
      sel.dataset.fkey = 'sort:' + title; head.append(sel);
    }
    if (folds) {
      const t = el('button', 'btn ghost sm blk-fold', open ? 'Show less' : 'Show all ' + items.length); t.type = 'button';
      t.setAttribute('aria-expanded', String(open)); t.dataset.fkey = 'fold:' + title;
      t.onclick = () => { if (open) opened.delete(title); else opened.add(title); focusKey = 'fold:' + title; repaint(); };
      head.append(t);
    }
    s.append(head);
    if (!items.length && b.empty) {
      const p = el('p', 'blk-hint-row'); const i = iconNode('pinned'); if (i) p.append(i);
      p.append(el('span', '', [b.empty.title, b.empty.text].filter(Boolean).join('. '))); s.append(p);
      return s;
    }
    const shown = open ? sorted(items, sortOf.get(title) || 'new') : items.slice(0, b.fold);
    if (shown.length) {
      const ul = el('ul', 'blk-list mrows');
      for (const it of shown) ul.append(menuRow(it, openRowMenu));
      s.append(ul);
    }
    if (b.more > 0 && open) s.append(el('p', 'blk-more', `+${b.more} more`));
    return s;
  }
  // The search box and the filters over every list of the view (view `find`).
  let repaintNow = () => {};
  function repaint() { repaintNow(); }
  const hay = it => [it.title, it.subtitle, ...arr(it.meta), ...arr(it.chips).map(c => c && c.label), ...arr(it.detail).map(f => f && (f.value != null ? f.value : arr(f.lines).join(' ')))].map(x => String(x ?? '')).join(' ').toLowerCase();
  const matches = (it, q, tag) => (!tag || it.tag === tag) && q.toLowerCase().split(/\s+/).filter(Boolean).every(w => hay(it).includes(w));
  // The search box and its filter are built once per render() and stay in place while typing (no lost letters, spaces,
  // IME input or focus); a key press draws only the lists again and updates the counts here (`update`).
  function findBar(find) {
    const bar = el('div', 'find-bar');
    const lab = el('label', 'find-box');
    const input = el('input', 'input'); input.type = 'search'; input.placeholder = String(find.placeholder); input.setAttribute('aria-label', String(find.placeholder));
    input.value = found.q; input.dataset.fkey = 'find';
    input.oninput = () => { found.q = input.value; repaint(); };
    input.onkeydown = e => { if (e.key === 'Escape' && input.value) { e.preventDefault(); input.value = ''; found.q = ''; repaint(); } };
    lab.append(input); bar.append(lab);
    const filters = arr(find.filters).filter(f => f && /^[a-z]{1,12}$/.test(String(f.tag))).slice(0, 4);
    const counts = [];
    if (filters.length) {
      const seg = el('div', 'segmented'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', 'Show');
      for (const [tag, label] of [['', 'All'], ...filters.map(f => [f.tag, f.label])]) {
        const n = el('span', 'meta', '0');
        const b = el('button', 'btn'); b.type = 'button'; b.append(el('span', '', label), n);
        b.dataset.fkey = 'tag:' + tag;
        b.onclick = () => { found.tag = tag; repaint(); };
        counts.push([tag, b, n]); seg.append(b);
      }
      bar.append(seg);
    }
    // `live`: the bar on screen when it is not this one (the page merged a newer draw into the nodes it shows)
    const update = (all, live) => {
      const own = !live || live === bar, nodes = own ? [] : [...live.querySelectorAll('[data-fkey]')];
      const box = own ? input : nodes.find(n => n.dataset.fkey === 'find') || input;
      if (box.value !== found.q) box.value = found.q;   // Clear search
      const hit = all.filter(it => matches(it, found.q, ''));
      const shown = own ? counts : nodes.filter(n => /^tag:/.test(String(n.dataset.fkey))).map(b => [b.dataset.fkey.slice(4), b, [...b.childNodes].find(k => k.className === 'meta')]);
      for (const [tag, b, n] of shown) {
        if (n) n.textContent = String(tag ? hit.filter(it => it.tag === tag).length : hit.length);
        b.setAttribute('aria-pressed', String(found.tag === tag));
      }
    };
    return {bar, update};
  }

  function refocus(root) {
    const k = focusKey; focusKey = null;
    if (!k || !root || !root.querySelectorAll) return;
    const n = [...root.querySelectorAll('[data-fkey]')].find(x => x.dataset.fkey === k);
    if (!n) return;
    n.focus({preventScroll: false});
    if (n.tagName === 'INPUT' && typeof n.setSelectionRange === 'function') { const e = n.value.length; n.setSelectionRange(e, e); }
  }
  const usesMenus = (blocks, find) => !!find || arr(blocks).some(b => b && b.type === 'list' && (b.menu === true || Number.isInteger(b.fold)));
  // The view with `find` and/or menu lists: lists of one title joined (their pages are one list here), then drawn.
  function drawMenus(blocks, find) {
    const frag = document.createDocumentFragment(), all = arr(blocks), seq = [];
    for (let i = 0; i < all.length; i++) {
      const b = all[i]; if (!b || !Object.prototype.hasOwnProperty.call(draw, b.type)) continue;
      if (b.type === 'list' && typeof b.title === 'string') {
        const items = [...arr(b.items)]; let last = b;
        while (all[i + 1] && all[i + 1].type === 'list' && all[i + 1].title === b.title) { last = all[++i]; items.push(...arr(last.items)); }
        seq.push({list: {...b, more: last.more}, items});
      } else seq.push({block: b});
    }
    const lists = seq.filter(x => x.list), every = lists.flatMap(x => x.items);
    frag.every = every;
    const rest = seq.filter(x => x.block).map(x => draw[x.block.type](x.block));
    const q = found.q.trim();
    if (find && q) {
      const pinnedFirst = it => arr(it.actions).some(a => isPin(a) && /unpin$/.test(a.action.op)) ? 0 : 1;
      const hits = every.filter(it => matches(it, q, found.tag)).map((it, n) => [it, n]).sort((a, b) => pinnedFirst(a[0]) - pinnedFirst(b[0]) || a[1] - b[1]).map(x => x[0]);
      if (hits.length) frag.append(menuList({title: 'Found', menu: true}, hits, true));
      else {
        const box = el('section', 'blk card blk-menu');
        box.append(emptyState({title: `Nothing found for “${q}”`, text: 'Try a name, a word from the note or a ticket.'}));
        const c = el('button', 'btn outline sm', 'Clear search'); c.type = 'button'; c.dataset.fkey = 'clear';
        c.onclick = () => { found.q = ''; focusKey = 'find'; repaint(); };
        box.append(c); frag.append(box);
      }
      frag.append(...rest);
      return frag;
    }
    for (const x of seq) {
      if (x.block) { frag.append(draw[x.block.type](x.block)); continue; }
      const items = found.tag ? x.items.filter(it => it.tag === found.tag) : x.items;
      if (found.tag && !items.length) continue;
      const b = found.tag ? {...x.list, count: items.length} : x.list;
      frag.append(b.menu === true || Number.isInteger(b.fold) ? menuList(b, items, false) : draw.list({...b, items}));
    }
    return frag;
  }

  // ---- A list in pages (W-052). `listAt`: the page shown per list title, kept while the dashboard is open.
  const listAt = new Map();
  const pagesOf = blocks => {   // [{title, pages}] for every paged list of a view
    const out = [], all = arr(blocks);
    for (let i = 0; i < all.length; i++) {
      const b = all[i]; if (!b || b.type !== 'list' || typeof b.title !== 'string') continue;
      let n = 1; while (all[i + 1] && all[i + 1].type === 'list' && all[i + 1].title === b.title) { n++; i++; }
      if (n > 1) out.push({title: b.title, pages: n});
    }
    return out;
  };
  const pageAt = (title, n) => Math.max(0, Math.min(n - 1, listAt.get(title) || 0));
  // The next page of the view's first paged list that has one: true when it moved (the page then draws again).
  function listOlder(blocks) {
    const l = pagesOf(blocks).find(x => pageAt(x.title, x.pages) < x.pages - 1);
    if (!l) return false;
    listAt.set(l.title, pageAt(l.title, l.pages) + 1);
    return true;
  }
  const listHasOlder = blocks => pagesOf(blocks).some(x => pageAt(x.title, x.pages) < x.pages - 1);
  function pagedList(pages) {
    const first = pages[0], at = pageAt(first.title, pages.length), size = arr(first.items).length;
    const from = pages.slice(0, at).reduce((n, p) => n + arr(p.items).length, 0), shown = arr(pages[at].items).length;
    const listed = pages.reduce((n, p) => n + arr(p.items).length, 0), total = Number.isInteger(first.count) && first.count >= listed ? first.count : listed;
    const s = draw.list({...pages[at], count: first.count, meta: first.meta, at: from});
    s.dataset.listPage = String(at + 1);
    const nav = el('nav', 'row blk-pager'); nav.setAttribute('aria-label', first.title + ': pages');
    const go = (label, to) => {
      const b = el('button', 'btn outline sm', label); b.type = 'button'; b.dataset.listPage = first.title; b.dataset.to = String(to);
      if (to < 0 || to >= pages.length) { b.disabled = true; b.setAttribute('aria-disabled', 'true'); }
      return b;
    };
    const where = el('span', 'meta', `${from + 1}\u2013${from + shown} of ${total} \u00b7 page ${at + 1} of ${pages.length}`); where.setAttribute('role', 'status');
    nav.append(go('Previous page', at - 1), go('Next page', at + 1), where);
    s.append(nav);
    return s;
  }
  // ORCH-3614: a list that is one page of a longer list the add-on keeps (`page`: at, of, from). Previous / Next ask the
  // add-on for that page (the page binds the click: data-addon-page, 1-based); only this page's rows are here.
  const serverPage = b => {
    const p = b && b.page;
    return p && Number.isInteger(p.at) && Number.isInteger(p.of) && Number.isInteger(p.from) && p.at >= 1 && p.of > 1 && p.at <= p.of && p.from >= 0 ? p : null;
  };
  function serverPagedList(b, p) {
    const shown = arr(b.items).length;
    // ORCH-5505: a shared copy holds pages 1 to `pagesHeld` and asks nobody: Next ends there, and a line says so
    const held = Number.isInteger(opts.pagesHeld) && opts.pagesHeld >= 1 && opts.pagesHeld < p.of ? opts.pagesHeld : null, last = held || p.of;
    const s = draw.list({...b, at: p.from});
    s.dataset.listPage = String(p.at);
    const nav = el('nav', 'row blk-pager'); nav.setAttribute('aria-label', b.title + ': pages');
    const go = (label, to) => {
      const btn = el('button', 'btn outline sm', label); btn.type = 'button'; btn.dataset.addonPage = String(to);
      if (to < 1 || to > last) { btn.disabled = true; btn.setAttribute('aria-disabled', 'true'); }
      return btn;
    };
    const total = Number.isInteger(b.count) && b.count >= p.from + shown ? b.count : p.from + shown;
    const where = el('span', 'meta', `${shown ? p.from + 1 : p.from}\u2013${p.from + shown} of ${total} \u00b7 page ${p.at} of ${p.of}`); where.setAttribute('role', 'status');
    nav.append(go('Previous page', p.at - 1), go('Next page', p.at + 1), where);
    s.append(nav);
    if (held) { const note = el('p', 'meta', `This shared copy holds ${held > 1 ? 'pages 1 to ' + held : 'page 1'} of ${p.of}.`); note.dataset.key = 'pages-held'; s.append(note); }
    return s;
  }
  // A pager button was pressed (the page binds the click): remember the page; the page then draws the view again.
  function listGo(title, to) { if (typeof title !== 'string' || !Number.isInteger(to) || to < 0) return false; listAt.set(title, to); return true; }

  // Columns (ORCH-4744): what stands before the first block with a `column` goes over the whole width, then the columns,
  // then the rest. A page with search or folding lists keeps one column: those redraw themselves in one place.
  function render(blocks, options) {
    opts = options || {};
    const all = arr(blocks), first = all.findIndex(b => b && b.column), lay = opts.layout;
    if (!['two', 'side'].includes(lay) || first < 0 || usesMenus(all, opts.find)) return renderFlow(all);
    const root = document.createDocumentFragment(), cols = el('div', 'vb-cols is-' + lay);
    for (const n of [1, 2]) { const c = el('div', 'vb-col'); c.append(renderFlow(all.filter(b => b && b.column === n))); if (c.childNodes.length) cols.append(c); }
    if (cols.childNodes.length < 2) cols.className = 'vb-cols';
    root.append(renderFlow(all.slice(0, first)), cols, renderFlow(all.slice(first).filter(b => b && !b.column)));
    return root;
  }
  // Stats sit together in one row; everything else follows in order. Unknown types are skipped.
  function renderFlow(blocks) {
    const find = opts.find && typeof opts.find === 'object' && typeof opts.find.placeholder === 'string' ? opts.find : null;
    if (usesMenus(blocks, find)) {   // ORCH-3484: search, menu lists, fold and sort (one live host, drawn again in place)
      const host = el('div', 'blk-menus'); host.dataset.menus = '';
      const body = el('div', 'blk-menus-body');
      const fb = find ? findBar(find) : null;
      // ORCH-4019: the page merges each new draw into the nodes it already shows (settings.js reconcile), so after a
      // refresh this host may never be on screen. A filter, search, fold or sort then draws into the host that is.
      const onScreen = () => {
        if (host.isConnected !== false || typeof document === 'undefined' || typeof document.querySelector !== 'function') return host;
        const all = typeof document.querySelectorAll === 'function' ? [...document.querySelectorAll('[data-menus]')] : [document.querySelector('[data-menus]')];
        return all.length === 1 && all[0] ? all[0] : host;   // one menus page on screen, else none to guess
      };
      const fill = (at = host) => {
        const f = drawMenus(blocks, find), live = at === host ? body : [...at.childNodes].find(n => n.className === 'blk-menus-body') || body;
        if (fb) fb.update(f.every || [], at === host ? null : [...at.childNodes].find(n => n.className === 'find-bar'));
        live.replaceChildren(f);
        return live;
      };
      fill();
      if (fb) host.append(fb.bar);
      host.append(body);
      repaintNow = () => {
        const at = onScreen(), live = fill(at);
        if (opts.bind) opts.bind(live);
        refocus(at);
      };
      if (focusKey && typeof setTimeout === 'function') setTimeout(() => refocus(typeof document !== 'undefined' && typeof document.querySelectorAll === 'function' ? document : null), 0);
      const root = document.createDocumentFragment(); root.append(host);
      return root;
    }
    const root = document.createDocumentFragment();
    let stats = null, pair = null, settings = null;
    // A view that is one empty list is an empty page: the empty page alone, never a box in a box naming the page twice (D4).
    const only = arr(blocks).filter(b => b && Object.prototype.hasOwnProperty.call(draw, b.type));
    if (only.length === 1 && only[0].type === 'list' && !arr(only[0].items).length && only[0].empty && !only[0].above) { root.append(emptyState(only[0].empty)); return root; }
    const all = arr(blocks);
    for (let i = 0; i < all.length; i++) {
      let b = all[i];
      const f = b && Object.prototype.hasOwnProperty.call(draw, b.type) ? draw[b.type] : null;
      if (!f) continue;
      // W-052 (owner 28 Nov): list blocks one after the other with the same title are the pages of ONE list. One page
      // shows at a time, with "Previous page" / "Next page" under it; the page stays over refreshes (listAt, by title).
      if (b.type === 'list' && typeof b.title === 'string') {
        const pages = [b];
        while (all[i + 1] && all[i + 1].type === 'list' && all[i + 1].title === b.title) pages.push(all[++i]);
        if (pages.length > 1) { root.append(pagedList(pages)); stats = null; pair = null; settings = null; continue; }
        const sp = serverPage(b);
        if (sp) { root.append(serverPagedList(b, sp)); stats = null; pair = null; settings = null; continue; }
      }
      if (b.type === 'stat') { if (!stats) { stats = el('div', 'stats'); root.append(stats); } stats.append(f(b)); continue; }
      stats = null;
      const node = f(b);
      if (b.type === 'radio' && settings) { settings.append(...node.childNodes); continue; }   // a choice sits in the card above it
      settings = b.type === 'settings' ? node : null;
      if ((b.type === 'list' || b.type === 'chart') && b.span === 'half') {   // two half blocks side by side
        if (!pair || pair.childNodes.length >= 2) { pair = el('div', 'blk-pair'); root.append(pair); }
        pair.append(node); continue;
      }
      pair = null;
      root.append(node);
    }
    return root;
  }
  const appHash = to => typeof to === 'string' && APP.test(to) ? '#' + to.slice(4) : null;
  return {render, duration, appHash, splitPick, splitLogShow, convDraft, convSent, roomNarrow, listOlder, listHasOlder, listGo, viewButtons, viewWrong, vbState};
})();
if (typeof module !== 'undefined') module.exports = OrchBlocks;
