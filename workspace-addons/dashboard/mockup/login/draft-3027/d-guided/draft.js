/* Static interaction only. No requests, credentials or real sign-in state are stored. */
let wrongTries = 0;
const feedback = document.querySelector('#feedback');
const say = text => { feedback.textContent = text; };
document.querySelectorAll('form[data-next]').forEach(form => form.addEventListener('submit', event => {
  event.preventDefault();
  const code = form.querySelector('[name=code]');
  const recovery = form.querySelector('[name=recovery]');
  if (code && code.value !== '123456') {
    if (++wrongTries >= 5) { location.href='wait.html'; return; }
    code.setAttribute('aria-invalid','true');
    let error = form.querySelector('[role=alert]');
    if (!error) { error = document.createElement('p'); error.className='banner error'; error.setAttribute('role','alert'); form.prepend(error); }
    error.textContent='That code did not work. Enter the latest code from your app. Use 123456 in this draft.';
    code.focus(); return;
  }
  if (recovery && recovery.value !== 'DEMO-1042') { recovery.setCustomValidity('Try DEMO-1042 in this draft.'); recovery.reportValidity(); recovery.addEventListener('input',()=>recovery.setCustomValidity(''),{once:true}); return; }
  location.href = form.dataset.next;
}));
document.querySelector('[data-download]')?.addEventListener('click', () => {
  const blob = new Blob(['Draft D — sample recovery codes, not valid for sign-in\n'+[...document.querySelectorAll('.d-codes code')].map(e=>e.textContent).join('\n')],{type:'text/plain'});
  const url=URL.createObjectURL(blob), a=document.createElement('a'); a.href=url; a.download='orch-sample-recovery-codes.txt'; a.click(); setTimeout(()=>URL.revokeObjectURL(url),1000); say('Sample recovery codes downloaded.');
});
document.querySelector('[data-copy]')?.addEventListener('click',async()=>{
 const input=document.querySelector('input[readonly]');
 try { await navigator.clipboard.writeText(input.value); say('Invite link copied.'); } catch { input.select(); say('Select and copy this sample invite link.'); }
});
document.querySelectorAll('[data-signout]').forEach(button=>button.addEventListener('click',()=>{
 if(button.dataset.signout==='MacBook Pro - Safari'){location.href=method==='local'?'local.html':method==='relay'?'relay.html':'sign-in.html';return;}
 button.closest('[data-device]').remove();say('iPhone - Safari signed out. It will need to sign in again.');
}));
let wait=900;
if(document.querySelector('#countdown')){
 const timer=setInterval(()=>{ wait--; document.querySelector('#countdown').textContent=Math.floor(wait/60)+':'+String(wait%60).padStart(2,'0'); if(wait<=0){clearInterval(timer);document.querySelector('#wait-button').disabled=false;document.querySelector('#wait-status').textContent='You can try signing in again now.';} },1000);
 document.querySelector('#wait-button').onclick=()=>location.href='code.html';
}
const addForm=document.querySelector('#add-person');
document.querySelector('[data-add]')?.addEventListener('click',()=>{addForm.hidden=false;document.querySelector('#person-name').focus();});
let pendingReset='', pendingAccess=null;
const resetPanel=document.querySelector('#reset-panel');
function askFresh(text){document.querySelector('[data-confirm-reset]').textContent=pendingReset ? 'Reset authenticator' : 'Save change';resetPanel.hidden=false;document.querySelector('#reset-text').textContent=text;document.querySelector('#admin-code').value='';document.querySelector('#admin-code').focus();}
document.addEventListener('click',event=>{
 const reset=event.target.closest('[data-reset]');
 if(reset){pendingPerson=null;pendingReset=reset.dataset.reset;pendingAccess=null;askFresh('Reset '+pendingReset+'’s authenticator? This signs them out everywhere and tells the owner. Enter 123456 for this preview.');}
 if(event.target.closest('[data-cancel]')){if(addForm)addForm.hidden=true;if(resetPanel)resetPanel.hidden=true;pendingReset='';pendingAccess=null;pendingPerson=null;document.querySelector('[data-add]')?.focus();}
});
document.querySelectorAll('[data-workspace]').forEach(input=>input.addEventListener('change',()=>{
 const proposed=input.checked;input.checked=!proposed;pendingAccess={input,proposed};pendingReset='';askFresh('Change workspace access? Enter your fresh code to save. Use 123456 in this preview.');
}));
let pendingPerson=null;
addForm?.addEventListener('submit',e=>{e.preventDefault();pendingPerson=document.querySelector('#person-name').value;pendingReset='';pendingAccess=null;askFresh('Add '+pendingPerson+' to Severin’s workspace? Enter 123456 in this preview.');});
document.querySelector('[data-confirm-reset]')?.addEventListener('click',()=>{
 if(document.querySelector('#admin-code').value!=='123456'){say('That code did not work. Use 123456 for this preview.');return;}
 if(pendingPerson){const card=document.createElement('div');card.className='card pad stack';const h=document.createElement('h3');h.textContent=pendingPerson;const note=document.createElement('p');note.className='meta';note.textContent='Severin’s workspace · Invite ready';card.append(h,note);document.querySelector('#admin-people').append(card);say(pendingPerson+' added. Their sample invite is ready.');pendingPerson=null;addForm.hidden=true;}
 else if(pendingAccess){pendingAccess.input.checked=pendingAccess.proposed;say('Workspace access updated.');pendingAccess=null;}
 else {say(pendingReset+'’s authenticator reset. Their devices are signed out and the owner is notified.');}
 resetPanel.hidden=true;document.querySelector('[data-add]').focus();
});

// Show the same settings surface with the workspace's selected sign-in method.
const method = new URLSearchParams(location.search).get('method');
if (method === 'relay' || method === 'local') {
 const allOut=document.querySelector('a[href="sign-out-everywhere.html"]');
 if(allOut)allOut.href='sign-out-everywhere.html?method='+method;
 if(location.pathname.endsWith('/sign-out-everywhere.html')){
  document.querySelector('a[href="sign-in.html"]').href=method==='local'?'local.html':'relay.html';
  document.querySelector('a[href="settings.html"]').href='settings.html?method='+method;
  if(method==='local'){
   document.querySelector('.d-why').textContent='This device will need to sign in again.';
   document.querySelector('.d-action h2').textContent='1 device';
   document.querySelectorAll('.card-row')[1].hidden=true;
  }
 }

 const settingsLink = document.querySelector('a[href="settings.html"]');
 if(settingsLink) settingsLink.href='settings.html?method='+method;
 if(location.pathname.endsWith('/settings.html')) {
  const heading=document.querySelector('.d-action h2');
  heading.textContent=method==='relay'?'severin relay':'Open from orch';
  heading.nextElementSibling.textContent=method==='relay'?'severin relay manages sign-in and people for this workspace.':'Opening the dashboard from orch signs you in without a password.';
  const invite=document.querySelector('a[href="fresh-code.html"]');
  if(method==='relay'){invite.href='relay-admin.html';invite.textContent='Manage people on relay';}
  if(method==='local'){invite.hidden=true;document.querySelectorAll('.d-action .card')[0].querySelectorAll('.card-row')[1].hidden=true;}
  document.querySelectorAll('[data-device] .meta').forEach((e,i)=>e.textContent=(i?'Used yesterday':'This device')+' · '+(method==='relay'?'severin relay':'Open from orch'));
  if(method==='local')document.querySelectorAll('[data-device]')[1].hidden=true;
 }
}
