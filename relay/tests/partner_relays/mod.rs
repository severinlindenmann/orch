//! Two throwaway relays in one process, for the relay partner tests (partners_deliver.rs, partners_links.rs).
#![allow(dead_code)]
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use ed25519_dalek::SigningKey;
use orch_relay::fed;
use orch_relay::fedwire as w;
use orch_relay::push::FakePusher;
use orch_relay::relaycard;
use orch_relay::state::{App, AppState, Config};
use rand::Rng;
use serde_json::{json, Value};
use std::future::IntoFuture;
use std::sync::Arc;

pub const ADMIN: &str = "admin-token-for-tests-0123456789abcdef";

pub struct Relay {
    pub base: String,
    pub admin: String,
    pub app: AppState,
    _dir: Option<tempfile::TempDir>,
    /// the public server's task, so a test can take this relay off the network and bring it back
    public: std::sync::Mutex<Option<tokio::task::JoinHandle<()>>>,
}

/// Each test relay gets a port no earlier relay of this test process had: the relay's caller caps are counted
/// per relay address for the whole process (`fed_gate`), so a reused port inherited the refused calls of an
/// earlier test's relay and its hello came back `rate_limited` (develop run 49335953363, ORCH-4138).
pub async fn bind() -> tokio::net::TcpListener {
    static USED: std::sync::Mutex<Vec<u16>> = std::sync::Mutex::new(Vec::new());
    loop {
        let p = rand::thread_rng().gen_range(20000..21000);
        {
            let mut used = USED.lock().unwrap_or_else(|e| e.into_inner());
            if used.contains(&p) {
                continue;
            }
            used.push(p);
        }
        if let Ok(l) = tokio::net::TcpListener::bind(("127.0.0.1", p)).await {
            return l;
        }
    }
}

pub async fn relay_in(dir: &std::path::Path, keep: Option<tempfile::TempDir>) -> Relay {
    // Test relays only: cards and calls on http://127.0.0.1:<port>.
    std::env::set_var("ORCH_RELAY_TEST_PARTNER_LOOPBACK", "1");
    let (pl, al) = (bind().await, bind().await);
    let base = format!("http://{}", pl.local_addr().unwrap());
    let admin = format!("http://{}", al.local_addr().unwrap());
    let cfg = Config {
        public_listen: String::new(),
        admin_listen: String::new(),
        data_dir: dir.to_path_buf(),
        master_key_file: dir.join("master.key"),
        admin_token: ADMIN.into(),
        public_url: base.clone(),
        install_ref: "develop".into(),
        apns: None,
        update_note: dir.join("update-note.json"),
    };
    let app = App::new(cfg, [7u8; 32], Arc::new(FakePusher::default())).unwrap();
    assert!(
        app.relay_card.lock().unwrap().is_some(),
        "test relay serves a card"
    );
    let public = serve_public(pl, app.clone());
    tokio::spawn(axum::serve(al, orch_relay::admin::router(app.clone())).into_future());
    Relay {
        base,
        admin,
        app,
        _dir: keep,
        public: std::sync::Mutex::new(Some(public)),
    }
}

pub fn serve_public(pl: tokio::net::TcpListener, app: AppState) -> tokio::task::JoinHandle<()> {
    tokio::spawn(async move {
        let _ = axum::serve(
            pl,
            orch_relay::api::router(app)
                .into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .await;
    })
}

pub async fn relay() -> Relay {
    let d = tempfile::tempdir().unwrap();
    let p = d.path().to_path_buf();
    relay_in(&p, Some(d)).await
}

impl Relay {
    pub async fn call(&self, method: &str, path: &str, body: Option<Value>) -> (u16, Value) {
        let m = reqwest::Method::from_bytes(method.as_bytes()).unwrap();
        let mut r = reqwest::Client::new()
            .request(m, format!("{}/admin/api{}", self.admin, path))
            .header("X-Orch-Admin", ADMIN);
        if let Some(b) = body {
            r = r.json(&b);
        }
        let resp = r.send().await.unwrap();
        let s = resp.status().as_u16();
        (s, resp.json().await.unwrap_or(Value::Null))
    }

    pub async fn fed(&self, path: &str, body: &Value) -> (u16, Value) {
        let r = reqwest::Client::new()
            .post(format!("{}{}", self.base, path))
            .json(body)
            .send()
            .await
            .unwrap();
        let s = r.status().as_u16();
        (s, r.json().await.unwrap_or(Value::Null))
    }

    pub async fn invite(&self, label: &str) -> Value {
        let (s, v) = self
            .call("POST", "/partners/invites", Some(json!({"label": label})))
            .await;
        assert_eq!(s, 201, "{v}");
        v
    }

    pub async fn accept(&self, text: &str) -> (u16, Value) {
        self.call("POST", "/partners/accept", Some(json!({"invite": text})))
            .await
    }

    pub async fn list(&self) -> Vec<Value> {
        let (s, v) = self.call("GET", "/partners", None).await;
        assert_eq!(s, 200, "{v}");
        v["items"].as_array().unwrap().clone()
    }

    pub async fn only(&self) -> Value {
        let l = self.list().await;
        assert_eq!(l.len(), 1, "{l:?}");
        l[0].clone()
    }

    pub async fn act(&self, id: &str, action: &str) -> Value {
        let (s, v) = self
            .call("POST", &format!("/partners/{id}/{action}"), None)
            .await;
        assert_eq!(s, 200, "{action}: {v}");
        v
    }

    pub fn code(&self) -> String {
        let c = self.app.db.lock().unwrap();
        match relaycard::load(&c, &self.app.key).unwrap() {
            Some(relaycard::KeyState::Ready(k)) => orch_relay::msgsig::fingerprint(&k.sign_public),
            _ => panic!("no keys"),
        }
    }

    pub fn signer(&self) -> SigningKey {
        let c = self.app.db.lock().unwrap();
        match relaycard::load(&c, &self.app.key).unwrap() {
            Some(relaycard::KeyState::Ready(k)) => k.sign.clone(),
            _ => panic!("no keys"),
        }
    }

    pub fn relay_id(&self) -> String {
        self.app
            .db
            .lock()
            .unwrap()
            .query_row("SELECT v FROM meta WHERE k='relay_id'", [], |r| r.get(0))
            .unwrap()
    }

    /// Off the network: its public address refuses connections.
    pub async fn down(&self) {
        if let Some(h) = self.public.lock().unwrap().take() {
            h.abort();
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }

    /// Back on the same address.
    pub async fn up(&self) {
        let addr = self.base.trim_start_matches("http://").to_string();
        let pl = tokio::net::TcpListener::bind(addr).await.unwrap();
        *self.public.lock().unwrap() = Some(serve_public(pl, self.app.clone()));
    }

    pub fn sql(&self, q: &str) {
        self.app.db.lock().unwrap().execute(q, []).unwrap();
    }
}

/// A invites, B accepts; returns (A's partner id, B's partner id), both waiting.
pub async fn invite_and_accept(a: &Relay, b: &Relay) -> (String, String) {
    let inv = a.invite("Pilatus").await;
    let (s, pb) = b.accept(inv["text"].as_str().unwrap()).await;
    assert_eq!(s, 201, "{pb}");
    let pa = a.only().await;
    (
        pa["id"].as_str().unwrap().into(),
        pb["id"].as_str().unwrap().into(),
    )
}

pub async fn connect(a: &Relay, b: &Relay) -> (String, String) {
    let (ia, ib) = invite_and_accept(a, b).await;
    assert_eq!(a.act(&ia, "confirm").await["told"], true);
    assert_eq!(b.act(&ib, "confirm").await["told"], true);
    (ia, ib)
}

// ------------------------------------------------------------------ helpers of this part

pub const WS_A: &str = "ws_aaaa000001";
pub const WS_B: &str = "ws_bbbb000002";
pub const SECRET_TEXT: &str = "Offer v3 is ready: 41 200 CHF";

impl Relay {
    pub fn keys(&self) -> relaycard::Keys {
        let c = self.app.db.lock().unwrap();
        match relaycard::load(&c, &self.app.key).unwrap() {
            Some(relaycard::KeyState::Ready(k)) => *k,
            _ => panic!("no keys"),
        }
    }

    pub fn authority(&self) -> String {
        w::authority_of(&self.base)
    }

    pub fn count(&self, q: &str) -> i64 {
        self.app
            .db
            .lock()
            .unwrap()
            .query_row(q, [], |r| r.get(0))
            .unwrap()
    }

    pub fn log(&self) -> Vec<Value> {
        let c = self.app.db.lock().unwrap();
        let mut st = c
            .prepare("SELECT dir, type, result, COALESCE(why,''), COALESCE(from_addr,''), COALESCE(to_addr,''), COALESCE(size,0) FROM fed_log ORDER BY seq")
            .unwrap();
        let rows = st
            .query_map([], |r| {
                Ok(json!({"dir": r.get::<_, String>(0)?, "type": r.get::<_, String>(1)?, "result": r.get::<_, String>(2)?,
                    "why": r.get::<_, String>(3)?, "from": r.get::<_, String>(4)?, "to": r.get::<_, String>(5)?,
                    "size": r.get::<_, i64>(6)?}))
            })
            .unwrap()
            .collect::<Result<Vec<_>, _>>()
            .unwrap();
        rows
    }

    pub async fn csv(&self) -> String {
        reqwest::Client::new()
            .get(format!("{}/admin/api/partners/log.csv", self.admin))
            .header("X-Orch-Admin", ADMIN)
            .send()
            .await
            .unwrap()
            .text()
            .await
            .unwrap()
    }
}

/// The signing key of a test workspace.
pub fn ws_key(ws: &str) -> SigningKey {
    use sha2::Digest;
    SigningKey::from_bytes(&sha2::Sha256::digest(ws.as_bytes()).into())
}

/// The token of a test workspace.
pub fn ws_token(ws: &str) -> String {
    format!("orn_token_of_{ws}")
}

pub fn msg_id(n: u32) -> String {
    format!("m_{:0>16}", n)
}

/// What a workspace signs (msgsig v1) for a text.
pub fn signed_text(id: &str, from: &str, to: &str, text: &str) -> Value {
    json!({"v": 1, "id": id, "from": from, "to": to, "type": "text", "created_ms": now_ms(), "origin": "helper",
        "body": {"text": text}})
}

/// The envelope of a message signed by `key`.
pub fn seal_msg(key: &SigningKey, msg: &Value) -> Value {
    use ed25519_dalek::Signer;
    let b = serde_json::to_vec(msg).unwrap();
    let sig = key.sign(&orch_relay::msgsig::signature_input("msg", &b));
    json!({"sig_v": 1, "key_id": orch_relay::msgsig::key_id(key.verifying_key().as_bytes()),
        "signed": URL_SAFE_NO_PAD.encode(&b), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())})
}

impl Relay {
    /// A workspace with this id, its token and its registered signing key.
    pub fn add_ws(&self, id: &str, name: &str) {
        self.app
            .db
            .lock()
            .unwrap()
            .execute(
                "INSERT INTO workspaces(id,name,description,tags,token_hash,created_at,sign_key,sign_key_at)
                 VALUES(?1,?2,'','[]',?3,?4,?5,?4)",
                rusqlite::params![
                    id,
                    name,
                    orch_relay::util::token_hash(&ws_token(id)),
                    now_s(),
                    URL_SAFE_NO_PAD.encode(ws_key(id).verifying_key().as_bytes())
                ],
            )
            .unwrap();
    }

    /// A call of a workspace on the public address.
    pub async fn ws_call(
        &self,
        ws: &str,
        method: &str,
        path: &str,
        b: Option<Value>,
    ) -> (u16, Value) {
        let m = reqwest::Method::from_bytes(method.as_bytes()).unwrap();
        let mut r = reqwest::Client::new()
            .request(m, format!("{}{}", self.base, path))
            .header("X-Orch-Workspace", ws)
            .bearer_auth(ws_token(ws));
        if let Some(b) = b {
            r = r.json(&b);
        }
        let r = r.send().await.unwrap();
        let s = r.status().as_u16();
        (s, r.json().await.unwrap_or(Value::Null))
    }

    /// `from` (a workspace here) sends a signed text; (status, answer, message id).
    pub async fn send(&self, from: &str, to: &str, text: &str) -> (u16, Value, String) {
        let id = orch_relay::util::rand_id("m_", 16);
        let signed = signed_text(&id, from, to, text);
        let m = json!({"schema": "orch.msg/1", "id": id, "from": from, "to": to, "type": "text",
            "created_at": orch_relay::util::fmt_time(now_s()), "body": signed["body"],
            "envelope": seal_msg(&ws_key(from), &signed)});
        let (s, v) = self.ws_call(from, "POST", "/v1/messages", Some(m)).await;
        (s, v, id)
    }

    /// The messages waiting for a workspace here, without the relay's refresh hints.
    pub async fn inbox(&self, ws: &str) -> Vec<Value> {
        let (s, v) = self.ws_call(ws, "GET", "/v1/inbox", None).await;
        assert_eq!(s, 200, "{v}");
        let l = v["messages"]
            .as_array()
            .or(v["items"].as_array())
            .unwrap_or_else(|| panic!("{v}"));
        l.iter()
            .filter(|m| m["type"] != "refresh-hint")
            .cloned()
            .collect()
    }

    pub async fn has(&self, ws: &str, id: &str) -> bool {
        self.inbox(ws).await.iter().any(|m| m["id"] == id)
    }

    pub async fn links(&self, partner: &str) -> Vec<Value> {
        let (s, v) = self
            .call("GET", &format!("/partners/{partner}"), None)
            .await;
        assert_eq!(s, 200, "{v}");
        v["links"].as_array().unwrap().clone()
    }

    /// Share (`link` None), answer or change a link as the admin; the answer must be a yes.
    pub async fn link(
        &self,
        partner: &str,
        link: Option<&str>,
        ws: &str,
        send: bool,
        receive: bool,
    ) -> Value {
        let path = match link {
            None => format!("/partners/{partner}/links"),
            Some(l) => format!("/partners/{partner}/links/{l}"),
        };
        let mut b = json!({"send": send, "receive": receive});
        if !ws.is_empty() {
            b["workspace"] = ws.into();
        }
        let (s, v) = self.call("POST", &path, Some(b)).await;
        assert!(s == 200 || s == 201, "{s} {v}");
        v
    }
}

/// Two connected relays with one workspace each (`WS_A`, `WS_B`), linked both ways.
pub async fn linked(a: &Relay, b: &Relay) -> (String, String) {
    let (ia, ib) = connect(a, b).await;
    a.add_ws(WS_A, "Sales");
    b.add_ws(WS_B, "Procurement");
    let l = a.link(&ia, None, WS_A, true, true).await;
    let id = l["id"].as_str().unwrap().to_string();
    assert_eq!(l["told"], true, "{l}");
    let l = b.link(&ib, Some(&id), WS_B, true, true).await;
    assert_eq!((&l["told"], &l["state"]), (&json!(true), &json!("live")));
    (ia, ib)
}

pub fn item_id(n: u32) -> String {
    format!("fx_{:0>20}", n)
}

/// A sealed wire item from `from` to `to`, sealed to `box_pk` (the receiver's box key unless a test says otherwise).
pub fn sealed_item(
    from: &Relay,
    to: &Relay,
    id: &str,
    box_pk: &[u8; 32],
    typ: &str,
    to_ws: &str,
) -> Value {
    // its message id comes from the item id, so the same item is the same message
    let mid = msg_id(id[3..].parse().unwrap());
    let env = seal_msg(&ws_key(WS_A), &signed_text(&mid, WS_A, to_ws, SECRET_TEXT));
    sealed_env(from, to, id, box_pk, typ, to_ws, env)
}

/// `sealed_item` with an envelope of the test's own.
pub fn sealed_env(
    from: &Relay,
    to: &Relay,
    id: &str,
    box_pk: &[u8; 32],
    typ: &str,
    to_ws: &str,
    env: Value,
) -> Value {
    let (fr, tr) = (from.relay_id(), to.relay_id());
    let plain = orch_relay::partners::compact(
        &fed::ITEM_FIELDS,
        &json!({"v": 1, "type": typ, "id": id, "from": format!("{WS_A}@{fr}"), "to": format!("{to_ws}@{tr}"),
            "created_ms": now_ms(), "reply_to": null, "envelope": env}),
    );
    let info = w::item_info(&fr, &tr, &relaycard::box_key_id(box_pk));
    let (enc, ct) = w::seal(box_pk, &info, &w::item_aad(&fr, &tr, id), &plain, None).unwrap();
    json!({"id": id, "enc": URL_SAFE_NO_PAD.encode(enc), "ct": URL_SAFE_NO_PAD.encode(ct)})
}

pub fn body(from: &Relay, to: &Relay, items: Vec<Value>) -> Vec<u8> {
    json!({"v": 1, "from_relay": from.relay_id(), "to_relay": to.relay_id(), "items": items})
        .to_string()
        .into_bytes()
}

pub fn now_s() -> i64 {
    now_ms() / 1000
}

pub fn now_ms() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis() as i64
}

pub struct Signed {
    pub digest: String,
    pub input: String,
    pub sig: String,
    pub sig_value: String,
}

/// Sign a call to `to` the one way, with `key` (and its key id unless `keyid` is given), made at `created`.
pub fn sign_call(
    key: &SigningKey,
    keyid: Option<&str>,
    to: &Relay,
    body: &[u8],
    created: i64,
) -> Signed {
    let digest = w::content_digest(body);
    let kid = keyid
        .map(str::to_string)
        .unwrap_or_else(|| orch_relay::msgsig::key_id(key.verifying_key().as_bytes()));
    let p = w::params(
        w::CALL_COMPONENTS,
        created,
        &w::new_nonce(),
        &kid,
        w::TAG_CALL,
    );
    let s = w::sign_base(
        key,
        &w::call_base("POST", &to.authority(), fed::DELIVER_PATH, &digest, &p),
    );
    let v = w::sig_value(&s);
    Signed {
        digest,
        input: format!("fed={p}"),
        sig: format!("fed={v}"),
        sig_value: v,
    }
}

/// POST a call with these headers and body; (status, headers, body).
pub async fn post(
    to: &Relay,
    s: &Signed,
    body: &[u8],
) -> (u16, reqwest::header::HeaderMap, Vec<u8>) {
    let r = reqwest::Client::new()
        .post(format!("{}{}", to.base, fed::DELIVER_PATH))
        .header("content-type", "application/json")
        .header("content-digest", &s.digest)
        .header("signature-input", &s.input)
        .header("signature", &s.sig)
        .body(body.to_vec())
        .send()
        .await
        .unwrap();
    let st = r.status().as_u16();
    let h = r.headers().clone();
    (st, h, r.bytes().await.unwrap().to_vec())
}

pub fn code(b: &[u8]) -> String {
    serde_json::from_slice::<Value>(b).unwrap_or(Value::Null)["error"]
        .as_str()
        .unwrap_or("")
        .to_string()
}

/// Wait until the outbox of `r` has no waiting item (the pusher runs in the background).
pub async fn drained(r: &Relay) {
    for _ in 0..200 {
        if r.count("SELECT COUNT(*) FROM fed_outbox WHERE state='waiting'") == 0 {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(25)).await;
    }
    panic!("outbox not empty: {:?}", r.log());
}

/// Wait until the pusher of `r` tried each waiting item at least once.
pub async fn tried(r: &Relay) {
    for _ in 0..200 {
        if r.count("SELECT COUNT(*) FROM fed_outbox WHERE state='waiting' AND tries=0") == 0 {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(25)).await;
    }
    panic!("not tried: {:?}", r.log());
}

pub fn to_axum(h: &reqwest::header::HeaderMap) -> axum::http::HeaderMap {
    let mut out = axum::http::HeaderMap::new();
    for (k, v) in h {
        out.append(
            axum::http::HeaderName::from_bytes(k.as_str().as_bytes()).unwrap(),
            axum::http::HeaderValue::from_bytes(v.as_bytes()).unwrap(),
        );
    }
    out
}
