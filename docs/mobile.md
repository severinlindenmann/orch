# orch-mobile

## What it does
iPhone app that talks only to orch-relay. Get a push when a workspace asks a question, answer with one tap,
send text or voice to a workspace inbox. Set up by opening the pairing link or QR code from the relay portal.

## Tech stack
Swift 6, SwiftUI, iOS 18+. Apple frameworks only: `Speech` (on-device speech to text), `AVFoundation` (mic),
`UserNotifications` + APNs, `Security` (Keychain for the token), `URLSession`. UI reuses the orch core mobile screens and the orch colours.

## Folder layout
```
mobile/
  project.yml            the project; `xcodegen generate` makes OrchMobile.xcodeproj from it (not in git)
  OrchMobile/{App.swift, RelayClient.swift, Pairing.swift, Push.swift, Voice.swift, Outbox.swift, Views/…, Theme.swift, …}
  OrchNotify/            notification extension
  OrchShare/             share sheet extension (send files and links from other apps)
  OrchMobileTests/       unit tests (client, pairing link parsing, models)
  OrchMobileUITests/     XCUITest click-through
  scripts/               TestFlight upload, push checks
```

## Screens and endpoints
| Screen | Endpoint (`contracts/relay-api.md`) |
|---|---|
| Sign in (the relay's address, then name, password and a code on the relay's own page) → workspaces → allow notifications | `POST /v1/phone/signin`, `POST /v1/phone/signin/token`, `POST /v1/phone/push` |
| Chats: every workspace, its tickets and group chats as conversations (messages, files, voice notes, open questions); a ticket's chat opens the ticket's page, loaded from its workspace; people and other workspaces can be in a chat; the search also asks the computers that are on for older tickets and names one that is off | `GET /v1/phone/workspaces`, `GET /v1/feed`, `GET /v1/feed/live`, `POST /v1/feed/messages`, `POST /v1/phone/blobs` |
| Media, links and files of a ticket (ORCH-5924, ORCH-5925): every file of the ticket. One that is only on the computer is fetched when its name is tapped (here or in a message) and opens: pictures, PDF, text, video and sound in the app, an Office file or a zip goes on to another app. One that may hold a password stays on the computer and says so. An older relay or an older orch on the computer cannot send single files yet; the viewer says which of the two needs the update (`AppModel+File.swift`) | `POST /v1/phone/send` with `load` and `load_file`, `GET /v1/phone/blobs/<id>` |
| Web links (ORCH-5926): an address in a chat, a question, a ticket or its links opens as a page over the chat; Done returns to the same line, Safari is one tap away (`InAppLink.swift`) | – |
| Start (bottom bar Chats / Start, ORCH-3542): only workspaces with a dashboard or pins (ORCH-3999); each one's Publish pins as tiles, two to a row (a shared file opens in the app's viewer, an app in the in-app browser) and a Dashboard button beside its name at the address the relay admin set, signed in the normal way there; a dot says if the dashboard answers from the phone (only that address, no sign-in data, no redirect followed, tried twice; checked again when Start shows, the app comes back or the network changes) | `GET /v1/phone/workspaces` (`pins`, `dashboard_url`) |
| Workspaces, a swipe to the left or a long press (ORCH-6215): **Read all** reads every chat of the workspace here at once, takes its notifications away, takes its entries off Needs you (ORCH-6352), and tells the person's other devices when the Undo (a few seconds) is over; without a connection, or after a restart, later. **Hide on this phone** takes it out of Workspaces, Needs you, Tickets, the counts and the notifications of this phone only (kept in `UserDefaults`, silenced by this phone's own mute, the mute from before comes back with Show). "2 hidden on this phone" at the end of the list opens them; all hidden, it is open. It is not `hidden` of the relay (ORCH-4525), which is the person's on every device (`HiddenHere.swift`, `ReadAll.swift`) | `PATCH /v1/phone/workspaces/<ws>` (`muted_until`), `POST /v1/feed/messages` (`read`), `PATCH /v1/phone/tickets/<ws>/<t>` |
| Needs you, **Mark as read** on a ticket (ORCH-6352; Read all does the same for a workspace): its open questions, results and requests leave Needs you and the red number on this phone. Nothing is answered; the ticket and the computer keep them open, and "2 read, still open" at the end of the list shows them. The phone keeps the entry's id and a stamp of its words (`UserDefaults`), so a new or changed question comes back. Opening a ticket marks its chat read, never its question (`NeedsRead.swift`) | `POST /v1/feed/messages` (`read`, for the chat) |
| Tickets, the filter (ORCH-6353): All, Active (without Done and Won't do) or Needs you, and which workspaces. The last choice stays on this phone. The search ignores it and also finds tickets of a workspace hidden here, and says so (`TicketFilter.swift`) | none |
| Needs you as one walk (ORCH-6361): a result that is one picture or page stands on its card and is accepted there; Accept waits 5 seconds for Undo, is kept in `UserDefaults` and goes out once, also after a restart, only while the result is still the one that was seen (`ResultLook.swift`, `HeldAccept.swift`). After an answer a bar in the chat names the next one. An empty list shows what is worked on and what was finished today (`WalkRules.swift`) | none |
| Why an answer is suggested (ORCH-6361): the helper's reason under the question; without one there is no line | `because` in the question (`contracts/message-standard.md`) |
| Questions: cards with options, recommended marked, one tap | `GET /v1/phone/questions`, `POST /v1/phone/answer` |
| An answer in own words with pictures or files (ORCH-6291, ORCH-6312): the files go as a message in the question's chat, the answer that names them right after. Both wait on the phone as one, also when the app is closed; not sent: Try again on the card. When the question closed first, the words come back into the message box | `POST /v1/phone/blobs`, `POST /v1/phone/send`, then the answer |
| Review cards: a draft, a result, a link, a choice or a plan to look at, with its files, answered on the card | the same as Questions, files from `GET /v1/phone/blobs/<id>` |
| Send: pick workspace, type or hold the mic, send | `POST /v1/phone/send` |
| What this phone answered to a result (ORCH-6358): "You accepted this" with the time, or the changes asked for as the person's own message, in the ticket's chat. The workspace sends neither back as a chat line, so the phone keeps the time with its lists (`ReviewRules.trace`) | none |
| Search on this phone (ORCH-6358): every word must be there, in any order, capitals and accents ignored, as the computers search (`SearchWords`) | none |
| A ticket's step and a computer that is not reachable (ORCH-6362): "Working · step 2 of 4: Read the export file" in the list, or "Computer not reachable"; in the ticket also since when. Not reachable = the workspace's last call was more than 5 minutes before the server's last answer, and the phone itself has a connection (`TicketStepWords`) | none: `last_seen` and the ticket's page |
| Files and links of a ticket (ORCH-6362): the button beside the steps counts and opens everything shared in it, each thing once, newest first (`SharedFiles`) | none |
| Settings: relay, workspaces (one line, the list behind it), Security (accepted workspaces only, fingerprint), sign out (deletes the token) | – |
| A new workspace: the relay admin gives the person a right on it, it shows up by itself | `GET /v1/phone/workspaces` |

| Stop a working helper (ORCH-5928): **Working ›** at the top of the ticket opens a sheet with what the helper does and **Stop**; then "Stopping…", "Stopped at 14:03" and **Continue** (it sends the text "Continue"). Computer off: "Will stop when the computer is back."; it stops only that run, never later work. Only who may start a ticket from the phone sees it; an older relay or workspace shows no pill | `GET /v1/feed`, `POST /v1/feed/messages` (`stop_ticket`) |

Push tap opens the question. Pull to refresh; no background polling.

## Answer on the notification (ORCH-5927)
A plain question with two or three short options (28 letters at most each) carries them as buttons on its notification; hold it to
see them. iOS asks for Face ID or the code first. The notification then says **Answered: Friday** / "Tap to take it back." for
8 seconds; after that the answer goes out and it says "<workspace> is told.". "Not sent" opens the question in the app. If iOS ends
the app before that, the answer goes out the next time the app runs. Any other question (long or many options, details to read, a
permission, a review) has no buttons and opens the app. The options come only from the question the workspace itself wrote and
the phone checked. The web app's notifications have no answer buttons: a browser cannot ask who holds the computer.

## Voice input
The mic records m4a (`OrchMobile/Voice.swift`), `POST /v1/phone/transcribe` (`Content-Type: audio/m4a`, max 2 min at a time: a longer recording goes in pieces, `VoicePieces`), show the returned `text` in the field so the person can edit it before sending. A voice note of a share or an Inbox drop is written down by the app before the drop message goes (`DropWords`): the words stand in the message's text, long ones whole in `Voice note words.txt`.
On `503 transcription_off` or no network the phone's own speech recognition writes the text; on `502` or `429` the app says to try again. The relay sends the audio to our own transcription service; its key never reaches the phone.

## Data storage
Token and phone id in the Keychain. Messages that wait to be sent (`Outbox.swift`) and the last rows of the lists
(`LocalSnapshot.swift`) are files on the phone, so the app opens and takes messages offline; everything else comes from the relay.
The Keychain item is this device only (no backup, no iCloud Keychain) and is updated in place. The token goes only to an
`https` relay (plain `http` just to this device's own loopback, for the Simulator e2e), and a redirect that leaves the relay
is not followed. An invitation link taken from the clipboard is removed from it (the code works once).
Only a Keychain answer of "no such item" counts as signed out (queue and last rows are cleared). Any other failed read
(e.g. the phone is still locked after a restart) keeps the queue and the last rows, shows "orch can't read this phone's
sign-in right now", and reads again on the next refresh or return to the app. Pairing finishes only after the token is
saved; a failed save stops setup and asks for a new invitation.

## Tests
- T0: `xcodebuild test -scheme OrchMobile -only-testing:OrchMobileTests/RelayClientTests -destination 'platform=iOS Simulator,name=iPhone 16'`.
- Unit tests decode every `contracts/examples/message/*` example. UI tests run against a local relay binary (`relay/`, temp dir);
  push is simulated with `xcrun simctl push`.
- CI: `mobile/**`, `contracts/**` on a macOS runner.

## Install
TestFlight: `.github/workflows/testflight.yml` (by hand or a tag `mobile-v*`) builds and uploads the app; details in
`mobile/scripts/README-testflight.md`. For development, an Xcode build to the Simulator. The APNs key stays on the VPS.
Smoothness budgets: `mobile/OrchMobileTests/PerfBudgets.swift` caps the counted work of each everyday moment; CI fails over it.
Each phone release: run the feel check (`mobile/scripts/feel-check.txt`, also in "What to test") on the TestFlight build.

## Not included
Android, iPad layout, more than one relay per phone.
