// ORCH-6421 (draft R of ORCH-6356): the ticket right after Create ticket. ?step=writing|ready|wait|none|unclear.
(()=>{
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)],host=$('[data-setup]');
$('[data-see]').append(UI.examplePicture({title:'Summer party',rows:['Place 1','Place 2','Place 3'],cols:['Price','Capacity','Travel'],ask:'Which Friday suits you?',options:['A Friday in June','A Friday in July','A Friday in August']},{link:true}));
const plan=$('[data-plan]').innerHTML,ring=$('[data-mark]').innerHTML,title=$('[data-title]').textContent;
const pause='<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6v12M15 6v12"/></svg>',spin='<span class="spinner" aria-hidden="true"></span>';
const SAY={writing:['Setting it up…','orch writes the tasks and chooses what fits. You can wait or start now.',spin],ready:['','Nothing goes out before your yes.',ring],
  wait:['Waiting','It starts when you press Start now.',pause],none:['No plan came back, so it has not started.','Start now works from your text alone.',pause],unclear:['Not started','Say a bit more in your words, or press Start now.',pause]};
let clock=null,step='';
function show(k){step=k;clearInterval(clock);const [line,why,mark]=SAY[k],bare=k==='writing'||k==='none';
  $('[data-line]').textContent=line;$('[data-why]').textContent=why;$('[data-mark]').innerHTML=mark;
  $('[data-wait]').hidden=!['writing','ready'].includes(k);$('[data-full]').hidden=['writing','ready'].includes(k);
  $('[data-title]').textContent=bare?'Summer party for about 40 people, budget 3000 francs.':title;
  $('[data-plan]').innerHTML=k==='writing'?'<ol class="setup-tasks" aria-hidden="true">'+'<li class="setup-task"><span class="st"></span><div class="skeleton setup-wait"></div></li>'.repeat(3)+'</ol>':k==='none'?'<p class="meta">No tasks yet. Your helper plans them from your words.</p>':plan;
  for(const s of ['[data-guess]','[data-also]','[data-see]'])$(s).hidden=bare;$('.setup-grid').classList.toggle('solo',bare);
  $$('[data-step]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.step===k)));
  const u=new URL(location.href);u.searchParams.set('step',k);try{history.replaceState(null,'',u)}catch{}
  if(k==='ready'){let left=10;const tick=()=>{$('[data-line]').textContent='All set. Starts in '+left+(left===1?' second.':' seconds.');$('.setup-ring')?.style.setProperty('--p',String(100-left*10));if(left--<=1){clearInterval(clock)}};tick();clock=setInterval(tick,1000)}}
$('[data-wait]').onclick=()=>show('wait');
$$('[data-step]').forEach(b=>b.onclick=()=>show(b.dataset.step));
$('[data-more]').onclick=e=>{const box=$('[data-options]'),open=box.hidden;box.hidden=!open;e.currentTarget.setAttribute('aria-expanded',String(open));e.currentTarget.textContent=open?'Close options':'＋ More options';if(step==='ready')show('wait')};
$('[data-guess-more]').onclick=e=>{const all=$('[data-guess]').classList.toggle('all');e.currentTarget.textContent=all?'Show less':'+2 more';e.currentTarget.setAttribute('aria-expanded',String(all));
  if(all)e.currentTarget.insertAdjacentHTML('beforebegin','<p data-x><strong>Assumed: </strong>The budget covers place, food and drinks</p><p data-x><strong>Not known: </strong>Who is invited</p>');else $$('[data-x]').forEach(p=>p.remove())};
host.addEventListener('click',e=>{const b=e.target.closest('[data-out]');if(!b)return;const row=b.closest('.chosen'),out=row.classList.toggle('out');b.classList.toggle('icon',!out);
  if(out){b.dataset.x=b.innerHTML;b.textContent='Undo'}else b.innerHTML=b.dataset.x});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&['writing','ready'].includes(step))show('wait')});
const asked=new URLSearchParams(location.search).get('step');
show(SAY[asked]?asked:'writing');
if(!SAY[asked])setTimeout(()=>{if(step==='writing')show('ready')},2600);  // as after Create ticket
})();
