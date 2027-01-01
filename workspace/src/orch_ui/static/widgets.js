/* Master widgets (14 Nov): builders for the components that need script. Plain DOM, textContent only (never innerHTML for
   text from tickets or people). Every one has a gallery.html entry. Requires components.js (UI.toast) for the toast. */
(()=>{'use strict';const UI=window.UI=window.UI||{};
const NS='http://www.w3.org/2000/svg';
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n};
/* E2E r12 #21: a long question (a relay request quotes the whole request) is no heading of 8 lines: its first
   paragraph, at most LEAD_MAX characters (about 3 lines), is the heading; the rest follows lower down at text size */
const LEAD_MAX=180,leadSplit=q=>{q=String(q||'');const para=q.split(/\n\s*\n/)[0];let lead=para;
 if(lead.length>LEAD_MAX){const cut=lead.slice(0,LEAD_MAX),end=Math.max(cut.lastIndexOf('. '),cut.lastIndexOf('? '),cut.lastIndexOf('! '));lead=end>40?cut.slice(0,end+1):cut.slice(0,Math.max(cut.lastIndexOf(' '),40))}
 const rest=q.slice(lead.length).trim();return [lead.trim(),rest]};
UI.leadSplit=leadSplit;
const svg=(cls,inner)=>{const s=document.createElementNS(NS,'svg');s.setAttribute('viewBox','0 0 24 24');s.setAttribute('aria-hidden','true');s.setAttribute('class',cls);s.innerHTML=inner;return s};
const ST={
 todo:'<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="2"/>',
 working:'<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="2" opacity=".3"/><path class="arc" d="M12 4a8 8 0 0 1 8 8" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
 needs:'<circle cx="12" cy="12" r="8" fill="currentColor"/><path d="M12 8v5" stroke="#101216" stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="16" r="1.2" fill="#101216"/>',
 check:'<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="3" fill="currentColor"/>',
 done:'<circle cx="12" cy="12" r="8" fill="currentColor"/><path d="m8.5 12 2.5 2.5 4.5-5" fill="none" stroke="#101216" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'};
/* A terminal command to copy (ORCH-218): the exact step a person runs when orch cannot do it (a tool's sign-in such as
   'az login'). UI.commandCopy(command, o) -> <div class="cmd-copy"> with an optional lead line (o.lead), the command as
   <code> and one Copy button (UI.copyText; falls back to selecting the text). o.dataKey keys the box; o.scroll gives a command that scrolls sideways a Tab stop. Text only. */
UI.commandCopy=(command,o)=>{o=o||{};command=String(command||'');const box=el('div','cmd-copy');if(o.dataKey)box.dataset.key=o.dataKey;
 if(o.lead)box.append(el('p','meta',o.lead));const row=el('div','cmd-copy-row');const code=el('code','cmd-copy-text',command);if(o.scroll)code.tabIndex=0;/* a command that scrolls sideways is reachable by keyboard (ORCH-1360) */
 const b=el('button','btn outline sm','Copy');b.type='button';b.setAttribute('aria-label','Copy '+command);if(o.dataKey)b.dataset.key=o.dataKey+'-copy';
 b.onclick=async()=>{const ok=UI.copyText?await UI.copyText(command):false;if(ok){b.textContent='Copied';if(UI.toast)UI.toast('Copied');setTimeout(()=>{b.textContent='Copy'},2000)}
  else{const r=document.createRange&&document.createRange();const sel=window.getSelection&&window.getSelection();if(r&&sel){r.selectNodeContents(code);sel.removeAllRanges();sel.addRange(r)}if(UI.toast)UI.toast('Could not copy. The command is selected: press Ctrl+C (Cmd+C on a Mac).',null,'error')}};
 row.append(code,b);box.append(row);return box};
/* Run it now card (ORCH-848, owner picked draft A, 19 Nov): the question's own command, run with one click.
   UI.runCard(item, o) -> <div class="run-card" data-state="...">. item: a run card, {no_label, run:{command, cwd, class:'orch'|'other'|'login',
   changes, undo}} (a review row's mapped item has noLabel and the same run). The question stays the title: the host draws it.
   o: {run({confirmed}) -> Promise<{ok, exit, output, error}>, no({}) -> Promise, primary (the filled Run it now: Review),
       phone (a phone screen) and phoneRun (the phone may run it), last {at, by, exit, output, error} (a failed try shown again),
       onDone(result) (it ran), onNo() (the other answer was saved), now (Date, tests),
       terminal (a sign-in whose Run it now opens the Focus terminal, ORCH-865), underway {at} (its sign-in is under way there),
       show(terminalId) (Show sign-in: opens that session), typing {on() -> bool, set() -> Promise<{ok, error}>, watch(fn, cardElement)}
       (a sign-in's terminal: "Turn on typing to sign in here" with a switch while the person cannot type there yet;
       only the person's click turns it on), typeIn(command) -> Promise<{ok, terminal, error}> (ORCH-3197: a copy-only card's
       Run in terminal; the page opens a terminal of its own and types the command there, never Enter), typed (that terminal's id:
       the command is typed there already, the card starts as typed; a page that draws its cards again keeps the state, ORCH-3225),
       once({confirmed:true}) -> Promise<{ok, id, error}> (ORCH-3274: a copy-only card's Run once; after a confirm with orch's words the page runs the
       exact command as a job, its output shows in the chat and the card closes when it ends with exit 0), started (that job's id: the card starts as started),
       refused (ORCH-3863: one sentence why this browser may not run it here and how it can; the host leaves out the buttons it may not use)}.
   States (data-state): waiting, confirm (a command that is not orch's own: one way out, Cancel), running, done, failed,
   left, login (copy only: orch cannot sign in for you), once (Run once asks: orch's words and Cancel), started (Run once runs it; the chat shows the output), terminal (the sign-in runs in the Focus terminal; the card answers itself once
   it ended and its login check is green), copy (copy only: run it in your own terminal), phone (copy only), typed (Run in terminal typed it into the page's
   terminal; the person presses Enter there). Text only (textContent), never innerHTML. */
/* ORCH-4903: an orch command never runs by a click alone, so it has no Run once: the person presses Enter in the terminal */
const isOrchCmd=cmd=>/^orch(\s|$)/.test(cmd);
/* ORCH-7015: both run cards follow their run in place. root.runUpdate(next) takes the newest facts ({underway, last, left, ran}) and
   draws again only when they changed since the last time it was told, so a click not answered yet is never undone by an older
   answer; root.runOpts is what the card was made with (a page that draws its cards anew hands it to the card already there). */
const runFacts=o=>JSON.stringify([o.underway&&[o.underway.state,o.underway.terminal],o.last&&[o.last.at,o.last.exit,o.last.error],o.left&&(o.left.at||1),o.ran&&(o.ran.at||1)]);
/* a page that draws its cards anew keeps the one on screen (its terminal, its keyboard): that card takes the new one's handlers
   and facts. False when they are two kinds of card: the page then puts the new one in its place. */
UI.runTake=(a,b)=>{const c=a&&a.runSwap||a;if(c&&c.runOnce&&b&&['once','started'].includes(c.dataset.state))return true;/* Run once in hand: it stays */if(!c||!b||!c.runOpts||!b.runOpts||c.runKind!==b.runKind)return false;
 const {underway,last,left,ran,...rest}=b.runOpts;Object.assign(c.runOpts,rest);c.runUpdate({underway,last,left,ran});return true};
const runWhen=a=>{const d=new Date(a);return isNaN(d)?'':String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0')};
UI.runCard=(item,o)=>{o=o||{};item=item||{};if(['copy','login'].includes((item.run||{}).class)&&!o.phone&&!o.started&&typeof o.termRun==='function')return UI.runTermCard(item,o);const r=item.run||{},cmd=String(r.command||''),cwd=String(r.cwd||''),cls=r.class==='other'||r.class==='login'||r.class==='copy'?r.class:'orch',
 noLabel=String(item.no_label||item.noLabel||'Leave it off for now'),okLabel=String(item.ok_label||item.okLabel||'I ran it'),
 inTerm=cls==='login'&&!!o.terminal,copyOnly=(cls==='login'&&!inTerm)||cls==='copy',phoneOnly=!!o.phone&&!o.phoneRun&&!copyOnly,root=el('div','run-card');
 let st=copyOnly?cls:phoneOnly?'phone':inTerm&&o.underway?'terminal':'waiting',res=null,at=null,pending=false,termId=o.underway&&o.underway.terminal||'',typingBusy=false,
 typeBusy=false,typeErr='',onceBusy=false,onceErr='';const canSay=copyOnly&&!o.phone&&typeof o.said==='function';let sayErr=o.last&&o.last.why==='said'?String(o.last.error||''):'';const canType=copyOnly&&!o.phone&&typeof o.typeIn==='function',canOnce=cls==='copy'&&!isOrchCmd(cmd)&&!o.phone&&typeof o.once==='function';
 if(canType&&o.typed){st='typed';termId=String(o.typed)}
 if(canOnce&&o.started)st='started';
 const typingOn=()=>{try{return !!(o.typing&&o.typing.on())}catch(e){return false}};
 if(o.typing&&typeof o.typing.watch==='function')o.typing.watch(()=>{if(!typingBusy)draw()},root);
 const hm=d=>{d=d||(o.now?new Date(o.now):new Date());return String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0')};
 if(o.last&&!copyOnly&&st!=='terminal'){st='failed';res={ok:false,exit:o.last.exit,output:o.last.output,error:o.last.error}}
 const lines=t=>{t=String(t==null?'':t).replace(/\s+$/,'');return t?t.split('\n').slice(0,200):[]};
 const btn=(c,label,on)=>{const b=el('button','btn '+c,label);b.type='button';if(on)b.onclick=on;return b};
 const copyOf=(command,c)=>{const b=btn(c||'outline sm','Copy');b.setAttribute('aria-label','Copy '+command);
  b.onclick=async()=>{const ok=UI.copyText?await UI.copyText(command):false;if(ok){b.textContent='Copied';if(UI.toast)UI.toast('Copied');setTimeout(()=>{b.textContent='Copy'},2000)}else if(UI.toast)UI.toast('Could not copy. Select the command and copy it by hand.',null,'error')};return b};
 const fact=(dl,name,text,command)=>{const row=el('div','run-fact'),dd=el('dd');row.append(el('dt','',name));if(command)dd.append(el('code','run-code',command),copyOf(command,'ghost sm'));else dd.textContent=text;row.append(dd);dl.append(row)};
 const setSt=(s,focus)=>{st=s;draw();if(focus){const f=root.querySelector&&root.querySelector(focus);if(f&&f.focus)f.focus()}};
 const hadFocus=()=>typeof document.activeElement!=='undefined'&&!!document.activeElement&&root.contains&&root.contains(document.activeElement);
 const run=confirmed=>{if(st==='running'||pending)return;const back=hadFocus();
  if(cls==='other'&&!confirmed){return setSt('confirm',back?'[data-act="cancel"]':null)}
  setSt('running');let p;try{p=Promise.resolve(o.run?o.run({confirmed:!!confirmed}):{ok:false,error:'This page cannot run it.'})}catch(e){p=Promise.reject(e)}
  p.then(x=>{res=x&&typeof x==='object'?x:{ok:false};if(res.ok&&inTerm){termId=String(res.terminal||'');setSt('terminal',back?'[data-act="show"]':null)}else if(res.ok){at=hm();setSt('done',back?'[data-act="next"]':null);if(o.onDone)o.onDone(res)}else setSt('failed',back?'[data-act="run"]':null)},()=>{res={ok:false,error:'orch did not answer. Try again in a moment.'};setSt('failed',back?'[data-act="run"]':null)})};
 const typeRun=()=>{if(typeBusy)return;const back=hadFocus();typeBusy=true;typeErr='';draw();let p;try{p=Promise.resolve(o.typeIn(cmd))}catch(e){p=Promise.reject(e)}
  p.then(x=>{typeBusy=false;if(x&&x.ok){termId=String(x.terminal||'');setSt('typed',back?'[data-act="show"]':null)}else{typeErr=String((x&&(x.error&&x.error.message||x.error))||'The terminal did not open. Copy the command instead.');draw()}},
   ()=>{typeBusy=false;typeErr='orch did not answer. Try again in a moment.';draw()})};
 const runOnce=()=>{if(onceBusy)return;const back=hadFocus();onceBusy=true;onceErr='';draw();let p;try{p=Promise.resolve(o.once({confirmed:true}))}catch(e){p=Promise.reject(e)}
  p.then(x=>{onceBusy=false;if(x&&x.ok){setSt('started')}else{onceErr=String((x&&(x.error&&x.error.message||x.error))||'It did not start. Try again.');setSt('copy',back?'[data-act="once"]':null)}},
   ()=>{onceBusy=false;onceErr='orch did not answer. Try again in a moment.';setSt('copy',back?'[data-act="once"]':null)})};
 let stopping=false;const stop=()=>{if(stopping)return;stopping=true;draw();Promise.resolve().then(()=>o.stop()).catch(()=>({ok:false,error:'Could not reach orch.'})).then(x=>{if(x&&x.ok===false){stopping=false;draw();if(UI.toast)UI.toast(String((x.error&&x.error.message)||x.error||'It did not stop.'),null,'error')}})};
 /* how it went, in the person's words (ORCH-7015): orch cannot see a command that ran somewhere else */
 const say=worked=>{if(pending)return;const back=hadFocus();pending=true;root.dataset.saying='1';draw();let p;try{p=Promise.resolve(o.said({worked}))}catch(e){p=Promise.reject(e)}
  p.then(x=>{pending=false;delete root.dataset.saying;if(!x||x.ok===false){draw();if(UI.toast)UI.toast(String((x&&(x.error&&x.error.message||x.error))||'Could not save your answer.'),null,'error');return}
   if(worked){at=hm();res={ok:true,said:true};setSt('done',back?'[data-act="next"]':null);if(o.onDone)o.onDone(res)}else{sayErr='You said it did not work. The helper was told.';draw()}},()=>{pending=false;delete root.dataset.saying;draw();if(UI.toast)UI.toast('Could not reach orch.',null,'error')})};
 const leave=()=>{if(st==='running'||pending)return;pending=true;draw();let p;try{p=Promise.resolve(o.no?o.no({}):{ok:true})}catch(e){p=Promise.reject(e)}
  p.then(x=>{pending=false;if(x&&x.ok===false){draw();if(UI.toast)UI.toast((x.error&&x.error.message)||x.error||x.text||'Could not save your answer.',null,'error');return}at=hm();setSt('left');if(o.onNo)o.onNo()},()=>{pending=false;draw();if(UI.toast)UI.toast('Could not reach orch.',null,'error')})};
 const term=()=>{const t=el('div','term run-out'),h=el('div','term-h'),b=el('div','term-b');h.append(el('span','','In '+cwd));
  const right=el('span','run-right');if(st==='running'){right.setAttribute('role','status');right.append(el('span','spinner'),el('span','','Running'))}else right.textContent=st==='done'?'Exit '+(res&&res.exit!=null?res.exit:0):'It did not work';h.append(right);
  b.append(el('div','c','$ '+cmd));
  if(st==='done'){const l=lines(res&&res.output);if(l.length)l.forEach(x=>b.append(el('div','ok',x)));else b.append(el('div','','(it printed nothing)'))}
  if(st==='failed')lines(res&&res.output).forEach(x=>b.append(el('div','run-err',x)));
  t.append(h,b);return t};
 function draw(){root.dataset.state=st;const body=[],busy=st==='running'||pending,box=UI.commandCopy(cmd,{scroll:true}),row=box.lastChild;
  const word=st==='failed'?'Run it again':'Run it now',runBtn=()=>{const b=btn((o.primary?'primary':'outline')+' sm','',()=>run(false));b.dataset.act='run';
   if(st==='running'){b.disabled=true;b.setAttribute('aria-busy','true');b.append(el('span','spinner'),el('span','',inTerm?'Opening…':'Running…'))}else{b.textContent=word;if(pending)b.disabled=true}return b};
  if(st==='done'){const p=el('span','pill done');p.append(UI.statusIcon?UI.statusIcon('done'):'',el('span','',okLabel));row.append(p)}

  else if(st==='waiting'||st==='failed'||st==='running')row.append(runBtn());
  if(canOnce&&st==='copy'){const b=btn((o.primary?'primary':'outline')+' sm','Run once',()=>setSt('once','[data-act="once-cancel"]'));b.dataset.act='once';row.append(b)}
  if(canType&&(st==='copy'||st==='login'||st==='typed')){const b=btn((o.primary&&st!=='typed'?'primary':'outline')+' sm','',typeRun);b.dataset.act='type';
   if(typeBusy){b.disabled=true;b.setAttribute('aria-busy','true');b.append(el('span','spinner'),el('span','','Opening…'))}else b.textContent='Run in terminal';row.append(b)}
  body.push(box);
  if(st==='waiting')body.push(el('p','meta run-where',inTerm?'Opens the terminal in Focus and starts the sign-in there, in '+cwd:'Runs in '+cwd));
  if(st==='terminal'){const s=el('p','run-help','Finish the sign-in on the right: press Enter and follow the steps. This card closes by itself when you are done.');s.setAttribute('role','status');
   const d=el('div','run-row'),b=btn('outline sm','Show sign-in',()=>{if(o.show)o.show(termId)});b.dataset.act='show';if(!o.show)b.disabled=true;d.append(b);
   if(o.stop){const c=btn('outline sm',stopping?'Stopping\u2026':'Cancel',stop);c.dataset.act='stop';if(stopping)c.disabled=true;d.append(c)}body.push(s,d)}
  if(inTerm&&(st==='waiting'||st==='terminal')&&o.typing&&!typingOn()){const d=el('div','run-row run-typing'),sw=el('button','switch');sw.type='button';sw.setAttribute('role','switch');
   sw.setAttribute('aria-checked','false');sw.setAttribute('aria-label','Turn on typing to sign in here');sw.dataset.act='typing';if(typingBusy){sw.disabled=true;sw.setAttribute('aria-busy','true')}
   sw.onclick=()=>{if(typingBusy)return;typingBusy=true;draw();let p;try{p=Promise.resolve(o.typing.set())}catch(e){p=Promise.reject(e)}
    p.then(x=>{typingBusy=false;draw();if(x&&x.ok===false&&UI.toast)UI.toast(String((x.error&&x.error.message)||x.error||'Typing did not turn on.'),null,'error')},()=>{typingBusy=false;draw();if(UI.toast)UI.toast('Could not reach orch.',null,'error')})};
   d.append(sw,el('span','','Turn on typing to sign in here'));body.push(d)}
  if(st==='phone')body.push(el('p','run-help','The phone runs only orch’s own commands. Run this one at your computer.'));
  if(st==='login')body.push(el('p','run-help',canType?'This is a sign-in: Run in terminal types it into a terminal here. Press Enter there and follow the steps.':'This is a sign-in: run it in your terminal.'));
  if(st==='copy'&&canOnce)body.push(el('p','meta run-unchecked','orch did not check this command. Read it first: Run once runs it here, with your account\u2019s rights.'+(canType?' Run in terminal types it into a terminal here: press Enter there.':'')));
  else if(st==='copy')body.push(el('p','meta run-unchecked',canType?'orch did not check this command. Run in terminal types it into a terminal here: read it, then press Enter there.':'orch did not check this command. Read it before you run it in your terminal.'));
  if(o.refused&&st==='copy'){const n=el('p','run-help run-refused',String(o.refused));n.dataset.refused='';body.push(n)}
  if(st==='typed'){const s=el('p','run-help','Typed into the terminal on this page. Read it, press Enter there and follow what it asks.');s.setAttribute('role','status');body.push(s);
   if(o.show){const d=el('div','run-row'),b=btn('outline sm','Show terminal',()=>o.show(termId));b.dataset.act='show';d.append(b);body.push(d)}}
  if(typeErr&&canType){const e=el('p','run-help run-error',typeErr);e.setAttribute('role','alert');body.push(e)}
  if(onceErr&&canOnce&&st==='copy'){const e=el('p','run-help run-error',onceErr);e.setAttribute('role','alert');body.push(e)}
  if(st==='once'){const k=el('div','banner attn run-confirm'),g=el('div','grow'),p=el('p','','It runs exactly this, in '+cwd+', with your account\u2019s rights: '),code=el('code','run-code',cmd);p.append(code);
   g.append(el('strong','','orch did not check this command'),p,el('p','meta','Its output shows in the chat. The card closes when it ends with exit 0.'));const a=el('div','run-row'),c=btn('outline sm','Cancel',()=>setSt('copy','[data-act="once"]')),g2=btn('primary sm','',runOnce);
   c.dataset.act='once-cancel';g2.dataset.act='once-confirmed';if(onceBusy){g2.disabled=true;g2.setAttribute('aria-busy','true');g2.append(el('span','spinner'),el('span','','Starting…'))}else g2.textContent='Run once';a.append(c,g2);k.append(g,a);body.push(k)}
  if(st==='started'){const s2=el('p','run-help','Running. Its output shows in the chat; this card closes when it ends with exit 0.');s2.setAttribute('role','status');body.push(s2)}
  if(st==='confirm'){const k=el('div','banner attn run-confirm'),g=el('div','grow'),p=el('p','','It runs exactly this, in '+cwd+': '),code=el('code','run-code',cmd);p.append(code);
   g.append(el('strong','','This is not an orch command'),p);const a=el('div','run-row'),c=btn('outline sm','Cancel',()=>setSt('waiting','[data-act="run"]')),g2=btn('primary sm','Run it now',()=>run(true));c.dataset.act='cancel';g2.dataset.act='confirmed';a.append(c,g2);k.append(g,a);body.push(k)}
  if((st==='running'&&!inTerm)||(st==='done'&&!(res&&res.said))||st==='failed')body.push(term());
  if(st==='done'){const l=el('p','meta run-result');l.append(el('strong','',okLabel),(res&&res.said?' · You said so at ':' · You ran it at ')+at);body.push(l);
   if(o.next){const d=el('div','run-row'),b=btn((o.primary?'primary':'outline')+' sm','Next card',()=>o.next(res));b.dataset.act='next';d.append(b);body.push(d)}}
  if(sayErr&&copyOnly&&st!=='done'&&st!=='left'){const e=el('p','run-help run-error',sayErr);e.setAttribute('role','status');body.push(e)}
  if(canSay&&(st==='copy'||st==='login'||st==='typed')){const d=el('div','run-row'),y=btn((o.primary&&(st==='typed'||!canType&&!canOnce)?'primary':'outline')+' sm',okLabel,()=>say(true)),z=btn('outline sm','It did not work',()=>say(false));
   y.dataset.act='worked';z.dataset.act='not-worked';if(pending)y.disabled=z.disabled=true;d.append(y,z);body.push(d)}
  if(st==='failed'){const e=el('p','run-help run-error',String((res&&res.error)||'It did not work. Try again.'));e.setAttribute('role','alert');body.push(e);}
  if(st==='left'){const d=el('div','run-row'),p=el('span','pill done');p.append(UI.statusIcon?UI.statusIcon('done'):'',el('span','',noLabel));d.append(p,el('span','meta','You answered at '+at));body.push(d)}
  if(cls!=='copy'&&!inTerm&&(r.changes||r.undo)){const dl=el('dl','run-facts');if(r.changes)fact(dl,'Changes',r.changes);if(r.undo)fact(dl,'Undo',null,r.undo);body.push(dl)}
  if(st!=='done'&&st!=='left'&&st!=='confirm'&&st!=='once'&&st!=='started'){const n=btn('outline sm run-leave',noLabel,leave);n.dataset.act='no';if(busy)n.disabled=true;body.push(n)}
  root.replaceChildren(...body)}
 let seen=runFacts(o);root.runOpts=o;root.runKind='card';
 root.runUpdate=n=>{n=n||{};const f=runFacts(n);if(f===seen)return;seen=f;Object.assign(o,{underway:n.underway,last:n.last,left:n.left,ran:n.ran});if(st==='running'||st==='left'||st==='done')return;const back=hadFocus();
  if(n.ran){res=n.ran;at=runWhen(n.ran.at)||hm();setSt('done',back?'[data-act="next"]':null);return}
  if(copyOnly){sayErr=n.last&&n.last.why==='said'?String(n.last.error||''):'';draw();return}
  stopping=false;if(inTerm&&n.underway){termId=String(n.underway.terminal||'');setSt('terminal')}
  else if(n.last){res={ok:false,exit:n.last.exit,output:n.last.output,error:n.last.error};setSt('failed',back?'[data-act="run"]':null)}
  else if(st==='terminal')setSt('waiting')};
 draw();return root};
/* Run in terminal on the card (ORCH-3600, owner picked draft A on ORCH-3255): a command orch did not check, run in a
   terminal on the page. UI.runTermCard(item, o) -> <div class="run-card run-term-card" data-state="...">; UI.runCard hands a
   copy card, and a sign-in orch has no check for, to it when o.termRun is given (not on a phone). item: as UI.runCard (run.changes / run.undo here are the helper's
   words: the card says orch did not check the command).
   o: {termRun() -> Promise<{ok, terminal, error}> (the person's click: the core opens the card's window in the plain
       terminal, the command waiting for Enter there), mount(host, terminalId) -> bool (the live terminal inside the card;
       false: it shows in another pane), show(terminalId) (opens that pane), typing {on, set, watch} (as UI.runCard: the
       plain terminal's typing switch), underway {state: starting|waiting|running, terminal} (the window is open),
       last {at, exit, output, error, why} (a failed try; why: stopped | interrupted | said), left {at} (it was closed before
       Enter: nothing ran), ran {at, output, file} (it ended with exit 0), ticket (its key, for the done line), stop() -> Promise
       (ORCH-7015: Cancel before Enter, Stop while it runs), said({worked}) -> Promise (the person says it worked anyway),
       next() (the deck's next card; the card that worked stays until then), no() -> Promise, onNo(), now (Date, tests)}.
   States (data-state): ready, opening, live, failed, done, left. Text only (textContent), never as HTML. */
UI.runTermCard=(item,o)=>{o=o||{};item=item||{};const r=item.run||{},cmd=String(r.command||''),cwd=String(r.cwd||''),
 noLabel=String(item.no_label||item.noLabel||'Leave it off for now'),okLabel=String(item.ok_label||item.okLabel||'I ran it'),root=el('div','run-card run-term-card');
 let st=o.ran?'done':o.underway?'live':o.last?'failed':'ready',termId=String(o.underway&&o.underway.terminal||''),err='',pending=false,typingBusy=false,
  res=o.ran||o.last||null,at=null,stopping=false,clock=null;
 const hm=d=>{d=d||(o.now?new Date(o.now):new Date());return String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0')};
 if(o.ran&&o.ran.at){const d=new Date(o.ran.at);if(!isNaN(d))at=hm(d)}
 const lines=t=>{t=String(t==null?'':t).replace(/\s+$/,'');return t?t.split('\n').slice(-200):[]};
 const btn=(c,label,on)=>{const b=el('button','btn '+c,label);b.type='button';if(on)b.onclick=on;return b};
 const typingOn=()=>{try{return !!(o.typing&&o.typing.on())}catch(e){return false}};
 let typingWas=null;
 if(o.typing&&typeof o.typing.watch==='function')o.typing.watch(()=>{const now=typingOn();if(!typingBusy&&now!==typingWas)draw()},root);
 const hadFocus=()=>typeof document.activeElement!=='undefined'&&!!document.activeElement&&root.contains&&root.contains(document.activeElement);
 const setSt=(s,focus)=>{st=s;draw();if(focus){const f=root.querySelector&&root.querySelector(focus);if(f&&f.focus)f.focus()}};
 const open=()=>{if(st==='opening'||pending)return;const back=hadFocus();err='';setSt('opening');let p;try{p=Promise.resolve(o.termRun())}catch(e){p=Promise.reject(e)}
  p.then(x=>{if(x&&x.ok){termId=String(x.terminal||'');setSt('live',back?'[data-act="show"]':null)}else{err=String((x&&(x.error&&x.error.message||x.error))||'The terminal did not open. Copy the command instead.');setSt(res?'failed':'ready',back?'[data-act="term"]':null)}},
   ()=>{err='orch did not answer. Try again in a moment.';setSt(res?'failed':'ready',back?'[data-act="term"]':null)})};
 const stop=()=>{if(stopping)return;stopping=true;draw();let p;try{p=Promise.resolve(o.stop())}catch(e){p=Promise.reject(e)}
  p.then(x=>{if(x&&x.ok===false){stopping=false;draw();if(UI.toast)UI.toast(String((x.error&&x.error.message)||x.error||'It did not stop. Press Ctrl+C in the terminal.'),null,'error')}},()=>{stopping=false;draw();if(UI.toast)UI.toast('Could not reach orch.',null,'error')})};
 const say=()=>{if(pending)return;const back=hadFocus();pending=true;root.dataset.saying='1';draw();let p;try{p=Promise.resolve(o.said({worked:true}))}catch(e){p=Promise.reject(e)}
  p.then(x=>{pending=false;delete root.dataset.saying;if(!x||x.ok===false){draw();if(UI.toast)UI.toast(String((x&&(x.error&&x.error.message||x.error))||'Could not save your answer.'),null,'error');return}at=hm();res={...(res||{}),said:true};setSt('done',back?'[data-act="next"]':null)},()=>{pending=false;delete root.dataset.saying;draw();if(UI.toast)UI.toast('Could not reach orch.',null,'error')})};
 /* the time it runs, each second, outside the status line so a screen reader is not told every second */
 const since=()=>{const t=Date.parse(o.underway&&(o.underway.started||o.underway.at)||'');if(!isFinite(t))return '';const s=Math.max(0,Math.floor(((o.now?+new Date(o.now):Date.now())-t)/1000));return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')};
 const tickOn=n=>{if(clock)clearInterval(clock);clock=setInterval(()=>{if(n.isConnected===false){clearInterval(clock);return}n.textContent=' \u00b7 '+since()},1000);if(clock&&clock.unref)clock.unref()};
 const leave=()=>{if(pending)return;pending=true;draw();let p;try{p=Promise.resolve(o.no?o.no({}):{ok:true})}catch(e){p=Promise.reject(e)}
  p.then(x=>{pending=false;if(x&&x.ok===false){draw();if(UI.toast)UI.toast((x.error&&x.error.message)||x.error||x.text||'Could not save your answer.',null,'error');return}at=hm();setSt('left');if(o.onNo)o.onNo()},()=>{pending=false;draw();if(UI.toast)UI.toast('Could not reach orch.',null,'error')})};
 const fact=(dl,name,text,command)=>{const row=el('div','run-fact'),dd=el('dd');row.append(el('dt','',name));if(command){const b=btn('ghost sm','Copy');b.setAttribute('aria-label','Copy '+command);
   b.onclick=async()=>{const ok=UI.copyText?await UI.copyText(command):false;if(ok&&UI.toast)UI.toast('Copied')};dd.append(el('code','run-code',command),b)}else dd.textContent=text;row.append(dd);dl.append(row)};
 /* One host for the live terminal per card, kept across redraws (every screen update tells the card, and one terminal
    shows in one place at a time): mounted once the card is on the page, since the page builds a new card before the
    old one leaves (LiveTerm.mount says no while the old card still holds it). */
 let hostEl=null,hostFor='';
 const liveHost=()=>{if(hostEl&&hostFor===termId)return hostEl;hostFor=termId;const host=hostEl=el('div','run-term-live'),msg=el('div','term-b'),note=el('div','','Opening the terminal\u2026');msg.append(note);host.append(msg);
  const tryMount=n=>{if(hostEl!==host)return;if(!root.isConnected&&root.isConnected!==undefined){if(n<100)setTimeout(()=>tryMount(n+1),100);return}
   let ok=false;try{ok=!!o.mount(host,termId)}catch(e){ok=false}
   if(ok){if(msg.parentNode===host)msg.remove()}else if(n<20)setTimeout(()=>tryMount(n+1),250);else{note.textContent='The terminal shows in the panel beside this card.';if(o.show){const b=btn('ghost sm','Show terminal',()=>o.show(termId));b.dataset.act='show';msg.append(b)}}};
  if(root.isConnected===undefined)tryMount(0);else setTimeout(()=>tryMount(0),0);return host};
 const box=()=>{const live=st==='live',t=el('div','term run-out run-term'+(live&&(!o.underway||o.underway.state!=='running')?' is-waiting':'')),h=el('div','term-h'),right=el('span','run-right');
  h.append(el('span','','Own terminal \u00b7 '+cwd));
  const now=o.underway&&o.underway.state;
  if(st==='opening'){right.setAttribute('role','status');right.append(el('span','spinner'),el('span','','Opening\u2026'))}
  else if(live&&now==='running'){const s=el('span','',' \u00b7 '+since());s.setAttribute('aria-hidden','true');right.append(el('span','','Running'),s);tickOn(s)}
  else if(live)right.textContent='Waiting for your Enter';
  else if(st==='done'&&res&&res.said)right.textContent='You said it worked';
  else if(st==='done')right.textContent='Exit '+(res&&res.exit!=null?res.exit:0);
  else if(st==='failed')right.textContent=res&&res.why==='interrupted'?'Result unknown':res&&res.why==='stopped'?'Stopped':res&&res.exit!=null?'Exit '+res.exit:'It did not work';
  if(live)right.setAttribute('role','status');h.append(right);t.append(h);
  if(live&&o.mount&&termId){t.append(liveHost());return t}
  const b=el('div','term-b');b.append(el('div','c','$ '+cmd+(st==='ready'||st==='opening'?' \u258d':'')));
  if(st==='done'){const l=lines(res&&res.output);if(l.length)l.forEach(x=>b.append(el('div',res.said?'':'ok',x)));else b.append(el('div','','(it printed nothing)'))}
  if(st==='failed')lines(res&&res.output).forEach(x=>b.append(el('div','run-err',x)));
  t.append(b);return t};
 /* ORCH-5316: a redraw puts the live terminal into a new box, and the browser takes the keyboard from a node that is
    moved. The keyboard goes back to where it was in the terminal: the click that turns typing on redraws the card
    (typing.watch), and the Enter after it went to the page. */
 const keysIn=()=>{const a=typeof document==='object'&&document?document.activeElement:null;return a&&hostEl&&hostEl.contains&&hostEl.contains(a)?a:null};
 function draw(){if(clock)clearInterval(clock);root.dataset.state=st;typingWas=typingOn();const keys=keysIn(),body=[],going=!!(o.underway&&o.underway.state==='running');body.push(UI.commandCopy(cmd,{scroll:true}),el('p','meta run-where','Runs in '+cwd));
  if(r.changes||r.undo){const dl=el('dl','run-facts');if(r.changes)fact(dl,'Changes',r.changes);if(r.undo)fact(dl,'Undo',null,r.undo);body.push(dl)}
  if(st==='ready'&&o.left){const s=el('p','run-help','Nothing was run.');s.setAttribute('role','status');body.push(s)}
  if(st==='ready'||st==='opening')body.push(el('p','run-help','orch did not check this command: read it first. Run in terminal opens a terminal of its own with the command in it. Press Enter there and type your password when it asks.'));
  if(st==='live'){const s=el('p','run-help',going?'It runs. Answer what it asks in the terminal. This card shows how it ends.':'Press Enter in the terminal to run it, and type your password when it asks.');s.setAttribute('role','status');body.push(s)}
  if(st==='done'&&!(res&&res.said)){const s=el('p','run-help'),k=el('span','pill done');s.setAttribute('role','status');k.append(UI.statusIcon?UI.statusIcon('done'):'',el('span','','It worked'));s.append(k,' orch saw it end well.');body.push(s)}
  if(!(st==='done'&&res&&res.said&&!res.output)&&!(st==='failed'&&res&&(res.why==='said'||res.why==='interrupted')))body.push(box());
  if(st==='live'&&o.typing&&!typingOn()){const d=el('div','run-row run-typing'),sw=el('button','switch');sw.type='button';sw.setAttribute('role','switch');
   sw.setAttribute('aria-checked','false');sw.setAttribute('aria-label','Turn on typing to run it here');sw.dataset.act='typing';if(typingBusy){sw.disabled=true;sw.setAttribute('aria-busy','true')}
   sw.onclick=()=>{if(typingBusy)return;typingBusy=true;draw();let p;try{p=Promise.resolve(o.typing.set())}catch(e){p=Promise.reject(e)}
    p.then(x=>{typingBusy=false;draw();if(x&&x.ok===false&&UI.toast)UI.toast(String((x.error&&x.error.message)||x.error||'Typing did not turn on.'),null,'error')},()=>{typingBusy=false;draw();if(UI.toast)UI.toast('Could not reach orch.',null,'error')})};
   d.append(sw,el('span','','Turn on typing to run it here'));body.push(d)}
  if(st==='failed'&&res&&res.error){const e=el('p','run-help run-error',String(res.error));e.setAttribute('role','alert');body.push(e)}
  if(err){const e=el('p','run-help run-error',err);e.setAttribute('role','alert');body.push(e)}
  const row=el('div','run-row');
  if(st==='ready'||st==='opening'||st==='failed'){const b=btn((o.primary&&!(st==='failed'&&res&&res.why==='interrupted')?'primary':'outline')+' sm','',open);b.dataset.act='term';
   if(st==='opening'){b.disabled=true;b.setAttribute('aria-busy','true');b.append(el('span','spinner'),el('span','','Opening\u2026'))}else{b.textContent=st==='failed'?'Run again':'Run in terminal';if(pending)b.disabled=true}row.append(b)}
  if(st==='live'&&typeof o.stop==='function'){const b=btn('outline sm',stopping?(going?'Stopping\u2026':'Closing\u2026'):going?'Stop':'Cancel',stop);b.dataset.act='stop';if(stopping){b.disabled=true;b.setAttribute('aria-busy','true')}row.append(b)}
  if(st==='failed'&&typeof o.said==='function'){const b=btn('outline sm',res&&res.why==='interrupted'?'It worked':'It worked anyway',say);b.dataset.act='worked';if(pending)b.disabled=true;row.append(b)}
  if(st==='done'&&o.next){const b=btn((o.primary?'primary':'outline')+' sm','Next card',()=>o.next(res));b.dataset.act='next';row.append(b)}
  /* Run once stays (ORCH-3274): it turns this card into the copy card at orch's own confirm step */
  if(typeof o.once==='function'&&!isOrchCmd(cmd)&&(st==='ready'||st==='failed')){const b=btn('ghost sm','Run once',()=>{const c=UI.runCard(item,{...o,termRun:undefined});
   if(root.replaceWith){root.replaceWith(c);root.runSwap=c;c.runOnce=true;if(root.dataset.key)c.dataset.key=root.dataset.key;root.runUpdate=n=>c.runUpdate(n);const k=c.querySelector&&c.querySelector('[data-act="once"]');if(k)k.click()}});b.dataset.act='once';if(pending)b.disabled=true;row.append(b)}
  if(st!=='done'&&st!=='left'&&!(st==='live'&&typeof o.stop==='function')){const n=btn('outline sm run-leave',noLabel,leave);n.dataset.act='no';if(pending||st==='opening')n.disabled=true;row.append(n)}
  if(row.children&&row.children.length||row.childNodes&&row.childNodes.length)body.push(row);
  if(st==='done'){const l=el('p','meta run-result');l.append(el('strong','',okLabel),res&&res.said?' \u00b7 You said so'+(at?' at '+at:''):' \u00b7 You ran it'+(at?' at '+at:'')+' \u00b7 what it printed is saved as evidence'+(o.ticket?' on '+o.ticket:'')+' (never the password)');body.push(l)}
  if(st==='left'){const d=el('div','run-row'),p=el('span','pill done');p.append(UI.statusIcon?UI.statusIcon('done'):'',el('span','',noLabel));d.append(p,el('span','meta','You answered'+(at?' at '+at:'')));body.push(d)}
  root.replaceChildren(...body);
  if(keys&&keys.focus&&document.activeElement!==keys&&hostEl&&hostEl.contains(keys))keys.focus()}
 let seen=runFacts(o);root.runOpts=o;root.runKind='term';
 root.runUpdate=n=>{n=n||{};if(st==='opening')return;/* its own click answers first; the next poll says it again */const f=runFacts(n);if(f===seen)return;seen=f;Object.assign(o,{underway:n.underway,last:n.last,left:n.left,ran:n.ran});if(st==='left'||st==='done'||pending)return;const back=hadFocus();err='';
  if(n.underway){res=n.last||null;if(termId!==String(n.underway.terminal||''))termId=String(n.underway.terminal||'');setSt('live');return}
  stopping=false;res=n.ran||n.last||null;if(n.ran)at=runWhen(n.ran.at)||hm();
  setSt(n.ran?'done':n.last?'failed':'ready',back?(n.ran?'[data-act="next"]':'[data-act="term"]'):null)};
 draw();return root};
/* Helpers list (ORCH-61): one row per live helper, the same on dashboard Home and in Focus. The state comes from the core
   (orch run status "helper": working | starting | you | waiting | idle | stuck | limit); the page never words it itself.
   UI.helperPill(state, word) -> the worded pill; UI.helperSummary(rows) -> "4 working · 1 needs you · 1 idle";
   UI.helperList(rows, o) -> <section class="card helper-list"> with rows {key, title, href, state, word, meta, actions:[{label, run, key}]},
   o.title (default "Helpers"), o.empty (title when there are no rows), o.emptyText, o.emptyAction {label,onClick}, o.dataKey. */
const HELPER_LOOK={working:['working','working'],starting:['working','working'],you:['needs','needs'],waiting:['','check'],idle:['','todo'],stuck:['failed','needs'],limit:['','check']};
UI.helperPill=(state,word)=>{const [cls,icon]=HELPER_LOOK[state]||['','todo'];const p=el('span','pill helper-pill'+(cls?' '+cls:''));p.dataset.state=state||'';p.append(UI.statusIcon(icon),document.createTextNode(word||''));return p};
const HELPER_COUNT=[['working','working'],['starting','starting'],['you','needs you','need you'],['waiting','waiting'],['idle','idle'],['stuck','stuck'],['limit','stopped on the usage limit']];
UI.helperSummary=rows=>{const n={};(rows||[]).forEach(r=>{n[r.state]=(n[r.state]||0)+1});return HELPER_COUNT.filter(([k])=>n[k]).map(([k,one,many])=>n[k]+' '+(n[k]>1&&many?many:one)).join(' · ')};
/* The meta line under a helper's title, the same words everywhere: "Step 3 of 4 · 52 min", "Since 3 h · your answer",
   "Nothing running for 18 min". row: {state, detail, step:{n,of}, minutes, idle, finished} (minutes: since start, idle: quiet). */
const helperSpan=m=>m==null?'':m<1?'just now':m<60?m+' min':m<1440?Math.round(m/60)+' h':(d=>d+(d===1?' day':' days'))(Math.round(m/1440));
/* ORCH-2314: the core's detail of a helper that waits for an OK carries the start of the call ("Your OK on the screen:
   S=/private/tmp/…; cd /tmp && python3 $S …", ORCH-1808). A list row and the ticket's line say only that it waits; the
   command is shown whole on the OK card of its pane, with the answers. UI.helperWhy(detail) -> the words without it. */
UI.helperWhy=d=>String(d||'').replace(/^(Your (?:answer and your )?OK on the screen):[\s\S]*$/,'$1');
UI.helperMeta=r=>{r=r||{};const d=UI.helperWhy(r.detail);
 if(r.finished&&(r.state==='idle'||r.state==='stuck'))return 'Finished · '+(d||'session still open');
 if(r.state==='you')return [r.idle!=null?'Since '+helperSpan(r.idle):'',d.charAt(0).toLowerCase()+d.slice(1)].filter(Boolean).join(' · ');
 if(r.state==='waiting'||r.state==='idle'||r.state==='stuck'||r.state==='limit')return d;
 return [r.step?'Step '+r.step.n+' of '+r.step.of:'',helperSpan(r.minutes),d].filter(Boolean).join(' · ')};
/* The ticket's one state (ORCH-71): the ticket page strip and Focus show the same pill and word for the same ticket.
   t: {status, questions, bring_back, waiting_on}; helper: the core's helper state {state, word, detail} while a helper runs, else null.
   UI.ticketState(t, helper) -> {pill, word, helper}; pill is a status icon name (todo, working, needs, check, done).
   UI.ticketPill(s) -> the pill for that state: the helper pill while a helper runs, else the status pill. */
/* active with no helper is In progress: Working is said only while a helper runs, so the pill never contradicts
   the ticket's "No helper is working" line (ORCH-415) */
const TICKET_WORD={open:'Backlog',ready:'To do',active:'In progress',waiting:'Needs you',review:'Review',done:'Done',dropped:"Won't do"};
/* ORCH-2314 (owner pick C a of ORCH-2188): a helper that waits for an OK on its screen may say so in its pill (Focus pane) */
const OK_WORD='Waits for your OK';
const HELPER_WORD={working:'Working',starting:'Starting',you:'Needs you',waiting:'Waiting',idle:'Idle',stuck:'Blocked',limit:'Stopped: usage limit'};
const HELPER_PILL={working:'working',starting:'working',you:'needs',waiting:'check',idle:'todo',stuck:'needs',limit:'check'};
UI.ticketState=(t,helper)=>{t=t||{};
 if(t.status==='done')return {pill:'done',word:'Done',helper:null};
 if((t.questions||[]).some(q=>q&&q.answer==null))return {pill:'needs',word:'Needs you',helper:null};
 if(t.status==='review')return {pill:'check',word:'Review',helper:null};
 if(t.bring_back&&t.bring_back.state==='waiting')return {pill:'needs',word:'Needs you',helper:null};
 // a wait for a date, another ticket or the outside (no open question) is Waiting, as the board's lane says (ORCH-235)
 if(t.status==='waiting'&&!(t.waiting_on&&t.waiting_on.kind==='question'))return {pill:'todo',word:'Waiting',helper:null};
 if(helper&&HELPER_WORD[helper.state])return helper.state==='working'?{pill:'working',word:'Working',helper:null}:{pill:HELPER_PILL[helper.state],word:((helper.state==='idle'||helper.state==='stuck')&&/^Quiet\b/.test(helper.word||''))||(helper.state==='you'&&helper.word===OK_WORD)?helper.word:HELPER_WORD[helper.state],helper};
 if(helper)return {pill:'working',word:'Working',helper:null};
 // closed because another ticket replaces it: the word of the list, the board and the Move to menu (ORCH-6543)
 if(t.status==='dropped'&&t.superseded_by)return {pill:'todo',word:'Superseded',helper:null};
 return {pill:'todo',word:TICKET_WORD[t.status]||'To do',helper:null}};
UI.ticketPill=s=>{s=s||{};if(s.helper)return UI.helperPill(s.helper.state,s.word);const p=el('span','pill'+(['working','needs','done'].includes(s.pill)?' '+s.pill:''));p.dataset.state=s.pill||'';p.append(UI.statusIcon(s.pill),document.createTextNode(s.word||''));return p};
UI.helperList=(rows,o)=>{o=o||{};rows=rows||[];const box=el('section','card helper-list');if(o.dataKey)box.dataset.key=o.dataKey;
 const head=el('header','card-h');head.append(el('h2','',o.title||'Helpers'));/* ORCH-1616: no need-you count in the head (the number lives on the Review badge); each row still says Needs you */const sum=UI.helperSummary((rows||[]).filter(r=>r.state!=='you'));if(sum)head.append(el('span','meta helper-sum',sum));box.append(head);
 if(!rows.length){box.append(UI.state({kind:'empty',title:o.empty||'No helper is running',text:o.emptyText||'A helper shows up here while it works on a ticket.',action:o.emptyAction}));return box}
 rows.forEach(r=>{const row=el('div','card-row helper-row');row.dataset.state=r.state||'';if(r.dataKey)row.dataset.key=r.dataKey;
  const main=el('div','grow helper-main'),title=el(r.href?'a':'span','helper-title');if(r.href)title.href=r.href;title.title=(r.key?r.key+' ':'')+(r.title||'');
  if(r.key)title.append(el('span','helper-key',r.key),document.createTextNode(' '));title.append(document.createTextNode(r.title||''));main.append(title);
  const meta=r.meta!=null?r.meta:UI.helperMeta(r);if(meta)main.append(el('p','meta',meta));
  const side=el('div','helper-side');side.append(UI.helperPill(r.state,r.word));
  (r.actions||[]).forEach(a=>{const b=el('button','btn outline sm',a.label);b.type='button';if(a.key)b.dataset.key=a.key;b.onclick=()=>a.run&&a.run(b);side.append(b)});
  row.append(main,side);box.append(row)});
 return box};
/* Status icon: UI.statusIcon('needs') -> <svg class="st needs"> (todo | working | needs | check | done) */
UI.statusIcon=name=>svg('st '+(ST[name]?name:'todo'),ST[name]||ST.todo);
/* Phone bottom bar (ORCH-73): UI.tabbar(items) -> <nav class="tabbar">. items: {label, href | onClick, current, count,
   countLabel, dot, icon (an svg node or markup from icon()), testid}. A count shows only when it is above 0. dot (words, e.g. 'Chat: New answer')
   puts a small dot on the tab and says the words in its name: something new waits behind it (More, ORCH-5724). A button item (no href) is a toggle:
   o.expanded sets aria-expanded, o.controls its aria-controls. Same item keys update in place via UI.tabbar.update(nav, items). */
const tabItem=it=>{const n=it.href!=null?el('a'):el('button');if(it.href!=null)n.href=it.href;else{n.type='button';if(it.controls)n.setAttribute('aria-controls',it.controls)}
 n.dataset.tab=it.key||it.label;if(it.testid)n.dataset.testid=it.testid;fillTab(n,it);if(it.onClick)n.addEventListener('click',it.onClick);return n};
const fillTab=(n,it)=>{const kids=[];if(it.icon){const i=el('span','tab-ic');i.setAttribute('aria-hidden','true');if(typeof it.icon==='string')i.innerHTML=it.icon;else i.append(it.icon);kids.push(i)}
 kids.push(el('span','tab-label',it.label));const c=Number(it.count)||0;
 if(c>0){const b=el('span','count',String(c));kids.push(b)}
 if(it.dot){const d=el('span','dot');d.setAttribute('aria-hidden','true');kids.push(d)}
 n.replaceChildren(...kids);n.setAttribute('aria-label',[it.label,c>0?it.countLabel||String(c):'',it.dot?String(it.dot):''].filter(Boolean).join(', '));
 if(it.href!=null){if(it.current)n.setAttribute('aria-current','page');else n.removeAttribute('aria-current')}
 else{n.setAttribute('aria-expanded',String(!!it.expanded));if(it.current)n.dataset.current='page';else delete n.dataset.current}};
UI.tabbar=(items,o)=>{o=o||{};const nav=el('nav','tabbar'+(o.sample?' tabbar-sample':''));nav.setAttribute('aria-label',o.label||'Main');if(o.id)nav.id=o.id;
 (items||[]).forEach(it=>nav.append(tabItem(it)));return nav};
UI.tabbar.update=(nav,items)=>{(items||[]).forEach(it=>{const n=[...nav.children].find(x=>x.dataset.tab===(it.key||it.label));if(n)fillTab(n,it)})};
/* Short rows (ORCH-73): UI.shortGroup({title, icon:'needs'|'working'|..., count, folded, onToggle, rows, more, key, note, parts}) -> <section class="card short-group">.
   note: a few quiet words under the name. parts (ORCH-4985): folded lines inside the group instead of rows, each {key, label, count,
   note, warn (the note in the warning colour), folded, onToggle, rows, more}.
   rows: {key (the ticket number), title, href, fact, side (a node: pill, chip or button), child, icon (an icon name or node:
   the round lead, ORCH-3902), tone ('attn'|'info'|'ok'), wrap (on a phone the side goes under the words),
   factWrap (the fact shows whole on more lines, never cut: a ticket that waits for two things, ORCH-5705)}. more: {label, onClick}. */
UI.shortRow=r=>{const row=el('div','short-row'+(r.child?' child':'')+(r.wrap?' short-wrap':''));if(r.icon){const i=el('span','short-ic');i.setAttribute('aria-hidden','true');if(r.tone)i.dataset.tone=r.tone;if(typeof r.icon!=='string')i.append(r.icon);else if(typeof window.icon==='function')i.innerHTML=window.icon(r.icon,16);row.append(i)}const g=el('span','grow');const t=r.href?el('a','short-title'):el('span','short-title');
 if(r.href)t.href=r.href;t.title=(r.key?r.key+' ':'')+(r.title||'');if(r.key){const k=el('span','key',r.key);t.append(k,document.createTextNode(' '))}t.append(document.createTextNode(r.title||''));g.append(t);
 if(r.fact)g.append(el('span','short-fact'+(r.factWrap?' wrap':''),r.fact));row.append(g);if(r.side){const s=el('span','short-side');s.append(r.side);row.append(s)}
 if(r.dataKey)row.dataset.key=r.dataKey;return row};
UI.shortGroup=o=>{o=o||{};const sec=el('section','card short-group');if(o.key)sec.dataset.key=o.key;const h=el('header','card-h');const b=el('button');b.type='button';
 b.setAttribute('aria-expanded',String(!o.folded));if(o.icon)b.append(UI.statusIcon(o.icon));b.append(el('span','',o.title||''));
 if(o.count!=null)b.append(el('span','count',String(o.count)));b.append(UI.chevron());if(o.onToggle)b.addEventListener('click',o.onToggle);h.append(b);sec.append(h);
 const list=(rows,more)=>{(rows||[]).forEach(r=>sec.append(UI.shortRow(r)));if(more){const m=el('div','short-more');const mb=el('button','btn ghost sm',more.label);mb.type='button';if(more.onClick)mb.addEventListener('click',more.onClick);m.append(mb);sec.append(m)}};
 if(o.note)sec.append(el('p','short-note group-note',o.note));
 if(!o.folded){list(o.rows,o.more);(o.parts||[]).forEach(p=>{const pb=el('button','short-part');pb.type='button';pb.setAttribute('aria-expanded',String(!p.folded));if(p.key)pb.dataset.key=p.key;const g=el('span','grow');const top=el('span','',(p.label||'')+' ');top.append(el('span','count',String(p.count)));g.append(top);
  if(p.note)g.append(el('span','group-note'+(p.warn?' is-warn':''),p.note));pb.append(g,UI.chevron());if(p.onToggle)pb.addEventListener('click',p.onToggle);sec.append(pb);if(!p.folded)list(p.rows,p.more)})}
 return sec};
/* Pick several (25 Nov, ORCH-2034): UI.bulkBar({count, busy, actions, clear, label, key}) -> <div class="bulk-bar">, the bar under a
   list while rows are picked. "N selected", then the actions (nodes, usually details.menu; their menus open upwards), then
   Clear ({label, onClick} or a node). busy: a short line ("Saving 2 of 5…") with a spinner while the change is saved; the
   actions wait. role=region with a label; the count is a live status. The page draws the row checkboxes (.row-pick). */
UI.bulkBar=o=>{o=o||{};const bar=el('div','bulk-bar');bar.setAttribute('role','region');bar.setAttribute('aria-label',o.label||'Selected');bar.setAttribute('data-toast-clear','');if(o.key)bar.dataset.key=o.key;
 const c=el('span','bulk-count');c.setAttribute('role','status');
 if(o.busy){bar.setAttribute('aria-busy','true');const s=el('span','spinner');s.setAttribute('aria-hidden','true');c.append(s,document.createTextNode(o.busy))}else c.textContent=(o.count||0)+' selected';
 const a=el('div','bulk-actions');(o.actions||[]).forEach(n=>{if(n)a.append(n)});bar.append(c,a);
 let x=o.clear;if(x&&!(x instanceof Node)){const b=el('button','btn ghost sm',x.label||'Clear');b.type='button';if(x.onClick)b.addEventListener('click',x.onClick);x=b}
 if(x){x.classList.add('bulk-clear');bar.append(x)}return bar};
/* The room a page really has (W-001, owner 28 Nov). A page lays out for its page area, not for the window: beside the
   Focus panel a 1440 px window leaves the page 617 px. CSS first: the shell marks the body (body[data-live-narrow] under
   900 px, body[data-live-stack] under 1100 px) and a narrow layout is written for the width query and for the mark. Code
   that must choose between two drawings asks here, and listens on window for 'orch:page-room' (sent when a mark changes).
   UI.pageRoom() -> the page area's width in px (the window's width where there is no shell);
   UI.pageRoom.under(px) -> true when the window or the page area is narrower than px. */
UI.pageRoom=()=>{const m=document.querySelector('main');return m&&m.clientWidth?m.clientWidth:window.innerWidth};
UI.pageRoom.under=px=>window.innerWidth<px||UI.pageRoom()<px;
UI.chevron=()=>{const s=el('span','chev');s.setAttribute('aria-hidden','true');return s};
/* One top for every page (owner D1, 26 Nov, ORCH-2282): the name and one sentence on the left; on the right Settings first,
   then the page's own buttons with its one filled button last. A page inside another page has '← <parent>' above its name,
   the same on the computer and the phone (the phone has no other way back). Text only (textContent); the two drawings are fixed.
   W-006 (owner, 28 Nov, the walk's measurements as the checklist): one place for a page's tag ("Preview"): `tag` puts
   it after the name, on the title's middle, the same on every page; the name and the sentence are 4 px apart; the
   Settings button is 32 px on every page (touch sizes follow the window, never the frame).
   UI.pageTop({title, tag, text, back:{label, href}, settings:href | {href, label, onClick}, actions:[nodes], key}) -> <header> */
const TOP_ICON={back:'<path d="M19 12H5m6-6-6 6 6 6"/>'};
const topIcon=name=>{const s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.setAttribute('class','ic');s.setAttribute('viewBox','0 0 24 24');s.setAttribute('aria-hidden','true');s.innerHTML=TOP_ICON[name];return s};
/* '← <parent>' alone, for a page whose name sits in its own frame (a ticket): UI.pageBack({label, href}) -> <a class="page-back"> */
UI.pageBack=o=>{o=o||{};const a=el('a','page-back');a.href=o.href||'#home';a.dataset.key='page-back';a.append(topIcon('back'),el('span','',o.label||'Back'));return a};
UI.pageTop=o=>{o=o||{};const head=el('header','page-heading page-top');if(o.key)head.dataset.key=o.key;const left=el('div','page-top-text');
 if(o.back&&o.back.href)left.append(UI.pageBack(o.back));
 const h1=el('h1','',o.title||'');if(o.tag){const t=el('span','badge page-tag',String(o.tag));h1.append(' ',t)}
 left.append(h1);if(o.text)left.append(el('p','muted',o.text));head.append(left);
 const acts=[];const st=typeof o.settings==='string'?{href:o.settings}:o.settings;
 if(st&&(st.href||st.onClick))acts.push(UI.settingsButton(st));
 (o.actions||[]).forEach(n=>{if(n)acts.push(n)});
 if(acts.length){const r=el('div','page-heading-actions');r.append(...acts);head.append(r)}
 return head};
/* One look per page state (D4-D6, 26 Nov). Text only (textContent). Every page and add-on page uses these, no own copy.
   UI.pageEmpty({title, text, step, dataKey}) -> <section class="card page-empty">: what is missing (title), one sentence what
     will show up here (text), and the first step (step: a node such as the page's own input and button, or
     {label, href|onClick} for one green button). No step where the helper fills the page: then only the sentence.
   UI.pageNotice({what, still, action, tone, dataKey}) -> <div class="banner page-notice attn|error" role="status">: what
     happened (bold), what still works, and one green button ({label, href|onClick|data:{...}}). Goes right under the
     page name; one per page. tone 'error' for a failure the person must act on (default 'attn').
   UI.settingsButton({href, label, onClick, dataKey, top}) -> <a class="btn outline sm page-settings settings-btn">: gear +
     "Settings", the one way to an add-on's settings. UI.pageTop({settings}) draws it first among the top's buttons; this
     is its only implementation (ORCH-2315). */
const stepButton=(a,cls)=>{const b=el(a.href?'a':'button','btn primary sm'+(cls?' '+cls:''),a.label);if(a.href)b.href=a.href;else{b.type='button';if(a.onClick)b.onclick=a.onClick}
 if(a.data)Object.keys(a.data).forEach(k=>{b.dataset[k]=a.data[k]});return b};
UI.pageEmpty=o=>{o=o||{};const b=el('section','card page-empty');if(o.dataKey)b.dataset.key=o.dataKey;
 if(o.title)b.append(el('h2','',o.title));if(o.text)b.append(el('p','',o.text));
 if(o.step){const s=el('div','page-empty-step');s.append(o.step instanceof Node?o.step:stepButton(o.step));b.append(s)}
 return b};
UI.pageNotice=o=>{o=o||{};const b=el('div','banner page-notice '+(o.tone==='error'?'error':'attn'));b.setAttribute('role',o.tone==='error'?'alert':'status');if(o.dataKey)b.dataset.key=o.dataKey;
 const p=el('p','grow');if(o.what)p.append(el('strong','',o.what));if(o.what&&o.still)p.append(' ');if(o.still)p.append(o.still);b.append(p);
 if(o.action)b.append(o.action instanceof Node?o.action:stepButton(o.action));
 return b};
/* The sentence an add-on page shows when its own data did not load (ORCH-4856, R8.4). The server's plain sentence is kept,
   also out of {"error": "..."}; raw JSON, a web page, a program's trace, a path on the disk, a system error or the
   browser's own words never are: one plain sentence instead. status 0 = no answer. Never pass an exception's message. */
UI.failText=(status,body,fallback)=>{let s=String(body==null?'':body).trim();
 if(/^[[{"]/.test(s)){try{const j=JSON.parse(s);s=j&&typeof j.error==='string'?j.error.trim():''}catch(e){s=''}}
 const raw=!s||s.length>300||/<\/?[a-z!][^>]*>/i.test(s)||/Traceback \(most recent|^\s*File "/m.test(s)||/\[(Errno|WinError) /.test(s)
  ||/\b[A-Z][A-Za-z]*(Error|Exception)\b|Failed to fetch|Load failed/.test(s)
  ||/(^|[\s'"(:=])(~?\/[\w.-]|[A-Za-z]:[\\/]|\\\\|\.orch[\\/])/.test(s);
 return raw?fallback||(!status||status<400||status>=500?'orch did not answer. Try again in a moment.':'That did not work. Try again.'):s};
UI.settingsButton=o=>{o=o||{};const link=!!o.href||!o.onClick,a=el(link?'a':'button','btn outline sm page-settings settings-btn');if(link){a.href=o.href||'#settings/addons';if(o.top)a.target='_top'}else a.type='button';
 if(o.onClick)a.addEventListener('click',o.onClick);a.dataset.key=o.dataKey||'page-settings';
 a.append(svg('ic','<circle cx="12" cy="12" r="3"/><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>'),el('span','',o.label||'Settings'));return a};
/* An add-on page drawn inside the dashboard's frame (Factory, Usage, Files, Skills, Personal, Insights ...) marks the
   place of its Settings button in its own top: <span data-settings-for="skills"></span>. It becomes the same
   UI.settingsButton, leading the dashboard (target _top; frame.js hands the move up) to that add-on's part of Settings. */
UI.fillSettings=root=>{(root||document).querySelectorAll('[data-settings-for]').forEach(s=>{const n=s.dataset.settingsFor;
 if(/^[a-z][a-z0-9-]{1,31}$/.test(n||''))s.replaceWith(UI.settingsButton({href:'/#settings/addons/'+n,top:true}));else s.remove()})};
if(typeof document!=='undefined'&&document.querySelectorAll){if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',()=>UI.fillSettings());else UI.fillSettings()}
/* Empty / error / loading state: UI.state({kind:'empty'|'error'|'loading', title, text, icon, action:{label, onClick}})
   icon: an icons.js name (the page's own icon, SX-10); without one the empty mark is the To do ring.
   action:{label, href, target} draws the button as a link (another page, e.g. '/#tickets' with target '_top' from an add-on frame). */
UI.state=o=>{o=o||{};const kind=o.kind||'empty';
 if(kind==='loading'){const b=el('div','card pad-card skeleton-late');b.setAttribute('aria-busy','true');['title','line','line short'].forEach(c=>b.append(el('span','skeleton '+c)));return b}
 const b=el('div','empty-state'+(kind==='error'?' err':''));if(kind==='error')b.setAttribute('role','alert');
 const ico=el('span','ico');if(kind==='error')ico.append(el('span','dot-err'));else if(o.icon&&typeof window.icon==='function')ico.innerHTML=window.icon(String(o.icon),20);else ico.append(UI.statusIcon('todo'));b.append(ico);
 if(o.title)b.append(el('strong','',o.title));if(o.text)b.append(el('p','',o.text));
 if(o.action){const link=typeof o.action.href==='string';const a=el(link?'a':'button','btn '+(kind==='error'?'primary':'outline')+' sm',o.action.label);
  if(link){a.href=o.action.href;if(o.action.target)a.target=o.action.target}else a.type='button';if(o.action.onClick)a.onclick=o.action.onClick;b.append(a)}
 return b};
/* Launch (ORCH-1037): the short "starting" moment between pressing Start in a form and landing on what it made.
   UI.launch({title, sub, steps:['Creating the ticket','Starting your helper','Opening it']}) -> {el, step(i), warn(i, text), finish(title), fail()}.
   step(i) marks the steps before i done and step i working; warn(i, text) marks step i as needing you, with new words; finish() marks all done and fades the box out. role=status, so a
   screen reader hears each step. Text only (textContent). Reduced motion: no spin, no fade (motion.css). */
UI.launch=o=>{o=o||{};const box=el('div','launch');box.setAttribute('role','status');box.setAttribute('aria-live','polite');
 const mark=el('div','launch-mark');mark.setAttribute('aria-hidden','true');mark.append(el('span','launch-ring'),el('span','launch-core'));
 const title=el('h2','launch-title',o.title||'Starting');box.append(mark,title);if(o.sub)box.append(el('p','launch-sub meta',o.sub));
 const list=el('ol','launch-steps'),rows=(o.steps||[]).map(t=>{const li=el('li');li.dataset.state='todo';li.append(UI.statusIcon('todo'),el('span','',t));list.append(li);return li});
 if(rows.length)box.append(list);
 const mark_=(li,st)=>{if(li.dataset.state===st||li.dataset.state==='needs')return;li.dataset.state=st;li.firstChild.replaceWith(UI.statusIcon(st==='active'?'working':st))};
 const api={el:box,step(i){rows.forEach((li,n)=>mark_(li,n<i?'done':n===i?'active':'todo'))},
  warn(i,t){const li=rows[i];if(!li)return;mark_(li,'needs');if(t)li.lastChild.textContent=t},
  finish(t){rows.forEach(li=>mark_(li,'done'));box.dataset.done='true';if(t)title.textContent=t;box.classList.add('launch-out')},
  fail(){box.remove()}};
 api.step(0);return api};
/* Example picture (ORCH-6421): "What you get" on a ticket orch is setting up. Labels only, grey bars where the real
   content comes, so nobody takes it for a result. UI.examplePicture({title, rows, cols, ask, options}, {link}) -> figure:
   rows alone = a list, rows + cols = a table, ask + options = a question people answer; link:true = a page with an
   address. Text only (textContent). */
UI.examplePicture=(s,o)=>{s=s||{};o=o||{};const arr=v=>Array.isArray(v)?v:[],W=[72,54,86,63,78,48];let w=0;
 const bar=()=>el('i','expic-bar w'+W[w++%W.length]),f=el('figure','expic');f.setAttribute('role','img');
 const rows=arr(s.rows).slice(0,4),cols=arr(s.cols).slice(0,3),opts=arr(s.options).slice(0,3),ask=s.ask&&opts.length>1;
 f.setAttribute('aria-label','Example of what you get: '+[s.title,rows.length&&(cols.length?'a table with '+cols.join(', '):'a list'),ask&&'the question '+s.ask].filter(Boolean).join(', '));
 const top=el('div','expic-top');top.append(el('span','chip','Example'));if(o.link||ask)top.append(el('span','expic-addr','Link'));
 const body=el('div','expic-body'),parts=el('div','expic-parts'+(rows.length&&ask?' two':''));
 if(rows.length&&cols.length){const t=el('div','expic-table c'+cols.length);t.append(el('b'),...cols.map(c=>el('b','',c)));
  rows.forEach(r=>{t.append(el('span','',r));cols.forEach(()=>{const c=el('span');c.append(bar());t.append(c)})});parts.append(t)}
 else if(rows.length){const l=el('div','expic-list');rows.forEach((r,i)=>{const li=el('div');li.append(el('b','',String(i+1)),el('span','',r),bar());l.append(li)});parts.append(l)}
 if(ask){const a=el('div','expic-ask');a.append(el('strong','',s.ask),...opts.map(x=>el('span','expic-opt',x)));parts.append(a)}
 body.append(el('strong','expic-title',s.title||''),parts);f.append(top,body);return f};
/* Starting pane (W-047, owner 28 Nov: "a loading animation, then open"): what a pane shows between the click that starts
   a session and the session itself. The pane is already in its place and size; this fills it, and the session's own
   body replaces it (it fades in with .pane-settle, never a jump). UI.startingPane({name, state, text, onRetry}):
   state 'starting' (spinner, "Starting <name>…"), 'slow' (over about 3 s: it still works), 'failed' (the reason and
   Try again, role=alert). role=status for the other two. Text only (textContent). Reduced motion: no spin (motion.css). */
UI.startingPane=o=>{o=o||{};const st=['slow','failed'].includes(o.state)?o.state:'starting',name=String(o.name||'the session');
 const box=el('div','pane-starting');box.dataset.state=st;box.setAttribute('role',st==='failed'?'alert':'status');if(st!=='failed')box.setAttribute('aria-busy','true');
 if(st!=='failed'){const sp=el('span','spinner');sp.setAttribute('aria-hidden','true');box.append(sp)}else box.append(el('span','dot-err'));
 box.append(el('strong','pane-starting-t',st==='failed'?name+' did not start':(st==='slow'?'Still starting '+name+'…':'Starting '+name+'…')));
 box.append(el('p','meta pane-starting-m',o.text||(st==='failed'?'Try again, or close this pane.':st==='slow'?'This takes longer than usual. It opens here when it is ready.':'It opens here in a moment.')));
 if(st==='failed'&&typeof o.onRetry==='function'){const b=el('button','btn sm primary','Try again');b.type='button';b.dataset.key='pane-starting-again';b.onclick=o.onRetry;box.append(b)}
 return box};
/* Stat tile: UI.stat('Done this week', '12', {delta:'+3 vs last week', dir:'up'}) */
UI.stat=(label,value,o)=>{o=o||{};const t=el('div','stat-tile');t.append(el('span','stat-label',label),el('span','stat-value',String(value)));if(o.delta)t.append(el('span','stat-delta'+(o.dir?' '+o.dir:''),o.delta));return t};
/* 7-day line: UI.spark([3,5,4,0,2,6,4], {label:'Last 7 days: …', tone:1..7}); an svg with one line, highest value at the top */
UI.spark=(values,o)=>{o=o||{};const NS='http://www.w3.org/2000/svg',w=72,h=24,v=(values||[]).map(n=>Math.max(0,Number(n)||0)),max=Math.max(1,...v),last=Math.max(1,v.length-1);const svg=document.createElementNS(NS,'svg');svg.setAttribute('viewBox','0 0 '+w+' '+h);svg.setAttribute('class','spark');svg.setAttribute('preserveAspectRatio','none');svg.setAttribute('role','img');svg.setAttribute('aria-label',o.label||('Last '+v.length+' days: '+v.join(', ')));if(o.tone)svg.dataset.tone=String((Number(o.tone)-1)%7+1);const line=document.createElementNS(NS,'polyline');line.setAttribute('points',v.map((n,i)=>(i*w/last).toFixed(1)+','+(h-2-n*(h-4)/max).toFixed(1)).join(' '));line.setAttribute('vector-effect','non-scaling-stroke');svg.append(line);return svg};
/* Area chart over time (ORCH-3681, Monitor's live numbers): UI.areaChart(points, {start, end, max, limit, tone, label,
   fmt, tfmt, height, step, gap}). o.step (seconds): each point covers that long (an hour, a day), drawn as a step;
   a pause longer than o.gap (default 1.5 steps) breaks the line. points = [{t: seconds, v: number|null}], oldest first; each is drawn at its true time between
   o.start and o.end (a short history is not stretched: the time before the first point is a dotted base line).
   A fixed scale 0..o.max (never auto: small noise must not look like a crisis), o.limit a dashed line, o.tone
   calm|near|full colours line and fill. A null value breaks the line. Hover or touch shows a cross line and
   "<tfmt(t)> · <fmt(v)>" in .area-tip. Returns <div class="area-chart">. Text by textContent only. */
UI.areaChart=(points,o)=>{o=o||{};const W=300,H=100,box=el('div','area-chart');box.dataset.tone=['near','full'].includes(o.tone)?o.tone:'calm';if(o.height)box.style.setProperty('--area-h',Number(o.height)+'px');
 const t0=Number(o.start)||0,t1=Math.max(t0+1,Number(o.end)||0),max=Math.max(1e-9,Number(o.max)||1),fmt=o.fmt||(v=>String(Math.round(v))),tfmt=o.tfmt||(t=>new Date(t*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}));
 const pts=(points||[]).filter(p=>p&&Number.isFinite(Number(p.t))&&Number(p.t)>=t0-1&&Number(p.t)<=t1+1).map(p=>({t:Number(p.t),v:p.v==null||!Number.isFinite(Number(p.v))?null:Math.max(0,Math.min(max,Number(p.v)))}));
 const X=t=>((t-t0)/(t1-t0)*W),Y=v=>(H-1-v/max*(H-2));
 const s=document.createElementNS(NS,'svg');s.setAttribute('viewBox','0 0 '+W+' '+H);s.setAttribute('preserveAspectRatio','none');s.setAttribute('role','img');
 const vals=pts.filter(p=>p.v!=null);s.setAttribute('aria-label',(o.label||'Chart')+(vals.length?': '+vals.length+' readings, last '+fmt(vals[vals.length-1].v):': no readings yet'));
 const mk=(tag,cls,attrs)=>{const n=document.createElementNS(NS,tag);n.setAttribute('class',cls);for(const k in attrs)n.setAttribute(k,attrs[k]);n.setAttribute('vector-effect','non-scaling-stroke');s.append(n);return n};
 const first=vals.length?vals[0].t:t1;if(X(first)>1)mk('line','area-before',{x1:0,y1:H-1,x2:X(first).toFixed(1),y2:H-1});
 const step=Math.max(0,Number(o.step)||0),gap=Number(o.gap)||(step?step*1.5:Infinity);
 let seg=[];const segs=[];for(const p of pts){if(p.v==null||(seg.length&&p.t-seg[seg.length-1].t>gap)){if(seg.length)segs.push(seg);seg=[];}if(p.v!=null)seg.push(p)}if(seg.length)segs.push(seg);
 for(const g of segs){const xy=[];for(const p of g){xy.push([X(p.t),Y(p.v)]);if(step)xy.push([X(Math.min(t1,p.t+step)),Y(p.v)])}if(xy.length===1)xy.push([xy[0][0]+2,xy[0][1]]);
  const line=xy.map(a=>a[0].toFixed(1)+','+a[1].toFixed(1)).join(' ');
  mk('polygon','area-fill',{points:xy[0][0].toFixed(1)+','+H+' '+line+' '+xy[xy.length-1][0].toFixed(1)+','+H});mk('polyline','area-line',{points:line})}
 if(o.limit!=null&&Number(o.limit)>0&&Number(o.limit)<max)mk('line','area-limit',{x1:0,x2:W,y1:Y(Number(o.limit)).toFixed(1),y2:Y(Number(o.limit)).toFixed(1)});
 const cross=mk('line','area-cross',{x1:0,x2:0,y1:0,y2:H});cross.style.display='none';const tip=el('span','area-tip');tip.hidden=true;box.append(s,tip);
 const at=e=>{if(!vals.length)return;const r=s.getBoundingClientRect();const t=t0+(Math.max(0,Math.min(r.width,e.clientX-r.left))/Math.max(1,r.width))*(t1-t0);let b=vals[0];for(const p of vals)if(Math.abs(p.t-t)<Math.abs(b.t-t))b=p;const x=X(b.t).toFixed(1);cross.setAttribute('x1',x);cross.setAttribute('x2',x);cross.style.display='';tip.textContent=tfmt(b.t)+' · '+fmt(b.v);tip.hidden=false};
 const off=()=>{cross.style.display='none';tip.hidden=true};s.addEventListener('pointermove',at);s.addEventListener('pointerdown',at);s.addEventListener('pointerleave',off);s.addEventListener('pointercancel',off);
 return box};
/* Progress with a label: UI.progress(3, 5, 'steps'[, 'Name read out', default Progress]) */
UI.progress=(value,max,unit,label)=>{const w=el('div','progress-labeled'),bar=el('div','progress');bar.setAttribute('role','progressbar');bar.setAttribute('aria-label',label||'Progress');bar.setAttribute('aria-valuetext',value+' of '+max+(unit?' '+unit:''));bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax',String(max));bar.setAttribute('aria-valuenow',String(value));const f=el('span');f.style.width=Math.max(0,Math.min(100,max?value/max*100:0))+'%';bar.append(f);const t=el('div','progress-text');t.append(el('span','',value+' of '+max+(unit?' '+unit:'')));w.append(bar,t);return w};
/* Sheet: UI.sheet('Title', node) opens the side sheet (native dialog, same lifecycle as every dialog); returns the dialog */
UI.sheet=(title,content)=>{const d=el('dialog','sheet');d.setAttribute('aria-label',title);const h=el('div','sheet-h');h.append(el('h2','',title));const x=el('button','btn ghost icon sm');x.type='button';x.setAttribute('aria-label','Close');x.textContent='×';x.onclick=()=>d.close();h.append(x);d.append(h,content);d.addEventListener('close',()=>d.remove(),{once:true});document.body.append(d);d.showModal();return d};
/* Table: UI.table([{key,label,sort:true}], rows, {empty, emptyText, emptyAction:{label,onClick}}) sortable by click or Enter on a header; text goes through textContent */
UI.table=(cols,rows,o)=>{o=o||{};const wrap=el('div','table-wrap'),table=el('table'),thead=el('thead'),tr=el('tr'),tbody=el('tbody');let sortKey=null,dir=1;
 const draw=()=>{tbody.replaceChildren();const list=rows.slice();if(sortKey)list.sort((a,b)=>String(a[sortKey]).localeCompare(String(b[sortKey]),undefined,{numeric:true})*dir);
  if(!list.length){const r=el('tr'),c=el('td');c.append(UI.state({kind:'empty',title:o.empty||'Nothing here yet',text:o.emptyText,action:o.emptyAction}));c.colSpan=cols.length;r.append(c);tbody.append(r)}
  list.forEach(row=>{const r=el('tr');cols.forEach(c=>r.append(el('td','',row[c.key]==null?'':String(row[c.key]))));tbody.append(r)});
  [...tr.children].forEach((th,i)=>{if(cols[i].sort)th.setAttribute('aria-sort',cols[i].key===sortKey?(dir>0?'ascending':'descending'):'none')})};
 cols.forEach(c=>{const th=el('th','',c.label);th.scope='col';if(c.sort){th.setAttribute('aria-sort','none');th.tabIndex=0;th.append(UI.chevron());const go=()=>{dir=sortKey===c.key?-dir:1;sortKey=c.key;draw()};th.onclick=go;th.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();go()}}}tr.append(th)});
 thead.append(tr);table.append(thead,tbody);wrap.append(table);draw();return wrap};
/* Swipe review deck (draft 15 Nov, revised after the Codex challenge): UI.swipeDeck(host, items, o)
   o: {mode:'phone'|'desk', start, picked:{itemId:'C'}, voice (false: text only, no mic or clips), answered:{itemId:{verdict,note}}, later:[ids], pins:{itemId:[pin]}, quiet, transcript, onDecide(item, verdict, note), attach (UI.composer options: accept, maxFiles, maxBytes, voice; the comment sheet takes screenshots, files and a voice note, note.changes.files), onNote(item, text, files)->Promise<{ok,error?}> (adds "Add note" to the Comment sheet: words saved, card stays, no verdict), onUndo(item), onChange(),
       canUndo(item) (false once the answer is saved for good: Undo is then not offered, ORCH-183),
       listTitle (the list's heading and the phone's list button, default "All cards"; Review says "Needs you", ORCH-2316),
       laterDays (item -> [{label, onPick(item), keep}] or null; ORCH-3005: Later opens Later today and these days, the page puts
       the ticket off until the day picked; no other put-off button on the card)}
   item.joint (ORCH-5197, ORCH-5059 pick A): the questions this card answers together ([item]); item.jointRows [{name, text}] draws a
       row for each with "Answer alone" (o.onAlone(question)); every count takes such a card as that many. item.jointAll: a
       question opened out of a joint card of that many: "Answer all N together" (o.onTogether(item)) goes back
   item.files: [{label, type:'img'|'page'|'file', src}] the result's own files (a Check card), as tiles that open them
   item.oneTap (ORCH-1847, a plain reversible question orch marks one_tap): tapping (or Enter on) a named answer answers
       it at once, as on Home; no Use button; Comment, None of these, Later and Undo stay. A deck of one card drops its
       count, bar, All and "1 of 1" row (Undo shows while it works)
   item.answers: [{label, picked}] the card's own answer buttons in place of the three (a Factory start: Not now, Change it,
       Start); all outlined, so the costly one is never the easiest click; each answers ok with that pick
   item.kind 'stuck' (ORCH-1108): work that stopped; never Looks good / Don't do / Comment, only its own buttons (Remind,
       Start fresh, Merge) or none; item.href (a link in this page, '#ticket/<id>') is its Open button, same tab
   item.hint: one plain line in the foot saying what the card's own buttons do
   o.decisionFirst (true, or a function read at each draw; ORCH-2182 Focused review A): the card says "You decide: <the
       question>" first, then "If you wait: <item.ifWait>" and one "What matters" box with item.facts (up to 4 lines),
       each only when given; the card's links and Open fold into one More menu. Off: the card as before
       With it, item.said ({who: you|person|rule, name, src, day, words, stale}, ORCH-2183) draws one line under the box:
       "You said on 21 Nov: “…” · open" (open = o.ticketLink), "This may be out of date" when stale
       With it (ORCH-2184, Focused review C) the keys are 1 2 3 (the answers in the bar, left to right, the digits show
       on the buttons), J next card, K card before, M opens More, U undo; Esc o.onEscape in every mode (a group on Review: every card again);
       the arrow keys stay. A new card comes in with the kit's page motion (orch.enter). o.endView(): the element shown
       when every card is answered, in place of the summary (a round's "What you decided")
       With it (ORCH-2186, Focused review E), item.ideas (2 to 12 lines) draws one row per idea with Keep / Later / No in
       place of the preview; the ok answer is "Save" ("Save, N left for later" when some stay) and answers ok with
       note.ideas = {keep:[n], no:[n], later:[n]} (numbers from 1); with item.ideaWords, each line's own answers and
       note.picks = {n: words} (ORCH-4983). Nothing sorted: Save asks to sort one first
       With it (ORCH-2185, Focused review D), o.moreItems(item) gives the page's own rows for the More menu
       ([{label, icon, href, onClick(item, event), key}]; the Review page: Ask about this, Watch the helper)
   o.liveButton(item) -> {label, onClick} or null (ORCH-6882): one button on the card itself, with or without
       decisionFirst, never in More (the Review page: Open in Live, the ticket's chat full screen)
   Answers are buttons and keys only, no swipe (owner 16 Nov: "we already have the arrows or buttons to click"):
   → approve (the button names the action: it.okLabel, "Use C"), ← Don't do / Send back / None of these,
   ↓ comment sheet whose buttons name the outcome ("Send back for changes" / "Use C with these changes"),
   ↑ Later (stays unanswered, goes to the end); Space bigger, B before/after, O all, Z undo. A tap on an option picks
   it, a tap on the picture opens it bigger. The answered card fades; nothing flies. Every card says what happens
   when you approve (it.then). Item extras: text (the question), group, suggest ('ok'|'no'), links [{label,url}].
   verdicts: ok | no | talk | later. note: {picked, changes:{text, clips, pins:[{n,on,x,y,text}]}, about}
   ORCH-477 (owner pick B, 18 Nov): a card is as tall as what it holds (no fixed frame); the answers sit in one bar pinned
   to the bottom of the screen with the "If you approve" line in it, so nothing hides under the bar. A result's files
   open large in the page (UI.reviewViewer, review.js), a PDF tile shows its first page (FileViewer.thumb). Compare:
   tick two cards, or two options of one choice, and they stand side by side, each with its own answers; Close goes
   back to one card. deck.tick(ref), deck.compare([ref, ref]), deck.ticked, deck.tickBox(ref, label) (the checkbox the
   "All cards" lists use), deck.optionRefs(item) ([{ref, label}] for a choice with two or more option pictures).
   A phone shows "All cards · 1 of N" with ← → above the card; the list (with its ticks) is one tap away. */
/* The words box of a card (UI.docBox(preview, headingTag)): heading, paras, numbered steps, and the little structure
   a merge card carries (ORCH-183): a status line with a tone (done | working | failed, a pill with its icon), rows
   (title, a ticket key chip, the number on the right) and a small footer. Text only via textContent. */
UI.docBox=(p,hTag)=>{p=p||{};const d=el('div','doc');const st=p.status;
 if(st&&st.text){const tone=st.tone==='failed'?'failed':st.tone==='working'?'working':'done',s=el('p','pill doc-status '+tone);s.append(UI.statusIcon(tone==='failed'?'needs':tone),el('span','',st.text));d.append(s)}
 if(p.headline)d.append(el('p','doc-headline',p.headline));
 if(p.progress&&p.progress.total>0){const g=el('div','doc-progress'),b=el('div','progress'),f=el('span');f.style.width=Math.round(p.progress.done/p.progress.total*100)+'%';b.append(f);g.append(b,el('span','meta',p.progress.done+' of '+p.progress.total+' steps done'));d.append(g)}
 if(Array.isArray(p.chips)&&p.chips.length){const r=el('div','doc-chips');const T={ok:'success',warn:'warning',bad:'danger',info:'info'};p.chips.forEach(c=>r.append(el('span','chip '+(T[c.tone]||'info'),c.text)));d.append(r)}
 if(Array.isArray(p.flow)&&p.flow.length){const r=el('div','doc-flow');p.flow.forEach((t,i)=>{if(i)r.append(el('span','doc-arrow','→'));r.append(el('span','doc-box',t))});d.append(r)}
 if(p.chart&&Array.isArray(p.chart.bars)){const max=Math.max(...p.chart.bars.map(b=>Math.abs(b.value)),1),r=el('div','doc-chart');r.setAttribute('role','img');r.setAttribute('aria-label',p.chart.bars.map(b=>b.label+' '+b.value+(p.chart.unit||'')).join(', '));
   p.chart.bars.forEach(b=>{const row=el('div','doc-bar'),t=el('div','progress'),f=el('span');f.style.width=Math.round(Math.abs(b.value)/max*100)+'%';t.append(f);row.append(el('span','',b.label),t,el('b','',b.value+(p.chart.unit||'')));r.append(row)});d.append(r)}
/* diff lines (ORCH-429): a file's name above its lines, a risky line marked red with why (l.risk) */
 if(Array.isArray(p.diff)&&p.diff.length){const r=el('div','doc-diff');let last=null;p.diff.forEach(l=>{if(l.file&&l.file!==last)r.append(el('div','doc-diff-file',l.file));last=l.file||last;
   const row=el('div','doc-line '+(l.op==='+'?'add':'del')+(l.risk?' risk':''),l.op+' '+l.text);if(l.risk)row.append(el('span','doc-risk',l.risk));r.append(row)});d.append(r)}
 if(p.heading)d.append(el(hTag||'h4','',p.heading));
/* ORCH-3934: a Markdown file on a card (orch ask --file notes.md) reads formatted: headings, lists, code blocks,
   through the one safe Markdown renderer of the file viewer (text only via textContent). The card keeps the file's
   blank-line paragraphs, so joined again they are the file's text. Without the file viewer: plain paragraphs. */
 const md=Array.isArray(p.paras)&&p.paras.length&&(p.md===true||/\.(md|markdown)$/i.test(String(p.heading||'')))&&window.FileViewer&&window.FileViewer.renderMd;
 if(md)d.append(md(p.paras.join('\n\n')));else(p.paras||[]).forEach(x=>d.append(el('p','',x)));
 if(Array.isArray(p.rows)&&p.rows.length){const ul=el('ul','doc-rows');p.rows.forEach(r=>{if(!r||!r.title)return;const li=el('li','doc-row');li.append(el('span','doc-row-title',r.title));
   if(r.key)li.append(el('span','chip doc-row-key',r.key));if(r.n)li.append(el('span','doc-row-n','#'+r.n));ul.append(li)});d.append(ul)}
 if(p.steps){const ol=el('ol');p.steps.forEach(x=>ol.append(el('li','',x)));d.append(ol)}
 if(p.foot)d.append(el('p','doc-foot',p.foot));
 if(Array.isArray(p.details)&&p.details.length){const dt=el('div','doc-details');p.details.forEach(x=>dt.append(el('p','meta',x)));d.append(dt)}
 return d};
/* ORCH-2186: an ideas card's answer in a few words ("2 kept, 1 no, 5 for later"); the deck, the round end and the
   dashboard's answered list say the same */
UI.ideasWord=(sorted,total)=>{const k=(sorted&&sorted.keep||[]).length,no=(sorted&&sorted.no||[]).length,l=Math.max(0,(total||0)-k-no);return k+' kept, '+no+' no'+(l?', '+l+' for later':'')};
/* ORCH-4983: the same for a card whose lines have their own answers ("3 answered, 1 left as it is") */
UI.picksWord=(picks,total)=>{const n=Object.keys(picks||{}).length,l=Math.max(0,(total||0)-n);return n+' answered'+(l?', '+l+' left as '+(l===1?'it is':'they are'):'')};
/* ORCH-6592: and for a card answered by picking ("Rot", "Use B with changes"), '' when nothing was picked */
UI.pickedWord=(it,note)=>{if(!note||!note.picked)return '';const own=Array.isArray(it.answers)?it.answers.filter(x=>x&&x.label&&x.picked):[];if(own.length)return (own.find(x=>x.picked===note.picked)||{}).label||note.picked;return (it.oneTap===true&&!note.changes?note.picked:'Use '+note.picked)+(note.changes?' with changes':'')};
UI.swipeDeck=(host,items,o)=>{o=o||{};const mode=o.mode||'desk',ic=(n,z)=>{const t=document.createElement('template');t.innerHTML=window.icon?window.icon(n,z||20):'';return t.content};
 let idx=o.start||0,overlay=null,overlayBack=null,cur=null,busy=false,pairSide=0,showing=false;const canCompare=o.compare!==false;/* O-06 (owner, 28 Nov): o.compare:false is a deck with no Compare: no button, no ticks, no pair */
 let ticked=canCompare?(o.ticked||[]).slice(0,2):[],picking=canCompare&&!!o.picking;const done=[],ans={},pins={},drafts={},later=new Set(o.later||[]),picked=Object.assign({},o.picked);
 Object.assign(pins,o.pins);Object.assign(drafts,o.drafts);/* ORCH-5463: words typed before this deck was built (a save that failed, a redraw) */Object.entries(o.answered||{}).forEach(([id,a])=>{const it=items.find(x=>x.id===id);if(it)ans[id]={verdict:a.verdict,note:a.note||null,item:it}});
 const weigh=xs=>xs.reduce((n,it)=>n+(it&&Array.isArray(it.joint)?it.joint.length:isList(it)?it.rows.length:1),0);/* a joint card counts as its questions (ORCH-5197), the list of results as its tickets (ORCH-4902) */
 host.classList.add('swipe','swipe-'+mode);host.tabIndex=0;host.addEventListener('blur',()=>host.classList.remove('quiet-focus'));
 const focusHost=()=>{host.classList.add('quiet-focus');host.focus({preventScroll:true})};
 /* ORCH-5119: an answer by a button: the button goes with its card or stands for the next one, so the deck takes the focus and its keys (undo first) work */
 const holdsFocus=()=>{const a=document.activeElement;return !!a&&a!==host&&typeof host.contains==='function'&&host.contains(a)};
 host.setAttribute('role','region');host.setAttribute('aria-label','Review, one item at a time');
 const btn=(cls,children,label)=>{const b=el('button',cls);b.type='button';children.forEach(c=>b.append(c));if(label)b.setAttribute('aria-label',label);return b};
 /* top: progress words, All, Undo */
 const top=el('div','swipe-top'),count=el('span'),bar=el('div','progress'),fill=el('span');bar.append(fill);
 const allBtn=btn('btn ghost sm swipe-all',[ic('cards',16),'All'],'All cards');allBtn.onclick=()=>openOverview();
 const undoBtn=btn('btn ghost sm',[ic('undo',16),'Undo']);undoBtn.onclick=()=>undo();
 /* Undo only while the last move can still be taken back (a Later for UNDO_MS, ORCH-4896: its card only moved to the end;
    an answer while o.canUndo says so) */
 const UNDO_MS=6000,undoable=()=>{const l=done[done.length-1];return !!l&&(l.laterOnly?!l.over:!o.canUndo||!!o.canUndo(l.item))};
 /* what just happened ("Later", "Looks good") shows here, next to its Undo, for a few seconds: no floating box over the
    card, the answers or the page header (ORCH-421, owner review 18 Nov) */
 const note=el('span','swipe-note');note.hidden=true;note.setAttribute('aria-hidden','true');let noteT=0;
 const say=msg=>{note.textContent=msg;note.hidden=false;syncTop();clearTimeout(noteT);noteT=setTimeout(()=>{note.hidden=true;syncTop()},UNDO_MS)};
 /* ORCH-1847: one card has no "0 answered · 1 waiting", bar, All or "1 of 1" (the page says how many wait); Undo shows
    while it works. Many cards, or one whose option pictures can be compared, keep the whole row. */
 /* one card with nothing to compare: no count, bar, All, "1 of 1" or side list to steer with (ORCH-1847) */
 const lone=()=>items.length===1&&!(canCompare&&optionRefs(items[0]).length);
 /* W-038 (owner, 28 Nov): the count, the bar and Undo appear with the first answer: before it the row says nothing new
    (the page names how many wait) and a greyed-out Undo is noise. A move that can be taken back (Later) shows Undo.
    ORCH-4896 (owner, 22 Dec): once its time is over Undo leaves, never a greyed-out one; focus on it goes to the deck. */
 const syncTop=()=>{undoBtn.disabled=!undoable();const one=lone(),fresh=!Object.keys(ans).length;[allBtn,jumpRow].forEach(x=>{x.hidden=one});[count,bar].forEach(x=>{x.hidden=one||fresh});{const had=undoBtn.disabled&&document.activeElement===undoBtn;undoBtn.hidden=undoBtn.disabled;if(had)focusHost()}
  top.classList.toggle('is-fresh',fresh&&undoBtn.hidden&&note.hidden);top.hidden=one&&undoBtn.hidden&&note.hidden};
 /* a phone: "All cards · 1 of N" and ← → above the card (the whole list with its ticks is one tap away) */
 const jumpRow=el('div','swipe-jump phone-only'),jPos=el('span','meta'),jAll=btn('btn outline swipe-jump-all',[ic('cards',16),el('span','',o.listTitle||'All cards'),jPos]),jPrev=btn('btn outline',['←'],'Previous card'),jNext=btn('btn outline',['→'],'Next card');
 jAll.onclick=()=>openOverview();jPrev.onclick=()=>step(-1);jNext.onclick=()=>step(1);jumpRow.append(jAll,jPrev,jNext);
 top.append(count,note,bar,allBtn,undoBtn,jumpRow);
 const stage=el('div','swipe-stage'),live=el('div','sr-only');live.setAttribute('aria-live','polite');
 /* bottom: the three answers + Later */
 const acts=el('div','swipe-actions');
 /* ORCH-6431: the button that was pressed shows that its answer is on the way until the next card stands there, and the
    second press of a double click, which would land on that next card, answers nothing */
 let pressed=null;const sending=()=>{busy=true;if(pressed&&pressed.isConnected){pressed.setAttribute('aria-busy','true');const s=el('span','spinner');s.setAttribute('aria-hidden','true');pressed.append(s)}};
 const sent=()=>{busy=false;if(pressed){pressed.removeAttribute('aria-busy');pressed.querySelector(':scope > .spinner')?.remove();pressed=null}};
 acts.addEventListener('click',e=>{if(busy||e.detail>1&&performance.now()-shownAt<350){e.preventDefault();e.stopPropagation();return}pressed=e.target.closest?e.target.closest('button'):null;setTimeout(()=>{if(!busy)pressed=null})},true);
 const mk=(cls,icon,label,key,fn)=>{const r=el('span','ring');if(icon)r.append(ic(icon,18));const l=el('span','act-label'),w=el('span','act-word',label);l.append(w);if(key)l.append(el('kbd','',key));const b=btn('swipe-act '+cls,icon?[r,l]:[l]);b.onclick=fn;return b};
 const noBtn=mk('no','x',"Don't do",'←',()=>fly('no')),talkBtn=mk('talk',o.voice?'mic':'comment','Comment','↓',()=>fly('talk')),okBtn=mk('ok','check','Looks good','→',()=>fly('ok'));
 const laterBtn=btn('btn ghost sm swipe-later',['Later']);laterBtn.append(el('kbd','','↑'));laterBtn.onclick=()=>fly('later');
 /* ORCH-3005 (docs/wording.md: one Later, the choices under it are times only): when o.laterDays(item) gives days for a
    card (a ticket's own question, ORCH-2431), Later opens its times: Later today (the card goes to the back, as ↑ does),
    then each time the page gives ({label, onPick(item), keep}: the page puts the ticket off until then; keep: the page
    asks first, the card stays). No other put-off button. */
 const laterPick=el('details','dropdown swipe-later swipe-later-pick'),laterSum=el('summary','btn ghost sm','Later'),laterMenu=el('div','menu');laterPick.hidden=true;
 laterSum.append(el('kbd','','↑'));laterSum.setAttribute('aria-haspopup','menu');laterSum.dataset.key='later';laterMenu.setAttribute('role','menu');laterPick.append(laterSum,laterMenu);
 laterPick.addEventListener('pointerdown',e=>e.stopPropagation());laterPick.addEventListener('keydown',e=>{if(e.key==='Escape'&&laterPick.open){e.stopPropagation();laterPick.open=false;laterSum.focus()}else if(e.key===' '||e.key==='Enter')e.stopPropagation()});/* Space and Enter open it and pick in it, never the deck's keys */
 const laterDaysOf=it=>{const d=it&&typeof o.laterDays==='function'?o.laterDays(it):null;return Array.isArray(d)?d.filter(x=>x&&x.label&&typeof x.onPick==='function'):[]};
 const laterItem=(label,key,fn)=>{const b=el('button','menu-item',label);b.type='button';b.setAttribute('role','menuitem');b.dataset.key=key;b.onclick=e=>{e.stopPropagation();laterPick.open=false;laterSum.focus();fn()};return b};
 const syncLater=it=>{const days=laterDaysOf(it);laterPick.hidden=!days.length;laterBtn.hidden=!!days.length;if(!days.length){laterPick.open=false;return}
  laterMenu.replaceChildren(laterItem('Later today','later-today',()=>fly('later')),...days.map((d,i)=>laterItem(d.label,'later-day-'+i,()=>{const x=items[idx];if(x!==it)return;d.onPick(it);if(!d.keep)fly('later')})))};
 const ownRow=el('div','swipe-own');ownRow.hidden=true;
 /* the line that says what an answer does stands at the end of the card, not in the pinned bar (ORCH-4802, placeThen) */
 const thenEl=el('p','swipe-then swipe-bar-then');thenEl.hidden=true;
 const laterRow=el('div','swipe-later-row swipe-acts-row'),answersEl=el('div','swipe-answers');answersEl.append(talkBtn,noBtn,okBtn,ownRow);laterRow.append(laterBtn,laterPick,answersEl);acts.append(laterRow);
 host.replaceChildren(top,stage,acts,live);
 /* words */
 const isOpt=it=>!!(it&&it.preview&&it.preview.type==='options');
 const isRun=it=>!!(it&&it.kind==='run'&&it.run&&UI.runCard);/* Run it now: the card's own buttons, never the arrow keys */
 const ownAnswers=it=>{const a=it&&Array.isArray(it.answers)?it.answers.filter(x=>x&&x.label&&x.picked):[];return a.length?a:null};
 const isList=it=>!!(it&&it.kind==='results'&&Array.isArray(it.rows)&&it.rows.length);/* ORCH-4902: finished results in one list, closed with one click; Look (o.onLook) opens one as its own card, One by one opens them all */
 const lookAt=(it,row)=>{if(!cur||overlay||busy||typeof o.onLook!=='function')return;o.onLook(it,row||null)};
 const ownOnly=it=>!!ownAnswers(it)||!!it&&it.kind==='stuck';/* a stuck card (ORCH-1108) has no Looks good / Don't do: its own buttons, or Open alone */
 const answerOwn=a=>{if(!cur||overlay||busy)return;const c=cur;sending();c.classList.add('leaving');setTimeout(()=>{sent();commit('ok',{picked:a.picked})},120)};
/* R3 (draft r3-b, ORCH-2316): a release only you may make says "Put it live" on its button and "See the changes" on its
    link; the answer is the same ok (the merge card's own label stays its digest's) */
 const isLive=it=>!!it&&it.cardKind==='put_live'&&!isOpt(it)&&(!it.okLabel||/^(merge|looks good|publish)$/i.test(it.okLabel));
 const sendsBack=it=>!!it&&(it.kind==='check'||it.noWords===true);/* its "no" is Send back, which needs words: the comment sheet, and no second Comment button */
 const noWord=it=>it.kind==='check'?(words(it)?'Keep working with your note':it.noLabel||'Keep working'):it.noLabel||(isOpt(it)?'None of these':"Don't do");/* ORCH-2593 (owner picked draft C): Keep working / Close it */
 /* ORCH-4892 (owner picked B): an option may be any length; a button or the Picked line names it only while it fits on
    one line of a phone, else it says "this answer" (the option itself stands whole on the card, marked as picked) */
 const pickName=s=>String(s).length>24?'this answer':String(s);
 const okWord=it=>{if(isIdeas(it)){const s=ideaSort(it);return !s.any||!s.left?'Save':'Save, '+s.left+(it.ideaWords?' not answered':' left for later')}if(isLive(it))return 'Put it live';if(!isOpt(it))return it.okLabel||'Looks good';const p=picked[it.id];return p?'Use '+pickName(p):'Pick one'};
 const ansWord=a=>!a?'':isList(a.item)&&a.verdict==='ok'?'Closed '+a.item.rows.length+' tickets':a.verdict==='ok'&&a.note&&a.note.picks?UI.picksWord(a.note.picks,(a.item.ideas||[]).length):a.verdict==='ok'&&a.note&&a.note.ideas?UI.ideasWord(a.note.ideas,(a.item.ideas||[]).length):a.verdict==='ok'?(UI.pickedWord(a.item,a.note)||(isLive(a.item)?'Put it live':a.item.okLabel||'Looks good')):a.verdict==='discard'?'Discarded':a.verdict==='no'?noWord(a.item):a.verdict==='talk'?(a.item.kind==='choice'?'Answered in your words':a.item.kind==='check'?'Keep working':'Sent back for changes'):'Later';
 /* previews */
 const hasPreview=it=>{const p=it&&it.preview;if(!p||typeof p!=='object'||!p.type)return false;if(p.type==='doc')return !!(p.heading||p.headline||p.chart||p.flow||p.diff||(p.chips||[]).length||p.progress||(p.paras||[]).length||(p.steps||[]).length);return true};
 const frame=(src,title)=>{const fr=el('iframe');fr.src=src;fr.title=title;fr.setAttribute('sandbox','');fr.tabIndex=-1;fr.loading='lazy';fr.classList.add('loading');let timer;
  const arm=()=>{clearTimeout(timer);timer=setTimeout(()=>{const wait=fr.parentNode&&fr.parentNode.querySelector('.preview-wait');if(!wait)return;/* a page that never answers: say so, with one way on */
   const bad=UI.state({kind:'error',title:'The preview did not load',text:'Open the card to see it, or try again.',action:{label:'Try again',onClick:()=>{bad.replaceWith(wait);fr.src=src;arm()}}});bad.classList.add('preview-fail');wait.replaceWith(bad)},15000)};
  fr.addEventListener('load',()=>{clearTimeout(timer);fr.classList.remove('loading');fr.parentNode&&fr.parentNode.querySelector('.preview-fail')&&fr.parentNode.querySelector('.preview-fail').replaceWith(el('span','preview-wait'))});arm();return fr};
 const buildPreview=(it,big)=>{const p=it.preview||{},f=document.createDocumentFragment();
  if(p.type==='compare'){f.append(buildCompare(it,big));return f}
  if(p.type==='options'){f.append(buildOptions(it,big));return f}
  if(p.type==='img'){const i=el('img');i.src=p.src;i.alt=p.alt||it.title;i.draggable=false;f.append(i)}
  else if(p.type==='page')f.append(el('span','preview-wait','Loading the preview…'),frame(p.src,it.title));
  else if(p.type==='table'){const t=el('table','mini-table'),h=el('tr');(p.cols||[]).forEach(c=>h.append(el('th','',c)));const th=el('thead');th.append(h);const tb=el('tbody');(p.rows||[]).slice(0,big?50:7).forEach(r=>{const tr=el('tr');r.forEach(c=>tr.append(el('td','',c)));tb.append(tr)});t.append(th,tb);f.append(t)}
  else if(it.kind==='check'&&!big&&!it.blocked&&Array.isArray(p.steps)&&p.steps.length){/* R6 A (ORCH-2316): what changed first; the helper's steps one click away */
   const d=UI.docBox(Object.assign({},p,{steps:undefined}),'h4'),dt=el('details','doc-steps'),n=p.steps.length;
   dt.append(el('summary','meta','What the helper did: '+n+(n===1?' step':' steps')+', each with its evidence'));const ol=el('ol');p.steps.forEach(x=>ol.append(el('li','',x)));dt.append(ol);
   dt.addEventListener('pointerdown',e=>e.stopPropagation());d.append(dt);f.append(d)}
  else f.append(UI.docBox(p,'h4'));
  return f};
 /* Before / after. Card: Before · After · Both. Viewer: Slide (drag the handle, or the slider keys) · Side by side · Before · After. */
 const buildCompare=(it,big)=>{const p=it.preview,w=el('div','swipe-compare');const views=big?[['slide','Slide'],['both','Side by side'],['before','Before'],['after','After']]:[['before','Before'],['after','After'],['both','Both']];
  const ctl=el('div','segmented swipe-cmp-ctl');ctl.setAttribute('role','group');ctl.setAttribute('aria-label','Before and after');
  const set=v=>{w.dataset.view=v;ctl.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.v===v)))};
  const pane=side=>{const d=el('div','cmp-pane '+side);d.dataset.on=side;d.dataset.type=(p[side]||{}).type||'doc';d.append(buildPreview({title:it.title+' '+side,preview:p[side]},big),el('span','cmp-tag',side==='before'?'Before':'After'));
   if(!big&&visual(it)){const z=btn('btn icon sm cmp-zoom',[ic('expand',16)],side==='before'?'Make before bigger':'Make after bigger');z.dataset.side=side;z.addEventListener('pointerdown',e=>e.stopPropagation());z.onclick=e=>{e.stopPropagation();openViewer(side,it)};d.append(z)}return d};
  views.forEach(([v,l])=>{const b=btn('btn sm',[l]);b.dataset.v=v;b.onclick=e=>{e.stopPropagation();set(v)};ctl.append(b)});
  ctl.addEventListener('pointerdown',e=>e.stopPropagation());
  w.append(pane('before'),pane('after'),ctl);
  if(big){const line=el('div','cmp-line'),handle=el('span','cmp-handle'),r=el('input','cmp-range');line.append(handle);r.type='range';r.min='0';r.max='100';r.value='50';r.setAttribute('aria-label','Line between before and after');
   const cut=v=>{v=Math.max(0,Math.min(100,v));w.style.setProperty('--cut',v+'%');r.value=String(Math.round(v))};r.oninput=()=>cut(+r.value);cut(50);
   handle.addEventListener('pointerdown',e=>{e.stopPropagation();e.preventDefault();handle.setPointerCapture(e.pointerId);const mv=ev=>{const b=w.getBoundingClientRect();cut((ev.clientX-b.left)/b.width*100)};
    handle.addEventListener('pointermove',mv);handle.addEventListener('pointerup',()=>handle.removeEventListener('pointermove',mv),{once:true})});
   w.append(line,r);w.cut=cut}
  if(p.note)w.append(el('span','cmp-note',p.note));
  w.cycle=()=>{const i=views.findIndex(([v])=>v===w.dataset.view);set(views[(i+1)%views.length][0])};w.view=set;
  set(big?'slide':(mode==='phone'||(host.clientWidth&&host.clientWidth<560)?'after':'both'));return w};
 /* An option's letter chip only for a short id of its own (A, B, 2); a plain question's option has id = its text. */
 const optLetter=op=>{const id=String(op&&op.id||'');return id&&id.length<=2&&id!==op.title?id:''};
 /* Options with no picture at all (a plain orch ask --option question): plain rows, title and description, no frame. */
 const plainOpts=it=>{const p=it&&it.preview;return !!(p&&p.type==='options'&&!p.before&&!(p.options||[]).some(op=>op.preview))};
 /* R4 A (owner, 25 Nov): only a picture, a page or a before/after opens large and takes a spot; words are never zoomed */
 const picSide=x=>!!x&&(x.type==='img'||x.type==='page');/* ORCH-2316: old and new wording side by side is words, never zoomed */
 /* ORCH-4241 (owner picked draft 3 of ORCH-4233): columns only when every option is a picture; else rows */
 const picOpts=it=>{const p=it&&it.preview,ops=p&&p.type==='options'?p.options||[]:[];return ops.length>1&&ops.every(op=>picSide(op.preview))};
 const rowOpts=it=>isOpt(it)&&!picOpts(it);
 const visual=it=>{const p=it&&it.preview;return !!p&&(p.type==='img'||p.type==='page'||(p.type==='compare'&&(picSide(p.before)||picSide(p.after)))||picOpts(it))};
 /* ORCH-4241: one file row everywhere: its icon, its name, one word Open (never Read, Look, Steps or See the changes).
    onOpen opens it big in the page; href (an outside address, a pull request) opens a new tab */
 const fileName=pv=>String(pv&&pv.heading||'').trim()||(pv&&pv.type==='img'?'Picture':pv&&pv.type==='page'?'Page':'File');
 const fileRow=(name,sub,onOpen,href,cls)=>{const r=el('div','swipe-filerow'+(cls?' '+cls:'')),t=el('span','swipe-filerow-text');r.append(ic('file',18));t.append(el('span','swipe-filerow-name',name));if(sub)t.append(el('span','meta',sub));r.append(t);
  let b;if(href){b=el('a','btn ghost sm swipe-filerow-open','Open');b.href=href;b.target='_blank';b.rel='noopener'}else{b=btn('btn ghost sm swipe-filerow-open',['Open']);b.onclick=e=>{e.stopPropagation();onOpen&&onOpen(b)}}
  b.setAttribute('aria-label','Open '+name);b.addEventListener('pointerdown',e=>e.stopPropagation());r.append(b);return r};
 /* ORCH-1847: a plain, reversible question (orch marks it one_tap): tapping the named answer answers it, as on Home;
    Undo, Comment, None of these and Later stay. Any other card keeps tap an option, then Use it. */
 const oneTap=it=>!!(it&&it.oneTap===true&&plainOpts(it)&&!it.blocked&&!ans[it.id]&&!ownAnswers(it)&&!isRun(it));
 let shownAt=-1e9;/* after an answer: the second tap of a double tap that lands on the next card does not answer it */
 const answerPick=(it,id,tapAt)=>{if(!cur||overlay||busy||items[idx]!==it||!oneTap(it)||!id)return;if(tapAt!=null&&tapAt-shownAt<350)return;
  picked[it.id]=id;pick(it,id);const c=cur;pressed=[...c.querySelectorAll('.swipe-opt')].find(b=>b.dataset.opt===id)||null;sending();c.classList.add('leaving');setTimeout(()=>{sent();if(items[idx]===it&&!ans[it.id])commit('ok',{picked:id})},120)};
 /* Options A / B / C: tap to pick (ring + Picked). On the card a drag that starts on a tile still swipes; a tap picks. */
 /* ORCH-4241: rows (any option without a picture): a tap on the row picks it (the round button on its right); a file of
    an option is its own Open row under its words and never picks; the question's own file (preview.file) and how it is
    today sit once above the options as Open rows. The reason of the suggested one is its own line. */
 const buildRows=it=>{const p=it.preview,f=document.createDocumentFragment(),tap=oneTap(it);
  if(p.file)f.append(fileRow(fileName(p.file),'About the whole question',()=>openChooser(it,'file'),null,'swipe-qfile'));
  if(p.before)f.append(fileRow('Today','How it is now',()=>openChooser(it,'before'),null,'swipe-qfile'));
  const w=el('div','swipe-opts rows'+(plainOpts(it)?' plain':''));w.setAttribute('role','group');w.setAttribute('aria-label','Options');
  (p.options||[]).forEach(op=>{const r=el('div','opt-row'),b=btn('swipe-opt',[]),lt=optLetter(op);r.dataset.opt=op.id;b.dataset.opt=op.id;b.dataset.on='option '+op.id;b.setAttribute('aria-pressed',String(picked[it.id]===op.id));
   b.setAttribute('aria-label',(tap?'Answer ':lt?'Option '+lt+': ':'')+(op.title||op.id)+(op.suggested?' (suggested)':''));
   if(lt)b.append(el('b','opt-letter',lt));const body=el('span','opt-body'),h=el('span','opt-h');h.append(el('span','opt-title',op.title||op.id));if(op.suggested)h.append(el('span','opt-sug','Suggested'));body.append(h);
   if(op.text)body.append(el('span','opt-text',op.text));if(op.suggested&&op.why)body.append(el('span','opt-why','Suggested because '+op.why.replace(/^\s*(because\s+)/i,'').replace(/^./,c=>c.toLowerCase())));b.append(body);
   if(!tap){const rd=el('span','opt-radio');rd.setAttribute('aria-hidden','true');rd.append(ic('check',14));b.append(rd)}
   b.onclick=e=>{e.stopPropagation();const c=b.closest('.swipe-card');if(c&&c===cur&&e.detail!==0)return;/* the card's tap handler picks on pointer taps */
    if(c&&c===cur&&tap)return answerPick(it,op.id);pick(it,picked[it.id]===op.id?null:op.id)};
   r.append(b);if(op.preview)r.append(fileRow(fileName(op.preview),'',()=>openChooser(it,'opt:'+op.id),null,'opt-file'));w.append(r)});
  f.append(w);return f};
 const buildOptions=(it,big)=>{if(!picOpts(it))return buildRows(it);const p=it.preview,f=document.createDocumentFragment(),w=el('div','swipe-opts'+(big?' big':'')+(plainOpts(it)?' plain':''));w.style.setProperty('--n',String((p.options||[]).length+(p.before?1:0)));
  if(p.file&&!big)f.append(fileRow(fileName(p.file),'About the whole question',()=>openChooser(it,'file'),null,'swipe-qfile'));
  if(p.before){const t=el('div','swipe-opt today');t.dataset.on='before';const h=el('span','opt-h');h.append(el('b','opt-letter',''),el('span','opt-title','Today'));h.firstChild.append(ic('clock',14));
   const th=el('span','opt-thumb');th.append(buildPreview({title:'Today',preview:p.before},big));t.append(h,th);if(p.beforeText)t.append(el('span','opt-text',p.beforeText));w.append(t)}
  (p.options||[]).forEach(op=>{const b=btn('swipe-opt',[]),lt=optLetter(op);b.dataset.opt=op.id;b.dataset.on='option '+op.id;b.setAttribute('aria-pressed',String(picked[it.id]===op.id));b.setAttribute('aria-label',(oneTap(it)?'Answer ':lt?'Option '+lt+': ':'')+(op.title||op.id)+(op.suggested?' (suggested)':''));
   const h=el('span','opt-h');if(lt)h.append(el('b','opt-letter',lt));h.append(el('span','opt-title',op.title||op.id));if(op.suggested)h.append(el('span','opt-sug','Suggested'));
   b.append(h);if(op.preview){const th=el('span','opt-thumb');th.dataset.type=op.preview.type||'doc';th.title='Open it big';th.append(buildPreview({title:op.title,preview:op.preview},big));b.append(th)}/* no picture: no empty box */
   if(op.text)b.append(el('span','opt-text',op.text));if(op.suggested&&op.why)b.append(el('span','opt-why','Suggested because '+op.why.replace(/^\s*(because\s+)/i,'').replace(/^./,c=>c.toLowerCase())));const pk=el('span','opt-picked');pk.setAttribute('aria-hidden','true');pk.append(ic('check',14),'Picked');b.append(pk);
   b.onclick=e=>{e.stopPropagation();const c=b.closest('.swipe-card');if(c&&c===cur&&e.detail!==0)return;/* the card's tap handler picks on pointer taps */
    if(c&&c===cur&&oneTap(it))return answerPick(it,op.id);/* Enter or Space on the answer */pick(it,picked[it.id]===op.id?null:op.id)};
   w.append(b)});
  f.append(w);return f};
 const pick=(it,id)=>{if(!it)return;if(id)picked[it.id]=id;else delete picked[it.id];
  host.querySelectorAll('.swipe-opt').forEach(b=>{const c=b.closest('.swipe-card,.swipe-viewer');if(c&&c.dataset.item===it.id)b.setAttribute('aria-pressed',String(b.dataset.opt===picked[it.id]))});
  host.querySelectorAll('.swipe-pair-ok').forEach(b=>{if(b.dataset.item===it.id)drawOk(b,it)});
  syncWords();live.textContent=id?'Picked '+pickName(id):'Nothing picked'};
 const words=it=>{const d=it&&drafts[it.id];return !!it&&(pins[it.id]||[]).length>0||!!d&&(!!String(d.text||'').trim()||(d.clips||[]).length>0||(d.files||[]).length>0)};/* a marked spot is a comment too */
 /* R4 A / R6 A: a comment that waits, or a part still open, makes Send back the filled button: Looks good never sends it along */
 const sugOf=it=>it&&sendsBack(it)&&(words(it)||it.blocked)?'no':it&&it.kind==='check'&&(it.checkSuggest==='ok'||it.checkSuggest==='no'||it.checkSuggest==='wait')?it.checkSuggest:it&&it.suggest&&!isOpt(it)?it.suggest:null;
 /* ORCH-4802: the pinned bar holds the buttons only, so what they answer can be read above it. What each button does stands
    at the end of the card; what is still left or wrong (ORCH-2593's strip, warn or bad) stays under the title. */
 const placeThen=()=>{if(!cur)return;const hd=cur.querySelector('.swipe-head'),ft=cur.querySelector('.swipe-foot');hd?.querySelector('.swipe-left')?.remove();
  const left=thenEl.querySelector('.swipe-left.open');if(left&&hd)hd.append(left);if(ft)cur.insertBefore(thenEl,ft);else cur.append(thenEl)};
 const syncWords=()=>{const it=items[idx];if(!it)return;syncLater(it);[[okBtn,'ok'],[noBtn,'no']].forEach(([b,v])=>{b.classList.toggle('suggested',sugOf(it)===v);b.querySelector('.act-sug')?.remove();if(sugOf(it)===v)b.append(el('span','opt-sug act-sug','Suggested'))});/* ORCH-5893: a pull request not merged yet: waiting (Later) is what the card suggests */[laterBtn,laterSum].forEach(b=>{const w=sugOf(it)==='wait';b.classList.toggle('suggested',w);b.classList.toggle('outline',w);b.classList.toggle('ghost',!w);b.querySelector('.act-sug')?.remove();if(w)b.append(el('span','opt-sug act-sug','Suggested'))});okBtn.querySelector('.act-word').textContent=okWord(it);noBtn.querySelector('.act-word').textContent=noWord(it);{const r=noBtn.querySelector('.ring'),want=it.kind==='check'||isList(it)?'play':'x';if(r&&r.dataset.icon!==want){r.replaceChildren(ic(want,18));r.dataset.icon=want}}
  okBtn.classList.toggle('wait',okWord(it)==='Pick one'||!!it.blocked||(isIdeas(it)&&!ideaSort(it).any));okBtn.setAttribute('aria-disabled',String(!!it.blocked));talkBtn.hidden=isList(it)||sendsBack(it)&&it.kind!=='check';thenLine(thenEl,it);placeThen();/* R4 A: one Comment on every card, a result's too (ORCH-2316) */
  const own=ownAnswers(it),rn=isRun(it),only=ownOnly(it)||rn;[noBtn,okBtn].forEach(b=>{b.hidden=only});if(oneTap(it))okBtn.hidden=true;/* the answers are the buttons */if(ownOnly(it))talkBtn.hidden=true;/* a run card keeps Comment (R4 A) */ownRow.hidden=!own;/* a run card (ORCH-848) and a stuck card (ORCH-1108) answer with their own buttons */
  ownRow.replaceChildren(...(own||[]).map(a=>{const b=mk('own',null,a.label,null,()=>answerOwn(a));b.dataset.picked=a.picked;return b}));
  const st=cur&&cur.querySelector('.swipe-stamp.right');if(st)st.textContent=okWord(it)==='Pick one'?'Pick one first':okWord(it)};
 /* card */
 const pinEl=(pn,i)=>{const p=el('span','swipe-pin');p.style.left=pn.x+'%';p.style.top=pn.y+'%';p.append(el('span','',String(i+1)));p.title=pn.text;return p};
 /* ORCH-848: a Run it now card shows UI.runCard under the question; its two buttons are the answers. o.onRun(item, {confirmed}) runs the
    command (it answers the card itself), so after "I ran it" the card only leaves; the other answer goes the usual way (hold + Undo). */
 const settle=(it,verdict,note,wait)=>setTimeout(()=>{if(items[idx]!==it||ans[it.id]||!cur)return;busy=true;cur.classList.add('leaving');setTimeout(()=>{busy=false;if(items[idx]===it&&!ans[it.id])commit(verdict,note)},120)},wait);
 const runNodes=o.runNodes||new Map();/* ORCH-7015: card -> its UI.runCard; kept over a new deck, so a running terminal is not torn down */
 const runKey=it=>it.id+'@'+it.digest;
 const runBox=it=>{const b=el('div','swipe-run');b.addEventListener('pointerdown',e=>e.stopPropagation());
  const c=UI.runCard(it,{primary:true,phone:mode==='phone',phoneRun:it.phoneRun,last:it.runLast,left:it.runLeft,ran:it.runRan,terminal:it.runTerminal&&mode!=='phone',underway:it.runLogin,
   stop:o.onRunStop?()=>o.onRunStop(it):undefined,said:o.onRunSaid?x=>o.onRunSaid(it,x):undefined,next:()=>settle(it,'ok',{ran:true},0),
   show:o.onShowTerminal?id=>o.onShowTerminal(id):undefined,typeIn:o.onTypeIn&&mode!=='phone'?c=>o.onTypeIn(c):undefined,typing:it.runTerminal&&mode!=='phone'&&o.runTyping?o.runTyping(it):undefined,
   termRun:o.onTermRun&&mode!=='phone'&&it.runHere?()=>o.onTermRun(it):undefined,mount:o.onMountTerminal,ticket:it.ticket||undefined,
   run:x=>o.onRun?o.onRun(it,x):Promise.resolve({ok:false,error:'This page cannot run it.'}),
   no:()=>{settle(it,'no',null,0);return Promise.resolve({ok:true})}}),was=runNodes.get(runKey(it));
  if(was&&UI.runTake(was,c))b.append(was.runSwap||was);else{runNodes.set(runKey(it),c);b.append(c)}return b};
 /* due within a day (it.dueAt) shows amber; any other deadline stays quiet */
 const soon=it=>{const t=it&&it.dueAt!=null?+new Date(it.dueAt):NaN;return isFinite(t)&&t-Date.now()<864e5};
 /* FX-05: work that stopped wears the one Blocked pill (UI.helperPill, as on Home and Tickets), never a pause mark with a grey word */
 const stuckPill=it=>UI.helperPill('stuck',it.kindLabel||'Blocked');
 const metaLine=it=>{const m=el('div','swipe-meta');let k;if(it.kind==='stuck')k=stuckPill(it);else{k=el('span','swipe-kind');k.append(ic(it.icon||'file',14),el('span','',it.kindLabel||it.kind||''))}m.append(k);
  if(it.need)m.append(el('span','swipe-need'+(soon(it)?' soon':''),it.need));if(it.ticket)m.append(el('span','swipe-key',it.ticket));if(it.joint)m.append(el('span','swipe-key',it.joint.length+' cards'));
  /* ORCH-3205: pictures the phone did not get (the phone's password check refused them) */
  if(it.phoneMissing>0)m.append(el('span','swipe-phone-missing',it.phoneMissing===1?'1 picture didn\'t reach your phone':it.phoneMissing+' pictures didn\'t reach your phone'));return m};
 const card=(it,layer)=>{const c=el('article','swipe-card'+(layer?' '+layer:'')+(!hasPreview(it)||rowOpts(it)?' short':''));/* no picture: as tall as its words (ORCH-421) */c.setAttribute('aria-label',it.title);c.dataset.item=it.id;if(layer){c.setAttribute('aria-hidden','true');c.inert=true}/* the cards behind are only a backdrop: no Tab stop, nothing read (ORCH-1360) */
  /* title first, then ONE quiet line: type · deadline · ticket key (ORCH-477 round 2: no routine time stamp, no group, no
     "Suggested" here; the one filled answer button is the suggestion) */
  const h=el('header','swipe-head'),m=metaLine(it),df=!layer&&decisionFirst();
  const t0=String(it.title||'').replace(/[\s….]+$/,''),cut=!!(it.text&&t0&&it.text.startsWith(t0));/* the title is only a cut copy of the question: show the question once, in the title's place */
  /* ORCH-2182 (Focused review A, behind o.decisionFirst): the decision first ("You decide:" the question, else the
     title), then "If you wait:" when the helper gave it; the title stays as one quiet line when it says more */
  /* ORCH-4896 (owner, 22 Dec): a finished ticket asks the decision ("Is <ticket> done?"), what changed is the quiet line; a
     problem found and the Reviewer's own words still lead */
  const ends=df&&it.kind==='check'&&!it.text&&!it.reviewerAsk&&!/^Problem found:/.test(it.title||'')?String(it.ticketTitle||it.title||'').trim().replace(/[\s.?!:…]+$/,''):'';
  if(df){const d=el('h3','swipe-decide'),q=ends?'Is '+ends+' done?':it.text||it.title||'',[ql,qr]=leadSplit(q);d.append(el('span','swipe-lead-word','You decide: '),ql);d.title=q;h.append(m,d);if(qr)h.append(el('p','swipe-text',qr));
   if(it.text&&it.title&&!cut&&it.text!==it.title)h.append(el('p','swipe-ticket',it.title));
   if(it.ifWait){const w=el('p','swipe-wait');w.append(el('span','swipe-lead-word','If you wait: '),it.ifWait);h.append(w)}}
  else if(!cut){const t3=el('h3','',it.title);t3.title=it.title;h.append(t3,m);if(it.text&&it.text!==it.title)h.append(el('p','swipe-text',it.text))}
  else{const [tl,tr]=leadSplit(it.text);h.append(el('p','swipe-text swipe-lead',tl),m);if(tr)h.append(el('p','swipe-text',tr))}
  /* ORCH-6262: another workspace's whole message opens under its first line, as plain text (textContent: nothing is drawn or loaded) */
  if(it.raw&&it.raw.new_request)h.setAttribute('data-plain','');
  if(it.whole){const w=el('details','disclosure');w.append(el('summary','','Their whole message'),el('p','plain-message',it.whole));w.addEventListener('pointerdown',e=>e.stopPropagation());/* the card would capture the click that opens it */h.append(w)}
  /* a one-tap question answers without opening the ticket: say which ticket, as Home does (ORCH-1847); a result card
     whose title is what changed or the Reviewer's words keeps the ticket's name in this quiet line (R6 A, ORCH-3597) */
  if(ends){if(it.ticketTitle&&it.title&&it.ticketTitle!==it.title)h.append(el('p','swipe-ticket',it.title))}
  else if((oneTap(it)||it.kind==='check')&&it.ticketTitle&&it.ticketTitle!==it.title)h.append(el('p','swipe-ticket',it.ticketTitle));
  if(it.about)h.append(el('p','swipe-about','About: '+it.about));
  if(it.arrived)h.append(el('p','swipe-about swipe-arrived',it.arrived));/* ORCH-5833: not asked on this computer */
  if(it.why)h.append(el('p','swipe-why',it.why));
  if(it.proposal){const p=it.proposal;h.append(el('p','swipe-why',(p.verdict==='accept'?'The Reviewer proposes to accept':'The Reviewer proposes to send it back')+(p.why?': '+p.why:'.')))}/* Reviewer mode "propose": its verdict, your click */
  if(it.kind==='check'&&!it.why&&hasParts(it)){const n=it.parts.length,ok=it.parts.filter(p=>p.state==='ok').length;h.append(el('p','swipe-why',ok===n?(n===1?'The part you asked for has evidence.':'All '+n+' parts you asked for have evidence.'):ok+' of '+n+' parts have evidence, '+(n-ok)+(n-ok===1?' has':' have')+' none yet.'))}
  if(it.blocked&&it.kind==='check'&&hasParts(it)){const b=el('div','banner slim attn swipe-open'),g=el('div','grow');g.append(el('p','',it.blocked));b.append(g);h.append(b)}/* the parts say what is open; why Close it is off stays */
  if(it.blocked&&it.kind==='check'&&!hasParts(it)){const b=el('div','banner slim attn swipe-open'),g=el('div','grow'),op=Array.isArray(it.openParts)?it.openParts:[];/* R6 A: You asked for / You got (ORCH-2316) */
   g.append(el('strong','',op.length>1?op.length+' parts are still open':op.length?'One part is still open':'Still open'));op.forEach(x=>g.append(el('p','','You asked for: '+x.asked+'. You got: '+(x.got||'nothing yet')+'.')));g.append(el('p','',it.blocked));b.append(g);h.append(b)}/* R6 A: an open part sits on top, never only in the footer */
  /* ORCH-2182: the facts that decide it, in one box right under the decision; no facts, no box (never a guess) */
  const fx=it.joint?jointBox(it,layer):df&&Array.isArray(it.facts)&&it.facts.length?factBox(it.facts):null;
  const ix=!layer&&isIdeas(it)?ideasBox(it):null;/* ORCH-2186: the ideas to sort take the place of their plain list */
  const own=!ix&&!layer?ownBody(it):null;/* ORCH-4241: a check with its parts, a merge, a plan draw their own body */
  const pv=!ix&&!own&&hasPreview(it)?el('div','swipe-preview'+(rowOpts(it)?' plain':'')):null;/* nothing to preview: no empty box */
  if(pv){pv.dataset.type=it.preview.type;if(!visual(it))pv.classList.add('no-zoom');pv.append(buildPreview(it,false));
  if(visual(it)&&!isOpt(it)){const ex=btn('btn icon sm swipe-expand',[ic('expand',16)],'Make bigger');ex.onclick=e=>{e.stopPropagation();openViewer(null,it)};pv.append(ex)}
  if(!isOpt(it))(pins[it.id]||[]).forEach((pn,i)=>pv.append(pinEl(pn,i)));}
  const fl=filesRow(it);
  const rb=isRun(it)&&!layer?runBox(it):null;
  const ft=el('footer','swipe-foot');/* "If you approve" is in the pinned answers bar (ORCH-477); why Looks good is off stays on the card (ORCH-548) */
  if(it.blocked&&it.kind!=='check'){const t=el('span','swipe-then');t.append(el('b','',(it.okLabel||'Looks good')+' is off: '),it.blocked);ft.append(t)}
  else if(it.hint)ft.append(el('span','swipe-then',it.hint));/* what the card's own buttons do (a stuck card) */
  const row=el('div','swipe-foot-row');
  row.append(el('span','grow'));const pc=(pins[it.id]||[]).length;if(pc){const s=el('span','swipe-pins');s.append(ic('pin',14),pc+(pc===1?' spot marked':' spots marked'));row.append(s)}
  (it.links||[]).forEach(l=>{const a=el('a','btn ghost sm swipe-link');a.href=l.url;a.target='_blank';a.rel='noopener';a.append(ic('link',14),l.label);a.addEventListener('pointerdown',e=>e.stopPropagation());row.append(a)});/* the helper's links: a mockup, a reference */
  if(it.open&&!isMerge(it)){const a=el('a','btn '+(isLive(it)?'outline':'ghost')+' sm');a.href=it.open;a.target='_blank';a.rel='noopener';a.append(ic('external',14),'Open');a.addEventListener('pointerdown',e=>e.stopPropagation());row.append(a)}/* a merge has its change as a file row (ORCH-4241) */
  /* ORCH-3443 (owner, 8 Dec): o.canDiscard(item) true: a question that no longer matters (superseded, old) is closed
     here without an answer and no helper starts; it waits the page's Undo time like any answer (verdict 'discard') */
  if(!layer&&typeof o.canDiscard==='function'&&o.canDiscard(it)){const d=btn('btn ghost sm swipe-discard',['Discard'],it.joint?'Discard all '+it.joint.length+' questions: they no longer matter':'Discard this question: it no longer matters');d.title=it.joint?'No longer needed: closes all '+it.joint.length+' questions, no helper starts':'No longer needed: closes the question, no helper starts';
   d.addEventListener('pointerdown',e=>e.stopPropagation());d.onclick=e=>{e.stopPropagation();discardIt(it)};row.append(d)}
  if(!layer&&it.jointAll>1&&typeof o.onTogether==='function'){const b=btn('btn ghost sm swipe-together',['Answer all '+it.jointAll+' together']);b.addEventListener('pointerdown',e=>e.stopPropagation());b.onclick=e=>{e.stopPropagation();if(!overlay&&!busy)o.onTogether(it)};row.append(b)}
  /* ORCH-1804: o.ticketLink(item) gives the address that shows the card's ticket beside the deck (the Review page's side panel); it takes the place of the plain Open */
  /* ORCH-6882: o.liveButton(item) -> {label, onClick} or null: a button of its own on the card (a button, so More never takes it) */
  const lv=!layer&&typeof o.liveButton==='function'?o.liveButton(it):null;
  if(lv){const b=btn('btn outline sm swipe-live',[ic('target',14),lv.label],lv.label);b.addEventListener('pointerdown',e=>e.stopPropagation());b.onclick=e=>{e.stopPropagation();lv.onClick(it)};row.append(b)}
  const tl=!layer&&typeof o.ticketLink==='function'?o.ticketLink(it):'';
  if(tl){const a=el('a','btn outline sm swipe-here swipe-ticket');a.href=tl;a.append(ic('ticket',14),'Open ticket');if(it.ticket)a.setAttribute('aria-label','Open ticket '+it.ticket+' beside this card');a.addEventListener('pointerdown',e=>e.stopPropagation());row.append(a)}
  else if(it.href&&!it.open){const a=el('a','btn outline sm swipe-here');a.href=it.href;a.append(ic('ticket',14),'Open');a.addEventListener('pointerdown',e=>e.stopPropagation());row.append(a)}/* a page of this site (the ticket): same tab */
  /* ORCH-2185 (Focused review D): o.moreItems(item) adds the page's own rows to More ({label, icon, href, onClick, key}): Ask about this, Watch the helper */
  if(df&&!layer&&typeof o.moreItems==='function')(o.moreItems(it)||[]).forEach(m=>{if(!m||!m.label)return;const a=el('a','btn ghost sm swipe-more-item');a.href=m.href||'#';if(m.key)a.dataset.key=m.key;if(m.icon)a.append(ic(m.icon,14));a.append(m.label);a.addEventListener('pointerdown',e=>e.stopPropagation());if(typeof m.onClick==='function')a.addEventListener('click',e=>{if(!m.href)e.preventDefault();m.onClick(it,e)});row.append(a)});
  if(df)moreMenu(row);/* ORCH-2182: the card's links and Open sit in one More menu; the answers stay in the bar */
  ft.append(row);if(row.children.length<2&&!it.blocked&&!it.hint)ft.classList.add('empty');/* nothing in it: no empty strip under a short card */
  const sd=df&&it.said?saidLine(it):null;/* ORCH-2183: what the person said, copied by orch from its record */
  c.append(...(it.kind==='check'?[h,fx,sd,own,fl,pv,rb,ft]:[h,fx,sd,ix,own,pv,rb,fl,ft]).filter(Boolean));window.FileViewer?.linkify?.(c);return c};
 /* ORCH-4241: a check card shows one row per Done-when part: You asked for, You got, the proof as chips; a part with no
    proof says so ("nothing recorded yet"), never done. The helper's steps stay one click away. */
 const hasParts=it=>!!(it&&it.kind==='check'&&Array.isArray(it.parts)&&it.parts.length);
 const isMerge=it=>!!(it&&it.kind==='link'&&it.open&&/^merge$/i.test(it.okLabel||'')&&it.preview&&it.preview.type==='doc');
 const isPlan=it=>!!(it&&it.kind==='plan'&&it.preview&&it.preview.type==='doc'&&(it.preview.paras||[]).length+(it.preview.steps||[]).length>0);
 const ownBody=it=>isList(it)?resultsBox(it):hasParts(it)?partsBox(it):isMerge(it)?mergeBox(it):isPlan(it)?planBox(it):null;
 const resultsBox=it=>{const b=el('section','swipe-parts swipe-results');b.setAttribute('role','list');b.setAttribute('aria-label','Results ready to close');b.addEventListener('pointerdown',e=>e.stopPropagation());
  it.rows.forEach(r=>{const w=el('div','swipe-part ok'),st=el('span','swipe-part-st'),tx=el('div','swipe-part-text'),a=el('p','swipe-part-asked');w.setAttribute('role','listitem');w.dataset.row=r.id;
   st.append(UI.statusIcon('done'));st.setAttribute('aria-hidden','true');if(r.ticket)a.append(el('b','',r.ticket+' '));a.append(r.ticketTitle||r.title);tx.append(a);if(r.got)tx.append(el('p','meta swipe-part-got','You got: '+r.got));
   const k=btn('btn ghost sm',['Look'],'Look at '+(r.ticket||r.ticketTitle||r.title));k.dataset.look=r.id;k.onclick=e=>{e.stopPropagation();lookAt(it,r)};w.append(st,tx,k);b.append(w)});
  return b};
 const partsBox=it=>{const b=el('section','swipe-parts');b.setAttribute('aria-label','You asked for, you got');b.addEventListener('pointerdown',e=>e.stopPropagation());
  it.parts.forEach(p=>{const r=el('div','swipe-part '+p.state),st=el('span','swipe-part-st');st.append(UI.statusIcon(p.state==='ok'?'done':'needs'));st.setAttribute('aria-label',p.state==='ok'?'Has evidence':p.state==='fail'?'A check failed':'No evidence yet');
   const tx=el('div','swipe-part-text'),a=el('p','swipe-part-asked');a.append(el('b','','You asked for: '),p.asked);tx.append(a);
   tx.append(el('p','meta swipe-part-got','You got: '+(p.got||(p.state==='fail'?'a check failed.':'nothing recorded yet.'))));
   if((p.proof||[]).length){const ch=el('div','swipe-part-proof');const T={ok:'success',bad:'danger',warn:'warning',info:'info'};p.proof.forEach(x=>ch.append(el('span','chip '+(T[x.tone]||'info'),x.text)));tx.append(ch)}
   r.append(st,tx);b.append(r)});
  const steps=(it.preview&&Array.isArray(it.preview.steps)?it.preview.steps:[]);if(steps.length){const dt=el('details','doc-steps'),ol=el('ol');dt.append(el('summary','meta','What the helper did: '+steps.length+(steps.length===1?' step':' steps')+', each with its evidence'));steps.forEach(x=>ol.append(el('li','',x)));dt.append(ol);b.append(dt)}
  return b};
 /* ORCH-4241: a merge card says what it changes in plain words (the card's own line), the checks as one chip with their
    time, the exact version, and the change itself as one Open row (the pull request) */
 const mergeBox=it=>{const p=it.preview,b=el('section','swipe-merge'),chips=el('div','doc-chips');b.addEventListener('pointerdown',e=>e.stopPropagation());
  if(p.status&&p.status.text){const tone=p.status.tone==='failed'?'danger':p.status.tone==='working'?'warning':'success',s=el('span','chip '+tone);s.append(UI.statusIcon(p.status.tone==='failed'?'needs':p.status.tone==='working'?'working':'done'),el('span','',p.status.text));chips.append(s)}
  const ver=/exact version:\s*([0-9a-f]{7,40})/i.exec(String(p.foot||''));if(ver)chips.append(el('span','chip info','Version '+ver[1].slice(0,7)));if(chips.children.length)b.append(chips);
  b.append(UI.docBox(Object.assign({},p,{status:undefined,foot:undefined}),'h4'));
  b.append(fileRow('The change',ver?'On GitHub · version '+ver[1].slice(0,7):'On GitHub',null,it.open));return b};
 /* ORCH-4241: a plan card: its question, up to 4 points from the plan, and the whole plan as one Open row (read big) */
 const planPoints=p=>{const out=[];(p.steps||[]).forEach(x=>{if(out.length<4)out.push(String(x))});
  if(!out.length)(p.paras||[]).forEach(x=>String(x).split('\n').forEach(l=>{const m=/^\s*(?:[-*\u2022]|\d+[.)])\s+(.+)/.exec(l);if(m&&out.length<4)out.push(m[1].replace(/\*\*|__|`/g,'').trim())}));
  return out.filter(Boolean).map(x=>x.length>160?x.slice(0,157).replace(/\s+\S*$/,'')+'…':x)};
 const planBox=it=>{const p=it.preview,b=el('section','swipe-plan'),pts=planPoints(p);b.addEventListener('pointerdown',e=>e.stopPropagation());
  if(pts.length){const ul=el('ul','swipe-points');pts.forEach(x=>ul.append(el('li','',x)));b.append(ul)}
  const n=(p.paras||[]).length+(p.steps||[]).length;b.append(fileRow(fileName(p)==='File'?'The whole plan':fileName(p),n>8?'The whole plan':'',x=>openViewer(null,it,true)));return b};
 const decisionFirst=()=>!!(typeof o.decisionFirst==='function'?o.decisionFirst():o.decisionFirst);
 /* ORCH-2183 (Focused review B): "You said on 21 Nov: “…” · open", "<name> wrote ...", "Team rule, 21 Nov: ...";
    orch copied the words from a chat line, a history line or the team rules file. Out of date: one plain line under
    it; words taken away or changed are never shown (item.said.words is empty then). */
 const saidLine=it=>{const s=it.said,b=el('div','swipe-said');
  const day=s.day||'',who=s.who==='rule'?'Team rule'+(day?', '+day.replace(/^on /,''):'')+':':(s.who==='you'?(s.src==='chat'?'You said':'You wrote'):(s.name||'')+' wrote')+(day?' '+day:'')+':';
  if(s.words){const p=el('p','swipe-said-q');p.append(el('span','swipe-lead-word',who+' '),'\u201c'+s.words+'\u201d');
   const tl=typeof o.ticketLink==='function'?o.ticketLink(it):'';
   if(tl){const a=el('a','swipe-said-open','open');a.href=tl;a.addEventListener('pointerdown',e=>e.stopPropagation());p.append(' \u00b7 ',a)}b.append(p)}
  if(s.stale)b.append(el('p','swipe-said-stale',s.who==='you'?'This may be out of date: things changed after you said this.':'This may be out of date.'));
  return b.children.length?b:null};
 /* ORCH-5197: what each question of a joint card is about, and the way to answer one of them alone */
 const jointBox=(it,layer)=>{const b=el('section','swipe-fact');b.setAttribute('aria-label','What matters');b.append(el('p','swipe-fact-h','What matters'));b.addEventListener('pointerdown',e=>e.stopPropagation());
  const ul=el('ul','swipe-joint');(it.jointRows||[]).forEach((r,i)=>{const li=el('li','swipe-joint-row'),p=el('p','swipe-joint-text');if(r.name)p.append(el('b','',r.name),' ');p.append(r.text||'');li.append(p);
   if(!layer&&typeof o.onAlone==='function'){const x=btn('btn ghost sm swipe-alone',['Answer alone']);x.setAttribute('aria-label','Answer alone: '+(r.name||r.text));x.onclick=e=>{e.stopPropagation();if(!overlay&&!busy)o.onAlone(it.joint[i])};li.append(x)}
   ul.append(li)});b.append(ul);return b};
 const factBox=fs=>{const b=el('section','swipe-fact');b.setAttribute('aria-label','What matters');b.append(el('p','swipe-fact-h','What matters'));
  const ul=el('ul','swipe-facts');fs.slice(0,4).forEach(f=>{if(typeof f==='string'&&f.trim())ul.append(el('li','',f))});b.append(ul);return b};
 /* ORCH-2186 (Focused review E): ideas, one row each with Keep / Later / No (a segmented control; a second tap on the
    same word takes it back). Saving part of them is fine: what is not sorted stays for later. */
 const sorts={};/* item id -> {n (from 1): 'keep'|'later'|'no'} */Object.entries(o.sorts||{}).forEach(([id,m])=>{sorts[id]=Object.assign({},m)});
 /* ORCH-4983: item.ideaWords (one list of 2 or 3 answers per line) puts each line's own answers in place of Keep / Later /
    No; the ok answer is then note.picks = {'1': 'Move it up'}: the very words pressed, never a place in a row. */
 const isIdeas=it=>!!(it&&(decisionFirst()||it.ideaWords)&&Array.isArray(it.ideas)&&it.ideas.length>(it.ideaWords?0:1)&&!it.blocked);
 const ideaPicks=it=>{const m=sorts[it.id]||{},o={};it.ideas.forEach((_,i)=>{if(m[i+1])o[i+1]=m[i+1]});return o};
 const IDEA_WORDS=[['keep','Keep'],['later','Later'],['no','No']];
 const ideaSort=it=>{if(it.ideaWords){const n=Object.keys(ideaPicks(it)).length;return {any:n>0,left:it.ideas.length-n}}const m=sorts[it.id]||{},o={keep:[],no:[],later:[]};(it.ideas||[]).forEach((_,i)=>{const w=m[i+1];if(w)o[w].push(i+1)});o.any=o.keep.length+o.no.length+o.later.length>0;o.left=(it.ideas||[]).length-o.keep.length-o.no.length;return o};
 const ideaNote=it=>{if(it.ideaWords)return {picks:ideaPicks(it)};const s=ideaSort(it);return {ideas:{keep:s.keep,no:s.no,later:s.later}}};
 const ideasBox=it=>{const b=el('section','swipe-ideas');b.setAttribute('aria-label','Ideas');b.addEventListener('pointerdown',e=>e.stopPropagation());const m=sorts[it.id]=sorts[it.id]||{};
  it.ideas.forEach((idea,i)=>{const n=i+1,row=el('div','swipe-idea'),seg=el('div','segmented swipe-idea-sort');seg.setAttribute('role','group');seg.setAttribute('aria-label',idea);
   const sync=()=>seg.querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',String(m[n]===x.dataset.v)));
   (it.ideaWords?it.ideaWords[i].map(w=>[w,w]):IDEA_WORDS).forEach(([v,w])=>{const x=btn('btn sm',[w]);x.dataset.v=v;x.setAttribute('aria-label',w+': '+idea);x.onclick=e=>{e.stopPropagation();if(m[n]===v)delete m[n];else m[n]=v;sync();syncWords()};seg.append(x)});sync();
   row.append(el('p','swipe-idea-t',idea),seg);b.append(row)});
  b.append(el('p','meta swipe-idea-left',it.ideaWords?'Lines you do not answer stay as they are.':'Ideas you do not sort stay here for later.'));return b};
 const moreMenu=row=>{const items=[...row.children].filter(x=>x.matches('a'));if(!items.length)return;
  const d=el('details','menu menu-layer swipe-more'),s=el('summary','btn ghost sm','More'),mn=el('div','menu-pop');s.setAttribute('aria-haspopup','menu');mn.setAttribute('role','menu');
  items.forEach(a=>{a.className='menu-item';a.setAttribute('role','menuitem');a.addEventListener('click',()=>{d.open=false});mn.append(a)});
  d.addEventListener('pointerdown',e=>e.stopPropagation());d.addEventListener('keydown',e=>{if(e.key==='Escape'&&d.open){e.stopPropagation();d.open=false;s.focus()}});
  d.append(s,mn);row.append(d)};/* R6 A: a result shows its pictures first */
 /* The result's own files (a picture, a page, a PDF): tiles that open the file large inside the page, ← → to the card's
    other files, with "Open in new tab" in the viewer (UI.reviewViewer, ORCH-477). A PDF tile shows its first page through
    the browser's own PDF view, small and without its toolbar (FileViewer.thumb); without a PDF view the icon stays. */
 const openFile=(fs,i,it,opener)=>{const f=fs[i];if(!f)return;
  if(UI.reviewViewer)return UI.reviewViewer(fs.map(x=>({label:x.label,src:x.src,open:x.src,preview:{type:x.type==='img'||x.type==='page'||x.type==='pdf'?x.type:'file'}})),i,{title:it.title,opener});
  if(typeof window.open==='function')window.open(f.src,'_blank','noopener')};
 /* a tile with no picture is never an empty box (ORCH-1686): the icon and the file's type (PDF) under the
    small picture, which covers them once the browser draws it */
 const fileFace=(th,f)=>{const m=/\.([a-z0-9]{1,8})$/i.exec(f.label||'')||/\.([a-z0-9]{1,8})(?:[?#&]|$)/i.exec(f.src||'');th.append(el('span','swipe-file-ext',m?m[1].toUpperCase():'File'))};
 const filesRow=it=>{const fs=(Array.isArray(it.files)?it.files:[]).filter(f=>f&&f.src&&f.label);if(!fs.length)return null;
  const r=el('div','swipe-files');r.setAttribute('role','list');r.setAttribute('aria-label','Files');
  const one=f=>{const a=btn('swipe-file'+(f.type==='pdf'?' pdf':''),[]);a.dataset.src=f.src;a.setAttribute('role','listitem');a.setAttribute('aria-label','Open '+f.label+' large');a.addEventListener('pointerdown',e=>e.stopPropagation());a.onclick=e=>{e.stopPropagation();openFile(fs,fs.indexOf(f),it,a)};
   const th=el('span','swipe-file-thumb');if(f.type==='img'){const i=el('img');i.src=f.src;i.alt='';i.draggable=false;i.loading='lazy';th.append(i)}else if(f.type==='page')th.append(frame(f.src,f.label));
   else{th.append(ic('file',24));const FV=window.FileViewer,nm=/\.pdf$/i.test(f.label)?f.label:f.label+'.pdf',pt=f.type==='pdf'&&FV&&FV.thumb?FV.thumb({src:f.src,name:nm,tid:'',kind:'review'}):null;fileFace(th,f);if(pt)th.append(pt)}
   a.append(th,el('span','swipe-file-name',f.label));return a};
  /* more than 6 files: 5 tiles and one "+N more" tile that shows the rest in place, never a silent cut (ORCH-421) */
  const tile=fs.length>6?fs.slice(0,5):fs;tile.forEach(f=>r.append(one(f)));
  if(fs.length>6){const m=btn('swipe-file swipe-file-more',[el('span','swipe-file-thumb','+'+(fs.length-5)),el('span','swipe-file-name',(fs.length-5)+' more files')]);m.setAttribute('role','listitem');
   m.addEventListener('pointerdown',e=>e.stopPropagation());m.onclick=e=>{e.stopPropagation();m.remove();fs.slice(5).forEach(f=>r.append(one(f)));r.classList.add('all')};r.append(m)}
  return r};
 /* order: waiting cards first (Later ones at the end), then answered */
 const waiting=()=>{const w=items.map((_,i)=>i).filter(i=>!ans[items[i].id]);return w.filter(i=>!later.has(items[i].id)).concat(w.filter(i=>later.has(items[i].id)))};
 const nextIdx=from=>{const w=waiting();const pos=w.indexOf(from);return w.length?(pos>=0?w[pos]:w.find(i=>i>from&&!later.has(items[i].id))??w[0]):items.length};
 let ready=false;const change=()=>{if(ready&&o.onChange)o.onChange()};/* the first onChange comes after the constructor returns, so a handler may use the deck */
 const render=()=>{stage.replaceChildren();cur=null;const n=items.length,all=weigh(items),k=weigh(items.filter(i=>ans[i.id]));
  count.textContent=k+' answered · '+(all-k)+' waiting';fill.style.width=(k/all*100)+'%';syncTop();
  ticked=ticked.filter(r=>parseRef(r));if(!pairRefs())showing=false;const pr=pairNow();host.classList.toggle('pairing',!!pr);syncJump(pr);
  if(idx>=n&&!pr){acts.hidden=true;stage.append(typeof o.endView==='function'?o.endView():summary());change();return}
  /* two side by side: each side has its own answers, the shared bar steps aside (ORCH-477) */
  if(pr){acts.hidden=true;stage.append(pairView(pr));change();return}acts.hidden=false;
  cur=card(items[idx]);const a=ans[items[idx].id];
  if(a){const t=el('div','swipe-was');t.append(ic('check',14),'You answered: '+ansWord(a)+'. A new answer is added, the old one stays on the ticket.');const sf=cur.querySelector('.swipe-foot');sf.classList.remove('empty');sf.prepend(t)}
  stage.append(cur);syncWords();numKeys();wire(cur);/* W-039 (owner 28 Nov): a card a person opens (the next one, a row of the list) comes in with the kit's motion, in every mode; the deck's first card stays still */if(shownId!=null&&shownId!==items[idx].id&&window.orch&&window.orch.enter)window.orch.enter(cur);const fresh=shownId!==items[idx].id;shownId=items[idx].id;change();if(fresh)answersInView(cur)};
 /* ORCH-3733 (UX audit 10 Dec, finding 2): on a phone the answer bar is pinned (sticky) at the bottom. A card that opens
    with its last answer under the bar moves up just so far that the answer shows, never past the card's own top, so
    its question stays in sight. Only when the card is new on screen; never while the person scrolls. */
 const answersInView=c=>typeof requestAnimationFrame==='function'&&requestAnimationFrame(()=>{if(!c||!c.isConnected||acts.hidden||typeof getComputedStyle!=='function'||getComputedStyle(acts).position!=='sticky')return;
  const opts=c.querySelectorAll('.swipe-opt'),last=opts[opts.length-1];if(!last)return;
  const need=Math.ceil(last.getBoundingClientRect().bottom+8-acts.getBoundingClientRect().top);if(need<=0)return;
  const tb=document.querySelector('.topbar'),top=tb&&/fixed|sticky/.test(getComputedStyle(tb).position)?tb.getBoundingClientRect().bottom:0;
  const room=Math.floor(c.getBoundingClientRect().top-top-8);if(room>0)window.scrollBy(0,Math.min(need,room))});
 /* ORCH-2184: with decisionFirst the answers in the bar are 1 2 3 (left to right) and their digits show on them */
 let shownId=null;const keyed=()=>acts.hidden?[]:[talkBtn,noBtn,okBtn,...(ownRow.hidden?[]:ownRow.children)].filter(b=>!b.hidden&&!b.disabled);
 const numKeys=()=>{if(!decisionFirst())return;keyed().forEach((b,i)=>{let k=b.querySelector('.act-label kbd');if(!k){k=el('kbd');b.querySelector('.act-label').append(k)}k.textContent=String(i+1)})};
 const thenLine=(t,it)=>{t.replaceChildren();if(t===thenEl&&oneTap(it)){t.hidden=false;t.append(it.then?el('b','','Tap an answer: '):'',it.then||'One tap answers. You can undo it.');return}if(it&&it.joint){t.hidden=false;t.append('One answer for all '+it.joint.length+', or answer one alone above.');return}t.hidden=!(it&&it.then&&!it.blocked);if(t.hidden)return;
  if(it.kind==='check'||isList(it)){/* ORCH-2593 (draft C): what is left first, then what each of the two buttons does */
   if(it.left&&it.left.title){const s=el('div','swipe-left'+(it.left.tone==='bad'?' open bad':it.left.tone==='warn'?' open':''));s.append(ic(it.left.icon||(it.left.tone==='bad'?'image':it.left.tone==='warn'?'target':'check'),16));const x=el('span','swipe-left-text');x.append(el('strong','',it.left.title));if(it.left.text)x.append(el('span','',it.left.text));s.append(x);t.append(s)}
   const l1=el('span','swipe-left-then'),l2=el('span','swipe-left-then');l1.append(el('b','',okWord(it)+': '),it.then);l2.append(el('b','',(isList(it)?'Look':it.noLabel||'Keep working')+': '),it.noThen||'A helper starts on it in this ticket.');t.append(l1,l2);return}
  t.append(el('b','',isRun(it)?'After it runs: ':isOpt(it)?'If you pick one: ':'If it looks good: '),it.then)};
 /* ---- compare (ORCH-477): a side is a card ("<id>") or one option of a choice ("<id>\n<option id>") */
 const SEP='\n',optsWithPreview=it=>isOpt(it)?(it.preview.options||[]).filter(op=>op&&op.preview):[];
 const optionRefs=it=>{const ops=optsWithPreview(it);return ops.length>1?ops.map(op=>({ref:it.id+SEP+op.id,label:(optLetter(op)?optLetter(op)+': ':'')+(op.title||op.id)})):[]};
 const parseRef=r=>{const s=String(r||''),k=s.indexOf(SEP),id=k<0?s:s.slice(0,k),it=items.find(x=>x.id===id);if(!it||ans[it.id])return null;if(k<0)return {ref:s,it,op:null};
  const op=optsWithPreview(it).find(x=>String(x.id)===s.slice(k+1));return op?{ref:s,it,op}:null};
 const refName=r=>r.op?(optLetter(r.op)?optLetter(r.op)+': ':'')+(r.op.title||r.op.id):r.it.title;
 /* round 2 (owner sent back, 18 Nov): ticks only in Compare mode (picking); two ticked wait for the Compare button
    (showing); Close, Esc or Cancel ends it. A third tick is refused calmly: its box stays disabled. */
 const pairRefs=()=>{const p=ticked.map(parseRef).filter(Boolean);return p.length===2?p:null};
 const pairNow=()=>showing?pairRefs():null;
 const syncOverview=headOnly=>{if(overlay&&overlay.draw)overlay.draw(headOnly)};
 const tick=ref=>{if(!canCompare)return;if(overlay&&!overlay.classList.contains('swipe-overview'))return;const on=ticked.includes(ref);if(!on&&(ticked.length>=2||!parseRef(ref)))return;ticked=on?ticked.filter(x=>x!==ref):ticked.concat(ref);picking=true;pairSide=0;
  if(showing&&!pairRefs()){showing=false;render()}else change();syncBoxes();syncOverview(true)};
 const compare=refs=>{if(!canCompare)return;ticked=(refs||[]).filter(r=>parseRef(r)).slice(0,2);showing=ticked.length===2;picking=ticked.length>0;pairSide=0;closeOverlay(true);render();syncBoxes()};
 const showPair=()=>{if(!pairRefs())return;showing=true;pairSide=0;closeOverlay(true);render()};
 const setPicking=on=>{if(!canCompare)return;picking=!!on;if(!picking){ticked=[];if(showing){showing=false;render();syncOverview();return}}change();syncOverview()};
 const syncBox=cb=>{const on=ticked.includes(cb.dataset.ref);cb.checked=on;cb.disabled=!on&&ticked.length>=2};
 const syncBoxes=()=>{if(overlay)overlay.querySelectorAll('.review-tick-box').forEach(syncBox)};
 /* the checkbox both "All cards" lists use (the page's list beside the deck and the deck's own overview) */
 const tickBox=(ref,label)=>{const l=el('label','review-tick'),cb=el('input','review-tick-box');cb.type='checkbox';cb.dataset.ref=ref;cb.setAttribute('aria-label','Compare '+label);syncBox(cb);cb.addEventListener('change',()=>tick(ref));l.append(cb);return l};
 /* the filled button is the suggested answer only, and only one on screen: two suggested sides keep both outlined */
 const sugSide=r=>r.op?!!r.op.suggested:sugOf(r.it)==='ok';
 const drawOk=(b,it)=>{const w=okWord(it),wait=w==='Pick one';b.className='btn '+(b.dataset.fill==='1'&&!wait?'primary':'outline')+' swipe-pair-ok';b.replaceChildren(...(wait?[]:[ic('check',16)]),el('span','',w))};
 const sideBar=(it,fill,op)=>{const bar=el('div','swipe-pair-bar'),t=el('p','swipe-then');thenLine(t,it);if(!t.hidden)bar.append(t);
  const row=el('div','swipe-pair-acts'),own=ownAnswers(it);
  if(op){const u=btn('btn '+(fill?'primary':'outline'),[ic('check',16),el('span','','Use '+pickName(optLetter(op)||op.title||op.id))]);u.onclick=()=>answerIn(it,'ok',op.id);row.append(u)}
  else{const lt=btn('btn ghost swipe-pair-later',['Later']),ans=el('div','swipe-pair-answers');lt.onclick=()=>answerIn(it,'later');row.append(lt,ans);
   if(own)own.forEach(a=>{const b=btn('btn outline',[a.label]);b.onclick=()=>answerIn(it,'ok',a.picked);ans.append(b)});
   else{if(!sendsBack(it)||it.kind==='check'){const c=btn('btn ghost',[ic('comment',16),el('span','','Comment')]);c.onclick=()=>answerIn(it,'talk');ans.append(c)}
    const no=btn('btn outline',[ic('x',16),el('span','',noWord(it))]);no.onclick=()=>answerIn(it,'no');
    const ok=btn('btn outline swipe-pair-ok',[]);ok.dataset.item=it.id;ok.dataset.fill=fill?'1':'';ok.onclick=()=>answerIn(it,'ok');drawOk(ok,it);ans.append(no,ok)}}
  bar.append(row);return bar};
 /* one option of a choice as its own card, so two options stand side by side at full size */
 const optionCard=(it,op,fill)=>{const c=el('article','swipe-card in-pair swipe-optcard');c.dataset.item=it.id;c.setAttribute('aria-label',refName({it,op}));
  const h=el('header','swipe-head'),m=metaLine({icon:it.icon||'cards',kindLabel:it.kindLabel,kind:it.kind,ticket:it.ticket});
  h.append(el('h3','',refName({it,op})),m,el('p','swipe-why','One of '+(it.preview.options||[]).length+' options of “'+it.title+'”'));c.append(h);
  const pv=el('div','swipe-preview');pv.dataset.type=op.preview.type||'doc';pv.append(buildPreview({title:op.title||op.id,preview:op.preview},false));c.append(pv);
  if(op.text){const d=el('div','doc swipe-optcard-text');d.append(el('p','',op.text));c.append(d)}
  c.append(sideBar(it,fill,op));return c};
 const pairView=pr=>{const box=el('section','swipe-pair');box.setAttribute('aria-label','Compare');
  const head=el('div','swipe-pair-head');head.append(el('h2','','Compare'));
  if(pr[0].it===pr[1].it)head.append(el('p','meta swipe-pair-of',(pr[0].it.preview.options||[]).length+' options of “'+pr[0].it.title+'”'));
  /* a phone shows one side at a time; the switch names both in full */
  const sw=el('div','segmented phone-only swipe-pair-switch'),panes=el('div','swipe-pair-panes');sw.setAttribute('role','group');sw.setAttribute('aria-label','Which one to show');panes.dataset.side=String(pairSide);
  pr.forEach((r,i)=>{const b=btn('btn sm',[el('span','',refName(r))]);b.setAttribute('aria-pressed',String(i===pairSide));b.onclick=()=>{pairSide=i;panes.dataset.side=String(i);sw.querySelectorAll('button').forEach((x,k)=>x.setAttribute('aria-pressed',String(k===i)))};sw.append(b)});
  const close=btn('btn outline sm swipe-pair-close',[ic('x',16),el('span','','Close')]);close.onclick=()=>{const back=pr[pairSide]||pr[0];compare([]);const at=items.indexOf(back.it);if(at>=0)jump(at)};
  head.append(sw,el('span','grow'),close);
  const sug=pr.map(sugSide),fillAt=sug.filter(Boolean).length===1?sug.indexOf(true):-1;
  pr.forEach((r,i)=>{const pane=el('div','swipe-pair-pane');
   if(r.op)pane.append(optionCard(r.it,r.op,i===fillAt));
   else{const c=card(r.it,'in-pair');c.append(sideBar(r.it,i===fillAt,null));pane.append(c)}
   panes.append(pane)});
  box.append(head,panes);return box};
 const step=d=>{const w=waiting(),at=w.indexOf(idx),to=w[at+d];if(to!=null)jump(to)};
 const syncJump=pr=>{const w=waiting(),at=w.indexOf(idx);jPos.textContent=pr?'2 side by side':w.length?(weigh(w.slice(0,Math.max(at,0)).map(i=>items[i]))+1)+' of '+weigh(w.map(i=>items[i])):'';jPrev.hidden=jNext.hidden=!!pr||w.length<2;jPrev.disabled=at<=0;jNext.disabled=at<0||at>=w.length-1};
 const TALLY=[['answered','comment','answered','answered'],['good','check','looks good','look good'],['closed','check','closed','closed'],['back','undo','sent back for changes','sent back for changes'],['keep','play','keep working','keep working'],['not','x','not done','not done'],['gone','minus','discarded','discarded']];
 const tallyOf=a=>{const v=a&&a.verdict,it=a&&a.item||{};if(!v||v==='later')return '';if(v==='discard')return 'gone';
  if(it.kind==='choice'||((isOpt(it)||ownAnswers(it))&&v!=='talk'))return 'answered';/* a question: any answer to it is an answer */
  if(it.kind==='check'&&v!=='ok')return 'keep';if(v==='ok'&&(it.kind==='check'||isList(it)))return 'closed';/* ORCH-5634: Close it closes the ticket: the card's own word, never "looks good" */return v==='ok'?'good':v==='talk'?'back':'not'};
 const summary=()=>{const d=el('div','swipe-done');d.append(UI.statusIcon('done'),el('h3','',"You've answered everything in this review."));
  /* ORCH-3775: counted by what each answer was, no yes-word of L2; a question you answered is answered; no zero lines */
  const t=el('div','tally'),n={};Object.values(ans).forEach(a=>{const k=tallyOf(a);if(k)n[k]=(n[k]||0)+weigh([a.item])});
  TALLY.forEach(([k,i,one,many])=>{if(!n[k])return;const s=el('span');s.append(ic(i,16),n[k]+' '+(n[k]===1?one:many));t.append(s)});
  if(t.children.length)d.append(t);d.append(el('p','',"Each ticket shows what happens next. Answers are on the ticket, under its questions."));return d};
 /* drag */
 const dirOf=(dx,dy)=>Math.abs(dy)>Math.abs(dx)*1.1?(dy>0?'down':'up'):dx>0?'right':'left';
 const show=(c,dx,dy)=>{const w=stage.clientWidth||1,hgt=stage.clientHeight||1;c.style.transform=`translate(${dx}px,${dy}px) rotate(${dx/w*12}deg)`;
  const dir=dirOf(dx,dy),amt=(dir==='down'||dir==='up')?Math.abs(dy)/(hgt*.22):Math.abs(dx)/(w*.3);
  c.querySelectorAll('.swipe-stamp,.swipe-edge').forEach(s=>{s.style.opacity=s.classList.contains(dir)?Math.min(1,Math.max(0,amt)):0})};
 const reset=c=>{if(!c)return;c.style.transform='';c.querySelectorAll('.swipe-stamp,.swipe-edge').forEach(s=>s.style.opacity=0)};
 const wire=c=>{let sx=0,sy=0,t0=0,id=null,dx=0,dy=0,start=null;const pts=new Set();
  c.addEventListener('pointerdown',e=>{pts.add(e.pointerId);if(pts.size>1){id=null;c.classList.remove('dragging');reset(c);return}/* a second finger cancels */
   if(overlay||busy||e.button>0)return;if(e.target.closest&&e.target.closest('a[href]'))return;/* ORCH-3486: a link in the card's words (FileViewer.linkify) keeps its click: capture would send it to the card */
   const hb=host.getBoundingClientRect();if(mode==='phone'&&e.clientX-hb.left<16)return;/* leave the left edge to the system back gesture */
   id=e.pointerId;sx=e.clientX;sy=e.clientY;t0=performance.now();dx=dy=0;start=e.target;c.setPointerCapture(id)});
  c.addEventListener('pointermove',e=>{if(e.pointerId!==id)return;dx=e.clientX-sx;dy=e.clientY-sy});/* the card does not move: answers are buttons and keys (owner 16 Nov) */
  const end=e=>{pts.delete(e.pointerId);if(e.pointerId!==id)return;id=null;c.classList.remove('dragging');const dt=performance.now()-t0,dist=Math.hypot(dx,dy);
   if(dist<8){reset(c);/* a slow press on an answer counts too */const opt=start&&start.closest&&start.closest('.swipe-opt');if(opt&&picOpts(items[idx])&&start.closest('.opt-thumb')){openChooser(items[idx],'opt:'+opt.dataset.opt);return}if(opt){if(oneTap(items[idx]))return answerPick(items[idx],opt.dataset.opt,t0);pick(items[idx],picked[items[idx].id]===opt.dataset.opt?null:opt.dataset.opt);return}
    if(dt<400&&start&&start.closest&&start.closest('.swipe-preview:not(.plain)')&&visual(items[idx])&&!start.closest('.swipe-filerow')){const pn=start.closest('.cmp-pane');openViewer(pn?pn.dataset.on:null)}return}/* words never open large (R4 A) */
   reset(c)};
  c.addEventListener('pointerup',end);c.addEventListener('pointercancel',e=>{pts.delete(e.pointerId);if(e.pointerId===id){id=null;c.classList.remove('dragging');reset(c)}})};
 /* a card's name in that line: its whole title when short; a long one goes by its ticket (PIL-8), never cut mid-word */
 const shortName=it=>{const t=String(it.title||'').trim();if(t.length<=48)return t;if(it.ticket)return it.ticket;const c=t.slice(0,48),sp=c.lastIndexOf(' ');return (sp>20?c.slice(0,sp):c).replace(/[\s,;:.-]+$/,'')+'…'};
 const nudge=(c,msg)=>{reset(c);c.classList.remove('nudge');void c.offsetWidth;c.classList.add('nudge');live.textContent=msg;if(!o.quiet)say(msg)};
 const fly=(verdict,dx,dy)=>{if(!cur||overlay||busy)return;const c=cur,it=items[idx],w=stage.clientWidth,h=stage.clientHeight;
  if(verdict==='talk'&&isRun(it))return startComment(it);/* R4 A: a run card answers with its own buttons, Comment stays */
  if((ownOnly(it)||isRun(it))&&verdict!=='later')return;/* its own buttons answer it */
  if(isList(it)&&verdict==='no')return lookAt(it,null);if(isList(it)&&verdict==='talk')return;/* one result is commented on its own card */
  if(verdict==='talk')return startComment(it);
  if(verdict==='no'&&sendsBack(it))return openComment();/* a Check sent back always says what should change */
  if(verdict==='ok'&&isOpt(it)&&!picked[it.id])return nudge(c,oneTap(it)?'Tap the answer you want.':'Tap the option you want first.');
  if(verdict==='ok'&&it.blocked)return nudge(c,it.blocked);/* ORCH-548: Looks good is off; the card says why and what to press */
  if(verdict==='ok'&&isIdeas(it)&&!ideaSort(it).any)return nudge(c,it.ideaWords?'Answer at least one line, then save.':'Sort at least one idea, then save.');/* ORCH-2186 */
  sending();c.classList.add('leaving');/* a short fade, no swipe */
  setTimeout(()=>{sent();verdict==='later'?defer(it):commit(verdict,isOpt(it)&&verdict==='ok'?{picked:picked[it.id]}:isIdeas(it)&&verdict==='ok'?ideaNote(it):null)},120)};
 /* an answer on one side of Compare: the same words and the same rules as the shared bar (ORCH-477) */
 const answerIn=(it,verdict,pick)=>{if(!it||overlay||busy)return;
  if(verdict==='later')return defer(it);
  if(verdict==='talk'||(verdict==='no'&&sendsBack(it)))return openComment(it);
  if(verdict==='ok'&&!pick&&isOpt(it)){if(!picked[it.id]){live.textContent='Tap the option you want first.';if(!o.quiet)say('Tap the option you want first.');return}pick=picked[it.id]}
  commit(verdict,pick?{picked:pick}:null,it)};
 const defer=it=>{const at=items.indexOf(it);later.add(it.id);const held=holdsFocus();{const move={item:it,verdict:'later',idx:at,laterOnly:true};done.push(move);setTimeout(()=>{move.over=true;syncTop()},UNDO_MS)}if(!pairNow()){const w=waiting();idx=w.find(i=>!later.has(items[i].id))??w[0]??items.length}
  live.textContent='Later: '+it.title;render();if(held)focusHost();if(!o.quiet)say('Moved to the end: '+shortName(it))};
 const commit=(verdict,note,item)=>{const it=item||items[idx],at=items.indexOf(it),held=holdsFocus();done.push({item:it,verdict,note,idx:at,prev:ans[it.id],prevPick:ans[it.id]&&ans[it.id].note?ans[it.id].note.picked:undefined});ans[it.id]={verdict,note,item:it};later.delete(it.id);
  /* answered on one side of Compare: the other side stays ticked and shows as the card */
  ticked=ticked.filter(r=>parseRef(r));const rest=ticked.length?parseRef(ticked[0]):null;
  if(rest)idx=items.indexOf(rest.it);else{const from=at;idx=nextIdx(from)===from?items.length:nextIdx(from);if(idx===from)idx=items.length}
  const word=(it.oneTap===true&&verdict==='ok'&&note&&note.picked&&!note.changes?'Answered ':'')+ansWord(ans[it.id]);const did=isList(it)?word:word+': '+it.title;live.textContent=did;o.onDecide&&o.onDecide(it,verdict,note);render();if(held)focusHost();shownAt=performance.now();
  if(!o.quiet)say(isList(it)?word:word+': '+shortName(it))};
 const discardIt=it=>{if(!cur||overlay||busy||items[idx]!==it)return;const c=cur;busy=true;c.classList.add('leaving');setTimeout(()=>{busy=false;commit('discard',null,it)},120)};
 const undo=()=>{if(!undoable())return;const last=done.pop();if(last.laterOnly)later.delete(last.item.id);else if(last.prev){ans[last.item.id]=last.prev;if(last.prevPick)picked[last.item.id]=last.prevPick}else delete ans[last.item.id];
  if(last.note&&last.note.draft)drafts[last.item.id]=last.note.draft;
  idx=last.idx;closeOverlay();render();live.textContent='Back: '+last.item.title;if(!o.quiet)say('Back: '+shortName(last.item));o.onUndo&&o.onUndo(last.item);focusHost()};
 const jump=i=>{if(i<0||i>=items.length)return;closeOverlay(true);idx=i;showing=false;render();focusHost()};
 /* overlays: inside the deck (a phone frame keeps them); the rest of the deck is inert; Tab stays inside; Esc closes */
 const openOverlay=(node,focusEl)=>{overlay=node;[top,stage,acts,laterRow].forEach(n=>n.inert=true);host.append(node);(focusEl||node.querySelector('button,[href],input,textarea'))?.focus()};
 /* closing gives focus back to what opened it (the list's opener on a phone), else to the deck */
 const closeOverlay=quiet=>{if(!overlay)return;overlay.remove();overlay=null;[top,stage,acts,laterRow].forEach(n=>n.inert=false);const back=overlayBack;overlayBack=null;if(!quiet&&back&&back.isConnected!==false&&typeof back.focus==='function')back.focus();else focusHost()};
 /* ORCH-5119 (WCAG 2.4.11): before Tab moves on, the card's controls learn how much of the window's foot the pinned answer
    bar takes (beyond what the page keeps clear itself), so the browser scrolls the next one clear of it (widgets.css) */
 const barRoom=()=>{if(acts.hidden||typeof getComputedStyle!=='function')return 0;const a=getComputedStyle(acts);if(a.position!=='sticky')return 0;
  return Math.max(0,Math.ceil(acts.offsetHeight+(parseFloat(a.bottom)||0)-(parseFloat(getComputedStyle(document.documentElement).scrollPaddingBottom)||0)))};
 host.addEventListener('keydown',e=>{if(e.key==='Tab'&&!overlay)host.style.setProperty('--swipe-bar-room',barRoom()+'px')});
 host.addEventListener('keydown',e=>{if(e.key!=='Tab'||!overlay)return;const f=[...overlay.querySelectorAll('button:not([disabled]),[href],input,textarea,[tabindex="0"]')].filter(x=>x.offsetParent!==null);if(!f.length)return;
  const a=f[0],z=f[f.length-1];if(e.shiftKey&&document.activeElement===a){e.preventDefault();z.focus()}else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus()}});
 /* ---- the "All cards" list (ORCH-477 round 2): a row goes to its card (title up to two lines, the deadline under it);
    "Compare" turns on picking: ticks beside the cards and beside the options of a choice with pictures, at most two;
    then "Compare" (filled once two are ticked) opens them side by side and "Cancel" ends picking. A group header is the
    ticket's name, with the count only when more than one waits; a lone card named like its ticket has no header. The
    page's list beside the deck (deck.drawList) and the phone's full list (the overview) draw the same rows. */
 const groupOf=it=>it.laneName||it.group||it.ticketTitle||it.ticket||'';/* a lane (Review: what holds up work first, then by what you do) groups before a set or a ticket */
 const sameName=(a,b)=>String(a||'').trim().toLowerCase()===String(b||'').trim().toLowerCase();
 const listHead=()=>{const hd=el('div','review-list-head'),acts=el('div','review-list-acts');hd.append(el('h2','review-list-title',o.listTitle||'All cards'),acts);if(!canCompare)return hd;
  if(!picking){const c=btn('btn outline sm review-list-compare',[ic('compare',16),el('span','','Compare')]);c.setAttribute('aria-pressed','false');c.onclick=()=>setPicking(true);acts.append(c);return hd}
  const two=!!pairRefs(),go=btn('btn sm review-list-compare '+(two?'primary':'outline'),[el('span','','Compare')]),no=btn('btn ghost sm review-list-cancel',[el('span','','Cancel')]);
  go.disabled=!two;go.onclick=()=>showPair();no.onclick=()=>setPicking(false);acts.append(no,go);
  hd.append(el('p','meta review-list-hint','Tick two to see them side by side.'));return hd};
 /* ORCH-2316 (R2 A, draft r2-a): a Review row's second line says why it waits and its ticket ("A helper waits for this ·
    DEM-4", "3 pictures · DEM-7"); a deck without lanes keeps the deadline alone. A finished-work card says it is ready
    for your check, not its kind's name "Test results", which is also a button's word (ORCH-2521) */
 const rowSub=it=>{if(!it.laneName)return it.need||'';const pics=(it.files||[]).filter(f=>f.type==='img'||f.type==='page').length;
  const cap=t=>t?t[0].toUpperCase()+t.slice(1):'';/* ORCH-5059: with what really waits known, the row says what it holds, or that nothing waits on it */
  const why=it.need||(it.waits==='work'&&it.holds?cap(it.holds):it.waits==='can_wait'&&it.lane==='holds_up'?'Nothing waits on this':it.lane==='holds_up'&&it.kind!=='stuck'&&!it.waits?'A helper waits for this':pics?pics+(pics===1?' picture':' pictures'):it.kind==='check'?'Ready for your check':it.kindLabel||'');
  return [it.joint?it.joint.length+' cards':'',why,it.ticket].filter(Boolean).join(' · ')};
 /* ORCH-3597: a card the Reviewer left or marked ready leads with its words ("Ready for you to accept: …"), the same on
    every such card: its row names the ticket and says the Reviewer's words in short underneath */
 const askRow=it=>!!(it.reviewerAsk&&it.ticketTitle&&it.ticketTitle!==it.title);
 /* ORCH-4902: every finished result's row names its ticket, never the helper's last words ("Fixed, tests pass.") */
 const rowTitle=it=>isList(it)?it.listTitle||it.title:askRow(it)||it.kind==='check'&&it.ticketTitle?it.ticketTitle:it.title;
 const askSub=it=>[it.need||String(it.title||'').split(':')[0].trim(),it.ticket].filter(Boolean).join(' · ');
 const listRow=i=>{const it=items[i],a=ans[it.id],now=i===idx&&!pairNow()&&idx<items.length,r=btn('review-row'+(now?' is-current':'')+(a?' is-done':''),[]);
  r.dataset.item=it.id;r.title=rowTitle(it)===it.title?it.title:rowTitle(it)+': '+it.title;if(now)r.setAttribute('aria-current','true');
  const stuck=it.kind==='stuck',ico=el('span','review-row-icon'+(stuck?' failed':''));ico.append(stuck?UI.statusIcon('needs'):ic(it.icon||'file',16));const txt=el('span','review-row-text');txt.append(el('span','review-row-title',rowTitle(it)));
  if(a)txt.append(el('span','review-row-sub',ansWord(a)));else if(stuck){const sb=el('span','review-row-sub review-row-stuck');sb.append(stuckPill(it));const rest=[it.need,it.ticket].filter(Boolean).join(' · ');if(rest)sb.append(el('span','',rest));txt.append(sb)}
  else{const sb=askRow(it)?askSub(it):rowSub(it);if(sb)txt.append(el('span','review-row-sub'+(it.need&&soon(it)?' soon':''),sb))}
  r.append(ico,txt);r.onclick=()=>jump(i);
  const li=el('div','review-li');li.setAttribute('role','listitem');
  if(!picking||a){li.append(r);return li}
  const w=el('div','review-row-pick');w.append(tickBox(it.id,it.title),r);li.append(w);
  optionRefs(it).forEach(x=>{const l=tickBox(x.ref,x.label);l.classList.add('review-row-opt');l.append(el('span','review-row-title',x.label));li.append(l)});
  return li};
 const listGroups=()=>{const g=new Map();items.forEach((it,i)=>{const k=groupOf(it);if(!g.has(k))g.set(k,[]);g.get(k).push(i)});const wrap=el('div','review-list-groups');
  g.forEach((rows,name)=>{const sec=el('div','review-group');sec.setAttribute('role','list');sec.setAttribute('aria-label',name||'Cards');
   if(name&&!(rows.length===1&&sameName(name,items[rows[0]].title))){sec.classList.add('has-head');const left=weigh(rows.filter(i=>!ans[items[i].id]).map(i=>items[i])),hh=el('h3','review-group-head');hh.append(el('span','review-group-name',name));if(left>1)hh.append(el('span','review-group-count',left+' waiting'));sec.append(hh)}
   rows.forEach(i=>sec.append(listRow(i)));wrap.append(sec)});
  return wrap};
 /* keeps the focused tick or row focused across a redraw, and brings the current row into view once per change of card */
 let shownRow=null;
 const drawList=target=>{if(!target)return;const ae=document.activeElement,inside=ae&&target.contains&&target.contains(ae)?ae:null,ref=inside&&inside.dataset?inside.dataset.ref||'':'',row=inside&&inside.dataset?inside.dataset.item||'':'';
  if(lone()){target.replaceChildren();shownRow=null;return}/* the card itself is all there is (an empty list hides its aside) */
  target.replaceChildren(listHead(),listGroups());
  if(ref)[...target.querySelectorAll('.review-tick-box')].find(b=>b.dataset.ref===ref)?.focus();else if(row)[...target.querySelectorAll('.review-row')].find(b=>b.dataset.item===row)?.focus();
  else if(inside&&inside.classList&&inside.classList.contains('review-list-compare'))target.querySelector('.review-list-compare')?.focus();
  const c=target.querySelector('.review-row.is-current'),key=c?c.dataset.item:null;if(c&&key!==shownRow)showRow(target,c);shownRow=key};
 /* scrolls only the list itself (never the page) so the current row is in sight below the list's sticky header */
 const showRow=(target,c)=>{const sc=target.closest&&target.closest('.review-side,.swipe-viewer-body');if(!sc||!c.getBoundingClientRect)return;
  const r=c.getBoundingClientRect(),b=sc.getBoundingClientRect(),hd=sc.querySelector('.review-list-head'),top=b.top+(hd?hd.offsetHeight:0),bottom=Math.min(b.bottom,window.innerHeight||b.bottom);
  if(r.top<top)sc.scrollTop-=top-r.top+8;else if(r.bottom>bottom)sc.scrollTop+=r.bottom-bottom+8};
 /* a phone: the full list, one tap away; Close or Esc gives focus back to its opener */
 const openOverview=()=>{const back=document.activeElement;if(overlay)closeOverlay(true);const v=el('div','swipe-viewer swipe-overview');v.setAttribute('role','dialog');v.setAttribute('aria-label','All cards');
  const b=el('div','swipe-viewer-bar'),x=btn('btn ghost icon sm',[ic('x',18)],'Close');x.onclick=()=>{closeOverlay();render()};
  const body=el('div','swipe-viewer-body review-list');
  v.draw=headOnly=>{b.replaceChildren(x,listHead());if(!headOnly)body.replaceChildren(listGroups())};
  v.draw();v.append(b,body);overlayBack=back&&back!==document.body&&back!==host?back:null;openOverlay(v,x);return v};
 /* ORCH-3443 (owner, 8 Dec): Comment opens the comment box at once, on every card: one click, write, send. The
    click-a-paragraph step (R4 A) is gone; a spot on a picture is still marked in the large view (tap the picture). */
 const startComment=it=>openComment(it);
 const openComment=(item,at)=>{const it=item||items[idx];if(!it)return null;const dr=drafts[it.id]=drafts[it.id]||{text:it.kind==='check'&&it.left&&it.left.tone==='warn'&&it.left.fill||'',clips:[]};/* ORCH-2593: Keep working starts with what is left written in */const on=at&&typeof at.on==='string'?at.on.replace(/\s+/g,' ').trim().slice(0,80):'';
  const scr=el('div','swipe-scrim'),sh=el('div','swipe-sheet');sh.setAttribute('role','dialog');sh.setAttribute('aria-label','Comment on '+it.title);
  const grab=el('div','grab');grab.title='Pull down to close; your words are kept';
  const ttl=el('h2','','What should change?'),sub=el('p','meta',on?'On this paragraph: \u201c'+on+(on.length>=80?'\u2026':'')+'\u201d':it.title);sub.style.margin='0';
  /* o.attach (composer options, ORCH-422): the text field is the shared box, so a screenshot pastes, files drop or pick and
     a voice note records into the same tray; Send back and Add note carry them (note.changes.files). */
  let box=null,ta;if(o.attach&&UI.composer){box=el('div');box.id='swipe-box-'+String(it.id).replace(/[^A-Za-z0-9_-]/g,'_');
   const comp=UI.composer(box,{hint:'',...o.attach,send:false,interrupt:false,label:'What should change',placeholder:o.attach.placeholder||'Write, paste a picture or record',draft:dr.text,draftKey:'review:'+it.id,draftFill:true,dropTarget:sh,onFiles:f=>{dr.files=f.slice();sync&&sync()}});
   box.comp=comp;ta=comp.field;if(dr.files&&dr.files.length)comp.restore({text:dr.text,files:dr.files})}
  else{ta=el('textarea');ta.placeholder=o.voice?'Type, or hold the mic and talk':'Type what should change';ta.setAttribute('aria-label','What should change');ta.value=dr.text}
  const voice=el('div','swipe-voice'),mic=btn('swipe-mic',[ic('mic',18),el('span','','Hold or tap to talk')]),wave=el('div','swipe-wave');for(let i=0;i<18;i++){const b=el('i');b.style.animationDelay=(i%6)*0.09+'s';wave.append(b)}
  if(o.voice)voice.append(mic,wave);const clips=el('div','swipe-clips');
  const drawClips=()=>{clips.replaceChildren();dr.clips.forEach((cl,i)=>{const c=el('div','swipe-clip');const rm=btn('btn ghost icon xs',[ic('x',12)],'Remove this recording');rm.onclick=()=>{dr.clips.splice(i,1);drawClips();sync()};
   c.append(ic('play',14),el('span','','0:'+String(cl.secs).padStart(2,'0')),el('q','',cl.text),rm);clips.append(c)})};
  let t0=0,toggled=false;const rec=()=>mic.classList.contains('rec');
  const start=()=>{if(rec())return;mic.classList.add('rec');mic.lastChild.textContent='Listening… tap or let go to stop';t0=Date.now()};
  const stop=()=>{if(!rec())return;mic.classList.remove('rec');mic.lastChild.textContent='Hold or tap to talk';dr.clips.push({secs:Math.max(1,Math.round((Date.now()-t0)/1000)),text:o.transcript||'Make the button bigger and put it above the fold.'});drawClips();sync()};
  mic.addEventListener('pointerdown',e=>{e.preventDefault();if(rec()){toggled=false;stop();return}start();toggled=false});
  mic.addEventListener('pointerup',()=>{if(!rec())return;if(Date.now()-t0<350){toggled=true;return}/* a quick tap keeps listening */stop()});
  mic.addEventListener('keydown',e=>{if(e.key===' '||e.key==='Enter'){e.preventDefault();rec()?stop():start()}});
  /* subject (options only) */
  let about=null;const hint=el('p','meta');hint.style.margin='0';
  if(isOpt(it)){about=el('div','segmented');about.setAttribute('role','group');about.setAttribute('aria-label','About');
   about.append(el('span','meta about-label','About'));[...(it.preview.options||[]).map(x=>[x.id,x.id]),['all','All']].forEach(([v,l])=>{const b=btn('btn sm',[l],v==='all'?'About all options':'About option '+v);b.dataset.v=v;b.onclick=()=>setAbout(v);about.append(b)})}
  const foot=el('div','swipe-sheet-foot'),cancel=btn('btn',['Cancel']),back=btn('btn',[it.kind==='choice'?'Send my answer':it.kind==='check'?'Keep working':'Send back for changes']),use=btn('btn primary',['']),note=o.onNote&&it.kind!=='choice'?btn('btn',['Add note'],'Add note, the card stays and the work goes on'):null;
  const setAbout=v=>{about.v=v;about.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.v===v)));sync()};
  const ready=()=>!box||box.comp.files().every(f=>f.progress===100&&!f.failed);
  var sync=()=>{const has=(!!ta.value.trim()||(o.voice&&dr.clips.length)||!!(box&&box.comp.files().length))&&ready();dr.text=ta.value;back.disabled=use.disabled=!has;if(note)note.disabled=!has;
   const opt=about&&about.v!=='all'?about.v:null;use.hidden=!opt;if(opt)use.textContent='Use '+pickName(opt)+' with these changes';
   back.className=opt?'btn':'btn primary';
   hint.textContent=opt?('“Send back” asks for new versions. “Use '+pickName(opt)+'” builds '+(pickName(opt)===opt?opt:'it')+' with your changes.'):it.kind==='choice'?'The helper gets your words as the answer.':it.kind==='check'?'A helper starts on your words in this ticket. Nothing is closed.':'The helper gets your words and makes a new version. Nothing is approved.'+(note?' “Add note” only saves your words: the card stays and the work goes on.':'')};
  ta.addEventListener('input',sync);
  const close=()=>{box&&box.comp.recorder&&box.comp.recorder.stop();closeOverlay();reset(cur);syncWords()};cancel.onclick=close;/* kept words make Send back the filled button (R4 A) */
  const leave=(verdict,note)=>{box&&box.comp.recorder&&box.comp.recorder.destroy();closeOverlay();const c=cur;busy=true;if(c&&c.dataset.item===it.id)c.classList.add('leaving');
   /* ORCH-5463: the typed words leave with the answer (note.draft): Undo, or the page after a save that failed, puts them back */
   setTimeout(()=>{busy=false;const draft=drafts[it.id];delete drafts[it.id];box&&box.comp.dropDraft?.();commit(verdict,{...note,draft},it)},220)};
  const sent=()=>box?box.comp.files().map(({name,size,type,url})=>({name,size,type,url})):[];
  const words=()=>({text:(on&&ta.value.trim()?'On \u201c'+on+'\u201d: ':'')+ta.value.trim(),clips:o.voice?dr.clips.slice():[],pins:(pins[it.id]||[]).slice(),...(box?{files:sent()}:{})});
  back.onclick=()=>leave('talk',{changes:words(),about:about?about.v:null});
  use.onclick=()=>{picked[it.id]=about.v;leave('ok',{picked:about.v,changes:words()})};
  if(note)note.onclick=async()=>{const text=ta.value.trim(),files=sent();if((!text&&!files.length)||note.disabled)return;note.disabled=back.disabled=use.disabled=true;
   let r;try{r=await o.onNote(it,text,files)}catch(e){r={ok:false}}
   if(r&&r.ok){delete drafts[it.id];box&&box.comp.dropDraft?.();closeOverlay();reset(cur);if(!o.quiet)say('Note added. The card stays; the work goes on.')}
   else{hint.textContent=(r&&r.error&&r.error.message)||'Could not save the note. Your words are kept.';sync()}};
  foot.append(cancel,...(note?[note]:[]),back,use);
  /* pull the handle down to close (the words stay) */
  grab.addEventListener('pointerdown',e=>{const y0=e.clientY;grab.setPointerCapture(e.pointerId);const mv=ev=>{sh.style.transform=`translateY(${Math.max(0,ev.clientY-y0)}px)`};
   grab.addEventListener('pointermove',mv);grab.addEventListener('pointerup',ev=>{grab.removeEventListener('pointermove',mv);if(ev.clientY-y0>80)close();else sh.style.transform=''},{once:true})});
  sh.append(grab,ttl,sub);if(about)sh.append(about);sh.append(hint);if(o.voice&&!box)sh.append(voice,clips);sh.append(box||ta,foot);scr.append(sh);
  scr.addEventListener('pointerdown',e=>{if(e.target===scr)close()});
  if(about)setAbout(picked[it.id]||'all');drawClips();sync();openOverlay(scr,o.state?null:ta);return {mic,start,stop,ta,send:back,use,setAbout,sync}};
 /* Viewer: bigger, zoom, Open, and spots (tap “Spot”, tap the place, say or type what to change; the spot remembers
    which option or side it is on). */
 const openViewer=(side,item,words)=>{const it=item||items[idx];if(!it)return null;if(isOpt(it))return openChooser(it,null);if(!words&&!visual(it))return null;side=side==='before'||side==='after'?side:null;const v=el('div','swipe-viewer');v.dataset.item=it.id;v.setAttribute('role','dialog');v.setAttribute('aria-label',it.title);
  const barEl=el('div','swipe-viewer-bar'),close=btn('btn ghost icon sm',[ic('x',18)],'Close');close.onclick=()=>{closeOverlay();render()};
  let z=1;const zo=btn('btn icon sm',[ic('minus',16)],'Zoom out'),zi=btn('btn icon sm',[ic('plus',16)],'Zoom in');
  const spot=visual(it);/* ORCH-4241: comment on a spot only where there is one: a picture or a page, never words */
  barEl.append(close,el('strong','',it.title));if(spot)barEl.append(zo,zi);
  if(it.open){const a=el('a','btn sm'+(mode==='phone'?' icon':''));a.href=it.open;a.target='_blank';a.rel='noopener';a.setAttribute('aria-label','Open');a.append(ic('external',16));if(mode!=='phone')a.append('Open');barEl.append(a)}
  const body=el('div','swipe-viewer-body'),zm=el('div','swipe-zoomed');zm.append(buildPreview(it,true));body.append(zm);
  const setZ=n=>{z=Math.max(1,Math.min(4,n));zm.style.transform=`scale(${z})`;zm.style.width=`calc(${100/z}% - 32px)`};zo.onclick=()=>setZ(z-.5);zi.onclick=()=>setZ(z+.5);
  body.addEventListener('wheel',e=>{if(e.ctrlKey){e.preventDefault();setZ(z-e.deltaY*.01)}},{passive:false});
  const pts=new Map();let d0=0,z0=1;body.addEventListener('pointerdown',e=>{pts.set(e.pointerId,[e.clientX,e.clientY]);if(pts.size===2){const [a,b]=[...pts.values()];d0=Math.hypot(a[0]-b[0],a[1]-b[1]);z0=z}});
  body.addEventListener('pointermove',e=>{if(!pts.has(e.pointerId))return;pts.set(e.pointerId,[e.clientX,e.clientY]);if(pts.size===2&&d0){const [a,b]=[...pts.values()];setZ(z0*Math.hypot(a[0]-b[0],a[1]-b[1])/d0)}});
  ['pointerup','pointercancel'].forEach(t=>body.addEventListener(t,e=>{pts.delete(e.pointerId);if(pts.size<2)d0=0}));
  const foot=el('div','swipe-viewer-foot'),list=el('div','swipe-pin-list'),hint=el('div','row');
  const drawList=()=>{list.replaceChildren();(pins[it.id]||[]).forEach((pn,i)=>{const r=el('div','swipe-pin-note');const rm=btn('btn ghost icon xs',[ic('x',12)],'Remove spot '+(i+1));rm.onclick=()=>{pins[it.id].splice(i,1);zm.querySelectorAll('.swipe-pin').forEach(p=>p.remove());pins[it.id].forEach((p,j)=>zm.append(pinEl(p,j)));drawList()};
    r.append(el('b','',String(i+1)),el('span','',(pn.on?'On '+pn.on+': ':'')+pn.text),rm);list.append(r)});
   hint.hidden=!spot;hint.replaceChildren(ic('comment',14),el('span','',(pins[it.id]||[]).length?'Your comments go with your answer. Close, then answer.':'Tap the picture where you want a change, then write what.'))};
  const pinning=()=>{body.classList.toggle('pinning',spot)};pinning();
  zm.addEventListener('click',e=>{if(!body.classList.contains('pinning')||e.target.closest('.swipe-pin-pop,button,input,a,.cmp-handle'))return;/* a before/after's own controls keep their click */e.preventDefault();e.stopPropagation();const r=zm.getBoundingClientRect(),x=(e.clientX-r.left)/r.width*100,y=(e.clientY-r.top)/r.height*100;
   const tgt=e.target.closest&&e.target.closest('[data-on]');askPin(x,y,'',tgt?tgt.dataset.on:'')},true);
  const askPin=(x,y,text,on)=>{zm.querySelector('.swipe-pin-pop')?.remove();zm.querySelector('.swipe-pin.tmp')?.remove();const pop=el('div','swipe-pin-pop');pop.style.left=`min(${x}%, calc(100% - 268px))`;pop.style.top=`calc(${y}% + 8px)`;
   const inp=el('input');inp.placeholder='What should change here?';inp.setAttribute('aria-label','What should change at this spot');if(text)inp.value=text;
   const row=el('div','row'),m=btn('btn sm',[ic('mic',14),'Talk']);m.onclick=()=>{inp.value=o.transcript||'Make this bigger.'};const add=btn('btn primary sm',['Add']),no=btn('btn ghost sm',['Cancel']);
   const tmp=pinEl({x,y,text:''},(pins[it.id]||[]).length);tmp.classList.add('tmp');zm.append(tmp);
   add.onclick=()=>{if(!inp.value.trim())return;(pins[it.id]=pins[it.id]||[]).push({x,y,on:on||'',text:inp.value.trim()});pop.remove();tmp.classList.remove('tmp');tmp.title=inp.value.trim();drawList()};
   no.onclick=()=>{pop.remove();tmp.remove()};inp.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();add.click()}});
   if(o.voice)row.append(m);row.append(el('span','grow'),no,add);pop.append(inp,row);zm.append(pop);if(!o.state)inp.focus();return pop};
  (pins[it.id]||[]).forEach((pn,i)=>zm.append(pinEl(pn,i)));
  foot.append(hint,list);drawList();v.append(barEl,body,foot);if(!spot)v.classList.add('words');openOverlay(v,close);const cw=zm.querySelector('.swipe-compare');if(side&&cw)cw.view(side);return {askPin,pinning,setZ,compare:zm.querySelector('.swipe-compare')}};
 /* ORCH-4241 (owner picked draft 3 of ORCH-4233): a choice's big view shows one thing at a time, full height: the
    question's file, how it is today and each option that has a file or picture, as tabs (← → move). Its foot holds the
    pick (A B C, or the keys), "Pick A" for the option shown and "Use A". A picture or page takes a comment on a spot
    (tap it: a numbered dot and the comment field), words never do; zoom stays for pictures. Esc closes. */
 const chooserTabs=it=>{const p=it.preview||{},t=[];
  if(p.file)t.push({key:'file',label:/plan/i.test(fileName(p.file))?'The plan':'The file',title:fileName(p.file),pv:p.file,on:'the question'});
  if(p.before)t.push({key:'before',label:'Today',title:'Today',pv:p.before,on:'before'});
  (p.options||[]).forEach(op=>{if(op.preview)t.push({key:'opt:'+op.id,label:optLetter(op)||op.title||op.id,title:(optLetter(op)?optLetter(op)+' · ':'')+(op.title||op.id),pv:op.preview,on:'option '+op.id,op})});return t};
 const optName=op=>optLetter(op)||op.title||op.id;
 const openChooser=(it,key)=>{const tabs=chooserTabs(it);if(!tabs.length)return null;let at=Math.max(0,tabs.findIndex(t=>t.key===key)),z=1;
  const v=el('div','swipe-viewer swipe-chooser');v.dataset.item=it.id;v.setAttribute('role','dialog');v.setAttribute('aria-label',it.title);
  const barEl=el('div','swipe-viewer-bar'),close=btn('btn ghost icon sm',[ic('x',18)],'Close');close.onclick=()=>{closeOverlay();render()};
  const ttl=el('strong',''),zo=btn('btn icon sm',[ic('minus',16)],'Zoom out'),zi=btn('btn icon sm',[ic('plus',16)],'Zoom in'),tabRow=el('div','segmented swipe-chooser-tabs');tabRow.setAttribute('role','tablist');tabRow.setAttribute('aria-label','Show');
  tabs.forEach((t,i)=>{const b=btn('btn sm',[t.label]);b.setAttribute('role','tab');b.dataset.tab=t.key;b.onclick=()=>show(i);tabRow.append(b)});if(tabs.length<2)tabRow.hidden=true;
  barEl.append(close,ttl,zo,zi,tabRow);
  const body=el('div','swipe-viewer-body'),zm=el('div','swipe-zoomed');body.append(zm);
  const setZ=n=>{z=Math.max(1,Math.min(4,n));zm.style.transform=`scale(${z})`;zm.style.width=`calc(${100/z}% - 32px)`};zo.onclick=()=>setZ(z-.5);zi.onclick=()=>setZ(z+.5);
  body.addEventListener('wheel',e=>{if(e.ctrlKey&&body.classList.contains('pinning')){e.preventDefault();setZ(z-e.deltaY*.01)}},{passive:false});
  const foot=el('div','swipe-viewer-foot'),list=el('div','swipe-pin-list'),hint=el('div','row'),pickRow=el('div','swipe-chooser-pick'),seg=el('div','segmented swipe-chooser-seg');seg.setAttribute('role','radiogroup');seg.setAttribute('aria-label','Your pick');
  const ops=(it.preview.options||[]);ops.forEach(op=>{const b=btn('btn sm',[optName(op)],'Pick '+(op.title||op.id));b.setAttribute('role','radio');b.dataset.opt=op.id;b.onclick=()=>{pick(it,op.id);sync()};seg.append(b)});
  const pickBtn=btn('btn outline sm swipe-chooser-this',['']),use=btn('btn primary swipe-chooser-use',['']),then=el('p','swipe-then'),keys=el('p','meta swipe-chooser-keys');
  pickBtn.onclick=()=>{const t=tabs[at];if(t&&t.op){pick(it,t.op.id);sync()}};
  use.onclick=()=>{const p=picked[it.id];if(!p){then.textContent='Pick one first: tap A, B or C, or press its key.';return}closeOverlay(true);render();fly('ok')};
  pickRow.append(el('span','meta','Your pick'),seg,pickBtn,el('span','grow'),use);
  keys.textContent='Keys: ← → move · '+ops.map(optLetter).filter(Boolean).join(' ')+(ops.some(optLetter)?' pick · ':'')+'Esc close';
  const sync=()=>{const p=picked[it.id],op=ops.find(o=>o.id===p);seg.querySelectorAll('button').forEach(b=>b.setAttribute('aria-checked',String(b.dataset.opt===p)));
   use.replaceChildren(op?'Use '+pickName(optName(op)):'Pick one');use.classList.toggle('wait',!op);const t=tabs[at];pickBtn.hidden=!(t&&t.op)||(t&&t.op&&t.op.id===p);if(t&&t.op)pickBtn.textContent='Pick '+pickName(optName(t.op));
   then.replaceChildren();if(it.then){then.append(el('b','',op?'If you use '+pickName(optName(op))+': ':'If you pick one: '),it.then)}};
  const drawPins=()=>{zm.querySelectorAll('.swipe-pin').forEach(p=>p.remove());list.replaceChildren();const t=tabs[at],all=pins[it.id]||[];
   all.forEach((pn,i)=>{if(pn.on===t.on)zm.append(pinEl(pn,i));const r=el('div','swipe-pin-note'),rm=btn('btn ghost icon xs',[ic('x',12)],'Remove comment '+(i+1));rm.onclick=()=>{all.splice(i,1);drawPins()};r.append(el('b','',String(i+1)),el('span','',(pn.on?'On '+pn.on+': ':'')+pn.text),rm);list.append(r)});
   const sp=picSide(t.pv);hint.hidden=!sp;hint.replaceChildren(ic('comment',14),el('span','',all.length?'Your comments go with your answer.':'Tap the picture where you want a change, then write what.'))};
  zm.addEventListener('click',e=>{if(!body.classList.contains('pinning')||e.target.closest('.swipe-pin-pop,button,input,a'))return;e.preventDefault();e.stopPropagation();const r=zm.getBoundingClientRect();askPin((e.clientX-r.left)/r.width*100,(e.clientY-r.top)/r.height*100)},true);
  const askPin=(x,y)=>{zm.querySelector('.swipe-pin-pop')?.remove();zm.querySelector('.swipe-pin.tmp')?.remove();const t=tabs[at],pop=el('div','swipe-pin-pop');pop.style.left=`min(${x}%, calc(100% - 268px))`;pop.style.top=`calc(${y}% + 8px)`;
   const inp=el('input');inp.placeholder='What should change here?';inp.setAttribute('aria-label','What should change at this spot');const row=el('div','row'),add=btn('btn primary sm',['Add']),no=btn('btn ghost sm',['Cancel']);
   const tmp=pinEl({x,y,text:''},(pins[it.id]||[]).length);tmp.classList.add('tmp');zm.append(tmp);
   add.onclick=()=>{if(!inp.value.trim())return;(pins[it.id]=pins[it.id]||[]).push({x,y,on:t.on,text:inp.value.trim()});pop.remove();drawPins()};no.onclick=()=>{pop.remove();tmp.remove()};
   inp.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();add.click()}else if(e.key==='Escape'){e.preventDefault();e.stopPropagation();no.click()}});row.append(el('span','grow'),no,add);pop.append(inp,row);zm.append(pop);if(!o.state)inp.focus();return pop};
  const show=i=>{at=(i+tabs.length)%tabs.length;const t=tabs[at],sp=picSide(t.pv);ttl.textContent=t.title;tabRow.querySelectorAll('button').forEach((b,k)=>b.setAttribute('aria-selected',String(k===at)));
   zm.replaceChildren(buildPreview({title:t.title,preview:t.pv},true));setZ(1);zo.hidden=zi.hidden=!sp;body.classList.toggle('pinning',sp);v.classList.toggle('words',!sp);body.scrollTop=0;drawPins();sync()};
  v.chooser={move:d=>show(at+d),pickKey:k=>{const op=ops.find(x=>optLetter(x).toLowerCase()===k.toLowerCase());if(!op)return false;pick(it,op.id);sync();return true},use:()=>use.click()};
  foot.append(hint,list,pickRow,then,keys);v.append(barEl,body,foot);openOverlay(v,close);show(at);return {show,askPin,setZ,el:v}};
 /* keys: only when the deck itself or the card has focus (a focused button keeps its own Space / Enter) */
 const gen=host.__deckGen=(host.__deckGen||0)+1;/* a deck built again on the same host: only the newest one answers keys (ORCH-2184) */
 host.addEventListener('keydown',e=>{if(host.__deckGen!==gen)return;if(e.key==='Tab')return;const t=e.target;
  if(overlay&&overlay.chooser&&!t.closest('input,textarea')){const ch=overlay.chooser;if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault();ch.move(e.key==='ArrowRight'?1:-1);return}
   if(e.key.length===1&&!e.metaKey&&!e.ctrlKey&&!e.altKey&&ch.pickKey(e.key)){e.preventDefault();return}}
  if(overlay){if(e.key==='Escape'){e.preventDefault();const wasViewer=overlay.classList.contains('swipe-viewer');closeOverlay();wasViewer?render():reset(cur);return}
   if((e.key==='b'||e.key==='B')&&!t.closest('input,textarea')){const w=overlay.querySelector('.swipe-compare');if(w){e.preventDefault();w.cycle()}}return}
  if(e.repeat)return;if(t!==host&&t.closest('button,a,input,textarea,select'))return;
  const k=e.key;/* side by side: the arrows do not answer (which side?); Esc goes back to one card */
  if(pairNow()){if(k==='Escape'){e.preventDefault();compare([])}else if(k==='z'||k==='Z'){e.preventDefault();undo()}else if(k==='o'||k==='O'){e.preventDefault();openOverview()}return}
  if(decisionFirst()){const lk=k.length===1?k.toLowerCase():k;/* ORCH-2184: 1 2 3 J K M U Esc */
   if(/^[1-9]$/.test(k)){const b=keyed()[+k-1];if(b){e.preventDefault();b.click()}return}
   if(lk==='j'){e.preventDefault();step(1);return}if(lk==='k'){e.preventDefault();step(-1);return}if(lk==='u'){e.preventDefault();undo();return}
   if(lk==='m'){const sm=cur&&cur.querySelector('.swipe-more summary');if(sm){e.preventDefault();sm.click();sm.focus()}return}
}
  /* Esc: o.onEscape (a group on Review shows every card again, W-038), with the decision-first card or without */
  if(k==='Escape'&&typeof o.onEscape==='function'){e.preventDefault();o.onEscape();return}
  if(k==='ArrowRight'){e.preventDefault();fly('ok')}else if(k==='ArrowLeft'){e.preventDefault();fly('no')}else if(k==='ArrowDown'){e.preventDefault();fly('talk')}else if(k==='ArrowUp'){e.preventDefault();fly('later')}
  else if(k===' '){e.preventDefault();cur&&(visual(items[idx])||isOpt(items[idx])&&chooserTabs(items[idx]).length)&&openViewer()}else if(k==='z'||k==='Z'){e.preventDefault();undo()}else if(k==='o'||k==='O'){e.preventDefault();openOverview()}
  else if((k==='b'||k==='B')&&cur){const w=cur.querySelector('.swipe-compare');if(w){e.preventDefault();w.cycle()}}});
 if(!o.start&&items[idx]&&ans[items[idx].id]){const w=waiting();idx=w.find(i=>!later.has(items[i].id))??w[0]??items.length}
 render();ready=true;Promise.resolve().then(()=>o.onChange&&o.onChange());
 return {picked,sorts,jump,openOverview,step,get place(){const w=waiting(),at=w.indexOf(idx),its=w.map(i=>items[i]);return {at,n:w.length,from:weigh(its.slice(0,Math.max(at,0)))+1,all:weigh(its)}},get undoable(){return undoable()},answers:ans,items,fly,undo,syncUndo:()=>syncTop(),pick:id=>pick(items[idx],id),openComment,openViewer,openChooser:key=>openChooser(items[idx],key),show:(dx,dy)=>cur&&show(cur,dx,dy),pins,drafts,later,get busy(){return !!overlay||busy},get index(){return idx},
  tick,compare,showPair,setPicking,drawList,tickBox,optionRefs,openFile,get ticked(){return ticked.slice()},get comparing(){return !!pairNow()},get picking(){return picking}}};
/* Attention tiles (ORCH-2184, Focused review C; owner's words of 26 Nov). UI.attentionTiles(groups, o) -> .stat-row of three
   tile buttons (in a .attn-tiles-wrap with the deadline as one line under them on a phone): Quick look, Short decision, Take your time. groups: [{group, name, count, hold (cards that hold up work),
   deadline ("Next deadline: <card> · <time>", only on the tile that holds the next one)}]. A tile with nothing in it
   is not shown (W-038, owner 28 Nov: no "Quick look 0 · Nothing waits here"). o.onPick(group) starts a round. No minutes (plan: no real timings yet). */
UI.attentionTiles=(groups,o)=>{o=o||{};const SAY={quick:'Each one can be taken back afterwards.',short:'One clear question each.',time:'Big, public or hard to take back.'};
 const row=el('div','stat-row attn-tiles');row.setAttribute('role','group');row.setAttribute('aria-label','Pick where to start');
 (groups||[]).forEach(g=>{const n=Math.max(0,g.count|0);if(!n)return;const b=el('button','stat-tile attn-tile');b.type='button';b.dataset.group=g.group;b.dataset.row='';
  b.append(el('span','stat-label',g.name),el('span','stat-value',String(n)),el('span','stat-delta',SAY[g.group]||''));
  if(n&&g.hold)b.append(el('span','attn-tile-line',g.hold+(g.hold===1?' holds':' hold')+' up work'));
  if(n&&g.deadline){const d=el('span','attn-tile-line attn-due');if(window.icon){const t=document.createElement('template');t.innerHTML=window.icon('clock',14);d.append(t.content)}d.append(g.deadline);b.append(d)}
  /* no aria-label: the name is the text on the tile, so voice control can say it (label in name, WCAG 2.5.3) */
  b.onclick=()=>{if(n&&typeof o.onPick==='function')o.onPick(g.group)};row.append(b)});
 /* a phone has no room for the deadline inside a tile: one line under the three (.phone-only) */
 const due=(groups||[]).find(g=>(g.count|0)>0&&g.deadline),wrap=el('div','attn-tiles-wrap');wrap.append(row);
 if(due)wrap.append(el('p','attn-tile-line attn-due attn-due-line phone-only',due.name+': '+due.deadline));
 return wrap};
/* Pulse trace (ORCH-4232, owner picked C2 on ORCH-3984): UI.pulseTrace({from, to, steps:[ms], files:[{t, label}],
   states:[[ms, 'working'|'you'|'review'|'done'|'quiet']], marks:[{id, t, tier, label, dim, sel, fresh}], many, beat})
   draws one .pulse-tr: a flat line with a spike per helper step (taller with more steps in one place), a dot above it
   per file written, the state baseline under it, one button per mark (data-id) and a beating dot at "now" while a
   helper works. Positions are CSS variables set through the style object (no style attribute). UI.pulseBins is the
   plain part (steps into N buckets), for tests. */
const PULSE_N=160;
UI.pulseBins=(steps,from,to,n)=>{n=n||PULSE_N;const b=new Array(n).fill(0),span=Math.max(1,to-from);
 (steps||[]).forEach(t=>{const i=Math.floor((t-from)/span*n);if(i>=0&&i<n)b[i]++;else if(t===to)b[n-1]++});return b};
UI.pulseBursts=(steps,gap)=>{gap=gap||120000;const out=[];(steps||[]).slice().sort((a,b)=>a-b).forEach(t=>{const q=out[out.length-1];if(q&&t-q.b<gap){q.b=t;q.n++}else out.push({a:t,b:t,n:1})});return out};
UI.pulseTrace=o=>{o=o||{};const from=Number(o.from),to=Number(o.to),span=Math.max(1,to-from),pct=t=>Math.max(0,Math.min(100,(t-from)/span*100));
 const box=el('div','pulse-tr'),set=(n,k,v)=>{n.style.setProperty(k,v);return n};
 const b=UI.pulseBins(o.steps,from,to),VW=PULSE_N*4,BASE=30;let d='M0,'+BASE;
 b.forEach((c,i)=>{if(!c)return;const x=i*4,a=Math.min(16,o.many?3+2*c:6+3*c);d+='H'+x+'L'+(x+1.2)+','+(BASE-a)+'L'+(x+2.4)+','+(BASE+a*.3)+'L'+(x+3.4)+','+BASE});
 const s=document.createElementNS(NS,'svg');s.setAttribute('class','pulse-svg');s.setAttribute('viewBox','0 0 '+VW+' 40');s.setAttribute('preserveAspectRatio','none');s.setAttribute('aria-hidden','true');
 const p=document.createElementNS(NS,'path');p.setAttribute('d',d+'H'+VW);s.append(p);box.append(s);
 UI.pulseBursts(o.steps).filter(q=>q.b>=from).forEach(q=>{const m=Math.max(1,Math.round((q.b-q.a)/60000)),w=el('span','pulse-burst');
  w.title=q.n+(q.n===1?' step':' steps')+' in '+m+' min';set(w,'--x',pct(q.a)+'%');set(w,'--w',Math.max(1.2,(q.b-q.a)/span*100)+'%');box.append(w)});
 (o.files||[]).filter(f=>f.t>=from&&f.t<=to).forEach(f=>{const i=el('i','pulse-file');if(f.label)i.title=f.label;set(i,'--x',pct(f.t)+'%');box.append(i)});
 if(o.states&&o.states.length){const base=el('span','pulse-base');base.setAttribute('aria-hidden','true');let state='quiet',t0=from;
  const put=(a,z,w)=>{if(z>a){const i=el('i','is-'+w);set(i,'--x',pct(a)+'%');set(i,'--w',(z-a)/span*100+'%');base.append(i)}};
  o.states.forEach(([t,to2])=>{if(t<=from){state=to2;return}put(t0,Math.min(t,to),state);t0=Math.min(t,to);state=to2});put(t0,to,state);box.append(base)}
 (o.marks||[]).forEach(m=>{const k=el('button','pulse-mark is-'+(m.tier||'orch')+(m.dim?' is-dim':'')+(m.sel?' is-sel':'')+(m.fresh?' needs-in':''));k.type='button';
  if(m.id!=null)k.dataset.id=m.id;if(m.label){k.setAttribute('aria-label',m.label);k.title=m.label}set(k,'--x',pct(m.t)+'%');box.append(k)});
 if(o.beat)box.append(el('span','pulse-beat'));return box};
/* The legend under the traces: the marks, then the colours of the state line. */
UI.pulseLegend=o=>{o=o||{};const box=el('div','pulse-legend'),item=(node,w)=>{const s=el('span');s.append(node,document.createTextNode(w));box.append(s)};
 item(el('i','pulse-spike'),'a step');item(el('i','pulse-file'),'a file written');
 [['helper','a helper\u2019s line'],['person','a person'],['needs','needs you']].forEach(([t,w])=>item(el('i','pulse-mark is-'+t),w));
 [['working','working'],['review','review'],['done','done'],['quiet','quiet']].forEach(([t,w])=>item(el('i','pulse-sw is-'+t),w));
 const m=el('span','meta',o.note||'The thin line under a trace shows the state of the ticket over time.');box.append(m);return box};
/* One activity line (ORCH-4232): UI.actRow({id, when, exact, icon, key, title, say:[parts], tier, end:[nodes], sel, fold})
   -> li.act-row with one button (data-id). say parts: a string, or {b:'name'} for a bold name. */
UI.actRow=o=>{o=o||{};const li=el('li','act-row is-'+(o.tier||'orch')+(o.fold?' is-fold':'')+(o.sel?' is-sel':''));
 const b=el('button','act-b');b.type='button';if(o.id!=null)b.dataset.id=o.id;if(o.sel)b.setAttribute('aria-current','true');if(o.expanded!=null)b.setAttribute('aria-expanded',String(!!o.expanded));
 const w=el('time','act-when',o.when||'');if(o.exact)w.title=o.exact;
 const ic=el('span','act-ic');ic.setAttribute('aria-hidden','true');if(o.icon&&typeof window.icon==='function')ic.innerHTML=window.icon(o.icon,14);
 const tk=el('span','act-tk');if(o.key||o.title){tk.title=[o.key,o.title].filter(Boolean).join(' \u00b7 ');if(o.key)tk.append(el('span','key',o.key));if(o.title)tk.append(document.createTextNode((o.key?' \u00b7 ':'')+o.title))}
 const say=el('span','act-say');(Array.isArray(o.say)?o.say:[o.say]).forEach(p=>{if(p==null)return;say.append(p&&typeof p==='object'&&'b' in p?el('b','',p.b):p instanceof Node?p:document.createTextNode(String(p)))});
 const end=el('span','act-end');(o.end||[]).forEach(n=>n&&end.append(n));
 b.append(w,ic,tk,say,end);li.append(b);return li};
})();
/* Sign-in card (ORCH-1035, ORCH-1851; login tokens and the profile choice retired, ORCH-3034). UI.doorLogin({notice})
   is the full-page sign-in for a browser with no other door here (no password, no relay): the owner
   first (run orch login), then a guest: whom to ask for a sign-in link (ORCH-4897). notice: a line above (a sign-in link that no longer works, a retired bookmark).
   Returns the .door element (the caller adds it to the page and removes it when done). Text only through
   textContent. */
(()=>{'use strict';const UI=window.UI=window.UI||{};
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n};
UI.doorLogo=UI.doorLogo||'logo.svg';  // the page's orch mark (a mockup sets its own path)
const mark=()=>{const m=el('img','door-mark');m.src=UI.doorLogo;m.alt='';return m};
const shell=(title,text)=>{const g=el('div','door');g.setAttribute('role','dialog');g.setAttribute('aria-modal','true');
 const inner=el('div','door-inner'),h=el('h1','door-title',title);h.id='door-title-'+Math.random().toString(36).slice(2,8);g.setAttribute('aria-labelledby',h.id);
 inner.append(mark(),h);if(text)inner.append(el('p','door-text',text));g.append(inner);return [g,inner]};
UI.doorLogin=o=>{o=o||{};const [g,inner]=shell('Sign in','Open your sign-in link in this browser.');
 if(o.notice){const n=el('div','banner error door-notice',o.notice);n.setAttribute('role','alert');inner.append(n)}
 const part=(title,...nodes)=>{const s=el('section','door-help'),t=el('h2','door-help-title',title),p=el('p');
  t.id='door-help-'+Math.random().toString(36).slice(2,8);s.setAttribute('aria-labelledby',t.id);p.append(...nodes);s.append(t,p);inner.append(s)};
 part('Is this your own workspace?','In your terminal, in the workspace folder, run ',el('code','','orch login'),'. The dashboard opens, signed in.');
 part('Did someone send you this address?',el('strong','','Ask that person'),' for a sign-in link, just for you. It works once; then this browser stays signed in.');
 return g};
/* Sign-in problem (ORCH-5519). UI.doorProblem({title, text, onRetry}) is the full page of a sign-in page that cannot
   go on (the workspace does not answer, the dashboard did not open): one card, the sentence (role=alert) and one
   button "Try again". onRetry() may return a promise; the button is busy until it ends. Returns the .door element.
   Text only through textContent. */
UI.doorProblem=o=>{o=o||{};const [g,inner]=shell(o.title||'Sign in',null);
 const card=el('div','door-card'),line=el('p','door-error',o.text||'That did not work. Try again.'),go=el('button','btn primary','Try again');
 line.setAttribute('role','alert');go.type='button';card.append(line,go);inner.append(card);
 go.addEventListener('click',async()=>{if(go.disabled)return;go.disabled=true;go.setAttribute('aria-busy','true');
  try{if(o.onRetry)await o.onRetry()}catch(_){/* the sentence stays */}go.disabled=false;go.removeAttribute('aria-busy');if(g.isConnected)go.focus()});
 setTimeout(()=>go.focus(),0);return g};
/* Password door (ORCH-3035, look A of ORCH-3027). UI.doorPassword({title, onPassword, onCode, onRecovery,
   notice}) is the full-page sign-in on a network address: name + password, then the 6-digit code of the authenticator
   app, or one recovery code ("Lost your authenticator?"). onPassword(name, password) / onCode(code) /
   onRecovery(code) return a promise of an error line or null. UI.doorSetup({title, text, name, nameFixed, onAccount, onCode, onDone, app}) sets up sign-in in steps: name +
   password, then the authenticator QR (OrchQR) with the key to type and the first code, then the ten recovery
   codes (Copy, Download, "I saved them"). onAccount(name, password) returns a promise of {otpauth, key} or an error
   line; onCode(code) of {recovery: [...]} or an error line; app: {otpauth, key} starts at the authenticator step
   (a new authenticator from Settings); nameFixed: the name cannot be changed (invite and reset links). Both
   return the .door element. Text only through textContent. */
const field=(label,inp,hint)=>{const f=el('div','field'),l=el('label','',label);inp.id=inp.id||'door-'+Math.random().toString(36).slice(2,8);l.htmlFor=inp.id;f.append(l,inp);if(hint)f.append(el('span','meta',hint));return f};
const input=(type,auto,name)=>{const i=el('input','input');i.type=type;i.autocomplete=auto;if(name)i.name=name;i.spellcheck=false;return i};
const codeInput=()=>{const i=input('text','one-time-code','code');i.classList.add('door-code');i.inputMode='numeric';i.maxLength=6;i.pattern='[0-9 ]*';return i};
const failLine=()=>{const e=el('p','door-error');e.setAttribute('role','alert');e.hidden=true;return e};
const busyForm=(form,btn,label,run)=>form.addEventListener('submit',async e=>{e.preventDefault();if(btn.disabled)return;
 btn.disabled=true;btn.setAttribute('aria-busy','true');let why=null;try{why=await run()}catch(_){why='That did not work. Try again.'}
 btn.disabled=false;btn.removeAttribute('aria-busy');btn.textContent=label;return why});
const quiet=(text,fn)=>{const b=el('button','btn ghost sm door-quiet',text);b.type='button';b.onclick=fn;return b};
const say=(err,why,inp)=>{err.textContent=why||'';err.hidden=!why;if(inp){if(why){inp.setAttribute('aria-invalid','true');inp.setAttribute('aria-describedby',err.id||(err.id='door-e-'+Math.random().toString(36).slice(2,8)));inp.select&&inp.select()}else inp.removeAttribute('aria-invalid')}};
UI.doorPassword=o=>{o=o||{};const [g,inner]=shell(o.title||'Sign in',null);
 if(o.notice){const n=el('div','banner error door-notice',o.notice);n.setAttribute('role','alert');inner.append(n)}
 const cards=el('div','door-steps-box');inner.append(cards);
 const who=el('form','door-card'),nm=input('text','username','name'),pw=input('password','current-password','password'),e1=failLine(),go1=el('button','btn primary','Continue');go1.type='submit';
 who.append(field('Name',nm),field('Password',pw),e1,go1);
 const two=el('form','door-card'),cd=codeInput(),e2=failLine(),go2=el('button','btn primary','Sign in');go2.type='submit';
 const whoRow=el('div','door-who'),whoName=el('strong','grow truncate');whoRow.append(whoName,quiet('Not you?',()=>show(who,nm)));
 two.append(whoRow,el('p','eyebrow','Step 2 of 2'),field('Code from your authenticator app',cd),e2,go2,el('p','meta door-center','This device then stays signed in for 30 days.'),quiet('Lost your authenticator?',()=>show(rec,rc)));
 const rec=el('form','door-card'),rc=input('text','off','recovery'),e3=failLine(),go3=el('button','btn primary','Sign in');go3.type='submit';
 const whoRow2=whoRow.cloneNode(false),whoName2=el('strong','grow truncate');whoRow2.append(whoName2,quiet('Not you?',()=>show(who,nm)));
 rec.append(whoRow2,el('p','eyebrow','Step 2 of 2'),field('Recovery code',rc,'One of the codes you saved when you set up sign-in. Each works once.'),e3,go3,quiet('Use the authenticator app',()=>show(two,cd)),el('p','meta door-center','No codes left? Ask the person who manages people here to reset your sign-in.'));
 const show=(f,focus)=>{[who,two,rec].forEach(x=>{x.hidden=x!==f});say(e1);say(e2);say(e3);setTimeout(()=>focus&&focus.focus(),0)};
 cards.append(who,two,rec);
 busyForm(who,go1,'Continue',async()=>{const n=nm.value.trim();if(!n||!pw.value){(n?pw:nm).focus();return null}
  const why=o.onPassword?await o.onPassword(n,pw.value):null;if(why){say(e1,why,pw);return why}
  whoName.textContent=n;whoName2.textContent=n;pw.value='';show(two,cd);return null});
 busyForm(two,go2,'Sign in',async()=>{const v=cd.value.replace(/\s/g,'');if(!v){cd.focus();return null}
  const why=o.onCode?await o.onCode(v):null;if(why){say(e2,why,cd);if(/name and password|too long/i.test(why))show(who,nm),say(e1,why)}return why});
 busyForm(rec,go3,'Sign in',async()=>{const v=rc.value.trim();if(!v){rc.focus();return null}
  const why=o.onRecovery?await o.onRecovery(v):null;if(why){say(e3,why,rc);if(/name and password|too long/i.test(why))show(who,nm),say(e1,why)}return why});
 show(who,nm);return g};
/* Relay door (ORCH-3033, look A of ORCH-3027 "a quiet card"). UI.doorRelay({name, title, onStart, notice}) is
   the full-page sign-in when people sign in with their account on the relay: one card, one line, the button "Sign in
   with <name>". onStart() returns a promise of an error line or null (it sends the browser to the relay); a relay
   that cannot be reached shows a banner above the card and the button turns to "Try again". Returns the .door
   element. Text only through textContent. */
UI.doorRelay=o=>{o=o||{};const name=String(o.name||'the relay');const [g,inner]=shell(o.title||'Sign in',null);
 const down=el('div','banner error door-notice');down.setAttribute('role','alert');down.hidden=true;
 const downText=el('div','grow'),downHead=el('strong','',''),downLine=el('p','','');downText.append(downHead,downLine);down.append(downText);
 const fail=line=>{line=line||'';const off=/cannot be reached/.test(line);down.hidden=!line;downHead.hidden=!off;downHead.textContent=off?name+' cannot be reached':'';
  downLine.textContent=off?'Your workspace is fine. Sign-in works again when it is back.':line};
 if(o.notice)fail(String(o.notice));
 const card=el('form','door-card'),lead=el('p','door-center','Your account is kept on '+name+'. You come back here after you sign in.');
 const go=el('button','btn primary lg');go.type='submit';
 const label=t=>{go.textContent='';if(typeof window.icon==='function'){const ic=document.createElement('template');ic.innerHTML=window.icon('share',16);go.append(ic.content)}go.append(t)};
 label(o.notice&&/cannot be reached/.test(String(o.notice))?'Try again':'Sign in with '+name);
 card.append(lead,go,el('p','meta door-center','This device then stays signed in for 30 days.'));
 inner.append(down,card);
 card.addEventListener('submit',async e=>{e.preventDefault();if(go.disabled)return;
  go.disabled=true;go.setAttribute('aria-busy','true');let why=null;try{why=o.onStart?await o.onStart():null}catch(_){why='That did not work. Try again.'}
  go.disabled=false;go.removeAttribute('aria-busy');if(why){fail(why);label('Try again')}});
 setTimeout(()=>go.focus(),0);return g};
UI.doorSetup=o=>{o=o||{};const [g,inner]=shell(o.title||'Set up your sign-in',o.text||'It takes two minutes. You need your phone with an authenticator app.');
 const bar=n=>{const b=el('div','progress-steps door-bar');b.setAttribute('role','img');b.setAttribute('aria-label','Step '+n+' of 3');for(let i=1;i<=3;i++){const s=el('span',i<=n?'done':'');b.append(s)}return b};
 const acct=el('form','door-card'),nm=input('text','name','name'),pw=input('password','new-password','password'),e1=failLine(),go1=el('button','btn primary','Continue');go1.type='submit';
 nm.value=o.name||'';nm.maxLength=40;if(o.nameFixed)nm.readOnly=true;
 acct.append(bar(1),field('Your name',nm),field('Choose a password',pw,'At least 12 characters. A few words that belong together only for you work well.'),e1,go1);
 const app=el('form','door-card'),qr=el('div','door-auth'),key=el('span','door-key'),cd=codeInput(),e2=failLine(),go2=el('button','btn primary','Continue');go2.type='submit';
 const keyLine=el('p','meta door-center');keyLine.append('Cannot scan it? Type this key into the app:',el('br'),key);
 app.append(bar(2),el('p','','Scan this with your authenticator app. Then type the code the app shows.'),qr,keyLine,field('6-digit code',cd),e2,go2);
 const done=el('form','door-card'),list=el('ol','door-codes'),row=el('div','row door-center-row'),copy=el('button','btn outline sm','Copy'),dl=el('a','btn outline sm','Download'),ok=el('button','btn primary','I saved them');
 copy.type='button';ok.type='submit';list.setAttribute('aria-label','Recovery codes');dl.download='recovery-codes.txt';row.append(copy,dl);
 const saved=el('p','',''),strong=el('strong','','Save these recovery codes.');saved.append(strong,' Each one works once if you lose your phone.');
 done.append(bar(3),saved,list,row,ok);
 const show=(f,focus)=>{[acct,app,done].forEach(x=>{x.hidden=x!==f});setTimeout(()=>focus&&focus.focus(),0)};
 const toApp=a=>{qr.textContent='';const svg=window.OrchQR&&window.OrchQR.svg(a.otpauth,{label:'QR code for your authenticator app'});if(svg)qr.append(svg);key.textContent=String(a.key||'').replace(/(.{4})/g,'$1 ').trim();show(app,cd)};
 inner.append(acct,app,done);
 busyForm(acct,go1,'Continue',async()=>{const n=nm.value.trim();if(!n){nm.focus();return null}if(!pw.value){pw.focus();return null}
  let r=null;try{r=o.onAccount?await o.onAccount(n,pw.value):null}catch(_){r='That did not work. Try again.'}
  if(!r||typeof r==='string'){say(e1,r||'That did not work. Try again.',pw);return r}pw.value='';toApp(r);return null});
 busyForm(app,go2,'Continue',async()=>{const v=cd.value.replace(/\s/g,'');if(!v){cd.focus();return null}
  let r=null;try{r=o.onCode?await o.onCode(v):null}catch(_){r='That did not work. Try again.'}
  if(!r||typeof r==='string'){say(e2,r||'That did not work. Try again.',cd);return r}
  const codes=r.recovery||[];list.textContent='';codes.forEach(c=>list.append(el('li','',c)));
  const text='Recovery codes for '+(o.workspace||'orch')+'\n'+codes.join('\n')+'\n';
  dl.href='data:text/plain;charset=utf-8,'+encodeURIComponent(text);
  copy.onclick=async()=>{try{await navigator.clipboard.writeText(text);copy.textContent='Copied'}catch(_){copy.textContent='Select and copy them'}};
  show(done,ok);return null});
 done.addEventListener('submit',e=>{e.preventDefault();if(o.onDone)o.onDone()});
 if(o.app)toApp(o.app);else show(acct,nm.value?pw:nm);
 return g};
/* A helper's own subagent as one small card in the Chat (ORCH-3564, FERN-50 variant A). UI.subagent(c, o) -> <article
   class="subagent" data-state=running|done|failed|stopped>. c: {name, engine, state, at, end?, since?, teaser, text, tech?}
   (orch_dashboard/notices.py). Head: status icon (spinning while it runs), name, engine chip, "Running · 2:58" (a live timer
   from c.since) / "Finished · 10:44 · 6 min" / "Stopped with an error · 10:46"; a thin moving line while it runs; a
   two-line teaser; Show more opens the report (o.md renders it, else plain text) with Copy report, Ask a follow-up
   (o.onAsk) and the ids in one plain line. o.time formats a time; o.key keeps the card's open state and gives the short
   pulse when the same card turns from running to finished. Text only (textContent), the report through o.md. */
const SUB_WORD={running:'Running',done:'Finished',failed:'Stopped with an error',stopped:'Stopped'};
const SUB_ICON={running:'working',done:'done',failed:'needs',stopped:'todo'};
const SUB_TECH=[['task','Task'],['tool','Tool call'],['file','Report file'],['note','Note']];
const subSeen=new Map(),subOpen=new Set();let subTimer=0,subIdle=0;
const subSec=at=>{const t=Date.parse(at||'');return Number.isFinite(t)?t:NaN};
UI.subagentClock=s=>{s=Math.max(0,Math.floor(s));const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=String(s%60).padStart(2,'0');return h?h+':'+String(m).padStart(2,'0')+':'+x:m+':'+x};
UI.subagentLong=s=>{const m=Math.max(0,Math.round(s/60));return m<1?'under a minute':m<60?m+' min':Math.floor(m/60)+' h'+(m%60?' '+m%60+' min':'')};
const subTick=()=>{const live=document.querySelectorAll('.subagent [data-since]');if(!live.length){if(++subIdle>10){clearInterval(subTimer);subTimer=0;subIdle=0}return}subIdle=0;
 live.forEach(n=>{const t=subSec(n.dataset.since);if(Number.isFinite(t))n.textContent=UI.subagentClock((Date.now()-t)/1000)})};
UI.subagent=(c,o)=>{c=c||{};o=o||{};const state=SUB_WORD[c.state]?c.state:'done',key=o.key||'';
 const card=el('article','subagent');card.dataset.state=state;if(key)card.dataset.key=key;
 const head=el('div','subagent-head'),ico=el('span','subagent-ico');ico.append(UI.statusIcon(SUB_ICON[state]));
 const ttl=el('div','subagent-ttl'),name=el('b','subagent-name',c.name||'A helper');ttl.append(name);
 if(c.engine)ttl.append(el('span','chip subagent-engine',c.engine));
 const sub=el('div','subagent-sub meta');sub.append(document.createTextNode(SUB_WORD[state]));
 const fmt=typeof o.time==='function'?o.time:(x=>x||'');
 if(state==='running'){const since=c.since||c.at,t=subSec(since);if(Number.isFinite(t)){sub.append(document.createTextNode(' · '));
  const clock=el('span','subagent-clock',UI.subagentClock((Date.now()-t)/1000));clock.dataset.since=since;clock.setAttribute('aria-hidden','true');sub.append(clock);
  if(!subTimer&&typeof setInterval==='function')subTimer=setInterval(subTick,1000)}}
 else{const end=c.end||c.at;if(fmt(end))sub.append(document.createTextNode(' · '+fmt(end)));
  const a=subSec(c.at),b=subSec(c.end);if(state==='done'&&Number.isFinite(a)&&Number.isFinite(b)&&b>a)sub.append(document.createTextNode(' · '+UI.subagentLong((b-a)/1000)))}
 ttl.append(sub);head.append(ico,ttl);card.append(head);
 const report=String(c.text||''),hasBody=!!(report||c.tech);
 if(state==='running'){const line=el('div','progress indeterminate subagent-line');line.setAttribute('aria-hidden','true');line.append(el('span'));card.append(line)}
 if(c.teaser)card.append(el('p','subagent-teaser',c.teaser));
 if(hasBody){const body=el('div','subagent-body');body.id='subagent-'+(key||Math.random().toString(36).slice(2)).replace(/[^\w-]/g,'_');
  const more=el('button','btn ghost xs subagent-more');more.type='button';more.setAttribute('aria-controls',body.id);
  const set=open=>{card.classList.toggle('open',open);body.hidden=!open;more.setAttribute('aria-expanded',String(open));more.textContent=open?'Show less':'Show more';
   if(key){if(open)subOpen.add(key);else subOpen.delete(key)}};
  more.addEventListener('click',()=>set(!card.classList.contains('open')));head.append(more);
  if(report){const r=el('div','subagent-report');const md=typeof o.md==='function'?o.md(report):null;if(md)r.append(md);else r.append(el('p','',report));body.append(r)}
  const foot=el('div','subagent-foot');
  if(report){const cp=el('button','btn xs','Copy report');cp.type='button';cp.addEventListener('click',async()=>{const ok=UI.copyText?await UI.copyText(report):false;cp.textContent=ok===false?'Select and copy it':'Copied'});foot.append(cp)}
  if(typeof o.onAsk==='function'){const ask=el('button','btn xs','Ask a follow-up');ask.type='button';ask.addEventListener('click',()=>o.onAsk(c));foot.append(ask)}
  if(foot.childNodes.length)body.append(foot);
  const tech=SUB_TECH.filter(([k])=>c.tech&&c.tech[k]).map(([k,w])=>w+': '+c.tech[k]);
  if(tech.length){const p=el('p','subagent-tech meta');tech.forEach(t=>p.append(el('span','',t)));body.append(p)}
  card.append(body);set(!!(key&&subOpen.has(key)))}
 if(key){const was=subSeen.get(key);if(was==='running'&&state!=='running')card.classList.add('subagent-just');subSeen.set(key,state);if(subSeen.size>200)subSeen.delete(subSeen.keys().next().value)}
 return card};
/* Search palette (ORCH-3699, owner picked A on 11 Dec): one window from the menu's Search row or Ctrl/Cmd K on any page.
   o.items(q) -> [{head, rows:[{id, label, icon, key, hint, href, run}]}]: the groups for what is typed so far, drawn as one
   list (role listbox on the field, aria-activedescendant); arrows choose, Enter opens (href) or runs (run), Esc or the
   esc button close it. o.placeholder, o.label, o.foot (one quiet line under the list), o.none(q) (words when nothing
   matches). Returns {open(), close(), toggle(), redraw(), el}; the window is made on the first open. */
UI.palette=o=>{let d=null,input=null,list=null,at=0,rows=[];const api={el:null};
 const icon=(name)=>{if(!name||typeof window.icon!=='function')return null;const t=document.createElement('template');t.innerHTML=window.icon(name,16);return t.content};
 const mark=()=>{rows.forEach((r,i)=>{r.node.setAttribute('aria-selected',String(i===at));r.node.classList.toggle('is-on',i===at)});const on=rows[at];if(on){input.setAttribute('aria-activedescendant',on.node.id);on.node.scrollIntoView?.({block:'nearest'})}else input.removeAttribute('aria-activedescendant')};
 const choose=i=>{const r=rows[i];if(!r)return;const row=r.row;Promise.resolve(d.close()).then(()=>{if(row.href)location.href=row.href;else if(typeof row.run==='function')row.run()})};
 api.redraw=()=>{if(!d)return;const q=input.value.trim();let groups=[];try{groups=(o.items?o.items(q):[])||[]}catch(e){groups=[]}
  rows=[];list.textContent='';let n=0;
  groups.filter(g=>g&&Array.isArray(g.rows)&&g.rows.length).forEach((g,gi)=>{const head=el('p','palette-head',g.head||'');head.id='palette-h'+gi;head.setAttribute('role','presentation');const box=el('div','palette-group');box.setAttribute('role','group');box.setAttribute('aria-labelledby',head.id);
   g.rows.forEach(row=>{const it=el('div','palette-row');it.id='palette-r'+(n++);it.setAttribute('role','option');if(row.id)it.dataset.key='palette-'+row.id;const ic=icon(row.icon);if(ic){const w=el('span','palette-ic');w.setAttribute('aria-hidden','true');w.append(ic);it.append(w)}
    const name=el('span','palette-name');if(row.key)name.append(el('span','palette-key',row.key),' ');name.append(row.label||'');it.append(name);if(row.hint)it.append(el('span','palette-hint',row.hint));
    const i=rows.length;it.addEventListener('mousemove',()=>{if(at!==i){at=i;mark()}});it.addEventListener('click',()=>choose(i));rows.push({row,node:it});box.append(it)});
   list.append(head,box)});
  if(!rows.length){const none=el('p','palette-none meta',o.none?o.none(q):'Nothing found.');none.setAttribute('role','status');list.append(none)}
  at=Math.min(at,Math.max(0,rows.length-1));input.setAttribute('aria-expanded',String(!!rows.length));mark()};
 const make=()=>{d=el('dialog','dialog palette ui-bottom-close');d.setAttribute('aria-label',o.label||'Search');
  const top=el('div','palette-top'),ic=icon('search');if(ic){const w=el('span','palette-ic');w.setAttribute('aria-hidden','true');w.append(ic);top.append(w)}
  input=el('input','palette-q');input.type='text';input.setAttribute('role','combobox');input.setAttribute('aria-autocomplete','list');input.setAttribute('aria-controls','palette-list');input.setAttribute('aria-label',o.label||'Search');input.placeholder=o.placeholder||'Search';input.autocomplete='off';input.spellcheck=false;
  const esc=el('button','palette-esc');esc.type='button';esc.setAttribute('aria-label','Close');esc.append(el('kbd','','esc'));esc.onclick=()=>d.close();top.append(input,esc);
  list=el('div','palette-list');list.id='palette-list';list.setAttribute('role','listbox');list.setAttribute('aria-label',o.label||'Search');
  d.append(top,list);if(o.foot)d.append(el('p','palette-foot meta',o.foot));
  input.addEventListener('input',()=>{at=0;api.redraw()});
  input.addEventListener('keydown',e=>{if(e.isComposing)return;const k=e.key;if(k==='ArrowDown'||k==='ArrowUp'){e.preventDefault();if(rows.length){at=(at+(k==='ArrowDown'?1:-1)+rows.length)%rows.length;mark()}}else if(k==='Enter'){e.preventDefault();choose(at)}});
  document.body.append(d);api.el=d};
 api.open=()=>{if(!d)make();if(d.open){input.focus();input.select();return}input.value='';at=0;api.redraw();d.showModal();input.focus()};
 api.close=()=>d&&d.open?d.close():undefined;
 api.toggle=()=>d&&d.open?api.close():api.open();
 return api};
/* Pictures and files in a chat message (ORCH-3603; the owner picked draft A on ORCH-3413): pictures sit in the bubble
   in their own shape, as on the phone; a click opens them large with Previous and Next (UI.reviewViewer). One picture
   is up to 240 px wide, two stand side by side, from three on they are a grid of square tiles (nine shown; the ninth
   says how many more). Every picture has a height cap. Any other file is one row: an icon, its name and its size.
   UI.msgMedia(items, o) -> <div class="msg-media"> or null. items: [{name, src, picture, size (bytes or words), href,
   alt}]; a picture needs src. o.grid: square tiles whatever the count (a list of a chat's media). o.scope: a page that repaints in place opens pictures with one click handler of its
   own (UI.msgMediaOpen) and passes true; without it a click opens this message's pictures. Text only by textContent.
   UI.msgMediaOpen(button, scope, o): opens every picture in scope (a whole chat), in order, at the one clicked.
   Gallery: Chat media. */
const MEDIA_SHOWN=9;
UI.sizeWords=n=>typeof n!=='number'||!isFinite(n)||n<0?'':n<1024?n+' B':Math.round(n/1024)<1024?Math.max(1,Math.round(n/1024))+' KB':(n/1048576).toFixed(1)+' MB';
UI.msgMediaOpen=(button,scope,o)=>{o=o||{};if(!button||!UI.reviewViewer)return null;const all=[...((scope||button.parentNode).querySelectorAll('.msg-pic'))];
 const i=Math.max(0,all.indexOf(button));return UI.reviewViewer(all.map(b=>{const im=b.querySelector('img'),src=im?im.getAttribute('src'):'';return {label:b.dataset.name||'',src,open:src,preview:{type:'img',alt:im?im.alt:''}}}),i,{title:o.title||'Pictures in this chat',opener:button})};
UI.msgMedia=(items,o)=>{o=o||{};items=(items||[]).filter(x=>x&&typeof x.name==='string'&&x.name);if(!items.length)return null;
 const pics=items.filter(x=>x.picture&&x.src),files=items.filter(x=>!(x.picture&&x.src)),box=el('div','msg-media');
 if(pics.length){const n=pics.length,g=el('div','msg-pics'+(n>=3||o.grid?' grid':''));g.dataset.count=String(o.grid?3:Math.min(n,3));
  pics.forEach((p,i)=>{const b=el('button','msg-pic'),more=i===MEDIA_SHOWN-1&&n>MEDIA_SHOWN?n-MEDIA_SHOWN:0;b.type='button';b.title=p.name;b.dataset.name=p.name;
   b.setAttribute('aria-label','Open '+p.name+' large'+(more?' ('+more+' more pictures)':''));if(i>=MEDIA_SHOWN)b.hidden=true;/* still in the viewer's row */
   const im=el('img');im.src=p.src;im.alt=p.alt||p.name;im.loading='lazy';im.decoding='async';b.append(im);
   if(more){const m=el('span','msg-pic-more','+'+more);m.setAttribute('aria-hidden','true');b.append(m)}
   if(!o.scope)b.onclick=()=>UI.msgMediaOpen(b,box,{title:'Pictures in this message'});g.append(b)});box.append(g)}
 if(files.length){const list=el('div','msg-files');files.forEach(f=>{const a=el(f.href?'a':'span','file-chip msg-file');
   if(f.href){a.href=f.href;a.setAttribute('download',String(f.name).split('/').pop())}
   const ic=el('span','msg-file-ic');ic.setAttribute('aria-hidden','true');if(window.icon)ic.innerHTML=window.icon(f.picture?'image':'file',18);
   const words=el('span','msg-file-words'),size=typeof f.size==='number'?UI.sizeWords(f.size):String(f.size||'');
   words.append(el('span','msg-file-name',f.name));if(size)words.append(el('span','meta',size));a.append(ic,words);list.append(a)});box.append(list)}
 return box};
/* Pane split (ORCH-4227, Spaces Chat tab, owner approved draft D2): panes side by side with a line between each two.
   UI.paneSplit({panes:[{el, head?, label}], sizes:[n..], label, onResize(sizes), onMove(from, to)}) -> {el, sizes()}.
   Each pane is a <section class="pane"> with its head (the host's own row: picker, Chat | Terminal, Close) and its
   body; the line (.pane-divider, role=separator) moves by drag, by the arrow keys (5 % a press, Home / End to the
   least and most) and goes back to equal sides on a double click; each side keeps at least PANE_MIN of the two.
   A side moves by its top: drag .pane-grip onto another pane (onMove). How many fit: UI.paneSplit.most(width):
   1 under 1000 px (a phone, a tablet or half a window: beside the menu two panes get about 270 px each, too narrow
   for a pane's head, ORCH-5707), 2 on a laptop, 3 from 1600 px. Pure helpers for tests: resize, equal. */
const PANE_MIN=0.2,PANE_STEP=0.05;
const paneShares=z=>{const s=z.reduce((a,b)=>a+b,0)||1;return z.map(v=>v/s)};
const paneResize=(sizes,i,share)=>{const z=paneShares(sizes),pair=z[i]+z[i+1],lo=pair*PANE_MIN;let a=Math.min(Math.max(share,lo),pair-lo);
 const out=z.slice();out[i]=a;out[i+1]=pair-a;return out};
UI.paneSplit=o=>{o=o||{};const panes=(o.panes||[]).filter(p=>p&&p.el);let sizes=(o.sizes||[]).slice(0,panes.length);
 while(sizes.length<panes.length)sizes.push(1);sizes=paneShares(sizes.map(v=>Number(v)>0?Number(v):1));
 const root=el('div','pane-area');root.setAttribute('role','group');root.setAttribute('aria-label',o.label||'Panes');
 const cols=()=>root.style.setProperty('--pane-cols',sizes.map(v=>'minmax(0,'+(v*100).toFixed(2)+'fr)').join(' var(--pane-line) '));
 const told=()=>{if(o.onResize)o.onResize(sizes.slice())};
 const lines=[],sayNow=()=>lines.forEach((d,i)=>{const pair=sizes[i]+sizes[i+1];d.setAttribute('aria-valuenow',String(Math.round(sizes[i]/pair*100)))});
 const set=(i,share,tell)=>{sizes=paneResize(sizes,i,share);cols();sayNow();if(tell)told()};
 let dragFrom=-1;
 panes.forEach((p,i)=>{
  if(i){const d=el('div','pane-divider');d.tabIndex=0;d.setAttribute('role','separator');d.setAttribute('aria-orientation','vertical');
   d.setAttribute('aria-label','Make the sides wider or narrower');d.setAttribute('aria-valuemin',String(PANE_MIN*100));d.setAttribute('aria-valuemax',String(100-PANE_MIN*100));
   d.dataset.line=String(i-1);d.title='Drag to make the sides wider or narrower. Double click: the same width.';const k=i-1;
   d.addEventListener('pointerdown',e=>{if(e.button!==0)return;e.preventDefault();const a=root.children[2*k],b=root.children[2*k+2];if(!a||!b)return;
    const ra=a.getBoundingClientRect(),rb=b.getBoundingClientRect(),w=rb.right-ra.left,pair=sizes[k]+sizes[k+1];d.dataset.drag='';d.setPointerCapture?.(e.pointerId);
    const move=ev=>{if(w>0)set(k,(ev.clientX-ra.left)/w*pair,false)},up=()=>{delete d.dataset.drag;d.removeEventListener('pointermove',move);d.removeEventListener('pointerup',up);d.removeEventListener('pointercancel',up);told()};
    d.addEventListener('pointermove',move);d.addEventListener('pointerup',up);d.addEventListener('pointercancel',up)});
   d.addEventListener('keydown',e=>{const pair=sizes[k]+sizes[k+1],key=e.key;let to=null;
    if(key==='ArrowLeft')to=sizes[k]-PANE_STEP*pair;else if(key==='ArrowRight')to=sizes[k]+PANE_STEP*pair;else if(key==='Home')to=0;else if(key==='End')to=pair;
    if(to==null)return;e.preventDefault();set(k,to,true)});
   d.addEventListener('dblclick',()=>set(k,(sizes[k]+sizes[k+1])/2,true));
   lines.push(d);root.append(d)}
  const sec=el('section','pane');sec.dataset.pane=String(i);sec.setAttribute('aria-label',p.label||('Pane '+(i+1)));
  if(p.head){const grip=el('span','pane-grip');grip.setAttribute('aria-hidden','true');grip.title='Drag this side to another place';
   if(o.onMove&&panes.length>1){grip.draggable=true;grip.addEventListener('dragstart',e=>{dragFrom=i;sec.dataset.moving='';e.dataTransfer?.setData('text/x-orch-pane',String(i));if(e.dataTransfer)e.dataTransfer.effectAllowed='move'});
    grip.addEventListener('dragend',()=>{dragFrom=-1;delete sec.dataset.moving;root.querySelectorAll('[data-drop-here]').forEach(x=>delete x.dataset.dropHere)})}
   const head=el('div','pane-h');head.append(grip,p.head);sec.append(head)}
  sec.append(p.el);
  if(o.onMove){sec.addEventListener('dragover',e=>{if(dragFrom<0||dragFrom===i)return;e.preventDefault();sec.dataset.dropHere=''});
   sec.addEventListener('dragleave',e=>{if(!sec.contains(e.relatedTarget))delete sec.dataset.dropHere});
   sec.addEventListener('drop',e=>{if(dragFrom<0||dragFrom===i)return;e.preventDefault();delete sec.dataset.dropHere;const from=dragFrom;dragFrom=-1;o.onMove(from,i)})}
  root.append(sec)});
 root.dataset.n=String(panes.length);cols();sayNow();
 return {el:root,sizes:()=>sizes.slice()}};
UI.paneSplit.most=w=>w<1000?1:w>=1600?3:2;
UI.paneSplit.resize=paneResize;
UI.paneSplit.equal=n=>Array.from({length:n},()=>1/n);
UI.paneSplit.MIN=PANE_MIN;
})();
