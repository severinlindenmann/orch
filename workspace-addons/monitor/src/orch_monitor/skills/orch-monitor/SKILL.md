---
name: orch-monitor
description: Use when the computer is slow, memory or disk is short, a helper start was refused with "Monitor:", too many programs run (Simulators, test runs, browsers, servers), or when you start something heavy and should add a rule for it. Monitor watches this computer's processor, memory, disks and the programs helpers start, and its rules tell, suggest, hold new helper starts, stop programs or clean known throwaway folders inside guard rails. Not for the person's own programs or files.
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
It ends with your ticket.

    orch monitor rule add --watch "programs:Simulator|simctl" --when "count>2 for 10m" --then stop --pick oldest --keep 2 --only-ticket
    orch monitor dry-run <rule id>    # what it would do now (a stop or clean rule starts as a try run)
    orch monitor rule on <rule id>    # only for your own run's programs, after the dry run

Watch kinds: `programs:<pattern>` (programs helpers started; `count`, `memory_gb`, `cpu_pct`, `oldest_min`,
`leftover`), `disk:orch|main|external|*` (`free_gb`, `free_pct`, `days_to_full`), `folders:<entry>` (`size_gb`,
`count`), `service:<name>` (`down`), `computer` (`cpu_pct`, `memory_pct`, `load_per_core`, `helpers`).
Then: `tell`, `suggest`, `stop` (programs) or `clean` (a known entry: `orch monitor clean --list`).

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
  (`rule wide` is a person's act), never turn on someone else's rule.
- A stop or clean rule always starts as a try run; `orch pause` stops every stop and clean.
- Clean only through `orch monitor clean <entry>`; never delete caches, Simulators or test folders by hand.
