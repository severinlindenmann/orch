'use strict';
// The sites the workspace's one browser is signed in to (ORCH-4537), on the Browser page: GET /api/browse/signins
// {on, shared, locked, sites} and POST /api/browse/signins {site, all} (one site, or every one). Linux and macOS (`shared`); only the
// owner gets it. In locked mode (ORCH-4538) that browser is off: the kept logins stay listed, no ticket uses them, and
// only all of them can be forgotten. Forgetting one site is one click; forgetting all asks once more in place (it cannot be undone).
const BROWSE_SIGNINS_EVERY = 10000;
// The one thing to know before the first sign-in: said at the browser while nothing is kept yet.
const BROWSE_FIRST_SIGNIN = 'Before your first sign-in: a site may ask for extra checks, or lock the account, because it sees a new computer.';
const browseSignins = {doc:null, at:0, busy:false, failed:false, error:'', forgetting:'', sure:false};

async function browseSigninsLoad() {
  const st = browseSignins;
  if (st.busy || st.forgetting) return;
  st.busy = true; st.at = Date.now();
  if (typeof ownerOnly === 'object') {  // only the owner sees them: nobody else asks (it was refused, seen only in the console)
    for (let i = 0; i < 20 && !ownerOnly.known; i++) await new Promise(done => setTimeout(done, 150));
    if (ownerOnly.may) { st.busy = false; return; }
  }
  let doc = null;
  try { const r = await fetch('/api/browse/signins', {cache:'no-store'}); if (r.ok) doc = await r.json(); } catch (e) { /* said on the page */ }
  st.busy = false;
  if (st.forgetting) return;                                        // the older answer still names what is going
  const was = JSON.stringify([st.doc, st.failed]);
  if (doc && Array.isArray(doc.sites)) { st.doc = doc; st.failed = false; } else st.failed = true;  // keep the last list
  if (was !== JSON.stringify([st.doc, st.failed])) render();
}
function browseSigninsFresh() {
  if (typeof fetch === 'function' && Date.now() - browseSignins.at > BROWSE_SIGNINS_EVERY) setTimeout(browseSigninsLoad, 0);
}
async function browseSigninsForget(site, all) {
  const st = browseSignins;
  if (st.forgetting) return;
  st.forgetting = all ? '*' : site; st.error = ''; st.sure = false; render();
  const not = 'The sign-in was not forgotten. Try again.';
  let sites = null, said = '';
  try {
    const r = await fetch('/api/browse/signins', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({site:all ? '' : site, all:!!all})});
    const text = await r.text();
    if (r.ok) sites = liveBrowseJSON(text)?.sites;
    else said = window.DashHelpers?.answerText ? window.DashHelpers.answerText(r.status, text, not).slice(0, 200) : text.slice(0, 200) || not;
  } catch (e) { said = 'The dashboard could not be reached. Try again.'; }
  st.forgetting = '';
  if (Array.isArray(sites)) {
    st.doc = {...st.doc, sites};
    window.orch?.toast?.(all ? 'Forgot every sign-in.' : 'Forgot the sign-in for ' + clean(site) + '.', 'ok');
  } else st.error = said || not;
  render();
}
// Nothing kept yet, as far as the page knows: the list's answer, else what the browser's list said (`screen.first`).
const browseFirstSignin = () => browseSignins.doc ? browseSignins.doc.shared === true && !browseSignins.doc.locked && !browseSignins.doc.sites.length : !!browseList.doc?.screen?.first;
const browseFirstNote = () => browseFirstSignin() ? h('p', {className:'meta', 'data-key':'browse-first-signin'}, BROWSE_FIRST_SIGNIN) : null;

// The card, or null where there is no shared browser (Windows) or it has not answered yet.
function browseSigninsCard() {
  const st = browseSignins, doc = st.doc;
  browseSigninsFresh();
  const card = (...body) => h('section', {className:'card pad stack', 'data-key':'browse-signins', 'aria-labelledby':'browse-signins-title'}, ...body);
  const title = n => h('h2', {id:'browse-signins-title'}, 'Signed-in sites', n ? h('span', {className:'muted'}, ' · ' + n) : null);
  if (!doc) return st.failed && browseList.doc?.screen ? card(title(0), stateNote('The signed-in sites did not load', 'The dashboard could not read them just now.', 'error',
    {label:'Try again', onClick:() => { browseSignins.failed = false; browseSigninsLoad(); }})) : null;
  if (!doc.shared) return null;
  const error = st.error ? h('p', {className:'meta bad', role:'alert', 'data-key':'browse-signins-error'}, clean(st.error)) : null;
  if (!doc.sites.length) return card(title(0),
    h('p', {'data-key':'browse-signins-none'}, 'No sign-in kept'),
    browseList.doc?.screen ? null : browseFirstNote(),            // with the browser on the page it is said there
    error);
  const all = st.forgetting === '*';
  return card(title(doc.sites.length),
    doc.locked ? null : h('p', {className:'meta'}, 'Every ticket can use these. A site that only remembers your visit can show up too.'),
    h('div', {className:'stack-sm', role:'list', 'aria-label':'Signed-in sites', 'data-key':'browse-signins-list'}, doc.sites.map(site =>
      h('div', {className:'list-row', role:'listitem', 'data-key':'browse-signin-' + site},
        h('span', {className:'grow', title:site}, clean(site)),
        doc.locked ? null : h('button', {type:'button', className:'btn ghost sm', 'data-signin-act':'forget', 'data-site':site, 'data-key':'browse-signin-forget-' + site,
          'aria-label':'Forget sign-in for ' + site, disabled:!!st.forgetting, 'aria-busy':st.forgetting === site ? 'true' : null},
          st.forgetting === site ? h('span', {className:'spinner', 'aria-hidden':'true'}) : null, st.forgetting === site ? 'Forgetting…' : 'Forget sign-in')))),
    st.sure ? h('div', {className:'stack-sm', role:'group', 'aria-label':'Forget every sign-in', 'data-key':'browse-signins-sure'},
        h('p', {className:'meta'}, 'You would sign in again on every site.'),
        h('div', {className:'row'}, h('button', {type:'button', className:'btn danger sm', 'data-signin-act':'all', 'data-key':'browse-signins-all-yes'}, 'Forget all'),
          h('button', {type:'button', className:'btn ghost sm', 'data-signin-act':'keep', 'data-key':'browse-signins-keep'}, 'Cancel')))
      : h('div', {className:'row', 'data-key':'browse-signins-actions'}, h('button', {type:'button', className:'btn outline sm', 'data-signin-act':'ask-all', 'data-key':'browse-signins-all', disabled:!!st.forgetting, 'aria-busy':all ? 'true' : null},
        all ? h('span', {className:'spinner', 'aria-hidden':'true'}) : null, all ? 'Forgetting…' : 'Forget all')),
    error);
}
if (typeof document === 'object' && document.addEventListener) {
  document.addEventListener('click', event => {
    const b = event.target?.closest?.('[data-signin-act]');
    if (!b || b.disabled) return;
    const act = b.dataset.signinAct;
    if (act === 'forget') return browseSigninsForget(b.dataset.site, false);
    if (act === 'all') return browseSigninsForget('', true);
    browseSignins.sure = act === 'ask-all';
    render();
  });
}
if (typeof module === 'object' && module.exports) module.exports = {BROWSE_FIRST_SIGNIN, BROWSE_SIGNINS_EVERY, browseSignins, browseSigninsLoad, browseSigninsForget, browseSigninsCard, browseFirstNote};
