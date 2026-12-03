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
                    for name in ('install.sh', 'relay.caddy', 'orch-relay.service', 'INSTALL.md'):
                        self.assertIn(f'deploy/{name}', names)
                    self.assertTrue(all(name == 'deploy' or name.startswith('deploy/') for name in names))

    def test_bad_architecture_and_tag_do_not_create_output(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'output'
            for arch, tag in (('unknown', 'relay-v0.1.0'), ('x86_64', '../escape'), ('x86_64', 'relay-v1/escape')):
                result = subprocess.run(['sh', str(SCRIPT), '/missing', arch, tag, str(out)], capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
