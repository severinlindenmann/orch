//! The relay's own keys and its signed card (ORCH-3383, contracts/relay-partners.md sections 2 and 3), on two
//! test relays in one process: keys made once and kept, the card at /.well-known/orch-relay verifies against
//! the relay's own address and code, the other relay's code or address is refused, and lost keys are never
//! replaced without the admin's --confirm-lost.
use orch_relay::push::FakePusher;
use orch_relay::relaycard::{self, CardError, Expect};
use orch_relay::state::{App, AppState, Config};
use rand::Rng;
use serde_json::{json, Value};
use std::future::IntoFuture;
use std::path::Path;
use std::sync::Arc;

const ADMIN: &str = "admin-token-for-tests-0123456789abcdef";
const MASTER: [u8; 32] = [7u8; 32];

struct Relay {
    base: String,
    admin: String,
    app: AppState,
    origin: String,
}

async fn bind() -> tokio::net::TcpListener {
    loop {
        let p = rand::thread_rng().gen_range(19000..20000);
        if let Ok(l) = tokio::net::TcpListener::bind(("127.0.0.1", p)).await {
            return l;
        }
    }
}

fn app(dir: &Path, origin: &str, master: [u8; 32]) -> AppState {
    let cfg = Config {
        public_listen: String::new(),
        admin_listen: String::new(),
        data_dir: dir.to_path_buf(),
        master_key_file: dir.join("master.key"),
        admin_token: ADMIN.into(),
        public_url: origin.into(),
        install_ref: "develop".into(),
        apns: None,
        update_note: dir.join("update-note.json"),
    };
    App::new(cfg, master, Arc::new(FakePusher::default())).unwrap()
}

async fn relay(dir: &Path, origin: &str, master: [u8; 32]) -> Relay {
    let (pl, al) = (bind().await, bind().await);
    let base = format!("http://{}", pl.local_addr().unwrap());
    let admin = format!("http://{}", al.local_addr().unwrap());
    let app = app(dir, origin, master);
    tokio::spawn(
        axum::serve(
            pl,
            orch_relay::api::router(app.clone())
                .into_make_service_with_connect_info::<std::net::SocketAddr>(),
        )
        .into_future(),
    );
    tokio::spawn(axum::serve(al, orch_relay::admin::router(app.clone())).into_future());
    Relay {
        base,
        admin,
        app,
        origin: origin.into(),
    }
}

impl Relay {
    async fn card(&self) -> (u16, Option<String>, String) {
        let r = reqwest::get(format!("{}/.well-known/orch-relay", self.base))
            .await
            .unwrap();
        let cc = r
            .headers()
            .get("cache-control")
            .map(|v| v.to_str().unwrap().to_string());
        (r.status().as_u16(), cc, r.text().await.unwrap())
    }

    async fn admin_call(&self, method: &str, path: &str, body: Option<Value>) -> (u16, Value) {
        let m = reqwest::Method::from_bytes(method.as_bytes()).unwrap();
        let mut r = reqwest::Client::new()
            .request(m, format!("{}{}", self.admin, path))
            .header("X-Orch-Admin", ADMIN);
        if let Some(b) = body {
            r = r.json(&b);
        }
        let resp = r.send().await.unwrap();
        let s = resp.status().as_u16();
        (s, resp.json().await.unwrap_or(Value::Null))
    }

    fn key_rows(&self) -> (i64, i64) {
        let c = self.app.db.lock().unwrap();
        let all = c
            .query_row("SELECT COUNT(*) FROM relay_keys", [], |r| r.get(0))
            .unwrap();
        let cur = c
            .query_row(
                "SELECT COUNT(*) FROM relay_keys WHERE state='current'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        (all, cur)
    }
}

fn expect<'a>(origin: &'a str, fp: Option<&'a str>) -> Expect<'a> {
    Expect {
        origin: Some(origin),
        fingerprint: fp,
        relay_id: None,
        allow_loopback_http: false,
    }
}

#[tokio::test]
async fn keys_made_once_card_signed_and_kept_after_restart() {
    let dir = tempfile::tempdir().unwrap();
    let a = relay(dir.path(), "https://relay-a.test", MASTER).await;
    assert_eq!(a.key_rows(), (2, 2), "one signing key and one box key");

    let (s, cc, body) = a.card().await;
    assert_eq!(s, 200, "{body}");
    assert_eq!(cc.as_deref(), Some("public, max-age=300"));
    let card = relaycard::verify_card(body.as_bytes(), &expect(&a.origin, None)).unwrap();
    assert_eq!(card.origin, "https://relay-a.test");
    assert_eq!(card.name, "relay-a.test");
    assert_eq!(card.seq, 1);
    assert!(card.relay_id.starts_with("rl_"));
    assert!(relaycard::box_key_ok(&card.box_key));

    // the admin page shows the same code, 8 groups of 4
    let (s, info) = a.admin_call("GET", "/admin/api/relay-card", None).await;
    assert_eq!(s, 200, "{info}");
    assert_eq!(info["state"], "ready");
    let fp = info["fingerprint"].as_str().unwrap();
    assert_eq!(fp, card.fingerprint());
    assert_eq!(fp.len(), 39);
    assert!(fp.split(' ').all(|g| g.len() == 4) && fp.split(' ').count() == 8);
    assert_eq!(info["relay_id"], card.relay_id.as_str());
    assert!(relaycard::verify_card(body.as_bytes(), &expect(&a.origin, Some(fp))).is_ok());

    // the same card twice (partners pin the bytes), and the same after a restart: no new keys
    assert_eq!(a.card().await.2, body);
    drop(a);
    let again = relay(dir.path(), "https://relay-a.test", MASTER).await;
    assert_eq!(again.key_rows(), (2, 2));
    assert_eq!(again.card().await.2, body);
}

#[tokio::test]
async fn two_relays_have_their_own_keys_and_refuse_each_others_code() {
    let (da, db) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
    let a = relay(da.path(), "https://relay-a.test", MASTER).await;
    let b = relay(db.path(), "https://relay-b.test:8443", MASTER).await;
    let (ba, bb) = (a.card().await.2, b.card().await.2);
    let ca = relaycard::verify_card(ba.as_bytes(), &Expect::default()).unwrap();
    let cb = relaycard::verify_card(bb.as_bytes(), &Expect::default()).unwrap();
    assert_ne!(ca.sign_key, cb.sign_key);
    assert_ne!(ca.box_key, cb.box_key);
    assert_ne!(ca.relay_id, cb.relay_id);
    assert_eq!(cb.origin, "https://relay-b.test:8443");

    // A's card where B's code was expected (a hijacked address), or fetched from B's address: refused
    let fb = cb.fingerprint();
    assert_eq!(
        relaycard::verify_card(ba.as_bytes(), &expect(&a.origin, Some(&fb))),
        Err(CardError::WrongFingerprint)
    );
    assert_eq!(
        relaycard::verify_card(ba.as_bytes(), &expect(&b.origin, None)),
        Err(CardError::WrongOrigin)
    );
    assert_eq!(
        relaycard::verify_card(
            ba.as_bytes(),
            &Expect {
                relay_id: Some(&cb.relay_id),
                ..Default::default()
            }
        ),
        Err(CardError::WrongRelay)
    );

    // A's card with B's signature: refused
    let oa: Value = serde_json::from_str(&ba).unwrap();
    let ob: Value = serde_json::from_str(&bb).unwrap();
    let mixed = json!({"card": oa["card"], "sig": ob["sig"]}).to_string();
    assert_eq!(
        relaycard::verify_card(mixed.as_bytes(), &Expect::default()),
        Err(CardError::BadSignature)
    );
}

#[tokio::test]
async fn a_changed_card_is_refused() {
    use base64::engine::general_purpose::URL_SAFE_NO_PAD;
    use base64::Engine;
    let dir = tempfile::tempdir().unwrap();
    let a = relay(dir.path(), "https://relay-a.test", MASTER).await;
    let o: Value = serde_json::from_str(&a.card().await.2).unwrap();
    let bytes = URL_SAFE_NO_PAD.decode(o["card"].as_str().unwrap()).unwrap();
    let text = String::from_utf8(bytes).unwrap();
    for changed in [
        text.replace("relay-a.test\",\"origin", "relay-x.test\",\"origin"),
        text.replace("\"seq\":1", "\"seq\":2"),
        text.replace("https://relay-a.test", "https://relay-x.test"),
    ] {
        assert_ne!(changed, text);
        let body = json!({"card": URL_SAFE_NO_PAD.encode(changed.as_bytes()), "sig": o["sig"]})
            .to_string();
        assert_eq!(
            relaycard::verify_card(body.as_bytes(), &Expect::default()),
            Err(CardError::BadSignature),
            "{changed}"
        );
    }
}

#[tokio::test]
async fn a_new_name_or_address_raises_seq_with_the_same_keys() {
    let dir = tempfile::tempdir().unwrap();
    let a = relay(dir.path(), "https://relay-a.test", MASTER).await;
    let c1 = relaycard::verify_card(a.card().await.2.as_bytes(), &Expect::default()).unwrap();
    drop(a);
    let moved = relay(dir.path(), "https://relay-new.test", MASTER).await;
    let c2 = relaycard::verify_card(moved.card().await.2.as_bytes(), &Expect::default()).unwrap();
    assert_eq!((c2.seq, c2.origin.as_str()), (2, "https://relay-new.test"));
    assert_eq!(c2.sign_key, c1.sign_key);
    assert_eq!(c2.relay_id, c1.relay_id, "a move keeps the relay id");
}

#[tokio::test]
async fn lost_keys_are_never_replaced_by_themselves() {
    let dir = tempfile::tempdir().unwrap();
    let a = relay(dir.path(), "https://relay-a.test", MASTER).await;
    let before = relaycard::verify_card(a.card().await.2.as_bytes(), &Expect::default()).unwrap();
    // keys fine: new keys are refused, with or without the confirm word
    let (s, v) = a
        .admin_call(
            "POST",
            "/admin/api/relay-keys/new",
            Some(json!({"confirm": "lost"})),
        )
        .await;
    assert_eq!(s, 409, "{v}");
    let (s, _) = a
        .admin_call("POST", "/admin/api/relay-keys/new", Some(json!({})))
        .await;
    assert_eq!(s, 422);
    a.app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM relay_keys", [])
        .unwrap();
    drop(a);

    // restart: still no keys, no card, the admin page says lost
    let a = relay(dir.path(), "https://relay-a.test", MASTER).await;
    assert_eq!(a.key_rows(), (0, 0));
    let (s, _, body) = a.card().await;
    assert_eq!(s, 503, "{body}");
    assert!(body.contains("no_card"));
    let (_, info) = a.admin_call("GET", "/admin/api/relay-card", None).await;
    assert_eq!(info["state"], "lost");
    assert!(info.get("fingerprint").is_none());

    // only the admin's confirm makes new keys: a new code, the same relay id, the next seq
    let (s, _) = a
        .admin_call("POST", "/admin/api/relay-keys/new", None)
        .await;
    assert_eq!(s, 422);
    let (s, info) = a
        .admin_call(
            "POST",
            "/admin/api/relay-keys/new",
            Some(json!({"confirm": "lost"})),
        )
        .await;
    assert_eq!(s, 200, "{info}");
    assert_eq!(info["state"], "ready");
    let after = relaycard::verify_card(a.card().await.2.as_bytes(), &Expect::default()).unwrap();
    assert_ne!(after.sign_key, before.sign_key);
    assert_ne!(after.fingerprint(), before.fingerprint());
    assert_eq!(after.relay_id, before.relay_id);
    assert_eq!(after.seq, before.seq + 1);
}

#[tokio::test]
async fn a_different_master_key_counts_as_lost() {
    let dir = tempfile::tempdir().unwrap();
    let a = relay(dir.path(), "https://relay-a.test", MASTER).await;
    assert_eq!(a.card().await.0, 200);
    drop(a);
    let b = relay(dir.path(), "https://relay-a.test", [8u8; 32]).await;
    assert_eq!(b.card().await.0, 503);
    assert_eq!(
        b.key_rows(),
        (2, 2),
        "the old sealed keys are not overwritten"
    );
    let (_, info) = b.admin_call("GET", "/admin/api/relay-card", None).await;
    assert_eq!(info["state"], "lost");
}

#[tokio::test]
async fn admin_routes_need_the_admin_token() {
    let dir = tempfile::tempdir().unwrap();
    let a = relay(dir.path(), "https://relay-a.test", MASTER).await;
    let c = reqwest::Client::new();
    let r = c
        .get(format!("{}/admin/api/relay-card", a.admin))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status().as_u16(), 401);
    let r = c
        .post(format!("{}/admin/api/relay-keys/new", a.admin))
        .json(&json!({"confirm": "lost"}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status().as_u16(), 401);
    // the card is public and holds no secret
    let body = a.card().await.2;
    assert!(!body.contains("secret"));
}

#[tokio::test]
async fn a_relay_signature_cannot_pass_as_a_workspace_message() {
    // the relay purposes are their own list: msgsig refuses them, and the card purpose is not a msgsig purpose
    assert!(
        std::panic::catch_unwind(|| orch_relay::msgsig::signature_input("relay-card", b"x"))
            .is_err()
    );
    assert!(std::panic::catch_unwind(|| relaycard::signature_input("msg", b"x")).is_err());
}

#[tokio::test]
async fn an_http_address_gets_no_card() {
    // the card must name an https address; a relay set up with http serves none rather than a card nobody accepts
    let dir = tempfile::tempdir().unwrap();
    let a = relay(dir.path(), "http://relay-a.test", MASTER).await;
    let (s, _, body) = a.card().await;
    assert_eq!(s, 503, "{body}");
    let (_, info) = a.admin_call("GET", "/admin/api/relay-card", None).await;
    assert_eq!(info["state"], "ready", "the keys are made all the same");
    assert_eq!(info["card_served"], false);
}

#[tokio::test]
async fn a_long_host_name_is_cut_to_80_characters() {
    let dir = tempfile::tempdir().unwrap();
    let host = format!("{}.example", "r".repeat(60)) + &format!(".{}.test", "s".repeat(40));
    let a = relay(dir.path(), &format!("https://{host}"), MASTER).await;
    let (s, _, body) = a.card().await;
    assert_eq!(s, 200, "{body}");
    let card = relaycard::verify_card(body.as_bytes(), &Expect::default()).unwrap();
    assert_eq!(card.name.chars().count(), 80);
}
