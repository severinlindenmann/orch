const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const kit = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/components.css'), 'utf8');
const style = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/style.css'), 'utf8');

// persona tests F1-F3: look fixes that only CSS can show; the pictures are on the ticket.
test('F1: on a wide screen the top bar stays on one row and the page name gives way first', () => {
  assert.match(kit, /@media\(min-width:900px\)\{\.topbar\{flex-wrap:nowrap\}\.topbar>\*\{flex-shrink:0\}\.topbar>\.breadcrumb\{flex-shrink:1;min-width:0\}\}/);
  // the page name is a line of whole words; "· Updated …" wraps out of sight instead of being cut mid-word
  assert.match(style, /\.breadcrumb>#crumb\{display:block;height:16px;overflow:hidden;white-space:normal/);
  assert.match(style, /\.breadcrumb>#updated\{flex:none;white-space:nowrap/);
});
test('F2: an empty row in a page adds no 24 px gap above the title', () => {
  assert.match(kit, /\.page>\.stack:empty\{display:none\}/);
});
test('F3: a wrapped button is pushed in only after a leading icon, never on a row that starts with its text or the button', () => {
  assert.match(kit, /\.card-row:has\(>:first-child:not\(\.grow,\.btn\)\)>\.btn\{margin-left:24px\}/);
  assert.doesNotMatch(kit, /\n\.card-row>\.btn\{margin-left:24px\}/);
});

// ORCH-902: the ticket page's 44px button height must not stretch the switch (Release, Human review needed).
test('ORCH-902: the ticket page 44px minimum height leaves .switch at its 24px height', () => {
  const ticket = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.css'), 'utf8');
  const rule = ticket.match(/\.ticket-page :is\(([^)]*\)?[^)]*)\)\{min-height:44px\}/);
  assert.ok(rule, 'the 44px rule exists');
  assert.match(rule[1], /button:not\(\.switch[,)]/);  // O-12 added the compact task row's small controls to the same list
  assert.match(kit, /\.switch\{[^}]*height:24px/);
});

// O-28 (owner, 28 Nov): a switch that is On had its knob in the middle. Settings draws its own 44 px target around a
// 36 px track; the knob must keep the same gap to the track's edge when Off and when On, there and in the master.
test('O-28: the switch knob has the same gap at both ends, in the master and in Settings', () => {
  const px = (css, re) => { const m = css.match(re); assert.ok(m, String(re)); return m.slice(1).map(Number); };
  // master: 36 px wide with a 1 px border, knob 16 px at left 3, travel 12
  const [width] = px(kit, /\n\.switch\{[^}]*width:(\d+)px/), [left, knob] = px(kit, /\n\.switch:after\{[^}]*left:(\d+)px;width:(\d+)px/);
  const [travel] = px(kit, /\.switch\[aria-checked=true\]:after\{[^}]*translateX\((\d+)px\)/);
  assert.equal(left, (width - 2) - (left + travel + knob), 'master: Off gap = On gap');
  const settings = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/settings.css'), 'utf8');
  const [trackLeft, trackWidth] = px(settings, /\.settings \.switch::before\{[^}]*left:(\d+)px;top:\d+px;width:(\d+)px/);
  const [knobLeft] = px(settings, /\.settings \.switch::after\{top:\d+px;left:(\d+)px\}/);
  const [go] = px(settings, /\.settings \.switch\[aria-checked=true\]::after\{transform:translateX\((\d+)px\)\}/);
  const off = knobLeft - trackLeft, on = trackLeft + trackWidth - (knobLeft + go + knob);
  assert.ok(off > 0, 'the knob sits inside the track');
  assert.equal(off, on, 'Settings: Off gap = On gap');
});

// ORCH-2501 (look of 4 Dec at 1440 with the side panel open): the page column is about 540 px wide there.
test('ORCH-2501: a narrow ticket strip puts three whole buttons in a row instead of breaking their words; a phone keeps two', () => {
  const ticket = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.css'), 'utf8');
  assert.match(ticket, /\.ticket-page \.ticket-strip\{container-type:inline-size\}/);
  assert.match(ticket, /@container \(min-width:400px\) and \(max-width:640px\)\{\.ticket-page \.ticket-strip \.ticket-bar\{grid-template-columns:repeat\(auto-fit,minmax\(152px,1fr\)\)\}\}/);
  assert.match(kit, /@media\(max-width:720px\)\{\.btn-bar\{grid-template-columns:repeat\(2,minmax\(0,1fr\)\)\}\}/);  // under 400 px: the master's two columns
});
test('ORCH-2501: the dot between helpers and blocked on Home sits on the line of the words (44 px rows on a phone)', () => {
  const home = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/home.css'), 'utf8');
  assert.match(home, /\.home-numbers \.row\{align-items:baseline\}/);
});

// ORCH-3495: ORCH-3480 hid the workspace name with a rule that had no width limit, so the wide menu lost it too.
test('ORCH-3495: the workspace name hides only in the closed icon rail, never in the wide menu or at 721-1279 px', () => {
  assert.match(kit, /@media\(min-width:1280px\)\{\.shell:is\(\[data-side=rail\],\[data-live-rail\]\) \.workspace\.ws-switch :is\(\.ws-text,\.ws-chev\)\{display:none\}\}/);
  assert.doesNotMatch(kit, /\.sidebar:has\(\.nav-label\) \.workspace\.ws-switch :is\(\.ws-text,\.ws-chev\)\{display:none\}/);
});
// ORCH-3495, owner picked draft C: never icons only between 721 and 1279 px, and what is below the edge is said.
test('ORCH-3495: 721-1279 px keeps every menu name in a 192 px column, no icon rail there', () => {
  const block = kit.slice(kit.indexOf('@media(min-width:721px) and (max-width:1279px){\n'), kit.indexOf('/* The menu closed with its button'));
  assert.match(block, /\.shell:has\(\.nav-label\)\{--sidebar-width:192px\}/);
  assert.doesNotMatch(block, /--sidebar-width:64px/);
  assert.doesNotMatch(block, /\.nav-label[^{]*\)\{display:none\}/);
  assert.match(block, /\.ws-text strong\{display:block;[^}]*text-overflow:ellipsis/);
});
test('ORCH-3495: a list below its edge says how many and which (UI.moreBelow), as its own row under the menu', () => {
  const js = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/components.js'), 'utf8');
  const app = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');
  assert.match(js, /UI\.moreBelow=\(list,o=\{\}\)=>/);
  // ORCH-3527, ORCH-3734: the page pill goes to a free place (no control, row, header, picture or words under it), shows
  // only while real content goes on below the foot, never on a framed add-on page, or is left out (browser tests:
  // more_below_page.cjs, e2e/dash_more_below.cjs)
  assert.match(js, /const mbPage=\(btn,root\)=>/);
  assert.match(js, /if\(e\.tagName==='IFRAME'\)return-Infinity/);
  assert.match(js, /if\(page&&!mbPage\(btn,o\.within\|\|document\.body\)\)btn\.hidden=true/);
  assert.match(js, /n\+' more below'/);
  assert.match(js, /else list\.after\(btn\)/);  // after the list, never on top of a row
  assert.match(kit, /\.more-below\{display:flex;[^}]*border-top:1px solid var\(--border\)/);
  assert.match(kit, /\.more-below\[hidden\]\{display:none\}/);
  assert.match(app, /window\.UI\?\.moreBelow\?\.\(sideScroll\)/);
  assert.match(app, /window\.UI\?\.moreBelow\?\.\(null, \{page: true/);
});

// ORCH-4802: a squeezed settings pick (quiet hours at phone width) keeps room for its chosen value.
test('a settings pick is wide enough to show its value', () => {
  const widgets = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  assert.match(widgets, /\.settings \.ui-select:has\(>\.copies-max\) \.ui-select-trigger\{[^}]*min-width:88px/);
  assert.ok(widgets.includes('.settings .card-row:has(>.row>.ui-select){flex-wrap:wrap}'), 'the pick drops under its words instead of past the card');
});

// ORCH-4802: the page top's Settings button takes no row of its own at phone width.
test('at phone width Settings is a 44px gear on the title line', () => {
  const widgets = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  assert.match(widgets, /@media\(max-width:599px\)\{:is\(\.page-heading,\.page-header\):has\(\.settings-btn\)\{position:relative\}/);
  assert.match(widgets, /\.settings-btn\{position:absolute;top:-6px;right:0;width:44px;height:44px/);
});

// ORCH-4886: "why:" is Usage's short label; its colon must never end the sentence under a greyed Start button.
test('ORCH-4886: only the Usage row adds a colon after .start-why', () => {
  const widgets = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  const after = (widgets + kit + style).match(/[^\n{}]*\.start-why::?after\{[^}]*\}/g);
  assert.deepEqual(after, ['.start-row .start-why::after{content:":"}']);
  const usage = fs.readFileSync(path.join(__dirname, '../../usage/src/orch_usage/web/usage.js'), 'utf8');
  assert.match(usage, /className: 'list-row start-row'/);
  assert.match(usage, /className: 'start-why', text: 'why'/);
});

// ORCH-4755: on a phone these three were 24, 26 and 32 px high. The browser measures them in l-phone-fit and g-pulse.
test('ORCH-4755: Pulse rows, the state on a ticket and the headings in Live are 44 px to tap on a phone', () => {
  const widgets = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  const phone = widgets.split('@media(max-width:720px){').slice(1);
  const has = re => phone.some(block => re.test(block));
  assert.ok(has(/^[^@]*button\.pulse-l\{min-height:var\(--touch\)\}\.pulse-tr \.pulse-mark\{top:0;width:var\(--touch\);height:100%/), 'Pulse');
  assert.ok(has(/^[^@]*\.wall-bt\{min-height:var\(--touch\)\}/), 'Live');
  assert.ok(has(/^[^@]*summary\.pill:after\{[^}]*height:var\(--touch\)/), 'the state on a ticket');
});

test('full test, small shifts: the dot of a compact row on the phone never starts a line; quiet buttons of a question stay left', () => {
  const widgets = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  assert.match(widgets, /\{content:"\\00b7"!important;position:absolute;left:-20px;width:20px;/);
  assert.match(widgets, /\.blk-table\.data-table\.compact tr\{clip-path:polygon\(12px 0,/);
  assert.match(kit, /\.qcard\[data-phase=pending\] \.qcontrols \.btn\{width:100%\}\n\s*\.qcard\[data-phase=pending\] \.qcontrols \.btn\.quiet\{justify-content:flex-start\}/);
});
test('full test, small shifts: Edit title is the small pencil next to a title with a link', () => {
  const ticket = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/ticket.js'), 'utf8');
  assert.match(ticket, /node\.className = 'btn ghost icon xs';[^\n]*\n\s*node\.replaceChildren\(iconEl\('pencil'\)\);\n\s*node\.setAttribute\('aria-label', 'Edit ' \+ FIELD_LABEL\[field\]\)/);
});
test('full test, small shifts: on the phone the Pauses button stands under its words, the Needs you button of the relay page too', () => {
  const factory = fs.readFileSync(path.join(__dirname, '../../factory/src/orch_factory/web/factory.css'), 'utf8');
  const relay = fs.readFileSync(path.join(__dirname, '../../../relay/web/style.css'), 'utf8');
  assert.match(factory, /@media\(max-width:600px\)\{\.setting-row\.f-pauses\{grid-template-columns:minmax\(0,1fr\)\}\}/);
  assert.match(relay, /@media\(max-width:720px\)\{\.card-row\.needs-row>\.btn\{margin-left:0\}\}/);
});

test('ORCH-6729: a link of its own in a table (#9) is a 24 px tap target at phone width', () => {
  const widgets = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/widgets.css'), 'utf8');
  assert.match(widgets, /@media\(max-width:720px\)\{\.blk-table \.cell-link,\.blk-table \.cell-ref,\.short-fact \.cell-ref\{[^}]*min-width:var\(--s5\);min-height:var\(--s5\)\}/);
});
