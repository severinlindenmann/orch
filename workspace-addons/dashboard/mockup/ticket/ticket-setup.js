// ORCH-6421 (draft R of ORCH-6356): the ticket right after Create ticket. ?step=writing|ready|wait|none|unclear.
(()=>{
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)],host=$('[data-setup]');
$('[data-pic]').append(UI.examplePicture({title:'Summer party',rows:['Place 1','Place 2','Place 3'],cols:['Price','Capacity','Travel'],ask:'Which Friday suits you?',options:['A Friday in June','A Friday in July','A Friday in August']},{link:true}));
const plan=$('[data-plan]').innerHTML,ring=$('[data-mark]').innerHTML,title=$('[data-title]').textContent;
const pause='<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6v12M15 6v12"/></svg>',spin='<span class="spinner" aria-hidden="true"></span>';
const SAY={writing:['Setting it up…','orch writes the tasks and chooses what fits. You can wait or start now.',spin],ready:['','Nothing goes out before your yes.',ring],
  wait:['Waiting','It starts when you press Start now.',pause],none:['','Your helper plans it from your words and asks when something is unclear.',ring],unclear:['Not started','Say a bit more in your words, or press Start now.',pause]};
let clock=null,step='';
function show(k){step=k;clearInterval(clock);const [line,why,mark]=SAY[k],bare=k==='writing'||k==='none';
  $('[data-line]').textContent=line;$('[data-why]').textContent=why;$('[data-mark]').innerHTML=mark;
  $('[data-wait]').hidden=!['writing','ready','none'].includes(k);$('[data-full]').hidden=['writing','ready','none'].includes(k);
  $('[data-title]').textContent=bare?'Summer party for about 40 people, budget 3000 francs.':title;
  $('[data-plan]').innerHTML=k==='writing'?'<ol class="setup-tasks" aria-hidden="true">'+'<li class="setup-task"><span class="st"></span><div class="skeleton setup-wait"></div></li>'.repeat(3)+'</ol>':k==='none'?'<p class="meta">No tasks yet. Your helper plans them from your words.</p>':plan;
  for(const s of ['[data-guess]','[data-also]','[data-see]'])$(s).hidden=bare;$('.setup-grid').classList.toggle('solo',bare);
  $$('[data-step]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.step===k)));
  const u=new URL(location.href);u.searchParams.set('step',k);try{history.replaceState(null,'',u)}catch{}
  if(k==='ready'||k==='none'){let left=10;const tick=()=>{$('[data-line]').textContent=(k==='none'?'No plan came back':'All set')+'. Starts in '+left+(left===1?' second.':' seconds.');$('.setup-ring')?.style.setProperty('--p',String(100-left*10));if(left--<=1){clearInterval(clock)}};tick();clock=setInterval(tick,1000)}}
$('[data-wait]').onclick=()=>show('wait');
$$('[data-step]').forEach(b=>b.onclick=()=>show(b.dataset.step));
$('[data-more]').onclick=e=>{const box=$('[data-options]'),open=box.hidden;box.hidden=!open;e.currentTarget.setAttribute('aria-expanded',String(open));e.currentTarget.textContent=open?'Close options':'＋ More options';if(step==='ready')show('wait')};
$('[data-guess-more]').onclick=e=>{const all=$('[data-guess]').classList.toggle('all');e.currentTarget.textContent=all?'Show less':'+2 more';e.currentTarget.setAttribute('aria-expanded',String(all));$$('[data-x]').forEach(p=>p.hidden=!all);if(step==='ready')show('wait')};
$('[data-zoom]').onclick=e=>{const big=$('[data-see]').classList.toggle('big');e.currentTarget.textContent=big?'Show it smaller':'Show it bigger';e.currentTarget.setAttribute('aria-expanded',String(big))};
// A press changes a guess in place; what the person writes counts as their words.
$('[data-guess]').addEventListener('click',e=>{const b=e.target.closest('[data-val]');if(!b)return;if(step==='ready')show('wait');
  const row=b.closest('p'),k=row.querySelector('strong'),was=b.textContent,blank=b.classList.contains('blank'),box=document.createElement('div');box.className='setup-guess-edit';
  box.innerHTML='<strong></strong><span></span><input type="text" class="input" maxlength="200"><button type="button" class="btn outline sm">Save</button><button type="button" class="btn ghost sm">Cancel</button>';
  const [kind,about,input,save,stop]=box.children;kind.textContent=k.textContent;about.textContent=blank?was:'';about.hidden=!blank;input.value=blank?'':was;
  input.placeholder=blank?'Leave it empty: your helper asks you later':'What is right';input.setAttribute('aria-label',(blank?'Fill in: ':'What is right instead of: ')+was);
  const end=()=>box.replaceWith(row),keep=()=>{const to=input.value.trim();if(to&&to!==was){k.textContent=blank?'You said: '+was+': ':'You said: ';b.textContent=to;b.classList.toggle('blank',false);b.setAttribute('aria-label','Change: '+to)}end()};
  save.onclick=keep;stop.onclick=end;input.onkeydown=x=>{if(x.key==='Enter')keep();if(x.key==='Escape'){x.stopPropagation();end()}};row.replaceWith(box);input.focus();input.select()});
host.addEventListener('click',e=>{const b=e.target.closest('[data-out]');if(!b)return;const row=b.closest('.chosen'),out=row.classList.toggle('out');b.classList.toggle('icon',!out);
  if(out){b.dataset.x=b.innerHTML;b.textContent='Undo'}else b.innerHTML=b.dataset.x});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&['writing','ready','none'].includes(step))show('wait')});
const asked=new URLSearchParams(location.search).get('step');
show(SAY[asked]?asked:'writing');
if(!SAY[asked])setTimeout(()=>{if(step==='writing')show('ready')},2600);  // as after Create ticket
})();
