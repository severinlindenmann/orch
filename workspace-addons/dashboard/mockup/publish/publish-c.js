'use strict';
// The Publish list as the owner picked it (ORCH-3484, draft C): drawn by the product's own blocks.js from stand-in
// rows, so the mockup shows the real groups, search, fold, sort, row menu and pushpin. Pin, unpin and Stop sharing
// change only this preview; the other row actions say they are not available in this demo.
(function () {
  const host = document.getElementById('publish-c');
  if (!host || typeof OrchBlocks === 'undefined') return;
  const DAY = 86400000, now = Date.now();
  const at = d => new Date(now + d * DAY).toISOString().replace(/\.\d+Z$/, 'Z');
  const NOTES = ['“Results for the partner meeting”', 'No note', '“Print version”', '“For Anna to check before Friday”', '“Draft for the club newsletter”'];
  const TICKETS = ['MAR-12 Partner survey', 'SAL-4 Price list 2027', '', 'OPS-31 Supplier contracts', ''];
  const NAMES = ['survey-results.html', 'price-list-2027.pdf', 'menu-week-49.pdf', 'supplier-terms.docx', 'team-photo.jpg',
    'q4-report.xlsx', 'workshop-agenda.pdf', 'onboarding-guide.pdf', 'logo-pack.zip', 'event-budget.xlsx',
    'press-kit.zip', 'floor-plan.png', 'minutes-2026-11-30.md', 'invoice-1043.pdf', 'travel-policy.pdf', 'menu-week-48.pdf'];
  const rows = NAMES.map((name, i) => ({
    kind: 'file', id: 'f_demo' + String(i).padStart(4, '0'), name, note: NOTES[i % 5], ticket: TICKETS[i % 5],
    shared: -[0.2, 1, 2, 3, 5, 6, 9, 12, 15, 20, 24, 30, 33, 40, 44, 50][i],
    ends: [6, 0.6, null, 1.5, 20, null, 2.5, 13, null, 30, 7, null, 5, 60, null, 90][i], pinned: i === 5 ? 1 : i === 9 ? 2 : 0, preview: i % 3 !== 1,
  })).concat([
    {kind: 'app', id: 'rust-test', name: 'rust-test', what: 'Sleeping · Docker app', shared: -0.3, ends: null, open: 'Anyone with the link', pinned: 3},
    {kind: 'app', id: 'lunch-poll', name: 'lunch-poll', what: 'Running · Static app', shared: -4, ends: null, who: 'People on your private network'},
    {kind: 'app', id: 'room-booking', name: 'room-booking', what: 'Running · Python app', shared: -18, ends: 2, who: 'People with the app password'},
  ]);
  const endWord = d => d == null ? 'Kept' : d < 1 ? 'Ends today' : d < 2 ? 'Ends tomorrow' : 'Ends in ' + Math.round(d) + ' days';
  const day = d => new Date(now + d * DAY).toLocaleDateString('en-GB', {weekday: 'short', day: 'numeric', month: 'short'});
  function item(r) {
    const key = r.kind === 'file' ? {id: r.id} : {name: r.id}, op = r.kind === 'file' ? 'link' : 'app';
    const soon = r.ends != null && r.ends < 2;
    const chips = (r.open ? [{label: r.open, tone: 'warn'}] : []).concat(soon ? [{label: endWord(r.ends), tone: 'warn'}] : []);
    const pin = {label: r.pinned ? 'Unpin' : 'Pin', action: {op: op + (r.pinned ? '.unpin' : '.pin'), args: key}};
    const sub = r.kind === 'file' ? r.note + (r.ticket ? ' · ' + r.ticket : '') : r.what + ' · Published ' + day(r.shared) + (r.who ? ' · ' + r.who : '');
    return {
      title: r.name, subtitle: sub, meta: soon ? [] : [endWord(r.ends)], tag: r.kind, icon: r.kind === 'file' ? 'file' : 'globe',
      when: {at: at(r.shared), ends: r.ends == null ? null : at(r.ends)}, ...(chips.length ? {chips} : {}),
      detail: r.kind === 'file'
        ? [{label: 'Note', value: r.note}, ...(r.ticket ? [{label: 'Ticket', value: r.ticket}] : []), {label: 'Shared', value: day(r.shared)}, {label: 'End', value: r.ends == null ? 'Kept until you delete it' : endWord(r.ends)}, ...(r.preview ? [{label: 'Preview in chats', value: 'On'}] : [])]
        : [{label: 'Kind', value: r.what.split(' · ')[1]}, {label: 'Published', value: day(r.shared)}, {label: 'State', value: r.what.split(' · ')[0]}, {label: 'Who can open it', value: r.open || r.who}, {label: 'End', value: r.ends == null ? 'Kept until you delete it' : endWord(r.ends)}],
      actions: r.kind === 'file'
        ? [{label: 'Copy link', action: {op: 'link.copy', args: key}}, {label: 'Extend', action: {op: 'link.extend', args: key}}, pin, ...(r.preview ? [{label: 'Remove preview', action: {op: 'link.unpreview', args: key}}] : []), {label: 'Stop sharing', tone: 'bad', action: {op: 'link.stop', args: key}}]
        : [...(/^(Running|Sleeping)/.test(r.what) ? [{label: 'Open', action: {op: 'app.open', args: key}}] : []), {label: 'Copy link', action: {op: 'app.copy', args: key}}, {label: 'Settings', action: {op: 'app.settings', args: key}}, pin],
    };
  }
  function view() {
    const left = rows.slice(), take = test => { const out = left.filter(test); out.forEach(r => left.splice(left.indexOf(r), 1)); return out; };
    const pinned = take(r => r.pinned).sort((a, b) => a.pinned - b.pinned), soon = take(r => r.ends != null && r.ends < 3).sort((a, b) => a.ends - b.ends);
    const week = take(r => r.shared > -7).sort((a, b) => b.shared - a.shared), rest = left.sort((a, b) => b.shared - a.shared);
    const list = (title, rs, fold, extra) => ({type: 'list', title, compact: true, menu: true, count: rs.length, items: rs.map(item), ...(rs.length > fold + 1 ? {fold} : {}), ...extra});
    return [
      list('Pinned', pinned, 6, pinned.length ? {} : {empty: {title: 'Nothing pinned yet', text: 'Pin what you open often and it stays here'}}),
      ...(soon.length ? [list('Ending soon', soon, 6, {meta: 'in the next 3 days'})] : []),
      ...(week.length ? [list('Shared this week', week, 6)] : []),
      ...(rest.length ? [list('Everything else', rest, 0, {sort: true})] : []),
    ];
  }
  const FIND = {placeholder: 'Find by name, note or ticket', filters: [{label: 'Files', tag: 'file'}, {label: 'Apps', tag: 'app'}]};
  const info = text => { document.getElementById('info-message').textContent = text; document.getElementById('dialog-info').showModal(); };
  let stopping = null, order = 3;   // a new pin goes last, as in the product
  window.publishStop = () => { const i = rows.findIndex(r => r.id === stopping); if (i >= 0) rows.splice(i, 1); draw(); };
  function bind(root) {
    root.querySelectorAll('[data-native]').forEach(b => {
      const n = b.dataset.native, id = b.dataset.linkId || b.dataset.appName;
      b.onclick = () => {
        if (/-(pin|unpin)$/.test(n)) { const r = rows.find(x => x.id === id); if (r) r.pinned = /-pin$/.test(n) ? ++order : 0; draw(); return; }
        if (n === 'link-stop') { stopping = id; document.getElementById('dialog-stop').showModal(); return; }
        if (n === 'link-extend') { document.getElementById('title-extend').textContent = 'Extend ' + (rows.find(x => x.id === id)?.name || 'link'); document.getElementById('dialog-extend').showModal(); return; }
        if (n === 'app-settings') { document.getElementById('dialog-app').showModal(); return; }
        if (n === 'link-unpreview') { const r = rows.find(x => x.id === id); if (r) r.preview = false; draw(); return; }
        info({'link-copy': 'The share address is not available in this demo, so no link was copied.', 'app-copy': "The app's private link is not available in this demo, so no link was copied.",
          'link-open': 'The shared page is not available in this demo.', 'app-open': 'Opening the app is not available in this demo.'}[n] || 'Not available in this demo.');
      };
    });
  }
  function draw() { host.replaceChildren(OrchBlocks.render(view(), {links: true, find: FIND, bind})); bind(host); }
  draw();
})();
