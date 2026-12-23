// The click-throughs and tests on a spare Mac (ORCH-4789): one option instead of a script copied by hand.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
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
/** A stand-in for extra-power: `run -- <words>`, body decides what happens with them. */
const tool = (dir, body) => { const f = path.join(dir, 'extra-power'); fs.writeFileSync(f, `shift 2\n${body}\n`); return f; };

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
