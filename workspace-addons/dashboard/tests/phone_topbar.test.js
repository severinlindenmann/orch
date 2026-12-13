'use strict';
// ORCH-3904 (dashboard pick A, step 4): the phone keeps a slim top bar: Home icon, a Search icon that opens the one
// palette, New ticket. The page name, Chat and the Test version mark wait for the open menu; Home has no second New
// ticket. The click-through l-phone-clear.cjs checks the real page at 390.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const web = f => fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/' + f), 'utf8');
const kit = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');

test('the phone top bar has a Search icon and keeps only Home, Search and New ticket with the menu closed', () => {
  const html = web('index.html'), bar = html.slice(html.indexOf('<header class="topbar">'), html.indexOf('</header>', html.indexOf('<header class="topbar">')));
  assert.match(bar, /<button type="button" class="btn ghost icon topbar-search" id="topbar-search"[^>]*aria-label="Search"[^>]*hidden>/);
  assert.match(bar, /<span class="meta breadcrumb menu-open-only"><span id="crumb">/, 'the page name waits for the open menu');
  assert.match(bar, /class="[^"]*menu-open-only" id="topbar-build"/, 'the Test version mark waits for the open menu');
  assert.match(bar, /class="[^"]*menu-open-only" id="open-agent"/, 'Chat waits for the open menu');
  assert.doesNotMatch(bar, /id="new-ticket"[^>]*menu-open-only/);
  // the master: the top bar is no longer hidden under the phone tabs; what is marked waits for More
  assert.doesNotMatch(kit, /body:has\(>\.tabbar\):not\(:has\(\.sidebar\[data-open=true\]\)\) \.topbar,/);
  assert.match(kit, /body:has\(>\.tabbar\):not\(:has\(\.sidebar\[data-open=true\]\)\) \.topbar \.menu-open-only\{display:none\}/);
  assert.match(kit, /body:has\(>\.tabbar\):not\(:has\(\.sidebar\[data-open=true\]\)\) \.topbar-search:not\(\[hidden\]\)\{display:inline-flex\}/);
  assert.match(kit, /\n\.topbar-search\{display:none\}/);
  // a full-height add-on frame ends under the slim top bar too
  assert.match(kit, /body:has\(>\.tabbar\) iframe\.embed\.embed-shell\{height:calc\(100dvh - var\(--topbar-height\) - /);
});

test('the Search icon opens the palette, Home has no phone-only New ticket, the menu measures the bar again', () => {
  const app = web('app.js');
  assert.match(app, /for \(const id of \['side-search', 'topbar-search'\]\) document\.getElementById\(id\)\?\.addEventListener\('click', \(\) => window\.DashSearch\?\.open\(\)\)/);
  assert.match(app, /function setMenu\(open\) \{[^}]*?fitTopbar\(\);/s);
  assert.doesNotMatch(web('pages/home.js'), /new-ticket-phone/);
  assert.match(web('style.css'), /\.topbar-ws\{display:inline-flex;justify-content:center;min-width:var\(--touch\);min-height:var\(--touch\)/);
});
