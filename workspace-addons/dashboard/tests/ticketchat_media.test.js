// ORCH-3603 (owner picked draft A on ORCH-3413): a picture in a ticket chat shows in the message, not as a line with a
// file path; other files are a row with name and size. What the phone sent, what you added here and the ticket files
// the helper names; only files of this ticket's own folders.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const DashHelpers = require('../src/orch_dashboard/web/helpers.js');

const TID = 't_flyer0001';
function context(list) {
  const h = (tag, attrs, ...children) => ({tag, attrs, style:{}, dataset:{}, children:children.flat(Infinity).filter(c => c != null)});
  const made = [];
  const fetched = [];
  const c = vm.createContext({h, fragment:(...children) => h('fragment', {}, children),
    array:v => Array.isArray(v) ? v : [], clean:v => String(v || ''), snapshot:false, state:{},
    fileUrl:(tid, kind, n, dl) => '/api/file?t=' + tid + '&k=' + kind + '&n=' + encodeURIComponent(n) + (dl ? '&dl=1' : ''),
    MutationObserver:class {observe(){}}, document:{documentElement:{}, addEventListener(){}}, CSS:{supports:() => false},
    iconEl:() => null, location:{hash:''}, render(){}, setTimeout:() => 0, name:v => String(v || ''), date:v => v, time:() => '',
    fetch:url => { fetched.push(url); return Promise.resolve({ok:true, json:() => Promise.resolve(list)}); },
    window:{addEventListener(){}, DashHelpers, UI:{msgMedia:(items, o) => { made.push({items, o}); return {tag:'media', items}; }}}});
  for (const f of ['chat.js', 'ticketchat.js', 'livepinned.js', 'livechat.js']) vm.runInContext(fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages', f), 'utf8'), c);
  return {c, made, fetched};
}
const LIST = {available:true, files:[{name:'Screenshot 21-09.png', size:348160, mtime:'2026-12-10T08:00:00Z'}, {name:'stand-plan.pdf', size:98304, mtime:''},
  {name:'stand', size:1, mtime:''}, {name:'menu, final.pdf', size:2048, mtime:''}],
  phone:[{name:'photo-1.jpg', size:1887436}, {name:'photo-2.jpg', size:2202010}, {name:'menu.pdf', size:4096}]};
const ticket = {id:TID, updated_at:'2026-12-10T08:00:00Z', history:[]};
async function media(text, who, list = LIST, e = {}) {
  const {c} = context(list);
  c.tcMedia(ticket, {text, ...e}, who);  // the first draw asks for the file list
  await new Promise(r => setImmediate(r));
  const m = c.tcMedia(ticket, {text, ...e}, who);
  return m && JSON.parse(JSON.stringify(m));  // out of the page's own realm, for deepEqual
}
const PHONE = {name:'Your phone', mine:false}, YOU = {name:'You', mine:true}, HELPER = {name:'Your helper', mine:false, helper:true};

test('photos from the phone are pictures in the message, without the file lines', async () => {
  const m = await media(['From iPhone: Here are two photos of the flyer stand.', `Photo: .orch/tickets/${TID}/files/photo-1.jpg`,
    `Photo: .orch/tickets/${TID}/files/photo-2.jpg`, `File: .orch/tickets/${TID}/files/menu.pdf`].join('\n'), PHONE);
  assert.equal(m.text, 'Here are two photos of the flyer stand.');
  assert.deepEqual(m.items.map(x => [x.name, x.picture, x.size]), [['photo-1.jpg', true, 1887436], ['photo-2.jpg', true, 2202010], ['menu.pdf', false, 4096]]);
  assert.match(m.items[0].src, /k=files&n=photo-1\.jpg$/);
  assert.match(m.items[2].href, /k=files&n=menu\.pdf&dl=1$/);
  assert.equal(m.items[2].src, '', 'a file is a row, never loaded as a picture');
});

test('only a photo, with a voice message: no words line, the voice words stay', async () => {
  const m = await media(['From iPhone: Voice message (en): "look at this"', `Photo: .orch/tickets/${TID}/files/photo-1.jpg`].join('\n'), PHONE);
  assert.equal(m.text, '“look at this”');
  assert.equal(m.items.length, 1);
});

test('another ticket\'s folder is never shown; a phone line without files stays text', async () => {
  assert.equal(await media('From iPhone: Photo: .orch/tickets/t_other0001/files/x.jpg', PHONE), null);
  assert.equal(await media('From iPhone: just words', PHONE), null);
});

test('your own line with files added here: the words, then the pictures and file rows', async () => {
  const m = await media('Maybe this one as well\n\nI added 2 files to this ticket: Screenshot 21-09.png, stand-plan.pdf. Read them first.', YOU);
  assert.equal(m.text, 'Maybe this one as well');
  assert.deepEqual(m.items.map(x => [x.name, x.picture, x.size]), [['Screenshot 21-09.png', true, 348160], ['stand-plan.pdf', false, 98304]]);
  assert.match(m.items[0].src, /k=artifacts/);
  const only = await media('I added a file to this ticket: Screenshot 21-09.png. Read it and carry on.', YOU);
  assert.equal(only.text, '');
});

test('a file that is no longer on the ticket is its name only, nothing is loaded', async () => {
  const m = await media('I added a file to this ticket: gone.png. Read it and carry on.', YOU);
  assert.deepEqual([m.items[0].picture, m.items[0].src, m.items[0].href], [false, '', '']);
});

test('the helper names a ticket file: its words name it plainly and the file shows under them once it is known', async () => {
  const text = `Both photos read well. The plan is in the file .orch/tickets/${TID}/artifacts/stand-plan.pdf. See also .orch/tickets/${TID}/artifacts/nothere.md`;
  const m = await media(text, HELPER);
  assert.equal(m.text, 'Both photos read well. The plan is in the file stand-plan.pdf. See also .orch/tickets/' + TID + '/artifacts/nothere.md', 'a shown file is named plainly');
  assert.deepEqual(m.items.map(x => x.name), ['stand-plan.pdf']);
  assert.equal(await media('No files here.', HELPER), null);
});

test('the line draws the words and the kit\'s media part; the click is one handler for the whole page', async () => {
  const {c, made} = context(LIST);
  const item = {kind:'line', key:'h-1', at:'2026-12-10T08:00:00Z', e:{by:'agent:relay from ph_iphone0001', via:'phone', at:'2026-12-10T08:00:00Z', text:`From iPhone: hi\nPhoto: .orch/tickets/${TID}/files/photo-1.jpg`}};
  const draw = () => c.liveLineRow({w:'y', who:'Your phone', at:item.at, e:item.e, media:c.tcMedia(ticket, item.e, c.tcWho(item.e))}, TID, '08:00');  // ORCH-4701: one chat, drawn by the Live engine
  draw();
  await new Promise(r => setImmediate(r));
  draw();
  const last = made[made.length - 1];
  assert.equal(last.o.scope, true, 'a page that repaints in place opens pictures through its own click handler');
  assert.equal(last.items[0].name, 'photo-1.jpg');
});

test('a shared copy shows the text as it was (no file reads)', async () => {
  const {c, fetched} = context(LIST);
  c.snapshot = true;
  vm.runInContext('snapshot = true', c);
  assert.equal(c.tcMedia(ticket, {text:`From iPhone: Photo: .orch/tickets/${TID}/files/photo-1.jpg`}, PHONE), null);
  assert.equal(fetched.length, 0);
});

test('a helper names a file with a space or in bold; "stand" is not "stand-plan.pdf"', async () => {
  const m = await media(`See **.orch/tickets/${TID}/artifacts/Screenshot 21-09.png** and .orch/tickets/${TID}/artifacts/stand-plan.pdf`, HELPER);
  assert.deepEqual(m.items.map(x => x.name), ['Screenshot 21-09.png', 'stand-plan.pdf']);
});

test('a name with a comma in your own line is one file', async () => {
  const m = await media('I added 2 files to this ticket: menu, final.pdf, stand-plan.pdf. Read them first.', YOU);
  assert.deepEqual(m.items.map(x => [x.name, x.size]), [['menu, final.pdf', 2048], ['stand-plan.pdf', 98304]]);
});

test('when orch cannot list the files, a file added here is still shown (nothing counts as gone)', async () => {
  const m = await media('I added a file to this ticket: Screenshot 21-09.png. Read it first.', YOU, {available:false, files:[], phone:[]});
  assert.equal(m.items[0].picture, true);
  assert.match(m.items[0].src, /Screenshot/);
});

test('a chat line that names no file never reads the file list', async () => {
  const {c, fetched} = context(LIST);
  assert.equal(c.tcMedia(ticket, {text:'All done, nothing to add.'}, HELPER), null);
  assert.equal(c.tcMedia(ticket, {text:'Thanks'}, YOU), null);
  assert.equal(fetched.length, 0);
});

test('ORCH-6929: a file you shared with the group is the file itself in your own chat, to open like any other', async () => {
  const m = await media('Group file: stand-plan.pdf', YOU);
  assert.equal(m.text, '');
  assert.deepEqual(m.items.map(x => [x.name, x.size]), [['stand-plan.pdf', 98304]]);
  assert.match(m.items[0].href, /k=artifacts&n=stand-plan\.pdf&dl=1$/);
  const pic = await media('Group file: Screenshot 21-09.png', YOU);
  assert.equal(pic.items[0].picture, true);
  const titled = await media('Group file: The menu (new) (menu, final.pdf)', HELPER);
  assert.deepEqual([titled.text, titled.items[0].name], ['The menu (new)', 'menu, final.pdf']);
  const gone = await media('Group file: tool.exe', YOU);  // not on the ticket: its name, nothing to click
  assert.deepEqual([gone.items[0].name, gone.items[0].href], ['tool.exe', '']);
});

test('ORCH-6929: a group with tasks shows the shared file the same way', async () => {
  const {c, made} = context(LIST), e = {in_chat:true, by:'human:you', at:'2026-12-10T08:01:00Z', text:'Group file: stand-plan.pdf'};
  const t = {...ticket, history:[e]};
  c.ticketOf = () => t;
  const g = c.chatHostedGroup({id:'grp_' + TID, ticket:TID, members:[{ws:'ws_a', name:'Studio', host:true}], tasks:[]});
  const draw = () => JSON.stringify(c.chatMessage(g.messages[0], null, g, 0, false, 0));
  draw();
  await new Promise(r => setImmediate(r));
  assert.doesNotMatch(draw(), /Group file/);
  assert.equal(made.at(-1).items[0].name, 'stand-plan.pdf');
});

test('ORCH-6929: words that only look like it stay words: typed by you, or from another workspace', async () => {
  assert.equal(await media('Group: Group file: stand-plan.pdf', YOU), null);
  assert.equal(await media('Group file: stand-plan.pdf', {name:'Kitchen helper', mine:false, helper:true, member:{ws:'ws_a'}}), null);
});

test('Chat info lists the chat\'s pictures and files', async () => {
  const {c} = context(LIST);
  const t = {...ticket, history:[
    {in_chat:true, by:'agent:relay from ph_iphone0001', via:'phone', at:'2026-12-10T08:00:00Z', text:`From iPhone: hi\nPhoto: .orch/tickets/${TID}/files/photo-1.jpg\nFile: .orch/tickets/${TID}/files/menu.pdf`},
    {in_chat:true, by:'human:you', at:'2026-12-10T08:01:00Z', text:'I added a file to this ticket: Screenshot 21-09.png. Read it first.'}]};
  c.tcChatMedia(t);
  await new Promise(r => setImmediate(r));
  const all = JSON.parse(JSON.stringify(c.tcChatMedia(t)));
  assert.deepEqual(all.map(x => [x.name, x.picture]), [['photo-1.jpg', true], ['menu.pdf', false], ['Screenshot 21-09.png', true]]);
});

test('ORCH-5078: Chat info opens an http link in a new tab; a page of the workspace\'s own computer is words, not a link', () => {
  const {c} = context(LIST);
  c.resultsItems = () => [
    {type:'link', key:'a', name:'preview.example.com', meta:'preview.example.com', href:'http://preview.example.com/'},
    {type:'link', key:'b', name:'127.0.0.1:8765/draft', meta:'Runs on the workspace\'s computer', plain:true}];
  vm.runInContext("chatUi.infoTab = 'links'", c);
  const rows = [], walk = n => { if (!n || typeof n !== 'object') return; if (n.attrs?.className === 'info-row') rows.push(n); (n.children || []).forEach(walk); };
  walk(c.tcSharedBlock(ticket));
  assert.deepEqual(rows.map(r => [r.tag, r.attrs.href, r.attrs.target]), [['a', 'http://preview.example.com/', '_blank'], ['div', null, null]]);
});
