// ORCH-3022 (owner picked draft A, built): Keep it as a key on New ticket. Save (or Start now) is refused when the
// text holds a password or token, and the refusal itself carries the button: "Keep it as a key and save" (or "and
// start"). One click keeps the value as a key for this ticket under the name orch picks, puts [key name] in the text
// and saves. Change name is there for those who want it; Remove it myself selects the value so it can be deleted.
// Mockup only: the value is made up and nothing is stored. Open with ?key to start with such a text.
(()=>{
const $=s=>document.querySelector(s),form=$('#ticket-form'),text=$('#request');
if(!form||!text)return;
const mk=(tag,cls,t)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(t!=null)n.textContent=t;return n};
const btn=(cls,t)=>{const b=mk('button','btn '+cls,t);b.type='button';return b};
const SECRET=/((?:https?:\/\/)[^\s?]+\?(?:token|key|password)=)([^\s&\]\[]+)/;
const OUT='It stays out of tickets, records and chats.';
let name='shop-hook',start=false;
if(new URLSearchParams(location.search).has('key'))text.value='Test the new order webhook of the shop.\nSend one test order to https://shop.example.com/hook?token=Qz7Xp2mK9-vL4zR8sT\nTell me if the order shows up in the list.';
const offer=mk('div','stack-sm new-ticket-key-offer');offer.setAttribute('aria-live','polite');(text.closest('.voice-field')||text.closest('label')).after(offer);
const hit=()=>SECRET.exec(text.value),line=()=>text.value.slice(0,hit().index).split('\n').length;
const keep=()=>{text.value=text.value.replace(SECRET,(_,before)=>before+'[key '+name+']')};
const pickIt=()=>{const m=hit();if(!m)return;const from=m.index+m[1].length;text.focus();text.setSelectionRange(from,from+m[2].length)};
function save(){const l=UI.launch({title:start?'Starting…':'Saving…',sub:text.value.split('\n')[0],steps:['Keeping the key '+name,'Creating the ticket',...(start?['Starting your helper']:[]),'Opening it']});form.hidden=true;form.after(l.el);
  const go=matchMedia('(prefers-reduced-motion: reduce)').matches?0:1,n=start?3:2;for(let i=1;i<=n;i++)setTimeout(()=>l.step(i),450*i*go);
  setTimeout(()=>{l.finish(start?'Started':'Saved');setTimeout(()=>location.href='../ticket/ticket-keys.html?key='+encodeURIComponent(name),380*go)},(450*n+400)*go)}
function offerA(){const box=mk('div','banner attn new-ticket-key'),body=mk('div','grow'),actions=mk('div','actions'),why=mk('p','');
  const say=()=>{why.textContent=OUT+' The text says [key '+name+'] instead, and this ticket’s helper can use it.'};say();
  body.append(mk('strong','','The ticket has a password or secret value in its note on line '+line()+', so nothing was saved.'),why);
  const go=btn('primary sm','Keep it as a key and '+(start?'start':'save')),self=btn('ghost sm','Remove it myself'),rename=btn('ghost sm','Change name');
  rename.onclick=()=>{const f=mk('label','field new-ticket-key-name'),i=mk('input','input');i.value=name;i.maxLength=32;i.autocomplete='off';i.spellcheck=false;
    i.oninput=()=>{name=i.value.trim().toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^[^a-z]+/,'').slice(0,32)||'shop-hook';say()};
    f.append(mk('span','','Name'),i,mk('span','meta','Shown in the text instead of the value.'));rename.remove();body.append(f);i.focus();i.select()};
  go.onclick=()=>{keep();offer.replaceChildren();save()};self.onclick=()=>{offer.replaceChildren();pickIt()};
  actions.append(go,self,rename);box.append(body,actions);offer.replaceChildren(box);box.scrollIntoView({block:'nearest'});go.focus()}
// Save and Start now both run the check; the offer keeps which of the two was pressed.
form.addEventListener('submit',e=>{start=form.dataset.intent==='start';if(!hit())return;e.preventDefault();e.stopImmediatePropagation();form.dataset.intent='';offerA()},true);
})();
