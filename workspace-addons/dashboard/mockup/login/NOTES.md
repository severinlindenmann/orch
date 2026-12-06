# Login with a token and the profile picker (ORCH-1035)

- `login.html` shows what a browser sees when it is not signed in: "Welcome", "Log in with your token", one field
  and Log in. Below it, for someone without a token (ORCH-1851): "No token yet?", ask the person who sent you this
  address for a private sign-in link or a token, how to use each, and last, small, the two commands for the person
  who runs the workspace (`orch login --status`: how people sign in here, a sign-in link comes from Settings > Sign-in; `orch dashboard token
  new`: a token, 30 days). `?state=wrong` shows a token that does not work (ask for a new one), `?state=link` a
  sign-in link that was already used or has ended (notice above the card; the heading turns to "Need a new link or
  token?"), `?state=picker` the "Who is using orch?" picker right after
  the login, and `?state=switch` the picker opened again from the "You:" menu (the current profile is marked).
- The picker lists the dashboard's people (big initials, colour from the name), "Add profile" and "Log out".
  The chosen profile acts for this browser only.
- Builders: `UI.doorLogin`, `UI.profilePicker` in the master `widgets.js` (gallery: "Login door", "Profile
  picker"). The product uses the same builders (`web/login.js`).

# Sign in with password and code on a network address (ORCH-3035, Login 2; look A of ORCH-3027)

- `password.html` shows what a browser on the network address sees once someone here signs in with a password:
  "Sign in", Name and Password, Continue; then "Step 2 of 2" with the 6-digit code from the authenticator app
  ("This device then stays signed in for 30 days"), "Lost your authenticator?" for a recovery code, and "Log in with
  a token instead" under the card. `?state=code`, `recovery`, `wrong` (name and password do not match), `wait` (too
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
  "Your account is kept on <relay>. You come back here after you sign in.", the button "Sign in with <relay>", "This
  device then stays signed in for 30 days", and "Log in with a token instead" under the card. No password door: the
  door is pinned. `?state=down`: the relay cannot be reached (a banner, the button turns to "Try again", never
  another door). `?state=problem`: back from the relay, the sign-in did not work (the server's small page: one line
  and "Try again").
- Settings > Sign-in lists a relay session as "Signed in with <relay>".
- Builder: `UI.doorRelay` in the master `widgets.js` (gallery: "Relay door"). The product uses the same builder
  (`web/login.js`); the problem page is made by `relaylogin.py` from the master's door classes.
