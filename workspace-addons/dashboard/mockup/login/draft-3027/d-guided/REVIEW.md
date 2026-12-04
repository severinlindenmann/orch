# Draft D — Guided sign-in

Rules: R6, R4.2, R7, R9.1. Ticket: ORCH-3027.

Idea: A quiet split screen puts one sentence of context beside one clear next step.

## Checklist and evidence
- [x] Read the brief, named plan, existing login, gallery and design guidance.
- [x] Build only D, with master controls and one scoped draft.css.
- [x] Include all brief screens and direct overview links. Evidence: index.html.
- [x] Check all HTML pages at 1280, 1920, 390 and 320. Evidence: qa/results.json; qa/*.png.
- [x] Exercise setup, password/code, wrong code, adding a person with a fresh code, and device sign-out. Evidence: qa.py and qa/results.json.

## UX checklist
Yes means checked within the static draft; n.a. means outside this preview. No means a limitation, not a product-ready claim.

| Items | Result | Notes |
|---|---|---|
| A1, A2, A3 | yes | Owner-authorized draft stylesheet exception; master controls, token colours. |
| A4, A6 | yes | Desktop and phone samples visually reviewed; shared composition. |
| A5 | n.a. | Draft only; no product or PR change. |
| B1, B2, B3, B4, B5 | yes | Context beside action; one filled action; long index is intentionally an overview. |
| C1, C2, C3 | yes | Named pages, index, return links; settings methods use query URLs. |
| D1, D3, D4, D5 | yes | Consequences before sign-out/reset; disabled Microsoft explains why; no modal dialogs. |
| D2 | n.a. | No paid or helper action. |
| E1, E2, E4, E5, E6 | n.a. | Static sample data; no asynchronous loading or permission service. |
| E3 | yes | Wrong code, waiting, and relay outage have next steps. |
| F1, F4 | yes | Immediate local feedback with live status/alert regions. |
| F2, F3 | n.a. | No requests or toasts. |
| G1, G2, G3 | yes | Labels, autocomplete, input modes, submit-time checks. |
| H1, H2 | yes | Existing master controls and text/surface tokens. |
| H3, H4, H5, H7, H8, H9, H10 | yes | Native controls, focus screenshot, 44px form actions, one h1, no colour-only errors, no page overflow, no new motion. 200% text was not separately measured. |
| H6 | no | Accessible names present; full axe audit not run. |
| I1, I2, I3 | yes | Four viewport checks; primary sign-in action visible at 1280x800. |
| J1, J2, J3, J4 | n.a. | No draft animations. |
| K1 | no | No field performance measurements for this local static preview. |
| K2 | n.a. | No loading requests. |
| L1 | no | Full repository wording tests not run; draft wording manually reviewed. |
| L2 | no | New terms are listed for owner review, not approved for shipping. |
| L3, L4, L6 | yes | Plain words and consistent sign-in terminology. |
| L5 | n.a. | No absolute dates. |
| M1, M2, M3, M4 | n.a. | No helper execution. |

## Words for owner review
Sign in / Sign-in; authenticator; authenticator code; recovery code(s); People; Signed in; invite / invite link; reset authenticator. No new conceptual name beyond the plan. “Guided” names this design draft only, not a product mode.

## Limits
Static preview only. QR artwork is deliberately illustrative and cannot enroll an authenticator. Codes, invites, sign-outs and people changes are simulated; no email or network requests. Use 123456 for the code and DEMO-1042 for recovery. Five wrong codes in one page visit open the wait screen; reload does not preserve the attempt count. Screenshots use sample data only. The local “Open from orch” button previews the result rather than launching an installed application.

Out of scope: real authentication, product changes, sibling drafts, commits and PRs.
