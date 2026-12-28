// The ticket page's dense reference list (master .ref-list): order, key, state tone, texts via textContent only.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
const slice = (from, to) => src.slice(src.indexOf(from), src.indexOf(to));
const code = [slice('const safeHref =', 'const webLinks ='),slice('const oneLine =', '// add-ons that are on, have a refresh act'), slice('const REF_ICONS', 'const browserHost'), slice('const browserHost', 'function refRows')].join('\n');
const h = (tag, attrs, ...children) => ({tag, attrs, children: children.flat(Infinity).filter(c => c != null)});
const c = vm.createContext({array: v => Array.isArray(v) ? v : [], clean: v => v ?? '', snapshot: false, iconEl: name => ({icon: name}), href: id => '#ticket/' + id, statusWord: t => ({done: 'Done', active: 'Working'})[t.status] || 'To do',
  ticketOf: id => ({t_30: {key: 'ORD-30', title: 'Relay retries too fast', status: 'done'}})[id], URL, h});
vm.runInContext(code + '\nthis.api = {refKey, refGroup, refTone, refModel, refRow, sentence};', c);
const {refKey, refGroup, refTone, refModel, refRow, sentence} = c.api;
const HOSTS = {GitHub: ['', 'github.com'], Jira: ['acme.', 'atlassian.net'], Figma: ['', 'figma.com']};
// as the server sends it (data.add_link_views): the site's own name, whether it is a site orch knows, its real host
const view = (label, status, title) => ({label, type: label, status, title, icon: label.toLowerCase(), shown_type: label, known: true, host_head: HOSTS[label][0], domain: HOSTS[label][1]});
const issue = {kind: 'url', url: 'https://github.com/acme/billing/issues/812', view: view('GitHub', 'open', 'Export invoices as CSV')};
const pr = {kind: 'url', url: 'https://github.com/acme/billing/pull/815', view: view('GitHub', 'in review', 'Invoice CSV export')};
const jira = {kind: 'url', url: 'https://acme.atlassian.net/browse/BILL-207', view: view('Jira', null, 'Finance needs an export')};
const figma = {kind: 'url', url: 'https://www.figma.com/design/k2Lq9/Billing', view: view('Figma', null, 'Billing design')};
const ticket = {kind: 'ticket', ticket: 't_30'};

test('keys come from issue, pull request and Jira addresses only', () => {
  assert.equal(refKey(issue.url), '#812');
  assert.equal(refKey(pr.url), '#815');
  assert.equal(refKey(jira.url), 'BILL-207');
  assert.equal(refKey(figma.url), '');
  assert.equal(refKey('not a url'), '');
});

test('order: issues, pull requests, tickets, then other links', () => {
  const order = [figma, ticket, pr, jira, issue].map(refGroup);
  assert.deepEqual(order, [3, 2, 1, 1, 0]);
});

test('state tones: done, active, bad, none', () => {
  assert.equal(refTone('Merged'), 'done');
  assert.equal(refTone('Closed'), 'done');
  assert.equal(refTone('In review'), 'active');
  assert.equal(refTone('In progress'), 'active');
  assert.equal(refTone('Not found'), 'bad');
  assert.equal(refTone('Open'), '');
  assert.equal(refTone(''), '');
});

test('the full text (tool, key, title, state) is one string for the tooltip and aria-label', () => {
  assert.equal(refModel({}, issue).text, 'GitHub issue · #812 Export invoices as CSV · Open');
  assert.equal(refModel({}, pr).text, 'GitHub pull request · #815 Invoice CSV export · In review');
  assert.equal(refModel({}, ticket).text, 'Ticket · ORD-30 Relay retries too fast · Done');
  assert.equal(refModel({}, figma).text, 'Figma · Billing design');
  assert.equal(sentence('in review'), 'In review');
  assert.equal(sentence(null), '');
});

// #6853: a link titled "GitHub pull request" that goes to another site looked like any other until you hovered it.
const row = link => refRow({refs: [link]}, link).children[0];
const siteOf = link => row(link).children.find(x => x.attrs?.className === 'ref-site')?.children[0];
const other = (url, title, more = {}) => ({kind: 'url', url, view: {label: 'Link', type: 'Link', icon: 'link', title, status: null, known: false, shown_type: 'Link', host_head: '', domain: new URL(url).hostname, ...more}});

test('a row names the site it goes to, except on the own site of the tool', () => {
  for (const link of [issue, pr, jira, figma, ticket]) assert.equal(siteOf(link), undefined);
  const fake = other('https://github.com.evil.example/acme/pull/1', 'GitHub pull request', {label: 'GitHub PR', host_head: 'github.com.', domain: 'evil.example'});
  assert.equal(siteOf(fake), 'evil.example');
  // the tooltip and the screen reader get the whole host and never the borrowed name
  assert.equal(row(fake).attrs['aria-label'], 'Link · #1 GitHub pull request · github.com.evil.example');
  assert.equal(row(fake).attrs.title, row(fake).attrs['aria-label']);
  assert.equal(siteOf(other('https://shop.example/a', 'Price list')), 'shop.example');
});

test('a link without a title already starts with its site: not said twice', () => {
  assert.equal(siteOf(other('https://shop.example/a', 'shop.example/a')), undefined);
  assert.equal(siteOf(other('https://shop.example/', 'shop.example')), undefined);
  assert.equal(siteOf(other('http://10.0.0.5:8080/a', '10.0.0.5:8080/a')), undefined);
  assert.equal(siteOf(other('https://shop.example/', 'shop.example.org/a')), 'shop.example');
});

test('an address the browser reads differently is a plain link with the site the browser goes to', () => {
  const link = {kind: 'url', url: 'https://github.com\\@evil.example/a/b/pull/1', view: {...view('GitHub', 'merged', 'Fix'), host_head: '', domain: 'evil.example'}};
  assert.equal(new URL(link.url).hostname, 'github.com');
  assert.equal(siteOf(link), 'github.com');
  assert.match(row(link).attrs.title, /^Link · /);
  assert.deepEqual(row(link).children[0], {icon: 'link'});
  const v6 = {kind: 'url', url: 'http://[::1]:8080/a', view: {...view('GitHub', null, 'Local'), icon: 'link', known: false, shown_type: 'Link', host_head: '', domain: '::1'}};
  assert.equal(siteOf(v6), '::1');
});

test('the page builds rows with textContent-safe nodes only (no innerHTML of link text)', () => {
  const block = slice('// ---- References as the master', 'async function startLinkAdd');
  assert.doesNotMatch(block, /innerHTML|insertAdjacentHTML/);
  assert.match(block, /className:'ref-list'/);
  assert.match(block, /data-action':'link-add'/);
  assert.doesNotMatch(src, /'Ticket ' \+ t\.key/);  // the footer line under Properties is gone
});

// ORCH-2460: the master's reference rows keep their right edge inside the list (no negative right margin, the remove
// button not past it), so a scrolling column never scrolls sideways and the ticket page needs no 8 px of extra room.
test('master reference rows never reach past the right edge of their list', () => {
  const css = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  const rule = sel => (css.match(new RegExp('(?:^|\\n)' + sel.replace('.', '\\.') + '\\{([^}]*)\\}')) || [])[1] || '';
  const row = rule('.ref-row'), x = rule('.ref-x');
  assert.match(row, /margin:0 0 0 calc\(-1 \* var\(--s2\)\)/);
  assert.match(x, /right:0;/);
  const page = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.css'), 'utf8');
  assert.doesNotMatch(page, /\.links-card\{[^}]*padding-right/);
});
