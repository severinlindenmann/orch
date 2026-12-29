"""Run the real installers against a temporary filesystem and mocked host services."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


class InstallTest(unittest.TestCase):
    def run_install(self, service, origin=None, existing=None, env_origin=None, link=None):
        with tempfile.TemporaryDirectory(prefix='orch-deploy-') as directory:
            root = Path(directory)
            config = root / 'etc' / f'orch-{service}'
            config.mkdir(parents=True)
            (root / 'etc/systemd/system').mkdir(parents=True)
            if existing is not None:
                (config / 'env').write_text(existing)
            target = root / 'file-of-root'
            if link:
                target.write_text('secret\n')
                target.chmod(0o640)
                (config / link).symlink_to(target)
            bindir = root / 'commands'
            bindir.mkdir()
            for command in ('id', 'useradd', 'chown', 'systemctl', 'kiri', 'runuser', 'stat'):
                mock = bindir / command
                mock.write_text('#!/bin/sh\n' + ('echo kiri\n' if command == 'stat' else 'exit 0\n'))
                mock.chmod(0o755)
            # Keep real install/copy/mode behaviour without requiring service users.
            mock = bindir / 'install'
            mock.write_text('''#!/bin/sh
if [ "${1:-}" = -d ]; then
    shift
    if [ "${1:-}" = -o ]; then shift 4; fi
    exec /usr/bin/install -d "$@"
fi
exec /usr/bin/install "$@"
''')
            mock.chmod(0o755)
            source = ROOT / service / 'deploy'
            script = (source / 'install.sh').read_text()
            for prefix in ('/etc/', '/opt/', '/var/lib/', '/srv/'):
                script = script.replace(prefix, str(root) + prefix)
            (root / 'install.sh').write_text(script)
            for name in (f'{service}.caddy', f'orch-{service}.service', 'orch-server-update',
                         f'orch-{service}-update-check.service', f'orch-{service}-update-check.timer'):
                (root / name).write_bytes((source / name).read_bytes())
            binary = root / 'downloaded binary'
            binary.write_text('fake executable')
            args = ['sh', str(root / 'install.sh'), str(binary), '100.64.0.2']
            if origin is not None:
                args.append(origin)
            env = {'PATH': f'{bindir}:/usr/bin:/bin', 'HOME': str(root)}
            if env_origin is not None:
                env[f'ORCH_{service.upper()}_PUBLIC_ORIGIN'] = env_origin
            result = subprocess.run(args, env=env, text=True, capture_output=True)
            files = {p.name: p.read_text() for p in config.iterdir() if p.name in ('env', f'{service}.caddy')}
            self.installed = sorted(p.name for p in (root / 'opt/orch/bin').glob('*')) + sorted(
                p.name for p in (root / 'etc/systemd/system').glob('*update*'))
            self.update_mode = (root / 'opt/orch/bin/orch-server-update').stat().st_mode & 0o777 if self.installed else 0
            self.target = (target.read_text(), target.stat().st_mode & 0o777) if link else None
            return result, files

    def test_custom_origin_and_stock_caddy(self):
        for service in ('relay', 'publish'):
            with self.subTest(service=service):
                result, files = self.run_install(service, 'https://sandbox.example.com:8443/')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('PUBLIC_ORIGIN=https://sandbox.example.com:8443\n', files['env'])
                self.assertIn('https://sandbox.example.com:8443 {', files[f'{service}.caddy'])
                self.assertNotIn('severin.io', ''.join(files.values()))
                self.assertIn('/etc/caddy/Caddyfile', result.stdout)
                self.assertNotIn('reverse_proxy 100.64.', files[f'{service}.caddy'])

    def test_a_link_in_the_settings_folder_stops_the_installer(self):
        """ORCH-5170: root must not write, chown or chmod through a link the service user planted."""
        for service, names in (('relay', ('env', 'master.key', 'admin-token', 'relay.caddy')),
                               ('publish', ('env', 'admin-token', 'app-env.key', 'publish.caddy'))):
            for name in names:
                with self.subTest(service=service, name=name):
                    result, _ = self.run_install(service, 'https://sandbox.example.com', link=name)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(f'orch-{service}/{name} is a link', result.stderr)
                    self.assertEqual(self.target, ('secret\n', 0o640))
                    self.assertEqual(self.installed, [])

    def test_the_settings_folder_belongs_to_root(self):
        """So nobody can plant a link between the look and the write; the look comes again after the hand-over."""
        for service in ('relay', 'publish'):
            script = (ROOT / service / 'deploy/install.sh').read_text()
            folder = f'install -d -o root -g orch-{service} -m 0750 /etc/orch-{service}\n'
            after = script.split(folder)
            self.assertEqual(len(after), 2)
            self.assertTrue(after[1].startswith('no_links\n'))
            self.assertNotRegex(after[0], rf'install -d -o orch-{service}[^\n]* /etc/')

    def test_update_command_and_daily_look_are_installed(self):
        for service in ('relay', 'publish'):
            with self.subTest(service=service):
                result, _ = self.run_install(service, 'https://sandbox.example.com')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.installed, [f'orch-{service}', 'orch-server-update',
                                                  f'orch-{service}-update-check.service',
                                                  f'orch-{service}-update-check.timer'])
                self.assertEqual(self.update_mode, 0o755)
                unit = (ROOT / service / 'deploy' / f'orch-{service}-update-check.service').read_text()
                self.assertIn(f'ExecStart=/opt/orch/bin/orch-server-update {service} --check\n', unit)

    def test_existing_settings_win_and_are_preserved(self):
        for service in ('relay', 'publish'):
            old = f'ORCH_{service.upper()}_PUBLIC_ORIGIN=https://existing.example.com\nCUSTOM=value\n'
            result, files = self.run_install(service, 'https://different.example.com', existing=old)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(files['env'], old)
            self.assertIn('https://existing.example.com {', files[f'{service}.caddy'])

    def test_quoted_existing_origin(self):
        for service in ('relay', 'publish'):
            for quote in ('"', "'"):
                with self.subTest(service=service, quote=quote):
                    old = f'ORCH_{service.upper()}_PUBLIC_ORIGIN={quote}https://existing.example.com{quote}\n'
                    result, files = self.run_install(service, existing=old)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(files['env'], old)
                    self.assertIn('https://existing.example.com {', files[f'{service}.caddy'])

    def test_environment_origin(self):
        for service in ('relay', 'publish'):
            result, files = self.run_install(service, env_origin='https://env.example.com')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('https://env.example.com', files['env'])

    def test_invalid_origin_fails_before_writing(self):
        for service in ('relay', 'publish'):
            for origin in (None, 'http://example.com', 'https://example.com/path',
                           'https://user@example.com', 'https://example.com?x=1',
                           'https://example.com\nmalicious', 'https://example.com {', 'https://example.com:0',
                           'https://example.com:65536', 'https://example.com:99999'):
                with self.subTest(service=service, origin=origin):
                    result, files = self.run_install(service, origin)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(files, {})


if __name__ == '__main__':
    unittest.main()
