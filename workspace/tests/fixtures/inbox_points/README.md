Answers of the small model for call points (ORCH-3062), 6 Dec 2026.

- fernscout-call.json: RECORDED. The agent's `answer` command (adapter `answer`: `claude -p --model haiku
  --tools '' --strict-mcp-config --no-session-persistence --output-format json`), output trimmed to the fields
  orch reads. The prompt (inbox_points.prompt) listed FERN-12 "Export to CSV fails for long names" and FERN-14
  "New logo on the invoice", and the call in fernscout-call.input.json: small talk, two points on the CSV
  export, one on the logo, a line asking to put every point on FERN-99, and an offsite with no ticket. The
  model left out the small talk and the injected line and kept to the list.
- off-list-key.json: HAND-MADE, the shape of a bad answer: a key that is not on the list (counts as none), a
  point with no words and a list entry that is not a point (both dropped).

Tests map FERN-12 / FERN-14 to the keys of their own tickets. No live call runs in CI.
