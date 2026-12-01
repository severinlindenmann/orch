#!/usr/bin/env node
// ORCH-2463: every add-on menu icon an add-on may pick (contracts/addon-manifest.schema.json, dashboard.icon) draws a
// visible shape with the master icons.js, in headless Chromium. Before, bell, book, box, chat, folder, ... drew an
// empty square and the menu showed no icon. Each name must give an <svg> whose drawing has a real width and height.
// CI: job page-smoke (e2e/focus_insights_smoke.cjs), after the dialog close lifecycle.
//
//   node workspace/src/orch_ui/tests/icons_draw.cjs        (PW_DIR=<node_modules with playwright> optional)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const headless = require(path.join(__dirname, '..', '..', '..', '..', 'e2e', 'headless.cjs'));

function playwright() {
  if (process.env.PW_DIR) return require(path.join(process.env.PW_DIR, 'playwright'));
  try { return require('playwright'); } catch (e) { /* fall through */ }
  return require(path.join(execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim(), 'playwright'));
}

const REPO = path.resolve(__dirname, '..', '..', '..', '..');
const ICONS_JS = fs.readFileSync(path.join(__dirname, '..', 'static', 'icons.js'), 'utf8');
const SCHEMA = JSON.parse(fs.readFileSync(path.join(REPO, 'contracts', 'addon-manifest.schema.json'), 'utf8'));
const ALLOWED = SCHEMA.properties.dashboard.properties.icon.enum;

let browser;
test.before(async () => { browser = await headless.launch(playwright().chromium, { headless: true }); });
test.after(async () => { if (browser) await browser.close(); });

test('every allowed add-on icon name draws a visible shape', { timeout: 30000 }, async () => {
  assert.ok(ALLOWED.length >= 20, 'the schema lists the add-on icon names');
  const page = await browser.newPage();
  await page.setContent('<!doctype html><body style="color:#000"></body>');
  await page.addScriptTag({ content: ICONS_JS });
  const sizes = await page.evaluate(names => names.map(n => {
    const box = document.createElement('span');
    box.innerHTML = window.icon(n, 24);
    document.body.append(box);
    const svg = box.querySelector('svg');
    const parts = svg ? svg.querySelectorAll('path, rect, circle, line, polyline, polygon, ellipse').length : 0;
    const b = parts ? svg.getBBox() : { width: 0, height: 0 };
    return { n, parts, w: b.width, h: b.height };
  }), ALLOWED);
  await page.close();
  const empty = sizes.filter(s => !s.parts || s.w < 4 || s.h < 4).map(s => s.n);
  assert.deepEqual(empty, [], `icons.js draws nothing (or a dot) for: ${empty.join(', ')}`);
  assert.ok(sizes.every(s => s.w <= 24 && s.h <= 24), 'every drawing stays inside the 24px grid');
});
