// ORCH-4746 draft: clicks only, nothing is saved.
(() => {
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const say = t => { if (window.UI && UI.toast) UI.toast(t); };
  const show = (tab, keep) => {
    if (!$('#p-work')) return;
    if (tab !== 'work') tab = 'accounts';
    $$('[data-tab]').forEach(b => { const on = b.dataset.tab === tab; b.setAttribute('aria-selected', on); b.tabIndex = on ? 0 : -1; });
    $('#p-work').hidden = tab !== 'work'; $('#p-accounts').hidden = tab === 'work';
    $('.page-heading-actions').hidden = tab === 'work';
    if (!keep) { const u = new URL(location.href); u.searchParams.set('tab', tab); u.hash = ''; history.pushState(null, '', u); }
  };
  const fromUrl = () => show(new URLSearchParams(location.search).get('tab'), true);
  $$('[data-tab]').forEach(b => {
    b.onclick = () => show(b.dataset.tab);
    b.onkeydown = e => { if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { const o = $$('[data-tab]').find(x => x !== b); o.focus(); show(o.dataset.tab); } };
  });
  addEventListener('popstate', fromUrl); fromUrl();
  $$('[data-pick]').forEach(b => b.onclick = () => {
    $$('[data-pick]').forEach(x => x.setAttribute('aria-pressed', x === b));
    $$('[data-list]').forEach(l => { l.hidden = l.dataset.list !== b.dataset.pick; });
  });
  $$('[data-unfold]').forEach(b => b.onclick = () => { const rows = $$('[data-idle]'); rows.forEach(r => { r.hidden = false; }); $('[data-fold]').hidden = true; rows[0].focus(); });
  $$('[data-say]').forEach(b => b.onclick = () => say(b.dataset.say));
  $$('[data-gone]').forEach(b => b.onclick = () => { b.closest('.card-row').hidden = true; say(b.textContent === 'Accept' ? 'Accepted' : 'Dismissed'); });
  $$('[data-flip]').forEach(b => b.onclick = () => { b.setAttribute('aria-checked', b.getAttribute('aria-checked') !== 'true'); say('Saved'); });
  $$('[data-save]').forEach(e => { e.onchange = () => say('Saved'); });
  const d = $('#dz-confirm');
  if (d) {
    $('[data-delete]').onclick = () => { $('#dz-cw').textContent = $('.dz-del select').value + ': what its helpers did, step by step, is deleted for good. The ticket and the counts stay.'; d.showModal(); };
    d.querySelector('[data-no]').onclick = () => d.close();
    d.querySelector('[data-yes]').onclick = () => { d.close(); say('Details deleted'); };
  }
  const on = $('[data-on]');
  if (on) { on.onclick = () => { location.href = 'a-tabs.html?tab=work'; }; $('[data-later]').onclick = () => { $('#moved').hidden = true; say('You can turn on Usage later in Settings › Add-ons'); }; }
})();
