// ORCH-5325: an app with its own domain that is switched to the private network answers nothing on that name. The
// server says so (domain.status "waiting", the reason in domain.problem). The DNS entries are right already, so
// the app's settings show the reason and no DNS chip, no DNS guide and no Check now; a public app is unchanged.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.js'), 'utf8');
const part = src.slice(src.indexOf('function appAddresses('), src.indexOf('function appVariables('));

function node(tag, attrs = {}, children = []) {
  return {tag, attrs, children:children.flat(Infinity).filter(c => c != null && c !== false && c !== ''), listeners:{},
    setAttribute(k, v) { this.attrs[k] = v; }, replaceChildren(...kids) { this.children = kids.filter(Boolean); }, querySelector() { return null; }};
}
const text = n => typeof n !== 'object' ? String(n) : [n.textContent || '', ...n.children.map(text)].join(' ').replace(/\s+/g, ' ').trim();
const all = (n, f) => typeof n !== 'object' ? [] : [...(f(n) ? [n] : []), ...n.children.flatMap(x => all(x, f))];

function addresses(app) {
  const c = vm.createContext({
    h:(tag, attrs, ...children) => node(tag, attrs || {}, children),
    button:(t, cls, fn) => { const b = node('button', {className:'btn ' + cls}, [t]); b.listeners.click = [fn]; return b; },
    window:{UI:{clock:() => '10:15', copyText:async () => true, showLink() {}}, orch:{close:async () => {}, toast() {}}},
    act:async () => ({ok:true}), loadSharedLinks:async () => {}, sharedApps:[], shownAddon:() => null, loadAddon:async () => {}, settingsConfirm() {},
  });
  vm.runInContext(part, c);
  const box = c.appAddresses(app, node('dialog'), false);
  return {box, words:text(box), chips:all(box, n => /\bchip\b/.test(n.attrs.className || '')).map(text), buttons:all(box, n => n.tag === 'button').map(text)};
}

const REASON = 'This app is on the private network now, so nothing answers on its own domain. Change its reach to public and the domain works again, or remove the domain.';
const domain = extra => ({host:'travel.example.com', url:'https://travel.example.com', status:'waiting', checked_at:'2026-12-06T09:00:00Z',
  records:[{type:'TXT', name:'_orch-publish.travel.example.com', value:'orch-publish=a1a1'}, {type:'A', name:'travel.example.com', value:'203.0.113.10'}], ...extra});
const app = (reach, extra) => ({name:'trip', url:'https://pub.example.org/a/trip', reach, domains:true, domain:domain(extra)});

test('a private app with its own domain shows the reason and nothing about DNS', () => {
  const {words, chips, buttons} = addresses(app('private', {problem:REASON}));
  assert.ok(words.includes(REASON), words);
  assert.doesNotMatch(words, /DNS|203\.0\.113\.10|_orch-publish|where you bought|Check now|wildcard/);
  assert.deepEqual(chips, ['Off on the private network']);
  assert.ok(buttons.includes('Remove') && !buttons.includes('Check now'), buttons.join());
});

test('a private app whose server gives no reason still says why', () => {
  const {words} = addresses(app('private', {problem:null}));
  assert.match(words, /private network.*nothing answers on its own domain/);
  assert.doesNotMatch(words, /DNS|Check now/);
});

test('a public app that waits keeps the DNS chip, the guide and Check now', () => {
  const {words, chips, buttons} = addresses(app('public', {problem:'travel.example.com points somewhere else.'}));
  assert.deepEqual(chips, ['Waiting for your DNS entries']);
  assert.match(words, /Log in where you bought travel\.example\.com and add these DNS entries/);
  assert.ok(words.includes('203.0.113.10') && words.includes('points somewhere else.'), words);
  assert.ok(buttons.includes('Check now'));
});

test('a private app whose domain still counts as working is left as it is', () => {
  const {chips, words} = addresses(app('private', {status:'ready'}));
  assert.deepEqual(chips, ['Working']);
  assert.doesNotMatch(words, /DNS/);
});
