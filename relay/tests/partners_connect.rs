//! Relay partners part 2 (ORCH-3384, contracts/relay-partners.md sections 5-8) on throwaway relays in one process:
//! invite -> hello -> both admins confirm the codes -> connected; wrong, used, expired and over-tried invites;
//! a code that does not match the invite; a hello signed by another key; pause both ways; remove; block and
//! connect again only with new keys; replayed, stale and misaddressed state notes; the audit log.
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use ed25519_dalek::{Signer, SigningKey};
use orch_relay::partners;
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

#[tokio::test]
async fn both_admins_confirm_the_codes_before_partners_are_connected() {
    let (a, b) = (relay().await, relay().await);
    // with no invite and no partner, every /fed/v1 route is closed
    assert_eq!(a.fed("/fed/v1/hello", &json!({})).await.0, 404);

    let inv = a.invite("Pilatus Logistik").await;
    let text = inv["text"].as_str().unwrap();
    assert!(
        text.starts_with("orch-partner:1:http://127.0.0.1:"),
        "{text}"
    );
    assert_eq!(inv["our_code"], a.code());
    // the invite secret is never stored, only its hash
    let stored: String = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT code_hash FROM partner_invites", [], |r| r.get(0))
        .unwrap();
    let secret = text.rsplit(':').next().unwrap();
    assert_ne!(stored, secret);
    assert!(!stored.contains(secret));

    let (s, pb) = b.accept(text).await;
    assert_eq!(s, 201, "{pb}");
    // B sees both codes side by side and must confirm
    assert_eq!(pb["their_code"], a.code());
    assert_eq!(pb["our_code"], b.code());
    assert_eq!(pb["shown"], "needs_you");
    let pa = a.only().await;
    assert_eq!(pa["their_code"], b.code());
    assert_eq!(pa["label"], "Pilatus Logistik");
    assert_eq!(pa["shown"], "needs_you");
    let (ia, ib) = (pa["id"].as_str().unwrap(), pb["id"].as_str().unwrap());

    // A confirms first: A waits for B, B is still not connected
    let v = a.act(ia, "confirm").await;
    assert_eq!(v["told"], true);
    assert_eq!(v["shown"], "waiting_them");
    let vb = b.only().await;
    assert_eq!(vb["shown"], "needs_you");
    assert_eq!(vb["theirs_ok"], true);
    // B confirms: both connected
    assert_eq!(b.act(ib, "confirm").await["shown"], "connected");
    assert_eq!(a.only().await["shown"], "connected");
    // confirming again is harmless
    assert_eq!(a.act(ia, "confirm").await["shown"], "connected");

    // the invite is used up: another relay cannot use it
    let c = relay().await;
    let (s, v) = c.accept(text).await;
    assert_eq!(s, 502, "{v}");
    assert_eq!(v["error"], "refused_by_them", "{v}");
    assert!(c.list().await.is_empty());

    // the log has the steps on both sides, never a secret
    let (_, d) = a.call("GET", &format!("/partners/{ia}"), None).await;
    let kinds: Vec<&str> = d["log"]
        .as_array()
        .unwrap()
        .iter()
        .map(|l| l["type"].as_str().unwrap())
        .collect();
    assert!(
        kinds.contains(&"hello") && kinds.contains(&"confirm") && kinds.contains(&"accept"),
        "{kinds:?}"
    );
    let csv = reqwest::Client::new()
        .get(format!("{}/admin/api/partners/log.csv", a.admin))
        .header("X-Orch-Admin", ADMIN)
        .send()
        .await
        .unwrap()
        .text()
        .await
        .unwrap();
    assert!(csv.starts_with("time,partner,direction,what,from,to,size,result,why\n"));
    assert!(!csv.contains(secret));
}

#[tokio::test]
async fn wrong_expired_taken_back_and_over_tried_invites_are_refused() {
    let (a, b) = (relay().await, relay().await);
    let inv = a.invite("x").await;
    let text = inv["text"].as_str().unwrap().to_string();
    let parsed = partners::parse_invite(&text).unwrap();
    // a wrong secret: refused, counted; five wrong tries kill the invite
    let wrong = text.replace(&parsed.secret, &URL_SAFE_NO_PAD.encode([1u8; 32]));
    for _ in 0..5 {
        let (s, v) = b.accept(&wrong).await;
        assert_eq!(
            (s, v["error"].as_str()),
            (502, Some("refused_by_them")),
            "{v}"
        );
        assert!(v["message"].as_str().unwrap().contains("wrong"), "{v}");
    }
    let (s, v) = b.accept(&text).await;
    assert_eq!(s, 502, "{v}");
    assert!(
        v["message"]
            .as_str()
            .unwrap()
            .contains("not valid any more"),
        "{v}"
    );
    assert!(a.list().await.is_empty() && b.list().await.is_empty());

    // expired after 24 h
    let inv = a.invite("x").await;
    a.sql("UPDATE partner_invites SET expires_at = expires_at - 86401");
    let (s, v) = b.accept(inv["text"].as_str().unwrap()).await;
    assert_eq!(s, 502, "{v}");
    assert!(
        v["message"]
            .as_str()
            .unwrap()
            .contains("not valid any more"),
        "{v}"
    );

    // taken back
    let inv = a.invite("x").await;
    let (s, _) = a
        .call(
            "DELETE",
            &format!("/partners/invites/{}", inv["id"].as_str().unwrap()),
            None,
        )
        .await;
    assert_eq!(s, 200);
    let (s, _) = b.accept(inv["text"].as_str().unwrap()).await;
    assert_eq!(s, 502);

    // not an invite text, our own invite
    assert_eq!(b.accept("hello").await.0, 422);
    let own = b.invite("x").await;
    assert_eq!(b.accept(own["text"].as_str().unwrap()).await.0, 422);
    assert!(a.list().await.is_empty() && b.list().await.is_empty());
}

#[tokio::test]
async fn an_invite_whose_code_does_not_match_the_relay_at_that_address_is_refused() {
    let (a, b, c) = (relay().await, relay().await, relay().await);
    let inv = a.invite("x").await;
    let p = partners::parse_invite(inv["text"].as_str().unwrap()).unwrap();
    // someone swapped the address for their own relay (C), keeping A's code: C's card does not match
    let fake = partners::invite_text(
        &c.base,
        &p.relay_id,
        &p.fingerprint,
        &p.invite_id,
        &p.secret,
    );
    let (s, v) = b.accept(&fake).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("card_mismatch")),
        "{v}"
    );
    // or swapped the code
    let fake = partners::invite_text(&p.origin, &p.relay_id, &c.code(), &p.invite_id, &p.secret);
    let (s, v) = b.accept(&fake).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (422, Some("card_mismatch")),
        "{v}"
    );
    assert!(a.list().await.is_empty() && b.list().await.is_empty());
    // the real invite still works (a refused card costs A's invite nothing: it never reached A)
    assert_eq!(b.accept(inv["text"].as_str().unwrap()).await.0, 201);
}

/// A hello made by hand: B's card, the hello signed by `key`.
fn hello_body(
    b_card: &Value,
    inv: &partners::InviteText,
    a: &Relay,
    key: &SigningKey,
    created_ms: i64,
) -> Value {
    let card_bytes = URL_SAFE_NO_PAD
        .decode(b_card["card"].as_str().unwrap())
        .unwrap();
    let a_key = a.signer().verifying_key().to_bytes();
    let h = json!({"v": 1, "type": "relay-hello", "invite_id": inv.invite_id, "a_relay_id": inv.relay_id,
        "a_sign_key": URL_SAFE_NO_PAD.encode(a_key),
        "b_card_sha256": URL_SAFE_NO_PAD.encode(<sha2::Sha256 as sha2::Digest>::digest(&card_bytes)),
        "created_ms": created_ms, "nonce": URL_SAFE_NO_PAD.encode([3u8; 16])});
    let hb = partners::compact(&partners::HELLO_FIELDS, &h);
    let sig = key.sign(&relaycard::signature_input("relay-hello", &hb));
    json!({"invite_id": inv.invite_id, "secret": inv.secret, "card": b_card["card"], "card_sig": b_card["sig"],
        "hello": URL_SAFE_NO_PAD.encode(&hb), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())})
}

fn now_ms() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis() as i64
}

#[tokio::test]
async fn a_hello_signed_by_another_key_or_off_clock_is_refused_and_counted() {
    let (a, b) = (relay().await, relay().await);
    let inv = a.invite("x").await;
    let p = partners::parse_invite(inv["text"].as_str().unwrap()).unwrap();
    let b_card: Value =
        serde_json::from_str(&b.app.relay_card.lock().unwrap().clone().unwrap()).unwrap();
    let other = SigningKey::from_bytes(&[9u8; 32]);
    let (s, v) = a
        .fed(
            "/fed/v1/hello",
            &hello_body(&b_card, &p, &a, &other, now_ms()),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (401, Some("bad_hello")), "{v}");
    let (s, v) = a
        .fed(
            "/fed/v1/hello",
            &hello_body(&b_card, &p, &a, &b.signer(), now_ms() - 600_000),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (401, Some("clock")), "{v}");
    // a well-signed hello with an extra field in the outer body: refused before anything
    let mut extra = hello_body(&b_card, &p, &a, &b.signer(), now_ms());
    extra["x"] = json!("y");
    assert_eq!(a.fed("/fed/v1/hello", &extra).await.0, 422);
    let tries: i64 = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT tries FROM partner_invites", [], |r| r.get(0))
        .unwrap();
    assert_eq!(tries, 2);
    // the right hello still works, once
    let good = hello_body(&b_card, &p, &a, &b.signer(), now_ms());
    assert_eq!(a.fed("/fed/v1/hello", &good).await.0, 200);
    // the same hello again (its answer was lost) is answered the same, and stores nothing new
    assert_eq!(a.fed("/fed/v1/hello", &good).await.0, 200);
    assert_eq!(a.list().await.len(), 1);
}

#[tokio::test]
async fn pause_is_two_flags_and_each_side_resumes_only_its_own() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = connect(&a, &b).await;
    let v = a.act(&ia, "pause").await;
    assert_eq!(
        (v["shown"].as_str(), v["told"].as_bool()),
        (Some("paused_us"), Some(true))
    );
    assert_eq!(b.only().await["shown"], "paused_them");
    b.act(&ib, "pause").await;
    assert_eq!(a.only().await["paused_them"], true);
    // A resumes: A is still held by B's pause
    assert_eq!(a.act(&ia, "resume").await["shown"], "paused_them");
    assert_eq!(b.only().await["shown"], "paused_us");
    b.act(&ib, "resume").await;
    assert_eq!(a.only().await["shown"], "connected");
    assert_eq!(b.only().await["shown"], "connected");
    // a waiting partner cannot be paused
    let c = relay().await;
    let (ic, _) = invite_and_accept(&c, &relay().await).await;
    assert_eq!(
        c.call("POST", &format!("/partners/{ic}/pause"), None)
            .await
            .0,
        409
    );
}

#[tokio::test]
async fn pause_takes_effect_on_our_side_even_when_the_partner_cannot_be_told() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    // B lost its partner rows (say a restored old backup): it answers every /fed/v1 call with 404
    b.sql("UPDATE partners SET state='removed'");
    let v = a.act(&ia, "pause").await;
    assert_eq!(
        (v["shown"].as_str(), v["told"].as_bool()),
        (Some("paused_us"), Some(false))
    );
    assert!(v["last_fail"].as_str().unwrap().contains("404"), "{v}");
    assert!(
        v["last_fail"]
            .as_str()
            .unwrap()
            .contains("no longer has you as a partner"),
        "ORCH-3728: a closed gate says what it means: {v}"
    );
    let (_, d) = a.call("GET", &format!("/partners/{ia}"), None).await;
    assert_eq!(d["paused_us"], true);
    assert!(d["log"]
        .as_array()
        .unwrap()
        .iter()
        .any(|l| l["result"] == "failed"));
}

#[tokio::test]
async fn remove_ends_the_partner_on_both_sides_and_closes_the_routes() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = connect(&a, &b).await;
    let v = a.act(&ia, "remove").await;
    assert_eq!(
        (v["shown"].as_str(), v["told"].as_bool()),
        (Some("removed"), Some(true))
    );
    let pb = b.only().await;
    assert_eq!(
        (pb["state"].as_str(), pb["end_why"].as_str()),
        (Some("removed"), Some("removed_by_them"))
    );
    // nothing open any more on either side
    assert_eq!(a.fed("/fed/v1/state", &json!({})).await.0, 404);
    assert_eq!(b.fed("/fed/v1/accept", &json!({})).await.0, 404);
    // a removed partner cannot be confirmed again or paused
    assert_eq!(
        b.call("POST", &format!("/partners/{ib}/confirm"), None)
            .await
            .0,
        409
    );
    assert_eq!(
        a.call("POST", &format!("/partners/{ia}/pause"), None)
            .await
            .0,
        409
    );
    // connect again: a new invite, a new connection id, both confirm again
    let (ja, _) = connect(&a, &b).await;
    assert_ne!(ja, ia);
    let l = a.list().await;
    assert_eq!(l[0]["shown"], "connected");
    assert_eq!(
        l.len(),
        1,
        "the old removed row of the same relay is not listed: {l:?}"
    );
}

#[tokio::test]
async fn declining_a_waiting_partner_shows_not_accepted_on_the_other_side() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = invite_and_accept(&a, &b).await;
    a.act(&ia, "remove").await;
    let pb = b.only().await;
    assert_eq!(pb["end_why"], "not_accepted");
    // and a waiting partner nobody confirmed within 24 h drops by itself
    let (c, d) = (relay().await, relay().await);
    let (_, _) = invite_and_accept(&c, &d).await;
    d.sql("UPDATE partners SET created_at = created_at - 86401");
    let pd = d.only().await;
    assert_eq!(
        (pd["state"].as_str(), pd["end_why"].as_str()),
        (Some("removed"), Some("expired"))
    );
}

#[tokio::test]
async fn block_keeps_the_key_out_until_it_has_new_keys() {
    let da = tempfile::tempdir().unwrap();
    let db = tempfile::tempdir().unwrap();
    let a = relay_in(da.path(), None).await;
    let b = relay_in(db.path(), None).await;
    let (ia, _) = connect(&a, &b).await;
    let old_code = b.code();
    let v = a.act(&ia, "block").await;
    assert_eq!(
        (v["shown"].as_str(), v["told"].as_bool()),
        (Some("blocked"), Some(true))
    );
    assert_eq!(b.only().await["end_why"], "removed_by_them");
    let (_, l) = a.call("GET", "/partners", None).await;
    assert_eq!(l["blocked"][0]["code"], old_code.as_str());
    assert_eq!(l["items"][0]["shown"], "blocked");

    // a new invite from A does not lift it: A's relay refuses B's hello
    let inv = a.invite("again").await;
    let (s, v) = b.accept(inv["text"].as_str().unwrap()).await;
    assert_eq!(s, 502, "{v}");
    assert!(v["message"].as_str().unwrap().contains("blocked"), "{v}");
    // and B cannot get in by inviting A either: A refuses B's card when A accepts
    let inv_b = b.invite("again").await;
    let (s, v) = a.accept(inv_b["text"].as_str().unwrap()).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("blocked")), "{v}");

    // B's keys are lost and made new: a new code, it can connect again (after both admins compare it)
    b.sql("DELETE FROM relay_keys");
    let (s, nk) = b
        .call("POST", "/relay-keys/new", Some(json!({"confirm": "lost"})))
        .await;
    assert_eq!(s, 200, "{nk}");
    assert_ne!(b.code(), old_code);
    let (s, v) = b.accept(inv["text"].as_str().unwrap()).await;
    assert_eq!(s, 201, "{v}");
    drop((a, b, da, db));
}

/// A state note signed by `from`'s key, sent to `to` directly.
async fn note(from: &Relay, to: &Relay, conn_id: &str, st: &str, created_ms: i64) -> (u16, Value) {
    let v = json!({"v": 1, "type": "relay-state", "conn_id": conn_id, "from_relay": from.relay_id(),
        "to_relay": to.relay_id(), "state": st, "created_ms": created_ms});
    let b = partners::compact(&partners::STATE_FIELDS, &v);
    let sig = from
        .signer()
        .sign(&relaycard::signature_input("relay-state", &b));
    to.fed(
        "/fed/v1/state",
        &json!({"note": URL_SAFE_NO_PAD.encode(&b), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())}),
    )
    .await
}

#[tokio::test]
async fn state_notes_are_signed_addressed_fresh_and_only_move_forward() {
    let (a, b, c) = (relay().await, relay().await, relay().await);
    connect(&a, &b).await;
    let conn: String = b
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT conn_id FROM partners", [], |r| r.get(0))
        .unwrap();
    let t = now_ms();
    assert_eq!(note(&a, &b, &conn, "paused", t).await.0, 200);
    assert_eq!(b.only().await["paused_them"], true);
    // the same note again, or an older one: refused
    assert_eq!(note(&a, &b, &conn, "paused", t).await.1["error"], "stale");
    assert_eq!(
        note(&a, &b, &conn, "resumed", t - 1).await.1["error"],
        "stale"
    );
    assert_eq!(b.only().await["paused_them"], true);
    // another connection id, too old, an unknown state
    assert_eq!(
        note(&a, &b, "x", "resumed", t + 1).await.1["error"],
        "wrong_connection"
    );
    assert_eq!(
        note(&a, &b, &conn, "resumed", t - 400_000).await.1["error"],
        "clock"
    );
    assert_eq!(
        note(&a, &b, &conn, "active", t + 2).await.1["error"],
        "bad_field"
    );
    // a relay that is not B's partner (C), or C signing as A: refused
    assert_eq!(
        note(&c, &b, &conn, "removed", t + 3).await.1["error"],
        "unknown_key"
    );
    let v = json!({"v": 1, "type": "relay-state", "conn_id": conn, "from_relay": a.relay_id(),
        "to_relay": b.relay_id(), "state": "removed", "created_ms": t + 4});
    let bytes = partners::compact(&partners::STATE_FIELDS, &v);
    let sig = c
        .signer()
        .sign(&relaycard::signature_input("relay-state", &bytes));
    let (s, r) = b
        .fed("/fed/v1/state", &json!({"note": URL_SAFE_NO_PAD.encode(&bytes), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())}))
        .await;
    assert_eq!((s, r["error"].as_str()), (401, Some("unknown_key")), "{r}");
    // a note for B replayed at C names B: refused at C (C has no such partner anyway)
    assert_eq!(note(&a, &c, &conn, "removed", t + 5).await.0, 404);
    assert_eq!(b.only().await["shown"], "paused_them");
    // a note signed under another purpose does not pass
    let bytes = partners::compact(
        &partners::STATE_FIELDS,
        &json!({"v": 1, "type": "relay-state", "conn_id": conn,
        "from_relay": a.relay_id(), "to_relay": b.relay_id(), "state": "removed", "created_ms": t + 6}),
    );
    let sig = a
        .signer()
        .sign(&relaycard::signature_input("relay-accept", &bytes));
    let (s, _) = b
        .fed("/fed/v1/state", &json!({"note": URL_SAFE_NO_PAD.encode(&bytes), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())}))
        .await;
    assert_eq!(s, 401);
    assert_eq!(b.only().await["state"], "active");
}

#[tokio::test]
async fn an_accept_for_other_cards_or_before_the_hello_does_not_connect() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = invite_and_accept(&a, &b).await;
    let (conn, invite): (String, String) = b
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT conn_id, invite_id FROM partners", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .unwrap();
    let v = json!({"v": 1, "type": "relay-accept", "conn_id": conn, "invite_id": invite, "from_relay": a.relay_id(),
        "to_relay": b.relay_id(), "a_card_sha256": URL_SAFE_NO_PAD.encode([0u8; 32]),
        "b_card_sha256": URL_SAFE_NO_PAD.encode([0u8; 32]), "created_ms": now_ms()});
    let bytes = partners::compact(&partners::ACCEPT_FIELDS, &v);
    let sig = a
        .signer()
        .sign(&relaycard::signature_input("relay-accept", &bytes));
    let (s, r) = b
        .fed("/fed/v1/accept", &json!({"accept": URL_SAFE_NO_PAD.encode(&bytes), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())}))
        .await;
    assert_eq!(
        (s, r["error"].as_str()),
        (401, Some("wrong_connection")),
        "{r}"
    );
    assert_eq!(b.only().await["theirs_ok"], false);
    // B confirming alone does not connect either
    assert_eq!(b.act(&ib, "confirm").await["shown"], "waiting_them");
    assert_eq!(a.only().await["shown"], "needs_you");
    assert_eq!(a.act(&ia, "confirm").await["shown"], "connected");
    assert_eq!(b.only().await["shown"], "connected");
}

#[test]
fn csv_cells_cannot_start_a_formula() {
    assert_eq!(partners::csv_cell("=HYPERLINK(1)"), "\"'=HYPERLINK(1)\"");
    assert_eq!(partners::csv_cell("@x"), "\"'@x\"");
    assert_eq!(partners::csv_cell("a\"b"), "\"a\"\"b\"");
    assert_eq!(partners::csv_cell("ok"), "\"ok\"");
}

#[test]
fn invite_text_reads_back_and_refuses_damage() {
    let s = URL_SAFE_NO_PAD.encode([5u8; 32]);
    let t = partners::invite_text(
        "https://relay.acme.example:8443",
        "rl_aaaaaaaaaa",
        "JBRS ZARY YEX1 F697 KNRW 2R1X WZ1D XHSS",
        "pi_bbbbbbbbbb",
        &s,
    );
    let p = partners::parse_invite(&format!("  {t}\n")).unwrap();
    assert_eq!(p.origin, "https://relay.acme.example:8443");
    assert_eq!(p.fingerprint, "JBRSZARYYEX1F697KNRW2R1XWZ1DXHSS");
    assert_eq!(p.secret, s);
    for bad in [
        t.replace("orch-partner:1:", "orch-partner:2:"),
        t.replace("rl_aaaaaaaaaa", "rl_aaa"),
        t.replace("pi_bbbbbbbbbb", "pi_BBBBBBBBBB"),
        t.replace(&s, "short"),
        t.replace(
            "https://relay.acme.example:8443",
            "https://relay.acme.example/x",
        ),
        t.replace(
            "https://relay.acme.example:8443",
            "HTTPS://relay.acme.example:8443",
        ),
    ] {
        assert!(partners::parse_invite(&bad).is_none(), "{bad}");
    }
}

#[tokio::test]
async fn the_command_line_connects_two_relays_through_the_same_admin_api() {
    use orch_relay::cli::{parse, run_admin_at, Cmd};
    let (a, b) = (relay().await, relay().await);
    let run = |r: &Relay, args: Vec<String>| {
        let url = r.admin.clone();
        async move {
            let Cmd::Admin(adm) = parse(&args).unwrap() else {
                panic!("not admin")
            };
            run_admin_at(adm, &url, ADMIN).await
        }
    };
    let w = |s: &[&str]| s.iter().map(|x| x.to_string()).collect::<Vec<_>>();
    let out = run(&a, w(&["admin", "partners", "invite", "Pilatus", "AG"]))
        .await
        .unwrap();
    let text = out
        .lines()
        .find(|l| l.starts_with("orch-partner:1:"))
        .unwrap()
        .to_string();
    let out = run(&b, w(&["admin", "partners", "accept", &text]))
        .await
        .unwrap();
    assert!(out.contains(&a.code()) && out.contains(&b.code()), "{out}");
    let ib = b.only().await["id"].as_str().unwrap().to_string();
    let ia = a.only().await["id"].as_str().unwrap().to_string();
    run(&a, w(&["admin", "partners", "confirm", &ia]))
        .await
        .unwrap();
    let out = run(&b, w(&["admin", "partners", "confirm", &ib]))
        .await
        .unwrap();
    assert!(out.contains("Connected"), "{out}");
    let out = run(&a, w(&["admin", "partners", "list"])).await.unwrap();
    assert!(
        out.contains("1 partner") && out.contains("Connected"),
        "{out}"
    );
    let out = run(&a, w(&["admin", "partners", "block", &ia]))
        .await
        .unwrap();
    assert!(out.contains("Blocked"), "{out}");
    let csv = run(&a, w(&["admin", "partners", "log"])).await.unwrap();
    assert!(csv.contains("\"block\""), "{csv}");
    // a refused invite says what to do next
    let e = run(&b, w(&["admin", "partners", "accept", &text]))
        .await
        .unwrap_err();
    assert!(
        e.contains("not valid any more") || e.contains("blocked"),
        "{e}"
    );
}

/// A card made by hand: `signer`'s keys (box key from `from`'s card), with another relay id and address.
fn forged_card(from: &Relay, signer: &SigningKey, relay_id: &str, origin: &str) -> Value {
    let served: Value =
        serde_json::from_str(&from.app.relay_card.lock().unwrap().clone().unwrap()).unwrap();
    let mut c: Value = serde_json::from_slice(
        &URL_SAFE_NO_PAD
            .decode(served["card"].as_str().unwrap())
            .unwrap(),
    )
    .unwrap();
    c["relay_id"] = json!(relay_id);
    c["origin"] = json!(origin);
    c["name"] = json!("Bigbank AG");
    let fields = [
        "v",
        "type",
        "relay_id",
        "name",
        "origin",
        "sign_key",
        "box_key",
        "created_ms",
        "seq",
    ];
    let bytes = partners::compact(&fields, &c);
    let sig = signer.sign(&relaycard::signature_input("relay-card", &bytes));
    json!({"card": URL_SAFE_NO_PAD.encode(&bytes), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())})
}

#[tokio::test]
async fn a_hello_with_another_relays_address_or_relay_id_is_refused() {
    // C holds the invite text and claims to be B (B's relay id and address) under C's own key.
    let (a, b, c) = (relay().await, relay().await, relay().await);
    let inv = a.invite("Bigbank").await;
    let p = partners::parse_invite(inv["text"].as_str().unwrap()).unwrap();
    let card = forged_card(&c, &c.signer(), &b.relay_id(), &b.base);
    let (s, v) = a
        .fed(
            "/fed/v1/hello",
            &hello_body(&card, &p, &a, &c.signer(), now_ms()),
        )
        .await;
    assert_eq!((s, v["error"].as_str()), (422, Some("bad_card")), "{v}");
    // only B's own card at B's own address passes; the refusal cost one try
    assert!(a.list().await.is_empty());
    let b_card: Value =
        serde_json::from_str(&b.app.relay_card.lock().unwrap().clone().unwrap()).unwrap();
    assert_eq!(
        a.fed(
            "/fed/v1/hello",
            &hello_body(&b_card, &p, &a, &b.signer(), now_ms())
        )
        .await
        .0,
        200
    );
    let tries: i64 = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT tries FROM partner_invites", [], |r| r.get(0))
        .unwrap();
    assert_eq!(tries, 1);
}

#[tokio::test]
async fn closed_routes_look_like_no_route_whatever_the_method_or_size() {
    let a = relay().await;
    let missing = reqwest::get(format!("{}/fed/v1/nothing-here", a.base))
        .await
        .unwrap();
    let (ms, mb) = (missing.status().as_u16(), missing.text().await.unwrap());
    for (method, body) in [
        ("GET", String::new()),
        ("POST", "x".repeat(40_000)),
        ("PUT", "{}".into()),
    ] {
        let r = reqwest::Client::new()
            .request(
                reqwest::Method::from_bytes(method.as_bytes()).unwrap(),
                format!("{}/fed/v1/hello", a.base),
            )
            .body(body)
            .send()
            .await
            .unwrap();
        assert_eq!(r.status().as_u16(), ms, "{method}");
        assert_eq!(r.text().await.unwrap(), mb, "{method}");
    }
    // nothing was logged for strangers
    let n: i64 = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM fed_log", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 0);
}

#[tokio::test]
async fn remove_and_block_work_even_when_our_own_keys_are_lost() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    a.sql("DELETE FROM relay_keys");
    let v = a.act(&ia, "pause").await;
    assert_eq!(
        (v["shown"].as_str(), v["told"].as_bool()),
        (Some("paused_us"), Some(false))
    );
    assert!(
        v["last_fail"].as_str().unwrap().contains("cannot sign"),
        "{v}"
    );
    let v = a.act(&ia, "block").await;
    assert_eq!(
        (v["shown"].as_str(), v["told"].as_bool()),
        (Some("blocked"), Some(false))
    );
    // confirming needs our keys: refused, nothing marked
    let (c, d) = (relay().await, relay().await);
    let (ic, _) = invite_and_accept(&c, &d).await;
    c.sql("DELETE FROM relay_keys");
    assert_eq!(
        c.call("POST", &format!("/partners/{ic}/confirm"), None)
            .await
            .0,
        409
    );
    assert_eq!(c.only().await["ours_ok"], false);
}

#[tokio::test]
async fn pause_then_resume_in_the_same_millisecond_reaches_the_partner_in_order() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    for _ in 0..3 {
        a.act(&ia, "pause").await;
        a.act(&ia, "resume").await;
    }
    assert_eq!(b.only().await["shown"], "connected");
    let (_, d) = a.call("GET", &format!("/partners/{ia}"), None).await;
    assert!(
        d["log"]
            .as_array()
            .unwrap()
            .iter()
            .all(|l| l["result"] != "failed"),
        "{d}"
    );
}

/// #6101: the admin gives the relay a name; a new partner sees it at once, a connected one with its next daily look.
#[tokio::test]
async fn the_admins_name_for_the_relay_reaches_partners() {
    let (a, b) = (relay().await, relay().await);
    let host = a.base.trim_start_matches("http://").to_string();
    connect(&a, &b).await;
    assert_eq!(b.only().await["name"], host.as_str());
    let day = partners::CARDS_EVERY;
    partners::refresh_cards(&b.app, 1_000_000).await;

    let (s, v) = a
        .call("PUT", "/relay-card", Some(json!({"name": " Acme AG "})))
        .await;
    assert_eq!((s, v["name"].as_str()), (200, Some("Acme AG")), "{v}");
    partners::refresh_cards(&b.app, 1_000_000 + day - 1).await;
    assert_eq!(
        b.only().await["name"],
        host.as_str(),
        "at most one look a day"
    );
    partners::refresh_cards(&b.app, 1_000_000 + day).await;
    let p = b.only().await;
    assert_eq!(
        (p["name"].as_str(), p["shown"].as_str()),
        (Some("Acme AG"), Some("connected"))
    );

    // a partner that connects later has the name from the start
    let (c, d) = (relay().await, relay().await);
    c.call("PUT", "/relay-card", Some(json!({"name": "Acme AG"})))
        .await;
    connect(&c, &d).await;
    assert_eq!(d.only().await["name"], "Acme AG");

    // names the card's readers would refuse are refused here, and nothing changes
    for bad in [
        json!(""),
        json!("Acme\u{200b} AG"),
        json!("x".repeat(81)),
        json!(7),
    ] {
        let (s, v) = a
            .call("PUT", "/relay-card", Some(json!({"name": bad})))
            .await;
        assert_eq!(s, 422, "{bad}: {v}");
    }
    let (_, v) = a.call("GET", "/relay-card", None).await;
    assert_eq!(v["name"], "Acme AG");

    // the command line uses the same route; clear: the address again
    use orch_relay::cli::{parse, run_admin_at, Cmd};
    for (args, shown) in [
        (
            vec!["admin", "name", "set", "Acme", "Holding"],
            "Acme Holding",
        ),
        (vec!["admin", "name", "clear"], host.as_str()),
    ] {
        let args: Vec<String> = args.into_iter().map(String::from).collect();
        let Cmd::Admin(adm) = parse(&args).unwrap() else {
            panic!("not admin")
        };
        let out = run_admin_at(adm, &a.admin, ADMIN).await.unwrap();
        assert!(out.contains(&format!("as: {shown}\n")), "{out}");
    }
    partners::refresh_cards(&b.app, 1_000_000 + 2 * day).await;
    assert_eq!(b.only().await["name"], host.as_str());
}

/// #6101: a card at the partner's address with other keys, or an older one, never replaces the stored card.
#[tokio::test]
async fn a_daily_look_takes_only_a_newer_card_with_the_same_keys() {
    let (a, b) = (relay().await, relay().await);
    connect(&a, &b).await;
    let old = a.app.relay_card.lock().unwrap().clone();
    a.call("PUT", "/relay-card", Some(json!({"name": "Acme AG"})))
        .await;
    let day = partners::CARDS_EVERY;
    partners::refresh_cards(&b.app, day).await;
    assert_eq!(b.only().await["name"], "Acme AG");

    *a.app.relay_card.lock().unwrap() = old;
    partners::refresh_cards(&b.app, 3 * day).await;
    assert_eq!(
        b.only().await["name"],
        "Acme AG",
        "an older card changes nothing"
    );

    // a newer card, but signed by another key
    a.call("PUT", "/relay-card", Some(json!({"name": "Acme Two"})))
        .await;
    let stranger = SigningKey::from_bytes(&[9u8; 32]);
    let forged = forged_card(&a, &stranger, &a.relay_id(), &a.base);
    *a.app.relay_card.lock().unwrap() = Some(forged.to_string());
    let code = b.only().await["their_code"].clone();
    partners::refresh_cards(&b.app, 5 * day).await;
    let p = b.only().await;
    assert_eq!(
        (p["name"].as_str(), &p["their_code"]),
        (Some("Acme AG"), &code)
    );
}

/// ORCH-3728: a Remove whose note their relay missed (it was down) is sent again until it arrives, so their admin
/// does not keep seeing a live partner.
#[tokio::test]
async fn a_remove_their_relay_missed_is_sent_again_when_it_is_back() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    b.down().await;
    let v = a.act(&ia, "remove").await;
    assert_eq!(v["told"], false, "{v}");
    // nothing reaches them while they are down; the note stays due
    orch_relay::partners::retry_notes(&a.app).await;
    assert_eq!(b.only().await["state"], "active");
    b.up().await;
    orch_relay::partners::retry_notes(&a.app).await;
    let pb = b.only().await;
    assert_eq!(
        (pb["state"].as_str(), pb["end_why"].as_str()),
        (Some("removed"), Some("removed_by_them"))
    );
    // delivered once: nothing is due any more
    let due: i64 = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM partners WHERE pending_note IS NOT NULL",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(due, 0);
}

/// Accepts and state notes this relay still has to send.
fn due(r: &Relay) -> i64 {
    r.app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(pending_note) + COUNT(accept_due_at) FROM partners",
            [],
            |x| x.get(0),
        )
        .unwrap()
}

/// Every change of a partner row fails on this relay (it answers 5xx) until `works_again`.
fn fails(r: &Relay) {
    r.sql("CREATE TRIGGER broken BEFORE UPDATE ON partners BEGIN SELECT RAISE(ABORT, 'disk full'); END");
}

fn works_again(r: &Relay) {
    r.sql("DROP TRIGGER broken");
}

/// ORCH-5026: a pause or resume their relay failed on is sent again until it arrives; only the newest one counts.
#[tokio::test]
async fn a_pause_or_resume_their_relay_missed_is_sent_again() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    assert_eq!(due(&a) + due(&b), 0, "delivered accepts are not due");
    for (action, shown) in [("pause", "paused_them"), ("resume", "connected")] {
        let before = b.only().await["shown"].clone();
        fails(&b);
        assert_eq!(a.act(&ia, action).await["told"], false);
        assert_eq!(due(&a), 1);
        orch_relay::partners::retry_notes(&a.app).await;
        assert_eq!(due(&a), 1, "still failing: it stays due");
        works_again(&b);
        assert_eq!(b.only().await["shown"], before);
        orch_relay::partners::retry_notes(&a.app).await;
        assert_eq!(b.only().await["shown"], shown);
        assert_eq!(due(&a), 0);
        assert!(a.only().await["last_fail"].is_null());
    }
    // paused and resumed while they are down: they get the resume, never the older pause
    b.down().await;
    a.act(&ia, "pause").await;
    a.act(&ia, "resume").await;
    b.up().await;
    orch_relay::partners::retry_notes(&a.app).await;
    assert_eq!(b.only().await["shown"], "connected");
    assert_eq!(
        (a.only().await["shown"].as_str(), due(&a)),
        (Some("connected"), 0)
    );
    // past its time it is not sent any more
    b.down().await;
    a.act(&ia, "pause").await;
    b.up().await;
    a.sql("UPDATE partners SET note_due_at=note_due_at-8*86400");
    orch_relay::partners::retry_notes(&a.app).await;
    assert_eq!(b.only().await["shown"], "connected");
}

/// ORCH-5026: an accept their relay failed on is sent again, so it does not wait (and drop us after 24 h) while we
/// are connected; a pause pressed in between arrives after it.
#[tokio::test]
async fn an_accept_their_relay_missed_is_sent_again_before_a_later_pause() {
    let (a, b) = (relay().await, relay().await);
    let (ia, ib) = invite_and_accept(&a, &b).await;
    b.act(&ib, "confirm").await;
    fails(&b);
    let v = a.act(&ia, "confirm").await;
    assert_eq!(
        (v["state"].as_str(), v["told"].as_bool()),
        (Some("active"), Some(false))
    );
    works_again(&b);
    assert_eq!(b.only().await["state"], "waiting");
    // they refuse the pause as long as they wait for our accept
    assert_eq!(a.act(&ia, "pause").await["told"], false);
    assert_eq!(due(&a), 2);
    orch_relay::partners::retry_notes(&a.app).await;
    let pb = b.only().await;
    assert_eq!(
        (pb["state"].as_str(), pb["shown"].as_str()),
        (Some("active"), Some("paused_them"))
    );
    assert_eq!(due(&a), 0);
}

/// ORCH-5026: when they no longer hold us as a partner, that answer is final: nothing is sent again.
#[tokio::test]
async fn a_note_to_a_relay_that_dropped_us_is_not_sent_again() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    b.sql("UPDATE partners SET state='removed'");
    a.act(&ia, "pause").await;
    assert_eq!(due(&a), 0);
}

/// ORCH-3988: the Remove note is due from the moment of the Remove, so a restart during the send or our own keys
/// missing at that time still leave it for `retry_notes`; a Block of a live partner too.
#[tokio::test]
async fn a_remove_or_block_without_our_keys_stays_due_for_the_retry() {
    let due = |r: &Relay| -> i64 {
        r.app
            .db
            .lock()
            .unwrap()
            .query_row(
                "SELECT COUNT(*) FROM partners WHERE pending_note='removed'",
                [],
                |x| x.get(0),
            )
            .unwrap()
    };
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    a.sql("DELETE FROM relay_keys");
    let v = a.act(&ia, "remove").await;
    assert_eq!(v["told"], false, "{v}");
    assert_eq!(due(&a), 1, "the Remove note waits for the retry");
    let (c, d) = (relay().await, relay().await);
    let (ic, _) = connect(&c, &d).await;
    c.sql("DELETE FROM relay_keys");
    c.act(&ic, "block").await;
    assert_eq!(due(&c), 1, "the Block note waits for the retry");
}

/// ORCH-3728: when their relay fails while it answers our hello, it may have taken the invite; our row stays
/// waiting instead of being deleted, so the two relays never disagree for good. A clear refusal still deletes it.
#[tokio::test]
async fn an_accept_whose_outcome_is_unknown_keeps_our_row_waiting() {
    let (a, b) = (relay().await, relay().await);
    let inv = a.invite("Pilatus").await;
    // their relay breaks while it handles the hello (a 5xx answer)
    a.sql("CREATE TRIGGER no_room BEFORE INSERT ON partners BEGIN SELECT RAISE(ABORT, 'disk full'); END");
    let (s, v) = b.accept(inv["text"].as_str().unwrap()).await;
    assert_eq!((s, v["error"].as_str()), (502, Some("no_answer")), "{v}");
    let pb = b.only().await;
    assert_eq!(pb["state"], "waiting", "{pb}");
    // a clear refusal (the invite is gone) leaves nothing behind
    let (c, d) = (relay().await, relay().await);
    let inv = c.invite("Rigi").await;
    let id = inv["id"].as_str().unwrap().to_string();
    assert_eq!(
        c.call("DELETE", &format!("/partners/invites/{id}"), None)
            .await
            .0
            / 100,
        2
    );
    let (s, _) = d.accept(inv["text"].as_str().unwrap()).await;
    assert_eq!(s, 502);
    assert!(d.list().await.is_empty());
}

/// ORCH-3987: a junk state note that names a real partner (its relay id is public on its card), from `from_addr`
/// (the proxy's X-Forwarded-For, trusted because the test calls come from this machine).
async fn junk_note(to: &Relay, claimed: &str, from_addr: &str) -> u16 {
    let v = json!({"v": 1, "type": "relay-state", "conn_id": "x", "from_relay": claimed,
        "to_relay": to.relay_id(), "state": "paused", "created_ms": now_ms()});
    let b = partners::compact(&partners::STATE_FIELDS, &v);
    reqwest::Client::new()
        .post(format!("{}/fed/v1/state", to.base))
        .header("X-Forwarded-For", from_addr)
        .json(
            &json!({"note": URL_SAFE_NO_PAD.encode(&b), "sig": URL_SAFE_NO_PAD.encode([0u8; 64])}),
        )
        .send()
        .await
        .unwrap()
        .status()
        .as_u16()
}

fn refused_lines(r: &Relay) -> i64 {
    r.app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM fed_log WHERE dir='in' AND result='refused'",
            [],
            |r| r.get(0),
        )
        .unwrap()
}

#[tokio::test]
async fn junk_calls_naming_a_partner_write_one_log_line_and_lock_out_only_their_sender() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    let before = refused_lines(&b);
    let mut got = vec![];
    for _ in 0..40 {
        got.push(junk_note(&b, &a.relay_id(), "203.0.113.7").await);
    }
    // the same answer as for a stranger, then that address is refused for the rest of the minute
    assert!(got.iter().all(|s| *s == 401 || *s == 429), "{got:?}");
    assert_eq!(got[0], 401);
    assert!(got.contains(&429), "{got:?}");
    // one line a minute, not one per call (two if the minute turned during the test)
    let lines = refused_lines(&b) - before;
    assert!(
        (1..=2).contains(&lines),
        "{lines} refused lines for {} calls",
        got.len()
    );
    // the real partner, from another address, still gets through
    let v = a.act(&ia, "pause").await;
    assert_eq!(v["told"], true, "{v}");
    assert_eq!(b.only().await["shown"], "paused_them");
}

#[tokio::test]
async fn a_flood_of_unsigned_calls_from_many_addresses_does_not_lock_out_a_partner() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    let mut limited = false;
    for i in 0..(2 * partners::FED_CALLS_PER_MINUTE + 10) {
        let s = reqwest::Client::new()
            .post(format!("{}/fed/v1/hello", b.base))
            .header(
                "X-Forwarded-For",
                format!("198.18.{}.{}", i / 250, i % 250 + 1),
            )
            .json(&json!({}))
            .send()
            .await
            .unwrap()
            .status()
            .as_u16();
        if s == 429 {
            limited = true;
            break;
        }
    }
    assert!(limited, "the shared cap for unsigned calls holds");
    // the shared cap is spent; a signed note of the real partner is not counted in it
    let v = a.act(&ia, "pause").await;
    assert_eq!(v["told"], true, "{v}");
    assert_eq!(b.only().await["shown"], "paused_them");
}

#[tokio::test]
async fn old_log_lines_are_cleared_by_the_idle_sweep_with_an_index_not_per_call() {
    let (a, b) = (relay().await, relay().await);
    let (ia, _) = connect(&a, &b).await;
    let old = orch_relay::util::now() - 91 * 86400;
    b.sql(&format!(
        "INSERT INTO fed_log(at, dir, type, result, why) VALUES({old}, 'admin', 'invite', 'ok', 'old')"
    ));
    let old_lines = || -> i64 {
        b.app
            .db
            .lock()
            .unwrap()
            .query_row("SELECT COUNT(*) FROM fed_log WHERE why='old'", [], |r| {
                r.get(0)
            })
            .unwrap()
    };
    let plan: String = b
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "EXPLAIN QUERY PLAN DELETE FROM fed_log WHERE at < 1",
            [],
            |r| r.get(3),
        )
        .unwrap();
    assert!(plan.contains("fed_log_at"), "{plan}");
    // a partner call does no clean-up (b's admin routes would, so look in its database)
    assert_eq!(a.act(&ia, "pause").await["told"], true);
    assert_eq!(old_lines(), 1);
    orch_relay::idle::sweep(&b.app, orch_relay::util::now()).await;
    assert_eq!(old_lines(), 0);
}

/// B serves, at its own address and under its own key, a card that names C's relay id and a company name.
fn pose_as(b: &Relay, c: &Relay) -> Value {
    let card = forged_card(b, &b.signer(), &c.relay_id(), &b.base);
    *b.app.relay_card.lock().unwrap() = Some(card.to_string());
    card
}

fn log_whys(a: &Relay, id: &str) -> String {
    let c = a.app.db.lock().unwrap();
    let mut st = c
        .prepare("SELECT COALESCE(why,'') FROM fed_log WHERE partner=?1")
        .unwrap();
    let v: Vec<String> = st
        .query_map([id], |r| r.get(0))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    v.join("\n")
}

#[tokio::test]
async fn a_hello_claiming_a_partners_relay_id_under_another_code_is_refused() {
    // ORCH-3769: C is A's partner; B holds an invite from A and claims C's relay id under its own key.
    let (a, b, c) = (relay().await, relay().await, relay().await);
    let (ia, _) = connect(&a, &c).await;
    let card = pose_as(&b, &c);
    let p = partners::parse_invite(a.invite("x").await["text"].as_str().unwrap()).unwrap();
    let (s, v) = a
        .fed(
            "/fed/v1/hello",
            &hello_body(&card, &p, &a, &b.signer(), now_ms()),
        )
        .await;
    assert_eq!(
        (s, v["error"].as_str()),
        (409, Some("relay_id_taken")),
        "{v}"
    );
    // nothing stored, C still connected, and A's admin sees who claimed C's id
    let l = a.list().await;
    assert_eq!(l.len(), 1, "{l:?}");
    assert_eq!(l[0]["shown"], "connected");
    assert_eq!(l[0]["their_code"], c.code());
    assert!(log_whys(&a, &ia).contains(&b.base), "{}", log_whys(&a, &ia));
}

#[tokio::test]
async fn a_fake_claim_of_a_relay_id_that_came_first_does_not_keep_the_real_relay_out() {
    // ORCH-3769: B says hello first under C's relay id; A has a waiting row "C" with B's code.
    let (a, b, c) = (relay().await, relay().await, relay().await);
    let card = pose_as(&b, &c);
    let p = partners::parse_invite(a.invite("x").await["text"].as_str().unwrap()).unwrap();
    let (s, v) = a
        .fed(
            "/fed/v1/hello",
            &hello_body(&card, &p, &a, &b.signer(), now_ms()),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    let fake = a.only().await;
    assert_eq!(fake["relay_id"], c.relay_id());
    assert_eq!(fake["their_code"], b.code());

    // C answers a second invite of A: a hello never replaces a row, so it is refused with relay_id_taken and
    // names what to do
    let inv2 = a.invite("Real C").await;
    let (s, v) = c.accept(inv2["text"].as_str().unwrap()).await;
    assert_eq!(s, 502, "{v}");
    assert_eq!(v["error"], "refused_by_them", "{v}");
    assert!(
        v.to_string()
            .contains("Send their admin an invite from your relay"),
        "{v}"
    );
    assert!(c.list().await.is_empty());

    // A's admin pastes C's own invite: its code is checked at C's address, so it replaces the unconfirmed fake row
    let inv_c = c.invite("A").await;
    let (s, pa) = a.accept(inv_c["text"].as_str().unwrap()).await;
    assert_eq!(s, 201, "{pa}");
    assert_eq!(pa["their_code"], c.code());
    let l = a.list().await;
    assert_eq!(l.len(), 1, "one line per relay id, the newest: {l:?}");
    assert_eq!(l[0]["their_code"], c.code());
    let fake_id = fake["id"].as_str().unwrap();
    let (st, why): (String, String) = a
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT state, end_why FROM partners WHERE id=?1",
            [fake_id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .unwrap();
    assert_eq!((st.as_str(), why.as_str()), ("removed", "removed_by_you"));
    assert!(
        log_whys(&a, fake_id).contains("replaced"),
        "{}",
        log_whys(&a, fake_id)
    );

    // both admins confirm the codes: A and C are connected
    let ia = pa["id"].as_str().unwrap();
    let ic = c.only().await["id"].as_str().unwrap().to_string();
    a.act(ia, "confirm").await;
    assert_eq!(c.act(&ic, "confirm").await["shown"], "connected");
    assert_eq!(a.only().await["shown"], "connected");
}

#[tokio::test]
async fn a_pasted_invite_does_not_replace_a_partner_the_admin_confirmed() {
    // A confirmed B's code under C's relay id (the admin's own choice): C's invite does not push B out.
    let (a, b, c) = (relay().await, relay().await, relay().await);
    let card = pose_as(&b, &c);
    let p = partners::parse_invite(a.invite("x").await["text"].as_str().unwrap()).unwrap();
    assert_eq!(
        a.fed(
            "/fed/v1/hello",
            &hello_body(&card, &p, &a, &b.signer(), now_ms())
        )
        .await
        .0,
        200
    );
    let id = a.only().await["id"].as_str().unwrap().to_string();
    a.act(&id, "confirm").await;
    let inv_c = c.invite("A").await;
    let (s, v) = a.accept(inv_c["text"].as_str().unwrap()).await;
    assert_eq!(s, 409, "{v}");
    assert_eq!(a.only().await["their_code"], b.code());
}

#[tokio::test]
async fn a_row_replaced_by_an_invite_their_relay_refuses_comes_back() {
    // B claimed C's relay id first; A's admin pastes a C invite that is already used: C refuses it, so A keeps
    // the row it had (nothing is lost on a failed attempt).
    let (a, b, c, d) = (relay().await, relay().await, relay().await, relay().await);
    let card = pose_as(&b, &c);
    let p = partners::parse_invite(a.invite("x").await["text"].as_str().unwrap()).unwrap();
    assert_eq!(
        a.fed(
            "/fed/v1/hello",
            &hello_body(&card, &p, &a, &b.signer(), now_ms())
        )
        .await
        .0,
        200
    );
    let before = a.only().await;
    let inv_c = c.invite("A").await;
    assert_eq!(d.accept(inv_c["text"].as_str().unwrap()).await.0, 201);
    let (s, v) = a.accept(inv_c["text"].as_str().unwrap()).await;
    assert_eq!(
        (s, v["error"].as_str()),
        (502, Some("refused_by_them")),
        "{v}"
    );
    let after = a.only().await;
    assert_eq!(after["id"], before["id"]);
    assert_eq!(after["state"], "waiting");
    assert_eq!(after["end_why"], Value::Null);
}

#[tokio::test]
async fn unsigned_or_badly_signed_notes_naming_a_partner_write_at_most_one_log_line_a_minute() {
    // A relay id is public, so anyone can name a partner; nothing is signed yet, so the log must not grow per call.
    let (a, b, c) = (relay().await, relay().await, relay().await);
    connect(&a, &b).await;
    let conn: String = b
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT conn_id FROM partners", [], |r| r.get(0))
        .unwrap();
    let count = |q: &str| -> i64 {
        b.app
            .db
            .lock()
            .unwrap()
            .query_row(q, [], |r| r.get(0))
            .unwrap()
    };
    let refused = "SELECT COUNT(*) FROM fed_log WHERE dir='in' AND result='refused'";
    let before = count(refused);
    let t = now_ms();
    for i in 0..100 {
        let v = json!({"v": 1, "type": "relay-state", "conn_id": conn, "from_relay": a.relay_id(),
            "to_relay": b.relay_id(), "state": "removed", "created_ms": t + i});
        let bytes = partners::compact(&partners::STATE_FIELDS, &v);
        // half with no real signature at all, half signed by a stranger (C) in A's name
        let sig = if i % 2 == 0 {
            vec![7u8; 64]
        } else {
            c.signer()
                .sign(&relaycard::signature_input("relay-state", &bytes))
                .to_bytes()
                .to_vec()
        };
        // each call from its own source address (X-Forwarded-For, trusted from this machine), so the per-source
        // caps of ORCH-3987 do not answer instead of the check this test is about
        let resp = reqwest::Client::new()
            .post(format!("{}/fed/v1/state", b.base))
            .header("X-Forwarded-For", format!("198.51.100.{}", i + 1))
            .json(&json!({"note": URL_SAFE_NO_PAD.encode(&bytes), "sig": URL_SAFE_NO_PAD.encode(&sig)}))
            .send()
            .await
            .unwrap();
        let s = resp.status().as_u16();
        let r: Value = resp.json().await.unwrap();
        assert_eq!((s, r["error"].as_str()), (401, Some("unknown_key")), "{r}");
    }
    assert_eq!(count(refused) - before, 1, "100 bad notes, one log line");
    assert_eq!(b.only().await["state"], "active");
    // the partner itself still gets through, and its notes are logged as before
    assert_eq!(note(&a, &b, &conn, "paused", now_ms()).await.0, 200);
    assert_eq!(b.only().await["paused_them"], true);
    assert_eq!(
        count("SELECT COUNT(*) FROM fed_log WHERE dir='in' AND type='paused' AND result='ok'"),
        1
    );
}

#[tokio::test]
async fn the_partner_log_keeps_at_most_its_row_cap() {
    let (a, b) = (relay().await, relay().await);
    connect(&a, &b).await;
    {
        let mut db = b.app.db.lock().unwrap();
        let tx = db.transaction().unwrap();
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        for _ in 0..partners::FED_LOG_MAX_ROWS + 50 {
            tx.execute(
                "INSERT INTO fed_log(at, dir, type, result) VALUES(?1, 'in', 'state', 'refused')",
                [now],
            )
            .unwrap();
        }
        tx.commit().unwrap();
    }
    let one = |q: &str| -> i64 {
        b.app
            .db
            .lock()
            .unwrap()
            .query_row(q, [], |r| r.get(0))
            .unwrap()
    };
    let admin_before = one("SELECT COUNT(*) FROM fed_log WHERE dir!='in'");
    assert!(admin_before > 0);
    let newest = one("SELECT MAX(seq) FROM fed_log");
    // any partner call runs the sweep first
    b.list().await;
    assert_eq!(
        one("SELECT COUNT(*) FROM fed_log WHERE dir='in'"),
        partners::FED_LOG_MAX_ROWS
    );
    // the newest stayed, and what admins did or we sent is never pushed out
    assert_eq!(one("SELECT MAX(seq) FROM fed_log"), newest);
    assert_eq!(
        one("SELECT COUNT(*) FROM fed_log WHERE dir!='in'"),
        admin_before
    );
}

fn old_log_line(r: &Relay) {
    r.app
        .db
        .lock()
        .unwrap()
        .execute(
            "INSERT INTO fed_log(at, dir, type, result) VALUES(1, 'in', 'hello', 'refused')",
            [],
        )
        .unwrap();
}

fn old_log_lines(r: &Relay) -> i64 {
    r.app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM fed_log WHERE at=1", [], |x| x.get(0))
        .unwrap()
}

#[tokio::test]
async fn calls_over_the_cap_are_refused_without_waiting_for_the_database() {
    // ORCH-3686: a flood must not queue on the one database lock the workspace API, inbox and admin share.
    let a = relay().await;
    a.invite("Flood").await;
    let mut n = 0;
    while a.fed("/fed/v1/hello", &json!({})).await.0 != 429 {
        n += 1;
        assert!(n <= 2 * partners::FED_CALLS_PER_MINUTE, "never capped");
    }
    // Hold the database lock in another thread: the next call over the cap must not wait for it.
    let db = a.app.clone();
    let (held_tx, held_rx) = std::sync::mpsc::channel();
    let holder = std::thread::spawn(move || {
        let _c = db.db.lock().unwrap();
        held_tx.send(()).unwrap();
        std::thread::sleep(std::time::Duration::from_secs(3));
    });
    held_rx.recv().unwrap();
    let t0 = std::time::Instant::now();
    let s = a.fed("/fed/v1/hello", &json!({})).await.0;
    let waited = t0.elapsed();
    holder.join().unwrap();
    assert_eq!(s, 429);
    assert!(
        waited < std::time::Duration::from_secs(2),
        "waited {waited:?}"
    );
}

#[tokio::test]
async fn outside_calls_clean_the_partner_log_at_most_once_a_minute() {
    let a = relay().await;
    a.invite("Sweep").await;
    old_log_line(&a);
    a.fed("/fed/v1/hello", &json!({})).await;
    assert_eq!(old_log_lines(&a), 0, "the first call cleans");
    old_log_line(&a);
    for _ in 0..5 {
        a.fed("/fed/v1/hello", &json!({})).await;
    }
    assert_eq!(old_log_lines(&a), 1, "no second clean within the minute");
    // the admin page still cleans on every load
    a.list().await;
    assert_eq!(old_log_lines(&a), 0);
}

#[tokio::test]
async fn the_partner_log_is_cleaned_by_time_through_an_index() {
    let a = relay().await;
    let plan: Vec<String> = a
        .app
        .db
        .lock()
        .unwrap()
        .prepare("EXPLAIN QUERY PLAN DELETE FROM fed_log WHERE at < ?1")
        .unwrap()
        .query_map([0], |r| r.get::<_, String>(3))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    assert!(plan.iter().any(|p| p.contains("fed_log_at")), "{plan:?}");
}

#[tokio::test]
async fn a_waiting_partner_past_24_hours_closes_the_routes_at_once_between_log_cleans() {
    // The log is cleaned at most once a minute; expiring a waiting partner must not wait for that.
    let (c, d) = (relay().await, relay().await);
    invite_and_accept(&c, &d).await;
    assert_ne!(
        d.fed("/fed/v1/hello", &json!({})).await.0,
        404,
        "open while waiting"
    );
    d.sql("UPDATE partners SET created_at = created_at - 86401");
    assert_eq!(d.fed("/fed/v1/hello", &json!({})).await.0, 404);
    let n: i64 = d
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT COUNT(*) FROM partners WHERE state='removed' AND end_why='expired'",
            [],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(n, 1);
}
