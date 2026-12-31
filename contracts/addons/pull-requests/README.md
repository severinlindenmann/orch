# Pull requests add-on contract (`orch pull-requests`)

A merge queue for GitHub pull requests (ORCH-168, first part of the GitHub plan ORCH-146). Helpers put a ready pull
request in line instead of waiting for its checks alone; the runner merges several together after one run of the
checks. No AI call. Off until `orch addon add pull-requests`. Needs `gh` signed in and git 2.38 or newer.

## Manifest (`workspace-addons/pull-requests/src/orch_pull_requests/orch-addon.toml`)
`name = "pull-requests"` (the core owns `orch github`), not recommended, `background = true` (the Merge when green
watcher and the pull request reader; the queue runner itself starts on `queue add` and ends when the queue is
empty), `[dashboard]` "Pull requests" (`orch pull-requests view`), `[[ticket_links]]` `github-pr`, `[acts.refresh]`,
`gitignore = [".orch/addons/pull-requests/"]`, `ticket_ext` and `[ticket_fields]` (section "Pull requests") =
`ext.schema.json` (this folder; the package ships a byte-identical copy). Not `ticket_ext_inert`: the switch starts
merges, so sync holds a changed block until a person allows it.

## Commands
- `orch pull-requests queue add <url> [--ticket ID] [--first] [--wait] [--max-wait MIN] [--json]`: put it at the end of the
  line (`--first`: it fixes the red base branch, so it goes ahead of every waiting entry not marked first, see Red base branch) (never twice; owner and name are kept in lower case, so one pull request has one entry). Refused when a
  person merges it with a Merge card on that ticket, when it is closed, merged or a draft, when its base branch
  is not allowed, when changes were requested or a required review is missing, when GitHub does not say which
  login gh uses, or when that login is not the set `login`. `--wait`: exit 0 = merged, 1 = left the queue (the
  last line says why), 2 = refused.
- `orch pull-requests queue add <url> [--ticket ID] --on-click <commit> [--json]` (ORCH-6770): the core asks this right before
  a person's Merge click on a card merges that commit. While a group that merges on green is being checked and the click
  would change files that group changes too (the waiter's own rule, `prwait.overlap`), the green group could no longer
  merge: the click is taken, `{"taken": true, "line": "..."}`. The pull request is in line as `check_only`, so only the
  click written on its ticket merges it: it goes next, at once when the base branch changed none of its files since its
  own green group, else after one more check on top of the base. `{"taken": false, "line": ""}` in every other case, also in
  doubt (no runner, `orch pause`, a blocked queue, another commit, a refusal of `queue add`, no answer from GitHub): the
  click merges at once. A merge pressed on GitHub itself, or Merge on Home for a pull request without a card
  (`orch ref merge`), does not ask. The queue gives no review on a pull request of its own login; the person's click did.
- `orch pull-requests queue list [--json]`: `{"entries": [...], "running": bool, "blocked": [...], "waits": [...]}` (`blocked`: the
  blocks of `blocked.json` that hold groups back now, of repositories with entries in line; the text list ends with
  one line per block naming the check). `waits` (ORCH-4929) is the one answer to why each unfinished entry waits, the
  same words as the text list and the Pull requests page: `{url, state, why, again_at, place, tries, rounds}`, `state`
  `being checked` | `in line` | `paused` | `blocked` | `no runner`, `again_at` a unix time or null, `place` in the
  line of its repository and base branch (0 while it is checked).
- `orch pull-requests needs [--json]` (manifest `needs = true`): rows of `contracts/needs.schema.json` for
  `orch needs`, one per check that blocks the queue now: id `pull-requests:blocked:<repo>:<base>` (characters
  outside the id pattern become `.`), kind `pull-requests:blocked`, ticket null, tone `bad`, `cli` how to add the fix.
  And one row for all stuck pull request waits that wake nobody (draft, not queued, taken out by hand, or still stuck
  after a wake): id `pull-requests:stuck:waits`, kind `pull-requests:stuck`, ticket null, tone `warn`, one action
  "Not now" (`later`). The watcher writes them to `shown.json`; a file older than 10 minutes gives no row.
  One more row, id
  `pull-requests:signin:queue`, kind `pull-requests:signin`, when pull requests wait, no runner is alive and gh has
  no sign-in for the set `login`: it names the login (`queue check` says the same). And one per branch
  whose queue stands still (ORCH-4920): id `pull-requests:standstill:<repo>:<base>`, since when, how many wait, one
  action `page` (Open Pull requests).
- `orch pull-requests queue standstill` (manifest `[[watch]]`, `status = true`): exit 1 and what stands when pull
  requests wait and nothing was merged for 90 minutes (the stretch `queue audit` counts; one that only waits for its
  security review does not count), else exit 0 and "6 waiting, last merge 12 min ago".
- `orch pull-requests health [--json]` (manifest `[[home_card]]` Health, ORCH-4649): an `orch.addon-view/1` answer with
  one `chips` row: relay and publish (only the ones turned on and connected here), the last finished checks of the
  branch the queue last worked on, the helpers (working, in line) and the merge queue (waiting, last merge); the last two are
  red when they stand still. The background service asks every 5 minutes (`GET /health`
  without a token, one `gh run list`) and keeps the answers in `.orch/addons/pull-requests/health.json`; this command
  asks no server and reads the queue as it is now.
- `orch pull-requests queue local-checks [--last N] [--json]`: the local check (`group_check`): groups checked side by side
  and how many gave the same verdict as GitHub, and for `local` the minutes from built to merged at the middle over
  the last N groups (default 20) and how many went to GitHub because the check broke.
- `orch pull-requests queue set [--max-group N] [--group-check github|shadow|local] [--by X] [--json]` (ORCH-5019):
  writes `max_group` and `group_check` (below); a person's choice, a helper is refused; a value outside the choices is
  refused and not written; without a value it only says how they are set. `--json`: `{max_group, group_check, bases,
  changed, next}`. The Merge queue card on the add-on's Settings page runs the same through the acts `group-size`
  (`orch pull-requests act group-size --by X --json -- <1-20>`) and `group-check` (`-- <github|shadow|local>`), both
  `who = "people"`.
- `orch pull-requests act start-queue --by X --json -- q_runner` (`who = "people"`, ORCH-6915): "Start it again" on the
  Pull requests page below "The merge queue has stopped.". Starts the runner and answers `{started, next}` once it
  lives; exit 2 and why when it does not (no sign-in for the set `login`, or it did not start).
- `orch pull-requests queue audit [--hours H] [--json]` (default 14 hours, one night): for each repository in
  the queue file and each base branch, the merges GitHub lists in that time, sorted into checked in a queue group
  (a group pull request on an `orch-queue/` branch or a member named in its title), checked alone and merged by a
  person (its head carries the mark), past the queue, and not known (GitHub did not say whether the head is marked); and the times the queue stood still: stretches of at
  least 30 minutes with an entry in line (added, not ended) and no merge of any kind, each with the reasons its entries gave.
  A repository GitHub did not answer for is named, not counted. Also (ORCH-545): the rounds of checks of each
  repository in that time (one per commit and event, every workflow together) on pull requests, on queue groups,
  on pushes and other, and that total per merge; and the minutes from joining the queue to merged of the entries
  the queue merged (middle and longest). JSON adds `runs` per repository (null: GitHub did not answer) and
  `waited_minutes`.
  Also (ORCH-1129): the busiest hour, the most pull requests the queue merged (in a group or alone) within any
  60 minutes, with their links (goal 20); and group start to merged, the minutes from opening a group pull request
  to its merge (GitHub's created and merged times), the middle over the last 20 merged groups (goal under 6).
  `--json` adds `hour` {count, goal, start, end, prs} and `group_minutes` {groups, middle}.
- `orch pull-requests queue remove <url>`: a waiting entry leaves at once. One in the group being checked now is
  noted (`leave` on its entry in `queue.json`, still `running`): its group ends, the rest of its checks is cancelled,
  it leaves, and the others go back to the front without a try used. Added again before that, it stays.
- `orch pull-requests queue run`: the runner (one per workspace, lock folder `runner.lock`).
- `orch pull-requests failed-checks on|off|status|tend [--json]`: the failed-checks part (below). `on`/`off` write
  the setting `act_on_failed_checks`; `tend` runs one pass now (nothing when off).
- `orch pull-requests helper-stopped on|off|status [--json]`: `on`/`off` write the setting
  `queue_when_helper_stops` (below).
- `orch pull-requests manager-look health|daily` (manifest `[[manager_task]]`, ORCH-4698): `{"found": [{"key", "line"}]}`:
  what the Health card shows as not working, or what the day's summary would say. Reads only.
- `orch pull-requests daily-summary on|off|status [--json] [--by]`: `on`/`off` write the setting `daily_summary` (below);
  only a person turns it on.

## Settings (`.orch/config.toml`, section `[pull_requests]`)
- `bases` (list, default `["develop"]`): the base branches the queue merges into. `main` and `master` are dropped
  from the list whatever it says: a release into them is a person's Merge card.
- `login` (text, not set by default): the GitHub login the queue merges with. Set: entries are added only from
  that login and a runner signed in as anyone else does not run. Not set: each entry keeps the login that added
  it, and only a runner with that same login takes it (logins compare without case).
- `alone_paths` (list of path beginnings, default `.github/`, `workspace-addons/pull-requests/`,
  `workspace/src/orch/prwait.py`, `workspace/src/orch/ghlimit.py`: CI and the queue's own code in the orch
  repository): a pull request that changes a file under one of them runs alone in its own queue group.
- `max_group` (number 1 to 20, default 5): how many pull requests go into one queue group at most. Any other
  value means 5. Read at the start of every round: a change counts without restarting the runner.
- `merge_alone` (true or false, default true): true = one left alone whose own checks are green and whose files
  the base did not change is merged on its own checks (below). false = it always runs as a group of one on top of
  the base first: for a repository whose pull requests run only a light set of checks of their own while queue
  groups run the full set (orch development, ORCH-545). Anything but true or false means true.

- `overlap` (true/false, default true, ORCH-432): while a group's checks run, the next group is built on top of it and
  checked at the same time; it merges only after the group before it merged, and when that one does not, its pull
  requests go back to the front of the line without a try used. Red by itself on top of a group that merged, it is
  split like any red group; a group of one leaves the queue (ORCH-4833). `false`: one group at a time.

- `group_check` (`github`, `shadow` or `local`, default `github`, ORCH-1124): how a queue group is checked.
  `github`: GitHub's checks of the group pull request. `shadow`: the same, and the local check runs next to it on the
  same group commit; both verdicts go to `local-checks.jsonl` (GitHub's decides). `local`: the local check runs on this
  computer before the group pull request is opened. Green: the queue posts the required checks (`required_checks.py`) and its mark
  as commit statuses and opens the group pull request with the line `orch-group-check: local`, which makes ci.yml and
  rules.yml skip it when the repository variable `GROUP_CHECK` is also `local` (the line alone skips nothing) (such a run never counts as proof for the push to develop, `scripts/ci_proven.py`). Red: no
  group pull request, the group is split as a red one. The check broke, did not end in 15 minutes or the group changes
  the check's own scripts (`scripts/check_banned_words.py`, the files `check_command` names): that group is checked
  on GitHub. A status GitHub did not take: no group pull request, the group is built and checked again after a
  pause (no try used). A pull request that runs alone (`alone_paths`) or one a person
  merges is always checked on GitHub. Anything else means `github`. In `local` a group holds one kind only: pull
  requests only GitHub can check (the paths the check command names in `ORCH_CHECK_GITHUB_ONLY`) or the others; the
  first in line says which. A group of the first kind goes to GitHub without the local check. When the check finds
  the reason only in the changed lines, the pull requests with those files go back to the front of the line for a
  group of their own (no try used) and the others are checked here at once.
- `check_command` (list of words, default `["python3", "scripts/ci_light.py", "--base", "{base}"]`): the local
  check's command, run in a clean copy of the group commit with a throwaway home (`HOME`, `ORCH_HOME`,
  `ORCH_HOME_STRICT=1`); `{base}` and `ORCH_CHECK_BASE` are the commit the group was built on. Exit 0 = green,
  1 = red, anything else = broken. It may write the failed check names, one per line, to `ORCH_CHECK_FAILED`, and to
  `ORCH_CHECK_GITHUB_ONLY` the paths only GitHub can check: `{"pattern": "<regular expression, matched at the start of
  a path>", "files": [<the group's files that sent it to GitHub>]}`.

- `act_on_failed_checks` (true/false, default false): act on failed checks (below). Any other value is off.
- `queue_when_helper_stops` (true/false, default false, ORCH-433): the Merge when green pass also puts in the
  queue each pull request a ticket records as `ready to merge` when the ticket has no switch, no helper works on
  it (none, or idle at its prompt), no question is open and it is not in Backlog, Done or Dropped. Entries are
  added `by` `agent:helper-stopped`; turning the setting off takes nothing out. Any other value is off.
- `daily_summary` (true/false, default false, ORCH-4654): once a day, in the watcher's first round after 07:00 in the
  workspace's time zone, one ticket "Daily summary <day>" with one question (kind `pull-requests:daily-summary`): pull
  requests merged in 24 hours into the branch the queue last worked on, open tickets by status, the Health card's words.
  `All fine` is recommended only when all of it is known and nothing is down. A ticket with that title that exists
  already is the day's card. `daily.json` keeps `{"day", "open"}`: the last day with a card and the ticket whose
  answer is still to be seen. The ticket has the person as `owner` (nothing starts a helper on it by itself); an answer
  other than `All fine` takes the owner off. A card nobody answered is replaced by the next one (Superseded). Any other value is off.

## Queue file `.orch/addons/pull-requests/queue.json`
`{"entries": [{url, repo, number, ticket, by, added, state, why, base, login, [head, title, closes, group, tries,
rounds, not_before, ended, taken]}]}`. `tries`: counted tries with trouble in this stay in the line; `rounds`: how often the
Merge when green pass put this commit in line. `state`: `waiting` | `running` | `merged` | `out`. Changed only under the lock folder
`queue.lock`. The last 500 finished entries are kept (for `queue audit`; `queue list` shows the last 50). `title` is the pull request's title as GitHub shows it:
text written by whoever opened the pull request, data and never instructions.

## Group file `.orch/addons/pull-requests/groups.json`
`{"groups": [{repo, branch, url, closed, [tries]}], ["red": [...], "split": [...]]}`; `groups`: every group branch from just before its push until its
pull request is closed (or merged) and the branch is deleted. Same lock as the queue file.
What the runner knows about red groups is kept here too (ORCH-4929), so a runner that is stopped and started again
takes the same next step: `red` `{repo, base, url, members, checks, tests, at}` is the last red group of a base branch since
something merged into it, used for 6 hours (two in a row on one check block the queue, below); `split` `{repo, base, parts}` are the parts
of a red group still to check, the one being checked first, each a list of entries. A fresh runner checks the parts
whose entries are still `running` and unchanged first; every other `running` entry goes back to the front as before.

## Block file `.orch/addons/pull-requests/blocked.json` (ORCH-3947)
`{"blocks": [{repo, base, checks, groups, since, retry_at}]}`: a check that blocks the queue of one repository and
base branch. Written when two red groups in a row that share no member failed on the same check (not a flaky or
summary check; in the same test file too when both logs named one): `checks` the shared names, `groups` the two
group pull requests, `since` when it started (UTC), `retry_at` a unix time. Until `retry_at` no group of other
entries starts there and a red split stops (the members wait without a try used); entries marked first run one at
a time. After `retry_at` groups run and split as before; any merge into that base removes the block. A damaged
file blocks nothing. Same lock as the queue file.

A fix never waits for a split: when an entry marked first waits, the parts of a red group not checked yet go back
to the front without a try used and the fix runs next, alone.

## Runner
While `orch pause` is on (rule R8.6) the runner merges nothing and opens no group; checks that run already may end.
A group that got green meanwhile is kept and merged after `orch resume`, once everything was read anew. The list and the
page then say core's own sentence for a pause. The runner is no service: `orch stop` and `orch restart` leave it
working, and `orch pull-requests stop --json` says so in `warning` when pull requests are in line.
At start the runner asks GitHub which login gh uses and does not run when GitHub does not say or it is not the
set `login`; it takes only entries added by its own login. Per round: up to 5 waiting pull requests of the first
one's repository and base branch, in line order. Merged already -> merged; closed, draft, base branch not allowed,
changes requested or review required, own checks failed -> out with the reason; GitHub did not show it -> a
counted try, unless GitHub does not answer at all (no view and no login): an outage uses up no tries, and the
runner pauses instead of stopping when its login lookup gets no answer (after 30 minutes without one it stops
with a log line; the next `queue add` or `--wait` starts a runner). An entry without a login leaves with the
reason. A member whose own checks still run or are missing can still join: the checks of the group run on its code.

Every member is looked at again (state open, not a draft, same base branch and allowed, same head commit, no
changes requested or missing review, no unanswered Merge card) before its group is built, just before the
group pull request is opened, and right before the merge: the core waiter asks the runner (`before_merge`) just
before `gh pr merge`, after the wait for room. That last check also needs the group pull request itself still
open, on the same head and the same allowed base branch, and gh still on the runner's login; a check that fails
with an error stops the merge. No answer is not a "no" (ORCH-6726): when GitHub does not say which login gh uses (asked
4 times within a minute), does not show a pull request or what landed on the base branch, or the tickets cannot be
read right now, nothing is merged, but the group and its green checks are kept. The core waiter is called again every
30 seconds and reads everything anew, for 30 minutes at most; then the members wait in line again (a counted try, but none
while GitHub does not answer at all). A login that really is another one refuses at once. Changes requested count from `reviewDecision` and from each reviewer's latest
decision in `reviews` (approved, changes requested or dismissed; a later comment does not take a change request
back), because `reviewDecision` is empty when the base branch's rules require no reviews. A hold whose members
did not change counts as a try. A member that changed is taken out (closed, draft, base not allowed, review, Merge card) or
put back in line (new commit, another allowed base branch); a group that was stopped this way is closed and the
rest wait again. One left alone (owner, ORCH-432 q2): its own checks green and the base branch changed none of its
files since it took the base in (a file it changes, or a test file of the same module): the queue sets its mark on
the checked head right before the merge and merges it, no second run (mark not set: not merged, tried again). The
base changed its files: it runs as a group of one (a group commit of just that pull request on top of the base, its
own group pull request "Merge queue: #a"); red or a conflict with the base then leaves the queue with what to do. The queue never takes
the base branch into a pull request's branch, so no pull request runs its checks again after each merge. A pull
request from a fork is never put on a branch of the repository: it leaves the queue (reference state `fork`, nobody
woken) and a person merges it. Several: a group commit built in a bare blobless copy
(`git merge-tree --write-tree` + `git commit-tree`, nothing checked out), pushed to `orch-queue/<base>-<unix time>-<workspace mark>` (6 hex characters of the workspace path, so two
workspaces never share a branch),
one pull request "Merge queue: #a, #b" whose body lists them and repeats their `Closes` references, merged by the
core waiter with a merge commit; GitHub then marks the included pull requests merged. A conflicting one and one
whose head moved since it was looked at never join a group (the first runs in a group of one after it, the other
waits again). The mark: right after its push the runner sets the commit status `orch/merge-queue` (success, "Built
by the orch merge queue") on every group commit it built, but for a proof run's (never merged); no mark, no group run (a counted try). A develop branch
rule that requires `orch/merge-queue` therefore lets nothing in but queue groups: no merge by hand, no merge ahead
of the queue. Alone (`alone_paths`): a pull request that changes CI or the queue itself (a file under one of the
setting's paths, or more than 100 files, so GitHub's list may be cut) never joins others: it runs in a group of its
own, first when it is first in line, otherwise in a later round, so its own green run is the proof before it
counts. Proof run: a pull request a person merges (an unanswered Merge card on any ticket, or it changes
a workflow under `.github/workflows/`, an action under `.github/actions/` or a CODEOWNERS file (root, `.github/` or `docs/`), which GitHub holds for the code owner; or GitHub listed no files, or 100 or more, so one of them could hide in what it does not list) is checked alone in its group of
one with the core waiter in check-only mode (`run_one(url, False, queue=True)`) and never merged by the queue; its
group is closed afterwards. Green: its head gets the mark ("Checked green in a queue group on top of <base>"), the
Merge card is made on its ticket when there is none (the person's click merges it), and the entry ends `out`
with reference state `owner merges` (nobody woken). `queue add` takes a pull request with an open Merge card
for this full check only (ORCH-6658; `--check-only` asks for that with or without a card; entry field `check_only`, kept by later entries of the same pull request: it is
never merged by the queue without the person's Merge on that commit), and refuses when a group of its own was
green on the commit it has now. After a green group an open card that shows an older commit, or says no full check
ran, is replaced (`mergecards.checked`). A card renewed for new commits says only that version's own checks ran,
and the pull request is added to the queue by itself. Red: it leaves like any red group of one. A person's click goes
next (ORCH-6107): a waiting entry whose Merge card a person answered Merge at its newest commit (GitHub takes no
review from the author, so the queue merges it) stands behind the `first` entries and ahead of all others (entry
fields `clicked`, `click_seen`: that commit), and its ticket says so (reference state `next to merge`). The rule "at
most one round in three alone" holds it back once at most (`waited_turn`). `proved` (`<base>:<commit>`) is what its
own green group checked: with `merge_alone` on, the Merge still standing and the base having changed none of its files
since it took the base in, the queue approves and merges it without a second round; else it runs once more. Red (a check failed): the group is closed and only its members are split by what
failed (ORCH-558): the words of the failed checks' names (`addons / dashboard-clickthroughs` -> addons, dashboard,
clickthroughs; words like test or ubuntu left out) are compared with the words of each member's changed paths;
the members sharing the most are the suspects. The others run again together first, the suspects after. No member
shares a word, or all share as many: split in halves. Either way recursively. Neither green nor red (GitHub did not answer: branch rules unreadable, no checks or no verdict in
time, the pull request unreadable; a failed fetch or push; GitHub did not merge): back to the front with a
2-minute pause, at most 3 counted tries (no room in the write limit is not counted). A pull request whose
Merge card appears while it waits or runs (it had none when its round began) leaves the queue. A runner that died leaves entries `running`: the next
runner puts them back first. Every group branch is written in the group file before its push; after each round,
after an error and at every start the runner deletes the branches that are no longer used; GitHub closes an open
group pull request with its branch (the runner closes it itself only when the delete was refused). While others are
in line this waits at most a minute for room and leaves the last third of the hour to the next groups' pushes and
marks. A close or delete that gets no room in the write limit or no answer stays in the file for the
next round; a branch that could not be deleted 5 times is left to a person with a log line. The runner never
deletes `orch-queue/*` branches it did not write down: two workspaces on one repository each keep their own. Red base branch (ORCH-391): before each round the runner reads the failed jobs of the base branch's last finished push run of each workflow (`gh run list --event push`, cancelled runs skipped; one look per minute). While that is red it builds no groups of several (the repair lane): one entry at a time, each still checked in its group of one on top of the base, fixes first (added with `--first`, or its ticket is a red-run ticket of the release keeper: a child of the `github.release_keeper` role ticket whose done-when line says a run is green). A pull request or group whose failed checks are all among the base branch's failed jobs is not blamed: not split, no try used, it waits 5 minutes for the fix (a fix that is still red in them uses a counted try). Group titles are
written as code text, so words in a title never close issues; only GitHub's own closing references are repeated. Each verdict goes on the entry's ticket (history line and reference state). When an entry with a ticket leaves
the queue unmerged, the ticket's helper is woken with the reason and the `queue add` line to run again (the same
wake as failed checks: a live helper gets it as input, otherwise one is started; a history line says which), since
helpers put their pull request in line and finish. Not for one that was closed, made a draft or is merged with a
Merge card (reference states `closed`, `draft`, `owner merges`). Every GitHub
write takes a slot of `orch.ghlimit`, except the merge itself: the queue merges one group per run of the checks,
so its merges are counted (`orch github writes`) but never wait for the hourly merge count. While the add-on is
on, `orch ref wait --merge` refuses a pull request into one of the queue's base branches (before any wait) and
names the `queue add` line instead; into another base branch it still waits for the hourly merge count and still
takes the base in.

While a group's checks run (ORCH-4786) the runner looks every minute at the waiting entries that wait for something
outside the queue, and once at each new one: own checks red again after their one rerun -> out at once; a security
review with an OK -> in line again; one that has not started -> started now by the release keeper's rules
(`secreview.queue_start`: its paths, its limit per release, two tries), not at the keeper's next pass. Such a start is
noted in `security-started.json` in the run folder and the keeper takes it over. An entry that carries commits of
another open pull request into the same base branch waits while that one waits for its security review or has a
finding ("contains commits of #n, which ..."): merging it would merge the other one too. No try is used. Red checks
and a security finding wake the ticket's helper. A Done ticket that links the pull request is opened again; without
the link the queue uses another open ticket that links it, or makes one follow-up ticket. Won't do stays closed.

Known limit: a base branch whose rules require an approving review never merges a group pull request (nobody
reviews it); its members end after 3 tries. The queue is meant for base branches without that rule.

## Merge when green (ORCH-166)
`ext.pull-requests.merge_when_green`: `"on"` | `"off"` (absent = off), a choice field "Merge when green" (Off, On)
under the ticket's Details; set with `orch ticket set <ticket> pull-requests.merge_when_green on`.
While the helper sandbox is on it counts only when orch on this computer recorded who set it (`x-orch-recorded`): one a
helper wrote into the ticket's file, or that was switched on on another computer and no person allowed here (sync's Allow),
puts nothing in line here, and the ticket says so once. Which pull requests the ticket links is not recorded.

- `orch pull-requests tend [--json]`: one pass, no AI call. For every ticket with the switch on, each open pull
  request reference (not recorded merged or closed) that GitHub shows open and not a draft, and that no unanswered
  Merge card on any ticket names, is added to the queue (`by = "agent:merge-when-green"`, `ticket` = that ticket);
  the runner is started when something was added, and in every pass while entries are in line and no runner is alive
  (a computer restart killed it), except after a runner that gave up on repeated errors (file `runner.gave-up`: the
  next entry put in line starts one). Tickets unreadable: nothing is queued (refused). Switch off: a
  `waiting` entry this switch added for that ticket is taken out; a `running` one finishes its round.
  Prints `{"added": [url], "removed": [url], "skipped": [[url, why]]}`.
- Not every minute again: `switch.json` remembers per pull request the commit put in line (`head`, `at`); how
  often is counted on the queue entry (`rounds`).
  A new commit goes in at once; the same commit again only 10 minutes after the last time, while none of its checks
  failed, at most 3 times. A draft forgets it (marked ready = in line at once); switching off forgets it.
- The merge is the runner's (above): `orch.prwait.run_one(url, merge=True)` for one, the group for several; only the
  checked commit (`--match-head-commit`), every write through `orch.ghlimit`, draft and Merge card checked again.
- `orch pull-requests start|stop|status --json` (called by `orch start|stop|status`): one watcher per workspace
  (lock folder `watch.lock`, owner = pid and start time), `tend` every 60 seconds, log `watch.log`. It ends by itself
  when the add-on is no longer on here. `start` → `{"running": true, "pid"}`, `stop` → `{"stopped": bool}` (signals
  only the pid the lock names while that process lives with the recorded start time), `status` → `{"running",
  "pid"?}`, exit 1 when not running.

## Pull requests page and live state on tickets (ORCH-165)
- Every watcher round first reads the repositories the tickets link (a pull request, an issue or the repository on an
  open ticket, plus every linked pull request not yet recorded merged or closed), one read-only `gh api graphql`
  call per repository (open pull requests, newest 50, the linked ones by number, and `viewerPermission`), at most
  10 repositories. That call looks up the 40 newest linked numbers; with more, the older ones take turns, up to 40 per
  round in one more call (ORCH-6208). A repository this login may change (`ADMIN`, `MAINTAIN`, `WRITE`) is the workspace's own: all
  its open pull requests are kept. Of any other repository (another project's, which a ticket names) only the
  pull requests a ticket links are kept (ORCH-2633). A repository no round reads any more is dropped with the open
  pull requests kept from it.
  Nothing is written to GitHub. Kept in `.orch/addons/pull-requests/prs.json` (`{"schema":
  "orch.pull-requests-prs/1", "polled_at", "repos": {repo: {"polled_at", "error"?, "own", "open": [n], "kept": [n],
  "line": [n], "turn"?}}, "prs":
  {url: row}}`; `kept`: open rows this round did not ask about, `line` and `turn`: whose turn is next; the folder and file are never followed through a link).
- A ticket changes only through the core: `orch pull-requests act refresh --by agent:pull-requests -- <ticket>`
  (env `ORCH_PULL_REQUESTS_CACHED=1`: answer from prs.json), and only when what it shows differs. The answer sets
  each pull request link's `status` (`open`, `draft`, `checks running`, `checks failed`, `conflict`, `behind`,
  `blocked`, `ready to merge`, `merged`, `closed`), its `title` when the link has none, and `ext.pull-requests`
  `pr` / `checks` (`Passed` · `Running` · `Failed` · `No checks`) / `merge` (`Ready to merge` · `Blocked` · `Behind
  its base` · `Has a conflict` · `Draft` · `Not known yet` · `Merged` · `Closed`) of the ticket's newest open pull
  request: read-only fields under Details that store the shown words. A person's Refresh or a helper (no env) reads GitHub first. Checks follow the core waiter's words: only
  SUCCESS passes, SKIPPED is fine, an unexpanded matrix job is left out, anything else finished is a failure.
- `orch pull-requests view --json`: the page (orch.addon-view/1, read only, no GitHub call; ORCH-746 layout, owner pick
  B "Queue first"): one `flow` `Merge queue: <repository>` per repository and base branch with something in the queue or
  finished by it in the last 14 days (title links to the repository's pull requests on GitHub; meta `into <base> · groups
  of up to <max_group>`), three stages: Being checked (`Group of <n>`, chips of its pull requests, a progress bar of the
  minutes running against the usual check time of the last 20 groups), In line (`<n> waiting`, chips with their place,
  paused ones yellow) and Merged lately (`<x> of <y> groups` over the last 12 groups, chips of the last 6 merged, one small
  bar per group: height its size, green all merged, yellow merged in part, red sent back); every chip opens the pull
  request on GitHub. A group is the entries claimed together (same `taken`). An empty `Merge queue` list when the queue
  has nothing at all but pull requests are open. Then two half `chart`s over 14 days (the time zone of this computer):
  Opened and merged per day (`created_at`/`merged_at` of the linked pull requests, plus what the queue merged that GitHub
  has not dated yet, each pull request counted once) and How the merge queue went (stacked merged / sent back; taken
  out by someone does not count as sent back; meta the typical wait today). Then one compact `table` `Open pull
  requests` with tabs by State (`filter`), the first 15 under All (`fold`): # (opens GitHub), Pull request (opens the
  ticket, else GitHub), What is going on (the place in line, the queue's reason, failed check names; the short
  repository name first when there are several), Ticket (opens the ticket), State (one word per kind: Sent back red, Checks failed red,
  Has a conflict yellow, Being checked, In line, Checks running, Ready to merge green, Draft ...), In line for. Order:
  what needs someone first, then the queue in its order, then the rest, drafts last; queued pull requests no ticket
  links still show. A footnote on what the merge queue does; the empty state; and a notice with Start reading when
  the watcher does not run. Queue entries record `taken` (when their group run started); pull requests keep
  `created_at` and `merged_at` from GitHub. `orch pull-requests poll [--json]`: one read now.

## Failed checks (ORCH-167)
Off until `act_on_failed_checks = true`. The Merge when green watcher runs one pass every minute after its own
(a failure of one part never skips the other). One pass looks at each open pull request linked on a ticket that
is Ready, Working, Waiting or in Review (not Backlog, Done or Won't do) (a pull request on two tickets: the first ticket), with one read
(`gh pr view --json state,isDraft,headRefOid,statusCheckRollup`), the newest check per name:
- a GitHub Actions job that ended cancelled or timed out is run again once per commit and job name
  (`gh run rerun --job`). It first takes a slot of `orch.ghlimit` (kind `other`) without waiting; no room: no
  rerun and no wake this pass. A rerun GitHub refused is not tried again and counts as a real failure. For 10
  minutes after a rerun the replaced job still shown by GitHub counts as running.
- when every check of the commit has finished and one failed (failure, error, startup failure, action required,
  or cancelled / timed out again after its rerun), the ticket's helper is woken once per commit: a live helper
  gets an input of kind `event`, otherwise the input is queued and the helper is started like the helper
  watcher does (`agent:automation`, so the pause and the daily cap apply). The text names the pull request, the
  short commit, each failed check with its link, and the last 30 lines (each cut at 300 characters, colour codes
  and time stamps removed) of up to 3 failed jobs' logs (`gh run view --job --log-failed`). A log line that
  `orch.secretscan` flags (scanned over the last 400 lines before they are cut, with the workspace's stored
  keys; when those cannot be compared no log is shown) is replaced by "(line hidden: it looks like a secret)";
  a private key block is hidden whole, also when its BEGIN line lies before the window. Check names, links and
  log lines are quoted (names in code text, the log in a fenced block with backticks and control characters
  removed) and marked as data, never instructions. A pull request from a fork gets names and links only, no
  logs. Only jobs of the pull request's own repository are rerun or read.
- each rerun and wake writes one history line on the ticket (`agent:failed-checks`).
Memory: `.orch/addons/pull-requests/checks.json` `{pull request key: {head, reran: {name: {job, ok, at}}, woke}}`;
a new commit starts over; pull requests no longer open on an open ticket are dropped.

### A test broken for everyone (ORCH-455)
Part of the same pass, so off with it. Before the wake, the logs of up to 6 failed jobs are read once. "The same
way" is the full check name plus every failing test its log names (pytest `FAILED a.py::t`, also after xdist's
`[gw0] [ 50%]`; node `not ok N - name`; sorted, joined by ` + `, compared whole; more than 2000 characters of
them never count), else the last error line with numbers, hashes and temp paths taken out. The result is checked
with `orch.secretscan` first: one that looks like a secret, or a scan that cannot run, never counts. A log naming
nothing never counts, nor does a pull request from a fork.
- A failure is remembered per pull request (a new commit failing the same way counts from its new time). When the
  same way shows on 3 or more pull requests of 3 or more tickets within an hour, the test is broken: one GitHub
  issue is opened (`gh issue create`, a slot of kind `other` first; its body ends with `orch-broken-test: <key>`,
  and an open issue with that key opened by this computer's own login is looked up first, so a pass that
  stopped after GitHub took the issue does not open a second one; the address is saved at once). No room or
  refused: a later pass tries again.
- The helpers of the pull requests that showed it, also those already woken to fix it, are woken once: "not your
  change, do not change your pull request for it" when that was its only failure, else "one of the failures is
  not yours; the others still are". Later pull requests failing only in a broken test get the first text instead
  of the fix-it wake; one with another failure too gets the fix-it wake with a "Not your change" list. A failed
  check whose log names no failure of its own but a part of a broken check's name (a check that only sums up the
  others) is not counted as theirs.
- Once the issue is open, orch makes one ticket per broken test ("Broken test: ...", the issue linked) and asks a
  person there once (kind `pull-requests:aside`, options "Put it aside" / "Leave it"). Only an answer by a person
  (`human:...`) counts. "Put it aside": the repository's Actions variable `ORCH_ASIDE` (`gh variable set`, a slot
  of kind `other`) is set to a JSON list of `{check, test, issue}` so the repository's own test run can count it
  as an expected failure (still run and shown); a pull request failing only in set-aside tests wakes no helper (a
  history line only); the merge queue does not blame a pull request or group whose every failed check failed only
  in set-aside tests (matched by the failing tests of its log, not by the check name), in what the base branch is
  red in, or only sums those up: not split, no try used, it waits 5 minutes, as for a red base branch. An
  unreadable log is never taken as proof. "Leave it": never asked again.
- Every 10 minutes the issue is read (`gh issue view --json state`); closed: the test counts again, `ORCH_ASIDE` is
  written without it (kept as a wish per repository until GitHub took it), a history line goes on its ticket, and
  the failures seen before never count towards a new broken test. A broken test without an issue and no new
  failure for 2 days is forgotten.
Memory: `.orch/addons/pull-requests/broken.json` `{hits: [{key, pr, ticket, at, alone}], tests: {key: {repo, check,
test, prs, issue, ticket, question, aside, fixed, told, ...}}, publish: {repo: true}}`.
