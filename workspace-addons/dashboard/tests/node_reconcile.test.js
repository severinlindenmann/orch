const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const app = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');
const ctx = vm.createContext({});
vm.runInContext(app.slice(app.indexOf('const locks ='), app.indexOf('const seenNeeds =')) + '\nthis.nodeKey = nodeKey;', ctx);

// Generic Element nodes (for example, imported XML) need not expose HTMLElement.dataset.
function element(text, dataset) {
  return {nodeType: 1, nodeName: 'label', tagName: 'label', dataset, attributes: [],
    childNodes: [{nodeType: 3, nodeName: '#text', data: text}],
    classList: {contains: () => false}, hasAttribute: () => false, matches: () => false};
}

test('polling reconciles an element without dataset and preserves its text node', () => {
  const target = element('Before'), source = element('After');
  const text = target.childNodes[0];
  assert.equal(ctx.nodeKey(target), '');
  ctx.sync(target, source);
  assert.equal(target.childNodes[0], text);
  assert.equal(text.data, 'After');
});

test('normal dashboard keys and action identities still distinguish controls', () => {
  assert.equal(ctx.nodeKey(element('', {key: 'ticket-1'})), 'ticket-1');
  assert.equal(ctx.nodeKey(element('', {action: 'answer', need: 'q1', ticket: 't_one'})), 'answer:q1:t_one:');
  assert.equal(ctx.nodeKey({nodeType: 3, data: 'text'}), '');
});
