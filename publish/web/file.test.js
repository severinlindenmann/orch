const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const P = require("./file.js");
const { decryptBlob, FAIL } = P;
const FIRST = require("./pieces.js").FIRST;
const whole = async (ask) => P.loadBlob(ask, await P.firstPart(ask));

const v = JSON.parse(fs.readFileSync(path.join(__dirname, "../../contracts/vectors/publish-blob-v1.json"), "utf8"));
const hex = (h) => Uint8Array.from(Buffer.from(h, "hex"));

test("good vector decrypts to header and content", async () => {
  const r = await decryptBlob(hex(v.good.blob_hex), v.good.key_b64url);
  assert.strictEqual(JSON.stringify(r.header), v.good.header_json);
  assert.strictEqual(Buffer.from(r.content).toString("utf8"), v.good.content_utf8);
});

test("good_with_note vector decrypts and carries the note", async () => {
  const g = v.good_with_note;
  const r = await decryptBlob(hex(g.blob_hex), g.key_b64url);
  assert.strictEqual(JSON.stringify(r.header), g.header_json);
  assert.strictEqual(Buffer.from(r.content).toString("utf8"), g.content_utf8);
  assert.strictEqual(P.cleanNote(r.header), "Here is the file we talked about. — Anna");
});

test("cleanNote: text only, one line, 280 characters, anything else ignored", () => {
  assert.strictEqual(P.cleanNote({}), "");
  assert.strictEqual(P.cleanNote({ note: 5 }), "");
  assert.strictEqual(P.cleanNote({ note: ["x"] }), "");
  assert.strictEqual(P.cleanNote({ note: "  a\n\tb \u0000 c  " }), "a b c");
  assert.strictEqual(P.cleanNote({ note: "x".repeat(400) }).length, 280);
  assert.strictEqual(P.cleanNote({ note: "<img src=x onerror=alert(1)>" }), "<img src=x onerror=alert(1)>"); // shown with textContent, never as HTML
});

test("expiryLabel: a date in the viewer's zone, empty without an expiry", () => {
  assert.strictEqual(P.expiryLabel("2026-11-19T12:00:00Z", "en-GB", "UTC"), "until Thu 19 Nov");
  assert.strictEqual(P.expiryLabel("2026-11-19T23:30:00Z", "en-GB", "Asia/Tokyo"), "until Fri 20 Nov");
  assert.strictEqual(P.expiryLabel(null), "");
  assert.strictEqual(P.expiryLabel("garbage"), "");
});

for (const c of v.must_fail) {
  test("must fail: " + c.name, async () => {
    await assert.rejects(decryptBlob(hex(c.blob_hex), c.key_b64url), { message: FAIL });
  });
}

test("bad magic, short blob and bad key text fail", async () => {
  const good = hex(v.good.blob_hex);
  const bad = good.slice();
  bad[0] = 0x58;
  await assert.rejects(decryptBlob(bad, v.good.key_b64url), { message: FAIL });
  await assert.rejects(decryptBlob(good.slice(0, 20), v.good.key_b64url), { message: FAIL });
  await assert.rejects(decryptBlob(good, "not a key!"), { message: FAIL });
  await assert.rejects(decryptBlob(good, "AAAA"), { message: FAIL });
});

test("flipped ciphertext byte fails the tag", async () => {
  const b = hex(v.good.blob_hex);
  b[20] ^= 1;
  await assert.rejects(decryptBlob(b, v.good.key_b64url), { message: FAIL });
});

// ---- previews ----
const bv = JSON.parse(fs.readFileSync(path.join(__dirname, "../../contracts/vectors/publish-bundle-v1.json"), "utf8"));

test("bundle vector unpacks to its files", () => {
  const b = P.unbundle(hex(bv.good.bundle_hex));
  assert.strictEqual(b.entry, "index.html");
  const got = Object.fromEntries(b.files.map((f) => [f.path, Buffer.from(f.bytes).toString("utf8")]));
  assert.deepStrictEqual(got, Object.fromEntries(bv.good.files.map((f) => [f.path, f.content_utf8])));
});

for (const c of bv.must_fail) {
  test("bundle must fail: " + c.name, () => {
    assert.throws(() => P.unbundle(hex(c.bundle_hex)), { message: P.BROKEN });
  });
}

test("preview kind by name, never by the sender's type alone", () => {
  const k = (n, t) => P.previewKind(n, t || "").kind;
  assert.strictEqual(k("a.PNG"), "image");
  assert.strictEqual(k("logo.svg"), "svg");
  assert.strictEqual(k("r.pdf"), "pdf");
  assert.strictEqual(k("v.mov"), "video");
  assert.strictEqual(k("s.m4a"), "audio");
  assert.strictEqual(k("README.md"), "markdown");
  assert.strictEqual(k("x.csv"), "csv");
  assert.strictEqual(k("x.tsv"), "tsv");
  assert.strictEqual(k("x.json"), "json");
  assert.strictEqual(k("main.py"), "code");
  assert.strictEqual(k("app.ts", "video/mp2t"), "code");
  assert.strictEqual(k(".env.local"), "code");
  assert.strictEqual(k("page.html"), "html");
  assert.strictEqual(k("site", P.BUNDLE_TYPE), "bundle");
  assert.strictEqual(k("report.docx"), "");
  assert.strictEqual(k("a.zip"), "");
  assert.strictEqual(k("evil.exe", "text/html"), "");
});

test("markdown never lets raw HTML or javascript: links through", () => {
  const h = P.renderMarkdown('# Hi <img src=x onerror=alert(1)>\n\n<script>alert(1)</script>\n\n[x](javascript:alert(1)) [ok](https://e.example/a?b="c")\n\n- [x] done\n\n| a | b |\n|---|---|\n| 1 | <b>2</b> |\n\n```py\nprint("<b>")\n```');
  assert.ok(!/<script|<img|<b>|onerror=|javascript:/i.test(h.replace(/&lt;[^&]*&gt;/g, "")), h);
  assert.ok(h.includes("&lt;script&gt;"));
  assert.ok(h.includes('<a href="https://e.example/a?b=&quot;c&quot;" target="_blank" rel="noopener noreferrer nofollow">ok</a>'));
  assert.ok(h.includes("<h1>") && h.includes("<table>") && h.includes("☑") && h.includes('class="tk-s"'));
});

test("highlight escapes and marks tokens", () => {
  const h = P.highlight('def f(x):  # <c>\n    return "a<b" + 42', "py");
  assert.ok(h.includes('<span class="tk-k">def</span>'));
  assert.ok(h.includes('<span class="tk-c"># &lt;c&gt;</span>'));
  assert.ok(h.includes('<span class="tk-s">&quot;a&lt;b&quot;</span>'));
  assert.ok(h.includes('<span class="tk-n">42</span>'));
  assert.strictEqual(P.highlight("<x>", "unknown"), "&lt;x&gt;");
});

test("csv: quotes, newlines in cells, row cap", () => {
  const r = P.parseCsv('a,"b ""q""",c\n1,"two\nlines",3\n4,5,6\n7,8,9\n', ",", 3);
  assert.deepStrictEqual(r.rows, [["a", 'b "q"', "c"], ["1", "two\nlines", "3"], ["4", "5", "6"]]);
  assert.strictEqual(r.more, true);
  assert.deepStrictEqual(P.parseCsv("x\ty", "\t", 10).rows, [["x", "y"]]);
});

test("a table of a Swiss or German Excel: semicolons, tabs and Windows letters make real columns (ORCH-6583)", (t) => {
  // Node 20 reads windows-1252 in one go as latin1 (0x80 stays 0x80, not €); browsers do not. As a stream they are right too.
  const Node = globalThis.TextDecoder;
  t.after(() => { globalThis.TextDecoder = Node; });
  globalThis.TextDecoder = class extends Node {
    decode(bytes, how) { return super.decode(bytes, this.encoding === "windows-1252" ? { ...how, stream: true } : how); }
  };
  assert.strictEqual(P.tableSep("Name;Betrag\r\nAnna;120,50\r\nJürg;95,00\r\n", "csv"), ";");
  assert.strictEqual(P.tableSep("Name;Betrag, CHF\nAnna;120\n", "csv"), ";");
  assert.strictEqual(P.tableSep('"Müller; Söhne",Betrag\n"a;b",3\n', "csv"), ",");
  assert.strictEqual(P.tableSep("Name,Note\nAnna,one; two; three\n", "csv"), ",");
  assert.strictEqual(P.tableSep("Name\tBetrag\nAnna\t120\n", "csv"), "\t");
  assert.strictEqual(P.tableSep("Name, first, last\tCHF\nKeller, Anna, Dr\t5\n", "tsv"), "\t");
  assert.strictEqual(P.tableSep("Name;Betrag\nAnna;120\n", "tsv"), ";");
  assert.strictEqual(P.tableSep("Name", "csv"), ",");
  assert.strictEqual(P.tableSep("", "csv"), ",");
  const windows = Uint8Array.from("J\xfcrg;\x80 95", (c) => c.charCodeAt(0));
  assert.strictEqual(P.textOf(windows), "Jürg;€ 95");
  const utf8 = new TextEncoder().encode("\ufeffJürg");
  assert.strictEqual(P.textOf(utf8), "Jürg");
  assert.strictEqual(P.textOf(new TextEncoder().encode("J\ufffdrg")), "J\ufffdrg"); // spoilt before: not made worse
  assert.strictEqual(P.textOf(new TextEncoder().encode("abcü").subarray(0, 4), true), "abc"); // cut inside the ü
  const mixed = new Uint8Array([...new TextEncoder().encode("Zürich "), 0xfc]);
  assert.strictEqual(P.textOf(mixed), "Zürich \ufffd"); // one broken letter does not spoil the others
  assert.deepStrictEqual(P.numberCols([["a", "b", "c", "d"], ["x", "1'200.50", "12.03.2026", ""], ["y", "95", "1", "7 %"]]), [false, true, false, true]);
});

test("crc32 matches the zip reference value", () => {
  assert.strictEqual(P.crc32(new TextEncoder().encode("123456789")), 0xcbf43926);
});

test("bundle without index.html opens its first page by name", () => {
  const b = P.unbundle(hex(bv.good_no_index.bundle_hex));
  assert.strictEqual(b.entry, bv.good_no_index.entry);
  assert.deepStrictEqual(b.files.map((f) => f.path), bv.good_no_index.files.map((f) => f.path));
});

test("markdown shows https images only, escaped", () => {
  const h = P.renderMarkdown('![chart "q"](https://e.example/c.png) ![x](http://e.example/a.png) ![y](javascript:alert(1))');
  assert.ok(h.includes('<img src="https://e.example/c.png" alt="chart &quot;q&quot;" loading="lazy" referrerpolicy="no-referrer">'), h);
  assert.ok(h.includes("[x]") && h.includes("[y]") && !h.includes("javascript:alert"));
});

test("markdown emphasis never lands inside link attributes", () => {
  const h = P.renderMarkdown("see [my_file_name](https://e.example/a_b_c/*x*) and _this_");
  assert.ok(h.includes('<a href="https://e.example/a_b_c/*x*" target="_blank" rel="noopener noreferrer nofollow">my_file_name</a>'), h);
  assert.ok(h.includes("<em>this</em>"));
});

// Every tag the markdown renderer emits must be one of ours, with attribute values free of quotes and markup.
const SAFE_TAG = /^<\/?(a|div|span|h[1-6]|p|ul|ol|li( class="task")?|blockquote|pre( class="code")?|code|strong|em|del|hr|table|thead|tbody|tr|th|td|div class="table-wrap"|span class="tk-[cskpn]"|a href="(https?:|mailto:)[^"<>]*" target="_blank" rel="noopener noreferrer nofollow"|img src="https:\/\/[^"<>]*" alt="[^"<>]*" loading="lazy" referrerpolicy="no-referrer")>$/;
function assertSafe(h) {
  for (const tag of h.match(/<[^>]*>/g) || []) assert.ok(SAFE_TAG.test(tag), "unexpected tag " + tag + " in " + JSON.stringify(h));
  assert.ok(!/[\u0000\u0001]/.test(h), "placeholder left in " + JSON.stringify(h));
}

test("markdown: forged placeholders and hostile urls/alts cannot break out of attributes", () => {
  const cases = [
    "[a](https://x.example/?q=1) ![\u00010\u0001](https://y.example/i.png)",
    "[a](https://x.example/) ![p](https://y.example/\u00010\u0001\" onerror=alert(1) x=\")",
    "![a\" onerror=\"alert(1)](https://y.example/i.png)",
    "![x](https://y.example/a.png\"onerror=alert(1)//)",
    "`c` [l](https://x.example/\u00000\u0000\") \u00009\u0000 \u00017\u0001",
    "![`q`](https://y.example/`q`.png) [`b`](https://x.example/`b`)",
    "**[x_y](https://x.example/a_b)** _![i*j](https://y.example/k*l.png)_",
    "[![img](https://y.example/i.png)](https://x.example/)",
  ];
  for (const c of cases) {
    const h = P.renderMarkdown(c);
    assertSafe(h); // SAFE_TAG: quotes inside values can only appear escaped, so no attribute can be added
  }
  assert.ok(P.renderMarkdown('![say "hi"](https://y.example/i.png)').includes('alt="say &quot;hi&quot;"'));
});

test("ORCH-4159: a refused link is dropped whole, parentheses included", () => {
  assert.equal(P.renderMarkdown("[click](javascript:alert(1))").replace(/<\/?p>/g, "").trim(), "click");
  const h = P.renderMarkdown("[wiki](https://e.example/Foo_(bar)) and ![y](javascript:alert(1)) done");
  assert.ok(h.includes('href="https://e.example/Foo_(bar)"') && !h.includes(")) ") && h.includes("[y] done"), h);
});

test("ORCH-5204: a big blob comes in pieces, a small one or a server without ranges in one", async () => {
  const data = new Uint8Array(P.PIECE * 2 + 5).map((_, i) => i % 251);
  const asked = [];
  const server = (bytes, ranges = true) => async (from, to) => {
    asked.push(from);
    if (!ranges) return new Response(bytes);
    const part = bytes.slice(from, to + 1);
    return new Response(part, { status: 206, headers: { "content-range": `bytes ${from}-${from + part.length - 1}/${bytes.length}` } });
  };
  assert.ok(Buffer.from(await whole(server(data))).equals(Buffer.from(data)));
  assert.deepEqual(asked.splice(0), [0, FIRST, FIRST + P.PIECE]);
  assert.equal((await whole(server(data.slice(0, 40)))).length, 40);
  assert.equal((await whole(server(data, false))).length, data.length);
  assert.equal(asked.length, 2);
  const gone = await P.firstPart(async () => new Response("", { status: 410 }));
  assert.equal(gone.first, null);
  assert.equal(gone.res.status, 410);
  // replaced or expired half way: an error, never a mix of two files
  const a = server(data), b = server(data.slice(1));
  await assert.rejects(whole((from, to) => (from ? b : a)(from, to)));
  await assert.rejects(whole(async (from, to) => (from ? new Response("", { status: 410 }) : a(from, to))));
});

// ORCH-4248: this was taken out once by an unrelated change (#5179) and no test noticed. The browser scenario P10 checks how it looks.
test("phones: only the header line stays above the file, File info brings the rest back", () => {
  const js = fs.readFileSync(path.join(__dirname, "file.js"), "utf8");
  const css = fs.readFileSync(path.join(__dirname, "style.css"), "utf8");
  assert.match(js, /info\.id = "file-info"/);
  assert.match(js, /classList\.toggle\("info-open"\)/);
  assert.match(js, /actions\.append\(info, dl, copy\)/);
  assert.match(css, /\.pf:not\(\.info-open\) :is\(\.pf-note,\.pf-foot,[^{]*\{display:none\}/);
  assert.match(css, /\.pf\.info-open \.pf-detail\{display:flex/);
});

require("./pieces.test.js"); // the format in pieces and the service worker (ORCH-5321); CI runs this file
