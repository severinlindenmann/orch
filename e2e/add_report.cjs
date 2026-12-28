// ORCH-6466: what A-MKT2 says about an add that did not finish. The add window may be closed by then, so nothing here
// waits for an element. `line` is short because e2e/main.py cuts a scenario's reason at 300 characters: the add-on
// first, then whether the window was still open, what the page showed and how the add run itself stands.
const clip = (s, n) => {
  s = String(s || '').replace(/\s+/g, ' ').trim();
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
};

async function addReport(page, name, loads) {
  const texts = css => page.locator(css).allInnerTexts().catch(() => []);
  const dialog = (await texts('dialog[open]')).join(' | ');
  const notes = (await texts('.banner:visible, [role=alert]:visible, .toast:visible')).join(' | ');
  const body = (await texts('body')).join(' ');
  // the run as the server has it: it names a failed step even when the page no longer shows it
  const job = await page.evaluate(async () => {
    const r = await fetch('/api/addon-job', { cache: 'no-store', signal: AbortSignal.timeout(5000) });
    return r.ok ? (await r.json()).job : { state: 'HTTP ' + r.status };
  }).catch(e => ({ state: 'not readable: ' + e.message }));
  const run = job ? [job.state, job.failed, job.reason].filter(Boolean).join(' ') : 'none';
  const at = String(page.url()).replace(/^[^#]*/, '').replace(/launch=[^&]*/, 'launch=…') || '(no #)';
  const shown = dialog || notes || body || 'nothing';
  return {
    line: `${name}: the add did not finish. Window ${dialog ? 'open' : 'closed'}, ${loads} reload(s). `
      + `Run: ${clip(run, 70)}. Page: ${clip(shown, 90)}`,
    full: [`add-on: ${name}`, `address: ${at}`, `page loads during the add: ${loads}`,
      `add window: ${clip(dialog, 800) || 'closed'}`, `notes on the page: ${clip(notes, 800) || 'none'}`,
      `add run: ${clip(JSON.stringify(job), 1200)}`, `page text: ${clip(body, 800)}`].join('\n'),
  };
}

module.exports = { addReport };
