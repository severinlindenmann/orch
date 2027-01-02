'use strict';
// ORCH-3272 (owner picked direction A of ORCH-3254 on 6 Dec): a stopped helper keeps its chat. The pane of a ticket
// whose helper ran and stopped shows the whole conversation and its results, a quiet "The helper stopped" line, and the
// message box: Send continues the same helper with the earlier talk (`run.continue` = `orch run continue`, one step:
// the message is queued and the helper starts on its saved conversation), and a message that starts with "!" runs on
// this computer and starts no helper (`run.local` = `orch run local`, its own job; the output shows in the chat).
// Cards from before the stop grey out (a Run in terminal block of the stopped helper has no helper to type into);
// ticket questions stay live. "Fresh start" stays as a small button: it opens today's Start choice.

// --- the model (plain data, tested in tests/live_stopped.test.js) ---
const LIVE_STOP_HINT = 'A message that starts with ! runs on this computer and does not start the helper.';
const LIVE_BANG_EMPTY = 'Type a command after !';
const LIVE_BANG_OK_KEY = 'orch.live.bang.ok';
// The server's own line (actions.LOCAL_RUN_OWNER_ONLY): only the sign-in link's session runs "!" lines (ORCH-3279).
const LIVE_BANG_OWNER_ONLY = 'Only the owner can run a "!" command, from their own sign-in (orch login). Ask the owner to run it.';
const LIVE_MODEL_WORDS = {sonnet:'Sonnet', opus:'Opus', haiku:'Haiku', fable:'Fable'};
// ORCH-6731: a helper worked on it (its run is on record; one that only prepared the ticket is no work) but kept no
// conversation: after a reload its pane is still the stopped helper's chat, with its messages and commands.
function liveStoppedRan(t) {
  const prepared = Date.parse(t?.prepare?.at) || 0;
  return (Array.isArray(t?.runs) ? t.runs : []).some(r => r && r.id && r.id !== t.prepare?.run && Date.parse(r.started) > prepared);
}
// The stopped pane, not the Start choice: a ticket's session with no helper running whose ticket kept a conversation
// (or that this page saw working). A ticket that never had a helper keeps the Start choice.
function liveStoppedShows(sess, t, sawRunning = false) {
  if (!sess || sess.kind || sess.running) return false;
  return sawRunning || (Array.isArray(t?.sessions) && t.sessions.some(s => s && typeof s === 'object' && s.id)) || liveStoppedRan(t);
}
// The command of a "!" line, or null when the text is a normal message: "!" alone, "\!..." (sent as "!..."), several
// lines (a pasted script is never run), or leading spaces before the "!" are allowed.
function liveBang(text) {
  const s = String(text ?? '').trim();
  if (!s.startsWith('!') || /[\r\n]/.test(s)) return null;
  const cmd = s.slice(1).trim();
  return cmd ? cmd : null;
}
// ORCH-3410: only the sign-in link (and, ORCH-4350, the owner's own password or relay sign-in) runs a "!" line. A browser signed in another way (password, relay, an old token)
// gets why at its first Send, never "Press Send again" first. `login` is window.orchLogin.
const liveLoginKind = login => (typeof login?.kind === 'function' ? login.kind() : undefined);
function liveBangRefused(login) {
  const kind = liveLoginKind(login);
  const owner = typeof login?.owner === 'function' && login.owner();  // ORCH-4350: the owner's own sign-in runs it
  return typeof kind === 'string' && kind !== 'link' && !owner ? LIVE_BANG_OWNER_ONLY : '';
}
// The once-per-browser "Press Send again" note: for the sign-in link, and while the sign-in answer is not here yet (the
// server then still refuses a browser that may not run it). A reading-only browser goes straight to the server, which
// answers with its sign-in line at the first Send.
const liveBangAsksFirst = login => liveLoginKind(login) !== null;
// What a normal message sends: "\!" at the start becomes "!" (the way to write to the helper about a "!" line).
function liveStoppedText(text) {
  return String(text ?? '').trim().replace(/^\\!/, '!');
}
// The newest saved conversation of the ticket (the one Send continues): {agent, at} or null.
function liveStoppedLast(t) {
  const rows = (Array.isArray(t?.sessions) ? t.sessions : []).filter(s => s && typeof s === 'object' && s.id);
  return rows.sort((a, b) => String(b.last_used || '').localeCompare(String(a.last_used || '')))
    .map(s => ({agent:String(s.agent || ''), at:String(s.last_used || '')}))[0] || null;
}
// The Send button names what goes on: "Continue helper (Opus)"; a tool without models says its own name.
function liveContinueLabel(t, agents) {
  const last = liveStoppedLast(t), tool = (Array.isArray(agents) ? agents : []).find(a => a && a.name === last?.agent);
  const model = LIVE_MODEL_WORDS[t?.model?.name] || '';
  const what = tool && tool.models === false ? String(tool.label || tool.name) : model || (tool ? String(tool.label || tool.name) : '');
  return 'Continue helper' + (what ? ' (' + what + ')' : '');
}
// The commands of the ticket as chat rows (w 'j'), at the time each began.
function liveJobRows(jobs) {
  return (Array.isArray(jobs) ? jobs : []).filter(j => j && typeof j.id === 'string' && typeof j.command === 'string' && Number.isFinite(Date.parse(j.at || '')))
    .map(j => ({w:'j', at:j.at, text:j.command, job:{id:j.id, state:String(j.state || ''), exit:j.exit, lines:Array.isArray(j.lines) ? j.lines.map(String) : [], why:j.why ? String(j.why) : '', computer:j.computer ? String(j.computer) : '', cut:j.cut === true,
      // ORCH-3274: a Run once of a card, or a command a helper ran without asking; the allow offer of a Run once
      kind:j.kind === 'once' || j.kind === 'allowed' || j.kind === 'here' ? j.kind : 'local', card:typeof j.card === 'string' ? j.card : '', allow:j.allow && typeof j.allow === 'object' ? j.allow : null,
      allowedOn:Number.isFinite(Date.parse(j.allowed_on || '')) ? new Date(j.allowed_on).toLocaleDateString('en-GB', {day:'numeric', month:'short'}) : '',
      // ORCH-4307: a chat Run here: the terminal window it runs in, the folder, when it ended
      terminal:typeof j.terminal === 'string' && /^t_[a-z0-9]{6,16}$/.test(j.terminal) ? j.terminal : '', folder:typeof j.folder === 'string' ? j.folder : '',
      ended:Number.isFinite(Date.parse(j.ended || '')) ? j.ended : ''}}));
}
// The end line of a command: "exit 0 · on develop", "Running… · on develop", "Stopped".
function liveJobState(job) {
  const where = job.computer ? ' · on ' + job.computer : '';
  if (job.state === 'running') return 'Running…' + where;
  if (job.state === 'done') return 'exit ' + job.exit + where + (job.cut ? ' · output cut at 1 MB' : '');
  if (job.state === 'stopped') return (job.why || 'Stopped') + where;
  return (job.why || 'It did not finish') + where;
}
// Every escape code and control character is taken out: the output shows as plain text, never as HTML.
function liveJobText(lines) {
  return (Array.isArray(lines) ? lines : []).map(l => String(l).replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '').replace(/[\x00-\x08\x0b-\x1f\x7f]/g, '')).join('\n');
}

if (typeof module === 'object' && module.exports) {
  module.exports = {LIVE_BANG_EMPTY, liveStoppedRan, LIVE_STOP_HINT, LIVE_BANG_OWNER_ONLY, liveStoppedShows, liveBang, liveBangRefused, liveBangAsksFirst, liveStoppedText, liveStoppedLast, liveContinueLabel, liveJobRows, liveJobState, liveJobText};
} else {
  // --- the page ---
  const liveJobs = new Map();  // ticket id -> {at, jobs, busy}
  const liveJobsNext = new Map();  // ticket id -> the timer of its next read
  const ticketNow = id => (Array.isArray(state?.tickets) ? state.tickets : []).find(t => t.id === id) || null;
  window.liveStoppedPane = (sess, saw) => liveStoppedShows(sess, ticketNow(sess?.id), saw);
  // a ticket that repeats by itself: the words wait for its next run, no helper starts now (ORCH-4701)
  window.liveNextRun = id => { const t = ticketNow(id); return !!t?.repeat && !state?.runs?.[id]?.running; };
  window.liveNextRunSend = (id, text) => act('log', {ticket:id, text:LIVE_NEXT_RUN + text});
  window.liveContinueWord = id => window.liveNextRun(id) ? 'Send to next run' : liveContinueLabel(ticketNow(id), state?.settings?.agents);
  window.LIVE_STOP_HINT = LIVE_STOP_HINT;
  // The ticket's commands, read again every second while one runs, else every few seconds; slowly once no helper works
  // and nothing moved for a minute (livechat.js liveReadEvery, ORCH-4701).
  const every = id => typeof liveReadEvery === 'function' ? liveReadEvery(id) : 4000;
  window.liveJobsLoad = function liveJobsLoad(id, now = false) {
    if (!/^t_[a-z0-9]{6,16}$/.test(String(id))) return;
    const hit = liveJobs.get(id), running = (hit?.jobs || []).some(j => j.state === 'running' || j.state === 'waiting');
    if (hit && (hit.busy || (!now && Date.now() - hit.at < (running ? 1000 : every(id))))) return;
    liveJobs.set(id, {at:Date.now(), jobs:hit?.jobs || [], busy:true});
    fetch('/api/jobs/' + encodeURIComponent(id), {cache:'no-store'}).then(r => r.ok ? r.json() : null).catch(() => null).then(d => {
      const jobs = Array.isArray(d?.jobs) ? d.jobs : hit?.jobs || [];
      if (typeof liveReadNews === 'function') liveReadNews(id, hit?.jobs, jobs);
      liveJobs.set(id, {at:Date.now(), jobs, busy:false});
      const boxes = [...document.querySelectorAll(LIVE_CHAT_PLACES + ' [data-live-chat]')].filter(b => b.dataset.liveChat === id && !b.hidden);
      boxes.forEach(b => { if (typeof liveChatFill === 'function') liveChatFill(b); });
      // while a command runs its lines come in every second, as long as its chat is on the page; otherwise every few
      // seconds, so a command a helper runs without asking (ORCH-3274) shows up too (one timer per ticket)
      clearTimeout(liveJobsNext.get(id));
      const busy = jobs.some(j => j && (j.state === 'running' || j.state === 'waiting'));
      if (!boxes.length) return;
      const again = () => liveJobsNext.set(id, setTimeout(() => {
        if (!busy && Date.now() - (liveJobs.get(id)?.at || 0) < every(id)) return boxes.some(b => b.isConnected !== false) ? again() : undefined;  // not due yet: look again, ask nothing
        window.liveJobsLoad(id, busy);
      }, busy ? 1000 : 4000));
      again();
    });
  };
  window.liveJobsFor = id => liveJobRows(liveJobs.get(id)?.jobs);
  // A command in the chat: what was run, its last lines (plain text), how it ended, Stop while it runs.
  window.liveJobRow = function liveJobRow(r, tid) {
    const j = r.job, stamp = typeof time === 'function' ? time(r.at) : '';
    const lead = typeof window.liveJobLead === 'function' ? window.liveJobLead(j) : 'You ran on this computer';
    const allow = typeof window.liveJobAllow === 'function' ? window.liveJobAllow(j) : null;
    return h('div', {className:'live-chat-msg live-job', 'data-w':j.kind === 'allowed' ? 'h' : 'y', 'data-live-job':j.id, 'data-state':j.state, 'data-kind':j.kind || 'local'},
      h('span', {className:'meta'}, lead + (stamp ? ' · ' + stamp : '')),
      h('code', {className:'live-job-cmd'}, '$ ' + r.text),
      j.lines.length ? h('pre', {className:'live-job-out', tabindex:'0', 'aria-label':'What it printed'}, liveJobText(j.lines)) : null,
      h('div', {className:'row live-job-end'}, h('span', {className:'meta', role:'status'}, liveJobState(j)),
        j.state === 'running' ? h('button', {type:'button', className:'btn ghost xs', 'data-live-job-stop':j.id, 'data-ticket':tid, 'data-key':'live-job-stop'}, 'Stop') : null,
        allow?.offer ? h('button', {type:'button', className:'btn ghost xs', 'data-live-job-allow':j.id, 'data-ticket':tid, 'data-cmd':r.text, 'data-key':'live-job-allow'}, 'Allow without asking next time\u2026') : null,
        allow?.on ? h('span', {className:'meta', 'data-key':'live-job-allowed'}, 'Allowed without asking') : null,
        allow?.why ? h('span', {className:'meta', 'data-key':'live-job-asks'}, allow.why) : null));
  };
  // The quiet line under the last message, with the small Fresh start that opens today's Start choice.
  window.liveStoppedRow = function liveStoppedRow(r, tid) {
    const stamp = r.at && typeof time === 'function' ? time(r.at) : '';
    return h('div', {className:'live-stopped', role:'status', 'data-key':'live-stopped'},
      h('span', {className:'meta'}, 'The helper stopped' + (stamp ? ' · ' + stamp : '')),
      h('button', {type:'button', className:'btn ghost xs', 'data-live-fresh':tid, 'data-key':'live-fresh'}, 'Fresh start'));
  };
  // When the helper stopped: its newest saved conversation's last use.
  window.liveStoppedAt = id => liveStoppedLast(ticketNow(id))?.at || '';
  // A stable id per message, so a retry after a lost answer never queues it twice (the server keeps the ids).
  const sendIds = new Map();
  const idFor = (tid, text) => {
    const k = tid + '\u0001' + text;
    if (!sendIds.has(k)) sendIds.set(k, 'c' + Date.now().toString(36) + Math.random().toString(36).slice(2, 10));
    return sendIds.get(k);
  };
  const bangOk = () => { try { return localStorage.getItem(LIVE_BANG_OK_KEY) === '1'; } catch { return false; } };
  const bangSeen = () => { try { localStorage.setItem(LIVE_BANG_OK_KEY, '1'); } catch { /* private window: asked again next time */ } };
  // Send in a stopped pane: a "!" line runs here; anything else continues the helper (files first, as Send does).
  window.liveStoppedSend = async function liveStoppedSend(sess, message) {
    const files = Array.isArray(message.files) ? message.files : [];
    if (!files.length && String(message.text ?? '').trim() === '!') return {ok:false, text:LIVE_BANG_EMPTY};  // ORCH-6731
    const cmd = files.length ? null : liveBang(message.text);
    if (cmd !== null) {
      const refused = liveBangRefused(window.orchLogin);
      if (refused) return {ok:false, text:refused};
      if (liveBangAsksFirst(window.orchLogin) && !bangOk()) {  // once per browser: say where it runs; the second Send runs it (no typed words)
        bangSeen();
        return {ok:false, text:'This runs on this computer in the workspace folder, with your account. Press Send again to run it.'};
      }
      const r = await act('run.local', {ticket:sess.id, text:cmd}, {quiet:true});
      if (!r.ok) return {ok:false, text:r.text || 'It did not run. Try again.'};
      window.liveJobsLoad(sess.id, true);
      return {ok:true, text:''};
    }
    const on = () => liveStoppedOn(sess, message, files);
    return typeof chatSaidSend === 'function' ? chatSaidSend(sess.id, {...message, text:liveStoppedText(message.text)}, on) : on();  // ORCH-7040
  };
  async function liveStoppedOn(sess, message, files) {
    let text = liveStoppedText(message.text);
    if (files.length) {
      const kept = await ticketAttachFiles(sess.id, files);
      if (!kept.ok) return kept;
      text = ticketTalkText(text, kept.names);
    }
    if (window.liveNextRun(sess.id)) {
      const kept = await window.liveNextRunSend(sess.id, text);
      if (kept.ok) window.orch?.toast?.('Saved. It reads this when the next run starts.', 'ok');
      return kept.ok ? {ok:true, text:''} : {ok:false, dropFiles:files.length > 0, text:kept.text || 'Not saved. Try again.'};
    }
    const r = await act('run.continue', {ticket:sess.id, text, id:idFor(sess.id, text)}, {quiet:true});
    if (!r.ok) return {ok:false, dropFiles:files.length > 0, text:r.text || 'The helper did not start. Try again.'};
    sendIds.delete(sess.id + '\u0001' + text);
    if (typeof liveChatNote === 'function') liveChatNote(sess.id, text);
    const res = r.state?.continue_result;
    // the helper starts after this answer (ORCH-3531); a retry of a start that failed says so
    if (res?.state === 'failed') window.orch?.toast?.('The helper did not start. Your message waits on the ticket.', 'error');
    else window.orch?.toast?.(res?.state === 'queued' ? 'Your message waits. The helper starts with it when a helper place is free.' : 'The helper goes on with your message.', 'ok');
    if (typeof liveLayerFill === 'function') liveLayerFill();
    return {ok:true, text:''};
  }
  // ORCH-6731: Fresh start takes the words (and files) that wait in the stopped helper's box with it, as its Send says
  // ("Start fresh with this message instead."): they go onto the ticket first, then the helper starts and reads them.
  // A "!" line is for this computer, so it stays in the box. Returns the steps before the start, null = stop.
  const freshBox = id => (typeof liveMsgBoxes === 'object' ? liveMsgBoxes.get(id + ':stopped')?.composer : null) || null;
  const freshMaking = new Set(), freshMade = new Map();  // ticket id -> {sig, text}: files on the ticket already, their message not sent yet
  window.liveFreshBefore = async function liveFreshBefore(id, ops) {
    if (!freshOpen.has(id) || !ops.some(([op, a]) => op === 'run.start' && a.fresh)) return [];
    if (freshMaking.has(id)) return null;  // a second press while the files go up
    const words = String((typeof liveMsgDraft === 'object' && liveMsgDraft.get(id)) || '').trim();
    let files = freshBox(id)?.files?.() || [];
    if (!files.length && (!words || words === '!' || liveBang(words) !== null)) return [];
    if (files.some(f => f.failed || f.progress < 100)) { window.orch?.toast?.('Wait for the files to finish uploading.', 'error'); return null; }
    let text = liveStoppedText(words);
    const sig = JSON.stringify([text, files.map(f => [f.name, f.size, String(f.url || '').length])]);
    if (freshMade.get(id)?.sig === sig) return [['run.send', {ticket:id, text:freshMade.get(id).text}]];
    // long words go whole as a file, as the box's own Send does
    if (typeof TALK_TYPED_MAX === 'number' && text.length > TALK_TYPED_MAX) { files = [...files, window.UI.composerLongFile(text)]; text = ''; }
    if (files.length) {
      freshMaking.add(id);
      try {
        const kept = await ticketAttachFiles(id, files);
        if (!kept.ok) { window.orch?.toast?.(kept.text || 'The files were not added, so no helper started. Try again.', 'error'); return null; }
        text = ticketTalkText(text, kept.names);
        freshMade.set(id, {sig, text});
      } finally { freshMaking.delete(id); }
    }
    return [['run.send', {ticket:id, text}]];
  };
  // the message is on the ticket: the box is empty again
  window.liveFreshSent = function liveFreshSent(id, text) {
    freshMade.delete(id);
    freshBox(id)?.clear?.();
    if (window.oneDraft) window.oneDraft(id, ''); else if (typeof liveMsgDraft === 'object') liveMsgDraft.delete(id);
    if (typeof liveChatNote === 'function') liveChatNote(id, text);
  };
  // Fresh start: today's Start choice, in place of the stopped pane until the helper runs or the pane closes.
  const freshOpen = new Map();  // ticket id -> its run was seen not running since Fresh start opened
  window.liveFreshOpen = id => freshOpen.has(id);
  // a helper that runs again ends Fresh start: when it stops later its pane shows its chat again. A run list that
  // still says running from before the stop (it can lag the session list) does not end it at once.
  // the dock paints again when a pane's ticket gets its first saved conversation (the chat replaces the Start choice)
  window.liveStoppedKey = panes => {
    for (const [id, idle] of freshOpen) {
      const runs = state?.runs?.[id]?.running === true;
      if (runs && idle) freshOpen.delete(id);
      else if (!runs) freshOpen.set(id, true);
    }
    return [[...freshOpen.keys()], (Array.isArray(panes) ? panes : []).map(k => liveStoppedShows({id:k}, ticketNow(k)))];
  };
  document.addEventListener('click', async e => {
    const f = e.target.closest?.(LIVE_CHAT_PLACES + ' [data-live-fresh]');
    if (f) { freshOpen.set(f.dataset.liveFresh, state?.runs?.[f.dataset.liveFresh]?.running !== true); if (typeof liveLayerPaint === 'function') liveLayerPaint(); else if (typeof liveLayerFill === 'function') liveLayerFill(); return; }
    const back = e.target.closest?.(LIVE_CHAT_PLACES + ' [data-live-fresh-back]');
    if (back) { freshOpen.delete(back.dataset.liveFreshBack); if (typeof liveLayerPaint === 'function') liveLayerPaint(); return; }
    const b = e.target.closest?.(LIVE_CHAT_PLACES + ' [data-live-job-stop]');
    if (!b || b.disabled) return;
    b.disabled = true;
    const r = await act('run.local.stop', {ticket:b.dataset.ticket, job:b.dataset.liveJobStop}, {quiet:true});
    if (!r.ok) { b.disabled = false; window.orch?.toast?.(r.text || 'It did not stop. Try again.', 'error'); }
    window.liveJobsLoad(b.dataset.ticket, true);
  });
}
