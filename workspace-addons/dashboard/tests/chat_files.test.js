'use strict';
// ORCH-4589: the Files and links of a chat (pages/chatfiles.js model).
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const m = require(path.join(__dirname, '..', 'src', 'orch_dashboard', 'web', 'pages', 'chatfiles.js'));

const msgs = [
  {id:'m1', chat:'c1', by:'you', at:'2026-12-20T10:00:00Z', text:'Fix the form', files:[{name:'shot.png', size:9}]},
  {id:'m2', chat:'c1', by:'helper', at:'2026-12-20T10:05:00Z', text:'Done. See [the guide](https://docs.example.org/forms#mail) and https://example.org/newsletter.'},
  {id:'m3', chat:'c2', by:'you', at:'2026-12-20T11:00:00Z', text:'Other thing'},
];
const step = (id, at, extra) => ({id, at, state:'ok', words:'x', ...extra});
const talk = {turns:[
  {w:'y', at:'2026-12-20T10:00:00Z'},
  {w:'h', at:'2026-12-20T10:05:00Z', steps:[
    step('s1', '2026-12-20T10:01:00Z', {tool:'Read', file:{path:'tests/signup.test.js', key:'k1'}}),
    step('s2', '2026-12-20T10:02:00Z', {tool:'Edit', file:{path:'forms/signup.js', key:'k2'}, plus:1, minus:1, change:true}),
    step('s3', '2026-12-20T10:02:30Z', {tool:'Edit', file:{path:'forms/signup.js', key:'k2'}, plus:2, minus:0, change:true}),
    step('s4', '2026-12-20T10:03:00Z', {tool:'Write', file:{path:'site/thank-you.html', key:'k3'}, plus:12, change:true}),
    step('s5', '2026-12-20T10:03:10Z', {tool:'Read', file:{path:'config.json', key:'k4', outside:true}}),
    step('s6', '2026-12-20T10:03:20Z', {tool:'WebFetch', url:'https://docs.example.org/forms'}),
    step('s7', '2026-12-20T10:03:30Z', {tool:'Edit', file:{path:'broken.js', key:'k5'}, state:'failed'}),
  ], out:[
    {kind:'pr', url:'https://github.com/acme/app/pull/33', at:'2026-12-20T10:04:00Z'},
    {kind:'preview', url:'http://127.0.0.1:8790/thank-you', at:'2026-12-20T10:04:00Z'},
    {kind:'file', where:'artifacts', name:'check-2026-12-20.txt', at:'2026-12-20T10:04:00Z'},
  ]},
  {w:'h', at:'2026-12-20T11:05:00Z', steps:[step('s9', '2026-12-20T11:01:00Z', {tool:'Edit', file:{path:'other.py', key:'k9'}, change:true})]},
]};

test('a chat lists what its helper changed, made and read, then the files of its messages', () => {
  const d = m.chfModel(msgs, talk, 'c1', 't_abcdef');
  const names = d.files.map(f => f.name);
  assert.deepEqual(names.slice(0, 2), ['check-2026-12-20.txt', 'signup.js'], 'changed and made first, newest first');
  assert.ok(names.includes('shot.png') && names.includes('signup.test.js'));
  assert.ok(!names.includes('other.py'), 'a step of another chat stays there');
  assert.ok(!names.includes('config.json'), 'a file outside the workspace it only read is left out');
  assert.ok(!names.includes('broken.js'), 'a failed step changed nothing');
  const form = d.files.find(f => f.name === 'signup.js');
  assert.equal(form.how, 'changed'); assert.equal(form.plus, 3); assert.equal(form.minus, 1); assert.deepEqual(form.changes, ['s2', 's3']);
  assert.equal(m.chfMeta(form), 'forms/signup.js · Changed · +3 −1');
  assert.equal(d.links[0].kind, 'read', 'the pages it read come first');
  assert.equal(form.plain, 'Signup');
  const shot = d.files.find(f => f.name === 'shot.png');
  assert.deepEqual(shot.ticket, {tid:'t_abcdef', kind:'artifacts', name:'shot.png'}); assert.equal(shot.how, 'added');
});

test('pages: what it serves on this computer and the web page it wrote', () => {
  const d = m.chfModel(msgs, talk, 'c1', 't_abcdef');
  assert.deepEqual(d.pages.map(p => p.name).sort(), ['127.0.0.1:8790/thank-you', 'thank-you.html']);
});

// The row as plain data: the page's own element builder is stood in for.
const served = origin => {
  Object.assign(globalThis, {OrchPlaces:require(path.join(__dirname, '..', 'src', 'orch_dashboard', 'web', 'places.js')),
    h:(tag, props, ...kids) => ({tag, props, kids:kids.filter(Boolean)}), iconEl:name => ({tag:'svg', props:{name}, kids:[]}), clean:String});
  try {
    const p = m.chfModel(msgs, talk, 'c1', 't_abcdef').pages.find(x => x.how === 'serves');
    const all = [], words = [], walk = n => { if (typeof n === 'string') return words.push(n); all.push(n); n.kids.forEach(walk); };
    walk(m.chfServedRow(p, origin));
    return {links:all.filter(n => n.tag === 'a' || n.props?.href), words:words.join(' | ')};
  } finally { for (const k of ['OrchPlaces', 'h', 'iconEl', 'clean']) delete globalThis[k]; }
};

test('a local page: the dashboard open on the workspace\'s own computer has the button', () => {
  for (const origin of ['http://127.0.0.1:8787', 'http://localhost:8787', 'http://[::1]:8787']) {
    const r = served(origin);
    assert.deepEqual(r.links.map(a => a.props.href), ['http://127.0.0.1:8790/thank-you'], origin);
    assert.match(r.words, /Shown on this computer \| Open in a new tab$/);
  }
});

test('a local page: from another computer there is no link, only the address and where it runs (ORCH-4849)', () => {
  for (const origin of ['https://orch.example.org', 'http://192.168.1.20:8787', 'https://127.0.0.1.example.org', '']) {
    const r = served(origin);
    assert.deepEqual(r.links, [], origin);
    assert.match(r.words, /127\.0\.0\.1:8790\/thank-you · Runs on the workspace's computer$/);
    assert.doesNotMatch(r.words, /this computer|Open in a new tab/);
  }
});

test('links: from answers, pages it read and pull requests; once each; the real site', () => {
  const d = m.chfModel(msgs, talk, 'c1', 't_abcdef');
  const by = Object.fromEntries(d.links.map(l => [l.key, l]));
  assert.equal(d.links.length, 3);
  assert.equal(by['https://docs.example.org/forms'].title, 'the guide');
  assert.equal(by['https://docs.example.org/forms'].site, 'docs.example.org');
  assert.equal(by['https://example.org/newsletter'].line, 'Linked in an answer.');
  assert.equal(by['https://example.org/newsletter'].name, 'Newsletter');
  assert.equal(by['https://github.com/acme/app/pull/33'].title, 'Pull request #33');
  assert.equal(m.chfCount(d), d.files.length + d.pages.length + d.links.length);
});

test('only http and https become links; the same address once', () => {
  assert.equal(m.chfUrlKey('javascript:alert(1)'), '');
  assert.equal(m.chfUrlKey('https://a.example.org/x/?utm_source=y#top'), 'https://a.example.org/x');
  const l = m.chfTextLinks('[x](javascript:alert(1)) see https://a.example.org/b.');
  assert.deepEqual(l.map(x => x.url), ['https://a.example.org/b']);
});

test('a plain name for a file', () => {
  assert.equal(m.chfPlain('docs/build-plan_2026-12-20.md'), 'Build plan 2026-12-20');
  assert.equal(m.chfPlain('Makefile'), 'Makefile');
});

test('a new chat with nothing yet has nothing', () => {
  const d = m.chfModel([], null, 'c3', 't_abcdef');
  assert.equal(m.chfCount(d), 0);
});

test('a broken %-escape in an address never breaks the panel; a locked file says so', () => {
  const t = {turns:[{w:'h', steps:[step('x1', '2026-12-20T10:01:00Z', {tool:'WebFetch', url:'https://a.example.org/%zz'}),
    step('x2', '2026-12-20T10:01:30Z', {tool:'Read', file:{path:'.env', key:'e', locked:true}})]}]};
  const d = m.chfModel(msgs, t, 'c1', 't_abcdef');
  assert.equal(d.links.find(l => l.site === 'a.example.org').name, '%zz');
  assert.match(m.chfMeta(d.files.find(f => f.name === '.env')), /Not shown here$/);
});
