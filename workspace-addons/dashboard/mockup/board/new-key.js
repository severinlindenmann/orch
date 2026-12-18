// ORCH-3022 (owner picked draft A, built): Keep it as a key on New ticket. Save (or Start now) is refused when the
// text holds a password or token, and the refusal itself carries the button: "Keep it as a key and save" (or "and
// start"). One click keeps the value as a key for this ticket under the name orch picks, puts [key name] in the text
// and saves. Change name is there for those who want it; Remove it myself selects the value so it can be deleted.
// Mockup only: the value is made up and nothing is stored. Open with ?key to start with such a text.
// ORCH-4312: the same offer for one part of an epic (?key=part: the offer sits under that part, "Part 2: ...") and
// for a long text kept as note.md (?key=long: "in its pasted text on line N"; Remove it myself puts the text back).
(()=>{
const $=s=>document.querySelector(s),form=$('#ticket-form'),text=$('#request');
if(!form||!text)return;
const mk=(tag,cls,t)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(t!=null)n.textContent=t;return n};
const btn=(cls,t)=>{const b=mk('button','btn '+cls,t);b.type='button';return b};
const SECRET=/((?:https?:\/\/)[^\s?]+\?(?:token|key|password)=)([^\s&\]\[]+)/;
const OUT='It stays out of tickets, records and chats.';
let name='shop-hook',start=false;
const MODE=new URLSearchParams(location.search).get('key');
const TOKEN_TEXT='Test the new order webhook of the shop.\nSend one test order to https://shop.example.com/hook?token=Qz7Xp2mK9-vL4zR8sT\nTell me if the order shows up in the list.';
const LONG_TEXT=Array.from({length:40},(_,i)=>'Order '+(1201+i)+' came in at '+(8+i%10)+':'+String(10+i).slice(-2)+' and was shipped the same day without a problem.').join('\n')+'\nThe new hook is https://shop.example.com/hook?token=Qz7Xp2mK9-vL4zR8sT\nPlease test it with one order.';
let longText='',longChip=null;
if(MODE==='long')text.value=LONG_TEXT;
else if(MODE==='part'){text.value='Shop webhook checks';setTimeout(()=>{const add=$('#epic-add');if(!add)return;add.click();add.click();const parts=[...document.querySelectorAll('#epic-tickets textarea')];parts[0].value='Check the order list loads in under a second';parts[1].value='Send one test order to https://shop.example.com/hook?token=Qz7Xp2mK9-vL4zR8sT'})}  // after new.js wired Split into parts
else if(MODE!==null)text.value=TOKEN_TEXT;
const offer=mk('div','stack-sm new-ticket-key-offer');offer.setAttribute('aria-live','polite');(text.closest('.voice-field')||text.closest('label')).after(offer);
// where the value is: the box, the long text (note.md chip) or one part of the epic
const parts=()=>[...document.querySelectorAll('#epic-tickets .new-ticket-step')];
const where=()=>{if(SECRET.test(text.value))return{field:text,kind:'note'};if(longText&&SECRET.test(longText))return{kind:'pasted text'};const i=parts().findIndex(b=>SECRET.test(b.querySelector('textarea').value));return i<0?null:{field:parts()[i].querySelector('textarea'),kind:'note',part:i}};
const value=w=>w.kind==='pasted text'?longText:w.field.value;
const line=w=>{const v=value(w);return v.slice(0,SECRET.exec(v).index).split('\n').length};
const keep=w=>{if(w.kind==='pasted text')longText=longText.replace(SECRET,(_,before)=>before+'[key '+name+']');else w.field.value=w.field.value.replace(SECRET,(_,before)=>before+'[key '+name+']')};
const pickIt=w=>{if(w.kind==='pasted text'){text.value=longText;longText='';longChip?.remove();longChip=null;w={field:text}}const m=SECRET.exec(w.field.value);if(!m)return;const from=m.index+m[1].length;w.field.focus();w.field.setSelectionRange(from,from+m[2].length)};
// a text over 1500 characters goes to a note.md chip on Save, as in the product
const toChip=()=>{if(text.value.length<=1500)return;longText=text.value;text.value='';const li=mk('li','new-ticket-file'),main=mk('button','new-ticket-file-main'),k=mk('span','new-ticket-file-kind','MD'),x=btn('ghost xs new-ticket-file-remove','Remove');main.type='button';k.setAttribute('aria-hidden','true');main.append(k,mk('span','','Pasted text · '+longText.split('\n').length+' lines'));x.setAttribute('aria-label','Remove pasted text');x.onclick=()=>{li.remove();longText='';longChip=null};li.append(main,x);longChip=li;$('#file-list')?.prepend(li)};
function save(){const l=UI.launch({title:start?'Starting…':'Saving…',sub:text.value.split('\n')[0],steps:['Keeping the key '+name,'Creating the ticket',...(start?['Starting your helper']:[]),'Opening it']});form.hidden=true;form.after(l.el);
  const go=matchMedia('(prefers-reduced-motion: reduce)').matches?0:1,n=start?3:2;for(let i=1;i<=n;i++)setTimeout(()=>l.step(i),450*i*go);
  setTimeout(()=>{l.finish(start?'Started':'Saved');setTimeout(()=>location.href='../ticket/ticket-keys.html?key='+encodeURIComponent(name),380*go)},(450*n+400)*go)}
function offerA(w){const box=mk('div','banner attn new-ticket-key'),body=mk('div','grow'),actions=mk('div','actions'),why=mk('p',''),place=w.part!=null?partOffer(w.part):offer;
  const say=()=>{why.textContent=OUT+' The text says [key '+name+'] instead, and this ticket’s helper can use it.'};say();
  body.append(mk('strong','',(w.part!=null?'Part '+(w.part+1)+': ':'')+'The ticket has a password or secret value in its '+w.kind+' on line '+line(w)+', so nothing was saved.'),why);
  const go=btn('primary sm','Keep it as a key and '+(start?'start':'save')),self=btn('ghost sm','Remove it myself'),rename=btn('ghost sm','Change name');
  rename.onclick=()=>{const f=mk('label','field new-ticket-key-name'),i=mk('input','input');i.value=name;i.maxLength=32;i.autocomplete='off';i.spellcheck=false;
    i.oninput=()=>{name=i.value.trim().toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^[^a-z]+/,'').slice(0,32)||'shop-hook';say()};
    f.append(mk('span','','Name'),i,mk('span','meta','Shown in the text instead of the value.'));rename.remove();body.append(f);i.focus();i.select()};
  go.onclick=()=>{keep(w);place.replaceChildren();if(where())offerA(where());else save()};self.onclick=()=>{place.replaceChildren();pickIt(w)};
  actions.append(go,self,rename);box.append(body,actions);place.replaceChildren(box);box.scrollIntoView({block:'nearest'});go.focus()}
// a part's offer sits under that part (the product: step.offer)
function partOffer(i){const b=parts()[i];let o=b.querySelector('.new-ticket-key-offer');if(!o){o=mk('div','stack-sm new-ticket-key-offer');o.setAttribute('aria-live','polite');b.querySelector('.new-ticket-step-row').after(o)}return o}
// Save and Start now both run the check; the offer keeps which of the two was pressed.
form.addEventListener('submit',e=>{start=form.dataset.intent==='start';toChip();const w=where();if(!w)return;e.preventDefault();e.stopImmediatePropagation();form.dataset.intent='';offerA(w)},true);
})();
