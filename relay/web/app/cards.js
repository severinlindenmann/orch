/* cards: a workspace's question (orch.msg/1) as the kit's question card, answered where it is shown (chat, ticket or
   Needs you), "Write your own" as a button like the other choices; a review question (a Review stack card, or "Is
   this done?") as a review card with its pictures, a comment and the verdict buttons (rules.js reviewButtons). */
  const OWNLESS = new Set(['accept', 'changes', 'make', 'not_now']); // review and ticket-proposal words: no own answer
  const QWORD = { accept: 'Accept', changes: 'Ask for changes', make: 'Make ticket', not_now: 'Not now' };
  const KIND_WORD = { draft: 'Draft to look at', check: 'Check', link: 'Link to look at', choice: 'Pick one', plan: 'Plan to look at', run: 'Start it?' };
  const qbOf = (q) => { const b = (q.message.body || {}); return b.question || b; };
  const qTicket = (q) => D.tickets.find((x) => x.ws === q.message.from && x.ticket === q.message.ticket);

  // Where the card is shown changes only its top line: in Needs you and in a chat it names the workspace and ticket.
  function qHead(q, where) {
    const t = qTicket(q), w = wsById(q.message.from);
    if (where === 'ticket') return 'Question';
    const parts = [where === 'needs' && w ? w.name : '', t ? t.title : ''].filter(Boolean);
    return 'Question' + (parts.length ? ' · ' + parts.join(' · ') : '');
  }

  // why the suggested answer is suggested (ORCH-6361)
  function whyLine(option, because) {
    const s = R.suggestion(option, because);
    return s ? `<p class="meta" data-because><strong>${esc(s.lead)}</strong> ${esc(s.reason)}</p>` : '';
  }
  // A result that is one picture or page stands on its card, and a click opens it in full (ORCH-6361). Only the whole file
  // list says so, and only one as new as the question: the computer is asked for it once, for the first three results.
  const ONE_ASKED = new Set();
  function oneResult(t, id, asked) {
    if (!t) return '';
    const p = pageOf(t), file = R.oneFile(withFiles(t), p ? p.listAt : t.at, asked);
    if (file && viewOf(file, t)) return `<div class="result-grid" data-one-result>${resultCard(file, t, 0)}</div>`;
    if (!file && !ONE_ASKED.has(id) && needsItems().filter((it) => (it.q ? isReviewQ(it.q) : it.m.subtype === 'review')).slice(0, 3).some((it) => it.id === id)) { ONE_ASKED.add(id); loadPage(t); }
    return '';
  }
  function questionCard(q, where) {
    const m = q.message, qb = qbOf(q), id = m.id;
    if (isReviewQ(q)) return reviewCard(q, where);
    const picked = V.answered[id];
    if (picked) {
      const waits = !reachable(wsById(m.from));
      return `<article class="qcard" data-phase="${waits ? 'pending' : 'sent'}" data-qcard="${esc(id)}"><p class="qmeta meta">${esc(qHead(q, where))}</p><h3>${rich(qb.title || qb.text)}</h3>
        <p class="x-chosen">${ic('check', 14)} ${esc(picked)}</p><p class="qstatus ${waits ? 'notsent' : 'sent'}" role="status">${waits ? 'Your answer waits and goes out when the workspace is back.' : 'Answered from this browser.'}</p></article>`;
    }
    const opts = Array.isArray(qb.options) ? qb.options : [];
    const own = !qb.proposal && !qb.scope && !opts.some((o) => OWNLESS.has(o));
    const dis = V.answering[id] ? ' disabled' : '';
    const t = qTicket(q);
    // the ticket's title is said once (in the top line, or by the ticket page itself)
    const title = qb.title && qb.title !== qb.text && !(t && qb.title === t.title) ? `<h3>${rich(qb.title)}</h3><p class="muted">${rich(qb.text)}</p>` : `<h3>${rich(qb.text)}</h3>`;
    const link = where !== 'ticket' && t ? `<button type="button" class="btn ghost sm x-open-t" data-open-ticket="${esc(t.id)}">Open ticket</button>` : '';
    let body;
    if (V.own[id]) {
      body = `<form class="qeditor" data-own="${esc(id)}"><label for="own-${esc(id)}">Your answer</label><textarea class="input" id="own-${esc(id)}" name="text" rows="3" maxlength="4000" required></textarea>
        <div class="row"><button type="button" class="btn ghost sm" data-own-back="${esc(id)}">Back to the choices</button><button type="submit" class="btn primary sm"${dis}>Send answer</button></div></form>`;
    } else {
      body = `<div class="qoptions x-qoptions">${opts.map((o) => `<button type="button" class="btn outline qoption${o === qb.recommended ? ' suggested' : ''}" data-answer="${esc(o)}" data-q="${esc(id)}"${dis}><span>${esc(QWORD[o] || o)}</span>${o === qb.recommended ? '<span class="suggested-label">Suggested</span>' : ''}</button>`).join('')}
        ${own ? `<button type="button" class="btn outline qoption x-own" data-own-open="${esc(id)}"${dis}>${ic('pencil', 14)}<span>Write your own</span></button>` : ''}</div>`;
    }
    const why = !V.own[id] && opts.includes(qb.recommended) && !qb.request_card ? whyLine(QWORD[qb.recommended] || qb.recommended, qb.because) : '';
    const busy = V.answering[id] ? `<p class="qstatus pending" role="status"><span class="spinner x-spin" aria-hidden="true"></span> Sending…</p>` : '';
    return `<article class="qcard" aria-label="Question" data-qcard="${esc(id)}"><p class="qmeta meta">${esc(qHead(q, where))}</p>${title}${qb.scope ? `<p class="meta">Always covers: ${esc(qb.scope)}</p>` : ''}${why}${body}${busy}${link ? `<div class="row">${link}</div>` : ''}</article>`;
  }

  // ---- review cards ----
  // The pictures of a card: images it sent (card_files) are fetched with this browser's sign-in and shown from a
  // blob: address; html and svg are never shown inline (they only get a name and the words "Open on the computer").
  const IMG_MIME = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif']);
  const blobUrls = new Map(); // blob_id -> object URL | 'loading' | 'failed'
  function blobsDrop() { for (const u of blobUrls.values()) if (String(u).startsWith('blob:')) URL.revokeObjectURL(u); blobUrls.clear(); }
  function blobImg(f, alt) {
    if (!f || !f.blob_id) return '';
    if (!IMG_MIME.has(f.mime)) return `<span class="file-chip"><span class="file-type">${esc((f.name.split('.').pop() || 'file').slice(0, 4).toUpperCase())}</span><span><strong>${esc(f.name)}</strong><br><span class="meta">Open on the computer</span></span></span>`;
    const u = blobUrl(f.blob_id);
    if (u) return `<img class="x-pic" src="${esc(u)}" alt="${esc(alt || f.name)}">`;
    return `<span class="x-pic x-pic-wait" role="img" aria-label="${esc(alt || f.name)}">${u === null ? esc(f.name) : '<span class="skeleton"></span>'}</span>`;
  }
  // the address to show a fetched file from: '' while it is fetched (this starts it), null when that failed
  function blobUrl(id) {
    const u = blobUrls.get(id);
    if (!u) { loadBlob(id); return ''; }
    return u === 'loading' ? '' : u === 'failed' ? null : u;
  }
  // One that failed on a bad line is asked for again by itself, after 5 s, then 10, 20, 40 and every minute (ORCH-6537:
  // it stayed a name until the page was loaded again); one the relay does not have or give is not.
  const BLOB_AGAIN = 5000;
  async function loadBlob(id, tries = 0) {
    if (!tries) blobUrls.set(id, 'loading');
    try {
      const h = DEV.web ? webHeaders() : { 'X-Orch-Phone': DEV.id, Authorization: 'Bearer ' + DEV.token };
      const r = await fetch('/v1/phone/blobs/' + encodeURIComponent(id), { headers: h, credentials: DEV.web ? 'same-origin' : 'omit', cache: 'no-store' });
      if (!r.ok) throw Object.assign(new Error(String(r.status)), { status: r.status });
      const got = await r.blob();
      if (!blobUrls.has(id)) return; // signed out meanwhile
      blobUrls.set(id, URL.createObjectURL(got));
    } catch (x) {
      if (!blobUrls.has(id)) return;
      blobUrls.set(id, 'failed');
      if (![400, 401, 403, 404, 410].includes(x.status)) setTimeout(() => { if (blobUrls.get(id) === 'failed') loadBlob(id, tries + 1); }, Math.min(60000, BLOB_AGAIN * 2 ** Math.min(tries, 6)));
      if (tries) return; // it is drawn as failed already
    }
    redraw();
  }
  function leafHtml(leaf, files) {
    if (!leaf || !leaf.src) return '';
    if (leaf.src.file == null) return `<span class="meta">Open on the computer to see it.</span>`;
    return blobImg(files[leaf.src.file], leaf.alt);
  }
  function previewHtml(card, files, id) {
    const p = card.preview;
    if (!p) return '';
    if (p.type === 'options') {
      const pick = V.picked[id];
      return `<div class="x-drafts" role="radiogroup" aria-label="Pick one">${p.options.map((o) => `<button type="button" class="x-draft" role="radio" aria-checked="${pick === o.id}" data-pick="${esc(o.id)}" data-q="${esc(id)}">${o.preview ? leafHtml(o.preview, files) : ''}<span class="x-draft-cap"><strong>${esc(o.title)}</strong>${o.text ? `<span class="meta">${esc(o.text)}</span>` : ''}</span></button>`).join('')}</div>`;
    }
    if (p.type === 'compare') return `<div class="x-compare"><figure>${leafHtml(p.before, files)}<figcaption class="meta">Before</figcaption></figure><figure>${leafHtml(p.after, files)}<figcaption class="meta">After</figcaption></figure></div>${p.note ? `<p class="meta">${esc(p.note)}</p>` : ''}`;
    return `<div class="x-preview">${leafHtml(p, files)}</div>`;
  }

  function reviewCard(q, where) {
    const m = q.message, qb = qbOf(q), id = m.id, card = qb.card || null, files = Array.isArray(qb.card_files) ? qb.card_files : [];
    const t = qTicket(q), w = wsById(m.from);
    const eyebrow = card ? KIND_WORD[card.kind] || 'To look at' : 'Ready for your look';
    const title = (card && card.title) || qb.title || qb.text;
    const top = where === 'ticket' ? '' : `<p class="meta">${esc([w && w.name, t && t.title].filter(Boolean).join(' · '))}</p>`;
    const picked = V.answered[id];
    if (picked) {
      return `<section class="card pad x-review" data-phase="sent" data-qcard="${esc(id)}"><p class="eyebrow">${esc(eyebrow)}</p><h2 class="x-h2">${esc(title)}</h2>${top}<p class="x-chosen">${ic('check', 14)} ${esc(picked)}</p><p class="qstatus sent" role="status">Sent from this browser. The workspace decides what happens next.</p></section>`;
    }
    const why = card ? [card.why, card.need, card.then].filter(Boolean) : qb.title && qb.text !== qb.title ? [qb.text] : [];
    const btns = card || qb.digest ? R.reviewButtons(card || {}) : (qb.options || []).map((o) => ({ answer: o, label: QWORD[o] || o, primary: o === qb.recommended }));
    const dis = V.answering[id] ? ' disabled' : '';
    const open = card && card.open ? `<a class="btn ghost sm" href="${esc(/^https?:\/\//.test(card.open) ? card.open : 'https://' + card.open)}" target="_blank" rel="noopener noreferrer">${ic('external', 14)} Open the link</a>` : '';
    const link = where !== 'ticket' && t ? `<button type="button" class="btn ghost sm" data-open-ticket="${esc(t.id)}">Open ticket</button>` : '';
    return `<section class="card pad attention x-review" aria-labelledby="rv-${esc(id)}" data-qcard="${esc(id)}">
      <p class="eyebrow">${esc(eyebrow)}</p><h2 class="x-h2" id="rv-${esc(id)}">${esc(title)}</h2>${top}
      ${why.map((x) => `<p class="muted">${rich(x)}</p>`).join('')}
      ${card ? previewHtml(card, files, id) : where !== 'ticket' ? oneResult(t, id, m.created_at) : ''}
      <div class="field"><label for="rvc-${esc(id)}">Comment (optional)</label><textarea class="input x-comment" id="rvc-${esc(id)}" data-comment="${esc(id)}" placeholder="What should change?" maxlength="2000"></textarea></div>
      <div class="actions">${btns.map((b) => `<button type="button" class="btn ${b.primary ? 'primary' : 'outline'}" data-q="${esc(id)}" ${b.verdict ? `data-verdict="${esc(b.verdict)}"` : `data-answer="${esc(b.answer)}"`}${dis}>${esc(b.label)}</button>`).join('')}${open}${link}</div>
      ${V.answering[id] ? `<p class="qstatus pending" role="status"><span class="spinner x-spin" aria-hidden="true"></span> Sending…</p>` : ''}
    </section>`;
  }

  // Answer a question: a plain answer (a choice or the person's own words), or a verdict on a review card.
  async function answerQ(qid, body, shown) {
    if (V.answering[qid]) return;
    V.answering[qid] = true; redraw();
    try {
      const id = (V.answerIds[qid] = V.answerIds[qid] || cid()); // a retry of the same answer is not a second one
      const q = D.questions.find((x) => x.message.id === qid); // now: a refresh meanwhile takes the answered one off the list
      await api('POST', '/v1/phone/answer', { question_message_id: qid, client_id: id, ...body });
      V.answered[qid] = shown;
      if (q) { V.answeredQ[qid] = q; reviewedPut(q, body); }
      delete V.own[qid];
      if (q) walked(q.message.from, q.message.ticket);
      if (!nextBar()) toast('Answer sent.'); // the bar to the next one says it, and nothing covers it
      refresh();
    } catch (x) {
      if (x instanceof Cut) return cut();
      toast(x.message, true);
      if (x.status === 409) refresh();
    } finally { delete V.answering[qid]; redraw(); }
  }
  function answerVerdict(qid, verdict, el) {
    const q = D.questions.find((x) => x.message.id === qid); if (!q) return;
    const qb = qbOf(q), box = wordsBox(qid, el), note = box ? box.value.trim() : '';
    if (verdict === 'talk' && !note) { if (box) { box.focus(); box.setAttribute('aria-invalid', 'true'); } return toast('Write what should change, then press Ask for changes.', true); }
    const card = qb.card || {}, picked = card.preview && card.preview.type === 'options' ? V.picked[qid] || null : null;
    if (verdict === 'ok' && card.kind === 'choice' && card.preview && card.preview.type === 'options' && !picked) return toast('Pick one first.', true);
    const btn = R.reviewButtons(card).find((b) => b.verdict === verdict) || { label: verdict };
    const pickTitle = picked ? ((card.preview.options.find((o) => o.id === picked) || {}).title || picked) : '';
    const said = (label) => (verdict === 'talk' ? 'Ask for changes: ' + note : pickTitle ? label + ': ' + pickTitle : label);
    // the page shows the button's word; the answer that is sent keeps the card's own label (ORCH-5400)
    const shown = said(btn.label), words = verdict === 'ok' ? said(card.ok_label || 'Looks good') : shown;
    const v = { verdict, digest: qb.digest };
    if (verdict !== 'no' && picked) v.picked = picked;
    if (note && verdict !== 'no') v.note = { words: { text: note } };
    if (!qb.digest) return answerQ(qid, { answer: verdict === 'talk' ? 'changes' : 'accept' }, shown); // an old review question
    return answerQ(qid, { answer: words.slice(0, 2000), verdict: v }, shown);
  }
