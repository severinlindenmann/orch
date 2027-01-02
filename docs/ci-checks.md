# Required checks per place

The one written list of which checks run where and which of them can stop a merge (ORCH-453, from the CI review of
the night 17/18 Nov, ORCH-446). Change it in the same pull request as the workflow it describes.

Words: **required** = a red result stops the merge. **Shown** = it runs and shows its result, but cannot stop
anything. **Known red** = a system that is red today and has an owner and an end date (table at the end); its
steps are marked `continue-on-error`, so its check stays green and only a warning names the failure.

## How a red check stops a merge

- GitHub (rule on `develop`) requires two checks: the **final ci check** (the last job of `ci.yml`, green only when
  every called job passed or was skipped) and **banned-words** (the `rules` workflow).
- The orch merge queue (pull-requests add-on) reads **every** check of a queue group: one failed, cancelled or
  timed-out check drops the group. So a known-red part must never report a failed check: known red sits on the
  steps, never on the job (`brand/tests/test_ci_known_red.py` keeps it so), queue groups run no macOS part
  (PR 1473), and Windows parts only for file, process or path code while Windows is not known red (ORCH-1118). Night 17/18 Nov, before both, a known-red Windows check stopped the queue for
  75 minutes.
- Before a red group is dropped, its failed jobs run once more (`orch/prwait.py`, ORCH-1118). The rest of that run
  ends on its own first and is not run again (ORCH-2670): on 30 Nov, cancelling it and running it again with the
  failed jobs put a whole group run (about 25 jobs) back in GitHub's line at once, three times in 13 minutes, next
  to the next group's full run, and 29 jobs waited for a machine (orch's limit is 20, `orch/cibusy.py`).
- The wait for a group's checks ends without a verdict after an hour and the group is built again. Not while
  nothing failed and every unfinished check still waits for a machine at GitHub (state `QUEUED`): then the wait
  goes on, at most 90 minutes more (`orch/prwait.py`, `MACHINE_WAIT_SECS`, ORCH-5099). On 23 Dec GitHub's five macOS
  machines were held by 40-minute phone test jobs of pull requests made ready in one wave; the macOS CLI smoke of
  two groups got no machine within the hour, each group was closed with every other check green, and the next
  one stood at the end of the same line: nothing merged for two hours.
- `main` has no required check on GitHub; the owner merges a release after its pull request into `main` is green.

## Light on a pull request, full once per queue group (ORCH-545)

A pull request into develop on its own runs one **light** job (`scripts/ci_light.py`, about 5 minutes): words and
style, ruff, the workspace tests that import the modules it changed (or a quarter of the suite as a sample when it
changes what all tests share, a module no test imports, or more than a quarter of the suite; the test files it changed
run by name next to that sample, unless they alone are more than a quarter: ORCH-4834; the sample leaves out the files
that already ran whole: ORCH-4872), the rule tests that
read the whole tree (`RULE_TESTS` plus every file named `test_no_*`, `test_*_lint`, `test_*_seams`, `test_*_scan_doors`,
`test_*names*` or `test_spawn_argv`, and the node ids in `RULE_NODES`; about 25 s; they made most red queue groups on
18-19 Nov), the suites of the add-ons it changed, the click-throughs it changed. A new rule test runs on every pull request by its file name alone.
When that sample runs and the pull request also touches the dashboard, the steps run as jobs side by side:
`light (core)`, `light (dashboard)` (with the rule tests) and, when other add-ons changed, `light (add-ons)`. In one
job they took about 12 minutes, over the target of 10 (ORCH-4872). Every other pull request keeps one `light` job and
one machine (`scripts/ci_light.py --parts` says which).

**One `ci` run per branch at a time (ORCH-3112).** A pull request from this repo and a manual run
(`gh workflow run ci.yml --ref <branch>`, the full set) on the same branch share one group, the branch name. So the two
never run next to each other: on 3 Dec a manual run and the pull request run started within 5 s on one branch, about
30 jobs each, and 67 jobs waited for a machine. Only new commits cancel the run before them (a push to the pull
request, or reopening it). A pull request that opens or leaves draft and a manual run wait: opening the pull request
never throws a running full run away, and a manual run started next to a fresh pull request starts when its quick set
has ended, so the pull request shows no cancelled check. A second manual run on the branch waits for the first. Not
changed: queue groups (`orch-queue/...`) and pull requests from forks (one group per pull request, a new push cancels
the older run), pushes to develop (one group per commit, never cancelled by a newer run; only its waiting phone suite can be
replaced, see below), and manual or nightly runs on develop or
main (a group of their own). `brand/tests/test_ci_one_run_per_branch.py` works the two `concurrency` lines out for
every kind of run.

**No copy branches for a full run (ORCH-3639).** The 24 waiting jobs of 9 Dec ~19:45-20:10 UTC were not a queue
restart: the two queue groups opened 2 minutes apart (`develop-1796845476`, `develop-1796845697`) were the next group
built on top of the running one (ORCH-432, setting `overlap`), and both merged. The jobs on top came from hand-started
full runs on copies of a pull request branch (`copilot/monitor-page-fullci`, `-fullci2`, `orch-queue/develop-<job>-fullsuite`):
a copy has a branch name of its own, so it escapes the one-run-per-branch group above and runs next to the pull
request run of the same commit. Start the full run on the pull request's own branch
(`gh workflow run ci.yml --ref <branch>`); it waits for the light run there and needs no copy.

**The light set by hand (ORCH-4863).** `node scripts/spare_mac.cjs light --base origin/develop` runs the same steps on
one of the owner's spare Macs; with none on it runs nothing (exit 75) and GitHub's light job is the check.

**Quick set on a ready pull request (ORCH-1118 q6, owner 24 Nov).** Next to light and banned-words a pull request into
develop runs only what R3.4 asks for: the e2e smoke (the fake-agent F1/F2 scenarios) when it touches `workspace/`,
`workspace-addons/`, `e2e/` or `install.sh`, and the Windows CLI smoke when it touches `workspace/`,
`workspace-addons/`, the installers or `e2e/ci/`; plus, by path, contracts (seconds), the phone smoke set (the phone
build is not in queue groups, owner 20 Nov) and the dashboard pictures (its review card reads them from the pull
request's own run). A pull request that touches the relay path also runs the workspace-to-workspace flows MSG-A to
MSG-G (ORCH-2552, `e2e-w2w.yml`: three jobs at once, `MSG flows (1/3)` to `(3/3)`, each with three test workspaces on a local relay with a scripted helper), and so does
its queue group, so a break of workspace messaging is red before the merge. The relay path is the filter `w2w` in
`ci.yml`: `relay/`, the relay client, Chat, messaging and phone view modules of `workspace/src/orch/`, the automation
add-on's code, the relay contracts, the flows themselves, and the four files that word what every command says
(`cli.py`, `nextstep.py`, `refusals.py`, `errors.py`: the flows read those lines, ORCH-6650). Each flow runs in exactly one of the three jobs
(split by measured time, ORCH-6347 and ORCH-6504; `brand/tests/test_ci_w2w.py` holds the three lists). The servers' build comes from a cache that only a run
on develop writes, so the push to develop that changes the relay path runs the job too. These test servers are built
without link-time optimisation (ORCH-6504; `e2e-story.yml` reads the same cache and sets the same). The phone walk in the iOS
Simulator stays nightly and by hand (`w2w-phone.yml`). With `group_check = local` such a group is checked on GitHub
(`W2W` in `scripts/ci_light.py`). A pull request that touches the relay path or the dashboard (filter `story`: the
dashboard add-on's code, the master library, the story's own files) also runs the story run MSG-STORY (ORCH-5736,
`e2e-story.yml`): one ticket from New ticket to Done across two workspaces, every person step a click in the real
dashboard page, at 1280 and at 390 wide. It is **shown**: its story step is `continue-on-error`, a red story is a
warning with the report and the pictures (artifact `story-run`), and the final ci check does not need the job. It
never runs in a queue group, so a group gets no job more. The nightly full e2e runs it in part `long`, and there a
red story is a red run. Only a story that says PASS counts as green: skipped, a known bug or missing is red. By hand,
`gh workflow run e2e-story.yml --ref <branch> -f times=5` runs it 5 times in a row. Making it required on pull
requests, or running it in queue groups, is the owner's choice.
The heavy jobs run once in the queue group only: the workspace parts (Linux, and Windows for file,
process or path code), the page smoke, the add-on suites and click-throughs, the browser wall (when its files change), clock, relay, publish and transcription.

**New and changed tests once on Windows (ORCH-4807).** From 15 to 22 Dec tests that fail only on Windows closed 45
queue groups; group 5768 held eight pull requests and was red by one new test each from two of them. So a ready pull
request that adds or changes a test file runs exactly those files in one Windows job, `windows-tests`
(`scripts/ci_windows_tests.py`), and the final ci check waits for it, so a red one never joins a group. Only files a
Windows job runs later too count (`SUITES`: the workspace tests, Factory, and the two Backup files of `sync-windows`).
A file too long for the job (`BUDGET_S`, by the measured times in `workspace/tests/ci_times_windows.json`) runs only
its changed tests; the log names it. Code that breaks an old, unchanged test on Windows is still found in the group.

The merge queue can run `python scripts/ci_light.py --rules` (the whole-tree checks above that take seconds) on a
group's merged tree on this computer before it pushes the group. It is **off** in the orch workspace (22 Dec: its
`.orch/config.toml` has no `precheck` line): the light job runs the same checks on every pull request that touches
`workspace/` or `workspace-addons/`. Setting `[pull_requests] precheck = "uv run --project workspace python
scripts/ci_light.py --rules"` (about 35 s a group) turns it on. Red then: the base alone first (red there too = a broken
setting, nobody blamed), then each member on its own; a member red alone leaves the queue at once with the failing
lines, instead of after a 16 minute group run. The full set runs **once per merge queue group** (`orch-queue/…`) on top of develop, whatever
files the group touches. A push to develop whose files equal a green queue group (`scripts/ci_proven.py`: a merge
commit with the tree of its second parent, and a green `ci` run of that parent on an `orch-queue/` branch) runs no
suite again. Contracts, publish, relay, mobile and the dashboard pictures still follow their paths on a pull request.
The local check of a queue group runs no sample of the workspace tests (ORCH-6563). Most of them drive the command
line, so the tests a change of workspace code can break cannot be told from its imports (28 Dec: `tickets_files.py`
broke `test_refusals.py` and develop). A group that changes anything under `workspace/` except test files, or a
contract, ends "GitHub only", where every test runs. The local check runs the changed test files, the test files that
import them and those that name a changed file outside `workspace/` (an add-on: every one that reads `workspace-addons/`).
With the queue setting `group_check = shadow` (ORCH-1124) GitHub checks and decides every group as before, and the
local check runs next to it on the same group commit; `orch pull-requests queue local-checks [--hours N]` shows how
often both gave the same verdict and why a group was not compared. The side-by-side check is extra work for this
Mac, so it keeps to orch's own power limit: one group at a time and no line (a group that comes while a check runs
is skipped), none while the load per processor core is over `[workspace] background_load`, one of the workspace's
background task slots while it runs, a lower priority, and the queue never waits for it. A group GitHub failed and
the local check passed is listed with GitHub's failed checks. The local check runs no Windows part, so a group
whose GitHub run has them (file, process or path code, `scripts/touches_os_code.py`) is not checked here: it ends
"GitHub only" like a group that changes the servers or the phone app, in `shadow` and in `local` (ORCH-1120:
group 3953 of 4 Dec was red on GitHub in three Windows parts only).
With the queue setting `group_check = local` (ORCH-1124) the queue checks a group with the local check on this Mac
instead: its group pull request carries `orch-group-check: local`, ci.yml and rules.yml skip it only while the repository variable `GROUP_CHECK` is `local` (set it with the queue setting; unset, a pull request body alone skips nothing, ORCH-1124), and the push to
develop runs the full set because a skipped group run proves nothing. Pull requests only GitHub can check (servers,
phone app, workspace code, contracts, Windows parts) then run in groups of their own, so they no longer send the others to GitHub.
This check starts only when the Mac has room for a helper (the rule orch starts helpers by); after 10 minutes without
room the group goes to GitHub. While it runs orch starts no helper by itself. A step that is red only in single tests
runs those once more, one after the other: green then lets the group go on and the check names them ("passed on the
second try"); red twice stays red, and so does a test that is skipped the second time or a run a suite's guard failed.
`orch pull-requests queue local-checks` counts them, and a test that needed it 3 times in 7 days gets a ticket
(ORCH-6597). The queue's check and the light check each run in a temp folder of their own (`/tmp/orch-check-…`),
gone at the end, so two test runs on one computer never share pytest's folder (ORCH-6619).

Why: 18 Nov, nearly every pull request ran the full set: 365 `ci` runs for 62 merges (5.9 per merge), GitHub ran
about two full runs at once, pull requests waited up to two hours and the queue merged about one an hour.

### When a queue group looks stuck

Check `orch pull-requests status` in the workspace that runs the queue. A running process does not mean
a GitHub runner has started each job. For the group's `ci` run, compare the job times (UTC):

```sh
gh api --paginate "repos/{owner}/{repo}/actions/runs/$RUN_ID/jobs?per_page=100" \
  --jq '.jobs[] | [.name, .status, .conclusion, .created_at, .started_at, .completed_at] | @tsv'
```

Set `RUN_ID` to the number in the Actions run URL and run this in the repository. A long gap from creation
to start means the job waited to run; a long gap *after* start calls for checking its steps. The final summary
job may not appear until its dependencies finish. If jobs are starting and passing, let the run finish rather
than sending the same work back to the end of the line.

For a workflow change, wait for the green group and the Merge card on the source ticket. Check that the card
names the source PR's **current head**, not a commit from before a rebase. The proof group's PR closes without
merging; look for the *next* group and its members in `orch pull-requests queue list` and the runner log.
Increasing `max_group` does not help a PR that must run alone.

A push to develop is proven only when the group's run has every suite the push then skips green and whole (contracts,
the Linux workspace parts, add-ons, brand, the clock hour of a group, and browser wall, publish, relay and
transcription when the push changed them); a green final ci check over a skipped or missing job is not enough (ORCH-6232).

## A release pull request with tested files (ORCH-6232)

The release keeper runs the full `ci` on a `release-test/...` branch and opens the pull request into main only when
it is green. The release branch merges main with `-s ours`, so the pull request has the very same files, and testing
them a second time cost 57 to 90 minutes. So its `changes` job asks `scripts/ci_proven.py --release`, which answers
**per suite** (`SUITES` there). A run counts only when the git tree is the same (tested commit, release branch tip and
the merge commit GitHub checks out) and it is a manual, not nightly, `ci` run of that commit on a `release-test/`
branch of this repository that ended green less than 24 hours ago. A suite is skipped only when every one of its
jobs, with every part of it, is green in such a run. A skipped, cancelled, missing or unread job, or any GitHub
error, means that suite runs as before. The CLI smoke, the e2e smoke, the story run and the dashboard pictures
always run (a manual run has none of them). A skipped check is green for the final ci check and the release keeper.

## The list

| Check | Pull request into develop | Queue group (`orch-queue/…`) | Push to develop | Nightly | Release (pull request into main + release check) |
|---|---|---|---|---|---|
| final ci check (last job of `ci.yml`) | required | required | runs | runs | required |
| light (words, style, ruff, tests of the changed code and add-ons) | required | | | | |
| windows-tests (the new and changed test files, once on Windows, one job of about 10 minutes at most; ORCH-4807) | required when it adds or changes a test file that a Windows job runs, not while known red | | | | |
| banned-words (rules) | required | required | | | skipped for `release/*` (already checked) |
| headless-launch (rules): every browser start goes through `e2e/headless.cjs` / `.py` (ORCH-615) | runs (the queue stops on it) | required | | | runs |
| contract-vectors (rules): every vector in `contracts/vectors` has a consumer replay test; changed examples that are not additive are warnings (R9.4, `scripts/check_contracts.py`) | runs (the queue stops on it) | required | | | runs |
| workspace, Linux (4 parts) | ² | required, always | runs unless proven | runs | required |
| workspace, macOS (5 parts) | | | runs | runs | required |
| workspace, Windows (16 parts, split by measured time, 20-minute limit) | ² | file, process or path code only, not while known red ¹ ³; the test files its change can break ⁵ | shown (known red), also when proven ³ | shown (known red) | shown (known red), in the release check |
| Windows install as a standard user | | with the Windows parts ¹ | runs | runs | required, in the release check |
| CLI smoke, Windows | required (R3.4) | required, always | | | required |
| CLI smoke, macOS (ORCH-6591, ORCH-6806) | | | runs, also when proven | | required |
| e2e smoke (5 minutes) | required (R3.4) | required, always | | | required |
| workspace-to-workspace flows MSG-A to MSG-G, and the Chat through two dashboards, on a local relay (`e2e-w2w` workflow, three jobs at once, each under 7 minutes; ORCH-2552, ORCH-6347) | required when it touches the relay path (R3.4) | required when it touches the relay path | runs when it touches the relay path, also when proven (it writes the build cache) | in the full e2e | required |
| story run MSG-STORY: one ticket from New ticket to Done across two workspaces, by clicks in both dashboards, at 1280 and 390 (`e2e-story` workflow, one job, about 6 minutes, 11 when the build cache is gone; ORCH-5736) | shown when it touches the relay path or the dashboard | not run | | in the full e2e (part `long`) | shown |
| add-on suites (with `sync-windows`: the Backup add-on's Windows tests on a GitHub Windows runner, ORCH-3869) | in light (changed add-ons only) | required, always | runs unless proven | | required |
| browser wall (the browser add-on's network wall in a closed Linux test world, `browse-wall` workflow, ORCH-4971) | | required, when it touches what the wall reads ⁴ | runs when it touches what the wall reads, unless proven | runs, always | required, always |
| page smoke (Focus and Usage pages, Focus click-through with axe-core: a serious or critical finding fails, #2420) | (ORCH-1118 q6) | required, always | runs, also when proven (ORCH-1457) | | required |
| dashboard click-throughs | in light (changed add-ons only) | required, always | runs unless proven | | required |
| clock (suites at a fake hour, 6 parts per hour by measured time, every suite in exactly one: ORCH-1118, ORCH-6348; a queue group runs 23:59:40 UTC only, every other run 22:30 and 23:59:40: ORCH-4970; quarantined 27 Nov to 4 Dec: ORCH-2363, ORCH-2427) | | required, always | runs unless proven (both hours) | runs (both hours) | required (both hours) |
| quarantined click-throughs (`QUARANTINED` in `clickthrough/run.cjs`; what is on it now: [Quarantine](#quarantine-orch-2363)), `quarantine` workflow (ORCH-2363) | | | | shown (02:23 UTC) | shown (push to `release/*`) |
| contracts | required | required, always |
| publish, relay (two jobs at once: the tests, and the relay browser page click-through, #2495, with the admin page DOM checks `relay/tests/portal-polish.cjs`, ORCH-5337), transcription | (ORCH-1118 q6) | required | runs unless proven | | required |
| real parts (`real-parts` workflow, ORCH-5030): app containers on a real container engine (publish) and the built orch Companion against the relay | | | | runs | |
| mobile | required (smoke set) | not run (owner, 20 Nov: ORCH-1118) | runs, full suite, also when proven | runs, with phone UI tests | required |
| brand (words, tokens, CI time limits, Windows-safe paths: ORCH-872) | in light | required, always | runs unless proven | runs | required |
| full e2e (`e2e` workflow, 03:17 UTC in winter, started by orch: see below; two jobs, `e2e (1/2)` = `rest` and `e2e (2/2)` = `long`, each under the 60-minute limit and about as long as the other: `e2e/parts.py`, ORCH-2399, ORCH-4972) | | | | runs | |
| perf at 10,000 seeded tickets (`perf` workflow: commands, pages, idle minute with the dashboard's share of one processor, ORCH-2507; nightly 02:41 UTC (started by orch, ORCH-3137) against the owner's limits in `e2e/perf/limits.json`, ORCH-525; a queue group that touches `workspace/`, `workspace-addons/` or `e2e/perf/` fails only on more than 30% slower than develop's numbers, R8.3, ORCH-1609: per row the slowest of develop's three newest perf runs, because one develop run is one machine: against develop's newest run from a fast one the same group measured Search at +36% (red) and then +26% (green) on 4 Dec, ORCH-3112; develop's times are first rewritten for the speed of the runner at hand, measured by a fixed piece of work on every perf run: `scripts/perf_calibrate.py`, ORCH-2399; its `own-load` job, nightly and by hand only, measures the processor and memory of all of orch's own processes while stand-in helpers work and while nothing goes on, `e2e/perf/own_load.py`, and fails on more than 30% above develop's three newest good runs, ORCH-5741) | | required, when it touches orch | | runs | |

On a pull request and a release, a check runs only when the change touches files it reads (paths filter in
`ci.yml`); a skipped check counts as passed. "Always" = a queue group runs it whatever files it touches. Queue groups run no macOS part
(ORCH-315, PR 1473) and Windows only for file, process or path code (ORCH-1118): macOS and Windows run on develop itself, on every push (never cancelled), at night and in the release check (the release
keeper's manual `ci` run with `windows=true`; a manual run on any branch but main counts every file changed since
main as changed, so its paths filter sees the whole release, #2559). On a push to develop and at night there is no merge left to stop: a
red part there (known red aside) opens the release keeper's red-develop ticket, to be fixed by a pull request first
in the queue. A run that was only cancelled (nothing failed, and GitHub's note says who or what called it off) is
not red: no ticket and no second try. A release's test runs are then dropped and the next pass takes the newest
green develop; the same commit cancelled twice waits for develop to move (ORCH-6436).

**The macOS CLI smoke runs after the merge, not before it (ORCH-6591, ORCH-6806).** On 28 Dec groups waited 22 to 46
minutes for one of GitHub's five Macs, for a check of two minutes; on 30 Dec 21 of 73 pull request pushes waited over
15 minutes, the longest 52. Queue groups and pull requests into develop run the Windows half only, and the final check
counts just the jobs a run has, so none of them waits for the Mac. A pull request into main runs both. Every push to develop runs the macOS half, also when a green group proved the commit. A red
one there opens the release keeper's red-develop ticket, and no release is cut from that commit; nor from one whose
Mac check still waits for a machine. A fault that shows only on a Mac is therefore seen after the merge, not before
it.

The phone suite runs for the files the phone reads (filter `mobile` in `ci.yml`): `mobile/`, the vectors, the schemas
of blocks, look, message and chat groups, the message and ticket examples, the JSON files of `contracts/review/` and
its own workflow. Contract texts (`.md`) and other examples do not start it: from 18 to 25 Dec they started 124 of the
181 phone runs of single pull requests, each about 30 minutes on one of GitHub's five Macs, while the CLI smoke of
queue groups waited in the same line. `brand/tests/test_ci_phone_filter.py` goes red when a phone test reads a
contract file the filter does not name. The nightly runs the full suite whatever changed.

**After a merge only the newest full phone suite waits** (ORCH-6346): all develop pushes share one group for the
`mobile` job. The suite that runs ends; a newer push replaces the one waiting behind it, so a phone fault is pinned
to a few merges, not to one. A replaced `mobile` is cancelled without one step and its run shows as cancelled, not
red: the final check passes over it, and the release keeper reads that run as neither
red nor green (the phone suite never ran on that commit, so no release is cut from it). Nightly, release check,
pull request smoke set and a re-run keep a group of their own. The turn goes by who asks last, so when two pushes
land seconds apart the older one can take the newer one's place; the next push, the nightly or the release check
then covers it. `brand/tests/test_ci_phone_newest.py` proves the rule.

¹ While Windows is known red, `scripts/touches_os_code.py --pr` answers `false` for every queue group and pull request, so the
Windows parts run only on develop pushes, nightly and the release check (or a manual run with `windows=true`).
Once Windows is green (KNOWN_RED empty), a queue group or a pull request into main that changes file, process or
path code runs them again.

² A pull request into develop runs no workspace part (ORCH-1118 q6, owner 24 Nov: with file, process or path code
it ran all 20 Windows parts on every push, about 150 runner-minutes); its queue group runs them (ORCH-1118 q7:
such a group takes about 12 minutes longer). `ci.yml` asks `scripts/touches_os_code.py`, the one place that defines
file, process or path code, only for queue groups and pull requests into main;
`brand/tests/test_touches_os_code.py` plays the routing through for each place.
When the workspace job does run on a `copilot/*` pull request into `develop`, at most two parts run at once per PR,
which leaves hosted runners for queue groups.

³ Queue groups ran no Windows part from PR 1473 to ORCH-1118; now only a group that changes file, process or path
code does. They also run after the merge on every push to develop, also one
a green group proved (then only they run, unless they are on our own Windows VM, see below), at night and in the
release check; a red one on develop opens the red-develop ticket. The click-throughs were out of queue groups from
20 to 22 Nov (ORCH-1106) and run and count there again since ORCH-1107 (24 develop runs in a row green with them);
`brand/tests/test_ci_queue_skip.py` keeps `ci.yml`, `addons.yml` and this table in step.

⁵ A queue group's Windows parts run the test files that import a changed module, the changed test files, those that
name another part of the project the group changed, and the rule tests (`scripts/ci_windows_group.py`, ORCH-6235), in as few parts as their measured time needs. A change it cannot place
(shared test helpers, contracts, data files, a module no test imports, the CI files) runs all 16 parts. Replayed on the
509 red Windows jobs of queue groups from 12 to 26 Dec, it left out no failure that a group had caused; 42 of 151 green
groups would have run fewer parts, 16 percent less in all. A test that breaks through another module shows on the push to
develop, which runs the whole suite, as do the nightly, the release check and pull requests into main.

⁴ `workspace-addons/browse/`, the orch modules the add-on imports itself (`procs`, `tickets`, `term`, `rulelog`, `addons`, `errors` in
`workspace/src/orch/`), `browse-wall.yml` and the setup actions it uses: the filter `wall` in `ci.yml`. Before
(to 22 Dec) every queue group ran it for 8.5 minutes, though 15 of 211 groups changed the add-on (ORCH-4971). The nightly,
the release check (the keeper's manual `ci` run) and a pull request into main run it whatever files changed, so a break
through a file the filter does not name shows within a day. `brand/tests/test_ci_queue_skip.py` keeps this so.

**Parts that run at once in a queue group (ORCH-4971).** A group is as slow as its longest job, so the long ones are split:
the Linux workspace tests in 4 parts, the dashboard click-throughs in 3, and relay in 2 jobs (tests with the release
build, browser page click-through).

**The clock parts (ORCH-6348).** Each hour of `clock.yml` runs in six parts of about the same length: `workspace-1` and
`workspace-2` (half of the workspace tests that name a day each, plus a few small add-ons), `dashboard`, `factory`,
`sync` and `rest` (every other add-on, a new one too, and the page tests). Every suite runs in exactly one part
(`brand/tests/test_ci_clock_parts.py`). An add-on's page tests (`tests/*.test.js`) run inside its Python tests
(`test_page_scripts.py`), so wherever its suite runs; `brand/tests/test_addon_page_tests_run.py` is red for one that
nothing runs (ORCH-6577). Target: every part under 7 minutes at the middle in 10 green queue groups.

## Scheduled runs that GitHub drops or delays (#2657)

GitHub creates this repository's scheduled runs late or not at all. From 20 to 23 Nov, `live-check` (hourly) ran 7
times in about 100 slots, and `ci` (01:00 UTC) and `e2e` (03:17 UTC) started 7-8 hours late. GitHub says a schedule
may be delayed or dropped under load, and no setting changes that. The crons stay as the first try. On every push to
develop the `catch-up` job in `ci.yml` (`scripts/ci_catch_up.py`, a few seconds, never red, the run's result does not wait for it) starts the
following with `gh workflow run` on develop:

- `live-check`, when its newest run is 2 hours old;
- the full `e2e`, when no nightly or manual run came for 26 hours. A dropped nightly, not a late one: a late one would
  run twice. It is named `e2e (catch-up)`, and the Development expert reads its result like the nightly.

Since 4 Dec the `e2e` nightly has no cron at all (ORCH-2792): GitHub kept starting it 9-18 hours late. orch starts it
instead: the script `e2e-nightly` (`gh workflow run e2e.yml --repo severinlindenmann/orch --ref develop -f
nightly=true`) is part of the script roles repeat (ORCH-733) in the orch workspace, daily at 04:17 Zurich time (03:17 UTC in winter). The run is named
`e2e (nightly)`, and the Development expert reads it exactly like a scheduled nightly (`devexpert.is_nightly`). The
catch-up above still starts it when that computer was off for 26 hours.

Since 5 Dec the `ci` nightly has no cron either (ORCH-3132): GitHub created the 01:00 UTC run 7-9 hours late on most
days and not at all on 3 Dec, and nothing else was the cause (no jobs waiting for a machine, no cancel; `perf`,
`quarantine` and `w2w-phone` came just as late). The script `ci-nightly` (`gh workflow run ci.yml --repo
severinlindenmann/orch --ref develop -f nightly=true`) in the same script roles repeat starts it daily at 02:00 Zurich
time (01:00 UTC in winter). The run is named `ci (nightly)`; every job that the schedule turned on reads
`github.event_name == 'schedule' || inputs.nightly`, and the route steps see it as a schedule run, so it does what the
scheduled run did. `quarantine` (ORCH-3138) and `w2w-phone` (ORCH-3139) lost their crons the same way: the scripts
`quarantine-nightly` (03:23 Zurich time, 02:23 UTC in winter) and `w2w-phone-nightly` (04:47 Zurich time, 03:47 UTC)
start them with `-f nightly=true` as `quarantine (nightly)` and `w2w-phone (nightly)`. The release keeper reads a
manual run named `(nightly)` as the schedule run (`releasekeeper.as_nightly`), the Development expert as the nightly
(`devexpert.is_nightly`); the `w2w-phone` catch-up stays. `perf` followed on 6 Dec (ORCH-3137: its 02:41 UTC
cron came at 11:10 on 5 Dec and not by 06:00 on 6 Dec): the script `perf-nightly` starts it at 03:41 Zurich time
(02:41 UTC in winter) as `perf (nightly)`, and its catch-up stays too. Since 11 Dec (ORCH-3909) the `ci` nightly
starts these three itself: the scripts `quarantine-nightly`, `w2w-phone-nightly` and `perf-nightly` were never allowed on
the orch computer and left the repeat on 9 Dec, so nothing started them. The job `nightlies` of `ci (nightly)` runs
`gh workflow run <workflow> --ref develop -f nightly=true` for `quarantine.yml`, `perf.yml` and `w2w-phone.yml` at
about 01:00 UTC; the runs keep their `(nightly)` names. The `ci` nightly gets no catch-up. Every push to develop already runs macOS and Windows unless a
green group proved it (ORCH-1107), and the release check runs everything again. The Development expert still reports
a nightly that came late or did not come (ORCH-454).

## Known flaws in the held package versions (ORCH-6325)

Installs get the versions in `workspace/tested-versions.txt` (the `uv.lock` files while that list is not there), so a
security fix on PyPI reaches people only after the lock files change. The `known-flaws` workflow asks the public OSV
database about every held version (`scripts/known_flaws.py`, no AI; only package names and versions are sent). The
job `nightlies` of `ci (nightly)` starts it as `known-flaws (nightly)`. It is red when a held version has a known flaw
with a fixed version, or when the database did not answer; a flaw with no fixed version is only listed in the run's
summary. The release keeper reads the run, opens one ticket with a helper and adds a note to it while it stays red
(`nightlyred.flaws_red`). The workflow is never required: its checks count for no pull request, release or Merge
click. Rust crates and npm packages are not asked about.

## Quarantine (ORCH-2363)

Owner, 27 Nov: the merge queue was red 756 of 840 minutes because of flaky checks, so they left every required set
until they are fixed: the suites at a fake clock (`clock.yml`, all `clock / *` jobs) and three click-throughs
(`a-board-families`, `f-sync-page`, `q-automation-repeats`: `QUARANTINED` in
`workspace-addons/dashboard/clickthrough/run.cjs`, each with the ticket that fixes it). `ci.yml` no longer calls
`clock.yml`, and a default click-through run (pull request, queue group, develop, release) leaves the quarantined
ones out; `--only <name>` still runs one (the light job does so for a click-through a pull request changes).

They run in the `quarantine` workflow instead: nightly on develop (02:23 UTC), on every push to a `release/*` branch
and by hand (`--quarantined` runs only the quarantined click-throughs). It has no pull request trigger, so no queue
group or pull request sees these checks, and the release keeper leaves the workflow's checks out when it judges a
release pull request. So do the Merge click and `orch review tend-releases` (ORCH-2399): they leave out the checks
of the runs of `quarantine.yml` on the commit, told by the workflow file, never by the display name. A red nightly run opens one Backlog ticket "Quarantined CI checks are red (later)" (release
keeper, not started, no rerun, no revert); while it is open, each further red run adds a note to it.

**All back (ORCH-2427, 4 Dec):** the clock suites and the three click-throughs left the quarantine. The click-throughs
were green in every quarantine run from 29 Nov to 3 Dec (14 runs). The clock suites were green in every run from
2 Dec 23:12 to 3 Dec 15:39 UTC; their last red ones had two causes, both fixed: the orch Companion test that reads the
real clock in a clean environment (skipped under libfaketime, as `test_meetings_live.py`) and the workspace part
running into its 8-minute step limit (it takes 4.5-7.2 minutes, once 8.2; now 11, the job 15). `ci.yml` calls
`clock.yml` again, `QUARANTINED` held nothing that day and the `quarantine` workflow runs only what a new flake puts
on it (with nothing on it, it ends green at once).

**On it now:** `a-review-walk-28nov` (ORCH-3194).
A scroll check in it fails now and then on the self-hosted Mac (also ORCH-3251), so it is out of every queue group and
default run and runs nightly in the `quarantine` workflow. This line names every `QUARANTINED` entry with its ticket
("nothing." when the list has none); `brand/tests/test_ci_quarantine.py` fails when the two differ, or when this
page or the comment in `quarantine.yml` calls a list with an entry empty (ORCH-5618).

`p-looks-good-cases` and `s-role-page` were quarantined with the 27 Nov train and are back in the default run
(ORCH-2372): they timed out late in a run because every Home read left a chain of `orch needs` processes behind
that never ended (the built-in relay add-on's needs asked `orch needs` again); that is fixed in `orch/needs.py`.

**Back out of quarantine:** fix the check, see it green in the `quarantine` workflow, then in one pull request
remove its `QUARANTINED` entry (or call `clock.yml` from `ci.yml` again), update this section (the "On it now"
line), the table and `brand/tests/test_ci_quarantine.py`. A new flake goes the other way in one pull request too: the
`QUARANTINED` entry with its ticket and the "On it now" line.

## Windows on our own Windows VM (ORCH-1127)

The repository variable `WINDOWS_RUNNER=winvm` moves the Windows parts of develop pushes and of the nightly run
off GitHub's machines. On this Mac, `e2e/winvm/dispatch.py` (an orch service) then runs the Windows test parts,
the Windows CLI smoke (with the junction check) and the standard-user install in a fresh winvm clone of the golden image (6 CPUs, 8 GB) and removes the clone
afterwards, even after a failed or stopped run. It runs one clone at a time, in this order: the head of every open
release pull request, the develop head once a night after 01:00 UTC, then the newest develop commit. Commits
pushed while the clone was busy are skipped. A failed run is run once more before it counts. The result goes on
the commit as the status `windows (winvm)`, and a failed one on develop opens the red-develop ticket
(`releasekeeper.winvm_red`).
When the host has no room for that size, a 2 CPU, 4 GB clone runs a fixed **short set** instead (start, add-on
install, processes, paths; `tests.ps1`), without the CLI smoke and the standard-user install. A failure there is red
and says `SHORT SET only`; a pass is yellow, see below. A small clone means a busy host, so the short set runs on one
worker and waits an hour for the whole set (ORCH-6728). In both sets a test gets 900 seconds (ORCH-7034): the VM
checks that things work, GitHub's Windows runners judge speed.
Before setup, `no-updates.ps1` stops the clone from updating itself (Windows Update since ORCH-4421; Edge's updater too
since ORCH-6923) and keeps Defender from scanning `C:\ci` and `C:\Users`. A fresh clone of an older golden image
otherwise installs updates and scans on all cores while the tests run (a full run took 6 hours instead of about 70 minutes).
A busy VM is never a red (ORCH-6493): when another run or clone holds the one VM slot for 2 hours
(`WINVM_SLOT_WAIT`), `run.sh` ends with exit 75 before anything ran; the commit keeps a pending status "Windows VM
busy, try later", gets no re-run, and the dispatcher runs it again after the same pause as for a full host.
A full host is never a red (ORCH-4373): the host's guard refuses a start that would book more than 40 of 48 GB or
36 vCPUs and pauses (15 % free memory) or stops (5 %) test clones. `run.sh` waits up to 30 minutes for room, then
ends with exit 76 (start refused) or 77 (clone found paused or stopped after a failed step); the commit keeps a
pending status "host full, try later", gets no re-run, and the dispatcher picks nothing for 30 minutes
(`WINVM_HOST_FULL_PAUSE`) before it runs the commit again. A shutdown inside Windows also looks like 77, so the
fourth 77 on one commit (`WINVM_HOST_FULL_MAX`) counts as failed, and a real failure whose re-run finds the host
full stays a failure.
Getting the clone ready has time limits too (ORCH-6848: a setup that hung held the only clone slot without end):
each create, start or remove gets 30 minutes (`WINVM_CLONE_MAX`), copy and setup together 3 hours
(`WINVM_SETUP_MAX`), `winvm ls` 60 seconds. Past a limit the clone is removed and `run.sh` ends with exit 78
"host busy, try later", counted like 77. The steps after that have them too (ORCH-6899): stopping stuck tests and
pulling the results 30 minutes each, the smoke 1 hour (`WINVM_SMOKE_MAX`), the standard-user install 2 hours
(`WINVM_STANDARD_USER_MAX`), and a wait for the tests that does not come back after 15 minutes
(`WINVM_WAIT_CALL_MAX`) is tried again like a dropped connection.
The VM is ARM64, so release checks and pull requests keep GitHub's x86-64 Windows run.
**Switch back:** delete the variable or set it to `github`. GitHub runs the Windows parts again on the next push,
and the dispatcher stays idle. Logs: `~/.orch-test/winvm-runs/` on the Mac.

A draft pull request gets no CI run; marking it ready starts one.

**The short add-on jobs have 20 minutes (ORCH-6591).** Their suites take under 7, but `actions/checkout` sometimes
sits on its download: on 28 Dec 8 to 9 minutes, and the 10 minute limits of `addons / browse` and `addons / sync`
cancelled two green-so-far jobs in two queue groups. `brand/tests/test_ci_addon_limits.py` keeps the room.

Time limits (ORCH-1050): every workspace part has a limit (15 minutes, Windows 20) and a "Time used" step that writes
a warning once a part passes 70 percent of it. Windows parts are split by measured time
(`workspace/tests/ci_times_windows.json`, `--part-times`); every Windows part uploads its test times as the
`ci-times-windows-<K>` artifact. When a part nears its limit, refresh the file from one run's artifacts:
`python tests/ci_parts.py merge tests/ci_times_windows.json <downloaded ci-times.json files>`. The release keeper runs
a develop job that hit its time limit with no failed test once more before it blocks a release; a red release check
already gets one more try (ORCH-1023). So does a red test run of the release candidate (ORCH-6233): the failed jobs
run once more before the candidate is dropped, red again opens the ticket as before, and the Merge card names what
was green only on the second try.
A job that GitHub keeps in progress past its own `timeout-minutes` + 15 minutes (a lost runner, 7 Dec) is not
waited on: the release keeper cancels the run (force-cancels it when GitHub has not stopped it 10 minutes later),
runs its failed jobs once more and writes both on its role ticket; a second hang of that run is cancelled and goes
the normal red way (ORCH-3395). The limit is read from the workflow files at the run's commit, through reusable
workflows; a limit it cannot read counts as GitHub's default of 360 minutes.

### Windows not fully checked

A yellow `windows (winvm)` that says "Not fully checked" means: the test computer had too little free memory for the
full Windows tests (they need 8 GB), so only the short set ran, and it passed (ORCH-6645). Most tests, the CLI smoke
and the standard-user install did not run. It is a final result, not a running check: GitHub has no yellow end result,
so it stands as pending with a link to this section, and by that link orch tells it from a running one. The commit is
not run again, and neither a release nor the Merge click waits for it; releases get GitHub's own full Windows run. It
does not end a red Windows result either: only a full green run does. A commit that already has a green or a red keeps
it when the nightly can only run the short set. With enough free memory the next commit gets the full run again, green
or red.

## Known red

The systems in `KNOWN_RED` (`.github/workflows/workspace.yml`). Every row needs an owner and an end date;
`scripts/ci_known_red.py --warn` writes a warning on every `ci` run when one is missing or the end date has passed,
and `brand/tests/test_ci_known_red.py` fails when this table and `KNOWN_RED` disagree.

| System | Owner | End date | Ticket | Why |
|---|---|---|---|---|

When a system turns green: empty `KNOWN_RED` (or remove the system) and remove its row here in the same pull request.

## Mac jobs on this Mac's own runner (ORCH-1125)

The macOS workspace part, the dashboard click-throughs, the page smoke, the dashboard pictures and the Python 3.11
checks can run on a GitHub runner on the development Mac instead of GitHub's machines.
ci.yml's `route` job (`scripts/mac_route.py`) decides once per run:

- **The full phone suite is one build and three test jobs** (ORCH-4972): `mobile / plan` (seconds, on Linux) cuts the
  parts, then `mobile / build` and `mobile / test (1/3)` to `(3/3)` line up for a Mac together. While the build job
  builds, the parts start their simulators; when a simulator is calm its part takes the finished build, and one that
  finds none builds for itself (`mobile/scripts/ci-build.sh`). So no part waits in the line for a Mac twice.
  `mobile/scripts/ci_parts.py` cuts by how long each UI test class took: in the newest green full run on develop (kept
  in GitHub's cache), else in `mobile/scripts/ui-times.json`. Nobody moves classes by hand. Part 1 runs everything the
  others do not name (the unit tests and any class the script does not know), so no test is left out. A red run keeps
  `mobile-red-run-1` to `-3`. The pull request smoke set, a hunt and the w2w walk stay one job, which builds for
  itself (`mobile / test (1/1)`).
- **The phone suite stays on GitHub's Mac** (owner 23 Nov, after the trial): on this Mac's runner the phone build
  and UI tests did not finish in 75 minutes (GitHub: 45-48) and held the one runner and the xcodebuild lock that
  helpers' phone builds need, so the `mobile` job never follows the route.
  GitHub's Mac has 3 cores and 7 GB: a simulator's first start fills that for about ten minutes, and UI queries
  timed out in that time (ORCH-2572). So a test job starts the simulator first and starts the tests when the load is
  falling (`mobile/scripts/ci-calm.sh`: from 3 minutes after the start on, at most 8 minutes of waiting). A red run keeps `mobile-red-run`: the full log, the machine's
  load (`load.txt`), the result bundle and, when the app's main thread was busy, what the app was doing (`app-busy-*.txt`).
  **Known flaky (ORCH-3112):** now and then xcodebuild does not find the iPhone that `simctl` just listed and started
  ("Unable to find a device matching the provided destination specifier", 4 Dec, run 47427490741; green on the
  second try of the job). The build then gets one more try in the same job, only for that answer. If the job is
  still red with that line, it is the machine, not the change: run the job again.
- **The phone suite by hand**: `gh workflow run mobile.yml --ref <branch>` runs the full suite on a branch;
  `-f only="OrchMobileUITests/<Class>" -f iterations=20` runs the named tests that often and stops at the first
  failure (to hunt a flaky test).

- **Only trusted runs**: a push to develop, the nightly run, a manual run and a release pull request (into main, from
  a branch of this repository). Pull requests into develop, merge queue groups and every pull request from a fork
  stay on GitHub's machines. The runner's job hook refuses the same again on the Mac.
- **One setting moves them back**: repository variable `MAC_RUNNER`. `this-mac` = this Mac; anything else or unset
  = GitHub's machines (the default). It only steers orch's own workflows: it does not close the runner. The off
  switch in an emergency is `sudo bash scripts/mac-runner/uninstall.sh` plus removing the runner on GitHub.
  `this-mac-manual` sends only manual runs there (the trial before develop pushes and the nightly follow). The
  release keeper's test runs (`release-test/...` branches) always run on GitHub's machines, whatever the setting.
  Beside them the keeper starts `release-programs.yml`: it only builds the relay and publish programs, with no
  cache and no tests, and is the only hand-started run whose program a release may deploy (ORCH-5297).
  Each of these starts carries a one-time id (input `keeper_id`, shown in the run's name): when GitHub gave no
  answer or named no run, the keeper takes only a run with that id, never one matched on branch and commit
  (ORCH-6497). A workflow without the input is started again instead.
- **Offline = GitHub by itself**: the route reads the runner list with the repository secret
  `MAC_RUNNER_STATUS_TOKEN` (a fine-grained token for this repository only, "Administration: read"; it lives in
  GitHub, never on the Mac). No secret, no answer or no online runner with the label `orch-mac`: GitHub's machines.
- **Busy**: a develop push or a manual run while the runner is busy goes to GitHub's machines (one runner, one
  job at a time: a manual proof run sat queued behind the run before it, ORCH-2323); set
  `MAC_RUNNER_WHEN_BUSY=wait` to queue it on the Mac instead. The nightly run and release pull requests always
  wait for the Mac. A second Mac runner is a machine job for the owner (`scripts/mac-runner/setup.sh` on that Mac).
- **Clean run per job**: own hidden macOS user `orch-ci` (cannot read the owner's home or `~/.orch-tool`). A loop
  owned by root (`scripts/mac-runner/runner-loop.sh`) starts the runner for ONE job at a time and, before each job,
  stops everything of `orch-ci`, makes a fresh runner folder from a read-only copy owned by root, and gives the
  runner and the job a HOME and TMPDIR that root makes anew (`/private/var/orch-ci/run`). Each job also gets a
  throwaway home with its own download caches (`.github/actions/mac-job-home`). That home is the job's temp
  folder, outside the account's registered home, so orch refuses the job's `ORCH_HOME` there (`ORCH_HOME_STRICT`):
  a page that needs the orch folder must still answer. The dashboard's `/api/companion` did not and ended the
  request with no answer, which failed `page-smoke (pages)` on this runner only (ORCH-3100). `orch-ci` then clears what it can
  of its registered home (`/private/var/orch-ci/home`) and its temp and cache folders: macOS keeps even root from
  moving that home, keeps some of its folders from their own user, and its own services write into them at any
  moment, so this part is best effort; a link there or a left launch agent stops the round.
- **What that guarantees**: this runner is a persistent machine trusted with merged code only (develop pushes,
  nightly, release pull requests of this repository), not a fresh machine per job: a dependency that runs as
  `orch-ci` could keep files in places macOS guards and read them in a later job. So no secrets reach the Mac jobs
  and no owner secrets live on the Mac; a release step that needs a key never runs here.
- **No private network**: a pf rule (`scripts/mac-runner/pf-orch-ci.conf`) closes the private network and the local
  network to `orch-ci`; the internet stays open. The loop starts no runner while the rule is not in place.
- **A refused job never runs a step**: the job-started hook stops the job's worker process at once (a failed hook
  alone would still run later `if: always()` steps).
- **No job setting runs before the hook**: the runner starts its hooks with `bash` from its own PATH, and that is
  `scripts/mac-runner/bash`: privileged bash with an empty environment, so `BASH_ENV`, `SHELLOPTS` or functions a
  job sets (a fork's workflow file can name any runner) never run before the hook refuses the job.
- **What stays open** (owner's choice, no admin key on the Mac): a job can read the runner's own registration and could
  take jobs with it elsewhere until it is removed; after anything suspicious run `uninstall.sh`, remove the runner
  on GitHub and run `setup.sh` again. pf covers TCP and UDP only (ping still works) and not a LAN host with a public
  IPv6 address; services on this Mac's own 127.0.0.1 stay reachable, so they must ask for a login. Each round
  ends after 4 hours at the latest, so a job cannot keep the runner for itself.
- **GitHub's own lock**: every outside contributor's run waits until the owner clicks (step 1 below; `setup.sh`
  checks it). Helper accounts never approve a workflow run from a fork; only the owner does, after reading it.
- **Shares the Mac with helpers**: each job holds the shared `heavy` lock, xcodebuild the `xcode` lock
  (`scripts/mac-runner/lock.sh`, folder `/Users/Shared/orch-locks`, group `orch-locks`); the macOS workspace suite
  is one part at `-n 6` there.

Turn it on (owner, admin rights):
1. Settings > Actions > General > "Fork pull request workflows from outside collaborators": pick the strictest
   choice, the one for all external contributors (a fork's workflow file can name any runner; nothing runs until
   you click).
2. On the Mac: `sudo bash scripts/mac-runner/setup.sh` (asks for the runner registration token from
   Settings > Actions > Runners > New self-hosted runner; used once, never stored). Run it again to take a new
   runner version: the runner does not update itself.
3. A fine-grained token for this repository only, permission "Administration: read", as the Actions secret
   `MAC_RUNNER_STATUS_TOKEN`.
4. The Actions variable `MAC_RUNNER` = `this-mac`. Back to GitHub's machines: change or delete it.

Off and undo on the Mac: `sudo bash scripts/mac-runner/uninstall.sh`, then remove the runner under Settings >
Actions > Runners.

## Linux jobs on the orch edge test server (ORCH-1126)

The clock tests (fake wall clock; quarantined from 27 Nov to 4 Dec: ORCH-2363, ORCH-2427), relay, publish, the short
e2e set and the Services add-on with its real Linux run can run on a GitHub runner on the orch edge test server (Debian, ARM64, 8 cores, 4 GB) instead of GitHub's machines.
Never on a production server. There the jobs use uv's own Python builds (`UV_PYTHON_PREFERENCE=only-managed`), and
the clock tests keep real file times as on GitHub (`NO_FAKE_STAT=1`: libfaketime would shift the file times a
program reads but not the ones it sets).
The same `route` job decides (`scripts/edge_route.py`), with the Mac's rules:

- **Only trusted runs**: a push to develop, the nightly run, a manual run and a release pull request. Pull requests
  into develop stay on GitHub's machines for these jobs. Merge queue groups (`orch-queue/` branches of this
  repository) and manual runs on `copilot/` branches do reach orch edge for other jobs with
  `EDGE_RUNNER=orch-edge-queue` (below). The runner's job hook lets those in and refuses every other pull request
  into develop and every pull request from a fork.
- **One setting moves them back**: repository variable `EDGE_RUNNER`. `orch-edge` = orch edge; anything else or
  unset = GitHub's machines (the default). `orch-edge-long`
  sends only the long runs that wait for nobody there: the nightly runs (ci.yml and the full e2e.yml) and manual
  runs (stress tests, measurements); develop pushes and pull requests stay on GitHub's machines. The release
  keeper's test runs (`release-test/...` branches) always run on GitHub's machines, whatever the setting: they
  decide a release (22 Nov one failed on orch edge and blocked release 42). The program a release deploys never
  comes from such a test run, whose jobs restore caches: it comes from a develop or main push run, or from the
  keeper's own `release-programs.yml` run, which restores none (ORCH-5297). Clock jobs get twice their time limits
  on orch edge (2 test workers per job there).
  Measured 22 Nov with 3 runners: a develop run takes 26 min on orch edge against about 10 on GitHub's machines,
  so every develop verdict would be 2.5x slower (manager for the owner: keep develop on GitHub; the repository is
  public, GitHub's machines cost nothing). `orch-edge-manual` sends only manual runs (Actions > CI > Run workflow).
- **Offline = GitHub by itself**: the route reads the runner list with the same secret `MAC_RUNNER_STATUS_TOKEN`.
  No secret, no answer or no online runner with the label `orch-edge`: GitHub's machines.
- **Queue groups run on GitHub's machines; orch edge is their fall back** (ORCH-4821). Measured 19 to 22 Dec, the
  8 jobs this setting moved then (three of them the workspace shards), minutes from the start of the run until all
  8 are done, waiting included (first attempts with all 8 green, so fewer than the groups named):

  | Where | Runs | Median | Longest |
  |---|---|---|---|
  | GitHub's machines (manual runs, nearly all release tests) | 30 | 10.0 | 13.4 |
  | orch edge, the 34 groups before | 32 | 16.2 | 29.6 |
  | orch edge, the last 10 groups (its disk overloaded) | 3 | 38.6 | 52.0 |

  The longest run on GitHub's machines was shorter than the median on orch edge. Turn the setting below on only
  while GitHub's machines are backed up, and off again after.
- **Queue capacity (`EDGE_RUNNER=orch-edge-queue`)**: route only the add-on Python suites and the
  lightweight rules and contract checks to edge (brand stays on GitHub: its tests run the runner's own hooks; the
  three Linux workspace shards always run on GitHub's machines, so one group never fills every runner: ORCH-4835)
  on develop pushes and same-repository
  `orch-queue/` PRs into develop. This does not turn on the extra builds above. The hosted lookup checks the
  runner list before scheduling and picks orch edge only when every orch edge runner is online and none is busy;
  if one is offline or busy, there is none, or the list is unavailable, the jobs use `ubuntu-latest`. The lookup sees one moment: runs picked at the same time, or jobs that still wait for a runner,
  can share orch edge. GitHub cannot move a job already assigned labels if the pool then disappears. The runner
  watch handles that by itself (ORCH-1932, `scripts/runner_watch.py`): when a run's jobs wait for our own runners and none that could take them has been online for 10 minutes in a row, the `runner-watch`
  job starts `runner-fallback.yml` for that run (only then, never per finished ci run: ORCH-2730) and cancels the run;
  the fallback waits until the run has stopped and starts it again as a whole, so the route reads the runner list again
  and sends the jobs to GitHub's machines (at most twice per run; no other job depends on the watch). The watch
  stops normally after 80 minutes, before its 90-minute job limit; busy online runners and repeated API errors
  must not make the monitor itself cancel the run. Jobs still waiting after that keep their normal scheduling
  and results, but no longer have automatic offline fallback for that run. Install the updated job-started hook before enabling
  this mode. To check routing without a queue group, dispatch `rules.yml` on a `copilot/` branch.
- **Why orch edge was slow on 22 Dec, and what it can take** (ORCH-4957). Its root disk was mounted with ext4 online
  discard (`rw,discard` in `/etc/fstab`). Every runner round deletes a lot (the loop's fresh runner folder is a copy
  of the 459 MB template), and every write that must be safe on disk waited behind the discards. It was not memory
  (pressure 0-1, over 3.6 GB free). `setup.sh` now turns online discard off (the weekly `fstrim.timer` still gives
  the free space back) and warns when the root journal is under 256 MB (this host: 64M). Measured on the host with
  the `workspace.yml` test command, one of 3 shards:

  | Run | Minutes per shard | Disk pressure (io some) |
  |---|---|---|
  | 3 at once plus the rounds' clean-up, discard on | 19.8-20.5 | 41 |
  | the same, discard off, two clean runs | 7.3-8.8 | 9-10 |
  | 2 at once, 3 workers each, clean-up, discard off | 6.4-6.7 | |
  | 1 alone, 4 workers, clean-up, discard off | 4.0 | |
  | GitHub's machines | 5.0-6.2 | |

  With discard on, a small synced write waited up to 12.2 s, and the disk got 273 025 discards over 1.5 TB in 21
  minutes. With it off, three runs right after the switch still had a stall of some minutes each (10-12 minutes per
  shard); shorter ones can still happen, cause not proven. **Capacity at GitHub speed: ONE workspace shard at a
  time** (4 workers, 4.0 minutes); two at once are about 10 % slower than GitHub, three at once 25-45 % slower.
  These times are from the 8 GB machine; since 31 Dec 2026 it has 4 GB and one runner (below).
- **One runner since 31 Dec 2026** (ORCH-6860): orch edge was shrunk from 8 to 4 GB, which does not hold three. Its
  runner gets about 1.3 GB, its job services 1 GB and each job 2 test workers. The relay and publish builds do not
  fit (one rustc takes 1.6 GB): do not set `EDGE_RUNNER` to `orch-edge`, `orch-edge-long` or `orch-edge-manual`
  there. `orch-edge-queue` builds no Rust; its jobs have not been measured at 4 GB. That setting needs EVERY
  signed-up runner online, so remove the two switched-off runners under Settings > Actions > Runners first (GitHub
  also drops them by itself after 14 days offline). Before raising the count again, delete their folders
  `/usr/local/orch-edge-runner/creds-2` and `creds-3`, so `register` adds them again.
- **Several runners, a develop push only when all are idle**: a bigger machine can run several runners side by side
  (each one job at a time), so one run's 12 jobs share them. A develop push goes to orch edge only when EVERY runner there is idle;
  one busy runner means an earlier run is still there and the push goes to GitHub's machines, which run its jobs
  side by side (manager 22 Nov: with one runner a develop run took 40+ minutes). `EDGE_RUNNER_WHEN_BUSY=wait`
  queues it instead. The nightly run, manual runs and release pull requests always wait for orch edge. Two pushes
  routed within the same half minute can both see idle runners and share orch edge.
- **All of them after every merge**: when the jobs go to orch edge they all run, whatever files changed (a queue
  group no longer has to have run them).
- **x86-64 before every release**: orch edge is ARM64, so a release pull request runs the Linux jobs on orch edge
  AND on GitHub's x86-64 machines. Binaries are named by their machine (`orch-relay-linux-aarch64` / `-x86_64`).
- **Clean run per job** (the Mac's security review ORCH-1233, same fixes): each runner its own user (`orch-ci`,
  `orch-ci-2`, `orch-ci-3`; none can read the other homes), its own loop, runner folder, sign-up and units. A loop owned by root (`scripts/edge-runner/runner-loop.sh`) starts the runner for ONE job at a time and,
  before each job, stops everything of `orch-ci` and its user services, makes a fresh runner folder (with a fresh
  work folder) from a read-only copy owned by root, empties `orch-ci`'s home and its files in `/tmp`, `/var/tmp` and
  `/dev/shm` (and every other file of `orch-ci` anywhere). Each job gets a throwaway home with its own download caches, Rust included
  (`.github/actions/edge-job-home`; on disk, Debian keeps `/tmp` in memory), test workers and build jobs = cores /
  (runners + 1), 2 to 4; the runners share one memory pool (`orch-edge-runners.slice`): the machine's memory minus
  1.5 GB and minus 1 GB for the user services of the one Services job per run (1.5 GB for a single runner on a
  machine of 6 GB or more; about 5.3 GB for three runners with 8 GB), each
  runner at most 5 GB of it, so one heavy job (the relay build) can use most of it while the others run light
  tests, and the test copies of relay, publish and hub keep running. An even split (1.8 GB each) killed rustc.
  Nothing a job changes or leaves reaches the next job. No owner secrets on orch edge.
- **No private network**: an nftables rule (`scripts/edge-runner/nft-orch-ci.nft`) closes the private network, the
  local network and orch edge's own private addresses to every runner user (every protocol); the internet and
  127.0.0.1 stay open. The loop starts no runner while the rule is not in place.
- **No job setting runs before the hook**: the runner starts its hooks with `bash` from its own PATH, and that is
  `scripts/edge-runner/bash`: privileged bash with an empty environment, so `BASH_ENV`, `SHELLOPTS` or functions a
  job sets (a fork's workflow file can name any runner) never run before the hook refuses the job. A refused job
  never runs a step: the hook stops the job's worker process at once.
- **What stays open**: a job can read the runner's own registration and could take jobs with it elsewhere until it
  is removed; after anything suspicious run `uninstall.sh`, remove the runner on GitHub and register again. Services
  on orch edge's own 127.0.0.1 stay reachable for a job, and so are the 127.0.0.1 servers of a job of another run
  that runs on the runner next to it, and the files it leaves readable in `/tmp` or `/dev/shm` while it runs (all
  runners take only trusted runs: develop, nightly, manual, release; a job's own temp folder `TMPDIR` is inside
  its closed runner folder). No private `/tmp` per runner: the Services run needs the job and its user services to
  share it (tmux). A round ends 60 minutes after its job started (4 hours with
  no job), so a job cannot keep the runner for itself for long; before the next job the loop removes every file of
  `orch-ci` on every writable filesystem, so nothing a job planted (a library for `LD_PRELOAD`) waits for the next.
- **GitHub's own lock**: every outside contributor's run waits until the owner clicks (below). Helper accounts never
  approve a workflow run from a fork; only the owner does, after reading it.

Set up (done; `sudo bash scripts/edge-runner/setup.sh` again is safe): packages (faketime, build tools, tmux,
Chromium's libraries, nftables), the users, the runner copy, its hooks, the clean bash, the network rule and the loops.
Another number of runners: `sudo ORCH_RUNNER_COUNT=<1-9> bash setup.sh` (kept for later runs), then register.
The 4 GB orch edge takes `ORCH_RUNNER_COUNT=1`; a first install there needs it, the default is 3.
Register (manager, with the owner's login; the token is used once and never stored). First make sure Settings >
Actions > General > "Fork pull request workflows from outside collaborators" is the strictest choice (the same
setting `scripts/mac-runner/setup.sh` checks in its step 5; the manager's command on ticket ORCH-1126 checks it and
stops otherwise). Then:

    gh api -X POST repos/severinlindenmann/orch/actions/runners/registration-token --jq .token \
      | ssh orch-edge 'sudo bash /opt/orch-edge-runner-src/setup.sh register'

One token signs up every runner that has no sign-up yet (`orch-edge-<host>`, `orch-edge-<host>-2`, ...).

Then the Actions variable `EDGE_RUNNER` = `orch-edge` (the secret `MAC_RUNNER_STATUS_TOKEN` from the Mac step serves
both):

    gh variable set EDGE_RUNNER --repo severinlindenmann/orch --body orch-edge

Back to GitHub's machines: change or delete the variable (the runner stays registered). Off and undo on orch edge:
`sudo bash scripts/edge-runner/uninstall.sh`, then remove the runner under Settings > Actions > Runners.
