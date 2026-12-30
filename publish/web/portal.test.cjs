// Targeted product DOM behavior, with no server/browser or real credentials.
const {JSDOM}=require('jsdom'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..'),read=p=>fs.readFileSync(path.join(root,p),'utf8');
const html=read('publish/web/portal.html').replace(/<script[\s\S]*?<\/script>/g,'');
const source=read('publish/web/portal.js').replace('  void render();\n})();','  window.testPortal={render,signOut};\n  void render();\n})();');
const dom=new JSDOM(html,{url:'http://demo.test/admin#workspaces',runScripts:'outside-only',pretendToBeVisual:true}),w=dom.window,d=w.document;
w.performance.getEntriesByType=()=>[];w.setInterval=()=>0;w.scrollTo=()=>{};w.matchMedia=()=>({matches:true,addEventListener(){}});w.CSS={escape:x=>x};
w.HTMLElement.prototype.scrollIntoView=function(){};
w.HTMLDialogElement.prototype.showModal=function(){this.open=true};w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event('close'))};
w.eval(read('workspace-addons/dashboard/mockup/publish/portal-demo.js'));
w.eval(read('publish/web/admin-kit.js'));
let copied='';w.navigator.clipboard={writeText:async text=>{copied=text}};
w.eval(source);
const tick=async()=>{for(let i=0;i<8;i++)await new Promise(r=>setImmediate(r))};
const go=async page=>{w.history.replaceState(null,'','#'+page);await w.testPortal.render();await tick()};
const click=el=>{assert.ok(el,'click target');el.dispatchEvent(new w.MouseEvent('click',{bubbles:true,cancelable:true}))};
let passed=0;const check=(name,fn)=>{fn();passed++;console.log('PASS '+name)};
(async()=>{try{
 await tick();
 check('P-024 separate description and warning sharing fact',()=>{const row=d.querySelector('[data-row]');assert.equal(row.querySelector('p.meta').textContent,'Campaigns and reports');assert.match(row.querySelector('.chip.warning').textContent,/without an access link/);assert.ok([...row.querySelectorAll('.chip')].some(c=>c.textContent==='3 files'))});
 check('full test: the tags of a workspace have air between them, and no empty row without tags',()=>{const rows=[...d.querySelectorAll('.workspace-entry')];for(const r of rows){const t=r.querySelector('.workspace-tags');if(t)assert.ok(t.querySelector('.chip'))}assert.ok(d.querySelector('.workspace-tags'));assert.match(read('publish/web/admin.css'),/\.workspace-tags\{[^}]*margin-top:8px/);assert.ok(rows.every(r=>[...r.querySelectorAll('.row')].every(x=>x.children.length)))});
 check('P-027 workspace and app icons remain different',()=>{assert.notEqual(w.icon('workspace'),w.icon('app'));assert.ok(d.querySelector('#main-nav [data-icon=workspace]'));assert.ok(d.querySelector('#main-nav [data-icon=app]'))});
 check('ORCH-5655 the page the server sends has no link to another admin page and no code for one',()=>{assert.equal(d.querySelector('#other-portal'),null);assert.doesNotMatch(read('publish/web/portal.html')+read('publish/web/portal.js'),/other-portal|admin-url/)});
 check('ORCH-3049 running version in the sidebar; a newer one shows the line to run, never a button that installs',()=>{
  assert.equal(d.querySelector('#ver').textContent,'Version 0.2.0');const n=d.querySelector('#update-note');assert.match(n.textContent,/Version 0\.3\.0 is available/);
  assert.equal(n.querySelector('pre').textContent,'sudo /opt/orch/bin/orch-server-update publish');assert.deepEqual([...n.querySelectorAll('button')].map(b=>b.textContent),['Copy'])});
 click(d.querySelector('[data-copy-update]'));await tick();check('ORCH-3049 Copy takes the update line',()=>assert.equal(copied,'sudo /opt/orch/bin/orch-server-update publish'));
 click(d.querySelector('[data-edit]'));
 check('P-025 edit exposes readonly workspace id',()=>{assert.equal(d.querySelector('#workspace-id').readOnly,true);assert.equal(d.querySelector('#workspace-id').value,'ws_demo_a')});
 click(d.querySelector('[data-copy-id]'));await tick();check('P-025 Copy writes only workspace id',()=>assert.equal(copied,'ws_demo_a'));
 check('ORCH-6741 the explanations of what a workspace can publish start with their words, not a lone dot',()=>{const help=[...d.querySelectorAll('#editor .check small')];assert.equal(help.length,4);for(const h of help)assert.match(h.textContent,/^[a-z]/i)});
 const form=d.querySelector('#editor form');check('ORCH-5069 plain links are off and said to be unencrypted',()=>{assert.equal(form.elements.raw.checked,false);assert.match(form.elements.raw.closest('label').textContent,/not encrypted/)});form.elements.name.value='';form.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));await tick();
 check('P-003 empty name error below field',()=>{assert.equal(d.querySelector('#name-error').hidden,false);assert.equal(d.querySelector('#name-error').textContent,'Enter a workspace name.');assert.equal(d.activeElement,form.elements.name);assert.ok(form.querySelector('.danger-zone'))});
 await go('api');const examples=d.querySelectorAll('[data-example]');
 for(const button of examples){click(button);await tick();assert.equal(copied,button.previousElementSibling.textContent);assert.ok(copied.includes('$ORCH_TOKEN'));assert.ok(!copied.includes('demo'))}
 check('P-025 every API example copies its placeholder command',()=>assert.equal(examples.length,7));
 await go('apps');check('P-010 empty Apps explains what will appear',()=>assert.match(d.querySelector('#view').textContent,/Apps published by your workspaces appear here/));
 await go('ready');check('P-010 expired setup has accurate words and Back',()=>{assert.match(d.querySelector('h1').textContent,/Setup details are no longer shown here/);assert.ok(d.querySelector('#view a[href="#workspaces"]'))});
 // The master date formatter is not yet served by the portal kit (b301 handoff).
 w.eval(read('workspace/src/orch_ui/static/date.js'));await go('files');
 check('P-026 encryption explanation precedes files and master timestamps distinguish them',()=>{assert.match(d.querySelector('.page-heading').textContent,/File names and contents are encrypted/);const times=[...d.querySelectorAll('.item p.meta')].map(p=>p.textContent);assert.equal(new Set(times).size,3);assert.equal(d.querySelectorAll('[data-menu]').length,3)});
 check('ORCH-5069 with only encrypted files nothing speaks of plain links',()=>assert.doesNotMatch(d.querySelector('#view').textContent,/plain link/i));
 w.portalDemo.files[2].raw=true;await w.testPortal.render();check('ORCH-5069 a plain file is marked and the page no longer says all is encrypted',()=>{assert.equal(d.querySelectorAll('.item .chip.warning').length,1);assert.match(d.querySelector('.page-heading').textContent,/except files behind a plain link/)});delete w.portalDemo.files[2].raw;await w.testPortal.render();
 check('ORCH-4629 only a file with a chat preview offers Remove preview',()=>assert.equal(d.querySelectorAll('[data-unpreview]').length,1));
 click(d.querySelector('[data-unpreview]'));await tick();check('ORCH-4629 Remove preview takes it away and keeps the file',()=>{assert.equal(d.querySelectorAll('[data-unpreview]').length,0);assert.equal(d.querySelectorAll('.item').length,3)});
 await go('workspaces');check('PFX-02 change card says Confirm and Needs your OK',()=>{assert.match(d.querySelector('#view').textContent,/Needs your OK/);assert.equal(d.querySelector('[data-act=approve]').textContent,'Confirm')});
 click(d.querySelector('[data-act=approve]'));await tick();check('PFX-02 confirmation uses existing endpoint and shows result',()=>{assert.equal(w.portalDemo.workspaces[0].pending,null);assert.match(d.querySelector('#view').textContent,/Confirmed. The new text is now in use/)});
 // ORCH-5655: the server gives 100 workspaces a page and names the next one; the page reads them all.
 {const real=w.fetch,keep=w.portalDemo.workspaces,asked=[];w.portalDemo.workspaces=Array.from({length:101},(_,i)=>({...keep[0],id:'ws_n'+String(i).padStart(3,'0'),name:'Team '+(i+1),files:1,pending:null}));
  w.fetch=async(url,opts={})=>{const u=new w.URL(url,w.location.href);if(u.pathname!=='/admin/api/workspaces'||(opts.method||'GET')!=='GET')return real(url,opts);
   asked.push(u.search);const all=w.portalDemo.workspaces,from=u.searchParams.get('after')?all.findIndex(x=>x.id===u.searchParams.get('after'))+1:0,items=all.slice(from,from+100);
   return {status:200,ok:true,json:async()=>({items,next:from+100<all.length?items.at(-1).id:null})}};
  await w.testPortal.render();await tick();
  check('ORCH-5655 with 101 workspaces the second page is read: 101 in the list and in the counts',()=>{assert.deepEqual(asked,['?limit=100','?limit=100&after=ws_n099']);assert.equal(d.querySelectorAll('[data-row]').length,101);
   assert.equal(d.querySelector('#count-workspaces').textContent,'101');assert.equal(d.querySelector('#count-files').textContent,'101')});
  w.portalDemo.workspaces=keep;w.fetch=real;await w.testPortal.render();await tick()}
 // ORCH-6528: 130 apps come in two pages; until the second is loaded the heading says so.
 {const real=w.fetch,keep=w.portalDemo.workspaces,one=i=>({name:'app-'+i,workspace:keep[0].id,status:'running',stack:'static',expires_at:null});w.portalDemo.workspaces=keep.map((x,i)=>({...x,apps:i?0:130}));
  w.fetch=async(url,opts={})=>{const u=new w.URL(url,w.location.href);if(u.pathname!=='/admin/api/apps')return real(url,opts);const more=u.searchParams.get('after');
   return {status:200,ok:true,json:async()=>({items:Array.from({length:more?30:100},(_,i)=>one((more?100:0)+i)),next:more?null:'app-99'})}};
  await go('apps');await tick();const heading=()=>d.querySelector('.page-heading p').textContent,first=heading();click(d.querySelector('#more-apps'));await tick();
  check('ORCH-6528 Apps counts the loaded ones and names the total until all are there',()=>{assert.equal(first,'Showing 100 of 130 · 100 running · 0 stopped');assert.equal(heading(),'130 running · 0 stopped')});
  w.portalDemo.workspaces=keep;w.fetch=real}
 const demoFetch=w.fetch;let finish;w.fetch=(...args)=>new Promise(resolve=>{finish=()=>resolve(demoFetch(...args))});const pending=w.testPortal.render();click(d.querySelector('#sign-out'));finish();await pending;
 check('PFX-04 sign out forgets key; pending response cannot restore page',()=>{assert.equal(w.sessionStorage.getItem('orch_admin'),null);assert.equal(d.querySelector('#admin-token').value,'');assert.equal(d.querySelector('#login-form label').textContent,'Access key');assert.equal(d.querySelector('[data-row]'),null)});
 check('ORCH-3049 the version is gone after sign out',()=>assert.equal(d.querySelector('#ver').textContent,''));
 console.log(`${passed} targeted DOM checks passed (no visual assertions).`);
 }finally{w.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
