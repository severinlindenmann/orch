'use strict';
// ORCH-6409: Settings > Computers (its second half: settings-reach.js). What `python -m orch.spare add/remove/list/use` did, as clicks. The list and
// the choices come from GET /api/spare (the owner's session only); every change is one spare.* op, which the core
// takes only from a signed-in person. Each computer is asked over ssh on a click, after Add, and while sending is on
// (ORCH-6711: an address that cannot be reached shows at once, not days later).
// Mockup: workspace-addons/dashboard/mockup/settings/settings-spare.html.

const SPARE_RISK = 'This key is sent to your spare computers. A helper there works without asking and can read it.';
const spareUi = {data:null, loading:false, at:0, failed:false, checking:false, ask:false, turn:0};

// The list comes at once; whether each computer can be reached (`check`) takes ssh up to a minute, so it follows.
// Only the newest question counts: an answer from before a change is dropped, and the check is asked again.
function spareLoad(force = false, check = false) {
  if (snapshot || typeof fetch !== 'function' || (!force && (spareUi.loading || spareUi.data || settingsAskedJustNow(spareUi)))) return;
  const turn = ++spareUi.turn;
  spareUi.loading = true; spareUi.checking = check; spareUi.at = Date.now();
  if (check) spareUi.ask = true;
  fetch('/api/spare' + (check ? '?check=1' : ''), {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(d => {
    if (turn !== spareUi.turn) return;
    spareUi.loading = false; spareUi.checking = false;
    spareUi.failed = !d;
    if (check) spareUi.ask = false;
    if (d) spareUi.data = check ? d : spareKeep(d);
    const rows = array(d?.computers);
    if (!check && rows.length && (spareUi.ask || (d.chosen?.on && rows.some(c => !c.line)))) spareLoad(true, true);
    if (route().kind === 'settings') render();
  });
}
// The plain list says nothing about reach: what the last check said stays, for a computer that did not change. Not the
// swap: it depends on the other entries, so only a new check may offer it.
function spareKeep(d) {
  const before = array(spareUi.data?.computers);
  return {...d, computers:array(d.computers).map(c => ({...before.find(x => x.name === c.name && x.ssh === c.ssh && x.sessions === c.sessions), swap:false, ...c}))};
}
async function spareSend(op, args, done) {
  const result = await settingsSend(op, args, 'spare');
  if (result.ok && done) window.orch.toast(done, 'ok');
  if (result.ok && op === 'spare.add') spareUi.ask = true;
  spareLoad(true);
  return result;
}

// A dialog with fields: it stays open when the change is refused, so nothing typed is lost.
function spareForm(title, fields, lead, label, send) {
  const {d, actions} = dialog(title, 'dialog', 'settings-other');
  const ok = h('button', {type:'submit', className:'btn primary'}, label);
  actions.append(ok);
  const form = h('form', {className:'stack'}, lead ? settingsText('p', {}, lead) : null,
    fields.map(([name, control, hint, wrong]) => h('label', {className:'field'}, name, control, hint ? settingsText('span', {className:'meta'}, hint) : null, wrong || null)), actions);
  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (ok.disabled) return;
    ok.disabled = true;
    const result = await send();
    ok.disabled = false;
    if (result.ok) await window.orch.close(d);
  });
  d.append(form);
  window.orch.open(d);
  setTimeout(() => form.querySelector('input,select')?.focus(), 0);
}
function spareAdd() {
  const name = h('input', {className:'input', name:'name', required:'', maxlength:'40', pattern:'[a-z][a-z0-9\\-]*', autocomplete:'off', spellcheck:'false', placeholder:'spare-mac'});
  const host = h('input', {className:'input', name:'ssh', required:'', maxlength:'100', autocomplete:'off', spellcheck:'false', placeholder:'spare-mac.local'});
  const most = h('select', {className:'input', name:'sessions'}, [1, 2, 3, 4, 5, 6, 8, 10].map(n => h('option', {value:String(n)}, String(n))));
  most.value = '2';
  // ORCH-6918: a short name on the list is said at its field; the core refuses it too (a list that is older than this page's)
  const wrong = h('span', {className:'meta bad', role:'alert', id:'spare-name-error', hidden:true});
  const taken = on => {
    wrong.hidden = !on;
    wrong.textContent = on ? name.value.trim() + ' is on the list already. Pick another name or remove it first.' : '';
    if (on) { name.setAttribute('aria-invalid', 'true'); name.setAttribute('aria-describedby', wrong.id); name.focus(); }
    else { name.removeAttribute('aria-invalid'); name.removeAttribute('aria-describedby'); }
  };
  name.addEventListener('input', () => taken(false));
  spareForm('Add a spare computer', [
    ['Short name', name, 'Small letters, digits and dashes.', wrong],
    ['Address', host, 'What ssh reaches it by, without asking for a password.'],
    ['Helpers at once', most, ''],
  ], '', 'Add computer', () => array(spareUi.data?.computers).some(c => c.name === name.value.trim()) ? (taken(true), {ok:false}) : spareSend('spare.add', {name:name.value.trim(), ssh:host.value.trim(), sessions:Number(most.value)}, 'Added.'));
}
function spareChoose() {
  const d = spareUi.data, now = d.chosen || {};
  const pick = (name, values, value) => {
    const s = h('select', {className:'input', name, required:''}, values.map(v => h('option', {value:v}, v)));
    if (values.includes(value)) s.value = value;
    return s;
  };
  const key = pick('key', array(d.keys), now.key), account = pick('account', array(d.accounts), now.account);
  const project = array(d.projects).length ? pick('project', d.projects, now.project) : null;
  const base = h('input', {className:'input', name:'base', maxlength:'100', autocomplete:'off', spellcheck:'false', value:now.base || '', placeholder:'the current branch'});
  spareForm('Choose the sign-in', [
    ['Key', key, 'The sign-in your helper uses there.'],
    ['Account', account, 'orch checks its limit before each start.'],
    ...(project ? [['Project', project, '']] : []),
    ['Branch', base, 'Work starts from it and goes back into it. Leave empty if unsure.'],
  ], SPARE_RISK, 'Save and switch on', () => spareSend('spare.use', {
    key:key.value, account:account.value, ...(project ? {project:project.value} : {}), ...(base.value.trim() ? {base:base.value.trim()} : {}),
  }, 'Switched on.'));
}
function spareToggle() {
  const chosen = spareUi.data?.chosen;
  if (chosen?.on) return spareSend('spare.off', {}, 'Switched off.');
  if (!chosen) return spareChoose();
  return settingsConfirm('Switch spare computers on?', SPARE_RISK, '', 'Switch on', async () => { await spareSend('spare.on', {}, 'Switched on.'); });
}
// The short name was typed as the address and the address as the short name: the person's click turns them round.
async function spareSwap(c) {
  const added = await spareSend('spare.add', {name:c.ssh, ssh:c.name, sessions:c.sessions});
  if (added.ok) await spareSend('spare.remove', {name:c.name}, 'Swapped.');
}
function spareSwapRow(c) {
  const b = button('Swap them', 'outline sm', () => spareSwap(c));
  b.dataset.key = 'spare-swap-' + c.name;
  b.disabled = settingsBusy.has('spare');
  return h('div', {className:'row'}, settingsText('p', {className:'meta'}, 'The short name ' + c.name + ' can be reached as an address. Were the two mixed up?'), b);
}
function spareComputer(c) {
  const rm = button('Remove', 'ghost sm', () => settingsConfirm('Remove ' + c.name + '?', 'orch sends nothing to it any more. Nothing on it is deleted.', '', 'Remove',
    async () => { await spareSend('spare.remove', {name:c.name}, 'Removed.'); }, 'danger'));
  rm.dataset.key = 'spare-remove-' + c.name;
  rm.setAttribute('aria-label', 'Remove ' + c.name);
  return h('div', {className:'card-row', 'data-key':'spare-row-' + c.name},
    h('div', {className:'grow'},
      h('p', {}, settingsText('strong', {}, c.name), c.line ? ' ' : null, c.line ? h('span', {className:'chip ' + (c.room ? 'success' : 'warning')}, c.room ? 'Has room' : c.line.startsWith('not reached') ? 'Not reached' : 'No room') : spareUi.checking ? settingsText('span', {className:'meta'}, ' Checking…') : null),
      settingsText('p', {className:'meta'}, c.ssh + ' · up to ' + c.sessions + ' at once'),
      c.help ? settingsText('p', {role:'status', 'data-key':'spare-help-' + c.name}, c.help) : null,
      c.line ? settingsText('p', {className:'meta'}, c.line) : null,
      c.swap ? spareSwapRow(c) : null),
    rm);
}
function settingsSparePage() {
  spareLoad();
  const d = spareUi.data;
  if (!d) return [h('div', {className:'card'}, spareUi.failed
    ? settingsLoadFailed('spare', 'The spare computers could not be loaded.', () => { spareUi.failed = false; spareLoad(true); render(); })
    : h('div', {className:'card-row'}, h('div', {className:'grow'}, aboutLoading('Loading the spare computers…', 2, 'spare-loading'))))];
  if (d.owner_only) return [h('div', {className:'card'}, h('div', {className:'card-row'}, settingsText('p', {className:'meta'}, 'Only the owner sees the spare computers.')))];
  const computers = array(d.computers), chosen = d.chosen, on = chosen?.on === true && computers.length > 0, busy = settingsBusy.has('spare');
  const lost = on && computers.every(c => c.help);
  const can = computers.length && array(d.accounts).length && array(d.keys).length;
  const why = !computers.length ? 'Add a computer first.' : !array(d.keys).length ? 'No sign-in key is stored in this workspace yet.' : !array(d.accounts).length ? 'Usage shows no account yet.' : '';
  const toggle = h('button', {type:'button', className:'switch', role:'switch', 'aria-label':'Send waiting build tickets', 'aria-checked':chosen?.on === true, 'data-key':'spare-switch', disabled:busy || (!chosen?.on && !can)});
  toggle.addEventListener('click', spareToggle);
  const choose = button(chosen ? 'Change' : 'Choose', 'outline sm', spareChoose);
  choose.dataset.key = 'spare-choose';
  choose.disabled = busy || !can;
  const check = button(spareUi.checking ? 'Checking…' : 'Check room', 'outline sm', () => { spareLoad(true, true); render(); });
  check.dataset.key = 'spare-check';
  check.disabled = spareUi.loading || !computers.length;
  const add = button('Add computer', 'primary sm', spareAdd);
  add.dataset.key = 'spare-add';
  add.disabled = busy;
  return [
    h('div', {className:'card', 'data-key':'spare-sending'},
      h('div', {className:'card-row'},
        h('div', {className:'grow'}, h('h3', {}, 'Send waiting build tickets'),
          settingsText('p', {className:'meta'}, 'When every helper place here is taken, a build ticket goes to a spare computer.'),
          chosen?.on && !on ? settingsText('p', {className:'meta warn'}, 'On, but there is no computer to send to.')
            : lost ? settingsText('p', {className:'meta warn', role:'status', 'data-key':'spare-lost'}, 'On, but nothing is sent: no computer on the list can be reached.') : why ? settingsText('p', {className:'meta'}, why) : null),
        h('span', {className:'switch-text', 'aria-hidden':'true'}, chosen?.on ? 'On' : 'Off'), toggle),
      h('div', {className:'card-row'},
        h('div', {className:'grow'}, h('h3', {}, 'Sign-in'),
          settingsText('p', {className:'meta', 'data-key':'spare-chosen'}, chosen ? 'Key ' + chosen.key + ' · account ' + chosen.account : 'Not chosen yet.')),
        choose)),
    h('div', {className:'stack', 'data-key':'spare-list'},
      h('div', {className:'row between'}, h('h3', {className:'set-sub'}, 'Your spare computers'), h('div', {className:'row'}, check, add)),
      h('div', {className:'card'}, computers.length ? computers.map(spareComputer)
        : h('div', {className:'card-row'}, settingsText('p', {className:'meta'}, 'No spare computer yet.')))),
    spareUi.failed ? settingsText('p', {className:'meta warn', role:'alert'}, 'This list could not be refreshed. Reload the page.') : null,
    array(d.notes).map(n => settingsText('p', {className:'meta warn'}, n)),
    typeof settingsReach === 'function' ? settingsReach() : null,
  ].flat().filter(Boolean);
}
