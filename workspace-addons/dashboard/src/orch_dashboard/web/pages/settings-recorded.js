'use strict';
// ORCH-4795 (owner picked draft A, 22 Dec): Settings › This workspace, What helpers did. What orch records belongs to
// orch itself, so how long it is kept, what is shared and deleting one ticket's details live here, whether or not the
// Usage page that shows the counts is on. The settings keep their names (insights.*) and values; they save at once
// through setting.set, a delete through record.delete after one look at what goes.
const RD_KEEP = [['30', '30 days'], ['90', '90 days'], ['365', '365 days']];
const RD_MAX = [['512', '512 MB'], ['1024', '1 GB'], ['2048', '2 GB'], ['4096', '4 GB']];
const RD_BLOCKED = {off_by_admin:'Your admin switched this off.', not_connected:'This workspace is not connected to your organisation, so nothing is shared.'};
const RD_TICKETS = 200;  // the newest tickets in the list to delete from
let rdTicket = '';
const rdBusy = key => snapshot || settingsBusy.has('set:' + key);
const rdNow = (key, saved) => settingsPending.has('set:' + key) ? settingsPending.get('set:' + key) : saved;
const rdSize = mb => mb >= 1024 ? Math.round(mb / 102.4) / 10 + ' GB' : mb + ' MB';
function rdRow(key, name, say, control) {
  return h('div', {className:'card-row', 'data-key':'set-row-' + key},
    h('div', {className:'grow'}, h('h3', {}, name, ' ', settingsSaving('set:' + key)), settingsText('p', {className:'meta'}, say)), control);
}
function rdPick(key, name, choices, saved) {
  const now = String(rdNow(key, saved));
  // a value set in the terminal is shown as it is, never as one of the choices
  const list = choices.some(c => c[0] === now) ? choices : [[now, key.endsWith('max_mb') ? rdSize(Number(now)) : now + ' days'], ...choices];
  const pick = h('select', {className:'input copies-max', 'aria-label':name, 'data-recorded':key, 'data-key':'set-pick-' + key, disabled:rdBusy(key)},
    list.map(([v, words]) => h('option', {value:v}, words)));
  pick.value = now;
  pick.onchange = () => { if (pick.value !== now && !rdBusy(key)) settingSave(key, pick.value); };
  return pick;
}
function rdSwitch(key, name, saved, blocked) {
  const on = rdNow(key, saved) === true && !blocked;
  const control = h('button', {type:'button', className:'switch', role:'switch', 'aria-label':name, 'aria-checked':on, 'data-key':'set-switch-' + key, disabled:rdBusy(key) || !!blocked});
  control.onclick = () => { if (!rdBusy(key)) settingSave(key, on ? 'off' : 'on', !on); };
  return [h('span', {className:'switch-text', 'aria-hidden':'true'}, on ? 'On' : 'Off'), control];
}
// The tickets a helper worked on, newest first; without run data every ticket.
function rdTickets() {
  const all = array(state.tickets).filter(t => t && t.id), ran = all.filter(t => state.runs?.[t.id]?.state);
  return (ran.length ? ran : all).slice().sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || ''))).slice(0, RD_TICKETS);
}
const rdName = t => [window.DashHelpers.ticketKey(t), clean(t.title)].filter(Boolean).join(' ');
function rdDelete(t) {
  settingsConfirm('Delete the details?', rdName(t) + ': what its helpers did, step by step, is deleted for good. The ticket and the counts stay.', '', 'Delete details', async () => {
    const result = await settingsSend('record.delete', {ticket:t.id}, 'record-delete');
    if (result?.ok) return () => { window.orch.toast('Details deleted: ' + rdName(t), 'ok'); };
  }, 'danger');
}
function rdDeleteRow() {
  const list = rdTickets();
  if (!list.length) return null;
  const chosen = list.find(t => t.id === rdTicket) || list[0];
  const pick = h('select', {className:'input', 'aria-label':'Ticket', 'data-key':'recorded-ticket'}, list.map(t => h('option', {value:t.id}, rdName(t))));
  pick.value = chosen.id;
  pick.onchange = () => { rdTicket = pick.value; };
  const go = h('button', {type:'button', className:'btn danger sm', 'data-key':'recorded-delete', disabled:settingsBusy.has('record-delete')}, 'Delete details');
  go.onclick = () => rdDelete(list.find(t => t.id === pick.value) || chosen);
  return namedSection('recorded-delete', 'Delete the details of one ticket', h('div', {className:'card'},
    h('div', {className:'card-row', 'data-key':'set-row-recorded-delete'},
      h('div', {className:'grow'}, h('h3', {}, 'Ticket'), settingsText('p', {className:'meta'}, 'Deletes what its helpers did, step by step. The ticket and the counts stay.')),
      h('div', {className:'acts recorded-delete'}, pick, go))));
}
function recordedSection(settings) {
  const r = settings?.recorded;
  if (!r || snapshot) return null;
  const blocked = RD_BLOCKED[r.share_blocked] || '';
  const usage = typeof addons === 'function' && addons().some(a => a.name === 'usage' && a.page);
  return [namedSection('recorded', 'What helpers did',
    h('p', {className:'meta'}, 'orch records what helpers do on this computer. ', usage ? [h('a', {href:'#addon/usage#work'}, 'The Usage page'), ' shows the counts. '] : 'The Usage add-on shows the counts. ', 'Passwords and keys are never recorded.'),
    h('div', {className:'card', 'data-key':'settings-card-recorded'},
      rdRow('insights.keep_days', 'Keep full details for', 'Older details go by themselves. The counts stay.', rdPick('insights.keep_days', 'Keep full details for', RD_KEEP, r.keep_days)),
      rdRow('insights.max_mb', 'Largest size of the details', (Number.isInteger(r.detail_mb) ? 'Now ' + rdSize(r.detail_mb) + '. ' : '') + 'The oldest go first.', rdPick('insights.max_mb', 'Largest size of the details', RD_MAX, r.max_mb)),
      rdRow('insights.share_counts', 'Share counts with your organisation', blocked || 'Only how often each skill and connection was used.', rdSwitch('insights.share_counts', 'Share counts with your organisation', r.share_counts, blocked)),
      rdRow('insights.share_names', 'Share names too', 'Also the names of your own skills and connections.', rdSwitch('insights.share_names', 'Share names too', r.share_names, blocked)))),
    rdDeleteRow()];
}
