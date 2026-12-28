// ORCH-2742: New ticket takes a PDF (the wish: "only text files and pictures" refused it). The PDF is picked, its
// chip shows PDF, Create ticket keeps it byte for byte with the ticket as a file that came with the request; a program
// file is still refused in place with plain words. ORCH-3941: a web page report is kept the same way (any type but
// one that runs when opened).
const fs = require('node:fs');
const path = require('node:path');

const PDF = Buffer.from('%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n');
const PAGE = Buffer.from('<!doctype html><title>Report</title><p>Baseline queries: 12 of 12 fast.</p>\n');

module.exports = {
  name: 'New ticket: a PDF and a web page are kept with the ticket, a program file is refused',
  covers: ['ticket.new', 'page:new'],
  async run({ page, open, reload, act, must, orch, home, workspace }) {
    await open('#new');
    const form = page.locator('.new-ticket-page');
    await form.waitFor();
    await form.getByPlaceholder(/What should the helper do/).fill('Summarise the sandbox overview');
    const dir = fs.mkdtempSync(path.join(home, 'pdf-'));
    const pdf = path.join(dir, 'orch-sandbox-ueberblick.pdf'), exe = path.join(dir, 'setup.exe');
    const html = path.join(dir, 'baseline-report.html');
    fs.writeFileSync(pdf, PDF);
    fs.writeFileSync(html, PAGE);
    fs.writeFileSync(exe, 'MZ');
    const picker = form.locator('input[type="file"]').first();
    await picker.setInputFiles([exe]);
    await form.locator('.new-ticket-file-error').filter({ hasText: 'setup.exe' }).waitFor({ timeout: 10000 });
    must(/a program or an Office file with macros cannot be added/.test(await form.locator('.new-ticket-file-error').textContent()),
      'a refused file does not say why');
    await picker.setInputFiles([pdf, html]);
    const chip = form.locator('.new-ticket-file', { hasText: 'orch-sandbox-ueberblick.pdf' });
    await chip.waitFor({ timeout: 10000 });
    must((await chip.locator('.new-ticket-file-kind').textContent()) === 'PDF', 'the PDF chip does not say PDF');
    must(!(await form.locator('.new-ticket-file', { hasText: 'setup.exe' }).count()), 'a refused file was added');
    const pageChip = form.locator('.new-ticket-file', { hasText: 'baseline-report.html' });
    await pageChip.waitFor({ timeout: 10000 });
    must((await pageChip.locator('.new-ticket-file-kind').textContent()) === 'HTML', 'the web page chip does not say HTML');
    await act('ticket.new', () => form.getByRole('button', { name: 'Create ticket' }).click());
    await page.waitForFunction(() => location.hash.startsWith('#ticket/'), null, { timeout: 30000 });
    await reload();
    const all = JSON.parse(orch('ticket', 'list', '--all', '--json'));
    const t = all.find(x => x.title === 'Summarise the sandbox overview');
    must(t, 'no ticket was made');
    const full = JSON.parse(orch('ticket', 'show', t.id, '--json'));
    must(JSON.stringify([...((full.request || {}).files || [])].sort()) === JSON.stringify(['baseline-report.html', 'orch-sandbox-ueberblick.pdf']),
      'the PDF and the web page are not kept as files of the request: ' + JSON.stringify(full.request));
    const kept = path.join(workspace, '.orch', 'tickets', t.id, 'artifacts', 'orch-sandbox-ueberblick.pdf');
    must(fs.existsSync(kept) && fs.readFileSync(kept).equals(PDF), 'the PDF is not kept byte for byte with the ticket');
    const keptPage = path.join(workspace, '.orch', 'tickets', t.id, 'artifacts', 'baseline-report.html');
    must(fs.existsSync(keptPage) && fs.readFileSync(keptPage).equals(PAGE), 'the web page is not kept byte for byte with the ticket');
  },
};
