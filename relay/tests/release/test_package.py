"""Public release assets can be verified and unpacked without a GitHub login."""
import hashlib
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / 'relay/deploy/package-release.sh'


class ReleasePackageTest(unittest.TestCase):
    def test_both_cpu_packages_have_binary_checksums_and_deploy(self):
        for arch in ('x86_64', 'aarch64'):
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                binary = root / 'downloaded binary'
                binary.write_bytes(b'fake build output')
                out = root / 'release files'
                subprocess.run(['sh', str(SCRIPT), str(binary), arch, 'relay-v0.1.0', str(out)], check=True)
                for asset in (f'orch-relay-linux-{arch}', 'relay-deploy-relay-v0.1.0.tar.gz'):
                    digest, name = (out / f'{asset}.sha256').read_text().split()
                    self.assertEqual(name, asset)
                    self.assertEqual(digest, hashlib.sha256((out / asset).read_bytes()).hexdigest())
                self.assertEqual((out / f'orch-relay-linux-{arch}').stat().st_mode & 0o777, 0o755)
                with tarfile.open(out / 'relay-deploy-relay-v0.1.0.tar.gz') as archive:
                    names = archive.getnames()
                    for name in ('install.sh', 'relay.caddy', 'orch-relay.service', 'INSTALL.md', 'orch-server-update',
                                 'orch-relay-update-check.service', 'orch-relay-update-check.timer'):
                        self.assertIn(f'deploy/{name}', names)
                    self.assertTrue(all(name == 'deploy' or name.startswith('deploy/') for name in names))

    def test_publish_package_has_its_own_names_and_the_update_command(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            binary = root / 'binary'
            binary.write_bytes(b'fake build output')
            subprocess.run(['sh', str(SCRIPT), str(binary), 'x86_64', 'publish-v0.2.0', str(root / 'out')], check=True)
            digest, name = (root / 'out/orch-publish-linux-x86_64.sha256').read_text().split()
            self.assertEqual((name, digest), ('orch-publish-linux-x86_64', hashlib.sha256(b'fake build output').hexdigest()))
            with tarfile.open(root / 'out/publish-deploy-publish-v0.2.0.tar.gz') as archive:
                names = archive.getnames()
            for name in ('install.sh', 'publish.caddy', 'orch-publish.service', 'orch-server-update',
                         'orch-publish-update-check.service', 'orch-publish-update-check.timer'):
                self.assertIn(f'deploy/{name}', names)
            self.assertNotIn('deploy/orch-relay.service', names)

    def test_bad_architecture_and_tag_do_not_create_output(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'output'
            for arch, tag in (('unknown', 'relay-v0.1.0'), ('x86_64', '../escape'), ('x86_64', 'relay-v1/escape'),
                              ('x86_64', 'other-v0.1.0'), ('x86_64', 'publish-v1/../x')):
                result = subprocess.run(['sh', str(SCRIPT), '/missing', arch, tag, str(out)], capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
