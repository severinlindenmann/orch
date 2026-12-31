/* The shared file viewer: one wide dialog for every kind of ticket file (picture, PDF, web page, table, spreadsheet,
   note, code, notebook, text or log, sound, video, archive). × Close and Esc close it (a click beside it does nothing, O-02); ← → move between the
   files of the list; Open in new tab, Download and Copy link are always there. Text is only ever added with
   textContent, a web page only inside a sandboxed frame. */
(() => {
  'use strict';
  const EXT = {
    image: /^(png|jpe?g|gif|webp|svg)$/, pdf: /^pdf$/, page: /^html?$/, table: /^(csv|tsv)$/, xlsx: /^xlsx$/,
    md: /^(md|markdown)$/, code: /^(json|jsonl|py|js|ts|css|xml|ya?ml|toml|ini|sh|sql|cfg|conf)$/, text: /^(txt|log)$/,
    audio: /^(m4a|aac|mp3|wav|caf|ogg|oga)$/, video: /^(mp4|webm|mov|m4v|ogv)$/, zip: /^zip$/, notebook: /^ipynb$/
  };
  const extOf = name => (/\.([^./]+)$/.exec(String(name || ''))?.[1] || '').toLowerCase();
  const kindOf = name => Object.keys(EXT).find(k => EXT[k].test(extOf(name))) || 'other';
  const WORD = {image:'Picture', pdf:'PDF', page:'Website', table:'Table', xlsx:'Spreadsheet', md:'Note', code:'Code', text:'Text',
    audio:'Sound', video:'Video', zip:'Archive', notebook:'Notebook', other:'File'};
  // ORCH-524: the file's time and size go in the link, so the browser keeps the file and never asks again (the
  // server says so for a link with `v`); a new version of the file has another time or size and so a new link.
  const stampOf = f => [f?.mtime || '', Number.isFinite(f?.size) && f.size >= 0 ? String(f.size) : ''].filter(Boolean).join('~').slice(0, 64);
  const urlOf = (f, dl) => '/api/file?t=' + encodeURIComponent(f.tid) + '&k=' + encodeURIComponent(f.kind) + '&n=' + encodeURIComponent(f.name)
    + (dl ? '&dl=1' : stampOf(f) ? '&v=' + encodeURIComponent(stampOf(f)) : '');
  const pageUrl = f => '/view/' + encodeURIComponent(f.tid) + '/' + encodeURIComponent(f.kind) + '/' + f.name.split('/').map(encodeURIComponent).join('/');
  const infoUrl = (f, sheet = 0) => '/api/file-info?t=' + encodeURIComponent(f.tid) + '&k=' + encodeURIComponent(f.kind) + '&n=' + encodeURIComponent(f.name) + '&s=' + sheet;
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const btn = (label, cls, click, attrs = {}) => {
    const b = el('button', 'btn ' + cls, label); b.type = 'button'; b.onclick = click;
    for (const [k, v] of Object.entries(attrs)) b.setAttribute(k, v);
    return b;
  };
  const sizeText = n => n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
  const num = n => Number(n).toLocaleString('en-US');

  // ---- text helpers
  async function fetchText(url) {
    const r = await fetch(url);
    if (r.status === 413) throw Object.assign(new Error('large'), {large:true});
    if (!r.ok) throw new Error('no');
    return window.UI?.textOf ? window.UI.textOf(await r.arrayBuffer()) : r.text();
  }
  async function fetchJson(url) {
    const r = await fetch(url);
    if (r.status === 413) throw Object.assign(new Error('large'), {large:true});
    if (!r.ok) throw new Error('no');
    return r.json();
  }
  function highlight(text, lang) {
    // One pass over the line: comment, string, number, keyword. Returns spans (textContent only).
    const re = lang === 'py' || lang === 'sh' ? /(#.*$)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(\b\d+(?:\.\d+)?\b)|(\b(?:def|class|import|from|return|if|elif|else|for|while|in|not|and|or|with|as|try|except|None|True|False|print)\b)/g
      : lang === 'json' ? /()("(?:[^"\\]|\\.)*"(?=\s*:)|"(?:[^"\\]|\\.)*")|(-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)|(\b(?:true|false|null)\b)/g
      : /(\/\/.*$|\/\*.*?\*\/)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)|(\b\d+(?:\.\d+)?\b)|(\b(?:export|import|from|function|return|const|let|var|if|else|for|while|new|class|await|async|true|false|null|undefined)\b)/g;
    const out = document.createDocumentFragment();
    let last = 0, m;
    re.lastIndex = 0;
    while ((m = re.exec(text))) {
      if (m[0] === '') { re.lastIndex++; continue; }
      if (m.index > last) out.append(text.slice(last, m.index));
      const cls = m[1] ? 'tok-c' : m[2] ? (lang === 'json' && /:$/.test(text.slice(m.index + m[0].length).trimStart().slice(0, 1)) ? 'tok-k' : 'tok-s') : m[3] ? 'tok-n' : 'tok-w';
      out.append(el('span', cls, m[0]));
      last = m.index + m[0].length;
    }
    if (last < text.length) out.append(text.slice(last));
    return out;
  }

  // ---- renderers: each fills `stage` and may add facts to `facts` (a function that appends to the meta line)
  const R = {};
  R.image = (f, stage, ctx) => {
    const wrap = el('div', 'fv-image fit');
    const img = el('img'); img.alt = f.title; img.src = urlOf(f);
    img.onerror = () => fail(stage, f);
    wrap.append(img); stage.append(wrap);
    const bar = el('div', 'fv-bar');
    const fit = btn('Original size', 'outline sm', () => { const on = wrap.classList.toggle('fit'); fit.textContent = on ? 'Original size' : 'Fit to window'; });
    bar.append(fit);
    const pics = ctx.files.filter(x => kindOf(x.name) === 'image');
    if (pics.length > 1) {
      const strip = el('div', 'fv-strip');
      pics.slice(0, 8).forEach(p => {
        const b = el('button', 'fv-thumb' + (p === f ? ' on' : '')); b.type = 'button'; b.setAttribute('aria-label', p.title);
        if (p === f) b.setAttribute('aria-current', 'true');
        const t = el('img'); t.alt = ''; t.loading = 'lazy'; t.src = urlOf(p); b.append(t);
        b.onclick = () => ctx.go(ctx.files.indexOf(p));
        strip.append(b);
      });
      bar.append(strip);
    }
    stage.prepend(bar);
    img.onload = () => ctx.facts(img.naturalWidth + ' × ' + img.naturalHeight + ' px');
  };
  R.pdf = (f, stage, ctx) => {
    const fr = el('object', 'fv-frame'); fr.type = 'application/pdf'; fr.data = urlOf(f); fr.setAttribute('aria-label', f.title);
    const fb = el('div', 'fv-fallback');
    fb.append(el('p', 'fv-fb-title', 'This browser cannot show the PDF here.'), el('p', 'meta', 'Open it in a new tab or download it.'));
    const a = el('a', 'btn primary', 'Download'); a.href = urlOf(f, true); a.download = f.name.split('/').pop(); fb.append(a);
    fr.append(fb);
    stage.append(fr);
    fetchJson(infoUrl(f)).then(i => { if (i.pages) ctx.facts(i.pages + (i.pages === 1 ? ' page' : ' pages')); }).catch(() => {});
  };
  R.page = (f, stage) => {
    const fr = el('iframe', 'fv-frame fv-page'); fr.title = f.title;
    fr.setAttribute('sandbox', 'allow-scripts'); fr.setAttribute('referrerpolicy', 'no-referrer');
    fr.src = pageUrl(f);
    stage.append(fr);
  };
  function tableView(stage, data, f, note) {
    const wrap = el('div', 'fv-tablewrap');
    const bar = el('div', 'fv-tablebar');
    const count = el('strong', '', num(data.rowCount) + (data.rowCount === 1 ? ' row · ' : ' rows · ') + data.columns.length + (data.columns.length === 1 ? ' column' : ' columns'));
    const search = el('input', 'fv-search'); search.type = 'search'; search.placeholder = 'Search preview rows…'; search.setAttribute('aria-label', 'Search preview rows');
    bar.append(count, search);
    const scroller = el('div', 'fv-scroll'); scroller.tabIndex = 0; scroller.setAttribute('role', 'region'); scroller.setAttribute('aria-label', f.title + ' table');
    const table = el('table', 'fv-table'), thead = el('thead'), tbody = el('tbody');
    const hr = el('tr'); hr.append(el('th', 'fv-n', '#'));
    let sortCol = -1, sortDir = 1, rows = data.rows.map((r, i) => ({i: i + 1, r}));
    data.columns.forEach((c, ci) => {
      const th = el('th'); th.scope = 'col'; th.setAttribute('aria-sort', 'none');
      const b = el('button', 'fv-sort', c || 'Column ' + (ci + 1)); b.type = 'button';
      b.onclick = () => { sortDir = sortCol === ci ? -sortDir : 1; sortCol = ci; [...hr.children].forEach(x => x.setAttribute?.('aria-sort', 'none')); th.setAttribute('aria-sort', sortDir > 0 ? 'ascending' : 'descending'); draw(); };
      th.append(b); hr.append(th);
    });
    thead.append(hr); table.append(thead, tbody); scroller.append(table);
    const draw = () => {
      const q = search.value.trim().toLowerCase();
      let list = rows.filter(x => !q || x.r.some(c => String(c).toLowerCase().includes(q)));
      if (sortCol >= 0) list = list.slice().sort((a, b) => {
        const x = a.r[sortCol] ?? '', y = b.r[sortCol] ?? '', nx = parseFloat(x), ny = parseFloat(y);
        return (Number.isFinite(nx) && Number.isFinite(ny) && String(nx) === String(x).trim() && String(ny) === String(y).trim() ? nx - ny : String(x).localeCompare(String(y), undefined, {numeric:true})) * sortDir;
      });
      tbody.replaceChildren(...list.map(x => { const tr = el('tr'); tr.append(el('td', 'fv-n', String(x.i))); data.columns.forEach((_, ci) => tr.append(el('td', '', x.r[ci] ?? ''))); return tr; }));
    };
    search.oninput = draw; draw();
    wrap.append(bar, scroller);
    if (note) wrap.append(note);
    stage.append(wrap);
  }
  R.table = async (f, stage) => {
    const text = await fetchText(urlOf(f));
    const {columns, rows} = parseDelimited(text, window.UI?.tableSep?.(text, f.name) || ',');
    const shown = rows.slice(0, 200);
    const note = el('p', 'fv-note meta');
    note.append(rows.length > 200 ? 'Showing the first 200 of ' + num(rows.length) + ' rows. Search and sort apply to these 200 rows. ' : 'Showing all ' + num(rows.length) + (rows.length === 1 ? ' row. ' : ' rows. '));
    const a = el('a', '', rows.length > 200 ? 'Download all ' + num(rows.length) + ' rows' : 'Download'); a.href = urlOf(f, true); a.download = f.name.split('/').pop();
    note.append(a, '.');
    tableView(stage, {columns, rows: shown, rowCount: rows.length}, f, note);
  };
  R.xlsx = async (f, stage, ctx) => {
    const first = await fetchJson(infoUrl(f, 0));
    const holder = el('div', 'fv-sheet');
    stage.append(holder);
    const show = data => {
      holder.replaceChildren();
      const tabs = el('div', 'fv-tabs'); tabs.setAttribute('role', 'tablist');
      data.sheets.forEach((n, i) => {
        const t = el('button', 'fv-tab', n); t.type = 'button'; t.setAttribute('role', 'tab'); t.setAttribute('aria-selected', String(i === data.sheet));
        t.onclick = async () => { try { show(await fetchJson(infoUrl(f, i))); } catch (_) { fail(holder, f); } };
        tabs.append(t);
      });
      const inner = el('div', 'fv-sheet-body');
      const note = el('p', 'fv-note meta', (data.sheets.length === 1 ? '1 sheet. ' : data.sheets.length + ' sheets. ') + (data.rowCount > 200 ? 'Showing the first 200 of ' + num(data.rowCount) + ' rows. ' : ''));
      const a = el('a', '', 'Download the workbook'); a.href = urlOf(f, true); a.download = f.name.split('/').pop(); note.append(a, '.');
      tableView(inner, {columns: data.columns, rows: data.rows.slice(0, 200), rowCount: data.rowCount}, f, note);
      holder.append(tabs, inner);
    };
    show(first);
    ctx.facts(first.sheets.length + (first.sheets.length === 1 ? ' sheet' : ' sheets'));
  };
  // Web links only; DOM text nodes keep HTML, quotes and unknown schemes inert.
  function webUrl(value) {
    if (!/^https?:\/\//i.test(String(value))) return null;
    try { const u = new URL(value); return u.hostname && !u.username && !u.password ? u.href : null; } catch (_) { return null; }
  }
  function linkText(text) {
    const out = document.createDocumentFragment();
    const source = String(text ?? '');
    // a key mark the core put in place of a password (`?token=[key shop-hook]`, ORCH-3417) is part of the link
    const re = /https?:\/\/(?:\[key [a-z][a-z0-9-]{0,31}\]|[^\s<>"'`])+/gi;
    let last = 0, m;
    while ((m = re.exec(source))) {
      let value = m[0].replace(/[.,;:!?*]+$/, '');  // also the ** of a bold link: a file key with ** opens nothing (ORCH-6867)
      while (value.endsWith(')') && (value.match(/\)/g) || []).length > (value.match(/\(/g) || []).length) value = value.slice(0, -1);
      const url = webUrl(value);
      out.append(source.slice(last, m.index));
      if (url) { const a = el('a', 'text-link', value); a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; out.append(a); }
      else out.append(value);
      out.append(m[0].slice(value.length));
      last = m.index + m[0].length;
    }
    out.append(source.slice(last));
    return out;
  }
  function linkify(root) {
    // Never nest links in controls, or change editable/source text. Safe to repeat after a render.
    // data-plain: another workspace's words stay plain text, no link in them is live (ORCH-6262).
    if (/^(A|BUTTON|INPUT|TEXTAREA|SELECT|PRE|CODE|SCRIPT|STYLE)$/.test(root.nodeName) || root.isContentEditable || root.hasAttribute?.('data-plain')) return root;
    for (const child of [...root.childNodes]) {
      if (child.nodeType === 3 && /https?:\/\//i.test(child.textContent)) child.replaceWith(linkText(child.textContent));
      else if (child.nodeType === 1) linkify(child);
    }
    return root;
  }
  // Small, safe Markdown: headings, lists, tables, quotes, rules, code, emphasis and web links; HTML stays text.
  // ORCH-5663: marks nest (a link inside bold, bold inside a link), and an address keeps one pair of its own
  // brackets (`.../Foo_(bar)`). `inLink` = the words of a link: emphasis is drawn, no second link is made inside.
  function inlineMd(text, f, inLink = false) {
    const out = document.createDocumentFragment();
    const plain = s => inLink ? s : linkText(s);
    const re = /!\[([^\]]*)\]\(((?:[^()\s]|\([^()\s]*\))+)\)|\[([^\]]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)|\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) out.append(plain(text.slice(last, m.index)));
      if (m[2] !== undefined) {
        if (f?.name && /^[A-Za-z0-9._ \/-]+$/.test(m[2]) && !/^\/|\.\./.test(m[2])) {
          const dir = f.name.includes('/') ? f.name.slice(0, f.name.lastIndexOf('/') + 1) : '';
          const img = el('img'); img.alt = m[1]; img.loading = 'lazy'; img.src = urlOf({...f, name: dir + m[2]}); out.append(img);
        } else out.append(m[1]);
      } else if (m[4] !== undefined) {
        const url = webUrl(m[4]);
        if (url && !inLink) { const a = el('a', 'text-link'); a.append(inlineMd(m[3], f, true)); a.href = url; a.target = '_blank'; a.rel = 'noopener noreferrer'; out.append(a); }
        else out.append(m[3]);
      }
      else if (m[5] !== undefined) { const strong = el('strong'); strong.append(inlineMd(m[5], f, inLink)); out.append(strong); }
      else if (m[6] !== undefined) { const em = el('em'); em.append(inlineMd(m[6], f, inLink)); out.append(em); }
      else { const code = el('code'); code.append(plain(m[7])); out.append(code); }
      last = m.index + m[0].length;
    }
    if (last < text.length) out.append(plain(text.slice(last)));
    return out;
  }
  function renderMd(src, f = {}) {
    const root = el('article', 'fv-md');
    const lines = src.replace(/\r\n?|[\u2028\u2029]/g, '\n').split('\n');
    let i = 0;
    const cells = l => l.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
    while (i < lines.length) {
      const line = lines[i];
      let m;
      if (!line.trim()) { i++; continue; }
      if ((m = /^(#{1,4})\s+(.*)$/.exec(line))) { const hd = el('h' + (m[1].length + 1)); hd.append(inlineMd(m[2], f)); root.append(hd); i++; continue; }
      if (/^```/.test(line)) { const code = []; i++; while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]); i++; const pre = el('pre'), content = el('code'); content.append(linkText(code.join('\n'))); pre.append(content); root.append(pre); continue; }
      if (/^\s*([-*])\s+/.test(line)) { const ul = el('ul'); while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) { const li = el('li'); li.append(inlineMd(lines[i].replace(/^\s*[-*]\s+/, ''), f)); ul.append(li); i++; } root.append(ul); continue; }
      if (/^\s*\d+\.\s+/.test(line)) { const ol = el('ol'); while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) { const li = el('li'); li.append(inlineMd(lines[i].replace(/^\s*\d+\.\s+/, ''), f)); ol.append(li); i++; } root.append(ol); continue; }
      if (/^>\s?/.test(line)) { const q = el('blockquote'); const t = []; while (i < lines.length && /^>\s?/.test(lines[i])) t.push(lines[i++].replace(/^>\s?/, '')); q.append(inlineMd(t.join(' '), f)); root.append(q); continue; }
      if (/^(-{3,}|\*{3,})\s*$/.test(line)) { root.append(el('hr')); i++; continue; }
      if (line.includes('|') && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1] || '')) {
        const head = cells(line); i += 2;
        const table = el('table'), thead = el('thead'), tbody = el('tbody'), hr = el('tr');
        head.forEach(c => { const th = el('th'); th.append(inlineMd(c, f)); hr.append(th); }); thead.append(hr);
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { const tr = el('tr'); cells(lines[i]).forEach(c => { const td = el('td'); td.append(inlineMd(c, f)); tr.append(td); }); tbody.append(tr); i++; }
        table.append(thead, tbody); root.append(table); continue;
      }
      const para = [lines[i++]];  // always one line: a line no rule above took never holds the page up (ORCH-6599)
      while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|\s*[-*]\s|\s*\d+\.\s|>)/.test(lines[i])) para.push(lines[i++]);
      // ORCH-3599: short lines ("Position 1: ...", "Position 2: ...") stay lines, as people wrote them; text
      // wrapped at a width (a line of 60 characters or more before the last) is joined into one paragraph
      const p = el('p');
      if (para.length > 1 && para.slice(0, -1).every(l => l.trim().length < 60)) para.forEach((l, n) => { if (n) p.append(el('br')); p.append(inlineMd(l.trim(), f)); });
      else p.append(inlineMd(para.join(' '), f));
      root.append(p);
    }
    return root;
  }
  R.md = async (f, stage) => {
    const src = await fetchText(urlOf(f));
    const bar = el('div', 'fv-bar'), body = el('div', 'fv-panel');
    let source = false;
    const toggle = btn('Source', 'outline sm', () => {
      source = !source; toggle.textContent = source ? 'Rendered' : 'Source';
      body.replaceChildren(source ? Object.assign(el('pre', 'fv-source'), {textContent: src}) : renderMd(src, f));
    });
    bar.append(toggle);
    body.append(renderMd(src, f));
    stage.append(bar, body);
  };
  function codeView(stage, text, f, lang) {
    const lines = text.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n');
    const bar = el('div', 'fv-bar');
    const copy = btn('Copy code', 'outline sm', async () => { if (await window.UI.copyText(lines.join('\n'))) window.orch.toast('Code copied', 'ok'); else window.orch.toast('Could not copy. Select the code and press Ctrl+C.', 'error'); });
    bar.append(copy, el('span', 'meta', lines.length + (lines.length === 1 ? ' line' : ' lines')));
    const code = el('div', 'fv-code'); code.tabIndex = 0; code.setAttribute('role', 'region'); code.setAttribute('aria-label', f.title + ' source');
    const frag = document.createDocumentFragment();
    lines.slice(0, 5000).forEach((l, i) => {
      const row = el('div', 'fv-line'); row.append(el('span', 'fv-no', String(i + 1)));
      const t = el('span', 'fv-src'); t.append(highlight(l, lang)); if (!l) t.append(' '); row.append(t); frag.append(row);
    });
    code.append(frag);
    stage.append(bar, code);
  }
  R.code = async (f, stage, ctx) => {
    let text = await fetchText(urlOf(f)), lang = extOf(f.name);
    if (lang === 'json') { try { text = JSON.stringify(JSON.parse(text), null, 2); } catch (_) { /* shown as it is */ } }
    codeView(stage, text, f, ['json', 'jsonl'].includes(lang) ? 'json' : lang === 'py' ? 'py' : lang === 'sh' ? 'sh' : 'js');
  };
  R.text = async (f, stage) => {
    const text = (await fetchText(urlOf(f))).replace(/\r\n?/g, '\n');
    const bar = el('div', 'fv-bar');
    const search = el('input', 'fv-search'); search.type = 'search'; search.placeholder = 'Find in file…'; search.setAttribute('aria-label', 'Find in file');
    const found = el('span', 'meta fv-found'); found.setAttribute('aria-live', 'polite');
    const wrap = btn('Wrap lines', 'outline sm', () => { const on = pre.classList.toggle('wrap'); wrap.setAttribute('aria-pressed', String(on)); });
    wrap.setAttribute('aria-pressed', 'false');
    const pre = el('pre', 'fv-text'); pre.tabIndex = 0; pre.setAttribute('aria-label', f.title + ' text');
    const draw = () => {
      const q = search.value;
      pre.replaceChildren();
      if (!q) { pre.textContent = text; found.textContent = ''; return; }
      const low = text.toLowerCase(), needle = q.toLowerCase();
      let at = 0, n = 0, i;
      while ((i = low.indexOf(needle, at)) !== -1 && n < 5000) {
        pre.append(text.slice(at, i), el('mark', '', text.slice(i, i + q.length)));
        at = i + q.length; n++;
      }
      pre.append(text.slice(at));
      found.textContent = n ? n + (n === 1 ? ' match' : ' matches') : 'No matches';
    };
    search.oninput = draw; draw();
    bar.append(search, found, wrap);
    stage.append(bar, pre);
  };
  R.audio = (f, stage) => {
    const wrap = el('div', 'fv-media');
    const a = el('audio'); a.controls = true; a.preload = 'metadata'; a.src = urlOf(f);
    a.onerror = () => fail(stage, f);
    wrap.append(a); stage.append(wrap);
  };
  R.video = (f, stage) => {
    const wrap = el('div', 'fv-media');
    const v = el('video'); v.controls = true; v.preload = 'metadata'; v.playsInline = true; v.src = urlOf(f);
    v.onerror = () => fail(stage, f);
    wrap.append(v); stage.append(wrap);
  };
  R.zip = async (f, stage, ctx) => {
    const i = await fetchJson(infoUrl(f));
    const wrap = el('div', 'fv-panel');
    wrap.append(el('p', 'meta', i.count + (i.count === 1 ? ' file inside' : ' files inside')));
    const table = el('table', 'fv-list'), tb = el('tbody');
    i.entries.forEach(e => { const tr = el('tr'); tr.append(el('td', '', e.name), el('td', 'num', sizeText(e.size))); tb.append(tr); });
    table.append(tb); wrap.append(table);
    if (i.count > i.entries.length) wrap.append(el('p', 'meta', 'Showing the first ' + i.entries.length + ' files. Download the archive to see all of them.'));
    stage.append(wrap);
    ctx.facts(i.count + (i.count === 1 ? ' file inside' : ' files inside'));
  };
  // ORCH-3941: a Jupyter notebook (.ipynb) as its cells: Markdown cells rendered (renderMd: HTML stays text), code
  // cells highlighted with their run number, outputs as plain text and PNG, JPEG or GIF pictures. Nothing in it runs:
  // an HTML or script output is never rendered, only its plain-text form when the notebook has one.
  const NB_CELLS = 500, NB_OUT = 20000, NB_PIC = /^image\/(png|jpeg|gif)$/;
  const nbText = v => (Array.isArray(v) ? v.map(String).join('') : typeof v === 'string' ? v : '');
  function renderNotebook(nb, f = {}) {
    const root = el('article', 'fv-md fv-nb');
    const cells = Array.isArray(nb?.cells) ? nb.cells : [];
    const lang = String(nb?.metadata?.kernelspec?.language || nb?.metadata?.language_info?.name || 'python').toLowerCase();
    const hl = lang.startsWith('py') ? 'py' : /^(bash|sh|shell)$/.test(lang) ? 'sh' : 'js';
    const out = text => { const pre = el('pre', 'fv-nb-out'); pre.textContent = text.length > NB_OUT ? text.slice(0, NB_OUT) + '\n…' : text; return pre; };
    cells.slice(0, NB_CELLS).forEach(c => {
      const src = nbText(c?.source).slice(0, NB_OUT * 5);  // a huge cell never freezes the page
      if (c?.cell_type === 'markdown') { const md = renderMd(src, f); md.className = 'fv-nb-md'; root.append(md); return; }
      const cell = el('section', 'fv-nb-cell');
      if (c?.cell_type === 'code') {
        const n = Number.isInteger(c.execution_count) ? String(c.execution_count) : ' ';
        cell.append(el('p', 'meta fv-nb-n', 'In [' + n + ']'));
        const pre = el('pre', 'fv-nb-in');
        src.replace(/\r\n?/g, '\n').split('\n').forEach((l, i) => { if (i) pre.append('\n'); pre.append(highlight(l, hl)); });
        cell.append(pre);
        (Array.isArray(c.outputs) ? c.outputs : []).forEach(o => {
          if (o?.output_type === 'stream') { cell.append(out(nbText(o.text))); return; }
          if (o?.output_type === 'error') { cell.append(out(String(o.ename || 'Error') + ': ' + String(o.evalue || ''))); return; }
          const data = o?.data && typeof o.data === 'object' ? o.data : {};
          const pic = Object.keys(data).find(k => NB_PIC.test(k));
          const b64 = pic ? nbText(data[pic]).replace(/\s+/g, '') : '';
          if (b64 && /^[A-Za-z0-9+/]+=*$/.test(b64)) { const img = el('img', 'fv-nb-pic'); img.alt = 'Output picture'; img.src = 'data:' + pic + ';base64,' + b64; cell.append(img); }
          else if (data['text/plain'] !== undefined) cell.append(out(nbText(data['text/plain'])));
          else if (Object.keys(data).length) cell.append(el('p', 'meta', 'This output shows only in Jupyter.'));
        });
      } else cell.append(out(src));
      root.append(cell);
    });
    if (!cells.length) root.append(el('p', 'meta', 'This notebook has no cells.'));
    if (cells.length > NB_CELLS) root.append(el('p', 'meta', 'Showing the first ' + NB_CELLS + ' cells. Download the notebook to see all of them.'));
    return root;
  }
  R.notebook = async (f, stage, ctx) => {
    const text = await fetchText(urlOf(f));
    let nb;
    try { nb = JSON.parse(text); } catch (_) { codeView(stage, text, f, 'json'); return; }  // not a notebook after all: its text
    const n = Array.isArray(nb?.cells) ? nb.cells.length : 0;
    ctx.facts(n + (n === 1 ? ' cell' : ' cells'));
    const bar = el('div', 'fv-bar'), body = el('div', 'fv-panel');
    let source = false;
    const toggle = btn('Source', 'outline sm', () => {
      source = !source; toggle.textContent = source ? 'Rendered' : 'Source';
      body.replaceChildren(source ? Object.assign(el('pre', 'fv-source'), {textContent: JSON.stringify(nb, null, 1)}) : renderNotebook(nb, f));
    });
    bar.append(toggle);
    body.append(renderNotebook(nb, f));
    stage.append(bar, body);
  };
  function fail(stage, f, large, plain) {
    stage.replaceChildren();
    const box = el('div', 'fv-fallback');
    box.append(el('p', 'fv-fb-title', large ? 'This file is too large to show here.' : plain ? 'There is no preview for this kind of file.' : 'This file cannot be shown here.'),
      el('p', 'meta', 'Download it to open it on your computer.'));
    const a = el('a', 'btn primary', 'Download'); a.href = urlOf(f, true); a.download = f.name.split('/').pop();
    box.append(a); stage.append(box);
  }
  function parseDelimited(text, sep) {
    text = String(text || '').replace(/^﻿/, '');
    const records = []; let row = [], field = '', q = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (c === '"') { if (q && text[i + 1] === '"') { field += '"'; i++; } else if (q || !field) q = !q; else field += c; }
      else if (!q && c === sep) { row.push(field); field = ''; }
      else if (!q && (c === '\n' || c === '\r')) { row.push(field); records.push(row); row = []; field = ''; if (c === '\r' && text[i + 1] === '\n') i++; }
      else field += c;
    }
    if (field || row.length) { row.push(field); records.push(row); }
    return {columns: records.shift() || [], rows: records};
  }

  // ---- thumbnails: a first-screen picture of a web page or a PDF, drawn small over the type icon.
  // The page runs in a sandboxed frame (the same one the viewer uses), the PDF in the browser's own viewer; both are
  // scaled down, cannot be clicked, and exist only while their tile is on screen (at most THUMB_MAX at once).
  // While it loads, and when it fails, the icon under it stays. A file that failed once is remembered for the tab.
  const THUMB_MAX = 14;
  let thumbLive = 0, thumbWatch = null;
  const thumbKey = f => [f.tid, f.kind, f.name, f.size, f.mtime, f.src].join('|');
  const failed = new Set();
  try { for (const k of JSON.parse(sessionStorage.getItem('orch.thumb.fail') || '[]')) failed.add(k); } catch (_) { /* no storage */ }
  const rememberFail = k => { failed.add(k); try { sessionStorage.setItem('orch.thumb.fail', JSON.stringify([...failed].slice(-200))); } catch (_) { /* no storage */ } };
  function thumbStart(box) {
    if (box._frame || thumbLive >= THUMB_MAX || !box.isConnected) return;
    const f = box._file, kind = kindOf(f.name), key = thumbKey(f);
    if (failed.has(key)) return;
    thumbLive++;
    const fr = kind === 'pdf' ? el('object', 'fv-pframe') : el('iframe', 'fv-pframe');
    if (kind === 'pdf') { fr.type = 'application/pdf'; fr.data = (f.src || urlOf(f)) + '#toolbar=0&navpanes=0&scrollbar=0&view=FitH'; }
    else { fr.setAttribute('sandbox', 'allow-scripts'); fr.setAttribute('referrerpolicy', 'no-referrer'); fr.tabIndex = -1; fr.src = f.src || pageUrl(f); }
    fr.setAttribute('aria-hidden', 'true');
    const W = kind === 'pdf' ? 900 : 1280;
    const fit = () => { const w = box.clientWidth, h = box.clientHeight; if (!w || !h) return; const s = w / W; fr.style.width = (W + (kind === 'pdf' ? 24 : 0)) + 'px'; fr.style.height = Math.ceil(h / s) + 'px'; fr.style.transform = 'scale(' + s + ')'; };
    box._fit = fit; box._frame = fr; box._key = key;
    fit();
    if (kind === 'pdf') box.classList.add('on');
    else { fr.addEventListener('load', () => box.classList.add('on')); fr.addEventListener('error', () => { rememberFail(key); thumbStop(box); }); }
    box.append(fr);
  }
  function thumbStop(box) {
    if (!box._frame) return;
    box._frame.remove(); box._frame = null; box.classList.remove('on'); thumbLive = Math.max(0, thumbLive - 1);
  }
  function thumbWatcher() {
    if (thumbWatch) return thumbWatch;
    const io = new IntersectionObserver(list => list.forEach(e => {
      const box = e.target;
      if (!box.isConnected) { io.unobserve(box); thumbStop(box); return; }
      e.isIntersecting ? thumbStart(box) : thumbStop(box);
    }), {rootMargin: '120px'});
    const ro = new ResizeObserver(list => list.forEach(e => { if (!e.target.isConnected) { ro.unobserve(e.target); io.unobserve(e.target); thumbStop(e.target); } else e.target._fit?.(); }));
    return (thumbWatch = {io, ro});
  }
  // f: {tid, kind, name, size, mtime} (or {src, name}: a file the page already has a URL for, e.g. a Review card's PDF,
  // ORCH-477). Returns an overlay to put inside a positioned box that already shows the icon,
  // or null for a file that has no picture of itself.
  function thumb(f) {
    const kind = kindOf(f.name);
    if (kind !== 'page' && kind !== 'pdf') return null;
    if (kind === 'pdf' && navigator.pdfViewerEnabled === false) return null;  // no built-in PDF viewer: the icon stays
    const box = el('span', 'fv-pthumb'); box.setAttribute('aria-hidden', 'true'); box._file = f;
    box.dataset.key = 'pthumb-' + f.kind + '-' + f.name;
    // The page redraws often: a box that was never put on the page is dropped without being watched.
    requestAnimationFrame(() => { if (!box.isConnected) return; const w = thumbWatcher(); w.io.observe(box); w.ro.observe(box); });
    return box;
  }

  // ---- the dialog
  let open = null;
  function show(opts) {
    if (open) open.close(false);
    const files = opts.files;
    let index = Math.max(0, Math.min(opts.index || 0, files.length - 1)), token = 0, done = false;
    const d = el('dialog', 'fv'); d.setAttribute('aria-labelledby', 'fv-title');
    const head = el('header', 'fv-head'), titles = el('div', 'fv-titles');
    const eyebrow = el('p', 'fv-eyebrow'), title = el('h2'); title.id = 'fv-title';
    const meta = el('p', 'meta fv-meta');
    titles.append(eyebrow, title, meta);
    head.append(titles);
    const actions = el('div', 'fv-actions'), left = el('div', 'row fv-left'), right = el('div', 'row fv-right');
    const open1 = el('a', 'btn outline sm', 'Open in new tab ↗'); open1.target = '_blank'; open1.rel = 'noopener noreferrer';
    const dl = el('a', 'btn ghost sm', 'Download');
    const copy = btn('Copy link', 'ghost sm', async () => {
      const link = new URL(urlOf(files[index]), location.href).href;
      if (await window.UI.copyText(link)) window.orch.toast('Link copied', 'ok'); else window.UI.showLink(link);
    });
    left.append(open1, dl, copy);
    // Only when the caller can share (the sharing add-on is on): one more button, no hint when it is off.
    if (typeof opts.share === 'function') left.append(btn('Share by link…', 'ghost sm', () => opts.share(files[index])));
    const prev = btn('← Prev', 'outline sm', () => go(index - 1)), next = btn('Next →', 'outline sm', () => go(index + 1));
    right.append(prev, next); actions.append(left, right);
    // Full screen: the same dialog fills the window. The button says what it does; Esc leaves full screen first,
    // and × Close, Esc (when not full screen) still close the viewer.
    const fs = btn('Full screen', 'outline sm fv-fs', () => setFull(!d.classList.contains('fs')), {'aria-pressed': 'false'});
    head.append(fs);
    const setFull = on => {
      d.classList.toggle('fs', on); fs.textContent = on ? 'Exit full screen' : 'Full screen'; fs.setAttribute('aria-pressed', String(on));
      fs.focus({preventScroll: true});
    };
    const escFull = e => {
      if (e.key !== 'Escape' || !d.classList.contains('fs') || window.UI?.overlay?.top() !== d) return;
      e.preventDefault(); e.stopImmediatePropagation(); setFull(false);
    };
    window.addEventListener('keydown', escFull, true);
    // Esc typed inside a web page in the frame (the page sends this message, see ticketfiles.PAGE_ESC): leave full
    // screen first, otherwise close, like the keyboard Esc anywhere else in the viewer.
    const escFrame = e => {
      if (e.data !== 'orch-viewer-escape' || ![...d.querySelectorAll('iframe.fv-page')].some(f => f.contentWindow === e.source)) return;
      if (d.classList.contains('fs')) setFull(false); else close();
    };
    window.addEventListener('message', escFrame);
    d.addEventListener('cancel', e => { if (d.classList.contains('fs')) { e.preventDefault(); e.stopImmediatePropagation(); setFull(false); } }, true);
    const stage = el('div', 'fv-stage'); stage.setAttribute('aria-live', 'polite');
    const foot = el('footer', 'fv-foot'); foot.append(el('span', '', '← → Browse files'), el('span', '', 'Esc Close (or leave full screen)'));
    d.append(head, actions, stage, foot);
    document.body.append(d);

    const go = i => { if (i >= 0 && i < files.length && i !== index) { index = i; draw(); } };
    // × Close, Esc, the focus trap and the focus going back to the opener come from the one shared
    // close lifecycle (kit/overlay.js, ORCH-2060); the viewer only tidies up once that has settled.
    function close(restore = true) {
      if (done) return;
      if (!restore) finish(); else window.orch.close(d);
    }
    function finish() {
      if (done) return; done = true; open = null;
      token++;
      window.removeEventListener('keydown', escFull, true); window.removeEventListener('message', escFrame);
      d.remove();
      if (opts.onClose) opts.onClose();
    }
    d._uiRestore = finish; // runs inside the lifecycle, before focus goes back
    d.addEventListener('close', finish);
    function draw() {
      const f = files[index], kind = kindOf(f.name), mine = ++token;
      d.dataset.kind = kind;
      // ORCH-827: a file shown here counts as opened (thumbnails and previews do not); the page tells which run files
      // nobody opened. Fire and forget: no answer is needed and a failure changes nothing on screen.
      if (f.tid && f.kind && f.name && window.fetch) fetch('/api/file-opened?t=' + encodeURIComponent(f.tid) + '&k=' + encodeURIComponent(f.kind) + '&n=' + encodeURIComponent(f.name), {method:'POST', credentials:'same-origin', cache:'no-store'}).catch(() => {});
      eyebrow.textContent = [opts.context, files.length > 1 ? (index + 1) + ' of ' + files.length + (files.length === 1 ? ' file' : ' files') : ''].filter(Boolean).join('  /  ');
      title.textContent = f.title;
      const base = f.meta || WORD[kind];
      meta.textContent = base;
      open1.href = kind === 'page' ? pageUrl(f) : urlOf(f);
      dl.href = urlOf(f, true); dl.download = f.name.split('/').pop();
      prev.disabled = index === 0; next.disabled = index === files.length - 1;
      prev.hidden = next.hidden = files.length < 2;
      stage.replaceChildren(el('div', 'fv-skeleton'));
      const body = el('div', 'fv-body');
      const ctx = {files, go, facts: t => { if (mine === token && t) meta.textContent = base + ' · ' + t; }};
      const ready = () => { if (mine === token) stage.replaceChildren(body); };
      const render = R[kind];
      if (!render) { fail(body, f, f.size > 25 * 1048576, true); ready(); return; }
      Promise.resolve().then(() => render(f, body, ctx)).then(ready).catch(e => { if (mine !== token) return; const b = el('div', 'fv-body'); fail(b, f, e && e.large); stage.replaceChildren(b); });
    }
    d.addEventListener('keydown', e => {
      const t = e.target, typing = t && (t.matches?.('input,textarea,select,audio,video') || t.isContentEditable);
      if (!typing && !e.metaKey && !e.ctrlKey && !e.altKey) {
        if (e.key === 'ArrowLeft') { e.preventDefault(); go(index - 1); }
        if (e.key === 'ArrowRight') { e.preventDefault(); go(index + 1); }
      }
    });
    open = {close};
    window.orch.open(d);
    draw();
    (d.querySelector('.ui-overlay-close') || d).focus();
    return d;
  }
  // O-10 improved (owner, 28 Nov: "an option to big preview or list"): the same renderers in an area of a page (the
  // ticket's Files › Big preview), no dialog. opts.files and opts.index as for open(); a picture shows the strip of the
  // other pictures in files, and a click there calls opts.onGo(index). A later call on the same host wins.
  function inline(host, opts) {
    const files = opts.files || [], f = files[Math.max(0, Math.min(opts.index || 0, files.length - 1))];
    const mine = host._fvToken = (host._fvToken || 0) + 1;
    host.classList.add('fv-stage', 'fv-inline');
    if (!f) { host.replaceChildren(); delete host.dataset.kind; return; }
    const kind = kindOf(f.name);
    host.dataset.kind = kind;
    host.replaceChildren(el('div', 'fv-skeleton'));
    const body = el('div', 'fv-body');
    const ctx = {files, go: i => { if (i >= 0 && i < files.length && opts.onGo) opts.onGo(i); }, facts: t => { if (host._fvToken === mine && t && opts.onFacts) opts.onFacts(t); }};
    const ready = () => { if (host._fvToken === mine) host.replaceChildren(body); };
    const render = R[kind];
    if (!render) { fail(body, f, f.size > 25 * 1048576, true); ready(); return; }
    Promise.resolve().then(() => render(f, body, ctx)).then(ready).catch(e => { if (host._fvToken !== mine) return; const b = el('div', 'fv-body'); fail(b, f, e && e.large); host.replaceChildren(b); });
  }
  // ORCH-4923: an outside link clicked in a ticket's web page. The frame may open no tab itself (it would have to leave
  // its sandbox, and could then open the dashboard), so it sends the address here. Opened only for one of our own page
  // frames, right after a click, only a web address on another origin, with no handle back.
  window.addEventListener?.('message', e => {
    const to = e.data && e.data.orchOpenLink;
    if (typeof to !== 'string' || !navigator.userActivation?.isActive) return;
    if (![...document.querySelectorAll('iframe')].some(f => f.contentWindow === e.source && String(f.getAttribute('src')).startsWith('/view/'))) return;
    let u;
    try { u = new URL(to, location.href); } catch (_) { return; }
    if ((u.protocol === 'http:' || u.protocol === 'https:') && u.origin !== location.origin) window.open(u.href, '_blank', 'noopener,noreferrer');
  });
  window.FileViewer = {open: show, inline, thumb, kindOf, word: k => WORD[k], urlOf, stampOf, extOf, parseDelimited, renderMd, renderNotebook, linkText, linkify, webUrl};
})();
