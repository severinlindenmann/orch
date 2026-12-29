use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
use base64::Engine;
use rand::{Rng, RngCore};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use time::format_description::well_known::Rfc3339;
use time::OffsetDateTime;

pub fn now() -> i64 {
    OffsetDateTime::now_utc().unix_timestamp()
}

pub fn fmt_time(t: i64) -> String {
    OffsetDateTime::from_unix_timestamp(t)
        .unwrap_or(OffsetDateTime::UNIX_EPOCH)
        .format(&Rfc3339)
        .unwrap_or_default()
}

/// The address a per-address limit counts: an IPv6 address by its /64 (one host holds a whole /64), IPv4 as it is.
pub fn addr_group(addr: &str) -> String {
    addr_net(addr, 4)
}

/// The network an address belongs to: IPv6 by its /48 (one customer often holds all of it), IPv4 as it is.
pub fn addr_site(addr: &str) -> String {
    addr_net(addr, 3)
}

fn addr_net(addr: &str, parts: usize) -> String {
    match addr.parse::<std::net::IpAddr>().map(|a| a.to_canonical()) {
        // an IPv4 address written as IPv6 (::ffff:a.b.c.d) is that IPv4 address
        Ok(std::net::IpAddr::V6(v6)) => {
            let s: Vec<String> = v6.segments()[..parts]
                .iter()
                .map(|p| format!("{p:x}"))
                .collect();
            format!("{}::/{}", s.join(":"), parts * 16)
        }
        Ok(v4) => v4.to_string(),
        Err(_) => addr.to_string(),
    }
}

/// `prefix` + `n` random lowercase letters/digits (ids).
pub fn rand_id(prefix: &str, n: usize) -> String {
    const CH: &[u8] = b"abcdefghijklmnopqrstuvwxyz0123456789";
    let mut rng = rand::rngs::OsRng;
    let s: String = (0..n)
        .map(|_| CH[rng.gen_range(0..CH.len())] as char)
        .collect();
    format!("{prefix}{s}")
}

/// `prefix` + base64url of `bytes` random bytes (tokens: 32 -> 43 chars, 16 -> 22 chars).
pub fn rand_token(prefix: &str, bytes: usize) -> String {
    let mut b = vec![0u8; bytes];
    rand::rngs::OsRng.fill_bytes(&mut b);
    format!("{prefix}{}", B64URL.encode(b))
}

pub fn sha256_hex(data: &[u8]) -> String {
    hex::encode(Sha256::digest(data))
}

pub fn token_hash(token: &str) -> String {
    sha256_hex(token.as_bytes())
}

pub fn ct_eq(a: &str, b: &str) -> bool {
    a.as_bytes().ct_eq(b.as_bytes()).into()
}

pub fn encode_cursor(seq: i64) -> String {
    B64URL.encode(seq.to_string())
}

pub fn decode_cursor(c: &str) -> Option<i64> {
    let b = B64URL.decode(c).ok()?;
    String::from_utf8(b).ok()?.parse().ok()
}

pub fn valid_id(s: &str, prefix: &str, n: usize) -> bool {
    s.len() == prefix.len() + n
        && s.starts_with(prefix)
        && s[prefix.len()..]
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
}

/// The `/health` answer: `ok`, then the release the binary was built from when the build set
/// `ORCH_RELEASE` (CI: the commit), e.g. `ok b3b88f76` (#1208). A reader checks that it starts with `ok`.
pub fn health_text() -> String {
    health_line(option_env!("ORCH_RELEASE"))
}

pub fn health_line(release: Option<&str>) -> String {
    let r: String = release
        .unwrap_or("")
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_' | ' '))
        .take(64)
        .collect();
    match r.trim() {
        "" => "ok".into(),
        r => format!("ok {r}"),
    }
}

#[cfg(test)]
mod health_tests {
    use super::health_line;

    #[test]
    fn health_names_the_release_only_when_the_build_set_one() {
        assert_eq!(health_line(None), "ok");
        assert_eq!(health_line(Some("  ")), "ok");
        assert_eq!(health_line(Some("b3b88f76")), "ok b3b88f76");
        assert_eq!(health_line(Some("32 b3b88f76\n<x>")), "ok 32 b3b88f76x");
    }
}
