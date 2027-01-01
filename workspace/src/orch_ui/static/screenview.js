/* The workspace's one browser, live: Watch or Control (ORCH-4536, owner pick A: Control fills the window). The whole
   screen comes as VNC, drawn by noVNC (novnc.js, loaded with the first view; licence in LICENSE-novnc.txt). The looks are
   the helper's browser's own (browser.css .bview*).
     UI.screenView({label, connect, onHide, load, watchOnly})  -> {el, state(), dispose()}
       connect(mode, move, on) -> {send(bytes), act(action, epoch) -> Promise<{ok, text}>, close()}   the page's connection.
            mode 'watch' | 'control'; move: take control from the person's other page. It calls on.data(Uint8Array),
            on.control({state: 'helper'|'finishing'|'person'|'paused', epoch, mine, asking?}) and once on.end({why}).
       load() -> Promise<{RFB, keysyms}>   novnc.js
       watchOnly (a Mac, ORCH-7003): no Control, nothing is sent, no noVNC. Pictures come as on.picture(Uint8Array),
            one JPEG each, drawn on a canvas; an empty one: no page is open.
   The server decides what a view may do; this only draws it. A view that ends is opened again to watch, after 1, 2, 4, 8,
   then every 15 s. In control every key goes to the site; F6 moves to the buttons. Pasted text is typed; nothing is copied
   back. On a touch screen Keyboard opens the phone's keyboard. Pure part for tests: UI.screenView.paint, typed. */
(() => {
  'use strict';
  const UI = (typeof window === 'object' ? (window.UI = window.UI || {}) : {});
  const WAIT = [1000, 2000, 4000, 8000, 15000];
  const ENTER = 0xFF0D, TAB = 0xFF09, BACKSPACE = 0xFF08, HELD = [0xFFE3, 0xFFE4, 0xFFE7, 0xFFE8, 0xFFEB, 0xFFEC];

  /* What the box says: {say, pick, off, lead, line, more, kind, acts, end}. acts: [words, look, what it does]. */
  function paint(mode, phase, c, why, only) {
    if (phase === 'ended') return {end: why || 'The browser is stopped. It starts again when a helper needs it.'};
    if (phase === 'connecting') return {say: 'Connecting to the browser…', spin: true, off: true, pick: mode};
    if (only) return {say: only.empty ? 'No page is open in the browser right now.' : 'You are watching. Nothing you press reaches the browser.', pick: 'watch'};
    const st = c || {state: 'helper'};
    if (mode === 'control') return {say: 'You are in control', pick: 'control', kind: 'person', lead: 'You are in control.', line: 'Helpers wait. What you type goes to the site, not to orch.',
      more: 'When you give back, the pages you used close. Your sign-in stays, and helpers can use it.', acts: [['Give back', 'primary', 'give'], ['Stop browser', 'ghost', 'stop']]};
    const watching = 'You are watching. Nothing you press reaches the browser.';
    if (st.state === 'person' || st.state === 'finishing') return {say: 'You are watching', pick: 'watch', kind: 'other', lead: 'You have control on another page.', line: 'Helpers wait.', acts: [['Control here', 'outline', 'move']]};
    if (st.state === 'paused') return {say: 'You are watching', pick: 'watch', kind: 'paused', lead: 'The helpers still wait.', line: 'The page that had control was closed.', acts: [['Give back', 'primary', 'give'], ['Control again', 'outline', 'control']]};
    if (st.asking) return {say: 'Waiting for you', pick: 'watch', kind: 'needs', lead: 'The helper needs you.', line: String(st.asking).slice(0, 300), acts: [['Take control', 'primary', 'control']]};
    return {say: watching, pick: 'watch'};
  }
  /* What changed in the phone keyboard's field: how many characters went, which came. */
  function typed(was, now) {
    const a = [...was], b = [...now];
    let same = 0;
    while (same < a.length && same < b.length && a[same] === b[same]) same += 1;
    return {back: a.length - same, text: b.slice(same).join('')};
  }

  const make = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const button = (words, cls, fn) => { const b = make('button', 'btn sm ' + cls, words); b.type = 'button'; b.addEventListener('click', () => fn(b)); return b; };

  function screenView(opts) {
    const o = opts || {};
    const el = make('section', 'bview');
    el.setAttribute('aria-label', o.label || 'The shared browser');
    const bar = make('div', 'bview-bar'), say = make('span', 'bview-say meta'), spin = make('span', 'spinner'), words = make('span', '');
    say.setAttribute('role', 'status'); spin.setAttribute('aria-hidden', 'true'); say.append(spin, words);
    const seg = make('div', 'segmented');
    seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', 'Watch or control');
    const watch = button('Watch', '', () => { if (mode === 'control') act('give'); }), control = button('Control', '', () => { if (mode !== 'control') open('control', !!ctl && ctl.state === 'person'); });
    seg.append(watch, control);
    bar.append(say);
    if (!o.watchOnly) bar.append(seg);
    const hide = o.onHide ? button('Hide', 'ghost', () => o.onHide()) : null;
    if (hide) bar.append(hide);
    const screen = make('div', 'bview-screen'), pic = make('div', 'bview-vnc');
    pic.setAttribute('role', 'img');
    const field = make('textarea', 'sr-only');  // the phone's keyboard types into it
    field.setAttribute('aria-label', 'Type into the browser'); field.setAttribute('autocapitalize', 'off'); field.setAttribute('autocomplete', 'off'); field.setAttribute('spellcheck', 'false'); field.tabIndex = -1;
    screen.append(pic, field);
    const box = make('div', 'bview-ctl'), text = make('div', 'bview-ctl-text'), line = make('p', 'bview-ctl-line'), more = make('p', 'bview-ctl-more meta'), note = make('p', 'bview-ctl-note meta'), acts = make('div', 'bview-ctl-acts');
    line.setAttribute('role', 'status'); note.setAttribute('role', 'status');
    text.append(line, more, note); box.append(text, acts);
    el.append(bar, screen, box);

    let mode = 'watch', phase = 'connecting', why = '', ctl = null, link = null, rfb = null, channel = null, run = 0, tries = 0, timer = 0, disposed = false, drawn = '';
    let empty = false, decoding = false, next = null;  // watch only: no page; one picture is decoded at a time

    function show() {
      const p = paint(mode, phase, ctl, why, o.watchOnly ? {empty} : null), sig = JSON.stringify(p);
      screen.hidden = !!o.watchOnly && empty && phase === 'live';  // no page: no empty box
      el.dataset.state = phase; el.dataset.control = mode === 'control' && phase === 'live' ? 'person' : 'helper';
      if (mode === 'control' && phase === 'live') el.dataset.full = 'true'; else delete el.dataset.full;
      if (sig === drawn) return;
      drawn = sig;
      words.textContent = (p.spin ? ' ' : '') + (p.end || p.say); spin.hidden = !p.spin; say.classList.toggle('wrap', !!p.end);
      seg.hidden = !!p.end;
      for (const [b, id] of [[watch, 'watch'], [control, 'control']]) { b.setAttribute('aria-pressed', String(p.pick === id)); b.disabled = !!p.off; }
      box.hidden = !p.lead;
      if (!p.lead) return;
      box.dataset.kind = p.kind;
      line.replaceChildren(make('b', '', p.lead), ' ' + p.line);
      more.textContent = p.more || ''; more.hidden = !p.more;
      acts.replaceChildren(...p.acts.map(([w, look, what]) => button(w, look, b => what === 'control' || what === 'move' ? open('control', what === 'move') : act(what, b))));
      if (mode === 'control' && touch()) acts.append(button('Keyboard', 'outline', () => field.focus()));
    }
    const touch = () => typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;

    async function act(what, b) {
      if (!link) return;
      if (b) b.disabled = true;
      const r = await link.act(what, ctl ? ctl.epoch : 0);
      if (b) b.disabled = false;
      note.textContent = r && !r.ok && r.text ? String(r.text).slice(0, 200) : '';
    }

    function drop() {
      run += 1;
      clearTimeout(timer);
      if (rfb) { try { rfb.disconnect(); } catch (e) { /* it ended already */ } }
      if (link) link.close();
      rfb = link = channel = null; ctl = null; next = null; empty = false; decoding = false;
      if (o.watchOnly) pic.replaceChildren();  // no picture stays after the view ends
    }

    /* A picture of a watch-only view. Only the newest waits while one is decoded. */
    function picture(bytes, here) {
      if (!bytes.length) { empty = true; phase = 'live'; tries = 0; next = null; pic.replaceChildren(); show(); return; }
      next = bytes;
      if (!decoding) decode(here);
    }
    async function decode(here) {
      decoding = true;
      while (next && here()) {
        const bytes = next;
        next = null;
        let img = null;
        try { img = await createImageBitmap(new Blob([bytes], {type: 'image/jpeg'})); } catch (e) { continue; }
        if (!here() || (next && !next.length)) break;
        let canvas = pic.querySelector('canvas');
        if (!canvas) { canvas = make('canvas'); pic.replaceChildren(canvas); pic.setAttribute('aria-label', 'Picture of the shared browser.'); }
        if (canvas.width !== img.width || canvas.height !== img.height) { canvas.width = img.width; canvas.height = img.height; }
        canvas.getContext('2d').drawImage(img, 0, 0);
        img.close();
        empty = false; phase = 'live'; tries = 0;
        show();
      }
      if (here()) decoding = false;  // else the view changed: drop() reset it, and a newer loop may be running
    }

    /* A new view in this mode; the old one ends first. Always ends in 'live', or in watching again. */
    async function open(want, move) {
      drop();
      const mine = run;
      const here = () => !disposed && mine === run;
      mode = want; phase = 'connecting'; note.textContent = '';
      show();
      if (o.watchOnly) {
        link = o.connect('watch', false, {
          data: () => {},
          picture: bytes => { if (here()) picture(bytes, here); },
          control: () => {},
          end: d => { if (here()) ended(d || {}, 'watch'); },
        });
        return;
      }
      let kit = null;
      try { kit = await o.load(); } catch (e) { if (here()) ended({why: 'The live view did not load. Try again.'}, want); return; }
      if (!here()) return;
      channel = {binaryType: 'arraybuffer', protocol: '', readyState: 'open', onopen: null, onmessage: null, onerror: null, onclose: null,
        send: d => { if (here() && link) link.send(d instanceof Uint8Array ? d.slice() : new Uint8Array(d.slice(0))); }, close() {
          if (this.readyState === 'closed') return;
          this.readyState = 'closed';
          Promise.resolve().then(() => { if (this.onclose) this.onclose({code: 1000, reason: '', wasClean: true}); });  // noVNC waits for it
        }};
      const mineChannel = channel;
      link = o.connect(want, !!move, {
        data: bytes => {
          if (!here()) return;
          if (!rfb) start(kit, mineChannel, here);
          if (mineChannel.onmessage) mineChannel.onmessage({data: bytes.buffer.byteLength === bytes.length ? bytes.buffer : bytes.slice().buffer});
        },
        control: c => { if (here()) { ctl = c; show(); } },
        end: d => { if (here()) ended(d || {}, want); },
      });
    }
    function start(kit, ch, here) {
      pic.replaceChildren();
      rfb = new kit.RFB(pic, ch, {shared: true});
      rfb.viewOnly = mode !== 'control'; rfb.scaleViewport = true; rfb.background = ''; rfb.qualityLevel = 6; rfb.compressionLevel = 2;
      rfb.addEventListener('connect', () => {
        if (!here()) return;
        phase = 'live'; tries = 0;
        pic.setAttribute('aria-label', 'Picture of the shared browser.' + (mode === 'control' ? ' Keys go to the site. F6 moves to the buttons.' : ''));
        show();
        if (mode === 'control') rfb.focus();
      });
      rfb.addEventListener('disconnect', () => { if (here()) ended({}, mode); });
    }
    function ended(d, was) {
      drop();
      if (was === 'control') { open('watch').then(() => { if (d.why) note.textContent = String(d.why).slice(0, 200); }); if (d.why && window.orch?.toast) window.orch.toast(String(d.why).slice(0, 160), 'error'); return; }
      mode = 'watch'; phase = 'ended'; why = d.why || '';
      show();
      timer = setTimeout(() => open('watch'), WAIT[Math.min(tries, WAIT.length - 1)]);
      tries += 1;
    }

    /* --- keys --- */
    const driving = () => mode === 'control' && phase === 'live' && rfb;
    function type(s) {
      for (const ch of String(s).slice(0, 2000)) {
        const sym = ch === '\n' || ch === '\r' ? ENTER : ch === '\t' ? TAB : keys(ch);
        if (sym) rfb.sendKey(sym);
      }
    }
    const keys = ch => { const n = ch.codePointAt(0); return n < 32 ? 0 : n < 256 ? n : 0x01000000 | n; };
    el.addEventListener('keydown', e => {
      if (!driving()) {
        // a letter typed on the watched picture is meant for the site: it must not run one of the page's own shortcuts
        if (pic.contains(e.target) && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) e.stopImmediatePropagation();
        return;
      }
      if (e.key === 'F6') { e.preventDefault(); e.stopImmediatePropagation(); const first = acts.querySelector('button'); if (first) first.focus(); return; }
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'v') e.stopImmediatePropagation();  // the paste itself comes next
    }, true);
    el.addEventListener('paste', e => {
      if (!driving() || e.target === field) return;
      e.preventDefault();
      for (const k of HELD) rfb.sendKey(k, null, false);  // Ctrl or Cmd went to the site before
      type(e.clipboardData ? e.clipboardData.getData('text') : '');
    });
    let had = '';
    const clear = () => { field.value = had = '\u00a0'.repeat(20); };  // something for Backspace to take away
    field.addEventListener('focus', clear);
    field.addEventListener('input', () => {
      if (!driving()) return;
      const {back, text: came} = typed(had, field.value);
      for (let i = 0; i < back; i += 1) rfb.sendKey(BACKSPACE);
      type(came);
      had = field.value;
      if (had.length < 5 || had.length > 200) clear();
    });

    open('watch');
    return {el, state: () => ({mode, phase, control: ctl}), dispose() { disposed = true; drop(); }};
  }
  screenView.paint = paint;
  screenView.typed = typed;
  UI.screenView = screenView;
  if (typeof module === 'object' && module.exports) module.exports = screenView;
})();
