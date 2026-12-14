"""testflight_asc.py <build-number> <whats-new-file>: wait until the build is ready, add it to group Owner, set What to test.

ORCH-3624: App Store Connect lists a build as VALID a little before the rest of its API knows it: the release-78 run
got 404 NOT_FOUND for the build on POST betaGroups/<id>/relationships/builds right after VALID. So the script waits in
three steps under one deadline (ASC_WAIT_SECONDS, default 30 min after the upload): the build is VALID, its beta
detail is past PROCESSING, and adding it to the group succeeds (404/409 are retried until the deadline). The API
calls go through one `call(method, path, body)` so the waiting logic is tested without the network
(brand/tests/test_testflight_asc.py).
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# Config (env). The .p8 key stays outside the repo and is never committed or printed.
KEY_ID = os.environ.get('ASC_KEY_ID', 'HVML779F7U')
ISSUER = os.environ.get('ASC_ISSUER_ID', '8f9968b2-a219-4890-8574-0822ad510d85')
APP = os.environ.get('ASC_APP_ID', '6820602317')
GROUP = os.environ.get('ASC_BETA_GROUP', 'Owner')
KEY_PATH = os.path.expanduser(os.environ.get('ASC_KEY_PATH', f'~/.appstoreconnect/private_keys/AuthKey_{KEY_ID}.p8'))
WAIT = int(os.environ.get('ASC_WAIT_SECONDS', '1800'))
POLL = 20

# buildBetaDetail.internalBuildState values that mean "Apple is not done with it yet"
BETA_BUSY = {'PROCESSING'}
# ...and the ones that will never turn ready by waiting
BETA_DEAD = {'PROCESSING_EXCEPTION', 'MISSING_EXPORT_COMPLIANCE', 'EXPIRED'}


class Fail(Exception):
    """A step that cannot finish; the message says what to do next (R8.4)."""


def make_call(key, key_id=KEY_ID, issuer=ISSUER):
    import jwt  # only where the network is used: the tests import this module without pyjwt

    def tok():
        now = int(time.time())
        return jwt.encode({'iss': issuer, 'iat': now, 'exp': now + 600, 'aud': 'appstoreconnect-v1'}, key,
                          algorithm='ES256', headers={'kid': key_id})

    def call(m, p, b=None):
        r = urllib.request.Request('https://api.appstoreconnect.apple.com' + p, method=m,
                                   data=json.dumps(b).encode() if b else None,
                                   headers={'Authorization': 'Bearer ' + tok(), 'Content-Type': 'application/json'})
        try:
            x = urllib.request.urlopen(r, timeout=60).read()
            return json.loads(x) if x else {}
        except urllib.error.HTTPError as e:
            return {'err': e.code, 'body': e.read().decode()[:300]}
        except (OSError, ValueError) as e:  # network blips (URLError, timeouts, bad JSON): retried by the loops
            return {'err': str(e)}
    return call


def _auth(d):
    if d.get('err') in (401, 403):
        raise Fail(f'App Store Connect refused the key ({d["err"]}): check ASC_KEY_ID, ASC_ISSUER_ID and the .p8 file.')


def wait_valid(call, app, bn, deadline, clock=time.monotonic, sleep=time.sleep, poll=POLL):
    """The build's id once its processingState is VALID."""
    st = None
    while True:
        d = call('GET', f'/v1/builds?filter[app]={app}&filter[version]={urllib.parse.quote(bn)}'
                        '&fields[builds]=version,processingState')
        _auth(d)
        if d.get('data'):
            bid, st = d['data'][0]['id'], d['data'][0]['attributes']['processingState']
            if st == 'VALID':
                print('build', bn, bid, st, flush=True)
                return bid
            if st in ('FAILED', 'INVALID'):
                raise Fail(f'Apple marked build {bn} {st}: open App Store Connect > TestFlight for the reason, fix it '
                           'and upload again.')
        if clock() >= deadline:
            raise Fail(f'build {bn} is still {st or "not listed"} after the wait: rerun the App Store Connect step later '
                       f'(uv run --with pyjwt --with cryptography python mobile/scripts/testflight_asc.py {bn} notes.txt).')
        sleep(poll)


def wait_beta_ready(call, bid, bn, deadline, clock=time.monotonic, sleep=time.sleep, poll=POLL):
    """Wait until the build's beta detail is past PROCESSING (404 counts as not there yet)."""
    st = None
    while True:
        d = call('GET', f'/v1/builds/{bid}/buildBetaDetail')
        _auth(d)
        if d.get('data'):
            st = d['data']['attributes'].get('internalBuildState')
            if st in BETA_DEAD:
                raise Fail(f'build {bn} cannot go to testers ({st}): fix it in App Store Connect > TestFlight, then '
                           'rerun the App Store Connect step.')
            if st and st not in BETA_BUSY:
                print('beta', bn, st, flush=True)
                return st
        if clock() >= deadline:
            raise Fail(f'build {bn} is still {st or "not ready"} for TestFlight after the wait: rerun the App Store '
                       'Connect step later.')
        sleep(poll)


def add_to_group(call, app, group, bid, bn, deadline, clock=time.monotonic, sleep=time.sleep, poll=POLL):
    """Add the build to the beta group; 404/409 and network blips mean Apple is not done yet and are retried."""
    gd = call('GET', f'/v1/betaGroups?filter[app]={app}&filter[name]={urllib.parse.quote(group)}')
    _auth(gd)
    if not gd.get('data'):
        raise Fail(f'beta group {group!r} not found ({gd.get("err", "empty")}): create it in App Store Connect > '
                   'TestFlight or set ASC_BETA_GROUP.')
    g = gd['data'][0]['id']
    while True:
        added = call('POST', f'/v1/betaGroups/{g}/relationships/builds', {'data': [{'type': 'builds', 'id': bid}]})
        _auth(added)
        err = added.get('err')
        if err is None:
            print(f'group {group}: ok', flush=True)
            return g
        if isinstance(err, int) and err not in (404, 409) and err < 500:
            raise Fail(f'adding build {bn} to group {group!r} failed ({err} {added.get("body", "")}): add it by hand in '
                       'App Store Connect > TestFlight.')
        if clock() >= deadline:
            raise Fail(f'adding build {bn} to group {group!r} still fails after the wait ({err}): rerun the App Store '
                       'Connect step later or add it by hand in App Store Connect > TestFlight.')
        print(f'group {group}: {err}, Apple is not done with the build yet, trying again', flush=True)
        sleep(poll)


def set_what_to_test(call, bid, text):
    loc = call('GET', f'/v1/builds/{bid}/betaBuildLocalizations').get('data', [])
    if loc:
        r = call('PATCH', '/v1/betaBuildLocalizations/' + loc[0]['id'],
                 {'data': {'type': 'betaBuildLocalizations', 'id': loc[0]['id'], 'attributes': {'whatsNew': text}}})
    else:
        r = call('POST', '/v1/betaBuildLocalizations',
                 {'data': {'type': 'betaBuildLocalizations', 'attributes': {'locale': 'en-US', 'whatsNew': text},
                           'relationships': {'build': {'data': {'type': 'builds', 'id': bid}}}}})
    print('what to test:', r.get('err', 'ok'), flush=True)
    if 'err' in r:
        raise Fail(f'setting What to test failed ({r}): the build is in the group; add the text by hand in App Store '
                   'Connect > TestFlight.')


def run(call, bn, text, app=APP, group=GROUP, wait=WAIT, clock=time.monotonic, sleep=time.sleep, poll=POLL):
    deadline = clock() + wait
    bid = wait_valid(call, app, bn, deadline, clock, sleep, poll)
    wait_beta_ready(call, bid, bn, deadline, clock, sleep, poll)
    add_to_group(call, app, group, bid, bn, deadline, clock, sleep, poll)
    set_what_to_test(call, bid, text)
    return bid


def main(argv):
    bn = argv[1]
    with open(argv[2]) as f:
        text = f.read().strip()
    with open(KEY_PATH) as f:
        key = f.read()
    try:
        run(make_call(key), bn, text)
    except Fail as e:
        sys.exit(str(e))


if __name__ == '__main__':
    main(sys.argv)
