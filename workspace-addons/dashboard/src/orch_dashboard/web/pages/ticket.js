'use strict';
// These three icons are in the look catalog but not the shell's iconEl registry.
function ticketGlyph(kind) {
  if (!['robot', 'phone', 'flame'].includes(kind)) return iconEl(kind);
  const paths = {
    robot:'<path d="M12 8V4H8"/><rect x="4" y="8" width="16" height="12" rx="2"/><path d="M2 14h2m16 0h2M9 13v2m6-2v2"/>',
    phone:'<rect x="6" y="2" width="12" height="20" rx="2"/><path d="M11 18h2"/>',
    flame:'<path d="M12 3c1 6 7 7 7 12a7 7 0 0 1-14 0c0-2 1-4 3-6 0 4 5 4 4-6Z"/>'
  };
  const node = h('span', {className:'ic-wrap', 'aria-hidden':'true'});
  node.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + paths[kind] + '</svg>'; // ic-wrap: static icon paths only
  return node;
}

// Ticket page: links, fields, agent bar, artifacts, tasks, phone texts, inline fields, questions.
// Tick a task on or off by hand (orch check done / reopen). A task with proof from an agent can be opened again.
async function toggleTask(id, cid) {
  const t = ticketOf(id), task = array(t?.checklist).find(c => c.id === cid), lock = 'task-' + id + '-' + cid;
  if (!task || locks.has(lock)) return;
  locks.add(lock);
  // ORCH-5740: the tick shows at once, its answer follows; a refused one goes back
  const show = task => {
    const put = x => ({...x, checklist:array(x.checklist).map(c => c.id === cid ? task : c)});
    state.tickets = state.tickets.map(x => x.id === t.id ? put(x) : x);
    if (fullTickets.has(t.id)) fullTickets.set(t.id, put(fullTickets.get(t.id)));
  };
  const done = !window.DashHelpers.resolved(task);
  const saved = task.wont_do ? act('check.reopen', {ticket:t.id, check:cid}) : act('check.set', {ticket:t.id, check:cid, done});
  show({...task, done, wont_do:undefined});
  render();
  const result = await saved;
  locks.delete(lock);
  if (!result.ok) show(task);
  render();
  if (!result.ok) window.orch.toast(result.text, 'error');
}
function localUrl(value) {
  if (typeof value !== 'string' || !/^http:\/\/(127\.0\.0\.1|localhost):\d{1,5}\/?$/.test(value)) return null;
  try { return new URL(value).href; } catch (_) { return null; }
}
// An add-on that declares a [page] opens inside this app at #addon/<add-on>/<path> (old #open/ links forward); the server shows it under /addon/<add-on>/.
const pageHash = (addon, path) => '#addon/' + encodeURIComponent(addon) + (String(path).replace(/^\/+/, '') ? '/' + String(path).replace(/^\/+/, '') : '');
function addonUrl(addon) {
  return array(state.services).filter(s => s.addon === addon && s.running === true).map(s => localUrl(s.url)).find(Boolean) || null;
}
function addonLink(addon, path, label, startLabel = addon) {
  if (!/^[a-z][a-z0-9-]{1,31}$/.test(addon) || typeof path !== 'string' || !/^[A-Za-z0-9_./-]*$/.test(path) || path.includes('..')) return null;
  // the live-session add-on's page is drawn by this dashboard (the live page): it has no server of its own to wait for
  const base = addonUrl(addon) || addons().some(a => a.name === addon && a.page?.live_session === true);
  return base ? h('a', {className:'chip outline', href: pageHash(addon, path)}, label)
    : snapshot ? null : h('button', {type:'button', className:'btn outline sm', 'data-action':'start', 'data-name':addon}, 'Start ' + startLabel);
}
function ticketLinks(t) {
  const links = array(t.refs).map(link => {
    const url = link.url;
    if (typeof url !== 'string') return null;
    const addon = /^addon:([a-z][a-z0-9-]{1,31})\/([A-Za-z0-9_./-]*)$/.exec(url);
    if (addon) return addonLink(addon[1], addon[2], clean(link.title) || addon[1]);
    if (/^t_[A-Za-z0-9]+$/.test(url)) {
      const target = ticketOf(url);
      return target ? h('a', {className:'chip outline', href:href(url)}, clean(target.title)) : null;
    }
    if (link.view) return null;  // web references are in the References card
    if (!/^https:\/\/[^\s<>"'`]+$/.test(url)) return null;
    try { const parsed = new URL(url); return h('a', {className:'chip outline', href:parsed.href, target:'_blank', rel:'noopener noreferrer'}, clean(link.title) || parsed.host); } catch (_) { return null; }
  }).filter(Boolean);
  return links.length ? h('div', {className:'chips', 'data-key':'ticket-links'}, links) : null;
}
function addonValue(row, value) {
  if (value == null || value === '' || (Array.isArray(value) && !value.length)) return '';
  if (row.format === 'time') return time(value) || date(value);  // the stamp says the day already ("today 18:38")
  if (row.format === 'cron-human') return window.DashHelpers.cronHuman(value);
  if (row.format === 'yes-no') return value === true ? 'Yes' : value === false ? 'No' : '';
  if (row.format === 'chips') return h('div', {className:'chips'}, array(value).map(v => chip(clean(v))));
  return typeof value === 'object' ? '' : clean(value);
}
// Add-on rows of a ticket. Links ("open-page") stay under the story; plain values (Repeats) go into Properties.
function addonViewRows(ticket, links) {
  return addons().flatMap(a => array(a.ticket_view).map(r => [r, (ticket.ext || {})[a.name], a.name]))
    .filter(([r]) => (r.format === 'open-page') === links)
    .map(([r, ext, addon]) => [r, ext && typeof ext === 'object' ? (r.format === 'open-page' ? addonLink(addon, ext[r.field], r.label, r.label) : addonValue(r, ext[r.field])) : '', addon]).filter(([, v]) => v);
}
function addonRows(ticket) {
  const rows = addonViewRows(ticket, true);
  return rows.length ? h('dl', {className:'addon-rows'}, rows.map(([, v]) => h('dd', {className:'addon-page'}, v))) : null;
}
// A value in Properties from an add-on (Repeats): plain text, a small pencil when it can be changed.
function addonPropertyRows(t) {
  return addonViewRows(t, false).map(([r, v0, addon]) => {
    const v = typeof v0 === 'string' ? v0.charAt(0).toUpperCase() + v0.slice(1) : v0;  // a stage word reads 'Running', not 'running'
    const editable = !snapshot && addon === repeatsAddon();
    const value = editable ? ticketButton([v, iconEl('pencil')], 'ed ed-plain', () => repeatsDialog(t.id, addon), {title:'Click to change', 'data-key':'property-' + addon + '-' + r.field}) : v;
    return h('div', {className:'rail-long', 'data-key':'prop-' + addon + '-' + r.field + '-' + t.id}, h('dt', {}, r.label), h('dd', {}, value));
  });
}
// ---- Ticket links and add-on fields. Each web link carries `view` from the core's one link module (orch/refs.py):
// label, icon key, monogram, title, status (only while its add-on is on) and the Artifacts group. Fields come typed
// from `orch addon list` (ticket_fields) and are saved with `orch ticket set` (op ticket.field).
const KEY = /^[a-z0-9][a-z0-9-]{0,31}$/;
const safeHref = url => { try { const u = new URL(url); return /^https?:$/.test(u.protocol) ? u.href : null; } catch (_) { return null; } };
const webLinks = t => array(t.refs).filter(l => l && typeof l.url === 'string' && /^https?:\/\/[^\s<>"'`]+$/i.test(l.url) && l.view && typeof l.view === 'object' && safeHref(l.url));
const linkStatus = status => typeof status === 'string' && KEY.test(status.replace(/ /g, '-')) ? h('span', {className:'st st-' + status.replace(/ /g, '-')}, status) : null;
const oneLine = (text, max) => String(text ?? '').replace(/\p{Cf}/gu, '').replace(/[\p{Cc}\u2028\u2029]/gu, ' ').replace(/\s+/g, ' ').trim().slice(0, max);
// add-ons that are on, have a refresh act and own a link on this ticket
const refreshers = t => addons().filter(a => array(a.acts).includes('refresh') && webLinks(t).some(l => l.view.addon === a.name));
// ---- References as the master dense list (.ref-list, one 32 px row per link): tool mark, key + title, state.
const REF_ICONS = ['github', 'gitlab', 'jira'];
const REF_DONE = ['done', 'closed', 'merged'], REF_ACTIVE = ['in progress', 'in review', 'review', 'active'];
const sentence = word => { const w = oneLine(word, 40); return w ? w.charAt(0).toUpperCase() + w.slice(1) : ''; };
// "#812" from an issue or pull request address, "BILL-207" from a Jira address, else nothing
function refKey(url) {
  try {
    const path = new URL(url).pathname;
    const n = /\/(?:issues|pull|pulls|merge_requests)\/(\d+)/.exec(path), j = /\/browse\/([A-Za-z][A-Za-z0-9]*-\d+)/.exec(path);
    return n ? '#' + n[1] : j ? j[1] : '';
  } catch (_) { return ''; }
}
// 0 issue, 1 pull request or Jira issue, 2 ticket, 3 anything else (plain links, files, results)
function refGroup(link) {
  if (link.kind === 'ticket') return 2;
  if (!link.view || typeof link.url !== 'string') return 3;
  const path = (() => { try { return new URL(link.url).pathname; } catch (_) { return ''; } })();
  if (/\/(?:pull|pulls|merge_requests)\/\d+/.test(path)) return 1;
  if (/\/browse\/[A-Za-z][A-Za-z0-9]*-\d+/.test(path)) return 1;  // a Jira issue sits with the pull requests, in the order added
  return refKey(link.url) ? 0 : 3;
}
const refTone = word => REF_DONE.includes(String(word).toLowerCase()) ? 'done' : REF_ACTIVE.includes(String(word).toLowerCase()) ? 'active' : String(word).toLowerCase() === 'not found' ? 'bad' : '';
// #6853: what a link row says about where it goes: the host as the server read it (data.host_parts, `domain` is the
// registrable part), and only when the browser reads the address the same way; else a plain Link with the browser's host.
// `site` is shown on the row unless it is the tool's own site (known) or the title already starts with it.
const browserHost = url => { try { return new URL(url).hostname.replace(/^www\./, '').replace(/^\[|\]$/g, ''); } catch (_) { return ''; } };
function refSite(link) {
  const v = link.view || {}, host = browserHost(link.url), domain = typeof v.domain === 'string' ? v.domain : '';
  const same = host === (typeof v.host_head === 'string' ? v.host_head : '') + domain;
  if (same && v.known === true) return {own:true, host, site:'', type:''};
  const site = same ? domain : host, title = oneLine(clean(v.title), 200) || oneLine(link.url, 200);
  return {own:false, host, site:title === site || [site + '/', site + ':'].some(x => title.startsWith(x)) ? '' : site, type:same && v.shown_type || 'Link', same};
}
function refMark(link, v) {
  const name = link.kind === 'ticket' ? 'ticket' : REF_ICONS.includes(v?.icon) ? v.icon : 'link';
  return iconEl(name);
}
function refModel(t, link) {
  const v = link.view || {}, other = link.kind === 'ticket' ? ticketOf(link.ticket) : null;
  let tool, key = '', title, state = '', site = '', host = '', plain = false;
  if (link.kind === 'ticket') {
    tool = 'Ticket'; key = clean(other?.key || ''); title = clean(other?.title) || 'Ticket unavailable'; state = other ? statusWord(other) : 'Unavailable';
  } else if (link.kind === 'artifact' || link.kind === 'file') {
    tool = link.kind === 'artifact' ? 'Result' : 'File'; title = link.name || (link.path + (link.line ? ':' + link.line : ''));
  } else {
    key = refKey(link.url); title = oneLine(clean(v.title), 200) || oneLine(link.url, 200); state = sentence(v.status);
    const group = refGroup(link), name = clean(v.label || v.type || 'Link'), to = refSite(link);
    tool = !to.own ? to.type : group === 1 ? name + ' pull request' : group === 0 && /^(GitHub|GitLab)$/.test(name) ? name + ' issue' : name;
    if (!to.own) { site = to.site; host = to.host; plain = !to.same; }
  }
  const text = [tool, [key, title].filter(Boolean).join(' '), host, state].filter(Boolean).join(' · ');
  return {tool, key, title, state, site, plain, text, tone: refTone(state)};
}
function refRow(t, link, sep) {
  const m = refModel(t, link), n = link.n || array(t.refs).indexOf(link) + 1;
  const attrs = {className:'ref-row', title:m.text, 'aria-label':m.text};
  let tag = 'span';
  if (link.kind === 'ticket') { const other = ticketOf(link.ticket); if (other) { tag = 'a'; attrs.href = href(other.id); } }
  else if (link.kind === 'artifact' || link.kind === 'file') {
    if (!snapshot && !link.local) { tag = 'button'; Object.assign(attrs, {type:'button', 'data-action':link.kind === 'artifact' ? 'file-preview' : 'ref-preview', 'data-ticket':link.kind === 'artifact' ? link.ticket : t.id, 'data-kind':'artifacts', 'data-name':link.name, 'data-n':n}); }
  } else { const url = safeHref(link.url); if (url) Object.assign(attrs, {href:url, target:'_blank', rel:'noopener noreferrer'}), tag = 'a'; }
  const row = h(tag, attrs, refMark(link, m.plain ? null : link.view), m.key ? h('span', {className:'ref-key'}, m.key) : null, h('span', {className:'ref-text'}, m.title), m.site ? h('span', {className:'ref-site'}, m.site) : null, h('span', {className:'ref-state' + (m.tone ? ' ' + m.tone : '')}, m.state));
  const x = snapshot ? null : h('button', {type:'button', className:'ref-x', title:'Remove this link', 'aria-label':'Remove link ' + m.title, 'data-action':'link-remove', 'data-ticket':t.id, 'data-n':n}, iconEl('x'));
  return h('li', {className:sep ? 'ref-sep' : '', 'data-key':'ref-' + n}, row, x);
}
function refRows(t) {
  const rows = referenceRows(t).map(l => [refGroup(l), l]).sort((a, b) => a[0] - b[0]);
  return rows.map(([g, l], i) => refRow(t, l, g === 3 && i > 0 && rows[0][0] < 3 && rows[i - 1][0] < 3));
}
function linksCard(t) {
  const rows = referenceRows(t);
  if (!rows.length && !adding(t, 'links')) return null;
  const refresh = snapshot ? [] : refreshers(t);
  return h('section', {className:'links-card', 'data-key':'links-card'},
    h('h2', {className:'ref-head'}, 'Links', rows.length ? h('span', {}, '· ' + rows.length) : null,
      refresh.map(a => h('button', {type:'button', className:'btn ghost xs', title:'Update titles and state (' + addonLabel(a) + ')', 'data-action':'link-refresh', 'data-addon':a.name, 'data-ticket':t.id, 'data-key':'link-refresh-' + a.name}, iconEl('refresh'), refresh.length > 1 ? addonLabel(a) : 'Refresh'))),
    h('ul', {className:'ref-list'}, refRows(t),
      snapshot ? null : h('li', {'data-key':'add-link-' + t.id}, h('button', {type:'button', className:'ref-row ref-add', 'data-action':'link-add', 'data-ticket':t.id}, iconEl('plus'), h('span', {className:'ref-text'}, 'Add link')))));
}
async function startLinkAdd(control) {
  const t = ticketOf(control.dataset.ticket);
  if (!t) return;
  const {d, actions} = dialog('Add link', 'dialog');
  const tabs = el('div', 'tabs'), body = el('div', 'stack'), err = el('p', 'bad');
  let target = '', mode = 'Ticket';
  const draw = async label => {
    mode = label; target = ''; addBtn.disabled = true; body.replaceChildren();
    tabs.querySelectorAll('button').forEach(b => b.setAttribute('aria-selected', b.textContent === mode));
    if (label === 'Result') {
      const select = el('select', 'input'); select.setAttribute('aria-label', 'Result');
      body.append(select);
      try {
        const r = await fetch('/api/artifacts/' + encodeURIComponent(t.id));
        const data = await r.json();
        if (mode !== label) return;
        select.append(new Option('Choose a result', ''));
        array(data.files).forEach(f => select.append(new Option(f.name, 'artifact:' + f.name)));
        select.onchange = () => { target = select.value; addBtn.disabled = !target; };
      } catch (_) { err.textContent = 'The results could not be loaded. Close this and try again.'; }
      return;
    }
    const input = el('input', 'input'); input.maxLength = 2000;
    input.placeholder = label === 'Ticket' ? 'Search tickets by number or title' : label === 'File' ? 'Project-relative path' : 'https://…';
    input.setAttribute('aria-label', label);
    const bar = el('div', 'ref-bar'); bar.append(input); body.append(bar);
    if (label === 'Ticket') {
      const results = el('div', 'ref-picks'), count = el('span', 'meta'); body.append(results);
      const pick = (x, row) => { target = x.id; results.querySelectorAll('.ref-pick').forEach(b => b.setAttribute('aria-pressed', String(b === row))); addBtn.disabled = false; };
      const search = () => {
        const found = tickets().filter(x => x.id !== t.id && ((x.key || '') + ' ' + x.title).toLowerCase().includes(input.value.toLowerCase()));
        count.textContent = found.length + (found.length === 1 ? ' ticket' : ' tickets');
        results.replaceChildren(...found.slice(0, 20).map(x => {
          const row = el('button', 'ref-pick'); row.type = 'button'; row.setAttribute('aria-pressed', String(x.id === target));
          const dot = el('span', 'dot ' + (x.status === 'active' ? 'working' : x.status === 'waiting' ? 'needs' : x.status === 'done' ? 'ok' : '')); dot.title = statusWord(x);
          row.append(el('span', 'mono key', x.key || ''), el('span', 'ref-title', clean(x.title)), dot);
          row.onclick = () => pick(x, row);
          return row;
        }));
      };
      input.oninput = () => { target = ''; addBtn.disabled = true; search(); }; search();
      bar.append(count);
    } else input.oninput = () => { target = input.value.trim(); addBtn.disabled = !target; };
    input.focus();
  };
  tabs.setAttribute('role', 'tablist'); tabs.classList.add('ref-tabs');
  ['Ticket', 'Web address', 'File', 'Result'].forEach(label => { const tab = button(label, 'ghost', () => draw(label)); tab.setAttribute('role', 'tab'); tabs.append(tab); });
  const addBtn = button('Add', 'primary', async () => {
    if (!target) { err.textContent = 'Choose a link first.'; return; }
    const result = await act('ref.add', {ticket:t.id, target});
    if (!result.ok) { err.textContent = result.text; return; }
    window.orch.close(d);
  });
  addBtn.disabled = true; actions.append(addBtn);
  d.append(tabs, body, err, actions); window.orch.open(d); draw('Ticket');
  // O-08: closed without adding one, the empty References block picked from + Add goes away again
  d.addEventListener?.('close', () => { if (!referenceRows(ticketOf(t.id) || t).length) propDrop(t.id, 'links'); }, {once:true});
}
async function removeLink(control) {
  control.disabled = true;
  const result = await act('ref.rm', {ticket:control.dataset.ticket, n:Number(control.dataset.n)});
  if (!result.ok) { control.disabled = false; window.orch.toast(result.text, 'error'); }
}
async function previewReference(control) {
  if (snapshot) return;
  showProjectFile('/api/ref-file?ticket=' + encodeURIComponent(control.dataset.ticket) + '&n=' + control.dataset.n, 'File');
}
// ORCH-1874: the file as it is in the project now, behind a task's evidence copy that changed since that step.
const previewCurrentFile = (tid, name) => showProjectFile('/api/ref-file?ticket=' + encodeURIComponent(tid) + '&evidence=' + encodeURIComponent(name), 'Current file');
async function showProjectFile(url, heading) {
  const {d, actions} = dialog(heading, 'sheet');
  actions.firstChild.textContent = 'Close';
  const stage = el('div', 'preview-stage'); d.append(stage, actions); window.orch.open(d);
  try {
    const r = await fetch(url);
    if (!r.ok) { stage.textContent = await r.text(); return; }
    if ((r.headers.get('Content-Type') || '').startsWith('image/')) { const img = el('img'); img.src = url; img.alt = 'Link'; stage.append(img); }
    else { const pre = el('pre'); pre.textContent = await r.text(); stage.append(pre); }
  } catch (_) { stage.textContent = 'This file could not be loaded. Close it and open it again.'; }
}
async function refreshLinks(control) {
  const lock = 'link-refresh-' + control.dataset.ticket;
  if (locks.has(lock)) return;
  locks.add(lock); control.disabled = true; control.classList.add('busy');
  const result = await act('addon.act', {addon:control.dataset.addon, verb:'refresh', target:control.dataset.ticket});
  locks.delete(lock); control.disabled = false; control.classList.remove('busy');
  if (!result.ok) { window.orch.toast(result.text || 'That did not work. Try again.', 'error'); return; }
  const r = result.state?.act_result, t = ticketOf(control.dataset.ticket);
  const key = typeof t?.key === 'string' ? t.key + ': ' : '';
  window.orch.toast(key + (clean(r?.say) || (r?.changes ? r.changes + (r.changes === 1 ? ' change' : ' changes') : 'Nothing to update.')), 'ok');
  render();
}
const fieldText = (f, value) => {
  if (value == null || value === '') return '';
  if (f.type === 'choice') return clean(array(f.options).find(o => o.value === value)?.label ?? value);
  if (f.type === 'date') return date(value) || clean(value);
  if (f.type === 'number' && typeof value === 'number') return value.toLocaleString('de-CH');
  return typeof value === 'object' ? '' : clean(value);
};
function fieldSections(t) {
  return addons().filter(a => a.ticket_fields && array(a.ticket_fields.fields).some(f => !f.hidden) && (addonUsed(t, a) || adding(t, 'addon:' + a.name))).map(a => {
    const tf = a.ticket_fields, ext = (t.ext || {})[a.name] || {};
    // a read-only field (filled in by the add-on) shows once it holds something; an editable one always, to change it
    const rows = array(tf.fields).filter(f => !f.hidden && (!f.read_only || fieldText(f, ext[f.key]) !== '')).map(f => {
      const shown = fieldText(f, ext[f.key]);
      let value;
      if (f.read_only || snapshot) value = h('span', {className:'ed-ro' + (shown ? '' : ' empty-v'), title:f.read_only ? 'Filled in by the ' + addonLabel(a) + ' add-on' : null}, f.read_only && f.key && ext[f.key] && KEY.test(String(ext[f.key])) ? linkStatus(String(ext[f.key])) : shown || '—');
      else {
        const node = h('button', {type:'button', className:'ed ed-plain' + (shown ? '' : ' empty-v'), title:'Click to change', 'data-action':'field', 'data-ticket':t.id, 'data-addon':a.name, 'data-field':f.key}, shown || 'Add', shown ? iconEl('pencil') : null);
        value = h('span', {className:'inline-host', 'data-key':'field-' + a.name + '-' + f.key + '-' + t.id}, node);
      }
      return h('div', {className:'rail-long'}, h('dt', {}, clean(f.title)), h('dd', {}, value));
    });
    return h('section', {className:'rail-group addon-fields', 'data-key':'fields-' + a.name},
      h('div', {className:'rail-sheet-h'}, h('h2', {}, clean(tf.section)), h('span', {className:'addon-pill'}, 'add-on')),
      h('dl', {className:'ticket-details ed-list'}, rows));
  });
}
async function saveAddonField(t, addon, field, value) {
  const result = await act('ticket.field', {ticket:t.id, addon, field, value:String(value), if_revision:(ticketOf(t.id) || t).revision});
  if (!result.ok) window.orch.toast(changeError(result), 'error');
  return result.ok;
}
function startAddonField(control) {
  const t = ticketOf(control.dataset.ticket), host = control.parentElement;
  const a = addons().find(x => x.name === control.dataset.addon), f = array(a?.ticket_fields?.fields).find(x => x.key === control.dataset.field);
  if (!t || !host || !f || locks.has(host.dataset.key)) return;
  const key = host.dataset.key, before = (t.ext || {})[a.name]?.[f.key];
  const beforeText = before == null ? '' : String(before);
  locks.add(key);
  const end = async value => { if (value !== null && value !== beforeText) await saveAddonField(t, a.name, f.key, value); locks.delete(key); render(); };
  if (f.type === 'date') { pickDate(control, beforeText, end); return; }
  if (f.type === 'choice') {
    const pop = h('div', {className:'menu-pop sel-pop', role:'menu'}, array(f.options).map(o => h('button', {type:'button', className:'menu-item' + (o.value === before ? ' sel' : ''), role:'menuitemradio', 'aria-checked':o.value === before, 'data-value':o.value}, clean(o.label))),
      before != null ? h('button', {type:'button', className:'menu-item muted', role:'menuitem', 'data-value':''}, 'Clear') : null);
    let closed = false;
    const close = value => { if (closed) return; closed = true; document.removeEventListener('mousedown', outside, true); document.removeEventListener('keydown', esc, true); pop.remove(); end(value); };
    const outside = event => { if (!pop.contains(event.target)) close(null); };
    const esc = event => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(null); } };
    pop.addEventListener('click', event => { const b = event.target.closest('[data-value]'); if (b) close(b.dataset.value); });
    document.addEventListener('mousedown', outside, true); document.addEventListener('keydown', esc, true);
    const r = control.getBoundingClientRect();  // on the page, not inside the card (a card clips what sticks out)
    pop.style.setProperty('top', Math.round(r.bottom + 4) + 'px');
    pop.style.setProperty('left', Math.round(Math.min(r.left, window.innerWidth - 196)) + 'px');
    document.body.append(pop);
    pop.querySelector('button')?.focus();
    return;
  }
  const input = el('input', 'input inline-input');
  input.type = f.type === 'number' ? 'text' : f.type === 'url' ? 'url' : 'text';
  if (f.type === 'number') input.inputMode = 'decimal';
  input.value = beforeText;
  input.setAttribute('aria-label', f.title);
  host.replaceChildren(input, el('span', 'hint', 'Enter saves · Esc cancels'));
  input.focus();
  let done = false, kept = null;
  const finish = async save => {
    if (done) return;
    done = true;
    kept?.(); kept = null;
    const value = input.value.trim();
    if (save && value !== beforeText && !await saveAddonField(t, a.name, f.key, value) && (kept = keepTyped(host, key))) { done = false; return; }
    end(null);
  };
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter') { event.preventDefault(); finish(true); }
    else if (event.key === 'Escape') { event.preventDefault(); finish(false); }
  });
  input.addEventListener('blur', () => finish(true));
}
function liveLinkFor(t) {
  // the add-on whose page shows the live sessions (manifest [page] live_session): this dashboard draws it (the live page), and
  // its address for one ticket opens that ticket's session in the layer (pages/live.js)
  const a = addons().find(a => a.page?.live_session === true);
  const id = typeof t.id === 'string' && /^[A-Za-z0-9_.-]+$/.test(t.id) && !t.id.includes('..') ? t.id : '';
  return a ? {label:addonLabel(a), url:pageHash(a.name, id ? 't/' + id : a.page.path)} : null;
}
// Live session: the two terminal commands stay behind one small "Copy command". Watch live sits in the helper bar
// (one Stop / Watch live pair); the card shows it only when the bar does not. Watch cannot type; Take over can.
function liveSessionStrip(t) {
  const run = state.runs?.[t.id];
  if (snapshot || !run?.running || run.claim?.mode === 'oneshot') return null;
  const ref = typeof t.key === 'string' && t.key ? t.key : t.id;
  const liveLink = liveLinkFor(t), inBar = Boolean(liveLink && window.DashHelpers?.helperAlive?.(t, run));
  const copy = (label, command) => {
    const control = button('', 'menu-item', async () => {
      try { await navigator.clipboard.writeText(command); window.orch.toast('Copied', 'ok'); }
      catch (_) { window.orch.toast('Could not copy. Select the text and copy it.', 'error'); }
    });
    control.dataset.key = 'live-copy-' + (command.includes('--watch') ? 'watch' : 'take');
    control.title = command;
    control.append(iconEl('copy'), label);
    return control;
  };
  const commands = h('details', {className:'menu', 'data-key':'live-commands'}, h('summary', {className:'btn ghost sm'}, 'Copy command'),
    h('div', {className:'menu-pop', role:'menu'}, copy('Watch (read only)', 'orch run attach ' + ref + ' --watch'), copy('Take over (you can type)', 'orch run attach ' + ref)));
  return h('section', {className:'card live-strip', 'data-key':'live-session'}, h('h2', {}, 'Live session'),
    liveLink && !inBar ? h('a', {className:'btn primary sm', href:liveLink.url, 'data-key':'live-open'}, 'Watch live') : null, commands);
}
function agentBar(t) {
  const liveLink = liveLinkFor(t), run = state.runs?.[t.id], alive = window.DashHelpers.helperAlive(t, run);
  const line = window.DashHelpers.agentLine(t, run, Date.now(), liveLink, state.settings);
  const session = array(t.sessions).slice().sort((a, b) => (Date.parse(b.last_used) || 0) - (Date.parse(a.last_used) || 0))[0];
  const step = array(t.checklist).find(task => !task.wont_do && task.state === 'doing');
  // ORCH-61: the core's one state word, and when the helper last wrote to the ticket and what, so working and stuck
  // differ without Watch live; Stop says when the helper sits idle.
  const helper = window.DashHelpers.helperState(run, t), last = run?.last_activity;
  const lastLine = helper && last?.at ? h('p', {className:'meta truncate', 'data-key':'agent-last'},
    'Last activity ' + window.DashHelpers.ago(last.at, Date.now()) + (last.text ? ': ' + clean(window.DashHelpers.historyLine({text:last.text}, t.checklist)) : '')) : null;
  const idle = helper && ['idle', 'stuck'].includes(helper.state);
  // ORCH-1850: with no helper running the bar is the handover: the last marked step, who marked it and when, and what
  // the run record says. A marked step is not a process, and the helper's name comes from a real run or session only.
  const handover = !run?.running && run?.state !== 'maybe-stale' && !line.startFailed && ['resume', 'new', 'failed'].includes(line.state);
  const text = handover ? ticketHandoverText(t, step, line, session)
    : h('p', {className:'ab-text truncate'}, h('strong', {}, name(line.agent)), ' · ', clean(line.hold || step?.text || line.status));
  // ORCH-415 (UX D2): a start here (Continue, Start, Retry) is outlined, never filled; Answer and Watch live stay filled
  return h('div', {className:'agent-bar', 'data-state':line.state, 'data-key':'agent-bar'},
    h('span', {className:'dot ' + (line.startFailed ? 'error' : run?.running ? 'working' : 'idle'), 'aria-hidden':'true'}),
    line.startFailed ? h('span', {className:'ab-text grow', 'data-key':'start-failed'}, clean(line.status))
      : h('div', {className:'grow'}, text, lastLine),
    helper && window.UI?.helperPill ? window.UI.helperPill(helper.state, helper.word) : null, line.startFailed ? null : ticketWarmth(t, run, session),
    snapshot ? null : h('div', {className:'ab-actions'}, handover && step ? ticketButton('See in Activity', 'ghost sm', () => selectTicketTab(t.id, 'activity'), {'data-key':'handover-activity'}) : null,
      liveLink && alive ? h('a', {className:'btn primary sm', href:liveLink.url, 'data-key':'watch-live'}, 'Watch live') : null,
      alive ? ticketButton(idle ? 'Stop idle helper' : 'Stop', 'outline sm', () => act('run.stop', {ticket:t.id}), {'data-key':'ticket-stop'})
        // a plain start (Start, Continue, Try again) is the header's one Start button (ORCH-475), never a second one
        // here; Start anyway takes over a stuck run
        : line.primary?.op === 'run.start' && !line.primary.args?.take_over ? null
        : line.primary && !['answer', 'open'].includes(line.primary.op) ? ticketButton(line.primary.label, line.primary.op === 'run.start' ? 'outline' : 'primary', () => { const current = window.DashHelpers.agentLine(ticketOf(t.id), state.runs?.[t.id], Date.now(), liveLinkFor(ticketOf(t.id)), state.settings); if (current.primary && !['answer', 'open'].includes(current.primary.op)) act(current.primary.op, current.primary.args); }) : null));
}

// A ticket that works in its own copy of the project says so behind one small click, under Properties.
// The ticket records branch/base/sub/host only, never the local path (it stays in the machine-local registry).
function copyLine(t) {
  const f = Array.isArray(t.work?.folders) ? t.work.folders.filter(x => x && typeof x.branch === 'string' && x.branch) : [];
  if (!f.length) return null;
  return h('details', {className:'det', 'data-key':'work-copy'}, h('summary', {}, 'Works in a separate copy'),
    h('p', {className:'meta'}, 'Works in a separate copy of your project, so other helpers do not change the same files.'),
    f.map(x => h('p', {className:'mono meta'}, clean(String(x.branch || '')) + (typeof x.path === 'string' && x.path ? ' · ' + clean(x.path) : ''))));
}
const surface = via => clean(via === 'cli' ? 'terminal' : via);
function proofLabel(ev) {
  const kind = ev.type || ev.kind;
  let label = ev.title || ev.text || String(ev.ref || '').split(/[\\/]/).pop() || 'Evidence';
  if (kind === 'pr') {
    const number = ev.number || /(?:pull\/|#|^)(\d+)\b/.exec(String(ev.ref || ev.text || ''))?.[1];
    label = number ? 'PR #' + number : 'PR';
  } else if (kind === 'file') label = window.DashHelpers.fileProofLabel(ev, Date.now());
  else if (kind === 'commit') label = 'Code updated';
  else if (kind === 'command') {
    const passed = /(\d+) passed/.exec([ev.text, ev.summary, ev.ref].filter(Boolean).join(' '));
    if (passed) label = passed[1] + ' checks OK';
  }
  if (kind === 'note') label = ev.text || ev.title || ev.summary || ev.ref || 'Note';
  label = clean(label);
  if (kind === 'note' && label.length > 100) label = label.slice(0, 99) + '…';
  return label;
}
// ---- Files tab (id 'artifacts'): files (orch ticket artifacts), proof, links. Files are read through /api/file (text and pictures only).
const artifactData = new Map();
const PREVIEW_EXT = {text:/\.(txt|md|csv|tsv|json|log|html?|xml|ya?ml|toml|py|js|css|ini)$/i, image:/\.(png|jpe?g|gif|webp)$/i};
const fileIcon = fileName => PREVIEW_EXT.image.test(fileName) ? 'image' : /\.(csv|tsv)$/i.test(fileName) ? 'table' : /\.(html?|js|py|css|json|xml)$/i.test(fileName) ? 'code' : 'file';
const sizeText = n => n < 1024 ? n + ' B' : n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
// ORCH-3461: `parentId` = a sub-ticket's files read for its parent's page, which then draws again too.
function loadArtifacts(t, selected, parentId = null) {
  if (snapshot) return;
  const hit = artifactData.get(t.id), age = hit ? Date.now() - hit.at : Infinity;
  if (hit?.busy || age < (selected ? 2500 : 30000)) return;
  artifactData.set(t.id, {...hit, busy:true});
  fetch('/api/artifacts/' + encodeURIComponent(t.id)).then(r => r.ok ? r.json() : null).catch(() => null).then(data => {
    const before = JSON.stringify(artifactData.get(t.id)?.data);
    // a read that failed (the network blinked, the dashboard restarts) keeps the list already shown; the next read is due as usual
    if (data == null && before !== undefined && before !== 'null') { artifactData.set(t.id, {at:Date.now(), data:JSON.parse(before)}); return; }
    artifactData.set(t.id, {at:Date.now(), data});
    if (JSON.stringify(data) === before) return;
    if (parentId) { if (route().kind === 'ticket' && ticketOf(route().id)?.id === parentId) subFilesRender(); return; }
    if ((route().kind === 'ticket' && ticketOf(route().id)?.id === t.id) || (typeof reviewTicketId === 'function' && reviewTicketId() === t.id)) render();  // or beside Review (ORCH-1804)
  });
}
// A finished ticket with a merged pull request: is the change in the orch installed here? (ORCH-87) orch works it
// out from the merge commit and the installed release (GET /api/release); no answer = no line.
const releaseData = new Map();
const RELEASE_MARK = {installed:['ok', '✓'], released:['warn', '!'], merged:['none', '–']};
function loadRelease(t) {
  if (snapshot || typeof fetch !== 'function' || !['review', 'done'].includes(t.status)) return;
  const hit = releaseData.get(t.id);
  if (hit?.busy || (hit && Date.now() - hit.at < 60000)) return;
  releaseData.set(t.id, {...hit, busy:true});
  fetch('/api/release?ticket=' + encodeURIComponent(t.id), {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(data => {
    const before = JSON.stringify(releaseData.get(t.id)?.data);
    releaseData.set(t.id, {at:Date.now(), data});
    if (JSON.stringify(data) !== before && ((route().kind === 'ticket' && ticketOf(route().id)?.id === t.id) || (typeof reviewTicketId === 'function' && reviewTicketId() === t.id))) render();  // or beside Review (ORCH-1804)
  });
}
function ticketReleaseLine(t) {
  const r = ['review', 'done'].includes(t.status) ? releaseData.get(t.id)?.data : null;
  if (!r || typeof r.text !== 'string' || !RELEASE_MARK[r.state]) return null;
  const [cls, glyph] = RELEASE_MARK[r.state];
  return h('p', {className:'ticket-proof-line ticket-release', 'data-key':'ticket-release-' + t.id}, h('span', {className:'proof-mark proof-' + cls}, glyph), ' ', h('span', {className:'grow'}, clean(r.text)));
}
const referenceRows = t => array(t.refs).filter(r => r && (['ticket', 'artifact', 'file'].includes(r.kind) || webLinks(t).includes(r))).slice().sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
// Preview text is cached by file revision; snapshot copies never request local files.
const ticketPreviewText = new Map(), ticketPreviewDone = new Map(), ticketPreviewPending = new Set();
// A web page or PDF shows its first screen, small, over the type icon (kit/fileviewer.js); other files have none.
const shownThumb = (t, kind, file) => snapshot || !window.FileViewer?.thumb ? null : window.FileViewer.thumb({tid:t.id, kind, name:file.name, size:file.size, mtime:file.mtime || ''});
// A short text preview that looks like the file: a CSV as a small table, Markdown rendered, anything else as plain lines.
function previewText(t, kind, file, text) {
  const FV = window.FileViewer;
  if (/\.(csv|tsv)$/i.test(file.name) && FV?.parseDelimited) {
    const rows = text.split('\n').slice(0, 7).join('\n'), data = FV.parseDelimited(rows, window.UI?.tableSep?.(rows, file.name) || ',');
    const cols = array(data.columns).slice(0, 4), cut = row => cols.map((_, i) => String(array(row)[i] ?? '').slice(0, 24));
    return h('table', {className:'mini-table', 'data-key':'preview-table'}, h('thead', {}, h('tr', {}, cols.map(c => h('th', {}, String(c).slice(0, 24))))),
      h('tbody', {}, array(data.rows).slice(0, 5).map(r => h('tr', {}, cut(r).map(c => h('td', {}, c))))));
  }
  if (/\.(md|markdown)$/i.test(file.name) && FV?.renderMd) return FV.renderMd(text.split('\n').slice(0, 10).join('\n'), {tid:t.id, kind, name:file.name});
  return h('pre', {}, text.split('\n').slice(0, 8).join('\n'));
}
function ticketPreviewTile(t, file, kind = 'artifacts') {
  const title = (typeof file.title === 'string' && file.title.trim().slice(0, 200)) || String(file.name || '').split('/').pop() || 'Result';
  const tile = h('div', {className:'ticket-preview'}, h('span', {className:'ticket-preview-label'}, title));
  if (!snapshot && /\.pdf$/i.test(file.name)) {  // the browser's own PDF view, from the same-origin file endpoint
    tile.append(h('object', {className:'preview-live', type:'application/pdf', data:fileUrl(t.id, kind, file.name, false, file), 'aria-label':title},
      h('p', {className:'meta'}, 'This browser cannot show the PDF here. Open it to read it.')));
    return tile;
  }
  const html = /\.html?$/i.test(file.name), picture = /\.(png|jpe?g|webp)$/i.test(file.name);
  if (snapshot || html || (!picture && !PREVIEW_EXT.text.test(file.name))) {
    tile.append(h('p', {className:'meta'}, html ? title : 'Preview available when opened'));
    const live = shownThumb(t, kind, file);
    if (live) { tile.classList.add('has-thumb'); tile.append(live); }
    return tile;
  }
  const stamp = window.FileViewer?.stampOf ? window.FileViewer.stampOf(file) : '';  // ORCH-524: the version in the link
  const url = '/api/file?t=' + encodeURIComponent(t.id) + '&k=' + kind + '&n=' + encodeURIComponent(file.name) + (stamp ? '&v=' + encodeURIComponent(stamp) : '');
  const key = url + '|' + (file.mtime || '');
  if (!ticketPreviewText.has(key)) ticketPreviewText.set(key, fetch(url).then(async r => {
    if (r.status === 404) return {missing:true};  // listed, but not on this computer: say so instead of an empty tile
    if (!r.ok) return null;
    const mime = (r.headers.get('Content-Type') || '').split(';')[0].trim().toLowerCase();
    if (picture) return ['image/png', 'image/jpeg', 'image/webp'].includes(mime) ? {blob:await r.blob()} : null;
    const reader = r.body.getReader(), bytes = [];
    let cut = true;
    try { while (bytes.length < 2048) { const part = await reader.read(); if (part.done) { cut = false; break; } bytes.push(...part.value.subarray(0, 8192)); } }
    finally { await reader.cancel(); }
    const text = window.UI.textOf(new Uint8Array(bytes), cut);
    return {text:text.slice(0, 2048).split('\n').slice(0, 14).join('\n')};
  }).catch(() => null));
  // A finished preview is drawn at once: the page redraws often, and a tile filled later would be thrown away.
  const fill = data => {
    if (data?.missing) tile.append(h('p', {className:'meta file-missing'}, 'This file is missing. It is listed here, but not on this computer.'));
    else if (data?.blob) {
      const src = URL.createObjectURL(data.blob), img = h('img', {src, alt:title, loading:'lazy'});
      img.onload = img.onerror = () => URL.revokeObjectURL(src); tile.append(img);
    } else if (data?.text) tile.append(previewText(t, kind, file, data.text));
  };
  if (ticketPreviewDone.has(key)) fill(ticketPreviewDone.get(key));
  else if (!ticketPreviewPending.has(key)) {  // one redraw per file, however often the page redraws meanwhile
    ticketPreviewPending.add(key);
    ticketPreviewText.get(key).then(data => { ticketPreviewDone.set(key, data); ticketPreviewPending.delete(key); fill(data); if (route().kind === 'ticket' || (typeof reviewTicketId === 'function' && reviewTicketId() === t.id)) render(); });
  }
  return tile;
}
// A real artifact: its name, what kind it is, a preview and Open. A proof without a file shows no "Completed" filler.
const KIND_WORD = [[/\.(png|jpe?g|gif|webp|svg)$/i, 'Picture'], [/\.pdf$/i, 'PDF'], [/\.(xlsx|ods)$/i, 'Spreadsheet'], [/\.(pptx|odp)$/i, 'Presentation'], [/\.(docx|odt|rtf)$/i, 'Document'], [/\.zip$/i, 'Archive'], [/\.ipynb$/i, 'Notebook'], [/\.(m4a|aac|mp3|wav|caf|ogg)$/i, 'Sound'], [/\.(mp4|webm|mov|m4v|ogv)$/i, 'Video'], [/\.(csv|tsv)$/i, 'Table'], [/\.md$/i, 'Note'], [/\.html?$/i, 'Page'], [/\.(js|py|css|json|xml|ya?ml|toml|ini)$/i, 'Code'], [/\.(txt|log)$/i, 'Text file']];
const kindWord = fileName => KIND_WORD.find(([re]) => re.test(fileName))?.[1] || 'File';
const evidenceFile = (t, ev) => {
  const prefix = '.orch/tickets/' + t.id + '/evidence/', ref = String(ev.ref || '');
  if ((ev.type || ev.kind) !== 'file' || ev.missing || !ref.startsWith(prefix)) return null;
  const name = ref.slice(prefix.length);  // the server checks again; a path that climbs or is not plain never gets a chip
  if (!name || /[\\\0:]/.test(name) || name.startsWith('/') || name.split('/').some(part => ['', '.', '..'].includes(part))) return null;
  const file = Number.isFinite(ev.size) && ev.size >= 0 ? {name, mtime:ev.at, size:ev.size} : {name, mtime:ev.at};
  if (typeof ev.title === 'string' && ev.title.trim()) file.title = ev.title;  // the title given when the file was attached
  if (ev.changed === true) file.changed = true;  // ORCH-1874: the file in the project differs from this copy now
  return file;
};
// One file = one entry: lists keep the first item per key; items without a key (notes) all stay.
const uniqueBy = (list, key) => { const seen = new Set(); return list.filter(x => { const k = key(x); if (k == null) return true; if (seen.has(k)) return false; seen.add(k); return true; }); };
const proofKey = (t, ev) => evidenceFile(t, ev)?.name ?? (ev.ref ? (ev.type || ev.kind) + ':' + ev.ref : null);
// ORCH-185: a file a person attached (their history line "Attached <name>" is by a human) is what they asked with, not a result.
const attachedInput = t => new Set(array(t.history).filter(e => e && /^human:/.test(String(e.by || '')) && /^Attached /.test(String(e.text || ''))).map(e => String(e.text).slice(9)));
const allArtifactFiles = t => uniqueBy(array(artifactData.get(t.id)?.data?.files), f => f.name);
const inputFiles = t => { const own = attachedInput(t); return allArtifactFiles(t).filter(f => own.has(f.name)); };
// ORCH-5860: the files another workspace sent to this ticket, each with core's line for it. No helper here made them, so
// they are no result. Older lines name the file only in "File from <name>: ... (on this ticket as <file>)"; a message
// kept whole is named in "(shortened, the whole message is in message-<8 letters>.txt)". Only core writes these endings.
const PEER_WHOLE = /\(shortened, the whole message is in (message-[0-9a-f]{8}\.txt)\)$/;
function peerFiles(t) {
  const out = new Map();
  for (const e of array(t.history)) {
    if (!/^agent:relay from ws_/.test(String(e?.by || ''))) continue;
    const text = String(e.text || '').trim(), line = text.replace(PEER_LANDED, '');
    const kept = text.startsWith('Attached ') ? [null, text.slice(9)] : text.startsWith('File from ') ? PEER_KEPT.exec(line) : PEER_WHOLE.exec(line);
    if (kept && !out.has(kept[1])) out.set(kept[1], e);
  }
  return out;
}
const outsideFiles = t => { const theirs = peerFiles(t); return allArtifactFiles(t).filter(f => theirs.has(f.name)); };
const artifactFiles = t => { const own = attachedInput(t), theirs = peerFiles(t); return allArtifactFiles(t).filter(f => !own.has(f.name) && !theirs.has(f.name)); };
// Every file of the ticket the way the Files tab groups them (the results and the files its steps proved), so the
// Overview cards and the Files tab never disagree about whether a result file exists (ORCH-184).
const resultFiles = t => ticketFileGroups(t).flatMap(g => g.files.map(file => ({kind:g.kind, file})));
// "Share with group": only on a ticket that hosts an open group. A file orch could not check for passwords comes
// back with a plain line; the person is asked once and the same click repeats with confirm.
const ticketHostsOpenGroup = t => !snapshot && array(state?.groups?.hosted).some(g => g.ticket === t.id && !g.closed);
function ticketShareButton(t, file) {
  if (!ticketHostsOpenGroup(t)) return null;
  const share = async confirm => {
    const result = await act('group.share', confirm ? {ticket:t.id, file:file.name, confirm:true} : {ticket:t.id, file:file.name});
    if (result.ok) { window.orch.toast('Shared with the group.'); return; }
    if (!confirm && /^We couldn't check this/.test(result.text || '')) {
      const {d, actions} = dialog('Share anyway?', 'dialog');
      d.append(el('p', '', String(result.text).replace(/, so it was not shared\.?$/, '.') + ' Share it anyway?'), actions);
      actions.append(button('Cancel', 'ghost', () => window.orch.close(d)), button('Share anyway', 'primary', async () => { window.orch.close(d); share(true); }));
      window.orch.open(d); return;
    }
    window.orch.toast(clean(result.text) || 'Could not share the file. Try again.', 'error');
  };
  return ticketButton('Share with group', 'ghost sm', () => share(false), {'data-key':'file-share-group-' + file.name});
}
// ---- The shared file viewer: name, meta, Open in new tab, Download, Copy link. × Close, Esc and a click outside close it,
// and the opening control gets the cursor back.
// ORCH-524: with the file (its time and size) the link names its version and the browser keeps the picture (kit/fileviewer.js stampOf).
const fileStamp = file => file && window.FileViewer?.stampOf ? window.FileViewer.stampOf(file) : '';
const fileUrl = (tid, kind, fileName, dl = false, file = null) => '/api/file?t=' + encodeURIComponent(tid) + '&k=' + encodeURIComponent(kind) + '&n=' + encodeURIComponent(fileName)
  + (dl ? '&dl=1' : fileStamp(file) ? '&v=' + encodeURIComponent(fileStamp(file)) : '');
const fileTitle = fileName => clean(window.DashHelpers.plainFileName(fileName) || String(fileName).split('/').pop());
// The title given when the file was attached; else the file name made readable.
const oneLineTitle = value => typeof value === 'string' ? clean(value).replace(/\s+/g, ' ').trim().slice(0, 200) : '';
// ORCH-240: the real file name with its extension ("big2mb.txt", not "Big2mb"), so it matches the Files tab and the disk.
const titleOf = file => oneLineTitle(file.title) || clean(shortName(file));
const shortName = file => String(file.name).split('/').pop();
const fileBadge = fileName => (/\.([^./]+)$/.exec(fileName)?.[1] || 'file').slice(0, 4).toUpperCase();
const fileMeta = file => [kindWord(file.name), Number.isFinite(file.size) && file.size >= 0 ? sizeText(file.size) : '', file.mtime ? localStamp(file.mtime) : ''].filter(Boolean).join(' · ');
async function copyFileLink(url) {
  const link = new URL(url, location.href).href;
  if (await window.UI.copyText(link)) window.orch.toast('Link copied', 'ok'); else window.UI.showLink(link);
}
// Every file of a ticket the viewer can step through, with the words the Files tab shows for it.
// The shared viewer (kit/fileviewer.js) names the kind of a file; without it every file is just a file.
const viewerKind = name => window.FileViewer ? window.FileViewer.kindOf(name) : 'other';
const viewerWord = kind => window.FileViewer ? window.FileViewer.word(kind) : 'File';
function ticketFileEntries(t) {
  // The files the person attached themselves belong in the tab and its count too (their Overview card stays), so "Files 0" never reads as lost files.
  const mine = inputFiles(t), theirs = outsideFiles(t), groups = [...ticketFileGroups(t), ...(mine.length ? [{label:'What was asked', kind:'artifacts', files:mine}] : []),
    ...(theirs.length ? [{label:PEER_ROLE, kind:'artifacts', files:theirs}] : [])];
  const entries = groups.flatMap(g => g.files.map(file => fileEntry(t, g, file)));
  // A web page with its own stylesheet, script and pictures in a folder is ONE website, not four files.
  const sites = new Map(entries.filter(f => f.fileKind === 'page' && f.name.includes('/')).map(f => [f.name.slice(0, f.name.lastIndexOf('/') + 1), f]));
  const parts = new Map();
  const kept = entries.filter(f => {
    const dir = [...sites.keys()].find(d => f.name.startsWith(d) && sites.get(d) !== f);
    if (!dir || f.fileKind === 'page') return true;
    (parts.get(dir) || parts.set(dir, []).get(dir)).push(f);
    return false;
  });
  for (const [dir, rest] of parts) {
    const site = sites.get(dir);
    site.size = (site.size || 0) + rest.reduce((n, f) => n + (f.size || 0), 0);
    site.meta = site.meta.replace(/ · [\d.,]+ (B|KB|MB)/, ' · ' + sizeText(site.size)) + ' · ' + (rest.length + 1) + ' files';
    if (/^index\./i.test(site.name.slice(dir.length))) site.title = fileTitle(dir.slice(0, -1)) + ' website';
  }
  return kept;
}
const PEER_ROLE = 'From another workspace';
function fileEntry(t, group, file) {
  const kind = viewerKind(file.name);
  const role = attachedInput(t).has(file.name) ? 'Attached by you' : group.kind === 'artifacts' && peerFiles(t).has(file.name) ? PEER_ROLE : group.kind === 'evidence' ? 'Evidence' : 'Result', task = group.kind === 'evidence' ? group.label : '';
  const at = file.mtime ? createdText(file.mtime) : '';
  return {tid:t.id, kind:group.kind, name:file.name, size:file.size, mtime:file.mtime || '', fileKind:kind, role, task, taskN:group.kind === 'evidence' ? group.n || 0 : 0, created:at,
    title:titleOf(file), named:!!oneLineTitle(file.title),
    meta:[viewerWord(kind), Number.isFinite(file.size) && file.size >= 0 ? sizeText(file.size) : '', at, task ? 'Task: ' + task : '', role].filter(Boolean).join(' · ')};
}
function createdText(at) {
  const text = localStamp(at);
  return text ? 'Created ' + text : '';
}
function previewFile(tid, kind, fileName, within = null) {
  if (snapshot || !tid || !fileName) return;
  // within: the parent whose Files tab lists this sub-ticket file (ORCH-3461); the viewer steps through that whole list
  const t = ticketOf(tid), home = within ? ticketOf(within) : null, id = String(t ? t.id : tid);
  let files = home ? visibleFileEntries(home, treeFileEntries(home)) : t ? visibleFileEntries(t, treeFileEntries(t)) : [];
  let index = files.findIndex(f => String(f.tid) === id && f.kind === kind && f.name === fileName);
  if (index < 0) {
    const known = array(artifactData.get(tid)?.data?.files).find(f => f.name === fileName) || {name:fileName};
    files = [fileEntry(t || {id:tid}, {kind}, known)]; index = 0;
  }
  // "Share by link…" only when the sharing add-on is on (no hint otherwise); it opens the same Share a file window for this file.
  const share = addons().some(a => a.active !== false && isPublish(a.name)) ? f => shareDialog({name:f.name.split('/').pop(), url:window.FileViewer.urlOf(f)}) : null;
  window.FileViewer.open({files, index, context:t ? clean(t.title || '') : '', share});
}
// One compact file row: type badge, name, meta, Open / Download / Copy link.
function ticketFileActions(t, kind, file) {
  if (snapshot) return null;
  const k = kind + '-' + file.name;
  return h('div', {className:'file-actions'},
    ticketButton('Open', 'ghost sm', () => previewFile(t.id, kind, file.name), {'data-key':'file-open-' + k}),
    h('a', {className:'btn ghost sm', href:fileUrl(t.id, kind, file.name, true), download:file.name.split('/').pop()}, 'Download'),
    ticketButton('Copy link', 'ghost sm', () => copyFileLink(fileUrl(t.id, kind, file.name)), {'data-key':'file-copy-' + k}),
    kind === 'artifacts' ? ticketShareButton(t, file) : null);
}
// ORCH-185: a picture shows itself in its row (the badge stays under it until it has loaded).
const fileThumbImage = (t, kind, file) => h('img', {src:fileUrl(t.id, kind, file.name, false, file), alt:'', loading:'lazy'});
function ticketFileRow(t, kind, file) {
  return h('div', {className:'file-row', 'data-key':'file-' + kind + '-' + file.name},
    (picture => h('span', {className:'file-type' + (picture || shownThumb(t, kind, file) ? ' has-thumb' : ''), 'aria-hidden':'true'}, fileBadge(file.name), picture ? fileThumbImage(t, kind, file) : shownThumb(t, kind, file)))(viewerKind(file.name) === 'image' && !snapshot),
    h('div', {className:'grow'}, h('p', {className:'file-name'}, titleOf(file)), oneLineTitle(file.title) ? h('p', {className:'meta file-real-name'}, shortName(file)) : null, h('p', {className:'meta'}, fileMeta(file)), fileChangedLine(t, kind, file)),
    ticketFileActions(t, kind, file));
}
// ORCH-1874: this is the copy saved when the step was done; the file in the project has changed since.
function fileChangedLine(t, kind, file) {
  if (kind !== 'evidence' || !file.changed) return null;
  return h('p', {className:'meta warn file-changed', 'data-key':'file-changed-' + file.name}, 'Changed since this step. ',
    snapshot ? null : ticketButton('See the current file', 'ghost xs', () => previewCurrentFile(t.id, file.name), {'data-key':'file-current-' + file.name}));
}
// The result frame: the file heading, then a bounded preview with Expand (the shared viewer).
// A PDF shows as the PDF and a web page as the page (in a frame that cannot reach this app); other files as a short excerpt.
function ticketLivePreview(t, file, kind) {
  if (snapshot) return null;
  const type = viewerKind(file.name), title = titleOf(file);
  if (type === 'pdf') return h('object', {className:'preview-live', type:'application/pdf', data:fileUrl(t.id, kind, file.name, false, file), 'aria-label':title},
    h('p', {className:'meta'}, 'This browser cannot show the PDF here. Open it to read it.'));
  if (type === 'page') return h('iframe', {className:'preview-live', sandbox:'allow-scripts', referrerpolicy:'no-referrer', title, loading:'lazy',
    src:'/view/' + encodeURIComponent(t.id) + '/' + encodeURIComponent(kind) + '/' + file.name.split('/').map(encodeURIComponent).join('/')});
  return null;
}
function ticketResultFrame(t, kind, file) {
  const live = ticketLivePreview(t, file, kind);
  return h('article', {className:'result-frame', 'data-key':'result-frame-' + file.name}, ticketFileRow(t, kind, file),
    h('div', {className:'preview-body' + (live ? ' live' : '')}, live || ticketPreviewTile(t, file, kind),
      snapshot ? null : ticketButton('Expand ↗', 'outline sm preview-expand', () => previewFile(t.id, kind, file.name), {'data-key':'expand-' + file.name})));
}
// Files grouped by the task that produced them; result files no task claims come first.
function ticketFileGroups(t) {
  const owned = new Set(), groups = [];
  for (const task of array(t.checklist)) {
    const files = uniqueBy(array(task.evidence).map(ev => evidenceFile(t, ev)).filter(Boolean), f => f.name).filter(f => !owned.has(f.name));
    files.forEach(f => owned.add(f.name));
    if (files.length) groups.push({label:clean(changeTask(task.text, task.origin)?.title || task.text), kind:'evidence', files, n:array(t.checklist).indexOf(task) + 1});
  }
  const rest = artifactFiles(t).filter(f => !owned.has(f.name));
  if (rest.length) groups.unshift({label:'Results', kind:'artifacts', files:rest});
  return groups;
}
// ORCH-3461 (owner picked A, 8 Dec): a parent's Files tab also lists what its sub-tickets made (every level below, the
// dropped ones left out) in the same groups, each file with a "From <sub-ticket>" line that opens that sub-ticket.
// Linked, never copied: each entry keeps its own ticket (f.tid, f.from) for its address, its viewer and who added it.
const SUB_FILES_MAX = 60;  // the sub-tickets whose files one parent page reads; past that the page stays light
function subTicketsBelow(t) {
  const all = typeof tickets === 'function' ? tickets() : [], out = [], seen = new Set([t.id]);
  const walk = p => window.DashHelpers.childrenOf(all, p).forEach(c => {
    if (seen.has(c.id) || c.status === 'dropped' || out.length >= SUB_FILES_MAX) return;
    seen.add(c.id); out.push(ticketOf(c.id) || c); walk(c);
  });
  walk(t);
  return out;
}
function treeFileEntries(t) {
  const own = ticketFileEntries(t);
  return snapshot ? own : [...own, ...subTicketsBelow(t).flatMap(c => ticketFileEntries(c).map(f => ({...f, from:c})))];
}
// The sub-tickets' result files, and (with the Files tab open) their whole tickets: a live row keeps only its last proofs.
// Only with the parent's Files tab open: a parent with many sub-tickets must not read them all on every tab.
let subFilesDraw = 0;
const subFilesRender = () => { if (subFilesDraw) return; subFilesDraw = setTimeout(() => { subFilesDraw = 0; render(); }, 100); };  // one redraw for many answers
function loadSubTicketFiles(t, selected) {
  if (snapshot || !selected) return;
  for (const c of subTicketsBelow(t)) {
    loadArtifacts(c, false, t.id);
    if (c.slim && !fullMissing.has(String(c.id))) loadFullTicket(c.id);
  }
}
const fileFromWords = f => f.from ? 'From ' + [f.from.key, partName(f.from)].filter(Boolean).join(' ') : '';
const ticketFileCount = t => treeFileEntries(t).length;
// ---- Files tab (O-10; owner chose B, 28 Nov: a list with tags, a click opens the viewer. Improved 28 Nov after the
// preview: "there should still be an option to big preview or list; challenge the view itself, it's not good enough
// and also not detailed enough"; his earlier wish stands: it should feel like a solid file explorer).
// The question the tab answers: where is the file the helper made? So the list is grouped like an explorer's "group by":
// Result first (what the helper made as the result), then Evidence for each task, then Added by you. A row says what a
// file is at a glance: its kind icon, name and tags, size, when it changed and who added it, with the helper run it
// came from under the name. Pictures made from an original (the slides of a .pptx) sit right under the original,
// indented, each with its small picture. Two views, one switch: List (a click opens the existing file viewer) and Big
// preview (the list as a narrow column, the picked file large beside it, drawn by the same viewer, FileViewer.inline).
// Built from the master's file explorer (.files, .files-mid, .files-head, .files-row, .files-preview).
// Who added a file, in one word: You (a person attached it) or Helper (results and the files tasks proved).
const fileWho = f => f.role === 'Attached by you' ? 'You' : f.role === PEER_ROLE ? 'Another workspace' : 'Helper';
const FILES_VIEW_KEY = 'orch.ticket.files.view';
const filesUI = {q:'', qFor:'', sort:'changed', dir:-1, view:null, pick:new Map(), sub:new Map()};  // q: the search of ticket qFor
function filesView() {
  if (snapshot) return 'list';
  if (!filesUI.view) { try { filesUI.view = localStorage.getItem(FILES_VIEW_KEY) === 'preview' ? 'preview' : 'list'; } catch (_) { filesUI.view = 'list'; } }
  return filesUI.view;
}
function filesSetView(view) {
  filesUI.view = view;
  try { localStorage.setItem(FILES_VIEW_KEY, view); } catch (_) { /* this page view only */ }
  render();
}
const FILES_SEARCH_FROM = 7;
// The kind in words: the viewer's word, and a presentation or a document by its own name (O-09: the original is a file to download).
const fileKindWord = f => f.fileKind === 'other' ? kindWord(f.name) : viewerWord(f.fileKind);
const FILE_COLS = [['name', 'Name', ''], ['kind', 'Kind', 'kindcol'], ['size', 'Size', ''], ['changed', 'Changed', ''], ['by', 'Added by', '']];
// Who added a file and when, and the helper run it came from: the ticket's own history ("Added file …", "Attached …",
// the task's "Check … done") and its runs (#1781). A file whose line is gone keeps its file time and says Helper.
const FILE_LINE = /^(?:Added file|Attached) (.+)$/;
function fileOrigin(t, f) {
  const short = shortName(f), line = array(t.history).filter(e => { const m = FILE_LINE.exec(String(e?.text || '').trim()); return m && (m[1] === f.name || m[1] === short); }).pop();
  const theirs = f.role === PEER_ROLE ? peerFiles(t).get(f.name) : null;
  if (theirs) return {who:ticketActor(theirs.by, undefined, t), run:null, at:timeOf(theirs.at)};
  let by = line?.by || '', at = timeOf(line?.at);
  if (!line && f.kind === 'evidence') {
    const task = array(t.checklist).find(c => array(c.evidence).some(ev => evidenceFile(t, ev)?.name === f.name));
    const ev = array(task?.evidence).find(x => evidenceFile(t, x)?.name === f.name);
    const done = task && array(t.history).filter(e => new RegExp('^Check ' + task.id + ' done\\b').test(String(e?.text || ''))).pop();
    by = ev?.by || done?.by || task?.by || ''; at = timeOf(ev?.at) ?? timeOf(done?.at);
  }
  at = at ?? timeOf(f.mtime);
  const mine = f.role === 'Attached by you';
  const run = mine || at == null ? null : array(t.runs).filter(r => { const a = timeOf(r.started), b = r.ended ? timeOf(r.ended) : Date.now(); return a != null && a - 60000 <= at && at <= (b ?? a) + 120000; }).pop() || null;
  const who = (by ? ticketActor(by, undefined, t) : '') || (mine ? 'You' : 'Helper');
  return {who, run, at};
}
const fileRunWords = o => o.run ? 'Helper run of ' + localStamp(new Date(timeOf(o.run.started)).toISOString()) : '';
// Pictures made from an original: named after it ("Deck 1.png" under "Deck.pptx"), or "slide-1.png" / "page-2.png"
// when the ticket has exactly one presentation, document or PDF. A person's own pictures are never put under one.
const ORIGINAL_FILE = /\.(pptx?|key|odp|docx?|odt|pages|pdf|xlsx?|ods|numbers)$/i;
const fileStem = f => shortName(f).replace(/\.[^.]+$/, '').toLowerCase().replace(/[\s_.-]+/g, ' ').trim();
function filePictureGroups(all) {
  const originals = all.filter(f => ORIGINAL_FILE.test(f.name)), kids = new Map();
  if (!originals.length) return kids;
  for (const p of all.filter(f => f.fileKind === 'image' && f.role !== 'Attached by you')) {
    const s = fileStem(p);
    const owner = originals.find(o => { const os = fileStem(o); return os && s !== os && s.startsWith(os + ' ') && /^(slide |page |folie |seite )?\d+$/.test(s.slice(os.length + 1)); })
      || (originals.length === 1 && /^(slide|page|folie|seite) ?\d+$/.test(s) ? originals[0] : null);
    if (!owner) continue;
    if (!kids.has(owner)) kids.set(owner, []);
    kids.get(owner).push(p);
  }
  for (const list of kids.values()) list.sort((a, b) => a.name.localeCompare(b.name, undefined, {numeric:true}));
  return kids;
}
function sortedEntries(list, origin) {
  const time = f => Date.parse(f.mtime) || 0, size = f => Number.isFinite(f.size) ? f.size : -1;
  const by = {name:(a, b) => a.title.localeCompare(b.title, undefined, {numeric:true}), kind:(a, b) => fileKindWord(a).localeCompare(fileKindWord(b)) || a.title.localeCompare(b.title),
    size:(a, b) => size(a) - size(b), changed:(a, b) => time(a) - time(b), by:(a, b) => origin(a).who.localeCompare(origin(b).who) || time(a) - time(b)};
  const cmp = by[filesUI.sort] || by.changed, dir = filesUI.dir < 0 ? -1 : 1;
  return list.map((f, i) => [f, i]).sort((a, b) => dir * cmp(a[0], b[0]) || a[1] - b[1]).map(x => x[0]);
}
// What a file is on this ticket, as small tags after its name.
function fileTags(f) {
  if (f.role === 'Attached by you') return [['Added by you', '']];
  if (f.role === PEER_ROLE) return [[PEER_ROLE, '']];
  if (f.kind === 'evidence') return [[f.taskN ? 'Evidence for task ' + f.taskN : 'Evidence', f.task ? 'Task: ' + f.task : '']];
  return [['Result', '']];
}
// The groups of the list, in the order a person looks for them, and each file's pictures under it.
function fileSections(t, all) {
  // pictures sit under an original of their own ticket only (ORCH-3461: the list holds sub-tickets' files too)
  const origin = memoOrigin(t), kids = new Map([...new Set(all.map(f => f.tid))].flatMap(id => [...filePictureGroups(all.filter(f => f.tid === id))])), under = new Set([...kids.values()].flat());
  const q = filesUI.q.trim().toLowerCase();
  const hit = f => !q || (f.title + ' ' + f.name + ' ' + fileFromWords(f)).toLowerCase().includes(q);
  const top = all.filter(f => !under.has(f) && (hit(f) || (kids.get(f) || []).some(hit)));
  const loose = q ? [...under].filter(f => hit(f) && !top.some(o => (kids.get(o) || []).includes(f))) : [];
  const sections = [['Result', f => f.role === 'Result'], ['Evidence for tasks', f => f.kind === 'evidence' && f.role !== 'Attached by you'], ['Added by you', f => f.role === 'Attached by you'], [PEER_ROLE, f => f.role === PEER_ROLE]]
    .map(([label, fits]) => ({label, files:sortedEntries([...top, ...loose].filter(fits), origin)})).filter(s => s.files.length);
  return {sections, kids:f => q ? (kids.get(f) || []).filter(hit) : kids.get(f) || [], origin, count:sections.reduce((n, s) => n + s.files.length + s.files.reduce((m, f) => m + (q ? (kids.get(f) || []).filter(hit).length : (kids.get(f) || []).length), 0), 0)};
}
const memoOrigin = t => { const seen = new Map(); return f => seen.get(f) || seen.set(f, fileOrigin(f.from || t, f)).get(f); };
// The files in the order the list shows them (the viewer steps through them in this order too).
function visibleFileEntries(t, all) {
  const s = fileSections(t, all);
  return s.sections.flatMap(x => x.files.flatMap(f => [f, ...s.kids(f)]));
}
function filesHead() {
  return h('div', {className:'files-head', 'data-key':'files-head-row'}, FILE_COLS.map(([key, label, cls]) => {
    const on = filesUI.sort === key;
    const b = h('button', {type:'button', className:cls || null, 'aria-sort':on ? (filesUI.dir > 0 ? 'ascending' : 'descending') : 'none', 'aria-label':'Sort by ' + label.toLowerCase(), 'data-key':'files-sort-' + key}, label, window.UI?.chevron ? window.UI.chevron() : null);
    // a first click sorts the way that column reads best (newest and biggest first, names from A); read at the click,
    // because the page keeps this button and its first handler across redraws
    b.onclick = () => { filesUI.dir = filesUI.sort === key ? -filesUI.dir : (key === 'changed' || key === 'size' ? -1 : 1); filesUI.sort = key; render(); };
    return b;
  }));
}
const filePickKey = f => (f.from ? f.tid + ':' : '') + f.kind + '/' + f.name;
function filePicked(t, list) {
  const key = filesUI.pick.get(t.id);
  return list.find(f => filePickKey(f) === key) || list[0] || null;
}
function filePick(tid, f) {
  filesUI.pick.set(tid, filePickKey(f)); filesUI.sub.delete(tid);
  render();
  setTimeout(() => document.querySelector('[data-key="' + CSS.escape(fileItemKey(f)) + '"]')?.focus(), 0);
}
// A sub-ticket's file carries its ticket in its key: two sub-tickets may each have a "report.md" (ORCH-3461).
// What opens a file of the list: a sub-ticket's file in its own ticket, stepping through the parent's whole list.
const fileOpenArgs = (t, f) => f.from ? [f.tid, f.kind, f.name, t.id] : [t.id, f.kind, f.name];
const fileItemKey = f => 'file-item-' + (f.from ? f.tid + '-' : '') + f.kind + '-' + f.name;
// The "From <sub-ticket>" line of a sub-ticket's file: a link to that ticket (the row itself opens the file).
function fileSourceLink(f) {
  const a = h('a', {className:'files-from', href:href(f.tid), 'data-key':'file-source-' + f.tid + '-' + f.kind + '-' + f.name}, fileFromWords(f) + ' ›');
  a.onclick = e => e.stopPropagation();
  a.onkeydown = e => e.stopPropagation();
  return h('span', {className:'sub'}, a);
}
function fileListRow(t, f, s, child = null) {
  s = s || {origin:memoOrigin(t), kids:() => [], picked:''};
  const tags = child ? [] : fileTags(f), kind = fileKindWord(f), size = Number.isFinite(f.size) && f.size >= 0 ? sizeText(f.size) : '', when = f.mtime ? localStamp(f.mtime) : '';
  const o = s.origin(f), from = child ? 'From ' + shortName(child) : [f.kind === 'evidence' && f.task ? 'Task ' + (f.taskN || '') + ': ' + f.task : '', fileRunWords(o)].filter(Boolean).join(' · ');
  const preview = filesView() === 'preview', picked = preview && s.picked === filePickKey(f);
  const row = h('div', {className:'files-row' + (child ? ' files-child' : ''), role:'button', tabindex:'0', 'data-key':fileItemKey(f), 'aria-selected':preview ? String(picked) : null,
    'aria-label':[f.title, kind, ...tags.map(x => x[0]), child ? from : '', child ? '' : fileFromWords(f), 'added by ' + o.who, preview ? 'show' : 'open'].filter(Boolean).join(', ')},
    h('div', {className:'files-name'}, child && f.fileKind === 'image' && !snapshot ? h('img', {className:'files-pic', src:fileUrl(f.tid || t.id, f.kind, f.name, false, f), alt:'', loading:'lazy'}) : iconEl(fileIcon(f.name)),
      h('span', {title:f.title}, f.title, tags.map(([word, title]) => h('span', {className:'tag', title:title || null}, word)),
        !child && s.kids(f).length ? h('span', {className:'tag'}, s.kids(f).length + (s.kids(f).length === 1 ? ' picture' : ' pictures')) : null),
      f.named ? h('span', {className:'sub'}, shortName(f)) : null,
      !child && f.from ? fileSourceLink(f) : null,
      from ? h('span', {className:'sub', 'data-key':'file-from-' + (f.from ? f.tid + '-' : '') + f.name}, from) : null,
      h('span', {className:'sub phone'}, [kind, size, when, o.who].filter(Boolean).join(' · '))),
    h('span', {className:'kindcol cut'}, kind), h('span', {className:'num'}, size), h('span', {className:'cut', title:when}, when), h('span', {className:'cut', title:o.who}, o.who));
  // Read the page when clicked: a redraw keeps this row, so what was captured now could be out of date.
  const go = () => filesView() === 'preview' ? filePick(t.id, f) : previewFile(...fileOpenArgs(t, f));
  row.onclick = go;
  row.ondblclick = () => previewFile(...fileOpenArgs(t, f));
  row.onkeydown = e => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); return; }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    e.preventDefault();  // ↑ ↓ step through the list as in a file explorer (and pick, in Big preview)
    const rows = [...row.closest('.files-list').querySelectorAll('.files-row')], next = rows[rows.indexOf(row) + (e.key === 'ArrowDown' ? 1 : -1)];
    if (!next) return;
    next.focus();
    if (filesView() === 'preview') next.click();
  };
  return row;
}
function filesListBody(t, s) {
  return h('div', {className:'files-list', role:'group', 'aria-label':'Files'}, s.sections.flatMap(sec => [
    h('h3', {className:'files-group-h', 'data-key':'files-group-' + sec.label}, sec.label, h('span', {className:'meta'}, String(sec.files.length + sec.files.reduce((n, f) => n + s.kids(f).length, 0)))),
    ...sec.files.flatMap(f => [fileListRow(t, f, s), ...s.kids(f).map(k => fileListRow(t, k, s, f))])]));
}
// Big preview: the picked file large beside the list. An original with pictures shows its pictures (a strip to step
// through) and its own Download; a file the viewer cannot show says so with Download (the viewer's own message).
function filesBigPreview(t, s, list) {
  const f = filePicked(t, list);
  if (!f) return null;
  const o = s.origin(f), kids = s.kids(f), shown = kids.length ? kids : [f], at = Math.min(filesUI.sub.get(t.id) || 0, shown.length - 1);
  const host = h('div', {className:'fv-stage fv-inline', 'data-key':'files-big-' + t.id, role:'region', 'aria-label':'Preview of ' + f.title});
  if (!snapshot && typeof setTimeout === 'function') setTimeout(() => filesBigDraw(t.id, shown, at), 0);
  const facts = [['Kind', fileKindWord(f) + (kids.length ? ' · ' + kids.length + (kids.length === 1 ? ' picture made from it' : ' pictures made from it') : '')],
    ['Size', Number.isFinite(f.size) ? sizeText(f.size) : ''], ['Changed', f.mtime ? localStamp(f.mtime) : ''], ['Added by', o.who], ['Helper run', o.run ? localStamp(new Date(timeOf(o.run.started)).toISOString()) : ''],
    ['From', f.from ? fileFromWords(f).slice(5) : ''], ['For', f.kind === 'evidence' && f.task ? 'Task ' + (f.taskN || '') + ': ' + f.task : ''], ['File name', f.named ? shortName(f) : '']].filter(x => x[1]);
  return h('section', {className:'files-preview', 'aria-label':'Big preview', 'data-key':'files-preview-' + t.id},
    // the file's name and what to do with it on one line above the preview (as an explorer's preview pane): always in view
    h('div', {className:'files-preview-h'}, iconEl(fileIcon(f.name)), h('h3', {}, f.title), fileTags(f).map(([w, title]) => h('span', {className:'tag', title:title || null}, w)),
      h('div', {className:'files-acts'},
        ticketButton('Open big', 'outline sm', () => previewFile(...fileOpenArgs(t, f)), {'data-key':'files-open-big'}),
        h('a', {className:'btn ghost sm', href:fileUrl(f.tid || t.id, f.kind, f.name, true), download:shortName(f), 'data-key':'files-download'}, 'Download'),
        ticketButton('Copy link', 'ghost sm', () => copyFileLink(fileUrl(f.tid || t.id, f.kind, f.name)), {'data-key':'files-copy'}))),
    host,
    h('dl', {className:'split-facts'}, facts.map(([k, v]) => h('div', {}, h('dt', {}, k), h('dd', {}, v)))));
}
// The preview area draws itself (the page's redraw leaves it alone: `mounts`); it is drawn again only for another file.
function filesBigDraw(tid, shown, at) {
  const host = document.querySelector('[data-key="files-big-' + CSS.escape(tid) + '"]');
  if (!host || !window.FileViewer?.inline) return;
  const t = ticketOf(tid);
  const files = shown.map(f => fileEntry(f.from ? ticketOf(f.tid) || {id:f.tid} : t || {id:tid}, {kind:f.kind}, f)).map((x, i) => ({...x, title:shown[i].title}));
  const key = files.map(f => f.tid + ':' + f.kind + '/' + f.name + '@' + (f.mtime || '')).join('|') + '#' + at;
  const top = host.getBoundingClientRect().top + (window.scrollY || 0);
  document.body.style.setProperty('--fv-inline-top', Math.round(top + 24) + 'px');
  const pair = host.closest('.files-pair');
  if (pair) document.body.style.setProperty('--files-pair-top', Math.round(pair.getBoundingClientRect().top + (window.scrollY || 0)) + 'px');
  if (host._filesKey === key) return;
  host._filesKey = key;
  if (typeof mounts === 'object' && !mounts.has(host)) mounts.set(host, {destroy() {}});
  window.FileViewer.inline(host, {files, index:at, onGo:i => { filesUI.sub.set(tid, i); filesBigDraw(tid, shown, i); }});
}
function filesPanelBody(t, all) {
  const s = fileSections(t, all);
  if (!s.count) return h('p', {className:'muted', 'data-key':'files-none'}, all.length ? 'No files match. Clear the search.' : 'No files attached yet. Files your helper attaches appear here.');
  if (filesView() === 'preview') {
    const list = visibleFileEntries(t, all), first = filePicked(t, list);
    s.picked = first ? filePickKey(first) : '';
    return h('div', {className:'files files-pair', 'data-key':'files-pair'},
      h('div', {className:'files-mid', 'data-key':'files-collection'}, filesListBody(t, s)), filesBigPreview(t, s, list));
  }
  return h('div', {className:'files-mid', 'data-key':'files-collection'}, filesHead(), filesListBody(t, s));
}
function filesSearch() {
  const search = h('input', {type:'search', className:'input files-search', placeholder:'Search files', 'aria-label':'Search files', 'data-key':'files-search', value:filesUI.q});
  search.value = filesUI.q;
  search.oninput = () => { filesUI.q = search.value; render(); };
  return search;
}
function filesViewSwitch() {
  const view = filesView();
  return h('div', {className:'segmented', role:'group', 'aria-label':'View', 'data-key':'files-view'}, [['list', 'List'], ['preview', 'Big preview']].map(([id, label]) => {
    const b = ticketButton(label, '', null, {'aria-pressed':String(view === id), 'data-key':'files-view-' + id});
    b.onclick = () => filesSetView(id);
    return b;
  }));
}
function artifactsPanel(t) {
  if (snapshot) {  // a saved copy cannot read files: names only, no controls
    const groups = ticketFileGroups(t);
    return [h('div', {className:'section-head'}, h('h2', {}, 'Files'), h('span', {className:'meta'}, ticketFileCount(t) + (ticketFileCount(t) === 1 ? ' file' : ' files'))),
      groups.length ? groups.map(g => h('section', {className:'file-group', 'data-key':'file-group-' + g.label}, h('h3', {className:'meta'}, g.kind === 'evidence' ? 'For: ' + g.label : g.label), g.files.map(f => ticketFileRow(t, g.kind, f))))
        : h('p', {className:'muted'}, 'No files attached yet.')];
  }
  if (filesUI.qFor !== t.id) { filesUI.q = ''; filesUI.qFor = t.id; }  // a search typed on another ticket does not filter this one
  const all = treeFileEntries(t), hit = artifactData.get(t.id);
  // the list did not load (no answer, an error): say so with one Try again instead of the loading rows for ever
  if (!all.length && hit && hit.data === null) return [stateNote('The files did not load', 'The dashboard could not read them just now.', 'error', {label:'Try again', onClick:() => { artifactData.delete(t.id); render(); }})];
  if (!all.length && !hit?.data) return [h('div', {className:'sk-stack', 'aria-busy':'true', 'aria-label':'Loading files', 'data-key':'files-skeleton'},
    [0, 1, 2].map(i => h('span', {className:'skeleton sk-row', 'data-key':'skeleton-' + i})))];
  const search = all.length >= FILES_SEARCH_FROM ? filesSearch() : null;
  return [all.length ? h('div', {className:'tab-head', 'data-key':'files-head'}, filesViewSwitch(), search) : null, filesPanelBody(t, all)];
}
// A helper orch could not name ("agent:unknown": a helper's own command with no tool name in its environment) is never
// shown as "Unknown": it is the helper working on the ticket (its run), else the helper that last wrote on the ticket
// with a name, else plainly "Helper". Without a ticket: "Helper".
const NO_NAME_HELPER = /^agent:unknown$/i;
function ticketHelperName(t) {
  const claim = t && state.runs?.[t.id]?.claim;
  if (claim && (claim.label || (claim.agent && !/^unknown$/i.test(claim.agent)))) return window.DashHelpers.agentLabel(state.settings, claim);
  const named = array(t && t.history).slice().reverse().find(e => /^agent:[A-Za-z0-9_.@-]{1,64}$/.test(e?.by || '') && !NO_NAME_HELPER.test(e.by));
  return named ? window.DashHelpers.agentLabel(state.settings, {agent:named.by.slice(6)}) : 'Helper';
}
// "by You" mid-sentence reads "by you"
const byActor = (by, person, t) => (w => w === 'You' ? 'you' : w)(ticketActor(by, person, t));
function ticketActor(by, person, t) {
  if (NO_NAME_HELPER.test(by || '')) return ticketHelperName(t);
  // ORCH-3006: the person's own line reads "You" whether it was done in the terminal (the login) or on this page
  if (!person && window.DashHelpers.isOwnLine && window.DashHelpers.isOwnLine(by, state)) return 'You';
  // a line stamped with a person of the list (a phone's line, ORCH-1164) reads as that person, as on the Activity tab
  const listed = window.DashHelpers.listedName && window.DashHelpers.listedName(person || by);
  if (listed) return listed;
  if (typeof chatDmName === 'function' && chatDmName(by)) return chatDmName(by);  // another workspace answered: its contact name
  // ORCH-3739: a line another workspace's message made names that workspace, never its raw id
  const relay = /^agent:relay from (\S+)$/.exec(by || '');
  if (relay) return window.DashHelpers.relaySender(relay[1], state, t);
  return /^agent:/.test(by || '') || array(state.settings?.agents).some(a => a.name === by) ? window.DashHelpers.agentLabel(state.settings, {agent:String(by).replace(/^agent:/, '')}) : name(window.DashHelpers.personName(by, state));
}
// A small chip per proof worth opening: a file opens its preview, a PR or web address opens in a new tab.
function taskProofChips(t, task) {
  const chips = uniqueBy(array(task.evidence), ev => proofKey(t, ev)).map(ev => {
    const kind = ev.type || ev.kind, file = evidenceFile(t, ev), label = proofLabel(ev);
    // a real click handler (h() only sets attributes, so an onclick there would be a dead attribute)
    if (file && !snapshot) return Object.assign(button(clean(ev.title || file.name.split('/').pop()), 'chip proof-chip', () => previewFile(t.id, 'evidence', file.name)), {title:'Open'});
    if (file) return h('span', {className:'chip proof-chip'}, clean(ev.title || file.name.split('/').pop()));
    if (['pr', 'url'].includes(kind) && /^https?:\/\//i.test(String(ev.ref || ''))) return h('a', {className:'chip proof-chip', href:safeHref(ev.ref), target:'_blank', rel:'noopener noreferrer'}, label);
    return null;
  }).filter(Boolean);
  return chips.length ? h('div', {className:'task-proofs row'}, chips.slice(0, 4)) : null;
}
// A change request (origin "change_request", text = the note; older ones are stored as "Change: <note>" without origin) is shown as a
// task title with what you asked below it.
function changeTask(text, origin) {
  const m = origin === 'change_request' ? [null, String(text || '')] : /^Change:\s*([\s\S]+)$/.exec(String(text || '').trim());
  if (!m || !m[1].trim()) return null;
  const asked = m[1].trim();
  const first = asked.split(/\r?\n/)[0].replace(/^(?:please|pls|can you|could you|would you)\s+(?:please\s+)?/i, '').replace(/[.!?\s]+$/, '').slice(0, 80);
  return {title:first ? first.charAt(0).toUpperCase() + first.slice(1) : asked, asked};
}
// ---- Tasks tab (O-12 improved; owner, 28 Nov after the preview: "the menu to manage the asks is not nice, maybe some
// more drag and drop, compacter, nicer to edit, feels overall not nice"). One line per task: the tick (its state) at
// the left, the title, one grey snippet of what came out, a tag only for Working / Check failed / Won't do, the
// evidence chips, and a quiet "…" (Edit, Move up, Move down, Won't do / Open again, Remove) that opens in the top layer.
// A row is dragged to its place (keyboard: Alt+↑ / Alt+↓ on its title, or Move up / Move down in "…"); a click on the
// title edits it in place (Enter saves, Esc cancels, a click elsewhere saves what was typed); "Won't do" asks its
// optional reason in the same place. One field at the bottom adds a task. No separate menu form, no window.
// Every handler reads the ticket as it is at the click: the page keeps a button it drew once, with its first handler.
const taskEdit = {tid:null, cid:null, mode:'', value:'', busy:false};  // the one task edited in place ('text' or 'reason')
const taskEditKey = (tid, cid) => 'task-edit-' + tid + '-' + cid;
function taskNow(tid, cid) {
  const t = typeof ticketOf === 'function' ? ticketOf(tid) : null, list = array(t?.checklist), i = list.findIndex(c => c.id === cid);
  return {t, list, i, task:list[i] || null};
}
// the keyboard goes back to the task only when it has nowhere else to be (the edit box it was in is gone): a person who
// already went on (opened another task's "…") keeps where they are
const taskFocus = cid => setTimeout(() => { const at = document.activeElement; if (at && at !== document.body && at.isConnected) return; document.querySelector('[data-key="task-title-' + cid + '"]')?.focus(); }, 0);
function taskEditStart(tid, cid, mode) {
  const {task} = taskNow(tid, cid);
  if (!task) return;
  Object.assign(taskEdit, {tid, cid, mode, value:mode === 'text' ? String(task.text || '') : '', busy:false});
  render();
  // The field takes the keyboard, with its text selected, in the same step that draws it. Selecting it a moment later
  // (a timer) selected what the person had typed meanwhile on a slow page, and their next key replaced it (ORCH-2725).
  // Only when the field is not drawn yet does a timer hand it the keyboard, and then it leaves a field alone that
  // already has it.
  const take = late => {
    const box = document.querySelector('[data-key="' + taskEditKey(tid, cid) + '"]');
    if (!box) return false;
    if (late && document.activeElement === box) return true;
    box.focus(); if (mode === 'text') box.select();
    return true;
  };
  if (!take(false)) setTimeout(() => take(true), 0);
}
function taskEditEnd(back = true) {
  const cid = taskEdit.cid;
  locks.delete(taskEditKey(taskEdit.tid, cid));
  Object.assign(taskEdit, {tid:null, cid:null, mode:'', value:'', busy:false});
  render();
  if (back && cid) taskFocus(cid);
}
async function taskEditSave(tid, cid) {
  const {task} = taskNow(tid, cid), mode = taskEdit.mode, value = taskEdit.value.trim();
  if (!task || taskEdit.busy || taskEdit.cid !== cid) return;
  if (mode === 'text' && (!value || value === task.text)) { taskEditEnd(); return; }
  taskEdit.busy = true;
  const r = mode === 'reason' ? await act('check.wont_do', {ticket:tid, check:cid, reason:value}) : await act('check.edit', {ticket:tid, check:cid, text:value, was:task.text});
  if (taskEdit.tid !== tid || taskEdit.cid !== cid) {  // the person edits another task by now: that box stays as it is
    locks.delete(taskEditKey(tid, cid));
    if (!r.ok) window.orch.toast(changeError(r), 'error'); else render();
    return;
  }
  taskEdit.busy = false;
  if (!r.ok) { window.orch.toast(changeError(r), 'error'); return; }  // the field stays, with what was typed
  taskEditEnd();
}
function taskEditBox(t, task) {
  const key = taskEditKey(t.id, task.id), reason = taskEdit.mode === 'reason', tid = t.id, cid = task.id;
  const box = h('input', {type:'text', className:'input task-edit', 'data-key':key, maxlength:reason ? '200' : '500',
    'aria-label':reason ? "Why not? Optional. Enter marks it Won't do, Esc goes back" : 'Task. Enter saves, Esc cancels', placeholder:reason ? "Why not? (optional) · Enter: Won't do · Esc: back" : 'Task'});
  box.value = taskEdit.value;
  box.addEventListener('input', () => { taskEdit.value = box.value; });
  box.addEventListener('focusin', () => locks.add(key));  // focusin, as the rule test of the page code wants (test_views)
  box.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); taskEditSave(tid, cid); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); taskEditEnd(); }
  });
  // a click elsewhere saves what was typed (a reason only counts with Enter or its button: elsewhere goes back)
  box.addEventListener('blur', e => {
    if (taskEdit.cid !== cid || taskEdit.busy || e?.relatedTarget?.dataset?.key === key + '-wont') return;
    if (taskEdit.mode === 'text') taskEditSave(tid, cid); else taskEditEnd(false);
  });
  if (!reason) return box;
  // ORCH-3942: on a phone there is often no Enter (the keyboard's Done only leaves the field), so the reason field
  // has its own Won't do button. Pressing it keeps the field from losing the keyboard first, so the press still
  // lands on the button before the row is drawn again.
  const wont = h('button', {type:'button', className:'btn outline sm', 'data-key':key + '-wont'}, "Won't do");
  wont.addEventListener('mousedown', e => e.preventDefault());
  wont.onclick = () => taskEditSave(tid, cid);
  return [box, wont];
}
async function taskMove(tid, cid, dir) {
  const {list, i, task} = taskNow(tid, cid), j = i + dir;
  if (!task || j < 0 || j >= list.length || !list[j]?.id) return;
  const r = dir < 0 ? await taskAct('check.move', {ticket:tid, check:list[j].id, after:cid}) : await taskAct('check.move', {ticket:tid, check:cid, after:list[j].id});
  if (r.ok) { window.orch.toast(taskPlaceWords(tid, cid), 'ok'); taskFocus(cid); }
}
function taskPlaceWords(tid, cid) {
  const {list, i, task} = taskNow(tid, cid);
  return task ? 'Moved: ' + oneLine(changeTask(task.text, task.origin)?.title || task.text, 40) + ' is task ' + (i + 1) + ' of ' + list.length + '.' : 'Moved.';
}
// A drop puts the task right before another (or at the end): `orch check move` knows "after", so the top takes one
// move per task above it (each nearest first, after the dragged one).
async function taskPlaceBefore(tid, cid, beforeId) {
  const {list, i} = taskNow(tid, cid), ids = list.map(c => c.id), rest = ids.filter(x => x !== cid);
  if (i < 0 || beforeId === cid) return;
  let ok = true;
  if (beforeId == null) { if (ids[ids.length - 1] !== cid) ok = (await taskAct('check.move', {ticket:tid, check:cid, after:rest[rest.length - 1]})).ok; }
  else {
    const at = rest.indexOf(beforeId);
    if (at < 0 || ids[i + 1] === beforeId) return;
    if (at > 0) ok = (await taskAct('check.move', {ticket:tid, check:cid, after:rest[at - 1]})).ok;
    else for (const above of ids.slice(0, i).reverse()) { if (!(ok = (await taskAct('check.move', {ticket:tid, check:above, after:cid})).ok)) break; }
  }
  if (ok) { window.orch.toast(taskPlaceWords(tid, cid), 'ok'); taskFocus(cid); }
}
let taskDrag = null;  // {tid, cid} while a task row is dragged
function taskDragBind() {
  if (taskDragBind.done || typeof document !== 'object') return;
  taskDragBind.done = true;
  const rowAt = e => e.target.closest?.('[data-drag-row][data-task-row]');
  const clear = () => document.querySelectorAll('[data-drag-row]:is(.dragging,.drop-before,.drop-after)').forEach(n => n.classList.remove('dragging', 'drop-before', 'drop-after'));
  document.addEventListener('dragstart', e => {
    const row = rowAt(e);
    if (!row || !e.target.closest?.('.menu-grip[draggable="true"]')) return;
    e.dataTransfer.setDragImage?.(row, 0, 0);
    taskDrag = {tid:row.dataset.ticket, cid:row.dataset.taskRow};
    e.dataTransfer.setData('text/plain', taskDrag.cid);
    e.dataTransfer.effectAllowed = 'move';
    row.classList.add('dragging');
  });
  document.addEventListener('dragover', e => {
    const row = rowAt(e);
    if (!row || !taskDrag || row.dataset.ticket !== taskDrag.tid) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    const box = row.getBoundingClientRect(), after = e.clientY > box.top + box.height / 2;
    document.querySelectorAll('[data-drag-row]:is(.drop-before,.drop-after)').forEach(n => { if (n !== row) n.classList.remove('drop-before', 'drop-after'); });
    row.classList.toggle('drop-before', !after);
    row.classList.toggle('drop-after', after);
  });
  document.addEventListener('drop', e => {
    const row = rowAt(e);
    if (!row || !taskDrag || row.dataset.ticket !== taskDrag.tid) return;
    e.preventDefault();
    const {tid, cid} = taskDrag, after = row.classList.contains('drop-after'), target = row.dataset.taskRow;
    taskDrag = null; clear();
    if (target === cid) return;
    const rest = taskNow(tid, cid).list.map(c => c.id).filter(x => x !== cid);
    taskPlaceBefore(tid, cid, after ? (rest[rest.indexOf(target) + 1] ?? null) : target);
  });
  document.addEventListener('dragend', () => { taskDrag = null; clear(); });
}
// The quiet "…" of a row: everything else a task can do, in a menu in the top layer (kit menu-layer, O-08).
function taskMenu(t, task, i, list) {
  const tid = t.id, cid = task.id, label = clean(changeTask(task.text, task.origin)?.title || task.text);
  const item = (text, key, run, cls = '') => ticketButton(text, 'menu-item' + cls, e => { e?.currentTarget?.closest?.('details')?.removeAttribute('open'); run(); }, {role:'menuitem', 'data-key':key + cid});
  const resolved = window.DashHelpers.resolved(task);
  return h('details', {className:'menu menu-layer task-menu', 'data-key':'task-menu-' + cid},
    h('summary', {className:'btn ghost icon xs', 'aria-label':'More for ' + label, 'data-key':'task-more-' + cid}, iconEl('more')),
    h('div', {className:'menu-pop', role:'menu'},
      item('Edit', 'task-rename-', () => taskEditStart(tid, cid, 'text')),
      i > 0 ? item('Move up', 'task-up-', () => taskMove(tid, cid, -1)) : null,
      i < list.length - 1 ? item('Move down', 'task-down-', () => taskMove(tid, cid, 1)) : null,
      resolved ? item('Open again', 'task-reopen-', async () => { const r = await act('check.reopen', {ticket:tid, check:cid}); render(); if (!r.ok) window.orch.toast(r.text, 'error'); else taskFocus(cid); })
        : item("Won't do…", 'task-wont-', () => taskEditStart(tid, cid, 'reason')),
      item('Remove', 'task-remove-', () => taskAct('check.remove', {ticket:tid, check:cid}).then(r => { if (r.ok) window.orch.toast('Removed. It stays in the Activity.', 'ok'); }))));
}
// The grey snippet after the title: what came out (a done task), who is on it, or the reason it is left out.
function taskSnippet(t, task, doing, change) {
  if (task.wont_do) return {text:task.reason ? window.DashHelpers.WONT_DO + ': ' + clean(task.reason) : window.DashHelpers.WONT_DO + '. No reason was given.', key:'task-note-' + (task.id || '')};
  const line = ticketTaskLine(t, task, doing), key = line ? line.dataset?.key || line.attrs?.['data-key'] || null : null;
  return {text:[change ? 'You asked: ' + clean(change.asked) : '', line ? taskLineText(line) : ''].filter(Boolean).join(' · '), key};
}
const taskLineText = node => node == null ? '' : typeof node === 'string' ? node : node.textContent ?? (Array.isArray(node.children) ? node.children.map(taskLineText).join('') : '');
function taskRows(t) {
  // a task that is gone (removed while it was edited) leaves no edit behind
  if (!snapshot && taskEdit.tid === t.id && !array(t.checklist).some(c => c.id === taskEdit.cid)) { locks.delete(taskEditKey(t.id, taskEdit.cid)); Object.assign(taskEdit, {tid:null, cid:null, mode:'', value:'', busy:false}); }
  if (!snapshot) taskDragBind();
  const list = array(t.checklist), live = ticketRunLive(t);
  return list.map((task, i) => {
    const doing = !task.wont_do && task.state === 'doing', change = changeTask(task.text, task.origin), failed = taskCheckFailed(t, task);
    const tid = t.id, cid = task.id, own = !snapshot && !!cid, editing = own && taskEdit.tid === tid && taskEdit.cid === cid;
    const mark = snapshot || !cid ? (task.wont_do ? h('span', {className:'muted'}, '–') : task.done ? h('span', {className:'good'}, iconEl('check')) : h('span', {className:'dot ' + (doing && live ? 'working' : 'idle')}))
      : h('button', {type:'button', className:'task-check' + (task.wont_do ? ' muted' : task.done ? ' on' : ''), role:task.wont_do ? null : 'checkbox', 'aria-checked':task.wont_do ? null : String(!!task.done), 'aria-label':task.wont_do ? 'Open again' : clean(task.text), 'data-key':'task-check-' + cid}, task.wont_do ? '–' : task.done ? iconEl('check') : null);
    if (own) mark.onclick = () => toggleTask(tid, cid);
    const words = clean(change ? change.title : task.text);
    let title;
    if (editing) title = taskEditBox(t, task);
    else if (own) {
      // ORCH-5663: a task with a web address shows its words as a line with the link and a small "Edit task" button;
      // the strike-through of a won't-do task and the helper's spinner then belong to the words, not to the button
      const linked = /https?:\/\//i.test(words) && !!window.FileViewer?.linkText;
      const spin = doing && live ? h('span', {className:'ticket-spinner', 'aria-hidden':'true'}) : null;
      title = h('button', {type:'button', className:'task-title task-title-btn' + (task.wont_do && !linked ? ' task-wont' : ''), title:words, 'aria-label':words + '. Change the text; Alt+arrow keys move it', 'data-key':'task-title-' + cid},
        linked ? 'Edit task' : [spin, words]);
      title.onclick = () => taskEditStart(tid, cid, 'text');
      title.onkeydown = e => { if (e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) { e.preventDefault(); taskMove(tid, cid, e.key === 'ArrowUp' ? -1 : 1); } };
      if (linked) title = h('div', {className:'stack-sm'}, h('p', {className:'task-title' + (task.wont_do ? ' task-wont' : '')}, spin, window.FileViewer.linkText(words)), title);
    } else title = h('p', {className:'task-title' + (task.wont_do ? ' task-wont' : '')}, doing && live ? h('span', {className:'ticket-spinner', title:'Helper is working', 'aria-label':'Helper is working'}) : null, words);
    const snippet = editing ? {text:''} : taskSnippet(t, task, doing, change);
    const state = failed ? 'Check failed' : doing ? taskWord(task, live) : '';
    return h('li', {className:'task-row' + (task.wont_do ? ' skipped' : ''), 'data-key':'task-' + (cid || i), 'data-task-row':own ? cid : null, 'data-ticket':own ? tid : null,
      'data-drag-row':own ? '' : null},
      own ? h('span', {className:'menu-grip', 'aria-hidden':'true', title:'Drag to move', draggable:!editing ? 'true' : null}, iconEl('grip')) : null,
      mark,
      h('div', {className:'grow task-line'}, title,
        snippet.text ? h('p', {className:'meta task-snippet', title:snippet.text, 'data-key':snippet.key || null}, snippet.text) : null,
        editing ? null : taskProofChips(t, task)),
      state ? h('span', {className:'meta task-word' + (failed ? ' bad' : '')}, state) : null,
      own && !editing ? taskMenu(t, task, i, list) : null);
  });
}
// The one task list (Tasks tab, a role's All tasks).
const taskList = t => h('ol', {className:'task-list tasks-list', 'data-key':'tasks'}, taskRows(t));
// ORCH-236: a task can be renamed, moved up or down and removed from its "..." menu (orch check edit / move / remove;
// a removed task stays in the history).
async function taskAct(op, args) {
  const result = await act(op, args);
  if (!result.ok) window.orch.toast(changeError(result), 'error');
  render();
  return result;
}
// Draft E (ORCH-778): one line under a task. A done task says what came out (its summary or the last evidence) and
// when; the task the helper is on says so; a task still to do shows nothing.
function ticketTaskLine(t, task, doing) {
  if (task.wont_do) return null;
  if (task.done) {
    const ev = array(task.evidence).slice(-1)[0];
    const outcome = window.DashHelpers.outcome(task), said = clean(window.DashHelpers.cleanOutcome(task.summary)) || (outcome === 'Completed.' ? '' : clean(outcome));
    const line = [said, ev?.at ? window.DashHelpers.stamp(ev.at, Date.now()) : ''].filter(Boolean).join(' · ');
    return line ? h('p', {className:'meta task-proof', 'data-key':'task-result-' + (task.id || '')}, line) : null;
  }
  if (!doing) return null;
  if (window.DashHelpers.startFailure(t, state.runs?.[t.id], state.settings)) return h('p', {className:'meta task-proof'}, 'Not started yet.');
  // ORCH-1850: a mark with no live run says who marked it and when, never that a helper is on it
  return h('p', {className:'meta task-proof', 'data-key':'task-marked-' + (task.id || '')}, ticketRunLive(t) ? 'The helper is on it.' : taskMarkedLine(task, t));
}
// Draft E (ORCH-778): the Tasks tab opens with one line: a bar with one step per task and "N of M tasks done".
// O-12 improved: the tasks follow, one line each; the field to add one is at the bottom, always there.
function ticketTaskBar(list) {
  const done = list.filter(c => c.done && !c.wont_do).length, open = list.filter(c => !c.wont_do).length;
  return h('div', {className:'progress-steps', role:'progressbar', 'aria-label':'Tasks done', 'aria-valuemin':'0', 'aria-valuemax':String(open), 'aria-valuenow':String(done), 'data-key':'tasks-bar'},
    list.map(c => h('span', {className:c.wont_do ? 'skipped' : c.done ? 'done' : c.state === 'doing' ? 'doing' : null})));
}
function ticketTasksPanel(t) {
  // the count leaves won't-do tasks out and names them (owner words: "7 of 9 tasks done"); the bar still shows them.
  // ORCH-476: the numbers come from the one count source (core progress), the same as Progress and Home.
  const list = array(t.checklist), p = window.DashHelpers.progressOf(state?.counts, t), total = p.total, skipped = p.wont_do, done = p.done;
  const canAdd = !snapshot && t.status !== 'done';
  return [h('div', {className:'tab-head', 'data-key':'tasks-head'}, total ? ticketTaskBar(list) : null,
    h('strong', {}, total ? done + ' of ' + (total - skipped) + (total - skipped === 1 ? ' task done' : ' tasks done') : 'No tasks yet.'), skipped ? h('span', {className:'meta'}, skipped + ' ' + window.DashHelpers.WONT_DO.toLowerCase()) : null,
    !snapshot && list.length > 1 ? h('span', {className:'meta task-hint'}, 'Drag a task to move it · click its text to change it') : null),
  total ? taskList(t) : null,
  canAdd ? addTaskRow(t, 'tasks') : null];
}
// "+ Add task": one line, Enter adds it (orch check add). The draft is kept while the page refreshes.
// ORCH-6547: Enter takes the words at once and frees the box; tasks typed while one is still being saved wait in line,
// so each stays its own task and the order stays.
let addTaskLine = Promise.resolve(), addTaskWaits = 0;
function addTaskRow(t, scope) {
  if (snapshot) return null;
  const key = 'add-task-' + scope + '-' + t.id;
  const input = el('input', 'input');
  Object.assign(input, {type:'text', placeholder:'Add a task · Enter', maxLength:500, name:'task'});
  input.setAttribute('aria-label', 'Add a task');
  const form = el('form', 'row add-task task-add-end');
  form.dataset.key = key;
  const send = button('Add', 'outline sm', null);
  send.type = 'submit';
  form.append(input, send);
  input.addEventListener('focusin', () => locks.add(key));
  input.addEventListener('blur', () => { if (!input.value.trim()) locks.delete(key); });
  const add = async text => {
    const result = await act('check.add', {ticket:t.id, text});
    if (!result.ok) {  // refused: the words come back, in front of what was typed since
      input.value = [text, input.value].filter(Boolean).join(' ');
      locks.add(key);
      window.orch.toast(result.text, 'error');
      return;
    }
    if (!input.value.trim() && addTaskWaits === 1) locks.delete(key);  // nothing typed since, no other in line
    render();
    window.orch.toast('Added: ' + text, 'ok', undefined, {name:text});
  };
  form.addEventListener('submit', event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text && addTaskWaits) return;  // a double click is no empty task
    if (!text) { window.orch.toast('Type the task first.', 'error'); input.focus(); return; }
    input.value = '';
    addTaskLine = (addTaskWaits++ ? addTaskLine.then(() => add(text)) : add(text)).catch(() => {}).then(() => { addTaskWaits--; });
    return addTaskLine;
  });
  return form;
}
// The selected tab lives on the address (#ticket/<id>?tab=tasks) so a reload or a shared link keeps it.
function writeTicketTab(id, tab) {
  if (typeof history !== 'object' || typeof location !== 'object' || String(location.hash || '').split('?')[0] !== href(id)) return;
  const next = href(id) + (tab && tab !== 'overview' ? '?tab=' + encodeURIComponent(tab) : '');
  if (location.hash !== next) history.replaceState(null, '', next);
}
function tabFromAddress(id) {
  if (typeof location !== 'object') return '';
  const full = String(location.hash || ''), at = full.indexOf('?');
  return full.slice(0, at < 0 ? full.length : at) === href(id) && at >= 0 ? new URLSearchParams(full.slice(at + 1)).get('tab') || '' : '';
}
function selectTicketTab(id, tab, focusQuestion = false) {
  ticketTabs.set(id, tab);
  writeTicketTab(id, tab);
  render();
  if (focusQuestion) {
    const host = main.querySelector('[data-question]');
    if (host) { host.setAttribute('tabindex', '-1'); (host.querySelector('button,input,textarea') || host).focus(); }
  }
}
// ---- Texts from the phone: voice, photos, files, places and feedback shown as people would read them.
const PHONE_IMG = /\.(png|jpe?g|gif|webp)$/i;
function phoneEntry(tid, entry) {
  const p = window.DashHelpers.phoneParts(entry.text, tid);
  if (!p) return null;
  // a phone file is written once, when its text arrives: the text's time names its version (ORCH-524)
  const src = (n, dl) => fileUrl(tid, 'files', n, dl, entry.at ? {mtime:String(entry.at)} : null);
  const body = p.parts.map(x => {
    if (x.type === 'voice') return h('p', {className:'phone-voice'}, iconEl('play'), x.transcript ? '“' + clean(x.transcript) + '”' : 'Voice message (nothing could be understood)', x.lang ? h('span', {className:'meta'}, ' · ' + clean(x.lang)) : null);
    if (x.type === 'sound') return snapshot ? h('p', {className:'meta'}, 'Voice recording') : h('audio', {className:'phone-audio', controls:true, preload:'none', src:src(x.name)});
    if (x.type === 'photo' && PHONE_IMG.test(x.name) && !snapshot) return h('a', {className:'phone-photo', href:src(x.name), target:'_blank', rel:'noopener noreferrer', title:'Open the photo'}, h('img', {className:'phone-thumb', src:src(x.name), alt:clean(x.name), loading:'lazy'}));
    if (x.type === 'photo' || x.type === 'file') return h('p', {className:'phone-file'}, iconEl(x.type === 'photo' ? 'image' : 'file'), snapshot ? clean(x.name) : h('a', {href:src(x.name, true), download:x.name.split('/').pop()}, clean(x.name)));
    if (x.type === 'location') return h('p', {className:'phone-place'}, 'Location' + (x.label ? ': ' + clean(x.label) : ''), ' ', h('a', {href:x.url, target:'_blank', rel:'noopener noreferrer'}, 'Open in Maps'));
    if (x.type === 'feedback') return h('p', {className:'phone-feedback'}, x.approve ? '👍 Looks good on ' : 'Changes wanted on ', h('b', {}, clean(x.title)), x.rev ? h('span', {className:'meta'}, ' · ' + clean(x.rev)) : null);
    if (x.type === 'pin') return h('p', {className:'phone-pin'}, h('span', {className:'chip'}, clean(x.n)), ' ', x.where ? h('span', {className:'meta'}, clean(x.where) + (x.said ? ': ' : '')) : null, clean(x.said));
    return h('p', {className:'meta'}, clean(x.text));
  });
  return h('div', {className:'phone-entry'}, p.text ? h('p', {}, clean(p.text)) : null, body);
}
// Ticket-only controls bind properties: the shared h() serializes attributes.
function ticketButton(label, cls, click, attrs = {}) {
  const node = h('button', {type:'button', className:'btn ' + cls, 'data-key':'ticket-button-' + label, ...attrs}, label);
  node.onclick = click;
  return node;
}
// "Changes to add": a dialog shows exactly what the click approves (the tip, the count, the first
// control paths; all made plain on the server) and sends back that same tip, count and path hash.
function ticketBringBackDialog(t) {
  const b = t.bring_back || {}, paths = array(b.paths).map(p => clean(p)), count = Number(b.control_paths) || 0;
  const {d, actions} = dialog('Apply these changes?');
  const more = Math.max(0, count - paths.length);
  const body = [
    h('p', {}, 'Tip ', h('code', {}, clean(String(b.tip || '').slice(0, 12)))),
    Number.isInteger(b.commits) && Number.isInteger(b.files)
      ? h('p', {'data-key':'bring-back-size'}, b.commits + (b.commits === 1 ? ' commit, ' : ' commits, ') + b.files + (b.files === 1 ? ' file changes.' : ' files change.'))
      : null,
    h('p', {'data-key':'bring-back-count'}, count === 1 ? 'It changes 1 file that controls orch or git:' : count ? 'It changes ' + count + ' files that control orch or git:' : 'It changes no files that control orch or git.'),
    paths.length ? h('ul', {className:'bring-back-paths', 'data-key':'bring-back-paths'}, paths.map(p => h('li', {}, h('code', {}, p)))) : null,
    more ? h('p', {className:'meta'}, 'and ' + more + ' more') : null,
  ].filter(Boolean);
  const go = ticketButton('Apply changes', 'primary', async () => {
    if (go.disabled) return;
    go.disabled = true;
    const r = await act('copies.approve', {ticket:t.id, tip:b.tip, control_paths:b.control_paths, paths_hash:b.paths_hash});
    window.orch.close(d);
    window.orch.toast(r.ok ? 'Review submitted' : r.text || 'That did not work. Try again.', r.ok ? 'success' : 'error');
  });
  actions.append(go); d.append(...body, actions); window.orch.open(d);
  return d;
}
// "Review changes": a read-only list of what the copy changed (files with + and - counts) and one file's diff.
const keptCopies = new Set();
function keptKey(t) { return 'orch.keptcopy.' + t.id + '.' + String(t.bring_back?.tip || ''); }
function isKept(t) {
  if (keptCopies.has(keptKey(t))) return true;
  try { return sessionStorage.getItem(keptKey(t)) === '1'; } catch (_) { return false; }
}
function ticketChangesDialog(t) {
  const {d, actions} = dialog('What the copy changed');
  const body = el('div', 'stack'), diffBox = el('pre', 'preserve-lines copy-diff');
  diffBox.hidden = true; diffBox.tabIndex = 0;
  const showDiff = async file => {
    diffBox.hidden = false; diffBox.textContent = 'Loading…';
    try {
      const r = await fetch('/api/copy-changes?t=' + encodeURIComponent(t.id) + '&path=' + encodeURIComponent(file.path), {cache:'no-store'});
      const data = r.ok ? await r.json() : null;
      diffBox.replaceChildren();
      if (!data) { diffBox.textContent = 'This file could not be shown. Choose it again to retry.'; return; }
      String(data.diff).split('\n').forEach(line => {
        const row = el('span', /^\+(?!\+\+)/.test(line) ? 'diff-add' : /^-(?!--)/.test(line) ? 'diff-del' : '', line + '\n');
        diffBox.append(row);
      });
      if (data.cut) diffBox.append(el('span', 'meta', '\n(The rest of this file is not shown.)'));
    } catch (_) { diffBox.textContent = 'This file could not be shown. Choose it again to retry.'; }
  };
  const loadFiles = () => {
  body.replaceChildren(window.UI?.state ? window.UI.state({kind:'loading'}) : el('p', 'meta', 'Reading the copy…'));
  fetch('/api/copy-changes?t=' + encodeURIComponent(t.id), {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(data => {
    body.replaceChildren();
    if (!data) { body.append(stateNote('The changes did not load', 'The dashboard could not read them just now.', 'error', {label:'Try again', onClick:loadFiles})); return; }
    const files = array(data.files);
    if (!files.length) { body.append(stateNote('Nothing changed in the copy', 'When your helper changes a file in the copy, it is listed here.')); return; }
    const list = el('ul', 'copy-files');
    files.forEach(f => {
      const li = el('li'), b = button('', 'ghost sm copy-file', () => showDiff(f));
      b.append(el('span', 'grow', clean(f.path)), el('span', 'meta', f.added == null ? 'binary' : '+' + f.added + ' −' + f.removed));
      li.append(b); list.append(li);
    });
    body.append(list);
    if (data.more) body.append(el('p', 'meta', 'and ' + data.more + ' more files'));
  });
  };
  loadFiles();
  d.append(body, diffBox, actions);
  actions.firstChild.textContent = 'Close';
  window.orch.open(d);
  return d;
}
function ticketBringBackRow(t) {
  const b = t.bring_back;
  if (b?.state !== 'waiting') return null;
  if (b.empty) return h('p', {className:'meta', 'data-key':'bring-back'}, clean(b.reason));
  const ask = !snapshot && b.reason_code === 'update' ? ticketButton('Ask your helper to update', 'ghost sm', async () => {
    const r = await act('copies.ask-update', {ticket:t.id});
    window.orch.toast(r.ok ? 'Asked the helper to update its copy' : r.text || 'That did not work. Try again.', r.ok ? 'success' : 'error');
  }) : null;
  const add = !snapshot && b.tip ? ticketButton('Apply changes', 'primary sm', () => ticketBringBackDialog(t)) : null;
  // "Keep as is" is only this page's choice: nothing is changed or signed; the copy stays where it is.
  if (!snapshot && b.tip && isKept(t)) return h('p', {className:'meta kept-line', 'data-key':'bring-back'}, 'Changes kept in a copy · ', ticketButton('Apply changes', 'ghost sm', () => ticketBringBackDialog(t)));
  const review = !snapshot && b.tip ? ticketButton('Review changes', 'outline sm', () => ticketChangesDialog(t)) : null;
  const keep = !snapshot && b.tip ? ticketButton('Keep as is', 'ghost sm', () => {
    keptCopies.add(keptKey(t)); try { sessionStorage.setItem(keptKey(t), '1'); } catch (_) { /* optional */ }
    render();
  }) : null;
  return h('section', {className:'card attention decision bring-back-card', 'data-key':'bring-back'},
    h('p', {className:'meta'}, 'Needs you'), h('h2', {}, 'Changes to add'), h('p', {className:'muted'}, clean(b.reason)),
    h('div', {className:'actions'}, add, review, keep, ask));
}
const ticketHistoryTechnical = false;
let ticketHistoryActor = 'All';
function ticketHistoryWho(entry) {
  const by = String(entry.by || entry.actor || '');
  return /^human:/.test(by) ? 'People' : /^agent:/.test(by) ? 'Helper' : 'System';
}
function ticketHistoryIsTechnical(entry) {
  const kind = String(entry.kind || entry.type || '').toLowerCase(), text = String(entry.text || '');
  if (/answer|verdict|review|created|done/.test(kind) || /^(Marked c\d+ as won't do|Marked as won't do|Created|Answered|Done|Check c\d+ done|Finished a task)|(?:->|to) done\b/i.test(text)) return false;
  if (ticketHistoryWho(entry) === 'People' && (/edit|status/.test(kind) || /^(Edited|Status|Patched status)/i.test(text))) return false;
  return /claim|release|run|session|evidence/.test(kind) || /^(Claimed|Released|Run\b|Session\b|Added evidence|Evidence added|The (?:agent|helper) is up|Waiting: the (?:agent|helper) is not up)|^\S+ started$/i.test(text) ||
    (ticketHistoryWho(entry) === 'System' && (/status/.test(kind) || /^(Status|Patched status)/i.test(text)));
}
function ticketHistoryEntries(t, actor = ticketHistoryActor, technical = ticketHistoryTechnical) {
  return window.DashHelpers.dedupeHistory(array(t.history), t.checklist)
    .filter(e => (technical || !ticketHistoryIsTechnical(e)) && (actor === 'All' || ticketHistoryWho(e) === actor))
    .sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
}
function ticketHistoryDay(at, now = new Date()) {
  const d = new Date(at), yesterday = new Date(now); yesterday.setDate(now.getDate() - 1);
  if (!Number.isFinite(d.getTime())) return 'Earlier';
  return d.toDateString() === now.toDateString() ? 'Today' : d.toDateString() === yesterday.toDateString() ? 'Yesterday' : localStamp(at, false);
}
// #1781: the helper's runs on this ticket (history.md 'Runs'), one line each, at its end (a run still going or one
// that stopped without an end: at its start). Shown with the helper's lines; never under People.
const ticketRuns = (t, actor = 'All') => actor === 'People' ? [] : array(t.runs).filter(r => r && r.id && timeOf(r.started) != null);
const runAt = r => timeOf(r.ended) ?? timeOf(r.started);
function runLine(r) {
  if (!r.ended) return 'Helper started working';
  const n = array(r.tasks).length, m = Number.isInteger(r.minutes) ? r.minutes : null;
  return ['Helper worked' + (m == null ? '' : m < 1 ? ' for less than a minute' : ' for ' + m + (m === 1 ? ' minute' : ' minutes')),
    n ? 'finished ' + n + (n === 1 ? ' task' : ' tasks') : null].filter(Boolean).join(' · ');
}
// #1783: the add-on whose command wrote a line, as a small tag like Phone (the dashboard's own lines carry none)
const addonTag = e => {
  const id = typeof e?.addon === 'string' ? e.addon : '';
  if (!id || id === 'dashboard') return null;
  return h('span', {className:'tag'}, typeof addonName === 'function' ? addonName(id) : id.replace(/-/g, ' ').replace(/^./, c => c.toUpperCase()));
};
// Every line the Activity tab shows for a choice of All / People / Helper, newest first: the history lines the kit
// has words for and the helper's runs. The tab's count, the Overview's last three and "Show all N" read this one list.
function activityRows(t, actor = ticketHistoryActor) {
  const views = new Map(window.DashHelpers.historyView(array(t.history), t.checklist, state?.me, state, t).map(v => [v.entry, v]));
  const rows = ticketHistoryEntries(t, actor).filter(e => views.has(e)).map(e => ({at:Date.parse(e.at) || 0, iso:e.at, entry:e, view:views.get(e)}));
  for (const r of ticketRuns(t, actor)) rows.push({at:runAt(r), iso:new Date(runAt(r)).toISOString(), run:r});
  return rows.sort((a, b) => b.at - a.at);  // stable: the same time keeps the history's order
}
function ticketHistoryPanel(t) {
  const groups = new Map();
  for (const row of activityRows(t)) {
    const entry = row.entry, view = row.view;
    const node = row.run ? h('div', {className:'ticket-event', 'data-key':'run-' + row.run.id}, h('p', {}, runLine(row.run)), h('time', {className:'meta', datetime:row.iso}, time(row.iso)))
      : h('div', {className:'ticket-event'}, entry.via === 'phone' ? phoneEntry(t.id, entry) : null,
        h('p', {}, view.sentence ? clean(view.sentence) : [ticketActor(entry.by, entry.person, t), clean(view.line)].filter(Boolean).join(' · '), entry.via === 'phone' ? [' ', h('span', {className:'tag'}, 'Phone')] : null, (tag => tag ? [' ', tag] : null)(addonTag(entry))),
        (change => change ? h('p', {className:'meta ticket-change'}, 'Was: ' + clean(change.was) + '  →  Now: ' + clean(change.now)) : null)(window.DashHelpers.historyChange(entry)), h('time', {className:'meta', datetime:entry.at}, time(entry.at)));
    const day = ticketHistoryDay(row.iso);
    if (!groups.has(day)) groups.set(day, []);
    groups.get(day).push(node);
  }
  // Draft E (ORCH-778): the master segmented control, each choice with its count (the entries it would show).
  const controls = snapshot ? null : h('div', {className:'tab-head ticket-history-filters', 'data-key':'history-head'}, h('div', {className:'segmented', role:'group', 'aria-label':'Show'},
    ['All', 'People', 'Helper'].map(label => ticketButton([label, ' ', h('span', {className:'seg-count'}, String(activityRows(t, label).length))], '', () => { ticketHistoryActor = label; render(); }, {'aria-pressed':String(ticketHistoryActor === label), 'data-key':'history-show-' + label}))));
  return h('section', {className:'stack ticket-history', 'data-key':'history'}, controls, groups.size ? [...groups].map(([day, rows]) => h('section', {className:'ticket-history-day'}, h('h3', {}, day), rows)) : emptyRow(ticketHistoryActor === 'All' ? 'No history yet.' : 'Nothing here yet. Choose All.'));
}
// The answers given through the Review stack ("What applies now"): on the Activity tab, above the history (O-07).
function ticketDecided(t) {
  const answers = ticketReviewAnswers(t);
  return window.UI?.appliesNow && answers.length ? window.UI.appliesNow(answers, {fileUrl:(typeof reviewApi === 'function' ? reviewApi() : null)?.fileUrl || (() => ''), now:new Date(), showTicket:false}) : null;
}
// O-07 (owner, 28 Nov): the Overview shows the last three things that happened, one line each. Improved 28 Nov: they
// are the conversation's last three, newest at the bottom as there, and one clear button opens
// the whole conversation on its own tab beside Overview.
const OVERVIEW_EVENTS = 3;
// one line of at most `max` characters; a longer one ends with … (never cut silently mid-word)
const cutLine = (text, max) => { const all = oneLine(text, max + 1); return all.length > max ? all.slice(0, max).trimEnd() + '…' : all; };
function convLine(t, x) {
  if (x.kind === 'asked') return !oneLine(x.text, 1) ? 'Files came with the request' : (x.by && !isPerson({by:x.by}) ? 'Helper wrote what to do: ' : (ticketActor(x.by) || 'You') + ' asked: ') + cutLine(x.text, 140);
  if (x.kind === 'answer') return 'Helper asked: ' + cutLine(x.q.text, 80) + ' · ' + (x.q.taken_back ? 'taken back' : 'answer: ' + cutLine(x.q.answer ?? '', 60));
  if (x.kind === 'attached') return (ticketActor(x.by) || 'Someone') + ' added ' + (x.files.length === 1 ? shortName(x.files[0]) : x.files.length + ' files');
  if (x.kind === 'files') return 'Helper added ' + (x.files.length === 1 ? shortName(x.files[0].file) : x.files.length + ' files') + (x.label ? ' · ' + x.label : '');
  if (x.kind === 'run') return runLine(x.run);
  if (x.kind === 'peer') return clean(x.peer.who) + (x.peer.name ? ' sent ' + (x.peer.file ? shortName(x.peer.file) : clean(x.peer.name)) + (x.peer.words ? ': ' : '') : ': ') + cutLine(x.peer.words, 140);
  const e = x.entry;
  return e.chat_message === true ? (isPerson(e) ? (ticketActor(e.by, e.person) || 'Someone') : 'Helper') + ': ' + cutLine(e.text, 140) : overviewSentence(e, x.view, t);
}
function overviewLatest(t) {
  const list = conversationList(t).filter(x => x.kind !== 'asked');  // what was asked has its own block on the Overview
  if (!list.length) return null;
  const last = list.slice(-OVERVIEW_EVENTS);
  return h('section', {className:'history-list', 'aria-label':'Latest', 'data-key':'overview-latest-' + t.id},
    h('div', {className:'section-head'}, h('h2', {}, 'Latest'),
      snapshot ? null : ticketButton([iconEl('chat'), 'Open the conversation'], 'outline sm', null, {'data-action':'ticket-tab', 'data-ticket':t.id, 'data-tab':'conversation', 'data-key':'overview-open-conversation'})),
    last.map((x, i) => h('div', {className:'history-event', 'data-key':'overview-event-' + i},
      h('div', {className:'history-event-line'}, h('span', {className:'history-dot', 'aria-hidden':'true'}),
        h('p', {className:'grow'}, convLine(t, x)), x.entry ? overviewPhone(x.entry.via) : null, x.entry ? addonTag(x.entry) : null, convTime(x)))),
    snapshot && list.length > OVERVIEW_EVENTS ? h('p', {className:'meta'}, (list.length - OVERVIEW_EVENTS) + ' more in the Conversation.') : null);
}
// ---- Conversation (O-07 improved; owner, 28 Nov after the preview: "the ticket history like a chat is not there
// anymore, why"). The first build of O-07 took ORCH-777's chat-like history off the Overview and kept only the plain
// list on Activity, so it was gone. It is back as the ticket's conversation: what was asked, the helper's questions with
// their answers, what a person or the helper said, the files they added, the tasks finished, oldest at the top and
// newest at the bottom, in its own area that scrolls (the page does not grow) and opens at the newest line. It is its
// own tab "Conversation" right beside Overview (owner picked this, 28 Nov); the Overview stays compact and ends with the
// last three events and "Open the conversation".
const QUESTION_LINE = /^(?:Asked|Answered) (q\d+)\b/, RESULT_LINE = /^Added file (.+)$/, TASK_DONE_LINE = /^Check (c\d+) done\b/, FILE_GROUP_MS = 10 * 60000;
// ORCH-5126: what another workspace sent to this ticket is part of its conversation: their words as their message,
// their file as a file to open. Before, only Activity had it, in the log's words. The line is core's
// ("Message|File from <name>: ..."); what it says about where it landed is for Activity, not for a person reading along.
const PEER_LINE = /^(Message|File) from ([^:]{1,100}): ([\s\S]*)$/, PEER_LANDED = /\s*\(landed (?:here|in Chat): [^()]*\)$/;
const PEER_KEPT = /\s*\(on this ticket as (.+?)\)$/, PEER_OFF = /\s*\(the file is not on this ticket: [^()]*\)$/;
// a task handed to another workspace: core's line for it, written by the sending side itself (never a helper's own note)
const HANDED_LINE = /^Handed to (.+)$/, HANDED_VIA = /^relay$/, handedLine = e => HANDED_VIA.test(String(e?.via || '')) && HANDED_LINE.exec(String(e.text || '').trim());
function convPeer(e, present) {
  const m = /^agent:relay from ws_/.test(String(e?.by || '')) && PEER_LINE.exec(String(e.text || '').trim());
  if (!m) return null;
  let words = m[3].replace(PEER_LANDED, '');
  if (m[1] === 'Message') return {who:m[2], words, name:'', file:null};
  const kept = PEER_KEPT.exec(words), off = PEER_OFF.test(words);
  words = words.replace(PEER_KEPT, '').replace(PEER_OFF, '');
  // "<name>" or "<name> - <their words>" (core keeps " - " out of the name). Which file of this ticket it is comes
  // from core's own ending alone: the name they sent never picks one.
  const sent = words.split(' - ')[0];
  return {who:m[2], words:words.slice(sent.length).replace(/^ - /, ''), name:kept ? kept[1] : sent, file:kept ? present.get(kept[1]) || null : null};
}
function convStoryLine(e) {
  const text = String(e?.text || '').trim();
  if (handedLine(e)) return true;  // ORCH-5126: a task handed to another workspace
  if (e?.chat_message === true && text) return true;  // #1782: what the helper (or a person) said on the ticket
  if (/^(Created\b|Check c\d+ done\b|Marked c\d+ as won't do|Reopened c\d+|Sent back\b|Summary\b)/.test(text)) return true;
  const status = /^(?:Patched status \(status|Status) \w+ -> (\w+)/.exec(text);
  if (status) return isPerson(e) || ['review', 'done'].includes(status[1]);
  return isPerson(e);
}
function conversationEntries(t, files = []) {
  const history = array(t.history), checklist = array(t.checklist), owned = new Set(), out = [], request = [];
  const present = new Map(array(files).filter(f => f && f.name).map(f => [f.name, f])), created = overviewCreated(t);
  const drop = new Set(), asked = Array.isArray(t.request?.files) ? new Set(t.request.files) : null, added = new Map();
  history.forEach(e => {  // a result file's "Added file" line is that file's message (5.), never a line of its own
    const m = RESULT_LINE.exec(String(e?.text || '').trim());
    if (!m) return;
    drop.add(e);
    if (!added.has(m[1])) added.set(m[1], timeOf(e.at));
  });
  // 1. files a person attached: the request's own, or a message of their own later on
  history.forEach((e, idx) => {
    const m = isPerson(e) && ATTACHED_LINE.exec(String(e.text || '').trim());
    if (!m || !present.has(m[1])) return;  // a deleted file keeps its row "Attached <name>"
    drop.add(e);
    const key = 'artifacts/' + m[1];
    if (owned.has(key)) return;
    owned.add(key);
    const at = timeOf(e.at), file = present.get(m[1]);
    if (asked ? asked.has(m[1]) : created == null || at == null || at <= created + REQUEST_MS) request.push(file);
    else out.push({kind:'attached', at, rank:1, idx, by:e.by, via:e.via, files:[file]});
  });
  // 2. answered (or taken back) questions own their Asked/Answered lines; an open question is on top already
  const shownQ = new Set(), openQ = new Set();
  array(t.questions).forEach((q, idx) => {
    if (!q || !q.id) return;
    if (q.answer == null && !q.taken_back) { if (t.status !== 'done') openQ.add(q.id); return; }  // a Done ticket shows no open question on top
    shownQ.add(q.id);
    out.push({kind:'answer', at:timeOf(q.answered_at) ?? timeOf(q.at) ?? timeOf(q.asked_at), rank:0, idx, q});
  });
  history.forEach(e => { const m = QUESTION_LINE.exec(String(e?.text || '').trim()); if (m && (shownQ.has(m[1]) || openQ.has(m[1]))) drop.add(e); });
  // 3. the other story lines, as the kit words them (same dedupe as Activity)
  const views = window.DashHelpers.historyView(history, checklist, state?.me, state, t);
  const events = [];
  for (const view of views) {
    const e = view.entry;
    if (!e || drop.has(e)) continue;
    const peer = convPeer(e, present);
    if (peer) {  // their file belongs to their message: it is not also a file "the helper added" (5.)
      if (peer.file) { if (owned.has('artifacts/' + peer.file.name)) peer.file = null; else owned.add('artifacts/' + peer.file.name); }
      events.push({kind:'peer', at:timeOf(e.at), rank:2, idx:history.indexOf(e), entry:e, view, peer, files:[]});
      continue;
    }
    if (!convStoryLine(e)) continue;
    const task = TASK_DONE_LINE.exec(String(e.text || '').trim())?.[1] || null;
    events.push({kind:'event', at:timeOf(e.at), rank:2, idx:history.indexOf(e), entry:e, view, task, files:[]});
  }
  // 4. evidence files: inside their task's newest "Finished a task" line, else a message of their own
  for (const task of checklist) {
    const found = [];
    array(task?.evidence).forEach(ev => {
      const file = evidenceFile(t, ev), key = file && 'evidence/' + file.name;
      if (!file || owned.has(key) || owned.has('artifacts/' + file.name)) return;  // a file a person attached, used as evidence
      owned.add(key); found.push({file, at:timeOf(ev.at)});
    });
    if (!found.length) continue;
    const line = events.filter(x => x.task === task.id).sort((a, b) => (b.at ?? -1) - (a.at ?? -1) || b.idx - a.idx)[0];
    if (line) { line.files.push(...found.map(x => ({kind:'evidence', file:x.file}))); continue; }
    const at = found.map(x => x.at).filter(v => v != null).sort((a, b) => b - a)[0] ?? null;
    out.push({kind:'files', at, rank:1, idx:checklist.indexOf(task), label:clean(changeTask(task.text, task.origin)?.title || task.text), files:found.map(x => ({kind:'evidence', file:x.file}))});
  }
  out.push(...events);
  // 4b. the helper's runs (#1781), one line each
  ticketRuns(t).forEach((r, idx) => out.push({kind:'run', at:runAt(r), rank:2, idx, run:r}));
  // 5. result files (not attached by a person): one message per 10 minutes, counted from the newest file of the group
  // the Files tab's rule: a result file that is also a task's evidence (same name) is that evidence
  // the time is the file's "Added file" line (#1812), so a rewrite never moves it; an older ticket: the file's time
  const results = array(files).filter(f => f && f.name && !owned.has('artifacts/' + f.name) && !owned.has('evidence/' + f.name) && !attachedNames(t).has(f.name))
    .map((file, idx) => ({file, at:added.get(file.name) ?? timeOf(file.mtime), idx})).sort((a, b) => (b.at ?? -Infinity) - (a.at ?? -Infinity) || a.idx - b.idx);
  let group = null;
  for (const r of results) {
    owned.add('artifacts/' + r.file.name);
    const fits = group && (r.at == null ? group.at == null : group.at != null && group.at - r.at <= FILE_GROUP_MS);
    if (!fits) { group = {kind:'files', at:r.at, rank:1, idx:r.idx, files:[]}; out.push(group); }
    group.files.push({kind:'artifacts', file:r.file});
  }
  // newest first; undated entries last in the order they were written; same time: answer, file, line, later first
  out.sort((a, b) => a.at == null || b.at == null ? (a.at == null) - (b.at == null) || a.rank - b.rank || a.idx - b.idx
    : b.at - a.at || a.rank - b.rank || b.idx - a.idx);
  return {entries:out, request};
}
const attachedNames = t => new Set(array(t.history).filter(e => isPerson(e) && ATTACHED_LINE.test(String(e.text || '').trim())).map(e => ATTACHED_LINE.exec(String(e.text).trim())[1]));
function convDay(entry) { return entry.at == null ? 'Earlier' : ticketHistoryDay(new Date(entry.at).toISOString()); }
const convTime = entry => entry.at == null ? null : h('time', {className:'meta', datetime:new Date(entry.at).toISOString()},
  (iso => entry.at > Date.now() + 86400000 || !window.UI?.clock ? time(iso) : window.UI.clock(iso))(new Date(entry.at).toISOString()));
// "lume · <tool> started" reads as a sentence: "lume started the helper (<tool>)"
// Same rule as ticketFileEntries: a folder with a web page in it is ONE site, so chat and Files tab count alike.
function foldSiteFiles(files) {
  const dirs = new Set(files.filter(f => f.file.name.includes('/') && viewerKind(f.file.name) === 'page').map(f => f.file.name.slice(0, f.file.name.lastIndexOf('/') + 1)));
  return files.filter(f => viewerKind(f.file.name) === 'page' || ![...dirs].some(d => f.file.name.startsWith(d)));
}
function convFiles(t, files, max = 3) {
  return [files.slice(0, max).map(f => ticketFileRow(t, f.kind, f.file)),
    files.length > max ? h('p', {className:'meta'}, '+ ' + (files.length - max) + ' more on the Files tab') : null];
}
function convEntry(t, x) {
  if (x.kind === 'answer') {
    const q = x.q, api = typeof reviewApi === 'function' ? reviewApi() : null;
    if (q.decision && typeof q.decision === 'object' && window.UI?.answerRecord) {
      const record = ticketReviewAnswers(t).find(r => r.key === q.id);
      if (record) return h('div', {className:'history-msg', 'data-key':'history-answer-' + q.id}, window.UI.answerRecord(record, {fileUrl:api ? api.fileUrl : () => '', now:new Date(), showTicket:false}));
    }
    const who = (window.DashHelpers.listedName && window.DashHelpers.listedName(q.answered_by))  // a person of the list (ORCH-1164)
      || (typeof chatDmName === 'function' && chatDmName(q.answered_by)) || name(q.answered_by);
    return h('article', {className:'history-msg history-answer', 'data-key':'history-answer-' + q.id},
      h('div', {className:'history-msg-h'}, h('b', {}, 'Helper asked'), overviewPhone(q.via), h('span', {className:'grow'}), convTime(x)),
      h('p', {}, clean(q.text)),
      h('blockquote', {className:'history-reply' + (q.taken_back ? ' muted' : '')}, h('b', {className:'preserve-lines'}, clean(q.answer ?? '')),
        h('span', {className:'meta'}, ' · ' + [q.taken_back ? 'Taken back' : 'Answered', who, q.via === 'phone' ? (q.device ? 'on ' + clean(q.device) : 'on the phone') : surface(q.via)].filter(Boolean).join(' · '))));
  }
  if (x.kind === 'attached') {
    return h('article', {className:'history-msg mine', 'data-key':'history-attached-' + x.files[0].name},
      h('div', {className:'history-msg-h'}, h('b', {}, ticketActor(x.by) || 'Someone'), overviewPhone(x.via), h('span', {className:'grow'}), convTime(x)),
      h('p', {}, 'Added a file'), convFiles(t, x.files.map(file => ({kind:'artifacts', file}))));
  }
  if (x.kind === 'files') {
    const shown = foldSiteFiles(x.files), n = shown.length;  // the Files tab's count: a web page's folder is one site
    return h('article', {className:'history-msg', 'data-key':'history-files-' + x.files[0].file.name},
      h('div', {className:'history-msg-h'}, h('b', {}, 'Helper'), h('span', {className:'grow'}), convTime(x)),
      h('p', {}, x.label ? 'Added ' + (n === 1 ? 'a file' : n + ' files') + ' · ' + x.label : 'Added ' + (n === 1 ? 'a file' : n + ' files')), convFiles(t, shown));
  }
  if (x.kind === 'run') {
    return h('div', {className:'history-event', 'data-key':'history-run-' + x.run.id},
      h('div', {className:'history-event-line'}, h('span', {className:'history-dot', 'aria-hidden':'true'}), h('p', {className:'grow'}, runLine(x.run)), convTime(x)));
  }
  if (x.kind === 'peer') {
    const p = x.peer;
    return h('article', {className:'history-msg', 'data-key':'history-peer-' + x.idx},
      h('div', {className:'history-msg-h'}, h('b', {}, clean(p.who)), h('span', {className:'tag'}, 'Workspace'), h('span', {className:'grow'}), convTime(x)),
      p.name && !p.file ? h('p', {}, 'Sent a file: ' + clean(p.name)) : null,
      p.words ? h('p', {className:'preserve-lines'}, clean(p.words)) : null,
      p.file ? convFiles(t, [{kind:'artifacts', file:p.file}]) : null);
  }
  const e = x.entry, change = window.DashHelpers.historyChange(e);
  if (e.chat_message === true) {
    return h('article', {className:'history-msg' + (isPerson(e) ? ' mine' : ''), 'data-key':'history-said-' + x.idx},
      h('div', {className:'history-msg-h'}, h('b', {}, isPerson(e) ? (ticketActor(e.by, e.person) || 'Someone') : 'Helper'), overviewPhone(e.via), addonTag(e), h('span', {className:'grow'}), convTime(x)),
      h('p', {className:'preserve-lines'}, clean(e.text)));
  }
  return h('div', {className:'history-event' + (x.files.length ? ' with-files' : ''), 'data-key':'history-event-' + x.idx},
    h('div', {className:'history-event-line'}, h('span', {className:'history-dot', 'aria-hidden':'true'}),
      h('p', {className:'grow'}, overviewSentence(e, x.view, t)), overviewPhone(e.via), addonTag(e), convTime(x)),
    e.via === 'phone' ? phoneEntry(t.id, e) : null,
    change ? h('p', {className:'meta ticket-change'}, 'Was: ' + clean(change.was) + '  →  Now: ' + clean(change.now)) : null,
    x.files.length ? convFiles(t, x.files) : null);
}
// Worked out on the click itself: the page keeps a button with the same key across renders, and with it the handler
// of its first render, so the handler must not carry counts from the render that made it.
// What was asked opens the conversation: the person's note (or the description a helper wrote) and the files that came
// with it, as the first message. It stands for the "Created" line, which then does not show as well.
function conversationAsked(t, request) {
  const text = hasValue(t, 'note') ? String(t.note) : t.description ? String(t.description) : '';
  if (!text.trim() && !request.length) return null;
  const made = array(t.history).find(e => /^Created\b/.test(String(e?.text || '').trim()));
  return {kind:'asked', at:overviewCreated(t), rank:3, idx:-1, by:made?.by || t.description_by || '', text, files:request};
}
// Oldest first (newest at the bottom, as a chat reads); undated entries first, in the order they were written.
function conversationList(t) {
  const files = allArtifactFiles(t), r = conversationEntries(t, files), asked = conversationAsked(t, r.request);
  const list = asked ? r.entries.filter(x => !(x.kind === 'event' && /^Created\b/.test(String(x.entry?.text || '').trim()))) : r.entries.slice();
  if (asked) list.push(asked);
  return list.reverse();
}
const conversationCount = t => conversationList(t).length;
function convAskedEntry(t, x) {
  const mine = !x.by || isPerson({by:x.by});
  return h('article', {className:'history-msg' + (mine ? ' mine' : ''), 'data-key':'history-asked'},
    h('div', {className:'history-msg-h'}, h('b', {}, mine ? (ticketActor(x.by) || 'You') + ' asked' : 'Helper wrote what to do'), h('span', {className:'grow'}), convTime(x)),
    x.text.trim() ? h('p', {className:'preserve-lines'}, linkRefs(t, String(x.text).slice(0, 4000))) : null,
    x.files.length ? convFiles(t, x.files.map(file => ({kind:'artifacts', file}))) : null);
}
function conversationDays(t, list) {
  const days = [];
  for (const x of list) {
    const day = convDay(x);
    if (!days.length || days[days.length - 1].day !== day) days.push({day, rows:[]});
    days[days.length - 1].rows.push(x.kind === 'asked' ? convAskedEntry(t, x) : convEntry(t, x));
  }
  return days.map(d => h('section', {className:'history-day'}, h('h3', {className:'history-day-h'}, d.day), d.rows));
}
// The conversation in its own scrolling area, as tall as the room left under it in the window, above the Live bar: the
// page ends at the window's foot. It has no heading of its own (the tab names it). Under it one way to write: the
// ticket's chat.
function conversationPane(t) {
  const list = conversationList(t);
  const chat = !snapshot && typeof ticketChatButton === 'function' && ticketChatButton(t) && typeof tcHash === 'function'
    ? h('a', {className:'btn ghost sm', href:tcHash(t.id), 'data-key':'conversation-chat'}, iconEl('chat'), 'Write in Ticket chat') : null;
  const body = list.length ? conversationDays(t, list) : [emptyRow('Nothing said or done on this ticket yet.')];
  if (snapshot) return h('section', {className:'history-list', 'aria-label':'Conversation', 'data-key':'conversation-' + t.id}, body);
  if (list.length && typeof setTimeout === 'function') setTimeout(() => conversationStick(t.id), 0);
  return h('section', {className:'stack conversation', 'data-key':'conversation-wrap-' + t.id},
    h('div', {className:'history-list history-scroll fill', role:'log', tabindex:'0', 'aria-label':'Conversation, newest at the bottom', 'data-key':'conversation-' + t.id}, body),
    chat ? h('div', {className:'history-foot', 'data-key':'conversation-foot'}, h('span', {className:'meta'}, 'Newest at the bottom.'), chat) : null);
}
// Where the area starts in the page (with the page scrolled to the top) and the line under it: the master's
// .history-scroll.fill takes the rest of the window (--conv-top on the body, which no redraw replaces; the Live bar's
// room is --live-pad). Measured again when the window changes size.
function conversationFit(box) {
  const top = box.getBoundingClientRect().top + (window.scrollY || 0), foot = box.parentNode?.querySelector('.history-foot')?.offsetHeight || 0;
  // a phone has the tab bar under the Live bar (--live-pad is the Live bar alone): its height is left free too
  const tabs = document.querySelector('.tabbar'), under = tabs && tabs.getClientRects().length ? tabs.offsetHeight : 0;
  document.body.style.setProperty('--conv-top', Math.round(top + foot + 40 + under) + 'px');
  if (!conversationFit.bound) {
    conversationFit.bound = true;
    window.addEventListener('resize', () => { const b = document.querySelector('.history-scroll.fill'); if (b && b.getClientRects().length) conversationFit(b); }, {passive:true});
  }
}
// It opens at the newest line and stays there (the kit's UI.stayAtEnd, ORCH-6874), unless the person scrolled up to read.
function conversationStick(tid) {
  const box = typeof document === 'object' && document.querySelector('[data-key="conversation-' + CSS.escape(tid) + '"].history-scroll');
  if (!box || !box.getClientRects().length) return;
  conversationFit(box);
  window.UI?.stayAtEnd?.(box);
}
// ORCH-777's Overview history moved to the Conversation (above); what stays here is the rule for the files that came
// with the request.
const REQUEST_MS = 2 * 60000;
const timeOf = v => { const n = typeof v === 'number' ? v : typeof v === 'string' ? Date.parse(v) : NaN; return Number.isFinite(n) ? n : null; };
const ATTACHED_LINE = /^Attached (.+)$/;
const isPerson = e => /^human:/.test(String(e?.by || ''));
// The files that came with the request: the names the ticket kept with it (`request.files`, #1812); an older ticket
// without them: attached by a person up to 2 minutes after the ticket was made (all of them when the ticket has no
// time at all), so nothing the person sent goes missing from "What you asked".
function overviewCreated(t) {
  return timeOf(t.created_at) ?? timeOf(t.created) ?? array(t.history).map(e => timeOf(e?.at)).find(v => v != null) ?? null;
}
function requestFiles(t, files = []) {
  const present = new Map(array(files).filter(f => f && f.name).map(f => [f.name, f])), created = overviewCreated(t);
  const asked = Array.isArray(t.request?.files) ? new Set(t.request.files) : null, seen = new Set(), out = [];
  for (const e of array(t.history)) {
    const m = isPerson(e) && ATTACHED_LINE.exec(String(e.text || '').trim());
    if (!m || !present.has(m[1]) || seen.has(m[1])) continue;
    seen.add(m[1]);
    const at = timeOf(e.at);
    if (asked ? asked.has(m[1]) : created == null || at == null || at <= created + REQUEST_MS) out.push(present.get(m[1]));
  }
  return out;
}
// "lume · <tool> started" reads as a sentence: "lume started the helper (<tool>)"
const overviewSentence = (e, view, t) => view.sentence ? clean(view.sentence)
  : handedLine(e) ? (ticketActor(e.by, e.person, t) || 'Someone') + ' handed a task to ' + clean(handedLine(e)[1])
  : (m => m && isPerson(e) ? (ticketActor(e.by, e.person) || 'Someone') + ' started the helper (' + clean(m[1]) + ')' : null)(/^(\S+) started$/.exec(String(e.text || '').trim()))
  || [ticketActor(e.by, e.person, t), clean(view.line)].filter(Boolean).join(' · ');
const overviewPhone = via => via === 'phone' ? h('span', {className:'tag'}, 'Phone') : null;
// What was asked (one heading for the ask, ORCH-415): the person's note (editable in place), the description a helper wrote, and the files that came with it.
// Always the last block of the Overview, so it never folds away.
function overviewRequest(t, note, files) {
  if (!note && !t.description && !files.length) return null;
  return h('section', {className:'card asked', 'data-key':'brief'},
    h('div', {className:'section-head'}, h('h2', {}, 'What was asked'), overviewCreated(t) != null ? h('span', {className:'meta'}, localStamp(new Date(overviewCreated(t)).toISOString())) : null),
    hasValue(t, 'note') || !t.description ? note : null,  // an empty note under a helper's description is only an empty row (report r-1122-0538)
    t.description ? h('div', {className:'stack reading', 'data-key':'description'}, h('p', {className:'preserve-lines'}, linkRefs(t, t.description)), t.description_by ? h('p', {className:'meta', 'data-key':'description-by'}, (/^agent:/.test(t.description_by) ? 'Described by ' : 'Written by ') + byActor(t.description_by)) : null) : null,
    files.map(f => ticketFileRow(t, 'artifacts', f)));
}
function ticketWarmth(t, run, session) {
  const seconds = [session?.seconds_left, session?.warmth?.seconds_left, run?.claim?.warmth?.seconds_left, t.warmth?.seconds_left].find(v => typeof v === 'number' && Number.isFinite(v));
  if (seconds === undefined) return null;
  const remaining = Math.ceil(Math.max(0, seconds) / 60) + ' min';
  return h('span', {className:'ticket-warmth', title:'Session stays ready for ' + remaining}, ticketGlyph('flame'), remaining);
}
function ticketPhone(q) {
  if (q.sent_to_phone !== true && !q.delivered) return null;
  const title = q.delivered ? 'Delivered to your phone' : 'Also sent to your phone';
  return h('span', {className:'ticket-phone', title, 'aria-label':title}, ticketGlyph('phone'));
}
// ORCH-238 (owner, 17 Nov): what a person adds to a ticket (words, screenshots, files) reaches the helper in one path:
// the files go on the ticket (`ticket.attach`), then the helper is told (`run.send`, and `run.start` when no helper is
// on it; also in Review, ORCH-4701). Ticket chat, Review and the session panes send through it (O-07, 28 Nov:
// the write box left the ticket's Overview).
const TALK_SEND_MAX = 2000;  // run.send's limit (actions.MAX_TEXT)
const TALK_TYPED_MAX = 1500;  // longer words go whole as a file (ORCH-4280, as New ticket's note.md): the message stays short
// orch ticket attach takes any type (ORCH-3941) but one that runs when opened (orch's ATTACH_REFUSED)
const TALK_REFUSED = ['exe', 'msi', 'msix', 'com', 'scr', 'bat', 'cmd', 'dll', 'sys', 'cpl', 'pif', 'vbs', 'vbe',
  'wsf', 'wsh', 'hta', 'lnk', 'jar', 'apk', 'app', 'dmg', 'pkg', 'reg', 'url', 'scf', 'command', 'jse', 'wsc', 'msp',
  'appx', 'appxbundle', 'msixbundle', 'appref-ms', 'chm', 'msc', 'jnlp', 'gadget', 'inf', 'library-ms', 'search-ms',
  'settingcontent-ms', 'desktop', 'diagcab', 'iqy', 'slk', 'ws', 'pyw', 'terminal',
  'workflow', 'scpt', 'ade', 'adp', 'mde', 'accde',
  'doc', 'dot', 'docm', 'dotm', 'xls', 'xlt', 'xlsm', 'xltm', 'xlsb', 'xlam', 'ppt', 'pot', 'pps', 'pptm', 'potm',
  'ppsm', 'ppam', 'xla', 'xlm', 'xlw', 'xll', 'wll', 'ppa', 'sldm',
  'webloc', 'inetloc', 'fileloc', 'website', 'rdp', 'tool', 'application', 'xbap', 'pyz', 'pyzw', 'mst',
  'mobileconfig', 'mdb', 'accdb'];
const TALK_AUDIO = /\.(webm|ogg|m4a|mp3|wav)$/i;
const TALK_FILE_MAX = 25 * 1024 * 1024, TALK_FILES = 10;
// The one feedback box (ORCH-422): words, a pasted screenshot, a dropped or picked file and a voice note, on Send back,
// Add note and Add to this ticket alike. Same limits as every ticket file (orch ticket attach decides).
// longText (ORCH-4280): a paste over TALK_TYPED_MAX is never cut; Send adds it whole as a markdown file and the helper
// is told to read it (ticketTalkText). Every box with files that spreads this box gets it: Ticket chat, Chat, Live.
const FEEDBACK_BOX = {accept:'*', refuse:TALK_REFUSED, maxFiles:TALK_FILES, maxBytes:TALK_FILE_MAX, voice:true, longText:TALK_TYPED_MAX,
  acceptError:'A program or an Office file with macros cannot be added.', attachLabel:'Add file'};
// What the helper is told: the person's words, then one line naming the files (they are on the ticket already).
// where: a session without a ticket is told the folder its files are in instead (ORCH-1755).
function ticketTalkText(typed, names, where = 'this ticket') {
  const said = String(typed || '').trim();
  const count = names.length === 1 ? 'a file' : names.length + ' files';
  // a voice note without its words (the browser could not turn it into text on this computer): say so plainly
  const mute = names.some(n => TALK_AUDIO.test(n)) && !/(^|\n)Voice note: /.test(said) ? ' The voice note came without written words.' : '';
  let files = names.length ? 'I added ' + count + ' to ' + where + ': ' + names.join(', ') + '.' + mute : '';
  if (files && said.length + files.length + 40 > TALK_SEND_MAX) files = 'I added ' + count + ' to ' + where + '.' + mute;
  if (!said) return files + ' Read ' + (names.length === 1 ? 'it' : 'them') + ' and carry on.';
  return files ? said + '\n\n' + files + ' Read ' + (names.length === 1 ? 'it' : 'them') + ' first.' : said;
}
const talkFailed = result => result.status === 0 ? "Can't reach orch. Nothing was sent; try again in a moment." : window.DashHelpers.scrubText(String(result.text || '')).slice(0, 300) || 'That did not work. Try again.';
// The box's files onto the ticket in one ticket.attach call; the names orch kept come back (it may rename "x (2).png").
// feedback: the files of an answer on Review go in the ticket's feedback folder, so the Check card being answered
// does not change under the answer (its own files are the helper's result; ORCH-420 follow-up).
async function ticketAttachFiles(tid, files, feedback = false) {
  const list = array(files);
  if (!list.length) return {ok:true, names:[]};
  const added = await act('ticket.attach', {ticket:tid, files:list.map(f => ({name:f.name, data:String(f.url || '').slice(String(f.url || '').indexOf(',') + 1)})), ...(feedback ? {feedback:true} : {})});
  if (!added.ok) return {ok:false, text:talkFailed(added)};
  if (typeof artifactData !== 'undefined') artifactData.delete(tid);  // the Files tab counts the new files on the next draw
  const saved = array(added.state?.attached?.saved).filter(n => typeof n === 'string');
  const failed = array(added.state?.attached?.failed).filter(n => typeof n === 'string');
  if (failed.length && !saved.length) return {ok:false, text:'These files could not be added: ' + failed.join(', ') + '. Add them again.'};
  return {ok:true, names:saved.length ? saved : list.map(f => f.name)};
}
async function ticketTalkSend(tid, message) {
  const t = ticketOf(tid);
  if (!t) return {ok:false, text:'This ticket is no longer here.'};
  const files = array(message.files);
  const kept = await ticketAttachFiles(tid, files);
  if (!kept.ok) return kept;
  const text = ticketTalkText(message.text, kept.names);
  const partial = r => ({ok:false, dropFiles:files.length > 0, text:(files.length ? 'The files are on the ticket, but the helper was not told: ' : '') + talkFailed(r)});
  // ORCH-4701: also in Review a message is a message. Send back is its own button; the chat never moves the ticket.
  const sent = await act('run.send', {ticket:tid, text});
  if (!sent.ok) return partial(sent);
  const r = sent.state?.send_result;
  const delivered = !!r && Number.isInteger(r.delivered) && r.delivered > 0;
  if (!delivered && !(r && typeof r.id === 'string' && r.id)) return partial({status:200, text:'orch did not confirm that your message was saved.'});
  if (delivered) return {ok:true, said:text, text:'Sent. The helper reads it now.'};
  if (r.state !== 'none') return {ok:true, said:text, text:'Sent. The helper reads it when it finishes what it is doing.'};
  // nothing on the ticket: start a helper, it reads this first. Through the one starter (ORCH-475): Starting… until it
  // runs, one run for a double click. The message is saved already, so the box is free at once and the start runs on
  // (ORCH-3531: the box waited seconds for it); a start that did not go says so.
  ticketStartAfterSend(tid);
  return {ok:true, said:text, text:'Sent. A helper starts and reads it first.'};
}
function ticketStartAfterSend(tid) {
  const starter = window.UI?.startStarter;
  const going = starter ? starter.start(tid, [['run.start', {ticket:tid}]], startSend) : act('run.start', {ticket:tid});
  return Promise.resolve(going).then(r => {
    if (r?.queued) window.orch?.toast?.('The ticket waits in line for a free helper place; the helper reads your message first.', 'info');
    else if (!r?.ok && !r?.again) window.orch?.toast?.('Saved on the ticket. Start the helper to go on.', 'info');
    return r;
  }, () => window.orch?.toast?.('Saved on the ticket. Start the helper to go on.', 'info'));
}
async function ticketSendChanges(t, note) {
  const text = String(note || '').trim();
  if (snapshot || !text) return false;
  // One call: the ticket is Ready and the note is queued as your own input; an agent run starts from it.
  const sent = await act('ticket.changes', {ticket:t.id, text});
  window.orch.toast(sent.ok ? 'Changes sent' : changeError(sent), sent.ok ? 'ok' : 'error');
  return sent.ok;
}
// ORCH-4615: the sub-tickets of a ticket and how many are still open; the closing button says that those stay open, in
// the Review card's words (review._kids_strip).
function ticketKids(t) {
  const kids = window.DashHelpers?.childrenOf && typeof tickets === 'function' ? window.DashHelpers.childrenOf(tickets(), t) : [];
  return {total:kids.length, open:kids.filter(k => !['done', 'dropped'].includes(k.status)).length};
}
// ORCH-7035: a permanent ticket (kept open, or it repeats) is never closed as finished work from its Result
const ticketPermanent = t => t.permanent === true;
function ticketChangesEditor(t, notes) {  // notes: the warnings are handed out there instead (ORCH-4802)
  const key = 'ticket-changes-' + t.id;
  const host = h('div', {'data-key':key});
  // B13g: the tip recorded for this review is shown, and Accept sends that same tip: the core tells when
  // new changes arrived after you looked (the Done still happens; bringing them back then needs your OK).
  const tip = typeof t.review_tip === 'string' && /^[0-9a-f]{40,64}$/.test(t.review_tip) ? t.review_tip : '';
  const closing = t.status !== 'review';  // W-029: Done was chosen by hand on a ticket that is not in Review
  const kids = ticketKids(t);
  const closeWord = kids.open ? 'Close, leave ' + kids.open + ' open' : 'Close it';
  // ORCH-5893: a pull request not merged yet is said here, so the click asks no second time (kids_ok); the button is not the suggested one
  const unmerged = t.unmerged?.count > 0 ? String(t.unmerged.text || '') : '';
  const done = ticketButton(closeWord, (kids.open || unmerged || (!closing && ticketPermanent(t)) ? 'outline' : 'primary') + ' sm', () => { doneAsked.delete(t.id); return moveTicket(t.id, 'done', false, {...(tip ? {review_tip:tip} : {}), ...(kids.open || unmerged ? {kids_ok:true} : {})}); }, {'data-key':'ticket-button-Accept-' + (tip ? tip.slice(0, 20) : 'none') + (kids.open ? '-kids' + kids.open : '') + (unmerged ? '-unmerged' : '')}); // keyed by the tip: a refresh never keeps a handler with a stale one
  // ORCH-250, changed by ORCH-2593: a step still open no longer turns Close it off (only an open question does); the note says what is left.
  const unfinished = array(t.checklist).filter(c => !c.done && !c.wont_do).length;
  // ORCH-548 (owner 18 Nov): an open question stops it too, with the same words as the Review card
  const asks = array(t.questions).filter(q => q && q.answer == null && !q.taken_back).length;
  // W-029: a person who chose Done by hand may finish with tasks open (as Done always did); the line still says so
  if (asks) { done.disabled = true; done.setAttribute('aria-disabled', 'true'); }
  const askNote = asks ? h('span', {className:'meta warn', 'data-key':'ticket-review-open-question'}, '! ' + (asks === 1 ? 'A question on this ticket still waits for your answer. Answer it first, then press Close it.' : asks + ' questions on this ticket still wait for your answer. Answer them first, then press Close it.')) : null;
  const stays = !closing && ticketPermanent(t);  // a person who chose Done by hand may still end it
  if (stays) { done.disabled = true; done.setAttribute('aria-disabled', 'true'); }
  const staysNote = stays ? h('span', {className:'meta', 'data-key':'ticket-review-permanent'}, 'This ticket stays open for good, so it is not closed as finished work. Press Later on Review, or move it back to To do.') : null;
  const unfinishedNote = unfinished ? h('span', {className:'meta warn', 'data-key':'ticket-review-open-steps'}, '! ' + (unfinished === 1 ? '1 step is' : unfinished + ' steps are') + ' not finished.' + (closing ? '' : ' Press Keep working to get ' + (unfinished === 1 ? 'it' : 'them') + ' done.')) : null;
  const kidsNote = kids.open ? h('span', {className:'meta warn', 'data-key':'ticket-review-open-kids'}, '! ' + kids.open + ' of ' + kids.total + (kids.total === 1 ? ' sub-ticket' : ' sub-tickets') + ' still open') : null;
  const pullsNote = unmerged ? h('span', {className:'meta warn', 'data-key':'ticket-review-unmerged'}, '! ' + unmerged[0].toUpperCase() + unmerged.slice(1) + '. Nobody looks after the merge once the ticket is Done.') : null;
  const row = h('div', {className:'row ticket-review-actions'});
  const open_parts = array(t.proof?.uncovered).length;
  const uncovered = open_parts ? h('span', {className:'meta warn', 'data-key':'ticket-review-uncovered'}, '! ' + (open_parts === 1 ? '1 part' : open_parts + ' parts') + ' of “Done when” ' + (open_parts === 1 ? 'has' : 'have') + ' no task') : null;
  const shown = tip ? h('span', {className:'meta', 'data-key':'ticket-review-tip'}, 'Changes up to ', h('code', {}, tip.slice(0, 12))) : null;
  const open = ticketButton('Keep working', (kids.open || stays ? 'primary' : 'outline') + ' sm', () => {
    locks.add(key);
    // The feedback box (ORCH-422): words, a pasted screenshot, a file or a voice note; Ctrl/Cmd+Enter sends.
    const box = h('div', {id:'ticket-changes-box-' + t.id});
    let comp = null, sending = false;
    const close = () => { if (sending) return; comp?.destroy?.(); locks.delete(key); host.replaceChildren(row); open.focus(); };
    const cancel = ticketButton('Cancel', 'ghost sm', close, {'data-key':'ticket-ask-cancel'});
    host.replaceChildren(h('div', {className:'stack-sm'}, h('p', {className:'ticket-ask-label'}, 'What should change?'), box, h('div', {className:'row'}, cancel)));
    if (!window.UI?.composer) return;
    comp = window.UI.composer(box, {...FEEDBACK_BOX, label:'What should change?', placeholder:'Write, paste a picture or record', sendLabel:'Keep working', draftKey:'back:' + t.id,
      interrupt:false, hint:'', emptyError:'Write what should change, or add a file or a voice note.', dropTarget:host, dropLabel:'Drop to keep working with this', sendingText:'Sending…',
      onSend:async message => {
        sending = true;
        try {
          const kept = await ticketAttachFiles(t.id, message.files);
          if (!kept.ok) return kept;
          const ok = await ticketSendChanges(t, ticketTalkText(message.text, kept.names));
          if (ok) { sending = false; close(); render(); return {ok:true, text:''}; }
          return {ok:false, dropFiles:kept.names.length > 0, text:kept.names.length ? 'The files are on the ticket, but it was not sent back. Try again.' : 'It was not sent back. Try again.'};
        } finally { sending = false; }
      }});
    box.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); close(); } });
    comp.field.focus();
  });
  // W-029: not in Review there is nothing to send back; the other way out keeps the ticket where it is
  const stay = closing ? ticketButton('Not yet', (kids.open ? 'primary' : 'outline') + ' sm', () => { doneAsked.delete(t.id); render(); }, {'data-key':'ticket-done-not-yet'}) : null;
  const warnings = [staysNote, kidsNote, pullsNote, unfinishedNote, askNote, uncovered].filter(Boolean);
  if (notes) notes.push(...warnings);
  row.append(...[done, closing ? stay : open, ...(notes ? [] : warnings), shown].filter(Boolean)); host.append(row); return host;
}
// ORCH-3863: the eyeline names the card; a title that is the question itself (or a cut copy of it) is not said twice.
function ticketEyeline(title, words, next) {
  const head = String(title || '').trim(), t0 = head.replace(/[\s….]+$/, '');
  const w = String(words || '').trim(), same = !!t0 && (t0 === w.replace(/[\s….?]+$/, '') || (t0.length >= 20 && w.startsWith(t0)));
  if (same) return next ? 'Next step' : 'Your answer';
  return (next ? 'Next step · ' : '') + (head || 'Your answer');
}
// ORCH-6261: what we asked another workspace on this ticket and the one state each request has there.
function ticketAskedThere(t) {
  const rows = array(t.ext?.relay?.sent_states).filter(x => x && typeof x === 'object' && x.state).slice(-3).reverse();
  return rows.length ? h('section', {className:'card stack', 'data-key':'asked-there'}, rows.map(x => h('div', {className:'row between'},
    h('span', {}, 'Asked ' + clean(x.to) + (x.said ? ': ' + cutLine(x.said, 100) : '')),
    h('span', {className:'badge ' + (x.state === 'Declined' ? 'paused' : /^Working( in |$)/.test(x.state) ? 'working' : x.tone === 'warn' ? 'needs' : 'done')}, clean(x.state))))) : null;
}
const reasonOpen = new Set();  // ticket ids whose "Add a reason" was opened
// The other side of it: a request declined here says what they were told, and takes one line as the reason.
function ticketDeclined(t) {
  const q = array(t.questions).filter(x => requestInfo(x) && /^relay:(request|answer)$/.test(x.kind) && !x.taken_back).at(-1), told = String(q?.answer || '');
  if (told !== 'Decline' && !told.startsWith('Decline:')) return null;
  const who = clean(q.request.who || 'The other workspace'), said = t.ext?.relay?.declined_reason || told.slice(9).trim();
  const field = h('input', {className:'input grow', maxLength:200, 'aria-label':'Reason for ' + who, placeholder:'One line for ' + who, 'data-key':'decline-reason-' + t.id});
  const send = ticketButton('Send', 'outline', async () => {
    const text = field.value.trim();
    if (!text) { field.focus(); return; }
    send.disabled = true;
    const r = await act('request.reason', {ticket:t.id, text});
    send.disabled = false;
    if (r.ok) field.value = '';
    window.orch.toast(r.ok ? 'Reason sent to ' + who : r.text || 'The reason was not sent. Try again.', r.ok ? 'success' : 'error');
  }, {'data-key':'decline-reason-send'});
  field.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); send.click(); } });
  return h('section', {className:'card stack', 'data-key':'request-declined'},
    h('p', {}, h('span', {className:'badge paused'}, 'Declined'), ' ' + who + (t.ext?.relay?.declined_untold ? ' could not be told.' : ' was told “Not taken on”.') + ' No helper works on it.'),
    said ? h('p', {className:'meta'}, 'Reason sent: ' + clean(said))
      : snapshot ? null : reasonOpen.has(t.id) ? h('div', {className:'row', 'data-key':'decline-reason-row'}, field, send)
        : h('div', {className:'row'}, ticketButton('Add a reason', 'ghost sm', () => { reasonOpen.add(t.id); render(); }, {'data-key':'decline-reason-add'})));
}
// ORCH-6262: where the rule for a workspace's requests is: on a ticket the rule started, and after Do it. One quiet line.
function ticketStartRule(t) {
  const r = t.ext?.relay;
  if (!r || snapshot || typeof relayRuleRows !== 'function') return null;
  const row = relayRuleRows().find(w => w.id && w.id === r.from);
  if (!row) return null;
  const line = (...words) => h('p', {className:'meta', 'data-key':'request-rule'}, ...words);
  if (r.started_by_rule === true) return line('Started by itself: requests from ' + row.name + (row.starts ? ' start by themselves here. ' : ' started by themselves then. Now they ask you first. '), relayRuleLink());
  const q = array(t.questions).filter(x => requestInfo(x)?.notes && /^relay:(request|allow)$/.test(x.kind) && !x.taken_back).at(-1);
  if (q?.answer !== 'Do it' || row.starts || ['done', 'dropped'].includes(t.status)) return null;
  return line('Start requests from ' + row.name + ' by themselves? ', relayRuleLink());
}
// Another workspace's whole message, opened in place: plain text as written, no picture is loaded and no link is live.
function requestWhole(q) {
  const whole = /^relay:(request|allow)$/.test(q.kind) && q.request?.first && typeof q.request.whole === 'string' ? q.request.whole : '';
  return whole ? h('details', {className:'disclosure', 'data-key':'request-whole-' + q.id}, h('summary', {}, 'Their whole message'), h('p', {className:'plain-message', 'data-plain':''}, whole), q.request.cut ? h('p', {className:'meta'}, q.request.cut) : null) : null;
}
function ticketQuestion(t, q, next = false) {
  const card = q.card && typeof q.card === 'object' ? q.card : null;
  const words = clean(window.DashHelpers.questionWords ? window.DashHelpers.questionWords(q.text) : q.text);
  const ideas = array(q.ideas).filter(x => typeof x === 'string' && x.trim());
  const facts = q.kind === 'factory:start' ? window.DashHelpers.factoryStartFacts?.(clean(q.text)) : q.kind === 'factory:stop' ? window.DashHelpers.factoryStopFacts?.(clean(q.text)) : null;  // ORCH-6599, ORCH-6916
  const request = requestInfo(q), theirs = request ? requestWords(q) : '';
  return h('section', {className:next ? 'card next-step next-question' : 'ticket-question'},
    h('div', {className:'meta ticket-eyeline'}, ticketEyeline(clean((card && card.title) || q.title || ''), words, next), ticketPhone(q)),
    h('h2', {}, request ? clean(request.title) : facts ? facts.title : words), facts ? window.QuestionCard.factRows(document, facts) : null, theirs ? h('p', {className:'preserve-lines', 'data-plain':q.kind === 'relay:answer' ? null : '', 'data-key':'request-words-' + q.id}, clean(theirs)) : null, request ? requestWhole(q) : null, typeof questionCommandRows === 'function' && !request ? questionCommandRows(q.text, 'question-' + q.id) : null, typeof q.arrived === 'string' && q.arrived ? h('p', {className:'meta', 'data-key':'arrived-' + q.id}, q.arrived) : null, card || ideas.length ? null : ticketQuestionFacts(q), card ? ticketCardShown(t, q, card) : ideas.length ? ticketIdeasShown(t, q, ideas) : snapshot ? h('p', {className:'meta'}, 'Waiting for an answer') : h('div', {'data-key':'question-' + q.id, 'data-question':q.id, 'data-ticket':t.id}),
    card || ideas.length || snapshot || request ? null : ticketAfterAnswer(t));
}
// ORCH-4383 (owner picked look A, 28 Dec): the folders and addresses the sandbox stopped the helper at, on one card at
// the top, each with its own Allow for this ticket. What is shown comes from orch (t.sandbox, looked up outside the
// sandbox), the helper adds its reason only. In a shared copy, and with an older orch, the plain question shows.
// A folder comes and goes without a change of the ticket: what a look asked for here found stands until the ticket changes.
const sandboxLooks = new Map();
const sandboxOf = t => { const seen = sandboxLooks.get(t.id); return seen && seen.revision === t.revision ? seen.sandbox : t.sandbox; };
async function sandboxLook(id) {
  const now = await loadFullTicket(id);
  if (now) sandboxLooks.set(id, {revision:now.revision, sandbox:now.sandbox});
  render();
}
const sandboxAsk = (t, q) => q.kind === 'sandbox:allow' && !snapshot && array(sandboxOf(t)?.stopped).some(x => x.question === q.id);
const sandboxName = x => x.kind === 'folder' ? 'Folder “' + clean(String(x.shown).split(/[\\/]/).pop()) + '”' : 'Address ' + clean(x.shown);
// ORCH-6767: an answer on its way is not sent again (Enter repeats the click a mouse is held back from), and the keyboard
// stays with the card after it.
const sandboxSending = new Set();
let sandboxMovedAt = 0;  // when the keyboard was last moved to another button
async function sandboxAct(op, args, done) {
  const key = args.ticket + ' ' + args.question;
  if (sandboxSending.has(key)) return;
  sandboxSending.add(key);
  try {
    const spot = sandboxSpot();
    const r = await act(op, args);
    window.orch.toast(r.ok ? done : r.text || 'That did not work. Try again.', r.ok ? 'ok' : 'error');
    if (r.ok) render(); else await sandboxLook(args.ticket);
    sandboxKeep(spot, args.ticket, {ok:r.ok, allowed:args.answer === 'Allow for this ticket'});
  } finally { sandboxSending.delete(key); }
}
// The row the keyboard is in, and the rows of its card, before the answer redraws it.
function sandboxSpot() {
  const from = typeof document === 'object' ? document.activeElement : null;
  const row = from?.closest?.('[role="group"][data-key^="sandbox-"]');
  const box = row?.closest('section[data-key^="sandbox-"]');
  return box ? {from, box:box.dataset.key, row:row.dataset.key, rows:[...box.querySelectorAll('[role="group"]')].map(x => x.dataset.key)} : null;
}
function sandboxKeep(spot, ticket, {ok, allowed}) {
  if (!spot) return;
  const at = document.activeElement;
  if (at && at !== document.body && at !== spot.from && at.isConnected) return;  // the person went on to something else
  if (!ok && spot.from.isConnected) return;  // not saved: the same button, never from Don't allow on to Allow
  if (!document.querySelector(`[data-key="ticket-page-${ticket}"]`)) return;
  const i = spot.rows.indexOf(spot.row);
  const next = [...spot.rows.slice(ok ? i + 1 : i), ...spot.rows.slice(0, i).reverse()]
    .map(row => document.querySelector(`[data-key="${spot.box}"] [data-key="${row}"] button:not([disabled])`)).find(Boolean);
  const head = (ok && allowed && document.getElementById('sandbox-allowed-h-' + ticket)) || document.querySelector('.ticket-page h1');
  if (next) sandboxMovedAt = Date.now();
  (next || head)?.focus({preventScroll:true});
}
// A key held down, or pressed again right after the keyboard moved on, would answer the next place unread.
function sandboxButton(label, cls, click, attrs) {
  const node = ticketButton(label, cls, click, attrs);
  node.onkeydown = e => { if ((e.key === 'Enter' || e.key === ' ') && (e.repeat || Date.now() - sandboxMovedAt < 1000)) e.preventDefault(); };
  return node;
}
// Why the buttons are grey for this person (owneronly.js), in words on the card: a phone shows no hover text.
const sandboxNotMine = () => typeof ownerOnly === 'object' && !!ownerOnly.may && !ownerMay(ownerOnly.may, 'answer.take_back');
function ticketStopped(t) {
  const rows = array(sandboxOf(t)?.stopped);
  if (snapshot || !rows.length || t.status === 'done') return null;
  const row = x => {
    const key = 'sandbox-' + x.question;
    const say = (answer, done) => sandboxAct('answer', {ticket:t.id, question:x.question, digest:x.digest, answer}, done);
    const no = word => sandboxButton(word, 'ghost sm', () => say("Don't allow", 'Not allowed. The helper goes on without it.'), {'data-key':key + '-no', 'aria-label':word + ': ' + name});
    const folder = x.kind === 'folder', name = x.state === 'changed' ? 'A request that was changed' : sandboxName(x);
    const facts = x.state === 'changed' ? 'Its words are not the ones orch wrote, so it can’t be allowed. Your helper can ask again.'
      : x.state === 'never' ? clean(x.note)
      : x.state === 'gone' ? clean(x.shown) + ' · orch can’t find this folder any more. Was it moved, or is its disk unplugged?'
      : folder ? clean(x.shown) + ' · look only, it can’t change or delete anything · opens when the helper starts next'
      : 'Internet · what the helper knows from this ticket can also be sent there';
    const buttons = x.state === 'ok' ? [sandboxButton('Allow for this ticket', 'outline sm', () => say('Allow for this ticket', folder ? 'Allowed. It opens when the helper starts next.' : 'Allowed for this ticket'), {'data-key':key + '-yes', 'aria-label':'Allow for this ticket: ' + name}), no('Don’t allow')]
      : x.state === 'gone' ? [sandboxButton('Check again', 'outline sm', () => sandboxLook(t.id), {'data-key':key + '-again', 'aria-label':'Check again: ' + name}), no('Don’t allow')]
      : [no('OK, hide this')];
    return h('div', {className:'card-row', role:'group', 'aria-label':name, 'data-key':key}, h('div', {className:'grow'}, h('h3', {}, name), h('p', {className:'meta'}, facts),
      h('p', {className:'meta'}, x.state === 'never' || x.state === 'changed' ? 'Your helper goes on without it.' : 'Your helper says: “' + clean(x.why) + '”')), h('div', {className:'actions'}, buttons));
  };
  return h('section', {className:'card attention', 'aria-labelledby':'sandbox-ask-' + t.id, 'data-key':'sandbox-ask-' + t.id},
    h('div', {className:'card-h'}, h('div', {className:'grow'}, h('p', {className:'eyebrow'}, 'Your answer'), h('h2', {id:'sandbox-ask-' + t.id}, 'May your helper use ' + (rows.length === 1 ? 'this' : 'these') + ' for this ticket?'),
      h('p', {className:'meta'}, 'orch stopped it at ' + (rows.length === 1 ? '1 place' : rows.length + ' places') + ' outside this workspace. It goes on with the other tasks meanwhile.'),
      sandboxNotMine() ? h('p', {}, 'Only the owner can answer this. Ask the owner.') : null)),
    rows.map(row), h('div', {className:'card-row'}, h('p', {className:'meta'}, 'Only for this ticket, until it is done. If you don’t allow it, your helper goes on without it.')));
}
function ticketAllowed(t) {
  const rows = array(sandboxOf(t)?.allowed);
  if (snapshot || !rows.length || t.status === 'done') return null;
  return h('section', {className:'story-section', 'data-key':'sandbox-allowed-' + t.id}, h('div', {className:'section-head'}, h('h2', {id:'sandbox-allowed-h-' + t.id, tabindex:'-1'}, 'Allowed for this ticket'), h('span', {className:'meta'}, 'Ends when the ticket is done')),
    h('div', {className:'card'}, sandboxNotMine() ? h('div', {className:'card-row'}, h('p', {}, 'Only the owner can take this back. Ask the owner.')) : null, rows.map(x => h('div', {className:'card-row', role:'group', 'aria-label':sandboxName(x), 'data-key':'sandbox-held-' + x.question}, h('div', {className:'grow'}, h('h3', {}, sandboxName(x)),
      h('p', {className:'meta'}, (x.kind === 'folder' ? clean(x.shown) + ' · look only' : 'Internet') + ' · allowed by ' + (name(x.by) || 'you') + ', ' + time(x.at))),
      sandboxButton('Take back', 'ghost sm', () => sandboxAct('answer.take_back', {ticket:t.id, question:x.question}, x.kind === 'folder' ? 'Taken back. A helper that works now keeps it until it stops.' : 'Taken back'), {'data-key':'sandbox-back-' + x.question, 'aria-label':'Take back: ' + sandboxName(x)})))));
}
// ORCH-4722: what the person should know for the answer (`orch ask --fact`; the names of the tasks a won't-do
// question is about), as the Review card and the phone show it.
function ticketQuestionFacts(q) {
  const facts = array(q.facts).filter(x => typeof x === 'string' && x.trim());
  return facts.length ? h('ul', {className:'found-facts', 'aria-label':'Key facts', 'data-key':'facts-' + q.id}, ...facts.map(x => h('li', {}, clean(x)))) : null;
}
// ORCH-4884: an ideas question (orch ask --idea) lists its ideas; they are sorted (Keep / Later / No) on its Review card.
function ticketIdeasShown(t, q, ideas) {
  return h('div', {className:'stack', 'data-key':'ideas-shown-' + q.id}, window.UI.docBox({rows:ideas.map(x => ({title:clean(x)}))}),
    snapshot ? h('p', {className:'meta'}, 'Waiting for an answer') : h('div', {className:'row'}, ticketCardLink(t, q)));
}
const ticketCardLink = (t, q) => h('a', {className:'btn outline sm', href:'#review?card=' + encodeURIComponent('core:q:' + t.id + ':' + q.id), 'data-key':'card-go-' + q.id}, 'Look and answer');
// ORCH-2140 W3: what happens after the answer, true with and without a running helper.
function ticketAfterAnswer(t) {
  // ORCH-6913: another workspace's question says itself where the answer goes; no helper gets it, nothing to undo
  if (array(t.questions).some(q => q.kind === 'relay:question' && q.answer == null)) return null;
  const next = array(t.checklist).find(c => !c.done && !c.wont_do);
  const run = state?.runs?.[t.id], live = !!window.DashHelpers.helperAlive(t, run);
  const goes = next ? ' goes on with “' + taskTitle(next) + '”' : ' goes on';
  return h('p', {className:'meta', 'data-key':'after-answer-' + t.id}, 'One click answers, and you can undo it. ' + (live ? 'The helper picks your answer up and' + goes + '.' : 'A helper picks your answer up on its next run and' + goes + '.'));
}
// A question with a card (orch ask --draft/--choose/...): the text and the card's pictures together, answered on the
// card itself (Review opens at this card), so the answer keeps what was picked, the comment and the marked spots.
function ticketCardShown(t, q, card) {
  if (card.kind === 'run' && typeof runCardNode === 'function' && !snapshot) { const rc = runCardNode(t.id, q); if (rc) return h('div', {className:'stack', 'data-key':'card-shown-' + q.id}, rc); }
  const api = typeof reviewApi === 'function' ? reviewApi() : null;
  const pv = card.preview?.type === 'options'  // the suggested option is marked on its picture, as on the card
    ? {...card.preview, options:array(card.preview.options).map(o => ({...o, suggested:o.id === q.recommended}))} : card.preview;
  const tiles = window.UI?.cardShown ? window.UI.cardShown({card:{...card, preview:pv}, ticket:t.id}, {fileUrl:api ? api.fileUrl : () => ''}) : null;
  const sug = q.recommended === 'ok' ? 'Suggested: ' + (card.ok_label || 'Looks good') : q.recommended === 'no' ? "Suggested: Don't do" : '';
  const go = snapshot ? h('p', {className:'meta'}, 'Waiting for an answer')
    : ticketCardLink(t, q);
  return h('div', {className:'stack', 'data-key':'card-shown-' + q.id}, tiles, card.why ? (window.UI?.moreText ? window.UI.moreText(clean(card.why)) : h('p', {className:'meta'}, clean(card.why))) : null, h('div', {className:'row'}, go, sug ? h('span', {className:'swipe-sug'}, sug) : null,
    array(q.links).filter(l => l && /^https?:\/\//i.test(String(l.url || ''))).slice(0, 5).map((l, i) => h('a', {className:'btn ghost sm', href:String(l.url), target:'_blank', rel:'noopener', 'data-key':'card-link-' + q.id + '-' + i}, iconEl('link'), clean(l.label)))));
}
// A step is named by its title only; the ticket key is a quiet line under Properties.
const partName = p => clean(p.title);
function ticketAddStep(t) {
  const ask = t.release ? 'What ships in this release?' : t.epic ? 'What needs doing in this ticket?' : 'What is this sub-ticket about?';  // an epic (ORCH-14) or a release (ORCH-37) holds tickets
  const {d, actions} = dialog(ask);
  const input = h('input', {className:'input', 'aria-label':ask, maxlength:200});
  // ORCH-156: or a ticket that already exists moves in (its "Part of" changes). Not this ticket, not one it is
  // part of (a loop), not a closed one, not one already in it. FOLLOW-UP: kit select, a native one until then.
  const all = tickets(), above = new Set([t.id]);
  for (let p = window.DashHelpers.parentOf(all, t); p && !above.has(p.id); p = window.DashHelpers.parentOf(all, p)) above.add(p.id);
  const inside = new Set(window.DashHelpers.childrenOf(all, t).map(c => c.id));
  const existing = all.filter(x => x && !above.has(x.id) && !inside.has(x.id) && !['done', 'dropped'].includes(x.status)).sort((x, y) => window.DashHelpers.creationOrder(y, x));
  const pick = existing.length ? h('select', {className:'input', 'aria-label':'Or pick a ticket that already exists'},
    h('option', {value:''}, 'Or pick a ticket that already exists'),
    existing.map(x => h('option', {value:x.id}, [x.key, clean(x.title)].filter(Boolean).join(' ')))) : null;
  if (pick) pick.onchange = () => { input.hidden = !!pick.value; };
  const send = ticketButton('Add', 'primary', async () => {
    const moved = pick && pick.value ? existing.find(x => x.id === pick.value) : null;
    const title = input.value.trim(); if ((!title && !moved) || send.disabled) return;
    send.disabled = true;
    const result = moved ? await act('ticket.edit', {ticket:moved.id, parent:t.id, if_revision:(ticketOf(moved.id) || moved).revision}) : await act('ticket.new', {title, parent:t.id});
    if (result.ok) window.orch.close(d); else { send.disabled = false; window.orch.toast(changeError(result), 'error'); }
  });
  input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); send.click(); } };
  actions.append(send); d.append(h('div', {className:'stack'}, input, pick), actions); window.orch.open(d); input.focus();
}
function ticketParts(t, children) {
  const holds = t.epic || t.release, add = snapshot ? null : ticketButton(holds ? '+ Add a ticket' : '+ Add a sub-ticket', 'ghost add-row', () => ticketAddStep(t));
  // No steps yet: an epic or a release shows its add button, so it can get its first ticket (a step itself gets none).
  // A plain ticket shows nothing (improve 28 Nov, the Overview fits one screen): Actions › Add a sub-ticket does it.
  if (!children.length) return add && holds && !window.DashHelpers.parentOf(tickets(), t) ? h('div', {className:'row', 'data-key':'parts-add'}, add) : null;
  // ORCH-37: in a release, an epic's row says how far its own tickets are ("Epic · 2 of 4 done").
  const epicLine = child => { if (!t.release || !child.epic) return null; const kids = window.DashHelpers.childrenOf(tickets(), child); return h('span', {className:'meta'}, kids.filter(k => k.status === 'done').length + ' of ' + kids.length + ' parts done'); };
  return card('parts', t.release ? 'Tickets in this release' : t.epic ? 'Parts' : 'Sub-tickets', children.filter(c => c.status === 'done').length + ' of ' + children.length + ' done', [children.map(child => h('a', {className:'card-row ticket-part', href:href(child.id)}, h('span', {className:'grow truncate', title:clean((child.key ? child.key + ' ' : '') + child.title)}, window.DashHelpers.keyTag(child, h), clean(child.title)), epicLine(child), statusChip(child), h('span', {'aria-hidden':'true'}, '›'))), add]);
}
const ticketPlanEditing = new Set();
function ticketRenameStep(child) {
  const {d, actions} = dialog('Rename sub-ticket');
  const input = h('input', {className:'input', 'aria-label':'Sub-ticket title', maxlength:200, value:child.title});
  const save = ticketButton('Save', 'primary', async () => {
    const title = input.value.trim(); if (!title || save.disabled) return;
    save.disabled = true;
    const result = await act('ticket.edit', {ticket:child.id, title, if_revision:child.revision});
    if (result.ok) window.orch.close(d);
    else { save.disabled = false; window.orch.toast(changeError(result), 'error'); }
  });
  input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); save.click(); } };
  actions.append(save); d.append(input, actions); window.orch.open(d); input.focus();
}
function ticketPlan(t, q, children) {
  const goal = t.plan?.goal, notIn = t.plan?.not_included;
  const editing = ticketPlanEditing.has(t.id);
  const start = snapshot ? null : ticketButton('Start work', 'primary', async () => {
    const lock = 'plan-answer-' + t.id;
    if (locks.has(lock)) return;
    locks.add(lock); start.disabled = true;
    try {
      const result = await act('answer', {ticket:t.id, question:q.id, digest:q.digest, answer:'Start work'});
      window.orch.toast(result.ok ? 'Answered · Start work · dashboard' : result.text, result.ok ? 'ok' : 'error');
      if (result.ok) { ticketPlanEditing.delete(t.id); render(); refresh(); }
    } finally { locks.delete(lock); start.disabled = false; }
  });
  return h('section', {className:'card next-step next-question ticket-plan'},
    chip("Waiting for you · work hasn't started", 'attn'),
    h('h2', {}, clean(q.text)),
    goal ? h('p', {className:'preserve-lines'}, h('strong', {}, 'Goal: '), clean(goal)) : null,
    notIn ? h('p', {className:'meta preserve-lines'}, h('strong', {}, 'Not included: '), clean(notIn)) : null,
    h('ol', {className:'ticket-plan-steps'}, children.filter(c => c.status !== 'dropped').map(child =>
      h('li', {}, h('div', {className:'stack'}, h('strong', {}, clean(child.title)),
        child.done_when ? h('p', {className:'meta preserve-lines'}, 'Done when ' + clean(child.done_when)) : null,
        editing && !snapshot && ['open', 'ready'].includes(child.status) && !array(child.checklist).some(c => c.done)
          ? h('div', {className:'row'},
            ticketButton('Rename', 'outline sm', () => ticketRenameStep(child)),
            ticketButton('Remove', 'outline sm', async function () {
              if (this.disabled) return;
              this.disabled = true;
              const result = await act('ticket.patch', {ticket:child.id, data:{status:'dropped'}, if_revision:child.revision});
              if (!result.ok) { this.disabled = false; window.orch.toast(changeError(result), 'error'); }
              render();
            })) : null)))),
    snapshot ? null : h('div', {className:'row ticket-plan-actions'}, start,
      ticketButton('Change sub-tickets', 'outline', () => { if (editing) ticketPlanEditing.delete(t.id); else ticketPlanEditing.add(t.id); render(); }),
      editing ? [ticketButton('+ Add a sub-ticket', 'ghost', () => ticketAddStep(t)),
        ticketButton('Done editing', 'ghost', () => { ticketPlanEditing.delete(t.id); render(); })] : null));
}
const NOTE_LABELS = [['changed', 'Changed'], ['why', 'Why'], ['not_included', 'Not in this ticket']];
function outcomeOf(t) {
  const o = t && typeof t.outcome === 'object' && t.outcome ? t.outcome : {};
  return Object.fromEntries(NOTE_LABELS.filter(([key]) => typeof o[key] === 'string' && o[key].trim()).map(([key]) => [key, o[key].trim()]));
}
// Done tickets: what changed and why (outcome, written by the agent or a person). Absent outcome = no card.
function ticketOutcomeCard(t) {
  const o = outcomeOf(t);
  if (t.status !== 'done' || !Object.keys(o).length) return null;
  return h('section', {className:'card ticket-outcome', 'data-key':'outcome-' + t.id}, h('div', {className:'card-h'}, h('h2', {}, 'What changed and why')),
    h('dl', {className:'why'}, NOTE_LABELS.filter(([key]) => o[key]).flatMap(([key, label]) => [h('dt', {}, label), h('dd', {className:'preserve-lines'}, clean(o[key]))])));
}
// One honest line about the proof (computed by the core as t.proof): a mark, the line, and one plain row per task.
const PROOF_MARK = {passed:['ok', '✓'], failed:['bad', '×'], changed:['warn', '!'], note:['none', 'i'], missing:['none', '–']};
const PROOF_WORD = {passed:'Check passed', failed:'Check failed', changed:'Changed since the check', note:'Note only', missing:'No evidence yet'};
const RECHECK_TEXT = 'Please run the checks again and record them with orch check record.';
// "#123" in plain text links to that issue or pull request on GitHub. The address comes from the ticket's own GitHub
// links (references, evidence) with that number, else the repository of any GitHub link of this ticket or of another
// ticket here; with no GitHub link anywhere the text stays plain.
const GH_LINK = /^https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/(?:issues|pull)\/(\d+)(?:[/?#]|$)/;
const ghUrls = t => [...array(t?.refs).map(r => r && (r.url || r.ref)), ...array(t?.checklist).flatMap(c => array(c?.evidence).map(e => e && e.ref))]
  .map(u => GH_LINK.exec(String(u || ''))).filter(Boolean);
function ghRepo(t) {
  const own = ghUrls(t)[0];
  if (own) return own[1];
  const others = typeof tickets === 'function' ? array(tickets()) : [];
  for (const other of others) { const m = ghUrls(other)[0]; if (m) return m[1]; }
  return null;
}
// ORCH-3940: a file of this ticket named in plain text (a summary, a message: "Overview page added (x.html)") opens
// that file; before, the name was text only and the person did not find the file. Only names the Files tab lists.
function fileLinkTargets(t) {
  if (snapshot || typeof resultFiles !== 'function') return [];
  const seen = new Set(), out = [];
  for (const {kind, file} of resultFiles(t)) {
    const name = String(file?.name || '');
    if (!/[^./]\.[A-Za-z0-9]{1,8}$/.test(name) || seen.has(name)) continue;  // a name with a type (x.html), never a plain word
    seen.add(name); out.push({kind, name});
  }
  return out.sort((a, b) => b.name.length - a.name.length);  // the longer name first: "a-2.html" before "a.html"
}
// `whole` and `from`..`to`: the part of the whole text looked at; the edges are read in the whole text, so a name
// right after a link just made is still seen as part of a longer word.
function linkFileNames(t, whole, targets = fileLinkTargets(t), from = 0, to = whole.length) {
  if (!targets.length || from >= to) return from < to ? [whole.slice(from, to)] : [];
  const edge = c => !c || !/[\w.\-/]/.test(c);  // the name is not part of a longer word or path
  for (const f of targets) {
    const end = i => i + f.name.length;
    const fits = i => end(i) <= to && edge(whole[i - 1]) && (edge(whole[end(i)]) || (whole[end(i)] === '.' && edge(whole[end(i) + 1])));
    let at = whole.indexOf(f.name, from);
    while (at >= 0 && end(at) <= to && !fits(at)) at = whole.indexOf(f.name, at + 1);
    if (at < 0 || end(at) > to) continue;
    const a = h('a', {href:fileUrl(t.id, f.kind, f.name), 'data-key':'file-link-' + f.name}, f.name);
    a.addEventListener('click', e => { if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return; e.preventDefault(); previewFile(t.id, f.kind, f.name); });
    return [...linkFileNames(t, whole, targets, from, at), a, ...linkFileNames(t, whole, targets, end(at), to)];
  }
  return [whole.slice(from, to)];
}
function linkRefs(t, value) {
  const out = linkGhRefs(t, value), targets = fileLinkTargets(t);
  if (!targets.length) return out;  // nothing to link: what it gave before (a string stays a string)
  const linked = (Array.isArray(out) ? out : [out]).flatMap(x => typeof x === 'string' && x ? linkFileNames(t, x, targets) : [x]);
  return linked.length === 1 && typeof linked[0] === 'string' ? linked[0] : linked;
}
function linkGhRefs(t, value) {
  const s = clean(value);
  if (!/(^|[^\w&/])#\d/.test(s)) return s;
  const repo = ghRepo(t);
  if (!repo) return s;
  const exact = new Map(ghUrls(t).map(m => [m[2], m[0].replace(/[/?#]$/, '')]));
  const out = [];
  let last = 0;
  for (const m of s.matchAll(/(^|[^\w&/])#(\d{1,7})\b/g)) {
    const at = m.index + m[1].length, n = m[2];
    out.push(s.slice(last, at), h('a', {href:exact.get(n) || 'https://github.com/' + repo + '/issues/' + n, target:'_blank', rel:'noopener noreferrer'}, '#' + n));
    last = at + 1 + n.length;
  }
  out.push(s.slice(last));
  return out.filter(x => x !== '');
}
// What a finished step's evidence says, under its row while the ticket waits for a check: the completion note, what
// was run (and a failed exit), and the pull request, web address or file it points at.
function stepEvidence(t, task) {
  const said = [], ran = [], links = [];
  array(task.evidence).forEach(ev => {
    if (!ev || typeof ev !== 'object') return;
    const kind = ev.type || ev.kind, ref = String(ev.ref || ev.text || '').trim(), sum = String(ev.summary || '').trim();
    const say = x => { if (x && !said.includes(x)) said.push(x); };
    say(sum);
    if (kind === 'note') say(ref);
    else if (kind === 'command' && ref) ran.push(ref + (Number.isInteger(ev.exit) && ev.exit !== 0 ? ' (failed, exit ' + ev.exit + ')' : ''));
    else if (['pr', 'url'].includes(kind) && /^https?:\/\/\S+$/i.test(ref)) {
      const num = GH_LINK.exec(ref)?.[2];
      links.push(h('a', {className:'chip proof-chip', href:ref, target:'_blank', rel:'noopener noreferrer'}, clean(ev.title || (num ? (kind === 'pr' ? 'PR #' : '#') + num : ref.replace(/^https?:\/\//i, '').slice(0, 60)))));
    } else if (kind === 'file' && ref) links.push(h('span', {className:'chip proof-chip'}, clean(ev.title || ref.split(/[\\/]/).pop())));
  });
  if (!said.length && !ran.length && !links.length) return null;
  return h('div', {className:'proof-evidence', 'data-key':'proof-evidence-' + task.id},
    said.map(x => h('p', {className:'muted preserve-lines'}, linkRefs(t, x))),
    ran.map(x => h('p', {className:'meta mono'}, 'Ran: ' + clean(x))),
    links.length ? h('div', {className:'task-proofs row'}, links) : null);
}
// The evidence in one short line ("3 checks passed", "2 notes"), read beside the tasks line of the Result card.
function reviewEvidence(t) {
  const p = t.proof;
  if (!p || typeof p.line !== 'string' || !p.line) return null;
  const level = ({ok:'ok', note:'none', warn:'warn', fail:'bad'})[p.level] || 'none';
  return h('span', {className:'ticket-proof-line', 'data-key':'review-evidence-' + t.id}, h('span', {className:'proof-mark proof-' + level}, {ok:'✓', bad:'×', warn:'!', none:'–'}[level]), ' ', p.line);
}
// brief (the Result card, O-07 / O-12): the short line sits beside the tasks line (reviewEvidence); here only what
// needs a look keeps a row: a failed or changed check, a task with no evidence, a part of Done when no task covers.
// The evidence of every task is on the Tasks tab.
function ticketProofLine(t, brief = false) {
  const p = t.proof;
  if (!p || typeof p.line !== 'string' || !p.line) return null;
  const per = p.per_item && typeof p.per_item === 'object' ? p.per_item : {};
  const level = ({ok:'ok', note:'none', warn:'warn', fail:'bad'})[p.level] || 'none';
  const mark = {ok:'✓', bad:'×', warn:'!', none:'–'}[level];
  const shown = task => !brief || (!task.wont_do && !['passed', 'note'].includes(per[task.id]));
  const rows = array(t.checklist).filter(shown).map(task => { const [cls, glyph] = PROOF_MARK[per[task.id]] || PROOF_MARK.missing;
    return h('li', {className:'proof-row'}, h('span', {className:'proof-mark proof-' + cls}, glyph), ' ', clean(task.text), ' ', h('span', {className:'meta'}, PROOF_WORD[per[task.id]] || PROOF_WORD.missing),
      t.status === 'review' ? stepEvidence(t, task) : null); });
  const recheck = Object.values(per).includes('changed') && t.status === 'review' && !snapshot ? ticketButton('Ask your helper to check again', 'outline sm', () => ticketSendChanges(t, RECHECK_TEXT), {'data-key':'ticket-recheck-' + t.id}) : null;
  const list = rows.length || array(p.uncovered).length ? h('ul', {className:'ticket-proof-rows'}, rows, array(p.uncovered).map(part => h('li', {className:'proof-row'}, h('span', {className:'proof-mark proof-warn'}, '!'), ' “', linkRefs(t, part), '” ', h('span', {className:'meta'}, 'Nothing in the to-do list covers this yet')))) : null;
  if (brief && !recheck && !list) return null;
  return h('div', {className:'ticket-proof', 'data-key':'ticket-proof-' + t.id},
    brief ? null : h('p', {className:'ticket-proof-line'}, h('span', {className:'proof-mark proof-' + level}, mark), ' ', h('span', {className:'grow'}, p.line)),
    recheck, list);
}

// Header line: only in review (the card shows it there) and done, only with tasks; never a warning on a finished ticket.
function headerProof(t) {
  if (t.status !== 'done' || !array(t.checklist).length || array(t.proof?.uncovered).length) return null;
  return ticketProofLine(t);
}

// The history entry that marked the ticket done; the ticket page and the list both take the finish time from it.
// The last history line that moved the ticket to `status` ("Status active -> review", "Patched status (status ready -> review)").
function ticketMovedBy(t, status) {
  const to = new RegExp('->\\s*' + status + '\\b');
  return array(t.history).slice().reverse().find(e => e && to.test(e.text || '')) || null;
}
// ORCH-235: an epic (or any parent) whose sub-tickets are all finished, at least one Done, while it is still open.
function ticketKidsAllDone(t) {
  if (['done', 'review', 'dropped'].includes(t.status)) return null;
  const kids = window.DashHelpers.childrenOf(tickets(), t);
  return kids.length && kids.every(k => ['done', 'dropped'].includes(k.status)) && kids.some(k => k.status === 'done') ? kids : null;
}
function ticketDoneEvent(t) {
  return array(t.history).slice().reverse().find(e => e && (e.kind === 'done' || /(?:->|to) done\b|^Done\b/i.test(e.text || '')));
}
// One local format for every time on the ticket page (master UI.stamp): "today 10:32", "Mon 08:00", "14 Nov 2026, 10:32".
function localStamp(at, withTime = true) {
  return window.UI?.stamp ? window.UI.stamp(at, {time:withTime}) : '';
}
// A ticket a helper already worked on (it has sessions) but that is not running now is paused, not new.
// Tasks a person typed before any helper ran do not make it paused.
function ticketPaused(t, run) {
  return ['open', 'ready'].includes(t.status) && !run?.running && array(t.sessions).length > 0;
}
// The word of the one Start button on this page (pages/start.js): the sentence names the button it means (ORCH-1696).
const ticketStartWord = t => array(t.sessions).length ? 'Continue' : ticketHelperStopped(t) ? 'Continue helper' : 'Start helper';
// ORCH-6585: a helper worked on it (its run is on record), kept no session to go back to, and left tasks open: it stopped,
// the ticket is not "Not started". A run that only prepared the ticket is no work on it.
function ticketHelperStopped(t) {
  if (array(t.sessions).length || !['open', 'ready'].includes(t.status)) return false;
  const tasks = array(t.checklist), prepared = Date.parse(t.prepare?.at) || 0;
  if (tasks.length && tasks.every(c => c.done || c.wont_do)) return false;
  return array(t.runs).some(r => r && r.id && r.id !== t.prepare?.run && Date.parse(r.started) > prepared);
}
// ---- The ticket page: header (actions, title, one state line, stepper), tabs Overview / Tasks / Files / Activity, Properties.
const openChanges = t => array(t.checklist).filter(c => !c.done && !c.wont_do && changeTask(c.text, c.origin));
// One strip at the top of the ticket in every state: one status pill, one sentence, one main action (no stepper).
// Pill names are the master's status icons: todo, working, needs, check, done. The helper is just "Helper".
const stripHelperPill = helper => { const p = window.UI.helperPill(helper.state, helper.word); p.dataset.key = 'status-helper-' + helper.state; return p; };
// ORCH-742 (look B, picked by the owner 19 Nov; draft ORCH-730 section 6): Prepare on a saved ticket. While it is in
// Backlog the sentence under the title says where Prepare stands; the Prepared mark means described, not checked.
const PREPARE_STATES = ['waiting', 'preparing', 'prepared', 'not_prepared'];
function ticketPrepare(t) {
  const p = t && t.prepare;
  return p && typeof p === 'object' && PREPARE_STATES.includes(p.state) && t.status === 'open' ? p : null;
}
// Preparing is not Working: no live header, no helper bar, and Start stays on the page (a Start goes on into the work)
const ticketPreparing = t => ticketPrepare(t)?.state === 'preparing';
function ticketPrepareSentence(m) {
  if (m.prepare === 'preparing') return h('span', {className:'prepare-line', role:'status', 'data-key':'prepare-line'}, h('span', {className:'spinner', 'aria-hidden':'true'}), m.sentence);
  if (m.prepare === 'prepared') return [h('span', {className:'prepared-word', title:'Described by the helper, not checked', 'data-key':'prepared-mark'}, '☰ Prepared'), m.sentence.replace(/^Prepared/, '')];
  return m.sentence;
}
function ticketStripModel(t, run, fresh) {
  const noTool = typeof ticketNoHelperTool === 'function' && ticketNoHelperTool();  // ORCH-2388: then no line names a Start button
  // ORCH-4992: Start is greyed (the reason and Sign in stand under it): no line says to press it
  const startOff = window.DashHelpers.helperStartReason(typeof state === 'object' && state ? state.logins : null), noStart = noTool || !!startOff;
  const q = questions(t)[0], asked = window.DashHelpers.askedAt(t, typeof needsList === 'function' ? needsList() : []), at = asked ? time(asked) : '';
  // the pill and its word come from the kit's one rule (ORCH-71): every page shows the same for the same ticket
  // ORCH-415: a helper that may be stuck is passed too (helperState gives null when none runs), so the pill never says no helper
  const s = window.UI.ticketState(t, window.DashHelpers.helperState(run, t));
  // ORCH-1696: one word per state, the same as the tickets list: sent back reads Changes asked, a stopped helper Paused
  const word = s.helper || s.pill !== 'todo' || s.word === 'Waiting' || ticketPrepare(t) ? s.word
    : window.DashHelpers.changesAsked(t) ? 'Changes asked' : ticketPaused(t, run) ? 'Paused' : s.word;
  const m = sentence => ({pill:s.pill, word, helper:s.helper || undefined, sentence});
  // ORCH-548: Looks good given on the Review page and still being saved (Undo there for a few seconds)
  if (t.status === 'done' && t.accept_saving) return m('Done: closing it is being saved.');
  if (t.status === 'done') {
    const ev = ticketDoneEvent(t), when = window.DashHelpers.doneAt(t);
    return m('Done' + (when ? ' ' + time(when) : '') + (ev?.by ? ' · checked by ' + byActor(ev.by) : '') + '.');
  }
  // ORCH-2140 W3: the question itself shows once, in its card below; the header only says since when it waits
  if (q) return m('Waiting for your answer' + (at ? ' since ' + at : '') + '.');
  // ORCH-235: a dated or outside wait says what it waits for and until when, never "Needs you"
  // (a helper that waits has the same word, ORCH-4858: its own line further down says for what)
  // ORCH-5430: a person started it all the same and every helper place is taken: that start is what comes next, so it is
  // said instead of "Starts when ... is in Review" (the words of the Live page, pages/livesessions.js)
  if (s.word === 'Waiting' && !s.helper && ['ticket', 'time', 'pr'].includes(t.waiting_on?.kind) && array(state?.start_line?.waiting).includes(t.id)) return m('Waits in line for a free helper place.');
  if (s.word === 'Waiting' && !s.helper) return {...m((clean(window.DashHelpers.waitWords(t, ticketsAndDropped(), v => localStamp(v), state?.starts_waits)) || 'Waiting, with no date or reason given') + '.'), signin:t.waiting_on?.signin === true};
  if (t.status === 'review') {
    // a person moved it to Check by hand: say who, never that a helper finished
    const moved = ticketMovedBy(t, 'review');
    if (moved && !/^agent:/.test(moved.by || '') && moved.by !== 'orch') return m('Moved to Review by ' + byActor(moved.by) + (moved.at ? ' ' + time(moved.at) : '') + '.');
    // ORCH-1835: the one plain reason Home shows when the Reviewer left it for the person (whose move it is)
    const left = (typeof needsList === 'function' ? needsList() : []).find(r => r && r.ticket === t.id && r.kind === 'reviewer:unsure');
    const why = left && typeof left.short === 'string' ? clean(left.short).trim() : '';
    // ORCH-2140 W4: the finish time sits on the Result card; the header says whose turn it is
    return m('The helper is finished. Your turn: look at the result.' + (why ? ' ' + why : ''));
  }
  if (t.bring_back?.state === 'waiting') return m('Helper has changes waiting for you.');
  // ORCH-6585: the line under it says how to go on (ticketStartCost)
  if (fresh && ticketHelperStopped(t) && !window.DashHelpers.changesAsked(t)) return m('The helper stopped before it was finished.');
  const prep = ticketPrepare(t);
  if (prep) {
    const said = {waiting:'In line to be prepared.' + (startOff ? '' : ' Start still works.'), preparing:'Preparing: reading the links and filling in the ticket.',
      prepared:'Prepared' + (prep.at ? ' ' + time(prep.at) : '') + '.' + (noStart ? '' : ' Press ' + ticketStartWord(t) + ' to begin.'), not_prepared:'Not prepared yet.' + (startOff ? '' : ' Start still works.')}[prep.state];
    // ORCH-3774: Save while the helper is signed out starts nothing; the one line says what it waits for
    if (prep.state === 'waiting' && prep.signin === true && typeof prep.why === 'string' && prep.why) return {...m(clean(prep.why).replace(/[.]?$/, '.')), prepare:prep.state, signin:true};
    return {...m(said), prepare:prep.state};
  }
  if (run?.running || run?.state === 'maybe-stale') {
    // the core's one helper state (ORCH-61): a helper that sits idle or is stuck never reads "Working" here
    if (s.helper) return m(((window.UI?.helperWhy ? window.UI.helperWhy(s.helper.detail) : s.helper.detail) || s.word) + '.');
    return m(openChanges(t).length ? 'Helper is working on your change.' : 'Helper is working.');
  }
  if (window.DashHelpers.changesAsked(t) && (fresh || !run?.running)) return m('Sent back. Your helper makes a new version when it starts' + (noStart ? '.' : '; press ' + ticketStartWord(t) + ' to begin now.'));
  // ORCH-2149 (4): a just-saved ticket says 'Not started' (Home's word for it, docs/wording.md), not the lane's
  // name 'Backlog', which read as jargon; the line under the title then does not say it a second time
  // ORCH-2388: with no helper tool there is no Start to press; the line says what is true
  const begins = typeof settingsFileProblem === 'function' && settingsFileProblem() ? 'No helper can start: orch cannot read its settings file.' : noTool ? 'No helper is set up yet.' : startOff ? 'No helper has worked on it yet.' : 'Your helper begins when you press ' + ticketStartWord(t) + '.';
  // ORCH-3735 (UX audit 10 Dec, finding 4): a ticket with a task done or in progress was started, whatever its lane
  // says: the line never says Not started next to "2 of 3 tasks done"
  const begun = array(t.checklist).some(c => c && !c.wont_do && (c.done || c.state === 'doing'));
  if (fresh && begun) return m(noTool ? begins : 'No helper is working on it right now.' + (startOff ? '' : ' Press ' + ticketStartWord(t) + ' to go on.'));
  if (fresh && t.status === 'open' && s.word === 'Backlog') return {...m(begins), word:'Not started'};
  if (fresh) return m('Not started. ' + begins);
  if (ticketPaused(t, run)) return m('Paused' + (at ? ' ' + at : '') + '.');
  // ORCH-415: In progress with no helper says so, as the Add to this ticket box below does
  if (t.status === 'active' && run?.state !== 'maybe-stale') return m('No helper is working on it right now.');
  return m(at ? 'Updated ' + at + '.' : '');
}
const taskTitle = task => clean(changeTask(task.text, task.origin)?.title || task.text);
// ORCH-1850: "Working" only while a live run is on the ticket; a marked task with no run is a handover ("In progress").
const ticketRunLive = t => !!window.DashHelpers.helperAlive(t, state?.runs?.[t.id]) && !window.DashHelpers.startFailure(t, state?.runs?.[t.id], state?.settings);
// Who marked a task as being worked on, and when (the core keeps by/at on the mark, tickets.check_start).
// The mark itself holds only the login ("human:lume"); the person is the one the same login's newest earlier history
// line was stamped with (people list on), as the Activity tab names it.
const taskMarkPerson = (t, task) => array(t?.history).filter(e => e && e.by === task.by && e.person && (!task.at || String(e.at || '') <= task.at)).map(e => e.person).pop();
const taskMarkedLine = (task, t) => ['Marked by ' + (task.by ? byActor(task.by, taskMarkPerson(t, task)) : 'an unknown source'), task.at ? window.DashHelpers.stamp(task.at, Date.now()) : ''].filter(Boolean).join(' · ');
// What the run record says, from the run or the newest session itself; never the workspace's chosen helper.
function ticketRunSource(t, line, session) {
  const run = state?.runs?.[t.id], from = run?.claim?.agent ? run.claim : session?.agent ? {agent:session.agent} : null;
  const who = from ? window.DashHelpers.agentLabel(state?.settings, from) : '';
  if (line.state === 'failed') return (who ? who + ': t' : 'T') + 'he last run ended without finishing';
  if (who && line.state === 'resume') return who + ' ' + line.status;
  return 'No helper run on record';
}
function ticketHandoverText(t, step, line, session) {
  const source = ticketRunSource(t, line, session);
  if (!step) return h('p', {className:'ab-text truncate', 'data-key':'handover-source'}, source);
  return [h('p', {className:'ab-text truncate', 'data-key':'handover-step'}, h('strong', {}, 'Last marked step'), ' · ', taskTitle(step)),
    h('p', {className:'meta', 'data-key':'handover-source'}, taskMarkedLine(step, t) + ' · ' + source)];
}
// ORCH-904: the newest recorded run of this task failed: say so on the task, not only on the Overview.
const taskCheckFailed = (t, task) => !task.wont_do && t.proof?.per_item?.[task.id] === 'failed';
// ORCH-476: one word for a task that will not be done, the same as its button and the core ("Won't do", never "Skipped")
const taskWord = (task, live) => task.wont_do ? window.DashHelpers.WONT_DO : task.done ? 'Done' : task.state === 'doing' ? (live ? 'Working' : 'In progress') : 'To do';
// A small button that opens another tab of this ticket (the page's own tab click does the work).
const tabJump = (t, tab, label, key) => snapshot ? null : ticketButton(label, 'ghost sm', null, {'data-action':'ticket-tab', 'data-ticket':t.id, 'data-tab':tab, 'data-key':key});
// O-07 / O-12 (owner, 28 Nov): on the Overview the tasks are one line ("3 of 3 tasks done · Open tasks"), with the task
// in progress named beside it. The list itself is on the Tasks tab only, so nothing shows twice.
function overviewTasksLine(t, evidence = null) {
  const list = array(t.checklist);
  if (!list.length) return null;
  const p = window.DashHelpers.progressOf(state?.counts, t), open = p.total - p.wont_do;
  const current = list.find(c => !c.done && !c.wont_do && c.state === 'doing');
  return h('div', {className:'tab-head', 'data-key':'overview-tasks-' + t.id}, ticketTaskBar(list),
    h('strong', {}, p.done + ' of ' + open + (open === 1 ? ' task done' : ' tasks done')),
    p.wont_do ? h('span', {className:'meta'}, p.wont_do + ' ' + window.DashHelpers.WONT_DO.toLowerCase()) : null,
    current ? h('span', {className:'meta', 'data-key':'overview-task-now'}, (ticketRunLive(t) ? 'The helper is on: ' : 'In progress: ') + taskTitle(current)) : null,
    evidence, tabJump(t, 'tasks', 'Open tasks', 'overview-open-tasks'));
}
// The helper's browser, live, next to the steps (ORCH-1494): only after a click on its small preview (the address
// says ?browser=open); side by side when the column has room, else on top of the tasks line (kit .bview-beside).
function ticketProgressBeside(t, progress) {
  if (snapshot || typeof browseViewIn !== 'function' || !browseViewIn(t.id)) return progress;
  return h('div', {className:'bview-beside', 'data-key':'bview-beside-' + t.id}, h('div', {className:'bview-beside-grid'},
    progress ? h('div', {className:'bview-steps'}, progress) : null,
    h('div', {className:'bview-host', 'data-live-browse':t.id, 'data-key':'bview-host-' + t.id})));
}
// W-030 (owner chose B, 28 Nov): which result file shows itself. A text, a note, a picture, a table, a page or a PDF
// previews; a code or data file previews only when it is the only result. Every other file is one row.
const SHOWS_ITSELF = ['image', 'pdf', 'page', 'md', 'text', 'table'];
function resultShown(t) {
  // ORCH-240: a finished ticket lists newest first, the order the Files tab opens with
  const at = x => Date.parse(x.file.mtime) || 0, listed = resultFiles(t);
  const all = t.status === 'done' ? listed.map((x, i) => [x, i]).sort((a, b) => at(b[0]) - at(a[0]) || a[1] - b[1]).map(x => x[0]) : listed;
  const main = all.find(x => SHOWS_ITSELF.includes(viewerKind(x.file.name))) || (all.length === 1 && viewerKind(all[0].file.name) === 'code' ? all[0] : null);
  return {all, main, rows:all.filter(x => x !== main)};
}
// O-07 (owner, 28 Nov): the result files on the Overview are one row each (name, kind, Open); `preview` puts the one
// file that shows itself (W-030) above them. More than five rows end in one line that opens the Files tab.
const RESULT_ROWS = 5;
function overviewResultFiles(t, preview) {
  const shown = resultShown(t), main = preview ? shown.main : null, rows = main ? shown.rows : shown.all;
  return [main ? ticketResultFrame(t, main.kind, main.file) : null,
    rows.length ? h('div', {className:'result-rows', 'data-key':'result-rows-' + t.id}, rows.slice(0, RESULT_ROWS).map(x => ticketFileRow(t, x.kind, x.file))) : null,
    rows.length > RESULT_ROWS ? h('p', {className:'meta', 'data-key':'result-more-' + t.id}, '+ ' + (rows.length - RESULT_ROWS) + ' more on the Files tab ', tabJump(t, 'files', 'Open files', 'overview-open-files')) : null];
}
// W-033 (owner chose A, 28 Nov): the helper's summary stays as written. Under it one computed line when a linked pull
// request changed after the helper last touched the ticket: "Since then: pull request 131 merged on 27 Nov." It reads
// only what the ticket already holds: the pull request references and the history lines an add-on's refresh wrote
// ("<add-on> refresh: <name> status open -> merged", core tickets.addon_refresh). The ticket's state does not change.
// Nothing recorded, or a change that cannot be tied to one pull request: no line (never a guess).
const REFRESH_STATUS = /^[a-z][a-z0-9-]{0,31} refresh: ([\s\S]+) status (.+) -> (.+)$/, REFRESH_TITLE = /^[a-z][a-z0-9-]{0,31} refresh: ([\s\S]+) title ([\s\S]+) -> ([\s\S]+)$/;
const prRefs = t => webLinks(t).filter(l => /\/(?:pull|pulls|merge_requests)\/\d+/.test((() => { try { return new URL(l.url).pathname; } catch (_) { return ''; } })()));
function sinceThen(t) {
  const prs = prRefs(t), history = array(t.history);
  if (!t.summary || !prs.length) return [];
  // the helper's last own line on the ticket: the summary is no newer than that (it carries no time of its own)
  const last = history.filter(e => e && /^agent:/.test(String(e.by || '')) && !/^[a-z][a-z0-9-]{0,31} refresh: /.test(String(e.text || ''))).map(e => timeOf(e.at)).filter(v => v != null).sort((a, b) => b - a)[0];
  if (last == null) return [];
  const names = l => [oneLine(clean(l.view?.title), 300), oneLine(clean(l.title), 300)].filter(Boolean);
  const renamed = new Map(history.map(e => REFRESH_TITLE.exec(String(e?.text || ''))).filter(Boolean).map(m => [m[1], m[3]]));
  const refOf = name => { for (let n = name, i = 0; n && i < 4; n = renamed.get(n), i++) { const hit = prs.find(l => names(l).includes(n)); if (hit) return hit; } return prs.length === 1 ? prs[0] : null; };
  const latest = new Map();
  for (const e of history) {
    const m = REFRESH_STATUS.exec(String(e?.text || '')), at = timeOf(e?.at);
    if (!m || at == null || at <= last) continue;
    const ref = refOf(m[1]);
    if (ref && (!latest.has(ref) || latest.get(ref).at <= at)) latest.set(ref, {at, word:m[3].trim().toLowerCase()});
  }
  // only what the reference still says now: a change that was undone since is not news
  return [...latest].filter(([ref, x]) => String(ref.view?.status || '').toLowerCase() === x.word).map(([ref, x]) => ({url:ref.url, number:refKey(ref.url).replace(/^#/, ''), word:x.word, at:x.at}));
}
function sinceThenLine(t) {
  let rows = sinceThen(t);
  // E2E r12 #19: a Done ticket whose pull request shows merged says so even when no refresh line recorded when
  if (!rows.length && t.status === 'done' && t.summary) rows = prRefs(t).filter(l => String(l.view?.status || '').toLowerCase() === 'merged').map(l => ({url:l.url, number:refKey(l.url).replace(/^#/, ''), word:'merged', at:null}));
  if (!rows.length) return null;
  const said = x => 'pull request ' + x.number + (['merged', 'closed'].includes(x.word) ? ' ' + x.word : ' changed to ' + x.word) + (x.at == null ? '' : ' on ' + localStamp(new Date(x.at).toISOString(), false));
  return h('p', {className:'meta', 'data-key':'since-then-' + t.id}, 'Since then: ', rows.flatMap((x, i) => [i ? ', ' : null, h('a', {href:safeHref(x.url), target:'_blank', rel:'noopener noreferrer'}, said(x))]), '.');
}
// "In short": the helper's summary as written, whole (no Show more toggle), and under it the computed "Since then"
// line (W-033).
// E2E r12 #19: once the ticket is Done, a sentence of the summary that says what is left ("Left: the queue's verdict")
// is no longer true, so it is not shown; the rest stays as written.
const LEFT_SENTENCE = /^(?:what(?:'s| is) left|still left|left(?: to do)?|remaining|to do|next)\s*:/i;
const LEFT_ITEM = /^\s*(?:[-*\u2022]|\d+[.)])\s+/;  // a list line under a bare "Left:" goes with it
function summaryShown(t) {
  const said = String(t.summary || '');
  if (t.status !== 'done') return said;
  let inLeft = false;
  return said.split('\n').flatMap(line => {
    if (inLeft && LEFT_ITEM.test(line)) return [];
    const parts = line.replace(/([.!?])[ \t]+/g, '$1\n').split('\n');  // its sentences (no look-behind: older Safari)
    const kept = parts.filter(x => !LEFT_SENTENCE.test(x.trim())), last = parts[parts.length - 1].trim();
    inLeft = LEFT_SENTENCE.test(last) && /:$/.test(last);
    const out = kept.join(' ');
    return out.trim() || !line.trim() ? [out] : [];
  }).join('\n').trim();
}
function overviewInShort(t) {
  if (!t.summary) return null;
  const shown = summaryShown(t);
  return [shown ? h('p', {className:'preserve-lines', 'data-key':'summary'}, h('strong', {}, 'In short. '), linkRefs(t, shown)) : null, sinceThenLine(t)];
}
// ORCH-2140 W4 (owner accepted A) and O-07 / W-028 (28 Nov): one Result card, short enough that Close it / Keep working
// are on the first screen. In short, the result (one file shows itself, the others are rows), one tasks line, the
// evidence line, then the two buttons under it; Keep working opens its box right here.
function ticketReviewCard(t) {
  const count = ticketFileEntries(t).filter(f => fileWho(f) === 'Helper').length;
  const moved = ticketMovedBy(t, 'review'), byHelper = moved && (/^agent:/.test(moved.by || '') || moved.by === 'orch');
  const head = [byHelper && moved.at ? 'Finished ' + time(moved.at) : '', count ? count + (count === 1 ? ' file' : ' files') : ''].filter(Boolean).join(' · ');
  const list = array(t.checklist), closing = t.status !== 'review';
  // ORCH-4802: a warning stands under the title, never inside the pinned bar where it would cover the result
  const notes = [], editor = snapshot ? null : ticketChangesEditor(t, notes);
  return h('section', {className:'card attention decision review-card has-pinned-actions', 'data-key':'review-card-' + t.id},
    h('div', {className:'section-head'}, h('h2', {}, 'Result'), head ? h('span', {className:'meta'}, head) : null),
    notes.length ? h('div', {className:'stack-sm', 'data-key':'review-notes-' + t.id}, notes) : null,
    closing ? h('p', {className:'meta', 'data-key':'ticket-done-ask'}, 'You chose Done. Look at the result first: Close it finishes the ticket.') : null,
    overviewInShort(t),
    t.verdict_needed ? h('p', {className:'meta', 'data-key':'ticket-verdict-needed'}, 'Marked done without your OK. Review the work, then click Close it.') : null,
    resultFiles(t).length ? overviewResultFiles(t, true) : list.length ? null : h('p', {className:'meta'}, 'No result file and no tasks are attached.'),
    t.done_when ? h('p', {className:'review-check reading'}, 'Is this what you asked for? “', linkRefs(t, t.done_when), '”') : null,
    list.length ? overviewTasksLine(t, reviewEvidence(t)) : reviewEvidence(t),
    ticketProofLine(t, true),
    // ORCH-4802: the two buttons stay in reach while the result above them is read (the master's .card-pinned-actions)
    editor ? h('div', {className:'card-pinned-actions', 'data-key':'review-actions-' + t.id}, editor) : null,
    snapshot || closing ? null : h('p', {className:'meta', 'data-key':'review-how-' + t.id}, (ticketPermanent(t) && !closing ? '' : ticketKids(t).open ? 'Closing finishes only this ticket. ' : 'Close it finishes the ticket. ') + 'Keep working opens a box right here for what should change.'));
}
// What the helper (or you) said when a task was finished: the note shown in Results of a Done ticket.
function completionNotes(t) {
  if (t.status !== 'done') return [];
  const notes = [];
  array(t.checklist).forEach(c => { if (c.done && !c.wont_do) array(c.evidence).forEach(ev => {
    if ((ev.type || ev.kind) !== 'note') return;
    const body = clean(window.DashHelpers.cleanOutcome(ev.text) || window.DashHelpers.cleanOutcome(ev.ref)), head = clean(window.DashHelpers.cleanOutcome(ev.summary));
    if (head || body) notes.push({at:ev.at, head:head || body, body:head && body !== head ? body : ''});
  }); });
  notes.sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
  return notes.slice(0, 3);
}
function ticketCompletionNote(n, t) {
  return h('article', {className:'completion-note', 'data-key':'completion-note'}, h('p', {className:'meta eyebrow'}, 'Completion note' + (n.at ? ' · ' + time(n.at) : '')),
    h('h2', {}, linkRefs(t, n.head)), n.body ? h('p', {className:'muted preserve-lines'}, linkRefs(t, n.body)) : null);
}
// O-07 (owner, 28 Nov): the Result card outside Review. The notes of a finished ticket, then its files: one row each
// while it is worked on; on a finished ticket the one that shows itself (W-030) and the others as rows.
function overviewResult(t) {
  const files = resultFiles(t), notes = completionNotes(t);
  if (!files.length && !notes.length) return null;
  const count = [notes.length ? notes.length + (notes.length === 1 ? ' note' : ' notes') : '', files.length ? files.length + (files.length === 1 ? ' file' : ' files') : ''].filter(Boolean).join(' · ');
  return h('section', {className:'card results', 'data-key':'results'}, h('div', {className:'section-head'}, h('h2', {}, 'Result'), h('span', {className:'meta'}, count)),
    notes.map(n => ticketCompletionNote(n, t)),
    overviewResultFiles(t, t.status === 'done'), files.length && t.status === 'done' ? headerProof(t) : null);
}
// A change you asked for: what you asked, and that new changes wait for your OK.
function ticketRequestCard(t) {
  const open = openChanges(t);
  if (!open.length || t.status === 'done') return null;
  return h('section', {className:'card change-request', 'data-key':'your-request'}, h('h2', {}, 'Your request'),
    open.map(c => h('div', {className:'request-row'}, h('p', {className:'preserve-lines'}, 'You asked: “' + clean(changeTask(c.text, c.origin).asked) + '”'), h('p', {className:'meta'}, c.state === 'doing' ? 'Your helper is on it' : 'To do yet'))),
    h('p', {className:'meta request-note'}, 'New changes wait for your OK before they count as done.'));
}
const TAB_ALIAS = {questions:'overview', history:'activity', artifacts:'files'};
function ticketSelectedTab(t) {
  const raw = tabFromAddress(t.id) || ticketTabs.get(t.id), tab = TAB_ALIAS[raw] || raw;
  return ['overview', 'conversation', 'tasks', 'files', 'activity'].includes(tab) ? tab : 'overview';
}
// The answers given through the Review stack (a question answered there carries a `decision`), newest first, in the
// shape of the kit's answer record. They show under the ticket's questions, not on a tab of their own.
function ticketReviewAnswers(t) {
  return array(t.questions).filter(q => q.answer != null && q.decision && typeof q.decision === 'object')
    .map(q => ({id:'core:q:' + t.id + ':' + q.id, ticket:t.id, key:q.id, text:q.text, by:(window.DashHelpers.listedName && window.DashHelpers.listedName(q.answered_by)) || q.answered_by, via:q.via, device:q.device, at:q.at, card:q.card || {}, ideas:q.ideas, shown:q.shown, decision:q.decision}))
    .sort((a, b) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0));
}
const ticketTabList = t => [['overview', 'Overview', null], ['conversation', 'Conversation', conversationCount(t)], ['tasks', 'Tasks', array(t.checklist).length], ['files', 'Files', ticketFileCount(t)], ['activity', 'Activity', activityRows(t, 'All').length]];
// ORCH-581 (owner picked draft E, 19 Nov): Properties shows only what is filled in. Everything empty, and every add-on
// this ticket has not used yet, comes back from one "+ Add" menu; a pick shows its row and opens its editor. Human
// review needed always shows (a safety switch, ORCH-424). Below 1100 px the same rail is a sheet behind a
// Properties button (railOpen), so there is one copy of every control.
const propsAdding = new Map();  // ticket id -> keys a person picked from + Add (their rows show while still empty)
const adding = (t, key) => !snapshot && !!propsAdding.get(t.id)?.has(key);
// O-08 (owner, 28 Nov: "adding a property is buggy"; the click-through a-ticket-property-kinds found the causes).
// A row picked from + Add and then left empty (Cancel, Esc, a click elsewhere, a save that failed) goes away again and
// + Add offers it again: before, the empty row stayed until the page was loaded again and + Add no longer listed it.
function propDrop(tid, key) {
  if (!propsAdding.get(tid)?.delete(key)) return;
  const inRail = typeof document === 'object' && !!document.activeElement?.closest?.('#ticket-rail-' + tid);
  render();
  // the row the keyboard was on is gone: it goes back to + Add
  if (inRail && !document.activeElement?.closest?.('#ticket-rail-' + tid)) document.querySelector('[data-key="props-add-' + tid + '"] > summary')?.focus();
}
// A choice in Properties (Part of, Priority, Helper strength, Kind). The page keeps the select it drew first, with its
// first handler, so the handler must not carry the value of that first draw: the value that is saved now rides on
// the select itself (data-value, set again by every redraw). A save that fails puts the select back to it and tells
// the master select to show it; before, the row went on showing the choice that was not saved.
function propChoice(select, now, save, key = '', tid = '') {
  select.setAttribute?.('data-value', now);
  select.value = now;
  select.onchange = async () => {
    // what the person just picked stays shown until a redraw says the same (an older refresh that lands in between
    // must not flip the row back); at most 10 s, so a pick can never stick for good
    const picked = select.value;
    select.picked = picked;
    globalThis.setTimeout?.(() => { if (select.picked === picked) select.picked = null; }, 10000);
    const result = await save(picked);
    if (result.ok) return;
    select.picked = null;
    window.orch.toast(changeError(result), 'error');
    const saved = select.getAttribute?.('data-value') ?? now;
    select.value = saved;
    window.UI?.select?.sync?.();
    if (key && saved === PROP_UNSET[key]) propDrop(tid, key);  // nothing is saved: the row picked from + Add goes away again
  };
  return select;
}
// A redraw that says another saved value (data-value) on a kept select: the select takes it. Without this a kept
// select showed the option at its old position when its list changed (Kind lost "Not set yet" and read "Small bug"
// for Bug) or when the value changed somewhere else.
if (typeof MutationObserver === 'function' && typeof document === 'object' && document.documentElement?.nodeType === 1) {
  new MutationObserver(list => {
    let changed = false;
    for (const m of list) {
      const n = m.target;
      if (n.tagName !== 'SELECT' || !n.closest('.ticket-side')) continue;
      if (n.picked != null) { if (n.picked === n.dataset.value) n.picked = null; else continue; }  // a pick being saved wins over an older refresh
      if (n.value === n.dataset.value) continue;
      n.value = n.dataset.value; changed = true;
    }
    if (changed) window.UI?.select?.sync?.();
  }).observe(document.documentElement, {attributes:true, attributeFilter:['data-value'], subtree:true});
}
// What each choice reads when nothing is set.
const PROP_UNSET = {partOf:'', priority:'normal', model:'auto', kind:''};
// + Add picked a choice: its list opens at once, as Owner opens its box (before, the row only showed "Normal" or
// "Auto" and read as already set). Closed without a choice, the row goes away again.
function propChoiceOpen(t, key, select, tries = 10) {
  // a choice made (or the row drawn anew) while this waited for the master select: nothing to open any more, else the
  // list opened after the pick and lay over + Add (the click-through's "+ Add > kind did not take the click")
  if (select.isConnected === false || (tries < 10 && select.value !== PROP_UNSET[key])) return;
  // the master select (kit/select.js) wraps a select a moment after it is drawn
  const trigger = select.closest?.('.ui-select')?.querySelector('.ui-select-trigger');
  if (!trigger) { if (tries > 0) setTimeout(() => propChoiceOpen(t, key, select, tries - 1), 30); else select.focus(); return; }
  trigger.click();
  if (typeof MutationObserver !== 'function') return;
  const watch = new MutationObserver(() => {
    if (trigger.getAttribute('aria-expanded') !== 'false') return;
    watch.disconnect();
    if (select.value === PROP_UNSET[key]) propDrop(t.id, key);
  });
  watch.observe(trigger, {attributes:true, attributeFilter:['aria-expanded']});
}
const hasValue = (t, f) => t[f] != null && String(t[f]).trim() !== '';
// An add-on is used on a ticket once one of its visible fields holds a value (false and 0 count; '' and [] do not).
function addonUsed(t, a) {
  const ext = (t.ext || {})[a.name];
  if (!ext || typeof ext !== 'object') return false;
  return array(a.ticket_fields?.fields).some(f => !f.hidden && f.key in ext && fieldText(f, ext[f.key]) !== '');
}
const addonEditable = a => array(a.ticket_fields?.fields).some(f => !f.hidden && !f.read_only);
const repeatsSet = t => addonViewRows(t, false).some(([, , addon]) => addon === repeatsAddon());
// W-031 (owner chose B, 28 Nov): the column is rebuilt with every label above its value (the master's .rail-long row),
// so a value has the whole width of the rail and nothing pushes it sideways. Nothing folds: no "More" under Helper
// strength, no "Show more" on a long Done when. A switch keeps its label beside it (one line reads as one switch).
const RAIL_ROW = 'rail-long';
function ticketProperties(t, parent) {
  const field = (label, value, key, cls = RAIL_ROW) => h('div', {'data-key':key ? 'prop-' + key + '-' + t.id : null, className:cls || null}, h('dt', {}, label), h('dd', {}, value));
  const done = t.status === 'done';
  const show = (key, filled) => filled || adding(t, key);
  return h('aside', {className:'side-panel properties' + (done ? ' compact' : ''), 'aria-labelledby':'ticket-properties-' + t.id, 'data-key':'properties-' + t.id},
    h('div', {className:'rail-sheet-h'}, h('h2', {id:'ticket-properties-' + t.id}, 'Properties'),
      snapshot ? null : ticketButton(iconEl('x'), 'ghost icon sm narrow-only', () => railToggle(t, false), {'aria-label':'Close Properties', 'data-key':'props-close-' + t.id})),
    h('dl', {className:'ticket-details ed-list'},
      show('partOf', !!parent) ? field('Part of', snapshot ? h('a', {href:href(parent.id)}, partName(parent)) : partOfField(t, parent), 'part-of') : null,
      show('release', !!t.release) ? field('Release', releaseField(t), 'release', '') : null,
      field('I review the result', humanReviewField(t), 'human-review', ''),
      t.human_review === false && !done && t.status !== 'dropped' ? h('div', {className:'rail-hint', 'data-key':'prop-human-review-hint-' + t.id}, h('dt', {className:'sr-only'}, 'I review the result is off'), h('dd', {className:'meta'}, 'Off: orch may accept the result without you.')) : null,
      show('owner', hasValue(t, 'owner')) ? field('Owner', inlineField(t, 'owner'), 'owner') : null,
      show('due', hasValue(t, 'due')) ? field('Due', inlineField(t, 'due'), 'due') : null,
      show('done_when', hasValue(t, 'done_when')) ? field('Done when', inlineField(t, 'done_when'), 'done-when') : null,
      costValue(t) ? field('Time · cost', costValue(t), 'cost') : null, addonPropertyRows(t),
      Array.isArray(t.keys) && t.keys.length ? field('Keys', keysField(t), 'keys') : null,
      show('priority', prioritySet(t)) ? field('Priority', priorityField(t), 'priority') : null,
      show('model', !!modelChoice(t)) ? field('Helper strength', modelField(t), 'model') : null,
      show('kind', !!t.kind?.name) ? field('Kind', kindField(t), 'kind') : null),
    propertiesAddMenu(t, parent),
    linksCard(t),
    copyLine(t));
}
// ORCH-3022: the keys kept for this ticket (Keep it as a key on New ticket), names only. Remove takes a key away from
// this ticket (its helper can no longer use it; the key itself stays stored); the toast's Undo keeps it again.
function keysField(t) {
  // ORCH-3417: whether the helper got it yet, from the run record (every use is in Activity)
  const used = name => { const at = t.key_uses && t.key_uses[name]; return typeof at === 'string' && at ? 'Used ' + localStamp(at) : 'Not used yet'; };
  const row = name => h('div', {className:'row', 'data-key':'key-' + name + '-' + t.id},
    h('span', {className:'chip outline'}, name), h('span', {className:'meta', 'data-key':'key-used-' + name + '-' + t.id}, used(name)), h('span', {className:'grow'}),
    snapshot ? null : ticketButton('Remove', 'ghost xs', () => keyRemove(t, name), {'aria-label':'Remove the key ' + name, 'data-key':'key-remove-' + name + '-' + t.id}));
  return h('div', {className:'stack-sm', 'data-key':'keys-' + t.id}, ...t.keys.map(row),
    h('p', {className:'meta'}, (t.keys.length === 1 ? 'This ticket’s helper can use it' : 'This ticket’s helper can use them') + '; every use is listed in Activity.'));
}
async function keyRemove(t, name) {
  const done = await act('ticket.key', {ticket:t.id, name});
  if (!done.ok) { window.orch.toast(done.text, 'error'); return; }
  window.orch.toast('Key ' + name + ' removed from this ticket', 'ok', async () => {
    const back = await act('ticket.key', {ticket:t.id, name, keep:true});
    if (!back.ok) window.orch.toast(back.text, 'error');
  });
}
// Created and updated (or finished) in one quiet line at the foot of the rail.
function railStamp(t) {
  const finished = t.status === 'done' ? window.DashHelpers.doneAt(t) : null;
  const stamp = [t.created_at ? 'Created ' + localStamp(t.created_at) : '',
    t.status === 'done' ? (finished ? 'finished ' + localStamp(finished) : '') : (t.updated_at ? 'updated ' + localStamp(t.updated_at) : '')].filter(Boolean).join(' · ');
  return stamp ? h('p', {className:'meta', 'data-key':'ticket-stamp-' + t.id}, stamp) : null;
}
// The one place every empty property and every unused add-on comes back (draft E's "+ Add").
function propertiesAddMenu(t, parent) {
  if (snapshot) return null;
  const item = (key, label) => ticketButton(label, 'menu-item', e => propAdd(t, key, e?.currentTarget), {role:'menuitem', 'data-key':'prop-add-' + key + '-' + t.id});
  const props = [
    [!parent, 'partOf', 'Part of'], [!hasValue(t, 'owner'), 'owner', 'Owner'], [!hasValue(t, 'due'), 'due', 'Due'],
    [!hasValue(t, 'done_when'), 'done_when', 'Done when'], [!t.release, 'release', 'Mark as a release'],
    [!prioritySet(t), 'priority', 'Priority'], [!modelChoice(t), 'model', 'Helper strength'], [!t.kind?.name, 'kind', 'Kind'], [!referenceRows(t).length, 'links', 'Link']]
    .filter(([missing, key]) => missing && !adding(t, key)).map(([, key, label]) => item(key, label));
  const fromAddons = addons().filter(a => addonEditable(a) && !addonUsed(t, a) && !adding(t, 'addon:' + a.name))
    .map(a => item('addon:' + a.name, clean(a.ticket_fields.section) || addonLabel(a)));
  if (repeatsAddon() && !repeatsSet(t)) fromAddons.push(item('repeat', 'Repeat…'));
  if (!props.length && !fromAddons.length) return null;
  return h('details', {className:'menu menu-layer props-add', 'data-key':'props-add-' + t.id},
    h('summary', {className:'btn ghost xs', 'aria-label':'Add a property'}, iconEl('plus'), 'Add'),
    h('div', {className:'menu-pop menu-pop-wide', role:'menu'}, props.length ? [h('p', {className:'eyebrow'}, 'Properties'), h('div', {className:'grid-2'}, props)] : null,
      fromAddons.length ? [h('p', {className:'eyebrow'}, 'From add-ons'), h('div', {className:'grid-2'}, fromAddons)] : null));
}
// A pick from + Add: Release and Repeat act at once; every other pick shows its row and opens its editor.
async function propAdd(t, key, trigger) {
  // the + Add menu leaves at once (kit menu-layer, O-08), before the editor opens and takes the keyboard
  const menu = trigger?.closest('details');
  if (menu) { menu.removeAttribute('open'); menu._uiLayerSync?.(); }
  if (key === 'repeat') return repeatsDialog(t.id, repeatsAddon());
  if (key === 'release') {
    const result = await act('ticket.edit', {ticket:t.id, release:true, if_revision:(ticketOf(t.id) || t).revision});
    if (!result.ok) window.orch.toast(changeError(result), 'error');
    return;
  }
  if (!propsAdding.has(t.id)) propsAdding.set(t.id, new Set());
  propsAdding.get(t.id).add(key);
  render();
  const rail = document.getElementById('ticket-rail-' + t.id) || document;
  const at = key === 'links' ? '[data-action="link-add"]' : key.startsWith('addon:') ? '[data-action="field"][data-addon="' + CSS.escape(key.slice(6)) + '"]'
    : key === 'partOf' ? 'select[aria-label="Part of"]' : key === 'model' ? 'select[aria-label="Helper strength"]' : key === 'priority' ? 'select[aria-label="Priority"]' : key === 'kind' ? 'select[aria-label="Kind"]' : '[data-action="inline"][data-field="' + key + '"]';
  const target = rail.querySelector(at);
  if (target?.tagName === 'SELECT') propChoiceOpen(t, key, target); else target?.click();
}
// How many filled things the rail holds besides owner and due (those stay in the line under the title when narrow).
function railCount(t, parent) {
  const used = addons().filter(a => a.ticket_fields && addonUsed(t, a)).length;
  return [!!parent, !!t.release, hasValue(t, 'done_when'), !!costValue(t), !!modelChoice(t), referenceRows(t).length > 0].filter(Boolean).length + addonPropertyRows(t).length + used;
}
const railOpen = {id:null, trigger:null, keys:false};
const railNarrow = () => !window.matchMedia || window.matchMedia('(max-width:1099px)').matches;
function railToggle(t, open, trigger) {
  if (open && !railOpen.keys) {
    railOpen.keys = true;
    document.addEventListener('keydown', railKeys);
    // wider than the sheet needs: the rail is back in the page, so the sheet closes without moving the keyboard
    window.matchMedia?.('(min-width:1100px)').addEventListener?.('change', e => { if (e.matches && railOpen.id) { railOpen.id = null; render(); } });
  }
  railOpen.id = open ? t.id : null;
  if (open) railOpen.trigger = trigger?.dataset?.key || null;
  render();
  const back = open ? document.querySelector('[data-key="props-close-' + t.id + '"]') : railOpen.trigger && document.querySelector('[data-key="' + CSS.escape(railOpen.trigger) + '"]');
  back?.focus();
}
// While the sheet is open: Esc closes it (the keyboard goes back to Properties) and Tab stays inside it.
function railKeys(e) {
  const rail = railOpen.id && railNarrow() ? document.getElementById('ticket-rail-' + railOpen.id) : null;
  if (!rail) return;
  if (e.key === 'Escape') { e.preventDefault(); railToggle({id:railOpen.id}, false); return; }
  if (e.key !== 'Tab') return;
  const stops = [...rail.querySelectorAll('button, select, input, textarea, summary, a[href], [tabindex="0"]')].filter(n => !n.disabled && n.offsetParent !== null);
  if (!stops.length) return;
  const first = stops[0], last = stops[stops.length - 1], at = document.activeElement;
  if (e.shiftKey ? at === first || !rail.contains(at) : at === last || !rail.contains(at)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
}
// A click beside the open sheet closes it (narrow screens only).
function railScrim(t) {
  const scrim = h('div', {className:'rail-scrim narrow-only', 'aria-hidden':'true', 'data-key':'rail-scrim-' + t.id});
  scrim.onclick = () => railToggle(t, false);
  return scrim;
}
// Narrow screens only: the owner / due line under the title (Properties itself opens from Actions, ORCH-2155).
function railFacts(t) {
  const parts = [hasValue(t, 'owner') ? 'Owner ' + window.DashHelpers.ownerName(t.owner, state) : '', hasValue(t, 'due') ? 'Due ' + dueText(t) : ''].filter(Boolean);
  return parts.length ? h('p', {className:'t-meta narrow-only', 'data-key':'rail-facts-' + t.id}, parts.join(' · ')) : null;
}

// A ticket made outside this page (command line, a helper) may not be in the state we hold yet: read the workspace
// fresh, a few times for about 5 s, before saying it is gone.
const ticketLookups = new Map();
let ticketLookupWait = 1000, ticketLookupLimit = 5000;
async function lookupTicket(id, entry) {
  // a finished ticket is not in the live state (ORCH-522): read it alone first
  if (!fullMissing.has(String(id)) && await loadFullTicket(id) && ticketOf(id)) { ticketLookups.delete(id); return; }
  if (brokenTickets.get(String(id))?.sure) { entry.gone = true; render(); return; }  // ORCH-5108: known at once, no waiting
  const stop = Date.now() + ticketLookupLimit;
  for (;;) {
    try {
      const res = await fetch('/api/state?fresh=1', {cache:'no-store'});
      // ORCH-3709: the sign-in ended: the sign-in notice says so (session.js); never poll on, never "ticket gone".
      // Forgotten, so the next look after the sign-in starts again.
      if (res.status === 401 || res.status === 403) { ticketLookups.delete(id); return; }
      if (res.ok) { mutation++; accept(await res.json()); if (ticketOf(id)) { ticketLookups.delete(id); return; } }
    } catch (_) { /* Try again until the time is up. */ }
    if (Date.now() >= stop) break;
    await new Promise(done => setTimeout(done, ticketLookupWait));
  }
  entry.gone = true;
  render();
}
function missingTicket(id) {
  if (snapshot || !id) return ticketNotFound();
  let entry = ticketLookups.get(id);
  if (!entry) { entry = {gone:false}; ticketLookups.set(id, entry); lookupTicket(id, entry); }
  return entry.gone ? ticketNotFound(brokenTickets.get(String(id))) : skeletonFor('ticket');
}
// ORCH-742 (look B): What I found, folded into one line under What was asked (what Prepare read, ORCH-740). The sources
// it could not open stay in sight below the fold (same box), each with one action: attach it in Add to this ticket.
// Written by a helper: shown as text, links only when they are web addresses.
function ticketFound(t) {
  const f = t && t.found;
  if (!f || typeof f !== 'object') return null;
  const all = array(f.sources).filter(s => s && typeof s === 'object' && typeof s.name === 'string' && s.name.trim());
  const read = all.filter(s => s.opened === true), closed = all.filter(s => s.opened !== true);
  const facts = array(f.facts).filter(x => typeof x === 'string' && x.trim());
  if (!all.length && !facts.length) return null;
  const web = s => /^https?:\/\/[^\s]+$/i.test(String(s.link || '').trim()) ? String(s.link).trim() : null;
  const attach = !snapshot && t.status !== 'done';
  const row = (s, i, shut) => h('li', {className:'found-src' + (shut ? ' found-closed' : ''), 'data-key':(shut ? 'found-closed-' : 'found-read-') + i},
    h('b', {}, clean(s.name)),
    shut ? (attach ? ticketFocusTalk(t.id, i) : null)
      : web(s) ? h('a', {className:'btn ghost sm', href:web(s), target:'_blank', rel:'noopener noreferrer'}, 'Open ↗') : null,
    (shut ? s.why : s.lines) ? h('p', {}, clean(shut ? s.why : s.lines)) : null);
  const count = read.length ? read.length + (read.length === 1 ? ' source read' : ' sources read') : 'Nothing could be read';
  const body = [facts.length ? h('ul', {className:'found-facts', 'aria-label':'Key facts'}, facts.map(x => h('li', {}, clean(x)))) : null,
    read.length ? h('ul', {className:'found-sources', 'aria-label':'Sources read'}, read.map((s, i) => row(s, i, false))) : null,
    f.at ? h('p', {className:'meta'}, 'Read ' + time(f.at)) : null];
  return h('section', {className:'card asked found-card', 'data-key':'found-card'},
    h('details', {className:'found-fold', 'data-key':'found'},
      h('summary', {}, h('h2', {}, 'What I found'), h('span', {className:'meta'}, count),
        closed.length ? h('span', {className:'chip warning'}, '! ' + closed.length + ' could not be opened') : null,
        h('span', {className:'found-chev', 'aria-hidden':'true'}, '›')),
      h('div', {className:'found-body'}, body)),
    closed.length ? h('ul', {className:'found-sources found-closed-list', 'aria-label':'Could not open', 'data-key':'found-closed'}, closed.map((s, i) => row(s, i, true))) : null);
}
// "Attach it" on a source that could not be opened: files are added in the ticket's chat (O-07: the Overview has no
// write box of its own any more).
function ticketFocusTalk(tid, i) {
  return typeof tcHash === 'function' ? h('a', {className:'btn outline sm', href:tcHash(tid), 'data-key':'found-attach-' + i}, 'Attach it') : null;
}
// ORCH-2155 (owner chose draft A "Bar + one Actions menu", 25 Nov): one header in every state, on one left edge. A line
// above the title (key, kind, the state word that opens Move to), the title, one sentence, then one bar on one grid:
// Open in Live first, the state's own action (Continue, Stop, Reopen, Answer, Mark Done), Ticket chat, and one Actions
// menu that holds every other ticket action (Move to, Copy link, Make a copy, Add a sub-ticket, Repeat…). No "⋯".
function ticketStrip(t, run, fresh, planQ, menu, tabs, selected) {
  const m = ticketStripModel(t, run, fresh), main = [], kidsDone = !questions(t).length && !run?.running ? ticketKidsAllDone(t) : null;
  if (kidsDone) { m.sentence = (kidsDone.length === 1 ? 'Its sub-ticket is done.' : 'All ' + kidsDone.length + ' sub-tickets are done.') + ' Mark it Done when nothing else is left.'; delete m.prepare; delete m.signin; }
  const quiet = t.quiet_since ? window.DashHelpers.quietWords(t.quiet_since, now()) : '';  // G2
  if (quiet) m.sentence = (/^(Updated |No helper is working on it)/.test(m.sentence || '') || !m.sentence ? '' : m.sentence + ' ') + quiet + '.';  // one line: Quiet since replaces Updated (and the no-helper line, ORCH-415)
  if (ticketHelperLive(t, run)) return ticketWorkingStrip(t, run, m, quiet, menu, tabs);
  // ORCH-4886: a start greyed by the sign-in says so with its Sign in; the line under the title does not say it again
  let cost = null, signInSaid = false;
  if (!snapshot) {
    // Reopen puts it back in To do (ORCH-235): Working is only shown while a helper runs
    // ORCH-2140: Looks good / Send back sit under the Result card (W4) and a question is answered in its card (W3),
    // never a second time up here
    // ORCH-3735: a Won't do ticket is closed too: Reopen, never a start or a paid-time line
    const closed = t.status === 'done' || t.status === 'dropped';
    if (closed) main.push(ticketButton('Reopen', 'outline sm', () => moveTicket(t.id, 'ready'), {'data-key':'ticket-reopen'}));
    else if (kidsDone) main.push(ticketButton('Mark Done', 'primary sm', () => moveTicket(t.id, 'done'), {'data-key':'ticket-kids-done'}));
    // ORCH-255: a start is on the page in every state while no helper runs. ORCH-475: it is the one Start button (pages/start.js):
    // Continue when an earlier session can be reopened, else Start helper; the caret opens the Start choice. Never filled (ORCH-415).
    // Its cost is a line under the title; next to Reopen or Mark Done it is the plain Start button.
    // While Prepare runs (ORCH-742) Start still shows: the prepare run is not the work.
    // ORCH-2140 W2: with no helper tool set up, the Two ways card below replaces a Start that cannot work; a result to
    // review goes on with Send back (W4), not with a second start
    // ORCH-2388: with no helper tool no Start is drawn in any state (it was a greyed, squeezed button with its reason
    // beside it); where the Two ways card does not show (a question is open, the ticket is not new) the bar offers
    // the way out instead: Set up a helper
    // ORCH-3735: a closed ticket (Done, Won't do) offers Reopen only; a start there would only reopen it with a cost
    if ((!run?.running || ticketPreparing(t)) && run?.state !== 'maybe-stale' && t.status !== 'review' && !closed) {
      if (ticketNoHelperTool()) { if (!settingsFileProblem() && !ticketTwoWaysShown(t, fresh)) main.push(h('a', {className:'btn outline sm', href:'#settings/helper', 'data-key':'ticket-setup-helper'}, 'Set up a helper')); }
      else {
        // ORCH-3735 (UX audit 10 Dec): the one filled button is the next step. With no helper on the ticket, no open
        // question and a helper that can start, that is the start (its cost line stays right under the title). No cost
        // line under a start that cannot be pressed (ORCH-4802).
        const plain = main.length > 0, next = !plain && !questions(t).length && !window.DashHelpers.helperStartReason?.(state?.logins);
        const start = ticketStartPick(t, next);
        if (start) { main.push(start); signInSaid = m.signin === true && !quiet && !!window.DashHelpers.helperStartReason?.(state?.logins); if (next) cost = ticketStartCost(t); }
      }
    }
  }
  const icon = window.UI?.statusIcon ? window.UI.statusIcon(m.pill) : null;
  const pill = m.helper && window.UI?.helperPill ? stripHelperPill(m.helper) : ticketStatePill(t, m, icon);
  const head = [window.DashHelpers.keyTag(t, h), window.DashHelpers.kindTag(t, h), pill].flat().filter(x => x && typeof x !== 'string')
    .flatMap((x, i) => i ? [h('span', {'aria-hidden':'true'}, '·'), x] : [x]);  // 'ORCH-7 · Epic · To do'
  return h('section', {className:'strip strip-plain ticket-strip', 'data-key':'ticket-strip-' + t.id},
    h('div', {className:'strip-h'},
      h('div', {className:'grow ticket-strip-text'}, ticketBack(),
        h('div', {className:'t-meta strip-kicker', 'data-key':'ticket-state-line'}, head),
        h('h1', {className:'t-title title-clamp', tabindex:'-1'}, inlineField(t, 'title')),
        signInSaid ? null : h('p', {className:'t-meta', 'data-key':'ticket-sentence'}, ticketTurnSentence(t, m)), ticketSpaceLine(t), cost, railFacts(t),
        ticketBar(t, run, main, menu), ticketResultFirst(t) ? null : ticketDropPlace(t))),
    tabs);
}
// ORCH-4500 (owner, 18 Dec: C's line, F's place on New ticket): a ticket orch just put in a space by itself says so
// once under its title, with Undo. Undo takes it out of the space (it stays on Tickets); leaving the page ends the line.
function ticketSpaceLine(t) {
  const a = typeof ticketSpaceAdded === 'object' ? ticketSpaceAdded : null;
  if (!a || snapshot) return null;
  if (a.id !== t.id) { ticketSpaceAdded = null; return null; }
  a.seen = a.seen || (location.hash || '').split('?')[0];
  if (a.state === 'undone') return h('p', {className:'t-meta', role:'status', 'data-key':'space-added'}, 'Taken out of the space.');
  const undo = h('button', {type:'button', className:'btn outline sm', 'data-key':'space-undo', disabled:a.state === 'busy'}, 'Undo');
  undo.onclick = async () => {
    if (a.state === 'busy') return;
    a.state = 'busy'; undo.disabled = true;
    const result = await act('space.remove', {space:a.space, item:t.id});
    a.state = result.ok ? 'undone' : null;
    if (!result.ok) { undo.disabled = false; window.orch.toast(result.text, 'error'); }
    render();
  };
  return h('p', {className:'t-meta', role:'status', 'data-key':'space-added'}, ...(a.icon ? [h('span', {'aria-hidden':'true'}, a.icon), ' '] : []),
    'Added to the space ', h('a', {href:'#space/' + a.space}, a.name), '. ', undo);
}
if (typeof window === 'object' && window.addEventListener) window.addEventListener('hashchange', () => {
  const a = typeof ticketSpaceAdded === 'object' ? ticketSpaceAdded : null;
  if (a?.seen && (location.hash || '').split('?')[0] !== a.seen) ticketSpaceAdded = null;
});
// ORCH-6585: a replaced ticket leads to the one that replaces it. One that is not in the live list (finished long ago) is
// read once, as the ticket page reads it; until then, or when it cannot be read, the link says "another ticket".
function ticketReplacedBy(t) {
  const ref = String(t.superseded_by), other = ticketOf(ref), at = ticketMovedBy(t, 'dropped')?.at;
  if (!other && !snapshot && !fullMissing.has(ref)) loadFullTicket(ref);
  const words = other ? [window.DashHelpers.ticketKey(other), clean(other.title || '')].filter(Boolean).join(' ') : 'another ticket';
  return ['Replaced by ', !other && snapshot ? words : h('a', {href:href(other?.id || ref), 'data-key':'ticket-replaced-by'}, words), at ? ' · ' + time(at) : ''];
}
// W-028: "Your turn: look at the result." in the header is a link that jumps to Looks good / Send back under the result.
const YOUR_TURN = 'Your turn: look at the result.';
function ticketTurnSentence(t, m) {
  if (t.status === 'dropped' && t.superseded_by) return ticketReplacedBy(t);
  const text = String(m.sentence || ''), at = text.indexOf(YOUR_TURN);
  if (snapshot || t.status !== 'review' || at < 0) return ticketPrepareSentence(m);
  const jump = h('a', {className:'link-quiet', href:href(t.id), 'data-key':'ticket-turn-jump'}, YOUR_TURN);
  jump.onclick = e => {
    e?.preventDefault?.();
    if (ticketSelectedTab(t) !== 'overview') selectTicketTab(t.id, 'overview');
    const actions = document.querySelector('[data-key="review-actions-' + t.id + '"]');
    actions?.scrollIntoView?.({block:'center', behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
    (actions?.querySelector('button:not([disabled])') || actions?.querySelector('button'))?.focus({preventScroll:true});
  };
  return [text.slice(0, at), jump, text.slice(at + YOUR_TURN.length)];
}
// The line above the title: number, kind, state, then what a running helper adds ('ORCH-7 · Epic · Working · Helper · 3 min').
function stripKicker(t, pill, extra, dataKey) {
  const key = window.DashHelpers.ticketKey(t), dot = () => h('span', {'aria-hidden':'true'}, '·');
  const kind = window.DashHelpers.kindTag(t, h)?.[1] || null;  // ORCH-906: 'ORCH-7 · Epic · Working'
  const parts = [key ? h('span', {className:'key'}, key) : null, kind, pill, ...extra].filter(Boolean);
  return h('p', {className:'t-meta strip-kicker', 'data-key':dataKey}, parts.flatMap((x, i) => i ? [dot(), typeof x === 'string' ? h('span', {}, x) : x] : [x]));
}
// One top for every page (D1, ORCH-2282): a ticket is a page inside Tickets, so '← Tickets' sits above its name, on the
// computer and on the phone (the phone had no way back). Not in a shared copy, which has no Tickets page of its own.
const ticketBack = () => !snapshot && window.UI?.pageBack ? window.UI.pageBack({label:'Tickets', href:'#tickets'}) : null;
// ORCH-2140 W2: no helper tool is set up (the dashboard knows the list of tools). Unknown while settings load: false.
// The Two ways card shows on a ticket nobody started that has no open question (the question card comes first).
const ticketTwoWaysShown = (t, fresh) => !snapshot && !!fresh && !questions(t).length && ticketNoHelperTool();
const ticketNoHelperTool = () => !!settingsFileProblem() || Array.isArray(state?.settings?.agents) && !!window.StartChoiceState?.tools && !window.StartChoiceState.tools(state.settings.agents).tools.length;
// ORCH-5110: .orch/config.toml cannot be read. The list of helpers is then empty too, but "No helper is set up yet" would be
// false: the page names the file and the fix. It goes by itself when the file is right again (the watcher reads it).
const settingsFileProblem = () => (!snapshot && state?.settings?.file_problem) || null;
function settingsFileCard() {
  const bad = settingsFileProblem();
  return bad ? h('section', {className:'card next-step', 'data-key':'settings-file-problem'},
    h('h2', {}, 'orch cannot read its settings file'), h('p', {}, clean(bad.text)),
    h('p', {className:'muted'}, clean(bad.fix) + ' Until then no helper can start.')) : null;
}
// ORCH-2140 W2 (owner accepted B): a saved ticket no helper can start yet is no dead end. Two ways: set a helper up
// here once, or paste one line into the AI tool the person already uses.
function ticketTwoWays(t) {
  if (snapshot) return null;
  const line = 'Work on orch ticket ' + (window.DashHelpers.ticketKey(t) || t.id);
  const copy = window.UI?.commandCopy ? window.UI.commandCopy(line, {dataKey:'two-ways-line'}) : h('pre', {className:'code-block'}, line);
  return h('section', {className:'card next-step two-ways', 'data-key':'two-ways-' + t.id},
    h('h2', {}, 'Nobody works on this ticket yet. Two ways to start:'),
    h('div', {className:'grid-2'},
      h('div', {className:'stack'}, h('p', {}, h('strong', {}, 'Let orch start a helper')), h('p', {className:'muted'}, 'Set it up once. After that, Start on a ticket is one click.'),
        h('div', {className:'row'}, h('a', {className:'btn primary sm', href:'#settings/helper', 'data-key':'two-ways-setup'}, 'Set up a helper'))),
      h('div', {className:'stack'}, h('p', {}, h('strong', {}, 'You already work with an AI tool')), h('p', {className:'muted'}, 'Open your AI tool in this workspace’s folder and paste this line:'), copy)));
}
// The state word above the title opens the same Move to list as Actions (a second way in, draft A). Read only in a snapshot.
function ticketStatePill(t, m, icon) {
  const key = 'status-' + t.status + '-' + m.pill;
  if (snapshot) return h('span', {className:'pill status-change ' + m.pill, 'data-key':key}, icon, m.word);
  return h('details', {className:'menu ticket-pill-menu', 'data-key':'ticket-pill-menu-' + t.id},
    h('summary', {className:'pill status-change ' + m.pill, 'data-key':key, 'aria-haspopup':'menu', title:'Move this ticket'}, icon, m.word, iconEl('chevron-down')),
    h('div', {className:'menu-pop', role:'menu', 'aria-label':'Move to'}, h('p', {className:'eyebrow'}, 'Move to'), ticketMoveItems(t, 'pill-move-')));
}
// The cost of the start, one quiet line under the sentence (ORCH-415), read with the start button.
function ticketStartCost(t) {
  const m = modelChoice(t), words = window.DashHelpers.startCostWords(t, m ? MODEL_NAMES[m.name] : '');
  return h('p', {className:'t-meta', 'data-key':'ticket-start-cost', id:'start-cost-' + t.id}, ticketHelperStopped(t) ? 'Press ' + ticketStartWord(t) + ' to go on. ' + words.replace(/^A start uses/, 'This uses') : words);
}
// ORCH-1663 (click-through finding 18): Start helper here opens the session in the live pane, as Watch live does;
// not asked through liveFocusButton: right after the start the ticket has no run yet, so it offered nothing (re-test).
// One start button (owner, ORCH-1466): the cheaper model is picked in the caret's Start choice (Fresh start: Model).
function ticketStartPick(t, next = false) {
  const opts = {started:x => { if (typeof liveFocusOn === 'function' && liveFocusOn() && window.LiveLayer?.open) window.LiveLayer.open(x.id, true); }};
  if (ticketHelperStopped(t)) opts.label = ticketStartWord(t);
  opts.style = next ? 'primary' : 'outline';  // the start's button class: filled when it is the next step (ORCH-3735)
  const host = startHost(t, 'ticket-start', opts);
  host?.querySelector?.('[data-start="main"]')?.setAttribute('aria-describedby', 'start-cost-' + t.id);  // the cost line under the title
  return host;
}
// The bar under the title: equal buttons on one grid (4 across on a computer, 2 per row on a phone). Open in Live comes
// first; it is the filled button only while a helper runs, else there is nothing live to open (ORCH-4802): the filled
// button is then the state's own (the start, the answer on the question card, Close it on the result, Mark Done).
function ticketBar(t, run, main, menu) {
  if (snapshot) return null;
  const live = ticketHelperLive(t, run);
  let first = null;
  if (live) {
    first = typeof liveFocusButton === 'function' ? liveFocusButton(t, true) : null;
    if (first) { first.className = 'btn primary sm'; first.prepend?.(iconEl('target')); }  // the one filled button while a helper runs
  } else if (typeof liveFocusButton === 'function' && liveFocusButton(t)) {
    // owner, ORCH-1466: never a second start; this only opens the ticket's pane in the live layer
    first = ticketButton([iconEl('target'), 'Open in ' + liveLayerName()], 'outline sm', () => window.LiveLayer.open(t.id, true), {'data-key':'ticket-open-layer'});
  }
  const chat = typeof ticketChatButton === 'function' ? ticketChatButton(t) : null;
  const pin = typeof pinnedButton === 'function' ? pinnedButton(t) : null;  // ORCH-6227
  const cells = [first, ...main, chat, pin, menu].filter(Boolean);
  return cells.length ? h('div', {className:'btn-bar ticket-bar', role:'group', 'aria-label':'Ticket actions', 'data-key':'ticket-actions'}, cells) : null;
}
// ORCH-4802: a result waits for the person (in Review, or Done chosen by hand): it comes first on the page.
const ticketResultFirst = t => t.status === 'review' || ticketDoneAsked(t);
// ORCH-4281 (owner picked draft A, 16 Dec): the drop place. A slim box under the ticket's buttons, on every tab and in
// every state (also a working or a closed ticket): a pasted mail, a link, files or a voice note go on the ticket in one
// drop, without Ticket chat. At rest one row (words, Choose files, Record); with something in it, it opens in place.
// Paste or drag anywhere on the page lands in it. Add goes through the Inbox's own way in (inbox.drop with the ticket):
// ONE note with all its files; a long paste is kept whole as a file (FEEDBACK_BOX longText). Whether the helper reads it
// is orch's call (a running helper gets it; nothing starts on a closed ticket), and the line after Add says which.
// The box is mounted once (mounts), so a redraw never empties a half-filled box. Kit: .drop-strip (composer.css).
const DROP_WORDS = 'Drop a mail, a link or a file, or paste';
function ticketDropPlace(t) {
  if (snapshot || !t || !window.UI?.composer || typeof mounts !== 'object') return null;
  return h('section', {className:'drop-strip', 'aria-label':'Add to this ticket', 'data-ticket-drop':t.id, 'data-key':'ticket-drop-' + t.id});
}
function ticketDropDone(line, words, undo, ok = true) {
  const close = h('button', {type:'button', className:'btn ghost icon sm', 'aria-label':'Close', 'data-key':'ticket-drop-close'}, iconEl('x'));
  close.onclick = () => { line.hidden = true; };
  const undoBtn = undo ? h('button', {type:'button', className:'btn sm', 'data-key':'ticket-drop-undo'}, 'Undo') : null;
  if (undoBtn) undoBtn.onclick = async () => { undoBtn.disabled = true; if (!(await undo())) undoBtn.disabled = false; };
  line.replaceChildren(...[ok ? h('span', {className:'drop-strip-ok', 'aria-hidden':'true'}, iconEl('check')) : null, h('p', {className:'grow'}, words), undoBtn, close].filter(Boolean));
  line.removeAttribute('data-state');
  line.hidden = false;
}
function mountTicketDrops(main) {
  for (const [host, m] of mounts) if (m?.ticketDrop && !host.isConnected) { m.destroy(); mounts.delete(host); }
  main.querySelectorAll('[data-ticket-drop]').forEach(host => {
    if (mounts.has(host)) return;
    const tid = host.dataset.ticketDrop;
    const line = h('div', {className:'drop-strip-done', role:'status', 'data-key':'ticket-drop-done'});
    line.hidden = true;
    const box = h('div', {id:'ticket-drop-box-' + tid.replace(/[^A-Za-z0-9_-]/g, '_')});
    const say = h('p', {className:'drop-strip-drop', 'aria-hidden':'true'}, 'Drop to add to this ticket');
    const quiet = h('div', {}); quiet.hidden = true;  // the strip marks a drag itself, not the kit's full-page layer
    host.replaceChildren(line, box, say, quiet);
    let comp = null;
    const undoOf = (batch, message) => async () => {
      const back = await act('inbox.back', {items:[batch]});
      if (!back.ok) { window.orch.toast(back.text || 'It could not be taken back. Try again.', 'error'); return false; }
      await act('inbox.delete', {items:[batch]});  // the Inbox copy goes to the bin (7 days), not back into the list
      line.hidden = true;
      comp?.restore?.(message);
      return true;
    };
    comp = window.UI.composer(box, {...FEEDBACK_BOX, layout:'box', interrupt:false, hint:'', label:'Add to this ticket', draftKey:'drop:' + tid, placeholder:DROP_WORDS,
      attachLabel:'Choose files', sendLabel:'Add to ticket', sendStyle:'outline', dropTarget:quiet, sendingText:'Adding…',
      emptyError:'Paste or write something, or add a file.',
      onSend:async message => {
        const t = ticketOf(tid);
        if (!t) return {ok:false, text:'This ticket is no longer here.'};
        const files = array(message.files).map(f => ({name:f.name, data:String(f.url || '').slice(String(f.url || '').indexOf(',') + 1)}));
        const text = String(message.text || '');
        const r = await act('inbox.drop', {...(text.trim() ? {text} : {}), ...(files.length ? {files} : {}), ticket:tid});
        if (!r.ok) return {ok:false, text:r.text || 'It was not added. Try again.'};
        if (typeof artifactData !== 'undefined') artifactData.delete(tid);  // the Files tab counts the new files on the next draw
        const d = r.state?.drop_result || {}, title = clean(t.title || '');
        if (d.kept_in_inbox || !d.put) {
          ticketDropDone(line, 'Kept in the Inbox: it could not be put on this ticket. Put it there from the Inbox.', null, false);
          line.setAttribute('data-state', 'kept');
          return {ok:true, text:''};
        }
        const after = d.helper ? 'The helper reads it.' : t.status === 'done' ? 'The ticket stays closed.' : 'Not sent to the helper.';
        const missed = array(d.failed).length ? ' Not added: ' + array(d.failed).map(clean).join('; ') + (/[.!?]$/.test(clean(array(d.failed).slice(-1)[0])) ? '' : '.') : '';
        // Undo only while nothing read it: a helper that got it keeps it
        ticketDropDone(line, 'Added to ' + title + '. ' + after + missed, !d.helper && d.batch ? undoOf(d.batch, message) : null, !missed);
        if (missed) line.setAttribute('data-state', 'kept');
        return {ok:true, text:''};
      }});
    const field = comp.field;
    const addText = words => { field.value = (field.value.trim() ? field.value.replace(/\s+$/, '') + '\n\n' : '') + words; field.dispatchEvent(new Event('input', {bubbles:true})); };
    mounts.set(host, {ticketDrop:true, comp, addText, update() {}, destroy() { comp.destroy?.(); }});
  });
}
// Paste and drag anywhere on a ticket page go to its drop place: not into another field, not a drag that started on
// the page (moving a task), not a drop another box took first (Keep working has its own).
const ticketDropHost = () => route?.().kind === 'ticket' ? document.querySelector('[data-ticket-drop]') : null;
let ticketDropInside = false;
const ticketDropOurs = e => {
  if (snapshot || ticketDropInside) return null;
  const host = ticketDropHost(), types = [...(e.dataTransfer?.types || [])];
  // a field or another box under the pointer takes its own drop (Ticket chat, Keep working, the title being edited)
  const at = e.target?.closest?.('textarea, input, select, [contenteditable], .attachment-composer');
  if (at && !(host && host.contains(at))) return null;
  return host && mounts.get(host) && types.some(x => x === 'Files' || x === 'text/uri-list' || x === 'text/plain') ? host : null;
};
if (typeof document === 'object' && typeof document.addEventListener === 'function') {
document.addEventListener('dragstart', () => { ticketDropInside = true; });
document.addEventListener('dragend', () => { ticketDropInside = false; });
document.addEventListener('dragenter', e => {
  const host = ticketDropOurs(e);
  if (!host) { ticketDropHost()?.removeAttribute('data-drag'); return; }  // over a field or another box: not marked
  e.preventDefault(); host.setAttribute('data-drag', '');
});
document.addEventListener('dragover', e => { if (ticketDropOurs(e)) e.preventDefault(); });
document.addEventListener('dragleave', e => {  // only when the drag leaves the window (as the Inbox page does)
  if (e.relatedTarget && document.documentElement.contains(e.relatedTarget)) return;
  ticketDropHost()?.removeAttribute('data-drag');
});
document.addEventListener('drop', e => {
  const host = ticketDropOurs(e);
  if (!host) return;
  host.removeAttribute('data-drag');
  if (e.defaultPrevented) return;
  e.preventDefault();
  const m = mounts.get(host);
  if (e.dataTransfer.files.length) m.comp.add(e.dataTransfer.files);
  else { const words = e.dataTransfer.getData('text/uri-list') || e.dataTransfer.getData('text/plain'); if (words) m.addText(words); }
  host.scrollIntoView?.({block:'nearest'});
});
document.addEventListener('paste', e => {
  if (snapshot || e.target?.closest?.('textarea, input, select, [contenteditable]')) return;
  const host = ticketDropHost(), m = host && mounts.get(host);
  if (!m) return;
  const pasted = window.UI?.pastedFiles ? window.UI.pastedFiles(e) : [], words = e.clipboardData?.getData('text/plain') || '';
  if (!pasted.length && !words) return;
  e.preventDefault();
  if (pasted.length) m.comp.add(pasted); else m.addText(words);
  host.scrollIntoView?.({block:'nearest'});
});
}
// ORCH-70 (owner 16 Nov, as drawn): while a helper runs the line above the title holds key, the ORCH-61 state word,
// the helper and minutes. The bar: Watch live, Stop, Ticket chat, Actions. No helper bar and no Live session card.
const ticketHelperLive = (t, run) => !snapshot && window.DashHelpers.helperAlive(t, run) && run?.claim?.mode !== 'oneshot' && !questions(t).length && !ticketPreparing(t);
function ticketWorkingStrip(t, run, m, quiet, menu, tabs) {
  const helper = window.DashHelpers.helperState(run, t) || {state:'working', word:'Working', detail:''};
  const agent = window.DashHelpers.agentLine(t, run, Date.now(), null, state.settings).agent;
  const minutes = window.DashHelpers.ageWords(run?.age_seconds);  // '18 h', not '1107 min' (ORCH-1836)
  const pill = window.UI?.helperPill ? stripHelperPill(helper) : h('span', {className:'pill working', 'data-key':'status-helper-' + helper.state}, helper.word);
  const kicker = stripKicker(t, pill, [agent ? name(agent) : null, minutes], 'ticket-kicker');
  // a helper that is not plain working (idle, stuck, waits) still says why in one quiet line; so does "Quiet since"
  // a wait for an OK says only that (ORCH-2314): the command is on the OK card in Live, not cut off here
  const why = helper.state !== 'working' && helper.detail ? clean(window.UI?.helperWhy ? window.UI.helperWhy(helper.detail) : helper.detail) + '.' : '';
  const sentence = [why, quiet ? quiet + '.' : ''].filter(Boolean).join(' ');
  const idle = ['idle', 'stuck'].includes(helper.state);
  const stop = ticketButton([iconEl('stop'), idle ? 'Stop idle helper' : 'Stop'], 'outline sm', () => act('run.stop', {ticket:t.id}), {'data-key':'ticket-stop'});
  return h('section', {className:'strip strip-plain ticket-strip', 'data-key':'ticket-strip-' + t.id},
    h('div', {className:'strip-h'},
      h('div', {className:'grow ticket-strip-text'}, ticketBack(), kicker, h('h1', {className:'t-title', tabindex:'-1'}, inlineField(t, 'title')),
        sentence ? h('p', {className:'t-meta', 'data-key':'ticket-sentence'}, sentence) : null, railFacts(t),
        ticketBar(t, run, [stop], menu), ticketResultFirst(t) ? null : ticketDropPlace(t))),
    tabs);
}
// "For developers", last in Actions while a helper runs: the two terminal commands (Watch is read only, Take over types).
function ticketHelperMenuItems(t, run) {
  if (!ticketHelperLive(t, run) || run?.claim?.mode === 'oneshot') return null;
  const ref = typeof t.key === 'string' && t.key ? t.key : t.id;
  const copy = (label, command, k) => ticketMenuItem('copy', label, async () => {
    try { await navigator.clipboard.writeText(command); window.orch.toast('Copied', 'ok'); }
    catch (_) { window.orch.toast('Could not copy. Select the text and copy it.', 'error'); }
  }, 'live-copy-' + k, {title:command});
  return h('div', {className:'ticket-actions-dev', role:'group', 'aria-label':'For developers'}, h('p', {className:'eyebrow'}, 'For developers'),
    copy('Copy watch command', 'orch run attach ' + ref + ' --watch', 'watch'), copy('Copy take-over command', 'orch run attach ' + ref, 'take'));
}
// One row of a ticket menu: icon, words left aligned; the click closes the menu first.
function ticketMenuItem(icon, label, click, key, attrs = {}, after = null) {
  const node = h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-key':key, ...attrs}, iconEl(icon), h('span', {className:'grow'}, label), after);
  node.onclick = e => { e?.currentTarget?.closest?.('details')?.removeAttribute('open'); return click(e); };
  return node;
}
// ORCH-248: "Show me the plan first" stays visible on the ticket after it was made (the plan card only shows while the plan waits).
// ORCH-4061 (owner picked variant C of draft ORCH-4055): a ticket that starts after another one. The waiting ticket says
// after which and when, with Start now and Remove the wait (both a ticket.patch on the revision shown, so a wake by
// the watcher meanwhile is never undone); the other ticket says what starts next. A dropped other ticket asks its one
// question (the core's Start anyway / Drop it too) in the question card above. Styles: kit .wait-card.
const START_WHEN_WORDS = {review:'is in Review', done:'is Done'};
const startWhenEvent = w => START_WHEN_WORDS[w?.on] || 'is in Review or Done';
const startWhenSame = (o, ref) => !!o && typeof ref === 'string' && ref !== '' && (o.id === ref || String(o.key || '').toLowerCase() === ref.toLowerCase());
function startWhenLink(o, ref) {
  return o ? h('a', {href:href(o.id)}, (o.key || o.id) + ' · ' + clean(o.title || '')) : h('span', {}, /^t_[a-z0-9]+$/.test(String(ref)) ? 'another ticket' : clean(ref));
}
function ticketStartWhenCard(t) {
  const w = t.waiting_on || {};
  // ORCH-5105: nothing here starts a waiting ticket by itself: say that it waits, then that it can start now
  const byHand = typeof state !== 'undefined' && state?.starts_waits === false, manual = byHand && !w.workspace;  // another workspace's ticket starts it on arrival
  let waits = null;  // a ticket in a chain both waits and has one waiting on it: both cards
  if (t.status === 'waiting' && (w.kind === 'ticket' || (manual && w.kind === 'pr')) && w.ref && !questions(t).length) {
    // the helper that will start: the one the ticket was made for (owner agent:x), else the workspace's default
    const settings = typeof state !== 'undefined' ? state?.settings : null, owner = /^agent:(.+)$/.exec(t.owner || '');
    const who = window.DashHelpers.agentLabel(settings, owner ? {agent:owner[1]} : {});
    const other = ticketsAndDropped().find(o => startWhenSame(o, w.ref)), word = startWhenEvent(w);
    const pr = w.kind === 'pr' ? window.DashHelpers.prOf(t, w.ref) : null;
    const over = w.kind === 'pr' ? ['merged', 'closed'].includes(pr?.status)
      : !!other && (w.on === 'done' ? other.status === 'done' : ['review', 'done', ...(w.on ? [] : ['dropped'])].includes(other.status));
    // ORCH-5104: the word of that ticket's own chip: one that only waits is Waiting, never Needs you
    const now = w.kind === 'pr' ? 'The pull request is ' + (pr?.status || 'open') + ' now.' : other ? (other.key || other.id) + ' is ' + statusWord(other) + ' now.' : 'That ticket is not found here.';
    const clear = async (start) => {
      const r = await act('ticket.patch', {ticket:t.id, data:{status:'ready'}, if_revision:t.revision});
      if (!r?.ok) return;
      if (!start) { window.orch.toast('The wait is removed. The ticket is in To do.', 'ok'); return; }
      const run = await act('run.start', {ticket:t.id}, {quiet:true});
      if (!run?.ok) window.orch.toast('The wait is removed, but the helper did not start: ' + (run?.text || 'try Start helper') + '.', 'error');
    };
    const thing = w.kind === 'pr' ? /^https:\/\//.test(w.ref) ? h('a', {href:w.ref, target:'_blank', rel:'noopener'}, 'the pull request') : 'the pull request' : startWhenLink(other, w.ref);
    waits = h('section', {className:'wait-card', 'aria-label':manual ? 'Waiting' : 'Starts by itself', 'data-key':'start-when-' + t.id},
      manual ? h('p', {}, ...(over ? ['This ticket can start now.'] : w.kind === 'ticket' && other?.status === 'dropped' ? [startWhenLink(other), ' was dropped. Start this ticket anyway, or remove the wait.'] : ['This ticket waits until ', thing, ' ' + (w.kind === 'pr' ? 'is merged' : word) + '. Then press Start now.']))
      : other?.status === 'dropped' ? h('p', {}, startWhenLink(other), ' was dropped. Start this ticket anyway, or remove the wait.')
      : h('p', {}, (who === 'Helper' ? 'The helper' : who) + ' starts by itself when ', startWhenLink(other, w.ref), ' ' + word + '. It gets that ticket’s summary and results.'),
      h('p', {className:'meta'}, now),
      h('div', {className:'actions'},
        ticketButton('Start now', 'sm outline', () => clear(true), {'data-action':'start-when-now'}),
        ticketButton('Remove the wait', 'sm ghost', () => clear(false), {'data-action':'start-when-remove'})));
  }
  if (['done', 'dropped'].includes(t.status)) return waits;
  // ORCH-5470: a wait on another workspace's ticket with the same key is not a wait on this one
  // ORCH-5705: any of its waits, not only the one shown as waiting_on
  const onThis = o => window.DashHelpers.waitsOf(o).find(w => w.kind === 'ticket' && !w.workspace && startWhenSame(t, w.ref));
  const next = tickets().filter(o => o && onThis(o));
  if (!next.length) return waits;
  const words = [...new Set(next.map(o => startWhenEvent(onThis(o)).replace(/^is /, '')))].join(' or ');
  const links = next.flatMap((o, i) => [i ? ', ' : null, startWhenLink(o)]);
  const nextCard = h('section', {className:'wait-card next', 'aria-label':'Next', 'data-key':'start-when-next-' + t.id},
    h('p', {}, 'Next: ', ...links, (byHand ? (next.length > 1 ? ' wait' : ' waits') + ' until this is ' : (next.length > 1 ? ' start' : ' starts') + ' when this is ') + words + '.'));
  return waits ? [waits, nextCard] : nextCard;
}
// ORCH-5470: the wait is on a ticket of another workspace (waiting_on.workspace, ORCH-4062). That ticket is not here:
// a ticket here with the same key is a different one, so nothing is looked up, linked or said about its status, and
// "not found here" would be wrong too. Only its title and status ever come over (contracts/relay-api.md, Watching a
// ticket of another workspace), so no summary is promised. Same card, same two buttons as ticketStartWhenCard.
function ticketStartWhenAwayCard(t) {
  const w = t.waiting_on || {}, next = ticketStartWhenCard({...t, waiting_on:null});  // what waits on this one, as ever
  if (t.status !== 'waiting' || w.kind !== 'ticket' || !w.ref || questions(t).length) return next;
  const settings = typeof state !== 'undefined' ? state?.settings : null, owner = /^agent:(.+)$/.exec(t.owner || '');
  const who = window.DashHelpers.agentLabel(settings, owner ? {agent:owner[1]} : {});
  const away = clean(t.wait_workspace || '');
  const clear = async (start) => {
    const r = await act('ticket.patch', {ticket:t.id, data:{status:'ready'}, if_revision:t.revision});
    if (!r?.ok) return;
    if (!start) { window.orch.toast('The wait is removed. The ticket is in To do.', 'ok'); return; }
    const run = await act('run.start', {ticket:t.id}, {quiet:true});
    if (!run?.ok) window.orch.toast('The wait is removed, but the helper did not start: ' + (run?.text || 'try Start helper') + '.', 'error');
  };
  const waits = h('section', {className:'wait-card', 'aria-label':'Starts by itself', 'data-key':'start-when-' + t.id},
    h('p', {}, (who === 'Helper' ? 'The helper' : who) + ' starts by itself when ' + clean(window.DashHelpers.waitOf(t)) + ' ' + startWhenEvent(w) + '. It gets that ticket’s title and status.'),
    h('p', {className:'meta'}, 'That ticket is in ' + (away || 'another workspace') + ', not in this one. ' + (away || 'The other workspace') + ' tells this workspace only when its person allowed it.'),
    h('div', {className:'actions'},
      ticketButton('Start now', 'sm outline', () => clear(true), {'data-action':'start-when-now'}),
      ticketButton('Remove the wait', 'sm ghost', () => clear(false), {'data-action':'start-when-remove'})));
  return next ? [waits, ...[next].flat()] : waits;
}
function ticketPlanFirstLine(t, planShown) {
  if (!t.plan_first || planShown || ['done', 'dropped'].includes(t.status)) return null;
  const planned = array(t.questions).some(q => String(q.text || '').startsWith('Plan ready') && q.answer != null);
  return h('p', {className:'meta ticket-plan-first', 'data-key':'plan-first-' + t.id}, planned ? 'You asked to see the plan first. You said yes to it.' : 'You asked to see the plan first. The helper waits for your OK before work starts.');
}
// W-029 (owner accepted, 28 Nov): Done from the Actions menu and from the state word go the same way as the command
// line: with "I review the result" on and a result nobody accepted yet, the person sees the result with Looks good
// first. No extra confirm step: the Result card shows on the Overview and Looks good is the one click that finishes.
// With the switch off, or with nothing to look at, Done moves the ticket at once (as before).
const doneAsked = new Set();
const ticketResultOpen = t => t.human_review !== false && !['done', 'dropped'].includes(t.status)
  && (t.status === 'review' || !!t.summary || resultFiles(t).length > 0 || array(t.checklist).some(c => c.done && !c.wont_do));
const ticketDoneAsked = t => !snapshot && doneAsked.has(t.id) && ticketResultOpen(t);
function ticketDoneClick(t) {
  if (!ticketResultOpen(t)) return moveToLane(t.id, 'done');
  doneAsked.add(t.id);
  selectTicketTab(t.id, 'overview');
  const card = typeof document === 'object' ? document.querySelector?.('[data-key="review-card-' + t.id + '"]') : null;
  card?.scrollIntoView?.({block:'nearest'});
  (card?.querySelector('[data-key^="ticket-button-Accept"]:not([disabled])') || card?.querySelector('button'))?.focus({preventScroll:true});
}
// ORCH-235: the ticket page offers the same places as the board and the list (Waiting asks for a date and a reason,
// Superseded for the ticket that replaces it, so both end in "…"). The lane it is in now is ticked (draft A).
function ticketMoveItems(t, prefix = 'ticket-move-') {
  const here = window.DashHelpers.laneOf(t, t.status, questions(t).length > 0);
  const closing = new Set(['done', 'dropped', 'superseded']);
  return ['Open', 'Closing'].map(group => h('div', {role:'group', 'aria-label':group},
    h('p', {className:'eyebrow'}, group),
    MOVE_CHOICES.filter(([lane]) => closing.has(lane) === (group === 'Closing')).map(([lane, label]) => {
      const on = lane === here;
      const hint = on ? 'Current state' : lane === 'blocked' ? 'Asks when and why' : lane === 'superseded' ? 'Asks which ticket replaces it' : '';
      const tone = {active:'working', blocked:'idle', review:'needs', done:'ok', dropped:'idle', superseded:'idle'}[lane] || 'idle';
      const node = h('button', {type:'button', className:'menu-item', role:'menuitemradio', 'aria-checked':String(on), disabled:on ? '' : null, 'data-key':prefix + lane},
        h('span', {className:'dot ' + tone, 'aria-hidden':'true'}),
        h('span', {className:'grow'}, h('span', {}, label), hint ? h('span', {className:'meta'}, ' · ' + hint) : null),
        h('span', {className:'menu-tick', 'aria-hidden':'true'}, on ? iconEl('check') : null));
      // ORCH-5708: the redraw keeps this node and its first handler, so where the ticket is now is read at the click
      // (the lane it had when the page drew it could never be picked again)
      node.onclick = e => {
        const now = ticketOf(t.id) || t;
        if (lane === window.DashHelpers.laneOf(now, now.status, questions(now).length > 0)) return;
        e?.currentTarget?.closest?.('details')?.removeAttribute('open');
        return lane === 'done' ? ticketDoneClick(now) : moveToLane(t.id, lane);
      };
      return node;
    })));
}
// The one Actions menu (draft A): "Move to" and "This ticket" side by side; "For developers" under them while a helper runs.
function ticketActionsMenu(t, run) {
  if (snapshot) return null;
  const all = tickets(), parent = window.DashHelpers.parentOf(all, t), kids = window.DashHelpers.childrenOf(all, t);
  const role = typeof roleOf === 'function' && roleOf(t);
  const n = railCount(t, parent);
  const mine = [
    ticketMenuItem('link', 'Copy link', () => ticketCopyLink(t), 'ticket-copy-link'),
    ticketMenuItem('copy', 'Make a copy', () => ticketMakeCopy(t), 'ticket-make-copy'),
    // a step itself gets no steps of its own, as the Sub-tickets card (ticketParts)
    !role && (!parent || kids.length) ? ticketMenuItem('plus', t.epic || t.release ? 'Add a ticket' : 'Add a sub-ticket', () => ticketAddStep(t), 'ticket-add-sub') : null,
    repeatsAddon() && !role ? ticketMenuItem('refresh', 'Repeat…', () => repeatsDialog(t.id, repeatsAddon()), 'ticket-repeat') : null,
    // small screens: the Properties sheet opens from here, so the bar keeps its four buttons
    // (Esc or Close gives the keyboard back to the Actions button, the item itself is folded away by then)
    ticketMenuItem('cards', 'Properties', e => railToggle(t, railOpen.id !== t.id, e?.currentTarget?.closest?.('details')?.querySelector('summary')), 'props-open-' + t.id,
      {className:'menu-item narrow-only', 'aria-haspopup':'dialog', 'aria-expanded':String(railOpen.id === t.id), 'aria-controls':'ticket-rail-' + t.id}, n ? h('span', {className:'chip'}, String(n)) : null)].filter(Boolean);
  return h('details', {className:'menu menu-layer ticket-actions', 'data-key':'ticket-menu-' + t.id},
    h('summary', {className:'btn outline sm', 'aria-haspopup':'menu', 'data-key':'ticket-actions-' + t.id}, 'Actions', iconEl('chevron-down')),
    h('div', {className:'menu-pop menu-pop-wide ticket-actions-pop', role:'menu', 'aria-label':'Ticket actions'},
      h('div', {className:'grid-2'},
        h('div', {role:'group', 'aria-label':'Move to'}, h('p', {className:'eyebrow'}, 'Move to'), ticketMoveItems(t)),
        h('div', {role:'group', 'aria-label':'This ticket'}, h('p', {className:'eyebrow'}, 'This ticket'), mine)),
      ticketHelperMenuItems(t, run)));
}
// Copy link: the address of this ticket's page, as the browser shows it (works from any computer that signs in).
async function ticketCopyLink(t) {
  const url = new URL(href(t.id), location.href).href;
  try { await navigator.clipboard.writeText(url); window.orch.toast('Link copied', 'ok'); }
  catch (_) { window.orch.toast('Could not copy. Copy the address from the address bar.', 'error'); }
}
// Make a copy: a new ticket in Backlog with the same title (+ "(copy)"), note, Done when, owner, due, Part of and the
// task texts (all open). Questions, files, history and helper sessions stay with the original. Then the copy opens.
async function ticketMakeCopy(t) {
  const src = ticketOf(t.id) || t, parent = window.DashHelpers.parentOf(tickets(), src);
  const args = {title:(clean(src.title) || 'Ticket') .slice(0, 190) + ' (copy)'};
  for (const k of ['note', 'done_when', 'owner']) if (src[k] != null && String(src[k]).trim()) args[k] = String(src[k]);
  if (typeof src.due === 'string' && /^\d{4}-\d\d-\d\d([T ]\d\d:\d\d)?$/.test(src.due)) args.due = src.due.replace('T', ' ');
  if (parent) args.parent = parent.id;
  const made = await act('ticket.new', args);
  if (!made.ok) { window.orch.toast(changeError(made), 'error'); return; }
  const id = made.state?.created?.id;
  if (!id) { window.orch.toast('The copy was made. Find it in Backlog.', 'ok'); return; }
  const failed = [];
  for (const c of array(src.checklist)) {
    const text = String(c?.text || '').trim();
    if (text && !(await act('check.add', {ticket:id, text})).ok) failed.push(text);
  }
  window.orch.toast(failed.length ? 'The copy was made. Not copied: ' + failed.length + (failed.length === 1 ? ' task.' : ' tasks.') : 'Copy made', failed.length ? 'error' : 'ok');
  location.hash = href(id);
}
const ticketLastWhole = new Map();  // ticket id -> the last whole ticket this page drew
function detail(t) {
  if (!t) return missingTicket(route().id);
  // a live row cut short (ORCH-522): read the whole ticket once, the row itself only when that read failed. Meanwhile
  // the last whole copy this page drew stays (a helper that starts turns the row slim): a loading skeleton in its place
  // would take the page away under the person, an open menu and a half-typed edit with it.
  if (t.slim && !snapshot && !fullMissing.has(String(t.id))) {
    loadFullTicket(t.id);
    if (!ticketLastWhole.has(t.id)) return skeletonFor('ticket');
    t = ticketLastWhole.get(t.id);
  } else if (!t.slim && !snapshot) ticketLastWhole.set(t.id, t);
  ticketLookups.delete(t.id);
  if (typeof setupShown === 'function' && setupShown(t)) return setupPage(t);  // ORCH-6421: just made, orch sets it up
  if (typeof pinnedOpened === 'function' && t.pinned === true) setTimeout(() => pinnedOpened(t), 0);  // ORCH-6227: looked at now
  const openQuestions = questions(t).filter(q => !sandboxAsk(t, q)), selected = ticketSelectedTab(t);
  const run = state.runs?.[t.id], sessions = array(t.sessions);
  const parent = window.DashHelpers.parentOf(tickets(), t), children = window.DashHelpers.childrenOf(tickets(), t);
  loadArtifacts(t, selected === 'files');
  loadSubTicketFiles(t, selected === 'files');
  loadRelease(t);
  const fresh = (!sessions.length && !run?.running || !!ticketPrepare(t)) && ['open', 'ready'].includes(t.status) && !(typeof justStarted === 'function' && justStarted(t.id));
  const planQ = t.status !== 'done' && t.plan_first && openQuestions[0] && String(openQuestions[0].text || '').startsWith('Plan ready') ? openQuestions[0] : null;
  const working = !fresh && !planQ && !['done', 'review'].includes(t.status), helperLive = ticketHelperLive(t, run);
  const filled = f => t[f] != null && String(t[f]).trim() !== '';
  const note = snapshot ? (filled('note') ? h('p', {className:'muted preserve-lines reading', 'data-key':'note'}, clean(t.note)) : null) : h('div', {className:'ticket-note reading', 'data-key':'ticket-note'}, inlineField(t, 'note'));
  const menuFor = () => ticketActionsMenu(t, run);
  // ORCH-827: a ticket that runs by itself gets the role page (draft A2): runs, schedule and chat instead of tasks
  if (typeof roleOf === 'function' && roleOf(t)) return roleDetail(t, run, parent, menuFor());
  const menu = menuFor();
  const tabs = ticketTabList(t);
  const panel = (id, label, body) => h('section', {id:'ticket-panel-' + id, role:snapshot ? null : 'tabpanel', 'aria-labelledby':snapshot ? null : 'ticket-tab-' + id, className:'stack ticket-panel', hidden:!snapshot && selected !== id, tabindex:'0'}, snapshot ? h('h2', {}, label) : null, body);
  const request = overviewRequest(t, note, requestFiles(t, allArtifactFiles(t)));
  // W-029: Done was chosen (Actions or the state word) on a result nobody accepted yet: the Result card shows first
  const review = ticketResultFirst(t);
  // O-07 (owner chose A, 28 Nov; this reverses ORCH-777): the Overview is one compact screen. State and whose turn it
  // is (the header), In short, the result files as rows, the tasks as one line, the last three events, and Looks good /
  // Send back under the result. The full history is on Activity, the chat on Ticket chat; the conversation (O-07
  // improved) on its own tab beside Overview.
  const overview = [
    typeof serverSigninNotices === 'function' ? serverSigninNotices(t) : null,
    ticketBringBackRow(t),
    ticketDeclined(t),
    ticketStartRule(t),
    ticketAskedThere(t),
    ticketPreviewServices(t),
    t.status === 'done' ? null : settingsFileCard(),
    fresh && !openQuestions.length && ticketNoHelperTool() && !settingsFileProblem() ? ticketTwoWays(t) : null,
    ticketStopped(t),
    t.status !== 'done' && openQuestions.length ? (planQ ? ticketPlan(t, planQ, children) : ticketQuestion(t, openQuestions[0], true)) : null,
    t.status !== 'done' ? openQuestions.slice(1).map(q => ticketQuestion(t, q)) : null,
    t.waiting_on?.workspace ? ticketStartWhenAwayCard(t) : ticketStartWhenCard(t),
    ticketPlanFirstLine(t, !!planQ),
    ticketReleaseLine(t),
    review ? ticketReviewCard(t) : null,
    ticketRequestCard(t),
    working && !helperLive && !(openQuestions.length && !window.DashHelpers.helperAlive(t, run)) ? agentBar(t) : null, working && !helperLive ? liveSessionStrip(t) : null,
    ticketFound(t),
    review ? null : overviewInShort(t),
    review ? null : overviewResult(t),
    ticketOutcomeCard(t),
    // the helper's browser, small and live (ORCH-1494): right above the tasks line, so it shows without scrolling
    typeof browsePeekHost === 'function' ? browsePeekHost(t.id, 'ticket') : null,
    typeof screenHost === 'function' ? screenHost(t.id) : null,  // the workspace's one browser, watch or control (ORCH-4536)
    ticketProgressBeside(t, review || planQ ? null : overviewTasksLine(t)),
    ticketAllowed(t),
    typeof ticketChosen === 'function' ? ticketChosen(t) : null,  // ORCH-6421
    planQ ? null : ticketParts(t, children),
    addonRows(t), typeof ticketAddonPanels === 'function' ? ticketAddonPanels(t) : null, ticketLinks(t),
    // O-07 improved: the Overview ends with the last three and "Open the conversation"
    // under a result that waits for the person, Latest would only repeat it (tasks finished, moved to Review): it is left out,
    // so the result, its two buttons and what was asked fit one screen; the whole story is one click away on Conversation
    review ? null : overviewLatest(t), request];
  return fragment(h('div', {className:'ticket-page', 'data-key':'ticket-page-' + t.id},
    parent ? h('a', {href:href(parent.id), className:'muted ticket-parent'}, (parent.release ? 'Part of the release ' : parent.epic ? 'Part of ' : 'Sub-ticket of ') + partName(parent)) : null,
    ticketStrip(t, run, fresh, planQ, menu, snapshot ? null : h('div', {className:'tabs ticket-tabs', role:'tablist', 'aria-label':'Ticket'}, tabs.map(([id, label, count]) =>
      ticketButton([label, count != null ? ' ' : null, count != null ? h('span', {className:'tab-count'}, String(count)) : null], 'ghost', null,
        {id:'ticket-tab-' + id, role:'tab', 'aria-selected':String(selected === id), 'aria-controls':'ticket-panel-' + id, tabindex:selected === id ? '0' : '-1', 'data-action':'ticket-tab', 'data-ticket':t.id, 'data-tab':id, 'data-key':'ticket-tab-' + id}))), selected),
    h('div', {className:'columns ticket-layout' + (selected === 'files' ? ' wide' : '')},
      h('div', {className:'stack story'},
        panel('overview', 'Overview', overview),
        panel('conversation', 'Conversation', conversationPane(t)),
        panel('tasks', 'Tasks', ticketTasksPanel(t)),
        panel('files', 'Files', artifactsPanel(t)),
        panel('activity', 'Activity', [ticketDecided(t), ticketHistoryPanel(t)]),
        // while a result waits for you the drop place stands under the content, so the result comes first (ORCH-4802)
        review ? ticketDropPlace(t) : null),
      // a read-only copy keeps the rail in the page at every width (it has no Properties button)
      h('div', {className:'stack ticket-side' + (snapshot ? '' : ' rail-sheet'), id:'ticket-rail-' + t.id, 'data-open':String(railOpen.id === t.id), 'aria-label':'Properties', 'data-key':'ticket-rail-' + t.id,
        role:railOpen.id === t.id ? 'dialog' : null, 'aria-modal':railOpen.id === t.id ? 'true' : null},
        ticketProperties(t, parent), fieldSections(t), railStamp(t)),
      snapshot || railOpen.id !== t.id ? null : railScrim(t))));
}

// ORCH-189: Time · cost, only when the helper estimated it or worked on it (read-only).
function costValue(t) {
  const text = window.DashHelpers.costLine(t);
  return text ? h('span', {className:'meta', 'data-key':'ticket-cost'}, text) : null;
}
const MULTILINE = ['note', 'done_when'];
const FIELD_LABEL = {title:'title', owner:'owner', due:'due date', note:'what you asked', done_when:'what done looks like'};
const FIELD_NAME = {title:'Title', owner:'Owner', due:'Due', note:'Note', done_when:'Done when'};  // the box's name (it read "Done_when", O-08)
const FIELD_HINT = {title:'Untitled', owner:'Not chosen yet', due:'Not set', note:'Add a note', done_when:'Say what should be true when it is done'};
// A value on the ticket page: a plain click turns it into a field; Enter or leaving it saves, Esc cancels.
// The model this ticket's helper runs on (ORCH-49): orch picks Sonnet or Opus before each start until a person
// chooses one here; "Auto" hands it back. Haiku (fast) and Fable (drafts) only a person picks (owner
// 17 Nov, ORCH-257). A running helper switches when its turn ends, else it applies from the next start.
const MODEL_NAMES = {haiku:'Haiku', sonnet:'Sonnet', opus:'Opus', fable:'Fable'};
function modelChoice(t) {
  const m = t.model && MODEL_NAMES[t.model.name] ? t.model : null;
  if (!m) return null;
  // the model the last start ran on when an add-on's rule (Usage) set another one (core tickets.start_model)
  const st = m.start && MODEL_NAMES[m.start.name] && m.start.name !== m.name ? m.start : null;
  const by = st ? clean(String(st.by || 'an add-on')) : '';
  return {name:m.name, auto:m.by === 'orch', why:m.why ? clean(String(m.why)) : '',
    started:st ? st.name : '', startedBy:by.includes(' ') ? by : by.charAt(0).toUpperCase() + by.slice(1)};
}
// ORCH-156: what this ticket is part of (an epic, another ticket); a person puts it under one that exists or takes
// it out. Never itself or a ticket inside it; epics first. FOLLOW-UP: kit select, a native one like Model until then.
function partOfField(t, parent) {
  const was = parent ? parent.id : '';
  const select = h('select', {'aria-label':'Part of', 'data-key':'part-of-' + t.id},
    h('option', {value:''}, 'Not part of another ticket'),
    window.DashHelpers.parentChoices(tickets(), t).map(p => h('option', {value:p.id}, [p.key, clean(p.title)].filter(Boolean).join(' ') + (p.release ? ' (release)' : p.epic ? ' (has parts)' : ''))));
  return propChoice(select, was, value => act('ticket.edit', {ticket:t.id, parent:value || null, if_revision:(ticketOf(t.id) || t).revision}), 'partOf', t.id);
}
// ORCH-37 (owner picked B): a release is a ticket of its own; the epics and tickets that ship together sit under it.
// One switch marks this ticket as a release or takes the mark off; its tickets stay where they are.
function releaseField(t) {
  const on = !!t.release;
  if (snapshot) return el('span', 'ed-ro', on ? 'Yes, its tickets go live together' : 'No');
  const sw = h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':String(on), 'aria-label':'This ticket is a release', title:on ? 'Its tickets go live together' : 'Mark it as a release', 'data-key':'release-' + t.id});
  sw.onclick = async () => {
    if (sw.disabled) return;
    sw.disabled = true; sw.setAttribute('aria-checked', String(!on));
    const result = await act('ticket.edit', {ticket:t.id, release:!on, if_revision:(ticketOf(t.id) || t).revision});
    if (!result.ok) { window.orch.toast(changeError(result), 'error'); sw.setAttribute('aria-checked', String(on)); }
    sw.disabled = false;
  };
  return sw;
}
// ORCH-424: Human review needed. On unless the person turns it off (no field = on, also for older tickets); while
// it is on nothing on this ticket is accepted without a person. The same switch as Release.
function humanReviewField(t) {
  const on = t.human_review !== false;
  if (snapshot) return el('span', 'ed-ro', on ? 'Yes, nothing is accepted without you' : 'No');
  const sw = h('button', {type:'button', className:'switch', role:'switch', 'aria-checked':String(on), 'aria-label':'I review the result', title:on ? 'Nothing is accepted without you' : 'Work may be accepted without you', 'data-key':'human-review-' + t.id});
  sw.onclick = async () => {
    if (sw.disabled) return;
    sw.disabled = true; sw.setAttribute('aria-checked', String(!on));
    const result = await act('ticket.edit', {ticket:t.id, human_review:!on, if_revision:(ticketOf(t.id) || t).revision});
    if (!result.ok) { window.orch.toast(changeError(result), 'error'); sw.setAttribute('aria-checked', String(on)); }
    sw.disabled = false;
  };
  return sw;
}
// What kind of work this ticket is (ORCH-645): the helper that tidies a new ticket sets it; a person changes it
// here. Settings says which kinds are accepted for the person by themselves; Draft or design never.
const KIND_NAMES = {bug:'Bug', small_bug:'Small bug', feature:'New feature', small_feature:'Small feature', draft:'Draft or design', other:'Other'};
function kindField(t) {
  const was = t.kind && KIND_NAMES[t.kind.name] ? t.kind.name : '';
  if (snapshot) return el('span', 'ed-ro', was ? KIND_NAMES[was] : 'Not set yet');
  const select = h('select', {'aria-label':'Kind', 'data-key':'kind-' + t.id},
    was ? null : h('option', {value:''}, 'Not set yet'),
    Object.entries(KIND_NAMES).map(([k, label]) => h('option', {value:k}, label)));
  return propChoice(select, was, value => act('ticket.kind', {ticket:t.id, kind:value}), 'kind', t.id);
}
// ORCH-813: the ticket's priority. When helpers wait for a free slot, high tickets start first, low ones last.
// No field = normal. The same native select as Helper strength.
const PRIORITY_NAMES = {high:'High, starts first', normal:'Normal', low:'Low, starts last'};
function prioritySet(t) { return ['high', 'low'].includes(t.priority); }
function priorityField(t) {
  const was = ['high', 'low'].includes(t.priority) ? t.priority : 'normal';
  if (snapshot) return el('span', 'ed-ro', PRIORITY_NAMES[was]);
  const select = h('select', {'aria-label':'Priority', 'data-key':'priority-' + t.id, title:'When helpers wait for a free slot, higher priority starts first'},
    ['high', 'normal', 'low'].map(p => h('option', {value:p}, PRIORITY_NAMES[p])));
  return propChoice(select, was, value => act('ticket.edit', {ticket:t.id, priority:value, if_revision:(ticketOf(t.id) || t).revision}), 'priority', t.id);
}
function modelField(t) {
  const m = modelChoice(t);
  const own = m ? MODEL_NAMES[m.name] + (m.auto ? ' (picked by orch' + (m.why ? ': ' + m.why : '') + ')' : '') : 'orch picks it when work starts';
  const said = m && m.started ? MODEL_NAMES[m.started] + ' for the last start (set by ' + m.startedBy + '); ' + own : own;
  if (snapshot) return el('span', 'ed-ro', said);
  // Plain choices (ORCH-300, owner's word list item 31); which model each one is reads plainly under them (W-031: no "More").
  const select = h('select', {'aria-label':'Helper strength', 'data-key':'model-' + t.id},
    h('option', {value:'auto'}, 'Auto'),
    h('option', {value:'haiku'}, 'Fastest'), h('option', {value:'sonnet'}, 'Faster'),
    h('option', {value:'opus'}, 'Stronger'),
    h('option', {value:'fable'}, 'Drafts to pick from'));
  propChoice(select, m && !m.auto ? m.name : 'auto', value => act('ticket.model', {ticket:t.id, model:value}), 'model', t.id);
  const names = h('p', {className:'meta', 'data-key':'model-names-' + t.id}, 'Model: ' + said + '. Fastest is Haiku, Faster is Sonnet, Stronger is Opus, Drafts to pick from is Fable.');
  return h('div', {}, select, names);
}
function inlineField(t, field) {
  const raw = t[field] == null ? '' : String(t[field]);
  const shown = field === 'due' ? dueText(t) : field === 'owner' ? window.DashHelpers.ownerName(raw, state) : clean(raw);
  if (snapshot) return el('span', MULTILINE.includes(field) ? 'ed-ro preserve-lines' : 'ed-ro', shown || (field === 'title' ? '' : FIELD_HINT[field]));
  const host = el('span', 'inline-host');
  host.dataset.key = 'inline-' + field + '-' + t.id;
  const plain = field !== 'title', setDue = field === 'due' && !shown;
  const node = el('button', 'ed' + (plain ? ' ed-plain' : '') + (setDue ? ' ed-link' : shown ? '' : ' empty-v') + (MULTILINE.includes(field) ? ' preserve-lines' : '') + (field === 'title' ? ' ed-title' : ''), setDue ? 'Set a due date' : shown || FIELD_HINT[field]);
  if (plain && !setDue) node.append(iconEl('pencil'));
  Object.assign(node, {type:'button', title:(field === 'title' && shown ? shown + ' · ' : '') + (MULTILINE.includes(field) ? 'Click to change · Enter saves, Shift+Enter new line' : 'Click to change')});
  node.append(el('span', 'sr-only', ', change ' + FIELD_LABEL[field]));  // spoken after the words on screen (label in name, #2243)
  Object.assign(node.dataset, {action:'inline', field, ticket:t.id});
  if ((MULTILINE.includes(field) || field === 'title') && /https?:\/\//i.test(raw) && window.FileViewer?.linkText) {
    const words = h('span', {className:'preserve-lines'}, window.FileViewer.linkText(raw));
    node.className = 'btn ghost icon xs';  // the small pencil, never a second headline under a title with a link
    node.replaceChildren(iconEl('pencil'));
    node.setAttribute('aria-label', 'Edit ' + FIELD_LABEL[field]);
    host.append(words, node);
  } else host.append(node);
  return host;
}
async function saveField(t, field, value) {
  const same = o => String(o?.[field] ?? '') === String(t[field] ?? '');
  const result = await actRetry('ticket.edit', () => ({ticket:t.id, [field]:value, if_revision:(ticketOf(t.id) || t).revision}), () => same(ticketOf(t.id)));
  if (result.ok) return;
  if (result.keepKey) return result;  // ORCH-4312: the box stays open with Keep it as a key (keepInline)
  const now = ticketOf(t.id), theirs = now ? String(now[field] ?? '') : '';
  if (result.status === 409 && now && !same(now) && theirs !== String(value)) {
    // ORCH-903: someone changed this field while it was being edited: keep what was typed, one click applies it.
    const shown = v => (field === 'owner' ? name(v) : clean(v)) || 'empty';
    const mine = () => actRetry('ticket.edit', () => ({ticket:t.id, [field]:value, if_revision:(ticketOf(t.id) || t).revision}), () => true)
      .then(r => { if (!r.ok) window.orch.toast(changeError(r), 'error'); });
    mine.label = 'Use mine';
    window.orch.toast('Someone just changed ' + FIELD_LABEL[field] + ' to “' + shown(theirs) + '”', 'error', mine, {name:shown(theirs), detail:'You typed “' + shown(value) + '”.'});
    return;
  }
  window.orch.toast(changeError(result), 'error');
  return {failed:true};  // ORCH-6592: the box stays open with what was typed
}
// ORCH-6592: a save that failed leaves the box open with the typed words (Enter tries again, Esc keeps the old value).
// Its lock goes when the page with the box is left. -> false when that page is gone already.
function keepTyped(host, key) {
  if (host.isConnected === false) return false;
  const left = () => { if (host.isConnected !== false) return; locks.delete(key); stop(); };
  const stop = () => window.removeEventListener('hashchange', left);
  window.addEventListener('hashchange', left);
  return stop;
}
// ORCH-4312: a text refused for one password or token keeps its box open under the same offer as New ticket (draft
// A, ORCH-3022): one press keeps the value as a key for this ticket and saves [key name] in its place. Remove it myself
// opens the box again with what was typed, the line selected; Change name as on New ticket; Cancel keeps the old text.
function keepInline(t, field, host, key, value, refused) {
  let name = refused.keepKey;
  // t-body and meta (kit): body size inside the title's heading too
  const box = el('div', 'banner attn t-body ticket-key-offer'), body = el('div', 'grow'), buttons = el('div', 'actions');
  const why = el('p', 'meta'), say = () => { why.textContent = 'It stays out of tickets, records and chats. The text says [key ' + name + '] instead, and this ticket’s helper can use it.'; };
  say();
  body.append(el('strong', '', window.DashHelpers.scrubText(refused.text)), why);
  const close = () => { locks.delete(key); render(); };
  const keep = button('Keep it as a key and save', 'primary sm', async () => {
    keep.disabled = true;
    const result = await act('ticket.edit', {ticket:t.id, [field]:value, keep_key:name, if_revision:(ticketOf(t.id) || t).revision});
    if (result.ok) { window.orch.toast('Saved. Kept the key ' + name + ' for this ticket.', 'ok'); close(); return; }
    keep.disabled = false; window.orch.toast(changeError(result), 'error');
  });
  const self = button('Remove it myself', 'ghost sm', () => {
    locks.delete(key);
    const line = Number((/line (\d+)/.exec(refused.text) || [])[1]) || 1;
    startInline({dataset:{ticket:t.id, field}, parentElement:host}, {value, line});
  });
  const rename = button('Change name', 'ghost sm', () => {
    const label = el('label', 'field'), input = el('input', 'input');
    input.value = name; input.maxLength = 32; input.autocomplete = 'off'; input.spellcheck = false;
    input.addEventListener('input', () => { name = input.value.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^[^a-z]+/, '').slice(0, 32) || refused.keepKey; say(); });
    label.append(el('span', '', 'Name'), input, el('span', 'meta', 'Shown in the text instead of the value.'));
    rename.remove(); body.append(label); input.focus();
  });
  buttons.append(keep, self, rename, button('Cancel', 'ghost sm', close));
  box.append(body, buttons);
  host.replaceChildren(box);
  keep.focus();
}
function startInline(control, typed = null) {
  const t = ticketOf(control.dataset.ticket), field = control.dataset.field, host = control.parentElement;
  if (!t || !host || locks.has(host.dataset.key)) return;
  const key = host.dataset.key;
  const before = field === 'owner' ? window.DashHelpers.ownerName(t.owner, state) : t[field] == null ? '' : String(t[field]);
  if (field === 'due') {
    locks.add(key);
    pickDate(control, before, async value => { if (value !== null && value !== before) await saveField(t, 'due', value); locks.delete(key); if (propsAdding.get(t.id)?.has('due')) propDrop(t.id, 'due'); else render(); }, true);
    return;
  }
  const input = el(MULTILINE.includes(field) ? 'textarea' : 'input', 'input inline-input');
  if (MULTILINE.includes(field)) input.rows = 3; else input.type = 'text';
  if (field === 'title') input.maxLength = 200;
  input.value = typed ? typed.value : before;
  input.setAttribute('aria-label', FIELD_NAME[field] || capitalise(field));
  locks.add(key);
  const hint = el('span', 'hint', MULTILINE.includes(field) ? 'Enter saves · Shift+Enter new line · Esc cancels' : 'Enter saves · Esc cancels');
  host.replaceChildren(input, hint);
  if (field === 'owner') ownerChoices(input, hint);
  input.focus();
  if (MULTILINE.includes(field)) {
    // Small by default (3 rows, from the top); "Show all" opens the whole note, "Show less" goes back.
    let open = false;
    const fit = () => { input.style.height = open ? 'auto' : ''; if (open) input.style.height = Math.min(input.scrollHeight + 2, window.innerHeight * 0.6) + 'px'; };
    const more = button('Show all', 'ghost xs', () => { open = !open; more.textContent = open ? 'Show less' : 'Show all'; fit(); input.scrollTop = 0; input.focus(); });
    more.type = 'button';
    more.addEventListener('mousedown', event => event.preventDefault());  // keep the box focused, so it does not save
    input.setSelectionRange(0, 0); input.scrollTop = 0;
    if (input.scrollHeight > input.clientHeight + 2) host.append(more);
    input.addEventListener('input', () => { if (open) fit(); });
  }
  if (typed) {  // ORCH-4312: back from Keep it as a key: the refused line is selected
    const lines = input.value.split('\n'), from = lines.slice(0, typed.line - 1).reduce((a, l) => a + l.length + 1, 0);
    input.setSelectionRange?.(from, from + (lines[typed.line - 1] || '').length);
  }
  let done = false, kept = null;
  const finish = async save => {
    if (done) return;
    done = true;
    kept?.(); kept = null;
    const value = MULTILINE.includes(field) ? input.value : input.value.trim();
    if (save && field === 'title' && !value && before) window.orch.toast('A ticket needs a title. The old one is kept.', 'error');  // ORCH-185: never restore it silently
    else if (save && value !== before) {
      const refused = await saveField(t, field, value);
      // the owner is a short name, mostly picked: its row goes back to the saved one (O-08)
      if (refused?.failed && field !== 'owner' && (kept = keepTyped(host, key))) { done = false; return; }
      if (refused?.keepKey) { keepInline(t, field, host, key, value, refused); return; }  // ORCH-4312: the lock stays with the offer
    }
    locks.delete(key);
    // O-08: a row picked from + Add is only held open while its box is; saved, it shows by its value
    if (propsAdding.get(t.id)?.has(field)) propDrop(t.id, field); else render();
  };
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !(MULTILINE.includes(field) && event.shiftKey)) { event.preventDefault(); finish(true); }
    else if (event.key === 'Escape') { event.preventDefault(); finish(false); }
  });
  input.addEventListener('blur', () => finish(true));
}

// ORCH-240: the owner box offers the workspace's people and existing owners, and says when a name is not one of them
// (it is still saved as written: a person may own a ticket before they use the dashboard).
const knownOwners = () => [...new Set([...array(state?.people?.people), ...tickets().map(x => String(x.owner || '').trim()).filter(Boolean).map(o => name(o) || o)].map(String))].sort((a, b) => a.localeCompare(b));
function ownerChoices(input, hint) {
  const known = knownOwners(), list = el('datalist', '');
  list.id = 'owner-choices';
  known.forEach(n => list.append(h('option', {value:n})));
  input.setAttribute('list', list.id);
  input.after(list);
  const plain = hint.textContent;
  const check = () => {
    const v = input.value.trim(), fresh = v && !known.some(n => n.toLowerCase() === v.toLowerCase());
    hint.replaceChildren(fresh ? h('span', {className:'warn'}, v + ' is not one of your people yet') : '', fresh ? ' · Enter saves · Esc cancels' : plain);
  };
  input.addEventListener('input', check);
  check();
}
// A small calendar in the orch look instead of the browser's own picker. cb(value) with 'YYYY-MM-DD' (or 'YYYY-MM-DDTHH:MM' when withTime and a time is set), '' (clear) or null (closed).
function pickDate(anchor, current, cb, withTime = false) {
  document.querySelectorAll('.cal').forEach(n => n.remove());
  const iso = d => [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
  const todayIso = iso(new Date());
  const start = parse(current) || new Date();
  let view = new Date(start.getFullYear(), start.getMonth(), 1), closed = false;
  const currentDay = String(current || '').slice(0, 10);
  const timeInput = withTime ? el('input', 'input') : null;
  if (timeInput) { timeInput.type = 'time'; timeInput.value = String(current || '').slice(11, 16); timeInput.setAttribute('aria-label', 'Time (optional)'); }
  const withClock = day => day && timeInput && timeInput.value ? day + 'T' + timeInput.value : day;
  const pop = el('div', 'cal');
  pop.setAttribute('role', 'dialog'); pop.setAttribute('aria-label', 'Choose a day');
  const close = value => {
    if (closed) return;
    closed = true;
    document.removeEventListener('mousedown', outside, true);
    document.removeEventListener('keydown', key, true);
    pop.remove();
    // ORCH-240: a day in the past is kept (the person may mean it) but never without a word
    if (value && String(value).slice(0, 10) < todayIso) window.orch.toast('That day has already passed, so the ticket shows as late.', 'info');
    cb(value);
  };
  const outside = event => { if (!pop.contains(event.target)) close(null); };
  const key = event => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(null); } };
  const draw = () => {
    pop.replaceChildren();
    const head = el('div', 'cal-h');
    const nav = (label, text, delta) => { const b = button(text, 'ghost icon sm', () => { view = new Date(view.getFullYear(), view.getMonth() + delta, 1); draw(); }); b.setAttribute('aria-label', label); return b; };
    head.append(nav('Previous month', '‹', -1), el('strong', '', view.toLocaleDateString('en-GB', {month:'long', year:'numeric'})), nav('Next month', '›', 1));
    const grid = el('div', 'cal-g');
    for (const d of ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su']) grid.append(el('span', 'cal-d', d));
    const lead = (view.getDay() + 6) % 7, days = new Date(view.getFullYear(), view.getMonth() + 1, 0).getDate();
    for (let i = 0; i < lead; i++) grid.append(el('span'));
    for (let n = 1; n <= days; n++) {
      const value = iso(new Date(view.getFullYear(), view.getMonth(), n));
      const b = el('button', 'cal-x' + (value === todayIso ? ' today' : '') + (value === currentDay ? ' sel' : ''), String(n));
      b.type = 'button'; b.setAttribute('aria-label', value);
      b.addEventListener('click', () => close(withClock(value)));
      grid.append(b);
    }
    const foot = el('div', 'cal-f');
    foot.append(button('Clear', 'ghost sm', () => close('')), button('Today', 'outline sm', () => close(withClock(todayIso))));
    const clock = timeInput ? el('label', 'row') : null;
    if (clock) clock.append(el('span', 'meta', 'Time (optional)'), timeInput);
    pop.append(head, grid, ...(clock ? [clock] : []), foot);
  };
  draw();
  // Inside a dialog the calendar must live in the dialog and in the top layer, or the dialog hides it.
  const host = anchor.closest('dialog');
  if (host) {
    host.append(pop);
    try { pop.setAttribute('popover', 'manual'); pop.showPopover(); } catch (_) { pop.removeAttribute('popover'); }
  } else document.body.append(pop);
  // ORCH-240: the visible width and height (innerWidth counts the scrollbar, so the right edge was cut off)
  const r = anchor.getBoundingClientRect(), vw = document.documentElement.clientWidth || innerWidth, vh = document.documentElement.clientHeight || innerHeight;
  pop.style.top = Math.min(r.bottom + 6, Math.max(8, vh - pop.offsetHeight - 8)) + 'px';
  pop.style.left = Math.max(8, Math.min(r.left, vw - pop.offsetWidth - 8)) + 'px';
  // Esc closes it from the moment it shows (it waited a tick with the outside click: a fast Esc found no listener and
  // the calendar stayed open over + Add); only the outside click waits, so the click that opened it does not close it
  document.addEventListener('keydown', key, true);
  setTimeout(() => { if (!closed) document.addEventListener('mousedown', outside, true); }, 0);
  (pop.querySelector('.today, .sel') || pop.querySelector('.cal-x'))?.focus();
}

// An answer still in its Undo window is sent at once when the page is left, so it is not lost.
const sends = new WeakMap();
function flushPending() {
  if (typeof mounts === 'undefined') return;  // the page was left before app.js loaded (e.g. the launch reload)
  window.DashHelpers.flushPending([...mounts.values()].map(m => ({state:m.state, send:sends.get(m)})));
}
addEventListener('pagehide', flushPending);
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') flushPending(); });
// The same when the person goes on to another page inside the dashboard: the card leaves, its answer still goes out.
// It is sent after the paint; nobody sees the card any more, so an answer that did not get through is said in a toast.
function leaveMount(host, mounted) {
  const send = sends.get(mounted);
  window.DashHelpers.flushPending([{state:mounted.state, send:send && (answer => setTimeout(async () => {
    const out = await send(answer);
    if (out.status === 409) window.orch.toast('Already answered: ' + window.QuestionCardState.otherLine(out.other), 'ok');
    else if (out.status !== 200 && !out.said) window.orch.toast(out.message || 'Your answer was not sent. Try again.', 'error');
  }, 0))}]);
  mounted.destroy();
  mounts.delete(host);
}
// ORCH-6261: a request from another workspace, or the answer to one that waits for Send: tiles that say what
// each choice does (core stores the words on the question), Change on the answer. "Always start theirs" of a card
// from before ORCH-6262 is not offered any more: that rule is in Settings > Relay. Any other question, and a card asked before this, is unchanged.
const requestInfo = q => /^relay:(request|answer|allow|loop)$/.test(q?.kind || '') && q.request && typeof q.request === 'object' ? q.request : null;
function requestCard(q) {
  const info = requestInfo(q);
  if (!info) return {};
  const notes = info.notes || {}, answer = q.kind === 'relay:answer';
  return {tiles:true,
    ...(answer ? {change:{prefix:'Send this:\n', text:requestWords(q)}} : {}),
    options:array(q.options).filter(o => o !== 'Always start theirs').map(o => ({text:o, note:clean(notes[o] || ''), primary:answer && o === 'Send'}))};
}
// Their words, or the answer as it will go out: shown above the tiles.
function requestWords(q) {
  if (q.kind === 'relay:answer') { const s = String(q.text || ''), at = s.indexOf('\n\n'); return at < 0 ? '' : s.slice(at + 2); }
  if (q.request?.first && q.request.whole) return '“' + q.request.first + '”';  // the rest opens under it
  return [q.request?.said ? '“' + q.request.said + '”' : '', q.request?.more].filter(Boolean).join('\n');
}
function mountQuestion(host, q, context = {}) {
  // ORCH-5315: a merge card takes no typed answer; wherever its question would get a box, it gets the way to its card
  const raw = array(ticketOf(q.ticket)?.questions).find(x => x && x.id === q.id);
  if (typeof mergeAsk === 'function' && mergeAsk(raw)) {
    const link = ticketCardLink({id:q.ticket}, raw);
    link.addEventListener('click', () => { if (context.dialog) window.orch.close(context.dialog); });
    host.replaceChildren(link);
    return;
  }
  let sendAnswer;
  // ORCH-4616: the question as the page holds it now; a taken-back one is closed, its card has nothing left to do
  const takenBack = () => !!array(ticketOf(q.ticket)?.questions).find(x => x && x.id === q.id)?.taken_back;
  // the card leaves its place: the dialog closes, the Needs you row goes, the lock is let go and the page redraws
  // (a refused click that only let go of the lock left the card, buttons and all, until something else changed)
  const release = async lock => {
    context.onAnswered?.();
    if (context.dialog) { context.dialog.dataset.resolving = 'true'; await window.orch.close(context.dialog); }
    if (context.row?.isConnected) await window.orch.resolve(context.row);
    if (lock) locks.delete(lock);
    if (host.isConnected && mounts.has(host)) { mounts.get(host).destroy(); mounts.delete(host); }
    render();
  };
  // (as it is now, not a cached copy: an answer given in another window a moment ago is in it)
  // a refused click reads the workspace again: a question taken back meanwhile (by its helper, the phone) leaves
  const readAgain = async result => {
    let fresh = result.state;
    try {
      if (!fresh) {
        const res = await fetch('/api/state?fresh=1', {cache:'no-store'});
        if (res.ok) fresh = await res.json();
      }
    } catch (_) { /* Keep the original error if the refresh also fails. */ }
    if (fresh) { mutation++; accept(fresh); }
    return fresh;
  };
  // ORCH-6599: the Start of a Factory order as a short list of facts, Start filled; Home's one-line row stays as it is
  const facts = q.kind === 'factory:start' && context.compact !== true ? window.DashHelpers.factoryStartFacts?.(clean(q.title)) : null;
  const start = facts ? {facts, title:facts.title, options:array(q.options).map(o => ({...o, primary:o.text === 'Start'}))} : {};
  // ORCH-6916: a Factory stop is a short list too, and its Send back asks what should change (Home's rows do not say the kind,
  // the ticket does)
  const isStop = (q.kind || raw?.kind) === 'factory:stop', list = isStop && context.compact !== true ? window.DashHelpers.factoryStopFacts(clean(q.title)) : null;
  const stop = isStop ? {options:window.DashHelpers.factoryStopOptions(q.options), ...(list ? {facts:list, title:list.title} : {})} : {};
  const mounted = window.QuestionCard.mount(host, {...q, title:clean(q.title), text:clean(q.text), ...start, ...stop}, {
    plain:context.plain === true,
    compact:context.compact === true,
    fill:context.fill === true,
    // ORCH-3069: Discard settles a question that no longer matters; the helper is told and the ticket can move on
    discard: async () => {
      const lock = context.lock || host.dataset.key;
      if (lock) locks.add(lock);
      const result = await act('question.discard', {ticket:q.ticket, question:q.id, digest:q.digest});  // ORCH-5522: the question as shown
      if (!result.ok) {
        await readAgain(result);
        if (takenBack()) { window.orch.toast(result.text || 'This question was taken back.', 'ok'); await release(lock); refresh(); return {ok:true}; }
        if (lock && !context.dialog) locks.delete(lock);
        return {ok:false, text:result.text};
      }
      window.orch.toast('Discarded · the helper is told', 'ok');
      await release(lock);
      refresh();
      return {ok:true};
    },
    send: sendAnswer = async answer => {
      const lock = context.lock || host.dataset.key;
      if (lock) locks.add(lock);
      const result = await act('answer', {ticket:q.ticket, question:q.id, digest:q.digest, answer});
      if (!result.ok) {
        // Keep the mounted card and any open dialog intact while accepting the refresh.
        const fresh = await readAgain(result);
        // ORCH-4616: taken back meanwhile: no answer is wanted any more, the card goes and the reason is said once
        if (takenBack()) { setTimeout(async () => { window.orch.toast(result.text || 'This question was taken back.', 'ok'); await release(lock); refresh(); }, 0); return {status:0, message:result.text, said:true}; }
        const win = window.DashHelpers.winningAnswer(fresh?.tickets, q.ticket, q.id);
        if (lock && !context.dialog) locks.delete(lock);
        if (win !== null) {
          const other = {text:win.text, who:name(win.who), via:win.via};
          // the fresh copy has no open question any more, so the card goes at the next draw: the words stand beside the page too
          window.orch.toast('Already answered: ' + window.QuestionCardState.otherLine(other), 'ok');
          if (host.isConnected) return {status:409, other};
          return {status:0, message:result.text, said:true};
        }
        // never the question's inner name, should the other answer still not be readable
        return {status:0, message:/^q[0-9]+ is already answered/.test(result.text || '') ? 'This question was already answered.' : result.text};
      }
      const answered = array(ticketOf(q.ticket)?.questions).find(x => x.id === q.id);
      const who = name(answered?.answered_by || result.state.who) || 'You';
      // Let the shared card finish its send transition before releasing its host.
      setTimeout(async () => {
        window.orch.toast('Answered · ' + who + ' · dashboard', 'ok');
        context.onAnswered?.();
        if (context.dialog) {
          context.dialog.dataset.resolving = 'true';
          await window.orch.close(context.dialog);
        }
        if (context.row?.isConnected) await window.orch.resolve(context.row);
        if (lock) locks.delete(lock);
        if (host.isConnected && mounts.has(host)) { mounts.get(host).destroy(); mounts.delete(host); }
        render();
        if (!document.querySelector('dialog[open]') && !document.activeElement?.closest('button,a,input,textarea')) {
          main.querySelector('h1')?.setAttribute('tabindex', '-1');
          main.querySelector('h1')?.focus({preventScroll:true});
        }
        refresh();
      }, 0);
      return {status:200, who, via:'dashboard'};
    }
  });
  // The shared component uses the real key for persistence; only its visible label changes.
  const label = host.querySelector('.qmeta .muted');
  if (label) label.textContent = clean(ticketOf(q.ticket)?.title) || 'Ticket';
  mounts.set(host, mounted);
  sends.set(mounted, sendAnswer);
}
async function openNeed(row, trigger) {
  if (!row) return;
  const action = window.DashHelpers.needAction(row);
  if (action.kind === 'run') {
    if (trigger.disabled) return;
    trigger.disabled = true;
    const result = await act('run.start', {ticket:row.ticket});
    trigger.disabled = false;
    window.orch.toast(result.ok ? 'Started again' : result.text, result.ok ? 'ok' : 'error');
    return;
  }
  if (action.kind === 'start') {  // a background add-on stopped: one press starts it (no dialog to read first)
    if (trigger.disabled) return;
    trigger.disabled = true;
    const down = /^core:down:(.+)$/.exec(row.id || '');  // the add-on this row is about; the others stay as they are
    const result = await act('addon.start', down ? {name:down[1]} : {});
    trigger.disabled = false;
    window.orch.toast(result.ok ? 'Started' : result.text, result.ok ? 'ok' : 'error');
    return;
  }
  if (action.kind === 'answer' || action.kind === 'review') {
    const {d, actions} = dialog(row.title, 'dialog', 'needs-you');
    const host = el('div');
    d.append(host, actions);
    mountQuestion(host, {ticket:row.ticket, id:row.answer.question, digest:row.answer.digest, title:row.title, text:row.text, because:row.answer.because, options:array(row.answer.options).map(o => ({text:o, suggested:o === row.answer.recommended}))}, {dialog:d, row:trigger.closest('[data-need-row]'), lock:'needs-you'});
    window.orch.open(d);
    // "Write your own…" opens the answer box with its Send button at once, not a second page of choices
    if (trigger.dataset?.write === 'own') d.querySelector('.qoptions .quiet')?.click();
  } else if (row.ticket) location.hash = href(row.ticket);
  else {
    const a = addons().find(a => a.dashboard && (a.name === row.source || String(row.kind).startsWith(a.name + ':')));
    if (a) location.hash = '#addon/' + encodeURIComponent(a.name);
    else window.orch.toast(clean(row.text || row.title || 'Nothing to do here.'));  // nothing to press: say it, no dead-end dialog
  }
}

// A shipped add-on page (the Factory) may ask the dashboard to show one open question in its own card. The message only
// NAMES a ticket and a question; it never carries text, options or an answer, and it never answers anything. The person
// presses an option in the native card, which sends the answer through the normal proof path.
const EMBED_TICKET = /^t_[a-z0-9]{6,16}$/, EMBED_QUESTION = /^q[A-Za-z0-9_-]{0,31}$/;
// The frame of the shown page of an add-on shipped with orch, when this message came from it (same origin); else null.
function shippedFrame(e) {
  // the shipped add-on page is sandboxed (origin "null"); the frame check below is what counts
  const chan = e.origin === 'null' && !!e.data?.chan && e.data.chan === globalThis.orchFrameChan?.();  // its per-frame code
  if ((e.origin !== location.origin && !chan) || snapshot) return null;  // a shared read-only copy acts on nothing
  const r = route();
  if (r.kind !== 'page' || !addons().find(a => a.name === r.id)?.shipped) return null;
  const frame = document.querySelector('iframe.embed[data-key="embed"]');
  if (!frame || !frame.contentWindow || e.source !== frame.contentWindow) return null;
  return {frame, addon:r.id};
}
// A bridge action (idea, ask, Looks good, send) runs only right after a real click or key press of the person: the
// browser counts one inside the add-on frame for this page too, and no script can make one up (ORCH-186 review M2).
const personClicked = () => !!globalThis.navigator?.userActivation?.isActive;
const NO_CLICK = 'Click the button again to do this.';
function embedQuestionRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.question') return null;
  const frame = shippedFrame(e)?.frame;
  if (!frame) return null;
  if (typeof data.ticket !== 'string' || typeof data.question !== 'string' || !EMBED_TICKET.test(data.ticket) || !EMBED_QUESTION.test(data.question)) return null;
  return {ticket:data.ticket, question:data.question, frame};
}
let embedDialog = null;  // one embed question at a time: repeated asks never stack dialogs
let embedReading = false;
// The question may be seconds old: read the workspace fresh (never the cached copy) before saying it is gone.
async function openEmbedQuestion(req) {
  if (embedReading || (embedDialog && embedDialog.isConnected && embedDialog.open)) return;
  embedReading = true;
  try {
    const res = await fetch('/api/state?fresh=1', {cache:'no-store'});
    if (res.ok) { mutation++; accept(await res.json()); }
  } catch (_) { /* Fall back to what the page already has. */ }
  finally { embedReading = false; }
  if (embedDialog && embedDialog.isConnected && embedDialog.open) return;
  const t = ticketOf(req.ticket);
  const q = array(t?.questions).find(x => x.id === req.question);
  const open = q && q.answer == null && t.id === req.ticket;
  const {d, actions} = dialog(open ? (clean(t.title) || 'Question') : 'Question', 'dialog', 'needs-you');
  embedDialog = d;
  d.addEventListener('close', () => { if (embedDialog === d) embedDialog = null; });
  if (!open) {
    d.append(el('p', '', 'This question is no longer waiting for you.'), actions);
    window.orch.open(d);
    return;
  }
  const host = el('div');
  d.append(host, actions);
  const done = () => { try { req.frame.contentWindow?.postMessage({type:'orch.question.done', ticket:req.ticket, question:req.question}, '*'); } catch (_) { /* The page was left. */ } };
  mountQuestion(host, {ticket:t.id, key:typeof t.key === 'string' ? t.key : undefined, id:q.id, digest:q.digest, title:q.text, text:'', kind:q.kind, because:q.because, options:array(q.options).map(o => ({text:o, suggested:o === q.recommended}))}, {dialog:d, lock:'needs-you', onAnswered:done});
  window.orch.open(d);
}
addEventListener('message', e => { const req = embedQuestionRequest(e); if (req) openEmbedQuestion(req); });

// The Factory idea box: ONE click files the idea as the person's own action. The shown shipped add-on page names only
// the text; the dashboard runs that add-on's `idea` act through its own op (`addon.act`, which needs this page's
// session: the person's click, never an agent's or a foreign frame's) and tells the page the new order, or why not.
const EMBED_IDEA_ID = /^[a-z0-9]{8,32}$/, IDEA_MAX = 500;
// eslint-disable-next-line no-control-regex
const IDEA_HIDDEN = /[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]/g;
function embedIdeaRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.idea') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id) || typeof data.text !== 'string') return null;
  const text = data.text.replace(IDEA_HIDDEN, ' ').replace(/\s+/g, ' ').trim().replace(/^-+\s*/, '');
  if (!text) return null;
  return {...shown, id:data.id, text, clicked:personClicked()};
}
let embedIdeaBusy = false;  // one idea at a time: a second click while saving is dropped
async function fileEmbedIdea(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.idea.failed', error:NO_CLICK});
  if (req.text.length > IDEA_MAX) return reply({type:'orch.idea.failed', error:'An idea here has at most ' + IDEA_MAX + ' characters.'});
  if (embedIdeaBusy) return;
  embedIdeaBusy = true;
  try {
    const result = await act('addon.act', {addon:req.addon, verb:'idea', target:req.text});
    const answer = result.ok ? result.state?.act_answer : null;
    const order = answer && answer.addon === req.addon ? answer.answer?.order : null;
    if (typeof order === 'string' && EMBED_TICKET.test(order)) {
      reply({type:'orch.idea.done', order});
      if (typeof answer.answer.text === 'string') window.orch.toast(answer.answer.text.slice(0, 200));
    } else {
      reply({type:'orch.idea.failed', error:result.ok ? '' : String(result.text || '').slice(0, 300)});
    }
  } finally { embedIdeaBusy = false; }
}
addEventListener('message', e => { const req = embedIdeaRequest(e); if (req) fileEmbedIdea(req); });

// "Looks good" on a Factory stage review (all of the stage's results at once): the SAME Looks good as on each ticket page (the status move with the
// recorded review tip), for the listed tickets that still wait in review. One toast for the batch, with one Undo.
const EMBED_BATCH_MAX = 10;
function embedLooksGoodRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.looksgood') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (!Array.isArray(data.tickets) || !data.tickets.length || data.tickets.length > EMBED_BATCH_MAX) return null;
  if (!data.tickets.every(x => typeof x === 'string' && EMBED_TICKET.test(x))) return null;
  return {...shown, id:data.id, tickets:[...new Set(data.tickets)], clicked:personClicked()};
}
let embedLooksGoodBusy = false;  // one batch at a time
async function looksGoodAll(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.looksgood.failed', error:NO_CLICK});
  // never a silent drop (ORCH-419): the page waits for an answer and says so
  if (embedLooksGoodBusy) return reply({type:'orch.looksgood.failed', error:'Still saving the last Looks good. Try again in a moment.'});
  embedLooksGoodBusy = true;
  try {
    try {  // a read that hangs must not hold every later Looks good (ORCH-419)
      const res = await fetch('/api/state?fresh=1', {cache:'no-store', signal:AbortSignal.timeout(10000)});
      if (res.ok) { mutation++; accept(await res.json()); }
    } catch (_) { /* Fall back to what the page already has. */ }
    // only results of this add-on (tickets that carry its data), as with sending: never another page's tickets
    const listed = req.tickets.map(ticketOf);
    if (listed.some(t => t && (!t.ext || typeof t.ext !== 'object' || !t.ext[req.addon]))) return reply({type:'orch.looksgood.failed', error:'Only this page\u2019s own results can get Looks good here.'});
    const waiting = listed.filter(t => t && t.status === 'review');
    if (!waiting.length) return reply({type:'orch.looksgood.failed', error:'Nothing here is waiting for your Looks good any more.'});
    await Promise.all(waiting.map(t => {
      const tip = typeof t.review_tip === 'string' && /^[0-9a-f]{40,64}$/.test(t.review_tip) ? t.review_tip : '';
      return moveTicket(t.id, 'done', false, {quiet:true, ...(tip ? {review_tip:tip} : {})});
    }));
    const moved = waiting.filter(t => ticketOf(t.id)?.status === 'done');
    if (!moved.length) return reply({type:'orch.looksgood.failed', error:'Looks good could not be saved. Try again.'});
    const toast = window.orch.toast('Looks good on ' + (moved.length === 1 ? '1 result' : moved.length + ' results'), 'ok');
    if (toast?.querySelector) {
      const undo = h('button', {type:'button', className:'btn ghost sm', 'data-action':'undo-move'}, 'Undo');
      undo.addEventListener('click', () => { toast.remove(); for (const t of moved) moveTicket(t.id, 'review', true, {quiet:true}); });
      toastAction(toast, undo);
    }
    if (moved.length < waiting.length) window.orch.toast((waiting.length - moved.length) + ' could not be saved. Try those again from their tickets.', 'error');
    reply({type:'orch.looksgood.done', moved:moved.length});
  } finally { embedLooksGoodBusy = false; }
}
addEventListener('message', e => { const req = embedLooksGoodRequest(e); if (req) looksGoodAll(req); });

// A shipped add-on page's own setting (Usage: a limit, the order, on/off, an end date, switching by itself): the shown
// page names only one of ITS add-on's verbs and a plain target; the dashboard runs `orch <that add-on> act <verb> -- <target>`
// through its own op (the person's click with this page's session) and tells the page the add-on's answer or why not.
// The add-on checks the target itself; nothing here names an add-on. Same origin and shipped-frame fences as orch.idea.
const EMBED_ACT_VERB = /^[a-z][a-z-]{0,20}$/, EMBED_ACT_MAX = 200, EMBED_ACT_HIDDEN = new RegExp(IDEA_HIDDEN.source);
function embedActRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.act') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (typeof data.verb !== 'string' || !EMBED_ACT_VERB.test(data.verb) || data.verb === 'refresh') return null;
  const t = data.target;
  if (typeof t !== 'string' || !t || t.length > EMBED_ACT_MAX || t.startsWith('-') || t !== t.trim() || EMBED_ACT_HIDDEN.test(t)) return null;
  return {...shown, id:data.id, verb:data.verb, target:t};
}
let embedActBusy = false;  // one setting at a time: a second click while saving is dropped
async function runEmbedAct(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (embedActBusy) return reply({type:'orch.act.failed', error:'Still saving the last change. Try again in a moment.'});
  embedActBusy = true;
  try {
    const result = await act('addon.act', {addon:req.addon, verb:req.verb, target:req.target});
    const answer = result.ok ? result.state?.act_answer : null;
    if (result.ok) reply({type:'orch.act.done', answer:answer && answer.addon === req.addon && answer.answer && typeof answer.answer === 'object' ? {changed:answer.answer.changed !== false} : {}});
    else reply({type:'orch.act.failed', error:String(result.text || '').slice(0, 300)});
  } finally { embedActBusy = false; }
}
addEventListener('message', e => { const req = embedActRequest(e); if (req) runEmbedAct(req); });

// Sign in on a shipped add-on page's row (Skills, ORCH-4619): the page names one of the workspace's servers and what to
// call it; the dashboard opens its own Sign in window (pages/serversignin.js), only right after the person's click, and
// tells the page when the person is signed in. Nothing of the sign-in itself ever goes to the page.
const EMBED_SERVER = /^[a-z0-9_][a-z0-9_-]{0,63}$/;
function embedSigninRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.signin') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (typeof data.server !== 'string' || !EMBED_SERVER.test(data.server)) return null;
  const label = typeof data.label === 'string' && data.label.trim() && data.label.length <= 80 && !EMBED_ACT_HIDDEN.test(data.label) ? data.label.trim() : data.server;
  return {...shown, id:data.id, server:data.server, label, clicked:personClicked()};
}
function runEmbedSignin(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.act.failed', error:NO_CLICK});
  if (document.querySelector('dialog[open]')) return;
  serverSignin({name:req.server, label:req.label}, {done:() => reply({type:'orch.act.done', answer:{changed:true}})});
}
addEventListener('message', e => { const req = embedSigninRequest(e); if (req) runEmbedSignin(req); });
// Allow on the same row (ORCH-6599): the person's OK for a new service, only right after their click. `orch mcp ok`
// takes this page's session as the proof of a person, and refuses a service that is not what the page showed (seen).
function embedAllowRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.allow') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (typeof data.server !== 'string' || !EMBED_SERVER.test(data.server) || typeof data.seen !== 'string' || !/^[0-9a-f]{16,64}$/.test(data.seen)) return null;
  return {...shown, id:data.id, server:data.server, seen:data.seen, clicked:personClicked()};
}
async function runEmbedAllow(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.act.failed', error:NO_CLICK});
  const result = await act('mcp.ok', {name:req.server, seen:req.seen});
  reply(result.ok ? {type:'orch.act.done', answer:{changed:true}} : {type:'orch.act.failed', error:String(result.text || '').slice(0, 300)});
}
addEventListener('message', e => { const req = embedAllowRequest(e); if (req) runEmbedAllow(req); });

// Save in a shipped add-on page's editor (Skills, ORCH-840): the shown page names an opaque item id of ITS add-on,
// the revision it loaded and the text. Only right after the person's own click (Save), one at a time. The dashboard
// runs `orch <that add-on> act save --value=<revision> -- <id>` with the text on stdin; the add-on resolves the id,
// refuses a stale revision and keeps a copy before it writes. The text never goes into this page's DOM.
const EMBED_SAVE_TARGET = /^e_[0-9a-f]{24}$/, EMBED_SAVE_REV = /^[0-9a-f]{64}$/, EMBED_SAVE_MAX = 160 * 1024;
function embedSaveRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.save') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (typeof data.target !== 'string' || !EMBED_SAVE_TARGET.test(data.target)) return null;
  if (typeof data.revision !== 'string' || !EMBED_SAVE_REV.test(data.revision)) return null;
  if (typeof data.text !== 'string' || !data.text || data.text.includes('\u0000')) return null;
  return {...shown, id:data.id, target:data.target, revision:data.revision, text:data.text, clicked:personClicked()};
}
// A Save of several changes at once (Usage, ORCH-83): how many were saved, and why the next one was not. Plain
// numbers and capped lines only (hints, ORCH-5411: at most three, what a saved change tells the person on top); nothing
// else of the add-on's answer reaches the page.
function embedSaveCount(a) {
  const n = x => Number.isInteger(x) && x >= 0 && x <= 1000;
  if (!n(a.saved) || !n(a.of)) return {};
  const r = a.refused && typeof a.refused === 'object' && n(a.refused.index) ? {index:a.refused.index, error:String(a.refused.error || '').slice(0, 300)} : null;
  const hints = (Array.isArray(a.hints) ? a.hints : []).filter(x => typeof x === 'string' && x).slice(0, 3).map(x => x.slice(0, 300));
  return {saved:a.saved, of:a.of, refused:r, ...(hints.length ? {hints} : {})};
}
let embedSaveBusy = false;
async function runEmbedSave(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.save.failed', error:NO_CLICK});
  if (new TextEncoder().encode(req.text).length > EMBED_SAVE_MAX) return reply({type:'orch.save.failed', error:'That is too long to save here.'});
  if (embedSaveBusy) return reply({type:'orch.save.failed', error:'Still saving. Try again in a moment.'});
  embedSaveBusy = true;
  try {
    const result = await act('addon.act', {addon:req.addon, verb:'save', target:req.target, value:req.revision, text:req.text});
    const answer = result.ok ? result.state?.act_answer : null;
    const a = answer && answer.addon === req.addon && answer.answer && typeof answer.answer === 'object' ? answer.answer : null;
    if (result.ok && a && typeof a.revision === 'string' && EMBED_SAVE_REV.test(a.revision)) reply({type:'orch.save.done', revision:a.revision, changed:a.changed !== false, ...embedSaveCount(a)});
    else reply({type:'orch.save.failed', error:result.ok ? 'orch did not confirm the save. Open it again to check.' : String(result.text || '').slice(0, 300), stale:result.status === 409});
  } finally { embedSaveBusy = false; }
}
addEventListener('message', e => { const req = embedSaveRequest(e); if (req) runEmbedSave(req); });

// Ask another workspace at a stop (Factory, 816 A): modelled on the idea box. The shown shipped add-on page names a
// target ("<order>:s<N>:<workspace>:<items>"); the dashboard runs that add-on's `ask` act (a person's click with this
// page's session) and tells the page whether it went out. Same origin and shipped-frame fences as orch.idea.
const EMBED_ASK_TARGET = /^t_[a-z0-9]{6,16}:s[1-9][0-9]{0,3}:ws_[a-z0-9]{6,32}:(-|[0-9]{1,2}(,[0-9]{1,2}){0,11})$/;
function embedAskRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.ask') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (typeof data.target !== 'string' || !EMBED_ASK_TARGET.test(data.target)) return null;
  return {...shown, id:data.id, target:data.target, clicked:personClicked()};
}
let embedAskBusy = false;  // one ask at a time: a second click while sending is dropped
async function fileEmbedAsk(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.ask.failed', error:NO_CLICK});
  if (embedAskBusy) return;
  embedAskBusy = true;
  try {
    const result = await act('addon.act', {addon:req.addon, verb:'ask', target:req.target});
    const answer = result.ok ? result.state?.act_answer : null;
    const state = answer && answer.addon === req.addon ? answer.answer?.state : null;
    if (state === 'delivered' || state === 'queued') reply({type:'orch.ask.done', state});
    else if (state === 'partial') reply({type:'orch.ask.done', state, said:String(answer.answer?.said || '').slice(0, 300)});
    else reply({type:'orch.ask.failed', error:result.ok ? 'orch did not confirm that it was sent.' : String(result.text || '').slice(0, 300)});
  } finally { embedAskBusy = false; }
}
addEventListener('message', e => { const req = embedAskRequest(e); if (req) fileEmbedAsk(req); });

// Start on a parked Factory order (ORCH-277): the shown shipped add-on page names one of ITS orders. The dashboard runs
// that add-on's `start` act (a person's click with this page's session), which asks the same proposal again, then
// opens that new question in its own card: the person's Start there is what starts the run, never this click.
function embedStartRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.start') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (typeof data.order !== 'string' || !EMBED_TICKET.test(data.order)) return null;
  return {...shown, id:data.id, order:data.order, clicked:personClicked()};
}
let embedStartBusy = false;  // one start at a time
async function startEmbedOrder(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.start.failed', error:NO_CLICK});
  if (embedStartBusy) return;
  embedStartBusy = true;
  try {
    const t = ticketOf(req.order);
    if (t && (!t.ext || typeof t.ext !== 'object' || !t.ext[req.addon])) return reply({type:'orch.start.failed', error:'Only this page\u2019s own orders can be started here.'});
    const result = await act('addon.act', {addon:req.addon, verb:'start', target:req.order});
    const answer = result.ok ? result.state?.act_answer : null;
    const question = answer && answer.addon === req.addon ? answer.answer?.question : null;
    if (typeof question !== 'string' || !EMBED_QUESTION.test(question)) return reply({type:'orch.start.failed', error:result.ok ? '' : String(result.text || '').slice(0, 300)});
    reply({type:'orch.start.done', question});
    openEmbedQuestion({ticket:req.order, question, frame:req.frame});
  } finally { embedStartBusy = false; }
}
addEventListener('message', e => { const req = embedStartRequest(e); if (req) startEmbedOrder(req); });

// Plan the run / Ask for changes on a Factory draft: the shown shipped add-on page names a ticket of ITS OWN (one that
// carries that add-on's data) and the words. The dashboard sends them as the person's message with its own proven op
// (`run.send`, the same click as writing to the agent on the ticket page) and, when no agent works on it, starts one
// (`run.start`). Both need this page's session: never an agent's request or a foreign frame's.
const EMBED_SEND_MAX = 2000;
function embedSendRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.send') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (typeof data.ticket !== 'string' || !EMBED_TICKET.test(data.ticket) || typeof data.text !== 'string') return null;
  const t = ticketOf(data.ticket);
  if (!t || t.id !== data.ticket || !t.ext || typeof t.ext !== 'object' || !t.ext[shown.addon]) return null;  // only its own tickets
  const text = data.text.replace(IDEA_HIDDEN, m => m === '\n' ? '\n' : ' ').trim();
  if (!text) return null;
  return {...shown, id:data.id, ticket:data.ticket, text, clicked:personClicked()};
}
let embedSendBusy = false;  // one message at a time: a second click while sending is dropped
async function sendEmbedMessage(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.send.failed', error:NO_CLICK});  // sending and starting a helper: a click
  if (req.text.length > EMBED_SEND_MAX) return reply({type:'orch.send.failed', error:'That is too long (at most ' + EMBED_SEND_MAX + ' characters).'});
  if (embedSendBusy) return;
  embedSendBusy = true;
  try {
    const r = await sendAndStart(req.ticket, req.text);
    reply(r.ok ? {type:'orch.send.done', ticket:req.ticket, delivered:r.delivered, queued:r.queued, started:r.started, busy:r.busy} : {type:'orch.send.failed', error:r.error});
  } finally { embedSendBusy = false; }
}
// The person's words to the agent on a ticket (`run.send`), and an agent started when none is on it (`run.start`):
// the Factory page's Plan the run / Ask for changes, and the same buttons on Home and Review (ORCH-479).
// {ok, delivered, queued, started, busy} or {ok:false, error}.
async function sendAndStart(ticket, text) {
  const sent = await act('run.send', {ticket, text});
  if (!sent.ok) return {ok:false, error:String(sent.text || '').slice(0, 300)};
  // orch says what it did: delivered to the agent now, or queued for it (an id). Anything else was not saved.
  const r = sent.state?.send_result;
  const delivered = !!r && Number.isInteger(r.delivered) && r.delivered > 0;
  const queued = !!r && typeof r.id === 'string' && r.id !== '';
  if (!delivered && !queued) return {ok:false, error:'orch did not confirm that your message was saved. Nothing was sent.'};
  // Start an agent only when orch says nothing is on the ticket (state "none"): a live session took or keeps the
  // words itself, and a second start would only be refused (422) and toast an error.
  const nothingOn = r.state === 'none' && !delivered;
  const started = nothingOn ? await act('run.start', {ticket}) : null;
  // busy: a helper is on the ticket, or every helper place is in use and the start waits in line (act: queued)
  return {ok:true, delivered, queued, started:!!started?.ok, busy:!nothingOn || !!started?.queued};
}
addEventListener('message', e => { const req = embedSendRequest(e); if (req) sendEmbedMessage(req); });

// Start helper on a Factory order whose helper stopped before the first draft (ORCH-5051): the shown shipped add-on page
// names a ticket of ITS OWN and the dashboard runs `run.start`, the same start as Start helper on the ticket page.
function embedRunRequest(e) {
  const data = e && e.data;
  if (!data || typeof data !== 'object' || data.type !== 'orch.run') return null;
  const shown = shippedFrame(e);
  if (!shown || typeof data.id !== 'string' || !EMBED_IDEA_ID.test(data.id)) return null;
  if (typeof data.ticket !== 'string' || !EMBED_TICKET.test(data.ticket)) return null;
  const t = ticketOf(data.ticket);
  if (!t || t.id !== data.ticket || !t.ext || typeof t.ext !== 'object' || !t.ext[shown.addon]) return null;  // only its own tickets
  return {...shown, id:data.id, ticket:data.ticket, clicked:personClicked()};
}
let embedRunBusy = false;  // one start at a time
async function startEmbedHelper(req) {
  const reply = msg => { try { req.frame.contentWindow?.postMessage({...msg, id:req.id}, '*'); } catch (_) { /* The page was left. */ } };
  if (!req.clicked) return reply({type:'orch.run.failed', error:NO_CLICK});
  if (embedRunBusy) return reply({type:'orch.run.failed', error:'Another helper is starting. Try again in a moment.'});
  embedRunBusy = true;
  try {
    const r = await act('run.start', {ticket:req.ticket}, {quiet:true});  // the add-on page says what went wrong
    reply(r.ok || r.queued ? {type:'orch.run.done', ticket:req.ticket, queued:!!r.queued} : {type:'orch.run.failed', error:String(r.text || '').slice(0, 300)});
  } finally { embedRunBusy = false; }
}
addEventListener('message', e => { const req = embedRunRequest(e); if (req) startEmbedHelper(req); });

// The Services add-on owns the process state. Read its CLI list; never infer running from a saved port.
const ticketServiceRead = {at:0, pending:false, rows:[], error:false};
function ticketPreviewServices(t) {
  if (snapshot || !array(state.addons).some(a => a.name === 'services' && a.active !== false)) return null;
  const data = ticketServiceRead;
  if (!data.pending && Date.now() - data.at > 15000) {
    data.pending = true;
    fetch('/api/addon-read?addon=services&verb=list', {cache:'no-store'}).then(r => {
      if (!r.ok) throw new Error('read');
      return r.json();
    }).then(out => { data.rows = array(out.services); data.error = false; })
      .catch(() => { data.error = true; })
      .finally(() => { data.pending = false; data.at = Date.now(); render(); });
  }
  const rows = data.rows.filter(s => typeof s.made_by?.ticket === 'string' && [t.id, t.key].includes(s.made_by.ticket) && s.state === 'running' && Number.isInteger(s.port) && s.port > 0 && s.port <= 65535);
  if (!rows.length && !data.error) return null;
  return h('section', {className:'card pad stack-sm', 'data-key':'ticket-previews'}, h('h2', {}, 'Running previews'),
    data.error ? h('p', {role:'status'}, 'Could not refresh previews. Open Services to check what is running.') : null,
    data.error ? h('a', {className:'btn outline sm', href:'#addon/services'}, 'Open Services') : null,
    rows.map(s => {
      const address = window.FileViewer?.webUrl(s.url);
      // A configured address is used as given; otherwise the dashboard host on the service's own port (ORCH-2512).
      const url = new URL(address || location.origin); if (!address) { url.protocol = 'http:'; url.port = String(s.port); url.pathname = '/'; url.search = ''; url.hash = ''; }
      return h('div', {className:'row between', 'data-key':'preview-' + s.id}, h('span', {}, clean(s.name)),
        h('a', {className:'btn outline sm', href:url.href, target:'_blank', rel:'noopener noreferrer', 'aria-label':'Open ' + clean(s.name)}, 'Open'));
    }));
}
