'use strict';
// Live work in the Chat (ORCH-4586, the owner's pick: draft E of ORCH-4569, screens e-work, e-command, e-terminal,
// e-flow). What the helper does shows in the chat as it happens:
//   - its steps one by one above the answer, each with an icon and its time; while it works the line says
//     "Working · 16 s" with Watch live; once the answer is there they fold to "Worked for 42 s · 6 steps" (a click
//     opens them again); stopped: "Stopped after 12 s · 3 steps". Each step with something to show opens (the
//     command, what it printed, the tests).
//   - a slim line under the chat's name: what the helper does right now, its clock, Open terminal (a command runs)
//     or Watch live, and Stop (`orch run interrupt`: the step stops, the helper stays).
//   - the helper's OK for a command is the master OK card in the chat (live-layer.js liveOkFill, the answer is
//     checked against the screen it was asked on); a command you run from the + menu ("Run a command") runs on this
//     computer as its own job (`orch run local`, the owner's sign-in only) and shows what it printed in the chat.
//   - the helper's answer itself, line by line while it writes it (ORCH-7021, GET /api/chat/words); once it is saved
//     the message in the chat takes its place.
//   - the helper's terminal beside the chat (a line to drag, arrow keys move it); on a phone the whole screen.
// Steps come from the helper's own saved conversation (GET /api/talk/<the chat's ticket>, orch.session_steps, read
// only, secrets hidden by the server); nothing is stored. The helper's answer itself (its `orch chat reply`) is no
// step. Built on chat.js and helperchats.js through their hooks; without this file the Chat is as before.

const CLW_POLL = 2000;      // ms between reads of the conversation while the helper works
const CLW_TAIL = 8;         // lines of a command's output shown before "Show all"
const CLW_TERM_MIN = 320;   // px the terminal keeps beside the chat
const CLW_CHAT_MIN = 560;   // px the chat keeps beside the terminal (draft E round 5, point 8)

// ---------------------------------------------------------------- the model (plain data, tests/chat_live.test.js)
const clwMs = at => { const ms = Date.parse(at || ''); return Number.isFinite(ms) ? ms : NaN; };
// "16 s", "1 min 5 s", "2 h 3 min": the time a step or the work took.
function clwSecs(s) {
  s = Math.max(0, Math.round(Number(s) || 0));
  if (s < 60) return s + ' s';
  if (s < 3600) return Math.floor(s / 60) + ' min' + (s % 60 ? ' ' + (s % 60) + ' s' : '');
  return Math.floor(s / 3600) + ' h' + (Math.floor(s / 60) % 60 ? ' ' + (Math.floor(s / 60) % 60) + ' min' : '');
}
// The helper's answer to the chat is a step of its own (`orch chat reply`): it is the answer, not work.
const clwIsReply = s => /(^|[;&|]\s*)orch\s+chat\s+reply\b/.test(String(s?.cmd || '')) || /^Ran orch chat reply\b/.test(String(s?.words || ''));
// Every step of the conversation, oldest first, once each (the newest copy of a step wins: it may have ended since).
function clwSteps(talk) {
  const byId = new Map(), out = [];
  for (const t of Array.isArray(talk?.turns) ? talk.turns : []) {
    for (const s of Array.isArray(t?.steps) ? t.steps : []) {
      if (!s || typeof s !== 'object' || !Number.isFinite(clwMs(s.at)) || clwIsReply(s)) continue;
      const key = s.id || s.at + ' ' + s.words;
      if (byId.has(key)) out[byId.get(key)] = s; else { byId.set(key, out.length); out.push(s); }
    }
  }
  return out.sort((a, b) => clwMs(a.at) - clwMs(b.at));
}
// The icon of a step, from its plain words (orch.session_steps writes them).
function clwIcon(s) {
  const w = String(s?.words || '');
  if (s?.test || /^Ran (npm test|pytest|cargo test|node --test|go test|uv run pytest)/.test(w)) return 'test';
  if (/^Read a web page|^Searched the web|^Opened /.test(w)) return 'globe';
  if (/^(Read|Looked at) /.test(w)) return 'file';
  if (/^(Wrote|Edited) /.test(w)) return 'pencil';
  if (/^Searched for /.test(w)) return 'search';
  if (/^Asked a second helper/.test(w)) return 'users';
  if (/^Asked you/.test(w)) return 'comment';
  if (/^Used the skill/.test(w)) return 'book';
  if (s?.cmd || /^Ran /.test(w)) return 'terminal';
  return 'spark';
}
// How long a step took (s), or how long it runs until now.
function clwStepSecs(s, now) {
  const a = clwMs(s?.at), e = clwMs(s?.end);
  if (!Number.isFinite(a)) return null;
  if (Number.isFinite(e)) return Math.max(0, (e - a) / 1000);
  return s?.state === 'running' ? Math.max(0, (now - a) / 1000) : null;
}
// The work of each answer: the steps after your message and up to the answer. `messages` are the chat's messages
// (oldest first, {id, by, at}); `running` says the helper is at work now; `halted`: a person stopped it, so a step
// with no end was cut off and nothing works on. Returns
//   {before: {<answer id>: work}, live: work | null}
//   work = {state: 'live'|'done'|'stopped', since, until, secs, steps}
function clwWork(messages, steps, running, now, halted = false) {
  if (halted) steps = steps.map(s => s.state === 'running' ? {...s, state:'stopped'} : s);
  const list = (Array.isArray(messages) ? messages : []).filter(m => m && Number.isFinite(clwMs(m.at)));
  const before = {};
  let from = -Infinity, i = 0;
  const take = until => { const got = []; while (i < steps.length && clwMs(steps[i].at) <= until) { if (clwMs(steps[i].at) > from) got.push(steps[i]); i++; } return got; };
  const pack = (got, state) => {
    const since = clwMs(got[0].at), end = state === 'live' ? now : Math.max(...got.map(s => Number.isFinite(clwMs(s.end)) ? clwMs(s.end) : clwMs(s.at)));
    return {state, since:new Date(since).toISOString(), secs:Math.max(0, (end - since) / 1000), steps:got};
  };
  for (const m of list) {
    const at = clwMs(m.at);
    if (m.by === 'you') { take(at); from = at; continue; }
    const got = take(at);
    if (got.length) before[m.id] = pack(got, 'done');
    from = at;
  }
  const rest = steps.slice(i).filter(s => clwMs(s.at) > from);
  const lastMine = list.length && list[list.length - 1].by === 'you';
  const live = rest.length && (running || rest.some(s => s.state === 'running')) ? pack(rest, 'live')
    : rest.length && lastMine ? pack(rest, 'stopped') : null;
  return {before, live};
}
// The words on the work's line.
function clwHead(work) {
  const n = work.steps.length, steps = n + (n === 1 ? ' step' : ' steps');
  if (work.state === 'live') return 'Working · ' + clwSecs(work.secs);
  if (work.state === 'stopped') return 'Stopped after ' + clwSecs(work.secs) + ' · ' + steps;
  return 'Worked for ' + clwSecs(work.secs) + ' · ' + steps;
}
// What the helper does right now, for the slim line under the chat's name.
function clwNow(work) {
  if (!work || work.state !== 'live') return null;
  const run = [...work.steps].reverse().find(s => s.state === 'running');
  return run ? {words:String(run.words || 'Working'), since:run.at, cmd:!!run.cmd} : {words:'Thinking', since:work.steps[work.steps.length - 1]?.end || work.since, cmd:false};
}
// A command that did not work, in plain words (the exit number stays in the lines above).
function clwFailWords(exit) {
  if (exit === 127) return 'The command was not found';
  if (exit === 126) return 'The command may not run here';
  if (exit === 124) return 'It took too long and was stopped';
  if (exit === 130 || exit === 143) return 'Stopped';
  return 'It did not work';
}
// The last lines of what a command printed: {shown, all, more} with `CLW_TAIL` lines unless opened.
function clwTail(text, open) {
  const lines = String(text || '').replace(/\n+$/, '').split('\n');
  const all = lines.length === 1 && !lines[0] ? 0 : lines.length;
  return {shown:open || all <= CLW_TAIL ? lines : lines.slice(-CLW_TAIL), all, more:!open && all > CLW_TAIL};
}
// A job you ran from this chat: matched by its command and time (this browser keeps what it started, per chat).
// Each command you sent takes the first job of the same command that started near it, so one sent twice shows twice.
function clwJobsOf(jobs, mine, chat) {
  const list = (Array.isArray(jobs) ? jobs : []).filter(r => r?.job && Number.isFinite(clwMs(r.at))).sort((a, b) => clwMs(a.at) - clwMs(b.at));
  const used = new Set(), out = [];
  for (const x of Array.isArray(mine) ? mine : []) {
    if (!x || typeof x.text !== 'string') continue;
    const r = list.find(r => !used.has(r) && r.text === x.text && clwMs(r.at) >= clwMs(x.at) - 5000 && clwMs(r.at) <= clwMs(x.at) + 60000);
    if (!r) continue;
    used.add(r);
    if (x.chat === chat) out.push(r);
  }
  return out.sort((a, b) => clwMs(a.at) - clwMs(b.at));
}

// The words the helper writes now, when they answer this chat: its last message is yours and one of those the turn
// took (`words` = {to, at, text, saved} of GET /api/chat/words). '' = nothing to show; also saved words stay until
// their message is in the chat. stoppedAt: a person stopped that turn, so your next message has nothing of it.
function clwWords(words, messages, stoppedAt = null) {
  const list = Array.isArray(messages) ? messages : [], last = list[list.length - 1];
  if (!words || typeof words.text !== 'string' || !Array.isArray(words.to) || last?.by !== 'you') return '';
  if (!words.to.includes(last.id) && clwMs(stoppedAt) >= words.at * 1000) return '';
  return list.some(m => m.by === 'you' && words.to.includes(m.id)) ? words.text.trim() : '';
}

if (typeof module === 'object' && module.exports) {
  module.exports = {clwWords, clwSecs, clwIsReply, clwSteps, clwIcon, clwStepSecs, clwWork, clwHead, clwNow, clwFailWords, clwTail, clwJobsOf, CLW_TAIL};
} else if (typeof chatPage === 'function') {
  // --- the page ---
  const clwUi = {talk:null, at:0, busy:false, key:'', open:new Set(), shut:new Set(), out:new Set(), seen:new Set(), primed:false,
    jobs:[], model:null, mode:'chat', chatText:'', cmdText:'', term:false, termW:0, stopping:false, tick:null, okTick:null};
  const clwStore = (() => { try { return window.localStorage || null; } catch { return null; } })();
  const clwMine = (() => { try { return JSON.parse(clwStore?.getItem('orch.chat.commands') || '[]') || []; } catch { return []; } })();
  const clwSaveMine = () => { try { clwStore?.setItem('orch.chat.commands', JSON.stringify(clwMine.slice(-40))); } catch { /* this page only */ } };
  const clwTid = () => { const t = state?.chat?.ticket; return typeof t === 'string' && /^t_[a-z0-9]{6,16}$/.test(t) ? t : ''; };
  const clwOn = () => typeof hcOn === 'function' && hcOn() && !!clwTid() && !snapshot;
  const clwChat = () => typeof hcSelected === 'function' ? hcSelected() : 'chat';
  const clwStill = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const clwRunning = () => !!state?.chat?.running;

  // ---- reading the helper's conversation: every 2 s while it works, once more when it stopped or the chat changed
  function clwPoll() {
    const tid = clwTid();
    if (!tid || clwUi.busy) return;
    const conv = chatConversation(), key = tid + '|' + conv.length + '|' + (conv.at(-1)?.at || '') + '|' + clwRunning();
    const due = clwRunning() || key !== clwUi.key ? Date.now() - clwUi.at >= CLW_POLL : false;
    const later = () => { clearTimeout(clwUi.pollT); clwUi.pollT = setTimeout(() => { clwUi.pollT = null; if (clwOn()) clwPoll(); }, CLW_POLL); };
    if (!due) { if (key !== clwUi.key && !clwUi.pollT) later(); return; }
    clwUi.busy = true;
    fetch('/api/talk/' + tid, {cache:'no-cache'}).then(r => r.ok ? r.json() : null).catch(() => null).then(d => {
      clwUi.busy = false; clwUi.at = Date.now();
      if (d && Array.isArray(d.turns)) { clwUi.talk = d; clwUi.key = key; }
      render();
      if (clwRunning() || clwUi.key !== key) later();
    });
  }
  function clwModel() {
    if (!clwUi.talk) return {before:{}, live:null};
    const steps = clwSteps(clwUi.talk), conv = chatConversation();
    const w = clwWork(conv, steps, clwRunning(), Date.now(), chatStopped(conv.at(-1)));
    if (w.live && w.live.state === 'stopped' && clwRunning()) w.live.state = 'live';
    return w;
  }

  // ---- the answer while it is written: one stream, only while your message waits for its answer on this page
  const clwSay = {es:null, now:null, again:0};
  const clwWaits = () => clwOn() && !document.hidden && chatConversation().at(-1)?.by === 'you' && !chatStopped(chatConversation().at(-1)) && Date.now() - clwMs(chatConversation().at(-1).at) < 900000;
  function clwListen() {
    const want = clwWaits() && typeof EventSource === 'function';
    if (!want) { clwSay.es?.close(); clwSay.es = null; if (chatConversation().at(-1)?.by !== 'you') clwSay.now = null; return; }
    if (clwSay.es || Date.now() < clwSay.again) return;
    const es = clwSay.es = new EventSource('/api/chat/words');
    es.onmessage = e => {
      let d = null;
      try { d = JSON.parse(e.data); } catch { return; }
      // saved: the words go out of the file, the page keeps them until the message is in the chat
      clwSay.now = d.saved && clwSay.now && String(clwSay.now.to) === String(d.to) ? {...clwSay.now, saved:d.saved} : d;
      if (!document.querySelector('.chat-page')) { es.close(); clwSay.es = null; return; }
      render();
    };
    es.onerror = () => { es.close(); if (clwSay.es === es) { clwSay.es = null; clwSay.again = Date.now() + 2000; } };
  }
  function clwAnswer() {
    const conv = chatConversation(), text = clwWords(clwSay.now, conv, state?.chat?.stopped_at);
    if (!text) return null;
    chatUi.folds.add('message-live-words');  // a long answer stays open while it grows
    return clwMessageBefore({id:'live-words', by:'helper', at:new Date().toISOString(), text}, conv.at(-1), null, conv.length, true, -1);
  }

  // ---- the work above an answer
  function clwStepRow(s, key, now) {
    const id = key + '-' + (s.id || s.at), seen = String(s.id || s.at), secs = clwStepSecs(s, now), running = s.state === 'running';
    const isNew = clwUi.primed && !clwUi.seen.has(seen) && !clwStill();
    clwUi.seen.add(seen);
    const t = s.test && typeof s.test === 'object' ? s.test : null;
    const detail = s.cmd || s.out || (t && (t.passed || t.failed));
    const open = clwUi.out.has(id);
    const time = h('span', {className:'meta work-step-t', 'data-clw-since':running ? s.at : null, 'data-key':'t'}, secs == null ? '' : clwSecs(secs));
    const head = [iconEl(clwIcon(s)), h('span', {className:'grow work-step-w'}, clean(s.words || 'Used a tool')),
      s.state === 'failed' ? h('span', {className:'chip danger sm'}, 'Failed') : null, time];
    const tail = clwTail(s.out, false);
    return h('li', {className:'work-step' + (isNew ? ' is-new' : ''), 'data-key':id, 'data-s':running ? 'now' : s.state === 'failed' ? 'failed' : 'done'},
      detail ? h('button', {type:'button', className:'work-step-b', 'data-clw':'step', 'data-id':id, 'aria-expanded':String(open), 'aria-controls':id + '-d'}, ...head, iconEl('chevron-down'))
        : h('div', {className:'work-step-b'}, ...head),
      detail && open ? h('div', {className:'work-step-d', id:id + '-d', 'data-key':'d'},
        s.cmd ? h('code', {className:'work-step-cmd'}, '$ ' + s.cmd) : null,
        s.out ? h('pre', {className:'work-step-out', tabindex:'0', 'aria-label':'What it printed'}, tail.shown.join('\n')) : null,
        tail.more ? chatText('p', 'meta', 'The last ' + CLW_TAIL + ' of ' + tail.all + ' lines') : null,
        t ? chatText('p', 'meta', t.failed ? t.failed + ' failed, ' + t.passed + ' passed' : t.passed + ' passed') : null) : null);
  }
  function clwBlock(work, key) {
    const live = work.state === 'live', now = Date.now();
    const open = live || (clwUi.open.has(key) && !clwUi.shut.has(key));
    const listId = 'clw-' + key + '-l';
    return h('div', {className:'work', 'data-key':'clw-' + key, 'data-state':work.state},
      h('div', {className:'work-top'},
        h('button', {type:'button', className:'btn ghost sm work-h', 'data-clw':'fold', 'data-id':key, 'aria-expanded':String(open), 'aria-controls':listId, 'data-live':live ? '' : null, tabindex:live ? '-1' : null},
          h('span', {className:'work-i'}, live ? h('span', {className:'spinner', 'aria-hidden':'true'}) : iconEl(work.state === 'done' ? 'check' : 'stop')),
          h('span', {role:live ? 'status' : null, 'data-clw-since':live ? work.since : null, 'data-clw-pre':live ? 'Working · ' : null}, clwHead(work)),
          live ? null : iconEl('chevron-down')),
        live ? h('button', {type:'button', className:'btn ghost xs work-watch', 'data-clw':'watch'}, iconEl('pulse'), h('span', {}, 'Watch live')) : null),
      open ? h('ol', {className:'work-l', id:listId, 'data-key':'l'}, work.steps.map(s => clwStepRow(s, key, now))) : null);
  }

  // ---- the slim live line under the chat's name
  function clwLine(work) {
    const now = clwNow(work);
    if (!now) return null;
    return h('div', {className:'chat-liveline', 'data-key':'clw-line'},
      h('span', {className:'live-dot', 'aria-hidden':'true'}),
      h('span', {className:'truncate', role:'status'}, clean(now.words)),
      chatText('span', 'meta', '·'),
      h('span', {className:'meta work-step-t', 'data-clw-since':now.since, 'aria-hidden':'true'}, clwSecs((Date.now() - clwMs(now.since)) / 1000)),
      h('span', {className:'grow'}),
      now.cmd ? h('button', {type:'button', className:'btn ghost xs', 'data-clw':'term'}, iconEl('terminal'), h('span', {}, 'Open terminal'))
        : h('button', {type:'button', className:'btn ghost xs', 'data-clw':'watch'}, iconEl('pulse'), h('span', {}, 'Open Live')),
      h('button', {type:'button', className:'btn ghost xs', 'data-clw':'stop', disabled:clwUi.stopping || null}, iconEl('stop'), h('span', {}, clwUi.stopping ? 'Stopping' : 'Stop')));
  }

  // ---- a command you ran from this chat: what it printed, how it ended
  function clwJob(r) {
    const j = r.job, key = 'cw-job-' + j.id, open = clwUi.out.has(key), tail = clwTail(liveJobText(j.lines), open);
    const state = j.state === 'running' || j.state === 'waiting' ? 'running' : j.state === 'done' && j.exit === 0 ? 'done' : j.state === 'stopped' ? 'stopped' : 'failed';
    const took = clwMs(j.ended_at) - clwMs(r.at);
    const end = state === 'running' ? null : state === 'done' ? 'Done' + (Number.isFinite(took) ? ' in ' + clwSecs(took / 1000) : '')
      : state === 'stopped' ? 'Stopped' : (j.why && j.state !== 'done' ? j.why : clwFailWords(j.exit));
    return h('div', {className:'term run-out chat-run', role:'group', 'aria-label':'What the command printed', 'data-key':key, 'data-state':state},
      h('div', {className:'term-h'}, h('span', {}, 'You ran it on this computer'),
        h('span', {className:'run-right', role:'status'}, state === 'running' ? fragment(h('span', {className:'spinner', 'aria-hidden':'true'}), h('span', {}, 'Running')) : null)),
      h('div', {className:'term-b chat-run-b', tabindex:'0', 'aria-label':'Output of ' + r.text},
        h('div', {className:'c'}, '$ ' + r.text), tail.shown.filter((l, i) => tail.all || i).map(l => h('div', {}, l || ' '))),
      h('div', {className:'chat-run-f'},
        end ? h('span', {className:'chat-run-state', role:'status'}, state === 'done' ? iconEl('check') : null, h('span', {}, end)) : null,
        state === 'failed' || state === 'stopped' ? h('button', {type:'button', className:'btn outline xs', 'data-clw':'rerun', 'data-text':r.text}, iconEl('refresh'), h('span', {}, 'Run it again')) : null,
        state === 'running' ? h('button', {type:'button', className:'btn ghost xs', 'data-clw':'jobstop', 'data-id':j.id}, iconEl('stop'), h('span', {}, 'Stop')) : null,
        h('span', {className:'grow'}),
        tail.all > CLW_TAIL ? h('button', {type:'button', className:'btn ghost xs', 'data-clw':'out', 'data-id':key, 'aria-expanded':String(open)}, open ? 'Show less' : 'Show all ' + tail.all + ' lines') : null,
        h('button', {type:'button', className:'btn ghost xs', 'data-clw':'term'}, iconEl('terminal'), h('span', {}, 'Open terminal'))));
  }
  const clwJobs = () => clwOn() && typeof window.liveJobsFor === 'function' ? clwJobsOf(window.liveJobsFor(clwTid()), clwMine, clwChat()) : [];

  // ---- the helper asks for your OK on a command: the master OK card, in the chat
  // (read here while the helper works, also when Live is off: the same read of its screen as Live's, live-layer.js)
  const clwOkPrompt = () => { const o = typeof liveOk === 'object' ? liveOk.get(clwTid()) : null; return o?.prompt && !o.prompt.unclear ? o.prompt : null; };
  const clwOkWaits = () => {
    const live = window.LiveSessions?.get?.(clwTid());
    if (typeof liveOkWaits === 'function' && liveOkWaits(live)) return live;
    const p = clwRunning() && clwOkPrompt();
    return p ? {status:'needs-you', detail:'Your OK on the screen: ' + (p.command || '')} : null;
  };
  const clwOkHost = () => clwOkWaits() ? h('div', {className:'live-ask chat-ok', 'data-key':'cw-ok', 'data-clw-ok':'', role:'group', 'aria-label':'Your OK for the helper'}) : null;

  // ---- the terminal beside the chat (the helper's own; you watch, the answer to its question is given in the chat)
  function clwTerm() {
    if (!clwUi.term) return null;
    return h('aside', {className:'chat-term', 'data-key':'cw-term', 'aria-label':'Terminal'},
      h('div', {className:'chat-term-h'},
        h('button', {type:'button', className:'btn ghost sm chat-term-back', 'data-clw':'term-close'}, iconEl('chevron-left'), h('span', {}, 'Back to chat')),
        h('strong', {className:'chat-term-t'}, 'Terminal'), chatText('span', 'meta grow truncate', 'You watch · you answer in the chat'),
        h('button', {type:'button', className:'btn ghost icon sm chat-term-x', 'data-clw':'term-close', 'aria-label':'Close the terminal'}, iconEl('x'))),
      h('div', {className:'chat-term-b', 'data-clw-term':clwTid(), 'data-key':'cw-term-host'}));
  }

  // ---- the hooks
  const clwMessageBefore = chatMessage;
  chatMessage = function (m, previous, g, index, readOnly, lastMine, after = null) {
    if (g || !clwOn() || m?.group_event) return clwMessageBefore(m, previous, g, index, readOnly, lastMine, after);
    const w = clwUi.model || {before:{}, live:null};
    // your newest message with the helper at work: the steps take the place of "Your helper is writing…"
    // (stopped: "Stopped after 12 s" says it)
    if (m.by === 'you' && (w.live || clwWords(clwSay.now, chatConversation(), state?.chat?.stopped_at)) && after && /writing|^Stopped/.test(after.textContent || '')) after = null;
    const el = clwMessageBefore(m, previous, g, index, readOnly, lastMine, after);
    const work = m.by !== 'you' ? w.before[m.id] : null;
    const jobs = clwUi.jobs.filter(r => clwMs(r.at) <= clwMs(m.at) && (!previous || clwMs(r.at) > clwMs(previous.at)));
    if (work && el?.prepend) el.prepend(clwBlock(work, m.id));
    return jobs.length ? fragment(...jobs.map(clwJob), el) : el;
  };
  const clwEndBefore = chatThreadEnd;
  chatThreadEnd = g => {
    if (!clwOn()) return clwEndBefore(g);
    const w = clwUi.model, last = chatConversation().at(-1);
    const jobs = clwUi.jobs.filter(r => !last || clwMs(r.at) > clwMs(last.at));
    return fragment(w?.live ? h('div', {className:'chat-answer', 'data-key':'cw-live'}, clwBlock(w.live, 'live')) : null,
      clwAnswer(), clwOkHost(), jobs.map(clwJob), clwEndBefore(g));
  };
  const clwHeaderBefore = chatHeader;
  chatHeader = function (g) {
    const head = clwHeaderBefore(g);
    if (g || !clwOn()) return head;
    // the helper's picture pulses once when it takes your message up (no "Seen": the work says enough)
    const live = clwUi.model?.live, mine = chatConversation().filter(m => m.by === 'you').at(-1)?.id;
    if (live?.state === 'live' && mine && clwUi.pulsed !== mine) { clwUi.pulsed = mine; clwUi.pulseUntil = Date.now() + 1000; setTimeout(render, 1050); }
    if (Date.now() < (clwUi.pulseUntil || 0)) head.querySelector?.('[data-key="helper-pic"]')?.classList.add('pulse-once');
    return fragment(head, clwLine(live));
  };
  const clwLeadBefore = chatBoxLead;
  chatBoxLead = id => {
    const lead = clwLeadBefore(id);
    if (id !== 'chat' || !clwOn() || !lead) return lead;
    // the + menu, alone or first of a list (chatwork.js adds the model and Memory slots after it)
    const menu = (Array.isArray(lead) ? lead : [lead]).find(n => n?.querySelector?.('.menu-pop'));
    menu?.querySelector('.menu-pop').append(h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-clw':'cmd', 'data-key':'hc-plus-cmd'}, iconEl('terminal'), h('span', {}, 'Run a command')));
    return lead;
  };
  const clwPageBefore = chatPage;
  chatPage = function () {
    if (clwOn()) {
      clwPoll();
      clwListen();
      if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(clwTid());
      clwUi.jobs = clwJobs();
      clwUi.model = clwModel();
    } else { clwUi.jobs = []; clwUi.model = null; }
    const out = clwPageBefore();
    const sec = out?.classList?.contains?.('chat-page') ? out : out?.querySelector?.('.chat-page');
    if (sec && clwOn()) {
      sec.classList.toggle('chat-term-open', clwUi.term);
      if (clwUi.term) sec.append(clwTerm());
      sec.addEventListener('click', clwClick);
      sec.addEventListener('keydown', clwKey);
      if (clwUi.termW) sec.style.setProperty('--chat-term-w', clwUi.termW + 'px');
    }
    if (clwUi.talk) clwUi.primed = true;
    return out;
  };
  const clwMountBefore = mountChatBoxes;
  mountChatBoxes = function (main) {
    clwMountBefore(main);
    if (!clwOn()) return;
    clwMode(main);
    const box = main.querySelector('[data-chat-box="chat"] textarea');
    if (box && !box.dataset.clwDraft) {
      box.dataset.clwDraft = '1';
      box.addEventListener('input', () => {  // after helperchats.js saved the box: the chat keeps its own words
        if (clwUi.mode !== 'command' || typeof hcDrafts !== 'object') return;
        hcDrafts[hcDraftKey()] = clwUi.chatText; hcSaveDrafts?.();
        chatUi.drafts.chat = clwUi.chatText;
      });
    }
    const host = main.querySelector('[data-clw-term]');
    if (host && !mounts.has(host)) {
      const ok = window.LiveTerm?.mount?.(host, clwTid(), 'the helper');
      if (ok) mounts.set(host, {destroy() {}});
      else host.replaceChildren(chatText('p', 'meta', 'The terminal shows in Live now. Close it there to see it here.'));
      if (!host.parentElement?.querySelector('[data-clw="grip"]')) host.parentElement?.prepend(h('button', {type:'button', className:'chat-term-grip', 'data-clw':'grip', 'aria-label':'Width of the terminal (arrow keys)'}));
    }
    const ok = main.querySelector('[data-clw-ok]'), live = clwOkWaits();
    if (ok && live && typeof liveOkFill === 'function') {
      liveOkFill(ok, clwTid(), live);
      mounts.set(ok, {destroy() {}});
    }
    // while the helper works its screen is read every few seconds for a question that wants your OK
    clearInterval(clwUi.okTick); clwUi.okTick = null;
    if ((clwRunning() || live) && typeof liveOkLoad === 'function') {
      liveOkLoad(clwTid());
      clwUi.okTick = setInterval(() => {
        if (!clwOn() || !document.querySelector('.chat-page')) { clearInterval(clwUi.okTick); return; }
        liveOkLoad(clwTid());
        const box = document.querySelector('[data-clw-ok]'), l = clwOkWaits();
        if (!!box !== !!l) render(); else if (box && l) liveOkFill(box, clwTid(), l);
      }, 1000);
    }
    clwTicker();
    const running = clwUi.jobs.some(r => r.job.state === 'running' || r.job.state === 'waiting');
    if (running && !clwUi.jobT) clwUi.jobT = setTimeout(() => {
      clwUi.jobT = null;
      if (!clwOn()) return;
      if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(clwTid(), true);
      setTimeout(render, 400);
    }, 1000);
  };
  // the clocks tick in their own text (no redraw of the chat every second)
  function clwTicker() {
    if (clwUi.tick) return;
    clwUi.tick = setInterval(() => {
      const els = document.querySelectorAll('.chat-page [data-clw-since]');
      if (!els.length) { clearInterval(clwUi.tick); clwUi.tick = null; return; }
      els.forEach(el => { const s = (Date.now() - clwMs(el.dataset.clwSince)) / 1000; if (Number.isFinite(s)) el.textContent = (el.dataset.clwPre || '') + clwSecs(s); });
    }, 1000);
  }

  // a command is run, not sent: the button stays Run while the helper writes
  const clwWritingBefore = chatWriting;
  chatWriting = id => clwUi.mode !== 'command' && clwWritingBefore(id);

  // ---- command mode in the box: "$", Run, Escape (or Back to the chat) leaves; the chat's words wait meanwhile
  function clwMode(main) {
    if (clwUi.mode === 'command' && clwUi.modeChat !== clwChat()) { clwUi.mode = 'chat'; clwUi.cmdText = ''; }
    const host = main.querySelector('[data-chat-box="chat"]'), field = host?.querySelector('textarea');
    if (!host || !field) return;
    const on = clwUi.mode === 'command';
    host.classList.toggle('composer-command', on);
    const send = host.querySelector('[type=submit]'), label = send?.querySelector('span:last-child') || send;
    if (label && label.textContent !== (on ? 'Run' : 'Send')) label.textContent = on ? 'Run' : 'Send';
    field.setAttribute('aria-label', on ? 'A command to run on this computer' : host.dataset.label || 'Message your helper');
    field.placeholder = on ? 'A command, for example git status' : host.dataset.label || '';
    let hint = host.querySelector('[data-clw-hint]');
    if (on && !hint) {
      hint = h('p', {className:'meta composer-hint-line', 'data-clw-hint':''}, h('span', {className:'composer-dollar', 'aria-hidden':'true'}, '$'),
        h('span', {className:'grow'}, 'Runs in the workspace folder on this computer · Enter runs it'),
        h('button', {type:'button', className:'btn ghost xs', 'data-clw':'cmd-off'}, 'Back to the chat'));
      host.prepend(hint);
    } else if (!on && hint) hint.remove();
  }
  function clwSetMode(mode) {
    const field = document.querySelector('[data-chat-box="chat"] textarea');
    if (!field || clwUi.mode === mode) return;
    if (mode === 'command') { clwUi.chatText = field.value; field.value = clwUi.cmdText; clwUi.modeChat = clwChat(); }
    else { clwUi.cmdText = field.value; field.value = clwUi.chatText; }
    clwUi.mode = mode;
    field.dispatchEvent(new Event('input', {bubbles:true}));
    const main = document.getElementById('content') || document.querySelector('main');
    if (main) clwMode(main);
    mounts.get(field.closest('[data-chat-box]'))?.update?.();
    field.focus({preventScroll:true});
  }
  const clwSendBefore = chatBoxSend;
  chatBoxSend = async function (id, message) {
    if (id !== 'chat' || clwUi.mode !== 'command' || !clwOn()) return clwSendBefore(id, message);
    const text = String(message.text || '').trim();
    if (!text) return {ok:false, text:'Write a command first.'};
    return clwRun(text);
  };
  async function clwRun(text) {
    const r = await window.orchAct('run.local', {ticket:clwTid(), text}, {quiet:true});
    if (!r?.ok) return {ok:false, text:clean(r?.text || '') || 'That did not run. Try again.'};
    clwMine.push({chat:clwChat(), text, at:new Date().toISOString()}); clwSaveMine();
    clwUi.cmdText = '';
    if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(clwTid(), true);
    setTimeout(render, 500);
    return {ok:true, text:''};
  }

  // ---- clicks and keys
  async function clwClick(event) {
    const b = event.target.closest?.('[data-clw]');
    if (!b) {
      // the OK card's Open terminal (live-layer.js) opens the terminal beside the chat here
      const t = event.target.closest?.('[data-clw-ok] [data-live-view="term"]');
      if (t) { event.preventDefault(); event.stopPropagation(); clwUi.term = true; render(); }
      return;
    }
    const what = b.dataset.clw, id = b.dataset.id;
    if (what === 'fold' && b.dataset.live === undefined) {
      const open = b.getAttribute('aria-expanded') === 'true';
      if (open) { clwUi.open.delete(id); clwUi.shut.add(id); } else { clwUi.open.add(id); clwUi.shut.delete(id); }
      render();
    } else if (what === 'step' || what === 'out') {
      if (clwUi.out.has(id)) clwUi.out.delete(id); else clwUi.out.add(id);
      render();
    } else if (what === 'watch') {
      if (window.LiveLayer?.open) window.LiveLayer.open(clwTid(), true);
      else window.orch?.toast?.('Live is not on in this workspace.', 'error');
    } else if (what === 'term') {
      clwUi.termFrom = b.closest('[data-key]')?.dataset.key || '';
      clwUi.term = true; render();
      requestAnimationFrame(() => [...document.querySelectorAll('.chat-term [data-clw="term-close"]')].find(b => b.offsetParent)?.focus());
    } else if (what === 'term-close') {
      clwTermClose();
    } else if (what === 'stop') {
      clwUi.stopping = true; render();
      const r = await window.orchAct('run.interrupt', {ticket:clwTid()}, {quiet:true});
      clwUi.stopping = false;
      if (!r?.ok) window.orch?.toast?.(clean(r?.text || '') || 'Could not stop the helper. Try again.', 'error');
      clwUi.at = 0; render();
    } else if (what === 'cmd') {
      b.closest('details')?.removeAttribute('open');
      clwSetMode('command');
    } else if (what === 'cmd-off') clwSetMode('chat');
    else if (what === 'rerun') {
      const r = await clwRun(b.dataset.text || '');
      if (!r.ok) window.orch?.toast?.(r.text, 'error');
    } else if (what === 'jobstop') {
      const r = await window.orchAct('run.local.stop', {ticket:clwTid(), job:id}, {quiet:true});
      if (!r?.ok) window.orch?.toast?.(clean(r?.text || '') || 'Could not stop it.', 'error');
      if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(clwTid(), true);
    }
  }
  // the terminal closes and the keyboard goes back to where it was opened (else the box)
  function clwTermClose() {
    clwUi.term = false; render();
    const from = clwUi.termFrom && document.querySelector('.chat-page [data-key="' + CSS.escape(clwUi.termFrom) + '"] [data-clw="term"]');
    (from || document.querySelector('.chat-page [data-chat-box="chat"] textarea'))?.focus({preventScroll:true});
  }
  function clwKey(event) {
    if (event.key === 'Escape' && clwUi.mode === 'command' && event.target.closest?.('[data-chat-box="chat"]')) { event.preventDefault(); clwSetMode('chat'); return; }
    if (event.key === 'Escape' && clwUi.term && event.target.closest?.('.chat-term') && !event.target.closest?.('.chat-term-b')) { event.preventDefault(); clwTermClose(); return; }
    const grip = event.target.closest?.('[data-clw="grip"]');
    if (grip && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
      event.preventDefault();
      clwWidth((clwUi.termW || document.querySelector('.chat-term')?.offsetWidth || 480) + (event.key === 'ArrowLeft' ? 32 : -32));
    }
  }
  function clwWidth(px) {
    const sec = document.querySelector('.chat-page'), list = sec?.querySelector('.chat-list');
    if (!sec) return;
    const room = sec.clientWidth - (list && getComputedStyle(list).display !== 'none' ? list.offsetWidth : 0) - CLW_CHAT_MIN;
    clwUi.termW = Math.round(Math.max(CLW_TERM_MIN, Math.min(px, room)));
    sec.style.setProperty('--chat-term-w', clwUi.termW + 'px');
  }
  // drag the line between the chat and the terminal
  document.addEventListener('pointerdown', event => {
    const grip = event.target.closest?.('.chat-page [data-clw="grip"]');
    if (!grip) return;
    event.preventDefault();
    const right = grip.closest('.chat-term')?.getBoundingClientRect().right || innerWidth;
    const move = e => clwWidth(right - e.clientX);
    const up = () => { removeEventListener('pointermove', move); removeEventListener('pointerup', up); };
    addEventListener('pointermove', move); addEventListener('pointerup', up);
  });
}
