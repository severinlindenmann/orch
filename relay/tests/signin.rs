//! Sign in with the relay (Login 3, ORCH-3033, contracts/relay-signin.md): flows, the relay's pages, the
//! exchange and its ticket, limits, the admin API, and outside accounts against a tiny OIDC provider
//! started inside the test (its RSA key is made at test time; no key file is committed).
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use common::*;
use ed25519_dalek::{Verifier, VerifyingKey};
use orch_relay::signin::totp;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::future::IntoFuture;

const ORIGIN: &str = "https://relay.test";
const BACK: &str = "http://127.0.0.1:7777/signin/relay/back";

fn http() -> reqwest::Client {
    reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .unwrap()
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

fn now() -> i64 {
    orch_relay::util::now()
}

fn set_cookie(r: &reqwest::Response) -> Option<String> {
    r.headers()
        .get_all("set-cookie")
        .iter()
        .filter_map(|v| v.to_str().ok())
        .find(|v| v.starts_with("orch_signin_"))
        .map(|v| v.split(';').next().unwrap().to_string())
}

fn location(r: &reqwest::Response) -> String {
    r.headers()
        .get("location")
        .unwrap()
        .to_str()
        .unwrap()
        .to_string()
}

fn query(url: &str, k: &str) -> Option<String> {
    url::Url::parse(url)
        .ok()?
        .query_pairs()
        .find(|(a, _)| a == k)
        .map(|(_, v)| v.into_owned())
}

/// A person the admin added and who finished setup: (id, name, authenticator secret, recovery codes).
struct Person {
    id: String,
    name: String,
    secret: Vec<u8>,
    recovery: Vec<String>,
    link_cookie: String,
}

const PW: &str = "correct horse battery";

async fn post_json(t: &T, path: &str, body: Value, origin: Option<&str>) -> reqwest::Response {
    let mut r = http().post(format!("{}{path}", t.base)).json(&body);
    if let Some(o) = origin {
        r = r.header("Origin", o);
    }
    r.send().await.unwrap()
}

async fn add_person(t: &T, name: &str, rights: Value) -> (String, String) {
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/people",
            Some(json!({"name": name, "email": "a@example.com", "workspaces": rights})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let url = v["setup_url"].as_str().unwrap();
    assert!(
        url.starts_with("https://relay.test/signin/setup#ss_"),
        "{url}"
    );
    (
        v["id"].as_str().unwrap().into(),
        url.split('#').nth(1).unwrap().into(),
    )
}

async fn setup(t: &T, id: &str, name: &str, token: &str) -> Person {
    let r = post_json(
        t,
        "/signin/setup/start",
        json!({"token": token}),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 200);
    assert_eq!(r.headers()["cache-control"], "no-store");
    let v: Value = r.json().await.unwrap();
    assert_eq!(v["name"], name);
    assert!(v["uri"]
        .as_str()
        .unwrap()
        .starts_with("otpauth://totp/relay.test:"));
    assert!(v["qr"]
        .as_str()
        .unwrap()
        .starts_with("data:image/svg+xml;base64,"));
    let secret = b32dec(v["key"].as_str().unwrap());
    assert_eq!(secret.len(), 20);
    let code = setup_code(&secret).await;
    let short = post_json(
        t,
        "/signin/setup/finish",
        json!({"token": token, "password": "too short", "code": code}),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(short.status(), 422);
    let r = post_json(
        t,
        "/signin/setup/finish",
        json!({"token": token, "password": PW, "code": code}),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 200);
    let link_cookie = set_cookie(&r).unwrap();
    let v: Value = r.json().await.unwrap();
    let recovery: Vec<String> = v["recovery_codes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c.as_str().unwrap().to_string())
        .collect();
    assert_eq!(recovery.len(), 10);
    Person {
        id: id.into(),
        name: name.into(),
        secret,
        recovery,
        link_cookie,
    }
}

async fn person(t: &T, name: &str, rights: Value) -> Person {
    let (id, token) = add_person(t, name, rights).await;
    setup(t, &id, name, &token).await
}

/// The first authenticator code of a setup: the step before now, so later codes can use the current
/// step. The server takes one step either side of its own clock, so this code only works until the
/// current 30-second step ends; close to that turn, wait for the next step first, or a slow request
/// lands two steps later and is refused with 422 (ORCH-4184, flaky on release 85).
async fn setup_code(secret: &[u8]) -> String {
    const MARGIN: i64 = 5;
    let left = 30 - now().rem_euclid(30);
    if left <= MARGIN {
        tokio::time::sleep(std::time::Duration::from_millis(left as u64 * 1000 + 100)).await;
    }
    totp(secret, (now() / 30 - 1) as u64, 6)
}

/// The authenticator code of now, with the used-step memory cleared (each test sign-in needs a fresh code).
fn fresh_code(t: &T, p: &Person) -> String {
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE people SET totp_step=0 WHERE id=?1", [&p.id])
        .unwrap();
    totp(&p.secret, (now() / 30) as u64, 6)
}

struct Started {
    flow: String,
    state: String,
    verifier: String,
}

fn pkce() -> (String, String) {
    let verifier = orch_relay::util::rand_token("", 32);
    let challenge = B64URL.encode(Sha256::digest(verifier.as_bytes()));
    (verifier, challenge)
}

fn flow_body(return_to: &str, challenge: &str) -> Value {
    json!({"state": orch_relay::util::rand_token("", 16), "nonce": orch_relay::util::rand_token("", 16),
        "code_challenge": challenge, "code_challenge_method": "S256", "return_to": return_to})
}

async fn start_flow(t: &T, w: &Ws) -> Started {
    let (verifier, challenge) = pkce();
    let body = flow_body(BACK, &challenge);
    let (s, v) = t
        .call(w, "POST", "/v1/signin/flows", Some(body.clone()))
        .await;
    assert_eq!(s, 201, "{v}");
    let flow = v["flow"].as_str().unwrap().to_string();
    assert_eq!(v["url"], format!("{ORIGIN}/signin/{flow}"));
    Started {
        flow,
        state: body["state"].as_str().unwrap().into(),
        verifier,
    }
}

async fn page_post(
    t: &T,
    path: &str,
    form: &[(&str, &str)],
    cookie: Option<&str>,
    origin: Option<&str>,
) -> reqwest::Response {
    let mut r = http().post(format!("{}{path}", t.base)).form(form);
    if let Some(o) = origin {
        r = r.header("Origin", o);
    }
    if let Some(c) = cookie {
        r = r.header("Cookie", c);
    }
    r.send().await.unwrap()
}

async fn page_get(t: &T, path: &str, cookie: Option<&str>) -> reqwest::Response {
    let mut r = http().get(format!("{}{path}", t.base));
    if let Some(c) = cookie {
        r = r.header("Cookie", c);
    }
    r.send().await.unwrap()
}

/// Password step: returns the browser cookie.
async fn password(t: &T, f: &Started, name: &str, pw: &str) -> String {
    let r = page_post(
        t,
        &format!("/signin/{}/password", f.flow),
        &[("name", name), ("password", pw)],
        None,
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 303);
    assert_eq!(location(&r), format!("/signin/{}", f.flow));
    set_cookie(&r).unwrap()
}

/// Code step: returns the one-time code from the address the browser is sent back to.
async fn code(t: &T, f: &Started, cookie: &str, code: &str) -> String {
    let r = page_post(
        t,
        &format!("/signin/{}/code", f.flow),
        &[("code", code)],
        Some(cookie),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 303, "{}", r.text().await.unwrap());
    let to = location(&r);
    assert!(to.starts_with(&format!("{BACK}?code=sc_")), "{to}");
    assert_eq!(query(&to, "state").unwrap(), f.state);
    query(&to, "code").unwrap()
}

async fn sign_in(t: &T, w: &Ws, p: &Person) -> (Started, String) {
    let f = start_flow(t, w).await;
    let ck = password(t, &f, &p.name, PW).await;
    let c = code(t, &f, &ck, &fresh_code(t, p)).await;
    (f, c)
}

async fn exchange(t: &T, w: &Ws, code: &str, verifier: &str) -> (u16, Value) {
    t.call(
        w,
        "POST",
        "/v1/signin/exchange",
        Some(json!({"code": code, "code_verifier": verifier})),
    )
    .await
}

// ---------- flows ----------

#[tokio::test]
async fn flow_creation_rules() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let (_, ch) = pkce();
    let ok = |s: u16, v: &Value| assert_eq!(s, 201, "{v}");
    for back in [
        BACK,
        "http://localhost:7777/signin/relay/back",
        "http://[::1]:7777/signin/relay/back",
        "https://127.0.0.1:8443/signin/relay/back",
    ] {
        let (s, v) = t
            .call(&w, "POST", "/v1/signin/flows", Some(flow_body(back, &ch)))
            .await;
        ok(s, &v);
        assert!(v["flow"].as_str().unwrap().starts_with("sf_"));
        assert!(v["expires"].is_string());
    }
    for back in [
        "https://evil.example/signin/relay/back",
        "http://127.0.0.1:7777/signin/relay/back?x=1",
        "http://127.0.0.1:7777/signin/relay/back#x",
        "http://127.0.0.1:7777/signin/relay/other",
        "http://u@127.0.0.1:7777/signin/relay/back",
        "http://127.0.0.2:7777/signin/relay/back",
        "http://work.example.com/signin/relay/back",
        "https://work.example.com/signin/relay/back",
    ] {
        let (s, v) = t
            .call(&w, "POST", "/v1/signin/flows", Some(flow_body(back, &ch)))
            .await;
        assert_eq!(s, 409, "{back}: {v}");
        assert_eq!(v["error"], "no_address");
        let m = v["message"].as_str().unwrap();
        assert!(
            m.contains("Dashboard address") && m.contains("open Workspaces"),
            "{m}"
        );
    }
    // the admin sets the dashboard address: https only, origin only
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/dashboard", w.id),
            Some(json!({"url": "http://work.example.com"})),
        )
        .await;
    assert_eq!(s, 422);
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/dashboard", w.id),
            Some(json!({"url": "https://work.example.com/x"})),
        )
        .await;
    assert_eq!(s, 422);
    let (s, v) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/dashboard", w.id),
            Some(json!({"url": "https://Work.Example.com/"})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["dashboard_url"], "https://work.example.com");
    let (s, v) = t.admin_json("GET", "/admin/api/workspaces", None).await;
    assert_eq!(s, 200);
    assert_eq!(v["items"][0]["dashboard_url"], "https://work.example.com");
    let (s, v) = t
        .call(
            &w,
            "POST",
            "/v1/signin/flows",
            Some(flow_body("https://work.example.com/signin/relay/back", &ch)),
        )
        .await;
    ok(s, &v);
    for back in [
        "http://work.example.com/signin/relay/back",
        "https://other.example.com/signin/relay/back",
        "https://work.example.com:444/signin/relay/back",
    ] {
        let (s, _) = t
            .call(&w, "POST", "/v1/signin/flows", Some(flow_body(back, &ch)))
            .await;
        assert_eq!(s, 409, "{back}");
    }
    // another workspace does not get this one's address
    let w2 = t.add_ws("Other").await;
    let (s, _) = t
        .call(
            &w2,
            "POST",
            "/v1/signin/flows",
            Some(flow_body("https://work.example.com/signin/relay/back", &ch)),
        )
        .await;
    assert_eq!(s, 409);
    // bad fields
    for (k, bad) in [
        ("state", json!("short")),
        ("nonce", json!("has spaces in it and is long")),
        ("code_challenge", json!("abc")),
        ("code_challenge_method", json!("plain")),
        ("return_to", json!(5)),
        ("return_to", json!("not an address")),
    ] {
        let mut b = flow_body(BACK, &ch);
        b[k] = bad;
        let (s, v) = t.call(&w, "POST", "/v1/signin/flows", Some(b)).await;
        assert_eq!(s, 422, "{k}: {v}");
        assert_eq!(v["error"], "invalid");
    }
    // only for the workspace itself
    let r = http()
        .post(format!("{}/v1/signin/flows", t.base))
        .json(&flow_body(BACK, &ch))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
}

#[tokio::test]
async fn flow_limits_per_workspace() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let (_, ch) = pkce();
    for _ in 0..20 {
        let (s, _) = t
            .call(&w, "POST", "/v1/signin/flows", Some(flow_body(BACK, &ch)))
            .await;
        assert_eq!(s, 201);
    }
    let (s, v) = t
        .call(&w, "POST", "/v1/signin/flows", Some(flow_body(BACK, &ch)))
        .await;
    assert_eq!(s, 429, "20 open at once: {v}");
    assert_eq!(v["error"], "rate_limited");
    // finished flows still count for the hour: 60 per hour
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE signin_flows SET step='done'", [])
        .unwrap();
    for _ in 0..40 {
        let (s, _) = t
            .call(&w, "POST", "/v1/signin/flows", Some(flow_body(BACK, &ch)))
            .await;
        assert_eq!(s, 201);
        t.app
            .db
            .lock()
            .unwrap()
            .execute("UPDATE signin_flows SET step='done'", [])
            .unwrap();
    }
    let (s, _) = t
        .call(&w, "POST", "/v1/signin/flows", Some(flow_body(BACK, &ch)))
        .await;
    assert_eq!(s, 429, "61st in the hour");
    // another workspace is not touched
    let w2 = t.add_ws("Other").await;
    let (s, _) = t
        .call(&w2, "POST", "/v1/signin/flows", Some(flow_body(BACK, &ch)))
        .await;
    assert_eq!(s, 201);
}

// ---------- pages, exchange, ticket ----------

#[tokio::test]
async fn full_sign_in_with_password_and_code() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let f = start_flow(&t, &w).await;

    // the page names the workspace and where the browser goes after, and is locked down
    let r = page_get(&t, &format!("/signin/{}", f.flow), None).await;
    assert_eq!(r.status(), 200);
    assert_eq!(r.headers()["cache-control"], "no-store");
    assert_eq!(r.headers()["referrer-policy"], "same-origin");
    assert_eq!(r.headers()["x-frame-options"], "DENY");
    assert!(r.headers()["content-security-policy"]
        .to_str()
        .unwrap()
        .contains("frame-ancestors 'none'"));
    let html = r.text().await.unwrap();
    assert!(
        html.contains("Studio") && html.contains("127.0.0.1:7777"),
        "{html}"
    );
    assert!(html.contains("Sign in with relay.test"));
    assert!(!html.contains("<style") && !html.contains("<script>"));

    // POSTs only from the relay's own origin
    let path = format!("/signin/{}/password", f.flow);
    let form = [("name", "Anna"), ("password", PW)];
    assert_eq!(page_post(&t, &path, &form, None, None).await.status(), 403);
    assert_eq!(
        page_post(&t, &path, &form, None, Some("https://evil.example"))
            .await
            .status(),
        403
    );

    let r = page_post(
        &t,
        &path,
        &[("name", "anna"), ("password", PW)],
        None,
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 303, "names are matched in any case");
    let raw = r
        .headers()
        .get_all("set-cookie")
        .iter()
        .map(|v| v.to_str().unwrap().to_string())
        .collect::<Vec<_>>()
        .join("\n");
    for part in ["HttpOnly", "Secure", "SameSite=Lax", "Path=/signin"] {
        assert!(raw.contains(part), "{raw}");
    }
    let ck = set_cookie(&r).unwrap();

    // the code step is bound to this browser
    let page = page_get(&t, &format!("/signin/{}", f.flow), Some(&ck))
        .await
        .text()
        .await
        .unwrap();
    assert!(
        page.contains("authenticator") && page.contains("Anna"),
        "{page}"
    );
    let other = page_get(&t, &format!("/signin/{}", f.flow), None)
        .await
        .text()
        .await
        .unwrap();
    assert!(other.contains("Password"), "another browser sees the start");
    let cpath = format!("/signin/{}/code", f.flow);
    let good = fresh_code(&t, &anna);
    assert_eq!(
        page_post(&t, &cpath, &[("code", &good)], None, Some(ORIGIN))
            .await
            .status(),
        403
    );
    assert_eq!(
        page_post(
            &t,
            &cpath,
            &[("code", &good)],
            Some(&format!("{}=forged", ck.split('=').next().unwrap())),
            Some(ORIGIN)
        )
        .await
        .status(),
        403
    );
    assert_eq!(
        page_post(
            &t,
            &cpath,
            &[("code", &good)],
            Some(&ck),
            Some("https://evil.example")
        )
        .await
        .status(),
        403
    );
    let wrong = if good == "000000" { "111111" } else { "000000" };
    let r = page_post(&t, &cpath, &[("code", wrong)], Some(&ck), Some(ORIGIN)).await;
    assert_eq!(r.status(), 401);
    assert!(r.text().await.unwrap().contains("That code is not right"));
    let r = page_post(&t, &cpath, &[("code", &good)], Some(&ck), Some(ORIGIN)).await;
    assert_eq!(r.status(), 303);
    assert!(r.headers()["content-security-policy"]
        .to_str()
        .unwrap()
        .contains("form-action 'self' http://127.0.0.1:7777"));
    let to = location(&r);
    assert_eq!(query(&to, "state").unwrap(), f.state);
    let c = query(&to, "code").unwrap();

    // the flow is used up
    assert_eq!(
        page_get(&t, &format!("/signin/{}", f.flow), Some(&ck))
            .await
            .status(),
        410
    );

    // exchange: the ticket checks with the published key
    let (s, v) = exchange(&t, &w, &c, &f.verifier).await;
    assert_eq!(s, 200, "{v}");
    let ticket = v["ticket"].as_str().unwrap();
    let (s, k) = t.call(&w, "GET", "/v1/signin/key", None).await;
    assert_eq!(s, 200);
    assert_eq!(k["alg"], "ed25519");
    assert_eq!(k["public_key"], v["key"]);
    let key = VerifyingKey::from_bytes(
        &B64URL
            .decode(k["public_key"].as_str().unwrap())
            .unwrap()
            .try_into()
            .unwrap(),
    )
    .unwrap();
    let sig_bytes = B64URL.decode(v["sig"].as_str().unwrap()).unwrap();
    let sig = sig_bytes.as_slice().try_into().unwrap();
    key.verify(ticket.as_bytes(), &sig).unwrap();
    let mut forged = ticket.replace("\"owner\"", "\"member\"");
    forged.push(' ');
    assert!(key.verify(forged.as_bytes(), &sig).is_err());
    let tv: Value = serde_json::from_str(ticket).unwrap();
    let nonce: String = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT nonce FROM signin_flows WHERE id=?1",
            [&f.flow],
            |r| r.get(0),
        )
        .unwrap();
    let iat = tv["iat"].as_i64().unwrap();
    assert!((iat - now()).abs() < 5);
    assert_eq!(
        ticket,
        format!(
            r#"{{"v":1,"iss":"https://relay.test","aud":"{}","sub":"{}","name":"Anna","right":"owner","nonce":"{nonce}","iat":{iat},"exp":{},"amr":["pwd","otp"],"gen":0}}"#,
            w.id,
            anna.id,
            iat + 60
        )
    );
    // single use
    let (s, v) = exchange(&t, &w, &c, &f.verifier).await;
    assert_eq!(s, 400);
    assert_eq!(v["error"], "invalid_grant");
}

#[tokio::test]
async fn exchange_burns_the_code_on_any_problem() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let w2 = t.add_ws("Other").await;
    let anna = person(&t, "Anna", json!({ &w.id: "member", &w2.id: "member" })).await;

    // a wrong verifier burns it
    let (f, c) = sign_in(&t, &w, &anna).await;
    let (s, v) = exchange(&t, &w, &c, &pkce().0).await;
    assert_eq!((s, v["error"].as_str()), (400, Some("invalid_grant")));
    assert_eq!(exchange(&t, &w, &c, &f.verifier).await.0, 400);

    // another workspace's token cannot use it, and burns it
    let (f, c) = sign_in(&t, &w, &anna).await;
    assert_eq!(exchange(&t, &w2, &c, &f.verifier).await.0, 400);
    assert_eq!(exchange(&t, &w, &c, &f.verifier).await.0, 400);

    // 60 s, then it has ended
    let (f, c) = sign_in(&t, &w, &anna).await;
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE signin_codes SET expires_at=?1", [now() - 1])
        .unwrap();
    assert_eq!(exchange(&t, &w, &c, &f.verifier).await.0, 400);

    // unknown, missing, and the right one
    assert_eq!(exchange(&t, &w, "sc_nothing", &f.verifier).await.0, 400);
    let (s, _) = t
        .call(&w, "POST", "/v1/signin/exchange", Some(json!({})))
        .await;
    assert_eq!(s, 400);
    let (f, c) = sign_in(&t, &w, &anna).await;
    let (s, v) = exchange(&t, &w, &c, &f.verifier).await;
    assert_eq!(s, 200, "{v}");
    let tv: Value = serde_json::from_str(v["ticket"].as_str().unwrap()).unwrap();
    assert_eq!(tv["right"], "member");
    assert_eq!(tv["aud"], w.id.as_str());
}

/// A code the way authenticator apps show it: "123 456".
fn spaced(code: &str) -> String {
    format!("{} {}", &code[..3], &code[3..])
}

#[tokio::test]
async fn a_code_typed_with_a_space_is_taken_at_setup_and_sign_in() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    // setup
    let (id, token) = add_person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let r = post_json(
        &t,
        "/signin/setup/start",
        json!({"token": token}),
        Some(ORIGIN),
    )
    .await;
    let v: Value = r.json().await.unwrap();
    let secret = b32dec(v["key"].as_str().unwrap());
    let r = post_json(
        &t,
        "/signin/setup/finish",
        json!({"token": token, "password": PW, "code": spaced(&setup_code(&secret).await)}),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 200, "{}", r.text().await.unwrap());
    let anna = Person {
        id,
        name: "Anna".into(),
        secret,
        recovery: vec![],
        link_cookie: String::new(),
    };
    // sign-in: with the space and without it
    for with_space in [true, false] {
        let f = start_flow(&t, &w).await;
        let ck = password(&t, &f, &anna.name, PW).await;
        let c = fresh_code(&t, &anna);
        let typed = if with_space { spaced(&c) } else { c };
        code(&t, &f, &ck, &typed).await;
    }
    // the setup page lets the space be typed or pasted
    let page = page_get(&t, "/signin/setup", None)
        .await
        .text()
        .await
        .unwrap();
    assert!(page.contains("id=\"su-code\"") && !page.contains("maxlength=\"6\""));
}

#[tokio::test]
async fn a_used_authenticator_code_never_works_again_and_recovery_codes_work_once() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let f = start_flow(&t, &w).await;
    let ck = password(&t, &f, "Anna", PW).await;
    let c = fresh_code(&t, &anna);
    code(&t, &f, &ck, &c).await;
    // the same code again, on a new flow
    let f = start_flow(&t, &w).await;
    let ck = password(&t, &f, "Anna", PW).await;
    let r = page_post(
        &t,
        &format!("/signin/{}/code", f.flow),
        &[("code", &c)],
        Some(&ck),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 401, "replayed code");

    // a recovery code (any case, without the dash) works once
    let rc = anna.recovery[3].to_lowercase().replace('-', "");
    let to = code(&t, &f, &ck, &rc).await;
    let (s, v) = exchange(&t, &w, &to, &f.verifier).await;
    assert_eq!(s, 200);
    assert!(v["ticket"]
        .as_str()
        .unwrap()
        .contains(r#""amr":["pwd","otp"]"#));
    let f = start_flow(&t, &w).await;
    let ck = password(&t, &f, "Anna", PW).await;
    let r = page_post(
        &t,
        &format!("/signin/{}/code", f.flow),
        &[("code", &anna.recovery[3])],
        Some(&ck),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 401, "used recovery code");
    code(&t, &f, &ck, &anna.recovery[4]).await;
}

#[tokio::test]
async fn five_wrong_tries_then_a_wait_even_for_the_right_password_and_unknown_names_look_the_same()
{
    let t = start().await;
    let w = t.add_ws("Studio").await;
    person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let f = start_flow(&t, &w).await;
    let path = format!("/signin/{}/password", f.flow);
    let try_ = |name: &'static str, pw: &'static str| {
        let (t, path) = (&t, path.clone());
        async move {
            let r = page_post(
                t,
                &path,
                &[("name", name), ("password", pw)],
                None,
                Some(ORIGIN),
            )
            .await;
            let s = r.status().as_u16();
            let body = r.text().await.unwrap();
            let line = body
                .split("role=\"alert\">")
                .nth(1)
                .map(|x| x.split('<').next().unwrap().to_string());
            (s, line)
        }
    };
    let known = try_("Anna", "wrong password 1").await;
    let unknown = try_("Nobody", "wrong password 1").await;
    assert_eq!(known.0, 401);
    assert_eq!(known, unknown, "same answer for a name nobody has");
    for _ in 0..4 {
        assert_eq!(try_("Anna", "wrong password 2").await.0, 401);
        assert_eq!(try_("Nobody", "wrong password 2").await.0, 401);
    }
    let (s, line) = try_("Anna", PW).await;
    assert_eq!(s, 429, "the right password waits too");
    assert!(line.unwrap().contains("Wait 15 minutes"));
    let k = try_("Nobody", "anything at all").await;
    assert_eq!(
        k,
        (429, try_("Anna", PW).await.1),
        "unknown name waits the same way"
    );
    // after the window it works again
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE signin_failures SET at=at-901", [])
        .unwrap();
    let r = page_post(
        &t,
        &path,
        &[("name", "Anna"), ("password", PW)],
        None,
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 303);
}

fn known_cookie(r: &reqwest::Response) -> Option<String> {
    r.headers()
        .get_all("set-cookie")
        .iter()
        .filter_map(|v| v.to_str().ok())
        .find(|v| v.starts_with("orch_known="))
        .map(|v| v.split(';').next().unwrap().to_string())
}

/// ORCH-3771: a stranger's five wrong tries for a name (one address, one flow) do not lock out a browser that
/// signed that person in before; a new browser still waits, and the known browser has its own count.
#[tokio::test]
async fn strangers_wrong_tries_do_not_lock_out_a_browser_that_signed_in_before() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let w2 = t.add_ws("Shop").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner", &w2.id: "member" })).await;
    // Anna signs in once in her browser: it is remembered
    let f = start_flow(&t, &w).await;
    let ck = password(&t, &f, "Anna", PW).await;
    let r = page_post(
        &t,
        &format!("/signin/{}/code", f.flow),
        &[("code", &fresh_code(&t, &anna))],
        Some(&ck),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 303);
    let known = known_cookie(&r).expect("a known-browser cookie after a full sign-in");
    // a stranger: five wrong tries for Anna from one address
    let f = start_flow(&t, &w2).await;
    let path = format!("/signin/{}/password", f.flow);
    for _ in 0..5 {
        let r = page_post(
            &t,
            &path,
            &[("name", "Anna"), ("password", "wrong password")],
            None,
            Some(ORIGIN),
        )
        .await;
        assert_eq!(r.status(), 401);
    }
    // a new browser waits, even with the right password
    let r = page_post(
        &t,
        &path,
        &[("name", "Anna"), ("password", PW)],
        None,
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 429);
    // a made-up known cookie is no help
    let r = page_post(
        &t,
        &path,
        &[("name", "Anna"), ("password", PW)],
        Some("orch_known=made-up-value"),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 429);
    // Anna's browser signs in with the right one, on the other workspace too
    let f = start_flow(&t, &w2).await;
    let r = page_post(
        &t,
        &format!("/signin/{}/password", f.flow),
        &[("name", "Anna"), ("password", PW)],
        Some(&known),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 303, "the known browser is not locked out");
    let ck = set_cookie(&r).unwrap();
    let r = page_post(
        &t,
        &format!("/signin/{}/code", f.flow),
        &[("code", &fresh_code(&t, &anna))],
        Some(&format!("{ck}; {known}")),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 303);
    let rotated = known_cookie(&r).expect("a new known-browser value");
    assert_ne!(rotated, known, "the value changes at every sign-in");
    // the old value still works a short while (the answer with the new one may have been lost), then not
    let f = start_flow(&t, &w).await;
    let path = format!("/signin/{}/password", f.flow);
    let r = page_post(
        &t,
        &path,
        &[("name", "Anna"), ("password", PW)],
        Some(&known),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 303, "the old value works for a short while");
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE signin_known SET expires_at=expires_at-601", [])
        .unwrap();
    let r = page_post(
        &t,
        &path,
        &[("name", "Anna"), ("password", PW)],
        Some(&known),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 429, "then the old value is forgotten");
    // the known browser has its own five tries, then it waits too
    for _ in 0..5 {
        let r = page_post(
            &t,
            &path,
            &[("name", "Anna"), ("password", "wrong")],
            Some(&rotated),
            Some(ORIGIN),
        )
        .await;
        assert_eq!(r.status(), 401);
    }
    let r = page_post(
        &t,
        &path,
        &[("name", "Anna"), ("password", PW)],
        Some(&rotated),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 429);
}

#[tokio::test]
async fn a_right_password_does_not_reset_the_count_of_wrong_codes() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let wrong = |c: &str| if c == "000000" { "111111" } else { "000000" };
    // four wrong codes, a new password step each time (that used to clear the counter)
    for _ in 0..5 {
        let f = start_flow(&t, &w).await;
        let ck = password(&t, &f, "Anna", PW).await;
        let r = page_post(
            &t,
            &format!("/signin/{}/code", f.flow),
            &[("code", wrong(&fresh_code(&t, &anna)))],
            Some(&ck),
            Some(ORIGIN),
        )
        .await;
        assert_eq!(r.status(), 401);
    }
    let f = start_flow(&t, &w).await;
    let ck = password(&t, &f, "Anna", PW).await;
    let r = page_post(
        &t,
        &format!("/signin/{}/code", f.flow),
        &[("code", &fresh_code(&t, &anna))],
        Some(&ck),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 429, "the sixth code waits, even the right one");
}

#[tokio::test]
async fn thirty_failures_from_one_address_block_it_for_an_hour() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let f = start_flow(&t, &w).await;
    let path = format!("/signin/{}/password", f.flow);
    let post = |xff: &'static str, name: String, pw: &'static str| {
        let (base, path) = (t.base.clone(), path.clone());
        async move {
            http()
                .post(format!("{base}{path}"))
                .header("Origin", ORIGIN)
                .header("X-Forwarded-For", xff)
                .form(&[("name", name.as_str()), ("password", pw)])
                .send()
                .await
                .unwrap()
                .status()
                .as_u16()
        }
    };
    for i in 0..30 {
        // a different name each time: only the address counter fills up
        assert_eq!(post("198.51.100.7", format!("user{i}"), "wrong").await, 401);
    }
    assert_eq!(post("198.51.100.7", "Anna".into(), PW).await, 429);
    // the proxy's right-most entry is the address: a forged left part does not help
    assert_eq!(post("1.2.3.4, 198.51.100.7", "Anna".into(), PW).await, 429);
    assert_eq!(post("198.51.100.8", "Anna".into(), PW).await, 303);
}

#[tokio::test]
async fn a_person_without_a_right_on_the_workspace_is_told_so() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let w2 = t.add_ws("Other").await;
    let anna = person(&t, "Anna", json!({ &w2.id: "owner" })).await;
    let f = start_flow(&t, &w).await;
    let ck = password(&t, &f, "Anna", PW).await;
    let r = page_post(
        &t,
        &format!("/signin/{}/code", f.flow),
        &[("code", &fresh_code(&t, &anna))],
        Some(&ck),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 403);
    assert!(r
        .text()
        .await
        .unwrap()
        .contains("You have no access to Studio"));
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM signin_codes", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 0);
}

#[tokio::test]
async fn check_says_null_after_a_removed_right_or_person() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let w2 = t.add_ws("Other").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner", &w2.id: "member" })).await;
    let (bid, _) = add_person(&t, "Ben", json!({ &w.id: "member" })).await;
    let (s, v) = t
        .call(
            &w,
            "POST",
            "/v1/signin/check",
            Some(json!({"people": [anna.id, bid, "rp_0000000000000000"]})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(
        v["people"][&anna.id],
        json!({"name": "Anna", "right": "owner", "gen": 0})
    );
    assert_eq!(
        v["people"][&bid],
        json!({"name": "Ben", "right": "member", "gen": 0})
    );
    assert_eq!(v["people"]["rp_0000000000000000"], Value::Null);
    // the right on this workspace goes
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{}", anna.id),
            Some(json!({"workspaces": { &w2.id: "member" }})),
        )
        .await;
    assert_eq!(s, 200);
    let (_, v) = t
        .call(
            &w,
            "POST",
            "/v1/signin/check",
            Some(json!({"people": [anna.id]})),
        )
        .await;
    assert_eq!(v["people"][&anna.id], Value::Null);
    let (_, v) = t
        .call(
            &w2,
            "POST",
            "/v1/signin/check",
            Some(json!({"people": [anna.id]})),
        )
        .await;
    assert_eq!(v["people"][&anna.id]["right"], "member");
    // the person goes
    let (s, _) = t
        .admin_json("DELETE", &format!("/admin/api/people/{bid}"), None)
        .await;
    assert_eq!(s, 204);
    let (_, v) = t
        .call(
            &w,
            "POST",
            "/v1/signin/check",
            Some(json!({"people": [bid]})),
        )
        .await;
    assert_eq!(v["people"][&bid], Value::Null);
    // shape
    for bad in [
        json!([]),
        json!(["x"]),
        json!((0..51).map(|_| "rp_0000000000000000").collect::<Vec<_>>()),
    ] {
        let (s, _) = t
            .call(&w, "POST", "/v1/signin/check", Some(json!({"people": bad})))
            .await;
        assert_eq!(s, 422);
    }
}

// ---------- admin ----------

#[tokio::test]
async fn admin_people_setup_reset_and_remove() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let (id, token) = add_person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/people",
            Some(json!({"name": "ANNA", "workspaces": {}})),
        )
        .await;
    assert_eq!(s, 409, "names are unique in any case: {v}");
    let (s, _) = t
        .admin_json(
            "POST",
            "/admin/api/people",
            Some(json!({"name": "Ben", "workspaces": {"ws_nope": "owner"}})),
        )
        .await;
    assert_eq!(s, 422);
    let (s, _) = t
        .admin_json(
            "POST",
            "/admin/api/people",
            Some(json!({"name": "Ben", "workspaces": { &w.id: "read" }})),
        )
        .await;
    assert_eq!(s, 422);
    let (s, v) = t.admin_json("GET", "/admin/api/people", None).await;
    assert_eq!(s, 200);
    assert_eq!(v[0]["id"], id.as_str());
    assert_eq!(v[0]["set_up"], false);
    assert_eq!(v[0]["workspaces"], json!({ &w.id: "owner" }));
    assert!(v[0].get("setup_url").is_none(), "the link is shown once");
    let raw = serde_json::to_string(&v).unwrap();
    assert!(!raw.contains(&token));
    // setup only from the relay's own page
    let r = post_json(
        &t,
        "/signin/setup/start",
        json!({"token": token}),
        Some("https://evil.example"),
    )
    .await;
    assert_eq!(r.status(), 403);
    let anna = setup(&t, &id, "Anna", &token).await;
    let r = post_json(
        &t,
        "/signin/setup/start",
        json!({"token": token}),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 410, "a setup link works once");
    let (_, v) = t.admin_json("GET", "/admin/api/people", None).await;
    assert_eq!(v[0]["set_up"], true);
    sign_in(&t, &w, &anna).await;

    // reset: a new link; the old password no longer works
    let (s, v) = t
        .admin_json("POST", &format!("/admin/api/people/{id}/reset"), None)
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["set_up"], false);
    let token2 = v["setup_url"]
        .as_str()
        .unwrap()
        .split('#')
        .nth(1)
        .unwrap()
        .to_string();
    let f = start_flow(&t, &w).await;
    let r = page_post(
        &t,
        &format!("/signin/{}/password", f.flow),
        &[("name", "Anna"), ("password", PW)],
        None,
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 401);
    let anna = setup(&t, &id, "Anna", &token2).await;
    assert_eq!(anna.recovery.len(), 10);
    sign_in(&t, &w, &anna).await;

    // phones belong to a person; removing the person removes their phones and logs them out
    // ORCH-4504: the phone is made for the person (it cannot be moved to another person afterwards)
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/phones",
            Some(json!({"name": "Anna's phone", "person": id})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let code = v["link"].as_str().unwrap().split("code=").nth(1).unwrap();
    let r = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&json!({"code": code, "name": "Test iPhone"}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let v: Value = r.json().await.unwrap();
    let phone = (
        v["phone_id"].as_str().unwrap().to_string(),
        v["token"].as_str().unwrap().to_string(),
    );
    let other = t.add_person_on(&[]).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/phones/{}/person", phone.0),
            Some(json!({"person": other})),
        )
        .await;
    assert_eq!(s, 422, "a phone with a person cannot move to another");
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/phones/{}/person", phone.0),
            Some(json!({"person": "rp_nobody"})),
        )
        .await;
    assert_eq!(s, 422);
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/phones/ph_nothing/person",
            Some(json!({"person": null})),
        )
        .await;
    assert_eq!(s, 404);
    let (_, v) = t.admin_json("GET", "/admin/api/phones", None).await;
    assert_eq!(v["items"][0]["person"], id.as_str());
    assert_eq!(v["items"][0]["paired"], true);
    let (_, v) = t.admin_json("GET", "/admin/api/people", None).await;
    let anna = v
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == id.as_str())
        .unwrap();
    assert_eq!(anna["phones"], json!([phone.0]));
    assert_eq!(
        t.phone(&phone, "GET", "/v1/phone/workspaces", None).await.0,
        200
    );
    let (s, _) = t
        .admin_json("DELETE", &format!("/admin/api/people/{id}"), None)
        .await;
    assert_eq!(s, 204);
    assert_eq!(
        t.phone(&phone, "GET", "/v1/phone/workspaces", None).await.0,
        401,
        "signed out"
    );
    let (_, v) = t.admin_json("GET", "/admin/api/phones", None).await;
    assert_eq!(
        v["items"],
        json!([]),
        "the person's phone is removed with them"
    );
    let (_, v) = t.admin_json("GET", "/admin/api/people", None).await;
    assert_eq!(
        v.as_array().unwrap().len(),
        1,
        "only the other person is left"
    );
    let (s, _) = t
        .admin_json("DELETE", &format!("/admin/api/people/{other}"), None)
        .await;
    assert_eq!(s, 204);
    let (_, v) = t.admin_json("GET", "/admin/api/people", None).await;
    assert_eq!(v, json!([]));
    assert_eq!(
        t.admin_json("DELETE", &format!("/admin/api/people/{id}"), None)
            .await
            .0,
        404
    );
    // admin token required
    let r = reqwest::Client::new()
        .get(format!("{}/admin/api/people", t.admin))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
}

#[tokio::test]
async fn setup_page_keeps_the_token_out_of_the_address() {
    let t = start().await;
    let r = page_get(&t, "/signin/setup", None).await;
    assert_eq!(r.status(), 200);
    assert_eq!(r.headers()["cache-control"], "no-store");
    let html = r.text().await.unwrap();
    assert!(html.contains("/signin/setup.js") && !html.contains("<style"));
    let js = page_get(&t, "/signin/setup.js", None)
        .await
        .text()
        .await
        .unwrap();
    assert!(js.contains("location.hash") && js.contains("history.replaceState"));
    let r = post_json(
        &t,
        "/signin/setup/start",
        json!({"token": "ss_wrong"}),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 410);
}

// ---------- outside accounts (a tiny OIDC provider) ----------

mod idp {
    use super::*;
    use axum::extract::{Form, Query, State};
    use axum::response::{IntoResponse, Redirect};
    use axum::routing::{get, post};
    use axum::{Json, Router};
    use rsa::pkcs1::EncodeRsaPrivateKey;
    use rsa::traits::PublicKeyParts;
    use std::collections::HashMap;
    use std::sync::{Arc, Mutex, OnceLock};

    pub struct Mode {
        pub sub: String,
        pub wrong_nonce: bool,
        pub aud: Option<String>,
        /// the id of the key in the key list and on each token (a changed id = the provider rotated its keys)
        pub kid: String,
    }

    pub struct Idp {
        pub issuer: String,
        der: Vec<u8>,
        n: String,
        e: String,
        codes: Mutex<HashMap<String, (String, String)>>,
        pub mode: Mutex<Mode>,
    }

    /// One RSA key per test run, made now (never a committed private key).
    fn key() -> &'static rsa::RsaPrivateKey {
        static K: OnceLock<rsa::RsaPrivateKey> = OnceLock::new();
        K.get_or_init(|| rsa::RsaPrivateKey::new(&mut rand::rngs::OsRng, 2048).unwrap())
    }

    pub async fn start() -> Arc<Idp> {
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let issuer = format!("http://{}", l.local_addr().unwrap());
        let k = key();
        let idp = Arc::new(Idp {
            issuer,
            der: k.to_pkcs1_der().unwrap().as_bytes().to_vec(),
            n: B64URL.encode(k.n().to_bytes_be()),
            e: B64URL.encode(k.e().to_bytes_be()),
            codes: Mutex::new(HashMap::new()),
            mode: Mutex::new(Mode {
                sub: "user-123".into(),
                wrong_nonce: false,
                aud: None,
                kid: "k1".into(),
            }),
        });
        let app = Router::new()
            .route("/.well-known/openid-configuration", get(discovery))
            .route("/jwks", get(jwks))
            .route("/authorize", get(authorize))
            .route("/token", post(token))
            .with_state(idp.clone());
        tokio::spawn(axum::serve(l, app).into_future());
        idp
    }

    async fn discovery(State(i): State<Arc<Idp>>) -> Json<Value> {
        Json(
            json!({"issuer": i.issuer, "authorization_endpoint": format!("{}/authorize", i.issuer),
            "token_endpoint": format!("{}/token", i.issuer), "jwks_uri": format!("{}/jwks", i.issuer),
            "response_types_supported": ["code"], "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"]}),
        )
    }

    async fn jwks(State(i): State<Arc<Idp>>) -> Json<Value> {
        Json(
            json!({"keys": [{"kty": "RSA", "use": "sig", "alg": "RS256", "kid": i.mode.lock().unwrap().kid, "n": i.n, "e": i.e}]}),
        )
    }

    async fn authorize(
        State(i): State<Arc<Idp>>,
        Query(q): Query<HashMap<String, String>>,
    ) -> impl IntoResponse {
        assert_eq!(q["response_type"], "code");
        assert_eq!(q["client_id"], "relay-client");
        assert_eq!(q["redirect_uri"], "https://relay.test/signin/oidc/back");
        assert_eq!(q["code_challenge_method"], "S256");
        let code = orch_relay::util::rand_token("c_", 16);
        i.codes.lock().unwrap().insert(
            code.clone(),
            (q["nonce"].clone(), q["code_challenge"].clone()),
        );
        Redirect::to(&format!(
            "{}?code={code}&state={}",
            q["redirect_uri"], q["state"]
        ))
    }

    async fn token(
        State(i): State<Arc<Idp>>,
        Form(f): Form<HashMap<String, String>>,
    ) -> impl IntoResponse {
        let Some((nonce, challenge)) = i.codes.lock().unwrap().remove(&f["code"]) else {
            return (
                axum::http::StatusCode::BAD_REQUEST,
                Json(json!({"error": "invalid_grant"})),
            );
        };
        assert_eq!(
            B64URL.encode(Sha256::digest(f["code_verifier"].as_bytes())),
            challenge,
            "PKCE"
        );
        assert_eq!(f["redirect_uri"], "https://relay.test/signin/oidc/back");
        let m = i.mode.lock().unwrap();
        let now = orch_relay::util::now();
        let claims = json!({"iss": i.issuer, "sub": m.sub, "aud": m.aud.clone().unwrap_or("relay-client".into()),
            "exp": now + 300, "iat": now, "nonce": if m.wrong_nonce { "not-the-nonce".to_string() } else { nonce }});
        let mut h = jsonwebtoken::Header::new(jsonwebtoken::Algorithm::RS256);
        h.kid = Some(m.kid.clone());
        let jwt = jsonwebtoken::encode(
            &h,
            &claims,
            &jsonwebtoken::EncodingKey::from_rsa_der(&i.der),
        )
        .unwrap();
        (
            axum::http::StatusCode::OK,
            Json(
                json!({"access_token": "at", "token_type": "Bearer", "expires_in": 300, "id_token": jwt}),
            ),
        )
    }
}

fn providers_file(t: &T, issuer: &str, second_factor: bool) {
    let secret = t.dir.path().join("test.secret");
    std::fs::write(&secret, "s3cret-value\n").unwrap();
    std::fs::write(
        t.dir.path().join("signin-providers.json"),
        serde_json::to_vec(&json!([{"id": "test", "name": "Test Login", "issuer": issuer, "client_id": "relay-client",
            "client_secret_file": secret, "second_factor": second_factor}]))
        .unwrap(),
    )
    .unwrap();
}

/// Follow the relay → provider → relay round: returns the relay's answer to `/signin/oidc/back`.
async fn via_provider(
    t: &T,
    relay_redirect: &reqwest::Response,
    cookie: &str,
) -> reqwest::Response {
    assert_eq!(relay_redirect.status(), 303);
    via_provider_url(t, &location(relay_redirect), cookie).await
}

/// The provider → relay part of the round, from the provider address the relay gave.
async fn via_provider_url(t: &T, to_idp: &str, cookie: &str) -> reqwest::Response {
    let r = http().get(to_idp).send().await.unwrap();
    assert!(r.status().is_redirection());
    let back = location(&r).replacen(ORIGIN, &t.base, 1);
    page_get(t, &back.replacen(&t.base, "", 1), Some(cookie)).await
}

/// The setup page's POST that starts linking an outside account.
async fn link_start(t: &T, cookie: Option<&str>, origin: Option<&str>) -> reqwest::Response {
    let mut r = http()
        .post(format!("{}/signin/setup/with/test", t.base))
        .json(&json!({}));
    if let Some(o) = origin {
        r = r.header("Origin", o);
    }
    if let Some(c) = cookie {
        r = r.header("Cookie", c);
    }
    r.send().await.unwrap()
}

/// The provider address the relay answers for linking.
async fn link_url(t: &T, cookie: &str) -> String {
    let r = link_start(t, Some(cookie), Some(ORIGIN)).await;
    assert_eq!(r.status(), 200);
    assert_eq!(r.headers()["cache-control"], "no-store");
    let v: Value = r.json().await.unwrap();
    v["url"].as_str().unwrap().to_string()
}

#[tokio::test]
async fn outside_account_link_during_setup_then_sign_in() {
    let t = start().await;
    let idp = idp::start().await;
    providers_file(&t, &idp.issuer, false);
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;

    // the provider list for the admin has no secret
    let (s, v) = t
        .admin_json("GET", "/admin/api/signin/providers", None)
        .await;
    assert_eq!(s, 200);
    assert_eq!(
        v,
        json!([{"id": "test", "name": "Test Login", "issuer": idp.issuer, "second_factor": false}])
    );

    // linking needs the setup browser, a POST from the relay's own page
    assert_eq!(link_start(&t, None, Some(ORIGIN)).await.status(), 403);
    assert_eq!(
        page_get(&t, "/signin/setup/with/test", Some(&anna.link_cookie))
            .await
            .status(),
        405,
        "no GET: another site cannot start it with a link"
    );
    assert_eq!(
        link_start(&t, Some(&anna.link_cookie), None).await.status(),
        403
    );
    assert_eq!(
        link_start(&t, Some(&anna.link_cookie), Some("https://evil.example"))
            .await
            .status(),
        403
    );
    let to_idp = link_url(&t, &anna.link_cookie).await;
    let done = via_provider_url(&t, &to_idp, &anna.link_cookie).await;
    assert_eq!(done.status(), 200);
    assert!(done
        .text()
        .await
        .unwrap()
        .contains("also sign in with Test Login"));
    let (_, v) = t.admin_json("GET", "/admin/api/people", None).await;
    assert_eq!(
        v[0]["links"],
        json!([{"provider": "test", "issuer": idp.issuer}])
    );

    // the page offers the provider
    let f = start_flow(&t, &w).await;
    let html = page_get(&t, &format!("/signin/{}", f.flow), None)
        .await
        .text()
        .await
        .unwrap();
    assert!(
        html.contains(&format!("/signin/{}/with/test", f.flow))
            && html.contains("Sign in with Test Login")
    );
    // sign in with it: then the relay's own code (second_factor: false)
    let r = page_get(&t, &format!("/signin/{}/with/test", f.flow), None).await;
    let ck = set_cookie(&r).unwrap();
    let back = via_provider(&t, &r, &ck).await;
    assert_eq!(back.status(), 303);
    assert_eq!(location(&back), format!("/signin/{}", f.flow));
    let page = page_get(&t, &format!("/signin/{}", f.flow), Some(&ck))
        .await
        .text()
        .await
        .unwrap();
    assert!(page.contains("authenticator"));
    let c = code(&t, &f, &ck, &fresh_code(&t, &anna)).await;
    let (s, v) = exchange(&t, &w, &c, &f.verifier).await;
    assert_eq!(s, 200, "{v}");
    assert!(v["ticket"]
        .as_str()
        .unwrap()
        .contains(r#""amr":["oidc:test","otp"]"#));

    // ORCH-3785: two outside sign-ins started in two tabs of one browser both come back and finish
    let (f1, f2) = (start_flow(&t, &w).await, start_flow(&t, &w).await);
    let r1 = page_get(&t, &format!("/signin/{}/with/test", f1.flow), None).await;
    let r2 = page_get(&t, &format!("/signin/{}/with/test", f2.flow), None).await;
    let jar = format!("{}; {}", set_cookie(&r1).unwrap(), set_cookie(&r2).unwrap());
    for (f, r) in [(&f1, &r1), (&f2, &r2)] {
        let back = via_provider(&t, r, &jar).await;
        assert_eq!(back.status(), 303);
        assert_eq!(location(&back), format!("/signin/{}", f.flow));
        let c = code(&t, f, &jar, &fresh_code(&t, &anna)).await;
        assert_eq!(exchange(&t, &w, &c, &f.verifier).await.0, 200);
    }

    // the provider's state works once, and only in the browser that started it
    let f = start_flow(&t, &w).await;
    let r = page_get(&t, &format!("/signin/{}/with/test", f.flow), None).await;
    let ck = set_cookie(&r).unwrap();
    let to_idp = location(&r);
    let r2 = http().get(&to_idp).send().await.unwrap();
    let back = location(&r2).replacen(ORIGIN, "", 1);
    assert_eq!(
        page_get(
            &t,
            &back,
            Some(&format!("{}=other", ck.split('=').next().unwrap()))
        )
        .await
        .status(),
        403
    );
    assert_eq!(
        page_get(&t, &back, Some(&ck)).await.status(),
        410,
        "the state was used by the try before"
    );

    // second_factor: true goes straight back
    providers_file(&t, &idp.issuer, true);
    let f = start_flow(&t, &w).await;
    let r = page_get(&t, &format!("/signin/{}/with/test", f.flow), None).await;
    let ck = set_cookie(&r).unwrap();
    let back = via_provider(&t, &r, &ck).await;
    assert_eq!(back.status(), 303);
    let to = location(&back);
    assert!(to.starts_with(BACK), "{to}");
    let (s, v) = exchange(&t, &w, &query(&to, "code").unwrap(), &f.verifier).await;
    assert_eq!(s, 200);
    assert!(v["ticket"]
        .as_str()
        .unwrap()
        .contains(r#""amr":["oidc:test"]"#));
}

#[tokio::test]
async fn outside_account_refusals() {
    let t = start().await;
    let idp = idp::start().await;
    providers_file(&t, &idp.issuer, true);
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let to_idp = link_url(&t, &anna.link_cookie).await;
    assert_eq!(
        via_provider_url(&t, &to_idp, &anna.link_cookie)
            .await
            .status(),
        200
    );

    let attempt = |sub: &'static str, wrong_nonce: bool, aud: Option<&'static str>| {
        let (t, idp, w) = (&t, idp.clone(), &w);
        async move {
            *idp.mode.lock().unwrap() = idp::Mode {
                sub: sub.into(),
                wrong_nonce,
                aud: aud.map(str::to_string),
                kid: "k1".into(),
            };
            let f = start_flow(t, w).await;
            let r = page_get(t, &format!("/signin/{}/with/test", f.flow), None).await;
            let ck = set_cookie(&r).unwrap();
            let back = via_provider(t, &r, &ck).await;
            (back.status().as_u16(), back.text().await.unwrap())
        }
    };
    // an account nobody linked (never matched by e-mail or anything else)
    let (s, body) = attempt("someone-else", false, None).await;
    assert_eq!(s, 403);
    assert!(body.contains("This account is not linked to anyone here. Ask your relay admin."));
    // the crate's checks: nonce and audience
    let (s, body) = attempt("user-123", true, None).await;
    assert_eq!(s, 502, "{body}");
    let (s, _) = attempt("user-123", false, Some("another-client")).await;
    assert_eq!(s, 502);
    // and the linked one goes through
    let (s, _) = attempt("user-123", false, None).await;
    assert_eq!(s, 303);
    // a removed person's link is gone
    t.admin_json("DELETE", &format!("/admin/api/people/{}", anna.id), None)
        .await;
    let (s, _) = attempt("user-123", false, None).await;
    assert_eq!(s, 403);
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM person_links", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 0);
}

#[tokio::test]
async fn reset_removes_linked_outside_accounts() {
    // ORCH-3691: Reset is the admin's way to end every way in; a linked outside account is one
    // (with second_factor: true it signs in alone), so it must not outlive a Reset.
    let t = start().await;
    let idp = idp::start().await;
    providers_file(&t, &idp.issuer, true);
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let bert = person(&t, "Bert", json!({ &w.id: "member" })).await;
    for p in [&anna, &bert] {
        let to_idp = link_url(&t, &p.link_cookie).await;
        *idp.mode.lock().unwrap() = idp::Mode {
            sub: format!("sub-{}", p.id),
            wrong_nonce: false,
            aud: None,
            kid: "k1".into(),
        };
        assert_eq!(
            via_provider_url(&t, &to_idp, &p.link_cookie).await.status(),
            200
        );
    }
    let attempt = |sub: String| {
        let (t, idp, w) = (&t, idp.clone(), &w);
        async move {
            *idp.mode.lock().unwrap() = idp::Mode {
                sub,
                wrong_nonce: false,
                aud: None,
                kid: "k1".into(),
            };
            let f = start_flow(t, w).await;
            let r = page_get(t, &format!("/signin/{}/with/test", f.flow), None).await;
            let ck = set_cookie(&r).unwrap();
            via_provider(t, &r, &ck).await.status().as_u16()
        }
    };
    // before the Reset the link alone signs Anna in
    assert_eq!(attempt(format!("sub-{}", anna.id)).await, 303);
    // a second link started in the old setup browser before the Reset
    let pending_link = link_url(&t, &anna.link_cookie).await;

    let (s, v) = t
        .admin_json(
            "POST",
            &format!("/admin/api/people/{}/reset", anna.id),
            None,
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["links"], json!([]), "the admin page shows no link left");
    // after it the old link is refused like an account nobody linked
    assert_eq!(attempt(format!("sub-{}", anna.id)).await, 403);
    let links = |who: &str| -> i64 {
        t.app
            .db
            .lock()
            .unwrap()
            .query_row(
                "SELECT COUNT(*) FROM person_links WHERE person=?1",
                [who],
                |r| r.get(0),
            )
            .unwrap()
    };
    assert_eq!(links(&anna.id), 0);
    // someone else's link stays and still works
    assert_eq!(links(&bert.id), 1);
    assert_eq!(attempt(format!("sub-{}", bert.id)).await, 303);

    // the link started before the Reset cannot be finished after it
    *idp.mode.lock().unwrap() = idp::Mode {
        sub: "sub-late".into(),
        wrong_nonce: false,
        aud: None,
        kid: "k1".into(),
    };
    assert_eq!(
        via_provider_url(&t, &pending_link, &anna.link_cookie)
            .await
            .status(),
        403
    );
    assert_eq!(links(&anna.id), 0);
    // from the new setup link Anna links her account again, and it signs her in
    let token = v["setup_url"].as_str().unwrap().split('#').nth(1).unwrap();
    let anna2 = setup(&t, &anna.id, "Anna", token).await;
    let to_idp = link_url(&t, &anna2.link_cookie).await;
    *idp.mode.lock().unwrap() = idp::Mode {
        sub: format!("sub-{}", anna.id),
        wrong_nonce: false,
        aud: None,
        kid: "k1".into(),
    };
    assert_eq!(
        via_provider_url(&t, &to_idp, &anna2.link_cookie)
            .await
            .status(),
        200
    );
    assert_eq!(attempt(format!("sub-{}", anna.id)).await, 303);
}

#[tokio::test]
async fn deleting_a_workspace_removes_its_rights_flows_and_codes() {
    let t = start().await;
    let w = t.add_ws("Gone").await;
    let w2 = t.add_ws("Stays").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner", &w2.id: "member" })).await;
    sign_in(&t, &w, &anna).await;
    start_flow(&t, &w).await;
    let (s, _) = t
        .admin_json("DELETE", &format!("/admin/api/workspaces/{}", w.id), None)
        .await;
    assert_eq!(s, 204);
    let c = t.app.db.lock().unwrap();
    for table in ["person_rights", "signin_flows", "signin_codes"] {
        let n: i64 = c
            .query_row(
                &format!("SELECT COUNT(*) FROM {table} WHERE workspace=?1"),
                [&w.id],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(n, 0, "{table}");
    }
    let n: i64 = c
        .query_row(
            "SELECT COUNT(*) FROM person_rights WHERE workspace=?1",
            [&w2.id],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(n, 1);
}

/// Security review (ORCH-3033): wrong codes sent at once still count one by one (the code step holds the
/// database for its whole check), so parallel guesses never get past the five-per-person limit.
#[tokio::test]
async fn parallel_wrong_codes_stay_within_the_limit() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let p = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let f = start_flow(&t, &w).await;
    let ck = password(&t, &f, &p.name, PW).await;
    let mut tasks = vec![];
    for i in 0..20 {
        let url = format!("{}/signin/{}/code", t.base, f.flow);
        let ck = ck.clone();
        tasks.push(tokio::spawn(async move {
            let guess = format!("{:06}", (i * 7919) % 1_000_000);
            http()
                .post(url)
                .form(&[("code", guess.as_str())])
                .header("Origin", ORIGIN)
                .header("Cookie", ck)
                .send()
                .await
                .unwrap()
                .status()
                .as_u16()
        }));
    }
    let mut checked = 0;
    for h in tasks {
        let s = h.await.unwrap();
        assert!(s == 401 || s == 429 || s == 303, "{s}");
        if s == 401 {
            checked += 1;
        }
    }
    assert!(checked <= 5, "{checked} wrong codes were checked");
}

/// Live Chromium run (ORCH-3033): with `no-referrer` Chromium sends `Origin: null` on the form POSTs and the
/// Origin check refuses them all. The pages send the referrer to the relay itself only.
#[tokio::test]
async fn sign_in_pages_keep_the_origin_header() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let f = start_flow(&t, &w).await;
    for path in [format!("/signin/{}", f.flow), "/signin/setup".to_string()] {
        let r = page_get(&t, &path, None).await;
        assert_eq!(r.status(), 200, "{path}");
        assert_eq!(r.headers()["referrer-policy"], "same-origin", "{path}");
        let html = r.text().await.unwrap();
        assert!(
            html.contains(r#"<meta name="referrer" content="same-origin">"#)
                && !html.contains("no-referrer"),
            "{path}"
        );
    }
}

/// Security review (ORCH-3033): wrong passwords sent at once are counted before argon2 runs, so parallel
/// guesses never get past the five-per-person limit.
#[tokio::test]
async fn parallel_wrong_passwords_stay_within_the_limit() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let p = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let f = start_flow(&t, &w).await;
    let mut tasks = vec![];
    for i in 0..40 {
        let url = format!("{}/signin/{}/password", t.base, f.flow);
        tasks.push(tokio::spawn(async move {
            let guess = format!("wrong password {i}");
            http()
                .post(url)
                .form(&[("name", "Anna"), ("password", guess.as_str())])
                .header("Origin", ORIGIN)
                .send()
                .await
                .unwrap()
                .status()
                .as_u16()
        }));
    }
    let (mut checked, mut waited) = (0, 0);
    for h in tasks {
        match h.await.unwrap() {
            401 => checked += 1,
            429 => waited += 1,
            s => panic!("{s}"),
        }
    }
    assert!(checked <= 5, "{checked} wrong passwords were checked");
    assert_eq!(checked + waited, 40);
    let stored: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM signin_failures WHERE k=?1",
            [format!("p:{}", p.id)],
            |r| r.get(0),
        )
        .unwrap();
    assert!(stored <= 5, "{stored} failures stored");
    assert_eq!(stored, checked);
}

/// Review (ORCH-3033): after an admin Reset the person is signed out of every workspace: the check answers a higher
/// `gen` than the ticket the workspace holds.
#[tokio::test]
async fn check_after_a_reset_answers_a_higher_gen() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let (f, c) = sign_in(&t, &w, &anna).await;
    let (s, v) = exchange(&t, &w, &c, &f.verifier).await;
    assert_eq!(s, 200, "{v}");
    let tv: Value = serde_json::from_str(v["ticket"].as_str().unwrap()).unwrap();
    assert_eq!(tv["gen"], 0);
    let check = || async {
        t.call(
            &w,
            "POST",
            "/v1/signin/check",
            Some(json!({"people": [anna.id]})),
        )
        .await
        .1["people"][&anna.id]
            .clone()
    };
    assert_eq!(check().await["gen"], 0);
    let (s, v) = t
        .admin_json(
            "POST",
            &format!("/admin/api/people/{}/reset", anna.id),
            None,
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(
        check().await,
        json!({"name": "Anna", "right": "owner", "gen": 1})
    );
    // set up again: the new ticket carries the new gen
    let token = v["setup_url"].as_str().unwrap().split('#').nth(1).unwrap();
    let anna = setup(&t, &anna.id, "Anna", token).await;
    let (f, c) = sign_in(&t, &w, &anna).await;
    let (_, v) = exchange(&t, &w, &c, &f.verifier).await;
    let tv: Value = serde_json::from_str(v["ticket"].as_str().unwrap()).unwrap();
    assert_eq!(tv["gen"], 1);
}

/// Review (ORCH-3033): relay names are what workspaces accept (A-Z, digits, space, . _ @ -; 1 to 40), so a
/// workspace shows the same name and never merges two people.
#[tokio::test]
async fn person_names_use_only_what_workspaces_accept() {
    let t = start().await;
    let (id, _) = add_person(&t, "Anna B.", json!({})).await;
    for bad in [
        "".to_string(),
        "   ".into(),
        "a".repeat(41),
        "Jürg".into(),
        "Anna<script>".into(),
        "a/b".into(),
    ] {
        let (s, v) = t
            .admin_json("POST", "/admin/api/people", Some(json!({"name": bad})))
            .await;
        assert_eq!(s, 422, "{bad:?}: {v}");
        assert!(v["message"].as_str().unwrap().contains("40"), "{v}");
        let (s, _) = t
            .admin_json(
                "PATCH",
                &format!("/admin/api/people/{id}"),
                Some(json!({"name": bad})),
            )
            .await;
        assert_eq!(s, 422, "rename {bad:?}");
    }
    let (s, v) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{id}"),
            Some(json!({"name": "  anna_b-2@team  "})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["name"], "anna_b-2@team");
    let (s, _) = t
        .admin_json(
            "POST",
            "/admin/api/people",
            Some(json!({"name": "a".repeat(40)})),
        )
        .await;
    assert_eq!(s, 201);
}

/// ORCH-3731: a second setup start (another tab) while the first one finishes never stores a secret the person
/// never saw: the finish keeps only the secret its code was checked against, or refuses.
#[tokio::test]
async fn a_setup_restarted_in_another_tab_never_keeps_an_unseen_secret() {
    let t = start().await;
    let (id, token) = add_person(&t, "Anna", json!({})).await;
    let r = post_json(
        &t,
        "/signin/setup/start",
        json!({"token": token}),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 200);
    let v: Value = r.json().await.unwrap();
    let secret = b32dec(v["key"].as_str().unwrap());
    let seen: Vec<u8> = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT totp_pending FROM people WHERE id=?1", [&id], |r| {
            r.get(0)
        })
        .unwrap();
    let code = setup_code(&secret).await;
    let base = t.base.clone();
    let tok = token.clone();
    let finish = tokio::spawn(async move {
        http()
            .post(format!("{base}/signin/setup/finish"))
            .header("Origin", ORIGIN)
            .json(&json!({"token": tok, "password": PW, "code": code}))
            .send()
            .await
            .unwrap()
            .status()
            .as_u16()
    });
    // the other tab starts again while the password is hashed
    tokio::time::sleep(std::time::Duration::from_millis(5)).await;
    let again = post_json(
        &t,
        "/signin/setup/start",
        json!({"token": token}),
        Some(ORIGIN),
    )
    .await;
    let finished = finish.await.unwrap();
    let kept: Option<Vec<u8>> = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT totp FROM people WHERE id=?1", [&id], |r| r.get(0))
        .unwrap();
    if finished == 200 {
        assert_eq!(
            kept.as_deref(),
            Some(&seen[..]),
            "the kept secret is the one the code was checked against"
        );
    } else {
        assert_eq!(finished, 410);
        assert!(kept.is_none());
        assert_eq!(again.status(), 200);
    }
}

/// ORCH-5154: the setup page loaded again in the same tab shows the same key. Anyone else who opens the link gets
/// another one, before or after, and never learns the key the person finishes with.
#[tokio::test]
async fn a_setup_key_is_shown_again_only_to_the_tab_that_saw_it() {
    let t = start().await;
    let (id, token) = add_person(&t, "Anna", json!({})).await;
    let start_key = |token: String, mark: Option<&'static str>| {
        let t = &t;
        async move {
            let mut body = json!({"token": token});
            if let Some(m) = mark {
                body["mark"] = json!(m);
            }
            let r = post_json(t, "/signin/setup/start", body, Some(ORIGIN)).await;
            assert_eq!(r.status(), 200);
            let v: Value = r.json().await.unwrap();
            v["key"].as_str().unwrap().to_string()
        }
    };
    const MINE: Option<&str> = Some("0123456789abcdef0123456789abcdef");
    const THEIRS: Option<&str> = Some("fedcba9876543210fedcba9876543210");
    let mine = start_key(token.clone(), MINE).await;
    assert_eq!(start_key(token.clone(), MINE).await, mine, "a reload");
    for other in [THEIRS, None, Some(""), Some("0")] {
        assert_ne!(start_key(token.clone(), other).await, mine, "{other:?}");
    }
    // somebody else opened the link in between: the person reloads and their scanned entry is good again
    assert_eq!(start_key(token.clone(), MINE).await, mine);
    let code = setup_code(&b32dec(&mine)).await;
    let r = post_json(
        &t,
        "/signin/setup/finish",
        json!({"token": token, "password": PW, "code": code}),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 200);
    // a Reset makes a new link, and the same tab gets a new key for it
    let (s, v) = t
        .admin_json("POST", &format!("/admin/api/people/{id}/reset"), None)
        .await;
    assert_eq!(s, 200, "{v}");
    let link = v["setup_url"].as_str().unwrap();
    let token = link.split('#').nth(1).unwrap().to_string();
    assert_ne!(start_key(token, MINE).await, mine);
}

/// ORCH-3731: when the provider rotates its keys, the next sign-in fetches them again instead of failing for up to
/// an hour on the cached ones; trouble at the provider is not counted against the person's address.
#[tokio::test]
async fn outside_sign_in_works_after_the_provider_rotates_its_keys() {
    let t = start().await;
    let idp = idp::start().await;
    providers_file(&t, &idp.issuer, true);
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let to_idp = link_url(&t, &anna.link_cookie).await;
    assert_eq!(
        via_provider_url(&t, &to_idp, &anna.link_cookie)
            .await
            .status(),
        200
    );
    let sign_in = || async {
        let f = start_flow(&t, &w).await;
        let r = page_get(&t, &format!("/signin/{}/with/test", f.flow), None).await;
        let ck = set_cookie(&r).unwrap();
        via_provider(&t, &r, &ck).await.status()
    };
    assert_eq!(sign_in().await, 303, "keys k1 cached");
    idp.mode.lock().unwrap().kid = "k2".into();
    // the keys are fetched again at most once a minute: right away the cached ones still count
    assert_eq!(sign_in().await, 502, "provider trouble page");
    t.app.signin.oidc.age(61);
    assert_eq!(sign_in().await, 303, "the rotated key k2 is fetched again");
}

#[tokio::test]
async fn two_sign_ins_in_two_tabs_of_one_browser_both_finish() {
    // ORCH-3785: each sign-in has its own browser cookie, so a second one never replaces the first's
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let one = start_flow(&t, &w).await;
    let two = start_flow(&t, &w).await;
    let ck1 = password(&t, &one, "Anna", PW).await;
    let ck2 = password(&t, &two, "Anna", PW).await;
    assert_ne!(
        ck1.split('=').next(),
        ck2.split('=').next(),
        "each sign-in names its own cookie"
    );
    assert!(
        !ck1.split('=').next().unwrap().contains(&one.flow),
        "the flow id is not in the cookie name"
    );
    // the browser sends both cookies to every sign-in page
    let jar = format!("{ck1}; {ck2}");
    let c1 = code(&t, &one, &jar, &fresh_code(&t, &anna)).await;
    let page = page_get(&t, &format!("/signin/{}", two.flow), Some(&jar))
        .await
        .text()
        .await
        .unwrap();
    assert!(
        page.contains("authenticator"),
        "the second tab still shows its code step: {page}"
    );
    let c2 = code(&t, &two, &jar, &fresh_code(&t, &anna)).await;
    assert_ne!(c1, c2);
    assert_eq!(exchange(&t, &w, &c1, &one.verifier).await.0, 200);
    assert_eq!(exchange(&t, &w, &c2, &two.verifier).await.0, 200);

    // one sign-in's cookie never opens another's code step, by its name or by its value under the other's name
    let three = start_flow(&t, &w).await;
    let ck3 = password(&t, &three, "Anna", PW).await;
    let swapped = format!(
        "{}={}",
        ck3.split('=').next().unwrap(),
        ck1.split_once('=').unwrap().1
    );
    let r = page_post(
        &t,
        &format!("/signin/{}/code", three.flow),
        &[("code", &fresh_code(&t, &anna))],
        Some(&swapped),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 403);
    let r = page_post(
        &t,
        &format!("/signin/{}/code", three.flow),
        &[("code", &fresh_code(&t, &anna))],
        Some(&ck1),
        Some(ORIGIN),
    )
    .await;
    assert_eq!(r.status(), 403);
}

// ---------- places (ORCH-4249) ----------

async fn places(t: &T, w: &Ws, handover: &str) -> (u16, Value) {
    t.call(
        w,
        "POST",
        "/v1/signin/places",
        Some(json!({ "handover": handover })),
    )
    .await
}

#[tokio::test]
async fn places_lists_the_persons_workspaces_only_for_a_live_sign_in_on_the_asking_workspace() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let w2 = t.add_ws("Archive").await;
    let w3 = t.add_ws("Not hers").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner", &w2.id: "member" })).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/dashboard", w2.id),
            Some(json!({"url": "https://archive.example.com"})),
        )
        .await;
    assert_eq!(s, 200);
    // w2 sends its local dashboard port: never handed to another workspace
    let r = t
        .http
        .get(format!("{}/v1/whoami", t.base))
        .header("X-Orch-Workspace", &w2.id)
        .header("Authorization", format!("Bearer {}", w2.token))
        .header("X-Orch-Local-Port", "64381")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);

    let (f, code) = sign_in(&t, &w, &anna).await;
    let (s, v) = exchange(&t, &w, &code, &f.verifier).await;
    assert_eq!(s, 200, "{v}");
    let hid = v["handover"].as_str().unwrap().to_string();
    assert!(hid.starts_with("sh_") && hid.len() > 40, "{hid}");

    let (s, v) = places(&t, &w, &hid).await;
    assert_eq!(s, 200, "{v}");
    let items = v["items"].as_array().unwrap();
    let ids: Vec<&str> = items.iter().map(|i| i["id"].as_str().unwrap()).collect();
    assert_eq!(
        ids,
        vec![w2.id.as_str(), w.id.as_str()],
        "by name, only hers"
    );
    assert_eq!(items[0]["name"], "Archive");
    assert_eq!(items[0]["dashboard_url"], "https://archive.example.com");
    assert_eq!(items[0]["current"], false);
    assert_eq!(items[1]["current"], true);
    assert_eq!(items[1]["dashboard_url"], Value::Null);
    for it in items {
        assert_eq!(it["online"], true, "both called the relay just now");
        for never in ["local_port", "pins", "right"] {
            assert!(it.get(never).is_none(), "{never} leaked: {it}");
        }
    }
    assert!(!v.to_string().contains(&w3.id));

    // another workspace cannot use this hand-over, nor can a made-up one work
    let (s, v) = places(&t, &w2, &hid).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (403, Some("handover_ended")),
        "{v}"
    );
    let (s, _) = places(&t, &w, "sh_madeupmadeupmadeupmadeupmadeupmadeupmadeup").await;
    assert_eq!(s, 403);
    for bad in [
        json!({}),
        json!({"handover": 5}),
        json!({"handover": "rp_x"}),
    ] {
        let (s, _) = t.call(&w, "POST", "/v1/signin/places", Some(bad)).await;
        assert_eq!(s, 422);
    }
    // no workspace token: no list
    let r = http()
        .post(format!("{}/v1/signin/places", t.base))
        .json(&json!({ "handover": hid }))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);

    // the right on the asking workspace goes: ended
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{}", anna.id),
            Some(json!({"workspaces": { &w2.id: "member" }})),
        )
        .await;
    assert_eq!(s, 200);
    let (s, _) = places(&t, &w, &hid).await;
    assert_eq!(s, 403);
    // given back: the same hand-over works again (the dashboard's own check decides about its session)
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{}", anna.id),
            Some(json!({"workspaces": { &w.id: "owner", &w2.id: "member" }})),
        )
        .await;
    assert_eq!(s, 200);
    let (s, _) = places(&t, &w, &hid).await;
    assert_eq!(s, 200);

    // a Reset ends every hand-over of the person
    let (s, _) = t
        .admin_json(
            "POST",
            &format!("/admin/api/people/{}/reset", anna.id),
            None,
        )
        .await;
    assert_eq!(s, 200);
    let (s, v) = places(&t, &w, &hid).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("handover_ended")));
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM signin_handovers", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 0);
}

#[tokio::test]
async fn a_hand_over_lasts_as_long_as_a_dashboard_session_and_ends_when_the_person_is_removed() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let mut ids = vec![];
    for _ in 0..2 {
        let (f, code) = sign_in(&t, &w, &anna).await;
        let (s, v) = exchange(&t, &w, &code, &f.verifier).await;
        assert_eq!(s, 200, "{v}");
        ids.push(v["handover"].as_str().unwrap().to_string());
    }
    assert_ne!(ids[0], ids[1], "one per sign-in");
    // at most MAX_HANDOVERS live per person and workspace: the oldest go first
    let mut more = vec![];
    for _ in 0..orch_relay::places::MAX_HANDOVERS {
        let id = orch_relay::places::new_handover(&t.app.db.lock().unwrap(), &w.id, &anna.id, 0)
            .unwrap();
        more.push(id);
    }
    assert_eq!(places(&t, &w, &ids[1]).await.0, 403, "pushed out");
    assert_eq!(places(&t, &w, more.last().unwrap()).await.0, 200);
    ids[1] = more.pop().unwrap();
    // a dashboard session lives up to 180 days (CAP_DAYS in workspace/src/orch/dashlogin.py) while it is used:
    // the hand-over works, and survives the purge, until then (ORCH-5435)
    let old = more.pop().unwrap(); // a live one (the first sign-in's was pushed out above)
    let aged = |days: i64, less: i64| {
        let c = t.app.db.lock().unwrap();
        c.execute(
            "UPDATE signin_handovers SET created_at=?1 WHERE hash=?2",
            rusqlite::params![
                now() - days * 86400 + less,
                orch_relay::util::token_hash(&old)
            ],
        )
        .unwrap();
        orch_relay::places::purge(&c, now());
    };
    aged(31, 0);
    assert_eq!(places(&t, &w, &old).await.0, 200, "day 31");
    aged(180, 600);
    assert_eq!(places(&t, &w, &old).await.0, 200, "just under 180 days");
    aged(180, 0);
    let (s, v) = places(&t, &w, &old).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("handover_ended")));
    assert_eq!(places(&t, &w, &ids[1]).await.0, 200);
    orch_relay::places::purge(&t.app.db.lock().unwrap(), now());
    let (s, _) = t
        .admin_json("DELETE", &format!("/admin/api/people/{}", anna.id), None)
        .await;
    assert_eq!(s, 204);
    assert_eq!(places(&t, &w, &ids[1]).await.0, 403);
}

// ---------- Hide workspaces (ORCH-4525) ----------

#[tokio::test]
async fn hide_from_a_dashboard_needs_the_persons_live_sign_in_there() {
    let t = start().await;
    let (w, w2, w3) = (
        t.add_ws("Studio").await,
        t.add_ws("Archive").await,
        t.add_ws("Not hers").await,
    );
    let anna = person(&t, "Anna", json!({ &w.id: "owner", &w2.id: "member" })).await;
    let (f, code) = sign_in(&t, &w, &anna).await;
    let (s, v) = exchange(&t, &w, &code, &f.verifier).await;
    assert_eq!(s, 200, "{v}");
    let hid = v["handover"].as_str().unwrap().to_string();
    let path = "/v1/signin/places/hidden";
    let body = |ws: &str, hidden: bool| json!({"handover": hid, "workspace": ws, "hidden": hidden});
    let hidden_of = |v: &Value| -> Vec<bool> {
        v["items"]
            .as_array()
            .unwrap()
            .iter()
            .map(|i| i["hidden"].as_bool().unwrap())
            .collect()
    };

    // another workspace of hers, from the dashboard she is signed in to
    let (s, v) = t.call(&w, "POST", path, Some(body(&w2.id, true))).await;
    assert_eq!((s, v), (200, json!({"id": w2.id, "hidden": true})));
    let (_, v) = places(&t, &w, &hid).await;
    assert_eq!(hidden_of(&v), vec![true, false], "Archive, Studio");

    // not with another workspace's token, a made-up hand-over, no token, or for a workspace she has no right on
    let (s, v) = t.call(&w2, "POST", path, Some(body(&w2.id, false))).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("handover_ended")));
    let (s, _) = t
        .call(
            &w,
            "POST",
            path,
            Some(json!({"handover": "sh_madeupmadeupmadeup", "workspace": w2.id, "hidden": false})),
        )
        .await;
    assert_eq!(s, 403);
    let r = http()
        .post(format!("{}{path}", t.base))
        .json(&body(&w2.id, false))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    let (s, _) = t.call(&w, "POST", path, Some(body(&w3.id, true))).await;
    assert_eq!(s, 404);
    let (s, _) = t
        .call(
            &w,
            "POST",
            path,
            Some(json!({"handover": hid, "workspace": w2.id})),
        )
        .await;
    assert_eq!(s, 422);
    let (_, v) = places(&t, &w, &hid).await;
    assert_eq!(hidden_of(&v), vec![true, false], "nothing changed");

    // her right on the dashboard's workspace ends: its hand-over sets nothing any more
    t.set_rights(&anna.id, &[&w2.id]).await;
    let (s, v) = t.call(&w, "POST", path, Some(body(&w2.id, false))).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("handover_ended")));
}
