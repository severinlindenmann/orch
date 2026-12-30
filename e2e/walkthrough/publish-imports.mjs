// Local only: imports between the scripts of a shared page (ORCH-6611, docs/publish.md "Previews"), in Chrome's and
// Safari's engine. Shows folders in publish/web/frame.js with the real content rules of publish/src/web.rs, once
// closed (opaque origin) and once on a frame address of its own; no server is built and nothing outside is asked.
// Usage: node publish-imports.mjs [--engines chromium,webkit] [--frame <another frame.js>] [--only <word of a case>]   (about 20 s)
import * as playwright from 'playwright';
import headless from '../headless.cjs'; // the keychain options (ORCH-615)
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const option = (name, or) => { const i = process.argv.indexOf('--' + name); return i < 0 ? or : process.argv[i + 1]; };
const read = (p) => fs.readFileSync(path.join(REPO, p), 'utf8');
const FRAME_JS = fs.readFileSync(option('frame', path.join(REPO, 'publish/web/frame.js')), 'utf8');
const RULES = read('publish/src/web.rs');
const CLOSED = /pub const FRAME_CSP: &str = "([^"]+)";/.exec(RULES)[1];
const OWN = /"(default-src 'none'; [^"]*allow-same-origin[^"]*)"/.exec(RULES)[1];
const TAG = '<script src="/_/frame.js"></script>';
const HTML = read('publish/web/frame.html');
if (!HTML.includes(TAG)) throw new Error('frame.html changed');

// say() adds a line; every page starts with it
const SAY = '<p id="out"></p><script>function say(t){document.getElementById("out").textContent+=t+"|"}addEventListener("unhandledrejection",e=>say("refused"));addEventListener("error",e=>say("refused"),true)</script>';
const tried = (name, code) => `try{await ${code};say("${name} OPEN")}catch(e){say("${name} refused")}`;
const many = (n, f) => Object.fromEntries(Array.from({ length: n }, (_, i) => f(i)));
const OUTSIDE = 'https://outside.test/x.js';

// name: {files, entry, want: the lines in the page, click: links to press one after the other, asked: outside addresses}
const CASES = {
  'the page of the report: two levels, import() on a click, an import map': {
    files: {
      'index.html': SAY + '<script type="importmap">{"imports":{"chart":"./vendor/chart.js","kit/":"./vendor/kit/","far":"' + OUTSIDE + '"}}</script><script type="module" src="js/app.js"></script><button id="go">Go</button>',
      'js/app.js': 'import { total } from "./lib/sum.js";\nimport chart from "chart";\nimport { b } from "kit/button.js";\nimport d from "../data/d.json" with { type: "json" };\nsay([total(2, 3), chart, b, d.n].join());\ndocument.getElementById("go").onclick = async () => { const n = "late"; say((await import(`./${n}.mjs`)).late); say((await import("far")).default) };',
      'js/lib/sum.js': 'export { add as total } from "../../util/add.js?v=1";', 'util/add.js': 'export const add = (a, b) => a + b;',
      'js/late.mjs': 'import { add } from "/util/add.js"; export const late = "late " + add(1, 1);',
      'vendor/chart.js': 'export default "chart";', 'vendor/kit/button.js': 'export const b = "button";', 'data/d.json': '{"n":7}',
    },
    click: ['#go'], want: '5,chart,button,7|late 2|outside|', asked: [OUTSIDE],
  },
  'a script in the page, a subfolder, unusual names, a plain script with import()': {
    entry: 'web/seite.html',
    files: {
      'web/seite.html': SAY + '<script type="module">import {a} from "../gemeinsam/Grösse%20neu.js"; import {q} from "./q</x>.js"; say(a+q)</script><script src="alt.js" integrity="sha384-AAAA"></script>',
      'gemeinsam/Grösse neu.js': 'export const a = "umlaut ";', 'web/q</x>.js': 'export const q = "tag";', 'web/alt.js': 'setTimeout(() => import("./q</x>.js").then((m) => say("plain " + m.q)), 300)',
    },
    want: /umlaut tag\|plain tag\|$/,
  },
  'files that import each other in a circle': {
    files: {
      'index.html': SAY + '<script type="module" src="a.js"></script>',
      'a.js': 'import { b } from "./b.js"; import * as me from "./a.js"; export const a = () => "a"; say(b() + (me.a === a))',
      'b.js': 'import { a } from "./a.js"; export const b = () => "b" + a();',
    }, want: 'batrue|',
  },
  'a link to another page and back runs the scripts again': {
    files: {
      'index.html': SAY + '<a id="two" href="two.html">Two</a><script type="module" src="app.js"></script>',
      'two.html': SAY + '<a id="one" href="index.html">One</a><script type="module" src="app.js"></script>',
      'app.js': 'import { n } from "./n.js"; say(n + document.links[0].id)', 'n.js': 'export const n = "to ";',
    }, click: ['#two', '#one'], want: 'to two|',
  },
  'an import map of its own on each page, and the more exact key counts': {
    files: {
      'index.html': SAY + '<script type="importmap">{"imports":{"chart":"./chart.js","own":"./a.js","kit/b.js":"./custom.js","kit/":"./kit/"}}</script><a id="two" href="s/two.html">Two</a><script type="module">import own from "own"; import b from "kit/b.js"; say(own + b)</script>',
      's/two.html': SAY + '<script type="importmap">{"imports":{"chart":"../chart.js","own":"./a.js"}}</script><script type="module">import c from "chart"; import own from "own"; say(c + own + (await import("own")).default)</script>',
      'a.js': 'export default "first "', 's/a.js': 'export default "second "', 'chart.js': 'export default "chart "', 'custom.js': 'export default "custom"', 'kit/b.js': 'export default "stock"',
    }, click: ['#two'], want: 'chart second second |',
  },
  'import() in a function of the page that runs in a worker': {
    files: {
      'index.html': SAY + `<script>function w(){import("data:text/javascript,export default 1").then(()=>postMessage("worker ran"),(e)=>postMessage(e.name))}const x=new Worker(URL.createObjectURL(new Blob(["("+w+")()"])));x.onmessage=(e)=>say(e.data);x.onerror=()=>say("worker broke")</script>`,
    }, want: /^(worker ran|TypeError)\|$/,
  },
  'hostile: files that are not there and other addresses': {
    files: {
      'index.html': SAY + '<script type="module" src="gone.js"></script><script type="module" src="up.js"></script><script type="module" src="server.js"></script><script type="module" src="try.js"></script>',
      'gone.js': 'import "./secret-name.js"; say("OPEN")', 'up.js': 'import "../../../etc/passwd.js"; say("OPEN")', 'server.js': 'import "/_/frame.js"; say("OPEN")',
      'try.js': [['gone', 'import("./gone2.js")'], ['up', 'import("../../health")'], ['server', 'import("/f/abc/blob")'], ['address', 'import("__PUB__/health")'], ['slashes', 'import("//" + "__HOST__/health")'],
        ['name', 'import("orch:/1/none.js")'], ['disk', 'import("file:///etc/hosts")'], ['bare', 'import("try.js")'], ['proto', 'import("./__proto__")'], ['coded', 'import("./%2e%2e/%2e%2e/health")'],
        ['helper', 'import(__orchImport("", "/../../health"))']].map(([n, c]) => tried(n, c)).join('\n') + '\nsay("end")',
    },
    want: /^(refused\|){3}(\w+ refused\|){11}end\|$/,
  },
  'hostile: an outside address in an import is neither changed nor newly allowed': {
    files: { 'index.html': SAY + '<script type="module" src="a.js"></script>', 'a.js': `import x from "${OUTSIDE}"; say(x); try { await import("http://outside.test/y.js"); say("OPEN") } catch (e) { say("http refused") }` },
    want: 'outside|http refused|', asked: [OUTSIDE], before: true,
  },
  'hostile: import maps to the server, broken ones, and names of the language': {
    files: {
      'index.html': SAY + '<script type="importmap">{"imports":{"srv":"__PUB__/health","up":"../../health","n":null,"num":5,"__proto__":"./b.js","t":"./</scr.js"}}</script><script type="importmap">{broken</script><script type="importmap">[1]</script><script type="module" src="a.js"></script>',
      'a.js': 'import {b} from "./b.js"; import p from "__proto__"; say(b + p);' + ['srv', 'n', 'num'].map((n) => tried(n, `import("${n}")`)).join('\n'), 'b.js': 'export const b = "b"; export default "p"',
    }, want: 'bp|srv refused|n refused|num refused|',
  },
  'hostile: 1500 files in a row and in a circle, each also importing itself': {
    files: { 'index.html': SAY + '<script type="module" src="f0.js"></script>', ...many(1500, (i) => [`f${i}.js`, `import "./f${i}.js"; import "./f${(i + 1) % 1500}.js";` + (i ? '' : 'say("done")')]) },
    want: 'done|',
  },
  'hostile: the page still cannot read what holds it': {
    files: { 'index.html': SAY + '<script type="module" src="a.js"></script>', 'a.js': 'import "./b.js"; try { say("OPEN " + parent.location.href) } catch (e) { say("closed") }', 'b.js': '' },
    want: 'closed|',
  },
};

const asked = []; // what the frame asks from the server besides itself
const server = http.createServer((q, r) => {
  const send = (type, body, csp) => { r.writeHead(200, { 'content-type': type + '; charset=utf-8', 'referrer-policy': 'no-referrer', ...(csp ? { 'content-security-policy': csp } : {}) }); r.end(body); };
  const own = q.headers.host.startsWith('localhost');
  const home = `http://127.0.0.1:${server.address().port}`;
  if (q.url === '/host') return send('text/html', '<!doctype html><body></body>');
  if (q.url === '/_/frame.html') return own
    ? send('text/html', HTML.replace(TAG, () => '<script>' + FRAME_JS.replace('__PARENT_ORIGIN__', home) + '</script>'), OWN.replace('{public_origin}', home))
    : send('text/html', HTML, CLOSED);
  if (q.url === '/_/frame.js' && !own && q.headers['sec-fetch-mode'] !== 'cors' && !q.headers.origin) return send('text/javascript', FRAME_JS.replace('__PARENT_ORIGIN__', ''));
  if (q.url !== '/favicon.ico') asked.push(q.url);
  r.writeHead(200, { 'content-type': 'text/javascript' }); // like the real one: nothing here is for other origins
  r.end('export default "server"');
});
await new Promise((ok) => server.listen(0, ok));
const port = server.address().port;
const pub = `http://127.0.0.1:${port}`;

async function run(browser, own, name) {
  const start = Date.now();
  const c = CASES[name];
  const context = await browser.newContext();
  const outside = [];
  await context.route('**://outside.test/**', (r) => { outside.push(r.request().url()); return r.fulfill({ contentType: 'text/javascript', headers: { 'access-control-allow-origin': '*' }, body: 'export default "outside"' }); });
  const page = await context.newPage();
  await page.goto(pub + '/host');
  const files = Object.entries(c.files).map(([p, t]) => [p, t.replaceAll('__PUB__', pub).replaceAll('__HOST__', '127.0.0.1:' + port)]);
  await page.evaluate(({ files, entry, src, own }) => {
    const f = document.createElement('iframe');
    f.setAttribute('sandbox', 'allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals' + (own ? ' allow-same-origin' : ''));
    addEventListener('message', (e) => {
      if (e.source === f.contentWindow && e.data.orchFrame === 'ready') f.contentWindow.postMessage({ entry, files: files.map(([path, t]) => ({ path, bytes: new TextEncoder().encode(t) })) }, '*');
    });
    f.src = src;
    document.body.append(f);
  }, { files, entry: c.entry || 'index.html', src: (own ? `http://localhost:${port}` : '') + '/_/frame.html', own });
  const frame = page.frameLocator('iframe');
  const good = (t) => (typeof c.want === 'string' ? t === c.want : c.want.test(t));
  const first = (t) => t.includes('|');
  const until = async (ok) => {
    let t = '';
    for (const end = Date.now() + 15000; Date.now() < end; await page.waitForTimeout(50)) {
      t = await frame.locator('#out').textContent({ timeout: 1000 }).catch(() => '');
      if (ok(t)) break;
    }
    return t;
  };
  for (const sel of c.click || []) { await until(first); await frame.locator(sel).click({ timeout: 3000 }).catch(() => {}); }
  const got = await until(good);
  await page.waitForTimeout(150); // nothing comes after
  const now = await frame.locator('#out').textContent({ timeout: 1000 }).catch(() => '');
  const ms = Date.now() - start;
  await context.close();
  const sent = [...new Set(outside)].join();
  return { ms, ok: good(now) && sent === (c.asked || []).join(), said: `${got === now ? now : got + ' then ' + now}${sent ? ' asked ' + sent : ''}` };
}

let failed = 0;
try {
  await Promise.all(option('engines', 'chromium,webkit').split(',').map(async (engine) => {
    const browser = await headless.launch(playwright[engine], {});
    try {
      for (const own of [false, true]) {
        const names = Object.keys(CASES).filter((n) => n.includes(option('only', '')));
        const results = await Promise.all(names.map((n) => run(browser, own, n).catch((e) => ({ ok: false, said: String(e) }))));
        results.forEach((r, i) => { if (!r.ok) failed++; console.log(`${r.ok ? 'ok  ' : 'FAIL'} ${engine}${own ? ', own address' : ''}: ${names[i]} (${r.ms} ms)${r.ok ? '' : '\n       said: ' + r.said.slice(0, 600)}`); });
      }
    } finally { await browser.close(); }
  }));
  // /health: the hostile pages write the whole address themselves (refused; nothing new). Never a name from the folder.
  const names = [...new Set(asked)].filter((u) => u !== '/health');
  if (names.length) failed++;
  console.log(`${names.length ? 'FAIL' : 'ok  '} no name of a file of the folder was asked from the server ${names.join(' ')}`);
} finally { server.close(); server.closeAllConnections(); }
console.log(failed ? `${failed} FAILED` : 'ALL OK');
process.exitCode = failed ? 1 : 0;
