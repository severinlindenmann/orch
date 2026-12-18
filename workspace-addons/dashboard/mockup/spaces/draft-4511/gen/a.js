/* Draft A, "Table": one flat table; every column head sorts it (sort by Ticket to see a ticket's things together). */
(function () {
  'use strict';
  var h = D4.h, TAB = document.body.dataset.tab, FILES = TAB === 'files';

  function head(api) {
    var tr = h('tr');
    api.cols.forEach(function (c) {
      var th = h('th', { scope: 'col', class: 'd4-c-' + c.key });
      th.append(api.headButton(c, th));
      tr.append(th);
    });
    tr.append(h('th', { scope: 'col', class: 'd4-c-act' }, h('span', { class: 'sr-only', text: FILES ? 'Download' : 'Copy link' })));
    return h('thead', null, tr);
  }
  function row(x) {
    return h('tr', null, [
      h('td', { class: 'd4-c-name' }, h('div', { class: 'd4-name' }, FILES ? [D4.fileIcon(x), D4.fileName(x)] : [D4.linkIcon(x), D4.linkMain(x)])),
      h('td', { class: 'd4-c-ticket' }, D4.ticketCell(x)),
      FILES ? h('td', { class: 'd4-c-size meta', text: D4.sizeText(x.bytes) }) : null,
      h('td', { class: 'd4-c-added' }, D4.when(x)),
      h('td', { class: 'd4-c-act' }, FILES ? D4.download(x) : D4.copy(x))
    ]);
  }

  D4.page({
    draft: 'a', tab: TAB,
    render: function (out, list, api) {
      out.append(h('div', { class: 'table-wrap' }, h('table', { class: 'data-table d4-table', 'data-tab': TAB }, [head(api), h('tbody', null, list.map(row))])));
    }
  });
})();
