/* Shared interaction controllers: toast, copy link, menus, tabs/segments, switches.
   Port of mockup/system/components.js without the mockup-only question and phone demos. Page code owns domain actions. */
(()=>{'use strict';const UI=window.UI=window.UI||{},$=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)];
/* Notifications (ORCH-6881, owner picked A "corner stack", 31 Dec): UI.notify({kind,title,detail,name,actions,key,progress})
   is the one call. UI.toast(text, undo, kind) and orch.toast pass their one text to it. Returns the box.
   kind done|info|warning|error|working · name is shown in quotes where the title says {name} · actions: one {label,run} ·
   the same key replaces its own message (a job: working, then done or error) · progress 0 to 1.
   Length: title 2 lines, detail 3; whatever is cut gets Show more and Copy. The pile is at most 40% of the screen and
   never more than the free space, then it scrolls inside. At most 3 show (the newest, then errors, warnings, jobs).
   Place: bottom right, above what a page marks [data-toast-clear] near the bottom (ORCH-1359): bars and small panels;
   a panel over a quarter of the screen high is left out (ORCH-1616), its message box is marked too. "box" (ORCH-6586) is
   a message box: cleared however tall it is, and followed while it grows. A page rule may put the pile at the top; in an
   open dialog it stands above the dialog's buttons.
   Room (ORCH-2485): messages that stay give the page room, body[data-toast-room=bottom|top] and --toast-room
   (interaction.css); ones that go away by themselves take none. A chat always gets it, so its newest answer stays readable. */
const T={items:[],vis:[],front:null,want:null,all:false,bypass:false,seq:0,last:0,timer:0,sig:'',back:null,muted:new Set(),ro:null,press:false,late:0,up:0};
const KIND={done:['circle-check','Done'],info:['circle-info','Note'],warning:['triangle-alert','Warning'],error:['circle-alert','Error'],working:['','Working']};
const mk=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(tag==='button')n.type='button';if(text!==undefined)n.textContent=text;return n};
const calm=()=>typeof matchMedia==='function'&&matchMedia('(prefers-reduced-motion: reduce)').matches;
const tok=(name,or)=>getComputedStyle(document.documentElement).getPropertyValue(name).trim()||or;
const move=(n,frames,dur,ease)=>n.animate?.(frames,{duration:parseFloat(tok('--dur-'+dur,'150'))||150,easing:tok('--ease-'+ease,'ease-out')});
/* the start and the end of a long name, cut at whole words */
const middle=(s,max)=>{const h=Math.floor((max-3)/2);let a=s.slice(0,h),b=s.slice(-h);if(/\s\S{1,8}$/.test(a))a=a.replace(/\s+\S*$/,'');if(/^\S{1,8}\s/.test(b))b=b.replace(/^\S*\s+/,'');return a.trimEnd()+' … '+b.trimStart()};
UI.notifyText=o=>{let title=String(o.title??''),detail=String(o.detail??''),name=o.name?String(o.name):'';
 if(name)title=title.replace('{name}',()=>'“'+name+'”');
 const full=title+(detail?'\n'+detail:'');
 const typed=name&&title.includes(name)&&title.length-name.length<=100;
 if(!detail&&title.length>160&&!typed){let c=title.lastIndexOf(' ',80);if(c<20)c=80;detail='…'+title.slice(c).trimStart();title=title.slice(0,c)+'…';name=''}   // one long text: a short first line, the rest goes on below
 else if(!name)name=title.match(/“([^”]{25,})”/)?.[1]||'';
 let log='';const i=detail.indexOf('\n\n'),isLog=s=>/(^|\n)(\$ |\s{2,}\S|Traceback|\w+Error:)/.test(s);
 if(i>0&&i<=300&&!detail.slice(0,i).includes('\n')&&isLog(detail.slice(i+2))){log=detail.slice(i+2);detail=detail.slice(0,i)}   // the useful sentence shows, the log waits behind Show more
 return {title,detail,log,name,full}};
const undoLike=it=>it.act?.label==='Undo'||it.extra;
const stays=it=>it.kind!=='done'&&it.kind!=='info'||(!!it.act&&!undoLike(it));
const read=it=>it.open||(it.hover&&it.box.matches(':hover'))||(it.box.contains(document.activeElement)&&document.activeElement.matches(':focus-visible'));
const reading=()=>T.items.some(it=>it.shown&&!it.leaving&&read(it));
const weight=it=>it.kind==='error'?(it.seen?2.5:3):it.kind==='warning'?2:it.kind==='working'?1:0;

function toastHost(){let host=$('#ui-toasts');if(!host){host=mk('div','ui-toasts');host.id='ui-toasts';host.setAttribute('role','group');host.setAttribute('aria-label','Notifications');}return host}
/* two hidden lines for a screen reader, always there: each message is said once, with its kind; a job at its start and its end.
   In a closed shadow root: the words are not twice in the page. */
function say(it){const p=mk('p','',KIND[it.kind][1]+': '+[it.t.title,it.t.detail].filter(Boolean).join('. ').slice(0,300)),line=T.lines[it.kind==='error'?1:0];setTimeout(()=>line.append(p),50);setTimeout(()=>p.remove(),5000)}
function sayer(){let n=$('#ui-toast-say');if(!n){n=mk('div','sr-only');n.id='ui-toast-say';const root=n.attachShadow({mode:'closed'});T.lines=['polite','assertive'].map(v=>{const l=mk('div');l.setAttribute('aria-live',v);root.append(l);return l})}return n}
/* the open dialog the person is in, above its buttons; else the page */
UI.toastHome=()=>{const host=$('#ui-toasts')||toastHost(),d=UI.overlay?.top(),row=d?[...d.querySelectorAll(':scope>.actions,:scope>form>.actions,:scope>footer,:scope>form>footer')].pop():null;
 const home=row?row.parentElement:d||document.body;
 if(host.parentElement!==home||(row&&host.nextElementSibling!==row))home.insertBefore(host,row);const n=sayer();if(n.parentElement!==home)home.insertBefore(n,host);host.toggleAttribute('data-in-dialog',!!d);return host};

UI.notify=o=>{o=typeof o==='string'?{title:o}:o||{};const kind=KIND[o.kind]?o.kind:'info',act=(o.actions||[])[0]||null,key=o.key==null?null:String(o.key),t=UI.notifyText(o);
 if(key&&T.muted.has(key)){if(kind==='working')return null;T.muted.delete(key)}   // a job closed by hand stays away until it ends
 let it=T.items.find(i=>!i.leaving&&(key?i.key===key:!i.key&&!i.extra&&!act&&!i.act&&i.kind===kind&&i.t.full===t.full));
 const same=!!it&&!key,job=!!it&&it.kind==='working'&&kind==='working';
 if(!it){it={id:++T.seq,count:0,open:false};build(it);T.items.push(it);if(!reading())T.want=null}
 Object.assign(it,{kind,act,key,t,progress:o.progress??null,count:same?it.count+1:1,at:++T.seq});
 if(!same&&!job){it.seen=false;it.open=false;it.cut=false}
 it.left=undoLike(it)?10000:6000;UI.toastHome();if(!job)say(it);draw();tick();return it.box};
/* more: {name, detail}. name = the words in the message that somebody typed (a long one is shortened in its middle) */
UI.toast=(message,undo,kind,more)=>UI.notify({...more,kind:kind==='ok'?'done':kind==='warn'?'warning':kind||'info',title:message,actions:undo?[{label:undo.label||'Undo',run:undo}]:[]});

/* one box, built once and then only changed in place, so a button that has the focus stays the same button */
function build(it){const b=it.box=mk('div','ui-toast'),r=it.r={ic:mk('span','ui-toast-ic'),text:mk('div','ui-toast-text'),title:mk('p','ui-toast-title'),count:mk('span','badge'),detail:mk('div','ui-toast-detail'),log:mk('div','ui-toast-detail ui-toast-log'),body:mk('div','ui-toast-body'),acts:mk('div','ui-toast-acts'),x:mk('button','btn ghost icon sm ui-toast-x')};
 r.ic.setAttribute('role','img');r.x.title='Dismiss';r.x.innerHTML=window.icon?.('x',16)||'';r.x.append(mk('span','sr-only','Dismiss'));
 r.head=mk('div','ui-toast-head');r.head.append(r.title,r.count);r.body.append(r.detail,r.log);r.text.append(r.head,r.body);b.append(r.ic,r.text,r.acts,r.x);
 r.x.onclick=()=>drop(it,true);
 r.text.onclick=()=>{if(it.small)front(it)};
 b.onpointerenter=()=>{it.hover=true};
 b.onpointerleave=()=>{it.hover=false;it.seen=true;release()};
 b.addEventListener('focusin',()=>{it.seen=true});b.addEventListener('focusout',()=>release());
 b.remove=()=>drop(it,false);
 b.endAction=()=>{it.act=null;draw()};                        // its Undo is over, the message may stay
 /* a button made by the page (Undo with its own steps, Start helper) */
 b.addAction=n=>{it.extra=true;it.left=10000;r.acts.append(n);draw()}}
const release=()=>setTimeout(()=>{if(!reading())draw()},350);
function front(it,key){T.want=it;T.bypass=true;draw();if(key)it.r.x.focus()}
function drop(it,byHand){if(it.leaving)return;const had=it.box.contains(document.activeElement);it.leaving=true;it.open=false;if(byHand&&it.kind==='working'&&it.key)T.muted.add(it.key);
 if(had&&byHand){const i=T.vis.indexOf(it),next=T.vis.slice(i+1).concat(T.vis.slice(0,Math.max(i,0)).reverse()).find(n=>!n.leaving&&n.shown);
  if(next)next.r.x.focus({preventScroll:true});else if(T.back?.isConnected)T.back.focus({preventScroll:true})}   // after Undo or another action the page says where the focus goes
 it.box.inert=true;                                           // a second click while it fades does nothing
 const end=it.end=()=>{if(T.press){it.ended=true;return}T.items=T.items.filter(n=>n!==it);Element.prototype.remove.call(it.box);draw()};
 const a=it.box.isConnected&&!calm()&&move(it.box,{opacity:[1,0],transform:['none','translateY(4px)']},'exit','exit');
 if(!a)return end();a.onfinish=a.oncancel=()=>{if(T.items.includes(it))end()};UI.toastPlace()}

function paint(it,small){const {box,r,t}=it;it.small=small;if(small)it.open=false;
 box.className='ui-toast'+(it.kind==='error'?' error':'');box.dataset.kind=it.kind;box.toggleAttribute('data-small',small);box.toggleAttribute('data-open',it.open);
 if(it.drawn!==it.kind){const [ic,word]=KIND[it.kind];r.ic.innerHTML=ic?window.icon?.(ic,20)||'':'<span class="spinner"></span>';r.ic.setAttribute('aria-label',word);
  if(it.drawn&&!calm())move(r.ic,{opacity:[0,1],transform:['scale(.6)','none']},'settle','enter');
  it.drawn=it.kind}
 /* opened, a long typed text goes under the first line, so the buttons and the x stay while it scrolls */
 const long=it.open&&t.name.length>160&&t.title.includes(t.name),title=long?t.title.endsWith(t.name)?t.title.slice(0,-t.name.length).trim():t.title.replace(t.name,()=>'…'):t.title,detail=long?t.name+(t.detail?'\n'+t.detail:''):t.detail;
 if(r.title.textContent!==title)r.title.textContent=title;
 r.count.hidden=it.count<2;r.count.textContent=it.count>1?it.count+' times':'';
 r.detail.textContent!==detail&&(r.detail.textContent=detail);r.log.textContent!==t.log&&(r.log.textContent=t.log);
 r.detail.hidden=small||!detail;r.log.hidden=small||!t.log||(!it.open&&!!t.detail);r.body.hidden=r.detail.hidden&&r.log.hidden;if(!it.open)r.body.style.maxHeight='';
 if(it.act&&!r.act){r.act=mk('button','btn sm');r.act.onclick=()=>{const run=it.act?.run;drop(it,false);run?.()};r.acts.append(r.act)}
 if(!it.act&&r.act){r.act.remove();r.act=null}
 if(r.act&&r.act.textContent!==it.act.label)r.act.textContent=it.act.label;
 const more=!small&&(it.cut||it.open);
 if(more&&!r.more){r.more=mk('button','btn ghost sm');r.copy=mk('button','btn ghost sm','Copy');
  r.more.onclick=()=>{it.open=!it.open;for(const o of T.items)if(o!==it)o.open=false;T.want=it;T.bypass=true;draw()};
  r.copy.onclick=async()=>{r.copy.textContent=await UI.copyText(it.t.full)?'Copied':'Could not copy';setTimeout(()=>{if(r.copy)r.copy.textContent='Copy'},1600)};r.acts.prepend(r.more,r.copy)}
 if(!more&&r.more){r.more.remove();r.copy.remove();r.more=r.copy=null}
 if(r.more){r.more.textContent=it.open?'Show less':'Show more';r.more.setAttribute('aria-expanded',String(it.open))}
 if(it.open)r.body.tabIndex=0;else r.body.removeAttribute('tabindex');
 r.acts.hidden=!r.acts.childElementCount;
 if(small){r.text.tabIndex=0;r.text.setAttribute('role','button');r.text.setAttribute('aria-expanded','false')}else for(const a of ['tabindex','role','aria-expanded'])r.text.removeAttribute(a);
 if(it.progress!=null){if(!r.bar){r.bar=mk('span','ui-toast-bar');r.bar.setAttribute('role','progressbar');r.bar.setAttribute('aria-valuemin','0');r.bar.setAttribute('aria-valuemax','100');r.bar.append(mk('span'));box.append(r.bar)}
  const p=Math.round(Math.max(0,Math.min(1,it.progress))*100);r.bar.firstChild.style.width=p+'%';r.bar.setAttribute('aria-valuenow',p);r.bar.setAttribute('aria-label',t.title)}
 else if(r.bar){r.bar.remove();r.bar=null}
 box.toggleAttribute('data-stack',!small&&(!r.body.hidden||more||it.two))}
/* on screen and in full: is anything cut, and do the words need two lines (then the buttons get their own row)? */
function measure(it){const {r,box,t}=it,over=n=>!n.hidden&&n.scrollHeight>n.clientHeight+1;it.two=false;box.toggleAttribute('data-stack',!r.body.hidden||!!r.more);
 if(!box.hasAttribute('data-stack')&&r.title.offsetHeight>30){it.two=true;box.setAttribute('data-stack','')}
 let short=false;r.title.textContent=t.title;
 if(t.name&&over(r.title))for(const max of [96,72,56,44,32,24]){if(t.name.length<=max)continue;short=true;r.title.textContent=t.title.replace(t.name,()=>middle(t.name,max));if(!over(r.title))break}
 const said=r.title.textContent,cut=short||over(r.title)||over(r.detail)||over(r.log)||!!(t.detail&&t.log);
 if(cut!==it.cut||it.two){it.cut=cut;paint(it,false);r.title.textContent=said}}

function choose(){const live=T.items.filter(i=>!i.leaving);if(live.length<4)T.all=false;
 const hold=!T.bypass&&reading();let vis;                       // someone is reading one: nothing moves, new ones wait
 if(hold)vis=T.vis.filter(i=>live.includes(i));
 else if(T.all)vis=live;
 else{const newest=live.reduce((a,b)=>!a||b.at>a.at?b:a,null),first=[...new Set([T.bypass&&live.includes(T.want)?T.want:newest,newest])].filter(Boolean);   // the one just opened always stays
  vis=[...first,...live.filter(i=>!first.includes(i)).sort((a,b)=>weight(b)-weight(a)||b.at-a.at)].slice(0,3)}
 vis=[...vis].sort((a,b)=>a.id-b.id);
 T.held=hold;
 const lead=(hold&&vis.includes(T.front)&&T.front)||(vis.includes(T.want)&&T.want)||vis.find(i=>i.open)||[...vis].sort((a,b)=>weight(b)-weight(a)||b.at-a.at)[0]||null;
 return {live,vis,lead,hold}}
function listRow(host,p){let row=$('.ui-toast-more',host);const rest=p.live.length-p.vis.length;
 if(!rest&&!T.all){row?.remove();return null}
 if(!row){row=mk('div','ui-toast-more');row.list=mk('button','btn ghost sm');const all=mk('button','btn ghost sm','Clear all');row.append(row.list,all);
  row.list.onclick=()=>{T.all=!T.all;T.bypass=true;draw()};all.onclick=()=>{for(const i of [...T.items])if(i.kind!=='error'||i.seen)drop(i,true)}}   // an error nobody has read stays
 row.list.textContent=T.all?'Show fewer':'Show '+rest+' more';row.list.setAttribute('aria-expanded',String(T.all));
 if(T.top){if(host.lastChild!==row)host.append(row);return row}if(host.firstChild!==row)host.prepend(row);return null}   // a pile at the top: the row comes last, so nothing moves under the pointer
function draw(){if(T.press){T.late=2;return}const host=toastHost(),was=new Map(T.items.filter(i=>i.box.isConnected).map(i=>[i,i.box.getBoundingClientRect().top]));
 const p=choose();T.bypass=false;T.vis=p.vis;T.front=p.lead;
 for(const it of p.live){it.shown=p.vis.includes(it);if(!it.shown){it.open=false;if(it.box.isConnected)Element.prototype.remove.call(it.box);continue}
  paint(it,it!==p.lead&&!p.vis.some(o=>o!==it&&o.t.title===it.t.title))}        // two with the same first line both show their second
 let at=listRow(host,p);for(const it of [...T.items].sort((a,b)=>b.id-a.id)){if(!it.shown&&!it.leaving)continue;if(it.box.parentElement!==host||it.box.nextElementSibling!==at)host.insertBefore(it.box,at);at=it.box}
 for(const it of p.vis)if(!it.small&&!it.open)measure(it);
 UI.toastPlace(true);
 for(const it of p.vis){const y=was.get(it);if(y===undefined)move(it.box,calm()?{opacity:[0,1]}:{opacity:[0,1],transform:['translateY('+(T.top?-8:8)+'px)','none']},'settle','enter');
  else if(!calm()){const d=y-it.box.getBoundingClientRect().top;if(Math.abs(d)>1)move(it.box,{transform:['translateY('+d+'px)','none']},'settle','move')}}}
/* While a button of the pile is pressed nothing in it moves, and what came meanwhile is drawn after: a press that ends
   beside its button is no click to the browser, so the x did nothing when the pile moved under it (ORCH-6962) */
const slides=()=>T.items.flatMap(i=>i.leaving?[]:i.box.getAnimations?.()||[]);
function press(e){if(e.button||!e.target?.closest?.('#ui-toasts :is(button,[role=button])'))return;clearTimeout(T.up);T.press=true;for(const a of slides())a.pause()}
function unpress(){clearTimeout(T.up);if(!T.press)return;T.press=false;for(const a of slides())if(a.playState==='paused')a.play();
 const late=T.late;T.late=0;for(const i of T.items.filter(i=>i.ended))i.end();if(late>1)draw();else if(late)UI.toastPlace()}
/* the clock: runs only while something shows, stands still while the tab is hidden or someone reads one */
function tick(){if(T.timer)return;T.last=Date.now();T.timer=setInterval(()=>{const now=Date.now(),gone=Math.min(1000,now-T.last);T.last=now;
  if(!T.items.length){clearInterval(T.timer);T.timer=0;T.ro?.disconnect();T.ro=null;return}
  if(!$('#ui-toasts')){UI.toastHome();draw()}                   // the dialog it stood in was taken out of the page
  const sig=$$('[data-toast-clear]').map(n=>{const r=n.getBoundingClientRect();return r.top+','+r.height}).join();if(sig!==T.sig){T.sig=sig;UI.toastPlace()}
  if(document.hidden||reading())return;if(T.held)draw();
  for(const it of [...T.items])if(!it.leaving&&!stays(it)&&(it.left-=gone)<=0)drop(it,false)},250)}

const toastRoom=(at,px)=>{const b=document.body;if(!b)return;if(at){b.dataset.toastRoom=at;b.style.setProperty('--toast-room',px+'px')}else if(b.dataset.toastRoom!==undefined){delete b.dataset.toastRoom;b.style.removeProperty('--toast-room')}};
/* the pile gets `cap` pixels: the opened text scrolls in its box first, then the pile scrolls, from the title of the one in front */
function fit(host,cap,jump){const it=T.items.find(i=>i.open&&i.shown),body=it?.r.body,at=host.scrollTop;host.style.maxHeight='';host.toggleAttribute?.('data-scroll',false);if(body)body.style.maxHeight='';
 let need=host.scrollHeight||0;if(need<=cap)return;
 if(body){const h=body.offsetHeight,room=Math.max(60,cap-(need-h));if(room<h)body.style.maxHeight=room+'px';need=host.scrollHeight;if(need<=cap)return}
 host.style.maxHeight=cap+'px';host.toggleAttribute('data-scroll',true);
 const f=T.front?.box,row=$('.ui-toast-more',host)?.offsetHeight||0;if(!jump||!f){host.scrollTop=at;return}
 const top=f.offsetTop-row-8;host.scrollTop=T.front.open||f.offsetHeight+16>=cap-row?top:Math.max(0,Math.min(top,f.offsetTop+f.offsetHeight+8-cap))}
UI.toastPlace=jump=>{if(T.press){T.late=Math.max(T.late,jump?2:1);return}const host=$('#ui-toasts');if(!host)return toastRoom();host.style.bottom='';const logRoom=px=>{const log=$('.chat-log'),end=log&&log.scrollHeight-log.scrollTop-log.clientHeight<48,b=document.body;if(px){b.dataset.chatRoom='';b.style.setProperty('--chat-room',px+'px')}else if(b?.dataset.chatRoom!==undefined){delete b.dataset.chatRoom;b.style.removeProperty('--chat-room')}if(px&&end)log.scrollTop=log.scrollHeight};
 const vh=document.documentElement.clientHeight||innerHeight,vv=window.visualViewport,kb=vv?Math.max(0,innerHeight-vv.height-vv.offsetTop):0,keys=kb>40&&!(vv.scale>1.05)?kb:0,most=Math.round((vh-keys)*.4);
 if(host.parentElement!==document.body||!host.firstChild){if(host.firstChild){fit(host,most,jump);const row=host.nextElementSibling;host.style.setProperty('--row',(row?.offsetHeight||0)+'px')}logRoom(0);return toastRoom()}
 fit(host,most,jump);let own=host.getBoundingClientRect();if(!own.height)return toastRoom();const keep=!!host.querySelector('.ui-toast:is(.error,[data-kind=warning],[data-kind=working])');
 T.top=own.top<vh-own.bottom;if(T.top){logRoom(0);return toastRoom(keep&&'top',Math.ceil(own.height)+8)}
 let lift=keys?keys+8:0,box=false;
 for(const el of $$('[data-toast-clear]')){const r=el.getBoundingClientRect(),is=el.dataset?.toastClear==='box';if(typeof ResizeObserver==='function'&&T.items.length)(T.ro=T.ro||new ResizeObserver(()=>UI.toastPlace())).observe(el);
  if(!r.width||!r.height||r.bottom<vh*.75-keys||r.right<=own.left||r.left>=own.right||(!is&&(r.top<vh*.3||r.height>vh*.25)))continue;if(is)box=true;lift=Math.max(lift,vh-r.top+8)}
 if(lift>vh-own.bottom){host.style.bottom=lift+'px';const bar=$('.topbar')?.getBoundingClientRect?.(),free=vh-lift-8-(bar?.height&&bar.top>=0?bar.bottom:0);if(free<own.height)fit(host,Math.max(96,Math.min(most,free)),jump);own=host.getBoundingClientRect()}
 logRoom(box?Math.ceil(own.height)+16:0);toastRoom(keep&&!box&&'bottom',Math.ceil(own.height)+16)};
if(typeof addEventListener==='function'){addEventListener('resize',()=>{if(T.items.length)draw()});window.visualViewport?.addEventListener?.('resize',()=>UI.toastPlace());
 addEventListener('pointerdown',press,true);for(const k of ['click','pointercancel','contextmenu'])addEventListener(k,unpress,true);addEventListener('blur',unpress);   // the click comes before its button's own work
 addEventListener('pointerup',()=>{if(T.press)T.up=setTimeout(unpress,50)},true);                                     // let go beside the button: no click comes
 /* before the dialog's own Escape (overlay.js): it closes the message that has the focus, not the dialog */
 addEventListener('keydown',e=>{const it=T.items.find(i=>!i.leaving&&i.box.contains(e.target));if(!it)return;
  if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();drop(it,true)}else if((e.key==='Enter'||e.key===' ')&&it.small&&e.target===it.r.text){e.preventDefault();front(it,true)}},true);
 addEventListener('focusin',e=>{if(!e.target?.closest?.('#ui-toasts'))T.back=e.target})}
document.addEventListener?.('DOMContentLoaded',()=>{UI.toastHome()});   // there before the first message, so a screen reader hears it
/* An action that draws its row again (or removes it) leaves the keyboard on nothing: the next Tab starts at the top. handBack
   gives it to the first of these that is there and on; a person who went on to something else keeps their place (ORCH-6733). */
UI.handBack=(...to)=>{const at=document.activeElement;if(at&&at!==document.body&&at.isConnected&&!at.disabled)return false;const n=to.find(x=>x?.isConnected&&!x.disabled&&x.getClientRects().length);if(!n)return false;n.focus({preventScroll:true});/* only a person at the keyboard is taken to it; the page never jumps for the mouse */if(n.matches(':focus-visible'))n.scrollIntoView({block:'nearest'});return true};
/* Copy text. navigator.clipboard needs https; a dashboard on plain http (a LAN or NetBird address) falls back to select + execCommand,
   and when even that is refused UI.showLink shows the link selected so it can be copied by hand (owner 15 Nov, fb4). Resolves true when copied. */
UI.copyText=async value=>{value=String(value);try{if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(value);return true}}catch{}
const had=document.activeElement;try{const t=document.createElement('textarea');t.value=value;t.setAttribute('readonly','');t.setAttribute('aria-hidden','true');t.style.cssText='position:fixed;top:0;left:0;width:1px;height:1px;opacity:0';(UI.overlay?.top()||document.body).append(t);t.select();t.setSelectionRange(0,value.length);const ok=document.execCommand('copy');t.remove();/* the field took the keyboard: back to where it was (ORCH-6733) */if(had&&had!==document.body&&had.isConnected)had.focus({preventScroll:true});return !!ok}catch{return false}};
UI.showLink=(value,title)=>{value=String(value);const d=document.createElement('dialog');d.className='ui-dialog';d.setAttribute('aria-label',title||'Copy the link');const h=document.createElement('h2');h.textContent=title||'Copy the link';const p=document.createElement('p');p.className='meta';p.textContent='Your browser did not allow copying. The link is selected: press Ctrl+C (Cmd+C on a Mac).';const i=document.createElement('input');i.className='input';i.readOnly=true;i.value=value;i.setAttribute('aria-label','Link');i.addEventListener('focus',()=>i.select());const row=document.createElement('div');row.className='row';const a=document.createElement('a');a.className='btn primary sm';a.textContent='Open link';a.href=value;a.target='_blank';a.rel='noopener noreferrer';row.append(a);const box=document.createElement('div');box.style.cssText='display:grid;gap:12px;padding:20px 16px 16px;width:min(440px,84vw)';row.style.marginTop='4px';box.append(h,p,i,row);d.append(box);d.addEventListener('close',()=>d.remove());document.body.append(d);UI.overlay.open(d);i.focus();i.select();return d};
/* Files from a paste event (a screenshot, a copied file), or []. A generic name like image.png becomes "Screenshot 18-30.png"
   (local time, " (2)" when taken). One place for the chat box and New ticket. */
const pastedNames=new Set();
UI.pastedFiles=event=>{const list=Array.from(event?.clipboardData?.files||[]);return list.map(f=>{if(!/^image\.[a-z0-9]+$/i.test(f.name||''))return f;const t=new Date(),pad=n=>String(n).padStart(2,'0'),ext=f.name.split('.').pop().toLowerCase(),base='Screenshot '+pad(t.getHours())+'-'+pad(t.getMinutes());let name=base+'.'+ext,n=2;while(pastedNames.has(name))name=base+' ('+n++ +').'+ext;pastedNames.add(name);return new File([f],name,{type:f.type,lastModified:f.lastModified})})};
UI.copy=async value=>{if(await UI.copyText(value))UI.toast('Link copied',null,'ok');else UI.showLink(value)};
let openMenu=null;
/* scope (overlay.js: the dialog the person is in): only a menu or select list inside it takes the Escape; one left open
   behind the modal (the gallery's open menu specimens) does not keep the dialog open (ORCH-2979) */
UI.closePopover=scope=>{if(UI.closeSelect?.(scope))return true;if(openMenu?.open&&openMenu.isConnected!==false&&(!scope||scope.contains(openMenu))){const d=openMenu;d.open=false;d.querySelector('summary')?.focus();openMenu=null;return true}return false};
/* A page's redraw takes data-menu-ready and the roles off again: menus() puts them back, but listens to each menu only once
   (ORCH-5752: every page change added three more listeners to each menu of the side bar). The parts are looked up when
   something happens, as a redraw may have replaced them. */
const menusHeard=new WeakSet();
/* What was pressed last, until a key is used. Safari gives a pressed button no focus: it goes to the page around the menu
   (<main tabindex=-1>), which is not leaving the menu; closing then lost the click (ORCH-6543). */
let menuPressed=null;
document.addEventListener('keydown',()=>{menuPressed=null},true);
function menus(){$$('details').filter(d=>d.querySelector('.menu,.menu-pop')||d.matches('.dropdown,.menu')).forEach(d=>{if(d.dataset.menuReady)return;d.dataset.menuReady='true';const trigger=$('summary',d),menu=$('.menu,.menu-pop',d)||d;if(!trigger)return;trigger.setAttribute('aria-haspopup','menu');const items=()=>$$('a[href],button',$('.menu,.menu-pop',d)||d).filter(n=>!n.disabled&&n.getClientRects().length);if(menu!==d&&!menu.hasAttribute('role'))menu.setAttribute('role','menu');const kind=menu===d?'menu':menu.getAttribute('role');if(kind==='menu')$$('a[href],button',menu).forEach(n=>{if(!n.hasAttribute('role'))n.setAttribute('role','menuitem')});else if(kind==='dialog')trigger.setAttribute('aria-haspopup','dialog');else trigger.removeAttribute('aria-haspopup');if(menusHeard.has(d))return;menusHeard.add(d);d.addEventListener('toggle',()=>{$('summary',d)?.setAttribute('aria-expanded',String(d.open));if(d.open){/* a menu inside the open one (the Start choice in a row's menu) leaves that one open (ORCH-5356) */if(openMenu&&openMenu!==d&&!openMenu.contains(d))openMenu.open=false;openMenu=d}else $$('details',d).forEach(n=>{if(n.open&&n.dataset.menuReady)n.open=false})});/* Tab (or a click) that takes focus out of an open menu closes it, as a menu button does (WAI-ARIA APG) */d.addEventListener('focusout',e=>{if(d.open&&e.relatedTarget&&!d.contains(e.relatedTarget)&&!(menuPressed&&d.contains(menuPressed)&&e.relatedTarget.contains(d))){d.open=false;if(openMenu===d)openMenu=null}});d.addEventListener('keydown',e=>{if(!['ArrowDown','ArrowUp','Home','End','Escape'].includes(e.key))return;/* a closed menu leaves Escape to the page or the window around it (ORCH-5117) */if(e.key==='Escape'&&!d.open)return;e.preventDefault();e.stopImmediatePropagation();if(e.key==='Escape'){d.open=false;$('summary',d)?.focus();return}d.open=true;const a=items(),i=a.indexOf(document.activeElement);const n=e.key==='Home'?0:e.key==='End'?a.length-1:(i+(e.key==='ArrowUp'?-1:1)+a.length)%a.length;a[n]?.focus()},true)})}
/* a press outside closes the open menu, and with it each menu around it that the press is also outside of */
document.addEventListener('pointerdown',e=>{menuPressed=e.target;let m=openMenu;while(m&&!m.contains(e.target)){m.open=false;m=m.parentElement?.closest('details[data-menu-ready]')}if(m&&m.open)openMenu=m},true);
/* O-08 (owner, 28 Nov: "a scroll bar and then the menu hidden behind if you click Add"). details.menu-layer: its .menu-pop
   opens in the top layer (a manual popover), so a box that scrolls (the ticket's Properties column) neither cuts it nor
   grows a scroll bar, and no other layer covers it. It starts at its button's left edge, or with data-end it ends at its right edge when the room to its left allows (always kept inside the window), under the
   button, or above it when the room below is too small; the room below ends above the Live bar (--live-pad and what a
   page marks [data-toast-clear]). It follows scroll and resize while open; a list taller than the room scrolls inside. */
const layerFloor=r=>{let floor=innerHeight-(parseFloat(getComputedStyle(document.body).getPropertyValue('--live-pad'))||0);for(const n of $$('[data-toast-clear]')){const b=n.getBoundingClientRect();if(b.width&&b.height&&b.top>innerHeight/2&&b.top<floor&&b.left<r.right&&b.right>r.left)floor=b.top}return floor};
UI.placeMenu=d=>{const pop=d&&$(':scope>.menu-pop',d),s=d&&$(':scope>summary',d);if(!pop||!s||!pop.matches(':popover-open'))return;const r=s.getBoundingClientRect(),w=pop.offsetWidth,below=layerFloor(r)-8-r.bottom-4,above=r.top-12,up=pop.scrollHeight>below&&above>below,room=Math.max(96,up?above:below),hgt=Math.min(pop.scrollHeight,room);Object.assign(pop.style,{position:'fixed',inset:'auto',margin:'0',color:'inherit',maxHeight:room+'px',overflowY:'auto',top:(up?Math.max(8,r.top-4-hgt):r.bottom+4)+'px',left:Math.max(8,Math.min(d.dataset?.end!=null&&r.right-w>=8?r.right-w:r.left,Math.min(document.documentElement.clientWidth,document.documentElement.getBoundingClientRect().width)-w-8))+'px'});pop.dataset.side=up?'up':'down'};
function layer(d){const first=$(':scope>.menu-pop',d);if(d._uiLayer||!first||typeof first.showPopover!=='function')return;d._uiLayer=true;const place=()=>UI.placeMenu(d),off=()=>{removeEventListener('scroll',place,true);removeEventListener('resize',place)};const ro=typeof ResizeObserver==='function'?new ResizeObserver(place):null;let frame=0,was='';/* while open the menu follows its button: the menu grows (the page adds an item) or the button moves (the page fills in above it, no scroll): placed again, so it never slides over its button */const follow=()=>{frame=0;if(!d.open||!d.isConnected)return;const pop=$(':scope>.menu-pop',d);/* a redraw that moves the menu in the page takes it out of the top layer (the browser does): shown again */if(pop&&!pop.matches(':popover-open')){try{pop.showPopover()}catch{}was=''}const s=$(':scope>summary',d)?.getBoundingClientRect(),at=s?Math.round(s.top)+','+Math.round(s.left):'';if(at!==was){was=at;place()}frame=requestAnimationFrame(follow)};const sync=()=>{const pop=$(':scope>.menu-pop',d);ro?.disconnect();cancelAnimationFrame(frame);frame=0;if(!pop)return;pop.setAttribute('popover','manual');if(d.open){if(!pop.matches(':popover-open'))try{pop.showPopover()}catch{}place();off();addEventListener('scroll',place,true);addEventListener('resize',place);ro?.observe(pop);was='';follow()}else{/* the keyboard goes back to the menu's button before the menu leaves (hiding it with the keyboard inside drops the keyboard to the page) */if(pop.contains(document.activeElement))$(':scope>summary',d)?.focus({preventScroll:true});try{pop.hidePopover()}catch{}off()}};d._uiLayerSync=sync;/* a page that closes the menu itself and moves the keyboard on calls it at once */d.addEventListener('toggle',sync);/* the moment it opens (the toggle event comes a frame later) */new MutationObserver(()=>{const pop=$(':scope>.menu-pop',d);if(pop&&d.open!==pop.matches(':popover-open'))sync()}).observe(d,{attributes:true,attributeFilter:['open']});if(d.open)sync()}
document.addEventListener('keydown',e=>{/* the Escape that closed something is taken: a handler further on must not act on it too (ORCH-5117) */if(e.key==='Escape'&&!UI.overlay?.top()&&UI.closePopover())e.preventDefault();const tab=e.target.closest?.('[role=tab]'),group=e.target.closest?.('.segmented,.view-switch,[data-segmented]');const parent=tab?.closest('[role=tablist]')||group;if(!parent||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Home','End'].includes(e.key))return;const a=$$(tab?'[role=tab]':'button,input[type=radio]',parent).filter(b=>!b.disabled),i=a.indexOf(e.target);if(i<0)return;e.preventDefault();e.stopImmediatePropagation();const n=e.key==='Home'?0:e.key==='End'?a.length-1:(i+(['ArrowLeft','ArrowUp'].includes(e.key)?-1:1)+a.length)%a.length;a[n]?.focus();a[n]?.click()},true);
document.addEventListener('click',e=>{const tab=e.target.closest?.('[role=tab]');if(tab){const group=tab.closest('[role=tablist]'),shown=document.getElementById(tab.getAttribute('aria-controls'));$$('[role=tab]',group).forEach(b=>{b.tabIndex=b===tab?0:-1;b.setAttribute('aria-selected',String(b===tab));const panel=document.getElementById(b.getAttribute('aria-controls'));if(panel&&(b===tab||panel!==shown)){panel.hidden=b!==tab;panel.setAttribute('role','tabpanel');if(b.id)panel.setAttribute('aria-labelledby',b.id)}})}},true);
/* data-copy / data-copy-link copy a link (made a full address); data-copy-text copies its words as they are (a folder
   path, an address, a code: ORCH-5143, Copy path copied http://<this page>/Users/... and said "Link copied"). */
UI.copyWords=async value=>{if(await UI.copyText(value))UI.toast('Copied');else UI.toast('Could not copy. Select the text and copy it.',null,'error')};
document.addEventListener('click',e=>{const b=e.target.closest?.('[data-copy],[data-copy-link],[data-copy-text]');if(!b)return;e.preventDefault();e.stopImmediatePropagation();if(b.dataset.copyText!==undefined){UI.copyWords(b.dataset.copyText);return}const value=b.dataset.copy||b.dataset.copyLink;UI.copy(value?new URL(value,location.href).href:location.href)},true);
/* A column that sticks under the top bar and scrolls in itself (the ticket's Properties, Review's list beside the card)
   ends above the Live bar. Its room is counted from where it stands now: body --col-top is its top edge in the window.
   Where the page opens the column stands lower than where it sticks, so a height counted from the sticking place ran
   under the bar (ORCH-2709, ORCH-2686). Measured once a frame at most, after a scroll, a resize or a change of the
   page; no column that sticks = no value (the style sheet's own default counts). */
let colFrame=0;
UI.fitColumns=()=>{colFrame=0;const b=document.body;if(!b)return;const n=$$('.rail-sheet,.review-side').find(n=>n.getClientRects().length&&getComputedStyle(n).position==='sticky'),top=n?Math.max(0,Math.round(n.getBoundingClientRect().top))+'px':'';if(b.style.getPropertyValue('--col-top')===top)return;if(top)b.style.setProperty('--col-top',top);else b.style.removeProperty('--col-top')};
let tabsDue=false;/* a resize also measures the tab rows (ORCH-3742), in the same frame */
const fitSoon=()=>{if(!colFrame&&typeof requestAnimationFrame==='function')colFrame=requestAnimationFrame(()=>{UI.fitColumns();if(tabsDue){tabsDue=false;tabRowsNow()}})};
if(typeof addEventListener==='function'){addEventListener('resize',()=>{tabsDue=true;fitSoon()});addEventListener('scroll',fitSoon,{capture:true,passive:true})}
/* More below (owner picked draft C, ORCH-3495). No scrollbars on the dashboard, so a list that goes on below its edge says
   so: UI.moreBelow(list) puts one row after the list ("3 more below · Usage, Skills"), counted from the rows that are
   below the edge, named by their words; a click moves the list down. UI.moreBelow(null,{page:true,within}) does the same for the
   window as a pill, only while the page has not moved yet. The row is its own row, never on top of one. */
const mbItems=list=>$$(':is(a,button:not([aria-expanded])).nav-item',list).filter(n=>n.getClientRects().length);  // places only: a More (n) or group fold is no place
// The page pill never lies on anything of the page (ORCH-3527: it hid a Review card's Comment button; ORCH-3734: it lay on
// Tickets rows, table headers and add-on pages, and showed on Factory with nothing below). It shows only while real
// content goes on below the window's foot (the foot is above the bars fixed there: Live bar, phone tabs; the page's own
// bottom room for them is not content) and the window can still move down, never on a page that is a frame (an add-on page scrolls inside its frame, which
// the page cannot see into). It goes only where it covers no control, row, header, picture or words: from the foot up
// through the lower half of the window, the first free place; with none it is left out.
const MB_CONTROLS='a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=tab],[tabindex]:not([tabindex="-1"])';
const MB_BUSY=MB_CONTROLS+',tr,th,thead,[role=row],[role=columnheader],[role=gridcell],li,h1,h2,h3,h4,h5,h6,img,svg,canvas,video,iframe,progress,meter,label,.nav-item,.segmented,.cmp-pane';
let mbSeen=null;  // one paint's answers of mbFixed per element (it reads styles up the tree for every point)
const mbFixed=e=>{const path=[];let f=null;for(;e&&e!==document.body&&e!==document.documentElement;e=e.parentElement){if(mbSeen?.has(e)){f=mbSeen.get(e);break}path.push(e);const p=getComputedStyle(e).position;if(p==='fixed'||p==='sticky'){f=e;break}}for(const x of path)mbSeen?.set(x,f);return f};
// the window's foot: above the bars fixed at its bottom edge (read under x, the pill's middle)
const mbFoot=(x,vh)=>{let y=vh;for(let i=0;i<4;i++){const f=mbFixed(document.elementFromPoint(x,y-1));if(!f)break;const t=f.getBoundingClientRect().top;if(t>=y-1||t<vh/2)break;y=t}return y};
// the foot of the page's last content: down the lowest child in the flow (fixed, absolute and hidden ones are no
// content), to a leaf or a box that scrolls by itself; without its bottom padding. A frame there: -Infinity (no pill).
const mbEnd=(root,skip)=>{let e=root;for(let d=0;d<60;d++){if(e.tagName==='IFRAME')return-Infinity;const cs=getComputedStyle(e);if(e!==root&&cs.overflowY!=='visible')break;let best=null,bb=-Infinity;const kids=[...e.children];for(let k=0;k<kids.length;k++){const c=kids[k];if(c===skip)continue;const s=getComputedStyle(c);if(s.display==='contents'){kids.push(...c.children);continue}if(s.position==='fixed'||s.position==='absolute'||s.visibility==='hidden'||s.display==='none')continue;const r=c.getBoundingClientRect();if(!r.width&&!r.height)continue;if(r.bottom>bb){bb=r.bottom;best=c}}if(!best)break;e=best}const cs=getComputedStyle(e);return e.getBoundingClientRect().bottom-parseFloat(cs.paddingBottom||0)-parseFloat(cs.borderBottomWidth||0)};
let mbRange=null;
// true when the point is on something of the page: a control, row, header, picture, words, or anything fixed (a toast)
const mbBusy=(x,y,vh)=>{const e=document.elementFromPoint(x,y);if(!e)return true;if(mbFixed(e))return true;const c=e.closest(MB_BUSY);if(c&&!(c.matches('[tabindex]:not(a,button,input,select,textarea,summary)')&&c.getBoundingClientRect().height>vh/2))return true;for(const n of e.childNodes){if(n.nodeType!==3||!n.data.trim())continue;(mbRange||=document.createRange()).selectNodeContents(n);for(const q of mbRange.getClientRects())if(x>=q.left-2&&x<=q.right+2&&y>=q.top-2&&y<=q.bottom+2)return true}return false};
// free with MB_ROOM px of air around the pill: flush against a tile's words or a card's Before / After / Both switch it still
// lay on their edge and its shadow on the rest (ORCH-4885). Points at most 8 px apart, so no line of small text slips through.
const MB_ROOM=8;
const mbFree=(l,t,w,h,vh)=>{const x1=l+w+MB_ROOM-1,y1=t+h+MB_ROOM-1;for(let y=t-MB_ROOM+1;;y=Math.min(y+8,y1)){for(let x=l-MB_ROOM+1;;x=Math.min(x+8,x1)){if(mbBusy(x,y,vh))return false;if(x>=x1)break}if(y>=y1)return true}};
// paints the page pill: false when it is left out
const mbPage=(btn,root)=>{const vh=document.documentElement.clientHeight||innerHeight,se=document.scrollingElement||document.documentElement;if(se.scrollHeight-vh-se.scrollTop<8)return false;btn.style.bottom='';btn.style.visibility='hidden';mbSeen=new WeakMap();try{const r=btn.getBoundingClientRect(),foot=mbFoot((r.left+r.right)/2,vh);if(mbEnd(root,btn)-foot<24)return false;for(let t=foot-16-r.height;t>=vh/2;t-=6)if(mbFree(r.left,t,r.width,r.height,vh)){btn.style.bottom=Math.round(vh-t-r.height)+'px';return true}return false}finally{btn.style.visibility='';mbSeen=null}};
const mbName=n=>((n.querySelector('.nav-label')||{}).textContent||n.getAttribute('aria-label')||n.textContent||'').trim();
UI.moreBelow=(list,o={})=>{const page=!!o.page,box=page?document.scrollingElement||document.documentElement:list;if(!box)return null;if(box._moreBelow)return box._moreBelow;let btn=page?$('.more-below.more-page'):list.nextElementSibling;if(!btn||!btn.classList.contains('more-below')){btn=document.createElement('button');btn.type='button';btn.className='more-below'+(page?' more-page':'');btn.hidden=true;const chev=document.createElement('span');chev.className='chev';chev.setAttribute('aria-hidden','true');const n=document.createElement('strong'),w=document.createElement('span');btn.append(chev,n,w);if(page)(o.within||document.body).append(btn);else list.after(btn);btn.addEventListener('click',()=>{const h=page?innerHeight:box.clientHeight;(page?window:box).scrollBy({top:Math.round(h*.8),behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'})})}
const paint=()=>{const left=page?0:box.scrollHeight-box.clientHeight-box.scrollTop;let names=[],n=0;if(!page&&left>2){const edge=box.getBoundingClientRect().bottom;for(const it of mbItems(list))if(it.getBoundingClientRect().bottom>edge+4){n++;const w=mbName(it);if(w&&!names.includes(w))names.push(w)}}const show=page?box.scrollTop<8:n>0;btn.hidden=!show;if(!show)return;const lead=page?'More below':n+' more below',rest=(names[0]||'')+(names.length>1?' +'+(names.length-1):'');btn.children[1].textContent=lead;btn.children[2].textContent=rest?'· '+rest:'';const say=lead+(names.length?': '+names.join(', '):'');btn.title=say;if(page&&!mbPage(btn,o.within||document.body))btn.hidden=true};
let f=0;const soon=()=>{if(!f)f=requestAnimationFrame(()=>{f=0;paint()})};(page?window:box).addEventListener('scroll',soon,{passive:true});addEventListener('resize',soon);if(window.ResizeObserver){const ro=new ResizeObserver(soon);ro.observe(page?document.body:box);if(!page)for(const c of box.children)ro.observe(c)}if(window.MutationObserver&&!page)new MutationObserver(soon).observe(box,{childList:true,subtree:true,attributes:true,attributeFilter:['hidden','open']});paint();box._moreBelow=btn;return btn};
/* ORCH-3742: a tab row cut at an edge says so (components.css: .tabs[data-more]). Marks follow the row's scroll; the selected
   tab is brought into view the first time a row is cut (About & updates opened at 320 px) and after each pick; a tap on the
   chevron (the row itself under the pinned end) scrolls the row on by most of its width. A row is measured again when it or a
   tab changes size (a panel opens, a count grows, the row turns visible). */
const flag=(n,k,on)=>{if(on){if(n.dataset[k]===undefined)n.dataset[k]=''}else if(n.dataset[k]!==undefined)delete n.dataset[k]};
const tabReveal=(row,tab)=>{const r=row.getBoundingClientRect(),t=tab.getBoundingClientRect();if(!r.width)return;if(t.left<r.left+40)row.scrollLeft-=r.left+40-t.left;else if(t.right>r.right-56)row.scrollLeft+=t.right-(r.right-56)};
const tabSize=typeof ResizeObserver==='function'?new ResizeObserver(es=>es.forEach(e=>tabRow(e.target.closest?.('.tabs')||e.target))):null;
const tabRow=row=>{if(!row)return;if(tabSize&&!row._tabSize){row._tabSize=true;tabSize.observe(row);for(const c of row.children)tabSize.observe(c)}const room=row.scrollWidth-row.clientWidth,over=room>1&&getComputedStyle(row).overflowX!=='visible',x=Math.max(0,row.scrollLeft);flag(row,'more',over);flag(row,'moreStart',over&&x>2);flag(row,'moreEnd',over&&x<room-2);if(over&&!row._tabSeen){row._tabSeen=true;const sel=$('[aria-selected=true],[aria-current=page]',row);if(sel)tabReveal(row,sel)}};
const tabRowsNow=()=>$$('.tabs').forEach(tabRow);let tabFrame=0;const tabRowsSoon=()=>{if(!tabFrame&&typeof requestAnimationFrame==='function')tabFrame=requestAnimationFrame(()=>{tabFrame=0;tabRowsNow()})};UI.tabRows=tabRowsSoon;
document.addEventListener('scroll',e=>{if(e.target.classList?.contains('tabs'))tabRow(e.target)},{capture:true,passive:true});
document.addEventListener('click',e=>{const row=e.target.closest?.('.tabs');if(!row)return;if(e.target===row){if(row.dataset.moreEnd!==undefined&&e.clientX>row.getBoundingClientRect().right-32)row.scrollBy({left:Math.round(row.clientWidth*.7),behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});return}const tab=e.target.closest('button,a');if(tab&&row.dataset.more!==undefined)tabReveal(row,tab)});
// By keyboard too (ORCH-5118): a browser leaves a tab that shows only in part where it is, so its ring was cut. Not on a press: the tab would move away under the pointer.
document.addEventListener('focusin',e=>{const row=e.target.closest?.('.tabs'),tab=e.target.closest?.('button,a');if(row&&tab&&row.dataset.more!==undefined&&tab.matches(':focus-visible'))tabReveal(row,tab)});
/* UI.textOf(bytes, cut): the letters of a text file. Excel on Windows saves a table in Windows letters, not UTF-8: that is what a
   file is when UTF-8 can read none of its special letters. cut: the end is missing, maybe in the middle of a letter (ORCH-6583).
   UI.tableSep(text, name): what parts the columns. A Swiss or German Excel writes ; and "Text" is saved with tabs: it is the
   one that is in the first line and as often in the lines below it (the first ten count). publish/web/file.js does the same. */
UI.textOf=(bytes,cut)=>{try{return new TextDecoder('utf-8',{fatal:true}).decode(bytes,{stream:!!cut})}catch(_){const text=new TextDecoder().decode(bytes);return /[^\x00-\x7f\ufffd]/.test(text)?text:new TextDecoder('windows-1252').decode(bytes)}};
UI.tableSep=(text,name)=>{const none=()=>({'\t':0,';':0,',':0}),lines=[];let line=none(),q=false,used=false;text=String(text||'');
 for(let i=0;i<text.length&&lines.length<10;i++){const c=text[i];if(c==='"'){q=!q;used=true}else if(!q&&(c==='\n'||c==='\r')){if(used)lines.push(line);line=none();used=false}else{if(!q&&c in line)line[c]++;used=true}}
 if(used&&lines.length<10)lines.push(line);const first=lines[0]||none();if(/\.tsv$/i.test(name||'')&&first['\t'])return '\t';
 const same=sep=>lines.filter(l=>l[sep]===first[sep]).length;return Object.keys(first).filter(sep=>first[sep]).sort((a,b)=>same(b)-same(a)||first[b]-first[a])[0]||','};
/* ORCH-6874: a chat or terminal box opens at its newest line and stays there: after it was hidden or drawn again, when it
   or the window changes size, and when history, a picture or a font comes late. Only the person's own scrolling up stops
   it; their place then stays, and a button at the box's foot (the phone app's "Jump to latest") goes back. The page never
   writes this scrollTop. o.end() is the scrollTop that counts as the end when it is not the last pixel (null: leave the
   box alone); o.away()/o.latest() for a box with a history of its own inside (the terminal); o.button false: a box around
   another one that has the button. */
const stayBoxes=new Set();let stayFrame=0,stayMoves=null,stayPress=null;
const staySoon=()=>{if(!stayFrame&&typeof requestAnimationFrame==='function')stayFrame=requestAnimationFrame(()=>{stayFrame=0;for(const b of stayBoxes){if(b.isConnected)b._stay.put();else{b._stay.paint();stayBoxes.delete(b)}}})};
if(typeof addEventListener==='function')for(const type of ['pointerup','pointercancel'])addEventListener(type,()=>{stayPress=null},{passive:true,capture:true});
const STAY_KEYS=['ArrowUp','ArrowDown','PageUp','PageDown','Home','End',' '];
UI.stayAtEnd=(box,o={})=>{if(!box)return null;if(box._stay){stayBoxes.add(box);box._stay.put();return box._stay}
const s={follow:true,past:false,top:0};  // past: they read on below o.end(), to the last pixel, and stay there
let hand=0,wrap=null,seen=null,lost=false;  // lost: hidden or taken out of the page since the last look, which puts a box back at its top
const most=()=>box.scrollHeight-box.clientHeight,end=()=>{const t=o.end?o.end():most();return t==null?null:s.past?most():Math.min(t,most())};
const byHand=()=>stayPress===box||Date.now()-hand<700;
const note=()=>{lost=false;seen={size:box.scrollHeight+'/'+box.clientHeight,most:most(),top:box.scrollTop}};
/* their own move up, however small: not the box getting shorter under them */
const movedUp=()=>!!seen&&box.scrollTop<seen.top-1&&byHand()&&!(most()<seen.most&&box.scrollTop>=most()-1);
const leave=()=>{s.follow=s.past=false;hand=Date.now();s.top=box.scrollTop};
const paint=()=>{let show=box.isConnected&&box.clientHeight>0&&o.button!==false;
if(show&&!o.away?.()){const t=s.follow?null:end();show=t!=null&&box.scrollTop<t-8}
if(!show){if(wrap?.isConnected){if(wrap.contains(document.activeElement)&&box.isConnected){if(!box.hasAttribute('tabindex'))box.tabIndex=-1;box.focus({preventScroll:true})}wrap.remove()}return}
if(!wrap){wrap=document.createElement('div');wrap.className='jump-end';const b=document.createElement('button');b.type='button';b.className='btn icon';b.dataset.jumpEnd='';b.setAttribute('aria-label','Jump to latest');b.title='Jump to latest';if(window.icon)b.innerHTML=window.icon('chevron-down',20);else b.textContent='\u2193';b.addEventListener('click',()=>latest());wrap.append(b)}
if(box.nextSibling!==wrap){box.after(wrap);const gap=parseFloat(getComputedStyle(box.parentNode).rowGap)||0;wrap.style.marginTop=(-gap)+'px'}};
const put=()=>{if(!box.isConnected||!box.clientHeight)lost=true;else{if(s.follow&&movedUp())leave();
if(s.follow){const t=end();if(t!=null&&Math.abs(box.scrollTop-t)>=1)box.scrollTop=t}else if(lost&&!box.scrollTop&&s.top)box.scrollTop=s.top;note()}paint()};
const latest=()=>{s.follow=true;s.past=false;hand=0;note();o.latest?.();put()};
/* a scroll is the person's: their wheel, finger, key or pointer on the box just before it, or a move inside an unchanged
   box (find in page, a "show me" button), its very top too. A box that changed its size, or was put back at its top
   because it was hidden or drawn again (lost), is not. */
box.addEventListener('scroll',()=>{const t=end(),top=box.scrollTop;if(t==null)return;
if(movedUp())leave();
else if(top>=t-8){if(top<=t+8||!byHand())s.follow=true;else if(top>=most()-8)s.follow=s.past=true;else s.follow=false}
else if(byHand()){s.follow=s.past=false;hand=Date.now()}
else if(s.follow){if(!lost&&seen&&seen.size===box.scrollHeight+'/'+box.clientHeight&&top<seen.top-1)s.follow=s.past=false;else{put();return}}
else if(lost&&!top&&s.top){put();return}
s.top=top;note();paint()},{passive:true});
for(const type of ['wheel','touchstart','touchmove'])box.addEventListener(type,()=>{hand=Date.now()},{passive:true,capture:true});
/* a key that scrolls; in a text field it moves the cursor (Shift with a page key turns a terminal's history) */
box.addEventListener('keydown',e=>{if(STAY_KEYS.includes(e.key)&&(e.shiftKey&&/^(Page|Home|End)/.test(e.key)||!e.target.closest?.('input,textarea,select,[contenteditable]')))hand=Date.now()},{passive:true,capture:true});
/* pressed: its scroll bar, or text being selected; around another box only its own scroll bar */
box.addEventListener('pointerdown',e=>{if(o.button!==false||e.target===box)stayPress=box},{passive:true});
const watched=new WeakSet(),ro=typeof ResizeObserver==='function'?new ResizeObserver(()=>{if(box.isConnected){stayBoxes.add(box);box._stay.put()}}):null;
const watch=()=>{if(!ro)return;for(const n of [box,...box.children])if(!watched.has(n)){watched.add(n);ro.observe(n)}};
if(!stayMoves&&typeof MutationObserver==='function'&&document.documentElement){stayMoves=new MutationObserver(list=>{for(const b of stayBoxes)b._stay.moved(list);staySoon()});stayMoves.observe(document.documentElement,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['hidden','open','class']})}
/* the page took this box, or one around it, out or in, or hid or showed it: its place may be gone with no scroll of the person's */
const moved=list=>{if(!lost)lost=list.some(m=>m.type==='attributes'?m.target.contains(box):m.type==='childList'&&[...m.removedNodes,...m.addedNodes].some(n=>n.contains(box)))};
/* the page wrote the box anew under a person reading further up: their place, where it is now (at its end, or all of it in
   sight: it follows again) */
const hold=t=>{s.past=false;if(Math.abs(box.scrollTop-t)>=1)box.scrollTop=t;s.top=box.scrollTop;const e=end();s.follow=e!=null&&s.top>=e-8;note();paint()};
box._stay={moved,hold,put:()=>{watch();put()},latest,paint,byHand,get following(){return s.follow}};
stayBoxes.add(box);box._stay.put();return box._stay};
function init(){menus();$$('details.menu-layer').forEach(layer);$$('input.switch').forEach(n=>n.setAttribute('role','switch'));$$('[role=tablist]').forEach(g=>$$('[role=tab]',g).forEach(b=>b.tabIndex=b.getAttribute('aria-selected')==='true'?0:-1))}
document.addEventListener('DOMContentLoaded',()=>{init();fitSoon();tabRowsSoon();document.fonts?.ready?.then(tabRowsSoon);new MutationObserver(fitSoon).observe(document.body,{attributes:true});new MutationObserver(()=>{init();fitSoon();tabRowsSoon()}).observe(document.body,{childList:true,subtree:true})});
})();
