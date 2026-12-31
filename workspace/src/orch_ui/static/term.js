/* The helper's real screen in a page (ORCH-744, Focus draft D feature 5), on the terminal bridge (ORCH-743).
   A real terminal: xterm.js 5.5.0 with its WebGL renderer, vendored next to this file (xterm.js,
   xterm-addon-webgl.js, xterm-addon-fit.js; licence and checksums in LICENSE-xterm.txt). The WebGL renderer is loaded
   before the terminal opens, so xterm adds no <style> element and the page's style-src 'self' stays as it is.
   Without WebGL (switched off, no graphics card, the context lost) xterm's normal renderer draws it (ORCH-2204): the
   rules it writes into its own <style> elements, which the page's policy blocks, are copied into a style sheet made
   with CSSOM (adoptedStyleSheets), which the policy allows; they are scoped to that one terminal.
   ORCH-2199 (owner pick B a, M a): no switch. A click into the screen (or Enter on it) sends the keys there, Esc twice or
   a click outside stops, Shift+Tab goes to the helper like every other key; dragging still selects and copies. The
   server decides again (the workspace setting, so watch-only stays a setting, and the sign-in). Copy says what it
   copies: "Copy selection" or "Copy all". A paste goes in as one block without a question, and never presses Enter by
   itself (its last line ends are dropped). The helper's screen follows the size of its box (onSize):
   while typing, and while watching too when no other page types (ORCH-1758, owner: the last page opened or resized
   sets the size; ORCH-2461: also with typing off in Settings, a size is no key, so a watch-only screen does not wrap
   at its pane). A screen of another size (another page set it, or the sign-in refused the size) is drawn with a smaller font so its whole width fits, but never under MIN_FONT (11 px, W-002: it was 8 px
   and unreadable in a 40 % panel); a plain terminal (your own) never under the page's 13 px. A screen that does not
   fit even then is drawn at the page font and wraps at the box's width (W-002 improve, owner: "it should fit to the
   screen it has"): the terminal is never wider than its pane and never scrolls sideways. The box size goes out again on a new stream (a reconnect: the
   helper may be back at its own size) and when the page comes back into view (focus, a tab shown again), so the
   page the person looks at sizes the screen. The box follows the newest line and the cursor until the person scrolls
   away (ORCH-882). One page types at a time: when another page takes the typing,
   this one goes back to watching and says so (typingBy, ORCH-883).
     UI.term({label, plain, toolsOut, next, onInput(data) -> Promise<{ok, status, text}>, onSize({cols, rows}), onTyping(on)})  -> handle
       plain                              true for a plain terminal (no helper): the words say "this terminal"
       toolsOut                           the page puts handle.tools itself (a Focus pane header); else a slim row on top
       next                               {text, attrs, run}: the one next step under the line when there is no screen
                                          (ORCH-1695): a button with these words and attributes; run(state) on click
       handle.el                          the element to put in the page
       handle.tools                       the typing icon (keyboard), Copy and Turn typing on
       handle.hello({typing_allowed, owner_only})  the bridge's first word: may this workspace type at all; owner_only: not this person
       handle.typingBy('you'|'other'|'none')  who types into this session now; 'other' stops typing here
       handle.screen({cols, rows, data})  the whole screen (data: base64 terminal bytes), first and after a gap
       handle.write(b64)                  more bytes the program wrote
       handle.size({cols, rows})          the helper's screen has a new size
       handle.end(state)                  the screen closed ('none', 'oneshot', 'notmux', ...)
       handle.show('loading'|'error')     while (re)connecting
       handle.setTyping(on) / handle.typing()
       handle.back()                      put the keyboard back after the page drew the pane again
       handle.dispose()                   free the terminal (its WebGL context or its copied style sheet)
   Pure parts for tests: UI.term.pasteText, UI.term.lineCount, UI.term.bytes, UI.term.clamp, UI.term.WORDS,
   UI.term.followTop, UI.term.plainText, UI.term.cleanSelection, UI.term.fitFont, UI.term.domSheet.
   No screen text ever goes in as markup: xterm draws it on a canvas. A program cannot write the clipboard (no OSC 52
   handler), change the page title (not listened to) or open a link other than http/https (opened with noopener). */
(() => {
  'use strict';
  const UI = (typeof window === 'object' ? (window.UI = window.UI || {}) : {});

  /* --- the pure part --- */
  /* Lines in a paste (a line end at the very end counts as Enter, not as a line); 0 for no text. */
  const lineCount = text => { const t = String(text || '').replace(/\r\n?/g, '\n'); return t ? t.replace(/\n$/, '').split('\n').length : 0; };
  /* Pasted text before it goes in: no control characters but tab and line ends (an escape could end the bracketed
     paste early and act as keys, Ctrl+C as a stop), and so no paste markers either. */
  const cleanPaste = text => String(text || '').replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/g, '');
  /* What a paste hands to the terminal (ORCH-2199, owner pick M a): no question; the line ends at its very end are
     dropped so it never presses Enter by itself. The terminal sends it as one block when the program asked for that. */
  const pasteText = text => cleanPaste(text).replace(/\r\n?/g, '\n').replace(/\n+$/, '');
  const ESC_TWICE = 500;  // ms: a second Esc within this stops typing; a single Esc goes to the helper after it
  /* base64 from the bridge -> the bytes xterm writes (it decodes UTF-8 itself, also across two messages) */
  function bytes(b64) {
    try {
      const s = atob(String(b64 || ''));
      const out = new Uint8Array(s.length);
      for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
      return out;
    } catch (e) { return new Uint8Array(0); }
  }
  /* a size the bridge takes (cols 10-500, rows 3-300); null when it is not a size */
  function clamp(z) {
    const ok = v => typeof v === 'number' && Number.isFinite(v) && v > 0;
    if (!z || !ok(z.cols) || !ok(z.rows)) return null;
    const c = Math.floor(z.cols), r = Math.floor(z.rows);
    return {cols: Math.max(10, Math.min(500, c)), rows: Math.max(3, Math.min(300, r))};
  }
  /* Where the box scrolls while watching so the newest line and the cursor are in view (ORCH-882): the lower of the
     cursor row and the last row with text sits at the bottom of the box; the top when the screen fits. pad: the
     box's padding above (and as much below) the screen. */
  function followTop(f) {
    const row = Math.max(f.cursorRow | 0, f.lastRow | 0) + 1;
    const max = Math.max(0, f.height - f.view);
    return Math.max(0, Math.min(max, Math.ceil(row * f.rowPx + 2 * (f.pad || 0) - f.view)));
  }
  /* The font size that lets a screen of `cols` columns fit its box while watching (ORCH-1758): `fitCols` columns
     fit at font size `cur`; never larger than the page's font `base`, never under `min`, in half pixels. */
  const LATE_MS = 6000;  // ms the grey loading lines may stay before a word replaces them (ORCH-4294)
  const MIN_FONT = 11;
  function fitFont(f) {
    const base = +f.base || 13, min = Math.min(base, +f.min || MIN_FONT), cur = +f.cur || base;
    if (!(f.cols > 0) || !(f.fitCols > 0)) return base;
    const want = Math.floor(cur * f.fitCols / f.cols * 2) / 2;
    return Math.max(min, Math.min(base, want));
  }
  /* The terminal's lines as text for Copy: no trailing spaces (a program pads its lines with them), wrapped lines
     joined again, no empty lines at the end (ORCH-885). lines: [{text, wrapped}] */
  function plainText(lines) {
    const out = [];
    for (const l of lines) {
      const t = String(l.text || '');
      if (l.wrapped && out.length) out[out.length - 1] += t; else out.push(t);
    }
    return out.map(t => t.replace(/[ \t\u00a0]+$/, '')).join('\n').replace(/\n+$/, '');
  }
  /* A selection as text for every copy path (button, Ctrl/Cmd+C, the browser's own copy): no trailing spaces, the
     left indent every line shares taken off (a helper indents its text), no empty lines at the ends (ORCH-2955). */
  function cleanSelection(text) {
    const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n').map(l => l.replace(/[ \t\u00a0]+$/, ''));
    let indent = Infinity;
    for (const l of lines) { if (l) indent = Math.min(indent, l.match(/^[ \t]*/)[0].length); }
    const cut = Number.isFinite(indent) ? indent : 0;
    return lines.map(l => l.slice(cut)).join('\n').replace(/^\n+|\n+$/g, '');
  }
  /* ORCH-3594: the private modes a program (tmux with mouse on, a helper) sets to get the mouse. xterm would then hand a
     drag to the program and select nothing, so the page keeps them to itself: a drag always selects text to copy, and
     while typing a wheel turn still goes to the program the way it asked (wheelSeq). */
  const MOUSE_MODES = new Set([9, 1000, 1001, 1002, 1003, 1005, 1006, 1015, 1016]);
  /* the numbers of one DECSET/DECRST (xterm's params, a sub-param list counts by its first number) split in two */
  function mouseSplit(params) {
    const all = Array.from(params || [], p => (Array.isArray(p) ? p[0] : p));
    return {mouse: all.filter(n => MOUSE_MODES.has(n)), rest: all.filter(n => !MOUSE_MODES.has(n))};
  }
  /* the bytes of one wheel step at a cell (1-based) in the encoding the program asked for: SGR (1006) or the old one */
  function wheelSeq(up, col, row, sgr, urxvt) {
    const b = up ? 64 : 65;
    if (sgr) return '\x1b[<' + b + ';' + col + ';' + row + 'M';
    if (urxvt) return '\x1b[' + (32 + b) + ';' + col + ';' + row + 'M';
    return '\x1b[M' + String.fromCharCode(32 + b, 32 + Math.min(col, 223), 32 + Math.min(row, 223));
  }
  const MAX_INPUT = 60000;  // characters in one typing request (the bridge takes 64 K)

  /* --- the element --- */
  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'className') n.className = v; else if (k === 'text') n.textContent = v; else n.setAttribute(k, v === true ? '' : String(v));
    }
    kids.forEach(c => c != null && n.append(c));
    return n;
  }
  const WORDS = {
    watch: 'Click the screen to type into it',
    type: 'Typing into the helper · Esc twice or a click outside stops',
    typePlain: 'Typing into this terminal · Esc twice or a click outside stops',
    off: 'Watch only · typing is off in Settings',
    ownerOnly: 'Watch only · only the owner can type here',  // ORCH-4980
    offLink: 'Watch only',  // ORCH-1600: with the Turn typing on link beside it, the line says it once
    taken: 'Another page is typing here',
    loading: 'Connecting to the helper’s screen…',
    error: 'The screen stopped updating. orch keeps trying; the helper keeps working.',
    errorNone: 'The helper’s screen could not be opened. orch tries again; the chat view shows what the helper does.',
    late: 'Still waiting for the helper’s screen. The chat view shows what the helper does.',
    held: 'Too many screens are open in this browser. Close one and this one opens by itself.',
    ended: 'The helper’s screen has closed.',
    none: 'No helper screen right now.',
    endedPlain: 'This terminal has closed.',
    nonePlain: 'This terminal is not running right now.',
    oneshot: 'This helper works one step at a time; it has no live screen.',
    notmux: 'The helper’s screen cannot be shown here. The chat view shows what the helper does.',
    nogl: 'This browser cannot draw the terminal. The chat view shows what the helper does.'
  };
  /* the screen's colours from the tokens of the page (xterm needs colour values, so they are read, never written) */
  function theme(node) {
    const cs = typeof getComputedStyle === 'function' ? getComputedStyle(node) : null;
    const t = name => (cs ? cs.getPropertyValue(name).trim() : '') || undefined;
    const base = {black: t('--surface-3'), red: t('--danger'), green: t('--success'), yellow: t('--warning'), blue: t('--info'),
      magenta: t('--brand'), cyan: t('--working'), white: t('--text')};
    return Object.assign({background: t('--sidebar'), foreground: t('--text'), cursor: t('--text'), cursorAccent: t('--sidebar'),
      selectionBackground: t('--brand-soft'), selectionForeground: t('--text')}, base,
    {brightBlack: t('--text-faint'), brightRed: base.red, brightGreen: base.green, brightYellow: base.yellow, brightBlue: base.blue,
      brightMagenta: base.magenta, brightCyan: base.cyan, brightWhite: base.white});
  }
  const reduced = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const hasGL = () => {
    try {
      const c = document.createElement('canvas').getContext('webgl2');
      if (c && typeof c.getExtension === 'function') { const x = c.getExtension('WEBGL_lose_context'); if (x) x.loseContext(); }  // only a probe
      return !!c;
    } catch (e) { return false; }
  };

  /* The normal renderer's rules into a CSSOM sheet of the page (the policy drops its <style> elements): its style
     elements are watched, and the sheet follows each change (a new size, a new font). Returns stop(). */
  function domSheet(hostEl, doc) {
    const d = doc || (typeof document === 'object' ? document : null);
    const Sheet = typeof CSSStyleSheet === 'function' ? CSSStyleSheet : null;
    if (!d || !Sheet || !Array.isArray(d.adoptedStyleSheets) || !hostEl || typeof hostEl.querySelectorAll !== 'function') return () => {};
    let sheet;
    try { sheet = new Sheet(); } catch (e) { return () => {}; }
    d.adoptedStyleSheets = [...d.adoptedStyleSheets, sheet];
    const seen = new Set();
    const sync = () => {
      const els = [...hostEl.querySelectorAll('style')];
      for (const x of els) if (!seen.has(x)) { seen.add(x); if (obs) obs.observe(x, {childList: true, characterData: true, subtree: true}); }
      try { sheet.replaceSync(els.map(x => x.textContent || '').join('\n')); } catch (e) { /* a rule the browser cannot read is left out */ }
    };
    const obs = typeof MutationObserver === 'function' ? new MutationObserver(sync) : null;
    sync();
    return () => {
      if (obs) obs.disconnect();
      d.adoptedStyleSheets = d.adoptedStyleSheets.filter(x => x !== sheet);
    };
  }

  function term(opts) {
    const o = opts || {};
    const label = o.label || 'the helper';
    /* only a state worth a word shows (watch only, another page types); the rest is the keyboard icon's tooltip */
    const say = el('span', {className: 'meta term-say', role: 'status'});
    /* the typing icon (owner pick B a): a keyboard, lit while your keys go to the screen; a click turns typing on or off */
    const sw = el('button', {type: 'button', className: 'btn xs ghost icon term-kbd', 'aria-pressed': 'false', 'aria-label': 'Type into the screen of ' + label, 'data-key': 'term-type', hidden: true});
    if (typeof window.icon === 'function') sw.innerHTML = window.icon('keyboard', 16); else sw.textContent = '\u2328';
    /* Copy: its icon and word; a narrow pane keeps the icon, the word stays its name and tooltip */
    const copyW = el('span', {className: 'term-copy-w', text: 'Copy all'});
    const copy = el('button', {type: 'button', className: 'btn xs ghost term-copy', 'data-key': 'term-copy', hidden: true});
    if (typeof window.icon === 'function') copy.innerHTML = window.icon('copy', 16);
    copy.append(copyW);
    /* ORCH-1600: "typing is off in Settings" takes the person straight to that switch (the page gives the address) */
    const turnOn = o.settingsHref ? el('a', {className: 'btn xs ghost', href: o.settingsHref, 'data-key': 'term-settings', text: 'Turn typing on', hidden: true}) : null;
    const tools = el('span', {className: 'term-tools', 'data-key': 'term-tools'}, say, turnOn, sw, copy);
    const bar = o.toolsOut ? null : el('div', {className: 'term-bar'}, tools);
    const host = el('div', {className: 'term-host'});
    const screen = el('div', {className: 'term-screen', role: 'group', 'aria-label': 'Screen of ' + label}, host);
    const loading = el('div', {className: 'term-state'}, el('span', {className: 'skeleton line'}), el('span', {className: 'skeleton line'}), el('span', {className: 'skeleton line short'}));
    const note = el('p', {className: 'term-state meta', hidden: true});
    /* ORCH-1695: without a screen the box is one line and one next step (the bar above said the same line again) */
    const nx = o.next && o.next.text ? o.next : null;
    const go = nx ? el('button', Object.assign({}, nx.attrs || {}, {type: 'button', className: 'btn outline sm term-next', 'data-key': (nx.attrs && nx.attrs['data-key']) || 'term-next', text: nx.text, hidden: true})) : null;
    if (go && typeof nx.run === 'function') go.addEventListener('click', () => nx.run(state));
    const root = el('div', {className: 'term', 'data-typing': 'off', 'data-state': 'loading'}, bar, screen, loading, note, go);

    let pressed = false;  // a press outside that stopped typing, the button still down
    let state = 'loading', live = false, typing = false, allowed = false, ownerOnly = false, canType = true, taken = false, escAt = 0, escTimer = null;
    let followAsked = false, inHistory = false;  // inHistory: the person turned back in the helper's history
    let out = '', timer = null, chain = Promise.resolve(), gen = 0, sizeTimer = null, sent = '', lastFocus = null;
    let xt = null, fit = null, tried = false, cols = 80, rows = 24, watcher = null, baseFont = 13;
    let fresh = false, sizeNo = false, baseCell = null;  // fresh: the first screen after a hello sizes the window; sizeNo: refused (403)
    let late = false, lateTimer = null;  // late: the first screen took more than LATE_MS (the grey lines give way to a word)
    let noGL = false, unsheet = null;  // noGL: draw with the normal renderer (WebGL failed or its context was lost)
    const mouse = new Set();  // mouse modes the program asked for (ORCH-3594): kept here, never given to xterm
    let mouseOff = 0, wheelAcc = 0;  // mouseOff: our own "mouse off" lines still on their way to xterm

    /* xterm is made with the first screen (it measures its font in the page) */
    function make() {
      if (xt || tried) return !!xt;
      tried = true;
      const T = window.Terminal, GL = window.WebglAddon && window.WebglAddon.WebglAddon, Fit = window.FitAddon && window.FitAddon.FitAddon;
      if (typeof T !== 'function') { state = 'nogl'; words(); return false; }
      if (typeof GL !== 'function' || !hasGL()) noGL = true;  // no WebGL here: the normal renderer draws it
      const cs = typeof getComputedStyle === 'function' ? getComputedStyle(screen) : null;
      baseFont = Math.round(parseFloat(cs && cs.fontSize) || 13);
      xt = new T({cols, rows, disableStdin: true, cursorBlink: false, scrollback: 2000,
        fontFamily: (cs && cs.fontFamily) || 'monospace', fontSize: baseFont, lineHeight: 1.2,
        theme: theme(root), screenReaderMode: false,
        linkHandler: {allowNonHttpProtocols: false, activate: (e, uri) => { if (/^https?:\/\//i.test(uri)) window.open(uri, '_blank', 'noopener,noreferrer'); }}});
      if (!noGL) {
        const gl = new GL();
        try {
          xt.loadAddon(gl);
          /* ORCH-3959: the browser took the drawing back (16 per page, sleep/wake, a graphics switch). The same terminal
             draws on with the normal renderer, its screen kept; only when that fails is a whole new screen asked for
             (no new screen came by itself: the box stayed empty for good). */
          gl.onContextLoss(() => {
            noGL = true;
            try {
              gl.dispose();
              if (!unsheet) unsheet = domSheet(host);
              root.dataset.renderer = 'dom';
              if (xt && typeof xt.refresh === 'function') xt.refresh(0, xt.rows - 1);  // drawn again at once by the new renderer
            } catch (e) {
              try { setTyping(false); unmake(); } catch (e2) { xt = null; tried = false; live = false; }  // the screen is asked for whatever happens
              state = 'loading'; words();
              if (typeof o.onStale === 'function') o.onStale();
            }
          });
        } catch (e) { noGL = true; xt.dispose(); xt = null; tried = false; return make(); }
      }
      if (typeof Fit === 'function') { fit = new Fit(); xt.loadAddon(fit); }
      try { xt.open(host); } catch (e) {
        unmake();
        if (noGL) { state = 'nogl'; words(); return false; }
        noGL = true; return make();  // WebGL failed while it opened: once more with the normal renderer
      }
      if (noGL) { unsheet = domSheet(host); root.dataset.renderer = 'dom'; }
      xt.onData(d => { if (typing) { out += d; schedule(); } });  // watching: xterm takes no input at all (disableStdin)
      xt.attachCustomKeyEventHandler(keyFilter);
      if (typeof xt.onSelectionChange === 'function') xt.onSelectionChange(copyWord);
      if (xt.parser && typeof xt.parser.registerCsiHandler === 'function') {
        const keep = on => params => {
          const {mouse: m, rest} = mouseSplit(params);
          if (!m.length) return false;  // not the mouse: xterm sets it as usual
          if (!on && !rest.length && mouseOff > 0) { mouseOff--; return false; }  // our own line below: xterm turns them off
          m.forEach(n => (on ? mouse.add(n) : mouse.delete(n)));
          if (!rest.length) return true;
          /* a line with other modes too (rare): xterm sets the whole line in its place, so the screen keeps its order,
             and our own line right after takes the mouse back off */
          if (on) { mouseOff++; xt.write('\x1b[?' + m.join(';') + 'l'); }
          return false;
        };
        xt.parser.registerCsiHandler({prefix: '?', final: 'h'}, keep(true));
        xt.parser.registerCsiHandler({prefix: '?', final: 'l'}, keep(false));
      }
      return true;
    }
    /* free the terminal and its copied style sheet; the next screen makes it again */
    function unmake() {
      if (xt) { try { xt.dispose(); } catch (e) { /* already gone */ } xt = null; }
      if (unsheet) { unsheet(); unsheet = null; }
      if (drawnWatch) { drawnWatch.disconnect(); drawn = drawnWatch = null; }
      fit = null; host.textContent = ''; tried = false; live = false;
    }
    /* keys xterm must leave alone: Esc twice stops typing (a single Esc goes to the helper a moment later); Enter on the
       screen while not typing starts it; Ctrl+C or Cmd+C with a selection copies it; other Cmd keys. Shift+Tab is the
       helper's (ORCH-2199: it switches the helper's mode) and goes in like any key. */
    function macKeys() {
      const n = typeof navigator === 'object' && navigator ? navigator : {};
      return /Mac|iPhone|iPad|iPod/.test(String((n.userAgentData && n.userAgentData.platform) || n.platform || ''));
    }
    function keyFilter(e) {
      if (e.type !== 'keydown') return true;
      if (!typing && e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); setTyping(true); return false; }
      if (typing && e.key === 'Escape' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        /* ORCH-6130: the gap is between the presses (the event's own time), not between their handling: a busy page
           handled the second one late, so the first reached the helper (its step stopped) and typing stayed on */
        const at = e.timeStamp || performance.now();
        const waiting = escTimer !== null;
        clearTimeout(escTimer); escTimer = null;
        if (escAt && at - escAt < ESC_TWICE) { escAt = 0; setTyping(false); return false; }
        if (waiting) sendEsc();  // a press of its own, its timer only late: not lost
        escAt = at;
        /* one more turn before it goes: after a stall a second press already queued is handled first */
        escTimer = setTimeout(() => { escTimer = setTimeout(() => { escTimer = null; sendEsc(); }, 0); }, ESC_TWICE);
        return false;
      }
      const k = String(e.key || '').toLowerCase();
      if ((e.ctrlKey || e.metaKey) && !e.altKey && k === 'c' && xt && xt.hasSelection()) { copyText(cleanSelection(xt.getSelection())); e.preventDefault(); return false; }
      if (e.metaKey) return false;
      /* ORCH-3977: paste always works: off a Mac, Ctrl+V and Ctrl+Shift+V are the paste keys; xterm would turn them into
         a key for the program and no paste came. Left to the browser, its paste lands in the paste handler below.
         Ctrl+Shift+C with nothing selected copies nothing and is never a stop (Ctrl+C) for the helper. */
      if (e.ctrlKey && !e.altKey && !macKeys() && (k === 'v' || (k === 'c' && e.shiftKey))) return false;
      return true;
    }
    function sendEsc() { if (typing) { out += '\x1b'; schedule(); } }
    function words() {
      const w = !live ? WORDS[state] || WORDS.none : typing ? (o.plain ? WORDS.typePlain : WORDS.type)
        : allowed && canType ? (taken ? WORDS.taken : WORDS.watch) : ownerOnly ? WORDS.ownerOnly : turnOn && !allowed ? WORDS.offLink : WORDS.off;
      // no explaining line (owner pick H a): only a state worth a word (watch only, another page types, reconnecting)
      const shown = live ? (taken || !(allowed && canType) ? w : '') : (state === 'loading' || state === 'error') && xt ? w : '';
      if (say.textContent !== shown) say.textContent = shown;
      say.hidden = !shown;
      sw.hidden = !(live && allowed && canType && (typing || pressed));  // lit only while your keys go there (owner pick B a)
      sw.setAttribute('title', w);
      if (turnOn) turnOn.hidden = !(live && !allowed && !ownerOnly);
      sw.setAttribute('aria-pressed', String(typing));
      root.dataset.typing = typing ? 'on' : 'off';
      root.dataset.state = live ? 'live' : state;
      screen.hidden = !(live || ((state === 'error' || state === 'loading') && xt));  // the last screen stays while it reconnects
      /* ORCH-4294: never grey lines or an empty box for good: waiting too long and a refused screen say so in words */
      const waiting = state === 'loading' && !xt;
      if (waiting && !late && !lateTimer) lateTimer = setTimeout(() => { lateTimer = null; late = true; words(); }, LATE_MS);
      if (!waiting) { clearTimeout(lateTimer); lateTimer = null; late = false; }
      loading.hidden = live || state !== 'loading' || !!xt || late;
      note.hidden = live || (state === 'loading' && !late) || (state === 'error' && !!xt);
      const key = waiting && late ? 'late' : state === 'error' && !xt ? 'errorNone' : state;
      const said = o.plain && WORDS[key + 'Plain'] ? WORDS[key + 'Plain'] : WORDS[key] || WORDS.none;
      note.textContent = note.hidden ? '' : said;
      if (bar) bar.hidden = !note.hidden;
      if (go) go.hidden = note.hidden;
      if (note.hidden) delete root.dataset.note; else root.dataset.note = '';
      copy.hidden = !live;
      copyWord();
    }
    function hello(h) { allowed = !!(h && h.typing_allowed === true); ownerOnly = !!(h && h.owner_only === true); taken = false; fresh = true; sizeNo = false; sent = '';  // a new stream: the size goes out again (W-002)
      if (typing && !allowed) setTyping(false); words(); }
    /* who types into this session now: another page took it, so this one goes back to watching (ORCH-883) */
    function typingBy(by) {
      taken = by === 'other';
      if (taken && typing) setTyping(false, true); else words();
      if (by === 'none') measure(true);  // nobody types (the page that sized it may have left): size it again
    }
    /* the box keeps the newest line and the cursor in view (ORCH-882), until the person scrolls away: the kit's
       UI.stayAtEnd (ORCH-6874), which also brings the helper's own history (xterm's) back with its button */
    function followAt() {
      if (!xt) return null;  // no screen: the box stays where it is (the last screen stays while it reconnects)
      const b = xt.buffer && xt.buffer.active;
      const scr = host.querySelector && host.querySelector('.xterm-screen');
      /* xterm's own history goes to its top when the pane is drawn again or changes its size: unless the person turned
         back in it, it stays at the newest line, and its scroll box with it (else the next wheel turn jumps to the oldest) */
      if (!inHistory && !(screen._stay && screen._stay.byHand())) {  // not while their wheel turns it
        if (back()) xt.scrollToBottom();
        const view = host.querySelector && host.querySelector('.xterm-viewport');
        if (view) view.scrollTop = view.scrollHeight;
      }
      const height = scr ? scr.offsetHeight : 0;
      if (!b || !height || !rows) return null;
      let last = 0;
      for (let i = rows - 1; i >= 0; i--) { const l = b.getLine(b.baseY + i); if (l && l.translateToString(true).trim()) { last = i; break; } }
      const pad = scr.getBoundingClientRect().top - screen.getBoundingClientRect().top + screen.scrollTop;
      return followTop({cursorRow: b.cursorY, lastRow: last, rowPx: height / rows, pad, view: screen.clientHeight, height: screen.scrollHeight});
    }
    const back = () => { const b = xt && xt.buffer && xt.buffer.active; return !!b && b.viewportY < b.baseY; };
    const stay = () => (window.UI && typeof window.UI.stayAtEnd === 'function'
      ? window.UI.stayAtEnd(screen, {end: followAt, away: () => inHistory, latest: () => { inHistory = false; if (xt) xt.scrollToBottom(); }}) : null);
    /* xterm draws a new font or size a frame later: the box follows when the drawn screen has its height */
    let drawn = null, drawnWatch = null;
    function watchDrawn() {
      const scr = typeof ResizeObserver === 'function' && host.querySelector && host.querySelector('.xterm-screen');
      if (!scr || scr === drawn) return;
      if (drawnWatch) drawnWatch.disconnect();
      drawn = scr; drawnWatch = new ResizeObserver(() => follow()); drawnWatch.observe(scr);
    }
    function follow() {
      watchDrawn();
      if (followAsked) return;
      followAsked = true;
      const run = () => { followAsked = false; const s = stay(); if (s) s.put(); };
      if (typeof requestAnimationFrame === 'function') requestAnimationFrame(run); else run();
    }
    /* a scroll of the helper's history (xterm's own, inside the box): the person's turns it back, any other is undone */
    if (typeof host.addEventListener === 'function') host.addEventListener('scroll', e => {
      const s = stay(), v = e.target;
      if (!s) return;
      if (s.byHand()) inHistory = v.scrollHeight - v.clientHeight - v.scrollTop > 4;
      else if (!inHistory) follow();
      s.paint();
    }, {capture: true, passive: true});
    /* ORCH-3594: while typing, a wheel turn goes to a program that asked for the mouse (tmux scrolls its history);
       watching, or a program that did not ask, the box scrolls as usual */
    screen.addEventListener('wheel', e => {
      if (!typing || !xt || e.ctrlKey || e.metaKey || ![1000, 1002, 1003].some(n => mouse.has(n)) || !(e.deltaY || 0)) return;
      const box = (typeof host.querySelector === 'function' && host.querySelector('.xterm-screen')) || host;
      const r = box.getBoundingClientRect();
      if (!r.width || !r.height) return;
      e.preventDefault(); e.stopPropagation();
      const cellH = r.height / rows;
      wheelAcc += e.deltaMode === 1 ? e.deltaY : e.deltaMode === 2 ? e.deltaY * rows : e.deltaY / cellH;  // in lines
      const steps = Math.trunc(wheelAcc / 3);  // one step scrolls a program about three lines: a trackpad turn is many small ones
      if (!steps) return;
      wheelAcc -= steps * 3;
      const col = Math.max(1, Math.min(cols, Math.floor((e.clientX - r.left) / (r.width / cols)) + 1));
      const row = Math.max(1, Math.min(rows, Math.floor((e.clientY - r.top) / cellH) + 1));
      const one = wheelSeq(steps < 0, col, row, mouse.has(1006), mouse.has(1015));
      out += one.repeat(Math.min(Math.abs(steps), 10));
      schedule();
    }, {capture: true, passive: false});
    function screenNow(s) {
      if (!make()) return;
      const z = clamp(s);
      xt.reset();
      inHistory = false;  // the history went with it: the newest line again
      if (screen._stay) screen._stay.latest();
      mouse.clear(); mouseOff = 0; wheelAcc = 0;  // the screen tells its modes again
      if (z) { cols = z.cols; rows = z.rows; xt.resize(cols, rows); }
      xt.write(bytes(s && s.data), follow);
      live = true; state = 'live'; words();
      fitWidth();  // after words(): the box is shown now and can be measured
      if (typing || fresh) measure(true);  // a screen sent again after a gap does not take the size back
      fresh = false;
    }
    function write(b64) { if (xt && live) xt.write(bytes(b64), follow); }
    function size(z) {
      const n = clamp(z);
      if (!n || !xt) return;
      cols = n.cols; rows = n.rows; sent = cols + 'x' + rows;
      xt.resize(cols, rows);
      fitWidth();
      follow();
    }
    function end(why) {
      if (typing) setTyping(false);
      state = live || state === 'ended' ? 'ended' : (why in WORDS ? why : 'none');
      live = false; words();
    }
    /* the stream is (re)connecting or failed: nothing can be typed until a new hello and screen arrive, and typing
       needs the person's switch again */
    function show(next) {
      setTyping(false);
      live = false; allowed = false; state = next; words();
    }
    function setTyping(on, byOther) {
      if (!on) { clearTimeout(escTimer); escTimer = null; escAt = 0; }
      const want = !!on && live && allowed && canType && !!xt;
      if (want) taken = false;
      if (want === typing) { words(); return; }
      typing = want; sent = '';
      if (!typing) { out = ''; clearTimeout(timer); timer = null; clearTimeout(sizeTimer); sizeTimer = null; gen++; }  // nothing typed before goes out later
      if (xt) { xt.options.disableStdin = !typing; xt.options.cursorBlink = typing && !reduced(); }
      words();
      fitWidth();
      if (typing) { xt.focus(); measure(true); } else follow();
      if (typeof o.onTyping === 'function') o.onTyping(typing, !!byOther);
    }
    /* what xterm hands over goes out in order, one request at a time */
    function schedule() { if (!timer) timer = setTimeout(() => { timer = null; chain = chain.then(flush, flush); }, 20); }
    async function flush() {
      const mine = gen;
      while (out && typing && mine === gen) {
        let n = Math.min(out.length, MAX_INPUT);
        if (n < out.length && /[\ud800-\udbff]/.test(out[n - 1])) n--;  // never one half of a letter in each request
        const data = out.slice(0, n);
        out = out.slice(data.length);
        const r = typeof o.onInput === 'function' ? await o.onInput(data) : {ok: false, status: 0};
        if (mine !== gen) return;  // typing was turned off while this was out
        if (r && r.ok) continue;
        if (r && r.status === 403) { if (/is off/.test(r.text || '')) allowed = false; else canType = false; }
        if (r && r.status === 409 && /Another page/.test(r.text || '')) taken = true;
        setTyping(false);
        return;
      }
    }
    /* a paste goes in as one block, no question, never with an Enter at its end (owner pick M a); a paste into the
       screen while watching turns typing on first, as a click would (xterm sends it bracketed when the program asked) */
    root.addEventListener('paste', e => {
      if (!screen.contains(e.target)) return;
      const t = pasteText((e.clipboardData && e.clipboardData.getData('text')) || '');
      e.preventDefault(); e.stopPropagation();  // every paste goes in cleaned, never as the browser hands it to xterm
      if (!t) return;
      if (!typing) setTyping(true);
      if (typing && xt) xt.paste(t);
    }, true);
    /* a click into the screen types there (owner pick B a); a drag selects text to copy and changes nothing */
    let downAt = null;
    screen.addEventListener('pointerdown', e => { downAt = e.button === 0 || e.button == null ? {x: e.clientX, y: e.clientY} : null; });
    screen.addEventListener('pointerup', e => {
      const d = downAt; downAt = null;
      if (!d || typing || Math.abs((e.clientX || 0) - (d.x || 0)) > 4 || Math.abs((e.clientY || 0) - (d.y || 0)) > 4) return;
      if (xt && xt.hasSelection()) return;
      setTyping(true);
    });
    /* a click anywhere outside the screen (and its tools) stops typing */
    const outside = e => {
      if (!typing || root.contains(e.target) || tools.contains(e.target)) return;
      pressed = true;  // the icon keeps its place until the click is done: the buttons beside it do not move under the mouse
      setTyping(false);
    };
    const released = () => { if (pressed) setTimeout(() => { pressed = false; words(); }, 60); };
    const OUTSIDE = [['pointerdown', outside], ['pointerup', released], ['pointercancel', released]];
    if (typeof document === 'object' && typeof document.addEventListener === 'function') OUTSIDE.forEach(([t, f]) => document.addEventListener(t, f, true));
    sw.addEventListener('click', e => { e.preventDefault(); setTyping(!typing); });
    /* Copy says what it copies (ORCH-2199): the selection when there is one, else all of the screen's text */
    const COPY_SEL = 'Copy selection', COPY_ALL = 'Copy all';
    let copyBusy = false;
    function copyWord() {
      if (copyBusy) return;
      const w = xt && xt.hasSelection() ? COPY_SEL : COPY_ALL;
      if (copyW.textContent !== w) copyW.textContent = w;
      copy.setAttribute('title', w);
      copy.setAttribute('aria-label', w);
    }
    /* ORCH-3594: the browser's own copy first, while the key press or click still counts: it works on a plain http
       address too, where navigator.clipboard is missing (a LAN or private-network address). The Clipboard API only
       when the browser refused that. */
    async function copyText(text) {
      let ok = false;
      const take = e => {
        if (!e.clipboardData) return;
        e.clipboardData.setData('text/plain', text);
        e.preventDefault();
        if (typeof e.stopImmediatePropagation === 'function') e.stopImmediatePropagation();
        ok = true;
      };
      const doc = typeof document === 'object' ? document : null;
      if (doc && typeof doc.execCommand === 'function' && typeof doc.addEventListener === 'function') {
        doc.addEventListener('copy', take, true);
        try { doc.execCommand('copy'); } catch (err) { /* refused: the next way */ }
        doc.removeEventListener('copy', take, true);
      }
      if (!ok && doc && typeof doc.execCommand === 'function' && typeof doc.createElement === 'function' && doc.body) {
        /* Safari fires no copy event without a page selection: copy from a hidden text box, then the keys go back */
        const was = doc.activeElement, box = doc.createElement('textarea');
        box.value = text; box.setAttribute('readonly', ''); box.setAttribute('aria-hidden', 'true');
        box.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0';
        doc.body.append(box);
        try { box.select(); box.setSelectionRange(0, text.length); ok = !!doc.execCommand('copy'); } catch (err) { ok = false; }
        box.remove();
        if (was && typeof was.focus === 'function') was.focus();
      }
      if (!ok) {
        try { await navigator.clipboard.writeText(text); ok = true; } catch (err) { ok = false; }
      }
      copyBusy = true;
      copyW.textContent = ok ? 'Copied' : 'Select and press Ctrl+C';
      setTimeout(() => { copyBusy = false; copyWord(); }, 1600);
    }
    function allText() {
      if (!xt) return '';
      const b = xt.buffer.active, lines = [];
      for (let i = 0; i < b.length; i++) { const l = b.getLine(i); lines.push({text: l ? l.translateToString(false) : '', wrapped: !!(l && l.isWrapped)}); }  // untrimmed: a space at a wrap stays
      return plainText(lines);
    }
    copy.addEventListener('click', () => copyText(xt && xt.hasSelection() ? cleanSelection(xt.getSelection()) : allText()));
    /* the browser's own copy (right-click, Edit menu) gives the same text */
    root.addEventListener('copy', e => {
      if (!xt || !xt.hasSelection() || !e.clipboardData) return;
      e.clipboardData.setData('text/plain', cleanSelection(xt.getSelection()));
      e.preventDefault();
    });
    /* while watching, the helper's whole width fits the box: a smaller font (ORCH-1758); typing uses the page's font,
       and its size then follows the box (measure). What still does not fit wraps at the box's width (W-002). */
    function setFont(f) { if (xt.options.fontSize !== f) xt.options.fontSize = f; }
    /* one cell as drawn now (xterm rounds it to whole pixels, so it does not scale with the font) */
    function cell() {
      const scr = host.querySelector && host.querySelector('.xterm-screen'), c = xt && xt.cols;
      return scr && scr.offsetWidth && c && rows ? {w: scr.offsetWidth / c, h: scr.offsetHeight / rows} : null;
    }
    /* the columns the page's terminal draws: the helper's own, or fewer when they do not fit the box even at the
       smallest font (W-002 improve: drawn at the page font and wrapped at the box's width, never a sideways scroll). The helper keeps its size;
       only this page draws it narrower, until the box size reaches the helper (measure) or its screen gets smaller. */
    function wrapAt(n) {
      const c = Math.max(10, Math.min(cols, n | 0));
      if (xt.cols !== c || xt.rows !== rows) xt.resize(c, rows);
    }
    function fitWidth() {
      if (!xt) return;
      if (xt.options.fontSize === baseFont) baseCell = cell() || baseCell;
      if (!fit) { setFont(baseFont); return; }
      const min = typing || o.plain ? baseFont : Math.min(baseFont, MIN_FONT);  // typing and your own terminal: the page's 13 px
      let p = fit.proposeDimensions();
      if (!p || !(p.cols > 0)) return;  // the box is not shown now; fitted again when it is (ResizeObserver)
      let f = typing ? baseFont : fitFont({base: baseFont, min, cur: xt.options.fontSize, fitCols: p.cols, cols});
      setFont(f);
      for (let i = 0; i < 6 && f > min; i++) {  // a cell's width is rounded to whole pixels: smaller until it fits
        p = fit.proposeDimensions();
        if (!p || p.cols >= cols) break;
        f = Math.max(min, f - 0.5);
        setFont(f);
      }
      p = fit.proposeDimensions();
      if (p && p.cols > 0 && p.cols < cols && f !== baseFont) {  // it wraps anyway: then at the page font, easier to read
        setFont(baseFont);
        p = fit.proposeDimensions();
      }
      if (p && p.cols > 0) wrapAt(p.cols);
    }
    /* the size: the helper's screen follows the box (sent once it stays the same for a moment) while typing, and
       while watching when no other page types (ORCH-1758), typing allowed or not (ORCH-2461: watch only wrapped) */
    const sizer = () => typing || (live && canType && !taken && !sizeNo);
    function measure(now) {
      if (!sizer() || !fit || typeof o.onSize !== 'function') return;
      clearTimeout(sizeTimer);
      sizeTimer = setTimeout(() => {
        sizeTimer = null;
        if (!sizer()) return;
        const p = fit.proposeDimensions(), cur = xt.options.fontSize;
        // the columns at the page font, while the screen is drawn smaller: scaled, never the font changed for it
        const c = cur !== baseFont && baseCell && cell();
        const z = clamp(!p || cur === baseFont ? p : c ? {cols: Math.floor(p.cols * c.w / baseCell.w), rows: Math.floor(p.rows * c.h / baseCell.h)}
          : {cols: Math.floor(p.cols * cur / baseFont), rows: Math.floor(p.rows * cur / baseFont)});
        if (!z) return;
        const sig = z.cols + 'x' + z.rows;
        if (sig === sent || (z.cols === cols && z.rows === rows)) { sent = sig; return; }
        sent = sig;
        Promise.resolve(o.onSize(z)).then(r => {
          if (!(r && r.ok === false) || sent !== sig) return;
          sent = '';  // a size that did not go is tried again; meanwhile it is drawn to fit
          if (r.status === 403 && !typing) sizeNo = true;  // refused (no sign-in): no more sizes until a hello
          fitWidth();
        });
      }, now ? 0 : 250);
    }
    if (typeof ResizeObserver === 'function') { watcher = new ResizeObserver(() => { measure(false); fitWidth(); if (!typing) follow(); }); watcher.observe(screen, {box: 'border-box'}); }  // a scroll bar coming or going is no new size
    /* the page the person looks at sizes the helper's screen (ORCH-1758: the last page opened or resized; W-002: or
       shown again): a tab shown again or the window focused sends its box size when another page had set another */
    const seen = () => { if (typeof document !== 'object' || document.visibilityState !== 'hidden') measure(true); };
    if (typeof window === 'object' && typeof window.addEventListener === 'function') window.addEventListener('focus', seen);
    if (typeof document === 'object' && typeof document.addEventListener === 'function') document.addEventListener('visibilitychange', seen);
    root.addEventListener('focusin', e => { lastFocus = e.target; });  // the screen's own text area
    root.addEventListener('focusout', e => { if (e.relatedTarget && !root.contains(e.relatedTarget)) lastFocus = null; });
    words();
    return {
      el: root, tools, hello, typingBy, screen: screenNow, write, size, end, show, setTyping,
      typing: () => typing,
      /* after the page drew the pane again: the keyboard goes back into the screen while typing, and only when nothing
         else on the page has it now */
      back() {
        const a = document.activeElement;
        if (!typing || !lastFocus || !root.contains(lastFocus) || (a && a !== document.body && !root.contains(a))) return;
        if (a !== lastFocus) lastFocus.focus({preventScroll: true});
      },
      dispose() {
        setTyping(false);
        clearTimeout(lateTimer); lateTimer = null;
        if (typeof document === 'object' && typeof document.removeEventListener === 'function') OUTSIDE.forEach(([t, f]) => document.removeEventListener(t, f, true));
        if (watcher) watcher.disconnect();
        if (typeof window === 'object' && typeof window.removeEventListener === 'function') window.removeEventListener('focus', seen);
        if (typeof document === 'object' && typeof document.removeEventListener === 'function') document.removeEventListener('visibilitychange', seen);
        unmake();
      }
    };
  }
  term.followTop = followTop; term.MIN_FONT = MIN_FONT; term.LATE_MS = LATE_MS; term.plainText = plainText; term.cleanSelection = cleanSelection; term.mouseSplit = mouseSplit; term.wheelSeq = wheelSeq; term.fitFont = fitFont; term.domSheet = domSheet;
  term.pasteText = pasteText; term.cleanPaste = cleanPaste; term.lineCount = lineCount; term.bytes = bytes; term.clamp = clamp; term.WORDS = WORDS;
  UI.term = term;
  if (typeof module === 'object' && module.exports) module.exports = term;
})();
