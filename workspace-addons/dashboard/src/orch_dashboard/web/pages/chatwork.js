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
//   - the helper's terminal beside the chat (a line to drag, arrow keys move it); on a phone the whole screen.
// Steps come from the helper's own saved conversation (GET /api/talk/<the chat's ticket>, orch.session_steps, read
// only, secrets hidden by the server); nothing is stored. The helper's answer itself (its `orch chat reply`) is no
// step. Built on chat.js and helperchats.js through their hooks; without this file the Chat is as before.

const CW_POLL = 2000;      // ms between reads of the conversation while the helper works
const CW_TAIL = 8;         // lines of a command's output shown before "Show all"
const CW_TERM_MIN = 320;   // px the terminal keeps beside the chat
const CW_CHAT_MIN = 560;   // px the chat keeps beside the terminal (draft E round 5, point 8)

// ---------------------------------------------------------------- the model (plain data, tests/chat_work.test.js)
const cwMs = at => { const ms = Date.parse(at || ''); return Number.isFinite(ms) ? ms : NaN; };
// "16 s", "1 min 5 s", "2 h 3 min": the time a step or the work took.
function cwSecs(s) {
  s = Math.max(0, Math.round(Number(s) || 0));
  if (s < 60) return s + ' s';
  if (s < 3600) return Math.floor(s / 60) + ' min' + (s % 60 ? ' ' + (s % 60) + ' s' : '');
  return Math.floor(s / 3600) + ' h' + (Math.floor(s / 60) % 60 ? ' ' + (Math.floor(s / 60) % 60) + ' min' : '');
}
// The helper's answer to the chat is a step of its own (`orch chat reply`): it is the answer, not work.
const cwIsReply = s => /(^|[;&|]\s*)orch\s+chat\s+reply\b/.test(String(s?.cmd || '')) || /^Ran orch chat reply\b/.test(String(s?.words || ''));
// Every step of the conversation, oldest first, once each (the newest copy of a step wins: it may have ended since).
function cwSteps(talk) {
  const byId = new Map(), out = [];
  for (const t of Array.isArray(talk?.turns) ? talk.turns : []) {
    for (const s of Array.isArray(t?.steps) ? t.steps : []) {
      if (!s || typeof s !== 'object' || !Number.isFinite(cwMs(s.at)) || cwIsReply(s)) continue;
      const key = s.id || s.at + ' ' + s.words;
      if (byId.has(key)) out[byId.get(key)] = s; else { byId.set(key, out.length); out.push(s); }
    }
  }
  return out.sort((a, b) => cwMs(a.at) - cwMs(b.at));
}
// The icon of a step, from its plain words (orch.session_steps writes them).
function cwIcon(s) {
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
function cwStepSecs(s, now) {
  const a = cwMs(s?.at), e = cwMs(s?.end);
  if (!Number.isFinite(a)) return null;
  if (Number.isFinite(e)) return Math.max(0, (e - a) / 1000);
  return s?.state === 'running' ? Math.max(0, (now - a) / 1000) : null;
}
// The work of each answer: the steps after your message and up to the answer. `messages` are the chat's messages
// (oldest first, {id, by, at}); `running` says the helper is at work now. Returns
//   {before: {<answer id>: work}, live: work | null}
//   work = {state: 'live'|'done'|'stopped', since, until, secs, steps}
function cwWork(messages, steps, running, now) {
  const list = (Array.isArray(messages) ? messages : []).filter(m => m && Number.isFinite(cwMs(m.at)));
  const before = {};
  let from = -Infinity, i = 0;
  const take = until => { const got = []; while (i < steps.length && cwMs(steps[i].at) <= until) { if (cwMs(steps[i].at) > from) got.push(steps[i]); i++; } return got; };
  const pack = (got, state) => {
    const since = cwMs(got[0].at), end = state === 'live' ? now : Math.max(...got.map(s => Number.isFinite(cwMs(s.end)) ? cwMs(s.end) : cwMs(s.at)));
    return {state, since:new Date(since).toISOString(), secs:Math.max(0, (end - since) / 1000), steps:got};
  };
  for (const m of list) {
    const at = cwMs(m.at);
    if (m.by === 'you') { take(at); from = at; continue; }
    const got = take(at);
    if (got.length) before[m.id] = pack(got, 'done');
    from = at;
  }
  const rest = steps.slice(i).filter(s => cwMs(s.at) > from);
  const lastMine = list.length && list[list.length - 1].by === 'you';
  const live = rest.length && (running || rest.some(s => s.state === 'running')) ? pack(rest, 'live')
    : rest.length && lastMine ? pack(rest, 'stopped') : null;
  return {before, live};
}
// The words on the work's line.
function cwHead(work) {
  const n = work.steps.length, steps = n + (n === 1 ? ' step' : ' steps');
  if (work.state === 'live') return 'Working · ' + cwSecs(work.secs);
  if (work.state === 'stopped') return 'Stopped after ' + cwSecs(work.secs) + ' · ' + steps;
  return 'Worked for ' + cwSecs(work.secs) + ' · ' + steps;
}
// What the helper does right now, for the slim line under the chat's name.
function cwNow(work) {
  if (!work || work.state !== 'live') return null;
  const run = [...work.steps].reverse().find(s => s.state === 'running');
  return run ? {words:String(run.words || 'Working'), since:run.at, cmd:!!run.cmd} : {words:'Thinking', since:work.steps[work.steps.length - 1]?.end || work.since, cmd:false};
}
// A command that did not work, in plain words (the exit number stays in the lines above).
function cwFailWords(exit) {
  if (exit === 127) return 'The command was not found';
  if (exit === 126) return 'The command may not run here';
  if (exit === 124) return 'It took too long and was stopped';
  if (exit === 130 || exit === 143) return 'Stopped';
  return 'It did not work';
}
// The last lines of what a command printed: {shown, all, more} with `CW_TAIL` lines unless opened.
function cwTail(text, open) {
  const lines = String(text || '').replace(/\n+$/, '').split('\n');
  const all = lines.length === 1 && !lines[0] ? 0 : lines.length;
  return {shown:open || all <= CW_TAIL ? lines : lines.slice(-CW_TAIL), all, more:!open && all > CW_TAIL};
}
// A job you ran from this chat: matched by its command and time (this browser keeps what it started, per chat).
// Each command you sent takes the first job of the same command that started near it, so one sent twice shows twice.
function cwJobsOf(jobs, mine, chat) {
  const list = (Array.isArray(jobs) ? jobs : []).filter(r => r?.job && Number.isFinite(cwMs(r.at))).sort((a, b) => cwMs(a.at) - cwMs(b.at));
  const used = new Set(), out = [];
  for (const x of Array.isArray(mine) ? mine : []) {
    if (!x || typeof x.text !== 'string') continue;
    const r = list.find(r => !used.has(r) && r.text === x.text && cwMs(r.at) >= cwMs(x.at) - 5000 && cwMs(r.at) <= cwMs(x.at) + 60000);
    if (!r) continue;
    used.add(r);
    if (x.chat === chat) out.push(r);
  }
  return out.sort((a, b) => cwMs(a.at) - cwMs(b.at));
}

if (typeof module === 'object' && module.exports) {
  module.exports = {cwSecs, cwIsReply, cwSteps, cwIcon, cwStepSecs, cwWork, cwHead, cwNow, cwFailWords, cwTail, cwJobsOf, CW_TAIL};
} else if (typeof chatPage === 'function') {
  // --- the page ---
  const cwUi = {talk:null, at:0, busy:false, key:'', open:new Set(), shut:new Set(), out:new Set(), seen:new Set(), primed:false,
    jobs:[], model:null, mode:'chat', chatText:'', cmdText:'', term:false, termW:0, stopping:false, tick:null, okTick:null};
  const cwStore = (() => { try { return window.localStorage || null; } catch { return null; } })();
  const cwMine = (() => { try { return JSON.parse(cwStore?.getItem('orch.chat.commands') || '[]') || []; } catch { return []; } })();
  const cwSaveMine = () => { try { cwStore?.setItem('orch.chat.commands', JSON.stringify(cwMine.slice(-40))); } catch { /* this page only */ } };
  const cwTid = () => { const t = state?.chat?.ticket; return typeof t === 'string' && /^t_[a-z0-9]{6,16}$/.test(t) ? t : ''; };
  const cwOn = () => typeof hcOn === 'function' && hcOn() && !!cwTid() && !snapshot;
  const cwChat = () => typeof hcSelected === 'function' ? hcSelected() : 'chat';
  const cwStill = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const cwRunning = () => !!state?.chat?.running;

  // ---- reading the helper's conversation: every 2 s while it works, once more when it stopped or the chat changed
  function cwPoll() {
    const tid = cwTid();
    if (!tid || cwUi.busy) return;
    const conv = chatConversation(), key = tid + '|' + conv.length + '|' + (conv.at(-1)?.at || '') + '|' + cwRunning();
    const due = cwRunning() || key !== cwUi.key ? Date.now() - cwUi.at >= CW_POLL : false;
    const later = () => { clearTimeout(cwUi.pollT); cwUi.pollT = setTimeout(() => { cwUi.pollT = null; if (cwOn()) cwPoll(); }, CW_POLL); };
    if (!due) { if (key !== cwUi.key && !cwUi.pollT) later(); return; }
    cwUi.busy = true;
    fetch('/api/talk/' + tid, {cache:'no-cache'}).then(r => r.ok ? r.json() : null).catch(() => null).then(d => {
      cwUi.busy = false; cwUi.at = Date.now();
      if (d && Array.isArray(d.turns)) { cwUi.talk = d; cwUi.key = key; }
      render();
      if (cwRunning() || cwUi.key !== key) later();
    });
  }
  function cwModel() {
    if (!cwUi.talk) return {before:{}, live:null};
    const steps = cwSteps(cwUi.talk), conv = chatConversation();
    const w = cwWork(conv, steps, cwRunning(), Date.now());
    if (w.live && w.live.state === 'stopped' && cwRunning()) w.live.state = 'live';
    return w;
  }

  // ---- the work above an answer
  function cwStepRow(s, key, now) {
    const id = key + '-' + (s.id || s.at), seen = String(s.id || s.at), secs = cwStepSecs(s, now), running = s.state === 'running';
    const isNew = cwUi.primed && !cwUi.seen.has(seen) && !cwStill();
    cwUi.seen.add(seen);
    const t = s.test && typeof s.test === 'object' ? s.test : null;
    const detail = s.cmd || s.out || (t && (t.passed || t.failed));
    const open = cwUi.out.has(id);
    const time = h('span', {className:'meta work-step-t', 'data-cw-since':running ? s.at : null, 'data-key':'t'}, secs == null ? '' : cwSecs(secs));
    const head = [iconEl(cwIcon(s)), h('span', {className:'grow work-step-w'}, clean(s.words || 'Used a tool')),
      s.state === 'failed' ? h('span', {className:'chip danger sm'}, 'Failed') : null, time];
    const tail = cwTail(s.out, false);
    return h('li', {className:'work-step' + (isNew ? ' is-new' : ''), 'data-key':id, 'data-s':running ? 'now' : s.state === 'failed' ? 'failed' : 'done'},
      detail ? h('button', {type:'button', className:'work-step-b', 'data-cw':'step', 'data-id':id, 'aria-expanded':String(open), 'aria-controls':id + '-d'}, ...head, iconEl('chevron-down'))
        : h('div', {className:'work-step-b'}, ...head),
      detail && open ? h('div', {className:'work-step-d', id:id + '-d', 'data-key':'d'},
        s.cmd ? h('code', {className:'work-step-cmd'}, '$ ' + s.cmd) : null,
        s.out ? h('pre', {className:'work-step-out', tabindex:'0', 'aria-label':'What it printed'}, tail.shown.join('\n')) : null,
        tail.more ? chatText('p', 'meta', 'The last ' + CW_TAIL + ' of ' + tail.all + ' lines') : null,
        t ? chatText('p', 'meta', t.failed ? t.failed + ' failed, ' + t.passed + ' passed' : t.passed + ' passed') : null) : null);
  }
  function cwBlock(work, key) {
    const live = work.state === 'live', now = Date.now();
    const open = live || (cwUi.open.has(key) && !cwUi.shut.has(key));
    const listId = 'cw-' + key + '-l';
    return h('div', {className:'work', 'data-key':'cw-' + key, 'data-state':work.state},
      h('div', {className:'work-top'},
        h('button', {type:'button', className:'btn ghost sm work-h', 'data-cw':'fold', 'data-id':key, 'aria-expanded':String(open), 'aria-controls':listId, 'data-live':live ? '' : null, tabindex:live ? '-1' : null},
          h('span', {className:'work-i'}, live ? h('span', {className:'spinner', 'aria-hidden':'true'}) : iconEl(work.state === 'done' ? 'check' : 'stop')),
          h('span', {role:live ? 'status' : null, 'data-cw-since':live ? work.since : null, 'data-cw-pre':live ? 'Working · ' : null}, cwHead(work)),
          live ? null : iconEl('chevron-down')),
        live ? h('button', {type:'button', className:'btn ghost xs work-watch', 'data-cw':'watch'}, iconEl('pulse'), h('span', {}, 'Watch live')) : null),
      open ? h('ol', {className:'work-l', id:listId, 'data-key':'l'}, work.steps.map(s => cwStepRow(s, key, now))) : null);
  }

  // ---- the slim live line under the chat's name
  function cwLine(work) {
    const now = cwNow(work);
    if (!now) return null;
    return h('div', {className:'chat-liveline', 'data-key':'cw-line'},
      h('span', {className:'live-dot', 'aria-hidden':'true'}),
      h('span', {className:'truncate', role:'status'}, clean(now.words)),
      chatText('span', 'meta', '·'),
      h('span', {className:'meta work-step-t', 'data-cw-since':now.since, 'aria-hidden':'true'}, cwSecs((Date.now() - cwMs(now.since)) / 1000)),
      h('span', {className:'grow'}),
      now.cmd ? h('button', {type:'button', className:'btn ghost xs', 'data-cw':'term'}, iconEl('terminal'), h('span', {}, 'Open terminal'))
        : h('button', {type:'button', className:'btn ghost xs', 'data-cw':'watch'}, iconEl('pulse'), h('span', {}, 'Open Live')),
      h('button', {type:'button', className:'btn ghost xs', 'data-cw':'stop', disabled:cwUi.stopping || null}, iconEl('stop'), h('span', {}, cwUi.stopping ? 'Stopping' : 'Stop')));
  }

  // ---- a command you ran from this chat: what it printed, how it ended
  function cwJob(r) {
    const j = r.job, key = 'cw-job-' + j.id, open = cwUi.out.has(key), tail = cwTail(liveJobText(j.lines), open);
    const state = j.state === 'running' || j.state === 'waiting' ? 'running' : j.state === 'done' && j.exit === 0 ? 'done' : j.state === 'stopped' ? 'stopped' : 'failed';
    const took = cwMs(j.ended_at) - cwMs(r.at);
    const end = state === 'running' ? null : state === 'done' ? 'Done' + (Number.isFinite(took) ? ' in ' + cwSecs(took / 1000) : '')
      : state === 'stopped' ? 'Stopped' : (j.why && j.state !== 'done' ? j.why : cwFailWords(j.exit));
    return h('div', {className:'term run-out chat-run', role:'group', 'aria-label':'What the command printed', 'data-key':key, 'data-state':state},
      h('div', {className:'term-h'}, h('span', {}, 'You ran it on this computer'),
        h('span', {className:'run-right', role:'status'}, state === 'running' ? fragment(h('span', {className:'spinner', 'aria-hidden':'true'}), h('span', {}, 'Running')) : null)),
      h('div', {className:'term-b chat-run-b', tabindex:'0', 'aria-label':'Output of ' + r.text},
        h('div', {className:'c'}, '$ ' + r.text), tail.shown.filter((l, i) => tail.all || i).map(l => h('div', {}, l || ' '))),
      h('div', {className:'chat-run-f'},
        end ? h('span', {className:'chat-run-state', role:'status'}, state === 'done' ? iconEl('check') : null, h('span', {}, end)) : null,
        state === 'failed' || state === 'stopped' ? h('button', {type:'button', className:'btn outline xs', 'data-cw':'rerun', 'data-text':r.text}, iconEl('refresh'), h('span', {}, 'Run it again')) : null,
        state === 'running' ? h('button', {type:'button', className:'btn ghost xs', 'data-cw':'jobstop', 'data-id':j.id}, iconEl('stop'), h('span', {}, 'Stop')) : null,
        h('span', {className:'grow'}),
        tail.all > CW_TAIL ? h('button', {type:'button', className:'btn ghost xs', 'data-cw':'out', 'data-id':key, 'aria-expanded':String(open)}, open ? 'Show less' : 'Show all ' + tail.all + ' lines') : null,
        h('button', {type:'button', className:'btn ghost xs', 'data-cw':'term'}, iconEl('terminal'), h('span', {}, 'Open terminal'))));
  }
  const cwJobs = () => cwOn() && typeof window.liveJobsFor === 'function' ? cwJobsOf(window.liveJobsFor(cwTid()), cwMine, cwChat()) : [];

  // ---- the helper asks for your OK on a command: the master OK card, in the chat
  // (read here while the helper works, also when Live is off: the same read of its screen as Live's, live-layer.js)
  const cwOkPrompt = () => { const o = typeof liveOk === 'object' ? liveOk.get(cwTid()) : null; return o?.prompt && !o.prompt.unclear ? o.prompt : null; };
  const cwOkWaits = () => {
    const live = window.LiveSessions?.get?.(cwTid());
    if (typeof liveOkWaits === 'function' && liveOkWaits(live)) return live;
    const p = cwRunning() && cwOkPrompt();
    return p ? {status:'needs-you', detail:'Your OK on the screen: ' + (p.command || '')} : null;
  };
  const cwOkHost = () => cwOkWaits() ? h('div', {className:'live-ask chat-ok', 'data-key':'cw-ok', 'data-cw-ok':'', role:'group', 'aria-label':'Your OK for the helper'}) : null;

  // ---- the terminal beside the chat (the helper's own; you watch, the answer to its question is given in the chat)
  function cwTerm() {
    if (!cwUi.term) return null;
    return h('aside', {className:'chat-term', 'data-key':'cw-term', 'aria-label':'Terminal'},
      h('div', {className:'chat-term-h'},
        h('button', {type:'button', className:'btn ghost sm chat-term-back', 'data-cw':'term-close'}, iconEl('chevron-left'), h('span', {}, 'Back to chat')),
        h('strong', {className:'chat-term-t'}, 'Terminal'), chatText('span', 'meta grow truncate', 'You watch · you answer in the chat'),
        h('button', {type:'button', className:'btn ghost icon sm chat-term-x', 'data-cw':'term-close', 'aria-label':'Close the terminal'}, iconEl('x'))),
      h('div', {className:'chat-term-b', 'data-cw-term':cwTid(), 'data-key':'cw-term-host'}));
  }

  // ---- the hooks
  const cwMessageBefore = chatMessage;
  chatMessage = function (m, previous, g, index, readOnly, lastMine, after = null) {
    if (g || !cwOn() || m?.group_event) return cwMessageBefore(m, previous, g, index, readOnly, lastMine, after);
    const w = cwUi.model || {before:{}, live:null};
    // your newest message with the helper at work: the steps take the place of "Your helper is writing…"
    if (m.by === 'you' && w.live && after && /writing/.test(after.textContent || '')) after = null;
    const el = cwMessageBefore(m, previous, g, index, readOnly, lastMine, after);
    const work = m.by !== 'you' ? w.before[m.id] : null;
    const jobs = cwUi.jobs.filter(r => cwMs(r.at) <= cwMs(m.at) && (!previous || cwMs(r.at) > cwMs(previous.at)));
    if (work && el?.prepend) el.prepend(cwBlock(work, m.id));
    return jobs.length ? fragment(...jobs.map(cwJob), el) : el;
  };
  const cwEndBefore = chatThreadEnd;
  chatThreadEnd = g => {
    if (!cwOn()) return cwEndBefore(g);
    const w = cwUi.model, last = chatConversation().at(-1);
    const jobs = cwUi.jobs.filter(r => !last || cwMs(r.at) > cwMs(last.at));
    return fragment(w?.live ? h('div', {className:'chat-answer', 'data-key':'cw-live'}, cwBlock(w.live, 'live')) : null,
      cwOkHost(), jobs.map(cwJob), cwEndBefore(g));
  };
  const cwHeaderBefore = chatHeader;
  chatHeader = function (g) {
    const head = cwHeaderBefore(g);
    if (g || !cwOn()) return head;
    // the helper's picture pulses once when it takes your message up (no "Seen": the work says enough)
    const live = cwUi.model?.live, mine = chatConversation().filter(m => m.by === 'you').at(-1)?.id;
    if (live?.state === 'live' && mine && cwUi.pulsed !== mine) { cwUi.pulsed = mine; cwUi.pulseUntil = Date.now() + 1000; setTimeout(render, 1050); }
    if (Date.now() < (cwUi.pulseUntil || 0)) head.querySelector?.('[data-key="helper-pic"]')?.classList.add('pulse-once');
    return fragment(head, cwLine(live));
  };
  const cwLeadBefore = chatBoxLead;
  chatBoxLead = id => {
    const menu = cwLeadBefore(id);
    if (id !== 'chat' || !cwOn() || !menu) return menu;
    menu.querySelector('.menu-pop')?.append(h('button', {type:'button', className:'menu-item', role:'menuitem', 'data-cw':'cmd', 'data-key':'hc-plus-cmd'}, iconEl('terminal'), h('span', {}, 'Run a command')));
    return menu;
  };
  const cwPageBefore = chatPage;
  chatPage = function () {
    if (cwOn()) {
      cwPoll();
      if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(cwTid());
      cwUi.jobs = cwJobs();
      cwUi.model = cwModel();
    } else { cwUi.jobs = []; cwUi.model = null; }
    const out = cwPageBefore();
    const sec = out?.classList?.contains?.('chat-page') ? out : out?.querySelector?.('.chat-page');
    if (sec && cwOn()) {
      sec.classList.toggle('chat-term-open', cwUi.term);
      if (cwUi.term) sec.append(cwTerm());
      sec.addEventListener('click', cwClick);
      sec.addEventListener('keydown', cwKey);
      if (cwUi.termW) sec.style.setProperty('--chat-term-w', cwUi.termW + 'px');
    }
    if (cwUi.talk) cwUi.primed = true;
    return out;
  };
  const cwMountBefore = mountChatBoxes;
  mountChatBoxes = function (main) {
    cwMountBefore(main);
    if (!cwOn()) return;
    cwMode(main);
    const box = main.querySelector('[data-chat-box="chat"] textarea');
    if (box && !box.dataset.cwDraft) {
      box.dataset.cwDraft = '1';
      box.addEventListener('input', () => {  // after helperchats.js saved the box: the chat keeps its own words
        if (cwUi.mode !== 'command' || typeof hcDrafts !== 'object') return;
        hcDrafts[hcDraftKey()] = cwUi.chatText; hcSaveDrafts?.();
        chatUi.drafts.chat = cwUi.chatText;
      });
    }
    const host = main.querySelector('[data-cw-term]');
    if (host && !mounts.has(host)) {
      const ok = window.LiveTerm?.mount?.(host, cwTid(), 'the helper');
      if (ok) mounts.set(host, {destroy() {}});
      else host.replaceChildren(chatText('p', 'meta', 'The terminal shows in Live now. Close it there to see it here.'));
      if (!host.parentElement?.querySelector('[data-cw="grip"]')) host.parentElement?.prepend(h('button', {type:'button', className:'chat-term-grip', 'data-cw':'grip', 'aria-label':'Width of the terminal (arrow keys)'}));
    }
    const ok = main.querySelector('[data-cw-ok]'), live = cwOkWaits();
    if (ok && live && typeof liveOkFill === 'function') {
      liveOkFill(ok, cwTid(), live);
      mounts.set(ok, {destroy() {}});
    }
    // while the helper works its screen is read every few seconds for a question that wants your OK
    clearInterval(cwUi.okTick); cwUi.okTick = null;
    if ((cwRunning() || live) && typeof liveOkLoad === 'function') {
      liveOkLoad(cwTid());
      cwUi.okTick = setInterval(() => {
        if (!cwOn() || !document.querySelector('.chat-page')) { clearInterval(cwUi.okTick); return; }
        liveOkLoad(cwTid());
        const box = document.querySelector('[data-cw-ok]'), l = cwOkWaits();
        if (!!box !== !!l) render(); else if (box && l) liveOkFill(box, cwTid(), l);
      }, 1000);
    }
    cwTicker();
    const running = cwUi.jobs.some(r => r.job.state === 'running' || r.job.state === 'waiting');
    if (running && !cwUi.jobT) cwUi.jobT = setTimeout(() => {
      cwUi.jobT = null;
      if (!cwOn()) return;
      if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(cwTid(), true);
      setTimeout(render, 400);
    }, 1000);
  };
  // the clocks tick in their own text (no redraw of the chat every second)
  function cwTicker() {
    if (cwUi.tick) return;
    cwUi.tick = setInterval(() => {
      const els = document.querySelectorAll('.chat-page [data-cw-since]');
      if (!els.length) { clearInterval(cwUi.tick); cwUi.tick = null; return; }
      els.forEach(el => { const s = (Date.now() - cwMs(el.dataset.cwSince)) / 1000; if (Number.isFinite(s)) el.textContent = (el.dataset.cwPre || '') + cwSecs(s); });
    }, 1000);
  }

  // ---- command mode in the box: "$", Run, Escape (or Back to the chat) leaves; the chat's words wait meanwhile
  function cwMode(main) {
    if (cwUi.mode === 'command' && cwUi.modeChat !== cwChat()) { cwUi.mode = 'chat'; cwUi.cmdText = ''; }
    const host = main.querySelector('[data-chat-box="chat"]'), field = host?.querySelector('textarea');
    if (!host || !field) return;
    const on = cwUi.mode === 'command';
    host.classList.toggle('composer-command', on);
    const send = host.querySelector('[type=submit]'), label = send?.querySelector('span:last-child') || send;
    if (label && label.textContent !== (on ? 'Run' : 'Send')) label.textContent = on ? 'Run' : 'Send';
    field.setAttribute('aria-label', on ? 'A command to run on this computer' : host.dataset.label || 'Message your helper');
    field.placeholder = on ? 'A command, for example git status' : host.dataset.label || '';
    let hint = host.querySelector('[data-cw-hint]');
    if (on && !hint) {
      hint = h('p', {className:'meta composer-hint-line', 'data-cw-hint':''}, h('span', {className:'composer-dollar', 'aria-hidden':'true'}, '$'),
        h('span', {className:'grow'}, 'Runs in the workspace folder on this computer · Enter runs it'),
        h('button', {type:'button', className:'btn ghost xs', 'data-cw':'cmd-off'}, 'Back to the chat'));
      host.prepend(hint);
    } else if (!on && hint) hint.remove();
  }
  function cwSetMode(mode) {
    const field = document.querySelector('[data-chat-box="chat"] textarea');
    if (!field || cwUi.mode === mode) return;
    if (mode === 'command') { cwUi.chatText = field.value; field.value = cwUi.cmdText; cwUi.modeChat = cwChat(); }
    else { cwUi.cmdText = field.value; field.value = cwUi.chatText; }
    cwUi.mode = mode;
    field.dispatchEvent(new Event('input', {bubbles:true}));
    const main = document.getElementById('content') || document.querySelector('main');
    if (main) cwMode(main);
    field.focus({preventScroll:true});
  }
  const cwSendBefore = chatBoxSend;
  chatBoxSend = async function (id, message) {
    if (id !== 'chat' || cwUi.mode !== 'command' || !cwOn()) return cwSendBefore(id, message);
    const text = String(message.text || '').trim();
    if (!text) return {ok:false, text:'Write a command first.'};
    return cwRun(text);
  };
  async function cwRun(text) {
    const r = await window.orchAct('run.local', {ticket:cwTid(), text}, {quiet:true});
    if (!r?.ok) return {ok:false, text:clean(r?.text || '') || 'That did not run. Try again.'};
    cwMine.push({chat:cwChat(), text, at:new Date().toISOString()}); cwSaveMine();
    cwUi.cmdText = '';
    if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(cwTid(), true);
    setTimeout(render, 500);
    return {ok:true, text:''};
  }

  // ---- clicks and keys
  async function cwClick(event) {
    const b = event.target.closest?.('[data-cw]');
    if (!b) {
      // the OK card's Open terminal (live-layer.js) opens the terminal beside the chat here
      const t = event.target.closest?.('[data-cw-ok] [data-live-view="term"]');
      if (t) { event.preventDefault(); event.stopPropagation(); cwUi.term = true; render(); }
      return;
    }
    const what = b.dataset.cw, id = b.dataset.id;
    if (what === 'fold' && b.dataset.live === undefined) {
      const open = b.getAttribute('aria-expanded') === 'true';
      if (open) { cwUi.open.delete(id); cwUi.shut.add(id); } else { cwUi.open.add(id); cwUi.shut.delete(id); }
      render();
    } else if (what === 'step' || what === 'out') {
      if (cwUi.out.has(id)) cwUi.out.delete(id); else cwUi.out.add(id);
      render();
    } else if (what === 'watch') {
      if (window.LiveLayer?.open) window.LiveLayer.open(cwTid(), true);
      else window.orch?.toast?.('Live is not on in this workspace.', 'error');
    } else if (what === 'term') {
      cwUi.termFrom = b.closest('[data-key]')?.dataset.key || '';
      cwUi.term = true; render();
      requestAnimationFrame(() => [...document.querySelectorAll('.chat-term [data-cw="term-close"]')].find(b => b.offsetParent)?.focus());
    } else if (what === 'term-close') {
      cwTermClose();
    } else if (what === 'stop') {
      cwUi.stopping = true; render();
      const r = await window.orchAct('run.interrupt', {ticket:cwTid()}, {quiet:true});
      cwUi.stopping = false;
      if (!r?.ok) window.orch?.toast?.(clean(r?.text || '') || 'Could not stop the helper. Try again.', 'error');
      cwUi.at = 0; render();
    } else if (what === 'cmd') {
      b.closest('details')?.removeAttribute('open');
      cwSetMode('command');
    } else if (what === 'cmd-off') cwSetMode('chat');
    else if (what === 'rerun') {
      const r = await cwRun(b.dataset.text || '');
      if (!r.ok) window.orch?.toast?.(r.text, 'error');
    } else if (what === 'jobstop') {
      const r = await window.orchAct('run.local.stop', {ticket:cwTid(), job:id}, {quiet:true});
      if (!r?.ok) window.orch?.toast?.(clean(r?.text || '') || 'Could not stop it.', 'error');
      if (typeof window.liveJobsLoad === 'function') window.liveJobsLoad(cwTid(), true);
    }
  }
  // the terminal closes and the keyboard goes back to where it was opened (else the box)
  function cwTermClose() {
    cwUi.term = false; render();
    const from = cwUi.termFrom && document.querySelector('.chat-page [data-key="' + CSS.escape(cwUi.termFrom) + '"] [data-cw="term"]');
    (from || document.querySelector('.chat-page [data-chat-box="chat"] textarea'))?.focus({preventScroll:true});
  }
  function cwKey(event) {
    if (event.key === 'Escape' && cwUi.mode === 'command' && event.target.closest?.('[data-chat-box="chat"]')) { event.preventDefault(); cwSetMode('chat'); return; }
    if (event.key === 'Escape' && cwUi.term && event.target.closest?.('.chat-term') && !event.target.closest?.('.chat-term-b')) { event.preventDefault(); cwTermClose(); return; }
    const grip = event.target.closest?.('[data-cw="grip"]');
    if (grip && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
      event.preventDefault();
      cwWidth((cwUi.termW || document.querySelector('.chat-term')?.offsetWidth || 480) + (event.key === 'ArrowLeft' ? 32 : -32));
    }
  }
  function cwWidth(px) {
    const sec = document.querySelector('.chat-page'), list = sec?.querySelector('.chat-list');
    if (!sec) return;
    const room = sec.clientWidth - (list && getComputedStyle(list).display !== 'none' ? list.offsetWidth : 0) - CW_CHAT_MIN;
    cwUi.termW = Math.round(Math.max(CW_TERM_MIN, Math.min(px, room)));
    sec.style.setProperty('--chat-term-w', cwUi.termW + 'px');
  }
  // drag the line between the chat and the terminal
  document.addEventListener('pointerdown', event => {
    const grip = event.target.closest?.('.chat-page [data-cw="grip"]');
    if (!grip) return;
    event.preventDefault();
    const right = grip.closest('.chat-term')?.getBoundingClientRect().right || innerWidth;
    const move = e => cwWidth(right - e.clientX);
    const up = () => { removeEventListener('pointermove', move); removeEventListener('pointerup', up); };
    addEventListener('pointermove', move); addEventListener('pointerup', up);
  });
}
