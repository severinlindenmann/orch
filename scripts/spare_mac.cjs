#!/usr/bin/env node
// Heavy test runs on the owner's spare Macs (skill extra-power of the orch development workspace), else here (ORCH-4789).
//
//   node scripts/spare_mac.cjs pytest workspace tests/test_x.py -k word      pytest in that folder, in a throw-away home
//   node scripts/spare_mac.cjs light --base origin/develop                   the light check (scripts/ci_light.py)
//
// Big runs always go to a spare Mac (ORCH-4863): the light check, a whole test folder (no test file named), --part and
// the click-throughs without --only. With none on they do not run here: exit 75, GitHub's checks of the pull request
// run them (owner, ORCH-4865). EXTRA_POWER=off in front runs them here, in the host's test slots; so does a computer
// without the extra-power command, and a GitHub job. The light check's steps are worked out here, where the git
// history is, and handed over.
//
// Named test files run here, or on a spare Mac when this computer is busy (load above its number of processors) and
// one is on. --spare-mac as the first word after `pytest` asks for a spare Mac even when this computer is quiet.
// Workers: -n 4 on a spare Mac, -n 2 here, unless the call names its own -n. The exit code is pytest's.
//
// The browser click-throughs have their own option: workspace-addons/dashboard/clickthrough/run.cjs --spare-mac.
// Both use run() below. A spare Mac is a Linux machine with a copy of this checkout and no git history, no secrets.
'use strict';
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const { execFileSync, spawn } = require('node:child_process');

const REPO = path.resolve(__dirname, '..');
/** Set for the command run() starts: the computer that asked. Another name there = we are on the spare Mac. */
const FROM = 'ORCH_SPARE_MAC_FROM';
/** A file sent back through the output: `<mark> <path> <base64>`. extra-power's own fetch picks a Mac anew, which can
 *  be another one than the run was on; the output always comes from the right one. */
const FILE_MARK = '@@spare-mac-file';

const onSpareMac = (env = process.env, host = os.hostname()) => Boolean(env[FROM]) && env[FROM] !== host;

/** Exit code of a big run without a verdict: no spare Mac on, or its connection broke. Never 0, and no code of pytest's. */
const NOT_RUN = 75;

/** The extra-power command, or null: EXTRA_POWER_CMD, else the skill in the orch development workspace. Never for a
 *  GitHub job (our own runners share this computer), nor with EXTRA_POWER=off. */
function extraPower(env = process.env, home = os.userInfo().homedir) {
  if (env.EXTRA_POWER === 'off' || env.GITHUB_ACTIONS) return null;
  const own = env.EXTRA_POWER_CMD || path.join(home, 'workspace-orch', '.agents', 'skills', 'extra-power', 'extra-power');
  return fs.existsSync(own) ? own : null;
}

/** Where a run happens: 'there' (send it to a spare Mac), 'here', or 'left' (a big run that extra-power gave back
 *  because no spare Mac is on). */
function place({ big, asked = false, env = process.env, host = os.hostname(), tool = extraPower(env) }) {
  if (env[FROM]) return big && !onSpareMac(env, host) ? 'left' : 'here';
  return asked || (big && tool) ? 'there' : 'here';
}

/** The answer to 'left'. */
function left(print = console.error) {
  print('NOT RUN: no spare Mac is on, and a run this big does not go on this computer. Leave it to the checks of your '
    + 'pull request on GitHub, or name single test files (click-throughs: --only).');
  return NOT_RUN;
}

/** pytest words that run a whole folder or a part of one, not named test files. */
function wholeFolder(folder, words, repo = REPO) {
  if (words.some(w => /^--part(=|$)/.test(w))) return true;
  const paths = words.filter((w, i) => !w.startsWith('-') && !/^(-[kmnpc]|--(ignore|deselect|budget|basetemp))$/.test(words[i - 1] || ''));
  const isDir = w => { try { return fs.statSync(path.join(repo, folder, w)).isDirectory(); } catch (e) { return false; } };
  return paths.some(isDir) || !paths.some(w => /\.py(::|$)/.test(w));
}

/** On the spare Mac: a git folder of one commit. The copy has none, and some checks ask git for the files. */
function gitFolder(repo = REPO) {
  const git = (...a) => execFileSync('git', ['-c', 'user.name=spare-mac', '-c', 'user.email=spare-mac@localhost', ...a],
    { cwd: repo, stdio: ['ignore', 'ignore', 'inherit'] });
  git('init', '-q');
  git('add', '-A');
  git('commit', '-q', '--allow-empty', '-m', 'copy of the checkout');
}

/** A copy sent with `extra-power run` itself has no .git, and nothing says it is on the spare Mac (issue 6180: orch then
 *  knows no newest commit, so there is no Update button). A checkout has one, also a worktree: it is left alone. */
function gitIfNone(repo = REPO) {
  if (!fs.existsSync(path.join(repo, '.git'))) gitFolder(repo);
}

/** More work waiting than processors. */
const busy = (load = os.loadavg()[0], cpus = os.cpus().length) => load > cpus;

/** Print every file of dir for the asking computer (called on the spare Mac). */
function sendFiles(dir, print = console.log) {
  if (!fs.existsSync(dir)) return 0;
  const files = fs.readdirSync(dir, { recursive: true, withFileTypes: true }).filter(e => e.isFile());
  for (const e of files) {
    const full = path.join(e.parentPath || e.path, e.name);
    print(`${FILE_MARK} ${encodeURIComponent(path.relative(dir, full))} ${fs.readFileSync(full).toString('base64')}`);
  }
  return files.length;
}

/** A line of the run: a file is written under out (never outside it) and true comes back; other text is not ours. */
function takeFile(line, out) {
  if (!line.startsWith(`${FILE_MARK} `)) return false;
  const [, name, data] = line.split(' ');
  const to = path.resolve(out, decodeURIComponent(name));
  if (!to.startsWith(path.resolve(out) + path.sep)) return true;
  fs.mkdirSync(path.dirname(to), { recursive: true });
  fs.writeFileSync(to, Buffer.from(data || '', 'base64'));
  return true;
}

/** Stopped from outside (Ctrl-C, kill): stop the child with everything it started; its end then ends us as usual.
 *  The child leads its own process group (detached), because bash waits for its ssh before it obeys a signal. */
function stopWith(child) {
  const stop = () => { try { process.kill(-child.pid, 'SIGTERM'); } catch (e) { /* gone */ } };
  for (const s of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(s, stop);
  child.once('close', () => { for (const s of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.off(s, stop); });
}

/** The name of this checkout's copy on the spare Mac: extra-power runs one job at a time in a copy. A helper's working
 *  folder is <its ticket's folder t_xxxxxx>/orch, so its own name is the same for every helper (ORCH-6981). The same
 *  folder always gets the same name, so builds there stay warm. One folder's runs stay in line: each one resets the copy. */
function copyName(repo = REPO) {
  const own = path.basename(repo), ticket = path.basename(path.dirname(repo));
  if (!/^t_[a-z0-9]{6}$/.test(ticket)) return own;
  return own === 'orch' ? ticket : `${ticket}-${own}`;
}

/** Run words (a command that works in cwd on both computers) on a spare Mac; with none on, or when it goes away in
 *  the middle, here (a big run: not at all). Files it sends land in out. Resolves the exit code. */
function run(words, { cwd = REPO, name = copyName(cwd), out = null, env = process.env, print = console.log, tool = extraPower(env), big = false } = {}) {
  const marked = ['env', `${FROM}=${os.hostname()}`, ...words];
  const start = (argv, more = {}) => new Promise((ok, no) => {
    const child = spawn(argv[0], argv.slice(1), { cwd, env: { ...env, ...more }, stdio: ['ignore', out ? 'pipe' : 'inherit', 'inherit'], detached: true });
    stopWith(child);
    child.once('error', no);
    let read = null;   // with no files to take out, the output goes straight through (pytest's dots have no line end)
    if (out) {
      const lines = readline.createInterface({ input: child.stdout });
      lines.on('line', l => { if (!takeFile(l, out)) print(l); });
      read = new Promise(done => lines.once('close', done));
    }
    child.once('close', async code => { await read; ok(code === null ? 1 : code); });
  });
  if (!tool) { print('no spare Mac set up on this computer, running here'); return start(words); }
  return start(['bash', tool, 'run', '--name', name, '--', ...marked]).then(code => {
    if (code !== 255) return code;   // 255 is ssh's own: the Mac was switched off or cannot be reached any more
    if (big) { print('NOT FINISHED: the connection to the spare Mac broke. Start the run again.'); return NOT_RUN; }
    print('the spare Mac went away, running here');
    return start(marked);
  });
}

/** pytest in folder (of this checkout) with a throw-away home, so the orch of this computer is never touched. */
async function pytestHere(folder, words) {
  const home = os.userInfo().homedir;
  const root = path.join(home, '.orch-test');
  fs.mkdirSync(root, { recursive: true });
  const dir = fs.mkdtempSync(path.join(root, 'pytest-'));
  fs.mkdirSync(path.join(dir, 'tmp'));
  const vars = { PATH: process.env.PATH, LANG: 'en_US.UTF-8', HOME: dir, USERPROFILE: dir, TMPDIR: path.join(dir, 'tmp'),
    ORCH_HOME: path.join(dir, 'orch'), ORCH_HOME_STRICT: '1',
    // downloads are kept between runs: packages, and the Python uv installed
    UV_CACHE_DIR: process.env.UV_CACHE_DIR || path.join(home, '.cache', 'uv'),
    UV_PYTHON_INSTALL_DIR: process.env.UV_PYTHON_INSTALL_DIR || path.join(home, '.local', 'share', 'uv', 'python') };
  const workers = words.some(w => /^(-n|--numprocesses)/.test(w)) ? [] : ['-n', onSpareMac() ? '4' : '2'];
  try {
    return await new Promise((ok, no) => {
      const child = spawn('uv', ['run', 'python', '-m', 'pytest', '-q', ...workers, ...words],
        { cwd: path.join(REPO, folder), env: vars, stdio: ['ignore', 'inherit', 'inherit'], detached: true });
      stopWith(child);   // the throw-away home below still goes
      child.once('error', no);
      child.once('close', code => ok(code === null ? 1 : code));
    });
  } finally { fs.rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 }); }
}

/** The light check. words: its own options (--base). There: the steps this computer worked out, --steps <JSON>. */
async function light(words) {
  const where = place({ big: true });
  if (where === 'left') return left();
  if (where === 'there') {
    const plan = execFileSync('python3', ['scripts/ci_light.py', ...words, '--plan'], { cwd: REPO, encoding: 'utf8', stdio: ['ignore', 'pipe', 'inherit'] });
    return run(['node', 'scripts/spare_mac.cjs', 'light', '--steps', JSON.stringify(JSON.parse(plan))], { big: true });
  }
  if (onSpareMac()) gitFolder();
  return new Promise((ok, no) => {   // uv brings the `python` with pytest that GitHub's job installs
    const child = spawn('uv', ['run', '-q', '--no-project', '--python', '>=3.11', '--with', 'pytest', 'python', 'scripts/ci_light.py', ...words],
      { cwd: REPO, stdio: ['ignore', 'inherit', 'inherit'], detached: true });
    stopWith(child);
    child.once('error', no);
    child.once('close', code => ok(code === null ? 1 : code));
  });
}

async function main(argv) {
  const [what, ...rest] = argv;
  if (what === 'light') return light(rest);
  const asked = rest[0] === '--spare-mac';
  if (asked) rest.shift();
  const [folder, ...words] = rest;
  if (what !== 'pytest' || !folder || !fs.existsSync(path.join(REPO, folder))) {
    console.error('usage: node scripts/spare_mac.cjs pytest [--spare-mac] <folder, for example workspace> <pytest words...>\n'
      + '       node scripts/spare_mac.cjs light [--base origin/develop]');
    return 2;
  }
  const big = wholeFolder(folder, words);
  // busy counts only where a spare Mac can take the run: without one the run below would start this command again,
  // still busy, without end (ORCH-2372)
  const where = place({ big, asked: asked || (busy() && Boolean(extraPower())) });
  if (where === 'left') return left();
  if (where === 'here') return pytestHere(folder, words);
  return run(['node', 'scripts/spare_mac.cjs', 'pytest', folder, ...words], { big });
}

module.exports = { FROM, NOT_RUN, REPO, busy, copyName, extraPower, gitFolder, gitIfNone, left, onSpareMac, place, run, sendFiles, takeFile, wholeFolder };

if (require.main === module) main(process.argv.slice(2)).then(c => process.exit(c), e => { console.error(e.message); process.exit(1); });
