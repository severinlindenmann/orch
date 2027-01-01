'use strict';
// Settings layout M (ORCH-4149, the owner's pick on ORCH-4146 q2, words approved on q3; tabs like draft C and no
// Can do now / Cannot do, owner on ORCH-4149 q4): every page of Settings is a tab on the left (SH_TABS, under four headings: SH_GROUPS, ORCH-5016). The first
// tab, Add-ons, is the Marketplace (ORCH-4319, the owner's pick B on ORCH-3575): ONE list of every add-on, grouped by
// where it comes from (Built in, From orch; orch's marketplace index gives each add-on's tier), a find box and
// All / On / Not added. Every row says where it comes from in words (no colour), opens in place for why and Remove,
// and ends in its switch, or Add when it is not here yet. "What helpers may do" (#settings/rules) is draft C's table.
// Mockup: workspace-addons/dashboard/mockup/settings/settings.html. Looks: master widgets.css "Add-on list" (gallery: Settings home).

// The pages of Settings under four headings (ORCH-5016, option A: same pages and addresses, sorted): [heading, pages].
// home is the add-on list. The add-on with the phone panel gets its own entry after it (settings.js adds it); Sign-in
// and Inbox are left out of a saved snapshot. Safety rules is the last card of
// "What helpers may do" (ORCH-4802), no page of its own.
const SH_GROUPS = [
  ['Add-ons', ['home', 'inbox']],
  ['Helpers', ['agent', 'rules', 'limits', 'computers']],
  ['This workspace', ['general', 'people', 'signin', 'notify', 'copies']],
  ['Help', ['problems', 'about']],
];
const SH_TABS = SH_GROUPS.flatMap(g => g[1]);
// What a page is called in the list where its page name would repeat its heading.
const SH_TAB_NAMES = {home:'All add-ons', general:'Name and look'};
// The pages of Settings: [address, name, line]
const SH_PAGES = {
  agent:['Your helper', 'Which program does the work and what it needs.'],
  rules:['What helpers may do', 'What a helper does without asking, and when it asks you first.'],
  limits:['Limits', 'Every cap in one place: helpers, money, this computer.'],
  computers:['Computers', 'Other computers of yours that take waiting build work.'],
  safety:['Safety rules', 'What no helper may ever touch, whatever else you allow.'],
  notify:['Notifications', 'What your phone is told about, and quiet hours.'],
  copies:['Working copies', 'Several helpers at once, each in its own copy of your folder.'],
  people:['People', 'Who works here and what each one may do.'],
  signin:['Sign-in', 'How you open this dashboard from other devices.'],
  problems:['Report a problem', 'A log that helps a helper find out what went wrong.'],
  general:['This workspace', 'Name, description, tags, icon and folder.'],
  about:['About & updates', 'Version, updates, tools.'],
  addons:['Add-ons', 'Every add-on, where it comes from, and its switch.'],
  inbox:['Inbox', 'One switch and level per source.'],
};
// Where an add-on comes from: [tier, group name, group line, the words on each row]. 'folder': added from a folder
// on this computer (not in orch's index).
const SH_TIERS = [
  ['built-in', 'Built in', 'Part of orch. They update with orch. You can turn one off, but not remove it.', 'Built in'],
  ['orch', 'From orch', 'Made by orch and shipped with it. Added with one click.', 'From orch'],
  ['folder', 'From a folder', 'Added from a folder on this computer. Not checked by orch.', 'From a folder, not checked by orch'],
  ['link', 'From your sources', 'Added from a git link. Not checked by orch.', 'From a link, not checked by orch'],
  ['own', 'Made here', 'Made in this workspace by a helper. Your team gets them with the workspace.', 'Made here, not checked by orch'],
];
const SH_FILTERS = [['all', 'All'], ['on', 'On'], ['none', 'Not added']];
const SH_FIND = 'For example: back up my tickets, answer from my phone';
let shFilter = 'all', shQuery = '', shOpen = null;

// One add-on of the workspace or the catalogue, by its name or by its native card ('panel:phone'): installed first.
function shFind(settings, spec) {
  const hit = a => a && (spec.startsWith('panel:') ? a.panel === spec.slice(6) : a.name === spec);
  return array(settings?.addons).find(hit) || array(settings?.available).find(hit) || null;
}
const shTier = a => a.tier === 'built-in' || a.tier === 'orch' ? a.tier : a.link ? 'link' : a.own ? 'own' : 'folder';
// Every add-on of the workspace with its state: on | off | none (not added: shipped, not here yet).
function shAddons(settings) {
  const out = [], seen = new Set();
  const row = (a, state, label) => ({name:a.name, label, line:String(a.description || ''), state, tier:shTier(a), why:String(a.tier_why || ''),
    suggested:a.suggested === true, preview:a.preview === true || a.dashboard?.stage === 'preview', removable:a.removable !== false && shTier(a) !== 'built-in', addon:a});
  for (const a of array(settings?.addons)) {
    if (!a || a.name === 'dashboard' || seen.has(a.name)) continue;
    seen.add(a.name);
    // made here (ORCH-4321): new = ready to turn on, changed = needs a new yes, broken = not valid
    const own = a.own?.state;
    out.push(row(a, a.active ? 'on' : own === 'changed' || own === 'broken' ? own : own ? 'new' : 'off', rowLabel(a)));
  }
  for (const a of array(settings?.available)) {
    if (!a || a.name === 'dashboard' || seen.has(a.name)) continue;
    seen.add(a.name);
    out.push(row(a, 'none', capitalise(String(a.label || a.name))));
  }
  return out.sort((x, y) => x.label.localeCompare(y.label));
}
const shWords = r => [r.label, r.name, r.line, SH_TIERS.find(t => t[0] === r.tier)?.[3] || ''].join(' ').toLowerCase();
// The search words of what was typed: punctuation and filler words do not have to be in an add-on's text.
const SH_FILLER = new Set(['a', 'an', 'the', 'my', 'from', 'to', 'i', 'me', 'for']);
function shTerms(q) {
  const all = String(q || '').toLowerCase().split(/[\s,;:]+/).map(w => w.replace(/^[.!?]+|[.!?]+$/g, '')).filter(Boolean);
  const some = all.filter(w => !SH_FILLER.has(w));
  return some.length ? some : all;
}
const shHit = (r, q) => shTerms(q).every(w => shWords(r).includes(w));
const SH_SHOW = {all:() => true, on:r => r.state === 'on', none:r => r.state === 'none'};
// The control at the end of a row: Add when it is not here yet (the window asks about this one: its consent, one
// run), else its switch.
function shControl(r) {
  const busy = snapshot || !!window.addonJobLive?.();
  if (r.tier === 'own' && ['new', 'changed', 'broken'].includes(r.state)) return ownControl(r, busy);
  if (r.state === 'none') return h('button', {type:'button', className:'btn outline sm', 'data-action':'addon-catalog', 'data-name':r.name, 'data-key':'settings-add-' + r.name, 'aria-label':'Add ' + r.label, disabled:busy}, 'Add');
  const a = r.addon, on = r.state === 'on';
  return h('span', {className:'mkt-sw'}, switchBusy(a), addonOnWord(a),
    h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':on, 'aria-label':r.label + ' on or off', 'data-key':'settings-switch-' + r.name, 'data-action':'settings-addon', 'data-name':r.name, disabled:busy || settingsBusy.has('addon-' + r.name)}, on ? 'On' : 'Off'));
}
// What an open row shows: where it comes from and why, its settings, Remove (never for a built-in one).
function shRowBody(r) {
  if (r.tier === 'link') return lkRowBody(r);
  if (r.tier === 'own') return ownRowBody(r);
  const t = SH_TIERS.find(x => x[0] === r.tier);
  const lines = [h('strong', {}, t[3]), settingsText('p', {className:'meta'}, t[2]), r.why ? settingsText('p', {className:'meta', 'data-key':'settings-why-' + r.name}, 'Why: ' + r.why + '.') : null];
  const installed = r.state !== 'none';
  const acts = [installed ? h('a', {className:'btn outline sm', href:addonSettingsPlace(r.name), 'data-key':'settings-open-' + r.name}, 'Its settings') : null,
    installed && r.removable && !snapshot ? h('button', {type:'button', className:'btn ghost sm', 'data-action':'addon-remove', 'data-name':r.name, 'data-key':'settings-remove-' + r.name, disabled:settingsBusy.has('addon-' + r.name)}, 'Remove ' + r.label) : null].filter(Boolean);
  return h('div', {className:'mkt-row-b', id:'settings-row-body-' + r.name}, h('div', {className:'mkt-src-box'}, lines), acts.length ? h('div', {className:'actions mkt-acts'}, acts) : null);
}
function shRow(r) {
  const open = shOpen === r.name;
  const tags = [r.preview ? h('span', {className:'chip outline'}, 'Preview') : null, r.suggested && r.state === 'none' ? h('span', {className:'chip outline'}, 'Suggested') : null,
    backupNoneChip(r.addon), lkUpdates[r.name] ? h('span', {className:'chip warning', 'data-key':'settings-update-tag-' + r.name}, 'Update') : null,
    r.state === 'changed' ? h('span', {className:'chip warning', 'data-key':'own-changed-tag-' + r.name}, 'Changed') : null,
    r.state === 'new' ? h('span', {className:'chip info', 'data-key':'own-ready-tag-' + r.name}, 'Ready to turn on') : null];
  const t = SH_TIERS.find(x => x[0] === r.tier);
  const head = h('button', {type:'button', className:'mkt-row-a', 'aria-expanded':open, 'aria-controls':open ? 'settings-row-body-' + r.name : null, 'data-action':'settings-addon-open', 'data-name':r.name, 'data-key':'settings-row-open-' + r.name},
    h('span', {className:'chev', 'aria-hidden':'true'}),
    h('span', {className:'grow'}, h('span', {className:'mkt-row-n'}, settingsText('strong', {}, r.label), tags),
      settingsText('span', {className:'meta'}, r.line),
      // ORCH-4802: a built-in or orch add-on stands under a heading that says so; a row names its source only otherwise
      r.tier === 'built-in' || r.tier === 'orch' ? null : settingsText('span', {className:'mkt-src', 'data-key':'settings-src-' + r.name}, r.tier === 'link' ? lkFrom(r.addon.link) : t[3])));
  return h('div', {className:'mkt-row' + (open ? ' is-open' : ''), 'data-key':'settings-row-' + r.name, 'data-find':shWords(r), hidden:!shHit(r, shQuery)},
    h('div', {className:'mkt-row-h'}, head, shControl(r)), backupNoneLine(r.addon), open ? shRowBody(r) : null);
}
// the find box hides rows in place (no redraw while typing); a group with nothing left hides, and the page says so
function shFilterRows(root) {
  const q = shTerms(shQuery);
  for (const row of root.querySelectorAll('[data-find]')) row.hidden = !q.every(w => row.dataset.find.includes(w));
  for (const g of root.querySelectorAll('[data-tier-group]')) g.hidden = !g.querySelector('[data-find]:not([hidden])');
  const none = root.querySelector('[data-key="settings-none"]');
  if (none) {
    none.hidden = !!root.querySelector('[data-find]:not([hidden])');
    none.textContent = shQuery.trim() ? 'No add-on matches “' + shQuery.trim() + '”.' : 'No add-on here.';
  }
}
const settingsHomeLine = settings => { const list = shAddons(settings); return 'What ' + clean(state.workspace || 'this workspace') + ' can do: ' + list.length + ' add-ons, ' + list.filter(r => r.state === 'on').length + ' on.'; };
function settingsHomePage(settings) {
  const list = shAddons(settings);
  if (!SH_SHOW[shFilter]) shFilter = 'all';
  const shown = list.filter(SH_SHOW[shFilter]);
  const groups = SH_TIERS.map(([id, name, line]) => {
    const rows = shown.filter(r => r.tier === id);
    if (!rows.length) return null;
    return h('section', {className:'card mkt-group', 'data-key':'settings-tier-' + id, 'data-tier-group':id, 'aria-label':name, hidden:!rows.some(r => shHit(r, shQuery))},
      h('header', {className:'card-h mkt-group-h'}, h('h3', {}, name), settingsText('span', {className:'meta'}, line)), rows.map(shRow));
  });
  const find = h('input', {type:'search', className:'input', 'data-key':'settings-find', 'data-settings-find':'', placeholder:SH_FIND, 'aria-label':'Find an add-on', autocomplete:'off', spellcheck:'false', value:shQuery});
  const seg = h('div', {className:'segmented', role:'group', 'aria-label':'Show'}, SH_FILTERS.map(([k, label]) =>
    h('button', {type:'button', className:'btn', 'aria-pressed':shFilter === k, 'data-action':'settings-filter', 'data-filter':k, 'data-key':'settings-filter-' + k}, label)));
  const anyShown = shown.some(r => shHit(r, shQuery));
  return h('div', {className:'stack set-home', 'data-key':'settings-home'},
    typeof addonJobBanner === 'function' ? addonJobBanner() : null,
    ownBanners(list),
    h('div', {className:'mkt-tools'}, h('label', {className:'mkt-find'}, h('span', {className:'sr-only'}, 'Find an add-on'), find), seg),
    settingsText('p', {className:'meta', role:'status', 'data-key':'settings-none', hidden:anyShown}, shQuery.trim() ? 'No add-on matches “' + shQuery.trim() + '”.' : 'No add-on here.'),
    groups, lkGetMore());
}

// ---- Add-ons from a git link (ORCH-4320, the picked draft B): Get more > Add from a link > Read it > the card > Add.
// Every step is one click and runs `orch addon ...` as the person; nothing is added until Add on the card.
let lkOpen = false, lkText = '', lkBusy = '', lkCard = null, lkError = '';
const lkUpdates = {};  // name -> the change card of a newer version (after Look for an update)
const LK_PERMS = [['network', 'Internet addresses it talks to'], ['programs', 'Programs it runs'], ['reads', 'Folders it reads'], ['secrets', 'Keys it asks for']];
const lkFrom = link => 'From ' + String(link?.from || 'a link') + ', not checked by orch';
const lkNewIn = (card, kind) => array(card?.changes?.new_permissions?.[kind]);
function lkTouch(perms, card) {
  const rows = LK_PERMS.filter(([k]) => array(perms?.[k]).length).map(([k, label]) => h('li', {'data-key':'link-perm-' + k},
    settingsText('strong', {}, label), h('div', {className:'actions mkt-acts'}, array(perms[k]).flatMap(x => [
      settingsText('span', {className:'chip outline'}, String(x)),
      lkNewIn(card, k).includes(x) ? h('span', {className:'chip warning', 'data-key':'link-new-' + k}, 'New') : null]))));
  return h('div', {}, h('h4', {}, 'What it may touch'),
    rows.length ? h('ul', {className:'consent-list'}, rows) : settingsText('p', {className:'meta'}, 'Nothing outside its own folder, says its author.'),
    settingsText('p', {className:'meta'}, 'This list is what its author says. An add-on is a program that runs as you on this computer, so it can do more than the list says. Add it only if you trust who made it.'));
}
function lkCardView(c, acts) {
  const pk = array(c.packages);
  return h('div', {className:'stack', 'data-key':'link-card-' + c.name},
    h('div', {className:'banner attn', 'data-key':'link-not-checked'}, h('div', {className:'grow'},
      settingsText('strong', {}, lkFrom(c)), settingsText('p', {}, 'Version ' + String(c.version || '') + ' (' + String(c.short || '') + '). orch read it without running it and keeps this exact version. Nobody at orch looked at it.'))),
    h('div', {}, h('h4', {}, 'What it adds'), h('ul', {className:'consent-list'}, array(c.adds).map(a => h('li', {}, settingsText('strong', {}, a))),
      h('li', {}, settingsText('strong', {}, 'A skill for helpers'), h('details', {'data-key':'link-helper-text'}, h('summary', {}, 'Read what helpers get'), settingsText('pre', {className:'meta'}, String(c.helper_text || '')))))),
    lkTouch(c.permissions, c),
    settingsText('p', {className:'meta', 'data-key':'link-packages'}, pk.length ? 'Also installs: ' + pk.map(p => p.name + ' ' + p.version).join(', ') : 'Installs nothing else.'),
    acts);
}
function lkGetMore() {
  if (snapshot) return null;
  const steps = [['Paste the link', !!lkCard || lkBusy === 'read'], ['orch reads it', !!lkCard], ['You decide', false]];
  const now = lkCard ? 2 : lkBusy === 'read' ? 1 : 0;
  const body = !lkOpen ? null : h('div', {className:'mkt-row-b', id:'link-add-body'},
    h('ol', {className:'stepper', 'aria-label':'Steps'}, steps.map(([label, done], i) => h('li', {className:done ? 'done-s' : i === now ? 'now' : '', 'aria-current':i === now ? 'step' : null}, h('span', {className:'step-n'}, done ? '✓' : String(i + 1)), label))),
    lkCard ? lkCardView(lkCard, h('div', {className:'actions mkt-acts'},
      h('button', {type:'button', className:'btn primary sm', 'data-link-act':'add', 'data-key':'link-add', disabled:!!lkBusy}, lkBusy === 'add' ? 'Adding…' : 'Add'),
      h('button', {type:'button', className:'btn ghost sm', 'data-link-act':'clear', 'data-key':'link-clear', disabled:!!lkBusy}, 'Not now')))
      : h('div', {className:'field'}, h('label', {for:'link-input'}, 'Git link'),
        h('input', {id:'link-input', type:'url', className:'input', 'data-key':'link-input', 'data-link-input':'', value:lkText, placeholder:'https://github.com/…', autocomplete:'off', spellcheck:'false', disabled:!!lkBusy}),
        settingsText('p', {className:'meta'}, 'GitHub or your company’s git. orch fetches it with your own git sign-in, so private places work and orch never holds a password.'),
        h('div', {className:'actions mkt-acts'}, h('button', {type:'button', className:'btn primary sm', 'data-link-act':'read', 'data-key':'link-read', disabled:!!lkBusy}, lkBusy === 'read' ? 'Reading…' : 'Read it'))),
    lkError ? settingsText('p', {className:'meta warn', role:'alert', 'data-key':'link-error'}, lkError) : null);
  const head = h('button', {type:'button', className:'mkt-row-a', 'aria-expanded':lkOpen, 'aria-controls':lkOpen ? 'link-add-body' : null, 'data-link-act':'open', 'data-key':'link-open'},
    h('span', {className:'chev', 'aria-hidden':'true'}), h('span', {className:'grow'}, settingsText('strong', {}, 'Add from a link'), settingsText('span', {className:'meta'}, 'Paste a git link from GitHub or your company’s git.')));
  return h('section', {className:'card mkt-group', 'data-key':'settings-get-more', 'aria-label':'Get more'},
    h('header', {className:'card-h mkt-group-h'}, h('h3', {}, 'Get more'), settingsText('span', {className:'meta'}, 'From a place you trust.')),
    h('div', {className:'mkt-row' + (lkOpen ? ' is-open' : '')}, h('div', {className:'mkt-row-h'}, head), body));
}
// An open row of an add-on from a link: where it comes from, what it may touch, Look for an update, Go back, Remove.
function lkRowBody(r) {
  const l = r.addon.link || {}, up = lkUpdates[r.name], busy = lkBusy.endsWith(':' + r.name);
  const update = up ? h('div', {className:'banner attn', 'data-key':'link-update-' + r.name}, h('div', {className:'grow stack'},
    settingsText('strong', {}, 'Update available: version ' + String(l.version || '') + ' → ' + String(up.version || '')),
    h('ul', {className:'consent-list'}, array(up.changes?.lines).map(line => h('li', {}, h('div', {className:'actions mkt-acts'},
      /^NEW permission/.test(line) ? h('span', {className:'chip warning'}, 'New') : null, settingsText('strong', {}, String(line).replace(/^NEW permission: /, '')))))),
    settingsText('p', {className:'meta'}, 'Nothing updates by itself. The version you have stays on this computer, so going back is one click.'),
    h('div', {className:'actions mkt-acts'},
      h('button', {type:'button', className:'btn primary sm', 'data-link-act':'update', 'data-name':r.name, 'data-key':'link-update-go-' + r.name, disabled:!!lkBusy}, lkBusy === 'update:' + r.name ? 'Updating…' : 'Update'),
      h('button', {type:'button', className:'btn ghost sm', 'data-link-act':'later', 'data-name':r.name, 'data-key':'link-update-later-' + r.name, disabled:!!lkBusy}, 'Not now')))) : null;
  const acts = [
    !up ? h('button', {type:'button', className:'btn outline sm', 'data-link-act':'look', 'data-name':r.name, 'data-key':'link-look-' + r.name, disabled:!!lkBusy}, lkBusy === 'look:' + r.name ? 'Looking…' : 'Look for an update') : null,
    l.can_go_back ? h('button', {type:'button', className:'btn outline sm', 'data-link-act':'back', 'data-name':r.name, 'data-key':'link-back-' + r.name, disabled:!!lkBusy}, lkBusy === 'back:' + r.name ? 'Going back…' : 'Go back') : null,
    r.state !== 'none' ? h('a', {className:'btn outline sm', href:addonSettingsPlace(r.name), 'data-key':'settings-open-' + r.name}, 'Its settings') : null,
    !snapshot ? h('button', {type:'button', className:'btn ghost sm', 'data-action':'addon-remove', 'data-name':r.name, 'data-key':'settings-remove-' + r.name, disabled:busy || settingsBusy.has('addon-' + r.name)}, 'Remove ' + r.label) : null].filter(Boolean);
  return h('div', {className:'mkt-row-b', id:'settings-row-body-' + r.name},
    settingsText('p', {className:'meta', 'data-key':'link-version-' + r.name}, 'Version ' + String(l.version || '') + ' (' + String(l.commit || '') + '). An add-on is a program that runs as you on this computer.'),
    update, lkTouch(up ? up.permissions : l.permissions, up), h('div', {className:'actions mkt-acts'}, acts));
}
async function lkSend(args, key) {
  lkBusy = key; lkError = ''; render();
  const res = await act('addon.link', args);
  lkBusy = '';
  const out = res.ok ? res.state?.addon_link?.card : null;
  if (!res.ok && (key === 'read' || key === 'add')) lkError = res.text || 'That did not work. Nothing was changed.';
  else if (!res.ok) window.orch.toast(res.text || 'That did not work. Nothing was changed.', 'error');
  return out || null;
}
async function lkClick(el) {
  const what = el.dataset.linkAct, name = el.dataset.name;
  if (lkBusy && what !== 'open') return;
  if (what === 'open') { lkOpen = !lkOpen; render(); return; }
  if (what === 'clear') { lkCard = null; lkError = ''; render(); return; }
  if (what === 'later') { delete lkUpdates[name]; render(); return; }
  if (what === 'read') {
    lkText = String(document.querySelector('[data-link-input]')?.value || lkText).trim();
    if (!lkText) { lkError = 'Paste a git link first.'; render(); return; }
    lkCard = await lkSend({do:'read', link:lkText}, 'read');
  } else if (what === 'add' && lkCard) {
    const c = lkCard, done = await lkSend({do:'add', link:lkText, name:c.name, commit:c.commit, expect:c.hash}, 'add');
    if (done) { lkCard = null; lkText = ''; lkOpen = false; shOpen = c.name; window.orch.toast(c.title + ' is added and on.', 'ok'); }
  } else if (what === 'look') {
    const c = await lkSend({do:'look', name}, 'look:' + name);
    const have = shFind(state.settings, name)?.link?.commit;
    if (c && c.short === have) window.orch.toast(name + ' is up to date.', 'ok');
    else if (c) lkUpdates[name] = c;
  } else if (what === 'update' && lkUpdates[name]) {
    const done = await lkSend({do:'update', name, expect:lkUpdates[name].hash}, 'update:' + name);
    if (done) { delete lkUpdates[name]; window.orch.toast(name + ' is updated.', 'ok'); }
  } else if (what === 'back') {
    const done = await lkSend({do:'back', name}, 'back:' + name);
    if (done) window.orch.toast(name + ' went back to version ' + done.version + '.', 'ok');
  }
  render();
}
if (typeof document === 'object' && document?.addEventListener) {
  document.addEventListener('click', e => { const el = e.target?.closest?.('[data-link-act]'); if (el && !el.disabled) { e.preventDefault(); lkClick(el); } });
  document.addEventListener('input', e => { if (e.target?.matches?.('[data-link-input]')) lkText = String(e.target.value || ''); });
}
// ---- Add-ons made in this workspace (ORCH-4321, the picked draft B's "Made here"): a helper writes one in the
// workspace folder; a person reads its card and turns it on with one click. A change to its files turns it off
// here until someone says yes again; that card shows what changed and who changed it. Runs `orch addon ...` as
// the person (op addon.link, do own_read / own_on).
let ownBusy = '', ownError = {};
const ownCards = {};  // name -> the card read for it (what changed, who made it)
function ownMadeLine(m) {
  if (!m?.git) return 'Made in this workspace.';
  if (!m.commit) return 'Made in this workspace on this computer; not saved in git yet.';
  const line = 'Last changed by ' + m.by + ' in commit ' + m.commit + (m.when ? ' (' + m.when + ')' : '') + ': ' + m.subject;
  return m.saved ? line + '.' : line + '. Changed again on this computer since; not saved in git yet.';
}
function ownControl(r, busy) {
  if (r.state === 'broken') return settingsText('span', {className:'meta warn', 'data-key':'own-broken-' + r.name}, 'Not valid');
  if (shOpen === r.name) return null;  // its open card holds the one Turn on (one filled button on the page)
  const word = r.state === 'changed' ? 'Look at the change' : 'Turn on';
  return h('button', {type:'button', className:'btn ' + (r.state === 'changed' ? 'outline' : 'primary') + ' sm', 'data-own-act':'open', 'data-name':r.name, 'data-key':'own-open-' + r.name, disabled:busy || !!ownBusy}, word);
}
function ownBanners(list) {
  if (snapshot) return null;
  return list.filter(r => r.tier === 'own' && ['new', 'changed'].includes(r.addon.own?.state) && !r.addon.active).map(r => h('div', {className:'banner ' + (r.state === 'new' ? 'info' : 'attn'), 'data-key':'own-banner-' + r.name},
    h('div', {className:'grow'}, settingsText('strong', {}, r.label + (r.state === 'new' ? ' is ready to turn on.' : ' changed.')),
      settingsText('span', {}, r.state === 'new' ? ' A helper made it here.' : ' It is off here until you look at the change and say yes again.')),
    h('button', {type:'button', className:'btn outline sm', 'data-own-act':'open', 'data-name':r.name, 'data-key':'own-banner-open-' + r.name}, 'Look at it')));
}
function ownChanges(c) {
  const ch = c?.changes;
  if (!ch) return null;
  const files = [...array(ch.changed).map(f => ['changed', f]), ...array(ch.added).map(f => ['new', f]), ...array(ch.removed).map(f => ['removed', f])];
  return h('div', {'data-key':'own-changes-' + c.name}, h('h4', {}, 'What changed'),
    h('ul', {className:'consent-list'}, files.map(([w, f]) => h('li', {}, h('div', {className:'actions mkt-acts'}, settingsText('span', {className:'chip outline'}, w), settingsText('strong', {}, f)))),
      ch.helper_text_changed ? h('li', {}, settingsText('strong', {}, 'The instructions for every helper changed')) : null),
    array(ch.diff).length ? settingsText('pre', {className:'cmd-block-out', 'data-key':'own-diff-' + c.name}, array(ch.diff).join('\n') + (ch.diff_cut ? '\n(the change is longer: read it in the workspace folder)' : '')) : null);
}
function ownRowBody(r) {
  const o = r.addon.own || {}, c = ownCards[r.name], busy = ownBusy.endsWith(':' + r.name);
  const ask = r.state === 'new' || r.state === 'changed';
  const adds = c ? array(c.adds) : [o.tab ? 'A page in the dashboard: ' + o.tab : null, ...array(o.home_card).map(t => 'A card on Home: ' + t), 'A command for you and helpers: orch ' + r.name].filter(Boolean);
  const acts = ask ? [
    h('button', {type:'button', className:'btn primary sm', 'data-own-act':'on', 'data-name':r.name, 'data-key':'own-on-' + r.name, disabled:!!ownBusy || !c}, busy ? 'Turning on…' : r.state === 'changed' ? 'Turn on again' : 'Turn on'),
    h('button', {type:'button', className:'btn ghost sm', 'data-own-act':'later', 'data-name':r.name, 'data-key':'own-later-' + r.name, disabled:!!ownBusy}, 'Not now')]
    : [r.state === 'on' ? h('a', {className:'btn outline sm', href:addonSettingsPlace(r.name), 'data-key':'settings-open-' + r.name}, 'Its settings') : null,
      !snapshot ? h('button', {type:'button', className:'btn ghost sm', 'data-action':'addon-remove', 'data-name':r.name, 'data-key':'settings-remove-' + r.name, disabled:settingsBusy.has('addon-' + r.name)}, 'Remove ' + r.label) : null].filter(Boolean);
  return h('div', {className:'mkt-row-b stack', id:'settings-row-body-' + r.name},
    h('div', {className:'banner info', 'data-key':'own-made-' + r.name}, h('div', {className:'grow'}, settingsText('strong', {}, 'Made in this workspace'),
      settingsText('p', {}, ownMadeLine(c?.made || o.made) + ' It lives in the workspace folder, so your team gets it too. Every computer gives its own yes.'))),
    r.state === 'broken' ? settingsText('p', {className:'meta warn', role:'alert'}, 'It is not valid: ' + String(o.problem || '') + ' A helper can fix it.') : null,
    ownChanges(c),
    h('div', {}, h('h4', {}, 'What it adds'), h('ul', {className:'consent-list'}, adds.map(a => h('li', {}, settingsText('strong', {}, a))),
      c ? h('li', {}, settingsText('strong', {}, 'A skill for helpers'), h('details', {'data-key':'own-helper-text-' + r.name}, h('summary', {}, 'Read what helpers get'), settingsText('pre', {className:'meta'}, String(c.helper_text || '')))) : null)),
    lkTouch(c ? c.permissions : o.permissions, c),
    ask && !c && !ownError[r.name] ? settingsText('p', {className:'meta'}, 'Reading it…') : null,
    ownError[r.name] ? settingsText('p', {className:'meta warn', role:'alert', 'data-key':'own-error-' + r.name}, ownError[r.name]) : null,
    h('div', {className:'actions mkt-acts'}, acts));
}
async function ownSend(args, key, name) {
  ownBusy = key; delete ownError[name]; render();
  const res = await act('addon.link', args);
  ownBusy = '';
  if (!res.ok) ownError[name] = res.text || 'That did not work. Nothing was changed.';
  return res.ok ? res.state?.addon_link?.card || null : null;
}
// The open row's card, read once. One read at a time: a row opened meanwhile is read right after.
async function ownRead(name) {
  const c = await ownSend({do:'own_read', name}, 'read:' + name, name);
  if (c) ownCards[name] = c;
  if (shOpen !== name && ownUnread(shOpen)) await ownRead(shOpen);
}
const ownUnread = name => !!name && !ownCards[name] && !ownError[name] && ['new', 'changed'].includes(array(state?.settings?.addons).find(a => a.name === name)?.own?.state);
async function ownClick(el) {
  const what = el.dataset.ownAct, name = el.dataset.name;
  if (ownBusy) return;
  if (what === 'later') { shOpen = null; delete ownCards[name]; render(); return; }
  if (what === 'open') {
    shOpen = name; render();
    document.querySelector('[data-key="settings-row-' + name + '"]')?.scrollIntoView?.({block:'start'});
    await ownRead(name);
  } else if (what === 'on' && ownCards[name]) {
    const c = ownCards[name], done = await ownSend({do:'own_on', name, expect:c.hash}, 'on:' + name, name);
    if (done) { delete ownCards[name]; window.orch.toast(c.title + ' is on. Its card is on Home.', 'ok'); }
  }
  render();
}
// A Turn on elsewhere (All add-ons, its settings page, its page while it is off) comes here, to its card (ORCH-4743).
async function ownOpenCard(name) {
  shFilter = 'all'; shQuery = '';  // its row is never hidden by an old filter
  if (location.hash !== '#settings/addons') location.hash = '#settings/addons';
  await ownClick({dataset:{ownAct:'open', name}});
}
if (typeof document === 'object' && document?.addEventListener) {
  document.addEventListener('click', e => { const el = e.target?.closest?.('[data-own-act]'); if (el && !el.disabled) { e.preventDefault(); ownClick(el); } });
}
function settingsAddonOpen(name) {
  shOpen = shOpen === name ? null : name; render();
  if (shOpen && !ownBusy && !snapshot && ownUnread(shOpen)) ownRead(shOpen).then(render);  // as its Turn on button (ORCH-5239)
}
if (typeof document === 'object' && document?.addEventListener) document.addEventListener('input', e => {
  if (!e.target?.matches?.('[data-settings-find]')) return;
  shQuery = String(e.target.value || '');
  shFilterRows(e.target.closest('[data-key="settings-home"]') || document);
});
const shPermission = settings => ['ask', 'auto', 'full'].includes(settings?.permissions) ? settings.permissions : 'auto';
function shPageLine(id, settings) {
  if (id === 'home') { const list = shAddons(settings); return list.length + ' add-ons, ' + list.filter(r => r.state === 'on').length + ' on'; }
  if (id === 'rules') return PERMISSION_CHOICES.find(([v]) => v === shPermission(settings))?.[1] || '';
  if (id === 'copies' && settings?.copies_possible === false) return 'Not here: this folder has no saved earlier versions, so each helper works in the folder itself.';
  if (id === 'people') return settings?.people_list?.state && settings.people_list.state !== 'off' ? SH_PAGES.people[1] : 'Only you work here';
  if (id === 'agent') { const chosen = array(settings?.agents).find(a => a.chosen); return chosen ? chosen.label : 'No helper chosen yet'; }
  return SH_PAGES[id][1];
}

// ---- What helpers may do (draft C): one line per thing a helper may do, the choices orch has today.
const RULE_WORDS = {never:'Never', ask:'Asks first', alone:'Alone'};
// The lines. ch: the choices; a line with one choice shows it without a control. needs: the add-on it needs.
// get(settings) -> the choice now. p: [Careful, Balanced, Hands-off].
const RULES = [
  {g:'In this folder', note:'One choice sets these three together.'},
  {id:'files', n:'Change files', ch:['ask', 'alone'], p:['ask', 'alone', 'alone'], get:s => shPermission(s) === 'ask' ? 'ask' : 'alone',
    say:{ask:'A helper asks before it changes a file.', alone:'Helpers change files in this folder without asking.'}},
  {id:'cmd', n:'Run commands', ch:['ask', 'alone'], p:['ask', 'alone', 'alone'], get:s => shPermission(s) === 'ask' ? 'ask' : 'alone',
    say:{ask:'A helper asks before each command, except the ones you allowed.', alone:'Helpers run commands without asking.'}},
  {id:'risky', n:'Do risky things', sub:'delete, install, send', ch:['ask', 'alone'], p:['ask', 'ask', 'alone'], get:s => shPermission(s) === 'full' ? 'alone' : 'ask',
    say:{ask:'A helper asks before it deletes, installs or sends something.', alone:'Helpers never ask. Only use this if you trust them.'}},
  {g:'Outside this folder'},
  {id:'web', n:'Read web pages', needs:'panel:browser', ch:['ask'], say:{ask:'Helpers read the sites on your list; a new site needs your yes.'}},
  {id:'share', n:'Share by link', needs:'panel:links', ch:['alone'], say:{alone:'Helpers share what you asked for, without another question.'}},
  {id:'message', n:'Message other workspaces or your phone', needs:'panel:phone', ch:['alone'], say:{alone:'Helpers send questions and results to your phone and to workspaces you allowed.'}},
  {g:'Add-ons, helpers and money'},
  {id:'features', n:'Turn on add-ons', ch:['alone'], say:{alone:'A helper turns on an add-on it needs. Usage stays yours.'}},
  {id:'model', n:'Move its ticket to a bigger model', ch:['alone'], say:{alone:'A helper may move its own ticket up one step, with a reason.'}},
  {id:'spend', n:'Change limits, accounts or keys', ch:['ask'], say:{ask:'A helper may only propose one card; you apply it.'}},
  {g:'Finished work'},
  {id:'finish', n:'Finish its own tickets', ch:['ask', 'alone'], p:['ask', 'ask', 'alone'], get:s => s?.agents_may_finish ? 'alone' : 'ask',
    say:{ask:'A helper asks you to review before a ticket is Done.', alone:'A helper marks its own ticket Done.'}},
  {id:'accept', n:'Accept finished work for you', ch:['never', 'ask', 'alone'], p:['never', 'ask', 'alone'], get:s => s?.auto_reviewer_on !== true ? 'never' : s?.reviewer_propose_on === true ? 'ask' : 'alone',
    say:{never:'You check every finished ticket yourself.', ask:'The Reviewer checks and proposes; you accept with one click.', alone:'The Reviewer accepts work that meets its Done when.'}},
  {id:'answers', n:'Answer open questions for you', ch:['never', 'alone'], p:['never', 'never', 'alone'], get:s => s?.away_on === true ? 'alone' : 'never',
    say:{never:'Questions wait for you.', alone:'Questions get the suggested answer. Money, wording, sending, deleting and keys still wait.'}},
  {id:'deploy', n:'Put new versions live', needs:'pull-requests', ch:['ask', 'alone'], p:['ask', 'ask', 'alone'], get:s => s?.release_merge_on === true ? 'alone' : 'ask',
    say:{ask:'A new version waits for your click.', alone:'A new version goes live when every check is green.'}},
];
const RULE_PRESETS = [['Careful', 'Helpers ask before every change and before anything leaves this computer.'],
  ['Balanced', 'Helpers work on their own and ask for risky or outside-visible things.'],
  ['Hands-off', 'Helpers ask almost nothing. Only use this if you trust them.']];
let rulePreview = null;
// Put new versions live also works in a workspace with pull requests but without the add-on (ORCH-79).
const ruleOff = (r, settings) => !!r.needs && !(shFind(settings, r.needs)?.active === true)
  && !(r.id === 'deploy' && (settings?.pull_requests === true || settings?.release_merge_on === true));
const ruleNow = (r, settings) => r.get ? r.get(settings) : r.ch[0];
// The lines a set of rules would change (only lines with a choice, and only where its add-on is on).
const ruleChanges = (i, settings) => RULES.filter(r => r.p && !ruleOff(r, settings) && ruleNow(r, settings) !== r.p[i]);
// The permission mode the three folder lines stand for after one of them changes.
function rulePermission(id, val, mode) {
  if (id === 'risky') return val === 'alone' ? 'full' : mode === 'full' ? 'auto' : mode;
  return val === 'ask' ? 'ask' : mode === 'ask' ? 'auto' : mode;
}
// What to send for one line set to val: [op, args, busy key] steps, in order.
function ruleSteps(id, val, settings) {
  const s = settings || {};
  if (['files', 'cmd', 'risky'].includes(id)) { const mode = rulePermission(id, val, shPermission(s)); return mode === shPermission(s) ? [] : [['config.permissions', mode === 'full' ? {mode, confirm:true} : {mode}, 'permissions']]; }
  if (id === 'finish') return [['workflow.set', {on:val === 'alone'}, 'workflow']];
  // the stricter step first, so a step that fails never leaves the Reviewer looser than chosen; Never also ends
  // propose mode, so nothing stays switched on behind it
  if (id === 'accept') {
    const mode = [['reviewer_mode.set', {on:val === 'ask'}, 'reviewer_mode']], auto = [['auto_reviewer.set', {on:val !== 'never'}, 'auto_reviewer']];
    if (val === 'never') return [...auto, ...(s.reviewer_propose_on === true ? [['reviewer_mode.set', {on:false}, 'reviewer_mode']] : [])];
    return val === 'ask' ? [...mode, ...auto] : [...auto, ...mode];
  }
  if (id === 'answers') return [['away.set', {on:val === 'alone'}, 'away']];
  if (id === 'deploy') return [['release_merge.set', {on:val === 'alone'}, 'release_merge']];
  return [];
}
// The steps for a whole set of rules: the folder lines become one permission step.
function presetSteps(i, settings) {
  const s = Object.assign({}, settings || {}), steps = [];
  for (const r of ruleChanges(i, settings)) {
    for (const st of ruleSteps(r.id, r.p[i], s)) {
      if (st[0] === 'config.permissions') { s.permissions = st[1].mode; const at = steps.findIndex(x => x[0] === 'config.permissions'); if (at >= 0) { steps[at] = st; continue; } }
      steps.push(st);
    }
  }
  return steps;
}
const ruleBusy = () => ['permissions', 'workflow', 'auto_reviewer', 'reviewer_mode', 'away', 'release_merge', 'rules'].some(k => settingsBusy.has(k));
async function ruleRun(steps) {
  for (const [op, args, key] of steps) {
    const result = await settingsSend(op, args, key);
    if (!result?.ok) return false;
  }
  return true;
}
// Steps that give helpers more room are confirmed first, like the radio and the switch they replace: Full (never
// asks) and helpers finishing their own tickets (the old switch showed a review first).
function ruleConfirm(steps, run) {
  if (steps.some(s => s[1].mode === 'full')) { settingsConfirm('Let the helper do everything?', FULL_WARNING, '', 'Yes, use Full', run); return true; }
  if (steps.some(s => s[0] === 'workflow.set' && s[1].on) && state.settings?.agents_may_finish !== true) {
    const t = settingsReviewText('workflow', state.settings || {});
    settingsConfirm('Let helpers finish their own tickets?', t.what + ' ' + t.affects, '', 'Turn on', run);
    return true;
  }
  return false;
}
// One line changed by the person.
async function ruleSet(id, val) {
  if (snapshot || ruleBusy()) return;
  const steps = ruleSteps(id, val, state.settings);
  if (!steps.length) return;
  const run = async () => { if (await ruleRun(steps)) window.orch.toast('Saved.', 'ok'); };
  if (!ruleConfirm(steps, run)) await run();
}
function rulePresetShow(i) { rulePreview = rulePreview === i ? null : i; render(); }
async function rulePresetApply() {
  const i = rulePreview;
  if (i === null || snapshot || ruleBusy()) return;
  const steps = presetSteps(i, state.settings);
  rulePreview = null;
  const run = async () => { if (await ruleRun(steps)) window.orch.toast(RULE_PRESETS[i][0] + ' is set.', 'ok'); };
  if (!ruleConfirm(steps, run)) await run();
}
function rulesTable(settings) {
  const pv = rulePreview, busy = snapshot || ruleBusy();
  const same = RULE_PRESETS.findIndex((x, i) => !ruleChanges(i, settings).length);
  const body = RULES.map(r => {
    if (r.g) return h('div', {className:'may-group'}, h('h4', {}, r.g), r.note ? settingsText('p', {className:'meta'}, r.note) : null);
    const off = ruleOff(r, settings), now = ruleNow(r, settings), to = pv !== null && r.p && !off && r.p[pv] !== now ? r.p[pv] : null;
    const need = off ? shFind(settings, r.needs) : null, installed = need && array(settings?.addons).includes(need);
    const label = need ? (installed ? rowLabel(need) : capitalise(String(need.label || need.name))) : '';
    const control = off ? (snapshot || !need ? null : h('button', {type:'button', className:'btn outline sm', 'data-action':installed ? 'settings-addon' : 'addon-catalog', 'data-name':need.name, 'data-key':'rule-turn-on-' + r.id}, 'Turn on ' + label + ' to use'))
      : r.ch.length === 1 ? h('span', {className:'chip outline', 'data-key':'rule-now-' + r.id}, RULE_WORDS[now])
      : h('div', {className:'segmented', role:'group', 'aria-label':r.n}, r.ch.map(k => h('button', {type:'button', className:'btn' + (to === k ? ' may-to' : ''), 'aria-pressed':now === k, 'data-action':'settings-rule', 'data-rule':r.id, 'data-val':k, 'data-key':'rule-' + r.id + '-' + k, disabled:busy}, RULE_WORDS[k])));
    return h('div', {className:'may-row' + (off ? ' is-off' : '') + (to ? ' is-prev' : ''), 'data-key':'rule-row-' + r.id},
      h('div', {className:'may-name'}, h('div', {className:'may-h'}, h('strong', {}, r.n), r.sub ? settingsText('span', {className:'meta'}, r.sub) : null),
        settingsText('p', {className:'meta'}, off ? (label ? label + ' is off, so helpers cannot do this.' : 'Helpers cannot do this here.')  : r.say[now] || ''),
        to ? settingsText('p', {className:'may-would'}, RULE_PRESETS[pv][0] + ' would set: ' + RULE_WORDS[to]) : null),
      h('div', {className:'may-ctl'}, control));
  });
  const w = pv === null ? [] : ruleChanges(pv, settings);
  const bar = pv === null ? null : h('div', {className:'banner info', 'data-key':'rules-preview'}, h('div', {className:'grow'},
    h('strong', {}, RULE_PRESETS[pv][0] + ' would change ' + w.length + (w.length === 1 ? ' line.' : ' lines.')),
    settingsText('p', {}, RULE_PRESETS[pv][1] + ' ' + (w.length ? 'The lines are marked below. Nothing is changed yet.' : 'Your rules are already like this.'))),
    w.length ? h('button', {type:'button', className:'btn primary sm', 'data-action':'settings-preset-apply', 'data-key':'rules-preset-apply', disabled:busy}, 'Apply ' + RULE_PRESETS[pv][0]) : null,
    h('button', {type:'button', className:'btn outline sm', 'data-action':'settings-preset', 'data-preset':String(pv), 'data-key':'rules-preset-cancel'}, 'Cancel'));
  return [h('section', {className:'card may-sum', 'data-key':'rules-now'}, h('div', {className:'may-sum-h'}, h('h3', {}, 'Your rules now'),
    settingsText('span', {className:'meta'}, same >= 0 ? 'The same as ' + RULE_PRESETS[same][0] + '.' : 'How ' + clean(state.workspace || 'this workspace') + ' is set today.'), h('span', {className:'grow'}),
    snapshot ? null : settingsText('span', {className:'meta'}, 'Try a set of rules:'),
    snapshot ? null : RULE_PRESETS.map(([name, line], i) => h('button', {type:'button', className:'btn outline sm', 'aria-pressed':pv === i, title:line, 'data-action':'settings-preset', 'data-preset':String(i), 'data-key':'rules-preset-' + i}, name)),
    settingsSaving('permissions')), bar),
    h('section', {className:'card may-table', 'data-key':'rules-table'}, body)];
}
function settingsRulesPage(settings) {
  const pr = settings.pull_requests === true || settings.reviewer_on;
  return [...rulesTable(settings), allowedCard(),
    pr ? namedSection('rules-more', 'More about finished work', reviewerCard(settings)) : null,
    typeof askWhenCard === 'function' ? askWhenCard(settings) : null,
    typeof proofListCard === 'function' ? proofListCard(settings) : null,
    typeof finishingReviewCard === 'function' ? finishingReviewCard(settings) : null,
    typeof settingsSafetyPage === 'function' ? namedSection('safety', SH_PAGES.safety[0], ...settingsSafetyPage(settings)) : null];
}

if (typeof module === 'object' && module.exports) module.exports = {RULES, RULE_PRESETS, rulePermission, ruleSteps, presetSteps, ruleChanges, SH_TIERS, SH_PAGES, SH_TABS, SH_GROUPS, SH_TAB_NAMES, shPageLine, shHit, shTier, shAddons, ownMadeLine};
