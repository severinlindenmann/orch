//! Relay partners part 3 (ORCH-3385, contracts/relay-partners.md section 9) on two throwaway relays in one process:
//! a text goes from A to B signed (RFC 9421) and sealed (HPKE); replayed, old, re-signed, wrongly signed and
//! wrongly sealed calls are refused; the same item twice is stored once; the answer is signed and bound to the
//! call; pause holds the outbox; a relay that is down gets the text later; the audit log on both sides.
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

const ADMIN: &str = "admin-token-for-tests-0123456789abcdef";

struct Relay {
    base: String,
    admin: String,
    app: AppState,
    _dir: Option<tempfile::TempDir>,
    /// the public server's task, so a test can take this relay off the network and bring it back
    public: std::sync::Mutex<Option<tokio::task::JoinHandle<()>>>,
}

/// Each test relay gets a port no earlier relay of this test process had: the relay's caller caps are counted
/// per relay address for the whole process (`fed_gate`), so a reused port inherited the refused calls of an
/// earlier test's relay and its hello came back `rate_limited` (develop run 49335953363, ORCH-4138).
async fn bind() -> tokio::net::TcpListener {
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

async fn relay_in(dir: &std::path::Path, keep: Option<tempfile::TempDir>) -> Relay {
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

fn serve_public(pl: tokio::net::TcpListener, app: AppState) -> tokio::task::JoinHandle<()> {
    tokio::spawn(async move {
        let _ = axum::serve(
            pl,
            orch_relay::api::router(app)
                .into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .await;
    })
}

async fn relay() -> Relay {
    let d = tempfile::tempdir().unwrap();
    let p = d.path().to_path_buf();
    relay_in(&p, Some(d)).await
}

impl Relay {
    async fn call(&self, method: &str, path: &str, body: Option<Value>) -> (u16, Value) {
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

    async fn fed(&self, path: &str, body: &Value) -> (u16, Value) {
        let r = reqwest::Client::new()
            .post(format!("{}{}", self.base, path))
            .json(body)
            .send()
            .await
            .unwrap();
        let s = r.status().as_u16();
        (s, r.json().await.unwrap_or(Value::Null))
    }

    async fn invite(&self, label: &str) -> Value {
        let (s, v) = self
            .call("POST", "/partners/invites", Some(json!({"label": label})))
            .await;
        assert_eq!(s, 201, "{v}");
        v
    }

    async fn accept(&self, text: &str) -> (u16, Value) {
        self.call("POST", "/partners/accept", Some(json!({"invite": text})))
            .await
    }

    async fn list(&self) -> Vec<Value> {
        let (s, v) = self.call("GET", "/partners", None).await;
        assert_eq!(s, 200, "{v}");
        v["items"].as_array().unwrap().clone()
    }

    async fn only(&self) -> Value {
        let l = self.list().await;
        assert_eq!(l.len(), 1, "{l:?}");
        l[0].clone()
    }

    async fn act(&self, id: &str, action: &str) -> Value {
        let (s, v) = self
            .call("POST", &format!("/partners/{id}/{action}"), None)
            .await;
        assert_eq!(s, 200, "{action}: {v}");
        v
    }

    fn code(&self) -> String {
        let c = self.app.db.lock().unwrap();
        match relaycard::load(&c, &self.app.key).unwrap() {
            Some(relaycard::KeyState::Ready(k)) => orch_relay::msgsig::fingerprint(&k.sign_public),
            _ => panic!("no keys"),
        }
    }

    fn signer(&self) -> SigningKey {
        let c = self.app.db.lock().unwrap();
        match relaycard::load(&c, &self.app.key).unwrap() {
            Some(relaycard::KeyState::Ready(k)) => k.sign.clone(),
            _ => panic!("no keys"),
        }
    }

    fn relay_id(&self) -> String {
        self.app
            .db
            .lock()
            .unwrap()
            .query_row("SELECT v FROM meta WHERE k='relay_id'", [], |r| r.get(0))
            .unwrap()
    }

    /// Off the network: its public address refuses connections.
    async fn down(&self) {
        if let Some(h) = self.public.lock().unwrap().take() {
            h.abort();
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }

    /// Back on the same address.
    async fn up(&self) {
        let addr = self.base.trim_start_matches("http://").to_string();
        let pl = tokio::net::TcpListener::bind(addr).await.unwrap();
        *self.public.lock().unwrap() = Some(serve_public(pl, self.app.clone()));
    }

    fn sql(&self, q: &str) {
        self.app.db.lock().unwrap().execute(q, []).unwrap();
    }
}

/// A invites, B accepts; returns (A's partner id, B's partner id), both waiting.
async fn invite_and_accept(a: &Relay, b: &Relay) -> (String, String) {
    let inv = a.invite("Pilatus").await;
    let (s, pb) = b.accept(inv["text"].as_str().unwrap()).await;
    assert_eq!(s, 201, "{pb}");
    let pa = a.only().await;
    (
        pa["id"].as_str().unwrap().into(),
        pb["id"].as_str().unwrap().into(),
    )
}

async fn connect(a: &Relay, b: &Relay) -> (String, String) {
    let (ia, ib) = invite_and_accept(a, b).await;
    assert_eq!(a.act(&ia, "confirm").await["told"], true);
    assert_eq!(b.act(&ib, "confirm").await["told"], true);
    (ia, ib)
}

// ------------------------------------------------------------------ helpers of this part

const WS_A: &str = "ws_aaaa000001";
const WS_B: &str = "ws_bbbb000002";
const SECRET_TEXT: &str = "Offer v3 is ready: 41 200 CHF";

impl Relay {
    fn keys(&self) -> relaycard::Keys {
        let c = self.app.db.lock().unwrap();
        match relaycard::load(&c, &self.app.key).unwrap() {
            Some(relaycard::KeyState::Ready(k)) => *k,
            _ => panic!("no keys"),
        }
    }

    fn authority(&self) -> String {
        w::authority_of(&self.base)
    }

    fn count(&self, q: &str) -> i64 {
        self.app
            .db
            .lock()
            .unwrap()
            .query_row(q, [], |r| r.get(0))
            .unwrap()
    }

    fn log(&self) -> Vec<Value> {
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

    async fn csv(&self) -> String {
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

fn envelope() -> Value {
    json!({"v": 1, "msg": {"text": SECRET_TEXT}, "sig": "test"})
}

fn item_id(n: u32) -> String {
    format!("fx_{:0>20}", n)
}

/// A sealed wire item from `from` to `to`, sealed to `box_pk` (the receiver's box key unless a test says otherwise).
fn sealed_item(
    from: &Relay,
    to: &Relay,
    id: &str,
    box_pk: &[u8; 32],
    typ: &str,
    to_ws: &str,
) -> Value {
    let (fr, tr) = (from.relay_id(), to.relay_id());
    let plain = orch_relay::partners::compact(
        &fed::ITEM_FIELDS,
        &json!({"v": 1, "type": typ, "id": id, "from": format!("{WS_A}@{fr}"), "to": format!("{to_ws}@{tr}"),
            "created_ms": now_ms(), "reply_to": null, "envelope": envelope()}),
    );
    let info = w::item_info(&fr, &tr, &relaycard::box_key_id(box_pk));
    let (enc, ct) = w::seal(box_pk, &info, &w::item_aad(&fr, &tr, id), &plain, None).unwrap();
    json!({"id": id, "enc": URL_SAFE_NO_PAD.encode(enc), "ct": URL_SAFE_NO_PAD.encode(ct)})
}

fn body(from: &Relay, to: &Relay, items: Vec<Value>) -> Vec<u8> {
    json!({"v": 1, "from_relay": from.relay_id(), "to_relay": to.relay_id(), "items": items})
        .to_string()
        .into_bytes()
}

fn now_s() -> i64 {
    now_ms() / 1000
}

fn now_ms() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis() as i64
}

struct Signed {
    digest: String,
    input: String,
    sig: String,
    sig_value: String,
}

/// Sign a call to `to` the one way, with `key` (and its key id unless `keyid` is given), made at `created`.
fn sign_call(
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
async fn post(to: &Relay, s: &Signed, body: &[u8]) -> (u16, reqwest::header::HeaderMap, Vec<u8>) {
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

fn code(b: &[u8]) -> String {
    serde_json::from_slice::<Value>(b).unwrap_or(Value::Null)["error"]
        .as_str()
        .unwrap_or("")
        .to_string()
}

/// Wait until the outbox of `r` has no waiting item (the pusher runs in the background).
async fn drained(r: &Relay) {
    for _ in 0..200 {
        if r.count("SELECT COUNT(*) FROM fed_outbox WHERE state='waiting'") == 0 {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(25)).await;
    }
    panic!("outbox not empty: {:?}", r.log());
}

/// Wait until the pusher of `r` tried each waiting item at least once.
async fn tried(r: &Relay) {
    for _ in 0..200 {
        if r.count("SELECT COUNT(*) FROM fed_outbox WHERE state='waiting' AND tries=0") == 0 {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(25)).await;
    }
    panic!("not tried: {:?}", r.log());
}

// ------------------------------------------------------------------ tests

#[tokio::test]
async fn a_text_goes_from_one_relay_to_its_partner_signed_and_sealed_and_both_logs_show_it() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = connect(&a, &b).await;
    let id = fed::queue_text(&a.app, &ia, WS_A, WS_B, envelope(), None).unwrap();
    // what waits in the outbox (and goes over the wire) is sealed: the text is nowhere in it
    {
        let c = a.app.db.lock().unwrap();
        let blob: Vec<u8> = c
            .query_row("SELECT item FROM fed_outbox WHERE id=?1", [&id], |r| {
                r.get(0)
            })
            .unwrap();
        assert!(!String::from_utf8_lossy(&blob).contains("Offer"));
    }
    drained(&a).await;
    let got = {
        let c = b.app.db.lock().unwrap();
        fed::inbox_item(&b.app, &c, &a.relay_id(), &id)
            .unwrap()
            .expect("stored on B")
    };
    assert_eq!(got["envelope"]["msg"]["text"], SECRET_TEXT);
    assert_eq!(got["from"], format!("{WS_A}@{}", a.relay_id()));
    assert_eq!(got["to"], format!("{WS_B}@{}", b.relay_id()));
    // stored at rest sealed with B's master key
    {
        let c = b.app.db.lock().unwrap();
        let blob: Vec<u8> = c
            .query_row("SELECT body FROM fed_inbox WHERE id=?1", [&id], |r| {
                r.get(0)
            })
            .unwrap();
        assert!(!String::from_utf8_lossy(&blob).contains("Offer"));
    }
    // the audit log on both sides: who, to whom, size, result; never the content
    let out = a
        .log()
        .into_iter()
        .find(|l| l["dir"] == "out" && l["type"] == "text")
        .unwrap();
    assert_eq!(out["result"], "delivered");
    assert_eq!(out["to"], format!("{WS_B}@{}", b.relay_id()));
    assert!(out["size"].as_i64().unwrap() > 0);
    let inn = b
        .log()
        .into_iter()
        .find(|l| l["dir"] == "in" && l["type"] == "text")
        .unwrap();
    assert_eq!(inn["result"], "delivered");
    assert_eq!(inn["from"], format!("{WS_A}@{}", a.relay_id()));
    for csv in [a.csv().await, b.csv().await] {
        assert!(
            csv.starts_with("time,partner,direction,what,from,to,size,result,why\n"),
            "{csv}"
        );
        assert!(csv.contains(",\"delivered\","), "{csv}");
        assert!(!csv.contains("Offer"), "the log never holds content");
    }
    // the partner page counts what waits
    let (_, pa) = a.call("GET", &format!("/partners/{ia}"), None).await;
    assert_eq!(pa["items"]["outbox_waiting"], 0);
    let (_, pb) = b.call("GET", &format!("/partners/{ib}"), None).await;
    assert_eq!(pb["items"]["inbox_items"], 1);
    assert!(pb["log"]
        .as_array()
        .unwrap()
        .iter()
        .any(|l| l["type"] == "text" && l["result"] == "delivered"));
}

#[tokio::test]
async fn replayed_old_and_wrongly_signed_calls_are_refused() {
    let (a, b) = (relay().await, relay().await);
    connect(&a, &b).await;
    let bx = b.keys().box_public;
    let ka = a.signer();
    let bd = body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B)],
    );

    // a good call, then the very same call again: replay
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (st, h, ans) = post(&b, &s, &bd).await;
    assert_eq!(st, 200, "{}", String::from_utf8_lossy(&ans));
    // the answer is signed by B and bound to exactly this call
    let hb = to_axum(&h);
    assert!(fed::answer_ok_for(
        &hb,
        200,
        &ans,
        &s.sig_value,
        &b.keys().sign_public
    ));
    let other = sign_call(&ka, None, &b, &bd, now_s());
    assert!(!fed::answer_ok_for(
        &hb,
        200,
        &ans,
        &other.sig_value,
        &b.keys().sign_public
    ));
    assert!(!fed::answer_ok_for(
        &hb,
        200,
        &ans,
        &s.sig_value,
        &a.keys().sign_public
    ));
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (401, "replay".into()));

    // made 6 minutes ago, or 6 minutes ahead: clock
    for created in [now_s() - 360, now_s() + 360] {
        let s = sign_call(&ka, None, &b, &bd, created);
        let (st, _, ans) = post(&b, &s, &bd).await;
        assert_eq!((st, code(&ans)), (401, "clock".into()));
    }

    // signed by a key B does not know, with its own key id or with A's: unknown_key
    let stranger = SigningKey::from_bytes(&[9u8; 32]);
    let a_kid = orch_relay::msgsig::key_id(&a.keys().sign_public);
    for kid in [None, Some(a_kid.as_str())] {
        let s = sign_call(&stranger, kid, &b, &bd, now_s());
        let (st, _, ans) = post(&b, &s, &bd).await;
        assert_eq!((st, code(&ans)), (401, "unknown_key".into()));
    }

    // signed for another relay's address: the signature does not check here
    let digest = w::content_digest(&bd);
    let p = w::params(
        w::CALL_COMPONENTS,
        now_s(),
        &w::new_nonce(),
        &a_kid,
        w::TAG_CALL,
    );
    let sg = w::sign_base(
        &ka,
        &w::call_base(
            "POST",
            "relay.other.example",
            fed::DELIVER_PATH,
            &digest,
            &p,
        ),
    );
    let s = Signed {
        digest,
        input: format!("fed={p}"),
        sig: format!("fed={}", w::sig_value(&sg)),
        sig_value: String::new(),
    };
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (401, "unknown_key".into()));

    // the body changed after signing: bad_digest; digest fixed but not signed again: unknown_key
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let changed = body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(2), &bx, "text", WS_B)],
    );
    let (st, _, ans) = post(&b, &s, &changed).await;
    assert_eq!((st, code(&ans)), (400, "bad_digest".into()));
    let s2 = Signed {
        digest: w::content_digest(&changed),
        ..s
    };
    let (st, _, ans) = post(&b, &s2, &changed).await;
    assert_eq!((st, code(&ans)), (401, "unknown_key".into()));

    // not signed at all
    let r = reqwest::Client::new()
        .post(format!("{}{}", b.base, fed::DELIVER_PATH))
        .header("content-type", "application/json")
        .header("content-digest", w::content_digest(&bd))
        .body(bd.clone())
        .send()
        .await
        .unwrap();
    assert_eq!(r.status().as_u16(), 401);

    // only the first good call stored anything; B's log shows the refusals
    assert_eq!(b.count("SELECT COUNT(*) FROM fed_inbox"), 1);
    let log = b.log();
    assert!(log.iter().any(|l| l["why"] == "replayed call"), "{log:?}");
    assert!(log.iter().any(|l| l["why"] == "clock"), "{log:?}");
}

fn to_axum(h: &reqwest::header::HeaderMap) -> axum::http::HeaderMap {
    let mut out = axum::http::HeaderMap::new();
    for (k, v) in h {
        out.append(
            axum::http::HeaderName::from_bytes(k.as_str().as_bytes()).unwrap(),
            axum::http::HeaderValue::from_bytes(v.as_bytes()).unwrap(),
        );
    }
    out
}

#[tokio::test]
async fn wrongly_sealed_misaddressed_and_doubled_items_are_refused_one_by_one() {
    let (a, b) = (relay().await, relay().await);
    connect(&a, &b).await;
    let bx = b.keys().box_public;
    let ka = a.signer();
    let wrong_box = a.keys().box_public; // sealed to A's own box key, not B's
    let items = vec![
        sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B),
        sealed_item(&a, &b, &item_id(2), &wrong_box, "text", WS_B),
        sealed_item(&a, &b, &item_id(3), &bx, "delegate", WS_B),
        sealed_item(&a, &b, &item_id(4), &bx, "text", "ws_bad"),
        sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B),
    ];
    // an item sealed under another id (moved between ids) does not open
    let mut moved = sealed_item(&a, &b, &item_id(5), &bx, "text", WS_B);
    moved["id"] = json!(item_id(6));
    let mut items = items;
    items.push(moved);
    let bd = body(&a, &b, items);
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!(st, 200);
    let v: Value = serde_json::from_slice(&ans).unwrap();
    let res: Vec<(String, String)> = v["results"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| {
            (
                r["result"].as_str().unwrap().into(),
                r["error"].as_str().unwrap_or("").into(),
            )
        })
        .collect();
    assert_eq!(
        res,
        vec![
            ("accepted".into(), "".into()),
            ("refused".into(), "bad_seal".into()),
            ("refused".into(), "type_not_allowed".into()),
            ("refused".into(), "wrong_address".into()),
            ("duplicate".into(), "".into()),
            ("refused".into(), "bad_seal".into()),
        ]
    );
    // the same item in a later call is a duplicate too, stored once
    let bd = body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B)],
    );
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (_, _, ans) = post(&b, &s, &bd).await;
    assert_eq!(
        serde_json::from_slice::<Value>(&ans).unwrap()["results"][0]["result"],
        "duplicate"
    );
    assert_eq!(b.count("SELECT COUNT(*) FROM fed_inbox"), 1);

    // a call naming other relays, or too many items, is refused whole (signed)
    let mut v: Value = serde_json::from_slice(&body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(7), &bx, "text", WS_B)],
    ))
    .unwrap();
    v["to_relay"] = json!("rl_zzzzzzzzzz");
    let bd = v.to_string().into_bytes();
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (st, h, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (422, "wrong_relay".into()));
    assert!(fed::answer_ok_for(
        &to_axum(&h),
        422,
        &ans,
        &s.sig_value,
        &b.keys().sign_public
    ));
    let many: Vec<Value> = (100..151)
        .map(|n| sealed_item(&a, &b, &item_id(n), &bx, "text", WS_B))
        .collect();
    let bd = body(&a, &b, many);
    let s = sign_call(&ka, None, &b, &bd, now_s());
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (422, "too_many".into()));
}

#[tokio::test]
async fn a_pause_holds_the_text_and_try_again_sends_it_after_resume() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = connect(&a, &b).await;
    // B pauses: A cannot queue while it knows, and a call from A is refused (signed) on B
    b.act(&ib, "pause").await;
    assert!(fed::queue_text(&a.app, &ia, WS_A, WS_B, envelope(), None).is_err());
    let bd = body(
        &a,
        &b,
        vec![sealed_item(
            &a,
            &b,
            &item_id(1),
            &b.keys().box_public,
            "text",
            WS_B,
        )],
    );
    let s = sign_call(&a.signer(), None, &b, &bd, now_s());
    let (st, _, ans) = post(&b, &s, &bd).await;
    assert_eq!((st, code(&ans)), (403, "paused".into()));
    b.act(&ib, "resume").await;
    // queued while connected, then B pauses before the push: the item waits and is tried later
    let id = fed::queue_text(&a.app, &ia, WS_A, WS_B, envelope(), None).unwrap();
    drained(&a).await;
    b.act(&ib, "pause").await;
    let id2 = {
        // A has not heard of the pause yet if the note were lost: force the row back to unpaused on A
        a.sql("UPDATE partners SET paused_them=0");
        fed::queue_text(&a.app, &ia, WS_A, WS_B, envelope(), None).unwrap()
    };
    tried(&a).await;
    assert_eq!(
        a.count("SELECT COUNT(*) FROM fed_outbox WHERE state='waiting' AND tries=1"),
        1
    );
    b.act(&ib, "resume").await;
    let v = a.act(&ia, "retry").await;
    assert!(v["items"]["outbox_waiting"].as_i64().unwrap() <= 1);
    drained(&a).await;
    let c = b.app.db.lock().unwrap();
    assert!(fed::inbox_item(&b.app, &c, &a.relay_id(), &id)
        .unwrap()
        .is_some());
    assert!(fed::inbox_item(&b.app, &c, &a.relay_id(), &id2)
        .unwrap()
        .is_some());
}

#[tokio::test]
async fn a_relay_that_is_down_gets_the_text_when_it_is_back() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    b.down().await;
    let id = fed::queue_text(&a.app, &ia, WS_A, WS_B, envelope(), None).unwrap();
    tried(&a).await;
    let (tries, wait): (i64, i64) = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT tries, next_at - strftime('%s','now') FROM fed_outbox WHERE id=?1",
            [&id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .unwrap();
    assert_eq!(tries, 1);
    assert!(
        (50..=70).contains(&wait),
        "first wait about a minute, got {wait}"
    );
    assert!(a
        .log()
        .iter()
        .any(|l| l["type"] == "deliver" && l["result"] == "failed"));
    // nothing more happens before it is due
    fed::push_due(&a.app).await;
    assert_eq!(a.count("SELECT tries FROM fed_outbox"), 1);
    b.up().await;
    a.sql("UPDATE fed_outbox SET next_at=0");
    fed::push_due(&a.app).await;
    drained(&a).await;
    let c = b.app.db.lock().unwrap();
    assert!(fed::inbox_item(&b.app, &c, &a.relay_id(), &id)
        .unwrap()
        .is_some());
}

#[tokio::test]
async fn an_item_past_six_days_is_given_up_and_shown() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    b.down().await;
    let id = fed::queue_text(&a.app, &ia, WS_A, WS_B, envelope(), None).unwrap();
    tried(&a).await;
    a.sql(&format!(
        "UPDATE fed_outbox SET next_at=0, created_at=created_at-{}",
        fed::GIVE_UP_S
    ));
    fed::push_due(&a.app).await;
    let st: String = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT state FROM fed_outbox WHERE id=?1", [&id], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(st, "gave_up");
    let (_, pa) = a.call("GET", &format!("/partners/{ia}"), None).await;
    assert_eq!(pa["items"]["outbox_gave_up"], 1);
    assert!(a.log().iter().any(|l| l["result"] == "gave_up"));
}

#[tokio::test]
async fn texts_for_a_removed_partner_are_dropped_and_its_calls_refused() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = connect(&a, &b).await;
    b.down().await;
    fed::queue_text(&a.app, &ia, WS_A, WS_B, envelope(), None).unwrap();
    tried(&a).await;
    a.act(&ia, "remove").await;
    assert_eq!(a.count("SELECT COUNT(*) FROM fed_outbox"), 0);
    assert!(a.log().iter().any(|l| l["result"] == "dropped"));
    // B still thinks A is a partner (it was down); A's routes are closed to it now
    b.up().await;
    let _ = ib;
    let bd = body(
        &b,
        &a,
        vec![sealed_item(
            &b,
            &a,
            &item_id(1),
            &a.keys().box_public,
            "text",
            WS_B,
        )],
    );
    let s = sign_call(&b.signer(), None, &a, &bd, now_s());
    let (st, _, _) = post(&a, &s, &bd).await;
    assert_eq!(st, 404);
}

#[tokio::test]
async fn a_call_full_of_bad_items_writes_only_a_few_log_lines() {
    let (a, b) = (relay().await, relay().await);
    connect(&a, &b).await;
    let wrong_box = a.keys().box_public;
    let items: Vec<Value> = (1..=20)
        .map(|n| sealed_item(&a, &b, &item_id(n), &wrong_box, "text", WS_B))
        .collect();
    let bd = body(&a, &b, items);
    let s = sign_call(&a.signer(), None, &b, &bd, now_s());
    let before = b.log().len();
    let (st, _, _) = post(&b, &s, &bd).await;
    assert_eq!(st, 200);
    let new: Vec<Value> = b.log().into_iter().skip(before).collect();
    assert_eq!(new.len(), fed::LOG_REFUSED_PER_CALL + 1, "{new:?}");
    assert!(new.last().unwrap()["why"]
        .as_str()
        .unwrap()
        .starts_with("15 more items"));
}

#[tokio::test]
async fn texts_held_by_a_pause_are_given_up_after_six_days_too() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    fed::queue_text(&a.app, &ia, WS_A, WS_B, envelope(), None).unwrap();
    // queued, then our own pause holds it before any push got through
    a.sql("UPDATE partners SET paused_us=1");
    a.sql(&format!(
        "UPDATE fed_outbox SET created_at=created_at-{}",
        fed::GIVE_UP_S
    ));
    fed::push_due(&a.app).await;
    assert_eq!(
        a.count("SELECT COUNT(*) FROM fed_outbox WHERE state='gave_up'"),
        1
    );
}

#[tokio::test]
async fn a_body_that_does_not_match_its_signed_digest_is_refused_after_the_signature() {
    let (a, b) = (relay().await, relay().await);
    connect(&a, &b).await;
    let bx = b.keys().box_public;
    let bd = body(
        &a,
        &b,
        vec![sealed_item(&a, &b, &item_id(1), &bx, "text", WS_B)],
    );
    let s = sign_call(&a.signer(), None, &b, &bd, now_s());
    let mut other = bd.clone();
    other.push(b' ');
    let (st, _, ans) = post(&b, &s, &other).await;
    assert_eq!((st, code(&ans)), (400, "bad_digest".into()));
    // the nonce was not used up by it: the right body with the same signature still goes in
    let (st, _, _) = post(&b, &s, &bd).await;
    assert_eq!(st, 200);
}
