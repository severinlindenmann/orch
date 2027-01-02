/* The workspace's one browser in the ticket, Watch or Control (ORCH-4536, owner pick A). The master's own part
   (UI.screenView, screenview.js) on a stand-in connection and a drawn picture, so words and looks are the product's.
   ?state=connecting | watching | asks | controlling | list | empty | other | waits | stopped. Watch, Control and Give
   back work. The browser sends the pictures of one page; in control the person's pages, and ?state=list a drop-down
   list of the page. */
(() => {
  const query = new URLSearchParams(location.search);
  const start = query.get('state') || 'watching';

  /* The page alone, as the browser sends it: its frame is not in the picture. */
  function draw(c) {
    c.width = 1280; c.height = 800;
    const g = c.getContext('2d'), css = getComputedStyle(document.documentElement), t = n => css.getPropertyValue(n).trim();
    const box = (col, ...r) => { g.fillStyle = col; g.fillRect(...r); }, say = (s, x, y, f, col) => { g.fillStyle = col || t('--ink'); g.font = f + ' sans-serif'; g.fillText(s, x, y); };
    box(t('--paper'), 0, 0, 1280, 800);
    g.strokeStyle = t('--border-strong');
    say('Sign in', 440, 240, '600 40px'); say('Email', 440, 300, '19px'); g.strokeRect(440, 312, 400, 48); say('Password', 440, 400, '19px'); g.strokeRect(440, 412, 400, 48);
    g.strokeRect(440, 490, 28, 28); say('I am not a robot', 484, 512, '19px'); box(t('--ink'), 440, 550, 400, 52); say('Sign in', 608, 583, '600 19px', t('--paper'));
  }

  const CONTROL = {asks: {state: 'helper', asking: 'Please sign in to the partner site.'}, other: {state: 'person'}, waits: {state: 'paused'}};
  let now = CONTROL[start] || {state: 'helper'}, stopped = start === 'stopped';
  const connect = (mode, move, on) => {
    setTimeout(() => {
      if (stopped) { on.end({why: 'The browser is stopped. It starts again when a helper needs it.'}); return; }
      if (start === 'connecting') return;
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
    }, 0);
    return {send() {}, close() {}, act: async what => { now = {state: 'helper'}; stopped = what === 'stop'; setTimeout(() => on.end({why: ''}), 0); return {ok: true}; }};
  };
  // one picture of the page each time: here the drawn one, as a JPEG
  const picture = () => start === 'empty' ? Promise.resolve(new Uint8Array(0)) : new Promise(done => {
    const c = document.createElement('canvas');
    draw(c);
    c.toBlob(b => b.arrayBuffer().then(a => done(new Uint8Array(a))), 'image/jpeg');
  });
  const view = window.UI.screenView({label: 'The shared browser', onHide() {}, connect});
  document.querySelector('[data-mk-view]').append(view.el);
  if (start === 'controlling' || start === 'list') setTimeout(() => [...view.el.querySelectorAll('.segmented .btn')].pop().click(), 60);
})();
