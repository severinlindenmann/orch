// ORCH-4500 drafts A, B, C (round 1) and D, E, F, G (round 2: C's list in four other places, C's ticket page).
// A space on a new ticket, and the line after Save. Mockup only: nothing is saved.
// Screen 1 (x-new.html) keeps the chosen space and hands it to screen 2 (x-ticket.html?space=auto|none|<space>).
(() => {
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const SPACES = {
  website: {icon: '🌐', name: 'Website relaunch'},
  support: {icon: '💬', name: 'Customer support'},
  hiring: {icon: '👥', name: 'Hiring 2027'},
  close: {icon: '📅', name: 'Year-end close'},
};
const draft = document.body.dataset.draft, screen = document.body.dataset.screen;
const mk = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };

// ---------- screen 1: New ticket ----------
if (screen === 'new') {
  let pick = 'auto';
  window.d4500After = () => draft + '-ticket.html?space=' + pick;
  const hint = $('[data-space-hint]');
  const choose = value => {
    pick = value;
    if (hint) hint.hidden = value !== 'auto';
    $$('[data-space]').forEach(b => {
      const on = b.dataset.space === value;
      b.setAttribute('aria-checked', String(on));
      if (b.classList.contains('chip-btn')) b.classList.toggle('sel', on);
      const ck = $('.ck', b); if (ck) ck.hidden = !on;
    });
    const now = $('[data-space-now]');
    if (now) now.textContent = $('[data-space="' + value + '"]').dataset.label;
    // round 2: the button shows the chosen space's own picture (D shows none until a space is chosen)
    const ico = $('[data-space-ico]');
    if (ico) { ico.dataset.plain ??= ico.innerHTML; const sp = SPACES[value]; if (sp) ico.textContent = sp.icon; else ico.innerHTML = ico.dataset.plain; ico.hidden = !ico.firstChild; }
  };
  // round 2: the list closes on a click elsewhere and on Escape
  const lists = $$('details.d4500-menu');
  document.addEventListener('click', e => lists.forEach(m => { if (m.open && !m.contains(e.target)) m.open = false; }));
  document.addEventListener('keydown', e => { if (e.key === 'Escape') lists.forEach(m => { if (m.open) { m.open = false; $('summary', m).focus(); } }); });
  $('[data-space-select]')?.addEventListener('change', e => choose(e.target.value));
  $$('[data-space]').forEach(b => b.addEventListener('click', () => {
    choose(b.dataset.space);
    const menu = b.closest('details'); if (menu) { menu.open = false; $('summary', menu).focus(); }
  }));
  // B: the row is one radio group, arrow keys move the choice
  $('.d4500-row')?.addEventListener('keydown', e => {
    const step = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[e.key]; if (!step) return;
    const all = $$('.d4500-row [data-space]'), i = all.indexOf(document.activeElement); if (i < 0) return;
    e.preventDefault(); const next = all[(i + step + all.length) % all.length]; next.focus(); choose(next.dataset.space);
  });
  return;
}
if (screen !== 'ticket') return;

// ---------- screen 2: the ticket after Save ----------
const asked = new URLSearchParams(location.search).get('space') || 'auto';
const look = 'defg'.includes(draft) ? 'c' : draft;  // round 2 keeps C's ticket page
const SPACE_PAGE = '../../spaces/space.html';
const X = '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';
let state;
const begin = which => {
  if (which === 'orch') state = {which, space: 'website', by: 'orch', line: 'added', events: [['Added to the space Website relaunch by orch', 'today 12:32']]};
  else if (which === 'hand') { const id = SPACES[asked] ? asked : 'support'; state = {which, space: id, by: 'hand', line: null, events: [['lume · Added to the space ' + SPACES[id].name, 'today 12:32']]}; }
  else state = {which, space: null, by: null, line: null, events: []};
  render();
};
const undo = () => {
  state.events.unshift(['lume · Taken out of the space ' + SPACES[state.space].name, 'just now']);
  state.space = null; state.line = 'out'; render();
};
const closeLine = () => { state.line = null; render(); };
const spaceLink = () => { const a = mk('a', '', SPACES[state.space].name); a.href = SPACE_PAGE; return a; };
const addedText = () => { const t = mk('span', 'grow'); t.append('Added to the space ', spaceLink(), '.'); return t; };
const button = (cls, text, on) => { const b = mk('button', 'btn ' + cls, text); b.type = 'button'; b.onclick = on; return b; };

function render() {
  const sp = state.space && SPACES[state.space];
  // the ticket names its space under Properties
  const row = $('[data-space-row]'); row.hidden = !sp;
  if (sp) { $('[data-space-icon]').textContent = sp.icon; $('[data-space-name]').textContent = sp.name; }
  // Activity keeps what happened
  $('[data-space-events]').replaceChildren(...state.events.map(([what, when]) => {
    const ev = mk('div', 'ticket-event'); ev.append(mk('p', '', what), mk('time', 'meta', when)); return ev;
  }));
  $('[data-activity-count]').textContent = String(1 + state.events.length);
  $$('[data-case]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.case === state.which)));

  // A: a slim bar on top of the ticket page
  const top = $('[data-line-top]'); top.replaceChildren();
  if (look === 'a' && state.line) {
    const bar = mk('div', 'banner slim ' + (state.line === 'added' ? 'info' : '')); bar.setAttribute('role', 'status');
    if (state.line === 'added') bar.append(mk('span', '', sp.icon), addedText(), button('sm', 'Undo', undo));
    else bar.append(mk('span', 'grow', 'Taken out of the space.'));
    const x = button('ghost sm icon', '', closeLine); x.innerHTML = X; x.setAttribute('aria-label', 'Close'); bar.append(x);
    bar.firstChild.setAttribute?.('aria-hidden', state.line === 'added' ? 'true' : 'false');
    top.append(bar);
  }
  // B: the kit's toast with Undo; this one stays until it is closed (the kit's own goes after 5 s)
  if (look === 'b') {
    $('#ui-toasts')?.replaceChildren();
    if (state.line === 'added') { const box = UI.toast('Added to the space ' + sp.name + '.', () => setTimeout(undo)); box.remove = () => {}; }
    else if (state.line === 'out') UI.toast('Taken out of the space.');
    UI.toastPlace?.();
  }
  // C: the line sits in the head of the ticket, where the space is named
  const head = $('[data-head-space]'); head.replaceChildren(); head.hidden = true;
  if (look === 'c' && (sp || state.line)) {
    head.hidden = false; head.setAttribute('role', 'status');
    if (state.line === 'added') head.append(mk('span', '', sp.icon), addedText(), button('outline sm', 'Undo', undo));
    else if (state.line === 'out') head.append(mk('span', '', 'Taken out of the space.'));
    else head.append(mk('span', '', sp.icon), spaceLink());
    head.firstChild.classList.contains('grow') || head.querySelector('.grow')?.classList.remove('grow');
  }
}

// the saved page has no script of its own: tabs and the preview controls
$$('[role=tab]').forEach(tab => tab.addEventListener('click', () => {
  $$('[role=tab]').forEach(t => { const on = t === tab; t.setAttribute('aria-selected', String(on)); t.tabIndex = on ? 0 : -1; $('#' + t.getAttribute('aria-controls')).hidden = !on; });
}));
$$('[data-case]').forEach(b => b.onclick = () => begin(b.dataset.case));
begin(asked === 'auto' ? 'orch' : asked === 'none' ? 'none' : 'hand');
})();
