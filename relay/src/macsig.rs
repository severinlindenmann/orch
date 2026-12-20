//! Signed messages v2: ECDSA P-256 keys of a Mac (msgsig.md "Version 2", ORCH-4450, design note of ORCH-4449 §2.1).
//!
//! A Mac (`computer` device) keeps its keys in the Secure Enclave, which holds only P-256 keys. Its messages use the
//! same signed-bytes rules, purposes and strict JSON reading as v1; only the key and the signature differ:
//! - key: 33 bytes SEC1 compressed (prefix 02 or 03), a point on the curve;
//! - signature: ECDSA with SHA-256, 64 bytes `r‖s` (P1363), r and s in 1..n-1, LOW S ONLY (the verifier refuses a
//!   high s, so one message has one valid signature);
//! - `key_id` = the first 8 bytes of SHA-256("p256" ‖ key) as 16 hex; fingerprint = Crockford base32 of the first
//!   160 bits of the same hash, 8 groups of 4.
//!
//! The relay accepts `sig_v` 2 only from `computer` devices (mac.rs); everywhere else v1 stays the only version.
//! Shared vectors: `contracts/vectors/msgsig-v2-p256.json`.

use crate::msgsig::{b64url_decode_strict, Envelope, SigError, MAX_SIGNED_BYTES, SIG_TAG};
use p256::ecdsa::signature::Verifier;
use p256::ecdsa::{Signature, VerifyingKey};
use serde_json::Value;
use sha2::{Digest, Sha256};

pub const SIG_V: i64 = 2;
pub const PUB_LEN: usize = 33;
pub const SIG_LEN: usize = 64;
/// SEC1 uncompressed seal key (key agreement), as it stands in a seal-key statement.
pub const SEAL_LEN: usize = 65;
const CROCKFORD: &[u8; 32] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";

fn key_hash(pub_key: &[u8]) -> [u8; 32] {
    let mut h = Sha256::new();
    h.update(b"p256");
    h.update(pub_key);
    h.finalize().into()
}

pub fn key_id(pub_key: &[u8]) -> String {
    hex::encode(&key_hash(pub_key)[..8])
}

pub fn fingerprint(pub_key: &[u8]) -> String {
    let h = key_hash(pub_key);
    let mut bits: u128 = 0;
    let mut nbits = 0;
    let mut out = String::new();
    for b in &h[..20] {
        bits = (bits << 8) | *b as u128;
        nbits += 8;
        while nbits >= 5 {
            nbits -= 5;
            out.push(CROCKFORD[((bits >> nbits) & 31) as usize] as char);
        }
    }
    out.as_bytes()
        .chunks(4)
        .map(|c| std::str::from_utf8(c).unwrap())
        .collect::<Vec<_>>()
        .join(" ")
}

/// A sign key on the wire: exactly 33 bytes, compressed, a point on the curve (never the identity).
pub fn public_key_ok(pub_key: &[u8]) -> bool {
    pub_key.len() == PUB_LEN
        && matches!(pub_key[0], 2 | 3)
        && VerifyingKey::from_sec1_bytes(pub_key).is_ok()
}

/// A seal key in a statement: exactly 65 bytes, uncompressed (prefix 04), a point on the curve.
pub fn seal_key_ok(k: &[u8]) -> bool {
    k.len() == SEAL_LEN && k[0] == 4 && p256::PublicKey::from_sec1_bytes(k).is_ok()
}

/// ECDSA P-256 / SHA-256 over `data`, 64-byte P1363 signature, low s only.
pub fn verify_raw(pub_key: &[u8], data: &[u8], sig: &[u8]) -> bool {
    if !public_key_ok(pub_key) || sig.len() != SIG_LEN {
        return false;
    }
    let Ok(vk) = VerifyingKey::from_sec1_bytes(pub_key) else {
        return false;
    };
    // from_slice refuses r or s of 0 or >= n
    let Ok(s) = Signature::from_slice(sig) else {
        return false;
    };
    // a high s has a low twin: refused, so the signature of a message is one value (replay ids stay stable)
    if s.normalize_s().is_some() {
        return false;
    }
    vk.verify(data, &s).is_ok()
}

/// `"orch-sig-v1" 0x00 <purpose> 0x00 <signed>`, for the purposes a Mac part uses (`msg`, `seal-key`).
pub fn signature_input(purpose: &str, signed: &[u8]) -> Vec<u8> {
    assert!(matches!(purpose, "msg" | "seal-key"), "unknown purpose");
    let mut v = Vec::with_capacity(SIG_TAG.len() + purpose.len() + 2 + signed.len());
    v.extend_from_slice(SIG_TAG);
    v.push(0);
    v.extend_from_slice(purpose.as_bytes());
    v.push(0);
    v.extend_from_slice(signed);
    v
}

/// The v1 envelope rules with `sig_v` 2 (and no `relay_meta`).
pub fn read_envelope(env: &Value) -> Result<Envelope, SigError> {
    use SigError::BadEnvelope as E;
    let e = match env {
        Value::Null => return Err(SigError::MissingSignature),
        Value::Object(o) => o,
        _ => return Err(E("not an object")),
    };
    if e.keys()
        .any(|k| !["sig_v", "key_id", "signed", "sig"].contains(&k.as_str()))
    {
        return Err(E("unknown field"));
    }
    if e.get("sig_v").and_then(|v| v.as_i64()) != Some(SIG_V) {
        return Err(E("sig_v"));
    }
    match e.get("sig") {
        None | Some(Value::Null) => return Err(SigError::MissingSignature),
        Some(Value::String(s)) if s.is_empty() => return Err(SigError::MissingSignature),
        _ => {}
    }
    let kid = e
        .get("key_id")
        .and_then(|v| v.as_str())
        .filter(|s| {
            s.len() == 16
                && s.bytes()
                    .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        })
        .ok_or(E("key_id"))?;
    let signed = e
        .get("signed")
        .and_then(|v| v.as_str())
        .filter(|s| s.len() <= (MAX_SIGNED_BYTES * 4).div_ceil(3))
        .and_then(b64url_decode_strict)
        .ok_or(E("signed"))?;
    let sig = e
        .get("sig")
        .and_then(|v| v.as_str())
        .filter(|s| s.len() == 86)
        .and_then(b64url_decode_strict)
        .ok_or(E("sig"))?;
    if !(2..=MAX_SIGNED_BYTES).contains(&signed.len()) {
        return Err(E("signed size"));
    }
    if sig.len() != SIG_LEN {
        return Err(E("sig size"));
    }
    Ok(Envelope {
        key_id: kid.to_string(),
        signed,
        sig,
    })
}

/// Envelope + the one key it must verify with -> the exact signed bytes. Order: envelope, key id, signature.
/// The caller reads the bytes strictly afterwards (`msgsig::read_strict_json`).
pub fn verify(env: &Value, purpose: &str, pub_key: &[u8]) -> Result<Vec<u8>, SigError> {
    let e = read_envelope(env)?;
    if key_id(pub_key) != e.key_id {
        return Err(SigError::UnknownKey);
    }
    if !verify_raw(pub_key, &signature_input(purpose, &e.signed), &e.sig) {
        return Err(SigError::BadSignature);
    }
    Ok(e.signed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use p256::ecdsa::{signature::Signer, SigningKey};

    fn key() -> SigningKey {
        SigningKey::from_slice(&Sha256::digest(b"orch macsig unit test key")).unwrap()
    }

    fn pub33(sk: &SigningKey) -> Vec<u8> {
        sk.verifying_key()
            .to_encoded_point(true)
            .as_bytes()
            .to_vec()
    }

    #[test]
    fn a_low_s_signature_verifies_and_its_high_twin_does_not() {
        let sk = key();
        let msg = b"hello mac";
        let sig: Signature = sk.sign(msg);
        let low = sig.normalize_s().unwrap_or(sig);
        assert!(verify_raw(&pub33(&sk), msg, &low.to_bytes()));
        // the twin: s -> n - s
        let (r, s) = low.split_scalars();
        let high = Signature::from_scalars(r, -*s).unwrap();
        assert!(!verify_raw(&pub33(&sk), msg, &high.to_bytes()));
        assert!(!verify_raw(&pub33(&sk), b"hello mad", &low.to_bytes()));
    }

    #[test]
    fn only_compressed_keys_on_the_curve() {
        let sk = key();
        let unc = sk
            .verifying_key()
            .to_encoded_point(false)
            .as_bytes()
            .to_vec();
        assert!(!public_key_ok(&unc));
        assert!(public_key_ok(&pub33(&sk)));
        let mut bad = pub33(&sk);
        bad[0] = 5;
        assert!(!public_key_ok(&bad));
        assert!(seal_key_ok(&unc));
        assert!(!seal_key_ok(&pub33(&sk)));
    }

    #[test]
    fn envelope_needs_sig_v_2() {
        let env = serde_json::json!({"sig_v": 1, "key_id": "0011223344556677", "signed": "e30", "sig": "A".repeat(86)});
        assert_eq!(read_envelope(&env).err().unwrap().code(), "bad_envelope");
    }
}
