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
    {id:'low', title:'Ready work runs low', does:'While tickets start by themselves: when fewer than 3 are ready, it picks the next ones from the Backlog.', when:'Every hour, and when a ticket moves', may:'ask', levels:Object.keys(demoLevels), earned:demoState === 'earned' ? [{action:'ready', words:'Move this ticket from Backlog to To do', yes:5, state:'offer'}] : [], last:{at:demoAt(9, 10), ok:true, count:1, found:['Only 1 ticket is ready to start.']}, cost:0.42},
    {id:'account', title:'Helpers held up by the account question', does:'After a switch to another subscription a helper can stop at a question about accounts. It answers it, so that the helper goes on with the subscription in use.', when:'Every 10 minutes', may:'alone', levels:Object.keys(demoLevels), last:{at:demoAt(9, 20), ok:true, count:0, found:[]}, cost:0},
    {id:'git', title:'Git steps that hang', does:"Stops a git step that a helper's own tool started and that runs for more than 20 minutes.", when:'Every 10 minutes', may:'alone', levels:Object.keys(demoLevels), last:{at:demoAt(9, 20), ok:true, count:0, found:[]}, cost:0},
    {id:'watchdog', title:'Something orch needs fails', does:'Looks for a server that does not answer, a background part that stopped or checks that fail, twice in a row. Then it opens one ticket with a helper on it.', when:'Every 10 minutes', may:'ask', levels:Object.keys(demoLevels), last:{at:demoAt(9, 20), ok:true, count:0, found:[]}, cost:0},
    {id:'helpers', title:'Helper watcher', does:'Starts the tickets that are ready, reminds a helper that stopped, starts it fresh when that does not help and ends sessions that are finished. It uses no AI itself and goes on while the Manager is off.', when:'Every 5 minutes', may:'alone', levels:['off', 'alone'], role:true, ran:demoAt(9, 25), note:'On in Settings: Start tickets by themselves.', last:null, cost:0},
    {id:'reviewer', title:'Reviewer', does:'Checks finished work in Review and accepts it for you, sends it back or leaves it to you, as you set it in Settings. It goes on while the Manager is off.', when:'Every 15 minutes', may:'alone', levels:['off', 'alone'], role:true, ran:demoAt(9, 15), note:'On in Settings: Accept small finished work for me, Check finished work.', last:null, cost:0},
    {id:'pull-requests-health', title:'Servers and checks', does:'Tells you when the relay, the publish server, the checks after merging or the merge queue do not work.', when:'Every 30 minutes', may:'tell', levels:['off', 'tell'], last:{at:demoAt(9, 5), ok:true, count:1, found:['Relay: no answer']}, cost:0},
    {id:'release-keeper', title:'Release keeper', does:'Takes a release from checked work to your Merge card. It runs by its own repeat, as before, so it is not switched here.', when:'By its own repeat, cards on DEMO-9', may:'alone', levels:[], role:true, ran:demoAt(9, 0), note:'', last:null, cost:0},
    {id:'pull-requests-daily', title:'Daily summary', does:'Once a day after 07:00: merged pull requests, open tickets and what does not work. Alone puts it on Review as a card.', when:'Every hour', may:'off', levels:['off', 'tell', 'alone'], last:null, cost:0},
    {id:'usage-pace', title:'Account order', does:'Puts the subscription first that would lose the most at its weekly reset. This counts for every workspace on this computer.', when:'Every hour', may:'alone', levels:Object.keys(demoLevels), last:{at:demoAt(9, 10), ok:true, count:0, found:[]}, cost:0}],
  models:{auto:'Small first, bigger when needed', small:'Always small', big:'Always the bigger one'},
  proposal:demoState === 'new' ? {kind:'software', why:'This folder holds code.', sets:[
    {id:'software', name:'Software', tasks:[{title:'Tell me which tickets in Working did not move for two days', when_words:'Every day at 08:00', may:'tell'}, {title:'Tell me which tickets wait for a check or a release', when_words:'Every day at 08:00', may:'tell'}, {title:'Tell me which tickets nobody touched for two weeks', when_words:'Every Friday at 15:00', may:'tell'}]},
    {id:'quiet', name:'Quiet project', tasks:[{title:'Tell me only what is due this week', when_words:'Every Monday at 08:00', may:'tell'}]}]} : null,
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
  if (op === 'manager.may') for (const t of demoData.tasks) if (args.task === t.id || (args.task === 'all' && !t.role)) t.may = t.levels.includes(args.level) ? args.level : 'tell';
  if (op === 'manager.always') demoData.always.find(a => a.id === args.line).on = args.on;
  if (op === 'manager.limit') { const c = demoData.cost; c.limit = args.dollars; c.state = !c.limit ? 'off' : c.used >= c.limit ? 'full' : 'ok'; }
  if (op === 'manager.undo') Object.assign(demoData.did.find(r => r.id === args.id), {undo:false, undone:true});
  if (op === 'answer') demoData.needs = demoData.needs.filter(n => n.question !== args.question);
  if (op === 'pause.resume') demoData.state = 'running';
  if (op === 'manager.add') demoData.tasks.push({id:'own-demo', title:args.what, does:args.what, when:'Every day at 08:00', may:args.may, levels:Object.keys(demoLevels), mine:true, ran:null, last:null, cost:0});
  if (op === 'manager.remove') demoData.tasks = demoData.tasks.filter(t => t.id !== args.task);
  if (op === 'manager.setup') demoData.proposal = null;
  if (op === 'manager.alone') { const t = demoData.tasks.find(x => x.id === args.task); t.earned = args.on ? t.earned.map(e => ({...e, state:'alone'})) : []; }
  return {ok:true};
}
// the form of a sentence, as the product's program would read this one
const demoForm = what => ({what, when:'week:4:08:00', may:/tell me/i.test(what) ? 'tell' : 'ask', model:'auto', choices:[{id:'week:4:08:00', words:'Every Friday at 08:00'}, {id:'every:60', words:'Every hour'}, {id:'day:08:00', words:'Every day at 08:00'}]});
window.fetch = async url => { if (String(url).startsWith('/api/manager/form')) return {ok:true, json:async () => demoForm(new URL(url, location.href).searchParams.get('say'))}; if (demoState === 'loading') return new Promise(() => {}); if (demoState === 'error') return {ok:false, status:503}; return {ok:true, json:async () => demoData}; };
window.addEventListener('hashchange', render);
document.addEventListener('DOMContentLoaded', () => { if (demoState === 'form') mgUi.form = demoForm('Every Friday, tell me which tickets nobody touched'); managerLoad(); render(); });  // after the library's deferred files
