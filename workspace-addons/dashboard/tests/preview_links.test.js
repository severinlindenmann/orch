const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const ticket = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const code = ticket.slice(ticket.indexOf('const ticketServiceRead ='));
function context(rows, error = false) {
  const c = vm.createContext({URL, Date, snapshot:false, state:{addons:[{name:'services'}]},
    array:x => Array.isArray(x) ? x : [], clean:x => String(x),
    location:{origin:'https://dashboard.example'}, window:{},
    h:(tag, attrs, ...children) => ({tag, attrs, children:children.flat(Infinity).filter(Boolean)}),
    fetch:() => { throw new Error('unexpected fetch'); }});
  vm.runInContext(code, c);
  c.rows = rows; c.error = error;
  vm.runInContext('ticketServiceRead.at = Date.now(); ticketServiceRead.rows = rows; ticketServiceRead.error = error;', c);
  return c;
}
function all(n, tag) { return !n || typeof n !== 'object' ? [] : [...(n.tag === tag ? [n] : []), ...n.children.flatMap(x => all(x, tag))]; }
test('ticket previews show only linked running web services, including ticket keys and IDs', () => {
  const row = (id, ticket, state, port) => ({id, name:id, made_by:{ticket}, state, port});
  const c = context([row('by-key', 'ORCH-2512', 'running', 8780), row('by-id', 't_abc123', 'running', 8781),
    row('stopped', 't_abc123', 'stopped', 8782), row('other', 't_other', 'running', 8783),
    row('worker', 't_abc123', 'running', null), row('unknown', undefined, 'running', 8784)]);
  const links = all(c.ticketPreviewServices({id:'t_abc123', key:'ORCH-2512'}), 'a');
  assert.deepEqual(links.map(x => x.attrs.href), ['http://dashboard.example:8780/', 'http://dashboard.example:8781/']);
  assert.ok(links.every(x => x.attrs.rel === 'noopener noreferrer' && x.children[0] === 'Open'));
  assert.equal(all(c.ticketPreviewServices({id:'missing'}), 'a').length, 0);
});
test('missing Services is hidden and a failed refresh offers Open Services', () => {
  const c = context([], true);
  assert.equal(all(c.ticketPreviewServices({id:'t_abc123'}), 'a')[0].attrs.href, '#addon/services');
  c.state.addons = [];
  assert.equal(c.ticketPreviewServices({id:'t_abc123'}), null);
});
test('a configured preview address is opened as given, path and port included', () => {
  const c = context([{id:'shared', name:'shared', made_by:{ticket:'t_abc123'}, state:'running', port:8000, url:'https://preview.example/app/'}]);
  c.window.FileViewer = {webUrl:u => u};
  assert.equal(all(c.ticketPreviewServices({id:'t_abc123'}), 'a')[0].attrs.href, 'https://preview.example/app/');
});
