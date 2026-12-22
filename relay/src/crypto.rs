//! At-rest encryption (contracts/crypto.md section 2): AES-256-GCM, random 12-byte nonce,
//! stored as `nonce | ciphertext+tag`, AAD = the item id.
use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use rand::RngCore;
use std::path::Path;

pub type Key = [u8; 32];

pub fn seal(key: &Key, aad: &str, plain: &[u8]) -> Vec<u8> {
    let c = Aes256Gcm::new(key.into());
    let mut nonce = [0u8; 12];
    rand::rngs::OsRng.fill_bytes(&mut nonce);
    let ct = c
        .encrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: plain,
                aad: aad.as_bytes(),
            },
        )
        .expect("aes-gcm encrypt");
    let mut out = nonce.to_vec();
    out.extend(ct);
    out
}

/// Seals `buf` in place (no second copy of the plaintext): result is `nonce | ciphertext+tag`.
pub fn seal_in_place(key: &Key, aad: &str, buf: &mut Vec<u8>) {
    use aes_gcm::aead::AeadInPlace;
    let c = Aes256Gcm::new(key.into());
    let mut nonce = [0u8; 12];
    rand::rngs::OsRng.fill_bytes(&mut nonce);
    c.encrypt_in_place(Nonce::from_slice(&nonce), aad.as_bytes(), buf)
        .expect("aes-gcm encrypt");
    buf.splice(0..0, nonce);
}

pub fn open(key: &Key, aad: &str, blob: &[u8]) -> Option<Vec<u8>> {
    if blob.len() < 12 + 16 {
        return None;
    }
    let c = Aes256Gcm::new(key.into());
    c.decrypt(
        Nonce::from_slice(&blob[..12]),
        Payload {
            msg: &blob[12..],
            aad: aad.as_bytes(),
        },
    )
    .ok()
}

/// Opens `blob` in its own memory (no second copy of a big file); the same answer as [`open`].
pub fn open_in_place(key: &Key, aad: &str, mut blob: Vec<u8>) -> Option<Vec<u8>> {
    use aes_gcm::aead::AeadInPlace;
    if blob.len() < 12 + 16 {
        return None;
    }
    let mut nonce = [0u8; 12];
    nonce.copy_from_slice(&blob[..12]);
    blob.drain(..12);
    Aes256Gcm::new(key.into())
        .decrypt_in_place(Nonce::from_slice(&nonce), aad.as_bytes(), &mut blob)
        .ok()?;
    Some(blob)
}

/// The master key file holds 32 raw bytes (or 64 hex characters).
pub fn load_master_key(path: &Path) -> Result<Key, String> {
    let raw = std::fs::read(path).map_err(|e| format!("master key {}: {e}", path.display()))?;
    if raw.len() == 32 {
        return Ok(raw.try_into().unwrap());
    }
    let txt = String::from_utf8_lossy(&raw);
    if let Ok(b) = hex::decode(txt.trim()) {
        if b.len() == 32 {
            return Ok(b.try_into().unwrap());
        }
    }
    Err(format!(
        "master key {} must be 32 random bytes",
        path.display()
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn open_in_place_answers_like_open() {
        let key = [7u8; 32];
        for plain in [&b""[..], b"hello", &[9u8; 5000]] {
            let sealed = seal(&key, "b_1", plain);
            assert_eq!(open(&key, "b_1", &sealed).as_deref(), Some(plain));
            assert_eq!(
                open_in_place(&key, "b_1", sealed.clone()).as_deref(),
                Some(plain)
            );
            assert!(open_in_place(&key, "b_2", sealed.clone()).is_none());
            let mut bad = sealed;
            *bad.last_mut().unwrap() ^= 1;
            assert!(open_in_place(&key, "b_1", bad).is_none());
        }
        assert!(open_in_place(&key, "b_1", vec![0; 27]).is_none());
    }
}
