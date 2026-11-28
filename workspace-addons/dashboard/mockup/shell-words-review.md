Rules: R1.1–R1.6, R2.1–R2.7, R3.4, R4.3–R4.6, R5.1–R5.2, R6.1–R6.3, R7.1–R7.6, R8.2, R8.4, R9.1–R9.6.

# c301 shell words — draft review handoff

Tracking: ORCH-2434 c1/c2 (existing mapped area ticket). Neither checklist item is closed: manager preview and owner review remain required. This records c301 changes only, not inherited batch work.

Stacked on `ui/foundation-28nov`, `ui/review-28nov`, `ui/ticket-28nov`, `ui/home-list-28nov`, `ui/chat-browser-28nov`, `ui/addon-settings-28nov`, `ui/ticket-home-polish-28nov`, `ui/addon-polish-28nov`. All eight merged with shared ancestry; refreshed before handoff. Three prerequisite conflicts reused recorded git resolutions (focus e2e, decisions, lessons view). No master source was edited by c301.

| Item | Selected option / implementation | Click path | Unfinished |
|---|---|---|---|
| O-03 | A: connected relay sharing starts ticked; untick sends no share flag; no relay remains local | Home → Report a problem → last checkbox → Create report, demo fixture only | Integrated secret-blocking regression and visual/owner review |
| FX-07 | accept: report says it is saved in this workspace and sent only if the last box is ticked; saved-result wording matches | Home → Report a problem; switch to feature wish | Cross-page adapters need owner completion/evidence: `helpers.js:needHow` still supplies “Open a terminal on this computer and run:” to `home.js:loginHow`; c301 did not take these files outside its lease. Sign in/Turn on paths need integrated review |
| W-010 | C: Files has no menu Preview badge in either state; existing page badge retained | Open/close menu → Files | Visual/owner review |
| W-012 | A: Review says tasks, title/back label says Chat, ticket section/add/remove labels say Links/link; wording table updated | Review → Chat → ticket → Links → Add link | Visual/owner review |
| FX-08 | accept: empty Pinned band omitted; first pin restores it | Focus with zero pins → pin a session → unpin it | Visual/owner review |
| W-015 | A, partly: Skills uses master `spark`; Files already requests `folder` | Menu → Files / Skills / Usage / Services | b301 must supply **folder, gauge, server** in master icons.js with gallery evidence; none exists in inherited master. Then change Usage `bolt` → `gauge`, Services `box` → `server`, and compare matching mockups. Do not add unknown icon names that silently fall back to page |
| W-048 | accept: Bottom panel / Right panel / Full screen / Bar only / Hide Live; unavailable choices disabled with visible reason | Live placement menu with zero panes, then an open demo session; repeat on phone | Visual/owner review; phone Right panel says Use a wider window |
| W-061 | B: no product change; settings.js is byte-identical to c303 predecessor | Existing launch sign-in link from second demo client | Second-client verification belongs to manager; source comparison passed |

## Test evidence

All Node invocations used a fresh temporary HOME, ORCH_HOME and ORCH_HOME_STRICT=1. No real user state, helper, browser or server was started.

- `node --test workspace-addons/dashboard/tests/report_saved_about.test.js workspace-addons/dashboard/tests/live_layer.test.js workspace-addons/dashboard/tests/live_wall.test.js workspace-addons/dashboard/tests/settings_followups.test.js workspace-addons/dashboard/tests/chat.test.js workspace-addons/dashboard/tests/menu_order.test.js workspace-addons/dashboard/tests/ticket_walk_28nov.test.js`: **129 passed**. Report test invokes the actual dialog and submit handler for connected, unticked and absent relay; Live test renders all five choices and reasons; wall test removes/restores pins in the rendered wall.
- `node --test --test-name-pattern='ORCH-1108|W-040' workspace-addons/dashboard/tests/review_page.test.js`: **7 passed** (includes changed task wording).
- `uv run --no-project --with pytest python -m pytest -q brand/tests/test_wording.py`: **9 passed**, isolated HOME/cache.
- Initial combined run of report, Live layer/wall, Review and settings followups: **139 passed, 2 failed**. Both failures are inherited Review tests rendering Home with a fixture missing `isStuck` (`Open Review on Home`, `ORCH-288`). No unrelated Home fixture change made.
- `python3 scripts/check_style.py`: fails on inherited `mockup/settings/addon-detail-backup.html` hex literal, already documented by c303. No c301 CSS/style/colour additions.
- `git diff --check`: passed. `git diff origin/ui/addon-polish-28nov -- workspace-addons/dashboard/src/orch_dashboard/web/pages/settings.js`: empty (W-061).
- Shared app lock already occupied. No lock acquired or removed. Manager must run existing `workspace/tests/test_relay_problems.py` secret-block cases and deterministic F1/F2 evidence with the integration tests. No full suite or CI dispatched by this job.

## Preview fixtures and mockups

Manager uses `preview-plan.md` Home installer/seeder and the single bounded integration browser. No extra server needed for c301. Node fixture entry points above cover no relay, connected relay, unchecked sharing, zero/one pin and empty/open placement menus without sending anything. For real preview use demo-only connected state and intercept/stub report sending; never a production relay.

Updated mockups: `ticket/ticket-report.html`, ticket idle/preparing/prepared/not-prepared, Chat pages, `review/demo-data.js`, `focus/focus-v4d.js`, `files/files.html`. Files product already had its heading badge. Master/gallery: inherited b301 primitives, no c301 edits; three requested icons still missing.

Required manager captures: 1280×800, 1440×900, 1920×1080, 390×844 and 320 reflow; bottom Live bar, right Focus 40%, menu open/closed; keyboard focus and before/after click; zero/one/many/long, loading/error/offline states. No screenshots were captured by c301. The rows below deliberately say **no** when visual evidence is still missing; this is not a claim of UX completion.

## UX checklist (61 answers)

| Check | Answer | Evidence / remaining work |
|---|---|---|
| A1 | yes | c301 diff adds no CSS, style blocks or colour literals; inherited style failure listed above |
| A2 | yes | no token or sizing changes |
| A3 | yes | existing master check-label, live-opt, badge and link controls only |
| A4 | no | Integrated screenshot/browser evidence pending manager |
| A5 | yes | matching mockup words and conditions updated (visual comparison remains A6) |
| A6 | no | Integrated screenshot/browser evidence pending manager |
| B1 | no | Integrated screenshot/browser evidence pending manager |
| B2 | no | Integrated screenshot/browser evidence pending manager |
| B3 | no | Integrated screenshot/browser evidence pending manager |
| B4 | no | Integrated screenshot/browser evidence pending manager |
| B5 | no | Integrated screenshot/browser evidence pending manager |
| C1 | no | Integrated screenshot/browser evidence pending manager |
| C2 | no | Integrated screenshot/browser evidence pending manager |
| C3 | no | Integrated screenshot/browser evidence pending manager |
| D1 | no | Integrated screenshot/browser evidence pending manager |
| D2 | no | Integrated screenshot/browser evidence pending manager |
| D3 | n.a. | No destructive action, motion, helper-start or trust workflow changed |
| D4 | no | Integrated screenshot/browser evidence pending manager |
| D5 | yes | Live rendered-choice test checks visible reasons and disabled states |
| E1 | no | Integrated screenshot/browser evidence pending manager |
| E2 | no | Integrated screenshot/browser evidence pending manager |
| E3 | no | Integrated screenshot/browser evidence pending manager |
| E4 | no | Integrated screenshot/browser evidence pending manager |
| E5 | no | Integrated screenshot/browser evidence pending manager |
| E6 | no | Integrated screenshot/browser evidence pending manager |
| F1 | no | Integrated screenshot/browser evidence pending manager |
| F2 | no | Integrated screenshot/browser evidence pending manager |
| F3 | no | Integrated screenshot/browser evidence pending manager |
| F4 | no | Integrated screenshot/browser evidence pending manager |
| G1 | no | Integrated screenshot/browser evidence pending manager |
| G2 | yes | report default and one-untick behavior exercised by dialog test |
| G3 | no | Integrated screenshot/browser evidence pending manager |
| H1 | no | Integrated screenshot/browser evidence pending manager |
| H2 | no | Integrated screenshot/browser evidence pending manager |
| H3 | no | Integrated screenshot/browser evidence pending manager |
| H4 | no | Integrated screenshot/browser evidence pending manager |
| H5 | no | Integrated screenshot/browser evidence pending manager |
| H6 | no | Integrated screenshot/browser evidence pending manager |
| H7 | no | Integrated screenshot/browser evidence pending manager |
| H8 | no | Integrated screenshot/browser evidence pending manager |
| H9 | no | Integrated screenshot/browser evidence pending manager |
| H10 | no | Integrated screenshot/browser evidence pending manager |
| I1 | no | Integrated screenshot/browser evidence pending manager |
| I2 | no | Integrated screenshot/browser evidence pending manager |
| I3 | no | Integrated screenshot/browser evidence pending manager |
| J1 | n.a. | No destructive action, motion, helper-start or trust workflow changed |
| J2 | n.a. | No destructive action, motion, helper-start or trust workflow changed |
| J3 | no | Integrated screenshot/browser evidence pending manager |
| J4 | n.a. | No destructive action, motion, helper-start or trust workflow changed |
| K1 | no | Integrated screenshot/browser evidence pending manager |
| K2 | no | Integrated screenshot/browser evidence pending manager |
| L1 | no | Wording tests 9 passed; integrated banned-word check not run |
| L2 | yes | owner selected Links in W-012; changed labels use established words |
| L3 | no | Integrated screenshot/browser evidence pending manager |
| L4 | no | Integrated screenshot/browser evidence pending manager |
| L5 | yes | no date formatting changed |
| L6 | yes | Review/Chat/Links text and accessible removal labels aligned |
| M1 | n.a. | No destructive action, motion, helper-start or trust workflow changed |
| M2 | n.a. | No destructive action, motion, helper-start or trust workflow changed |
| M3 | n.a. | No destructive action, motion, helper-start or trust workflow changed |
| M4 | n.a. | No destructive action, motion, helper-start or trust workflow changed |

Out of scope: master edits, other owners’ adapters, production, persistent servers, background agents, queue/merge, unselected choices.
