Rules: R1.1–R1.6, R2.1–R2.7, R3.4, R4.3–R4.6, R5.1–R5.2, R6.1–R6.3, R7.1–R7.6, R8.2, R8.4, R9.1–R9.6.

# c303 add-on polish — implementation and review handover

Stacked on `ui/addon-settings-28nov` (b306, PR #3490, b7ff37df1), merged with shared ancestry in 7433404c5. The merge retained develop's outdated-lesson reminder alongside b306's pagination. Prerequisite items are not c303 work. No master files changed.

Tracking: ORCH-2457 c1–c6 for O-24/W-056/W-058a/b/e/f; ORCH-2446 c7 for W-062. Previous page-polish tickets are closed and orch refused checklist additions, so these existing open area tickets hold this work. Do not close checklist items before manager visual evidence and owner review.

## What to review

| Item | Selected change | Product click path | Matching mockup / fixture |
| --- | --- | --- | --- |
| O-24 B | Five compact title-first Done rows, total retained; no Open all added | `#addon/insights`, Last 7 days | `insights/insights.html`; `insights/tests/test_weekly.py::test_done_rows_are_compact_title_first_and_keep_five_with_total` |
| W-056 accept | First error has only Try again; later failure preserves content with Updating… | `#addon/factory`, fail a read, retry; then fail a refresh | `factory/factory.html?state=error` and `?state=stale`; `factory/tests/look-cards-dom.test.mjs` W-056 test |
| W-058a accept | Only Needs a look has a state pill | `#addon/skills`, inspect and toggle healthy skill | `skills/skills.html` uses the product script; `skills/tests/test_page_words.py::test_only_needs_a_look_has_a_pill` |
| W-058b accept | Home command removed; unavailable Add a part removed | `#addon/personal`, all implemented parts enabled, then one available | `personal/personal.html`; `personal/tests/first_note.test.js` W-058b test |
| W-058e accept | Checking 1 pull request; conditional Needs you after queue, before charts | `#addon/pull-requests`, singleton running PR and 0/1 needing attention | `pull-requests/pull-requests.html?checking=1`; `pull-requests/tests/test_prpage_view.py::test_polish_single_check_and_conditional_needs_you_keep_queue_first` |
| W-058f A | Visible Stop sharing action uses danger; all actions remain visible | `#addon/publish`, shared demo file | `publish/publish.html`; `workspace/tests/test_publish_view_empty.py::test_shared_file_keeps_actions_with_stop_sharing_in_danger_tone` and dashboard `blocks_short_rows.test.js` W-058f |
| W-062 A | Successful update time and failed-check time shown independently; outlined Check again | `#settings/about` with successful update note and failed latest check | `settings/settings-about.html?state=check-failed`; dashboard `update_card.test.js` W-062 tests |

Test paths without a workspace prefix above are under `workspace-addons/`. Mockup paths are relative to this directory. Use the manager's integrated demo home from preview-plan.md. No additional process is required beyond the existing dashboard and locally installed add-ons. Tests use deterministic fixtures, not GitHub actions or real shared links.

For the manager's bounded browser fixtures: intercept only the local page's `/api/weekly`, `/api/home`, or `/api/update-info` response as appropriate. Insights can replay `weekly.view` from the test (five rows plus remainder). Factory: fulfill its first reads, abort the next `/api/home` request, then restore the same answer; Updating… must clear on recovery even if content is unchanged. About: keep `state.auto_update_note={state:'updated',at:1800000000}` in the dashboard sample response and return `{installed:{label:'orch 16',release:16},newest:null,checked_at:1800000060}` from update-info. Retry with a populated newest object. Keep all queue operations stubbed; the pull-request fixture uses FakeGitHub, poll.once and store.claim on an isolated workspace.

Personal's API already exposes can_add. The tile remains when it leads to an implemented addition; planned soon/later entries never make the tile appear. About uses the existing successful automatic-update note (while retained) and observed manual completion event. No persistent install timestamp or failure reason is invented: the current API does not expose a detailed lookup failure reason. The sign-in path is untouched.

## Validation

Isolated HOME/USERPROFILE/ORCH_HOME under `/tmp/c303-tests-_93siugb`, ORCH_HOME_STRICT=1. Only targeted tests; no server, browser, VM, simulator, helper or production API started.

- `node --test workspace-addons/dashboard/tests/update_card.test.js workspace-addons/personal/tests/first_note.test.js workspace-addons/factory/tests/look-cards-dom.test.mjs`: 19 passed.
- `node --test workspace-addons/dashboard/tests/blocks_short_rows.test.js`: 6 passed (including existing width variants and new danger/action visibility check).
- `pytest -q workspace-addons/insights/tests/test_weekly.py -k 'view_words or done_rows_are_compact'`: 2 passed, 6 deselected.
- `pytest -q workspace-addons/skills/tests/test_page_words.py`: 11 passed.
- `pytest -q workspace-addons/personal/tests/test_personal.py -k view_is_a_valid_dashboard_view`: 1 passed, 31 deselected.
- `pytest -q workspace-addons/pull-requests/tests/test_prpage_view.py`: 19 passed, schema validated.
- `pytest -q workspace/tests/test_publish_view_empty.py`: 3 passed.
- Ruff on the eight changed Python files: passed. Changed-file style and wording scans: passed. `git diff --check`: passed.
- Inherited failures, not changed here: `python3 scripts/check_style.py` flags `settings/addon-detail-backup.html`'s pre-existing colour literal; `node --test workspace-addons/dashboard/tests/settings_followups.test.js` gives 4 pass/1 fail on the Report draft-field source assertion. Both exist in prerequisite 7433404c5, outside this lease. Recorded for the manager in ORCH-2457, not fixed through another owner's files.

F1/F2 storage, sending, ticket mutation and contracts are unchanged: presentation consumes existing paths/schema. No full-suite green claim. Manager owns final integrated CI dispatch.

## UX checklist

Screenshots: none captured in this job, per manager-only preview instructions. All seven items remain **partly** until the manager supplies real visual evidence and the owner accepts them. Required layouts: 1440/1920 with bottom Live, right Focus 40%, menu open/closed; 1280x800, 390x844 and 320 reflow. Include loaded/empty/loading/error/stale/long states as affected, keyboard focus and retry click pairs. Light theme is n.a. while master tokens are dark only.

61 items: 21 yes, 20 no (pending evidence), 20 n.a. A no is not a passing checklist or permission to merge.

| Item | Result | Evidence / remaining work |
| --- | --- | --- |
| A1 | yes | Changed-file style lint passes; no new CSS, style blocks or colours. Inherited Backup lint failure is separate. |
| A2 | yes | Existing compact density, row, truncate, meta and button classes only. |
| A3 | yes | Existing master components; no new primitive or gallery state needed. |
| A4 | no | Manager screenshots and edge/type inspection pending. |
| A5 | no | All seven matching mockups updated; visual comparison pending. |
| A6 | no | Clipping, alignment and polish need manager screenshots. |
| B1 | no | Five-second screen inspection pending. |
| B2 | no | Local DOM tests verify one Factory retry; whole-shell primary count pending. |
| B3 | yes | Five Insights rows; short title and metadata; no new disclosure or KPI. |
| B4 | no | Long text is covered in DOM tests; rendered line length pending. |
| B5 | yes | Weekly total/five rows/remainder and conditional PR counts tested. |
| C1 | no | Whole-shell navigation/heading comparison pending. |
| C2 | n.a. | No route, tab or filter added. |
| C3 | yes | Factory retry recovers; PR links retained; real Personal additions remain reachable. |
| D1 | yes | Try again, Check again and Stop sharing name their actions. |
| D2 | n.a. | No paid helper start changed. |
| D3 | yes | Stop sharing alone gets danger; existing confirmation and file-id action unchanged. |
| D4 | n.a. | No dialog layout changed. |
| D5 | n.a. | No disabled controls added. |
| E1 | n.a. | Existing initial loading skeletons unchanged. |
| E2 | n.a. | No empty-state component changed. |
| E3 | yes | Factory first-load failure has one retry; behavior test covers recovery. |
| E4 | yes | Factory keeps the same content node on failed refresh and shows Updating…; unchanged-data recovery tested. |
| E5 | yes | Empty/nonempty PR state; five Done rows, 200-character title; all/remaining Personal parts tested. |
| E6 | yes | Personal hides unavailable Add a part using api.today can_add. |
| F1 | no | Input/click timing measurement pending. |
| F2 | n.a. | No new long-running operation; existing bounded reads and poll interval retained. |
| F3 | n.a. | No toast behavior changed. |
| F4 | yes | Updating… uses role=status; failed refresh preserves content/focus nodes. |
| G1 | n.a. | No form fields changed. |
| G2 | n.a. | No new choice/form. |
| G3 | n.a. | No validation changed. |
| H1 | no | Rendered contrast check pending; tokens unchanged. |
| H2 | no | Focus/UI contrast check pending; tokens unchanged. |
| H3 | no | Keyboard walkthrough pending. |
| H4 | no | Keyboard focus with Live/40% Focus pending. |
| H5 | no | Rendered target measurements pending. |
| H6 | no | Names/status covered by DOM tests; integrated axe run pending. |
| H7 | no | Integrated landmark/heading audit pending. |
| H8 | yes | Stop sharing retains text; status changes use words, not colour alone. |
| H9 | no | 320px/200% text visual reflow pending. |
| H10 | n.a. | No motion introduced. |
| I1 | no | Actual 1920/1440/1280/390/320 screenshots pending; DOM width fixtures are not screenshot evidence. |
| I2 | no | Above-fold and maximum-width inspection pending. |
| I3 | no | Phone navigation/touch inspection pending. |
| J1 | n.a. | No motion tokens changed. |
| J2 | n.a. | No animation added. |
| J3 | n.a. | No animation/layout transition added. |
| J4 | n.a. | No flashing or continuous motion added. |
| K1 | no | Integrated performance measurement pending. |
| K2 | yes | Factory refresh failure keeps old content; real render/follow functions exercised. |
| L1 | yes | Repository wording scanner restricted to c303 changed files: no new banned words. |
| L2 | yes | No new user-facing noun; selected owner words used. |
| L3 | yes | Title-first rows; Checking 1 pull request; short error/action labels. |
| L4 | yes | Errors name the failed check/read and retain a retry action. |
| L5 | yes | New About timestamps go through UI.stamp; unknown time is explicit. |
| L6 | yes | Needs a look, Needs you and Stop sharing reuse existing terms. |
| M1 | n.a. | No helper start changed. |
| M2 | n.a. | No Looks good/evidence decision changed. |
| M3 | n.a. | No helper timeline changed. |
| M4 | n.a. | No helper stop/undo changed. |

Out of scope: other page owners, master components/styles/gallery, new interactions, production, full local suites, persistent previews, queue/merge.
