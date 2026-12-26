// ORCH-5696: a damaged record of the add-ons that are on is said on Home, with what went off here and one way on.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const home = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/home.js'), 'utf8');
const between = (src, a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)));
function node(tag, attrs = {}, children = []) { return {tag, attrs, children:children.flat(Infinity).filter(c => c != null && c !== false)}; }
const text = n => n == null ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join(' ').replace(/\s+/g, ' ').trim();
const links = n => !n || typeof n !== 'object' ? [] : [...(n.tag === 'a' ? [n.attrs.href] : []), ...(n.children || []).flatMap(links)];

function banner(record, snapshot = false) {
  const c = vm.createContext({h:(tag, attrs, ...kids) => node(tag, attrs || {}, kids), array:v => Array.isArray(v) ? v : [],
    addonName:n => n[0].toUpperCase() + n.slice(1), snapshot, state:{addon_record:record}});
  vm.runInContext(between(home, 'function addonRecordBanner', '// Home A (ORCH-3902') + '\nthis.b = addonRecordBanner;', c);
  return c.b();
}

test('what went off here is named, with one way to turn it on again', () => {
  const v = banner({kind:'repaired', off:['relay', 'publish']});
  assert.equal(v.attrs.role, 'status');
  assert.equal(text(v), 'The record of your add-ons was damaged. These are off now: Relay, Publish. Turn on again');
  assert.deepEqual(links(v), ['#settings/addons']);
  assert.match(text(banner({kind:'damaged', off:['relay']})), /This one is off now: Relay\./);
});

test('nothing off here, or a file that does not open: still said', () => {
  assert.match(text(banner({kind:'damaged', off:[]})), /is damaged\. All add-ons of this workspace are still on\./);
  assert.match(text(banner({kind:'closed', off:[]})), /cannot open its record of your add-ons, so they show as off\./);
});

test('no banner when all is well or in a shared copy; Home shows it first', () => {
  assert.equal(banner(null), null);
  assert.equal(banner(undefined), null);
  assert.equal(banner({kind:'damaged', off:['relay']}, true), null);
  assert.match(home, /const banner = \[addonRecordBanner\(\), /);
});
