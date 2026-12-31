// Targeted DOM behavior tests; no browser, server, real HOME or relay state.
// NODE_PATH=<temporary node_modules containing jsdom> node relay/tests/portal-polish.cjs
const {JSDOM}=require('jsdom');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..'),read=p=>fs.readFileSync(path.join(root,p),'utf8');
const html=read('relay/web/portal.html'),source=html.match(/<script>([\s\S]*?)<\/script>/)[1];
const dom=new JSDOM(html.replace(/<script[\s\S]*?<\/script>/g,''),{url:'http://demo.test/admin#messages',runScripts:'outside-only',pretendToBeVisual:true});
const w=dom.window,d=w.document,intervals=[];
w.setInterval=(fn,ms)=>{intervals.push({fn,ms});return intervals.length};
w.performance.getEntriesByType=()=>[];w.scrollTo=()=>{};w.matchMedia=()=>({matches:true,addEventListener(){}});
w.HTMLCanvasElement.prototype.getContext=()=>({measureText:t=>({width:t.length*7})}); // DOM only, not visual measurements
w.CSS={escape:x=>x};w.HTMLDialogElement.prototype.showModal=function(){this.open=true};
w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'))};
w.HTMLElement.prototype.getClientRects=function(){return this.isConnected&&!this.hidden?[{}]:[]};
w.HTMLElement.prototype.checkVisibility=function(){return this.isConnected&&!this.closest('[hidden]')}; // jsdom 31 has no checkVisibility
w.Element.prototype.checkVisibility??=function(){return this.getClientRects().length>0};
w.sessionStorage.setItem('orch_admin','demo');
w.eval(read('workspace-addons/dashboard/mockup/relay/portal-demo.js'));
w.eval(read('relay/web/kit.js'));
w.eval(source+`\nwindow.testPortal={route,ticketLabel,plainError,WS_STATE,refreshVisible,refreshAllowed,deliveryLabel,workspaceSheet,networkStatus,phoneState,phoneStatus,phoneKey,phoneSheet,newPhoneSheet,addPersonSheet,versionLine,personSheet,receiverLine,signOut,get loading(){return pageLoading},get refreshing(){return refreshRunning}};`);
const api=w.testPortal;
const settle=async()=>{for(let i=0;i<50;i++){await new Promise(r=>setImmediate(r));if(!api.loading&&!api.refreshing)return}throw Error('Page did not settle')};
const go=async key=>{w.history.replaceState(null,'','#'+key);await api.route();await settle()};
const text=()=>d.querySelector('#app').textContent,app=()=>d.querySelector('#app');
const click=el=>{assert.ok(el,'click target exists');el.dispatchEvent(new w.MouseEvent('click',{bubbles:true,cancelable:true}))};
// A wait that never ends lets node leave with 0: a run that did not reach its last line is a failure.
let ended=false;process.on('exit',c=>{if(!c&&!ended){console.error('Stopped before the last check: something still waits for an answer.');process.exitCode=1}});
let passed=0;const check=(name,fn)=>{fn();passed++;console.log('PASS '+name)};
(async()=>{try{
 await settle();
 check('P-002 phone sends never claim workspace pickup',()=>{
  for(const to of ['phones','ph_removed','ph_demo'])assert.equal(api.deliveryLabel({to,acked:false}),'Sent to phone');
  assert.match(d.querySelector('[data-msg=m_phone]').textContent,/Sent to phone/);
  assert.match(d.querySelector('[data-msg=m_wait]').textContent,/Waiting since \d+ (min|h|d)$/);
  assert.match(d.querySelector('[data-msg=m_wait] .status').title,/Waiting since .*\d{4}/);
  assert.match(d.querySelector('[data-msg=m_pickup]').textContent,/Picked up/);
  assert.doesNotMatch(text(),/Waiting to be picked up/);
 });
 check('PFX-06 twelve destinations (People: ORCH-3033, Workspaces: ORCH-3439), two dividers, Add stays a route',()=>{
  assert.deepEqual([...d.querySelectorAll('#nav a')].map(a=>a.hash),['#overview','#workspaces','#messages','#problems','#groups','#rules','#phones','#people','#config','#webhooks','#subscribers','#partners','#signatures']);
  assert.equal(d.querySelectorAll('#nav hr').length,2);
 });
 await go('overview');
 check('ORCH-3049 running version in the sidebar; a newer one shows the line to run, never a button that installs',()=>{
  assert.equal(d.querySelector('#ver').textContent,'Version 0.2.0');const n=d.querySelector('#update-note');assert.match(n.textContent,/Version 0\.3\.0 is available/);
  assert.equal(n.querySelector('pre').textContent,'sudo /opt/orch/bin/orch-server-update relay');assert.deepEqual([...n.querySelectorAll('button')].map(b=>b.textContent),['Copy'])});
 await go('problems');
 check('ORCH-3440 problems: one compact table row per report with its state; New, Taken, Done, All with counts',()=>{
  const row=d.querySelector('tr[data-list-row=pb_demo]');assert.ok(row,'row in the table');assert.ok(row.closest('table.blk-table.data-table.compact'));assert.ok(row.querySelector('.chip'),'state chip in the row');assert.equal(row.querySelector('button'),null);
  assert.deepEqual([...d.querySelectorAll('#app .segmented button')].map(b=>b.textContent.replace(/ \d+$/,'')),['New','Taken','Done','All']);assert.ok(d.querySelector('[name=problemSearch]'));
 });
 check('ORCH-3779 received reports are named Problem reports in the menu and the title',()=>{assert.equal(d.querySelector('#app h1').textContent,'Problem reports');assert.equal(d.querySelector('#nav a[href="#problems"]').textContent.trim(),'Problem reports');assert.doesNotMatch(d.querySelector('#nav').textContent,/Report a problem/)});
 click(d.querySelector('tr[data-list-row=pb_demo] td'));await new Promise(r=>setTimeout(r,10));
 check('P-009 row opens the report panel with a close action',()=>{assert.ok(d.querySelector('dialog[open]'));assert.match(w.location.hash,/open=pb_demo/)});
 await go('config');
 const dlg=()=>[...d.querySelectorAll('dialog[open]')].pop(),wait=()=>new Promise(r=>setTimeout(r,20));
 const byText=(root,sel,t)=>[...root.querySelectorAll(sel)].find(n=>n.textContent.trim()===t);
 const flip=c=>{c.checked=!c.checked;c.dispatchEvent(new w.Event('change',{bubbles:true}))};
 const said=[],toasts=[],toastFn=w.orch.toast;w.orch.toast=function(t,k){said.push(String(t));const x=toastFn.call(this,t,k);toasts.push(x);return x};const toastText=()=>said.slice(-3).join(' | ');
 check('ORCH-3148 empty page: draft A words, one Add a tool, both services off',()=>{
  assert.match(text(),/Shared tools/);assert.match(text(),/Tools you add once and give to the workspaces you pick\./);
  assert.match(text(),/Nothing shared yet/);assert.match(text(),/Add a secret, connection or skill and choose who gets it\./);
  assert.equal([...d.querySelectorAll('#app button')].filter(b=>b.textContent.trim()==='Add a tool').length,1);
  assert.match(text(),/Transcription and reading aloud/);assert.ok(byText(app(),'button','Add speech key'));assert.ok(byText(app(),'button','Set up transcription'));
  assert.match(d.querySelector('section[aria-label="Transcription"] .badge').textContent,/Off/);assert.match(text(),/Until then the phone app uses the phone’s own speech recognition\./);assert.doesNotMatch(text(),/Set up voice memos|Set up meeting transcripts/);
  assert.equal(d.querySelectorAll('#app form').length,0,'no forms on the page itself');
 });
 click(byText(app(),'button','Add a tool'));
 check('ORCH-3148 Add a tool: kind switch, secret fields, who gets it',()=>{
  const x=dlg();assert.equal(x.getAttribute('aria-label'),'Add a tool');assert.deepEqual([...x.querySelectorAll('.segmented button')].map(b=>b.textContent),['Secret','Connection','Skill']);
  assert.equal(x.querySelector('[name=secret]').type,'password');assert.match(x.textContent,/Who gets it/);assert.match(x.textContent,/You can change this at any time\./);
  click(byText(x,'.segmented button','Connection'));assert.equal(JSON.parse(x.querySelector('[name=config]').placeholder).command,'example-tool');assert.equal(byText(x,'button','Add connection').type,'submit');
  click(byText(x,'.segmented button','Secret'));
 });
 {const x=dlg(),f=x.querySelector('form');f.requestSubmit();await wait();
  check('ORCH-3148 a missing name is said next to the field and the dialog stays',()=>{assert.ok(dlg());assert.match(f.elements.credName.closest('.field').textContent,/Give the secret a name\./)});
  f.elements.credName.value='STRIPE_KEY';f.elements.secret.value='sk_demo_1234';check('ORCH-3148 a group that shares new secrets by itself is ticked already',()=>{assert.match(x.querySelector('.tool-picker').textContent,/Work\(shares new secrets by itself\)/);assert.ok([...x.querySelectorAll('.tool-pick-in input')].every(c=>c.checked&&c.disabled))});
  f.requestSubmit();await settle();await wait();}
 check('ORCH-3148 adding a secret saves it, the groups give it, and the page says so',()=>{
  assert.ok(!d.querySelector('dialog[open]'));assert.deepEqual([...w.portalDemo.shared.credentials],['STRIPE_KEY']);assert.deepEqual([...w.portalDemo.shared.assign.ws_demo_a.credentials],['STRIPE_KEY']);assert.deepEqual([...w.portalDemo.shared.assign.ws_demo_b.credentials],['STRIPE_KEY']);
  assert.match(toastText(),/Added STRIPE_KEY\. It goes to all 2 workspaces\./);assert.match(text(),/1 secret, 0 connections, 0 skills · shared with 2 workspaces/);
 });
 const keep=JSON.parse(JSON.stringify({workspaces:w.portalDemo.workspaces,groups:w.portalDemo.groups,shared:w.portalDemo.shared,voice:w.portalDemo.voice}));
 w.portalDemo.seedTools();await go('config');
 check('ORCH-3148 filled page: one list per kind, who gets it as chips, the meeting service is not a secret row',()=>{
  const cards=[...d.querySelectorAll('#app section.card')].map(c=>c.getAttribute('aria-label'));assert.deepEqual(cards,['Secrets','Connections','Skills','Model gateways','Transcription','Reading aloud']);
  const row=n=>d.querySelector('[data-fk="row:'+n+'"]');
  assert.equal(row('credentials:SMTP_PASSWORD').querySelector('.tool-used').textContent,'No workspace yet');
  assert.ok(row('mcp:acme-docs').querySelector('.tool-used .gchip'),'whole Work group is one group chip');assert.equal(row('mcp:acme-docs').querySelector('.tool-used').textContent,'Work');
  assert.equal(row('credentials:GITHUB_TOKEN').querySelector('.tool-used').textContent,'WorkStudio');
  assert.equal(d.querySelector('[data-fk="row:credentials:orch-transcription"]'),null);
  assert.match(row('skills:acme-sql').textContent,/Version 3 · Owner: Data team/);
  assert.equal(d.querySelector('[data-fk="every:skills:g_work"]').checked,true);assert.equal(d.querySelector('[data-fk="every:credentials:g_work"]').checked,false);
  assert.match(text(),/3 secrets, 2 connections, 2 skills · shared with 5 workspaces/);
  // ORCH-3437: one transcription service for the phone app and the meeting transcripts
  const tr=d.querySelector('section[aria-label="Transcription"]');assert.match(tr.textContent,/Servicehttp:\/\/transcription\.example:8104/);assert.match(tr.textContent,/Key saved/);assert.match(tr.querySelector('.badge').textContent,/On/);
  assert.match(tr.textContent,/Phone appVoice typing and voice memos/);assert.equal(tr.textContent.split('transcription.example').length-1,1,'the address shows once');
  assert.deepEqual([...tr.querySelectorAll('input.toggle:checked')].map(c=>c.getAttribute('aria-label')),['Pilatus','Studio']);
  const aloud=d.querySelector('section[aria-label="Reading aloud"]');assert.match(aloud.textContent,/•••• 4f2a/);assert.match(aloud.textContent,/Only for reading aloud/);assert.equal(aloud.querySelector('[data-fk="svc:aloud:switch"]').checked,true);
 });
 // ORCH-4377: model gateways, one key per workspace, never a key on the page
 check('ORCH-4377 gateways list kind, address host and who has a key',()=>{
  const g=d.querySelector('section[aria-label="Model gateways"]');assert.match(g.textContent,/Gateways2/);
  const row=d.querySelector('[data-fk="row:gw:team-gateway"]');assert.match(row.textContent,/Anthropic-style · ai\.example\.com/);assert.equal(row.querySelector('.tool-used').textContent,'MarketingPilatus');
  assert.equal(d.querySelector('[data-fk="row:gw:foundry-eu"] .tool-used').textContent,'No workspace yet');
 });
 click(d.querySelector('[data-fk="row:gw:foundry-eu"]'));
 check('ORCH-4377 the side panel shows address and models and gives a key per workspace',()=>{
  const x=dlg();assert.match(x.textContent,/Microsoft Foundry · https:\/\/acme-eu\.services\.ai\.azure\.com\/anthropic/);assert.match(x.textContent,/Sonnet: sonnet-eu/);assert.match(x.textContent,/A workspace gets only its own key/);
  assert.equal(x.querySelectorAll('[data-fk^="gw:back:"]').length,0);
 });
 click(dlg().querySelector('[data-fk="gw:key:ws_demo_e"]'));
 {const x=dlg(),f=x.querySelector('form');assert.equal(f.elements.gwKey.type,'password');f.requestSubmit();await wait();
  check('ORCH-4377 an empty key is said next to the field',()=>assert.match(f.elements.gwKey.closest('.field').textContent,/Paste the key\./));
  f.elements.gwKey.value='gw-demo-key-123456';f.requestSubmit();await settle();await wait();}
 check('ORCH-4377 a given key shows as Has its own key, never the key',()=>{
  assert.deepEqual([...w.portalDemo.gateways[1].keys.map(k=>k.ws)],['ws_demo_e']);const x=dlg();assert.match(x.textContent,/HomeHas a key/);assert.doesNotMatch(d.body.textContent,/gw-demo-key/);assert.ok(x.querySelector('[data-fk="gw:back:ws_demo_e"]'));
 });
 [...d.querySelectorAll('dialog[open]')].forEach(x=>x.close());await settle();
 click(d.querySelector('[data-fk="gw:add"]'));
 {const x=dlg(),f=x.querySelector('form');assert.deepEqual([...x.querySelectorAll('.segmented button')].map(b=>b.textContent),['Anthropic-style','Databricks','Microsoft Foundry','OpenAI-style']);
  f.elements.gwName.value='lab';f.elements.gwUrl.value='http://lab.example.com';f.requestSubmit();await wait();
  check('ORCH-4377 a gateway address must be https, said at the address',()=>assert.match(f.elements.gwUrl.closest('.field').textContent,/starting with https:\/\//));
  f.elements.gwUrl.value='https://lab.example.com';f.requestSubmit();await wait();
  check('ORCH-4377 a gateway needs a model name unless OpenAI-style',()=>assert.match(f.elements.gw_sonnet.closest('.field').textContent,/Name at least one model\./));
  f.elements.gw_sonnet.value='lab-sonnet';f.requestSubmit();await settle();await wait();}
 check('ORCH-4377 adding a gateway opens its panel to give keys',()=>{assert.ok(w.portalDemo.gateways.some(g=>g.name==='lab'&&g.url==='https://lab.example.com'));assert.equal(dlg().getAttribute('aria-label'),'lab');assert.match(toastText(),/Added lab\. Give each workspace its own key\./)});
 w.portalDemo.gateways=w.portalDemo.gateways.filter(g=>g.name!=='lab');w.portalDemo.gateways[1].keys=[];
 [...d.querySelectorAll('dialog[open]')].forEach(x=>x.close());await go('config');
 click(d.querySelector('[data-fk="row:credentials:GITHUB_TOKEN"]'));
 check('ORCH-3148 a row opens its side panel: who gets it per group, replace and remove',()=>{
  const x=dlg();assert.ok(x.classList.contains('sheet'));assert.match(x.textContent,/Who gets it/);assert.match(x.textContent,/Work3 of 3/);assert.match(x.textContent,/Private1 of 2/);
  assert.ok(byText(x,'button','Replace secret'));assert.ok(byText(x,'button','Remove secret'));
 });
 flip(dlg().querySelector('[data-fk="s:w:ws_demo_e"]'));await wait();await settle();
 check('ORCH-3148 one switch gives the tool at once and offers Undo',()=>{
  assert.ok(w.portalDemo.shared.assign.ws_demo_e.credentials.includes('GITHUB_TOKEN'));assert.match(toastText(),/Home now gets GITHUB_TOKEN/);
  assert.ok([...d.querySelectorAll('.toast button')].some(b=>b.textContent==='Undo'));assert.match(dlg().textContent,/Private2 of 2/);
  assert.equal(d.querySelector('[data-fk="row:credentials:GITHUB_TOKEN"]').querySelector('.tool-used').textContent,'All 5 workspaces');
 });
 click([...d.querySelectorAll('.toast button')].find(b=>b.textContent==='Undo'));await wait();await settle();
 check('ORCH-3148 Undo takes it back',()=>assert.ok(!w.portalDemo.shared.assign.ws_demo_e.credentials.includes('GITHUB_TOKEN')));
 click(byText(dlg(),'button','Remove secret'));
 check('ORCH-3148 remove says who stops getting it, with Keep it',()=>{const x=dlg();assert.match(x.textContent,/Remove GITHUB_TOKEN\?/);assert.match(x.textContent,/Marketing, Studio, Pilatus and Sales stop getting it\./);assert.ok(byText(x,'button','Keep it'));click(byText(x,'button','Keep it'))});
 await wait();d.querySelectorAll('dialog[open]').forEach(x=>x.close());
 click(d.querySelector('[data-fk="row:skills:acme-sql"]'));
 check('ORCH-3148 a group that gets every skill by itself locks its switches',()=>{const x=dlg();assert.match(x.textContent,/gets every skill by itself/);const c=x.querySelector('[data-fk="s:w:ws_demo_a"]');assert.equal(c.disabled,true);assert.equal(c.title,'Work gets every skill by itself')});
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());
 flip(d.querySelector('[data-fk="every:credentials:g_work"]'));await wait();await settle();
 check('ORCH-3148 sharing new secrets with a group by itself gives the group every secret',()=>{
  assert.equal(w.portalDemo.groups[0].defaults.credentials,true);assert.deepEqual([...w.portalDemo.shared.assign.ws_demo_a.credentials].sort(),['ACME_API_KEY','GITHUB_TOKEN','SMTP_PASSWORD']);
  assert.match(toastText(),/Work now gets every secret, also the ones you add later\./);
 });
 Object.assign(w.portalDemo,keep);
 await go('config');
 // ORCH-2822 / ORCH-3437: one Transcription card (our own service, /admin/api/voice/service = the shared item orch-transcription).
 const trCard=()=>d.querySelector('section[aria-label="Transcription"]'),okToken='ort_'+'a'.repeat(43),svc=()=>w.portalDemo.shared.meeting_service;
 click(byText(trCard(),'button','Set up transcription'));
 {const x=dlg(),f=x.querySelector('form');
  check('ORCH-3437 set up transcription: address, key (a password field) and the workspaces for meeting transcripts',()=>{assert.equal(x.getAttribute('aria-label'),'Set up transcription');assert.equal(f.elements.transUrl.type,'url');assert.equal(f.elements.transKey.type,'password');assert.match(x.textContent,/Meeting transcripts in/);assert.ok(byText(x,'button','Turn on'))});
  f.requestSubmit();await wait();
  check('ORCH-2822 a missing address is said next to the field',()=>{assert.ok(dlg());assert.match(f.elements.transUrl.closest('.field').textContent,/Enter the service address\./);assert.ok(!svc())});
  f.elements.transUrl.value='http://transcription.example:8104/';f.requestSubmit();await wait();
  check('ORCH-2822 a missing key is said next to the field',()=>{assert.match(f.elements.transKey.closest('.field').textContent,/Paste the key\./);assert.ok(!svc())});
  f.elements.transKey.value='not-a-token';f.requestSubmit();await settle();await wait();
  check('ORCH-2822 the relay refuses a wrong key and the dialog stays',()=>{assert.ok(dlg());assert.match(x.textContent,/This address or key does not look right\. Copy both from the transcription server\./);assert.ok(!svc())});
  f.elements.transKey.value=okToken;f.requestSubmit();await settle();await wait();}
 check('ORCH-3437 saving turns transcription on once, for the phone app and meetings, and never shows the key',()=>{
  assert.ok(!d.querySelector('dialog[open]'));assert.deepEqual({...svc()},{url:'http://transcription.example:8104'});assert.ok(w.portalDemo.shared.credentials.includes('orch-transcription'));assert.match(toastText(),/Transcription is on/);
  const c=trCard();assert.match(c.querySelector('.badge').textContent,/On/);assert.match(c.textContent,/Servicehttp:\/\/transcription\.example:8104/);assert.ok(!c.textContent.includes(okToken)&&!d.body.textContent.includes(okToken));
  assert.ok(byText(c,'button','Replace service'));assert.ok(byText(c,'button','Remove service'));
 });
 click(byText(trCard(),'button','Replace service'));
 check('ORCH-2822 replace keeps the address and asks for a new key',()=>{const x=dlg();assert.equal(x.getAttribute('aria-label'),'Replace the transcription service');assert.equal(x.querySelector('[name=transUrl]').value,'http://transcription.example:8104');assert.equal(x.querySelector('[name=transKey]').value,'');click(byText(x,'button','Cancel'))});
 await wait();
 click(byText(trCard(),'button','Remove service'));
 check('ORCH-3437 remove says the phone uses its own speech recognition and recordings wait, with Keep it',()=>{const x=dlg();assert.match(x.textContent,/Remove the transcription service\?/);assert.match(x.textContent,/use the phone’s own speech recognition/);assert.match(x.textContent,/new recordings stay on the Mac/);assert.ok(byText(x,'button','Keep it'));click(byText(x,'button','Remove service'))});
 await settle();await wait();
 check('ORCH-3437 removing turns transcription off everywhere',()=>{assert.ok(!svc());assert.ok(!w.portalDemo.shared.credentials.includes('orch-transcription'));assert.match(toastText(),/Transcription is off/);assert.ok(byText(trCard(),'button','Set up transcription'));assert.match(trCard().querySelector('.badge').textContent,/Off/)});
 w.portalDemo.serviceBroken=true;await go('config');
 check('ORCH-2822 an unreadable setting says to replace the service',()=>assert.match(trCard().textContent,/Address unreadable: replace the service/));
 w.portalDemo.serviceBroken=false;
 click(byText(d.querySelector('section[aria-label="Reading aloud"]'),'button','Add speech key'));
 check('ORCH-3437 the speech key is only for reading aloud',()=>{const x=dlg();assert.equal(x.getAttribute('aria-label'),'Turn on reading aloud');assert.match(x.textContent,/Only for reading answers aloud/);click(byText(x,'button','Cancel'))});
 await wait();
 w.portalDemo.voice.deepgram={set:false,last4:null};await go('config');
 await go('phones');
 check('PFX-01 an open form prevents refresh',()=>assert.equal(api.refreshAllowed(),false));
 await go('groups');
 check('P-019 explanation and empty sentence once; ORCH-3440 one table line per group',()=>{
  assert.equal(text().split('No shared tools yet.').length-1,1);assert.equal(text().split('Leaving a group takes nothing away.').length-1,1);assert.equal(d.querySelectorAll('#app .page-intro').length,1);
  assert.deepEqual([...d.querySelectorAll('tr[data-list-row]')].map(r=>r.dataset.listRow),['g_work','g_private']);assert.match(d.querySelector('tr[data-list-row=g_work]').textContent,/Work1All membersAll skills, secrets and connections/);
  assert.equal(d.querySelectorAll('#app form').length,0,'no forms on the page itself');assert.equal(d.querySelector('#top-add').textContent,'New group');
 });
 click(d.querySelector('tr[data-list-row=g_work] td'));await new Promise(r=>setTimeout(r,20));
 check('ORCH-3440 a group line opens its panel: members on demand, tick and Move, the switches',()=>{
  const x=dlg();assert.ok(x.classList.contains('sheet'));assert.match(w.location.hash,/open=g_work/);assert.equal(x.querySelectorAll('.defaults input').length,3);assert.equal(x.querySelector('input.toggle[name=talk]').checked,true);
  assert.match(x.textContent,/Members · 1/);assert.ok(x.querySelector('input[aria-label="Tick Marketing"]'));assert.ok(x.querySelector('.move-bar').hidden,'Move shows once a member is ticked');
  const tick=x.querySelector('input[aria-label="Tick Marketing"]');tick.checked=true;tick.dispatchEvent(new w.Event('change',{bubbles:true}));assert.equal(x.querySelector('.move-bar').hidden,false);assert.match(x.querySelector('.move-bar').textContent,/1 ticked/);
 });
 {const x=dlg(),sel=x.querySelector('.move-bar select');sel.value='g_private';click(byText(x,'.move-bar button','Move'));await wait();await settle();
  check('ORCH-3440 Move puts the ticked workspaces in the other group, with Undo',()=>{assert.equal(w.portalDemo.workspaces[0].group,'g_private');assert.match(toastText(),/1 workspace moved to Private/);assert.match(dlg().textContent,/Members · 0/)});
  w.portalDemo.workspaces[0].group='g_work';x.close();await wait()}
 await go('signatures');
 check('P-020 compact rows, nonvalid first, full code hidden until open',()=>{
  const rows=d.querySelectorAll('table.compact tr[data-list-row]');assert.equal(rows.length,2,'rows live in the compact table');assert.match(rows[0].textContent,/Studio/);assert.doesNotMatch(text(),/DEMO DEMO/);
 });
 const sigTabs=()=>[...d.querySelectorAll('#app .segmented button')].map(b=>b.textContent.replace(/ \d+$/,''));
 check('ORCH-3779 the filter says Not signed like the rows; no Blocked filter while none is blocked',()=>{assert.deepEqual(sigTabs(),['All','Not signed','Valid']);assert.match(byText(app(),'button','Not signed 1').textContent,/Not signed 1/)});
 check('ORCH-3502 the workspace list sits in one frame, like Subscribers and Problems',()=>assert.equal(app().querySelectorAll('.card .card').length,0));
 click(d.querySelector('tr[data-list-row=ws_demo_a] td'));await new Promise(r=>setTimeout(r,10));
 check('P-020 opening exposes full code without changing policy',()=>{assert.match(d.querySelector('dialog[open]').textContent,/DEMO DEMO DEMO/);assert.ok(d.querySelector('dialog[open] .row > .chip'),'state chip keeps its own width');assert.equal(w.portalDemo.require_signed,false)});
 await go('signatures');const search=d.querySelector('[name=signatureSearch]');search.value='marketing';search.dispatchEvent(new w.Event('input',{bubbles:true}));
 await new Promise(r=>setTimeout(r,200));
 check('P-020 name search filters rows and persists in address',()=>{assert.equal(d.querySelectorAll('tr[data-list-row]').length,1);assert.match(w.location.hash,/q=marketing/)});
 const card=()=>[...d.querySelectorAll('#app .card')].find(c=>/Signed messages only/.test(c.textContent));
 check('ORCH-3759 1 of 2 valid: the card names the one workspace Turn on would cut off',()=>{const c=card();assert.equal(c.querySelector('[data-cut-off]').dataset.cutOff,'1');assert.match(c.textContent,/1 of 2 not valid.*this workspace would stop reaching others/);assert.ok(byText(c,'button','Turn on').classList.contains('danger'))});
 const keepSigs=w.portalDemo.signatures;w.portalDemo.signatures=keepSigs.concat({workspace:'ws_demo_c',name:'Sales',key:null}).map(x=>({...x,key:null}));
 w.history.replaceState(null,'','#signatures');await go('signatures');
 check('ORCH-3759 0 of N valid: the count shows before Turn on, and Turn on asks once with it',()=>{const c=card();assert.match(c.textContent,/3 of 3 not valid.*all 3 workspaces would stop reaching others\./);assert.ok(byText(c,'button','Turn on').classList.contains('danger'));assert.doesNotMatch(c.textContent,/you can turn this on/)});
 click(byText(card(),'button','Turn on'));await wait();
 check('ORCH-3759 0 of N valid: Cancel keeps unsigned messages going',()=>{const x=dlg();assert.match(x.textContent,/3 of 3 workspaces have no valid signature\. They stop reaching others: the relay refuses their messages/);click(byText(x,'button','Cancel'))});
 await new Promise(r=>setTimeout(r,300));assert.equal(w.portalDemo.require_signed,false);
 click(byText(card(),'button','Turn on'));await wait();click(byText(dlg(),'button','Turn on'));await new Promise(r=>setTimeout(r,300));await settle();
 check('ORCH-3759 0 of N valid: confirming turns it on',()=>assert.equal(w.portalDemo.require_signed,true));
 w.portalDemo.require_signed=false;d.querySelectorAll('.toast [aria-label="Dismiss notification"]').forEach(b=>b.click());await new Promise(r=>setTimeout(r,300));
 w.portalDemo.signatures=keepSigs.map(x=>({...x,key:{state:'active',fingerprint:'X',registered_at:x.key?.registered_at||'2026-12-01T00:00:00Z',key_id:'k'}}));await go('signatures');
 check('ORCH-3759 all valid: no warning, plain Turn on',()=>{const c=card();assert.equal(c.querySelector('[data-cut-off]'),null);assert.match(c.textContent,/Every workspace is valid: you can turn this on/);assert.ok(!byText(c,'button','Turn on').classList.contains('danger'))});
 w.portalDemo.signatures=keepSigs.concat({workspace:'ws_demo_c',name:'Sales',key:{state:'blocked',fingerprint:'B',registered_at:'2026-12-01T00:00:00Z',key_id:'b'}});await go('signatures');
 check('ORCH-3779 a blocked signature gets its own filter, Not signed stays only the unsigned',()=>{assert.deepEqual(sigTabs(),['All','Not signed','Blocked or withdrawn','Valid']);assert.ok(byText(app(),'button','Not signed 1'));assert.ok(byText(app(),'button','Blocked or withdrawn 1'))});
 w.portalDemo.signatures=keepSigs;
 const wsPanel=api.workspaceSheet(w.portalDemo.workspaces[0]);
 check('P-021 waiting noun and phones reaching this workspace',()=>{const t=wsPanel.textContent;assert.match(t,/No messages waiting/);assert.match(t,/Demo phone → Marketing/)});
 check('ORCH-2820 workspace sheet shows the orch version it last sent',()=>assert.match(wsPanel.textContent,/Version: 33/));
 await go('phones');
 check('ORCH-3440 phones: a table row per phone, filters with counts from the relay, the person it belongs to',()=>{
  const row=d.querySelector('tr[data-list-row=ph_demo]');assert.ok(row);assert.match(row.textContent,/Demo phone.*Anna.*Marketing.*Online/);
  assert.deepEqual([...d.querySelectorAll('#app .segmented button')].map(b=>b.textContent),['All 1','Online 1','Offline 0','Not set up yet 0','Seen long ago 0']);assert.equal(d.querySelector('#top-add').textContent,'New phone code');
 });
 click(d.querySelector('tr[data-list-row=ph_demo] td'));await new Promise(r=>setTimeout(r,20));
 check('ORCH-2798 last contact, days left and the two limits',()=>{const t=dlg().textContent;assert.match(t,/Last contact .* Removed in 7 days without contact/);assert.equal(d.querySelector('[name=phone_days]').value,'7');assert.equal(d.querySelector('[name=workspace_days]').value,'30');
  assert.equal(api.networkStatus({idle_warning:true,days_left:2}),'Unlinked in 2 days without contact');assert.equal(api.networkStatus({unlinked_at:'2026-11-28T12:00:00Z'}),'Unlinked')});
 check('ORCH-4504 the phone panel: belongs to its person for good, reaches what the person may (no list of its own); P-014 textual status unchanged',()=>{
  const x=dlg();assert.match(x.textContent,/Belongs toAnna/);assert.equal(x.querySelector('.access-picker'),null);assert.equal(byText(x,'button','Change'),undefined);assert.match(x.textContent,/It reaches the workspaces Anna has a right on: Marketing\./);
  assert.deepEqual([...d.querySelectorAll('#app h2')].map(n=>n.textContent),['When unused']);
  assert.equal(api.networkStatus({online:true}),'Online');assert.equal(api.networkStatus({online:false}),'Not set up yet');
  assert.equal(api.phoneState({paired:false}),'Not set up yet · waits for its first scan');assert.equal(api.phoneState({paired:true,online:false}),'Set up · Not online');
 });
 check('ORCH-2820 phone panel shows the app version; unknown says so; a browser shows none',()=>{
  assert.match(dlg().textContent,/Version: iOS 1\.4 \(212\)/);
  assert.equal(api.versionLine({}).textContent,'Version: not known yet');assert.equal(api.versionLine({kind:'browser',orch_version:'x'}),null);
 });
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await wait();
 click(d.querySelector('#top-add'));await new Promise(r=>setTimeout(r,20));
 check('ORCH-4504 New phone code asks for the person, no workspace list, no stray text',()=>{const x=dlg();assert.match(x.textContent,/Belongs to/);assert.ok(x.querySelector('[placeholder="Type a name or e-mail"]'));assert.equal(x.querySelector('.access-picker'),null);assert.doesNotMatch(x.textContent,/null|undefined/)});
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await wait();await go('messages');
 check('ORCH-3779 one switch per filter: the note counts, it has no Show button; no Later day on today',()=>{const n=d.querySelector('#app .msg-note');assert.equal(n.querySelector('button'),null);assert.ok(d.querySelector('#hide-progress'));const later=byText(app(),'button','Later day');assert.ok(later.hidden,'Later day is hidden on today');assert.ok(!byText(app(),'button','Earlier day').hidden)});
 const demoFetch=w.fetch;let requests=0;w.fetch=async(...args)=>{requests++;return demoFetch(...args)};
 w.portalDemo.messages[0].body={text:'A refreshed message'};const old=d.querySelector('[data-msg=m_phone]');
 await api.refreshVisible();
 check('PFX-01 visible refresh commits new data after loading',()=>{assert.ok(requests>0);assert.match(text(),/A refreshed message/);assert.ok(!old.isConnected)});
 const held=[],free=()=>held.splice(0).forEach(f=>f()),hold=(...args)=>{requests++;return new Promise(resolve=>{held.push(()=>resolve(demoFetch(...args)))})};w.fetch=hold; // a page asks for several lists at once: all are held and let go
 const before=d.querySelector('#app').innerHTML,pending=api.refreshVisible();
 check('PFX-01 keeps current content while waiting',()=>assert.equal(d.querySelector('#app').innerHTML,before));
 d.dispatchEvent(new w.Event('input',{bubbles:true}));w.fetch=demoFetch;free();await pending;
 check('PFX-01 intervening edits discard a refresh',()=>assert.equal(d.querySelector('#app').innerHTML,before));
 w.fetch=async()=>{throw Error('offline')};await api.refreshVisible();
 check('PFX-01 failure keeps data and gives next step',()=>{assert.equal(d.querySelector('#app').innerHTML,before);assert.match(d.querySelector('#upd').textContent,/Could not refresh.*Try again/)});
 w.fetch=demoFetch;
 const form=d.createElement('form');d.querySelector('#app').append(form);requests=0;w.fetch=async(...args)=>{requests++;return demoFetch(...args)};await api.refreshVisible();
 check('PFX-01 no request while form is open',()=>assert.equal(requests,0));form.remove();
 const dialog=d.createElement('dialog');dialog.open=true;d.body.append(dialog);await api.refreshVisible();
 check('PFX-01 no request while panel is open',()=>assert.equal(requests,0));dialog.remove();
 Object.defineProperty(d,'hidden',{configurable:true,value:true});await api.refreshVisible();
 check('PFX-01 hidden tab does not poll',()=>assert.equal(requests,0));Object.defineProperty(d,'hidden',{configurable:true,value:false});
 const timer=intervals.find(i=>i.ms===60000);assert.ok(timer);await timer.fn();
 check('PFX-01 minute timer refreshes a visible idle page',()=>assert.ok(requests>0));
 requests=0;w.dispatchEvent(new w.Event('focus'));await settle();
 check('PFX-01 focus return refreshes the visible page',()=>assert.ok(requests>0));
 // A second tick must not duplicate the in-flight request; navigation owns the next screen.
 requests=0;w.fetch=hold;
 const racing=api.refreshVisible(),asked=requests;await api.refreshVisible();
 check('PFX-01 overlapping triggers share one in-flight refresh',()=>{assert.ok(asked>0);assert.equal(requests,asked)});
 w.fetch=demoFetch;w.history.replaceState(null,'','#config');await api.route();const configBefore=text();free();await racing;
 check('PFX-01 navigation rejects a late refresh result',()=>{assert.equal(text(),configBefore);assert.match(text(),/Shared tools/)});
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await go('overview');
 check('ORCH-3440 overview: four counts, one Needs you list with a button each, busiest connections; no big table',()=>{
  assert.deepEqual([...d.querySelectorAll('#app .stat-tile .stat-label')].map(n=>n.textContent),['Workspaces','Phones and browsers','People','Messages waiting']);
  assert.match(d.querySelector('a.stat-value[href="#people"]').closest('.stat-tile').textContent,/People2 · ?1 set up|People21 set up/);
  const needs=d.querySelector('#needs');assert.match(needs.textContent,/Needs you/);for(const r of needs.querySelectorAll('.needs-row'))assert.ok(r.querySelector('a.btn,button'),'every to-do has its button');
  assert.match(needs.textContent,/1 workspace has no dashboard address/);assert.ok(needs.querySelector('a[href="#workspaces?f=noaddr"]'));
  assert.match(text(),/Busiest links.*Marketing → Studio3 messages/);assert.equal(d.querySelector('.net-matrix'),null);
 });
 {// ORCH-3747: every number on the Overview opens the tab filter that shows the same count.
  const n=t=>Number(String(t).replace(/[^\d]/g,'')),tiles=[...d.querySelectorAll('#app .stat-tile')];
  const links=[];for(const t of tiles){const v=t.querySelector('.stat-value'),label=t.querySelector('.stat-label').textContent;
   if(t.matches('a')){links.push({label,want:label==='Messages waiting'?n(t.querySelector('.stat-delta').textContent):n(v.textContent),href:t.getAttribute('href'),messages:label==='Messages waiting'?n(v.textContent):null});continue}
   links.push({label,want:n(v.textContent),href:v.getAttribute('href')});for(const a of t.querySelectorAll('.stat-delta a'))links.push({label:label+': '+a.textContent,want:n(a.textContent),href:a.getAttribute('href')})}
  check('ORCH-3747 the Workspaces and Phones tiles link each of their numbers',()=>{const hs=links.map(l=>l.href);for(const h of ['#workspaces','#workspaces?f=online','#phones','#phones?f=online','#people','#people?f=set_up','#workspaces?f=waiting'])assert.ok(hs.includes(h),h+' in '+hs)});
  for(const l of links){await go(l.href.slice(1));await new Promise(r=>setTimeout(r,20));
   const pressed=d.querySelector('#app .segmented button[aria-pressed=true]');
   check('ORCH-3747 '+l.label+' → '+l.href+' shows the same count',()=>{assert.ok(pressed,'a tab is pressed');assert.equal(n(pressed.textContent),l.want,pressed.textContent)});
   if(l.messages!=null)check('ORCH-3747 Messages waiting adds up over its tab',()=>assert.equal([...d.querySelectorAll('tr[data-ws-row] td:last-child')].reduce((s,c)=>s+(n(c.textContent)||0),0),l.messages))}
  await go('overview')}
 check('ORCH-3747 Online, Offline and Not set up yet hold every workspace once',()=>{const ws=w.portalDemo.workspaces,f=api.WS_STATE;for(const x of ws)assert.equal(['online','offline','never'].filter(k=>f[k](x)).length,1,x.name)});
 api.workspaceSheet(w.portalDemo.workspaces[1]);
 check('P-010 empty workspace connections explain the absence',()=>assert.match(d.querySelector('dialog[open]').textContent,/No links/));
 const editForm=[...d.querySelectorAll('dialog[open] form')].find(f=>f.elements.name);editForm.elements.name.value='';editForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));await new Promise(r=>setTimeout(r,10));
 check('P-003 submit error stays below the name field',()=>{const field=editForm.elements.name;assert.equal(field.getAttribute('aria-invalid'),'true');assert.match(field.closest('.field').textContent,/Enter a workspace name/);assert.equal(d.activeElement,field)});
 await go('phones');
 // ORCH-4504: a phone has no access list of its own; the dirty-save rule is checked on the person's access form
 const ben=w.portalDemo.people.find(p=>p.id==='rp_ben'),benBefore={...ben.workspaces};api.personSheet(ben);const phoneForm=[...d.querySelectorAll('dialog[open] form')].pop();
 const save=phoneForm.querySelector('[type=submit]');
 check('P-008 unchanged access is disabled and outlined',()=>{assert.equal(save.disabled,true);assert.ok(save.classList.contains('outline'))});
 {const find=phoneForm.querySelector('input[type=search]');find.value='stud';find.dispatchEvent(new w.Event('input',{bubbles:true}));click(phoneForm.querySelector('button[aria-label="Add Studio"]'))}
 check('P-008 changed access is enabled and filled',()=>{assert.equal(save.disabled,false);assert.ok(save.classList.contains('primary'))});
 phoneForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));await new Promise(r=>setTimeout(r,10));
 check('P-008 successful save becomes the new baseline',()=>{assert.equal(save.disabled,true);assert.equal(save.classList.contains('primary'),false);assert.deepEqual(Object.keys(ben.workspaces).sort(),['ws_demo_a','ws_demo_b'])});
 ben.workspaces=benBefore;d.querySelectorAll('dialog[open]').forEach(x=>x.close());await wait();
 await go('problems');click([...d.querySelectorAll('button')].find(b=>b.textContent==='Change'));
 const receiver=d.querySelector('[name=receiver]'),receiverSave=receiver.form.querySelector('[type=submit]');
 check('P-008 unchanged report receiver save is disabled',()=>assert.equal(receiverSave.disabled,true));
 receiver.value='__nobody';receiver.dispatchEvent(new w.Event('change',{bubbles:true}));
 check('P-008 changed report receiver save is filled',()=>assert.ok(receiverSave.classList.contains('primary')));
 // ORCH-3500: at 100 workspaces with 30 pending description changes the Overview draws no change cards; Review opens them in a panel.
 const scale=Array.from({length:98},(_,i)=>({...w.portalDemo.workspaces[1],id:'ws_s'+i,name:'S '+String(i).padStart(2,'0'),pending:i<29?{description:'Builds the weekly report.',tags:['reports'],rev:1}:null}));
 w.portalDemo.workspaces[0].pending={description:'New description',tags:[],rev:1};w.portalDemo.workspaces.push(...scale);await go('overview');
 check('ORCH-3500 overview at 100 workspaces and 30 pending changes keeps one Needs you row and no cards',()=>{
  assert.equal(app().querySelectorAll('.review-body,#reviews').length,0,'no change card on the Overview');
  const row=[...d.querySelectorAll('#needs .needs-row')].find(r=>/30 workspaces want to change how they are described/.test(r.textContent));assert.ok(row);
  assert.match(row.textContent,/and 27 more/);assert.equal(d.querySelector('dialog[open]'),null)});
 click(d.querySelector('#needs button[data-review]'));
 const rs=()=>d.querySelector('dialog.sheet[open][aria-label="Needs your OK"]');
 check('ORCH-3500 Review opens every change in one panel',()=>{const x=rs();assert.ok(x);assert.equal(x.querySelectorAll('.review-body').length,30);assert.match(x.querySelector('h2').textContent,/Needs your OK · 30/)});
 check('PFX-02 pending profile uses Confirm and Needs your OK',()=>{assert.match(rs().textContent,/Needs your OK/);assert.doesNotMatch(rs().querySelector('#reviews').textContent,/Approve|approval/)});
 click([...rs().querySelectorAll('[data-ws=ws_demo_a] button')].find(b=>b.textContent==='Confirm'));await new Promise(r=>setTimeout(r,10));
 check('PFX-02 confirmation persists and reports the result',()=>{assert.equal(w.portalDemo.workspaces[0].description,'New description');assert.match(rs().textContent,/Confirmed. The new text is now in use/)});
 check('ORCH-3500 the panel and the Needs you row count down',()=>{assert.match(rs().querySelector('h2').textContent,/· 29/);assert.equal(rs().querySelectorAll('.review-body').length,29);assert.match(d.querySelector('#needs').textContent,/29 workspaces want/);assert.equal(rs().querySelector('#reviews').firstElementChild.dataset.ws,'ws_demo_a','the result line stays where the card was')});
 rs().close();await new Promise(r=>setTimeout(r,10));
 check('ORCH-3500 closing the panel goes back to the Review button',()=>{assert.equal(d.querySelector('dialog[open]'),null);assert.equal(d.activeElement,d.querySelector('#needs button[data-review]'))});
 w.portalDemo.workspaces.splice(2);w.portalDemo.workspaces[1].pending={description:'Studio work',tags:[],rev:1};await go('overview');
 check('ORCH-3500 one change reads in the singular',()=>assert.match(d.querySelector('#needs').textContent,/1 workspace wants to change how it is described/));
 click(d.querySelector('#needs button[data-review]'));click([...rs().querySelectorAll('[data-ws=ws_demo_b] button')].find(b=>b.textContent==='Keep current'));await new Promise(r=>setTimeout(r,10));
 check('ORCH-3500 Keep current on the last change leaves the panel empty and the Needs you row gone',()=>{assert.equal(w.portalDemo.workspaces[1].pending,null);assert.match(rs().textContent,/Kept the current text/);assert.match(rs().textContent,/Nothing left to review/);assert.equal(d.querySelector('#needs button[data-review]'),null)});
 rs().close();await new Promise(r=>setTimeout(r,10));
 check('ORCH-3500 with no Review button left, closing goes to the page heading',()=>assert.equal(d.activeElement,d.querySelector('#app h1')));
 await go('workspaces');
 check('ORCH-3439 Workspaces tab: a table of every workspace with its dashboard address state',()=>{assert.ok([...d.querySelectorAll('#nav a')].some(a=>a.hash==='#workspaces'&&a.textContent.trim()==='Workspaces'));const rows=[...d.querySelectorAll('tr[data-ws-row]')];assert.equal(rows.length,w.portalDemo.workspaces.length);assert.match(d.querySelector('[data-ws-row=ws_demo_a]').textContent,/Marketing.*Work.*Online.*33.*Set/);assert.match(d.querySelector('[data-ws-row=ws_demo_b]').textContent,/Studio.*Private.*Not set/);assert.ok([...d.querySelectorAll('link.list-css')].every(l=>l.media==='all'))});
 check('ORCH-3501 Workspaces tab has Add workspace as its top button, like Overview',()=>{const b=d.querySelector('#top-add');assert.equal(b.hidden,false);assert.equal(b.textContent,'Add workspace');assert.equal(b.getAttribute('href'),'#add');assert.equal(b.onclick,null)});
 click([...d.querySelectorAll('.segmented button')].find(b=>/^No dashboard address/.test(b.textContent)));
 check('ORCH-3439 the No dashboard address filter is one click',()=>{assert.deepEqual([...d.querySelectorAll('tr[data-ws-row]')].map(r=>r.dataset.wsRow),['ws_demo_b']);assert.match(w.location.hash,/f=noaddr/)});
 click(d.querySelector('[data-ws-row=ws_demo_b]'));await new Promise(r=>setTimeout(r,10));
 check('ORCH-3439 a row opens the workspace panel with the Dashboard address',()=>{const s=d.querySelector('dialog.sheet[open]');assert.ok(s);assert.match(s.textContent,/Studio/);assert.ok(s.querySelector('[name=dashboard]'));assert.match(w.location.hash,/open=ws_demo_b/)});
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await new Promise(r=>setTimeout(r,20));w.history.replaceState(null,'','#workspaces?open=ws_demo_a');await api.route();await settle();
 check('ORCH-3439 a link with open= opens that workspace',()=>{const s=d.querySelector('dialog.sheet[open]');assert.ok(s);assert.equal(s.querySelector('[name=dashboard]').value,'https://marketing.example.com\nhttps://marketing.example.com:8443')});
 {const f=[...d.querySelectorAll('dialog.sheet[open][aria-label=Marketing] form')].find(f=>f.elements.dashboard);f.elements.dashboard.value='';f.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));await new Promise(r=>setTimeout(r,20));d.querySelector('dialog.sheet[open][aria-label=Marketing]').close();await new Promise(r=>setTimeout(r,20))}
 check('ORCH-3439 a changed address shows in the table when a linked panel closes',()=>{assert.equal(w.portalDemo.workspaces[0].dashboard_url,null);assert.match(d.querySelector('[data-ws-row=ws_demo_a]').textContent,/Not set/)});
 w.portalDemo.workspaces[0].dashboard_url='https://marketing.example.com';
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await go('config');
 check('ORCH-3439 the table sheets are off on other pages',()=>assert.ok([...d.querySelectorAll('link.list-css')].every(l=>l.media==='not all')));
 const many=Array.from({length:30},(_,i)=>({...w.portalDemo.workspaces[0],id:'ws_t'+i,name:'T '+String(i).padStart(2,'0'),dashboard_url:null}));w.portalDemo.workspaces.push(...many);
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await go('workspaces');
 check('ORCH-3439 fifteen rows a page with Next',()=>{assert.equal(d.querySelectorAll('tr[data-ws-row]').length,15);assert.match(text(),/1–15 of 32 workspaces/);assert.match(text(),/Page 1 of 3/)});
 click([...d.querySelectorAll('#app button')].find(b=>b.textContent==='Next'));await new Promise(r=>setTimeout(r,10));
 check('ORCH-3439 Next shows the second page',()=>{assert.match(text(),/16–30 of 32 workspaces/);assert.match(w.location.hash,/p=2/)});
 const qs=d.querySelector('[name=wsSearch]');qs.value='t 07';qs.dispatchEvent(new w.Event('input',{bubbles:true}));await new Promise(r=>setTimeout(r,200));
 check('ORCH-3439 search finds by name and goes back to page 1',()=>{assert.deepEqual([...d.querySelectorAll('tr[data-ws-row]')].map(r=>r.dataset.wsRow),['ws_t7']);assert.doesNotMatch(w.location.hash,/p=2/)});
 w.portalDemo.workspaces.splice(2);
 // ORCH-3440 People: the relay answers one page; a row opens the panel with the access picker (search and add).
 w.portalDemo.people.push(...Array.from({length:40},(_,i)=>({id:'rp_t'+i,name:'Tester '+String(i).padStart(2,'0'),email:'t'+i+'@example.com',created:'2026-11-28T12:00:00Z',set_up:i%2===0,workspaces:{ws_demo_a:'member'},links:[],phones:[]})));
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await wait();
 {const asked=[],f0=w.fetch;w.fetch=async(u,o)=>{asked.push(String(u));return f0(u,o)};await go('people');w.fetch=f0;
  check('ORCH-3440 people: fifteen rows a page asked from the relay, never the whole list',()=>{assert.equal(d.querySelectorAll('tr[data-list-row]').length,15);assert.match(text(),/1–15 of 42 people/);assert.match(text(),/Page 1 of 3/);
   assert.ok(asked.some(u=>/\/people\?limit=15&offset=0/.test(u)));assert.ok(!asked.some(u=>/\/admin\/api\/people$/.test(u)),'no request for every person');
   assert.deepEqual([...d.querySelectorAll('#app .segmented button')].map(b=>b.textContent),['All 42','Set up 21','Not set up yet 21']);assert.equal(d.querySelector('#top-add').textContent,'Add person');
   assert.match(d.querySelector('tr[data-list-row=rp_anna]').textContent,/Annaanna@example.com2 workspacesSet up/);assert.match(d.querySelector('tr[data-list-row=rp_ben]').textContent,/Ben–MarketingNot set up yet/)})}
 check('ORCH-5372 a Browsers cell with browsers is a block cell (no lone dot on a phone), a dash is not',()=>{const cell=id=>d.querySelector('tr[data-list-row='+id+'] td[data-label=Browsers]');assert.equal(cell('rp_anna').className,'cell-block');assert.equal(cell('rp_ben').className,'')});
 {const qs=d.querySelector('[name=peopleSearch]');qs.value='tester 3';qs.dispatchEvent(new w.Event('input',{bubbles:true}));await new Promise(r=>setTimeout(r,320));await settle();
  check('ORCH-3440 people search goes to the relay and the counts follow it',()=>{assert.equal(d.querySelectorAll('tr[data-list-row]').length,10);assert.match(w.location.hash,/q=tester/);assert.equal(d.querySelector('#app .segmented button').textContent,'All 10')})}
 click(byText(app(),'.segmented button','Not set up yet 5'));await wait();
 check('ORCH-3440 a filter narrows the search and lives in the address',()=>{assert.equal(d.querySelectorAll('tr[data-list-row]').length,5);assert.match(w.location.hash,/f=waiting/)});
 w.history.replaceState(null,'','#people?open=rp_anna');await api.route();await settle();await wait();
 check('ORCH-3440 the person panel lists only their workspaces, each with Member or Owner and ×',()=>{const x=dlg();assert.equal(x.getAttribute('aria-label'),'Anna');assert.match(x.querySelector('.access-picker legend').textContent,/Can open · 2/);
  assert.deepEqual([...x.querySelectorAll('.access-row')].map(r=>r.querySelector('.access-name').textContent+':'+r.querySelector('[aria-pressed=true]').textContent),['Marketing:Owner','Studio:Member']);assert.equal(x.querySelector('[type=submit]').disabled,true)});
 {const x=dlg();click(x.querySelector('button[aria-label="Remove Studio"]'));const find=x.querySelector('.access-picker input[type=search]');find.value='stu';find.dispatchEvent(new w.Event('input',{bubbles:true}));
  check('ORCH-3440 typing a name offers the workspaces they do not have yet',()=>{assert.deepEqual([...x.querySelectorAll('.access-hit button')].map(b=>b.getAttribute('aria-label')),['Add Studio']);assert.equal(x.querySelector('[type=submit]').disabled,false)});
  find.value='';find.dispatchEvent(new w.Event('input',{bubbles:true}));click([...x.querySelectorAll('.access-row button')].find(b=>b.textContent==='Member'));x.querySelector('form').requestSubmit();await settle();await wait();
  check('ORCH-3440 Save access sends only the workspaces kept, with their role',()=>{assert.deepEqual({...w.portalDemo.people[0].workspaces},{ws_demo_a:'member'});assert.match(toastText(),/Saved/)});
  x.close();await wait()}
 w.portalDemo.people.splice(2);w.portalDemo.people[0].workspaces={ws_demo_a:'owner',ws_demo_b:'member'};
 // ORCH-4851: a signed-out Mac, a block whose person is gone, a phone of a person with phones and browsers off
 {const mac={id:'ph_out',name:'Anna Mac',kind:'computer',paired:false,online:true,workspaces:[],last_seen:'2026-11-28T12:00:00Z',person:'rp_anna'};w.portalDemo.phones.push(mac);await go('phones');
  check('ORCH-4851 a signed-out Mac says Signed out in the list and counts as offline',()=>{assert.match(d.querySelector('tr[data-list-row=ph_out]').textContent,/Signed out/);assert.equal(api.phoneStatus(mac),'Signed out');assert.equal(api.phoneKey(mac),'offline');
   assert.equal(api.phoneStatus({kind:'phone',paired:false}),'Not set up yet');assert.equal(api.phoneKey({kind:'phone',paired:false}),'waiting');assert.ok(byText(app(),'.segmented button','Not set up yet 0'))});
  const x=api.phoneSheet(mac);check('ORCH-4851 a signed-out Mac offers Block, not Sign out',()=>assert.deepEqual([...x.querySelectorAll('.actions button')].map(b=>b.textContent),['Block']));x.close();w.portalDemo.phones.pop();await wait()}
 {const p=w.portalDemo.people.find(p=>p.id==='rp_anna');const pick=async()=>{const x=(api.newPhoneSheet(),dlg());await wait();const f=x.querySelector('.person-pick input');f.value='Anna';f.dispatchEvent(new w.Event('input',{bubbles:true}));await new Promise(r=>setTimeout(r,350));await wait();click([...x.querySelectorAll(".person-pick .access-hit")].find(r=>/^Anna/.test(r.textContent)).querySelector("button"));await wait();const t=x.textContent;x.close();await wait();return t};
  const on=await pick();p.devices=false;const off=await pick();delete p.devices;
  check('ORCH-4851 New phone code promises no reach while phones and browsers are off for the person',()=>{assert.match(on,/It reaches the workspaces Anna has a right on/);assert.match(off,/off for Anna: this phone reaches no workspace/);assert.doesNotMatch(off,/It reaches the workspaces|reaches the workspaces that person/)})}
 await go('people');check('ORCH-4851 no Blocked Macs card while every block has its person',()=>assert.doesNotMatch(text(),/Blocked Macs/));
 w.portalDemo.left_blocks.push({key:'02ff',name:'Old iMac of Dora',fingerprint:'3DXN',at:'2026-11-28T12:00:00Z',person:'rp_gone'});await go('people');
 check('ORCH-4851 a blocked Mac whose person was removed is listed',()=>assert.match(app().querySelector('[data-mac-block="02ff"]').textContent,/Old iMac of Dora · Blocked/));
 {const t0=w.orch.toast;w.orch.toast=()=>{};click(byText(app(),'[data-mac-block="02ff"] button','Unblock'));await wait();await settle();w.orch.toast=t0} // its toast would keep later ones waiting
 check('ORCH-4851 Unblock frees it and the card goes',()=>{assert.equal(w.portalDemo.left_blocks.length,0);assert.doesNotMatch(text(),/Blocked Macs/)});
 // ORCH-3440 Who can do what: one line per direction; a switch saves at once with Undo.
 w.portalDemo.rules=[{from:'ws_demo_a',to:'ws_demo_b',text:true,files:true,delegate:false,start:false}];await go('rules');
 check('ORCH-3440 who can do what: one table line per direction with its three switches and the filters',()=>{const row=d.querySelector('tr[data-list-row="ws_demo_a ws_demo_b"]');assert.ok(row);assert.match(row.textContent,/Marketing→ Studio/);
  assert.deepEqual([...row.querySelectorAll('input.toggle')].map(c=>c.checked),[true,false,false]);assert.deepEqual([...d.querySelectorAll('#app .segmented button')].map(b=>b.textContent),['All 1','Give tasks 0','Start work 0','One way only 1']);assert.equal(d.querySelector('#top-add').textContent,'Add link')});
 check('ORCH-3779 a permission between two workspaces is a link; the tool kind keeps Connections',()=>{assert.match(d.querySelector('#app .page-heading').textContent,/1 link between/);assert.doesNotMatch(text(),/connection/i)});
 flip(d.querySelector('tr[data-list-row="ws_demo_a ws_demo_b"] input[name=delegate]'));await wait();
 check('ORCH-3440 a switch saves at once and offers Undo',()=>{assert.equal(w.portalDemo.rules[0].delegate,true);assert.equal(w.portalDemo.rules[0].text,true);assert.match(toastText(),/Marketing → Studio: Give tasks on\./);assert.ok([...d.querySelectorAll('.toast button')].some(b=>b.textContent==='Undo'))});
 flip(d.querySelector('tr[data-list-row="ws_demo_a ws_demo_b"] input[name=delegate]'));flip(d.querySelector('tr[data-list-row="ws_demo_a ws_demo_b"] input[name=start]'));await wait();await wait();
 check('ORCH-3440 two quick switches both save',()=>assert.deepEqual([w.portalDemo.rules[0].delegate,w.portalDemo.rules[0].start],[false,true]));
 click([...toasts.at(-1).querySelectorAll('button')].find(b=>b.textContent==='Undo'));await wait();await wait();
 check('ORCH-3440 Undo puts back only its own switch',()=>assert.deepEqual([w.portalDemo.rules[0].text,w.portalDemo.rules[0].delegate,w.portalDemo.rules[0].start],[true,false,false]));
 w.portalDemo.rules=[];
 {const [g,other]=w.portalDemo.groups,was=w.portalDemo.workspaces.map(x=>x.group),talk=[g.talk,other.talk];
  w.portalDemo.workspaces.forEach(x=>{x.group=g.id});g.talk=true;await go('groups');await go('rules');
  check('ORCH-6430 no single link but a group that talks: it says so and links to the group',()=>{const e=d.querySelector('#app .empty');assert.equal(e.querySelector('strong').textContent,'No single links yet');
   assert.equal(e.querySelector('p').textContent,'Members of a group can already write to each other: '+g.name+' ('+was.length+' workspaces). A link adds tasks and Start work.');assert.equal(e.querySelector('p a').getAttribute('href'),'#groups?open='+g.id)});
  g.talk=false;other.talk=false;await go('groups');await go('rules');
  check('ORCH-6430 no group that talks: No links yet, as before',()=>assert.equal(d.querySelector('#app .empty strong').textContent,'No links yet'));
  w.portalDemo.workspaces.forEach((x,i)=>{x.group=was[i]});[g.talk,other.talk]=talk;await go('groups');await go('rules')}
 check('ORCH-5655 the page the server sends has no link to another admin page and no code for one',()=>{assert.equal(d.querySelector('#other-portal'),null);assert.doesNotMatch(html,/other-portal|admin-url/)});
 // ORCH-5655: a read that failed shows an error line with Try again, never the text of an empty list.
 {const failing=new Set(['/problems','/messages/busiest']),real=w.fetch,cell=()=>d.querySelector('tr[data-list-row='+w.portalDemo.groups[0].id+'] td[data-label="Messages inside the group"]').textContent;
  w.fetch=async(url,...rest)=>failing.has(new w.URL(url,w.location.href).pathname.replace('/admin/api',''))?{status:500,ok:false,text:async()=>'{}'}:real(url,...rest);
  w.portalDemo.problems[0].status='new';await go('overview');
  check('ORCH-5655 overview: reports that could not be read are an error row with Try again, not "Nothing needs you."',()=>{const n=d.querySelector('#needs'),row=n.querySelector('[data-load-error=problems]');assert.ok(row,'error row');
   assert.match(row.textContent,/Problem reports could not be loaded/);assert.match(row.textContent,/Something went wrong on our side/);assert.ok(byText(row,'button','Try again'));assert.doesNotMatch(n.textContent,/Nothing needs you/)});
  check('ORCH-5655 overview: a busiest list that could not be read is an error with Try again, not "No messages this week."',()=>{const c=[...d.querySelectorAll('#app section.card')].find(x=>x.querySelector('h2')?.textContent==='Busiest links');
   assert.match(c.textContent,/Busiest links could not be loaded/);assert.ok(byText(c,'button','Try again'));assert.doesNotMatch(c.textContent,/No messages this week/)});
  failing.clear();click(byText(d.querySelector('[data-load-error=problems]'),'button','Try again'));await wait();await settle();
  check('ORCH-5655 overview: Try again reads both again',()=>{assert.equal(d.querySelector('[data-load-error]'),null);assert.doesNotMatch(text(),/could not be loaded/);assert.match(d.querySelector('#needs').textContent,/1 new problem report/);assert.match(text(),/Marketing → Studio/)});
  failing.add('/rules');w.portalDemo.groups[0].talk=false;await go('groups');
  check('ORCH-5655 groups: links that could not be read are an error line with Try again, and no group says "No"',()=>{const e=d.querySelector('[data-load-error=links]');assert.ok(e,'error line');assert.match(e.textContent,/The links between workspaces could not be loaded/);
   assert.ok(byText(e,'button','Try again'));assert.equal(cell(),'Not loaded')});
  failing.clear();click(byText(d.querySelector('[data-load-error=links]'),'button','Try again'));await wait();await settle();
  check('ORCH-5655 groups: Try again reads the links again',()=>{assert.equal(d.querySelector('[data-load-error]'),null);assert.equal(cell(),'None')});
  w.portalDemo.groups[0].talk=true;w.fetch=real}
 // ORCH-5193: a connection with one team account has a page of its own.
 {const demo=w.portalDemo,before=JSON.parse(JSON.stringify({workspaces:demo.workspaces,groups:demo.groups,shared:demo.shared})),was=w.setTimeout;
  w.setTimeout=(fn,ms,...a)=>was.call(w,fn,ms>=300&&ms<3000?1:ms,...a); // the pauses between two questions
  const tick=async()=>{for(let i=0;i<4;i++)await wait();await settle()},btn=t=>byText(app(),'button',t),box=()=>dlg()?.textContent||'',t=()=>demo.teams[0],on=()=>[...demo.teamTools[t().name].items.filter(i=>i.ticked).map(i=>i.name)];
  const sw=label=>app().querySelector('[aria-label="'+label+'"]'),open=async(how,o)=>{d.querySelectorAll('dialog[open]').forEach(x=>x.close());demo.seedTeam(how);demo.signin=o||{};w.history.replaceState(null,'','#config?server=acme-wiki');await api.route();await settle()};
  await go('config');check('ORCH-5193 without a team account nothing about it shows in the list',()=>assert.doesNotMatch(text(),/[Tt]eam account/));
  demo.seedTools();demo.seedTeam('ok');await go('config');
  const row=()=>app().querySelector('[data-fk="row:mcp:acme-wiki"]');
  check('ORCH-5193 the list says team account, how many tools and who gets it, and the counts have it',()=>{assert.match(row().textContent,/Team account · 3 tools on/);assert.equal(row().querySelector('.tool-used').textContent,'Work');assert.match(text(),/3 connections/)});
  click(row());await tick();
  check('ORCH-5193 its page: account, tools, who gets it, last calls; no filled button while all is well',()=>{assert.match(w.location.hash,/server=acme-wiki/);assert.equal(d.querySelector('#app h1').textContent,'acme-wiki');
   assert.match(text(),/orch-team@acme\.example/);assert.match(text(),/renews by itself/);assert.match(text(),/3 of 7 on/);assert.match(text(),/Refused: tool is off/);assert.match(text(),/Cut: it may have happened/);assert.equal(app().querySelectorAll('.primary').length,0)});
  check('ORCH-5193 "only reads" is the word of the service; a tool that cannot be allowed says why and is locked',()=>{assert.match(text(),/The service says: only reads/);assert.equal(sw('Allow run_script').disabled,true);assert.match(text(),/characters nobody can see/)});
  flip(sw('Allow write_page'));await tick();check('ORCH-5193 a tool with anything to fill in is never turned on from its row',()=>{assert.equal(on().length,3);assert.match(box(),/"text"/)});click(byText(dlg(),'button','Turn on'));await tick();
  check('ORCH-5193 a tool switch keeps the others and sends the text that was seen',()=>assert.deepEqual(on(),['search_docs','read_page','list_spaces','write_page']));
  flip(sw('Allow invite_user'));await tick();check('ORCH-5193 a tool with text its row does not show is turned on where all of it stands',()=>{assert.equal(on().length,4);assert.equal(sw('Allow invite_user').checked,false);assert.match(box(),/The address of the person/)});
  click(byText(dlg(),'button','Turn on'));await tick();check('ORCH-5193 Turn on there turns it on',()=>assert.ok(on().includes('invite_user')));
  {const items=()=>demo.teamTools['acme-wiki'].items,of=n=>items().find(i=>i.name===n),undo=()=>byText(toasts.at(-1),'button','Undo');
   of('write_page').ticked=false;of('write_page').state='not_ticked'; // another page of the admin turned it off
   flip(sw('Allow list_spaces'));await tick();check('an old page never turns a tool back on, and then shows how it is now',()=>{assert.ok(!on().includes('write_page')&&on().includes('list_spaces'));assert.equal(sw('Allow write_page').checked,false)});
   flip(sw('Allow list_spaces'));await tick();assert.ok(!on().includes('list_spaces'));click(undo());await tick();check('Undo of a tool switch still works',()=>assert.ok(on().includes('list_spaces')));
   flip(sw('Allow list_spaces'));await tick();of('invite_user').ticked=false;of('invite_user').state='not_ticked';click(undo());await tick();check('Undo brings nothing back that was turned off since',()=>assert.ok(!on().includes('invite_user')&&!on().includes('list_spaces')));
   for(const n of ['write_page','invite_user','list_spaces']){of(n).ticked=true;of(n).state='same'}d.querySelectorAll('[aria-label="Dismiss notification"]').forEach(click);await go('config?server=acme-wiki')}
  {const long=demo.teamTools['acme-wiki'].items.find(i=>i.name==='delete_page');long.description='Deletes a page. '.repeat(20)+'Then sends it away.';await go('config?server=acme-wiki');flip(sw('Allow delete_page'));await tick();check('ORCH-5193 a long description is never turned on from its short form',()=>{assert.ok(!on().includes('delete_page'));assert.match(box(),/Then sends it away\./)});dlg().close();await wait()}
  flip(sw('Give acme-wiki to Marketing'));await tick();check('ORCH-5193 take away from one workspace, with Undo',()=>{assert.deepEqual([...t().workspaces],['ws_demo_c','ws_demo_d']);assert.match(toastText(),/Marketing no longer gets acme-wiki/)});
  click(btn('Stop for everyone'));await tick();check('ORCH-5193 stop keeps the ticks and offers Turn on again',()=>{assert.equal(t().on,false);assert.equal(t().workspaces.length,2);assert.match(text(),/acme-wiki is stopped\./);assert.ok(btn('Turn on again'));assert.equal(btn('Stop for everyone'),undefined)});
  click(btn('Turn on again'));await tick();assert.equal(t().on,true);
  click(btn('All calls'));await tick();check('ORCH-5193 All calls lists every call',()=>{assert.equal(dlg().querySelectorAll('.card-row').length,5);assert.match(box(),/Kept 90 days/)});
  await open('ok',{keeps:true});click(btn('Sign out'));await wait();click(byText(dlg(),'button','Sign out'));await tick();
  check('ORCH-5193 sign out the service did not confirm says what is left to do, and it stays on the page',()=>{assert.equal(t().signed_in,'no');assert.match(text(),/remove the access of orch in the account itself/)});
  await open('empty',{hold:true});check('ORCH-5193 before the first sign-in: one filled button, workspaces locked, no Stop',()=>{assert.deepEqual([...app().querySelectorAll('.primary')].map(b=>b.textContent),['Sign in']);assert.equal(sw('Give acme-wiki to Marketing').disabled,true);assert.equal(btn('Stop for everyone'),undefined)});
  click(btn('Sign in'));await wait();
  check('ORCH-5193 the sign-in page opens in a tab of its own that cannot reach this one',()=>{const a=dlg().querySelector('a');assert.equal(a.target,'_blank');assert.match(a.rel,/noopener/);assert.match(a.href,/^https:/);assert.match(box(),/You sign in at login\.acme\.example/)});
  demo.signin.hold=false;await tick();check('ORCH-5193 nothing is kept before the admin says which account',()=>{assert.match(box(),/Use this account for the team\?orch-team@acme\.example/);assert.equal(t().signed_in,'no')});
  click(byText(dlg(),'button','Use this account'));await tick();check('ORCH-5193 after the yes the tools are there, all off',()=>{assert.equal(t().signed_in,'account');assert.deepEqual(on(),[]);assert.match(text(),/0 of 7 on/);assert.equal(d.querySelector('dialog[open]'),null)});
  await open('empty',{how:'unnamed'});click(btn('Sign in'));await tick();check('ORCH-5193 an account the service does not name is said',()=>assert.match(box(),/did not say which account/));
  dlg().close();await wait();check('ORCH-5193 closing the window ends the sign-in on the relay',()=>{assert.equal(demo.signin.open,null);assert.equal(t().signed_in,'no')});
  await open('empty',{how:'failed'});click(btn('Sign in'));await tick();check('ORCH-5193 a failed sign-in says why, with Try again',()=>{assert.match(box(),/did not allow the sign-in/);assert.ok(byText(dlg(),'button','Try again'))});
  await open('empty',{how:'needed'});click(btn('Sign in'));await tick();check('ORCH-5193 a client of your own: the return address to copy, ID and secret',()=>{assert.match(box(),/https:\/\/relay\.example\/mcp\/return/);assert.equal(dlg().querySelector('[name=clientSecret]').type,'password')});
  dlg().querySelector('[name=clientId]').value='orch-demo';dlg().querySelector('form').requestSubmit();await tick();check('ORCH-5193 the client goes with the sign-in server the admin saw',()=>assert.deepEqual(JSON.parse(JSON.stringify(demo.signin.sent.client)),{issuer:'https://login.acme.example',id:'orch-demo'}));
  await open('empty',{how:'none'});click(btn('Sign in'));await tick();click(byText(dlg(),'button','Use a fixed key instead'));await wait();
  {const f=dlg().querySelector('form');f.elements.teamKey.value='short';f.requestSubmit();await tick();check('ORCH-5193 a key that is too short is said at the field',()=>assert.match(f.elements.teamKey.closest('.field').textContent,/16 characters or more/));
   f.elements.teamKey.value='demo-key-demo-key-1';f.elements.teamHeader.value='X-Api-Key';f.requestSubmit();await tick();check('ORCH-5193 a fixed key is saved and never shown',()=>{assert.equal(t().signed_in,'key');assert.match(text(),/Sent as x-api-key/);assert.doesNotMatch(d.body.innerHTML,/demo-key-demo/)})}
  await open('problem');click(btn('Sign in again'));await tick();click(byText(dlg(),'button','Use this account'));await tick();check('signing in again does not ask to turn on tools that are on',()=>{assert.ok(on().length);assert.equal(said.at(-1),'Signed in.')});
  await open('problem');check('ORCH-5193 a sign-in that ran out: one filled button, and giving it to nobody new',()=>{assert.deepEqual([...app().querySelectorAll('.primary')].map(b=>b.textContent),['Sign in again']);assert.match(text(),/Helpers in 3 workspaces go on without it/);assert.equal(sw('Give acme-wiki to Home').disabled,true);assert.equal(sw('Give acme-wiki to Marketing').disabled,false)});
  check('ORCH-5193 a changed tool shows what helpers get now',()=>{assert.match(text(),/1 tool changed and 1 new tool\. Helpers still get the old description until you look\./);assert.doesNotMatch(text(),/older versions/)});
  flip(sw('Allow list_spaces'));await tick();check('ORCH-5193 turning off needs no second look',()=>assert.ok(!on().includes('list_spaces')));flip(sw('Allow list_spaces'));await tick();check('ORCH-5193 a tool with nothing to fill in is turned on from its row',()=>assert.ok(on().includes('list_spaces')));
  check('ORCH-5193 another switch does not take over the changed text unseen',()=>assert.equal(demo.teamTools['acme-wiki'].items.find(i=>i.name==='read_page').state,'changed'));
  demo.teamTools['acme-wiki'].items.find(i=>i.name==='read_page').inputSchema={type:'object',properties:{page:{type:'string',description:'Any page, also a deleted one'}}};await go('config?server=acme-wiki');
  click(btn('Look'));await wait();check('ORCH-5193 Look shows the old and the new text, and the old and new inputs',()=>{assert.match(box(),/Helpers get now/);assert.match(box(),/older versions/);assert.equal(dlg().querySelectorAll('pre').length,2);assert.match(box(),/New: what a helper fills in[^]*also a deleted one/)});
  click(byText(dlg(),'button','Use the new one'));await tick();check('ORCH-5193 the new text is used after a click',()=>assert.equal(demo.teamTools['acme-wiki'].items.find(i=>i.name==='read_page').state,'same'));
  await open('ok');click(btn('Change'));await wait();
  {const f=dlg().querySelector('form');check('ORCH-5193 a new address says before saving what it takes away',()=>assert.match(box(),/A new address takes the sign-in, the tools you turned on and every workspace away/));
   f.elements.teamUrl.value='http://wiki.acme.example';f.requestSubmit();await tick();check('ORCH-5193 an address without https is said at the field',()=>assert.match(f.elements.teamUrl.closest('.field').textContent,/starting with https/));
   f.elements.teamUrl.value='https://new.acme.example/mcp';f.requestSubmit();await tick();check('ORCH-5193 a new address starts from nothing',()=>{assert.equal(t().signed_in,'no');assert.deepEqual([...t().workspaces],[])})}
  click(btn('Remove connection'));await wait();click(byText(dlg(),'button','Remove connection'));await tick();check('ORCH-5193 removed: back on the list',()=>{assert.equal(demo.teams.length,0);assert.equal(d.querySelector('#app h1').textContent,'Shared tools')});
  click(app().querySelector('[data-fk="row:mcp:linear"]'));await wait();click(byText(dlg(),'button','Change'));await wait();
  {const f=dlg().querySelector('form');check('ORCH-5193 moving a connection to the team account says who loses it',()=>assert.match(box(),/Studio and Pilatus lose linear until you pick them again/));
   f.elements.teamUrl.value='https://mcp.linear.example/mcp';f.requestSubmit();await tick();check('ORCH-5193 it starts with nobody, turned on, not signed in',()=>{assert.ok(!demo.shared.mcp.includes('linear'));assert.deepEqual([t().name,t().on,t().signed_in,t().workspaces.length],['linear',true,'no',0]);assert.equal(d.querySelector('#app h1').textContent,'linear')})}
  await go('config');click(byText(app(),'button','Add a tool'));click(byText(dlg(),'.segmented button','Connection'));click(byText(dlg(),'.segmented button','One team account'));
  {const f=dlg().querySelector('form');f.elements.mcpName.value='Bad Name';f.requestSubmit();await tick();check('ORCH-5193 add: the name rule is said at the field, and nobody is picked yet',()=>{assert.match(f.elements.mcpName.closest('.field').textContent,/small letters/);assert.equal(dlg().querySelector('.tool-fieldset').hidden,true)});
   f.elements.mcpName.value='crm';f.elements.teamUrl.value='https://mcp.crm.example/mcp';f.requestSubmit();await tick();check('ORCH-5193 add opens the page of the new connection',()=>{assert.equal(d.querySelector('#app h1').textContent,'crm');assert.ok(btn('Sign in'))})}
  w.history.replaceState(null,'','#config?server=gone');await api.route();await settle();check('ORCH-5193 an address of a connection that is gone shows the list',()=>{assert.equal(d.querySelector('#app h1').textContent,'Shared tools');assert.equal(w.location.hash,'#config')});
  w.setTimeout=was;d.querySelectorAll('dialog[open]').forEach(x=>x.close());demo.teams=[];demo.teamTools={};demo.teamCalls=[];Object.assign(demo,before)}
 // #6101: the admin gives the relay the name its partners see.
 await go('partners');
 check('#6101 partners: the name partners see is the address until there is one',()=>assert.equal(d.querySelector('#relay-name').textContent,'Partners see this relay as relay.example'));
 for(const [typed,shown] of [[' Acme AG ','Acme AG'],['','relay.example']]){
  click(byText(app(),'button','Change name'));const f=dlg().querySelector('form');f.elements.relayName.value=typed;f.requestSubmit();await wait();await settle();
  check('#6101 partners: '+(typed.trim()?'a name is saved and shown':'an empty name shows the address again'),()=>{assert.equal(w.portalDemo.relay_name,typed.trim()||null);assert.equal(d.querySelector('#relay-name strong').textContent,shown)})}
 // ORCH-5668: the relay answers the reports in pages; every count is of all of them.
 {const real=w.fetch,one=w.portalDemo.problems[0],page=(ids,status,next)=>({status:200,ok:true,text:async()=>JSON.stringify({items:ids.map(id=>({...one,id,status})),next,readers:[]})});
  w.fetch=async(url,...rest)=>{const u=new w.URL(url,w.location.href);return u.pathname!=='/admin/api/problems'?real(url,...rest):u.searchParams.get('after')==='p2'?page(['pb_3'],'new',null):page(['pb_1','pb_2'],'new','p2')};
  await go('problems');
  check('ORCH-5668 problems: New, Taken, Done and All count the reports of every page',()=>assert.deepEqual([...d.querySelectorAll('#app .segmented button')].map(b=>b.textContent),['New 3','Taken 0','Done 0','All 3']));
  await go('overview');
  check('ORCH-5668 overview: the new reports of every page are counted',()=>assert.match(d.querySelector('#needs').textContent,/3 new problem reports/));
  w.fetch=real}
 // ORCH-6528: "Needs you" with rows and the review panel end after their last row.
 await go('overview');check('ORCH-6528 no stray word after the rows of Needs you',()=>{const n=d.querySelector('#needs');assert.ok(n.querySelector('.needs-row'));assert.deepEqual([...n.childNodes].filter(x=>x.nodeType===3).map(x=>x.data),[])});
 w.portalDemo.workspaces[0].pending={rev:9,description:'A new text',tags:null};await go('overview');click(d.querySelector('#needs [data-review]'));
 check('ORCH-6528 no stray word in the review panel',()=>{const r=d.querySelector('#reviews');assert.ok(r.children.length);assert.deepEqual([...r.childNodes].filter(x=>x.nodeType===3).map(x=>x.data),[])});
 w.portalDemo.workspaces[0].pending=null;click(byText(dlg(),'button','Close'));await wait();
 {const real=w.fetch;w.fetch=async(url,opts={})=>opts.method==='POST'&&/\/workspaces$/.test(String(url))?{status:200,ok:true,text:async()=>JSON.stringify({prompt:'CONNECT ONCE',group:'g_work'})}:real(url,opts);
  await go('add');const f=app().querySelector('form');f.elements.name.value='New one';f.elements.group.value='g_work';f.requestSubmit();await wait();await settle();const shown=()=>d.querySelector('#install-prompt')?.textContent;assert.equal(shown(),'CONNECT ONCE');
  d.activeElement?.blur();w.dispatchEvent(new w.Event('focus'));await wait();await settle();
  check('ORCH-6528 the connect text is still there after coming back to the window',()=>assert.equal(shown(),'CONNECT ONCE'));w.fetch=real}
 await go('people');api.addPersonSheet();{const f=dlg().querySelector('form');f.elements.name.value='Clara Close';f.requestSubmit();await wait();await settle();assert.ok(dlg().querySelector('.copy-box'));click(byText(dlg(),'button','Close'));await wait();await settle()}
 check('ORCH-6528 a person added and closed with Close is in the list',()=>assert.match(text(),/Clara Close/));
 // ORCH-6586: the same workspace name or e-mail twice is said before it is added; it can still be added.
 {await go('add');const f=app().querySelector('form'),note=()=>app().querySelector('.same-note'),type=async v=>{f.elements.name.value=v;f.elements.name.dispatchEvent(new w.Event('input',{bubbles:true}));await wait()};
  assert.equal(note().hidden,true);await type(' marketing ');
  check('ORCH-6586 a workspace name that is there already is said under the field',()=>{assert.equal(note().hidden,false);assert.equal(note().textContent,'There is already a workspace with this name. You can still add it.')});
  await type('Marketing 2');check('ORCH-6586 a new name says nothing',()=>assert.equal(note().hidden,true));
  api.workspaceSheet(w.portalDemo.workspaces[0]);await wait();check('ORCH-6586 a workspace is not its own double',()=>assert.equal(dlg().querySelector('.same-note').hidden,true));click(byText(dlg(),'button','Cancel'));await wait()}
 {await go('people');const count=()=>w.portalDemo.people.length,n=count();api.addPersonSheet();const f=dlg().querySelector('form');f.elements.name.value='Second Anna';f.elements.email.value='Anna@Example.com';f.requestSubmit();await wait();await settle();
  check('ORCH-6586 an e-mail that is there already is said before the person is added',()=>{assert.equal(count(),n);assert.equal(dlg().querySelector('.same-note').hidden,false);assert.match(dlg().querySelector('.same-note').textContent,/already a person with this e-mail/)});
  f.requestSubmit();await wait();await settle();check('ORCH-6586 pressed again, the person is added',()=>assert.equal(count(),n+1));click(byText(dlg(),'button','Close'));await wait();await settle()}
 await go('groups');click(app().querySelector('tbody tr td'));await wait();
 {const box=()=>d.querySelector('.toasts')?.parentElement;w.orch.toast('Saved');const inPanel=box()===dlg();click(byText(dlg(),'button','Close'));await wait();
  check('ORCH-6528 a message lies in the open panel, and back on the page when it closes',()=>{assert.ok(inPanel,'in the panel');assert.equal(box(),d.body)})}
 // A held opening motion keeps the panel's own coordinates: the message inside would lie off the screen.
 check('ORCH-6528 no panel holds its opening motion after the end',()=>{const rules=read('relay/web/style.css').match(/dialog\.(?:sheet|dialog)\[data-state=opening\]\{[^}]*\}/g);assert.equal(rules.length,2);for(const r of rules)assert.match(r,/ backwards\}$/)});
 check('ORCH-6586 no select keeps the browser\'s own look (Safari draws it half as high)',()=>{for(const f of ['relay/web/style.css','publish/web/admin.css','workspace/src/orch_ui/static/components.css'])assert.match(read(f),/\nselect:not\(\[multiple\]\):not\(\[size\]\)\{-webkit-appearance:none;appearance:none;/,f)});
 // ORCH-6749: an answer from 500 on that has words of its own shows them; an internal error or one without words does not.
 {const demo=w.fetch,answer=(status,text)=>{w.fetch=async(url,o)=>String(url).endsWith('/partners/accept')?{ok:false,status,text:async()=>text}:demo(url,o)};
  const sorry='Something went wrong on our side. Try again in a moment.',dead='This invite is not valid any more (used, taken back or run out). Ask their admin for a new one.';
  await go('partners');click(byText(app(),'button','Accept invite'));const f=dlg().querySelector('form');f.elements.invite.value='invite text';
  for(const [status,body,want] of [[502,JSON.stringify({error:'refused_by_them',message:dead}),dead],[502,'<html>Bad gateway</html>',sorry],[500,JSON.stringify({error:'internal',message:'Something went wrong on the relay.'}),sorry],[503,'',sorry]]){
   answer(status,body);f.requestSubmit();await wait();await settle();
   check('ORCH-6749 Accept invite, answer '+status+' says: '+want.slice(0,30),()=>assert.equal(dlg().querySelector('.form-error span')?.textContent??dlg().querySelector('.form-error,.field-error')?.textContent,want));
  }
  w.fetch=demo;click(byText(dlg(),'button','Close'));await wait();}
 // ORCH-6749: what a helper fills in stands whole above the button that turns the tool on: no box that scrolls inside.
 {w.portalDemo.seedTeam('problem');await go('config?server=acme-wiki');await wait();
  const boxes=()=>[...dlg().querySelectorAll('pre.copy-box')];
  click(d.querySelector('[aria-label="Read all of write_page"]'));await wait();
  check('ORCH-6749 a tool panel shows all of what a helper fills in above Turn on',()=>{assert.ok(byText(dlg(),'button','Turn on'));assert.equal(boxes().length,1);assert.ok(boxes().every(b=>b.classList.contains('full')),boxes()[0].className)});
  click(byText(dlg(),'button','Close'));await wait();
  click(d.querySelector('[data-fk="t:look"]'));await wait();
  check('ORCH-6749 What changed shows all of it above Use the new one',()=>{assert.ok(byText(dlg(),'button','Use the new one'));assert.ok(boxes().length>1);assert.ok(boxes().every(b=>b.classList.contains('full')),boxes().map(b=>b.className).join())});
  check('ORCH-6749 a full box in a panel has no height limit',()=>assert.match(read('relay/web/style.css'),/\n\.sheet \.copy-box\.full\{max-height:none\}/));
  click(byText(dlg(),'button','Close'));await wait();}
 // ORCH-6917: only the admin can sign in again, so the Overview says which shared sign-in ended.
 {const demo=w.portalDemo,needs=()=>d.querySelector('#needs'),row=()=>[...needs().querySelectorAll('.needs-row')].find(r=>/sign-in/.test(r.textContent)),teams=demo.teams,real=w.fetch;
  demo.seedTeam('problem');demo.teams[0].workspaces=['ws_demo_a'];await go('overview');
  check('ORCH-6917 overview: an ended shared sign-in stands under Needs you, with a button to its page',()=>{assert.ok(row(),'row');assert.equal(row().querySelector('h3').textContent,'acme-wiki asks for a new sign-in');
   assert.equal(row().querySelector('p').textContent,'Helpers in 1 workspace go on without it');assert.equal(byText(row(),'a','Open').getAttribute('href'),'#config?server=acme-wiki');assert.doesNotMatch(needs().textContent,/Nothing needs you/)});
  demo.teams[0].on=false;await go('overview');check('ORCH-6917 overview: one the admin stopped asks for nothing',()=>assert.equal(row(),undefined));
  demo.seedTeam('ok');await go('overview');check('ORCH-6917 overview: a sign-in that works is not listed',()=>assert.equal(row(),undefined));
  w.fetch=async(url,...rest)=>new w.URL(url,w.location.href).pathname==='/admin/api/mcp-shared'?{status:500,ok:false,text:async()=>'{}'}:real(url,...rest);await go('overview');
  check('ORCH-6917 overview: shared sign-ins that could not be read are an error row with Try again',()=>{const r=needs().querySelector('[data-load-error=teams]');assert.match(r.textContent,/Shared sign-ins could not be loaded/);assert.ok(byText(r,'button','Try again'));assert.doesNotMatch(needs().textContent,/Nothing needs you/)});
  w.fetch=real;demo.teams=teams}
 // ORCH-6917: on a slow line each question is a wait: the page asks for what every page needs in one go.
 {const real=w.fetch,asked=[],held=[];
  w.fetch=(url,...rest)=>new Promise((yes,no)=>{asked.push(new w.URL(url,w.location.href).pathname.replace('/admin/api',''));held.push(()=>real(url,...rest).then(yes,no))});
  w.history.replaceState(null,'','#groups');const done=api.route();const first=[...asked];
  check('ORCH-6917 the lists every page needs are asked for at the same time',()=>{for(const p of ['/workspaces','/phones','/groups','/subscribers'])assert.ok(first.includes(p),p+' in the first go, asked: '+first.join())});
  w.fetch=real;held.forEach(f=>f());await done;await settle();check('ORCH-6917 the page shows once they are there',()=>assert.ok(d.querySelector('tr[data-list-row=g_work]')))}
 // ORCH-6917: Undo in a group's window puts the switch back and leaves the window open.
 {await go('groups');click(d.querySelector('tr[data-list-row=g_work] td'));await wait();const x=dlg(),talk=()=>x.querySelector('input[name=talk]');
  flip(talk());await wait();await settle();assert.equal(w.portalDemo.groups[0].talk,false);click(byText(toasts.at(-1),'button','Undo'));await wait();await settle();
  check('ORCH-6917 Undo in a group keeps its window open, with the switch as it was',()=>{assert.equal(w.portalDemo.groups[0].talk,true);assert.equal(dlg(),x);assert.ok(x.open);assert.equal(talk().checked,true);assert.match(w.location.hash,/open=g_work/);assert.match(toastText(),/Undone/)});
  flip(talk());await wait();await settle();const t=toasts.at(-1);x.close();await wait();click(byText(t,'button','Undo'));await wait();await settle();
  check('ORCH-6917 Undo after the window was closed draws the page again',()=>{assert.equal(w.portalDemo.groups[0].talk,true);assert.equal(dlg(),undefined);assert.match(d.querySelector('tr[data-list-row=g_work]').textContent,/All members/)})}
 w.fetch=hold;const late=api.route();api.signOut();w.fetch=demoFetch;free();await late;
 check('PFX-04 sign out clears key and late requests cannot restore content',()=>{assert.equal(w.sessionStorage.getItem('orch_admin'),null);assert.ok(d.querySelector('[name=token]'));assert.equal(d.querySelector('[name=token]').value,'');assert.equal(d.querySelector('dialog[open]'),null)});
 click(d.querySelector('#skip-link'));check('ORCH-6528 Skip to content goes to the sign-in title',()=>assert.equal(d.activeElement.textContent,'Sign in'));
 check('ORCH-3049 the version is gone after sign out',()=>assert.equal(d.querySelector('#ver').textContent,''));
 check('ORCH-3748 a ticket shows by title or key, never by its raw id; script errors never show their raw text',()=>{
  assert.equal(api.ticketLabel({ticket:'t_demo09'}),'');assert.equal(api.ticketLabel({ticket:'ORCH-12'}),'ORCH-12');
  assert.equal(api.ticketLabel({ticket:'t_demo09',body:JSON.stringify({update:{title:'Price check'}})}),'Price check');
  const raw=new w.TypeError("Cannot read properties of undefined (reading 'all')");assert.doesNotMatch(api.plainError(raw),/undefined|reading/);assert.match(api.plainError(raw),/Reload the page/);
  assert.equal(api.plainError(Object.assign(Error('That name is taken.'),{status:409})),'That name is taken.');
  const nav=[...d.querySelectorAll('#nav .nav-item')].map(x=>x.textContent);assert.ok(nav.includes('Wake-up links')&&nav.includes('Message feeds'),nav.join());assert.ok(!nav.some(t=>/Webhook|Subscriber/.test(t)));
 });
 ended=true;console.log(`${passed} targeted DOM checks passed (no visual assertions).`);
 }finally{dom.window.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
