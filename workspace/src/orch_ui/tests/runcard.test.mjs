import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

// ORCH-848: UI.runCard states, run/confirm/no flow, and that card text is only ever set with textContent.
const read = f => readFileSync(new URL('../static/' + f, import.meta.url), 'utf8');

class N {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.dataset = {}; this.style = {}; this.className = ''; this.own = ''; this.hidden = false; this.disabled = false; this.innerHTMLSets = 0; }
  set textContent(v) { this.own = String(v); this.children = []; }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { this.innerHTMLSets++; this.own = ''; }
  get lastChild() { return this.children[this.children.length - 1]; }
  append(...c) { c.forEach(x => this.children.push(typeof x === 'string' ? Object.assign(new N('#text'), {own: x}) : x)); }
  replaceChildren(...c) { this.children = []; this.own = ''; this.append(...c); }
  setAttribute(k, v) { this.attrs[k] = v; }
  all(pred, out = []) { if (pred(this)) out.push(this); this.children.forEach(c => c.all(pred, out)); return out; }
  byClass(c) { return this.all(n => n.className.split(' ').includes(c)); }
  byAct(a) { return this.all(n => n.dataset.act === a)[0]; }
  btns() { return this.all(n => n.tag === 'button').map(b => b.textContent); }
  click() { return this.onclick && this.onclick(); }
}
const tick = () => new Promise(r => setTimeout(r, 0));

function load() {
  const toasts = [], innerSets = [];
  const document = {createElement: t => new N(t), createElementNS: (_, t) => { const n = new N(t); innerSets.push(n); return n; }};
  const UI = {toast: (m, u, k) => toasts.push({m, k}), copyText: async () => true};
  vm.runInNewContext(read('widgets.js'), {window: {UI}, document, setTimeout, clearTimeout, setInterval, clearInterval, console});
  return {UI, toasts, document};
}
const item = (cls = 'orch', extra = {}) => ({kind: 'run', no_label: 'Leave it off for now', ok_label: 'I ran it',
  run: {command: 'orch config set workflow.reviewer_look on', cwd: '~/workspace-orch', class: cls, changes: 'Release walks run', undo: 'orch config set workflow.reviewer_look off', ...extra}});
const NOW = new Date(2026, 10, 19, 14, 32);

test('waiting: Run it now is filled on Review, outlined elsewhere, and names the folder', () => {
  const {UI} = load();
  const a = UI.runCard(item(), {primary: true}), b = UI.runCard(item(), {});
  assert.equal(a.dataset.state, 'waiting');
  assert.match(a.byAct('run').className, /\bprimary\b/);
  assert.match(b.byAct('run').className, /\boutline\b/);
  assert.ok(a.btns().includes('Run it now') && a.btns().includes('Leave it off for now'));
  assert.match(a.textContent, /Runs in ~\/workspace-orch/);
});

test('a click runs it: Running…, then Done with the result line and what it printed', async () => {
  const {UI} = load();
  let release, got, done;
  const c = UI.runCard(item(), {now: NOW, run: x => { got = x; return new Promise(r => { release = r; }); }, onDone: r => { done = r; }});
  c.byAct('run').click();
  assert.equal(c.dataset.state, 'running');
  assert.equal(c.byAct('run').disabled, true);
  assert.match(c.byAct('run').textContent, /Running…/);
  assert.equal(JSON.stringify(got), '{"confirmed":false}');
  release({ok: true, exit: 0, output: 'github.release_walks = on'});
  await tick();
  assert.equal(c.dataset.state, 'done');
  assert.match(c.textContent, /I ran it · You ran it at 14:32/);
  assert.match(c.textContent, /github\.release_walks = on/);
  assert.equal(c.byAct('run'), undefined);
  assert.equal(done.ok, true);
});

test('done with no output says so', async () => {
  const {UI} = load();
  const c = UI.runCard(item(), {now: NOW, run: async () => ({ok: true, exit: 0, output: ''})});
  c.byAct('run').click(); await tick();
  assert.match(c.textContent, /\(it printed nothing\)/);
});

test('failed: error line and output stay, the button says Run it again', async () => {
  const {UI} = load();
  const c = UI.runCard(item(), {run: async () => ({ok: false, exit: 1, output: 'orch: refused', error: 'It ended with exit code 1.'})});
  c.byAct('run').click(); await tick();
  assert.equal(c.dataset.state, 'failed');
  assert.equal(c.byAct('run').textContent, 'Run it again');
  assert.match(c.textContent, /It ended with exit code 1\./);
  assert.match(c.textContent, /orch: refused/);
  assert.equal(c.byClass('run-error')[0].attrs.role, 'alert');
});

test('a refusal or a lost connection is the error line', async () => {
  const {UI} = load();
  const a = UI.runCard(item(), {run: async () => ({ok: false, error: 'The card changed after you saw it.'})});
  a.byAct('run').click(); await tick();
  assert.match(a.textContent, /changed after you saw it/);
  const b = UI.runCard(item(), {run: () => Promise.reject(new Error('x'))});
  b.byAct('run').click(); await tick();
  assert.match(b.textContent, /orch did not answer\. Try again in a moment\./);
});

test('a failed try from before shows at once with orch\'s own error words', () => {
  const {UI} = load();
  const c = UI.runCard(item(), {last: {at: 'x', by: 'you', exit: 1, output: 'boom', error: 'It ended with exit code 1.'}});
  assert.equal(c.dataset.state, 'failed');
  assert.match(c.textContent, /It ended with exit code 1\./);
  assert.equal(c.byAct('run').textContent, 'Run it again');
});

test('a command that is not orch\'s own: first click confirms, one way out, then runs confirmed', async () => {
  const {UI} = load();
  const calls = [];
  const c = UI.runCard(item('other', {command: 'brew install gh'}), {run: async x => { calls.push(x); return {ok: true, output: ''}; }});
  c.byAct('run').click();
  assert.equal(c.dataset.state, 'confirm');
  assert.equal(calls.length, 0);
  assert.match(c.textContent, /This is not an orch command/);
  assert.match(c.byClass('run-confirm')[0].textContent, /brew install gh/);
  assert.ok(!c.btns().includes('Leave it off for now'), 'the other answer is hidden while confirming');
  assert.ok(c.btns().includes('Cancel'));
  c.byAct('cancel').click();
  assert.equal(c.dataset.state, 'waiting');
  c.byAct('run').click();
  c.byAct('confirmed').click(); await tick();
  assert.equal(JSON.stringify(calls), '[{"confirmed":true}]');
  assert.equal(c.dataset.state, 'done');
});

test('login and copy cards: Copy only, no Run it now, their own line', () => {
  const {UI} = load();
  const l = UI.runCard(item('login', {command: 'codex login'}), {primary: true});
  assert.equal(l.dataset.state, 'login');
  assert.equal(l.byAct('run'), undefined);
  assert.match(l.textContent, /This is a sign-in: run it in your terminal\./);
  assert.ok(l.btns().includes('Copy'));
  const c = UI.runCard(item('copy', {command: 'git log -5', changes: 'x', undo: 'y'}), {});
  assert.equal(c.byAct('run'), undefined);
  assert.match(c.textContent, /orch did not check this command\. Read it before you run it in your terminal\./);
  assert.equal(c.byClass('run-facts').length, 0, 'a copy card has no Changes or Undo rows');
});

// ORCH-3197: a copy-only card the page can type into its own terminal: Run in terminal, never Run it now; the
// person presses Enter in that terminal. Without typeIn (or on a phone) the card keeps its copy-only words.
test('copy and login cards with typeIn: Run in terminal types the command, then says where it is', async () => {
  const {UI} = load();
  const typed = [], shown = [];
  const c = UI.runCard(item('copy', {command: 'sh /tmp/sync pins.sh'}), {primary: true, typeIn: async cmd => { typed.push(cmd); return {ok: true, terminal: 't_term01'}; }, show: id => shown.push(id)});
  assert.equal(c.dataset.state, 'copy');
  assert.equal(c.byAct('run'), undefined, 'never Run it now: orch did not check this command');
  assert.match(c.byAct('type').className, /\bprimary\b/);
  assert.equal(c.byAct('type').textContent, 'Run in terminal');
  assert.match(c.textContent, /Run in terminal types it into a terminal here: read it, then press Enter there\./);
  c.byAct('type').click(); await tick();
  assert.deepEqual(typed, ['sh /tmp/sync pins.sh']);
  assert.equal(c.dataset.state, 'typed');
  assert.match(c.textContent, /Typed into the terminal on this page\. Read it, press Enter there/);
  assert.ok(c.btns().includes('Leave it off for now'), 'the other answer stays');
  c.byAct('show').click();
  assert.deepEqual(shown, ['t_term01']);
  const l = UI.runCard(item('login', {command: 'codex login'}), {typeIn: async () => ({ok: true, terminal: 't_term02'})});
  assert.equal(l.dataset.state, 'login');
  assert.match(l.byAct('type').className, /\boutline\b/);
  assert.match(l.textContent, /This is a sign-in: Run in terminal types it into a terminal here\./);
});

// ORCH-3225: the page draws its cards again (a new state); a card it made with typed starts as typed, so "Typed into
// the terminal" does not fall back to Run in terminal a moment later.
test('a card made with typed starts as typed and Show goes to that terminal', () => {
  const {UI} = load();
  const shown = [];
  const c = UI.runCard(item('copy', {command: 'git log -5'}), {typeIn: async () => ({ok: true}), typed: 't_term01', show: id => shown.push(id)});
  assert.equal(c.dataset.state, 'typed');
  assert.match(c.textContent, /Typed into the terminal on this page/);
  c.byAct('show').click();
  assert.deepEqual(shown, ['t_term01']);
  assert.equal(UI.runCard(item('copy', {command: 'git log -5'}), {typed: 't_term01'}).dataset.state, 'copy', 'no typeIn: never typed');
  assert.equal(UI.runCard(item(), {typeIn: async () => ({ok: true}), typed: 't_term01'}).dataset.state, 'waiting', 'orch runs its own commands');
});

test('Run in terminal: a refusal shows its one sentence on the card and the button stays', async () => {
  const {UI} = load();
  const c = UI.runCard(item('copy', {command: 'git log -5'}), {typeIn: async () => ({ok: false, error: 'Only the owner can turn typing into the plain terminal on or off. Ask the owner to do it in Settings, People.'})});
  c.byAct('type').click(); await tick();
  assert.equal(c.dataset.state, 'copy');
  assert.match(c.textContent, /Ask the owner to do it in Settings, People\./);
  assert.ok(c.byAct('type'));
  const d = UI.runCard(item('copy', {command: 'git log -5'}), {typeIn: () => Promise.reject(new Error('x'))});
  d.byAct('type').click(); await tick();
  assert.match(d.textContent, /orch did not answer\. Try again in a moment\./);
});

test('Run in terminal is not offered on a phone, for orch commands or without typeIn', () => {
  const {UI} = load();
  const typeIn = async () => ({ok: true});
  assert.equal(UI.runCard(item('copy', {command: 'git log -5'}), {phone: true, typeIn}).byAct('type'), undefined);
  assert.equal(UI.runCard(item(), {typeIn}).byAct('type'), undefined);
  assert.equal(UI.runCard(item('other', {command: 'brew install gh'}), {typeIn}).byAct('type'), undefined);
  assert.equal(UI.runCard(item('login', {command: 'codex login'}), {terminal: true, typeIn}).byAct('type'), undefined, 'a checked sign-in keeps Run it now');
  assert.equal(UI.runCard(item('copy', {command: 'git log -5'}), {}).byAct('type'), undefined);
});

test('phone: copy only with the reason, unless the phone may run it', () => {
  const {UI} = load();
  const p = UI.runCard(item('other', {command: 'brew install gh'}), {phone: true, phoneRun: false});
  assert.equal(p.dataset.state, 'phone');
  assert.equal(p.byAct('run'), undefined);
  assert.match(p.textContent, /The phone runs only orch’s own commands\. Run this one at your computer\./);
  const q = UI.runCard(item(), {phone: true, phoneRun: true});
  assert.ok(q.byAct('run'));
});

test('the other answer goes through o.no and shows the answer', async () => {
  const {UI} = load();
  let n = 0, said = 0;
  const c = UI.runCard(item(), {now: NOW, no: async () => { n++; return {ok: true}; }, onNo: () => { said++; }});
  c.byAct('no').click(); await tick();
  assert.equal(n, 1); assert.equal(said, 1);
  assert.equal(c.dataset.state, 'left');
  assert.match(c.textContent, /Leave it off for now/);
});

test('a refused other answer keeps the card and toasts', async () => {
  const {UI, toasts} = load();
  const c = UI.runCard(item(), {no: async () => ({ok: false, error: 'Sign in to answer'})});
  c.byAct('no').click(); await tick();
  assert.equal(c.dataset.state, 'waiting');
  assert.equal(toasts[0].m, 'Sign in to answer');
});

test('card text is set with textContent, never as HTML', () => {
  const {UI} = load();
  const evil = '<img src=x onerror=alert(1)>';
  const c = UI.runCard(item('orch', {command: evil, cwd: evil, changes: evil, undo: evil}), {});
  assert.ok(c.textContent.includes(evil));
  const all = c.all(() => true);
  assert.ok(all.every(n => n.innerHTMLSets === 0 || n.tag === 'svg'), 'innerHTML only on the fixed status icons');
  const src = read('widgets.js'), a = src.indexOf('UI.runCard='), b = src.indexOf('/* Helpers list (ORCH-61)');
  assert.doesNotMatch(src.slice(a, b), /innerHTML|insertAdjacentHTML/);
});

// ORCH-865: a sign-in whose Run it now opens the Focus terminal; the card answers itself later (never here).
test('a sign-in without the terminal keeps Copy only', () => {
  const {UI} = load();
  const c = UI.runCard(item('login', {command: 'codex login'}), {});
  assert.equal(c.dataset.state, 'login');
  assert.equal(c.byAct('run'), undefined);
  assert.ok(c.btns().includes('Copy'));
});

test('a sign-in with the terminal: Run it now opens it, then the card waits for the sign-in', async () => {
  const {UI} = load();
  let release, shown = null, done = false;
  const c = UI.runCard(item('login', {command: 'codex login'}), {terminal: true, run: () => new Promise(r => { release = r; }),
    show: id => { shown = id; }, onDone: () => { done = true; }});
  assert.equal(c.dataset.state, 'waiting');
  assert.match(c.textContent, /Opens the terminal in Focus and starts the sign-in there/);
  c.byAct('run').click();
  assert.match(c.byAct('run').textContent, /Opening…/);
  release({ok: true, in_terminal: true, terminal: 't_term01', answered: false});
  await tick();
  assert.equal(c.dataset.state, 'terminal');
  assert.equal(done, false);  // not answered: only the terminal's sign-in and its green check answer it
  assert.doesNotMatch(c.textContent, /I ran it ·/);
  assert.match(c.textContent, /Finish the sign-in on the right: press Enter and follow the steps\. This card closes by itself when you are done\./);
  assert.match(c.byAct('show').textContent, /^Show sign-in$/);
  assert.doesNotMatch(c.textContent, /Changes/);  // no "Changes: Sign in again" row on a sign-in in the terminal
  c.byAct('show').click();
  assert.equal(shown, 't_term01');
});

test('a sign-in under way stays shown as under way after a reload; a failed try shows its error', () => {
  const {UI} = load();
  const s = UI.runCard(item('login', {command: 'codex login'}), {terminal: true, underway: {at: 'x', state: 'running', terminal: 't_term01'}});
  assert.equal(s.dataset.state, 'terminal');
  const f = UI.runCard(item('login', {command: 'codex login'}), {terminal: true,
    last: {exit: 0, output: '', error: 'The sign-in ended, but its login check is not green. Nothing was marked as done.'}});
  assert.equal(f.dataset.state, 'failed');
  assert.match(f.textContent, /login check is not green/);
  assert.ok(f.btns().includes('Run it again'));
});

test('a sign-in shows "Turn on typing to sign in here" with a switch until the person turns it on', async () => {
  const {UI} = load();
  let on = false, asked = 0, told = null;
  const typing = {on: () => on, set: async () => { asked++; on = true; return {ok: true}; }, watch: fn => { told = fn; }};
  const c = UI.runCard(item('login', {command: 'codex login'}), {terminal: true, typing});
  assert.match(c.textContent, /Turn on typing to sign in here/);
  const sw = c.byAct('typing');
  assert.equal(sw.attrs.role, 'switch');
  assert.equal(sw.attrs['aria-checked'], 'false');  // never on by itself
  assert.equal(asked, 0);
  sw.click();
  await tick(); await tick();
  assert.equal(asked, 1);
  assert.doesNotMatch(c.textContent, /Turn on typing/);
  on = false; told();  // typing went off in the terminal: the line comes back
  assert.match(c.textContent, /Turn on typing to sign in here/);
  const plain = UI.runCard(item('login', {command: 'codex login'}), {});  // Copy only: no switch
  assert.doesNotMatch(plain.textContent, /Turn on typing/);
});

// ORCH-3274: a command orch did not check gets Run once: orch's words first, then the job starts and the chat shows it.
const copyItem = () => item('copy', {command: 'sh tools/hello.sh', changes: undefined, undo: undefined});

test('Run once beside Run in terminal: the line says what each does', () => {
  const {UI} = load();
  const c = UI.runCard(copyItem(), {once: () => Promise.resolve({ok: true}), typeIn: () => Promise.resolve({ok: true})});
  assert.ok(c.btns().includes('Run once') && c.btns().includes('Run in terminal'));
  assert.match(c.textContent, /Run once runs it here/);
  assert.match(c.textContent, /Run in terminal types it into a terminal here/);
});

test('Run once on a copy-only card: confirm with orch words, then it starts', async () => {
  const {UI} = load();
  let got = null;
  const c = UI.runCard(copyItem(), {once: x => { got = x; return Promise.resolve({ok: true, id: 'j_abcdefghij'}); }});
  assert.equal(c.dataset.state, 'copy');
  assert.ok(c.btns().includes('Run once'));
  assert.match(c.textContent, /Run once runs it here, with your account/);
  c.byAct('once').click();
  assert.equal(c.dataset.state, 'once');
  assert.match(c.textContent, /orch did not check this command/);
  assert.match(c.textContent, /It runs exactly this, in ~\/workspace-orch/);
  assert.ok(!c.btns().includes('Leave it off for now'), 'one way out while it asks: Cancel');
  c.byAct('once-cancel').click();
  assert.equal(c.dataset.state, 'copy');
  assert.equal(got, null, 'Cancel runs nothing');
  c.byAct('once').click();
  c.byAct('once-confirmed').click();
  await tick();
  assert.equal(JSON.stringify(got), '{"confirmed":true}');
  assert.equal(c.dataset.state, 'started');
  assert.match(c.textContent, /Its output shows in the chat/);
});

test('Run once that does not start says why and stays a copy card', async () => {
  const {UI} = load();
  const c = UI.runCard(copyItem(), {once: () => Promise.resolve({ok: false, error: 'A helper works on this ticket now.'})});
  c.byAct('once').click();
  c.byAct('once-confirmed').click();
  await tick();
  assert.equal(c.dataset.state, 'copy');
  assert.match(c.textContent, /A helper works on this ticket now\./);
});

test('no Run once on the phone, for orch commands, or without the page offering it', () => {
  const {UI} = load();
  assert.ok(!UI.runCard(copyItem(), {phone: true, once: () => ({ok: true})}).btns().includes('Run once'));
  assert.ok(!UI.runCard(item(), {once: () => ({ok: true})}).btns().includes('Run once'));
  assert.ok(!UI.runCard(copyItem(), {}).btns().includes('Run once'));
  assert.equal(UI.runCard(copyItem(), {once: () => ({ok: true}), started: 'j_abcdefghij'}).dataset.state, 'started');
});

// ORCH-3600 (owner picked draft A on ORCH-3255): Run in terminal on a card with a command orch did not check.
const draftAItem = () => ({kind: 'run', no_label: "Don't make the key", ok_label: 'I ran it',
  run: {command: 'bash tools/add-newsletter-key.sh', cwd: '~/workspace-demo', class: 'copy', changes: 'Makes one key and stores it in the shared vault', undo: 'Delete newsletter-key in the shared vault'}});

test('draft A: a copy card with termRun shows the terminal box, Changes, Undo and the decline button', () => {
  const {UI} = load();
  const c = UI.runCard(draftAItem(), {termRun: async () => ({ok: true, terminal: 't_term01'}), no: async () => ({ok: true})});
  assert.equal(c.dataset.state, 'ready');
  assert.ok(c.className.includes('run-term-card'));
  const text = c.textContent;
  assert.match(text, /Runs in ~\/workspace-demo/);
  assert.match(text, /Changes.*Makes one key/);
  assert.match(text, /Undo.*Delete newsletter-key/);
  assert.match(text, /Own terminal · ~\/workspace-demo/);
  assert.match(text, /\$ bash tools\/add-newsletter-key\.sh/);
  assert.match(text, /orch did not check this command/);
  assert.deepEqual(c.btns().filter(b => b !== 'Copy'), ['Run in terminal', "Don't make the key"]);
  assert.equal(c.all(n => n.innerHTMLSets > 0).length, 0);
});

test('draft A: the click opens the terminal in the card, typed and waiting for Enter', async () => {
  const {UI} = load();
  const mounted = [];
  const c = UI.runCard(draftAItem(), {termRun: async () => ({ok: true, terminal: 't_term01'}), mount: (host, id) => { mounted.push(id); return true; }});
  c.byAct('term').click();
  assert.equal(c.dataset.state, 'opening');
  await tick(); await tick();
  assert.equal(c.dataset.state, 'live');
  assert.deepEqual(mounted, ['t_term01']);
  assert.match(c.textContent, /Press Enter in the terminal to run it, and type your password when it asks\./);
  assert.match(c.textContent, /Waiting for your Enter/);
  assert.equal(c.byClass('is-waiting').length, 1);
});

test('draft A: a refused click says why and the card stays ready', async () => {
  const {UI} = load();
  const c = UI.runCard(draftAItem(), {termRun: async () => ({ok: false, error: 'Only the owner can run a "!" command.'})});
  c.byAct('term').click();
  await tick(); await tick();
  assert.equal(c.dataset.state, 'ready');
  assert.match(c.textContent, /Only the owner/);
});

test('draft A: running, failed with its output, and done with the evidence line', () => {
  const {UI} = load();
  const live = UI.runCard(draftAItem(), {termRun: async () => ({ok: true}), underway: {state: 'running', terminal: 't_term01'}, mount: () => true});
  assert.equal(live.dataset.state, 'live');
  assert.match(live.textContent, /Running/);
  const failed = UI.runCard(draftAItem(), {termRun: async () => ({ok: true}), last: {exit: 1, output: 'Wrong password.', error: 'It ended with exit code 1. Nothing was marked as done.'}});
  assert.equal(failed.dataset.state, 'failed');
  assert.match(failed.textContent, /Exit 1/);
  assert.match(failed.textContent, /Wrong password\./);
  assert.ok(failed.btns().includes('Run again'));
  const done = UI.runCard(draftAItem(), {termRun: async () => ({ok: true}), ticket: 'DT-72', ran: {at: new Date(2026, 11, 10, 9, 41).toISOString(), output: 'Key made.\nStored in the shared vault as newsletter-key.'}});
  assert.equal(done.dataset.state, 'done');
  assert.match(done.textContent, /Exit 0/);
  assert.match(done.textContent, /I ran it · You ran it at 09:41 · what it printed is saved as evidence on DT-72 \(never the password\)/);
  assert.ok(!done.btns().includes("Don't make the key"));
});

test('draft A: a phone keeps the copy card (the phone never runs it)', () => {
  const {UI} = load();
  const c = UI.runCard(draftAItem(), {phone: true, termRun: async () => ({ok: true})});
  assert.ok(!c.className.includes('run-term-card'));
});

test('draft A: typing off shows the switch while the terminal is open', () => {
  const {UI} = load();
  const c = UI.runCard(draftAItem(), {termRun: async () => ({ok: true}), underway: {state: 'waiting', terminal: 't_term01'}, mount: () => true,
    typing: {on: () => false, set: async () => ({ok: true}), watch() {}}});
  assert.ok(c.byAct('typing'));
  assert.match(c.textContent, /Turn on typing to run it here/);
});

// ORCH-5316: the first click into the card's terminal turns typing on, the card hears it (typing.watch) and redraws;
// the browser takes the keyboard from the terminal the redraw moves, so Enter went to the page.
test('draft A: a redraw of the card keeps the keyboard in its terminal', () => {
  const {UI, document} = load();
  const page = new N('body'), keys = new N('textarea');
  document.activeElement = page;
  keys.focus = () => { document.activeElement = keys; };
  let on = false, told = null, mounted = 0;
  const c = UI.runCard(draftAItem(), {termRun: async () => ({ok: true}), underway: {state: 'waiting', terminal: 't_term01'},
    mount: host => { mounted++; host.append(keys); host.contains = n => n === keys; return true; },
    typing: {on: () => on, set: async () => ({ok: true}), watch(fn) { told = fn; }}});
  assert.equal(mounted, 1);
  const put = c.replaceChildren.bind(c);
  c.replaceChildren = (...kids) => { document.activeElement = page; put(...kids); };  // as a browser: a moved node loses the keyboard
  keys.focus(); on = true; told();  // the click: the keyboard is in the terminal, typing turns on, the card redraws
  assert.ok(!c.byAct('typing'), 'the card did not redraw');
  assert.equal(document.activeElement, keys, 'the keyboard left the terminal');
  assert.equal(mounted, 1);
  // a redraw while the keyboard is elsewhere on the page never pulls it into the terminal
  document.activeElement = page; on = false; told();
  assert.ok(c.byAct('typing'));
  assert.equal(document.activeElement, page);
});

test('draft A: Run once stays on a card that has it (it leads to orch\'s confirm)', () => {
  const {UI} = load();
  const c = UI.runCard(draftAItem(), {termRun: async () => ({ok: true}), once: async () => ({ok: true}), no: async () => ({ok: true})});
  assert.deepEqual(c.btns().filter(b => b !== 'Copy'), ['Run in terminal', 'Run once', "Don't make the key"]);
  assert.equal(c.byAct('once').textContent, 'Run once');
});

// ORCH-3863: a browser that may not run it here (not the sign-in link) gets no Run once from its host and one line
// saying how it can; Copy stays.
test('refused: the card says how to run it, keeps Copy and shows no Run once', () => {
  const {UI} = load();
  const why = 'Run once works only in the dashboard opened with the sign-in link.';
  const c = UI.runCard(copyItem(), {refused: why});
  assert.equal(c.dataset.state, 'copy');
  assert.ok(c.btns().includes('Copy'));
  assert.ok(!c.btns().includes('Run once') && !c.btns().includes('Run in terminal'));
  const line = c.all(n => 'refused' in n.dataset)[0];
  assert.equal(line.textContent, why);
  assert.equal(line.innerHTMLSets, 0);
  const plain = UI.runCard(copyItem(), {once: () => Promise.resolve({ok: true})});
  assert.equal(plain.all(n => 'refused' in n.dataset).length, 0, 'no line without a reason');
});

// ORCH-4903 (owner picked A): any other orch command is a terminal card; it never runs by a click alone.
test('an orch command orch did not check: Run in terminal only, never Run once', () => {
  const {UI} = load();
  const orchItem = () => item('copy', {command: 'orch review security 5670 fixed-by 5728'});
  const once = async () => ({ok: true});
  const c = UI.runCard(orchItem(), {termRun: once, once, no: once});
  assert.ok(c.btns().includes('Run in terminal') && !c.btns().includes('Run once'));
  const plain = UI.runCard(orchItem(), {typeIn: once, once});
  assert.ok(plain.btns().includes('Run in terminal') && !plain.btns().includes('Run once'));
  assert.doesNotMatch(plain.textContent, /Run once/);
});

// ORCH-7015: the card follows its command in place.
const termCard = (o = {}) => load().UI.runCard(draftAItem(), {now: NOW, termRun: async () => ({ok: true, terminal: 't_term02'}), no: async () => ({ok: true}), ...o});
const buttons = c => c.btns().filter(b => b !== 'Copy');
const AT = '2026-11-19T14:30:00+00:00';

test('ORCH-7015: one card goes from waiting to running to It worked; its terminal is mounted once', () => {
  let mounted = 0, next = 0;
  const c = termCard({mount: () => { mounted++; return true; }, stop: async () => ({ok: true}), next: () => { next++; }, underway: {state: 'waiting', terminal: 't_term02'}});
  assert.deepEqual(buttons(c), ['Cancel']);
  c.runUpdate({underway: {state: 'running', terminal: 't_term02', started: new Date(+NOW - 65000).toISOString()}});
  assert.match(c.textContent, /Running · 1:05/);
  assert.deepEqual(buttons(c), ['Stop']);
  assert.equal(mounted, 1, 'the terminal was torn down');
  c.runUpdate({ran: {at: AT, exit: 0, output: 'Key made.'}});
  assert.equal(c.dataset.state, 'done');
  assert.match(c.textContent, /It worked/);
  assert.match(c.textContent, /Key made\./);
  assert.deepEqual(buttons(c), ['Next card']);
  c.runUpdate({});
  assert.equal(c.dataset.state, 'done', 'it stays until Next card');
  c.byAct('next').click();
  assert.equal(next, 1);
});

test('ORCH-7015: an older answer of the page never takes back a click', async () => {
  const c = termCard({mount: () => true});
  c.byAct('term').click(); await tick(); await tick();
  assert.equal(c.dataset.state, 'live');
  c.runUpdate({});  // a poll that started before the click
  assert.equal(c.dataset.state, 'live');
});

test('ORCH-7015: stopped, interrupted, closed before Enter and the word of the person', async () => {
  const said = [];
  const o = {said: async x => { said.push(x.worked); return {ok: true}; }, next() {}};
  const s = termCard({...o, last: {at: AT, exit: 130, why: 'stopped', error: 'You stopped it.'}});
  assert.match(s.textContent, /Stopped/);
  assert.deepEqual(buttons(s), ['Run again', 'It worked anyway', "Don't make the key"]);
  const i = termCard({...o, last: {at: AT, exit: null, why: 'interrupted', error: 'Result unknown. Check before you run it again.'}});
  assert.match(i.textContent, /Result unknown/);
  assert.deepEqual(buttons(i), ['Run again', 'It worked', "Don't make the key"]);
  const l = termCard({...o, left: {at: AT}});
  assert.match(l.textContent, /Nothing was run\./);
  assert.deepEqual(buttons(l), ['Run in terminal', "Don't make the key"]);
  i.byAct('worked').click(); await tick();
  assert.deepEqual(said, [true]);
  assert.equal(i.dataset.state, 'done');
  assert.match(i.textContent, /You said so at 14:32/);
  assert.doesNotMatch(i.textContent, /orch saw it end well/, 'orch did not see it');
});

test('ORCH-7015: Stop that fails says so and can be pressed again', async () => {
  const {UI, toasts} = load();
  const c = UI.runCard(draftAItem(), {termRun: async () => ({ok: true}), mount: () => true, underway: {state: 'running', terminal: 't_term02', started: AT}, stop: async () => ({ok: false, error: 'It did not stop.'})});
  c.byAct('stop').click();
  assert.equal(c.byAct('stop').disabled, true);
  await tick();
  assert.equal(c.byAct('stop').disabled, false);
  assert.equal(toasts[0].m, 'It did not stop.');
});

test('ORCH-7015: a card with no terminal here: Copy, I ran it, It did not work', async () => {
  const {UI} = load();
  const said = [], said1 = async x => { said.push(x.worked); return {ok: true}; };
  const c = UI.runCard(copyItem(), {said: said1, now: NOW});
  assert.deepEqual(buttons(c), ['I ran it', 'It did not work', 'Leave it off for now']);
  c.byAct('not-worked').click(); await tick();
  assert.equal(c.dataset.state, 'copy', 'the card stays open');
  assert.match(c.textContent, /The helper was told/);
  c.byAct('worked').click(); await tick();
  assert.deepEqual(said, [false, true]);
  assert.equal(c.dataset.state, 'done');
  assert.ok(!UI.runCard(copyItem(), {phone: true, said: said1}).btns().includes('I ran it'));
});

test('ORCH-7015: runTake keeps the card on screen and gives it the new handlers; another kind of card is refused', async () => {
  const {UI} = load();
  let used = '';
  const mk = (name, extra = {}) => UI.runCard(draftAItem(), {termRun: async () => { used = name; return {ok: true, terminal: 't_term02'}; }, mount: () => true, ...extra});
  const a = mk('old'), b = mk('new', {last: {at: AT, exit: 1, error: 'It ended with exit code 1.'}});
  assert.equal(UI.runTake(a, b), true);
  assert.equal(a.dataset.state, 'failed');
  a.byAct('term').click(); await tick();
  assert.equal(used, 'new');
  assert.equal(UI.runTake(a, UI.runCard(item(), {})), false);
});

test('ORCH-7015: a sign-in in its terminal has Cancel; after it the card is ready again', async () => {
  const {UI} = load();
  let n = 0;
  const c = UI.runCard(item('login', {command: 'codex login'}), {terminal: true, show() {}, stop: async () => { n++; return {ok: true}; }, underway: {state: 'running', terminal: 't_term02'}});
  c.byAct('stop').click(); await tick();
  assert.equal(n, 1);
  c.runUpdate({left: {at: AT}});
  assert.equal(c.dataset.state, 'waiting');
});

test('ORCH-7015: a poll while the terminal opens never gives the button back', async () => {
  let n = 0;
  const c = termCard({mount: () => true, termRun: () => { n++; return new Promise(() => {}); }});
  c.byAct('term').click();
  c.runUpdate({left: {at: AT}});
  assert.equal(c.dataset.state, 'opening');
  assert.equal(c.byAct('term').disabled, true);
  assert.equal(n, 1);
});

test('ORCH-7015: after Stop and It worked anyway the card says whose word it is, no exit code', async () => {
  const c = termCard({said: async () => ({ok: true}), last: {at: AT, exit: -2, why: 'stopped', output: '^C', error: 'You stopped it.'}});
  c.byAct('worked').click(); await tick();
  assert.match(c.textContent, /You said it worked/);
  assert.doesNotMatch(c.textContent, /Exit/);
});
