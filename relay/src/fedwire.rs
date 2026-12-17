//! Relay partners, part 3 (ORCH-3385, contracts/relay-partners.md section 9): the wire pieces of a call between
//! partner relays, with no database and no network, so the vectors can replay them.
//!
//! - HPKE (RFC 9180) base mode, DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-256-GCM, single shot: every item is
//!   sealed to the partner's box key.
//! - HTTP Message Signatures (RFC 9421), one fixed profile: a call signs `@method @authority @path @query
//!   content-digest`, an answer signs `@status content-digest` and the call's own signature, so an answer belongs to
//!   one call.
use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD};
use base64::Engine;
use curve25519_dalek::montgomery::MontgomeryPoint;
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

type HmacSha256 = Hmac<Sha256>;

// ------------------------------------------------------------------ HPKE (RFC 9180)

const KEM_ID: u16 = 0x0020;
const KDF_ID: u16 = 0x0001;
const AEAD_ID: u16 = 0x0002;
const NK: usize = 32;
const NN: usize = 12;

fn kem_suite() -> Vec<u8> {
    let mut s = b"KEM".to_vec();
    s.extend(KEM_ID.to_be_bytes());
    s
}

fn hpke_suite() -> Vec<u8> {
    let mut s = b"HPKE".to_vec();
    s.extend(KEM_ID.to_be_bytes());
    s.extend(KDF_ID.to_be_bytes());
    s.extend(AEAD_ID.to_be_bytes());
    s
}

fn extract(salt: &[u8], ikm: &[u8]) -> [u8; 32] {
    // RFC 5869: an empty salt is a string of HashLen zeros, which HMAC pads to the same key.
    let mut m = <HmacSha256 as Mac>::new_from_slice(salt).expect("hmac takes any key");
    m.update(ikm);
    m.finalize().into_bytes().into()
}

fn expand(prk: &[u8; 32], info: &[u8], len: usize) -> Vec<u8> {
    let mut out = Vec::with_capacity(len);
    let mut t: Vec<u8> = Vec::new();
    let mut i = 1u8;
    while out.len() < len {
        let mut m = <HmacSha256 as Mac>::new_from_slice(prk).expect("hmac takes any key");
        m.update(&t);
        m.update(info);
        m.update(&[i]);
        t = m.finalize().into_bytes().to_vec();
        out.extend_from_slice(&t);
        i += 1;
    }
    out.truncate(len);
    out
}

fn labeled_extract(suite: &[u8], salt: &[u8], label: &str, ikm: &[u8]) -> [u8; 32] {
    let mut l = b"HPKE-v1".to_vec();
    l.extend(suite);
    l.extend(label.as_bytes());
    l.extend(ikm);
    extract(salt, &l)
}

fn labeled_expand(suite: &[u8], prk: &[u8; 32], label: &str, info: &[u8], len: usize) -> Vec<u8> {
    let mut l = (len as u16).to_be_bytes().to_vec();
    l.extend(b"HPKE-v1");
    l.extend(suite);
    l.extend(label.as_bytes());
    l.extend(info);
    expand(prk, &l, len)
}

/// RFC 9180 7.1.3 DeriveKeyPair for X25519: (secret, public).
pub fn derive_keypair(ikm: &[u8]) -> (Zeroizing<[u8; 32]>, [u8; 32]) {
    let s = kem_suite();
    let prk = labeled_extract(&s, b"", "dkp_prk", ikm);
    let mut sk = Zeroizing::new([0u8; 32]);
    sk.copy_from_slice(&labeled_expand(&s, &prk, "sk", b"", 32));
    let pk = MontgomeryPoint::mul_base_clamped(*sk).to_bytes();
    (sk, pk)
}

/// X25519; None when the result is all zero (a low-order point), which RFC 9180 7.1.4 says to refuse.
fn dh(sk: &[u8; 32], pk: &[u8; 32]) -> Option<Zeroizing<[u8; 32]>> {
    let out = Zeroizing::new(MontgomeryPoint(*pk).mul_clamped(*sk).to_bytes());
    if out.iter().all(|b| *b == 0) {
        None
    } else {
        Some(out)
    }
}

fn shared_secret(dh: &[u8; 32], enc: &[u8; 32], pk_r: &[u8; 32]) -> [u8; 32] {
    let s = kem_suite();
    let prk = labeled_extract(&s, b"", "eae_prk", dh);
    let mut ctx = enc.to_vec();
    ctx.extend(pk_r);
    let mut out = [0u8; 32];
    out.copy_from_slice(&labeled_expand(&s, &prk, "shared_secret", &ctx, 32));
    out
}

/// Base-mode key schedule: (key, base_nonce).
fn key_schedule(shared: &[u8; 32], info: &[u8]) -> (Zeroizing<Vec<u8>>, Vec<u8>) {
    let s = hpke_suite();
    let psk_id_hash = labeled_extract(&s, b"", "psk_id_hash", b"");
    let info_hash = labeled_extract(&s, b"", "info_hash", info);
    let mut ctx = vec![0u8]; // mode_base
    ctx.extend(psk_id_hash);
    ctx.extend(info_hash);
    let secret = labeled_extract(&s, shared, "secret", b"");
    (
        Zeroizing::new(labeled_expand(&s, &secret, "key", &ctx, NK)),
        labeled_expand(&s, &secret, "base_nonce", &ctx, NN),
    )
}

/// Seal one message to `pk_r`. `ikm_e` fixes the ephemeral key (vectors only); None takes 32 random bytes.
/// Returns (enc, ciphertext), or None when `pk_r` is a low-order point.
pub fn seal(
    pk_r: &[u8; 32],
    info: &[u8],
    aad: &[u8],
    pt: &[u8],
    ikm_e: Option<&[u8]>,
) -> Option<([u8; 32], Vec<u8>)> {
    let mut ikm = Zeroizing::new([0u8; 32]);
    match ikm_e {
        Some(i) => {
            let (sk, pk) = derive_keypair(i);
            return seal_with(&sk, &pk, pk_r, info, aad, pt);
        }
        None => rand::RngCore::fill_bytes(&mut rand::rngs::OsRng, &mut *ikm),
    }
    let (sk, pk) = derive_keypair(&*ikm);
    seal_with(&sk, &pk, pk_r, info, aad, pt)
}

fn seal_with(
    sk_e: &[u8; 32],
    pk_e: &[u8; 32],
    pk_r: &[u8; 32],
    info: &[u8],
    aad: &[u8],
    pt: &[u8],
) -> Option<([u8; 32], Vec<u8>)> {
    let d = dh(sk_e, pk_r)?;
    let ss = Zeroizing::new(shared_secret(&d, pk_e, pk_r));
    let (key, nonce) = key_schedule(&ss, info);
    let ct = Aes256Gcm::new_from_slice(&key)
        .ok()?
        .encrypt(Nonce::from_slice(&nonce), Payload { msg: pt, aad })
        .ok()?;
    Some((*pk_e, ct))
}

/// Open one message sealed to our box key. None for anything that does not open.
pub fn open(
    sk_r: &[u8; 32],
    enc: &[u8; 32],
    info: &[u8],
    aad: &[u8],
    ct: &[u8],
) -> Option<Vec<u8>> {
    let d = dh(sk_r, enc)?;
    let pk_r = MontgomeryPoint::mul_base_clamped(*sk_r).to_bytes();
    let ss = Zeroizing::new(shared_secret(&d, enc, &pk_r));
    let (key, nonce) = key_schedule(&ss, info);
    Aes256Gcm::new_from_slice(&key)
        .ok()?
        .decrypt(Nonce::from_slice(&nonce), Payload { msg: ct, aad })
        .ok()
}

/// `info` of an item: binds both relays and the box key it is sealed to (section 9.2).
pub fn item_info(from_relay: &str, to_relay: &str, box_key_id: &str) -> Vec<u8> {
    let mut v = b"orch-fed-v1 item".to_vec();
    for p in [from_relay, to_relay, box_key_id] {
        v.push(0);
        v.extend(p.as_bytes());
    }
    v
}

/// `aad` of an item: both relays and the item id.
pub fn item_aad(from_relay: &str, to_relay: &str, id: &str) -> Vec<u8> {
    let mut v = b"orch-fed-v1".to_vec();
    for p in [from_relay, to_relay, id] {
        v.push(0);
        v.extend(p.as_bytes());
    }
    v
}

// ------------------------------------------------------------------ HTTP Message Signatures (RFC 9421)

pub const LABEL: &str = "fed";
pub const TAG_CALL: &str = "orch-relay-call";
pub const TAG_ANSWER: &str = "orch-relay-answer";
pub const CALL_COMPONENTS: &str = r#"("@method" "@authority" "@path" "@query" "content-digest")"#;
pub const ANSWER_COMPONENTS: &str = r#"("@status" "content-digest" "signature";req;key="fed")"#;

/// `Content-Digest` (RFC 9530) of a body: `sha-256=:<base64>:`.
pub fn content_digest(body: &[u8]) -> String {
    format!("sha-256=:{}:", STANDARD.encode(Sha256::digest(body)))
}

/// The signature parameters after the component list (section 9.1), in the one order.
pub fn params(components: &str, created: i64, nonce: &str, keyid: &str, tag: &str) -> String {
    format!(
        r#"{components};created={created};nonce="{nonce}";keyid="{keyid}";alg="ed25519";tag="{tag}""#
    )
}

/// The signature base of a call (RFC 9421 2.5).
pub fn call_base(method: &str, authority: &str, path: &str, digest: &str, params: &str) -> String {
    format!(
        "\"@method\": {method}\n\"@authority\": {authority}\n\"@path\": {path}\n\"@query\": ?\n\"content-digest\": {digest}\n\"@signature-params\": {params}"
    )
}

/// The signature base of an answer: its status, its digest and the call's `Signature` member value (`:…:`).
pub fn answer_base(status: u16, digest: &str, call_sig: &str, params: &str) -> String {
    format!(
        "\"@status\": {status}\n\"content-digest\": {digest}\n\"signature\";req;key=\"fed\": {call_sig}\n\"@signature-params\": {params}"
    )
}

/// A `Signature` member value: `:<base64 of 64 bytes>:`.
pub fn sig_value(sig: &[u8; 64]) -> String {
    format!(":{}:", STANDARD.encode(sig))
}

/// What a strict reading of `Signature-Input` and `Signature` gives.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SigHeaders {
    pub created: i64,
    pub nonce: String,
    pub nonce_bytes: Vec<u8>,
    pub keyid: String,
    /// the exact params string (signed as `@signature-params`)
    pub params: String,
    /// the `Signature` member value `:…:` as sent
    pub sig_value: String,
    pub sig: [u8; 64],
}

fn between<'a>(s: &'a str, start: &str, end: char) -> Option<(&'a str, &'a str)> {
    let rest = s.strip_prefix(start)?;
    let i = rest.find(end)?;
    Some((&rest[..i], &rest[i + end.len_utf8()..]))
}

/// Read the two headers of the one profile: label `fed`, the given components, params in the one order, the given
/// tag; created a whole number of seconds, nonce 16 bytes base64url, keyid 16 lowercase hex, signature 64 bytes.
/// Anything else is None. The params are rebuilt and must equal what was sent byte for byte.
pub fn read_sig_headers(
    input: &str,
    signature: &str,
    components: &str,
    tag: &str,
) -> Option<SigHeaders> {
    let p = input.strip_prefix("fed=")?;
    let after = p.strip_prefix(components)?;
    let (created, rest) = between(after, ";created=", ';')?;
    if created.is_empty() || created.len() > 12 || !created.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    if created.len() > 1 && created.starts_with('0') {
        return None;
    }
    let created: i64 = created.parse().ok()?;
    let (nonce, rest) = between(rest, "nonce=\"", '"')?;
    let (keyid, _) = between(rest.strip_prefix(';')?, "keyid=\"", '"')?;
    let nonce_bytes = crate::msgsig::b64url_decode_strict(nonce)?;
    if nonce_bytes.len() != 16 {
        return None;
    }
    if keyid.len() != 16
        || !keyid
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    {
        return None;
    }
    let want = params(components, created, nonce, keyid, tag);
    if p != want {
        return None;
    }
    let v = signature.strip_prefix("fed=")?;
    let inner = v.strip_prefix(':')?.strip_suffix(':')?;
    let raw = STANDARD.decode(inner).ok()?;
    // one spelling only: re-encode and compare (no stray padding or bits)
    if STANDARD.encode(&raw) != inner {
        return None;
    }
    let sig: [u8; 64] = raw.try_into().ok()?;
    Some(SigHeaders {
        created,
        nonce: nonce.to_string(),
        nonce_bytes,
        keyid: keyid.to_string(),
        params: want,
        sig_value: v.to_string(),
        sig,
    })
}

/// A new nonce: 16 random bytes, base64url.
pub fn new_nonce() -> String {
    let mut n = [0u8; 16];
    rand::RngCore::fill_bytes(&mut rand::rngs::OsRng, &mut n);
    URL_SAFE_NO_PAD.encode(n)
}

/// Ed25519 over the signature base.
pub fn sign_base(key: &ed25519_dalek::SigningKey, base: &str) -> [u8; 64] {
    use ed25519_dalek::Signer;
    key.sign(base.as_bytes()).to_bytes()
}

/// Strict Ed25519 check of a signature base with a pinned key.
pub fn verify_base(pub_key: &[u8; 32], base: &str, sig: &[u8; 64]) -> bool {
    crate::msgsig::verify_raw(pub_key, base.as_bytes(), sig)
}

/// The authority (`host[:port]`) of an origin in its one spelling.
pub fn authority_of(origin: &str) -> String {
    origin
        .strip_prefix("https://")
        .or_else(|| origin.strip_prefix("http://"))
        .unwrap_or(origin)
        .to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn h(s: &str) -> Vec<u8> {
        hex::decode(s).unwrap()
    }

    /// The official RFC 9180 vector for mode 0, 0x0020 / 0x0001 / 0x0002 (CFRG test-vectors.json).
    #[test]
    fn rfc9180_vector() {
        let (sk_e, pk_e) = derive_keypair(&h(
            "2cd7c601cefb3d42a62b04b7a9041494c06c7843818e0ce28a8f704ae7ab20f9",
        ));
        assert_eq!(
            hex::encode(*sk_e),
            "179d4b53b6365c45b600c4163b61d95cbc2f4d9e36f1695558dce265ab8bab11"
        );
        assert_eq!(
            hex::encode(pk_e),
            "6c93e09869df3402d7bf231bf540fadd35cd56be14f97178f0954db94b7fc256"
        );
        let pk_r: [u8; 32] = h("430f4b9859665145a6b1ba274024487bd66f03a2dd577d7753c68d7d7d00c00c")
            .try_into()
            .unwrap();
        let sk_r: [u8; 32] = h("497b4502664cfea5d5af0b39934dac72242a74f8480451e1aee7d6a53320333d")
            .try_into()
            .unwrap();
        let info = h("4f6465206f6e2061204772656369616e2055726e");
        let pt = h("4265617574792069732074727574682c20747275746820626561757479");
        let aad = h("436f756e742d30");
        let (enc, ct) = seal(
            &pk_r,
            &info,
            &aad,
            &pt,
            Some(&h(
                "2cd7c601cefb3d42a62b04b7a9041494c06c7843818e0ce28a8f704ae7ab20f9",
            )),
        )
        .unwrap();
        assert_eq!(
            hex::encode(enc),
            "6c93e09869df3402d7bf231bf540fadd35cd56be14f97178f0954db94b7fc256"
        );
        assert_eq!(
            hex::encode(&ct),
            "e5d84cd531cfb583096e7cfa9641bd3079cf3a91cda813c52deb5f512be9931980a41de125a925cdad859d5b7a"
        );
        assert_eq!(open(&sk_r, &enc, &info, &aad, &ct).unwrap(), pt);
        assert!(open(&sk_r, &enc, &info, b"other", &ct).is_none());
    }

    #[test]
    fn low_order_keys_are_refused() {
        let (sk, _) = derive_keypair(b"x");
        assert!(seal(&[0u8; 32], b"", b"", b"hi", None).is_none());
        let mut one = [0u8; 32];
        one[0] = 1;
        assert!(open(&sk, &one, b"", b"", &[0u8; 40]).is_none());
    }

    #[test]
    fn sig_headers_read_only_the_one_spelling() {
        let p = params(
            CALL_COMPONENTS,
            1795000000,
            "AAAAAAAAAAAAAAAAAAAAAA",
            "0123456789abcdef",
            TAG_CALL,
        );
        let input = format!("fed={p}");
        let s = format!("fed={}", sig_value(&[7u8; 64]));
        let got = read_sig_headers(&input, &s, CALL_COMPONENTS, TAG_CALL).unwrap();
        assert_eq!(got.created, 1795000000);
        assert_eq!(got.params, p);
        assert!(read_sig_headers(&input, &s, CALL_COMPONENTS, TAG_ANSWER).is_none());
        assert!(read_sig_headers(
            &input.replace("fed=", "sig1="),
            &s,
            CALL_COMPONENTS,
            TAG_CALL
        )
        .is_none());
        assert!(read_sig_headers(&format!("{input};x=1"), &s, CALL_COMPONENTS, TAG_CALL).is_none());
        assert!(read_sig_headers(
            &input.replace("1795000000", "01795000000"),
            &s,
            CALL_COMPONENTS,
            TAG_CALL
        )
        .is_none());
        assert!(read_sig_headers(&input, &s.replace(':', ""), CALL_COMPONENTS, TAG_CALL).is_none());
    }
}
