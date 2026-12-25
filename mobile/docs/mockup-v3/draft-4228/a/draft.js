/* ORCH-4228 draft A: Spaces live inside each workspace; a Space has two parts, Chat and Needs you. */
(function () {
'use strict';
const S = window.S, { esc } = S;

function status(s) {
  const n = S.openOf(s.id).length;
  if (S.ws(s.ws).offline) return '<span class="w-st w-warn">Computer not reachable</span>';
  if (n) return `<span class="w-st w-st-ask">${S.waiting(n)}</span>`;
  if (!s.lead) return '<span class="w-st">No lead helper yet</span>';
  return s.working ? `<span class="w-st w-st-work">${s.working === 1 ? "1 helper working" : s.working + " helpers working"}</span>` : '<span class="w-st">Nothing waits</span>';
}
function spaceRow(s) {
  const n = S.openOf(s.id).length;
  return `<a class="w-row" href="#/space/${s.id}">${S.sav(s)}<span class="w-rc"><span class="w-r1"><b>${esc(s.name)}</b><time class="${n ? 'hot' : ''}">${s.time}</time></span><span class="w-r15">${status(s)}</span><span class="w-r2"><span class="w-pv one">${esc(s.goal)}</span></span></span></a>`;
}
function scrWs(id) {
  const list = S.spacesOf(S.ws(id).id);
  return S.scrWs(id, { top: list.length ? `<h3 class="w-glabel">Spaces</h3><div class="w-card">${list.map(spaceRow).join('')}</div><h3 class="w-glabel">Chats</h3>` : '' });
}
function scrSpace(id, tab) {
  const s = S.space(id), w = S.ws(s.ws), ids = S.openOf(s.id), n = ids.length;
  const seg = `<div class="s-segbar"><nav class="w-seg" aria-label="Parts of this Space"><a class="${tab === 'chat' ? 'on' : ''}" href="#/space/${s.id}">Chat</a><a class="${tab === 'needs' ? 'on' : ''}" href="#/space/${s.id}/needs">Needs you${n ? `<span class="w-ub">${n}</span>` : ''}</a></nav></div>`;
  const about = `<div class="s-goal"><b>${esc(s.goal)}</b><span>${S.facts(s).join(' · ')}</span></div>`;
  const body = tab === 'chat' ? S.thread(s) + S.composer(s)
    : `<div class="w-body">${S.needList(ids, 'Nothing needs you here.', { inSpace: true })}</div>`;
  return `<div class="w-scr w-chat">${S.chatHead(s, '#/ws/' + s.ws, '')}${about}${seg}${S.banner(w, true)}${body}</div>`;
}

S.start({
  letter: 'A', title: 'Inside each workspace',
  intro: 'Spaces sit at the top of their workspace. A Space opens with two parts side by side: Chat and Needs you.',
  qHref: q => q.space ? `#/space/${q.space}/needs` : '#/needs',
  replyHref: q => q.space && S.space(q.space).lead ? `#/space/${q.space}?reply=${q.id}` : '',
  route: (seg) => seg[0] === 'ws' ? scrWs(seg[1]) : seg[0] === 'space' ? scrSpace(seg[1], seg[2] === 'needs' ? 'needs' : 'chat') : null,
  index: [
    ['The list', [['Workspaces', '#/'], ['Fernscout: its Spaces on top', '#/ws/fern']]],
    ['One Space', [['Chat', '#/space/winter'], ['Chat, from the start', '#/space/winter?at=top'], ['Needs you', '#/space/winter/needs'], ['Answer in your own words', '#/space/winter?reply=q1']]],
    ['Nothing there yet', [['Nothing said yet', '#/space/trip'], ['Nothing needs you', '#/space/app/needs']]],
    ['Computer not reachable', [['The workspace', '#/ws/huber'], ['Chat', '#/space/wengen'], ['Needs you', '#/space/wengen/needs']]],
    ['Bottom bar', [['Needs you, every workspace', '#/needs'], ['Inbox', '#/inbox']]]
  ]
});
})();
