Rules: R1.1–R1.6, R2.1–R2.7, R3.4, R4.3–R4.6, R5.1–R5.2, R6.1–R6.3, R7.1–R7.6, R8.2, R8.4, R9.1–R9.6.

# c305 portal polish — ORCH-2459

Draft implementation, not owner-approved or merge-ready. Stacked on ui/addon-settings-28nov, ui/relay-28nov and ui/relay-polish-28nov with merge ancestry. Their changes are not c305 work. The inherited Lessons conflict keeps both pagination and the stale-review warning.

## Product and mockup review

Serve the repository root only during the manager's bounded preview. Open `workspace-addons/dashboard/mockup/publish/portal.html` and `workspace-addons/dashboard/mockup/relay/portal.html`. These load product HTML/JavaScript with in-memory API fixtures, rather than maintaining another screen implementation. No requests are forwarded to a real API. No server/browser was started by c305.

Publish supports `?peer`, `?empty`, `?long`, and `?error`; Relay supports `?peer&pending`. Use hash routes after the query. Reload resets demo data. For sign-out, use any nonempty demo value to sign in again. Do not enter real keys. Mockup fixtures intentionally do not simulate encryption, file upload, or every destructive action; real behavior is checked on the manager's isolated local instances using preview-plan.md.

| Item | Choice | Click path and implementation | Remaining |
|---|---|---|---|
| P-003 | A, cheap parity only | Both sign-in forms: Access key; empty workspace name: inline error. Relay workspace panel has Cancel. Existing risk dividers retained. Editors remain in their original places. | Manager measures button heights and field/error/focus states. |
| P-004 | A, conditional footer link | `?peer`: Open relay admin / Open publish admin in footer. Absent or unsafe address: hidden. No key in link. | **Partly:** deployment metadata hooks `relay-admin-url` / `publish-admin-url` are empty in shipped HTML. There is no existing server setting for the peer admin address. Manager must assign server configuration wiring before claiming configured product behavior. No guessing sibling hosts. |
| P-024 | A | Publish Workspaces: description on its own line; facts as chips; internet-without-access-link fact uses warning style. | Visual/reflow review. PCX-01 wording inherited from b306. |
| P-025 | A | Publish Workspaces → Edit → readonly Workspace ID → Copy. Footer API reference → Copy on each command example. Placeholder credentials only. | Real browser clipboard/fallback checks. Footer link stays. |
| P-008 | accept | Relay Phones: Save access disabled/outlined until values change; saving establishes new baseline. Problems → Change receiver: same. Shared tools submit buttons and Download outlined. | Visual checks, keyboard and failure fixtures. |
| P-010 | accept | Publish Apps empty sentence; consumed `#ready` → Setup details are no longer shown here + Back. Relay workspace panel empty Connections → No workspace connections. | Empty-state screenshots. No new empty-state action. |
| P-026 | A | Publish Files: encryption explanation at top; ellipsis menu unchanged. Existing `shared()` uses master `UI.stamp` when supplied. | **Partly:** b301 must expose the existing master `date.js`/`UI.stamp` through the portal kit. Current production kit does not supply it, so date-only fallback remains. DOM test loads the real master and proves same-day times differ. No copied formatter or new formatting implementation. |
| P-027 | B, leave as is | Workspaces and Apps icons unchanged, different SVGs checked. | No implementation requested. |
| PFX-02 | accept | Both profile-change cards: Needs your OK; Confirm / Keep current; Confirmed. The new text is now in use. | Manager click/screenshot. The policy wording of the relay page for message keys is outside this item and unchanged. |
| PFX-04 | accept | Footer Sign out: clear session key and cached setup data, close dialogs, show empty sign-in form. Late API responses cannot restore signed-in content. | Real browser sign-out/reload and failure checks. |

## Targeted evidence

All DOM checks use isolated HOME=/tmp/c305-portal-tests/home, ORCH_HOME=/tmp/c305-portal-tests/state, ORCH_HOME_STRICT=1. jsdom is reused from the predecessor's temporary dependency installation via NODE_PATH=/tmp/c304-portal-tests/node_modules. A fresh runner can install jsdom in its own temporary directory. Canvas text width is stubbed for DOM construction; no geometry is asserted.

- `node publish/web/portal.test.cjs`: 13 checks passed.
- `node relay/tests/portal-polish.cjs`: 34 checks passed, including 23 predecessor cases.
- `uv run --no-project --with pytest python -m pytest brand/tests/test_wording.py brand/tests/test_style_lint.py -q --basetemp=/tmp/c305-portal-tests/pytest`: 18 passed, 1 failed solely for inherited b306 `mockup/settings/addon-detail-backup.html` hex colour (already tracked with predecessor unfinished work). No c305 stylesheet, style block or colour was added.
- `node --check publish/web/portal.js`: passed.

No Rust/API/schema changes, no F1/F2 delivery or ticket behavior changes. No full local suite, browser suite, VM, production request or CI dispatch. Manager owns final integrated CI, real API fixtures, screenshots and owner review. Tests are targeted evidence, not full green.

## UX checklist: 61 answers

“Yes” below applies only to the described source/DOM evidence. “No” includes unverified requirements; it does not claim that a screenshot was inspected. No item is marked complete on the ticket. No new shared component was authored; inherited portal kits still need b301's master integration. Light theme n.a. (dark-only tokens).

| Item | Answer | Evidence or remaining check |
|---|---|---|
| A1 | yes | No new stylesheet, style block or colour in c305 diff; inherited lint failure named above. |
| A2 | yes | No styling values introduced. |
| A3 | no | Existing portal kits remain separate from the master; b301 integration and visual evidence needed. |
| A4 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| A5 | yes | Both mockups load actual product source and their fixture changes are in this PR. |
| A6 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| B1 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| B2 | no | Dirty buttons verified, but all page states and top-bar primary count require integrated review. |
| B3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| B4 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| B5 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| C1 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| C2 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| C3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| D1 | yes | Chosen action labels used; DOM checks cover Confirm, Copy and Sign out. |
| D2 | n.a. | No paid/helper action introduced. |
| D3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| D4 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| D5 | yes | Dirty forms show No changes to save / Unsaved changes beside Save. |
| E1 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| E2 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| E3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| E4 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| E5 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| E6 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| F1 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| F2 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| F3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| F4 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| G1 | yes | New readonly ID has a visible associated label; Access key labels match. |
| G2 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| G3 | no | Inline errors verified on submit; inherited blur validation remains. |
| H1 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| H2 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| H3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| H4 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| H5 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| H6 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| H7 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| H8 | yes | Warning chip names the sharing permission; errors contain explanatory text. |
| H9 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| H10 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| I1 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| I2 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| I3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| J1 | n.a. | No motion changed. |
| J2 | n.a. | No motion changed. |
| J3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| J4 | n.a. | No flashing or ongoing animation introduced. |
| K1 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| K2 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| L1 | no | Wording tests pass; banned-word diff check for the full dependency stack remains with manager. |
| L2 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| L3 | no | Manager visual/browser evidence pending; DOM tests do not establish this requirement. |
| L4 | yes | Name error tells the person to enter a workspace name; setup state has Back. |
| L5 | no | P-026 needs b301 to serve UI.stamp; date-only fallback still used in production. |
| L6 | yes | Chosen profile words and sign-in labels match across portals. |
| M1 | n.a. | No helper start or review decision in this scope. |
| M2 | n.a. | No helper start or review decision in this scope. |
| M3 | n.a. | No helper start or review decision in this scope. |
| M4 | n.a. | No helper start or review decision in this scope. |

Screenshots still required: 1280×800, 1920×1080, 390×844, 320 reflow, plus 1440 and the applicable split/menu states; before/after click, keyboard focus, loaded/loading/empty/error/long states. Standalone portals have no Live/Focus bar; review them at the equivalent available width rather than inventing a bar.

Out of scope: other owners’ files, shared master changes, unselected alternatives, production, queue/merge, persistent previews.
