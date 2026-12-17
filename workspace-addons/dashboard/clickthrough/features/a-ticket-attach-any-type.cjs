// ORCH-3941 (wish from Workspace Pilatus: "a .sql file shows on the ticket, but an .html report in the same folder
// was refused"): `orch ticket attach` keeps any file a helper made, byte for byte - a web page, a notebook, code - and
// still refuses a program with plain words. On the ticket's Files tab each one is listed, and the notebook opens in the
// file viewer as its cells (Markdown rendered, code with its run number, the output as text); its HTML output is never
// rendered.
const fs = require('node:fs');
const path = require('node:path');
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];

const PAGE = '<!doctype html><title>Baseline report</title><h1>Baseline</h1><p>12 of 12 queries fast.</p>\n';
const SQL = 'select count(*) from orders where day >= current_date - 7;\n';
const NOTEBOOK = JSON.stringify({ metadata: { kernelspec: { language: 'python' } }, nbformat: 4, nbformat_minor: 5, cells: [
  { cell_type: 'markdown', metadata: {}, source: ['## Weekly sign-ups\n', 'From the shop export.'] },
  { cell_type: 'code', execution_count: 1, metadata: {}, source: ['print(412)'], outputs: [
    { output_type: 'stream', name: 'stdout', text: ['412\n'] },
    { output_type: 'display_data', metadata: {}, data: { 'text/html': ['<b id="nb-html-out">bold</b>'] } }] }] });

module.exports = {
  name: 'Ticket files: a helper attaches a web page, a notebook and code; the notebook opens as cells',
  covers: ['page:ticket'],
  async run({ page, open, settle, must, orch, python, workspace }) {
    const tid = idOf(orch('ticket', 'new', 'Baseline the shop queries'));
    // `orch ticket attach` reads the file from its input, as a helper sends it; returns [exit code, error words]
    const attach = (name, bytes) => {
      const f = path.join(workspace, '..', 'attach-' + name); fs.writeFileSync(f, bytes);
      return JSON.parse(python('import json, subprocess, sys\nr = subprocess.run([sys.executable, "-I", "-m", "orch", "ticket", "attach", sys.argv[1], "--name", sys.argv[2], "--by", "agent:standin"], stdin=open(sys.argv[3], "rb"), capture_output=True, text=True)\nprint(json.dumps([r.returncode, r.stderr]))',
        tid, name, f));
    };
    for (const [name, bytes] of [['baseline-report.html', PAGE], ['baseline-queries.sql', SQL], ['sign-ups.ipynb', NOTEBOOK]]) {
      const [code, err] = attach(name, bytes);
      must(code === 0, name + ' was refused: ' + err);
      const kept = path.join(workspace, '.orch', 'tickets', tid, 'artifacts', name);
      must(fs.existsSync(kept) && fs.readFileSync(kept, 'utf8') === bytes, name + ' is not kept byte for byte');
    }
    const [code, err] = attach('setup.exe', 'MZ');
    must(code !== 0 && /runs when someone opens it/.test(err), 'a program was not refused with plain words: ' + err);
    must(!fs.existsSync(path.join(workspace, '.orch', 'tickets', tid, 'artifacts', 'setup.exe')), 'the program was kept');

    await open('#ticket/' + tid + '?tab=files'); await settle();
    const panel = page.locator('#ticket-panel-files');
    await panel.locator('.files-row').first().waitFor({ timeout: 15000 });
    const listed = (await panel.innerText()).replace(/\s+/g, ' ');
    for (const name of ['baseline-report.html', 'baseline-queries.sql', 'sign-ups.ipynb']) must(listed.includes(name), name + ' is not on the Files tab');
    await panel.locator('[data-key="file-item-artifacts-sign-ups.ipynb"]').click();
    const viewer = page.locator('dialog.fv[open]');
    await viewer.waitFor({ timeout: 5000 });
    await viewer.locator('.fv-nb').waitFor({ timeout: 10000 });
    const shown = (await viewer.locator('.fv-nb').innerText()).replace(/\s+/g, ' ');
    must(/Weekly sign-ups/.test(shown), 'the Markdown cell is not shown: ' + shown);
    must(/In \[1\]/.test(shown) && /print\(412\)/.test(shown), 'the code cell is not shown with its run number: ' + shown);
    must(/412/.test(shown) && /This output shows only in Jupyter/.test(shown), 'the outputs are not shown as text: ' + shown);
    must(!(await viewer.locator('#nb-html-out').count()), 'an HTML output was rendered');
    must(/Notebook/.test(await viewer.innerText()), 'the viewer does not call it a Notebook');
    await page.keyboard.press('Escape');
    await viewer.waitFor({ state: 'detached', timeout: 5000 }).catch(() => {});
  },
};
