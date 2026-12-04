// Draft ORCH-3022: three ways New ticket offers "Keep it as a key" when the text holds a password or token.
// A: the refusal carries the button, one click keeps and saves. B: a small window shows the name and what changes
// first. C: the offer comes while writing; the key becomes a chip beside the files.
// Draft only: the value here is a made-up example, and nothing is stored anywhere.
(()=>{
const $=s=>document.querySelector(s),v=document.body.dataset.keyDraft,form=$('#ticket-form'),text=$('#request');
if(!v||!form||!text)return;
const mk=(tag,cls,t)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(t!=null)n.textContent=t;return n};
const btn=(cls,t)=>{const b=mk('button','btn '+cls,t);b.type='button';return b};
const SECRET=/((?:https?:\/\/)[^\s?]+\?(?:token|key|password)=)([^\s&\]\[]+)/;
const KIND='a password in a web address',OUT='It stays out of tickets, records and chats.';
let name='shop-hook',kept=false,start=false,value='';
text.value='Test the new order webhook of the shop.\nSend one test order to https://shop.example.com/hook?token=EXAMPLE-ONLY-1234\nTell me if the order shows up in the list.';
const offer=mk('div','stack-sm');offer.id='key-offer';offer.setAttribute('aria-live','polite');text.closest('label').after(offer);
const hit=()=>SECRET.exec(text.value),line=()=>text.value.slice(0,hit().index).split('\n').length;
const keep=()=>{value=hit()[2];text.value=text.value.replace(SECRET,(_,before)=>before+'[key '+name+']');kept=true};
const pickIt=()=>{const m=hit();if(!m)return;const from=m.index+m[1].length;text.focus();text.setSelectionRange(from,from+m[2].length)};
function save(){const l=UI.launch({title:start?'Starting…':'Saving…',sub:text.value.split('\n')[0],steps:['Keeping the key '+name,'Creating the ticket',...(start?['Starting your helper']:[]),'Opening it']});form.hidden=true;form.after(l.el);
  const go=matchMedia('(prefers-reduced-motion: reduce)').matches?0:1,n=start?3:2;for(let i=1;i<=n;i++)setTimeout(()=>l.step(i),450*i*go);
  setTimeout(()=>{l.finish(start?'Started':'Saved');setTimeout(()=>location.href='ticket.html?key='+encodeURIComponent(name),380*go)},(450*n+400)*go)}
function refusal(extra,...buttons){const b=mk('div','banner attn'),g=mk('div','grow'),a=mk('div','actions');
  g.append(mk('strong','','Line '+line()+' has '+KIND+', so nothing was saved.'),mk('p','',extra));a.append(...buttons);b.append(g,a);offer.replaceChildren(b);b.scrollIntoView({block:'nearest'});return b}
const nameField=(hint)=>{const l=mk('label','field'),i=mk('input','input');i.value=name;i.maxLength=40;i.autocomplete='off';i.spellcheck=false;i.oninput=()=>{name=i.value.trim().toLowerCase().replace(/[^a-z0-9-]+/g,'-')||'shop-hook'};l.append(mk('span','','Name'),i,mk('span','meta',hint));return l};

// A: one click, in place. The button says what it does (save or start); the name can be changed on request.
function offerA(){const go=btn('primary sm','Keep it as a key and '+(start?'start':'save')),self=btn('ghost sm','Remove it myself'),rename=btn('ghost sm','Change name');
  const words=()=>OUT+' The text says [key '+name+'] instead, and this ticket’s helper can use it.';
  const b=refusal(words(),go,self,rename),p=b.querySelector('p');
  rename.onclick=()=>{const f=nameField('Shown in the text instead of the value.'),i=f.querySelector('input');rename.remove();b.querySelector('.grow').append(f);i.addEventListener('input',()=>{p.textContent=words()});i.focus();i.select()};
  go.onclick=()=>{keep();save()};self.onclick=()=>{offer.replaceChildren();pickIt()};go.focus()}

// B: a small window that shows the name and what changes.
function offerB(){const open=btn('primary sm','Keep it as a key…'),self=btn('ghost sm','Remove it myself');
  refusal('A ticket cannot hold it. Keep it as a key, or take it out of the text.',open,self);self.onclick=()=>{offer.replaceChildren();pickIt()};open.focus();
  open.onclick=()=>{const m=hit(),d=mk('dialog','dialog'),h=mk('h2','','Keep it as a key'),body=mk('div','stack'),was=mk('p','meta'),now=mk('p','meta'),a=mk('div','actions'),cancel=btn('outline','Cancel'),ok=btn('primary',start?'Keep it and start':'Keep it and save ticket');
    h.id='key-dialog-title';d.setAttribute('aria-labelledby',h.id);
    const tail=m[1].replace(/^https?:\/\//,''),after=mk('code','');
    was.append('Line '+line()+' now: ',mk('code','',tail+'••••••••'));now.append('After: ',after);
    const field=nameField('Shown in the text instead of the value.');
    const show=()=>{after.textContent=tail+'[key '+name+']'};field.querySelector('input').addEventListener('input',show);show();
    body.append(mk('p','muted',OUT+' This ticket’s helper can use it, and every use is listed in the ticket’s Activity.'),field,was,now);
    a.append(cancel,ok);d.append(h,body,a);document.body.append(d);d.showModal();ok.focus();
    cancel.onclick=()=>d.close();d.addEventListener('close',()=>{d.remove();if(!kept)open.focus()});
    ok.onclick=()=>{keep();d.close();offer.replaceChildren();save()}}}

// C: offered while writing; the key is a chip beside the files. Save still checks (what is left gets B's window).
function offerC(){if(kept||!hit()){if(!kept)offer.replaceChildren();return}
  if(offer.firstChild)return;const b=mk('div','banner slim attn'),g=mk('div','grow'),go=btn('primary sm','Keep it as a key');
  g.append(mk('strong','','Line '+line()+' has '+KIND+'.'),' A ticket cannot hold it, so Save would be refused. ',mk('span','meta',OUT));b.append(g,go);offer.replaceChildren(b);
  go.onclick=()=>{keep();offer.replaceChildren();
    const li=mk('li','new-ticket-file'),main=mk('span','new-ticket-file-main'),kind=mk('span','new-ticket-file-kind','KEY'),undo=btn('ghost xs new-ticket-file-remove','Undo');
    kind.setAttribute('aria-hidden','true');main.append(kind,mk('span','',name));undo.setAttribute('aria-label','Undo: put the value back in the text');li.append(main,undo);$('#file-list').append(li);
    undo.onclick=()=>{li.remove();text.value=text.value.replace('[key '+name+']',value);kept=false;offerC();text.focus()};
    UI.toast('Kept as the key '+name+'. The text says [key '+name+'].');text.focus()}}

// Save and Start now both run the check; the offer keeps which of the two was pressed.
form.addEventListener('submit',e=>{start=form.dataset.intent==='start';if(!hit()&&!kept)return;e.preventDefault();e.stopImmediatePropagation();form.dataset.intent='';
  if(!hit())save();else if(v==='a')offerA();else offerB()},true);
if(v==='c'){text.addEventListener('input',offerC);offerC()}
})();
