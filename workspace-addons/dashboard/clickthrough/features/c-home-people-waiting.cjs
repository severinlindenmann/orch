// Home (ORCH-6737): somebody wrote from a browser the owner has not matched to a person, so Home says so and Match
// opens Settings, People. The files it writes are moved away at the end, so later click-throughs see one person.
const SET = `
import json, pathlib, sys
from orch import people
root = pathlib.Path(sys.argv[1])
snap = root / ".agents/skills/orch-relay/workspaces.json"
snap.parent.mkdir(parents=True, exist_ok=True)
if snap.exists():
    snap.rename(snap.with_name("workspaces.json.ct-before"))
snap.write_text(json.dumps({"phones": [{"id": "ph_aaaaaaaaaa", "name": "Chrome on Mac", "kind": "browser"}]}))
people.turn_on(root, "Anna")
people.note_refused(root, "ph_aaaaaaaaaa", "this browser is not tied to a person yet")
`;
const RESET = `
import pathlib, sys
root = pathlib.Path(sys.argv[1])
for name in (".orch/local/people.json", ".orch/local/people-refused.jsonl", ".agents/skills/orch-relay/workspaces.json"):
    p = root / name
    p.rename(p.with_name(p.name + ".ct-done"))
before = root / ".agents/skills/orch-relay/workspaces.json.ct-before"
if before.exists():
    before.rename(before.with_name("workspaces.json"))
`;
module.exports = {
  name: 'Home: somebody waits to be matched to a person',
  covers: ['page:home'],
  async run({ page, open, reload, must, shot, python, workspace }) {
    await python(SET, workspace);
    try {
      await open('#home');
      await reload();
      const row = page.locator('[data-people-waiting]');
      await row.waitFor({ timeout: 20000 });
      must((await row.innerText()).includes('Somebody waits to be matched: Chrome on Mac.'), 'Home does not name who waits');
      await shot('people-waiting');
      await row.getByRole('link', { name: 'Match' }).click();
      await page.locator('#settings-panel-people').getByText('Messages not accepted').waitFor({ timeout: 20000 });
    } finally {
      await python(RESET, workspace);
    }
  },
};
