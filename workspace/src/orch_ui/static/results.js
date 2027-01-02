/* Result widgets and the big overlay (ORCH-263, look from Focus draft D).
   One widget per kind of result a helper hands back: Markdown, text and logs, code, JSON and YAML, table, web page,
   PDF, picture, video, audio, chart, change, pull request link, archive, plain link and unknown file.
   The overlay uses the dialog lifecycle of overlay.js (× Close, Esc, focus back to the opener; a click beside it does nothing).
     UI.result(item, {size: 'sm' | 'lg', state, list, index, onOpen, onRetry, copy})   -> element
     UI.resultOverlay(list, index, {onRetry})                                   -> the open <dialog>
     UI.result.kindOf('notes.md') -> 'md'      UI.result.TYPES -> [{id, word, icon}]
   item = {type?, name, meta?, size? (bytes), href? (open), download? (url), state?, ...the kind's own fields below}.
   A link with plain: true works only on another computer: its name and meta as words, nothing to click.
   state: 'ready' (default), 'empty', 'loading', 'error', 'large' (too big: a partial preview when the item has one),
          'gone' (the file is not there any more).
     UI.resultRow(item), UI.resultStrip(pictures, o), UI.activity(steps, o)       -> the same results inside a chat (below)
   Text only ever goes in with textContent; a web page only inside a frame with an empty sandbox. No fetching here:
   the page that uses a widget hands it the content. */
(() => {
  'use strict';
  const UI = window.UI = window.UI || {};
  const LIMIT = 10 * 1048576;
  const TYPES = [
    {id: 'md', word: 'Document', icon: 'note'}, {id: 'text', word: 'Text', icon: 'text'},
    {id: 'code', word: 'Code', icon: 'code'}, {id: 'data', word: 'Data', icon: 'braces'},
    {id: 'table', word: 'Table', icon: 'table'}, {id: 'page', word: 'Web page', icon: 'page'},
    {id: 'pdf', word: 'PDF', icon: 'file'}, {id: 'picture', word: 'Picture', icon: 'image'},
    {id: 'video', word: 'Video', icon: 'video'}, {id: 'audio', word: 'Audio', icon: 'wave'},
    {id: 'chart', word: 'Chart', icon: 'chart'}, {id: 'change', word: 'Change', icon: 'diff'},
    {id: 'pr', word: 'Pull request', icon: 'pull'}, {id: 'archive', word: 'Archive', icon: 'archive'},
    {id: 'link', word: 'Link', icon: 'link'}, {id: 'file', word: 'File', icon: 'file'}
  ];
  const BY = Object.fromEntries(TYPES.map(t => [t.id, t]));
  const EXT = {
    md: /^(md|markdown)$/, text: /^(txt|log|out)$/, code: /^(py|js|mjs|ts|tsx|jsx|sh|css|sql|rs|go|rb|java|swift|kt|c|h|cpp|toml|ini)$/,
    data: /^(json|jsonl|ya?ml)$/, table: /^(csv|tsv|xlsx)$/, page: /^html?$/, pdf: /^pdf$/, picture: /^(png|jpe?g|gif|webp|svg)$/,
    video: /^(mp4|webm|mov|m4v)$/, audio: /^(mp3|wav|m4a|ogg|oga|aac)$/, change: /^(diff|patch)$/, archive: /^(zip|tar|gz|tgz)$/
  };
  const kindOf = name => {
    const s = String(name || '');
    if (/^https?:\/\//.test(s)) return /\/pull\/\d+|\/issues\/\d+|merge_requests\/\d+/.test(s) ? 'pr' : 'link';
    const e = (/\.([^./]+)$/.exec(s)?.[1] || '').toLowerCase();
    return Object.keys(EXT).find(k => EXT[k].test(e)) || 'file';
  };
  const EMPTY = {
    md: 'This document is empty.', text: 'This file is empty.', code: 'This file is empty.', data: 'No data in this file.',
    table: 'This table has no rows.', page: 'This page is empty.', pdf: 'This PDF has no pages.', picture: 'This picture is empty.',
    video: 'This video has no picture or sound.', audio: 'This recording is silent.', chart: 'No numbers to show yet.',
    change: 'No files changed.', pr: 'No checks have run yet.', archive: 'This archive has no files.',
    link: 'This link has no address.', file: 'This file is empty.'
  };
  const MEDIA = new Set(['picture', 'video', 'audio', 'pdf', 'page']);

  // ---- small helpers
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined && text !== null) n.textContent = String(text); return n; };
  const ic = (name, size) => { const t = document.createElement('template'); t.innerHTML = window.icon ? window.icon(name, size || 16) : ''; return t.content; };
  const button = (label, cls, onClick, attrs) => {
    const b = el('button', 'btn ' + (cls || 'ghost sm')); b.type = 'button';
    if (attrs && attrs.icon) b.append(ic(attrs.icon, 16));
    if (label) b.append(el('span', '', label));
    if (onClick) b.addEventListener('click', onClick);
    for (const [k, v] of Object.entries(attrs || {})) if (k !== 'icon') b.setAttribute(k, v);
    return b;
  };
  // The one scheme check for every address an item brings (a helper or another workspace wrote it): http, https,
  // mailto or a relative address; anything else (javascript:, data:, vbscript:, blob: ...) is dropped.
  const safeHref = u => {
    const s = typeof u === 'string' ? u.trim() : '';
    if (!s) return '';
    const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(s.replace(/[\u0000-\u0020\u007f-\u009f]/g, ''));
    return !scheme || /^(https?|mailto)$/i.test(scheme[1]) ? s : '';
  };
  const linkBtn = (label, href, cls, iconName, dl) => {
    href = safeHref(href); if (!href) return null;
    const a = el('a', 'btn ' + (cls || 'ghost sm')); a.href = href;
    if (dl) a.setAttribute('download', ''); else { a.target = '_blank'; a.rel = 'noopener'; }
    if (iconName) a.append(ic(iconName, 16)); a.append(el('span', '', label)); return a;
  };
  const sizeText = n => n < 1024 ? n + ' B' : n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
  const lines = t => String(t || '').replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n');
  const hostOf = href => { try { return new URL(href, location.href).host; } catch (e) { return String(href || ''); } };
  const filled = (item, type) => {
    switch (type) {
      case 'md': case 'text': case 'code': case 'data': return !!String(item.text || '').trim();
      case 'table': return parseRows(item).length > 1;
      case 'chart': return (item.values || []).length > 0;
      case 'change': return (item.files || []).length > 0;
      case 'pr': return true;
      case 'archive': return (item.files || []).length > 0;
      case 'link': return !!safeHref(item.href) || !!item.plain;
      case 'file': return item.size !== 0;
      default: return !!(item.src || item.thumb || (type === 'page' && String(item.html || '').trim())) && item.size !== 0;
    }
  };
  function stateOf(item, o, type) {
    const s = o.state || item.state;
    if (s && s !== 'ready') return s;
    if (!filled(item, type)) return 'empty';
    if (item.size > LIMIT && type !== 'link' && type !== 'pr') return 'large';
    return 'ready';
  }
  function metaOf(item, type) {
    if (item.meta) return item.meta;
    const w = BY[type].word;
    return item.size ? w + ' · ' + sizeText(item.size) : w;
  }

  // ---- text renderers (every bit of text through textContent)
  function inline(parent, text) {
    String(text).split(/(\*\*[^*]+\*\*|`[^`]+`)/).forEach(part => {
      if (/^\*\*[^*]+\*\*$/.test(part)) parent.append(el('strong', '', part.slice(2, -2)));
      else if (/^`[^`]+`$/.test(part)) parent.append(el('code', '', part.slice(1, -1)));
      else if (part) parent.append(document.createTextNode(part));
    });
  }
  function markdown(text, max) {
    const box = el('div', 'result-md'); let list = null, para = null, n = 0;
    // HTML comments are not shown in Markdown, as on GitHub (an agent tool's <!-- orch:begin --> markup, ORCH-1691)
    for (const raw of lines(String(text || '').replace(/<!--[\s\S]*?(?:-->|$)/g, ''))) {
      if (max && n >= max) break;
      // a Markdown escape at the start (\# , \- , 1\. ): the line is plain text and the backslash does not show
      const esc = /^\\(?=#{1,6}\s|[-*+]\s)/.test(raw) ? raw.slice(1) : /^\d+\\\.\s/.test(raw) ? raw.replace('\\', '') : null;
      const line = (esc == null ? raw : esc).trimEnd(), h = esc == null && /^(#{1,6})\s+(.*)$/.exec(line), li = esc == null && /^\s*(?:[-*+]|\d+\.)\s+(.*)$/.exec(line);
      if (!line.trim()) { list = null; para = null; continue; }
      if (h) { list = null; para = null; const t = el(h[1].length < 2 ? 'h3' : 'h4'); inline(t, h[2]); box.append(t); n++; continue; }
      if (li) { para = null; if (!list) { list = el('ul'); box.append(list); } const i = el('li'); inline(i, li[1]); list.append(i); n++; continue; }
      list = null;
      if (para) { para.append(document.createTextNode(' ')); inline(para, line.trim()); }
      else { para = el('p'); inline(para, line.trim()); box.append(para); n++; }
    }
    return box;
  }
  const KEYWORDS = /^(def|class|return|if|elif|else|for|while|in|not|and|or|import|from|as|with|try|except|finally|raise|function|const|let|var|new|async|await|export|default|true|false|null|None|True|False|fn|pub|use|match|struct|impl|echo|then|fi|do|done)$/;
  function highlight(parent, line) {
    const re = /(#.*$|\/\/.*$|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\b[A-Za-z_][A-Za-z0-9_]*\b|\b\d+(?:\.\d+)?\b)/g;
    let at = 0, m;
    while ((m = re.exec(line))) {
      if (m.index > at) parent.append(document.createTextNode(line.slice(at, m.index)));
      const t = m[0], cls = /^(#|\/\/)/.test(t) ? 'tok-comment' : /^["']/.test(t) ? 'tok-string' : /^\d/.test(t) ? 'tok-const' : KEYWORDS.test(t) ? 'tok-keyword' : '';
      parent.append(cls ? el('span', cls, t) : document.createTextNode(t)); at = m.index + t.length;
    }
    if (at < line.length) parent.append(document.createTextNode(line.slice(at)));
  }
  function code(text, o) {
    const all = lines(text), from = o.from || 0, shown = all.slice(from, o.max ? from + o.max : undefined);
    const pre = el('pre', 'result-code' + (o.numbers === false ? '' : ' numbered') + (o.wrap ? ' wrap' : ''));
    shown.forEach((ln, i) => {
      const row = el('span', 'result-ln');
      if (o.numbers !== false) row.append(el('i', '', from + i + 1));
      const body = el('span'); if (o.highlight) highlight(body, ln); else body.textContent = ln;
      row.append(body); pre.append(row);
    });
    return pre;
  }
  const count = v => Array.isArray(v) ? plural(v.length, 'item') : plural(Object.keys(v).length, 'key');
  // A closed row says what is inside in words a person can read (its title or first text), not only "8 keys" (ORCH-1836).
  const GIST = ['title', 'name', 'summary', 'text', 'label', 'step', 'message', 'description', 'id'];
  function gist(v) {
    const plain = x => typeof x === 'string' && x.trim() ? x.replace(/\s+/g, ' ').trim() : null;
    const list = Array.isArray(v) ? v : Object.values(v);
    const pick = (!Array.isArray(v) && GIST.map(k => plain(v[k])).find(Boolean)) || list.map(plain).find(Boolean);
    return pick ? (pick.length > 90 ? pick.slice(0, 89) + '…' : pick) + ' · ' + count(v) : count(v);
  }
  function tree(value, depth, openTo) {
    const box = el('div', 'result-tree');
    const entries = Array.isArray(value) ? value.map((v, i) => [i, v]) : Object.entries(value);
    for (const [k, v] of entries) {
      if (v && typeof v === 'object') {
        const d = el('details'); if (depth < openTo) d.open = true;
        const s = el('summary'); s.append(el('span', 'result-key', k), el('i', '', gist(v))); d.append(s, tree(v, depth + 1, openTo));
        box.append(d);
      } else {
        const p = el('p'); p.append(el('span', 'result-key', k), el('span', typeof v === 'string' ? 'tok-string' : 'tok-const', JSON.stringify(v)));
        box.append(p);
      }
    }
    return box;
  }
  function parseData(text) { try { const v = JSON.parse(text); return v && typeof v === 'object' ? v : null; } catch (e) { return null; } }
  function parseRows(item) {
    if (item.rows) return item.rows;
    const out = [[]]; let cell = '', q = false; const s = String(item.text || ''), sep = item.sep || UI.tableSep?.(s, item.name) || ',';
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (q) { if (c === '"' && s[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') q = false; else cell += c; }
      else if (c === '"') q = true;
      else if (c === sep) { out[out.length - 1].push(cell); cell = ''; }
      else if (c === '\n' || c === '\r') { if (c === '\r' && s[i + 1] === '\n') i++; out[out.length - 1].push(cell); cell = ''; out.push([]); }
      else cell += c;
    }
    if (cell || out[out.length - 1].length) out[out.length - 1].push(cell);
    return out.filter(r => r.length && r.some(c => c !== ''));
  }
  function table(rows, caption, o) {
    const wrap = el('div', 'result-table'), t = el('table'), head = rows[0] || [];
    t.append(el('caption', 'sr-only', caption));
    if (o.head !== false) { const th = el('thead'), tr = el('tr'); head.forEach((c, i) => { const h = el('th', o.num && o.num.includes(i) ? 'numeric' : '', c); h.scope = 'col'; tr.append(h); }); th.append(tr); t.append(th); }
    const tb = el('tbody');
    rows.slice(o.head === false ? 0 : 1, o.max ? (o.head === false ? 0 : 1) + o.max : undefined).forEach(r => {
      const tr = el('tr'); r.forEach((c, i) => { const d = el(i || o.head === false ? 'td' : 'th', o.num && o.num.includes(i) ? 'numeric' : '', c); if (!i && o.head !== false) d.scope = 'row'; tr.append(d); }); tb.append(tr);
    });
    t.append(tb); wrap.append(t); return wrap;
  }
  const kv = rows => { const d = el('dl', 'result-kv'); rows.forEach(([k, v]) => d.append(el('dt', '', k), el('dd', '', v))); return d; };

  // ---- pictures drawn on tokens (no colours here)
  const NS = 'http://www.w3.org/2000/svg';
  const svgEl = (tag, attrs) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v); return n; };
  function chart(item, big) {
    const vals = (item.values || []).map(Number), labels = item.labels || [], max = Math.max(1, ...vals), W = 120, H = big ? 60 : 44;
    const s = svgEl('svg', {viewBox: `0 0 ${W} ${H + (big ? 8 : 0)}`, class: 'result-chart', role: 'img', 'aria-label': (item.name || 'Chart') + ': ' + vals.length + ' values, highest ' + max});
    s.append(svgEl('path', {class: 'result-axis', d: `M2 ${H}H${W - 2}`}));
    const step = (W - 8) / Math.max(1, vals.length), bw = Math.max(2, step * 0.62);
    if (item.kind === 'line') {
      const pts = vals.map((v, i) => `${(4 + step * i + step / 2).toFixed(1)},${(H - 2 - (H - 6) * v / max).toFixed(1)}`).join(' ');
      s.append(svgEl('polyline', {class: 'result-line', points: pts}));
    } else vals.forEach((v, i) => s.append(svgEl('rect', {class: 'result-bar', x: (4 + step * i + (step - bw) / 2).toFixed(1), y: (H - (H - 4) * v / max).toFixed(1), width: bw.toFixed(1), height: ((H - 4) * v / max).toFixed(1), rx: 1})));
    if (big) labels.forEach((l, i) => { const t = svgEl('text', {class: 'result-tick', x: (4 + step * i + step / 2).toFixed(1), y: H + 6, 'text-anchor': 'middle'}); t.textContent = l; s.append(t); });
    return s;
  }
  function wave(seed) {
    const s = svgEl('svg', {viewBox: '0 0 120 24', class: 'result-wave', 'aria-hidden': 'true', preserveAspectRatio: 'none'});
    let d = '', x = 3, r = seed || 7;
    while (x < 118) { r = (r * 9301 + 49297) % 233280; const h = 3 + (r / 233280) * 18; d += `M${x} ${(12 - h / 2).toFixed(1)}v${h.toFixed(1)}`; x += 4; }
    s.append(svgEl('path', {d})); return s;
  }
  function pageGlyph(pages) {
    const s = svgEl('svg', {viewBox: '0 0 120 72', class: 'result-glyph', 'aria-hidden': 'true', preserveAspectRatio: 'xMidYMin slice'});
    s.append(svgEl('rect', {class: 'g-paper', x: 34, y: 6, width: 52, height: 66, rx: 1}), svgEl('rect', {class: 'g-head', x: 40, y: 13, width: 26, height: 4}));
    [23, 29, 35, 45, 51, 57].forEach((y, i) => s.append(svgEl('rect', {class: 'g-line', x: 40, y, width: [40, 36, 40, 24, 40, 32][i], height: 2})));
    if (pages > 1) s.append(svgEl('rect', {class: 'g-under', x: 38, y: 3, width: 52, height: 3}));
    return s;
  }

  // ---- body of one kind, by size: 'sm' (a glance), 'lg' (on a ticket page), 'xl' (the overlay)
  function body(item, type, size, state) {
    const big = size !== 'sm', xl = size === 'xl', large = state === 'large', name = item.name || BY[type].word;
    const keep = n => large ? (item.shown || n) : n;
    const cap = arr => large && item.shown ? arr.slice(0, item.shown) : arr;
    switch (type) {
      case 'md': return markdown(item.text, xl ? keep(0) : big ? keep(40) : 3);
      case 'text': {
        const all = lines(item.text);
        if (!big) return code(item.text, {from: Math.max(0, all.length - 4), numbers: false});
        return code(item.text, {wrap: true, numbers: xl, max: xl ? keep(0) : keep(400)});
      }
      case 'code': return code(item.text, {highlight: true, max: xl ? keep(0) : big ? keep(200) : 5});
      case 'data': {
        const v = parseData(item.text);
        if (!v) return code(item.text, {highlight: true, max: big ? keep(0) : 5});
        if (!big) { const box = el('div', 'result-tree flat'); (Array.isArray(v) ? v.map((x, i) => [i, x]) : Object.entries(v)).slice(0, 4).forEach(([k, x]) => { const p = el('p'); p.append(el('span', 'result-key', k), el('i', '', x && typeof x === 'object' ? gist(x) : JSON.stringify(x))); box.append(p); }); return box; }
        const part = large && item.shown ? (Array.isArray(v) ? cap(v) : Object.fromEntries(cap(Object.entries(v)))) : v;
        const box = el('div', 'stack'); box.append(tree(part, 0, xl ? 2 : 1));
        if (xl) { const d = el('details', 'result-source'); d.append(el('summary', '', 'Show source'), code(item.text, {highlight: true})); box.append(d); }
        return box;
      }
      case 'table': {
        const all = parseRows(item), rows = large && item.shown ? all.slice(0, item.shown + 1) : all, cols = (rows[0] || []).length, n = Math.max(0, rows.length - 1);
        const box = el('div', 'result-tablebox');
        const total = Math.max(0, all.length - 1), max = big ? (xl ? 0 : 50) : 2, seen = max ? Math.min(n, max) : n;
        box.append(table(rows, name, {max, num: item.numeric}));
        if (big) box.append(el('p', 'meta', (seen < total ? seen + ' of ' : '') + plural(total, 'row') + ' · ' + plural(cols, 'column')));
        return box;
      }
      case 'page': {
        // item.scripts: a ticket's own page served by the dashboard's file pass (its own sandbox and content rules, no
        // cookie, an opaque origin), so a clickable draft works as in the file viewer; anything else runs no script
        const f = el('iframe', 'result-frame'); f.setAttribute('sandbox', item.scripts === true && /^\/view\/t_[a-z0-9]+\//.test(String(item.src || '')) ? 'allow-scripts' : ''); f.setAttribute('referrerpolicy', 'no-referrer'); f.loading = 'lazy'; f.title = name;
        if (safeHref(item.src)) f.src = safeHref(item.src); else f.srcdoc = String(item.html || '');
        if (!xl) { f.tabIndex = -1; f.setAttribute('aria-hidden', 'true'); }
        return f;
      }
      case 'pdf': {
        // A sandboxed page (an add-on's, e.g. Files) has an opaque origin, and browsers show no PDF inside one: a white
        // box. There the page symbol stands with the way to the PDF's own tab, where the browser's viewer works.
        const closed = window.origin === 'null';
        if (xl && closed && safeHref(item.href || item.src)) {
          const w = el('div', 'stack'), row = el('div', 'row'), pic = el('div', 'result-pic');
          pic.append(pageGlyph(item.pages)); row.append(linkBtn('Open in new tab', item.href || item.src, 'primary', 'external')); w.append(pic, row); return w;
        }
        if (xl && safeHref(item.src)) { const o = el('object', 'result-frame'); o.type = 'application/pdf'; o.data = safeHref(item.src); o.setAttribute('aria-label', name); o.append(el('p', 'meta', 'This browser cannot show PDFs here. Use Download.')); return o; }
        const box = el('div', 'result-pic');
        if (item.thumb) { const im = el('img'); im.src = item.thumb; im.alt = 'First page of ' + name; im.loading = 'lazy'; box.append(im); } else box.append(pageGlyph(item.pages));
        if (item.pages) box.append(el('span', 'result-badge', plural(item.pages, 'page')));
        return box;
      }
      case 'picture': {
        const box = el('div', 'result-pic' + (xl ? ' fit' : '')), im = el('img');
        im.src = item.src || item.thumb; im.alt = item.alt || name; im.loading = 'lazy'; box.append(im);
        if (xl) {
          const t = button('Full size', 'outline sm', () => { const on = box.classList.toggle('full'); t.querySelector('span').textContent = on ? 'Fit to window' : 'Full size'; t.setAttribute('aria-pressed', String(on)); }, {'aria-pressed': 'false'});
          const w = el('div', 'stack'); w.append(box, el('div', 'row', null)); w.lastChild.append(t, el('span', 'meta', item.width ? item.width + ' × ' + item.height : '')); return w;
        }
        return box;
      }
      case 'video': {
        if (big && !large) { const v = el('video', 'result-media'); v.controls = true; v.preload = 'metadata'; if (item.poster) v.poster = item.poster; v.src = item.src; v.setAttribute('aria-label', name); return v; }
        const box = el('div', 'result-pic still');
        if (item.poster) { const im = el('img'); im.src = item.poster; im.alt = ''; box.append(im); }
        box.append(el('span', 'result-play')); box.lastChild.append(ic('play', 20));
        if (item.duration) box.append(el('span', 'result-badge', item.duration));
        return box;
      }
      case 'audio': {
        const box = el('div', 'stack result-audio');
        box.append(wave(name.length * 13));
        if (big && !large) { const a = el('audio', 'result-media'); a.controls = true; a.preload = 'metadata'; a.src = item.src; a.setAttribute('aria-label', name); box.append(a); }
        else if (item.duration) box.append(el('span', 'meta', item.duration));
        if (big && item.transcript) { const t = el('div', 'result-md'); t.append(el('h4', '', 'The words'), el('p', '', item.transcript)); box.append(t); }
        return box;
      }
      case 'chart': {
        const part = large && item.shown ? Object.assign({}, item, {labels: cap(item.labels || []), values: cap(item.values || [])}) : item;
        const box = el('div', 'stack'); box.append(chart(part, big));
        if (big) box.append(table([[item.labelName || 'Label', item.unit || 'Value']].concat((part.labels || []).map((l, i) => [l, String(part.values[i])])), name, {num: [1]}));
        return box;
      }
      case 'change': {
        const files = item.files || [], add = files.reduce((a, f) => a + (+f[1] || 0), 0), del = files.reduce((a, f) => a + (+f[2] || 0), 0);
        const facts = [['Files', plural(files.length, 'file') + ' changed'], ['Lines', '+' + add + ' added, −' + del + ' removed']];
        if (item.checks) facts.push(['Checks', item.checks]);
        if (!big) return kv(facts);
        const box = el('div', 'stack'); box.append(kv(facts), table([['File', 'Added', 'Removed']].concat(cap(files).map(f => [f[0], '+' + f[1], '−' + f[2]])), 'Files changed', {num: [1, 2]}));
        if (item.diff && !large) {
          const pre = el('pre', 'result-code result-diff');
          lines(item.diff).forEach(l => pre.append(el('span', 'result-ln' + (l[0] === '+' ? ' add' : l[0] === '-' ? ' del' : l[0] === '@' ? ' hunk' : ''), l)));
          box.append(pre);
        }
        return box;
      }
      case 'pr': {
        const checks = item.checks || [], green = checks.filter(c => c.state === 'pass').length;
        // ORCH-2347: the card says the reference's live state word (the one References shows), so a pull request never
        // reads "Open · No checks yet" here and "Conflict" there. A conflict gets no checks: the line says why.
        const st = /^[a-z][a-z ]{0,39}$/.test(item.status || '') ? item.status : 'open';
        const tone = {draft: 'draft', merged: 'merged', 'ready to merge': 'merged', closed: 'closed', 'checks failed': 'closed', conflict: 'warn'}[st] || 'open';
        const pill = el('span', 'pill result-state ' + tone, st.charAt(0).toUpperCase() + st.slice(1));
        const facts = el('div', 'stack');
        const line = checks.length ? green + ' of ' + plural(checks.length, 'check') + ' green'
          : st === 'conflict' ? 'Checks start after ' + (item.base || 'the base branch') + ' is merged in' : st === 'open' || st === 'draft' ? 'No checks yet' : '';
        const top = el('div', 'row'); top.append(pill); if (line) top.append(el('span', 'meta', line)); facts.append(top);
        if (item.title) facts.append(el('p', 'result-prtitle', item.title));
        if (big && checks.length) {
          const ul = el('ul', 'result-checks');
          cap(checks).forEach(c => { const li = el('li', 'row'); li.append(UI.statusIcon ? UI.statusIcon(c.state === 'pass' ? 'done' : c.state === 'fail' ? 'needs' : 'working') : el('span'), el('span', '', c.name), el('span', 'meta', c.state === 'pass' ? 'Green' : c.state === 'fail' ? 'Failed' : 'Running')); ul.append(li); });
          facts.append(ul);
        }
        return facts;
      }
      case 'archive': {
        const files = item.files || [], total = item.total || files.length;
        if (!big) { const box = kv(files.slice(0, 2).map(f => [f[0], f[1]])); if (total > 2) box.append(el('dt', '', 'and ' + (total - 2) + ' more'), el('dd', '', '')); return box; }
        const shown = cap(files), box = el('div', 'stack'); box.append(table([['File', 'Size']].concat(shown), name, {num: [1]}));
        box.append(el('p', 'meta', (shown.length < total ? shown.length + ' of ' : '') + plural(total, 'file'))); return box;
      }
      default: {
        const box = el('div', 'result-unknown');
        box.append(el('p', '', big ? 'This kind of file cannot be shown here. Download it and open it on your computer.' : (item.size ? sizeText(item.size) : 'No preview')));
        if (xl && item.download) { const b = linkBtn('Download', item.download, 'outline sm', 'download', true); if (b) box.append(b); }
        return box;
      }
    }
  }

  function stateBody(item, type, size, state, o) {
    const box = el('div', 'result-state-box ' + state);
    if (state === 'loading') {
      box.setAttribute('aria-busy', 'true'); box.append(el('span', 'sr-only', 'Loading ' + (item.name || '')));
      const shape = MEDIA.has(type) || type === 'chart' ? ['block'] : type === 'table' ? ['line', 'line', 'line short'] : ['line', 'line', 'line short'];
      shape.forEach(c => { const s = el('span', 'skeleton ' + c); s.setAttribute('aria-hidden', 'true'); box.append(s); });
      return box;
    }
    if (state === 'empty') { box.append(el('p', 'meta', EMPTY[type])); return box; }
    if (state === 'gone') { box.append(el('p', 'meta', 'This file is not there any more.')); return box; }
    if (state === 'error') {
      box.setAttribute('role', 'alert');
      box.append(el('p', '', type === 'pr' ? 'Its state could not be loaded.' : type === 'link' ? 'This link could not be checked.' : 'Can’t preview this file.'));
      if (size !== 'sm') {
        const row = el('div', 'row');
        if (o.onRetry) row.append(button('Try again', 'outline sm', () => o.onRetry(item), {icon: 'refresh'}));
        { const b = item.download && size === 'lg' && linkBtn('Download', item.download, 'ghost sm', 'download', true); if (b) row.append(b); }
        if (row.childNodes.length) box.append(row);
      }
      return box;
    }
    return box;
  }

  function largeNote(item, type, size) {
    const media = MEDIA.has(type) && type !== 'pdf';
    const p = el('p', 'result-note');
    p.textContent = media ? 'Too big to show here.' : size === 'sm' ? 'Too big to show in full.' : 'Too big to show in full. The first part is shown; download it for the rest.';
    if (size === 'lg' && safeHref(item.download)) { p.append(' '); const a = el('a', '', 'Download'); a.href = safeHref(item.download); a.setAttribute('download', ''); p.append(a); }
    return p;
  }

  function content(item, type, size, state, o) {
    if (state === 'ready') return body(item, type, size, state);
    if (state === 'large') {
      const box = el('div', 'stack result-large');
      box.append(largeNote(item, type, size));
      const partial = !MEDIA.has(type) || type === 'pdf' || type === 'video' || type === 'audio';
      if (partial && filled(item, type)) box.append(body(item, type, size, state));
      return box;
    }
    return stateBody(item, type, size, state, o);
  }

  function linkWidget(item, size, state) {
    const href = item.plain ? '' : safeHref(item.href), live = state === 'ready' && !!href;
    const a = el(live ? 'a' : 'div', 'result-link');
    a.dataset.size = size; a.dataset.type = 'link'; a.dataset.state = state;
    if (live) { a.href = href; a.target = '_blank'; a.rel = 'noopener noreferrer'; }
    a.append(ic('link', 16));
    const text = el('span', 'result-linktext');
    text.append(el('span', 'result-name', item.name || hostOf(item.href)));
    const line = live ? (item.meta || hostOf(item.href)) + ' · opens in a new tab' : state === 'loading' ? 'Checking the address…' : state === 'error' ? 'This link could not be checked.' : (state === 'ready' && item.meta) || EMPTY.link;
    text.append(el('span', 'meta', line)); a.append(text);
    if (state === 'loading') a.setAttribute('aria-busy', 'true');
    if (live) a.append(ic('external', 16));
    return a;
  }

  function result(item, o) {
    item = item || {}; o = o || {};
    const type = BY[item.type] ? item.type : kindOf(item.name || item.href), size = o.size === 'lg' ? 'lg' : 'sm', state = stateOf(item, o, type);
    if (type === 'link') return linkWidget(item, size, state === 'large' ? 'ready' : state);
    const card = el('article', 'result card');
    card.dataset.type = type; card.dataset.size = size; card.dataset.state = state;
    const head = el('header', 'result-head');
    head.append(ic(BY[type].icon, size === 'sm' ? 14 : 16));
    const name = el(size === 'sm' ? 'span' : 'h3', 'result-name', item.name || BY[type].word); head.append(name);
    const open = () => o.onOpen ? o.onOpen(item) : UI.resultOverlay(o.list || [item], o.list ? (o.index || 0) : 0, o);
    const canOpen = state !== 'loading' && !(state === 'empty' && size === 'sm');
    if (size === 'lg') {
      head.append(el('span', 'grow'));
      { const b = item.download && linkBtn('', item.download, 'ghost icon sm', 'download', true); if (b) { b.setAttribute('aria-label', 'Download ' + (item.name || '')); head.append(b); } }
      if (canOpen) head.append(button('', 'ghost icon sm', open, {icon: 'expand', 'aria-label': 'Open a big preview of ' + (item.name || BY[type].word), title: 'Open big'}));
    }
    // o.copy: a Copy link button in the head (a pull request in a chat, ORCH-3273)
    if (o.copy && safeHref(item.href) && state !== 'loading') { if (size === 'sm') head.append(el('span', 'grow')); head.append(copyBtn('Copy link', safeHref(item.href), 'Link')); }
    const main = el('div', 'result-body'); main.append(content(item, type, size, state, o));
    if (size === 'sm') { main.setAttribute('aria-hidden', 'true'); main.inert = true; }
    const foot = el('p', 'result-meta meta', metaOf(item, type));
    card.append(head, main, foot);
    if (size === 'sm' && canOpen) {
      const b = el('button', 'result-open'); b.type = 'button';
      b.setAttribute('aria-label', 'Open a big preview of ' + (item.name || BY[type].word) + ', ' + metaOf(item, type));
      b.addEventListener('click', open); card.append(b);
    }
    return card;
  }

  // ---- the big overlay: one at a time, ← → through the list, × Close / Esc close it
  function resultOverlay(list, index, o) {
    o = o || {};
    const items = (list || []).filter(x => (BY[x.type] ? x.type : kindOf(x.name || x.href)) !== 'link');
    if (!items.length) return null;
    const startItem = list[index]; let i = Math.max(0, items.indexOf(startItem));
    const d = el('dialog', 'dialog result-overlay');
    const head = el('header', 'result-ov-head'), icon = el('span', 'result-ov-icon'), title = el('h2', 'result-ov-title'), meta = el('span', 'meta');
    const pos = el('span', 'meta result-ov-pos'); pos.setAttribute('aria-live', 'polite');
    const prev = button('', 'ghost icon sm', () => go(-1), {icon: 'chevron-right', 'aria-label': 'Previous result', class: 'btn ghost icon sm result-prev'});
    const next = button('', 'ghost icon sm', () => go(1), {icon: 'chevron-right', 'aria-label': 'Next result'});
    const acts = el('span', 'row result-ov-acts');
    const words = el('div', 'result-ov-words'); words.append(title, meta);
    head.append(icon, words, el('span', 'grow'), pos, prev, next, acts);
    const main = el('div', 'result-ov-body');
    d.append(head, main);
    function show(moved) {
      const item = items[i], type = BY[item.type] ? item.type : kindOf(item.name), state = stateOf(item, {}, type);
      icon.replaceChildren(ic(BY[type].icon, 18)); title.textContent = item.name || BY[type].word; meta.textContent = metaOf(item, type);
      d.setAttribute('aria-label', 'Big preview of ' + title.textContent);
      const many = items.length > 1; pos.textContent = many ? (i + 1) + ' of ' + items.length : ''; prev.hidden = next.hidden = !many;
      acts.replaceChildren();
      { const b = item.href && state !== 'loading' && linkBtn('Open in new tab', item.href, 'ghost sm', 'external'); if (b) acts.append(b); }
      { const b = item.download && state !== 'loading' && linkBtn('Download', item.download, 'ghost sm', 'download', true); if (b) acts.append(b); }
      main.dataset.type = type; main.dataset.state = state;
      main.replaceChildren(content(item, type, 'xl', state, o));
      if (moved) { main.classList.remove('moved'); void main.offsetWidth; main.classList.add('moved'); }
    }
    function go(step) { i = (i + step + items.length) % items.length; show(true); }
    d.addEventListener('keydown', e => {
      if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
      const t = e.target, typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT|VIDEO|AUDIO)$/.test(t.tagName));
      if (typing || items.length < 2) return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); go(-1); } else if (e.key === 'ArrowRight') { e.preventDefault(); go(1); }
    });
    d.addEventListener('close', () => d.remove(), {once: true});
    show(false);
    document.body.append(d); d.showModal(); d.querySelector('.ui-overlay-close')?.focus({preventScroll: true});
    return d;
  }

  // ---- in a conversation (ORCH-3273): what a helper made, and what it did to get there
  // UI.resultRow(item) -> one row for a link: its icon, its name, where it goes, Open and Copy link.
  //   item = {kind: 'pr' | 'link' | 'preview', href, name?, meta?}. A preview is a page served on the computer running
  //   orch: it says so (it opens only there or through the private network), with Open only.
  // UI.resultStrip(items, o) -> pictures as one row of thumbnails (it scrolls sideways when narrow); a click opens the
  //   big overlay at that picture, ← → move through the strip. items: picture items as for UI.result.
  // UI.activity(steps, o) -> <details class="activity">: ONE line that names the outcome ("Did 9 things · 38 tests
  //   passed · 3 pictures", a failed test or step in red, a spinner while one still runs); opened, the steps as a
  //   timeline, one line each, a failed one open with its output. The list is built when it is first opened.
  //   step = {words, state: 'ok'|'failed'|'running'|'unknown', exit?, plus?, minus?, cmd?, out?, out_lines?, test?:
  //   {passed, failed, names}, note?: a step of a known kind (UI.noteWords)}. o = {pictures: n, more: n (steps not
  //   sent), open: bool, cost?: dollars, model?: 'opus'|...}.
  const ROW_IC = {pr: 'pull', link: 'link', preview: 'globe'};
  function copyBtn(label, value, what) {
    const b = button(label, 'ghost xs', async () => {
      const ok = UI.copyText ? await UI.copyText(value) : false;
      if (UI.toast) UI.toast(ok ? what + ' copied' : 'Could not copy. Select it and press Ctrl+C (Cmd+C on a Mac).', null, ok ? undefined : 'error');
    });
    b.setAttribute('aria-label', label + ': ' + value);
    return b;
  }
  function resultRow(item) {
    item = item || {};
    const href = safeHref(item.href), kind = ROW_IC[item.kind] ? item.kind : 'link';
    const row = el('div', 'result-row'); row.dataset.kind = kind;
    row.append(ic(ROW_IC[kind], 16));
    const text = el('span', 'result-linktext');
    const pr = kind === 'pr' && /\/(pull|issues)\/(\d+)/.exec(href);
    const page = (() => { try { return decodeURIComponent(new URL(href).pathname.split('/').filter(Boolean).pop() || ''); } catch (e) { return ''; } })();
    text.append(el('span', 'result-name', item.name || (pr ? (pr[1] === 'issues' ? 'GitHub issue ' : 'Pull request ') + pr[2] : kind === 'preview' ? 'Preview' + (page ? ' of ' + page : '') : hostOf(href))));
    text.append(el('span', 'meta', item.meta || (kind === 'preview' ? 'Runs on the computer with orch · port ' + (hostOf(href).split(':')[1] || '') : kind === 'pr' ? href.replace(/^https:\/\/github\.com\//, '') : 'Private link · anyone with this link can open it')));
    row.append(text);
    const acts = el('span', 'result-row-acts');
    const open = href && linkBtn('Open', href, 'outline xs');
    if (open) { open.rel = 'noopener noreferrer'; open.setAttribute('aria-label', 'Open ' + (item.name || href)); acts.append(open); }
    if (href && kind !== 'preview') acts.append(copyBtn('Copy link', href, 'Link'));
    row.append(acts);
    return row;
  }
  function resultStrip(items, o) {
    o = o || {}; items = (items || []).filter(Boolean);
    const strip = el('div', 'result-strip'); strip.setAttribute('role', 'group');
    strip.setAttribute('aria-label', plural(items.length, 'picture'));
    items.forEach((it, i) => {
      const b = el('button', 'result-thumb'); b.type = 'button';
      // the name read out holds the words shown under the thumbnail (WCAG 2.5.3, label in name)
      const shown = it.meta || it.name || '';
      b.setAttribute('aria-label', (it.meta ? shown + ', open' : 'Open') + ' a big preview of ' + (it.name || 'the picture'));
      const img = el('img'); img.alt = ''; img.loading = 'lazy'; img.decoding = 'async';
      const src = safeHref(it.src); if (src) img.src = src;
      b.append(img, el('span', 'result-thumb-name', shown));
      b.addEventListener('click', () => o.onOpen ? o.onOpen(it, i) : UI.resultOverlay(items, i, o));
      strip.append(b);
    });
    return strip;
  }
  // orch or Usage saying no is no failure of the work: it has its own line or card (ORCH-3275)
  const softNo = s => !!(s && s.note && (s.note.kind === 'refused' || s.note.kind === 'usage'));
  const failedStep = s => s && s.state === 'failed' && !softNo(s);
  function activityWords(steps, o) {
    const n = steps.length + (o.more || 0), parts = [];
    const tests = steps.filter(s => s.test), t = tests[tests.length - 1]?.test;
    const running = steps.filter(s => s.state === 'running'), bad = steps.filter(s => failedStep(s) && !s.test);
    parts.push([running.length && n === running.length ? 'Working' : 'Did ' + plural(n, 'thing'), '']);
    if (t) parts.push(t.failed ? [plural(t.failed, 'test') + ' failed', 'bad'] : [plural(t.passed, 'test') + ' passed', 'good']);
    if (o.pictures) parts.push([plural(o.pictures, 'picture'), '']);
    if (bad.length) parts.push([plural(bad.length, 'step') + ' failed', 'bad']);
    if (running.length) parts.push(['still running: ' + running[running.length - 1].words, 'run']);
    return parts;
  }
  function stepRow(s) {
    let state = ['ok', 'failed', 'running'].includes(s.state) ? s.state : 'unknown';
    if (state === 'failed' && softNo(s)) state = 'ok';
    const head = el('span', 'activity-step-head');
    const mark = state === 'running' ? el('span', 'spinner') : el('span', 'activity-mark ' + (state === 'ok' ? 'good' : state === 'failed' ? 'bad' : 'meta'), state === 'ok' ? '✓' : state === 'failed' ? '✕' : '?');
    mark.setAttribute('aria-label', {ok: 'done', failed: 'failed', running: 'still running', unknown: 'no answer seen'}[state]);
    if (softNo(s)) { mark.textContent = '–'; mark.className = 'activity-mark meta'; mark.setAttribute('aria-label', 'not done: said no'); }
    if (state === 'running') mark.setAttribute('role', 'img');
    const nw = s.note && noteWords(s.note);  // ORCH-3275: a step of a known kind says what it was, in plain words
    if (nw && NOTE_IC[s.note.kind]) head.append(mark, ic(NOTE_IC[s.note.kind], 14), el('span', 'activity-words', nw));
    else head.append(mark, el('span', 'activity-words', s.words || 'Used a tool'));
    const facts = [];
    if (s.plus || s.minus) facts.push('+' + (s.plus || 0) + ' −' + (s.minus || 0));
    if (s.test) facts.push(s.test.failed ? plural(s.test.failed, 'test') + ' failed, ' + s.test.passed + ' passed' : plural(s.test.passed, 'test') + ' passed');
    if (state === 'failed' && typeof s.exit === 'number') facts.push('exit ' + s.exit);
    if (facts.length) head.append(el('span', 'meta activity-facts', facts.join(' · ')));
    if (!s.cmd && !s.out && !(s.test && s.test.names && s.test.names.length)) { const row = el('div', 'activity-step'); row.dataset.state = state; row.append(head); return row; }
    const d = el('details', 'activity-step'); d.dataset.state = state; d.open = state === 'failed';
    if (s.id) d.dataset.key = 'step-' + s.id;
    const sum = el('summary'); sum.append(head, UI.chevron ? UI.chevron() : el('span', 'chev')); d.append(sum);
    const more = el('div', 'activity-more');
    if (s.cmd) { const c = el('div', 'activity-cmd'); c.append(el('code', '', s.cmd), copyBtn('Copy', s.cmd, 'Command')); more.append(c); }
    for (const name of (s.test && s.test.names) || []) more.append(el('p', 'bad activity-failname', '✕ ' + name));
    if (s.out) {
      const pre = el('pre', 'result-code wrap activity-out', s.out); pre.tabIndex = 0;
      pre.setAttribute('aria-label', 'What it printed' + (s.out_lines > 40 ? ', the first and last lines of ' + s.out_lines : ''));
      more.append(pre, copyBtn('Copy output', s.out, 'Output'));
    }
    d.append(more);
    return d;
  }
  function activity(steps, o) {
    o = o || {}; steps = (steps || []).filter(s => s && typeof s === 'object');
    // red only while something is still failed: a step that is no test, or the newest test run (an earlier failing run
    // that the helper fixed is in the timeline, not on the line)
    const tests = steps.filter(s => s.test), lastTest = tests[tests.length - 1];
    const failedNow = steps.some(s => failedStep(s) && !s.test) || !!(lastTest && (lastTest.test.failed || failedStep(lastTest)));
    const d = el('details', 'activity'); d.dataset.state = steps.some(s => s.state === 'running') ? 'running' : failedNow ? 'failed' : 'ok';
    const sum = el('summary', 'activity-line'); sum.append(ic('list', 14));
    const words = el('span', 'activity-sum');
    activityWords(steps, o).forEach(([w, cls], i) => {
      if (i) words.append(el('span', 'meta', ' · '));
      if (cls === 'run') { const r = el('span', 'activity-run'); r.append(el('span', 'spinner'), el('span', '', w)); words.append(r); }
      else words.append(el('span', cls, w));
    });
    sum.append(words, UI.chevron ? UI.chevron() : el('span', 'chev'));
    d.append(sum);
    const list = el('div', 'activity-list');
    let built = false;
    const build = () => {
      if (built) return; built = true;
      list.append(...steps.map(stepRow));
      if (o.more) list.append(el('p', 'meta activity-more-count', 'and ' + plural(o.more, 'earlier step') + ' not shown'));
      // ORCH-3275: what this answer cost, a quiet line at the end of the fold (list price, no AI)
      if (typeof o.cost === 'number' && o.cost > 0) {
        const c = el('p', 'meta activity-cost'); c.append(ic('chart', 14), el('span', '', 'This answer cost about ' + (o.cost < 0.01 ? 'less than $0.01' : '$' + o.cost.toFixed(2)) + ' at list price' + (o.model ? ' · ' + o.model[0].toUpperCase() + o.model.slice(1) : '')));
        list.append(c);
      }
    };
    d.addEventListener('toggle', () => { if (d.open) build(); });
    d.append(list);
    if (o.open) { build(); d.open = true; }
    return d;
  }
  activity.words = (steps, o) => activityWords((steps || []).filter(Boolean), o || {}).map(x => x[0]).join(' · ');

  // ---- ORCH-3275: the Chat's own widgets. Each draws one fact a program picked from the helper's session or the
  // ticket (no AI): a step's note (orch.session_steps), the ticket's steps, its pull request, its services.
  //   UI.noteWords(note)                 -> the one plain line of a quiet step (pushed, sent, lesson, secret check ...)
  //   UI.saidNo(note, {what, next})      -> "orch said no to <what>: <why>" and what the helper did next
  //   UI.plan(items, o)                  -> the ticket's steps as a checklist that ticks; done steps carry chips
  //   UI.prCard(p)                       -> ONE pull request card: checks (the failing one open), merge line, waiting, merged
  //   UI.ticketChip(t) / UI.ticketChange(note, chip) / UI.handover(o)
  //   UI.secondOpinion(note)             -> a second opinion: open findings in full with how serious, fixed ones as a count
  //   UI.compare(sets, o)                -> before and after as a slider of the same page; widths as tabs
  //   UI.forYou(o)                       -> a card that needs the person (Usage stopped a step)
  //   UI.service(row, o)                 -> a background service that stopped, with Start again
  //   UI.chatResult(o)                   -> the review card inside the chat: picture, what you got, Later and Done (ORCH-7008)
  //   UI.chatSaid(o)                     -> one line under your message: what happens with it, Stop and Undo (ORCH-7040)
  //   UI.chatCard(o)                     -> the same for everything you decide on or look at (ORCH-7038)
  //   UI.chatAct(o)                      -> what only you can do, and where a helper is stuck, in the chat (ORCH-7039)
  const NOTE_IC = {push: 'cloud', sent: 'send', lesson: 'book', secret: 'lock', ticket: 'ticket', refused: 'shield',
    handover: 'note', usage: 'metric', review: 'comment', cost: 'chart', queued: 'pull', unqueued: 'pull'};
  const STATUS_WORD = {todo: 'To do', doing: 'Doing', waiting: 'Waiting', review: 'Review', done: 'Review', closed: 'Done', blocked: 'Blocked'};
  function noteWords(n) {
    n = n || {};
    const cut = (v, k) => { v = String(v || ''); return v.length > k ? v.slice(0, k - 1).trimEnd() + '…' : v; };
    switch (n.kind) {
      case 'push': return 'Pushed commits' + (n.branch ? ' to ' + n.branch : '') + (n.new ? ' (a new branch)' : '');
      case 'ticket':
        if (n.what === 'made') return 'Made a new ticket' + (n.ticket ? ' ' + n.ticket : '') + (n.title ? ': ' + cut(n.title, 80) : '');
        if (n.what === 'moved') return 'Moved ' + (n.ticket || 'a ticket') + ' to ' + (STATUS_WORD[String(n.to || '').toLowerCase()] || n.to || 'another column');
        return 'Answered a question on ' + (n.ticket || 'a ticket');
      case 'sent': return 'Sent a message to the workspace ' + (n.to || '');
      case 'lesson': return 'Saved a lesson for later helpers: ' + cut(n.text, 120);
      case 'secret': return n.ok ? 'Secret check: nothing found' : 'The secret check stopped a text';
      case 'handover': return 'Wrote the handover';
      case 'unqueued': return 'Took pull request ' + ((/\/pull\/(\d+)/.exec(n.url || '') || [])[1] || '') + ' out of the merge queue';
      case 'queued': return 'Put pull request ' + ((/\/pull\/(\d+)/.exec(n.url || '') || [])[1] || '') + ' in the merge queue';
      case 'refused': return 'orch said no: ' + cut(n.why, 140);
      case 'usage': return 'Usage said no: ' + cut(n.why, 140);
      case 'review': return 'Second opinion (' + (n.by || 'outside') + '): ' + plural((n.findings || []).length, 'finding');
      default: return '';
    }
  }
  function chip(x) {
    x = x || {};
    const href = safeHref(x.href);
    const c = el(href ? 'a' : 'span', 'chip' + (x.cls ? ' ' + x.cls : ''));
    if (href) { c.href = href; if (/^https?:/i.test(href)) { c.target = '_blank'; c.rel = 'noopener noreferrer'; } }
    if (x.icon) c.append(ic(x.icon, 12));
    c.append(el('span', '', x.label || ''));
    if (x.title) c.title = x.title;
    return c;
  }
  // a link to another page of the dashboard (same tab), drawn as a button
  function appLink(label, href, cls) {
    href = safeHref(href);
    if (!href) return null;
    const a = el('a', 'btn ' + (cls || 'ghost sm'), label); a.href = href;
    return a;
  }
  function noteRow(kind, icon) {
    const row = el('div', 'chat-note'); row.dataset.kind = kind;
    row.append(ic(icon, 16));
    const body = el('div', 'chat-note-body'); row.append(body);
    return [row, body];
  }
  function saidNo(n, o) {
    n = n || {}; o = o || {};
    const [row, body] = noteRow('refused', 'shield');
    const line = el('p', 'chat-note-line');
    line.append(el('strong', '', 'orch said no'));
    if (o.what) { line.append(' to '); line.append(el('code', '', o.what)); }
    line.append(': ' + (n.why || 'it gave no reason'));
    body.append(line);
    body.append(el('p', 'meta', o.next ? 'What the helper did instead: ' + o.next : 'The helper went on without it.'));
    return row;
  }
  function plan(items, o) {
    o = o || {}; items = (items || []).filter(i => i && typeof i === 'object');
    const done = items.filter(i => i.done).length;
    const box = el('section', 'chat-plan'); box.setAttribute('aria-label', 'The helper’s plan');
    const head = el('div', 'chat-plan-head');
    head.append(ic('list', 16), el('strong', '', o.title || 'The helper’s plan'), el('span', 'meta', done + ' of ' + items.length + ' done'));
    if (o.meta) head.append(el('span', 'meta chat-plan-when', o.meta));
    box.append(head);
    const ol = el('ol', 'chat-plan-list');
    for (const it of items) {
      const st = it.done ? 'done' : it.wont ? 'wont' : it.doing ? 'doing' : 'open';
      const li = el('li', 'chat-plan-step'); li.dataset.state = st;
      const mark = st === 'doing' ? el('span', 'spinner') : el('span', 'chat-plan-mark', st === 'done' ? '✓' : st === 'wont' ? '–' : '');
      mark.setAttribute('role', 'img');
      mark.setAttribute('aria-label', {done: 'done', wont: 'left out on purpose', doing: 'being done now', open: 'still to do'}[st]);
      li.append(mark, el('span', 'chat-plan-text', it.text || ''));
      const chips = (it.chips || []).filter(Boolean);
      if (chips.length) {
        const c = el('span', 'chat-plan-chips');
        chips.slice(0, 4).forEach(x => c.append(chip(x)));
        if (chips.length > 4) c.append(el('span', 'meta', '+' + (chips.length - 4)));
        li.append(c);
      }
      ol.append(li);
    }
    box.append(ol);
    return box;
  }
  function prCard(p) {
    p = p || {};
    const href = safeHref(p.url), num = p.number || (/\/(?:pull|issues)\/(\d+)/.exec(href || '') || [])[1] || '';
    const box = el('section', 'chat-pr'); box.setAttribute('aria-label', 'Pull request ' + num);
    const st = String(p.status || '').toLowerCase();
    box.dataset.state = p.merged || st === 'merged' ? 'merged' : st === 'closed' ? 'closed' : p.checks === 'Failed' || st === 'checks failed' ? 'failed' : 'open';
    const head = el('div', 'chat-pr-head');
    head.append(ic('pull', 16));
    const name = el(href ? 'a' : 'span', 'chat-pr-name', 'Pull request ' + num);
    if (href) { name.href = href; name.target = '_blank'; name.rel = 'noopener noreferrer'; }
    head.append(name);
    if (p.title) head.append(el('span', 'meta chat-pr-title', p.title));
    const acts = el('span', 'chat-pr-acts');
    if (href) acts.append(copyBtn('Copy link', href, 'Link'));
    head.append(acts);
    box.append(head);
    const rows = el('div', 'chat-pr-rows');
    const line = (label, value, cls) => { const r = el('div', 'chat-pr-row' + (cls ? ' ' + cls : '')); r.append(el('span', 'meta chat-pr-label', label), value); rows.append(r); return r; };
    const merged = p.merged || st === 'merged';
    // checks: the failing ones named and open (the add-on keeps their names only while the checks fail)
    const checks = p.checks || (st === 'checks failed' ? 'Failed' : st === 'checks running' ? 'Running' : st === 'ready to merge' ? 'Passed' : '');
    if (checks && !merged) {
      const v = el('span', 'chat-pr-value');
      if (checks === 'Running') v.append(el('span', 'spinner'), el('span', '', 'Running'));
      else v.append(el('span', checks === 'Failed' ? 'bad' : checks === 'Passed' ? 'good' : 'meta', checks === 'Failed' ? '✕ Failed' : checks === 'Passed' ? '✓ Passed' : checks));
      const r = line('Checks', v, checks === 'Failed' ? 'bad' : '');
      const bad = checks === 'Failed' ? (p.failed || []).filter(Boolean) : [];
      if (bad.length) { const ul = el('ul', 'chat-pr-failed'); bad.forEach(n => ul.append(el('li', 'bad', '✕ ' + n))); r.append(ul); }
    }
    if (merged) line('Merged', el('span', 'good chat-pr-value', '✓ Merged' + (p.mergedAt ? ' · ' + p.mergedAt : '')));
    else if (st === 'closed') line('State', el('span', 'meta chat-pr-value', 'Closed without merging'));
    else if (p.queued) line('Merge', el('span', 'chat-pr-value', 'In the merge queue · merges by itself once the checks pass'));
    else if (p.merge) line('Merge', el('span', 'chat-pr-value' + (/conflict|Blocked/.test(p.merge) ? ' warning' : ''), p.merge));
    if (p.waiting && !merged) line('Waiting', el('span', 'chat-pr-value', 'The helper waits for it' + (p.waitUntil ? ' until ' + p.waitUntil : '')));
    box.append(rows);
    return box;
  }
  function ticketChip(t) {
    t = t || {};
    return chip({label: t.key || t.id || 'ticket', icon: 'ticket', href: t.href, cls: 'ticket-chip', title: t.title ? (t.key ? t.key + ': ' : '') + t.title + (t.status ? ' · ' + t.status : '') : ''});
  }
  function ticketChange(n, c) {
    n = n || {};
    const [row, body] = noteRow('ticket', 'ticket');
    const line = el('p', 'chat-note-line');
    if (n.what === 'moved') line.append('Moved ', c || n.ticket || 'a ticket', ' to ' + (STATUS_WORD[String(n.to || '').toLowerCase()] || n.to || 'another column'));
    else if (n.what === 'answered') line.append('Answered a question on ', c || n.ticket || 'a ticket');
    else line.append('Made the ticket ', c || n.ticket || '', n.title ? ': ' + n.title : '');
    body.append(line);
    return row;
  }
  function handover(o) {
    o = o || {};
    const [row, body] = noteRow('handover', 'note');
    const line = el('p', 'chat-note-line');
    line.append('Handover written on ', o.chip || o.ticket || 'the ticket');
    if (typeof o.open === 'number') line.append(el('span', 'meta', ' · ' + (o.open ? plural(o.open, 'thing') + ' still open' : 'nothing left open')));
    body.append(line);
    const a = appLink('Open', o.href, 'ghost xs');
    if (a) row.append(a);
    return row;
  }
  const SEV = {high: ['High', 'failed'], medium: ['Medium', 'needs'], low: ['Low', '']};
  function secondOpinion(n) {
    n = n || {};
    const fs = (n.findings || []).filter(f => f && typeof f === 'object');
    const open = fs.filter(f => !f.fixed), fixed = fs.filter(f => f.fixed);
    const box = el('section', 'chat-review'); box.setAttribute('aria-label', 'Second opinion');
    const head = el('div', 'chat-review-head');
    head.append(ic('comment', 16), el('strong', '', 'Second opinion'), el('span', 'meta', (n.by ? 'by ' + n.by + ' · ' : '') + (open.length ? plural(open.length, 'open finding') : 'nothing open') + (fixed.length ? ' · ' + fixed.length + ' likely fixed' : '')));
    box.append(head);
    const order = {high: 0, medium: 1, low: 2};
    const item = f => { const li = el('li', 'chat-review-item'); const s = SEV[f.sev] || SEV.low; li.append(el('span', 'badge ' + s[1], s[0]), el('span', '', f.text || '')); return li; };
    if (open.length) { const ul = el('ul', 'chat-review-list'); open.slice().sort((a, b) => (order[a.sev] ?? 3) - (order[b.sev] ?? 3)).forEach(f => ul.append(item(f))); box.append(ul); }
    if (fixed.length) {
      const d = el('details', 'chat-review-fixed');
      const sum = el('summary', 'meta', plural(fixed.length, 'finding') + ' likely fixed: the helper changed the file it names after the review');
      d.append(sum);
      const ul = el('ul', 'chat-review-list'); fixed.forEach(f => ul.append(item(f))); d.append(ul);
      box.append(d);
    }
    return box;
  }
  // sets: [{label, before, after}] (a slider) or [{label, src}] (one picture per width)
  function compare(sets, o) {
    o = o || {}; sets = (sets || []).filter(x => x && (x.src || (x.before && x.after)));
    const box = el('figure', 'chat-compare');
    const head = el('figcaption', 'chat-compare-head');
    head.append(ic(sets.some(x => x.before) ? 'compare' : 'image', 16), el('strong', '', o.name || (sets.some(x => x.before) ? 'Before and after' : 'At ' + plural(sets.length, 'width'))));
    box.append(head);
    const stage = el('div', 'chat-compare-stage');
    let tabs = null;
    const show = i => {
      const x = sets[i];
      if (tabs) [...tabs.children].forEach((b, j) => b.setAttribute('aria-pressed', String(j === i)));
      stage.replaceChildren();
      if (x.before && x.after) {
        const pair = el('div', 'chat-compare-pair');
        const after = el('img', 'chat-compare-after'); after.alt = 'After: ' + (x.label || ''); const a = safeHref(x.after); if (a) after.src = a;
        const before = el('img', 'chat-compare-before'); before.alt = 'Before: ' + (x.label || ''); const b = safeHref(x.before); if (b) before.src = b;
        const range = el('input', 'chat-compare-range'); range.type = 'range'; range.min = '0'; range.max = '100'; range.value = '50';
        range.setAttribute('aria-label', 'Slide to compare before and after');
        const cut = () => pair.style.setProperty('--cut', range.value + '%');
        range.addEventListener('input', cut); cut();
        const labels = el('div', 'chat-compare-labels'); labels.append(el('span', 'chip', 'Before'), el('span', 'chip', 'After'));
        pair.append(after, before, labels);
        stage.append(pair, range);
      } else {
        const img = el('img', 'chat-compare-one'); img.alt = x.label || ''; const src = safeHref(x.src); if (src) img.src = src;
        stage.append(img);
      }
    };
    if (sets.length > 1) {
      tabs = el('div', 'segmented chat-compare-tabs'); tabs.setAttribute('role', 'group'); tabs.setAttribute('aria-label', 'Width');
      sets.forEach((x, i) => { const b = button(x.label || String(i + 1), 'seg', () => show(i)); tabs.append(b); });
      box.append(tabs);
    }
    box.append(stage);
    if (sets.length) show(0);
    return box;
  }
  function forYou(o) {
    o = o || {};
    const box = el('section', 'chat-foryou'); box.setAttribute('aria-label', 'For you');
    const head = el('div', 'chat-foryou-head');
    head.append(el('span', 'badge needs', 'For you'), el('strong', '', o.title || ''));
    box.append(head);
    if (o.text) box.append(el('p', 'chat-foryou-text', o.text));
    const acts = el('div', 'chat-foryou-acts');
    for (const a of o.actions || []) {
      const n = a.href ? appLink(a.label, a.href, a.cls || 'outline sm') : button(a.label, a.cls || 'outline sm', a.onClick);
      if (n) { if (a.key) n.dataset.key = a.key; acts.append(n); }
    }
    if (acts.children.length) box.append(acts);
    return box;
  }
  function service(row, o) {
    row = row || {}; o = o || {};
    const failing = row.state === 'failing';
    const box = el('section', 'chat-service'); box.dataset.state = failing ? 'failing' : 'stopped';
    const head = el('div', 'chat-service-head');
    head.append(ic('power', 16), el('strong', '', (row.name || row.id || 'A service') + (failing ? ' keeps stopping' : ' stopped')));
    box.append(head);
    const why = (row.question && row.question.text) || (row.health && row.health.text) || '';
    if (why) box.append(el('p', 'meta chat-service-why', why));
    const acts = el('div', 'chat-service-acts');
    if (o.onStart) { const b = button('Start again', 'outline sm', () => o.onStart(b)); b.dataset.key = 'chat-service-start-' + (row.id || ''); acts.append(b); }
    const open = appLink('Open Services', o.href, 'ghost sm');
    if (open) acts.append(open);
    box.append(acts);
    return box;
  }

  // ORCH-7008: a finished ticket's review card inside its chat. o: {label ('Result · today 14:10'), title, text, got:
  // [{text, note, state: ok | fail | missing}] (GOT_SHOWN stand on the card, a line counts the rest), shots: [{label, src,
  // type: img | page | pdf | file}] (the first one is the picture, a click opens them all in UI.reviewViewer), left: {tone:
  // warn | bad, title, text}, then (what Done does when it does more than finish), blocked (why Done is off), done, open (link
  // to the whole card), id, state: '' | later (one line, still waiting) | saving (Done was pressed, Undo still works) |
  // done (finished, with Open again)}, o.onDone / o.onLater / o.onShow / o.onAgain. No filled button: the chat's page keeps its one for the question above the box.
  const GOT_SHOWN = 3;
  function chatResult(o) {
    o = o || {};
    const key = k => 'chat-result-' + k + (o.id ? '-' + o.id : '');
    const box = el('section', 'chat-result'); box.setAttribute('aria-label', 'Result: ' + (o.title || '')); box.dataset.key = key('card');
    const act = (label, cls, name, fn) => { const b = button(label, cls, fn); b.dataset.key = key(name); return b; };
    if (o.state === 'later' || o.state === 'saving' || o.state === 'done') {
      box.dataset.state = o.state;
      const line = el('div', 'chat-result-line'), words = el('span', 'chat-result-words');
      words.append(el('strong', '', o.title || 'Result'), el('span', 'meta', o.state === 'later' ? 'Later. It still waits for you.' : 'Done'));
      line.append(ic(o.state === 'later' ? 'clock' : 'check', 16), words);
      if (o.state === 'later' && o.onShow) line.append(act('Show', 'outline sm', 'show', o.onShow));
      if (o.state === 'done' && o.onAgain) { const b = act('Open again', 'ghost sm', 'again', o.onAgain); b.setAttribute('aria-label', 'Open again: ' + (o.title || '')); line.append(b); }
      box.append(line);
      return box;
    }
    const body = el('div', 'chat-result-body'), shots = (o.shots || []).filter(x => x && x.src && x.label);
    if (shots.length) {
      const first = shots[0], pic = el('button', 'chat-result-pic'); pic.type = 'button'; pic.dataset.key = key('pic');
      pic.setAttribute('aria-label', 'Open ' + first.label + ' large' + (shots.length > 1 ? ' (' + (shots.length - 1) + ' more)' : ''));
      if (first.type === 'img') { const im = el('img'); im.src = first.src; im.alt = ''; im.loading = 'lazy'; im.decoding = 'async'; pic.append(im); }
      else pic.append(ic('file', 24));
      if (shots.length > 1) { const n = el('span', 'chat-result-n', '+' + (shots.length - 1)); n.setAttribute('aria-hidden', 'true'); pic.append(n); }
      pic.addEventListener('click', () => UI.reviewViewer && UI.reviewViewer(shots.map(x => ({label: x.label, src: x.src, open: x.src,
        preview: {type: ['img', 'page', 'pdf'].includes(x.type) ? x.type : 'file'}})), 0, {title: o.title || 'Result', opener: pic}));
      body.append(pic);
    }
    const main = el('div', 'chat-result-main');
    main.append(el('span', 'meta', o.label || 'Result'), el('strong', 'chat-result-title', o.title || 'Result'));
    if (o.text) main.append(el('span', 'chat-result-text chat-result-clamp', o.text));
    body.append(main); box.append(body);
    const got = (o.got || []).filter(x => x && x.text);
    if (got.length) {
      const ul = el('ul', 'chat-result-got'); ul.setAttribute('aria-label', 'What you got');
      for (const g of got.slice(0, GOT_SHOWN)) {
        const st = g.state === 'fail' || g.state === 'missing' ? g.state : 'ok', li = el('li'), words = el('span', 'chat-result-words'); li.dataset.state = st;
        const mark = el('span', 'chat-result-mark', st === 'ok' ? '✓' : st === 'fail' ? '✕' : '–');
        mark.setAttribute('role', 'img'); mark.setAttribute('aria-label', {ok: 'done', fail: 'failed', missing: 'no evidence yet'}[st]);
        words.append(el('span', 'chat-result-clamp', g.text)); if (g.note) words.append(el('span', 'meta chat-result-clamp', g.note));
        li.append(mark, words); ul.append(li);
      }
      if (got.length > GOT_SHOWN) ul.append(el('li', 'meta', 'and ' + (got.length - GOT_SHOWN) + ' more'));
      box.append(ul);
    }
    if (o.left && o.left.title) {
      const s = el('div', 'swipe-left open' + (o.left.tone === 'bad' ? ' bad' : '')), x = el('span', 'swipe-left-text');
      x.append(el('strong', '', o.left.title)); if (o.left.text) x.append(el('span', '', o.left.text));
      s.append(ic('target', 16), x); box.append(s);
    }
    const note = o.blocked || (o.then ? (o.done || 'Done') + ': ' + o.then : '');
    if (note) box.append(el('span', 'meta chat-result-then', note));
    const foot = el('div', 'chat-result-acts'), open = appLink('Open in Review', o.open, 'ghost sm');
    if (open) { open.dataset.key = key('open'); foot.append(open); }
    const end = el('span', 'chat-result-end');
    if (o.onLater) end.append(act('Later', 'ghost sm', 'later', o.onLater));
    if (o.onDone && !o.blocked) { const b = act(o.done || 'Done', 'outline sm', 'done', o.onDone); b.prepend(ic('check', 16)); end.append(b); }
    foot.append(end); box.append(foot);
    return box;
  }

  // ORCH-7038 (draft H of ORCH-7008): the cards you decide on or look at, inside a ticket's chat. One frame for every kind:
  // the top line (kind, what it holds up, when), one sentence, the thing itself small, its answers; answered it is one line.
  // o: {id, kind: question | choice | ideas | before_after | changed_words | pictures | document | numbers, family: decide |
  //   look, label ('Question'), holds, when, title, text, facts: [str], then, thenWord, open (link to the whole card), state, ...}
  //   state '': open. 'line': an older one, its question with Show (o.onShow). 'later': put off, with Show. 'saving': answered,
  //   Undo still works. 'done': o.did with o.again ({label: 'Change' | 'Open again', onClick}).
  //   thing: answers [{id, label, note, suggested, src, page}] (o.onAnswer(id); all with a src = a picture each), pair
  //   [{label, src, page, text}], changes [{from, to}], shots [{label, src, type}] with shotsTotal, doc {heading, lines, size,
  //   preview}, chart {bars: [{label, value}], unit}, table {cols, rows}, rows [{name, text}] (one answer for several questions),
  //   ideas [str] with ideaWords [[str]] and sorted {n: word} (o.onSort(n, word), o.onSave()).
  //   o.onOk / o.okWord and o.onNo / o.noWord (Use it, Keep the old one; Done), o.onLater, o.onWrite(text) with o.draft,
  //   o.onDraft(text) and o.writing, o.onDiscard, o.onBack (a changed mind: Keep my answer), o.quiet (an older card: the chat has one filled button, the newest card's). o.keyOf(name) names its buttons.
  const IDEAS_SHOWN = 3, PICS_SHOWN = 3, CHANGES_SHOWN = 2, FACTS_SHOWN = 2, BARS_SHOWN = 6, LINES_SHOWN = 3, ROWS_SHOWN = 4;
  const IDEA_WORDS = ['Keep', 'Later', 'No'];
  function chatCard(o) {
    o = o || {};
    const key = o.keyOf || (k => 'asked-card-' + k + (o.id ? '-' + o.id : ''));
    const box = el('section', 'chat-result asked-card'); box.dataset.key = key('card'); box.dataset.kind = o.kind || 'question';
    box.dataset.family = ['look', 'only', 'needs'].includes(o.family) ? o.family : 'decide'; box.setAttribute('aria-label', (o.label || 'Question') + ': ' + (o.title || ''));
    const act = (label, cls, name, fn) => { const b = button(label, cls, fn); b.dataset.key = key(name); return b; };
    const stay = (list, b) => { const on = document.activeElement === b; b.remove(); if (on) { list.tabIndex = -1; list.focus(); } };  // the keyboard stays where the rest came
    const more = n => el('p', 'meta', n + ' more'), fill = on => (!on ? 'outline' : o.quiet ? 'outline suggested' : 'primary') + ' sm';
    if (o.state) {
      box.dataset.state = o.state;
      const line = el('div', 'chat-result-line'), words = el('span', 'chat-result-words'), done = o.state === 'saving' || o.state === 'done';
      if (done) words.append(el('span', 'asked-card-did', o.did || 'Done'), el('span', 'meta chat-result-clamp', [o.title, o.when].filter(Boolean).join(' · ')));
      else words.append(el('strong', 'chat-result-clamp', o.title || 'Question'), el('span', 'meta', (o.label || 'Question') + (o.state === 'later' ? ' · Later. It still waits for you.' : ' · waits for you')));
      if (done) line.append(ic('check', 16)); else if (o.state === 'later') line.append(ic('clock', 16)); else line.append(el('span', 'asked-card-dot'));
      line.append(words);
      if (!done && o.onShow) line.append(act('Show', 'outline sm', 'show', o.onShow));
      if (o.state === 'done' && o.again) { const b = act(o.again.label, 'ghost sm', 'again', o.again.onClick); b.setAttribute('aria-label', o.again.label + ': ' + (o.title || '')); line.append(b); }
      box.append(line);
      return box;
    }
    const top = el('p', 'asked-card-top meta');
    if (o.family !== 'look') top.append(el('span', 'asked-card-dot'));
    top.append(el('strong', '', o.label || 'Question'), document.createTextNode([o.holds, o.when].filter(Boolean).map(x => ' · ' + x).join('')));
    box.append(top, el('strong', 'chat-result-title', o.title || ''));
    if (o.text) box.append(el('span', 'chat-result-text chat-result-clamp', o.text));
    const facts = (o.facts || []).filter(Boolean);
    if (facts.length) { const f = el('div', 'asked-card-facts'); facts.slice(0, FACTS_SHOWN).forEach(x => f.append(el('span', '', x))); if (facts.length > FACTS_SHOWN) f.append(more(facts.length - FACTS_SHOWN)); box.append(f); }
    const rows = (o.rows || []).filter(r => r && (r.name || r.text));
    if (rows.length) {
      const ul = el('ul', 'asked-card-rows');
      const row = r => { const li = el('li'); if (r.name) li.append(el('strong', '', r.name)); if (r.text) li.append(el('span', 'meta', r.text)); return li; };
      // one answer goes to all of them, so the hidden ones are one click away
      rows.slice(0, ROWS_SHOWN).forEach(r => ul.append(row(r))); box.append(ul);
      if (rows.length > ROWS_SHOWN) { const b = act('Show all ' + rows.length, 'ghost sm', 'rows', () => { rows.slice(ROWS_SHOWN).forEach(r => ul.append(row(r))); stay(ul, b); }); b.classList.add('asked-card-more'); box.append(b); }
    }

    // ---- the thing, small; a click opens it large
    const large = (list, i, opener) => UI.reviewViewer && UI.reviewViewer(list, i, {title: o.title, opener});
    const thumb = (x, list, i, name) => {  // a picture or a page, in a button that opens it large
      const b = el('button', 'asked-card-pic'); b.type = 'button'; b.dataset.key = key(name + '-' + i); b.setAttribute('aria-label', 'Open ' + x.label + ' large');
      b.append(face(x)); b.addEventListener('click', () => large(list.map(y => ({label: y.label, src: y.src, open: y.src, preview: {type: y.page ? 'page' : y.type || 'img'}})), i, b));
      return b;
    };
    const face = x => {
      if (x.page) { const f = el('iframe'); f.src = x.src; f.title = x.label || ''; f.setAttribute('sandbox', ''); f.tabIndex = -1; f.loading = 'lazy'; return f; }
      if (x.type && x.type !== 'img') return ic('file', 24);
      const im = el('img'); im.src = x.src; im.alt = ''; im.loading = 'lazy'; im.decoding = 'async'; return im;
    };
    const pair = (o.pair || []).filter(Boolean);
    if (pair.length === 2) {
      const g = el('div', 'asked-card-pair'), list = pair.filter(x => x.src);
      pair.forEach(x => { const f = el('figure'); f.append(x.src ? thumb(x, list, list.indexOf(x), 'pair') : el('p', 'asked-card-said', x.text || ''), el('figcaption', 'meta', x.label)); g.append(f); });
      box.append(g); if (o.pairNote) box.append(el('p', 'chat-result-text', o.pairNote));
    }
    const changes = (o.changes || []).filter(x => x && (x.from || x.to));
    if (changes.length) {
      const g = el('div', 'asked-card-changes');
      const one = x => { const p = el('p'); if (x.from) p.append(el('del', '', x.from)); if (x.to) p.append(el('ins', '', x.to)); return p; };
      changes.slice(0, CHANGES_SHOWN).forEach(x => g.append(one(x))); box.append(g);
      if (changes.length > CHANGES_SHOWN) { const b = act('Show all ' + changes.length + ' changes', 'ghost sm', 'changes', () => { changes.slice(CHANGES_SHOWN).forEach(x => g.append(one(x))); stay(g, b); }); b.classList.add('asked-card-more'); box.append(b); }
    }
    const shots = (o.shots || []).filter(x => x && x.src);
    if (shots.length) {
      const g = el('div', 'asked-card-pics'), total = Math.max(o.shotsTotal || 0, shots.length); g.dataset.n = String(Math.min(shots.length, PICS_SHOWN));
      shots.slice(0, PICS_SHOWN).forEach((x, i) => { const b = thumb(x, shots, i, 'pic');
        if (i === PICS_SHOWN - 1 && total > PICS_SHOWN) { b.append(el('span', 'chat-result-n', '+' + (total - PICS_SHOWN))); b.setAttribute('aria-label', 'Open ' + x.label + ' large (' + (total - PICS_SHOWN) + ' more)'); }
        g.append(b); });
      box.append(g);
    }
    if (o.doc) {
      const b = el('button', 'asked-card-doc'); b.type = 'button'; b.dataset.key = key('doc');
      if (o.doc.heading) b.append(el('strong', '', o.doc.heading));
      const t = el('span', 'asked-card-lines', (o.doc.lines || []).slice(0, LINES_SHOWN).join(' ')); b.append(t);
      b.append(el('span', 'meta', [o.doc.size, 'Read it all'].filter(Boolean).join(' · ')));
      b.addEventListener('click', () => large([{label: o.doc.heading || o.title, preview: o.doc.preview}], 0, b)); box.append(b);
    }
    const bars = o.chart && Array.isArray(o.chart.bars) ? o.chart.bars : [];
    if (bars.length && UI.docBox) { const d = UI.docBox({chart: {...o.chart, bars: bars.slice(0, BARS_SHOWN)}}); d.classList.add('asked-card-chart'); box.append(d); }
    if (o.table && Array.isArray(o.table.rows) && o.table.rows.length) {
      const w = el('div', 'asked-card-table'), t = el('table', 'mini-table'), hr = el('tr'), th = el('thead'), tb = el('tbody');
      (o.table.cols || []).forEach(c => hr.append(el('th', '', c))); th.append(hr);
      o.table.rows.slice(0, ROWS_SHOWN).forEach(r => { const tr = el('tr'); r.forEach(c => tr.append(el('td', '', c))); tb.append(tr); });
      t.append(th, tb); w.append(t); w.tabIndex = 0; w.setAttribute('role', 'region'); w.setAttribute('aria-label', 'The first rows'); box.append(w);
    }
    if (o.all && (bars.length > BARS_SHOWN || (o.table && o.table.rows.length > ROWS_SHOWN))) {
      const n = o.table ? o.table.rows.length + ' rows' : bars.length + ' values', b = act('Show all ' + n, 'ghost sm', 'all', () => large([{label: o.title, preview: o.all}], 0, b)); b.classList.add('asked-card-more'); box.append(b);
    }

    // ---- its answers
    const answers = (o.answers || []).filter(a => a && a.label), pics = answers.length > 1 && answers.every(a => a.src);
    const acts = el('div', 'chat-result-acts');
    if (pics) {
      const g = el('div', 'asked-card-opts'); g.setAttribute('role', 'group'); g.setAttribute('aria-label', o.title || 'Answers');
      answers.forEach((a, i) => {
        const f = el('div', 'asked-card-opt'); if (a.suggested) f.dataset.suggested = '';
        const use = act(a.button || a.label, fill(a.suggested), 'option-' + i, () => o.onAnswer && o.onAnswer(a.id));
        const words = el('span', 'asked-card-opt-words'); words.append(el('strong', '', a.label)); if (a.note || a.suggested) words.append(el('span', 'meta', [a.note, a.suggested ? 'suggested' : ''].filter(Boolean).join(' · ')));
        f.append(thumb(a, answers, i, 'option-pic'), words, use); g.append(f);
      });
      box.append(g);
    } else answers.forEach((a, i) => {
      const b = act(a.label, fill(a.suggested), 'option-' + i, () => o.onAnswer && o.onAnswer(a.id));
      if (a.suggested) b.append(el('span', 'asked-card-sug', 'suggested')); if (a.note) b.title = a.note; acts.append(b);
    });
    if (o.why) box.append(el('p', 'meta', o.why));
    const ideas = (o.ideas || []).filter(Boolean);
    if (ideas.length) {
      const all = o.sorting || ideas.length <= IDEAS_SHOWN, ol = el('ol', 'asked-card-ideas'), sorted = o.sorted || {}, n = Object.keys(sorted).length;
      ideas.slice(0, all ? ideas.length : IDEAS_SHOWN).forEach((x, i) => {
        const li = el('li'), words = (o.ideaWords && o.ideaWords[i]) || IDEA_WORDS; li.append(el('span', 'asked-card-idea', x));
        if (all) { const seg = el('div', 'segmented'); seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', x);
          words.forEach((w, k) => { const b = act(w, 'sm', 'idea-' + (i + 1) + '-' + k, () => o.onSort && o.onSort(i + 1, w)); b.setAttribute('aria-pressed', String(sorted[i + 1] === w)); seg.append(b); }); li.append(seg); }
        ol.append(li);
      });
      box.append(ol);
      if (!all) { box.append(more(ideas.length - IDEAS_SHOWN)); acts.append(act('Sort all ' + ideas.length, 'outline sm', 'sort', o.onSorting)); }
      else { const left = ideas.length - n, b = act(!n || !left ? 'Save' : 'Save, ' + left + (o.ideaWords ? ' not answered' : ' left for later'), fill(true), 'save', o.onSave); b.disabled = !n; acts.append(b); if (!n) acts.append(el('span', 'meta', 'Sort one first.')); }
    }
    if (o.then) box.append(el('p', 'meta chat-result-then', (o.thenWord ? o.thenWord + ': ' : '') + o.then));
    const look = o.family === 'look', quiet = el('div', 'chat-result-acts asked-card-quiet'), link = appLink('Open in Review', o.open, 'ghost sm');
    if (link) link.dataset.key = key('open');
    if (!look) {
      const pick = (word, name, fn) => { const on = o.suggest === name, b = act(word, fill(on), name, fn); if (on) b.append(el('span', 'asked-card-sug', 'suggested')); acts.append(b); };
      if (o.onOk) pick(o.okWord || 'Use it', 'ok', o.onOk);
      if (o.onNo) pick(o.noWord || 'Keep the old one', 'no', o.onNo);
    } else if (link) acts.append(link);
    let line = null, write = null;
    if (o.onWrite) {
      const input = el('input', 'input'), send = act('Send', 'outline sm', 'send', () => o.onWrite(input.value));
      line = el('div', 'live-ask-line');
      input.type = 'text'; input.value = o.draft || ''; input.placeholder = 'Write an answer'; input.setAttribute('aria-label', 'Your answer'); input.dataset.key = key('text');
      input.addEventListener('input', () => o.onDraft && o.onDraft(input.value)); input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.isComposing) o.onWrite(input.value); });
      line.append(input, send); line.hidden = !!(answers.length || ideas.length || o.onOk) && !o.writing && !o.draft;
      if (line.hidden) write = act('Write an answer', 'ghost sm', 'write', () => { line.hidden = false; write.remove(); if (o.onWriting) o.onWriting(); input.focus(); });
    }
    const discard = o.onDiscard ? act('Discard', 'ghost sm', 'discard', o.onDiscard) : null; if (discard) discard.title = 'It no longer matters: close it without an answer';
    const later = o.onLater ? act('Later', 'ghost sm', 'later', o.onLater) : null, back = o.onBack ? act('Keep my answer', 'ghost sm', 'back', o.onBack) : null;
    if (look) {  // Later and Done at the end, quiet: a look is not an act
      const end = el('span', 'chat-result-end'), ok = o.onOk ? act(o.okWord || 'Done', 'outline sm', 'done', o.onOk) : null; if (ok) ok.prepend(ic('check', 16));
      [write, discard].filter(Boolean).forEach(x => acts.append(x)); [later, back, ok].filter(Boolean).forEach(x => end.append(x)); acts.append(end);
    } else [write, later, discard, back, link].filter(Boolean).forEach(x => quiet.append(x));
    if (acts.children.length) box.append(acts);
    if (line) box.append(line);
    if (quiet.children.length) box.append(quiet);
    return box;
  }

  // ORCH-7039 (draft H of ORCH-7008): the cards beside deciding and looking, inside a ticket's chat.
  // o: {id, kind: live | run | try | hands | blocked, family: only (its own surface, a lock) | needs (no card around it: the
  //   helper talks), label, holds, when, title, text, state and did as UI.chatCard, busy (what happens now: every button is
  //   off), error, output (what a failed command printed), open (link to the whole card), onShow, onLater,
  //   facts [{name, text, command}], status {tone, text}, notes [str], rows [str] with rowsName, links [{label, url}], then}
  //   the act: act {label, icon, say}, onArm; armed: the one plain step shows above that button, o.step with Not yet (onDisarm) and
  //   o.now (onNow). On a folded line (state done) the same act is Undo. noWord, onNo: the other answer, quiet.
  //   ways [{label, suggested, onClick}] and onSay(button) (write what to try). steps [str] with ticked (Set), onTick(i, on), okWord,
  //   onOk; asking: what went wrong, in words (draft, onDraft, onWrite). node: a part the page made (a command with its terminal).
  function chatAct(o) {
    o = o || {};
    const key = k => 'asked-card-' + k + (o.id ? '-' + o.id : ''), only = o.family === 'only', busy = !!o.busy;
    const act = (label, cls, name, fn) => { const b = button(label, cls, fn); b.dataset.key = key(name); if (busy) b.disabled = true; return b; };
    const step = () => {
      const s = el('div', 'asked-card-step'), p = el('p', '', o.step || ''), g = el('span', 'asked-card-step-acts'), now = act(o.now || 'Yes', 'outline sm', 'now', o.onNow);
      p.setAttribute('role', 'status'); if (o.act.icon) now.prepend(ic(o.act.icon, 16));
      g.append(act('Not yet', 'outline sm', 'not-yet', o.onDisarm), now); s.append(p, g); return s;
    };
    const waits = () => { const p = el('p', 'asked-card-busy'); p.setAttribute('role', 'status'); p.append(el('span', 'spinner'), el('span', '', o.busy)); return p; };
    const wrong = () => { const p = el('p', 'asked-card-error', o.error); p.setAttribute('role', 'alert'); return p; };
    if (o.state) {
      const line = UI.chatCard(o);
      if (o.state === 'done' && o.act) {
        const b = act(o.act.label, 'ghost sm', 'act', o.onArm); b.setAttribute('aria-label', o.act.say || o.act.label); if (o.armed) b.disabled = true;
        line.children[0].append(b);
        if (busy) line.append(waits()); else if (o.armed) line.prepend(step());
        if (o.error && !busy) line.append(wrong());
      }
      return line;
    }
    const box = el('section', 'chat-result asked-card'); box.dataset.key = key('card'); box.dataset.kind = o.kind || 'live'; box.dataset.family = only ? 'only' : 'needs';
    box.setAttribute('aria-label', (o.label || '') + ': ' + (o.title || '')); if (busy) box.setAttribute('aria-busy', 'true');
    const top = el('p', 'asked-card-top meta');
    if (only) { const l = el('span', 'asked-card-lock'); l.append(ic('lock', 12)); top.append(l); } else top.append(el('span', 'asked-card-dot'));
    top.append(el('strong', '', o.label || ''), document.createTextNode([o.holds, o.when].filter(Boolean).map(x => ' \u00b7 ' + x).join('')));
    box.append(top, el('strong', 'chat-result-title', o.title || ''));
    if (o.text) box.append(el('p', 'chat-result-text', o.text));
    if (o.status && o.status.text) { const p = el('p', 'asked-card-status'); p.dataset.tone = o.status.tone || ''; p.append(ic(o.status.tone === 'done' ? 'check' : o.status.tone === 'failed' ? 'alert' : 'clock', 16), el('span', '', o.status.text)); box.append(p); }
    (o.notes || []).filter(Boolean).forEach(x => box.append(el('p', 'meta', x)));
    const rows = (o.rows || []).filter(Boolean);
    if (rows.length) {
      const ul = el('ul', 'asked-card-rows'); if (o.rowsName) box.append(el('p', 'meta', o.rowsName));
      rows.slice(0, ROWS_SHOWN).forEach(x => ul.append(el('li', '', x))); box.append(ul);
      if (rows.length > ROWS_SHOWN) { const b = act('Show all ' + rows.length, 'ghost sm', 'rows', () => { rows.slice(ROWS_SHOWN).forEach(x => ul.append(el('li', '', x))); b.remove(); ul.tabIndex = -1; ul.focus(); }); b.classList.add('asked-card-more'); box.append(b); }
    }
    const facts = (o.facts || []).filter(f => f && (f.text || f.command));
    if (facts.length) { const dl = el('dl', 'asked-card-kv'); facts.forEach(f => { const d = el('div'), dd = el('dd'); if (f.text) dd.append(el('span', '', f.text)); if (f.command) dd.append(el('code', 'run-code', f.command)); d.append(el('dt', 'meta', f.name), dd); dl.append(d); }); box.append(dl); }
    const steps = (o.steps || []).filter(Boolean);
    if (steps.length) {
      const ol = el('ol', 'asked-card-ticks');
      steps.forEach((x, i) => { const li = el('li'), l = el('label', 'asked-card-tick'), c = el('input'); c.type = 'checkbox'; c.checked = !!(o.ticked && o.ticked.has(i)); c.dataset.key = key('tick-' + i); if (busy) c.disabled = true;
        c.addEventListener('change', () => o.onTick && o.onTick(i, c.checked)); l.append(c, el('span', '', x)); li.append(l); ol.append(li); });
      box.append(ol);
    }
    if (o.node) box.append(o.node);
    if (o.then) box.append(el('p', 'meta chat-result-then', o.then));
    if (o.error && !busy) box.append(wrong());
    if (o.output && !busy) box.append(el('pre', 'code-block asked-card-out', o.output));

    const acts = el('div', 'chat-result-acts'), quiet = el('div', 'chat-result-acts asked-card-quiet');
    if (busy) box.append(waits());
    if (o.act) {
      if (o.armed && !busy) box.append(step());
      const b = act(o.act.label, 'outline sm', 'act', o.onArm); if (o.act.icon) b.prepend(ic(o.act.icon, 16)); if (o.armed) b.disabled = true;
      acts.append(b); if (o.onLater) acts.append(act('Later', 'outline sm', 'later', o.onLater));
      if (o.onNo) quiet.append(act(o.noWord || 'Don\u2019t do it', 'ghost sm', 'no', o.onNo));
    } else {
      (o.ways || []).forEach((w, i) => { const b = act(w.label, 'outline sm' + (w.suggested ? ' suggested' : ''), 'way-' + i, w.onClick); if (w.suggested) b.append(el('span', 'asked-card-sug', 'suggested')); acts.append(b); });
      if (o.onOk) acts.append(act(o.okWord || 'It works', 'outline sm', 'ok', o.onOk));
      if (o.onNo) { const b = act(o.noWord || 'It does not work', 'outline sm', 'no', o.onNo); b.setAttribute('aria-expanded', String(!!o.asking)); acts.append(b); }
      if (o.onSay) { const b = act('Say what to try', 'ghost sm', 'say', () => o.onSay(b)); acts.append(b); }
      if (o.onLater) quiet.append(act('Later', 'ghost sm', 'later', o.onLater));
    }
    if (acts.children.length) box.append(acts);
    if (o.asking && o.onWrite) {
      const line = el('div', 'live-ask-line'), input = el('input', 'input'); input.type = 'text'; input.value = o.draft || ''; input.placeholder = 'What went wrong?'; input.setAttribute('aria-label', 'What went wrong'); input.dataset.key = key('text');
      input.addEventListener('input', () => o.onDraft && o.onDraft(input.value)); input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.isComposing) o.onWrite(input.value); });
      line.append(input, act('Send', 'outline sm', 'send', () => o.onWrite(input.value))); box.append(line);
    }
    if (o.onBack) quiet.append(act('Keep my answer', 'ghost sm', 'back', o.onBack));
    (o.links || []).forEach((l, i) => { const a = appLink(l.label, l.url, 'ghost sm'); if (a) { a.dataset.key = key('link-' + i); if (/^https?:/.test(l.url)) { a.target = '_blank'; a.rel = 'noopener noreferrer'; } quiet.append(a); } });
    const link = appLink('Open in Review', o.open, 'ghost sm'); if (link) { link.dataset.key = key('open'); quiet.append(link); }
    if (quiet.children.length) box.append(quiet);
    return box;
  }

  // ORCH-7040 (draft H of ORCH-7008): one line under the message you wrote in a ticket's chat: what happens with it.
  // o: {id, text, busy (a helper is at it), acts [{key, label, say (what it does, in full), off, onClick}]}
  function chatSaid(o) {
    o = o || {};
    const p = el('div', 'chat-said'), words = el('span', '', o.text || ''); p.dataset.key = 'chat-said-' + (o.id || '');
    words.setAttribute('role', 'status'); if (o.busy) p.append(el('span', 'spinner')); p.append(words);
    (o.acts || []).forEach(a => { const b = button(a.label, 'ghost xs', a.onClick); b.dataset.key = 'chat-said-' + a.key; if (a.say) b.title = a.say; if (a.off) b.disabled = true; p.append(b); });
    return p;
  }

  result.TYPES = TYPES; result.kindOf = kindOf; result.LIMIT = LIMIT; result.parseRows = parseRows;
  result.gist = gist; result.safeHref = safeHref;
  UI.result = result; UI.resultOverlay = resultOverlay;
  UI.resultRow = resultRow; UI.resultStrip = resultStrip; UI.activity = activity;
  UI.noteWords = noteWords; UI.saidNo = saidNo; UI.plan = plan; UI.prCard = prCard; UI.ticketChip = ticketChip;
  UI.ticketChange = ticketChange; UI.handover = handover; UI.secondOpinion = secondOpinion; UI.compare = compare; UI.forYou = forYou;
  UI.service = service; UI.chatResult = chatResult; UI.chatCard = chatCard; UI.chatAct = chatAct; UI.chatSaid = chatSaid;
})();
