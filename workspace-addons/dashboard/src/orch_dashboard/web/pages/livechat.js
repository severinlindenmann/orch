'use strict';
// The chat view of a ticket's session in Focus (ORCH-687, draft D feature 5): the helper's messages and the ticket's
// events as one plain conversation, oldest first, with the waiting question answered right above the message box.
// The helper's own words come from its real conversation where the tool keeps one (ORCH-2204, GET /api/talk/<ticket>:
// the newest turns of the session in use); the ticket adds the steps, questions, events and your messages around them.
// Where no conversation can be read, everything comes from the ticket the page already polls, and the chat says it is
// a summary, with Open terminal for the real screen.
//   step events     a done step ("Step 2 done: <its words>") at the time of its newest evidence
//   helper messages the one-line summary of a done step, with its links (pull request, address); a question the
//                   helper asked; a Chat or group line an agent wrote (chat_message)
//   your messages   the answer to a question; a Chat line a person wrote; a message sent to the helper (orch keeps it:
//                   run status sent_input, so it stays after a reload, ORCH-695), with the files it carried
//   other events    the helper started, stopped or finished, and a person moved the ticket
// The open question is not a message: the pane shows it as its question card (live-layer.js liveAskFill).
// Each pane chooses Chat or Terminal (its last lines until the terminal comes); the choice is kept per browser.
// where the one chat stands (ORCH-4701): the Live panel, a page's chat (pages/onechat.js), a Space's panes
const LIVE_CHAT_PLACES = ':is(#live-dock, [data-one-chat], [data-space-chat])';
const LIVE_CHAT_MAX = 60;       // rows kept, the newest
const LIVE_CHAT_TEXT = 600;     // characters of one message; a longer question reads in full on the ticket
const LIVE_CHAT_SAME = 10000;   // ms between a chat line and the queued copy of it, where the two have no linked id
const LIVE_VIEW_KEY = 'orch.live.view';
const LIVE_SEND_SLOW = 6000;    // ms a send may take before its line says the connection is slow (ORCH-3977)

// a line from the person's paired phone (helpers.js fromPhone); unknown = not the phone
const liveFromPhone = e => {
  const d = typeof window === 'object' && window.DashHelpers ? window.DashHelpers : typeof require === 'function' ? require('../helpers.js') : null;
  return !!d?.fromPhone?.(e);
};
function liveChatTime(at) {
  const ms = Date.parse(at || '');
  return Number.isFinite(ms) ? ms : NaN;
}
function liveChatCut(text) {
  const s = String(text ?? '').replace(/\s+\n/g, '\n').trim();
  return s.length > LIVE_CHAT_TEXT ? s.slice(0, LIVE_CHAT_TEXT - 1).trimEnd() + '…' : s;
}
// The same measure as the Chat page (pages/chat.js CHAT_LONG): over 280 characters or more than four lines.
function liveChatLong(text) {
  const s = String(text ?? '');
  return s.length > 280 || s.split(/\r?\n/).filter(l => l.trim()).length > 4;
}
function liveChatWho(by) {
  // a signed-in person acts under an id (human:pw.p_…, human:pr_…): their name, never the id (ORCH-6737)
  const d = typeof window === 'object' && window.DashHelpers ? window.DashHelpers : typeof require === 'function' ? require('../helpers.js') : null;
  if (d && /^human:/.test(String(by || ''))) by = 'human:' + d.personName(by, typeof state === 'object' ? state : null);
  const m = /^(?:human|agent):(.+)$/.exec(String(by || ''));
  return m ? m[1].charAt(0).toUpperCase() + m[1].slice(1) : '';
}
// The other events worth a line in a conversation, in plain words; every other history line stays on the ticket.
const LIVE_CHAT_STATUS = {review:'Review', done:'Done', active:'Working', todo:'To do', ready:'To do', blocked:'Blocked'};
function liveChatEvent(e) {
  const text = String(e.text || '').trim(), by = String(e.by || '');
  if (/^(?:[A-Z][\w.-]*(?: [A-Z][\w.-]*){0,2}|The (?:agent|helper)) started$/.test(text) || /^Automation started (?:an agent run|a helper)\b/i.test(text)) return 'The helper started';
  if (/finished the work and sent it to /i.test(text)) return 'The helper finished and sent it for review';
  if (/^The (?:agent|helper) stopped before the work was finished/i.test(text)) return 'The helper stopped before the work was finished';
  if (/^Sent the helper on\b/i.test(text)) return 'The helper was sent on: it had stopped with open steps';
  // ORCH-3273: a pull request or link the helper put on the ticket, and a pull request merged, in their place in the talk
  const ref = /^Added (?:link|reference) (https?:\/\/\S+)$/.exec(text);
  if (ref) { const pr = /\/pull\/(\d+)/.exec(ref[1]); return pr ? 'Pull request ' + pr[1] + ' is on the ticket' : 'A link was added to the ticket'; }
  const merged = /^Merged https:\/\/github\.com\/\S+?\/pull\/(\d+) with the group/.exec(text);
  if (merged) return 'Pull request ' + merged[1] + ' was merged';
  const st = /^Status \S+ -> (\S+)$/.exec(text);
  if (st && /^human:/.test(by) && LIVE_CHAT_STATUS[st[1]]) return 'Moved to ' + LIVE_CHAT_STATUS[st[1]] + ' by ' + (liveChatWho(by) || 'a person');
  return '';
}
// The links of a step's evidence that open by themselves: a pull request or an address (files come with the results).
function liveChatLinks(evidence) {
  return evidence.filter(v => v && (v.type === 'pr' || v.type === 'url') && /^https?:\/\//.test(String(v.ref || '')))
    .map(v => {
      const ref = String(v.ref), pr = /\/pull\/(\d+)/.exec(ref);
      return {href:ref, label:clean0(v.title) || (v.type === 'pr' ? (pr ? 'Pull request ' + pr[1] : 'Pull request') : ref.replace(/^https?:\/\//, '').slice(0, 60))};
    });
}
function clean0(s) { return typeof s === 'string' ? s.trim() : ''; }
// A message with files (ticketTalkText on the ticket page, the message box of a pane) ends with one line naming them:
// the words and the names come apart again, so the chat shows the files as small previews, not as that line.
const LIVE_CHAT_FILES = /(?:^|\n\n)I added (?:a file|\d+ files) to (?:this ticket|\.orch\/tickets\/t_[a-z0-9]+\/artifacts)(?:: ([^\n]+?))?\.(?: The voice note came without written words\.)? Read (?:it|them) (?:first|and carry on)\.$/;
function liveChatSplit(text) {
  const s = String(text ?? ''), m = LIVE_CHAT_FILES.exec(s);
  if (!m || !m[1]) return {text:s, files:[]};  // no names (a long message): the line stays as words
  return {text:s.slice(0, m.index).trim(), files:m[1].split(', ').map(x => x.trim()).filter(Boolean).slice(0, 10)};
}
// What the person sent: orch's own list (read or not) and, until orch lists it, what this page just sent (same words).
function liveChatMine(run, local) {
  const kept = Array.isArray(run?.sent_input) ? run.sent_input.filter(m => m && clean0(m.text) && Number.isFinite(liveChatTime(m.at))) : [];
  const said = new Set(kept.map(m => clean0(m.text)));
  // a line on its way (pending) is hidden only by the same words orch listed since its Send, not by an older "yes"
  const since = m => kept.some(k => clean0(k.text) === clean0(m.text) && liveChatTime(k.at) >= liveChatTime(m.at) - 5000);
  return [...kept, ...(Array.isArray(local) ? local : []).filter(m => m && (m.pending ? !since(m) : !said.has(clean0(m.text))))];
}
// Commands in a helper's words (ORCH-2203, draft D a): a ``` block of one line, a line that is only `code`, and a line
// starting with "!" (the helper's own way to say "run this in a shell"). Each gets "Run in terminal" in the chat. A
// ```bash block of several plain commands, one per line, is one command (ORCH-5216, liveCmdRow); any other block of
// several lines stays plain text: typing it would press Enter in the middle.
const LIVE_CMD_MAX = 1000;
const liveCmdOk = c => c.length > 0 && c.length <= LIVE_CMD_MAX && !/[\x00-\x1f\x7f]/.test(c);
// ORCH-5216: several commands in a row run as one line, each only when the one before it ended well ("a && b"). Only
// lines where that holds count: whole commands, with no ";", "||", "&", comment, here-document, open quote, line that
// goes on, or part of a loop or an if. Else '' and the block stays words. A block needs its shell name (```bash): one
// without may be what a command printed.
const LIVE_CMD_SHELL = /^```\s*(?:bash|sh|zsh|shell)\s*$/i;
const LIVE_CMD_PART = /^(?:[!$#%>{}()|&]|(?:if|then|elif|else|fi|for|while|until|do|done|case|esac|select|function)(?:\s|$)|[\w-]+\s*\(\))/;
// $'...' and quotes inside $(...) nest in ways this walk does not follow: such a block stays words.
const LIVE_CMD_DEEP = /\$'|\$\([^)]*["'`]/;
function liveCmdWhole(line) {
  if (!liveCmdOk(line) || LIVE_CMD_PART.test(line) || LIVE_CMD_DEEP.test(line)) return false;
  let quote = '';
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (quote === "'") { if (c === "'") quote = ''; continue; }
    if (c === '\\') { if (++i >= line.length) return false; continue; }
    if (quote) { if (c === quote) quote = ''; continue; }
    if (c === '"' || c === "'" || c === '`') { quote = c; continue; }
    if (c === ';' || (c === '#' && /\s/.test(line[i - 1] || ' ')) || line.startsWith('||', i) || line.startsWith('<<', i)) return false;
    if (c === '&') {
      if (line[i + 1] === '&') { i++; continue; }
      if (line[i - 1] !== '>' && line[i - 1] !== '<' && line[i + 1] !== '>') return false;  // 2>&1 and &> are fine
    }
  }
  return !quote && !/(?:&&|\|)$/.test(line);
}
function liveCmdRow(lines) {
  const row = lines.join(' && ');
  return lines.length > 1 && lines.every(liveCmdWhole) && liveCmdOk(row) ? row : '';
}
// [{t:'text', text} | {t:'cmd', text, lines?}] in order (lines: the commands of a row); a message with no command is
// one text part.
function liveChatParts(text) {
  const out = [], buf = [];
  const flush = () => { const t = buf.join('\n').trim(); buf.length = 0; if (t) out.push({t:'text', text:t}); };
  const lines = String(text ?? '').split('\n');
  for (let i = 0; i < lines.length; i++) {
    const ln = lines[i], line = ln.trim();
    const fence = /^```/.test(line);
    if (fence) {
      const end = lines.findIndex((x, j) => j > i && /^```\s*$/.test(x.trim()));
      if (end < 0) { buf.push(ln); continue; }
      const inner = lines.slice(i + 1, end).map(x => x.trim()).filter(Boolean);
      flush();
      const row = LIVE_CMD_SHELL.test(line) ? liveCmdRow(inner) : '';
      if (inner.length === 1 && liveCmdOk(inner[0])) out.push({t:'cmd', text:inner[0]});
      else if (row) out.push({t:'cmd', text:row, lines:inner});
      else if (inner.length) out.push({t:'text', text:lines.slice(i, end + 1).join('\n')});
      i = end;
      continue;
    }
    const code = /^`([^`]+)`$/.exec(line), bang = /^!(?!\[)\S/.test(line);  // "![words](picture)" is a picture, never a command
    const cmd = code ? code[1].trim() : bang ? line : '';
    if (cmd && liveCmdOk(cmd)) { flush(); out.push({t:'cmd', text:cmd}); } else buf.push(ln);
  }
  flush();
  return out;
}
// A ticket that repeats by itself: words for its next run are kept as a line on the ticket that its next helper reads
// first (automation roles.py looks for exactly this start). Every place of the chat shows them as your message.
const LIVE_NEXT_RUN = 'For the next run: ';
// What is typed: into a plain terminal a "!command" is just the command; the helper takes the "!" itself. Never Enter.
function liveCmdTyped(cmd, plain) { return plain ? String(cmd).replace(/^!\s*/, '') : String(cmd); }
const LIVE_TALK_TEXT = 4000;    // characters of one turn of the real conversation (the server cuts it too; Show all reads the rest)
// rows: {w: 'e' | 'h' | 'y', text, at, who?, links?}; me: the person looking ("human:<name>"), whose lines say You.
// talk: the real conversation ({available, turns:[{w, text, at}]}): its turns are the helper's words, so a step's
// one-line summary is left out (its links and results stay).
// events: lines the chat's people make (a workspace added or removed), as {at, text} (ticketchat.js tcMemberEvents).
function liveChatModel(t, me = '', sent = [], talk = null, services = [], events = []) {
  if (!t || typeof t !== 'object') return [];
  const rows = [], mine = by => !!by && by === me;
  const real = liveTalkReal(talk);
  const steps = Array.isArray(t.checklist) ? t.checklist.filter(c => c && typeof c === 'object') : [];
  // ORCH-3275: with the real conversation the ticket's steps are ONE plan that ticks (its done steps carry their
  // evidence as chips), placed where the helper made it; no separate "step done" rows
  if (real && steps.length) {
    const made = (Array.isArray(t.history) ? t.history : []).find(e => e && /^Added check c\d+$/.test(String(e.text || '')) && Number.isFinite(liveChatTime(e.at)));
    const first = made?.at || (talk.turns || []).map(x => x?.at).find(a => Number.isFinite(liveChatTime(a)));
    if (first) rows.push({w:'plan', text:steps.map(c => (c.done ? 'd' : c.wont_do ? 'w' : c.state === 'doing' ? 'g' : 'o') + (Array.isArray(c.evidence) ? c.evidence.length : 0) + ':' + c.text).join('|'), at:first});
  }
  // a run the automation started by itself (its result shows on the add-on's page; a failure asks a question)
  const last = t.ext?.automation?.last_run;
  if (typeof last === 'string' && Number.isFinite(liveChatTime(last))) rows.push({w:'e', text:'orch ran this ticket by itself on its repeat', at:last});
  for (const v of Array.isArray(services) ? services : []) {
    if (v && typeof v.id === 'string') rows.push({w:'svc', svc:v, text:v.id + ':' + v.state + ':' + JSON.stringify(v.health || v.question || ''), at:Number.isFinite(liveChatTime(v.since)) ? v.since : new Date().toISOString()});
  }
  if (!(real && steps.length)) steps.forEach((c, i) => {
    if (c.done !== true) return;
    const ev = Array.isArray(c.evidence) ? c.evidence.filter(v => v && typeof v === 'object') : [];
    const at = ev.map(v => v.at).filter(a => Number.isFinite(liveChatTime(a))).sort().pop() || c.done_at || '';
    if (!Number.isFinite(liveChatTime(at))) return;
    rows.push({w:'e', text:'Step ' + (i + 1) + ' done: ' + liveChatCut(c.text), at});
    const said = ev.find(v => clean0(v.summary));
    const links = liveChatLinks(ev);
    // a file the step proved or a check run is a result too: it shows as a widget inside the message (ORCH-687, ORCH-697)
    const made = ev.some(v => (v.type === 'file' && /^\.orch\/tickets\/[^/]+\/(evidence|artifacts)\//.test(String(v.ref || ''))) || (v.type === 'command' && (typeof v.exit === 'number' || v.output_tail)));
    const text = said && !real ? liveChatCut(said.summary) : '';
    if (text || links.length || made) rows.push({w:'h', text, at, links, step:typeof c.id === 'string' ? c.id : ''});
  });
  // ORCH-3274: an answered ask leaves one line at the time it was answered ("You answered: Keep · 14:55"); the open ones
  // are pinned above the message box (live-layer.js liveAskFill)
  const done = typeof livePinDone === 'function' ? livePinDone : typeof window === 'object' && window.livePinDone ? window.livePinDone
    : typeof module === 'object' && module.exports && typeof require === 'function' ? require('./livepinned.js').livePinDone : null;
  for (const q of Array.isArray(t.questions) ? t.questions : []) {
    if (!q || typeof q !== 'object') continue;
    // a question that no longer matters: one plain line, never "You answered: Taken back" (ORCH-4616, ORCH-4701)
    if (q.taken_back && typeof q.taken_back === 'object') {
      const at = q.taken_back.at || q.asked_at;
      if (Number.isFinite(liveChatTime(at))) rows.push({w:'e', text:'No longer needed: ' + liveChatCut(q.text) + (clean0(q.taken_back.reason) ? ' · ' + clean0(q.taken_back.reason) : ''), at});
      continue;
    }
    if (q.answer == null) continue;
    // ORCH-7008: a result finished with the card's Done: "Moved to Done by ..." says it, never a second line with Review's word
    if (/^(?:Close it|Done)\.?$/.test(clean0(q.answer)) && /^Check: /.test(String(q.text || ''))) continue;
    const line = done ? done(q, me) : null, said = clean0(q.answer);
    // an answer in the person's own words is their message, whole, with the question it answers (ORCH-4701)
    if (line && said.length > 60 && /^human:/.test(String(q.answered_by || '')) && q.card?.kind !== 'run') rows.push({w:'y', text:said, at:line.at, who:line.who, q:q.id, lead:line.text, ask:line.ask, phone:q.via === 'phone' ? clean0(q.device) || 'the phone' : ''});
    else if (line) rows.push(line);
  }
  for (const e of Array.isArray(t.history) ? t.history : []) {
    if (!e || typeof e !== 'object' || !Number.isFinite(liveChatTime(e.at))) continue;
    const by = String(e.by || '');
    // ORCH-4227: a report line in a space lead's chat (orch.spacelead) is a report card (pages/spacechat.js)
    if (e.report && typeof e.report === 'object' && typeof e.report.id === 'string') {
      rows.push({w:'r', report:e.report, text:liveChatCut(String(e.text || '').replace(/^Report: /, '')), at:e.at});
      continue;
    }
    if (e.chat_message === true && clean0(e.text)) {
      // O-19 (owner, 28 Nov): a helper's long chat line keeps its whole text (and its own short line when it gave
      // one), so the pane shows a short entry with Open message (pages/chat.js chatBody) instead of a silent cut
      // ORCH-4701: the row keeps its line (e): who wrote it, a phone or another workspace, and its pictures are drawn from it
      const person = /^human:/.test(by), phone = !person && liveFromPhone(e), long = !person && !phone && liveChatLong(e.text);
      const id = typeof e.id === 'string' ? {id:e.id} : {};
      rows.push(person || phone ? {w:'y', text:liveChatCut(e.text), at:e.at, who:phone ? 'Your phone' : mine(by) ? '' : liveChatWho(by), e, ...id}
        : {w:'h', text:liveChatCut(e.text), at:e.at, e, ...id, ...(long ? {full:String(e.text), ...(clean0(e.summary) ? {summary:clean0(e.summary)} : {})} : {})});
      continue;
    }
    if (/^human:/.test(by) && String(e.text || '').startsWith(LIVE_NEXT_RUN)) {
      rows.push({w:'y', text:String(e.text).slice(LIVE_NEXT_RUN.length), at:e.at, who:mine(by) ? '' : liveChatWho(by)}, {w:'e', text:'Saved for the next run', at:e.at});
      continue;
    }
    const line = liveChatEvent(e);
    if (line) rows.push({w:'e', text:line, at:e.at});
  }
  for (const x of Array.isArray(events) ? events : []) if (x && clean0(x.text) && Number.isFinite(liveChatTime(x.at))) rows.push({w:'e', text:clean0(x.text), at:x.at});
  // a Chat line a person wrote is also queued for the helper: it shows once, from the history. The two carry one id
  // (m_X on the ticket, p_X for the helper, chat.input_id). Lines from before that rule, and what this page just sent,
  // have no linked id: the same words at the same moment are the same message.
  const lines = (Array.isArray(t.history) ? t.history : []).filter(e => e && e.chat_message === true && /^human:/.test(String(e.by || '')));
  const ids = new Set(lines.map(e => String(e.id || '')).filter(x => x.startsWith('m_')).map(x => 'p_' + x.slice(2)));
  const twice = m => (typeof m.id === 'string' && ids.has(m.id))
    || lines.some(e => clean0(e.text) === clean0(m.text) && ((typeof m.id !== 'string' && !m.done) || Math.abs(liveChatTime(e.at) - liveChatTime(m.at)) < LIVE_CHAT_SAME));
  for (const m of Array.isArray(sent) ? sent : []) {
    if (!m || !clean0(m.text) || !Number.isFinite(liveChatTime(m.at)) || (!m.pending && twice(m))) continue;
    const part = liveChatSplit(m.text), who = m.by && !mine(m.by) ? liveChatWho(m.by) : '';
    // ORCH-3977: on its way it says Sending (Still sending once it takes long), through it says Sent until orch lists it
    const slow = m.pending && Date.now() - liveChatTime(m.at) > LIVE_SEND_SLOW;
    rows.push({w:'y', text:liveChatCut(part.text), at:m.at, sent:true, ...(m.pending ? {pending:true} : {}), ...(slow ? {slow:true} : {}),
      ...(!m.pending && m.done ? {done:true} : {}), ...(who ? {who} : {}), ...(part.files.length ? {files:part.files} : {})});
  }
  if (real) for (const x of talk.turns) {
    // ORCH-3564: a subagent the helper started is one small card (UI.subagent), never a "You" message
    if (x && x.w === 'n' && Number.isFinite(liveChatTime(x.at))) { rows.push(liveSubagentRow(x)); continue; }
    if (!x || (x.w !== 'h' && x.w !== 'y') || !Number.isFinite(liveChatTime(x.at))) continue;
    // ORCH-3273: an answer brings what the helper did before it (steps) and what came out (out)
    const did = x.w === 'h' && Array.isArray(x.steps) ? x.steps.filter(v => v && typeof v === 'object') : [];
    const out = x.w === 'h' && Array.isArray(x.out) ? x.out.filter(v => v && typeof v === 'object' && typeof v.kind === 'string') : [];
    if (!clean0(x.text) && !did.length) continue;
    const s = String(x.text ?? '').trim();
    rows.push({w:x.w, text:s.length > LIVE_TALK_TEXT ? s.slice(0, LIVE_TALK_TEXT - 1).trimEnd() + '…' : s, at:x.at, talk:true,
      ...(did.length ? {did, didMore:Number(x.steps_more) || 0} : {}), ...(out.length ? {out} : {}),
      ...(typeof x.cost === 'number' && x.cost > 0 ? {cost:x.cost, model:typeof x.model === 'string' ? x.model : ''} : {}),
      ...(x.long && typeof x.id === 'string' ? {long:true, turn:x.id} : {}), ...(x.working ? {working:true} : {})});
  }
  // oldest first; at the same moment the step goes before what the helper said about it (the order pushed)
  return rows.map((r, n) => [r, n]).sort((a, b) => (liveChatTime(a[0].at) - liveChatTime(b[0].at)) || (a[1] - b[1]))
    .map(x => x[0]).slice(-LIVE_CHAT_MAX);
}
// ORCH-4701: a line between two days ("Yesterday", "21 Dec"), and over the first row when the chat starts before today.
// day(at): the day's word, or '' when unknown.
function liveChatDays(rows, day, today = '') {
  const out = [];
  let was = today;
  for (const r of rows) {
    const word = Number.isFinite(liveChatTime(r.at)) ? day(r.at) : '';
    if (word && word !== was) out.push({w:'day', text:word, at:r.at});
    if (word) was = word;
    out.push(r);
  }
  return out;
}
// The real conversation counts when orch could read it and it has turns; else the chat is the ticket's summary.
function liveTalkReal(talk) {
  return !!(talk && talk.available === true && Array.isArray(talk.turns) && talk.turns.length);
}
// ORCH-3272: the rows of a stopped helper's chat: the commands run here (w 'j') and the stopped line (w 's') among the
// messages by time (the line goes last when its time is not known); the helper's rows before it are old.
function liveChatWith(rows, jobs) {
  if (!Array.isArray(jobs) || !jobs.length) return rows;
  return [...rows, ...jobs].map((r, n) => [r, n]).sort((a, b) => (liveChatTime(a[0].at) - liveChatTime(b[0].at)) || (a[1] - b[1])).map(x => x[0]).slice(-LIVE_CHAT_MAX);
}
// Nothing runs in a helper that was ended: a step that never got its answer is not "still running" any more.
function liveChatEnded(r) {
  if (!Array.isArray(r.did)) return r;
  const {working, ...rest} = r;
  return {...rest, did:r.did.map(s => s.state === 'running' ? {...s, state:'unknown'} : s)};
}
function liveChatStopped(rows, jobs, stopAt) {
  // the saved time is the start of the helper's last run: what its own conversation says after that came before the stop
  let at = Number.isFinite(liveChatTime(stopAt)) ? stopAt : '';
  if (at) for (const r of rows) if (r.w === 'h' && r.talk && liveChatTime(r.at) > liveChatTime(at)) at = r.at;
  const marked = rows.map(r => r.w === 'h' && (!at || liveChatTime(r.at) <= liveChatTime(at)) ? {...liveChatEnded(r), old:true} : r);
  const all = [...marked, ...(Array.isArray(jobs) ? jobs : [])];
  const sorted = all.map((r, n) => [r, n]).sort((a, b) => (liveChatTime(a[0].at) - liveChatTime(b[0].at)) || (a[1] - b[1])).map(x => x[0]);
  const line = {w:'s', at};
  if (!at) return [...sorted, line].slice(-LIVE_CHAT_MAX);
  const i = sorted.findIndex(r => liveChatTime(r.at) > liveChatTime(at));
  return (i < 0 ? [...sorted, line] : [...sorted.slice(0, i), line, ...sorted.slice(i)]).slice(-LIVE_CHAT_MAX);
}
// Chat or Terminal per session, kept per browser: {<session id>: 'term'}; chat is the default and is not stored.
function liveViewRead(store) {
  try {
    const v = JSON.parse(store?.getItem(LIVE_VIEW_KEY) || '{}');
    return v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).filter(([k, x]) => k && x === 'term').slice(-50)) : {};
  } catch { return {}; }
}
function liveViewWrite(store, views) {
  try { store?.setItem(LIVE_VIEW_KEY, JSON.stringify(views)); } catch { /* private window: the choice lasts this page */ }
}
// ORCH-3564: one subagent card's row from the server's turn {w:'n', ...} (orch_dashboard/notices.py)
function liveSubagentRow(x) {
  const str = v => typeof v === 'string' ? v : '';
  const tech = x.tech && typeof x.tech === 'object' ? Object.fromEntries(['task', 'tool', 'file', 'note'].filter(k => str(x.tech[k])).map(k => [k, x.tech[k]])) : null;
  return {w:'n', at:x.at, end:str(x.end), since:str(x.since), name:str(x.name), engine:str(x.engine), state:str(x.state),
    teaser:str(x.teaser), text:str(x.text), ...(tech && Object.keys(tech).length ? {tech} : {}),
    sub:str(x.key) || str(x.tech?.tool) || str(x.tech?.task) || str(x.at)};
}
// A command gets Run here only in the words of this workspace's own helper, written on this computer (ORCH-4701,
// security review). The server says so on the line (made_here: data.py mark_made_here, the core's own record); a line
// without the mark is text: from another workspace, the relay, the phone, another computer through sync. On top of it,
// never a line named like a member of the shared chat, also one that left.
function liveOwnHelper(e, g) {
  const by = String(e?.by || '');
  if (e?.made_here !== true || !/^agent:./.test(by) || /^agent:(relay|sync)\b/i.test(by) || ['relay', 'phone'].includes(e.via)) return false;
  const name = by.slice(6).trim().toLowerCase();
  return !(Array.isArray(g?.members) ? g.members : []).some(m => m && !m.host && String(m.name || '').trim().toLowerCase() === name);
}
// The parts of a row's words: commands only from such a line or from the helper's own conversation (r.talk). Anything
// else (a step's result line, a row with no known writer) is text.
function liveRowParts(r, text, g) { return (r.e ? liveOwnHelper(r.e, g) : r.talk === true) ? liveCmdParts(text) : [{t:'text', text}]; }
// ---- Run here (ORCH-4307, owner picked draft A on ORCH-4303): a command in a helper's message runs in a small
// terminal right under it. These are the plain parts the page draws from (tested in tests/live_chat.test.js).
// The parts of a helper's words with each command marked when the helper offers it only as a fallback: the words
// right before it start with "If ..." or say "only if" (it gets a quiet label and an outlined button, never the
// look of the next step).
function liveCmdParts(text) {
  const parts = liveChatParts(text);
  return parts.map((p, i) => {
    if (p.t !== 'cmd') return p;
    const before = i > 0 && parts[i - 1].t === 'text' ? parts[i - 1].text.trim().split('\n').filter(x => x.trim()).pop() || '' : '';
    const last = before.split(/(?<=[.!?])\s+/).pop() || '';
    return /\bonly if\b/i.test(before) || /^\W*if\b/i.test(last) ? {...p, fallback:true} : p;
  });
}
// A helper's long chat line is folded (O-19) by its words only: its commands never hide in the fold (ORCH-5216). fold:
// the words are long, so the commands stand under the fold; else the whole line shows, its commands in place.
// parts: from liveRowParts, so only this ticket's own helper gets commands (ORCH-4701).
function liveChatFold(r, parts) {
  const words = parts.filter(p => p.t === 'text').map(p => p.text).join('\n');
  return {fold:!!r.full && liveChatLong(words), parts};
}
// The one plain line above the terminal: what the command changes, read before Enter (orch did not check it).
const LIVE_HERE_PASSWORD = /(^|[\s;&|(])(sudo|doas|su|ssh|passwd)(\s|$)/;
// count: how many commands run in a row (ORCH-5216)
function liveHereSay(cmd, running = false, count = 1) {
  return LIVE_HERE_PASSWORD.test(String(cmd)) ? 'It may change this computer and ask for your password. Type it only in the terminal line below: orch does not keep it and the helper does not see it.'
    : count > 1 ? (running ? 'orch did not check these commands. They run in the terminal below: Stop ends them.'
      : 'orch did not check these commands: read them, then press Enter once in the terminal below.')
    : running ? 'orch did not check this command. It runs in the terminal below: Stop ends it.'
    : 'orch did not check this command: read it, then press Enter in the terminal below.';
}
// Which Run here job shows under which command: each job under the newest message with the same command that came
// before the click, so the same command in two messages keeps its own runs. blocks [{key, cmd, at}], jobs as
// liveJobRows gives them ({at, text, job}); returns Map key -> the newest job row.
function liveHereMatch(blocks, jobs) {
  const out = new Map(), t = x => { const n = Date.parse(x || ''); return Number.isFinite(n) ? n : 0; };
  for (const j of (Array.isArray(jobs) ? jobs : []).filter(j => j?.job?.kind === 'here')) {
    let best = null;
    for (const b of blocks) if (b.cmd === j.text && t(b.at) <= t(j.at) + 1000 && (!best || t(b.at) >= t(best.at))) best = b;
    if (!best) continue;
    const had = out.get(best.key);
    if (!had || t(j.at) >= t(had.at)) out.set(best.key, j);
  }
  return out;
}
// How a Run here ended, in plain words: {st: done|failed|stopped, line, why?}. hm(iso) gives the time of day; count: how
// many commands ran in a row (ORCH-5216).
function liveHereEnd(job, hm, count = 1) {
  const at = hm(job.ended || job.at), lines = (Array.isArray(job.lines) ? job.lines : []).map(String).filter(x => x.trim());
  if (job.state === 'done') return {st:'done', line:'Ran at ' + at + ' \u00b7 exit 0'};
  if (job.state === 'stopped') return /^Not run/.test(job.why || '') ? {st:'stopped', line:'Not run: the terminal closed before Enter'}
    : {st:'stopped', line:'Stopped at ' + at, note:'Stopped before it finished. The helper is told how it ended.'};
  const last = lines.length ? lines[lines.length - 1].slice(0, 160) : '';
  return {st:'failed', line:'Ran at ' + at + (job.exit != null ? ' \u00b7 exit ' + job.exit : ''),
    why:(count > 1 ? 'One of them did not work, so the ones after it did not run' : 'It did not work') + (last ? ': ' + last : '.') + (last && !/[.!?]$/.test(last) ? '.' : '') + ' The helper is told how it ended and answers here.'};
}
// ORCH-6475 (#5798): a page the helper serves is on an address of the workspace's computer. Open from anywhere else,
// its row has no link (it would open the viewer's own 127.0.0.1), only the address and where it runs.
function liveServedRow(url, origin) {
  if (globalThis.OrchPlaces?.isLocal(origin) === true) return {kind:'preview', href:url};
  return {kind:'preview', href:'', name:url.replace(/^https?:\/\//, '').replace(/\/$/, ''), meta:'Runs on the workspace\'s computer'};
}

// --- the page ---
let liveViews = null;
const liveChatSent = new Map();  // messages sent from this page, per session, until the page reloads
const liveTalk = new Map();      // ticket id -> {at, data, busy}: the real conversation, read again every few seconds
const LIVE_TALK_EVERY = 4000;
// ORCH-4701: the chat comes along on every page, so a chat where nothing happens must not read every few seconds (perf
// check, idle Home minute). It reads fast for a minute after something moved: the helper's session (its screen, its
// state), the ticket, a message sent from here, a switch between Chat and Terminal, or a read that brought something new. The page has the sessions list
// anyway (livesessions.js), and a change of it draws the chat again, which reads at once.
const LIVE_READ_QUIET = 60000, LIVE_QUIET_AFTER = 60000;
const liveMoved = new Map();     // ticket id -> when something last moved
const liveMoveSig = new Map();   // ticket id -> what its session and ticket looked like at the last look
function liveMoveLook(id) {
  const st = typeof state === 'object' && state ? state : {}, run = st.runs?.[id] || null;
  const {idle_seconds, closes_in_seconds, open_seconds, ...sess} = (typeof window === 'object' && window.LiveSessions?.get?.(id)) || {};  // the counters move by themselves
  if (/^Nothing running/.test(sess.detail || '')) delete sess.detail;  // a counter too: "Nothing running for 5 min"
  const t = (Array.isArray(st.tickets) ? st.tickets : []).find(x => x?.id === id);
  return JSON.stringify([sess, run && [run.running, run.live?.state], t?.updated_at]);
}
function liveReadEvery(id, now = Date.now()) {
  const sig = liveMoveLook(id), was = liveMoveSig.get(id);
  // the sessions list comes a moment after the page: until then there is nothing to compare with (its arrival is no move)
  if (typeof window !== 'object' || window.LiveSessions?.ready !== false) liveMoveSig.set(id, sig);
  if (was !== undefined && was !== sig && liveMoveSig.get(id) === sig) liveMoved.set(id, now);  // the first look is no change
  return liveMoved.has(id) && now - liveMoved.get(id) < LIVE_QUIET_AFTER ? LIVE_TALK_EVERY : LIVE_READ_QUIET;
}
// was and now: the answer before and this one; the first answer is not news.
function liveReadNews(id, was, now) {
  if (was && now && JSON.stringify(was) !== JSON.stringify(now)) liveMoved.set(id, Date.now());
}
// ORCH-3977: a read that hangs (a bad connection) is given up after this, so the next one can go; the chat keeps what
// it shows. The server answers an unchanged conversation with 304 and no body (no-cache: the browser asks with its tag).
const LIVE_TALK_WAIT = 15000;
function liveTalkLoad(id, box) {
  const hit = liveTalk.get(id);
  if (hit && (hit.busy || Date.now() - hit.at < liveReadEvery(id))) return;
  // only a ticket id has a conversation to read (the server answers 404 to anything else): the chat is the summary
  if (!/^t_[a-z0-9]{6,16}$/.test(String(id))) { liveTalk.set(id, {at:Date.now(), data:{available:false, turns:[]}, busy:false}); return; }
  liveTalk.set(id, {at:Date.now(), data:hit?.data || null, busy:true});
  const stop = typeof AbortController === 'function' ? new AbortController() : null;
  const limit = stop ? setTimeout(() => stop.abort(), LIVE_TALK_WAIT) : null;
  fetch('/api/talk/' + encodeURIComponent(id), {cache:'no-cache', ...(stop ? {signal:stop.signal} : {})})
    .then(r => r.ok ? r.json() : null).catch(() => null).then(data => {
    if (limit) clearTimeout(limit);
    liveReadNews(id, hit?.data, data);
    // a failed read keeps what the chat shows; the first one shows the summary
    liveTalk.set(id, {at:Date.now(), data:data && typeof data === 'object' ? data : hit?.data || {available:false}, busy:false});
    // the box asked for, or when a redraw (a reload's first state, a status change) replaced it while orch read, the
    // one on the page now (ORCH-2661: the answer landed on the old box, the label came only with the next change)
    const now = liveChatBoxNow(id, box);
    if (now && !now.hidden) liveChatFill(now);
    liveTalkAgain(id, now);
  });
}
// ORCH-3977: the next read comes by itself while the session's chat is on the page, shown or behind the terminal (a
// redraw of the layer came only when the session list changed: a quiet helper's chat stood still); none while the
// tab is not looked at, and none once the pane is closed.
const liveTalkNext = new Map();
function liveTalkAgain(id, box) {
  if (typeof setTimeout !== 'function') return;
  clearTimeout(liveTalkNext.get(id));
  if (!box) { liveTalkNext.delete(id); return; }
  liveTalkNext.set(id, setTimeout(() => {
    liveTalkNext.delete(id);
    const now = liveChatBoxNow(id, box);
    if (!now) return;
    if (typeof document === 'object' && document.visibilityState === 'hidden') return liveTalkAgain(id, now);
    // not due yet (a quiet chat, ORCH-4701): look again soon without asking the server, so what moves meanwhile is read at once
    const hit = liveTalk.get(id);
    if (hit && !hit.busy && Date.now() - hit.at < liveReadEvery(id)) return liveTalkAgain(id, now);
    if (!now.hidden) liveChatFill(now); else liveTalkLoad(id, now);
  }, LIVE_TALK_EVERY + 50));
}
// The chat box of this session on the page now: the one asked for while it is still there, else its newest copy.
function liveChatBoxNow(id, box) {
  if (box?.isConnected) return box;
  if (typeof document !== 'object' || !document.querySelectorAll) return null;
  const all = [...document.querySelectorAll('[data-live-chat]')].filter(b => b.dataset.liveChat === String(id));
  return all[all.length - 1] || null;
}
function liveViewsNow() {
  if (!liveViews) liveViews = liveViewRead(typeof liveLayerStore === 'function' ? liveLayerStore() : null);
  return liveViews;
}
function liveViewOf(id) { return liveViewsNow()[id] === 'term' ? 'term' : 'chat'; }
function liveViewSet(id, view) {
  liveMoved.set(id, Date.now());  // the person looks at it now: read fast, also behind the terminal (ORCH-4701)
  const v = {...liveViewsNow()};
  if (view === 'term') v[id] = 'term'; else delete v[id];
  liveViews = v;
  liveViewWrite(typeof liveLayerStore === 'function' ? liveLayerStore() : null, v);
}
// "Run in terminal" (ORCH-2203): types the command into the helper of this pane, into an open plain terminal (a new one
// when none is open) or into a new plain terminal; the person presses Enter. Every refusal says what to do.
// A terminal opened for one command (a run card, Run here: `command`) is never the one to type another into (ORCH-7015).
const liveTermsPlain = () => liveTermsOpen().filter(x => x.command !== true);
const liveTermsOpen = () => (Array.isArray(state?.sessions) ? state.sessions : []).filter(x => x && x.kind === 'terminal' && x.open === true && typeof x.id === 'string');
async function liveRunIn(to, tid, cmd) {
  const say = (t, kind) => window.orch?.toast?.(t, kind);
  if (!window.LiveTerm?.send) return say('The terminal is not ready. Reload the page and try again.', 'error');
  if (to !== 'helper') {
    const r = await liveRunPlain(cmd);
    if (r.ok) say('Typed into the plain terminal. Press Enter to run it.', 'ok');
    else if (r.text && !r.told) say(r.text, 'error');
    return;
  }
  const live = typeof liveLayerSession === 'function' ? liveLayerSession(tid) : null;
  if (live && live.running === false) return say('This helper is not running. Start it, then run the command.', 'error');
  const r = await window.LiveTerm.send(tid, liveCmdTyped(cmd, false), {plain:false});
  if (r.ok) say('Typed into the helper. Press Enter to run it.', 'ok');
  else if (r.text && !r.status) say(r.text, 'error');
}
// The workspace's one plain terminal (ORCH-3197, also a run card's Run in terminal): opened, or started again when it
// was closed (session.new goes to the one that is on), shown in the live layer, and the command typed there (never
// Enter). Resolves {ok, id} or {ok:false, text, told} (told: the terminal already said why in a toast).
async function liveRunPlain(cmd) {
  if (!window.LiveTerm?.send) return {ok:false, text:'The terminal is not ready. Reload the page and try again.'};
  let id = liveTermsPlain().map(x => x.id)[0] || '';
  if (!id) {
    const r = await act('session.new', {kind:'terminal'}, {quiet:true});
    if (!r.ok) return {ok:false, text:r.text || 'The terminal did not start. Try again.'};
    await window.LiveSessions?.refresh?.();
    id = liveTermsPlain().map(x => x.id)[0] || '';
  }
  if (!id) return {ok:false, text:'The terminal is not listed yet. Open it from New and try again.'};
  const r = await window.LiveTerm.send(id, liveCmdTyped(cmd, true), {plain:true});
  return r.ok ? {ok:true, id} : {ok:false, text:String(r.text || 'The terminal did not take it. Try again.'), told:!!r.status};
}
function liveChatNote(id, text, o = {}) {  // shows at once; orch's own list takes over on the next poll
  const list = liveChatSent.get(id) || [], item = {text, at:new Date().toISOString(), ...(o.pending ? {pending:true} : {}), ...(o.done ? {done:true} : {})};
  list.push(item);
  liveChatSent.set(id, list.slice(-20));
  liveMoved.set(id, Date.now());  // an answer comes soon: read fast (ORCH-4701)
  return item;
}
// ORCH-3929: the line shown at Send (dimmed, "Sending") is dropped when the send failed (the box gets the words back)
function liveChatDrop(id, item) {
  const list = liveChatSent.get(id) || [];
  liveChatSent.set(id, list.filter(x => x !== item));
}
// Chat | Terminal in a ticket pane's header (draft D's segmented switch)
function liveViewSwitch(sess) {
  if (!sess || sess.kind) return null;
  const view = liveViewOf(sess.id), b = (v, word) => h('button', {type:'button', className:'btn sm', 'data-live-view':v, 'data-session':sess.id,
    'data-key':'live-view-' + v, 'aria-pressed':String(view === v)}, word);
  return h('span', {className:'segmented live-view', role:'group', 'aria-label':'View'}, b('chat', 'Chat'), b('term', 'Terminal'));
}
// The log the fill writes into; empty until the first fill
function liveChatBox(sess, label) {
  if (!sess || sess.kind) return null;
  return h('div', {className:'live-chat', 'data-live-chat':sess.id, role:'log', 'aria-label':'Messages and ticket events of ' + label, tabindex:'0',
    hidden:liveViewOf(sess.id) !== 'chat'});
}
const LIVE_CHAT_PIC = /\.(png|jpe?g|gif|webp)$/i;
// The files a sent message carried, as small previews: a picture's thumbnail or a file chip; a click opens the big preview.
function liveChatFiles(tid, names) {
  if (!names?.length || !tid) return null;
  return h('div', {className:'live-chat-files', role:'group', 'aria-label':names.length === 1 ? '1 file' : names.length + ' files'}, names.map(n => {
    const src = typeof fileUrl === 'function' ? fileUrl(tid, 'artifacts', n) : '';
    return h('button', {type:'button', className:'live-chat-file', 'data-live-file':n, 'data-ticket':tid, title:n, 'aria-label':'Open ' + n},
      LIVE_CHAT_PIC.test(n) && src ? h('img', {src, alt:'', loading:'lazy'}) : (k => { if (typeof window === 'object' && window.icon) k.innerHTML = window.icon('file', 16); return k; })(h('span', {className:'live-chat-kind', 'aria-hidden':'true'})),
      h('span', {className:'live-chat-fname'}, n));
  }));
}
// A suggested command (ORCH-4307, draft A): Run here opens a small terminal right under it with the command typed,
// the person presses Enter there; the menu keeps Type into the side terminal. What it shows is exactly what runs (a
// helper's "!" is its own shell mark: never shown, never run). at: when the message came (which runs are its own);
// fallback: the helper offers it only if the one before did not work.
// lines: the commands of a row (ORCH-5216): shown one per line with the "&&" that joins them, run as one.
const liveCmdCode = (cmd, lines) => { const s = lines?.length > 1 ? lines.join(' &&\n') : cmd; return window.FileViewer?.linkText ? window.FileViewer.linkText(s) : s; };
function liveCmdBlock(cmd, tid, old = false, at = '', fallback = false, lines = null) {
  const shown = liveCmdTyped(cmd, true);
  // ORCH-3272: from before the stop: greyed, nothing to run it with (the helper it belonged to is gone)
  if (old) return h('div', {className:'live-cmd is-old', 'data-key':'live-cmd-old'}, h('code', {}, lines?.length > 1 ? lines.join(' &&\n') : shown), h('span', {className:'meta'}, 'From before the stop'));
  const wrap = h('div', {className:'live-here', 'data-live-here':tid + '\u0001' + (at || '') + '\u0001' + shown, 'data-ticket':tid, 'data-cmd':shown, 'data-at':at || '',
    ...(fallback ? {'data-fallback':'1'} : {})});
  if (lines?.length > 1) wrap.liveLines = lines;
  liveHereDraw(wrap);
  return wrap;
}
const liveHereClicked = new Map();   // block key -> {state: opening|opened|error, job, terminal, error, seen}
const liveHereOut = new Set();       // block keys whose output the person opened
const liveHereHosts = new Map();     // job id -> the host its window's live screen is mounted in (kept across redraws)
// Run here needs the live terminal and the owner's own sign-in (the same rule as a card's Run in terminal, ORCH-3863)
const liveHereCan = () => !(typeof snapshot !== 'undefined' && snapshot) && !!window.LiveTerm?.mount
  && !(typeof runCardLinkOnly === 'function' && runCardLinkOnly());
const liveHereHm = iso => { const d = new Date(iso || Date.now()); return isNaN(d) ? '' : String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); };
const liveHereIcon = (name, cls) => { const k = h('span', {className:'live-here-mark' + (cls ? ' ' + cls : ''), 'aria-hidden':'true'}); if (typeof window === 'object' && window.icon) k.innerHTML = window.icon(name, 16); return k; };
// The job shown under this block: what the jobs list says, or the window this page just opened (until the list has it)
function liveHereJob(wrap) {
  const key = wrap.dataset.liveHere, c = liveHereClicked.get(key), j = wrap.liveJob || null;
  if (c?.state === 'opened') {
    if (j && j.job.id === c.job) { c.seen = true; return j; }
    if (!c.seen && Date.now() - c.at < 20000) return {at:new Date(c.at).toISOString(), text:wrap.dataset.cmd, job:{id:c.job, kind:'here', state:'waiting', terminal:c.terminal, folder:'', lines:[]}};
    liveHereClicked.delete(key);  // the window closed before Enter (nothing ran): Run here again
  }
  return j;
}
// The live screen is mounted only for the workspace's open plain terminal (never a helper's or another session a job
// record names: the record lives in the workspace), and typing in it starts at once only for the window this page
// opened with the person's own click; any other is shown to watch, typing needs a click into it.
function liveHereHost(job, id, mine) {
  let host = liveHereHosts.get(job);
  if (host) return host;
  const wait = h('div', {className:'term-b'}, h('div', {}, 'Opening the terminal\u2026'));
  host = h('div', {className:'run-term-live'}, wait);
  for (const [k, x] of liveHereHosts) if (!x.isConnected) liveHereHosts.delete(k);
  liveHereHosts.set(job, host);
  const tryMount = n => {
    if (liveHereHosts.get(job) !== host) return;
    if (!host.isConnected) { if (n < 100) setTimeout(() => tryMount(n + 1), 100); return; }
    let ok = false;
    try { ok = !!window.LiveTerm.mount(host, id, 'the terminal', true); } catch (e) { ok = false; }
    if (ok) {
      if (wait.parentNode === host) wait.remove();
      if (typeof mounts === 'object' && mounts) mounts.set(host, {runTerm:true, update() {}, destroy() {}});  // a page redraw leaves it alone
      if (mine) window.LiveTerm.want(id);  // typing in it at once: the person's own click here opened it
    } else if (n < 20) setTimeout(() => tryMount(n + 1), 250);
    else host.replaceChildren(h('div', {className:'term-b'}, h('div', {}, 'This terminal shows in another pane. Close it there to see it here.')));
  };
  setTimeout(() => tryMount(0), 0);
  return host;
}
// Draws one block: the command with Run here, then (opened) the plain line, the terminal with Stop in its header,
// then (ended) one line with Show output. Drawn again only when what it shows changed (the terminal host is kept).
function liveHereDraw(wrap) {
  const key = wrap.dataset.liveHere, tid = wrap.dataset.ticket, cmd = wrap.dataset.cmd, c = liveHereClicked.get(key);
  const row = liveHereJob(wrap), job = row?.job || null, open = liveHereOut.has(key), can = liveHereCan();
  const live = !!job && (job.state === 'waiting' || job.state === 'running'), opening = c?.state === 'opening';
  const shows = !!job?.terminal && liveTermsOpen().some(x => x.id === job.terminal);  // the plain terminal is open
  const sig = [can, opening, c?.state === 'error' ? c.error : '', job ? [job.id, job.state, job.exit, (job.lines || []).length, job.terminal, shows].join('/') : '', open].join('\u0001');
  if (wrap.liveHereSig === sig) return;
  wrap.liveHereSig = sig;
  const fallback = wrap.dataset.fallback === '1', ended = !!job && !live;
  wrap.dataset.state = opening ? 'opening' : live ? job.state : ended ? job.state : 'idle';
  const kids = [];
  if (fallback) kids.push(h('span', {className:'meta live-here-if'}, 'Only if needed: read the line above first'));
  const count = wrap.liveLines?.length || 1;
  if (count > 1) kids.push(h('span', {className:'meta live-here-if', 'data-live-row':String(count)}, count + ' commands, one after the other. It stops at the first that fails.'));
  const side = h('button', {type:'button', className:'btn ghost sm', role:'menuitem', 'data-live-run':'plain', 'data-ticket':tid, 'data-cmd':cmd, 'data-key':'live-run-plain'}, 'Type into the side terminal');
  let acts = null;
  if (!live && !opening) {
    const kind = ended || fallback ? 'outline' : 'primary';
    const menu = h('details', {className:'menu live-run'}, h('summary', {className:'btn ' + kind + ' sm icon', 'aria-label':'More ways to run it', 'data-key':'live-run'}, '\u25be'),
      h('div', {className:'menu-pop', role:'menu', 'aria-label':'Where to run it'},
        can ? h('button', {type:'button', className:'btn ghost sm', role:'menuitem', 'data-live-here-run':'1', 'data-key':'live-here-menu'}, 'Run here') : null, side));
    acts = can ? h('span', {className:'live-runbtns'}, h('button', {type:'button', className:'btn ' + kind + ' sm', 'data-live-here-run':'1', 'data-key':'live-here-run'}, ended ? 'Run again' : 'Run here'), menu)
      : h('details', {className:'menu live-run'}, h('summary', {className:'btn primary sm', 'data-key':'live-run'}, 'Run in terminal \u25be'),
        h('div', {className:'menu-pop', role:'menu', 'aria-label':'Where to type it'}, side));
  }
  kids.push(h('div', {className:'live-cmd'}, h('code', {}, liveCmdCode(cmd, wrap.liveLines)), acts));
  if (live || opening) {
    kids.push(h('p', {className:'live-here-say'}, liveHereIcon(LIVE_HERE_PASSWORD.test(cmd) ? 'lock' : 'shield'), h('span', {}, liveHereSay(cmd, job?.state === 'running', count))));
    const running = job?.state === 'running', right = h('span', {className:'run-right', role:'status'});
    if (opening) right.append(h('span', {className:'spinner'}), h('span', {}, 'Opening\u2026'));
    else right.append(h('span', {}, running ? 'Running' : 'Waiting for your Enter'),
      h('button', {type:'button', className:'btn ghost xs', 'data-live-here-stop':job.id, 'data-key':'live-here-stop', 'aria-label':count > 1 ? 'Stop these commands' : 'Stop this command'}, 'Stop'));
    const folder = job?.folder || '';
    kids.push(h('div', {className:'term run-out run-term' + (running ? '' : ' is-waiting'), role:'group', 'aria-label':'Terminal in this chat'},
      h('div', {className:'term-h'}, h('span', {className:'live-here-where'}, 'Terminal in this chat' + (folder ? ' \u00b7 ' + folder : '')), right),
      shows ? liveHereHost(job.id, job.terminal, c?.state === 'opened' && c.job === job.id) : h('div', {className:'term-b'}, h('div', {className:'c'}, '$ ' + cmd + ' \u258d'))));
    if (!running && !opening) kids.push(h('p', {className:'meta live-here-help'}, 'Typed, not run yet. Click into the terminal and press Enter to run it.'));
  }
  if (ended) {
    const end = liveHereEnd(job, liveHereHm, count), line = h('p', {className:'live-here-ran', 'data-st':end.st, role:'status'},
      liveHereIcon(end.st === 'done' ? 'check' : end.st === 'failed' ? 'x' : 'minus'), h('span', {}, end.line));
    if ((job.lines || []).length) line.append(h('button', {type:'button', className:'btn ghost sm', 'data-live-here-out':'1', 'aria-expanded':String(open), 'data-key':'live-here-out'}, open ? 'Hide output' : 'Show output'));
    kids.push(line);
    if (end.why) kids.push(h('p', {className:'run-help run-error', role:'alert'}, end.why));
    if (end.note) kids.push(h('p', {className:'meta live-here-help'}, end.note));
    if (open && (job.lines || []).length) kids.push(h('pre', {className:'live-job-out', tabindex:'0', 'aria-label':'What it printed'}, typeof liveJobText === 'function' ? liveJobText(job.lines) : job.lines.join('\n')));
  }
  if (c?.state === 'error') kids.push(h('p', {className:'run-help run-error', role:'alert'}, c.error));
  wrap.replaceChildren(...kids);
}
// After the chat is drawn and on every read of the jobs: each Run here job goes under its own command.
function liveHereSync(box, tid) {
  const blocks = [...box.querySelectorAll('[data-live-here]')];
  if (!blocks.length) return;
  const all = typeof window === 'object' && typeof window.liveJobsFor === 'function' ? window.liveJobsFor(tid) : [];
  const got = liveHereMatch(blocks.map(b => ({key:b.dataset.liveHere, cmd:b.dataset.cmd, at:b.dataset.at})), all);
  for (const b of blocks) { b.liveJob = got.get(b.dataset.liveHere) || null; liveHereDraw(b); }
}
// Stop in the terminal's header: Ctrl+C into this command's own window (op chat.term.stop), never another window
async function liveHereStop(wrap, b) {
  b.disabled = true;
  const r = await act('chat.term.stop', {ticket:wrap.dataset.ticket, job:b.dataset.liveHereStop}, {quiet:true});
  if (!r.ok) { b.disabled = false; window.orch?.toast?.(String(r.text || 'It did not stop. Press Ctrl+C in the terminal.').slice(0, 300), 'error'); }
  window.liveJobsLoad?.(wrap.dataset.ticket, true);
}
// The person's click: typing into the plain terminal is the owner's setting, turned on by this click (as a card's
// Run in terminal); then the core opens the window with the command waiting for Enter (op chat.term).
async function liveHereRun(wrap) {
  const key = wrap.dataset.liveHere, tid = wrap.dataset.ticket, cmd = wrap.dataset.cmd;
  if (liveHereClicked.get(key)?.state === 'opening') return;
  liveHereClicked.set(key, {state:'opening', at:Date.now()});
  liveHereAt.set(tid, key);
  liveHereDraw(wrap);
  const fail = text => { liveHereClicked.set(key, {state:'error', error:String(text || 'The terminal did not open. Try again.').slice(0, 300), at:Date.now()}); liveHereDraw(wrap); };
  if (state?.settings?.terminal_typing_on !== true) {
    const t = await act('terminal-typing.set', {on:true}, {quiet:true});
    if (!t.ok) return fail(t.text || 'Typing did not turn on.');
    if (state?.settings) state.settings.terminal_typing_on = true;
  }
  const r = await act('chat.term', {ticket:tid, text:cmd}, {quiet:true});
  const res = r.ok ? r.state?.term_result : null;
  if (!res?.terminal) return fail(r.text || 'The terminal did not open. Use Type into the side terminal instead.');
  liveHereClicked.set(key, {state:'opened', job:res.job, terminal:res.terminal, at:Date.now()});
  try { await window.LiveSessions?.refresh?.(); } catch (e) { /* it mounts anyway */ }
  liveHereDraw(wrap);
  // the line about what it changes stays in view over the terminal (read before Enter)
  wrap.querySelector('.live-here-say')?.scrollIntoView?.({block:'start', behavior:'smooth'});
  window.liveJobsLoad?.(tid, true);
}
// ---- an answer of the real conversation with what the helper did and what came out (ORCH-3273, look "cards") ----
// Over the words: ONE line that names the outcome (UI.activity), opened the steps as a timeline. Under them: pictures as a
// strip, an HTML page big in its safe frame, pull requests and files as result cards, links as rows with Open and Copy
// link. A long answer shows its first lines with Show all (the whole text is read from the server when it was cut).
const LIVE_FOLD = 25;              // lines of an answer shown before Show all
const liveShown = new Map();       // '<ticket> <turn or time>' -> the whole text once Show all was pressed
const liveChatOpen = new Map();    // session id -> keys of the details the person opened in its chat
const liveTalkKey = (tid, r) => tid + ' ' + (r.turn || r.at);
function liveTalkMd(text, tid, old = false, at = '') {
  return liveCmdParts(text).map(p => p.t === 'cmd' ? liveCmdBlock(p.text, tid, old, at, p.fallback, p.lines)
    : window.FileViewer?.renderMd ? window.FileViewer.renderMd(p.text) : h('p', {}, window.FileViewer?.linkText ? window.FileViewer.linkText(p.text) : p.text));
}
function liveTalkWords(r, tid) {
  const all = liveShown.get(liveTalkKey(tid, r));
  const lines = String(r.text).split('\n'), fold = !all && (r.long || lines.length > LIVE_FOLD + 5);
  const box = h('div', {className:'live-talk-words'}, ...liveTalkMd(all || (fold ? lines.slice(0, LIVE_FOLD).join('\n').trimEnd() + ' …' : r.text), tid, r.old, r.at));
  if (!fold) return box;
  const more = h('button', {type:'button', className:'btn ghost xs', 'data-key':'live-show-all-' + liveTalkKey(tid, r)}, 'Show all');
  more.addEventListener('click', async () => {
    more.disabled = true;
    let text = r.text;
    if (r.long && r.turn && typeof fetch === 'function') {
      const d = await fetch('/api/talk/' + encodeURIComponent(tid) + '?turn=' + encodeURIComponent(r.turn)).then(x => x.ok ? x.json() : null).catch(() => null);
      if (d && d.found === true && typeof d.text === 'string') text = d.text;
      else window.orch?.toast?.('The rest of this answer could not be read. It shows what was there.', 'error');
    }
    liveShown.set(liveTalkKey(tid, r), text);
    box.replaceChildren(...liveTalkMd(text, tid, r.old));
    more.remove();
  });
  return h('div', {className:'live-talk-fold'}, box, more);
}
function liveTalkRef(tid, url) {
  const t = typeof ticketOf === 'function' ? ticketOf(tid) : null, same = u => String(u || '').replace(/[#?].*$/, '').replace(/\/(files|commits|checks)$/, '').toLowerCase();
  return (Array.isArray(t?.refs) ? t.refs : []).find(x => x && same(x.url || x.ref) === same(url)) || {};
}
// The results of one answer, as the kit draws them; files are read through the dashboard's file pass (results-feed.js).
// What a done step already shows with its own message (a file it proved, a pull request or address): not twice.
function liveTalkProved(tid) {
  const t = typeof ticketOf === 'function' ? ticketOf(tid) : null, got = new Set();
  for (const c of Array.isArray(t?.checklist) ? t.checklist : []) {
    if (c?.done !== true) continue;
    for (const v of Array.isArray(c.evidence) ? c.evidence : []) {
      const ref = String(v?.ref || ''), f = /^\.orch\/tickets\/[^/]+\/(?:evidence|artifacts)\/(.+)$/.exec(ref);
      if (f) got.add('file:' + f[1]); else if (/^https?:\/\//.test(ref)) got.add('url:' + ref.replace(/[#?].*$/, ''));
    }
  }
  return got;
}
// The pull request card's facts: the ticket's link (its status word), the add-on's fields (checks, the failing
// ones, merge), the merge queue line (the helper put it there, from its session) and the merge the queue wrote.
const liveQueued = new Map();  // ticket id -> the pull request addresses the helper put in the merge queue
const livePrSame = u => String(u || '').replace(/[#?].*$/, '').replace(/\/(files|commits|checks)$/, '').toLowerCase();
function livePrFacts(tid, url) {
  const t = liveTk(tid), ref = liveTalkRef(tid, url), num = (/\/pull\/(\d+)/.exec(url) || [])[1] || '';
  // the add-on's fields name the pull request by number only: used when no other linked pull request has that number
  const twins = new Set((Array.isArray(t?.refs) ? t.refs : []).map(x => livePrSame(x?.url || x?.ref)).filter(u => /\/pull\/\d+$/.test(u) && u.endsWith('/pull/' + num)));
  twins.add(livePrSame(url));
  const ext = (t?.ext || {})['pull-requests'] || {}, mine = ext.pr === '#' + num && twins.size === 1 ? ext : {};
  const merged = (Array.isArray(t?.history) ? t.history : []).find(e => e && /^Merged https:\/\/\S+ with the group/.test(String(e.text || '')) && livePrSame(String(e.text).split(' ')[1]) === livePrSame(url));
  const isMerged = !!merged || ref.status === 'merged' || mine.merge === 'Merged';
  return {url, number:num, title:ref.title || '', status:ref.status || '', checks:mine.checks || '', failed:Array.isArray(mine.failed) ? mine.failed : [],
    merge:mine.merge || '', merged:isMerged, mergedAt:merged && typeof time === 'function' ? time(merged.at) : '',
    queued:!isMerged && ref.status !== 'closed' && !!liveQueued.get(tid)?.has(livePrSame(url)), waiting:!isMerged && t?.status === 'waiting'};
}
// Pictures of the same page: before/after in the name -> a slider; the widths 1280, 1920 and 390 -> tabs on it.
const LIVE_W = {1280:'Computer 1280', 1920:'Big screen 1920', 390:'Phone 390'}, LIVE_W_ORDER = ['1280', '1920', '390', ''];
const LIVE_TOK = /(?:^|[-_ .])(1280|1920|390|before|after)(?=$|[-_ .])/gi;
function livePicGroups(pics) {
  const groups = new Map(), rest = [], sets = [];
  for (const p of pics) {
    const stem = String(p.name || '').replace(/\.[^.]+$/, ''), toks = [...stem.matchAll(LIVE_TOK)].map(m => m[1].toLowerCase());
    const w = toks.find(x => LIVE_W[x]) || '', ba = toks.find(x => x === 'before' || x === 'after') || '';
    if (!w && !ba) { rest.push(p); continue; }
    const key = stem.replace(LIVE_TOK, '').toLowerCase();
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push({p, w, ba});
  }
  for (const [key, items] of groups) {
    const widths = [...new Set(items.map(i => i.w))].sort((a, b) => LIVE_W_ORDER.indexOf(a) - LIVE_W_ORDER.indexOf(b));
    const name = key.replace(/[-_]?\d{4}-\d{2}-\d{2}.*$/, '').replace(/[-_]+/g, ' ').trim();
    if (items.some(i => i.ba === 'before') && items.some(i => i.ba === 'after')) {
      const used = new Set(), s2 = [];
      for (const w of widths) {
        const b = items.find(i => i.w === w && i.ba === 'before'), a = items.find(i => i.w === w && i.ba === 'after');
        if (b && a) { s2.push({label:LIVE_W[w] || 'Same size', before:b.p.src, after:a.p.src}); used.add(b).add(a); }
      }
      if (s2.length) sets.push({name:(name ? name[0].toUpperCase() + name.slice(1) + ': b' : 'B') + 'efore and after', sets:s2});
      rest.push(...items.filter(i => !used.has(i)).map(i => i.p));
    } else if (widths.filter(Boolean).length >= 2) {
      sets.push({name:(name ? name[0].toUpperCase() + name.slice(1) + ' a' : 'A') + 't ' + widths.filter(Boolean).length + ' widths',
        sets:widths.filter(Boolean).map(w => ({label:LIVE_W[w], src:items.find(i => i.w === w).p.src}))});
      // a second picture of the same width (home-1280.png and home-1280.jpg) has no tab: it shows on its own
      const tabbed = new Set(widths.filter(Boolean).map(w => items.find(i => i.w === w)));
      rest.push(...items.filter(i => !tabbed.has(i)).map(i => i.p));
    } else rest.push(...items.map(i => i.p));
  }
  return {sets, rest};
}
// ORCH-3342: an evidence copy saved as codeword-2.md is named after the file in the folder (the step's source)
function liveTalkShownName(tid, where, name) {
  if (where !== 'evidence') return '';
  const t = typeof ticketOf === 'function' ? ticketOf(tid) : null, ref = '.orch/tickets/' + tid + '/evidence/' + name;
  for (const c of Array.isArray(t?.checklist) ? t.checklist : []) {
    for (const v of Array.isArray(c?.evidence) ? c.evidence : []) {
      if (v && v.ref === ref && typeof v.source === 'string' && v.source.trim()) return v.source.trim().split('/').pop();
    }
  }
  return '';
}
function liveTalkOut(tid, out) {
  const UI = typeof window === 'object' ? window.UI : null;
  if (!UI?.result || !UI.resultRow || !out?.length) return null;
  const proved = liveTalkProved(tid);
  // a pull request stays: its ONE card grows here (checks, merge line, merged); the plan only names it
  out = out.filter(o => (o.kind === 'pr' && UI.prCard && /\/pull\/\d+/.test(String(o.url))) || !proved.has(o.kind === 'file' ? 'file:' + o.name : 'url:' + String(o.url || '').replace(/[#?].*$/, '')));
  if (!out.length) return null;
  const pics = [], pages = [], cards = [], rows = [], prs = [];
  for (const o of out) {
    if (o.kind === 'pr' && UI.prCard && /^https:\/\/\S+\/pull\/\d+/.test(String(o.url))) { prs.push(UI.prCard(livePrFacts(tid, String(o.url)))); continue; }
    if (o.kind === 'file' && typeof resultsFileItem === 'function' && (o.where === 'artifacts' || o.where === 'evidence') && typeof o.name === 'string') {
      const it = resultsFileItem(tid, o.where, {name:o.name}, {at:o.at || ''}), shown = liveTalkShownName(tid, o.where, o.name);
      if (shown) it.name = shown;
      (it.type === 'picture' ? pics : it.type === 'page' ? pages : cards).push(it);
    } else if (o.kind === 'pr' && typeof resultsLinkItem === 'function' && /^https:\/\//.test(String(o.url))) cards.push(resultsLinkItem(String(o.url), liveTalkRef(tid, o.url)));
    else if (/^https?:\/\//.test(String(o.url || ''))) rows.push(o.kind === 'preview' ? liveServedRow(String(o.url), globalThis.location?.origin) : {kind:o.kind === 'pr' ? 'pr' : 'link', href:String(o.url)});
  }
  const box = h('div', {className:'live-talk-out stack-sm', role:'group', 'aria-label':'What came out'});
  const grouped = UI.compare ? livePicGroups(pics) : {sets:[], rest:pics};
  for (const g of grouped.sets) box.append(UI.compare(g.sets, {name:g.name}));
  if (grouped.rest.length) box.append(UI.resultStrip(grouped.rest));
  box.append(...prs);
  for (const p of pages) box.append(UI.result(p, {size:'lg'}));
  if (cards.length) {
    const grid = h('div', {className:'result-grid'});
    const draw = (it, i) => UI.result(it, {size:'sm', copy:it.type === 'pr', list:cards, index:i});
    cards.forEach((it, i) => {
      const card = draw(it, i);
      grid.append(card);
      if (it.state === 'loading' && typeof resultsFill === 'function') resultsFill(it).then(full => { cards[i] = full; if (card.isConnected) card.replaceWith(draw(full, i)); });
    });
    box.append(grid);
  }
  if (rows.length) box.append(h('div', {className:'result-rows'}, rows.map(x => UI.resultRow(x))));
  return box;
}
// ---- ORCH-3275: the Chat's own widgets around an answer, from its steps' notes (orch.session_steps) and the ticket ----
const liveTk = ref => typeof ticketOf === 'function' && ref ? ticketOf(String(ref)) : null;
function liveTicketChip(ref) {
  const t = liveTk(ref), UI = window.UI;
  return UI.ticketChip({key:t?.key || String(ref || ''), title:t?.title || '', status:t ? (typeof statusLabel === 'function' ? statusLabel(t.status) : t.status) : '',
    href:t ? '#ticket/' + encodeURIComponent(t.id) : ''});
}
// ticket keys in an answer's words become small chips that open the ticket (only keys orch knows; never in code)
const LIVE_KEY = /\b([A-Z][A-Z0-9]{1,9}-\d{1,6})\b/g, LIVE_KEY1 = /\b[A-Z][A-Z0-9]{1,9}-\d{1,6}\b/;  // the second has no g: .test keeps no place
function liveTicketChips(node) {
  if (!node || !window.UI?.ticketChip || typeof document !== 'object') return node;
  const walk = document.createTreeWalker(node, 4), hits = [];
  for (let n = walk.nextNode(); n; n = walk.nextNode()) if (LIVE_KEY1.test(n.nodeValue) && !n.parentElement?.closest('code,pre,a,button,.chip')) hits.push(n);
  for (const n of hits) {
    const parts = [], text = n.nodeValue;
    let at = 0;
    LIVE_KEY.lastIndex = 0;
    for (let m = LIVE_KEY.exec(text); m; m = LIVE_KEY.exec(text)) {
      if (!liveTk(m[1])) continue;
      parts.push(document.createTextNode(text.slice(at, m.index)), liveTicketChip(m[1]));
      at = m.index + m[0].length;
    }
    if (!parts.length) continue;
    parts.push(document.createTextNode(text.slice(at)));
    n.replaceWith(...parts);
  }
  LIVE_KEY.lastIndex = 0;
  return node;
}
function liveShortCmd(cmd) {
  const line = String(cmd || '').split('\n')[0].replace(/^\s*cd\s+\S+\s*&&\s*/, '').trim();
  return line.length > 60 ? line.slice(0, 59).trimEnd() + '…' : line;
}
function liveIsMe(tid, ref) {
  const t = liveTk(tid), r = String(ref || '');
  return !!t && (r === t.id || r.toUpperCase() === String(t.key || '').toUpperCase());
}
function liveTalkNotes(r, tid) {
  const UI = window.UI, did = r.did || [], out = [];
  did.forEach((s, i) => {
    const n = s?.note;
    if (!n || typeof n !== 'object') return;
    if (n.kind === 'refused') {
      const nx = did[i + 1];
      out.push(UI.saidNo(n, {what:liveShortCmd(s.cmd), next:nx ? (UI.noteWords(nx.note) || nx.words || '') : ''}));
    } else if (n.kind === 'ticket' && n.what !== 'made' && n.ticket && !liveIsMe(tid, n.ticket)) out.push(UI.ticketChange(n, liveTicketChip(n.ticket)));
    else if (n.kind === 'usage') out.push(UI.forYou({title:'Usage stopped a step', text:(n.why || '') + ' The helper did not spend it.',
      actions:[{label:'Open Usage', href:'#addon/usage', key:'chat-usage-open'}]}));
    else if (n.kind === 'review' && Array.isArray(n.findings)) out.push(UI.secondOpinion(n));
  });
  return out;
}
function liveTalkHandover(r, tid) {
  const n = (r.did || []).map(s => s?.note).filter(n => n?.kind === 'handover').pop();
  if (!n || !window.UI?.handover) return null;
  const t = liveTk(n.ticket || tid);
  const open = t && Array.isArray(t.checklist) ? t.checklist.filter(c => c && c.done !== true && !c.wont_do).length : undefined;
  return window.UI.handover({chip:liveTicketChip(n.ticket || tid), open, href:t ? '#ticket/' + encodeURIComponent(t.id) : ''});
}
function liveTalkRow(r, tid, stamp) {
  const UI = typeof window === 'object' ? window.UI : null;
  const pics = (r.out || []).filter(o => o.kind === 'file' && LIVE_CHAT_PIC.test(String(o.name || ''))).length;
  let act = null;
  if (r.did?.length && UI?.activity) {
    act = UI.activity(r.did, {pictures:pics, more:r.didMore || 0, cost:r.cost, model:r.model});
    act.dataset.key = 'live-act-' + liveTalkKey(tid, r);
  }
  const notes = UI?.saidNo ? liveTalkNotes(r, tid) : [];
  return h('div', {className:'live-chat-msg', 'data-w':'h', 'data-talk-key':liveTalkKey(tid, r)},
    liveChatHead('Helper' + (stamp ? ' · ' + stamp : ''), r.text),
    act, ...notes, r.text ? liveTicketChips(liveTalkWords(r, tid)) : null, liveTalkOut(tid, r.out), UI?.handover ? liveTalkHandover(r, tid) : null);
}
// The services of this ticket that stopped (the Services add-on owns their state; read through its list, 15 s apart)
const liveSvc = {at:0, pending:false, rows:[]};
function liveChatServices(t) {
  if (!t || (typeof snapshot !== 'undefined' && snapshot) || typeof fetch !== 'function') return [];
  if (typeof state === 'undefined' || !(Array.isArray(state?.addons) && state.addons.some(a => a.name === 'services' && a.active !== false))) return [];
  if (!liveSvc.pending && Date.now() - liveSvc.at > 15000) {
    liveSvc.pending = true;
    fetch('/api/addon-read?addon=services&verb=list', {cache:'no-store'}).then(r => r.ok ? r.json() : null)
      .then(out => { if (out && Array.isArray(out.services)) liveSvc.rows = out.services; })
      .catch(() => {}).finally(() => { liveSvc.pending = false; liveSvc.at = Date.now(); });
  }
  return liveSvc.rows.filter(v => v && typeof v.made_by?.ticket === 'string' && [t.id, t.key].includes(v.made_by.ticket)
    && (v.state === 'failing' || (v.state === 'stopped' && v.auto === true)));
}
function liveSvcStart(v, btn) {
  if (typeof act !== 'function') return;
  btn.disabled = true;
  Promise.resolve(act('addon.act', {addon:'services', verb:'start', target:v.id})).then(res => {
    if (res && res.ok === false) window.orch?.toast?.('It did not start. Open Services to read why.', 'error');
    liveSvc.at = 0;
  }).finally(() => { btn.disabled = false; });
}
function liveChatPlan(tid) {
  const t = liveTk(tid), UI = window.UI;
  if (!t || !UI?.plan) return null;
  const chipsOf = c => (Array.isArray(c.evidence) ? c.evidence : []).filter(v => v && typeof v === 'object').map(v => {
    const ref = String(v.ref || ''), type = v.type || v.kind;
    const f = /^\.orch\/tickets\/([^/]+)\/(evidence|artifacts)\/(.+)$/.exec(ref);
    if (f && typeof resultsUrl === 'function') return {label:f[3].split('/').pop(), icon:LIVE_CHAT_PIC.test(f[3]) ? 'image' : 'file', href:resultsUrl(t.id, f[2], f[3])};
    const pr = /\/pull\/(\d+)/.exec(ref);
    if (pr) return {label:'Pull request ' + pr[1], icon:'pull', href:ref};
    if (/^https?:\/\//.test(ref)) return {label:(() => { try { return new URL(ref).host; } catch (e) { return 'Link'; } })(), icon:'link', href:ref};
    if (type === 'command') return {label:typeof v.exit === 'number' ? (v.exit === 0 ? 'Check passed' : 'Check failed') : 'Check ran', icon:'test'};
    if (type === 'commit') return {label:'Commit ' + ref.slice(0, 7), icon:'diff'};
    return null;
  }).filter(Boolean);
  const steps = (Array.isArray(t.checklist) ? t.checklist : []).filter(c => c && typeof c === 'object');
  return UI.plan(steps.map(c => ({text:String(c.text || ''), done:c.done === true, wont:!!c.wont_do, doing:c.state === 'doing', chips:c.done === true ? chipsOf(c) : []})),
    {meta:'ticks as steps finish'});
}
// Ask a follow-up: the pane's own message box gets the subagent's name, ready to type on (nothing is sent)
function liveSubagentAsk(card, c) {
  let n = card;
  while (n && !n.querySelector?.('[data-live-msg-text]')) n = n.parentElement;
  const box = n?.querySelector('[data-live-msg-text]');
  if (!box) return;
  const lead = 'About "' + (c.name || 'the subagent') + '": ';
  if (!String(box.value || '').startsWith(lead)) box.value = lead + String(box.value || '');
  box.dispatchEvent(new Event('input', {bubbles:true}));
  box.focus();
  box.setSelectionRange?.(box.value.length, box.value.length);
}
// ORCH-4701: a chat line on the ticket, drawn from the line itself: who wrote it (a person, the phone, another
// workspace's helper: ticketchat.js tcWho), its pictures and files (r.media, tcMedia) and the whole text.
function liveLineRow(r, tid, stamp) {
  const t = typeof ticketOf === 'function' ? ticketOf(tid) : null, group = t ? tcGroupOf(t) : null, who = tcWho(r.e, group), m = r.media || null;
  const name = r.w === 'y' ? r.who || (who.typed ? who.typed + ' (not signed in)' : 'You') : who.name === CHAT_HELPER ? 'Helper' : who.name;
  const text = (m ? m.text : tcPlain(r.e.text)).trim();
  const fold = text && r.w === 'h' ? liveChatFold(r, liveRowParts(r, text, group)) : {fold:false, parts:[]};
  const part = p => p.t === 'cmd' ? liveCmdBlock(p.text, tid, r.old, r.at, p.fallback, p.lines) : window.FileViewer?.renderMd ? window.FileViewer.renderMd(p.text) : h('p', {}, p.text);
  const words = !text ? [] : r.w === 'y' ? [h('p', {}, window.FileViewer?.linkText ? window.FileViewer.linkText(text) : text)]
    : fold.fold ? [chatBody(text, {helper:true, summary:r.summary, who:name, when:stamp, key:'live-' + tid + '-' + r.at}), ...fold.parts.filter(p => p.t === 'cmd').map(part)]
    : fold.parts.map(part);
  return h('div', {className:'live-chat-msg', 'data-w':r.w, 'data-message-id':r.id || null},
    liveChatHead([name, r.e.via === 'phone' && r.who !== 'Your phone' ? 'from your phone' : '', stamp].filter(Boolean).join(' · '), text),
    ...words, m?.items.length ? window.UI.msgMedia(m.items, {scope:true}) : null);
}
// The line over a message: who and when, and Copy for the whole message.
function liveChatHead(label, text) {
  const who = h('span', {className:'meta'}, label);
  const UI = typeof window === 'object' ? window.UI : null;
  if (!text || !UI?.copyText) return who;
  const copy = h('button', {type:'button', className:'btn ghost xs icon', 'aria-label':'Copy message', title:'Copy message'});
  if (window.icon) copy.innerHTML = window.icon('copy', 14);
  copy.onclick = async () => {
    const ok = await UI.copyText(text);
    window.orch?.toast?.(ok ? 'Copied' : 'Could not copy. Mark the text and copy it by hand.', ok ? undefined : 'error');
  };
  return h('span', {className:'msg-head'}, who, copy);
}
function liveChatRow(r, tid = '') {
  if (r.w === 'day') return h('div', {className:'day-line', 'data-key':'live-day-' + r.at}, h('span', {}, r.text));
  if (r.w === 'n' && typeof window === 'object' && window.UI?.subagent) {
    let card = null;
    card = window.UI.subagent(r, {key:'live-sub-' + tid + '-' + r.sub, time:typeof time === 'function' ? time : null,
      md:window.FileViewer?.renderMd ? text => window.FileViewer.renderMd(text) : null, onAsk:c => liveSubagentAsk(card, c)});
    return card;
  }
  if (r.w === 'c') return chatResultCard(r, tid);  // the review card (ORCH-7008)
  if (r.w === 'k') return chatCardNode(r, tid);  // a card you decide on or look at (ORCH-7038)
  if (r.w === 'u') return chatSaidRow(r, tid);  // what happens with your message (ORCH-7040)
  if (r.w === 'j' && typeof window === 'object' && window.liveJobRow) return window.liveJobRow(r, tid);
  if (r.w === 'r') return typeof window === 'object' && window.liveReportRow ? window.liveReportRow(r, tid)
    : h('p', {className:'live-ev meta'}, r.text);  // ORCH-4227: a space lead's report card
  if (r.w === 's' && typeof window === 'object' && window.liveStoppedRow) return window.liveStoppedRow(r, tid);
  const stamp = typeof time === 'function' ? time(r.at) : '';
  if (r.e && typeof tcWho === 'function') return liveLineRow(r, tid, stamp);
  if (r.w === 'plan') return h('div', {className:'live-chat-msg', 'data-w':'h', 'data-key':'live-plan-' + tid}, liveChatPlan(tid));
  if (r.w === 'svc' && window.UI?.service) return h('div', {className:'live-chat-msg', 'data-w':'h'},
    window.UI.service(r.svc, {onStart:btn => liveSvcStart(r.svc, btn), href:'#addon/services'}));
  if (r.talk && r.w === 'h' && (r.did || r.out || r.long || String(r.text).split('\n').length > LIVE_FOLD + 5)) return liveTalkRow(r, tid, stamp);
  if (r.w === 'e') return h('p', {className:'live-ev meta'}, h('span', {'aria-hidden':'true'}, '✓'), ' ' + r.text + (stamp ? ' · ' + stamp : ''));
  if (r.w === 'd') return h('p', {className:'live-ev live-done meta', 'data-key':'live-done', title:r.ask || ''}, h('span', {'aria-hidden':'true'}, '✓'), ' ' + r.text + (stamp ? ' · ' + stamp : ''),
    r.ask ? h('span', {className:'live-done-ask'}, ' — ' + r.ask) : null);
  // the step's results as small widgets (pages/results-feed.js); plain links only where no widget can be drawn
  const widgets = !!(r.step && tid && typeof resultsHost === 'function' && typeof window === 'object' && window.UI?.result);
  const links = widgets ? [] : (r.links || []).map(l => h('a', {className:'live-link', href:l.href, target:'_blank', rel:'noopener'}, l.label));
  const fold = r.w === 'h' ? liveChatFold(r, liveRowParts(r, r.full || r.text || '', null)) : {fold:false, parts:[]};
  const part = p => p.t === 'cmd' ? liveCmdBlock(p.text, tid, r.old, r.at, p.fallback, p.lines)
    : r.w === 'h' && window.FileViewer?.renderMd ? window.FileViewer.renderMd(p.text) : h('p', {}, window.FileViewer?.linkText ? window.FileViewer.linkText(p.text) : p.text);
  return h('div', {className:'live-chat-msg' + (r.pending ? ' msg-pending' : ''), 'data-w':r.w},
    r.pending ? h('span', {className:'meta msg-state', role:'status'}, h('span', {className:'msg-dots', 'aria-hidden':'true'}, h('i'), h('i'), h('i')),
      r.slow ? 'You · Still sending, the connection is slow' : 'You · Sending')
      : r.done ? h('span', {className:'meta msg-state sent', role:'status'}, 'You · Sent' + (stamp ? ' · ' + stamp : ''))
      : liveChatHead((r.w === 'y' ? r.who || 'You' : 'Helper') + (stamp ? ' · ' + stamp : ''), r.full || r.text),
    ...(r.w === 'h' && fold.fold && typeof chatBody === 'function'
      ? [chatBody(r.full, {helper:true, summary:r.summary, who:'Your helper', when:stamp, key:'live-' + tid + '-' + r.at}), ...fold.parts.filter(p => p.t === 'cmd').map(part)]
      : (r.w === 'h' && r.text ? fold.parts : r.text ? [{t:'text', text:r.text}] : []).map(part)),
    r.ask ? h('span', {className:'meta'}, 'Answered' + (r.phone ? ' on ' + r.phone : '') + ': ' + r.ask) : null,
    liveChatFiles(tid, r.files),
    links.length ? h('div', {className:'live-links'}, links) : null,
    widgets ? resultsHost(tid, {key:'chat-results-' + tid + '-' + r.step, step:r.step, cls:'live-results', label:'Results of this step'}) : null);
}
// The small label above a chat that is the ticket's summary, not the helper's conversation: Open terminal shows the
// real screen (the Chat | Terminal switch's own click, below).
function liveChatSrc(id) {
  return h('p', {className:'meta live-chat-src', 'data-key':'live-chat-src'}, h('span', {}, 'Summary from the ticket'),
    h('button', {type:'button', className:'btn ghost xs', 'data-live-view':'term', 'data-session':id, 'data-key':'live-chat-open-term'}, 'Open terminal'));
}
// "Show the whole message" opened, or its text shown beside the chat (chat.js chatBody): the row is drawn again
const liveFoldSig = key => typeof chatUi !== 'object' || !chatUi ? '' : (chatUi.folds?.has(key) ? 'open' : '') + (chatUi.reader === key ? 'side' : '');
// Written only when the rows change, so the scroll and a selection stay; follows the end while it is at the end.
function liveChatFill(box) {
  // ORCH-4227: a space's lead helper has a hidden ticket the state does not list; the Space page hands it in
  const id = box.dataset.liveChat, t = (typeof ticketOf === 'function' ? ticketOf(id) : null)
    || (typeof window === 'object' && typeof window.liveExtraTicket === 'function' ? window.liveExtraTicket(id) : null);
  const st = typeof state === 'object' && state ? state : {};
  if (typeof fetch === 'function') liveTalkLoad(id, box);
  const talk = liveTalk.get(id)?.data || null;
  // ORCH-3275: the pull requests the helper put in the merge queue (its session), for the pull request card
  const queued = new Set();
  for (const x of Array.isArray(talk?.turns) ? talk.turns : []) for (const s of Array.isArray(x?.steps) ? x.steps : []) {
    if (s?.note?.kind === 'queued') queued.add(livePrSame(s.note.url));
    else if (s?.note?.kind === 'unqueued') queued.delete(livePrSame(s.note.url));
  }
  liveQueued.set(id, queued);
  const base = liveChatModel(t, st.me || '', liveChatMine(st.runs?.[id] || t?.run, liveChatSent.get(id)), talk, liveChatServices(t),
    t && typeof tcMemberEvents === 'function' ? tcMemberEvents(t) : []);
  // ORCH-3272: a stopped helper's chat adds the "!" commands run here and the line where the helper stopped; what the
  // helper suggested before it stopped is greyed (no helper to type into)
  // (the commands stay in the chat after the helper goes on again)
  const stopped = !!box.closest?.('[data-stopped-chat]'), page = typeof window === 'object';
  if (page && typeof window.liveJobsLoad === 'function') window.liveJobsLoad(id);
  // ORCH-4307: a chat Run here shows under its own command (liveHereSync), never as a row of its own
  const jobs = (page && typeof window.liveJobsFor === 'function' ? window.liveJobsFor(id) : []).filter(j => j?.job?.kind !== 'here');
  const talked = stopped ? liveChatStopped(base, jobs, window.liveStoppedAt?.(id) || '') : liveChatWith(base, jobs);
  // ORCH-7008: a finished ticket's review card stands in its chat, where the result came (pages/chatresult.js)
  const all = typeof chatResultIn === 'function' ? chatResultIn(talked, box, id) : talked;
  // ORCH-7038: what you decide on or look at stands there too (pages/chatcards.js)
  const asked = typeof chatCardsIn === 'function' ? chatCardsIn(all, box, id) : all;
  // ORCH-7040: under your newest message, what happens with it (pages/chatsaid.js)
  const cards = typeof chatSaidIn === 'function' ? chatSaidIn(asked, box, id) : asked;
  const rows = typeof chatDayWord === 'function' ? liveChatDays(cards, chatDayWord, chatDayWord(st.now || new Date().toISOString())) : cards;
  if (t && typeof tcMedia === 'function') for (const r of rows) if (r.e) r.media = tcMedia(t, r.e, tcWho(r.e, tcGroupOf(t)));
  // the label says the chat is a summary once orch knows it cannot read the real conversation (not while it asks)
  const src = talk && !liveTalkReal(talk) ? 'summary' : '';
  // what the widgets read from the ticket (a pull request's checks, a step done, the queue) draws them again
  const tsig = [JSON.stringify((t.refs || []).map(x => x && [x.url, x.status])), JSON.stringify((t.ext || {})['pull-requests'] || {}), t.status, [...queued].join(' '),
    (t.checklist || []).map(c => c && (c.done ? 1 : 0) + (c.state || '') + (Array.isArray(c.evidence) ? c.evidence.length : 0)).join(','), (t.history || []).filter(e => /^Merged /.test(String(e?.text || ''))).length].join('\u0003');
  const sigs = [src + '\u0003' + tsig, ...rows.map(r => [r.w, r.at, r.text, r.media ? JSON.stringify(r.media) : '', r.full ? liveFoldSig('live-' + id + '-' + r.at) : '', (r.links || []).map(l => l.href).join(' '), (r.files || []).join('/'), r.step || '',
    (r.did || []).map(s => (s.id || '') + ':' + s.state + (s.note ? ':' + JSON.stringify(s.note) : '')).join(',') + '/' + (r.didMore || 0), (r.out || []).map(o => o.url || o.where + '/' + o.name).join(','), r.long ? r.turn : '',
    r.old ? 'old' : '', r.pending ? 'p' + (r.slow ? 's' : '') : r.done ? 'd' : '', r.w === 'n' ? [r.state, r.end, r.name, r.teaser, r.since, r.text, JSON.stringify(r.tech || null)].join('\u0003') : '', r.job ? [r.job.state, r.job.exit, r.job.lines.join('\n'), JSON.stringify(r.job.allow || null)].join('\u0003') : '',
    r.w === 'c' || r.w === 'k' || r.w === 'u' ? r.sig : '',
    r.w === 'r' && typeof window === 'object' && typeof window.liveReportSig === 'function' ? window.liveReportSig(r) : ''].join('\u0001'))];
  const was = box.liveChatSigs, sig = sigs.join('\u0002');
  const fresh = !box.dataset.sig;  // a new box: the pane was drawn again, or the chat opens
  if (was && was.join('\u0002') === sig && box.dataset.sig) { liveHereSync(box, id); return; }
  // new rows at the end only: they are added, so a focused link or a selection in the older rows stays
  const added = !!was && was.length > 1 && sigs.length > was.length && was.every((x, i) => x === sigs[i]);
  // ORCH-3977: copy always works: while the person selects text in the chat, a redraw that would write rows again
  // waits until the selection ends (at most LIVE_CHAT_HOLD, once per selection: a highlight left in place after
  // the copy does not hold the chat again and again)
  if (!added && box.dataset.sig && liveChatSelecting(box)) {
    if (!box.liveHeldDone) {
      if (!box.liveHeldAt) box.liveHeldAt = Date.now();
      if (Date.now() - box.liveHeldAt < LIVE_CHAT_HOLD) { liveChatLater(box); return; }
      box.liveHeldDone = true;
    }
  } else box.liveHeldDone = false;
  box.liveHeldAt = 0;
  box.dataset.sig = '1';
  box.liveChatSigs = sigs;
  // what the person opened (the steps of an answer, a step's output) stays open when the rows or the pane are drawn
  // again (a poll, a resize): kept per session while the page lives
  const opened = liveChatOpen.get(id) || new Set();
  liveChatOpen.set(id, opened);
  if (!box.liveOpenWatch) {
    box.liveOpenWatch = true;
    box.addEventListener('toggle', e => {
      const d = e.target, k = d?.dataset?.key;
      if (!k || !d.matches?.('details')) return;
      if (d.open) opened.add(k); else opened.delete(k);
    }, true);
  }
  const place = fresh ? liveChatPlaces.get(liveChatPlaceKey(box)) : liveChatPlace(box);
  const lastSame = was && was.length === sigs.length && sigs.length > 1 && was.slice(0, -1).every((x, i) => x === sigs[i]);
  if (added) for (const r of rows.slice(was.length - 1)) box.append(liveChatRowNamed(r, id));
  // only the newest row changed (the helper is at work: one more step): that row alone is drawn again
  else if (lastSame && box.lastElementChild && rows.length) box.lastElementChild.replaceWith(liveChatRowNamed(rows[rows.length - 1], id));
  else {
    box.textContent = '';
    if (src && !box.closest?.('[data-one-chat]')) box.append(liveChatSrc(id));  // a ticket's chat on a page is the ticket's (ORCH-4701)
    if (!rows.length) box.append(h('p', {className:'meta live-chat-empty'}, 'No messages yet. Steps the helper finishes and its questions show here.'));
    else for (const r of rows) box.append(liveChatRowNamed(r, id));
  }
  for (const d of box.querySelectorAll('details[data-key]')) if (opened.has(d.dataset.key) && !d.open) d.open = true;
  // a step inside an answer opened again: its timeline is built on the toggle, so its own steps open after it
  if (opened.size) setTimeout(() => { for (const d of box.querySelectorAll('details[data-key]')) if (opened.has(d.dataset.key) && !d.open) d.open = true; }, 0);
  if (typeof resultsFillAll === 'function') resultsFillAll(box);
  liveHereSync(box, id);
  liveChatFollow(box);
  if (place) liveChatPlaceBack(box, place);
}
// ORCH-6874: a person who scrolled up keeps the row they read where it is, also when older rows come in above it (the
// history loads after the ticket's own lines) or the whole pane is drawn again (a status change): the rows from the top
// of what they see on, and how far each is from the top of the box. null: nobody scrolled up.
const liveChatPlaces = new Map();  // liveChatPlaceKey -> a chat's place, only while its pane is drawn again
let liveChatPlacesIn = null;       // what is drawn again: the panel, a Space's panes
// a Space can show the same helper in two panes: each keeps its own place
function liveChatPlaceKey(box) {
  const id = box.dataset.liveChat;
  return !liveChatPlacesIn?.contains(box) ? '' : [...liveChatPlacesIn.querySelectorAll('[data-live-chat]')].filter(b => b.dataset.liveChat === id).indexOf(box) + ' ' + id;
}
function liveChatRowNamed(r, id) {
  const el = liveChatRow(r, id);
  if (el && r.w !== 'day') el.liveRow = [r.w, r.at, String(r.text || '').slice(0, 80)].join('\u0001');
  return el;
}
// each named row and where it starts in the chat; by layout, so a pane that is moving (motion.js) measures the same
function liveChatRowsAt(box) {
  const zero = box.firstElementChild?.offsetTop || 0;
  return [...box.children].filter(el => el.liveRow).map(el => ({row:el.liveRow, at:el.offsetTop - zero, end:el.offsetTop - zero + el.offsetHeight}));
}
function liveChatPlace(box) {
  const pb = box.closest?.('.live-pb');
  if (!box._stay || !box.clientHeight) return null;
  box._stay.put();  // a turn of the wheel a moment ago counts already
  const up = !box._stay.following, pane = pb?._stay && !pb._stay.following ? pb.scrollTop : null, top = box.scrollTop;
  return up || pane != null ? {up, top, pane, rows:liveChatRowsAt(box).filter(r => r.end > top).map(r => ({row:r.row, y:r.at - top}))} : null;
}
function liveChatPlaceBack(box, place) {
  if (!box._stay || !box.clientHeight) return;
  if (place.up) {
    const now = new Map(liveChatRowsAt(box).map(r => [r.row, r.at])), hit = place.rows.find(r => now.has(r.row));
    box._stay.hold(hit ? now.get(hit.row) - hit.y : place.top);
  }
  if (place.pane != null) box.closest('.live-pb')?._stay?.hold(place.pane);
}
// Before whole panes in `host` are drawn again; liveChatPlacesDone once the new ones are filled. A chat that shows a
// command of Run here goes to it by itself (liveHereAt).
function liveChatPlacesKeep(host) {
  liveChatPlaces.clear();
  liveChatPlacesIn = host;
  for (const box of host.querySelectorAll('[data-live-chat]')) {
    const place = liveHereAt.has(box.dataset.liveChat) ? null : liveChatPlace(box);
    if (place) liveChatPlaces.set(liveChatPlaceKey(box), place);
  }
}
function liveChatPlacesDone() { liveChatPlaces.clear(); liveChatPlacesIn = null; }
// ORCH-5303: Run here opens a session, so the panel is drawn again with a new chat box, and a new box starts at its end:
// the plain line above the terminal went out of view when messages follow the command. After Run here a chat goes to its
// end only as far as that line stays in view, while the command waits or runs, or until the person scrolls by hand.
const liveHereAt = new Map();        // ticket id -> the block key of the last Run here in its chat
function liveHereHand(box) {
  const id = box.dataset.liveChat;
  for (const type of ['wheel', 'touchmove', 'pointerdown', 'keydown']) box.addEventListener(type, e => {
    // a click in the chat is no scrolling (its scrollbar is the box itself); keys typed in the terminal are the command's
    if (type === 'pointerdown' ? e.target === box : type !== 'keydown' || !e.target.closest?.('[data-live-here]')) liveHereAt.delete(id);
  }, {passive:true});
}
function liveHereTop(box) {
  const key = liveHereAt.get(box.dataset.liveChat);
  const wrap = key ? [...box.querySelectorAll('[data-live-here]')].find(b => b.dataset.liveHere === key) : null;
  const say = wrap?.querySelector('.live-here-say');  // gone once the command ended
  if (!say) return Infinity;
  return Math.max(0, box.scrollTop + say.getBoundingClientRect().top - box.getBoundingClientRect().top - (parseFloat(getComputedStyle(say).scrollMarginTop) || 0));
}
// where a chat ends: as far down as the line above the terminal stays in view (the scrollTop UI.stayAtEnd holds)
function liveChatEndAt(box) { return Math.min(box.scrollHeight - box.clientHeight, liveHereTop(box)); }
// ORCH-3977: text the person selected in this chat (to copy it): a redraw then waits, see liveChatFill
const LIVE_CHAT_HOLD = 30000;
function liveChatSelecting(box) {
  const sel = typeof document === 'object' && typeof document.getSelection === 'function' ? document.getSelection() : null;
  if (!sel || sel.isCollapsed || !sel.rangeCount || typeof box.contains !== 'function') return false;
  return box.contains(sel.anchorNode) || box.contains(sel.focusNode);
}
const liveChatHeld = new Set();
let liveChatHeldWatch = false;
function liveChatLater(box) {
  liveChatHeld.add(box);
  if (liveChatHeldWatch || typeof document !== 'object' || typeof document.addEventListener !== 'function') return;
  liveChatHeldWatch = true;
  // the selection ended (a click elsewhere, Esc): the chat catches up at once
  document.addEventListener('selectionchange', () => {
    for (const b of [...liveChatHeld]) {
      if (!b.isConnected) liveChatHeld.delete(b);
      else if (!liveChatSelecting(b)) { liveChatHeld.delete(b); b.liveHeldAt = 0; b.liveHeldDone = false; if (!b.hidden) liveChatFill(b); }
    }
  });
}
// The newest message stays whole (ORCH-1361, draft D) and the chat stays at its end (ORCH-6874, the kit's
// UI.stayAtEnd: only the person's own scrolling up stops it). When the pane is too short for the chat and the message
// box together, its body scrolls too and follows its own end, so the message box never covers the last message.
// ORCH-3274: what waits for you is pinned above the message box; a stack taller than the pane starts with its newest
// ask, whole.
function liveChatPaneEnd(pb) {
  const max = pb.scrollHeight - pb.clientHeight, ask = pb.querySelector(':scope > [data-live-ask]:not([hidden])');
  if (max <= 0 || !ask || ask.offsetHeight <= pb.clientHeight) return max;
  return Math.min(max, pb.scrollTop + ask.getBoundingClientRect().top - pb.getBoundingClientRect().top - parseFloat(getComputedStyle(pb).paddingTop || 0));
}
function liveChatFollow(box) {
  const UI = typeof window === 'object' ? window.UI : null, pb = box.closest('.live-pb');
  if (!UI?.stayAtEnd) return;
  if (!box.liveHereWatch) { box.liveHereWatch = true; liveHereHand(box); }
  // ORCH-5303: after Run here the chat's end is as far down as the line above the terminal stays in view
  UI.stayAtEnd(box, {end:() => liveChatEndAt(box), latest:() => pb?._stay?.latest()});
  if (pb) UI.stayAtEnd(pb, {end:() => liveChatPaneEnd(pb), button:false});
}
// Shows the chosen view in a pane's body: the chat, or the last lines (the terminal's place until it comes).
function liveViewApply(body) {
  const box = body.querySelector('[data-live-chat]');
  if (!box) return;
  const term = liveViewOf(box.dataset.liveChat) === 'term', pre = body.querySelector('[data-live-lines]');
  box.hidden = term;
  body.dataset.liveView = term ? 'term' : 'chat';
  if (pre && !term) pre.hidden = true;
  if (!term) liveChatFill(box);
  // ORCH-3977: the conversation is read on while the terminal shows, so Chat shows the newest messages the moment it
  // is picked (it was read only in Chat: switching back showed old messages, the new ones came seconds later at once)
  else if (typeof fetch === 'function') liveTalkLoad(box.dataset.liveChat, box);
}
if (typeof window === 'object' && typeof document === 'object' && !(typeof module === 'object' && module.exports)) {
  // a session moved: a chat outside the panel (a Space's panes, the Chat page) that read slowly reads now, when it is due
  window.addEventListener?.('orch:live-sessions', () => {
    for (const b of document.querySelectorAll('[data-live-chat]')) if (!b.closest('#live-dock')) liveTalkLoad(b.dataset.liveChat, b);
  });
  document.addEventListener('click', e => {
    const f = e.target.closest?.(LIVE_CHAT_PLACES + ' [data-live-file]');
    if (f && typeof previewFile === 'function') { previewFile(f.dataset.ticket, 'artifacts', f.dataset.liveFile); return; }
    const here = e.target.closest?.(LIVE_CHAT_PLACES + ' [data-live-here]');
    if (here && e.target.closest('[data-live-here-run]')) { e.target.closest('details')?.removeAttribute('open'); liveHereRun(here); return; }
    if (here && e.target.closest('[data-live-here-out]')) {
      const k = here.dataset.liveHere;
      if (liveHereOut.has(k)) liveHereOut.delete(k); else liveHereOut.add(k);
      liveHereDraw(here);
      here.querySelector('[data-live-here-out]')?.focus();
      return;
    }
    const stop = e.target.closest?.(LIVE_CHAT_PLACES + ' [data-live-here-stop]');
    if (stop && here) { liveHereStop(here, stop); return; }
    const run = e.target.closest?.(LIVE_CHAT_PLACES + ' [data-live-run]');
    if (run) { run.closest('details')?.removeAttribute('open'); if (typeof liveRunIn === 'function') liveRunIn(run.dataset.liveRun, run.dataset.ticket, run.dataset.cmd); return; }
    const b = e.target.closest?.(LIVE_CHAT_PLACES + ' button[data-live-view]');  // the pane body carries data-live-view too
    if (!b) return;
    const id = b.dataset.session, view = b.dataset.liveView === 'term' ? 'term' : 'chat';
    liveViewSet(id, view);
    if (typeof liveHistOpen === 'object' && liveHistOpen.delete(id)) {  // History was open: Chat and Terminal lead back out of it
      liveHistRepaint('.live-pane[data-session="' + id.replace(/["\\]/g, '') + '"] .live-view [data-live-view="' + view + '"]');
      return;
    }
    const pane = b.closest('.live-pane');
    pane?.querySelectorAll('.live-view [data-live-view]').forEach(x => x.setAttribute('aria-pressed', String(x.dataset.liveView === view)));  // only the Chat / Terminal switch is pressed (ORCH-1360)
    if (typeof liveLayerFill === 'function') liveLayerFill();  // shows the view in place: no repaint, the keyboard stays
  });
}
