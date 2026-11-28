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
w.CSS={escape:x=>x};w.HTMLDialogElement.prototype.showModal=function(){this.open=true};
w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'))};
w.HTMLElement.prototype.getClientRects=function(){return this.isConnected&&!this.hidden?[{}]:[]};
w.sessionStorage.setItem('orch_admin','demo');
w.eval(read('workspace-addons/dashboard/mockup/relay/portal-demo.js'));
w.eval(read('relay/web/kit.js'));
w.eval(source+`\nwindow.testPortal={route,refreshVisible,refreshAllowed,deliveryLabel,workspaceSheet,networkStatus,phoneState,get loading(){return pageLoading},get refreshing(){return refreshRunning}};`);
const api=w.testPortal;
const settle=async()=>{for(let i=0;i<50;i++){await new Promise(r=>setImmediate(r));if(!api.loading&&!api.refreshing)return}throw Error('Page did not settle')};
const go=async key=>{w.history.replaceState(null,'','#'+key);await api.route();await settle()};
const text=()=>d.querySelector('#app').textContent;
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
 check('PFX-06 ten destinations, two dividers, Add stays a route',()=>{
  assert.deepEqual([...d.querySelectorAll('#nav a')].map(a=>a.hash),['#overview','#messages','#problems','#groups','#rules','#phones','#config','#webhooks','#subscribers','#signatures']);
  assert.equal(d.querySelectorAll('#nav hr').length,2);
 });
 await go('problems');
 check('P-009 whole report is a link with its state inside the text column',()=>{
  const row=d.querySelector('[data-problem]');assert.equal(row.tagName,'A');assert.ok(row.classList.contains('row-link'));assert.ok(row.querySelector('.grow .meta .chip'),'state chip sits in the grey line');assert.equal(row.querySelector('button'),null);
 });
 click(d.querySelector('[data-problem]'));await new Promise(r=>setTimeout(r,10));
 check('P-009 row opens the report panel with a close action',()=>{assert.ok(d.querySelector('dialog[open]'));assert.match(w.location.hash,/open=pb_demo/)});
 await go('config');
 check('P-018 empty tools and a parseable example, voice stays',()=>{
  assert.equal([...d.querySelectorAll('.card-row')].filter(n=>n.textContent==='None yet').length,3);
  assert.equal(JSON.parse(d.querySelector('[name=config]').placeholder).command,'example-tool');assert.match(text(),/Voice typing/);
 });
 check('PFX-01 an open form prevents refresh',()=>assert.equal(api.refreshAllowed(),false));
 await go('groups');
 check('P-019 explanation and empty sentence once; all sharing controls remain',()=>{
  assert.equal(text().split('No shared tools yet.').length-1,1);assert.equal(text().split('Leaving a group takes nothing away.').length-1,1);assert.equal(d.querySelectorAll('#app .page-intro').length,1);
  assert.equal(d.querySelectorAll('.defaults input').length,6);assert.equal(d.querySelectorAll('select[aria-label^="Move "]').length,2);
 });
 await go('signatures');
 check('P-020 compact rows, nonvalid first, full code hidden until open',()=>{
  assert.ok(d.querySelector('.compact-list button[aria-label^="Open "]'),'rows live in a compact list');const rows=d.querySelectorAll('button[aria-label^="Open "]');assert.match(rows[0].textContent,/Studio/);assert.doesNotMatch(text(),/DEMO DEMO/);
 });
 click(d.querySelector('button[aria-label="Open Marketing"]'));
 check('P-020 opening exposes full code without changing policy',()=>{assert.match(d.querySelector('dialog').textContent,/DEMO DEMO DEMO/);assert.ok(d.querySelector('dialog .row > .chip'),'state chip keeps its own width');assert.equal(w.portalDemo.require_signed,false)});
 await go('signatures');const search=d.querySelector('[name=signatureSearch]');search.value='marketing';search.dispatchEvent(new w.Event('input',{bubbles:true}));
 check('P-020 name search filters rows and persists in address',()=>{assert.equal(d.querySelectorAll('button[aria-label^="Open "]').length,1);assert.match(w.location.hash,/q=marketing/)});
 api.workspaceSheet(w.portalDemo.workspaces[0]);
 check('P-021 waiting noun and phones reaching this workspace',()=>{const t=d.querySelector('dialog').textContent;assert.match(t,/No messages waiting/);assert.match(t,/Demo phone → Marketing/)});
 await go('phones');
 check('P-022 no-change form still precedes phone list; P-014 textual status unchanged',()=>{
  const headings=[...d.querySelectorAll('#app h2')].map(n=>n.textContent);assert.deepEqual(headings,['New code or link','Your phones and browsers']);
  assert.equal(api.networkStatus({online:true}),'Online');assert.equal(api.networkStatus({online:false}),'Not connected yet');
  assert.equal(api.phoneState({paired:false}),'Waiting for its first scan');assert.equal(api.phoneState({paired:true,online:false}),'Set up · Not online');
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
 console.log(`${passed} targeted DOM checks passed (no visual assertions).`);
 }finally{dom.window.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
