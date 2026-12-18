/* Draft B, "By kind": one list, every row says what it is; the buttons above show one kind only. */
(function () {
  'use strict';
  var h = D4.h, TAB = document.body.dataset.tab, chips = document.getElementById('d4-chips'), pick = 'All';

  D4.page({
    draft: 'b', tab: TAB,
    filter: function (x) { return pick === 'All' || x.kind === pick; },
    before: function (api) {
      var found = api.found();
      chips.replaceChildren();
      ['All'].concat(api.kinds).forEach(function (k) {
        var n = k === 'All' ? found.length : found.filter(function (x) { return x.kind === k; }).length;
        chips.append(h('button', { type: 'button', class: 'btn', 'aria-pressed': String(pick === k), 'data-kind': k,
          onclick: function () { pick = k; api.draw(); api.refocus('[data-kind="' + k + '"]'); } }, [k, h('span', { class: 'seg-count', text: n })]));
      });
    },
    render: function (out, list, api) {
      out.append(h('section', { class: 'plan-group', 'aria-label': pick === 'All' ? (TAB === 'files' ? 'Files' : 'Links') : pick }, [
        D4.head(api, { tag: true }),
        h('div', { role: 'list' }, list.map(function (x) { return D4.row(x, api, { tag: true }); }))
      ]));
    }
  });
})();
