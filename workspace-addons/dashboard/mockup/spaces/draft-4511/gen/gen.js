// ORCH-4511 drafts: builds the six draft pages from ../../files.html (same shell, sidebar, Space head) plus the new
// tab bar and tab panel, and puts each draft's script (a.js, b.js, c.js in this folder) at the page's end.
// Run: node gen/gen.js   (from anywhere; it writes a-files.html ... c-links.html into the draft folder)
const fs = require('fs'), path = require('path');
const DIR = path.join(__dirname, '..');
require(path.join(DIR, 'data.js'));
const D = globalThis.D4511, NAME = 'Job Bewerbungen Edit Nemeth';
const src = fs.readFileSync(path.join(DIR, '..', 'files.html'), 'utf8');
const DRAFTS = { a: 'Table', b: 'By kind', c: 'Timeline' };
const NOTE = 'Für Mama Edit: Reinigung, Hauswirtschaft, Küche, Wäscherei. Nur feste Stellen mit normalem Lohn, keine Arbeit auf Abruf. Deutsch A2, Ungarisch Muttersprache. Raum Uster, Wetzikon, Rüti, höchstens 40 Minuten mit dem Zug.';
const READS = 'Every helper in this space reads them first.';
const NOTE_ICON = '<span class="ic-wrap"><svg class="ic " width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"></path></svg></span>';
const box = `<textarea class="input space-notes-box" rows="4" maxlength="20000" placeholder="Who is it for, what matters, what to avoid." aria-label="Notes of this space">${NOTE}</textarea>`;
const fold = line => `<details class="plan-group d4-notes-fold"><summary class="plan-group-h">${NOTE_ICON}<h2>Space notes</h2><span class="meta truncate">${line}</span><span class="chev" aria-hidden="true"></span></summary>${box}<p class="meta d4-notes-reads">${READS}</p></details>`;

function notes(d, tab) {
  // A: as today, open under Files. B: one folded line under the list. C: folded, its first line showing.
  if (d === 'a') return tab === 'files' ? `<section class="plan-group space-notes" aria-label="Space notes"><header class="plan-group-h">${NOTE_ICON}<h2>Space notes</h2><span class="meta">${READS}</span></header>${box}</section>` : '';
  return fold(d === 'b' ? READS : NOTE);
}
function panel(d, tab) {
  const what = tab === 'files' ? 'files' : 'links';
  const intro = tab === 'files'
    ? 'Every file of its to-dos and tickets, linked, not copied. Add one to a task in Work.'
    : 'Every link of its tickets: on a ticket, as proof of a step, or written in a note. Each opens in a new tab.';
  const left = d === 'b' ? '<div class="d4-kinds"><div class="segmented" id="d4-chips" role="group" aria-label="Kind"></div></div>' : '';
  const tools = `<div class="list-tools d4-tools"><div class="d4-left">${left}<span class="meta" id="d4-count" role="status"></span></div><div class="d4-find"><input type="search" class="input" id="d4-q" placeholder="Search ${what}" aria-label="Search ${what}" autocomplete="off"><select class="input" id="d4-sort" aria-label="Sort"></select></div></div>`;
  const sorted = '<p class="meta d4-sorted" id="d4-sorted" hidden><span></span> · <button type="button" class="btn ghost sm">Back to newest first</button></p>';
  const tabs = [['Work', '../space.html', 4], ['Review', '../space-review.html', 1], ['Files', `${d}-files.html`, D.files.length], ['Links', `${d}-links.html`, D.links.length]]
    .map(([w, href, n]) => { const on = w.toLowerCase() === tab; return `<a role="tab" href="${href}" aria-selected="${on}" tabindex="${on ? 0 : -1}">${w}<sup>${n}</sup></a>`; }).join('');
  return `<div class="tabs space-tabs" role="tablist" aria-label="This space" data-key="space-tabs">${tabs}</div><div class="stack d4-panel" role="tabpanel" data-key="space-${tab}"><p class="meta">${intro}</p>${tools}${sorted}<div class="stack" id="d4-list"></div>${notes(d, tab)}</div>`;
}

for (const d of Object.keys(DRAFTS)) for (const tab of ['files', 'links']) {
  let html = src;
  const a = html.indexOf('<div class="tabs space-tabs"'), b = html.indexOf('</main>');
  if (a < 0 || b < 0) throw new Error('files.html changed: tab bar or </main> not found');
  html = html.slice(0, a) + panel(d, tab) + html.slice(b);
  const rep = (from, to) => { if (!html.includes(from)) throw new Error('not found: ' + from); html = html.split(from).join(to); };
  rep('../../../../workspace/', '../../../../../workspace/');
  rep('href="../../src/', 'href="../../../src/');
  rep('href="index.html"', 'href="../index.html"');
  rep('href="space.html"', 'href="../space.html"');
  rep('Fernscout Mini · Files · orch (mockup)', `${NAME} · ${tab === 'files' ? 'Files' : 'Links'} · orch (draft ${d.toUpperCase()})`);
  rep('Fernscout Mini', NAME);
  rep('🔭', '💼');
  rep('A small Fernscout for one shop, live before the ski season ends', 'Eine feste Stelle für Mama Edit, mit normalem Lohn');
  rep('Ends 31 Mar 2027 · 9 open', 'Ends 31 Jan 2027 · 4 open');
  rep('--value: 10%', '--value: 20%');
  rep('1 of 10 done', '1 of 5 done');
  rep('<a class="badge needs menu-open-only" id="topbar-build" href="#settings/about">Test version</a>', `<a class="badge needs menu-open-only" id="topbar-build" href="index.html">Draft ${d.toUpperCase()}: ${DRAFTS[d]}</a>`);
  rep('<body class="has-shell">', `<body class="has-shell d4511 d4511-${d}" data-tab="${tab}">`);
  rep('mockup.css"></head>', 'mockup.css">\n<link rel="stylesheet" href="draft.css"></head>');
  const js = fs.readFileSync(path.join(__dirname, d + '.js'), 'utf8');
  html = html.replace(/\n{3,}/g, '\n').replace('</body></html>', `\n<script src="data.js"></script>\n<script src="../../../../../workspace/src/orch_ui/static/icons.js"></script>\n<script src="shared.js"></script>\n<script>\n${js}</script>\n</body></html>\n`);
  fs.writeFileSync(path.join(DIR, `${d}-${tab}.html`), html);
  console.log('wrote', `${d}-${tab}.html`);
}
