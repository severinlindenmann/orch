"""A release (and so the version servers offer as an update) only comes from a commit already on develop or main."""
from pathlib import Path
import os
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'relay/deploy/release-source.sh'
SHA = 'a' * 40
# gh api repos/<repo>/compare/<branch>...<sha> --jq .status -> the status set for that branch
FAKE_GH = '''#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$2" in
    */compare/develop...*) s=$FAKE_DEVELOP ;;
    */compare/main...*) s=$FAKE_MAIN ;;
    *) exit 9 ;;
esac
[ "$s" = error ] && { echo 'HTTP 404' >&2; exit 1; }
echo "$s"
'''
DEVELOP_SHA = 'd' * 40
# the calls of the workflow step: develop's head, develop's copy of the check, then the check's own compare calls
FAKE_GH_DEVELOP = FAKE_GH.replace('case "$2" in', '''case "$2" in
    */git/ref/heads/develop) echo ''' + DEVELOP_SHA + '''; exit 0 ;;
    */contents/relay/deploy/release-source.sh\\?ref=*) [ -n "$FAKE_SCRIPT" ] || { echo 'HTTP 404' >&2; exit 1; }
        cat "$FAKE_SCRIPT"; exit 0 ;;''')


class ReleaseSourceTest(unittest.TestCase):
    def run_check(self, develop, main, repo='severinlindenmann/orch', sha=SHA):
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp) / 'gh'
            gh.write_text(FAKE_GH)
            gh.chmod(0o755)
            log = Path(tmp) / 'log'
            env = {**os.environ, 'PATH': f'{tmp}:/usr/bin:/bin', 'FAKE_LOG': str(log),
                   'FAKE_DEVELOP': develop, 'FAKE_MAIN': main}
            r = subprocess.run(['sh', str(SCRIPT), repo, sha], env=env, capture_output=True, text=True)
            return r, (log.read_text() if log.exists() else '')

    def test_a_commit_on_develop_or_main_may_be_released(self):
        for develop, main in [('behind', 'error'), ('identical', 'diverged'), ('diverged', 'behind'),
                              ('ahead', 'identical')]:
            r, _ = self.run_check(develop, main)
            self.assertEqual(r.returncode, 0, (develop, main, r.stderr))

    def test_a_commit_on_neither_branch_stops_the_release(self):
        for develop, main in [('ahead', 'ahead'), ('diverged', 'diverged'), ('error', 'error'), ('', '')]:
            r, calls = self.run_check(develop, main)
            self.assertEqual(r.returncode, 1, (develop, main))
            self.assertIn('not on develop or main', r.stderr)
            self.assertIn(f'repos/severinlindenmann/orch/compare/develop...{SHA}', calls)
            self.assertIn(f'repos/severinlindenmann/orch/compare/main...{SHA}', calls)

    def test_odd_input_never_reaches_the_api(self):
        for repo, sha in [('severinlindenmann/orch', 'a' * 8), ('severinlindenmann/orch', SHA + ';id'),
                          ('../x', SHA), ('a/b/compare/x', SHA), ('severinlindenmann/orch $(id)', SHA)]:
            r, calls = self.run_check('behind', 'behind', repo, sha)
            self.assertEqual((r.returncode, calls), (1, ''), (repo, sha))

    def check_step(self, svc):
        """The run block of the "Check the tagged commit is reviewed" step, as the workflow has it."""
        text = (ROOT / f'.github/workflows/{svc}-release.yml').read_text()
        step = text[text.index('      - name: Check the tagged commit is reviewed\n'):]
        step = step[:step.index('\n      - ', 1)]
        run = step[step.index('        run:') + len('        run:'):]
        if run.lstrip(' ').startswith('|'):
            run = textwrap.dedent(run.split('\n', 1)[1])
        return text, run.strip() + '\n'

    def test_both_release_workflows_check_before_publishing(self):
        for svc in ('relay', 'publish'):
            text, _ = self.check_step(svc)
            check = text.index('- name: Check the tagged commit is reviewed')
            self.assertLess(check, text.index('gh release create "$TAG"'), svc)
            self.assertLess(check, text.index(f'gh release upload {svc}-latest'), svc)
            self.assertGreater(check, text.index('\n  release:\n'), svc)

    def test_the_check_is_not_read_from_the_tagged_commit(self):
        # ORCH-5163: the tagged commit's own copy of the check says yes to everything; develop's copy must decide
        for svc in ('relay', 'publish'):
            _, run = self.check_step(svc)
            self.assertNotRegex(run, r'(^|[\s;&|(])(sh |\./)?relay/deploy/release-source\.sh', svc)
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                tagged = tmp / 'tagged/relay/deploy'
                tagged.mkdir(parents=True)
                (tagged / 'release-source.sh').write_text('#!/bin/sh\necho "Commit is on develop."\nexit 0\n')
                (tmp / 'runner').mkdir()
                (tmp / 'bin').mkdir()
                gh = tmp / 'bin/gh'
                gh.write_text(FAKE_GH_DEVELOP)
                gh.chmod(0o755)
                env = {**os.environ, 'PATH': f'{tmp}/bin:/usr/bin:/bin', 'FAKE_LOG': str(tmp / 'log'),
                       'FAKE_SCRIPT': str(SCRIPT), 'RUNNER_TEMP': str(tmp / 'runner'),
                       'GITHUB_REPOSITORY': 'severinlindenmann/orch', 'GITHUB_SHA': SHA}
                for status, code in (('diverged', 1), ('behind', 0)):
                    r = subprocess.run(['bash', '-e', '-c', run], cwd=tmp / 'tagged', capture_output=True, text=True,
                                       env={**env, 'FAKE_DEVELOP': status, 'FAKE_MAIN': 'diverged'})
                    self.assertEqual(r.returncode, code, (svc, status, r.stdout, r.stderr))
                calls = (tmp / 'log').read_text()
                self.assertIn(f'contents/relay/deploy/release-source.sh?ref={DEVELOP_SHA}', calls, svc)
                # develop's copy cannot be read: the release stops, it never falls back to the tagged copy
                r = subprocess.run(['bash', '-e', '-c', run], cwd=tmp / 'tagged', capture_output=True, text=True,
                                   env={**env, 'FAKE_DEVELOP': 'behind', 'FAKE_MAIN': 'behind', 'FAKE_SCRIPT': ''})
                self.assertNotEqual(r.returncode, 0, svc)


if __name__ == '__main__':
    unittest.main()
