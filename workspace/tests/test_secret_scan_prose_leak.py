"""ORCH-2544 (security review of #3542): the prose rule of the value-shape scan let a real password or key
leave through relay, publish and ticket notes when three or more words followed it on the line
(`password: <a made-up password> for the admin account`). A line counts as prose only when its first word is
a plain word; a value followed by words is refused again. The prose lines the owner's users wrote
(ORCH-2499, 2511, 2518) keep passing. Secret-looking values are built at run time, so the repo holds no
token-shaped literal."""

from __future__ import annotations

import pytest

from orch import publish, secretscan
from orch.errors import Refused

HEX20 = "3f9a8b7c6d" + "5e4f3a2b1c"  # 20 random hex characters, no known token prefix
HEX24 = "9f8e7d6c5b" + "4a39281706" + "f5e4"
MIXED = "Tr0ub" + "4dor&3"  # a mixed-character password
GEN = "Xk9{mQ2" + "]vL7pR4z"  # a generated password with a brace and a square bracket inside
# random letters as a key generator gives them, cut into the pieces the ORCH-2564 lines use
RAND = (
    "AjaERTpvibvXXJ" + "OyIvGIMYAOmtV" + "VvFICqicQek" + "dgRprzUfbJMkk" + "OWOWybITSgL" + "tgHXLAaiqcQy"
    "nDTJQeEnuxQO" + "DaNWwlJDuEU" + "iNyLhKMBXRic" + "ZCBxgLsqdjaFLrzpL" + "xRBYCwKc" + "unYJDXFSaZv"
)

# the security review's four failing lines (Medium) and the `pass` one (Low), word for word in shape
LEAKS = [
    "password: hunter2 for the admin account",
    f"password: {MIXED} for root",
    f"api key: {HEX20} from the vault",
    f"token: {HEX24} on prod server",
    f"pass: {MIXED} for root",
    # the same, in other spellings people use
    f"api_key: {HEX20} from the vault",
    f"Password: {MIXED} for the staging box",
    f"secret: {HEX24} is the new one",
    f"db_password: {MIXED} on the box",
    f"PASS: {MIXED} for root",
    # a letters-only password after a password word, and a value dressed as a path (security hook, ORCH-2544)
    "password: Sunshine for the admin account",
    "password: summer for root",
    "password: /hunter2 for the admin account",
    f"api_key: ./{HEX20[:10]}.{HEX20[10:]} from the vault",
    f"token: /{HEX24} on prod server",
    "password: /hunter for the admin account",
    "password: Amazingly secret words for root",
    # a value in brackets, a `$` inside a value, a long number (security hook, ORCH-2544)
    "password: (hunter2) for root",
    f"api_key: [{HEX20}] from the vault",
    "api_key: abc$123xyz9 for prod",
    "token: 12345678 for the login",
    "pin: 1234 for the door",
    "api_key: abc:def123ghi456 for prod",
    "password: hunter|cat for root",
    "api_key: abc|9f8e7d6c5b for prod",
    "token: aZbYcXdWeVfUgThSiRjQkPl from the vault",
    "password: shown|Sunshine for root",
    "pin: door:1234 for the box",
    # a bracket, brace, angle bracket, quote or backtick INSIDE the value (security review of #3574)
    f"password: {GEN} for root",
    f"password: {MIXED[:5]}'{MIXED[5:]}9x for the admin account",
    f"password: {HEX20[:4]}({HEX20[4:12]} for the admin account",
    f"password: {HEX20[:5]}<{HEX20[5:14]} for the admin account",
    f"password: {HEX20[:5]}`{HEX20[5:14]} for the admin account",
    f"api key: {HEX20[:9]}{{{HEX20[9:]} from the vault",
    f'api key: {HEX24[:7]}"{HEX24[7:]} from the vault',
    f"token: {HEX24[:11]}]{HEX24[11:]} on prod server",
    f"api_key: load({HEX24}{HEX20[:8]}) from the vault",
    # a value dressed as a call or generic, and letters and symbols only after a password word
    f"password: {GEN[:3]}{GEN[4:7]}({GEN[8:]}) for root",
    f"password: {MIXED[:5]}4dor<x> for root",
    f"api_key: load({GEN[8:]}) from the vault",
    "password: Pa$$w{ord!x for root",
    "password: sun(shine for the admin account",
    "password: Summer(2024) for the admin account",
    "pass: a!b{c#d~e'f%g for the admin account",
    f"PASS: {GEN[:3]}%{GEN[3:6]}&~x for root",
    "password: db.load(hunter2) for the admin account",
    # ORCH-2564: after a label that is no password word, a random key with a bracket or quote inside whose
    # pieces between the marks are short or letters only (no piece 6+ long with letters and digits mixed)
    f"api_key: 60{{{RAND[:14]} works on staging now",
    f"api_key: 3RS{{{RAND[14:27]} on prod server",
    f"api key: {RAND[27:38]}(3wsPX is the new one",
    f"token: {RAND[38:51]}(1rq on prod server",
    f"token: {RAND[51:62]}[6BPGU from the vault",
    f"access_token: La9q`{RAND[62:74]} from the vault",
    f"access_token: 5eyv({RAND[74:86]} for root",
    f"key: 44CDH){RAND[86:97]} for the admin account",
    f"key: {RAND[97:109]}'gq1K for root",
    f"key: {RAND[109:126]}<f8I works on staging now",
    f"api_key: {RAND[126:134]}'9iK for the admin account",
    f'api key: sUwe9"{RAND[134:145]} works on staging now',
    f"api key: {HEX20[:5]}<{HEX20[5:10]} is the new one",
    f"token: {HEX20[10:15]}({HEX24[:5]} for root",
    f"key: {HEX24[5:10]}]{HEX24[10:15]} from the vault",
]


@pytest.mark.parametrize("line", LEAKS)
def test_a_value_followed_by_words_is_refused_everywhere(tmp_path, line):
    assert secretscan.find(line, None, strict=False, shape=True), line
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")  # a relay text
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(tmp_path, {"note": line}, "ticket", verb="saved", strict=True)
    with pytest.raises(Refused):
        secretscan.refuse_if_secret(line.encode(), "file notes.txt", tmp_path)  # a relay file send
    with pytest.raises(Refused):
        publish.scan_files(tmp_path, [("notes.txt", (line + "\n").encode())])  # a publish upload


# prose after a secret name: these must keep passing (ORCH-2499, 2511, 2518)
PROSE = [
    "api_key: read from FERN_API_KEY at start",
    "Password: shown in the log once (fixed)",
    "token: read from FERN_API_TOKEN at start",
    "secret: given by the host, never baked in",
    "token: checked in every request",
    "password: never stored anywhere",
    "The token: refused when it has a dot in it",
    "api_key: FERN_API_KEY is read at start",
    "token: ./secrets/token.txt holds it",
    "token: string (required), sent as a header",
    "PASS: link opens the page",
    "pass: 12 of 12 tests",
    "PASS: test_signin took 2s",
    "PASS: test_signin[chromium-1280] took 2s",
    "PASS: don't worry about it",
    "PASS: page.goto('/home') opens the page",
    "password: <your password> for the admin account",
    "token: ${API_TOKEN} for the staging box",
    "password: rotated in the vault last week",
    "password: stored in the keychain, never here",
    "db_password: read from /run/secrets/db_password at start",
    "password: ./secrets/db_password.txt is mounted at start",
    # program code quoted in a text (the dashboard click-throughs broke on the first try of this fix)
    "cards.push({id: t.id, ticket_key: t.key, kind: 'question', text: q.text})",
    "sessions: [], parent: depth === 1 ? gid('ORCH-300') : null }));",
    "{key:this.dataset?.key || '', cls:String(this.className || '')}",
    "m.envelope = Envelope(keyId: m.envelope!.keyId, sealed: m.envelope!.sealed)",
    "// blob: Uint8Array, keyB64: base64url key. Returns {header, content}.",
    "All 3 widths pass: 1280, 1920 and 390.",
    'raise Refused("The line looks like it holds a secret: say it without the value.")',
    "key: playwright-1.64.1-${{ runner.os }}",
    "model.ticket(id).map { (key: $0.key, title: $0.displayTitle) }",
    "includingPropertiesForKeys: [.contentModificationDateKey, .fileSizeKey]) else { return }",
    "`$defs/policy` `{usage_counts: on\\|off, live_session: allowed\\|locked_off}`; also in GET",
    'target = "openai:api-key:openai:reviews:$100:2026-11-17:Codex / OpenAI credit"',
    # code with brackets and quotes inside its first word stays code (security review of #3574)
    "token: Option<String> is read at start",
    "key: row[item42] for every ticket shown",
    "password: don't share it with anyone",
    "password: ${DB_PASSWORD} is read at start",
    "password: os.getenv('DB_PASSWORD') is read at start",
    "api_key: os.getenv('FERN_API_KEY') is read at start",
    "token: fetch(url, opts) returns it once",
    "secret: don't share it with anyone",
    "key: items['ORCH-300'] holds the ticket here",
    "token: Map<String, Vec<u8>> keeps them all",
    # ORCH-2564: code whose pieces read like names stays code after a label that is no password word
    "key: users/{id}/keys is the path here",
    "key: toISOString(d, opts) gives the date",
    "token: parseURL(req, base64url) reads it there",
    "token: request.headers['x-token']?.split(' ')[1] is read here",
    "key: snapshot[home-1280, wide] for every page",
    "api_key: getElementById('key1', doc) finds the field",
    "key: toArray<T, 32> holds the bytes",
    "token: i18n(v2, lang) picks the text",
    "key: innerHTML[row, col2] holds the text",
]


@pytest.mark.parametrize("line", PROSE)
def test_prose_after_a_secret_name_still_passes(tmp_path, line):
    assert not secretscan.find(line, None, strict=False, shape=True), line
    secretscan.refuse_if_secret_in(tmp_path, {"text": line}, "message")
    secretscan.refuse_if_secret_in(tmp_path, {"note": line}, "ticket", verb="saved", strict=True)
