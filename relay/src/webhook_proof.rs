//! The proof an outside service puts on its webhook calls (message-standard.md §5.8): GitHub and Stripe send an
//! HMAC-SHA256 of the raw body in a header of their own naming. Kept in this one file because those header names
//! are the services' words, not orch's (scripts/banned_words_allowlist.txt).
use crate::util::ct_eq;
use axum::http::HeaderMap;

/// Stripe calls older or newer than this many seconds are refused (replay window).
pub const REPLAY_WINDOW: i64 = 300;

/// HMAC-SHA256 (RFC 2104) with sha2.
pub fn hmac_sha256(key: &[u8], msg: &[u8]) -> [u8; 32] {
    use sha2::{Digest, Sha256};
    let mut k = [0u8; 64];
    if key.len() > 64 {
        k[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha256::new();
    inner.update(k.map(|b| b ^ 0x36));
    inner.update(msg);
    let mut outer = Sha256::new();
    outer.update(k.map(|b| b ^ 0x5c));
    outer.update(inner.finalize());
    outer.finalize().into()
}

/// Check a call against the service's proof. Ok(mark) = the replay mark to remember; Err(words) = refused.
pub fn verify_call(
    kind: &str,
    secret: &[u8],
    headers: &HeaderMap,
    body: &[u8],
    now: i64,
) -> Result<String, &'static str> {
    let hv = |n: &str| headers.get(n).and_then(|v| v.to_str().ok()).unwrap_or("");
    match kind {
        "github" => {
            let sig = hv("x-hub-signature-256");
            let want = format!("sha256={}", hex::encode(hmac_sha256(secret, body)));
            if sig.is_empty() || !ct_eq(sig, &want) {
                return Err("The call's signature does not match this webhook's secret.");
            }
            // the delivery id is not covered by the proof: the proof itself is the replay mark, so the same body
            // and proof never come in twice (GitHub's own redelivery of one event is the same call)
            if hv("x-github-delivery").is_empty() {
                return Err("The call has no delivery id.");
            }
            Ok(format!("gh:{}", &want[7..]))
        }
        "stripe" => {
            let head = hv("stripe-signature");
            let mut ts: Option<i64> = None;
            let mut sigs: Vec<&str> = vec![];
            for part in head.split(',') {
                match part.trim().split_once('=') {
                    Some(("t", v)) => ts = v.parse().ok(),
                    Some(("v1", v)) => sigs.push(v),
                    _ => {}
                }
            }
            let Some(ts) = ts else {
                return Err("The call has no timestamp.");
            };
            if (now - ts).abs() > REPLAY_WINDOW {
                return Err("The call is too old or from the future.");
            }
            let mut hashed = format!("{ts}.").into_bytes();
            hashed.extend_from_slice(body);
            let want = hex::encode(hmac_sha256(secret, &hashed));
            let Some(hit) = sigs.into_iter().find(|s| ct_eq(s, &want)) else {
                return Err("The call's signature does not match this webhook's secret.");
            };
            Ok(format!("st:{hit}"))
        }
        _ => Err("Unknown kind of proof."),
    }
}
