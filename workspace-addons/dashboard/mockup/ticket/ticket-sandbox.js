// ORCH-4383 (built from draft A): the folders and addresses the sandbox stopped the helper at. ticket-working.html with
// ?sandbox=ask (two places), ?sandbox=problem (a folder that is gone, one no ticket may open) or ?sandbox=allowed.
// &who=member (ORCH-6767): someone who is not the owner reads why the buttons are grey.
// Parts of the master kit only. Mockup only: nothing is stored.
(()=>{
const show=new URLSearchParams(location.search).get('sandbox'),story=document.getElementById('story-loaded');if(!story||!['ask','problem','allowed'].includes(show))return;
const member=new URLSearchParams(location.search).get('who')==='member';
const btn=(text,kind,does)=>`<button type="button" class="btn ${kind} sm" data-sandbox="${does}"${member?' disabled':''}>${text}</button>`;
const row=(name,facts,why,buttons)=>`<div class="card-row" role="group" aria-label="${name}"><div class="grow"><h3>${name}</h3><p class="meta">${facts}</p>${why?`<p class="meta">${why}</p>`:''}</div><div class="actions">${buttons}</div></div>`;
const no=btn('Don’t allow','ghost','no'),yes=btn('Allow for this ticket','outline','yes'),photos='Your helper says: “Two photos of the new shop for the first page.”';
const asked=show==='problem'
  ?row('Folder “Shop photos”','Pictures/Shop photos · orch can’t find this folder any more. Was it moved, or is its disk unplugged?',photos,btn('Check again','outline','again')+no)
   +row('Folder “.ssh”','Holds keys of this computer. A ticket can’t be allowed to open it.','Your helper goes on without it.',btn('OK, hide this','ghost','no'))
  :row('Folder “Shop photos”','Pictures/Shop photos · look only, it can’t change or delete anything · opens when the helper starts next',photos,yes+no)
   +row('Address photos.example.com','Internet · what the helper knows from this ticket can also be sent there','Your helper says: “The shop keeps its cover pictures there.”',yes+no);
if(show==='allowed')[...story.querySelectorAll('.story-section')].find(s=>/Progress/.test(s.textContent)).insertAdjacentHTML('afterend',`<section class="story-section"><div class="section-head"><h2>Allowed for this ticket</h2><span class="meta">Ends when the ticket is done</span></div><div class="card">${member?'<div class="card-row"><p>Only the owner can take this back. Ask the owner.</p></div>':''}${row('Folder “Shop photos”','Pictures/Shop photos · look only · allowed by Anna, 12:31','',btn('Take back','ghost','back'))}</div></section>`);
else story.insertAdjacentHTML('afterbegin',`<section class="card attention" aria-labelledby="sandbox-ask"><div class="card-h"><div class="grow"><p class="eyebrow">Your answer</p><h2 id="sandbox-ask">May your helper use these for this ticket?</h2><p class="meta">orch stopped it at 2 places outside this workspace. It goes on with the other tasks meanwhile.</p>${member?'<p>Only the owner can answer this. Ask the owner.</p>':''}</div></div>${asked}<div class="card-row"><p class="meta">Only for this ticket, until it is done. If you don’t allow it, your helper goes on without it.</p></div></section>`);
const said={yes:'Allowed for this ticket',no:'Not allowed. The helper goes on without it.',back:'Taken back'};
story.addEventListener('click',e=>{const b=e.target.closest('[data-sandbox]');if(!b||!said[b.dataset.sandbox])return;const box=b.closest('section');b.closest('.card-row').remove();if(!box.querySelector('[data-sandbox]'))box.remove();UI.toast(said[b.dataset.sandbox])});
})();
