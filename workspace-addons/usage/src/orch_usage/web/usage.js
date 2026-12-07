// The Usage page: accounts with their use, resets and rule; one limit over all accounts of a provider; adding an API
// credit or helper tool; switching by itself; today's helper starts per source (ORCH-660); the history.
// It only reads from its own server (GET api/page). Every change is a click the dashboard runs as the person:
// the page names a verb and a target (postMessage `orch.act`), the dashboard runs `orch usage act` and answers.
// All text is set with textContent; the look is the master kit only (no page sheet).
(() => {
  'use strict';
  const P = document.documentElement.dataset.prefix || '';
  const $ = id => document.getElementById(id);
  const embedded = window.parent !== window;
  const PERIOD = {'5h': 'per 5 hours', week: 'per week', month: 'per month', until: 'until a date'};
  const TYPE = {subscription: 'Subscription', 'api-key': 'API key', 'helper-tool': 'Helper tool'};
  const STATE = {'in-use': ['In use now', 'pill done'], ready: ['Ready', 'pill'], full: ['Full', 'pill needs'], limit: ['Over its limit', 'pill needs'], off: ['Off', 'pill'], missing: ['Not found', 'pill needs']};
  let model = null, busy = false;
  // The toast names what was saved: the account's name and the kind of change.
  const nameOf = target => model?.accounts.find(a => a.id === target.split(':')[0])?.label || 'Account';
  const WHAT = {limit: t => nameOf(t) + ': limit', period: t => nameOf(t) + ': what the limit counts', order: t => nameOf(t) + ': order',
    on: t => nameOf(t) + ': on', off: t => nameOf(t) + ': off', end: t => nameOf(t) + ': end', switching: () => 'Switching by itself',
    for: t => nameOf(t) + ': kinds of work', model: t => nameOf(t) + ': model', remove: t => nameOf(t) + ' removed',
    together: t => 'All ' + providerWord(t.split(':')[0]) + ' accounts together: limit', add: t => t.split(':').slice(6).join(':') + ' added',
    left: t => nameOf(t) + ': left now', check: t => nameOf(t) + ': checked', restore: t => removedName(t) + ' is back',
    share: () => 'How work is spread', switcher: t => t === 'follow' ? 'Follow' : 'Take over'};
  const removedName = id => model?.removed?.find(r => r.id === id)?.label || 'It';
  const providerWord = id => model?.providers?.find(p => p.id === id)?.label || id;

  function h(tag, props, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === 'className') n.className = v;
      else if (k === 'text') n.textContent = v;
      else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? '' : v);
    }
    n.append(...kids.flat().filter(x => x != null && x !== false));
    return n;
  }

  // ---- words for times: the kit's one date format (UI.stamp / UI.clock, this computer's time) ----
  const stamp = (v, o) => window.UI.stamp(v, o || {});
  function resetWords(iso, used) {
    if (!iso) return used ? '' : 'resets when used';
    const ms = new Date(iso) - Date.now();
    if (!(ms > 0)) return 'resets soon';
    if (ms < 86400000) {
      const m = Math.round(ms / 60000), hh = Math.floor(m / 60);
      return 'resets in ' + (hh ? hh + ' h ' : '') + (m % 60) + ' min';
    }
    return 'resets ' + stamp(iso);
  }
  const whenWords = iso => stamp(iso);
  const dateWords = iso => stamp(iso, {time: false});
  // A date choice with the kit's calendar (UI.date): a button that opens it, the value in a hidden field.
  // withTime: the calendar also takes an optional time; the value is then YYYY-MM-DD or YYYY-MM-DDTHH:MM.
  function datePick(label, value, onPick, withTime) {
    const field = h('input', {type: 'hidden', value: value || ''});
    const toggle = h('button', {type: 'button', className: 'btn outline sm', 'aria-label': label});
    field.addEventListener('change', () => { if (field.value) onPick(withTime ? field.value.slice(0, 16) : field.value.slice(0, 10)); });
    queueMicrotask(() => window.UI.date(field, toggle, null, withTime ? {time: true} : undefined));
    return {field, toggle, node: h('span', {className: 'row'}, field, toggle)};
  }
  const num = v => (Math.round(v * 100) / 100).toString();
  const amount = (v, unit) => unit === '$' ? '$' + num(v) : num(v) + '%';
  const day = iso => iso ? iso.slice(0, 10) : '';
  // dollars as the provider shows them: $73.40, $0.00; a spend under a cent keeps its digits ($0.0042)
  const usd = v => typeof v !== 'number' ? '?' : v > 0 && v < 0.01 ? '$' + v.toFixed(4) : '$' + v.toFixed(2);

  // ---- talking to the dashboard ----
  const asked = new Map();
  addEventListener('message', e => {
    const d = e.data;
    if ((e.origin !== location.origin && !(window.OrchFrame || {}).on) || e.source !== window.parent || !d || typeof d !== 'object' || !asked.has(d.id)) return;
    if (d.type === 'orch.act.done' || d.type === 'orch.save.done') asked.get(d.id)({ok: true, answer: d.answer});
    else if (d.type === 'orch.act.failed' || d.type === 'orch.save.failed') asked.get(d.id)({ok: false, error: typeof d.error === 'string' ? d.error.slice(0, 300) : ''});
  });
  // A model gateway's form (ORCH-2795): the dashboard's Save sends it to `orch usage act save` on stdin only, so the
  // token never reaches a command line, a log or an answer. Only right after the person's own click.
  function saveGateway(itemId, revision, form, control, done) {
    if (!embedded) { say('Open Usage from the dashboard to change it.', 'error'); return; }
    if (busy) return;
    busy = true;
    if (control) control.disabled = true;
    const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), b => (b % 36).toString(36)).join('');
    new Promise(resolve => {
      const timer = setTimeout(() => finish({ok: false, error: 'The dashboard did not answer. Reload the page and try again.'}), 60000);
      function finish(r) { clearTimeout(timer); asked.delete(id); resolve(r); }
      asked.set(id, finish);
      window.parent.postMessage({type: 'orch.save', id, target: itemId, revision, text: JSON.stringify(form), chan: (window.OrchFrame || {}).chan}, location.origin);
    }).then(async r => {
      busy = false;
      if (r.ok) say(done || ((form.label || 'Gateway') + ' saved. The check below says whether it works.'));
      else say(r.error || 'That could not be saved. Nothing was changed.', 'error');
      await load(true);
    });
  }
  function askDashboard(verb, target) {
    return new Promise(resolve => {
      const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), b => (b % 36).toString(36)).join('');
      const timer = setTimeout(() => finish({ok: false, error: 'The dashboard did not answer. Reload the page and try again.'}), 30000);
      function finish(r) { clearTimeout(timer); asked.delete(id); resolve(r); }
      asked.set(id, finish);
      // sandboxed frame: its own origin is opaque (location.origin is still the dashboard's address), so the dashboard checks this frame and its code (kit/frame.js), not an origin
      window.parent.postMessage({type: 'orch.act', id, verb, target, chan: (window.OrchFrame || {}).chan}, location.origin);
    });
  }
  function say(text, kind) {
    const live = $('local-feedback');
    live.textContent = text;
    if (window.UI?.toast) window.UI.toast(text, null, kind);
  }
  async function act(verb, target, control) {
    if (!embedded) { say('Open Usage from the dashboard to change it.', 'error'); return load(); }
    if (busy) return;
    busy = true;
    if (control) control.disabled = true;
    const r = await askDashboard(verb, target);
    busy = false;
    const what = WHAT[verb] ? WHAT[verb](target) : 'Change';
    if (r.ok) say(r.answer?.changed === false ? what + ': already like that.' : what + ' saved');
    else say(r.error || 'That could not be saved. Nothing was changed.', 'error');
    await load(true);
  }

  // ---- drawing ----
  function bar(b) {
    const used = typeof b.used === 'number' ? b.used : null;
    let pct = 0;
    if (used != null) pct = b.unit === '%' ? used : (b.limit ? used / b.limit * 100 : 0);
    pct = Math.max(0, Math.min(100, pct));
    const head = used == null ? 'not read yet' : amount(used, b.unit) + (b.estimated ? ' (estimated)' : '');
    const right = b.unit === '%' ? resetWords(b.resets_at, used) : (b.until ? 'ends ' + dateWords(b.until) : b.resets_at ? resetWords(b.resets_at, true) : '');
    const fill = h('span');
    fill.style.setProperty('--value', pct + '%');
    return h('div', {className: 'progress-labeled'},
      h('div', {className: 'progress-text'},
        h('span', {}, b.label + ' · ' + head + ' ', b.limit != null ? h('span', {className: 'meta', text: 'of ' + amount(b.limit, b.limit_unit)})
          : b.early != null ? h('span', {className: 'meta', text: 'switches at ' + num(b.early) + '% (default)'}) : null),
        h('span', {text: right})),
      h('div', {className: 'progress', role: 'progressbar', 'aria-label': b.label, 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(Math.round(pct))}, fill));
  }

  function limitRow(a, lim, isNew) {
    const period = lim ? lim.period : a.periods.find(p => !a.limits.some(l => l.period === p));
    const value = h('input', {className: 'input', inputmode: 'decimal', size: '6', value: lim ? num(lim.value) : '', placeholder: 'none', 'aria-label': 'Limit for ' + a.label + ', ' + PERIOD[period]});
    const until = datePick('Counts until, ' + a.label, lim?.until ? day(lim.until) : '', () => untilPicked());
    const untilField = h('div', {className: 'field meta', hidden: period !== 'until'}, 'Until', until.node);
    const select = h('select', {'aria-label': 'Counts for ' + a.label}, a.periods.map(p => h('option', {value: p, selected: p === period, disabled: p !== period && a.limits.some(l => l.period === p), text: PERIOD[p]})));
    const askRemove = go => {
      const box = h('span', {className: 'row', role: 'group', 'data-confirm': '', 'aria-label': 'Remove the limit of ' + a.label},
        h('span', {className: 'meta', text: 'Remove this limit?'}),
        h('button', {type: 'button', className: 'btn danger sm', onclick: go}, 'Remove'),
        h('button', {type: 'button', className: 'btn ghost sm', onclick: () => { value.value = lim ? num(lim.value) : ''; box.replaceWith(row); }}, 'Keep it'));
      row.replaceWith(box);
      box.querySelector('button').focus();
    };
    const saveValue = () => {
      const v = value.value.trim().replace(/\s+/g, '').replace(/[%$]/g, '');
      if (!v && (isNew || !lim)) return;
      if (v && !/^\d{1,7}(\.\d{1,4})?$/.test(v)) { value.setAttribute('aria-invalid', 'true'); return say('Write a number, like 90.', 'error'); }
      value.removeAttribute('aria-invalid');
      const p = select.value;
      if (p === 'until' && !until.field.value) return say('Pick the date it counts until.', 'error');
      if (lim && v && Number(v) === lim.value && p === lim.period) return;
      if (!v && lim) return askRemove(() => act('limit', a.id + ':' + p + ':none', value));
      act('limit', a.id + ':' + p + ':' + (v ? v + a.unit : 'none') + (p === 'until' ? ':' + day(until.field.value) : ''), value);
    };
    value.addEventListener('change', saveValue);
    select.addEventListener('change', () => {
      untilField.hidden = select.value !== 'until';
      if (select.value === 'until' && !until.field.value) return until.toggle.focus();
      if (!lim) return saveValue();
      act('period', a.id + ':' + lim.period + ':' + select.value + (select.value === 'until' ? ':' + day(until.field.value) : ''), select);
    });
    function untilPicked() {
      const d = day(until.field.value);
      if (!lim) return saveValue();
      act(lim.period === 'until' ? 'limit' : 'period', lim.period === 'until'
        ? a.id + ':until:' + num(lim.value) + a.unit + ':' + d
        : a.id + ':' + lim.period + ':until:' + d, until.toggle);
    }
    const row = h('div', {className: 'row'},
      h('label', {className: 'field meta'}, 'Limit in ' + a.unit, value),
      h('label', {className: 'field meta'}, 'Counts', select),
      untilField);
    // ORCH-3065: while the person types, what the new limit would mean for how long the work lasts (nothing saved)
    const hint = h('p', {className: 'meta', 'aria-live': 'polite', 'data-whatif': '', hidden: true});
    let timer = null, asking = 0;
    const tryIt = () => {
      clearTimeout(timer);
      const mine = ++asking;  // every edit makes an answer still on its way old: it is not shown
      const v = value.value.trim().replace(/\s+/g, '').replace(/[%$]/g, '');
      const p = select.value;
      if (!embedded || !v || !/^\d{1,7}(\.\d{1,4})?$/.test(v) || p === 'until' || (lim && Number(v) === lim.value && p === lim.period)) {
        hint.hidden = true;
        return;
      }
      timer = setTimeout(() => whatIf('limit', a.id + ':' + p + ':' + v + a.unit, hint, mine, () => asking), 400);
    };
    value.addEventListener('input', tryIt);
    select.addEventListener('change', () => { asking++; hint.hidden = true; });  // a new period saves at once
    return h('div', {className: 'stack'}, row, hint);
  }

  // What a change would do before it is saved: the server tries it on a copy (GET api/whatif writes nothing).
  async function whatIf(verb, target, hint, mine, latest) {
    try {
      const r = await fetch(P + '/api/whatif?verb=' + encodeURIComponent(verb) + '&target=' + encodeURIComponent(target), {cache: 'no-store'});
      const body = await r.json().catch(() => ({}));
      if (mine !== latest()) return;  // the person typed on: an older answer is not shown
      const text = r.ok ? body.text : body.error;
      hint.textContent = text ? (r.ok ? 'If you save this: ' + text : text) : '';
      hint.hidden = !text;
    } catch (e) {
      hint.hidden = true;
    }
  }

  // The rule's end: a day (to the end of that day) or a day and a time, in the workspace's time zone. The server
  // gives the end as the workspace's wall clock (ends_local), so the words match `orch usage list` on any device.
  function endRow(a) {
    const pick = datePick('End date and time for ' + a.label, a.ends_local || '', v => act('end', a.id + ':' + v, pick.toggle), true);
    pick.node.hidden = true;
    const reset = a.next_reset_local
      ? h('button', {type: 'button', className: 'btn ghost sm', onclick: e => act('end', a.id + ':reset', e.currentTarget)},
        'At its next reset (' + stamp(a.next_reset_local) + ')')
      : null;
    // an API credit or helper tool ends itself (credit_ends): it needs no limit for that; a subscription's end
    // ends its rule, so it needs one first
    const own = a.type !== 'subscription', can = own || a.limits.length > 0;
    if (a.ends) {
      return h('div', {className: 'row'},
        h('span', {className: 'pill', text: 'Ends ' + stamp(a.ends_local || a.ends)}),
        h('span', {className: 'meta', text: own ? 'From then on it is not used.' : a.falls_back ? 'Then the rule before it again.' : 'Then no limit.'}),
        h('button', {type: 'button', className: 'btn ghost sm', onclick: () => pick.toggle.click()}, 'Change the end'), pick.node,
        h('button', {type: 'button', className: 'btn ghost sm', onclick: e => act('end', a.id + ':none', e.currentTarget)}, 'Keep it, no end'));
    }
    // "Add an end" opens the kit's calendar at once: a day, and a time if wanted (no time: to the end of that day).
    const add = h('button', {type: 'button', className: 'btn ghost sm', disabled: !can || null,
      onclick: () => pick.toggle.click()}, 'Add an end');
    return h('div', {className: 'row'}, add, can ? reset : null, pick.node,
      can ? null : h('span', {className: 'meta', text: 'Set a limit first.'}));
  }

  const KINDS = [['lead', 'Lead'], ['code', 'Code'], ['reviews', 'Reviews'], ['builds', 'Builds'], ['scripts', 'Scripts'], ['helpers', 'Helpers']];

  function kindsRow(a) {
    // no kind picked = every kind of work may use it (as before kinds of work existed)
    const picked = new Set(a.for || []);
    const chips = KINDS.map(([k, word]) => h('button', {type: 'button', className: 'chip-btn' + (picked.has(k) ? ' sel' : ''),
      'aria-pressed': picked.has(k) ? 'true' : 'false', 'data-kind': k,
      onclick: e => {
        const next = new Set(picked);
        if (next.has(k)) next.delete(k); else next.add(k);
        const list = KINDS.map(x => x[0]).filter(x => next.has(x));
        act('for', a.id + ':' + (list.length ? list.join(',') : 'any'), e.currentTarget);
      }}, word));
    return h('div', {className: 'row'}, h('span', {className: 'meta', text: 'For'}), chips,
      picked.size ? null : h('span', {className: 'meta', text: 'every kind of work'}));
  }

  // Which model the kinds of work on this account may use: never more than orch's own pick; a person's choice wins.
  const MODELS = [['any', 'Any'], ['first', 'Small first'], ['small', 'Small only']];
  function modelRow(a) {
    const cur = a.model || 'any';
    return h('div', {className: 'row'}, h('span', {className: 'meta', text: 'Model'}),
      MODELS.map(([m, word]) => h('button', {type: 'button', className: 'chip-btn' + (m === cur ? ' sel' : ''),
        'aria-pressed': m === cur ? 'true' : 'false', 'data-model': m,
        onclick: e => { if (m !== cur) act('model', a.id + ':' + m, e.currentTarget); }}, word)));
  }

  function useText(a) {
    if (a.state === 'missing' || a.missing) return 'No longer in the account switcher.';  // off ones too
    return 'No use read yet.';
  }

  function card(a, i, list) {
    let [stateText, stateClass] = STATE[a.state] || STATE.ready;
    if (a.state === 'full') stateText = a.full_until ? 'Full until ' + stamp(a.full_until) : 'Full';
    const move = (way, to) => h('button', {type: 'button', className: 'btn ghost sm', disabled: !to || null,
      'aria-label': (way === 'up' ? 'Use ' + a.label + ' earlier' : 'Use ' + a.label + ' later'),
      onclick: e => act('order', a.id + ':' + to.order, e.currentTarget)}, way === 'up' ? '↑' : '↓');
    const on = h('input', {className: 'switch', type: 'checkbox', checked: a.on || null, 'aria-label': 'Use ' + a.label});
    const onWord = h('span', {className: 'meta', text: a.on ? 'On' : 'Off'});
    on.addEventListener('change', () => { onWord.textContent = on.checked ? 'On' : 'Off'; act(on.checked ? 'on' : 'off', a.id, on); });
    const rows = a.limits.map(l => limitRow(a, l, false));
    if (!a.limits.length) rows.push(limitRow(a, null, true));
    const room = a.limits.length && a.limits.length < 2 && a.periods.some(p => !a.limits.some(l => l.period === p));
    let addLimit = null;
    if (room) {
      addLimit = h('button', {type: 'button', className: 'btn ghost sm', onclick: () => { addLimit.replaceWith(limitRow(a, null, true)); }}, 'Add a second limit');
    }
    return h('div', {className: 'card pad stack', role: 'listitem', 'data-acc': a.id},
      // the order arrows stay on the name line at phone width; the type and state go on the line below
      h('div', {className: 'row between'},
        h('div', {className: 'row'}, h('span', {className: 'badge', text: String(i + 1)}), h('h3', {text: a.label})),
        list.length > 1 ? h('div', {className: 'row'}, move('up', list[i - 1]), move('down', list[i + 1])) : null),
      h('div', {className: 'row'}, a.type === 'subscription' ? null : h('span', {className: 'meta', text: TYPE[a.type] || ''}), h('span', {className: stateClass, text: stateText})),
      a.bars.length ? a.bars.map(bar) : h('p', {className: 'meta', text: useText(a)}),
      h('div', {className: 'row between'}, h('div', {className: 'row'}, rows, addLimit),
        h('label', {className: 'row'}, onWord, on)),
      kindsRow(a),
      modelRow(a),
      h('div', {className: 'row between'}, endRow(a),
        a.removable ? h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Remove ' + a.label,
          onclick: e => act('remove', a.id, e.currentTarget)}, 'Remove') : null));
  }

  // One money limit over every API credit and helper tool of a provider: spending on any of them counts.
  function togetherCard(t) {
    const value = h('input', {className: 'input', inputmode: 'decimal', size: '6', value: t.limit != null ? num(t.limit) : '', placeholder: 'none',
      'aria-label': 'Limit for ' + t.label});
    value.addEventListener('change', () => {
      const v = value.value.trim().replace(/[\s$]/g, '');
      if (v && !/^\d{1,7}(\.\d{1,4})?$/.test(v)) { value.setAttribute('aria-invalid', 'true'); return say('Write a number, like 100, or leave it empty for no limit.', 'error'); }
      value.removeAttribute('aria-invalid');
      if ((v ? Number(v) : null) === t.limit) return;
      act('together', t.provider + ':' + (v ? '$' + v : 'none'), value);
    });
    const b = t.limit != null ? bar({label: 'This month', unit: '$', used: t.spent, limit: t.limit, limit_unit: '$', resets_at: t.resets_at}) : null;
    return h('div', {className: 'card pad stack', 'data-together': t.provider},
      h('div', {className: 'row'}, h('h3', {text: t.label})),
      h('p', {className: 'meta', text: t.accounts.join(', ')}),
      b,
      h('div', {className: 'row'}, h('label', {className: 'field meta'}, 'Limit in $ per month', value)));
  }

  // Add an API credit or helper tool: its name here, the provider, the name the credit skill already uses to find
  // its key (never the key), the kinds of work, a monthly limit and the day the month starts again.
  function addCard(providers) {
    const box = h('div', {className: 'card pad stack', 'data-add': ''});
    const open = h('button', {type: 'button', className: 'btn outline sm', onclick: () => { box.replaceChildren(...form()); box.querySelector('input')?.focus(); }}, 'Add a helper tool');
    box.append(h('div', {className: 'row'}, open));
    function form() {
      const label = h('input', {className: 'input', autocomplete: 'off', maxlength: '64', 'aria-label': 'Name shown here'});
      const name = h('input', {className: 'input', autocomplete: 'off', maxlength: '32', size: '10', 'aria-label': 'Name the credit skill uses'});
      const provider = h('select', {'aria-label': 'Provider'}, providers.map((p, j) => h('option', {value: p.id, selected: j === 0 || null, text: p.label})));
      const type = h('select', {'aria-label': 'Type'}, h('option', {value: 'helper-tool', text: 'Helper tool'}), h('option', {value: 'api-key', text: 'API credit'}));
      const limit = h('input', {className: 'input', inputmode: 'decimal', size: '6', placeholder: 'none', 'aria-label': 'Limit in $ per month'});
      const resets = datePick('Month starts again on', '', () => {});
      const kinds = new Set();
      const chips = KINDS.map(([k, word]) => h('button', {type: 'button', className: 'chip-btn', 'aria-pressed': 'false', 'data-kind': k,
        onclick: e => { const on = !kinds.has(k); if (on) kinds.add(k); else kinds.delete(k); e.currentTarget.classList.toggle('sel', on); e.currentTarget.setAttribute('aria-pressed', String(on)); }}, word));
      const add = h('button', {type: 'button', className: 'btn outline sm', onclick: e => {
        const l = label.value.trim(), n = name.value.trim(), v = limit.value.trim().replace(/[\s$]/g, '');
        if (!/^[A-Za-z0-9][A-Za-z0-9 /._()&+-]{0,63}$/.test(l)) { label.setAttribute('aria-invalid', 'true'); return say('Give it a short name with letters and numbers.', 'error'); }
        if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$/.test(n)) { name.setAttribute('aria-invalid', 'true'); return say('Write the name the credit skill uses for it, like main. Never the key.', 'error'); }
        if (v && !/^\d{1,7}(\.\d{1,4})?$/.test(v)) { limit.setAttribute('aria-invalid', 'true'); return say('Write a number, like 100, or leave it empty for no limit.', 'error'); }
        const list = KINDS.map(x => x[0]).filter(x => kinds.has(x));
        act('add', [provider.value, type.value, n, list.length ? list.join(',') : 'any', v ? '$' + v : 'none',
          resets.field.value ? day(resets.field.value) : '-', l].join(':'), e.currentTarget);
      }}, 'Add');
      return [
        h('h3', {text: 'Add a helper tool'}),
        h('div', {className: 'row'}, h('label', {className: 'field meta'}, 'Name shown here', label),
          h('label', {className: 'field meta'}, 'Provider', provider), h('label', {className: 'field meta'}, 'Type', type)),
        h('div', {className: 'row'}, h('label', {className: 'field meta'}, 'Name the credit skill uses', name),
          h('label', {className: 'field meta'}, 'Limit in $ per month', limit), h('div', {className: 'field meta'}, 'Month starts again on', resets.node)),
        h('div', {className: 'row'}, h('span', {className: 'meta', text: 'For'}), chips),
        h('p', {className: 'meta', text: 'Only the name the credit skill already uses to find its key. Never the key itself.'}),
        h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn ghost sm', onclick: () => { box.replaceChildren(h('div', {className: 'row'}, open)); }}, 'Cancel'), add)];
    }
    return box;
  }

  // A model gateway (ORCH-2795): helpers run through it by its place in the order, for its kinds of work, up to its
  // limit. Its address and token stay in the key store; the card shows only whether it answers (its last check).
  function gatewayForm(m, a, onCancel) {
    const label = h('input', {className: 'input', autocomplete: 'off', maxlength: '64', value: a ? a.label : 'Databricks EU', disabled: a ? true : null, 'aria-label': 'Name shown here'});
    const url = h('input', {className: 'input', autocomplete: 'off', inputmode: 'url', placeholder: 'https://adb-123.azuredatabricks.net', 'aria-label': 'Databricks workspace address'});
    const token = h('input', {className: 'input', type: 'password', autocomplete: 'new-password', 'aria-label': 'Token'});
    const limit = h('input', {className: 'input amount', inputmode: 'decimal', placeholder: 'none', 'aria-label': 'Limit in $ per month'});
    const kinds = new Set();
    const chips = KINDS.map(([k, word]) => h('button', {type: 'button', className: 'chip-btn', 'aria-pressed': 'false', 'data-kind': k,
      onclick: e => { const on = !kinds.has(k); if (on) kinds.add(k); else kinds.delete(k); e.currentTarget.classList.toggle('sel', on); e.currentTarget.setAttribute('aria-pressed', String(on)); }}, word));
    const save = h('button', {type: 'button', className: 'btn primary sm', onclick: e => {
      const l = label.value.trim(), u = url.value.trim(), t = token.value.trim(), v = limit.value.trim().replace(/[\s$]/g, '');
      if (!a && !/^[A-Za-z0-9][A-Za-z0-9 /._()&+-]{0,63}$/.test(l)) { label.setAttribute('aria-invalid', 'true'); return say('Give it a short name with letters and numbers.', 'error'); }
      if (!a && !u) { url.setAttribute('aria-invalid', 'true'); return say('Paste the Databricks workspace address, like https://adb-123.azuredatabricks.net.', 'error'); }
      if (!t && !u) { token.setAttribute('aria-invalid', 'true'); return say('Paste a token from the Databricks workspace.', 'error'); }
      if (!a && !t) { token.setAttribute('aria-invalid', 'true'); return say('Paste a token from the Databricks workspace.', 'error'); }
      if (v && !/^\d{1,7}(\.\d{1,4})?$/.test(v)) { limit.setAttribute('aria-invalid', 'true'); return say('Write a number, like 100, or leave it empty for no limit.', 'error'); }
      const form = {label: a ? a.label : l, url: u, token: t, for: KINDS.map(x => x[0]).filter(x => kinds.has(x)), limit: v};
      token.value = '';
      saveGateway(a ? a.gateway.item : m.gateway_new.item, m.gateway_new.revision, form, e.currentTarget);
    }}, a ? 'Save' : 'Add');
    return [
      h('h3', {text: a ? 'Set ' + a.label + ' up again' : 'Add a model gateway'}),
      h('p', {className: 'meta', text: 'Helpers run through the AI Gateway of your Databricks workspace; it bills the use.'}),
      h('div', {className: 'row'}, h('label', {className: 'field meta'}, 'Name shown here', label),
        h('label', {className: 'field meta'}, 'Workspace address', url)),
      h('div', {className: 'row'}, h('label', {className: 'field meta'}, a ? 'New token (empty: keep the one saved)' : 'Token', token),
        a ? null : h('label', {className: 'field meta'}, 'Limit in $ per month', limit)),
      a ? null : h('div', {className: 'row'}, h('span', {className: 'meta', text: 'For'}), chips),
      h('p', {className: 'meta', text: 'The token goes into this workspace\'s key store. It is never shown here again.' + (a ? '' : ' Then pick its models on its card.')}),
      h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn ghost sm', onclick: onCancel}, 'Cancel'), save)].filter(Boolean);  // no empty part: spread, null would be written as text
  }
  // ALTY-59: which models the gateway may pick (chips, all on until the person turns some off) and one model each for
  // Opus, Sonnet and Haiku, from the names it listed at its last setup or check. Saved through the same Save as the form.
  const FAMILIES = [['opus', 'Opus'], ['sonnet', 'Sonnet'], ['haiku', 'Haiku']];
  function modelsLine(g) {
    const picked = FAMILIES.filter(([f]) => g.models && g.models[f]).map(([f, word]) => word + ' ' + g.models[f]);
    return picked.length ? h('p', {className: 'meta', 'data-gateway-models': '', text: 'Models: ' + picked.join(' · ')}) : null;
  }
  function modelsForm(m, a, onCancel) {
    const g = a.gateway, listed = g.listed || [];
    const allowed = new Set((g.allowed || []).length ? g.allowed.filter(n => listed.includes(n)) : listed);
    const selects = {};
    function fill() {
      for (const [f] of FAMILIES) {
        const cur = selects[f].value || (g.models || {})[f] || '';
        const on = listed.filter(n => allowed.has(n)), mine = on.filter(n => n.toLowerCase().includes(f));
        const names = mine.length ? mine : on;
        selects[f].replaceChildren(...names.map(n => h('option', {value: n, text: n, selected: n === cur || null})));
        selects[f].disabled = !names.length;
      }
    }
    for (const [f, word] of FAMILIES) selects[f] = h('select', {'aria-label': word + ' model'});
    const chips = listed.map(n => h('button', {type: 'button', className: 'chip-btn' + (allowed.has(n) ? ' sel' : ''), 'aria-pressed': String(allowed.has(n)), 'data-model': n,
      onclick: e => { const on = !allowed.has(n); if (on) allowed.add(n); else allowed.delete(n); e.currentTarget.classList.toggle('sel', on); e.currentTarget.setAttribute('aria-pressed', String(on)); fill(); }}, n));
    fill();
    const save = h('button', {type: 'button', className: 'btn primary sm', onclick: e => {
      if (!allowed.size) return say('Allow at least one model.', 'error');
      const models = {};
      for (const [f] of FAMILIES) if (selects[f].value) models[f] = selects[f].value;
      if (!Object.keys(models).length) return say('Pick at least one model.', 'error');
      saveGateway(g.item, m.gateway_new.revision, {models, allowed: listed.filter(n => allowed.has(n))}, e.currentTarget, a.label + ' models saved. The check below says whether they work.');
    }}, 'Save');
    return [
      h('h3', {text: 'Models of ' + a.label}),
      h('p', {className: 'meta', text: 'Helpers get only the three models picked here. Turn off the models they must never use.'}),
      h('div', {className: 'row'}, h('span', {className: 'meta', text: 'Allowed'}), chips),
      h('div', {className: 'row'}, FAMILIES.map(([f, word]) => h('label', {className: 'field meta'}, word, selects[f]))),
      h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn ghost sm', onclick: onCancel}, 'Cancel'), save)];
  }
  function gatewayAdd(m) {
    const box = h('div', {className: 'card pad stack', 'data-gateway-add': ''});
    const open = h('button', {type: 'button', className: 'btn outline sm', onclick: () => { box.replaceChildren(...gatewayForm(m, null, closed)); box.querySelector('input')?.focus(); }}, 'Add a model gateway');
    const closed = () => box.replaceChildren(h('div', {className: 'row'}, open));
    closed();
    return box;
  }
  function gatewayCard(m) {
    return (a, i, list) => {
      const g = a.gateway || {}, c = g.check, cr = a.credit || {};
      let [stateText, stateClass] = STATE[a.state] || STATE.ready;
      if (!g.here) [stateText, stateClass] = ['Not set up here', 'pill attn'];
      else if (c && !c.ok) [stateText, stateClass] = ['Does not answer', 'pill needs'];
      const move = (way, to) => h('button', {type: 'button', className: 'btn ghost sm', disabled: !to || null,
        'aria-label': (way === 'up' ? 'Use ' + a.label + ' earlier' : 'Use ' + a.label + ' later'),
        onclick: e => act('order', a.id + ':' + to.order, e.currentTarget)}, way === 'up' ? '↑' : '↓');
      const on = h('input', {className: 'switch', type: 'checkbox', checked: a.on || null, 'aria-label': 'Use ' + a.label});
      const onWord = h('span', {className: 'meta', text: a.on ? 'On' : 'Off'});
      on.addEventListener('change', () => { onWord.textContent = on.checked ? 'On' : 'Off'; act(on.checked ? 'on' : 'off', a.id, on); });
      const box = h('div', {className: 'card pad stack', role: 'listitem', 'data-acc': a.id, 'data-gateway': ''});
      const checkLine = !g.here
        ? h('p', {className: 'meta', text: 'Set up in another workspace on this computer. Set it up here to use it here too.'})
        : c ? h('p', {className: c.ok ? 'meta' : '', role: c.ok ? null : 'status'},
          h('strong', {text: c.ok ? 'Works: ' : 'Does not work: '}), c.fact + (c.next ? ' ' + c.next : '') + ' (checked ' + stamp(c.at) + ')')
          : h('p', {className: 'meta', text: 'Not checked yet.'});
      const body = () => [
        h('div', {className: 'row between'},
          h('div', {className: 'row'}, h('span', {className: 'badge', text: String(i + 1)}), h('h3', {text: a.label})),
          list.length > 1 ? h('div', {className: 'row'}, move('up', list[i - 1]), move('down', list[i + 1])) : null),
        h('div', {className: 'row'}, h('span', {className: 'meta', text: a.provider_label + ' AI Gateway'}), h('span', {className: stateClass, text: stateText})),
        checkLine,
        g.here ? modelsLine(g) : null,
        h('p', {className: 'meta', text: 'Spent today ' + usd(cr.spent_today || 0) + ' · this month ' + usd(cr.spent_month || 0)}),
        a.limits.length ? h('div', {className: 'row'}, h('span', {className: 'meta', text: 'Stops at'}), a.limits.map(l => limitRow(a, l, false))) : null,
        h('div', {className: 'row between'},
          h('div', {className: 'row'},
            g.here ? h('button', {type: 'button', className: 'btn outline sm', onclick: e => act('check', a.id, e.currentTarget)}, 'Check') : null,
            g.here && (g.listed || []).length ? h('button', {type: 'button', className: 'btn ghost sm', onclick: () => { box.replaceChildren(...modelsForm(m, a, () => box.replaceChildren(...body()))); box.querySelector('button.chip-btn')?.focus(); }}, 'Models') : null,
            h('button', {type: 'button', className: 'btn ghost sm', onclick: () => { box.replaceChildren(...gatewayForm(m, a, () => box.replaceChildren(...body()))); box.querySelector('input:not([disabled])')?.focus(); }}, g.here ? 'New token' : 'Set up here')),
          h('label', {className: 'row'}, onWord, on)),
        kindsRow(a),
        h('div', {className: 'row between'}, h('span'),
          h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Remove ' + a.label,
            onclick: e => act('remove', a.id, e.currentTarget)}, 'Remove'))].filter(Boolean);  // no "null" on a card without a limit
      box.append(...body());
      return box;
    };
  }

  // An API credit (ORCH-628): what is left (the owner's figure minus the spend since), spent today and this month,
  // the field 'Left now', On, the kinds of work, an end, order and Remove. Never a key: only names and numbers.
  function creditLines(a) {
    const c = a.credit || {};
    if (c.left == null) {
      return [h('p', {}, h('strong', {text: 'Left: not set yet'})),
        h('p', {className: 'meta', text: 'Type what the provider shows as left. Until then calls go ahead and are counted.'})];
    }
    const at = whenWords(c.set_at);
    let since = 'Set to ' + usd(c.set) + (/^\d/.test(at) ? ' on ' : ' ') + at;
    if (c.left === 0 && !c.over && !c.spent_since) since += '. Calls are refused until you set more.';
    else since += ', minus ' + usd(c.spent_since || 0) + ' spent since' + (c.over ? ', ' + usd(c.over) + ' over' : '');
    return [h('p', {}, h('strong', {text: 'Left: ' + usd(c.left)})), h('p', {className: 'meta', text: since})];
  }

  // An end at the end of a day is kept as the next day 00:00: say the day itself, 23:59, like the draft.
  function endWords(iso) {
    const d = new Date(iso);
    if (d.getHours() === 0 && d.getMinutes() === 0) d.setMinutes(-1);
    return whenWords(d.toISOString());
  }

  function creditEnd(a) {
    const ends = a.credit?.ends;
    const pick = datePick('End date for ' + a.label, '', d => act('end', a.id + ':' + d, pick.toggle));
    pick.node.hidden = true;
    if (ends) {
      return h('div', {className: 'row'}, h('span', {className: 'pill', text: 'Ends ' + endWords(ends)}),
        h('button', {type: 'button', className: 'btn ghost sm', onclick: e => act('end', a.id + ':none', e.currentTarget)}, 'Keep it, no end'));
    }
    return h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn ghost sm', onclick: () => pick.toggle.click()}, 'Add an end'), pick.node);
  }

  // An API credit's own key in this workspace (ORCH-2747): helpers here start on it, its spend counts against the
  // limit. The key goes through the dashboard's Save on stdin only (like a gateway token) and is never shown again.
  function keyForm(a, onCancel) {
    const kn = model.key_new || {}, provs = kn.providers || [];
    const label = h('input', {className: 'input', autocomplete: 'off', maxlength: '64', value: ((provs[0] || {}).label || 'My') + ' API', 'aria-label': 'Name shown here'});
    const prov = h('select', {className: 'input', 'aria-label': 'Provider'}, provs.map(p => h('option', {value: p.id}, p.label)));
    const key = h('input', {className: 'input', type: 'password', autocomplete: 'new-password', 'aria-label': 'API key'});
    const limit = h('input', {className: 'input amount', inputmode: 'decimal', placeholder: 'none', 'aria-label': 'Limit in $ per month'});
    const save = h('button', {type: 'button', className: 'btn primary sm', onclick: e => {
      const l = label.value.trim(), k = key.value.trim(), v = limit.value.trim().replace(/[\s$]/g, '');
      if (!a && !/^[A-Za-z0-9][A-Za-z0-9 /._()&+-]{0,63}$/.test(l)) { label.setAttribute('aria-invalid', 'true'); return say('Give it a short name with letters and numbers.', 'error'); }
      if (!k || /\s/.test(k)) { key.setAttribute('aria-invalid', 'true'); return say('Paste the API key from the provider\'s console.', 'error'); }
      if (v && !/^\d{1,7}(\.\d{1,4})?$/.test(v)) { limit.setAttribute('aria-invalid', 'true'); return say('Write a number, like 150, or leave it empty for no limit.', 'error'); }
      const form = a ? {key: k} : {label: l, provider: prov.value, key: k, limit: v};
      key.value = '';
      saveGateway(a ? a.key.item : kn.item, kn.revision, form, e.currentTarget, (a ? a.label : l) + ' saved. Helpers here start on its key.');
    }}, a ? 'Save' : 'Add');
    return [
      h('h3', {text: a ? 'API key for ' + a.label : 'Add an API key'}),
      h('p', {className: 'meta', text: 'Helpers in this workspace start on this key and stop at the limit. The provider bills the use.'}),
      a ? null : h('div', {className: 'row'}, h('label', {className: 'field meta'}, 'Name shown here', label),
        provs.length > 1 ? h('label', {className: 'field meta'}, 'Provider', prov) : null),
      h('div', {className: 'row'}, h('label', {className: 'field meta'}, a && a.key.set ? 'New API key' : 'API key', key),
        a ? null : h('label', {className: 'field meta'}, 'Limit in $ per month', limit)),
      h('p', {className: 'meta', text: 'The key goes into this workspace\'s key store. It is never shown here again.'}),
      h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn ghost sm', onclick: onCancel}, 'Cancel'), save)].filter(Boolean);
  }
  function keyAdd() {
    const box = h('div', {className: 'card pad stack', 'data-key-add': ''});
    const open = h('button', {type: 'button', className: 'btn outline sm', onclick: () => { box.replaceChildren(...keyForm(null, closed)); box.querySelector('input')?.focus(); }}, 'Add an API key');
    const closed = () => box.replaceChildren(h('div', {className: 'row'}, open));
    closed();
    return box;
  }
  function keyRow(a, box, body) {
    const k = a.key;
    if (!k || !k.can) return null;
    const text = k.set && k.here ? 'API key saved. Helpers here start on it.'
      : k.set ? 'Its API key is missing in this workspace.' : 'Give it an API key and helpers here start on it.';
    return h('div', {className: 'row between', 'data-key': ''}, h('span', {className: k.set && !k.here ? 'pill attn' : 'meta', text}),
      h('button', {type: 'button', className: 'btn ghost sm', onclick: () => { box.replaceChildren(...keyForm(a, () => box.replaceChildren(...body()))); box.querySelector('input')?.focus(); }},
        k.set && k.here ? 'New key' : 'Set API key'));
  }

  function creditCard(a, i, list) {
    const c = a.credit || {};
    let [stateText, stateClass] = STATE[a.state] || STATE.ready;
    // a credit on its own key counts its spend against its limit: nothing to type
    if (a.on && c.left == null && !(a.key && a.key.set)) [stateText, stateClass] = ['Not set yet', 'pill attn'];
    if (c.ends && new Date(c.ends) <= new Date()) [stateText, stateClass] = ['Ended', 'pill'];
    const move = (way, to) => h('button', {type: 'button', className: 'btn ghost sm', disabled: !to || null,
      'aria-label': (way === 'up' ? 'Use ' + a.label + ' earlier' : 'Use ' + a.label + ' later'),
      onclick: e => act('order', a.id + ':' + to.order, e.currentTarget)}, way === 'up' ? '↑' : '↓');
    const on = h('input', {className: 'switch', type: 'checkbox', checked: a.on || null, 'aria-label': 'Use ' + a.label});
    const onWord = h('span', {className: 'meta', text: a.on ? 'On' : 'Off'});
    on.addEventListener('change', () => { onWord.textContent = on.checked ? 'On' : 'Off'; act(on.checked ? 'on' : 'off', a.id, on); });
    const value = h('input', {className: 'input amount', inputmode: 'decimal', autocomplete: 'off',
      placeholder: c.left != null ? c.left.toFixed(2) : 'e.g. 50', 'aria-label': 'Left now for ' + a.label});
    const set = h('button', {type: 'button', className: 'btn outline sm'}, 'Set');
    const save = () => {
      let v = value.value.trim().replace(/[\s$]/g, '');
      if (/^\d+,\d{1,2}$/.test(v)) v = v.replace(',', '.');  // 73,40 is 73.40 (a decimal comma), never 7340
      if (!v) { value.setAttribute('aria-invalid', 'true'); return say('Type what the provider shows as left, like 50, or 0.', 'error'); }
      if (!/^\d{1,7}(\.\d{1,4})?$/.test(v)) { value.setAttribute('aria-invalid', 'true'); return say('Write an amount, like 73.40, or 0.', 'error'); }
      value.removeAttribute('aria-invalid');
      act('left', a.id + ':' + v, set);
    };
    set.addEventListener('click', save);
    value.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); save(); } });
    const from = [a.provider_label, c.skill ? 'from the skill ' + c.skill : ''].filter(Boolean).join(' · ');
    const box = h('div', {className: 'card pad stack', role: 'listitem', 'data-acc': a.id, 'data-credit': ''});
    const body = () => [
      h('div', {className: 'row between'},
        h('div', {className: 'row'}, h('span', {className: 'badge', text: String(i + 1)}), h('h3', {text: a.label})),
        list.length > 1 ? h('div', {className: 'row'}, move('up', list[i - 1]), move('down', list[i + 1])) : null),
      h('div', {className: 'row'}, from ? h('span', {className: 'meta', text: from}) : null, h('span', {className: stateClass, text: stateText})),
      ...creditLines(a),  // two lines: spread, or append writes them as text
      h('p', {className: 'meta', text: 'Spent today ' + usd(c.spent_today || 0) + ' · this month ' + usd(c.spent_month || 0)}),
      // a $ limit the credit already has (from its skill or set earlier) stays changeable; new credits have none
      a.limits.length ? h('div', {className: 'row'}, h('span', {className: 'meta', text: 'Also stops at'}), a.limits.map(l => limitRow(a, l, false))) : null,
      h('div', {className: 'row between'},
        h('div', {className: 'field meta'}, h('span', {text: 'Left now in $', 'aria-hidden': 'true'}), h('div', {className: 'row'}, value, set)),
        h('label', {className: 'row'}, onWord, on)),
      kindsRow(a),
      keyRow(a, box, body),
      h('div', {className: 'row between'}, creditEnd(a),
        h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Remove ' + a.label,
          onclick: e => act('remove', a.id, e.currentTarget)}, 'Remove'))].filter(Boolean);
    box.append(...body());
    return box;
  }

  // Removed credits and helper tools stay with their history; one click brings one back (rule and amount left kept).
  function removedRow(list, what) {
    if (!list.length) return null;
    const head = list.length === 1 ? '1 removed ' + what : list.length + ' removed ' + what + 's';
    return h('div', {className: 'stack'}, h('span', {className: 'meta', text: head}),
      list.map(r => h('div', {className: 'row'}, h('span', {className: 'meta', text: r.label}),
        h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Bring back ' + r.label,
          onclick: e => act('restore', r.id, e.currentTarget)}, 'Bring back'))));
  }

  function section(title, note, list, draw) {
    return h('section', {className: 'stack'},
      h('div', {className: 'row between'}, h('h2', {text: title}), h('span', {className: 'meta', text: note})),
      h('div', {className: 'stack', role: 'list'}, list.map((a, i) => (draw || card)(a, i, list))));
  }

  // ---- Today: helper starts per source, percent of the day, money and the last 7 days (ORCH-660, draft C) ----
  const money = v => '$' + (Math.round(v * 100) / 100).toFixed(2);
  const startsWord = n => n + (n === 1 ? ' start' : ' starts');
  function todayTile(s, i) {
    const t = h('div', {className: 'stat-tile', role: 'listitem'}, h('span', {className: 'stat-label', text: s.label}));
    if (!(s.skipped && !s.starts)) {
      t.append(h('span', {className: 'stat-value', text: String(s.starts)}),
        h('span', {className: 'stat-delta', text: s.pct + ' % of today · ' + (s.dollars == null ? 'in the subscription' : money(s.dollars))}));
    }
    // ORCH-1468: one word per account on the page: the tile says what the account's own pill says (Over its limit, Off ...)
    const st = STATE[model.accounts.find(a => a.id === s.id)?.state];
    const word = st && st[0] !== 'Ready' && st[0] !== 'In use now' ? st : ['Skipped', 'pill'];
    if (s.skipped) t.append(h('span', {className: word[1], text: word[0]}), h('span', {className: 'stat-delta', text: s.skipped}));
    if (s.kinds && s.kinds.length) t.append(h('span', {className: 'meta', text: s.kinds.join(', ')}));
    if (s.week_starts) {
      const days = (model.spread.days || []).map(d => stamp(d + 'T12:00:00Z', {time: false}));
      t.append(window.UI.spark(s.week, {tone: i + 1, label: 'Last 7 days, ' + s.label + ': ' + s.week.map((n, k) => (days[k] ? days[k] + ' ' : '') + n).join(', ')}),
        h('span', {className: 'meta', text: startsWord(s.week_starts) + ' in 7 days' + (s.week_dollars == null ? '' : ' · ' + money(s.week_dollars))}));
    }
    return t;
  }
  // ---- Preparing new tickets: used of the daily limit, one line under Today (ORCH-811, draft C) ----
  function prepareLine(p) {
    const words = !p.on ? [h('span', {className: 'meta', text: 'off'})]
      : [h('strong', {'data-key': 'usage-prepare-used', text: String(p.used)}), ' ',
        h('span', {className: 'meta', text: 'of ' + p.limit + (p.free_at
          ? ' · full until ' + window.UI.clock(p.free_at) + ': new tickets stay as saved, Start still works'
          : ' in the last 24 hours')})];
    // the switch and the limit live in dashboard Settings, Helper tab; outside the dashboard nothing looks clickable
    const change = embedded ? h('a', {className: 'btn ghost sm', href: '/#settings/helper', target: '_top', text: 'Change in Settings'}) : null;
    return h('section', {className: 'card', 'data-key': 'usage-prepare'},
      h('div', {className: 'list-row'}, h('span', {className: 'grow'}, 'Preparing new tickets: ', ...words), change));
  }

  function today(sp) {
    const head = sp.starts ? startsWord(sp.starts).replace('start', 'helper start') + ' · ' + money(sp.dollars) : 'No helper starts yet today';
    return h('section', {className: 'stack', 'aria-label': 'Today'},
      h('div', {className: 'row between'}, h('h2', {text: 'Today'}), h('span', {className: 'meta', text: head + (sp.sources.some(s => s.week_starts) ? ' · the line shows the last 7 days' : '')})),
      h('div', {className: 'stat-row four', role: 'list'}, sp.sources.map(todayTile)),
      // ORCH-943: every workspace on this computer counts toward the same limits
      (sp.workspaces || []).length ? h('p', {className: 'meta', text: 'By workspace: ' + sp.workspaces.map(w => w.name + ' ' + startsWord(w.starts) + (w.dollars ? ' · ' + money(w.dollars) : '')).join('; ')}) : null);
  }

  // ---- how work is spread (ORCH-657): three ready-made spreads, the share as one sentence, Adjust for the rest ----
  let adjustOpen = false;
  const PCTS = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100];
  const ONE_IN = [0, 8, 6, 5, 4, 3, 2, 1];
  const DOLLARS = [0, 5, 10, 20, 50];
  // the helper tool's name comes from Usage (the label of its account), never from this code
  const aheadChoices = tool => [['api', 'API credit'], ['tool', tool], ['both', 'API credit, then ' + tool], ['none', 'Stay on the subscriptions']];
  const oneIn = n => n === 0 ? 'none' : n === 1 ? 'all' : 'one in ' + n;
  const cap = w => w.charAt(0).toUpperCase() + w.slice(1);
  // a value set by command that is not one of the steps still shows, in its place
  const withValue = (list, v, order) => list.includes(v) ? list : [...list, v].sort(order);
  function numStep(name, values, value, fmt, onPick) {
    const i = values.indexOf(value);
    const go = d => { const v = values[i + d]; if (v !== undefined) onPick(v); };
    return h('span', {className: 'num-step'},
      h('button', {type: 'button', className: 'btn outline sm', 'aria-label': name + ': less', disabled: i <= 0 || null, onclick: () => go(-1)}, '−'),
      h('output', {'aria-live': 'polite', 'aria-label': name, text: fmt(value)}),
      h('button', {type: 'button', className: 'btn outline sm', 'aria-label': name + ': more', disabled: i >= values.length - 1 || null, onclick: () => go(1)}, '+'));
  }
  function settingsRow(title, hint, ...controls) {
    return h('div', {className: 'settings-row'},
      h('div', {}, h('h3', {text: title}), h('p', {className: 'muted', text: hint})),
      h('div', {className: 'ctl'}, controls));
  }
  function adjustPanel(v) {
    const s = v.share || v.presets.find(p => p.id === 'even').share;
    const ahead = s.when_ahead;
    const day = h('select', {'aria-label': 'Weekday'}, v.days.map(d => h('option', {value: d, selected: d === s.by_day || null, text: cap(d)})));
    day.addEventListener('change', () => act('share', 'week:' + s.week_pct + ':' + day.value, day));
    const chips = h('span', {className: 'row'}, v.kinds.map(k => {
      const on = s.api_for.includes(k.id);
      return h('button', {type: 'button', className: 'chip-btn' + (on ? ' sel' : ''), 'aria-pressed': String(on), 'aria-label': k.label + ' on API credit',
        onclick: e => { const next = on ? s.api_for.filter(x => x !== k.id) : [...s.api_for, k.id]; act('share', 'api:' + (next.join(',') || 'none'), e.currentTarget); }}, k.label);
    }));
    const seg = h('div', {className: 'segmented', role: 'group', 'aria-label': 'When a subscription is ahead'}, aheadChoices(v.tool).map(([val, text]) => {
      const r = h('input', {className: 'sr-only', type: 'radio', name: 'share-ahead', value: val, checked: val === ahead || null});
      r.addEventListener('change', () => act('share', 'ahead:' + val + ':' + (val === 'api' || val === 'both' ? (s.day_dollars || 10) : 0), r));
      return h('label', {}, r, text);
    }));
    const money = ahead === 'api' || ahead === 'both';
    const oneInOrder = (a, b) => (a === 0 ? -1 : b === 0 ? 1 : b - a);
    return h('div', {className: 'card', id: 'share-adjust'},
      settingsRow('Subscription week', 'How much of a subscription week may be used by the end of which day. Each subscription counts its own week, from its reset.',
        'up to', numStep('Week limit', withValue(PCTS, s.week_pct, (a, b) => a - b), s.week_pct, x => x + ' %', x => act('share', 'week:' + x + ':' + s.by_day)), 'of the week by', day),
      settingsRow('On API credit', 'These kinds of work run on API credit, in the order of the API credits below.', chips),
      settingsRow('Code tickets on ' + v.tool, 'How many Code ticket starts go to ' + v.tool + '. Counted per day, from midnight.',
        numStep('Code tickets on ' + v.tool, withValue(ONE_IN, s.tool_one_in, oneInOrder), s.tool_one_in, oneIn, x => act('share', 'tool:' + x))),
      settingsRow('When a subscription is ahead of its pace', 'New starts go here until the subscription is back on pace. The day limit starts again at midnight.',
        seg, money ? h('span', {className: 'row'}, 'up to', numStep('Dollars a day', withValue(DOLLARS, s.day_dollars, (a, b) => a - b), s.day_dollars, x => '$' + x, x => act('share', 'ahead:' + ahead + ':' + x)), 'a day') : null),
      v.share ? h('div', {className: 'settings-row'}, h('p', {className: 'meta', text: 'Without a share, helpers use the accounts in their order, one after the other.'}),
        h('button', {type: 'button', className: 'btn ghost sm', onclick: e => act('share', 'clear', e.currentTarget)}, 'Remove the share')) : null);
  }
  // W-053: said plainly, never hidden: the choice is kept, but a helper start does not use it yet.
  const SPREAD_NOTE = 'Not applied to helper starts yet. Your choice is saved; until then helpers use the accounts in their order.';
  function spread(v) {
    const presets = h('div', {className: 'grid-3', role: 'group', 'aria-label': 'Ready-made spreads', 'aria-describedby': 'spread-note'}, v.presets.map(p => {
      const on = v.preset === p.id;
      return h('button', {type: 'button', className: 'live-opt tall', 'aria-pressed': String(on), onclick: e => act('share', 'preset:' + p.id, e.currentTarget)},
        h('span', {className: 'live-opt-t'},
          h('span', {className: 'row'}, h('strong', {text: p.name}), on ? h('span', {className: 'pill done', text: 'In use'}) : null),
          h('span', {className: 'meta muted', text: p.what})));
    }));
    // ORCH-1468: a spread set by hand is its own chosen card; a click opens the choices it was made with
    const own = v.share && !v.preset;
    if (own) presets.append(h('button', {type: 'button', className: 'live-opt tall', 'aria-pressed': 'true', 'aria-controls': 'share-adjust',
      onclick: () => { adjustOpen = true; draw(model); }},
      h('span', {className: 'live-opt-t'},
        h('span', {className: 'row'}, h('strong', {text: 'Your own spread'}), h('span', {className: 'pill done', text: 'In use'})),
        h('span', {className: 'meta muted', text: 'Set with Adjust. It is written out below.'}))));
    const toggle = h('button', {type: 'button', className: 'btn outline sm', 'aria-controls': 'share-adjust', 'aria-expanded': String(adjustOpen),
      onclick: () => { adjustOpen = !adjustOpen; draw(model); }}, adjustOpen ? 'Hide the choices' : 'Adjust');
    return h('section', {className: 'stack', id: 'spread'},
      h('div', {className: 'row between'}, h('h2', {}, 'How work is spread ', h('span', {className: 'badge', text: 'Preview'})), h('span', {className: 'meta', id: 'spread-note', text: SPREAD_NOTE})),
      h('div', {className: 'card pad stack'},
        presets,
        h('p', {className: 't-body', id: 'share-sentence', text: v.sentence}),
        v.counts.map(c => h('p', {className: 'meta muted', text: c})),
        v.warnings.map(w => h('div', {className: 'banner info', role: 'status'}, h('p', {className: 'grow', text: w}))),
        h('div', {className: 'row'}, toggle)),
      adjustOpen ? adjustPanel(v) : null);
  }

  // ORCH-640: the one plain line at the top: the account in use, what is left, when it resets (the master's slim banner)
  function statusLine(st) {
    const tone = st.tone === 'attn' ? 'attn' : st.tone === 'none' ? '' : 'info';
    const time = st.resets_at ? resetWords(st.resets_at, true) : '';
    const [name, ...rest] = st.account ? [st.account, st.text.slice(st.account.length)] : [null, st.text];
    // no live region: the page draws it again every 30 s and a reader would hear it each time
    return h('div', {className: ('banner slim ' + tone).trim(), 'data-status-line': ''},
      h('p', {className: 'grow'}, name ? h('strong', {text: name}) : null, rest.join(''), time ? ' · ' + time : ''));
  }

  // ORCH-3065: how long each kind of work lasts at today's pace, with the accounts it may use in their order.
  const SOON = new Set(['soon', 'out']);
  function kindsCard(fc) {
    const box = h('section', {className: 'card', 'data-kinds': ''},
      h('div', {className: 'card-h'}, h('h2', {text: 'Kinds of work'}), h('span', {className: 'meta', text: 'Accounts used in order · ' + fc.pace.words})));
    for (const r of fc.kinds) {
      const who = r.accounts.length ? r.accounts.join(' → ') : 'No account';
      box.append(h('div', {className: 'list-row', 'data-kind': r.kind},
        h('div', {className: 'grow'}, h('strong', {text: r.word}),
          h('p', {className: 'meta', text: r.none_set ? who + ' · no account set for it, so it uses the subscriptions' : who})),
        h('span', {className: SOON.has(r.state) ? 'pill needs' : 'pill', text: r.words})));
    }
    return box;
  }

  // The last few changes; repeated lines are folded into one (page.history_rows) and the rest is one click away.
  const HISTORY_FIRST = 5;
  let historyOpen = false;  // stays open when the page draws itself again
  function historyRow(r) {
    const n = r.count || 1;
    return h('div', {className: 'list-row', tabindex: '-1'}, h('span', {className: 'meta', text: whenWords(r.at)}),
      h('span', {className: 'grow'}, (r.who === 'Usage' ? '' : r.who + ': ') + r.text,
        n > 1 ? h('span', {className: 'meta', text: ' · ' + n + ' times since ' + whenWords(r.since)}) : null));
  }
  function history(rows) {
    const box = h('section', {className: 'card', 'data-history': ''},
      h('div', {className: 'card-h'}, h('h2', {text: 'History'}), h('span', {className: 'meta', text: 'Last 30 days'})));
    if (!rows.length) { box.append(h('div', {className: 'list-row'}, h('span', {className: 'meta', text: 'No changes yet.'}))); return box; }
    box.append(...rows.slice(0, historyOpen ? rows.length : HISTORY_FIRST).map(historyRow));
    const rest = historyOpen ? [] : rows.slice(HISTORY_FIRST);
    if (rest.length) {
      const more = h('button', {type: 'button', className: 'btn ghost sm blk-show', 'data-reveal': '', onclick: () => {
        historyOpen = true;
        const shown = rest.map(historyRow);
        more.replaceWith(...shown);
        shown[0].focus();  // the button is gone: focus goes to the first line it showed
      }}, rest.length === 1 ? 'Show 1 more' : 'Show ' + rest.length + ' more');
      box.append(more);
    }
    return box;
  }

  function draw(m) {
    const auto = $('auto'), note = $('auto-note');
    auto.checked = !!m.switching;
    auto.disabled = !embedded || !m.switcher || m.one_account;
    // one account: the empty card below says why switching is off; no second sentence up here
    note.hidden = m.switcher || !embedded;
    note.textContent = m.switcher ? '' : 'Switching needs the account switcher on this computer. Usage shows and warns.';
    const subs = m.accounts.filter(a => a.type === 'subscription'), credits = m.accounts.filter(a => a.type === 'api-key' && !a.gateway),
      gateways = m.accounts.filter(a => a.gateway),
      tools = m.accounts.filter(a => a.type === 'helper-tool');
    const parts = [];
    // ORCH-943: another workspace on this computer switches the accounts; this one follows it, or a person takes over
    const own = m.switcher_owner, elsewhere = !!(own && !own.mine && own.running && own.words);
    $('auto-row').hidden = elsewhere;
    $('owner-tag').hidden = !elsewhere;
    $('owner-tag').textContent = elsewhere ? own.words.tag : '';
    if (elsewhere && !own.followed) {
      parts.push(h('div', {className: 'banner', role: 'status'}, h('div', {className: 'grow'},
        h('h3', {text: own.words.title}), h('p', {text: own.words.text}),
        h('div', {className: 'row space-top'},
          h('button', {className: 'btn primary sm', type: 'button', text: own.words.follow, onclick: e => act('switcher', 'follow', e.currentTarget)}),
          h('button', {className: 'btn outline sm', type: 'button', text: own.words.take, onclick: e => act('switcher', 'take-over', e.currentTarget)})))));
    }
    // ORCH-1837: one top warning: a 'Work for X waits' box already says why, so the general one only shows without it
    if (m.all_at_limit && !(m.waiting || []).length) {
      parts.push(h('div', {className: 'banner attn', role: 'alert'}, h('div', {className: 'grow'},
        h('h3', {text: 'Every account is at or near its limit'}),
        h('p', {text: 'Helpers wait when the last one reaches its limit. Raise a limit or turn an account on.'}))));
    }
    for (const w of m.waiting || []) {
      parts.push(h('div', {className: 'banner attn', role: 'alert'}, h('div', {className: 'grow'},
        h('h3', {text: 'Work for ' + w.kind + ' waits'}),
        h('p', {text: w.why + ' Raise a limit or allow another account for ' + w.kind + ' below.'}))));
    }
    // past 80% of a limit, with the fix: the same line `orch usage list` prints; the stronger boxes above already say it
    if (m.near && !m.all_at_limit && !(m.waiting || []).length) {
      // ORCH-2522: a limit of its own gets a button, never a typed command; the CLI line keeps the command
      const fix = m.near_fix;
      const text = fix ? m.near.replace(/ Fix: .*$/, '') : m.near;
      parts.push(h('div', {className: 'banner attn', role: 'status', 'data-near': ''}, h('p', {className: 'grow', text}),
        fix ? h('button', {className: 'btn', type: 'button', 'data-near-fix': '', text: 'Raise it to ' + fix.value,
          onclick: e => act('limit', fix.account + ':' + fix.period + ':' + fix.value, e.currentTarget)}) : null));
    }
    // ORCH-3065: a kind of work runs out within a few hours at today's pace: the same words as Home and the phone
    if (m.runs_out && !m.all_at_limit && !(m.waiting || []).length) {
      parts.push(h('div', {className: 'banner attn', role: 'status', 'data-runs-out': ''}, h('div', {className: 'grow'},
        h('h3', {text: m.runs_out.title}), h('p', {text: m.runs_out.text}))));
    }
    if (m.flapping) {
      parts.push(h('div', {className: 'banner attn', role: 'alert'}, h('div', {className: 'grow'},
        h('h3', {text: 'Accounts switched ' + m.flapping.count + ' times back and forth'}),
        h('p', {text: 'Between ' + stamp(m.flapping.from) + ' and ' + window.UI.clock(m.flapping.to) + '. Another program may be switching accounts too. Turn switching off here or in the other program.'}))));
    }
    for (const w of m.warnings || []) if (w && !/switcher is not installed/.test(w)) parts.push(h('div', {className: 'banner info', role: 'status'}, h('p', {className: 'grow', text: w})));
    if (!m.accounts.length) {
      // D4 (26 Nov): the master's one empty page (.page-empty): what is missing, one sentence; Usage fills it itself
      parts.push(h('section', {className: 'card page-empty state-empty'},
        h('h2', {text: 'No account found yet'}), h('p', {text: 'Usage adds the helper subscriptions it finds and shows their use here. Nothing to do for you.'})));
    } else if (m.one_account && subs.length === 1) {
      parts.push(h('section', {className: 'card page-empty state-empty'},
        h('h2', {text: 'One account found'}), h('p', {text: 'Usage shows its use and warns before it runs out. Switching needs a second account.'})));
    }
    if (m.status) parts.unshift(statusLine(m.status));
    const subsNote = m.one_account || !m.switcher ? '' : m.switching ? 'Switched early, before a limit is reached.' : 'Switching by itself is off: Usage only shows and warns.';
    // W-053 (owner 28 Nov): the accounts with their bars come first (what is used, when it starts again); today's
    // starts, the spread and the history follow below them.
    if (subs.length) parts.push(section('Subscriptions', subsNote, subs));
    // API credits: each its own account, never added together per provider (owner, ORCH-624)
    const gone = m.removed || [];
    const canKey = !!(m.key_new && (m.key_new.providers || []).length);
    if (credits.length || gone.some(r => r.type === 'api-key') || canKey) {
      const creditSection = section('API credits', 'Type what the provider shows as left; orch counts down from it. At 0, off or ended, calls are refused.', credits, creditCard);
      const back = removedRow(gone.filter(r => r.type === 'api-key'), 'credit');
      if (back) creditSection.append(back);
      // ORCH-2747: an API credit with its own key: helpers in this workspace start on it
      if (canKey) creditSection.append(keyAdd());
      parts.push(creditSection);
    }
    // ORCH-2795: model gateways (Databricks AI Gateway): helpers run through them like on any other account
    const gwSection = section('Model gateways', 'Helpers run here by the order, for the kinds of work you pick, up to the limit.', gateways, gatewayCard(m));
    if (m.gateway_new) gwSection.append(gatewayAdd(m));
    parts.push(gwSection);
    const toolSection = section('Helper tools', 'Helpers ask here which one to use and stop at the limit.', tools);
    // a limit over all accounts of a provider is not offered any more (owner, ORCH-624); one saved earlier still
    // counts, so it shows here until it is cleared
    for (const t of m.together || []) if (t.limit != null) toolSection.append(togetherCard(t));
    const toolsBack = removedRow(gone.filter(r => r.type === 'helper-tool'), 'helper tool');
    if (toolsBack) toolSection.append(toolsBack);
    toolSection.append(addCard(m.providers || []));
    parts.push(toolSection);
    if (m.spread && m.spread.sources.length && window.UI?.spark) parts.push(today(m.spread));
    if (m.prepare) parts.push(prepareLine(m.prepare));
    if (m.share) parts.push(spread(m.share));
    if (m.forecast) parts.push(kindsCard(m.forecast));
    parts.push(history(m.history || []));
    // ORCH-2746: whose accounts these are
    if (m.computer_wide) parts.push(h('p', {className: 'meta', text: 'Subscriptions are shared by every workspace on this computer; API credits and helper tools added here belong to this workspace.'}));
    parts.push(h('p', {className: 'meta', text: 'Logins and keys are never shown here.'}));
    if (!embedded) {
      // opened outside the dashboard: a read-only page, so nothing may look clickable (ORCH-93 finding 5)
      parts.unshift(h('div', {className: 'banner info', role: 'status'}, h('p', {className: 'grow', text: 'Open Usage from the dashboard to change it.'})));
      // showing more history lines changes nothing, so it stays a button here too
      for (const el of parts) el.querySelectorAll?.('input,select,button:not([data-reveal])').forEach(c => { c.disabled = true; });
    }
    const keep = document.activeElement?.getAttribute('aria-label');
    $('loaded').replaceChildren(...parts);
    if (keep) document.querySelector('#loaded [aria-label="' + CSS.escape(keep) + '"]')?.focus();
  }

  function show(which) {
    for (const id of ['loading', 'error', 'loaded']) $(id).hidden = id !== which;
    $('view-region').setAttribute('aria-busy', String(which === 'loading'));
  }
  async function load(fresh) {
    try {
      const r = await fetch(P + '/api/page' + (fresh ? '?fresh=1' : ''), {cache: 'no-store'});
      if (!r.ok) throw new Error((await r.text()).slice(0, 300) || 'No answer.');
      model = await r.json();
      draw(model);
      show('loaded');
    } catch (e) {
      if (model) return;  // keep the last good page; the next look tries again
      $('error-text').textContent = e.message || 'No answer.';
      show('error');
    }
  }

  $('auto').addEventListener('change', e => act('switching', e.currentTarget.checked ? 'on' : 'off', e.currentTarget));
  $('retry').addEventListener('click', () => { show('loading'); load(true); });
  load(false);
  // an open 'Remove this limit?' question stays until it is answered
  setInterval(() => { if (!busy && !document.hidden && !document.activeElement?.matches?.('input,select') && !document.querySelector('[data-confirm]')) load(false); }, 30000);
})();
