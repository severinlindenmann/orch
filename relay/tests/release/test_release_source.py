"""A release (and so the version servers offer as an update) only comes from a commit already on develop or main."""
from pathlib import Path
import os
import subprocess
import tempfile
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

    def test_both_release_workflows_check_before_publishing(self):
        for svc in ('relay', 'publish'):
            text = (ROOT / f'.github/workflows/{svc}-release.yml').read_text()
            check = text.index('sh relay/deploy/release-source.sh "$GITHUB_REPOSITORY" "$GITHUB_SHA"')
            self.assertLess(check, text.index('gh release create "$TAG"'), svc)
            self.assertLess(check, text.index(f'gh release upload {svc}-latest'), svc)
            self.assertGreater(check, text.index('\n  release:\n'), svc)


if __name__ == '__main__':
    unittest.main()
