/* ORCH-3027 login drafts: the small script every page of this draft shares. Static: nothing is sent anywhere. */
(() => {
  'use strict';
  const q = new URLSearchParams(location.search);
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const state = q.get('state') || '', door = q.get('door') || 'password';
  const has = (list, v) => String(list || '').split(' ').includes(v);

  // States of one page (?state=wrong|wait|down|back) and the way in the Settings page shows (?door=).
  $$('[data-show]').forEach(e => { e.hidden = !has(e.dataset.show, state); });
  $$('[data-hide]').forEach(e => { e.hidden = has(e.dataset.hide, state); });
  $$('[data-disable]').forEach(e => { e.disabled = has(e.dataset.disable, state); });
  if (state === 'wrong') $$('[data-code]').forEach(e => e.setAttribute('aria-invalid', 'true'));
  const showDoor = d => $$('[data-door]').forEach(e => { e.hidden = !has(e.dataset.door, d); });
  showDoor(door);
  $$('input[name=how]').forEach(r => { r.checked = r.value === door; });

  // Steps: one at a time (data-flow), or all in one list with the open one marked (data-flow="list").
  const flow = $('[data-flow]');
  const go = name => {
    if (!flow) return;
    const steps = $$('[data-step]', flow), now = steps.find(s => s.dataset.step === name);
    if (!now) return;
    const list = flow.dataset.flow === 'list', at = steps.indexOf(now);
    steps.forEach((s, i) => {
      const twin = s !== now && (s.dataset.alt || now.dataset.alt === s.dataset.step);
      s.dataset.s = s === now ? 'now' : twin ? 'off' : i < at ? 'done' : 'next';
      if (!list) s.hidden = s !== now;
    });
    $$('[data-only]').forEach(e => { e.hidden = e.dataset.only !== name; });
    const first = $('input:not([disabled])', now);
    if (first && q.get('step') !== name) first.focus({preventScroll: true});
  };
  if (flow) {
    const steps = $$('[data-step]', flow);
    go(q.get('step') && steps.some(s => s.dataset.step === q.get('step')) ? q.get('step') : steps[0].dataset.step);
  }

  // Changing people asks for a fresh code once (step-up), then does what was asked.
  let fresh = false, pending = null;
  const act = el => {
    const [kind, arg] = String(el.dataset.act || '').split(/:(.*)/);
    if (kind === 'show') { const t = $(arg); if (t) { t.hidden = false; t.scrollIntoView({block: 'nearest'}); } }
    if (kind === 'remove') { const t = el.closest(arg) || $(arg); if (t) t.remove(); }
    if (kind === 'open') $('#' + arg).showModal();
    if (kind === 'door') { const r = $('input[name=how]:checked'); if (r) showDoor(r.value); }
  };

  document.addEventListener('submit', e => {
    const f = e.target;
    if (f.matches('[data-stepup-form]')) { fresh = true; const p = pending; pending = null; setTimeout(() => p && act(p), 0); return; }
    if (f.method === 'dialog') { if (f.dataset.act) act(f); return; }
    e.preventDefault();
    if (f.dataset.pickFrom) pick($(f.dataset.pickFrom).value);
    if (f.dataset.typedFrom) { const v = $(f.dataset.typedFrom).value; $$('[data-typed]').forEach(e => { e.textContent = v; }); }
    if (f.dataset.go) go(f.dataset.go); else if (f.dataset.href) location.href = f.dataset.href;
  });
  const pick = name => {
    $$('[data-who]').forEach(e => { e.textContent = name; });
    $$('[data-who-initial]').forEach(e => { e.textContent = name.slice(0, 1).toUpperCase(); });
  };
  document.addEventListener('click', e => {
    const b = e.target.closest('button,a');
    if (!b) return;
    if (b.dataset.close !== undefined) { b.closest('dialog').close(); return; }
    if (b.dataset.copy !== undefined) { const t = b.textContent; b.textContent = b.dataset.copy || 'Copied'; setTimeout(() => { b.textContent = t; }, 1600); return; }
    if (b.dataset.nav) { location.href = b.dataset.nav; return; }
    if (b.dataset.open) { $('#' + b.dataset.open).showModal(); return; }
    if (b.dataset.pick) pick(b.dataset.pick);
    if (b.tagName === 'BUTTON' && b.type === 'submit' && b.form) {
      if (b.dataset.stepup !== undefined && b.form && b.form.method === 'dialog') {   // Save in a dialog that needs a fresh code
        e.preventDefault(); b.closest('dialog').close();
        if (fresh) act(b); else { pending = b; $('#stepup').showModal(); }
      }
      return;
    }
    if (b.dataset.confirm !== undefined) b.closest('dialog').close();
    if (b.dataset.stepup !== undefined) { if (fresh) act(b); else { pending = b; $('#stepup').showModal(); } return; }
    if (b.dataset.act) { act(b); return; }
    if (b.dataset.go) go(b.dataset.go);
  });

  // The authenticator QR is a real code drawn by the master kit (qr.js).
  $$('[data-qr]').forEach(e => { if (window.OrchQR) e.replaceWith(window.OrchQR.svg(e.dataset.qr, {label: e.dataset.qrLabel})); });
})();
