/* The workspace's one browser in the ticket, Watch or Control (ORCH-4536, owner pick A). The master's own part
   (UI.screenView, screenview.js) on a stand-in connection and a drawn picture, so words and looks are the product's.
   ?state=connecting | watching | asks | controlling | other | waits | stopped. Watch, Control and Give back work.
   ?os=mac (ORCH-7003): the browser sends pictures; in control (ORCH-7004) the person's pages, and ?state=list a
   drop-down list of the page. ?os=mac&state=empty: no page is open. */
(() => {
  const query = new URLSearchParams(location.search);
  const start = query.get('state') || 'watching', mac = query.get('os') === 'mac';

  /* The whole screen of the browser: its tabs, its address bar and the page. */
  function draw(c, blank) {
    c.width = 1280; c.height = 800;
    const g = c.getContext('2d'), css = getComputedStyle(document.documentElement), t = n => css.getPropertyValue(n).trim();
    const box = (col, ...r) => { g.fillStyle = col; g.fillRect(...r); }, say = (s, x, y, f, col) => { g.fillStyle = col || t('--ink'); g.font = f + ' sans-serif'; g.fillText(s, x, y); };
    box(t('--paper'), 0, 0, 1280, 800);
    if (blank) return;
    if (!mac) {  // a Mac's picture is the page alone: the browser's frame is not in it
    box(t('--border-strong'), 0, 0, 1280, 44); box(t('--paper'), 12, 8, 270, 36); box(t('--paper'), 0, 44, 1280, 48);
    say('Sign in · Office Partners', 28, 32, '17px'); say('Delivery times', 312, 32, '17px', t('--paper')); say('+', 470, 32, '22px', t('--paper'));
    say('‹   ›   ⟳', 20, 75, '20px'); g.strokeStyle = t('--border-strong'); g.strokeRect(120, 52, 1130, 32); say('office-partners.example/sign-in', 136, 75, '18px');
    box(t('--border-strong'), 0, 92, 1280, 1);
    }
    say('Sign in', 440, 240, '600 40px'); say('Email', 440, 300, '19px'); g.strokeRect(440, 312, 400, 48); say('Password', 440, 400, '19px'); g.strokeRect(440, 412, 400, 48);
    g.strokeRect(440, 490, 28, 28); say('I am not a robot', 484, 512, '19px'); box(t('--ink'), 440, 550, 400, 52); say('Sign in', 608, 583, '600 19px', t('--paper'));
  }

  class RFB {  // the picture: noVNC draws it in the product
    constructor(host, ch) { this.l = {}; ch.onmessage = () => { const c = document.createElement('canvas'); c.className = 'bview-canvas'; c.style.margin = 'auto'; draw(c); host.append(c); this.l.connect(); }; }
    addEventListener(type, fn) { this.l[type] = fn; }
    sendKey() {} focus() {} disconnect() {}
  }
  const CONTROL = {asks: {state: 'helper', asking: 'Please sign in to the partner site.'}, other: {state: 'person'}, waits: {state: 'paused'}};
  let now = CONTROL[start] || {state: 'helper'}, stopped = start === 'stopped';
  const connect = (mode, move, on) => {
    setTimeout(() => {
      if (stopped) { on.end({why: 'The browser is stopped. It starts again when a helper needs it.'}); return; }
      if (start === 'connecting') return;
      if (mac) {
        if (mode === 'control') {
          on.page({tabs: [{id: 'a', site: 'office-partners.example', title: 'Sign in'}, {id: 'b', site: 'office-partners.example', title: 'Delivery times'}], front: 'a'});
          on.page({shown: 'a'});
        }
        picture().then(bytes => {
          on.picture(bytes);
          if (mode !== 'control' && !CONTROL[start]) return;
          on.control({epoch: 1, ...(mode === 'control' ? {state: 'person', mine: true} : now)});
          if (start === 'list' && mode === 'control') setTimeout(() => on.page({pick: {id: 1, selected: 0, options: [{label: 'Switzerland', group: ''}, {label: 'Germany', group: ''}, {label: 'Austria', group: ''}]}}), 300);
        });
        return;
      }
      if (mode === 'control') now = {state: 'helper'};
      on.data(new Uint8Array(1));
      on.control({epoch: 1, ...(mode === 'control' ? {state: 'person', mine: true} : now)});
    }, 0);
    return {send() {}, close() {}, act: async what => { now = {state: 'helper'}; stopped = what === 'stop'; setTimeout(() => on.end({why: ''}), 0); return {ok: true}; }};
  };
  // a Mac sends one picture of the page each time: here the drawn one, as a JPEG
  const picture = () => start === 'empty' ? Promise.resolve(new Uint8Array(0)) : new Promise(done => {
    const c = document.createElement('canvas');
    draw(c);
    c.toBlob(b => b.arrayBuffer().then(a => done(new Uint8Array(a))), 'image/jpeg');
  });
  const view = window.UI.screenView({label: 'The shared browser', onHide() {}, pictures: mac, load: async () => ({RFB}), connect});
  document.querySelector('[data-mk-view]').append(view.el);
  if (start === 'controlling' || start === 'list') setTimeout(() => [...view.el.querySelectorAll('.segmented .btn')].pop().click(), 60);
})();
