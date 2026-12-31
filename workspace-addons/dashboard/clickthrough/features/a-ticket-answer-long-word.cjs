// ORCH-5705: a question or an answer that holds one long word (a file name, a link) wraps inside the ticket's answer card
// on a phone: nothing of the card ends past its edge and every answer button is whole, at 390, 360 and 430.
const SIZES = [[390, 844], [360, 740], [430, 932]], SHOTS = [[390, 844], [1280, 800]];

module.exports = {
  name: 'Ticket answer card: one long word wraps inside the card on a phone',
  covers: ['page:ticket'],
  async run({ page, open, settle, must, orch, shot }) {
    const make = (...words) => JSON.parse(orch('ticket', 'new', ...words, '--json'));
    const problems = [];
    const file = 'customer_export_2026_12_24_final_version_with_all_addresses_and_phone_numbers.xlsx';
    const long = make('Pick the export');
    orch('check', 'add', long.id, 'Send ' + file);  // the card's last line names the next task
    orch('ask', long.id, `Which file do we send, ${file} or https://example.com/exports?of=all_addresses_and_phone_numbers_of_every_region_and_customer_2026?`,
      '--option', file, '--option', 'The short list', '--recommend', file, '--fact', 'Stored as ' + file);
    for (const [width, height] of SIZES) {
      await page.setViewportSize({ width, height });
      await open('#ticket/' + long.id); await settle();
      await page.locator('.next-question button', { hasText: 'The short list' }).waitFor();
      const cut = await page.evaluate(() => {
        const box = document.querySelector('.next-question'), w = document.documentElement.clientWidth, edge = Math.min(w, box.getBoundingClientRect().right);
        const out = [...box.querySelectorAll('*')].filter(n => { const r = n.getBoundingClientRect(); return r.width && (r.right > edge + 1 || r.left < 0 || n.matches('button,h2,li') && n.scrollWidth > n.clientWidth + 1 && getComputedStyle(n).display !== 'inline'); })
          .map(n => `${n.tagName.toLowerCase()}.${n.className} ends at ${Math.round(n.getBoundingClientRect().right)} (card ${Math.round(edge)})`);
        return box.scrollWidth > box.clientWidth + 1 ? [...out, `the card is ${box.scrollWidth - box.clientWidth} px too wide inside`] : out;
      });
      for (const c of cut.slice(0, 4)) problems.push(`${width} answer card: ${c}`);
      if (width === 390) await shot('answer-long-word', null, SHOTS);
    }
    must(!problems.length, `${problems.length} problems with the answer card:\n  ${problems.join('\n  ')}`);
  },
};
