# orch Companion (Mac)
The app in the Mac menu bar that "records your calls for Meetings" (ORCH-1195). One app for the computer; add-ons
that are turned on ask it for jobs. Windows comes later (`companion/windows/`).

Step 2 job: notice a call. It reads which processes use the microphone (Core Audio process objects, macOS 14.2+, no
permission needed) and counts a call when Teams (`com.microsoft.teams2`, `com.microsoft.teams`) holds the
microphone for 3 s; the call ends 8 s after Teams last held it (mute in Teams keeps the microphone running).

It talks to orch only through files in its own folder `~/Library/Application Support/orch Companion/` (0700):
- `now.json` (0600): `{"v":1,"state":"inactive|idle|call","app","observed_since","updated","instance","pid"}`,
  written on each change and every 15 s. A reader treats `updated` older than 45 s as "not running".
- `wanted/<id>.json`: a workspace that wants calls renews its file on each look (Personal's orch Companion way
  in). With no file younger than 2 min Companion does nothing ("inactive"); files older than a day are removed.

Since ORCH-1722 (owner's overhaul of 30 Nov 2026, draft C "Card first"): Companion watches for calls by itself
while "Ask when a call starts" is on in its menu (on by default); a workspace no longer has to want calls first.
Call apps: Teams, Zoom, Webex, FaceTime, Slack, Discord, WhatsApp (a helper process counts for its app). Browsers
(Chrome, Arc, Safari, Edge, Firefox, Brave) count too: when the front tab's title names Google Meet, Teams, Zoom or
Webex (read through the Mac's Automation permission, only the title, at most every 10 s) the card says "Record
this Google Meet call in Chrome?", otherwise "Chrome is using your microphone. Record this call?"; "Not today for
Chrome" keeps that browser quiet until midnight. A call ends 30 s after the microphone was last used (8 s with
`--fake-input`). The question is a card at the top right (`card.swift`): never takes the focus, left out of screen
sharing (sharingType none), "For" = a workspace that takes meetings or "Only this Mac", "Ticket" opens a search of
that workspace's open tickets only after a click (`orch workspace companion tickets`, key and title only) or "Make a
new ticket after the call"; the choice is kept as `recordings/<id>/ticket.json`. Return and Esc mean "Not this
time". With no workspace that takes meetings it offers "Record and keep it on this Mac".

After a call: once the transcript is done it is also written as `recordings/<id>/transcript.md` (0600, Markdown,
`meetings.swift`).

Meeting names (ORCH-3432, `calendar.swift`): with "Name meetings from my calendar" on in Settings (off until the
person turns it on; the Mac then asks for calendar access once, entitlement `personal-information.calendars`), a
finished recording is matched once to the calendar event at its time (not all-day, at least 5 minutes or half the
call overlapping, the most overlap wins, on a tie the one with people) and `recordings/<id>/meeting.json` keeps the
event's title and the names of the people invited (organizer first; never addresses, notes, places or links; at
most 50 names). The menu, Recordings, the Transcript ready card, a new ticket and `transcript.md` ("People
invited: …") then use that title instead of "Teams call". A transcript not yet on a ticket is written again with
the name; one already delivered stays as it is. Without a match only `{"looked": true}` is kept, so it is not
looked for again. Canceled and declined events, rooms, resources and groups are left out. Turning the switch on
names the recordings already on this Mac the same way (each once).

Always send this meeting to … (ORCH-3432 feature 6, `rules.swift`): when a meeting from the calendar starts (the
event running now or starting within 10 minutes; needs "Name meetings from my calendar"), the card names it ("Record
“Jour fixe”?") and offers "Always for this meeting" under For and Ticket. Ticked when everyone agreed, it keeps a
rule in `rules.json` (0600; the title, the series of a repeating event as a short hash of the calendar's id, the
workspace and ticket or "a new ticket each time", at most 50). The next time the same meeting starts (same series,
or the same title in any case) the card starts on that workspace and ticket, ticked; the menu's "Yes, everyone
agreed" and Record Now use the rule too, so the transcript goes there without asking where. Everyone must still
agree each time. Unticked on the card the rule is dropped; "Only this Mac" once leaves it as it is.
`ticket.json` then carries `"rule": true` and Recordings says "· always for this meeting" in the line of where it
went. Settings lists one row per rule (the meeting, its ticket, a menu to send it to another workspace, Remove).

Summary and to-dos on the ticket (ORCH-3432 feature 5): with "Summary and to-dos on the ticket" on in Settings (on
unless turned off), a transcript that orch just put on a ticket gets `orch workspace companion summary`: the
workspace's own agent on its small model, no tools, reads the transcript already on the ticket and writes
`meeting-<id>-summary.md` there (a short summary, Decided, To-dos; secret scan; `orch pause` stops it). Companion keeps
the answer as `summary.json` and shows it in Recordings (Summary | Transcript); "Add to KEY" makes the to-dos ticket
checks (`orch workspace companion todos`), only on that click and each once. Off: nothing is asked, no cost. Older
recordings are never summarized afterwards; a summary that does not come is tried three times at most
(`summary-problem.json`).

The menu (ORCH-3432, draft A "Tidy menu" picked by the owner on 8 Dec 2026; before that ORCH-3045): a top line
with the icon that says what Companion does now ("Ready · asks when a call starts", "Not watching for calls",
"Recording" and what), during a call its answers (Yes, everyone agreed / Don't record / Ask Everyone Again / Stop
Recording), "Record Now" when nothing records (an in-person meeting: only this Mac's microphone, no call needed,
until Stop Recording; it goes to the workspace named in Settings like a call, and its transcript speaks of the
Room), one "Needs you" group (Try Again on a transcript that failed or waits, with its reason; Choose a Workspace
for a recording that waits for one), "Recent" with the newest 3 recordings (name, then when · how long · where it
went, both cut at a fixed width; a mark only for a problem or work in progress), "All Recordings…" (⌘R), "Ask When
a Call Starts", "Workspaces" (a submenu, only when orch is on this Mac), "Settings…" (⌘,) and Quit. While recording
the menu bar shows the red dot and the running time ("12:41"), paused the word Paused.

The icon is icon 2 "Listening ring" (owner's pick, 8 Dec 2026): the orch ring and dot with a small sound wave inside,
in Companion's amber. The app icon is `AppIcon.icns` (made from `icon/companion-app.svg` by `icon/make-icns.sh`); the
menu bar draws the one-colour version in `icon.swift` (a template image), with a red dot while recording.

Record Now shortcut ⌃⌥R (`hotkey.swift`, feature 2): from any app, Record Now, or Stop Recording while one runs.
It uses the Mac's hot key call, so it needs no extra permission; Settings can turn it off when another app uses the
same keys (the note then says so).

The Recordings window (`recordings.swift`, draft A "Two panes, tidy"): the list is grouped by day (Today, Yesterday,
the weekday within a week, Earlier); a row is the name (up to two lines) and one line (time · length · the one
thing to know: no transcript, transcript in progress, only on this Mac, else the app). The open recording shows its
name (wrapping, never widening the window), app · when · length · people, one line for where it went, the player
with playback speed (1×, 1.25×, 1.5×, 2×), and the transcript; a click on a transcript line plays the recording
from there (feature 3). A transcript that failed or waits shows one box with the reason, Try Again and Check
Connection. The toolbar holds Copy Transcript, Save a Copy…, "…" (Show in Finder, Delete…) and Search, which looks in
the names, the people and every transcript (feature 4) and shows the words around the first match under each hit.
Audio is decrypted in memory only, never written out.

The Settings window (`settings.swift`, draft A "One page, grouped"): one fixed-width page with a heading and a box
of rows per group. Calls: Ask when a call starts, Start orch Companion with my Mac, Name meetings from my calendar,
Record Now shortcut, Summary and to-dos on the ticket. Transcription: the service named by its address with a red or green dot, its problem in words
and Check Connection, then Address and Key (Save, Remove). Workspaces: one row per workspace (on this Mac or on
another computer) and Send new calls to. This Mac: Permissions (Open…) and the version with the update line and
Check Now; then Meetings That Always Go to One Place (feature 6). `--render-recordings out.png [--select N] [--search WORDS] [--dark]` and
`--render-settings out.png [--failing] [--dark]` draw them with long sample names.
When a ticket
was chosen on the card (or "Make a new ticket after the call") orch puts the transcript on it through
`orch workspace companion deliver` / `new-ticket` (secret scan, once per recording; `delivered.json` records it).
When a transcript becomes ready the "Transcript ready" card (draft C) shows Recorded / Delivered / Ticket and
offers Open, Put on a ticket… and Make a ticket while it has none (`--render-ready out.png` draws it).
"Check connection" (Settings) shows four lines without recording or starting anything: orch on this Mac, Microphone
and call sound, the transcription service (one GET of its `/v1/health`, no key), and each workspace that takes
meetings; `--check-connection [out.png]` prints them (and draws the card).
A paired workspace on another computer (relay, chosen on the card as "<name> (via <workspace here>)") gets the
transcript through `orch workspace companion send` once (`sent.json`). A failed delivery or send waits 1 min, 5 min,
30 min, then an hour before the next try.
A new ticket orch made is kept in `ticket.json` at once, so a later try after a failed delivery puts the transcript
on it and never makes a second one; the reason of a failed delivery is kept in `delivery-problem.json` and shown in
Recordings ("Not on Pilatus yet: …") until a try goes through (ORCH-3432). A transcript that goes to a workspace
on another computer does the same with `send-problem.json` ("Not sent to develop Mac yet: …", ORCH-5635). A call picked for several workspaces
waits while one of them is not running, rather than going to another one's transcription service.
`--deliver-once` runs one such round and prints each meeting (tests and support).

Step 3 job: everyone agrees. When a call starts it asks "Record this call in Teams?" (a small window at the top
right, and the same two answers in its menu). Only "Yes, everyone agreed" opens the gate (`mayRecord`); "Don't
record", closing the window or no answer records nothing, and the answer ends with the call. `now.json` carries
`consent` (asked, agreed, declined), `consent_at` and `may_record`.
When someone joins a running recorded call (ORCH-1501) it asks again ("Someone joined: record this call in
Teams?"; the menu item "Someone joined: ask again" says it, Core Audio cannot tell who is on a call). Until the
answer the recording is paused (`consent` asked, `paused` true, no audio kept); "Yes, everyone agreed" goes on in
the same recording, "Don't record" ends it, no answer keeps it paused to the end of the call. `info.json` lists the
`paused` spans; `--read-recording` shows each track's `gaps`.

A recording cut off mid-call (a quit, a crash, a shut lid) keeps `state` recording and no end. orch Companion
looks for such recordings on start and then once a minute, closes them as `stopped` with what was recorded, and
transcribes them like any other (ORCH-3028, ORCH-3047). The one it makes itself is named in `now.json`
(`recording_id`); a workspace shows "Being recorded." only for that one, while `now.json` is fresh, and says
"cut off" for any other open one.

Step 4 job: record. While the gate is open it records my microphone (track "me", AVAudioEngine) and the call
app's sound (track "others", a Core Audio process tap on the call app only) as 16 kHz mono into
`recordings/<id>/me.ocr` and `others.ocr`, written only encrypted (AES-256-GCM, a new key per recording kept in
the Keychain; format at the top of `record.swift`). The menu offers "Stop recording"; the icon is a red dot while
it records. Audio callbacks only copy samples; a slow disk or a write error stops the recording visibly.
`--read-recording <folder>` checks and reads a recording back (complete, cut off or broken).
When the microphone changes during a recording (another input, a headset going into call mode) the same recording
goes on with the new one; when the new one cannot be used after a few tries the recording ends by itself as
`stopped` ("the microphone could not be recorded"), both tracks are ended and the part so far gets its transcript.
It is never left as `recording`; one a crash left open is closed on the next start. Tests: `--fake-mic` with
`--headless` records the real microphone path on a fake device, and `<seconds> mic <hz>` lines in the
`--fake-input` file switch it (0: gone).

Step 5 job: install and stay current. The first start opens a window that explains the two Mac permissions in plain
words before the Mac asks (Microphone; Screen & System Audio Recording, of which it takes only the call app's
sound) and turns on "Start orch Companion with my Mac" (SMAppService; the person can turn it off there or later
under Permissions… in Settings). Updates: every 6 hours it looks for the newest `companion-vX.Y.Z` release of
this repo with `orch-Companion-X.Y.Z.zip`, and installs it only when all of this holds (ORCH-1497): Developer ID
signature of team `77D4THRYUN` with our bundle id, notarized; newer than the running app and the same version the
release names (never older); the release list, the download and every redirect are HTTPS to GitHub. It waits while a
call runs. An unsigned build never updates itself. The helper account can publish GitHub releases, so the signature
check is the barrier; the signing key is used only in the owner-run `release.sh` (it refuses to run in CI or a test
home). `--check-update <app>` says whether an app would be accepted; `release.sh` runs it on the stapled build.

This Mac, the actions (ORCH-4901): `macconnect.swift` hands a request that passed the workspace check, the rule and the
card to `macactions.swift`. Not there yet, each refused with its reason: messages (`mac.tell`, `no_card`: the framed
message card is missing), opening an app (`app_not_in_list`: there is no list the person fills), opening Word, Excel and PowerPoint files (`not_a_plain_document`: what they fetch from elsewhere
cannot be seen yet) and the front browser
tab in "What is open" (the Automation text in Info.plist says the address of a page is never read).

Build: `companion/mac/build.sh [out-dir]` (ad-hoc signed, for tests). Release: `companion/mac/release.sh` signs
with the Developer ID certificate (hardened runtime, `entitlements.plist`), notarizes with the App Store Connect
key, staples, and makes `orch-Companion-X.Y.Z.dmg` (what people download: open it, drag orch Companion to
Applications; layout in `dmg_settings.py`, background drawn by `dmg_background.py`, packed by `dmg.sh`) and
`orch-Companion-X.Y.Z.zip` (what the update downloads); both go on the release (`gh release create
companion-vX.Y.Z --latest=false`, so orch's own releases stay "Latest"). It also writes `companion-latest.json`,
the small file an installed Companion reads first: upload it last, to the fixed release `companion-latest`
(`gh release upload companion-latest companion-latest.json --clobber`), after the new release has its zip. A
download from github.com is not counted against GitHub's hourly limit for API asks without a sign-in, which a busy
Mac uses up. The app looks once a day (ORCH-3044); with the file read, the API's release list is asked at most once
a week, so a file that was not updated never hides a newer release for long. The list is asked at once when the
file is missing or broken; when GitHub refuses that ask, the file's answer stands ("Up to date"), and only when both
fail the menu says why (no internet, GitHub is busy, could not look) and tries again in an hour. Either way the signature check decides; the inputs come from Proton Pass and are listed at the top of the script.
Checks: `orch-companion --selftest` (call state machine), `--mac-selftest contracts/vectors` (This Mac: crypto, rules, sessions, and requests, cards, ticks and sign-in against a played relay, no network), `--diagnose [secs]` (every audio process with its bundle
id and microphone state: use it on a Mac with Teams to see which process holds the microphone in a call),
`--fake-audio` (two sine tones instead of microphone and tap), `--render-ask out.png` / `--render-setup out.png` (the question / the first-run window as a picture, never shown), `--headless --fake-input FILE` with lines
`<seconds> <bundle-id> on|off` or `<seconds> answer yes|no` or `<seconds> join` (tests; `ORCH_COMPANION_HOME` moves the
folder). The test is `workspace-addons/personal/tests/test_meetings_live.py`.
