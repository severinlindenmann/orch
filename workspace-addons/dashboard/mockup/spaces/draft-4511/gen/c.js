/* Draft C, "Timeline": newest first under day headings; any other order is a plain list with no headings. */
(function () {
  'use strict';
  var h = D4.h, TAB = document.body.dataset.tab;

  D4.page({
    draft: 'c', tab: TAB,
    render: function (out, list, api) {
      var card = h('section', { class: 'plan-group d4-tl', 'aria-label': TAB === 'files' ? 'Files' : 'Links' }, D4.head(api)), rows, last;
      list.forEach(function (x) {
        var day = api.newestFirst ? D4.bucket(x.when) : '';
        if (!rows || day !== last) {
          if (day) card.append(h('h3', { class: 'rlog-day', text: day }));
          rows = h('div', { role: 'list' }); card.append(rows); last = day;
        }
        rows.append(D4.row(x, api, { time: api.newestFirst ? D4.timeInDay(x.when) : null }));
      });
      out.append(card);
    }
  });
})();
