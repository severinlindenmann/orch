/* ORCH-4228 draft B: Spaces are a place of their own in the bottom bar, across workspaces; a Space opens on its own screen. */
(function () {
'use strict';
const S = window.S, { esc, ic } = S;

function card(s) {
  const n = S.openOf(s.id).length;
  return `<a class="w-card s-card ${n ? 's-hot' : ''}" href="#/space/${s.id}"><span class="s-cardtop">${S.sav(s, 'md')}<b>${esc(s.name)}</b>${ic('next', 'w-chev')}</span><p>${esc(s.goal)}</p><span class="s-facts">${n ? `<span class="s-wait">${S.waiting(n)}</span>` : ''}${S.facts(s).map(f => `<span>${f}</span>`).join('')}</span></a>`;
}
function scrSpaces(empty) {
  const groups = empty ? '' : S.WS.filter(w => S.spacesOf(w.id).length).map(w => `<h3 class="w-glabel">${esc(w.name)}${w.offline ? ` · <span class="w-warn">Computer not reachable</span>` : ''}</h3>${S.spacesOf(w.id).map(card).join('')}`).join('');
  const none = '<div class="w-empty"><h2>No Spaces yet</h2><p>A Space is one place for a bigger topic, such as a trip or a launch. Make the first one in the dashboard on your computer.</p></div>';
  return `<div class="w-scr"><header class="w-nb"><div class="w-nbrow"></div><h1 class="w-lt">Spaces</h1></header><div class="w-body">${groups || none}<p class="w-foot"></p></div>${S.tabs('spaces')}</div>`;
}
function scrSpace(id) {
  const s = S.space(id), w = S.ws(s.ws), ids = S.openOf(s.id);
  const chat = `<div class="w-card"><a class="w-row" href="#/space/${s.id}/chat"><span class="w-av md w-hue-${s.hue}">${ic('chats')}</span><span class="w-rc"><span class="w-r1"><b>${s.lead ? 'Chat with the lead helper' : 'Chat'}</b></span><span class="w-r2"><span class="w-pv">Plan, ask, hear what is done</span></span></span>${ic('next', 'w-chev')}</a></div>`;
  return `<div class="w-scr"><header class="w-nb"><div class="w-nbrow">${S.backLink('#/spaces', 'Spaces')}</div></header><div class="w-body">${S.banner(w)}
  <div class="s-hero">${S.sav(s, 'xl')}<h1>${esc(s.name)}</h1><p>${esc(s.goal)}</p><div class="s-facts">${[esc(w.name), ...S.facts(s)].map(f => `<span>${f}</span>`).join('')}</div></div>
  ${chat}<h3 class="w-needh">Needs you</h3>${S.needList(ids, 'Nothing needs you here.', { inSpace: true })}<p class="w-foot"></p></div></div>`;
}
function scrChat(id) {
  const s = S.space(id), w = S.ws(s.ws);
  return `<div class="w-scr w-chat">${S.chatHead(s, '#/space/' + s.id, '')}${S.banner(w, true)}${S.thread(s)}${S.composer(s)}</div>`;
}
function scrWs(id) {
  const n = S.spacesOf(S.ws(id).id).length;
  return S.scrWs(id, { top: n ? `<div class="w-card"><a class="w-cell" href="#/spaces"><span>Spaces</span><em>${n}</em>${ic('next', 'w-chev')}</a></div>` : '' });
}

S.start({
  letter: 'B', title: 'A place of their own',
  intro: 'The bottom bar gets a fourth place, Spaces, with every Space from every workspace. A Space opens on its own screen: what needs you first, the chat one tap away.',
  tabs: [['needs', '#/needs', 'Needs you', () => S.open().length], ['spaces', '#/spaces', 'Spaces'], ['home', '#/', 'Workspaces'], ['inbox', '#/inbox', 'Inbox']],
  qHref: q => q.space ? `#/space/${q.space}` : '#/needs',
  replyHref: q => q.space && S.space(q.space).lead ? `#/space/${q.space}/chat?reply=${q.id}` : '',
  route: (seg, q) => seg[0] === 'spaces' ? scrSpaces(q.get('empty')) : seg[0] === 'space' ? (seg[2] === 'chat' ? scrChat(seg[1]) : scrSpace(seg[1])) : seg[0] === 'ws' ? scrWs(seg[1]) : seg.length ? null : scrSpaces(),
  index: [
    ['The list', [['Spaces, every workspace', '#/spaces'], ['No Spaces yet', '#/spaces?empty=1']]],
    ['One Space', [['The Space', '#/space/winter'], ['Chat', '#/space/winter/chat'], ['Chat, from the start', '#/space/winter/chat?at=top'], ['Answer in your own words', '#/space/winter/chat?reply=q1']]],
    ['Nothing there yet', [['Nothing needs you', '#/space/trip'], ['Nothing said yet', '#/space/trip/chat']]],
    ['Computer not reachable', [['The Space', '#/space/wengen'], ['Chat', '#/space/wengen/chat']]],
    ['Bottom bar', [['Needs you, every workspace', '#/needs'], ['Workspaces', '#/home'], ['A workspace', '#/ws/fern'], ['Inbox', '#/inbox']]]
  ]
});
})();
