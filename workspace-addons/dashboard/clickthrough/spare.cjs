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
async function send(words, out, { run = spareMac.run, log = console.log, env = process.env } = {}) {
  const dir = out || fs.mkdtempSync(path.join(os.tmpdir(), 'clickthrough-pictures-'));
  fs.mkdirSync(dir, { recursive: true });
  const lanes = env.CLICKTHROUGH_LANES ? ['env', `CLICKTHROUGH_LANES=${env.CLICKTHROUGH_LANES}`] : [];
  const code = await run([...lanes, 'node', RUNNER, ...words, '--out', dir], { out: dir });
  log(`pictures: ${dir}`);
  return code;
}

/** On the spare Mac, before the run: the pinned Playwright with its browser, and a git folder (the copy has none, and
 *  the update click-through asks git which commit this is). Returns the folder for the pictures: the one the call
 *  names is on the asking computer. */
function prepare(repo = spareMac.REPO) {
  const version = pinned(repo);
  const dir = path.join(repo, 'node_modules', '.playwright', version);   // ignored by git: kept between runs
  const quiet = { cwd: dir, stdio: ['ignore', 'ignore', 'inherit'] };
  fs.mkdirSync(dir, { recursive: true });
  if (!fs.existsSync(path.join(dir, 'node_modules', 'playwright', 'package.json'))) {
    console.log(`installing Playwright ${version}`);
    fs.writeFileSync(path.join(dir, 'package.json'), '{"name":"clickthrough","private":true}');
    execFileSync('npm', ['install', '--no-audit', '--no-fund', `playwright@${version}`], quiet);
  }
  execFileSync('node', [path.join('node_modules', 'playwright', 'cli.js'), 'install', 'chromium'], quiet);   // there already: nothing to do
  process.env.PW_DIR = path.join(dir, 'node_modules');
  const git = (...a) => execFileSync('git', ['-c', 'user.name=clickthrough', '-c', 'user.email=clickthrough@localhost', ...a],
    { cwd: repo, stdio: ['ignore', 'ignore', 'inherit'] });
  git('init', '-q');
  git('add', '-A');
  git('commit', '-q', '--allow-empty', '-m', 'copy of the checkout');
  return path.join(repo, PICTURES);
}

module.exports = { PICTURES, pinned, prepare, send };
