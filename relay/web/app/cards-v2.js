/* cards of the new format (orch.msg/2 request and command). */
  // ---- cards of the new format (message-standard.md §5.3, §9: filled primary, No always there, Always behind More…) ----
  const NOKEY = 'This browser can only read here. To answer, use a newer browser and sign in again.';
  const NOKEY_SEND = 'This browser cannot send here. To send, use a newer browser and sign in again.';
  function settledLine(m) {
    const st = itemState(m.id);
    if (RANK[st.value] < 2) return '';
    const ok = st.value === 'answered' || st.value === 'allowed' || st.value === 'started' || st.value === 'finished';
    const picked = chosen(m, st);
    return `${picked ? `<p class="x-chosen" data-chosen>${ic('check', 14)} ${esc(picked)}</p>` : ''}<p class="qstatus ${ok ? 'sent' : 'undone'}" role="status" data-settled="${esc(st.value)}">${esc(stateLabel(st))}</p>${st.reason ? `<p class="meta">${esc(st.reason)}</p>` : ''}`;
  }
  // The answer or decision that settled the item (a device write in the feed).
  const settledBy = (m, st) => F.rows.find((r) => r.subtype === (m.kind === 'command' ? 'decision' : 'answer') && r.reply_to === m.id && (!st.by || st.by === 'human:' + r.from || (r.via && r.via.person === st.by)));
  // The person's own answer to a result, from any of their devices: a line of the ticket's chat (screens.js ticketPane), so the card does not say it
  // a second time (ORCH-6358). null = open, answered by someone else, another answer counts, or no words.
  function reviewTold(m) {
    if (m.kind !== 'request' || m.subtype !== 'review') return null;
    const st = itemState(m.id), w = RANK[st.value] < 2 ? null : settledBy(m, st);
    if (!w || !isMine(w.from) || (st.value === 'answered' && !st.relay && st.reason)) return null;
    const a = w.answer || {}, text = R.reviewSaid({ review: true }, { answer: a.option === 'accept' ? 'accept' : a.text });
    return text === undefined ? null : { id: m.id, at: new Date(Math.max(Date.parse(w.created_at) || 0, Date.parse(m.created_at) || 0)).toISOString(), text };
  }
  // The same in the words the person picked.
  function chosen(m, st) {
    const sub = m.kind === 'command' ? 'decision' : 'answer', w = settledBy(m, st);
    if (!w) return '';
    if (sub === 'answer') return optWord(m, (w.answer && (w.answer.label || w.answer.text)) || '');
    const d = w.decision || {}, sc = (d.grant && d.grant.scope) || {};
    if (d.choice === 'allow_once') return 'Allow once';
    if (d.choice === 'always') return sc.of === 'workspace' ? 'Always, anywhere in this workspace' : sc.of === 'ticket' ? 'Always, on this ticket' : 'Always, in this chat';
    return d.choice === 'no' ? 'No' : '';
  }
  const detailsFold = (m) => (m.details ? `<details class="x-details" data-fold="${esc(m.id)}"><summary class="meta">Details</summary><p class="x-pre">${rich(m.details)}</p></details>` : '');
  // A summary that ends in ":" only announces what is asked ("New request from Marketing:"): the next paragraph of the
  // details then stands on the card, the rest stays behind Details (ORCH-5849).
  function askedSplit(m) {
    const d = String(m.details || '').trim();
    if (!/:\s*$/.test(m.summary || '') || !d) return ['', m.details];
    const [asked, ...rest] = d.split(/\n\s*\n/);
    return [asked, rest.join('\n\n')];
  }
  function cardFoot(m, open) {
    if (!open) return '';
    if (F.busy[m.id]) return `<p class="qstatus pending" role="status"><span class="spinner x-spin" aria-hidden="true"></span> Sending…</p>`;
    return DKEY ? '' : `<p class="meta">${esc(NOKEY)}</p>`;
  }
  // The review question's wire words (accept, changes) as every other view says them; other labels stay as written.
  const optWord = (m, label) => (m.subtype === 'review' && QWORD[label]) || label;
  function requestCard(m, told) {
    const st = itemState(m.id), open = RANK[st.value] < 2 && cardOpen(m), rq = m.request || {}, dis = F.busy[m.id] || !DKEY ? ' disabled' : '';
    const opts = Array.isArray(rq.options) ? rq.options : [];
    const buttons = open ? `<div class="qoptions x-qoptions">${opts.map((o) => `<button type="button" class="btn qoption${o.recommended ? ' suggested' : ''}" data-v2-answer="${esc(o.id)}" data-item="${esc(m.id)}"${dis}><span>${esc(optWord(m, o.label))}</span>${o.recommended ? '<span class="suggested-label">Suggested</span>' : ''}</button>`).join('')}</div>` : '';
    const box = open && opts.some((o) => asksWords(m, o)) ? `<div class="field"><label for="rvc-${esc(m.id)}">Comment (optional)</label><textarea class="input x-comment" id="rvc-${esc(m.id)}" data-comment="${esc(m.id)}" placeholder="What should change?" maxlength="2000"${dis}></textarea></div>` : '';
    const waits = RANK[st.value] < 2 && !mayAct(m) ? '<p class="meta">Someone else answers this.</p>' : '';
    // what a finished ticket came to is one line: it stands on the card, not behind Details
    const [asked, more] = askedSplit(m);
    const result = m.subtype === 'review' && m.details ? `<p class="muted">${rich(m.details)}</p>` : (asked ? `<p class="x-pre">${rich(asked)}</p>` : '') + detailsFold({ id: m.id, details: more });
    const t = tidOf(m) && tById(wsOfItem(m) + '/' + tidOf(m)), here = t && V.kind === 'ticket' && V.id === t.id;
    const best = opts.find((o) => o.recommended), body = m.body || {}, why = open && best && m.subtype !== 'review' && !body.request_card ? whyLine(optWord(m, best.label), body.because) : '';
    const link = t && !here ? `<div class="row"><button type="button" class="btn ghost sm" data-open-ticket="${esc(t.id)}">Open ticket</button></div>` : '';
    return `<section class="qcard" aria-label="Question" data-item="${esc(m.id)}"${open ? '' : ' data-phase="sent"'}><p class="qmeta meta">${open ? '<span class="badge needs">Needs you</span> ' : ''}Question</p><h3>${rich(m.summary)}</h3>${result}${open && m.subtype === 'review' && !here ? oneResult(t, m.id, m.created_at) : ''}${why}${box}${buttons}${cardFoot(m, open)}${waits}${told ? '' : settledLine(m)}${link}</section>`;
  }
  const DOES = { start_ticket: 'start a ticket here', make_ticket: 'make a ticket here', open_chat: 'open a chat with you' };
  const DOING = { start_ticket: 'start tickets', make_ticket: 'make tickets', open_chat: 'open chats' };
  function senderName(m) {
    if (isDev(m.from) && !isMine(m.from)) return SOMEONE;
    if (isDev(m.from)) return m.via && m.via.by === 'browser' ? 'A browser of yours' : 'Your phone';
    const w = wsById(m.from);
    // the relay names the sender even when it is not on this browser's list; an older relay does not
    return w ? w.name : m.from_name || 'Another workspace';
  }
  function commandCard(m) {
    const st = itemState(m.id), open = RANK[st.value] < 2 && cardOpen(m), c = m.command || {}, who = senderName(m);
    const target = (wsById(c.target) || {}).name || m.workspace_name || 'this workspace';
    const dis = F.busy[m.id] || !DKEY ? ' disabled' : '';
    const tkt = c.ticket && c.ticket.key ? c.ticket.key : 'a new ticket';
    // Always states its scope before the tap (§5.5): this chat by default; this ticket or the whole workspace under More…
    const scopes = [['chat', `Always let ${who} ${DOING[m.subtype] || 'do this'} in this chat`]];
    if (c.ticket && c.ticket.id && c.ticket.owner === c.target) scopes.push(['ticket', `Always let ${who} ${DOING[m.subtype] || 'do this'} on ${c.ticket.key || 'this ticket'}`]);
    scopes.push(['workspace', `Always let ${who} ${DOING[m.subtype] || 'do this'} anywhere in ${target}`]);
    const buttons = open ? `<div class="x-decide"><button type="button" class="btn primary" data-v2-decide="allow_once" data-item="${esc(m.id)}"${dis}>Allow once</button><button type="button" class="btn" data-v2-decide="no" data-item="${esc(m.id)}"${dis}>No</button>
      <details class="x-more" data-more="${esc(m.id)}"${F.moreOpen === m.id ? ' open' : ''}><summary class="btn ghost"${dis ? ' aria-disabled="true"' : ''}>More…</summary><div class="x-more-pop">${scopes.map(([k, w]) => `<button type="button" class="btn" data-v2-decide="always" data-scope="${k}" data-item="${esc(m.id)}"${dis}>${esc(w)}</button>`).join('')}</div></details></div>` : '';
    return `<section class="qcard" aria-label="Command" data-item="${esc(m.id)}"${open ? '' : ' data-phase="sent"'}><p class="qmeta meta">${open ? '<span class="badge needs">Needs you</span> ' : ''}${esc(who)} wants to ${esc(DOES[m.subtype] || 'do something here')}</p>
      <h3>${esc(c.title || m.summary)}</h3><p class="meta">In ${esc(target)} · ${esc(tkt)}</p>${c.task ? `<p class="x-pre x-task">${rich(c.task)}</p>` : ''}${detailsFold(m)}${buttons}${cardFoot(m, open)}${settledLine(m)}</section>`;
  }
  // "Read on the phone" under the last line another reader of this person saw (§12.6: shows the others' marks).
  function othersRead(chat) {
    let best = null;
    for (const x of (F.marks.get(chat) || new Map()).values()) if (!x.mine && (!best || x.upto > best.upto)) best = x;
    return best;
  }

