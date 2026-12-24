// ORCH-4227 (Spaces 6): the Chat tab of a Space. The kit's pane split (how many panes fit, how a line moves), the
// tab's kept layout and the picker's sessions (the lead's report rows: live_chat.test.js).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const KIT = path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.js');
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, a + ' is not ' + b);

function kit() {
  const c = vm.createContext({window:{}, document:{}});
  vm.runInContext(fs.readFileSync(KIT, 'utf8'), c);
  return c.window.UI;
}

test('one pane on a phone, two on a laptop, three from 1600 px', () => {
  const most = kit().paneSplit.most;
  assert.equal(most(390), 1);
  assert.equal(most(720), 1);
  assert.equal(most(721), 2);
  assert.equal(most(1280), 2);
  assert.equal(most(1599), 2);
  assert.equal(most(1600), 3);
  assert.equal(most(1920), 3);
});

test('a line moves only the two sides beside it, each keeps at least a fifth of them', () => {
  const {resize, MIN} = kit().paneSplit;
  const z = resize([1, 1, 1], 0, 0.5);
  near(z[0], 0.5); near(z[1], 1 / 3 * 2 - 0.5); near(z[2], 1 / 3);
  const lo = resize([1, 1], 0, 0);
  near(lo[0], MIN); near(lo[1], 1 - MIN);
  const hi = resize([1, 1], 0, 5);
  near(hi[1], MIN);
  near(resize([2, 1, 1], 1, 0.1).reduce((a, b) => a + b, 0), 1);
});

test('equal sides', () => {
  assert.deepEqual([...kit().paneSplit.equal(3)].map(v => v.toFixed(4)), ['0.3333', '0.3333', '0.3333']);
});

test('the tab opens with the lead chat left and its terminal right; a kept layout is read with care', () => {
  global.window = {innerWidth:1280, UI:kit()};
  const sc = require('../src/orch_dashboard/web/pages/spacechat.js');
  assert.deepEqual(sc.scFresh().panes, [{s:'lead', v:'chat'}, {s:'lead', v:'term'}]);
  assert.deepEqual(sc.scClean(null).panes, sc.scFresh().panes);
  const L = sc.scClean({panes:[{s:'t_abc123', v:'term'}, {s:'../x', v:'chat'}, {s:'lead', v:'nope'}, {s:'lead'}, {s:'lead'}], sizes:[2, 'x', -1], one:'yes'});
  assert.deepEqual(L.panes, [{s:'t_abc123', v:'term'}, {s:'lead', v:'chat'}, {s:'lead', v:'chat'}]);
  assert.equal(L.one, false);
  assert.equal(L.sizes.length, 3);
  assert.equal(sc.scShown({...L, one:true}), 1);
  assert.equal(sc.scShown(L), 2);  // 1280 px: two fit
  global.window.innerWidth = 390;
  assert.equal(sc.scShown(L), 1);  // a phone shows one
  delete global.window;
});

test('the picker lists the lead, the helpers at work, then the open tickets with Start a helper here', () => {
  const tickets = {t_aaa111:{id:'t_aaa111', key:'FM-15', title:'Payments', status:'waiting', questions:[{id:'q1', answer:null}]},
    t_bbb222:{id:'t_bbb222', key:'FM-17', title:'Twint sign-up', status:'ready'},
    t_ccc333:{id:'t_ccc333', key:'FM-11', title:'Cameras', status:'done'}};
  global.window = {innerWidth:1280, DashHelpers:{helperState:() => ({state:'working', word:'Working'})}};
  global.ticketOf = id => tickets[id];
  global.clean = s => String(s || '').trim();
  global.state = {runs:{t_aaa111:{running:true}}};
  const {scSessions} = require('../src/orch_dashboard/web/pages/spacechat.js');
  const list = scSessions({lead:{state:{id:'t_lead01', running:true}}, tickets:Object.values(tickets).map(t => ({id:t.id}))});
  assert.deepEqual(list.map(x => [x.s, x.group, x.meta]), [
    ['lead', '', 'The space · Working'],
    ['t_aaa111', 'Helpers', 'Helper · Needs you'],
    ['t_bbb222', 'No helper yet', 'Start a helper here'],
  ]);
  assert.equal(scSessions({lead:{state:{id:null, running:false}}, tickets:[]})[0].meta, 'The space · Not started');
  for (const k of ['window', 'ticketOf', 'clean', 'state']) delete global[k];
});

// The Space's chat is the Live chat's drawing: its buttons answered only inside #live-dock, so Run here, Stop, the
// file chips and a running command's lines did nothing in a Space.
const WEB = path.join(__dirname, '../src/orch_dashboard/web/pages');
// a node inside `area` that carries `attrs`; closest() knows the page's "<area> [attr]" selectors
function nodeIn(area, attrs, dataset = {}) {
  const el = {dataset, disabled:false, closest(sel) {
    const m = /^(?::is\(([^)]*)\)|(#[\w-]+)) (?:button)?\[([\w-]+)\]$/.exec(sel);
    if (!m) return /^\[([\w-]+)\]$/.test(sel) && attrs.includes(sel.slice(1, -1)) ? el : null;
    return (m[1] || m[2]).split(',').map(x => x.trim()).includes(area) && attrs.includes(m[3]) ? el : null;
  }};
  return el;
}
for (const area of ['#live-dock', '.space-chat-area']) {
  test('the buttons of a chat work in ' + area, () => {
    const src = fs.readFileSync(path.join(WEB, 'livechat.js'), 'utf8'), did = [];
    let click = null;
    const c = vm.createContext({window:{}, document:{addEventListener:(t, f) => { if (t === 'click') click = f; }},
      previewFile:(...a) => did.push(['file', ...a]), liveHereRun:() => did.push(['run here']), liveHereStop:() => did.push(['stop']),
      liveRunIn:(...a) => did.push(['run', ...a])});
    vm.runInContext(src.slice(src.lastIndexOf("if (typeof window === 'object' && typeof document === 'object'")), c);
    click({target:nodeIn(area, ['data-live-file'], {ticket:'t_abc123', liveFile:'plan.md'})});
    click({target:nodeIn(area, ['data-live-here', 'data-live-here-run'])});
    click({target:nodeIn(area, ['data-live-here', 'data-live-here-stop'])});
    click({target:nodeIn(area, ['data-live-run'], {liveRun:'plain', ticket:'t_abc123', cmd:'ls'})});
    assert.deepEqual(did, [['file', 't_abc123', 'artifacts', 'plan.md'], ['run here'], ['stop'], ['run', 'plain', 't_abc123', 'ls']]);
  });

  test('a command run in the chat is read again and can be stopped in ' + area, async () => {
    const filled = [], acts = [], box = {dataset:{liveChat:'t_abc123'}, hidden:false};
    let click = null;
    const c = vm.createContext({window:{}, state:{}, setTimeout:() => 0, clearTimeout() {}, liveChatFill:b => filled.push(b),
      act:async (op, args) => { acts.push([op, args.ticket, args.job]); return {ok:true}; },
      fetch:async () => ({ok:true, json:async () => ({jobs:[{id:'j_1', state:'running'}]})}),
      document:{addEventListener:(t, f) => { if (t === 'click') click = f; },
        querySelectorAll:sel => sel.replace(/^:is\(|\) \[data-live-chat\]$| \[data-live-chat\]$/g, '').split(',').some(x => x.trim() === area) ? [box] : []}});
    vm.runInContext(fs.readFileSync(path.join(WEB, 'livestopped.js'), 'utf8'), c);
    c.window.liveJobsLoad('t_abc123', true);
    await new Promise(r => setImmediate(r));
    assert.deepEqual(filled, [box]);
    await click({target:nodeIn(area, ['data-live-job-stop'], {ticket:'t_abc123', liveJobStop:'j_1'})});
    assert.deepEqual(acts, [['run.local.stop', 't_abc123', 'j_1']]);
  });
}
