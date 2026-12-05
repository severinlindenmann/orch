/* Demo data for the real relay portal. No request leaves this in-memory fixture. */
(() => {
 const options=new URLSearchParams(location.search);
 if(options.has('peer'))document.querySelector('meta[name="publish-admin-url"]').content=new URL('../publish/portal.html',location.href).href;
 const stamp='2026-11-28T12:00:00Z';
 const state={
  workspaces:[{id:'ws_demo_a',name:'Marketing',group:'g_work',online:true,unread:0,last_seen:stamp,last_contact:stamp,days_left:30,idle_warning:false,unlinked_at:null,tags:[],orch_version:'33'},{id:'ws_demo_b',name:'Studio',group:'g_private',online:false,unread:1,last_seen:stamp,last_contact:stamp,days_left:2,idle_warning:true,unlinked_at:null,tags:[]}],
  phones:[{id:'ph_demo',name:'Demo phone',kind:'phone',paired:true,online:true,workspaces:['ws_demo_a'],last_seen:stamp,last_contact:stamp,days_left:7,idle_warning:false,orch_version:'iOS 1.4 (212)'}],
  groups:[{id:'g_work',name:'Work',colour:'teal',defaults:{skills:true,credentials:true,mcp:true},gives:{},talk:true},{id:'g_private',name:'Private',colour:'violet',defaults:{skills:true,credentials:true,mcp:true},gives:{},talk:false}],
  messages:[{id:'m_phone',to:'ph_demo',acked:false},{id:'m_wait',to:'ws_demo_b',acked:false},{id:'m_pickup',to:'ws_demo_b',acked:true}].map(m=>({...m,from:'ws_demo_a',type:'text',body:{text:'Please review the demo report.'},created_at:stamp})),
  problems:[{id:'pb_demo',from_name:'Marketing',status:'new',note:'The report could not be opened. Please check the attachment and let us know when it is ready.',shared_at:stamp,files:0,problems:[],summary:'Demo report',expected:'Open the report'}],
  idle:{phone_days:7,workspace_days:30,phone_warn_days:3,workspace_warn_days:3},
  readers:['ws_demo_a'],shared:{credentials:[],mcp:[],skills:[],assign:{}},require_signed:false,
  signatures:[{workspace:'ws_demo_a',name:'Marketing',key:{state:'active',fingerprint:'DEMO DEMO DEMO DEMO DEMO DEMO DEMO DEMO',registered_at:stamp,key_id:'demo-key'}},{workspace:'ws_demo_b',name:'Studio',key:null}]
 };
 if(options.has('meeting'))Object.assign(state.shared,{credentials:['orch-transcription'],assign:{ws_demo_a:{skills:[],mcp:[],credentials:['orch-transcription']}},meeting_service:{url:'http://transcription.example:8104'}});
 if(options.has('pending'))state.workspaces[0].pending={description:'Campaigns and customer reports',tags:['team'],rev:1};
 window.portalDemo=state;
 window.fetch=async(url,options={})=>{
  const u=new URL(url,location.href),path=u.pathname.replace('/admin/api',''),method=options.method||'GET',body=options.body?JSON.parse(options.body):{};
  let value=null,status=200;
  if(!u.pathname.startsWith('/admin/api/'))throw Error('This preview only uses demo data.');
  if(method==='GET'){
   if(path==='/workspaces')value={items:state.workspaces};
   else if(path==='/version')value=state.version||{version:'0.2.0',commit:'1a2b3c4d',latest:'0.3.0',newer:true,checked_at:1796400000,command:'sudo /opt/orch/bin/orch-server-update relay'};
   else if(path==='/phones')value={items:state.phones};
   else if(path==='/groups')value={items:state.groups};
   else if(path==='/subscribers'||path==='/webhooks'||path==='/allows')value={items:[]};
   else if(path==='/rules')value={rules:[]};
   else if(path==='/messages')value={items:state.messages.filter(m=>(!u.searchParams.get('id')||m.id===u.searchParams.get('id'))&&(!u.searchParams.get('q')||JSON.stringify(m).toLowerCase().includes(u.searchParams.get('q').toLowerCase()))),next:null,hidden:0};
   else if(path==='/problems')value={items:state.problems,readers:state.readers};
   else if(path==='/problems/pb_demo')value=state.problems[0];
   else if(path==='/shared')value=state.shared;
   else if(path==='/idle-limits')value=state.idle;
   else if(path==='/voice')value={deepgram:{set:false},tts_enabled:false};
   else if(path==='/signing-keys')value={workspaces:state.signatures,require_signed:state.require_signed};
  }else if(method==='POST'&&path.includes('/profile/')){const w=state.workspaces.find(w=>w.id===path.split('/')[2]);if(w?.pending){if(path.endsWith('/approve'))Object.assign(w,{description:w.pending.description,tags:w.pending.tags});w.pending=null;value={}}}
  else if(method==='PATCH'&&path.startsWith('/phones/')){value=state.phones.find(p=>p.id===path.split('/').pop());if(value)Object.assign(value,body)}
  else if(method==='PATCH'&&path.startsWith('/workspaces/')){value=state.workspaces.find(w=>w.id===path.split('/').pop());if(value)Object.assign(value,body)}
  else if(method==='PATCH'&&path.startsWith('/groups/')){value=state.groups.find(g=>g.id===path.split('/').pop());if(value)Object.assign(value,body,{defaults:{...value.defaults,...body.defaults}})}
  else if(method==='PUT'&&path==='/problems/readers'){state.readers=body.workspaces;value={readers:state.readers}}
  else if(method==='PATCH'&&path==='/problems/pb_demo'){Object.assign(state.problems[0],body);value=state.problems[0]}
  else if(method==='PUT'&&path.startsWith('/shared/assign/')){state.shared.assign[path.split('/').pop()]=body;value={added:[],missing:[]}}
  else if(method==='PUT'&&path==='/idle-limits'){Object.assign(state.idle,body);value=state.idle}
  else if(method==='PUT'&&path==='/signing-keys/settings'){state.require_signed=body.require_signed;value={require_signed:state.require_signed}}
  else if(method==='POST'&&path.endsWith('/block')){const w=state.signatures.find(w=>path.includes(w.workspace));if(w?.key){w.key.state='blocked';value={}}}
  if(value===null){status=400;value={message:'This action is not seeded in the preview. Use the local relay demo for this check.'}}
  const text=JSON.stringify(value);return {ok:status===200,status,text:async()=>text,json:async()=>JSON.parse(text)};
 };
})();
