# Cards: something the person must see to decide

**To ask the owner to decide on something they must see** (a draft, options A/B/C, before/after, a plan, a link before it goes public), put a card on the question. It is the same `orch ask`, with `--draft`, `--link`, `--plan` or `--choose` and `--then` (what happens after the answer). Never decide for the owner.

    orch ask <id> "Home: which layout?" --choose "Home layout" --option "A=As today:files/a.png" --option "B=Recent first:files/b.png" --suggest B --then "I build the one you pick."
    orch ask <id> "New intro text" --draft "Intro" --file artifacts/intro.md --then "I use it." --ok "Use it"
    orch ask <id> "Before or after?" --draft "Header" --before files/old.png --after files/new.png --then "I ship the new one."
    orch review wait <id>        # wait until the card is answered
    orch ticket show <id>        # "What applies now" and the answers, in the owner's words
    orch review list             # what still waits for the owner
    orch review link             # the address of the review page, to send the owner

A card file is a project path or `artifacts/<name>`: the file in this ticket's own folder (`orch ticket artifacts-dir`).
Other cards: `--draft`, `--plan`, `--link` (with `--open <address>`), `--before F --after F`. The answer may carry changes: do exactly those, nothing more.
The question text is shown on the card in full: write the Now / Proposal there, keep `--why` to one line. Mark what you
recommend: `--suggest <option>` on a choice, `--suggest ok` or `--suggest no` on another card. A choice can show how it
is today beside the options: `--choose ... --before files/today.png`. Several cards that belong together (a design
review): give each the same `--group "<short name>"`; the person sees them as one set with its own count.
Links to look at beside the card (a mockup, an issue): `--ref "Mockup=http://…"` (up to 5). A line under one option of
a choice: `--describe "A=Keeps the menu as it is"`.

**Which card the person gets** (owner, 25 Nov). orch picks the card from what you attach; you never name it. The same
rules hold for any work: taxes, a campaign, a trip, a website. Ask yourself what you need from the person:

| You need | You attach | The person sees |
|---|---|---|
| an answer | 2 to 4 `--option`, one `--recommend` | Question (Decide, on top: it holds up work) |
| a pick between ways they must see | `--choose` with a picture or line per option, `--suggest` | Choice |
| a look at a result | `--before`/`--after`, pictures, a document, changed words (`diff`), numbers (`chart`, a table), what a check found (`status`, chips) | Before and after, Pictures, Document, Changed words, Numbers or Test results (Look at the result) |
| a click only they may make | `--link --open <address>` (with `--merge` for a release), `--run "<orch setting>"` | Put it live or Run it |
| them to do something in person | `--run "<a sign-in or a command only they can run>"`, or up to 6 `--try "<one short step>"` to try by hand | Try it yourself |
| nothing: you only report | nothing | no card: `orch ticket summary` |

- The question is one short sentence (at most 40 words). Steps and details go in a step note or a file on a card (the
  ticket summary is at most 200 characters).
- Finished work is never asked about: set the ticket to Review. The Reviewer looks first; only what it leaves reaches
  the person (in Reviewer mode "propose" it proposes and the person clicks).
- `orch ask` refuses a question longer than 40 words and a report of a state ("the helper is offline", "for your
  information"): write those in the ticket summary. It also refuses a question without answers to pick: give 2 to 4
  `--option` and a `--recommend` (the person can still write their own answer). Stuck cards are made by orch alone.

**Cards are short and visual, never a text wall** (owner 17 Nov: "I will never read reviews like that"). A headline is one sentence; everything long goes in `details`, which sits behind one click. Pick the format that fits the news, as in the style guide (`/styleguide`, "Review card formats"):
- Work finished: a Check card (orch builds it: headline, progress bar, chips, short steps). Put your result in the ticket summary: its FIRST sentence is the headline, so make it say the outcome.
- Looks different: `--before` and `--after` pictures, one line of words. Several ways: `--choose` with a picture per option.
- Numbers: a chart. Order or how it works: a flow of at most 6 boxes. Wording or files changed: a diff.
- Many items or a comparison: a table. Something failed: say what, where and what you need, in 2 lines. A page to try: `--link` with `--open`.
Write the card as a JSON file and pass it with `--file card.json` on `--draft` or `--plan`:
    {"headline": "Page load is 2.4 s faster.", "progress": {"done": 5, "total": 5},
     "chips": [{"text": "17 tests passed", "tone": "ok"}], "flow": ["Idea", "Build", "Ticket"],
     "chart": {"unit": " s", "bars": [{"label": "Before", "value": 4.2}, {"label": "After", "value": 1.8}]},
     "diff": [{"op": "-", "text": "Approve"}, {"op": "+", "text": "Looks good"}], "details": ["Long text here."]}
Chip tones: ok, warn, bad, info. Use only the fields you need. Add a screenshot (`--before`/`--after`) whenever the work has something to look at.

A GitHub pull request only the person may merge: `orch ask <id> "Merge release 3?" --link "Release 3" --open <pull request address> --merge --then "<what follows>"`. The person's Merge click merges it with their own GitHub login; never merge it yourself. A new commit later: orch replaces the open card by itself once the checks pass.

`--check <c>` ties a card to a step, as on a plain question; a card stays open when that step is finished.

The ticket now waits for the answer (Waiting). Keep working on the steps that do not depend on it; stop only when
