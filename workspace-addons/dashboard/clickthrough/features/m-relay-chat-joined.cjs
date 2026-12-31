// A group another workspace leads (ORCH-6634), with the stand-in relay (server.py; the workspace "Kitchen" leads it):
// this workspace was invited and wrote two lines. Its page shows them as "You", in their place between Kitchen's
// lines, with its own words (Kitchen's note about them carries other words, which must never show).
const fs = require('node:fs');
const path = require('node:path');

const SEED = `
import sys
from pathlib import Path
from orch import chat_groups as cg
from orch import relay, tickets
root, host, gid = Path(sys.argv[1]), "ws_kitchen001", "grp_t_kitch1"
me = relay._cfg(root)["workspace"]
members = [{"ws": host, "name": "Kitchen"}, {"ws": me, "name": "Studio"}]
def got(seq, text, **more):
    oid = more.get("origin", {}).get("id")
    m = {"schema": "orch.msg/1", "id": cg.fanout_id(host, oid, me) if oid else relay.new_id(), "from": host, "to": me,
         "type": "text", "created_at": tickets.now(), "ticket": "t_kitch1",
         "body": {"text": text, "by": host, "via": "helper",
                  "group": {"id": gid, "host": host, "title": "Menu for Friday", "members": members, "seq": seq}, **more}}
    with cg._state(root) as st:
        cg._member_receive(root, st, m)
def mine(seq, text):
    mid = cg.say_member(root, host, gid, text)["id"]
    if seq:
        got(seq, "other words", by=me, own_seq=True, update={"kind": "note"},
            origin={"id": mid, "from": me, "at": tickets.now()})
got(1, "Kitchen added Studio", group_event={"kind": "member_added", "at": tickets.now(), "ws": me, "name": "Studio", "from_seq": 1})
got(2, "How many guests come on Friday?")
mine(3, "Twelve, and two of them eat no meat")
got(4, "Good. We cook a second dish without meat.")
mine(None, "Thank you, that fits")
`;

module.exports = {
  name: 'Relay: my own lines in a group another workspace leads',
  covers: ['page:chat'],
  async run({ page, open, reload, must, orchAsPerson, python, workspace, standins, until, addonOff, shot }) {
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    await open('#home');
    python(SEED, workspace);
    await until(s => (s.groups?.joined || []).some(g => g.title === 'Menu for Friday' && g.log.filter(x => x.mine).length === 2), 'the group with both own lines');
    const pick = async () => {  // at 390 the page opens on a chat and "‹ Chat" shows the list
      const back = page.getByRole('button', { name: '‹ Chat' }).first();
      if (await back.isVisible().catch(() => false)) await back.click();
      await page.locator('[data-chat-action="select"]').filter({ hasText: 'Menu for Friday' }).first().click();
    };
    await open('#chat');
    await pick();
    const check = async () => {
      await page.locator('.chat-message', { hasText: 'Thank you, that fits' }).first().waitFor({ timeout: 20000 });
      const own = page.locator('.chat-message.chat-out');
      must(await own.count() === 2, 'not both own lines stand on our side: ' + await own.count());
      must(/\bYou\b/.test(await own.first().innerText()), 'the own line does not say You');
      const all = (await page.locator('.chat-message').allInnerTexts()).join('\n');
      const at = ['How many guests', 'Twelve, and two', 'We cook a second dish', 'Thank you, that fits'].map(x => all.indexOf(x));
      must(at.every((n, i) => n >= 0 && (!i || n > at[i - 1])), 'the lines are not in their order:\n' + all);
      must(!/other words/.test(all), "Kitchen's words show as ours:\n" + all);
    };
    await check();
    await shot('own-lines');
    await reload();
    await pick();
    await check();
    await addonOff('relay');
  },
};
