/* Sheets page mockup: answers the page's /api/* calls from data.js (window.SHEETS_DATA) in the browser, so the
   mockup runs the product's own sheets.js (workspace-addons/sheets/src/orch_sheets/web/sheets.js) and cannot drift
   from it. ?state=empty shows a workspace with no sheets; ?state=skipped adds files of the sheets folder the page does not
   show (ORCH-3872); ?state=empty-skipped both. Typing into a cell changes it here (no formulas are
   worked out again: that is the engine's job in the product). */
(() => {
  'use strict';
  const D = window.SHEETS_DATA, params = new URLSearchParams(location.search);
  const shift = Math.round(Date.now() / 1000) - D.base;
  const moved = c => ({...c, at: c.at + shift});
  const state = params.get('state') || '';
  const empty = state.startsWith('empty');
  // files a person put in the sheets folder that the page does not open (store.skipped in the product)
  const skipped = state.endsWith('skipped') ? [
    {path: 'sheets/Budget 2025.xls', why: 'only .xlsx files open here: save as .xlsx in Excel'},
    {path: 'sheets/bank-export.csv', why: 'only .xlsx files open here: save as .xlsx in Excel'},
    {path: 'sheets/Team budget.xlsx', why: 'a link to a file elsewhere: put the file itself in the sheets folder'},
  ] : [];
  // one line for one write of several cells (ORCH-3872)
  const bulk = {at: D.base - 60, sheet: 'travel-budget-south-america', by: 'agent:claude', ticket: 'DM1-14', what: 'cells', tab: 0,
    ref: 'E6:H6', count: 4, text: 'changed 4 cells in E6:H6', who: {kind: 'helper', name: 'Helper'}, title: 'Travel budget South America'};
  const overview = () => empty
    ? {sheets: [], skipped, count: 0, shared: 0, changes_today: 0, changes_today_helper: 0, recent: [], workspace: D.overview.workspace}
    : {...D.overview, skipped, sheets: D.overview.sheets.map(s => ({...s, changed: s.changed + shift})), recent: [bulk, ...D.overview.recent].map(moved)};
  const sheet = (id, tab) => {
    const d = D.sheets[id + ':' + tab] || D.sheets[id + ':0'];
    const changes = id === bulk.sheet ? [bulk, ...d.changes] : d.changes;
    return d ? {...d, changed: d.changed + shift, changes: changes.map(moved)} : null;
  };
  const colIndex = ref => { const m = /^([A-Z]+)(\d+)$/.exec(ref); let c = 0; for (const ch of m[1]) c = c * 26 + ch.charCodeAt(0) - 64; return [+m[2], c]; };
  const act = body => {
    const a = JSON.parse(body || '{}');
    if (a.op === 'new') return {result: {id: 'packing-list', title: 'Packing list'}};
    const d = D.sheets[a.args.sheet + ':' + (a.args.tab || 0)];
    const [r, c] = colIndex(a.args.ref);
    while (d.rows.length < r) d.rows.push(new Array(d.cols.length).fill(null));
    const row = d.rows[r - 1]; while (row.length < c) row.push(null);
    const old = row[c - 1] ? (row[c - 1].f || row[c - 1].v) : '';
    row[c - 1] = a.args.text === '' ? null : {v: a.args.text, n: /^-?[\d.,]+$/.test(a.args.text)};
    d.rev += 1;
    d.changes.unshift({at: D.base, sheet: a.args.sheet, by: 'human:dashboard', what: 'cell', tab: a.args.tab, ref: a.args.ref, old, new: a.args.text, rev: d.rev, who: {kind: 'you', name: 'You'}});
    return {result: {rev: d.rev, changed: true}};
  };
  const answer = (u, body) => {
    const p = new URLSearchParams(u.search);
    if (u.pathname === '/api/overview') return overview();
    if (u.pathname === '/api/sheet') return sheet(p.get('s'), +(p.get('tab') || 0));
    if (u.pathname === '/api/act') return act(body);
    return null;
  };
  const real = window.fetch.bind(window);
  window.fetch = async (input, opts) => {
    const u = new URL(String(input), location.href);
    if (!u.pathname.startsWith('/api/')) return real(input, opts);
    const data = answer(u, opts && opts.body);
    await new Promise(r => setTimeout(r, 30));
    return data == null ? new Response('not found', {status: 404}) : new Response(JSON.stringify(data), {status: 200, headers: {'Content-Type': 'application/json'}});
  };
})();
