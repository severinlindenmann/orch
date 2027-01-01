'use strict';
// ORCH-5235 (the owner's pick A): Settings > Computers, "In a customer's network", under the spare computers. Shown only
// while the network-reach add-on is on (R1.1); before the first customer it is one empty card with its one step (ORCH-6705,
// the owner's pick A). Data: GET
// /api/reach (`orch network-reach status`, the owner's session only); every click is one reach.* op, the add-on's own
// command. The state of the switch is what the customer's computer told; only that computer decides.
// Mockup: workspace-addons/dashboard/mockup/settings/settings-spare.html.

const reachUi = {data:null, loading:false, at:0, failed:false, again:false, timer:0};
const reachOn = () => array(state?.settings?.addons).some(a => a && a.name === 'network-reach' && a.active === true);
const reachHere = () => route().kind === 'settings' && settingsTab === 'computers' && reachOn();

function reachLoad(force = false) {
  if (reachUi.loading && force) reachUi.again = true;  // a click while a read runs: that answer may be from before
  if (snapshot || typeof fetch !== 'function' || reachUi.loading || (!force && (reachUi.data || settingsAskedJustNow(reachUi)))) return;
  reachUi.loading = true; reachUi.at = Date.now();
  fetch('/api/reach', {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(d => {
    reachUi.loading = false; reachUi.failed = !d;
    if (d) reachUi.data = d;
    if (reachUi.again) { reachUi.again = false; reachLoad(true); }
    if (route().kind === 'settings') render();
    reachNext();
  });
}
// While the page is open it looks again: soon when a person waits for the other side's code, else twice a minute.
function reachNext() {
  clearTimeout(reachUi.timer);
  const list = array(reachUi.data?.customers);
  if (!list.length || !reachHere()) return;
  reachUi.timer = setTimeout(() => {
    if (!reachHere()) return;
    if (document.visibilityState === 'hidden') reachNext(); else reachLoad(true);
  }, list.some(c => c.ok_counts && !c.checked) ? 4000 : 30000);
}
async function reachSend(op, args, done) {
  const result = await settingsSend(op, args, 'reach');
  if (result.ok && done) window.orch.toast(done, 'ok');
  reachLoad(true);
  return result;
}

const REACH_WHY = {
  bad_request:'orch there did not understand it; update orch on both sides', wrong_kind:'that computer shares its computing power',
  off:'switched off there', ended:'the time for this ticket was over', not_listed:'an address is not on the customer’s list',
  no_login:'a login is not stored on the customer’s computer', busy:'another command still ran', timeout:'it took too long and was stopped',
  no_sandbox:'that computer could not close the command off', too_big:'more than 25 MB came out',
  interrupted:'cut off; it is not known how far it got', upload_failed:'it ran, but its output did not get through', relay:'the relay did not take it',
};
// [tone, word, why]. No answer is never a plain failure: the command may have run, so nothing here offers it again.
function reachResult(r) {
  // ORCH-6916: "done" is only that it ran to its end; its exit number says whether it went well
  if (r.state === 'done') return r.exit ? ['danger', 'Failed', 'it ended with an error'] : ['success', 'Done', ''];
  if (r.state === 'open') return ['outline', 'Running', 'no answer yet'];
  if (r.state === 'no_answer') return ['warning', 'No answer', 'it is not known whether it ran'];
  if (r.state === 'unreadable') return ['warning', 'Not readable', 'it was answered, but the answer cannot be read here'];
  const why = REACH_WHY[r.reason] || '';
  return r.state === 'refused' ? ['warning', 'Refused', why] : r.state === 'cancelled' ? ['warning', 'Stopped', why] : ['danger', 'Failed', why];
}
const reachDay = v => window.UI.stamp(v, {time:false});
// [tone, word, since] of one customer, the first thing that stops it.
function reachState(c, away) {
  if (c.ok_back_ms) return ['danger', 'Ok taken back', reachDay(new Date(c.ok_back_ms).toISOString())];
  if (!c.ok_counts) return ['danger', 'Ok ended', reachDay(c.ok_until)];
  if (away) return ['outline', 'Not known now', ''];
  if (!c.joined) return ['warning', 'Not connected yet', ''];
  if (!c.checked) return ['warning', 'Codes not compared', ''];
  if (c.switch?.on === false) return ['outline', 'Switched off', 'by the customer' + (c.switch.since ? ', since ' + reachDay(c.switch.since) : '')];
  if (!c.answers) return ['warning', 'Cannot be reached', c.last_seen ? 'since ' + window.UI.stamp(c.last_seen) : ''];
  return c.switch ? ['success', 'On', c.last_seen ? 'answered ' + age(c.last_seen) : ''] : ['outline', 'Connected', ''];
}
function reachButton(text, kind, key, label, click) {
  const b = button(text, kind + ' sm', click);
  b.dataset.key = key;
  b.setAttribute('aria-label', label);
  b.disabled = settingsBusy.has('reach');
  return b;
}
function reachBanner(c, away) {
  const box = (tone, title, text, action) => h('div', {className:'card-row'}, h('div', {className:'banner grow ' + tone},
    h('div', {className:'grow'}, settingsText('strong', {}, title), ' ', settingsText('span', {}, text)), action));
  const name = c.customer;
  if (c.ok_back_ms || !c.ok_counts) return box('error', 'Nothing runs there any more.', c.ok_from + ' gave the last ok. Ask for a new one, then add it here.',
    reachButton('Add the new ok', 'outline', 'reach-ok-' + name, 'Add the new ok of ' + name, () => reachOk(c)));
  if (away) return null;
  if (!c.joined) return box('attn', 'Its computer has not joined yet.', 'A code works once, for 30 minutes.',
    reachButton('New code', 'outline', 'reach-code-' + name, 'New code for ' + name, () => reachCode(name)));
  if (!c.checked && c.code_a) return box('attn', 'Read this code out by phone: ' + c.code_a.slice(0, 3) + ' ' + c.code_a.slice(3) + '.', 'Their computer then shows a second code. Ask for it.',
    reachButton('Enter their code', 'outline', 'reach-check-' + name, 'Enter the code of ' + name, () => reachCheck(name)));
  if (!c.checked) return box('attn', 'Compare two codes by phone.', 'Ask the person at that computer to run “orch-reach check”. The first code then shows here.');
  if (!c.answers && c.switch?.on !== false) return box('attn', 'Commands can’t run there now.', 'Ask ' + c.ok_from + ' whether the computer is on and has internet.',
    reachButton('Check again', 'outline', 'reach-again-' + name, 'Check ' + name + ' again', () => { reachLoad(true); render(); }));
  return null;
}
const reachRow = (label, value, action) => h('div', {className:'setting-row'}, h('div', {className:'row-label'}, label), h('div', {className:'row-value'}, value), action ? h('div', {className:'row-action'}, action) : null);
// ORCH-6609: a person allows a ticket here, as `orch network-reach allow` does. Only tickets the add-on would take: open, of
// this workspace, not allowed yet; the ones being worked on first.
function reachTickets(d) {
  const taken = new Set(array(d.allowed).map(a => a.ticket)), now = t => ['active', 'waiting'].includes(t.status) ? 0 : 1;
  const theirs = r => r?.origin === 'workspace' || String(r?.from || '').startsWith('ws_');
  return tickets().filter(t => t.status !== 'done' && !t.general && !t.manager && !taken.has(t.id) && !theirs(t.ext?.relay))
    .sort((a, b) => now(a) - now(b) || String(b.updated_at || '').localeCompare(String(a.updated_at || '')));
}
function reachAllow(c, d) {
  const pick = h('select', {className:'input', name:'ticket', required:''}, reachTickets(d).map(t => h('option', {value:t.id}, [window.DashHelpers.ticketKey(t), clean(t.title)].filter(Boolean).join(' '))));
  spareForm('Allow a ticket', [['Ticket', pick, 'Ends when the ticket is done, in 7 days at the latest.']],
    'Its helper can then run commands at ' + c.customer + ', only to ' + array(c.addresses).join(', ') + '.', 'Allow',
    () => reachSend('reach.allow', {ticket:pick.value, customer:c.customer}, 'Allowed.'));
}
function reachCustomer(c, d) {
  const [tone, word, since] = reachState(c, d.away), name = c.customer;
  const allowed = array(d.allowed).filter(a => a.customer === name), runs = array(d.commands).filter(r => r.customer === name);
  const allow = c.ok_counts && c.checked && reachTickets(d).length ? reachButton('Allow a ticket', 'outline', 'reach-allow-' + name, 'Allow a ticket at ' + name, () => reachAllow(c, d)) : null;
  const link = (id, text) => h('a', {href:'#ticket/' + encodeURIComponent(id)}, text);
  return h('section', {className:'card', 'aria-label':name, 'data-key':'reach-' + name},
    h('div', {className:'card-h'}, h('h4', {}, name), h('span', {className:'chip ' + tone}, word), since ? settingsText('span', {className:'meta'}, since) : null),
    reachBanner(c, d.away),
    allowed.length ? [allowed.map(a => reachRow('Allowed for', [link(a.ticket, a.key + (a.title ? ' ' + a.title : '')),
      settingsText('p', {className:'meta'}, 'Allowed by ' + a.by + '. Ends when the ticket is done, ' + window.UI.stamp(new Date(a.ends_ms).toISOString()) + ' at the latest.')],
      reachButton('End now', 'outline', 'reach-end-' + a.ticket, 'End network reach for ' + a.key + ' now', () => reachSend('reach.end', {ticket:a.ticket}, 'Ended for ' + a.key + '.')))),
      allow ? reachRow('Another ticket', settingsText('span', {className:'muted'}, 'Each ticket needs your ok.'), allow) : null]
      : reachRow('Allowed for', settingsText('span', {className:'muted'}, c.ok_counts ? 'No ticket. When a helper needs it, the ticket asks you.' : 'No ticket.'), allow),
    reachRow('Customer’s ok', [(c.ok_back_ms ? 'Taken back ' + reachDay(new Date(c.ok_back_ms).toISOString()) : (c.ok_counts ? 'Until ' : 'Ended ') + reachDay(c.ok_until)),
      settingsText('p', {className:'meta'}, 'From ' + c.ok_from + ', ' + reachDay(c.ok_date))],
      reachButton('Open file', 'ghost', 'reach-file-' + name, 'Open the ok of ' + name, () => reachFile(c))),
    reachRow('May reach', [settingsText('span', {className:'mono'}, array(c.addresses).join(', ')), settingsText('p', {className:'meta'}, 'Named in the ok. The customer keeps the final list on their computer.')]),
    reachRow('Computer', c.computer ? settingsText('span', {}, c.computer) : settingsText('span', {className:'muted'}, 'None yet'),
      reachButton('Remove', 'ghost', 'reach-remove-' + name, 'Remove the computer of ' + name, () => settingsConfirm('Remove ' + name + '?',
        'Nothing runs there any more. The ok and what came back stay in this workspace.', '', 'Remove', async () => { await reachSend('reach.remove', {customer:name}, 'Removed.'); }, 'danger'))),
    runs.length ? [h('div', {className:'card-h row between'}, h('h5', {}, 'Last commands'), settingsText('span', {className:'meta'}, 'Every command is on its ticket')),
      runs.map(r => { const [t, w, why] = reachResult(r); return h('div', {className:'card-row', 'data-key':'reach-run-' + r.id},
        h('div', {className:'grow'}, settingsText('p', {className:'mono'}, r.command),
          h('p', {className:'meta'}, window.UI.stamp(new Date(r.at_ms).toISOString()) + ' · ', link(r.ticket, r.key), why ? ' · ' + why : '')),
        h('span', {className:'chip ' + t}, w)); })] : null);
}

async function reachFile(c) {
  const res = await fetch('/api/reach/ok?customer=' + encodeURIComponent(c.customer), {cache:'no-store'}).catch(() => null);
  if (!res?.ok || /json/.test(res.headers.get('Content-Type') || '')) { window.orch.toast('The file could not be opened. Reload the page and try again.', 'error'); return; }
  const a = h('a', {download:c.ok_name || 'ok'});
  a.href = URL.createObjectURL(await res.blob());
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}
function reachOkForm(c) {
  const date = new Date(), two = n => String(n).padStart(2, '0'), today = date.getFullYear() + '-' + two(date.getMonth() + 1) + '-' + two(date.getDate());
  const input = (name, more = {}) => h('input', {className:'input', name, required:'', autocomplete:'off', ...more});
  const customer = input('customer', {maxlength:'60', placeholder:'Muster AG'});
  const file = input('file', {type:'file'}), from = input('from', {maxlength:'120', value:c?.ok_from || ''});
  const given = input('date', {type:'date', max:today}), until = input('until', {type:'date', min:today});
  const addresses = h('textarea', {className:'input', name:'addresses', required:'', rows:'3', spellcheck:'false', placeholder:'db.intern:5432'});
  addresses.value = array(c?.addresses).join('\n');
  return {
    fields:[...(c ? [] : [['Customer', customer, '']]), ['Written ok', file, 'The customer’s letter or mail. It stays in this workspace.'], ['Who gave it', from, ''],
      ['Given on', given, ''], ['Last day', until, 'At most 12 months after it was given.'], ['Addresses it names', addresses, 'One on each line, with its port.']],
    args:async () => {
      const f = file.files[0], data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).replace(/^[^,]*,/, '')); r.onerror = () => no(r.error); r.readAsDataURL(f); });
      return {customer:c ? c.customer : customer.value.trim(), from:from.value.trim(), date:given.value, until:until.value,
        addresses:addresses.value.split(/[\s,]+/).filter(Boolean), file:{name:f.name, data}};
    },
  };
}
async function reachOkSend(form, op, done) {
  let args;
  try { args = await form.args(); } catch (_) { window.orch.toast('The file could not be read. Choose it again.', 'error'); return {ok:false}; }
  return reachSend(op, args, done);
}
function reachAdd() {
  const form = reachOkForm(null);
  spareForm('Add a customer computer', form.fields, '', 'Add customer', async () => {
    const result = await reachOkSend(form, 'reach.add', '');
    if (result.ok) setTimeout(() => reachJoin(result.state?.reach), 0);  // after the form is gone
    return result;
  });
}
function reachOk(c) {
  const form = reachOkForm(c);
  spareForm('New ok of ' + c.customer, form.fields, 'Tickets allowed under the old ok have to be allowed again.', 'Add the new ok', () => reachOkSend(form, 'reach.ok', 'New ok added.'));
}
async function reachCode(name) {
  const result = await reachSend('reach.code', {customer:name}, '');
  if (result.ok) reachJoin(result.state?.reach);
}
// What the customer's person types there. The code is shown once and never again.
function reachJoin(got) {
  if (!got?.code) return;
  const {d, actions} = dialog('Connect the customer’s computer', 'dialog', 'settings-other');
  const text = 'orch-reach join ' + got.relay + ' ' + got.code + '\norch-reach check';
  actions.firstChild.textContent = 'Close';
  actions.append(button('Copy', 'primary', () => copyText(text)));
  d.append(h('div', {className:'stack'}, settingsText('p', {}, 'Send these two lines only to the person at that computer (Linux). They work once, for 30 minutes.'),
    settingsText('pre', {className:'code-block', 'data-key':'reach-join'}, text),
    settingsText('p', {className:'meta'}, 'Then compare two codes with them by phone: the first one shows on this page.')), actions);
  window.orch.open(d);
}
function reachCheck(name) {
  const code = h('input', {className:'input', name:'code', required:'', maxlength:'9', inputmode:'numeric', autocomplete:'off', placeholder:'123 456'});
  spareForm('The code of ' + name, [['Their code', code, 'As they read it to you. One try: a wrong code starts again there.']], '', 'Compare',
    async () => { const r = await reachSend('reach.check', {code:code.value.trim()}, 'Both codes match.'); return {ok:true, was:r.ok}; });
}

// Before the first customer. The way to the customer's computer is the relay: without one, connecting it is the step.
function reachFirst() {
  const phone = addons().find(a => a.dashboard?.panel === 'phone'), relay = !!phone && relayInfo(phone).connected;  // as the Phone page
  const step = relay ? button('Add customer computer', 'outline sm', reachAdd)
    : h('a', {className:'btn outline sm', href:'#settings/phone', 'data-key':'reach-relay'}, 'Open Relay settings');
  if (relay) { step.dataset.key = 'reach-add'; step.disabled = settingsBusy.has('reach'); }
  return h('div', {className:'card'}, h('div', {className:'empty-state', 'data-key':'reach-none'}, settingsText('strong', {}, 'No customer computer yet'),
    settingsText('p', {}, 'A helper can then use a tool that only answers inside a customer’s network. ' + (relay ? 'You need the customer’s written ok.' : 'Connect the relay first.')), step));
}
function settingsReach() {
  if (!reachOn()) return null;
  reachLoad();
  const d = reachUi.data, list = array(d?.customers);
  if (!list.length) {
    // not known yet, or not the owner: nothing. A list that was not read is never "none yet".
    if (d ? d.owner_only : !reachUi.failed) return null;
    return h('div', {className:'stack', 'data-key':'reach-list'}, h('h3', {className:'set-sub'}, 'In a customer’s network'),
      d ? reachFirst() : h('div', {className:'card'}, settingsLoadFailed('reach', 'The customer computers could not be loaded.', () => { reachLoad(true); render(); }, reachUi.loading)));
  }
  const add = button('Add customer computer', 'outline sm', reachAdd);
  add.dataset.key = 'reach-add';
  add.disabled = settingsBusy.has('reach');
  return h('div', {className:'stack', 'data-key':'reach-list'},
    h('div', {className:'row between'}, h('h3', {className:'set-sub'}, 'In a customer’s network'), add),
    settingsText('p', {className:'meta'}, 'Helpers run single commands there, only for a ticket you allowed. These computers never take build work.'),
    d.away ? settingsText('p', {className:'meta warn', role:'status', 'data-key':'reach-away'}, 'The relay cannot be reached now. This is what was known before.') : null,
    reachUi.failed ? settingsText('p', {className:'meta warn', role:'alert'}, 'This list could not be refreshed. Reload the page.') : null,
    list.map(c => reachCustomer(c, d)));
}
