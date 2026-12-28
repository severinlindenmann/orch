// Review follows every click and every change (ORCH-6431): while a page build takes 60 seconds, 20 cards are answered
// quickly one after another. At every step the list, the numbers and the card on screen fit together, no answered card
// comes back, a second window follows within 2 seconds, and so does an answer given in the terminal. A click on a card
// that was answered elsewhere says so and goes on.
const fs = require('node:fs');
const path = require('node:path');
const N = 20, CLICKS_OVER = 2500;
module.exports = {
  name: 'Review: 20 quick answers during a slow page build; list, numbers, card and a second window fit together',
  covers: ['page:review', 'review.answer'],
  async run({page, base, home, open, python, orch, orchAsPerson, until, must, act, mayRefuse, shot}) {
    const slow = path.join(home, 'slow-build');
    // N questions, two of them on one ticket, and five more for later; made in one go
    const made = JSON.parse(python(`
import json
from pathlib import Path
from orch import tickets
root, out = Path.cwd(), []
for n in range(${N} + 4):
    t = tickets.create(root, f"Errand number {n + 1}", "agent:standin")["id"]
    tickets.ask(root, t, f"Which shop for errand number {n + 1}?", ["Corner shop", "Market"], "Market", "agent:standin")
    if n == 0:  # two questions of one ticket are one folded row in the list
        tickets.ask(root, t, "Who pays at the shop?", ["Lea", "Market"], "Market", "agent:standin")
    out.append(t)
print(json.dumps(out))`).trim().split('\n').pop());
    const idOf = t => 'core:q:' + t + ':q1';
    const quick = [idOf(made[0]), 'core:q:' + made[0] + ':q2', ...made.slice(1, N - 1).map(idOf)], [byHand, second, third, late, fresh] = made.slice(N - 1);
    const other = await page.context().newPage();
    const errors = [];
    other.on('pageerror', e => errors.push(String(e)));
    try { await walk(); } finally {
      fs.rmSync(slow, {force:true});
      await other.close().catch(() => {});
      for (const t of made) { try { orchAsPerson('ticket', 'status', t, 'dropped'); } catch (e) { /* already closed */ } }
    }
    // what a page shows, read in one go
    function look(p) {
      return p.evaluate(() => {
        const m = [...mounts.values()].map(x => x.page).find(x => x?.deck), d = m?.deck, cur = d?.items[d.index];
        const list = reviewListModel(d), rows = list.rows.flatMap(r => r.group ? r.rows : [r]).map(r => r.it.id);
        const badge = document.querySelector('.sidebar a[href="#review"] .count');
        return {card:cur?.id || '', onScreen:document.querySelector('#deck .swipe-card')?.dataset.item || '',
          marked:[...document.querySelectorAll('.review-side [aria-current="true"]')].map(n => n.dataset.reviewRow),
          groupMarked:document.querySelectorAll('.review-side [data-review-group].is-now').length,
          rows, all:d ? d.items.filter(i => !d.answers[i.id]).flatMap(i => i.joint || i.rows || [i]).map(i => i.id) : [],
          total:list.total, head:document.querySelector('.review-side .review-group-count')?.textContent || '',
          tab:Number(document.querySelector('[data-show="deck"] .meta')?.textContent || 0), badge:Number(badge?.textContent || 0),
          tiles:[...document.querySelectorAll('[data-review-tile] .stat-value')].reduce((n, x) => n + Number(x.textContent), 0)};
      });
    }
    function wrong(s, answered) { return [
      s.card !== s.onScreen && 'the deck is at ' + s.card + ' but shows ' + s.onScreen,
      s.card && s.total > 1 && (s.marked.length !== 1 || s.marked[0] !== s.card) && 'marked in the list: ' + JSON.stringify(s.marked) + ', on screen: ' + s.card,
      s.groupMarked && 'a group is marked, not the card',
      s.all.some(id => answered.has(id)) && 'an answered card is still waiting: ' + s.all.filter(id => answered.has(id)),
      s.tab !== s.badge && 'Waiting says ' + s.tab + ', the menu ' + s.badge,
      s.tiles && s.tiles !== s.badge && 'the three numbers say ' + s.tiles + ', the menu ' + s.badge,
      s.total > 1 && s.head !== s.total + ' waiting' && 'the list says ' + s.head + ', not ' + s.total,
    ].filter(Boolean); }
    async function fits(p, answered, where) {
      // the page draws in the next moment after a click; what stays wrong for a second is wrong
      let bad = [];
      for (let i = 0; i < 10; i++) { bad = wrong(await look(p), answered); if (!bad.length) return; await p.waitForTimeout(100); }
      throw new Error(where + ': ' + bad.join('; '));
    }
    async function goneWithin(p, id, ms, what) {
      const t0 = Date.now();
      while ((await look(p)).all.includes(id)) { must(Date.now() - t0 < ms, what); await p.waitForTimeout(50); }
    }
    async function walk() {
      await open('#home');
      await until(s => [...quick, ...made.map(idOf)].every(id => (s.review?.cards || []).some(c => c.id === id)), 'the new cards', 120);
      await open('#review?card=' + encodeURIComponent(quick[0]));
      await other.goto(base + '/#review');
      await other.waitForFunction(() => document.querySelector('#deck .swipe-card'));
      await shot('folded');
      await fits(page, new Set(), 'a card of a folded row is open');
      fs.writeFileSync(slow, '60');
      orch('check', 'add', fresh, 'Write the list');  // starts a build that is slow from here on

      const answered = new Set(), saved = [];
      page.on('response', r => { if (r.url().endsWith('/api/act') && r.ok()) { const b = r.request().postDataJSON(); if (b?.op === 'review.answer') saved.push({id:'core:q:' + b.args.ticket + ':' + b.args.key, at:Date.now()}); } });
      for (let i = 0; i < N; i++) {
        let id = (await look(page)).card;
        must(!answered.has(id), 'an answered card is on screen again: ' + id);
        if (!quick.includes(id)) {  // a card of the sample workspace, or one kept for later: on to the next errand
          id = quick.find(q => !answered.has(q));
          await page.evaluate(x => reviewListJump(x), id);
          await fits(page, answered, 'after a click in the list');
          must((await look(page)).card === id, 'the list did not open ' + id);
        }
        await page.waitForTimeout(360);  // a tap sooner after the last answer is the second half of a double tap: the deck leaves it out
        await page.locator('#deck .swipe-opt', {hasText:'Market'}).first().click();
        const use = page.locator('.swipe-actions button:visible', {hasText:/^Use Market/});
        if ((await look(page)).card === id && await use.count()) await use.first().click();
        await page.waitForFunction(x => { const d = [...mounts.values()].map(m => m.page).find(m => m?.deck)?.deck; return d.items[d.index]?.id !== x; }, id, {timeout:2000}).catch(() => { throw new Error('answer ' + (i + 1) + ' of ' + id + ' did not open the next card'); });
        answered.add(id);
        await fits(page, answered, 'after answer ' + (i + 1));
      }
      // every answer is saved while the build still runs; the other window follows each within 2 seconds
      for (let i = 0; i < 300 && saved.length < N; i++) { await page.waitForTimeout(100); await fits(page, answered, 'while the answers are saved'); }
      must(saved.length === N, 'saved ' + saved.length + ' of ' + N + ' answers');
      for (const s of saved) await goneWithin(other, s.id, Math.max(100, s.at + 2000 - Date.now()), 'the second window still lists ' + s.id + ' 2 seconds after it was saved');
      await fits(other, answered, 'the second window');

      // answers given in the terminal, one after the other, once the clicks are over: each leaves both windows within 2
      // seconds (the second one waited for the whole slow build)
      await page.waitForTimeout(CLICKS_OVER);
      for (const t of [byHand, second, third]) {
        orchAsPerson('answer', t, 'q1', 'Market');
        answered.add(idOf(t));
        await Promise.all([page, other].map((p, i) => goneWithin(p, idOf(t), 2000, 'window ' + (i + 1) + ' did not follow ' + t + ', answered in the terminal, within 2 seconds')));
      }

      // a click on a card answered elsewhere: this window has not heard of it yet
      await page.evaluate(x => reviewListJump(x), idOf(late));
      await page.route('**/api/state*', r => r.fulfill({json:{unchanged:true}}));
      orchAsPerson('answer', late, 'q1', 'Corner shop');
      mayRefuse('review.answer', /already|answered/i);
      await page.locator('#deck .swipe-opt', {hasText:'Market'}).first().click();
      const use = page.locator('.swipe-actions button:visible', {hasText:/^Use Market/});
      if ((await look(page)).card === idOf(late) && await use.count()) await use.first().click();
      answered.add(idOf(late));
      await page.unroute('**/api/state*');
      await page.locator('#ui-toasts', {hasText:/answered/i}).waitFor({timeout:9000});
      await fits(page, answered, 'after a click on a card that was answered elsewhere');

      // the copy misses changes for a while: the page says since when
      await page.locator('[data-key="review-old"]').waitFor({timeout:45000});
      must(!/just now/.test(await page.locator('#updated').innerText()), 'the top bar says just now while the page is old');
      await shot('old-state');
      // the slow build read the files long ago; its copy brings nothing back, and the note goes
      fs.rmSync(slow, {force:true});
      await page.locator('[data-key="review-old"]').waitFor({state:'detached', timeout:60000});
      await fits(page, answered, 'after the slow build');
      await fits(other, answered, 'the second window after the slow build');
      await page.reload();
      await page.waitForFunction(() => document.querySelector('#deck .swipe-card'));
      await fits(page, answered, 'after a reload');
      must(!errors.length, 'the second window had errors: ' + errors.join('; '));
    }
  }
};
