# 2 Jan The answer while it is written (ORCH-7021)
- General chat: the helper's answer comes line by line in its usual bubble; **Writing…** stands where the time will be. The finished answer takes its place. No sound, no notification, no play button for it. The same in the web app (`workspace-addons/dashboard/mockup/relay/web-app/chat-writing.html`).

# 1 Jan Sign-in is the only way in (ORCH-6954)
- First screen: the relay's address and **Sign in**; then the relay's own page (name, password, code from the authenticator app). No QR code, no invitation link, no "If you are the admin" steps. "No account yet? Ask your relay admin to add you."
- Settings has no **Add workspace**: the relay admin gives the person a workspace and it shows up by itself. The empty list says so.
- Remove from this phone: "To get it back, sign out and sign in again on this phone."

# 28 Dec Small proposals of the full test (ORCH-6572)
- A chat bubble under a day heading says the time ("15:48"), never the date again. A group room has no day headings and keeps the date.
- A voice message whose audio cannot be had says **Audio not available, try again**, and the button shows the try-again arrow.
- The sheets of the Inbox (item, Put on, New ticket, Voice note) have a round Close button.
- A too short recording: **Too short. Tap and talk a little longer.**
- An own answer counts from 1800 characters and says past 2000: "2100/2000 · only the first 2000 characters are sent".
- Older messages from the groups: the earlier days start at the left.
- A picture in the viewer stands on the ground of the app, not on white.
- The line under a chat's title has one order: the workspace, then how it stands. The name is cut first.
- New ticket, "Type instead": **Talk instead** under the field leads back to the microphone.
- Settings: the rows stop growing one step before the words broke inside.

# 25 Dec The search also asks the computers (ORCH-5923, owner's pick A on ORCH-5778)
- Search: under the phone's own hits comes **Older, from your computers**: tickets the phone no longer holds, each with its key, workspace and "Done 14 Mar". The phone's hits are there at once; the others join when a computer answers ("Asking Fernscout…"). A tap opens the ticket and loads its page.
- Said by name in one line: a computer that is off ("Bakery Huber is off, so its older tickets are not searched."), one that did not answer (with **Try again**), one that needs an orch update; a server that needs an update.
- Bottom bar: Needs you, **Tickets**, Workspaces, Inbox. Tickets lists **Pinned** and the 20 most recently changed tickets of all workspaces (**Recent**); one tap opens one and Back returns there.
- Its search shows **On this phone** first, then Older, from your computers.
- **Pin this ticket** / **Unpin**: on the ticket's info page, or by holding a row in Tickets. Pins stay on this phone.
- Seen in `phone/` under "2 · Search".

# 25 Dec Answer on the notification, stop a helper (ORCH-5927, ORCH-5928)
- **Lock screen:** a question with two or three short options shows them as buttons when the notification is held, plus "Open the ticket". Face ID asks before an answer counts. Then the notification reads **Answered: Yes** / "Tap to take it back." for 8 s; after that "<workspace> is told.". Any other question (long options, details behind it, a permission) has no buttons and opens the app.
- **Chat:** while a helper works, **Working ›** stands top right (picture phone-8). It opens a sheet: "The helper is working", what it does, since when and on which computer, and **Stop**. Then "Stopping…", then "Stopped at 14:03" with "What is done stays done." and **Continue**. Computer off: "Will stop when the computer is back.". Section 21 of the index has every state. Only who may start a ticket from the phone sees it.

# 25 Dec Every file of a ticket opens on the phone, links open over the chat (ORCH-5924, ORCH-5925, ORCH-5926; the owner's picks of ORCH-5778)
- Media, links and files, **Photos**: a picture that is still only on the computer is a dashed tile with a down arrow and its name. A tap opens the viewer at once with "Fetching it from the computer…", then the picture. Before the tap nothing of it leaves the computer; no message, no notification.
- **Files**: one card per file with its letters, its size and what a tap does: Open (PDF, text), Play (video, sound), Share (a spreadsheet, a zip: "opens in another app"). A file that is still on the computer has the down arrow; one that stays there says why ("It may hold a password or key, so it stays on the computer.").
- A file named in a message of the ticket is a link also when it is still on the computer.
- When it does not come, the viewer says it in one sentence with Try again: "Computer not reachable. Try again.", "This computer needs a newer orch to send it.", "This relay needs an update to send single files.", "It is too big to send. Open it on the computer.", "This file is no longer on the ticket."
- A web address in a chat, a question, a ticket or its links opens as a page over the chat: **Done** returns to the same line, Safari is one tap away in the page's own bar.
- The relay web app shows the same names under "On the computer" on the ticket; a PDF opens in a new tab, video and sound play in the page. Seen in "Mini GPS" > Chat info > Media and Files.

# 25 Dec Needs you, the first place in the bottom bar (ORCH-5922)
- Bottom bar: **Needs you** (with a count), Workspaces, Inbox. The app opens on Needs you. The Start tab is gone.
- Needs you lists every workspace's questions, requests and commands under **Holds up work** (oldest first), then **Results to check**. A question is answered on its card and the card slides out; "Open the result" opens the ticket, where Accept and Ask for changes are. Empty: "Nothing needs you."
- A workspace's dashboard and pinned pages are one row on its screen. Hiding a workspace from Start is no longer on the phone.
- The All / Needs your OK / Unread filters of a long Workspaces list are gone; the slim rows from six workspaces on stay.

# 25 Dec News of a ticket (ORCH-5921)
- A ticket you wrote in or started on the phone has one quiet line under its status: "Until it is done and you have seen it, or 7 days after your last line." and the button **News on**. One tap turns it off ("News off", a second tap takes it back while the ticket is open). Tickets you only opened have no line. It stays unread in the list until you have seen it.
- Settings, Mute all: "You get a notification for questions, results to check, and tickets you wrote in or started here."

# 24 Dec One word: Try again and Confirm (ORCH-5420)
- A message that was not sent offers **Try again** and Discard (was Retry); the file viewer's button says **Confirm publishing** (was Approve publishing).

# 17 Dec Key mark on whole links, keep a typed key (ORCH-3550)
- Send of a typed message that holds a password or token (not an answer, never a voice memo) opens **This message holds a key** first (picture A1): Name (suggested, editable), **Keep it as a key and send** (the chat shows `[key <name>]`, the value goes only to the workspace's keys; "Only this ticket's helper may use it" in a ticket chat) and **Remove it and send** (`[removed]`). Two different keys, or a key inside a web address: Remove only. An older workspace that cannot keep it out of its files: Remove only. Try it in "Checks on develop" with a text holding sk_live_ and 24 letters.
- A message from your workspace that holds a link opening without sign-in (a shared file with its key, an app with its token; your own phones only, ORCH-3539) gets one chip under it: a key and "Opens without sign-in", the same chip row as ticket and pull request chips. Seen in "Checks on develop".

# 9 Dec Sorted for you on the phone (ORCH-3430)
- General chat: under each text you sent, one quiet line says where it went and why, the dashboard's words (ORCH-3060 draft A): "→ Added to <ticket title> · KEY · why", a "best guess" chip when the small model decided, and **Move**. Kept in Chat by you reads "→ Chat · kept in Chat by you". Nothing to say: no line.
- **Move** opens a sheet from the bottom ("Move to"): orch's best tickets first ("Suggested"), search over the workspace's open topics, New ticket, and Keep in Chat when it is on a ticket. A pick shows at once ("Moved to <title>" with "Sending in N s · Undo", the answers' Undo of 8 Dec); it is sent when the window ends or when the app leaves the screen, then "Moved to <title>…" until the workspace's new line arrives. A refused Move says "Not moved" with "Try again".
- A text orch is not sure about gets one **Where does this go?** card under it instead of the line: "orch is not sure" (or "Best guess first"), the 2-3 best tickets, New ticket, Keep in Chat; a pick has the same Undo.

# 8 Dec the owner's phone picks (ORCH-3434 part 2)
- Answer card (pick A): on the tap the card reads "Answered <time>" with the chosen answer and "Sending in N s · Undo"; it is sent when the 2 s end (5 s until ORCH-4237), or at once when the app leaves the screen (a permission keeps its window: Face ID needs the app on screen). Then Sending… → Sent → Accepted. A refused answer opens the card again with its options and "Not sent · Try again"; choosing another option drops the refused one. The review bar's Accept and Make topic work the same way.
- Haptics, actions only: light for an answer and Undo, firmer for Send, Archive and start recording, a tick for the bell, switches and filters, a warning for Discard and Delete, an error for Not sent. Nothing when a row, chat or sheet opens, and nothing when the server answers.
- Top bar (pick A): bell, info and + of a workspace (and Earlier, bell, info of a chat) sit in one tight group, 44 pt apart.
- Send: the field is empty and free on the tap; the bubble carries the marks (clock, Sent, Delivered) and a refused one says "Not sent" with Retry. A voice memo shows its bubble at once with "Writing it down…", the words fill in, then it is sent.
- Bell, settings switches and menus change on the tap; only when the server says no (or cannot be reached) they go back and one line says so with "Try again".
- Workspaces list (pick B), from six workspaces on: slim one-line rows (40 pt badges), "Needs your OK: " in amber on rows that wait, filters "All n · Needs your OK n · Unread n" above one list by time, an empty filter says so with "Show all". The search field reads "Search workspaces, chats, messages" and also finds a workspace by the name this phone gives it. Five or fewer: as before.
- Pictures: the decision page drafts (answer-after-a, haptic-after, topbar-after-a, send-after, taps-after, list-after-b).

# 7 Dec Discard on the question card (ORCH-3336)
- `phone/`: an open question card of a ticket has a muted **Discard** under its buttons (the dashboard's word, docs/wording.md). It closes the question without an answer ("You discarded this question", with Undo); the workspace reads it as "Taken back: Discarded by the person" and tells the helper. Not on permissions, ticket proposals, review cards or a Finished card.

# 28 Nov Review card: the decision first (ORCH-2187)
- New page `review-decision-first.html`: when a workspace has decision first turned on, the phone's Review card leads with "You decide: <the question>", then "If you wait: ..." and one "What matters" box (at most four facts). Switch off or an older workspace: the card as before.
- The card for a finished result is named "Test results" (chip and the count under Review); it keeps leading with the result.
# 25 Nov invitation opened on a paired phone (ORCH-2127)
- An invitation link opened while the phone is already paired opens the Add workspace confirmation (Add this workspace?) over Chats. Closing it adds nothing and keeps the pairing.
- An invitation for another server is never sent: the sheet says "This invitation is for another server" with "Use a different link". Review trigger: Add workspace › Pairing errors › Another server.
# 25 Nov Not sent says why and what to do (ORCH-1942)
- New page `not-sent.html`: a refused message keeps Not sent, Retry and Discard, plus one safe sentence under it: "This workspace no longer takes messages from this phone. Ask its owner to add your phone again." (403), "A file in it is no longer on the server. Retry uploads it again." (404), else "Try sending this message again.". The server's own text never shows; VoiceOver reads Not sent and the sentence once. The Chats line names the workspace and points to the chat.

# 25 Nov swipe rows and Reduce Motion (ORCH-2049)
- Needs your OK rows (Hide) and ticket chat rows (Archive / Delete): with Reduce Motion on, the row still follows the finger, but reveal, spring back, close and hide jump to where they end instead of sliding. Buttons, Undo, long-press menu and VoiceOver actions are unchanged; with Reduce Motion off nothing changes.
- `archive.html` now says what the phone does: a long swipe or fling on a chat only shows its buttons, it never archives or deletes on its own.

# 25 Nov Earlier: search finished groups by title and Clear search (ORCH-1939)
- The search field reads "Search earlier messages and groups". Finished groups are filtered by their title; when none match, the section says "No finished groups match “…”." and with no groups at all it still says "No finished groups yet."
- The no-match sentence under Earlier days gets a "Clear search" button: one tap empties the search and stays in Earlier (the field's own clear button still works). New jump-list entry Earlier · search, nothing found ("zebra").

# 24 Nov Earlier search in one chat (ORCH-1965)
- New jump-list entries Earlier · one chat, Earlier · search, no match and Earlier · no history yet (visual-challenge.js): one Chat's Earlier with the search field "Search earlier messages in this chat".
- A search with no match keeps the Earlier days heading and says "No earlier messages in this chat match “…”." Clearing uses the search field's own clear button. Finished groups stay listed below and are not searched; no history at all keeps "Nothing here yet. Past days of this chat show up here."

# 24 Nov New topic: Human review needed switch (ORCH-457)
- New topic (tap and talk, typing, recording, transcript) shows the "Human review needed" switch row from Settings, on by default; turning it off starts the topic as a ticket with Human review needed off. The choice stays while switching between talk and type and resets on the next New topic.

# 21 Nov team chat step 1: Ticket chats (ORCH-1169)
- New page `ticket-chats.html`: Chats lists every ticket's chat under "Ticket chats" (newest first, unread count, key and workspace, "Needs your OK"), above "Workspaces".
- Owner 21 Nov: Ticket chats replace the topic list of the workspace screen (no second chat layer). Finished tickets sit under a collapsed Done in Ticket chats; rows keep Archive / Delete swipes and their status chip; the workspace screen keeps Your helper, Archived and New topic. The workspace topic list in the main mockup screens is superseded by this page.
- A ticket chat names who wrote each incoming message ("Claude · Marketing", a name typed on the computer "· not signed in") above the first bubble of a run; question cards and the composer as before.

# 12 Nov phone UX, batch 4
- Info: one "Shared" list; filters (Photos, Files, Links, Previews) only when they have content and only when there are two or more, zero counts hidden, "Progress · 3 of 4 done" row; no "N tasks · N references"; phone-local workspace name.
- Result viewer: subtitle "PDF · 3 pages · 12:38" (time as the app prints it), version behind "Details", no status chip; PDF edge to edge on dark with page shadows and page count; share icon next to close; action bar on the composer band.
- Location: centred spinner with "Finding your location…"; on denial "Location is off for orch" + Open Settings + Try again.
- Voice: real length counting down while playing; same filled play button for sent and received; failed audio shows a retry button; received audio has an adjustable VoiceOver scrubber; speed button kept.
- Add sheet: "Add to chat" (sentence case), close button only (no grabber), Camera hidden when there is none.
- Review fixes: info and viewer changes now live in round3b.js / visual-challenge.js (the screens that actually render); dead edits in app.js / flows.js removed. Share shown for links and web pages too. Jump flags (No camera, Location off) are no longer saved and reset on navigation.
- Mockup jumps: Voice › "Audio not available" (shows "Audio not available" with a retry button), Media › "No camera", Media › "Location off".

- Workspace badges show the picked icon and colour (Pilatus wallet/amber, Home house/teal) in the chats list, workspace screen and Conversation info; Rigi has no pick: letter + Automatic colour. Styles and the override live in `look.css` / `look.js`.

# Info tabs (TestFlight 10 + 14, 7 Nov)
- Conversation info: the four tabs sit in one row with one-line labels (Photos, Files, References, Artifacts); the count is a small badge, shown only when there is something. With large text the row scrolls sideways instead of wrapping.
- Removed the "Voice & reply language" row from Conversation info: Settings > Voice keeps Swiss German, and replies follow the language the person spoke.

# Round 5
- Grouped workspace topics by Working / Waiting / Review / Backlog with Done collapsed; renamed Links to References with URL, ticket, artifact and plain file-path rows. Added static `statuses-references.html` review screens.
- Workspace screen shows Done only once (owner 2A): the "Done (n)" toggle with the finished chats directly under it, no second "Done" header (and none for Stopped / Didn't work; the row chip says which).
- Words (owner 6A): groups and chips read Needs you / Working / Ready for review / Not started / Done (n), in that order; starting chip "Getting started…". "Waiting on you", "Waiting for your answer", "Check this", "Backlog" and "Review" are gone from the phone.
- Wording (owner 5A/10A): "Needs you" replaces "Waiting on you" / "Waiting for your answer" (filter chip, status chip, question label); chat list count reads "1 needs you" / "2 need you".
- Removed all bottom-tab rendering, styles, badges and reserved space; Chats is the only root.
- Added a matching 44 pt Settings gear at top-left; Settings pushes and Back returns to Chats.
- Removed asleep banners; headers and workspace rows share five-minute online and dated last-seen presence.
- Kept composer notes; relay receipt shows one check while asleep and two after computer delivery.
- Rebuilt Conversation info with 16 pt insets, centered profile, separate Summary/language groups and spaced media control.
- Applied shared grouped spacing and fixed page targeting during consecutive navigation pushes.
- Verified all 39 review entries at 393/375 px in Default/L/XL (234 checks): no overflow, blank screens or runtime errors; focused interactions passed.
- Round 5b: replaced Chats row presence text with a 10 pt avatar dot and 2 pt row-colour ring, shared with the workspace picker; compact rows checked at 393/375 px.

# Archive (lane AR, 7 Nov)
- New `archive.html`: swipe left on a chat = [Delete][Archive] with Undo toast, plain Delete confirmation (phone copy only), Archived list (move back by swipe, button or menu), Settings > Chats auto-archive 3/7/14/30 days. Phone-local, no contract change.
- New `mobile-mode.html`: the Mobile mode banner in its three states (on, can't reach, muted).

## Owner TestFlight round 1
- Kept Settings > Preferences > Voice wired to the existing Voice screen.
- Conversation info now has single-line Photos, Files, Links and Artifacts tabs with small count badges and horizontal scrolling at larger text sizes. Removed its Voice & reply language row.
- The + sheet contains only Camera, Photos, File and Location in one compact row. Location preview now has a secondary Open in Maps button above Share current location; chat location cards retain Open in Maps.
- Extended the header surface through the status bar / Dynamic Island area and added top breathing room. The composer floats with an 8 px inset and 26 px corners at the bottom of the chat, above the native keyboard when opened on a phone.
- Standardized app CSS radii: small 8, medium 14, large 22, extra-large 26, pill 999 px, and avatars at 30%. Cards/inputs use medium, bubbles large, sheets extra-large top corners; inset segmented controls subtract their padding from the outer radius. Device-frame and illustration geometry is unchanged.
- Validation: opened index.html directly with a headless browser; Voice navigation, Default/L/XL tabs at 375/393 px, share/location actions and header/composer geometry passed with no JavaScript errors. Native keyboard appearance still requires an on-device check.

## 11 Nov visual challenge

Added Chats Groups, open / sent / read-only group rooms and Done groups. Redrew PIL-12 info to the shipped layout, with collapsible agent / job Results, one dated label per card, fitted previews, counted text tabs and right-aligned numeric cells. Replaced the publishing question demo with a Result artifact and Accept / Ask for changes bar; finished work without a question keeps Ready for review and no bar. Standardized tasks and References. All new states have right-panel jumps and connected in-phone navigation; existing question kinds remain available.

11 Nov: helper wording

12 Nov phone UX, batch 2: one onboarding screen (Scan QR code, Paste link, Get an invitation steps, Try a demo); Add workspace sheet says Join this workspace? with Connection details, one Add button, Use a different link / Use a new invitation; Settings shows the real connection state and a short version line; workspace Notifications row (On / Muted until …) with 1 hour, Until tomorrow, Until I turn it on; Voice caption as section footer and budget labelled USD; scanner explains denied camera.

12 Nov phone UX, batch 2 review fixes: Add this workspace? (one verb, Add); expired invitation says create a new one in orch on your computer; Use a different link returns to the start screen during onboarding; Try a demo marked debug only; check-connection toast says Connected; Connection row sits under Your workspaces with no Details sheet; Voice is one block (Voice replies menu row, I speak Swiss German, footer) plus one Voice budget block (Monthly limit (USD)); mute ends read 8:00 / tomorrow 8:00 / weekday / date; archive footer "Finished chats move to Archived after a while. A new message brings them back."
12 Nov phone UX, batch 1: chats list. Removed the summary strip and its NEW pill; a busy workspace row says "Working…". Pinned Needs your OK shows at most 3 (each with its workspace avatar and name), then "See all (n)" opens the filter. Titles are one line (two at XL text). Unread / Needs your OK filters also apply to groups. "Earlier" link is now a "Finished groups" row with a count. Avatars no longer use the status colours (amber, teal, green). Workspace screen: Chat card in the same margins with one status line; "Done" is a plain disclosure row with a count.

12 Nov phone UX, batch 1 review: an unread reply now shows instead of "Working…" on a workspace row and on the Chat card; the Chat card shows the last message or "X is working…" like the app. "Working…" counts only started topics with status Working. Groups follow the Unread / Needs your OK filters. "Finished groups" shows only when there are finished groups (helper-chat days stay under each chat's "Earlier").

12 Nov phone UX, batch 6: group room. Header subtitle lists the members ("Finance, Home, Bank"); the topic link moved into the members (info) sheet as "Open the Finance topic". First pill: "Finance started this group". Members sheet: "You" with an avatar and "Owner" under it, "Started the group" as a subtitle, one note behind an i icon ("What members see") ending in a full stop. Group approval card: a choice waits out the same 5-second undo window as topic answers ("Always · sent in a moment" + Undo). A card this phone cannot answer links to the member's topic when it is paired here, else says "Only the owner of Bank can answer this, on their phone." The room opens at an open approval card, above the composer.

12 Nov phone UX, batch 6 review: the room opens at an open approval card without marking the messages below it read (Jump to latest keeps its count). New states "Group · answer in Bank" ("Answer in Bank ›") and "Group · answer on another phone" ("Only someone with Bank on their phone can answer this."). The info sheet is titled "Group info"; the topic sheet "Finance topic"; "You" has a person avatar as in the app. Undo reads "Undo Always" to VoiceOver; an offline answer shows "Always · waiting to send" (app).
12 Nov phone UX, batch 5: question cards. Options are full-width rows stacked vertically (no caps; "Recommended" is a small tag above its option, not inside the button); a one-line plain context shows when the agent gives one. Undo line reads "Sending in 5 s · Undo" as text (also with Reduced motion; the ring is extra). Answered elsewhere: the chip shows only the value ("✓ Blue") and a muted "Answered on your computer"; the server error text is never shown.
12 Nov phone UX, batch 5 (review fixes): option words keep their capitals (JSON, NULL); only when every option on a card is shouted ("DATE" / "TIMESTAMP") do they read in sentence case, and known acronyms stay. The context line wraps to up to 3 lines (the "Marketing costs" question shows one now). The countdown counts from the tap, so it does not restart when you scroll back. "Answered on your computer" with no known value shows no empty "✓". The old "Suggested" in-button label is removed. P54 is PARTIAL: undo covers single question cards only; group and persistent-permission approvals still send at once, and there is no explicit-confirm option and no way to change the timing.
## 12 Nov phone UX, batch 3: topic chat

Topic header: plain icons of one size; the subtitle shows the status (Working green, Needs your OK amber, Done grey) or the helper's presence, never the network. Steps row "2 of 5 steps done", shown from 1 step on ("1 step" / "1 step · done"). "N questions" banner only with 2+ open questions. Own bubbles filled, time and ticks inline; photos edge to edge with the time on a dark backing. No "Working" or "Waiting · will send when online" caption (the clock and the banner say it). General: "Today · fresh start ⓘ" separator explains what the helper forgets.

12 Nov phone UX, batch 3 review: the status reads "Ready for review" and Stopped / Didn't work in red; no status while an open question card says it. "N questions" banner skips stale questions. "Today · fresh start ⓘ" only when earlier days exist. A queued own message shows "Waiting ◷" when there is no offline banner. Own bubbles #1d5446 with stamp #bfcccb (5.3:1). A failed picture retries on a tap instead of opening.

## 12 Nov phone UX, batch 7: wording and Dynamic Type

One word, "topic", for a work thread: "Make topic", "Making topic…", "Topic made", "Couldn't make the topic", "Topic started: …", "Updates and results show up in this topic.", archive delete text "The topic and its history…", topic header info button "Topic info" (General keeps "Chat info"). No "Mobile mode" / "Send questions to my phone" on screen: the banner reads "You're away from <computer> · questions come to your phone" (muted: "You're away from <computer> · questions muted"); it wraps to 2 lines (more at accessibility sizes) instead of shrinking. At accessibility text sizes chat and workspace headers show the title on up to 2 lines and drop the subtitle; the chat header stops growing at AX2 so it is not clipped (not mocked: the mockup has no large-text mode). VoiceOver: unread badge "3 unread", amber count "1 question needs your OK" / "3 questions need your OK", workspace badge "Workspace icon, online" / "last seen 14:02" / "not reachable" (computer never seen) / "offline" (no connection), updated with the dot every minute.

21 Nov team chat step 1 (ORCH-1169, owner q3): the ticket chat mockup shows the box to write as in the app (+ for photo, camera, file, place; the microphone) and the info button; new screen 4 shows sent attachments and the chat's info with Photos, Files, Links and Previews.

## 21 Nov team chat step 2 in the app (ORCH-1175)

New page `team-chat.html`: in a ticket chat a strip under the title names who is in it (“Pilatus, Sales and Bank”) with + Add. Add opens a sheet with the Workspaces list (your workspaces on this phone that are not in the chat yet) and the line “They see this ticket and the earlier messages in this chat, including places, voice notes and file names. If you remove them later, what they already got stays with them.” Messages from another workspace carry “Helper · Sales” and its mark. The helper’s ask is a plain Add / Not now card. Chat info lists each workspace with “Added by you · 4 Nov” / “Added by Pilatus · 4 Nov”, “older orch” for a workspace on an older version, and “Adding…” until a workspace you asked for joined. An older relay: “Adding from the phone is not ready yet. Add it on the computer.”

## 25 Nov fingerprint text size (ORCH-2128)

The fingerprint to compare (Accept card on a workspace chat, "This phone" in Settings) is monospaced and follows the phone's text size like the words around it (15 pt at the default size). At accessibility sizes it wraps between groups of four, stays selectable as one value, and VoiceOver reads the whole value. Not mocked: the mockup has no large-text mode and no fingerprint screen.
## 25 Nov who replaces an invitation (ORCH-2129)

Setup and Add workspace no longer send a recipient to orch on their own computer. The hint says "Ask the person who set up orch for you to send an invitation."; the steps behind it are titled "If you are the admin" and name the relay admin page and Add phone. An expired, used or unknown link says "… Ask the person who invited you for a new one." (the same words as the relay's error), and so does a link that does not look right.

## 25 Nov voice play button says its next action (ORCH-2064)

The play button on a sent voice memo and on a spoken reply is named for what a tap does and matches its symbol: “Play voice message, 0:18” or “Pause voice message, 0:18”, the length kept in every state. The state (Playing, Paused, Listened, Loading) is a separate value that changes only with the state, never with the time. Starting another message resets the earlier one to Play. The position slider is named “Voice message position”, as in the app. Unavailable audio keeps “Audio not available, try again”.

## 8 Dec answers show at once (ORCH-3434)

A tapped answer shows at once and is checked with the relay in the back. The card says where it is: the undo row
first, then "Sending…", "✓ Sent" when the relay has it and "✓✓ Accepted" once the workspace wrote in that chat
again. Offline it reads "Waiting to send"; refused it reads "Not sent" with Retry and Discard (Discard brings the
choices back). Taps give a light haptic, Sent a success haptic, Not sent a warning. The mockup's answered line shows
"· Sent".

## 8 Dec chat media and helper text (ORCH-3434, accepted on the decision page)

The app now draws what `phone/` already shows: pictures of one message in a grid (1 large, 2 side by side, 3 as one over two, 4 as two by two, "+N" on the fourth from 5 on); a tap opens a full-screen viewer that swipes through all of them ("2 of 6", Share, Close). File cards say what a file is before the tap: the extension in the tile (PY, PDF, ZIP) and "Code · 4 KB · opens in the app" / "PDF · 1.8 MB"; a tap loads with a bar ("38 MB · Downloading 40%", a second tap stops) and opens it. Code and text files open as text in the app. New, drawn in the decision-page drafts (`media-after`, `files-after`, `text-after`) and not in `phone/` yet: a video plays in the chat (poster with play and its length, a ring while it loads) and can be sent from Photos or filmed with the camera; a picture or file that is uploading shows a ring with its percent, a tap on the ring stops it and the message is not sent; a voice note or audio file from the workspace plays like your own recordings; every helper message is formatted like the workspace chat (bold, lists, code) and a bare web address is a link.

## 9 Dec titles first, the full ticket when it is opened (ORCH-3541, owner pick B1)

The list of tickets arrives as light rows (title, status, last line), so the app is ready in seconds after a busy
day. Opening a ticket asks its computer for the full page: while it comes and the phone has no page yet, a thin strip
under the header reads "Loading…" (muted, the offline banner's shape); when the computer does not answer within 30
seconds it reads "Computer not reachable" (warning colour), or "Computer not reachable. This is the last copy." when an
older page is shown. Info → Files lists every file of the ticket: the ones the phone may get download when tapped, the
others (PDF, Office, zip, a file the secret check cannot read) show as a row with a computer icon, the name and "On the
computer only. Open it on the dashboard." — never a download.

## 25 Dec Spaces on the phone (ORCH-4228, owner pick A of three drafts)

A workspace's open Spaces sit on top of its screen, before its chats: icon, name, what waits ("2 waiting", "3 helpers
working", "Nothing waits", "Computer not reachable") and the goal. A Space opens with its goal and counts and two parts
side by side: **Chat**, the one chat with its lead helper, with reports ("Finished") and the questions of its tickets as
cards, and **Needs you**, the same cards as the Needs you place, only of this Space. "Write your own" goes to the message
box of the Chat part. On Needs you a question names its Space instead of its key. To-dos, notes and files of a Space are
not on the phone. A Space of an older workspace keeps its one row of questions among the chats.

## 26 Dec Read all and Hide on this phone (ORCH-6215)

A swipe to the left on a workspace shows two buttons: **Read all** (every chat of it is read, with Undo for a few
seconds) and **Hide** (on this phone only). A long press offers the same two. A hidden workspace is gone from Workspaces,
Needs you, Tickets, the search, the counts and the notifications of this phone; "2 hidden on this phone" at the end of
the list opens to say what hiding does and brings each one back with Show. All hidden: the line is open. In the web app
the same two are in the ⋯ of a chat row, "Hide in this browser".

## 26 Dec a strict walk through the app (ORCH-6217)

No new look. A ticket is called **Ticket** on every screen, as the tab and docs/wording.md say ("topic" of 12 Nov is
gone: New ticket, Ticket started, Make ticket, Ticket info). A link to another ticket opens in the tab the person is in,
and Back returns to where it was tapped. Tickets > Recent goes on to the oldest one when its end is reached. Before the
first load came no screen says that nothing waits: it shows the reason with Try again, or a spinner. An address in your
own message can be tapped (underlined). A long press on a message offers Reply. A result on Needs you says when it came.
A long chat shows only the rows on screen, and a text just sent is never left under the message box. A workspace row
that says "Needs your OK" names the ticket that asks. Found tickets come newest first. One clock everywhere: 09:31. A
text of three short lines is no longer folded.

## 26 Dec General chat (ORCH-6216, owner: "fast, permanent and consistent")

"Your helper" is **General chat**: the first row of its workspace, always there (no Archive, no Delete). The chat is
titled "General chat" with "<workspace> · Online" under it and runs over all its days; a day line stands between them.
It opens at its newest message from what the phone kept, also without a connection, and older messages join at the top
while scrolling. With "Archive old chats automatically" on, messages older than the setting (3, 7, 14 or 30 days) stand
behind a row at the top, **Older messages** with their number; the clock in the header opens the same list, and its
search reads every day. The newest own text says its state in a word: Waiting, Sent, Delivered (the computer has it),
Read (a helper has it); "is working…" shows only while a helper has it.

## 26 Dec Where Hide, General chat and the walk meet (ORCH-6217)

- Hiding a workspace hides its General chat too: it is in no list, no search and no count until the workspace is back.
- A General chat with only old messages says so and offers **Older messages**; it is never an empty screen.
- A search hit in an archived General message opens that day under Older messages. A ticket link there opens in the
  same sheet, and Back returns to the day.
- Web app: **New ticket** and **Start ticket** (was: New topic). "Nothing here yet" shows only when nothing older waits.
- The arrow to the newest message goes away at the end of a very long General chat too, and what is there counts as read.

## 26 Dec Tickets by day, and New ticket at the thumb (ORCH-6217, owner's pick "both")

- Under Pinned the tickets stand by the day of their last change: Today, Yesterday, then "Mon 21 Dec". "Recent" is gone.
- A row: title with the time at the right, key and workspace, then the state with a dot in its colour (the same colours as
  everywhere: Working green, Needs your OK and Ready for review amber, Stopped red, the others grey).
- A round button at the thumb starts a ticket. The new chat opens in Tickets, and Back returns to the list. It is away
  while searching.

## 26 Dec Four small things: waiting, links, videos, answers with a file (ORCH-6276, ORCH-6277, ORCH-6291)

- A ticket says **Needs your OK** only while a question or request is open for the person. One that waits for a time, another
  ticket or a pull request says **Waiting**, in grey, and stands below the ones at work.
- The page over the chat that a link opens has a readable site name: from iOS 26 on its bar takes its colour from the page.
- A workspace's page shows the workspace's name in the bar beside the back button, as the mockup does. The large name under the
  bar was never drawn on iOS 26.
- A video or a sound can be marked **Looks good** once it is there. A file that can only be handed on has no such button.
- After an answer both the phone and the web app say "Answered on the phone · sent" (was: "from the relay") until the
  workspace confirms, then "<workspace> is working…" (the dashboard said "is thinking…").
- **+** works while answering in own words: up to 10 pictures or files stand above the box, each with a remove button. They go
  first; the answer names them ("See pot.jpg") and leaves only when they have arrived.

## 27 Dec Reading empties Needs you (ORCH-6352)

**Read all** on a workspace, and the new **Mark as read** on a ticket (under its entry on Needs you, and in the long press
of its row), take its entries off Needs you and out of the red number. Nothing is answered: the question stands in the
ticket with its buttons, and on the computer. Undo brings them back. A new or changed question comes back by itself.
At the end of Needs you one quiet line, "2 read, still open", shows them again. Only opening a ticket takes nothing away.

## 27 Dec A filter on Tickets that stays (ORCH-6353)

On top of Tickets: **All, Active, Needs you**, and a menu with the workspaces (one, several or all). The last choice is
there after a restart; there is no setting for it. Active leaves out Done and Won't do. When the filter leaves nothing,
the page says which filter hides how many tickets, with **Show all tickets**. The search looks through every ticket,
also in a workspace hidden on this phone, and says so on the row ("hidden on this phone").

## 27 Dec What you answered to a result stays in the chat (ORCH-6358)

- **Accept** leaves one quiet line in the ticket's chat: "✓ You accepted this · 09:35". **Ask for changes** leaves your
  words as your own message. Both are there after a restart, and never twice. Only what this phone answered is shown.
- **The top of the ticket** says "✓ Accepted" right after Accept, until the computer answers (ORCH-6383). The web app too.
- **Search** goes by words: "customer bern" finds "Reply to the customer in Bern". Every word must be there, in any order;
  capitals and accents do not matter. It is the computers' rule.
- **Largest letters:** "Workspaces" gets smaller instead of breaking; the workspaces on New ticket stand one under the other
  when a word of a name does not fit.
- **A question in a chat** ends in one row, as on Needs you: Write your own, Discard, the date. One under the other only
  when the letters are too large.
- **Settings:** every heading in sentence case ("Preferences").
- The relay web app keeps the same line and message in the ticket chat (`relay/web-app/ticket-accepted.html`).

## 27 Dec Needs you as one walk (ORCH-6361)

- **Accept on the card:** a result that is one picture or one page stands on its card (`#/needs?one`), large enough to
  check. A tap opens it in full. **Accept** goes out after 5 seconds; Undo takes it back until then, also when the app is
  closed meanwhile. A page longer than the card, or one with more pages, says **Open in full** first. Several files, a PDF
  or a web link keep **Open the result**.
- **On to the next:** after an answer in a chat a bar above the message box names the next one that needs you. **Next**
  opens it, the X closes the bar.
- **Nothing needs you** (`#/needs?nothing`): what is worked on now with its step, and what was finished today, three of each
  at most. "Computer not reachable" stands in place of the step. When there is nothing at all, only the one line.
- **Why an answer is suggested:** "Suggested: TIMESTAMP. The old files carry a time of day." No reason, no line.
- The relay web app has the same (`relay/web-app/needs-result.html`, `ticket-next.html`, `needs-nothing.html`), without the
  5 seconds of Undo: closing the browser tab would lose the answer.

## 27 Dec A computer that is not reachable, the head of a ticket, the Inbox bar, short Settings (ORCH-6362, the owner's picks of ORCH-6354)
- **Tickets:** a working ticket says its step, "Working · step 2 of 4: Read the export file". Its computer is not reachable: "Computer not reachable" in amber instead. Other tickets as before.
- **In the ticket:** "Computer not reachable · Home" under the title, and above the message box "Not reachable since 05:57. It reads your text when it is back." The banner is gone. A finished ticket keeps "Done". While it is not reachable nothing says Working: the button top right reads **Stop**, and Chat info and the chats of the workspace say "Computer not reachable" too.
- **The title** of a ticket takes two lines. The row "In this chat …" with **Add** comes only when a second workspace takes part; **Add to this chat** is always in Chat info.
- **Files and links · 7** stands in the row with the steps and opens everything of the ticket, newest first (the screen Media, links and files, first tab **All**). Nothing shared: no button. No steps: the row has only this button.
- **Inbox:** with items picked, only the bar at the bottom has buttons, and it names the ticket: "2 picked, for PIL-412 Kitchen offer Meier". New ticket and Delete are behind its "…".
- **Settings** fits on one screen: "9 workspaces" / "8 online · Home not reachable" opens the list, **Security** opens Accepted workspaces only and the fingerprint.
- The relay web app: the same in its list and ticket (`relay/web-app/ticket-not-reachable.html`), Add as an icon in the head, and the workspaces of Settings behind one line.

## 27 Dec Dashboard and pinned pages above the chats (ORCH-6216, owner: "feels a bit out of place")

On a workspace's screen the row with Dashboard and the pinned pages stands right under the header, above General chat,
as the mockup already draws it. It never stands between General chat and the other chats. General chat stays the first
chat.

## 28 Dec Send the smoothness report after a freeze (ORCH-4240, test builds only)

**Settings**, at the end under "Test build" (only in TestFlight builds, so not drawn in the mockup): below "Share smoothness
report" the switch **Send it after a freeze**, off until the person turns it on, with "At most once a day, to the Inbox of
Marketing, through your relay." On, with more than one workspace, a line **Workspace** picks which one.

## 28 Dec Small faults of the full test (ORCH-6552)

Nothing new on a page; what was wrong now follows what the mockup already says.
- **Search:** a ticket shows the same unread number as in its workspace, and its line starts "Today", not "today".
- **A new ticket that still starts** says "Getting started…" once in its row. Its info button comes with the ticket (before,
  it opened General chat's info).
- **Numbered lists** go on after a line in between (1., 2., 3.), they no longer start at 1 again.
- **Groups:** an answer the server did not take says "Not sent · Try again" on the card, as in every other chat. A group that
  is not on this phone has the round back button.
- **Older messages:** "Finished groups" stands on the same ground as the days.
- **Largest letters:** the letter of a badge grows with the text and stays inside its badge, slim rows of Workspaces and
  "Muted until …" are there in full, the caption of an Inbox tile stops growing before a word breaks.
  The icons in round buttons and at the start of a row stop growing with their button. Settings, Voice: a menu keeps its
  words on one line, under its name when both do not fit. New ticket by voice scrolls, so Edit shows the words.
- **Result viewer:** Cancel takes the pins off a PDF too. "Details" is as large as a finger.

## 31 Dec A group opens at its open question (ORCH-6821)

Nothing new at the usual text sizes: the group opens at the open question, as the mockup already does.
- **Largest letters** (the accessibility sizes, not drawn in the mockup): "Allow once", "Always" and "No" stand one under
  the other, so no word breaks. The group opens with the question at the top, because the card is higher than the screen.
- The whole button takes a tap, not only its word.
