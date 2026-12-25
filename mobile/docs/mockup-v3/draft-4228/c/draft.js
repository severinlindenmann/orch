/* ORCH-4228 draft C: a Space is a row among the chats of its workspace and opens straight into its chat. What needs you is pinned on top. */
(function () {
'use strict';
const S = window.S, { esc, ic } = S;

function status(s) {
  const n = S.openOf(s.id).length;
  if (S.ws(s.ws).offline) return '<span class="w-st w-warn">Computer not reachable</span>';
  if (n) return `<span class="w-st w-st-ask">${S.waiting(n)}</span>`;
  if (!s.lead) return '<span class="w-st">No lead helper yet</span>';
  return s.working ? `<span class="w-st w-st-work">${s.working === 1 ? "1 helper working" : s.working + " helpers working"}</span>` : '<span class="w-st">Lead helper</span>';
}
function spaceRow(s) {
  const n = S.openOf(s.id).length;
  return `<a class="w-row" href="#/space/${s.id}">${S.sav(s)}<span class="w-rc"><span class="w-r1"><b>${esc(s.name)}</b><time class="${n ? 'hot' : ''}">${s.time}</time></span><span class="w-r15"><span class="w-key">Space</span>${status(s)}</span><span class="w-r2"><span class="w-pv one">${esc(s.goal)}</span></span></span></a>`;
}
const scrWs = id => S.scrWs(id, { pinned: S.spacesOf(S.ws(id).id).map(spaceRow).join('') });

function sheet(s, kind) {
  const close = `<button class="w-sheetcancel" data-act="go" data-href="#/space/${s.id}">Close</button>`;
  if (kind === 'needs') return `<div class="w-scrim"><div class="w-sheet s-sheet" role="dialog" aria-label="Needs you in ${esc(s.name)}"><h3>Needs you in ${esc(s.name)}</h3>${S.needList(S.openOf(s.id), 'Nothing needs you here.', { inSpace: true })}${close}</div></div>`;
  if (kind === 'about') return `<div class="w-scrim"><div class="w-sheet s-sheet" role="dialog" aria-label="About ${esc(s.name)}"><h3>${esc(s.name)}</h3><div class="s-about"><p>${esc(s.goal)}</p><div class="s-facts">${[esc(S.ws(s.ws).name), ...S.facts(s)].map(f => `<span>${f}</span>`).join('')}</div></div>${close}</div></div>`;
  return '';
}
function scrSpace(id, q) {
  const s = S.space(id), w = S.ws(s.ws), ids = S.openOf(s.id), n = ids.length;
  const strip = n ? `<a class="s-strip" href="#/space/${s.id}?sheet=needs"><b>${S.waiting(n)}</b><span>${esc(S.QS[ids[0]].text)}</span>${ic('next', 'w-chev')}</a>` : '';
  return `<div class="w-scr w-chat">${S.chatHead(s, '#/ws/' + s.ws, '', `#/space/${s.id}?sheet=about`)}${strip}${S.banner(w, true)}${S.thread(s)}${S.composer(s)}${sheet(s, q.get('sheet'))}</div>`;
}

S.start({
  letter: 'C', title: 'A Space is a chat',
  intro: 'A Space is a row among the chats of its workspace and opens straight into its chat. What needs you is pinned on top of the chat.',
  qHref: q => q.space ? `#/space/${q.space}?sheet=needs` : '#/needs',
  replyHref: q => q.space && S.space(q.space).lead ? `#/space/${q.space}?reply=${q.id}` : '',
  route: (seg, q) => seg[0] === 'ws' ? scrWs(seg[1]) : seg[0] === 'space' ? scrSpace(seg[1], q) : null,
  index: [
    ['The list', [['Workspaces', '#/'], ['Fernscout: Spaces among the chats', '#/ws/fern']]],
    ['One Space', [['Chat', '#/space/winter'], ['Chat, from the start', '#/space/winter?at=top'], ['Needs you', '#/space/winter?sheet=needs'], ['About the Space', '#/space/winter?sheet=about'], ['Answer in your own words', '#/space/winter?reply=q1']]],
    ['Nothing there yet', [['Nothing said yet', '#/space/trip']]],
    ['Computer not reachable', [['The workspace', '#/ws/huber'], ['Chat', '#/space/wengen'], ['Needs you', '#/space/wengen?sheet=needs']]],
    ['Bottom bar', [['Needs you, every workspace', '#/needs'], ['Inbox', '#/inbox']]]
  ]
});
})();
