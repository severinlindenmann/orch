/* The workspace's one browser, live: Watch or Control (ORCH-4536, owner pick A: Control fills the window). The whole
   screen comes as VNC, drawn by noVNC (novnc.js, loaded with the first view; licence in LICENSE-novnc.txt). The looks are
   the helper's browser's own (browser.css .bview*).
     UI.screenView({label, connect, onHide, load, pictures})  -> {el, state(), dispose()}
       connect(mode, move, on) -> {send(bytes), act(action, epoch) -> Promise<{ok, text}>, close()}   the page's connection.
            mode 'watch' | 'control'; move: take control from the person's other page. It calls on.data(Uint8Array),
            on.control({state: 'helper'|'finishing'|'person'|'paused', epoch, mine, asking?}) and once on.end({why}).
       load() -> Promise<{RFB, keysyms}>   novnc.js
       pictures (a Mac, ORCH-7003, control ORCH-7004): no noVNC. Pictures come as on.picture(Uint8Array), one JPEG
            each, drawn on a canvas; an empty one: no page is open. In control on.page({tabs, front}) names the person's
            pages and on.page({pick}) a drop-down list; what the person does goes up as lines of JSON (screencast.py).
            While watching nothing is sent.
   The server decides what a view may do; this only draws it. A view that ends is opened again to watch, after 1, 2, 4, 8,
   then every 15 s. In control every key goes to the site; F6 moves to the buttons. Pasted text is typed; nothing is copied
   back. On a touch screen Keyboard opens the phone's keyboard. Pure part for tests: UI.screenView.paint, typed. */
(() => {
  'use strict';
  const UI = (typeof window === 'object' ? (window.UI = window.UI || {}) : {});
  const WAIT = [1000, 2000, 4000, 8000, 15000];
  const ENTER = 0xFF0D, TAB = 0xFF09, BACKSPACE = 0xFF08, HELD = [0xFFE3, 0xFFE4, 0xFFE7, 0xFFE8, 0xFFEB, 0xFFEC];
  // A Mac's view: the keys sent as keys (the rest arrive as the text they make), and how much goes in one line
  const NAMED = ['Enter', 'Tab', 'Backspace', 'Delete', 'Escape', 'ArrowLeft', 'ArrowUp', 'ArrowRight', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown'];
  const BATCH = 40, TEXT_MAX = 2000, MOVE_EVERY = 40, DRAG = 8, SETTLE = 700;

  /* What the box says: {say, pick, off, lead, line, more, kind, acts, end}. acts: [words, look, what it does]. */
  function paint(mode, phase, c, why, only) {
    if (phase === 'ended') return {end: why || 'The browser is stopped. It starts again when a helper needs it.'};
    if (phase === 'connecting') return {say: 'Connecting to the browser…', spin: true, off: true, pick: mode};
    const st = c || {state: 'helper'};
    if (only && only.empty && mode !== 'control' && st.state === 'helper' && !st.asking) return {say: 'No page is open in the browser right now.', pick: 'watch'};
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
    bar.append(say, seg);
    const hide = o.onHide ? button('Hide', 'ghost', () => o.onHide()) : null;
    if (hide) bar.append(hide);
    const screen = make('div', 'bview-screen'), pic = make('div', 'bview-vnc');
    pic.setAttribute('role', 'img');
    const field = make('textarea', 'sr-only');  // the phone's keyboard types into it
    field.setAttribute('aria-label', 'Type into the browser'); field.setAttribute('autocapitalize', 'off'); field.setAttribute('autocomplete', 'off'); field.setAttribute('spellcheck', 'false'); field.tabIndex = -1;
    screen.append(pic, field);
    const tabs = make('ul', 'bview-tabs'), list = make('div', 'menu bview-pick');  // a Mac in control
    tabs.setAttribute('aria-label', 'Your pages'); tabs.hidden = true;
    list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', 'Choices'); list.hidden = true;
    if (o.pictures) screen.append(list);
    const box = make('div', 'bview-ctl'), text = make('div', 'bview-ctl-text'), line = make('p', 'bview-ctl-line'), more = make('p', 'bview-ctl-more meta'), note = make('p', 'bview-ctl-note meta'), acts = make('div', 'bview-ctl-acts');
    line.setAttribute('role', 'status'); note.setAttribute('role', 'status');
    text.append(line, more, note); box.append(text, acts);
    el.append(bar, screen, box);
    if (o.pictures) el.append(tabs);

    let mode = 'watch', phase = 'connecting', why = '', ctl = null, link = null, rfb = null, channel = null, run = 0, tries = 0, timer = 0, disposed = false, drawn = '';
    let empty = false, decoding = false, next = null;  // a Mac: no page; one picture is decoded at a time
    let front = '', listed = '', coming = '', chosen = '', quiet = 0, unasked = false, queue = [], later = 0, picked = 0, held = '', last = {x: 0, y: 0}, spot = 0, touched = null;  // spot: where the last click was, across  // a Mac in control

    function show() {
      const p = paint(mode, phase, ctl, why, o.pictures ? {empty} : null), sig = JSON.stringify(p);
      screen.hidden = !!o.pictures && mode === 'watch' && empty && phase === 'live';  // no page: no empty box
      tabs.hidden = !(mode === 'control' && phase === 'live' && tabs.children.length);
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
      clearTimeout(later); later = 0; queue = []; front = listed = coming = chosen = ''; quiet = 0; unasked = false; held = ''; touched = null;
      tabs.replaceChildren(); closeList();
      if (o.pictures) pic.replaceChildren();  // no picture stays after the view ends
    }

    /* A picture of a Mac's view. Only the newest waits while one is decoded. */
    function picture(bytes, here) {
      if (!bytes.length) { empty = true; phase = 'live'; tries = 0; next = null; pic.replaceChildren(); show(); return; }
      next = bytes; next.of = coming;  // the page this picture is of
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
        if (!canvas) {
          canvas = make('canvas'); pic.replaceChildren(canvas);
          pic.setAttribute('aria-label', 'Picture of the shared browser.' + (mode === 'control' ? ' Keys go to the site. F6 moves to the buttons.' : ''));
          if (mode === 'control') field.focus({preventScroll: true});
        }
        if (canvas.width !== img.width || canvas.height !== img.height) { canvas.width = img.width; canvas.height = img.height; }
        canvas.getContext('2d').drawImage(img, 0, 0);
        img.close();
        if (bytes.of && bytes.of === listed && front !== listed) {  // on the screen now: it may be typed into
          front = listed;
          // one that came up by itself takes nothing for a moment, counted from when it can be seen
          quiet = unasked ? Date.now() + SETTLE : 0;
          unasked = false;
        }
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
      if (o.pictures) {
        link = o.connect(want, !!move, {
          data: () => {},
          picture: bytes => { if (here()) picture(bytes, here); },
          page: d => { if (here() && want === 'control') pages(d || {}); },
          control: c => { if (here()) { ctl = c; show(); } },
          end: d => { if (here()) ended(d || {}, want); },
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

    /* --- a Mac in control: lines of JSON up --- */
    const hands = () => !!o.pictures && mode === 'control' && phase === 'live' && !!link && !!front;
    const canvasNow = () => pic.querySelector('canvas');
    function flush() {
      clearTimeout(later); later = 0;
      const canvas = canvasNow();
      while (queue.length && link && front && canvas) {
        link.send(new TextEncoder().encode(JSON.stringify({at: front, w: canvas.width, h: canvas.height, events: queue.splice(0, BATCH)}) + '\n'));
      }
    }
    function put(ev) {
      // (not into a page that has only just come up by itself: it was not what the person was typing into)
      if (!hands() || Date.now() < quiet) return;
      const end = queue[queue.length - 1];
      if (ev.t === 'move' && end && end.t === 'move') queue.pop();  // only where the pointer is now
      queue.push(ev);
      if (ev.t !== 'move' && ev.t !== 'wheel') flush();
      else if (!later) later = setTimeout(flush, MOVE_EVERY);
    }
    function one(ev) { flush(); queue.push(ev); flush(); }  // a tab or a choice goes alone
    function key(name, mod) { put({t: 'key', type: 'down', key: name, mod: mod || 0}); put({t: 'key', type: 'up', key: name, mod: mod || 0}); }
    function write(text, as) {
      const s = String(text).replace(/\r\n?/g, '\n').slice(0, TEXT_MAX);
      if (s) put({t: as, text: s});
    }

    const mods = e => (e.altKey ? 1 : 0) | (e.ctrlKey ? 2 : 0) | (e.metaKey ? 4 : 0) | (e.shiftKey ? 8 : 0);
    const within = (v, max) => Math.max(0, Math.min(max, v));
    // Where on the picture, in its own pixels: the canvas keeps its shape inside its box. null: beside the picture.
    function where(e, clamp) {
      const canvas = canvasNow();
      if (!canvas) return null;
      const r = canvas.getBoundingClientRect(), scale = Math.min(r.width / canvas.width, r.height / canvas.height);
      if (!scale) return null;
      const x = (e.clientX - r.left - (r.width - canvas.width * scale) / 2) / scale;
      const y = (e.clientY - r.top - (r.height - canvas.height * scale) / 2) / scale;
      if (!clamp && (x < 0 || y < 0 || x >= canvas.width || y >= canvas.height)) return null;
      return {x: within(x, canvas.width - 1), y: within(y, canvas.height - 1), scale};
    }
    const button_ = e => ['left', 'middle', 'right'][e.button];
    function press(at, name, count, mod) { held = name; last = at; put({t: 'down', x: at.x, y: at.y, button: name, count, mod}); }
    function release(at, mod) { if (!held) return; put({t: 'up', x: at.x, y: at.y, button: held, mod}); held = ''; }
    const wheel = (at, dx, dy, mod) => put({t: 'wheel', x: at.x, y: at.y, dx: Math.max(-5000, Math.min(5000, dx)), dy: Math.max(-5000, Math.min(5000, dy)), mod});

    function pointers() {
      pic.addEventListener('mousedown', e => {
        const at = hands() && button_(e) && where(e);
        if (!at) return;
        e.preventDefault();
        field.focus({preventScroll: true});
        closeList(); spot = e.clientX - screen.getBoundingClientRect().left;
        press({x: at.x, y: at.y}, button_(e), Math.max(1, Math.min(3, e.detail || 1)), mods(e));
      });
      pic.addEventListener('mouseup', e => { const at = hands() && where(e, true); if (at) { e.preventDefault(); release({x: at.x, y: at.y}, mods(e)); } });
      pic.addEventListener('mouseleave', e => { if (hands() && held) release(last, mods(e)); });
      pic.addEventListener('mousemove', e => { const at = hands() && where(e, !!held); if (at) { if (held) last = {x: at.x, y: at.y}; put({t: 'move', x: at.x, y: at.y, mod: mods(e)}); } });
      pic.addEventListener('contextmenu', e => { if (hands()) e.preventDefault(); });
      pic.addEventListener('wheel', e => {
        const at = hands() && where(e);
        if (!at) return;
        e.preventDefault();
        const unit = e.deltaMode === 1 ? 40 : 1;
        wheel({x: at.x, y: at.y}, e.deltaX * unit, e.deltaY * unit, mods(e));
      }, {passive: false});
      // a finger: a tap clicks, a drag scrolls. preventDefault keeps the browser from making mouse events of it
      pic.addEventListener('pointerdown', e => {
        const at = e.pointerType === 'touch' && hands() && where(e);
        if (!at) return;
        e.preventDefault();
        touched = {x: e.clientX, y: e.clientY, at: {x: at.x, y: at.y}, px: e.clientX - screen.getBoundingClientRect().left, moved: false};
      });
      pic.addEventListener('pointermove', e => {
        if (!touched || e.pointerType !== 'touch') return;
        const dx = touched.x - e.clientX, dy = touched.y - e.clientY;
        if (!touched.moved && Math.abs(dx) + Math.abs(dy) < DRAG) return;
        const at = where(e, true);
        if (!at) return;
        touched.moved = true; touched.x = e.clientX; touched.y = e.clientY;
        wheel(touched.at, dx / at.scale, dy / at.scale, 0);
      });
      pic.addEventListener('pointerup', e => {
        if (!touched || e.pointerType !== 'touch') return;
        const t = touched;
        touched = null;
        if (t.moved) return;
        closeList(); spot = t.px;
        press(t.at, 'left', 1, 0); release(t.at, 0);
      });
      pic.addEventListener('pointercancel', () => { touched = null; });
    }

    /* The person's pages, each named by its site, and the drop-down list of the page (it is not in the picture). */
    function pages(d) {
      if (d.closed) { note.textContent = 'The site showed a pop-up box. It was closed.'; return; }
      if (typeof d.shown === 'string') { coming = d.shown; return; }
      if (d.tabs) {
        const now = String(d.front || '');
        if (now !== listed) {  // another page: nothing goes to it before its picture is drawn
          unasked = !!listed && now !== chosen;
          listed = now; front = ''; chosen = ''; coming = '';
          queue = []; held = '';
          closeList();
        }
        tabs.replaceChildren(...d.tabs.map(t => {
          // the site from the address, in an element of its own: a title cannot pass for it
          const item = make('li', ''), b = make('button', 'bview-tab');
          b.append(make('span', 'bview-tab-site', t.site || 'No web address'));
          if (t.title) b.append(make('span', 'bview-tab-title', t.title));
          b.type = 'button'; b.setAttribute('aria-current', String(t.id === listed));
          b.addEventListener('click', () => { if (t.id !== listed) { chosen = t.id; one({t: 'tab', id: t.id}); } field.focus({preventScroll: true}); });
          item.append(b);
          return item;
        }));
        show();
        return;
      }
      if (!d.pick) { closeList(); return; }
      picked = d.pick.id;
      let group = '';
      const rows = [];
      (d.pick.options || []).forEach((opt, i) => {
        if (opt.group && opt.group !== group) rows.push(make('div', 'menu-title meta', opt.group));
        group = opt.group;
        const b = button(opt.label || ' ', 'ghost menu-item', () => choose(i));
        b.setAttribute('role', 'option'); b.setAttribute('aria-selected', String(i === d.pick.selected)); b.disabled = !!opt.off;
        rows.push(b);
      });
      list.replaceChildren(...rows);
      list.style.left = within(spot, Math.max(0, screen.clientWidth - 260)) + 'px';
      list.hidden = false;
      const now = list.querySelector('[aria-selected=true]') || list.querySelector('button');
      if (now) now.focus();
    }
    function closeList() { list.hidden = true; list.replaceChildren(); picked = 0; }
    function choose(i) {
      const id = picked;
      closeList();
      if (id) one({t: 'pick', id, index: i});
      field.focus({preventScroll: true});
    }
    list.addEventListener('keydown', e => {
      const rows = [...list.children].filter(c => c.tagName === 'BUTTON' && !c.disabled);
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); choose(-1); return; }
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
      e.preventDefault(); e.stopPropagation();
      const at = rows.indexOf(e.target), next_ = rows[within(at + (e.key === 'ArrowDown' ? 1 : -1), rows.length - 1)];
      if (next_) next_.focus();
    });
    if (o.pictures) pointers();

    /* --- keys --- */
    const driving = () => mode === 'control' && phase === 'live' && (rfb || !!o.pictures);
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
      // a Mac: keys typed on the picture. The buttons, the tabs and the list keep their own
      if (!o.pictures || !(e.target === field || pic.contains(e.target))) return;
      e.stopImmediatePropagation();  // none of them is a shortcut of the dashboard
      if (e.isComposing) return;
      const letter = String(e.key).toLowerCase();
      if (NAMED.includes(e.key)) { e.preventDefault(); key(e.key, mods(e)); }
      else if ((e.ctrlKey || e.metaKey) && !e.altKey && ['a', 'z', 'y'].includes(letter)) { e.preventDefault(); key(letter === 'z' && e.shiftKey ? 'y' : letter, mods(e)); }
    }, true);
    el.addEventListener('paste', e => {
      if (o.pictures) {
        if (!driving()) return;
        e.preventDefault();
        write(e.clipboardData ? e.clipboardData.getData('text') : '', 'paste');
        return;
      }
      if (!driving() || e.target === field) return;
      e.preventDefault();
      for (const k of HELD) rfb.sendKey(k, null, false);  // Ctrl or Cmd went to the site before
      type(e.clipboardData ? e.clipboardData.getData('text') : '');
    });
    let had = '';
    const clear = () => { field.value = had = '\u00a0'.repeat(20); };  // something for Backspace to take away
    field.addEventListener('focus', clear);
    field.addEventListener('compositionend', () => { if (o.pictures) clear(); });
    field.addEventListener('input', e => {
      if (!driving()) return;
      const {back, text: came} = typed(had, field.value);
      if (o.pictures) {
        for (let i = 0; i < back; i += 1) key('Backspace', 0);
        came.split(/(\n|\t)/).forEach(part => { if (part === '\n') key('Enter', 0); else if (part === '\t') key('Tab', 0); else write(part, 'text'); });
        had = field.value;
        if (!(e && e.isComposing)) clear();  // what was typed does not stay in the page
        return;
      }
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
