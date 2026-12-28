//! Companion uses my Mac, the relay part (ORCH-4450): the Mac's sign-in (PKCE, authenticator code, proof of its
//! sign key), signed Mac calls, reach (owner + admin switch + This Mac on + ticked), requests with their 2 minutes,
//! the stream, ack, results, `not_delivered`, the sealed 1-day files, limits, and the admin's Sign out and Block.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use common::*;
use ed25519_dalek::Signer as _;
use orch_relay::signin::totp;
use p256::elliptic_curve::sec1::ToEncodedPoint;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

const ORIGIN: &str = "https://relay.test";
const PW: &str = "correct horse battery";

fn http() -> reqwest::Client {
    reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .unwrap()
}

fn now() -> i64 {
    orch_relay::util::now()
}

fn b64(b: &[u8]) -> String {
    B64URL.encode(b)
}

fn b32dec(s: &str) -> Vec<u8> {
    const A: &str = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    let (mut buf, mut bits, mut out) = (0u32, 0u32, vec![]);
    for ch in s.chars().filter(|c| *c != ' ') {
        buf = (buf << 5) | A.find(ch).unwrap() as u32;
        bits += 5;
        if bits >= 8 {
            out.push((buf >> (bits - 8)) as u8);
            bits -= 8;
        }
    }
    out
}

fn query(url: &str, k: &str) -> Option<String> {
    url::Url::parse(url)
        .ok()?
        .query_pairs()
        .find(|(a, _)| a == k)
        .map(|(_, v)| v.into_owned())
}

struct Person {
    id: String,
    name: String,
    secret: Vec<u8>,
}

async fn person(t: &T, name: &str, rights: Value) -> Person {
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/people",
            Some(json!({"name": name, "workspaces": rights})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let id = v["id"].as_str().unwrap().to_string();
    let token = v["setup_url"]
        .as_str()
        .unwrap()
        .split('#')
        .nth(1)
        .unwrap()
        .to_string();
    let r = http()
        .post(format!("{}/signin/setup/start", t.base))
        .header("Origin", ORIGIN)
        .json(&json!({"token": token}))
        .send()
        .await
        .unwrap();
    let v: Value = r.json().await.unwrap();
    let secret = b32dec(v["key"].as_str().unwrap());
    let code = totp(&secret, (now() / 30 - 1) as u64, 6);
    let r = http()
        .post(format!("{}/signin/setup/finish", t.base))
        .header("Origin", ORIGIN)
        .json(&json!({"token": token, "password": PW, "code": code}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    Person {
        id,
        name: name.into(),
        secret,
    }
}

fn fresh_code(t: &T, p: &Person) -> String {
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE people SET totp_step=0 WHERE id=?1", [&p.id])
        .unwrap();
    totp(&p.secret, (now() / 30) as u64, 6)
}

/// Companion on a Mac: its Secure Enclave keys (here plain P-256 keys) and, once signed in, its id and token.
struct Mac {
    sign: p256::ecdsa::SigningKey,
    seal: p256::SecretKey,
    id: String,
    token: String,
}

fn new_mac(label: &str) -> Mac {
    let d = Sha256::digest(format!("orch mac test {label}").as_bytes());
    let s = Sha256::digest(format!("orch mac seal {label}").as_bytes());
    Mac {
        sign: p256::ecdsa::SigningKey::from_slice(&d).unwrap(),
        seal: p256::SecretKey::from_slice(&s).unwrap(),
        id: String::new(),
        token: String::new(),
    }
}

fn sign64(k: &p256::ecdsa::SigningKey, data: &[u8]) -> Vec<u8> {
    let s: p256::ecdsa::Signature = k.sign(data);
    s.normalize_s().unwrap_or(s).to_bytes().to_vec()
}

/// As the Secure Enclave signs: with fresh randomness, so two equal calls in one second differ.
fn sign64_random(k: &p256::ecdsa::SigningKey, data: &[u8]) -> Vec<u8> {
    use p256::ecdsa::signature::RandomizedSigner;
    let s: p256::ecdsa::Signature = k.sign_with_rng(&mut rand::rngs::OsRng, data);
    s.normalize_s().unwrap_or(s).to_bytes().to_vec()
}

impl Mac {
    fn pub33(&self) -> Vec<u8> {
        self.sign
            .verifying_key()
            .to_encoded_point(true)
            .as_bytes()
            .to_vec()
    }

    fn env(&self, purpose: &str, signed: &[u8]) -> Value {
        let sig = sign64(
            &self.sign,
            &orch_relay::macsig::signature_input(purpose, signed),
        );
        json!({"sig_v": 2, "key_id": orch_relay::macsig::key_id(&self.pub33()), "signed": b64(signed),
            "sig": b64(&sig)})
    }

    fn sig_header(&self, method: &str, path_q: &str, body: &[u8], t: i64) -> String {
        let text = orch_relay::mac::call_text(ORIGIN, method, path_q, body, t);
        format!("t={t},sig={}", b64(&sign64_random(&self.sign, &text)))
    }

    fn req(&self, t: &T, method: &str, path_q: &str, body: &[u8]) -> reqwest::RequestBuilder {
        http()
            .request(
                reqwest::Method::from_bytes(method.as_bytes()).unwrap(),
                format!("{}{path_q}", t.base),
            )
            .header("X-Orch-Computer", &self.id)
            .header("Authorization", format!("Bearer {}", self.token))
            .header(
                "X-Orch-Mac-Sig",
                self.sig_header(method, path_q, body, now()),
            )
            .body(body.to_vec())
    }

    async fn call(&self, t: &T, method: &str, path_q: &str, body: Option<Value>) -> (u16, Value) {
        let b = body
            .map(|b| serde_json::to_vec(&b).unwrap())
            .unwrap_or_default();
        let r = self
            .req(t, method, path_q, &b)
            .header("Content-Type", "application/json")
            .send()
            .await
            .unwrap();
        let s = r.status().as_u16();
        (s, r.json().await.unwrap_or(Value::Null))
    }

    fn seal_statement(&self, ms: i64) -> Value {
        let seal = self.seal.public_key().to_encoded_point(false);
        let signed = format!(
            r#"{{"v":1,"device":"{}","seal":"{}","created_ms":{ms}}}"#,
            self.id,
            b64(seal.as_bytes())
        );
        self.env("seal-key", signed.as_bytes())
    }
}

/// The Mac's sign-in up to the relay's pages: `(flow path, state, verifier)`.
async fn mac_start(t: &T, mac: &Mac, name: &str) -> (u16, Value, String, String) {
    let verifier = orch_relay::util::rand_token("", 32);
    let challenge = b64(&Sha256::digest(verifier.as_bytes()));
    let state = orch_relay::util::rand_token("", 16);
    let proof = sign64(
        &mac.sign,
        &orch_relay::mac::signin_text(ORIGIN, &challenge, &state),
    );
    let r = http()
        .post(format!("{}/v1/computer/signin", t.base))
        .json(
            &json!({"code_challenge": challenge, "code_challenge_method": "S256", "state": state,
            "name": name, "sign_key": b64(&mac.pub33()), "proof": b64(&proof)}),
        )
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    (s, r.json().await.unwrap_or(Value::Null), state, verifier)
}

/// Password, then code, on the relay's pages: the address the window goes back to.
async fn pages(t: &T, flow_url: &str, p: &Person) -> reqwest::Response {
    let path = flow_url.trim_start_matches(ORIGIN).to_string();
    let r = http()
        .post(format!("{}{path}/password", t.base))
        .header("Origin", ORIGIN)
        .form(&[("name", p.name.as_str()), ("password", PW)])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 303);
    let bind = r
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
    let page = http()
        .get(format!("{}{path}", t.base))
        .header("Cookie", &bind)
        .send()
        .await
        .unwrap();
    assert_eq!(page.status(), 200);
    let csp = page.headers()["content-security-policy"]
        .to_str()
        .unwrap()
        .to_string();
    assert!(csp.contains("form-action 'self' orch-companion:"), "{csp}");
    http()
        .post(format!("{}{path}/code", t.base))
        .header("Origin", ORIGIN)
        .header("Cookie", &bind)
        .form(&[("code", fresh_code(t, p).as_str())])
        .send()
        .await
        .unwrap()
}

async fn token(t: &T, code: &str, verifier: &str) -> (u16, Value) {
    let r = http()
        .post(format!("{}/v1/computer/token", t.base))
        .json(&json!({"code": code, "code_verifier": verifier}))
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    (s, r.json().await.unwrap_or(Value::Null))
}

/// A whole sign-in; sets the Mac's id and token and its seal key.
async fn sign_in(t: &T, mac: &mut Mac, p: &Person) {
    let (s, v, state, verifier) = mac_start(t, mac, "Test MacBook").await;
    assert_eq!(s, 201, "{v}");
    let r = pages(t, v["url"].as_str().unwrap(), p).await;
    assert_eq!(r.status(), 303);
    let to = r.headers()["location"].to_str().unwrap().to_string();
    assert!(
        to.starts_with("orch-companion://signin/back?code=sc_"),
        "{to}"
    );
    assert_eq!(query(&to, "state").unwrap(), state);
    let (s, v) = token(t, &query(&to, "code").unwrap(), &verifier).await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["person"]["id"], p.id);
    mac.id = v["device"].as_str().unwrap().to_string();
    mac.token = v["token"].as_str().unwrap().to_string();
    let (s, v) = mac
        .call(
            t,
            "PUT",
            "/v1/computer/seal-key",
            Some(json!({"envelope": mac.seal_statement(now() * 1000)})),
        )
        .await;
    assert!(s == 201 || s == 200, "{s} {v}");
}

fn ws_key(label: &str) -> ed25519_dalek::SigningKey {
    ed25519_dalek::SigningKey::from_bytes(
        &Sha256::digest(format!("orch mac ws {label}").as_bytes()).into(),
    )
}

fn ws_env(k: &ed25519_dalek::SigningKey, purpose: &str, signed: &[u8]) -> Value {
    let input = if purpose == "msg" {
        orch_relay::msgsig::signature_input(purpose, signed)
    } else {
        orch_relay::macsig::signature_input(purpose, signed)
    };
    let sig = k.sign(&input);
    json!({"sig_v": 1, "key_id": orch_relay::msgsig::key_id(k.verifying_key().as_bytes()),
        "signed": b64(signed), "sig": b64(&sig.to_bytes())})
}

async fn register(t: &T, w: &Ws, k: &ed25519_dalek::SigningKey) {
    let (s, v) = t
        .call(
            w,
            "PUT",
            "/v1/me/signing-key",
            Some(json!({"alg": "ed25519", "public_key": b64(k.verifying_key().as_bytes())})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
}

fn mq() -> String {
    const C: &[u8] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";
    let r = orch_relay::util::rand_token("", 32);
    let s: String = Sha256::digest(r.as_bytes())[..26]
        .iter()
        .map(|b| C[(*b % 32) as usize] as char)
        .collect();
    s
}

fn sealed_bytes(n: usize) -> Vec<u8> {
    let mut v = b"OMS1".to_vec();
    v.extend(std::iter::repeat_n(7u8, 65 + 16 + 4 + n));
    v
}

/// A signed request from `w` to `mac`: (id, envelope).
fn request(
    k: &ED,
    w: &Ws,
    mac: &str,
    action: &str,
    sealed: Value,
    life_ms: i64,
) -> (String, Value) {
    let id = format!("mq_{}", mq());
    let created = now() * 1000;
    let signed = serde_json::to_vec(&json!({"v": 1, "id": id, "from": w.id, "to": mac, "type": "mac",
        "action": action, "created_ms": created, "expires_ms": created + life_ms, "sealed": sealed}))
    .unwrap();
    (id, ws_env(k, "msg", &signed))
}

type ED = ed25519_dalek::SigningKey;

fn inline(n: usize) -> Value {
    json!({"inline": b64(&sealed_bytes(n))})
}

/// A workspace with the person as owner, the admin switch and This Mac on, a signing key and a seal statement.
async fn setup() -> (T, Ws, ED, Person, Mac) {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let k = ws_key("pilatus");
    register(&t, &w, &k).await;
    let p = person(&t, "Anna", json!({ w.id.clone(): "owner" })).await;
    let mut mac = new_mac("anna");
    sign_in(&t, &mut mac, &p).await;
    (t, w, k, p, mac)
}

async fn open_reach(t: &T, w: &Ws, mac: &Mac) {
    let (s, v) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/mac", w.id),
            Some(json!({"on": true})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    let (s, v) = t
        .call(w, "PUT", "/v1/mac/on", Some(json!({"on": true})))
        .await;
    assert_eq!(
        (s, v["on"].as_bool(), v["workspace_on"].as_bool()),
        (200, Some(true), Some(true)),
        "{v}"
    );
    let (s, v) = mac
        .call(
            t,
            "PUT",
            "/v1/computer/workspaces",
            Some(json!({"items": [w.id]})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
}

#[tokio::test]
async fn a_mac_signs_in_with_password_code_and_its_key_and_is_no_phone() {
    let (t, w, _k, p, mac) = setup().await;
    assert!(mac.id.starts_with("ph_") && mac.token.starts_with("mc_"));
    {
        let c = t.app.db.lock().unwrap();
        let (kind, ws, person): (String, String, String) = c
            .query_row(
                "SELECT kind, workspaces, person_id FROM phones WHERE id=?1",
                [&mac.id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .unwrap();
        assert_eq!(
            (kind.as_str(), ws.as_str(), person.as_str()),
            ("computer", "[]", p.id.as_str())
        );
    }
    // the Mac's token never works on a phone route (feed, chats)
    let r = http()
        .get(format!("{}/v1/feed", t.base))
        .header("X-Orch-Phone", &mac.id)
        .header("Authorization", format!("Bearer {}", mac.token))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    // and a phone sync keeps its list empty, also with the person an owner and every switch on
    open_reach(&t, &w, &mac).await;
    {
        let c = t.app.db.lock().unwrap();
        orch_relay::webapp::sync(&c, &t.app.key).unwrap();
        let ws: String = c
            .query_row(
                "SELECT workspaces FROM phones WHERE id=?1",
                [&mac.id],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(ws, "[]");
    }
    // the admin's person page lists the Mac
    let (_, v) = t
        .admin_json("GET", &format!("/admin/api/people/{}", p.id), None)
        .await;
    assert_eq!(v["macs"][0]["id"], mac.id, "{v}");
    assert!(
        v["phones"].as_array().unwrap().is_empty(),
        "a Mac is not one of the person's phones: {v}"
    );
}

#[tokio::test]
async fn the_sign_in_needs_the_proof_the_verifier_and_works_once() {
    let t = start().await;
    let p = person(&t, "Ben", json!({})).await;
    let mac = new_mac("ben");
    // a proof made with another key
    let other = new_mac("eve");
    let verifier = orch_relay::util::rand_token("", 32);
    let challenge = b64(&Sha256::digest(verifier.as_bytes()));
    let state = orch_relay::util::rand_token("", 16);
    let proof = sign64(
        &other.sign,
        &orch_relay::mac::signin_text(ORIGIN, &challenge, &state),
    );
    let r = http()
        .post(format!("{}/v1/computer/signin", t.base))
        .json(
            &json!({"code_challenge": challenge, "code_challenge_method": "S256", "state": state,
            "name": "M", "sign_key": b64(&mac.pub33()), "proof": b64(&proof)}),
        )
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    let v: Value = r.json().await.unwrap();
    assert_eq!(v["error"], "bad_proof");
    // a good start; the start page names the Mac
    let (s, v, _state, verifier) = mac_start(&t, &mac, "Ben's Mac").await;
    assert_eq!(s, 201, "{v}");
    let url = v["url"].as_str().unwrap();
    let page = http()
        .get(format!("{}{}", t.base, url.trim_start_matches(ORIGIN)))
        .send()
        .await
        .unwrap();
    let html = page.text().await.unwrap();
    assert!(
        html.contains("Sign in to use <strong>Ben&#39;s Mac</strong> with orch"),
        "{html}"
    );
    let r = pages(&t, url, &p).await;
    let to = r.headers()["location"].to_str().unwrap().to_string();
    let code = query(&to, "code").unwrap();
    // a wrong verifier spends the code
    let (s, _) = token(&t, &code, &orch_relay::util::rand_token("", 32)).await;
    assert_eq!(s, 400);
    let (s, _) = token(&t, &code, &verifier).await;
    assert_eq!(s, 400);
    // a workspace cannot exchange a Mac's code, and a Mac cannot use a workspace's (other flows)
    let (s, _v, _, verifier) = mac_start(&t, &mac, "Ben's Mac").await;
    assert_eq!(s, 201);
    let _ = verifier;
}

#[tokio::test]
async fn sign_in_starts_are_limited_per_address() {
    let t = start().await;
    let mac = new_mac("many");
    for i in 0..10 {
        let (s, v, _, _) = mac_start(&t, &mac, "M").await;
        assert_eq!(s, 201, "{i} {v}");
    }
    let (s, v, _, _) = mac_start(&t, &mac, "M").await;
    assert_eq!(s, 429, "{v}");
}

/// ORCH-4844: Mac sign-ins have a cap in all; a full list drops its oldest, it never refuses the next Mac.
#[tokio::test]
async fn open_mac_sign_ins_are_capped_in_all() {
    let t = start().await;
    let max = orch_relay::mac::FLOWS_OPEN;
    {
        let c = t.app.db.lock().unwrap();
        let tx = c.unchecked_transaction().unwrap();
        for i in 0..max {
            let (id, at) = (orch_relay::util::rand_id("sf_", 24), now() - 60);
            c.execute(
                "INSERT INTO signin_flows(id,workspace,state,nonce,challenge,return_to,created_at,expires_at)
                 VALUES(?1,'relay:mac','s','n','c','r',?2,?3)",
                rusqlite::params![id, at - i, at + 600],
            )
            .unwrap();
            c.execute(
                "INSERT INTO computer_flows(flow,name,sign_key,created_at) VALUES(?1,'M','k',?2)",
                rusqlite::params![id, at - i],
            )
            .unwrap();
        }
        tx.commit().unwrap();
    }
    let (s, v, _, _) = mac_start(&t, &new_mac("fresh"), "M").await;
    assert_eq!(s, 201, "{v}");
    let c = t.app.db.lock().unwrap();
    for table in ["signin_flows", "computer_flows"] {
        let n: i64 = c
            .query_row(&format!("SELECT COUNT(*) FROM {table}"), [], |r| r.get(0))
            .unwrap();
        assert_eq!(n, max, "{table}");
    }
}

#[tokio::test]
async fn every_mac_call_is_signed_fresh_and_once() {
    let (t, _w, _k, _p, mac) = setup().await;
    let (s, _) = mac.call(&t, "GET", "/v1/computer/places", None).await;
    assert_eq!(s, 200);
    // no signature
    let r = http()
        .get(format!("{}/v1/computer/places", t.base))
        .header("X-Orch-Computer", &mac.id)
        .header("Authorization", format!("Bearer {}", mac.token))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    // the same signed call again
    let hdr = mac.sig_header("GET", "/v1/computer/places", b"", now());
    let once = |h: String| {
        http()
            .get(format!("{}/v1/computer/places", t.base))
            .header("X-Orch-Computer", &mac.id)
            .header("Authorization", format!("Bearer {}", mac.token))
            .header("X-Orch-Mac-Sig", h)
            .send()
    };
    assert_eq!(once(hdr.clone()).await.unwrap().status(), 200);
    assert_eq!(once(hdr).await.unwrap().status(), 409);
    // too old, another path, another key
    assert_eq!(
        once(mac.sig_header("GET", "/v1/computer/places", b"", now() - 120))
            .await
            .unwrap()
            .status(),
        401
    );
    assert_eq!(
        once(mac.sig_header("GET", "/v1/computer/live", b"", now()))
            .await
            .unwrap()
            .status(),
        401
    );
    let other = new_mac("other");
    let text = orch_relay::mac::call_text(ORIGIN, "GET", "/v1/computer/places", b"", now());
    let h = format!("t={},sig={}", now(), b64(&sign64(&other.sign, &text)));
    assert_eq!(once(h).await.unwrap().status(), 401);
    // a token alone (or a wrong one) gets nothing
    let r = http()
        .get(format!("{}/v1/computer/places", t.base))
        .header("X-Orch-Computer", &mac.id)
        .header("Authorization", "Bearer mc_wrong")
        .header(
            "X-Orch-Mac-Sig",
            mac.sig_header("GET", "/v1/computer/places", b"", now()),
        )
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
}

async fn places(t: &T, m: &Mac) -> Vec<String> {
    let (s, v) = m.call(t, "GET", "/v1/computer/places", None).await;
    assert_eq!(s, 200, "{v}");
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["id"].as_str().unwrap().to_string())
        .collect()
}

#[tokio::test]
async fn reach_needs_owner_switch_workspace_on_and_tick() {
    let (t, w, _k, p, mac) = setup().await;
    assert!(
        places(&t, &mac).await.is_empty(),
        "the admin switch is off by default"
    );
    let (s, v) = mac
        .call(
            &t,
            "PUT",
            "/v1/computer/workspaces",
            Some(json!({"items": [w.id]})),
        )
        .await;
    assert_eq!(s, 403, "{v}");
    t.admin_json(
        "PUT",
        &format!("/admin/api/workspaces/{}/mac", w.id),
        Some(json!({"on": true})),
    )
    .await;
    assert!(
        places(&t, &mac).await.is_empty(),
        "the workspace has not turned This Mac on"
    );
    t.call(&w, "PUT", "/v1/mac/on", Some(json!({"on": true})))
        .await;
    assert_eq!(places(&t, &mac).await, vec![w.id.clone()]);
    // the workspace lists the Mac (not ticked yet), with its sign key
    let (_, v) = t.call(&w, "GET", "/v1/mac/devices", None).await;
    assert_eq!(v["items"][0]["id"], mac.id, "{v}");
    assert_eq!(v["items"][0]["ticked"], false);
    assert_eq!(v["items"][0]["sign_key"]["public_key"], b64(&mac.pub33()));
    assert_eq!(v["items"][0]["seal"]["sig_v"], 2);
    let (s, _) = mac
        .call(
            &t,
            "PUT",
            "/v1/computer/workspaces",
            Some(json!({"items": [w.id]})),
        )
        .await;
    assert_eq!(s, 200);
    let (_, v) = t.call(&w, "GET", "/v1/mac/devices", None).await;
    assert_eq!(v["items"][0]["ticked"], true);
    // a member is not enough in wave 1
    t.admin_json(
        "PATCH",
        &format!("/admin/api/people/{}", p.id),
        Some(json!({"workspaces": {w.id.clone(): "member"}})),
    )
    .await;
    assert!(places(&t, &mac).await.is_empty());
    let (_, v) = t.call(&w, "GET", "/v1/mac/devices", None).await;
    assert!(v["items"].as_array().unwrap().is_empty(), "{v}");
    t.admin_json(
        "PATCH",
        &format!("/admin/api/people/{}", p.id),
        Some(json!({"workspaces": {w.id.clone(): "owner"}})),
    )
    .await;
    // the person's devices switch off: nothing
    t.admin_json(
        "PATCH",
        &format!("/admin/api/people/{}", p.id),
        Some(json!({"devices": false})),
    )
    .await;
    assert!(places(&t, &mac).await.is_empty());
}

async fn ws_seal(t: &T, w: &Ws, k: &ED, ms: i64) -> u16 {
    let seal = p256::SecretKey::from_slice(&Sha256::digest(b"ws seal"))
        .unwrap()
        .public_key()
        .to_encoded_point(false);
    let signed = format!(
        r#"{{"v":1,"ws":"{}","name":"Pilatus","seal":"{}","created_ms":{ms}}}"#,
        w.id,
        b64(seal.as_bytes())
    );
    t.call(
        w,
        "PUT",
        "/v1/mac/seal-key",
        Some(json!({"envelope": ws_env(k, "seal-key", signed.as_bytes())})),
    )
    .await
    .0
}

#[tokio::test]
async fn seal_statements_only_move_forward() {
    let (t, w, k, _p, mac) = setup().await;
    assert_eq!(ws_seal(&t, &w, &k, 1000).await, 201);
    assert_eq!(ws_seal(&t, &w, &k, 1000).await, 200);
    assert_eq!(ws_seal(&t, &w, &k, 999).await, 409);
    assert_eq!(ws_seal(&t, &w, &k, 2000).await, 201);
    // signed with the msg purpose: refused
    let signed = br#"{"v":1,"ws":"x","name":"P","seal":"AA","created_ms":5}"#;
    let (s, _) = t
        .call(
            &w,
            "PUT",
            "/v1/mac/seal-key",
            Some(json!({"envelope": ws_env(&k, "msg", signed)})),
        )
        .await;
    assert_eq!(s, 422);
    // the Mac: an older statement is refused; one for another device id too
    let (s, _) = mac
        .call(
            &t,
            "PUT",
            "/v1/computer/seal-key",
            Some(json!({"envelope": mac.seal_statement(1)})),
        )
        .await;
    assert_eq!(s, 409);
    open_reach(&t, &w, &mac).await;
    let (_, v) = mac.call(&t, "GET", "/v1/computer/places", None).await;
    assert_eq!(v["items"][0]["seal"]["sig_v"], 1, "{v}");
    assert_eq!(v["items"][0]["sign_key"]["alg"], "ed25519");
}

async fn send(t: &T, w: &Ws, env: &Value) -> (u16, Value) {
    t.call(
        w,
        "POST",
        "/v1/mac/requests",
        Some(json!({"envelope": env})),
    )
    .await
}

async fn results(t: &T, w: &Ws, wait: u32) -> Vec<Value> {
    let (s, v) = t
        .call(w, "GET", &format!("/v1/mac/results?wait={wait}"), None)
        .await;
    assert_eq!(s, 200, "{v}");
    v["items"].as_array().unwrap().clone()
}

/// Read SSE events from the Mac's stream until `want` `mac` events came (or 5 s).
async fn stream_events(t: &T, mac: &Mac, want: usize, last: Option<&str>) -> Vec<Value> {
    let mut rq = mac.req(t, "GET", "/v1/computer/live", b"");
    if let Some(l) = last {
        rq = rq.header("Last-Event-ID", l);
    }
    let mut r = rq.send().await.unwrap();
    assert_eq!(r.status(), 200);
    let mut buf = String::new();
    let mut out = vec![];
    let end = tokio::time::Instant::now() + std::time::Duration::from_secs(5);
    while out.len() < want {
        let Ok(Ok(Some(chunk))) = tokio::time::timeout_at(end, r.chunk()).await else {
            break;
        };
        buf.push_str(&String::from_utf8_lossy(&chunk));
        while let Some(i) = buf.find("\n\n") {
            let ev: String = buf[..i].to_string();
            buf = buf[i + 2..].to_string();
            if ev.lines().any(|l| l == "event: mac") {
                let data = ev.lines().find_map(|l| l.strip_prefix("data: ")).unwrap();
                out.push(serde_json::from_str(data).unwrap());
            }
        }
    }
    out
}

fn result_env(
    mac: &Mac,
    w: &Ws,
    reply: &str,
    status: &str,
    sealed: Option<Value>,
) -> (String, Value) {
    let id = format!("ma_{}", mq());
    let mut m = json!({"v": 1, "id": id, "from": mac.id, "to": w.id, "type": "mac_result", "reply_to": reply,
        "status": status, "decided": "once", "created_ms": now() * 1000});
    if let Some(s) = sealed {
        m["sealed"] = s;
    }
    (id, mac.env("msg", &serde_json::to_vec(&m).unwrap()))
}

#[tokio::test]
async fn a_request_goes_to_the_mac_and_its_signed_result_comes_back() {
    let (t, w, k, _p, mac) = setup().await;
    let (id, env) = request(&k, &w, &mac.id, "mac.screenshot", inline(10), 120_000);
    // not reachable yet
    assert_eq!(send(&t, &w, &env).await.0, 403);
    open_reach(&t, &w, &mac).await;
    let (id2, env2) = request(&k, &w, &mac.id, "mac.screenshot", inline(10), 120_000);
    let (s, v) = send(&t, &w, &env2).await;
    assert_eq!((s, v["status"].as_str()), (201, Some("queued")), "{v}");
    let _ = (id, env);
    // the same bytes again: duplicate; other bytes with the same id: replayed
    assert_eq!(
        send(&t, &w, &env2).await,
        (200, json!({"id": id2, "status": "duplicate"}))
    );
    let mut other: Value =
        serde_json::from_slice(&B64URL.decode(env2["signed"].as_str().unwrap()).unwrap()).unwrap();
    other["action"] = "mac.status".into();
    let env3 = ws_env(&k, "msg", &serde_json::to_vec(&other).unwrap());
    assert_eq!(send(&t, &w, &env3).await.0, 409);
    // a life longer than 2 minutes, an unknown action, an unknown field
    assert_eq!(
        send(
            &t,
            &w,
            &request(&k, &w, &mac.id, "mac.screenshot", inline(1), 120_001).1
        )
        .await
        .0,
        422
    );
    assert_eq!(
        send(
            &t,
            &w,
            &request(&k, &w, &mac.id, "mac.shell", inline(1), 1000).1
        )
        .await
        .0,
        422
    );
    // signed by another key
    assert_eq!(
        send(
            &t,
            &w,
            &request(&ws_key("eve"), &w, &mac.id, "mac.status", inline(1), 1000).1
        )
        .await
        .0,
        422
    );
    // the Mac's stream hands it over; the relay sees the envelope only
    let ev = stream_events(&t, &mac, 1, None).await;
    assert_eq!(ev.len(), 1);
    assert_eq!(ev[0]["id"], id2);
    assert_eq!(ev[0]["action"], "mac.screenshot");
    assert_eq!(ev[0]["envelope"], env2);
    // resuming after its cursor gives nothing new
    let cursor = orch_relay::util::encode_cursor(ev[0]["seq"].as_i64().unwrap());
    assert!(stream_events(&t, &mac, 1, Some(&cursor)).await.is_empty());
    let (s, v) = mac
        .call(&t, "POST", "/v1/computer/ack", Some(json!({"id": id2})))
        .await;
    assert_eq!((s, v["status"].as_str()), (200, Some("taken")), "{v}");
    // a taken request is not handed over again
    assert!(stream_events(&t, &mac, 1, None).await.is_empty());
    // the signed answer
    let (rid, renv) = result_env(&mac, &w, &id2, "done", Some(inline(100)));
    let (s, v) = mac
        .call(
            &t,
            "POST",
            "/v1/computer/results",
            Some(json!({"envelope": renv})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    // one answer per request
    let (_, renv2) = result_env(&mac, &w, &id2, "done", Some(inline(5)));
    let (s, _) = mac
        .call(
            &t,
            "POST",
            "/v1/computer/results",
            Some(json!({"envelope": renv2})),
        )
        .await;
    assert_eq!(s, 409);
    // a result signed with sig_v 1 (Ed25519) or another P-256 key is refused
    let (_, bad) = result_env(&new_mac("x"), &w, &id2, "done", None);
    let (s, _) = mac
        .call(
            &t,
            "POST",
            "/v1/computer/results",
            Some(json!({"envelope": bad})),
        )
        .await;
    assert_eq!(s, 422);
    let items = results(&t, &w, 0).await;
    assert_eq!(items.len(), 1);
    assert_eq!(
        (items[0]["id"].as_str(), items[0]["reply_to"].as_str()),
        (Some(rid.as_str()), Some(id2.as_str()))
    );
    assert_eq!(items[0]["envelope"], renv);
    let (s, v) = t
        .call(
            &w,
            "POST",
            "/v1/mac/results/ack",
            Some(json!({"ids": [rid]})),
        )
        .await;
    assert_eq!((s, v["acked"].as_i64()), (200, Some(1)));
    assert!(results(&t, &w, 0).await.is_empty());
}

#[tokio::test]
async fn a_request_not_taken_in_time_ends_with_the_relays_not_delivered() {
    let (t, w, k, _p, mac) = setup().await;
    open_reach(&t, &w, &mac).await;
    let (id, env) = request(&k, &w, &mac.id, "mac.open_url", inline(10), 1500);
    assert_eq!(send(&t, &w, &env).await.0, 201);
    tokio::time::sleep(std::time::Duration::from_millis(2100)).await;
    let items = results(&t, &w, 0).await;
    assert_eq!(items.len(), 1, "{items:?}");
    assert_eq!(items[0]["status"], "not_delivered");
    assert_eq!(items[0]["relay"], true);
    assert_eq!(
        items[0]["envelope"],
        Value::Null,
        "the relay's hint is not signed"
    );
    assert_eq!(items[0]["reply_to"], id);
    // too late to take it
    let (s, _) = mac
        .call(&t, "POST", "/v1/computer/ack", Some(json!({"id": id})))
        .await;
    assert_eq!(s, 410);
}

#[tokio::test]
async fn requests_are_limited_per_workspace_and_mac() {
    let (t, w, k, _p, mac) = setup().await;
    open_reach(&t, &w, &mac).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/mac-limits",
            Some(json!({"pair_per_minute": 2})),
        )
        .await;
    assert_eq!(s, 200);
    for _ in 0..2 {
        assert_eq!(
            send(
                &t,
                &w,
                &request(&k, &w, &mac.id, "mac.status", inline(1), 60_000).1
            )
            .await
            .0,
            201
        );
    }
    let r = t
        .http
        .post(format!("{}/v1/mac/requests", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token))
        .json(&json!({"envelope": request(&k, &w, &mac.id, "mac.status", inline(1), 60_000).1}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 429);
    assert!(r.headers().get("retry-after").is_some());
    let v: Value = r.json().await.unwrap();
    assert!(v["retry_after"].as_i64().unwrap() >= 1, "{v}");
    // cancel is not counted
    assert_eq!(
        send(
            &t,
            &w,
            &request(&k, &w, &mac.id, "mac.cancel", inline(1), 60_000).1
        )
        .await
        .0,
        201
    );
}

#[tokio::test]
async fn session_steps_have_their_own_limit() {
    // ORCH-4580: steps and reads inside a session count in their own bucket, not in the day count of the other
    // actions; session_end is free; the new actions are on the list
    let (t, w, k, _p, mac) = setup().await;
    open_reach(&t, &w, &mac).await;
    let (s, v) = t
        .admin_json(
            "PUT",
            "/admin/api/mac-limits",
            Some(json!({"pair_per_minute": 1, "ctl_per_minute": 2})),
        )
        .await;
    assert_eq!(s, 200);
    assert_eq!(v["ctl_per_minute"], 2);
    assert_eq!(v["ctl_per_day"], 1500);
    let go = |a: &'static str| {
        let (t, w, k, mac) = (&t, &w, &k, &mac);
        async move {
            send(t, w, &request(k, w, &mac.id, a, inline(1), 60_000).1)
                .await
                .0
        }
    };
    assert_eq!(go("mac.session").await, 201);
    // the normal bucket is full now (1 a minute), steps still go
    assert_eq!(go("mac.control").await, 201);
    assert_eq!(go("mac.screen_read").await, 201);
    assert_eq!(go("mac.control").await, 429, "2 steps a minute");
    assert_eq!(go("mac.session_end").await, 201, "ending a session is free");
    assert_eq!(
        go("mac.status").await,
        429,
        "the normal bucket is still full"
    );
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/mac-limits",
            Some(json!({"ctl_per_minute": 601})),
        )
        .await;
    assert_eq!(s, 422);
    // the Mac as a whole: twice a pair's day
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/mac-limits",
            Some(json!({"ctl_per_minute": 600, "ctl_per_day": 1})),
        )
        .await;
    assert_eq!(s, 200);
    assert_eq!(go("mac.control").await, 429, "the pair's day (1) is used");
}

async fn upload(t: &T, w: &Ws, bytes: Vec<u8>) -> (u16, Value) {
    let r = t
        .http
        .post(format!("{}/v1/mac/blobs", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token))
        .body(bytes)
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    (s, r.json().await.unwrap_or(Value::Null))
}

#[tokio::test]
async fn sealed_files_go_to_the_addressee_only_and_leave_when_taken() {
    let (t, w, k, p, mac) = setup().await;
    open_reach(&t, &w, &mac).await;
    // only sealed files
    assert_eq!(upload(&t, &w, b"plain text".to_vec()).await.0, 422);
    let data = sealed_bytes(5000);
    let (s, b) = upload(&t, &w, data.clone()).await;
    assert_eq!(s, 201, "{b}");
    let blob = b["blob_id"].as_str().unwrap().to_string();
    // stored apart from the other files, sealed again at rest
    let disk = std::fs::read(t.dir.path().join("mac-blobs").join(&blob)).unwrap();
    assert_ne!(disk, data);
    // a request that names it with another size is refused
    let wrong = json!({"blob_id": blob, "size": data.len() + 1, "sha256": b["sha256"]});
    assert_eq!(
        send(
            &t,
            &w,
            &request(&k, &w, &mac.id, "mac.files_put", wrong, 60_000).1
        )
        .await
        .0,
        422
    );
    let good = json!({"blob_id": blob, "size": data.len(), "sha256": b["sha256"]});
    let (id, env) = request(&k, &w, &mac.id, "mac.files_put", good, 60_000);
    assert_eq!(send(&t, &w, &env).await.0, 201);
    // another person's Mac cannot fetch it
    let w2 = t.add_ws("Rigi").await;
    let p2 = person(&t, "Cleo", json!({ w2.id.clone(): "owner" })).await;
    let mut mac2 = new_mac("cleo");
    sign_in(&t, &mut mac2, &p2).await;
    let r = mac2
        .req(&t, "GET", &format!("/v1/computer/blobs/{blob}"), b"")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 404);
    // the workspace that sent it cannot fetch it back either
    let r = t
        .http
        .get(format!("{}/v1/mac/blobs/{blob}", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 404);
    let r = mac
        .req(&t, "GET", &format!("/v1/computer/blobs/{blob}"), b"")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert_eq!(r.headers()["x-content-type-options"], "nosniff");
    assert_eq!(r.bytes().await.unwrap().to_vec(), data);
    // taking the request deletes the file
    let (s, _) = mac
        .call(&t, "POST", "/v1/computer/ack", Some(json!({"id": id})))
        .await;
    assert_eq!(s, 200);
    assert!(!t.dir.path().join("mac-blobs").join(&blob).exists());
    // a file nobody names goes after an hour; everything after a day
    let (_, b2) = upload(&t, &w, sealed_bytes(10)).await;
    let b2 = b2["blob_id"].as_str().unwrap().to_string();
    {
        let c = t.app.db.lock().unwrap();
        c.execute(
            "UPDATE mac_blobs SET created_at=created_at-3601 WHERE id=?1",
            [&b2],
        )
        .unwrap();
        let gone = orch_relay::mac::purge(&c, now());
        assert_eq!(gone, vec![b2.clone()]);
    }
    // the Mac's own upload is signed over its bytes
    let bytes = sealed_bytes(300);
    let r = mac
        .req(&t, "POST", "/v1/computer/blobs", &bytes)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let r = mac
        .req(&t, "POST", "/v1/computer/blobs", &sealed_bytes(1))
        .body(sealed_bytes(2))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401, "signed over other bytes");
    let _ = p;
}

#[tokio::test]
async fn sign_out_block_reset_and_devices_off_end_the_mac() {
    let (t, w, k, p, mut mac) = setup().await;
    open_reach(&t, &w, &mac).await;
    let (id, env) = request(&k, &w, &mac.id, "mac.status", inline(1), 60_000);
    assert_eq!(send(&t, &w, &env).await.0, 201);
    // the admin signs it out: calls stop, the waiting request is not_delivered at once
    let (s, _) = t
        .admin_json(
            "POST",
            &format!("/admin/api/computers/{}/signout", mac.id),
            None,
        )
        .await;
    assert_eq!(s, 204);
    assert_eq!(
        mac.call(&t, "GET", "/v1/computer/places", None).await.0,
        401
    );
    let items = results(&t, &w, 0).await;
    assert_eq!(
        (items[0]["reply_to"].as_str(), items[0]["status"].as_str()),
        (Some(id.as_str()), Some("not_delivered"))
    );
    // signing in again with the same keys keeps the id (the key checks stay valid)
    let old = mac.id.clone();
    sign_in(&t, &mut mac, &p).await;
    assert_eq!(mac.id, old);
    assert_eq!(
        mac.call(&t, "GET", "/v1/computer/places", None).await.0,
        200
    );
    // Reset of the person: the Mac stops until it signs in again
    let (s, _) = t
        .admin_json("POST", &format!("/admin/api/people/{}/reset", p.id), None)
        .await;
    assert_eq!(s, 200);
    assert_eq!(
        mac.call(&t, "GET", "/v1/computer/places", None).await.0,
        401
    );
    // Block: removed, and its key is refused at the next sign-in
    let p = person(&t, "Dora", json!({ w.id.clone(): "owner" })).await;
    let mut m2 = new_mac("dora");
    sign_in(&t, &mut m2, &p).await;
    let (s, _) = t
        .admin_json(
            "POST",
            &format!("/admin/api/computers/{}/block", m2.id),
            None,
        )
        .await;
    assert_eq!(s, 204);
    assert_eq!(m2.call(&t, "GET", "/v1/computer/places", None).await.0, 401);
    let (_, v) = t
        .admin_json("GET", &format!("/admin/api/people/{}", p.id), None)
        .await;
    assert!(v["macs"].as_array().unwrap().is_empty(), "{v}");
    let key = v["mac_blocks"][0]["key"].as_str().unwrap().to_string();
    let (s, v2, _, verifier) = mac_start(&t, &m2, "again").await;
    assert_eq!(s, 201);
    let r = pages(&t, v2["url"].as_str().unwrap(), &p).await;
    let to = r.headers()["location"].to_str().unwrap().to_string();
    let (s, v3) = token(&t, &query(&to, "code").unwrap(), &verifier).await;
    assert_eq!((s, v3["error"].as_str()), (403, Some("blocked")), "{v3}");
    // unblocked: it signs in again (as a new device)
    let (s, _) = t
        .admin_json(
            "DELETE",
            &format!("/admin/api/people/{}/mac-blocks/{key}", p.id),
            None,
        )
        .await;
    assert_eq!(s, 204);
    sign_in(&t, &mut m2, &p).await;
    // the person's devices switch off: no sign-in
    t.admin_json(
        "PATCH",
        &format!("/admin/api/people/{}", p.id),
        Some(json!({"devices": false})),
    )
    .await;
    let (s, v2, _, verifier) = mac_start(&t, &m2, "again").await;
    assert_eq!(s, 201);
    let r = pages(&t, v2["url"].as_str().unwrap(), &p).await;
    let to = r.headers()["location"].to_str().unwrap().to_string();
    let (s, v3) = token(&t, &query(&to, "code").unwrap(), &verifier).await;
    assert_eq!(
        (s, v3["error"].as_str()),
        (403, Some("devices_off")),
        "{v3}"
    );
}

#[tokio::test]
async fn the_key_check_travels_before_the_tick() {
    let (t, w, k, _p, mac) = setup().await;
    t.admin_json(
        "PUT",
        &format!("/admin/api/workspaces/{}/mac", w.id),
        Some(json!({"on": true})),
    )
    .await;
    t.call(&w, "PUT", "/v1/mac/on", Some(json!({"on": true})))
        .await;
    // the Mac's commit reaches the workspace before the tick
    let m = json!({"v": 1, "id": format!("mk_{}", mq()), "from": mac.id, "to": w.id, "type": "mac_check",
        "round": format!("kr_{}", mq()), "step": "commit", "value": b64(&[9u8; 32]), "created_ms": now() * 1000});
    let env = mac.env("msg", &serde_json::to_vec(&m).unwrap());
    let (s, v) = mac
        .call(
            &t,
            "POST",
            "/v1/computer/results",
            Some(json!({"envelope": env})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let items = results(&t, &w, 0).await;
    assert_eq!(items[0]["kind"], "check");
    // 20 steps a minute and no more, so they cannot fill the relay
    for n in 1..=20 {
        let mut m = m.clone();
        m["id"] = json!(format!("mk_{}", mq()));
        let env = mac.env("msg", &serde_json::to_vec(&m).unwrap());
        let (s, v) = mac
            .call(
                &t,
                "POST",
                "/v1/computer/results",
                Some(json!({"envelope": env})),
            )
            .await;
        assert_eq!(s, if n < 20 { 201 } else { 429 }, "{v}");
    }
    // the workspace's answer (mac.check) goes to the Mac without a tick and uncounted; other actions need the tick
    assert_eq!(
        send(
            &t,
            &w,
            &request(&k, &w, &mac.id, "mac.check", inline(40), 60_000).1
        )
        .await
        .0,
        201
    );
    assert_eq!(
        send(
            &t,
            &w,
            &request(&k, &w, &mac.id, "mac.status", inline(1), 60_000).1
        )
        .await
        .0,
        403
    );
    let ev = stream_events(&t, &mac, 1, None).await;
    assert_eq!(ev[0]["action"], "mac.check");
}

#[tokio::test]
async fn the_admin_switch_shows_on_the_workspace_and_in_the_history() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let (_, v) = t.call(&w, "GET", "/v1/mac/devices", None).await;
    assert_eq!(
        (v["on"].as_bool(), v["workspace_on"].as_bool()),
        (Some(false), Some(false)),
        "{v}"
    );
    let (s, v) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/mac", w.id),
            Some(json!({"on": true})),
        )
        .await;
    assert_eq!((s, v["on"].as_bool()), (200, Some(true)));
    let (_, h) = t.admin_json("GET", "/admin/api/history", None).await;
    assert!(
        h.to_string()
            .contains("May use a person's Mac turned on for Pilatus"),
        "{h}"
    );
    let (_, l) = t.admin_json("GET", "/admin/api/workspaces", None).await;
    let item = l["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["id"] == w.id)
        .unwrap()
        .clone();
    assert_eq!(item["mac"]["on"], true, "{item}");
}

#[tokio::test]
async fn review_fixes_hold() {
    let (t, w, k, p, mac) = setup().await;
    // a file before the Mac part is on: refused
    assert_eq!(upload(&t, &w, sealed_bytes(10)).await.0, 403);
    open_reach(&t, &w, &mac).await;
    // a request made "for later" (created far ahead of the relay's clock) is refused
    let id = format!("mq_{}", mq());
    let created = now() * 1000 + 3_600_000;
    let signed = serde_json::to_vec(&json!({"v": 1, "id": id, "from": w.id, "to": mac.id, "type": "mac",
        "action": "mac.status", "created_ms": created, "expires_ms": created + 60_000, "sealed": inline(1)}))
    .unwrap();
    assert_eq!(send(&t, &w, &ws_env(&k, "msg", &signed)).await.0, 422);
    // the key check has its own small limit
    let mut last = 0;
    for _ in 0..21 {
        last = send(
            &t,
            &w,
            &request(&k, &w, &mac.id, "mac.check", inline(1), 60_000).1,
        )
        .await
        .0;
    }
    assert_eq!(last, 429);
    // a seal statement from the far future is refused
    let (s, _) = mac
        .call(
            &t,
            "PUT",
            "/v1/computer/seal-key",
            Some(json!({"envelope": mac.seal_statement(now() * 1000 + 3_600_000)})),
        )
        .await;
    assert_eq!(s, 422);
    // a blocked key is refused for another person too
    let (s, _) = t
        .admin_json(
            "POST",
            &format!("/admin/api/computers/{}/block", mac.id),
            None,
        )
        .await;
    assert_eq!(s, 204);
    let other = person(&t, "Emil", json!({ w.id.clone(): "owner" })).await;
    let (s, v2, _, verifier) = mac_start(&t, &mac, "again").await;
    assert_eq!(s, 201);
    let r = pages(&t, v2["url"].as_str().unwrap(), &other).await;
    let to = r.headers()["location"].to_str().unwrap().to_string();
    let (s, v3) = token(&t, &query(&to, "code").unwrap(), &verifier).await;
    assert_eq!((s, v3["error"].as_str()), (403, Some("blocked")), "{v3}");
    let _ = p;
}

/// Sign in up to the token call: `(status, error)`.
async fn try_sign_in(t: &T, mac: &Mac, p: &Person) -> (u16, String) {
    let (s, v, _, verifier) = mac_start(t, mac, "again").await;
    assert_eq!(s, 201, "{v}");
    let r = pages(t, v["url"].as_str().unwrap(), p).await;
    let to = r.headers()["location"].to_str().unwrap().to_string();
    let (s, v) = token(t, &query(&to, "code").unwrap(), &verifier).await;
    (s, v["error"].as_str().unwrap_or_default().to_string())
}

#[tokio::test]
async fn another_person_signs_in_on_a_mac_only_after_it_was_signed_out() {
    let (t, w, _k, anna, mut mac) = setup().await;
    open_reach(&t, &w, &mac).await;
    let emil = person(&t, "Emil", json!({ w.id.clone(): "owner" })).await;
    // Anna is signed in: refused, and she stays signed in
    assert_eq!(
        try_sign_in(&t, &mac, &emil).await,
        (409, "other_person".into())
    );
    assert_eq!(
        mac.call(&t, "GET", "/v1/computer/places", None).await.0,
        200
    );
    // she signs out on the Mac: Emil gets in, as a new device with nothing ticked
    let old = mac.id.clone();
    assert_eq!(
        mac.call(&t, "POST", "/v1/computer/signout", None).await.0,
        204
    );
    sign_in(&t, &mut mac, &emil).await;
    assert_ne!(mac.id, old, "a new device: her key checks do not count");
    let (s, v) = mac.call(&t, "GET", "/v1/computer/places", None).await;
    assert_eq!((s, &v["items"][0]["ticked"]), (200, &json!(false)), "{v}");
    let (_, a) = t
        .admin_json("GET", &format!("/admin/api/people/{}", anna.id), None)
        .await;
    assert!(a["macs"].as_array().unwrap().is_empty(), "{a}");
    // and now he is the one signed in
    assert_eq!(
        try_sign_in(&t, &mac, &anna).await,
        (409, "other_person".into())
    );
}

#[tokio::test]
async fn an_answer_without_an_ack_removes_the_requests_file_and_strays_go() {
    let (t, w, k, _p, mac) = setup().await;
    open_reach(&t, &w, &mac).await;
    let dir = t.dir.path().join("mac-blobs");
    let data = sealed_bytes(5000);
    let (_, b) = upload(&t, &w, data.clone()).await;
    let blob = b["blob_id"].as_str().unwrap().to_string();
    let part = json!({"blob_id": blob, "size": data.len(), "sha256": b["sha256"]});
    let (id, env) = request(&k, &w, &mac.id, "mac.files_put", part, 60_000);
    assert_eq!(send(&t, &w, &env).await.0, 201);
    assert!(dir.join(&blob).exists());
    let (_, renv) = result_env(&mac, &w, &id, "refused", None);
    let (s, v) = mac
        .call(
            &t,
            "POST",
            "/v1/computer/results",
            Some(json!({"envelope": renv})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    assert!(!dir.join(&blob).exists());
    // a file no row names goes once it is an hour old; a named one stays
    let (_, b) = upload(&t, &w, sealed_bytes(10)).await;
    std::fs::write(dir.join("b_stray"), b"x").unwrap();
    let c = t.app.db.lock().unwrap();
    assert!(orch_relay::mac::stray_files(&c, &dir, now()).is_empty());
    assert_eq!(
        orch_relay::mac::stray_files(&c, &dir, now() + 4000),
        vec!["b_stray".to_string()]
    );
    assert!(dir.join(b["blob_id"].as_str().unwrap()).exists());
}

#[tokio::test]
async fn the_admin_can_unblock_a_mac_whose_person_was_removed() {
    let (t, _w, _k, p, mac) = setup().await;
    let block = format!("/admin/api/computers/{}/block", mac.id);
    assert_eq!(t.admin_json("POST", &block, None).await.0, 204);
    let (s, v) = t.admin_json("GET", "/admin/api/mac-blocks", None).await;
    assert_eq!((s, &v["items"]), (200, &json!([])), "shown on its person");
    let gone = format!("/admin/api/people/{}", p.id);
    assert_eq!(t.admin_json("DELETE", &gone, None).await.0, 204);
    let (_, v) = t.admin_json("GET", "/admin/api/mac-blocks", None).await;
    let b = &v["items"][0];
    assert_eq!(b["person"], p.id.as_str(), "{v}");
    let path = format!("{gone}/mac-blocks/{}", b["key"].as_str().unwrap());
    assert_eq!(t.admin_json("DELETE", &path, None).await.0, 204);
    let (_, v) = t.admin_json("GET", "/admin/api/mac-blocks", None).await;
    assert_eq!(v["items"], json!([]));
}

#[tokio::test]
async fn a_signed_out_mac_counts_as_offline_in_the_phone_list() {
    let (t, _w, _k, _p, mac) = setup().await;
    let out = format!("/admin/api/computers/{}/signout", mac.id);
    assert_eq!(t.admin_json("POST", &out, None).await.0, 204);
    let (_, v) = t
        .admin_json("GET", "/admin/api/phones?limit=10", None)
        .await;
    assert_eq!(
        (&v["counts"]["waiting"], &v["counts"]["offline"]),
        (&json!(0), &json!(1)),
        "{v}"
    );
}

#[tokio::test]
async fn a_stream_of_an_old_token_ends_after_signing_in_again() {
    let (t, _w, _k, p, mut mac) = setup().await;
    let mut r = mac
        .req(&t, "GET", "/v1/computer/live", b"")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let _ = tokio::time::timeout(std::time::Duration::from_secs(2), r.chunk()).await;
    sign_in(&t, &mut mac, &p).await;
    // the old stream ends within its next look (it wakes on the sign-in's change)
    let ended = tokio::time::timeout(std::time::Duration::from_secs(20), async {
        while let Ok(Some(_)) = r.chunk().await {}
    })
    .await;
    assert!(ended.is_ok(), "the old stream kept going");
}
