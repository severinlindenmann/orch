'use strict';
// ORCH-3272: a stopped helper keeps its chat (pages/livestopped.js, livechat.js liveChatStopped).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const web = path.join(__dirname, '../src/orch_dashboard/web');
const S = require(path.join(web, 'pages/livestopped.js'));
const chat = fs.readFileSync(path.join(web, 'pages/livechat.js'), 'utf8');
const ctx = {};
vm.createContext(ctx);
vm.runInContext(chat.slice(0, chat.indexOf('// --- the page ---')) + '\nthis.api = {liveChatStopped};', ctx);
const C = ctx.api;
const plain = x => JSON.parse(JSON.stringify(x));

test('the stopped pane shows for a ticket that kept a conversation, the Start choice for one that never ran', () => {
  const t = {sessions: [{agent: 'claude', id: 's1', last_used: '2026-12-06T10:00:00Z'}]};
  assert.equal(S.liveStoppedShows({id: 't_1', running: false}, t), true);
  assert.equal(S.liveStoppedShows({id: 't_1', running: false}, {sessions: []}), false);
  assert.equal(S.liveStoppedShows({id: 't_1', running: false}, {sessions: []}, true), true, 'a helper this page saw working');
  assert.equal(S.liveStoppedShows({id: 't_1', running: true}, t), false);
  assert.equal(S.liveStoppedShows({id: 'manager', kind: 'manager', running: false}, t), false);
});

test('a "!" line is a command; "!" alone, "\\!" and several lines are messages', () => {
  assert.equal(S.liveBang('!git status'), 'git status');
  assert.equal(S.liveBang('   !  ls -la  '), 'ls -la');
  assert.equal(S.liveBang('!'), null);
  assert.equal(S.liveBang('! '), null);
  assert.equal(S.liveBang('\\!git status'), null);
  assert.equal(S.liveBang('!echo a\necho b'), null);
  assert.equal(S.liveBang('fix the footer'), null);
  assert.equal(S.liveStoppedText('\\!git status is red'), '!git status is red');
});

test('the Send button names the model, or the tool when it has no models', () => {
  const t = {model: {name: 'opus'}, sessions: [{agent: 'claude', id: 's1', last_used: '2026-12-06T10:00:00Z'}]};
  const agents = [{name: 'claude', label: 'Claude Code', models: true}, {name: 'aider', label: 'Aider', models: false}];
  assert.equal(S.liveContinueLabel(t, agents), 'Continue helper (Opus)');
  assert.equal(S.liveContinueLabel({...t, model: null}, agents), 'Continue helper (Claude Code)');
  assert.equal(S.liveContinueLabel({sessions: [{agent: 'aider', id: 's2', last_used: 'x'}]}, agents), 'Continue helper (Aider)');
  assert.equal(S.liveContinueLabel({}, []), 'Continue helper');
});

test('commands become chat rows; their end line and text are plain', () => {
  const rows = S.liveJobRows([{id: 'j_abcdefghij', command: 'echo hi', state: 'done', exit: 0, at: '2026-12-06T11:00:00Z', lines: ['hi'], computer: 'develop'}, {id: 'bad'}]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].w, 'j');
  assert.equal(S.liveJobState(rows[0].job), 'exit 0 · on develop');
  assert.equal(S.liveJobState({state: 'running', computer: ''}), 'Running…');
  assert.equal(S.liveJobState({state: 'stopped', why: ''}), 'Stopped');
  assert.equal(S.liveJobText(['\x1b[31mred\x1b[0m', 'a\x07b']), 'red\nab');
});

test('the stopped line sits at the stop; the helper rows before it are old, commands after it follow', () => {
  const rows = [
    {w: 'h', text: 'Run `npm test`', at: '2026-12-06T10:00:00Z'},
    {w: 'y', text: 'ok', at: '2026-12-06T10:01:00Z'},
  ];
  const jobs = [{w: 'j', at: '2026-12-06T11:00:00Z', text: 'ls', job: {id: 'j_abcdefghij', state: 'done', exit: 0, lines: []}}];
  const out = plain(C.liveChatStopped(rows, jobs, '2026-12-06T10:30:00Z'));
  assert.deepEqual(out.map(r => r.w), ['h', 'y', 's', 'j']);
  assert.equal(out[0].old, true);
  const noTime = plain(C.liveChatStopped(rows, [], ''));
  assert.deepEqual(noTime.map(r => r.w), ['h', 'y', 's']);
});

test('a helper that was ended in the middle of a step: its chat no longer says "still running"', () => {
  const step = (state, words) => ({state, words});
  const rows = [{w: 'h', text: '', at: '2026-12-06T10:00:00Z', did: [step('ok', 'Read a file'), step('running', 'Ran sleep 45')], working: true}];
  const out = plain(C.liveChatStopped(rows, [], '2026-12-06T10:30:00Z'))[0];
  assert.deepEqual(out.did.map(s => s.state), ['ok', 'unknown'], 'no answer was seen for the last one');
  assert.equal(out.working, undefined);
  assert.equal(rows[0].did[1].state, 'running', 'the page\'s own copy stays as it was');
  assert.equal(plain(C.liveChatStopped(rows, [], ''))[0].did[1].state, 'unknown', 'also when the time it stopped is not known');
});

test('what the helper said and did after its saved time (the start of its last run) is before the stop too', () => {
  const rows = [
    {w: 'h', text: 'Hello', at: '2026-12-06T10:31:00Z', talk: true},
    {w: 'y', text: 'long work', at: '2026-12-06T10:32:00Z', talk: true},
    {w: 'h', text: '', at: '2026-12-06T10:32:05Z', talk: true, did: [{state: 'running', words: 'Ran sleep 45'}], working: true},
    {w: 'y', text: 'go on', at: '2026-12-06T10:40:00Z', sent: true},
  ];
  const out = plain(C.liveChatStopped(rows, [], '2026-12-06T10:30:00Z'));
  assert.deepEqual(out.map(r => r.w), ['h', 'y', 'h', 's', 'y'], 'the stopped line comes after the last thing the helper did');
  assert.equal(out[2].did[0].state, 'unknown');
  assert.equal(out[2].working, undefined);
  assert.ok(out[0].old && out[2].old);
});

test('ORCH-3410: a browser that may not run "!" lines is refused at the first Send, with the server\'s own line', () => {
  const as = kind => ({kind: () => kind});
  assert.equal(S.liveBangRefused(as('link')), '', 'the sign-in link runs it (the first Send says where it runs)');
  for (const kind of ['password', 'relay', 'token', 'other']) assert.equal(S.liveBangRefused(as(kind)), S.LIVE_BANG_OWNER_ONLY, kind);
  assert.equal(S.liveBangRefused(as(undefined)), '', 'before the sign-in answer is here the server decides');
  assert.equal(S.liveBangRefused(undefined), '', 'no login script: the server decides');
  assert.equal(S.liveBangRefused(as(null)), '', 'a reading-only browser gets the server\'s sign-in line');
  for (const kind of ['password', 'relay']) assert.equal(S.liveBangRefused({kind: () => kind, owner: () => true}), '', 'ORCH-4350: the owner\'s own ' + kind + ' sign-in');
  assert.equal(S.liveBangRefused({kind: () => 'relay', owner: () => false}), S.LIVE_BANG_OWNER_ONLY, 'another person\'s relay sign-in');
  assert.equal(S.liveBangAsksFirst(as(null)), false, 'a reading-only browser gets the server\'s sign-in line at once');
  assert.equal(S.liveBangAsksFirst(as('link')), true);
  assert.equal(S.liveBangAsksFirst(as(undefined)), true, 'not known yet: the note, the server decides the second Send');
  const actions = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/actions.py'), 'utf8');
  const server = /LOCAL_RUN_OWNER_ONLY = \(\s*'([^']+)'\s*\)/.exec(actions);
  assert.ok(server, 'actions.LOCAL_RUN_OWNER_ONLY not found');
  assert.equal(S.LIVE_BANG_OWNER_ONLY, server[1], 'the page and the server say the same line');
});

test('ORCH-3410: the refused Send never shows "Press Send again"; a reading-only browser asks the server at once', async () => {
  const src = fs.readFileSync(path.join(web, 'pages/livestopped.js'), 'utf8');
  const calls = [], store = new Map();
  const box = {
    window: {orchLogin: {kind: () => 'password'}}, document: {addEventListener() {}},
    localStorage: {getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v)},
    act: async op => { calls.push(op); return {ok: true}; },
  };
  vm.createContext(box);
  vm.runInContext(src, box);
  const sess = {id: 't_abcdef'};
  for (let i = 0; i < 2; i++) {
    const r = await box.window.liveStoppedSend(sess, {text: '!ls'});
    assert.deepEqual(plain(r), {ok: false, text: S.LIVE_BANG_OWNER_ONLY});
  }
  assert.deepEqual(calls, []);
  assert.equal(store.size, 0, 'the once-per-browser note is not used up');
  box.window.orchLogin = {kind: () => null};  // reading only: straight to the server, which refuses with its line
  box.act = async op => { calls.push(op); return {ok: false, text: 'Sign in first.'}; };
  assert.deepEqual(plain(await box.window.liveStoppedSend(sess, {text: '!ls'})), {ok: false, text: 'Sign in first.'});
  assert.deepEqual(calls, ['run.local']);
  assert.equal(store.size, 0);
  box.window.orchLogin = {kind: () => 'link'};
  const first = await box.window.liveStoppedSend(sess, {text: '!ls'});
  assert.match(first.text, /Press Send again to run it/, 'the owner still gets the note first');
});

test('ORCH-6731: after a reload a helper that ran and kept no conversation still shows as stopped', () => {
  const ran = {sessions: [], runs: [{id: 'r_1', started: '2026-12-30T14:00:00Z'}]};
  assert.equal(S.liveStoppedShows({id: 't_1', running: false}, ran), true);
  assert.equal(S.liveStoppedShows({id: 't_1', running: false}, {...ran, prepare: {run: 'r_1', at: '2026-12-30T14:01:00Z'}}), false, 'a run that only prepared it');
  assert.equal(S.liveStoppedShows({id: 't_1', running: false}, {sessions: [], runs: []}), false);
});

function stoppedPage(extra = {}) {
  const acts = [], src = fs.readFileSync(path.join(web, 'pages/livestopped.js'), 'utf8'), on = {};
  const c = {window: {}, state: {tickets: [{id: 't_1'}], runs: {}}, LIVE_CHAT_PLACES: '#x', liveMsgDraft: new Map(), liveMsgBoxes: new Map(),
    document: {addEventListener: (k, f) => { on[k] = f; }, querySelectorAll: () => []},
    act: async (op, args) => { acts.push([op, args]); return {ok: true}; }, ...extra};
  vm.createContext(c);
  vm.runInContext(src, c);
  const fresh = () => on.click({target: {closest: q => q.endsWith('[data-live-fresh]') ? {dataset: {liveFresh: 't_1'}} : null}});
  return {c, acts, fresh};
}
const FRESH = [['run.start', {ticket: 't_1', fresh: true}]];

test('ORCH-6731: a lone "!" asks for the command and goes nowhere', async () => {
  const {c, acts} = stoppedPage();
  for (const text of ['!', ' ! ']) assert.deepEqual(plain(await c.window.liveStoppedSend({id: 't_1'}, {text})), {ok: false, text: 'Type a command after !'});
  assert.equal(acts.length, 0);
});

test('ORCH-6731: Fresh start takes the words in the box with it, and the box is empty once they are on the ticket', async () => {
  const {c, fresh} = stoppedPage();
  c.liveMsgDraft.set('t_1', 'Start with the footer');
  assert.deepEqual(plain(await c.window.liveFreshBefore('t_1', FRESH)), [], 'only from Fresh start of the stopped pane');
  fresh();
  assert.deepEqual(plain(await c.window.liveFreshBefore('t_1', FRESH)), [['run.send', {ticket: 't_1', text: 'Start with the footer'}]]);
  assert.equal(c.liveMsgDraft.get('t_1'), 'Start with the footer', 'kept until the message is saved');
  c.window.liveFreshSent('t_1', 'Start with the footer');
  assert.equal(c.liveMsgDraft.has('t_1'), false);
  assert.deepEqual(plain(await c.window.liveFreshBefore('t_1', FRESH)), []);
  c.liveMsgDraft.set('t_1', '!ls');
  assert.deepEqual(plain(await c.window.liveFreshBefore('t_1', FRESH)), [], 'a command is no message to the helper');
});

test('ORCH-6731: files in the box go along; when they cannot be added nothing starts', async () => {
  const toasts = [], file = {name: 'a.png'};
  let ok = true;
  const {c, fresh} = stoppedPage({ticketAttachFiles: async () => ok ? {ok: true, names: ['a.png']} : {ok: false, text: 'Too big'}, ticketTalkText: (t, names) => t + ' + ' + names});
  c.window.orch = {toast: t => toasts.push(t)};
  c.liveMsgBoxes.set('t_1:stopped', {composer: {files: () => [file]}});
  c.liveMsgDraft.set('t_1', 'Look');
  fresh();
  ok = false;
  assert.equal(await c.window.liveFreshBefore('t_1', FRESH), null);
  assert.deepEqual(toasts, ['Too big']);
  ok = true;
  assert.deepEqual(plain(await c.window.liveFreshBefore('t_1', FRESH)), [['run.send', {ticket: 't_1', text: 'Look + a.png'}]]);
});

test('ORCH-6731: Fresh start with files: one upload for a double press and a retry, none while they load, long words as a file', async () => {
  let ups = 0, files = [{name: 'a.png', progress: 50}], open;
  const uploading = new Promise(r => { open = r; }), got = [];
  const {c, fresh} = stoppedPage({TALK_TYPED_MAX: 1500, ticketTalkText: (t, names) => t + '+' + names,
    ticketAttachFiles: async (id, f) => { ups++; got.push(f.map(x => x.name).join()); await uploading; return {ok: true, names: f.map(x => x.name)}; }});
  c.window.orch = {toast() {}};
  c.window.UI = {composerLongFile: () => ({name: 'long.md', progress: 100})};
  c.liveMsgBoxes.set('t_1:stopped', {composer: {files: () => files, clear() { files = []; }}});
  fresh();
  assert.equal(await c.window.liveFreshBefore('t_1', FRESH), null, 'still loading');
  files = [{name: 'a.png', progress: 100}];
  const one = c.window.liveFreshBefore('t_1', FRESH);
  assert.equal(await c.window.liveFreshBefore('t_1', FRESH), null, 'the second press');
  open();
  const ops = plain(await one);
  assert.deepEqual(plain(await c.window.liveFreshBefore('t_1', FRESH)), ops, 'a retry sends the same message');
  assert.equal(ups, 1);
  c.window.liveFreshSent('t_1', 'x');
  c.liveMsgDraft.set('t_1', 'w'.repeat(3000));
  assert.deepEqual(plain(await c.window.liveFreshBefore('t_1', FRESH)), [['run.send', {ticket: 't_1', text: '+long.md'}]]);
});
