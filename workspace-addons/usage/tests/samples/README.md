Recorded sample answers for the Codex and GitHub Copilot usage readers (ORCH-4398).

- codex-rollout-2026-12.jsonl: three events from a real Codex session log (December 2026), with the token counts and
  message text taken out. Only the rate-limit fields are as Codex wrote them.
- codex-rollout-2025-older.jsonl: the older form (a 5-hour and a week window, reset in seconds), written from it.
- copilot-user-*.json: the shape GitHub's undocumented /copilot_internal/user answers, with made-up logins and numbers.
  Copilot is never used in the orch dev workspace, so these were not read from a real account.
