"""tf_certs.py snapshot <file> | revoke-new <file> | prune: keep the Apple account below its certificate limit.

ORCH-4121: the TestFlight job runs on a fresh GitHub Mac with an empty keychain, so every archive with automatic
signing makes Xcode create a new "Apple Development: Created via API" certificate, and nothing removed it. After about
ten runs the account was full and release 83 failed in archive signing ("Your account has reached the maximum number
of certificates"). These certificates only sign the CI archive (the upload is re-signed with Apple's cloud distribution
certificate), so the job revokes the one it made:

    tf_certs.py snapshot <file>     before the archive: the ids of the CI-made development certificates now
    tf_certs.py revoke-new <file>   after the job: revoke the CI-made development certificates not in <file>
    tf_certs.py prune               by hand, once: revoke every CI-made development certificate

Only certificates of type DEVELOPMENT / IOS_DEVELOPMENT named "Created via API" are touched; a person's own
certificates ("Apple Development: <name>"), distribution and Developer ID certificates never are. The API calls go
through testflight_asc.make_call, so brand/tests/test_tf_certs.py runs this with a fake App Store Connect.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testflight_asc as asc

CI_NAME = 'Created via API'
DEV_TYPES = {'DEVELOPMENT', 'IOS_DEVELOPMENT'}
# a run makes one certificate (two targets share it); more new ones than this means something else made them: stop
MAX_NEW = 3


def ci_certs(call):
    r = call('GET', '/v1/certificates?limit=200&fields[certificates]=certificateType,displayName')
    if 'err' in r:
        asc._auth(r)
        raise asc.Fail(f'listing the certificates failed ({r}).')
    total = r.get('meta', {}).get('paging', {}).get('total')
    if r.get('links', {}).get('next') or (total is not None and total > len(r.get('data', []))):
        raise asc.Fail('more certificates than one page holds: revoke old ones by hand, then run this again.')
    return [c['id'] for c in r.get('data', [])
            if c['attributes'].get('certificateType') in DEV_TYPES and c['attributes'].get('displayName') == CI_NAME]


def revoke(call, ids):
    bad = []
    for i in ids:
        r = call('DELETE', f'/v1/certificates/{i}')
        if 'err' in r and r['err'] != 404:  # 404: already gone
            bad.append(f'{i}: {r}')
        else:
            print(f'revoked CI development certificate {i}')
    if bad:
        raise asc.Fail('revoking failed for ' + '; '.join(bad) + ': revoke them by hand in the Apple developer '
                       'account (Certificates, "Apple Development: Created via API").')


def snapshot(call, path):
    ids = ci_certs(call)
    with open(path, 'w') as f:
        f.write('\n'.join(ids) + '\n')
    print(f'{len(ids)} CI development certificate(s) before the build')


def revoke_new(call, path):
    with open(path) as f:
        before = {x.strip() for x in f if x.strip()}
    new = [i for i in ci_certs(call) if i not in before]
    if len(new) > MAX_NEW:
        raise asc.Fail(f'{len(new)} new CI development certificates appeared during this run (at most {MAX_NEW} '
                       'expected): another job may be signing with the same key; none revoked, check them by hand.')
    if not new:
        print('no new CI development certificate to revoke')
    revoke(call, new)


def prune(call):
    ids = ci_certs(call)
    print(f'{len(ids)} CI development certificate(s) to revoke')
    revoke(call, ids)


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
            prune(call)
    except asc.Fail as e:
        sys.exit(str(e))


if __name__ == '__main__':
    main(sys.argv)
