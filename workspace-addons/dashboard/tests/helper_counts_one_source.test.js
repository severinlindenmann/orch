'use strict';
// ORCH-4161 (e2e r12 #15, #16): one count of working helpers and of what needs the person on every page. Live said
// "5 of 4 helpers working" (it counted every open session, an idle one on a ticket in Review too) while its header,
// the menu and Monitor said 4; Review once said "You're up to date" while its badge said 5.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const W = require(path.join(WEB, 'pages/livewall.js'));
const S = require(path.join(WEB, 'pages/live-start.js'));
const {searchWorking} = require(path.join(WEB, 'pages/search.js'));

const live = state => ({running:true, claim:{mode:'live'}, helper:{state}});

test('Live never says more working than the limit', () => {
  assert.equal(W.liveWallPlaces({working:5, max:4}), '4 of 4 helpers working · 1 more past the limit');
  assert.equal(W.liveWallPlaces({working:4, max:4}), '4 of 4 helpers working');
  assert.equal(W.liveWallPlaces({working:6, max:1}), '1 of 1 helper working · 5 more past the limit');
  assert.equal(W.liveWallPlaces({working:3, max:null}), '3 helpers working', 'no limit: the number alone');
  for (let n = 0; n < 12; n++) {
    const [used, of] = /^(\d+) of (\d+)/.exec(W.liveWallPlaces({working:n, max:4})).slice(1).map(Number);
    assert.ok(used <= of, n + ' working read ' + used + ' of ' + of);
  }
});

test('the e2e r12 case: idle sessions on tickets in Review hold no place and are not working', () => {
  // five open sessions: two idle on tickets in Review (the limit leaves them out), one on hold, two working
  const runs = {a:live('idle'), b:live('idle'), c:live('waiting'), d:live('working'), e:live('starting')};
  const counts = {working:2, places:{held:3, max:4}};
  const p = S.liveStartPlaces(runs, {live_max:4}, null, counts);
  assert.equal(p.used, 3, 'the places the limit counts, not every open session (5)');
  assert.equal(p.working, 2, 'the core\'s working number');
  assert.equal(p.full, false);
  assert.equal(W.liveWallTotal(5, p), '5 helpers · 2 of 4 helpers working');
  // the header says the same working number as the line under it
  const sessions = ['a', 'b', 'c', 'd', 'e'].map(id => ({id, status:'working'}));
  const head = W.liveWallSummary(sessions, 0, null, counts.working);
  assert.equal(head.find(x => x.s === 'working').text, '2 working');
  assert.equal(searchWorking(sessions, counts), 2, 'the menu\'s "N working" is the same number');
});

test('an older core without the counts: the page counts as before', () => {
  const p = S.liveStartPlaces({a:live('working'), b:live('idle')}, {live_max:4}, null, undefined);
  assert.equal(p.used, 2);
  assert.equal(p.working, 1);
  assert.equal(searchWorking([{status:'working'}, {status:'idle'}], null), 1);
  const head = W.liveWallSummary([{id:'a', status:'working'}, {id:'b', status:'working'}], 0, null, undefined);
  assert.equal(head.find(x => x.s === 'working').text, '2 working');
});

test('the full start choice reads the places the limit counts', () => {
  const p = S.liveStartPlaces({a:live('working')}, {live_max:2}, null, {working:1, places:{held:2, max:2}});
  assert.equal(p.full, true);
  assert.match(S.liveStartPlacesText(p), /^All 2 helper places are in use\./);
});

// --- Review: "You're up to date" only after a good read ---
function reviewCtx(state, total) {
  const c = {h:() => ({}), window:{DashHelpers:{}, UI:{}}, document:{addEventListener(){}, getElementById:() => null},
    addEventListener(){}, localStorage:{getItem:() => null, setItem(){}}, setTimeout, clearTimeout, array:v => Array.isArray(v) ? v : [],
    clean:String, state, mounts:new Map(), snapshot:false, needsYouTotal:() => total};
  vm.createContext(c); vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/review.js'), 'utf8'), c); return c;
}
const CARD = {id:'core:q:t_abcdef:q3', ticket:'t_abcdef', ticket_key:'DT-41', key:'q3', kind:'question', card:{kind:'question', title:'Pick one'}};

test('Review keeps loading while its card list is not read or failed', () => {
  assert.equal(reviewCtx({}, 0).reviewStackReady([], 0, 1000), false, 'no review data yet');
  const f = reviewCtx({review:{cards:[], failed:true}}, 5);
  assert.equal(f.reviewStackReady([], 5, 1000), false, 'the list timed out');
  assert.throws(() => f.reviewStackReady([], 5, 1000 + 15000), /could not be read/, 'failing on: an error, never up to date');
  const snap = reviewCtx({}, 0); snap.snapshot = true;
  assert.equal(snap.reviewStackReady([], 0, 1000), true, 'a snapshot has no card list to wait for');
  assert.equal(reviewCtx({review:{cards:[]}}, 0).reviewStackReady([], 0, 1000), true, 'nothing waits: up to date');
  assert.equal(reviewCtx({review:{cards:[CARD]}}, 1).reviewStackReady([CARD], 1, 1000), true);
});

const TRUST = 15000;  // pages/review.js REVIEW_TRUST_MS
test('Review does not say up to date while the badge says things wait, for a short while', () => {
  const c = reviewCtx({review:{cards:[]}}, 5);
  assert.equal(c.reviewStackReady([], 5, 1000), false, 'the badge says 5: the next state brings the cards');
  assert.equal(c.reviewStackReady([], 5, 1000 + TRUST - 1), false);
  assert.equal(c.reviewStackReady([], 5, 1000 + TRUST), true, 'never loading for ever');
  assert.equal(c.reviewStackReady([CARD], 5, 99999), true);
  return reviewCtx({review:{cards:[]}}, 5).reviewApi().stack().then(v => assert.equal(v, null, 'the deck gets null: the kit keeps what it shows'));
});
