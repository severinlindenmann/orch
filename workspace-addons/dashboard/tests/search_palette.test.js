'use strict';
// ORCH-3699 (owner picked A): the search palette's groups (pages/search.js) and the Live row's working count.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {searchGroups, searchHit, searchNeed, searchWorking, SEARCH_MAX} = require('../src/orch_dashboard/web/pages/search.js');

const src = {
  needs:[{id:'need-0', label:'Which login button should stay?', key:'PIL-12', kind:'question', href:'#ticket/t_a'}, {id:'need-1', label:'Flyer is ready to check', key:'PIL-21', kind:'check', href:'#review'}],
  helpers:[{id:'helper-s1', label:'Clean up the customer list', key:'PIL-31', href:'#addon/focus/t/s1'}],
  pages:[{id:'home', label:'Home', href:'#home'}, {id:'addon-monitor', label:'Monitor', href:'#addon/monitor', addon:true, words:'monitor'}],
  actions:[{id:'new', label:'New ticket', hint:'N', run(){}}],
  tickets:[{id:'t-1', key:'PIL-12', label:'Fix the login page', href:'#ticket/t_a'}, {id:'t-2', key:'PIL-30', label:'Write the newsletter', href:'#ticket/t_b'}],
};

test('nothing typed: Needs you first, then Helpers working, Go to and Do; no ticket list', () => {
  const g = searchGroups('', src);
  assert.deepEqual(g.map(x => x.head), ['Needs you', 'Helpers working', 'Go to', 'Do']);
  assert.equal(g[0].rows[0].icon, 'comment');
  assert.equal(g[0].rows[1].icon, 'check');
  assert.equal(g[1].rows[0].hint, 'Watch');
  assert.equal(g[2].rows[1].hint, 'Add-on');
});

test('typed words match key and title in every group, and the last row searches all tickets', () => {
  const g = searchGroups('login', src);
  assert.deepEqual(g.map(x => x.head), ['Needs you', 'Tickets']);
  const t = g.at(-1).rows;
  assert.equal(t[0].key, 'PIL-12');
  assert.equal(t.at(-1).href, '#tickets?q=login');
  assert.match(t.at(-1).label, /login/);
  assert.deepEqual(searchGroups('pil-30', src).at(-1).rows.map(r => r.id), ['t-2', 'tickets-all']);
  assert.deepEqual(searchGroups('mon', src).find(x => x.head === 'Go to').rows.map(r => r.id), ['addon-monitor']);
});

test('every word must hit; nothing found still offers the ticket search', () => {
  assert.equal(searchHit('fix page', 'PIL-12', 'Fix the login page'), true);
  assert.equal(searchHit('fix lunch', 'PIL-12', 'Fix the login page'), false);
  const g = searchGroups('zzz', src);
  assert.deepEqual(g.map(x => x.head), ['Tickets']);
  assert.equal(g[0].rows.length, 1);
});

test('long lists are cut: at most a few needs, helpers and pages before anything is typed', () => {
  const many = n => Array.from({length:n}, (_, i) => ({id:'x' + i, label:'Row ' + i, href:'#'}));
  const g = searchGroups('', {needs:many(9), helpers:many(9), pages:many(16)});
  assert.equal(g[0].rows.length, SEARCH_MAX.needs);
  assert.equal(g[1].rows.length, SEARCH_MAX.helpers);
  assert.equal(g[2].rows.length, SEARCH_MAX.pages);
  assert.equal(searchGroups('row', {pages:many(16)})[0].rows.length, 16);  // typed: every page that matches
});

test('the Live row counts only helpers at work', () => {
  assert.equal(searchWorking([{status:'working'}, {status:'idle'}, {status:'needs-you'}, {status:'working'}]), 2);
  assert.equal(searchWorking(null), 0);
});

test('the menu: Search row above the menu, Live under Review and out of the Add-ons list, Report a problem in the foot', () => {
  const web = f => fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web', f), 'utf8');
  const html = web('index.html'), app = web('app.js');
  assert.ok(html.indexOf('id="side-search"') < html.indexOf('id="side-nav"'));
  assert.ok(html.indexOf('id="report-problem"') > html.indexOf('<div class="side-foot person-row">'));
  assert.ok(html.indexOf('pages/search.js') < html.indexOf('src="app.js"'));
  assert.match(app, /navLink\('#review', 'Review'[^\n]*\n\s*liveNav\(navLink\),/);
  assert.match(app, /menuPages\(\)\.filter\(a => a\.page\?\.live_session !== true\)/);
});

test('a result the Reviewer left for the person is ready to check, like on Home; only stopped work says it stopped', () => {
  assert.deepEqual(searchNeed({question:null, stopped:'reviewer:unsure'}, 'Flyer'), {check:true, label:'Flyer is ready to check'});
  assert.deepEqual(searchNeed({question:null}, 'Flyer'), {check:true, label:'Flyer is ready to check'});
  assert.deepEqual(searchNeed({question:null, stopped:'helper:failing'}, 'Flyer'), {check:false, label:'Flyer: the work stopped'});
  assert.deepEqual(searchNeed({question:null, start:true}, 'Flyer'), {check:false, label:'Flyer: the helper could not start'});
});
