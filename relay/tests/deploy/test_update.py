"""Run the real update command against a temporary filesystem, a folder standing in for GitHub and a mocked service."""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = 'https://github.com/severinlindenmann/orch/releases/download/'
PORTS = {'relay': '8103', 'publish': '8102'}

MOCKS = {
    'id': 'echo "${FAKE_UID:-0}"\n',
    'uname': 'echo "${FAKE_ARCH:-x86_64}"\n',
    'sleep': 'exit 0\n',
    'timeout': 'shift\nexec "$@"\n',
    # setsid -w runuser -u <user> -- <command...>: note who ran it and whether it had a terminal's input
    'setsid': 'shift\nexec "$@"\n',
    'runuser': 'echo "$2 $([ -t 0 ] && echo terminal || echo no-input)" >> "$FAKE_LOG/runuser"\nshift 3\nexec "$@"\n',
    # "restart" starts whatever program is installed now
    'systemctl': '''echo "$*" >> "$FAKE_LOG/systemctl"
[ -z "${FAKE_RESTART_FAILS:-}" ] || exit 1
[ "$1" = restart ] && cp "$FAKE_ROOT/opt/orch/bin/$2" "$FAKE_ROOT/running-$2"
# a closed terminal or Ctrl-C in the middle of the swap
[ -z "${FAKE_SIGNAL_AT_RESTART:-}" ] || kill -s "$FAKE_SIGNAL_AT_RESTART" "$PPID"
exit 0
''',
    # GitHub is a folder; /health asks the "running" program
    'curl': '''echo "$*" >> "$FAKE_LOG/curl"
out=''
while [ "$#" -gt 1 ]; do
    [ "$1" = --output ] && out=$2
    shift
done
case "$1" in
    %s*)
        file="$FAKE_GITHUB/${1#%s}"
        case "$1" in *-linux-*) [ -z "${FAKE_SIGNAL_AT_DOWNLOAD:-}" ] || { kill -s "$FAKE_SIGNAL_AT_DOWNLOAD" "$PPID"; /bin/sleep 1; } ;; esac
        [ -f "$file" ] || { echo "curl: (22) The requested URL returned error: 404" >&2; exit 22; }
        cp "$file" "$out" ;;
    http://*/health)
        echo "$1" >> "$FAKE_LOG/health"
        for program in "$FAKE_ROOT"/running-*; do [ -f "$program" ] && sh "$program" --health; done
        exit 0 ;;
    *) echo "curl: unexpected address $1" >&2; exit 7 ;;
esac
''' % (SOURCE, SOURCE),
}


def program(name, version, commit, healthy=True):
    health = f'echo "ok {commit}"' if healthy else 'exit 1'
    return (f'#!/bin/sh\n[ "$1" = --version ] && echo "{name} {version} ({commit})"\n'
            f'[ "$1" = --health ] && {health}\nexit 0\n')


def versions_file(service, version, commit, sums):
    lines = [f'  "service": "{service}"', f'  "version": "{version}"', f'  "commit": "{commit}"']
    lines += [f'  "sha256_{arch}": "{digest}"' for arch, digest in sums.items()]
    return '{\n' + ',\n'.join(lines) + '\n}\n'


class Server:
    """One temporary server with orch-<service> 0.1.0 installed and running."""

    def __init__(self, test, service='relay', deploy=None):
        self.service, self.name = service, f'orch-{service}'
        self.root = Path(tempfile.mkdtemp(prefix='orch-update-'))
        test.addCleanup(shutil.rmtree, self.root, True)
        for folder in ('opt/orch/bin', f'etc/{self.name}', 'var/lib', 'run', 'commands', 'log', 'github'):
            (self.root / folder).mkdir(parents=True)
        self.bin = self.root / 'opt/orch/bin' / self.name
        self.old = program(self.name, '0.1.0', '11111111')
        self.bin.write_text(self.old)
        self.bin.chmod(0o755)
        (self.root / f'running-{self.name}').write_text(self.old)
        for command, body in MOCKS.items():
            mock = self.root / 'commands' / command
            mock.write_text('#!/bin/sh\n' + body)
            mock.chmod(0o755)
        if not shutil.which('sha256sum'):  # macOS
            mock = self.root / 'commands/sha256sum'
            mock.write_text('#!/bin/sh\nexec shasum -a 256 "$@"\n')
            mock.chmod(0o755)
        if not shutil.which('flock'):  # macOS: the same kernel lock on the script's descriptor 9
            mock = self.root / 'commands/flock'
            mock.write_text('#!/bin/sh\nexec /usr/bin/python3 -c "import fcntl, sys\ntry: fcntl.flock(9, fcntl.LOCK_EX | '
                            'fcntl.LOCK_NB)\nexcept OSError: sys.exit(1)"\n')
            mock.chmod(0o755)
        script = (ROOT / (deploy or service) / 'deploy/orch-server-update').read_text()
        assert 'PATH=/usr/sbin:/usr/bin:/sbin:/bin\n' in script
        script = script.replace('PATH=/usr/sbin:/usr/bin:/sbin:/bin\n', f'PATH={self.root}/commands:/usr/bin:/bin\n')
        for prefix in ('/etc/', '/opt/', '/var/lib/', '/run/'):
            script = script.replace(prefix, str(self.root) + prefix)
        self.script = self.root / 'orch-server-update'
        self.script.write_text(script)
        self.state = self.root / 'var/lib/orch-update' / f'{service}.json'
        self.lock = self.root / 'run/orch-server-update.lock'

    def release(self, version='0.2.0', commit='22222222', arch='x86_64', healthy=True, says=None, sums=None):
        """Publish a version on the stand-in GitHub; returns the new program's text."""
        new = program(self.name, says or version, commit, healthy)
        folder = self.root / 'github' / f'{self.service}-v{version}'
        folder.mkdir(exist_ok=True)
        (folder / f'{self.name}-linux-{arch}').write_text(new)
        latest = self.root / 'github' / f'{self.service}-latest'
        latest.mkdir(exist_ok=True)
        sums = sums or {arch: hashlib.sha256(new.encode()).hexdigest()}
        (latest / f'{self.service}-latest.json').write_text(versions_file(self.service, version, commit, sums))
        return new

    def run(self, *args, **env):
        env = {'HOME': str(self.root), 'FAKE_ROOT': str(self.root), 'FAKE_LOG': str(self.root / 'log'),
               'FAKE_GITHUB': str(self.root / 'github'), 'PATH': '/nonexistent', **env}
        return subprocess.run(['/bin/sh', str(self.script), self.service, *args], env=env, text=True,
                              capture_output=True)

    def log(self, name):
        path = self.root / 'log' / name
        return path.read_text() if path.exists() else ''

    def leftovers(self):
        return [p.name for p in (self.root / 'opt/orch/bin').iterdir() if p.name.startswith('.update')]


class UpdateTest(unittest.TestCase):
    def assert_unchanged(self, server, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(server.bin.read_text(), server.old)
        self.assertEqual(server.log('systemctl'), '')
        self.assertEqual(server.leftovers(), [])

    def test_both_copies_are_the_same_file(self):
        self.assertEqual((ROOT / 'relay/deploy/orch-server-update').read_bytes(),
                         (ROOT / 'publish/deploy/orch-server-update').read_bytes())

    def test_update_swaps_keeps_the_old_program_and_waits_for_the_new_version(self):
        for service in ('relay', 'publish'):
            for arch in ('x86_64', 'aarch64'):
                with self.subTest(service=service, arch=arch):
                    server = Server(self, service)
                    new = server.release(arch=arch)
                    result = server.run(FAKE_ARCH=arch)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(server.bin.read_text(), new)
                    self.assertEqual(server.bin.stat().st_mode & 0o777, 0o755)
                    self.assertEqual(Path(f'{server.bin}.previous').read_text(), server.old)
                    self.assertEqual(server.log('systemctl'), f'restart orch-{service}\n')
                    self.assertIn(f'127.0.0.1:{PORTS[service]}/health', server.log('health'))
                    self.assertIn(f'orch-{service} is now 0.2.0 (22222222)', result.stdout)
                    self.assertIn('"latest": "0.2.0"', server.state.read_text())
                    self.assertEqual(server.leftovers(), [])
                    # every download is HTTPS only with limits, and no program from the network runs as root
                    downloads = [line for line in server.log('curl').splitlines() if SOURCE in line]
                    self.assertEqual(len(downloads), 2)
                    for line in downloads:
                        self.assertIn('--proto =https --proto-redir =https', line)
                        self.assertIn('--max-time', line)
                        self.assertIn('--max-filesize', line)
                    # ... and that program gets no terminal to type into
                    self.assertEqual(set(server.log('runuser').splitlines()), {f'orch-{service} no-input'})

    def test_health_address_comes_from_the_settings_file(self):
        server = Server(self)
        server.release()
        (server.root / 'etc/orch-relay/env').write_text('OTHER=1\nORCH_RELAY_LISTEN="127.0.0.1:9000"\n')
        self.assertEqual(server.run().returncode, 0)
        self.assertIn('http://127.0.0.1:9000/health', server.log('health'))
        other = Server(self)
        other.release()
        (other.root / 'etc/orch-relay/env').write_text('ORCH_RELAY_LISTEN=127.0.0.1:9000/$(touch x)\n')
        result = other.run()
        self.assert_unchanged(other, result)
        self.assertIn('listen address', result.stderr)

    def test_settings_file_that_is_a_link_is_not_read(self):
        # the settings folder belongs to the service user, the update runs as root
        server = Server(self)
        server.release()
        elsewhere = server.root / 'elsewhere'
        elsewhere.write_text('ORCH_RELAY_LISTEN=127.0.0.1:9999\n')
        (server.root / 'etc/orch-relay/env').symlink_to(elsewhere)
        self.assertEqual(server.run().returncode, 0)
        self.assertIn('http://127.0.0.1:8103/health', server.log('health'))
        self.assertNotIn('9999', server.log('health'))
        self.assertIn('--globoff', server.log('curl'))

    def test_closed_terminal_during_the_swap_still_ends_in_a_whole_state(self):
        for signal in ('HUP', 'TERM', 'INT'):
            for healthy in (True, False):
                with self.subTest(signal=signal, healthy=healthy):
                    server = Server(self)
                    new = server.release(healthy=healthy)
                    result = server.run(FAKE_SIGNAL_AT_RESTART=signal)
                    self.assertEqual(result.returncode, 0 if healthy else 1, result.stderr)
                    self.assertEqual(server.bin.read_text(), new if healthy else server.old)
                    self.assertEqual((server.root / 'running-orch-relay').read_text(), new if healthy else server.old)
                    self.assertEqual(server.leftovers(), [])

    def test_stopped_before_the_swap_changes_nothing(self):
        for signal in ('HUP', 'TERM', 'INT'):
            with self.subTest(signal=signal):
                server = Server(self)
                server.release()
                result = server.run(FAKE_SIGNAL_AT_DOWNLOAD=signal)
                self.assert_unchanged(server, result)
                self.assertFalse(Path(f'{server.bin}.previous').exists())
                # and the next run is not blocked by what the stopped one left
                self.assertEqual(server.run().returncode, 0)

    def test_check_only_notes_the_newer_version(self):
        server = Server(self)
        server.release()
        result = server.run('--check', FAKE_UID='1000')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('0.2.0 is available', result.stdout)
        self.assertIn('orch-server-update relay', result.stdout)
        self.assertIn('"latest": "0.2.0"', server.state.read_text())
        self.assertEqual(server.state.stat().st_mode & 0o777, 0o644)
        self.assertEqual(server.bin.read_text(), server.old)
        self.assertEqual(server.log('systemctl'), '')
        self.assertFalse(Path(f'{server.bin}.previous').exists())

    @unittest.skipIf(os.geteuid() == 0, 'root writes into any folder')
    def test_check_by_a_user_answers_when_the_note_folder_is_roots(self):
        # found on orch-edge (ORCH-3049 c6): the folder belongs to root, and a user's --check died on chmod
        server = Server(self)
        folder = server.state.parent.parent  # var/lib: the user can neither make nor change the note folder
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        server.release()
        newer = server.run('--check', FAKE_UID='1000')
        server.release(version='0.1.0', commit='11111111')
        same = server.run('--check', FAKE_UID='1000')
        for result, answer in ((newer, '0.2.0 is available'), (same, 'is the newest version')):
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertIn(answer, result.stdout)
        self.assertEqual(list(folder.iterdir()), [])
        self.assertEqual(server.bin.read_text(), server.old)

    def test_same_or_older_version_is_never_installed(self):
        for version in ('0.1.0', '0.0.9'):
            for args in ((), ('--check',)):
                with self.subTest(version=version, args=args):
                    server = Server(self)
                    server.release(version=version)
                    result = server.run(*args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('newest version', result.stdout)
                    self.assertEqual(server.bin.read_text(), server.old)
                    self.assertEqual(server.log('systemctl'), '')

    def test_versions_compare_as_numbers(self):
        server = Server(self)
        server.release(version='0.10.0')
        self.assertIn('0.10.0 is available', server.run('--check').stdout)

    def test_wrong_checksum_changes_nothing(self):
        server = Server(self)
        server.release(sums={'x86_64': 'a' * 64})
        result = server.run()
        self.assert_unchanged(server, result)
        self.assertIn('checksum', result.stderr)

    def test_a_download_that_is_another_version_changes_nothing(self):
        server = Server(self)
        server.release(says='0.3.0')
        result = server.run()
        self.assert_unchanged(server, result)
        self.assertIn('does not run here', result.stderr)

    def test_new_version_that_does_not_answer_is_rolled_back(self):
        for case in ('silent', 'restart fails'):
            with self.subTest(case=case):
                server = Server(self)
                server.release(healthy=case != 'silent')
                env = {'FAKE_RESTART_FAILS': '1'} if case == 'restart fails' else {}
                result = server.run(**env)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertEqual(server.bin.read_text(), server.old)
                self.assertEqual(server.log('systemctl'), 'restart orch-relay\n' * 2)
                self.assertIn('old program back', result.stdout)
                self.assertIn('journalctl -u orch-relay', result.stderr)
                self.assertFalse(server.state.exists())
                self.assertEqual(server.leftovers(), [])

    def test_old_version_still_answering_does_not_count_as_updated(self):
        # the restart "worked" but the old process kept running: /health still names the old commit
        server = Server(self)
        server.release()
        mock = server.root / 'commands/systemctl'
        mock.write_text('#!/bin/sh\necho "$*" >> "$FAKE_LOG/systemctl"\nexit 0\n')
        result = server.run()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(server.bin.read_text(), server.old)
        self.assertIn('old version is running again', result.stderr)

    def test_bad_versions_files_are_refused(self):
        good = hashlib.sha256(b'x').hexdigest()
        bad = [
            versions_file('relay', '0.2.0; touch /tmp/x', '22222222', {'x86_64': good}),
            versions_file('relay', '0.2', '22222222', {'x86_64': good}),
            versions_file('relay', '0.2.0', '../../etc', {'x86_64': good}),
            versions_file('relay', '0.2.0', '22222222', {'x86_64': good.upper()}),
            versions_file('relay', '0.2.0', '22222222', {'x86_64': good[:40]}),
            versions_file('relay', '0.2.0', '22222222', {'aarch64': good}),
            versions_file('relay', '0.2.0', '22222222', {'x86_64': good}).replace('\n', '\r\n'),
            '{"version": "0.2.0", "commit": "22222222", "sha256_x86_64": "%s"}\n' % good,
            '<html>Not Found</html>\n',
            '',
        ]
        for text in bad:
            for args in ((), ('--check',)):
                with self.subTest(text=text, args=args):
                    server = Server(self)
                    server.release()
                    (server.root / 'github/relay-latest/relay-latest.json').write_text(text)
                    result = server.run(*args)
                    self.assert_unchanged(server, result)
                    self.assertIn('not as expected', result.stderr)
                    self.assertFalse(server.state.exists())

    def test_github_not_reachable_keeps_the_last_answer(self):
        server = Server(self)
        server.release()
        self.assertEqual(server.run('--check').returncode, 0)
        before = server.state.read_text()
        shutil.rmtree(server.root / 'github/relay-latest')
        for args in ((), ('--check',)):
            result = server.run(*args)
            self.assert_unchanged(server, result)
            self.assertIn('Try again later', result.stderr)
            self.assertEqual(server.state.read_text(), before)

    def test_only_root_installs(self):
        server = Server(self)
        server.release()
        result = server.run(FAKE_UID='1000')
        self.assert_unchanged(server, result)
        self.assertIn('as root', result.stderr)

    def test_one_update_at_a_time(self):
        server = Server(self)
        server.release()
        with open(server.lock, 'w') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result = server.run()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Another update is running', result.stderr)
            self.assertEqual(server.bin.read_text(), server.old)
            self.assertEqual(server.log('systemctl'), '')
            # looking is still possible while an update runs
            self.assertEqual(server.run('--check').returncode, 0)
        # the lock file stays, the lock itself went with its holder: nothing to clean up by hand
        self.assertTrue(server.lock.exists())
        self.assertEqual(server.run().returncode, 0)

    def test_unknown_processor_service_and_arguments(self):
        server = Server(self)
        server.release()
        self.assert_unchanged(server, server.run(FAKE_ARCH='riscv64'))
        self.assert_unchanged(server, server.run('--force'))
        self.assert_unchanged(server, server.run('--check', 'extra'))
        server.service = 'other'
        self.assertIn('Usage', server.run().stderr)

    def test_versions_file_from_the_release_is_what_the_update_reads(self):
        for service in ('relay', 'publish'):
            with self.subTest(service=service):
                server = Server(self, service)
                new = server.release()
                sums = server.root / 'sums'
                sums.mkdir()
                for arch in ('x86_64', 'aarch64'):
                    digest = hashlib.sha256(new.encode()).hexdigest()
                    (sums / f'orch-{service}-linux-{arch}.sha256').write_text(f'{digest}  orch-{service}-linux-{arch}\n')
                made = subprocess.run(['sh', str(ROOT / 'relay/deploy/versions-file.sh'), service, '0.2.0', '22222222',
                                       str(sums)], text=True, capture_output=True, check=True).stdout
                (server.root / f'github/{service}-latest/{service}-latest.json').write_text(made)
                deploy = ROOT / service / 'deploy'
                for name, file in (('service_file', f'orch-{service}.service'), ('update_command', 'orch-server-update')):
                    digest = hashlib.sha256((deploy / file).read_bytes()).hexdigest()
                    self.assertIn(f'"sha256_{name}": "{digest}"', made)
                result = server.run()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(server.bin.read_text(), new)

    def with_deploy_files(self, server, unit='[Service]\nnew=1\n', command='#!/bin/sh\n# new\n'):
        """The release names the checksums of its service file and update command (versions-file.sh, ORCH-5187)."""
        latest = server.root / 'github' / f'{server.service}-latest' / f'{server.service}-latest.json'
        text = latest.read_text().rstrip().removesuffix('}').rstrip()
        text += f',\n  "sha256_service_file": "{hashlib.sha256(unit.encode()).hexdigest()}"'
        text += f',\n  "sha256_update_command": "{hashlib.sha256(command.encode()).hexdigest()}"\n}}\n'
        latest.write_text(text)
        installed = server.root / 'etc/systemd/system' / f'{server.name}.service'
        installed.parent.mkdir(parents=True, exist_ok=True)
        installed.write_text(unit)
        own = server.root / 'opt/orch/bin/orch-server-update'
        own.write_text(command)
        return installed, own

    def test_says_when_the_service_file_or_the_update_command_is_not_the_releases(self):
        """ORCH-5187 (B3): an update replaces the program only, and nothing said that the rest stayed old."""
        for service in ('relay', 'publish'):
            for stale in ('unit', 'command', 'both'):
                with self.subTest(service=service, stale=stale):
                    server = Server(self, service)
                    server.release()
                    unit, command = self.with_deploy_files(server)
                    if stale != 'command':
                        unit.write_text('[Service]\nold=1\n')
                    if stale != 'unit':
                        command.write_text('#!/bin/sh\n# old\n')
                    before = unit.read_text(), command.read_text()
                    updated = server.run()  # right after an update, and at every later look
                    looked = server.run('--check', FAKE_UID='1000')
                    for result in (updated, looked):
                        self.assertEqual((result.returncode, result.stderr), (0, ''))
                        line = [x for x in result.stdout.splitlines() if 'sha256sum --check' in x]
                        self.assertEqual(len(line), 1, result.stdout)
                        tar = f'{service}-deploy-{service}-v0.2.0.tar.gz'
                        self.assertIn(f'{SOURCE}{service}-v0.2.0/{tar}', line[0])
                        self.assertEqual(str(unit) in result.stdout, stale != 'command')
                        self.assertEqual(f'restart {server.name}' in line[0], stale != 'command')
                        self.assertEqual(f'install -m 0755 deploy/orch-server-update {command}' in line[0], stale != 'unit')
                        self.assertEqual(subprocess.run(['sh', '-n', '-c', line[0]]).returncode, 0)
                    self.assertEqual((unit.read_text(), command.read_text()), before)  # it only says so

    def test_says_nothing_about_the_deploy_files_when_there_is_nothing_to_do(self):
        def quiet(server, *args):
            result = server.run(*args)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertNotIn('sha256sum --check', result.stdout)

        server = Server(self)
        server.release()
        unit, _ = self.with_deploy_files(server)
        quiet(server)  # both are the release's
        unit.unlink()  # a service file kept somewhere else is the admin's own
        quiet(server, '--check')
        old = Server(self)
        old.release()
        unit, _ = self.with_deploy_files(old)
        unit.write_text('old')
        quiet(old, '--check')  # a newer program waits: first the update, then its files
        before = Server(self)
        before.release()  # a release made before the versions file named the two
        quiet(before)

    def test_a_shared_update_command_is_taken_from_the_newer_release(self):
        server = Server(self)
        server.release()
        _, command = self.with_deploy_files(server)
        command.write_text('old')
        self.assertNotIn('orch-publish', server.run().stdout)
        shutil.copy(server.bin, server.bin.with_name('orch-publish'))
        self.assertIn('orch-publish on this server uses the same update command', server.run().stdout)

    def test_versions_file_refuses_bad_input(self):
        with tempfile.TemporaryDirectory() as directory:
            for arch in ('x86_64', 'aarch64'):
                (Path(directory) / f'orch-relay-linux-{arch}.sha256').write_text('short  name\n')
            for args in (('relay', '0.2.0', '22222222'), ('other', '0.2.0', '22222222'),
                         ('relay', 'v0.2.0', '22222222'), ('relay', '0.2.0', 'main')):
                result = subprocess.run(['sh', str(ROOT / 'relay/deploy/versions-file.sh'), *args, directory],
                                        text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '')

    def test_update_stops_before_the_swap_when_the_old_program_cannot_be_kept(self):
        """A full disk: the copy of the running program fails. The swap went on all the same, and when the new
        version did not answer, the .previous of an EARLIER update was put back as "the old program"."""
        server = Server(self)
        earlier = program(server.name, '0.0.9', '00000000')
        previous = server.bin.with_name(server.name + '.previous')
        previous.write_text(earlier)
        server.release(healthy=False)
        cp = server.root / 'commands/cp'  # only the copy to <work folder>/previous fails
        cp.write_text('#!/bin/sh\ncase "$*" in */previous) echo "cp: No space left on device" >&2; exit 1 ;; esac\n'
                      'exec /bin/cp "$@"\n')
        cp.chmod(0o755)
        result = server.run()
        self.assert_unchanged(server, result)
        self.assertIn('Nothing was changed', result.stderr)
        self.assertEqual(previous.read_text(), earlier)


if __name__ == '__main__':
    unittest.main()
