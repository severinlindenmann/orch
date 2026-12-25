# Sign-in card (ORCH-1851; login tokens and the profile picker retired, ORCH-3034)

- `login.html` shows what a browser sees when it is not signed in and this workspace has no password or relay sign-in:
  "Sign in", "Open your sign-in link in this browser.", then both cases, the owner first (ORCH-4897): "Is this your own
  workspace?" (run `orch login` in the workspace folder) and "Did someone send you this address?" (ask that person for a
  sign-in link, just for you; it works once, then this browser stays signed in). `?state=link`: a sign-in link that was
  already used or has ended (notice above). `?state=cut`: a link whose code is cut off, too long or has other characters
  (ORCH-4883). `?state=bookmark`: an old `/go/` bookmark (retired in Login 4) lands here with
  the note that it no longer works.
- `?state=no-answer` (ORCH-5519): the workspace did not answer the sign-in page's first check (no connection, a
  restart for an update): one card with the sentence and "Try again", and the page tries again by itself (after 2 s,
  then twice as long each time, half a minute at most). `?state=not-open`: this browser is signed in but the sign-in
  page came twice within a minute: the sentence and "Try again" (loads the page again). Builder: `UI.doorProblem`
  (gallery: "Sign-in problem").
- No token field and no "Who is using orch?" picker any more: every sign-in is a person (a link from orch, password
  and code, or the relay).
- Builder: `UI.doorLogin` in the master `widgets.js` (gallery: "Sign-in card"). The product uses the same builder
  (`web/login.js`).

# Sign in with password and code on a network address (ORCH-3035, Login 2; look A of ORCH-3027)

- `password.html` shows what a browser on the network address sees once someone here signs in with a password:
  "Sign in", Name and Password, Continue; then "Step 2 of 2" with the 6-digit code from the authenticator app
  ("This device then stays signed in for 30 days") and "Lost your authenticator?" for a recovery code. `?state=code`, `recovery`, `wrong` (name and password do not match), `wait` (too
  many tries).
- `?state=setup`, `setup-app`, `setup-codes`: a setup or invite link in three steps (name + password, the
  authenticator QR with the key to type and the first code, the ten recovery codes with Copy, Download and "I saved
  them"). `?state=again`: right after a sign-in with a recovery code, a new authenticator at once.
- Settings > Sign-in > Password sign-in (own recovery codes and authenticator; Invite someone, Reset, Remove for a
  person who manages people; Recent activity) is built from master rows in `pages/settings.js`; its picture is the
  settings mockup's Sign-in tab plus the gallery entry.
- Builders: `UI.doorPassword`, `UI.doorSetup` in the master `widgets.js` (gallery: "Password door"). The product uses
  the same builders (`web/login.js`, `pages/settings.js`).

# Sign in through the relay (ORCH-3033, Login 3; look A of ORCH-3027)

- `relay.html` shows what a browser sees when the owner turned the relay door on (`orch relay signin on`): one card,
  "Your account is kept on <relay>. You come back here after you sign in.", the button "Sign in with <relay>", and "This
  device then stays signed in for 30 days". No password door: the door is pinned. `?state=down`: the relay cannot be reached (a banner, the button turns to "Try again", never
  another door). `?state=problem`: back from the relay, the sign-in did not work (the server's small page: one line
  and "Try again").
- Settings > Sign-in lists a relay session as "Signed in with <relay>".
- Builder: `UI.doorRelay` in the master `widgets.js` (gallery: "Relay door"). The product uses the same builder
  (`web/login.js`); the problem page is made by `relaylogin.py` from the master's door classes.
