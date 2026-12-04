# Brief: unified workspace login drafts (ORCH-3027)

Rules: R6 (one design system), R4.2 (new user-facing nouns need owner approval: list every new word you use), R9.1.

## The goal (owner's words, 4 Dec)
"one unified and working login setup, no matter if local, remote or whatsoever. it should be easy and simple but still
secure. it should have 2 factor ... support for oauth (e.g. microsoft later) ... not connected to relay: user starts
dashboard and gets logged in automatically (localhost only) ... network link like https://ws-orch.internal.example/:
password + 2FA authenticator ... connected to relay: oauth, or manage users using relay ... must be simple and easy,
should not force the user all the time to relog, cache at least 30 days."

## The plan the drafts show (read it): ~/workspace-orch/.orch/tickets/t_rwq7p8/artifacts/login-plan-2026-12-04.md
One sign-in, three doors, the workspace picks the door; afterwards everything is the same (30 days, renewed on use).

## Screens EVERY draft must have (clickable, realistic data: workspace "Severin's workspace", person "Severin
Lindenmann", second person "Anna Keller", relay "severin relay", devices "MacBook Pro - Safari", "iPhone - Safari")
1. This computer, signed out (session ran out or bookmark opened directly): one way back, no password.
2. Network address, first time ever: setup link opened -> name + password -> authenticator QR + code -> recovery codes
   (save them) -> in.
3. Network address, normal sign-in: name/email + password -> 6-digit code -> in. Plus wrong code, too many tries (wait),
   "Lost your authenticator?" (recovery code).
4. Relay connected: "Sign in with severin relay" -> relay's own page (password + code, and an outside-provider button
   area that shows "Microsoft" greyed as "later") -> back, signed in. Plus: relay cannot be reached.
5. Settings > Sign-in: which door this workspace uses, the people list (with invite), "Signed in" devices list with
   Sign out each and Sign out everywhere, a fresh code asked before changing people (step-up).
6. Relay admin page > People (add person, which workspaces, reset authenticator). Keep it to one screen.
7. One overview page `index.html` linking each screen of the draft at a glance, with a 1-line note per screen.

## What makes the drafts DIFFERENT (each folder one idea, clearly different, not colour variants)
- Fable: A, B, C. Suggested directions (pick your own if better, but keep them clearly apart):
  A "Quiet card": one centred card, one field at a time, the door is never named.
  B "Workspace front door": workspace name/avatar big, who-is-signing-in list (people of this workspace) then code.
  C "Trusted device first": the page leads with "This device is remembered for 30 days", device-centred wording,
  Settings organised around devices.
- Codex: D, its own idea (not a copy of A-C), e.g. a split screen with what is happening explained in one line.

## Hard rules
- Folder per draft: `workspace-addons/dashboard/mockup/login/draft-3027/<letter>-<short-name>/`, html files + ONE
  `draft.css` for every new look (no other new CSS anywhere). Link the master kit by relative path exactly like
  `workspace-addons/dashboard/mockup/board/draft-576/a-slim-cards.html` does (tokens.css, components.css, ...), and
  look at `workspace-addons/dashboard/mockup/login/login.html` (today's login) and `workspace/src/orch_ui/static/gallery.html`
  + `DESIGN.md` first. Use existing components (buttons, fields, cards, chips, alerts) before anything new.
- Dark theme like the rest of the mockup. Desktop first (1280 and 1920) and it must work at 390 px (phone).
- Plain words for non-technical people, minimum text, one click per step, no typed confirm words, never name a VPN
  product ("private network"), never show pairing of a phone in the workspace pages (pairing is only on the relay admin page).
- Static HTML/CSS/small JS only, no network calls, no build step. Mark each page with a small "Draft <letter>" tag.
- Do NOT touch any file outside your own draft folder(s). No git commit, no push, no PR.

## Report back (short)
Per draft: the idea in one line, the file list, the new words it introduces, anything you could not do.

Out of scope: building the real login, changing the product, the mockup outside your draft folders, commits.
