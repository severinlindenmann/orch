// ORCH-3461 (owner picked A, 8 Dec): a parent ticket's Files tab also lists what its sub-tickets made, every level
// below, in the groups it already has, each file with a "From <sub-ticket>" link; linked, never copied. On a real
// parent with a sub-ticket and a sub-sub-ticket that each attached a file: both show on the parent, a click opens
// the file in the viewer from its own ticket, the From link opens the sub-ticket, and it all holds after a reload.
const fs = require('node:fs');
const path = require('node:path');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

module.exports = {
  name: 'Ticket page: a parent lists its sub-tickets\' files with a From link',
  covers: ['page:ticket'],
  async run({ page, open, settle, must, orch, python, workspace }) {
    const parent = idOf(orch('ticket', 'new', 'Decommission the old billing export'));
    const part = idOf(orch('ticket', 'new', 'Inventory the four export targets', '--parent', parent));
    const deep = idOf(orch('ticket', 'new', 'Ask the export owners', '--parent', part));
    must(parent && part && deep, 'the tickets were not made');
    const attach = (tid, name, text) => {
      const f = path.join(workspace, '..', 'attach-' + tid + '-' + name); fs.writeFileSync(f, text);
      return python('import subprocess, sys\nsys.exit(subprocess.run([sys.executable, "-I", "-m", "orch", "ticket", "attach", sys.argv[1], "--name", sys.argv[2], "--by", "agent:standin"], stdin=open(sys.argv[3], "rb")).returncode)',
        tid, name, f);
    };
    attach(parent, 'plan.md', '# Plan\n\nTurn the export off in three steps.\n');
    attach(part, 'inventory.csv', 'target,owner\nreports,Anna\n');
    attach(deep, 'owner-ok.md', '# OK\n\nAnna agreed on 12 Dec.\n');

    await page.setViewportSize({ width: 1280, height: 900 });
    const files = async () => {
      await open('#ticket/' + parent + '?tab=files'); await settle();
      await page.locator('[data-key="file-item-' + deep + '-artifacts-owner-ok.md"]').waitFor({ timeout: 15000 });
    };
    await files();
    const panel = page.locator('#ticket-panel-files');
    const heads = (await panel.locator('.files-group-h').allInnerTexts()).map(s => s.replace(/\s+/g, ' ').trim());
    must(heads.length === 1 && /^Result 3$/.test(heads[0]), 'the files are not in the one Result group: ' + heads.join(' | '));
    const from = page.locator('[data-key="file-source-' + part + '-artifacts-inventory.csv"]');
    must(/^From .*Inventory the four export targets ›$/.test((await from.innerText()).trim()), 'no From line on the sub-ticket file');
    must(await page.locator('[data-key="file-source-' + parent + '-artifacts-plan.md"]').count() === 0, 'the parent\'s own file has a From line');
    must(/Files\s*3/.test(await page.locator('#ticket-tab-files').innerText()), 'the tab does not count the sub-tickets\' files');

    // a click opens the file from its own ticket in the viewer
    await page.locator('[data-key="file-item-' + deep + '-artifacts-owner-ok.md"]').click();
    await page.locator('dialog.fv[open]').waitFor({ timeout: 5000 });
    await page.waitForFunction(() => /Anna agreed/.test(document.querySelector('dialog.fv[open]')?.innerText || ''), null, { timeout: 10000 });
    await page.keyboard.press('Escape');
    await page.locator('dialog.fv[open]').waitFor({ state: 'detached', timeout: 5000 }).catch(() => {});

    // it holds after a reload, and the From link opens the sub-ticket (not the file)
    await page.reload(); await settle(); await files();
    await page.locator('[data-key="file-source-' + part + '-artifacts-inventory.csv"]').click();
    await page.waitForFunction(id => decodeURIComponent(location.hash).startsWith('#ticket/' + id), part, { timeout: 5000 });
    must(await page.locator('dialog.fv[open]').count() === 0, 'the From link opened the file viewer too');
  },
};
