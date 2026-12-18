/* ORCH-4397 drafts: a preview only. Nothing is saved or sent. */
(() => {
  const say = text => { const el = document.getElementById('announcement'); if (el) el.textContent = text; };
  const word = (acc, win) => acc + ' ' + (win === 'Fable' ? 'Fable' : win === 'Week' ? 'week' : '5 hours');

  // the bar: used now, and the line where it stops
  function paint(meter, stop) {
    const used = Number(meter.style.getPropertyValue('--used'));
    meter.style.setProperty('--stop', stop == null ? 100 : stop);
    meter.classList.toggle('is-none', stop == null);
    meter.classList.toggle('is-at', stop != null && used >= stop);
    meter.classList.toggle('is-near', stop != null && used < stop && used >= stop - 2);
  }

  // A and C: a percent field per window, saved right away
  document.querySelectorAll('[data-stop-input]').forEach(input => {
    input.addEventListener('input', () => {
      let v = input.value.trim() === '' ? null : Math.round(Number(input.value));
      if (v != null && !(v >= 1 && v <= 100)) { input.setAttribute('aria-invalid', 'true'); return; }
      input.removeAttribute('aria-invalid');
      const box = input.closest('.d97-row, td');
      const meter = box && box.querySelector('[data-meter]');
      if (meter) paint(meter, v);
      const line = word(input.dataset.acc, input.dataset.win) + (v == null ? ': no stop.' : ': stop at ' + v + '%.') + ' Saved.';
      const saved = document.querySelector('[data-saved]');
      if (saved) saved.textContent = line;
      say(line);
    });
  });

  // D: saved when the field is left, a small Saved beside it
  document.querySelectorAll('[data-stop-blur]').forEach(input => {
    const row = input.closest('.d97-row');
    const chip = row.querySelector('[data-saved-chip]');
    input.addEventListener('input', () => { chip.hidden = true; input.removeAttribute('aria-invalid'); });
    input.addEventListener('change', () => {
      const v = input.value.trim() === '' ? null : Math.round(Number(input.value));
      if (v != null && !(v >= 1 && v <= 100)) { input.setAttribute('aria-invalid', 'true'); return; }
      if (v != null) input.value = v;
      paint(row.querySelector('[data-meter]'), v);
      row.querySelector('[data-past]').hidden = !(v != null && Number(row.dataset.used) > v);
      chip.hidden = false;
      say(word(input.dataset.acc, input.dataset.win) + (v == null ? ': no stop.' : ': stop at ' + v + '%.') + ' Saved.');
    });
  });

  // B: click the bar, one Save
  const bar = document.querySelector('[data-save-bar]');
  const rows = [...document.querySelectorAll('.d97-brow')];
  const show = v => v === '' ? 'none' : v + '%';
  const label = v => v === '' ? 'No stop' : 'Stop at ' + v + '%';
  function setRow(row, v) {
    row.dataset.now = v;
    paint(row.querySelector('[data-meter]'), v === '' ? null : Number(v));
    row.querySelector('[data-stop-val]').textContent = label(v);
    row.querySelector('[data-stop-clear]').hidden = v === '';
    row.classList.toggle('is-changed', v !== row.dataset.was);
    const range = row.querySelector('[data-stop-range]');
    if (v !== '') range.value = v;
    range.setAttribute('aria-valuetext', v === '' ? 'No stop' : 'Stop at ' + v + ' percent');
  }
  function drawBar() {
    if (!bar) return;
    const changed = rows.filter(r => r.dataset.now !== r.dataset.was);
    bar.hidden = !changed.length;
    bar.querySelector('.bulk-count').textContent = changed.length === 1 ? '1 change' : changed.length + ' changes';
    bar.querySelector('.usage-blist').textContent = changed.map(r => word(r.dataset.acc, r.dataset.win) + ' stop ' + show(r.dataset.was) + ' → ' + show(r.dataset.now)).join('; ');
  }
  rows.forEach(row => {
    row.dataset.now = row.dataset.was;
    const range = row.querySelector('[data-stop-range]');
    const pick = () => { setRow(row, String(range.value)); drawBar(); };
    range.addEventListener('input', pick);
    range.addEventListener('click', pick);   // a click on the place of a stop that is not set yet
    row.querySelector('[data-stop-clear]').addEventListener('click', () => { setRow(row, ''); drawBar(); range.focus(); });
    setRow(row, row.dataset.was);
  });
  if (bar) {
    bar.querySelector('[data-bar-discard]').addEventListener('click', () => { rows.forEach(r => setRow(r, r.dataset.was)); drawBar(); say('Changes discarded.'); });
    bar.querySelector('[data-bar-save]').addEventListener('click', () => { rows.forEach(r => { r.dataset.was = r.dataset.now; r.classList.remove('is-changed'); }); drawBar(); say('Saved.'); });
  }

  // a day with no helper starts
  if (new URLSearchParams(location.search).get('empty') === '1') {
    document.querySelectorAll('[data-starts]').forEach(el => { el.hidden = true; });
    document.querySelectorAll('[data-empty]').forEach(el => { el.hidden = false; });
    const link = document.querySelector('[data-empty-link]');
    if (link) { link.setAttribute('aria-current', 'page'); link.href = location.pathname.split('/').pop(); link.textContent = 'Back to the demo day'; }
  }
})();
