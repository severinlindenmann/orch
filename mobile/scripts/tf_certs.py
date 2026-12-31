"""tf_certs.py snapshot <file> | revoke-new <file> | prune [serial ...]: keep Apple's certificate limit free.

ORCH-4121: the TestFlight job runs on a fresh GitHub Mac with an empty keychain, so every archive with automatic
signing makes Xcode create a new "Apple Development: Created via API" certificate, and nothing removed it. After about
ten runs the account was full and release 83 failed in archive signing ("Your account has reached the maximum number
of certificates"). These certificates only sign the CI archive (the upload is re-signed with Apple's cloud distribution
certificate), so the job revokes the one it made:

    tf_certs.py snapshot <file>     before the archive: the ids of the CI-made development certificates now
    tf_certs.py revoke-new <file>   after the job, on the same Mac: revoke the certificate this run made
    tf_certs.py prune               by hand: list the CI-made development certificates, revoke nothing
    tf_certs.py prune <serial> ...  by hand: revoke the named ones

ORCH-6900: every tool that signs with an API key gets the same name, "Created via API", so the name does not say whose
a certificate is (another workspace signs with the same Apple team). revoke-new therefore also asks this Mac's keychain:
only a certificate that is new since the snapshot AND in the keychain was made here. prune cannot know who made a
certificate, so it revokes only what a person names. The serials in KEEP are never revoked.

Only certificates of type DEVELOPMENT / IOS_DEVELOPMENT named "Created via API" are touched; a person's own
certificates ("Apple Development: <name>"), distribution and Developer ID certificates never are. The API calls go
through testflight_asc.make_call, so brand/tests/test_tf_certs.py runs this with a fake App Store Connect.
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testflight_asc as asc

CI_NAME = 'Created via API'
DEV_TYPES = {'DEVELOPMENT', 'IOS_DEVELOPMENT'}
# a run makes one certificate (two targets share it); more than this in the keychain means something is off: stop
MAX_NEW = 3


def serial(text):
    """A certificate serial number as compared here: upper case, no leading zeros ('' when there is none)."""
    return (text or '').strip().upper().lstrip('0')


# never revoked, whoever asks
KEEP = {serial('7362C31A79CF999EF8065B94EAEF4218')}  # Management's WebDriverAgent signing certificate (ORCH-6900)


def ci_certs(call):
    r = call('GET', '/v1/certificates?limit=200'
                    '&fields[certificates]=certificateType,displayName,serialNumber,expirationDate')
    if 'err' in r:
        asc._auth(r)
        raise asc.Fail(f'listing the certificates failed ({r}).')
    total = r.get('meta', {}).get('paging', {}).get('total')
    if r.get('links', {}).get('next') or (total is not None and total > len(r.get('data', []))):
        raise asc.Fail('more certificates than one page holds: revoke old ones by hand, then run this again.')
    return [{'id': c['id'], 'serial': serial(c['attributes'].get('serialNumber')),
             'expires': (c['attributes'].get('expirationDate') or '')[:10]}
            for c in r.get('data', [])
            if c['attributes'].get('certificateType') in DEV_TYPES and c['attributes'].get('displayName') == CI_NAME]


def keychain_serials(run=subprocess.run):
    """The serial numbers of the certificates in this Mac's keychains."""
    r = run(['security', 'find-certificate', '-a', '-p'], capture_output=True, text=True)
    if r.returncode:
        raise asc.Fail(f'reading the keychain failed ({r.stderr.strip()}); none revoked.')
    found = set()
    for pem in re.findall(r'-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----', r.stdout, re.DOTALL):
        one = run(['openssl', 'x509', '-noout', '-serial'], input=pem + '\n', capture_output=True, text=True)
        if one.returncode == 0:  # one that openssl cannot read is not ours to revoke
            found.add(serial(one.stdout.partition('=')[2]))
    return found


def revoke(call, certs):
    bad = []
    for c in certs:
        if c['serial'] in KEEP:  # the callers leave these out already; the last line before the DELETE
            continue
        r = call('DELETE', f'/v1/certificates/{c["id"]}')
        if 'err' in r and r['err'] != 404:  # 404: already gone
            bad.append(f'{c["serial"]}: {r}')
        else:
            print(f'revoked CI development certificate {c["id"]} (serial {c["serial"]})')
    if bad:
        raise asc.Fail('revoking failed for ' + '; '.join(bad) + ': revoke these serials, and no others, with '
                       'tf_certs.py prune <serial>.')


def snapshot(call, path):
    certs = ci_certs(call)
    with open(path, 'w') as f:
        f.write('\n'.join(c['id'] for c in certs) + '\n')
    print(f'{len(certs)} CI development certificate(s) before the build')


def revoke_new(call, path, keychain=keychain_serials):
    with open(path) as f:
        before = {x.strip() for x in f if x.strip()}
    new = [c for c in ci_certs(call) if c['id'] not in before and c['serial'] not in KEEP]
    if not new:
        print('no new CI development certificate to revoke')
        return
    print('new since the build started (not all need be ours): ' + ', '.join(c['serial'] or c['id'] for c in new))
    here = keychain()
    made = [c for c in new if c['serial'] and c['serial'] in here]
    if not made:  # no failure: the job's warning would send a person to revoke somebody else's certificate
        print('::warning::New CI development certificate(s) appeared, but none is in this Mac\'s keychain: not made '
              'here as far as we can tell, left alone. Do not revoke them before you know whose they are.')
        return
    if len(made) > MAX_NEW:
        raise asc.Fail(f'{len(made)} new CI development certificates are in the keychain (at most {MAX_NEW} '
                       'expected): none revoked, check them by hand: ' + ', '.join(c['serial'] for c in made))
    for c in new:
        if c not in made:
            print(f'left alone: serial {c["serial"]} was not made on this computer')
    revoke(call, made)


def prune(call, serials):
    certs = ci_certs(call)
    if not serials:
        print(f'{len(certs)} CI development certificate(s); nothing revoked. Name the serials of ours: '
              'tf_certs.py prune <serial> ...')
        for c in certs:
            kept = '  (kept: never revoked)' if c['serial'] in KEEP else ''
            print(f'{c["serial"]}  expires {c["expires"]}{kept}')
        return
    wanted = {serial(x) for x in serials}
    if wanted & KEEP:
        raise asc.Fail(f'{", ".join(sorted(wanted & KEEP))} is never revoked (another workspace\'s); '
                       'nothing revoked.')
    named = [c for c in certs if c['serial'] and c['serial'] in wanted]
    unknown = wanted - {c['serial'] for c in named}
    if unknown:
        raise asc.Fail(f'no CI development certificate has the serial {", ".join(sorted(unknown))}; nothing revoked.')
    revoke(call, named)


def main(argv, call=None):
    cmd = argv[1] if len(argv) > 1 else ''
    if cmd not in ('snapshot', 'revoke-new', 'prune') or (cmd != 'prune' and len(argv) != 3):
        sys.exit(__doc__.split('\n\n')[0])
    if call is None:
        with open(asc.KEY_PATH) as f:
            call = asc.make_call(f.read())
    try:
        if cmd == 'snapshot':
            snapshot(call, argv[2])
        elif cmd == 'revoke-new':
            revoke_new(call, argv[2])
        else:
            prune(call, argv[2:])
    except asc.Fail as e:
        sys.exit(str(e))


if __name__ == '__main__':
    main(sys.argv)
