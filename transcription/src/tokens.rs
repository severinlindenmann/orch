//! Sign-in: `Authorization: Bearer ort_<43 chars>`. Tokens are made by the admin on the service machine
//! (`orch-transcription token add <name>`), shown once, stored as a SHA-256 hash only in `<data>/tokens.json`.
//! The running service looks at the file on every check, so add and remove work at once, without a restart: it reads
//! it again whenever its change time, size or file changed, else it uses the list it read last (ORCH-3816 D).
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::SystemTime;

use base64::Engine as _;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

pub const PREFIX: &str = "ort_";
pub const DEFAULT_PER_MINUTE: u32 = 30;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Entry {
    /// Random per token made: jobs belong to it, so a token made later under the same name never sees
    /// an older token's jobs. The name is only a label.
    pub id: String,
    pub name: String,
    /// SHA-256 of the whole token, hex.
    pub hash: String,
    pub per_minute: u32,
    pub created_at: i64,
}

#[derive(Default, Serialize, Deserialize)]
struct File {
    v: u32,
    tokens: Vec<Entry>,
}

pub struct Tokens {
    path: PathBuf,
    rate: Mutex<HashMap<String, (i64, u32)>>,
    /// The list as last read, with the file's stamp at that time.
    cache: Mutex<Option<(Stamp, Vec<Entry>)>>,
    /// How often the file was read (tests check the cache with it).
    reads: std::sync::atomic::AtomicUsize,
}

/// What tells a changed tokens.json apart: modification time, size and, on unix, the file itself and its status
/// change time (set by the system on every write, no tool can set it back). Every `token` command renames a new file
/// into place; a hand edit in place still changes the status time.
type Stamp = (SystemTime, u64, u64, i64, i64);

fn stamp(path: &Path) -> Option<Stamp> {
    let m = std::fs::metadata(path).ok()?;
    #[cfg(unix)]
    let (ino, ct, ctn) = {
        use std::os::unix::fs::MetadataExt;
        (m.ino(), m.ctime(), m.ctime_nsec())
    };
    #[cfg(not(unix))]
    let (ino, ct, ctn) = (0, 0, 0);
    Some((m.modified().ok()?, m.len(), ino, ct, ctn))
}

pub fn now() -> i64 {
    SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

/// `YYYY-MM-DD` (UTC) for unix seconds (days-to-civil, H. Hinnant).
pub fn day(ts: i64) -> String {
    let z = ts.div_euclid(86_400) + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + i64::from(m <= 2);
    format!("{y:04}-{m:02}-{d:02}")
}

fn hash(token: &str) -> String {
    Sha256::digest(token.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// A token name: 1-40 of `a-z 0-9 _ -` (`relay`, `ws_pilatus001`).
pub fn valid_name(n: &str) -> bool {
    (1..=40).contains(&n.len())
        && n.chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-')
}

fn read(path: &Path) -> Result<Vec<Entry>, String> {
    match std::fs::read(path) {
        Ok(b) => serde_json::from_slice::<File>(&b)
            .map(|f| f.tokens)
            .map_err(|e| format!("{} is broken ({e}); fix or remove it", path.display())),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(vec![]),
        Err(e) => Err(format!("{}: {e}", path.display())),
    }
}

fn write(path: &Path, tokens: &[Entry]) -> Result<(), String> {
    if let Some(d) = path.parent() {
        std::fs::create_dir_all(d).map_err(|e| format!("{}: {e}", d.display()))?;
    }
    let body = serde_json::to_vec_pretty(&File {
        v: 1,
        tokens: tokens.to_vec(),
    })
    .map_err(|e| e.to_string())?;
    let tmp = path.with_extension(format!("json.{}.tmp", std::process::id()));
    std::fs::write(&tmp, body).map_err(|e| format!("{}: {e}", tmp.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600));
    }
    std::fs::rename(&tmp, path).map_err(|e| format!("{}: {e}", path.display()))
}

impl Tokens {
    pub fn open(data_dir: &Path) -> Tokens {
        Tokens {
            path: data_dir.join("tokens.json"),
            rate: Mutex::new(HashMap::new()),
            cache: Mutex::new(None),
            reads: std::sync::atomic::AtomicUsize::new(0),
        }
    }

    /// The current list. The file is looked at on every call and read again when it changed, so a removed token
    /// never stays valid. Err when the file cannot be read: sign-in then refuses everyone, and the job cleanup
    /// keeps the jobs (it must not read "no tokens" into a broken file).
    pub fn read(&self) -> Result<Vec<Entry>, String> {
        let Some(before) = stamp(&self.path) else {
            return read(&self.path);
        };
        let mut cache = self.cache.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((s, list)) = cache.as_ref() {
            if *s == before {
                return Ok(list.clone());
            }
        }
        self.reads
            .fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let list = read(&self.path)?;
        // kept only when the file did not change while it was read
        *cache = (stamp(&self.path) == Some(before)).then(|| (before, list.clone()));
        Ok(list)
    }

    /// The list for showing and sign-in; a broken file gives an empty list (refuses everyone).
    pub fn list(&self) -> Vec<Entry> {
        self.read().unwrap_or_else(|e| {
            tracing::error!("{e}");
            vec![]
        })
    }

    /// Serialise read-change-write across processes (two `token` commands at once).
    fn locked(&self) -> Result<std::fs::File, String> {
        if let Some(d) = self.path.parent() {
            std::fs::create_dir_all(d).map_err(|e| format!("{}: {e}", d.display()))?;
        }
        let lp = self.path.with_extension("lock");
        let f = std::fs::OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(&lp)
            .map_err(|e| format!("{}: {e}", lp.display()))?;
        f.lock().map_err(|e| format!("{}: {e}", lp.display()))?;
        Ok(f)
    }

    /// The entry for an `Authorization` header value, or None.
    pub fn check(&self, header: Option<&str>) -> Option<Entry> {
        let token = header?.strip_prefix("Bearer ")?.trim();
        if !token.starts_with(PREFIX) || token.len() != PREFIX.len() + 43 {
            return None;
        }
        let h = hash(token);
        self.list().into_iter().find(|e| e.hash == h)
    }

    /// Count one call for `e`; false when it is over its per-minute limit.
    pub fn take(&self, e: &Entry) -> bool {
        let t = now();
        let mut m = self.rate.lock().unwrap_or_else(|e| e.into_inner());
        let r = m.entry(e.id.clone()).or_insert((t, 0));
        if t - r.0 >= 60 {
            *r = (t, 0);
        }
        r.1 += 1;
        r.1 <= e.per_minute
    }

    /// Make a token; returns it (shown once).
    pub fn add(&self, name: &str, per_minute: u32) -> Result<String, String> {
        if !valid_name(name) {
            return Err(
                "a token name is 1-40 of a-z, 0-9, _ and - (for example relay or ws_pilatus001)"
                    .into(),
            );
        }
        if per_minute == 0 {
            return Err("--per-minute must be 1 or more".into());
        }
        let _lock = self.locked()?;
        let mut all = read(&self.path)?;
        if all.iter().any(|e| e.name == name) {
            return Err(format!(
                "a token named {name} exists; remove it first to make a new one"
            ));
        }
        let mut raw = [0u8; 32];
        rand::RngCore::fill_bytes(&mut rand::rngs::OsRng, &mut raw);
        let token = format!(
            "{PREFIX}{}",
            base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(raw)
        );
        let mut idb = [0u8; 8];
        rand::RngCore::fill_bytes(&mut rand::rngs::OsRng, &mut idb);
        all.push(Entry {
            id: idb.iter().map(|b| format!("{b:02x}")).collect(),
            name: name.into(),
            hash: hash(&token),
            per_minute,
            created_at: now(),
        });
        write(&self.path, &all)?;
        Ok(token)
    }

    /// Remove a token by name. True when it existed.
    pub fn remove(&self, name: &str) -> Result<bool, String> {
        let _lock = self.locked()?;
        let mut all = read(&self.path)?;
        let n = all.len();
        all.retain(|e| e.name != name);
        if all.len() == n {
            return Ok(false);
        }
        write(&self.path, &all)?;
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn add_check_remove() {
        let d = tempfile::tempdir().unwrap();
        let t = Tokens::open(d.path());
        let tok = t.add("relay", 30).unwrap();
        assert!(tok.starts_with("ort_") && tok.len() == 47);
        let e = t.check(Some(&format!("Bearer {tok}"))).unwrap();
        assert_eq!(e.name, "relay");
        // only the hash is on disk
        let file = std::fs::read_to_string(d.path().join("tokens.json")).unwrap();
        assert!(!file.contains(&tok[4..]));
        assert!(t.add("relay", 30).is_err());
        assert!(t.remove("relay").unwrap());
        assert!(t.check(Some(&format!("Bearer {tok}"))).is_none());
        assert!(!t.remove("relay").unwrap());
    }

    #[test]
    fn bad_headers_and_names() {
        let d = tempfile::tempdir().unwrap();
        let t = Tokens::open(d.path());
        t.add("a", 30).unwrap();
        for h in [
            "",
            "Bearer",
            "Bearer ort_x",
            "Basic abc",
            "ort_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        ] {
            assert!(t.check(Some(h)).is_none(), "{h}");
        }
        assert!(t.check(None).is_none());
        for n in ["", "Relay", "a b", "../x", &"x".repeat(41)] {
            assert!(t.add(n, 30).is_err(), "{n}");
        }
        assert!(t.add("zero", 0).is_err());
    }

    #[test]
    fn the_list_is_read_again_only_when_the_file_changed() {
        // ORCH-3816 D: no file read per request, yet a change (another process: `token remove`) counts at once
        use std::sync::atomic::Ordering::Relaxed;
        let d = tempfile::tempdir().unwrap();
        let t = Tokens::open(d.path());
        let cli = Tokens::open(d.path());
        let a = cli.add("a", 30).unwrap();
        let b = cli.add("b", 30).unwrap();
        for _ in 0..5 {
            assert!(t.check(Some(&format!("Bearer {a}"))).is_some());
        }
        assert_eq!(t.reads.load(Relaxed), 1, "read once, then from memory");
        assert!(cli.remove("b").unwrap());
        assert!(t.check(Some(&format!("Bearer {b}"))).is_none());
        assert_eq!(t.reads.load(Relaxed), 2);
        // a hand edit in place, same size, with the old modification time put back: still seen at once
        let p = d.path().join("tokens.json");
        let when = std::fs::metadata(&p).unwrap().modified().unwrap();
        let text = std::fs::read_to_string(&p).unwrap();
        let ha = t.list().into_iter().find(|e| e.name == "a").unwrap().hash;
        let swapped = text.replace(&ha, &"0".repeat(64));
        assert_eq!(swapped.len(), text.len());
        let f = std::fs::OpenOptions::new().write(true).open(&p).unwrap();
        std::io::Write::write_all(&mut &f, swapped.as_bytes()).unwrap();
        f.set_modified(when).unwrap();
        drop(f);
        assert!(t.check(Some(&format!("Bearer {a}"))).is_none());
        // a broken file refuses everyone, never the old list
        std::fs::write(&p, b"{broken").unwrap();
        assert!(t.read().is_err());
    }

    #[test]
    fn day_formats_dates() {
        assert_eq!(day(0), "1970-01-01");
        assert_eq!(day(1_795_290_059), "2026-11-21");
        assert_eq!(day(951_782_400), "2000-02-29");
    }

    #[test]
    fn per_minute_limit() {
        let d = tempfile::tempdir().unwrap();
        let t = Tokens::open(d.path());
        t.add("w", 2).unwrap();
        let e = t.list().pop().unwrap();
        assert!(t.take(&e) && t.take(&e));
        assert!(!t.take(&e));
    }

    #[test]
    fn broken_file_refuses_everyone() {
        let d = tempfile::tempdir().unwrap();
        let t = Tokens::open(d.path());
        let tok = t.add("w", 30).unwrap();
        std::fs::write(d.path().join("tokens.json"), b"{not json").unwrap();
        assert!(t.check(Some(&format!("Bearer {tok}"))).is_none());
    }
}
