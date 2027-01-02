'use strict';
// Voice into the message box of the new Focus (ORCH-696, draft D feature 13). Speak instead of typing: the browser
// records (UI.voiceRecorder of the design system, composer.js), the server turns the sound into words through the
// relay (POST /api/voice/words; the relay keeps the speech key), and the words land in the box to check and change.
// Nothing is ever sent by itself: the person presses Send.
//   Relay off (or not connected, or a snapshot, or a browser that cannot record): no microphone, no hint (R1.1).
//   Listening: a strip above the box says so with the time, Stop and Cancel; Esc cancels; the microphone is hidden.
//   Then: "Writing down your words…", then the words in the box with draft D's line under it. A refusal (microphone
//   blocked, nothing heard, the relay said no) is one plain sentence in the same place.
const LIVE_VOICE_MAX_SECS = 1800;  // one recording: 30 minutes (owner, ORCH-7056), then it stops by itself
const LIVE_VOICE_PART_SECS = 110;  // it goes to the speech service in pieces: that takes 2 minutes at most (relay-api.md /v1/transcribe)
const LIVE_VOICE_NOTE = '(Voice transcript: some words may be misheard.)';  // core: spoken.py NOTE
const LIVE_VOICE_TEXT = 2000;      // run.send's limit (LIVE_MSG_MAX in livegroups.js); a box's own maxlength wins, none (-1) keeps all
const LIVE_VOICE_SAY = {
  blocked:'The microphone is blocked for this page; allow it in the browser, then try again.',
  none:'No microphone was found on this computer; connect one and press Speak again, or type your message.',
  empty:'No words were heard; try again a little closer to the microphone.',
  failed:'Your words could not be written down right now; try again or type them.',
};
// The Chat box's own lines (draft E round 6): each problem with what to do next, the buttons say the rest.
const VOICE_BOX_SAY = {
  ask:'Your browser asks if orch may use the microphone. Choose Allow there.',
  none:'No microphone found. Plug one in, or type your message.',
  blocked:'The microphone is blocked for this page. Allow it in the browser, then try again.',
  empty:'No words were heard. Try again a little closer to the microphone.',
  failed:'Your words could not be written down. The recording is kept until you decide.',
  later:'Speak now. Your words show up when you press Done.',
};
const LIVE_VOICE_ELSEWHERE = 'Another pane is listening. Stop or cancel it there, then press Speak here.';
const LIVE_VOICE_CUT = 'This box takes no more words, so the end is left out. Send this, then speak the rest.';
const LIVE_VOICE_DONE = 'From your voice. Check the words, change what is wrong, then send.';

// --- the model: plain data, no page (tested in tests/live_voice.test.js) ---
// The microphone shows only while the relay add-on is on and this folder is connected to a relay.
function liveVoiceOn(st, isSnapshot) {
  if (isSnapshot || !st || typeof st !== 'object') return false;
  const rows = Array.isArray(st.settings?.addons) ? st.settings.addons : [];
  return rows.some(a => a && a.name === 'relay' && a.active === true && a.detail?.connected === true);
}
// The words go after what is already typed, never over the box's limit, and under them one line that says they were
// spoken: whoever reads them knows that a wrong word may be a misheard one (ORCH-7056). Spoken twice: the line once.
function liveVoiceJoin(typed, words, max = LIVE_VOICE_TEXT) {
  const was = String(typed || '').replace(/\s+$/, ''), b = String(words || '').trim();
  if (!b) return String(typed || '');
  const a = was.endsWith(LIVE_VOICE_NOTE) ? was.slice(0, -LIVE_VOICE_NOTE.length).replace(/\s+$/, '') : was;
  const joined = a ? a + ' ' + b : b, tail = '\n\n' + LIVE_VOICE_NOTE;
  // max -1: a box with no maxlength, a long text goes whole as a file (ORCH-4280)
  return (max < 0 ? joined : joined.slice(0, (max > 0 ? max : LIVE_VOICE_TEXT) - tail.length)) + tail;
}
// The words do not fit in a box that keeps its limit (a shared chat): the line under it says so.
const liveVoiceOver = (typed, words, max) => max > 0 && liveVoiceJoin(typed, words, max).length < liveVoiceJoin(typed, words, -1).length;
// The pieces of one recording to words, in order, each in its own request: {text, fail}. A busy or unreachable speech
// service gets two more tries per piece. A piece with nothing in it (a pause) is no failure. When a piece still could
// not be written down the whole fails and the page offers Try again; `done` (a Map) keeps the pieces that were written.
async function liveVoiceWrite(files, {signal, failed, answer, done = new Map(), post = (...a) => fetch(...a), wait = ms => new Promise(r => setTimeout(r, ms))}) {
  for (const file of files) {
    if (done.has(file)) continue;
    let why = '';
    for (const pause of [2000, 5000, 0]) {
      let status = 0;
      why = failed;
      try {
        const r = await post('/api/voice/words', {method:'POST', body:file, headers:{'Content-Type':file.type || 'audio/webm'}, signal});
        status = r.status;
        if (r.ok) { done.set(file, String((await r.json())?.text || '').trim()); why = ''; break; }
        if (status === 422 && files.length > 1) { done.set(file, ''); why = ''; break; }
        why = answer(status, await r.text(), failed).split('\n')[0].slice(0, 200);
      } catch (e) { if (e?.name === 'AbortError') throw e; }
      if (files.length < 2 || !pause || (status && status !== 429 && status < 500)) break;  // a short one: the person tries again
      await wait(pause);
      if (signal?.aborted) throw Object.assign(new Error('cancelled'), {name:'AbortError'});
    }
    if (why) return {text:'', fail:why};
  }
  return {text:files.map(f => done.get(f)).filter(Boolean).join(' '), fail:''};
}
const liveVoiceClock = n => Math.floor(Math.max(0, n) / 60) + ':' + String(Math.max(0, n) % 60).padStart(2, '0');

// --- the page ---
if (typeof window === 'object' && typeof document === 'object' && !(typeof module === 'object' && module.exports)) {
  // one recording at a time, in one pane: {id, phase:'ask'|'rec'|'busy', ctl}; notes per pane: {kind:'done'|'err', text}
  let liveVoiceAt = null, liveVoiceRec = null, liveVoiceTimer = null;
  let fieldAt = null;  // a text box outside Focus that listens now (voiceField below): {rec, ctl}
  const liveVoiceNote = new Map();
  const liveVoiceCan = () => !!(window.MediaRecorder && navigator.mediaDevices?.getUserMedia && window.UI?.voiceRecorder);
  const liveVoiceShown = () => liveVoiceOn(state, snapshot) && liveVoiceCan();
  const voiceSel = (id, what) => typeof liveSel === 'function' ? liveSel(id, what) : `[data-key="${what}"]`;
  const live = id => liveVoiceAt && liveVoiceAt.id === id ? liveVoiceAt.phase : '';
  const repaint = focus => {
    if (typeof liveLayerPaint === 'function') liveLayerPaint();
    if (focus) requestAnimationFrame(() => document.querySelector(focus)?.focus({preventScroll:true}));
  };
  // Every half second while a try runs: the time in the strip; and when the box of that session is gone (the pane
  // closed, the helper stopped, the panel went to the bar), the try is cancelled and the microphone released.
  const tick = () => {
    if (!liveVoiceAt) return;
    const id = String(liveVoiceAt.id).replace(/["\\]/g, '');
    // a stopped helper's box is named "<id>:stopped" (liveMsgKey): it is there too, the try goes on
    if (!document.querySelector(`#live-dock [data-live-msg="${id}"], #live-dock [data-live-msg="${id}:stopped"]`)) { liveVoiceCancel(); return; }
    const el = document.querySelector(`#live-dock [data-live-voice-t="${id}"]`);
    if (el && liveVoiceRec) el.textContent = liveVoiceClock(liveVoiceRec.secs());
  };
  const stopTimer = () => { clearInterval(liveVoiceTimer); liveVoiceTimer = null; };
  const end = (id, note, focusWhat) => {
    stopTimer();
    liveVoiceAt = null;
    liveVoiceRec = null;
    if (note) liveVoiceNote.set(id, note); else liveVoiceNote.delete(id);
    repaint(voiceSel(id, focusWhat));
  };

  // The parts liveMsgBox (livegroups.js) puts into the box. The key makes the dock paint again when they change.
  // (the line after the words is left out: it goes in place on the first key, so typing never repaints the box)
  window.liveVoiceKey = () => [liveVoiceShown(), liveVoiceAt && [liveVoiceAt.id, liveVoiceAt.phase], [...liveVoiceNote].filter(([, v]) => v.kind === 'err').map(([k, v]) => [k, v.text])];
  window.liveVoiceMic = sess => {
    if (!sess || !liveVoiceShown() || live(sess.id)) return null;
    // another pane is listening: Speak stays a button and says so on click (ORCH-1362, UX checklist D5)
    const busy = !!liveVoiceAt;
    const b = h('button', {type:'button', className:'btn icon sm ghost', 'data-live-voice':'start', 'data-session':sess.id, 'data-key':'live-voice',
      'aria-label':'Speak', title:busy ? LIVE_VOICE_ELSEWHERE : 'Speak instead of typing'});
    b.innerHTML = icon('mic', 18);
    return b;
  };
  window.liveVoiceStrip = sess => {
    const phase = sess && liveVoiceShown() ? live(sess.id) : '';
    if (!phase) return null;
    if (phase === 'busy') return h('div', {className:'live-voice', role:'status', 'data-key':'live-voice-strip'}, h('span', {}, 'Writing down your words…'));
    const stop = h('button', {type:'button', className:'btn outline sm', 'data-live-voice':'stop', 'data-session':sess.id, 'data-key':'live-voice-stop', disabled:phase !== 'rec'});
    stop.innerHTML = icon('stop', 16);
    stop.append(h('span', {}, 'Stop'));
    const wave = h('span', {className:'live-voice-wave', 'aria-hidden':'true'}, ...Array.from({length:12}, () => h('i', {})));
    return h('div', {className:'live-voice', role:'status', 'data-key':'live-voice-strip', 'data-rec':phase === 'rec' ? '' : null},
      wave, h('span', {}, phase === 'rec' ? 'Listening ' : 'Asking for the microphone… ',
        phase === 'rec' ? h('span', {className:'live-voice-t', 'data-live-voice-t':sess.id}, liveVoiceClock(liveVoiceRec?.secs() || 0)) : null),
      h('span', {className:'grow'}),
      stop,
      h('button', {type:'button', className:'btn sm ghost', 'data-live-voice':'cancel', 'data-session':sess.id, 'data-key':'live-voice-cancel'}, 'Cancel'));
  };
  window.liveVoiceHint = sess => {
    const n = sess && liveVoiceShown() ? liveVoiceNote.get(sess.id) : null;
    if (!n) return null;
    return n.kind === 'err'
      ? h('p', {className:'meta live-vhint', role:'alert', 'data-key':'live-voice-error'}, n.text,
        liveVoiceKept.has(sess.id) ? [' ', h('button', {type:'button', className:'btn outline sm', 'data-live-voice':'again', 'data-session':sess.id, 'data-key':'live-voice-again'}, 'Try again')] : null)
      : h('p', {className:'meta live-vhint', role:'status', 'data-key':'live-voice-done'}, n.text);
  };

  const liveVoiceKept = new Map();  // session -> {files, done}: a recording that could not be written down, for Try again
  async function liveVoiceWords(id, files, done = new Map()) {
    liveVoiceKept.delete(id);
    const ctl = new AbortController();
    liveVoiceAt = {id, phase:'busy', ctl};
    repaint(null);
    let text = '', fail = '';
    try {
      ({text, fail} = await liveVoiceWrite(files, {signal:ctl.signal, failed:LIVE_VOICE_SAY.failed, answer:window.DashHelpers.answerText, done}));
    } catch (e) {
      if (e?.name === 'AbortError') return;  // cancelled: end() already ran
      fail = LIVE_VOICE_SAY.failed;
    }
    if (!liveVoiceAt || liveVoiceAt.ctl !== ctl) return;  // cancelled meanwhile
    if (!text) {
      if (fail) liveVoiceKept.set(id, {files, done});
      end(id, {kind:'err', text:fail || LIVE_VOICE_SAY.empty}, 'live-voice');
      return;
    }
    // the words go into the composer's box as typing does (an input event, so the composer keeps them as its draft),
    // before the line under them is set: that event would otherwise take the line away again
    const box = document.querySelector(`#live-dock [data-live-msg-text="${id.replace(/["\\]/g, '')}"]`);
    const over = !!box && liveVoiceOver(box.value, text, box.maxLength);
    if (box) {
      box.value = liveVoiceJoin(box.value, text, box.maxLength);
      box.dispatchEvent(new Event('input', {bubbles:true}));
    } else if (typeof liveMsgDraft === 'object') liveMsgDraft.set(id, liveVoiceJoin(liveMsgDraft.get(id), text, -1));
    end(id, {kind:'done', text:over ? LIVE_VOICE_CUT : LIVE_VOICE_DONE}, null);
    if (box) requestAnimationFrame(() => { box.focus({preventScroll:true}); box.setSelectionRange(box.value.length, box.value.length); });
  }

  function liveVoiceStart(id) {
    if (liveVoiceAt || fieldAt || !liveVoiceShown()) return;
    liveVoiceNote.delete(id); liveVoiceKept.delete(id);
    const rec = window.UI.voiceRecorder({words:false, maxSecs:LIVE_VOICE_MAX_SECS, partSecs:LIVE_VOICE_PART_SECS,
      onState(on, how) {
        if (liveVoiceRec !== rec) return;
        if (on) {
          liveVoiceAt = {id, phase:'rec'};
          repaint(voiceSel(id, 'live-voice-stop'));
         
          return;
        }
        if (how?.cancelled) { end(id, null, 'live-voice'); }
        else if (how?.empty) { end(id, {kind:'err', text:LIVE_VOICE_SAY.empty}, 'live-voice'); }
      },
      onDone(_f, _w, _n, files) { if (liveVoiceRec === rec) liveVoiceWords(id, files); },
      onError(_msg, code) {
        if (liveVoiceRec !== rec) return;
        const text = LIVE_VOICE_SAY[code] || LIVE_VOICE_SAY.none;
        end(id, {kind:'err', text}, 'live-voice');
       
      }});
    if (!rec) return;
    liveVoiceRec = rec;
    liveVoiceAt = {id, phase:'ask'};
    repaint(voiceSel(id, 'live-voice-cancel'));
    liveVoiceTimer = setInterval(tick, 500);
    rec.start();
  }
  function liveVoiceCancel() {
    if (!liveVoiceAt) return;
    const {id, phase, ctl} = liveVoiceAt;
    if (phase === 'busy') { ctl?.abort(); end(id, null, 'live-voice'); return; }
    liveVoiceRec?.cancel();  // onState(false, {cancelled}) ends it
  }

  // A text box you can speak into outside Focus (ORCH-4503, owner approved look round 2): the New ticket box. Speak
  // sits in the box's bottom right corner; while listening the frame turns brand and the strip (level, Listening with
  // the time, Stop, Cancel) sits inside the box, so nothing below moves. The words go after what is typed; nothing
  // is saved by itself. Returns {wrap, hint}: the box inside its wrap, and the line to put under it. Relay off, a
  // snapshot or a browser that cannot record: the box alone, no microphone, no hint (R1.1).
  window.voiceField = (input, {done = 'From your voice. Check the words, change what is wrong, then save or start.'} = {}) => {
    const wrap = h('div', {}), hint = h('p', {className:'meta live-vhint voice-field-hint', hidden:true, 'data-key':'voice-field-hint'});
    wrap.append(input);
    if (!liveVoiceShown()) return {wrap, hint};
    wrap.className = 'voice-field';
    const mic = h('button', {type:'button', className:'btn outline sm voice-field-mic', 'data-key':'voice-field-mic', title:'Speak instead of typing'});
    mic.innerHTML = icon('mic', 16);
    mic.append(h('span', {}, 'Speak'));
    const strip = h('div', {className:'live-voice', role:'status', hidden:true, 'data-key':'voice-field-strip'});
    wrap.append(mic, strip);
    let timer = null;
    const say = (text, err, again) => {
      hint.hidden = !text; hint.replaceChildren();
      if (!text) return;
      if (err) hint.setAttribute('role', 'alert'); else hint.removeAttribute('role');
      const ic = h('span', {'aria-hidden':'true'}); ic.innerHTML = err ? '' : icon('mic', 14);
      hint.append(...(err ? [] : [ic]), h('span', {}, text));
      if (!again) return;
      const b = h('button', {type:'button', className:'btn outline sm', 'data-key':'voice-field-again'}, 'Try again');
      b.onclick = () => { if (!fieldAt && !liveVoiceAt) { say(''); fieldAt = {}; words(again.files, again.done); } };
      hint.append(b);
    };
    const wave = () => h('span', {className:'live-voice-wave', 'aria-hidden':'true'}, ...Array.from({length:8}, () => h('i', {})));
    const show = (phase, secs = 0) => {
      strip.hidden = !phase; mic.hidden = !!phase;
      if (phase) wrap.setAttribute('data-listening', ''); else wrap.removeAttribute('data-listening');
      if (phase === 'rec') strip.setAttribute('data-rec', ''); else strip.removeAttribute('data-rec');
      if (!phase) { strip.replaceChildren(); return; }
      const cancel = h('button', {type:'button', className:'btn sm ghost', 'data-key':'voice-field-cancel'}, 'Cancel');
      cancel.onclick = () => stopAll();
      // writing down can take a while: Cancel stays, and takes the focus Stop had
      if (phase === 'busy') { strip.replaceChildren(wave(), h('span', {}, 'Writing down your words…'), h('span', {className:'grow'}), cancel); cancel.focus(); return; }
      const stop = h('button', {type:'button', className:'btn outline sm', 'data-key':'voice-field-stop', disabled:phase !== 'rec'});
      stop.innerHTML = icon('stop', 16);
      stop.append(h('span', {}, 'Stop'));
      stop.onclick = () => fieldAt?.rec?.stop();
      strip.replaceChildren(wave(), h('span', {}, phase === 'rec' ? 'Listening ' : 'Asking for the microphone… ',
        phase === 'rec' ? h('span', {className:'live-voice-t', 'aria-hidden':'true'}, liveVoiceClock(secs)) : null), h('span', {className:'grow'}), stop, cancel);
    };
    const end = (note, err, focusMic, again) => {
      clearInterval(timer); timer = null; fieldAt = null; show('');
      say(note, err, again);
      // back to the box or Speak, unless the person went on to something else meanwhile
      const here = !document.activeElement || document.activeElement === document.body || wrap.contains(document.activeElement);
      if (here) requestAnimationFrame(() => (focusMic || !note || err ? mic : input).focus({preventScroll:true}));
    };
    // cancel: the recording is dropped, or the words that are being written down are not used
    const stopAll = () => {
      if (!fieldAt) return;
      if (fieldAt.ctl) { fieldAt.ctl.abort(); end('', false, true); return; }
      const rec = fieldAt.rec;
      end('', false, true);  // at once, also while the browser still asks: the recorder's late calls are ignored
      rec?.cancel();
    };
    const words = async (files, kept = new Map()) => {
      const ctl = new AbortController(), mine = fieldAt;
      if (!mine) return;
      mine.ctl = ctl; mine.rec = null; show('busy');
      let text = '', fail = '';
      try {
        ({text, fail} = await liveVoiceWrite(files, {signal:ctl.signal, failed:LIVE_VOICE_SAY.failed, answer:window.DashHelpers.answerText, done:kept}));
      } catch (e) {
        if (e?.name === 'AbortError') return;
        fail = LIVE_VOICE_SAY.failed;
      }
      if (fieldAt !== mine) return;  // cancelled meanwhile
      if (!text) { end(fail || LIVE_VOICE_SAY.empty, true, false, fail ? {files, done:kept} : null); return; }
      const over = liveVoiceOver(input.value, text, input.maxLength);
      input.value = liveVoiceJoin(input.value, text, input.maxLength);
      input.dispatchEvent(new Event('input', {bubbles:true}));  // the form keeps it as typing (validity, height, draft)
      end(over ? LIVE_VOICE_CUT : done, false);
      if (document.activeElement === input || wrap.contains(document.activeElement) || document.activeElement === document.body) requestAnimationFrame(() => input.setSelectionRange(input.value.length, input.value.length));
    };
    mic.onclick = () => {
      if (fieldAt) return;
      if (liveVoiceAt) { window.orch?.toast?.('A helper pane is listening. Stop or cancel it there, then press Speak here.', 'ok'); return; }
      say('');
      const rec = window.UI.voiceRecorder({words:false, maxSecs:LIVE_VOICE_MAX_SECS, partSecs:LIVE_VOICE_PART_SECS,
        onState(on, how) {
          if (fieldAt?.rec !== rec) return;
          if (on) { show('rec', 0); requestAnimationFrame(() => strip.querySelector('[data-key="voice-field-stop"]')?.focus()); return; }
          if (how?.cancelled) end('', false, true);
          else if (how?.empty) end(LIVE_VOICE_SAY.empty, true);
        },
        onDone(_f, _w, _n, files) { if (fieldAt?.rec === rec) words(files); },
        onError(_msg, code) { if (fieldAt?.rec === rec) end(LIVE_VOICE_SAY[code] || LIVE_VOICE_SAY.none, true); }});
      if (!rec) return;
      fieldAt = {rec};
      show('ask');
      timer = setInterval(() => {
        if (!wrap.isConnected || !wrap.getClientRects().length) { stopAll(); return; }  // the page or window closed: release the microphone
        const t = strip.querySelector('.live-voice-t');
        if (t && fieldAt?.rec) t.textContent = liveVoiceClock(fieldAt.rec.secs());
      }, 500);
      rec.start();
    };
    // Esc while this box listens cancels the voice only, not the window around it
    wrap.addEventListener('keydown', e => { if (e.key === 'Escape' && fieldAt) { e.preventDefault(); e.stopPropagation(); stopAll(); } });
    // typing after the words landed: the line under the box has done its job
    input.addEventListener('input', e => { if (e.isTrusted && !hint.hidden && !hint.hasAttribute('role')) say(''); });
    return {wrap, hint};
  };

  // The Chat box (ORCH-4587, draft E round 6, picked by the owner): the microphone sits in the box next to Send. One
  // click: the browser asks once, then the box is the recording: the sound as bars, the time, Cancel and Done. Done
  // sends the sound to our own speech service through the relay (owner's answer q1: B, one way on every browser) and
  // the words go into the box to check and change before sending; Cancel or Escape drops them. Problems (no
  // microphone, blocked, nothing heard, could not be written down) say what to do, with Try again. The sound is never
  // kept: it lives in this page until the words are back, then it is dropped. Relay off: no microphone (R1.1).
  // host = the composer's box (.composer-box).
  window.voiceBox = host => {
    const form = host.querySelector('form'), field = host.querySelector('textarea'), send = host.querySelector('[type=submit]');
    if (!form || !field || !send || !liveVoiceCan()) return null;
    const mic = h('button', {type:'button', className:'btn ghost icon sm voice-box-mic', 'data-key':'voice-box-mic', hidden:true,
      'aria-label':'Speak instead of typing', title:'Speak instead of typing'});
    mic.innerHTML = icon('mic', 18);
    send.before(mic);
    const panel = h('div', {className:'voice-box', hidden:true, 'data-key':'voice-box'});
    form.prepend(panel);
    const hint = h('p', {className:'meta voice-box-hint', hidden:true, 'data-key':'voice-box-hint'});
    const told = h('span', {className:'sr-only', role:'status'});  // always in the page, so a screen reader reads each change
    form.append(hint, told);
    const tell = text => { told.textContent = ''; if (text) requestAnimationFrame(() => { told.textContent = text; }); };  // inside the box: the page's redraw keeps what the composer holds
    let on = false, mine = null, timer = null, gone = false, kept = null, before = '';
    const relay = () => liveVoiceShown();
    // the relay turned off meanwhile: the try ends and the sound is dropped
    const refresh = () => {
      on = relay(); mic.hidden = !on || !!mine;
      if (mine && !on) end('');
    };
    refresh();
    const btn = (cls, ic, word, run, key) => {
      const b = h('button', {type:'button', className:'btn ' + cls, 'data-key':key});
      if (ic) b.innerHTML = icon(ic, 16);
      b.append(h('span', {}, word));
      b.onclick = run;
      return b;
    };
    const row = (...kids) => h('div', {className:'live-voice voice-box-row'}, ...kids.filter(Boolean));
    const ic = name => { const s = h('span', {className:'voice-box-ic', 'aria-hidden':'true'}); s.innerHTML = icon(name, 16); return s; };
    const say = (text, clear) => {
      hint.hidden = !text; hint.replaceChildren();
      if (!text) return;
      const ic = h('span', {'aria-hidden':'true'}); ic.innerHTML = icon('mic', 14);
      hint.append(ic, h('span', {className:'grow'}, text));
      if (clear) hint.append(btn('ghost sm', '', 'Clear', clear, 'voice-box-clear'));
    };
    const stopTimers = () => { clearInterval(timer); timer = null; };
    // the box back as it was, the words (if any) after what was typed, the focus in the box
    const end = words => {
      stopTimers();
      const rec = mine?.rec; mine?.ctl?.abort(); mine = null; fieldAt = null; kept = null;
      try { rec?.cancel(); } catch (_) { /* already ended */ }
      delete host.dataset.voice; panel.hidden = true; panel.replaceChildren(); refresh();
      if (words) {
        before = field.value;
        const line = liveVoiceOver(before, words, field.maxLength) ? LIVE_VOICE_CUT : LIVE_VOICE_DONE;
        field.value = liveVoiceJoin(field.value, words, field.maxLength);
        field.dispatchEvent(new Event('input', {bubbles:true}));  // the composer keeps it as typing (draft, Send, height)
        tell(line);
        say(line, () => { field.value = before; field.dispatchEvent(new Event('input', {bubbles:true})); say(''); field.focus(); });
      }
      if (!gone) requestAnimationFrame(() => { field.focus({preventScroll:true}); field.setSelectionRange(field.value.length, field.value.length); });
    };
    const show = (phase, extra = {}) => {
      host.dataset.voice = phase; panel.hidden = false; mic.hidden = true;
      if (phase !== 'rec') stopTimers();  // the clock and the sound run only while recording
      tell(phase === 'ask' ? VOICE_BOX_SAY.ask : phase === 'busy' ? 'Writing down your words…' : phase === 'problem' ? extra.text : 'Listening');
      const cancel = btn('ghost sm', '', 'Cancel', () => end(''), 'voice-box-cancel');
      if (phase === 'ask') {
        panel.replaceChildren(row(ic('mic'), h('span', {className:'grow'}, VOICE_BOX_SAY.ask), cancel));
        cancel.focus({preventScroll:true});
      } else if (phase === 'busy') {
        panel.replaceChildren(row(h('span', {className:'spinner', 'aria-hidden':'true'}), h('span', {className:'grow'}, 'Writing down your words…'), cancel));
        cancel.focus({preventScroll:true});
      } else if (phase === 'problem') {
        // a recording that could not be written down is kept (in this page only) until the person decides
        const again = btn('outline sm', 'refresh', 'Try again', extra.retry, 'voice-box-again');
        cancel.lastChild.textContent = extra.file ? 'Drop it' : 'Type instead';
        panel.replaceChildren(row(ic(extra.file ? 'wave' : 'mic'), h('span', {className:'grow'}, extra.text), again, cancel));
        again.focus({preventScroll:true});
      } else {  // rec: the words, then the sound, the time, Cancel and Done
        const N = 48, bars = Array.from({length:N}, () => h('i', {})), levels = Array(N).fill(0.08);
        const words = h('p', {className:'voice-box-words meta', 'data-key':'voice-box-words'}, VOICE_BOX_SAY.later);
        const time = h('span', {className:'live-voice-t', 'aria-hidden':'true'}, '0:00');
        const note = h('span', {className:'meta voice-box-note'}, 'Listening');
        const sound = h('span', {className:'voice-box-sound', 'aria-hidden':'true', 'data-key':'voice-box-sound'}, h('span', {className:'live-voice-wave voice-box-wave'}, ...bars));
        const done = btn('primary sm', 'check', 'Done', () => mine?.rec?.stop(), 'voice-box-done');
        done.title = 'Done: your words go into the box, nothing is sent yet';
        panel.replaceChildren(words, row(sound, time, note, h('span', {className:'grow'}), cancel, done));
        done.focus({preventScroll:true});
        const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
        let n = 0;
        stopTimers();
        timer = setInterval(() => {
          if (!host.isConnected || !host.getClientRects().length) { end(''); return; }  // the chat closed: release the microphone
          const rec = mine?.rec;
          if (!rec) return;
          if (++n % 3 === 0) time.textContent = liveVoiceClock(rec.secs());
          if (still) return;
          levels.shift(); levels.push(Math.max(0.06, rec.level ? rec.level() : 0));
          bars.forEach((b, i) => b.style.setProperty('--l', levels[i].toFixed(2)));
        }, 80);
      }
    };
    // the sound to our own speech service (through the relay); kept until the words are back or the person drops it
    const write = async (files, done = new Map()) => {
      const me = mine;
      if (!me) return;
      if (!relay()) { end(''); return; }  // the relay went off meanwhile: the sound stays here and is dropped
      kept = files;
      me.ctl = new AbortController(); me.rec = null;
      show('busy');
      let text = '', fail = '';
      try {
        ({text, fail} = await liveVoiceWrite(files, {signal:me.ctl.signal, failed:VOICE_BOX_SAY.failed, answer:window.DashHelpers.answerText, done}));
      } catch (e) {
        if (e?.name === 'AbortError') return;
        fail = VOICE_BOX_SAY.failed;
      }
      if (mine !== me) return;  // cancelled meanwhile
      if (text) { end(text); return; }
      if (!fail) { kept = null; show('problem', {text:VOICE_BOX_SAY.empty, retry:start}); return; }
      const again = kept;
      me.ctl = null;
      show('problem', {text:VOICE_BOX_SAY.failed, file:again, retry:() => write(again, done)});
    };
    function start() {
      if (gone || !on) return;
      if (liveVoiceAt || (fieldAt && fieldAt !== mine)) { window.orch?.toast?.('Another box is listening. Stop or cancel it there, then speak here.', 'ok'); return; }
      say(''); stopTimers(); kept = null;
      const me = {};
      const rec = window.UI.voiceRecorder({level:true, words:false, maxSecs:LIVE_VOICE_MAX_SECS, partSecs:LIVE_VOICE_PART_SECS,
        onState(on, how) {
          if (mine !== me) return;
          if (on) { show('rec'); return; }
          if (how?.cancelled) end('');
          else if (how?.empty) show('problem', {text:VOICE_BOX_SAY.empty, retry:start});
        },
        onDone(_f, _w, _n, files) { if (mine === me) write(files); },
        onError(_msg, code) { if (mine === me) show('problem', {text:VOICE_BOX_SAY[code] || VOICE_BOX_SAY.none, retry:start}); }});
      if (!rec) return;
      me.rec = rec; mine = me; fieldAt = me;
      show('ask');
      rec.start();
    }
    mic.onclick = start;
    // Escape while the box listens drops the voice only (not the chat or a panel around it)
    host.addEventListener('keydown', e => { if (e.key === 'Escape' && mine) { e.preventDefault(); e.stopPropagation(); end(''); } });
    // typing after the words landed: the line under the box has done its job; Send too
    field.addEventListener('input', e => { if (e.isTrusted && !hint.hidden) say(''); });
    form.addEventListener('submit', () => say(''), true);
    return {mic, refresh, get phase() { return host.dataset.voice || ''; }, destroy() { gone = true; if (mine) end(''); hint.remove(); }};
  };

  document.addEventListener('click', e => {
    const b = e.target.closest?.('#live-dock [data-live-voice]');
    if (!b || b.disabled) return;
    const id = b.dataset.session, what = b.dataset.liveVoice;
    if (what === 'start' && liveVoiceAt && liveVoiceAt.id !== id) window.orch?.toast?.(LIVE_VOICE_ELSEWHERE, 'ok');
    else if (what === 'start' && fieldAt) window.orch?.toast?.('Another box is listening. Stop or cancel it there, then press Speak here.', 'ok');
    else if (what === 'start') liveVoiceStart(id);
    else if (what === 'again' && liveVoiceKept.has(id) && !liveVoiceAt && !fieldAt) { const k = liveVoiceKept.get(id); liveVoiceNote.delete(id); liveVoiceWords(id, k.files, k.done); }
    else if (what === 'stop' && live(id) === 'rec') liveVoiceRec?.stop();
    else if (what === 'cancel' && liveVoiceAt?.id === id) liveVoiceCancel();
  });
  // Esc while listening cancels the voice only (it runs before the layer's own Esc, which would close the panel)
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || !liveVoiceAt || document.querySelector('dialog[open]')) return;
    e.preventDefault();
    e.stopPropagation();
    liveVoiceCancel();
  }, true);
  // typing in the box after the words landed: the line under it has done its job
  document.addEventListener('input', e => {
    const box = e.target.closest?.('#live-dock [data-live-msg-text]');
    if (box && liveVoiceNote.get(box.dataset.liveMsgText)?.kind === 'done') {
      liveVoiceNote.delete(box.dataset.liveMsgText);
      box.closest('[data-live-msg]')?.querySelector('[data-key="live-voice-done"]')?.remove();
    }
  });
  // a sent message clears the line too (the box is empty again)
  document.addEventListener('submit', e => {
    const form = e.target.closest?.('#live-dock [data-live-msg]');
    if (form) liveVoiceNote.delete(String(form.dataset.liveMsg || '').replace(/:stopped$/, ''));
  }, true);
}
if (typeof module === 'object' && module.exports) module.exports = {liveVoiceOn, liveVoiceJoin, liveVoiceClock, VOICE_BOX_SAY, LIVE_VOICE_SAY, LIVE_VOICE_DONE, LIVE_VOICE_MAX_SECS, LIVE_VOICE_PART_SECS, LIVE_VOICE_NOTE, liveVoiceWrite, liveVoiceOver};
