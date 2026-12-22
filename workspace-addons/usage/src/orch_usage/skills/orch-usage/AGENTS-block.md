## orch-usage
The accounts the helpers spend on (subscriptions, API credits), their limits, order and history, and what the helpers did. Read `.agents/skills/orch-usage/SKILL.md`.
See them: `orch usage list`; the last 7 days: `orch usage week`. Change a rule only when the person asks for it: `orch usage limit <account> <number>`; every change lands in the history.
A rule said in Chat or on the phone becomes one card the person applies: `orch usage propose --said "<their words>" --change "<what> <account>:<rest>"` (never apply it yourself).
Before your own subagent or a credit skill spends, ask `orch usage ask <kind of work>` (Lead, Code, Reviews, Builds, Scripts or Helpers); when it says No room, do not start it: say so on the ticket and wait.
