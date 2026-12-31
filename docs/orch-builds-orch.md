# orch builds orch: four weeks in numbers

An AI agent will happily tell you it is finished. The useful question is what happens next.

orch is a tool that gives coding agents tickets, asks for evidence on every task, and asks a person only when it
matters. It is also built that way: agents write most of the code, and orch runs the work. This is what that looked
like from 24 November to 21 December 2026, counted from the ticket files and from GitHub. The bad numbers are in here
too.

## The numbers

| What | Count |
| --- | --- |
| Tickets an agent sent to Review as finished | 2,496 |
| ... sent back at least once | 469 (19 %) |
| ... of these, only because the pull request had not merged yet | 334 |
| ... of these, because work or evidence was missing | **135 (5 % of all)** |
| Merge queue groups tested | 1,320 |
| ... red, so nothing in them merged | **625 (47 %)** |
| ... red groups with several pull requests | 377; the queue tested 327 of them again as smaller groups |
| ... merged while red | 0 |
| Pull requests merged into `develop` | 1,195 |
| Commits that undo earlier work ("Revert ...") | 1 |
| Model cost per merged pull request, at list price | **about $8.90** |

**Sent back.** When an agent says a ticket is finished, orch checks it before a person has to. The simple checks are
a program: is the pull request merged, does every task have evidence, did the recorded test pass? Some tickets then
get a second look by another model, point by point. Most of the 469 were harmless: the work was in the merge queue
and the agent reported too early. The 135 are the ones that matter. There, something was missing: a picture of the
page as built, a test that had failed, or any evidence at all. All but 3 of the 469 are done today.

**Red groups.** The queue puts pull requests together, runs the tests on the combined result, and merges only when
they pass. 1,082 of the 1,195 pull requests merged that way; the other 113 merged on their own checks. Almost half of the groups failed. When a group with several pull
requests fails, the queue tries smaller groups to find the one that breaks. 188 pull requests failed even when they
were tested alone; 171 of those merged later. Some of these failures were real bugs and some were flaky tests or a slow
machine. We cannot separate the two from the data, so we do not claim that the queue stopped 625 bugs.

**Cost.** $10,639 of Claude use at list price, divided by 1,195 merged pull requests. It includes planning,
reviews, dead ends and work that never merged. Much of it ran on flat subscriptions, so this is a
measure of use, not the bill.
It leaves out other vendors' models, single API calls (about $130 in the same weeks), the test machines, and the
time of the one person who decides.

## One incident: three walks with nothing behind them

Before a release, orch opens three tickets for a "walk": install that exact version in a clean test home and use it.
One walk covers the install, one the background services, one the dashboard.

On 29 November, release 54 was ready. This is what happened (times in UTC):

- **05:26** An agent sent all three walk tickets to Review, as passed. The
  [release pull request](https://github.com/severinlindenmann/orch/pull/3522) says so too: "passed, recorded from
  that ci run". The automated tests had indeed passed. But nothing showed that anybody had installed or walked
  that version.
- **05:28** orch merged the release by itself.
- **07:43** The second look read the three tickets and sent all of them back: "the ticket has no task and no
  evidence, only a line pointing at a CI run; nothing says what was walked".
- **3 and 4 December** Agents did the walks on that same version, with pictures and a log of each step. They found
  nothing that would have stopped the release.

So the check worked: a "passed" with nothing behind it did not stay on the record. It also came two hours too late,
because the release did not wait for it, and the real walks came almost five days later. We were lucky that the version was
fine. Checking evidence helps most when the next step waits for the answer.

## What these numbers do not say

- **Not that the code is free of bugs.** They show what was caught. What slipped through is not in the table.
- **Not that one revert means few mistakes.** Agents here fix forward: a mistake gets a new pull request, not a revert.
- **Not that a check is always right.** The second look is a model too, and it can be wrong in both directions.
- **Not that this fits every team.** It is one product, one person who decides, and many agents.

For scale only: from 4 November to 21 December, `develop` took in about 2,650 pull requests (the queue's own not
counted) and 12,800 commits (merge commits included).

## Count it yourself

[`scripts/quality_numbers.py`](../scripts/quality_numbers.py) makes the table. It only reads, and it calls no model:

```sh
python3 scripts/quality_numbers.py --workspace <your workspace> --since 2026-11-24 --until 2026-12-21
```

The merge queue, pull request and revert counts come from this public repository. The ticket and cost counts come
from the ticket files and conversations on our computer; add `--transcripts <folder>` for the cost. Costs use Anthropic's list prices of
3 November 2026.
