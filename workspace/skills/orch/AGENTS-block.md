## orch workspace

Work task-based first, then evidence-based, then context-based:

1. Every change belongs to a ticket: `orch ticket list`, else `orch ticket new "<title>"`. Questions and read-only looking around need no ticket. In Chat never run `orch ticket new`: propose it with `--ref proposal:<short ticket title>`.
2. Add one task per piece of the person's work, in plain words (no ids, paths or commands), BEFORE you start: `orch check add <id> "<step>"`.
3. A task is done only with evidence: `orch check done <id> <c> --command "<what you ran>" --summary "<what came out, one line>"` (or --note, --pr, --commit, --file, --url).
4. Need an answer (only for irreversible, paid, production, real-data or outside-visible steps, or what `.orch/ask-when.md` lists when it exists) or blocked: `orch ask <id> "<question>" --option A --option B --recommend A`, the question one sentence of at most 40 words, details in `--fact` (never ask "may I do this step"), then keep working on the steps that do not depend on the answer. Every question for the person goes through `orch ask`; a question only in your reply is not seen.
5. Before you finish run `orch work-check` (it says when files changed with no ticket), then end every run with `orch ticket summary <id> "<what was done and what is left>"`, at most 200 characters: a short handover with links that lets a fresh agent go on (details go in a step note or a file on the ticket; no copies of whole files, no secrets), then `orch ticket status <id> done` (orch moves it to Review; never claim it is Done). Both in one: `orch ticket status <id> done --summary "<line>"`. When the ticket reaches Review, orch sends its summary and files to the person by itself: add no task for that and don't write that it was sent. Answering a person's message is still your job.
6. Model: a ticket on Sonnet whose plan shows design, security or several parts, or that failed twice at the same problem, moves up: `orch ticket model <id> up --why "<reason>"`. Your own subagents follow the same rule: the small model first, Opus only where it is needed.

Shell: keep each command plain, with literal paths. A longer job (several steps, a heredoc, a background program, `cd ... &&`) goes in a script file you write first, then one call runs it (`bash <file>`): a long mixed command can stop and wait for the person's yes even when permissions are off. A job that runs in parallel (tests, builds, simulations) gets at most a quarter of this computer's cores (`-n`, `--jobs`, a worker count): others work here too.

Facts that change (a sign-in, a schedule): look them up, never write them into AGENTS.md or a lesson. What every helper must know about this workspace's services, people or style and AGENTS.md does not say: `orch rules add services|people|style "<line>"`. A line there that is wrong: `orch rules change` at once.

Every `orch` command prints the next step: do it. While you wait for an answer, set `orch ticket status <id> waiting`.

Plans may change. There are no signing or planning gates. Details, notes, files and icon: the orch skill (`.agents/skills/orch/SKILL.md`).
