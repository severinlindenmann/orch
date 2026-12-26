// A Space in a window between phone and desktop (a tablet, half a screen; ORCH-5707). The menu stays beside the
// page, so two chat panes would get about 270 px each: the helper picker shrank to nothing, its arrow lay on the
// Chat button and the close button on the line between the panes. Now the Chat tab shows one pane there and its
// head fits; a laptop still shows two. In the side menu a long Space name ends in "…" inside the menu instead of
// running under the page.
const NAME = 'Sommerlager für die Kinder von Zürich und Winterthur with a long name';

// Runs in the page: the panes of the Chat tab, and for each head whether its parts fit and stay apart.
function panes() {
  const box = e => e.getBoundingClientRect();
  return [...document.querySelectorAll('.space-chat-area .pane')].map(p => {
    const head = p.querySelector('.pane-h'), pick = head.querySelector('.pane-pick'), view = head.querySelector('.segmented');
    const a = pick && box(pick), b = view && box(view), c = pick && box(pick.querySelector('summary .ic:last-child') || pick);
    return { width: Math.round(box(p).width), spills: head.scrollWidth - head.clientWidth, pick: a ? Math.round(a.width) : -1,
      // the picker's arrow ends before the Chat | Terminal switch begins
      over: c && b ? Math.round(c.right - b.left) : 0 };
  });
}

module.exports = {
  name: 'Space at 768 px: one chat pane whose head fits, and a long name stays inside the side menu',
  covers: ['page:space'],
  async run({ page, open, must, orch, until, shot }) {
    const sid = JSON.parse(orch('space', 'new', NAME, '--icon', '🏕', '--json')).space.id;
    const tid = JSON.parse(orch('ticket', 'new', 'Send the camp letter', '--space', sid, '--json')).id;
    // a question of a helper in the Space is a report in the lead helper's chat: its pane head gets Chat | Terminal
    orch('ask', tid, 'Send the camp letter today?', '--option', 'Send today', '--option', 'Wait a week');
    await open('#home');
    await until(s => (s.spaces || []).some(x => x.id === sid), 'the Space');
    const problems = [], size = page.viewportSize();
    // the side menu: the long name is one line that ends in "…" inside the menu, and the menu does not scroll sideways
    const sideMenu = async width => {
      const side = await page.evaluate(id => {
        const menu = document.querySelector('.sidebar'), list = menu.querySelector('.sidebar-scroll') || menu, link = menu.querySelector(`a.nav-sub-item[href*="${id}"]`);
        const label = link.querySelector('.nav-label'), style = getComputedStyle(label);
        return { ends: Math.round(link.getBoundingClientRect().right - menu.getBoundingClientRect().right), spills: list.scrollWidth - list.clientWidth,
          dots: style.textOverflow === 'ellipsis' && style.whiteSpace === 'nowrap' && label.scrollWidth > label.clientWidth };
      }, sid);
      if (side.ends > 0) problems.push(`${width} px: the Space's link in the side menu ends ${side.ends} px outside the menu`);
      if (side.spills > 1) problems.push(`${width} px: the side menu scrolls sideways (${side.spills} px)`);
      if (!side.dots) problems.push(`${width} px: the long Space name does not end in "…" in the side menu`);
    };
    try {
      await page.setViewportSize({ width: 768, height: 1024 });
      await open('#space/' + sid + '/chat');
      await page.locator('.space-chat-area .pane-h .segmented').first().waitFor({ timeout: 30000 });
      await page.waitForTimeout(300);
      const mid = await page.evaluate(panes);
      if (mid.length !== 1) problems.push(`768 px: ${mid.length} panes side by side (one fits), each ${mid.map(p => p.width).join(' and ')} px wide`);
      for (const p of mid) {
        if (p.spills > 1) problems.push(`768 px: a pane head is ${p.spills} px too wide for its pane`);
        if (p.over > 0) problems.push(`768 px: the helper picker's arrow lies ${p.over} px over the Chat button`);
        if (p.pick < 56) problems.push(`768 px: the helper picker is ${p.pick} px wide, too narrow for its picture and arrow`);
      }
      await shot('chat', null, [[768, 1024]]);

      await sideMenu(768);

      // a laptop keeps two panes, and their heads fit
      await page.setViewportSize({ width: 1280, height: 800 });
      await page.waitForTimeout(500);
      const wide = await page.evaluate(panes);
      if (wide.length !== 2) problems.push(`1280 px: ${wide.length} panes, a laptop shows two`);
      for (const p of wide) if (p.spills > 1 || p.over > 0) problems.push(`1280 px: a pane head does not fit (${p.spills} px too wide, arrow ${p.over} px over the switch)`);
      await sideMenu(1280);
    } finally {
      await page.setViewportSize(size);
    }
    must(!problems.length, 'the Space does not fit:\n' + problems.join('\n'));
  },
};
