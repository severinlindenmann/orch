# Browser add-on notes (ORCH-1494, watch only)

The owner's pick on ORCH-1341 ("Use A", pinch to zoom on the phone). Kit parts: `UI.browserView`, `UI.browserPeek`,
`.bview-beside` (browser.js / browser.css, gallery "The helper's browser, live"). `browser-sample.js` draws the sample
picture; the product gets the real pictures from the browser add-on's stream.

## browser.html: Browser (add-on nav tab, panel "browser")
- "Live now · N": a card per ticket, its title (a link to the ticket) and its wide small live preview; a click on the
  preview opens the live view in the ticket. "Ended today · N": one line per ticket, a link with "ended at 10:02".
- Empty (`?state=empty`): "Your browser" and "Allowed sites" stay, as in the product; between them one quiet line "No helper
  is using a browser right now. When one opens a web page for a ticket, you can watch it here." (ORCH-2458). No
  Preview tag. Home shows nothing.
- First use (`?state=first`): no site is allowed yet. One card only, "Which sites may helpers open?", with "Nothing else
  opens. Only a person changes the list.", the field and the filled "Add to the list"; "Your browser" shows once a site
  is on the list (ORCH-4802).
- Error (`?state=error`): the list did not load: "The browsers did not load", "The dashboard could not read them just
  now. It tries again on its own." and Try again; the page looks again every 5 s and the list replaces it.
- Off (`?state=off`): the dashboard has the tab but the add-on answers that it is off: "The browser is turned off in
  this workspace", "Turn it on again in Settings, under Add-ons." and Open add-ons.
- The nav icon is the master's `globe`; on a phone More is the current tab (the page sits under More).

## ticket-browser.html: a ticket after a click on its small live preview (`#ticket/<id>?browser=open`)
- The live view sits next to the steps (side by side from a 960 px column, about 1920 wide; on top of the steps below
  that), "Helper is driving", Stop and Hide in its bar, then the picture. On a phone the picture is the real 1280-wide
  page scaled to the width: pinch to zoom.
- The small live preview stays on top of the Activity with the brand edge while the view is open. Before the click
  only the preview shows; an ended browser is one quiet line "The helper's browser ended at 10:02.".
- The same preview sits in the Focus pane (under what the helper does now) and between the ticket chat and its box;
  there it opens the ticket's live view.

## Take over and give back (ORCH-1495, desktop first): ticket-browser.html?state=…
- (none): "Take over" (outline) in the live view's bar. A click: "The helper is finishing its step… Then you are in
  control." with "Stop its step now" (`?state=finishing`), then the view fills the window (`?state=you`): one bar on
  top (at the bottom on a phone) "You are in control. The helper is paused. What you type goes to the site, not to
  orch.", "When you give back, the helper starts on a fresh page and can see what the site itself shows (for example your sign-in or recent searches); orch kept nothing you typed.", "Keys go
  to the site. F6 moves to these buttons.", Give back to the helper (filled), Back to the ticket, Stop browser.
- `?state=back`: still in control, back at the ticket: the same bar in the view with "Full view".
- `?state=paused`: "The helper is paused. Nobody is in control: the page that had it went away…", under it the same
  "When you give back, the helper starts on a fresh page…" line as in control (ORCH-1858), with Give back to the
  helper (filled) and Take over again; Stop browser stays in the line on top.
- `?state=asks`: the helper asked for a person (`orch browse ask-person`): the bar on the needs colour, "The helper
  needs you in its browser." with its words and one Take over; the small preview says "Waiting for you". Home shows
  one line (`../home/home.html?browser=asks`): "The helper needs you in its browser. <words> · <ticket>" with "Open
  the browser".

## Signed-in sites (ORCH-4537, Linux and macOS: the workspace's one browser; replaces the ORCH-1845 draft)
- browser.html: card "Signed-in sites · N" under "The shared browser": a line per site with "Forget sign-in" (one
  click, the line goes), then "Forget all", which asks once more in place ("You would sign in again on every site.",
  Forget all in the danger style, Cancel). `?signin=sure` shows that.
- `?signin=none`: "No sign-in kept". Before the first sign-in the page says "a site may ask for extra checks, or lock
  the account, because it sees a new computer": beside the shared browser while it is on the page (also above the view
  on a ticket), else in this card.

## 28 Nov 2026 (owner walk: O-20 A and O-21 D)

- "Your browser" (O-20): one field ("Which site?", the allowed sites as suggestions) and "Open a browser", the page's
  one filled button. Only an allowed site opens; with no site on the list the button is off and says "No site is
  allowed yet. Add one under Allowed sites first.". While it runs the section shows the live view with "Close".
- "Allowed sites" (O-21): the effective list with where each site comes from ("Workspace" or "Ticket: <title>"),
  the count ("1,004 sites"), a search field once the list is longer than a glance, at most twenty rows ("And 999
  more sites. Search to find one."). "Add sites" takes one or a pasted list; before saving the page says what is
  stored under another name ("*.nzz.ch → nzz.ch") and what cannot be a site, then "Add 2 sites". Remove has Undo.
- "All sites" (`?state=all`, ORCH-6376): one switch on top of the list. On: helpers open any site without asking, still to
  read only; the list below is kept and rests, and "Your browser" opens any site too. Off: the list counts again. On first
  use (`?state=first`) it sits under "Nothing else opens."; a ticket with a switch of its own is a row "All sites" with
  its ticket and Remove. A `*` in "Add sites" is the same switch; in a pasted list the page says so before it saves.
- Opening (`?state=opening`, ORCH-2458): starting can take over 10 s. From then on the row says the step and how
  long it has taken ("Starting the browser · 14 s. It can take up to a minute.") and has Cancel next to the busy
  "Opening…" button. Cancel puts the form back at once ("Cancelled. No browser stays open."); a browser that still
  comes up is closed again.
- While your own browser runs its live view uses the master's own words (`UI.browserView({own: true})`): "Your
  browser is open" with "Use this browser", then "You are using your browser. What you type goes to the site, not
  to orch." with Small view and Close browser. No helper is named and there is no Give back.

## ticket-screen.html: the workspace's one browser, Watch or Control (ORCH-4536, the owner's pick A; Linux and macOS)
- On the ticket whose helper has a page there, full width above the steps, and on the Browser page as "The shared
  browser". Drawn by the master's `UI.screenView`; the page only stands in for the connection.
- `?state=`: `connecting`; `watching` ("You are watching. Nothing you press reaches the browser.", Watch | Control, Hide);
  `asks` (the helper's words and Take control); `controlling` (fills the window: "You are in control. Helpers wait. …", Give back,
  Stop browser; the bar sits at the bottom on a phone, with Keyboard on a touch screen); `other` (Control here);
  `waits` (the page that had control was closed: Give back, Control again); `stopped`. Hide leaves one button, "Watch the browser".
- The picture is one page, without the browser's frame; in control the person's pages are named under it (`list`: a
  page's drop-down list; `empty`: no page is open). The same on Linux and macOS (ORCH-7005).

## Locked mode (ORCH-4538): browser.html?lock=…
- One switch on top of "Allowed sites", only where the workspace has the shared browser (Linux and macOS). `?lock=off`: "Off: helpers use
  the shared browser and open any site. …", and the list says that it counts for your own browser and in locked mode.
  `?lock=on`: "Each ticket gets a fresh browser that only reads the sites on this list. The shared browser is off; its
  logins are kept." The shared browser's view is gone then.
- `?lock=closing`: the switch waits while the shared browser closes ("Closing the shared browser…"). `?lock=error`: what went wrong, under it.
- One click each way, no question before it: the logins stay and the switch says that open pages close.
- With locked mode off the page never asks "Which sites may helpers open?": every site opens for them.
- "All sites" shows with locked mode on (and where there is no shared browser); with locked mode off only while it is on. While it
  is on, the locked mode line says "only reads", without "the sites on this list".
- Signed-in sites with locked mode on: the list and "Forget all", no "Forget sign-in" per site and no "Every ticket can use these".
