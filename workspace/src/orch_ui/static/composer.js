/* Shared attachment composer: write, paste screenshots, pick or drop files, send.
   Without options it is the gallery/mockup demo (FileReader progress, demo status lines). A real page passes its own
   limits and an onSend that returns a promise of {ok, text}: the draft and the files stay when sending fails, and the
   status line shows the page's own words (ORCH-238, the ticket page). {ok:false, dropFiles:true} keeps only the text
   (the files already landed, a second send must not add them again).
   voice:true adds a Record button (ORCH-422): the recording lands as a file in the tray (voice-note-HHMM.webm/ogg/m4a);
   its words go into the text box only when the browser can turn speech into text on this computer (never a server),
   else the sound file alone. Hidden where the browser cannot record. send:false hides the send button and the
   limits line: the page's own buttons send (the Review comment sheet).
   layout:'row' is draft D's message box (ORCH-695): the tray of previews above one row of Attach (a clip), the words
   and Send; the limits go into the hint. enterSends: Enter sends, Shift+Enter is a new line. fieldAttrs / sendAttrs:
   extra attributes on the text field and the Send button (a page's own hooks and test keys).
   layout:'box' is the Chat message box (ORCH-2171, option A of lane chat-messenger): one framed box with the words on
   top (it grows as you type), the added files inside it, and one line under them with Attach (clip and word) on the
   left and the hint ("Enter to send") and Send on the right. Send is dimmed while there is nothing to send.
   lead (box only): nodes put first in the line under the words (the Chat's + menu, ORCH-4585).
   attach:false (box and row) leaves Attach out: a chat that takes no files (a group, another workspace).
   draftKey (ORCH-4802): the words stay in this tab (sessionStorage) through another page and a reload, until they are
   sent; name the thing they belong to ('drop:<ticket>', 'chat:<thread>'). Files are not kept. draftFill: options.draft
   is only a first filling, the kept words win over it. Words refused as a password or key are never kept. dropDraft()
   forgets them (a page that sends with its own buttons).
   onStop (ORCH-6911): a chat with a helper. While the page says it writes (the returned writing(true)), a Stop button
   stands in place of Send in an empty box; with words or files in it Send is back in its place and Stop stands beside
   it, so what is typed can always be sent. Stop calls onStop(), a promise of {ok, text}; the words and files stay.
   optimistic:true (ORCH-3929): Send empties the box at once and the words and files go back only when sending fails;
   the line under the box says Sending… then Sent, or nothing with sendingText:'' (a chat that shows the message itself
   in its thread while it goes out). */
(()=>{'use strict';window.UI=window.UI||{};
const DEMO_EXT=['png','jpg','jpeg','webp','pdf','txt','md','csv','docx','xlsx'];
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const mb=n=>Math.round(n/1048576);
const size=n=>n<1048576?Math.max(1,Math.round(n/1024))+' KB':(n/1048576).toFixed(1)+' MB';
/* A long text as the markdown file Send hands on (longText): UTF-8, as a data URL like a picked file. */
UI.composerLongFile=(text,now=new Date())=>{const bytes=new TextEncoder().encode(String(text));let bin='';for(let i=0;i<bytes.length;i+=32768)bin+=String.fromCharCode.apply(null,bytes.subarray(i,i+32768));
const two=n=>String(n).padStart(2,'0'),day=now.getFullYear()+'-'+two(now.getMonth()+1)+'-'+two(now.getDate());
return{name:'message-'+day+'.md',size:bytes.length,type:'text/markdown',url:'data:text/markdown;base64,'+btoa(bin)}};
UI.composer=(root,options={})=>{
const anyType=options.accept==='*',refuse=(options.refuse||[]).map(e=>String(e).toLowerCase()),ext=anyType?[]:(options.accept||DEMO_EXT).map(e=>String(e).toLowerCase()),acceptAttr=anyType?'':` accept="${ext.map(e=>'.'+e).join(',')}"`,maxFiles=options.maxFiles||10,maxBytes=options.maxBytes||100*1024*1024;
/* longText:n (ORCH-4280): a box that takes files never cuts a long paste: over n characters Send hands the whole text
   on as a markdown file (message-<day>.md) with the other files and no words, as New ticket keeps a long text
   (note.md); maxLength is then not used, and the sent message names the file (ticketTalkText). */
const longAt=options.longText>0&&options.attach!==false?options.longText:0;
const interrupt=options.interrupt!==false,maxLength=longAt?0:options.maxLength||0;
const hint=options.hint!=null?`<p class="meta">${esc(options.hint)}</p>`:'<p class="meta">Read after the current operation · Cmd/Ctrl+V to paste screenshots.<br>Images (PNG, JPG, WebP), PDF, TXT, MD, CSV, DOCX, XLSX. Local demo uploads.</p>';
const row=options.layout==='row',attrs=o=>Object.entries(o||{}).map(([k,v])=>` ${esc(k)}="${esc(v)}"`).join('');
const sendBtn=`<button class="btn ${options.sendStyle==='outline'?'outline':'primary'} sm" type="submit"${attrs(options.sendAttrs)}>${esc(options.sendLabel||'Queue instruction')}</button>`;
const stopBtn=options.onStop?`<button class="btn outline sm" type="button" data-composer-stop data-key="composer-stop" hidden title="Stop your helper. Enter still sends what you typed."></button>`:'';
const fieldHTML=`<textarea id="${esc(root.id)}-message" rows="${row?1:2}"${maxLength?` maxlength="${maxLength}"`:''} placeholder="${esc(options.placeholder||'Write an instruction, paste a screenshot, or drop files…')}"${attrs(options.fieldAttrs)}></textarea>`;
const pickHTML=`<input type="file" multiple hidden${acceptAttr}>`;
root.classList.add('attachment-composer');root.classList.toggle('composer-row',row);
const box=options.layout==='box';root.classList.toggle('composer-box',box);
if(box)root.innerHTML=`<form><label class="sr-only" for="${esc(root.id)}-message">${esc(options.label||'Message')}</label>${fieldHTML.replace('<textarea ','<textarea class="composer-field" ')}<div class="staged-files" role="group" aria-label="Added, not sent yet"></div><p class="attachment-error" role="alert"></p><div class="composer-foot">${options.attach===false?'':`<button class="btn ghost sm" type="button" data-attach>${window.icon?window.icon('clip',16):''}${esc(options.attachLabel||'Attach')}</button>${pickHTML}`}<span data-voice-slot hidden></span><span class="grow"></span>${options.hint?`<span class="meta composer-keys">${esc(options.hint)}</span>`:''}${stopBtn}${options.send===false?'':sendBtn}</div><p class="meta" data-delivery role="status"></p></form>`;
else if(row)root.innerHTML=`<form><label class="sr-only" for="${esc(root.id)}-message">${esc(options.label||'Instruction for Helper')}</label><div class="staged-files" role="group" aria-label="Added, not sent yet"></div><div class="composer-line">${options.attach===false?'':`<button class="btn ghost icon sm" type="button" data-attach aria-label="${esc(options.attachLabel||'Attach files')}" title="${esc(options.attachLabel||'Attach files')}">${window.icon?window.icon('clip',16):'+'}</button>${pickHTML}`}${fieldHTML}<span data-voice-slot hidden></span>${stopBtn}${options.send===false?'':sendBtn}</div><p class="attachment-error" role="alert"></p>${options.hint!=null?`<p class="meta composer-hint">${esc(options.hint)}</p>`:''}<p class="meta" data-delivery role="status"></p></form>`;
else root.innerHTML=`<form><label class="sr-only" for="${esc(root.id)}-message">${esc(options.label||'Instruction for Helper')}</label><textarea id="${esc(root.id)}-message" rows="2"${maxLength?` maxlength="${maxLength}"`:''} placeholder="${esc(options.placeholder||'Write an instruction, paste a screenshot, or drop files…')}"></textarea><div class="staged-files"></div><p class="attachment-error" role="alert"></p><div class="composer-actions"><button class="btn sm" type="button" data-attach>${esc(options.attachLabel||'Attach')}</button><input type="file" multiple hidden${acceptAttr}><span data-voice-slot hidden></span>${options.send===false?'':`<span class="meta">${maxFiles} files · ${mb(maxBytes)} MB each</span><button class="btn ${options.sendStyle==='outline'?'outline':'primary'} sm" type="submit">${esc(options.sendLabel||'Queue instruction')}</button>`}${interrupt?'<button class="btn sm" type="button" data-interrupt>Interrupt now</button>':''}</div>${hint}<p class="meta" data-delivery role="status"></p></form>`;
/* lead (box only, ORCH-4585): nodes put first in the line under the words, before Attach (the Chat's + menu) */
if(box&&options.lead){const foot=root.querySelector('.composer-foot');if(foot)foot.prepend(...[].concat(options.lead).filter(Boolean))}
const field=root.querySelector('textarea'),input=root.querySelector('input'),list=root.querySelector('.staged-files'),error=root.querySelector('[role=alert]'),delivery=root.querySelector('[data-delivery]'),submit=root.querySelector('[type=submit]');let files=[],busy=false,sentTimer=0;/* row: an empty box is as high as its hint. Chrome does it by itself, Safari grows only with typed words and cut a hint of two lines in half (ORCH-6537) */const hintFits=()=>{if(!row)return;field.style.minHeight='';if(!field.value&&field.scrollHeight>field.clientHeight)field.style.minHeight=Math.min(field.scrollHeight+parseFloat(getComputedStyle(field).paddingBottom)+field.offsetHeight-field.clientHeight,200)+'px'};if(row&&typeof ResizeObserver==='function')new ResizeObserver(hintFits).observe(field);
/* box: Send is dimmed (not off) while there is nothing to send; the box grows with the words */const ready=()=>{hintFits();sendDraw();if(!box)return;if(submit)submit.dataset.state=busy?'sending':field.value.trim()||files.length?'ready':'empty';field.style.height='auto';field.style.height=Math.min(field.scrollHeight,200)+'px'};
const draftAt=options.draftKey?'orch.draft.'+options.draftKey:'';let secret=false;
const keep=v=>{if(!v)secret=false;if(!draftAt)return;try{if(v.trim()&&!secret)sessionStorage.setItem(draftAt,v);else sessionStorage.removeItem(draftAt)}catch{}};
const flying=UI.composerSending||(UI.composerSending=new Set());
const kept=()=>{if(!draftAt||flying.has(draftAt))return '';try{return sessionStorage.getItem(draftAt)||''}catch{return ''}};
const onDraft=v=>{keep(v);options.onDraft?.(v)};
const refused=r=>{if(r&&(r.keepKey||/password|token|\bkey\b|secret/i.test(r.text||''))){secret=true;keep(field.value)}};
field.value=(options.draftFill&&kept())||options.draft||kept();if(field.value&&field.value!==(options.draft||''))options.onDraft?.(field.value);/* ORCH-1663: near the most it takes, the box says how many characters are left (with the file limits), only then */const hintEl=root.querySelector('.composer-hint'),hintWords=hintEl?hintEl.textContent:'';const nearLimit=()=>{if(!maxLength)return;const left=maxLength-field.value.length,on=left<=Math.max(50,Math.round(maxLength/10));root.toggleAttribute('data-near-limit',on);if(hintEl)hintEl.textContent=on?[hintWords,(left===1?'1 character':Math.max(0,left)+' characters')+' left'].filter(Boolean).join(' · '):hintWords};field.oninput=()=>{onDraft(field.value);nearLimit();ready()};nearLimit();
/* the kind of a file in plain words with its icon, as draft D's message box shows it ("Picture · 212 KB", ORCH-1616) */
function kindOf(f){const t=String(f.type||''),e=String(f.name||'').split('.').pop().toLowerCase();
if(t.startsWith('image/'))return{word:'Picture',icon:'image'};if(['csv','xlsx','xls','tsv'].includes(e))return{word:'Table',icon:'table'};
if(t.startsWith('audio/')||['webm','ogg','m4a','mp3','wav'].includes(e))return{word:'Voice note',icon:'wave'};if(e==='pdf')return{word:'PDF',icon:'page'};
if(['md','txt','log','docx'].includes(e))return{word:'Text',icon:'text'};return{word:'File',icon:'file'}}
function draw(){ready();list.replaceChildren();files.forEach(f=>{const tile=document.createElement('div');tile.className='attachment-tile';if(f.url&&String(f.type).startsWith('image/')){const img=new Image();img.src=f.url;img.alt=f.name;tile.append(img)}else if(row||box){const kind=document.createElement('span');kind.className='attachment-kind';kind.setAttribute('aria-hidden','true');kind.innerHTML=window.icon?window.icon(kindOf(f).icon,16):'';tile.append(kind)}const label=document.createElement('span');label.className='attachment-name';label.textContent=f.name;tile.append(label);const progress=document.createElement('progress');progress.max=100;progress.value=f.progress;progress.setAttribute('aria-label','Upload '+f.name);tile.append(progress);const text=document.createElement('small');text.textContent=f.failed?size(f.size)+' · Could not read file.':f.progress===100?(row||box?kindOf(f).word+' · '+size(f.size):size(f.size)+' · Ready to attach'):size(f.size)+` · Uploading ${f.progress}%`;tile.append(text);if(f.failed){const retry=document.createElement('button');retry.type='button';retry.textContent='Try again';retry.onclick=()=>read(f);tile.append(retry)}const remove=document.createElement('button');remove.type='button';remove.className='btn ghost icon attachment-remove';remove.innerHTML=window.icon?window.icon('x',16):'×';remove.title='Remove';remove.setAttribute('aria-label','Remove '+f.name);remove.onclick=()=>{f.reader?.abort();files=files.filter(x=>x!==f);draw()};tile.append(remove);list.append(tile)});if(submit)submit.disabled=busy||files.some(f=>f.progress<100||f.failed);options.onFiles?.(files)}
function read(f){f.failed=false;f.progress=0;const r=f.reader=new FileReader();r.onprogress=e=>{if(e.lengthComputable){f.progress=Math.round(e.loaded/e.total*99);draw()}};r.onload=()=>{f.url=r.result;f.progress=100;draw()};r.onerror=()=>{f.failed=true;draw()};r.readAsDataURL(f.file);draw()}
function add(incoming){if(options.attach===false)return;error.textContent='';for(const file of incoming){const dot=file.name.lastIndexOf('.'),kind=dot>0?file.name.slice(dot+1).toLowerCase():'';if(file.size>maxBytes){error.textContent+=`This file is larger than ${mb(maxBytes)} MB. `;continue}if(anyType&&!/^[a-z0-9_-]{1,16}$/.test(kind)){error.textContent+='This file needs a name with a type at the end, like report.html. ';continue}if((!anyType&&!ext.includes(kind))||refuse.includes(kind)){error.textContent+=options.acceptError?options.acceptError+' ':"This kind of file can't be attached. ";continue}if(files.length>=maxFiles){error.textContent+=`Attach up to ${maxFiles} files at a time. `;continue}const f={file,name:file.name,size:file.size,type:file.type,progress:0};files.push(f);read(f)}}
const attachBtn=root.querySelector('[data-attach]');if(attachBtn){attachBtn.onclick=()=>input.click();input.onchange=()=>{add(input.files);input.value=''}}root.addEventListener('paste',e=>{const pasted=UI.pastedFiles(e);if(pasted.length){e.preventDefault();add(pasted)}});
const target=options.dropTarget||root,overlay=document.createElement('div');overlay.className='attachment-drop';overlay.textContent=options.dropLabel||'Drop to attach to this ticket';overlay.hidden=true;target.append(overlay);let depth=0;
const onEnter=e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();depth++;overlay.hidden=options.attach===false}},onOver=e=>{if(e.dataTransfer.types.includes('Files'))e.preventDefault()},onLeave=()=>{if(--depth<=0){depth=0;overlay.hidden=true}},onDrop=e=>{if(!e.dataTransfer.types.includes('Files'))return;e.preventDefault();depth=0;overlay.hidden=true;add(e.dataTransfer.files)};
target.addEventListener('dragenter',onEnter);target.addEventListener('dragover',onOver);target.addEventListener('dragleave',onLeave);target.addEventListener('drop',onDrop);
let voice=null;if(options.voice&&UI.voiceRecorder){voice=UI.voiceRecorder({lang:options.lang,onError:m=>{error.textContent=m},onDone:(file,words)=>{add([file]);if(words){field.value=(field.value.trim()?field.value.replace(/\s+$/,'')+'\n':'')+'Voice note: '+words+'\n'+UI.SPOKEN;field.dispatchEvent(new Event('input',{bubbles:true}))}}});if(voice){const slot=root.querySelector('[data-voice-slot]');slot.replaceWith(voice.button)}}
/* Stop in place of Send (onStop), beside it when there is something to send: one press, then Stopping until the page says the helper is done */
const stopEl=root.querySelector('[data-composer-stop]');let isWriting=false,stopping=0;
const sendDraw=()=>{if(!stopEl||!submit)return;const hide=isWriting&&!field.value.trim()&&!files.length;if(hide&&document.activeElement===submit)field.focus({preventScroll:true});submit.hidden=hide};
const stopDraw=()=>{if(!stopEl)return;const had=document.activeElement===stopEl;stopEl.hidden=!isWriting;sendDraw();const keys=root.querySelector('.composer-keys');if(keys)keys.hidden=isWriting;
stopEl.disabled=!!stopping;stopEl.setAttribute('aria-label',stopping?'Stopping':'Stop your helper');stopEl.innerHTML=(window.icon?window.icon('stop',16):'')+`<span>${stopping?'Stopping':'Stop'}</span>`;if(had&&(!isWriting||stopping))field.focus({preventScroll:true})};
const writing=on=>{on=!!on&&!!stopEl;if(on===isWriting)return;isWriting=on;if(!on){clearTimeout(stopping);stopping=0}stopDraw()};
if(stopEl)stopEl.onclick=async e=>{if(stopping||e?.detail>1)return;/* the second click of a double click on Send is no Stop */
error.textContent='';stopping=-1;stopDraw();let r;try{r=await options.onStop()}catch(err){r={ok:false,text:String(err?.message||err)}}
if(!isWriting)return;if(r&&r.ok){stopping=setTimeout(()=>{stopping=0;stopDraw()},5000);return}/* still writing after that: it can be pressed again */
stopping=0;stopDraw();error.textContent=(r&&r.text)||'Could not stop the helper. Try again.'};
function clear(){field.value='';files=[];draw();onDraft('')}
async function send(stop){if(busy){if(options.optimistic)error.textContent=options.busyText||'Still sending the last message. Send this one in a moment.';return}if(files.some(f=>f.progress<100||f.failed)){error.textContent='Wait for the files to finish uploading.';return}if(!field.value.trim()&&!files.length){error.textContent=options.emptyError||'Write an instruction or attach a file.';field.focus();return}
error.textContent='';const typed=field.value,long=longAt>0&&typed.length>longAt?UI.composerLongFile(typed):null;/* the text's file counts as one of the files and keeps their size limit */
if(long&&files.length>=maxFiles){error.textContent=`Your text goes as a file: remove a file first (up to ${maxFiles} at a time).`;return}if(long&&long.size>maxBytes){error.textContent=`This text is larger than ${mb(maxBytes)} MB. Send it in parts.`;return}
const sent=files.slice(),message={text:long?'':typed,files:files.map(({name,size,type,url})=>({name,size,type,url})).concat(long?[long]:[]),interrupt:stop};
if(!options.onSend){UI.toast?.('Attached to this ticket in the demo.');clear();demoStatus(stop);return}
if(options.optimistic){/* the box empties at once; the status line says Sending… then Sent; a failure puts the words and files back */
const was=field.value;files=files.filter(f=>!sent.includes(f));field.value='';options.onDraft?.('');if(draftAt)flying.add(draftAt);busy=true;draw();field.focus();clearTimeout(sentTimer);
const quiet=options.sendingText==='';if(!quiet){delivery.dataset.state='sending';delivery.textContent=options.sendingText||'Sending…'}
let r;try{r=await options.onSend(message)}catch(err){r={ok:false,text:String(err?.message||err)}}finally{busy=false;flying.delete(draftAt);draw()}
if(r&&r.ok){if(kept()===was)keep('');if(quiet)return;delivery.dataset.state='sent';delivery.textContent=r.text||'Sent';sentTimer=setTimeout(()=>{delivery.textContent='';delete delivery.dataset.state},2500);return}
delivery.textContent='';delete delivery.dataset.state;if(!(r&&r.dropFiles))files=sent.concat(files);if(field.value.trim())field.value=was+'\n'+field.value;else field.value=was;draw();onDraft(field.value);refused(r);error.textContent=(r&&r.text)||'That did not work. Try again.';return}
let result;busy=true;if(draftAt)flying.add(draftAt);draw();delivery.textContent=options.sendingText||'';
try{result=await options.onSend(message)}catch(err){result={ok:false,text:String(err?.message||err)}}finally{busy=false;flying.delete(draftAt)}
if(result===undefined){clear();demoStatus(stop);return}  // a mockup's onSend: the old demo lines
if(result&&result.ok){/* only what was sent goes: words typed or files added while it was on its way stay */const same=field.value===typed;files=files.filter(f=>!sent.includes(f));if(same)field.value='';draw();if(same){options.onDraft?.('');if(kept()===typed)keep('')}/* never the words a newer box has written since */delivery.textContent=result.text||''}else{refused(result);if(result&&result.dropFiles)files=[];draw();delivery.textContent='';error.textContent=(result&&result.text)||'That did not work. Try again.'}}
function demoStatus(stop){delivery.textContent=stop?'Stopping… Completed actions cannot be undone.':'Queued · Read after the current operation';if(stop)setTimeout(()=>delivery.textContent='Stopped in this demo · Instruction received',600)}
root.querySelector('form').onsubmit=e=>{e.preventDefault();send(false)};root.querySelector('[data-interrupt]')?.addEventListener('click',()=>send(true));
field.addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.metaKey||e.ctrlKey||(options.enterSends&&!e.shiftKey&&!e.isComposing))){e.preventDefault();send(false)}});
ready();
return {field,add,clear,writing,dropDraft:()=>keep(''),files:()=>files.slice(),restore:message=>{field.value=message.text;files=message.files.map(f=>({...f,progress:100}));draw();onDraft(field.value);field.focus()},
recorder:voice,destroy(){voice?.destroy();target.removeEventListener('dragenter',onEnter);target.removeEventListener('dragover',onOver);target.removeEventListener('dragleave',onLeave);target.removeEventListener('drop',onDrop);overlay.remove();files.forEach(f=>f.reader?.abort())}};
};
/* ORCH-7056: the line under spoken words, so a helper knows a wrong word may be a misheard one (core: spoken.py NOTE) */
UI.SPOKEN='(Voice transcript: some words may be misheard.)';
/* UI.voiceRecorder({onDone(file, words, secs, files), onError(message, code), onState(recording, {cancelled, empty}), lang,
   maxSecs, partSecs, words}) -> {button, start(), stop(), cancel(), secs(), destroy()} or null where the browser cannot record (no microphone
   access, or an http address that is not this computer). One click starts, one stops; it stops by itself after maxSecs
   (30 minutes). partSecs: the recording comes in pieces of at most so many seconds (files, in order; file is the first),
   cut where the person is quiet when there is such a moment: the speech service takes two minutes at a time
   (ORCH-7056). The next piece starts before the last one ends, so no word is lost between them.
   Words only from speech recognition that runs on this computer; words:false skips it (a page that gets the words elsewhere, the new Focus message box through the relay: ORCH-696). A page may draw its own controls and
   call start()/stop()/cancel(): cancel() drops the recording (no onDone). onError's code: 'blocked' or 'none'.
   level() (ORCH-4587) is the sound now (0 to 1, read from the microphone on this computer, nothing kept; 0 when not
   recording or the browser cannot measure), for a page that draws the sound; level:true turns it on. */
const VOICE_TYPES=[['audio/webm;codecs=opus','webm'],['audio/webm','webm'],['audio/ogg;codecs=opus','ogg'],['audio/mp4','m4a']];
UI.voiceRecorder=(o={})=>{
 const MR=window.MediaRecorder,md=navigator.mediaDevices;if(!MR||!md||!md.getUserMedia)return null;
 const kind=VOICE_TYPES.find(([t])=>!MR.isTypeSupported||MR.isTypeSupported(t))||VOICE_TYPES[0],maxSecs=o.maxSecs||1800,partSecs=o.partSecs||0;
 const icon=n=>(window.icon?window.icon(n,16):'');
 const button=document.createElement('button');button.type='button';button.className='btn sm voice-record';
 const idle=()=>{button.innerHTML=icon('mic')+'<span>Record</span>';button.classList.remove('rec');button.setAttribute('aria-pressed','false');button.title='Record a voice note';button.setAttribute('aria-label','Record a voice note');button.disabled=false};idle();
 let rec=null,stream=null,parts=[],partAt=0,t0=0,timer=null,speech=null,words=[],gone=false,dropped=false,asking=false,reqs=0;
 const secs=()=>Math.max(1,Math.round((Date.now()-t0)/1000)),clock=n=>Math.floor(n/60)+':'+String(n%60).padStart(2,'0');
 const tick=()=>{const n=secs();button.lastChild.textContent='Stop · '+clock(n);if(n>=maxSecs)stop()};
 const release=()=>{clearInterval(timer);timer=null;stream?.getTracks().forEach(t=>t.stop());stream=null;try{speech?.stop()}catch(_){/* already ended */}speech=null;try{audio?.close()}catch(_){/* closed */}audio=null;meter=null};
 let audio=null,meter=null,samples=null;  /* the sound level for level(): read on this computer, nothing is kept */
 const listenLevel=()=>{const AC=window.AudioContext||window.webkitAudioContext;if(!(o.level||partSecs)||!AC||!stream)return;try{audio=new AC();audio.resume?.()?.catch?.(()=>{});meter=audio.createAnalyser();meter.fftSize=512;samples=new Uint8Array(meter.fftSize);audio.createMediaStreamSource(stream).connect(meter)}catch(_){audio=null;meter=null}};
 const level=()=>{if(!meter||!rec)return 0;meter.getByteTimeDomainData(samples);let sum=0;for(const v of samples){const d=(v-128)/128;sum+=d*d}return Math.min(1,Math.sqrt(sum/samples.length)*4)};
 async function listen(){  /* speech to words, only on this computer (Chrome's on-device recognition); else none */
  if(o.words===false)return;
  const SR=window.SpeechRecognition||window.webkitSpeechRecognition;if(!SR||!('processLocally' in SR.prototype)||typeof SR.available!=='function')return;
  if(navigator.webdriver)return;/* a test browser has no on-device speech, and asking it crashed the headless one */
  const lang=o.lang||navigator.language||'en-US';
  try{if(await Promise.race([SR.available({langs:[lang],processLocally:true}),new Promise(r=>setTimeout(()=>r('slow'),1500))])!=='available')return}catch(_){return}
  if(!rec||rec.state!=='recording')return;
  const r=new SR();r.lang=lang;r.processLocally=true;r.continuous=true;r.interimResults=false;
  r.onresult=e=>{for(let i=e.resultIndex;i<e.results.length;i++)if(e.results[i].isFinal)words.push(e.results[i][0].transcript.trim())};
  r.onerror=()=>{};try{r.start();speech=r}catch(_){/* no words, the sound file is kept */}}
 /* one recorder = one piece. Its own sound comes every second, also in a page in the background, where timers sleep */
 const piece=()=>{let r;try{r=new MR(stream,{mimeType:kind[0],audioBitsPerSecond:32000}/* speech; half an hour stays far under the 25 MB of a file */)}catch(_){r=new MR(stream)}
  const chunks=[];parts.push({chunks,ended:false,type:()=>r.mimeType||kind[0]});const mine=parts[parts.length-1];
  r.ondataavailable=e=>{if(e.data&&e.data.size)chunks.push(e.data);if(rec===r&&r.state==='recording')turn()};
  r.onstop=()=>{mine.ended=true;if(rec===r)rec=null;if(!rec&&parts.every(p=>p.ended))finish()};
  r.start(1000);partAt=Date.now();return r};
 const turn=()=>{if(!partSecs)return;const at=(Date.now()-partAt)/1000;if(at<partSecs-20||(at<partSecs&&!(meter&&audio.state==='running'&&level()<.05)))return;
  const old=rec;try{rec=piece()}catch(_){parts=parts.filter(p=>p.chunks.length);return}old.stop()};
 const finish=()=>{const n=secs(),kept=parts.filter(p=>p.chunks.length);parts=[];release();idle();if(!gone)o.onState?.(false,{cancelled:dropped,empty:!kept.length});if(gone||dropped||!kept.length)return;
  const d=new Date(),name='voice-note-'+String(d.getHours()).padStart(2,'0')+String(d.getMinutes()).padStart(2,'0');
  const files=kept.map((p,i)=>{const type=p.type(),ext=/mp4/.test(type)?'m4a':/ogg/.test(type)?'ogg':'webm';return new File(p.chunks,name+(i?'-'+(i+1):'')+'.'+ext,{type:type.split(';')[0]})});
  o.onDone?.(files[0],words.join(' ').trim(),n,files)};
 async function start(){if(rec||gone||button.disabled)return;button.disabled=true;dropped=false;const ask=++reqs;asking=true;let got;
  try{got=await md.getUserMedia({audio:true})}catch(e){if(ask!==reqs||gone)return;asking=false;idle();const blocked=!!e&&(e.name==='NotAllowedError'||e.name==='SecurityError');o.onError?.(blocked?'The microphone is blocked. Allow it for this page in the browser, then record again.':'No microphone was found.',blocked?'blocked':'none');return}
  if(ask!==reqs||gone){got.getTracks().forEach(t=>t.stop());return}  /* cancelled while the browser asked: cancel() told the page */
  asking=false;stream=got;
  parts=[];words=[];rec=piece();t0=Date.now();listenLevel();button.disabled=false;button.classList.add('rec');button.setAttribute('aria-pressed','true');button.title='Stop recording';button.setAttribute('aria-label','Stop recording');
  button.innerHTML=icon('stop')+'<span></span>';tick();timer=setInterval(tick,500);o.onState?.(true,{});listen()}
 function stop(){if(rec&&rec.state!=='inactive'){try{speech?.stop()}catch(_){/* ended */}setTimeout(()=>{if(rec&&rec.state!=='inactive')rec.stop()},speech?400:0)}}
 function cancel(){dropped=true;if(rec&&rec.state!=='inactive'){rec.stop();return}
  if(asking){asking=false;reqs++;idle();if(!gone)o.onState?.(false,{cancelled:true,empty:true})}}  /* still asking: at once; a microphone granted later is released */
 button.onclick=()=>rec?stop():start();
 return {button,start,stop,cancel,level,secs:()=>rec?secs():0,get recording(){return !!rec},destroy(){gone=true;asking=false;reqs++;if(rec&&rec.state!=='inactive')rec.stop();release()}};
};
document.addEventListener('DOMContentLoaded',()=>document.querySelectorAll('[data-composer-demo]').forEach(root=>{const made=UI.composer(root,root.dataset.composerDemo==='voice'?{voice:true,accept:[...DEMO_EXT,'webm','ogg','m4a'],attachLabel:'Add file'}:root.dataset.composerDemo==='box'?{layout:'box',interrupt:false,enterSends:true,sendLabel:'Send',placeholder:'Message your helper',hint:'Enter to send'}:root.dataset.composerDemo==='writing'?{layout:'box',interrupt:false,enterSends:true,sendLabel:'Send',placeholder:'Message your helper',hint:'Enter to send',onStop:async()=>({ok:true})}:root.dataset.composerDemo==='strip'?{layout:'box',voice:true,interrupt:false,sendStyle:'outline',sendLabel:'Add to ticket',attachLabel:'Choose files',placeholder:'Drop a mail, a link or a file, or paste',hint:''}:root.dataset.composerDemo==='row'?{layout:'row',interrupt:false,attachLabel:'Add files',sendLabel:'Send',placeholder:'Message the helper',hint:'Paste a screenshot or drop files here · up to 10 files, 25 MB each'}:{});if(root.dataset.composerDemo==='writing')made.writing(true)}));})();
