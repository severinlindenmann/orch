/* Local, opt-in motion. No polling, network, or animation on reload. */
(() => {
  const reduce = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  // What is already on the page starts its entry again once the mark is gone: it is ended at once, or the phone's sheet
  // slides in anew under the finger and the first tap after a reload is lost. A spinner has no end and goes on.
  const resume = () => {
    const root = document.documentElement;
    if (root.dataset.refresh === undefined) return;
    delete root.dataset.refresh;
    for (const a of document.getAnimations?.() || []) try { a.finish(); } catch { /* it never ends */ }
  };
  if (performance.getEntriesByType('navigation')[0]?.type === 'reload') document.documentElement.dataset.refresh = '';
  // capture: the mark goes before the page's own handlers run, so the very click that opens something after a reload moves too (W-039)
  ['pointerdown','keydown'].forEach(type => document.addEventListener(type, resume, {once:true, capture:true}));
  const overlayState = new WeakMap();
  const loading = new WeakMap();
  const api = window.orch = {
    enter(el) {
      if (!el || reduce()) return;
      el.classList.remove('page-enter'); void el.offsetWidth;
      const rows = [...el.querySelectorAll('[data-row]:not(.needs-in)')].slice(0,8);
      rows.forEach((row,i) => {row.dataset.stagger='';row.style.setProperty('--row-delay',`${i*20}ms`);});
      el.classList.add('page-enter');
      setTimeout(() => {el.classList.remove('page-enter');rows.forEach(row=>delete row.dataset.stagger);}, 340);
    },
    live: false,
    /* A "needs you" row that arrives while the page is open gets one soft fade. Never on load, reload or
       refresh, and taking the class away again ends the animation, it does not start another one. */
    needsIn(row) {
      if (!row || !api.live || reduce() || document.documentElement.dataset.refresh !== undefined) return false;
      row.classList.add('needs-in');
      row.addEventListener('animationend', () => row.classList.remove('needs-in'), {once:true});
      return true;
    },
    toast(text, kind='info') {
      let host = document.querySelector('.toasts');
      if (!host) {host=document.createElement('div');host.className='toasts';host.setAttribute('role','group');host.setAttribute('aria-label','Notifications');document.body.append(host);}
      host.replaceChildren();const item=document.createElement('div');item.className=`toast ${kind==='error'?'error':''}`;item.dataset.state='opening';item.setAttribute('role',kind==='error'?'alert':'status');
      const mark=document.createElement('span');mark.innerHTML=window.icon?.(kind==='ok'?'check':kind==='error'?'stop':'note',16)||'';
      const copy=document.createElement('span');copy.className='grow';copy.textContent=text;
      const close=document.createElement('button');close.className='btn ghost icon sm';close.setAttribute('aria-label','Dismiss notification');close.innerHTML=window.icon?.('x',16)||'×';
      let timer,remaining=4000,started=0,hovered=false,focused=false;
      const dismiss=()=>{if(item.dataset.state==='closing')return;clearTimeout(timer);item.dataset.state='closing';setTimeout(()=>item.remove(),reduce()?0:200);};
      const pause=()=>{clearTimeout(timer);if(started){remaining-=Date.now()-started;started=0;}};
      const start=()=>{if(kind!=='error'&&!hovered&&!focused){clearTimeout(timer);started=Date.now();timer=setTimeout(dismiss,Math.max(0,remaining));}};
      close.onclick=dismiss;item.append(mark,copy,close);
      host.append(item);start();
      item.onmouseenter=()=>{hovered=true;pause();};item.onmouseleave=()=>{hovered=false;start();};
      item.onfocusin=()=>{focused=true;pause();};item.onfocusout=()=>{focused=false;start();};
      return item;
    },
    async skeleton(el, ms=900) {
      if(loading.has(el)) return;
      const token={shown:false};loading.set(el,token);el.setAttribute('aria-busy','true');
      const timer=setTimeout(()=>{
        token.shown=true;token.at=performance.now();
        const bounds=el.getBoundingClientRect();
        const cover=document.createElement('div');cover.className='skeleton-cover';cover.setAttribute('aria-hidden','true');cover.inert=true;
        /* Measure the real text/icon blocks; keep the actual layout in place. */
        el.querySelectorAll('h1,h2,h3,p,svg,.btn,.chip').forEach(node=>{
          const box=node.getBoundingClientRect();if(!box.width||!box.height)return;
          const block=document.createElement('span');block.className='skeleton';
          Object.assign(block.style,{position:'absolute',left:`${box.left-bounds.left}px`,top:`${box.top-bounds.top}px`,width:`${box.width}px`,height:`${box.height}px`});cover.append(block);
        });
        el.classList.add('skeleton-region');el.append(cover);token.cover=cover;
      },120);
      await wait(ms);clearTimeout(timer);
      if(token.shown) await wait(Math.max(0,300-(performance.now()-token.at)));
      token.cover?.remove();el.classList.remove('skeleton-region');el.removeAttribute('aria-busy');loading.delete(el);
    },
    open(dialog) {
      if(typeof dialog==='string') dialog=document.querySelector(dialog);
      if(!dialog || dialog.open) return;
      overlayState.set(dialog,{trigger:document.activeElement});
      dialog.dataset.state='opening';dialog.showModal();
      dialog.oncancel=e=>{e.preventDefault();api.close(dialog);};
    },
    /* Settles once the dialog is really closed and focus is back. With overlay.js (dashboard, add-ons, gallery) its one
       lifecycle does the fade, the close and the focus (ORCH-2060); the portals without it fade here first. */
    close(dialog) {
      if(typeof dialog==='string') dialog=document.querySelector(dialog);
      if(dialog && window.UI?.overlay?.close) return window.UI.overlay.close(dialog);
      return (async () => {
        if(!dialog?.open || dialog.dataset.state==='closing') return;
        const exit=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--dur-exit'));
        dialog.dataset.state='closing';await wait(reduce()?0:Number.isFinite(exit)?exit:120);dialog.close();delete dialog.dataset.state;
        overlayState.get(dialog)?.trigger?.focus();
      })();
    },
    reduce,
    /* A thing grows or moves from where it was (`from`, a DOMRect) to where it is now: transform and opacity only,
       --dur-slow with --ease-move (draft D's zoom, pin and split). `scale:false` only slides. Still with reduced
       motion, on a refresh and when nothing moved; never blocks input (the element is already in its new place). */
    flip(el, from, o={}) {
      if (!el || !from || !el.animate || reduce() || document.documentElement.dataset.refresh !== undefined) return null;
      el.getAnimations?.().forEach(a => { if (a.id === 'orch-flip') a.cancel(); });
      const to = el.getBoundingClientRect();
      if (!to.width || !to.height || !from.width || !from.height) return null;
      // a move still running (a second pin, a quick close): the caller measured `from` with it, so it stops here first
      const dx = from.left - to.left, dy = from.top - to.top, sx = from.width / to.width, sy = from.height / to.height;
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1 && Math.abs(sx - 1) < .01 && Math.abs(sy - 1) < .01) return null;
      const cs = getComputedStyle(document.documentElement);
      const move = `translate(${dx}px,${dy}px)` + (o.scale === false ? '' : ` scale(${sx},${sy})`);
      const a = el.animate([{transformOrigin:'0 0', transform:move, opacity:o.fade ?? (o.scale === false ? 1 : .6)}, {transformOrigin:'0 0', transform:'none', opacity:1}],
        {duration:parseFloat(cs.getPropertyValue('--dur-slow')) || 240, easing:cs.getPropertyValue('--ease-move').trim() || 'ease-out'});
      a.id = 'orch-flip';
      return a;
    },
    /* Rects of the elements under `root` matching `sel`, by the value of `attr`: what flip() needs from before a repaint. */
    rects(root, sel, attr) {
      const out = new Map();
      root?.querySelectorAll(sel).forEach(el => { const k = el.getAttribute(attr), r = el.getBoundingClientRect(); if (k && r.width && r.height && !out.has(k)) out.set(k, r); });
      return out;
    },
    /* Something a person opens (W-039, owner 28 Nov: "add some animation when open something"): it slides into its
       final place from `x`/`y` px away (default 8 px from below) and fades in, --ease-enter. `panel:true` is a side
       panel (--dur-slow, 240 ms), else --dur-base (150 ms). The element is in its place already, so nothing else moves
       and input is never blocked. Still with reduced motion and on a refresh. Close with leave(el, rect, host, {x, y})
       and the same numbers: it goes back the way it came. */
    reveal(el, o={}) {
      if (!el || !el.animate || reduce() || document.documentElement.dataset.refresh !== undefined) return null;
      el.getAnimations?.().forEach(a => { if (a.id === 'orch-reveal') a.cancel(); });
      const cs = getComputedStyle(document.documentElement), x = o.x ?? 0, y = o.y ?? 8;
      const a = el.animate([{opacity:0, transform:`translate(${x}px,${y}px)`}, {opacity:1, transform:'none'}],
        {duration:parseFloat(cs.getPropertyValue(o.panel ? '--dur-slow' : '--dur-base')) || (o.panel ? 240 : 150), easing:cs.getPropertyValue('--ease-enter').trim() || 'ease-out'});
      a.id = 'orch-reveal';
      return a;
    },
    /* A thing that was just taken out of the page leaves: it stays where it was for --dur-exit, fades and drops 8 px
       (or moves `o.x`/`o.y` px: the way a reveal() brought it in) with --ease-exit, then goes (ids and data-key removed;
       kept in `host`, the body by default, so its styles stay). Inert and hidden from screen readers meanwhile; gone at once with reduced motion. */
    leave(el, rect, host=document.body, o={}) {
      if (!el || !rect || !rect.width || !el.animate || reduce() || document.documentElement.dataset.refresh !== undefined) return null;
      const cs = getComputedStyle(document.documentElement);
      // only a picture of what was there: no ids or data-key left, so nothing finds it as the real thing
      for (const x of [el, ...el.querySelectorAll('[id], [data-key]')]) { x.removeAttribute('id'); x.removeAttribute('data-key'); }
      el.inert = true; el.setAttribute('aria-hidden', 'true'); el.dataset.leaving = '';
      Object.assign(el.style, {position:'fixed', left:rect.left + 'px', top:rect.top + 'px', width:rect.width + 'px', height:rect.height + 'px',
        margin:'0', zIndex:'90', pointerEvents:'none', animation:'none'});
      host.append(el);
      const a = el.animate([{opacity:1, transform:'none'}, {opacity:0, transform:`translate(${o.x ?? 0}px,${o.y ?? 8}px)`}],
        {duration:parseFloat(cs.getPropertyValue('--dur-exit')) || 120, easing:cs.getPropertyValue('--ease-exit').trim() || 'ease-in', fill:'forwards'});
      const done = () => el.remove();
      a.onfinish = done; a.oncancel = done;
      return a;
    },
    /* Tabs glide (ORCH-4506, owner picked draft A): the line under the picked tab slides to the new one while the old
       page leaves and the new one comes from the side of the tab order, 24 px. Three steps around a repaint that keeps
       the tabs' own nodes: const was = orch.tabsFrom(tabs, panel, oldTab); ...repaint and scroll...; orch.tabsGlide(was, tabs,
       panel, host). The old page is only a picture in `host` (inert, no ids), under the tabs; the new one is in its
       place already, so nothing waits. Reduced motion and a refresh: at once. The line is .tabs.glide's ::after. */
    tabsFrom(tabs, panel, tab) {
      if (!tabs || !tab || !panel || !tab.animate || reduce() || document.documentElement.dataset.refresh !== undefined) return null;
      const all = [...tabs.querySelectorAll('[role=tab]')];
      document.querySelectorAll('.tab-picture').forEach(x => x.remove());  // a fast second switch
      panel.getAnimations?.().forEach(a => { if (a.id === 'orch-tabs') a.cancel(); });
      const pic = panel.cloneNode(true);
      pic.querySelectorAll('iframe,video,audio,script').forEach(x => x.remove());
      for (const x of [pic, ...pic.querySelectorAll('[id],[data-key],[name]')]) for (const n of ['id', 'data-key', 'name']) x.removeAttribute(n);
      pic.removeAttribute('role'); pic.inert = true; pic.setAttribute('aria-hidden', 'true'); pic.classList.add('tab-picture');
      return {pic, rect:panel.getBoundingClientRect(), at:all.indexOf(tab), x:tab.offsetLeft, w:tab.offsetWidth};
    },
    tabsGlide(was, tabs, panel, host) {
      const tab = tabs?.querySelector('[aria-selected=true]');
      if (!was || !tab || !panel || !host) return;
      const cs = getComputedStyle(document.documentElement), ms = n => parseFloat(cs.getPropertyValue(n)) || 0, ease = n => cs.getPropertyValue(n).trim() || 'ease-out';
      const dir = Math.sign([...tabs.querySelectorAll('[role=tab]')].indexOf(tab) - was.at) || 1;
      const go = (el, frames, o) => { const a = el.animate(frames, o); a.id = 'orch-tabs'; return a; };
      go(tab, [{transform:`translateX(${was.x - tab.offsetLeft}px) scaleX(${was.w / Math.max(1, tab.offsetWidth)})`}, {transform:'none'}],
        {duration:ms('--dur-slow'), easing:ease('--ease-move'), pseudoElement:'::after'});
      host.dataset.gliding = '';
      const box = host.getBoundingClientRect(), pic = was.pic;
      Object.assign(pic.style, {left:was.rect.left - box.left - host.clientLeft + 'px', top:was.rect.top - box.top - host.clientTop + 'px', width:was.rect.width + 'px', height:was.rect.height + 'px'});
      host.append(pic);
      const out = go(pic, [{opacity:1, transform:'none'}, {opacity:0, transform:`translateX(${-24 * dir}px)`}], {duration:ms('--dur-fast'), easing:ease('--ease-enter'), fill:'forwards'});
      out.onfinish = out.oncancel = () => pic.remove();
      const come = go(panel, [{opacity:0, transform:`translateX(${24 * dir}px)`}, {opacity:1, transform:'none'}], {duration:ms('--dur-base'), delay:50, easing:ease('--ease-enter'), fill:'backwards'});
      come.onfinish = () => { delete host.dataset.gliding; };
    },
    async resolve(row, focusTarget) {
      row.style.setProperty('--row-height',`${row.getBoundingClientRect().height}px`);row.classList.add('row-out');focusTarget?.focus();await wait(reduce()?0:160);row.remove();
    }
  };
  window.addEventListener('load',()=>setTimeout(()=>{api.live=true;},0));
  document.addEventListener('DOMContentLoaded',()=>{
    const nav=performance.getEntriesByType('navigation')[0];
    if(nav?.type!=='reload' && document.referrer && new URL(document.referrer).pathname!==location.pathname) api.enter(document.querySelector('main'));
    document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=window.icon(el.dataset.icon,16));
    document.querySelectorAll('[data-open]').forEach(button=>button.addEventListener('click',()=>api.open(button.dataset.open)));
    document.querySelectorAll('[data-close]').forEach(button=>button.addEventListener('click',()=>api.close(button.closest('dialog'))));
    // A plain switch (a mockup) flips on click. One the page already flips itself (a dashboard switch whose own click
    // handler redraws it) is left alone: it flips only when nothing changed it during this click (ORCH-4465).
    document.querySelectorAll('[role=switch]').forEach(button=>{
      let was=null;
      button.addEventListener('click',()=>{was=button.getAttribute('aria-checked');},true);
      button.addEventListener('click',()=>{if(button.getAttribute('aria-checked')===was)button.setAttribute('aria-checked',was!=='true');});
    });
  });
})();
