/* DOM adapter for the shared, clock-injectable question state. */
(function (root) {
  'use strict';
  let serial = 0;
  /* A decision as label and value rows (ORCH-6599, the Start of a Factory order): {rows, more}, each [label, [line, ...]].
     `more` stands behind one click, `warn` is one line above the rows (what cannot be undone). With `asks` the card keeps
     its Needs you line (ORCH-6916, a Factory stop). Text only: a helper wrote the values. */
  function factRows(doc, facts) {
    const list = rows => {
      const dl = doc.createElement('dl');
      dl.className = 'facts';
      rows.forEach(([label, lines]) => {
        const dt = doc.createElement('dt'), dd = doc.createElement('dd');
        dt.textContent = label;
        if (lines.length > 1) dd.className = 'stack-sm';  // a wrapped line and the next one stay apart
        lines.forEach(line => { const row = doc.createElement('div'); row.textContent = line; dd.append(row); });
        dl.append(dt, dd);
      });
      return dl;
    };
    const out = facts.rows.length ? [list(facts.rows)] : [];
    if (facts.warn) {
      const warn = doc.createElement('p');
      warn.className = 'warn';
      warn.textContent = facts.warn;
      out.unshift(warn);
    }
    if (facts.more && facts.more.length) {
      const more = doc.createElement('details'), head = doc.createElement('summary');
      more.className = 'disclosure';
      head.textContent = 'The whole plan';
      more.append(head, list(facts.more));
      out.push(more);
    }
    return out;
  }
  function mount(el, question, opts) {
    opts = opts || {};
    const doc = el.ownerDocument;
    const make = (tag, cls, text) => {
      const node = doc.createElement(tag);
      if (cls) node.className = cls;
      if (text !== undefined) node.textContent = text;
      return node;
    };
    const button = (text, cls, click) => {
      const node = make('button', cls, text);
      node.type = 'button';
      node.addEventListener('click', click);
      return node;
    };
    let storage = opts.storage;
    if (!storage) { try { storage = root.localStorage; } catch (_) { /* Optional storage. */ } }
    const state = root.QuestionCardState.create({key: 'orch.q.' + question.ticket + '.' + question.id,
      send: opts.send, storage, clock: opts.clock});
    const compact = opts.compact === true;
    const card = make('article', compact ? 'qcard qcompact' : 'qcard');
    const meta = make('div', 'row qmeta');
    const badge = make('span', 'badge attn', 'Needs you');
    meta.append(badge, make('span', 'muted', question.key || ('Ticket ' + question.ticket)));
    if (question.since) meta.append(make('span', 'faint', question.since));
    /* opts.plain (ORCH-2140 W3): the page already shows the question once above the card, so the card drops its
       Needs you line and repeated title (kept for screen readers). Its choices are the answer tiles (.answer-option,
       ORCH-2388): the one look of a question's choices, the same as on Home, with Suggested marked on its tile. */
    const plain = opts.plain === true;
    /* opts.compact (ORCH-3902, Home's Needs you row): the row already says the question and its ticket, so the card is
       only its choices as small buttons in one line (the suggested one filled when opts.fill: one filled button per
       page), the same 5 s Undo and the same send. No "Write your own" and no Discard: those stay on the full card. */
    const title = make('h3', plain || compact ? 'sr-only' : '', plain ? 'Your answer' : question.title);
    title.id = 'qcard-title-' + (++serial);
    card.setAttribute('aria-labelledby', title.id);
    const status = make('div', 'qstatus');
    status.setAttribute('aria-live', 'polite');
    const controls = make('div', 'qcontrols');
    if (compact) card.append(title, status, controls);
    else if (plain) card.append(title, ...(question.text ? [make('p', 'muted', question.text)] : []), status, controls);
    else if (question.facts) card.append(...(question.facts.asks ? [meta] : []), title, ...factRows(doc, question.facts), status, controls);
    else card.append(meta, title, make('p', 'muted', question.text), status, controls);
    root.FileViewer?.linkify?.(card);
    el.replaceChildren(card);
    let phase, undoButton;
    /* ORCH-6592: words typed as an own answer stay in this tab through a reload and another page (as in the composer's
       draftKey) until they are answered or discarded. Never on a tile card, whose box is filled with the answer itself. */
    const draftAt = 'orch.draft.q:' + question.ticket + '.' + question.id;
    let drafts = opts.drafts;
    if (!drafts) { try { drafts = root.sessionStorage; } catch (_) { /* Optional storage. */ } }
    let secret = false;
    const keep = words => {
      if (question.tiles === true) return;
      if (!words) secret = false;
      try { if (words.trim() && !secret) drafts.setItem(draftAt, words); else drafts.removeItem(draftAt); } catch (_) { /* Optional storage. */ }
    };
    const kept = () => { try { return (question.tiles !== true && drafts.getItem(draftAt)) || ''; } catch (_) { return ''; } };
    let draft = compact ? '' : kept(), asked = '';
    /* ORCH-3400: the helper's reason for its suggested answer (`orch ask --because`), one quiet line under the
       suggested choice, as Live shows it; never under a choice that is not the suggested one. */
    const because = typeof question.because === 'string' ? question.because.trim().slice(0, 300) : '';
    function choices() {
      if (compact) {
        const row = make('div', 'qoptions');
        [...(question.options || [])].sort((a, b) => Number(!!b.suggested) - Number(!!a.suggested)).forEach(option => {
          const node = button(option.text, 'btn sm ' + (option.suggested && opts.fill ? 'primary' : 'outline'), () => {
            const result = state.choose(option.text, {immediate: question.oneTap === true && question.kind == null});
            if (!result.ok) { status.className = 'qstatus error'; status.textContent = result.error; }
          });
          if (option.suggested) node.title = 'Suggested' + (because ? ': ' + because : '');
          /* ORCH-4890: the suggested choice says so on its button; a lone button (Close it) has nothing to stand out from */
          if (option.suggested && question.options.length > 1) node.append(make('span', 'badge', 'Suggested'));
          row.append(node);
        });
        controls.append(row);
        return;
      }
      /* question.tiles (ORCH-6261, a request from another workspace): every choice is a tile that says what it
         does, nothing suggested; no "Write your own" and no Discard (Decline is the way to say no).
         change.text opens the answer for editing (Change, a small button under the tiles). */
      const tiles = question.tiles === true;
      const options = make('div', plain || tiles ? 'answer-options' : 'qoptions');
      /* option.ask (ORCH-6916, Send back at a Factory stop): {label, prefix}. The choice opens one field first; it may
         stay empty. What goes out is the choice itself, or prefix + the words. Undo brings the words back. */
      const asks = [];
      const askForm = (option, opener) => {
        const form = make('form', 'qeditor card pad');
        form.id = title.id + '-ask' + (asks.length + 1);
        form.hidden = !asked;
        const label = make('label', '', option.ask.label), input = make('input', 'input'), send = make('button', 'btn primary', option.text);
        input.id = form.id + '-words';
        input.type = 'text';
        input.maxLength = 380;
        input.autocomplete = 'off';
        input.value = asked;
        input.addEventListener('input', () => { asked = input.value; });
        label.htmlFor = input.id;
        send.type = 'submit';
        const row = make('div', 'row');
        row.append(send);
        form.append(label, input, row);
        form.addEventListener('submit', event => {
          event.preventDefault();
          const words = input.value.trim();
          choose(words ? option.ask.prefix + words : option.text);
        });
        opener.setAttribute('aria-controls', form.id);
        opener.setAttribute('aria-expanded', String(!form.hidden));
        opener.addEventListener('click', () => {
          form.hidden = !form.hidden;
          opener.setAttribute('aria-expanded', String(!form.hidden));
          if (!form.hidden) input.focus();
        });
        asks.push(form);
      };
      [...(question.options || [])].sort((a, b) => Number(!!b.suggested) - Number(!!a.suggested)).forEach(option => {
        const pick = () => { if (!option.ask) choose(option.text, {immediate: question.oneTap === true && question.kind == null}); };
        if (tiles) {
          const tile = button('', 'answer-option' + (option.primary ? ' suggested' : ''), pick);
          const words = make('span', '');
          words.append(make('strong', '', option.text));
          tile.append(words);
          if (option.note) tile.append(make('small', '', option.note));
          options.append(tile);
          return;
        }
        if (plain) {
          const tile = button('', 'answer-option' + (option.suggested ? ' suggested' : ''), pick);
          const words = make('span', '');
          words.append(make('strong', '', option.text));
          if (option.suggested) words.append(make('span', 'badge', 'Suggested'));
          tile.append(words);
          if (option.suggested && because) tile.append(make('small', 'answer-why', because));
          if (option.ask) askForm(option, tile);
          options.append(tile);
          return;
        }
        const node = button('', 'btn qoption' + (option.primary ? ' primary' : option.suggested ? ' suggested' : ''), pick);
        node.append(make('span', '', option.text));
        if (option.ask) askForm(option, node);
        const row = make('span', 'qopt');
        row.append(node);
        if (option.suggested) row.append(make('span', 'suggested-label', 'Suggested'));
        if (option.suggested && because) row.append(make('small', 'muted answer-why', because));
        options.append(row);
      });
      const editor = make('form', 'qeditor');
      editor.hidden = tiles || !draft.trim();  // words not sent yet are seen, not kept behind the button
      const label = make('label', '', 'Your answer');
      const input = make('textarea', 'input');
      input.id = title.id + '-answer';
      label.htmlFor = input.id;
      input.maxLength = 2000;
      input.rows = 3;
      input.value = draft;
      const counter = make('span', 'faint', draft.length + ' / 2000');
      counter.id = input.id + '-count';
      const err = make('div', 'err');
      err.id = input.id + '-error';
      err.setAttribute('aria-live', 'polite');
      input.setAttribute('aria-describedby', counter.id + ' ' + err.id);
      input.addEventListener('input', () => { draft = input.value; keep(draft); counter.textContent = draft.length + ' / 2000'; });
      const send = make('button', 'btn primary', 'Send');
      send.type = 'submit';
      const footer = make('div', 'row');
      footer.append(counter, send);
      editor.append(label, input, footer);
      const change = tiles && question.change ? question.change : null;
      if (change) {
        label.textContent = 'The answer';
        input.rows = 10;
        input.maxLength = 1800;
        input.value = draft || change.text;
        counter.textContent = input.value.length + ' / 1800';
        input.addEventListener('input', () => { counter.textContent = draft.length + ' / 1800'; });
      }
      editor.addEventListener('submit', event => {
        event.preventDefault();
        choose(change ? change.prefix + input.value : input.value);
      });
      const other = button(plain ? 'Write your own…' : 'Something else...', plain ? 'btn ghost sm answer-own' : 'btn quiet', () => {
        editor.hidden = !editor.hidden;
        other.setAttribute('aria-expanded', String(!editor.hidden));
        if (change) {  // while the answer is edited its old Send is not there to be pressed by mistake
          options.hidden = !editor.hidden;
          other.textContent = editor.hidden ? 'Change' : 'Cancel';
        }
        if (!editor.hidden) input.focus();
      });
      editor.id = input.id + '-editor';
      other.setAttribute('aria-controls', editor.id);
      other.setAttribute('aria-expanded', String(!editor.hidden));
      if (tiles) {
        const row = make('div', 'row answer-more');
        if (change) { other.textContent = 'Change'; other.className = 'btn outline'; row.append(other); }
        controls.append(options, ...(row.childNodes.length ? [row] : []), editor, err);
        return;
      }
      const quiet = make('div', 'row answer-more');
      if (plain) controls.append(options, ...asks, other, editor, err);  // under the tiles, as on Home
      else if (question.facts) { quiet.append(other); controls.append(options, ...asks, quiet, editor, err); }  // the quiet ways under the answers
      else { options.append(other); controls.append(options, ...asks, editor, err); }
      /* opts.discard (ORCH-3069): a question that no longer matters (answered another way, done elsewhere) is
         settled in one click without an answer; the helper is told. The host removes the card on success. */
      if (typeof opts.discard === 'function' && !tiles) {
        const drop = button('Discard', 'btn ghost sm qdiscard', async () => {
          if (drop.disabled) return;
          drop.disabled = true;
          status.className = 'qstatus sending';
          status.textContent = 'Discarding…';
          let r;
          try { r = await opts.discard(); } catch (e) { r = {ok: false, text: String(e && e.message || '')}; }
          if (r && r.ok) { keep(''); return; }
          drop.disabled = false;
          status.className = 'qstatus error';
          status.textContent = (r && r.text) || 'Could not discard this question.';
        });
        drop.title = 'It no longer matters: close it without an answer';
        drop.setAttribute('aria-label', 'Discard this question: it no longer matters');
        (question.facts && !plain ? quiet : controls).append(drop);
      }
      function choose(answer, options) {
        const result = state.choose(answer, options);
        if (!result.ok) { err.textContent = result.error; input.setAttribute('aria-invalid', 'true'); }
      }
    }
    function render(s) {
      const previous = phase;
      phase = s.phase;
      card.dataset.phase = phase;
      if (phase === 'pending' && previous === phase) {
        undoButton.textContent = 'Undo ' + s.secondsLeft;
        undoButton.disabled = s.secondsLeft <= 0;
        return;
      }
      const hadFocus = card.contains(doc.activeElement);
      controls.replaceChildren();
      status.className = 'qstatus ' + phase;
      status.textContent = '';
      badge.textContent = phase === 'sent' ? 'Answered' : phase === 'conflict' ? 'Answered elsewhere' : 'Needs you';
      badge.className = 'badge ' + (phase === 'sent' ? 'success' : 'attn');
      if (phase === 'pending') {
        status.textContent = "Answering '" + s.answer + "'...";
        undoButton = button('Undo ' + s.secondsLeft, compact ? 'btn outline sm' : 'btn', () => state.undo());
        controls.append(undoButton);
      } else if (phase === 'sending') {
        status.textContent = "Sending '" + s.answer + "'...";
      } else if (phase === 'sent') {
        keep('');
        status.textContent = ["Answered '" + s.answer + "'", root.QuestionCardState.whoWord(s.who), root.QuestionCardState.viaWord(s.via)].filter(Boolean).join(' · ');
      } else if (phase === 'conflict') {
        keep('');
        status.textContent = 'Someone answered first: ' + root.QuestionCardState.otherLine(s.other);
      } else {
        if (phase === 'undone') status.textContent = 'Not sent.';
        if (phase === 'notsent') status.textContent = "This answer was not sent: '" + s.answer + "'. Answer again.";
        if (phase === 'error') {
          status.textContent = s.message;
          if (/password|token|\bkey\b|secret/i.test(s.message || '')) { secret = true; keep(draft); }  // refused as one: never kept
        }
        choices();
      }
      if (hadFocus) {
        const next = controls.querySelector('button');
        if (next) next.focus();
        else { status.tabIndex = -1; status.focus(); }
      }
    }
    state.init();
    const unsubscribe = state.subscribe(render);
    render(state.getState());
    return {state, reset() { draft = ''; keep(''); state.reset(); }, destroy() { unsubscribe(); state.reset(); card.remove(); }};
  }
  root.QuestionCard = {mount, factRows};
})(window);
