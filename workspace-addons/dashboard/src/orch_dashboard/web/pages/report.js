'use strict';
// "Report a problem": the button in the top bar of every page, its dialog (one text box for what happened and what you
// expected, added pictures and files, and one short block of tick boxes: a picture of the page, ticket text, send to the
// admin) and the "Report ready" answer with the checks. The dialog fits the window: its title and buttons stay in view
// and only the middle scrolls (W-060, kit class dialog-fit). A click beside it does nothing (O-02, kit/overlay.js).
// A switch at the top makes the same report a feature wish (owner 16 Nov, ORCH-81): other words, no page picture or
// ticket text by default, and no hand-off to a helper (a wish is sorted first, never started blindly).
// Sharing starts on for a connected relay; the person can untick "Send this report":
// then the same report goes to that relay's admin. The hand-off to a helper puts one line into the helper chat's
// message box; it never sends it by itself.
// Pictures (ORCH-3013): orch's secret check reads text, never what a picture shows, and a screenshot once carried a
// live key to the relay. So the dialog always says so under the picker, and an added picture is sent only when the
// person ticks that no password or key is visible in it; unticked, the report goes without it and says so.
const reportUi = {busy:false, draft:null};  // draft: what was typed when the dialog closed without a report (Escape), kept for the next open (ORCH-242)
// The one text box and the report's own fields (unchanged, so `orch report` and the dashboard write the same report): up
// to 600 characters are the note; a longer text keeps its start as the note and goes whole into "more details".
const REPORT_NOTE = 600, REPORT_TEXT = 4000;
const reportWords = text => {
  const t = String(text || '').trim();
  return {note:t.slice(0, REPORT_NOTE) || undefined, more:t.length > REPORT_NOTE ? t.slice(0, REPORT_TEXT) : undefined};
};
const REPORT_FILES = 10, REPORT_FILE_BYTES = 8 * 1024 * 1024, REPORT_FILES_BYTES = 25 * 1024 * 1024;
// The connected relay's host name, or '' (no relay, not turned on, not connected: the dialog then never mentions it).
function reportRelay() {
  const relay = array(state.settings?.addons).find(a => a.name === 'relay');  // the Settings rows carry the connection
  if (!relay?.active || !relay.detail?.connected) return '';
  return clean(String(relay.detail.address || '').replace(/^https?:\/\//, '').split('/')[0]) || 'your Relay';
}
const reportBase64 = file => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result).slice(String(reader.result).indexOf(',') + 1)); reader.onerror = () => reject(reader.error);
  reader.readAsDataURL(file);
});
const reportSize = n => n >= 1024 * 1024 ? (n / 1024 / 1024).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
// An added file orch cannot read as plain text, decided as the server decides it (orch's relay_problems.cannot_read:
// a NUL byte, a PDF, or not UTF-8), never by the browser's type: a .txt or .log is text/plain whatever its bytes are,
// and a Windows log in UTF-16 or Windows-1252 is held back by the server like a picture (ORCH-5600).
function reportCannotRead(bytes) {
  if (bytes.includes(0)) return true;
  let i = 0;
  while (i < bytes.length && (bytes[i] === 32 || (bytes[i] >= 9 && bytes[i] <= 13))) i++;
  if (String.fromCharCode(...bytes.subarray(i, i + 5)) === '%PDF-') return true;
  try { new TextDecoder('utf-8', {fatal:true}).decode(bytes); } catch (_) { return true; }
  return false;
}
// The word for the added files that stay or need the tick: a log is never called a picture (ORCH-5600).
const reportIsPicture = name => /\.(png|jpe?g|gif|webp|bmp|heic|heif|tiff?|avif|svg)$/i.test(String(name || ''));
const reportAddedWord = names => {
  const pictures = names.filter(reportIsPicture).length;
  return pictures === names.length ? 'pictures' : pictures ? 'pictures and files' : 'files';
};
// The added pictures and files: a button, the list with Remove, paste and drop anywhere in the dialog.
function reportFiles(d, changed = () => {}) {
  const files = [];
  const unread = new Map();  // file -> orch cannot read it, once its bytes are looked at
  const look = async file => {
    try { unread.set(file, reportCannotRead(new Uint8Array(await file.arrayBuffer()))); } catch (_) { return; }  // not readable here: its type decides
    changed();
  };
  const list = h('ul', {className:'report-checks stack-sm', 'aria-label':'Added files', 'data-key':'report-files'});
  const error = h('p', {className:'bad', role:'alert', 'data-key':'report-files-error'}); error.hidden = true;
  const picker = h('input', {type:'file', multiple:true, 'data-key':'report-picker'}); picker.hidden = true;
  const draw = () => list.replaceChildren(...files.map(f => h('li', {className:'report-check'},
    h('span', {className:'grow'}, clean(f.name), ' ', h('span', {className:'meta'}, reportSize(f.size))),
    button('Remove', 'ghost xs', () => { files.splice(files.indexOf(f), 1); draw(); changed(); }))));
  const add = incoming => {
    const refused = [];
    for (const file of incoming) {
      const total = files.reduce((n, f) => n + f.size, 0);
      if (files.length >= REPORT_FILES) refused.push(file.name + ': a report takes at most ' + REPORT_FILES + ' files');
      else if (file.size > REPORT_FILE_BYTES) refused.push(file.name + ': bigger than 8 MB');
      else if (total + file.size > REPORT_FILES_BYTES) refused.push(file.name + ': the files are bigger than 25 MB together');
      else { files.push(file); look(file); }
    }
    error.textContent = refused.join('\n'); error.hidden = !refused.length;
    draw(); changed();
  };
  picker.addEventListener('change', () => { add(Array.from(picker.files)); picker.value = ''; });
  d.addEventListener('paste', event => {
    const pasted = window.UI?.pastedFiles?.(event) || [];  // a pasted screenshot: same path as a picked file
    if (pasted.length) { event.preventDefault(); add(pasted); }
  });
  d.addEventListener('dragover', event => { if (Array.from(event.dataTransfer?.types || []).includes('Files')) event.preventDefault(); });
  d.addEventListener('drop', event => { if (event.dataTransfer?.files.length) { event.preventDefault(); add(Array.from(event.dataTransfer.files)); } });
  const pick = h('button', {type:'button', className:'btn outline sm', 'data-key':'report-add-files'}, 'Add pictures or files');
  pick.addEventListener('click', () => picker.click());
  const warning = h('p', {className:'meta', 'data-key':'report-files-warning'}, h('span', {className:'dot-warn'}), ' orch cannot read what a picture shows. Make sure no password or key is visible in a picture you add.');
  const nodes = [h('div', {className:'row'}, pick, h('span', {className:'meta'}, 'Pick, drop or paste them. Up to 10.')), warning, picker, list, error];
  // pictures: the names of the added files orch cannot read as text (until a file's bytes are read, its type decides)
  return {nodes, read:async () => Promise.all(files.map(async f => ({name:f.name, data:await reportBase64(f)}))), count:() => files.length,
    pictures:() => files.filter(f => unread.has(f) ? unread.get(f) : !/^text\//.test(f.type || '')).map(f => f.name)};
}
function reportScope() {
  const r = route();
  if (r.kind === 'ticket') {
    const t = ticketOf(r.id);
    if (t) return {ticket:t.id, label:clean(t.key || t.title) || 'this ticket'};
  }
  if (r.kind === 'page' || r.kind === 'addon') return {addon:r.id, label:addonLabel(addons().find(a => a.name === r.id))};
  return {label:'this workspace'};
}
// The page as it is now, for the helper: no scripts or styles, every typed value masked, add-on frames and pictures
// left out. (A real screenshot needs a library; this snapshot needs none.) Taken when the dialog opens, so it is the
// screen the person reports, not the one the page redrew to while they typed (ORCH-1117: the saved page held the
// whole add-on list that their picture showed empty). The first line says when and how big the window was.
function reportPageSnapshot() {
  const clone = document.documentElement.cloneNode(true);
  clone.querySelectorAll('script,style,link,dialog,iframe,img,video,audio,canvas').forEach(n => n.remove());
  clone.querySelectorAll('input,textarea,select').forEach(n => {
    n.removeAttribute('value'); n.removeAttribute('placeholder');
    if (n.tagName === 'INPUT') n.setAttribute('value', '[masked]'); else n.textContent = '[masked]';
  });
  clone.querySelectorAll('[contenteditable]').forEach(n => { n.textContent = '[masked]'; });
  // the page's own data-* hooks (data-key="heading") say nothing to a helper and read like "key=value" to the secret check
  clone.querySelectorAll('*').forEach(n => { for (const name of n.getAttributeNames()) if (name.startsWith('data-')) n.removeAttribute(name); });
  const seen = '<!-- orch: the page when Report a problem was opened, ' + new Date().toISOString() + '; window ' + window.innerWidth + 'x' + window.innerHeight +
    ' px, scrolled ' + Math.round(window.scrollX) + ',' + Math.round(window.scrollY) + ', zoom ' + Math.round((window.devicePixelRatio || 1) * 100) + '% -->';
  return ('<!doctype html>\n' + seen + '\n<!-- orch: drawn: ' + reportDrawn().replace(/--/g, '- -') + ' -->\n' + clone.outerHTML).slice(0, 1500000);
}
// What the window really drew when the dialog opened (ORCH-2580). Twice the person's picture showed Settings > Add-ons
// blank under the tabs (one thin line) while the saved page held the whole list; the page alone cannot tell "not in
// the page", "no size" and "covered" apart. One line: the shown tab panel (or the page), its box and look, its first
// part's box, and what is on top at the panel's start and at the window's middle. Names only: no text, no data-*.
function reportDrawn(doc = document, win = window) {
  try {
    const name = n => !n || !n.tagName ? 'nothing' : n.tagName.toLowerCase() + (n.id ? '#' + n.id : '')
      + (typeof n.className === 'string' && n.className.trim() ? '.' + n.className.trim().split(/\s+/).slice(0, 3).join('.') : '');
    const box = n => { const b = n.getBoundingClientRect(); return Math.round(b.width) + 'x' + Math.round(b.height) + ' at ' + Math.round(b.left) + ',' + Math.round(b.top); };
    const main = doc.querySelector('main');
    const panel = main?.querySelector('[role=tabpanel]:not([hidden])') || main;
    if (!panel) return 'no page';
    const b = panel.getBoundingClientRect(), cs = win.getComputedStyle(panel), first = panel.firstElementChild;
    const top = (x, y) => { const n = doc.elementFromPoint(x, y); return name(n) + (n && !panel.contains(n) ? ' (outside it)' : ''); };
    return name(panel) + ' ' + box(panel) + ', ' + panel.children.length + ' parts, display ' + cs.display + ', opacity ' + cs.opacity + ', visibility ' + cs.visibility
      + '; first part ' + (first ? name(first) + ' ' + box(first) : 'none') + '; on top at its start: ' + top(b.left + 24, b.top + 12)
      + '; at the window middle: ' + top(win.innerWidth / 2, win.innerHeight / 2);
  } catch (_) {
    return 'unknown';
  }
}
// The checks' own names are ids; the good news line reads them as plain words.
const REPORT_NAMES = {clock_skew:'Clock', dead_lock_holder:'Locks', diag_dropped:'Problem log', disk_low:'Disk space', hook_lines_missing:'Helper reminders',
  no_heartbeat:'Helper heartbeat', run_gone_ticket_working:'Running helper', ticket_op_refused:'Ticket changes', waiting_for_permission:'Permissions',
  addon_terminal_env:'Add-ons', idle_working_no_question:'Stopped helpers', workspace_folder_moved:'Workspace folder', relay_refused:'Refused messages', relay_unhandled:'Arrived messages', relay_unreachable:'Relay connection'};
const reportName = id => REPORT_NAMES[id] || capitalise(String(id || '').replace(/_/g, ' '));
// ORCH-4020 (owner picked draft C): the health check is about the whole workspace, not about the report, so it
// stands apart and is sorted by what to do. Each problem says in one line what to do, with at most one button; a
// problem the person cannot and need not fix (the relay refused a read mark) goes under Nothing to do.
const REPORT_TICKET = /\bt_[a-z0-9]{4,16}\b/;
const reportTicketOf = c => (array(c.evidence).map(e => String(e).match(REPORT_TICKET)).find(Boolean) || [])[0];
const reportContacts = () => ({label:'Open ' + String(addons().find(a => a.name === 'relay')?.label || 'Contacts'), href:'#addon/relay'});
const reportTicketLink = c => { const id = reportTicketOf(c); return id ? {label:'Open ticket', href:href(id)} : null; };
const REPORT_TODO = {
  idle_working_no_question:{todo:'Open the ticket and start the helper again, or set its status.', link:reportTicketLink},
  run_gone_ticket_working:{todo:'Open the ticket and start the helper again, or set its status.', link:reportTicketLink},
  no_heartbeat:{todo:'Open the ticket and look at what its helper does.', link:reportTicketLink},
  waiting_for_permission:{todo:'A helper waits for your yes. Open its ticket.', link:reportTicketLink},
  relay_unreachable:{fact:'Messages to other workspaces and phones are not going out', todo:'Look at the messages that wait to go out.', link:reportContacts},
  relay_unhandled:{todo:'Look at the messages from other workspaces.', link:reportContacts},
  disk_low:{todo:'Free some space on this computer.'},
  relay_refused:{fact:'The relay turned down some messages', harmless:'Harmless: the relay works.'},
};
const reportFact = c => capitalise(clean(REPORT_TODO[c.name]?.fact || c.fact || reportName(c.name))).replace(/[.\s]+$/, '');
function reportNeedsRow(c) {
  const ask = 'Ask a helper to investigate: it reads this report.';
  const how = REPORT_TODO[c.name] || {todo:ask};
  const link = how.link ? how.link(c) : null;  // no ticket named in the evidence: no button, and no word about one
  return h('div', {className:'banner attn', 'data-key':'report-needs'}, h('div', {className:'grow'}, h('strong', {}, reportFact(c) + '.'), h('p', {}, how.link && !link ? ask : how.todo)),
    link ? h('a', {className:'btn outline sm', href:link.href, 'data-key':'report-needs-open'}, link.label) : null);
}
const reportQuiet = (dot, text) => h('li', {className:'report-check muted'}, h('span', {className:dot + ' report-dot'}), h('span', {}, text));
// Needs you first, then Nothing to do (harmless problems, what could not be checked, the good news in one line).
function reportChecks(checks) {
  const by = v => checks.filter(c => c.verdict === v);
  const problems = by('problem'), harmless = problems.filter(c => REPORT_TODO[c.name]?.harmless), needs = problems.filter(c => !harmless.includes(c));
  const notChecked = by('cannot_check').map(c => reportName(c.name)), okNames = by('ok').map(c => reportName(c.name));
  if (!checks.length) return null;
  const quiet = [...harmless.map(c => reportQuiet('dot-off', reportFact(c) + '. ' + REPORT_TODO[c.name].harmless)),
    notChecked.length ? reportQuiet('dot-off', 'Couldn’t check: ' + notChecked.join(', ') + '.') : null,
    okNames.length ? reportQuiet('dot-ok', 'OK: ' + okNames.join(', ') + '.') : null].filter(Boolean);
  return h('section', {className:'report-health stack-sm', 'data-key':'report-checks', 'aria-label':'Health check of this workspace'},
    h('div', {}, h('p', {}, h('strong', {}, 'Health check of this workspace')), h('p', {className:'meta'}, 'Not about your report. Checked just now.')),
    ...(needs.length ? [h('p', {className:'eyebrow report-group'}, 'Needs you ', h('span', {className:'chip warning'}, String(needs.length))), ...needs.map(reportNeedsRow)]
      : [h('p', {className:'report-group', 'data-key':'report-nothing'}, h('span', {className:notChecked.length ? 'dot-off' : 'dot-ok'}),
        notChecked.length ? ' No problem found in what could be checked.' : ' Nothing needs you.')]),
    quiet.length ? h('p', {className:'eyebrow report-group'}, 'Nothing to do') : null,
    quiet.length ? h('ul', {className:'report-checks stack-sm'}, ...quiet) : null);
}
function reportOpen() {
  if (snapshot || reportUi.busy) return;
  const scope = reportScope();
  const seen = reportPageSnapshot();  // before the dialog: what the person is looking at
  const {d, actions} = dialog('Report a problem', 'dialog report-dialog dialog-fit', 'report');
  const body = h('div', {className:'stack-sm dialog-body'});
  // One box for all the words (W-060 C): what happened and what was expected, as the person would say it.
  const happened = h('textarea', {className:'input', rows:4, maxLength:REPORT_TEXT, 'data-key':'report-happened'});
  const picture = h('input', {type:'checkbox', 'data-key':'report-picture'}); picture.checked = true;
  const content = h('input', {type:'checkbox', 'data-key':'report-content'}); content.checked = true;
  const relay = reportRelay();
  const share = h('input', {type:'checkbox', 'data-key':'report-share'}); share.checked = !!relay;
  // Starts unticked every time: only the person can say what their pictures show.
  const looked = h('input', {type:'checkbox', 'data-key':'report-looked'});
  const lookedWords = h('span', {});
  const lookedRow = h('label', {className:'check-label', 'data-key':'report-looked-row'}, looked, lookedWords);
  lookedRow.hidden = true;
  const picturesLeft = h('p', {className:'meta', 'data-key':'report-pictures-stay'});
  picturesLeft.hidden = true;
  const pictures = () => {  // the tick only matters when a picture (or a file orch cannot read) would leave this computer
    const names = added.pictures(), word = reportAddedWord(names);
    lookedWords.textContent = ' Send the added ' + word + ' too: I checked that no password or key is visible in them';
    picturesLeft.textContent = 'Without that tick the report is sent without the added ' + word + '. They stay on this computer.';
    lookedRow.hidden = !(relay && share.checked && names.length);
    if (lookedRow.hidden) looked.checked = false;
    picturesLeft.hidden = lookedRow.hidden || looked.checked;
  };
  const added = reportFiles(d, () => pictures());
  share.addEventListener('change', pictures); looked.addEventListener('change', pictures);
  // Every limited field shows its limit and how much is used (ORCH-242: the box used to cut text without a word).
  const counter = input => {
    const note = h('span', {className:'meta', 'data-key':'report-count'});
    const show = () => { note.textContent = input.value.length + ' / ' + input.maxLength; };
    input.addEventListener('input', show); show();
    return note;
  };
  const field = (label, input) => h('label', {className:'field'}, h('span', {}, h('span', {}, label), ' ', h('span', {className:'meta'}, '(optional)')), input, counter(input));
  const happenedField = field('What happened, and what did you expect?', happened);
  const sent = 'The report is saved in this workspace.' + (relay ? ' It is sent to the relay admin only if you tick "Send this report".' : '');
  const intro = h('p', {className:'muted', 'data-key':'report-intro'});
  const pictureRow = h('label', {className:'check-label'}, picture, ' Add a picture of this page');
  const contentRow = h('label', {className:'check-label'}, content, ' Include ticket text and helper conversation');
  const shareRow = relay ? h('label', {className:'check-label'}, share, h('span', {}, ' Send this report to the admin of ', h('strong', {}, relay))) : null;
  const hint = h('p', {className:'meta', 'data-key':'report-hint'});
  // The tick boxes as one short block (W-060 C): what goes into the report, and whether it leaves this computer.
  const include = h('fieldset', {className:'check-block', 'data-key':'report-include'}, h('legend', {className:'sr-only'}, 'What goes into the report'),
    ...[pictureRow, contentRow, shareRow, relay ? lookedRow : null, relay ? picturesLeft : null, hint].filter(Boolean));
  let about = 'problem';
  const words = () => {  // the same dialog for both kinds; only the words and the defaults change
    const wish = about === 'feature';
    intro.replaceChildren(...(wish ? ['', sent]
      : ['orch saves what happened around ', h('strong', {}, scope.label), ' since the helper started. ', sent]));
    happenedField.firstChild.firstChild.textContent = wish ? 'What do you want, and why would it help?' : 'What happened, and what did you expect?';
    happened.placeholder = wish ? 'For example: a dark look for the dashboard, easier to read at night' : 'For example: stuck since 10:00, nothing happens. I expected the newsletter to be sent.';
    picture.checked = content.checked = !wish;
    for (const n of [pictureRow, contentRow]) n.hidden = wish;
    hint.textContent = [wish ? '' : 'The picture can show ticket text.', relay ? 'The admin and the workspaces they choose can read a sent report.' : ''].filter(Boolean).join(' ');
    hint.hidden = !hint.textContent;
    include.hidden = wish && !relay;  // a wish with no relay has no box to tick
  };
  const kind = h('div', {className:'segmented', role:'radiogroup', 'aria-label':'What is it?', 'data-key':'report-about'},
    [['problem', 'A problem'], ['feature', 'A feature wish']].map(([value, label]) => {
      const input = h('input', {type:'radio', name:'report-about', value});
      input.checked = value === about;
      input.onchange = () => { about = value; words(); };
      return h('label', {}, input, h('span', {}, label));
    }));
  words();
  const draft = reportUi.draft;
  if (draft) {  // the text from a closed dialog comes back
    happened.value = draft.happened;
    if (draft.about !== about) { about = draft.about; words(); for (const r of kind.querySelectorAll('input')) r.checked = r.value === about; }
    happened.dispatchEvent(new Event('input'));
  }
  const keep = () => { reportUi.draft = {happened:happened.value, about}; };
  happened.addEventListener('input', keep);
  kind.addEventListener('change', keep);
  body.append(kind, intro, happenedField, ...added.nodes, include);
  const create = button('Create report', 'primary', async () => {
    reportUi.busy = true;
    create.disabled = true; actions.querySelectorAll('button').forEach(b => { b.disabled = true; });
    const bar = h('div', {className:'progress', role:'progressbar', 'aria-label':'Collecting'}, h('span', {}));
    bar.firstChild.style.setProperty('--value', '60%');
    const sharing = !!relay && share.checked;
    body.replaceChildren(h('p', {role:'status'}, sharing ? 'Collecting and sending…' : 'Collecting…'), bar, h('p', {className:'meta'}, 'This page, the ticket, the helper and add-ons'));
    let result = null, failure = 'The report could not be made. Please try again.';
    try {
      const payload = {ticket:scope.ticket, addon:scope.addon, ...reportWords(happened.value), files:added.count() ? await added.read() : undefined, share:sharing || undefined,
        looked:(sharing && looked.checked) || undefined,
        content:content.checked, page:picture.checked && content.checked ? seen : undefined, about};
      const res = await fetch('/api/diag/report', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
      if (res.ok) result = await res.json(); else failure = window.DashHelpers.scrubText(window.DashHelpers.answerText(res.status, await res.text(), failure)) || failure;
    } catch (_) { /* the plain failure text stands */ }
    reportUi.busy = false;
    if (result) reportUi.draft = null;  // made: the next dialog starts empty
    if (!d.isConnected) return;
    if (!result) { window.orch.toast(failure, 'error'); await window.orch.close(d); return; }
    reportReady(d, actions, body, {...result, looked:sharing && looked.checked});
  });
  actions.append(create);
  d.append(body, actions);
  window.orch.open(d);
  happened.focus();
}
function reportReady(d, actions, body, result) {
  // Settings counts the reports: read the state again (a new report folder does not change the cached state by itself)
  fetch('/api/state?fresh=1', {cache:'no-store'}).then(r => r.ok ? r.json() : null).then(next => { if (next) accept(next); }).catch(() => {});
  d.querySelector('h2').textContent = 'Report ready';
  const line = 'Investigate orch report ' + result.ref;
  const folder = h('button', {type:'button', className:'btn ghost sm', 'data-key':'report-folder'}, 'Open folder');
  folder.addEventListener('click', async () => {
    let out = null;
    try { const res = await fetch('/api/diag/open', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({ref:result.ref})}); if (res.ok) out = await res.json(); } catch (_) { /* below */ }
    if (out && out.opened) return;
    if (out && out.path && window.UI?.copyText && await window.UI.copyText(out.path)) window.orch.toast('Could not open it here. The folder path is copied.');
    else window.orch.toast('Could not open the folder.', 'error');
  });
  const copy = button('Copy', 'outline', async () => {
    const ok = window.UI?.copyText ? await window.UI.copyText(line) : false;
    window.orch.toast(ok ? 'Copied. Paste it to a helper.' : 'Could not copy. Select the line and copy it.', ok ? undefined : 'error');
  });
  if (result.about === 'feature') {  // a wish: saved (and maybe sent); nobody starts on it from here
    body.replaceChildren(...[h('p', {role:'status', 'data-key':'report-wish-saved'}, h('span', {className:'dot-ok'}), ' Your feature wish is saved in this workspace as ', h('strong', {}, String(result.ref || '')), '.'),
      reportShared(result), h('p', {className:'meta'}, folder)].filter(Boolean));  // replaceChildren writes a null as the word
    actions.replaceChildren(button('Close', 'primary', () => window.orch.close(d)));
    actions.querySelector('.btn.primary')?.focus();
    return;
  }
  // Say plainly that it is saved and under which name, first (ORCH-89: a quick look only saw "Collecting…").
  const saved = h('p', {role:'status', 'data-key':'report-saved'}, h('span', {className:'dot-ok'}), ' Saved in this workspace as ', h('strong', {}, String(result.ref || '')), '. ', folder);  // not clean(): it drops the ticket id inside a ref
  // Your report first (saved, sent or why not, the line for a helper); the workspace's health check apart under it.
  body.replaceChildren(...[saved, reportShared(result),
    h('p', {className:'report-sub'}, h('strong', {}, 'Give it to a helper'), ' ', h('span', {className:'muted'}, 'Paste this into a helper chat:')),
    h('div', {className:'row'}, h('input', {type:'text', className:'input grow', readOnly:true, value:line, 'aria-label':'Line for a helper', 'data-key':'report-line'}), copy),
    reportChecks(array(result.checks))].filter(Boolean));  // replaceChildren writes a null as the word
  actions.replaceChildren(button('Close', 'outline', () => window.orch.close(d)),
    button('Ask a helper to investigate', 'primary', async () => { await window.orch.close(d); chatPrefill(line); }));
  actions.querySelector('.btn.primary')?.focus();
}
// What happened to "Send this report": sent, or why not with one button to try again (the report itself is kept).
function reportShared(result) {
  if (result.shared) {
    const names = array(result.stayed), stayed = names.length;  // added pictures and files orch cannot read that nobody ticked as looked at: kept here, not sent
    const one = stayed === 1 && reportIsPicture(names[0]) ? 'picture' : 'file';
    return h('p', {role:'status', 'data-key':'report-shared'}, h('span', {className:'dot-ok'}), ' Sent to the admin of ', h('strong', {}, clean(result.shared.to)), '.',
      stayed ? ' Without ' + (stayed === 1 ? 'the added ' + one + ': it' : 'the ' + stayed + ' added ' + reportAddedWord(names) + ': they') + ' stayed on this computer.' : '');
  }
  if (!result.share_error) return null;
  const box = h('div', {className:'stack-sm', 'data-key':'report-share-failed'});
  const again = button('Try again', 'outline sm', async () => {
    again.disabled = true;
    let out = null, why = 'The report could not be sent. Please try again.';
    try {
      const res = await fetch('/api/diag/share', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({ref:result.ref, looked:result.looked || undefined})});
      if (res.ok) out = await res.json(); else why = window.DashHelpers.scrubText(window.DashHelpers.answerText(res.status, await res.text(), why)) || why;
    } catch (_) { /* the plain failure text stands */ }
    if (out?.shared) box.replaceWith(reportShared(out));
    else { box.firstChild.textContent = 'Not sent: ' + why; again.disabled = false; }
  });
  box.append(h('p', {className:'bad', role:'alert'}, 'Not sent: ' + clean(result.share_error)), h('div', {className:'row'}, again, h('span', {className:'meta'}, 'The report is saved in this workspace.')));
  return box;
}
// The same in-page hand-off as Factory's idea box: the line lands in the helper chat's message box (an empty one; a
// draft you already typed is kept) and the person presses Send. Nothing is read from a URL.
function chatPrefill(text) {
  chatOpenAgent();
  if (!(chatUi.drafts.chat || '').trim()) chatUi.drafts.chat = String(text).slice(0, 500);
  render();
  const field = document.querySelector('.chat-page .chat-draft');
  if (field) { field.value = chatUi.drafts.chat; field.focus(); }
}
