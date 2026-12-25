// run.cjs --spare-mac: the click-throughs on one of the owner's spare Macs, their pictures back here (ORCH-4789).
// The way there, the fall back to this computer and the way back for the pictures are scripts/spare_mac.cjs.
'use strict';
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const spareMac = require('../../../scripts/spare_mac.cjs');

const RUNNER = 'workspace-addons/dashboard/clickthrough/run.cjs';
/** On the spare Mac: not ignored by git, so the next run's fresh copy removes the pictures of the last one. */
const PICTURES = 'clickthrough-pictures';

/** The Playwright version CI installs: the one place that pins it. */
function pinned(repo = spareMac.REPO) {
  const text = fs.readFileSync(path.join(repo, '.github', 'actions', 'playwright-chromium', 'action.yml'), 'utf8');
  const m = /^ {2}version:\n(?: {4}.*\n)*? {4}default: "([\d.]+)"/m.exec(text);
  if (!m) throw new Error('no Playwright version in .github/actions/playwright-chromium/action.yml');
  return m[1];
}

/** Here: the same run on a spare Mac. words = the command line without --spare-mac and --out. */
async function send(words, out, { big = false, run = spareMac.run, log = console.log, env = process.env } = {}) {
  const dir = out || fs.mkdtempSync(path.join(os.tmpdir(), 'clickthrough-pictures-'));
  fs.mkdirSync(dir, { recursive: true });
  const lanes = env.CLICKTHROUGH_LANES ? ['env', `CLICKTHROUGH_LANES=${env.CLICKTHROUGH_LANES}`] : [];
  const code = await run([...lanes, 'node', RUNNER, ...words, '--out', dir], { out: dir, big });
  log(`pictures: ${dir}`);
  return code;
}

/** Is every folder `playwright install --dry-run` names already there? Then there is nothing to install. */
function browserThere(plan, exists = fs.existsSync) {
  const folders = [...plan.matchAll(/^\s*Install location:\s*(.+?)\s*$/gm)].map(m => m[1]);
  return folders.length > 0 && folders.every(f => exists(f));
}

/** The pinned Playwright with its browser, in a folder that stays between runs. Returns its node_modules (PW_DIR). */
function playwright(repo = spareMac.REPO) {
  const version = pinned(repo);
  const dir = path.join(repo, 'node_modules', '.playwright', version);   // ignored by git: kept between runs
  const quiet = { cwd: dir, stdio: ['ignore', 'ignore', 'inherit'] };
  fs.mkdirSync(dir, { recursive: true });
  if (!fs.existsSync(path.join(dir, 'node_modules', 'playwright', 'package.json'))) {
    console.error(`installing Playwright ${version}`);
    fs.writeFileSync(path.join(dir, 'package.json'), '{"name":"clickthrough","private":true}');
    execFileSync('npm', ['install', '--no-audit', '--no-fund', `playwright@${version}`], quiet);
  }
  // The browser is the spare Mac admin's (its folder is not ours to write): `install` then stops at its lock file
  // although the browser is there (ORCH-5343). So ask first, and install only what is missing.
  const cli = path.join('node_modules', 'playwright', 'cli.js');
  const plan = execFileSync('node', [cli, 'install', '--dry-run', 'chromium'], { cwd: dir, encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'] });
  if (!browserThere(plan)) execFileSync('node', [cli, 'install', 'chromium'], quiet);
  return path.join(dir, 'node_modules');
}

/** On the spare Mac, before the run: the pinned Playwright with its browser, and a git folder (the copy has none, and
 *  the update click-through asks git which commit this is). Returns the folder for the pictures: the one the call
 *  names is on the asking computer. */
function prepare(repo = spareMac.REPO) {
  process.env.PW_DIR = playwright(repo);
  spareMac.gitFolder(repo);
  return path.join(repo, PICTURES);
}

module.exports = { PICTURES, browserThere, pinned, playwright, prepare, send };

// node spare.cjs: for another browser run on a spare Mac (the story run, e2e/scenarios_story.py): the folder for PW_DIR
if (require.main === module) console.log(playwright());
