'use strict';
// Improve round of 28 Nov (owner, after clicking the preview): "somehow the ticket detail page does now not fit
// anymore on a screen size, it is auto really big and has a vertical scroll, why". Causes found in the real page at
// 1440x900 (see the PR): every button of the ticket page was 44 px tall on a desk window too, the page's Live-bar room
// was reserved twice (and the ticket page added 64 px of its own), the Overview's Latest used the long Activity list
// spacing, a Result with many files grew by a row per file, and a plain ticket kept a "+ Add a sub-ticket" row that
// Actions has too. The click-through a-ticket-compact-28nov.cjs measures the page in a browser; this file pins the rules.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const css = fs.readFileSync(path.join(WEB, 'pages/ticket.css'), 'utf8');
const source = fs.readFileSync(path.join(WEB, 'pages/ticket.js'), 'utf8');
const helpers = require(path.join(WEB, 'helpers.js'));

// the rules outside any @media block, and the ones inside the touch / phone-width block
function blocks(text) {
  const flat = text.replace(/\/\*[\s\S]*?\*\//g, '');
  const top = [], media = [];
  let i = 0;
  while (i < flat.length) {
    const open = flat.indexOf('{', i);
    if (open < 0) break;
    const head = flat.slice(i, open).trim();
    if (head.startsWith('@media')) {
      let depth = 1, j = open + 1;
      while (depth && j < flat.length) { if (flat[j] === '{') depth++; else if (flat[j] === '}') depth--; j++; }
      media.push({head, body:flat.slice(open + 1, j - 1)}); i = j;
    } else { const close = flat.indexOf('}', open); top.push({sel:head, body:flat.slice(open + 1, close)}); i = close + 1; }
  }
  return {top, media};
}
const {top, media} = blocks(css);

test('a desk window keeps the desktop button sizes: 44 px only on a touch screen or a phone-wide window (W-006)', () => {
  const tall = top.filter(r => /min-height:\s*44px/.test(r.body) && /\.ticket-page\s+:is\(button/.test(r.sel));
  assert.deepEqual(tall.map(r => r.sel), [], 'no unconditional 44 px rule for every button of the ticket page');
  const touch = media.filter(m => /hover:\s*none/.test(m.head) && /max-width:\s*720px/.test(m.head));
  assert.ok(touch.some(m => /\.ticket-page\s+:is\(button[^{]*\{\s*min-height:\s*44px/.test(m.body)), 'the touch size stays for a finger');
  assert.ok(touch.some(m => /\.ticket-tabs button\{\s*min-height:\s*44px/.test(m.body)), 'the tabs too');
});

test('the room under the page is reserved once: the ticket page adds none of its own; the master keeps the Live bar room once (ORCH-2480)', () => {
  const own = top.filter(r => r.sel === '.ticket-page' && /padding-bottom/.test(r.body));
  assert.deepEqual(own.map(r => r.body.trim()), [], 'no padding-bottom on .ticket-page');
  // the page-local override is gone: the master rule (widgets.css) no longer doubles the room (e2e/dash_live_room.cjs)
  assert.doesNotMatch(css, /\.shell-body>\.page:has\(>\.ticket-page\)/);
  const kit = fs.readFileSync(path.join(WEB, '..', '..', '..', '..', '..', 'workspace', 'src', 'orch_ui', 'static', 'widgets.css'), 'utf8');
  assert.match(kit, /body\[data-live-bar\]:not\(\[data-live-layer\]\) \.page\{padding-bottom:calc\(var\(--s8\) \+ var\(--s5\)\)\}/);
  assert.doesNotMatch(kit, /body\[data-live-bar\] \.page\{/);
});

test('long parts scroll in their own area: the Result file rows; Latest is three short lines', () => {
  const rows = top.find(r => r.sel === '.ticket-page .result-rows');
  assert.ok(rows, 'the file rows have their own rule');
  assert.match(rows.body, /max-height:\s*\d+px/); assert.match(rows.body, /overflow-y:\s*auto/);
  assert.ok(top.some(r => /\.result-frame \.preview-body$/.test(r.sel) && /max-height:\s*168px/.test(r.body)), 'the one file that shows itself is lower');
  assert.ok(top.some(r => /overview-latest-/.test(r.sel) && /gap:var\(--s1\)/.test(r.body)), 'Latest is not spaced like the Activity list');
});

const h = (tag, attrs = {}, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(x => x != null && x !== false)});
function ctx(all) {
  const c = {window:{DashHelpers:helpers, orch:{}, UI:{}}, document:{addEventListener(){}, querySelector:() => null}, addEventListener(){}, h,
    array:v => Array.isArray(v) ? v : [], iconEl:n => n, clean:v => String(v ?? ''), el:(tag, cls, t) => h(tag, {className:cls}, t), fragment:(...k) => h('fragment', {}, k),
    card:(key, title, suffix, kids) => h('section', {'data-key':key}, title, suffix, kids), tickets:() => all, ticketOf:id => all.find(t => t.id === id), href:id => '#ticket/' + id,
    statusChip:() => null, chip:t => h('span', {}, t), state:{runs:{}}, snapshot:false, ticketTabs:new Map(), addons:() => [], locks:new Set(), URL, fetch:() => new Promise(() => {}), render(){}, route:() => ({kind:'ticket'})};
  vm.createContext(c); vm.runInContext(source, c); return c;
}
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');

test('a plain ticket with no sub-tickets has no "+ Add a sub-ticket" row on the Overview (Actions has it); an epic keeps "+ Add a ticket"', () => {
  const plain = {id:'t_p', key:'P-1', title:'Report'}, epic = {id:'t_e', key:'P-2', title:'Newsletter', epic:true};
  const c = ctx([plain, epic]);
  assert.equal(c.ticketParts(plain, []), null);
  assert.match(text(c.ticketParts(epic, [])), /\+ Add a ticket/);
  const kid = {id:'t_k', key:'P-3', title:'Draft', status:'open', parent:'t_p'};
  assert.match(text(ctx([plain, kid]).ticketParts(plain, [kid])), /\+ Add a sub-ticket/, 'with sub-tickets the card keeps its add row');
});

// Re-check of 28 Nov (the owner's stand-in looked at every layout again): a result that waits for review still scrolled
// at 1440x900 and 1920x1080, Files > Big preview was taller than the window, a Latest line was cut mid-word with no mark,
// and inside Review's narrow ticket panel the buttons broke their words over two lines.
test('re-check: a result waiting for review fits one screen, the big preview stays in the window, a cut line says so', () => {
  // under the result card Latest is left out (it would only repeat "tasks finished, moved to Review")
  assert.match(source, /review \? null : overviewLatest\(t\), request\];/);
  // a Latest line longer than its room ends with …
  const cut = new vm.Script(/const oneLine = [^\n]+\n/.exec(source)[0] + /const cutLine = [^\n]+\n/.exec(source)[0] + 'cutLine');
  const cutLine = cut.runInNewContext({String});
  assert.equal(cutLine('short', 10), 'short');
  assert.equal(cutLine('a minute walk from the office and more', 20), 'a minute walk from t…');
  assert.match(/function convLine[\s\S]*?\n}\n/.exec(source)[0], /cutLine\(e\.text, 140\)/);
  // the extra result rows end on half a row (more to scroll), never on a sliver; a short wide window keeps one whole row
  assert.match(css, /\.ticket-page \.result-rows\{max-height:132px;/);
  assert.match(css, /@media\(min-width:1100px\) and \(max-height:940px\)\{[^@]*\.ticket-page \.result-rows:has\(>\.file-row\+\.file-row\)\{max-height:53px\}/);
  // ORCH-6132: a row that also names its file has three lines: one of them whole; a lone row keeps the 132 px above
  assert.match(css, /\.result-rows:has\(>\.file-row\+\.file-row\):has\(\.file-real-name\)\{max-height:69px\}/);
  // ORCH-6547: a long file name ends with … there: on two lines it was cut through the middle of the second
  assert.match(css, /@media\(min-width:1100px\) and \(max-height:940px\)\{[^@]*\.result-rows:has\(>\.file-row\+\.file-row\) \.file-name\{white-space:nowrap;overflow:hidden;text-overflow:ellipsis\}/);
  // Big preview: list and picked file scroll inside the window, measured from the pair's own top
  assert.match(source, /setProperty\('--files-pair-top'/);
  assert.match(css, /\.files-pair>\.files-preview\{max-height:max\(360px,calc\(100dvh - var\(--files-pair-top,384px\) - var\(--live-pad,0px\) - 28px\)\);overflow:auto/);
  // Review's ticket panel: the buttons keep their words on one line
  assert.match(css, /\.review-ticket \.ticket-page \.ticket-strip \.ticket-bar\{grid-template-columns:repeat\(auto-fit,minmax\(152px,1fr\)\)\}/);
});

test('re-check: the Conversation leaves room for the phone tab bar too, so its last line and "Write in Ticket chat" are never under the bars', () => {
  assert.match(source, /const tabs = document\.querySelector\('\.tabbar'\), under = tabs && tabs\.getClientRects\(\)\.length \? tabs\.offsetHeight : 0;/);
  assert.match(source, /setProperty\('--conv-top', Math\.round\(top \+ foot \+ 40 \+ under\) \+ 'px'\)/);
});
