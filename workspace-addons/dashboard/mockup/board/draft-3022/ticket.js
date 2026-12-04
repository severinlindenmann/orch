// Draft ORCH-3022: the Keys row on the ticket. Names only; Remove takes the key away from this ticket.
(()=>{
const $=s=>document.querySelector(s),name=new URLSearchParams(location.search).get('key')||'shop-hook',row=$('[data-keys-row]');if(!row)return;
$('[data-key-name]').textContent=name;const rm=$('[data-key-remove]');rm.setAttribute('aria-label','Remove the key '+name);
rm.onclick=()=>{const keys=$('[data-keys]'),was=[...keys.childNodes];const p=document.createElement('p');p.className='meta';p.textContent='No keys. The text still says [key '+name+'], so the helper cannot do that part until you keep the key again.';keys.replaceChildren(p);
  UI.toast('Key '+name+' removed from this ticket',()=>keys.replaceChildren(...was))};
})();
