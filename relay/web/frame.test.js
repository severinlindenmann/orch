// The page frame's readers of a published file (frame.js) against the shared vectors: OPF2 in pieces (ORCH-5321) and OPF1.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, 'frame.js'), 'utf8');
const from = src.indexOf('  function b64u('), to = src.indexOf('  function bundle(');
assert.ok(from > 0 && to > from);
const { opf1, opf2, b64u } = new Function(src.slice(from, to) + '\nreturn { opf1, opf2, b64u };')();
const hex = (h) => Uint8Array.from(Buffer.from(h, 'hex'));
const vec = (v) => JSON.parse(fs.readFileSync(path.join(__dirname, `../../contracts/vectors/publish-blob-v${v}.json`), 'utf8'));

for (const [v, open] of [[1, opf1], [2, opf2]]) {
  test(`published files, format ${v}: the good ones open, every bad one is refused`, async () => {
    const all = vec(v);
    for (const n of Object.keys(all).filter((k) => k.startsWith('good'))) {
      const f = await open(hex(all[n].blob_hex), b64u(all[n].key_b64url));
      assert.equal(Buffer.from(f.bytes).toString('utf8'), all[n].content_utf8);
      assert.equal(f.name, JSON.parse(all[n].header_json).name);
    }
    for (const c of all.must_fail) await assert.rejects(async () => open(hex(c.blob_hex), b64u(c.key_b64url)), undefined, c.name);
  });
}
