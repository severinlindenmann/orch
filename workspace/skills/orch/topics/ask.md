# Ask the person

- You are blocked (a tool or permission is refused): `orch ask`, then go on with the other steps.

**Need an answer or blocked**

    orch ask <id> "<question>" --option A --option B --recommend A
    orch ask <id> "<question>" --option A --option B --recommend A --check <c>  # tie it to a step
    orch ask <id> "<question>" ... --if-wait "<what happens while nobody answers>" --fact "<a fact that decides it>"  # optional, one line each, up to 4 --fact
    orch ask <id> "<question>" ... --said <m_... | history:<time> | rules:<line>>  # quote the person: their chat line id, the time of their line, or a line of .orch/ask-when.md; orch copies the words (never type a quote)
    orch ask <id> "<question>" ... --due 2026-12-01T09:00  # optional: when the answer is needed; Review shows it as the next deadline
    orch ask <id> "<which ones should I work out?>" --idea "<idea>" --idea "<idea>" ...  # 2 to 12 ideas, no --option: the person sorts each (Keep, Later or No); work on the kept ones, the rest comes back as its own card
    orch ask <id> --take-back <q> "<why>"          # the question no longer matters: take it back (it leaves the person's list); do it at once when new input, a merge or your own work settled it
    orch ask <id> --in-conversation <q> "<their words>"  # the person answered you in your window, not on the card: write their words on it, it closes

Limits of `orch ask`:
- The question is one short sentence of at most 40 words; the rest goes in --fact, --because or a card.
- A question has answers to pick: two or more --option, and --recommend one of them.
- A card (--draft, --link, --plan or --choose) needs --then; it takes --option only with --choose, and --choose needs at least two --option "ID=Title[:file]".
- --before and --after go together (with --choose: --before alone).

Every question for the person goes on the ticket this way, never only in your reply: a question in the reply alone is not seen (the ticket keeps saying Working), and orch sends you back once when a turn ends that way.

With `workflow.review_cards` cards waiting on Review (default 30) a new one is refused: decide it yourself when it can be undone, else go on with other steps and ask later (`orch wait <id> --until <time>`).

One card per decision, with every variant as an option. `orch ask` keeps the list short by itself: the very same question (words, options, facts) answered less than 12 hours ago is not asked again (it prints the answer: go on with it), the same question with other options replaces the open one, and a question tied to a step (`--check`) is taken back when that step is finished: a question that must stay open goes without `--check`.

Write the question for a person who has not seen your work, in plain words:
- Say what you need to know and why it matters. Use names (the task, the document), never internal ids like `c1` or `q1`, and never folder or file paths such as `docs/` or `.orch/...` (a path is fine only inside a quoted error message).
- Offer at least two short answer options a person can click and recommend one with `--recommend` (the person can still answer in their own words). Keep the question to one sentence or two.
- NEVER ask the person to provide, paste or type a password, token, API key or any other credential, neither in the question nor as an option (not even "and credentials in .orch/secrets/ if needed"). `orch ask` refuses such questions.
- When the person must run one command (a setting only a person may change, an install), make it a run card: `orch ask <id> "Turn on release walks?" --run "orch config set github.release_walks install,services" --option "Leave it off for now"` (the other answer is one of: Not now, Leave it off for now, Leave it as it is, Skip it, Do it later). The card shows the command with Copy and Run it now; one click runs it for the person and answers I ran it, with what it printed. orch writes what it changes and how to undo it, never you. Only some orch settings, the commands an add-on that is on offers for cards (its skill names them) and `brew install|uninstall|upgrade <plain names>` get Run it now; any other command (any other `orch` command only a person may run, such as `orch review security 12 fixed-by 15`, a script, a sign-in such as `codex login`) still gets the card, with Copy and, where the person's page has a terminal, Run in terminal: it types the command into that terminal and the person presses Enter there. Never write a command for the person into a plain question: only a run card gives them these buttons. You never answer a run card yourself.
- Any other command on a run card (a script of the workspace, a build tool; not an `orch` command) also gets Run once: the person's click runs it here, its output shows in the chat, and with exit 0 the card is answered I ran it with the last lines. After that the person may allow it without asking. Then run it yourself with `orch run allowed <id> -- sh tools/check.sh` (word for word as on the card): it prints the output and exits with the command's exit code. `orch run allowed-list` shows what is allowed here. An edited script, another argument, a deploy or anything that reaches another computer is refused: ask again with `orch ask --run`. You never add to that list (run allow, run allow-remove and run once are the person's clicks).
- If you need access you do not have: ask only "Is access to <the service> set up for this workspace?" or offer the option "I will set it up myself", and say in the ticket summary what is missing. A person sets access up outside the chat (credentials live in `.orch/secrets/`, ignored by git); you never receive them in an answer.

nothing is left that you can do without the answer. Do not treat silence as an answer. On your next run, when the
answer is in `orch ticket show <id>`, set the ticket active again and follow it. A person answers with `orch answer <id> q1 "<answer>"`, or discards a question that no longer matters with `orch answer <id> q1 --discard` (it reads "Taken back: Discarded by the person"; go on without it). See everything that
waits for a person with `orch needs`.
