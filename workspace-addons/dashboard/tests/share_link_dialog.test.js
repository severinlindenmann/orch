const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const web = path.join(__dirname, '../src/orch_dashboard/web/pages/');
const settings = fs.readFileSync(path.join(web, 'settings.js'), 'utf8');
const ticket = fs.readFileSync(path.join(web, 'ticket.js'), 'utf8');
const viewer = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/fileviewer.js'), 'utf8');
const dialog = () => { const i = settings.indexOf('function shareDialog'); return settings.slice(i, settings.indexOf('async function sharedLinkAction', i)); };

// e2e 15 Nov (item 36): the dialog stays open on success, shows the link, copies it and says "Copied"
test('Share a file keeps the dialog open, shows the link and copies it', () => {
  const body = dialog();
  const ok = body.indexOf('if (!out.ok)'), copy = body.indexOf('window.UI.copyText(row.link)');
  assert.ok(ok > 0 && copy > ok, 'the link is copied after a successful share');
  assert.match(body, /'Copied'/);
  assert.match(body, /h\('input', \{className:'input', type:'text', readOnly:true, value:row\.link/);
  assert.match(body, /button\('Copy'/);
  assert.ok(body.indexOf('window.orch.close(d)') > body.indexOf('if (!row)') , 'it only closes by itself when no link is known');
});

// "Share by link…" in the file viewer: same flow for a ticket file, only when sharing is on
test('the viewer shows "Share by link…" only when the caller can share, and it opens the same dialog', () => {
  assert.match(viewer, /typeof opts\.share === 'function'[^\n]*'Share by link…'/);
  assert.match(ticket, /addons\(\)\.some\(a => a\.active !== false && isPublish\(a\.name\)\) \? f => shareDialog\(\{name:/);
  assert.match(ticket, /FileViewer\.open\(\{files, index, context:[^\n]*share\}\)/);
  assert.match(dialog(), /function shareDialog\(start = null\)/);
  assert.match(dialog(), /act\('link\.share'/);
});

// ORCH-5077: any size the sharing server takes, how long, and a note
const from = name => { const i = settings.indexOf(name); return settings.slice(i, settings.indexOf('\n}\n', i) + 2); };
const uploader = act => new Function('act', 'SHARE_PIECE', from('async function shareUpload') + 'return shareUpload;')(act, 4);
test('a file goes out in pieces that make up the whole file', async () => {
  const sent = [], seen = [];
  const up = await uploader(async (op, a) => { sent.push([op, a]); return {ok:true}; })(new File(['0123456789'], 'a.txt'), () => true, n => seen.push(n));
  assert.equal(up.ok, true);
  assert.deepEqual(sent.map(([op, a]) => [op, a.at, a.size, atob(a.data), a.upload === up.upload]),
    [['link.upload', 0, 10, '0123', true], ['link.upload', 4, 10, '4567', true], ['link.upload', 8, 10, '89', true]]);
  assert.match(up.upload, /^[0-9a-f]{32}$/);
  assert.deepEqual(seen, [40, 80, 100]);
});
test('a refused piece or a closed window stops and removes what was sent; an empty file sends nothing', async () => {
  let sent = [];
  const file = new File(['0123456789'], 'a.txt');
  const no = await uploader(async (op, a) => { sent.push(a); return a.drop ? {ok:true} : {ok:false, text:'too big'}; })(file, () => true, () => {});
  assert.deepEqual([no.ok, no.text, sent.length, sent[1].drop], [false, 'too big', 2, true]);
  sent = []; let open = true;
  await uploader(async (op, a) => { sent.push(a); open = false; return {ok:true}; })(file, () => open, () => {});
  assert.deepEqual(sent.map(a => !!a.drop), [false, true]);
  sent = [];
  const empty = await uploader(async (op, a) => { sent.push(a); return {ok:true}; })(new File([], 'a.txt'), () => true, () => {});
  assert.equal(empty.ok, false); assert.equal(sent.length, 0);
});
test('Keep it has the same three choices in the dialog and behind Extend, and the note goes with the file', () => {
  assert.match(settings, /const KEEP_DAYS = \[7, 30, 90\];/);
  assert.match(dialog(), /const keep = keepSelect\(\)/);
  assert.match(from('function extendDialog'), /keepSelect\(' from today'/);
  assert.match(dialog(), /upload:up\.upload, days, note:words\.value\.trim\(\)/);
  assert.doesNotMatch(settings, /over 3 MB/);
});

// ORCH-5075: nothing is left to cancel once the link is there, and the app settings say their words like the rest
test('after the link is made the bottom button says Close', () => {
  const body = dialog(), close = body.indexOf("actions.firstChild.textContent = 'Close'");
  assert.ok(close > body.indexOf('if (!row)'), 'only after a successful share');
});
test('app settings keep the date as it is written above and say link, not key', () => {
  const i = settings.indexOf('function appSettings'), body = settings.slice(i, settings.indexOf('const changes', i));
  assert.doesNotMatch(body, /ends\.toLowerCase\(\)|without a key/);
  assert.match(body, /'Opens without the private link'/);
  assert.match(body, /'As now \(ends ' \+ until \+ '\)'/);
  assert.match(body, /'Ends ' \+ until/);
});
