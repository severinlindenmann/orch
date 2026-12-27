# Network reach: the text for the customer's written ok (ORCH-5232)

We send this to the customer. They fill in the parts in [brackets], or we fill them in together, and answer in writing
(a signed letter, or a mail from a person who may decide this). Without that answer reach cannot be turned on.
Contract: `reach.md`.

---

**Subject: Your ok for network reach at [customer]**

[Our company] would like to run commands on a computer inside your network, so that we can work with tools that only
answer there. Please read this and answer in writing if you agree.

**What happens**

- A computer in your network ([which computer, who looks after it]) runs our program, orch Companion.
- An AI helper on our computer, working on one of our tickets, sends it single commands. Each command runs in a closed
  area on your computer. It does not see your computer's files, and it can connect only to addresses on the list you
  set there. Please set it to the table below.
- **The AI writes these commands, and no person reads each one before it runs.** A person of ours allows the ticket.
  Text the helper reads in your systems could mislead it into a command we did not intend.
- Your computer only calls out to our message server. You open no port, and there is no tunnel into your network.

**What we may reach**

| Address and port | What it is |
|---|---|
| [db.intern:5432] | [stock database] |
| | |

**Until when**

This ok ends on **[date, at most 12 months from today]**. After that nothing runs. To go on we ask you again.

**What comes to us, and where it goes**

- The output of each command and the files it asks for are sent back to **our computer**. They are sealed on the way,
  so the message server cannot read them.
- Our helper is an AI model. What comes back **also reaches its provider, [name of the AI provider]**, and is handled
  there under [link to their terms for our account].
- We keep what came back on our computer for [how long] and then delete it.
- The notes on our ticket hold every command we ran (a command can contain values seen in an earlier result) and may
  quote parts of results. These notes are kept with our tickets, including their copies: [our backup, our phones].
- If you do not allow your data to leave your network or to reach an AI provider, please do not give this ok.

**What limits what we can read**

The list of addresses limits **where** we can connect. **What** can be read there is limited only by the login you give
us: a database login that may read every table lets us read every table, and a login that may change or delete lets a
command change or delete. Please create a login for this work that may only read, unless you want us to change things,
and remove it when this ends.

Your passwords stay on your computer. You store them there, a command uses one by its name, and it is blanked out of
what comes back. That protects against accidents, not against a command written on purpose to get around it.

**What stays in your hands**

- Reach is off until you switch it on, on your computer. You can switch it off at any time; a running command stops at
  once.
- The list of addresses and the end date are set on your computer, by you. We cannot add to them from outside.
- On our side a person also has to allow it, for one ticket at a time, for at most 7 days each time.
- Every command, also a refused one, is written into a text file on your computer that you can read and keep.
- orch uses this computer for reach only. It does not also give it computing work for us or for others.
- You can take this ok back at any time by writing to [our contact].

**Please also check**

If these systems hold personal data, or data that belongs to others, you confirm that you may let us see it in the way
described here. Tell us if you need a data processing agreement first.

**Your answer**

> We agree that [our company] may use network reach at [customer] as described above, for these addresses, until
> [date].
>
> Name, role: ______________________  Date: ____________  Signature (or sent from my own mail): ______________________
