// New ticket, option A (ORCH-2162, owner 25 Nov): files in a row under the request, parts as short rows, the helper
// as a short list (only the helpers this workspace has, names only), Save ticket and Start now side by side.
(()=>{
const $=s=>document.querySelector(s),files=[],mk=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n};
function chip(f,remove){const li=mk('li','new-ticket-file'),main=mk('button','new-ticket-file-main');main.type='button';if(/^image\//.test(f.type||'')){const img=mk('img','thumbnail');img.alt='';img.src=URL.createObjectURL(f);main.append(img)}else{const k=mk('span','new-ticket-file-kind',((f.name.match(/\.([a-z0-9]{1,4})$/i)||[])[1]||'file').toUpperCase());k.setAttribute('aria-hidden','true');main.append(k)}main.append(mk('span','',f.name),mk('span','meta',f.size<1e6?Math.max(1,Math.round(f.size/1000))+' KB':(f.size/1e6).toFixed(1)+' MB'));const x=mk('button','btn ghost xs new-ticket-file-remove','Remove');x.type='button';x.setAttribute('aria-label','Remove '+f.name);x.onclick=remove;li.append(main,x);return li}
function renderFiles(){$('#file-list').replaceChildren(...files.map((f,i)=>chip(f,()=>{files.splice(i,1);renderFiles()})))}
function addFiles(added){const rejected=[];for(const f of added){if(f.size>25000000)rejected.push(f.name);else files.push(f)}renderFiles();$('#file-error').textContent=rejected.length?'These files are over 25 MB: '+rejected.join(', '):'';$('#attachments').value=''}
$('#attach-btn').onclick=()=>$('#attachments').click();
$('#attachments').onchange=e=>addFiles(e.target.files);const form=$('#ticket-form');form.addEventListener('dragover',e=>e.preventDefault());form.addEventListener('drop',e=>{e.preventDefault();addFiles(e.dataTransfer.files)});
// the lines under the buttons name the helper picked on the right
// ORCH-3743 (R7.5): the lines say "Your helper", never the tool's name; Save says first what it costs
function sayWhat(){const who='Your helper';$('[data-save-line]').textContent='Saving costs about $0.50: your helper writes a short plan. The work does not start.';$('[data-start-line]').textContent=who+' begins at once. This uses paid helper time.';$('[data-plan-note]').textContent=who+' waits for your OK before work begins.'}
document.querySelectorAll('[name=helper]').forEach(r=>r.onchange=sayWhat);
UI.date($('#due-date'),$('#date-toggle'),$('#date-picker'));
// Keep the shared calendar, but host it as a popover within this modal form.
const dateToggle=$('#date-toggle'),calendar=document.getElementById(dateToggle.getAttribute('aria-controls'));
calendar.setAttribute('popover','manual');
calendar.setAttribute('role','group');
calendar.dataset.overlayReady='true';
dateToggle.removeAttribute('aria-haspopup');
($('#new-dialog')||document.body).append(calendar);
const dateOpen=dateToggle.onclick,closeOtherPopover=UI.closePopover;
const dateIsOpen=()=>calendar.matches(':popover-open');
calendar.showModal=()=>{
  closeOtherPopover?.();
  calendar.showPopover();
  const r=dateToggle.getBoundingClientRect();
  calendar.style.left=Math.max(8,Math.min(r.right-calendar.offsetWidth,innerWidth-calendar.offsetWidth-8))+'px';
  calendar.style.top=Math.max(8,r.top-calendar.offsetHeight-8)+'px';
};
calendar.close=()=>{
  if(!dateIsOpen())return;
  calendar.hidePopover();
  calendar.dispatchEvent(new Event('close'));
  dateToggle.focus({preventScroll:true});
};
dateToggle.onclick=()=>dateIsOpen()?calendar.close():dateOpen();
UI.closePopover=()=>{if(dateIsOpen()){calendar.close();return true}return closeOtherPopover?.()||false};
document.addEventListener('click',e=>{
  if(dateIsOpen()&&!calendar.contains(e.target)&&!dateToggle.contains(e.target)){
    calendar.close();
    // An outside click dismisses this layer only, including the parent backdrop.
    e.preventDefault();e.stopImmediatePropagation();
  }
},true);
$('#new-dialog')?.addEventListener('close',()=>calendar.close());
window.addEventListener('resize',()=>calendar.close());
// Parts (ORCH-14): each part becomes its own ticket inside this one, with its own text and files.
const epicList=$('#epic-tickets'),epicAdd=$('#epic-add');
function renumberEpic(){const rows=[...epicList.children];rows.forEach((b,i)=>{b.querySelector('.new-ticket-step-name').textContent='Part '+(i+1);b.querySelector('textarea').setAttribute('aria-label','Part '+(i+1)+': what needs doing?');b.querySelector('[data-remove]').setAttribute('aria-label','Remove part '+(i+1))});$('#epic-help').hidden=!rows.length;epicAdd.textContent=rows.length?'＋ Add another part':'＋ Split into parts';(rows.length?$('#epic-foot'):$('.new-ticket-file-bar')).append(epicAdd)}
epicAdd.onclick=()=>{const box=mk('div','new-ticket-step'),row=mk('div','new-ticket-step-row'),text=mk('textarea','input'),pick=mk('input'),add=mk('button','btn ghost sm new-ticket-step-files','＋ Files'),rm=mk('button','btn ghost sm','Remove'),list=mk('ul','new-ticket-files');text.rows=1;text.placeholder='What needs doing in this part?';pick.type='file';pick.multiple=true;pick.hidden=true;add.type=rm.type='button';rm.dataset.remove='';add.onclick=()=>pick.click();pick.onchange=e=>{for(const f of e.target.files)list.append(chip(f,ev=>ev.target.closest('li').remove()))};rm.onclick=()=>{box.remove();renumberEpic()};row.append(mk('span','meta new-ticket-step-name'),text,add,rm);box.append(row,pick,list);epicList.append(box);renumberEpic();text.focus()};
form.addEventListener('reset',()=>{files.length=0;renderFiles();$('#file-error').textContent='';epicList.replaceChildren();renumberEpic()});
})();

// ORCH-1852: Save ticket (filled) is the default, also Enter with Cmd or Ctrl; Start now is the explicit, outlined
// choice beside it. Preview "No helper" (?helper=none): no Start now, no Helper box, Optional takes the right column,
// the plan choice moves there and the line under Save says nothing starts, with a link to set one up.
(()=>{
const $=s=>document.querySelector(s),form=$('#ticket-form'),start=$('[data-start]'),button=$('[data-helper]');if(!form||!start||!button)return;
start.onclick=()=>{form.dataset.intent='start';form.requestSubmit()};
form.addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();form.requestSubmit()}});
const save=$('[data-save-line]'),saveText=save.textContent;
function helper(none){document.body.dataset.helper=none?'none':'ready';button.setAttribute('aria-pressed',none);$('[data-start-cell]').hidden=none;$('[data-helper-row]').hidden=none;form.classList.toggle('no-helper',none);
  const plan=$('#plan-label');if(none){$('#more .new-ticket-check').after(plan);$('[data-plan-note]').textContent='When it starts, the helper waits for your OK before work begins.';save.textContent='Goes to Tickets. No helper is set up yet, so nothing starts. ';const a=document.createElement('a');a.className='new-ticket-link';a.href='../settings/settings-helper.html';a.textContent='Set up a helper';save.append(a)}else{$('[data-start-cell]').append(plan);save.textContent=saveText;document.querySelector('[name=helper]:checked')?.dispatchEvent(new Event('change'))}
  const u=new URL(location.href);if(none)u.searchParams.set('helper','none');else u.searchParams.delete('helper');try{history.replaceState(null,'',u)}catch{}}
button.onclick=()=>helper(document.body.dataset.helper!=='none');
const state0=new URLSearchParams(location.search).get('helper');helper(state0==='none'||state0==='badsettings');
if(state0==='badsettings')save.textContent='The settings file .orch/config.toml cannot be read: line 1 is not valid. Correct line 1, or remove the line you added last. Until then a ticket cannot be saved.';  // ORCH-5110
})();
// Voice (ORCH-4503, look round 2): the microphone sits in the box's corner; while listening a strip inside the box
// shows a moving level, the time, Stop and Cancel, so nothing below moves. The words land after what is typed, to
// check before Save or Start. Nothing is saved by itself. Preview only: fake words.
(()=>{const $=s=>document.querySelector(s),field=$('#voice-field'),btn=$('#speak-btn'),strip=$('#voice-strip'),hint=$('#voice-hint'),box=$('#request');if(!btn)return;
let t=null,secs=0;const ic=d=>'<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">'+d+'</svg>';
const stopIc=ic('<rect x="6" y="6" width="12" height="12" rx="2"/>'),micIc=ic('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>');
const clock=n=>Math.floor(n/60)+':'+String(n%60).padStart(2,'0');
const end=(note)=>{clearInterval(t);t=null;strip.hidden=true;strip.removeAttribute('data-rec');strip.innerHTML='';btn.hidden=false;field.removeAttribute('data-listening');
  hint.hidden=!note;hint.innerHTML=note?micIc+'<span>'+note+'</span>':''};
btn.onclick=()=>{hint.hidden=true;btn.hidden=true;secs=0;field.setAttribute('data-listening','');strip.hidden=false;strip.setAttribute('data-rec','');
  strip.innerHTML='<span class="live-voice-wave" aria-hidden="true">'+'<i></i>'.repeat(8)+'</span><span>Listening <span class="live-voice-t">0:00</span></span><span class="grow"></span><button type="button" class="btn outline sm" data-voice="stop">'+stopIc+'<span>Stop</span></button><button type="button" class="btn sm ghost" data-voice="cancel">Cancel</button>';
  strip.querySelector('[data-voice=stop]').focus();
  t=setInterval(()=>{secs++;const el=strip.querySelector('.live-voice-t');if(el)el.textContent=clock(secs)},1000)};
strip.addEventListener('click',e=>{const a=e.target.closest('[data-voice]')?.dataset.voice;if(!a)return;
  if(a==='cancel'){end('');btn.focus();return}
  clearInterval(t);strip.removeAttribute('data-rec');strip.innerHTML='<span class="live-voice-wave" aria-hidden="true">'+'<i></i>'.repeat(8)+'</span><span>Writing down your words…</span>';
  setTimeout(()=>{const words='Add a page that lists every job application in the space Job Bewerbungen, with the date each one was sent.';
    box.value=box.value.replace(/\s+$/,'')?box.value.replace(/\s+$/,'')+' '+words:words;
    end('From your voice. Check the words, change what is wrong, then save or start.');box.focus();box.setSelectionRange(box.value.length,box.value.length)},900)});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!strip.hidden){end('');btn.focus()}});
})();
