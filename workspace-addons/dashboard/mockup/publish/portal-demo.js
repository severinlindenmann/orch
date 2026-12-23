/* In-memory data for the product portal. Never forwards a request to a server. */
(()=>{
 const options=new URLSearchParams(location.search);
 try{sessionStorage.setItem('orch_admin','demo')}catch{}
 if(options.has('peer'))document.querySelector('meta[name="relay-admin-url"]').content=new URL('../relay/portal.html',location.href).href;
 const state={workspaces:[{id:'ws_demo_a',name:'Marketing',description:'Campaigns and reports',tags:['team'],files:3,apps:0,rights:{permanent:false,files:true,apps:true,raw:options.has('raw'),public:true},pending:{description:'Campaigns and customer reports',tags:['team'],rev:1}},{id:'ws_demo_b',name:'Studio',description:'Design work',tags:[],files:0,apps:0,rights:{files:true,apps:true,public:false}}],files:[0,1,2].map((n)=>({id:'file_'+n,workspace:'ws_demo_a',size:2831155,preview:n===1?'photo':null,...(options.has('raw')&&n===2?{raw:true}:{}),created_at:`2026-11-28T1${n}:02:00Z`,expires_at:'2026-12-05T12:00:00Z'})),apps:[]};
 if(options.has('empty'))state.workspaces=[];
 if(options.has('long'))state.workspaces[0].description='A long workspace description '.repeat(10);
 window.portalDemo=state;
 window.fetch=async(url,opts={})=>{
  const u=new URL(url,location.href),p=u.pathname.replace('/admin/api',''),method=opts.method||'GET',body=opts.body?JSON.parse(opts.body):{};
  if(!u.pathname.startsWith('/admin/api/'))throw Error('Demo requests only.');
  let value=null,status=200;
  if(options.has('error'))return {status:503,ok:false,json:async()=>({})};
  if(method==='GET'&&['/workspaces','/files','/apps'].includes(p))value={items:state[p.slice(1)],next:null};
  else if(method==='GET'&&p==='/version')value=state.version||{version:'0.2.0',commit:'1a2b3c4d',latest:'0.3.0',newer:true,checked_at:1796400000,command:'sudo /opt/orch/bin/orch-server-update publish'};
  else if(method==='PATCH'&&p.startsWith('/workspaces/')){value=state.workspaces.find(w=>w.id===p.split('/').pop());if(value)Object.assign(value,body)}
  else if(method==='POST'&&p.includes('/profile/')){const w=state.workspaces.find(w=>w.id===p.split('/')[2]);if(w?.pending){if(p.endsWith('/approve'))Object.assign(w,{description:w.pending.description,tags:w.pending.tags});w.pending=null;value={}}}
  else if(method==='DELETE'&&/^\/files\/[^/]+\/preview$/.test(p)){state.files.find(f=>f.id===p.split('/')[2]).preview=null;value={}}
  else if(method==='DELETE'&&p.startsWith('/files/')){state.files=state.files.filter(f=>f.id!==p.split('/').pop());state.workspaces[0].files=state.files.length;value={}}
  if(value===null){status=400;value={message:'This action is not seeded. Use the local publish demo for this check.'}}
  return {status,ok:status===200,json:async()=>JSON.parse(JSON.stringify(value))};
 };
})();
