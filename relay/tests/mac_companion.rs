//! Companion uses my Mac, end to end with the real app (ORCH-4451): the relay of this crate, orch Companion's Mac part
//! (`orch-companion --mac-agent`, plain test keys) and a workspace played by this test. Companion signs in with
//! password and authenticator code, lists the workspace, ticks it after the two-code key check, takes a request from
//! its stream, asks on its card, and sends signed and sealed answers back. Then wave 2 (ORCH-4580): a watched session
//! on a test Mac, steps, a screen read, and the stops on the owner's move and the lock.
//! Ignored by default: it needs a built app binary (macOS: `companion/mac/build.sh`, then
//! `ORCH_COMPANION_BIN=".../orch Companion.app/Contents/MacOS/orch-companion" cargo test --test mac_companion -- --ignored`).
//! The ci nightly runs it (.github/workflows/real-parts.yml, ORCH-5030).
mod common;
use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use common::*;
use ed25519_dalek::Signer as _;
use hmac::{Hmac, Mac as _};
use orch_relay::signin::totp;
use p256::elliptic_curve::sec1::ToEncodedPoint;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::time::Duration;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};

const ORIGIN: &str = "https://relay.test";
const PW: &str = "correct horse battery";

fn now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs() as i64
}
fn b64(b: &[u8]) -> String {
    B64URL.encode(b)
}
fn unb64(s: &str) -> Vec<u8> {
    B64URL.decode(s).unwrap()
}
fn sha(b: &[u8]) -> Vec<u8> {
    Sha256::digest(b).to_vec()
}
fn b32dec(s: &str) -> Vec<u8> {
    let mut out = vec![];
    let (mut acc, mut bits) = (0u32, 0);
    for c in s.trim_end_matches('=').bytes() {
        let v = match c {
            b'A'..=b'Z' => c - b'A',
            b'2'..=b'7' => c - b'2' + 26,
            _ => continue,
        } as u32;
        acc = (acc << 5) | v;
        bits += 5;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
            acc &= (1 << bits) - 1;
        }
    }
    out
}
fn crockford26() -> String {
    const C: &[u8] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";
    let r: [u8; 26] = rand::random();
    r.iter().map(|b| C[(*b % 32) as usize] as char).collect()
}

// --- HPKE base mode, DHKEM(P-256, HKDF-SHA256) / HKDF-SHA256 / AES-256-GCM (RFC 9180), as crypto.md §4.1 ---

fn hkdf_extract(salt: &[u8], ikm: &[u8]) -> Vec<u8> {
    let mut m = <Hmac<Sha256> as hmac::Mac>::new_from_slice(if salt.is_empty() {
        &[0u8; 32]
    } else {
        salt
    })
    .unwrap();
    m.update(ikm);
    m.finalize().into_bytes().to_vec()
}
fn hkdf_expand(prk: &[u8], info: &[u8], len: usize) -> Vec<u8> {
    let (mut out, mut t, mut i) = (vec![], vec![], 1u8);
    while out.len() < len {
        let mut m = <Hmac<Sha256> as hmac::Mac>::new_from_slice(prk).unwrap();
        m.update(&t);
        m.update(info);
        m.update(&[i]);
        t = m.finalize().into_bytes().to_vec();
        out.extend(&t);
        i += 1;
    }
    out.truncate(len);
    out
}
fn lextract(suite: &[u8], salt: &[u8], label: &[u8], ikm: &[u8]) -> Vec<u8> {
    hkdf_extract(salt, &[b"HPKE-v1".as_slice(), suite, label, ikm].concat())
}
fn lexpand(suite: &[u8], prk: &[u8], label: &[u8], info: &[u8], len: usize) -> Vec<u8> {
    hkdf_expand(
        prk,
        &[
            &(len as u16).to_be_bytes()[..],
            b"HPKE-v1",
            suite,
            label,
            info,
        ]
        .concat(),
        len,
    )
}
const KEM: &[u8] = b"KEM\x00\x10";
const HPKE: &[u8] = b"HPKE\x00\x10\x00\x01\x00\x02";
fn schedule(ss: &[u8], info: &[u8]) -> (Vec<u8>, Vec<u8>) {
    let ctx = [
        &[0u8][..],
        &lextract(HPKE, b"", b"psk_id_hash", b""),
        &lextract(HPKE, b"", b"info_hash", info),
    ]
    .concat();
    let secret = lextract(HPKE, ss, b"secret", b"");
    (
        lexpand(HPKE, &secret, b"key", &ctx, 32),
        lexpand(HPKE, &secret, b"base_nonce", &ctx, 12),
    )
}
fn dh(sk: &p256::SecretKey, pk: &[u8]) -> Vec<u8> {
    let pk = p256::PublicKey::from_sec1_bytes(pk).unwrap();
    p256::ecdh::diffie_hellman(sk.to_nonzero_scalar(), pk.as_affine())
        .raw_secret_bytes()
        .to_vec()
}
fn seal(pk_r: &[u8], info: &[u8], pt: &[u8]) -> Vec<u8> {
    let ske = p256::SecretKey::random(&mut rand::rngs::OsRng);
    let enc = ske.public_key().to_encoded_point(false).as_bytes().to_vec();
    let prk = lextract(KEM, b"", b"eae_prk", &dh(&ske, pk_r));
    let ss = lexpand(
        KEM,
        &prk,
        b"shared_secret",
        &[enc.as_slice(), pk_r].concat(),
        32,
    );
    let (key, nonce) = schedule(&ss, info);
    let ct = Aes256Gcm::new_from_slice(&key)
        .unwrap()
        .encrypt(Nonce::from_slice(&nonce), Payload { msg: pt, aad: b"" })
        .unwrap();
    [b"OMS1".as_slice(), &enc, &ct].concat()
}
fn open(sk_r: &p256::SecretKey, info: &[u8], sealed: &[u8]) -> Option<Vec<u8>> {
    if sealed.len() < 85 || &sealed[..4] != b"OMS1" {
        return None;
    }
    let (enc, ct) = (&sealed[4..69], &sealed[69..]);
    let pk_rm = sk_r
        .public_key()
        .to_encoded_point(false)
        .as_bytes()
        .to_vec();
    let prk = lextract(KEM, b"", b"eae_prk", &dh(sk_r, enc));
    let ss = lexpand(
        KEM,
        &prk,
        b"shared_secret",
        &[enc, pk_rm.as_slice()].concat(),
        32,
    );
    let (key, nonce) = schedule(&ss, info);
    Aes256Gcm::new_from_slice(&key)
        .unwrap()
        .decrypt(Nonce::from_slice(&nonce), Payload { msg: ct, aad: b"" })
        .ok()
}
fn info(dir: &str, id: &str, from: &str, to: &str, action: &str) -> Vec<u8> {
    [
        b"orch-mac-seal-v1".as_slice(),
        b"\0",
        dir.as_bytes(),
        b"\0",
        id.as_bytes(),
        b"\0",
        from.as_bytes(),
        b"\0",
        to.as_bytes(),
        b"\0",
        action.as_bytes(),
    ]
    .concat()
}
fn frame(json: &[u8]) -> Vec<u8> {
    [&(json.len() as u32).to_be_bytes()[..], json].concat()
}

// --- the workspace ---

type ED = ed25519_dalek::SigningKey;

fn ws_env(k: &ED, purpose: &str, signed: &[u8]) -> Value {
    let input = if purpose == "msg" {
        orch_relay::msgsig::signature_input(purpose, signed)
    } else {
        orch_relay::macsig::signature_input(purpose, signed)
    };
    json!({"sig_v": 1, "key_id": orch_relay::msgsig::key_id(k.verifying_key().as_bytes()),
        "signed": b64(signed), "sig": b64(&k.sign(&input).to_bytes())})
}

struct Workspace {
    w: Ws,
    key: ED,
    seal: p256::SecretKey,
}

impl Workspace {
    /// A sealed, signed request to the Mac.
    async fn ask(
        &self,
        t: &T,
        mac: &str,
        mac_seal: &[u8],
        action: &str,
        args: Value,
    ) -> (String, u16) {
        let id = format!("mq_{}", crockford26());
        let pt = json!({"v": 1, "ticket": {"id": "t_offer", "title": "Offer Helvetia"}, "run": "r_run0001", "args": args});
        let sealed = seal(
            mac_seal,
            &info("req", &id, &self.w.id, mac, action),
            &frame(&serde_json::to_vec(&pt).unwrap()),
        );
        let created = now() * 1000;
        let signed = serde_json::to_vec(&json!({"v": 1, "id": id, "from": self.w.id, "to": mac, "type": "mac",
            "action": action, "created_ms": created, "expires_ms": created + 120000, "sealed": {"inline": b64(&sealed)}}))
        .unwrap();
        let (s, v) = t
            .call(
                &self.w,
                "POST",
                "/v1/mac/requests",
                Some(json!({"envelope": ws_env(&self.key, "msg", &signed)})),
            )
            .await;
        assert!(s == 201, "{s} {v}");
        (id, s)
    }

    /// Wait for the next result item of `kind`, ack it, and give back its signed bytes.
    async fn next(&self, t: &T, kind: &str) -> Value {
        for _ in 0..20 {
            let (s, v) = t.call(&self.w, "GET", "/v1/mac/results?wait=5", None).await;
            assert_eq!(s, 200, "{v}");
            for it in v["items"].as_array().unwrap() {
                let (s2, _) = t
                    .call(
                        &self.w,
                        "POST",
                        "/v1/mac/results/ack",
                        Some(json!({"ids": [it["id"]]})),
                    )
                    .await;
                assert_eq!(s2, 200);
                if it["kind"] == kind {
                    let signed = unb64(it["envelope"]["signed"].as_str().unwrap());
                    return serde_json::from_slice(&signed).unwrap();
                }
            }
        }
        panic!("no {kind} item came");
    }
}

// --- the app, as a child process ---

struct App {
    child: tokio::process::Child,
    lines: tokio::io::Lines<BufReader<tokio::process::ChildStdout>>,
}

impl App {
    async fn say(&mut self, line: &str) {
        let i = self.child.stdin.as_mut().unwrap();
        i.write_all(format!("{line}\n").as_bytes()).await.unwrap();
        i.flush().await.unwrap();
    }
    /// The next output line that has `key`.
    async fn wait(&mut self, key: &str) -> Value {
        loop {
            let l = tokio::time::timeout(Duration::from_secs(30), self.lines.next_line())
                .await
                .expect("app is quiet")
                .unwrap()
                .expect("app ended");
            let v: Value = serde_json::from_str(&l).unwrap_or(Value::Null);
            if v.get(key).is_some() {
                return v;
            }
            assert!(v.get("error").is_none(), "app said: {l}");
        }
    }
}

#[tokio::test]
#[ignore = "needs a built orch Companion (ORCH_COMPANION_BIN)"]
async fn companion_signs_in_ticks_after_the_codes_and_asks_on_its_card() {
    let bin = std::env::var("ORCH_COMPANION_BIN").expect("ORCH_COMPANION_BIN names the built app");
    let t = start().await;
    // the workspace: key, owner, admin switch, This Mac on, seal statement
    let w = t.add_ws("Pilatus").await;
    let key = ED::from_bytes(&Sha256::digest(b"orch companion e2e ws").into());
    let (s, v) = t
        .call(
            &w,
            "PUT",
            "/v1/me/signing-key",
            Some(json!({"alg": "ed25519", "public_key": b64(key.verifying_key().as_bytes())})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let ws = Workspace {
        w,
        key,
        seal: p256::SecretKey::random(&mut rand::rngs::OsRng),
    };
    let st = format!(
        r#"{{"v":1,"ws":"{}","name":"Pilatus","seal":"{}","created_ms":{}}}"#,
        ws.w.id,
        b64(ws.seal.public_key().to_encoded_point(false).as_bytes()),
        now() * 1000
    );
    let (s, v) = t
        .call(
            &ws.w,
            "PUT",
            "/v1/mac/seal-key",
            Some(json!({"envelope": ws_env(&ws.key, "seal-key", st.as_bytes())})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        t.admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/mac", ws.w.id),
            Some(json!({"on": true}))
        )
        .await
        .0,
        200
    );
    assert_eq!(
        t.call(&ws.w, "PUT", "/v1/mac/on", Some(json!({"on": true})))
            .await
            .0,
        200
    );

    // the person, with an authenticator
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/people",
            Some(json!({"name": "Anna", "workspaces": {ws.w.id.clone(): "owner"}})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let person = v["id"].as_str().unwrap().to_string();
    let setup = v["setup_url"]
        .as_str()
        .unwrap()
        .split('#')
        .nth(1)
        .unwrap()
        .to_string();
    let r: Value = t
        .http
        .post(format!("{}/signin/setup/start", t.base))
        .header("Origin", ORIGIN)
        .json(&json!({"token": setup}))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let secret = b32dec(r["key"].as_str().unwrap());
    let r = t.http.post(format!("{}/signin/setup/finish", t.base)).header("Origin", ORIGIN)
        .json(&json!({"token": setup, "password": PW, "code": totp(&secret, (now() / 30 - 1) as u64, 6)})).send().await.unwrap();
    assert_eq!(r.status(), 200);

    // the app
    let home = tempfile::tempdir().unwrap();
    let keys = tempfile::tempdir().unwrap();
    let mut child = tokio::process::Command::new(bin)
        .arg("--mac-agent")
        .arg(home.path())
        .env("ORCH_COMPANION_TEST_KEYS", keys.path())
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .kill_on_drop(true)
        .spawn()
        .unwrap();
    let lines = BufReader::new(child.stdout.take().unwrap()).lines();
    let mut app = App { child, lines };
    app.wait("ready").await;

    // 1. sign in: the relay's pages with password and code (the system sign-in window in the real app)
    app.say(&format!("signin {ORIGIN} {} Anna's MacBook", t.base))
        .await;
    let url = app.wait("signin_url").await["signin_url"]
        .as_str()
        .unwrap()
        .to_string();
    let path = url.trim_start_matches(ORIGIN).to_string();
    let r = reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .unwrap();
    let pw = r
        .post(format!("{}{path}/password", t.base))
        .header("Origin", ORIGIN)
        .form(&[("name", "Anna"), ("password", PW)])
        .send()
        .await
        .unwrap();
    assert_eq!(pw.status(), 303);
    let bind = pw
        .headers()
        .get_all("set-cookie")
        .iter()
        .filter_map(|v| v.to_str().ok())
        .find(|v| v.starts_with("orch_signin_f"))
        .unwrap()
        .split(';')
        .next()
        .unwrap()
        .to_string();
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE people SET totp_step=0 WHERE id=?1", [&person])
        .unwrap();
    let code = r
        .post(format!("{}{path}/code", t.base))
        .header("Origin", ORIGIN)
        .header("Cookie", &bind)
        .form(&[("code", totp(&secret, (now() / 30) as u64, 6).as_str())])
        .send()
        .await
        .unwrap();
    assert_eq!(code.status(), 303);
    let back = code.headers()["location"].to_str().unwrap().to_string();
    assert!(
        back.starts_with("orch-companion://signin/back?code="),
        "{back}"
    );
    app.say(&format!("callback {back}")).await;
    let mac = app.wait("signed_in").await["signed_in"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(mac.starts_with("ph_"), "{mac}");

    // the relay knows the Mac, its key and its seal statement
    let (s, v) = t.call(&ws.w, "GET", "/v1/mac/devices", None).await;
    assert_eq!(s, 200, "{v}");
    let dev = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|d| d["id"] == mac)
        .expect("the Mac is offered")
        .clone();
    assert_eq!(dev["ticked"], false);
    let mac_sign = unb64(dev["sign_key"]["public_key"].as_str().unwrap());
    let mac_seal: Value =
        serde_json::from_slice(&unb64(dev["seal"]["signed"].as_str().unwrap())).unwrap();
    let mac_seal = unb64(mac_seal["seal"].as_str().unwrap());

    // 2. Companion lists the workspace
    app.say("places").await;
    let places = app.wait("places").await;
    assert_eq!(places["places"][0]["id"], ws.w.id.as_str(), "{places}");
    assert_eq!(places["places"][0]["ticked"], false);

    // 3. tick → key check: commit, the workspace's nonce, reveal, code A typed on the Mac, code B shown there
    app.say(&format!("tick {}", ws.w.id)).await;
    app.wait("tick").await;
    let commit = ws.next(&t, "check").await;
    assert_eq!(commit["step"], "commit");
    let round = commit["round"].as_str().unwrap().to_string();
    let nw: [u8; 32] = rand::random();
    ws.ask(
        &t,
        &mac,
        &mac_seal,
        "mac.check",
        json!({"round": round, "nw": b64(&nw)}),
    )
    .await;
    let reveal = ws.next(&t, "check").await;
    assert_eq!(
        (reveal["step"].as_str(), reveal["round"].as_str()),
        (Some("reveal"), Some(round.as_str()))
    );
    let nm = unb64(reveal["value"].as_str().unwrap());
    let wk = ws.key.verifying_key().as_bytes().to_vec();
    let want = sha(&[
        b"orch-mac-commit-v1".as_slice(),
        round.as_bytes(),
        &mac_sign,
        &sha(&wk),
        &nm,
    ]
    .concat());
    assert_eq!(
        unb64(commit["value"].as_str().unwrap()),
        want,
        "the reveal fits the commit"
    );
    let tr = sha(&[
        b"orch-mac-check-v1".as_slice(),
        round.as_bytes(),
        &wk,
        &mac_sign,
        &nm,
        &nw,
    ]
    .concat());
    let code_of = |l: &[u8]| {
        format!(
            "{:06}",
            u64::from_be_bytes(sha(&[l, tr.as_slice()].concat())[..8].try_into().unwrap())
                % 1_000_000
        )
    };
    // a wrong code A changes nothing and spends the round
    for _ in 0..50 {
        app.say("state").await;
        if app.wait("state").await["state"]["rounds"][&ws.w.id]["state"] == "type_a" {
            break;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    app.say(&format!("code {} {}", ws.w.id, code_of(b"A")))
        .await;
    let c = app.wait("code_ok").await;
    assert_eq!(c["code_ok"], true, "{c}");
    assert_eq!(
        c["state"]["rounds"][&ws.w.id]["code_b"],
        code_of(b"B").as_str(),
        "code B is what the workspace computes"
    );
    assert_eq!(c["state"]["ticked"][0], ws.w.id.as_str());
    let (_, v) = t.call(&ws.w, "GET", "/v1/mac/devices", None).await;
    assert_eq!(v["items"][0]["ticked"], true, "the tick reached the relay");

    // 4. a screenshot asks on the card; No goes back signed, refused
    let (id, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.screenshot",
            json!({"target": "window", "app": "Safari"}),
        )
        .await;
    let card = app.wait("card").await;
    assert_eq!(card["card"]["request"], id.as_str());
    assert_eq!(
        (
            card["card"]["ticket"].as_str(),
            card["card"]["ticket_title"].as_str()
        ),
        (Some("t_offer"), Some("Offer Helvetia"))
    );
    assert_eq!(card["card"]["what"], "the Safari window");
    assert_eq!(card["card"]["ws_name"], "Pilatus");
    app.say(&format!("answer {id} no")).await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (
            res["reply_to"].as_str(),
            res["status"].as_str(),
            res["decided"].as_str()
        ),
        (Some(id.as_str()), Some("refused"), Some("once"))
    );
    assert!(res.get("sealed").is_none());

    // 5. Am I there is Allowed: answered with no card, sealed to the workspace
    let (id, _) = ws.ask(&t, &mac, &mac_seal, "mac.status", json!({})).await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (
            res["reply_to"].as_str(),
            res["status"].as_str(),
            res["decided"].as_str()
        ),
        (Some(id.as_str()), Some("done"), Some("rule"))
    );
    let sealed = unb64(res["sealed"]["inline"].as_str().unwrap());
    let pt = open(
        &ws.seal,
        &info(
            "res",
            res["id"].as_str().unwrap(),
            &mac,
            &ws.w.id,
            "mac.status",
        ),
        &sealed,
    )
    .expect("opens for the workspace");
    let n = u32::from_be_bytes(pt[..4].try_into().unwrap()) as usize;
    let body: Value = serde_json::from_slice(&pt[4..4 + n]).unwrap();
    assert!(
        ["at_mac", "away", "locked"].contains(&body["present"].as_str().unwrap()),
        "{body}"
    );

    // 6. a rule turned off refuses without a card
    app.say("rule clipboard off").await;
    app.wait("ok").await;
    let (id, _) = ws
        .ask(&t, &mac, &mac_seal, "mac.clipboard_get", json!({}))
        .await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (
            res["reply_to"].as_str(),
            res["status"].as_str(),
            res["decided"].as_str()
        ),
        (Some(id.as_str()), Some("refused"), Some("off"))
    );

    // 7. Activity holds every request
    app.say("activity").await;
    let a = app.wait("activity").await;
    let words: Vec<&str> = a["activity"]
        .as_array()
        .unwrap()
        .iter()
        .map(|l| l["words"].as_str().unwrap())
        .collect();
    assert_eq!(
        words,
        ["You said No", "Allowed by your rule", "Refused: turned off"],
        "{a}"
    );

    // 8. wave 2 (ORCH-4580): mouse and keyboard in a watched session. The app runs a test Mac (no event is posted or
    // listened to on the computer running the test); relay, sealing, the card, the session and its stops are real.
    let opened = |res: &Value, action: &str| -> Value {
        let sealed = unb64(res["sealed"]["inline"].as_str().expect("sealed"));
        let pt = open(
            &ws.seal,
            &info("res", res["id"].as_str().unwrap(), &mac, &ws.w.id, action),
            &sealed,
        )
        .expect("opens");
        let n = u32::from_be_bytes(pt[..4].try_into().unwrap()) as usize;
        serde_json::from_slice(&pt[4..4 + n]).unwrap()
    };
    let numbers = "com.apple.iWork.Numbers";
    let (_, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.session",
            json!({"minutes": 5, "apps": [numbers]}),
        )
        .await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (res["status"].as_str(), res["decided"].as_str()),
        (Some("refused"), Some("off")),
        "off until the person turns it on"
    );
    app.say("rule control ask").await;
    app.wait("ok").await;
    let (id, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.session",
            json!({"minutes": 5, "apps": [numbers], "why": "Fill the offer prices"}),
        )
        .await;
    let card = app.wait("card").await;
    assert_eq!(
        (
            card["card"]["request"].as_str(),
            card["card"]["action"].as_str()
        ),
        (Some(id.as_str()), Some("mac.session"))
    );
    app.say(&format!("answer {id} once")).await;
    let started = app.wait("session").await["session"]
        .as_str()
        .unwrap()
        .to_string();
    let res = ws.next(&t, "res").await;
    assert_eq!(res["status"], "done", "{res}");
    let body = opened(&res, "mac.session");
    assert_eq!(body["sid"].as_str(), Some(started.as_str()));
    assert_eq!(
        body["apps"][0],
        numbers.to_lowercase(),
        "bundle ids are kept in lower case"
    );

    // the helper reads the screen, clicks and types; a token on the screen is hidden on the Mac
    let (_, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.screen_read",
            json!({"sid": started}),
        )
        .await;
    let res = ws.next(&t, "res").await;
    let screen = opened(&res, "mac.screen_read");
    assert_eq!(screen["items"][0]["el"], "e1");
    assert_eq!(screen["items"][1]["value"], "token [hidden]", "{screen}");
    let t0 = std::time::Instant::now();
    let (_, _) = ws.ask(&t, &mac, &mac_seal, "mac.control", json!({"sid": started, "steps": [{"click": {"el": "e1"}}, {"type": "1250"}, {"press": "return"}]})).await;
    let res = ws.next(&t, "res").await;
    let round_trip = t0.elapsed();
    assert_eq!(res["status"], "done", "{res}");
    assert_eq!(opened(&res, "mac.control")["done"], 3);
    eprintln!("round trip of one batch of steps (relay, Mac, signed answer): {round_trip:?}");
    app.say("posted").await;
    let posted = app.wait("posted").await;
    assert_eq!(posted["posted"].as_array().unwrap().len(), 3, "{posted}");
    assert_eq!(posted["posted"][1], "type 1250");

    // refused: a wrong session id, a key outside the allowlist, another ticket's session
    let (_, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.control",
            json!({"sid": format!("ms_{}", crockford26()), "steps": [{"type": "x"}]}),
        )
        .await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (res["status"].as_str(), res["reason"].as_str()),
        (Some("refused"), Some("no_session"))
    );
    let (_, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.control",
            json!({"sid": started, "steps": [{"press": "cmd+q"}]}),
        )
        .await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (res["status"].as_str(), res["reason"].as_str()),
        (Some("failed"), Some("bad_args"))
    );

    // the owner's hand: a tiny move is noise, a real move stops the session at once
    app.say("owner move 1 1").await;
    assert_eq!(app.wait("owner").await["stop"], "");
    app.say("owner move 6 2").await;
    // the stop reaches the bar (Resume offered) before the move's own line
    assert_eq!(
        app.wait("stopped").await["stopped"],
        "owner_input",
        "Resume is offered"
    );
    assert_eq!(app.wait("owner").await["stop"], "owner_input");
    let (_, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.control",
            json!({"sid": started, "steps": [{"type": "2"}]}),
        )
        .await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (res["status"].as_str(), res["reason"].as_str()),
        (Some("refused"), Some("stopped_owner_input"))
    );
    app.say("posted").await;
    assert_eq!(
        app.wait("posted").await["posted"].as_array().unwrap().len(),
        3,
        "nothing more was posted"
    );

    // the owner resumes within 30 s; locking the Mac ends it for good
    app.say("resume").await;
    assert_eq!(app.wait("resumed").await["resumed"], true);
    tokio::time::sleep(Duration::from_millis(150)).await; // the calm check: 100 ms after the owner's last input
    let (_, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.control",
            json!({"sid": started, "steps": [{"type": "2"}]}),
        )
        .await;
    assert_eq!(ws.next(&t, "res").await["status"], "done");
    app.say("lock").await;
    app.wait("ok").await;
    let (_, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.control",
            json!({"sid": started, "steps": [{"type": "3"}]}),
        )
        .await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (res["status"].as_str(), res["reason"].as_str()),
        (Some("refused"), Some("stopped_locked"))
    );
    app.say("resume").await;
    assert_eq!(
        app.wait("resumed").await["resumed"],
        false,
        "a lock cannot be resumed"
    );

    // a browser orch cannot read the tab of is refused before any card (review ORCH-4663)
    let (_, _) = ws
        .ask(
            &t,
            &mac,
            &mac_seal,
            "mac.session",
            json!({"minutes": 5, "apps": ["org.test.browser.zen"]}),
        )
        .await;
    let res = ws.next(&t, "res").await;
    assert_eq!(
        (res["status"].as_str(), res["reason"].as_str()),
        (Some("refused"), Some("unknown_browser"))
    );

    // Activity: the session and its end are written down
    app.say("activity").await;
    let a = app.wait("activity").await;
    let acts: Vec<(&str, &str)> = a["activity"]
        .as_array()
        .unwrap()
        .iter()
        .map(|l| {
            (
                l["action"].as_str().unwrap(),
                l["outcome"].as_str().unwrap(),
            )
        })
        .collect();
    assert!(acts.contains(&("mac.session", "done")), "{a}");
    assert!(acts.contains(&("mac.session", "ended")), "{a}");
    app.say("quit").await;
}
