use sha2::{Digest, Sha256};
use std::io::Write;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};

pub fn sha_hex(b: &[u8]) -> String {
    hex::encode(Sha256::digest(b))
}

/// Constant-time string compare (compares fixed-size digests, so length does not leak).
pub fn ct_eq(a: &str, b: &str) -> bool {
    let x = Sha256::digest(a.as_bytes());
    let y = Sha256::digest(b.as_bytes());
    let mut d = 0u8;
    for (p, q) in x.iter().zip(y.iter()) {
        d |= p ^ q;
    }
    d == 0
}

/// Percent-encode a query value.
pub fn url_encode(s: &str) -> String {
    s.bytes().map(|b| if b.is_ascii_alphanumeric() || b"-._~".contains(&b) { (b as char).to_string() } else { format!("%{b:02X}") }).collect()
}

pub fn now_secs() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

/// Split a relative path into safe components: no empty, no dot-leading (so no ".." and no hidden/tmp files),
/// no backslash, colon or NUL.
pub fn safe_parts(p: &str) -> Option<Vec<&str>> {
    if p.is_empty() || p.len() > 400 {
        return None;
    }
    let parts: Vec<&str> = p.split('/').collect();
    for c in &parts {
        if c.is_empty() || c.starts_with('.') || c.contains('\\') || c.contains('\0') || c.contains(':') {
            return None;
        }
    }
    Some(parts)
}

pub fn safe_name(c: &str) -> bool {
    safe_parts(c).map(|p| p.len() == 1).unwrap_or(false)
}

/// Paths the sync API may touch (relative to content/). guests.json is the invite list (never served to readers).
pub fn sync_allowed(parts: &[&str]) -> bool {
    match parts {
        ["config.json"] | ["guests.json"] => true,
        [root, _, ..] => matches!(*root, "trips" | "gps" | "weather" | "figures"),
        _ => false,
    }
}

static CTR: AtomicU64 = AtomicU64::new(0);

pub fn tmp_path(dir: &Path) -> std::path::PathBuf {
    dir.join(format!(".tmp-{}-{}", std::process::id(), CTR.fetch_add(1, Ordering::Relaxed)))
}

/// Write temp file next to the target, then rename: readers never see a half file.
pub fn atomic_write(path: &Path, data: &[u8]) -> std::io::Result<()> {
    let dir = path.parent().ok_or_else(|| std::io::Error::other("no parent"))?;
    std::fs::create_dir_all(dir)?;
    let tmp = tmp_path(dir);
    let mut f = std::fs::File::create(&tmp)?;
    f.write_all(data)?;
    f.sync_all().ok();
    drop(f);
    std::fs::rename(&tmp, path).inspect_err(|_| {
        let _ = std::fs::remove_file(&tmp);
    })
}

/// "YYYY-MM" for a unix timestamp (UTC), Hinnant civil-from-days.
pub fn year_month(t: i64) -> String {
    let z = t.div_euclid(86400) + 719468;
    let era = z.div_euclid(146097);
    let doe = z.rem_euclid(146097);
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!("{y:04}-{m:02}")
}

/// Bytes from the OS random source. Panics if it cannot be read: codes, links, sessions and the fallback
/// secret must never be predictable.
pub fn random_bytes(n: usize) -> Vec<u8> {
    use std::io::Read;
    let mut b = vec![0u8; n];
    std::fs::File::open("/dev/urandom").and_then(|mut f| f.read_exact(&mut b)).expect("cannot read /dev/urandom");
    b
}

/// Merge rule for append-only .jsonl files (gps, weather).
/// Each line is keyed by its timestamp (array: element 0; object: "t"). Union of both sides, sorted by key.
/// Same key on both sides: the richer (longer) line wins; equal length keeps the existing one.
/// Lines that do not parse or have no timestamp are dropped. Returns (merged text, number of new keys).
pub fn merge_jsonl(existing: &str, incoming: &str) -> (String, usize) {
    use std::collections::BTreeMap;
    fn key(line: &str) -> Option<i64> {
        let v: serde_json::Value = serde_json::from_str(line).ok()?;
        let k = match &v {
            serde_json::Value::Array(a) => a.first()?,
            serde_json::Value::Object(o) => o.get("t")?,
            _ => return None,
        };
        k.as_f64().map(|f| f as i64)
    }
    let mut m: BTreeMap<i64, String> = BTreeMap::new();
    for l in existing.lines().map(str::trim).filter(|l| !l.is_empty()) {
        if let Some(k) = key(l) {
            m.entry(k).or_insert_with(|| l.to_string());
        }
    }
    let mut added = 0;
    for l in incoming.lines().map(str::trim).filter(|l| !l.is_empty()) {
        if let Some(k) = key(l) {
            match m.get(&k) {
                None => {
                    m.insert(k, l.to_string());
                    added += 1;
                }
                Some(old) if l.len() > old.len() => {
                    m.insert(k, l.to_string());
                }
                _ => {}
            }
        }
    }
    let mut out = String::new();
    for l in m.values() {
        out.push_str(l);
        out.push('\n');
    }
    (out, added)
}
