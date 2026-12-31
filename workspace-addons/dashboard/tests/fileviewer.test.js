'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/fileviewer.js'), 'utf8');
const win = {};
vm.runInNewContext(source, {window: win});
const V = win.FileViewer;

test('every kind of ticket file maps to one viewer kind, unknown ones to other', () => {
  const kinds = {'a.PNG': 'image', 'b.svg': 'image', 'c.pdf': 'pdf', 'site/index.html': 'page', 'd.csv': 'table', 'e.xlsx': 'xlsx',
    'f.md': 'md', 'g.json': 'code', 'h.py': 'code', 'i.txt': 'text', 'j.log': 'text', 'k.wav': 'audio', 'l.webm': 'video', 'm.zip': 'zip',
    'n.bin': 'other', 'noext': 'other'};
  for (const [name, kind] of Object.entries(kinds)) assert.equal(V.kindOf(name), kind, name);
});

test('the file URL always carries ticket, folder and name encoded, and download adds dl=1', () => {
  const f = {tid: 't_abc123', kind: 'evidence', name: 'a b/c&d.csv'};
  assert.equal(V.urlOf(f), '/api/file?t=t_abc123&k=evidence&n=a%20b%2Fc%26d.csv');
  assert.ok(V.urlOf(f, true).endsWith('&dl=1'));
});

test('ORCH-524: a file with its time and size gets a link that names its version; a download does not', () => {
  const f = {tid: 't_abc123', kind: 'artifacts', name: 'shot.png', mtime: '2026-11-18T10:00:00Z', size: 102404};
  assert.equal(V.stampOf(f), '2026-11-18T10:00:00Z~102404');
  assert.equal(V.urlOf(f), '/api/file?t=t_abc123&k=artifacts&n=shot.png&v=2026-11-18T10%3A00%3A00Z~102404');
  assert.equal(V.urlOf({...f, mtime: '2026-11-18T10:05:00Z'}) === V.urlOf(f), false);  // a new version: a new link
  assert.ok(V.urlOf(f, true).endsWith('&dl=1') && !V.urlOf(f, true).includes('&v='));
  assert.equal(V.stampOf({mtime: 'x'.repeat(100)}).length, 64);  // the server keeps only short stamps
  assert.equal(V.stampOf({}), '');
});

test('csv parsing keeps quoted commas, quotes and line breaks in one cell', () => {
  const {columns, rows} = V.parseDelimited('name,note\r\n"Smith, A","said ""hi"""\n"two\nlines",x\n', ',');
  assert.equal(JSON.stringify(columns), JSON.stringify(['name', 'note']));
  assert.equal(JSON.stringify(rows), JSON.stringify([['Smith, A', 'said "hi"'], ['two\nlines', 'x']]));
});

test('only web pages and PDFs get a thumbnail; the box has a stable key so a redraw keeps its frame', () => {
  const el = () => { const n = {className: '', dataset: {}, classList: {add() {}}, setAttribute() {}, append() {}, set textContent(v) {}, isConnected: false}; return n; };
  const w2 = {};
  vm.runInNewContext(source, {window: w2, document: {createElement: el}, navigator: {pdfViewerEnabled: true}, requestAnimationFrame() {}});
  const f = name => ({tid: 't_x', kind: 'artifacts', name, size: 1, mtime: ''});
  assert.equal(w2.FileViewer.thumb(f('a.png')), null);
  assert.equal(w2.FileViewer.thumb(f('a.csv')), null);
  assert.equal(w2.FileViewer.thumb(f('a.html')).dataset.key, 'pthumb-artifacts-a.html');
  assert.equal(w2.FileViewer.thumb(f('a.pdf')).dataset.key, 'pthumb-artifacts-a.pdf');
  const w3 = {};
  vm.runInNewContext(source, {window: w3, document: {createElement: el}, navigator: {pdfViewerEnabled: false}, requestAnimationFrame() {}});
  assert.equal(w3.FileViewer.thumb(f('a.pdf')), null);  // no built-in PDF viewer: the icon stays
});

test('ORCH-907: the viewer copy button says Copy link and never sends the person to "this computer" (R4.1a)', () => {
  assert.match(source, /btn\('Copy link'/);
  assert.doesNotMatch(source, /btn\('[^']*this computer/);
  assert.doesNotMatch(source, /Works only on this computer/);
});

test('ORCH-185: a picture gets the tall window and a small header so a 640x480 picture is not cropped', () => {
  const css = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/fileviewer.css'), 'utf8');
  assert.match(css, /dialog\.fv\[data-kind=image\]\{height:calc\(100dvh - 48px\)\}/);
  assert.match(css, /@media \(min-width:700px\)\{\s*dialog\.fv\[data-kind=image\] \.fv-head\{padding-top:14px/);
  assert.match(css, /\.fv-image\.fit\{grid-template-rows:minmax\(0,1fr\)/);
});

function markdownDom() {
  class Node {
    constructor(tag) { this.tag = tag; this.children = []; }
    append(...items) { this.children.push(...items); }
    set textContent(text) { this.children = [text]; }
    get textContent() { return this.children.map(n => typeof n === 'string' ? n : n.textContent).join(''); }
    all(tag) { return this.children.flatMap(n => typeof n === 'string' ? [] : [...(n.tag === tag ? [n] : []), ...n.all(tag)]); }
  }
  const window = {};
  vm.runInNewContext(source, {window, URL, document:{createElement:t => new Node(t), createDocumentFragment:() => new Node('fragment')}});
  return window.FileViewer;
}
test('ORCH-2512: safe bare and Markdown links preserve query strings, fragments, punctuation and HTML as text', () => {
  const v = markdownDom();
  const md = v.renderMd("# Preview\n\n**Ready**\n\n- https://example.org/a?x=1&y=2#tab.\n- [Open](https://example.org/path)\n- `http://localhost:8780/`\n\n<img src=x onerror=alert(1)> [bad](javascript:alert) [bad](data:text/html,test)");
  assert.equal(md.all('h2').length, 1);
  assert.equal(md.all('strong').length, 1);
  assert.equal(md.all('li').length, 3);
  assert.deepEqual(md.all('a').map(a => a.href), ['https://example.org/a?x=1&y=2#tab', 'https://example.org/path', 'http://localhost:8780/']);
  assert.ok(md.all('a').every(a => a.rel === 'noopener noreferrer' && a.target === '_blank'));
  assert.equal(md.all('img').length, 0);
  assert.ok(md.textContent.includes('<img src=x onerror=alert(1)>'));
  assert.equal(v.linkText('See (https://example.org/a(b)).').all('a')[0].href, 'https://example.org/a(b)');
  // ORCH-3417: a web address that ends in a key mark is linked whole, the key name inside the link
  const kept = v.linkText('Order at https://shop.test/hook?token=[key shop-hook] now. Or [key x] alone.');
  assert.equal(kept.all('a').length, 1);
  assert.equal(kept.all('a')[0].textContent, 'https://shop.test/hook?token=[key shop-hook]');
  assert.ok(kept.textContent.endsWith(' now. Or [key x] alone.'));
  assert.equal(v.linkText('https://a.test/?k=[key Bad Name]').all('a')[0].textContent, 'https://a.test/?k=[key');
  // ORCH-6867: the ** of a bold link is not part of its key
  assert.equal(v.linkText('**https://pub.test/f/f_1#k=Ab_-9**').all('a')[0].href, 'https://pub.test/f/f_1#k=Ab_-9');
  assert.equal(v.webUrl('javascript:alert(1)'), null);
  assert.equal(v.webUrl('https://user:password@example.org/'), null);
});
test('ORCH-2508: lists, code blocks and raw HTML render as safe nodes', () => {
  const md = markdownDom().renderMd("## Steps\n\n1. **Open** it\n2. Try it\n\n```html\n<script>alert(1)</script>\n```\n\n![No remote image](https://example.org/tracker.png)");
  assert.equal(md.all('h3').length, 1);
  assert.equal(md.all('ol').length, 1);
  assert.equal(md.all('pre')[0].textContent, '<script>alert(1)</script>');
  assert.equal(md.all('img').length, 0);
  assert.equal(md.all('script').length, 0);
});

test('ORCH-3599: a heading has no # and two lines of a paragraph stay two lines', () => {
  const md = markdownDom().renderMd('# Angebot Müller & Söhne\n\nPosition 1: Standbau Zürich, 4.200 CHF\nPosition 2: Grafik, 1.150 CHF');
  assert.equal(md.all('h2')[0].textContent, 'Angebot Müller & Söhne');
  assert.equal(md.all('p').length, 1);
  assert.equal(md.all('br').length, 1);
  assert.ok(!md.textContent.includes('#'));
  const wrapped = markdownDom().renderMd('This paragraph was wrapped at a width by an editor, so its lines are\nlong and **one sentence** reads on.');
  assert.equal(wrapped.all('br').length, 0);
  assert.equal(wrapped.all('strong').length, 1);
});

test('ORCH-2512: dynamically appended helper replies link URLs inside emphasis too', () => {
  const md = markdownDom().renderMd('**https://example.org/bold** and *https://example.org/italic*');
  assert.deepEqual(md.all('a').map(a => a.href), ['https://example.org/bold', 'https://example.org/italic']);
});

test('ORCH-2512: a preview URL in a Markdown code block opens without interpreting the code as HTML', () => {
  const md = markdownDom().renderMd('```\nhttps://example.org/preview\n<script>text</script>\n```'.replace(/\\n/g, '\n'));
  assert.equal(md.all('a')[0].href, 'https://example.org/preview');
  assert.equal(md.all('script').length, 0);
});

test('ORCH-3941: a notebook opens as cells; markdown, code, outputs and pictures as safe nodes, HTML never rendered', () => {
  const V = markdownDom();
  assert.equal(V.kindOf('analysis.IPYNB'), 'notebook');
  assert.equal(V.word('notebook'), 'Notebook');
  const nb = {metadata: {kernelspec: {language: 'python'}}, cells: [
    {cell_type: 'markdown', source: ['# Results\n', 'Some <b>text</b>']},
    {cell_type: 'code', execution_count: 3, source: 'print("hi")', outputs: [
      {output_type: 'stream', text: ['hi\n']},
      {output_type: 'display_data', data: {'image/png': 'iVBORw0KGgo=\n', 'text/plain': ['<Figure>']}},
      {output_type: 'execute_result', data: {'text/html': '<script>alert(1)</script>', 'text/plain': 'table'}},
      {output_type: 'display_data', data: {'text/html': '<b>x</b>'}},
      {output_type: 'display_data', data: {'image/png': 'not base64!'}},
      {output_type: 'error', ename: 'ValueError', evalue: 'bad'}]},
    {cell_type: 'raw', source: 'raw words'}]};
  const root = V.renderNotebook(nb);
  const text = root.textContent;
  assert.ok(root.all('h2').some(h => h.textContent === 'Results'));
  assert.match(text, /Some <b>text<\/b>/);  // HTML in Markdown stays text
  assert.match(text, /In \[3\]/);
  assert.match(text, /print\("hi"\)/);
  assert.match(text, /hi\n/);
  assert.match(text, /table/);
  assert.doesNotMatch(text, /alert/);  // an HTML output never shows, its plain text does
  assert.match(text, /This output shows only in Jupyter/);
  assert.match(text, /ValueError: bad/);
  assert.match(text, /raw words/);
  const pics = root.all('img');
  assert.equal(pics.length, 1);
  assert.equal(pics[0].src, 'data:image/png;base64,iVBORw0KGgo=');
  assert.match(V.renderNotebook({}).textContent, /no cells/);
});


test('ORCH-4981: a shown file is noted with a POST, never with a read request', () => {
  assert.match(source, /fetch\('\/api\/file-opened\?[^\n]*\{method:'POST'/);
});

test('ORCH-5663: a link inside bold, bold inside a link and an address with brackets draw as written', () => {
  const v = markdownDom();
  const bold = v.renderMd('**[PR 12](https://github.com/o/r/pull/12)**');
  assert.equal(bold.textContent, 'PR 12', 'no raw [words](address) in the bold text');
  assert.deepEqual(bold.all('strong').flatMap(s => s.all('a')).map(a => [a.textContent, a.href]), [['PR 12', 'https://github.com/o/r/pull/12']]);
  const inside = v.renderMd('[**Open**](https://example.org)');
  assert.equal(inside.textContent, 'Open', 'no asterisks as link words');
  assert.deepEqual(inside.all('a').map(a => [a.href, a.all('strong').length, a.rel, a.target]), [['https://example.org/', 1, 'noopener noreferrer', '_blank']]);
  const wiki = v.renderMd('See [Foo](https://en.wikipedia.org/wiki/Foo_(bar)) and (the [plain one](https://example.org/a)).');
  assert.deepEqual(wiki.all('a').map(a => a.href), ['https://en.wikipedia.org/wiki/Foo_(bar)', 'https://example.org/a']);
  assert.equal(wiki.textContent, 'See Foo and (the plain one).', 'no bracket is left behind, none is taken from the sentence');
  // still safe: no link inside a link, and an address that is no web address stays words
  assert.equal(v.renderMd('[see https://a.test/x](https://example.org)').all('a').length, 1);
  const bad = v.renderMd('**[bad](javascript:alert(1))** *[bad](data:text/html,x)*');
  assert.equal(bad.all('a').length, 0);
  assert.equal(bad.textContent, 'bad bad');
});

test('a line no rule takes is still shown once: the page never hangs on it (ORCH-6599)', () => {
  const v = markdownDom();
  assert.equal(v.renderMd('# a\u2028b').textContent, 'ab');
  for (const odd of ['# ', '```', '- ', '1. ', '>', '#\u00a0', '- \u2029x', '# \u2028']) v.renderMd('before\n' + odd + '\nafter');
});

test('a browser without a PDF viewer: the words stand on the page colour, not on the white of the paper (ORCH-6547)', () => {
  const css = require('node:fs').readFileSync(require('node:path').join(__dirname, '../../../workspace/src/orch_ui/static/fileviewer.css'), 'utf8');
  assert.match(css, /\.fv-frame>\.fv-fallback\{[^}]*min-height:100%[^}]*background:var\(--surface\)/);
});
