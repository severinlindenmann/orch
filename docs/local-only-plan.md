# Plan: Local only workspaces and local models

**ORCH-1602 · wish from Management (MGMT-28) · 5 Dec 2026 · a plan, nothing is built yet.**

The owner decides on this plan with one question on ORCH-1602 (approve / change). Sub-tickets are made only after
the owner's yes. This file replaces the 23 Nov draft on the ticket; the facts were checked again against `develop`
of 5 Dec.

## The wish

The owner wants a workspace "Private" on their own machine, under its own macOS user, for mail, taxes, travel,
pictures and small private projects. Some of that content must never reach a cloud model and must never leave the
machine through orch. Management asked for six parts: a local agent type, a local-only flag, a relay allow list, an
outgoing check, a hand-off helper and a cost view.

Management did not answer the four follow-up questions of 23 Nov (still one Private workspace? which local model?
all six parts? the word?). This plan therefore assumes: one Private workspace, Ollama or LM Studio through Codex,
and the word **Local only** (the owner picked it on 23 Nov, q3).

## The plan in one paragraph

Build a **Local only workspace** first: one switch for the whole workspace, not a mark on single tickets. In such a
workspace only the local model may work, and orch sends nothing out but a ticket key and a fixed short line. That
covers the wish for the Private workspace with two small pull requests. The hand-off helper is a third. The
per-ticket flag, the copied-text check and the relay accept list are **not built now**; the reasons are below.

## What changes for the person

- **Setting it up:** one line, `orch config set workspace.local_only true`, or the same switch in Settings. It
  also makes the local model the helper of this workspace, so no start is refused right after. It first shows what
  will happen (cloud helpers that run now are stopped, the listed things go off). `orch doctor` says whether the
  local model answers and which Codex version is needed.
- **Working:** tickets, checklists, evidence and questions work as before. The helper is the local model. It is
  slower and weaker than a cloud model: plan for small, clear tickets.
- **A cloud helper is refused**, with one sentence and the next step (R8.4): "PRV-12 is in a Local only workspace.
  Only the local model works here. Start it: orch run start PRV-12". This holds for every start: by hand, from
  chat, the reviewers, automation.
- **On the phone and in other workspaces** the person sees only "PRV-12 is ready. Open it in your dashboard." No
  title, summary, files or question text. The dashboard itself is unchanged and opens from anywhere after sign-in.
- **Things that are off in a Local only workspace:** relay text and files going out, publish, sync, problem reports
  with ticket history, lessons going to other workspaces, ticket export to other workspaces, voice notes through the
  relay. Each says so in one sentence when tried, and says what still works.
- **Cost:** runs of the local model show as "Local model" at $0 in the usage report.
- **In a normal workspace** (third pull request): `orch local summary <file> --ticket <key>` lets the local model
  read a file and puts only its summary on the ticket, marked "Summary by the local model; the file stayed here".

## The six parts

| # | Part of the wish | What exists today (`develop`, 5 Dec) | Plan |
|---|---|---|---|
| 1 | Local agent | Four agent kinds in `agents/base.json` (claude, codex, copilot, generic). No local model, Ollama, LM Studio or open-source mode. Only claude has a `gateway` block; `gateway.check_url` already allows plain http to localhost only. Chosen per workspace (`workspace.agent`) or per run (`--agent`); no ticket field. | **Build (A).** A fifth built-in kind `local`: Codex in its open-source mode against Ollama, LM Studio or any OpenAI-style address on localhost. It cannot reach a cloud model by mistake: its own empty Codex login folder (a cloud call cannot work), the address checked with the existing localhost rule, every cloud key dropped from its environment. Settings with defaults: provider, address, model. Chosen per workspace. Per ticket: not now (see F). |
| 2 | Local-only flag | Nothing. Every helper start passes through one function, `runs.start`. | **Build the workspace switch (B).** `workspace.local_only`, set by a person only; turning it on also sets `workspace.agent` to `local`, so one switch is enough (R4.4). `runs.start` refuses every kind not marked local; the usage add-on's agent swap and the forced cloud model of the security review are refused the same way. Turning the switch on ends running cloud helpers, after showing which ones (R7.3). **Per-ticket flag: not now (F).** |
| 3 | Relay allow list | Only workspaces and phones the admin paired can reach a workspace (R3.2). Delegate and start need the receiver's allow; text, files and questions arrive without one. No per-workspace list, no mute. | **Not built (D).** The admin pairs Private with the phone and nothing else in the relay portal; that is the allow list, and R3.2 says there is no second one. Built only if the owner wants a list inside the workspace too. |
| 4 | Outgoing check | No single place. Relay, publish, problem reports, profile, chat answers, phone view, lessons and ticket export each call the secret scan themselves; sync has its own scanner; voice audio goes to the relay unscanned. | **Build the simple form (B).** One core function `outgoing.check` (secret scan plus the Local only rule) that all those paths call; sync asks the same core function. In a Local only workspace it lets through the ticket key and the fixed line, nothing else. **Copied-text check: not now (F)**; with a separate macOS user another workspace cannot read Private's content anyway. |
| 5 | Hand-off helper | Nothing. | **Build (C)**, small: `orch local summary`, see above. For normal workspaces that also have a local model. |
| 6 | Cost view | Usage prices a run by model name; an unknown model already costs $0. Codex reports no token counts. | **Build with A.** Label "Local model", $0, run time shown, no token counts. |

## Sub-tickets I would make after the yes

| | Sub-ticket | Pull request | Needs |
|---|---|---|---|
| A | Local agent kind `local` (no way to a cloud model), `orch doctor` line, "Local model" at $0 | one, core | - |
| B | Local only workspace: start refusal in `runs.start`, one `outgoing.check`, key-only lines on relay and phone, the off-list above, wording and decision log entry | one, core plus the sync, lessons and usage add-ons; label `security`, owner review | A |
| C | Hand-off helper `orch local summary` | one, core | A |

Each has a scripted e2e with a fake local model server (R3.4) and, before the first release with it, one real run
with Ollama. Not made unless the owner asks:

| | Left out | Why |
|---|---|---|
| D | Relay accept list inside the workspace | The portal pairing already does it (R3.2, R4.4). |
| F | Local only on single tickets, with copied-text check | In a mixed workspace a cloud helper on another ticket still reads titles, notes, lessons and files on disk. To hold, the flag would need every read path to hide such tickets from cloud helpers plus an index of private text. That is large, and it is the kind of fence R4.1 bans. The workspace switch gives the real guarantee. |

## What the owner approves with a yes

1. **One exception to R4.1** ("agent fences inside the workspace"): a Local only workspace refuses cloud helpers. It
   is one switch on the whole workspace, not a matrix per action.
2. **The Review line names no machine.** The wish named the computer to open it on; R4.1a forbids sending the person to
   one computer, so the line is "PRV-12 is ready. Open it in your dashboard."
3. **Workspace switch first; D and F are not built.**
4. **When:** this is a new feature. In finish mode and under R8.1 it starts after the open F1/F2 work is merged, as
   A, then B, then C.

The word "Local only" is already picked (q3); it goes into `docs/wording.md` and `docs/decisions.md` with B.

## Risks

- **Local models are weak at agent work.** Small models lose the thread, skip evidence or loop. The run cap per
  ticket (R8.6) limits the damage; the help text names a sensible minimum model size. The person may find the
  Private workspace useful for simple tickets only.
- **Codex's open-source mode changes between versions.** A checks the installed version and says which one it
  needs. The exact Codex options are confirmed at build time, not in this plan.
- **The switch does not stop a tool the person starts by hand.** A cloud tool opened in the folder outside orch
  reads everything; `orch run claim` only records a tool that is already running. orch does not guard a workspace
  against its own user (R5.3). The help text says so.
- **A missed outgoing path.** Ten paths send content today, each with its own scan call. B moves them to one
  function and adds a test that fails when core or an add-on sends without it. A path added later without the call
  is the main way this breaks.
- **The key-only line still tells the phone that a ticket exists** and when it changed. Accepted: without it the
  phone is useless for this workspace.
- **Git with a remote.** A Local only workspace whose `.orch` is pushed to a remote leaks through git, outside
  orch's send paths. B turns sync off; `orch doctor` warns when the folder has a remote.
- **The hand-off summary can still carry private facts.** The local model decides what goes into it. C is for
  normal workspaces, shows the summary before it is attached, and never runs by itself.
- **Wish and plan differ** in three places (no machine name, no per-ticket flag, no accept list). Management gets
  this plan and the owner's answer by relay once the owner has decided.
