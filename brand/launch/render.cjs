// Draw every picture of the kit: node brand/launch/render.cjs [out folder] [piece ...]
// PLAYWRIGHT=<path> when playwright is not in node_modules.
const path = require('path'), fs = require('fs'), { pathToFileURL } = require('url');
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright');
const { launch } = require('../../e2e/headless.cjs');
(async () => {
  const out = path.resolve(process.argv[2] || path.join(__dirname, 'out')); fs.mkdirSync(out, { recursive: true });
  const url = pathToFileURL(path.join(__dirname, 'kit.html')).href, b = await launch(chromium, { headless: true });
  const first = await b.newPage(); await first.goto(url);
  const pieces = process.argv.length > 3 ? process.argv.slice(3) : await first.evaluate(() => window.PIECES);
  await Promise.all(pieces.map(async n => {
    const p = await b.newPage(); await p.goto(`${url}?piece=${n}`, { waitUntil: 'networkidle' });
    const [width, height] = await p.evaluate(() => window.SIZE); await p.setViewportSize({ width, height });
    await p.screenshot({ path: path.join(out, `${n}.png`) }); await p.close();
  }));
  // the carousel as one PDF, one slide per page: what LinkedIn takes as a document post
  if (process.argv.length <= 3) {
    const p = await b.newPage(), src = i => 'data:image/png;base64,' + fs.readFileSync(path.join(out, `slide-${i}.png`)).toString('base64');
    await p.setContent(`<style>@page{size:1080px 1350px;margin:0}body{margin:0}img{display:block;width:1080px;height:1350px}</style>${[1, 2, 3, 4, 5, 6].map(i => `<img src="${src(i)}">`).join('')}`);
    await p.pdf({ path: path.join(out, 'carousel.pdf'), width: '1080px', height: '1350px', printBackground: true });
  }
  await b.close(); console.log(`${pieces.length} pictures in ${out}`);
})();
