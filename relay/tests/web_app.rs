//! The web app (ORCH-4140): sign-in at /app with the relay account, the browser session, the browser's key and
//! its proof on writes, re-key, step-up, the Web app switch per workspace and the workspace's own veto, reach =
//! rights AND switch (also for old browser links), the admin's browser sign-out, Reset, and the old-link cut.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use common::*;
use ed25519_dalek::{Signer, SigningKey};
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

fn cookie_of(r: &reqwest::Response, name: &str) -> Option<String> {
    r.headers()
        .get_all("set-cookie")
        .iter()
        .filter_map(|v| v.to_str().ok())
        .find(|v| v.starts_with(&format!("{name}=")))
        .map(|v| v.to_string())
}

fn pair(set_cookie: &str) -> String {
    set_cookie.split(';').next().unwrap().to_string()
}

fn location(r: &reqwest::Response) -> String {
    r.headers()["location"].to_str().unwrap().to_string()
}

fn query(url: &str, k: &str) -> Option<String> {
    url::Url::parse(url)
        .ok()?
        .query_pairs()
        .find(|(a, _)| a == k)
        .map(|(_, v)| v.into_owned())
}

fn rights(list: &[(&Ws, &str)]) -> Value {
    let mut m = serde_json::Map::new();
    for (w, a) in list {
        m.insert(w.id.clone(), json!(a));
    }
    Value::Object(m)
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

fn app_req(
    t: &T,
    method: reqwest::Method,
    path: &str,
    cookie: Option<&str>,
) -> reqwest::RequestBuilder {
    let mut r = http()
        .request(method, format!("{}{path}", t.base))
        .header("X-Orch-App", "1")
        .header("Origin", ORIGIN)
        .header("Sec-Fetch-Site", "same-origin")
        .header(
            "User-Agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36",
        );
    if let Some(c) = cookie {
        r = r.header("Cookie", c);
    }
    r
}

/// What the browser keeps while it signs in.
struct Started {
    flow_cookie: String,
    flow_path: String,
    state: String,
    verifier: String,
}

async fn app_start(t: &T) -> Started {
    let verifier = orch_relay::util::rand_token("", 32);
    let challenge = B64URL.encode(Sha256::digest(verifier.as_bytes()));
    let state = orch_relay::util::rand_token("", 16);
    let r = app_req(t, reqwest::Method::POST, "/app/signin/start", None)
        .json(
            &json!({"state": state, "code_challenge": challenge, "code_challenge_method": "S256"}),
        )
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let set = cookie_of(&r, "__Host-orch_app_flow").unwrap();
    assert!(
        set.contains("HttpOnly") && set.contains("Secure") && set.contains("Path=/"),
        "{set}"
    );
    let v: Value = r.json().await.unwrap();
    let url = v["url"].as_str().unwrap();
    assert!(url.starts_with(&format!("{ORIGIN}/signin/sf_")), "{url}");
    Started {
        flow_cookie: pair(&set),
        flow_path: url.trim_start_matches(ORIGIN).to_string(),
        state,
        verifier,
    }
}

/// The relay's own sign-in pages: name + password, then the code. Returns the one-time code.
async fn pages(t: &T, s: &Started, p: &Person) -> String {
    let r = http()
        .post(format!("{}{}/password", t.base, s.flow_path))
        .header("Origin", ORIGIN)
        .form(&[("name", p.name.as_str()), ("password", PW)])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 303);
    // each sign-in has its own binding cookie, orch_signin_f<hash of the flow> (ORCH-3785)
    let bind = pair(
        r.headers()
            .get_all("set-cookie")
            .iter()
            .filter_map(|v| v.to_str().ok())
            .find(|v| v.starts_with("orch_signin_f"))
            .unwrap(),
    );
    let page = http()
        .get(format!("{}{}", t.base, s.flow_path))
        .header("Cookie", &bind)
        .send()
        .await
        .unwrap();
    assert_eq!(page.status(), 200);
    let r = http()
        .post(format!("{}{}/code", t.base, s.flow_path))
        .header("Origin", ORIGIN)
        .header("Cookie", &bind)
        .form(&[("code", fresh_code(t, p).as_str())])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 303, "{}", r.text().await.unwrap());
    let to = location(&r);
    assert!(
        to.starts_with(&format!("{ORIGIN}/app/signin/back?code=sc_")),
        "{to}"
    );
    assert_eq!(query(&to, "state").unwrap(), s.state);
    query(&to, "code").unwrap()
}

async fn finish(
    t: &T,
    s: &Started,
    code: &str,
    verifier: &str,
    cookie: Option<&str>,
) -> reqwest::Response {
    app_req(t, reqwest::Method::POST, "/app/signin/finish", cookie)
        .json(&json!({"code": code, "state": s.state, "code_verifier": verifier}))
        .send()
        .await
        .unwrap()
}

/// A full sign-in: the session cookie (`__Host-orch_app=…`).
async fn sign_in(t: &T, p: &Person) -> String {
    let s = app_start(t).await;
    let code = pages(t, &s, p).await;
    let r = finish(t, &s, &code, &s.verifier, Some(&s.flow_cookie)).await;
    assert_eq!(r.status(), 200);
    let set = cookie_of(&r, "__Host-orch_app").unwrap();
    for part in ["HttpOnly", "Secure", "SameSite=Strict", "Path=/"] {
        assert!(set.contains(part), "{set}");
    }
    pair(&set)
}

/// ORCH-5033: the "new browser" push goes out on its own: a stalled connection to Apple never holds the sign-in answer.
#[tokio::test]
async fn the_sign_in_answer_does_not_wait_for_the_pushes() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = person(&t, "Ada", rights(&[(&a, "member")])).await;
    for tok in ["tok1", "tok2"] {
        let ph = t.pair_phone(&[&a]).await;
        t.app
            .db
            .lock()
            .unwrap()
            .execute(
                "UPDATE phones SET person_id=?1, apns_token=?2 WHERE id=?3",
                [&p.id, tok, &ph.0],
            )
            .unwrap();
    }
    let s = app_start(&t).await;
    let code = pages(&t, &s, &p).await;
    let stall = std::time::Duration::from_secs(8);
    *t.push.delay.lock().unwrap() = Some(stall);
    let t0 = std::time::Instant::now();
    let r = finish(&t, &s, &code, &s.verifier, Some(&s.flow_cookie)).await;
    assert_eq!(r.status(), 200);
    assert!(t0.elapsed() < stall, "waited {:?}", t0.elapsed());
    // both phones are told, neither waits for the other
    while t.push.sent.lock().unwrap().len() < 2 {
        assert!(t0.elapsed() < stall, "one phone waited for the other");
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
    }
}

async fn reach(t: &T, cookie: &str) -> (u16, Vec<String>) {
    let r = app_req(t, reqwest::Method::GET, "/app/me", Some(cookie))
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    let v: Value = r.json().await.unwrap_or(Value::Null);
    let names = v["workspaces"]
        .as_array()
        .map(|a| {
            a.iter()
                .map(|w| w["id"].as_str().unwrap().to_string())
                .collect()
        })
        .unwrap_or_default();
    (s, names)
}

async fn phone_ws(t: &T, cookie: &str) -> (u16, Vec<String>) {
    let r = app_req(
        t,
        reqwest::Method::GET,
        "/v1/phone/workspaces",
        Some(cookie),
    )
    .send()
    .await
    .unwrap();
    let s = r.status().as_u16();
    let v: Value = r.json().await.unwrap_or(Value::Null);
    let ids = v["items"]
        .as_array()
        .map(|a| {
            a.iter()
                .map(|w| w["id"].as_str().unwrap().to_string())
                .collect()
        })
        .unwrap_or_default();
    (s, ids)
}

async fn switch(t: &T, w: &Ws, on: bool) {
    let (s, v) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/web-app", w.id),
            Some(json!({"on": on})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["on"], on);
}

fn device_of(t: &T, person: &str) -> String {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT id FROM phones WHERE kind='web' AND person_id=?1",
            [person],
            |r| r.get(0),
        )
        .unwrap()
}

fn key_body(dev: &str, sk: &SigningKey) -> Value {
    let pk = B64URL.encode(sk.verifying_key().to_bytes());
    let t = now();
    let sig = sk.sign(format!("orch-web-key-v1\n{dev}\n{pk}\n{t}").as_bytes());
    json!({"public_key": pk, "t": t, "proof": B64URL.encode(sig.to_bytes())})
}

fn proof(sk: &SigningKey, method: &str, path: &str, body: &[u8]) -> String {
    let t = now();
    let text = orch_relay::webapp::proof_text(method, path, body, t);
    format!("{t}.{}", B64URL.encode(sk.sign(text.as_bytes()).to_bytes()))
}

fn sk() -> SigningKey {
    let mut seed = [0u8; 32];
    rand::RngCore::fill_bytes(&mut rand::thread_rng(), &mut seed);
    SigningKey::from_bytes(&seed)
}

// ---------- sign-in and reach ----------

#[tokio::test]
async fn sign_in_makes_a_web_device_and_reach_is_rights_and_switch_and_no_veto() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("Alpha").await,
        t.add_ws("Beta").await,
        t.add_ws("Gamma").await,
    );
    let p = person(&t, "Anna", rights(&[(&a, "member"), (&b, "owner")])).await;
    // Gamma has the switch on but Anna has no right on it
    switch(&t, &a, true).await;
    switch(&t, &c, true).await;
    let ck = sign_in(&t, &p).await;
    assert_eq!(reach(&t, &ck).await, (200, vec![a.id.clone()]));
    assert_eq!(phone_ws(&t, &ck).await, (200, vec![a.id.clone()]));
    // the device is tied to Anna from its first second, named after the browser
    let (kind, person, name): (String, String, String) = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT kind, person_id, name FROM phones WHERE kind='web'",
            [],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .unwrap();
    assert_eq!(
        (kind.as_str(), person.as_str(), name.as_str()),
        ("web", p.id.as_str(), "Chrome on Windows")
    );
    // the admin turns Beta on: it shows at once
    switch(&t, &b, true).await;
    let (_, mut got) = phone_ws(&t, &ck).await;
    got.sort();
    let mut want = vec![a.id.clone(), b.id.clone()];
    want.sort();
    assert_eq!(got, want);
    // Beta turns the web app off for itself: its off wins
    let (s, v) = t
        .call(&b, "PUT", "/v1/me/web-app", Some(json!({"off": true})))
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["workspace_off"], true);
    // ORCH-5464: the names relay-api.md gives the workspace; `on` stays the admin's switch
    assert_eq!(v["off_here"], true);
    assert_eq!(v["on"], true);
    assert_eq!(v["url"], "https://relay.test/app");
    assert_eq!(phone_ws(&t, &ck).await.1, vec![a.id.clone()]);
    // whoami tells the workspace about the switch and its own off
    let (_, me) = t.call(&b, "GET", "/v1/whoami", None).await;
    assert_eq!(me["web_app"]["on"], true);
    assert_eq!(me["web_app"]["workspace_off"], true);
    assert_eq!(me["web_app"]["off_here"], true);
    assert_eq!(me["web_app"]["url"], "https://relay.test/app");
    // the admin takes Anna's right on Alpha away: gone at once
    let (s, _) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{}", p.id),
            Some(json!({"workspaces": rights(&[(&b, "owner")])})),
        )
        .await;
    assert_eq!(s, 200);
    assert_eq!(phone_ws(&t, &ck).await, (200, vec![]));
    // Beta back on: there again; the stored list follows (the devices' fan-out reads it)
    let (_, v) = t
        .call(&b, "PUT", "/v1/me/web-app", Some(json!({"off": false})))
        .await;
    assert_eq!(
        (&v["off_here"], &v["workspace_off"]),
        (&json!(false), &json!(false))
    );
    assert_eq!(phone_ws(&t, &ck).await.1, vec![b.id.clone()]);
    let dev = device_of(&t, &p.id);
    let stored: String = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT workspaces FROM phones WHERE id=?1", [&dev], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(stored, format!("[\"{}\"]", b.id));
    // the admin page shows the switch and Anna's browser
    let (_, list) = t.admin_json("GET", "/admin/api/workspaces", None).await;
    let beta = list["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|w| w["id"] == b.id.as_str())
        .unwrap()
        .clone();
    assert_eq!(beta["web_app"]["on"], true);
    let (_, anna) = t
        .admin_json("GET", &format!("/admin/api/people/{}", p.id), None)
        .await;
    assert_eq!(anna["browsers"][0]["id"], dev.as_str());
    assert_eq!(anna["browsers"][0]["name"], "Chrome on Windows");
    // history lines: the switch, the veto, the sign-in
    let (_, h) = t.admin_json("GET", "/admin/api/history", None).await;
    let kinds: Vec<&str> = h["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["kind"].as_str().unwrap())
        .collect();
    for k in ["web_app", "web_app_workspace", "web_signin"] {
        assert!(kinds.contains(&k), "{kinds:?}");
    }
}

#[tokio::test]
async fn the_back_page_sets_no_cookie_and_finish_needs_the_same_browser_its_verifier_and_state() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = person(&t, "Bob", rights(&[(&a, "member")])).await;
    // the back page is the app page, sets no cookie and sends no referrer
    let r = http()
        .get(format!("{}/app/signin/back?code=sc_x&state=y", t.base))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert!(r.headers().get("set-cookie").is_none());
    assert_eq!(r.headers()["referrer-policy"], "no-referrer");
    assert_eq!(r.headers()["cache-control"], "no-store");
    // a code without the browser that started (no flow cookie): refused, and the code is spent
    let s = app_start(&t).await;
    let code = pages(&t, &s, &p).await;
    let r = finish(&t, &s, &code, &s.verifier, None).await;
    assert_eq!(r.status(), 400);
    assert!(cookie_of(&r, "__Host-orch_app").is_none());
    let r = finish(&t, &s, &code, &s.verifier, Some(&s.flow_cookie)).await;
    assert_eq!(r.status(), 400, "a spent code never works again");
    // a wrong verifier: refused
    let s = app_start(&t).await;
    let code = pages(&t, &s, &p).await;
    let r = finish(
        &t,
        &s,
        &code,
        &orch_relay::util::rand_token("", 32),
        Some(&s.flow_cookie),
    )
    .await;
    assert_eq!(r.status(), 400);
    // another browser's flow cookie: refused
    let s1 = app_start(&t).await;
    let s2 = app_start(&t).await;
    let code = pages(&t, &s1, &p).await;
    let r = finish(&t, &s1, &code, &s1.verifier, Some(&s2.flow_cookie)).await;
    assert_eq!(r.status(), 400);
    // no web device was made by any of these
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM phones WHERE kind='web'", [], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(n, 0);
    // a workspace's own sign-in code cannot be used here either
    let ck = sign_in(&t, &p).await;
    assert!(ck.starts_with("__Host-orch_app="));
}

/// The page a sign-in address shows, and its status.
async fn end_page(t: &T, path: &str) -> (u16, String) {
    let r = http()
        .get(format!("{}{path}", t.base))
        .send()
        .await
        .unwrap();
    (r.status().as_u16(), r.text().await.unwrap())
}

#[tokio::test]
async fn an_ended_web_app_sign_in_has_one_button_back_to_the_app() {
    let t = start().await;
    let w = t.add_ws("Studio").await;
    let anna = person(&t, "Anna", json!({ &w.id: "owner" })).await;
    let button = "<a class=\"btn primary lg\" href=\"/app\">Sign in again</a>";
    // finished, then the browser's Back
    let s = app_start(&t).await;
    pages(&t, &s, &anna).await;
    let (st, page) = end_page(&t, &s.flow_path).await;
    assert_eq!(st, 410);
    assert!(page.contains(button), "{page}");
    // left open for hours: the clean-up keeps the web app's sign-ins for a day
    let s = app_start(&t).await;
    let age = |secs: i64| {
        let c = t.app.db.lock().unwrap();
        c.execute(
            "UPDATE signin_flows SET created_at=?1, expires_at=?1+600",
            [now() - secs],
        )
        .unwrap();
        orch_relay::signin::purge(&c, now());
    };
    age(5 * 3600);
    let (st, page) = end_page(&t, &s.flow_path).await;
    assert_eq!(st, 410);
    assert!(page.contains("This sign-in has ended"));
    assert_eq!(page.matches("class=\"btn").count(), 1);
    assert!(
        page.contains(button) && !page.contains("workspace"),
        "{page}"
    );
    // the same when the form is sent
    let r = http()
        .post(format!("{}{}/password", t.base, s.flow_path))
        .header("Origin", ORIGIN)
        .form(&[("name", "Anna"), ("password", PW)])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 410);
    assert!(r.text().await.unwrap().contains(button));
    age(25 * 3600);
    let left: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM signin_flows", [], |r| r.get(0))
        .unwrap();
    assert_eq!(left, 0, "gone after a day");
    // a workspace's sign-in goes back to the workspace, not to the web app
    let (path, _) = ws_flow(&t, &w, "http://127.0.0.1:7777/signin/relay/back").await;
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE signin_flows SET expires_at=1", [])
        .unwrap();
    let (st, page) = end_page(&t, &path).await;
    assert_eq!(st, 410);
    assert!(page.contains("Go back to your workspace") && !page.contains("href=\"/app\""));
}

#[tokio::test]
async fn starts_from_one_address_are_limited() {
    let t = start().await;
    for _ in 0..orch_relay::webapp::STARTS_PER_ADDR {
        app_start(&t).await;
    }
    let r = app_req(&t, reqwest::Method::POST, "/app/signin/start", None)
        .json(&json!({"state": orch_relay::util::rand_token("", 16), "code_challenge": "a".repeat(43), "code_challenge_method": "S256"}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 429);
}

/// One start as the proxy hands it on, from this client address: the status and the flow's page.
async fn start_from(t: &T, addr: &str) -> (u16, String) {
    let r = app_req(t, reqwest::Method::POST, "/app/signin/start", None)
        .header("X-Forwarded-For", addr)
        .json(&json!({"state": orch_relay::util::rand_token("", 16), "code_challenge": "a".repeat(43), "code_challenge_method": "S256"}))
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    let v: Value = r.json().await.unwrap_or(Value::Null);
    let path = v["url"].as_str().unwrap_or("").trim_start_matches(ORIGIN);
    (s, path.to_string())
}

/// `n` app flows started a minute ago, 20 per site, as a flood leaves them.
fn flood(t: &T, n: i64) {
    let c = t.app.db.lock().unwrap();
    let at = now() - 60;
    let tx = c.unchecked_transaction().unwrap();
    for i in 0..n {
        c.execute(
            "INSERT INTO signin_flows(id,workspace,state,nonce,challenge,return_to,created_at,expires_at,site)
             VALUES(?1,'relay:app','s','n','c','r',?2,?3,?4)",
            rusqlite::params![orch_relay::util::rand_id("sf_", 24), at, at + 600, format!("198.51.100.{}", i / 20)],
        )
        .unwrap();
    }
    tx.commit().unwrap();
}

async fn page_status(t: &T, path: &str) -> u16 {
    let r = http().get(format!("{}{path}", t.base)).send().await;
    r.unwrap().status().as_u16()
}

/// ORCH-4844: a full list of sign-ins nobody opened never refuses the next person.
#[tokio::test]
async fn a_flood_of_starts_never_blocks_a_new_sign_in() {
    let t = start().await;
    let max = orch_relay::webapp::APP_FLOWS_OPEN;
    let mut first = String::new();
    for i in 0..max {
        let addr = format!("198.51.100.{}", 1 + i / orch_relay::webapp::STARTS_PER_ADDR);
        let (s, path) = start_from(&t, &addr).await;
        assert_eq!(s, 201, "start {i}");
        if i == 0 {
            first = path;
        }
    }
    let (s, path) = start_from(&t, "203.0.113.7").await;
    assert_eq!(s, 201);
    assert_eq!(page_status(&t, &path).await, 200);
    assert_ne!(page_status(&t, &first).await, 200, "the oldest one went");
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM signin_flows", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, max, "the table stays bounded");
}

/// ORCH-4844: a flood pushes out its own starts, never the older one of a person elsewhere; nor does an IPv6
/// network that starts from a new /64 each time.
#[tokio::test]
async fn a_flood_does_not_end_the_sign_in_of_a_person_at_work() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = person(&t, "Cleo", rights(&[(&a, "member")])).await;
    let max = orch_relay::webapp::APP_FLOWS_OPEN;
    let (_, waiting) = start_from(&t, "203.0.113.1").await;
    let typed = app_start(&t).await;
    let r = http()
        .post(format!("{}{}/password", t.base, typed.flow_path))
        .header("Origin", ORIGIN)
        .form(&[("name", p.name.as_str()), ("password", PW)])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 303);
    // both are the oldest on the relay
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE signin_flows SET created_at=created_at-300", [])
        .unwrap();
    flood(&t, max);
    for i in 0..60 {
        let (s, _) = start_from(&t, &format!("2001:db8:1:{i:x}::1")).await;
        assert_eq!(s, 201);
    }
    assert_eq!(page_status(&t, &waiting).await, 200);
    assert_eq!(page_status(&t, &typed.flow_path).await, 200);
    // the /48 counts as one network: a list full of its starts from other /64s drops those, nobody else's
    let own: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM signin_flows WHERE site='2001:db8:1::/48'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert!((20..60).contains(&own), "{own}");
}

/// ORCH-4844: one IPv6 host holds a whole /64, so the /64 is what counts.
#[tokio::test]
async fn two_ipv6_addresses_of_one_64_share_a_counter() {
    let t = start().await;
    for i in 0..orch_relay::webapp::STARTS_PER_ADDR {
        let (s, _) = start_from(&t, &format!("2001:db8:1:2::{i:x}")).await;
        assert_eq!(s, 201);
    }
    assert_eq!(start_from(&t, "2001:db8:1:2:ffff::1").await.0, 429);
    assert_eq!(start_from(&t, "2001:db8:1:3::1").await.0, 201);
}

#[tokio::test]
async fn the_cookie_counts_only_from_the_app_itself_and_never_on_the_admin_listener() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Cleo", rights(&[(&a, "member")])).await;
    let ck = sign_in(&t, &p).await;
    let get = |hdrs: Vec<(&'static str, &'static str)>| {
        let mut r = http()
            .get(format!("{}/v1/phone/workspaces", t.base))
            .header("Cookie", ck.clone());
        for (k, v) in hdrs {
            r = r.header(k, v);
        }
        r.send()
    };
    // no X-Orch-App header (a plain link, an image, a form from another site)
    assert_eq!(get(vec![]).await.unwrap().status(), 403);
    // another site
    assert_eq!(
        get(vec![("X-Orch-App", "1"), ("Sec-Fetch-Site", "cross-site")])
            .await
            .unwrap()
            .status(),
        403
    );
    assert_eq!(
        get(vec![("X-Orch-App", "1"), ("Origin", "https://evil.test")])
            .await
            .unwrap()
            .status(),
        403
    );
    assert_eq!(
        get(vec![("X-Orch-App", "1"), ("Sec-Fetch-Site", "same-origin")])
            .await
            .unwrap()
            .status(),
        200
    );
    // a forged internal header does nothing
    let r = http()
        .get(format!("{}/v1/phone/workspaces", t.base))
        .header(
            "x-orch-web-device",
            format!("{}.AAAA", device_of(&t, &p.id)),
        )
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    // the admin listener never reads it
    let r = http()
        .get(format!("{}/admin/api/workspaces", t.admin))
        .header("Cookie", &ck)
        .header("X-Orch-App", "1")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
}

// ---------- key, proof, step-up ----------

#[tokio::test]
async fn writes_need_the_browsers_key_and_a_proof_and_a_rekey_needs_a_fresh_code() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Dora", rights(&[(&a, "member")])).await;
    let ck = sign_in(&t, &p).await;
    let dev = device_of(&t, &p.id);
    let body = br#"{"speak":"auto"}"#.to_vec();
    let patch = |proof: Option<String>, body: Vec<u8>| {
        let mut r = app_req(&t, reqwest::Method::PATCH, "/v1/phone/settings", Some(&ck))
            .header("Content-Type", "application/json")
            .body(body);
        if let Some(p) = proof {
            r = r.header("X-Orch-Proof", p);
        }
        r.send()
    };
    // reads work without a key; a write says the browser has no key yet
    assert_eq!(phone_ws(&t, &ck).await.0, 200);
    let r = patch(None, body.clone()).await.unwrap();
    assert_eq!(r.status(), 403);
    assert_eq!(r.json::<Value>().await.unwrap()["error"], "key_needed");
    // the browser registers its key (proof of possession)
    let k1 = sk();
    let wrong = sk();
    let mut bad = key_body(&dev, &wrong);
    bad["public_key"] = key_body(&dev, &k1)["public_key"].clone();
    let r = app_req(&t, reqwest::Method::POST, "/app/key", Some(&ck))
        .json(&bad)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 422, "a proof by another key is refused");
    let r = app_req(&t, reqwest::Method::POST, "/app/key", Some(&ck))
        .json(&key_body(&dev, &k1))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200, "{}", r.text().await.unwrap());
    // a write without a proof, with a proof over another body, or by another key: refused
    for pr in [
        None,
        Some(proof(&k1, "PATCH", "/v1/phone/settings", b"{}")),
        Some(proof(&wrong, "PATCH", "/v1/phone/settings", &body)),
    ] {
        let r = patch(pr, body.clone()).await.unwrap();
        assert_eq!(r.status(), 403);
        assert_eq!(r.json::<Value>().await.unwrap()["error"], "proof_needed");
    }
    // the right proof passes
    let r = patch(
        Some(proof(&k1, "PATCH", "/v1/phone/settings", &body)),
        body.clone(),
    )
    .await
    .unwrap();
    assert_eq!(r.status(), 200, "{}", r.text().await.unwrap());
    // a new key once the sign-in's code is no longer fresh: a fresh code first
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE web_sessions SET stepup_at=?1", [now() - 3600])
        .unwrap();
    let k2 = sk();
    let r = app_req(&t, reqwest::Method::POST, "/app/key", Some(&ck))
        .json(&key_body(&dev, &k2))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 403);
    assert_eq!(r.json::<Value>().await.unwrap()["error"], "step_up_needed");
    let r = app_req(&t, reqwest::Method::POST, "/app/stepup", Some(&ck))
        .json(&json!({"code": "000000"}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 403);
    // typed the way authenticator apps show it: "123 456" (ORCH-4938)
    let c = fresh_code(&t, &p);
    let r = app_req(&t, reqwest::Method::POST, "/app/stepup", Some(&ck))
        .json(&json!({"code": format!("{} {}", &c[..3], &c[3..])}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let r = app_req(&t, reqwest::Method::POST, "/app/key", Some(&ck))
        .json(&key_body(&dev, &k2))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    // the old key is retired at once
    let r = patch(
        Some(proof(&k1, "PATCH", "/v1/phone/settings", &body)),
        body.clone(),
    )
    .await
    .unwrap();
    assert_eq!(r.status(), 403);
    let r = patch(
        Some(proof(&k2, "PATCH", "/v1/phone/settings", &body)),
        body.clone(),
    )
    .await
    .unwrap();
    assert_eq!(r.status(), 200);
}

#[tokio::test]
async fn an_always_answer_from_the_web_app_needs_a_fresh_code() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Emil", rights(&[(&a, "member")])).await;
    let ck = sign_in(&t, &p).await;
    let dev = device_of(&t, &p.id);
    {
        let c = t.app.db.lock().unwrap();
        c.execute("UPDATE web_sessions SET stepup_at=?1", [now() - 3600])
            .unwrap();
        let plain = json!({"question_id": "q1", "text": "Lunch?", "options": ["Yes", "No"]});
        let perm = json!({"question_id": "q2", "text": "May it run tests?", "options": ["Allow once", "Always", "No"]});
        let scoped = json!({"question_id": "q3", "text": "Run it?", "options": ["Yes", "No"], "scope": "ticket"});
        let check = |q: &Value, a: &str| {
            orch_relay::webapp::check_step_up_v1(&c, &dev, q, a, &Value::Null).is_ok()
        };
        let swipe = |v: &str| {
            orch_relay::webapp::check_step_up_v1(
                &c,
                &dev,
                &plain,
                "Use it",
                &json!({"verdict": v, "digest": "d"}),
            )
            .is_ok()
        };
        assert!(!swipe("ok"), "an approving swipe needs it");
        assert!(swipe("no") && swipe("talk"));
        assert!(!check(&plain, "Yes, and merge it"), "a risky word anywhere");
        assert!(
            !check(&perm, "no, allow it"),
            "only an exact refusal counts"
        );
        let review = json!({"question_id": "review-1", "text": "Check it", "options": ["accept", "changes"], "review": {}});
        assert!(!check(&review, "accept"));
        assert!(check(&review, "changes"));
        assert!(!check(&plain, "Always"));
        assert!(!check(&plain, "Merge"));
        assert!(check(&plain, "Yes"));
        assert!(
            !check(&perm, "Allow once"),
            "an approval of a permission needs it too"
        );
        assert!(check(&perm, "No"));
        assert!(!check(&scoped, "Yes"));
        assert!(check(&scoped, "No"));
        c.execute("UPDATE web_sessions SET stepup_at=?1", [now()])
            .unwrap();
        assert!(check(&perm, "Always"));
    }
    let _ = ck;
}

/// ORCH-5154: a right code at "Type a fresh code" starts the count of wrong codes again, as a right code at the
/// sign-in does. Before, typos spread over a quarter hour locked the person out with right codes in between.
#[tokio::test]
async fn a_right_fresh_code_starts_the_count_of_wrong_codes_again() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = person(&t, "Rosa", rights(&[(&a, "owner")])).await;
    let ck = sign_in(&t, &p).await;
    let step_up = |code: String| {
        let r = app_req(&t, reqwest::Method::POST, "/app/stepup", Some(&ck));
        async move {
            r.json(&json!({"code": code}))
                .send()
                .await
                .unwrap()
                .status()
                .as_u16()
        }
    };
    for _ in 0..4 {
        assert_eq!(step_up("000000".into()).await, 403);
    }
    assert_eq!(step_up(fresh_code(&t, &p)).await, 200);
    // one more typo is the first of a new count, not the fifth of the old one
    assert_eq!(step_up("000000".into()).await, 403);
    assert_eq!(
        step_up(fresh_code(&t, &p)).await,
        200,
        "a right code after one typo is taken"
    );
    // five wrong codes in a row still mean a wait, also for the right code
    for _ in 0..5 {
        assert_eq!(step_up("000000".into()).await, 403);
    }
    assert_eq!(step_up(fresh_code(&t, &p)).await, 429);
}

// ---------- sign-out, Reset ----------

#[tokio::test]
async fn sign_out_by_the_browser_the_admin_or_a_reset_ends_the_session_at_once() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Finn", rights(&[(&a, "member")])).await;
    // the browser signs itself out
    let ck = sign_in(&t, &p).await;
    let r = app_req(&t, reqwest::Method::POST, "/app/signout", Some(&ck))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert!(cookie_of(&r, "__Host-orch_app")
        .unwrap()
        .contains("Max-Age=0"));
    assert_eq!(phone_ws(&t, &ck).await.0, 401);
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM phones WHERE kind='web'", [], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(n, 0);
    // the admin signs a browser out on People
    let ck = sign_in(&t, &p).await;
    let dev = device_of(&t, &p.id);
    let (s, _) = t
        .admin_json("POST", &format!("/admin/api/browsers/{dev}/signout"), None)
        .await;
    assert_eq!(s, 204);
    assert_eq!(phone_ws(&t, &ck).await.0, 401);
    let (s, _) = t
        .admin_json("POST", &format!("/admin/api/browsers/{dev}/signout"), None)
        .await;
    assert_eq!(s, 404);
    // an admin Reset of the person ends every browser of theirs
    let ck = sign_in(&t, &p).await;
    let (s, _) = t
        .admin_json("POST", &format!("/admin/api/people/{}/reset", p.id), None)
        .await;
    assert_eq!(s, 200);
    assert_eq!(phone_ws(&t, &ck).await.0, 401);
    let (_, h) = t.admin_json("GET", "/admin/api/history", None).await;
    assert!(h["items"]
        .as_array()
        .unwrap()
        .iter()
        .any(|i| i["kind"] == "web_signout"));
}

/// ORCH-5034: every way a browser is signed out wakes a workspace waiting on its inbox at once.
#[tokio::test]
async fn signing_a_browser_out_wakes_the_waiting_inbox() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Finn", rights(&[(&a, "member")])).await;
    let mut late = vec![];
    for step in [
        "signs out",
        "signs out everywhere",
        "is signed out by the admin",
        "has browsers turned off",
        "is reset by the admin",
    ] {
        let ck = sign_in(&t, &p).await;
        let dev = device_of(&t, &p.id);
        t.app
            .db
            .lock()
            .unwrap()
            .execute("DELETE FROM messages WHERE type='refresh-hint'", [])
            .unwrap();
        let req = t
            .http
            .get(format!("{}/v1/inbox?wait=6", t.base))
            .header("X-Orch-Workspace", &a.id)
            .header("Authorization", format!("Bearer {}", a.token));
        let t0 = std::time::Instant::now();
        let poll = tokio::spawn(async move {
            let v: Value = req.send().await.unwrap().json().await.unwrap();
            (t0.elapsed().as_secs_f64(), v)
        });
        tokio::time::sleep(std::time::Duration::from_millis(400)).await;
        let status = match step {
            "signs out" | "signs out everywhere" => {
                let path = if step == "signs out" {
                    "/app/signout"
                } else {
                    "/app/signout-all"
                };
                app_req(&t, reqwest::Method::POST, path, Some(&ck))
                    .send()
                    .await
                    .unwrap()
                    .status()
                    .as_u16()
            }
            "is signed out by the admin" => {
                let path = format!("/admin/api/browsers/{dev}/signout");
                t.admin_json("POST", &path, None).await.0
            }
            "is reset by the admin" => {
                let path = format!("/admin/api/people/{}/reset", p.id);
                t.admin_json("POST", &path, None).await.0
            }
            _ => {
                let path = format!("/admin/api/people/{}", p.id);
                t.admin_json("PATCH", &path, Some(json!({"devices": false})))
                    .await
                    .0
            }
        };
        assert!((200..300).contains(&status), "{step}: {status}");
        let (secs, v) = poll.await.unwrap();
        assert!(
            v["items"].to_string().contains("refresh-hint"),
            "a browser {step}: the workspace is told to refresh: {v}"
        );
        if secs > 3.0 {
            late.push(format!("{step}: after {secs:.1} s"));
        }
        if step == "has browsers turned off" {
            let path = format!("/admin/api/people/{}", p.id);
            t.admin_json("PATCH", &path, Some(json!({"devices": true})))
                .await;
        }
    }
    assert!(late.is_empty(), "the inbox was not woken: {late:?}");
}

/// ORCH-4141: "This is a shared computer" in Settings. On: the cookie ends with the browser and the session with the
/// shared limit; a sign-in older than that limit is refused (sign in again instead). Off: the long cookie again.
#[tokio::test]
async fn the_shared_computer_switch_changes_the_cookie_and_refuses_an_old_sign_in() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Gina", rights(&[(&a, "member")])).await;
    let ck = sign_in(&t, &p).await;
    let shared = |t: &T| -> i64 {
        t.app
            .db
            .lock()
            .unwrap()
            .query_row("SELECT shared FROM web_sessions", [], |r| r.get(0))
            .unwrap()
    };
    // no session: refused
    let r = app_req(&t, reqwest::Method::POST, "/app/shared", None)
        .json(&json!({"on": true}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    // not a yes or no
    let r = app_req(&t, reqwest::Method::POST, "/app/shared", Some(&ck))
        .json(&json!({"on": "yes"}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 422);
    // on: a cookie that ends with the browser
    let r = app_req(&t, reqwest::Method::POST, "/app/shared", Some(&ck))
        .json(&json!({"on": true}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let set = cookie_of(&r, "__Host-orch_app").unwrap();
    assert!(
        !set.contains("Max-Age") && !set.contains("Expires"),
        "{set}"
    );
    assert_eq!(pair(&set), ck, "the same session, only its cookie changes");
    assert_eq!(shared(&t), 1);
    assert_eq!(phone_ws(&t, &ck).await.0, 200);
    // off makes the session last long again: only with a fresh code (the next person at a shared computer has none)
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE web_sessions SET stepup_at=NULL", [])
        .unwrap();
    let r = app_req(&t, reqwest::Method::POST, "/app/shared", Some(&ck))
        .json(&json!({"on": false}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 403);
    assert_eq!(r.json::<Value>().await.unwrap()["error"], "step_up_needed");
    assert_eq!(shared(&t), 1);
    let code = fresh_code(&t, &p);
    let r = app_req(&t, reqwest::Method::POST, "/app/stepup", Some(&ck))
        .json(&json!({ "code": code }))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let r = app_req(&t, reqwest::Method::POST, "/app/shared", Some(&ck))
        .json(&json!({"on": false}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert!(cookie_of(&r, "__Host-orch_app")
        .unwrap()
        .contains("Max-Age="));
    assert_eq!(shared(&t), 0);
    // a sign-in older than the shared limit cannot become shared (it would end at once)
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE web_sessions SET created_at=created_at-?1",
            [orch_relay::webapp::SHARED_MAX],
        )
        .unwrap();
    let r = app_req(&t, reqwest::Method::POST, "/app/shared", Some(&ck))
        .json(&json!({"on": true}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 409);
    assert_eq!(shared(&t), 0);
    assert_eq!(phone_ws(&t, &ck).await.0, 200, "still signed in");
    let (_, h) = t.admin_json("GET", "/admin/api/history", None).await;
    assert_eq!(
        h["items"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|i| i["kind"] == "web_shared")
            .count(),
        2
    );
}

// ---------- old browser links ----------

/// An old browser link (ORCH-1197), as the relay has them from before: (id, token).
fn old_link(t: &T, ws: &[&Ws]) -> (String, String) {
    let id = orch_relay::util::rand_id("ph_", 10);
    let tok = orch_relay::util::rand_token("orn_", 32);
    let list = serde_json::to_string(&ws.iter().map(|w| w.id.clone()).collect::<Vec<_>>()).unwrap();
    let c = t.app.db.lock().unwrap();
    c.execute(
        "INSERT INTO phones(id,name,workspaces,grant_ws,token_hash,created_at,paired_at,kind) VALUES(?1,'Max laptop',?2,?2,?3,?4,?4,'browser')",
        rusqlite::params![id, list, orch_relay::util::token_hash(&tok), now()],
    )
    .unwrap();
    (id, tok)
}

async fn old_ws(t: &T, id: &str, tok: &str) -> (u16, Vec<String>) {
    let r = http()
        .get(format!("{}/v1/phone/workspaces", t.base))
        .header("X-Orch-Phone", id)
        .header("Authorization", format!("Bearer {tok}"))
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    let v: Value = r.json().await.unwrap_or(Value::Null);
    let ids = v["items"]
        .as_array()
        .map(|a| {
            a.iter()
                .map(|w| w["id"].as_str().unwrap().to_string())
                .collect()
        })
        .unwrap_or_default();
    (s, ids)
}

#[tokio::test]
async fn old_browser_links_obey_the_switch_and_rights_and_stop_by_the_admins_button() {
    let t = start().await;
    let (a, b) = (t.add_ws("Alpha").await, t.add_ws("Beta").await);
    let (id, tok) = old_link(&t, &[&a, &b]);
    // the switch is off everywhere: it reaches nothing
    assert_eq!(old_ws(&t, &id, &tok).await, (200, vec![]));
    switch(&t, &a, true).await;
    switch(&t, &b, true).await;
    let (_, mut got) = old_ws(&t, &id, &tok).await;
    got.sort();
    let mut want = vec![a.id.clone(), b.id.clone()];
    want.sort();
    assert_eq!(got, want);
    // tied to a person: only what the person has a right on
    let p = person(&t, "Gina", rights(&[(&a, "member")])).await;
    let (s, v) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/phones/{id}/person"),
            Some(json!({"person": p.id})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(old_ws(&t, &id, &tok).await.1, vec![a.id.clone()]);
    // the admin page knows how many there are and when they stop (7 days from now)
    let (_, ol) = t
        .admin_json("GET", "/admin/api/old-browser-links", None)
        .await;
    assert_eq!(ol["count"], 1);
    assert_eq!(ol["ended"], false);
    // no new browser links: New phone code refuses the browser kind, and an unused one cannot be paired
    let (s, _) = t
        .phone_code(&[&a.id], json!({"name": "X", "kind": "browser"}))
        .await;
    assert_eq!(s, 422);
    // Stop all old browser links now
    let (s, v) = t
        .admin_json("POST", "/admin/api/old-browser-links/stop", None)
        .await;
    assert_eq!(s, 200);
    assert_eq!(v["stopped"], 1);
    assert_eq!(old_ws(&t, &id, &tok).await.0, 401);
    let (_, ol) = t
        .admin_json("GET", "/admin/api/old-browser-links", None)
        .await;
    assert_eq!(
        (ol["count"].as_i64(), ol["ended"].as_bool()),
        (Some(0), Some(true))
    );
}

/// ORCH-5154: the history line of the cut counts one link as one ("1 old browser link stopped").
#[tokio::test]
async fn the_history_line_of_one_stopped_old_browser_link_is_singular() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    old_link(&t, &[&a]);
    let (s, v) = t
        .admin_json("POST", "/admin/api/old-browser-links/stop", None)
        .await;
    assert_eq!((s, v["stopped"].as_i64()), (200, Some(1)));
    let line = |t: &T| {
        let c = t.app.db.lock().unwrap();
        c.query_row(
            "SELECT what FROM relay_history WHERE kind='old_links' ORDER BY seq DESC LIMIT 1",
            [],
            |r| r.get::<_, String>(0),
        )
        .unwrap()
    };
    assert_eq!(line(&t), "1 old browser link stopped");
    old_link(&t, &[&a]);
    old_link(&t, &[&a]);
    t.admin_json("POST", "/admin/api/old-browser-links/stop", None)
        .await;
    assert_eq!(line(&t), "2 old browser links stopped");
}

#[tokio::test]
async fn old_browser_links_stop_by_themselves_after_the_grace_time() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let (id, tok) = old_link(&t, &[&a]);
    assert_eq!(old_ws(&t, &id, &tok).await.1, vec![a.id.clone()]);
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE settings SET v=?1 WHERE k='old_browser_links_end'",
            [(now() - 1).to_string().into_bytes()],
        )
        .unwrap();
    assert_eq!(old_ws(&t, &id, &tok).await.0, 410);
    orch_relay::webapp::sweep(&t.app.db.lock().unwrap(), &t.app.key);
    assert_eq!(old_ws(&t, &id, &tok).await.0, 401);
}

/// The stored list of a device, as feed and fan-out read it.
fn stored_ws(t: &T, id: &str) -> Vec<String> {
    let c = t.app.db.lock().unwrap();
    let s: String = c
        .query_row("SELECT workspaces FROM phones WHERE id=?1", [id], |r| {
            r.get(0)
        })
        .unwrap();
    serde_json::from_str(&s).unwrap()
}

#[tokio::test]
async fn a_relay_start_brings_an_old_browser_links_stored_list_in_line_with_the_switch() {
    // ORCH-4262: after an update the stored list was still the admin's full list until the first switch change.
    let t = start().await;
    let (a, b) = (t.add_ws("Alpha").await, t.add_ws("Beta").await);
    let (id, _tok) = old_link(&t, &[&a, &b]);
    // Alpha's switch is on in the database, Beta's is off; nothing has run sync yet
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE workspaces SET web_app=1 WHERE id=?1", [&a.id])
        .unwrap();
    assert_eq!(stored_ws(&t, &id).len(), 2);
    let version = || orch_relay::store::version(&t.app.db.lock().unwrap());
    let v0 = version();
    // the relay starts again on the same data folder: the list is cut and the workspaces are told (version bump)
    let again = orch_relay::state::App::new(t.app.cfg.clone(), [7u8; 32], t.push.clone()).unwrap();
    drop(again);
    assert_eq!(stored_ws(&t, &id), vec![a.id.clone()]);
    let v1 = version();
    assert!(v1 > v0);
    // a start with nothing to change leaves it as it is and tells nobody
    let again = orch_relay::state::App::new(t.app.cfg.clone(), [7u8; 32], t.push.clone()).unwrap();
    drop(again);
    assert_eq!(stored_ws(&t, &id), vec![a.id.clone()]);
    assert_eq!(version(), v1);
}

#[tokio::test]
async fn an_unused_browser_invitation_can_no_longer_be_paired() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let code = orch_relay::util::rand_token("pc_", 16);
    {
        let c = t.app.db.lock().unwrap();
        c.execute(
            "INSERT INTO phones(id,name,workspaces,created_at,kind) VALUES('ph_aaaaaaaaaa','X',?1,?2,'browser')",
            rusqlite::params![format!("[\"{}\"]", a.id), now()],
        )
        .unwrap();
        c.execute(
            "INSERT INTO pair_codes(hash,phone_id,expires_at) VALUES(?1,'ph_aaaaaaaaaa',?2)",
            rusqlite::params![orch_relay::util::token_hash(&code), now() + 3600],
        )
        .unwrap();
    }
    let r = http()
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&json!({"code": code}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 410);
}

// ---------- notifications, the outbox (ORCH-4142) ----------

/// A browser's Web Push keys: its P-256 private key (to read what the relay sends) and the address it gives.
fn browser_push(endpoint: &str) -> (p256::SecretKey, [u8; 16], Value) {
    use p256::elliptic_curve::sec1::ToEncodedPoint;
    let ua = p256::SecretKey::random(&mut rand::rngs::OsRng);
    let mut auth = [0u8; 16];
    rand::RngCore::fill_bytes(&mut rand::thread_rng(), &mut auth);
    let pubkey = ua.public_key().to_encoded_point(false);
    let sub = json!({"endpoint": endpoint, "keys": {"p256dh": B64URL.encode(pubkey.as_bytes()),
        "auth": B64URL.encode(auth)}});
    (ua, auth, sub)
}

/// RFC 8291 from the browser's side: the relay's one-time key and the salt come in the body's header.
fn browser_reads(ua: &p256::SecretKey, auth: &[u8; 16], body: &[u8]) -> Value {
    use aes_gcm::aead::{Aead, KeyInit};
    use hmac::{Hmac, Mac};
    use p256::elliptic_curve::sec1::ToEncodedPoint;
    let h = |k: &[u8], parts: &[&[u8]]| -> [u8; 32] {
        let mut m = <Hmac<Sha256> as Mac>::new_from_slice(k).unwrap();
        for p in parts {
            m.update(p);
        }
        m.finalize().into_bytes().into()
    };
    let (salt, rest) = body.split_at(16);
    assert_eq!(&rest[..4], &4096u32.to_be_bytes());
    assert_eq!(rest[4], 65);
    let as_pub = &rest[5..70];
    let ct = &rest[70..];
    let ua_pub = ua.public_key().to_encoded_point(false);
    let peer = p256::PublicKey::from_sec1_bytes(as_pub).unwrap();
    let shared = p256::ecdh::diffie_hellman(ua.to_nonzero_scalar(), peer.as_affine());
    let prk_key = h(auth, &[shared.raw_secret_bytes().as_slice()]);
    let ikm = h(
        &prk_key,
        &[b"WebPush: info\0", ua_pub.as_bytes(), as_pub, &[1]],
    );
    let prk = h(salt, &[&ikm]);
    let cek = h(&prk, &[b"Content-Encoding: aes128gcm\0", &[1]]);
    let nonce = h(&prk, &[b"Content-Encoding: nonce\0", &[1]]);
    let mut plain = aes_gcm::Aes128Gcm::new_from_slice(&cek[..16])
        .unwrap()
        .decrypt(aes_gcm::Nonce::from_slice(&nonce[..12]), ct)
        .unwrap();
    assert_eq!(plain.pop(), Some(2), "one record, the last");
    serde_json::from_slice(&plain).unwrap()
}

async fn signed_in_with_key(t: &T, p: &Person) -> (String, String, SigningKey) {
    let ck = sign_in(t, p).await;
    let dev = device_of(t, &p.id);
    let k = sk();
    let r = app_req(t, reqwest::Method::POST, "/app/key", Some(&ck))
        .json(&key_body(&dev, &k))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200, "{}", r.text().await.unwrap());
    (ck, dev, k)
}

async fn web_write(
    t: &T,
    ck: &str,
    k: &SigningKey,
    method: reqwest::Method,
    path: &str,
    body: &[u8],
) -> reqwest::Response {
    let pr = proof(k, method.as_str(), path, body);
    app_req(t, method, path, Some(ck))
        .header("Content-Type", "application/json")
        .header("X-Orch-Proof", pr)
        .body(body.to_vec())
        .send()
        .await
        .unwrap()
}

#[tokio::test]
async fn a_new_question_rings_the_browser_with_an_encrypted_push_only_at_a_known_push_service() {
    let t = start().await;
    let fake = std::sync::Arc::new(orch_relay::webpush::FakeSend::default());
    *t.app.web_send.lock().unwrap() = fake.clone();
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Erik", rights(&[(&a, "member")])).await;
    let (ck, dev, k) = signed_in_with_key(&t, &p).await;
    // the relay's push key comes with /app/me; nothing is on yet
    let me: Value = app_req(&t, reqwest::Method::GET, "/app/me", Some(&ck))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(
        me["push_key"],
        orch_relay::webpush::vapid_public(&t.app.key)
    );
    assert_eq!(me["push_on"], false);
    // an address that is not a known push service is refused (no SSRF through the relay)
    let (_, _, evil) = browser_push("https://169.254.169.254/latest/meta-data");
    let body = serde_json::to_vec(&json!({"webpush": evil})).unwrap();
    let r = web_write(&t, &ck, &k, reqwest::Method::POST, "/v1/phone/push", &body).await;
    assert_eq!(r.status(), 422);
    // without the browser's proof nothing is stored
    let (ua, auth, sub) = browser_push("https://fcm.googleapis.com/fcm/send/abc:def");
    let body = serde_json::to_vec(&json!({"webpush": sub})).unwrap();
    let r = app_req(&t, reqwest::Method::POST, "/v1/phone/push", Some(&ck))
        .header("Content-Type", "application/json")
        .body(body.clone())
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 403);
    let r = web_write(&t, &ck, &k, reqwest::Method::POST, "/v1/phone/push", &body).await;
    assert_eq!(r.status(), 204, "{}", r.text().await.unwrap());
    // kept sealed, never as the plain address
    let stored: String = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT web_push FROM phones WHERE id=?1", [&dev], |r| {
            r.get(0)
        })
        .unwrap();
    assert!(!stored.contains("googleapis"), "{stored}");
    // the workspace asks something: the browser gets one push, encrypted for it
    let m = json!({"schema": "orch.msg/1", "id": common::mid(), "from": a.id, "to": "phones", "type": "question",
        "ticket": "t_7k3f9q", "key": "AL-7", "created_at": "2026-11-04T10:00:00Z",
        "body": {"question_id": "q1", "text": "Which price list should I use?", "options": ["A", "B"], "recommended": null}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    let sent = fake.sent.lock().unwrap().clone();
    assert_eq!(sent.len(), 1);
    let (to, headers, body) = &sent[0];
    assert_eq!(to, "https://fcm.googleapis.com/fcm/send/abc:def");
    let hv = |k: &str| {
        headers
            .iter()
            .find(|(n, _)| *n == k)
            .map(|x| x.1.clone())
            .unwrap()
    };
    assert_eq!(hv("content-encoding"), "aes128gcm");
    assert_eq!(hv("urgency"), "high");
    assert!(hv("authorization").starts_with("vapid t="));
    assert!(!String::from_utf8_lossy(body).contains("price list"));
    let got = browser_reads(&ua, &auth, body);
    assert_eq!(got["title"], "Alpha");
    assert_eq!(got["body"], "AL-7 · Which price list should I use?");
    assert_eq!(got["message_id"], v["id"]);
    assert_eq!(got["workspace"], a.id);
    assert_eq!(got["ticket"], "t_7k3f9q");
    // /app/me says it is on; the push service says the address is gone: the relay forgets it
    let me: Value = app_req(&t, reqwest::Method::GET, "/app/me", Some(&ck))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(me["push_on"], true);
    // a session that ran out (unused for longer than the idle time): nothing goes to that browser
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE web_sessions SET last_used=?2 WHERE device=?1",
            rusqlite::params![dev, now() - orch_relay::webapp::SESSION_IDLE - 10],
        )
        .unwrap();
    let m = json!({"schema": "orch.msg/1", "id": common::mid(), "from": a.id, "to": "phones", "type": "question",
        "ticket": "t_7k3f9q", "created_at": "2026-11-04T10:00:00Z",
        "body": {"question_id": "q3", "text": "Hello?", "options": ["A", "B"], "recommended": null}});
    assert_eq!(t.call(&a, "POST", "/v1/messages", Some(m)).await.0, 201);
    assert_eq!(
        fake.sent.lock().unwrap().len(),
        1,
        "no push to a browser whose session ran out"
    );
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE web_sessions SET last_used=?2 WHERE device=?1",
            rusqlite::params![dev, now()],
        )
        .unwrap();
    *fake.status.lock().unwrap() = 410;
    let m = json!({"schema": "orch.msg/1", "id": common::mid(), "from": a.id, "to": "phones", "type": "question",
        "ticket": "t_7k3f9q", "created_at": "2026-11-04T10:00:00Z",
        "body": {"question_id": "q2", "text": "Again?", "options": ["A", "B"], "recommended": null}});
    assert_eq!(t.call(&a, "POST", "/v1/messages", Some(m)).await.0, 201);
    let gone: Option<String> = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT web_push FROM phones WHERE id=?1", [&dev], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(gone, None);
}

#[tokio::test]
async fn notifications_off_sign_out_and_a_shared_computer_leave_no_address_on_the_relay() {
    let t = start().await;
    let fake = std::sync::Arc::new(orch_relay::webpush::FakeSend::default());
    *t.app.web_send.lock().unwrap() = fake.clone();
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Fay", rights(&[(&a, "member")])).await;
    let (ck, dev, k) = signed_in_with_key(&t, &p).await;
    let on = |ck: String, k: SigningKey| {
        let t = &t;
        async move {
            let (_, _, sub) = browser_push("https://web.push.apple.com/QGx");
            let body = serde_json::to_vec(&json!({"webpush": sub})).unwrap();
            web_write(t, &ck, &k, reqwest::Method::POST, "/v1/phone/push", &body)
                .await
                .status()
                .as_u16()
        }
    };
    let addr = |dev: &str| -> Option<String> {
        t.app
            .db
            .lock()
            .unwrap()
            .query_row("SELECT web_push FROM phones WHERE id=?1", [dev], |r| {
                r.get(0)
            })
            .ok()
            .flatten()
    };
    // turned off by the person
    assert_eq!(on(ck.clone(), k.clone()).await, 204);
    assert!(addr(&dev).is_some());
    let r = web_write(&t, &ck, &k, reqwest::Method::DELETE, "/v1/phone/push", b"").await;
    assert_eq!(r.status(), 204);
    assert!(addr(&dev).is_none());
    // the shared-computer mark takes it away, and a shared computer cannot turn it on
    assert_eq!(on(ck.clone(), k.clone()).await, 204);
    let r = app_req(&t, reqwest::Method::POST, "/app/shared", Some(&ck))
        .json(&json!({"on": true}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let ck2 = format!(
        "__Host-orch_app={}",
        cookie_of(&r, "__Host-orch_app")
            .unwrap()
            .split(';')
            .next()
            .unwrap()
            .trim_start_matches("__Host-orch_app=")
    );
    assert!(addr(&dev).is_none());
    assert_eq!(on(ck2.clone(), k.clone()).await, 409);
    // sign-out: the device and its address are gone, so nothing more rings
    let r = app_req(&t, reqwest::Method::POST, "/app/signout", Some(&ck2))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert!(addr(&dev).is_none());
    let m = json!({"schema": "orch.msg/1", "id": common::mid(), "from": a.id, "to": "phones", "type": "question",
        "ticket": "t_7k3f9q", "created_at": "2026-11-04T10:00:00Z",
        "body": {"question_id": "q1", "text": "Anyone?", "options": ["A", "B"], "recommended": null}});
    assert_eq!(t.call(&a, "POST", "/v1/messages", Some(m)).await.0, 201);
    assert!(fake.sent.lock().unwrap().is_empty());
}

#[tokio::test]
async fn a_text_written_offline_goes_out_later_once_and_never_after_a_day() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Gus", rights(&[(&a, "member")])).await;
    let (ck, _, k) = signed_in_with_key(&t, &p).await;
    // the proof was made when the text was written, `ago` seconds before it is sent
    let send = |body: Vec<u8>, ago: i64, queued: bool| {
        let t = &t;
        let ck = ck.clone();
        let k = k.clone();
        async move {
            let at = now() - ago;
            let text = orch_relay::webapp::proof_text("POST", "/v1/phone/send", &body, at);
            let pr = format!("{at}.{}", B64URL.encode(k.sign(text.as_bytes()).to_bytes()));
            let mut r = app_req(t, reqwest::Method::POST, "/v1/phone/send", Some(&ck))
                .header("Content-Type", "application/json")
                .header("X-Orch-Proof", pr);
            if queued {
                r = r.header("X-Orch-Queued", "1");
            }
            let r = r.body(body).send().await.unwrap();
            let s = r.status().as_u16();
            (s, r.json::<Value>().await.unwrap_or(Value::Null))
        }
    };
    let cid = "7d3f8a52-6c1e-4f4b-9a0e-2b5c8d1e3f40";
    let body =
        serde_json::to_vec(&json!({"to": a.id, "client_id": cid, "text": "Written on the train"}))
            .unwrap();
    // two hours old: a normal write is refused, a queued one goes out
    assert_eq!(send(body.clone(), 7200, false).await.0, 403);
    let (s, v) = send(body.clone(), 7200, true).await;
    assert_eq!(s, 201, "{v}");
    // the same queued text again (a retry, or someone replaying it): the relay keeps one
    let (s, v2) = send(body.clone(), 7200, true).await;
    assert_eq!(
        (s, v2["duplicate"].clone(), v2["id"].clone()),
        (200, json!(true), v["id"].clone())
    );
    let texts: Vec<Value> = t
        .inbox(&a)
        .await
        .into_iter()
        .filter(|m| m["body"]["text"] == "Written on the train")
        .collect();
    assert_eq!(texts.len(), 1);
    // more than a day: refused with its own words, so the browser can say "write it again"
    let late = serde_json::to_vec(&json!({"to": a.id, "client_id": "0e1f2a3b-4c5d-4e6f-8a9b-0c1d2e3f4a5b", "text": "Too late"})).unwrap();
    let (s, v) = send(late, 25 * 3600, true).await;
    assert_eq!((s, v["error"].clone()), (403, json!("queued_too_old")));
    // only a text with its client id may wait, and only the send route
    let no_cid = serde_json::to_vec(&json!({"to": a.id, "text": "No id"})).unwrap();
    assert_eq!(send(no_cid, 7200, true).await.0, 403);
    let pr = {
        let at = now() - 7200;
        let text = orch_relay::webapp::proof_text("PATCH", "/v1/phone/settings", b"{}", at);
        format!("{at}.{}", B64URL.encode(k.sign(text.as_bytes()).to_bytes()))
    };
    let r = app_req(&t, reqwest::Method::PATCH, "/v1/phone/settings", Some(&ck))
        .header("Content-Type", "application/json")
        .header("X-Orch-Proof", pr)
        .header("X-Orch-Queued", "1")
        .body("{}")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 403);
}

#[tokio::test]
async fn the_installed_app_has_its_manifest_worker_and_icons() {
    let t = start().await;
    let get = |p: &str| http().get(format!("{}{p}", t.base)).send();
    let r = get("/app/manifest.webmanifest").await.unwrap();
    assert_eq!(r.status(), 200);
    let m: Value = serde_json::from_str(&r.text().await.unwrap()).unwrap();
    assert_eq!(
        (
            m["start_url"].clone(),
            m["scope"].clone(),
            m["display"].clone()
        ),
        (json!("/app"), json!("/app"), json!("standalone"))
    );
    for i in m["icons"].as_array().unwrap() {
        let r = get(i["src"].as_str().unwrap()).await.unwrap();
        assert_eq!(r.status(), 200);
        assert_eq!(r.headers()["content-type"], "image/png");
    }
    assert!(m["icons"]
        .as_array()
        .unwrap()
        .iter()
        .any(|i| i["purpose"] == "maskable"));
    let r = get("/app/sw.js").await.unwrap();
    assert_eq!(r.headers()["service-worker-allowed"], "/app");
    let sw = r.text().await.unwrap();
    assert!(!sw.contains("__ORCH_BUILD__"));
    assert!(sw.contains("const SHELL = 'orch-app-"));
    let page = get("/app").await.unwrap();
    let csp = page.headers()["content-security-policy"]
        .to_str()
        .unwrap()
        .to_string();
    assert!(
        csp.contains("worker-src 'self'") && csp.contains("manifest-src 'self'"),
        "{csp}"
    );
    assert!(csp.contains("frame-src 'self'"), "{csp}");
    // ORCH-4143: the viewer frame has rules of its own and only frame.js runs in it
    let f = get("/app/frame").await.unwrap();
    let fcsp = f.headers()["content-security-policy"]
        .to_str()
        .unwrap()
        .to_string();
    assert!(
        fcsp.contains("sandbox allow-scripts") && !fcsp.contains("allow-same-origin"),
        "{fcsp}"
    );
    assert_eq!(f.headers()["x-frame-options"], "SAMEORIGIN");
    assert!(f.text().await.unwrap().contains("/app/frame.js"));
    let fj = get("/app/frame.js").await.unwrap();
    let fj = fj.text().await.unwrap();
    assert!(fj.contains("OPF1") && fj.contains("OPF2"));
    assert!(page
        .text()
        .await
        .unwrap()
        .contains(r#"<link rel="manifest" href="/app/manifest.webmanifest">"#));
}

/// Read aloud in the web app (ORCH-4143): the month's limit counts what all of the person's devices used (a second
/// browser brings no second budget), settings show that sum, and one browser may ask only so often.
#[tokio::test]
async fn read_aloud_counts_the_persons_month_and_limits_each_browser() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = person(&t, "Anna", rights(&[(&a, "member")])).await;
    switch(&t, &a, true).await;
    // two browsers of hers, in this order: the first (devs[0]) used the month, the second (ck2, devs[1]) reads
    sign_in(&t, &p).await;
    let ck2 = sign_in(&t, &p).await;
    let devs: Vec<String> = {
        let c = t.app.db.lock().unwrap();
        let mut st = c
            .prepare("SELECT id FROM phones WHERE kind='web' AND person_id=?1 ORDER BY rowid")
            .unwrap();
        let v = st
            .query_map([&p.id], |r| r.get(0))
            .unwrap()
            .map(|x| x.unwrap())
            .collect();
        v
    };
    assert_eq!(devs.len(), 2);
    *t.app.speaker.lock().unwrap() =
        std::sync::Arc::new(orch_relay::speech::FakeSpeaker::default());
    let msg = |to: &str| {
        let id = orch_relay::util::rand_id("m_", 16);
        let m = json!({"schema": "orch.msg/1", "id": id, "from": a.id, "to": to, "type": "text",
            "created_at": "2026-12-15T10:00:00Z", "body": {"text": "Hello there.", "speak": {"lang": "en"}}});
        orch_relay::store::insert_message(&t.app.db.lock().unwrap(), &t.app.key, &m, "d").unwrap();
        id
    };
    {
        let c = t.app.db.lock().unwrap();
        orch_relay::transcribe::set_key(&c, &t.app.key, "dg_secret_key_ABCD1234").unwrap();
        for d in &devs {
            c.execute(
                "INSERT INTO phone_settings(phone,tts_cap_usd) VALUES(?1,1) ON CONFLICT(phone) DO UPDATE SET tts_cap_usd=1",
                [d],
            )
            .unwrap();
        }
        // the first browser used the whole dollar this month
        orch_relay::speech::add_usage(&c, &devs[0], now(), 1.0).unwrap();
    }
    let tt = &t;
    let second = ck2.clone();
    let get = |path: String, ck: String| async move {
        app_req(tt, reqwest::Method::GET, &path, Some(&ck))
            .send()
            .await
            .unwrap()
    };
    // the second browser shares the person's month: over the limit
    let id = msg("phones");
    let r = get(format!("/v1/phone/speech/{id}"), second.clone()).await;
    assert_eq!(r.status(), 402);
    let v: Value = get("/v1/phone/settings".into(), second.clone())
        .await
        .json()
        .await
        .unwrap();
    assert!(
        (v["tts_used_usd_month"].as_f64().unwrap() - 1.0).abs() < 1e-9,
        "{v}"
    );
    // a higher limit: it reads, then the cached audio again until this browser's rate limit
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE phone_settings SET tts_cap_usd=50", [])
        .unwrap();
    let mut codes = vec![];
    for _ in 0..orch_relay::speech::WEB_READS_PER_WINDOW {
        codes.push(
            get(format!("/v1/phone/speech/{id}"), second.clone())
                .await
                .status()
                .as_u16(),
        );
    }
    // the 402 above counted too
    assert!(
        codes[..codes.len() - 1].iter().all(|c| *c == 200),
        "{codes:?}"
    );
    assert_eq!(*codes.last().unwrap(), 429);
    let r = get(format!("/v1/phone/speech/{id}"), second.clone()).await;
    assert_eq!(r.status(), 429);
    let v: Value = r.json().await.unwrap();
    assert_eq!(v["error"], "rate_limited", "{v}");
}

// ---------- one-click continue (ORCH-4249) ----------

/// A web sign-in that also returns the continue cookie (`None` when the relay set none or cleared it).
async fn sign_in_cont(t: &T, p: &Person) -> (String, Option<String>) {
    let s = app_start(t).await;
    let code = pages(t, &s, p).await;
    let r = finish(t, &s, &code, &s.verifier, Some(&s.flow_cookie)).await;
    assert_eq!(r.status(), 200);
    let sess = pair(&cookie_of(&r, "__Host-orch_app").unwrap());
    let cont = cookie_of(&r, "__Secure-orch_cont").unwrap();
    if cont.contains("Max-Age=0") {
        return (sess, None);
    }
    for part in [
        "HttpOnly",
        "Secure",
        "SameSite=Lax",
        "Path=/signin",
        "Max-Age=604800",
    ] {
        assert!(cont.contains(part), "{cont}");
    }
    (sess, Some(pair(&cont)))
}

/// A workspace's sign-in flow that goes back to `back`: (flow path, verifier).
async fn ws_flow(t: &T, w: &Ws, back: &str) -> (String, String) {
    let verifier = orch_relay::util::rand_token("", 32);
    let challenge = B64URL.encode(Sha256::digest(verifier.as_bytes()));
    let (s, v) = t
        .call(
            w,
            "POST",
            "/v1/signin/flows",
            Some(json!({"state": orch_relay::util::rand_token("", 16), "nonce": orch_relay::util::rand_token("", 16),
                "code_challenge": challenge, "code_challenge_method": "S256", "return_to": back})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    (
        v["url"]
            .as_str()
            .unwrap()
            .trim_start_matches(ORIGIN)
            .to_string(),
        verifier,
    )
}

async fn flow_page(t: &T, path: &str, cookie: Option<&str>) -> String {
    let mut r = http().get(format!("{}{path}", t.base));
    if let Some(c) = cookie {
        r = r.header("Cookie", c);
    }
    let r = r.send().await.unwrap();
    assert_eq!(r.status(), 200);
    r.text().await.unwrap()
}

async fn press_continue(t: &T, path: &str, cookie: &str, origin: &str) -> reqwest::Response {
    http()
        .post(format!("{}{path}/continue", t.base))
        .header("Origin", origin)
        .header("Cookie", cookie)
        .send()
        .await
        .unwrap()
}

#[tokio::test]
async fn continue_as_opens_a_dashboard_with_one_click_only_on_its_own_address_and_ends_with_the_session(
) {
    let t = start().await;
    let (a, b) = (t.add_ws("Studio").await, t.add_ws("Other").await);
    let p = person(&t, "Anna", rights(&[(&a, "owner")])).await;
    for (w, u) in [
        (&a, "https://studio.example.com"),
        (&b, "https://other.example.com"),
    ] {
        let (s, _) = t
            .admin_json(
                "PUT",
                &format!("/admin/api/workspaces/{}/dashboard", w.id),
                Some(json!({ "url": u })),
            )
            .await;
        assert_eq!(s, 200);
    }
    const BACK: &str = "https://studio.example.com/signin/relay/back";
    let (sess, cont) = sign_in_cont(&t, &p).await;
    let cont = cont.expect("a typed code on an own computer gives the continue cookie");

    // the dashboard's flow: the page offers Continue as Anna, with the workspace and its address
    let (path, verifier) = ws_flow(&t, &a, BACK).await;
    let page = flow_page(&t, &path, Some(&cont)).await;
    assert!(
        page.contains("Continue as Anna")
            && page.contains("Studio")
            && page.contains("studio.example.com"),
        "{page}"
    );
    assert!(page.contains("Use another account"));
    // without the cookie, with ?other=1, or with only the session cookie: the normal form
    for (q, ck) in [
        ("", None),
        ("?other=1", Some(cont.as_str())),
        ("", Some(sess.as_str())),
    ] {
        let page = flow_page(&t, &format!("{path}{q}"), ck).await;
        assert!(
            !page.contains("Continue as") && page.contains("Password"),
            "{q}"
        );
    }
    // the click from another site is refused; from the relay's own page it hands back a code
    let r = press_continue(&t, &path, &cont, "https://evil.example").await;
    assert_eq!(r.status(), 403);
    let r = press_continue(&t, &path, &cont, ORIGIN).await;
    assert_eq!(r.status(), 303);
    let to = location(&r);
    assert!(to.starts_with(&format!("{BACK}?code=sc_")), "{to}");
    let (s, v) = t
        .call(
            &a,
            "POST",
            "/v1/signin/exchange",
            Some(json!({"code": query(&to, "code").unwrap(), "code_verifier": verifier})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    let ticket: Value = serde_json::from_str(v["ticket"].as_str().unwrap()).unwrap();
    assert_eq!(
        (ticket["sub"].as_str(), ticket["amr"].clone()),
        (Some(p.id.as_str()), json!(["web"]))
    );
    // the flow is spent: a second click does nothing
    let r = press_continue(&t, &path, &cont, ORIGIN).await;
    assert_ne!(r.status(), 303);

    // a workspace without a right, or a flow back to 127.0.0.1: never offered, and the click is refused
    let (path_b, _) = ws_flow(&t, &b, "https://other.example.com/signin/relay/back").await;
    assert!(!flow_page(&t, &path_b, Some(&cont))
        .await
        .contains("Continue as"));
    let (path_l, _) = ws_flow(&t, &a, "http://127.0.0.1:64381/signin/relay/back").await;
    assert!(!flow_page(&t, &path_l, Some(&cont))
        .await
        .contains("Continue as"));
    let r = press_continue(&t, &path_l, &cont, ORIGIN).await;
    assert_eq!(r.status(), 303);
    assert!(
        location(&r).ends_with("?other=1"),
        "back to the normal form"
    );

    // older than 7 days since the last code: no more; a fresh code (step-up) starts it again with a new cookie
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE web_sessions SET stepup_at=stepup_at-?1",
            [orch_relay::webapp::CONTINUE_SECS + 1],
        )
        .unwrap();
    let (path2, _) = ws_flow(&t, &a, BACK).await;
    assert!(!flow_page(&t, &path2, Some(&cont))
        .await
        .contains("Continue as"));
    let r = app_req(&t, reqwest::Method::POST, "/app/stepup", Some(&sess))
        .json(&json!({"code": fresh_code(&t, &p)}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let cont2 = pair(&cookie_of(&r, "__Secure-orch_cont").unwrap());
    assert!(
        !flow_page(&t, &path2, Some(&cont))
            .await
            .contains("Continue as"),
        "the old cookie is replaced"
    );
    assert!(flow_page(&t, &path2, Some(&cont2))
        .await
        .contains("Continue as Anna"));

    // Sign out on every browser: this one and the others end, and continue with them
    let (sess_b, cont_b) = sign_in_cont(&t, &p).await;
    let cont_b = cont_b.unwrap();
    // a code handed to a dashboard just before, not yet exchanged
    let (path3, verifier3) = ws_flow(&t, &a, BACK).await;
    let r = press_continue(&t, &path3, &cont2, ORIGIN).await;
    assert_eq!(r.status(), 303);
    let pending = query(&location(&r), "code").unwrap();
    let r = app_req(&t, reqwest::Method::POST, "/app/signout-all", Some(&sess))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert!(cookie_of(&r, "__Secure-orch_cont")
        .unwrap()
        .contains("Max-Age=0"));
    assert_eq!(phone_ws(&t, &sess).await.0, 401);
    assert_eq!(phone_ws(&t, &sess_b).await.0, 401);
    // and the person's generation went up: dashboards end their relay sign-in at their next check
    let (_, v) = t
        .call(
            &a,
            "POST",
            "/v1/signin/check",
            Some(json!({"people": [p.id]})),
        )
        .await;
    assert_eq!(v["people"][&p.id]["gen"], 1);
    let (s, _) = t
        .call(
            &a,
            "POST",
            "/v1/signin/exchange",
            Some(json!({"code": pending, "code_verifier": verifier3})),
        )
        .await;
    assert_eq!(
        s, 400,
        "a code from before Sign out on every browser no longer works"
    );
    for ck in [&cont2, &cont_b] {
        assert!(!flow_page(&t, &path2, Some(ck))
            .await
            .contains("Continue as"));
    }
}

#[tokio::test]
async fn no_continue_on_a_shared_computer_nor_after_a_reset() {
    let t = start().await;
    let a = t.add_ws("Studio").await;
    let p = person(&t, "Bo", rights(&[(&a, "owner")])).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/dashboard", a.id),
            Some(json!({"url": "https://studio.example.com"})),
        )
        .await;
    assert_eq!(s, 200);
    const BACK: &str = "https://studio.example.com/signin/relay/back";
    // own computer, then marked shared in Settings: the cookie is cleared and stops working
    let (sess, cont) = sign_in_cont(&t, &p).await;
    let cont = cont.unwrap();
    let r = app_req(&t, reqwest::Method::POST, "/app/shared", Some(&sess))
        .json(&json!({"on": true}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert!(cookie_of(&r, "__Secure-orch_cont")
        .unwrap()
        .contains("Max-Age=0"));
    let (path, _) = ws_flow(&t, &a, BACK).await;
    assert!(!flow_page(&t, &path, Some(&cont))
        .await
        .contains("Continue as"));
    // a Reset ends it too
    let (_, cont) = sign_in_cont(&t, &p).await;
    let cont = cont.unwrap();
    assert!(flow_page(&t, &path, Some(&cont))
        .await
        .contains("Continue as Bo"));
    let (s, _) = t
        .admin_json("POST", &format!("/admin/api/people/{}/reset", p.id), None)
        .await;
    assert_eq!(s, 200);
    assert!(!flow_page(&t, &path, Some(&cont))
        .await
        .contains("Continue as"));
}

// ---------- Your workspaces (ORCH-4249) ----------

#[tokio::test]
async fn your_workspaces_lists_every_right_with_address_pins_and_local_port_and_login_leads_there()
{
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("Alpha").await,
        t.add_ws("Beta").await,
        t.add_ws("Gamma").await,
    );
    let p = person(&t, "Anna", rights(&[(&a, "member"), (&b, "owner")])).await;
    switch(&t, &a, true).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/dashboard", b.id),
            Some(json!({"url": "https://beta.example.com"})),
        )
        .await;
    assert_eq!(s, 200);
    let r = t
        .http
        .get(format!("{}/v1/whoami", t.base))
        .header("X-Orch-Workspace", &b.id)
        .header("Authorization", format!("Bearer {}", b.token))
        .header("X-Orch-Local-Port", "64381")
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let ck = sign_in(&t, &p).await;
    let r = app_req(&t, reqwest::Method::GET, "/app/places", Some(&ck))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let v: Value = r.json().await.unwrap();
    let items = v["items"].as_array().unwrap();
    let ids: Vec<&str> = items.iter().map(|i| i["id"].as_str().unwrap()).collect();
    assert_eq!(
        ids,
        vec![a.id.as_str(), b.id.as_str()],
        "every right, not only the web app ones; not Gamma"
    );
    assert!(!v.to_string().contains(&c.id));
    assert_eq!(items[0]["web_app"], true);
    assert_eq!(items[1]["web_app"], false);
    assert_eq!(items[1]["dashboard_url"], "https://beta.example.com");
    assert_eq!(items[1]["pins"], json!([]));
    assert_eq!(items[0]["local_port"], Value::Null);
    // the web app is off for Beta: listed, but no port (ORCH-4842); on: with its port
    assert_eq!(items[1]["local_port"], Value::Null);
    switch(&t, &b, true).await;
    assert_eq!(places(&t, &ck).await[1]["local_port"], 64381);
    // a workspace not heard from lately: offline, and its port is not shown
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET last_seen=last_seen-3600 WHERE id=?1",
            [&b.id],
        )
        .unwrap();
    let v: Value = app_req(&t, reqwest::Method::GET, "/app/places", Some(&ck))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(v["items"][1]["online"], false);
    assert_eq!(v["items"][1]["local_port"], Value::Null);
    // no session: no list; the admin listener never serves it
    let r = app_req(&t, reqwest::Method::GET, "/app/places", None)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    let r = http()
        .get(format!("{}/app/places", t.admin))
        .header("Cookie", &ck)
        .send()
        .await
        .unwrap();
    assert_ne!(r.status(), 200);
    // /login leads to the web app
    let r = http()
        .get(format!("{}/login", t.base))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 303);
    assert_eq!(r.headers()["location"], "/app#start");
}

// ---------- the switches cover pins and the local port of Your workspaces (ORCH-4842) ----------

async fn places(t: &T, cookie: &str) -> Vec<Value> {
    let r = app_req(t, reqwest::Method::GET, "/app/places", Some(cookie))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let v: Value = r.json().await.unwrap();
    v["items"].as_array().unwrap().clone()
}

async fn places_status(t: &T, cookie: &str) -> u16 {
    app_req(t, reqwest::Method::GET, "/app/places", Some(cookie))
        .send()
        .await
        .unwrap()
        .status()
        .as_u16()
}

async fn set_devices(t: &T, p: &Person, on: bool) {
    let (s, v) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{}", p.id),
            Some(json!({"devices": on})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
}

const PIN: &str = "https://pub.example/f/f_ab#k=SECRETKEY";

/// A workspace with a dashboard address, a pin and a local port, heard from just now.
async fn ws_with_pin(t: &T, name: &str) -> Ws {
    let w = t.add_ws(name).await;
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/workspaces/{}/dashboard", w.id),
            Some(json!({"url": "https://dash.example.com"})),
        )
        .await;
    assert_eq!(s, 200);
    let r = t
        .http
        .put(format!("{}/v1/me/pins", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token))
        .header("X-Orch-Local-Port", "64381")
        .json(&json!({"items": [{"kind": "file", "title": "Q3", "url": PIN}]}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    w
}

#[tokio::test]
async fn your_workspaces_gives_pins_and_port_only_where_the_web_app_may_open() {
    let t = start().await;
    let a = ws_with_pin(&t, "Alpha").await;
    let p = person(&t, "Anna", rights(&[(&a, "owner")])).await;
    let ck = sign_in(&t, &p).await;
    let shown = |i: &Value| {
        assert_eq!(i["web_app"], true);
        assert_eq!(i["pins"][0]["url"], PIN);
        assert_eq!(i["local_port"], 64381);
    };
    let kept_back = |i: &Value| {
        assert_eq!(i["name"], "Alpha", "still listed");
        assert_eq!(i["dashboard_url"], "https://dash.example.com");
        assert_eq!(i["online"], true);
        assert_eq!(i["web_app"], false);
        assert_eq!(i["pins"], json!([]));
        assert_eq!(i["local_port"], Value::Null);
        assert!(!i.to_string().contains("SECRETKEY"));
    };
    // the admin's switch: off from the start, on, off again
    kept_back(&places(&t, &ck).await[0]);
    switch(&t, &a, true).await;
    shown(&places(&t, &ck).await[0]);
    switch(&t, &a, false).await;
    kept_back(&places(&t, &ck).await[0]);
    // the workspace's own veto
    switch(&t, &a, true).await;
    shown(&places(&t, &ck).await[0]);
    let (s, v) = t
        .call(&a, "PUT", "/v1/me/web-app", Some(json!({"off": true})))
        .await;
    assert_eq!(s, 200, "{v}");
    kept_back(&places(&t, &ck).await[0]);
}

#[tokio::test]
async fn a_browser_the_workspace_dropped_gets_no_pins_or_port_of_it() {
    let t = start().await;
    let (a, b) = (
        ws_with_pin(&t, "Alpha").await,
        ws_with_pin(&t, "Beta").await,
    );
    switch(&t, &a, true).await;
    switch(&t, &b, true).await;
    let p = person(&t, "Anna", rights(&[(&a, "owner"), (&b, "owner")])).await;
    let ck = sign_in(&t, &p).await;
    let dev = device_of(&t, &p.id);
    assert_eq!(places(&t, &ck).await[0]["pins"][0]["url"], PIN);
    let (s, v) = t
        .call(&a, "DELETE", &format!("/v1/phones/{dev}"), None)
        .await;
    assert_eq!(s, 204, "{v}");
    let items = places(&t, &ck).await;
    assert_eq!(items[0]["name"], "Alpha", "still listed");
    assert_eq!(items[0]["pins"], json!([]));
    assert_eq!(items[0]["local_port"], Value::Null);
    assert_eq!(items[1]["pins"][0]["url"], PIN, "only that workspace");
    assert_eq!(items[1]["local_port"], 64381);
    // another browser of the same person was not dropped
    let ck2 = sign_in(&t, &p).await;
    assert_eq!(places(&t, &ck2).await[0]["pins"][0]["url"], PIN);
}

#[tokio::test]
async fn phones_and_browsers_off_ends_the_persons_browser_sessions() {
    let t = start().await;
    let a = ws_with_pin(&t, "Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Anna", rights(&[(&a, "owner")])).await;
    let other = person(&t, "Bo", rights(&[(&a, "member")])).await;
    let (ck, cont) = sign_in_cont(&t, &p).await;
    let (ck2, cont) = (sign_in(&t, &p).await, cont.unwrap());
    let ck_other = sign_in(&t, &other).await;
    let (path, _) = ws_flow(&t, &a, "https://dash.example.com/signin/relay/back").await;
    assert!(flow_page(&t, &path, Some(&cont))
        .await
        .contains("Continue as"));
    assert_eq!(places_status(&t, &ck).await, 200);

    set_devices(&t, &p, false).await;
    // the rows are gone at once, before the browser asks again
    let left: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT (SELECT COUNT(*) FROM web_sessions WHERE person=?1)
                  + (SELECT COUNT(*) FROM phones WHERE kind='web' AND person_id=?1)",
            [&p.id],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(left, 0);
    assert_eq!(places_status(&t, &ck).await, 401);
    assert_eq!(places_status(&t, &ck2).await, 401);
    assert!(!flow_page(&t, &path, Some(&cont))
        .await
        .contains("Continue as"));
    assert_eq!(places_status(&t, &ck_other).await, 200, "only this person");

    // on again does not bring the old session back; a new sign-in works
    set_devices(&t, &p, true).await;
    assert_eq!(places_status(&t, &ck).await, 401);
    let ck = sign_in(&t, &p).await;
    assert_eq!(places(&t, &ck).await[0]["pins"][0]["url"], PIN);
}

#[tokio::test]
async fn a_session_left_from_before_the_update_ends_when_the_switch_is_off() {
    let t = start().await;
    let a = ws_with_pin(&t, "Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Anna", rights(&[(&a, "owner")])).await;
    let (ck, cont) = sign_in_cont(&t, &p).await;
    let cont = cont.unwrap();
    // an older relay turned the switch off and left the session
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE people SET devices=0 WHERE id=?1", [&p.id])
        .unwrap();
    // the list itself keeps them back too, whoever asks for it
    let dev = device_of(&t, &p.id);
    let items =
        orch_relay::places::places_of(&t.app.db.lock().unwrap(), &t.app.key, &p.id, Some(&dev));
    let items = items.unwrap();
    assert_eq!(items[0]["pins"], json!([]));
    assert_eq!(items[0]["local_port"], Value::Null);
    let (path, _) = ws_flow(&t, &a, "https://dash.example.com/signin/relay/back").await;
    assert!(!flow_page(&t, &path, Some(&cont))
        .await
        .contains("Continue as"));
    assert_eq!(places_status(&t, &ck).await, 401);
}

// ORCH-4504: the person's "Phones and browsers" switch off: no browser signs in, a signed-in one reaches nothing
#[tokio::test]
async fn the_person_switch_off_stops_the_web_app() {
    let t = start().await;
    let a = t.add_ws("A").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Dora", rights(&[(&a, "member")])).await;
    let cookie = sign_in(&t, &p).await;
    assert_eq!(reach(&t, &cookie).await.1, vec![a.id.clone()]);
    let (s, v) = t
        .admin_json(
            "PATCH",
            &format!("/admin/api/people/{}", p.id),
            Some(json!({"devices": false})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(
        reach(&t, &cookie).await,
        (401, vec![]),
        "the signed-in browser is signed out"
    );
    let s2 = app_start(&t).await;
    let code = pages(&t, &s2, &p).await;
    let r = finish(&t, &s2, &code, &s2.verifier, Some(&s2.flow_cookie)).await;
    assert_eq!(r.status(), 403);
    let v: Value = r.json().await.unwrap();
    assert_eq!(v["error"], "devices_off", "{v}");
}

/// ORCH-4843: one proof, one write. Two equal writes of one second differ by their nonce.
#[tokio::test]
async fn a_web_write_proof_is_taken_once() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Ivy", rights(&[(&a, "member")])).await;
    let (ck, _, k) = signed_in_with_key(&t, &p).await;
    let body: &[u8] = br#"{"speak":"auto"}"#;
    let patch = |pr: String| {
        app_req(&t, reqwest::Method::PATCH, "/v1/phone/settings", Some(&ck))
            .header("Content-Type", "application/json")
            .header("X-Orch-Proof", pr)
            .body(body.to_vec())
            .send()
    };
    let at = now();
    let text = orch_relay::webapp::proof_text("PATCH", "/v1/phone/settings", body, at);
    let signed = |nonce: Option<&str>| match nonce {
        Some(n) => format!(
            "{at}.{n}.{}",
            B64URL.encode(k.sign(format!("{text}\n{n}").as_bytes()).to_bytes())
        ),
        None => format!("{at}.{}", B64URL.encode(k.sign(text.as_bytes()).to_bytes())),
    };
    // a page from before the nonce still works, once
    for nonce in [None, Some("AAAAAAAAAAAAAAAA"), Some("BBBBBBBBBBBBBBBB")] {
        assert_eq!(patch(signed(nonce)).await.unwrap().status(), 200);
        let r = patch(signed(nonce)).await.unwrap();
        assert_eq!(r.status(), 409);
        assert_eq!(r.json::<Value>().await.unwrap()["error"], "replayed");
    }
    // the nonce is part of what was signed
    let swapped = signed(Some("CCCCCCCCCCCCCCCC")).replace("CCCCCCCCCCCCCCCC", "DDDDDDDDDDDDDDDD");
    assert_eq!(patch(swapped).await.unwrap().status(), 403);
}

/// ORCH-4843: the upload slot and day budget are taken before the body is read and the proof checked.
#[tokio::test]
async fn a_web_upload_takes_its_slot_before_its_body_is_read() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Jan", rights(&[(&a, "member")])).await;
    let (ck, dev, k) = signed_in_with_key(&t, &p).await;
    let file = vec![5u8; 3 * 1024 * 1024];
    // another file: the same one again within a second carries the same proof and is refused as sent twice
    let next = vec![6u8; 3 * 1024 * 1024];
    // twice: the slot is given back after each
    assert_eq!(
        web_write(&t, &ck, &k, reqwest::Method::POST, "/v1/phone/blobs", &next)
            .await
            .status(),
        201
    );
    assert_eq!(
        web_write(&t, &ck, &k, reqwest::Method::POST, "/v1/phone/blobs", &file)
            .await
            .status(),
        201
    );
    // this browser already has one in flight: refused even with a proof that would fail, so nothing was read
    t.app.upload_inflight.lock().unwrap().insert(dev.clone(), 1);
    let r = app_req(&t, reqwest::Method::POST, "/v1/phone/blobs", Some(&ck))
        .header("X-Orch-Proof", "1.nonsense")
        .body(file.clone())
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 429);
    t.app.upload_inflight.lock().unwrap().clear();
    // every memory slot of the relay is busy
    t.app
        .upload_wait_ms
        .store(100, std::sync::atomic::Ordering::Relaxed);
    let all = t.app.upload_slots.acquire_many(4).await.unwrap();
    assert_eq!(
        web_write(&t, &ck, &k, reqwest::Method::POST, "/v1/phone/blobs", &file)
            .await
            .status(),
        503
    );
    drop(all);
    assert!(t.app.upload_inflight.lock().unwrap().is_empty());
    // other writes never need that much: they are not read past the usual 2 MB
    let r = web_write(
        &t,
        &ck,
        &k,
        reqwest::Method::PATCH,
        "/v1/phone/settings",
        &file,
    )
    .await;
    assert_eq!(r.status(), 413);
}

// ---------- ORCH-4940: earlier chats and tickets after signing in again ----------

/// The relay's stored times go back an hour: what happened so far lies clearly before the next sign-in.
fn an_hour_later(t: &T) {
    t.app
        .db
        .lock()
        .unwrap()
        .execute_batch(
            "UPDATE messages SET stored_at=stored_at-3600;
             UPDATE phones SET paired_at=paired_at-3600, created_at=created_at-3600;
             UPDATE person_devices SET since=since-3600, ended_at=ended_at-3600;",
        )
        .unwrap();
}

async fn get_json(t: &T, ck: &str, path: &str) -> Value {
    let r = app_req(t, reqwest::Method::GET, path, Some(ck))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200, "{path}");
    r.json().await.unwrap()
}

async fn get_status(t: &T, ck: &str, path: &str) -> u16 {
    app_req(t, reqwest::Method::GET, path, Some(ck))
        .send()
        .await
        .unwrap()
        .status()
        .as_u16()
}

/// All a browser shows of the past: the texts, the tickets and the feed.
async fn past(t: &T, ck: &str) -> Value {
    json!({
        "texts": get_json(t, ck, "/v1/phone/messages").await["items"],
        "tickets": get_json(t, ck, "/v1/phone/updates").await["items"],
        "feed": get_json(t, ck, "/v1/feed").await["items"],
    })
}

fn texts(v: &Value) -> Vec<&str> {
    v["texts"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["message"]["body"]["text"].as_str().unwrap())
        .collect()
}

fn nothing(v: &Value) -> bool {
    ["texts", "tickets", "feed"]
        .iter()
        .all(|k| v[k].as_array().unwrap().is_empty())
}

async fn sign_out(t: &T, ck: &str) {
    let r = app_req(t, reqwest::Method::POST, "/app/signout", Some(ck))
        .json(&json!({}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
}

async fn ws_text(t: &T, w: &Ws, to: &str, text: &str) {
    let (s, v) = t.send(w, to, "text", json!({"text": text})).await;
    assert_eq!(s, 201, "{v}");
}

fn client_id() -> String {
    static N: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(1);
    let n = N.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    format!("7d3f8a52-6c1e-4f4b-9a0e-{n:012x}")
}

async fn web_text(t: &T, ck: &str, k: &SigningKey, to: &str, body: Value) -> Value {
    let mut b = json!({"to": to, "client_id": client_id()});
    for (key, v) in body.as_object().unwrap() {
        b[key] = v.clone();
    }
    let r = web_write(
        t,
        ck,
        k,
        reqwest::Method::POST,
        "/v1/phone/send",
        &serde_json::to_vec(&b).unwrap(),
    )
    .await;
    let s = r.status().as_u16();
    let v: Value = r.json().await.unwrap();
    assert_eq!(s, 201, "{v}");
    v
}

#[tokio::test]
async fn signing_in_again_shows_the_same_person_the_same_chats_and_tickets_and_nobody_else() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let b = t.add_ws("B").await; // Eva has no right on B
    switch(&t, &a, true).await;
    switch(&t, &b, true).await;
    let eva = person(&t, "Eva", rights(&[(&a, "member")])).await;
    let finn = person(&t, "Finn", rights(&[(&a, "member")])).await; // the same workspace, another person
    let gina = person(&t, "Gina", rights(&[(&b, "member")])).await; // no right on A
    let (ck, dev, k) = signed_in_with_key(&t, &eva).await;
    let finn_ck = sign_in(&t, &finn).await;
    let gina_ck = sign_in(&t, &gina).await;

    let (s, v) = t
        .send(
            &a,
            "phones",
            "text",
            json!({"text": "The quote is ready.", "update": {"kind": "note", "title": "Quote"}}),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    ws_text(&t, &a, &dev, "Only for Eva's browser").await;
    ws_text(&t, &b, "phones", "Board text").await;
    let r = web_write(
        &t,
        &ck,
        &k,
        reqwest::Method::POST,
        "/v1/phone/blobs",
        b"a photo",
    )
    .await;
    assert_eq!(r.status(), 201);
    let blob = r.json::<Value>().await.unwrap()["blob_id"]
        .as_str()
        .unwrap()
        .to_string();
    web_text(&t, &ck, &k, &a.id, json!({"text": "Please send it."})).await;
    // the broadcast also stands in the one feed (as an item to `person` does)
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "INSERT OR REPLACE INTO fan_rows(seq,ws,inbox,dev,sub)
             SELECT seq, from_addr, 0, 1, 0 FROM messages WHERE type='text' AND to_addr='phones'",
            [],
        )
        .unwrap();
    an_hour_later(&t);

    let before = past(&t, &ck).await;
    assert_eq!(
        texts(&before),
        [
            "Please send it.",
            "Only for Eva's browser",
            "The quote is ready."
        ]
    );
    assert_eq!(before["tickets"].as_array().unwrap().len(), 1);
    assert_eq!(before["feed"].as_array().unwrap().len(), 1);
    let file = format!("/v1/phone/blobs/{blob}");
    assert_eq!(get_status(&t, &ck, &file).await, 200);

    sign_out(&t, &ck).await;
    let (again, dev2, k2) = signed_in_with_key(&t, &eva).await;
    assert_ne!(dev, dev2, "a new device");
    assert_eq!(past(&t, &again).await, before, "the same as before");
    assert_eq!(get_status(&t, &again, &file).await, 200, "her own file");
    // she can reply to a line from before
    let first = before["texts"][2]["message"]["id"].clone();
    web_text(
        &t,
        &again,
        &k2,
        &a.id,
        json!({"text": "Thanks", "reply_to": first}),
    )
    .await;

    // Finn has the right too: the broadcast, never what only Eva got, wrote or uploaded; the same after he signs in again
    for _ in 0..2 {
        let ck = sign_in(&t, &finn).await;
        assert_eq!(texts(&past(&t, &ck).await), ["The quote is ready."]);
        assert_eq!(get_status(&t, &ck, &file).await, 404);
        sign_out(&t, &ck).await;
    }
    assert_eq!(texts(&past(&t, &finn_ck).await), ["The quote is ready."]);
    // Gina has no right on A
    sign_out(&t, &gina_ck).await;
    let gina_ck = sign_in(&t, &gina).await;
    assert_eq!(texts(&past(&t, &gina_ck).await), ["Board text"]);
    // a person whose first browser signs in now reads from now on
    let hugo = person(&t, "Hugo", rights(&[(&a, "member")])).await;
    let hugo_ck = sign_in(&t, &hugo).await;
    assert!(nothing(&past(&t, &hugo_ck).await));

    // the right taken away: nothing, in the open browser and after signing in again; given back: all there
    t.set_rights(&eva.id, &[]).await;
    assert!(nothing(&past(&t, &again).await));
    assert_eq!(
        get_json(&t, &again, "/v1/phone/messages").await["next"],
        Value::Null
    );
    let ck = sign_in(&t, &eva).await;
    assert!(nothing(&past(&t, &ck).await));
    t.set_rights(&eva.id, &[&a.id]).await;
    assert_eq!(texts(&past(&t, &ck).await).len(), 4);
}

#[tokio::test]
async fn a_new_browser_reads_what_the_persons_phone_could_and_the_phone_stays_as_it_is() {
    let t = start().await;
    let a = t.add_ws("A").await;
    switch(&t, &a, true).await;
    let ida = person(&t, "Ida", rights(&[(&a, "member")])).await;
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/phones",
            Some(json!({"name": "Ida's iPhone", "person": ida.id})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let code = v["link"].as_str().unwrap().split("code=").nth(1).unwrap();
    let r = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&json!({"code": code, "name": "Ida's iPhone"}))
        .send()
        .await
        .unwrap();
    let v: Value = r.json().await.unwrap();
    let phone = (
        v["phone_id"].as_str().unwrap().to_string(),
        v["token"].as_str().unwrap().to_string(),
    );
    ws_text(&t, &a, "phones", "For everyone").await;
    ws_text(&t, &a, &phone.0, "For the phone").await;
    an_hour_later(&t);

    let (ck, _, k) = signed_in_with_key(&t, &ida).await;
    assert_eq!(
        texts(&past(&t, &ck).await),
        ["For the phone", "For everyone"]
    );
    web_text(&t, &ck, &k, &a.id, json!({"text": "From the browser"})).await;
    let (_, m) = t.phone(&phone, "GET", "/v1/phone/messages", None).await;
    assert_eq!(
        texts(&json!({"texts": m["items"]})),
        ["For the phone", "For everyone"],
        "a phone reads its own texts only, as before"
    );
    // ORCH-5459: the page learns which devices are this person's; another person's is not among them
    let ben = person(&t, "Ben", rights(&[(&a, "member")])).await;
    sign_in(&t, &ben).await;
    let me = get_json(&t, &ck, "/app/me").await;
    let mut own: Vec<&str> = me["devices"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(Value::as_str)
        .collect();
    own.sort();
    let web = device_of(&t, &ida.id);
    let mut want = [phone.0.as_str(), web.as_str()];
    want.sort();
    assert_eq!(own, want);
}

#[tokio::test]
async fn an_ended_browser_is_forgotten_with_its_messages_or_its_person() {
    let t = start().await;
    let a = t.add_ws("A").await;
    switch(&t, &a, true).await;
    let p = person(&t, "Jon", rights(&[(&a, "member")])).await;
    let rows = || -> Vec<(String, bool)> {
        let c = t.app.db.lock().unwrap();
        let mut st = c
            .prepare("SELECT device, ended_at IS NOT NULL FROM person_devices WHERE person=?1 ORDER BY rowid")
            .unwrap();
        let out = st
            .query_map([&p.id], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap()
            .collect::<Result<_, _>>()
            .unwrap();
        out
    };
    let ck = sign_in(&t, &p).await;
    let old = device_of(&t, &p.id);
    sign_out(&t, &ck).await;
    sign_in(&t, &p).await;
    let new = device_of(&t, &p.id);
    assert_eq!(rows(), [(old, true), (new.clone(), false)]);
    {
        let c = t.app.db.lock().unwrap();
        let later = now() + orch_relay::store::RETENTION_SECS + 60;
        orch_relay::store::purge(&c, &t.app.key, t.dir.path(), later).unwrap();
        // a relay start fills in what is missing, never a browser that ended
        orch_relay::webapp::init(&c).unwrap();
    }
    assert_eq!(rows(), [(new, false)]);
    let (s, _) = t
        .admin_json("DELETE", &format!("/admin/api/people/{}", p.id), None)
        .await;
    assert!(s < 300, "{s}");
    assert!(rows().is_empty());
}

// ---------- Hide workspaces (ORCH-4525) ----------

async fn my_places(t: &T, ck: &str) -> Vec<(String, bool)> {
    let v: Value = app_req(t, reqwest::Method::GET, "/app/places", Some(ck))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| {
            (
                i["id"].as_str().unwrap().to_string(),
                i["hidden"].as_bool().unwrap(),
            )
        })
        .collect()
}

async fn app_hide(t: &T, ck: &str, body: Value) -> (u16, Value) {
    let r = app_req(t, reqwest::Method::POST, "/app/places/hidden", Some(ck))
        .json(&body)
        .send()
        .await
        .unwrap();
    (r.status().as_u16(), r.json().await.unwrap_or(Value::Null))
}

#[tokio::test]
async fn hide_on_your_workspaces_is_the_persons_own_and_changes_only_the_list() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("Alpha").await,
        t.add_ws("Beta").await,
        t.add_ws("Gamma").await,
    );
    let anna = person(&t, "Anna", rights(&[(&a, "member"), (&b, "owner")])).await;
    let ben = person(&t, "Ben", rights(&[(&a, "member")])).await;
    switch(&t, &a, true).await;
    let (ca, cb) = (sign_in(&t, &anna).await, sign_in(&t, &ben).await);
    let list = |x: bool, y: bool| vec![(a.id.clone(), x), (b.id.clone(), y)];
    assert_eq!(my_places(&t, &ca).await, list(false, false));

    let (s, v) = app_hide(&t, &ca, json!({"workspace": a.id, "hidden": true})).await;
    assert_eq!((s, v), (200, json!({"id": a.id, "hidden": true})));
    // the same again changes nothing: never a toggle
    let (s, _) = app_hide(&t, &ca, json!({"workspace": a.id, "hidden": true})).await;
    assert_eq!(s, 200);
    assert_eq!(my_places(&t, &ca).await, list(true, false));
    assert_eq!(
        my_places(&t, &cb).await,
        vec![(a.id.clone(), false)],
        "Ben's own list"
    );
    // access is as before
    assert_eq!(reach(&t, &ca).await, (200, vec![a.id.clone()]));

    // a workspace of others and one that does not exist answer the same
    let no = app_hide(&t, &ca, json!({"workspace": c.id, "hidden": true})).await;
    assert_eq!(no.0, 404);
    assert_eq!(
        no,
        app_hide(
            &t,
            &ca,
            json!({"workspace": "ws_nosuchthing", "hidden": true})
        )
        .await
    );
    for bad in [
        json!({}),
        json!({"workspace": a.id}),
        json!({"workspace": a.id, "hidden": "yes"}),
        json!({"workspace": 5, "hidden": true}),
    ] {
        assert_eq!(app_hide(&t, &ca, bad.clone()).await.0, 422, "{bad}");
    }

    // no session, another site, or no app header: refused, nothing changes
    let body = json!({"workspace": a.id, "hidden": false});
    let r = app_req(&t, reqwest::Method::POST, "/app/places/hidden", None)
        .json(&body)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 401);
    for (k, v) in [
        ("Origin", "https://evil.example"),
        ("Sec-Fetch-Site", "cross-site"),
        ("X-Orch-App", "0"),
    ] {
        let mut r = http()
            .post(format!("{}/app/places/hidden", t.base))
            .header("Cookie", &ca);
        for (hk, hv) in [
            ("X-Orch-App", "1"),
            ("Origin", ORIGIN),
            ("Sec-Fetch-Site", "same-origin"),
        ] {
            r = r.header(hk, if hk == k { v } else { hv });
        }
        let r = r.json(&body).send().await.unwrap();
        assert_eq!(r.status(), 403, "{k}: {v}");
    }
    assert_eq!(my_places(&t, &ca).await, list(true, false));

    // the admin edits the rights: one that stays keeps its mark, one given again later starts as shown
    let (s, _) = app_hide(&t, &ca, json!({"workspace": b.id, "hidden": true})).await;
    assert_eq!(s, 200);
    t.set_rights(&anna.id, &[&a.id]).await;
    assert_eq!(my_places(&t, &ca).await, vec![(a.id.clone(), true)]);
    t.set_rights(&anna.id, &[&a.id, &b.id]).await;
    assert_eq!(my_places(&t, &ca).await, list(true, false));

    let (s, _) = app_hide(&t, &ca, json!({"workspace": a.id, "hidden": false})).await;
    assert_eq!(s, 200);
    assert_eq!(my_places(&t, &ca).await, list(false, false));

    // nothing is left of a workspace or a person that is gone
    for ws in [&a, &b] {
        let (s, _) = app_hide(&t, &ca, json!({"workspace": ws.id, "hidden": true})).await;
        assert_eq!(s, 200);
    }
    let left = || -> i64 {
        t.app
            .db
            .lock()
            .unwrap()
            .query_row("SELECT COUNT(*) FROM person_hidden", [], |r| r.get(0))
            .unwrap()
    };
    assert_eq!(left(), 2);
    let (s, v) = t
        .admin_json("DELETE", &format!("/admin/api/workspaces/{}", b.id), None)
        .await;
    assert!(s < 300, "{s} {v}");
    assert_eq!(left(), 1);
    let (s, v) = t
        .admin_json("DELETE", &format!("/admin/api/people/{}", anna.id), None)
        .await;
    assert!(s < 300, "{s} {v}");
    assert_eq!(left(), 0);
}

#[tokio::test]
async fn hide_on_the_phone_is_for_the_person_and_apart_from_mute() {
    let t = start().await;
    let (a, b) = (t.add_ws("Alpha").await, t.add_ws("Beta").await);
    let p = t.pair_phone(&[&a, &b]).await;
    let me = t.person_of(&p.0);
    let path = format!("/v1/phone/workspaces/{}", a.id);
    let (s, v) = t
        .phone(&p, "PATCH", &path, Some(json!({"muted_until": "forever"})))
        .await;
    assert_eq!((s, &v["hidden"]), (200, &json!(false)), "{v}");
    let (s, v) = t
        .phone(&p, "PATCH", &path, Some(json!({"hidden": true})))
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(v["hidden"], true);
    assert_eq!(
        v["muted_until"], "forever",
        "hidden alone never touches the mute"
    );
    let (s, v) = t
        .phone(&p, "PATCH", &path, Some(json!({"muted_until": null})))
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(
        (&v["hidden"], &v["muted_until"]),
        (&json!(true), &Value::Null)
    );
    // a bad mute beside it changes nothing
    let (s, _) = t
        .phone(
            &p,
            "PATCH",
            &path,
            Some(json!({"hidden": false, "muted_until": "tomorrow"})),
        )
        .await;
    assert_eq!(s, 422);
    // still on the phone's list (so its chats and pushes are as before), marked
    let (s, v) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(s, 200);
    let got: Vec<(&str, bool)> = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| (i["id"].as_str().unwrap(), i["hidden"].as_bool().unwrap()))
        .collect();
    assert_eq!(got, vec![(a.id.as_str(), true), (b.id.as_str(), false)]);
    // a right that is gone: the workspace is no longer on the phone's list
    t.set_rights(&me, &[&b.id]).await;
    let (s, _) = t
        .phone(&p, "PATCH", &path, Some(json!({"hidden": false})))
        .await;
    assert_eq!(s, 404);
}

#[tokio::test]
async fn hidden_is_one_list_on_the_dashboard_your_workspaces_and_the_phone() {
    let t = start().await;
    let (a, b) = (t.add_ws("Alpha").await, t.add_ws("Beta").await);
    let anna = person(&t, "Anna", rights(&[(&a, "member"), (&b, "owner")])).await;
    let ck = sign_in(&t, &anna).await;
    let phone = t.pair_phone(&[&a, &b]).await;
    // Anna's phone, and her live sign-in on Beta's dashboard
    let hid = {
        let c = t.app.db.lock().unwrap();
        c.execute(
            "UPDATE phones SET person_id=?1 WHERE id=?2",
            [&anna.id, &phone.0],
        )
        .unwrap();
        let gen: i64 = c
            .query_row("SELECT gen FROM people WHERE id=?1", [&anna.id], |r| {
                r.get(0)
            })
            .unwrap();
        orch_relay::places::new_handover(&c, &b.id, &anna.id, gen).unwrap()
    };
    let path = format!("/v1/phone/workspaces/{}", a.id);
    // each place changes it in turn; the other two (and itself) read the same afterwards
    for (from, hidden) in [
        ("web", true),
        ("dashboard", false),
        ("phone", true),
        ("web", false),
        ("phone", true),
        ("dashboard", false),
    ] {
        let s = match from {
            "web" => {
                app_hide(&t, &ck, json!({"workspace": a.id, "hidden": hidden}))
                    .await
                    .0
            }
            "phone" => {
                t.phone(&phone, "PATCH", &path, Some(json!({ "hidden": hidden })))
                    .await
                    .0
            }
            _ => {
                let body = json!({"handover": hid, "workspace": a.id, "hidden": hidden});
                t.call(&b, "POST", "/v1/signin/places/hidden", Some(body))
                    .await
                    .0
            }
        };
        assert_eq!(s, 200, "{from}");
        let want = vec![(a.id.clone(), hidden), (b.id.clone(), false)];
        assert_eq!(my_places(&t, &ck).await, want, "web, after {from}");
        let (_, dash) = t
            .call(
                &b,
                "POST",
                "/v1/signin/places",
                Some(json!({ "handover": hid })),
            )
            .await;
        let (_, ph) = t.phone(&phone, "GET", "/v1/phone/workspaces", None).await;
        for (name, v) in [("dashboard", dash), ("phone", ph)] {
            let got: Vec<(String, bool)> = v["items"]
                .as_array()
                .unwrap()
                .iter()
                .map(|i| {
                    (
                        i["id"].as_str().unwrap().to_string(),
                        i["hidden"].as_bool().unwrap(),
                    )
                })
                .collect();
            assert_eq!(got, want, "{name}, after {from}");
        }
    }
}
