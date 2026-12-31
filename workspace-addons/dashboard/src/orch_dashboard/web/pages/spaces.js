'use strict';
// Spaces (#spaces, #space/<id>[/review|/files|/links], ORCH-4224; draft D2 that Severin picked on ORCH-4202): one place per bigger topic.
// The list: one card per space (goal, how far, who works, end), New space, the finished ones with Open again.
// One Space: its head (goal, end, how far), a card per helper at work on its tickets, then Work, Review, Files and Links.
//   Review (ORCH-4412, owner's pick A and draft D on ORCH-4410): the Review page for this Space's questions, results and
//   stopped work (pages/review.js with the Space as its scope), under the same head as every tab; the tab says its
//   number. These never show in the main Review. The Work head says "3 questions wait for you" with a link to it.
//   Work: the plan: one add line (a pasted
//   screenshot goes with the new to-do), rows by stage Now · Next · Later · Ideas with the same columns on every row
//   (who, stage chip, …), drag to another place or stage, tick a to-do done, Done at the end. A row opens in place:
//   its note and its files (paste, drop or pick). Files: every file of its to-dos and tickets, linked, and the notes.
//   Links (ORCH-4511): every link of its tickets. Files and Links: search, newest first by day, sort by a column.
// The lead helper, sending helpers and the Chat tab come with Spaces 4 to 6; until then the page shows what runs.
// Data: /api/spaces and /api/space/<id> (orch.spaces, read here); clicks: ops space.* (orch space ...), and a ticket's
// note and files through ticket.edit / ticket.attach. Kit widgets: .space-card, .helper-card, .plan-row, .stage-chip,
// .task-panel, .space-file (widgets.css, gallery "Spaces").
const SP_STAGES = [['now', 'Now'], ['next', 'Next'], ['later', 'Later'], ['idea', 'Ideas']];
const SP_ID = /^s_[a-z0-9]{6,16}$/;
const SP_FILE_MAX = 20 * 1024 * 1024;
const spUi = {list:null, listAt:0, listLoading:false, listFailed:false, data:new Map(), at:new Map(), loading:new Set(), failed:new Set(), again:new Set(), listAgain:false,
  sig:new Map(), panel:null, doneOpen:false, addFiles:[], addStage:'next', busy:new Set(), drag:null, run:new Map(), runBusy:false, runTitles:new Map(), q:{files:'', links:''}, sort:null, moves:0, shown:[]};
const spArr = v => Array.isArray(v) ? v : [];
const spStageWord = s => (SP_STAGES.find(x => x[0] === s) || [s, s])[1];
// a CSS variable on a node through its style object (style-src 'self' refuses a style attribute set from script)
const spVar = (node, k, v) => { node.style.setProperty(k, v); return node; };
const spDot = tone => spVar(h('span', {className:'sdot'}), '--c', 'var(--' + tone + ')');
const spChipWord = s => s === 'idea' ? 'Idea' : spStageWord(s);

// ---- reading
async function spacesLoad(force = false) {
  if (snapshot) return;
  if (spUi.listLoading) { if (force) spUi.listAgain = true; return; }
  if (!force && (spUi.list || spUi.listFailed)) return;
  spUi.listLoading = true;
  try {
    const res = await fetch('/api/spaces', {cache:'no-store'});
    if (!res.ok) throw new Error(String(res.status));
    spUi.list = await res.json(); spUi.listFailed = false; spUi.listAt = Date.now();
  } catch (_) { spUi.listFailed = true; spUi.listAt = Date.now(); }  // a failed read waits as long as a good one
  finally { spUi.listLoading = false; if (spUi.listAgain) { spUi.listAgain = false; spacesLoad(true); } }
  if (['spaces', 'space'].includes(route().kind)) render();
}
async function spaceLoad(sid, force = false) {
  if (snapshot || !SP_ID.test(sid)) return;
  if (spUi.loading.has(sid)) { if (force) spUi.again.add(sid); return; }
  if (!force && (spUi.data.has(sid) || spUi.failed.has(sid))) return;
  spUi.loading.add(sid);
  try {
    const res = await fetch('/api/space/' + sid, {cache:'no-store'});
    if (res.status === 404) { spUi.data.set(sid, null); spUi.failed.delete(sid); }
    else if (!res.ok) throw new Error(String(res.status));
    else { spUi.data.set(sid, await res.json()); spUi.failed.delete(sid); }
    spUi.at.set(sid, Date.now());
  } catch (_) { spUi.failed.add(sid); spUi.at.set(sid, Date.now()); }  // a failed read waits as long as a good one
  finally { spUi.loading.delete(sid); if (spUi.again.delete(sid)) spaceLoad(sid, true); }
  if (route().kind === 'space' && route().id === sid) render();
}
// The live state moves on (a helper ticked a step, a question came, a ticket was done): read the space again when what
// the state says about its tickets changed, and at least every 20 s while the page is open (an agent's orch space ...).
function spaceFollow(sid) {
  const d = spUi.data.get(sid);
  if (!d) return;
  const ids = new Set(spArr(d.tickets).map(t => t.id));
  const sig = tickets().filter(t => ids.has(t.id) || t.space === sid).map(t => [t.id, t.status, t.space, spArr(t.checklist).filter(c => c?.done).length, spArr(t.questions).filter(q => q && q.answer == null).length].join(':')).join('|');
  const was = spUi.sig.get(sid);
  spUi.sig.set(sid, sig);
  if ((was !== undefined && was !== sig) || Date.now() - (spUi.at.get(sid) || 0) > 20000) spaceLoad(sid, true);
}

// ---- small parts
const spIcon = (sp, cls = '') => h('span', {className:'space-icon' + (cls ? ' ' + cls : ''), 'aria-hidden':'true'}, sp?.icon || iconEl('space'));
const spCount = n => h('span', {className:'count-n'}, String(n));
const spBar = (done, total, label) => h('span', {className:'steps-bar', 'aria-label':label || (done + ' of ' + total + ' done')},
  h('span', {className:'progress'}, spVar(h('span'), '--value', Math.round(100 * done / Math.max(1, total)) + '%')), h('span', {className:'meta'}, done + ' of ' + total));
const spEnds = sp => sp.ends ? 'Ends ' + date(sp.ends) : 'Open-ended';
const spTicketDone = t => ['done', 'dropped', 'review'].includes(t?.status);
const spPictureName = n => /\.(png|jpe?g|gif|webp)$/i.test(String(n || ''));
function spFileUrl(sid, f, download) {
  if (f.todo) return '/api/space/' + sid + '/file/' + encodeURIComponent(f.name) + (download ? '?dl=1' : '');
  return '/api/file?t=' + encodeURIComponent(f.ticket) + '&k=artifacts&n=' + encodeURIComponent(f.name) + (download ? '&dl=1' : '');
}
// helpers at work on the space's tickets (the core's runs, as Home's Working now reads them)
function spHelpers(ids) {
  const mine = tickets().filter(t => ids.has(t.id));
  return window.DashHelpers.helperRows(mine, state.runs, state.counts).filter(r => !r.finished && ['working', 'starting', 'waiting', 'you', 'idle', 'stuck', 'limit'].includes(r.state));
}
// ORCH-4412: what this Space's Review holds (pages/home.js needsToday with the Space as scope), 0 with no such page
const spWaiting = sid => typeof needsToday === 'function' ? needsToday(sid).count || 0 : 0;
// the tickets whose open question waits there: their Work row says "Asks you"
const spAsks = sid => new Set(typeof needsToday === 'function' ? spArr(needsToday(sid).askedItems).filter(i => i && i.question).map(i => i.ticket) : []);

// ---- the Spaces list
function spacesPage() {
  spacesLoad();
  if (spUi.list && Date.now() - spUi.listAt > 20000) spacesLoad(true);
  const make = () => h('button', {type:'button', className:'btn primary', 'data-sp-act':'new', 'data-key':'spaces-new'}, iconEl('plus'), 'New space');
  // ORCH-4802: with no Space yet the page is one empty state with the one New space
  const none = !!spUi.list && !spArr(spUi.list.spaces).length;
  const head = heading('Spaces', 'One place per bigger topic: all its open work in one list, and its files.', {actions:none ? null : make()});
  if (spUi.listFailed && !spUi.list) return fragment(head, h('section', {className:'card error-state', 'data-key':'spaces-failed'}, h('strong', {}, 'The spaces could not be read.'),
    h('button', {type:'button', className:'btn outline sm', 'data-sp-act':'retry-list'}, 'Try again')));
  if (!spUi.list) return fragment(head, h('div', {'data-key':'spaces-loading', 'aria-busy':'true'}, typeof skeletonFor === 'function' ? skeletonFor('section') : null));
  if (none) return fragment(head, window.UI.pageEmpty({title:'No spaces yet', text:'A name and one line about the goal is enough. For example: Summer camp 2027.', step:make(), dataKey:'spaces-empty'}));
  const all = spArr(spUi.list.spaces), open = all.filter(s => !s.finished_at), done = all.filter(s => s.finished_at);
  const card = sp => {
    const ids = new Set(spArr(sp.tickets)), c = sp.counts || {}, total = (c.tickets || 0) + (c.todos || 0), open = (c.tickets_open || 0) + (c.todos_open || 0);
    const needs = spWaiting(sp.id), helpers = spHelpers(ids).length;
    return h('a', {className:'card space-card', href:'#space/' + sp.id, 'data-key':'space-card-' + sp.id},
      spIcon(sp),
      h('span', {className:'space-card-main'},
        h('span', {className:'space-card-top'}, h('strong', {className:'space-card-name'}, clean(sp.name)),
          needs ? h('span', {className:'chip attn', 'data-key':'space-needs-' + sp.id}, needs + (needs === 1 ? ' needs you' : ' need you')) : null),
        sp.goal ? h('span', {className:'space-card-goal'}, clean(sp.goal)) : null,
        h('span', {className:'progress-labeled'}, h('span', {className:'progress'}, spVar(h('span'), '--value', Math.round(100 * (total - open) / Math.max(1, total)) + '%')),
          h('span', {className:'progress-text'}, h('span', {}, (total - open) + ' of ' + total + ' done'), h('span', {}, open + ' open'))),
        h('span', {className:'space-card-facts meta'},
          h('span', {}, helpers ? [spDot('working'), helpers + (helpers === 1 ? ' helper at work' : ' helpers at work')] : 'No helper at work'),
          h('span', {}, spEnds(sp)), sp.updated_at ? h('span', {}, 'Last change ' + age(sp.updated_at)) : null)));
  };
  const newCard = h('button', {type:'button', className:'space-card space-card-new', 'data-sp-act':'new', 'data-key':'space-card-new'}, iconEl('plus'), h('strong', {}, 'New space'),
    h('span', {className:'meta'}, 'A name and one line about the goal is enough'));
  // no open space: the New space button on top is the one way to make one (ORCH-5056)
  const grid = open.length ? h('div', {className:'space-grid', 'data-key':'space-grid'}, open.map(card), newCard) : null;
  const finished = done.length ? h('section', {className:'stack-sm', 'aria-label':'Finished spaces', 'data-key':'spaces-finished'},
    h('h2', {className:'section-title'}, 'Finished ', spCount(done.length)),
    h('div', {className:'card'}, done.map(sp => h('div', {className:'card-row space-fin-row', 'data-key':'space-fin-' + sp.id}, spIcon(sp, 'sm'),
      h('span', {className:'grow space-fin-text'}, h('a', {href:'#space/' + sp.id}, h('strong', {}, clean(sp.name))), h('span', {className:'meta'}, 'Finished ' + date(sp.finished_at) + ' · its open tickets stay on Tickets · files are kept')),
      h('span', {className:'chip success'}, iconEl('check'), 'Finished'),
      h('button', {type:'button', className:'btn outline sm', 'data-sp-act':'reopen', 'data-space':sp.id, 'data-key':'space-reopen-' + sp.id}, 'Open again'))))) : null;
  return fragment(head, grid, finished);
}

// ---- New space: a name, one line about the goal, an end date if it has one
function spNewDialog() {
  const {d, actions} = dialog('New space', 'dialog sheet-phone');
  const name = h('input', {className:'input', 'data-key':'space-new-name', required:'', maxlength:'80', placeholder:'Summer camp 2027', autocomplete:'off'});
  const goal = h('input', {className:'input', 'data-key':'space-new-goal', maxlength:'300', placeholder:'What should be true when this is done?', autocomplete:'off'});
  const ends = h('input', {className:'input space-date', type:'date', 'data-key':'space-new-ends'});
  const make = h('button', {type:'submit', className:'btn primary', 'data-key':'space-new-make'}, 'Make the space');
  const form = h('form', {className:'stack', 'data-key':'space-new-form'},
    h('label', {className:'field'}, 'Name', name),
    h('label', {className:'field'}, 'Goal, in one line', goal),
    h('label', {className:'field'}, h('span', {}, 'End date ', h('span', {className:'meta'}, 'optional: leave it empty for an open-ended space')), ends));
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const nm = String(name.value || '').trim();
    if (!nm) { name.focus(); return; }
    make.disabled = true;
    const r = await act('space.new', {name:nm, ...(goal.value.trim() ? {goal:goal.value.trim()} : {}), ...(ends.value ? {ends:ends.value} : {})});
    make.disabled = false;
    if (!r.ok) { window.orch.toast(r.text || 'That did not work. Try again.', 'error'); return; }
    const sid = r.state?.space?.id;
    await window.orch.close(d);
    spUi.list = null; spacesLoad(true);
    if (sid && SP_ID.test(sid)) location.hash = '#space/' + sid;
    window.orch.toast('Made the space ' + nm, 'ok');
  });
  actions.prepend(make);
  form.append(actions);
  d.append(form);
  window.orch.open(d);
  setTimeout(() => name.focus(), 0);
}

// ---- one Space
function spacePage(r) {
  const sid = r.id;
  spaceLoad(sid);
  const d = spUi.data.get(sid);
  if (d) spaceFollow(sid);
  if (d === null) return h('section', {className:'card page-empty', 'data-key':'space-missing'}, h('h2', {}, 'This space is gone'), h('p', {}, 'It may have been deleted, or the link is wrong.'), h('a', {className:'btn outline sm', href:'#spaces'}, 'All spaces'));
  if (!d && spUi.failed.has(sid)) return h('section', {className:'card error-state', 'data-key':'space-failed'}, h('strong', {}, 'This space could not be read.'),
    h('button', {type:'button', className:'btn outline sm', 'data-sp-act':'retry', 'data-space':sid}, 'Try again'));
  if (!d) return h('div', {'data-key':'space-loading', 'aria-busy':'true'}, typeof skeletonFor === 'function' ? skeletonFor('section') : null);
  const ids = new Set(spArr(d.tickets).map(t => t.id)), tab = ['files', 'links', 'review', 'chat'].includes(r.tab) ? r.tab : 'work';
  spUi.shown = [sid, tab];
  const rows = spRows(d), openN = rows.filter(x => !x.done).length, doneN = rows.length - openN, files = spArr(d.files), links = spArr(d.links);
  const helpers = spHelpers(ids), waiting = spWaiting(sid);
  const finished = !!d.finished_at;
  const head = h('section', {className:'space-head', 'aria-label':'About this space', 'data-key':'space-head'},
    spIcon(d),
    h('div', {className:'space-head-main'},
      h('h1', {className:'space-name'}, clean(d.name)),
      d.goal ? h('p', {className:'space-goal'}, clean(d.goal)) : null,
      h('p', {className:'meta'}, waiting ? [h('a', {className:'space-wait', href:'#space/' + sid + '/review', 'data-key':'space-wait'}, spDot('warning'), waiting + (waiting === 1 ? ' question waits for you' : ' questions wait for you')), ' · '] : null,
        [finished ? 'Finished ' + date(d.finished_at) : spEnds(d), openN + ' open', helpers.length ? helpers.length + (helpers.length === 1 ? ' helper at work' : ' helpers at work') : 'No helper at work'].join(' · ')),
      ids.size ? h('p', {className:'meta'}, 'Its tickets are hidden on the Tickets list · ', h('a', {href:'#tickets?spaces=1', 'data-key':'space-show-tickets'}, 'Show them')) : null),
    h('div', {className:'progress-labeled space-head-prog'}, h('span', {className:'progress'}, spVar(h('span'), '--value', Math.round(100 * doneN / Math.max(1, rows.length)) + '%')),
      h('span', {className:'progress-text'}, h('span', {'data-key':'space-progress'}, doneN + ' of ' + rows.length + ' done'))),
    h('div', {className:'space-head-acts'},
      finished ? h('button', {type:'button', className:'btn outline sm', 'data-sp-act':'reopen', 'data-space':sid, 'data-key':'space-reopen'}, 'Open again')
        : h('button', {type:'button', className:'btn outline sm', 'data-sp-act':'focus-add', 'data-key':'space-add-task'}, iconEl('plus'), 'Add a task'),
      h('details', {className:'menu', 'data-key':'space-menu'}, h('summary', {className:'btn ghost sm icon', 'aria-label':'More for this space', title:'More for this space'}, iconEl('more')),
        h('div', {className:'menu-pop menu-right', role:'menu'},
          h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-sp-act':'edit', 'data-key':'space-edit'}, 'Change name, goal or end'),
          h('a', {className:'menu-item', role:'menuitem', href:'#tickets?spaces=1'}, 'Its tickets on Tickets'),
          finished ? null : h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-sp-act':'finish', 'data-key':'space-finish'}, 'Finish space')))));
  const crew = helpers.length ? h('section', {className:'helper-cards', 'aria-label':'Who works here', 'data-key':'space-crew'}, helpers.map(spHelperCard)) : null;
  const tabs = h('div', {className:'tabs glide space-tabs', role:'tablist', 'aria-label':'This space', 'data-key':'space-tabs'},
    h('a', {role:'tab', href:'#space/' + sid, 'aria-selected':String(tab === 'work'), 'data-key':'space-tab-work'}, 'Work', h('sup', {}, String(openN))),
    h('a', {role:'tab', href:'#space/' + sid + '/review', 'aria-selected':String(tab === 'review'), 'data-key':'space-tab-review'}, 'Review',
      waiting ? h('span', {className:'count', title:window.DashHelpers.needsYou(waiting), 'data-key':'space-review-n'}, String(waiting)) : null),
    h('a', {role:'tab', href:'#space/' + sid + '/files', 'aria-selected':String(tab === 'files'), 'data-key':'space-tab-files'}, 'Files', h('sup', {}, String(files.length))),
    h('a', {role:'tab', href:'#space/' + sid + '/links', 'aria-selected':String(tab === 'links'), 'data-key':'space-tab-links'}, 'Links', h('sup', {}, String(links.length))),
    typeof spaceChatTab === 'function' ? h('a', {role:'tab', href:'#space/' + sid + '/chat', 'aria-selected':String(tab === 'chat'), 'data-key':'space-tab-chat'}, 'Chat') : null);
  // ORCH-4506 (owner picked draft A, 25 Dec): the same head on every tab; the one-line head of ORCH-4412 is gone
  if (tab === 'review') return h('div', {className:'space-page stack', 'data-space-page':sid, 'data-key':'space-page-' + sid}, head, crew, tabs,
    h('div', {role:'tabpanel', 'aria-label':'Review', 'data-key':'space-review'}, typeof reviewPage === 'function' ? reviewPage(sid) : null));
  const body = tab === 'files' || tab === 'links' ? spListTab(d, tab) : tab === 'chat' && typeof spaceChatTab === 'function' ? spaceChatTab(d, finished) : spWorkTab(d, rows, finished);
  return h('div', {className:'space-page stack', 'data-space-page':sid, 'data-key':'space-page-' + sid}, head, crew, tabs, body);
}
// the model a helper runs on, as a word (ORCH-4498): a run gives a name, a ticket its model record {name, by, why};
// the record itself printed as [object Object] on the card
function spModelWord(m) {
  const v = String((m && typeof m === 'object' ? m.name : m) || '').trim();
  return /^(opus|sonnet|haiku|fable)$/i.test(v) ? v.charAt(0).toUpperCase() + v.slice(1).toLowerCase() : v;
}

// ---- motion (ORCH-4506, draft A "Glide"; the kit's orch.tabsFrom / tabsGlide / flip / reveal / leave)
const spTabs = main => main.querySelector('.space-tabs'), spTabPage = main => main.querySelector(':scope>[role=tabpanel]');  // render() puts the page's parts right into main
// before a repaint: null unless only the tab of the same Space changes (spUi.shown: the tab
// drawn last; the address does not say it, and a click marks the new tab before the repaint, components.js)
function spaceTabFrom(main, r) {
  const [sid, tab] = spUi.shown, old = spTabs(main)?.querySelector('[data-key="space-tab-' + tab + '"]');
  if (!old || !spTabPage(main) || sid !== r.id || tab === r.tab) return null;
  return {from:window.orch.tabsFrom(spTabs(main), spTabPage(main), old)};
}
// after it: the head and the tabs stay where they are. Far down the old page the new one starts at its top, right under
// the tabs; a short new page keeps enough room below, so the browser does not pull the head down.
function spaceTabGlide(main, sw, now, to) {
  const tabs = spTabs(main), panel = spTabPage(main);
  if (!tabs || !panel) { window.scrollTo(...to); return; }
  const top = panel.getBoundingClientRect().top + window.scrollY;
  const under = (parseFloat(getComputedStyle(tabs).top) || 0) + tabs.offsetHeight + (parseFloat(getComputedStyle(tabs.parentElement).rowGap) || 0);
  const y = to[1] || Math.min(now[1], Math.max(0, Math.round(top - under)));  // Back goes to where that page was
  const short = y + window.innerHeight - document.documentElement.scrollHeight;
  if (y && short > 0) main.style.minHeight = main.offsetHeight + short + 'px';
  window.scrollTo(now[0], y);
  window.orch.tabsGlide(sw.from, tabs, panel, main);
}
// the plan's rows glide only after the person did something here, never on a routine refresh
const spMoves = () => { spUi.moves = Date.now() + 4000; };
const spMoving = main => [...main.querySelectorAll('[data-key="space-plan"] :is(.plan-row,.plan-stage-h,.plan-stage-none,.plan-done>summary)')]
  .map(el => [el.dataset.key || el.className + (el.closest('[data-key]')?.dataset.key || ''), el]);
function spaceRowsFrom(main) {
  if (!(Date.now() < spUi.moves) || !spTabs(main)) return null;
  return new Map(spMoving(main).map(([k, el]) => [k, {el, rect:el.getBoundingClientRect(), panel:el.classList.contains('is-open')}]));
}
function spaceRowsGlide(main, before) {
  if (!before.size) return;
  const seen = rect => rect.height > 0 && rect.bottom > 0 && rect.top < window.innerHeight;
  let moved = false;
  for (const [k, el] of spMoving(main)) {
    const was = before.get(k), now = el.getBoundingClientRect(), row = el.classList.contains('plan-row');
    before.delete(k);
    if (!now.height) { if (row && was && seen(was.rect)) { window.orch.leave(was.el === el ? el.cloneNode(true) : was.el, was.rect, document.body, {x:16, y:0}); moved = true; } continue; }
    if (!was || !was.rect.height) { if (row && seen(now)) { window.orch.reveal(el, {x:-12, y:0}); moved = true; } continue; }
    if (Math.abs(was.rect.top - now.top) >= 1 && (seen(was.rect) || seen(now))) { window.orch.flip(el, was.rect, {scale:false}); moved = true; }
    if (row && !was.panel && el.classList.contains('is-open')) { window.orch.reveal(el.querySelector('.task-panel'), {y:-8}); moved = true; }
  }
  for (const {el, rect} of before.values()) if (el.classList.contains('plan-row') && seen(rect)) { window.orch.leave(el, rect, document.body, {x:16, y:0}); moved = true; }
  if (moved) spUi.moves = 0;
}
// arrow keys go through the tabs, as in Settings and on a ticket
document.addEventListener('keydown', e => {
  const tab = e.target.closest?.('.space-tabs [role=tab]');
  if (!tab || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key) || e.metaKey || e.ctrlKey || e.altKey) return;
  e.preventDefault();
  const all = [...tab.parentElement.querySelectorAll('[role=tab]')], n = all.indexOf(tab);
  const next = e.key === 'Home' ? all[0] : e.key === 'End' ? all[all.length - 1] : all[(n + (e.key === 'ArrowRight' ? 1 : -1) + all.length) % all.length];
  next.focus(); location.hash = next.getAttribute('href');
});

// a card per helper at work on one of the space's tickets: who, what it does, its steps, then Watch and what it needs
function spHelperCard(r) {
  const t = r.ticket, shown = window.DashHelpers.helperShown(r), you = ['you', 'waiting'].includes(r.state) || spArr(t.questions).some(q => q && q.answer == null);
  const tone = you ? 'warning' : shown.state === 'working' || shown.state === 'starting' ? 'working' : shown.state === 'stuck' ? 'danger' : 'text-faint';
  const model = spModelWord(state.runs?.[t.id]?.model) || spModelWord(t.model);
  const step = r.step ? spBar(Math.max(0, r.step.n - 1), r.step.of, 'Step ' + r.step.n + ' of ' + r.step.of) : null;
  const watch = h('button', {type:'button', className:'btn outline sm', 'data-sp-act':'watch', 'data-ticket':t.id, 'data-key':'helper-watch-' + t.id}, iconEl('terminal'), 'Watch');
  return h('article', {className:'helper-card', 'data-state':you ? 'waiting' : shown.state, 'data-key':'helper-card-' + t.id},
    h('div', {className:'helper-card-h'}, h('span', {className:'avatar helper', 'aria-hidden':'true'}, iconEl('spark')),
      h('span', {className:'helper-card-id'}, h('strong', {}, 'Helper'), h('span', {className:'meta'}, spDot(tone), [you ? 'Needs you' : shown.word || r.word || 'Working', model].filter(Boolean).join(' · ')))),
    h('p', {className:'helper-card-doing'}, window.DashHelpers.keyTag(t, h), ' ', clean(t.title)),
    h('div', {className:'helper-card-steps'}, step),
    h('div', {className:'helper-card-f'}, watch, h('span', {className:'grow'}),
      you ? h('a', {className:'btn outline sm', href:href(t.id), 'data-key':'helper-answer-' + t.id}, 'Answer') : null));
}
// the space's rows as the page shows them: top tickets and to-dos with stage, done, files and note
function spRows(d) {
  const byId = new Map(spArr(d.tickets).map(t => [t.id, t]));
  return spArr(d.rows).map(x => {
    if (x.kind === 'todo') return {kind:'todo', id:x.id, title:clean(x.text), stage:x.stage, done:!!x.done, files:spArr(x.files).length, note:x.note || '', doneAt:x.done_at || ''};
    const t = byId.get(x.id) || {}, live = ticketOf(x.id), subs = spArr(x.sub), subDone = subs.filter(s => spTicketDone(s)).length;
    const status = live?.status || x.status;
    return {kind:subs.length ? 'epic' : 'ticket', id:x.id, key:x.key, title:clean(live?.title || x.title), stage:x.stage, status, done:['done', 'dropped'].includes(status),
      steps:x.steps, subs:{done:subDone, total:subs.length}, questions:x.questions_open, inLine:Number(x.in_line) || 0, after:x.after && typeof x.after === 'object' ? x.after : null, files:Number(t.files) || 0, note:t.note || '', doneAt:t.done_at || ''};
  });
}
const SP_STATUS = {review:'In Review', waiting:'Waiting', active:'Working', ready:'Ready', open:'Backlog', blocked:'Blocked', done:'Done', dropped:"Won't do"};
function spRowSub(x, asks) {
  const parts = [];
  const kind = x.kind === 'todo' ? ['check', 'To-do'] : x.kind === 'epic' ? ['cards', 'Epic'] : ['ticket', 'Ticket'];
  parts.push(h('span', {className:'task-kind', 'data-kind':x.kind}, iconEl(kind[0]), kind[1], x.key ? h('span', {className:'key'}, ' ' + x.key) : null));
  if (x.kind === 'epic') parts.push(spBar(x.subs.done, x.subs.total, x.subs.done + ' of ' + x.subs.total + ' tickets done'));
  else if (x.kind === 'ticket' && x.steps?.total) parts.push(x.steps.done + ' of ' + x.steps.total + ' steps');
  // ORCH-4412: a ticket whose question waits says "Asks you" (quiet amber), a link to this Space's Review
  if (asks) parts.push(h('a', {className:'plan-ask', href:'#space/' + asks + '/review', 'data-key':'row-asks-' + x.id}, 'Asks you'));
  else if (x.kind !== 'todo' && x.status && !['active', 'ready', 'open'].includes(x.status)) parts.push(SP_STATUS[x.status] || x.status);
  if (x.files) parts.push(h('span', {className:'clip-count', title:x.files + (x.files === 1 ? ' file' : ' files')}, iconEl('clip'), String(x.files)));
  if (x.note.trim()) parts.push('Note');
  return h('p', {className:'meta plan-row-sub'}, parts.flatMap((p, i) => i ? [h('span', {className:'dot-sep', 'aria-hidden':'true'}, '·'), p] : [p]));
}
// the helper working on a row, if one does
function spHelperOn(x) {
  if (x.kind === 'todo') return null;
  const r = window.DashHelpers.helperRows([ticketOf(x.id)].filter(Boolean), state.runs, state.counts)[0];
  return r && !r.finished && ['working', 'starting', 'waiting', 'you', 'idle', 'stuck'].includes(r.state) ? r : null;
}
// ORCH-4502, Run now: an open row nobody works on, that is not waiting to start, can go into the Run now box
const spAddable = (x, finished) => !finished && !x.done && x.kind !== 'epic' && !x.inLine && !x.after
  && (x.kind === 'todo' || (!['review', 'waiting', 'done', 'dropped', 'active'].includes(x.status) && !spHelperOn(x)));
function spWho(x, sid, finished) {
  const r = spHelperOn(x);
  if (r) return h('span', {className:'who-chip'}, h('span', {className:'avatar helper sm', 'aria-hidden':'true'}, iconEl('spark')), h('span', {}, r.state === 'you' ? 'Needs you' : 'Helper'));
  const out = (word, say) => [h('span', {className:'who-chip run-now-waits', title:word, 'data-key':'row-waits-' + x.id}, h('span', {}, word)),
    h('button', {type:'button', className:'btn ghost icon xs', 'data-sp-act':'unrun', 'data-space':sid, 'data-item':x.id, 'aria-label':say + ': ' + x.title, title:say, 'data-key':'row-unrun-' + x.id}, iconEl('x'))];
  if (x.after) return out('Waits for ' + clean(x.after.title || x.after.key || 'another one'), 'Do not start it');
  if (x.inLine) return out('Waits for a free helper' + (spRunWaitingMany(sid) ? ' (' + x.inLine + ')' : ''), 'Do not start it');
  if (spRunGet(sid).items.some(i => i.item === x.id)) return h('span', {className:'who-chip run-now-in', 'data-key':'row-in-run-now-' + x.id}, iconEl('play'), h('span', {}, 'In Run now'));
  if (spAddable(x, finished)) return h('button', {type:'button', className:'btn ghost sm run-now-add', 'data-sp-act':'run-add', 'data-space':sid, 'data-item':x.id, 'aria-label':'Add to Run now: ' + x.title, 'data-key':'row-run-add-' + x.id}, iconEl('plus'), 'Run now');
  return h('span', {className:'who-chip none'}, 'Nobody yet');
}
function spStageChip(sid, x) {
  return h('details', {className:'menu stage-chip', 'data-key':'stage-' + x.id},
    h('summary', {className:'stage-chip-btn', 'aria-label':'Stage: ' + spStageWord(x.stage) + '. Move it'}, h('span', {className:'chip'}, spChipWord(x.stage), iconEl('chevron-down'))),
    h('div', {className:'menu-pop menu-right', role:'menu'}, h('p', {className:'eyebrow'}, 'Move to'),
      SP_STAGES.map(([k, w]) => h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-sp-act':'stage', 'data-space':sid, 'data-item':x.id, 'data-stage':k, 'aria-current':k === x.stage ? 'true' : null, 'data-key':'stage-' + x.id + '-' + k},
        w, k === x.stage ? [h('span', {className:'grow'}), iconEl('check')] : null))));
}
function spRowMenu(sid, x) {
  const items = [];
  if (x.key) items.push(h('a', {className:'menu-item', role:'menuitem', href:href(x.id)}, 'Open ' + x.key));
  if (x.kind === 'todo') items.push(h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-sp-act':'delete', 'data-space':sid, 'data-item':x.id, 'data-key':'row-delete-' + x.id}, 'Delete the to-do'));
  else items.push(h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-sp-act':'take-out', 'data-space':sid, 'data-item':x.id, 'data-key':'row-out-' + x.id}, 'Take it out of the space'));
  return h('details', {className:'menu plan-row-menu', 'data-key':'row-menu-' + x.id}, h('summary', {className:'btn ghost sm icon', 'aria-label':'More for ' + x.title}, iconEl('more')),
    h('div', {className:'menu-pop menu-right', role:'menu'}, items));
}
function spRow(sid, x, finished, asks = new Set()) {
  const open = spUi.panel === sid + ':' + x.id;
  const slot = x.kind === 'todo' ? h('label', {className:'plan-row-tick'}, h('input', {type:'checkbox', checked:x.done ? '' : null, disabled:finished || null, 'data-sp-tick':x.id, 'data-space':sid, 'data-key':'tick-' + x.id, 'aria-label':(x.done ? 'Not done after all: ' : 'Mark done: ') + x.title}))
    : h('span', {className:'plan-row-glyph', 'data-kind':x.done ? 'done' : x.kind, title:x.done ? 'Done' : 'Finished on its own ticket'}, iconEl(x.done ? 'check' : x.kind === 'epic' ? 'cards' : 'ticket'));
  const title = h('button', {type:'button', className:'plan-row-t', 'data-sp-act':'panel', 'data-space':sid, 'data-item':x.id, 'aria-expanded':String(open), 'data-key':'row-t-' + x.id}, x.title);
  const drag = !x.done && !finished;
  const inBox = !x.done && spRunGet(sid).items.some(i => i.item === x.id);
  return h('li', {className:'plan-row' + (x.done ? ' is-done' : '') + (open ? ' is-open' : '') + (inBox ? ' in-run-now' : ''), 'data-key':'row-' + x.id, 'data-sp-row':x.id, 'data-stage':x.stage, draggable:drag ? 'true' : null},
    h('span', {className:'plan-row-grip', title:drag ? 'Drag to another place or stage' : null, 'aria-hidden':'true'}, drag ? iconEl('grip') : null), slot,
    h('div', {className:'plan-row-main'}, title, spRowSub(x, !x.done && asks.has(x.id) ? sid : '')),
    x.done ? h('span', {className:'plan-row-cells'}, h('span', {className:'meta'}, x.doneAt ? 'Done ' + age(x.doneAt) : 'Done')) : h('span', {className:'plan-row-cells'}, h('span', {className:'plan-row-who'}, spWho(x, sid, finished)), finished ? null : spStageChip(sid, x)),
    finished ? h('span') : spRowMenu(sid, x),
    open ? spPanel(sid, x) : null);
}
// a row opened in place: its note and its files (paste a screenshot, drop files or pick them)
function spPanel(sid, x) {
  const d = spUi.data.get(sid), files = spArr(d?.files).filter(f => x.kind === 'todo' ? f.todo === x.id : f.ticket === x.id);
  const busy = spUi.busy.has('files:' + x.id);
  const tile = f => h('span', {className:'task-file', 'data-key':'tile-' + x.id + '-' + f.name},
    h('a', {className:'task-file-pic', href:spFileUrl(sid, f), target:'_blank', rel:'noopener', 'aria-label':'Open ' + f.name},
      spPictureName(f.name) && f.here ? h('img', {src:spFileUrl(sid, f), alt:'', loading:'lazy'}) : iconEl('file')),
    h('span', {className:'task-file-n', title:f.name}, f.name),
    x.kind === 'todo' ? h('button', {type:'button', className:'task-file-x', 'data-sp-act':'unfile', 'data-space':sid, 'data-item':x.id, 'data-name':f.name, 'aria-label':'Remove ' + f.name}, iconEl('x')) : null);
  return h('div', {className:'task-panel', 'data-key':'panel-' + x.id, 'data-sp-panel':x.id},
    h('label', {className:'task-panel-l', for:'sp-note-' + x.id}, 'Notes'),
    h('textarea', {className:'input task-panel-note', id:'sp-note-' + x.id, rows:'2', maxlength:'2000', placeholder:'What whoever does this should know', 'data-sp-note':x.id, 'data-space':sid, 'data-kind':x.kind, 'data-key':'note-' + x.id}, x.note),
    h('span', {className:'task-panel-l'}, 'Files and screenshots ', spCount(files.length)),
    h('div', {className:'drop-zone', 'data-sp-drop':x.id, 'data-space':sid, 'data-kind':x.kind, 'aria-busy':busy ? 'true' : null, 'data-key':'drop-' + x.id},
      files.length ? h('div', {className:'task-files'}, files.map(tile)) : null,
      h('p', {className:'meta drop-zone-say'}, iconEl('clip'), h('span', {}, busy ? 'Adding…' : 'Paste a screenshot (Ctrl or Cmd + V), drop files here, or'),
        h('button', {type:'button', className:'btn outline sm', 'data-sp-act':'pick', 'data-space':sid, 'data-item':x.id, 'data-kind':x.kind}, 'Pick files'))),
    h('div', {className:'row task-panel-f'}, x.key ? h('a', {className:'btn outline sm', href:href(x.id)}, 'Open ' + x.key) : null, h('span', {className:'grow'}),
      h('button', {type:'button', className:'btn ghost sm', 'data-sp-act':'panel', 'data-space':sid, 'data-item':x.id}, 'Close')));
}
// ---- Run now (ORCH-4502, owner picked draft D): rows are added to a box in the browser, one Start sends them all
const SP_RUN_MODELS = [['', 'Let orch pick'], ['haiku', 'Haiku'], ['sonnet', 'Sonnet'], ['opus', 'Opus']];
const SP_RUN_PLACES = 3;  // a space's helpers at once, when the page does not know better (spaces.max_helpers)
const spRunKey = sid => 'orch.space.runnow.' + sid;
function spRunGet(sid) {
  if (!spUi.run.has(sid)) {
    let v = null;
    try { v = JSON.parse(localStorage.getItem(spRunKey(sid)) || 'null'); } catch (_) { v = null; }
    const items = spArr(v?.items).filter(i => i && typeof i.item === 'string' && /^(t_[a-z0-9]{6,16}|d[1-9][0-9]{0,5})$/.test(i.item)).slice(0, 20)
      .map(i => ({item:i.item, after:typeof i.after === 'string' ? i.after : null}));
    spUi.run.set(sid, {items, model:SP_RUN_MODELS.some(m => m[0] && m[0] === v?.model) ? v.model : ''});
  }
  return spUi.run.get(sid);
}
function spRunSave(sid) {
  const st = spRunGet(sid);
  try { if (st.items.length) localStorage.setItem(spRunKey(sid), JSON.stringify(st)); else localStorage.removeItem(spRunKey(sid)); } catch (_) { /* a private window: the box still works until the page closes */ }
}
// what is no longer addable (done, taken by a helper, gone) leaves the box
function spRunPrune(sid, rows, finished) {
  const st = spRunGet(sid), by = new Map(rows.map(x => [x.id, x]));
  rows.forEach(x => spUi.runTitles.set(x.id, x.title));
  const keep = st.items.filter(i => by.has(i.item) && spAddable(by.get(i.item), finished));
  const names = new Set(keep.map(i => i.item));
  const next = keep.map(i => ({item:i.item, after:i.after && names.has(i.after) && i.after !== i.item ? i.after : null}));
  if (next.length !== st.items.length || next.some((i, k) => i.after !== st.items[k].after)) {
    spRunLostAfter(st.items, next);
    st.items = next; spRunSave(sid);
  }
  return st;
}
// a row whose "run after" target left the box would start right away: say so once, never silently
function spRunLostAfter(was, next) {
  const kept = new Map(next.map(i => [i.item, i]));
  for (const i of was) {
    const n = kept.get(i.item);
    if (i.after && n && !n.after) window.orch.toast(clean(spUi.runTitles.get(i.item) || 'A task') + ' no longer waits for ' + clean(spUi.runTitles.get(i.after) || 'another one') + '. It starts right away.');
  }
}
// the space's rows carry in_line (a place from 1) as the server's view gives them; several waiting shows the place
const spRunWaitingMany = sid => spArr(spUi.data.get(sid)?.rows).filter(x => x && x.in_line).length > 1;
const SP_RUN_MAX = 20;
function spRunAdd(st, ids) {
  let full = false;
  for (const id of ids) {
    if (st.items.some(i => i.item === id)) continue;
    if (st.items.length >= SP_RUN_MAX) { full = true; break; }
    st.items.push({item:id, after:null});
  }
  if (full) window.orch.toast('Run now holds ' + SP_RUN_MAX + ' at most');
}
// what each row of the box does at Start: after another one, right away while a place is free, or waits for a free helper
function spRunPlan(sid, st) {
  const d = spUi.data.get(sid), ids = new Set(spArr(d?.tickets).map(t => t.id));
  const pl = d?.places;  // the space's own limit and the places taken, from the server (lead counted once)
  let free = Math.max(0, pl ? pl.max - pl.held : SP_RUN_PLACES - spHelpers(ids).length);
  const names = new Set(st.items.map(i => i.item));
  return st.items.map(i => i.after && names.has(i.after) ? {...i, say:'after'} : free > 0 ? (free--, {...i, say:'now'}) : {...i, say:'free'});
}
function spRunCounts(plan) {
  const now = plan.filter(i => i.say === 'now').length;
  return {now, later:plan.length - now};
}
const spRunStartWord = c => c.later ? (c.now ? 'Start ' + c.now + ' now, ' + c.later + ' later' : 'Start ' + c.later + ' later') : 'Start ' + c.now;
// the items that would run after this one (it cannot be told to run after any of them)
function spRunBelow(st, item) {
  const out = new Set(), walk = id => st.items.filter(i => i.after === id).forEach(i => { if (!out.has(i.item)) { out.add(i.item); walk(i.item); } });
  walk(item);
  return out;
}
function spRunBox(sid, rows, finished) {
  if (finished) return {box:null, bar:null};
  const st = spRunPrune(sid, rows, finished), by = new Map(rows.map(x => [x.id, x]));
  const plan = spRunPlan(sid, st), counts = spRunCounts(plan);
  const waits = rows.filter(x => !x.done && (x.after || x.inLine)).sort((a, b) => (a.inLine || 999) - (b.inLine || 999));
  if (!plan.length && !waits.length) return {box:null, bar:null};
  const title = id => clean(by.get(id)?.title || '');
  const says = {now:['starts right away', 'now'], free:['waits for a free helper', 'free']};
  const row = i => {
    const x = by.get(i.item), say = i.say === 'after' ? ['starts after ' + title(i.after), 'after'] : says[i.say];
    const can = st.items.filter(o => o.item !== i.item && !spRunBelow(st, i.item).has(o.item));
    const when = h('details', {className:'menu run-now-when', 'data-key':'run-now-when-' + i.item},
      h('summary', {className:'btn ghost sm', 'aria-label':'When it starts: ' + x.title}, 'Run after…', iconEl('chevron-down')),
      h('div', {className:'menu-pop menu-right', role:'menu'}, h('p', {className:'eyebrow'}, 'Start it after'),
        can.map(o => h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-sp-act':'run-after', 'data-space':sid, 'data-item':i.item, 'data-after':o.item, 'aria-current':i.after === o.item ? 'true' : null, 'data-key':'run-after-' + i.item + '-' + o.item},
          title(o.item), i.after === o.item ? [h('span', {className:'grow'}), iconEl('check')] : null)),
        h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-sp-act':'run-after', 'data-space':sid, 'data-item':i.item, 'data-after':'', 'aria-current':i.after ? null : 'true', 'data-key':'run-after-' + i.item + '-none'},
          'At the same time', i.after ? null : [h('span', {className:'grow'}), iconEl('check')])));
    return h('li', {className:'run-now-row', 'data-say':say[1], 'data-key':'run-now-row-' + i.item},
      h('div', {className:'run-now-main'}, h('span', {className:'run-now-t'}, x.title),
        h('p', {className:'meta run-now-sub'}, h('span', {className:'task-kind', 'data-kind':x.kind}, iconEl(x.kind === 'todo' ? 'check' : 'ticket'), x.kind === 'todo' ? 'To-do' : 'Ticket'),
          h('span', {className:'dot-sep', 'aria-hidden':'true'}, '·'), h('span', {className:'run-now-say', 'data-say':say[1]}, say[0]))),
      h('span', {className:'run-now-cells'}, can.length || i.after ? when : null,
        h('button', {type:'button', className:'btn ghost icon xs', 'data-sp-act':'run-out', 'data-space':sid, 'data-item':i.item, 'aria-label':'Take it out of Run now', title:'Take it out of Run now', 'data-key':'run-out-' + i.item}, iconEl('x'))));
  };
  const waitRow = x => h('li', {className:'run-now-row', 'data-say':'waits', 'data-key':'run-now-wait-' + x.id},
    h('div', {className:'run-now-main'}, h('span', {className:'run-now-t'}, x.title),
      h('p', {className:'meta run-now-sub'}, h('span', {className:'task-kind', 'data-kind':x.kind}, iconEl('ticket'), 'Ticket', x.key ? h('span', {className:'key'}, ' ' + x.key) : null),
        h('span', {className:'dot-sep', 'aria-hidden':'true'}, '·'), h('span', {className:'run-now-say', 'data-say':'waits'}, x.after ? 'waits for ' + clean(x.after.title || x.after.key || 'another one') : 'waits for a free helper' + (spRunWaitingMany(sid) ? ' (' + x.inLine + ')' : '')))),
    h('span', {className:'run-now-cells'},
      h('button', {type:'button', className:'btn ghost icon xs', 'data-sp-act':'unrun', 'data-space':sid, 'data-item':x.id, 'aria-label':'Do not start it: ' + x.title, title:'Do not start it', 'data-key':'run-now-unrun-' + x.id}, iconEl('x'))));
  const busy = spUi.runBusy;
  const model = SP_RUN_MODELS.find(m => m[0] === st.model) || SP_RUN_MODELS[0];
  const go = bar => h('button', {type:'button', className:'btn primary sm run-now-go', 'data-sp-act':'run-start', 'data-space':sid, 'aria-busy':busy ? 'true' : null, disabled:busy ? '' : null, 'data-key':bar ? 'run-now-go-bar' : 'run-now-go'},
    busy ? h('span', {className:'spinner', 'aria-hidden':'true'}) : iconEl('play'), spRunStartWord(counts));
  const nWord = plan.length ? plan.length + (plan.length === 1 ? ' task' : ' tasks') : waits.length + ' waiting';
  const box = h('section', {className:'run-now', 'aria-label':'Run now', 'data-key':'run-now'},
    h('header', {className:'run-now-h'}, h('h3', {}, iconEl('play'), 'Run now'), h('span', {className:'meta', 'data-key':'run-now-count'}, nWord), h('span', {className:'grow'}),
      plan.length ? h('span', {className:'run-now-acts'},
        h('details', {className:'menu run-now-model', 'data-key':'run-now-model'},
          h('summary', {className:'btn ghost sm', 'aria-label':'Which model the helpers use'}, 'Model: ' + model[1], iconEl('chevron-down')),
          h('div', {className:'menu-pop menu-right', role:'menu'}, h('p', {className:'eyebrow'}, 'Which model the helpers use'),
            SP_RUN_MODELS.map(([k, w]) => h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-sp-act':'run-model', 'data-space':sid, 'data-model':k, 'aria-current':k === st.model ? 'true' : null, 'data-key':'run-model-' + (k || 'auto')},
              w, k === st.model ? [h('span', {className:'grow'}), iconEl('check')] : null)))),
        h('button', {type:'button', className:'btn ghost sm', 'data-sp-act':'run-clear', 'data-space':sid, 'data-key':'run-now-clear'}, 'Clear'),
        go(false)) : null),
    plan.length ? h('ul', {className:'plan-list run-now-list', 'data-key':'run-now-list'}, plan.map(row)) : null,
    waits.length ? [h('p', {className:'run-now-wait-h'}, 'Waiting'), h('ul', {className:'plan-list run-now-list', 'data-key':'run-now-waiting'}, waits.map(waitRow))] : null,
    plan.length && counts.later && !plan.some(i => i.say === 'after') ? h('p', {className:'meta run-now-note'}, 'Only ' + Math.max(0, counts.now) + ' can start at once: this space runs ' + (spUi.data.get(sid)?.places?.max || SP_RUN_PLACES) + ' helpers at the same time. The others start when one is free.') : null);
  const bar = plan.length ? h('div', {className:'bulk-bar run-now-bar', role:'region', 'aria-label':'Start Run now', 'data-key':'run-now-bar'},
    h('span', {className:'bulk-count', role:'status'}, plan.length + ' in Run now'), go(true)) : null;
  return {box, bar};
}
async function spRunStart(sid) {
  const st = spRunGet(sid);
  if (!st.items.length || spUi.runBusy) return;
  spUi.runBusy = true; render();
  const sent = new Set(st.items.map(i => i.item));
  const items = st.items.map(i => ({item:i.item, ...(i.after ? {after:i.after} : {})}));
  let r;
  try { r = await act('space.run', {space:sid, items, ...(st.model ? {model:st.model} : {})}); }
  catch (_) { r = {ok:false}; }
  finally { spUi.runBusy = false; }
  if (!r.ok) {
    spaceLoad(sid, true);  // read the space again: what is gone or already started leaves the box
    window.orch.toast(r.text || 'That did not work. Try again.', 'error');
    render(); return;
  }
  const out = spArr(r.state?.run_now?.items);
  const started = out.filter(x => x.state === 'started').length, waits = out.length ? out.length - started : 0;
  // what was added while the request ran stays in the box (its "run after" on a sent one is cleared)
  st.items = st.items.filter(i => !sent.has(i.item)).map(i => ({item:i.item, after:i.after && !sent.has(i.after) ? i.after : null}));
  spRunSave(sid);
  spaceLoad(sid, true); spUi.list = null;
  const said = out.length ? (started ? started + (started === 1 ? ' helper started' : ' helpers started') : 'No helper is free yet') + (waits ? (started ? ', ' : '. ') + waits + (waits === 1 ? ' waits' : ' wait') : '') : 'Started';
  window.orch.toast(said, 'ok');
  render();
}
// ORCH-4412: the Needs you list left this tab for the Review tab (no double list); the head's line links there
function spWorkTab(d, rows, finished) {
  const sid = d.id, open = rows.filter(x => !x.done), done = rows.filter(x => x.done).sort((a, b) => String(b.doneAt).localeCompare(String(a.doneAt)));
  const asks = spAsks(sid);
  const files = spUi.addFiles;
  const {box: runBox, bar: runBar} = spRunBox(sid, rows, finished);
  const add = finished ? null : h('form', {className:'plan-add', 'data-sp-add':sid, 'data-key':'space-add'},
    h('label', {className:'sr-only', for:'sp-add-in'}, 'Add a task'),
    h('input', {className:'input', id:'sp-add-in', 'data-sp-add-in':sid, placeholder:'Add a task and press Enter. A pasted screenshot goes with it.', autocomplete:'off', maxlength:'300', 'data-key':'space-add-in'}),
    h('label', {className:'sr-only', for:'sp-add-to'}, 'Where it lands'),
    h('select', {className:'select plan-add-to', id:'sp-add-to', 'data-sp-add-to':sid, 'data-key':'space-add-to'}, SP_STAGES.map(([k, w]) => h('option', {value:k, selected:k === spUi.addStage ? '' : null}, w))),
    h('button', {type:'submit', className:'btn outline', 'data-key':'space-add-go'}, iconEl('plus'), 'Add'),
    files.length ? h('div', {className:'plan-add-files', 'data-key':'space-add-files'}, h('div', {className:'task-files'}, files.map((f, i) => h('span', {className:'task-file', 'data-key':'add-tile-' + i},
      h('span', {className:'task-file-pic'}, f.url ? h('img', {src:f.url, alt:''}) : iconEl('file')), h('span', {className:'task-file-n', title:f.name}, f.name),
      h('button', {type:'button', className:'task-file-x', 'data-sp-act':'add-unfile', 'data-i':String(i), 'aria-label':'Remove ' + f.name}, iconEl('x'))))),
      h('p', {className:'meta'}, iconEl('clip'), 'Goes with the new task. Type what it is about and press Enter.')) : null, spAddWaits(sid));
  const stages = SP_STAGES.map(([k, w]) => {
    const mine = open.filter(x => x.stage === k);
    return h('section', {className:'plan-stage', 'data-sp-stage':k, 'data-space':sid, 'aria-label':w, 'data-key':'stage-group-' + k},
      h('h3', {className:'plan-stage-h'}, w, spCount(mine.length),
        k === 'now' && !finished && mine.some(x => spAddable(x, finished) && !spRunGet(sid).items.some(i => i.item === x.id)) ? [h('span', {className:'grow'}),
          h('button', {type:'button', className:'btn ghost sm', 'data-sp-act':'run-all', 'data-space':sid, 'data-key':'run-add-all-now'}, iconEl('plus'), 'Add all in Now')] : null),
      mine.length ? h('ul', {className:'plan-list'}, mine.map(x => spRow(sid, x, finished, asks))) : h('p', {className:'meta plan-stage-none'}, 'Nothing under ' + w + '.'));
  });
  const shown = done.slice(0, 20);
  const doneBox = h('details', {className:'plan-done', open:spUi.doneOpen ? '' : null, 'data-sp-done':'1', 'data-key':'space-done'},
    h('summary', {}, iconEl('check'), h('span', {}, 'Done'), spCount(done.length), h('span', {className:'grow'}), iconEl('chevron-down')),
    shown.length ? [h('ul', {className:'plan-list'}, shown.map(x => spRow(sid, x, finished))),
      done.length > shown.length ? h('p', {className:'meta plan-done-more'}, 'The newest ' + shown.length + ' of ' + done.length + '. ', h('a', {href:'#tickets?spaces=1'}, 'All on Tickets')) : null]
      : h('p', {className:'meta plan-done-more'}, 'Nothing done yet.'));
  return h('div', {className:'stack' + (runBar ? ' space-work-run' : ''), role:'tabpanel', 'data-key':'space-work'},
    h('section', {className:'plan-group', 'aria-label':'Plan', 'data-key':'space-plan'},
      h('header', {className:'plan-group-h'}, h('h2', {}, 'Plan'), h('span', {className:'meta'}, done.length + ' of ' + rows.length + ' done')),
      add, runBox,
      h('div', {className:'plan-cols', 'aria-hidden':'true'}, h('span', {}, 'Task'), h('span', {className:'plan-cols-ws'}, h('span', {}, 'Who'), h('span', {}, 'Stage')), h('span')),
      rows.length ? stages : h('div', {className:'empty', 'data-key':'space-empty'}, h('strong', {}, 'Nothing planned yet'), h('p', {}, 'Write the first task above, or make a new ticket in this space.')),
      doneBox),
    runBar);
}
// ---- Files and Links (ORCH-4511, owner picked draft C on ORCH-4511): one list per tab, newest first under day
// headings (Today, Yesterday, This week, Earlier); a click on a column head orders by it (again: the other way) and
// the list is then plain, with "Sorted by … · Back to newest first" above it. A phone has a Sort menu beside the
// search. The order of each tab is kept in this browser. Links: every link of the space's tickets (data.space_links),
// one row per address, with where it came from and its other tickets. Kit: .space-list (widgets.css, gallery "Spaces").
const SP_COLS = {
  files:[['name', 'Name'], ['ticket', 'Ticket'], ['size', 'Size', 'desc'], ['added', 'Added', 'desc']],
  links:[['name', 'Title or address'], ['ticket', 'Ticket'], ['added', 'Added', 'desc']]};
const SP_SORTS = {
  files:[['added:desc', 'Newest first'], ['added:asc', 'Oldest first'], ['name:asc', 'Name A to Z'], ['name:desc', 'Name Z to A'], ['ticket:asc', 'Ticket'], ['size:desc', 'Biggest first']],
  links:[['added:desc', 'Newest first'], ['added:asc', 'Oldest first'], ['name:asc', 'Title A to Z'], ['name:desc', 'Title Z to A'], ['ticket:asc', 'Ticket']]};
const SP_SAID = {name:['A to Z', 'Z to A'], ticket:['', 'last first'], size:['smallest first', 'biggest first'], added:['oldest first', 'newest first']};
const SP_LINK = {pr:['pull', 'Pull request'], document:['text', 'Document'], published:['share', 'Published'], page:['globe', 'Page']};
const SP_NEWEST = {key:'added', dir:'desc'};
function spSortOf(tab) {
  if (!spUi.sort) {
    try { spUi.sort = JSON.parse(localStorage.getItem('orch-space-sort') || '{}'); } catch (_) { spUi.sort = null; }
    if (!spUi.sort || typeof spUi.sort !== 'object' || Array.isArray(spUi.sort)) spUi.sort = {};
  }
  const s = spUi.sort[tab];
  return s && SP_COLS[tab].some(c => c[0] === s.key) && ['asc', 'desc'].includes(s.dir) ? s : SP_NEWEST;
}
function spSetSort(tab, key, dir) {
  const col = SP_COLS[tab].find(c => c[0] === key), was = spSortOf(tab);
  if (!col) return;
  spUi.sort[tab] = {key, dir:dir || (was.key === key ? (was.dir === 'asc' ? 'desc' : 'asc') : col[2] || 'asc')};
  try { localStorage.setItem('orch-space-sort', JSON.stringify(spUi.sort)); } catch (_) { /* a private window: the order starts over */ }
  render();
}
const spNewest = tab => { const s = spSortOf(tab); return s.key === 'added' && s.dir === 'desc'; };
// the ticket or to-do a file or link belongs to: {key, title, todo}
function spOwner(d, id) {
  const t = spArr(d.tickets).find(x => x.id === id);
  if (t) return {id, key:t.key || '', title:clean(ticketOf(id)?.title || t.title || 'Ticket'), todo:false};
  const x = spArr(d.rows).find(r => r.id === id);
  return {id, key:'', title:clean(x?.text || 'A to-do'), todo:true};
}
const spSite = url => { try { return new URL(url).hostname.replace(/^www\./, ''); } catch (_) { return ''; } };
// the list's items, the same shape on both tabs: name, when (ms), ticket, and for a link its address and source
function spItems(d, tab) {
  if (tab === 'files') return spArr(d.files).map(f => ({file:f, name:String(f.name || ''), at:Date.parse(f.mtime) || 0, size:Number(f.size) || 0,
    owner:spOwner(d, f.todo || f.ticket), also:[]}));
  return spArr(d.links).map(l => ({link:l, url:l.url, kind:SP_LINK[l.kind] ? l.kind : 'page', addr:String(l.url).replace(/^https?:\/\/(www\.)?/i, '').replace(/\/$/, ''),
    name:clean(l.title) || SP_LINK[SP_LINK[l.kind] ? l.kind : 'page'][1] + ' on ' + spSite(l.url), at:Date.parse(l.at) || 0, size:0,
    owner:spOwner(d, l.ticket), also:spArr(l.also).map(id => spOwner(d, id))}));
}
// search: every word must be in the name, the address or a ticket's key or title
function spMatches(x, q) {
  const words = String(q || '').toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = [x.name, x.url || '', ...[x.owner, ...x.also].flatMap(o => [o.key, o.title])].join('\n').toLowerCase();
  return words.every(w => hay.includes(w));
}
function spSorted(list, sort) {
  const factor = sort.dir === 'asc' ? 1 : -1;
  const val = {name:x => x.name.toLowerCase(), ticket:x => (x.owner.todo ? '~' : '') + (x.owner.key ? x.owner.key.replace(/\d+/, n => n.padStart(8, '0')) : x.owner.title.toLowerCase()),
    size:x => x.size, added:x => x.at}[sort.key];
  return list.slice().sort((a, b) => {
    const x = val(a), y = val(b), c = typeof x === 'string' ? x.localeCompare(y) : x - y;
    return c ? c * factor : b.at - a.at;
  });
}
// midnight `back` days before the day of `ms`, by the calendar (a day with a clock change is 23 or 25 hours)
const spDayStart = (ms, back = 0) => { const t = new Date(ms); t.setHours(0, 0, 0, 0); t.setDate(t.getDate() - back); return t.getTime(); };
function spBucket(ms, now = Date.now()) {
  return ms >= spDayStart(now) ? 'Today' : ms >= spDayStart(now, 1) ? 'Yesterday' : ms >= spDayStart(now, (new Date(now).getDay() + 6) % 7) ? 'This week' : 'Earlier';
}
// the time in a day group, in the kit's one format: 15:22 today and yesterday (the heading says the day), then "Tue"
// within a week and "15 Dec 2026" before
function spWhen(ms, now = Date.now()) {
  if (!ms) return '';
  const UI = window.UI || {}, at = new Date(ms);
  if (ms >= spDayStart(now, 1)) return UI.clock ? UI.clock(at) : '';
  return UI.stamp ? UI.stamp(at, {time:false, now:new Date(now)}) : '';
}
const spSize = b => b >= 1048576 ? (b / 1048576).toFixed(1) + ' MB' : b >= 1024 ? Math.round(b / 1024) + ' KB' : b + ' bytes';
const spOwnerEl = o => o.todo
  ? h('span', {className:'space-list-ticket truncate', title:o.title}, h('span', {className:'task-kind', 'data-kind':'todo'}, iconEl('check'), 'To-do'), ' ', o.title)
  : h('span', {className:'space-list-ticket truncate', title:(o.key + ' ' + o.title).trim()}, h('span', {className:'key'}, o.key), ' ', h('a', {href:href(o.id)}, o.title));
function spFromWords(l) {
  const by = l.by === 'helper' ? 'Helper' : clean(l.by || '');
  const where = l.from === 'step' ? 'Evidence of the step “' + clean(l.step) + '”' : l.from === 'note' ? 'In the note' : l.from === 'todo' ? 'In the to-do note' : 'Link on the ticket';
  return by ? where + ' · ' + by : where;
}
function spTicketCell(x) {
  if (!x.link) return h('div', {className:'space-list-places'}, spOwnerEl(x.owner));
  const words = spFromWords(x.link);
  return h('div', {className:'space-list-places'}, spOwnerEl(x.owner),
    h('span', {className:'meta space-list-from'}, h('span', {className:'truncate', title:words}, words),
      x.also.length ? h('span', {className:'space-list-also'}, '· also on ', x.also.map((o, i) => [i ? ', ' : '', o.todo ? o.title : h('a', {href:href(o.id), title:o.title}, o.key || o.title)])) : null));
}
// a file name cut in the middle: its ending (.pdf) always shows
function spFileName(sid, f) {
  const n = String(f.name), dot = n.lastIndexOf('.'), cut = dot > 0 ? Math.max(0, dot - 3) : n.length;
  return h('a', {className:'space-file-name space-list-fname', href:spFileUrl(sid, f), target:'_blank', rel:'noopener', title:n},
    h('span', {className:'space-list-fname-a'}, n.slice(0, cut)), h('span', {className:'space-list-fname-b'}, n.slice(cut)));
}
// Copy link: the clipboard of a page on a plain http address (the private network) has no writeText: a hidden field then
async function spCopy(url) {
  let ok = false;
  try { if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(url); ok = true; } } catch (_) { ok = false; }
  if (!ok) {
    const box = h('textarea', {className:'sr-only', readonly:'', 'aria-hidden':'true'}, url);
    document.body.append(box); box.select();
    try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
    box.remove();
  }
  window.orch.toast(ok ? 'Link copied' : 'The link could not be copied.', ok ? 'ok' : 'error');
}
const spStatusBadge = s => !s ? null : h('span', {className:'badge' + (s === 'merged' ? ' done' : ''), 'data-key':'link-state'}, capitalise(String(s)));
function spListRow(sid, x, time) {
  const key = x.file ? 'file-' + x.owner.id + '-' + x.name : 'link-' + x.url;
  const lead = x.file
    ? (spPictureName(x.name) && x.file.here ? h('img', {className:'space-file-pic space-list-pic', src:spFileUrl(sid, x.file), alt:'', loading:'lazy'}) : h('span', {className:'space-file-ic'}, iconEl('file')))
    : h('span', {className:'space-file-ic', title:SP_LINK[x.kind][1]}, iconEl(SP_LINK[x.kind][0]));
  const main = x.file ? spFileName(sid, x.file) : h('div', {className:'space-list-main'},
    h('div', {className:'space-list-main-top'}, h('a', {className:'space-list-title truncate', href:x.url, target:'_blank', rel:'noopener noreferrer', title:x.url}, x.name), spStatusBadge(x.link.status)),
    h('span', {className:'meta truncate space-list-addr'}, x.addr));
  const act = x.file
    ? h('a', {className:'btn ghost sm icon space-list-act', href:spFileUrl(sid, x.file, true), download:x.name, 'aria-label':'Download ' + x.name, title:'Download'}, iconEl('download'))
    : h('button', {type:'button', className:'btn ghost sm icon space-list-act space-list-copy', 'data-sp-act':'copy', 'data-url':x.url, 'aria-label':'Copy link to ' + x.name, title:'Copy link'}, iconEl('copy'));
  return h('div', {className:'space-file space-list-row space-list-grid', role:'listitem', 'data-key':key}, lead, main,
    h('div', {className:'space-list-facts'}, spTicketCell(x), x.file ? h('span', {className:'meta space-list-size'}, spSize(x.size)) : null,
      h('span', {className:'meta space-list-when', title:x.at && window.UI?.stamp ? window.UI.stamp(new Date(x.at)) : ''}, time)),
    act);
}
function spListHead(tab) {
  const s = spSortOf(tab);
  return h('div', {className:'files-head space-list-head space-list-grid', 'data-key':'space-list-head'}, h('span'),
    SP_COLS[tab].map(([key, label]) => h('button', {type:'button', 'data-sp-act':'sort', 'data-tab':tab, 'data-col':key, title:'Sort by ' + label.toLowerCase(),
      'aria-sort':s.key !== key ? 'none' : s.dir === 'asc' ? 'ascending' : 'descending', 'data-key':'sort-' + key}, label, h('span', {className:'chev', 'aria-hidden':'true'}))),
    h('span'));
}
function spListTab(d, tab) {
  const sid = d.id, files = tab === 'files', word = files ? 'file' : 'link', q = spUi.q[tab] || '', sort = spSortOf(tab), newest = spNewest(tab);
  const all = spItems(d, tab), found = spSorted(all.filter(x => spMatches(x, q)), sort);
  const said = SP_SAID[sort.key][sort.dir === 'asc' ? 0 : 1], col = SP_COLS[tab].find(c => c[0] === sort.key);
  const say = files ? 'Every file of its to-dos and tickets, linked, not copied. Add one to a task in Work.' : 'Every link of its tickets: on a ticket, as evidence of a step, or written in a note. Each opens in a new tab.';
  const tools = h('div', {className:'list-tools space-list-tools', 'data-key':'space-list-tools'},
    h('span', {className:'meta space-list-count', role:'status'}, (found.length === all.length ? all.length : found.length + ' of ' + all.length) + ' ' + word + (all.length === 1 ? '' : 's')),
    h('p', {className:'meta space-list-say'}, say),
    h('div', {className:'space-list-find'},
      h('input', {type:'search', className:'input', placeholder:'Search ' + word + 's', 'aria-label':'Search ' + word + 's', autocomplete:'off', value:q, 'data-sp-q':tab, 'data-key':'space-q-' + tab}),
      h('select', {className:'input space-list-sort', 'aria-label':'Sort', 'data-sp-sort':tab, 'data-key':'space-sort-' + tab},
        SP_SORTS[tab].map(([v, label]) => h('option', v === sort.key + ':' + sort.dir ? {value:v, selected:''} : {value:v}, 'Sort: ' + label)))));
  const sorted = newest ? null : h('p', {className:'meta space-list-sorted', 'data-key':'space-list-sorted'},
    h('span', {}, 'Sorted by ' + (sort.key === 'name' && !files ? 'title' : col[1].toLowerCase()) + (said ? ', ' + said : '')), ' · ',
    h('button', {type:'button', className:'btn ghost sm', 'data-sp-act':'sort-reset', 'data-tab':tab}, 'Back to newest first'));
  let list;
  if (!all.length) list = h('div', {className:'empty', 'data-key':'space-' + tab + '-none'}, h('strong', {}, files ? 'No files yet' : 'No links yet'),
    h('p', {}, files ? 'Paste a screenshot into a task, or let a helper put its files on a ticket of this space.' : 'Links on its tickets, evidence links of their steps and web addresses in their notes show here.'));
  else if (!found.length) list = h('div', {className:'card', 'data-key':'space-list-nomatch'}, h('div', {className:'empty'}, h('p', {}, 'No ' + word + 's match ‘' + q.trim() + '’'),
    h('button', {type:'button', className:'btn outline sm', 'data-sp-act':'search-clear', 'data-tab':tab}, 'Clear')));
  else {
    const now = Date.now(), parts = [];
    let rows = null, last = null;
    for (const x of found) {
      const day = newest ? spBucket(x.at, now) : '';
      if (!rows || day !== last) {
        if (day) parts.push(h('h3', {className:'rlog-day', 'data-key':'day-' + day}, day));
        rows = h('div', {role:'list', 'data-key':'rows-' + (day || 'all')}); parts.push(rows); last = day;
      }
      rows.append(spListRow(sid, x, newest ? spWhen(x.at, now) : x.at ? age(new Date(x.at).toISOString()) : ''));
    }
    list = h('section', {className:'plan-group space-list', 'data-tab':tab, 'aria-label':files ? 'Files' : 'Links', 'data-key':'space-list-' + tab}, spListHead(tab), parts);
  }
  const first = String(d.notes || '').trim().split('\n')[0];
  const notes = h('details', {className:'plan-group space-notes space-notes-fold', 'data-key':'space-notes'},
    h('summary', {className:'plan-group-h'}, iconEl('note'), h('h2', {}, 'Space notes'), h('span', {className:'meta truncate'}, first || 'Every helper in this space reads them first.'), h('span', {className:'chev', 'aria-hidden':'true'})),
    h('textarea', {className:'input space-notes-box', rows:'4', maxlength:'20000', placeholder:'Who is it for, what matters, what to avoid.', 'data-sp-notes':sid, 'data-key':'space-notes-box', 'aria-label':'Notes of this space'}, d.notes || ''),
    h('p', {className:'meta space-notes-reads'}, 'Every helper in this space reads them first.'));
  return h('div', {className:'stack', role:'tabpanel', 'data-key':'space-' + tab},
    all.length ? tools : h('p', {className:'meta'}, say),
    sorted, list, notes);
}

// ---- clicks and typing
// o.id: the click id to send; o.failed(answer): says a refusal in its own way (true: said)
async function spDo(op, args, said, undo, sid = args.space, o = {}) {
  spMoves();
  const r = await act(op, args, o.id ? {id:o.id} : {});
  spMoves();  // the answer may take a while: the rows glide when the change shows
  if (!r.ok) { if (!o.failed?.(r)) window.orch.toast(r.text || 'That did not work. Try again.', 'error'); render(); return null; }
  if (sid) spaceLoad(sid, true);
  spUi.list = null;
  if (said) window.orch.toast(said, 'ok', undo || undefined);
  return r;
}
const spRowOf = (sid, id) => spRows(spUi.data.get(sid) || {}).find(x => x.id === id);
async function spReadFiles(files) {
  const big = files.filter(f => f.size > SP_FILE_MAX);
  if (big.length) { window.orch.toast(clean(big[0].name) + ' is over 20 MB. Choose a smaller file.', 'error'); return null; }
  const read = f => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result || '')); r.onerror = no; r.readAsDataURL(f); });
  try { return await Promise.all(files.map(async f => { const url = await read(f); return {name:f.name || 'screenshot.png', data:url.slice(url.indexOf(',') + 1)}; })); }
  catch (_) { window.orch.toast('Those files could not be read. Add them again.', 'error'); return null; }
}
// a pasted screenshot has no useful name: "Screenshot 14-02.png"
const spNamed = f => f.name && f.name !== 'image.png' ? f : new File([f], 'Screenshot ' + new Date().toTimeString().slice(0, 5).replace(':', '-') + '.' + ((f.type || '').split('/')[1] || 'png'), {type:f.type});
async function spAttach(sid, id, kind, files) {
  if (!files.length) return;
  const list = await spReadFiles(files.map(spNamed));
  if (!list) return;
  spUi.busy.add('files:' + id); render();
  const op = kind === 'todo' ? 'space.todo' : 'ticket.attach', args = kind === 'todo' ? {space:sid, item:id, files:list} : {ticket:id, files:list};
  const x = spRowOf(sid, id), what = x ? '“' + (x.title.length > 28 ? x.title.slice(0, 27) + '…' : x.title) + '”' : 'the task';
  await spDo(op, args, (list.length === 1 ? list[0].name : list.length + ' files') + ' added to ' + what, undefined, sid);
  spUi.busy.delete('files:' + id); render();
}
// ORCH-6543: Enter takes the words (and the pictures pasted with them) at once and frees the box; tasks typed while one
// is still being saved wait in line, so each stays its own task and the order stays.
// ORCH-6731: what still waits is kept in this tab with the id of its click, so a reload sends the rest (the server
// answers an id it has done already with its first result: nothing is added twice). Pictures cannot be kept: the page
// asks before it is closed while anything waits.
let spAddLine = Promise.resolve();
const SP_ADD_KEY = 'orch.space.adds', SP_ADD_AGAIN = 10 * 60 * 1000;  // shorter than the server remembers an id (actids.TTL)
const spAdding = [];  // {id, sid, text, stage, at, files}, oldest first
function spAddKeep() {
  try {
    if (spAdding.length) sessionStorage.setItem(SP_ADD_KEY, JSON.stringify(spAdding.map(({files, ...x}) => ({...x, pics:files.length}))));
    else sessionStorage.removeItem(SP_ADD_KEY);
  } catch (_) { /* no storage: the page still asks before it closes */ }
}
function spAddPush(x) {
  spAdding.push(x); spAddKeep();
  spAddLine = spAddLine.then(() => spAddOne(x)).catch(() => {}).then(() => {
    const i = spAdding.indexOf(x);
    if (i >= 0) spAdding.splice(i, 1);
    spAddKeep(); render();
  });
}
// After a reload: the tasks that still waited go on, in their order.
function spAddResume(now = Date.now()) {
  let kept = [];
  try { kept = JSON.parse(sessionStorage.getItem(SP_ADD_KEY) || '[]'); } catch (_) { /* nothing kept */ }
  if (!Array.isArray(kept)) return;
  for (const x of kept) {
    if (!x || !x.id || !x.sid || !x.text || !(now - x.at < SP_ADD_AGAIN)) continue;
    // its pictures are gone with the page, or the dashboard restarted since and forgot the click: it may be saved already,
    // so it is said, never sent a second time
    if (x.pics || (x.sent && x.boot !== (window.orchBoot?.() || ''))) window.orch.toast('“' + x.text + '” may be missing' + (x.pics ? ': it had a file with it' : '') + '. Look in the list, and add it again if it is not there.', 'error');
    else spAddPush({id:x.id, sid:x.sid, text:x.text, stage:x.stage, at:x.at, files:[]});
  }
  spAddKeep();
}
function spAddWaits(sid) {
  const n = spAdding.filter(x => x.sid === sid).length;
  return n > 1 ? h('p', {className:'meta', role:'status', 'data-key':'space-add-waits'}, 'Saving ' + n + ' tasks…') : null;
}
function spAddTask(sid) {
  const input = document.querySelector('[data-sp-add-in="' + sid + '"]'), to = document.querySelector('[data-sp-add-to="' + sid + '"]');
  const text = String(input?.value || '').trim();
  if (!text) { input?.focus(); return; }
  const stage = to?.value || 'next', files = spUi.addFiles;
  input.value = ''; spUi.addFiles = []; spUi.addStage = stage;
  spAddPush({id:newActId(), sid, text, stage, at:Date.now(), files});
  render();
  input.focus();
}
async function spAddOne(x) {
  const {id, sid, text, stage, files} = x;
  const list = files.length ? await spReadFiles(files.map(f => f.file)) : [];
  x.boot = window.orchBoot?.() || ''; x.sent = true; spAddKeep();  // from here on it may be saved, also when no answer comes
  const r = list && await spDo('space.todo', {space:sid, text, stage, ...(list.length ? {files:list} : {})}, 'Added to ' + spStageWord(stage) + (list.length ? ' with ' + (list.length === 1 ? 'a file' : list.length + ' files') : ''), undefined, sid, {id});
  const box = () => document.querySelector('[data-sp-add-in="' + sid + '"]');
  if (!r) {  // refused: the words and pictures come back, in front of what was typed since
    const input = box();
    if (input) { input.value = [text, input.value].filter(Boolean).join(' '); spUi.addFiles = [...files, ...spUi.addFiles]; render(); }
    else window.orch.toast('Not added: “' + text + '”', 'error');  // the person is on another page: no box to give the words back to
    return;
  }
  files.forEach(f => f.url && URL.revokeObjectURL(f.url));
  render();
  if (!document.activeElement || document.activeElement === document.body) box()?.focus();
}
function spEditDialog(sid) {
  const sp = spUi.data.get(sid);
  if (!sp) return;
  const {d, actions} = dialog('Change the space', 'dialog sheet-phone');
  const name = h('input', {className:'input', maxlength:'80', value:sp.name || '', 'data-key':'space-edit-name'});
  const goal = h('input', {className:'input', maxlength:'300', value:sp.goal || '', 'data-key':'space-edit-goal'});
  const ends = h('input', {className:'input space-date', type:'date', value:sp.ends || '', 'data-key':'space-edit-ends'});
  const save = h('button', {type:'submit', className:'btn primary'}, 'Save');
  const form = h('form', {className:'stack'}, h('label', {className:'field'}, 'Name', name), h('label', {className:'field'}, 'Goal, in one line', goal),
    h('label', {className:'field'}, h('span', {}, 'End date ', h('span', {className:'meta'}, 'optional')), ends));
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const args = {space:sid};
    if (name.value.trim() && name.value.trim() !== sp.name) args.name = name.value.trim();
    if (goal.value.trim() !== (sp.goal || '')) args.goal = goal.value.trim();
    if (ends.value !== (sp.ends || '')) args.ends = ends.value;
    if (Object.keys(args).length === 1) { await window.orch.close(d); return; }
    save.disabled = true;
    const r = await spDo('space.edit', args, 'Saved');
    save.disabled = false;
    if (r) await window.orch.close(d);
  });
  actions.prepend(save);
  form.append(actions);
  d.append(form);
  window.orch.open(d);
}
// ORCH-4412: with questions still open the dialog first says so: "Answer them" opens the Space's Review, "Finish anyway"
// finishes it (they keep waiting in the finished Space, and Home keeps its row). Nothing moves by itself.
async function spFinish(sid) {
  const sp = spUi.data.get(sid), open = spWaiting(sid);
  if (open) {
    const ask = dialog(open + (open === 1 ? ' question still open' : ' questions still open'), 'dialog sheet-phone');
    const answer = h('a', {className:'btn primary', href:'#space/' + sid + '/review', 'data-key':'space-finish-answer'}, 'Answer them');
    answer.addEventListener('click', () => window.orch.close(ask.d));
    const anyway = h('button', {type:'button', className:'btn outline', 'data-key':'space-finish-anyway'}, 'Finish anyway');
    anyway.addEventListener('click', async () => { await window.orch.close(ask.d); spFinishAsk(sid); });
    ask.actions.prepend(answer, anyway);
    ask.d.append(h('p', {}, 'They keep waiting in this Space after it is finished, and Home still shows them.'), ask.actions);
    window.orch.open(ask.d);
    return;
  }
  spFinishAsk(sid);
}
function spFinishAsk(sid) {
  const sp = spUi.data.get(sid);
  const {d, actions} = dialog('Finish ' + clean(sp?.name || 'this space') + '?', 'dialog sheet-phone');
  const go = h('button', {type:'button', className:'btn primary', 'data-key':'space-finish-go'}, 'Finish space');
  // ORCH-6731: a helper still works in it: the refusal has the way to that helper
  const failed = r => {
    const key = /^A helper works on (\S+) in this space/.exec(r.text || '')?.[1], t = key && array(state?.tickets).find(x => x.key === key || x.id === key);
    if (!t) return false;
    const see = async () => { await window.orch.close(d); typeof window.LiveLayer?.open === 'function' ? window.LiveLayer.open(t.id, true) : location.hash = href(t.id); };
    see.label = 'Open the helper';
    window.orch.toast(r.text, 'error', see);
    return true;
  };
  go.addEventListener('click', async () => { go.disabled = true; const r = await spDo('space.finish', {space:sid}, 'Finished. Its open tickets stay on Tickets.', () => spDo('space.reopen', {space:sid}, 'Open again'), sid, {failed}); go.disabled = false; if (r) await window.orch.close(d); });
  actions.prepend(go);
  d.append(h('p', {}, 'Its open tickets stay on the Tickets list. Its files and notes are kept, and you can open it again.'), actions);
  window.orch.open(d);
}
document.addEventListener('click', e => {
  const c = e.target.closest?.('[data-sp-act]');
  if (!c || c.disabled || c.getAttribute('aria-disabled') === 'true') return;
  const a = c.dataset.spAct, sid = c.dataset.space || (route().kind === 'space' ? route().id : ''), item = c.dataset.item;
  e.preventDefault();
  c.closest('details.menu')?.removeAttribute('open');
  if (a === 'new') { spNewDialog(); return; }
  if (a === 'retry-list') { spUi.listFailed = false; spacesLoad(true); return; }
  if (a === 'retry') { spUi.failed.delete(sid); spaceLoad(sid, true); return; }
  if (a === 'reopen') { spDo('space.reopen', {space:sid}, 'The space is open again'); return; }
  if (a === 'finish') { spFinish(sid); return; }
  if (a === 'edit') { spEditDialog(sid); return; }
  if (a === 'focus-add') { if (route().tab) location.hash = '#space/' + sid; setTimeout(() => document.getElementById('sp-add-in')?.focus(), 0); return; }
  if (a === 'watch') { const t = c.dataset.ticket; if (typeof window.LiveLayer?.open === 'function') window.LiveLayer.open(t, true); else location.hash = href(t); return; }
  if (a === 'panel') { const k = sid + ':' + item; spUi.panel = spUi.panel === k ? null : k; spMoves(); render(); if (spUi.panel) setTimeout(() => document.getElementById('sp-note-' + item)?.focus(), 0); return; }
  if (a === 'stage') {
    const x = spRowOf(sid, item), was = x?.stage;
    if (!x || was === c.dataset.stage) return;
    spDo('space.move', {space:sid, item, stage:c.dataset.stage}, 'Moved to ' + spStageWord(c.dataset.stage), () => spDo('space.move', {space:sid, item, stage:was}, 'Back in ' + spStageWord(was)));
    return;
  }
  if (a === 'run-add' || a === 'run-all') {
    const st = spRunGet(sid), rows = spRows(spUi.data.get(sid) || {});
    const pick = a === 'run-add' ? rows.filter(x => x.id === item) : rows.filter(x => x.stage === 'now');
    spRunAdd(st, pick.filter(x => spAddable(x, false)).map(x => x.id));
    spRunSave(sid); render(); return;
  }
  if (a === 'run-out') {
    const st = spRunGet(sid);
    const was = st.items;
    st.items = was.filter(i => i.item !== item).map(i => i.after === item ? {...i, after:null} : i);
    spRunLostAfter(was, st.items);
    spRunSave(sid); render(); return;
  }
  if (a === 'run-after') { const i = spRunGet(sid).items.find(o => o.item === item); if (i) { i.after = c.dataset.after || null; spRunSave(sid); render(); } return; }
  if (a === 'run-model') { spRunGet(sid).model = c.dataset.model || ''; spRunSave(sid); render(); return; }
  if (a === 'run-clear') { spRunGet(sid).items = []; spRunSave(sid); render(); return; }
  if (a === 'run-start') { spRunStart(sid); return; }
  if (a === 'unrun') {
    // one that waits for a time or a pull request too keeps that wait and starts then (ORCH-6495)
    spDo('space.unrun', {space:sid, item}).then(r => { if (r) window.orch.toast('Taken out of Run now.' + (ticketOf(item)?.status === 'waiting' ? '' : ' It is not started.'), 'ok'); });
    return;
  }
  if (a === 'delete') { const x = spRowOf(sid, item); spDo('space.remove', {space:sid, item}, 'Deleted “' + (x?.title || 'the to-do') + '”'); if (spUi.panel === sid + ':' + item) spUi.panel = null; return; }
  if (a === 'take-out') { spDo('space.remove', {space:sid, item}, 'Taken out of the space. It stays on Tickets.'); return; }
  if (a === 'unfile') { spDo('space.todo', {space:sid, item, remove:[c.dataset.name]}, 'Removed ' + c.dataset.name); return; }
  if (a === 'sort') { spSetSort(c.dataset.tab, c.dataset.col); return; }
  if (a === 'sort-reset') { spSetSort(c.dataset.tab, 'added', 'desc'); setTimeout(() => document.querySelector('[data-col=added]')?.focus(), 0); return; }
  if (a === 'search-clear') { const t = c.dataset.tab, box = document.querySelector('[data-sp-q="' + t + '"]'); spUi.q[t] = ''; if (box) { box.value = ''; box.focus(); } render(); return; }
  if (a === 'copy') { spCopy(c.dataset.url); return; }
  if (a === 'add-unfile') { const f = spUi.addFiles.splice(Number(c.dataset.i), 1)[0]; if (f?.url) URL.revokeObjectURL(f.url); render(); return; }
  if (a === 'pick') {
    const pick = h('input', {type:'file', multiple:''});
    pick.addEventListener('change', () => spAttach(sid, item, c.dataset.kind, [...(pick.files || [])]));
    pick.click();
  }
});
document.addEventListener('submit', e => {
  const f = e.target.closest?.('[data-sp-add]');
  if (!f) return;
  e.preventDefault();
  spAddTask(f.dataset.spAdd);
});
document.addEventListener('change', e => {
  const t = e.target;
  if (t?.matches?.('[data-sp-tick]')) {
    const sid = t.dataset.space, item = t.dataset.spTick, on = t.checked;
    spDo('space.done', {space:sid, item, ...(on ? {} : {undo:true})}, on ? 'Done' : 'Open again', on ? () => spDo('space.done', {space:sid, item, undo:true}, 'Open again') : undefined);
  } else if (t?.matches?.('[data-sp-add-to]')) spUi.addStage = t.value;
  else if (t?.matches?.('[data-sp-sort]')) { const [key, dir] = t.value.split(':'); spSetSort(t.dataset.spSort, key, dir); }
});
document.addEventListener('input', e => {
  const t = e.target;
  if (t?.matches?.('[data-sp-q]')) { spUi.q[t.dataset.spQ] = t.value; render(); }
});
document.addEventListener('toggle', e => { if (e.target?.matches?.('[data-sp-done]')) spUi.doneOpen = e.target.open; }, true);
// a note saves when the field is left (or Ctrl/Cmd + Enter); the space notes the same way
document.addEventListener('focusout', e => {
  const t = e.target;
  if (t?.matches?.('[data-sp-note]')) {
    const sid = t.dataset.space, id = t.dataset.spNote, x = spRowOf(sid, id);
    if (!x || t.value.trim() === String(x.note || '').trim()) return;
    if (t.dataset.kind === 'todo') spDo('space.todo', {space:sid, item:id, note:t.value.trim()}, 'Note saved');
    else spDo('ticket.edit', {ticket:id, note:t.value}, 'Note saved on ' + (x.key || 'the ticket'), undefined, sid);
  } else if (t?.matches?.('[data-sp-notes]')) {
    const sid = t.dataset.spNotes, sp = spUi.data.get(sid);
    if (!sp || t.value.trim() === (sp.notes || '').trim()) return;
    spDo('space.notes', {space:sid, text:t.value}, 'Space notes saved');
  }
});
document.addEventListener('keydown', e => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && e.target?.matches?.('[data-sp-note],[data-sp-notes]')) { e.preventDefault(); e.target.blur(); }
});
// paste: into the add line the files wait for the new task; into an opened row they go on it at once
document.addEventListener('paste', e => {
  if (route().kind !== 'space') return;
  const files = window.UI?.pastedFiles ? window.UI.pastedFiles(e) : [...(e.clipboardData?.files || [])];
  if (!files.length) return;
  const panel = e.target.closest?.('[data-sp-panel]'), add = e.target.closest?.('[data-sp-add]');
  if (panel) { e.preventDefault(); const z = panel.querySelector('[data-sp-drop]'); spAttach(z.dataset.space, z.dataset.spDrop, z.dataset.kind, files); return; }
  if (add) {
    e.preventDefault();
    for (const f of files.map(spNamed)) spUi.addFiles.push({file:f, name:f.name, url:/^image\//.test(f.type || '') ? URL.createObjectURL(f) : ''});
    render();
  }
});
// drag: a row to another place or stage (space.move --before / --stage); files onto an opened row's drop place
const spDragRow = e => spUi.drag && [...(e.dataTransfer?.types || [])].includes('text/x-orch-space-row');
document.addEventListener('dragstart', e => {
  const row = e.target.closest?.('[data-sp-row][draggable="true"]');
  if (!row || route().kind !== 'space') return;
  spUi.drag = {id:row.dataset.spRow, sid:route().id};
  e.dataTransfer.setData('text/x-orch-space-row', row.dataset.spRow);
  e.dataTransfer.effectAllowed = 'move';
  row.classList.add('is-drag');
});
document.addEventListener('dragend', () => {
  document.querySelectorAll('.plan-row.is-drag,.plan-row.is-over,.plan-stage.drag-over,.drop-zone.drag-over').forEach(n => n.classList.remove('is-drag', 'is-over', 'is-after', 'drag-over'));
  spUi.drag = null;
});
document.addEventListener('dragover', e => {
  if (route().kind !== 'space') return;
  const zone = e.target.closest?.('[data-sp-drop]');
  if (zone && [...(e.dataTransfer?.types || [])].includes('Files')) { e.preventDefault(); zone.classList.add('drag-over'); return; }
  if (!spDragRow(e)) return;
  const stage = e.target.closest?.('[data-sp-stage]');
  if (!stage) return;
  e.preventDefault();
  document.querySelectorAll('.plan-row.is-over,.plan-stage.drag-over').forEach(n => n.classList.remove('is-over', 'is-after', 'drag-over'));
  const row = e.target.closest('[data-sp-row]');
  if (row && row.dataset.spRow !== spUi.drag.id) row.classList.add('is-over');
  else stage.classList.add('drag-over');
});
document.addEventListener('dragleave', e => { const z = e.target.closest?.('[data-sp-drop]'); if (z && !z.contains(e.relatedTarget)) z.classList.remove('drag-over'); });
document.addEventListener('drop', e => {
  if (route().kind !== 'space') return;
  const zone = e.target.closest?.('[data-sp-drop]');
  if (zone && e.dataTransfer?.files?.length) { e.preventDefault(); zone.classList.remove('drag-over'); spAttach(zone.dataset.space, zone.dataset.spDrop, zone.dataset.kind, [...e.dataTransfer.files]); return; }
  if (!spDragRow(e)) return;
  const stage = e.target.closest?.('[data-sp-stage]');
  if (!stage) return;
  e.preventDefault();
  const {id, sid} = spUi.drag, row = e.target.closest('[data-sp-row]'), to = stage.dataset.spStage, x = spRowOf(sid, id);
  const before = row && row.dataset.spRow !== id ? row.dataset.spRow : null;
  if (!x || (!before && x.stage === to)) return;
  spDo('space.move', {space:sid, item:id, stage:to, ...(before ? {before} : {})}, 'Moved to ' + spStageWord(to), x.stage !== to ? () => spDo('space.move', {space:sid, item:id, stage:x.stage}, 'Back in ' + spStageWord(x.stage)) : undefined);
});
// ORCH-6731: tasks that still wait: the browser asks before the page goes; after a reload they go on once the page has its state
window.addEventListener?.('beforeunload', e => { if (spAdding.length) { e.preventDefault(); e.returnValue = ''; } });
if (typeof sessionStorage === 'object' && !(typeof snapshot !== 'undefined' && snapshot)) (function go() { if (typeof state === 'object' && state?.rev) spAddResume(); else setTimeout(go, 300); })();
