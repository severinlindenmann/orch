/* Look draft (ORCH-4536 c2): the live view of the whole shared browser, Watch or Control, in the ticket. Only the
   master's parts (.bview*, .segmented, .btn, .spinner). ?v=a: Control fills the window; ?v=b: it stays in the ticket.
   ?state=connecting | watching | asks | controlling | other | waits | stopped | mac. Click Watch and Control to try. */
(() => {
  const make = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const q = new URLSearchParams(location.search), variant = q.get('v') === 'b' ? 'b' : 'a';

  /* The whole screen of the browser: its tabs, its address bar and the page. */
  function draw(c, blank) {
    c.width = 1280; c.height = 800;
    const g = c.getContext('2d'), css = getComputedStyle(document.documentElement), t = n => css.getPropertyValue(n).trim();
    const box = (col, ...r) => { g.fillStyle = col; g.fillRect(...r); }, say = (s, x, y, f, col) => { g.fillStyle = col || t('--ink'); g.font = f + ' sans-serif'; g.fillText(s, x, y); };
    box(t('--paper'), 0, 0, 1280, 800);
    if (blank) return;
    box(t('--border-strong'), 0, 0, 1280, 44); box(t('--paper'), 12, 8, 270, 36); box(t('--paper'), 0, 44, 1280, 48);
    say('Sign in · Office Partners', 28, 32, '17px'); say('Delivery times', 312, 32, '17px', t('--paper')); say('+', 470, 32, '22px', t('--paper'));
    say('‹   ›   ⟳', 20, 75, '20px'); g.strokeStyle = t('--border-strong'); g.strokeRect(120, 52, 1130, 32); say('office-partners.example/sign-in', 136, 75, '18px');
    box(t('--border-strong'), 0, 92, 1280, 1);
    say('Sign in', 440, 240, '600 40px'); say('Email', 440, 300, '19px'); g.strokeRect(440, 312, 400, 48); say('Password', 440, 400, '19px'); g.strokeRect(440, 412, 400, 48);
    g.strokeRect(440, 490, 28, 28); say('I am not a robot', 484, 512, '19px'); box(t('--ink'), 440, 550, 400, 52); say('Sign in', 608, 583, '600 19px', t('--paper'));
  }

  const STATES = {
    connecting: {say: 'Connecting to the browser…', spin: true, dim: true, pick: 'watch', off: true},
    watching: {say: 'You are watching. Nothing you press reaches the browser.', pick: 'watch'},
    asks: {say: 'Waiting for you', pick: 'watch', kind: 'needs', lead: 'The helper needs you.', line: 'Please sign in to the partner site.', acts: [['Take control', 'primary', 'controlling']]},
    controlling: {say: 'You are in control', pick: 'control', kind: 'person', lead: 'You are in control.', line: 'Helpers wait. What you type goes to the site, not to orch.', acts: [['Give back', 'primary', 'watching'], ['Stop browser', 'ghost', 'stopped']]},
    other: {say: 'You are watching', pick: 'watch', kind: 'other', lead: 'You have control on another page.', line: 'Helpers wait.', acts: [['Control here', 'outline', 'controlling']]},
    waits: {say: 'You are watching', pick: 'watch', kind: 'paused', lead: 'The helpers still wait.', line: 'The page that had control was closed.', acts: [['Give back', 'primary', 'watching'], ['Control again', 'outline', 'controlling']]},
    stopped: {end: 'The browser is stopped. It starts again when a helper needs it.'},
    mac: {end: 'On a Mac the browser is a window on that computer. Watch and Control of the whole browser work on Linux.'},
  };

  const host = document.querySelector('[data-mk-view]');
  function show(name) {
    const s = STATES[name] || STATES.watching, el = make('section', 'bview');
    el.setAttribute('aria-label', 'The shared browser');
    el.dataset.state = s.end ? 'ended' : s.dim ? 'connecting' : 'live';
    if (name === 'controlling') { el.dataset.control = 'person'; if (variant === 'a') el.dataset.full = 'true'; }
    const bar = make('div', 'bview-bar'), line = make('span', 'bview-say meta', s.end || s.say);
    line.setAttribute('role', 'status');
    if (s.end) line.classList.add('wrap');
    if (s.spin) { const sp = make('span', 'spinner'); sp.setAttribute('aria-hidden', 'true'); line.prepend(sp, ' '); }
    bar.append(line);
    if (s.pick) {
      const seg = make('div', 'segmented');
      seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', 'Watch or control');
      for (const [id, words, to] of [['watch', 'Watch', 'watching'], ['control', 'Control', 'controlling']]) {
        const b = make('button', 'btn sm', words);
        b.type = 'button'; b.setAttribute('aria-pressed', String(s.pick === id)); b.disabled = !!s.off;
        b.addEventListener('click', () => show(to));
        seg.append(b);
      }
      bar.append(seg);
    }
    if (!s.end && name !== 'controlling') { const b = make('button', 'btn ghost sm', 'Hide'); b.type = 'button'; bar.append(b); }
    el.append(bar);
    if (!s.end) {
      const scr = make('div', 'bview-screen'), c = make('canvas', 'bview-canvas');
      c.setAttribute('role', 'img'); c.setAttribute('aria-label', 'Picture of the shared browser'); if (name === 'controlling') c.tabIndex = 0;
      draw(c, s.dim); scr.append(c); el.append(scr);
    }
    if (s.lead) {
      const ctl = make('div', 'bview-ctl'), text = make('div', 'bview-ctl-text'), p = make('p', 'bview-ctl-line'), acts = make('div', 'bview-ctl-acts');
      ctl.dataset.kind = s.kind; p.append(make('b', '', s.lead), ' ' + s.line); text.append(p);
      if (name === 'controlling') text.append(make('p', 'bview-ctl-more meta', 'When you give back, the pages you used close. Your sign-in stays, and helpers can use it.'));
      for (const [words, cls, to] of s.acts) { const b = make('button', 'btn sm ' + cls, words); b.type = 'button'; b.addEventListener('click', () => show(to)); acts.append(b); }
      ctl.append(text, acts); el.append(ctl);
    }
    host.replaceChildren(el);
  }
  show(q.get('state') || 'watching');
})();
