// Chat info like approved draft A (ORCH-2538, message-standard.md §4.4, §5.5, §9), with the stand-in relay (server.py;
// the workspace "Kitchen"): a ticket chat with Kitchen in it and a long helper message. The message shows its short
// line, about 12 lines and one Details row; at 1280 Details opens it on the right in place of the chat info, Close
// brings the chat info back. Chat info names Media, links and files, who is in the chat, and who may do what here:
// Kitchen may give tasks here without asking (an Always the person gave), with Take back; no money row (ORCH-3999).
// Take back is the person's own click: Kitchen then asks again, also after a reload. At 390 Details opens in place.
const fs = require('node:fs');
const path = require('node:path');

const LONG = ['## What I checked', '', ...Array.from({ length: 24 }, (_, i) => `- Dealer row ${i + 1} has its price and its order number`), '', 'All rows are fine.'].join('\n');

module.exports = {
  name: 'Chat info: Details on the right, who may do what here, Take back an Always',
  covers: ['contact.take_back', 'page:chat'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, python, workspace, standins, until, addonOff, shot }) {
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    await open('#home');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone'), 'the relay turned on');

    const tid = JSON.parse(orch('ticket', 'new', 'Dealer prices checked', '--json')).id;
    orch('chat', 'reply', LONG, '--ticket', tid, '--summary', 'All 24 dealer rows have a price and an order number.');
    orchAsPerson('relay', 'group', 'add', tid, 'ws_kitchen001');
    // the person once answered Always on one of Kitchen's tasks (a standing allow, as relay.give_allow keeps it)
    python('import sys; from pathlib import Path; from orch import relay\n' +
      'root = Path(sys.argv[1])\n' +
      'relay.edit_allows(root, lambda a: a["given"].append({"token": "ora_clickthrough0000000000", "peer": "ws_kitchen001", "kind": "delegate", ' +
      '"key": None, "mode": "permanent", "message_id": "m_clickthrough0001", "used": True, "created_at": "2026-11-30T08:00:00Z", "by": "human:You"}))', workspace);
    // and said Kitchen's update requests may run without asking (ORCH-3016): the same list shows it (ORCH-3020)
    orchAsPerson('relay', 'always', 'add', 'ws_kitchen001', 'update_orch');
    await until(s => (s.groups?.hosted || []).some(g => g.ticket === tid && (g.members || []).some(m => m.ws === 'ws_kitchen001' && !m.left_at)), 'Kitchen in the ticket chat');

    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#chat/' + tid);
    const chat = page.locator('[data-key="ticket-chat-' + tid + '"]');
    await chat.waitFor({ timeout: 20000 });

    // the long message: its short line, the fold and one Details row
    const msg = chat.locator('[data-chat-short="summary"]').first();
    await msg.waitFor({ timeout: 20000 });
    must(/All 24 dealer rows have a price and an order number\./.test(await msg.locator('.msg-summary').innerText()), 'the short line is not first');
    const more = msg.locator('.msg-fold-more');
    // E2E r12 #23: the row says what it does ("Show the whole message"), not "Details"
    must(/Show the whole message/.test(await more.innerText()) && /min read/.test(await more.innerText()), 'there is no Show the whole message row with its reading time');
    const foldHeight = await msg.locator('.msg-fold').evaluate(n => n.getBoundingClientRect().height);
    must(foldHeight <= 245, 'the fold shows more than about 12 lines: ' + foldHeight + ' px');

    // chat info: media, links and files; who is in it; who may do what here, with Take back; money always asks
    const panel = page.locator('[data-key="ticket-chat-panel"]');
    await panel.waitFor();
    const rights = panel.locator('[data-key="ticket-chat-rights"]');
    await rights.locator('[data-key="right-ws_kitchen001"]').waitFor({ timeout: 20000 });
    const info = await panel.innerText();
    must(/Chat info/.test(info) && /Media, links and files/.test(info), 'chat info has no Media, links and files');
    const may = (await rights.locator('[data-key="right-ws_kitchen001"]').innerText()).replace(/\s+/g, ' ');
    must(/Kitchen may [a-z ]*open new requests[a-z ]* here without asking you/.test(may), 'chat info does not say Kitchen may open new requests without asking:\n' + info);
    must(/Kitchen may [a-z ]*have orch updated[a-z ]* here without asking you/.test(may), 'chat info does not show the Always for update requests:\n' + may);
    must(/given by/.test(may), 'chat info does not say who gave the Always:\n' + may);
    must(!/Spending money/.test(await rights.innerText()), 'chat info still shows the money row');
    must(/Only people in this chat can open what is shared here\./.test(info), 'chat info has no private-link sentence');
    await shot('chat-info', panel);

    // Details at 1280: the whole message on the right, in place of the chat info; Close brings the chat info back
    await more.click();
    const reader = page.locator('[data-key="ticket-chat-reader"]');
    await reader.waitFor();
    must(/Dealer row 24 has its price/.test(await reader.innerText()), 'Details does not show the whole message on the right');
    must(/Shown on the right/.test(await more.innerText()), 'the Details row does not say the message is on the right');
    await shot('details-right', page.locator('.chat-page'));
    await reader.getByRole('button', { name: 'Close' }).click();
    await panel.waitFor();

    // @ in the shared chat: the box says how to ask Kitchen's helper; "@Kitchen" asks it (chat-groups v2 §6)
    must(/Type @Kitchen to ask that workspace's helper\./.test(await chat.innerText()), 'the chat box does not say how to ask Kitchen with @');
    const box = chat.locator('[data-live-msg-text]');
    await box.fill('@Kitchen please check row 3 again');
    await act('group.say', () => chat.locator('[data-key="one-send"]').click());
    const asked = python('import json, sys; from pathlib import Path; from orch import chat_groups as cg\n' +
      'st = cg._load(Path(sys.argv[1]))\n' +
      'print(json.dumps(sorted({ws for g in st["hosted"].values() if g.get("ticket") == sys.argv[2] for a in (g.get("asks") or {}).values() for ws in (a.get("to") or {})})))', workspace, tid).trim();
    must(JSON.parse(asked).includes('ws_kitchen001'), '@Kitchen did not ask Kitchen: ' + asked);

    // Take back: one click, the person's own; Kitchen asks again, also after a reload
    await act('contact.take_back', () => rights.getByRole('button', { name: /Take back/ }).click());
    // Kitchen holds two (new requests, update requests): the page takes them back one after the other and says so
    // once at the end. A reload after the first answer left the second one live (ORCH-2720).
    await page.locator('#ui-toasts .ui-toast').filter({ hasText: 'Taken back.' }).waitFor({ timeout: 20000 });
    await reload();
    await panel.locator('[data-key="right-ws_kitchen001"]').waitFor({ timeout: 20000 });
    must(/Kitchen asks you before it starts something here/.test(await panel.locator('[data-key="ticket-chat-rights"]').innerText()), 'Kitchen still may open new requests after Take back');
    must(!(await panel.getByRole('button', { name: /Take back/ }).count()), 'Take back is still offered after it was taken back');
    const left = python('import json, sys; from pathlib import Path; from orch import relay\n' +
      'print(json.dumps([g.get("taken_back_at") is not None for g in relay.allows(Path(sys.argv[1]))["given"] if g.get("peer") == "ws_kitchen001"]))', workspace);
    must(JSON.parse(left).every(Boolean), 'the Always is not marked taken back in the file');
    const live = python('import json, sys; from pathlib import Path; from orch import grants\n' +
      'print(json.dumps([g.get("action") for g in grants.listing(Path(sys.argv[1]), "ws_kitchen001")]))', workspace);
    must(!JSON.parse(live).length, 'an Always of Kitchen is still live after Take back: ' + live);

    // phone width: Details opens in place, the page does not scroll sideways
    await page.setViewportSize({ width: 390, height: 844 });
    await reload();
    await chat.waitFor({ timeout: 20000 });
    await chat.locator('.msg-fold-more').first().click();
    await chat.locator('.msg-fold.open').first().waitFor();
    must(/Show less/.test(await chat.locator('.msg-fold-more').first().innerText()), 'at 390 Details does not open in place');
    must(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'at 390 the page scrolls sideways');
    await page.setViewportSize({ width: 1280, height: 800 });
    await addonOff('relay');
  },
};
