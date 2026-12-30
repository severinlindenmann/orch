'use strict';
// All add-ons (ORCH-3903, step 3 of the owner's pick A on ORCH-3699): #addons, reached from the last row under the
// menu's More (n), from "Turn on add-ons" when no add-on is on, and from Search. One page lists every add-on:
//   On             each add-on that is on, a tile to its page with one live line ("2 working" for Live, the status its
//                  own view gives, "Stopped" when its service is not running, else what it does) and "· in menu" when
//                  the person keeps it in the menu
//   More to turn on  the installed ones that are off (Turn on = the Settings switch, data-action settings-addon) and the
//                  shipped ones not added yet (Turn on = the Add add-ons window, asking about that one)
// A find box above filters both lists as you type. addonsList is pure (tests/all_addons.test.js); the rest draws it
// from the state the page already has (no read of its own).

// Every word typed is somewhere in the add-on's name, label or line.
function addonsHit(q, ...words) {
  const hay = words.filter(Boolean).join(' ').toLowerCase();
  return String(q || '').toLowerCase().split(/\s+/).filter(Boolean).every(w => hay.includes(w));
}
// src: {installed:[{name,label,description,active}], available:[{name,label,description}], pages:[{name,label,icon,
// line,inMenu}]} -> {on:[{name,label,icon,line,href,inMenu}], off:[{name,label,icon,line,how}], total}
// `pages` are the add-ons that are on and have a page (the menu's list, Live included); an add-on that is on without a
// page of its own (it works in the background) is listed with its line too, without a link.
function addonsList(src) {
  const s = src || {}, list = k => Array.isArray(s[k]) ? s[k].filter(r => r && typeof r.name === 'string') : [];
  const pages = new Map(list('pages').map(p => [p.name, p]));
  const on = [], off = [], seen = new Set();
  for (const r of list('installed')) {
    if (r.name === 'dashboard' || seen.has(r.name)) continue;
    seen.add(r.name);
    const p = pages.get(r.name), label = String((p && p.label) || r.label || r.name);
    if (r.active) on.push({name:r.name, label, icon:(p && p.icon) || r.icon || 'box', line:String((p && p.line) || r.description || ''), href:p ? '#addon/' + encodeURIComponent(r.name) : null, inMenu:!!(p && p.inMenu)});
    else off.push({name:r.name, label, icon:r.icon || 'box', line:String(r.description || ''), how:'switch'});
  }
  for (const r of list('available')) {
    if (r.name === 'dashboard' || seen.has(r.name)) continue;
    seen.add(r.name);
    off.push({name:r.name, label:String(r.label || r.name), icon:r.icon || 'box', line:String(r.description || ''), how:'add'});
  }
  return {on, off, total:on.length + off.length};
}
// The sentence under the page name: how many are on, how many more there are.
function addonsSentence(n) {
  const on = n.on.length, off = n.off.length;
  if (!on && !off) return 'Extra pages for your workspace. None are installed yet.';
  if (!on) return 'Extra pages for your workspace. ' + off + ' to turn on.';
  return 'Extra pages for your workspace. ' + on + ' on' + (off ? ', ' + off + ' more to turn on.' : '.');
}

// E2E r12 #20: the menu's count says the same in every workspace: how many are on of how many there are ("6 of 17")
const addonsCountWords = n => n.total ? (n.on.length === n.total ? String(n.total) : n.on.length + ' of ' + n.total) : '';

// The Live tile's line: the same number as the menu's Live row (DashSearch.working), in words when nobody works.
const addonsLiveLine = n => n > 0 ? n + ' working' : 'Nobody working now';

if (typeof module === 'object' && module.exports) {
  module.exports = {addonsList, addonsHit, addonsSentence, addonsLiveLine, addonsCountWords};
} else {
  // what the person typed in the find box: kept across redraws (the state refreshes while they type)
  let addonsFind = '';
  // the add-ons with live sessions (Live): their tile's line follows the Live bar's list, as the menu's Live row does
  let addonsLiveNames = new Set();
  // One live line for an add-on that is on, from what the page already knows.
  function addonsLine(a) {
    if (a.page?.live_session === true) return addonsLiveLine(window.DashSearch?.working?.() || 0);
    // ORCH-6583: Backup without a copy says so here too (settings.js; the status is read once this page is open)
    if (typeof backupNoneLine === 'function' && backupNoneLine({name:a.name, active:true})) return 'Added, no backup yet';
    const status = typeof addonViews === 'object' ? addonViews[a.name]?.view?.header?.status?.label : null;
    if (typeof status === 'string' && status.trim()) return clean(status);
    const svc = array(state?.services).find(x => x && x.addon === a.name);
    if (svc && svc.running === false && !svc.idle) return 'Stopped';
    return '';
  }
  function addonsSource() {
    const pages = menuPages();  // app.js (a const: a typeof test here would keep app.js out of its bundle)
    addonsLiveNames = new Set(pages.filter(a => a.page?.live_session === true).map(a => a.name));
    const rest = pages.filter(a => a.page?.live_session !== true);
    const pinned = new Set((typeof navPinned === 'function' && rest.length ? navPinned(rest) : []).map(a => a.name));
    return {installed:array(state?.settings?.addons), available:array(state?.settings?.available),
      pages:pages.map(a => ({name:a.name, label:addonLabel(a), icon:a.dashboard?.icon || a.icon, line:addonsLine(a),
        inMenu:a.page?.live_session === true || a.dashboard?.panel === 'phone' || pinned.has(a.name)}))};
  }
  const addonsWords = r => [r.name, r.label, r.line];
  function addonsTile(r, isOn) {
    const text = h('span', {className:'addon-tile-text'},
      h('strong', {}, r.label, r.inMenu ? h('span', {className:'addon-tile-tag'}, ' · in menu') : null),
      r.line ? h('span', {className:'meta', 'data-key':addonsLiveNames.has(r.name) ? 'addons-live-line' : undefined}, r.line) : null);
    const attrs = {className:'addon-tile', 'data-key':'addons-tile-' + r.name, 'data-find':addonsWords(r).join(' '), hidden:!addonsHit(addonsFind, ...addonsWords(r))};
    if (isOn) return r.href ? h('a', {...attrs, href:r.href}, h('span', {className:'addon-tile-ic'}, iconEl(r.icon)), text)
      : h('div', attrs, h('span', {className:'addon-tile-ic'}, iconEl(r.icon)), text);
    const busy = settingsBusy.has('addon-' + r.name) || !!window.addonJobLive?.();
    const turn = snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-key':'addons-on-' + r.name, 'aria-label':'Turn on ' + r.label,
      'data-action':r.how === 'add' ? 'addon-catalog' : 'settings-addon', 'data-name':r.name, disabled:busy}, 'Turn on');
    return h('div', attrs, h('span', {className:'addon-tile-ic'}, iconEl(r.icon)), text, turn);
  }
  // the find box hides tiles in place (no redraw while typing), and a group with nothing left says so
  function addonsFilter(root) {
    for (const tile of root.querySelectorAll('[data-find]')) tile.hidden = !addonsHit(addonsFind, tile.dataset.find);
    for (const group of root.querySelectorAll('[data-addons-group]')) group.hidden = !group.querySelector('[data-find]:not([hidden])');
    const none = root.querySelector('[data-key="addons-none"]');
    if (none) {
      none.hidden = !!root.querySelector('[data-find]:not([hidden])') || !addonsFind.trim();
      none.textContent = 'No add-on matches “' + addonsFind.trim() + '”.';
    }
  }
  function addonsPage() {
    const n = addonsList(addonsSource());
    const find = h('input', {type:'search', className:'input addon-find', 'data-key':'addons-find', placeholder:'Find an add-on', 'aria-label':'Find an add-on', autocomplete:'off', spellcheck:'false'});
    find.value = addonsFind;
    find.addEventListener('input', () => { addonsFind = find.value; addonsFilter(find.closest('[data-key="addons-page"]') || document); });
    const group = (key, head, rows, isOn) => rows.length ? h('section', {className:'addon-group', 'data-key':'addons-' + key, 'data-addons-group':key, hidden:!rows.some(r => addonsHit(addonsFind, ...addonsWords(r)))},
      h('h2', {className:'eyebrow'}, head), h('div', {className:'addon-tiles'}, rows.map(r => addonsTile(r, isOn)))) : null;
    const anyShown = [...n.on, ...n.off].some(r => addonsHit(addonsFind, ...addonsWords(r)));
    const empty = n.total ? null : (window.UI?.pageEmpty
      ? window.UI.pageEmpty({title:'No add-ons installed yet', text:'Add-ons add pages for schedules, backups, shared links and more.', step:snapshot ? null : h('button', {type:'button', className:'btn primary sm', 'data-action':'addon-catalog', 'data-key':'addons-add'}, 'Add add-ons')})
      : h('p', {className:'meta'}, 'No add-ons installed yet.'));
    return fragment(h('div', {className:'stack', 'data-key':'addons-page'},
      heading('Add-ons', addonsSentence(n), {settings:snapshot || !state?.settings ? null : '#settings/addons'}),
      typeof ownerAddonsNote === 'function' ? ownerAddonsNote() : null,
      typeof addonJobBanner === 'function' ? addonJobBanner() : null,
      n.total ? find : null,
      n.total ? h('p', {className:'meta', role:'status', 'data-key':'addons-none', hidden:anyShown || !addonsFind.trim()}, 'No add-on matches “' + addonsFind.trim() + '”.') : null,
      group('on', 'On', n.on, true), group('off', 'More to turn on', n.off, false), empty));
  }
  // ORCH-4100: the page is drawn once, mostly before the Live bar's list arrives; like the menu's Live row (app.js),
  // only the Live tile's line is written again when the list changes, never the page.
  window.addEventListener('orch:live-sessions', () => {
    const text = addonsLiveLine(window.DashSearch?.working?.() || 0);
    for (const line of document.querySelectorAll('[data-key="addons-live-line"]')) {
      if (line.textContent === text) continue;
      const tile = line.closest('[data-find]');
      if (tile) tile.dataset.find = tile.dataset.find.replace(line.textContent, text);
      line.textContent = text;
    }
  });
  // the menu's number needs only the two lists (not every page's live line), so a menu redraw stays cheap
  window.DashAddons = {page:addonsPage, count:() => addonsList({installed:array(state?.settings?.addons), available:array(state?.settings?.available)}).total,
  countWords:() => addonsCountWords(addonsList({installed:array(state?.settings?.addons), available:array(state?.settings?.available)}))};
}
