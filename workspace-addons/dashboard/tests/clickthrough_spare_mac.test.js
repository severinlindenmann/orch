// The click-throughs and tests on a spare Mac (ORCH-4789): one option instead of a script copied by hand.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const { spawnSync } = require('node:child_process');
const path = require('node:path');
const spareMac = require('../../../scripts/spare_mac.cjs');
const spare = require('../clickthrough/spare.cjs');
const { args, runEnv } = require('../clickthrough/run.cjs');

const temp = t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'spare-mac-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
};
const posix = { skip: process.platform === 'win32' && 'the spare Macs are called from a Mac' };
/** Drops extra-power's own words, up to and with `--`. */
const OWN_WORDS = 'while [ "$1" != -- ]; do shift; done; shift';
/** A stand-in for extra-power: `run --name <copy> -- <words>`, body decides what happens with them. */
const tool = (dir, body) => { const f = path.join(dir, 'extra-power'); fs.writeFileSync(f, `${OWN_WORDS}\n${body}\n`); return f; };

test('--spare-mac passes the other options on, without itself and --out', () => {
  const o = args(['--only', 'home,checks', '--spare-mac', '--out', 'pics', '--size', '390x844', '--quarantined']);
  assert.equal(o.spareMac, true);
  assert.deepEqual(o.words, ['--only', 'home,checks', '--size', '390x844', '--quarantined']);
  assert.equal(o.out, path.resolve('pics'));
});

test('the Playwright version is the one the repo pins', () => {
  const lock = JSON.parse(fs.readFileSync(path.join(spareMac.REPO, 'e2e', 'walkthrough', 'package.json'), 'utf8'));
  assert.equal(spare.pinned(), lock.dependencies.playwright);
});

test('pictures travel through the output and never land outside their folder', t => {
  const from = temp(t), to = temp(t), lines = [];
  fs.mkdirSync(path.join(from, 'more'));
  fs.writeFileSync(path.join(from, 'a b.png'), Buffer.from([0, 255, 10, 13]));
  fs.writeFileSync(path.join(from, 'more', 'c.png'), 'c');
  assert.equal(spareMac.sendFiles(from, l => lines.push(l)), 2);
  for (const l of lines) assert.equal(spareMac.takeFile(l, to), true);
  assert.deepEqual(fs.readFileSync(path.join(to, 'a b.png')), Buffer.from([0, 255, 10, 13]));
  assert.equal(fs.readFileSync(path.join(to, 'more', 'c.png'), 'utf8'), 'c');
  assert.equal(spareMac.takeFile('passed  Home (home.cjs, 2s)', to), false);
  const name = `${path.basename(to)}-out.png`;
  assert.equal(spareMac.takeFile(lines[0].replace(/ \S+ /, ` ${encodeURIComponent(`../${name}`)} `), to), true);
  assert.equal(fs.existsSync(path.join(to, '..', name)), false);
});

test('the run goes through extra-power, its text is shown, its files are kept and its exit code comes back', posix, async t => {
  const dir = temp(t), out = path.join(dir, 'out'), text = [];
  const line = `@@spare-mac-file home.png ${Buffer.from('png').toString('base64')}`;
  const code = await spareMac.run(['sh', '-c', `echo passed; echo '${line}'; exit 3`],
    { cwd: dir, out, print: l => text.push(l), tool: tool(dir, 'exec "$@"') });
  assert.equal(code, 3);
  assert.deepEqual(text, ['passed']);
  assert.equal(fs.readFileSync(path.join(out, 'home.png'), 'utf8'), 'png');
});

test('no spare Mac set up, or one that goes away: the run happens here', posix, async t => {
  const dir = temp(t);
  for (const [use, says] of [[null, /no spare Mac set up/], [tool(dir, 'exit 255'), /went away/]]) {
    const text = [];
    assert.equal(await spareMac.run(['sh', '-c', 'echo ran; exit 1'], { cwd: dir, out: dir, print: l => text.push(l), tool: use }), 1);
    assert.match(text[0], says);
    assert.equal(text[1], 'ran');
  }
});

// ORCH-6981: every helper's working folder ends in /orch, so all of them shared one copy and stood in line for it.
test('the copy of a helper is named after its ticket folder, of any other worktree after its own folder', () => {
  const helper = id => path.join('/home', 'x', '.orch-work', '31864d0c', id, 'orch');
  assert.equal(spareMac.copyName(helper('t_2xpjd4')), 't_2xpjd4');
  assert.notEqual(spareMac.copyName(helper('t_1uq41z')), spareMac.copyName(helper('t_2xpjd4')));
  assert.equal(spareMac.copyName(path.join(path.dirname(helper('t_2xpjd4')), 'second')), 't_2xpjd4-second');
  assert.equal(spareMac.copyName(path.join('/home', 'x', 'wt', 'bud-295')), 'bud-295');
  assert.equal(spareMac.copyName(path.join('/home', 'x', 'orch')), 'orch');
});

test('extra-power gets the name of the working folder, and a name of the caller wins', posix, async t => {
  const dir = path.join(temp(t), 't_2xpjd4', 'orch');
  fs.mkdirSync(dir, { recursive: true });
  const use = path.join(dir, 'extra-power'), said = path.join(dir, 'said');
  fs.writeFileSync(use, `echo "$1 $2 $3 $4" > '${said}'\n`);
  for (const [more, name] of [[{}, 't_2xpjd4'], [{ name: 'story' }, 'story']]) {
    assert.equal(await spareMac.run(['true'], { cwd: dir, tool: use, ...more }), 0);
    assert.equal(fs.readFileSync(said, 'utf8').trim(), `run --name ${name} --`);
  }
});

test('a command that extra-power runs here knows it is not on the spare Mac', () => {
  assert.equal(spareMac.onSpareMac({}, 'desk'), false);
  assert.equal(spareMac.onSpareMac({ [spareMac.FROM]: 'desk' }, 'desk'), false);
  assert.equal(spareMac.onSpareMac({ [spareMac.FROM]: 'desk' }, 'spare'), true);
});

test('the pictures go to the folder asked for, else to a new one that is named at the end', async t => {
  const dir = path.join(temp(t), 'pics'), calls = [], log = [];
  const run = async (words, o) => { calls.push({ words, out: o.out }); return 0; };
  await spare.send(['--only', 'home'], dir, { run, log: l => log.push(l), env: { CLICKTHROUGH_LANES: '1' } });
  assert.deepEqual(calls[0].words, ['env', 'CLICKTHROUGH_LANES=1', 'node', 'workspace-addons/dashboard/clickthrough/run.cjs', '--only', 'home', '--out', dir]);
  assert.equal(calls[0].out, dir);
  await spare.send([], null, { run, log: l => log.push(l), env: {} });
  t.after(() => fs.rmdirSync(calls[1].out));
  assert.equal(log[1], `pictures: ${calls[1].out}`);
});

test('the demo workspace starts helpers on a busy computer too', () => {
  assert.equal(runEnv('/x').ORCH_NO_LOAD_HOLD, '1');
});

test('this computer is busy when more waits than it has processors', () => {
  assert.equal(spareMac.busy(24, 16), true);
  assert.equal(spareMac.busy(12, 16), false);
});

test('stopped from outside, nothing it started stays behind', posix, async t => {
  const dir = temp(t), pid = path.join(dir, 'pid');
  const code = `require(${JSON.stringify(path.join(spareMac.REPO, 'scripts', 'spare_mac.cjs'))})`
    + `.run(['true'], { cwd: ${JSON.stringify(dir)}, tool: ${JSON.stringify(tool(dir, `sleep 60 & echo $! > '${pid}'; wait; sleep 60`))} })`
    + '.then(c => process.exit(c))';
  const child = require('node:child_process').spawn(process.execPath, ['-e', code], { stdio: 'ignore' });
  const ended = new Promise(done => child.once('close', done));
  while (!fs.existsSync(pid) || !fs.readFileSync(pid, 'utf8').trim()) await new Promise(r => setTimeout(r, 20));
  child.kill('SIGTERM');
  assert.equal(await ended, 1);
  const sleeper = Number(fs.readFileSync(pid, 'utf8'));
  const alive = () => { try { process.kill(sleeper, 0); return true; } catch (e) { return false; } };
  for (let i = 0; i < 50 && alive(); i++) await new Promise(r => setTimeout(r, 20));
  assert.equal(alive(), false);
});

// Big runs go to a spare Mac by themselves (ORCH-4863): the light check, a whole test folder, the whole suite here.

/** A small checkout with the real scripts, stand-ins for uv and python that note where they ran, and a stand-in for
 *  extra-power: `on` runs the words in a copy without git history under another computer's name, `off` runs them here. */
function desk(t) {
  const dir = fs.realpathSync(temp(t)), repo = path.join(dir, 'repo'), bin = path.join(dir, 'bin'), log = path.join(dir, 'log');
  for (const d of ['scripts', 'brand/tests', 'workspace/tests', 'workspace-addons']) fs.mkdirSync(path.join(repo, d), { recursive: true });
  fs.mkdirSync(bin);
  for (const f of ['ci_light.py', 'spare_mac.cjs']) fs.copyFileSync(path.join(spareMac.REPO, 'scripts', f), path.join(repo, 'scripts', f));
  const script = (name, body) => fs.writeFileSync(path.join(bin, name), `#!/bin/sh\n${body}\n`, { mode: 0o755 });
  // uv run [options] python <words>: the light check runs for real, pytest is only noted
  script('uv', `while [ "$1" != python ]; do shift; done; shift\ncase "$1" in *ci_light.py) exec python3 "$@" ;; esac\nexec python "$@"`);
  script('python', `echo "$PWD $*" >> '${log}'\nexit "\${RED:-0}"`);
  const git = (...a) => assert.equal(spawnSync('git', ['-c', 'user.name=t', '-c', 'user.email=t@localhost', ...a], { cwd: repo }).status, 0);
  git('init', '-q'); git('add', '-A'); git('commit', '-qm', 'base');
  fs.writeFileSync(path.join(repo, 'brand', 'new.md'), 'x'); git('add', '-A'); git('commit', '-qm', 'change');
  const on = path.join(dir, 'on'), off = path.join(dir, 'off'), there = path.join(dir, 'there');
  fs.writeFileSync(on, `${OWN_WORDS}; shift 2; rm -rf '${there}'; cp -R '${repo}' '${there}'; rm -rf '${there}/.git'; cd '${there}' && exec env ${spareMac.FROM}=another-desk "$@"\n`);
  fs.writeFileSync(off, `${OWN_WORDS}; exec "$@"\n`);
  const env = { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH}` };
  for (const k of ['GITHUB_ACTIONS', 'EXTRA_POWER', spareMac.FROM]) delete env[k];
  const call = (mac, words, more = {}) => {
    fs.rmSync(log, { force: true });
    const r = spawnSync(process.execPath, ['scripts/spare_mac.cjs', ...words], { cwd: repo, encoding: 'utf8', env: { ...env, EXTRA_POWER_CMD: mac, ...more } });
    return { code: r.status, text: r.stdout + r.stderr, ran: fs.existsSync(log) ? fs.readFileSync(log, 'utf8').trim().split('\n') : [] };
  };
  return { repo, there, on, off, call };
}

test('the light check runs on the spare Mac, with the steps and the verdict it has here', posix, t => {
  const d = desk(t), words = ['light', '--base', 'HEAD~1'];
  const strip = (r, dir) => r.ran.map(l => l.replace(`${dir} `, ''));
  const there = d.call(d.on, words), here = d.call(d.on, words, { EXTRA_POWER: 'off' });
  assert.equal(there.code, 0, there.text);
  assert.equal(here.code, 0, here.text);
  assert.ok(there.ran.length >= 2 && there.ran.every(l => l.startsWith(`${d.there} `)), there.ran.join('\n'));
  assert.ok(here.ran.every(l => l.startsWith(`${d.repo} `)), here.ran.join('\n'));
  assert.deepEqual(strip(there, d.there), strip(here, d.repo));
  assert.match(there.text, /light step\(s\) green/);
  const red = d.call(d.on, words, { RED: '4' });
  assert.equal(red.code, 4);
  assert.equal(red.ran.length, 1);   // stopped at the first red one
  assert.match(red.text, /Light check red/);
});

test('with no spare Mac on, the light check and a whole folder are left to GitHub; named files run here', posix, t => {
  const d = desk(t);
  for (const words of [['light', '--base', 'HEAD~1'], ['pytest', 'workspace', 'tests'], ['pytest', 'workspace', '--part', '1/4']]) {
    const r = d.call(d.off, words);
    assert.equal(r.code, spareMac.NOT_RUN, r.text);
    assert.match(r.text, /NOT RUN: no spare Mac is on/);
    assert.deepEqual(r.ran, []);
  }
  const named = d.call(d.off, ['pytest', 'workspace', 'tests/test_x.py']);
  assert.equal(named.code, 0, named.text);
  assert.equal(named.ran.length, 1);
});

test('a busy computer without a spare Mac runs named files here once, and never starts the command again', posix, t => {
  const d = desk(t), dir = temp(t), count = path.join(dir, 'starts'), busy = path.join(dir, 'busy.js');
  // every start of the command is counted; the fourth one stops (the fault was a start without end)
  fs.writeFileSync(busy, `const fs = require('fs'); require('os').loadavg = () => [999, 999, 999];
if (String(process.argv[1]).endsWith('spare_mac.cjs')) { fs.appendFileSync(${JSON.stringify(count)}, 'x'); if (fs.readFileSync(${JSON.stringify(count)}, 'utf8').length > 3) process.exit(99); }`);
  for (const more of [{ EXTRA_POWER: 'off' }, { GITHUB_ACTIONS: 'true' }]) {
    fs.rmSync(count, { force: true });
    const r = d.call(d.on, ['pytest', 'workspace', 'tests/test_x.py'], { ...more, NODE_OPTIONS: `--require ${busy}` });
    assert.equal(r.code, 0, r.text);
    assert.equal(fs.readFileSync(count, 'utf8'), 'x', r.text);
    assert.deepEqual(r.ran, [`${path.join(d.repo, 'workspace')} -m pytest -q -n 2 tests/test_x.py`]);
  }
});

test('a whole folder goes to the spare Mac by itself', posix, t => {
  const d = desk(t), r = d.call(d.on, ['pytest', 'workspace', 'tests']);
  assert.equal(r.code, 0, r.text);
  assert.deepEqual(r.ran, [`${path.join(d.there, 'workspace')} -m pytest -q -n 4 tests`]);
});

test('a click-through run without --only goes to the spare Mac by itself, and not here when none is on', posix, t => {
  const dir = temp(t), env = { ...process.env, EXTRA_POWER_CMD: tool(dir, 'echo "sent $*"') };
  for (const k of ['GITHUB_ACTIONS', 'EXTRA_POWER', 'CLICKTHROUGH_LANES', spareMac.FROM]) delete env[k];
  const call = (...words) => spawnSync(process.execPath, [path.join(spareMac.REPO, 'workspace-addons/dashboard/clickthrough/run.cjs'), ...words, '--out', dir], { encoding: 'utf8', env });
  for (const words of [[], ['--part', '1/4']]) {
    const r = call(...words);
    assert.equal(r.status, 0, r.stderr);
    assert.match(r.stdout, new RegExp(`sent env .*clickthrough/run.cjs ${words.map(w => `${w} `).join('')}--out`));
  }
  tool(dir, 'exec "$@"');
  const r = call();
  assert.equal(r.status, spareMac.NOT_RUN, r.stdout + r.stderr);
  assert.match(r.stderr, /NOT RUN/);
});

test('where a run happens', () => {
  const at = (big, o = {}) => spareMac.place({ big, env: {}, host: 'desk', tool: '/x', ...o });
  assert.equal(at(true), 'there');
  assert.equal(at(false), 'here');
  assert.equal(at(false, { asked: true }), 'there');
  assert.equal(at(true, { tool: null }), 'here');   // no spare Macs set up, a GitHub job, EXTRA_POWER=off
  assert.equal(at(true, { env: { [spareMac.FROM]: 'desk' } }), 'left');
  assert.equal(at(false, { env: { [spareMac.FROM]: 'desk' } }), 'here');
  assert.equal(at(true, { env: { [spareMac.FROM]: 'other' } }), 'here');
  for (const env of [{ EXTRA_POWER: 'off' }, { GITHUB_ACTIONS: 'true' }]) assert.equal(spareMac.extraPower({ ...env, EXTRA_POWER_CMD: __filename }), null);
  assert.equal(spareMac.extraPower({ EXTRA_POWER_CMD: __filename }), __filename);
});

test('a big run whose spare Mac goes away does not start again here', posix, async t => {
  const dir = temp(t), text = [];
  assert.equal(await spareMac.run(['sh', '-c', 'echo ran'], { cwd: dir, out: dir, print: l => text.push(l), tool: tool(dir, 'exit 255'), big: true }), spareMac.NOT_RUN);
  assert.equal(text.length, 1);
  assert.match(text[0], /NOT FINISHED/);
});

test('a whole folder is told from named test files', () => {
  const whole = (...w) => spareMac.wholeFolder('workspace', w);
  for (const w of [[], ['tests'], ['tests/'], ['-q'], ['tests', '-k', 'x.py'], ['tests', '--ignore', 'tests/test_x.py'], ['--part=1/4', 'tests/test_x.py']]) assert.equal(whole(...w), true, w.join(' '));
  for (const w of [['tests/test_x.py'], ['tests/test_x.py::test_a', '-k', 'tests'], ['-n', '2', 'tests/test_x.py']]) assert.equal(whole(...w), false, w.join(' '));
});

// ORCH-5343: the browser on a spare Mac belongs to its admin. `playwright install chromium` stopped there at its lock
// file (EACCES) although the browser was in place, so no click-through ever started.
test('the browser is not installed again when it is already there', t => {
  const repo = temp(t), there = path.join(repo, 'browsers', 'chromium-1'), version = spare.pinned();
  const pw = path.join(repo, 'node_modules', '.playwright', version, 'node_modules', 'playwright');
  fs.mkdirSync(path.join(repo, '.github', 'actions', 'playwright-chromium'), { recursive: true });
  fs.copyFileSync(path.join(spareMac.REPO, '.github', 'actions', 'playwright-chromium', 'action.yml'),
    path.join(repo, '.github', 'actions', 'playwright-chromium', 'action.yml'));
  fs.mkdirSync(pw, { recursive: true });
  fs.writeFileSync(path.join(pw, 'package.json'), '{}');
  // a stand-in for Playwright's command: says where the browser goes, and fails like the admin's folder does
  fs.writeFileSync(path.join(pw, 'cli.js'), `
    const fs = require('node:fs');
    fs.appendFileSync(${JSON.stringify(path.join(repo, 'calls'))}, process.argv.slice(2).join(' ') + '\\n');
    if (process.argv.includes('--dry-run')) console.log('browser: chromium\\n  Install location:    ' + ${JSON.stringify(there)} + '\\n  Download url: x');
    else { console.error('EACCES: permission denied, mkdir __dirlock'); process.exit(1); }`);
  const calls = () => fs.readFileSync(path.join(repo, 'calls'), 'utf8').trim().split('\n');
  const before = process.env.PW_DIR;
  t.after(() => { if (before === undefined) delete process.env.PW_DIR; else process.env.PW_DIR = before; });

  fs.mkdirSync(there, { recursive: true });
  assert.equal(spare.prepare(repo), path.join(repo, spare.PICTURES));
  assert.deepEqual(calls(), ['install --dry-run chromium']);
  assert.equal(process.env.PW_DIR, path.dirname(pw));

  fs.rmSync(there, { recursive: true });   // a missing browser is still installed (and its failure is not hidden)
  assert.throws(() => spare.prepare(repo));
  assert.deepEqual(calls().slice(1), ['install --dry-run chromium', 'install chromium']);
});

test('"there" means every folder Playwright names, and at least one', () => {
  const plan = 'browser: chromium version 1\n  Install location:    /b/chromium-1\n  Download url: u\n\n'
    + 'browser: ffmpeg\n  Install location:    /b/ffmpeg-1\n';
  assert.equal(spare.browserThere(plan, () => true), true);
  assert.equal(spare.browserThere(plan, f => f === '/b/chromium-1'), false);
  assert.equal(spare.browserThere('', () => true), false);
});

// Issue 6180: `extra-power run -- node .../run.cjs` copies the checkout without .git, and orch knew no newest commit
test('a copy without git history gets a commit of its own, a checkout is left alone', t => {
  const repo = temp(t), git = (...a) => spawnSync('git', ['-C', repo, ...a], { encoding: 'utf8' });
  fs.writeFileSync(path.join(repo, 'a.txt'), 'a');
  spareMac.gitIfNone(repo);
  const made = git('rev-parse', '--verify', 'HEAD');
  assert.equal(made.status, 0, made.stderr);
  assert.equal(git('ls-files').stdout.trim(), 'a.txt');
  fs.writeFileSync(path.join(repo, 'b.txt'), 'b');
  spareMac.gitIfNone(repo);
  assert.equal(git('rev-parse', 'HEAD').stdout, made.stdout);
  assert.equal(git('ls-files').stdout.trim(), 'a.txt', 'nothing is added to a checkout');
  const tree = temp(t);   // a worktree: .git is a file
  fs.writeFileSync(path.join(tree, '.git'), 'gitdir: /elsewhere\n');
  spareMac.gitIfNone(tree);
  assert.equal(fs.readFileSync(path.join(tree, '.git'), 'utf8'), 'gitdir: /elsewhere\n');
});
