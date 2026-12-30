const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = name => fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web', name), 'utf8');
const source = read('pages/newticket.js');

// Small DOM harness: use the production dialog lifecycle, including its close/render listener.
class Node {
  constructor(tag, cls = '', text = '') { this.tag = tag; this.className = cls; this.textContent = text; this.children = []; this.listeners = {}; this.dataset = {}; this.value = ''; this.isConnected = true; }
  append(...nodes) { for (const n of nodes) { n.parent?.children.splice(n.parent.children.indexOf(n), 1); n.parent = this; this.children.push(n); } }
  prepend(...nodes) { const old = [...this.children]; for (const n of old) n.parent = null; this.children = []; this.append(...nodes, ...old); }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  get firstChild() { return this.children[0]; }
  after(...nodes) { const p = this.parent, at = p.children.indexOf(this) + 1; for (const n of nodes) { n.parent?.children.splice(n.parent.children.indexOf(n), 1); n.parent = p; } p.children.splice(at, 0, ...nodes); }
  setAttribute(k, v) { this[k] = v; }
  removeAttribute(k) { delete this[k]; }
  addEventListener(k, fn) { (this.listeners[k] ||= []).push(fn); }
  async fire(k, extra = {}) { const e = {preventDefault() { this.prevented = true; }, ...extra}; for (const fn of this.listeners[k] || []) await fn(e); return e; }
  click() { return this.fire('click'); }
  setCustomValidity(s) { this.validity = s; }
  reportValidity() { return !walk(this).some(n => n.validity || (n.required && !n.value)); }
  focus() {}
  dispatchEvent(e) { return this.fire(e.type); }
  contains(n) { return walk(this).includes(n); }
  remove() { this.isConnected = false; this.parent.children.splice(this.parent.children.indexOf(this), 1); }
}
const walk = n => [n, ...n.children.flatMap(walk)];
function setup() { return setupWith(null); }
// ORCH-1852: Start now is offered only when the workspace has a helper.
const HELPER = {agents:[{name:'claude', label:'Claude'}]};
const startNow = s => walk(s.d).find(n => n.textContent === 'Start now');
const saveBtn = s => walk(s.d).find(n => n.type === 'submit');
const text = n => walk(n).map(x => x.textContent).join('');
// Press Start now and wait until the submit it causes has finished.
async function pressStart(s) { const button = startNow(s), real = s.form.requestSubmit; s.form.requestSubmit = () => {}; await button.click(); s.form.requestSubmit = real; await s.form.fire('submit'); return button; }
const ONE_HELPER = HELPER;
function setupWith(settings, extra = {}, globals = {}) {
  const body = new Node('body'), calls = [], revoked = [], toasts = [], items = [];
  const c = {Blob, TextDecoder, Uint8Array, btoa, serial:0, locks:new Set(), mounts:new Map(), nodeKey:() => '', clean:x => x,
    el:(...args) => new Node(...args), document:{body, activeElement:null}, render:() => { c.renders++; }, renders:0,
    sizeText:n => n + ' B', URL:{createObjectURL:() => 'blob:test', revokeObjectURL:x => revoked.push(x)},
    FileReader:class { readAsDataURL() { this.result = 'data:image/png;base64,YQ=='; this.onload(); } },
    tickets:() => items, ticketOf:() => null, refresh:async () => {}, location:{hash:''}, href:id => '#ticket/' + id,
    act:async (op, args) => { calls.push({op, args}); if (op === 'ticket.new') items.push({id:'new', title:args.title}); return {ok:true, state:{attached:{failed:['bad.txt']}}}; },
    window:{DashHelpers:{scrubText:x => x}, orch:{open:d => { d.open = true; }, close:async d => { d.open = false; await d.fire('close'); }, toast:(...x) => toasts.push(x)}, ...extra}};
  c.button = (text, cls, fn) => { const b = c.el('button', cls, text); b.type = 'button'; b.addEventListener('click', fn); return b; };
  if (settings) c.state = {settings};
  Object.assign(c, globals);
  vm.createContext(c);
  const app = read('app.js');
  vm.runInContext(app.slice(app.indexOf('function dialog('), app.indexOf("document.getElementById('new-ticket')")), c);
  vm.runInContext(source, c); c.ticketForm();
  const d = body.children[0], nodes = walk(d), input = nodes.find(n => n.name === 'text'), form = nodes.find(n => n.tag === 'form');
  const picker = nodes.find(n => n.type === 'file');
  const paste = text => input.fire('paste', {clipboardData:{getData:() => text}});
  const drop = files => form.fire('drop', {dataTransfer:{files}});
  const chips = () => walk(d).filter(n => n.className.includes('new-ticket-file-main'));
  return {c, body, d, input, form, picker, paste, drop, chips, calls, revoked, toasts};
}
test('file validation, first nonempty title, and base64 stripping', () => {
  const c = setup().c;
  for (const ext of ['txt','md','csv','tsv','json','log','yml','yaml','toml','ini','png','jpg','jpeg','gif','webp','pdf','docx','xlsx','pptx','odt','ods','odp','rtf']) assert.ok(c.ticketFileType('X.' + ext.toUpperCase()));
  // ORCH-3941: any other type is kept as it is; a program or an Office file with macros is refused
  for (const ext of ['html','svg','zip','sql','py','ipynb']) { assert.equal(c.ticketFileType('x.' + ext), 'file'); assert.equal(c.ticketFileError({name:'x.' + ext,size:1}, []), ''); }
  for (const ext of ['exe','doc','docm','pptm','XLSM']) assert.equal(c.ticketFileError({name:'x.' + ext,size:1}, []), 'x.' + ext + ': a program or an Office file with macros cannot be added');
  assert.equal(c.ticketFileError({name:'noext',size:1}, []), 'noext: the file needs a name with a type at the end');
  assert.equal(c.ticketFileError({name:'x.pdf',size:20*1024*1024}, []), '');  // ORCH-2742
  assert.equal(c.ticketFileError({name:'x.pdf',size:25*1024*1024+1}, []), 'x.pdf is over 25 MB');
  assert.equal(c.ticketFileError({name:'x.md',size:25*1024*1024+1}, []), 'x.md is over 25 MB');
  assert.equal(c.ticketFileError({name:'x.md',size:20*1024*1024}, []), '');
  assert.equal(c.ticketFileError({name:'x.md',size:1}, Array(12).fill({size:1})), '');  // no file-count limit
  assert.equal(c.ticketFileError({name:'x.md',size:25*1024*1024}, [{size:80*1024*1024}]), 'Files are over 100 MB');
  assert.equal(c.ticketTextTitle('\n  hello\r\nworld', 3), 'he…');
  assert.equal(c.ticketTextTitle('let me add like a "Release" Tag to the properties of a ticket and then for e.g. on the ticket page group them', 80), 'let me add like a "Release" Tag to the properties of a ticket…');  // ORCH-62
  assert.equal(c.ticketTextTitle('  \n ', 80), '');
  assert.equal(c.ticketBase64('data:image/png;base64,YQ=='), 'YQ==');
});
test('long paste appends, previews safely, closes independently, and submits full text', async () => {
  const s = setup(), text = '<script>no</script>\n' + 'x'.repeat(210000);
  assert.equal((await s.paste(text)).prevented, true);
  await s.paste('y'.repeat(1501));
  assert.equal(s.input.value, ''); assert.equal(s.input.required, false);
  s.input.value = 'Extra sentence'; await s.input.fire('input');
  await s.chips()[0].click();
  const preview = s.body.children[1];
  assert.equal(walk(preview).find(n => n.tag === 'pre').textContent, text.slice(0, 200000));
  await walk(preview).find(n => n.textContent === 'Close').click();
  assert.equal(s.body.children.length, 1); assert.equal(s.d.open, true); assert.equal(s.c.renders, 1);
  assert.equal(s.input.value, 'Extra sentence'); assert.equal(s.chips().length, 1);
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.long_text, text + '\n\n' + 'y'.repeat(1501));
  assert.equal(s.calls[0].args.title, 'Extra sentence');
  assert.equal(s.calls[0].args.note, undefined);
  assert.equal(s.calls.length, 1, 'no helper: nothing is prepared or started');
  assert.ok(s.toasts.some(x => x[0] === 'The ticket was created. Not saved: bad.txt' && x[1] === 'error'));
});
test('typed long text becomes note.md and removal restores required validity', async () => {
  const s = setup(); await s.paste('x'.repeat(1501));
  await walk(s.d).find(n => n['aria-label'] === 'Remove pasted text').click();
  assert.equal(s.input.required, true); assert.equal(s.form.reportValidity(), false);
  s.input.value = '\n' + 'a'.repeat(1800); await s.input.fire('input');
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.title.length, 80); assert.equal(s.calls[0].args.long_text, '\n' + 'a'.repeat(1800));
  assert.equal(s.calls[0].args.note, undefined);
});
test('file reads finish before submission; previews and URL cleanup work', async () => {
  const s = setup();
  await s.drop([{name:'readme.md',size:10,arrayBuffer:async () => new TextEncoder().encode('<b>raw</b>').buffer}, {name:'photo.png',size:1}]);
  // Drain the file-reading queue using a submit that is blocked after reads.
  walk(s.d).find(n => n.type === 'submit').disabled = true;
  await s.form.fire('submit');
  assert.equal(s.chips().length, 2);
  await s.chips()[1].click();
  const preview = s.body.children[1];
  assert.equal(walk(preview).find(n => n.tag === 'img').src, 'blob:test');
  await walk(preview).find(n => n.textContent === 'Close').click();
  assert.deepEqual(s.revoked, []);
  walk(s.d).find(n => n.type === 'submit').disabled = false;
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.title, 'readme');
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls[0].args.files)), [{name:'readme.md',text:'<b>raw</b>'},{name:'photo.png',data:'YQ=='}]);
  assert.deepEqual(s.revoked, ['blob:test']);
});
test('ORCH-2742: a dropped PDF is kept as a file, its chip says so, and it is sent as data', async () => {
  const s = setup();
  assert.ok(!s.picker.accept, 'any type can be picked (ORCH-3941)');
  await s.drop([{name:'orch-sandbox-ueberblick.pdf', size:3}]);
  walk(s.d).find(n => n.type === 'submit').disabled = true;
  await s.form.fire('submit');
  assert.equal(walk(s.d).find(n => n.className.includes('new-ticket-file-error')).textContent, '');
  assert.equal(s.chips().length, 1);
  assert.ok(walk(s.chips()[0]).some(n => n.textContent === 'PDF'));
  await s.chips()[0].click();
  const preview = s.body.children[1];
  assert.match(text(preview), /kept as it is with the ticket/);
  assert.equal(walk(preview).find(n => n.tag === 'pre'), undefined);
  await walk(preview).find(n => n.textContent === 'Close').click();
  s.input.value = 'Look at the overview';
  walk(s.d).find(n => n.type === 'submit').disabled = false;
  await s.form.fire('submit');
  const sent = s.calls.find(x => x.op === 'ticket.new');
  assert.deepEqual(JSON.parse(JSON.stringify(sent.args.files)), [{name:'orch-sandbox-ueberblick.pdf', data:'YQ=='}]);
});
test('short paste and text drops use browser defaults; rejected files stay inline', async () => {
  const s = setup(); assert.equal((await s.paste('short')).prevented, undefined);
  assert.equal((await s.drop([])).prevented, undefined);
  await s.drop([{name:'bad.exe',size:1}]); await s.form.fire('submit');
  assert.match(walk(s.d).find(n => n.className.includes('new-ticket-file-error')).textContent, /a program or an Office file with macros cannot be added/);
  assert.equal(s.calls.length, 0);
});
test('textarea title takes priority when typed long text follows a pasted note', async () => {
  const s = setup(); await s.paste('Original\n' + 'a'.repeat(1501));
  s.input.value = 'New title\n' + 'b'.repeat(1501); await s.input.fire('input');
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.title, 'New title');
  assert.equal(s.calls[0].args.long_text, 'Original\n' + 'a'.repeat(1501) + '\n\nNew title\n' + 'b'.repeat(1501));
});
test('a text file that is not UTF-8 is sent as base64, unaltered; a body over 139 MB is refused plainly', async () => {
  const s = setup();
  await s.drop([{name:'latin.txt', size:3, arrayBuffer:async () => new Uint8Array([0x63, 0xe9, 0x66]).buffer}]);
  await s.form.fire('submit');
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls[0].args.files)), [{name:'latin.txt', data:btoa('c\xe9f')}]);
  const big = setup(); await big.paste('x'.repeat(1501));
  big.input.value = 'y'.repeat(145 * 1024 * 1024); await big.input.fire('input');
  await big.form.fire('submit');
  assert.equal(big.calls.length, 0);
});
test('the agent writes the title for long or multi-line text, a short one-liner is its own title', async () => {
  const a = setup(); await a.paste('x'.repeat(1501)); await a.form.fire('submit');
  assert.equal(a.calls[0].args.title_auto, true);
  const b = setup(); b.input.value = 'Fix the login page'; await b.input.fire('input'); await b.form.fire('submit');
  assert.equal(b.calls[0].args.title_auto, false);
  const c = setup(); c.input.value = 'Fix it\nand more'; await c.input.fire('input'); await c.form.fire('submit');
  assert.equal(c.calls[0].args.title_auto, false);  // the first line is the title the person typed
  assert.equal(c.calls[0].args.title, 'Fix it');
  const d = setup(); d.input.value = 'y'.repeat(120); await d.input.fire('input'); await d.form.fire('submit');
  assert.equal(d.calls[0].args.title_auto, true);  // a long first line is clipped: the agent may write a title
});
test('a typed title stays: with a 20 KB paste or files title_auto is false and the title is kept', async () => {
  const s = setup(); s.input.value = 'Fix the login page'; await s.input.fire('input'); await s.paste('p'.repeat(20000));
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.title, 'Fix the login page');
  assert.equal(s.calls[0].args.title_auto, false);
  assert.equal(s.calls[0].args.long_text.length >= 20000, true);
  const u = setup(); await u.paste('p'.repeat(20000)); await u.form.fire('submit');  // nothing typed: the title comes from the paste
  assert.equal(u.calls[0].args.title_auto, true);
});

test('Show me the plan first is a plain box; Start now creates a plan-first ticket and starts it', async () => {
  const s = setupWith(HELPER);
  s.form.requestSubmit = () => s.form.fire('submit');
  s.input.value = 'Make a plan'; await s.input.fire('input');
  const box = walk(s.d).find(n => n.name === 'plan_first');
  assert.equal(box.type, 'checkbox');
  box.checked = true;
  await pressStart(s);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(s.calls[0].op, 'ticket.new');
  assert.equal(s.calls[0].args.plan_first, true);
  assert.equal(JSON.stringify(s.calls[1]), JSON.stringify({op:'run.start', args:{ticket:'new'}}));
  const saved = setupWith(HELPER);  // with a helper, Save ticket keeps the plan choice for Start
  saved.input.value = 'Make a plan'; await saved.input.fire('input');
  walk(saved.d).find(n => n.name === 'plan_first').checked = true;
  await saved.form.fire('submit');
  assert.equal(saved.calls[0].args.plan_first, undefined);
  const none = setup();  // no helper: the ticket remembers it for when it starts
  none.input.value = 'Make a plan'; await none.input.fire('input');
  walk(none.d).find(n => n.name === 'plan_first').checked = true;
  await none.form.fire('submit');
  assert.equal(none.calls[0].args.plan_first, true);
});

test('Human review needed is ticked by default; unticking it sends human_review false (ORCH-424)', async () => {
  const s = setup();
  s.input.value = 'Spring campaign'; await s.input.fire('input');
  const box = walk(s.d).find(n => n.name === 'human_review');
  assert.equal(box.type, 'checkbox');
  assert.equal(box.checked, true);
  await s.form.fire('submit');
  assert.equal(s.calls[0].op, 'ticket.new');
  assert.equal(s.calls[0].args.human_review, undefined);  // on is the default: nothing to send
  const u = setup();
  u.input.value = 'Spring campaign'; await u.input.fire('input');
  walk(u.d).find(n => n.name === 'human_review').checked = false;
  await u.form.fire('submit');
  assert.equal(u.calls[0].args.human_review, false);
});

test('with the Auto Reviewer on, Human review needed starts unticked; ticking it sends human_review true (ORCH-424)', async () => {
  const s = setupWith({auto_reviewer_on:true});
  s.input.value = 'Spring campaign'; await s.input.fire('input');
  const box = walk(s.d).find(n => n.name === 'human_review');
  assert.equal(box.checked, false);
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.human_review, undefined);  // the workspace default: nothing to send
  const u = setupWith({auto_reviewer_on:true});
  u.input.value = 'Spring campaign'; await u.input.fire('input');
  walk(u.d).find(n => n.name === 'human_review').checked = true;
  await u.form.fire('submit');
  assert.equal(u.calls[0].args.human_review, true);
});

test('long typed text moved to a chip on submit shrinks the text box back', async () => {
  const s = setup();
  s.input.style = {};
  Object.defineProperty(s.input, 'scrollHeight', {get() { return this.value ? 1000 : 0; }});
  s.input.value = 'y'.repeat(1600); await s.input.fire('input');
  assert.equal(s.input.style.height, '480px');
  await s.form.fire('submit');
  assert.equal(s.input.value, '');
  assert.equal(s.input.style.height, 'auto');
});

test('Save ticket is the one filled button; Start now sits beside it only with a helper; neither sends plan_first by default', async () => {
  const labels = d => walk(d).filter(n => n.tag === 'button' && /btn|outline|primary/.test(n.className)).map(n => n.textContent);
  assert.deepEqual(labels(setup().d).filter(x => /Save|Start/.test(x)), ['Save ticket'], 'no helper: no Start that could only fail');
  const h = setupWith(HELPER);
  assert.deepEqual(labels(h.d).filter(x => /Save|Start/.test(x)), ['Save ticket', 'Start now']);
  assert.match(saveBtn(h).className, /primary/); assert.doesNotMatch(startNow(h).className, /primary/);  // the costly one is never the filled default
  for (const label of ['Save ticket', 'Start now']) {
    const s = setupWith(HELPER);
    s.form.requestSubmit = () => s.form.fire('submit');
    s.input.value = 'Work'; await s.input.fire('input');
    if (label === 'Start now') await pressStart(s); else { await saveBtn(s).click(); await s.form.fire('submit'); }
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(s.calls[0].args.plan_first, undefined);
    assert.equal(s.calls.length, 2);
    // ORCH-738: Start now starts the helper; Save ticket only asks for the ticket to be prepared
    assert.equal(JSON.stringify(s.calls[1]), JSON.stringify({op:'run.start', args:label === 'Start now' ? {ticket:'new'} : {ticket:'new', prepare:true}}));
  }
});

test('attach is a link, drops land anywhere on the form, pasted text reads in pages', async () => {
  const s = setup();
  assert.ok(walk(s.d).some(n => n.textContent === '＋ Add files' && n.className.includes('new-ticket-attach')));
  assert.equal(s.input.rows, 3);
  assert.equal((await s.form.fire('drop', {dataTransfer:{files:[{name:'plan.md', size:3, arrayBuffer:async () => new TextEncoder().encode('abc').buffer}]}})).prevented, true);
  await s.paste('x'.repeat(9000));
  walk(s.d).find(n => n.type === 'submit').disabled = true; await s.form.fire('submit');
  const labels = s.chips().map(n => n.children.map(c => c.textContent).join('|'));
  assert.deepEqual(labels, ['MD|Pasted text (about 3 pages)', 'MD|plan.md|3 B']);  // ORCH-2162: each chip says its kind
  assert.equal(s.c.pastedLabel('x'.repeat(100)), 'Pasted text (about 1 page)');
});

test('helper choice: only the helpers this workspace has, by name only, distinct labels, default first', () => {
  const c = setup().c;
  const hs = c.ticketHelpers({agents:[{name:'claude', label:'Helper', found:true}, {name:'codex', label:'Helper', chosen:true, found:true, description:'Builds code'}, {name:'gone', found:false}, {name:'copilot', label:'Copilot', status:'not found'}, {name:'claude', label:'Helper'}]});
  assert.deepEqual([...hs.map(h => h.name)], ['codex', 'claude']);
  assert.equal(new Set(hs.map(h => h.label.toLowerCase())).size, 2);
  assert.equal(hs[0].description, undefined, 'owner, 25 Nov: no "good at" line');
  assert.equal(c.ticketHelpers(null).length, 0);
});
test('several helpers: a short list, each once, no "good at" line; a non-default choice is the owner and names the lines. One helper or none: no box', async () => {
  const s = setupWith({agents:[{name:'claude', label:'Claude', chosen:true}, {name:'codex', label:'Codex', description:'Websites and code'}, {name:'copilot', label:'Copilot', found:false}]});
  const radios = walk(s.d).filter(n => n.name === 'helper');
  assert.deepEqual(radios.map(r => r.value), ['claude', 'codex'], 'a helper not found here is not offered');
  assert.equal(radios[0].checked, true);
  const box = walk(s.d).find(n => n.className.includes('new-ticket-helper'));
  assert.doesNotMatch(text(box), /Websites and code/);
  assert.match(text(box), /^HelperClaudeDefaultCodex$/);
  const lines = () => walk(s.d).filter(n => n.className.includes('new-ticket-what')).map(n => n.textContent);
  assert.deepEqual(lines(), ['Saving uses a little paid helper time: your helper writes a short plan. The work does not start.', 'Your helper begins at once. This uses paid helper time.']);
  radios[0].checked = false; radios[1].checked = true; await radios[1].fire('change');
  assert.deepEqual(lines(), ['Saving uses a little paid helper time: your helper writes a short plan. The work does not start.', 'Your helper begins at once. This uses paid helper time.']);
  assert.match(text(walk(s.d).find(n => n.className.includes('new-ticket-plan'))), /Your helper waits for your OK before work begins\./);
  s.input.value = 'Work'; await s.input.fire('input'); await s.form.fire('submit');
  assert.equal(s.calls[0].args.owner, 'agent:codex');
  const one = setupWith({agents:[{name:'claude', label:'Claude'}]});
  assert.equal(walk(one.d).some(n => n.name === 'helper'), false);
  assert.equal(walk(one.d).some(n => n.className === 'new-ticket-helper-fixed' || n.className.includes('new-ticket-helper')), false, 'ORCH-3743: one helper, no box with its tool name');
  const same = setupWith({agents:[{name:'helper', label:'Helper'}]});
  assert.equal(walk(same.d).some(n => n.className === 'new-ticket-helper-fixed' || n.className.includes('new-ticket-helper')), false, 'no dead Helper / Helper row');
  assert.match(text(walk(same.d).find(n => n.className.includes('new-ticket-what'))), /^Saving uses a little paid helper time: your helper writes a short plan\./);
  const none = setupWith({agents:[]});
  assert.equal(walk(none.d).some(n => n.name === 'helper' || n.className === 'new-ticket-helper-fixed'), false);
  assert.match(text(walk(none.d).find(n => n.className.includes('new-ticket-what'))), /No helper is set up yet, so nothing starts/);
  assert.equal(walk(none.d).find(n => n.textContent === 'Set up a helper').href, '#settings/helper');
  // ORCH-5110: the list is empty because config.toml cannot be read: the file and the fix, not "no helper"
  const bad = setupWith({agents:[{name:'claude', label:'Claude'}], file_problem:{file:'.orch/config.toml', line:1, text:'The settings file .orch/config.toml cannot be read: line 1 is not valid.', fix:'Correct line 1.'}});
  const said = text(walk(bad.d).find(n => n.className.includes('new-ticket-what')));
  assert.equal(said, 'The settings file .orch/config.toml cannot be read: line 1 is not valid. Correct line 1. Until then a ticket cannot be saved.');
  assert.ok(!walk(bad.d).some(n => ['Set up a helper', 'Start now'].includes(n.textContent)));
});
test('due date uses the shared date picker; the chosen day is sent with the ticket', async () => {
  const seen = [], s = setupWith(ONE_HELPER, {UI:{date:(value, toggle) => seen.push([value, toggle])}});
  const toggle = walk(s.d).find(n => n.className.includes('new-ticket-date-toggle'));
  assert.equal(toggle.textContent, 'No date');
  assert.deepEqual(seen.map(([value, t]) => [value.type, value.name, t === toggle]), [['hidden', 'due', true]]);
  seen[0][0].value = '2026-11-20';
  s.input.value = 'Work'; await s.input.fire('input'); await s.form.fire('submit');
  assert.equal(s.calls[0].args.due, '2026-11-20');
  assert.ok(setup().d, 'without the shared picker the window still opens');
});
test('window closes through the shared overlay; an empty submit shows the plain message', async () => {
  const s = setup();
  await s.form.fire('submit');
  assert.equal(walk(s.d).find(n => n.role === 'alert' && n.className === 'bad').textContent, 'Describe what needs doing before you continue.');
  assert.equal(s.calls.length, 0);
  assert.ok(!walk(s.d).some(n => /^Close/.test(n['aria-label'] || '')), 'the Close button comes from the shared overlay, not from the page');
  assert.match(s.d.className, /ui-bottom-close/, 'the dialog has its own Cancel at the bottom, so the overlay adds no top Close');
  await s.c.window.orch.close(s.d); assert.equal(s.d.open, false);
});

// Owner feedback 14 Nov (sweep d-new-ticket): the box starts small and grows; Start opens the new ticket, Save stays on the list.
test('the text box starts at 3 rows; Start now and Save ticket both open the new ticket', async () => {
  assert.equal(setup().input.rows, 3);
  for (const label of ['Start now', 'Save ticket']) {
    const s = setupWith(HELPER);
    s.form.requestSubmit = () => s.form.fire('submit');
    s.input.value = 'Work'; await s.input.fire('input');
    if (label === 'Start now') await pressStart(s); else { await saveBtn(s).click(); await s.form.fire('submit'); }
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(s.c.location.hash, '#ticket/new', label);
    if (label !== 'Start now') assert.ok(s.toasts.some(x => /^Saved/.test(x[0])), 'Save ticket says it saved');
  }
});

test('a pasted screenshot becomes a chip and goes into ticket.new; short text paste is not intercepted', async () => {
  const shot = {name:'Screenshot 18-30.png', size:3};
  const s = setupWith(ONE_HELPER, {UI:{pastedFiles:e => Array.from(e.clipboardData.files || [])}});
  const e = await s.input.fire('paste', {clipboardData:{files:[shot], getData:() => ''}});
  assert.equal(e.prevented, true);
  walk(s.d).find(n => n.type === 'submit').disabled = true; await s.form.fire('submit');  // drain the read queue
  assert.equal(s.chips().length, 1);
  walk(s.d).find(n => n.type === 'submit').disabled = false; await s.form.fire('submit');
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls[0].args.files)), [{name:'Screenshot 18-30.png', data:'YQ=='}]);
  const t = setupWith(ONE_HELPER, {UI:{pastedFiles:e => Array.from(e.clipboardData.files || [])}});
  assert.equal((await t.input.fire('paste', {clipboardData:{files:[], getData:() => 'short'}})).prevented, undefined);
});

test('UI.pastedFiles gives pasted image.png a readable unique name and leaves other files alone', () => {
  const root = path.join(__dirname, '../../../workspace/src/orch_ui/static/components.js');
  class F { constructor(parts, name, o = {}) { this.name = name; this.type = o.type; } }
  const w = {}, c = {window:w, document:{addEventListener() {}, querySelector() {}, querySelectorAll() { return []; }}, File:F, navigator:{}, setTimeout, clearTimeout};
  vm.createContext(c); vm.runInContext(fs.readFileSync(root, 'utf8'), c);
  const ev = files => ({clipboardData:{files}});
  const a = new F([], 'image.png', {type:'image/png'}), b = new F([], 'image.png', {type:'image/png'}), doc = new F([], 'notes.txt');
  const out = w.UI.pastedFiles(ev([a, b, doc]));
  assert.match(out[0].name, /^Screenshot \d\d-\d\d\.png$/);
  assert.match(out[1].name, /^Screenshot \d\d-\d\d \(2\)\.png$/);
  assert.equal(out[2], doc);
  assert.equal(w.UI.pastedFiles({clipboardData:{getData: () => 'x'}}).length, 0);
});
test('b4: Save ticket says Saving… at once, then the ticket opens', async () => {
  const s = setup();
  s.form.requestSubmit = () => s.form.fire('submit');
  let release; const hold = new Promise(r => { release = r; });
  const base = s.c.act; s.c.act = async (op, args) => { if (op === 'ticket.new') await hold; return base(op, args); };
  s.input.value = 'Work'; await s.input.fire('input');
  const node = saveBtn(s);
  await node.click(); const pending = s.form.fire('submit');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(node.textContent, 'Saving…');
  assert.equal(node.disabled, true);
  release(); await pending; await new Promise(resolve => setImmediate(resolve));
  assert.equal(s.c.location.hash, '#ticket/new');
});
test('ORCH-8: the new ticket opens by the id in the reply, even when orch changed its title', async () => {
  const s = setup();
  // Cut to 80 characters right after a space, with a file: the dialog used to look for "… this " and find nothing.
  s.c.act = async (op, args) => { s.calls.push({op, args}); if (op === 'ticket.new') s.c.tickets().push({id:'t_new123', title:args.title.trim() + ' (renamed)'}); return {ok:true, state:{created:{id:'t_new123'}}}; };
  await s.drop([{name:'Screenshot 08-19.png',size:1}]);
  s.input.value = 'add a option that when a user does first orch init it adds a default task, this default task'; await s.input.fire('input');
  await s.form.fire('submit');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(s.calls[0].args.title, 'add a option that when a user does first orch init it adds a default task, this…');  // ORCH-62: a cut ends with …
  assert.equal(s.c.location.hash, '#ticket/t_new123');
  assert.ok(!walk(s.d).some(n => /could not be found/.test(n.textContent)));
});
test('ORCH-8: an older reply without the id still finds the ticket by its title (no trailing space)', async () => {
  const s = setup();
  s.c.act = async (op, args) => { s.calls.push({op, args}); if (op === 'ticket.new') s.c.tickets().push({id:'t_old1', title:args.title}); return {ok:true, state:{}}; };
  await s.drop([{name:'photo.png',size:1}]);
  s.input.value = 'x'.repeat(79) + ' and more words after the cut'; await s.input.fire('input');
  await s.form.fire('submit');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(s.calls[0].args.title, 'x'.repeat(79) + '…');  // ORCH-62: a cut ends with …
  assert.equal(s.c.location.hash, '#ticket/t_old1');
});

// ORCH-14: several tickets at once. The box is the main ticket; each step becomes a ticket under it with its own files.
const stepBoxes = s => walk(s.d).filter(n => n.className.split(' ').includes('new-ticket-step'));
const addStepButton = s => walk(s.d).find(n => n.className.includes('new-ticket-add-step'));
test('ORCH-14: Make it an epic adds numbered ticket boxes; Remove takes one out and renumbers', async () => {
  const s = setup();
  const help = walk(s.d).find(n => /Each part becomes its own ticket inside this one/.test(n.textContent));
  assert.equal(stepBoxes(s).length, 0); assert.equal(help.hidden, true);
  assert.equal(addStepButton(s).textContent, '＋ Split into parts');
  await addStepButton(s).click(); await addStepButton(s).click(); await addStepButton(s).click();
  assert.deepEqual(stepBoxes(s).map(b => walk(b).find(n => n.className.includes('new-ticket-step-name')).textContent), ['Part 1', 'Part 2', 'Part 3']);  // ORCH-2162: one word, part
  assert.equal(help.hidden, false); assert.equal(addStepButton(s).textContent, '＋ Add another part');
  await walk(stepBoxes(s)[0]).find(n => n['aria-label'] === 'Remove part 1').click();
  assert.deepEqual(stepBoxes(s).map(b => walk(b).find(n => n.tag === 'textarea')['aria-label']), ['Part 1: what needs doing?', 'Part 2: what needs doing?']);
  // the first press sits beside Add files; with parts, "Add another part" follows the last part
  assert.ok(addStepButton(s).parent.className.includes('new-ticket-step-foot'));
  await walk(stepBoxes(s)[0]).find(n => n['aria-label'] === 'Remove part 1').click(); await walk(stepBoxes(s)[0]).find(n => n['aria-label'] === 'Remove part 1').click();
  assert.ok(addStepButton(s).parent.className.includes('new-ticket-file-bar'));
});
test('ORCH-14: Start now makes the epic, then one ticket inside it per box with its own files; only the epic starts', async () => {
  const s = setupWith(HELPER, {UI:{pastedFiles:e => Array.from(e.clipboardData.files || [])}});
  s.form.requestSubmit = () => s.form.fire('submit');
  s.c.act = async (op, args) => { s.calls.push({op, args}); if (op === 'ticket.new') { const id = 't_' + s.calls.length; s.c.tickets().push({id, title:args.title}); return {ok:true, state:{created:{id}}}; } return {ok:true}; };
  s.input.value = 'Dashboard fixes'; await s.input.fire('input');
  await addStepButton(s).click(); await addStepButton(s).click(); await addStepButton(s).click();
  const [one, two, empty] = stepBoxes(s);
  walk(one).find(n => n.tag === 'textarea').value = 'Fix the header\nIt overlaps the menu';
  await one.fire('drop', {dataTransfer:{files:[{name:'header.png', size:1}]}, stopPropagation() { this.stopped = true; }});
  const twoText = walk(two).find(n => n.tag === 'textarea'); twoText.value = 'Larger buttons';
  assert.equal((await twoText.fire('paste', {clipboardData:{files:[{name:'Screenshot 09-13.png', size:1}], getData:() => ''}})).prevented, true);
  assert.equal(walk(empty).find(n => n.tag === 'textarea').value, '');
  await walk(empty).find(n => n.textContent === 'Remove').click();  // ORCH-156: an empty box is refused, not skipped
  await pressStart(s);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(s.calls.map(c => c.op), ['ticket.new', 'ticket.new', 'ticket.new', 'run.start']);
  assert.equal(s.calls[0].args.title, 'Dashboard fixes'); assert.equal(s.calls[0].args.epic, true); assert.equal(s.calls[0].args.parent, undefined); assert.equal(s.calls[0].args.files, undefined);
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls[1].args)), {title:'Fix the header', title_auto:false, note:'Fix the header\nIt overlaps the menu', files:[{name:'header.png', data:'YQ=='}], parent:'t_1'});
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls[2].args)), {title:'Larger buttons', title_auto:false, files:[{name:'Screenshot 09-13.png', data:'YQ=='}], parent:'t_1'});
  assert.equal(s.calls[3].args.ticket, 't_1');
  assert.equal(s.c.location.hash, '#ticket/t_1');
  assert.ok(s.toasts.some(x => x[0] === 'Ticket and its parts created'));
});
test('ORCH-14: a long ticket text is kept as its note.md; a ticket over 139 MB is refused before anything is made', async () => {
  const s = setup();
  s.input.value = 'Main'; await s.input.fire('input');
  await addStepButton(s).click();
  walk(stepBoxes(s)[0]).find(n => n.tag === 'textarea').value = 'z'.repeat(2000);
  await s.form.fire('submit');
  assert.equal(s.calls[1].args.long_text, 'z'.repeat(2000)); assert.equal(s.calls[1].args.note, undefined); assert.equal(s.calls[1].args.title_auto, true);
  const big = setup();
  big.input.value = 'Main'; await big.input.fire('input');
  await addStepButton(big).click(); await addStepButton(big).click();
  walk(stepBoxes(big)[0]).find(n => n.tag === 'textarea').value = 'small';
  walk(stepBoxes(big)[1]).find(n => n.tag === 'textarea').value = 'y'.repeat(145 * 1024 * 1024);
  await big.form.fire('submit');
  assert.equal(big.calls.length, 0);
  assert.match(walk(big.d).find(n => n.role === 'alert' && n.className === 'bad').textContent, /^Part 2 is too big/);
});
test('ORCH-14: a ticket that fails keeps the window open; pressing again sends only that one, not the epic twice', async () => {
  const s = setupWith(HELPER);
  s.form.requestSubmit = () => s.form.fire('submit');
  let failOnce = true;
  s.c.act = async (op, args) => {
    s.calls.push({op, args});
    if (op === 'ticket.new' && args.title === 'Second' && failOnce) { failOnce = false; return {ok:false, text:'busy'}; }
    if (op === 'ticket.new') { const id = 't_' + s.calls.length; s.c.tickets().push({id, title:args.title}); return {ok:true, state:{created:{id}}}; }
    return {ok:true};
  };
  s.input.value = 'Main'; await s.input.fire('input');
  await addStepButton(s).click(); await addStepButton(s).click();
  walk(stepBoxes(s)[0]).find(n => n.tag === 'textarea').value = 'First';
  walk(stepBoxes(s)[1]).find(n => n.tag === 'textarea').value = 'Second';
  const start = await pressStart(s);
  assert.equal(s.d.open, true);
  assert.equal(start.hidden, true, 'the epic exists: only the retry is left');
  assert.match(walk(s.d).find(n => n.role === 'alert' && n.className === 'bad').textContent, /not all of its parts\. Part 1: busy/);
  assert.equal(stepBoxes(s).length, 1, 'the step that was made left the list');
  assert.equal(walk(s.d).find(n => n.type === 'submit').textContent, 'Send the rest');
  await saveBtn(s).click(); await s.form.fire('submit');  // the retry keeps the first choice: Start now
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(s.calls.map(c => c.op + ':' + (c.args.title || c.args.ticket)), ['ticket.new:Main', 'ticket.new:First', 'ticket.new:Second', 'ticket.new:Second', 'run.start:t_1']);
  assert.equal(s.calls[3].args.parent, 't_1');
  assert.equal(s.d.open, false);
});
test('ORCH-156: an empty ticket box is refused with a plain message; nothing is made until it is filled or removed', async () => {
  const s = setup();
  s.input.value = 'Just one'; await s.input.fire('input');
  await addStepButton(s).click();
  await s.form.fire('submit');
  assert.deepEqual(s.calls, []);
  const error = walk(s.d).find(n => n.className === 'bad' && n.role === 'alert');
  assert.equal(error.textContent, 'Part 1 is empty. Write what needs doing in it, or remove it.');
  assert.equal(s.d.open, true);
  await walk(s.d).find(n => n.textContent === 'Remove').click();  // removed: a plain ticket, as before
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.epic, undefined);
  assert.deepEqual(s.calls.map(c => c.op), ['ticket.new']);
});
test('ORCH-156: the second of two boxes empty names Ticket 2; a filled one alone still makes the epic', async () => {
  const s = setup();
  s.input.value = 'Epic'; await s.input.fire('input');
  await addStepButton(s).click(); await addStepButton(s).click();
  const boxes = walk(s.d).filter(n => n.name === 'step');
  boxes[0].value = 'First';
  await s.form.fire('submit');
  assert.deepEqual(s.calls, []);
  assert.match(walk(s.d).find(n => n.className === 'bad').textContent, /^Part 2 is empty/);
  boxes[1].value = 'Second';
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.epic, true);
  assert.deepEqual(s.calls.filter(c => c.op === 'ticket.new').length, 3);
});
test('ORCH-156: parentChoices keeps the current parent even when it is closed', () => {
  const helpers = require('../src/orch_dashboard/web/helpers.js');
  const all = [{id:'t_a', status:'done'}, {id:'t_b', status:'done'}, {id:'t_me', parent:'t_a', status:'open'}];
  assert.deepEqual(helpers.parentChoices(all, all[2]).map(x => x.id), ['t_a']);
});

test('ORCH-185: a first line over 200 characters keeps every word; a one-sentence wish stays in the note', () => {
  const c = setup().c;
  const long = 'Please make the report page faster because the people in sales wait too long for it to open every morning ' + 'and again '.repeat(20) + 'THE-END';
  const a = c.ticketFromText(long, long, '', []);
  assert.ok(a.title.length <= 80 && a.title.endsWith('…') && a.title_auto === true);
  assert.equal(a.note, long);  // nothing dropped
  const wish = c.ticketFromText('Add a dark mode to the settings page for night work', 'Add a dark mode to the settings page for night work', '', []);
  assert.equal(wish.note, 'Add a dark mode to the settings page for night work');
  assert.equal(c.ticketFromText('Fix login', 'Fix login', '', []).note, undefined);  // a short label is only the title
});
test('ORCH-185: Cancel, Esc or Back keep the typed text; the next New ticket brings it back; a sent ticket clears it', async () => {
  const s = setup(), {c} = s;
  s.input.value = 'Draft that must not be lost'; await s.input.fire('input');
  await c.window.orch.close(s.d);  // Cancel, Esc, backdrop and Back all end here
  c.ticketForm();
  const d2 = c.document.body.children.at(-1), input2 = walk(d2).find(n => n.name === 'text');
  assert.equal(input2.value, 'Draft that must not be lost');
  assert.ok(walk(d2).some(n => n.className.includes('new-ticket-draft')));
  walk(d2).find(n => n.textContent === 'Discard').click();
  assert.equal(input2.value, '');
  await c.window.orch.close(d2);  // empty: nothing kept
  c.ticketForm();
  assert.equal(walk(c.document.body.children.at(-1)).find(n => n.name === 'text').value, '');
});
test('ORCH-185: an added picture shows a thumbnail in its chip; a text file does not', () => {
  const c = setup().c;
  const img = walk(c.ticketFileChip({name:'hero.png', type:'image', size:99, url:'blob:x'}, () => {}));
  assert.ok(img.some(n => n.tag === 'img' && n.className === 'thumbnail' && n.src === 'blob:x'));
  assert.ok(!walk(c.ticketFileChip({name:'a.txt', type:'text', size:1, text:'x'}, () => {})).some(n => n.tag === 'img'));
});
async function epicSetup(reply) {
  const s = setupWith(ONE_HELPER, {UI:{pastedFiles:e => Array.from(e.clipboardData.files || [])}});
  s.c.act = async (op, args) => { s.calls.push({op, args}); if (op === 'ticket.new') { s.c.tickets().push({id:'t_epic', title:args.title}); return {ok:true, state:{created:{id:'t_epic'}, ...reply(args)}}; } return {ok:true}; };
  s.input.value = 'Dashboard fixes'; await s.input.fire('input');
  await addStepButton(s).click(); await addStepButton(s).click();
  const [one, two] = stepBoxes(s);
  walk(one).find(n => n.tag === 'textarea').value = 'Fix the header';
  walk(two).find(n => n.tag === 'textarea').value = 'Larger buttons';
  return s;
}
test('ORCH-185: an epic and its tickets go in ONE request, none of them naming a parent', async () => {
  const s = await epicSetup(args => ({steps:{made:args.steps.map((_, index) => ({index})), failed:[]}}));
  await s.form.fire('submit');
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(s.calls.map(c => c.op), ['ticket.new'], 'Save ticket: an epic is neither prepared nor started');
  assert.equal(s.calls[0].args.epic, true);
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls[0].args.steps.map(x => [x.title, 'parent' in x]))), [['Fix the header', false], ['Larger buttons', false]]);
  assert.ok(s.toasts.some(x => /^Saved\. The ticket and its parts are open/.test(x[0])));
});
test('ORCH-185: when one ticket of the epic is not made, the window says which and pressing again sends only that one', async () => {
  const s = await epicSetup(args => ({steps:{made:[{index:0}], failed:[{index:1, message:'Too long'}]}}));
  await s.form.fire('submit');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(stepBoxes(s).length, 1, 'the ticket that was made left the list');
  const err = walk(s.d).find(n => n.className === 'bad');
  assert.match(err.textContent, /not all of its parts\. Part 2: Too long/);
  s.calls.length = 0;
  await s.form.fire('submit');
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(s.calls.map(c => c.op).slice(0, 1), ['ticket.new']);
  assert.equal(s.calls[0].args.parent, 't_epic');
  assert.equal(s.calls[0].args.title, 'Larger buttons');
});

// ORCH-1037: New ticket is its own page (#new). The form is built into the page's host, and Start shows the starting
// steps (UI.launch) before the address moves to the new ticket.
function pageSetup({fail = false, helper = true, prepare, settings} = {}) {
  const host = new Node('div'), calls = [], toasts = [], items = [], launches = [];
  const launch = o => { const l = {o, el:new Node('div', 'launch'), steps:[], finished:'', failed:false}; l.step = i => l.steps.push(i); l.warn = (i, t) => { l.warned = [i, t]; }; l.finish = t => { l.finished = t; }; l.fail = () => { l.failed = true; }; launches.push(l); return l; };
  const c = {Blob, TextDecoder, Uint8Array, btoa, setTimeout, Event, serial:0, locks:new Set(), mounts:new Map(), nodeKey:() => '', clean:x => x,
    el:(...args) => new Node(...args), document:{body:new Node('body'), activeElement:null, querySelector:() => null}, render:() => {},
    sizeText:n => n + ' B', URL:{createObjectURL:() => 'blob:test', revokeObjectURL:() => {}},
    tickets:() => items, ticketOf:() => null, refresh:async () => {}, location:{hash:'#new'}, href:id => '#ticket/' + id,
    act:async (op, args) => { calls.push({op, args}); if (op === 'ticket.new') { if (fail) return {ok:false, status:500, text:'Disk full'}; items.push({id:'new', title:args.title}); return {ok:true, state:{created:{id:'new'}}}; } return {ok:true}; },
    window:{DashHelpers:{scrubText:x => x}, matchMedia:() => ({matches:true}), UI:{launch}, orch:{toast:(...x) => toasts.push(x)}}};
  c.button = (text, cls, fn) => { const b = c.el('button', cls, text); b.type = 'button'; b.addEventListener('click', fn); return b; };
  c.h = (tag, props, ...kids) => { const n = new Node(tag, props?.className || ''); Object.assign(n.dataset, props || {}); n.append(...kids.filter(Boolean)); return n; };
  const settings_ = settings !== undefined ? settings : helper ? {...HELPER, ...(prepare === undefined ? {} : {prepare_on_save:prepare})} : null;
  if (settings_) c.state = {settings:settings_};
  vm.createContext(c);
  vm.runInContext(source, c);
  const mounted = c.ticketForm(null, {host});
  const d = host.children[0], nodes = walk(d), input = nodes.find(n => n.name === 'text'), form = nodes.find(n => n.tag === 'form');
  form.requestSubmit = () => form.fire('submit');
  return {c, host, d, input, form, mounted, calls, toasts, launches};
}
test('ORCH-1037: New ticket is built on its own page, not in a window', () => {
  const s = pageSetup();
  assert.equal(s.d.tag, 'section'); assert.match(s.d.className, /new-ticket-on-page/);
  assert.equal(walk(s.d).find(n => n.tag === 'h1').textContent, 'New ticket');
  assert.equal(s.c.document.body.children.length, 0);  // nothing opened over the page
  assert.equal(typeof s.mounted.destroy, 'function');
});
// ORCH-6421 (draft R of ORCH-6356): one button. orch sets the ticket up on its own page (pages/ticketsetup.js); this
// page never starts or prepares it.
test('ORCH-6421: Create ticket makes the ticket with choose, hands it to the set-up view and starts nothing itself', async () => {
  const s = pageSetup(), begun = [];
  s.c.setupBegin = id => begun.push(id);
  s.input.value = 'Plan the autumn newsletter'; await s.input.fire('input');
  await saveBtn(s).click(); await s.form.fire('submit');
  assert.deepEqual(s.calls.map(x => x.op), ['ticket.new'], 'no prepare and no start from here');
  assert.equal(s.calls[0].args.choose, true);
  assert.deepEqual(begun, ['new']);
  assert.equal(s.launches.length, 0, 'the ticket opens at once, no saving moment in between');
  assert.equal(s.c.location.hash, '#ticket/new');
  assert.deepEqual(s.toasts, []);
});
test('ORCH-6421: a held Cmd+Enter makes one ticket', async () => {
  const s = pageSetup(); let asked = 0; s.form.requestSubmit = () => { asked++; };
  s.input.value = 'Plan it'; await s.input.fire('input');
  await s.form.fire('keydown', {key:'Enter', metaKey:true});
  await s.form.fire('keydown', {key:'Enter', metaKey:true, repeat:true});
  assert.equal(asked, 1);
});
test('ORCH-6421: a ticket in parts is only made: nothing is chosen, nothing starts, and the line says so', async () => {
  const s = pageSetup();
  s.input.value = 'Autumn campaign'; await s.input.fire('input');
  await walk(s.d).find(n => n.textContent === '＋ Split into parts').click();
  const part = walk(s.d).find(n => n.name === 'step'); part.value = 'Write the mail'; await part.fire('input');
  assert.equal(text(whatOf(s)), 'Makes the ticket and its parts. Nothing starts yet.');
  await s.form.fire('submit');
  assert.ok(s.calls.length && s.calls.every(x => x.op === 'ticket.new' && x.args.choose === undefined));
});
test('ORCH-1037: a refused ticket brings the form back with the reason, the text kept', async () => {
  const s = pageSetup({fail:true});
  s.input.value = 'Plan it'; await s.input.fire('input');
  await s.form.fire('submit');
  assert.ok(!s.form.hidden); assert.equal(saveBtn(s).textContent, 'Create ticket');
  assert.equal(s.input.value, 'Plan it');
  assert.ok(walk(s.d).some(n => n.textContent === 'Disk full'));
  assert.equal(s.c.location.hash, '#new');
});
test('ORCH-1037: Cancel goes back to the page it came from; leaving keeps the unsent text', async () => {
  const s = pageSetup();
  s.c.location.hash = '#tickets'; s.c.openNewTicket();
  assert.equal(s.c.location.hash, '#new');
  s.input.value = 'Half typed';
  await walk(s.d).find(n => n.textContent === 'Cancel').click();
  assert.equal(s.c.location.hash, '#tickets');
  await s.mounted.destroy();
  assert.equal(vm.runInContext('ticketDraft', s.c).text, 'Half typed');
});
test('ORCH-1037: a form left while saving never moves the person later', async () => {
  const s = pageSetup();
  let release; const act = s.c.act;
  s.c.act = async (op, args) => { if (op === 'ticket.new') await new Promise(r => { release = r; }); return act(op, args); };
  s.input.value = 'Plan it'; await s.input.fire('input');
  const sent = s.form.fire('submit');
  await new Promise(r => setTimeout(r, 0));
  await s.mounted.destroy();  // the person left; then came back to #new (a fresh form)
  s.c.setupBegin = () => {};
  release(); await sent;
  assert.equal(s.c.location.hash, '#new');
  assert.ok(s.toasts.some(x => x[0] === 'Ticket created'));
});

// ORCH-1842 / ORCH-1852 / ORCH-2162 (option A): capture first. The request, its files and parts; then Save ticket and
// Start now side by side, one line under each; the helper and the optional settings in their own boxes.
const requestRow = s => walk(s.d).find(n => n.className === 'new-ticket-buttons');
const buttonsOf = n => walk(n).filter(b => b.tag === 'button' && /btn|outline|primary|ghost/.test(b.className)).map(b => b.textContent);
const whatOf = s => walk(s.d).find(n => n.className.includes('new-ticket-what'));
test('ORCH-1852: with no helper, one sentence and Save ticket make exactly one ticket; nothing optional comes first', async () => {
  const s = pageSetup({helper:false});
  const kinds = s.form.children.map(n => n.className.split(' ').find(c => /^new-ticket-(main|helper|go|more)$/.test(c)) || n.className);
  assert.deepEqual(kinds.slice(0, 3), ['new-ticket-main', 'new-ticket-go', 'new-ticket-more'], 'request, its buttons, then the options; no helper box');
  assert.match(s.form.className, /no-helper/, 'the options take the whole right column');
  const [main, go, more] = s.form.children, row = requestRow(s);
  assert.ok(walk(main).includes(s.input), 'the request comes first');
  assert.ok(walk(main).some(n => n.className.includes('new-ticket-add-step')) && walk(main).some(n => n.type === 'file'), 'files and parts sit right under the request');
  assert.deepEqual(buttonsOf(row), ['Save ticket', 'Cancel']);
  assert.match(saveBtn(s).className, /primary/);
  assert.ok(walk(go).includes(whatOf(s)), 'what Save does sits under its button');
  for (const name of ['plan_first', 'human_review', 'done_when', 'due']) assert.ok(walk(more).some(n => n.name === name), name + ' is with the options');
  assert.equal(walk(more).find(n => n.tag === 'h2').textContent, 'Optional');
  assert.match(text(whatOf(s)), /^Goes to Tickets\. No helper is set up yet, so nothing starts\./);
  assert.equal(startNow(s), undefined);
  s.input.value = 'Plan the spring campaign launch'; await s.input.fire('input');
  await saveBtn(s).click(); await s.form.fire('submit');
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls)), [{op:'ticket.new', args:{title:'Plan the spring campaign launch', title_auto:false}}]);
  assert.equal(s.launches[0].finished, 'Saved');
  assert.equal(s.c.location.hash, '#ticket/new');
});
test('ORCH-1852: no helper: Cmd+Enter saves one ticket and asks for no run', async () => {
  const s = pageSetup({helper:false});
  s.input.value = 'Order the cake'; await s.input.fire('input');
  s.form.requestSubmit = () => s.form.fire('submit');
  await s.form.fire('keydown', {key:'Enter', metaKey:true});
  await new Promise(done => setTimeout(done, 20));
  assert.deepEqual(s.calls.map(x => x.op), ['ticket.new']);  // saved, never prepared or started
  assert.deepEqual([...s.launches[0].o.steps], ['Creating the ticket', 'Opening it']);
});
test('ORCH-6421: with a helper the page is the text, its files and one button; the rest is folded under More', async () => {
  const s = pageSetup({prepare:true});
  assert.deepEqual(buttonsOf(requestRow(s)), ['Create ticket', 'Cancel']);
  assert.equal(startNow(s), undefined);
  assert.equal(text(whatOf(s)), 'orch sets it up and starts it. You can change, stop or delete it there.');
  assert.ok(walk(s.d).some(n => n.textContent === 'Ctrl or ⌘ + Enter: Create ticket.'));
  const fold = walk(s.d).find(n => n.tag === 'details');
  assert.equal(fold.children[0].textContent, 'More'); assert.ok(!fold.open);
  for (const name of ['plan_first', 'human_review', 'done_when', 'due', 'pinned']) assert.ok(walk(fold).some(n => n.name === name), name + ' is under More');
  assert.ok(walk(fold).some(n => n.textContent === '＋ Split into parts'));
  assert.ok(!walk(fold).some(n => n.textContent === '＋ Add files'), 'files stay on the page');
});
test('ORCH-6421: Show me the plan first goes with Create ticket', async () => {
  const s = pageSetup(); s.c.setupBegin = () => {};
  walk(s.d).find(n => n.name === 'plan_first').checked = true;
  s.input.value = 'Plan it'; await s.input.fire('input'); await s.form.fire('submit');
  assert.equal(s.calls[0].args.plan_first, true);
});
test('ORCH-1852: the text box has the focus on the page; restored text is saved as one ticket', async () => {
  const focused = [];
  const s = pageSetup();
  s.input.value = 'Draft for the newsletter'; await s.input.fire('input');
  await s.mounted.destroy();
  const host = new Node('div');
  const origFocus = Node.prototype.focus; Node.prototype.focus = function () { focused.push(this); };
  try { s.c.ticketForm(null, {host}); } finally { Node.prototype.focus = origFocus; }
  const d = host.children[0], input = walk(d).find(n => n.name === 'text'), form = walk(d).find(n => n.tag === 'form');
  assert.equal(focused.at(-1), input);
  assert.equal(input.value, 'Draft for the newsletter');
  assert.deepEqual(buttonsOf(walk(d).find(n => n.className === 'new-ticket-buttons')), ['Create ticket', 'Cancel']);
  s.calls.length = 0;
  await form.fire('submit');
  assert.deepEqual(s.calls.filter(x => x.op === 'ticket.new').map(x => x.args.title), ['Draft for the newsletter']);
});
test('ORCH-1852: a refused Save keeps the text; pressing Save again makes one ticket, not two', async () => {
  const s = pageSetup({helper:false});
  let refuse = true; const act = s.c.act;
  s.c.act = async (op, args) => { if (op === 'ticket.new' && refuse) { refuse = false; s.calls.push({op, args}); return {ok:false, status:500, text:'Disk full'}; } return act(op, args); };
  s.input.value = 'Plan it'; await s.input.fire('input');
  await s.form.fire('submit');
  assert.equal(s.input.value, 'Plan it'); assert.equal(saveBtn(s).textContent, 'Save ticket'); assert.equal(saveBtn(s).disabled, false);
  assert.equal(s.form.hidden, false);
  await s.form.fire('submit');
  assert.equal(s.c.tickets().length, 1);
  assert.deepEqual(s.calls.map(x => x.op), ['ticket.new', 'ticket.new']);
  assert.equal(s.c.location.hash, '#ticket/new');
});

// ORCH-3022 (owner picked draft A): a refusal for one password or token carries "Keep it as a key and save". One
// press sends the same ticket again with keep_key; the value never leaves the text box for anything else, and the
// refused text is not kept as the unsent draft.
const KEEP_REFUSAL = 'The ticket has a password or secret value in its note on line 2, so nothing was saved.';
function keepSetup(settings = null) {
  const s = setupWith(settings);
  let first = true;
  s.c.act = async (op, args) => {
    s.calls.push({op, args});
    if (op === 'ticket.new' && first) { first = false; return {ok:false, status:422, text:KEEP_REFUSAL, keepKey:'shop-hook'}; }
    if (op === 'ticket.new') s.c.tickets().push({id:'new', title:args.title});
    return {ok:true, state:{created:{id:'new'}}};
  };
  s.form.requestSubmit = () => s.form.fire('submit');
  s.input.value = 'Test the order hook\nhttps://shop.example.com/hook?token=Qz7Xp2mK9-vL4zR8sT-Wn5d';
  return s;
}
const keepBanner = s => walk(s.d).find(n => /(^| )new-ticket-key( |$)/.test(n.className));
test('ORCH-3022: the refusal offers Keep it as a key and save; one press sends keep_key and saves', async () => {
  const s = keepSetup();
  await s.input.fire('input'); await s.form.fire('submit');
  const banner = keepBanner(s);
  assert.ok(banner, 'the refusal carries the offer');
  assert.match(text(banner), /so nothing was saved\./);
  assert.match(text(banner), /It stays out of tickets, records and chats\. The text says \[key shop-hook\] instead/);
  const keep = walk(banner).find(n => n.textContent === 'Keep it as a key and save');
  assert.ok(keep && /primary/.test(keep.className));
  assert.ok(walk(banner).some(n => n.textContent === 'Remove it myself') && walk(banner).some(n => n.textContent === 'Change name'));
  assert.equal(walk(s.d).find(n => n.role === 'alert' && n.className === 'bad').textContent, '', 'no second message beside it');
  await keep.click(); await new Promise(resolve => setImmediate(resolve));
  const sent = s.calls.filter(x => x.op === 'ticket.new');
  assert.equal(sent.length, 2);
  assert.equal(sent[0].args.keep_key, undefined);
  assert.equal(sent[1].args.keep_key, 'shop-hook');
  assert.equal(sent[1].args.note, sent[0].args.note, 'the same text: the core cuts the value out');
  assert.equal(s.c.location.hash, '#ticket/new');
});
test('ORCH-3022: after Start now the button says "and start"; Change name sends the new name', async () => {
  const s = keepSetup(HELPER);
  await s.input.fire('input'); await pressStart(s);
  const banner = keepBanner(s);
  const keep = walk(banner).find(n => n.textContent === 'Keep it as a key and start');
  assert.ok(keep, 'the button repeats which one was pressed');
  await walk(banner).find(n => n.textContent === 'Change name').click();
  const name = walk(banner).find(n => n.tag === 'input');
  name.value = 'Shop Order'; await name.fire('input');
  assert.match(text(banner), /\[key shop-order\]/);
  await keep.click(); await new Promise(resolve => setImmediate(resolve));
  const sent = s.calls.filter(x => x.op === 'ticket.new');
  assert.equal(sent.at(-1).args.keep_key, 'shop-order');
  assert.ok(s.calls.some(x => x.op === 'run.start'), 'Start now still starts');
});
test('ORCH-3022: Remove it myself closes the offer; the refused text is never kept as the unsent draft', async () => {
  const s = keepSetup();
  await s.input.fire('input'); await s.form.fire('submit');
  let selected = null; s.input.setSelectionRange = (a, b) => { selected = [a, b]; };
  await walk(keepBanner(s)).find(n => n.textContent === 'Remove it myself').click();
  assert.equal(keepBanner(s), undefined);
  assert.deepEqual(selected, [20, s.input.value.length], 'line 2 is selected so it can be deleted');
  await s.c.window.orch.close(s.d);
  assert.equal(vm.runInContext('ticketDraft', s.c), null);
});
test('ORCH-3022: a refusal without a name to offer shows the plain message as before', async () => {
  const s = keepSetup();
  s.c.act = async (op, args) => { s.calls.push({op, args}); return {ok:false, status:422, text:'The ticket has two secrets, so nothing was saved. Remove it and try again.'}; };
  await s.input.fire('input'); await s.form.fire('submit');
  assert.equal(keepBanner(s), undefined);
  assert.match(walk(s.d).find(n => n.role === 'alert' && n.className === 'bad').textContent, /Remove it and try again/);
});

// ORCH-4312: the same offer for one part of an epic (the page checks every part before anything is made) and for a
// long text kept as note.md.
test('ORCH-4312: a refused part of an epic gets the offer under that part; one press sends the epic again with its key', async () => {
  const s = setup();
  s.form.requestSubmit = () => s.form.fire('submit');
  let first = true;
  s.c.act = async (op, args) => {
    s.calls.push({op, args});
    if (op === 'ticket.new' && first) { first = false; return {ok:false, status:422, text:'Part 2: The ticket has an API key in its note on line 1, so nothing was saved.', keepKey:'shop-hook', keepPart:1}; }
    if (op === 'ticket.new') { s.c.tickets().push({id:'new', title:args.title}); return {ok:true, state:{created:{id:'new'}, steps:{made:[{index:0}, {index:1}], failed:[]}}}; }
    return {ok:true};
  };
  s.input.value = 'Shop fixes'; await s.input.fire('input');
  await addStepButton(s).click(); await addStepButton(s).click();
  const [one, two] = stepBoxes(s);
  walk(one).find(n => n.tag === 'textarea').value = 'Larger buttons';
  walk(two).find(n => n.tag === 'textarea').value = 'Test https://shop.example.com/hook?token=Qz7Xp2mK9-vL4zR8sT-Wn5d';
  await s.form.fire('submit');
  assert.equal(keepBanner({d:one}), undefined, 'not under the part that passed');
  const banner = keepBanner({d:two});
  assert.ok(banner, 'the offer sits under part 2');
  assert.match(text(banner), /^Part 2: The ticket has an API key/);
  await walk(banner).find(n => n.textContent === 'Keep it as a key and save').click(); await new Promise(resolve => setImmediate(resolve));
  const sent = s.calls.filter(x => x.op === 'ticket.new');
  assert.equal(sent.length, 2);
  assert.equal(sent[1].args.keep_key, undefined, 'the epic itself keeps no key');
  assert.equal(sent[1].args.steps[0].keep_key, undefined);
  assert.equal(sent[1].args.steps[1].keep_key, 'shop-hook');
  assert.equal(s.c.location.hash, '#ticket/new');
});
test('ORCH-4312: a refused long text offers the key; Remove it myself puts the text back in the box with the line selected', async () => {
  const s = setup();
  s.form.requestSubmit = () => s.form.fire('submit');
  s.c.act = async (op, args) => { s.calls.push({op, args}); return {ok:false, status:422, text:'The ticket has an API key in its pasted text on line 3, so nothing was saved.', keepKey:'shop-hook'}; };
  const long = 'a'.repeat(1600) + '\nsecond\nhttps://shop.example.com/hook?token=Qz7Xp2mK9-vL4zR8sT-Wn5d';
  s.input.value = long; await s.input.fire('input');
  await s.form.fire('submit');
  assert.equal(s.calls[0].args.long_text, long);
  const banner = keepBanner(s);
  assert.ok(banner && walk(banner).some(n => n.textContent === 'Keep it as a key and save'));
  let selected = null; s.input.setSelectionRange = (a, b) => { selected = [a, b]; };
  await walk(banner).find(n => n.textContent === 'Remove it myself').click();
  assert.equal(s.input.value, long, 'the long text is back in the box');
  assert.ok(!walk(s.d).some(n => n['aria-label'] === 'Added files' && n.children.length), 'no note.md chip any more');
  assert.deepEqual(selected, [1608, long.length], 'line 3 is selected');
});

// ORCH-3732: the picked helper tool is not signed in: Start now is off, its line is the one sentence of every page, and
// the one Sign in sits under it; Save ticket still works. Picking a tool that is signed in turns Start now on again.
test('ORCH-3732: signed out, Start now is off with the sentence and Sign in; no terminal words', async () => {
  const H = require('../src/orch_dashboard/web/helpers.js');
  const logins = {items:[{name:'codex', label:'Codex', kind:'login', state:'renew', worked:false, helper:'codex', chosen:true, renew:true, sign_in:'codex login'}]};
  const signIns = [];
  const s = setupWith({agents:[{name:'codex', label:'Codex', chosen:true}, {name:'claude', label:'Claude'}]},
    {DashHelpers:{scrubText:x => x, helperStartReason:H.helperStartReason, helperSignedOut:H.helperSignedOut}},
    {signInAction:(item, key) => { signIns.push([item.name, key]); const b = new Node('button', 'btn outline sm', 'Sign in'); return b; }});
  s.c.state.logins = logins;
  const radios = walk(s.d).filter(n => n.name === 'helper');
  radios[0].checked = true; await radios[0].fire('change');
  const lines = () => walk(s.d).filter(n => n.className.includes('new-ticket-what')).map(n => n.textContent);
  assert.equal(startNow(s).disabled, true, 'Start now is off while Codex is not signed in');
  assert.equal(lines()[1], 'Your helper is not signed in yet. Helpers start no new work until you sign in.');
  assert.equal(lines()[0], 'Costs nothing. Goes to Tickets as you wrote it; nothing starts until you sign in.', 'no plan or cost promised');
  assert.equal(startNow(s)['aria-describedby'], 'new-ticket-start-why');
  const fix = walk(s.d).find(n => n.className === 'start-fix');
  assert.equal(fix.hidden, false); assert.equal(text(fix), 'Sign in');
  assert.deepEqual(signIns.at(-1), ['codex', 'new-ticket-sign-in']);
  assert.doesNotMatch(text(s.d), /terminal|codex login/i);
  radios[0].checked = false; radios[1].checked = true; await radios[1].fire('change');
  assert.equal(startNow(s).disabled, false, 'Claude is signed in: Start now works');
  assert.equal(lines()[1], 'Your helper begins at once. This uses paid helper time.');
  assert.equal(walk(s.d).find(n => n.className === 'start-fix').hidden, true);
});
// Outside review (ORCH-3732): a state change while a save runs never turns Start now back on (no second start).
test('ORCH-3732: Start now stays off while a save runs, also when the state changes meanwhile', async () => {
  const H = require('../src/orch_dashboard/web/helpers.js');
  const s = setupWith({agents:[{name:'claude', label:'Claude', chosen:true}]},
    {DashHelpers:{scrubText:x => x, helperStartReason:H.helperStartReason, helperSignedOut:H.helperSignedOut}});
  s.c.state.logins = {items:[]};
  assert.equal(startNow(s).disabled, false);
  saveBtn(s).disabled = true;  // what the submit sets while it saves
  vm.runInContext('newTicketSay()', s.c);
  assert.equal(startNow(s).disabled, true);
});

// ORCH-4061 (owner picked variant C of draft ORCH-4055): Start after a ticket beside Add files
const OTHERS = [
  {id:'t_old001', key:'ORCH-11', title:'Old work', status:'active', created:'2026-12-01T10:00:00Z'},
  {id:'t_new002', key:'ORCH-12', title:'Pricing page', status:'active', created:'2026-12-10T10:00:00Z'},
  {id:'t_rev003', key:'ORCH-15', title:'Price list', status:'review', created:'2026-12-02T10:00:00Z'},
  {id:'t_done04', key:'ORCH-9', title:'Finished', status:'done', created:'2026-12-11T10:00:00Z'}];
const swReal = require('../src/orch_dashboard/web/helpers.js');
const swHelpers = {DashHelpers:{scrubText:x => x, laneOf:swReal.laneOf, changesAsked:swReal.changesAsked, statusWord:swReal.statusWord}};
const swStatusWord = /^const statusWord = .*$/m.exec(read('app.js'))[0];  // the page's own word for a ticket (its chip)
const swToggle = s => walk(s.d).find(n => n.textContent === '＋ Start after a ticket');
const swBox = s => walk(s.d).find(n => n.className === 'start-when');
// the other tickets plus the one the form makes (so the form finds what it made), and every op sent
function swSetup(settings, list = OTHERS) {
  const items = [...list], calls = [];
  const act = async (op, args) => { calls.push({op, args}); if (op === 'ticket.new') items.push({id:'new', title:args.title, status:'open'}); return {ok:true, state:{}}; };
  const word = {window:swHelpers, questions:t => (t.questions || []).filter(q => !q.answer)};
  vm.runInNewContext(swStatusWord.replace('const ', 'this.'), word);
  return {...setupWith(settings, swHelpers, {tickets:() => items, act, statusWord:word.statusWord}), calls};
}
test('ORCH-4061: Start after a ticket sits in the file row, opens the block and Save waits without preparing', async () => {
  const s = swSetup(HELPER);
  const toggle = swToggle(s);
  assert.ok(toggle, 'the button is offered');
  assert.ok(toggle.parent.className.includes('new-ticket-file-bar'));
  assert.equal(swBox(s).hidden, true);
  await toggle.click();
  const box = swBox(s), selects = walk(box).filter(n => n.tag === 'select');
  assert.equal(box.hidden, false); assert.equal(toggle.hidden, true);
  // open tickets only, newest first; the default event is in Review
  assert.equal(selects[0].children.map(o => o.value).join(), 't_new002,t_rev003,t_old001');
  assert.equal(selects[0].children[0].textContent, 'ORCH-12 · Pricing page · Working');
  assert.equal(selects[1].value, 'review');
  assert.match(text(box), /ORCH-12 is Working now\. This ticket waits; your helper starts when ORCH-12 is in Review/);
  assert.equal(saveBtn(s).textContent, 'Save and wait');
  assert.match(text(s.d), /Costs nothing now\. When it starts it uses paid helper time\./);
  assert.equal(startNow(s).parent.hidden, true, 'Start now steps aside');
  s.input.value = 'Write the newsletter'; await s.input.fire('input');
  await s.form.fire('submit');
  const made = s.calls.find(x => x.op === 'ticket.new');
  assert.equal(JSON.stringify(made.args.start_when), JSON.stringify({ref:'t_new002', on:'review'}));
  assert.ok(!s.calls.some(x => x.op === 'run.start'), 'a waiting ticket is neither prepared nor started');
});
// The word of the other ticket's own chip (as on the ticket page, ORCH-5104): one that only waits is Waiting
test('Start after a ticket: a ticket that only waits reads Waiting, one with an open question Needs you', async () => {
  const s = swSetup(HELPER, [
    {id:'t_wait01', key:'ORCH-21', title:'Pay the baker', status:'waiting', waiting_on:{kind:'ticket', ref:'t_new002', on:'review'}, created:'2026-12-12T10:00:00Z'},
    {id:'t_ask002', key:'ORCH-20', title:'Plan the lunch', status:'waiting', waiting_on:{kind:'question', ref:'q1'}, questions:[{id:'q1', text:'Which restaurant?'}], created:'2026-12-11T10:00:00Z'}]);
  await swToggle(s).click();
  const options = walk(swBox(s)).find(n => n.tag === 'select').children.map(o => o.textContent);
  assert.deepEqual([...options], ['ORCH-21 · Pay the baker · Waiting', 'ORCH-20 · Plan the lunch · Needs you']);
  assert.match(text(swBox(s)), /ORCH-21 is Waiting now\./);
});
test('ORCH-4061: Remove takes the choice back; an other ticket already in Review starts it at once', async () => {
  const s = swSetup(HELPER);
  await swToggle(s).click();
  await walk(swBox(s)).find(n => n.textContent === 'Remove').click();
  assert.equal(swBox(s).hidden, true); assert.equal(saveBtn(s).textContent, 'Save ticket');
  assert.equal(startNow(s).parent.hidden, false);
  await swToggle(s).click();
  const pick = walk(swBox(s)).find(n => n.tag === 'select');
  pick.value = 't_rev003'; await pick.fire('change');
  assert.match(text(swBox(s)), /ORCH-15 is already in Review: your helper starts as soon as you save\./);
  assert.equal(saveBtn(s).textContent, 'Save and start');
  s.input.value = 'Use the price list'; await s.input.fire('input');
  await s.form.fire('submit');
  assert.equal(s.calls.find(x => x.op === 'ticket.new').args.start_when, undefined);
  assert.ok(s.calls.some(x => x.op === 'run.start' && !x.args.prepare), 'it starts as soon as it is saved');
});
test('ORCH-4061: no open ticket or no helper: no Start after a ticket', () => {
  assert.equal(swToggle(swSetup(HELPER, [OTHERS[3]])), undefined);
  assert.equal(swToggle(swSetup(null)), undefined);
});

test('ORCH-5239: Discard throws away the parts that came back too, and only those', async () => {
  const s = setup(), {c} = s, parts = d => walk(d).filter(n => n.name === 'step');
  s.input.value = 'Epic text'; await s.input.fire('input');
  for (const words of ['Old part one', 'Old part two']) { await addStepButton(s).click(); parts(s.d).at(-1).value = words; }
  await c.window.orch.close(s.d);
  c.ticketForm();
  const d2 = c.document.body.children.at(-1);
  assert.deepEqual(parts(d2).map(n => n.value), ['Old part one', 'Old part two']);
  await addStepButton({d:d2}).click(); parts(d2).at(-1).value = 'A new part';
  await walk(d2).find(n => n.textContent === 'Remove').click();  // one of the old ones is gone already
  await walk(d2).find(n => n.textContent === 'Discard').click();
  assert.deepEqual(parts(d2).map(n => n.value), ['A new part']);
});

test('ORCH-4802: after a failed save the keyboard focus goes back to the text box, only if it was in the form', async () => {
  const run = async before => {
    const s = setupWith(null);
    // the buttons go off while saving: the focus falls to the page
    s.c.act = async () => { s.c.document.activeElement = s.body; return {ok:false, status:500, text:'Disk full'}; };
    s.c.document.body = s.body;
    s.c.document.activeElement = before(s);
    let focused = 0; s.input.focus = () => { focused++; };
    s.input.value = 'Book the bus';
    await s.form.fire('submit');
    return focused;
  };
  assert.equal(await run(s => s.input), 1);
  assert.equal(await run(s => s.body), 0, 'it was not in the form: nothing takes it');
});

test('ORCH-4802: the unsent text survives a reload (the tab store), and a made ticket drops it', async () => {
  const m = new Map(), sessionStorage = {getItem:k => m.has(k) ? m.get(k) : null, setItem:(k, v) => m.set(k, v), removeItem:k => m.delete(k)};
  const s = setupWith(null, {}, {sessionStorage});
  s.input.value = 'Order the cake for Friday';
  await s.d.fire('input');
  assert.match(m.get('orch.draft.newticket'), /Order the cake/);
  const reloaded = setupWith(null, {}, {sessionStorage});
  assert.equal(reloaded.input.value, 'Order the cake for Friday');
  await reloaded.form.fire('submit');
  assert.equal(m.has('orch.draft.newticket'), false);
});
test('ORCH-6585: after a reload the page names the files that must be added again; one that is back leaves the line', async () => {
  const m = new Map(), sessionStorage = {getItem:k => m.has(k) ? m.get(k) : null, setItem:(k, v) => m.set(k, v), removeItem:k => m.delete(k)};
  const open = () => setupWith(null, {}, {sessionStorage}), settle = () => new Promise(done => setTimeout(done, 5));
  const said = s => { const n = walk(s.d).find(n => n.className === 'meta new-ticket-draft'); return n && !n.hidden ? text(n) : ''; };
  let s = open();
  s.input.value = 'Plan the spring window'; await s.d.fire('input');
  await s.drop([{name:'window.png', type:'image/png', size:3}, {name:'prices.pdf', size:3}]); await settle();
  assert.equal(said(s), '', 'nothing is lost yet');
  s = open();
  assert.equal(said(s), 'Your text is back. Please add these files again: window.png, prices.pdf Discard');
  s = open();
  assert.match(said(s), /window\.png, prices\.pdf/, 'a second reload still knows them');
  await s.drop([{name:'window.png', type:'image/png', size:3}]); await settle();
  assert.equal(said(s), 'Your text is back. Please add this file again: prices.pdf Discard');
  await s.drop([{name:'prices.pdf', size:3}]); await settle();
  assert.equal(said(s), 'Your unsent text from before is back. Discard');
  s = open();
  await walk(s.d).find(n => n.textContent === 'Discard').click();
  assert.equal(m.has('orch.draft.newticket'), false);
  // files without a text, and the files of a part
  s = open(); await s.drop([{name:'prices.pdf', size:3}]); await settle();
  s = open();
  assert.equal(said(s), 'Please add this file again: prices.pdf Discard');
  await walk(s.d).find(n => n.textContent === 'Discard').click();
  const step = s.d.newStep(); step.input.value = 'Ask the printer';
  await step.box.fire('drop', {dataTransfer:{files:[{name:'logo.png', type:'image/png', size:3}]}}); await settle();
  assert.match(said(open()), /Please add this file again: logo\.png \(part 1\)/);
});
