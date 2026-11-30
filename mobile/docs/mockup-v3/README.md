# orch iPhone app v3 — mockup (visual source of truth)

## The phone app: `phone/` (owner picked it on 29 Nov 2026)

`phone/` is **the** visual source of truth for the phone app since 29 Nov 2026 (ORCH-2516, draft A round 2, picked
by the owner; built as ORCH-2534). Where it and the older pages below disagree, `phone/` wins; the older pages stay
as the record of earlier rounds and for the parts `phone/` does not draw yet.

The app has one purpose: the chats, in a familiar messenger style. Workspaces are the list; tap one to see its chats;
tap a chat to talk. One chat = one topic, with at least one workspace and you, and more workspaces or people when
needed. No filters and no Review tab on the phone (owner feedback, 29 Nov).

Open (it loads the shared design tokens from `workspace/src/orch_ui/static/tokens.css`, so serve the repository root):
`python3 -m http.server 8000 --bind 127.0.0.1` → http://127.0.0.1:8000/mobile/docs/mockup-v3/phone/ (the right
panel jumps to every screen). Demo data, everything clickable, works offline, no build.

- `phone/index.html` — the iPhone app at 390 pt: Workspaces, search, a workspace's chats (empty, offline), the chat
  (voice, files, pictures, private links, questions with buttons, helper working, finished work), chat info with
  Media / Files / Links, add workspace or person, new chat (Talk keeps the screen on, Type), settings, voice
  language, offline waiting to send, Not sent.
- Long messages: the summary first (at most 200 characters), the rest folded under **Details** and opened in a
  reader (markdown, code, tables as stacked cards on the phone); daily digests lead with what needs you.
- Requests and commands as cards: one button style, No always there, Always behind More with its scope spelled out
  ("wants to start a ticket", "from GitHub", start a ticket from the phone, and the refused case).
- Group chats: @ a workspace or person gives it a task, "On it" or "may I start this?", passing work on, and
  "Who may do what here" with Ask me / Always / Never and Take back.
- Outside the app: the lock screen notifications and what GitHub or Slack receives (summary only, with a link).
- `phone/workspace.html` — the same chats in the workspace dashboard at 1280 and 1920: list, chat and info side by
  side, longer previews, details in the right pane. Same messages, more room.
- `phone/phone.css`, `phone/phone.js` — its look (every rule under `body.d2516a`, colours from the tokens only) and
  its demo data and screens.

The message format behind it (summary, details, attachments; kinds message, request, command) is the contract of
ORCH-2535 in `contracts/`. Drafts B and C of the same round were not picked and are not in the repository.

## Earlier rounds (6 Nov to 28 Nov 2026)

Clickable HTML mockup of the whole phone app v3 ("messenger"): workspaces with a General conversation and topic
sub-chats, voice in/out (German, English, Swiss German), artifacts with in-app preview and comment pins, questions,
delivery receipts, media, location, offline outbox, pairing / add workspace, settings.
Owner-reviewed in 5 rounds on 6 Nov 2026 (Codex + Opus challenges between rounds).

Open: `python3 -m http.server 8000 --bind 127.0.0.1 --directory mobile/docs/mockup-v3` → http://127.0.0.1:8000/
(the right panel jumps to every screen; `?phone=1` shows only the app). Works offline, no build.

- `archive.html` — archive, delete and auto-archive of chats (swipe, Undo, Archived list, Settings > Chats; phone-local).
- `draft-1114.html` — phone points 14 Nov (A, B, D, E built; C in progress): swipe to hide Needs your OK, centred group logo, one Mute all, hands-busy New topic.
- `mobile-mode.html` — the Mobile mode banner on the chat list: on, computer not reachable, phone muted.
- `ticket-chats.html` — team chat step 1 (ORCH-1169): the Ticket chats list on Chats next to the workspaces, and a ticket chat with names, a question card and the composer.
- `team-chat.html` — team chat step 2 (ORCH-1175): the strip with + Add, the Add sheet (Workspaces), names of other workspaces, the helper’s Add / Not now card, and Chat info with who added whom and “older orch”.
- `not-sent.html` — a message the server refused (ORCH-1942): Not sent with one safe sentence (why and what to do), Retry / Discard, the line on Chats, and offline waiting for contrast.
- `review-decision-first.html` — the Review card with the decision first (ORCH-2187): You decide, If you wait, What matters when the workspace turned it on; the card as before otherwise; the Test results name.
- `notes.html` — what the backend needs (contracts: `contracts/relay-api.md` "Phone API v3").
- `FEATURES.md` — inventory of the app before v3 (every feature must stay).
- `RESEARCH.md` — messenger UX + speech research behind the design.
- `CHANGES.md` — what each review round changed.
- `audio/` — real Deepgram Aura-2 samples (German, English).

Rule (orch-mockup): every UI change to the phone app updates this mockup in the same PR, and the app never ships a screen
or state the mockup lacks.

What is simulated here: recording, transcription, replies, camera, uploads, sync, push, pairing. Audio playback is real.

11 Nov visual challenge — use the matching entries in the right-panel **11 Nov · Visual challenge** jump list:

- **Chats · Groups** — chats with stacked group badges, report preview, key tag and the 44 pt Done groups row; also present in Workspaces.
- **Group · open** — Pay car tax 2027, member runs, task card, thinking, recipients and group composer; also tap the group in Chats.
- **Group · after send** — the open group with an owner message and delivery ticks; also type and send in the group composer.
- **Group · done** — Pay car tax 2026 with system pills and Read only footer; also tap a row in Done groups.
- **Done groups** — muted group rows without unread badges; also tap Done groups in Chats.
- **Ticket info · collapsed** — PIL-12 app-layout header, description, Results and counted tabs; tap a result to expand.
- **Ticket info · expanded** — agent result with summary, totals and fitted chart; tap the chart to preview it.
- **Ticket info · job result** — expanded job result with right-aligned numbers and 3 of 40 rows; switch Photos / Files / References / Artifacts below.
- **Ticket · ready for review** — Result with a fish-page artifact preview and Accept / Ask for changes bar; also replaces Questions → Accept / Ask for changes.
- **Ticket · no review question** — finished work stays Ready for review with 3 of 3 tasks done and no review bar.

Ticket info is also reachable through PIL-12 → Info or the existing Artifacts · Files · References entry. Back returns to the originating screen. New fixtures are local simulations; jump-list entries reset them for repeatable review.

11 Nov: helper wording
