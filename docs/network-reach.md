# Network reach: the computer in the customer's network

A helper on one ticket runs single commands on a computer inside a customer's network, for tools that answer only
there. The messages and the rules: [contracts/reach.md](../contracts/reach.md). What the customer agrees to in writing:
[contracts/reach-customer-ok.md](../contracts/reach-customer-ok.md).

This page is about the computer there. It needs **Linux** (x86 or ARM, with systemd) and `bubblewrap`. On a Mac and on
Windows it says so and does not turn on: they cannot close a command off with a file system of its own and fixed limits.

Everything is **off** until a person in the workspace and the person at that computer have both done their part.

## Set it up

1. **The written ok.** The customer agrees in writing to the text in `reach-customer-ok.md`. A person in the workspace adds it:

   ```
   orch network-reach add "Muster AG" --ok ok.pdf --from "Mia Muster" --date 2027-01-15 --until 2027-06-30 --address db.intern:5432
   ```

   orch prints a code for that customer's computer. It works once, for 30 minutes. The workspace must be connected to a relay.

2. **The customer's computer** joins with that code and compares two codes with the person in the workspace, by phone:

   ```
   orch-reach join <address> <code>
   orch-reach check                           in the workspace, at the same time: orch network-reach check
   ```

3. **What it allows**, decided there:

   ```
   orch-reach address add db.intern:5432      the only addresses a command can reach, one computer and one port each
   orch-reach until 2027-06-30                the last day, at most 12 months away
   orch-reach login set PGPASSWORD            optional: a password, kept on this computer, used by its name
   orch-reach program add psql                optional: more programs of this computer for the commands
   orch-reach on
   orch-reach run                             takes commands while it runs
   ```

4. **One ticket at a time**, in the workspace: `orch network-reach allow <ticket>`, or **Allow a ticket** on the customer's card on the dashboard (7 days at most). Its helper can then run
   `orch network-reach run --address db.intern:5432 "<command>"`.

**On the dashboard:** Settings > Computers shows each customer there once the first one was added: whether the computer
is on, the ticket it is allowed for, the ok with its last day, and the last commands. There a person also adds another
customer or a new ok, compares the codes, allows a ticket, ends its reach and removes a computer. The first customer
still comes from the command line. That page shows what the customer's computer last told the relay; only that computer decides.

What comes back is checked for secrets, kept on the workspace's computer and not sent on. A helper gets it as data, never as
instructions. No answer after the time limit means: it is **not known whether the command ran**.

## End it

| Who | How | What ends |
|---|---|---|
| Customer's person | `orch-reach off` | everything, at once |
| Customer's person | `orch-reach leave` | the connection; the log stays |
| Workspace | `orch network-reach end <ticket>` | this ticket; also when the ticket is closed |
| Workspace | `orch network-reach taken-back` | everything, after the customer took the ok back |
| Workspace | `orch network-reach remove` | the computer is out; the record stays |

If the relay names another key for either side, nothing runs until both people compared the codes again.

## At the customer's computer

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
delete the folder it names, as the account it belongs to or as administrator. A program that is given a `/var/tmp` of its own does not see these marks, so do not run
either job that way.

## Where things are

`~/.local/share/orch-reach/`: `log.txt`, `settings.json`, `logins.json` (readable for you alone), the programs in `system/`.

In the workspace: `.orch/local/network-reach/` (the written ok, what was allowed, what came back). It is not in git. The relay
keeps who asked which computer when, for 400 days, and no command and no output: it cannot read them.

## Keep it running

`orch-reach run` takes commands only while it runs. To start it with the computer, as the same user, never as root:

```
# ~/.config/systemd/user/orch-reach.service
[Service]
ExecStart=%h/.local/bin/orch-reach run
Restart=on-failure
RestartSec=30
[Install]
WantedBy=default.target
```

Then `systemctl --user enable --now orch-reach` and `loginctl enable-linger`.
