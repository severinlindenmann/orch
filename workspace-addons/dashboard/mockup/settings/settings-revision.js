(() => {
  const look = document.getElementById('dialog-look');
  let saved = {icon:'D', colour:'#61d5b8'}, draft = {...saved};
  function paint() {
    document.querySelectorAll('[data-look-chip],.workspace .ws-switch .wsb').forEach(chip => {
      chip.textContent = draft.icon; chip.style.color = draft.colour; chip.style.background = draft.colour+'26';
    });
    look.querySelectorAll('[data-icon]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.icon===draft.icon));
    look.querySelectorAll('[data-colour]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.colour===draft.colour));
    const icon=look.querySelector('[data-icon][aria-pressed=true]').getAttribute('aria-label');
    const colour=look.querySelector('[data-colour][aria-pressed=true]').getAttribute('aria-label');
    document.querySelectorAll('[data-look-summary]').forEach(n=>n.textContent=icon+' · '+colour);
  }
  paint();
  look.addEventListener('close',()=>{draft={...saved};paint()});
  document.addEventListener('click',async e=>{
    const b=e.target.closest('button'); if(!b)return;
    if(b.dataset.icon){draft.icon=b.dataset.icon;paint()}
    if(b.dataset.colour){draft.colour=b.dataset.colour;paint()}
    // One shared close (kit/overlay.js): the await ends once the dialog is closed and focus is back on Change.
    if(b.hasAttribute('data-look-save')){saved={...draft};await look.close();announce('Appearance saved in this preview')}
    if(b.hasAttribute('data-look-cancel'))await look.close();
    if(b.hasAttribute('data-copy-path')){
      try{await navigator.clipboard.writeText('/Users/lume/.orch-test/demo-dash/ws/Demo');announce('Folder path copied')}
      catch{announce('Could not copy. Point at the folder name to see its full path.')}
    }
    if(b.hasAttribute('data-reconnect')){
      b.disabled=true; const label=b.closest('.setting-row').querySelector('[data-relay-status]');label.textContent='Connecting…';
      setTimeout(()=>{label.textContent='Connected';b.disabled=false;enablePairing();announce('Relay reconnected in this preview')},700);
    }
  });
  function enablePairing(){
    document.querySelectorAll('[data-relay-hint]').forEach(n=>n.hidden=true);
  }
  const params=new URLSearchParams(location.search);
  if(params.get('relay')==='disconnected'){
    document.querySelectorAll('[data-relay-status]').forEach(n=>{n.textContent='Not connected';n.className='muted'});
  }
  // ORCH-5547: the relay accepts this computer no more (the workspace moved to another one)
  const steps=document.querySelector('[data-key="phone-relay-steps"]'), none=document.querySelector('[data-key="phone-allowed-empty"]');
  if(params.get('relay')==='refused'&&steps){
    steps.dataset.key='phone-relay-refused';steps.textContent='Not connected any more. The relay no longer accepts this workspace\'s access key. Ask your admin for a new one, then connect again. Paste the whole text from your admin here.';
    if(none){none.querySelector('h3').textContent='Relay is not connected';none.querySelector('p').textContent='The workspaces your admin connects to you show here once Relay is connected.'}
  }
  document.getElementById('relay-form').onsubmit=e=>{
    e.preventDefault(); const address=new FormData(e.target).get('address');
    if(!/^https?:\/\//.test(address)){e.target.elements.address.setCustomValidity('Use an address starting with https://');e.target.reportValidity();return}
    document.querySelectorAll('[data-relay-status]').forEach(n=>{n.textContent='Connected';n.className='good'});
    document.querySelectorAll('[data-relay-address]').forEach(n=>n.textContent=address);
    document.querySelectorAll('[data-relay-admin]').forEach(n=>n.href=address.replace(/\/+$/,'')+'/admin');
    enablePairing();document.getElementById('dialog-relay').close();announce('Relay connected in this preview');
  };
  document.querySelector('#relay-form input').oninput=e=>e.target.setCustomValidity('');
})();
