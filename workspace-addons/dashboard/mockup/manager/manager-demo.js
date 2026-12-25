/* Demo data and the few helpers pages/manager.js uses from the dashboard (app.js), so the mockup draws with the
   product's own page code. Nothing is saved. ?state=off|stopped|paused|no-ai|full|empty|loading|error  ?tab=did|cost */
'use strict';
const demoQuery = new URLSearchParams(location.search), demoState = demoQuery.get('state') || '';
const demoAt = (hour, minute, back = 0) => { const d = new Date(); d.setDate(d.getDate() - back); d.setHours(hour, minute, 0, 0); return d.toISOString(); };
const demoLevels = {off:'Off', tell:'Tells me', ask:'Asks first', alone:'Alone'};
const demoData = {
  on:demoState !== 'off', state:['off', 'stopped', 'paused'].includes(demoState) ? demoState : 'running', since:demoAt(6, 10), fix:'start',
  looked_at:demoAt(9, 25), next_at:demoAt(10, 25), chat:null, levels:demoLevels, done:demoState === 'empty' ? 0 : 2,
  needs:demoState === 'empty' || demoState === 'off' ? [] : [
    {ticket:'t_demo01', key:'DEMO-31', question:'q_1', digest:'', text:'Move this ticket from Backlog to To do: “Price list 2027”?', why:'Only 1 ticket is ready to start.', facts:[], options:['Move it', 'Not now'], task:'low'},
    {ticket:'t_demo02', key:'DEMO-34', question:'q_2', digest:'', text:'Move this ticket from Backlog to To do: “Opening hours on the website”?', why:'It is due on Thursday.', facts:['It read something from outside this workspace.'], options:['Move it', 'Not now'], task:'low'}],
  did:demoState === 'empty' ? [] : [
    {id:'m_1', at:demoAt(8, 40), how:'yes', text:'Moved to To do', why:'It is due on Thursday.', ticket:'t_demo03', key:'DEMO-28', title:'Offer for Huber AG', undo:true, undone:false},
    {id:'m_2', at:demoAt(7, 30), how:'alone', text:'Moved to To do', why:'Only 2 tickets were ready to start.', ticket:'t_demo04', key:'DEMO-22', title:'Photos for the newsletter', undo:false, undone:true},
    {id:'m_3', at:demoAt(18, 5, 1), how:'told', text:'Make a new ticket: Check the links on the start page', why:'Two tickets name broken links.', undo:false, undone:false}],
  tasks:[
    {id:'questions', title:'Questions that wait', does:'Lists the questions of your tickets that wait for an answer. It only tells you.', when:'Every hour, and when a new question comes in', may:'tell', levels:['off', 'tell'], last:{at:demoAt(9, 25), ok:true, count:1, found:['DEMO-12 waits for your answer: Which restaurant?']}, cost:0},
    {id:'low', title:'Ready work runs low', does:'While tickets start by themselves: when fewer than 3 are ready, it picks the next ones from the Backlog.', when:'Every hour, and when a ticket moves', may:'ask', levels:Object.keys(demoLevels), last:{at:demoAt(9, 10), ok:true, count:1, found:['Only 1 ticket is ready to start.']}, cost:0.42}],
  always:[['money', 'Spend more than the limit'], ['prod', 'Change something in production'], ['del', 'Delete real data'], ['out', 'Send something outside this workspace'], ['self', 'Change its own rights or limit']].map(([id, words]) => ({id, words, on:true})),
  cost:{limit:demoState === 'no-ai' ? 0 : 6, used:demoState === 'no-ai' ? 0 : demoState === 'full' ? 6 : 1.03, by_task:{low:0.42, chat:0.61}, runs:4, blind:false, state:demoState === 'no-ai' ? 'off' : demoState === 'full' ? 'full' : 'ok'}
};
const snapshot = false, state = {settings:{manager_on:demoData.on}};
const clean = v => String(v), href = () => '../ticket/ticket.html', route = () => ({kind:'manager', tab:location.hash.split('/')[1] || (location.hash ? 'tasks' : demoQuery.get('tab') || 'tasks')}), liveAddon = () => ({name:'focus'});
function h(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) { if (['className', 'disabled', 'hidden'].includes(k)) node[k] = v; else node.setAttribute(k, String(v)); }
  node.append(...kids.flat(Infinity).filter(x => x != null && x !== false));
  return node;
}
function fragment(...kids) { const f = document.createDocumentFragment(); f.append(...kids.flat(Infinity).filter(x => x != null && x !== false)); return f; }
const heading = (title, text, {actions} = {}) => window.UI.pageTop({title, text, actions:actions ? [actions] : []});
const skeletonFor = () => window.UI.state({kind:'loading'});
function render() { document.getElementById('content').replaceChildren(managerPage()); }
async function act(op, args) {  // what the click would change, here only on the demo data
  if (op === 'manager.on') { demoData.on = args.on; demoData.state = args.on ? 'running' : 'off'; }
  if (op === 'manager.may') for (const t of demoData.tasks) if ((args.task === 'all' || args.task === t.id)) t.may = t.levels.includes(args.level) ? args.level : 'tell';
  if (op === 'manager.always') demoData.always.find(a => a.id === args.line).on = args.on;
  if (op === 'manager.limit') { const c = demoData.cost; c.limit = args.dollars; c.state = !c.limit ? 'off' : c.used >= c.limit ? 'full' : 'ok'; }
  if (op === 'manager.undo') Object.assign(demoData.did.find(r => r.id === args.id), {undo:false, undone:true});
  if (op === 'answer') demoData.needs = demoData.needs.filter(n => n.question !== args.question);
  if (op === 'pause.resume') demoData.state = 'running';
  return {ok:true};
}
window.fetch = async () => { if (demoState === 'loading') return new Promise(() => {}); if (demoState === 'error') return {ok:false, status:503}; return {ok:true, json:async () => demoData}; };
window.addEventListener('hashchange', render);
document.addEventListener('DOMContentLoaded', () => { managerLoad(); render(); });  // after the library's deferred files
