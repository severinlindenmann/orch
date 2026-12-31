//! Web Push to the web app (ORCH-4142, proposal of ORCH-4137 sections 5 and 6): a new question or text reaches a
//! browser that turned notifications on, the way APNs reaches the phone.
//!
//! - The relay's VAPID key (RFC 8292, ES256) comes from its master key: no new key file, the same key after every
//!   restart, so the browsers' notification addresses stay valid.
//! - A browser's notification address goes only to the known push services (Google, Mozilla, Apple, Microsoft)
//!   over https, never to a private address (looked up on every send), with short timeouts.
//! - The payload is encrypted from the relay to that browser (RFC 8291, aes128gcm): the push service sees nothing.
//!   It carries the same words as the phone's push, and the workspace's envelope when it may ride (the browser's
//!   worker checks it and shows the words only then; see relay/web/sw.js).
use crate::crypto::Key;
use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes128Gcm, Nonce};
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use hmac::{Hmac, Mac};
use p256::elliptic_curve::sec1::ToEncodedPoint;
use p256::{PublicKey, SecretKey};
use serde_json::{json, Value};
use sha2::Sha256;

/// The push services a browser's notification address may point to: (host, whole name or any name under it).
pub const PUSH_HOSTS: [(&str, bool); 5] = [
    ("fcm.googleapis.com", false), // Chrome, Edge on Android, Samsung Internet
    ("updates.push.services.mozilla.com", false), // Firefox
    ("web.push.apple.com", false), // Safari on macOS, iPhone and iPad home screen apps
    ("push.apple.com", true),
    ("notify.windows.com", true), // Edge on Windows (wns2-….notify.windows.com)
];

/// The largest payload before encryption: one 4096-byte record less the padding mark and the AEAD tag.
pub const MAX_PLAIN: usize = 3800;
/// How long a push service keeps a push for a browser that is offline.
pub const TTL_SECS: i64 = 24 * 3600;
/// How long one VAPID token is valid (RFC 8292 allows up to 24 h).
const JWT_SECS: i64 = 12 * 3600;

fn hmac256(key: &[u8], parts: &[&[u8]]) -> [u8; 32] {
    let mut m = <Hmac<Sha256> as Mac>::new_from_slice(key).expect("hmac key");
    for p in parts {
        m.update(p);
    }
    m.finalize().into_bytes().into()
}

// ---------- the relay's VAPID key ----------

/// The VAPID private key: HMAC-SHA-256 of the master key over a fixed label (and a counter, in the rare case a
/// result is not a valid P-256 scalar).
pub fn vapid_secret(master: &Key) -> SecretKey {
    for n in 0u8..=255 {
        let d = hmac256(master, &[b"orch-relay web push vapid v1", &[n]]);
        if let Ok(k) = SecretKey::from_bytes(&d.into()) {
            return k;
        }
    }
    unreachable!("256 tries without a P-256 scalar")
}

/// The public half the browser subscribes with (`applicationServerKey`): 65 bytes uncompressed, base64url.
pub fn vapid_public(master: &Key) -> String {
    B64URL.encode(
        vapid_secret(master)
            .public_key()
            .to_encoded_point(false)
            .as_bytes(),
    )
}

/// The `Authorization` header for one push service (`aud` = its origin), valid `JWT_SECS`.
pub fn vapid_header(master: &Key, endpoint: &url::Url, contact: &str, now: i64) -> String {
    use p256::pkcs8::EncodePrivateKey;
    let aud = endpoint.origin().ascii_serialization();
    let der = vapid_secret(master)
        .to_pkcs8_der()
        .expect("a P-256 key as PKCS#8");
    let token = jsonwebtoken::encode(
        &jsonwebtoken::Header::new(jsonwebtoken::Algorithm::ES256),
        &json!({"aud": aud, "exp": now + JWT_SECS, "sub": contact}),
        &jsonwebtoken::EncodingKey::from_ec_der(der.as_bytes()),
    )
    .expect("ES256 over a short text");
    format!("vapid t={token}, k={}", vapid_public(master))
}

/// The `sub` claim: an https address of this relay (Apple refuses a token without one).
pub fn contact(public_url: &str) -> String {
    let u = public_url.trim_end_matches('/');
    if u.starts_with("https://") {
        u.to_string()
    } else {
        "mailto:relay@invalid".into()
    }
}

// ---------- a browser's notification address ----------

/// What a browser gave at "Turn on notifications" (`PushSubscription.toJSON()`), checked.
#[derive(Debug, Clone, PartialEq)]
pub struct Sub {
    pub endpoint: String,
    pub p256dh: [u8; 65],
    pub auth: [u8; 16],
}

const BAD_ADDRESS: &str = "This notification address is not one of the known push services.";

/// Only https on port 443 to one of `PUSH_HOSTS`, no user part, at most 1024 characters.
pub fn endpoint_ok(raw: &str) -> Result<url::Url, String> {
    if raw.len() > 1024 {
        return Err(BAD_ADDRESS.into());
    }
    let u = url::Url::parse(raw).map_err(|_| BAD_ADDRESS.to_string())?;
    let host = match u.host() {
        Some(url::Host::Domain(h)) => h.to_ascii_lowercase(),
        _ => return Err(BAD_ADDRESS.into()),
    };
    let known = PUSH_HOSTS
        .iter()
        .any(|(h, under)| host == *h || (*under && host.ends_with(&format!(".{h}"))));
    if u.scheme() != "https"
        || !known
        || u.port().is_some_and(|p| p != 443)
        || !u.username().is_empty()
        || u.password().is_some()
        || u.fragment().is_some()
    {
        return Err(BAD_ADDRESS.into());
    }
    Ok(u)
}

/// `{endpoint, keys: {p256dh, auth}}` as the browser sends it.
pub fn parse_sub(v: &Value) -> Result<Sub, String> {
    let endpoint = v["endpoint"].as_str().unwrap_or("");
    endpoint_ok(endpoint)?;
    let bad = || "This browser sent notification keys that do not fit.".to_string();
    let p = B64URL
        .decode(
            v["keys"]["p256dh"]
                .as_str()
                .unwrap_or("")
                .trim_end_matches('='),
        )
        .map_err(|_| bad())?;
    let a = B64URL
        .decode(
            v["keys"]["auth"]
                .as_str()
                .unwrap_or("")
                .trim_end_matches('='),
        )
        .map_err(|_| bad())?;
    let p256dh: [u8; 65] = p.try_into().map_err(|_| bad())?;
    let auth: [u8; 16] = a.try_into().map_err(|_| bad())?;
    PublicKey::from_sec1_bytes(&p256dh).map_err(|_| bad())?;
    Ok(Sub {
        endpoint: endpoint.to_string(),
        p256dh,
        auth,
    })
}

impl Sub {
    pub fn to_json(&self) -> Value {
        json!({"endpoint": self.endpoint, "keys": {"p256dh": B64URL.encode(self.p256dh),
            "auth": B64URL.encode(self.auth)}})
    }
}

/// Stored sealed with the master key (the address works as a key to this browser's notifications).
pub fn seal_sub(master: &Key, pid: &str, s: &Sub) -> String {
    B64URL.encode(crate::crypto::seal(
        master,
        &format!("web_push:{pid}"),
        s.to_json().to_string().as_bytes(),
    ))
}

pub fn open_sub(master: &Key, pid: &str, stored: &str) -> Option<Sub> {
    let raw = B64URL.decode(stored).ok()?;
    let plain = crate::crypto::open(master, &format!("web_push:{pid}"), &raw)?;
    parse_sub(&serde_json::from_slice(&plain).ok()?).ok()
}

// ---------- RFC 8291 ----------

/// The aes128gcm body for one browser: salt, record size, the relay's one-time public key, then one record.
pub fn encrypt(sub: &Sub, plain: &[u8]) -> Result<Vec<u8>, String> {
    let mut rng = rand::rngs::OsRng;
    let as_secret = SecretKey::random(&mut rng);
    let mut salt = [0u8; 16];
    rand::RngCore::fill_bytes(&mut rng, &mut salt);
    encrypt_with(&as_secret, &salt, sub, plain)
}

/// `encrypt` with the one-time key and salt given (the RFC 8291 example in the tests).
pub fn encrypt_with(
    as_secret: &SecretKey,
    salt: &[u8; 16],
    sub: &Sub,
    plain: &[u8],
) -> Result<Vec<u8>, String> {
    if plain.len() > MAX_PLAIN {
        return Err("the push is too long".into());
    }
    let ua = PublicKey::from_sec1_bytes(&sub.p256dh).map_err(|_| "bad browser key")?;
    let as_pub = as_secret.public_key().to_encoded_point(false);
    let shared = p256::ecdh::diffie_hellman(as_secret.to_nonzero_scalar(), ua.as_affine());
    let prk_key = hmac256(&sub.auth, &[shared.raw_secret_bytes().as_slice()]);
    let ikm = hmac256(
        &prk_key,
        &[b"WebPush: info\0", &sub.p256dh, as_pub.as_bytes(), &[1]],
    );
    let prk = hmac256(salt, &[&ikm]);
    let cek = hmac256(&prk, &[b"Content-Encoding: aes128gcm\0", &[1]]);
    let nonce = hmac256(&prk, &[b"Content-Encoding: nonce\0", &[1]]);
    let mut record = plain.to_vec();
    record.push(2); // the last (and only) record
    let ct = Aes128Gcm::new_from_slice(&cek[..16])
        .map_err(|_| "aes key")?
        .encrypt(
            Nonce::from_slice(&nonce[..12]),
            Payload {
                msg: &record,
                aad: b"",
            },
        )
        .map_err(|_| "encrypt")?;
    let mut out = Vec::with_capacity(86 + ct.len());
    out.extend_from_slice(salt);
    out.extend_from_slice(&4096u32.to_be_bytes());
    out.push(65);
    out.extend_from_slice(as_pub.as_bytes());
    out.extend_from_slice(&ct);
    Ok(out)
}

// ---------- the payload ----------

/// The browser's payload from the phone's (`phone::push_message`): the same words, ids and envelope, without the
/// APNs wrapper. The envelope stays out when the whole would not fit one record.
pub fn payload_from_apns(apns: &Value) -> Vec<u8> {
    let mut p = json!({
        "title": apns["aps"]["alert"]["title"],
        "body": apns["aps"]["alert"]["body"],
        "workspace": apns["workspace"],
    });
    for k in [
        "message_id",
        "text_id",
        "type",
        "msg_type",
        "ticket",
        "key",
        "news",
        "envelope",
    ] {
        if !apns[k].is_null() {
            p[k] = apns[k].clone();
        }
    }
    if !apns["news"].is_null() && apns["aps"]["sound"].is_null() {
        p["silent"] = true.into();
    }
    let mut out = serde_json::to_vec(&p).unwrap_or_default();
    if out.len() > MAX_PLAIN {
        p.as_object_mut().map(|o| o.remove("envelope"));
        out = serde_json::to_vec(&p).unwrap_or_default();
    }
    if out.len() > MAX_PLAIN {
        // the words alone are cut to 120 characters, so only a very long name or id gets here
        p["body"] = Value::Null;
        out = serde_json::to_vec(&p).unwrap_or_default();
    }
    out
}

// ---------- sending ----------

/// The transport, behind a trait: the real one goes over https to the checked push service; tests record.
#[async_trait::async_trait]
pub trait WebSend: Send + Sync {
    /// The push service's answer status, or `None` when it could not be reached.
    async fn post(
        &self,
        endpoint: &str,
        headers: Vec<(&'static str, String)>,
        body: Vec<u8>,
    ) -> Option<u16>;
}

pub struct Https;

#[async_trait::async_trait]
impl WebSend for Https {
    async fn post(
        &self,
        endpoint: &str,
        headers: Vec<(&'static str, String)>,
        body: Vec<u8>,
    ) -> Option<u16> {
        let u = endpoint_ok(endpoint).ok()?;
        let host = u.host_str()?.to_string();
        let addrs = crate::subs_push::resolve_public(&host, 443).await.ok()?;
        let client = reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .no_proxy()
            .https_only(true)
            .connect_timeout(std::time::Duration::from_secs(5))
            .timeout(std::time::Duration::from_secs(10))
            .resolve_to_addrs(&host, &addrs)
            .build()
            .ok()?;
        let mut req = client.post(u).header("user-agent", "orch-relay");
        for (k, v) in headers {
            req = req.header(k, v);
        }
        // the answer body is never read
        req.body(body)
            .send()
            .await
            .ok()
            .map(|r| r.status().as_u16())
    }
}

/// Test relays only (the browser click-through, relay/tests/browser-page/install.mjs):
/// `ORCH_RELAY_TEST_WEBPUSH_TO=http://127.0.0.1:<port>/…` sends every browser push there instead of to the push
/// service, with the real address in `x-orch-endpoint`. Anything else in it is ignored; a real relay never sets it.
pub fn test_sender() -> Option<std::sync::Arc<dyn WebSend>> {
    let raw = std::env::var("ORCH_RELAY_TEST_WEBPUSH_TO").ok()?;
    let u = url::Url::parse(&raw).ok()?;
    let local = u.scheme() == "http"
        && u.host() == Some(url::Host::Ipv4(std::net::Ipv4Addr::LOCALHOST))
        && u.port().is_some();
    if !local {
        return None;
    }
    tracing::warn!("browser pushes go to {raw} (test relay only)");
    Some(std::sync::Arc::new(Loopback(raw)))
}

struct Loopback(String);

#[async_trait::async_trait]
impl WebSend for Loopback {
    async fn post(
        &self,
        endpoint: &str,
        headers: Vec<(&'static str, String)>,
        body: Vec<u8>,
    ) -> Option<u16> {
        let mut req = reqwest::Client::new()
            .post(&self.0)
            .header("x-orch-endpoint", endpoint);
        for (k, v) in headers {
            req = req.header(k, v);
        }
        req.body(body)
            .send()
            .await
            .ok()
            .map(|r| r.status().as_u16())
    }
}

/// Tests: every push is kept (endpoint, headers, body) and answered with `status`.
/// One push as the push service got it: (address, headers, encrypted body).
pub type Sent = (String, Vec<(&'static str, String)>, Vec<u8>);

pub struct FakeSend {
    pub sent: std::sync::Mutex<Vec<Sent>>,
    pub status: std::sync::Mutex<u16>,
}

impl Default for FakeSend {
    fn default() -> Self {
        FakeSend {
            sent: Default::default(),
            status: std::sync::Mutex::new(201),
        }
    }
}

#[async_trait::async_trait]
impl WebSend for FakeSend {
    async fn post(
        &self,
        endpoint: &str,
        headers: Vec<(&'static str, String)>,
        body: Vec<u8>,
    ) -> Option<u16> {
        self.sent
            .lock()
            .unwrap()
            .push((endpoint.to_string(), headers, body));
        Some(*self.status.lock().unwrap())
    }
}

/// Send one payload to each browser (phone id, its address), all at once. An address the push service says is
/// gone (404, 410) is forgotten.
pub async fn send_all(
    app: &crate::state::AppState,
    targets: Vec<(String, Sub)>,
    plain: &[u8],
    urgent: bool,
) {
    let sender = app.web_send.lock().unwrap().clone();
    let contact = contact(&app.cfg.public_url);
    let sends = targets.into_iter().map(|(pid, sub)| {
        let sender = sender.clone();
        let contact = contact.clone();
        async move {
            let Ok(u) = endpoint_ok(&sub.endpoint) else {
                return;
            };
            let Ok(body) = encrypt(&sub, plain) else {
                return;
            };
            let headers = vec![
                (
                    "authorization",
                    vapid_header(&app.key, &u, &contact, crate::util::now()),
                ),
                ("content-encoding", "aes128gcm".to_string()),
                ("content-type", "application/octet-stream".to_string()),
                ("ttl", TTL_SECS.to_string()),
                (
                    "urgency",
                    if urgent { "high" } else { "normal" }.to_string(),
                ),
            ];
            match sender.post(&sub.endpoint, headers, body).await {
                Some(404 | 410) => {
                    let c = app.db.lock().unwrap();
                    let _ = c.execute("UPDATE phones SET web_push=NULL WHERE id=?1", [&pid]);
                }
                Some(s) if s < 300 => {}
                other => tracing::warn!("web push failed: {other:?}"),
            }
        }
    });
    futures_util::future::join_all(sends).await;
}

#[cfg(test)]
mod tests {
    use super::*;

    fn d(s: &str) -> Vec<u8> {
        B64URL.decode(s).unwrap()
    }

    /// RFC 8291 Appendix A: the same keys, salt and text give the same bytes.
    #[test]
    fn rfc8291_example() {
        let as_secret =
            SecretKey::from_slice(&d("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")).unwrap();
        let sub = Sub {
            endpoint: "https://fcm.googleapis.com/x".into(),
            p256dh: d("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4")
                .try_into()
                .unwrap(),
            auth: d("BTBZMqHH6r4Tts7J_aSIgg").try_into().unwrap(),
        };
        let salt: [u8; 16] = d("DGv6ra1nlYgDCS1FRnbzlw").try_into().unwrap();
        let out = encrypt_with(
            &as_secret,
            &salt,
            &sub,
            b"When I grow up, I want to be a watermelon",
        )
        .unwrap();
        assert_eq!(
            B64URL.encode(out),
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
        );
    }

    #[test]
    fn only_the_known_push_services() {
        for ok in [
            "https://fcm.googleapis.com/fcm/send/abc:def",
            "https://updates.push.services.mozilla.com/wpush/v2/gAAA",
            "https://web.push.apple.com/QGx",
            "https://wns2-am3p.notify.windows.com/w/?token=AQE",
            "https://FCM.googleapis.com:443/fcm/send/x",
        ] {
            assert!(endpoint_ok(ok).is_ok(), "{ok}");
        }
        for bad in [
            "http://fcm.googleapis.com/fcm/send/x",
            "https://fcm.googleapis.com.evil.example/x",
            "https://evilfcm.googleapis.com/x",
            "https://notify.windows.com.evil/x",
            "https://fcm.googleapis.com:8443/x",
            "https://user@fcm.googleapis.com/x",
            "https://127.0.0.1/x",
            "https://[::1]/x",
            "https://example.com/x",
            "https://fcm.googleapis.com/x#k=1",
            "not a url",
        ] {
            assert!(endpoint_ok(bad).is_err(), "{bad}");
        }
        assert!(endpoint_ok(&format!("https://fcm.googleapis.com/{}", "a".repeat(1100))).is_err());
    }

    #[test]
    fn the_vapid_key_is_the_same_for_the_same_master_key_and_the_token_checks_out() {
        let m1 = [7u8; 32];
        assert_eq!(vapid_public(&m1), vapid_public(&m1));
        assert_ne!(vapid_public(&m1), vapid_public(&[8u8; 32]));
        assert_eq!(d(&vapid_public(&m1)).len(), 65);
        let u = url::Url::parse("https://fcm.googleapis.com/fcm/send/x").unwrap();
        let h = vapid_header(&m1, &u, "https://relay.test", 1_000);
        let (t, k) = h
            .strip_prefix("vapid t=")
            .unwrap()
            .split_once(", k=")
            .unwrap();
        assert_eq!(k, vapid_public(&m1));
        let pt = PublicKey::from_sec1_bytes(&d(k))
            .unwrap()
            .to_encoded_point(false);
        let dk = jsonwebtoken::DecodingKey::from_ec_components(
            &B64URL.encode(pt.x().unwrap()),
            &B64URL.encode(pt.y().unwrap()),
        )
        .unwrap();
        let mut v = jsonwebtoken::Validation::new(jsonwebtoken::Algorithm::ES256);
        v.validate_exp = false;
        v.set_audience(&["https://fcm.googleapis.com"]);
        let got = jsonwebtoken::decode::<Value>(t, &dk, &v).unwrap().claims;
        assert_eq!(got["sub"], "https://relay.test");
        assert_eq!(got["exp"], 1_000 + JWT_SECS);
    }

    #[test]
    fn a_kept_address_opens_only_for_its_own_browser() {
        let sub = Sub {
            endpoint: "https://web.push.apple.com/x".into(),
            p256dh: SecretKey::from_slice(&[3u8; 32])
                .unwrap()
                .public_key()
                .to_encoded_point(false)
                .as_bytes()
                .try_into()
                .unwrap(),
            auth: [9u8; 16],
        };
        let m = [1u8; 32];
        let s = seal_sub(&m, "ph_a", &sub);
        assert_eq!(open_sub(&m, "ph_a", &s), Some(sub));
        assert_eq!(open_sub(&m, "ph_b", &s), None);
    }

    #[test]
    fn a_long_envelope_stays_out() {
        let small = json!({"aps": {"alert": {"title": "W", "body": "hi"}}, "workspace": "ws_a",
            "message_id": "m_1", "envelope": {"sig": "x"}});
        let v: Value = serde_json::from_slice(&payload_from_apns(&small)).unwrap();
        assert_eq!(v["envelope"]["sig"], "x");
        assert_eq!(v["title"], "W");
        let big = json!({"aps": {"alert": {"title": "W", "body": "hi"}}, "workspace": "ws_a",
            "message_id": "m_1", "envelope": {"body": "a".repeat(5000)}});
        let out = payload_from_apns(&big);
        assert!(out.len() <= MAX_PLAIN);
        let v: Value = serde_json::from_slice(&out).unwrap();
        assert!(v.get("envelope").is_none() && v["body"] == "hi");
    }
}
