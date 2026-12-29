/* Demo data for the real relay portal. No request leaves this in-memory fixture. */
(() => {
 const options=new URLSearchParams(location.search);
 const stamp='2026-11-28T12:00:00Z';
 const state={
  workspaces:[{id:'ws_demo_a',name:'Marketing',group:'g_work',online:true,unread:0,last_seen:stamp,last_contact:stamp,days_left:30,idle_warning:false,unlinked_at:null,tags:[],orch_version:'33',dashboard_url:'https://marketing.example.com',dashboard_urls:['https://marketing.example.com','https://marketing.example.com:8443'],web_app:{on:true,by:'admin',at:stamp,off_here:false,url:'https://relay.example/app'},mac:{on:true,by:'admin',at:stamp,workspace_on:true},people_with_right:2},{id:'ws_demo_b',name:'Studio',group:'g_private',online:false,unread:1,last_seen:stamp,last_contact:stamp,days_left:2,idle_warning:true,unlinked_at:null,tags:[],web_app:{on:false,by:null,at:null,off_here:false,url:'https://relay.example/app'},mac:{on:false,by:null,at:null,workspace_on:false},people_with_right:1}],
  phones:[{id:'ph_demo',name:'Demo phone',kind:'phone',paired:true,online:true,workspaces:['ws_demo_a'],last_seen:stamp,last_contact:stamp,days_left:7,idle_warning:false,orch_version:'iOS 1.4 (212)',person:'rp_anna'}],
  // People who sign in to workspaces with the relay (ORCH-3033, contracts/relay-signin.md)
  people:[{id:'rp_anna',name:'Anna',email:'anna@example.com',created:stamp,set_up:true,workspaces:{ws_demo_a:'owner',ws_demo_b:'member'},links:[],phones:['ph_demo'],browsers:[{id:'ph_demo_web',name:'Chrome on Mac',last_seen:stamp,online:true}],macs:[{id:'ph_demo_mac',name:'Anna’s MacBook Pro',last_seen:stamp,online:true,signed_in:true,fingerprint:'7KQ2 M4XA 9C1D PZ3T 6HWE 0B8N R5VJ YF2G'}],mac_blocks:[{key:'02ab',name:'Old iMac',fingerprint:'3DXN',at:stamp}]},{id:'rp_ben',name:'Ben',email:null,created:stamp,set_up:false,workspaces:{ws_demo_a:'member'},links:[],phones:[],browsers:[]}],
  groups:[{id:'g_work',name:'Work',colour:'teal',defaults:{skills:true,credentials:true,mcp:true},gives:{},talk:true},{id:'g_private',name:'Private',colour:'violet',defaults:{skills:true,credentials:true,mcp:true},gives:{},talk:false}],
  messages:[{id:'m_phone',to:'ph_demo',acked:false},{id:'m_wait',to:'ws_demo_b',acked:false},{id:'m_pickup',to:'ws_demo_b',acked:true}].map(m=>({...m,from:'ws_demo_a',type:'text',body:{text:'Please review the demo report.'},created_at:stamp})),
  problems:[{id:'pb_demo',from_name:'Marketing',status:'new',note:'The report could not be opened. Please check the attachment and let us know when it is ready.',shared_at:stamp,files:0,problems:[],summary:'Demo report',expected:'Open the report'}],
  left_blocks:[],
  idle:{phone_days:7,workspace_days:30,phone_warn_days:3,workspace_warn_days:3},
  readers:['ws_demo_a'],shared:{credentials:[],mcp:[],skills:[],assign:{}},require_signed:false,
  signatures:[{workspace:'ws_demo_a',name:'Marketing',key:{state:'active',fingerprint:'DEMO DEMO DEMO DEMO DEMO DEMO DEMO DEMO',registered_at:stamp,key_id:'demo-key'}},{workspace:'ws_demo_b',name:'Studio',key:null}]
 };
 // ?office (ORCH-6430): no single links, one group of three whose members may write to each other.
 if(options.has('office')){state.groups[0].name='Office';state.workspaces.push(...[['ws_demo_c','Sales'],['ws_demo_d','Support']].map(([id,name])=>({...state.workspaces[0],id,name,tags:[]})));}
 if(options.has('meeting'))Object.assign(state.shared,{credentials:['orch-transcription'],assign:{ws_demo_a:{skills:[],mcp:[],credentials:['orch-transcription']}},meeting_service:{url:'http://transcription.example:8104'}});
 // ?tools: the Shared tools page filled like draft A of ORCH-3064 (three groups of tools, both services on).
 // One transcription service (ORCH-3437): /voice/service and the shared item orch-transcription are the same thing.
 state.voice={deepgram:{set:false,last4:null},tts_enabled:true};
 if(options.has('memos')&&!state.shared.meeting_service)Object.assign(state.shared,{credentials:[...state.shared.credentials,'orch-transcription'],meeting_service:{url:'http://transcription.example:8104'}});
 const serviceNow=()=>state.serviceBroken?{set:true,url:null,broken:true}:state.shared.meeting_service?{set:true,url:state.shared.meeting_service.url}:{set:false,url:null};
 state.seedTools=()=>{
  state.workspaces.push(...[['ws_demo_c','Pilatus','g_work'],['ws_demo_d','Sales','g_work'],['ws_demo_e','Home','g_private']].map(([id,name,group])=>({...state.workspaces[0],id,name,group,tags:[]})));
  state.groups[0].defaults={skills:true,credentials:false,mcp:false};state.groups[1].defaults={skills:false,credentials:false,mcp:false};
  const a=(c,m,s)=>({credentials:c,mcp:m,skills:s});
  state.shared={credentials:['ACME_API_KEY','GITHUB_TOKEN','SMTP_PASSWORD','orch-transcription'],mcp:['acme-docs','linear'],
   skills:[{name:'acme-sql',version:3,shown_version:'3',header:{metadata:{owner:'Data team'}}},{name:'brand-voice',version:1,shown_version:'1',header:{}}],
   assign:{ws_demo_a:a(['GITHUB_TOKEN'],['acme-docs'],['acme-sql']),ws_demo_c:a(['GITHUB_TOKEN','ACME_API_KEY'],['acme-docs','linear'],['acme-sql']),ws_demo_d:a(['GITHUB_TOKEN','ACME_API_KEY'],['acme-docs'],['acme-sql']),
    ws_demo_b:a(['GITHUB_TOKEN','orch-transcription'],['linear'],['brand-voice']),ws_demo_e:a([],[],['brand-voice'])},
   meeting_service:{url:'http://transcription.example:8104'}};
  state.shared.assign.ws_demo_c.credentials.push('orch-transcription');
  state.voice={deepgram:{set:true,last4:'4f2a'},tts_enabled:true};
  // Model gateways (ORCH-4377): address and who has a key; never a key
  state.gateways=[{name:'team-gateway',credential:'gateway-team-gateway',kind:'anthropic',url:'https://ai.example.com',models:{opus:'claude-opus',sonnet:'claude-sonnet',haiku:'claude-haiku'},headers:[],updated_at:0,keys:[{ws:'ws_demo_a',set_at:0},{ws:'ws_demo_c',set_at:0}]},
   {name:'foundry-eu',credential:'gateway-foundry-eu',kind:'foundry',url:'https://acme-eu.services.ai.azure.com/anthropic',models:{sonnet:'sonnet-eu'},headers:[],updated_at:0,keys:[]}];
 };
 if(options.has('tools')||options.has('team'))state.seedTools();
 // ?team=ok|empty|problem|stopped|key: a connection with one team account (ORCH-5193, contracts/mcp-shared.md), on its
 // own page #config?server=acme-wiki. ?signin=account|unnamed|failed|needed|none picks how its sign-in goes.
 state.teams=[];state.teamTools={};state.teamCalls=[];state.signin={};
 state.seedTeam=how=>{
  const tool=(name,description,ticked,only_reads,props,o)=>({name,title:null,description,inputSchema:{type:'object',properties:Object.fromEntries(props.map(p=>[p,p==='email'?{type:'string',description:'The address of the person'}:{type:'string'}]))},hash:'h_'+name,only_reads,cannot:null,ticked,state:ticked?'same':'not_ticked',...o});
  const empty=how==='empty',bad=how==='problem';
  state.teams=[{name:'acme-wiki',label:'acme-wiki',url:'https://wiki.acme.example/mcp',on:how!=='stopped',signed_in:empty?'no':bad?'ended':how==='key'?'key':'account',workspaces:empty?[]:['ws_demo_a','ws_demo_c','ws_demo_d'],own_client:null,updated_at:0,
   ...(how==='key'?{header:'x-api-key'}:empty||bad?{}:{account:'orch-team@acme.example',signs_in_at:'https://login.acme.example',renews:true,ends_at:null})}];
  state.teamTools={'acme-wiki':{looked_at:empty?null:1796400000,items:empty?[]:[tool('search_docs','Finds pages by words',true,true,['words','area']),
   tool('read_page','Opens one page with its comments',true,true,['page'],bad?{description:'Opens one page with its comments and its older versions',hash:'h_read_page_2',state:'changed',ticked_as:{name:'read_page',description:'Opens one page with its comments',inputSchema:{type:'object',properties:{page:{type:'string'}}},hash:'h_read_page'}}:{}),
   tool('list_spaces','Lists the areas the account can see',true,true,[]),tool('write_page','Makes or changes a page',false,null,['page','text']),tool('delete_page','Deletes a page',false,null,['page']),
   tool('invite_user','Invites a person to an area',false,null,['email','area'],bad?{state:'new'}:{}),tool('run_script','Runs a script on the wiki',false,null,['script'],{cannot:'Its description has characters nobody can see.'})]}};
  const call=(at,workspace,tool,result,code)=>({call:'mc_demo',at:'2026-11-28T'+at+':00Z',workspace,server:'acme-wiki',tool,result,code:code||null,ms:120,sent:90,received:900,args:'00',count:1});
  state.teamCalls=empty?[]:[call('12:41','ws_demo_c','search_docs','ok'),call('12:40','ws_demo_c','read_page','ok'),call('12:22','ws_demo_d','(not allowed)','refused','tool_off'),call('11:58','ws_demo_a','read_page','unknown','maybe_done'),call('11:02','ws_demo_a','search_docs','ok')];
 };
 if(options.has('team'))state.seedTeam(options.get('team')||'ok');
 const teamList=()=>({items:state.teams.map(t=>{const l=state.teamTools[t.name]||{looked_at:null,items:[]};return {...t,tools:{ticked:l.items.filter(i=>i.ticked).length,looked_at:l.looked_at,differ:l.items.filter(i=>['new','changed','gone'].includes(i.state)).length}}}).sort((a,b)=>a.name.localeCompare(b.name))});
 // The answers of /admin/api/mcp-shared… (contracts/relay-api.md): [status, value], or null for another path
 const teamAnswer=(method,path,body,q)=>{
  if(path==='/mcp-shared-log'){const l=state.teamCalls.filter(c=>c.server===q.get('server')),from=Number(q.get('before'))||0,n=Number(q.get('limit'))||100;return [200,{items:l.slice(from,from+n),next:from+n<l.length?from+n:null}]}
  if(path==='/mcp-shared')return [200,teamList()];
  const m=path.match(/^\/mcp-shared\/([^/]+)(\/.*)?$/);if(!m)return null;
  const n=decodeURIComponent(m[1]),rest=m[2]||'',t=state.teams.find(t=>t.name===n),l=state.teamTools[n]??={looked_at:null,items:[]};
  if(!rest&&method==='PUT'){const had=state.shared.mcp.includes(n);if(!/^https:\/\/[^/?#@\s]+\.[^/?#@\s]+(\/[^?#\s]*)?$/.test(body.url))return [422,{message:'`url` must be the server\'s public https address, such as https://mcp.example.com/mcp.'}];
   if(!t&&had&&!body.replace)return [409,{message:'Another shared server has this name. Remove it first or take another name.'}];
   if(had){state.shared.mcp=state.shared.mcp.filter(x=>x!==n);for(const a of Object.values(state.shared.assign))a.mcp=a.mcp.filter(x=>x!==n)}
   if(t){if(t.url!==body.url){Object.assign(t,{url:body.url,signed_in:'no',workspaces:[]});state.teamTools[n]={looked_at:null,items:[]}}}else state.teams.push({name:n,label:n,url:body.url,on:false,signed_in:'no',workspaces:[],own_client:null,updated_at:0});return [200,teamList()]}
  if(!t)return [404,{message:'No such server.'}];
  if(!rest&&method==='DELETE'){state.teams=state.teams.filter(x=>x!==t);delete state.teamTools[n];return [204,{}]}
  if(rest==='/on'){t.on=body.on;return [200,teamList()]}
  if(rest==='/key'){if(String(body.key||'').length<16)return [422,{message:'`key` is the key alone, one word of 16 to 4096 letters, digits and symbols.'}];Object.assign(t,{signed_in:'key',header:(body.header||'authorization').toLowerCase()});return [200,teamList()]}
  if(rest.startsWith('/workspaces/')){const ws=rest.split('/')[2];t.workspaces=t.workspaces.filter(x=>x!==ws);if(method==='PUT')t.workspaces.push(ws);return [200,teamList()]}
  if(rest==='/tools'&&method==='PUT'){const on=l.items.filter(i=>i.ticked).map(i=>i.name+(i.ticked_as||i).hash).sort().join();
   if(body.had&&body.had.map(p=>p.name+p.hash).sort().join()!==on)return [409,{message:'A tool changed since you looked at the list. Look again.'}];
   for(const i of l.items){const p=body.tools.find(p=>p.name===i.name);if(p&&p.hash===i.hash)delete i.ticked_as;i.ticked=!!p;if(i.state!=='gone')i.state=p?(i.ticked_as?'changed':'same'):'not_ticked'}l.items=l.items.filter(i=>i.state!=='gone'||i.ticked);return [200,{name:n,...l}]}
  if(rest==='/tools')return [200,{name:n,newer:true,...l}];
  if(rest==='/tools/look'){if(!l.items.length){const was=state.teams;state.seedTeam('ok');const seen=state.teamTools['acme-wiki'];state.teams=was;state.teamCalls=[];seen.items.forEach(i=>{i.ticked=false;i.state='not_ticked'});state.teamTools[n]=seen}return [200,{name:n,...state.teamTools[n]}]}
  const how=options.get('signin')||state.signin.how||'account',issuer='https://login.acme.example';
  if(rest==='/signin/look')return how==='none'?[409,{message:'This server does not say where to sign in.'}]:[200,{issuer,page:'login.acme.example',return_address:'https://relay.example/mcp/return/team/acme',client:how==='needed'?'needed':'by_itself'}];
  if(rest==='/signin'&&method==='POST'){state.signin.open='si_'+(state.signin.n=(state.signin.n||0)+1);state.signin.sent=body;state.signin.asked=0;return [201,{id:state.signin.open,url:issuer+'/authorize?demo',issuer,expires_in:600}]}
  if(rest==='/signin'&&method==='DELETE'){for(const k of ['account','signs_in_at','renews','ends_at','header'])delete t[k];const cancelled=t.signed_in==='account'&&!state.signin.keeps;t.signed_in='no';return [200,{cancelled}]}
  if(rest.startsWith('/signin/')){if(rest.split('/')[2]!==state.signin.open)return [404,{message:'No such sign-in is waiting. Start again.'}];
   if(method==='DELETE'){state.signin.open=null;return [204,{}]}
   if(method==='POST'){state.signin.open=null;Object.assign(t,{signed_in:'account',account:how==='unnamed'?null:'orch-team@acme.example',signs_in_at:issuer,renews:true,ends_at:null});return [200,teamList()]}
   if(options.has('waiting')||state.signin.hold||state.signin.asked++<1)return [200,{state:'waiting'}];
   return [200,how==='failed'?{state:'failed',message:'The service did not allow the sign-in.'}:{state:'account',account:how==='unnamed'?null:'orch-team@acme.example'}]}
  return null};
 // ?many: 48 workspaces for the Workspaces table's filters and pages (ORCH-3439, layout A of ORCH-3440).
 if(options.has('many'))state.workspaces.push(...Array.from({length:46},(_,i)=>{const t=['Sales','Support','Finance','Research'][i%4],n=['Backend','Reports','Pricing','Website','Payroll','Newsletter'][i%6];
  return {...state.workspaces[0],id:'ws_many_'+i,name:t+' · '+n+' '+(1+Math.floor(i/12)),group:i%3?'g_work':'g_private',online:i%5!==2,last_seen:stamp,unread:i%7===3?i:0,orch_version:'33',phone_outdated:i%9===4,dashboard_url:i%4===1?null:'https://ws'+i+'.example.com'}}));
 if(options.has('pending'))state.workspaces[0].pending={description:'Campaigns and customer reports',tags:['team'],rev:1};
 // Partners (ORCH-3384) and their links (ORCH-3386): one of every state a link can have.
 const code=c=>Array(8).fill(c).join(' '),link=(id,ours,theirs,o)=>({id,mine:true,ours:ours&&{id:ours,name:state.workspaces.find(w=>w.id===ours)?.name},theirs:theirs&&{id:'ws_'+theirs.toLowerCase(),name:theirs},send:true,receive:true,their_send:true,their_receive:true,passes_out:true,passes_in:true,state:'live',refused:null,linked_before:false,...o});
 state.partners=[{id:'pt_acme',name:'Acme AG',origin:'https://relay.acme.example',relay_id:'rl_acmeacme00',label:null,state:'active',shown:'connected',ours_ok:true,paused_us:false,paused_them:false,their_code:code('K8WD'),our_code:code('2MXA'),created_at:stamp,accepted_at:stamp,last_ok_at:stamp,last_fail:null,offers:1,
  log:[{at:stamp,dir:'out',type:'text',result:'delivered',from:'ws_demo_a@rl_ours000000',to:'ws_procurement@rl_acmeacme00'},{at:stamp,dir:'in',type:'text',result:'refused',why:'no_link',from:'ws_support@rl_acmeacme00',to:'ws_demo_b@rl_ours000000'},{at:stamp,dir:'admin',type:'link',result:'ok',why:'both ways'}],
  links:[link('fl_1','ws_demo_a','Procurement'),link('fl_2','ws_demo_b','Support',{receive:false,passes_in:false}),link('fl_3',null,'Engineering',{mine:false,send:false,receive:false,passes_out:false,passes_in:false,state:'offer'}),link('fl_4','ws_demo_b',null,{their_send:false,their_receive:false,passes_out:false,passes_in:false,state:'waiting_them'})]}];
 window.portalDemo=state;
 window.fetch=async(url,options={})=>{
  const u=new URL(url,location.href),path=u.pathname.replace('/admin/api',''),method=options.method||'GET',body=typeof options.body==='string'?JSON.parse(options.body):{};
  let value=null,status=200;
  if(!u.pathname.startsWith('/admin/api/'))throw Error('This preview only uses demo data.');
  const team=teamAnswer(method,path,body,u.searchParams);
  if(team)[status,value]=team;
  else if(method==='GET'){
   if(path==='/workspaces')value={items:state.workspaces};
   else if(path==='/old-browser-links')value={count:0,url:'https://relay.example/app',ends:null,ended:true};
   else if(path==='/history')value={items:[]};
   else if(path==='/relay-card')value={state:'ready',name:state.relay_name||'relay.example',origin:'https://relay.example',fingerprint:code('2MXA'),relay_id:'rl_ours000000',card_served:true};
   else if(path==='/partners')value={items:state.partners,invites:[],blocks:[],our_code:code('2MXA')};
   else if(path.startsWith('/partners/'))value=state.partners.find(p=>p.id===path.split('/')[2])||null;
   else if(path==='/version')value=state.version||{version:'0.2.0',commit:'1a2b3c4d',latest:'0.3.0',newer:true,checked_at:1796400000,command:'sudo /opt/orch/bin/orch-server-update relay'};
   // ORCH-3440: with limit the relay answers one page, searched and filtered (contracts/relay-signin.md, relay-api.md)
   else if(path==='/phones'){const sp=u.searchParams,named=p=>({...p,person_name:state.people.find(x=>x.id===p.person)?.name||null});if(!sp.has('limit'))value={items:state.phones.map(named),next:null};else{const word=(sp.get('q')||'').toLowerCase(),st=p=>p.kind==='computer'&&p.paired===false?'offline':p.paired===false?'waiting':p.online?'online':Date.parse(p.last_seen||0)<Date.now()-7*864e5?'away':'offline';
    let list=state.phones.map(named).filter(p=>(!sp.get('kind')||p.kind===sp.get('kind'))&&(!word||[p.name,p.person_name||''].some(x=>x.toLowerCase().includes(word))));const counts={all:list.length,online:list.filter(p=>st(p)==='online').length,offline:list.filter(p=>st(p)!=='online'&&st(p)!=='waiting').length,waiting:list.filter(p=>st(p)==='waiting').length,away:list.filter(p=>st(p)==='away').length};
    if(sp.get('state'))list=list.filter(p=>sp.get('state')==='offline'?['away','offline'].includes(st(p)):st(p)===sp.get('state'));const off=Number(sp.get('offset'))||0,lim=Math.min(100,Math.max(1,Number(sp.get('limit'))||15));value={items:list.slice(off,off+lim),next:null,total:list.length,offset:off,limit:lim,counts}}}
   else if(path==='/mac-blocks')value={items:state.left_blocks};
   else if(path==='/people'){const sp=u.searchParams;if(!sp.has('limit'))value=state.people;else{const word=(sp.get('q')||'').toLowerCase();
    let list=state.people.filter(p=>(!word||[p.name,p.email||''].some(x=>x.toLowerCase().includes(word)))&&(!sp.get('ws')||p.workspaces?.[sp.get('ws')])).sort((a,b)=>a.name.localeCompare(b.name));const set=list.filter(p=>p.set_up).length,counts={all:list.length,set_up:set,waiting:list.length-set};
    if(sp.get('state'))list=list.filter(p=>sp.get('state')==='set_up'?p.set_up:!p.set_up);const off=Number(sp.get('offset'))||0,lim=Math.min(100,Math.max(1,Number(sp.get('limit'))||15));value={items:list.slice(off,off+lim),total:list.length,offset:off,limit:lim,counts}}}
   else if(/^\/people\/[^/]+$/.test(path)){value=state.people.find(p=>p.id===path.split('/').pop())||null;if(!value){status=404;value={message:'No such person.'}}}
   else if(path==='/messages/busiest')value={items:[{from:'ws_demo_a',to:'ws_demo_b',messages:3}]};
   else if(path==='/signin/providers')value=[];
   else if(path==='/groups')value={items:state.groups};
   else if(path==='/subscribers'||path==='/webhooks'||path==='/allows')value={items:[]};
   else if(path==='/rules')value={rules:state.rules||[]};
   else if(path==='/messages')value={items:state.messages.filter(m=>(!u.searchParams.get('id')||m.id===u.searchParams.get('id'))&&(!u.searchParams.get('q')||JSON.stringify(m).toLowerCase().includes(u.searchParams.get('q').toLowerCase()))),next:null,hidden:0};
   else if(path==='/problems')value={items:state.problems,readers:state.readers};
   else if(path==='/problems/pb_demo')value=state.problems[0];
   else if(path==='/shared')value=state.shared;
   else if(path==='/gateways')value={items:state.gateways||[],kinds:['anthropic','databricks','foundry','openai']};
   else if(path==='/idle-limits')value=state.idle;
   else if(path==='/voice')value={...state.voice,service:serviceNow()};
   else if(path==='/voice/service')value=serviceNow();
   else if(path==='/signing-keys')value={workspaces:state.signatures,require_signed:state.require_signed};
  }else if(method==='POST'&&path.includes('/profile/')){const w=state.workspaces.find(w=>w.id===path.split('/')[2]);if(w?.pending){if(path.endsWith('/approve'))Object.assign(w,{description:w.pending.description,tags:w.pending.tags});w.pending=null;value={}}}
  // ORCH-4504: a phone code is made for a person and reaches what the person may
  else if(method==='POST'&&path==='/phones'){const who=state.people.find(x=>x.id===body.person);if(!who){status=422;value={message:'Pick the person this phone belongs to.'}}else{const id='ph_demo'+state.phones.length;state.phones.push({id,name:body.name,kind:'phone',paired:false,online:false,workspaces:who.devices===false?[]:Object.keys(who.workspaces||{}),person:who.id});who.phones=[...(who.phones||[]),id];value={phone_id:id,kind:'phone',link:'orch://pair?relay=https%3A%2F%2Frelay.example&code=pc_demo',qr_svg:'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200"><rect width="200" height="200" fill="white"/><rect x="20" y="20" width="60" height="60"/><rect x="120" y="20" width="60" height="60"/><rect x="20" y="120" width="60" height="60"/></svg>'}}}
  else if(method==='PATCH'&&path.startsWith('/phones/')){value=state.phones.find(p=>p.id===path.split('/').pop());if(value)Object.assign(value,body)}
  else if(method==='PATCH'&&path.startsWith('/workspaces/')){value=state.workspaces.find(w=>w.id===path.split('/').pop());if(value)Object.assign(value,body)}
  else if(method==='PATCH'&&path.startsWith('/groups/')){value=state.groups.find(g=>g.id===path.split('/').pop());if(value){const before={...value.defaults};Object.assign(value,body,{defaults:{...value.defaults,...body.defaults}});for(const [k,on] of Object.entries(body.defaults||{}))if(on&&!before[k])for(const w of state.workspaces.filter(w=>w.group===value.id)){const a=state.shared.assign[w.id]??={credentials:[],mcp:[],skills:[]};a[k]=[...new Set([...(a[k]||[]),...state.shared[k].map(i=>i.name||i).filter(n=>n!=='orch-transcription')])]}}}
  else if(method==='PUT'&&path==='/relay-card'){state.relay_name=body.name;value={state:'ready',name:body.name||'relay.example'}}
  else if(method==='PUT'&&path==='/problems/readers'){state.readers=body.workspaces;value={readers:state.readers}}
  else if(method==='PATCH'&&path==='/problems/pb_demo'){Object.assign(state.problems[0],body);value=state.problems[0]}
  else if(method==='PUT'&&path.startsWith('/shared/assign/')){state.shared.assign[path.split('/').pop()]=body;value={added:[],missing:[]}}
  else if((method==='PUT'||method==='DELETE')&&/^\/shared\/(credentials|mcp|skills)\/[^/]+$/.test(path)){const [,,kind,raw]=path.split('/'),n=decodeURIComponent(raw),list=state.shared[kind],had=list.some(i=>(i.name||i)===n);
   if(method==='DELETE'){state.shared[kind]=list.filter(i=>(i.name||i)!==n);for(const a of Object.values(state.shared.assign))a[kind]=(a[kind]||[]).filter(x=>x!==n);if(n==='orch-transcription')state.shared.meeting_service=null;value={}}
   else{if(n==='orch-transcription')state.shared.meeting_service={url:body.value.url};else if(kind==='skills'){const old=list.find(i=>i.name===n);if(old){old.version++;old.shown_version=String(old.version)}else list.push({name:n,version:1,shown_version:'1',header:{}})}else if(!had)list.push(n);
    if(!had&&n!=='orch-transcription')for(const w of state.workspaces){const g=state.groups.find(g=>g.id===w.group);if(g?.defaults?.[kind]){const a=state.shared.assign[w.id]??={credentials:[],mcp:[],skills:[]};a[kind].push(n)}}
    if(!had&&n==='orch-transcription')state.shared.credentials.push(n);value={}}}
  else if(method==='PUT'&&path==='/voice'){if(body.deepgram_key)state.voice.deepgram={set:true,last4:body.deepgram_key.slice(-4)};if(typeof body.tts_enabled==='boolean')state.voice.tts_enabled=body.tts_enabled;value={...state.voice,service:serviceNow()}}
  else if(method==='DELETE'&&path==='/voice'){state.voice.deepgram={set:false,last4:null};value={}}
  // The transcription service (ORCH-2822, one place since ORCH-3437): the same checks as PUT /admin/api/voice/service
  // (contracts/relay-api.md), else 422; it is saved as the shared item orch-transcription.
  else if(method==='PUT'&&path==='/voice/service'){const url=String(body.url||'').trim().replace(/\/+$/,''),token=String(body.token||'').trim();
   if(!/^https?:\/\/[^/?#@\s]+$/.test(url)){status=422;value={message:'`url` must be the service address, such as http://transcription.example:8104, and `token` the service key (ort_ and 43 characters) from orch-transcription token add.'}}
   else if(!/^ort_[A-Za-z0-9_-]{43}$/.test(token)){status=422;value={message:'`token` must be the service token (ort_ and 43 characters) from orch-transcription token add.'}}
   else{state.shared.meeting_service={url};if(!state.shared.credentials.includes('orch-transcription'))state.shared.credentials.push('orch-transcription');value=serviceNow()}}
  else if(method==='DELETE'&&path==='/voice/service'){state.shared.credentials=state.shared.credentials.filter(n=>n!=='orch-transcription');for(const a of Object.values(state.shared.assign))a.credentials=(a.credentials||[]).filter(x=>x!=='orch-transcription');state.shared.meeting_service=null;value={}}
  // Model gateways (ORCH-4377): the same address rules as PUT /admin/api/gateways/<name> (contracts/relay-api.md), else 422
  else if(method==='PUT'&&/^\/gateways\/[^/]+$/.test(path)){const n=decodeURIComponent(path.split('/')[2]),url=String(body.url||'').trim().replace(/\/+$/,'');state.gateways??=[];
   if(!/^https:\/\/[^/?#@\s]+\.[^/?#@\s]+(\/[^?#\s]*)?$/.test(url)||/^https:\/\/(localhost|127\.|10\.|192\.168\.|169\.254\.)/.test(url)){status=422;value={message:'`url` must be the gateway\'s https address, such as https://gateway.example.com.'}}
   else if(body.kind!=='openai'&&!Object.keys(body.models||{}).length){status=422;value={message:'Name at least one model the gateway has: `models.sonnet` for example.'}}
   else{const g=state.gateways.find(g=>g.name===n);if(g)Object.assign(g,{kind:body.kind,url,models:body.models||{}});else state.gateways.push({name:n,credential:'gateway-'+n,kind:body.kind||'anthropic',url,models:body.models||{},headers:[],updated_at:0,keys:[]});value={items:state.gateways}}}
  else if(method==='DELETE'&&/^\/gateways\/[^/]+$/.test(path)){const n=decodeURIComponent(path.split('/')[2]);state.gateways=(state.gateways||[]).filter(g=>g.name!==n);value={}}
  else if((method==='PUT'||method==='DELETE')&&/^\/gateways\/[^/]+\/keys\/[^/]+$/.test(path)){const [,,raw,,ws]=path.split('/'),g=(state.gateways||[]).find(g=>g.name===decodeURIComponent(raw));
   if(!g){status=404;value={message:'No such gateway.'}}else{g.keys=g.keys.filter(k=>k.ws!==ws);if(method==='PUT')g.keys.push({ws,set_at:0});value={items:state.gateways}}}
  else if(method==='POST'&&path==='/people'){value={id:'rp_demo'+state.people.length,name:body.name,email:body.email,created:stamp,set_up:false,workspaces:body.workspaces||{},links:[],phones:[],setup_url:'https://relay.example/signin/setup#demo-setup-link'};state.people.push(value)}
  else if(method==='POST'&&/^\/people\/[^/]+\/reset$/.test(path)){const p=state.people.find(p=>p.id===path.split('/')[2]);if(p){p.set_up=false;value={...p,setup_url:'https://relay.example/signin/setup#demo-setup-link'}}}
  else if(method==='PUT'&&/^\/workspaces\/[^/]+\/web-app$/.test(path)){const w=state.workspaces.find(w=>w.id===path.split('/')[2]);if(w){w.web_app={...w.web_app,on:!!body.on,by:'admin',at:stamp};value=w.web_app}}
  // ORCH-4450: May use a person's Mac, and a person's Macs (Sign out, Block, Unblock)
  else if(method==='PUT'&&/^\/workspaces\/[^/]+\/mac$/.test(path)){const w=state.workspaces.find(w=>w.id===path.split('/')[2]);if(w){w.mac={...w.mac,on:!!body.on,by:'admin',at:stamp};value=w.mac}}
  else if(method==='POST'&&/^\/computers\/[^/]+\/(signout|block)$/.test(path)){const [,,id,what]=path.split('/');state.people.forEach(p=>{const m=(p.macs||[]).find(m=>m.id===id);if(!m)return;if(what==='signout')m.signed_in=false;else{p.macs=p.macs.filter(x=>x!==m);(p.mac_blocks??=[]).push({key:'k_'+id,name:m.name,fingerprint:m.fingerprint,at:stamp})}});value={}}
  // ORCH-4851: blocked Macs whose person was removed
  else if(method==='DELETE'&&/^\/people\/[^/]+\/mac-blocks\/[^/]+$/.test(path)){const [,,pid,,key]=path.split('/');state.left_blocks=state.left_blocks.filter(b=>b.key!==decodeURIComponent(key));const p=state.people.find(p=>p.id===pid);if(p)p.mac_blocks=(p.mac_blocks||[]).filter(b=>b.key!==decodeURIComponent(key));value={}}
  else if(method==='POST'&&/^\/browsers\/[^/]+\/signout$/.test(path)){const id=path.split('/')[2];state.people.forEach(p=>{p.browsers=(p.browsers||[]).filter(b=>b.id!==id)});value={}}
  else if(method==='PATCH'&&path.startsWith('/people/')){value=state.people.find(p=>p.id===path.split('/').pop());if(value){Object.assign(value,body);for(const ph of state.phones)if(ph.person===value.id&&ph.kind==='phone')ph.workspaces=value.devices===false?[]:Object.keys(value.workspaces||{})}}
  else if(method==='DELETE'&&path.startsWith('/people/')){const gone=state.people.find(p=>p.id===path.split('/').pop());state.left_blocks.push(...(gone?.mac_blocks||[]).map(b=>({...b,person:gone.id})));state.people=state.people.filter(p=>p.id!==path.split('/').pop());value={}}
  else if(method==='PUT'&&/^\/phones\/[^/]+\/person$/.test(path)){value=state.phones.find(p=>p.id===path.split('/')[2]);if(value)value.person=body.person}
  else if(method==='PUT'&&/^\/workspaces\/[^/]+\/dashboard$/.test(path)){value=state.workspaces.find(w=>w.id===path.split('/')[2]);if(value){value.dashboard_urls=body.urls;value.dashboard_url=body.urls[0]||null}}
  else if(method==='PUT'&&path==='/rules'){state.rules=body.rules||[];value={rules:state.rules}}
  else if(method==='PUT'&&path==='/idle-limits'){Object.assign(state.idle,body);value=state.idle}
  else if(method==='PUT'&&path==='/signing-keys/settings'){state.require_signed=body.require_signed;value={require_signed:state.require_signed}}
  else if(method==='POST'&&path.endsWith('/block')){const w=state.signatures.find(w=>path.includes(w.workspace));if(w?.key){w.key.state='blocked';value={}}}
  if(value===null){status=400;value={message:'This action is not seeded in the preview. Use the local relay demo for this check.'}}
  const text=JSON.stringify(value);return {ok:status<300,status,text:async()=>text,json:async()=>JSON.parse(text)};
 };
})();
