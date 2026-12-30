# Network reach: the computer in the customer's network

A helper on one ticket runs single commands on a computer inside a customer's network, for tools that answer only
there. The messages and the rules: [contracts/reach.md](../contracts/reach.md). What the customer agrees to in writing:
[contracts/reach-customer-ok.md](../contracts/reach-customer-ok.md).

This page is about the computer there. It needs **Linux** (x86 or ARM, with systemd) and `bubblewrap`. On a Mac and on
Windows it says so and does not turn on: they cannot close a command off with a file system of its own and fixed limits.

Everything is **off** until the person at that computer has done all of this:

```
orch-reach address add db.intern:5432      the only addresses a command can reach, one computer and one port each
orch-reach until 2027-06-30                the last day, at most 12 months away
orch-reach login set PGPASSWORD            optional: a password, kept on this computer, used by its name
orch-reach program add psql                optional: more programs of this computer for the commands
orch-reach on
```

`orch-reach off` stops at once, a running command too. `orch-reach log` shows every command, also the refused ones; the
file is plain text and stays when you remove network reach (`orch-reach leave`). `orch-reach status` shows what is set.

## What a command gets

| | |
|---|---|
| Network | Only the addresses its request names, and only those on your list. Plain connections (TCP). No name lookup but for them |
| Files | A small file system of its own: copies of a few programs, no folder of the computer. A work folder of 256 MB per ticket |
| Limits | 1 GB of memory, one processor, 128 processes, at most 15 minutes |
| Logins | Only those the request names. Their values are blanked out of what goes back |

orch looks before each command that these limits really hold. Where one does not, nothing runs. The ticket's work folder
is deleted when its reach ends, when you switch off, and on the last day.

A computer does one job: one that is a spare computer cannot turn network reach on, and one with network reach is
refused as a spare computer. This also holds between two accounts that cannot look into each other's home: each job
leaves a mark in `/var/tmp` (`orch-no-spare.<account number>` for network reach, `orch-spare.<account number>` for
shared computing power). If network reach says this computer shares its computing power although it no longer does,
delete the folder it names. A program that is given a `/var/tmp` of its own does not see these marks, so do not run
either job that way.

## Where things are

`~/.local/share/orch-reach/`: `log.txt`, `settings.json`, `logins.json` (readable for you alone), the programs in `system/`.

## Not there yet

Connecting the computer to a workspace and the way through the relay come with ORCH-5234. Until then nothing can be
sent to it.
