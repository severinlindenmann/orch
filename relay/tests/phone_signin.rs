//! A phone signs in with the person's relay account (ORCH-6954): PKCE, the authenticator code, the same phone on a
//! second sign-in, the refusals, Reset, and who each phone belongs to in a workspace's refresh.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use common::*;
use orch_relay::signin::totp;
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

/// A sign-in up to the redirect: (the redirect address, state, verifier).
async fn sign_in(t: &T, p: &Person, name: &str) -> (String, String, String) {
    let verifier = "v".repeat(43);
    let state = "s".repeat(32);
    let challenge = B64URL.encode(Sha256::digest(verifier.as_bytes()));
    let r = http()
        .post(format!("{}/v1/phone/signin", t.base))
        .json(&json!({"code_challenge": challenge, "code_challenge_method": "S256", "state": state, "name": name}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let v: Value = r.json().await.unwrap();
    let path = v["url"]
        .as_str()
        .unwrap()
        .trim_start_matches(ORIGIN)
        .to_string();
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
    let csp = page.headers()["content-security-policy"].to_str().unwrap();
    assert!(csp.contains("form-action 'self' orch:"), "{csp}");
    let r = http()
        .post(format!("{}{path}/code", t.base))
        .header("Origin", ORIGIN)
        .header("Cookie", &bind)
        .form(&[("code", fresh_code(t, p).as_str())])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 303);
    let to = r.headers()["location"].to_str().unwrap().to_string();
    assert!(to.starts_with("orch://signin/back?code=sc_"), "{to}");
    (to, state, verifier)
}

async fn take(t: &T, code: &str, verifier: &str, key: &str) -> (u16, Value) {
    let r = http()
        .post(format!("{}/v1/phone/signin/token", t.base))
        .json(&json!({"code": code, "code_verifier": verifier, "public_key": key}))
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    (s, r.json().await.unwrap_or(Value::Null))
}

fn phone_key() -> String {
    B64URL.encode(
        ed25519_dalek::SigningKey::from_bytes(&[7u8; 32])
            .verifying_key()
            .to_bytes(),
    )
}

async fn signed_in(t: &T, p: &Person) -> Value {
    let (to, state, verifier) = sign_in(t, p, "Test iPhone").await;
    assert_eq!(query(&to, "state").unwrap(), state);
    let (s, v) = take(t, &query(&to, "code").unwrap(), &verifier, &phone_key()).await;
    assert_eq!(s, 201, "{v}");
    v
}

async fn refreshed(t: &T, w: &Ws) -> Vec<Value> {
    let (s, v) = t.call(w, "GET", "/v1/refresh", None).await;
    assert_eq!(s, 200, "{v}");
    v["workspaces"]["phones"].as_array().unwrap().clone()
}

#[tokio::test]
async fn a_phone_signs_in_and_the_workspace_learns_whose_it_is() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let other = t.add_ws("Rigi").await;
    let p = person(&t, "Anna", json!({ w.id.clone(): "owner" })).await;
    let v = signed_in(&t, &p).await;
    assert_eq!(v["person"]["id"], p.id);
    assert_eq!(v["workspaces"].as_array().unwrap().len(), 1);
    let id = v["phone_id"].as_str().unwrap();

    let list = refreshed(&t, &w).await;
    assert_eq!(list[0]["id"], id);
    assert_eq!(
        list[0]["person"],
        json!({"id": p.id, "name": "Anna", "right": "owner"})
    );
    assert!(refreshed(&t, &other).await.is_empty());

    // the token works on the phone routes
    let r = http()
        .get(format!("{}/v1/phone/workspaces", t.base))
        .header("X-Orch-Phone", id)
        .header(
            "Authorization",
            format!("Bearer {}", v["token"].as_str().unwrap()),
        )
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);

    // a second sign-in of the same install keeps its id; the old token ends
    let again = signed_in(&t, &p).await;
    assert_eq!(again["phone_id"], id);
    assert_ne!(again["token"], v["token"]);
    assert_eq!(refreshed(&t, &w).await.len(), 1);
}

#[tokio::test]
async fn a_code_works_once_and_only_with_its_verifier() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = person(&t, "Anna", json!({ w.id.clone(): "member" })).await;
    let (to, _, verifier) = sign_in(&t, &p, "Test iPhone").await;
    let code = query(&to, "code").unwrap();
    assert_eq!(take(&t, &code, &"w".repeat(43), &phone_key()).await.0, 400);
    assert_eq!(take(&t, &code, &verifier, &phone_key()).await.0, 400);
    assert!(refreshed(&t, &w).await.is_empty());
}

/// The sign-in calls follow the same rule as the rest of the phone API (`phone::same_origin_only`).
#[tokio::test]
async fn the_sign_in_calls_follow_the_phone_apis_origin_rule() {
    let t = start().await;
    let w = t.add_ws("A").await;
    let p = person(&t, "Anna", json!({w.id.as_str(): "member"})).await;
    let (back, _, verifier) = sign_in(&t, &p, "iPhone").await;
    let code = query(&back, "code").unwrap();
    let start = json!({"code_challenge": B64URL.encode(Sha256::digest(verifier.as_bytes())),
        "code_challenge_method": "S256", "state": "s".repeat(32), "name": "iPhone"});
    let take = json!({"code": code, "code_verifier": verifier});
    let call = |path: &'static str, body: Value, origin: &'static str| {
        let url = format!("{}{path}", t.base);
        async move {
            let r = http()
                .post(url)
                .header("Origin", origin)
                .json(&body)
                .send()
                .await
                .unwrap();
            r.status().as_u16()
        }
    };
    for other in ["https://other.example", "null"] {
        assert_eq!(call("/v1/phone/signin", start.clone(), other).await, 403);
        assert_eq!(
            call("/v1/phone/signin/token", take.clone(), other).await,
            403
        );
    }
    // the code is still good
    assert_eq!(call("/v1/phone/signin", start, ORIGIN).await, 201);
    assert_eq!(call("/v1/phone/signin/token", take, ORIGIN).await, 201);
}

#[tokio::test]
async fn phones_off_for_a_person_refuses_the_sign_in() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = person(&t, "Anna", json!({ w.id.clone(): "member" })).await;
    let (to, _, verifier) = sign_in(&t, &p, "Test iPhone").await;
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{}", p.id),
            Some(json!({"devices": false})),
        )
        .await;
    assert_eq!(s, 200);
    let (s, v) = take(&t, &query(&to, "code").unwrap(), &verifier, &phone_key()).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("devices_off")), "{v}");
}

#[tokio::test]
async fn a_reset_removes_phones_that_signed_in_and_keeps_paired_ones() {
    let t = start().await;
    let w = t.add_ws("Pilatus").await;
    let p = person(&t, "Anna", json!({ w.id.clone(): "member" })).await;
    let v = signed_in(&t, &p).await;
    let (paired, _) = t.pair_phone(&[&w]).await;
    let (s, _) = t
        .admin_json("POST", &format!("/admin/api/people/{}/reset", p.id), None)
        .await;
    assert_eq!(s, 200);
    let left: Vec<Value> = refreshed(&t, &w).await;
    assert_eq!(left.len(), 1);
    assert_eq!(left[0]["id"], paired);
    assert_ne!(left[0]["id"], v["phone_id"]);
}
