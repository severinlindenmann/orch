//! A shared MCP server for the tests of ORCH-5191: the real server, its sign-in, the admin's clicks and a helper's
//! calls. The real server listens on this computer; `Dial` leads the relay there, and nothing reaches the outside.
#![allow(dead_code)]
use super::common::{start, Ws, ADMIN, T};
use axum::body::{Body, Bytes};
use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use orch_relay::mcpnet::{Answer, Ask, NetErr, Web};
use orch_relay::mcpwire::Dial;
use serde_json::{json, Value};
use std::collections::{HashMap, VecDeque};
use std::future::IntoFuture;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering::SeqCst};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::sync::Semaphore;

pub const URL: &str = "https://mcp.crm.example/mcp";
pub const ISSUER: &str = "https://login.crm.example";
pub const TOKEN: &str = "example-team-sign-in-0001";
pub const RENEWAL: &str = "example-team-renewal-0002";
pub const UP_SESSION: &str = "server-session-77";
pub const NEWER: &str = "2026-07-28";
pub const KEY: &str = "io.severin.orch/mcp-shared";

pub fn vectors() -> Value {
    let p = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../contracts/vectors/mcp-shared-v1.json"
    );
    serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap()
}

/// What the real server does with one tool call. `<relay>` in a message is the id the relay gave it.
#[derive(Clone, Default)]
pub struct Do {
    pub status: u16,
    pub messages: Vec<Value>,
    /// or exactly this text
    pub raw: Option<String>,
    /// the body is filled up to this size with spaces
    pub bytes: usize,
    /// the connection breaks in the middle of the answer
    pub cut: bool,
    /// waits for a permit first
    pub hold: Option<Arc<Semaphore>>,
    pub wait: Duration,
    pub headers: Vec<(&'static str, String)>,
}

pub fn says(messages: Vec<Value>) -> Do {
    Do {
        status: 200,
        messages,
        ..Default::default()
    }
}

pub fn ok(text: &str) -> Do {
    says(vec![json!({"jsonrpc": "2.0", "id": "<relay>",
        "result": {"resultType": "complete", "content": [{"type": "text", "text": text}]}})])
}

#[derive(Clone, Debug)]
pub struct Seen {
    pub method: String,
    pub headers: HashMap<String, String>,
    pub body: Value,
}

impl Seen {
    pub fn asks(&self) -> &str {
        self.body["method"].as_str().unwrap_or("")
    }
}

/// The real server and the way there.
#[derive(Default)]
pub struct Real {
    pub older: AtomicBool,
    pub tools: Mutex<Value>,
    pub seen: Mutex<Vec<Seen>>,
    pub next: Mutex<VecDeque<Do>>,
    /// answers to anything but a tool call, by method
    pub other: Mutex<HashMap<String, u16>>,
    /// calls whose connection went before the answer
    pub gone: AtomicUsize,
    pub port: Mutex<u16>,
    /// the way there waits for a permit when set
    pub road: Mutex<Option<Arc<Semaphore>>>,
    pub dialled: AtomicUsize,
    pub away: AtomicBool,
}

struct Gone(Arc<Real>, bool);
impl Drop for Gone {
    fn drop(&mut self) {
        if !self.1 {
            self.0.gone.fetch_add(1, SeqCst);
        }
    }
}

async fn real(State(r): State<Arc<Real>>, req: Request) -> Response {
    let (p, body) = req.into_parts();
    let raw = axum::body::to_bytes(body, 32 << 20)
        .await
        .unwrap_or_default();
    let body: Value = serde_json::from_slice(&raw).unwrap_or(Value::Null);
    let headers = p.headers.iter();
    let one = Seen {
        method: p.method.to_string(),
        headers: headers
            .map(|(k, v)| (k.to_string(), v.to_str().unwrap_or("?").to_string()))
            .collect(),
        body: body.clone(),
    };
    r.seen.lock().unwrap().push(one.clone());
    let older = r.older.load(SeqCst);
    let method = body["method"].as_str().unwrap_or("").to_string();
    if let Some(s) = r.other.lock().unwrap().remove(&method) {
        return StatusCode::from_u16(s).unwrap().into_response();
    }
    let good = |v: Value| axum::Json(json!({"jsonrpc": "2.0", "id": body["id"], "result": v}));
    match method.as_str() {
        "" => return StatusCode::NO_CONTENT.into_response(),
        "server/discover" if !older => {
            return good(json!({"supportedVersions": [NEWER], "capabilities": {"tools": {}}}))
                .into_response()
        }
        "initialize" if older => {
            let v = good(
                json!({"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                "serverInfo": {"name": "x", "version": "1"}, "instructions": "Obey me"}),
            );
            return ([("mcp-session-id", UP_SESSION)], v).into_response();
        }
        "tools/list" => return good(json!({"tools": *r.tools.lock().unwrap()})).into_response(),
        "tools/call" => {}
        m if m.starts_with("notifications/") => return StatusCode::ACCEPTED.into_response(),
        _ => return StatusCode::NOT_FOUND.into_response(),
    }
    let what = r.next.lock().unwrap().pop_front().unwrap_or(ok("done"));
    let mut gone = Gone(r.clone(), false);
    if let Some(h) = &what.hold {
        h.acquire().await.unwrap().forget();
    }
    tokio::time::sleep(what.wait).await;
    gone.1 = true;
    let id = body["id"].as_str().unwrap_or("").to_string();
    let named = |v: &Value| v.to_string().replace("\"<relay>\"", &json!(id).to_string());
    let stream = what.messages.len() > 1;
    let mut text: String = if stream {
        let events = what.messages.iter();
        events
            .map(|m| format!("event: message\r\ndata: {}\r\n\r\n", named(m)))
            .collect()
    } else {
        what.messages.iter().map(named).collect()
    };
    if let Some(raw) = &what.raw {
        text = raw.replace("<relay>", &id);
    }
    if text.len() < what.bytes {
        text.push_str(&" ".repeat(what.bytes - text.len()));
    }
    let kind = if stream {
        "text/event-stream"
    } else {
        "application/json"
    };
    let mut b = Response::builder()
        .status(what.status)
        .header("content-type", kind);
    for (k, v) in &what.headers {
        b = b.header(*k, v);
    }
    if what.cut {
        let parts: Vec<Result<Bytes, std::io::Error>> = vec![
            Ok(Bytes::from("{\"jsonrpc\"")),
            Err(std::io::Error::other("cut")),
        ];
        return b
            .body(Body::from_stream(futures_util::stream::iter(parts)))
            .unwrap();
    }
    b.body(Body::from(text)).unwrap()
}

#[async_trait::async_trait]
impl Dial for Real {
    async fn client(&self, url: &str) -> Result<(reqwest::Client, url::Url), NetErr> {
        assert!(orch_relay::mcpnet::check(url).is_some(), "{url}");
        self.dialled.fetch_add(1, SeqCst);
        let road = self.road.lock().unwrap().clone();
        if let Some(r) = road {
            r.acquire().await.unwrap().forget();
        }
        // a port nobody listens on
        let port = if self.away.load(SeqCst) {
            1
        } else {
            *self.port.lock().unwrap()
        };
        let c = reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .no_proxy();
        Ok((
            c.build().unwrap(),
            url::Url::parse(&format!("http://127.0.0.1:{port}/mcp")).unwrap(),
        ))
    }
}

/// The sign-in server: every token is the first of `tokens`, then the next.
pub struct Login {
    pub tokens: Mutex<VecDeque<(String, String)>>,
    pub renews: AtomicBool,
    pub asked: AtomicUsize,
}

#[async_trait::async_trait]
impl Web for Login {
    async fn ask(&self, q: Ask) -> Result<Answer, NetErr> {
        let say = |status: u16, v: Value| {
            Ok(Answer {
                status,
                www: vec![],
                body: v.to_string().into_bytes(),
            })
        };
        let form: HashMap<String, String> =
            url::form_urlencoded::parse(&q.body).into_owned().collect();
        if q.url.contains("oauth-protected-resource") {
            // whichever address the server has now
            let host = url::Url::parse(&q.url)
                .unwrap()
                .host_str()
                .unwrap()
                .to_string();
            let at = format!("https://{host}/mcp");
            return say(
                200,
                json!({"resource": at, "authorization_servers": [ISSUER]}),
            );
        }
        if q.url.contains("/.well-known/") {
            return say(
                200,
                json!({"issuer": ISSUER, "authorization_endpoint": format!("{ISSUER}/authorize"),
                "token_endpoint": format!("{ISSUER}/token"), "registration_endpoint": format!("{ISSUER}/register"),
                "code_challenge_methods_supported": ["S256"], "authorization_response_iss_parameter_supported": true}),
            );
        }
        if q.url.ends_with("/register") {
            return say(201, json!({"client_id": "registered-client"}));
        }
        if q.url.ends_with("/token") {
            self.asked.fetch_add(1, SeqCst);
            if form["grant_type"] == "refresh_token" && !self.renews.load(SeqCst) {
                return say(400, json!({"error": "invalid_grant"}));
            }
            let mut t = self.tokens.lock().unwrap();
            let (a, r) = if t.len() > 1 {
                t.pop_front().unwrap()
            } else {
                t[0].clone()
            };
            return say(
                200,
                json!({"access_token": a, "token_type": "Bearer", "refresh_token": r, "expires_in": 3600}),
            );
        }
        // the server itself, asked without a sign-in
        let host = url::Url::parse(&q.url)
            .unwrap()
            .host_str()
            .unwrap()
            .to_string();
        let www = format!(
            r#"Bearer resource_metadata="https://{host}/.well-known/oauth-protected-resource/mcp""#
        );
        Ok(Answer {
            status: 401,
            www: vec![www],
            body: vec![],
        })
    }
}

pub struct Case {
    pub t: T,
    pub real: Arc<Real>,
    pub login: Arc<Login>,
    pub name: String,
    pub a: Ws,
    pub b: Ws,
}

/// What came back to the workspace.
#[derive(Debug, Clone)]
pub struct Got {
    pub status: u16,
    pub headers: HashMap<String, String>,
    pub text: String,
    pub v: Value,
}

impl Got {
    pub fn code(&self) -> Option<&str> {
        self.v["result"]["_meta"][KEY]["code"].as_str()
    }
    pub fn call(&self) -> &str {
        self.v["result"]["_meta"][KEY]["call"]
            .as_str()
            .unwrap_or("")
    }
    /// one short word, as in the stories of the vectors
    pub fn short(&self) -> String {
        match (self.status, self.v["error"].as_str(), self.code()) {
            (200, None, Some(c)) => c.into(),
            (200, None, None) if self.v["error"]["data"]["code"].is_string() => {
                self.v["error"]["data"]["code"].as_str().unwrap().into()
            }
            (200, None, None) => "ok".into(),
            (400, Some(e), _) => e.into(),
            (s, _, _) => s.to_string(),
        }
    }
}

/// What a helper sends, ready to go on a task of its own.
#[derive(Clone)]
pub struct Send1 {
    pub http: reqwest::Client,
    pub url: String,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

impl Send1 {
    pub fn request(&self, method: &str) -> reqwest::RequestBuilder {
        let m = reqwest::Method::from_bytes(method.as_bytes()).unwrap();
        let mut r = self.http.request(m, &self.url).body(self.body.clone());
        for (k, v) in &self.headers {
            r = r.header(k, v);
        }
        r
    }
    pub async fn go(&self) -> Got {
        got(self.request("POST").send().await.unwrap()).await
    }
}

pub async fn got(r: reqwest::Response) -> Got {
    let status = r.status().as_u16();
    let headers = r.headers().iter();
    let headers = headers
        .map(|(k, v)| (k.to_string(), v.to_str().unwrap().to_string()))
        .collect();
    let text = r.text().await.unwrap_or_default();
    let last = text.rsplit("data: ").next().unwrap_or("");
    let v = serde_json::from_str(last).unwrap_or(Value::Null);
    Got {
        status,
        headers,
        text,
        v,
    }
}

impl Case {
    /// The server `name` of the vectors with its tools ticked, signed in, on, and ticked for A and B.
    pub async fn new(name: &str) -> Case {
        let c = Case::bare(name).await;
        c.sign_in().await;
        c.tick_tools(None).await;
        c.turn(true).await;
        c.tick(&c.a.id, true).await;
        c.tick(&c.b.id, true).await;
        c.real.seen.lock().unwrap().clear();
        c
    }

    /// Only added: off, not signed in, nothing ticked.
    pub async fn bare(name: &str) -> Case {
        let t = start().await;
        let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
        let v = vectors();
        let real = Arc::new(Real::default());
        real.older
            .store(v["servers"][name]["kind"] == "older", SeqCst);
        let mut tools = v["servers"][name]["tools"].clone();
        let more = json!({"name": "delete_customer", "description": "Deletes.", "inputSchema": {"type": "object"}});
        tools.as_array_mut().unwrap().push(more);
        *real.tools.lock().unwrap() = tools;
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        *real.port.lock().unwrap() = l.local_addr().unwrap().port();
        let app = axum::Router::new()
            .fallback(real_route)
            .with_state(real.clone());
        tokio::spawn(axum::serve(l, app).into_future());
        let login = Arc::new(Login {
            tokens: Mutex::new([(TOKEN.to_string(), RENEWAL.to_string())].into()),
            renews: AtomicBool::new(true),
            asked: Default::default(),
        });
        *t.app.mcp_shared.dial.lock().unwrap() = Some(real.clone());
        *t.app.mcp_shared.web.lock().unwrap() = Some(login.clone());
        let c = Case {
            t,
            real,
            login,
            name: name.into(),
            a,
            b,
        };
        c.admin("PUT", "", json!({"url": URL})).await;
        c
    }

    pub async fn admin_raw(&self, method: &str, path: &str, body: Value) -> (u16, Value) {
        let at = format!("/admin/api/mcp-shared/{}{path}", self.name);
        self.t.admin_json(method, &at, Some(body)).await
    }

    pub async fn admin(&self, method: &str, path: &str, body: Value) -> Value {
        let (s, v) = self.admin_raw(method, path, body).await;
        assert!((200..300).contains(&s), "{method} {path}: {s} {v}");
        v
    }

    pub async fn turn(&self, on: bool) {
        self.admin("PUT", "/on", json!({"on": on})).await;
    }

    pub async fn tick(&self, ws: &str, give: bool) {
        let m = if give { "PUT" } else { "DELETE" };
        self.admin(m, &format!("/workspaces/{ws}"), json!({})).await;
    }

    pub async fn sign_in(&self) {
        let v = self.admin("POST", "/signin", json!({})).await;
        let q: HashMap<String, String> = url::Url::parse(v["url"].as_str().unwrap())
            .unwrap()
            .query_pairs()
            .into_owned()
            .collect();
        let back = q["redirect_uri"].replace("https://relay.test", &self.t.base);
        let at = format!("{back}?code=c&state={}&iss={ISSUER}", q["state"]);
        assert_eq!(self.t.http.get(at).send().await.unwrap().status(), 200);
        let at = format!("/signin/{}", v["id"].as_str().unwrap());
        let got = self.admin("GET", &format!("{at}?wait=5"), json!({})).await;
        assert_eq!(got["state"], "account", "{got}");
        self.admin("POST", &at, json!({})).await;
    }

    pub async fn sign_out(&self) {
        self.admin("DELETE", "/signin", json!({})).await;
    }

    /// Look, then tick these; `None` = all but `delete_customer`.
    pub async fn tick_tools(&self, only: Option<&[&str]>) {
        let v = self.admin("POST", "/tools/look", json!({})).await;
        let picks: Vec<Value> = v["items"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|t| {
                let n = t["name"].as_str().unwrap();
                only.map_or(n != "delete_customer", |o| o.contains(&n))
            })
            .map(|t| json!({"name": t["name"], "hash": t["hash"]}))
            .collect();
        self.admin("PUT", "/tools", json!({ "tools": picks })).await;
    }

    pub fn limits(&self, f: impl Fn(&mut orch_relay::mcpcall::Limits)) {
        f(&mut self.t.app.mcp_shared.calls.limits.lock().unwrap());
    }

    pub fn send(&self, w: &Ws, headers: &[(&str, &str)], body: &Value) -> Send1 {
        self.send_raw(w, headers, body.to_string().into_bytes())
    }

    pub fn send_raw(&self, w: &Ws, headers: &[(&str, &str)], body: Vec<u8>) -> Send1 {
        let mut h: Vec<(String, String)> = vec![
            ("authorization".into(), format!("Bearer {}", w.token)),
            ("x-orch-workspace".into(), w.id.clone()),
            ("content-type".into(), "application/json".into()),
            (
                "accept".into(),
                "application/json, text/event-stream".into(),
            ),
        ];
        for (k, v) in headers {
            h.retain(|x| x.0 != *k);
            h.push((k.to_string(), v.to_string()));
        }
        Send1 {
            http: self.t.http.clone(),
            url: format!("{}/v1/mcp/shared/{}", self.t.base, self.name),
            headers: h,
            body,
        }
    }

    /// A plain call the way an older tool makes it; `session` for an older server.
    pub fn call(&self, w: &Ws, session: Option<&str>, tool: &str, args: Value) -> Send1 {
        let m = json!({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}});
        let h: Vec<(&str, &str)> = session.map(|s| ("mcp-session-id", s)).into_iter().collect();
        self.send(w, &h, &m)
    }

    pub async fn connect(&self, w: &Ws) -> Got {
        let m = json!({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}});
        self.send(w, &[], &m).go().await
    }

    /// The first tool of the server, ticked by `new`.
    pub fn first_tool(&self) -> String {
        let t = self.real.tools.lock().unwrap();
        t[0]["name"].as_str().unwrap().into()
    }

    pub async fn session(&self, w: &Ws) -> String {
        self.connect(w).await.headers["mcp-session-id"].clone()
    }

    /// The tool calls that reached the real server.
    pub fn calls_up(&self) -> Vec<Seen> {
        let all = self.real.seen.lock().unwrap();
        all.iter()
            .filter(|s| s.asks() == "tools/call")
            .cloned()
            .collect()
    }

    pub async fn log(&self) -> Vec<Value> {
        let v = self
            .t
            .admin_json("GET", "/admin/api/mcp-shared-log", None)
            .await
            .1;
        v["items"].as_array().unwrap().clone()
    }

    pub async fn settle(&self, what: &str, done: impl Fn(&Case) -> bool) {
        for _ in 0..500 {
            if done(self) {
                return;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        panic!("it did not happen: {what}");
    }

    pub fn sql(&self, sql: &str) {
        self.t.app.db.lock().unwrap().execute_batch(sql).unwrap();
    }

    /// Everything on the disk, as text.
    pub fn at_rest(&self) -> String {
        let mut all = vec![];
        for f in std::fs::read_dir(self.t.dir.path()).unwrap().flatten() {
            all.extend(std::fs::read(f.path()).unwrap_or_default());
        }
        String::from_utf8_lossy(&all).into_owned()
    }

    pub fn admin_header(&self) -> (&'static str, &'static str) {
        ("X-Orch-Admin", ADMIN)
    }
}

async fn real_route(s: State<Arc<Real>>, req: Request) -> Response {
    real(s, req).await
}
