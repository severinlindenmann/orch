// Probe: an answer picked on a question card, then the person goes to another page inside the 5 s Undo window.
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const fs = require('node:fs');
const vm = require('node:vm');
const ui = path.join(__dirname, '../../../workspace/src/orch_ui/static');
const web = path.join(__dirname, '../src/orch_dashboard/web');

class N {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.dataset = {}; this.className = ''; this.textContent = ''; }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.children = c; }
  setAttribute() {}
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  click() { (this.listeners.click || []).forEach(f => f({})); }
  remove() {}
  contains() { return false; }
  focus() {}
  find(p) { return p(this) ? this : this.children.map(c => c.find && c.find(p)).find(Boolean); }
}

test('a pending answer is not dropped silently when the page redraws to another route', async () => {
  const window = {};
  window.QuestionCardState = require(path.join(ui, 'question-card-state.js'));
  vm.runInNewContext(fs.readFileSync(path.join(ui, 'question-card.js'), 'utf8'), {window});
  const timers = new Map(); let n = 0;
  const clock = {setTimeout: f => { timers.set(++n, f); return n; }, clearTimeout: id => timers.delete(id), now: () => 0};
  const kept = new Map();
  const storage = {getItem: k => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v), removeItem: k => kept.delete(k)};
  const host = new N('div'); host.ownerDocument = {createElement: t => new N(t), activeElement: null};
  const sent = [];
  const mounted = window.QuestionCard.mount(host, {ticket: 't_1', id: 'q1', title: 'Which?', options: [{text: 'Yes'}]},
    {compact: true, clock, storage, send: async a => { sent.push(a); return {status: 200}; }});
  host.find(x => x.tag === 'button' && x.textContent === 'Yes').click();
  assert.equal(mounted.state.getState().phase, 'pending');

  // what web/app.js render() does when the route changes (and when a dialog closes): mounted.destroy()
  assert.match(fs.readFileSync(path.join(web, 'app.js'), 'utf8'), /mounted\.destroy\(\); mounts\.delete\(host\)/);
  mounted.destroy();
  [...timers.values()].forEach(f => f());
  await Promise.resolve();

  assert.ok(sent.length === 1 || kept.size === 1, `sent ${JSON.stringify(sent)}, kept for "not sent" notice: ${kept.size}`);
});
