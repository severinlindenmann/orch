// Make the demo video: FFMPEG=<path> node brand/launch/video.cjs <wide|tall> <out folder> [at,at,... = still pictures only]
// Draws 30 frames a second from video.html (a frame that did not change is sent again, not drawn again).
const path = require('path'), fs = require('fs'), { spawn } = require('child_process'), { pathToFileURL } = require('url');
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright');
const { launch } = require('../../e2e/headless.cjs');
const [, , cut, dir, stills] = process.argv, FPS = 30, PARTS = 3;
(async () => {
  const out = path.resolve(dir), name = `orch-demo-${cut}`; fs.mkdirSync(out, { recursive: true });
  const b = await launch(chromium, { headless: true });
  const open = async () => { const p = await b.newPage(); await p.goto(pathToFileURL(path.join(__dirname, 'video.html')).href + `?cut=${cut}`);
    const [width, height] = await p.evaluate(() => window.SIZE); await p.setViewportSize({ width, height }); await p.evaluate(() => window.READY); return p; };
  const p0 = await open(), [length, caps] = await p0.evaluate(() => [window.LENGTH, window.CAPTIONS]);
  if (stills) { for (const s of stills.split(',')) { await p0.evaluate(x => window.seek(x), +s); await p0.screenshot({ path: path.join(out, `still-${cut}-${s}.png`) }); } await b.close(); return; }
  const stamp = s => new Date(s * 1000).toISOString().slice(11, 23).replace('.', ',');
  fs.writeFileSync(path.join(out, `${name}.srt`), caps.map(([a, z, t], i) => `${i + 1}\n${stamp(a)} --> ${stamp(z)}\n${t}\n`).join('\n'));
  const frames = Math.round(length * FPS), run = args => new Promise((ok, no) => { const f = spawn(process.env.FFMPEG || 'ffmpeg', ['-v', 'error', '-y', ...args], { stdio: ['pipe', 'inherit', 'inherit'] }); f.on('close', c => c ? no(new Error('ffmpeg ' + c)) : ok()); run.in = f.stdin; });
  // parts side by side, then joined without a new encode
  await Promise.all([...Array(PARTS).keys()].map(async n => {
    const p = await open(), done = run(['-f', 'image2pipe', '-c:v', 'mjpeg', '-r', String(FPS), '-i', '-', '-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-threads', '2', '-vf', 'scale=out_color_matrix=bt709:out_range=tv', '-pix_fmt', 'yuv420p', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', path.join(out, `${name}.${n}.mp4`)]), pipe = run.in;
    let shot; for (let i = Math.floor(frames * n / PARTS); i < Math.floor(frames * (n + 1) / PARTS); i++) {
      if (await p.evaluate(x => window.seek(x), i / FPS) || !shot) shot = await p.screenshot({ type: 'jpeg', quality: 96 });
      if (!pipe.write(shot)) await new Promise(r => pipe.once('drain', r)); }
    pipe.end(); await done; }));
  const list = path.join(out, `${name}.txt`); fs.writeFileSync(list, [...Array(PARTS).keys()].map(n => `file '${name}.${n}.mp4'`).join('\n'));
  const join = run(['-f', 'concat', '-safe', '0', '-i', list, '-c', 'copy', '-movflags', '+faststart', path.join(out, `${name}.mp4`)]); run.in.end(); await join;
  for (let n = 0; n < PARTS; n++) fs.unlinkSync(path.join(out, `${name}.${n}.mp4`)); fs.unlinkSync(list);
  await b.close(); console.log(`${name}.mp4: ${length} s, ${frames} frames`);
})().catch(e => { console.error(e); process.exit(1); });
