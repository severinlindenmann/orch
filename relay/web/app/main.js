/* main: what a click, a typed answer, a file or the voice button does, and the start. */
  // V (data.js) holds the view; these are the parts the screens added.
  Object.assign(V, { tab: 'chats', kind: null, lastList: 'chats', own: {}, answering: {}, picked: {}, files: {}, up: {}, settings: null, installPrompt: null, rec: null, recBusy: false, newWs: null });

  // The picked files and the @ names belong to their chat (ORCH-5839): another chat has its own.
  const convoNow = () => V.kind + ':' + V.id;
  Object.defineProperty(V, 'staged', { get: () => (V.files[convoNow()] = V.files[convoNow()] || []), set: (l) => { V.files[convoNow()] = l; } });
  Object.defineProperty(V, 'mentions', { get: () => (drafts[convoNow()] = drafts[convoNow()] || { text: '', mentions: [] }).mentions });

  function go(kind, id) {
    if (kind !== V.kind || (id || null) !== V.id) { V.newsOff = null; V.walk = null; stopRec(true); }
    V.kind = kind; V.id = id || null; V.gen += 1;
    if (kind === 'ticket') { loadPage(tById(id)); D.thread = []; render(); loadThread().then(render).catch((x) => { if (x instanceof Cut) cut(); }); return; }
    if (kind === 'settings') loadSettings();
    render();
    const h = $('#b-thread h1'); if (h && matchMedia('(max-width:720px)').matches) { h.setAttribute('tabindex', '-1'); h.focus({ preventScroll: true }); }
  }
  // the tab stays across a reload of this tab (sessionStorage ends with the tab)
  const TABKEY = 'orch.app.tab';
  try { const k = sessionStorage.getItem(TABKEY); if (['chats', 'tickets', 'needs', 'start'].includes(k)) { V.tab = k; V.lastList = k; } } catch (_) { /* private window */ }
  // ORCH-4249: the relay page /login comes here as /app#start: Your workspaces first
  if (location.hash === '#start') { V.tab = 'start'; V.lastList = 'start'; try { sessionStorage.setItem(TABKEY, 'start'); } catch (_) { /* private window */ } history.replaceState(null, '', location.pathname); }
  function setTab(tab) {
    V.tab = tab;
    try { if (tab !== 'settings') sessionStorage.setItem(TABKEY, tab); } catch (_) { /* private window */ }
    if (tab !== 'settings') V.lastList = tab;
    if (tab === 'settings') return go('settings');
    // on a phone a tab shows its list; on a computer the open pane stays
    if (matchMedia('(max-width:720px)').matches || V.kind === 'settings') { V.kind = null; V.picked0 = true; }
    // ORCH-4249: Your workspaces takes the whole width on a computer (a pinned file still opens beside it)
    else if (tab === 'start' && V.kind !== 'view') { V.kind = null; V.id = null; V.picked0 = true; }
    else if (!V.kind) V.picked0 = false;
    render();
  }

  // ---- sending: a text with files (up to 25 MB each), to a workspace's chat, a ticket, or as a new ticket ----
  // One upload at a time per browser (the relay takes no second one), so a second chat's files wait for the first's.
  let upTail = Promise.resolve();
  function upload(staged) {
    const mine = upTail.then(() => uploadNow(staged));
    upTail = mine.catch(() => {});
    return mine;
  }
  async function uploadNow(staged) {
    const out = [], files = [];
    for (const s of staged) {
      if (!s.blob) s.blob = await api('POST', '/v1/phone/blobs', undefined, s.file);
      const mime = mimeOf(s.file);
      out.push({ blob_id: s.blob.blob_id, kind: mime.startsWith('image/') ? 'image' : 'file', name: s.name.slice(0, 255) || 'file', size: s.blob.size, mime });
      files.push({ blob_id: s.blob.blob_id, size: s.blob.size, sha256: s.blob.sha256 });
    }
    return { attachments: out, files };
  }
  const mimeOf = (f) => (/^[a-z]+\/[a-z0-9.+-]+$/i.test(f.type) ? f.type : 'application/octet-stream');
  // Files go up first, then the text goes into the outbox (offline.js), which sends it. convo: the chat of the message
  // box it was written in, busy only while its files go up. Gives the text's id: outcome(id) says how it went.
  async function sendText(to, fields, staged, convo) {
    const body = { to, client_id: cid(), ...fields };
    if (!staged.length) return outboxAdd(body, [], convo, staged);
    if (convo) { V.up[convo] = { all: staged.length, pictures: staged.filter((s) => mimeOf(s.file).startsWith('image/')).length }; render(); }
    // busy until the outbox has the text: Send pressed a moment earlier would send the same words and files twice
    const dev = DEV;
    try {
      const up = await upload(staged);
      if (DEV !== dev) throw new Error('You were signed out before the file was up. Sign in and send it again.');
      body.attachments = up.attachments; return await outboxAdd(body, up.files, convo, staged);
    } finally { delete V.up[convo]; }
  }
  const QUEUED_WORDS = 'No connection. Your text waits here and goes out by itself when the connection is back.';
  function sendError(x) {
    V.sending = false;
    if (x instanceof Cut) return cut();
    toast(x.code === 'missing_signature' || x.code === 'key_needed' ? NOKEY_SEND : x.message || 'The relay could not be reached. Press Send again.', true);
    redraw();
  }

  // ---- voice: recorded here, written down by the relay, put in the box to read before it is sent ----
  let rec = null;
  // Send while it listens (ORCH-5784): the recording ends, its words come into the box to read, then Send sends them.
  const sendEndsRec = () => { if (!V.rec) return false; if (!V.recBusy) stopRec(false); return true; };
  // The relay writes down two minutes at a time (ORCH-7056): a longer recording is made in pieces, each cut at a quiet
  // moment of its last 20 seconds, and written down in order. It stops by itself after half an hour.
  const REC_MAX = 1800e3, REC_PIECE = 110e3, REC_QUIET = 20e3;
  const VOICE_NOTE = '(Voice transcript: some words may be misheard.)', VOICE_GAP = '[part missing]';
  const recOpts = (r) => (r.type ? { mimeType: r.type, audioBitsPerSecond: 32000 } : undefined);
  function meterOn(r) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    try { r.audio = new AC(); r.meter = r.audio.createAnalyser(); r.meter.fftSize = 16384; /* a third of a second: a pause, not the gap between two syllables */ r.audio.resume().catch(() => {}); r.audio.createMediaStreamSource(r.stream).connect(r.meter); } catch (_) { r.meter = null; }
  }
  const micOff = (r) => { clearTimeout(r.timer); r.stream.getTracks().forEach((t) => t.stop()); if (r.audio) { r.audio.close().catch(() => {}); r.audio = null; r.meter = null; } };
  function quiet(r) {
    if (!r.meter || r.audio.state !== 'running') return false; // a meter that sleeps hears silence everywhere
    const s = new Uint8Array(r.meter.fftSize); r.meter.getByteTimeDomainData(s);
    return Math.sqrt(s.reduce((a, v) => a + ((v - 128) / 128) ** 2, 0) / s.length) < 0.0125;
  }
  // The sound comes every second, also from a tab in the background, where timers sleep: that is the clock.
  function recPiece(r) {
    const mr = new MediaRecorder(r.stream, recOpts(r)), p = { parts: [], ended: false, mr };
    mr.ondataavailable = (e) => {
      if (e.data && e.data.size) p.parts.push(e.data);
      const age = Date.now() - r.at;
      if (r.mr !== mr || r.ending || age < REC_PIECE - REC_QUIET || (age < REC_PIECE && !quiet(r))) return;
      try { recPiece(r); } catch (_) { return; } // the next piece listens before this one stops
      mr.stop();
    };
    mr.onstop = () => { p.ended = true; if (r.mr === mr) r.ending = true; if (r.ending && r.pieces.every((x) => x.ended)) finishRec(r); };
    mr.start(1000);
    r.pieces.push(p); r.mr = mr; r.at = Date.now();
  }
  async function startRec(where) {
    if (V.rec) return stopRec(false);
    if (startRec.asking) return; // a second press while the browser still asks for the microphone: one recording
    startRec.asking = true;
    try {
      const dev = DEV, stream = await navigator.mediaDevices.getUserMedia({ audio: true }).finally(() => { startRec.asking = false; });
      if (DEV !== dev) { stream.getTracks().forEach((t) => t.stop()); return; } // signed out while the browser asked
      const type = ['audio/webm', 'audio/mp4'].find((t) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) || '';
      rec = { stream, type, pieces: [], where, convo: convoNow(), drop: false, timer: setTimeout(() => stopRec(false), REC_MAX) };
      meterOn(rec);
      recPiece(rec);
      V.rec = where; V.recBusy = false; render();
    } catch (_) { toast('This browser may not use the microphone. Allow it in the browser, or type instead.', true); }
  }
  function stopRec(drop) {
    if (!rec) return;
    if (drop) { recDrop(); return render(); }
    const r = rec;
    r.drop = false; r.ending = true;
    try { r.mr.stop(); } catch (_) { r.pieces.at(-1).ended = true; if (r.pieces.every((x) => x.ended)) finishRec(r); }
    micOff(r);
  }
  // The recording is thrown away and the microphone let go, with nothing drawn (also at sign-out, signin.js).
  function recDrop() {
    if (rec) { rec.drop = true; rec.ending = true; try { rec.mr.stop(); } catch (_) { /* not started */ } micOff(rec); }
    rec = null; V.rec = null; V.recBusy = false;
  }
  async function finishRec(r) {
    if (!r || r.drop || r.done) return;
    r.done = true; micOff(r);
    rec = null; V.recBusy = true; render();
    const dev = DEV;
    try {
      const out = await writeDown(r, () => DEV === dev);
      if (DEV !== dev) return; // signed out meanwhile: the words are not for whoever signs in next
      const box = r.convo !== convoNow() ? null : r.where === 'new' ? $('#new-text') : $('[data-composer] [name=text]');
      if (box && out.text) { const was = box.value.replace(VOICE_NOTE, '').trim(); box.value = (was ? was + ' ' : '') + out.text + '\n\n' + VOICE_NOTE; draftKeep(); box.focus(); growBox(); }
      else if (out.text) draftBack(r.convo, out.text + '\n\n' + VOICE_NOTE); // another chat is open by now: the words wait in their own
      else toast('Nothing could be understood. Try again or type it.', true);
      if (out.missing) toast('A part could not be written down. It is marked in the text.', true);
    } catch (x) {
      if (DEV !== dev) return;
      if (x instanceof Cut) return cut();
      toast(x.code === 'transcription_off' ? 'Voice is not set up on this relay yet. Type it instead.' : x.message, true);
    } finally { if (DEV === dev) { V.rec = null; V.recBusy = false; render(); } }
  }

  // The pieces to words, in order; each gets two more tries when the relay is busy or out of reach. A piece that still
  // does not work is marked where it is (after a first one that fails the others get one try, no long wait); when no
  // piece works, the reason is thrown.
  async function writeDown(r, still) {
    const words = []; let missing = null, heard = false;
    for (const p of r.pieces.filter((x) => x.parts.length)) {
      const blob = new Blob(p.parts, { type: (p.mr.mimeType || 'audio/webm').split(';')[0] });
      for (const pause of [2000, 5000, 0]) {
        try {
          const out = await api('POST', '/v1/phone/transcribe', undefined, blob);
          heard = true;
          if (out && out.text) words.push(out.text.trim());
          break;
        } catch (x) {
          if (x instanceof Cut || !still()) throw x;
          const again = !x.status || x.status === 429 || (x.status >= 500 && x.code !== 'transcription_off');
          if (pause && again && r.pieces.length > 1 && (heard || !missing)) { await new Promise((ok) => setTimeout(ok, pause)); if (still()) continue; throw x; }
          if (x.code === 'transcription_off') throw x;
          missing = x; words.push(VOICE_GAP);
          break;
        }
      }
      if (!still()) break;
    }
    if (missing && !heard) throw missing;
    return { text: heard && words.some((w) => w !== VOICE_GAP) ? words.join(' ') : '', missing: !!missing };
  }

  // ---- settings ----
  function muteUntil(k) {
    const d = new Date();
    if (k === '1h') return new Date(Date.now() + 3600e3).toISOString();
    if (k === 'eve') { d.setHours(18, 0, 0, 0); if (d <= new Date()) d.setDate(d.getDate() + 1); return d.toISOString(); }
    if (k === 'morning') { d.setDate(d.getDate() + 1); d.setHours(8, 0, 0, 0); return d.toISOString(); }
    if (k === 'forever') return 'forever';
    return null;
  }
  async function patchSettings(p) {
    try { V.settings = await api('PATCH', '/v1/phone/settings', p); toast('Saved.'); } catch (x) { if (x instanceof Cut) return cut(); toast(x.message, true); }
    render();
  }
  async function setShared(on) {
    try {
      await api('POST', '/app/shared', { on });
    } catch (x) { if (x instanceof Cut) return cut(); toast(x.message, true); return render(); }
    SHARED = on;
    if (on) { MEMKEY = DKEY; webMark(false); clearTimeout(F.saveT); F.saveT = null; await feedForget(); await keysDrop(); const { me, out } = P; await offlineForget(); P.me = me; P.out = out; /* still signed in: notifications can be turned on again once this is off, and what waits still goes out */ try { localStorage.removeItem(INSTALL_NO); } catch (_) { /* nothing kept */ } hereSave(); hereSync(); toast('Nothing is kept on this computer now. You are signed out when the browser closes.'); }
    else { webMark(true); if (DKEY && await keyPut(DEV.id, DKEY).then(() => true, () => false)) MEMKEY = null; feedSave(); draftsSave(); await swStart(); hereSave(); hereSync(); toast('This browser keeps your messages again, so the next start is quick.'); }
    render();
  }

  // ---- events ----
  document.addEventListener('click', async (e) => {
    const el = e.target.closest('button,a,[data-pick]');
    if (!el) return;
    const d = el.dataset;
    if (moreClick(e, el, d)) return; // step 4's parts (more.js)
    if (d.signin !== undefined) return signIn();
    if (d.connRetry !== undefined) { F.tries = 0; return feedLive(); }
    if (d.older !== undefined) return loadOlder();
    if (d.tab) return setTab(d.tab);
    if (d.go) { $$('details[open]').forEach((x) => { x.open = false; }); if (d.go === 'settings' && matchMedia('(max-width:720px)').matches) return setTab('settings'); return go(d.go); }
    if (d.openChat) return go('chat', d.openChat);
    if (d.nextClose !== undefined) { V.walk = null; return render(); }
    if (d.openTicket) { if (V.tab === 'settings') V.tab = 'tickets'; return go('ticket', d.openTicket); }
    if (d.back !== undefined) { V.kind = null; V.picked0 = true; stopRec(true); return render(); }
    if (d.v2Answer || d.v2Decide) {
      const m = findRow(d.item); if (!m || el.disabled) return;
      const det = el.closest('details'); if (det) det.open = false;
      return d.v2Answer ? answer(m, d.v2Answer, el) : decide(m, d.v2Decide, d.scope);
    }
    if (d.stopRun) { const t = tById(d.stopRun); if (t && !el.disabled) return stopRun(t); return; }
    if (d.continueRun) {
      const t = tById(d.continueRun); if (!t || el.disabled) return;
      V.sending = true; render(); // a text on the ticket is what lets a stopped helper go on
      try { if (await sendText(t.ws, { text: 'Continue', ticket: t.ticket }, []).then(outcome) === 'queued') toast(QUEUED_WORDS); } catch (x) { return sendError(x); }
      V.sending = false; try { await refresh(); } catch (x) { if (x instanceof Cut) return cut(); }
      return redraw();
    }
    if (d.verdict) return answerVerdict(d.q, d.verdict, el);
    if (d.answer !== undefined && d.q) {
      const q = D.questions.find((x) => x.message.id === d.q); const qb = q ? qbOf(q) : {};
      const box = wordsBox(d.q, el), note = box ? box.value.trim() : '';
      const shown = QWORD[d.answer] || d.answer;
      await answerQ(d.q, { answer: d.answer }, shown);
      // an old review question has no place for words: the comment goes to the ticket's chat, so it is not lost
      if (note && q && q.message.ticket && V.answered[d.q]) sendText(q.message.from, { text: note, ticket: q.message.ticket }, []).catch((x) => { if (x instanceof Cut) return cut(); toast(x.message || 'Your comment did not reach the workspace.', true); });
      return qb;
    }
    if (d.ownOpen) { V.own[d.ownOpen] = true; render(); const t = $(`#own-${CSS.escape(d.ownOpen)}`); if (t) t.focus(); return; }
    if (d.ownBack) { delete V.own[d.ownBack]; return render(); }
    if (d.pick && d.q) { V.picked[d.q] = d.pick; return render(); }
    if (d.unstage !== undefined) { if (!V.up[convoNow()]) V.staged.splice(Number(d.unstage), 1); return render(); }
    if (d.mic) { e.preventDefault(); return V.rec ? stopRec(false) : startRec(d.mic); }
    if (d.recCancel !== undefined) return stopRec(true);
    if (d.installGo !== undefined && V.installPrompt) { const p = V.installPrompt; V.installPrompt = null; try { await p.prompt(); const c = await p.userChoice; if (c && c.outcome === 'dismissed') installDismiss(); } catch (_) { /* the browser said no */ } return render(); }
    if (d.installNo !== undefined) { installDismiss(); return render(); }
    if (d.notifyGo !== undefined) return notifyOn();
    if (d.notifyNo !== undefined) { notifyDismiss(); return render(); }
    if (d.notifySet !== undefined) return el.getAttribute('aria-checked') === 'true' ? notifyOff(false) : notifyOn();
    if (d.set === 'mute_all') return patchSettings({ mute_all_until: el.getAttribute('aria-checked') === 'true' ? null : 'forever' });
    if (d.set === 'swiss_german') return patchSettings({ swiss_german: el.getAttribute('aria-checked') !== 'true' });
    if (d.newsSet) return newsSet(d.newsSet === 'on');
    if (d.sharedSet !== undefined) return setShared(el.getAttribute('aria-checked') !== 'true');
    if (d.picture) {
      const u = blobUrl(d.picture); if (!u) return;
      const dlg = $('#picture'), get = dlg.querySelector('[data-download]'), img = dlg.querySelector('img');
      $('#picture-h').textContent = d.name; img.src = u; img.alt = d.name;
      get.dataset.download = d.picture; get.dataset.name = d.name;
      return dlg.showModal();
    }
    if (d.download) {
      // a PDF opens in its own tab, asked for in the click itself; a browser that opens none gets the file
      const pdf = /\.pdf$/i.test(d.name || ''), tab = pdf ? window.open('', '_blank') : null;
      try {
        const h = DEV.web ? webHeaders() : { 'X-Orch-Phone': DEV.id, Authorization: 'Bearer ' + DEV.token };
        const r = await fetch('/v1/phone/blobs/' + encodeURIComponent(d.download), { headers: h, credentials: DEV.web ? 'same-origin' : 'omit', cache: 'no-store' });
        if (!r.ok) throw new Error();
        const a = document.createElement('a'); a.href = URL.createObjectURL(pdf ? new Blob([await r.arrayBuffer()], { type: 'application/pdf' }) : await r.blob());
        if (tab) { tab.opener = null; tab.location.replace(a.href); return; }
        a.download = d.name || 'file'; a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      } catch (_) { if (tab) tab.close(); toast('This file could not be fetched. Open it on the computer.', true); }
      return;
    }
    if (d.signout !== undefined || d.signoutAll !== undefined) {
      $$('details[open]').forEach((x) => { x.open = false; });
      V.signoutAll = d.signoutAll !== undefined;
      $('#signout-h').textContent = V.signoutAll ? 'Sign out on every browser?' : 'Sign out of this browser?';
      const waiting = P.out.length ? (P.out.length === 1 ? ' The text that waits for the connection is deleted too.' : ` The ${P.out.length} texts that wait for the connection are deleted too.`) : '';
      $('[data-signout-text]').textContent = (V.signoutAll ? 'This browser, your other browsers and the dashboards you opened with your relay account sign out. You sign in again with your name, password and code.' : SHARED ? 'Nothing stays on this computer.' : 'Nothing stays in this browser. You can sign in again with your relay account.') + waiting;
      return $('#signout').showModal();
    }
    if (d.closeDialog !== undefined) return el.closest('dialog').close();
    if (d.signoutYes !== undefined) {
      $$('dialog[open]').forEach((x) => x.close());
      try { await api('POST', DEV.web ? (V.signoutAll ? '/app/signout-all' : '/app/signout') : '/v1/phone/signout'); } catch (x) {
        // 401 = the relay already cut it off. Anything else: the token still works, so stay and say it.
        if (!(x instanceof Cut)) { toast('Sign-out did not work. Check the connection and try again.', true); return; }
      }
      endSession('left');
    }
  });
  // nothing is drawn while a button is pressed (feed.js redraw)
  document.addEventListener('pointerdown', pressStart, true);
  document.addEventListener('pointerup', pressEnd, true);
  document.addEventListener('pointercancel', pressEnd, true);
  // an open More… stays open while new items redraw the page
  document.addEventListener('toggle', (e) => { const det = e.target; if (!det.matches || !det.matches('[data-more]')) return; if (det.open) F.moreOpen = det.dataset.more; else if (F.moreOpen === det.dataset.more) F.moreOpen = null; }, true);
  document.addEventListener('input', (e) => { if (e.target.matches('[data-composer] [name=text], [data-new] [name=text]')) draftKeep(); if (e.target.matches('[data-comment]')) e.target.removeAttribute('aria-invalid'); });
  document.getElementById('picture').addEventListener('close', pictureClear);
  // ORCH-6737: the account menu at the top right closes with Escape and with a click beside it
  const accountMenu = () => document.querySelector('.b-me[open]');
  document.addEventListener('pointerdown', (e) => { const m = accountMenu(); if (m && !m.contains(e.target)) m.open = false; }, true);
  document.addEventListener('keydown', (e) => { const m = e.key === 'Escape' && accountMenu(); if (m) { m.open = false; m.querySelector('summary').focus(); } });
  // The message box grows while it is typed in. With a mouse and keyboard Enter sends and Shift+Enter starts a new
  // line; on a touch screen Enter starts a new line and the Send button sends.
  document.addEventListener('input', (e) => { if (e.target.matches('[data-composer] [name=text]')) growBox(); });
  window.addEventListener('resize', () => growBox()); // a turned phone or a narrower window wraps the words anew
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.shiftKey || e.isComposing || e.keyCode === 229 || e.defaultPrevented || !e.target.matches('[data-composer] [name=text]')) return;
    if (matchMedia('(pointer: coarse)').matches) return;
    e.preventDefault(); e.target.form.requestSubmit();
  });
  document.addEventListener('change', (e) => {
    const t = e.target;
    if (t.matches('[data-attach]')) {
      if (V.up[convoNow()]) { t.value = ''; return; }
      for (const f of t.files) {
        if (f.size > 25 * 1024 * 1024) { toast(f.name + ' is bigger than 25 MB.', true); continue; }
        if (V.staged.length >= 10) { toast('At most 10 files in one message.', true); break; }
        V.staged.push({ file: f, name: f.name, size: f.size });
      }
      t.value = '';
      return render();
    }
    if (t.matches('[data-new] [name=ws]')) { V.newWs = t.value; return; }
    if (t.matches('[data-mute]')) {
      if (t.value === 'keep') return;
      const id = t.dataset.mute, until = muteUntil(t.value);
      api('PATCH', '/v1/phone/workspaces/' + encodeURIComponent(id), { muted_until: until })
        .then(() => { const w = wsById(id); if (w) w.muted_until = until; toast(until ? 'Muted.' : 'Turned on again.'); render(); })
        .catch((x) => { if (x instanceof Cut) return cut(); toast(x.message, true); render(); });
      return;
    }
    if (t.matches('[data-set=speak]')) return patchSettings({ speak: t.value });
    if (t.matches('[data-set=tts_cap_usd]')) return patchSettings({ tts_cap_usd: Number(t.value) });
  });
  document.addEventListener('submit', async (e) => {
    const f = e.target;
    if (f.matches('[data-own]')) {
      e.preventDefault();
      const text = f.elements.text.value.trim(); if (!text) return;
      return answerQ(f.dataset.own, { answer: text }, text);
    }
    if (f.matches('[data-new]')) {
      e.preventDefault();
      if (sendEndsRec()) return;
      const text = f.elements.text.value.trim(), to = (f.querySelector('[name=ws]:checked') || {}).value, convo = convoNow(), staged = V.staged;
      if ((!text && !staged.length) || V.up[convo] || !to) { if (!text) f.elements.text.focus(); return; }
      const review = (f.querySelector('[name=review]:checked') || {}).value !== '0';
      try {
        const id = await sendText(to, { ...(text ? { text } : {}), human_review: review }, staged.slice(), convo);
        V.files[convo] = []; draftSent(convo, text);
        if (convoNow() === convo) go('chat', to); // the text stands there and says how far it is
        const how = await outcome(id);
        if (how !== 'refused') toast(how === 'queued' ? QUEUED_WORDS : 'Sent to ' + ((wsById(to) || {}).name || 'the workspace') + '.');
      } catch (x) { sendError(x); refreshNew(); }
      return;
    }
    if (!f.matches('[data-composer]')) return;
    e.preventDefault();
    if (sendEndsRec()) return;
    const text = f.elements.text.value.trim(), convo = convoNow();
    if ((!text && !V.staged.length) || V.up[convo]) return;
    // Everything is read once here: switching the conversation or picking another file while it sends changes nothing.
    const g = f.dataset.group ? groupByKey(f.dataset.group) : null;
    const t = V.kind === 'ticket' ? tById(V.id) : null, to = g ? g.host : t ? t.ws : V.id, staged = V.staged.slice();
    // a group answer goes to the host's ticket and names its newest text; a ticket text carries the @ members
    const where = g ? { ticket: g.ticket, reply_to: R.groupReplyTo(g) } : t ? { ticket: t.ticket, ...teamField(text) } : { general: true }; // a workspace's own chat is its General chat: no new ticket (ORCH-6216)
    if (g && !where.reply_to) return;
    // only words: the box is free for the next text at once. With files it keeps them until they are up (V.up).
    if (!staged.length) { f.elements.text.value = ''; growBox(); }
    try {
      const id = await sendText(to, { ...(text ? { text } : {}), ...where }, staged, convo);
      V.files[convo] = (V.files[convo] || []).filter((x) => !staged.includes(x));
      draftSent(convo, text);
      const box = staged.length && convoNow() === convo ? $('[data-composer] [name=text]') : null;
      if (box) { box.value = ''; box.readOnly = false; }
      render();
      // what I sent shows: a high message box had pushed the end of the chat out of view (or I was reading further up)
      const sc = convoNow() === convo && $('#b-thread .b-scroll'); if (sc) sc.scrollTop = sc.scrollHeight;
      const inp = convoNow() === convo && $('[data-composer] [name=text]'); if (inp) inp.focus();
      if (await outcome(id) === 'queued') toast(QUEUED_WORDS);
    } catch (x) { sendError(x); } // the files did not go up: they and the words are still in their box
  });
  // the install prompt of Chrome, Edge and Android: kept for the Install button (the row shows only once it came)
  window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); V.installPrompt = e; redraw(); });
  window.addEventListener('appinstalled', () => { V.installPrompt = null; installDismiss(); redraw(); });
  // a phone turned into a computer-wide window (or back): the panes are drawn again for the new width
  matchMedia('(max-width:720px)').addEventListener('change', () => redraw());

  // ---- start ----
  (async () => {
    const host = $('[data-host]'); if (host) host.innerHTML = ic('lock', 14) + ' ' + esc(location.host);
    $$('#tabbar [data-ic]').forEach((el) => { el.innerHTML = ic(el.dataset.ic, 20); });
    if (location.pathname === '/app/signin/back') return finishSignIn();
    openFromHash();
    const me = await meWeb();
    if (me && me.kind === 'web') return startWeb(me, false);
    if (me === OFFLINE && keptWeb()) return startOffline();
    if (DEV && !DEV.web) { await startApp(false); return oldLinkNote(); }
    if (hadWeb()) return cut();
    setState(hadInvite ? 'used' : 'signin');
  })();
