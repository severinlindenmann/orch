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
    assert.equal(/goes with the files you added; the admin/.test(nodes.get('report-hint').textContent || ''), connected);
    assert.equal(/relay/.test(JSON.stringify(nodes.get('report-intro').children)), connected);
    if (untick) nodes.get('report-share').checked = false;
    await submit();
    assert.equal(payload.share === true, connected && !untick);
    assert.equal(payload.content, true);
    assert.equal(payload.page, 'demo page');
  }
});
