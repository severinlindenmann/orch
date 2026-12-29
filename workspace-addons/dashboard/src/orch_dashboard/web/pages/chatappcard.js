'use strict';
// The small app of a connected server inside a helper's answer (ORCH-4673, the owner's pick: draft D of ORCH-4672).
// chatapp.js locks the app in and talks to it; this file is what the person sees around it:
// - the allow card (Show once, Always for this server, Not now) with every address the app can reach, in full. The
//   choice is kept by orch (orch.mcpapps); the app gets nothing of the answer before the yes (/api/chat/app/...);
// - the card with Reload and Open larger (beside the chat; the whole screen on a phone), and one quiet line when the
//   app is not shown, was blocked, did not load or was stopped;
// - the question before an app opens a link or changes something. orch asks it in its own window over the page, where
//   an app cannot draw, with the whole address or everything the app sends.
// A redraw of the page leaves a running app alone: its place is a mount (app.js), and moving it between the answer and
// the larger view keeps it running (moveBefore; every browser that shows apps has it, see caBrowser).
// Plain parts are tested in tests/chatappcard.test.js.

const CAC_LOAD_MS = 15000;     // an app that has not said hello by then did not load
const CAC_ARMED_MS = 600;      // the yes button wakes up this late: an earlier click was meant for something else
const CAC_AFTER_NO_MS = 10000; // after a no the same app cannot ask again at once
const CAC_WORDS = {api:'API', crm:'CRM', github:'GitHub', gitlab:'GitLab', mcp:'MCP', sql:'SQL', ui:'UI', orch:'orch'};

// ---------------------------------------------------------------- plain data
// A server's name for people: its label, or "team-calendar" as "Team calendar". Outside text: one plain line.
function cacName(a) {
  const raw = cacLine(a && (a.label || a.server), 60).replace(/[-_]+/g, ' ').trim();
  const w = raw.split(/\s+/).filter(Boolean).map(x => Object.hasOwn(CAC_WORDS, x.toLowerCase()) ? CAC_WORDS[x.toLowerCase()] : x);
  if (!w.length) return 'a connected server';
  if (!Object.hasOwn(CAC_WORDS, w[0].toLowerCase())) w[0] = w[0][0].toUpperCase() + w[0].slice(1);
  return w.join(' ');
}
// Outside text on one line, without characters that hide or turn text around, and it cannot close orch's own quote.
function cacLine(v, max = 80) {
  const s = String(v ?? '').replace(/[\p{C}\p{Default_Ignorable_Code_Point}\u2028\u2029\u2800]+/gu, ' ').replace(/[“”"]/g, '’').replace(/\s+/g, ' ').trim();
  return s.length > max ? s.slice(0, max - 1) + '…' : s;
}
// Text an app sends that the person decides on: every character is there; one that cannot be seen shows as its code.
const cacPlain = v => String(v ?? '').replace(/[^\P{C}\n]|[\u2028\u2029\u2800]|[^\P{Default_Ignorable_Code_Point}\n]/gu, c => '\\u{' + c.codePointAt(0).toString(16) + '}');
// One address as the allow card shows it.
function cacAddress(x) {
  const name = String(x && x.name || '').replace(/^https:\/\//, '');
  return {name, wide:name.startsWith('*.'), fresh:!!(x && x.new)};
}
// What an app sends with a change: [name, value] rows, nothing left out.
function cacSends(args) {
  const o = args && typeof args === 'object' && !Array.isArray(args) ? args : {};
  return Object.entries(o).map(([k, v]) => [cacPlain(k), cacPlain(typeof v === 'string' ? v : JSON.stringify(v, null, 1))]);
}
// Chrome, Edge and other Chromium browsers from version 152: the ones where every way out of an app's frame was tried
// (the server has the same rule, mcpapps.py browser_ok).
function caBrowser(ua) {
  const m = /Chrom(?:e|ium)\/([0-9]{1,6})/i.exec(String(ua || ''));
  return !!m && Number(m[1]) >= 152;
}
// The app's suggestion in the message box: the words there stay, an earlier suggestion of the same app is replaced.
function cacSuggest(now, before, text, who) {
  const line = who + ' suggests: “' + cacLine(text, 2000) + '”';  // one line, and it cannot close its own quote
  const kept = before && now.includes(before) ? now.replace(before, '').trimEnd() : now.trimEnd();
  return {value:kept ? kept + '\n' + line : line, line};
}
// The quiet line of an app that is not on the page: [icon, words, button]. The button: 'ask', 'show' or 'load'.
function cacQuiet(state, who) {
  return {
    no:['chart', 'App from ' + who + ' not shown.', 'ask', 'Show it'],
    many:['chart', 'App from ' + who + ' not shown. Four others run in this chat.', 'show', 'Show it'],
    browser:['chart', 'App from ' + who + ' not shown. Apps show in Chrome and Edge, up to date.'],
    secret:['shield', 'orch blocked the app from ' + who + '. Its answer holds a password or key.'],
    'too-large':['chart', 'App from ' + who + ' not shown. Its answer is too big.'],
    page:['refresh', 'App from ' + who + ' did not load.'],
    gone:['refresh', 'App from ' + who + ' did not load.', 'load', 'Reload'],
    failed:['refresh', 'App from ' + who + ' did not load.', 'load', 'Reload'],
    busy:['stop', 'App from ' + who + ' stopped. It was too busy.', 'load', 'Reload'],
  }[state] || null;
}
// Which apps of a chat start by themselves: the newest ones, as many as may run at once.
const cacFirst = (ids, max) => new Set(ids.slice(-max));

if (typeof module === 'object' && module.exports) {
  module.exports = {cacName, cacLine, cacPlain, cacAddress, cacSends, caBrowser, cacSuggest, cacQuiet, cacFirst};
} else if (typeof chatPage === 'function') {
  // phase of each app the page shows: 'loading' | 'ready' | 'failed' | 'gone' | 'busy' | 'many'
  const cac = {run:new Map(), seen:new Map(), moved:0, larger:'', busy:'', apps:new Map(), want:new Set(), focus:''};
  const cacOn = () => typeof hcOn === 'function' && hcOn() && !snapshot;
  const cacTid = () => { const t = state?.chat?.ticket; return typeof t === 'string' && /^t_[a-z0-9]{6,16}$/.test(t) ? t : ''; };
  const cacRow = id => cac.apps.get(id) || null;
  const cacBtn = (go, id, text, cls = 'ghost sm') => h('button', {type:'button', className:'btn ' + cls, 'data-cac':go, 'data-id':id, 'data-key':'cac-' + go}, text);

  // ---- the parts of an answer
  function cacAllow(a) {
    const who = cacName(a), title = a.again ? who + '’s app wants a new address' : 'Show an app from ' + who + '?';
    const list = array(a.addresses).map(cacAddress), busy = cac.busy === a.id || null;
    const pick = (choice, name, says) => h('button', {type:'button', 'data-cac':'pick', 'data-id':a.id, 'data-choice':choice, 'data-key':'cac-' + choice, disabled:busy},
      h('strong', {}, name), h('span', {className:'meta'}, says));
    return h('article', {className:'report-card app-allow', 'aria-label':title, 'data-key':'app-ask-' + a.id},
      h('div', {className:'report-card-h'}, h('strong', {}, title)),
      h('p', {}, '“' + cacLine(a.title) + '” sees the data of this answer' + (list.length ? ' and can send it to:' : '. It cannot send it anywhere outside.')),
      list.length ? h('ul', {className:'app-addr'}, list.map(x => h('li', {}, iconEl('globe'), h('span', {}, x.name),
        x.wide || x.fresh ? h('span', {className:'app-addr-c'}, x.wide ? h('span', {className:'chip warning'}, 'Every address under it') : null,
          x.fresh ? h('span', {className:'chip warning'}, 'New') : null) : null))) : null,
      h('p', {className:'meta'}, 'It cannot see your other chats, tickets, files or logins. orch asks you before it opens a link or changes something.'),
      h('div', {className:'app-pick'}, pick('once', 'Show once', 'Asks again next time'),
        pick('always', 'Always for this server', 'Asks again only for a new address'), pick('no', 'Not now', 'The written answer stays')));
  }
  function cacLineOf(a, what) {
    const [icon, words, go, label] = cacQuiet(what, cacName(a)) || cacQuiet('page', cacName(a));
    return h('p', {className:'app-quiet', role:'status', 'data-key':'app-quiet-' + a.id}, iconEl(icon), h('span', {}, words), go ? cacBtn(go, a.id, label) : null);
  }
  const cacTitle = a => h('div', {className:'app-title'}, h('strong', {}, 'App from ' + cacName(a)), h('span', {className:'meta truncate'}, cacLine(a.title)));
  function cacCard(a, phase) {
    const larger = cac.larger === a.id;
    return h('article', {className:'report-card app-card', 'data-phase':phase, 'aria-label':'App from ' + cacName(a) + ': ' + cacLine(a.title), 'data-key':'app-' + a.id},
      h('header', {}, iconEl('chart'), cacTitle(a), cacBtn('load', a.id, 'Reload'),
        larger ? cacBtn('close', a.id, 'Close') : phase === 'ready' ? cacBtn('larger', a.id, 'Open larger') : null),
      phase === 'loading' ? h('div', {className:'app-load', role:'status', 'data-key':'load'}, h('p', {className:'meta'}, 'Loading the app…'), h('span', {className:'skeleton'}), h('span', {className:'skeleton'})) : null,
      larger ? h('p', {className:'app-load meta', 'data-key':'beside'}, 'Open beside the chat.') : null,
      h('div', {className:'app-host', 'data-app-host':a.id, 'data-key':'app-host-' + a.id}));
  }
  function cacPart(a) {
    cac.apps.set(a.id, a);
    if (a.state === 'ask') return cacAllow(a);
    if (a.state !== 'show') return cacLineOf(a, a.state);
    if (!caBrowser(navigator.userAgent)) return cacLineOf(a, 'browser');
    const phase = cac.run.get(a.id)?.phase || (cac.first?.has(a.id) || cac.want.has(a.id) ? 'loading' : 'many');
    return phase === 'loading' || phase === 'ready' ? cacCard(a, phase) : cacLineOf(a, phase);
  }

  // ---- the hooks into the chat page
  const cacMessageBefore = chatMessage;
  chatMessage = function (m, previous, g, index, readOnly, lastMine, after = null) {
    const el = cacMessageBefore(m, previous, g, index, readOnly, lastMine, after);
    const apps = g || !cacOn() ? [] : chatObjects(m?.apps).filter(a => typeof a.id === 'string');
    if (!apps.length || !el?.querySelector) return el;
    const parts = h('div', {className:'app-parts', 'data-key':'apps-' + m.id}, apps.map(cacPart));
    const tools = el.querySelector('.msg-actions');
    if (tools) tools.before(parts); else (el.matches?.('.chat-message') ? el : el.querySelector('.chat-message') || el).append(parts);
    return el;
  };
  const cacPageBefore = chatPage;
  chatPage = function () {
    cac.apps = new Map();
    cac.first = cacFirst(cacOn() ? chatConversation().flatMap(m => chatObjects(m.apps)).filter(a => a.state === 'show').map(a => a.id) : [], CA_LIVE);
    const out = cacPageBefore();
    const sec = out?.classList?.contains?.('chat-page') ? out : out?.querySelector?.('.chat-page');
    if (!sec) return out;
    if (cac.larger && (!cacOn() || !cacRow(cac.larger) || cac.run.get(cac.larger)?.phase !== 'ready')) cac.larger = '';
    if (cac.larger) {
      const a = cacRow(cac.larger);
      sec.classList.add('with-app');
      sec.append(h('aside', {className:'app-side', 'aria-label':'App from ' + cacName(a) + ', larger', 'data-key':'app-side'},
        h('header', {}, iconEl('chart'), cacTitle(a), cacBtn('load', a.id, 'Reload'),
          h('button', {type:'button', className:'btn ghost icon sm', 'data-cac':'close', 'data-id':a.id, 'data-key':'cac-x', 'aria-label':'Close the larger view'}, iconEl('x'))),
        h('div', {className:'app-side-b', 'data-app-side':a.id, 'data-key':'app-side-' + a.id})));
    }
    sec.addEventListener('click', cacClick);
    sec.addEventListener('keydown', e => { if (e.key === 'Escape' && cac.larger && e.target.closest?.('.app-side')) { e.stopPropagation(); cacSmaller(); } });
    return out;
  };
  const cacMountBefore = mountChatBoxes;
  mountChatBoxes = function (main) {
    cacMountBefore(main);
    for (const k of [...cac.seen.keys()]) if (!main.querySelector(`[data-key="${k}"]`)) cac.seen.delete(k);
    main.querySelectorAll('.app-allow').forEach(card => { const k = card.dataset.key; if (!cac.seen.has(k)) cac.seen.set(k, Date.now()); });
    main.querySelectorAll('[data-app-host]').forEach(host => {
      if (mounts.has(host)) return;
      const id = host.dataset.appHost;
      mounts.set(host, {destroy() { if (cac.run.get(id)?.host === host) cacEnd(id); }});  // another chat, another version of the answer
      cacStart(id, host);
    });
    const side = main.querySelector('[data-app-side]'), run = side && cac.run.get(side.dataset.appSide);
    if (side && run?.live && !side.contains(run.live.frame)) {
      side.moveBefore(run.live.frame, null);
      run.live.fill(true);
      if (!mounts.has(side)) mounts.set(side, {destroy() {}});
    }
    if (cac.focus) { const b = main.querySelector(cac.focus); cac.focus = ''; b?.focus({preventScroll:true}); }
  };

  // ---- running one app
  function cacEnd(id) {
    const run = cac.run.get(id);
    cac.run.delete(id);
    clearTimeout(run?.timer);
    run?.live?.stop('now');
    if (cac.larger === id) cac.larger = '';
  }
  function cacPhase(id, run, phase) {
    if (cac.run.get(id) !== run) return;  // this one was ended meanwhile
    clearTimeout(run.timer);
    cac.moved = Date.now();  // its card changes its size
    run.phase = phase;
    if (phase !== 'ready') run.host = null;  // its line stays as it is until the person presses Reload
    if (phase !== 'ready' && run.live) { const live = run.live; run.live = null; live.stop('now'); }
    render();
  }
  async function cacStart(id, host) {
    const a = cacRow(id), run = {phase:'loading', host, live:null, timer:0};
    cac.run.set(id, run);
    run.timer = setTimeout(() => cacPhase(id, run, 'failed'), CAC_LOAD_MS);
    let got = null;
    try {
      const r = await fetch('/api/chat/app/' + cacTid() + '/' + id, {cache:'no-store'});
      got = r.ok ? await r.json() : null;
    } catch { /* no answer: it did not load */ }
    if (cac.run.get(id) !== run) return;
    if (!a || !got || !host.isConnected) return cacPhase(id, run, 'gone');
    const who = cacName(a);
    run.live = caMount(host, {id:got.app, ticket:cacTid(), answer:id, server:who, tool:got.tool, title:'App from ' + who + ': ' + cacLine(got.title), input:got.input, result:got.result}, {
      ctx:() => ({theme:'dark', width:Math.round(run.live?.frame.parentElement?.clientWidth || host.clientWidth), locale:navigator.language, timeZone:Intl.DateTimeFormat().resolvedOptions().timeZone}),
      server:a.tools ? caServerCall : null,
      // a link only right after a click: an app cannot ask for one by itself
      confirmLink:async link => !!navigator.userActivation?.isActive && cacAsk(run, () => cacLinkQuestion(who, cacLine(got.title), link)),
      confirmTool:what => cacAsk(run, () => cacToolQuestion(who, cacLine(got.title), what)),
      suggest:text => cacPutSuggestion(run, who, text),
      onSize:() => { cac.moved = Date.now(); },
      onReady:() => cacPhase(id, run, 'ready'),
      onStop:why => { if (why === 'busy') cacPhase(id, run, 'busy'); },
    });
    if (!run.live) cacPhase(id, run, 'many');
  }
  function cacPutSuggestion(run, who, text) {
    // only right after a click in the app: never under the person's own typing, where the next Enter would send it
    const field = typeof cwField === 'function' ? cwField() : null;
    if (!field || document.activeElement !== run.live?.frame || !navigator.userActivation?.isActive) return;
    const next = cacSuggest(field.value, run.suggested || '', text, who);
    run.suggested = next.line;
    field.value = next.value;
    field.dispatchEvent(new Event('input', {bubbles:true}));  // the box keeps it as the person's own draft; nothing is sent
  }

  // ---- the questions
  async function cacAsk(run, ask) {
    if (document.visibilityState === 'hidden' || document.querySelector('dialog[open]') || Date.now() < (run.quiet || 0)) return false;
    const yes = await ask();
    if (!yes) run.quiet = Date.now() + CAC_AFTER_NO_MS;
    return yes;
  }
  // orch's own window; closing it in any way but the button is a no.
  function cacQuestion(title, body, no, yes) {
    return new Promise(done => {
      const {d, actions} = dialog(title, 'dialog ui-bottom-close app-question');
      let said = false;
      const cancel = actions.firstChild;
      cancel.textContent = no;
      const ok = button(yes, 'primary', () => { said = true; window.orch.close(d); });
      ok.disabled = true;
      setTimeout(() => { ok.disabled = false; }, CAC_ARMED_MS);
      actions.append(ok);
      d.append(h('div', {className:'stack'}, body), actions);
      d.addEventListener('close', () => done(said), {once:true});
      d.showModal();
      cancel.focus();
    });
  }
  const cacLinkQuestion = (who, app, link) => cacQuestion('Open this link?', [
    h('p', {}, 'orch asks: the app “' + app + '” from ' + who + ' wants to open a page on ', h('strong', {}, link.host), '. The address can carry data of this answer:'),
    h('p', {className:'app-whole', tabindex:'0', 'aria-label':'The whole address'}, link.shown),
    h('p', {className:'meta'}, 'It opens in a new tab.')], 'Not now', 'Open link');
  function cacToolQuestion(who, app, what) {
    const rows = cacSends(what.arguments), tool = cacPlain(what.tool), name = cacLine(what.title || what.tool);
    return cacQuestion('Let the app do this?', [
      h('p', {}, 'orch asks: the app “' + app + '” from ' + who + ' wants to change something in ' + who + '. ' + who + ' calls it ', h('strong', {}, '“' + name + '”'), name === tool ? '.' : ' (' + tool + ').'),
      h('p', {className:'meta'}, rows.length ? 'It sends:' : 'It sends nothing with it.'),
      rows.length ? h('dl', {className:'app-whole', tabindex:'0', 'aria-label':'What it sends'}, rows.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])) : null,
      h('p', {className:'meta'}, 'orch asks you every time.')], 'Not now', 'Allow this time');
  }

  // ---- what the person does
  function cacSmaller() {
    const id = cac.larger, run = cac.run.get(id);
    cac.larger = '';
    if (run?.live && run.host.isConnected) { run.host.moveBefore(run.live.frame, null); run.live.fill(false); }
    cac.focus = `[data-app-host="${id}"]`;
    render();
    document.querySelector(`[data-key="app-${id}"] [data-cac="larger"]`)?.focus({preventScroll:true});
  }
  async function cacClick(event) {
    const b = event.target.closest?.('[data-cac]');
    if (!b) return;
    const id = b.dataset.id, go = b.dataset.cac, run = cac.run.get(id);
    if (go === 'pick' || go === 'ask') {
      if (cac.busy) return;
      // a yes needs a card that stood still: one that just came up, or that a running app pushed under the pointer, waits
      const yes = b.dataset.choice === 'once' || b.dataset.choice === 'always';
      if (yes && (event.detail > 1 || Date.now() - Math.max(cac.moved, cac.seen.get('app-ask-' + id) || Date.now()) < CAC_ARMED_MS)) return;
      cac.busy = id; render();
      const ok = await chatOperation('mcp-app.choose', {ticket:cacTid(), id, choice:go === 'ask' ? 'ask' : b.dataset.choice}, 'Could not save your choice.');
      cac.busy = '';
      if (ok) { if (yes) cac.want.add(id); chatKeyChanged(); }
      render();
    } else if (go === 'larger') {
      if (run?.phase !== 'ready') return;
      if (cac.larger) cacSmaller();
      document.querySelector('.chat-term [data-clw="term-close"]')?.click();  // one thing beside the chat
      cac.larger = id; cac.focus = '[data-key="cac-x"]';
      render();
    } else if (go === 'close') cacSmaller();
    else if (go === 'load' || go === 'show') {
      if (cac.larger === id) cacSmaller();
      if (go === 'show') { const [first] = [...cac.run].filter(([, r]) => r.live); if (first) { const host = first[1].host; cac.want.delete(first[0]); cac.first?.delete(first[0]); cacEnd(first[0]); mounts.delete(host); cac.run.set(first[0], {phase:'many', host:null}); } }
      cac.want.add(id);
      const host = run?.host;
      cacEnd(id);
      if (host?.isConnected && mounts.has(host)) { host.replaceChildren(); cacStart(id, host); }
      render();
    }
  }
}
