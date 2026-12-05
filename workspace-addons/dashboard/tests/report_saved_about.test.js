// ORCH-89: the finished "Report a problem" view says Saved with the full reference first, and Settings' About row
// (Style guide) sits in About & updates, not in General.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = name => fs.readFileSync(path.join(WEB, name), 'utf8');
const between = (src, from, to) => src.slice(src.indexOf(from), src.indexOf(to, src.indexOf(from)));

test('the finished report view starts with Saved and the whole reference, ticket id included', () => {
  const app = read('app.js');
  const ctx = {};
  vm.createContext(ctx);
  // app.js's own clean() strips ticket ids: the Saved line must not run the ref through it
  vm.runInContext(app.slice(app.indexOf('const cleanIds ='), app.indexOf('\n', app.indexOf('const clean ='))).replace(/const /g, 'var ') + ';var showWs=v=>String(v||"");var TAG_HEAD=/^$/;var TAG_TAIL=/^$/;', ctx);
  assert.notEqual(ctx.clean('r-1116-1748-t_8k1847'), 'r-1116-1748-t_8k1847');
  const ready = between(read('pages/report.js'), 'function reportReady', '\n}\n');
  const saved = ready.split('\n').find(l => l.includes("'data-key':'report-saved'"));
  assert.ok(saved && saved.includes('Saved in this workspace as') && saved.includes('String(result.ref'), saved);
  assert.ok(!/clean\(result\.ref\)/.test(saved));
  assert.ok(/body\.replaceChildren\(\.\.\.\[saved,/.test(ready), 'the Saved line comes first');
});

test("Settings' Style guide row is in About & updates, not in General", () => {
  const settings = read('pages/settings.js');
  const about = between(settings, 'function aboutPanel()', '\n}\n');
  const general = between(settings, "panel('general',", "panel('agent',");
  assert.ok(about.includes("'data-key':'settings-style-guide'"));
  assert.ok(!general.includes('settings-style-guide') && !general.includes("'About'"));
});

test('the report keeps the page as it was when the dialog opened, with the window size (ORCH-1117)', () => {
  const report = read('pages/report.js');
  const open = between(report, 'function reportOpen()', '\n}\n');
  const shot = open.indexOf('const seen = reportPageSnapshot()');
  assert.ok(shot > 0 && shot < open.indexOf("dialog('Report a problem'"), 'the page is taken before the dialog opens');
  assert.match(open, /page:picture\.checked && content\.checked \? seen : undefined/);
  assert.equal(open.match(/reportPageSnapshot\(\)/g).length, 1, 'no second, later snapshot at Create');
  const snap = between(report, 'function reportPageSnapshot()', '\n}\n');
  assert.match(snap, /window\.innerWidth \+ 'x' \+ window\.innerHeight/);
});

test('O-03: connected sharing starts ticked, one untick saves locally, and no relay never shares', async () => {
  for (const [connected, untick] of [[true, false], [true, true], [false, false]]) {
    const nodes = new Map(); let submit, payload;
    const h = (tag, attrs = {}, ...children) => {
      const n = {tag, ...attrs, value:'', children:children.flat().filter(Boolean), style:{setProperty(){}},
        addEventListener(){}, focus(){}, append(...c){this.children.push(...c);}, replaceChildren(...c){this.children=c;}, querySelectorAll(){return [];}};
      Object.defineProperty(n, 'firstChild', {get(){return this.children[0];}});
      if (attrs['data-key']) nodes.set(attrs['data-key'], n);
      return n;
    };
    const ctx = {h, snapshot:false, state:{settings:{addons:connected ? [{name:'relay',active:true,detail:{connected:true,address:'https://relay.example.test'}}] : []}},
      array:x=>x||[], clean:String, route:()=>({kind:'home'}),
      dialog:()=>({d:h('dialog'),actions:h('div')}), button:(label, cls, fn)=>{if(label==='Create report')submit=fn;return h('button');},
      window:{orch:{open(){}}}, fetch:async(url, opts)=>{payload=JSON.parse(opts.body);return {ok:true,json:async()=>({ref:'demo'})};}};
    vm.createContext(ctx);
    vm.runInContext(read('pages/report.js') + '\nreportPageSnapshot=()=>"demo page"; reportFiles=()=>({nodes:[],count:()=>0}); reportOpen();', ctx);
    assert.equal(nodes.get('report-share').checked, connected);
    // the line under the box says what goes along, and only when there is a box (no relay: no relay words)
    assert.equal(/The admin and the workspaces they choose can read a sent report/.test(nodes.get('report-hint').textContent || ''), connected);
    assert.equal(/relay/.test(JSON.stringify(nodes.get('report-intro').children)), connected);
    if (untick) nodes.get('report-share').checked = false;
    await submit();
    assert.equal(payload.share === true, connected && !untick);
    assert.equal(payload.content, true);
    assert.equal(payload.page, 'demo page');
  }
});

test("ORCH-3013: the dialog always warns about pictures, and one is sent only with the person's tick", async () => {
  // [relay connected, a picture added, the person ticks "I checked"] -> `looked` goes to the server
  for (const [connected, picture, tick] of [[true, true, true], [true, true, false], [true, false, false], [false, true, false]]) {
    const nodes = new Map(); let submit, payload;
    const h = (tag, attrs = {}, ...children) => {
      const on = {};
      const n = {tag, checked:false, ...attrs, value:'', children:children.flat().filter(Boolean), style:{setProperty(){}}, isConnected:true,
        addEventListener(name, fn){on[name] = fn;}, fire(name, event = {}){on[name]?.(event);}, focus(){}, append(...c){this.children.push(...c);},
        replaceChildren(...c){this.children=c;}, querySelectorAll(){return [];}};
      Object.defineProperty(n, 'firstChild', {get(){return this.children[0];}});
      if (attrs['data-key']) nodes.set(attrs['data-key'], n);
      return n;
    };
    const d = h('dialog');
    const ctx = {h, snapshot:false, state:{settings:{addons:connected ? [{name:'relay',active:true,detail:{connected:true,address:'https://relay.example.test'}}] : []}},
      array:x=>x||[], clean:String, route:()=>({kind:'home'}), ready:null,
      dialog:()=>({d,actions:h('div')}), button:(label, cls, fn)=>{if(label==='Create report')submit=fn;return h('button');},
      FileReader:function () { this.readAsDataURL = () => { this.result = 'data:image/png;base64,QQ=='; this.onload(); }; },
      window:{orch:{open(){}}}, fetch:async(url, opts)=>{payload=JSON.parse(opts.body);return {ok:true,json:async()=>({ref:'demo'})};}};
    vm.createContext(ctx);
    vm.runInContext(read('pages/report.js') + '\nreportPageSnapshot=()=>"demo page"; reportReady=(d, actions, body, result)=>{ready=result;}; reportOpen();', ctx);
    assert.match(JSON.stringify(nodes.get('report-files-warning').children), /orch cannot read what a picture shows/, 'the warning is there before anything is added');
    const row = nodes.get('report-looked-row'), looked = nodes.get('report-looked'), stay = nodes.get('report-pictures-stay');
    assert.equal(row.hidden, true, 'no picture yet: no box');
    assert.ok(!looked.checked, 'the box starts unticked');
    const files = [{name:'notes.txt', type:'text/plain', size:5}, ...(picture ? [{name:'shot.png', type:'image/png', size:10}] : [])];
    d.fire('drop', {dataTransfer:{files}, preventDefault(){}});
    assert.equal(row.hidden, !(connected && picture), 'the box shows only when a picture would leave this computer');
    assert.equal(stay.hidden, !(connected && picture), 'unticked: the dialog says the pictures stay');
    if (tick) { looked.checked = true; looked.fire('change'); assert.equal(stay.hidden, true); }
    await submit();
    assert.equal(payload.files.length, files.length);
    assert.equal(payload.looked === true, tick);
    assert.equal(ctx.ready.looked === true, tick, 'Try again sends the same answer');
    if (connected && picture) {  // unticking Send takes the box away and its tick with it
      nodes.get('report-share').checked = false; nodes.get('report-share').fire('change');
      assert.equal(row.hidden, true); assert.ok(!looked.checked);
    }
  }
});

test('ORCH-3013: Report ready says when the added pictures stayed on this computer', () => {
  const text = n => typeof n === 'string' ? n : (n.children || []).map(text).join('');
  const h = (tag, attrs = {}, ...children) => ({tag, ...attrs, children:children.flat().filter(Boolean)});
  const ctx = {h, array:x=>x||[], clean:String};
  vm.createContext(ctx);
  vm.runInContext(read('pages/report.js'), ctx);
  const said = result => text(ctx.reportShared(result));
  assert.equal(said({shared:{to:'relay.example.test'}}), ' Sent to the admin of relay.example.test.');
  assert.equal(said({shared:{to:'relay.example.test'}, stayed:['shot.png']}), ' Sent to the admin of relay.example.test. Without the added picture: it stayed on this computer.');
  assert.match(said({shared:{to:'relay.example.test'}, stayed:['a.png', 'b.png']}), /Without the 2 added pictures: they stayed on this computer\.$/);
});

test('the report says what the window drew: a blank tab panel reads as no size, with what is on top (ORCH-2580)', () => {
  const report = read('pages/report.js');
  const snap = between(report, 'function reportPageSnapshot()', '\n}\n');
  assert.match(snap, /'\\n<!-- orch: drawn: ' \+ reportDrawn\(\)/, 'the drawn line follows the first line, so line 1 stays the window line');
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(between(report, 'function reportDrawn(', '\n}\n') + '\n}', ctx);
  const el = (tag, cls, rect, kids = [], id = '') => {
    const n = {tagName:tag.toUpperCase(), className:cls, id, children:kids, firstElementChild:kids[0] || null,
      getBoundingClientRect:() => rect, contains:x => x === n || kids.some(k => k.contains(x))};
    return n;
  };
  // Settings > Add-ons as in the picture: the panel is there, its list card has no height, the page shows through
  const card = el('div', 'card', {left:16, top:200, width:1000, height:0});
  const panel = el('section', 'set-sec', {left:16, top:200, width:1000, height:0}, [card], 'settings-panel-addons');
  const main = el('main', 'page', {left:0, top:0, width:1093, height:700}, [panel], 'content');
  const doc = {querySelector:s => s === 'main' ? {querySelector:q => q === '[role=tabpanel]:not([hidden])' ? panel : null} : null,
    elementFromPoint:() => main};
  const win = {innerWidth:1093, innerHeight:700, getComputedStyle:() => ({display:'flex', opacity:'1', visibility:'visible'})};
  const line = ctx.reportDrawn(doc, win);
  assert.equal(line, 'section#settings-panel-addons.set-sec 1000x0 at 16,200, 1 parts, display flex, opacity 1, visibility visible; '
    + 'first part div.card 1000x0 at 16,200; on top at its start: main#content.page (outside it); at the window middle: main#content.page (outside it)');
  // never breaks the report: a page it cannot read says so
  assert.equal(ctx.reportDrawn({querySelector() { throw new Error('gone'); }}, win), 'unknown');
  assert.equal(ctx.reportDrawn({querySelector:() => null}, win), 'no page');
});
