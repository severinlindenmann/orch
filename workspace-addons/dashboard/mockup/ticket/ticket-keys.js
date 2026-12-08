// ORCH-3022 (built from draft A): the ticket's Keys row. Names only; Remove takes the key away from this ticket (the
// key itself stays stored), and the toast's Undo keeps it for the ticket again. Mockup only: nothing is stored.
(()=>{
const $=s=>document.querySelector(s),name=new URLSearchParams(location.search).get('key')||'shop-hook',row=$('[data-keys-row]');if(!row)return;
$('[data-key-name]').textContent=name;const rm=$('[data-key-remove]');rm.setAttribute('aria-label','Remove the key '+name);
rm.onclick=()=>{row.hidden=true;UI.toast('Key '+name+' removed from this ticket',()=>{row.hidden=false})};
})();
