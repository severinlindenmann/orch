# Usage

- usage.html: two tabs (ORCH-4795, owner picked draft A on 22 Dec 2026). Accounts opens first. Work (`usage.html#work`)
  is drawn by the add-on's real script (`workspace-addons/usage/src/orch_usage/web/work.js`) on `demo/api/work`, so the
  mockup and the product can not drift. Open from a static server rooted at the repo.
- Each subscription's tile shows this week against its budget.
- What was on the Insights page and is not here: the health check is in `../skills/skills.html`; recording, sharing and
  deleting one ticket's details are in `../settings/settings-general.html`; a workspace that had only Insights gets one
  row on Home (`../home/home.html`, `need-core-moved-insights`).
- After "Move here" saved an order that Usage would change by itself, a message stands under "How helpers get an account"
  (ORCH-6599): `<div class="banner info"><p class="grow">Usage orders subscriptions by itself.</p><button
  type="button" class="btn outline sm">Keep my order</button></div>`. A press answers "Your order stays." with Undo.
- Removing an account says "<name> removed" with Undo for a moment (ORCH-6585); Undo brings it back with its rule and amount.
