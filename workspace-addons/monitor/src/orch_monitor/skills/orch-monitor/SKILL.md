---
name: orch-monitor
description: Use when the computer is slow, memory or disk is short, a helper start was refused with "Monitor:", too many programs run (Simulators, test runs, browsers, servers), or when you start something heavy and should add a rule for it. Monitor watches this computer's processor, memory, disks and the programs helpers start, and its rules tell, suggest, hold new helper starts, slow down or stop programs or clean known throwaway folders inside guard rails. Not for the person's own programs or files.
metadata:
  owner: "orch"
  status: "active"
---
# orch monitor

A small program checks this computer every 10 seconds (never AI): processor busy, memory pressure, every disk
(inside and external, with days until full), the programs helpers started (by ticket) and services. Rules say what
counts as too much and what happens then. Every action is written on the ticket that started the programs and in
Monitor's log.

## When to use
- The computer is slow, or memory or disk is short.
- A helper start was refused with "Monitor: ...".
- You start something heavy (Simulators, VMs, browsers, servers, long test runs) and should add a rule for it.

## Recipes

**How is the computer?**

    orch monitor                      # one sentence, four numbers, disks, helpers by ticket, what needs a look
    orch monitor rules                # what is watched; orch monitor log: what the rules did
    orch monitor spikes               # the last load spikes and what ran then

**You start something heavy** (Simulators, VMs, browsers, servers, long test runs): add a rule for it on your ticket.
A stop rule watches only the programs your own run started and is on at once: Monitor acts inside the guard rails
and writes each stop on your ticket ("Monitor stopped 1 program(s) this ticket's helper started ..."). It ends with
your ticket.

    orch monitor rule add --watch "programs:Simulator|simctl" --when "count>2 for 10m" --then stop --pick oldest --keep 2
    orch monitor dry-run <rule id>    # what it would do right now; changes nothing
    orch monitor rules                # every rule and its state; rule show <id>: the last try run
    orch monitor log --rule <rule id> # what it did
    orch monitor rule off|on|remove <rule id>   # your own ticket's rules only

**A job that needs many cores** (a simulation, a big conversion): use at most a quarter of the cores (`--jobs`, a worker
count), and on a Mac let Monitor slow it down instead of stopping it. It goes on running and gives way to others.

    orch monitor rule add --watch "programs:node" --when "cpu_pct>600 for 1m" --then lower
    orch monitor raise <ticket>       # full speed again (your own ticket's programs)

**A wider rule** (programs of other runs: `--any-ticket`; a clean beyond test-homes, pytest-temp, vm-run-logs) starts
as a try run: it only records what it would do. After 3 try runs (or one and a day) Monitor puts one card on your
ticket; only the person turns it on there. Never answer that card yourself, never `rule on` it, never `rule wide`.

    orch monitor rule add --watch "programs:Simulator" --when "count>6 for 10m" --then stop --pick oldest --keep 6 --any-ticket

Watch kinds: `programs:<pattern>` (programs helpers started; `count`, `memory_gb`, `cpu_pct`, `oldest_min`,
`leftover`), `disk:orch|main|external|*` (`free_gb`, `free_pct`, `days_to_full`), `folders:<entry>` (`size_gb`,
`count`), `service:<name>` (`down`), `computer` (`cpu_pct`, `memory_pct`, `load_per_core`, `helpers`).
Then: `tell`, `suggest`, `lower` (programs, on a Mac), `stop` (programs) or `clean` (a known entry: `orch monitor clean --list`).

**Other computers** (servers, VMs you reach with SSH, Windows clones over winvm): Monitor reads them once a minute,
read only, with the person's own ssh config and keys (never a password, never stored). Each shows its own numbers
and every disk; rules there only warn (`--computer <name>|others`, `--then tell|suggest`, watch `computer` or
`disk:*`). A computer that does not answer says so, and its other alerts go quiet.

    orch monitor computer add relay --ssh <host from ~/.ssh/config> [--production]
    orch monitor computer add win --winvm <clone> --vm     # read only while it runs; never started
    orch monitor computers                                  # their numbers; computer check <name>: one look now

**A start was refused with "Monitor: ..."**: the computer is short of memory or disk. Keep working on what does not
need a new helper; it lifts by itself. `orch monitor` says why.

**A suggestion** (`orch monitor stop s_...` / `clean s_...`): a person presses it on Home; you may run it only when
every program in it was started by your own run.

## Rules

- Stop only what your own run started. Never stop or kill other programs by hand; never widen a rule
  (`rule wide` is a person's act), never turn on someone else's rule or a wider one.
- Guard rails hold for every rule: never system programs, orch itself, a helper session or the person's open apps;
  at most 3 actions an hour per rule; one action at a time on the computer; `orch pause` stops every stop and clean.
- The rule format: contracts/addons/monitor/rule.md (schema and examples next to it).
- Clean only through `orch monitor clean <entry>`; never delete caches, Simulators or test folders by hand.
