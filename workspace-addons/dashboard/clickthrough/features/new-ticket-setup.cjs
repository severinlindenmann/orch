// ORCH-6421 (draft R of ORCH-6356): press Create ticket and the ticket sets itself up. The plan comes from a quick call
// of the helper; here the stand-in helper cannot give one, so the click-through writes a real answer through orch's own
// code (choices.fill with the answer below). Then, as a person: the plan with what orch chose, take one thing out and
// Undo, add one under More options, change a guess with a click, open the example on the phone, Wait, a reload
// keeps waiting, Start now starts the helper. A second ticket is left alone: the computer starts it at once, with no
// countdown, but not while something is open. A third one starts with its page gone, as on a locked phone (ORCH-7021).
// Without a plan it starts all the same, and the page says so. That one goes the whole way from Create ticket; the others
// are made in the terminal and opened as this tab's own, so nothing starts them before their plan is there.
const PLAN = {
  title: 'Summer party: three places and a Friday', kind: 'other', clear: true,
  tasks: ['Find three places around Zurich for about 40 people', 'Compare cost, travel and what is included against CHF 3000', 'Set up a page to vote on Fridays', 'Collect the answers and recommend a date and place'],
  done_when: 'Three places are compared and everyone could pick a Friday',
  use: [{ id: 'way.table', how: 'Compares the three places side by side', task: 2, own: false, why: 'Find three places' },
    { id: 'publish.answers', how: 'Everyone picks their Fridays; answers return to this ticket', task: 3, own: true, why: 'ask everyone which Friday suits them' }],
  maybe: [{ id: 'way.versions', how: 'Makes several versions, you pick one' }],
  assumed: ['Friday options run from June to early September', 'The budget covers place, food and drinks'], open: ['Who is invited'],
  picture: { title: 'Summer party', rows: ['Place 1', 'Place 2', 'Place 3'], cols: ['Price', 'Capacity', 'Travel'], ask: 'Which Friday suits you?', options: ['A Friday in June', 'A Friday in July', 'A Friday in August'] },
};
const WISH = 'Summer party for about 40 people, budget 3000 francs. Find three places around Zurich and ask everyone which Friday suits them.';
// The answer the quick call would give, put through orch's own checks and written by orch's own code.
const ANSWER = `
import json, sys
from pathlib import Path
from orch import choices, inbox_suggest, tickets
root, tid, plan = Path.cwd(), sys.argv[1], sys.argv[2]
def again(t):
    choices.begin(t)
    t["choices"]["title_was"] = t["title"]
tickets.apply_op(root, tid, lambda t: (again(t), True)[1], by=tickets.SYSTEM)
inbox_suggest.ask = lambda *a, **k: (plan, 0.001)
print(json.dumps(choices.fill(root, tid)["choices"]))
`;

module.exports = {
  name: 'New ticket: orch sets it up, the person takes out or adds, it starts by itself',
  covers: ['ticket.choices', 'ticket.new', 'run.start', 'page:new'],
  async run({ page, open, reload, act, must, until, python, standins, orch, orchAsPerson, shot, addonOff }) {
    const by = key => page.locator(`[data-key="${key}"]`);
    const p = standins.publish;
    orch('addon', 'add', 'publish', '--yes');
    orch('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
    await open('#home');
    await until(s => (s.addons || []).some(a => a.name === 'publish'), 'Publish turned on and connected');
    const create = async words => {
      await open('#new');
      const form = page.locator('.new-ticket-page');
      await form.getByPlaceholder(/What should the helper do/).fill(words);
      await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click(), { setup: true });
      await page.locator('[data-setup]').waitFor({ timeout: 15000 });
      return page.evaluate(() => document.querySelector('[data-setup]').dataset.setup);
    };
    const seed = async words => {
      const id = JSON.parse(orchAsPerson('ticket', 'new', words, '--note', words, '--choose', '--json')).id;
      await page.evaluate(i => sessionStorage.setItem('orch-ticket-setup', JSON.stringify([i])), id);
      await open('#ticket/' + id);
      await reload();
      await page.locator(`[data-setup="${id}"]`).waitFor({ timeout: 15000 });
      return id;
    };
    const phase = async (want, ms = 20000) => page.waitForFunction(w => w.split('|').includes(document.querySelector('.setup-bar')?.dataset.phase), want, { timeout: ms })
      .catch(async () => { throw new Error(`the bar never said ${want}: ` + await page.locator('.setup-bar').innerText().catch(() => 'no bar')); });
    const started = id => page.evaluate(async i => { const t = ((await (await fetch('/api/state', { cache: 'no-store' })).json()).tickets || []).find(x => x.id === i); return !!(t && (t.started || t.status !== 'open' || (t.sessions || []).length)); }, id);

    // no plan came back: the page says so, the person's words are there, and it starts all the same (ORCH-7021)
    const bare = await create('Order new paper for the printer, budget 30 francs');
    await until(s => (s.tickets || []).some(t => t.id === bare && t.status !== 'open'), 'the ticket without a plan that starts by itself', 30);
    await page.locator('[data-setup]').waitFor({ state: 'detached', timeout: 20000 });
    // the same while the computer has not started it yet: the page says what it knows
    const id = await seed(WISH);
    await phase('writing');
    python('import sys; from pathlib import Path; from orch import choices; choices.fill(Path.cwd(), sys.argv[1])', id);
    await phase('ready');
    must(/No plan came back\. Your helper starts now\./.test(await page.locator('.setup-line').innerText()), 'the page does not say that no plan came back');
    must((await page.locator('[data-setup]').innerText()).includes('budget 3000 francs'), 'the person\'s words are not on the page');
    await shot('no-plan');

    // the plan arrives: title, tasks, what was chosen under its task, the example, and it starts
    const got = JSON.parse(python(ANSWER, id, JSON.stringify(PLAN)));
    must(got.state === 'set', 'orch did not take the answer: ' + JSON.stringify(got));
    must(got.on.some(c => c.id === 'publish.answers' && c.yes), 'the poll is not chosen with its yes: ' + JSON.stringify(got.on));
    await page.locator('.setup-line').filter({ hasText: 'All set. Your helper starts now.' }).waitFor({ timeout: 15000 });
    must(/Nothing goes out before your yes\./.test(await page.locator('.setup-bar').innerText()), 'the bar does not say that nothing goes out');
    await by('pick-way.table').waitFor();
    must(await page.locator('.setup-see .expic').isVisible(), 'the example is not shown');
    await page.keyboard.press('Escape');
    await phase('waiting');
    await shot('plan');
    // the phone: the action bar stands on the tab bar, its buttons can be pressed, and the end of the page is not under it
    const size = page.viewportSize();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(300);
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    const low = await page.evaluate(() => {
      const r = s => document.querySelector(s).getBoundingClientRect(), start = r('[data-key="setup-start"]');
      const top = document.elementFromPoint(start.left + start.width / 2, start.top + start.height / 2);
      return { free: !!top?.closest('[data-key="setup-start"]'), high: start.height, bar: r('.setup-bar').bottom, tabs: r('.tabbar').top, end: r('.setup-see').bottom, barTop: r('.setup-bar').top, wide: document.documentElement.scrollWidth };
    });
    must(low.free && low.bar <= low.tabs + 1, 'on the phone the tab bar covers the buttons: ' + JSON.stringify(low));
    must(low.high >= 44 && low.wide <= 390, 'on the phone a button is small or the page is wider than the screen: ' + JSON.stringify(low));
    must(low.end <= low.barTop, 'on the phone the action bar covers the end of the page: ' + JSON.stringify(low));
    await page.setViewportSize({ width: 320, height: 700 });
    await page.waitForTimeout(300);
    const narrow = await page.evaluate(() => ({ wide: document.documentElement.scrollWidth, out: [...document.querySelectorAll('[data-setup] button')].filter(b => { const r = b.getBoundingClientRect(); return r.width && (r.left < 0 || r.right > 320); }).map(b => b.textContent) }));
    must(narrow.wide <= 320 && !narrow.out.length, 'at 320 px something is cut off: ' + JSON.stringify(narrow));
    await page.setViewportSize({ width: 390, height: 844 });
    await shot('plan-end', page.locator('.setup-see'), [[390, 844], [320, 700]]);
    // the example is cut short on the phone, and opens
    const tall = () => page.evaluate(() => document.querySelector('.setup-pic').getBoundingClientRect().height);
    const small = await tall();
    await by('setup-zoom').click();
    await page.getByRole('button', { name: 'Show it smaller' }).waitFor();
    must(await tall() > small + 40, `Show it bigger does not open the example: ${small} -> ${await tall()}`);
    await by('setup-zoom').click();
    await page.setViewportSize(size);

    // a guess is changed with a click, and what orch does not know is filled in: both are the person's words now
    must(!(await by('setup-zoom').isVisible()), 'Show it bigger stands on a wide page, where the example is whole');
    await by('setup-guess-more').click();
    await page.getByRole('button', { name: 'Change: The budget covers place, food and drinks' }).click();
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Change: The budget covers place, food and drinks' }).click();
    await by('setup-guess-in-' + id).fill('The budget is for the place only');
    await shot('guess', page.locator('.setup-guess-edit'));
    await act('ticket.choices', () => by('setup-guess-save').click());
    await page.getByRole('button', { name: 'Fill in: Who is invited' }).click();
    await by('setup-guess-in-' + id).fill('Colleagues with their families');
    await act('ticket.choices', () => page.keyboard.press('Enter'));
    await page.getByRole('button', { name: 'Change: Colleagues with their families' }).waitFor();
    await until(s => { const c = (s.tickets || []).find(t => t.id === id)?.choices; return c?.said?.map(x => x.text).join() === 'The budget is for the place only,Colleagues with their families' && !c.open.length && c.assumed.length === 1; }, 'both changes on the ticket');
    await shot('said', page.locator('.setup-guess'));
    await by('setup-guess-more').click();

    // take one out, Undo, take it out again: its own task goes and comes back with it
    const tasks = () => page.locator('.setup-task').count();
    must(await tasks() === 4, 'not four tasks: ' + await tasks());
    await act('ticket.choices', () => by('pick-out-publish.answers').click());
    await by('pick-back-publish.answers').waitFor();
    must(await tasks() === 3, 'the task of the poll stayed: ' + await tasks());
    await shot('taken-out');
    await act('ticket.choices', () => by('pick-back-publish.answers').click());
    await by('pick-out-publish.answers').waitFor();
    must(await tasks() === 4, 'Undo did not bring the task back');

    // add one of the ideas, and one from More options
    await act('ticket.choices', () => by('setup-may-way.versions').click());
    await by('pick-way.versions').waitFor();
    await by('pick-more-' + id).click();
    await by('pick-opt-way.second-look').waitFor({ timeout: 15000 });
    await shot('more-options', by('pick-find-' + id));
    // every option's words stand inside its own box and no box lies on another: two columns and the phone, also with
    // long texts and larger text (ORCH-6859: the list's max height squeezed the rows to the smallest button height)
    const spilled = () => page.evaluate(() => {
      // as many options as a workspace with its own skills has, so the list is taller than its max height
      const list = document.querySelector('.chosen-opts');
      while (list.children.length < 24) list.append(list.firstElementChild.cloneNode(true));
      const all = [...document.querySelectorAll('.chosen-opt')].map(b => ({ b, r: b.getBoundingClientRect() }));
      return all.filter(({ b, r }) => [...b.children].some(c => c.getBoundingClientRect().bottom > r.bottom + 1)
        || all.some(o => o.b !== b && o.r.left < r.right - 1 && r.left < o.r.right - 1 && o.r.top < r.bottom - 1 && r.top < o.r.bottom - 1))
        .map(({ b }) => b.querySelector('strong').textContent);
    });
    const fits = async when => { const bad = await spilled(); must(!bad.length, `${when}: words run out of the option boxes: ${bad.join(', ')}`); };
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 844 });
      await fits(`${width} px`);
    }
    await page.evaluate(() => {
      document.documentElement.style.fontSize = '150%';
      for (const b of document.querySelectorAll('.chosen-opt')) {
        b.style.fontSize = '1.5em';
        b.querySelector('.meta').textContent = 'Shared only after your yes. Anyone who has the link can open it and pass it on, until you turn it off again.';
      }
    });
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 844 });
      await fits(`${width} px, long and large text`);
    }
    await page.evaluate(() => { document.documentElement.style.fontSize = ''; });
    await page.setViewportSize(size);
    await reload();
    await phase('waiting');
    await by('pick-more-' + id).click();
    await by('pick-opt-way.second-look').waitFor({ timeout: 15000 });
    await by('pick-find-' + id).fill('second');
    await act('ticket.choices', () => by('pick-opt-way.second-look').click());
    await until(s => (s.tickets || []).some(t => t.id === id && t.choices.on.some(c => c.id === 'way.second-look' && !c.off)), 'the added option on the ticket');
    await by('pick-more-' + id).click();

    // it waits, also after a reload; Start now starts it
    await reload();
    await phase('waiting');
    must(!(await started(id)), 'the ticket started although it waits');
    await act('run.start', () => by('setup-start').click());
    await page.locator('[data-setup]').waitFor({ state: 'detached', timeout: 20000 });
    await until(s => (s.tickets || []).some(t => t.id === id && t.status !== 'open'), 'the started ticket');
    await by('ticket-chosen').waitFor({ timeout: 15000 });
    await shot('started', by('ticket-chosen'));

    // the next one is left alone: the computer starts it, and the page goes on to the ticket by itself
    const second = await seed('Compare three printers for the office in a table');
    await phase('writing');
    python(ANSWER, second, JSON.stringify({ title: 'Compare three printers', tasks: ['Find three printers', 'Compare them in a table'], done_when: 'One is recommended', clear: true,
      use: [{ id: 'way.table', how: 'Compares the printers side by side', task: 2, own: false, why: 'in a table' }], assumed: ['A printer for ten people'] }));
    await phase('ready');
    // while a guess is changed it does not start, then it does
    await page.getByRole('button', { name: 'Change: A printer for ten people' }).click();
    await phase('resting');
    await by('setup-guess-cancel').click();
    await phase('ready');
    await shot('starts-now');
    const begun = Date.now();
    orchAsPerson('ticket', 'choices', second, '--start');  // what the computer runs by itself once a plan came
    await until(s => (s.tickets || []).some(t => t.id === second && t.status !== 'open'), 'the ticket that starts by itself', 30);
    await page.locator('[data-setup]').waitFor({ state: 'detached', timeout: 20000 });
    must(Date.now() - begun < 12000 + 8000, 'the start took longer than the page would wait for it');

    // ORCH-7021: the page is gone (a locked phone): the computer starts the ticket
    const third = await seed('List the birthdays of the team');
    await phase('writing');
    python(ANSWER, third, JSON.stringify({ title: 'Birthdays of the team', tasks: ['List them'], done_when: 'The list is there', clear: true }));
    await phase('ready');
    await page.goto('about:blank');
    must(!JSON.parse(orch('ticket', 'show', third, '--json')).started, 'it started before the computer did it');
    orchAsPerson('ticket', 'choices', third, '--start');
    must(JSON.parse(orch('ticket', 'show', third, '--json')).status !== 'open', 'with the page gone the ticket did not start');
    await open('#home');
    await addonOff('publish');
  },
};
