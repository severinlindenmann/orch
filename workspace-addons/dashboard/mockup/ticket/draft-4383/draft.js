/* Draft for ORCH-4383: a step the limits stopped, and "Allow for this ticket". Not built. Sample data only.
   ?v=a (a question at the top of the ticket) or ?v=b (a list on the ticket); &show=ok, allowed, empty or problem.
   Draws into the real mockup page ticket-working.html, with parts of the master kit only. */
(async () => {
  const q = new URLSearchParams(location.search), v = q.get('v') === 'b' ? 'b' : 'a', state = ['ok', 'allowed', 'empty', 'problem'].includes(q.get('show')) ? q.get('show') : 'ok';
  const btn = (text, kind = 'outline') => `<button type="button" class="btn ${kind} sm">${text}</button>`;
  const item = (title, facts, why, actions) => `<div class="card-row"><div class="grow"><h3>${title}</h3><p class="meta">${facts}</p>${why ? `<p class="meta">${why}</p>` : ''}</div>${actions ? `<div class="actions">${actions}</div>` : ''}</div>`;
  const allow = btn('Allow for this ticket') + btn('Don’t allow', 'ghost');
  const photosWhy = 'Your helper says: “Two photos of the new shop for the first page.”', mailWhy = 'Your helper says: “The shop keeps its cover pictures there.”';
  const photos = item('Folder “Shop photos”', 'Pictures/Shop photos · look only, it can’t change or delete anything', photosWhy, allow);
  const mail = item('Address photos.example.com', 'Internet · what the helper knows from this ticket can also be sent there', mailWhy, allow);
  const gone = item('Folder “Shop photos”', 'Pictures/Shop photos · orch can’t find this folder any more. Was it moved, or is its disk unplugged?', photosWhy, btn('Check again') + btn('Don’t allow', 'ghost'));
  const keys = item('Folder “.ssh”', 'Holds keys of this computer. A ticket can’t be allowed to open it.', 'Your helper goes on without it.', btn('OK, hide this', 'ghost'));
  const got = item('Folder “Shop photos”', 'Pictures/Shop photos · look only · allowed by you at 12:31', '', btn('Take back', 'ghost'));
  const usual = item('This workspace and 3 addresses', 'What every ticket here may use', '', '<a class="btn ghost sm" href="../settings/settings-helper.html">Change in Settings</a>');

  const base = new URL('../ticket-working.html', location.href);
  let page = await (await fetch(base)).text();
  page = page.replace('<head>', `<head><base href="${base.href}">`);
  const doc = new DOMParser().parseFromString(page, 'text/html');
  const story = doc.getElementById('story-loaded'), progress = [...story.querySelectorAll('.story-section')].find(s => /Progress/.test(s.textContent));
  doc.querySelector('[data-key="ticket-addon-printer-0"]')?.remove();
  [...story.children].find(s => /Running previews/.test(s.textContent) && s.matches('.card'))?.remove();
  // The sample history of the page skips the photos; here the helper wants them.
  for (const p of story.querySelectorAll('.history-event')) if (/You skipped a task/.test(p.textContent)) p.remove();
  for (const p of story.querySelectorAll('.history-msg p')) if (/has not sent the photos/.test(p.textContent)) p.textContent = 'The plan is in Files. Next I send the test mail.';
  const blocked = state === 'ok' || state === 'problem', n = 2;
  if (state !== 'empty') {
    const task = [...progress.querySelectorAll('.task-row')].find(r => /Add photos/.test(r.textContent));
    const went = state === 'allowed';
    const title = task.querySelector('.task-title'); title.textContent = 'Add photos of the new shop';
    task.querySelector('.task-note').textContent = went ? 'Your helper is on it again since 12:31.' : 'Stopped at 12:24: the folder is outside this workspace.';
    task.lastElementChild.textContent = went ? '' : 'Waits for you';
    task.querySelector('.task-mark').textContent = '○';
    progress.querySelector('.section-head .meta').textContent = went ? '2 done · 2 in progress' : '2 done · 1 waits for you · 1 in progress';
  }
  if (v === 'a') {
    if (blocked) story.insertAdjacentHTML('afterbegin', `<section class="card attention" aria-labelledby="ask-h"><div class="card-h"><div class="grow"><p class="eyebrow">Your answer</p><h2 id="ask-h">May your helper use these for this ticket?</h2><p class="meta">orch stopped it at ${n} places outside this workspace. It goes on with the other tasks meanwhile.</p></div></div>${state === 'problem' ? gone + keys : photos + mail}<div class="card-row"><p class="meta">Only for this ticket, until it is done. If you don’t allow it, your helper goes on without it.</p></div></section>`);
    if (state === 'allowed') progress.insertAdjacentHTML('afterend', `<section class="story-section"><div class="section-head"><h2>Allowed for this ticket</h2><span class="meta">Ends when the ticket is done</span></div><div class="card">${got}</div></section>`);
  } else {
    const rows = state === 'ok' ? photos + mail : state === 'problem' ? gone + keys : state === 'allowed' ? got : '';
    const line = blocked ? `${n} stopped` : state === 'allowed' ? '1 allowed by you' : 'Nothing was stopped';
    progress.insertAdjacentHTML('afterend', `<section class="story-section"><div class="section-head"><h2>What this ticket may use</h2><span class="meta">${line}</span></div><div class="card">${rows}${usual}</div></section>`);
  }
  document.open(); document.write('<!doctype html>' + doc.documentElement.outerHTML); document.close();
})();
