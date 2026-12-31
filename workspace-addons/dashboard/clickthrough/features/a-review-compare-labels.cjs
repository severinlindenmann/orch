// Review, a before-and-after card: the Before / After / Both switch and the Before and After labels cover nothing. At
// phone width the switch is 44 px high and lay on the panes, and a label lay on the last line of a text.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Review: the before and after switch and labels cover no text',
  covers: ['page:review'],
  async run({ page, open, orch, orchAsPerson, python, until, must, shot, workspace }) {
    const tid = python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', 'Compare walk: note on the door').trim();
    try {
      fs.writeFileSync(path.join(workspace, 'compare-old.txt'), 'Dear customer, we are closed.\n');
      fs.writeFileSync(path.join(workspace, 'compare-new.txt'), 'Dear customer, we are closed until 3 January. Thank you.\n');
      orch('ask', tid, 'Use the new words?', '--draft', 'Note on the door', '--before', 'compare-old.txt', '--after', 'compare-new.txt', '--then', 'I print it');
      await open('#home');
      await until(s => (s.review?.cards || []).some(c => c.id === `core:q:${tid}:q1`), 'the card waits for an answer');
      const card = page.locator(`.swipe-card[data-item="core:q:${tid}:q1"]`);
      for (const width of [390, 1280]) {
        await page.setViewportSize({ width, height: 844 });
        await open('#home');
        await open('#review?card=' + encodeURIComponent(`core:q:${tid}:q1`));
        await card.locator('.swipe-compare').waitFor();
        for (const view of ['Before', 'After', 'Both']) {
          await card.locator('.swipe-cmp-ctl').getByRole('button', { name: view, exact: true }).click();
          const covered = await card.evaluate(c => {
            const box = e => e.getBoundingClientRect(), hit = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
            const panes = [...c.querySelectorAll('.cmp-pane')].filter(p => p.getClientRects().length), out = [];
            for (const pane of panes) {
              if (hit(box(c.querySelector('.swipe-cmp-ctl')), box(pane))) out.push('the switch lies on a pane');
              const label = pane.querySelector('.cmp-tag'), words = document.createTreeWalker(pane, NodeFilter.SHOW_TEXT);
              for (let n = words.nextNode(); n; n = words.nextNode()) {
                if (label.contains(n) || !n.data.trim()) continue;
                const r = document.createRange(); r.selectNodeContents(n);
                if ([...r.getClientRects()].some(q => hit(q, box(label)))) out.push(`the ${label.textContent} label lies on "${n.data.trim()}"`);
              }
            }
            return { panes: panes.length, out };
          });
          must(covered.panes === (view === 'Both' ? 2 : 1), `${view} at ${width} shows ${covered.panes} panes`);
          must(!covered.out.length, `${view} at ${width}: ${covered.out.join('; ')}`);
        }
      }
      await shot('both', card);
    } finally { orchAsPerson('ticket', 'status', tid, 'dropped'); }
  },
};
