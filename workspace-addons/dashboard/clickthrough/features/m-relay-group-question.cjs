// ORCH-6913: the stand-in workspace "Kitchen" asks this one something in a group (what Factory's "Ask another
// workspace" sends). It stands under Needs you on Home with Answer, which opens the group's page; one line there
// answers it, goes out once, and the question is gone from Home after a reload.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: another workspace asks this one in a group: Answer on Home, one line, sent',
  covers: ['answer', 'page:chat'],
  async run({ open, reload, act, must, text, orch, orchAsPerson, workspace, standins, page, shot, until, seen }) {
    const r = standins.relay, asked = 'What would you change before this ships?', gid = 'grp_t_kitchen' + String(Date.now()).slice(-4);
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    orchAsPerson('relay', 'refresh');
    const inbox = path.join(workspace, '.orch', 'inbox'), mid = 'm_kitchenvue' + String(Date.now()).slice(-6);
    fs.mkdirSync(inbox, { recursive: true });
    fs.writeFileSync(path.join(inbox, mid + '.json'), JSON.stringify({ schema: 'orch.msg/1', id: mid, from: 'ws_kitchen001', to: r.workspace, type: 'question',
      created_at: new Date().toISOString().slice(0, 19) + 'Z', ticket: gid.slice(4), body: { question_id: 'q1', text: asked, options: [], question_kind: 'info', by: 'ws_kitchen001', via: 'helper',
        group: { id: gid, host: 'ws_kitchen001', title: 'Your view: Online booking page · Build', members: [{ ws: 'ws_kitchen001', name: 'Kitchen' }, { ws: r.workspace, name: 'Pilatus' }] } } }));
    await open('#home');
    const got = orch('relay', 'inbox');
    await until(s => (s.tickets || []).some(t => (t.questions || []).some(q => q.kind === 'relay:question' && q.answer == null)), 'the question on a ticket: ' + got.slice(0, 400));
    await until(s => (s.groups?.joined || []).some(g => g.id === gid && g.asks), 'the group with its question');

    const row = page.locator('[data-need-row]').filter({ hasText: asked });
    await row.waitFor({ timeout: 30000 }).catch(async () => { throw new Error('the question is not under Needs you:\n' + (await text()).slice(0, 900)); });
    must(/Kitchen asks · Online booking page(?! ·)/.test(await row.innerText()), 'the row does not say who asks about what: ' + await row.innerText());
    await shot('group-question-home');
    // The page can hold the question before the group: a changed ticket reaches it at once (a quick copy of that ticket
    // only), the group list with the next full build. Until then Answer opens the ticket, and `until` above asks the
    // server, not what the page holds. So wait for the row's link to be the group's (ORCH-7024).
    const answer = row.getByRole('link', { name: 'Answer' }).and(page.locator('[href="#chat/' + gid + '"]'));
    await answer.waitFor({ timeout: 30000 }).catch(() => { throw new Error('Answer on Home does not open the group'); });
    await answer.click();
    const box = page.locator('[data-thread="' + gid + '"]').first();
    await box.waitFor({ timeout: 30000 });
    must(!/You can read here/.test(await text()), 'the page still says it is only for reading');
    await box.fill('A bigger field for the date.');
    await shot('group-question-page');
    await act('answer', () => page.locator('[data-chat-box="' + gid + '"]').getByRole('button', { name: 'Send' }).click());
    await until(s => (s.groups?.joined || []).some(g => g.id === gid && !g.asks), 'the answered question');
    await reload();
    await seen(['A bigger field for the date.', 'You can read here']);
    must(!(await page.locator('[data-chat-box="' + gid + '"]').count()), 'the box is still there after the answer');
    await shot('group-question-answered');
    await open('#home');
    await reload();
    await page.locator('[data-need-row]').filter({ hasText: asked }).waitFor({ state: 'detached', timeout: 20000 }).catch(() => { throw new Error('the question still waits on Home'); });
  },
};
