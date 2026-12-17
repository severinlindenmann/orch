// ORCH-3022 (built from draft A): the ticket's Keys row. Names only; Remove takes the key away from this ticket (the
// key itself stays stored), and the toast's Undo keeps it for the ticket again. Mockup only: nothing is stored.
(()=>{
const $=s=>document.querySelector(s),name=new URLSearchParams(location.search).get('key')||'shop-hook',row=$('[data-keys-row]');if(!row)return;
$('[data-key-name]').textContent=name;const rm=$('[data-key-remove]');rm.setAttribute('aria-label','Remove the key '+name);
rm.onclick=()=>{row.hidden=true;UI.toast('Key '+name+' removed from this ticket',()=>{row.hidden=false})};
})();

// ORCH-4312: a ticket's text refused on edit for one password or token (open with ?edit). The box keeps what was typed
// under the same offer as New ticket: Keep it as a key and save, Edit it myself (the box again, the line selected),
// Cancel (the old text stays). Mockup only: the value is made up and nothing is stored.
(()=>{
if(!new URLSearchParams(location.search).has('edit'))return;
const $=s=>document.querySelector(s),note=$('.story-section p.muted .ed'),row=$('[data-keys-row]');if(!note||!row)return;
const mk=(tag,cls,t)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(t!=null)n.textContent=t;return n};
const btn=(cls,t)=>{const b=mk('button','btn '+cls,t);b.type='button';return b};
const host=note.parentElement,old=[...host.childNodes],typed='Short and friendly, three stories.\nThe shop login for the pictures is https://shop.example.com/admin?token=Qz7Xp2mK9-vL4zR8sT';
row.hidden=true;$('[data-key-name]').textContent='shop-admin';
function edit(sel){const t=mk('textarea','input inline-input');t.rows=3;t.value=typed;host.replaceChildren(t,mk('span','hint','Enter saves · Shift+Enter new line · Esc cancels'));t.focus();if(sel){const from=typed.indexOf('\n')+1;t.setSelectionRange(from,typed.length)}
  t.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();offer()}else if(e.key==='Escape')host.replaceChildren(...old)}}
function offer(){const box=mk('div','banner attn t-body ticket-key-offer'),body=mk('div','grow'),actions=mk('div','actions');
  body.append(mk('strong','','The ticket has an API key in its note on line 2, so nothing was saved.'),mk('p','meta','It stays out of tickets, records and chats. The text says [key shop-admin] instead, and this ticket’s helper can use it.'));
  const go=btn('primary sm','Keep it as a key and save'),self=btn('ghost sm','Edit it myself'),cancel=btn('ghost sm','Cancel');
  go.onclick=()=>{const p=mk('p','preserve-lines',typed.replace(/token=\S+/,'token=[key shop-admin]'));host.replaceChildren(p);row.hidden=false;UI.toast('Saved. Kept the key shop-admin for this ticket.')};
  self.onclick=()=>edit(true);cancel.onclick=()=>host.replaceChildren(...old);
  actions.append(go,self,cancel);box.append(body,actions);host.replaceChildren(box);go.focus()}
note.onclick=()=>edit(false);offer();
})();
