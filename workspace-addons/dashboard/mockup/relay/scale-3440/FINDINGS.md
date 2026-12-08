# Relay admin page at scale (ORCH-3440 c1 + c2)

Drafts only: the owner picks on the decision page (decisions-dec8, lane `relay`) before anything is built (c3, c4).

## How it was measured (c1)
- Seed: `relay/tests/map-harness/harness.py` scenario `s7` = 100 workspaces in 8 groups, 10,000 people (rights on
  1-3 workspaces), 300 phones and browsers (half paired, 4 of 5 linked to a person), 396 rules, ~400 waiting messages,
  25 subscribers, 72 problem reports. `s7p` = the same with 300 people.
  `python3 harness.py --port <p> --bin <orch-relay> --dir "$(mktemp -d)" --only s7,s7p`
- Pictures and numbers: `shoot_tabs.py <harness-url> <out> s7 now` (every tab at 1280 and 390, `metrics.json`).
  Numbers from 8 Dec on develop 3dc9b44: `relay/tests/map-harness/scale-now-s7.json`.

## What breaks at scale (c2)
| Tab | At scale | Why |
|---|---|---|
| People | 10,000: does not finish drawing in 60 s. 300: 2.3 million px tall, 186,000 elements | every row has the rights editor: one drop-down per workspace (100); Add person too. API answers all people at once (2.2 MB, ~1 s) |
| Phones and browsers | 38 s to draw, 3.07 million elements, 273,000 px (1.35 million px at 390) | every row has a "Belongs to" select with all 10,000 people and all 100 workspaces as chips |
| Who can do what | 84,000 px (164,000 at 390), 324 pair cards | no paging; search exists but everything draws |
| Overview | 100 × 100 grid, 10,000 cells, 20,700 elements | names cut, mostly empty; to-dos are one run-on line of links |
| Workspaces | no tab (ORCH-3439) | the panel with Dashboard address opens only from a "messages wait" line |
| Groups | 6,000 px (8,600 at 390) | each member has its own "Move to…" select |
| Subscribers | 4,200 px for 25 | tall cards, text sort (10, 15, 20, 25, 5), no search |
| Signatures | 4,200 px for 200 rows | has search; fine for now |
| Messages, Problems, Shared tools, Webhooks, Add | fine | Messages already pages ("Showing 40 so far") |

## Drafts (After), `draft.html#<id>`
overview-a/b, workspaces-a/b, people-a/b, access-a/b, phones-a/b, rules-a/b, groups-a/b, lists-a/b.
Shared pattern of the recommended A drafts: one compact table (master `blk-table data-table compact`, rows stack on a
phone), `list-tools` (segmented filter with counts + search), 15 rows and pages, a click opens the side panel.

Build notes for c4: the relay page loads only tokens + `relay/web/style.css`; the drafts also load the master
`components.css` and `widgets.css` for the table and list pieces (R6.1). The relay API needs paging and search for
people (and phones, rules) so the browser never gets 10,000 rows.
