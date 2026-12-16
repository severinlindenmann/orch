"""The shipped systemd units keep their sandbox (ORCH-4311, Management MGMT-120).

The lines were tried on the test machine (systemd-analyze security: relay 1.1, publish 1.3). Removing one is a
decision, so this test fails until it is made on purpose here too.
"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
RELAY = ROOT / 'relay/deploy/orch-relay.service'
PUBLISH = ROOT / 'publish/deploy/orch-publish.service'

BOTH = [
    ('NoNewPrivileges', 'true'),
    ('ProtectSystem', 'strict'),
    ('ProtectHome', 'true'),
    ('PrivateTmp', 'true'),
    ('PrivateDevices', 'true'),
    ('DevicePolicy', 'closed'),
    ('PrivateUsers', 'true'),
    ('ProtectKernelTunables', 'true'),
    ('ProtectKernelModules', 'true'),
    ('ProtectKernelLogs', 'true'),
    ('ProtectControlGroups', 'true'),
    ('ProtectClock', 'true'),
    ('ProtectHostname', 'true'),
    ('ProtectProc', 'invisible'),
    ('ProcSubset', 'pid'),
    ('CapabilityBoundingSet', ''),
    ('AmbientCapabilities', ''),
    ('RestrictAddressFamilies', 'AF_UNIX AF_INET AF_INET6 AF_NETLINK'),
    ('RestrictNamespaces', 'true'),
    ('RestrictRealtime', 'true'),
    ('LockPersonality', 'true'),
    ('MemoryDenyWriteExecute', 'true'),
    ('RemoveIPC', 'true'),
    ('SystemCallArchitectures', 'native'),
    ('SystemCallFilter', '@system-service'),
    ('SystemCallFilter', '~@privileged @resources'),
    ('SystemCallErrorNumber', 'EPERM'),
]


def service_lines(path):
    """(key, value) pairs of the [Service] section, comments left out."""
    pairs, section = [], None
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith(('#', ';')):
            continue
        if line.startswith('['):
            section = line
            continue
        if section == '[Service]':
            key, _, value = line.partition('=')
            pairs.append((key.strip(), value.strip()))
    return pairs


class UnitSandboxTest(unittest.TestCase):
    def test_both_units_carry_the_sandbox(self):
        for path in (RELAY, PUBLISH):
            pairs = service_lines(path)
            for pair in BOTH:
                with self.subTest(unit=path.name, line='='.join(pair)):
                    self.assertIn(pair, pairs)

    def test_relay_also_restricts_setuid_and_umask(self):
        pairs = service_lines(RELAY)
        self.assertIn(('RestrictSUIDSGID', 'true'), pairs)
        self.assertIn(('UMask', '0077'), pairs)

    def test_publish_keeps_its_setgid_app_folders_and_group_umask(self):
        # RestrictSUIDSGID blocks the 2770 app data folders; a UMask would cut the group the app containers use
        keys = {key for key, _ in service_lines(PUBLISH)}
        self.assertNotIn('RestrictSUIDSGID', keys)
        self.assertNotIn('UMask', keys)

    def test_no_later_line_widens_the_sandbox_again(self):
        # systemd takes the last value of a plain setting, and an empty SystemCallFilter= drops the filter
        for path in (RELAY, PUBLISH):
            pairs = service_lines(path)
            last = dict(pairs)
            for key, value in BOTH:
                if key == 'SystemCallFilter':
                    continue
                with self.subTest(unit=path.name, key=key):
                    self.assertEqual(last[key], value)
            filters = [value for key, value in pairs if key == 'SystemCallFilter']
            self.assertEqual(filters, ['@system-service', '~@privileged @resources'])
            caps = [value for key, value in pairs if key in ('CapabilityBoundingSet', 'AmbientCapabilities')]
            self.assertEqual(caps, ['', ''])


if __name__ == '__main__':
    unittest.main()
