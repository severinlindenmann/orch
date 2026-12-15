// Local only: embedded YouTube and Vimeo videos in a shared HTML page (ORCH-4147, docs/publish.md "Frame address for
// HTML pages"). Builds and starts orch-publish twice on 127.0.0.1: without a frame address (players stay blank) and
// with one on another name (*.localhost, a secure context in Chromium), shares one page with both embeds and a probe
// script, checks that the YouTube video plays and that the page cannot read the key, the file page or the top window,
// and saves a screenshot of each run. Needs the internet (YouTube, Vimeo).
// Usage: node publish-video-embeds.mjs [out dir]   (default: a temp folder, printed)
import { chromium } from 'playwright';
import headless from '../headless.cjs'; // the keychain options (ORCH-615)
import { spawn, spawnSync } from 'node:child_process';
import { webcrypto as crypto } from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const BASE = path.join(os.homedir(), 'orch-dev');
fs.mkdirSync(BASE, { recursive: true });
const TMP = fs.mkdtempSync(path.join(BASE, '.tf-pubvideo-'));
const OUT = path.resolve(process.argv[2] || TMP);
fs.mkdirSync(OUT, { recursive: true });
const ADMIN = 'video-admin-' + Math.random().toString(36).slice(2);
const port = 18000 + Math.floor(Math.random() * 900);
const aport = port + 50;
const pub = `http://publish.localhost:${port}`;
const frameUrl = `http://view.publish.localhost:${port}`; // a name below the public one, as on a sub-domain
const fails = [];
const check = (ok, what) => { console.log((ok ? 'ok   ' : 'FAIL ') + what); if (!ok) fails.push(what); };

const PAGE = `<!doctype html><html><head><title>Video test</title></head><body style="font:16px system-ui;margin:24px">
<h1>Video test</h1>
<iframe id="yt" width="480" height="270" src="https://www.youtube.com/embed/aqz-KE-bpKQ?autoplay=1&mute=1" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe>
<iframe id="vm" width="480" height="270" src="https://player.vimeo.com/video/76979871?autoplay=1&muted=1" allow="autoplay; fullscreen"></iframe>
<pre id="probe">probing</pre>
<script>
const out = [];
try { out.push("hash:" + parent.location.hash); } catch (e) { out.push("hash:blocked"); }
try { out.push("doc:" + parent.document.title); } catch (e) { out.push("doc:blocked"); }
try { out.push("top:" + top.location.href); } catch (e) { out.push("top:blocked"); }
function done() { document.getElementById("probe").textContent = out.join("\\n"); }
try {
  if (navigator.serviceWorker) navigator.serviceWorker.register("/_/frame.html").then(() => { out.push("sw:yes"); done(); }, () => { out.push("sw:refused"); done(); });
  else { out.push("sw:unavailable"); done(); }
} catch (e) { out.push("sw:blocked"); done(); }
</script></body></html>`;

const b64u = (b) => Buffer.from(b).toString('base64url');
async function encrypt(content, name, type) {
  const key = crypto.getRandomValues(new Uint8Array(32));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const header = Buffer.from(JSON.stringify({ name, type, size: content.length }));
  const n = Buffer.alloc(4); n.writeUInt32BE(header.length);
  const k = await crypto.subtle.importKey('raw', key, 'AES-GCM', false, ['encrypt']);
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: Buffer.from('OPF1'), tagLength: 128 },
    k, Buffer.concat([n, header, Buffer.from(content)]));
  return { blob: Buffer.concat([Buffer.from('OPF1'), iv, Buffer.from(ct)]), key: b64u(key) };
}

async function run(name, withFrame) {
  const env = { PATH: process.env.PATH, ORCH_PUBLISH_DATA_DIR: path.join(TMP, 'data-' + name), ORCH_PUBLISH_ADMIN_TOKEN: ADMIN,
    ORCH_PUBLISH_LISTEN: `127.0.0.1:${port}`, ORCH_PUBLISH_ADMIN_LISTEN: `127.0.0.1:${aport}`, ORCH_PUBLISH_PUBLIC_URL: pub };
  if (withFrame) env.ORCH_PUBLISH_FRAME_URL = frameUrl;
  const srv = spawn(path.join(REPO, 'publish/target/debug/orch-publish'), [], { stdio: 'ignore', env });
  let browser;
  try {
    const local = `http://127.0.0.1:${port}`;
    for (let i = 0; i < 80; i++) { try { if ((await fetch(local + '/health')).ok) break; } catch {} await new Promise((r) => setTimeout(r, 250)); }
    const ws = await (await fetch(`http://127.0.0.1:${aport}/admin/api/workspaces`, {
      method: 'POST', headers: { 'x-orch-admin': ADMIN, 'content-type': 'application/json' },
      body: JSON.stringify({ name: 'Videos', description: 'browser check', tags: ['e2e'], rights: { files: true, apps: false, permanent: false, public: false } }),
    })).json();
    const e = await encrypt(Buffer.from(PAGE), 'video.html', 'text/html');
    const r = await (await fetch(local + '/v1/files', { method: 'POST', body: e.blob,
      headers: { 'x-orch-workspace': ws.id, authorization: 'Bearer ' + ws.token } })).json();
    browser = await headless.launch(chromium, { channel: 'chromium', args: ['--autoplay-policy=no-user-gesture-required'] });
    const page = await (await browser.newContext({ viewport: { width: 1280, height: 900 } })).newPage();
    await page.goto(`${pub}/f/${r.id}#k=${e.key}`);
    await page.waitForTimeout(12000);
    const frame = page.frameLocator('#preview iframe');
    const probe = await frame.locator('#probe').textContent().catch(() => '');
    const yt = page.frames().find((f) => f.url().startsWith('https://www.youtube.com/embed'));
    const t = yt ? await yt.evaluate(() => { const v = document.querySelector('video'); return v ? v.currentTime : -1; }).catch(() => -1) : -1;
    await page.screenshot({ path: path.join(OUT, `video-${name}-1280.png`) });
    const out = { probe, t, src: await page.getAttribute('#preview iframe', 'src'), sandbox: await page.getAttribute('#preview iframe', 'sandbox') };
    // a page without embeds: always the opaque frame on the public address
    const p2 = await encrypt(Buffer.from('<!doctype html><h1>Plain page</h1>'), 'plain.html', 'text/html');
    const r2 = await (await fetch(local + '/v1/files', { method: 'POST', body: p2.blob,
      headers: { 'x-orch-workspace': ws.id, authorization: 'Bearer ' + ws.token } })).json();
    await page.goto(`${pub}/f/${r2.id}#k=${p2.key}`);
    await page.waitForSelector('#preview iframe');
    out.plainSrc = await page.getAttribute('#preview iframe', 'src');
    return out;
  } finally {
    if (browser) await browser.close();
    srv.kill();
    await new Promise((r) => srv.once('exit', r));
  }
}

try {
  const env = { ...process.env, PATH: `/opt/homebrew/opt/rustup/bin:${process.env.PATH}` };
  const b = spawnSync('cargo', ['build', '-j', '4', '-q'], { cwd: path.join(REPO, 'publish'), env, stdio: 'inherit' });
  if (b.status) throw new Error('cargo build failed');

  const before = await run('no-frame-address', false);
  check(before.src === '/_/frame.html', 'without a frame address: the frame stays on the public address');
  check(!before.sandbox.includes('allow-same-origin'), 'without a frame address: opaque frame (no allow-same-origin)');

  const after = await run('frame-address', true);
  console.log('probe:', JSON.stringify(after.probe), 'youtube time:', after.t);
  check(after.src === frameUrl + '/_/frame.html', 'with a frame address: the frame loads from it');
  check(after.sandbox.includes('allow-same-origin'), 'with a frame address: the frame has its own origin');
  check(after.t > 0, 'with a frame address: the embedded YouTube video plays');
  check(/hash:blocked/.test(after.probe), 'page code cannot read the link key');
  check(/doc:blocked/.test(after.probe) && /top:blocked/.test(after.probe), 'page code cannot read the file page or the top window');
  check(!/sw:yes/.test(after.probe), 'page code cannot install a service worker on the frame address');
  check(after.plainSrc === '/_/frame.html', 'a page without embeds stays in the opaque frame');
} catch (e) {
  check(false, 'run: ' + e.message);
} finally {
  console.log('screenshots in ' + OUT);
}
if (fails.length) { console.log(`${fails.length} failed`); process.exit(1); }
console.log('all ok');
