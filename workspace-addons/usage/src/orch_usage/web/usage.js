// The Usage page (ORCH-83, owner picked draft C "Overview first" on 6 Dec): an overview of every account that fits
// one screen, and one "Change rules" mode where the rules of every account are one compact form. A change there only
// marks its field; the one Save bar lists the changes in plain words and sends them all at once: the page names the
// verbs and targets (postMessage `orch.save`), the dashboard runs `orch usage act save` as the person and answers how
// many were saved. Adding, removing, checking, keys, Switch by itself and the warnings' buttons stay their own click
// (`orch.act`). It only reads from its own server (GET api/page, api/whatif).
// All text is set with textContent; the look is the master kit only (no page sheet).
(() => {
  'use strict';
  const P = document.documentElement.dataset.prefix || '';
  const $ = id => document.getElementById(id);
  const embedded = window.parent !== window;
  const PERIOD = {'5h': 'per 5 hours', week: 'per week', month: 'per month', until: 'until a date'};
  const PER_WORD = {'5h': '5-hour', week: 'week', month: 'month', until: 'until-a-date'};
  const SHORT = {'5h': '5 hours', week: 'Week', month: 'Month', until: 'Until the date'};
  const TYPE = {subscription: 'Subscription', 'api-key': 'API key', 'helper-tool': 'Helper tool'};
  const STATE = {'in-use': ['In use now', 'pill done'], ready: ['Ready', 'pill'], full: ['Full', 'pill needs'], limit: ['Over its limit', 'pill needs'], off: ['Off', 'pill'], missing: ['Not found', 'pill needs']};
  const KINDS = [['lead', 'Lead'], ['code', 'Code'], ['reviews', 'Reviews'], ['builds', 'Builds'], ['scripts', 'Scripts'], ['helpers', 'Helpers']];
  const KIND_WORD = Object.fromEntries(KINDS);
  // Which model the kinds of work on this account may use: never more than orch's own pick; a person's choice wins.
  const MODELS = [['any', 'Any'], ['first', 'Small first'], ['small', 'Small only']];
  const MODEL_WORD = Object.fromEntries(MODELS);
  const ORD = ['first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth'];
  const LABEL = /^[\p{L}\p{N}][\p{L}\p{N} /._()&+-]{0,63}$/u;  // as acts.py reads it: umlauts are letters too (ORCH-6729)
  const NUMBER = /^\d{1,7}(\.\d{1,4})?$/;
  let model = null, busy = false;
  // The toast names what was saved: the account's name and the kind of change (the clicks that stay their own).
  const nameOf = target => model?.accounts.find(a => a.id === target.split(':')[0])?.label || 'Account';
  const WHAT = {limit: t => nameOf(t) + (model?.accounts.find(a => a.id === t.split(':')[0])?.type === 'subscription' ? ': stop' : ': limit'), switching: () => 'Switching by itself', route: () => 'How helpers get an account', remove: t => nameOf(t) + ' removed',
    add: t => t.split(':').slice(6).join(':') + ' added', check: t => nameOf(t) + ': checked', restore: t => removedName(t) + ' is back',
    seen: () => 'Warning', switcher: t => t === 'follow' ? 'Follow' : 'Take over',
    show: t => otherName(t) + (t.endsWith(':on') ? ' shown' : ' no longer shown')};
  let OTHER_WORDS = {};  // id -> label, from the page's others.can_show and tiles
  const otherName = t => OTHER_WORDS[t.split(':')[0]] || 'Subscription';
  const removedName = id => model?.removed?.find(r => r.id === id)?.label || 'It';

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
  // the kit's one icon set (fixed drawings from icons.js, never page data)
  function ic(name, size) {
    if (!window.icon) return null;
    const t = document.createElement('template');
    t.innerHTML = window.icon(name, size || 16);
    return t.content.firstChild;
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
  const clean = v => String(v).trim().replace(/\s+/g, '').replace(/[%$]/g, '');
  const same = (x, y) => JSON.stringify(x) === JSON.stringify(y);
  const cap = w => w.charAt(0).toUpperCase() + w.slice(1);
  // An end at the end of a day is kept as the next day 00:00: say the day itself, 23:59, like the draft.
  function endWords(iso) {
    if (/^\d{4}-\d\d-\d\d$/.test(iso)) return dateWords(iso);
    const d = new Date(iso);
    if (/Z$/.test(iso) && d.getHours() === 0 && d.getMinutes() === 0) d.setMinutes(-1);
    return /Z$/.test(iso) ? whenWords(d.toISOString()) : stamp(iso);
  }

  // ---- talking to the dashboard ----
  const asked = new Map();
  addEventListener('message', e => {
    const d = e.data;
    if ((e.origin !== location.origin && !(window.OrchFrame || {}).on) || e.source !== window.parent || !d || typeof d !== 'object' || !asked.has(d.id)) return;
    if (d.type === 'orch.act.done') asked.get(d.id)({ok: true, answer: d.answer});
    // the dashboard passes on only plain numbers of a Save: how many of how many, why the next one was not, and its hints
    else if (d.type === 'orch.save.done') asked.get(d.id)({ok: true, answer: {revision: d.revision, changed: d.changed, saved: d.saved, of: d.of, refused: d.refused, hints: d.hints}});
    else if (d.type === 'orch.act.failed' || d.type === 'orch.save.failed') asked.get(d.id)({ok: false, stale: d.stale === true, error: typeof d.error === 'string' ? d.error.slice(0, 300) : ''});
  });
  function ask(msg, ms) {
    return new Promise(resolve => {
      const id = Array.from(crypto.getRandomValues(new Uint8Array(12)), b => (b % 36).toString(36)).join('');
      const timer = setTimeout(() => finish({ok: false, error: 'The dashboard did not answer. Reload the page and try again.'}), ms);
      function finish(r) { clearTimeout(timer); asked.delete(id); resolve(r); }
      asked.set(id, finish);
      // sandboxed frame: its own origin is opaque (location.origin is still the dashboard's address), so the dashboard checks this frame and its code (kit/frame.js), not an origin
      window.parent.postMessage({...msg, id, chan: (window.OrchFrame || {}).chan}, location.origin);
    });
  }
  // A model gateway's or API key's form (ORCH-2795, ORCH-2747): the dashboard's Save sends it to `orch usage act save`
  // on stdin only, so the token never reaches a command line, a log or an answer. Only right after the person's click.
  function saveGateway(itemId, revision, form, control, done) {
    if (!embedded) { say('Open Usage from the dashboard to change it.', 'error'); return; }
    if (busy) return;
    busy = true;
    if (control) control.disabled = true;
    ask({type: 'orch.save', target: itemId, revision, text: JSON.stringify(form)}, 60000).then(async r => {
      busy = false;
      if (r.ok) say(done || ((form.label || 'Gateway') + ' saved. The check below says whether it works.'));
      else say(r.error || 'That could not be saved. Nothing was changed.', 'error');
      await load(true);
      ownRevision();
    });
  }
  function say(text, kind, undo) {
    const live = $('local-feedback');
    live.textContent = text;
    if (window.UI?.toast) window.UI.toast(text, undo || null, kind);
  }
  // one click that stays its own (add, remove, check, Switch by itself, a warning's button)
  async function act(verb, target, control) {
    if (!embedded) { say('Open Usage from the dashboard to change it.', 'error'); return load(); }
    if (busy || saving) return;
    busy = true;
    if (control) control.disabled = true;
    const r = await ask({type: 'orch.act', verb, target}, 30000);
    busy = false;
    const what = WHAT[verb] ? WHAT[verb](target) : 'Change';
    if (r.ok && verb === 'remove' && r.answer?.changed !== false) say(what, null, () => act('restore', target));  // ORCH-6585
    else if (r.ok) say(r.answer?.changed === false ? what + ': already like that.' : verb === 'restore' ? what : what + ' saved');
    else say(r.error || 'That could not be saved. Nothing was changed.', 'error');
    await load(true);
    ownRevision();
  }

  // ---- the changes not saved yet (Change rules) ----
  // Every change is kept as the new value of one field over the page model (edits); a field set back to what is saved
  // is no change any more. After a reload the saved values are the new base, so what was saved drops out by itself.
  let editing = false, edits = null, editRev = '', saving = false, note = null, leaving = false, lastK = '';
  const emptyEdits = () => ({acc: {}, order: {}, together: {}, share: {}});
  edits = emptyEdits();
  // the person's own click changed a rule: the Save that follows goes on top of it
  const ownRevision = () => { if (editing && model) editRev = model.rules_save.revision; };
  const kindSort = list => KINDS.map(k => k[0]).filter(k => list.includes(k));
  function groupsOf(m) {
    const by = f => m.accounts.filter(f).sort((a, b) => a.order - b.order);
    return {sub: by(a => a.type === 'subscription' && !a.gateway), tool: by(a => a.type === 'helper-tool' && !a.gateway),
      api: by(a => a.type === 'api-key' && !a.gateway), gw: by(a => !!a.gateway)};
  }
  const accById = id => model.accounts.find(a => a.id === id);
  function baseOf(a) {
    return {on: !!a.on, limits: a.limits.map(l => ({period: l.period, value: num(l.value), until: l.until_local || (l.until ? day(l.until) : '')})),
      for: kindSort(a.for || []), model: a.model || 'any', end: a.ends_local || '', left: '',
      stops: Object.fromEntries(Object.entries(a.model_stops || {}).map(([m, v]) => [m, num(v)]))};
  }
  const curOf = a => ({...baseOf(a), ...(edits.acc[a.id] || {})});
  function setAcc(a, field, value) {
    const o = edits.acc[a.id] || (edits.acc[a.id] = {});
    if (same(value, baseOf(a)[field])) delete o[field]; else o[field] = value;
    if (!Object.keys(o).length) delete edits.acc[a.id];
  }
  const baseOrder = g => groupsOf(model)[g].map(a => a.id);
  function curOrder(g) {
    const b = baseOrder(g), o = edits.order[g];
    if (!o) return b;
    const keep = o.filter(id => b.includes(id));
    return [...keep, ...b.filter(id => !keep.includes(id))];
  }
  function moveAcc(g, id, d) {
    const l = curOrder(g).slice(), i = l.indexOf(id), j = i + d;
    if (i < 0 || j < 0 || j >= l.length) return;
    [l[i], l[j]] = [l[j], l[i]];
    if (same(l, baseOrder(g))) delete edits.order[g]; else edits.order[g] = l;
  }
  // How work is spread: the saved share (or the even spread the page shows without one), a picked ready-made spread,
  // and the fields changed on top of it
  const SHARE_FIELDS = ['week_pct', 'by_day', 'api_for', 'tool_one_in', 'when_ahead', 'day_dollars'];
  const evenShare = v => (v.presets.find(p => p.id === 'even') || v.presets[0]).share;
  function shareRef() {
    const v = model.share, e = edits.share;
    if (e.preset) return v.presets.find(p => p.id === e.preset).share;
    return e.clear || !v.share ? evenShare(v) : v.share;
  }
  function curShare() {
    const out = {...shareRef()};
    for (const k of SHARE_FIELDS) if (k in edits.share) out[k] = edits.share[k];
    return out;
  }
  function setShare(field, value) {
    if (same(value, shareRef()[field])) delete edits.share[field]; else edits.share[field] = value;
  }
  function curPreset() {
    const v = model.share, e = edits.share;
    if (e.preset) return e.preset;
    if (e.clear || SHARE_FIELDS.some(k => k in e)) return null;
    return v.preset;
  }

  // The list sent by Save: [verb, target] pairs with their plain words, in an order that applies right one after the
  // other: the moves first (absolute places, smallest first), then per account, then the money limit over a provider,
  // then the spread. `k` names the field it came from (its quiet tint); `tryIt` changes get the what-if line.
  function computeChanges() {
    const list = [], problems = [];
    if (!model) return {list, problems};
    const G = groupsOf(model), moves = [];
    for (const g of Object.keys(G)) {
      const b = G[g].map(a => a.id), c = curOrder(g);
      if (same(b, c)) continue;
      const places = G[g].map(a => a.order).sort((x, y) => x - y);
      c.forEach((id, i) => {
        if (b[i] === id) return;
        moves.push({verb: 'order', target: id + ':' + places[i], place: places[i], k: 'order:' + id,
          words: accById(id).label + ' moves to ' + (ORD[i] || 'place ' + (i + 1)), quiet: b.indexOf(id) < i});
      });
    }
    moves.sort((x, y) => x.place - y.place);
    list.push(...moves);
    for (const g of ['sub', 'tool', 'api', 'gw']) for (const a of G[g]) accChanges(a, list, problems);
    for (const t of model.together || []) {
      if (!(t.provider in edits.together)) continue;
      const v = edits.together[t.provider];
      if (v && !NUMBER.test(v)) { problems.push(t.label + ': write a number, like 100, or leave it empty for no limit.'); continue; }
      list.push({verb: 'together', target: t.provider + ':' + (v ? '$' + v : 'none'), k: 'tog:' + t.provider,
        words: t.label + ': limit ' + (v ? '$' + v + ' a month' : 'none')});
    }
    if (model.share) shareChanges(model.share, list);
    return {list, problems};
  }
  // The saved limits next to the ones in the form: the same period first (the server keeps them sorted by period, so
  // never by place), then what is left one by one in order (a period changed in the form), then added or removed.
  // Each pair: [saved, in the form, its place in the form or -1].
  function limitPairs(bl, cl) {
    const pairs = [], restB = [], restC = [];
    const taken = new Set();
    cl.forEach((lc, i) => {
      const j = bl.findIndex((lb, x) => !taken.has(x) && lb.period === lc.period);
      if (j >= 0) { taken.add(j); pairs.push([bl[j], lc, i]); } else restC.push(i);
    });
    bl.forEach((lb, x) => { if (!taken.has(x)) restB.push(lb); });
    restC.forEach((i, n) => pairs.push([restB[n], cl[i], i]));
    restB.slice(restC.length).forEach(lb => pairs.push([lb, undefined, -1]));
    return pairs;
  }
  // Where a subscription stops (owner, ORCH-4914): one word, one place. '5h' and 'week' are its windows, any other
  // name is one model's week. An empty 5 hours field means the default stop Usage then applies.
  const STOP_HINT = 'a stop is a percent above 0 and at most 100%, or empty.';
  const stopOk = v => NUMBER.test(v) && Number(v) > 0 && Number(v) <= 100;
  const stopName = w => w === '5h' ? '5 hours' : w === 'week' ? 'week' : cap(w) + ' week';
  const noStopWords = (a, w) => (a.default_stops || {})[w] != null ? stopName(w) + ' back to the default stop, ' + num(a.default_stops[w]) + '%' : 'no ' + stopName(w) + ' stop';
  function accChanges(a, list, problems) {
    const b = baseOf(a), c = curOf(a), n = a.label, id = a.id, k = 'acc:' + id + ':';
    const show = v => amount(Number(v), a.unit);
    if (b.on !== c.on) list.push({verb: c.on ? 'on' : 'off', target: id, k: k + 'on', words: n + ' turned ' + (c.on ? 'on' : 'off'), tryIt: true});
    const gone = [], periods = [], values = [], added = [], isSub = a.type === 'subscription';
    for (const [lb, lc, i] of limitPairs(b.limits, c.limits)) {
      const key = isSub ? k + 'stop:' + (lc || lb).period : k + 'lim:' + i;
      if (isSub && lc && lc.value !== '' && !stopOk(lc.value)) { problems.push(n + ': ' + STOP_HINT); continue; }
      if (lc && lc.value !== '' && !NUMBER.test(lc.value)) { problems.push(n + ': write a number, like 90.'); continue; }
      if (lc && lc.value !== '' && lc.period === 'until' && !lc.until) { problems.push(n + ': pick the date the limit counts until.'); continue; }
      const tail = lc && lc.period === 'until' ? ':' + lc.until : '';
      if (lb && (!lc || lc.value === '')) {
        gone.push({verb: 'limit', target: id + ':' + lb.period + ':none', k: i < 0 ? k + 'lim:gone:' + lb.period : key, words: isSub ? n + ': ' + noStopWords(a, lb.period) + ' (was ' + show(lb.value) + ')' : n + ': no ' + PER_WORD[lb.period] + ' limit (was ' + show(lb.value) + ')'});
      } else if (!lb && lc && lc.value !== '') {
        added.push({verb: 'limit', target: id + ':' + lc.period + ':' + lc.value + a.unit + tail, k: key, tryIt: lc.period !== 'until',
          words: isSub ? n + ' stops at ' + show(lc.value) + ' (' + stopName(lc.period) + ')' : n + ': new limit ' + show(lc.value) + ' ' + PERIOD[lc.period]});
      } else if (lb && lc) {
        if (lb.period !== lc.period) {
          periods.push({verb: 'period', target: id + ':' + lb.period + ':' + lc.period + tail, k: key, tryIt: lc.period !== 'until',
            words: n + ' limit counts ' + PERIOD[lc.period] + ' (was ' + PERIOD[lb.period] + ')'});
        }
        if (Number(lb.value) !== Number(lc.value) || (lb.period === lc.period && lc.period === 'until' && lb.until !== lc.until)) {
          values.push({verb: 'limit', target: id + ':' + lc.period + ':' + lc.value + a.unit + tail, k: key, tryIt: lc.period !== 'until',
            words: isSub ? n + ' stops at ' + show(lb.value) + ' → ' + show(lc.value) + ' (' + stopName(lc.period) + ')' : n + ' ' + PER_WORD[lc.period] + ' limit ' + show(lb.value) + ' → ' + show(lc.value)});
        }
      }
    }
    list.push(...gone, ...periods, ...values, ...added);
    // a stop of one model's week (only that model's helpers stop there)
    for (const m of new Set([...Object.keys(b.stops), ...Object.keys(c.stops)])) {
      const was = b.stops[m] || '', now = c.stops[m] || '';
      if (was === now) continue;
      if (now && !stopOk(now)) { problems.push(n + ': ' + STOP_HINT); continue; }
      list.push({verb: 'stop', target: id + ':' + m + ':' + (now || 'none'), k: k + 'stop:' + m,
        words: now ? n + ' stops at ' + (was ? was + '% → ' : '') + now + '% (' + stopName(m) + ')' : n + ': ' + noStopWords(a, m) + ' (was ' + was + '%)'});
    }
    if (!same(b.for, c.for)) {
      list.push({verb: 'for', target: id + ':' + (c.for.length ? c.for.join(',') : 'any'), k: k + 'for',
        words: n + (c.for.length ? ' only for ' + c.for.map(x => KIND_WORD[x]).join(', ') : ' for every kind of work')});
    }
    if (b.model !== c.model) list.push({verb: 'model', target: id + ':' + c.model, k: k + 'model', words: n + ' model: ' + MODEL_WORD[c.model]});
    if (b.end !== c.end) {
      list.push({verb: 'end', target: id + ':' + (c.end || 'none'), k: k + 'end', drop: [id, 'end'],
        words: c.end === 'reset' ? n + ' ends at its next reset' : c.end ? n + ' ends ' + endWords(c.end) : n + ': no end'});
    }
    if (c.left !== '') {
      const v = /^\d+,\d{1,2}$/.test(c.left) ? c.left.replace(',', '.') : c.left;  // 73,40 is 73.40 (a decimal comma), never 7340
      if (!NUMBER.test(v)) problems.push(n + ': write an amount, like 73.40, or 0.');
      else list.push({verb: 'left', target: id + ':' + v, k: k + 'left', drop: [id, 'left'], value: v, words: n + ': left now $' + v});
    }
  }
  const oneIn = n => n === 0 ? 'none' : n === 1 ? 'all' : 'one in ' + n;
  const aheadChoices = tool => [['api', 'API credit'], ['tool', tool], ['both', 'API credit, then ' + tool], ['none', 'Stay on the subscriptions']];
  function shareChanges(v, list) {
    const e = edits.share;
    if (e.clear) list.push({verb: 'share', target: 'clear', k: 'share:preset', words: 'How work is spread: removed'});
    if (e.preset) list.push({verb: 'share', target: 'preset:' + e.preset, k: 'share:preset', words: 'How work is spread: ' + v.presets.find(p => p.id === e.preset).name});
    const r = shareRef(), c = curShare();
    if (c.week_pct !== r.week_pct || c.by_day !== r.by_day) {
      list.push({verb: 'share', target: 'week:' + c.week_pct + ':' + c.by_day, k: 'share:week', words: 'Subscription week up to ' + c.week_pct + '% by ' + cap(c.by_day)});
    }
    if (!same(c.api_for, r.api_for)) {
      const words = v.kinds.filter(x => c.api_for.includes(x.id)).map(x => x.label).join(', ');
      list.push({verb: 'share', target: 'api:' + (c.api_for.join(',') || 'none'), k: 'share:api', words: 'On API credit: ' + (words || 'nothing')});
    }
    if (c.tool_one_in !== r.tool_one_in) {
      list.push({verb: 'share', target: 'tool:' + c.tool_one_in, k: 'share:tool', words: 'Code tickets on ' + v.tool + ': ' + oneIn(c.tool_one_in)});
    }
    if (c.when_ahead !== r.when_ahead || c.day_dollars !== r.day_dollars) {
      const money = c.when_ahead === 'api' || c.when_ahead === 'both', d = money ? (c.day_dollars ?? 10) : 0;
      const word = (aheadChoices(v.tool).find(x => x[0] === c.when_ahead) || [0, c.when_ahead])[1];
      list.push({verb: 'share', target: 'ahead:' + c.when_ahead + ':' + d, k: 'share:ahead',
        words: 'When a subscription is ahead: ' + word + (money ? ', up to $' + d + ' a day' : '')});
    }
  }

  // ---- the one Save bar (the kit's .bulk-bar): the changes in words, the what-if line, Discard and Save ----
  const bar = {
    count: h('span', {className: 'bulk-count', role: 'status'}),
    list: h('span', {className: 'usage-blist'}),
    then: h('span', {className: 'meta usage-then', 'aria-live': 'polite', 'data-whatif': ''}),
    note: h('p', {className: 'usage-bar-note', role: 'alert', hidden: true}),
    actions: h('div', {className: 'bulk-actions'}),
  };
  bar.node = h('div', {className: 'bulk-bar usage-bar', role: 'region', 'aria-label': 'Changes not saved yet', 'data-save-bar': '', 'data-toast-clear': '', hidden: true},
    h('div', {className: 'usage-bar-t'}, bar.count, bar.list, bar.then, bar.note), bar.actions);
  $('content').append(bar.node);
  let tryTimer = null, trying = 0, tried = '';
  function updateBar() {
    drawBar();
    window.UI?.toastPlace?.();  // a message that is still there moves above the bar, never over its Save (ORCH-6527)
  }
  function drawBar() {
    if (!model) return;
    const {list, problems} = computeChanges();
    const n = list.length;
    bar.node.hidden = !(editing || n);
    if (bar.node.hidden) return;
    bar.node.setAttribute('aria-busy', String(saving));
    // a move takes the others' places too: only the one that moves earlier is named and counted
    const words = list.filter(c => !c.quiet).map(c => c.words), shown = words.length;
    bar.count.textContent = saving ? 'Saving…' : shown ? (shown === 1 ? '1 change' : shown + ' changes') : 'No changes yet';
    bar.list.textContent = words.join('; ');
    bar.list.hidden = !words.length;
    const text = problems[0] || (note && note.text) || '';
    bar.note.textContent = text;
    bar.note.hidden = !text;
    if (leaving) {
      bar.actions.replaceChildren(h('span', {className: 'meta', text: 'Leave without saving ' + (shown === 1 ? '1 change' : shown + ' changes') + '?'}),
        h('button', {type: 'button', className: 'btn danger sm', 'data-f': 'bar-leave', onclick: discard}, 'Discard changes'),
        h('button', {type: 'button', className: 'btn ghost sm', 'data-f': 'bar-stay', onclick: () => { leaving = false; updateBar(); bar.actions.querySelector('[data-f=bar-save]')?.focus(); }}, 'Keep editing'));
    } else {
      const stale = note && note.stale;
      bar.actions.replaceChildren(...[
        h('button', {type: 'button', className: 'btn ghost sm', 'data-f': 'bar-discard', disabled: saving || null, onclick: discard}, n ? 'Discard' : 'Close'),
        stale ? h('button', {type: 'button', className: 'btn outline sm', 'data-f': 'bar-reload', onclick: reloadKeep}, 'Reload') : null,
        h('button', {type: 'button', className: 'btn primary sm', 'data-f': 'bar-save', disabled: saving || !n || problems.length || !embedded || stale || null, onclick: saveAll}, 'Save')].filter(Boolean));
    }
    whatIfLater(list);
  }
  // ORCH-3065: what the last limit, period or on/off change would mean for how long the work lasts (nothing saved)
  function whatIfLater(list) {
    const c = list.find(x => x.tryIt && x.k === lastK);
    const key = c ? c.verb + ' ' + c.target : '';
    if (key === tried) return;
    tried = key;
    clearTimeout(tryTimer);
    const mine = ++trying;  // every edit makes an answer still on its way old: it is not shown
    bar.then.textContent = '';
    bar.then.hidden = true;
    if (!c || !embedded) return;
    tryTimer = setTimeout(() => whatIf(c.verb, c.target, mine), 400);
  }
  async function whatIf(verb, target, mine) {
    try {
      const r = await fetch(P + '/api/whatif?verb=' + encodeURIComponent(verb) + '&target=' + encodeURIComponent(target), {cache: 'no-store'});
      const body = await r.json().catch(() => ({}));
      if (mine !== trying) return;  // the person changed on: an older answer is not shown
      const text = r.ok ? body.text : body.error;
      bar.then.textContent = text ? (r.ok ? 'If you save this: ' + text : text) : '';
      bar.then.hidden = !text;
    } catch (e) {
      bar.then.hidden = true;
    }
  }
  // after a change in a field: its tint and the bar, no new drawing (the caret stays where it is)
  function refresh() {
    const keys = new Set(computeChanges().list.map(c => c.k));
    $('loaded').querySelectorAll('[data-k]').forEach(n => n.classList.toggle('is-changed', keys.has(n.dataset.k)));
    if (note && !note.stale) note = null;
    leaving = false;
    updateBar();
  }
  // after a change that adds or takes away fields (a limit, a move): draw the page again
  function redraw() { if (note && !note.stale) note = null; leaving = false; draw(model); }

  function startEditing() {
    if (!embedded || !model) return;
    editing = true; edits = emptyEdits(); note = null; leaving = false; lastK = '';
    editRev = model.rules_save.revision;
    draw(model);
    $('loaded').querySelector('input:not([type=hidden]),select,button')?.focus();
  }
  function stopEditing() {
    editing = false; edits = emptyEdits(); note = null; leaving = false; lastK = ''; tried = '';
    draw(model);
    $('edit').focus();
  }
  function discard() { stopEditing(); }
  // After a reload the saved values are the new base: drop every edit that is now the same as what is saved (the
  // account fields and the order do that by themselves; the money limit over a provider and the spread need it here)
  function pruneEdits() {
    for (const id of Object.keys(edits.acc)) {
      const a = accById(id);
      if (!a) { delete edits.acc[id]; continue; }
      for (const [f, v] of Object.entries(edits.acc[id])) setAcc(a, f, v);
    }
    for (const g of Object.keys(edits.order)) if (same(curOrder(g), baseOrder(g))) delete edits.order[g];
    for (const t of model.together || []) {
      if (!(t.provider in edits.together)) continue;
      const v = edits.together[t.provider], base = t.limit != null ? num(t.limit) : '';
      if (v === base || (NUMBER.test(v) && base !== '' && Number(v) === Number(base))) delete edits.together[t.provider];
    }
    for (const p of Object.keys(edits.together)) if (!(model.together || []).some(t => t.provider === p)) delete edits.together[p];
    const v = model.share, e = edits.share;
    if (!v) { edits.share = {}; return; }
    if (e.clear && !v.share) delete e.clear;
    if (e.preset && v.share && v.preset === e.preset) {
      // the picked spread is saved: what was changed on top of it now compares with the saved share
      const rest = {};
      for (const k of SHARE_FIELDS) if (k in e) rest[k] = e[k];
      edits.share = rest;
    }
    for (const k of SHARE_FIELDS) if (k in edits.share && same(edits.share[k], shareRef()[k])) delete edits.share[k];
  }
  // "Left now" and "at its next reset" never equal what the page reads back (the balance counts down from then; the
  // reset becomes a date), so a saved one is dropped by the dashboard's count: the first `n` changes were saved. An
  // older dashboard gives no count: then left is saved when the credit reads that amount, a reset when an end is set.
  // Never sent twice: a second "Left now" would start the balance's count again and give back what was spent.
  function dropSaved(list, n) {
    list.forEach((c, i) => {
      if (!c.drop) return;
      const [id, field] = c.drop, a = accById(id), o = edits.acc[id];
      if (!o || !(field in o)) return;
      const went = n != null ? i < n
        : field === 'left' ? !!a && a.credit?.left != null && Number(a.credit.left) === Number(c.value)
        : !!a && (o.end === 'reset' ? !!a.ends_local : (a.ends_local || '') === o.end);
      if (!went) return;
      delete o[field];
      if (!Object.keys(o).length) delete edits.acc[id];
    });
  }
  // ORCH-5411: what the dashboard's answer adds to "Saved", the same sentence the command line gives: with order by
  // pace on, a moved subscription moves back at the next look, and the person must read why and how to keep the order
  function withHints(text, a) {
    const hints = Array.isArray(a && a.hints) ? a.hints.filter(x => typeof x === 'string' && x) : [];
    return hints.length ? text.replace(/\.?$/, '. ') + hints.join(' ') : text;
  }
  // ORCH-6599: the hint after a moved subscription is a message with a button that stays, not a command to type. It
  // runs `orch usage pace off`, a person's choice there too; Undo turns the order by pace on again.
  const PACE_HINT = / To keep your order: orch usage pace off$/;
  let ordersItself = '';
  function takePaceHint(a) {
    const all = Array.isArray(a.hints) ? a.hints : [], mine = all.find(x => typeof x === 'string' && PACE_HINT.test(x));
    ordersItself = mine ? mine.replace(PACE_HINT, '') : '';
    return mine ? {...a, hints: all.filter(x => x !== mine)} : a;
  }
  const paceNote = () => h('div', {className: 'banner info', role: 'status', 'data-pace-note': ''}, h('p', {className: 'grow', text: ordersItself}),
    h('button', {className: 'btn outline sm', type: 'button', text: 'Keep my order', onclick: e => setPace('off', e.currentTarget)}));
  async function setPace(to, control) {
    if (busy || saving || !embedded) return;
    busy = true;
    if (control) control.disabled = true;
    const r = await ask({type: 'orch.act', verb: 'pace', target: to}, 30000);
    busy = false;
    if (r.ok) ordersItself = '';
    const words = !r.ok ? r.error || 'That could not be saved. Nothing was changed.' : to === 'off' ? 'Your order stays.' : 'Usage orders subscriptions by itself again.';
    $('local-feedback').textContent = words;
    window.UI?.toast?.(words, r.ok && to === 'off' ? () => setPace('on') : null, r.ok ? undefined : 'error');
    await load(true);
    ownRevision();
  }
  async function reloadKeep() {
    note = null;
    await load(true);
    pruneEdits();
    editRev = model.rules_save.revision;
    draw(model);
  }
  async function saveAll() {
    if (saving || busy || !embedded) return;
    const {list, problems} = computeChanges();
    if (!list.length || problems.length) return;
    saving = true; note = null; leaving = false;
    updateBar();
    const r = await ask({type: 'orch.save', target: model.rules_save.item, revision: editRev,
      text: JSON.stringify({changes: list.map(c => [c.verb, c.target])})}, 120000);
    if (!r.ok) {
      saving = false;
      const stale = r.stale || /changed since/i.test(r.error || '');
      note = stale ? {text: 'Usage changed since you opened it. Reload; your changes are kept.', stale: true}
        : {text: r.error || 'That could not be saved. Nothing was changed.'};
      updateBar();
      return;
    }
    const a = takePaceHint(r.answer || {});
    await load(true);
    saving = false;
    editRev = model.rules_save.revision;
    const refused = a.refused && Number.isInteger(a.refused.index) ? a.refused : null;
    dropSaved(list, refused ? refused.index : Number.isInteger(a.saved) ? a.saved : null);
    // what was saved is the page's value now and drops out of the list; what is left was not saved
    pruneEdits();
    const left = computeChanges().list;
    if (refused || left.length) {
      // with the dashboard's numbers: the change it refused and why; without them (an older dashboard): reload and compare
      const missed = refused ? list[refused.index] : left.find(c => !c.quiet) || left[0];
      const saved = Number.isInteger(a.saved) ? a.saved : list.length - left.length;
      const of = Number.isInteger(a.of) ? a.of : list.length;
      note = {text: withHints('Saved ' + saved + ' of ' + of + '. Not saved: ' + (missed ? missed.words : 'a change') + (refused && refused.error ? ': ' + refused.error.replace(/\.$/, '') : '') + '.', a)};
      draw(model);
      return;
    }
    say(a.changed === false ? 'Saved. It was already like that.' : withHints('Saved', a));
    stopEditing();
  }

  // ---- drawing: the overview ----
  function stateOf(a) {
    let [text, cls] = STATE[a.state] || STATE.ready;
    if (a.state === 'full') text = a.full_until ? 'Full until ' + stamp(a.full_until) : 'Full';
    if (a.state === 'limit' && a.type === 'subscription' && !a.gateway) text = a.stop_until ? 'Stop reached until ' + stamp(a.stop_until) : 'Stop reached';  // docs/wording.md: Stop
    if (a.active && a.full_until) text = 'In use · full until ' + stamp(a.full_until);
    if (a.gateway) {
      const g = a.gateway, c = g.check;
      if (!g.here) [text, cls] = g.admin ? ['Taken back', 'pill attn'] : ['Not set up here', 'pill attn'];
      else if (c && !c.ok) [text, cls] = ['Does not answer', 'pill needs'];
      else if (a.on && c && c.ok) [text, cls] = ['Works', 'pill'];
    } else if (a.type === 'api-key') {
      const c = a.credit || {};
      // a credit on its own key counts its spend against its limit: nothing to type
      if (a.on && c.left == null && !(a.key && a.key.set)) [text, cls] = ['Not set yet', 'pill attn'];
      if (c.ends && new Date(c.ends) <= new Date()) [text, cls] = ['Ended', 'pill'];
    }
    return [text, cls];
  }
  // ORCH-4911: with one account per helper no account is "in use": the login is only marked, with its state when it is
  // full, and the account the next helper starts on says so
  function statePill(a) {
    const [t, c] = stateOf(a), pill = (text, cls) => h('span', {className: cls, text});
    if (!model.starts) return t === 'Ready' ? null : pill(t, c);
    const next = a.id === model.starts.account ? pill('Next helper starts here', 'pill') : null;
    if (!a.active) return next || (t === 'Ready' ? null : pill(t, c));
    const full = a.full_until ? 'full until ' + window.UI.clock(a.full_until) : a.state === 'in-use' ? '' : t.charAt(0).toLowerCase() + t.slice(1);
    return [next, pill('This computer’s login' + (full ? ' · ' + full : ''), full ? 'pill needs' : 'pill')].filter(Boolean);
  }
  const kindsLong = list => list.length ? 'Only for ' + list.map(x => KIND_WORD[x]).join(', ') : 'For every kind of work';
  const kindsShort = list => !list.length ? 'Every kind of work' : list.length <= 3 ? list.map(x => KIND_WORD[x]).join(', ') : list.length + ' kinds of work';
  function useText(a) {
    if (a.state === 'missing' || a.missing) return 'No longer in the account switcher.';  // off ones too
    return 'No use read yet.';
  }
  function ring(used, limit) {
    const n = h('span', {className: 'usage-ring' + (used >= limit - 2 ? ' is-near' : ''), role: 'img', 'aria-label': num(used) + '% used'}, h('span', {text: Math.round(used) + '%'}));
    n.style.setProperty('--p', String(Math.max(0, Math.min(100, used))));
    return n;
  }
  // ORCH-4795: a subscription's week against its budget (its weekly limit, else the whole week), as one bar line
  const isWeek = b => b.period === 'week' && b.unit === '%' && !b.model && !b.until && typeof b.used === 'number';
  function weekLine(a, b) {
    const budget = b.limit ?? 100, over = b.used >= budget;
    const fill = h('span');
    fill.style.setProperty('--value', Math.max(0, Math.min(100, 100 * b.used / budget)) + '%');
    const words = ['of ' + num(budget) + '%', b.limit == null && b.early != null ? 'stops at ' + num(b.early) + '% (default)' : '', resetWords(b.resets_at, b.used)];
    return h('div', {className: 'usage-week' + (over ? ' is-over' : '')},
      h('div', {className: 'usage-week-t'}, h('span', {text: 'This week'}), h('span', {}, h('strong', {text: num(b.used) + '%'}), ' ', h('span', {className: 'meta', text: words.filter(Boolean).join(' · ')}))),
      h('div', {className: 'progress', role: 'progressbar', 'aria-label': a.label + ': this week against its budget', 'aria-valuemin': '0', 'aria-valuemax': String(budget), 'aria-valuenow': String(Math.min(b.used, budget))}, fill));
  }
  // one window or limit as two short lines: how far it is (of its limit) and when it starts again
  function barLines(b) {
    const used = typeof b.used === 'number' ? b.used : null;
    const head = used == null ? 'not read yet' : amount(used, b.unit) + (b.estimated ? ' (estimated)' : '');
    const right = b.unit === '%' ? resetWords(b.resets_at, used) : (b.until ? 'ends ' + endWords(b.until_local || b.until) : b.resets_at ? resetWords(b.resets_at, true) : '');
    if (b.unit === '%' && !b.until) {  // ORCH-4397 (draft D): one line per window or model: used, its stop, its reset
      const stop = b.limit != null ? 'stops at ' + amount(b.limit, b.limit_unit || '%') : b.early != null ? 'stops at ' + num(b.early) + '% (default)' : 'no stop';
      return [h('span', {}, (b.model ? b.model.charAt(0).toUpperCase() + b.model.slice(1) : SHORT[b.period] || b.label) + ' ' + head + ' ',
        h('span', {className: 'meta', text: stop + (right ? ' · ' + right : '')}))];
    }
    return [h('span', {}, (SHORT[b.period] || b.label) + ' ' + head + ' ',
      b.limit != null ? h('span', {className: 'meta', text: 'of ' + amount(b.limit, b.limit_unit)}) : null),
    right ? h('span', {className: 'meta', text: right}) : null];
  }
  const limitWords = a => a.limits.length ? a.limits.map(l => 'Limit ' + amount(l.value, l.unit || a.unit) + ' ' + PERIOD[l.period].replace('per ', 'a ')).join(', ') : 'No limit';
  function tile(a, pos, host) {
    const c = a.credit || {}, g = a.gateway;
    const kids = [h('div', {className: 'usage-tile-h'}, pos ? h('span', {className: 'badge', text: String(pos)}) : null, h('strong', {text: a.label, title: a.full || null}), statePill(a))];
    if (a.type === 'subscription' && !g) {
      const pct = a.bars.filter(b => b.unit === '%' && typeof b.used === 'number').map(b => ({b, lim: b.limit ?? 100}))
        .sort((x, y) => y.b.used / y.lim - x.b.used / x.lim)[0];
      const week = a.bars.find(isWeek);
      kids.push(a.bars.length ? h('div', {className: 'usage-tile-m'}, pct ? ring(pct.b.used, pct.lim) : null, h('div', {className: 'usage-tl'}, [...a.bars.filter(b => b !== week), ...(a.model_bars || []).map(b => ({...b, limit: b.stop, limit_unit: '%'}))].flatMap(barLines)))
        : h('p', {className: 'meta', text: useText(a)}));
      if (week) kids.push(weekLine(a, week));
    } else if (g) {
      kids.push(h('span', {className: 'meta', text: (a.provider_label ? a.provider_label + ' ' : '') + 'AI Gateway'}));
      if (g.admin) kids.push(h('span', {className: 'meta', text: 'Shared by your admin: the address and key are theirs.'}));  // ORCH-4377
      const check = !g.here ? (g.admin ? 'Your admin took it back.' : 'Set up in another workspace on this computer.') : g.check ? (g.check.ok ? 'Checked ' : 'Does not work, checked ') + stamp(g.check.at) : 'Not checked yet.';
      kids.push(h('span', {className: 'meta', text: check}));
      if (g.here) { const ml = modelsLine(g); if (ml) kids.push(ml); }
      kids.push(h('span', {className: 'meta'}, 'Today ', h('strong', {className: 'usage-money', text: usd(c.spent_today || 0)}), ' · this month ', h('strong', {className: 'usage-money', text: usd(c.spent_month || 0)})));
      const close = () => { host.className = ''; host.replaceChildren(); };
      if (!g.here && !g.admin) kids.push(h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn outline sm', onclick: () => openForm(host, gatewayForm(model, a, close))}, 'Set up here')));
    } else if (a.type === 'api-key') {
      kids.push(c.left != null ? h('span', {}, h('strong', {text: 'Left ' + usd(c.left)}))
        : h('span', {className: 'meta', text: a.key && a.key.set ? 'On its own API key' : 'Left: not set yet'}));
      kids.push(h('span', {className: 'meta'}, 'Today ', h('strong', {className: 'usage-money', text: usd(c.spent_today || 0)}), ' · this month ', h('strong', {className: 'usage-money', text: usd(c.spent_month || 0)})));
    } else if (a.bars.length) {
      kids.push(h('div', {className: 'usage-tl'}, [...a.bars, ...(a.model_bars || []).map(b => ({...b, limit: b.stop, limit_unit: '%'}))].flatMap(barLines)));
    } else {
      kids.push(h('span', {className: 'meta', text: 'Spend not counted yet'}));
    }
    const end = a.ends ? ' · ends ' + endWords(a.ends_local || a.ends) : '';
    const modelWord = a.model && a.model !== 'any' ? ' · ' + MODEL_WORD[a.model] : '';
    kids.push(h('span', {className: 'meta', text: a.type === 'subscription' && !g ? kindsLong(a.for || []) + modelWord + end : limitWords(a) + ' · ' + kindsShort(a.for || []) + modelWord + end}));
    return h('article', {className: 'card usage-tile' + (a.type === 'subscription' && !g ? ' is-sub' : '') + (a.on ? '' : ' is-dim'), 'data-acc': a.id}, kids);
  }
  // ORCH-4398: a ChatGPT plan and GitHub Copilot, shown only: their use, read only; helpers never start on them
  function otherTile(o) {
    const unread = o.status !== 'ok';
    const kids = [h('div', {className: 'usage-tile-h'}, h('strong', {text: o.label}),
      unread ? h('span', {className: 'pill attn', text: 'Not readable'}) : null)];
    const pct = o.bars.filter(b => typeof b.used === 'number').sort((x, y) => y.used - x.used)[0];
    if (!unread && o.bars.length) kids.push(h('div', {className: 'usage-tile-m'}, pct ? ring(pct.used, 100) : null, h('div', {className: 'usage-tl'}, o.bars.flatMap(barLines))));
    if (o.note) kids.push(h('p', {className: 'meta', text: o.note}));
    if (!unread && o.fetched_at) kids.push(h('span', {className: 'meta', text: 'Read ' + stamp(o.fetched_at)}));
    kids.push(h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn ghost sm', onclick: e => act('show', o.id + ':off', e.currentTarget)}, 'Stop showing')));
    return h('article', {className: 'card usage-tile', 'data-other': o.id}, kids);
  }
  function openForm(host, nodes) {
    host.className = 'card pad stack';
    host.replaceChildren(...nodes);
    host.querySelector('input:not([disabled])')?.focus({preventScroll: true});
    host.scrollIntoView({block: 'nearest'});  // the whole form, not only its first field (ORCH-6527)
  }
  function group(title, words, list, extra) {
    return h('section', {className: 'usage-grp', 'aria-label': title},
      h('h2', {className: 'usage-lh'}, title + ' ', words ? h('span', {className: 'meta', text: words}) : null),
      list.length ? h('div', {className: 'usage-tiles'}, list) : null, extra);
  }

  // Removed credits and helper tools stay with their history; one click brings one back (rule and amount left kept).
  function removedRow(list, what) {
    if (!list.length) return null;
    const head = list.length === 1 ? '1 removed ' + what + ':' : list.length + ' removed ' + what + 's:';
    return h('div', {className: 'row'}, h('span', {className: 'meta', text: head}),
      list.map(r => h('span', {className: 'row'}, h('span', {text: r.label}),
        h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Bring back ' + r.label,
          onclick: e => act('restore', r.id, e.currentTarget)}, 'Bring back'))));
  }

  // ---- the forms that stay their own click: add a helper tool, an API key, a model gateway ----
  // Add an API credit or helper tool: its name here, the provider, the name the credit skill already uses to find
  // its key (never the key), the kinds of work, a monthly limit and the day the month starts again.
  function addForm(providers, close) {
    const label = h('input', {className: 'input', autocomplete: 'off', maxlength: '64', 'aria-label': 'Name shown here'});
    const name = h('input', {className: 'input', autocomplete: 'off', maxlength: '32', size: '10', 'aria-label': 'Name the credit skill uses'});
    const provider = h('select', {'aria-label': 'Provider'}, providers.map((p, j) => h('option', {value: p.id, selected: j === 0 || null, text: p.label})));
    const type = h('select', {'aria-label': 'Type'}, h('option', {value: 'helper-tool', text: 'Helper tool'}), h('option', {value: 'api-key', text: 'API credit'}));
    const limit = h('input', {className: 'input', inputmode: 'decimal', size: '6', placeholder: 'none', 'aria-label': 'Limit in $ per month'});
    const resets = datePick('Month starts again on', '', () => {});
    const kinds = new Set();
    const chips = KINDS.map(([k, word]) => h('button', {type: 'button', className: 'chip-btn', 'aria-pressed': 'false', 'data-kind': k,
      onclick: e => { const on = !kinds.has(k); if (on) kinds.add(k); else kinds.delete(k); e.currentTarget.classList.toggle('sel', on); e.currentTarget.setAttribute('aria-pressed', String(on)); }}, word));
    const add = h('button', {type: 'button', className: 'btn primary sm', onclick: e => {
      const l = label.value.normalize('NFC').trim(), n = name.value.trim(), v = limit.value.trim().replace(/[\s$]/g, '');
      if (!LABEL.test(l)) { label.setAttribute('aria-invalid', 'true'); return say('Give it a short name with letters and numbers.', 'error'); }
      if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$/.test(n)) { name.setAttribute('aria-invalid', 'true'); return say('Write the name the credit skill uses for it, like main. Never the key.', 'error'); }
      if (v && !NUMBER.test(v)) { limit.setAttribute('aria-invalid', 'true'); return say('Write a number, like 100, or leave it empty for no limit.', 'error'); }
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
      h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn ghost sm', onclick: close}, 'Cancel'), add)];
  }

  // A model gateway (ORCH-2795): helpers run through it by its place in the order, for its kinds of work, up to its
  // limit. Its address and token stay in the key store; the page shows only whether it answers (its last check).
  function gatewayForm(m, a, onCancel) {
    const label = h('input', {className: 'input', autocomplete: 'off', maxlength: '64', value: a ? a.label : 'Databricks EU', disabled: a ? true : null, 'aria-label': 'Name shown here'});
    const url = h('input', {className: 'input', autocomplete: 'off', inputmode: 'url', placeholder: 'https://adb-123.azuredatabricks.net', 'aria-label': 'Databricks workspace address'});
    const token = h('input', {className: 'input', type: 'password', autocomplete: 'new-password', 'aria-label': 'Token'});
    const limit = h('input', {className: 'input amount', inputmode: 'decimal', placeholder: 'none', 'aria-label': 'Limit in $ per month'});
    const kinds = new Set();
    const chips = KINDS.map(([k, word]) => h('button', {type: 'button', className: 'chip-btn', 'aria-pressed': 'false', 'data-kind': k,
      onclick: e => { const on = !kinds.has(k); if (on) kinds.add(k); else kinds.delete(k); e.currentTarget.classList.toggle('sel', on); e.currentTarget.setAttribute('aria-pressed', String(on)); }}, word));
    const save = h('button', {type: 'button', className: 'btn primary sm', onclick: e => {
      const l = label.value.normalize('NFC').trim(), u = url.value.trim(), t = token.value.trim(), v = limit.value.trim().replace(/[\s$]/g, '');
      if (!a && !LABEL.test(l)) { label.setAttribute('aria-invalid', 'true'); return say('Give it a short name with letters and numbers.', 'error'); }
      if (!a && !u) { url.setAttribute('aria-invalid', 'true'); return say('Paste the Databricks workspace address, like https://adb-123.azuredatabricks.net.', 'error'); }
      if (!t && !u) { token.setAttribute('aria-invalid', 'true'); return say('Paste a token from the Databricks workspace.', 'error'); }
      if (!a && !t) { token.setAttribute('aria-invalid', 'true'); return say('Paste a token from the Databricks workspace.', 'error'); }
      if (v && !NUMBER.test(v)) { limit.setAttribute('aria-invalid', 'true'); return say('Write a number, like 100, or leave it empty for no limit.', 'error'); }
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
  // The allowed list to save: empty (every model, also ones the gateway adds later) while none is turned off (ORCH-5540).
  function allowedToSave(listed, allowed) {
    return listed.every(n => allowed.has(n)) ? [] : listed.filter(n => allowed.has(n));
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
      saveGateway(g.item, m.gateway_new.revision, {models, allowed: allowedToSave(listed, allowed)}, e.currentTarget, a.label + ' models saved. The check below says whether they work.');
    }}, 'Save');
    return [
      h('h3', {text: 'Models of ' + a.label}),
      h('p', {className: 'meta', text: 'Helpers get only the three models picked here. Turn off the models they must never use.'}),
      h('div', {className: 'row'}, h('span', {className: 'meta', text: 'Allowed'}), chips),
      h('div', {className: 'row'}, FAMILIES.map(([f, word]) => h('label', {className: 'field meta'}, word, selects[f]))),
      h('div', {className: 'row'}, h('button', {type: 'button', className: 'btn ghost sm', onclick: onCancel}, 'Cancel'), save)];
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
      const l = label.value.normalize('NFC').trim(), k = key.value.trim(), v = limit.value.trim().replace(/[\s$]/g, '');
      if (!a && !LABEL.test(l)) { label.setAttribute('aria-invalid', 'true'); return say('Give it a short name with letters and numbers.', 'error'); }
      if (!k || /\s/.test(k)) { key.setAttribute('aria-invalid', 'true'); return say('Paste the API key from the provider\'s console.', 'error'); }
      if (v && !NUMBER.test(v)) { limit.setAttribute('aria-invalid', 'true'); return say('Write a number, like 150, or leave it empty for no limit.', 'error'); }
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
  // one Add button; its form opens in the box under the tiles (the box is a card only while the form is open)
  function addButton(text, data, form) {
    const host = h('div', {[data]: ''});
    const close = () => { host.className = ''; host.replaceChildren(); };
    return {host, button: h('button', {type: 'button', className: 'btn outline sm', onclick: () => openForm(host, form(close))}, ic('plus', 14), ' ' + text)};
  }

  // ---- helper starts in words (Started today, By workspace) ----
  const startsWord = n => n + (n === 1 ? ' start' : ' starts');
  // ---- Preparing new tickets: used of the daily limit, one line under Today (ORCH-811, draft C) ----
  function prepareLine(p) {
    const words = !p.on ? [h('span', {className: 'meta', text: 'off'})]
      : [h('strong', {'data-key': 'usage-prepare-used', text: String(p.used)}), ' ',
        h('span', {className: 'meta', text: 'of ' + p.limit + (p.free_at
          ? ' · full until ' + window.UI.clock(p.free_at) + ': new tickets stay as saved, Start still works'
          : ' in the last 24 hours')})];
    // the switch and the limit live in dashboard Settings, Limits (ORCH-5017); outside the dashboard nothing looks clickable
    const change = embedded ? h('a', {className: 'btn ghost sm', href: '/#settings/limits', target: '_top', text: 'Change in Settings'}) : null;
    return h('section', {className: 'card', 'data-key': 'usage-prepare'},
      h('div', {className: 'list-row'}, h('span', {className: 'grow'}, 'Preparing new tickets: ', ...words), change));
  }
  // ---- Started today (ORCH-4397, owner picked draft D): how the helper starts split over the accounts, then every
  // start with its time, ticket, why it went there, its model and account ----
  const MODEL_NAME = m => m ? m.charAt(0).toUpperCase() + m.slice(1) : '';
  function startedToday(sp) {
    const src = sp.sources.filter(s => s.type === 'subscription' || s.helpers || s.type === 'api-key');
    const tone = new Map(src.map((s, i) => [s.id, String(Math.min(i + 1, 3))]));
    const n = src.reduce((t, s) => t + (s.helpers || 0), 0);
    const list = src.flatMap(s => (s.today || []).map(e => ({...e, acc: s}))).sort((x, y) => x.at < y.at ? -1 : 1);
    const key = s => h('span', {className: 'split-key', 'data-tone': tone.get(s.id), 'aria-hidden': 'true'});
    const kids = [h('div', {className: 'card-h'}, h('h2', {text: 'Started today'}), h('span', {className: 'meta', text: n ? n + (n === 1 ? ' helper' : ' helpers') : ''}))];
    if (!n) {
      kids.push(h('p', {className: 'meta pad', 'data-key': 'usage-started-none', text: 'No helper started today.'}));
    } else {
      const parts = src.filter(s => s.helpers);
      kids.push(h('div', {className: 'pad stack'},
        h('div', {className: 'split-bar', role: 'img', 'aria-label': 'Started today: ' + src.map(s => s.label + ' ' + (s.helpers || 0)).join(', ')},
          parts.map(s => { const g = h('span', {className: 'split-seg', 'data-tone': tone.get(s.id)}, h('span', {text: s.label + ' ' + s.helpers})); g.style.setProperty('--n', String(s.helpers)); return g; })),
        h('div', {className: 'split-legend'}, src.flatMap((s, i) => [i ? h('span', {className: 'dot-sep', 'aria-hidden': 'true', text: '·'}) : null,
          h('span', {}, key(s), s.label + ' ', h('strong', {text: String(s.helpers || 0)}))]))));
      kids.push(h('div', {'data-key': 'usage-started'}, list.map(e => h('div', {className: 'list-row start-row'},
        h('span', {className: 'meta usage-when', text: window.UI?.clock ? window.UI.clock(e.at) : e.at.slice(11, 16)}),
        h('div', {className: 'start-row-t'},
          h('span', {}, e.key ? (embedded && e.ticket ? h('a', {href: '/#ticket/' + encodeURIComponent(e.ticket), target: '_top', text: e.key}) : h('strong', {text: e.key})) : null, e.key && e.title ? ' ' : null, e.title || (e.key ? '' : 'A helper')),
          e.why ? h('span', {className: 'meta'}, h('span', {className: 'start-why', text: 'why'}), ' ' + e.why) : null),
        h('div', {className: 'start-row-c'}, e.model ? h('span', {className: 'chip outline', text: MODEL_NAME(e.model)}) : null,
          h('span', {className: 'chip outline acc-chip', 'data-tone': tone.get(e.acc.id)}, key(e.acc), e.acc.label))))));
    }
    if ((sp.workspaces || []).length) kids.push(h('p', {className: 'meta pad', text: 'By workspace: ' + sp.workspaces.map(w => w.name + ' ' + startsWord(w.starts)).join('; ')}));
    return h('section', {className: 'card', 'aria-label': 'Started today', 'data-key': 'usage-started-today'}, kids);
  }

  // ORCH-3065: how long each kind of work lasts at today's pace; the accounts it may use, in order, on a hover
  const SOON = new Set(['soon', 'out']);
  function kindsCard(fc) {
    // ORCH-3740: a kind whose use is not read yet shows no pill; with none read there is nothing to say yet
    if (fc.kinds.every(r => r.state === 'unknown')) return null;
    const box = h('section', {className: 'card', 'data-kinds': ''},
      h('div', {className: 'card-h'}, h('h2', {text: 'Kinds of work'}), h('span', {className: 'meta', text: fc.pace.words})));
    for (const r of fc.kinds) {
      const who = r.accounts.length ? r.accounts.join(' → ') : 'No account';
      box.append(h('div', {className: 'list-row', 'data-kind': r.kind, title: r.none_set ? who + ' · no account set for it, so it uses the subscriptions' : who},
        h('strong', {className: 'grow', text: r.word}),
        r.state === 'unknown' ? null : h('span', {className: SOON.has(r.state) ? 'pill needs' : 'pill', text: r.words})));
    }
    return box;
  }

  // The last few changes; repeated lines are folded into one (page.history_rows) and the rest is one click away.
  const HISTORY_FIRST = 3;
  let historyOpen = false;  // stays open when the page draws itself again
  function historyRow(r) {
    const n = r.count || 1;
    return h('div', {className: 'list-row', tabindex: '-1'}, h('span', {className: 'meta usage-when', text: whenWords(r.at)}),
      h('span', {className: 'grow'}, r.text,
        r.who === 'Usage' ? null : h('span', {className: 'meta', text: ' · by ' + r.who[0].toLowerCase() + r.who.slice(1)}),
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

  // W-053: said plainly, never hidden: the choice is kept, but a helper start does not use it yet.
  const SPREAD_NOTE = 'Not applied to helper starts yet. Your choice is saved; until then helpers use the accounts in their order.';
  function spreadCard(v) {
    const p = v.presets.find(x => x.id === v.preset);
    const name = p ? p.name : v.share ? 'Your own spread' : '';
    return h('section', {className: 'card', id: 'spread'},
      h('div', {className: 'card-h'}, h('h2', {}, 'How work is spread ', h('span', {className: 'badge', text: 'Preview'}))),
      h('div', {className: 'pad stack-sm'},
        name ? h('strong', {text: name}) : null,
        h('p', {className: 'meta', id: 'share-sentence', text: v.sentence}),
        h('p', {className: 'meta muted', id: 'spread-note', text: SPREAD_NOTE}),
        v.warnings.map(w => h('div', {className: 'banner info', role: 'status'}, h('p', {className: 'grow', text: w})))));
  }

  // ORCH-640: the one plain line at the top: the account in use, what is left, when it resets (the master's slim banner)
  // ORCH-4912: a full account whose work moved on: here, never in a box
  function fullWords(f) {
    const when = f.until ? stamp(f.until) : '';
    if (f.many) return f.names + ' are full' + (when ? ', ' + f.first + ' until ' + when : '') + (f.by_itself ? ' and come back by themselves' : '');
    return f.names + ' is full' + (when ? ' until ' + when : '') + (f.by_itself ? ' and comes back by itself' : '');
  }
  function statusLine(st) {
    const tone = st.tone === 'attn' ? 'attn' : st.tone === 'none' ? '' : 'info';
    const time = st.resets_at ? resetWords(st.resets_at, true) : '';
    const bold = [st.head, st.account].filter(Boolean), words = [];  // the names in the sentence, in their order
    let rest = st.text;
    for (const b of bold) {
      const i = rest.indexOf(b);
      if (i < 0) continue;
      words.push(rest.slice(0, i), h('strong', {text: b}));
      rest = rest.slice(i + b.length);
    }
    // no live region: the page draws it again every 30 s and a reader would hear it each time
    return h('div', {className: ('banner slim ' + tone).trim(), 'data-status-line': ''},
      h('p', {className: 'grow'}, words, rest, st.full ? ' · ' + fullWords(st.full) : time ? ' · ' + time : ''));
  }

  const looksOnly = () => document.documentElement.dataset.notOwner !== undefined;  // ORCH-6586: this person is not the owner
  // ORCH-4912 (owner picked A): the one box above the accounts, picked by onebox.pick; the page only draws it
  const BOX_DO = {
    'sign-in': b => h('a', {className: 'btn outline sm', href: '/#sign-in', target: '_top', text: b.words}),
    'add-key': b => boxButton(b, () => {
      const add = document.querySelector('[data-key-new]');
      if (!add) return;
      add.click();
      add.scrollIntoView({block: 'center'});
    }),
    again: b => boxButton(b, e => { e.currentTarget.disabled = true; load(true); }),
    'switch-on': b => boxButton(b, e => act('switching', 'on', e.currentTarget)),
    // ORCH-2522: a stop of its own gets a button, never a typed command
    raise: b => boxButton(b, e => act('limit', b.value.account + ':' + b.value.period + ':' + b.value.value, e.currentTarget)),
    // the same Got it as Home and the phone (it shows again when the next kind runs out)
    seen: b => /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(b.value || '') ? boxButton(b, e => act('seen', 'runs-out:' + b.value, e.currentTarget)) : null,
  };
  const boxButton = (b, onclick) => h('button', {className: 'btn outline sm', type: 'button', 'data-box-do': b.do, text: b.words, onclick});
  // ORCH-6586: only the owner can renew this: everybody else reads who to ask, in place of the button
  const askOwner = b => h('span', {className: 'meta', text: b.words === 'Sign in' ? 'Ask the owner to sign in.' : 'Ask the owner to sign in again.'});
  const STANDS = new Set(['sign-in', 'all-full', 'unread', 'waiting', 'switch-failed']);
  function oneBox(b) {
    let title = b.title, text = b.text;
    if (b.kind === 'flapping') {
      title = 'Accounts switched ' + b.value.count + ' times back and forth';
      text = 'Between ' + stamp(b.value.from) + ' and ' + window.UI.clock(b.value.to) + '. Another program may be switching accounts too. Turn switching off here or in the other program.';
    }
    if (b.until) title += ' until ' + stamp(b.until);
    const go = b.button && (embedded || b.button.do !== 'sign-in') && BOX_DO[b.button.do];
    return h('div', {className: 'banner ' + (b.tone === 'error' ? 'error' : 'attn'), role: 'status', 'data-box': b.kind},
      title ? h('div', {className: 'grow'}, h('h3', {text: title}), h('p', {text})) : h('p', {className: 'grow', text}),
      go ? (looksOnly() && b.button.do === 'sign-in' ? askOwner : go)(b.button) : null);
  }

  function overview(m) {
    const G = groupsOf(m), gone = m.removed || [], parts = [];
    if (m.status) parts.push(statusLine(m.status));
    if (m.box) parts.push(oneBox(m.box));
    // ORCH-3740: no account: the status line above says it (no second card that says there is nothing to do)
    if (!m.box && m.accounts.length && m.one_account && G.sub.length === 1) {
      parts.push(h('section', {className: 'card page-empty state-empty'},
        h('h2', {text: 'One account found'}), h('p', {text: 'Usage shows its use and warns before it runs out. Switching needs a second account.'})));
    }
    const inOrder = 'used in this order';
    const subsNote = m.one_account ? '' : m.starts ? 'each helper starts on the first one with room' : !m.switcher ? 'Usage shows and warns; switching by itself is not set up on this computer.' : m.switching ? inOrder : 'Switching by itself is off: Usage only shows and warns.';
    const left = [], adds = [];
    // ORCH-3740: a kind of account with nothing in it is only an Add button at the end of the page
    const later = (b) => { if (b) adds.push(b); return b; };
    // W-053 (owner 28 Nov): the accounts with their use come first (what is used, when it starts again)
    if (m.signed_in && m.signed_in.label) left.push(group('Subscriptions', '', [h('article', {className: 'card usage-tile', 'data-key': 'usage-signed-in'},
      h('div', {className: 'usage-tile-h'}, h('strong', {text: m.signed_in.label}), h('span', {className: 'pill done', text: 'Signed in'})),
      h('p', {className: 'meta', text: m.signed_in.note}))]));
    if (G.sub.length) left.push(group('Subscriptions', subsNote, G.sub.map((a, i) => tile(a, G.sub.length > 1 ? i + 1 : 0))));
    const tool = addButton('Add a helper tool', 'data-add', close => addForm(m.providers || [], close));
    const toolGone = gone.filter(r => r.type === 'helper-tool');
    if (G.tool.length || toolGone.length) {
      left.push(group('Helper tools', G.tool.length ? 'Helpers ask here which one to use and stop at the limit.' : '',
        G.tool.map((a, i) => tile(a, G.tool.length > 1 ? i + 1 : 0)),
        [removedRow(toolGone, 'helper tool'), h('div', {className: 'usage-adds'}, tool.button), tool.host]));
    } else later(tool);
    const right = [];
    // API credits: each its own account, never added together per provider (owner, ORCH-624)
    const canKey = !!(m.key_new && (m.key_new.providers || []).length);
    const key = canKey ? addButton('Add an API key', 'data-key-add', close => keyForm(null, close)) : null;
    if (key) key.button.dataset.keyNew = '';  // the all-full box opens the same form
    const keyGone = gone.filter(r => r.type === 'api-key');
    if (G.api.length || keyGone.length) {
      right.push(group('API credits', G.api.length ? inOrder : '', G.api.map((a, i) => tile(a, G.api.length > 1 ? i + 1 : 0)),
        [removedRow(keyGone, 'credit'), key ? h('div', {className: 'usage-adds'}, key.button) : null, key ? key.host : null]));
    } else later(key);
    if (left.length || right.length) parts.push(right.length && left.length ? h('div', {className: 'usage-ov'}, h('div', {className: 'usage-col'}, left), h('div', {className: 'usage-col'}, right)) : h('div', {className: 'usage-col'}, left.length ? left : right));
    // ORCH-2795: model gateways (Databricks AI Gateway): helpers run through them like on any other account
    const gwHost = h('div', {'data-gateway-form': ''});
    const gw = m.gateway_new ? addButton('Add a model gateway', 'data-gateway-add', close => gatewayForm(m, null, close)) : null;
    if (G.gw.length) {
      parts.push(group('Model gateways', 'Helpers run here by the order, for the kinds of work you pick, up to the limit.',
        G.gw.map((a, i) => tile(a, G.gw.length > 1 ? i + 1 : 0, gwHost)), [gwHost, gw ? h('div', {className: 'usage-adds'}, gw.button) : null, gw ? gw.host : null]));
    } else later(gw);
    const oth = m.others || {tiles: [], can_show: []};
    for (const c of [...(oth.can_show || []), ...(oth.tiles || [])]) if (c.id && c.label) OTHER_WORDS[c.id] = c.label;
    if (oth.tiles.length) parts.push(group('Other subscriptions', 'Shown only: helpers never start on these.', oth.tiles.map(otherTile)));
    for (const c of oth.can_show || []) adds.push({button: h('button', {type: 'button', className: 'btn outline sm', 'data-show': c.id, onclick: e => act('show', c.id + ':on', e.currentTarget)}, ic('plus', 14), ' Show ' + c.label), host: null});
    const under = [];
    const kinds = m.forecast ? kindsCard(m.forecast) : null;
    if (kinds) under.push(kinds);
    under.push(history(m.history || []));
    if (m.share) under.push(spreadCard(m.share));
    parts.push(h('div', {className: 'usage-ov2'}, under));
    // today's helper starts per source and the Prepare line follow the short summary
    if (m.spread && m.spread.sources.length) parts.push(startedToday(m.spread));
    if (m.prepare) parts.push(prepareLine(m.prepare));
    if (adds.length) parts.push(group('Add an account', '', [], [h('div', {className: 'usage-adds'}, adds.map(a => a.button)), ...adds.map(a => a.host).filter(Boolean)]));
    return parts;
  }

  // ---- drawing: Change rules, every account as one compact form ----
  function editView(m) {
    const G = groupsOf(m);
    const parts = [h('p', {className: 'banner slim usage-editnote'}, h('span', {className: 'grow', text: 'Change what you like below. Nothing is used until you press Save.'}))];
    const sections = [
      ['sub', 'Subscriptions', m.starts ? 'Each helper starts on the first one with room.' : 'Used in this order. At its stop, new helpers go to the next one that has room.'],
      ['tool', 'Helper tools', 'Helpers ask here which one to use and stop at the limit.'],
      ['api', 'API credits', 'Type what the provider shows as left; orch counts down from it. At 0, off or ended, calls are refused.'],
      ['gw', 'Model gateways', 'Helpers run here by the order, for the kinds of work you pick, up to the limit.']];
    for (const [g, title, words] of sections) {
      if (!G[g].length) continue;
      const order = curOrder(g);
      const rows = order.map(id => editRow(accById(id), g, order));
      const box = h('section', {className: 'card', 'aria-label': title}, h('div', {className: 'card-h'}, h('h2', {text: title}), h('span', {className: 'meta', text: words})), rows);
      // a limit over all accounts of a provider is not offered any more (owner, ORCH-624); one saved earlier still
      // counts, so it can be changed or cleared here until it is gone
      if (g === 'api' || g === 'tool') for (const t of m.together || []) if (t.limit != null && (g === 'api') === G.api.some(a => a.provider === t.provider)) box.append(togetherRow(t));
      parts.push(box);
    }
    if (m.share) parts.push(spreadEdit(m.share));
    return parts;
  }
  function editRow(a, g, order) {
    const b = baseOf(a), c = curOf(a), k = 'acc:' + a.id + ':', i = order.indexOf(a.id);
    const move = (way, d) => h('button', {type: 'button', className: 'btn ghost sm', 'data-f': way + ':' + a.id,
      disabled: (d < 0 ? i === 0 : i === order.length - 1) || null, 'aria-label': (d < 0 ? 'Use ' + a.label + ' earlier' : 'Use ' + a.label + ' later'),
      onclick: () => { moveAcc(g, a.id, d); lastK = 'order:' + a.id; redraw(); }}, ic(d < 0 ? 'chevron-up' : 'chevron-down') || (d < 0 ? '↑' : '↓'));
    const on = h('input', {className: 'switch', type: 'checkbox', checked: c.on || null, 'aria-label': 'Use ' + a.label, 'data-k': k + 'on', 'data-f': k + 'on'});
    on.addEventListener('change', () => { setAcc(a, 'on', on.checked); lastK = k + 'on'; refresh(); });
    const forms = h('div', {className: 'card pad stack usage-e-form', hidden: true});  // New token, Set up here, an API key: their own form, their own Save
    const formIn = nodes => { forms.hidden = false; forms.replaceChildren(...nodes); forms.querySelector('input:not([disabled])')?.focus(); };
    const formOut = () => { forms.hidden = true; forms.replaceChildren(); };
    const own = [];
    if (a.gateway) {
      if (a.gateway.here) own.push(h('button', {type: 'button', className: 'btn outline sm', onclick: e => act('check', a.id, e.currentTarget)}, 'Check'));
      if (a.gateway.here && !a.gateway.admin && (a.gateway.listed || []).length) own.push(h('button', {type: 'button', className: 'btn ghost sm', onclick: () => formIn(modelsForm(model, a, formOut))}, 'Models'));
      if (!a.gateway.admin) own.push(h('button', {type: 'button', className: 'btn ghost sm', onclick: () => formIn(gatewayForm(model, a, formOut))}, a.gateway.here ? 'New token' : 'Set up here'));
    }
    if (a.key && a.key.can) {
      const ks = a.key;
      own.push(h('span', {className: ks.set && !ks.here ? 'pill attn' : 'meta', 'data-key': '', text: ks.set && ks.here ? 'API key saved' : ks.set ? 'Its API key is missing here' : 'No API key yet'}),
        h('button', {type: 'button', className: 'btn ghost sm', onclick: () => formIn(keyForm(a, formOut))}, ks.set && ks.here ? 'New key' : 'Set API key'));
    }
    if (a.removable || a.gateway) own.push(h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Remove ' + a.label, onclick: e => act('remove', a.id, e.currentTarget)}, 'Remove'));
    const withModel = a.type === 'subscription' || a.type === 'helper-tool';
    const modelSel = withModel ? h('select', {className: 'usage-sel', 'aria-label': 'Model for ' + a.label, 'data-k': k + 'model', 'data-f': k + 'model'},
      MODELS.map(([v, t]) => h('option', {value: v, selected: v === c.model || null, text: t}))) : null;
    if (modelSel) modelSel.addEventListener('change', () => { setAcc(a, 'model', modelSel.value); lastK = k + 'model'; refresh(); });
    return h('div', {className: 'usage-erow' + (c.on ? '' : ' is-dim'), 'data-acc': a.id},
      h('div', {className: 'usage-e-id'},
        h('span', {className: 'usage-order', 'data-k': 'order:' + a.id}, h('span', {className: 'badge', text: String(i + 1)}), move('up', -1), move('down', 1)),
        on, h('h3', {text: a.label}), shortPill(a)),
      a.type === 'subscription' ? stopsCell(a, b, c, k) : limitsCell(a, b, c, k),
      h('div', {className: 'usage-e-k'}, kindChips(a, c, k),
        h('div', {className: 'usage-e-x'}, modelSel ? h('label', {className: 'row'}, h('span', {className: 'meta', text: 'Model'}), modelSel) : null, endCtl(a, c, k), own)),
      forms);
  }
  // The pill in Change rules, without its time (that is on the account's card): the column is narrow.
  function shortPill(a) {
    const pills = [statePill(a)].flat().filter(Boolean);
    pills.forEach(p => { p.textContent = p.textContent.replace(/ until .*$/, ''); });
    return pills;
  }
  // One row per window and per model week, always there: a number, or empty (the default stop, or no stop).
  function stopsCell(a, b, c, k) {
    const models = [...new Set([...(a.model_bars || []).map(x => x.model), ...Object.keys(a.model_stops || {})])];
    return h('div', {className: 'usage-e-lims'}, [...a.periods, ...models].map(w => stopEdit(a, b, c, w, a.periods.includes(w), k)));
  }
  function stopEdit(a, b, c, w, isWindow, k) {
    const key = k + 'stop:' + w, def = isWindow ? (a.default_stops || {})[w] : null;
    const saved = (isWindow ? b.limits.find(l => l.period === w)?.value : b.stops[w]) || '';
    const value = (isWindow ? c.limits.find(l => l.period === w)?.value : c.stops[w]) || '';
    const input = h('input', {className: 'input usage-num', inputmode: 'decimal', autocomplete: 'off', value, placeholder: def != null ? num(def) : 'No stop',
      'aria-label': 'Stop for ' + a.label + ', ' + stopName(w) + (def != null ? ', empty means the default, ' + num(def) + '%' : ', empty means no stop'), 'data-f': key});
    const side = h('span', {className: 'meta'});
    const show = v => { side.textContent = v === saved ? (def != null && !v ? 'default' : '') : saved ? 'was ' + saved + '%' : def != null ? 'was ' + num(def) + '%' : 'was no stop'; };
    show(value);
    input.addEventListener('input', () => {
      const typed = clean(input.value), v = NUMBER.test(typed) ? num(Number(typed)) : typed;
      if (isWindow) {
        // a saved stop that is emptied stays in the list as empty (it is taken away on Save); a new one just goes
        const rest = curOf(a).limits.filter(l => l.period !== w);
        const next = v || saved ? [...rest, {period: w, value: v, until: ''}] : rest;
        setAcc(a, 'limits', next.sort((x, y) => a.periods.indexOf(x.period) - a.periods.indexOf(y.period)));
      } else {
        const stops = {...curOf(a).stops};
        if (v) stops[w] = v; else delete stops[w];
        setAcc(a, 'stops', stops);
      }
      if (v && !stopOk(v)) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
      lastK = key;
      show(v);
      refresh();
    });
    return h('label', {className: 'usage-stoprow', 'data-k': key}, h('span', {text: cap(stopName(w))}), h('span', {className: 'meta', text: 'stops at'}),
      input, h('span', {className: 'meta', text: '%'}), side);
  }
  function limitsCell(a, b, c, k) {
    const cell = h('div', {className: 'usage-e-lims'});
    c.limits.forEach((l, i) => cell.append(limitEdit(a, b, c, i, k)));
    const free = a.periods.filter(p => !c.limits.some(l => l.period === p));
    if (c.limits.length < 2 && free.length) {
      cell.append(h('button', {type: 'button', className: 'btn ghost sm', 'data-f': k + 'addlim', onclick: () => {
        const limits = curOf(a).limits.concat([{period: free[0], value: '', until: ''}]);
        setAcc(a, 'limits', limits);
        redraw();
        $('loaded').querySelector('[data-f="' + k + 'lim:' + (limits.length - 1) + '"]')?.focus();
      }}, ic('plus', 14), c.limits.length ? ' Second limit' : ' Add a limit'));
    }
    if (a.type === 'api-key' && !a.gateway) {
      const cr = a.credit || {};
      const left = h('input', {className: 'input usage-num', inputmode: 'decimal', autocomplete: 'off', value: c.left,
        placeholder: cr.left != null ? cr.left.toFixed(2) : 'e.g. 50', 'aria-label': 'Left now for ' + a.label, 'data-k': k + 'left', 'data-f': k + 'left'});
      left.addEventListener('input', () => { setAcc(a, 'left', left.value.trim().replace(/[\s$]/g, '')); lastK = k + 'left'; refresh(); });
      cell.append(h('label', {className: 'usage-limrow'}, h('span', {className: 'meta', text: 'Left now $'}), left,
        h('span', {className: 'meta', text: cr.left != null ? 'now ' + usd(cr.left) : 'not set yet'})));
    }
    return cell;
  }
  function limitEdit(a, b, c, i, k) {
    const l = c.limits[i], lb = b.limits[i], key = k + 'lim:' + i;
    const unit = a.unit === '$' ? '$' : '%';
    const input = h('input', {className: 'input usage-num', inputmode: 'decimal', value: l.value, placeholder: 'none',
      'aria-label': 'Limit for ' + a.label + ', ' + PERIOD[l.period], 'data-f': key});
    // the saved limit stays in sight next to a changed one ("was 90%"; the bar says 90% → 95%)
    const was = h('span', {className: 'meta'});
    const showWas = () => { const v = clean(input.value); was.textContent = lb && v !== '' && NUMBER.test(v) && Number(v) !== Number(lb.value) ? 'was ' + amount(Number(lb.value), a.unit) : ''; };
    showWas();
    input.addEventListener('input', () => {
      const limits = JSON.parse(JSON.stringify(curOf(a).limits)), v = clean(input.value);
      limits[i].value = NUMBER.test(v) ? num(Number(v)) : v;
      setAcc(a, 'limits', limits);
      lastK = key;
      showWas();
      refresh();
    });
    const sel = h('select', {className: 'usage-sel', 'aria-label': 'Counts for ' + a.label + ', limit ' + (i + 1), 'data-f': key + ':per'},
      a.periods.map(p => h('option', {value: p, selected: p === l.period || null, disabled: p !== l.period && c.limits.some(x => x.period === p) || null, text: PERIOD[p]})));
    let until = null;
    const pickUntil = d => { const limits = JSON.parse(JSON.stringify(curOf(a).limits)); limits[i].until = d; setAcc(a, 'limits', limits); lastK = key; redraw(); };
    if (l.period === 'until') {
      until = datePick('Counts until, ' + a.label, l.until, pickUntil);
      until.toggle.append(l.until ? dateWords(l.until) : 'Pick the date');
    }
    sel.addEventListener('change', () => {
      const limits = JSON.parse(JSON.stringify(curOf(a).limits));
      limits[i].period = sel.value;
      setAcc(a, 'limits', limits);
      lastK = key;
      redraw();
    });
    const x = h('button', {type: 'button', className: 'btn ghost sm', 'aria-label': 'Remove this limit of ' + a.label, 'data-f': key + ':x', onclick: () => {
      const limits = JSON.parse(JSON.stringify(curOf(a).limits));
      limits.splice(i, 1);
      setAcc(a, 'limits', limits);
      lastK = key;
      redraw();
    }}, ic('x', 14) || '×');
    return h('span', {className: 'usage-limrow', 'data-k': key}, input, h('span', {className: 'meta', text: unit}), sel, until ? until.node : null, was, x);
  }
  function kindChips(a, c, k) {
    return h('div', {className: 'usage-chips', role: 'group', 'aria-label': 'Kinds of work for ' + a.label, 'data-k': k + 'for'},
      h('span', {className: 'meta', text: 'For'}),
      KINDS.map(([kk, word]) => {
        const on = c.for.includes(kk);
        return h('button', {type: 'button', className: 'chip-btn' + (on ? ' sel' : ''), 'aria-pressed': String(on), 'data-kind': kk, 'data-f': k + 'for:' + kk,
          onclick: () => { const s = new Set(curOf(a).for); if (s.has(kk)) s.delete(kk); else s.add(kk); setAcc(a, 'for', kindSort([...s])); lastK = k + 'for'; redraw(); }}, word);
      }),
      c.for.length ? null : h('span', {className: 'meta', text: 'every kind of work'}));
  }
  // The rule's end: a day (to the end of that day) or a day and a time, in the workspace's time zone, or at the next
  // reset. An API credit or helper tool ends itself (credit_ends): it needs no limit for that; a subscription's end
  // ends its rule, so it needs one first.
  function endCtl(a, c, k) {
    if (a.gateway) return null;
    const own = a.type !== 'subscription', can = own || c.limits.some(l => l.value !== '') || Object.keys(c.stops).length > 0, withTime = a.type !== 'api-key';
    const pick = datePick((withTime ? 'End date and time for ' : 'End date for ') + a.label, c.end && c.end !== 'reset' ? c.end : '',
      v => { setAcc(a, 'end', v); lastK = k + 'end'; redraw(); }, withTime);
    pick.node.hidden = true;
    const opts = [['', 'No end']];
    if (a.next_reset_local && a.type === 'subscription') opts.push(['reset', 'At its next reset (' + stamp(a.next_reset_local) + ')']);
    for (const v of [a.ends_local || '', c.end]) if (v && v !== 'reset' && !opts.some(o => o[0] === v)) opts.push([v, 'Ends ' + endWords(v)]);
    opts.push(['pick', 'Pick a date…']);
    const sel = h('select', {className: 'usage-sel', 'aria-label': 'End for ' + a.label, 'data-k': k + 'end', 'data-f': k + 'end', disabled: !can || null},
      opts.map(([v, t]) => h('option', {value: v, selected: v === c.end || null, text: t})));
    sel.addEventListener('change', () => {
      if (sel.value === 'pick') { sel.value = c.end; pick.toggle.click(); return; }
      setAcc(a, 'end', sel.value);
      lastK = k + 'end';
      refresh();
    });
    const then = !can ? 'Set a stop first.' : !c.end ? '' : own ? 'From then on it is not used.' : a.falls_back ? 'Then the rule before it again.' : 'Then no stop of its own.';
    return h('label', {className: 'row'}, h('span', {className: 'meta', text: 'End'}), sel, pick.node, then ? h('span', {className: 'meta', text: then}) : null);
  }
  function togetherRow(t) {
    const base = t.limit != null ? num(t.limit) : '';
    const v = t.provider in edits.together ? edits.together[t.provider] : base;
    const input = h('input', {className: 'input usage-num', inputmode: 'decimal', value: v, placeholder: 'none', 'aria-label': 'Limit for ' + t.label, 'data-k': 'tog:' + t.provider, 'data-f': 'tog:' + t.provider});
    input.addEventListener('input', () => {
      const x = input.value.trim().replace(/[\s$]/g, '');
      if (x === base || (NUMBER.test(x) && base !== '' && Number(x) === Number(base))) delete edits.together[t.provider]; else edits.together[t.provider] = x;
      lastK = 'tog:' + t.provider;
      refresh();
    });
    return h('div', {className: 'usage-erow', 'data-together': t.provider},
      h('div', {className: 'usage-e-id'}, h('h3', {text: t.label})),
      h('label', {className: 'usage-limrow'}, h('span', {className: 'meta', text: '$'}), input, h('span', {className: 'meta', text: 'a month'})),
      h('span', {className: 'meta', text: t.accounts.join(', ') + (t.spent != null ? ' · ' + usd(t.spent) + ' this month' : '')}));
  }

  // How work is spread (ORCH-657) in Change rules: the three ready-made spreads and every choice under them
  const PCTS = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100];
  const ONE_IN = [0, 8, 6, 5, 4, 3, 2, 1];
  const DOLLARS = [0, 5, 10, 20, 50];
  // a value set by command that is not one of the steps still shows, in its place
  const withValue = (list, v, order) => list.includes(v) ? list : [...list, v].sort(order);
  function numStep(name, values, value, fmt, onPick) {
    const i = values.indexOf(value);
    const go = d => { const v = values[i + d]; if (v !== undefined) onPick(v); };
    return h('span', {className: 'num-step'},
      h('button', {type: 'button', className: 'btn outline sm', 'aria-label': name + ': less', 'data-f': name + '-', disabled: i <= 0 || null, onclick: () => go(-1)}, '−'),
      h('output', {'aria-live': 'polite', 'aria-label': name, text: fmt(value)}),
      h('button', {type: 'button', className: 'btn outline sm', 'aria-label': name + ': more', 'data-f': name + '+', disabled: i >= values.length - 1 || null, onclick: () => go(1)}, '+'));
  }
  function settingsRow(title, hint, key, ...controls) {
    return h('div', {className: 'settings-row'},
      h('div', {}, h('h3', {text: title}), h('p', {className: 'muted', text: hint})),
      h('div', {className: 'ctl', 'data-k': key}, controls));
  }
  function spreadEdit(v) {
    const s = curShare(), chosen = curPreset();
    const set = (field, value) => { setShare(field, value); lastK = 'share:' + field; redraw(); };
    const presets = h('div', {className: 'grid-3', role: 'group', 'aria-label': 'Ready-made spreads', 'data-k': 'share:preset'}, v.presets.map(p => {
      const on = chosen === p.id;
      return h('button', {type: 'button', className: 'live-opt tall', 'aria-pressed': String(on), 'data-f': 'preset:' + p.id,
        onclick: () => { if (p.id === v.preset && v.share) edits.share = {}; else edits.share = {preset: p.id}; lastK = 'share:preset'; redraw(); }},
      h('span', {className: 'live-opt-t'},
        h('span', {className: 'row'}, h('strong', {text: p.name}), v.preset === p.id ? h('span', {className: 'pill done', text: 'In use'}) : null),
        h('span', {className: 'meta muted', text: p.what})));
    }));
    const dayPick = h('select', {'aria-label': 'Weekday', 'data-f': 'share:day'}, v.days.map(d => h('option', {value: d, selected: d === s.by_day || null, text: cap(d)})));
    dayPick.addEventListener('change', () => set('by_day', dayPick.value));
    const chips = h('span', {className: 'usage-chips'}, v.kinds.map(k => {
      const on = s.api_for.includes(k.id);
      return h('button', {type: 'button', className: 'chip-btn' + (on ? ' sel' : ''), 'aria-pressed': String(on), 'aria-label': k.label + ' on API credit', 'data-f': 'share:api:' + k.id,
        onclick: () => { const next = on ? s.api_for.filter(x => x !== k.id) : [...s.api_for, k.id]; set('api_for', v.kinds.map(x => x.id).filter(x => next.includes(x))); }}, k.label);
    }));
    const seg = h('div', {className: 'segmented', role: 'group', 'aria-label': 'When a subscription is ahead'}, aheadChoices(v.tool).map(([val, text]) =>
      h('button', {type: 'button', className: 'btn', 'aria-pressed': String(val === s.when_ahead), 'data-f': 'share:ahead:' + val, onclick: () => set('when_ahead', val)}, text)));
    const money = s.when_ahead === 'api' || s.when_ahead === 'both';
    const oneInOrder = (a, b) => (a === 0 ? -1 : b === 0 ? 1 : b - a);
    return h('section', {className: 'card', id: 'spread'},
      h('div', {className: 'card-h'}, h('h2', {}, 'How work is spread ', h('span', {className: 'badge', text: 'Preview'})), h('span', {className: 'meta', id: 'spread-note', text: SPREAD_NOTE})),
      h('div', {className: 'pad stack'}, presets, v.counts.map(c => h('p', {className: 'meta muted', text: c}))),
      settingsRow('Subscription week', 'How much of a subscription week may be used by the end of which day. Each subscription counts its own week, from its reset.', 'share:week',
        'up to', numStep('Week limit', withValue(PCTS, s.week_pct, (a, b) => a - b), s.week_pct, x => x + ' %', x => set('week_pct', x)), 'of the week by', dayPick),
      settingsRow('On API credit', 'These kinds of work run on API credit, in the order of the API credits.', 'share:api', chips),
      settingsRow('Code tickets on ' + v.tool, 'How many Code ticket starts go to ' + v.tool + '. Counted per day, from midnight.', 'share:tool',
        numStep('Code tickets on ' + v.tool, withValue(ONE_IN, s.tool_one_in, oneInOrder), s.tool_one_in, oneIn, x => set('tool_one_in', x))),
      settingsRow('When a subscription is ahead of its pace', 'New starts go here until the subscription is back on pace. The day limit starts again at midnight.', 'share:ahead',
        seg, money ? h('span', {className: 'row'}, 'up to', numStep('Dollars a day', withValue(DOLLARS, s.day_dollars, (a, b) => a - b), s.day_dollars, x => '$' + x, x => set('day_dollars', x)), 'a day') : null),
      v.share ? h('div', {className: 'settings-row'}, h('p', {className: 'meta', text: 'Without a share, helpers use the accounts in their order, one after the other.'}),
        h('button', {type: 'button', className: 'btn ghost sm', 'aria-pressed': String(!!edits.share.clear), 'data-f': 'share:clear',
          onclick: () => { edits.share = edits.share.clear ? {} : {clear: true}; lastK = 'share:preset'; redraw(); }}, edits.share.clear ? 'Keep the share' : 'Remove the share')) : null);
  }

  const ROUTES = [['start', 'One account per helper'], ['switch', 'Switch the login']];
  function routeCard(m) {
    return h('section', {className: 'card', id: 'route'}, h('div', {className: 'card-row'},
      h('div', {className: 'grow'}, h('h3', {text: 'How helpers get an account'}),
        h('p', {className: 'meta', text: 'One account per helper: each helper starts on an account with room and this computer\u2019s login stays. Switch the login: every running session moves to the next account.'}),
        m.route_blocked ? h('p', {className: 'meta', text: 'The account switcher here cannot run one helper alone (update it), so the login is switched for now.'}) : null),
      h('div', {className: 'segmented', role: 'group', 'aria-label': 'How helpers get an account'}, ROUTES.map(([val, text]) =>
        h('button', {type: 'button', className: 'btn', 'aria-pressed': String(val === m.route), 'data-f': 'route:' + val,
          onclick: e => { if (val !== model.route) act('route', val, e.currentTarget); }}, text)))));
  }

  function draw(m) {
    const auto = $('auto'), autoNote = $('auto-note');
    auto.checked = !!m.switching;
    auto.disabled = !embedded || looksOnly() || !m.switcher || m.one_account;
    // one account: the empty card below says why switching is off; no second sentence up here
    // ORCH-3740: the page opens with the status line; why switching is off is said next to the subscriptions
    autoNote.hidden = true;
    autoNote.textContent = '';
    const edit = $('edit');
    edit.hidden = editing || looksOnly();
    edit.disabled = !embedded || !m.accounts.length || null;
    const parts = [];
    // ORCH-943: another workspace on this computer switches the accounts; this one follows it, or a person takes over
    const own = m.switcher_owner, elsewhere = !!(!m.per_start && own && !own.mine && own.running && own.words);
    // ORCH-4911: with one account per helper nothing is switched: the way's name stands where the switch was
    const tag = elsewhere ? own.words.tag : m.starts ? m.way : '';
    $('auto-row').hidden = elsewhere || !!m.per_start;
    $('owner-tag').hidden = !tag;
    $('owner-tag').textContent = tag || '';
    // ORCH-4912: one box at a time: work that stands still first, then the choice who switches, then the rest
    const ask = elsewhere && !own.followed && (editing || !m.box || !STANDS.has(m.box.kind));
    if (ask) {
      parts.push(h('div', {className: 'banner', role: 'status'}, h('div', {className: 'grow'},
        h('h3', {text: own.words.title}), h('p', {text: own.words.text}),
        h('div', {className: 'row space-top'},
          h('button', {className: 'btn primary sm', type: 'button', text: own.words.follow, onclick: e => act('switcher', 'follow', e.currentTarget)}),
          h('button', {className: 'btn outline sm', type: 'button', text: own.words.take, onclick: e => act('switcher', 'take-over', e.currentTarget)})))));
    }
    // ORCH-5019: how a helper start gets a subscription with room, the same choice as `orch usage route`. With one
    // subscription there is nothing to choose; while the rules are being changed the page shows only the form.
    if (!editing && m.route && !m.one_account) parts.push(routeCard(m));
    if (ordersItself) parts.push(paceNote());
    parts.push(...(editing ? editView(m) : overview(ask ? {...m, box: null} : m)));
    // ORCH-2746: whose accounts these are
    parts.push(h('p', {className: 'meta'}, m.computer_wide ? 'Subscriptions are shared by every workspace on this computer; API credits and helper tools added here belong to this workspace. ' : '',
      'Logins and keys are never shown here.'));
    if (!embedded) {
      // opened outside the dashboard: a read-only page, so nothing may look clickable (ORCH-93 finding 5)
      parts.unshift(h('p', {className: 'meta', text: 'Open Usage from the dashboard to change it.'}));
      // showing more history lines changes nothing, so it stays a button here too
      for (const el of parts) el.querySelectorAll?.('input,select,button:not([data-reveal])').forEach(c => { c.disabled = true; });
    }
    if (looksOnly()) {
      // ORCH-6586: a person who is not the owner: the sentence on top says who can; a choice shows what is set, the
      // buttons that would only refuse are not there
      for (const el of parts) {
        el.querySelectorAll?.('input,select,.segmented button').forEach(c => { c.disabled = true; });
        el.querySelectorAll?.('button:not([data-reveal]):not(.segmented button)').forEach(b => { b.dataset.ownerAct = ''; });
        if (el.matches?.('.usage-grp') && !el.querySelector('.usage-tile')) el.dataset.ownerAct = '';  // Add an account: only buttons
      }
    }
    const active = document.activeElement, keepF = active?.dataset?.f, keep = active?.getAttribute('aria-label');
    $('loaded').classList.toggle('usage-edit', editing);
    $('loaded').replaceChildren(...parts);
    const back = keepF ? document.querySelector('#loaded [data-f="' + CSS.escape(keepF) + '"]') : keep ? document.querySelector('#loaded [aria-label="' + CSS.escape(keep) + '"]') : null;
    if (back && !back.disabled) back.focus({preventScroll: true});
    if (editing) {
      const keys = new Set(computeChanges().list.map(c => c.k));
      $('loaded').querySelectorAll('[data-k]').forEach(n => n.classList.toggle('is-changed', keys.has(n.dataset.k)));
    }
    updateBar();
  }

  function show(which) {
    for (const id of ['loading', 'error', 'loaded']) $(id).hidden = id !== which;
    $('view-region').setAttribute('aria-busy', String(which === 'loading'));
  }
  // the sentence for a failed read, never the server's raw answer or the browser's own words (ORCH-4856)
  const failText = (status, said, other) => window.UI?.failText ? window.UI.failText(status, said, other) : other || 'orch did not answer. Try again in a moment.';
  async function load(fresh) {
    let status = 0, said = '';
    try {
      const r = await fetch(P + '/api/page' + (fresh ? '?fresh=1' : ''), {cache: 'no-store'});
      status = r.status;
      if (!r.ok) { said = await r.text(); throw new Error('refused'); }
      model = await r.json();
      draw(model);
      show('loaded');
    } catch (e) {
      if (model) return;  // keep the last good page; the next look tries again
      console.error(e);
      $('error-text').textContent = failText(status, said);
      show('error');
    }
  }

  addEventListener('orch:owner', () => { if (model) draw(model); });
  $('auto').addEventListener('change', e => act('switching', e.currentTarget.checked ? 'on' : 'off', e.currentTarget));
  const pen = ic('pencil', 14);
  if (pen) $('edit').prepend(pen, ' ');
  $('edit').addEventListener('click', startEditing);
  $('retry').addEventListener('click', () => { show('loading'); load(true); });
  // Esc leaves Change rules when nothing is changed; with changes it asks first (in the Save bar)
  addEventListener('keydown', e => {
    if (e.key !== 'Escape' || !editing || saving || document.querySelector('dialog[open]')) return;
    if (!computeChanges().list.length) { stopEditing(); return; }
    leaving = true;
    updateBar();
    bar.actions.querySelector('[data-f=bar-stay]')?.focus();
  });
  addEventListener('beforeunload', e => { if (model && computeChanges().list.length) { e.preventDefault(); e.returnValue = ''; } });
  load(false);
  // every 30 s a fresh look, but never over Change rules (the person's changes stay as they are) or a form in use
  setInterval(() => { if (!busy && !saving && !editing && !document.hidden && !document.activeElement?.matches?.('input,select')) load(false); }, 30000);
})();
