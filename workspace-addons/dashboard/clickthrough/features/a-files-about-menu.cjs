// ORCH-5705: Files › What is included opened half off the left edge of a phone (its button stands on the left there, the box
// hung from its right edge). The add-on's real page and script with the real kit; only its server's answers are stand-ins.
const fs = require('node:fs');
const path = require('node:path');
const FILES = path.resolve(__dirname, '../../../files/src/orch_files/web');
const KIT = path.resolve(__dirname, '../../../../workspace/src/orch_ui/static');
const SIZES = [[390, 844], [360, 740], [430, 932]], SHOTS = [[390, 844], [1280, 800]];

module.exports = {
  name: 'Files: What is included opens wholly inside a phone screen',
  covers: ['page:home'],
  async run({ page, base, open, must, shot }) {
    await open('#home');
    const problems = [];
    const type = f => ({ '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.woff2': 'font/woff2' })[path.extname(f)] || 'application/octet-stream';
    await page.route('**/files-page/**', route => {
      const at = new URL(route.request().url()).pathname.split('/files-page/')[1];
      if (!at) return route.fulfill({ contentType: 'text/html', body: fs.readFileSync(path.join(FILES, 'index.html'), 'utf8').replaceAll('__P__', '/files-page') });
      const local = at.startsWith('kit/') ? path.join(KIT, at.slice(4)) : at.startsWith('web/') ? path.join(FILES, at.slice(4)) : '';
      if (local && fs.existsSync(local)) return route.fulfill({ contentType: type(local), body: fs.readFileSync(local) });
      return route.fulfill({ json: { ready: true, total: 0, folders: [], files: [], items: [], rows: [] } });
    });
    for (const [width, height] of SIZES) {
      await page.setViewportSize({ width, height });
      await page.goto(base + '/files-page/');
      await page.locator('#files-about > summary').click();
      await page.waitForTimeout(250);
      const r = await page.evaluate(() => {
        const box = document.querySelector('#files-about > .menu-pop'), b = box.getBoundingClientRect(), row = box.querySelector('label');
        row.scrollIntoView({ block: 'nearest' });
        const l = row.getBoundingClientRect();
        return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, w: document.documentElement.clientWidth, h: innerHeight,
          tap: row.contains(document.elementFromPoint(l.left + l.width / 2, l.top + l.height / 2)) };
      });
      if (r.left < 0 || r.right > r.w || r.top < 0 || r.bottom > r.h) problems.push(`${width}: the box stands at x ${Math.round(r.left)} to ${Math.round(r.right)}, y ${Math.round(r.top)} to ${Math.round(r.bottom)} in ${r.w}x${r.h}`);
      if (!r.tap) problems.push(`${width}: its switch cannot be tapped`);
      if (width === 390) await shot('files-included', null, SHOTS);
    }
    must(!problems.length, `What is included on a phone:\n  ${problems.join('\n  ')}`);
  },
};
