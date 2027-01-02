- Aligned shell counts, helper naming, headers and shared preview controls.
- Shared snapshot: 3 need you; Anna and Ben own tickets; Helper is the helper. Newsletter 23 min; survey 12:26; sign 12:32; typo 12:27; question 27 min.
- Motion: retain entry, progress and status transitions; honor reduced motion. Preview stays collapsed until requested.
- Performance target: no new dependencies or external network requests; interactions below 100 ms and animation frames below 16.7 ms. Loading and empty states remain available through the Preview pill.

## Revised after the owner's comment (13 Nov)

- `chat.html`: Kept the simple helper conversation with relay off and added a visible link to preview relay on.
- `chat.html`: Preserved the shared shell, Preview pill, loading and empty states, and message motion.
- `chat-relay.html`: With relay on, conversations are grouped under This workspace, Other workspaces and Groups, with search, coloured workspace initials and unread counts.
- `chat-relay.html`: Added ten conversations about the demo work; opening a conversation shows its workspace or group, participants and each sender's workspace.
- `chat-relay.html`: Search, conversation switching and preview messages work; loading and empty states and reduced-motion support use the shared design.


## Revised after the owner's comment (13 Nov)

### chat-relay.html

- Allowed conversation snippets to wrap so the full sentence can be read without clipping.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.

### chat.html

- Made the phone filter and workspace link visible without an options disclosure.
- Checked at 1280 × 800 in loaded, loading and empty states; kept the shared navigation, Preview pill, demo data and motion.


## Revised after the owner's comment (13 Nov)

Round 2 — working shared components.

### chat-relay.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

### chat.html
- Connected this page to the shared dialog, menu, dropdown, switch, toast, keyboard and motion behaviour.
- Kept the shared shell, real demo content and Preview states; dialogs now close with a visible button, Escape or a backdrop click and return focus.

Round 2 validation: the shared browser sweep passed all 171 loaded/loading/empty page checks and 144 dialog/viewer checks. Targeted phone, question, keyboard, calendar, full-screen and toolbar checks also passed. See `../system/COMPONENT-QA.md` for the complete inventory and results.

### ORCH-2095 polish
- The helper row shows "H" (Helper), the same letter as on its messages in the product.
- Product now matches the mockup here: one page heading, thread title at 20 px, times for today as a plain clock (11:56).


## Caught up with the messenger (ORCH-2176, 28 Nov)

- `chat.html`: now the Chat page as the product draws it since ORCH-2171 (messenger, option A of lane chat-messenger):
  the list beside the conversation, rows grouped by writer under a day line, the ticket card with its facts shown, the
  message box with Attach and Send. It is the page's own markup with the master and the dashboard sheets and no
  scripts, taken from the running dashboard on sample data, so it cannot drift from the product's look. The old
  simple helper chat with the Preview pill is gone (the product no longer has it).
- The top bar has no Chat button on this page (ORCH-2176, the draft's own point). The phone bar keeps More lit on
  Chat, as the accepted draft shows it (`proposals/chat-messenger/shots-build/after-chat-390.png`).
- `chat-no-helper.html`: the empty chat when no helper tool is set up (ORCH-2149): "No helper is set up yet" with
  Set up a helper, and "Not set up yet" under the name, instead of three starters for a helper that is not there.
- `chat-relay.html` is unchanged (the earlier draft of the list with other workspaces).


## 28 Nov owner decisions (walk, batch chat-browser: O-17, O-18, O-19, O-26, W-045, W-055)

- `chat.html`: the ticket row with this workspace's own open question has no unread number any more (O-18: only
  what another workspace wrote counts; the question waits in Review). New section "Workspaces" in the list with one
  conversation and its number (2). Two helper messages show as short entries (O-19): one with the helper's own short
  line (`orch chat reply --summary`), one with the word "Excerpt" and the start of the text; both with "Open
  message". A person's message is always as written.
- `chat-workspace.html` (new, O-26): the conversation with another workspace, in Chat: their long text and this
  workspace's helper's long text as short entries, a file, a handed-over task with "Waiting for Sales", what orch
  knows about delivery ("Passed on to SAL-12", "Not picked up yet"), and the message box. The open conversation
  shows no number.
- `chat-new.html` (new, O-17): "New chat" asks who with: Your helper, "A ticket" (the six newest open tickets, the
  rest by search), "A workspace" (only when one is connected). Nothing is made by picking.
- `chat-message.html` (new, O-19 and W-055): "Open message": the whole original drawn from its Markdown, when it
  was written, where orch passed it on, Close. The same dialog opens from a row of the Relay page's log.
- W-045: in an empty chat "Show earlier messages" is the last line of the welcome block (under the starters), not a
  button alone above the day line. `chat-no-helper.html` is unchanged (no starters there).
- `chat-relay.html` stays as the earlier draft of the grouped list (13 Nov); the product is `chat.html` and
  `chat-workspace.html`.
- Components: only master classes (`.thread-line`, `.eyebrow`, `.stack-sm`, `.btn outline sm`, `.banner`,
  `.badge needs`, `.msg-state`, `dialog.dialog.dialog-fit` with `.dialog-body`, `.fv-md`). The reading dialog is
  480 px wide (the master dialog); a wider reading size is asked of the master's owner (b301), see the pull request.

## Approved draft A in the dashboard (ORCH-2538, 30 Nov)

- `chat-ticket.html` (new): a ticket chat with another workspace, from the running dashboard. A helper's long message
  shows its own short line, about 12 lines and one Details row (at 1280 Details opens on the right in place of the
  chat info). Chat info: media, links and files, who is in the chat, who may do what here (an Always with Take back),
  spending money always asks you, and "Only people in this chat can open what is shared here."
- `chat.html`, `chat-message.html`, `chat-workspace.html`: O-19's short entries with Open message became the same
  short line, fold and Details row. The message dialog stays for a message opened from the Relay page's log.
- Round 2 (owner sent the first build back on 30 Nov: "more compact, nicer, closer to the draft"): ticket chats use
  bubbles (yours right, others left with their name, time in the corner), a one-line header with the status on the
  right and icon buttons, a one-row message box, and the chat info of the draft (the chat centred on top, then rounded
  lists). Done when, tasks and Decided left the chat info; they stay on the ticket page, answers stay in the chat.

## One list, newest first (ORCH-3018, 4 Dec)

- The Chat list has no Tickets, Workspaces or Groups headings any more: ticket chats, workspace chats and groups are one
  list ordered by their last message, like a messenger. Your helper stays pinned on top, Finished groups stay apart at
  the end. The headings are taken out of every chat mockup; the rows keep their sample order.

## Pictures in the chat message (ORCH-3603, owner picked draft A on ORCH-3413, 10 Dec)

- `chat-pictures.html` (new): a ticket chat from the running dashboard (click-through e-ticket-chat-pictures). Photos
  from the phone sit in the message in their own shape: two side by side, a grid of square tiles from three on (nine
  shown, the ninth says how many more), a height cap on each. A PDF from the phone, the screenshot you added here and
  the plan the helper names follow the same rules; any file that is not a picture is one row with its name and size.
  A click on a picture opens it large with Previous and Next over every picture of the chat; Chat info lists the
  same pictures (Media) and files (Files), and a file the helper names is called by its name. Master: `UI.msgMedia`
  (widgets.js/css, gallery "Chat media"). Before, a photo showed as a line with a file path.
- `chat-workspace.html` (ORCH-3471, owner 16 Dec): a text from another workspace that orch sorted carries the same
  Sorted for you line with Move as a phone text in `chat.html`, in place of "Picked up". The key in the "Where does
  this go?" card buttons uses the kit's `.key` (never wraps at 390).

## Chat with your helper as a list of chats (ORCH-4585, 20 Dec)

The owner picked draft E (round 6) of ORCH-4569 on 20 Dec (`draft/chat-4569` @9c2fee4e7, pictures on ORCH-4569). These
pages are that pick as the product now draws it: the page's own markup taken from the running dashboard on sample
data, no scripts, the master and dashboard sheets only (the draft's `draft.css` looks moved into the master,
`components.css` "Chat with your helper", with a gallery entry `#helper-chats`).

- `chat-start.html`: New chat. "What can your helper do for you?" with four starters; the box is ready.
- `chat-quick.html`: a quick question. Your words in a bubble on the right, the answer as plain text with Copy, Try
  again, Good and Not good (shown on hover, always on the newest answer) and the follow-up questions the helper gave.
  The list beside it: Pinned, Today, Yesterday, Earlier, a dot for a new answer, "Workspaces and tickets" below.
- `chat-ticket-card.html`: the card under the chat, filled in by the helper (name, About, Done when, steps), with Make
  ticket and start, Only make it, Make it bigger (One ticket, A space, An epic) and Keep chatting.
- `chat-ticket-made.html`: the made line with Open ticket, Start and Undo; the row and the header carry the chip.
- `chat-space-card.html`: the same card for a space.
- `chat-connect.html` (ORCH-4590, draft E round 6 `e-connect.html`): a connection and a key the helper made, as cards
  in its answers. Address and user each with Copy (Open on an address: "If nothing opens, copy the address into your
  remote-screen program."); the password is dots until Show, then shows 30 seconds with the seconds left and a bar, and
  hides by itself (Hide at once); Copy copies without showing. The line says it is kept in the workspace's key store,
  not in the chat text, and until when it works. "Delete from key store" asks first (Delete / Keep it), then the card
  says Deleted with Undo for one minute. A key card shows who uses it; a connection that ended says so, its password
  "No longer valid", with Make a new one (it puts a request in the box). Not built from the draft: Save to my password
  manager (no browser does that from a page for all), and clearing the clipboard after a minute (a page cannot).
- `chat-error.html`: your last message got no answer: "The helper did not answer." with Try again.
- `chat-offline.html`: offline: the line above the box; the message waits with Not sent yet, Edit and Remove.
- `chat-refused.html` (ORCH-4839): a message that waited was refused: the reason above it, Not sent, Edit and Remove. The
  messages behind it still go out.
- `chat-voice.html` (ORCH-4587, draft E round 6 `e-voice.html`): speak instead of typing. The microphone sits in the
  box next to Send. While you speak the box is the recording: "Speak now. Your words show up when you press Done.",
  the sound as bars, the time, Listening, Cancel and Done. Done sends the sound to our own speech service through the
  relay (the owner's answer, 20 Dec: one way on every browser, no speech in the browser) and puts the words after what
  was typed, with "From your voice. Check the words, change what is wrong, then send." and Clear; nothing is sent by
  itself. Other states (live in the page, pictured by the click-through `e-chat-voice.cjs` with CT_SHOTS): the
  browser's question ("Choose Allow there", Cancel), "Writing down your words…", no microphone and blocked (Try
  again, Type instead), nothing heard (Try again), could not be written down (the recording is kept in the page: Try
  again, Drop it). Relay off: no microphone. The sound is never kept. Not built from the draft: words while you speak
  and hiding them (the draft assumed live words).

- `chat-work.html` (ORCH-4586, draft E round 6 `e-work.html`): the helper at work. Its steps come one by one above
  where its answer will be, each with an icon and its time (a new one slides in, the running one is bold); "Working ·
  16 s" with Watch live (opens the helper's session in Live). A step with something to show opens: the command and
  the last 8 lines it printed, the tests. The slim line under the chat's name says what the helper does now with its
  clock, Open terminal (a command runs) or Open Live, and the one Stop (the step stops, the helper stays). The helper's
  picture pulses once when it takes your message up. Steps come from the helper's own saved conversation (read only);
  its answer itself (`orch chat reply`) is no step. Under the steps its answer grows line by line while it writes
  (ORCH-7021, owner 2 Jan), in the look of a saved message; the saved message then takes its place. In the message box Stop stands in place of Send and of its hint
  while the helper writes (ORCH-6911, owner 31 Dec); with words or files in the box
  Send is back in its place and Stop stands beside it, so what you typed can always be sent. The same in the
  ticket's chat, Live and a Space.
- `chat-work-done.html`: the answer came; the steps folded to "Worked for N s · N steps", opened again by a click.
  Stopped before an answer: "Stopped after N s · N steps".
- `chat-next.html` (ORCH-6356, owner picked draft E): once the ticket under the newest answer is Done, one quiet line
  "Next: Share by link · Collect answers ×". A click writes the ask into the message box, nothing is sent. × hides it for
  this ticket; "Never show next steps" in the chat's menu for good, "Show next steps again" brings them back. With
  Publish off: Make it a page · Make it a table; with only the relay off: Share by link · Make it a page.
- `chat-ok.html` (`e-command.html`): the helper asks for your OK on a command: the master OK card in the chat (why,
  the command, Allow once, Don't allow, Open terminal). The answer is checked against the screen it was asked on.
- `chat-command.html`: "Run a command" in the + menu: command mode ($, "Runs in the workspace folder on this computer
  · Enter runs it", Back to the chat, Run; Escape leaves; the chat's words wait meanwhile). It runs on this computer
  as its own job (the owner's sign-in only) and what it printed shows in the chat: the last 8 lines, Show all, Done
  in N s or why it did not work in plain words, Run it again, Stop while it runs, Open terminal.
- `chat-terminal.html` (`e-terminal.html`): the helper's terminal beside the chat ("You watch · you answer in the
  chat"), a line to drag (arrow keys too), × or Escape closes; the chat keeps 560 px and under 1520 px the list of
  chats steps aside; on a phone the terminal is the whole screen with Back to chat.
- `chat-files.html` (ORCH-4589, draft E round 6 point 16, `e-files.html` / `e-work.html`): Files and links of a chat.
  "Files and links" with its count in the chat's top line (on a phone only the folder and the count) opens the panel:
  Key files (what the helper changed or made first, then what it read and the files of the chat's messages; a plain
  name from the file name, the folder in grey with "Changed · +1 −1", "Made · 9 lines" or "Read"; See change on a
  changed file), Pages (a page it wrote, shown as itself in a frame that runs no script and loads nothing from
  outside; a page it serves on the workspace's computer is a card, the dashboard frames only its own pages: Open in
  a new tab when the dashboard is open on that same computer, elsewhere its address as plain text with "Runs on the
  workspace's computer", ORCH-4849) and Links (the pages it read first, then its pull requests, links orch made and the links of its answers;
  title, the real site, one line). Each opens big: See change and files in the master result overlay or the file
  viewer, a link in a small dialog with Copy link and Open in a new tab. Over the chat below 1600 px, beside it from
  1600 px, a sheet from below on a phone; it and the terminal take turns; Escape closes only the top layer. Empty: "No
  files or links yet. What the helper reads, makes or opens in this chat shows up here." `chat-files-page.html` is the
  sample page. Other states pictured by the click-through `f-chat-files.cjs` (--out): See change, page big, link big,
  the phone sheet. Not built from the draft: hand-written titles ("Sign-up form"; the helper records only the path)
  and results on a file ("2 tests").

Not built from the draft (later tickets): From the live work (ORCH-4586) not built: the answer written word by word (since ORCH-7021
it comes line by line, as the helper tool hands it over), the "Go to the question" pill (the OK card stays near the
end of the chat), the watcher line after an answer ("Watching the support inbox since 14:21": no source for it
yet), Send turning into Stop (the live line's Stop is the one Stop), and the flow player of `e-flow.html` (a demo of
the draft, not a screen).

## Mentions, working on a ticket, model per chat and Memory (ORCH-4588, 20 Dec)

The second part of draft E (round 6) of ORCH-4569, as the product now draws it (markup of the running dashboard on
sample data, no scripts; the looks are in the master, `components.css` "ORCH-4588", gallery entry `#chat-work`).

- `chat-mention.html`: @ in the box opens one list of tickets, spaces, workspaces, people and helpers; the footer
  says what a pick does.
- `chat-ask-owner.html`: someone else's ticket picked with # (or Work on a ticket in the + menu or the chat's menu)
  asks once: "This is Anna's ticket. Work on it anyway?" with Work on it and Not now. The sent message above shows its
  mention chip and "The helper got the context of PIL-3".
- `chat-on-ticket.html`: the chat works on the ticket: the tinted line in the box with Leave, the chip in the header
  (hidden at phone width, the line says it), "Now working on ..." in the chat, the box asks what to do on it.
- `chat-model.html`: the model of this chat: Auto, Fast, Best and, under More, Haiku, Sonnet and Opus.
- `chat-meter.html`, `chat-meter-full.html`: the Memory meter: how full, fast replies (for N more min / ran out),
  the cost so far, Details; near full the warning with Start a fresh chat.

The numbers come from the helper tool's own conversation file (no meter without one); costs are list prices.

- 24 Dec 2026 (ORCH-5126): `chat-workspace.html`, `chat-message.html`: the file chip of a file the other workspace
  sent is a link that saves the file with one click (it was a label that looked like a link). A file sent from here
  stays a label. Product: `pages/chat.js` (`chatDmFile`), server `/api/chat/file/<message>`.

## The app of a connected server (ORCH-4673, 24 Dec)

Draft D of ORCH-4672 as the product draws it (markup of the running dashboard on sample data; the looks are in the
master, `components.css` "ORCH-4673", gallery entry `#chat-app`). `chat-app-sample.html` stands for the server's page.

- `chat-app-allow.html`: the allow card in the answer: every address in full, a wide one marked, Show once, Always for
  this server, Not now.
- `chat-app.html`, `chat-app-larger.html`: the app in the answer; larger beside the chat (whole screen on a phone).
- `chat-app-link.html`, `chat-app-change.html`: orch's own window before an app opens a link or changes something.
- `chat-app-stopped.html`: a new address asks again; one quiet line for an app that was stopped.

Apps in Chat on the Skills page: `../skills/skills.html`, tab Connected services.

## ORCH-5124: a chat between two workspaces stays a chat

- `chat-workspace-lines.html` (new): the conversation with typed lines. What the other person typed is a
  line with "→ Chat · no ticket" and Move under it (no ticket, no card on Home, no helper); the line they typed while
  one ticket here waited for their answer says "Added to <ticket> · it was waiting on them", with Move to undo it.
- `chat-workspace.html`: the answer to a text you typed in Chat stays in the conversation ("→ Chat · no ticket", Move,
  "Answers your message") for everyone; it no longer says "Not picked up yet" and makes no ticket.

## ORCH-7008: the review card inside the ticket's chat

- `chat-ticket-result.html` (new): a finished ticket's chat. Where the result came stands its review card: a small
  picture (a click opens all of them large), what you got, Open in Review, Later and Done; the message box is right below.
  Later folds the card to one line with Show. This is the step the three drafts of one chat (E, F and G on ORCH-7008)
  share; the list, the menu and the Review and Live pages stay as they are until the owner picks one.

## ORCH-7038: every card you decide on or look at, inside the ticket's chat

- `chat-ticket-cards.html` (new): Question, Choice, Ideas, Before and after, Changed words, Pictures, Document and Numbers
  as cards of one chat (`UI.chatCard`), an older card as a line with Show, one put off, and the answered ones as one line
  with Change or Open again. What only you can press (a command, a merge) stays above the message box.
- Finishing a result is called Done everywhere (was Close it on Review, Home and the ticket page).

## ORCH-7039: what only you can do, and where a helper is stuck, inside the ticket's chat

- `chat-ticket-cards.html` (more cards below the answered ones): Put it live and Run it on a surface of their own with the
  real step above the button, one running, one that failed with what it printed; Try it yourself as a list to tick, also
  asking what went wrong; Blocked with its ways on; the answered lines with Undo, Undo's own step, and Another way
  (`UI.chatAct`). These no longer stand above the message box.

## ORCH-7040: write in any ticket's chat and the work goes on, also when it is finished

- `chat-ticket-cards.html` (the lines after the cards): one quiet line under the message you wrote says what happens with
  it (`UI.chatSaid`): it was an answer, nothing starts, the work starts again, the helper works on it, it waits for a free
  helper, it stopped, it was taken back. At most two small buttons: Stop, and Undo with what it goes back to.
- A closed ticket's chat has its message box ("Write about this ticket"), no longer "you can read, not reply".
