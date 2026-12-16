// Snapshots of the running web app for its mockup (workspace-addons/dashboard/mockup/relay/web-app), used by
// screens.mjs and more.mjs with SNAP=<folder>: the page's body without scripts, pictures shrunk to small JPEGs in
// pics/ named by their content, the test relay's address replaced by an example one.
import crypto from 'crypto';
import fs from 'fs';

export function makeSnap(page, SNAPS, swap = {}) {
  const PUB = process.env.PUB;
  return async (name) => {
    if (!process.env.SNAP || !SNAPS[name]) return;
    let body = await page.evaluate(async () => {
      const b = document.body.cloneNode(true);
      const live = [...document.body.querySelectorAll('img')];
      const copy = [...b.querySelectorAll('img')];
      for (let i = 0; i < live.length; i++) {
        const im = live[i];
        if (!/^blob:/.test(im.src) || !im.naturalWidth) continue;
        const w = Math.min(360, im.naturalWidth), h = Math.round(im.naturalHeight * w / im.naturalWidth);
        const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
        cv.getContext('2d').drawImage(im, 0, 0, w, h);
        copy[i].src = cv.toDataURL('image/jpeg', 0.6);
      }
      b.querySelectorAll('script, .toasts > *').forEach((n) => n.remove());
      for (const el of b.querySelectorAll('textarea')) el.textContent = '';
      return b.outerHTML;
    });
    // each picture once, as a file in pics/ named by its content; the test relay's address as an example one
    const pics = `${process.env.SNAP}/pics`;
    fs.mkdirSync(pics, { recursive: true });
    body = body.replace(/data:image\/jpeg;base64,([A-Za-z0-9+/=]+)/g, (_, b64) => {
      const buf = Buffer.from(b64, 'base64');
      const n = crypto.createHash('sha256').update(buf).digest('hex').slice(0, 12) + '.jpg';
      fs.writeFileSync(`${pics}/${n}`, buf);
      return 'pics/' + n;
    }).split(new URL(PUB).host).join('relay.example.org');
    for (const [from, to] of Object.entries(swap)) body = body.split(from).join(to);
    const K = '../../../../../workspace/src/orch_ui/static/';
    const head = `<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark">\n<title>Web app: ${SNAPS[name]} (mockup, ORCH-4141, ORCH-4143) · orch</title>\n` +
      ['tokens', 'components', 'motion', 'widgets'].map((f) => `<link rel="stylesheet" href="${K}${f}.css">`).join('\n') + '\n</head>\n';
    fs.writeFileSync(`${process.env.SNAP}/${SNAPS[name]}.html`, head + body + '\n<script src="mockup.js"></script>\n</html>\n');
  };
}
