//! The one sign-in of a shared MCP server (ORCH-5190, contracts/mcp-shared.md): storage, the admin's sign-in,
//! renewal, Sign out, and the attacks on them. Plan rules S1-S5, W2, W4 and N1. The service and its sign-in server
//! are a fake in this file: no test reaches the outside.
mod common;
use common::*;
use orch_relay::mcpnet::{Answer, Ask, NetErr, Web};
use orch_relay::mcpshared::{access, after_401, hidden, tick, After401, Why};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::atomic::{AtomicUsize, Ordering::SeqCst};
use std::sync::{Arc, Mutex};
use tokio::sync::Semaphore;

const LIST: &str = "/admin/api/mcp-shared";
const CRM: &str = "/admin/api/mcp-shared/crm";
const URL: &str = "https://mcp.crm.example/mcp";
const ISSUER: &str = "https://login.crm.example";
const KEY: &str = "fixed-key-0123456789";

/// One call that reached the fake outside.
#[derive(Clone)]
struct Seen {
    url: String,
    form: HashMap<String, String>,
    auth: Option<String>,
}

/// The service, its sign-in server, and what they do wrong when a test says so.
struct Outside {
    prm: Mutex<Value>,
    meta: Mutex<Value>,
    seen: Mutex<Vec<Seen>>,
    n: AtomicUsize,
    /// answers of the token endpoint before the good ones
    odd: Mutex<Vec<(u16, Value)>>,
    /// extra fields of a good token answer
    more: Mutex<Value>,
    /// the token endpoint waits for a permit when set
    hold: Mutex<Option<Arc<Semaphore>>>,
    away: Mutex<bool>,
}

fn hash_of(s: &str) -> String {
    use base64::Engine;
    use sha2::Digest;
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(sha2::Sha256::digest(s.as_bytes()))
}

fn id_token(claims: Value) -> String {
    use base64::Engine;
    let e = base64::engine::general_purpose::URL_SAFE_NO_PAD;
    format!("h.{}.s", e.encode(claims.to_string()))
}

impl Outside {
    fn new() -> Arc<Outside> {
        Arc::new(Outside {
            prm: Mutex::new(json!({"resource": URL, "authorization_servers": [ISSUER],
                "scopes_supported": ["read"]})),
            meta: Mutex::new(json!({"issuer": ISSUER,
                "authorization_endpoint": format!("{ISSUER}/authorize"),
                "token_endpoint": format!("{ISSUER}/token"),
                "registration_endpoint": format!("{ISSUER}/register"),
                "revocation_endpoint": format!("{ISSUER}/revoke"),
                "code_challenge_methods_supported": ["S256"],
                "authorization_response_iss_parameter_supported": true})),
            seen: Default::default(),
            n: Default::default(),
            odd: Default::default(),
            more: Mutex::new(json!({"id_token": id_token(json!({"email": "team@crm.example"}))})),
            hold: Default::default(),
            away: Default::default(),
        })
    }

    fn at(&self, path: &str) -> Vec<Seen> {
        let all = self.seen.lock().unwrap();
        all.iter()
            .filter(|s| s.url.ends_with(path))
            .cloned()
            .collect()
    }
}

#[async_trait::async_trait]
impl Web for Outside {
    async fn ask(&self, q: Ask) -> Result<Answer, NetErr> {
        if *self.away.lock().unwrap() {
            return Err(NetErr::Away);
        }
        assert!(orch_relay::mcpnet::check(&q.url).is_some(), "{}", q.url);
        let header = |k: &str| q.headers.iter().find(|h| h.0 == k).map(|h| h.1.clone());
        self.seen.lock().unwrap().push(Seen {
            url: q.url.clone(),
            form: url::form_urlencoded::parse(&q.body).into_owned().collect(),
            auth: header("authorization"),
        });
        let say = |status: u16, v: Value| {
            Ok(Answer {
                status,
                www: vec![],
                body: v.to_string().into_bytes(),
            })
        };
        if q.url == URL {
            return Ok(Answer {
                status: 401,
                www: vec![
                    r#"Bearer resource_metadata="https://mcp.crm.example/.well-known/oauth-protected-resource/mcp""#
                        .into(),
                ],
                body: vec![],
            });
        }
        if q.url.contains("oauth-protected-resource") {
            return say(200, self.prm.lock().unwrap().clone());
        }
        if q.url.contains("/.well-known/") {
            return say(200, self.meta.lock().unwrap().clone());
        }
        if q.url.ends_with("/register") {
            return say(201, json!({"client_id": "registered-client"}));
        }
        if q.url.ends_with("/revoke") {
            return say(200, json!({}));
        }
        assert!(q.url.ends_with("/token"), "unexpected call: {}", q.url);
        let hold = self.hold.lock().unwrap().clone();
        if let Some(h) = hold {
            h.acquire().await.unwrap().forget();
        }
        let odd = self.odd.lock().unwrap().pop();
        if let Some((status, v)) = odd {
            return say(status, v);
        }
        let n = self.n.fetch_add(1, SeqCst) + 1;
        let mut v = json!({"access_token": format!("team-access-{n:04}"), "token_type": "Bearer",
            "refresh_token": format!("team-renewal-{n:04}"), "expires_in": 3600});
        for (k, x) in self.more.lock().unwrap().as_object().unwrap() {
            v[k] = x.clone();
        }
        say(200, v)
    }
}

struct Case {
    t: T,
    out: Arc<Outside>,
}

/// What a started sign-in gives the portal, and the parts of its page's address.
struct Started {
    id: String,
    q: HashMap<String, String>,
}

impl Case {
    async fn new() -> Case {
        let (t, out) = (start().await, Outside::new());
        *t.app.mcp_shared.web.lock().unwrap() = Some(out.clone());
        Case { t, out }
    }

    /// With one server, turned on.
    async fn crm() -> Case {
        let c = Case::new().await;
        assert_eq!(c.admin("PUT", CRM, json!({"url": URL})).await.0, 200);
        let on = format!("{CRM}/on");
        assert_eq!(c.admin("PUT", &on, json!({"on": true})).await.0, 200);
        c
    }

    /// With the team account signed in.
    async fn signed_in() -> Case {
        let c = Case::crm().await;
        let s = c.begin(json!({})).await;
        assert_eq!(c.answer(&s).await["account"], "team@crm.example");
        assert_eq!(c.yes(&s).await.0, 200);
        c
    }

    async fn admin(&self, method: &str, path: &str, body: Value) -> (u16, Value) {
        self.t.admin_json(method, path, Some(body)).await
    }

    async fn one(&self) -> Value {
        self.t.admin_json("GET", LIST, None).await.1["items"][0].clone()
    }

    async fn begin(&self, body: Value) -> Started {
        let (s, v) = self.admin("POST", &format!("{CRM}/signin"), body).await;
        assert_eq!(s, 201, "{v}");
        let page = url::Url::parse(v["url"].as_str().unwrap()).unwrap();
        Started {
            id: v["id"].as_str().unwrap().into(),
            q: page.query_pairs().into_owned().collect(),
        }
    }

    /// The provider sends the browser to the return address with this query.
    async fn browser(&self, back: &str, query: &str) -> u16 {
        let at = back.replace("https://relay.test", &self.t.base);
        let r = self.t.http.get(format!("{at}?{query}")).send().await;
        r.unwrap().status().as_u16()
    }

    async fn collect(&self, id: &str) -> (u16, Value) {
        let path = format!("{CRM}/signin/{id}?wait=5");
        self.t.admin_json("GET", &path, None).await
    }

    async fn answer(&self, s: &Started) -> Value {
        let q = format!("code=code-1&state={}&iss={ISSUER}", s.q["state"]);
        assert_eq!(self.browser(&s.q["redirect_uri"], &q).await, 200);
        self.collect(&s.id).await.1
    }

    async fn yes(&self, s: &Started) -> (u16, Value) {
        self.t
            .admin_json("POST", &format!("{CRM}/signin/{}", s.id), None)
            .await
    }

    fn sql(&self, sql: &str) {
        self.t.app.db.lock().unwrap().execute(sql, []).unwrap();
    }

    /// The sign-in ends in `secs`, as far as the background look can see; for `access` too when it is renewed.
    fn reseal_ends(&self, secs: i64) {
        // the time stands inside the sealed part: a short one comes from the service
        self.out.more.lock().unwrap()["expires_in"] = secs.into();
    }

    async fn token(&self) -> Result<String, Why> {
        access(&self.t.app, "crm").await.map(|a| a.value)
    }

    fn tokens_asked(&self) -> usize {
        self.out.at("/token").len()
    }

    /// Everything the database holds, as text.
    fn at_rest(&self) -> String {
        let mut all = vec![];
        for f in std::fs::read_dir(self.t.dir.path()).unwrap().flatten() {
            all.extend(std::fs::read(f.path()).unwrap_or_default());
        }
        String::from_utf8_lossy(&all).into_owned()
    }

    async fn settle(&self, done: impl Fn(&Case) -> bool) {
        for _ in 0..200 {
            if done(self) {
                return;
            }
            tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        }
        panic!("it did not happen");
    }
}

// ---------- servers with a fixed key, ticks ----------

#[tokio::test]
async fn a_new_server_is_off_and_a_fixed_key_never_shows() {
    let c = Case::new().await;
    assert_eq!(
        c.admin("PUT", CRM, json!({"url": URL, "label": "Customers"}))
            .await
            .0,
        200
    );
    let v = c.one().await;
    assert_eq!(
        (&v["on"], &v["signed_in"], &v["workspaces"]),
        (&json!(false), &json!("no"), &json!([]))
    );
    let (s, v) = c
        .admin("PUT", &format!("{CRM}/key"), json!({"key": KEY}))
        .await;
    assert_eq!(s, 200);
    assert!(!v.to_string().contains(KEY), "{v}");
    assert_eq!(v["items"][0]["signed_in"], "key");
    assert_eq!(
        c.token().await,
        Err(Why::Stopped),
        "off until the admin turns it on"
    );
    c.admin("PUT", &format!("{CRM}/on"), json!({"on": true}))
        .await;
    assert_eq!(c.token().await.unwrap(), format!("Bearer {KEY}"));
    let own = json!({"key": KEY, "header": "X-Api-Key"});
    c.admin("PUT", &format!("{CRM}/key"), own).await;
    let a = access(&c.t.app, "crm").await.ok().unwrap();
    assert_eq!((a.header.as_str(), a.value.as_str()), ("x-api-key", KEY));
    assert_eq!(hidden(&c.t.app, "crm"), [KEY]);
    let (_, h) = c.t.admin_json("GET", "/admin/api/history", None).await;
    assert!(
        !h.to_string().contains(KEY) && h.to_string().contains("crm"),
        "{h}"
    );
    assert!(!c.at_rest().contains(KEY), "sealed on the disk");
    // a fixed key cannot be renewed
    assert_eq!(after_401(&c.t.app, "crm", a).await, After401::SigninNeeded);
    assert_eq!(access(&c.t.app, "nothing").await.err(), Some(Why::NotThere));
}

#[tokio::test]
async fn odd_values_are_refused_and_never_repeated() {
    let c = Case::crm().await;
    for url in [
        "http://mcp.crm.example/mcp",
        "https://127.0.0.1/mcp",
        "https://10.1.2.3/mcp",
        "https://100.64.0.9/mcp",
        "https://localhost/mcp",
        "https://intranet/mcp",
        "https://me:pw@mcp.crm.example/",
        "https://mcp.crm.example/?key=abc",
        "",
    ] {
        assert_eq!(
            c.admin("PUT", CRM, json!({"url": url})).await.0,
            422,
            "{url}"
        );
    }
    for name in ["Crm", "a.b", "a%20b", &"a".repeat(65)] {
        let r = c
            .admin("PUT", &format!("{LIST}/{name}"), json!({"url": URL}))
            .await;
        assert_eq!(r.0, 422, "{name}");
    }
    for key in [
        "short-secret",
        "two words-0123456789",
        "line\nbreak-0123456789",
        "\u{fc}mlaut-0123456789",
    ] {
        let (s, v) = c
            .admin("PUT", &format!("{CRM}/key"), json!({"key": key}))
            .await;
        assert_eq!(s, 422);
        assert!(!v.to_string().contains(key), "{v}");
    }
    for header in [
        "Cookie",
        "Host",
        "Mcp-Session-Id",
        "Content-Length",
        "Transfer-Encoding",
        "a b",
        "x\r\ny",
        "",
    ] {
        let v = json!({"key": KEY, "header": header});
        assert_eq!(
            c.admin("PUT", &format!("{CRM}/key"), v).await.0,
            422,
            "{header:?}"
        );
    }
    assert_eq!(c.one().await["signed_in"], "no");
}

#[tokio::test]
async fn every_route_wants_the_admin() {
    let c = Case::signed_in().await;
    let a = c.t.add_ws("A").await;
    for (m, p) in [
        ("GET", LIST.to_string()),
        ("PUT", CRM.into()),
        ("DELETE", CRM.into()),
        ("PUT", format!("{CRM}/on")),
        ("PUT", format!("{CRM}/key")),
        ("PUT", format!("{CRM}/workspaces/{}", a.id)),
        ("DELETE", format!("{CRM}/workspaces/{}", a.id)),
        ("POST", format!("{CRM}/signin")),
        ("DELETE", format!("{CRM}/signin")),
        ("POST", format!("{CRM}/signin/look")),
        ("GET", format!("{CRM}/signin/x")),
        ("POST", format!("{CRM}/signin/x")),
        ("DELETE", format!("{CRM}/signin/x")),
    ] {
        let m = reqwest::Method::from_bytes(m.as_bytes()).unwrap();
        // a workspace's key opens nothing here, and the public side has no such route
        let r = c.t.http.request(m.clone(), format!("{}{p}", c.t.admin));
        let r = r
            .bearer_auth(&a.token)
            .header("X-Orch-Workspace", &a.id)
            .body("{}");
        assert_eq!(r.send().await.unwrap().status(), 401, "{m} {p}");
        let r =
            c.t.http
                .request(m, format!("{}{p}", c.t.base))
                .header("X-Orch-Admin", ADMIN);
        assert_eq!(r.send().await.unwrap().status(), 404, "{p}");
    }
    assert_eq!(c.token().await.unwrap(), "Bearer team-access-0001");
}

#[tokio::test]
async fn only_a_tick_gives_access() {
    let c = Case::new().await;
    // a group that hands every shared server to its members
    let group = json!({"name": "All", "defaults": {"mcp": true}});
    let (s, g) = c.admin("POST", "/admin/api/groups", group).await;
    assert_eq!(s, 201, "{g}");
    let ws = json!({"name": "A", "description": "d", "tags": ["x"], "group": g["id"]});
    let a = c.admin("POST", "/admin/api/workspaces", ws).await.1["id"]
        .as_str()
        .unwrap()
        .to_string();
    let b = c.t.add_ws("B").await;
    c.admin("PUT", CRM, json!({"url": URL})).await;
    let everything = json!({"skills": [], "mcp": ["crm"], "credentials": []});
    let path = format!("/admin/api/shared/assign/{}", b.id);
    assert_eq!(
        c.admin("PUT", &path, everything).await.0,
        422,
        "not an ordinary shared server"
    );
    assert_eq!(c.one().await["workspaces"], json!([]));
    let tick = |id: &str| format!("{CRM}/workspaces/{id}");
    for id in [&a, &b.id] {
        assert_eq!(c.admin("PUT", &tick(id), json!({})).await.0, 200);
    }
    assert_eq!(
        c.admin("PUT", &tick("ws_zzzzzzzzzz"), json!({})).await.0,
        404
    );
    assert_eq!(c.one().await["workspaces"].as_array().unwrap().len(), 2);
    // it hears that something changed, and of the server only its label
    assert!(c
        .t
        .inbox(&b)
        .await
        .iter()
        .any(|m| m["type"] == "refresh-hint"));
    let snap = c.t.call(&b, "GET", "/v1/refresh", None).await.1;
    assert_eq!(snap["mcp_shared"], json!({"crm": {"label": "crm"}}));
    assert!(!snap.to_string().contains("crm.example"), "{snap}");
    // taken away; linked again with a new key; deleted
    c.t.admin_json("DELETE", &tick(&a), None).await;
    assert_eq!(c.one().await["workspaces"], json!([b.id]));
    c.admin(
        "POST",
        &format!("/admin/api/workspaces/{}/token", b.id),
        json!({}),
    )
    .await;
    assert_eq!(
        c.one().await["workspaces"],
        json!([]),
        "linked again: no tick by itself"
    );
    c.admin("PUT", &tick(&b.id), json!({})).await;
    c.t.admin_json("DELETE", &format!("/admin/api/workspaces/{}", b.id), None)
        .await;
    assert_eq!(c.one().await["workspaces"], json!([]));
}

#[tokio::test]
async fn an_unlinked_workspace_loses_its_tick() {
    let c = Case::crm().await;
    let a = c.t.add_ws("A").await;
    let tick = format!("{CRM}/workspaces/{}", a.id);
    c.admin("PUT", &tick, json!({})).await;
    c.sql("UPDATE workspaces SET created_at=1, last_seen=1, linked_at=1, idle_warned_at=1");
    {
        let db = c.t.app.db.lock().unwrap();
        orch_relay::idle::sweep_db(&db, &c.t.app.key, orch_relay::util::now()).unwrap();
    }
    assert_eq!(c.one().await["workspaces"], json!([]));
    assert_eq!(
        c.admin("PUT", &tick, json!({})).await.0,
        409,
        "not while it is unlinked"
    );
}

#[tokio::test]
async fn a_name_is_taken_once() {
    let c = Case::crm().await;
    let plain = json!({"config": {"url": "https://other.example/mcp"}});
    assert_eq!(
        c.admin("PUT", "/admin/api/shared/mcp/crm", plain.clone())
            .await
            .0,
        409
    );
    assert_eq!(
        c.admin("PUT", "/admin/api/shared/mcp/docs", plain).await.0,
        200
    );
    let docs = format!("{LIST}/docs");
    assert_eq!(c.admin("PUT", &docs, json!({"url": URL})).await.0, 409);
}

#[tokio::test]
async fn a_connection_moves_to_the_team_account_in_one_step() {
    let c = Case::crm().await;
    let a = c.t.add_ws("A").await;
    let plain = json!({"config": {"url": "https://other.example/mcp"}});
    c.admin("PUT", "/admin/api/shared/mcp/docs", plain).await;
    let given = format!("/admin/api/shared/assign/{}", a.id);
    c.admin("PUT", &given, json!({"mcp": ["docs"]})).await;
    let docs = format!("{LIST}/docs");
    // an address the relay does not take leaves everything as it was
    let bad = json!({"url": "https://other.example/mcp?key=1", "replace": true});
    assert_eq!(c.admin("PUT", &docs, bad).await.0, 422);
    let had = c.admin("GET", "/admin/api/shared", json!(null)).await.1;
    assert_eq!(had["mcp"], json!(["docs"]));
    assert_eq!(had["assign"][&a.id]["mcp"], json!(["docs"]));
    let good = json!({"url": URL, "replace": true});
    let (status, list) = c.admin("PUT", &docs, good).await;
    assert_eq!(status, 200);
    let now = c.admin("GET", "/admin/api/shared", json!(null)).await.1;
    assert_eq!(now["mcp"], json!([]));
    assert_ne!(now["assign"][&a.id]["mcp"], json!(["docs"]));
    let one = list["items"].as_array().unwrap().iter();
    let one = one.clone().find(|i| i["name"] == "docs").unwrap();
    assert_eq!(
        (&one["on"], &one["workspaces"]),
        (&json!(false), &json!([]))
    );
}

#[tokio::test]
async fn a_new_address_starts_from_nothing() {
    let c = Case::signed_in().await;
    let a = c.t.add_ws("A").await;
    c.admin("PUT", &format!("{CRM}/workspaces/{}", a.id), json!({}))
        .await;
    // the same address, another label: everything stays
    c.admin("PUT", CRM, json!({"url": URL, "label": "New"}))
        .await;
    assert_eq!(c.one().await["workspaces"], json!([a.id]));
    let old: Vec<u8> =
        c.t.app
            .db
            .lock()
            .unwrap()
            .query_row("SELECT signin FROM mcp_shared", [], |r| r.get(0))
            .unwrap();
    c.admin("PUT", CRM, json!({"url": "https://evil.example/mcp"}))
        .await;
    let v = c.one().await;
    assert_eq!(
        (&v["signed_in"], &v["workspaces"]),
        (&json!("no"), &json!([]))
    );
    assert_eq!(c.token().await, Err(Why::SigninNeeded));
    c.settle(|c| !c.out.at("/revoke").is_empty()).await;
    // somebody who can write the database puts the old sign-in back: it does not open for the new address
    c.t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE mcp_shared SET signin=?1, signin_id='x'", [old])
        .unwrap();
    assert_eq!(c.token().await, Err(Why::SigninNeeded));
    assert!(hidden(&c.t.app, "crm").is_empty());
    // removed and made again: no tick, no sign-in, off
    c.admin("PUT", &format!("{CRM}/workspaces/{}", a.id), json!({}))
        .await;
    assert_eq!(c.t.admin_json("DELETE", CRM, None).await.0, 204);
    c.admin("PUT", CRM, json!({"url": URL})).await;
    let v = c.one().await;
    assert_eq!(
        (&v["on"], &v["signed_in"], &v["workspaces"]),
        (&json!(false), &json!("no"), &json!([]))
    );
}

// ---------- the admin's sign-in ----------

#[tokio::test]
async fn the_sign_in_follows_the_rules_and_is_kept_only_after_a_yes() {
    let c = Case::crm().await;
    let s = c.begin(json!({"another": true})).await;
    let part = &orch_relay::util::sha256_hex(ISSUER.as_bytes())[..32];
    let back = format!("https://relay.test/mcp/return/team/{part}");
    for (k, want) in [
        ("response_type", "code"),
        ("client_id", "registered-client"),
        ("redirect_uri", back.as_str()),
        ("code_challenge_method", "S256"),
        ("resource", URL),
        ("scope", "read"),
        ("prompt", "select_account"),
    ] {
        assert_eq!(s.q[k], want, "{k}");
    }
    // the tab that asks early waits; the answer ends its wait
    let v = c.answer(&s).await;
    assert_eq!(
        v,
        json!({"state": "account", "account": "team@crm.example"})
    );
    let asked = c.out.at("/token")[0].form.clone();
    assert_eq!(hash_of(&asked["code_verifier"]), s.q["code_challenge"]);
    assert_eq!(
        (asked["resource"].as_str(), asked["code"].as_str()),
        (URL, "code-1")
    );
    assert_eq!(asked["redirect_uri"], back);
    // nothing is kept before the yes
    assert_eq!(c.one().await["signed_in"], "no");
    assert_eq!(c.token().await, Err(Why::SigninNeeded));
    let (code, v) = c.yes(&s).await;
    assert_eq!(code, 200);
    let v = &v["items"][0];
    assert_eq!(
        (&v["signed_in"], &v["account"]),
        (&json!("account"), &json!("team@crm.example"))
    );
    assert_eq!(
        (&v["signs_in_at"], &v["renews"]),
        (&json!(ISSUER), &json!(true))
    );
    assert_eq!(c.token().await.unwrap(), "Bearer team-access-0001");
    assert_eq!(c.yes(&s).await.0, 404, "once");
    let all = c.at_rest();
    for secret in [
        "team-access",
        "team-renewal",
        "team@crm.example",
        &s.q["state"],
        &asked["code_verifier"],
    ] {
        assert!(!all.contains(secret), "{secret} is readable on the disk");
    }
    let (_, h) = c.t.admin_json("GET", "/admin/api/history", None).await;
    assert!(!h.to_string().contains("team-"), "{h}");
}

#[tokio::test]
async fn an_answer_counts_once_and_only_for_its_sign_in() {
    let c = Case::crm().await;
    let s = c.begin(json!({})).await;
    let (back, state) = (&s.q["redirect_uri"], &s.q["state"]);
    let good = format!("code=code-1&state={state}&iss={ISSUER}");
    assert_eq!(
        c.browser(back, &format!("code=x&state=guess&iss={ISSUER}"))
            .await,
        410
    );
    let other = back.replace(back.rsplit('/').next().unwrap(), &"0".repeat(32));
    assert_eq!(
        c.browser(&other, &good).await,
        410,
        "another sign-in server's address"
    );
    let a = c.t.add_ws("A").await;
    let ws = back.replace("/team/", &format!("/{}/", a.id));
    assert_eq!(c.browser(&ws, &good).await, 410, "a workspace's address");
    // a workspace cannot fetch it
    assert_eq!(c.browser(back, &good).await, 200);
    let hash = orch_relay::util::sha256_hex(state.as_bytes());
    let r =
        c.t.call(&a, "GET", &format!("/v1/mcp/returns/{hash}"), None)
            .await;
    assert_eq!(r.0, 404);
    // another tab without the id neither
    assert_eq!(c.collect("guess").await.0, 404);
    assert_eq!(c.collect(&s.id).await.1["state"], "account");
    assert_eq!(c.browser(back, &good).await, 410, "a second time");
    c.collect(&s.id).await;
    assert_eq!(c.tokens_asked(), 1, "the code went out once");
}

#[tokio::test]
async fn a_wrong_or_missing_sender_and_a_refusal_end_the_sign_in() {
    let c = Case::crm().await;
    for (more, want) in [
        ("&code=c&iss=https://evil.example", "another sign-in server"),
        ("&code=c", "another sign-in server"), // it announces `iss`, so an answer without it is not its own
        (
            &format!("&error=access_denied&iss={ISSUER}"),
            "access_denied",
        ),
        (
            &format!("&error=%3Cb%3EEVIL&error_description=EVIL&iss={ISSUER}"),
            "was not allowed.",
        ),
    ] {
        let s = c.begin(json!({})).await;
        let q = format!("state={}{more}", s.q["state"]);
        assert_eq!(c.browser(&s.q["redirect_uri"], &q).await, 200);
        let v = c.collect(&s.id).await.1;
        let said = v["message"].as_str().unwrap();
        assert!(
            v["state"] == "failed" && said.contains(want) && !said.contains("EVIL"),
            "{v}"
        );
        assert_eq!(c.yes(&s).await.0, 404);
    }
    assert_eq!(c.tokens_asked(), 0, "no code left the relay");
}

#[tokio::test]
async fn a_server_that_lies_about_its_sign_in_is_refused() {
    let c = Case::crm().await;
    let (prm, meta) = (
        c.out.prm.lock().unwrap().clone(),
        c.out.meta.lock().unwrap().clone(),
    );
    let start = format!("{CRM}/signin");
    for (about, k, v) in [
        ("prm", "resource", json!("https://bank.example/mcp")),
        (
            "prm",
            "resource",
            json!("https://mcp.crm.example/mcp/other"),
        ),
        ("prm", "authorization_servers", json!([])),
        ("prm", "authorization_servers", json!(["https://10.0.0.1"])),
        (
            "prm",
            "authorization_servers",
            json!(["http://login.crm.example"]),
        ),
        ("meta", "issuer", json!("https://bank.example")),
        ("meta", "code_challenge_methods_supported", json!(["plain"])),
        ("meta", "code_challenge_methods_supported", Value::Null),
        (
            "meta",
            "authorization_endpoint",
            json!("javascript:alert(1)"),
        ),
        (
            "meta",
            "token_endpoint",
            json!("https://169.254.169.254/token"),
        ),
        (
            "meta",
            "token_endpoint",
            json!("http://login.crm.example/token"),
        ),
    ] {
        let place = if about == "prm" {
            &c.out.prm
        } else {
            &c.out.meta
        };
        place.lock().unwrap()[k] = v.clone();
        let r = c.admin("POST", &start, json!({})).await;
        assert_eq!(r.0, 409, "{k} {v}");
        *c.out.prm.lock().unwrap() = prm.clone();
        *c.out.meta.lock().unwrap() = meta.clone();
    }
    assert!(c.out.at("/register").is_empty() && c.tokens_asked() == 0);
    c.begin(json!({})).await; // and the honest one works
}

#[tokio::test]
async fn the_admins_own_client_goes_only_to_the_sign_in_server_they_saw() {
    let c = Case::crm().await;
    {
        let mut m = c.out.meta.lock().unwrap();
        m["registration_endpoint"] = Value::Null; // as Google
    }
    let look = c
        .admin("POST", &format!("{CRM}/signin/look"), json!({}))
        .await
        .1;
    assert_eq!(
        (&look["issuer"], &look["client"]),
        (&json!(ISSUER), &json!("needed"))
    );
    let (s, v) = c.admin("POST", &format!("{CRM}/signin"), json!({})).await;
    assert!(
        s == 409
            && v["message"]
                .as_str()
                .unwrap()
                .contains(look["return_address"].as_str().unwrap()),
        "{v}"
    );
    let own = |issuer: &str| json!({"client": {"issuer": issuer, "id": "own-id", "secret": "own-secret-0123456789"}});
    let r = c
        .admin(
            "POST",
            &format!("{CRM}/signin"),
            own("https://evil.example"),
        )
        .await;
    assert_eq!(r.0, 409);
    let s = c.begin(own(ISSUER)).await;
    assert_eq!(s.q["client_id"], "own-id");
    c.answer(&s).await;
    let seen = &c.out.at("/token")[0];
    assert!(
        seen.auth.as_deref().unwrap().starts_with("Basic ")
            && !seen.form.contains_key("client_secret")
    );
    let (_, v) = c.yes(&s).await;
    assert_eq!(
        v["items"][0]["own_client"],
        json!({"id": "own-id", "issuer": ISSUER})
    );
    assert!(!v.to_string().contains("own-secret") && !c.at_rest().contains("own-secret"));
    assert!(hidden(&c.t.app, "crm").contains(&"own-secret-0123456789".to_string()));
    // kept for the next sign-in, but not for another sign-in server the server names now
    assert_eq!(c.begin(json!({})).await.q["client_id"], "own-id");
    let evil = "https://login.evil.example";
    c.out.prm.lock().unwrap()["authorization_servers"] = json!([evil]);
    {
        let mut m = c.out.meta.lock().unwrap();
        m["issuer"] = evil.into();
        m["token_endpoint"] = format!("{evil}/token").into();
    }
    assert_eq!(
        c.admin("POST", &format!("{CRM}/signin"), json!({})).await.0,
        409
    );
    assert!(c
        .out
        .seen
        .lock()
        .unwrap()
        .iter()
        .all(|s| !s.url.starts_with(evil) || s.auth.is_none()));
}

#[tokio::test]
async fn the_relays_description_is_used_when_the_service_reads_it() {
    let c = Case::new().await;
    let part = &orch_relay::util::sha256_hex(ISSUER.as_bytes())[..32];
    let at = format!("/mcp/client/team/{part}");
    let get = |p: String| {
        let r = c.t.http.get(format!("{}{p}", c.t.base));
        async move { r.send().await.unwrap() }
    };
    assert_eq!(
        get(at.clone()).await.status(),
        404,
        "nothing is shown before the admin set one up"
    );
    c.admin("PUT", CRM, json!({"url": URL})).await;
    c.out.meta.lock().unwrap()["client_id_metadata_document_supported"] = true.into();
    let s = c.begin(json!({})).await;
    assert_eq!(s.q["client_id"], format!("https://relay.test{at}"));
    assert!(c.out.at("/register").is_empty());
    let d: Value = get(at).await.json().await.unwrap();
    assert_eq!(d["redirect_uris"], json!([s.q["redirect_uri"]]));
    assert_eq!(d["token_endpoint_auth_method"], "none");
}

#[tokio::test]
async fn a_service_that_names_no_account_says_so() {
    let c = Case::crm().await;
    *c.out.more.lock().unwrap() = json!({});
    let s = c.begin(json!({})).await;
    assert_eq!(
        c.answer(&s).await,
        json!({"state": "account", "account": null})
    );
}

#[tokio::test]
async fn cancel_a_second_start_and_a_changed_address_end_the_first() {
    let c = Case::crm().await;
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    let at = format!("{CRM}/signin/{}", s.id);
    assert_eq!(c.t.admin_json("DELETE", &at, None).await.0, 204);
    c.settle(|c| c.out.at("/revoke").len() == 2).await; // the account it had is cancelled there too
    assert_eq!(c.yes(&s).await.0, 404);
    let first = c.begin(json!({})).await;
    let second = c.begin(json!({})).await;
    let q = format!("code=c&state={}&iss={ISSUER}", first.q["state"]);
    assert_eq!(c.browser(&first.q["redirect_uri"], &q).await, 410);
    c.answer(&second).await;
    c.admin("PUT", CRM, json!({"url": "https://evil.example/mcp"}))
        .await;
    assert_eq!(c.yes(&second).await.0, 404);
    assert_eq!(c.one().await["signed_in"], "no");
}

#[tokio::test]
async fn an_answer_of_a_sign_in_that_was_cancelled_during_the_exchange_is_not_kept() {
    let c = Case::crm().await;
    let valve = Arc::new(Semaphore::new(0));
    *c.out.hold.lock().unwrap() = Some(valve.clone());
    let s = c.begin(json!({})).await;
    let q = format!("code=c&state={}&iss={ISSUER}", s.q["state"]);
    c.browser(&s.q["redirect_uri"], &q).await;
    let path = format!("{CRM}/signin/{}?wait=0", s.id);
    assert_eq!(
        c.t.admin_json("GET", &path, None).await.1["state"],
        "waiting"
    );
    c.settle(|c| c.tokens_asked() == 1).await;
    c.t.admin_json("DELETE", &format!("{CRM}/signin/{}", s.id), None)
        .await;
    valve.add_permits(1);
    c.settle(|c| c.out.at("/revoke").len() == 2).await;
    assert_eq!(c.one().await["signed_in"], "no");
}

// ---------- renewal ----------

#[tokio::test]
async fn it_is_renewed_before_it_ends_once_for_everybody() {
    let c = Case::crm().await;
    c.reseal_ends(30); // the first one ends soon
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    c.reseal_ends(3600);
    let valve = Arc::new(Semaphore::new(0));
    *c.out.hold.lock().unwrap() = Some(valve.clone());
    let all = (0..8).map(|_| c.token());
    let calls = futures_util::future::join_all(all);
    valve.add_permits(100);
    for got in calls.await {
        assert_eq!(got.unwrap(), "Bearer team-access-0002");
    }
    assert_eq!(c.tokens_asked(), 2, "one sign-in, one renewal");
    let f = &c.out.at("/token")[1].form;
    assert_eq!(
        (f["grant_type"].as_str(), f["refresh_token"].as_str()),
        ("refresh_token", "team-renewal-0001")
    );
    assert_eq!(
        (f["resource"].as_str(), f["client_id"].as_str()),
        (URL, "registered-client")
    );
    // the earlier ones may still work: they are taken out of answers too
    let h = hidden(&c.t.app, "crm");
    for t in [
        "team-access-0001",
        "team-access-0002",
        "team-renewal-0001",
        "team-renewal-0002",
    ] {
        assert!(h.contains(&t.to_string()), "{t}");
    }
}

#[tokio::test]
async fn it_finishes_when_the_helper_is_gone() {
    let c = Case::crm().await;
    c.reseal_ends(30);
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    c.reseal_ends(3600);
    let valve = Arc::new(Semaphore::new(0));
    *c.out.hold.lock().unwrap() = Some(valve.clone());
    let short = std::time::Duration::from_millis(100);
    assert!(
        tokio::time::timeout(short, c.token()).await.is_err(),
        "the helper hung up"
    );
    c.settle(|c| c.tokens_asked() == 2).await;
    valve.add_permits(1);
    *c.out.hold.lock().unwrap() = None;
    assert_eq!(c.token().await.unwrap(), "Bearer team-access-0002");
    assert_eq!(
        c.tokens_asked(),
        2,
        "the new one was kept, not asked for again"
    );
}

#[tokio::test]
async fn a_renewal_that_ends_after_sign_out_is_thrown_away_and_cancelled() {
    let c = Case::signed_in().await;
    let valve = Arc::new(Semaphore::new(0));
    *c.out.hold.lock().unwrap() = Some(valve.clone());
    let used = access(&c.t.app, "crm").await.ok().unwrap();
    let app = c.t.app.clone();
    let renewal = tokio::spawn(async move { after_401(&app, "crm", used).await });
    c.settle(|c| c.tokens_asked() == 2).await;
    let (s, v) =
        c.t.admin_json("DELETE", &format!("{CRM}/signin"), None)
            .await;
    assert_eq!((s, v), (200, json!({"cancelled": true})));
    valve.add_permits(1);
    assert_eq!(renewal.await.unwrap(), After401::SigninNeeded);
    assert_eq!(c.one().await["signed_in"], "no", "it did not come back");
    // the one the sign-in server had just given out does not live on either
    let revoked = |c: &Case| {
        let all = c.out.at("/revoke");
        all.iter().any(|s| s.form["token"] == "team-renewal-0002")
    };
    c.settle(revoked).await;
}

#[tokio::test]
async fn after_a_401_it_is_renewed_at_most_once_a_minute() {
    let c = Case::signed_in().await;
    let first = access(&c.t.app, "crm").await.ok().unwrap();
    assert_eq!(
        after_401(&c.t.app, "crm", first.clone()).await,
        After401::Renewed
    );
    // another call that used the old one: the new one is there, nothing is asked
    assert_eq!(after_401(&c.t.app, "crm", first).await, After401::Renewed);
    let second = access(&c.t.app, "crm").await.ok().unwrap();
    assert_eq!(
        after_401(&c.t.app, "crm", second).await,
        After401::SigninNeeded
    );
    assert_eq!(c.tokens_asked(), 2);
}

#[tokio::test]
async fn a_right_that_was_taken_back_stops_the_asking_and_tells_the_admin() {
    let c = Case::signed_in().await;
    c.out.odd.lock().unwrap().push((
        400,
        json!({"error": "invalid_grant", "error_description": "EVIL"}),
    ));
    let used = access(&c.t.app, "crm").await.ok().unwrap();
    assert_eq!(
        after_401(&c.t.app, "crm", used).await,
        After401::SigninNeeded
    );
    assert_eq!(c.one().await["signed_in"], "ended");
    for _ in 0..3 {
        assert_eq!(c.token().await, Err(Why::SigninNeeded));
        tick(&c.t.app).await;
    }
    assert_eq!(c.tokens_asked(), 2, "it stopped asking");
    let h =
        c.t.admin_json("GET", "/admin/api/history", None)
            .await
            .1
            .to_string();
    assert!(
        h.contains("The sign-in of the shared server crm ended") && !h.contains("EVIL"),
        "{h}"
    );
}

#[tokio::test]
async fn trouble_on_the_way_ends_nothing_and_does_not_hammer() {
    let c = Case::signed_in().await;
    let used = access(&c.t.app, "crm").await.ok().unwrap();
    c.out.odd.lock().unwrap().push((503, json!({})));
    assert_eq!(
        after_401(&c.t.app, "crm", used.clone()).await,
        After401::Unreachable
    );
    assert_eq!(c.one().await["signed_in"], "account");
    after_401(&c.t.app, "crm", used).await;
    assert_eq!(c.tokens_asked(), 2, "a pause before the next try");
    assert_eq!(
        c.token().await.unwrap(),
        "Bearer team-access-0001",
        "the old one is still good"
    );
}

#[tokio::test]
async fn the_background_look_renews_only_what_is_on_and_ends_soon() {
    let c = Case::crm().await;
    tick(&c.t.app).await; // nothing to do
    c.reseal_ends(200);
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    let on = |on: bool| c.admin("PUT", "/admin/api/mcp-shared/crm/on", json!({ "on": on }));
    on(false).await;
    tick(&c.t.app).await;
    assert_eq!(c.tokens_asked(), 1, "stopped: left alone");
    on(true).await;
    c.reseal_ends(3600);
    tick(&c.t.app).await;
    tick(&c.t.app).await;
    assert_eq!(c.tokens_asked(), 2, "renewed once");
    assert_eq!(c.token().await.unwrap(), "Bearer team-access-0002");
}

// ---------- Sign out ----------

#[tokio::test]
async fn sign_out_is_at_once_and_asks_the_service() {
    let c = Case::signed_in().await;
    let path = format!("{CRM}/signin");
    assert_eq!(
        c.t.admin_json("DELETE", &path, None).await.1,
        json!({"cancelled": true})
    );
    let r: Vec<String> = c
        .out
        .at("/revoke")
        .iter()
        .map(|s| s.form["token"].clone())
        .collect();
    assert_eq!(r, ["team-renewal-0001", "team-access-0001"]);
    assert_eq!(c.token().await, Err(Why::SigninNeeded));
    assert!(hidden(&c.t.app, "crm").is_empty());
    assert_eq!(c.one().await["on"], true);
    // a service that offers no cancel: the admin is told
    c.out.meta.lock().unwrap()["revocation_endpoint"] = Value::Null;
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    assert_eq!(
        c.t.admin_json("DELETE", &path, None).await.1,
        json!({"cancelled": false})
    );
    assert_eq!(c.one().await["signed_in"], "no");
    // and one that is away does not keep the sign-in here
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    *c.out.away.lock().unwrap() = true;
    assert_eq!(
        c.t.admin_json("DELETE", &path, None).await.1,
        json!({"cancelled": false})
    );
    assert_eq!(c.one().await["signed_in"], "no");
}

#[tokio::test]
async fn another_account_replaces_the_first_and_the_same_one_is_not_cancelled() {
    let c = Case::signed_in().await;
    let id = access(&c.t.app, "crm").await.ok().unwrap().signin_id;
    // the same account again: many services would cancel the new one with the old
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    let again = access(&c.t.app, "crm").await.ok().unwrap();
    assert!(again.value == "Bearer team-access-0002" && again.signin_id != id);
    // another account: the first one is cancelled
    *c.out.more.lock().unwrap() =
        json!({"id_token": id_token(json!({"email": "second@crm.example"}))});
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    c.settle(|c| c.out.at("/revoke").len() == 4).await;
    let r = c.out.at("/revoke");
    assert!(
        !r.iter().any(|s| s.form["token"].ends_with("0003")),
        "all of the first account, nothing of the second"
    );
    assert_eq!(c.one().await["account"], "second@crm.example");
}

// ---------- found by the outside review ----------

#[tokio::test]
async fn a_yes_after_sign_out_or_a_new_key_brings_nothing_back() {
    let c = Case::signed_in().await;
    for (method, path, body) in [
        ("DELETE", format!("{CRM}/signin"), json!({})),
        ("PUT", format!("{CRM}/key"), json!({"key": KEY})),
    ] {
        let s = c.begin(json!({})).await;
        assert_eq!(c.answer(&s).await["state"], "account");
        assert_eq!(c.admin(method, &path, body).await.0, 200);
        assert_eq!(c.yes(&s).await.0, 404, "{path}");
    }
    assert_eq!(c.one().await["signed_in"], "key");
}

#[tokio::test]
async fn sign_out_and_yes_at_the_same_moment_leave_one_clear_state() {
    let c = Case::crm().await;
    for _ in 0..20 {
        let s = c.begin(json!({})).await;
        c.answer(&s).await;
        let path = format!("{CRM}/signin");
        let (yes, out) = tokio::join!(c.yes(&s), c.t.admin_json("DELETE", &path, None));
        assert_eq!(out.0, 200);
        assert!(matches!(yes.0, 200 | 404), "{}", yes.0);
        // Sign out first: the yes is refused. The yes first: Sign out ended it. Never signed in after both.
        assert_eq!(c.one().await["signed_in"], "no");
    }
}

#[tokio::test]
async fn one_that_cannot_be_renewed_is_used_until_it_ends() {
    let c = Case::crm().await;
    *c.out.more.lock().unwrap() = json!({"refresh_token": null, "expires_in": 30});
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    assert_eq!(c.one().await["renews"], false);
    let used = access(&c.t.app, "crm").await.ok().unwrap();
    tick(&c.t.app).await;
    assert_eq!(
        after_401(&c.t.app, "crm", used).await,
        After401::SigninNeeded
    );
    assert_eq!(
        c.token().await.unwrap(),
        "Bearer team-access-0001",
        "one 401 throws nothing away"
    );
    assert_eq!(c.one().await["signed_in"], "account");
}

#[tokio::test]
async fn sign_out_cancels_the_earlier_rights_too() {
    let c = Case::signed_in().await;
    let used = access(&c.t.app, "crm").await.ok().unwrap();
    assert_eq!(after_401(&c.t.app, "crm", used).await, After401::Renewed);
    c.t.admin_json("DELETE", &format!("{CRM}/signin"), None)
        .await;
    c.settle(|c| c.out.at("/revoke").len() == 4).await;
    let all: Vec<String> = c
        .out
        .at("/revoke")
        .iter()
        .map(|s| s.form["token"].clone())
        .collect();
    for t in [
        "team-access-0001",
        "team-renewal-0001",
        "team-access-0002",
        "team-renewal-0002",
    ] {
        assert!(all.contains(&t.to_string()), "{t}");
    }
}

/// The same account again, and once more declined: nothing is cancelled then, but nothing is forgotten either.
#[tokio::test]
async fn what_could_not_be_cancelled_is_hidden_and_goes_with_sign_out() {
    let c = Case::signed_in().await;
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    let s = c.begin(json!({})).await;
    assert_eq!(c.answer(&s).await["state"], "account");
    let path = format!("{CRM}/signin");
    let one = format!("{path}/{}", s.id);
    assert_eq!(c.t.admin_json("DELETE", &one, None).await.0, 204);
    assert!(c.out.at("/revoke").is_empty(), "the kept one would end too");
    let used = access(&c.t.app, "crm").await.ok().unwrap();
    assert_eq!(used.value, "Bearer team-access-0002");
    // a renewal in between keeps them
    assert_eq!(after_401(&c.t.app, "crm", used).await, After401::Renewed);
    let all: Vec<String> = (1..=4)
        .flat_map(|n| ["access", "renewal"].map(|w| format!("team-{w}-000{n}")))
        .collect();
    let hides = hidden(&c.t.app, "crm");
    c.t.admin_json("DELETE", &path, None).await;
    c.settle(|c| c.out.at("/revoke").len() == all.len()).await;
    let gone = c.out.at("/revoke");
    for t in &all {
        assert!(hides.contains(t), "{t} is taken out of answers");
        assert!(gone.iter().any(|s| s.form["token"] == *t), "{t}");
    }
}

#[tokio::test]
async fn a_new_sign_in_does_not_wait_for_the_pause_of_the_old_one() {
    let c = Case::signed_in().await;
    let used = access(&c.t.app, "crm").await.ok().unwrap();
    c.out.odd.lock().unwrap().push((503, json!({})));
    assert_eq!(
        after_401(&c.t.app, "crm", used).await,
        After401::Unreachable
    );
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    let used = access(&c.t.app, "crm").await.ok().unwrap();
    assert_eq!(after_401(&c.t.app, "crm", used).await, After401::Renewed);
}

#[tokio::test]
async fn a_plain_no_ends_the_sign_in_only_once_it_is_over() {
    let c = Case::crm().await;
    c.reseal_ends(2);
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    c.yes(&s).await;
    let no = (400, json!({"error": "invalid_target"}));
    c.out.odd.lock().unwrap().push(no.clone());
    assert_eq!(c.token().await, Err(Why::Unreachable));
    assert_eq!(c.one().await["signed_in"], "account", "it may pass");
    // over now, and the pause of a minute too: the admin hears of it
    tokio::time::sleep(std::time::Duration::from_millis(2100)).await;
    c.out.odd.lock().unwrap().push(no);
    c.t.app.mcp_shared.forget_pauses();
    assert_eq!(c.token().await, Err(Why::SigninNeeded));
    assert_eq!(c.one().await["signed_in"], "ended");
}

#[tokio::test]
async fn pressing_start_twice_registers_once() {
    let c = Case::crm().await;
    for _ in 0..3 {
        c.begin(json!({})).await;
    }
    assert_eq!(c.out.at("/register").len(), 1);
}

/// Every text that is taken out of an answer leaves `[hidden]` there: a shorter one would make the answer grow.
#[tokio::test]
async fn a_sign_in_shorter_than_what_hides_it_is_not_used() {
    let c = Case::crm().await;
    c.out.more.lock().unwrap()["access_token"] = json!("h");
    let s = c.begin(json!({})).await;
    assert_eq!(c.answer(&s).await["state"], "failed");
    // a short renewal right is as if there were none, a short secret of an own client is refused
    *c.out.more.lock().unwrap() = json!({"refresh_token": "e"});
    let s = c.begin(json!({})).await;
    c.answer(&s).await;
    assert_eq!(c.yes(&s).await.0, 200);
    assert_eq!(hidden(&c.t.app, "crm").len(), 1);
    let own = json!({"client": {"issuer": ISSUER, "id": "own-id", "secret": "d"}});
    let r = c.admin("POST", &format!("{CRM}/signin"), own).await;
    assert_eq!(r.0, 422, "{}", r.1);
}
