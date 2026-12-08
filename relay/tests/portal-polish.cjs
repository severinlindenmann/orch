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
w.sessionStorage.setItem('orch_admin','demo');
w.eval(read('workspace-addons/dashboard/mockup/relay/portal-demo.js'));
w.eval(read('relay/web/kit.js'));
w.eval(source+`\nwindow.testPortal={route,refreshVisible,refreshAllowed,deliveryLabel,workspaceSheet,networkStatus,phoneState,versionLine,phoneEditor,receiverLine,signOut,get loading(){return pageLoading},get refreshing(){return refreshRunning}};`);
const api=w.testPortal;
const settle=async()=>{for(let i=0;i<50;i++){await new Promise(r=>setImmediate(r));if(!api.loading&&!api.refreshing)return}throw Error('Page did not settle')};
const go=async key=>{w.history.replaceState(null,'','#'+key);await api.route();await settle()};
const text=()=>d.querySelector('#app').textContent,app=()=>d.querySelector('#app');
const click=el=>{assert.ok(el,'click target exists');el.dispatchEvent(new w.MouseEvent('click',{bubbles:true,cancelable:true}))};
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
  assert.deepEqual([...d.querySelectorAll('#nav a')].map(a=>a.hash),['#overview','#workspaces','#messages','#problems','#groups','#rules','#phones','#people','#config','#webhooks','#subscribers','#signatures']);
  assert.equal(d.querySelectorAll('#nav hr').length,2);
 });
 await go('overview');
 check('ORCH-3049 running version in the sidebar; a newer one shows the line to run, never a button that installs',()=>{
  assert.equal(d.querySelector('#ver').textContent,'Version 0.2.0');const n=d.querySelector('#update-note');assert.match(n.textContent,/Version 0\.3\.0 is available/);
  assert.equal(n.querySelector('pre').textContent,'sudo /opt/orch/bin/orch-server-update relay');assert.deepEqual([...n.querySelectorAll('button')].map(b=>b.textContent),['Copy'])});
 await go('problems');
 check('P-009 whole report is a link with its state inside the text column',()=>{
  const row=d.querySelector('[data-problem]');assert.equal(row.tagName,'A');assert.ok(row.classList.contains('row-link'));assert.ok(row.querySelector('.grow .meta .chip'),'state chip sits in the grey line');assert.equal(row.querySelector('button'),null);
 });
 click(d.querySelector('[data-problem]'));await new Promise(r=>setTimeout(r,10));
 check('P-009 row opens the report panel with a close action',()=>{assert.ok(d.querySelector('dialog[open]'));assert.match(w.location.hash,/open=pb_demo/)});
 await go('config');
 const dlg=()=>[...d.querySelectorAll('dialog[open]')].pop(),wait=()=>new Promise(r=>setTimeout(r,20));
 const byText=(root,sel,t)=>[...root.querySelectorAll(sel)].find(n=>n.textContent.trim()===t);
 const flip=c=>{c.checked=!c.checked;c.dispatchEvent(new w.Event('change',{bubbles:true}))};
 const said=[],toastFn=w.orch.toast;w.orch.toast=function(t,k){said.push(String(t));return toastFn.call(this,t,k)};const toastText=()=>said.slice(-3).join(' | ');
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
  const cards=[...d.querySelectorAll('#app section.card')].map(c=>c.getAttribute('aria-label'));assert.deepEqual(cards,['Secrets','Connections','Skills','Transcription','Reading aloud']);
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
  check('ORCH-2822 the relay refuses a wrong key and the dialog stays',()=>{assert.ok(dlg());assert.match(x.textContent,/ort_ and 43 characters/);assert.ok(!svc())});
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
 await go('groups');
 check('PFX-01 an open form prevents refresh',()=>assert.equal(api.refreshAllowed(),false));
 check('P-019 explanation and empty sentence once; all sharing controls remain',()=>{
  assert.equal(text().split('No shared tools yet.').length-1,1);assert.equal(text().split('Leaving a group takes nothing away.').length-1,1);assert.equal(d.querySelectorAll('#app .page-intro').length,1);
  assert.equal(d.querySelectorAll('.defaults input').length,6);assert.equal(d.querySelectorAll('select[aria-label^="Move "]').length,2);
 });
 await go('signatures');
 check('P-020 compact rows, nonvalid first, full code hidden until open',()=>{
  assert.ok(d.querySelector('.compact-list button[aria-label^="Open "]'),'rows live in a compact list');const rows=d.querySelectorAll('button[aria-label^="Open "]');assert.match(rows[0].textContent,/Studio/);assert.doesNotMatch(text(),/DEMO DEMO/);
 });
 click(d.querySelector('button[aria-label="Open Marketing"]'));
 check('P-020 opening exposes full code without changing policy',()=>{assert.match(d.querySelector('dialog[open]').textContent,/DEMO DEMO DEMO/);assert.ok(d.querySelector('dialog[open] .row > .chip'),'state chip keeps its own width');assert.equal(w.portalDemo.require_signed,false)});
 await go('signatures');const search=d.querySelector('[name=signatureSearch]');search.value='marketing';search.dispatchEvent(new w.Event('input',{bubbles:true}));
 check('P-020 name search filters rows and persists in address',()=>{assert.equal(d.querySelectorAll('button[aria-label^="Open "]').length,1);assert.match(w.location.hash,/q=marketing/)});
 const wsPanel=api.workspaceSheet(w.portalDemo.workspaces[0]);
 check('P-021 waiting noun and phones reaching this workspace',()=>{const t=wsPanel.textContent;assert.match(t,/No messages waiting/);assert.match(t,/Demo phone → Marketing/)});
 check('ORCH-2820 workspace sheet shows the orch version it last sent',()=>assert.match(wsPanel.textContent,/Version: 33/));
 await go('phones');
 check('ORCH-2798 last contact, days left and the two limits',()=>{const t=d.querySelector('#app').textContent;assert.match(t,/Last contact .* Removed in 7 days without contact/);assert.equal(d.querySelector('[name=phone_days]').value,'7');assert.equal(d.querySelector('[name=workspace_days]').value,'30');
  assert.equal(api.networkStatus({idle_warning:true,days_left:2}),'Unlinked in 2 days without contact');assert.equal(api.networkStatus({unlinked_at:'2026-11-28T12:00:00Z'}),'Unlinked')});
 check('P-022 no-change form still precedes phone list; P-014 textual status unchanged',()=>{
  const headings=[...d.querySelectorAll('#app h2')].map(n=>n.textContent);assert.deepEqual(headings,['New code or link','Your phones and browsers','When unused']);
  assert.equal(api.networkStatus({online:true}),'Online');assert.equal(api.networkStatus({online:false}),'Not connected yet');
  assert.equal(api.phoneState({paired:false}),'Waiting for its first scan');assert.equal(api.phoneState({paired:true,online:false}),'Set up · Not online');
 });
 check('ORCH-2820 phone list shows the app version; unknown says so; a browser shows none',()=>{
  assert.match(text(),/Version: iOS 1\.4 \(212\)/);
  assert.equal(api.versionLine({}).textContent,'Version: not known yet');assert.equal(api.versionLine({kind:'browser',orch_version:'x'}),null);
 });
 await go('messages');
 const demoFetch=w.fetch;let requests=0;w.fetch=async(...args)=>{requests++;return demoFetch(...args)};
 w.portalDemo.messages[0].body={text:'A refreshed message'};const old=d.querySelector('[data-msg=m_phone]');
 await api.refreshVisible();
 check('PFX-01 visible refresh commits new data after loading',()=>{assert.ok(requests>0);assert.match(text(),/A refreshed message/);assert.ok(!old.isConnected)});
 let release;w.fetch=(...args)=>new Promise(resolve=>{release=()=>resolve(demoFetch(...args))});
 const before=d.querySelector('#app').innerHTML,pending=api.refreshVisible();
 check('PFX-01 keeps current content while waiting',()=>assert.equal(d.querySelector('#app').innerHTML,before));
 d.dispatchEvent(new w.Event('input',{bubbles:true}));w.fetch=demoFetch;release();await pending;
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
 let unblock;requests=0;w.fetch=(...args)=>{requests++;return new Promise(resolve=>{unblock=()=>resolve(demoFetch(...args))})};
 const racing=api.refreshVisible();await api.refreshVisible();
 check('PFX-01 overlapping triggers share one in-flight refresh',()=>assert.equal(requests,1));
 w.fetch=demoFetch;w.history.replaceState(null,'','#config');await api.route();const configBefore=text();unblock();await racing;
 check('PFX-01 navigation rejects a late refresh result',()=>{assert.equal(text(),configBefore);assert.match(text(),/Shared tools/)});
 await go('overview');
 check('ORCH-2486 keyboard can skip the connections table without changing the route',()=>{
  const before=w.location.hash;
  click(d.querySelector('a[href="#network-end"]'));
  assert.equal(d.activeElement.id,'network-end');
  assert.equal(w.location.hash,before);
 });
 api.workspaceSheet(w.portalDemo.workspaces[1]);
 check('P-010 empty workspace connections explain the absence',()=>assert.match(d.querySelector('dialog[open]').textContent,/No workspace connections/));
 const editForm=[...d.querySelectorAll('dialog[open] form')].find(f=>f.elements.name);editForm.elements.name.value='';editForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));await new Promise(r=>setTimeout(r,10));
 check('P-003 submit error stays below the name field',()=>{const field=editForm.elements.name;assert.equal(field.getAttribute('aria-invalid'),'true');assert.match(field.closest('.field').textContent,/Enter a workspace name/);assert.equal(d.activeElement,field)});
 await go('phones');
 const phoneForm=api.phoneEditor(w.portalDemo.phones[0]);d.querySelector('#app').append(phoneForm);
 const save=phoneForm.querySelector('[type=submit]'),choice=phoneForm.querySelector('input');
 check('P-008 unchanged phone access is disabled and outlined',()=>{assert.equal(save.disabled,true);assert.ok(save.classList.contains('outline'))});
 choice.checked=!choice.checked;choice.dispatchEvent(new w.Event('change',{bubbles:true}));
 check('P-008 changed phone access is enabled and filled',()=>{assert.equal(save.disabled,false);assert.ok(save.classList.contains('primary'))});
 phoneForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));await new Promise(r=>setTimeout(r,10));
 check('P-008 successful save becomes the new baseline',()=>{assert.equal(save.disabled,true);assert.equal(save.classList.contains('primary'),false)});
 await go('problems');click([...d.querySelectorAll('button')].find(b=>b.textContent==='Change'));
 const receiver=d.querySelector('[name=receiver]'),receiverSave=receiver.form.querySelector('[type=submit]');
 check('P-008 unchanged report receiver save is disabled',()=>assert.equal(receiverSave.disabled,true));
 receiver.value='__nobody';receiver.dispatchEvent(new w.Event('change',{bubbles:true}));
 check('P-008 changed report receiver save is filled',()=>assert.ok(receiverSave.classList.contains('primary')));
 w.portalDemo.workspaces[0].pending={description:'New description',tags:[],rev:1};await go('overview');
 check('PFX-02 pending profile uses Confirm and Needs your OK',()=>{assert.match(text(),/Needs your OK/);assert.doesNotMatch(d.querySelector('#reviews').textContent,/Approve|approval/)});
 click([...d.querySelectorAll('#reviews button')].find(b=>b.textContent==='Confirm'));await new Promise(r=>setTimeout(r,10));
 check('PFX-02 confirmation persists and reports the result',()=>{assert.equal(w.portalDemo.workspaces[0].description,'New description');assert.match(text(),/Confirmed. The new text is now in use/)});
 await go('workspaces');
 check('ORCH-3439 Workspaces tab: a table of every workspace with its dashboard address state',()=>{assert.ok([...d.querySelectorAll('#nav a')].some(a=>a.hash==='#workspaces'&&a.textContent.trim()==='Workspaces'));const rows=[...d.querySelectorAll('tr[data-ws-row]')];assert.equal(rows.length,w.portalDemo.workspaces.length);assert.match(d.querySelector('[data-ws-row=ws_demo_a]').textContent,/Marketing.*Work.*Online.*33.*Set/);assert.match(d.querySelector('[data-ws-row=ws_demo_b]').textContent,/Studio.*Private.*Not set/);assert.ok([...d.querySelectorAll('link.list-css')].every(l=>l.media==='all'))});
 click([...d.querySelectorAll('.segmented button')].find(b=>/^No dashboard address/.test(b.textContent)));
 check('ORCH-3439 the No dashboard address filter is one click',()=>{assert.deepEqual([...d.querySelectorAll('tr[data-ws-row]')].map(r=>r.dataset.wsRow),['ws_demo_b']);assert.match(w.location.hash,/f=noaddr/)});
 click(d.querySelector('[data-ws-row=ws_demo_b]'));await new Promise(r=>setTimeout(r,10));
 check('ORCH-3439 a row opens the workspace panel with the Dashboard address',()=>{const s=d.querySelector('dialog.sheet[open]');assert.ok(s);assert.match(s.textContent,/Studio/);assert.ok(s.querySelector('[name=dashboard]'));assert.match(w.location.hash,/open=ws_demo_b/)});
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await new Promise(r=>setTimeout(r,20));w.history.replaceState(null,'','#workspaces?open=ws_demo_a');await api.route();await settle();
 check('ORCH-3439 a link with open= opens that workspace',()=>{const s=d.querySelector('dialog.sheet[open]');assert.ok(s);assert.equal(s.querySelector('[name=dashboard]').value,'https://marketing.example.com')});
 {const f=[...d.querySelectorAll('dialog.sheet[open][aria-label=Marketing] form')].find(f=>f.elements.dashboard);f.elements.dashboard.value='';f.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));await new Promise(r=>setTimeout(r,20));d.querySelector('dialog.sheet[open][aria-label=Marketing]').close();await new Promise(r=>setTimeout(r,20))}
 check('ORCH-3439 a changed address shows in the table when a linked panel closes',()=>{assert.equal(w.portalDemo.workspaces[0].dashboard_url,null);assert.match(d.querySelector('[data-ws-row=ws_demo_a]').textContent,/Not set/)});
 w.portalDemo.workspaces[0].dashboard_url='https://marketing.example.com';
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());w.history.replaceState(null,'','#overview?sel=ws_demo_a');await api.route();await settle();
 check('ORCH-3439 the network table links to the picked workspace',()=>assert.ok(d.querySelector('#app a[href="#workspaces?open=ws_demo_a"]')));
 check('ORCH-3439 the table sheets are off on other pages',()=>assert.ok([...d.querySelectorAll('link.list-css')].every(l=>l.media==='not all')));
 const many=Array.from({length:30},(_,i)=>({...w.portalDemo.workspaces[0],id:'ws_t'+i,name:'T '+String(i).padStart(2,'0'),dashboard_url:null}));w.portalDemo.workspaces.push(...many);
 d.querySelectorAll('dialog[open]').forEach(x=>x.close());await go('workspaces');
 check('ORCH-3439 fifteen rows a page with Next',()=>{assert.equal(d.querySelectorAll('tr[data-ws-row]').length,15);assert.match(text(),/1–15 of 32 workspaces/);assert.match(text(),/Page 1 of 3/)});
 click([...d.querySelectorAll('#app button')].find(b=>b.textContent==='Next'));await new Promise(r=>setTimeout(r,10));
 check('ORCH-3439 Next shows the second page',()=>{assert.match(text(),/16–30 of 32 workspaces/);assert.match(w.location.hash,/p=2/)});
 const qs=d.querySelector('[name=wsSearch]');qs.value='t 07';qs.dispatchEvent(new w.Event('input',{bubbles:true}));await new Promise(r=>setTimeout(r,200));
 check('ORCH-3439 search finds by name and goes back to page 1',()=>{assert.deepEqual([...d.querySelectorAll('tr[data-ws-row]')].map(r=>r.dataset.wsRow),['ws_t7']);assert.doesNotMatch(w.location.hash,/p=2/)});
 w.portalDemo.workspaces.splice(2);
 check('P-004 absent address leaves peer link hidden',()=>assert.equal(d.querySelector('#other-portal').hidden,true));
 let finish;w.fetch=(...args)=>new Promise(resolve=>{finish=()=>resolve(demoFetch(...args))});const late=api.route();api.signOut();w.fetch=demoFetch;finish();await late;
 check('PFX-04 sign out clears key and late requests cannot restore content',()=>{assert.equal(w.sessionStorage.getItem('orch_admin'),null);assert.ok(d.querySelector('[name=token]'));assert.equal(d.querySelector('[name=token]').value,'');assert.equal(d.querySelector('dialog[open]'),null)});
 check('ORCH-3049 the version is gone after sign out',()=>assert.equal(d.querySelector('#ver').textContent,''));
 console.log(`${passed} targeted DOM checks passed (no visual assertions).`);
 }finally{dom.window.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
