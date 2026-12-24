//! An app's own environment variables (ORCH-2484): API keys, tokens and settings the owner pushes with
//! `orch publish env set` (or the dashboard). Values are secrets: they live only in `<data>/app-env/<app>.json`
//! (folder 0700, file 0600, the server's own data that sandboxed apps cannot see), are handed to the app
//! process at start and never appear in an answer, a log line, the admin page or a command line. Names may be
//! shown.
//!
//! At rest (ORCH-2590) the values are encrypted: AES-256-GCM with the server's own app-variable key
//! (`ORCH_PUBLISH_ENV_KEY_FILE`, default `<data>/app-env.key`, 32 random bytes as 64 hex characters, made on
//! first use, 0600, refused when others may read it), a random 12-byte nonce per write and the app's name as
//! AAD, so a file copied to
//! another app's name does not open. The file keeps the names and set times in plain text (they may be shown)
//! and the values only inside `sealed`. A file of the older plain form is read once and written sealed
//! (`seal_old`, at server start). The env file a starting app reads is removed once the start is over
//! (`EnvFile`); files left by a crash or an older server go at server start (`remove_env_files`).
use std::collections::BTreeMap;
use std::io::Write;
use std::path::{Path, PathBuf};

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;
use rand::RngCore;
use serde::{Deserialize, Serialize};

use crate::config::Config;

pub const MAX_VARS: usize = 50;
pub const MAX_VALUE: usize = 8 * 1024;
pub const MAX_TOTAL: usize = 64 * 1024;

/// orch's own variables: the app needs them to work, so the owner cannot set them.
const RESERVED: &[&str] = &[
    "PATH",
    "HOME",
    "LANG",
    "HOST",
    "PORT",
    "BASE_PATH",
    "DATA_DIR",
    "STORE",
];
const RESERVED_PREFIX: &[&str] = &["ORCH_", "LD_", "DOCKER_", "SYSTEMD_"];

#[derive(Serialize, Deserialize, Clone, Default, Debug)]
pub struct Var {
    pub value: String,
    pub set_at: String,
}

#[derive(Serialize, Deserialize, Default, Debug)]
pub struct Vars {
    #[serde(default)]
    pub vars: BTreeMap<String, Var>,
}

/// A name the owner may set: `[A-Z_][A-Z0-9_]{0,63}` and not one of orch's own.
pub fn check_name(n: &str) -> Result<(), String> {
    let b = n.as_bytes();
    let ok = !b.is_empty()
        && b.len() <= 64
        && (b[0].is_ascii_uppercase() || b[0] == b'_')
        && b.iter()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || *c == b'_');
    if !ok {
        return Err(
            "A variable name has 1 to 64 characters: A-Z, 0-9 and _, not starting with a digit."
                .into(),
        );
    }
    if RESERVED.contains(&n) || RESERVED_PREFIX.iter().any(|p| n.starts_with(p)) {
        return Err(format!("{n} is set by orch itself and cannot be changed."));
    }
    Ok(())
}

fn check_value(n: &str, v: &str) -> Result<(), String> {
    if v.len() > MAX_VALUE {
        return Err(format!("The value of {n} is larger than 8 KB."));
    }
    if v.contains('\0') {
        return Err(format!("The value of {n} has a zero byte."));
    }
    // one line: the container engine reads `--env-file` line by line (a PEM key: base64 it first)
    if v.contains('\n') || v.contains('\r') {
        return Err(format!(
            "The value of {n} has a line break: give it as one line."
        ));
    }
    Ok(())
}

fn dir(cfg: &Config) -> PathBuf {
    cfg.data_dir.join("app-env")
}

/// The file of one app; None for a name that is not the plain app charset (it feeds a path).
fn file(cfg: &Config, app: &str) -> Option<PathBuf> {
    crate::util::valid_app_name(app).then(|| dir(cfg).join(format!("{app}.json")))
}

/// The file as stored: names and set times in plain text, the values sealed.
#[derive(Serialize, Deserialize)]
struct Stored {
    v: u32,
    names: Vec<Named>,
    /// base64 of `nonce | ciphertext+tag`; the plain text is the JSON of `Vars`
    sealed: String,
}

#[derive(Serialize, Deserialize)]
struct Named {
    name: String,
    set_at: String,
}

pub type Key = [u8; 32];

const AAD_PREFIX: &str = "orch-publish app-env v2 ";

/// Why the variables of an app could not be read. Never holds a value.
pub const UNREADABLE: &str =
    "The server cannot read this app's variables (its key is missing or changed). Ask the server's admin.";

/// The app-variable key: read from its file, made (32 random bytes, 0600, never over an existing file) when
/// there is none. A key file that others than the server may read is refused (fail closed).
pub fn key(cfg: &Config) -> Result<Key, String> {
    key_file(&cfg.env_key_file, "app variable key")
}

/// A 32-byte key in its own file, made when there is none (`what` names it in an error). A new file holds the
/// key as 64 hex characters, so it can be copied into a password manager; an older raw file is read as it is.
pub fn key_file(p: &Path, what: &str) -> Result<Key, String> {
    let bad = |why: &str| format!("{what} {}: {why}", p.display());
    match read_key(p) {
        Ok(k) => return Ok(k),
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(bad(&e.to_string())),
        Err(_) => {}
    }
    if let Some(d) = p.parent() {
        private_dir_keep(d).map_err(|e| bad(&e.to_string()))?;
    }
    let mut k = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut k);
    let mut o = std::fs::OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600).custom_flags(libc::O_NOFOLLOW);
    }
    match o.open(p).and_then(|mut f| {
        f.write_all(crate::s3::hex(&k).as_bytes())
            .and_then(|_| f.sync_all())
    }) {
        Ok(()) => Ok(k),
        // another start made it meanwhile: use that one
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
            read_key(p).map_err(|e| bad(&e.to_string()))
        }
        Err(e) => Err(bad(&e.to_string())),
    }
}

fn read_key(p: &Path) -> std::io::Result<Key> {
    let mut o = std::fs::OpenOptions::new();
    o.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    let mut f = o.open(p)?;
    if !f.metadata()?.is_file() {
        return Err(std::io::Error::other("it is not a plain file"));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = f.metadata()?.permissions().mode();
        if mode & 0o077 != 0 {
            return Err(std::io::Error::other(
                "others may read it: make it 0600 (owned by the server's user)",
            ));
        }
    }
    let mut raw = Vec::new();
    std::io::Read::read_to_end(&mut f, &mut raw)?;
    parse_key(&raw).ok_or_else(|| {
        std::io::Error::other(
            "it must hold 32 random bytes, as 64 hex characters or as the bytes themselves",
        )
    })
}

/// What a key file holds: 64 hex characters, text an admin can copy and put back (a line end and capitals are
/// fine), or the 32 bytes themselves, as servers installed before ORCH-5639 have them.
fn parse_key(raw: &[u8]) -> Option<Key> {
    if let Ok(k) = Key::try_from(raw) {
        return Some(k);
    }
    let t = std::str::from_utf8(raw).ok()?.trim();
    if t.len() != 64 || !t.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let mut k = [0u8; 32];
    for (i, b) in k.iter_mut().enumerate() {
        *b = u8::from_str_radix(&t[2 * i..2 * i + 2], 16).ok()?;
    }
    Some(k)
}

fn seal(key: &Key, app: &str, plain: &[u8]) -> Vec<u8> {
    let c = Aes256Gcm::new(key.into());
    let mut nonce = [0u8; 12];
    rand::rngs::OsRng.fill_bytes(&mut nonce);
    let aad = format!("{AAD_PREFIX}{app}");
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

fn open_sealed(key: &Key, app: &str, blob: &[u8]) -> Option<Vec<u8>> {
    if blob.len() < 12 + 16 {
        return None;
    }
    let aad = format!("{AAD_PREFIX}{app}");
    Aes256Gcm::new(key.into())
        .decrypt(
            Nonce::from_slice(&blob[..12]),
            Payload {
                msg: &blob[12..],
                aad: aad.as_bytes(),
            },
        )
        .ok()
}

/// What a file holds: Ok((vars, true)) for the older plain form, Ok((vars, false)) for a sealed one.
fn read_file(cfg: &Config, app: &str) -> Result<(Vars, bool), String> {
    let Some(p) = file(cfg, app) else {
        return Ok((Vars::default(), false));
    };
    let raw = match std::fs::read(&p) {
        Ok(b) => b,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok((Vars::default(), false)),
        Err(_) => return Err(UNREADABLE.into()),
    };
    let obj: serde_json::Value =
        serde_json::from_slice(&raw).map_err(|_| UNREADABLE.to_string())?;
    let has = |k: &str| obj.get(k).is_some();
    // a sealed file (or anything that looks like one) is opened as sealed or not at all, never read as empty
    if has("sealed") || has("v") || has("names") {
        let st: Stored = serde_json::from_value(obj).map_err(|_| UNREADABLE.to_string())?;
        let k = key(cfg).map_err(|_| UNREADABLE.to_string())?;
        let blob = B64.decode(st.sealed).map_err(|_| UNREADABLE.to_string())?;
        let plain = open_sealed(&k, app, &blob).ok_or_else(|| UNREADABLE.to_string())?;
        let v = serde_json::from_slice(&plain).map_err(|_| UNREADABLE.to_string())?;
        return Ok((v, false));
    }
    // the older plain form: an object with `vars` and nothing else
    match obj.as_object() {
        Some(o) if o.len() == 1 && o.contains_key("vars") => serde_json::from_value::<Vars>(obj)
            .map(|v| (v, true))
            .map_err(|_| UNREADABLE.to_string()),
        _ => Err(UNREADABLE.into()),
    }
}

/// The app's variables. A missing file is none; a file that cannot be opened (no key, another key, broken)
/// is an error that names no value.
pub fn load(cfg: &Config, app: &str) -> Result<Vars, String> {
    read_file(cfg, app).map(|(v, _)| v)
}

/// The values to hand to the app process, in name order. Reserved names are dropped again here
/// (a file from an older server), so orch's own variables always win.
pub fn for_process(cfg: &Config, app: &str) -> Result<Vec<(String, String)>, String> {
    Ok(load(cfg, app)?
        .vars
        .into_iter()
        .filter(|(k, _)| check_name(k).is_ok())
        .map(|(k, v)| (k, v.value))
        .collect())
}

/// Server start: every file still in the older plain form is written sealed (then no value stays plain on
/// disk). Returns how many; a file that cannot be read is left as it is.
pub fn seal_old(cfg: &Config) -> Result<usize, String> {
    let Ok(rd) = std::fs::read_dir(dir(cfg)) else {
        return Ok(0);
    };
    let mut n = 0;
    for e in rd.flatten() {
        let name = e.file_name().to_string_lossy().to_string();
        let Some(app) = name.strip_suffix(".json") else {
            continue;
        };
        if let Ok((v, true)) = read_file(cfg, app) {
            if v.vars.is_empty() {
                continue; // nothing to seal; never a removal at start
            }
            save(cfg, app, &v).map_err(|e| format!("sealing the variables of {app}: {e}"))?;
            n += 1;
        }
    }
    Ok(n)
}

/// Names and when each was set: what may be shown. Never values.
pub fn names(vars: &Vars) -> Vec<serde_json::Value> {
    vars.vars
        .iter()
        .map(|(k, v)| serde_json::json!({"name": k, "set_at": v.set_at}))
        .collect()
}

/// Applies a change (all or nothing): `replace` starts from empty, then `unset`, then `set`.
/// Err = a plain sentence that names at most a variable, never a value.
pub fn change(
    cur: &mut Vars,
    set: &BTreeMap<String, String>,
    unset: &[String],
    replace: bool,
    now: &str,
) -> Result<(), String> {
    for n in unset {
        check_name(n)?;
    }
    for (n, v) in set {
        check_name(n)?;
        check_value(n, v)?;
    }
    let mut next = if replace {
        BTreeMap::new()
    } else {
        cur.vars.clone()
    };
    for n in unset {
        next.remove(n);
    }
    for (n, v) in set {
        next.insert(
            n.clone(),
            Var {
                value: v.clone(),
                set_at: now.into(),
            },
        );
    }
    if next.len() > MAX_VARS {
        return Err(format!("An app has at most {MAX_VARS} variables."));
    }
    let total: usize = next.iter().map(|(k, v)| k.len() + v.value.len()).sum();
    if total > MAX_TOTAL {
        return Err("All variables of an app together may not be larger than 64 KB.".into());
    }
    cur.vars = next;
    Ok(())
}

/// The key's folder: made 0700 when it is new; an existing one (such as /etc/orch-publish) keeps its mode.
fn private_dir_keep(d: &Path) -> std::io::Result<()> {
    if d.is_dir() {
        return Ok(());
    }
    private_dir(d)
}

fn private_dir(d: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(d)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(d, std::fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}

/// Writes the app's variables, sealed: a 0600 temp file next to it, flushed, then renamed into place
/// (never a half-written file). An empty set removes the file.
pub fn save(cfg: &Config, app: &str, vars: &Vars) -> std::io::Result<()> {
    let p = file(cfg, app).ok_or_else(|| std::io::Error::other("bad app name"))?;
    if vars.vars.is_empty() {
        return remove(cfg, app);
    }
    private_dir(&dir(cfg))?;
    let tmp = p.with_extension(format!("json.tmp-{}", crate::util::rand_id(8)));
    let mut o = std::fs::OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600).custom_flags(libc::O_NOFOLLOW);
    }
    let k = key(cfg).map_err(std::io::Error::other)?;
    let plain = serde_json::to_vec(vars).map_err(std::io::Error::other)?;
    let stored = Stored {
        v: 2,
        names: vars
            .vars
            .iter()
            .map(|(n, v)| Named {
                name: n.clone(),
                set_at: v.set_at.clone(),
            })
            .collect(),
        sealed: B64.encode(seal(&k, app, &plain)),
    };
    let body = serde_json::to_vec(&stored).map_err(std::io::Error::other)?;
    let r = o
        .open(&tmp)
        .and_then(|mut f| f.write_all(&body).and_then(|_| f.sync_all()))
        .and_then(|_| std::fs::rename(&tmp, &p));
    if r.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    r
}

/// Forgets every variable of the app (delete, or a new app that re-uses a name).
pub fn remove(cfg: &Config, app: &str) -> std::io::Result<()> {
    let Some(p) = file(cfg, app) else {
        return Ok(());
    };
    remove_env_files(cfg, Some(app));
    match std::fs::remove_file(p) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

/// Takes an app's variables out of the way while the delete of the app is being saved: (where they were, where they
/// are now). A server start removes what a crash leaves under the second name (`remove_env_files`).
pub fn set_aside(cfg: &Config, app: &str) -> std::io::Result<Option<(PathBuf, PathBuf)>> {
    let Some(p) = file(cfg, app) else {
        return Ok(None);
    };
    let aside = p.with_extension(format!("json.tmp-{}", crate::util::rand_id(8)));
    match std::fs::rename(&p, &aside) {
        Ok(()) => Ok(Some((p, aside))),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

/// The plain env file of one start: systemd's `EnvironmentFile=` (root reads it when the unit starts) or the
/// engine client's `--env-file`. One file per start (`<app>.<random>.env`), in the server's private folder (the
/// sandboxed app user cannot read it); it is removed when the start is over (`EnvFile` is dropped), so two
/// starts of one app (a wake beside a restart) never remove each other's file. The unit and the container
/// have no restart of their own: every start goes through the server and writes a new file from the sealed
/// store. (In container mode the engine keeps the values in the container's own settings while it runs,
/// readable only through the engine socket, which apps cannot reach.)
fn env_file(cfg: &Config, app: &str) -> Option<PathBuf> {
    crate::util::valid_app_name(app)
        .then(|| dir(cfg).join(format!("{app}.{}.env", crate::util::rand_id(12))))
}

/// A written env file; removed when dropped.
#[derive(Debug)]
pub struct EnvFile(PathBuf);

impl EnvFile {
    pub fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for EnvFile {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

/// Removes plain env files left on disk: of one app (`Some`), or every one and every unfinished temp file
/// (`None`, at server start, before any app starts: a crash or an older server may have left them).
pub fn remove_env_files(cfg: &Config, app: Option<&str>) {
    let Ok(rd) = std::fs::read_dir(dir(cfg)) else {
        return;
    };
    for e in rd.flatten() {
        let n = e.file_name().to_string_lossy().to_string();
        let plain = n.ends_with(".env") || n.contains(".tmp-");
        let mine = match app {
            // app names have no dot: `<app>.env` (older) and `<app>.<random>.env` are this app's only
            Some(a) => n.strip_prefix(a).is_some_and(|r| r.starts_with('.')) && n.ends_with(".env"),
            None => plain,
        };
        if mine {
            let _ = std::fs::remove_file(e.path());
        }
    }
}

pub fn env_file_text(vars: &[(String, String)]) -> String {
    let mut s = String::new();
    for (k, v) in vars {
        let mut e = String::with_capacity(v.len() + 2);
        for c in v.chars() {
            match c {
                '\\' | '"' | '$' | '`' => {
                    e.push('\\');
                    e.push(c);
                }
                _ => e.push(c),
            }
        }
        s.push_str(&format!("{k}=\"{e}\"\n"));
    }
    s
}

/// The container engine's `--env-file`: `NAME=value` lines, the value taken as written (no quotes, no
/// expansion). Values have no line breaks (`check_value`); a stray one from an older file is dropped here.
pub fn docker_env_file_text(vars: &[(String, String)]) -> String {
    vars.iter()
        .filter(|(_, v)| !v.contains('\n') && !v.contains('\r'))
        .map(|(k, v)| format!("{k}={v}\n"))
        .collect()
}

/// Writes the private env file of one start (systemd's `EnvironmentFile=` or the engine's `--env-file`);
/// None for no variables. The file is removed when the returned `EnvFile` is dropped.
pub fn write_env_file(
    cfg: &Config,
    app: &str,
    vars: &[(String, String)],
    docker: bool,
) -> std::io::Result<Option<EnvFile>> {
    if vars.is_empty() {
        return Ok(None);
    }
    let p = env_file(cfg, app).ok_or_else(|| std::io::Error::other("bad app name"))?;
    private_dir(&dir(cfg))?;
    let mut o = std::fs::OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600).custom_flags(libc::O_NOFOLLOW);
    }
    let text = if docker {
        docker_env_file_text(vars)
    } else {
        env_file_text(vars)
    };
    let f = o.open(&p)?;
    let guard = EnvFile(p); // from here on the file goes again on any error
    let mut f = f;
    f.write_all(text.as_bytes()).and_then(|_| f.sync_all())?;
    Ok(Some(guard))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn m(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }

    #[test]
    fn names_are_checked() {
        for ok in ["API_KEY", "_X", "A1", "OPENAI_API_KEY"] {
            assert!(check_name(ok).is_ok(), "{ok}");
        }
        for bad in [
            "",
            "1A",
            "api_key",
            "A-B",
            "A B",
            "PATH",
            "PORT",
            "DATA_DIR",
            "ORCH_X",
            "LD_PRELOAD",
        ] {
            assert!(check_name(bad).is_err(), "{bad}");
        }
        assert!(check_name(&"A".repeat(65)).is_err());
    }

    #[test]
    fn change_is_all_or_nothing_and_never_quotes_a_value() {
        let mut v = Vars::default();
        change(&mut v, &m(&[("TOKEN", "s3cr3t-value")]), &[], false, "t1").unwrap();
        let bad = m(&[("OK", "x"), ("PATH", "s3cr3t-value")]);
        let e = change(&mut v, &bad, &[], false, "t2").unwrap_err();
        assert!(!e.contains("s3cr3t"));
        assert_eq!(v.vars.len(), 1, "nothing applied on a refusal");
        let big = m(&[("BIG", &"x".repeat(MAX_VALUE + 1))]);
        assert!(change(&mut v, &big, &[], false, "t2").is_err());
        assert!(change(&mut v, &m(&[("Z", "a\0b")]), &[], false, "t2").is_err());
        assert!(change(&mut v, &m(&[("Z", "a\nb")]), &[], false, "t2").is_err());
        change(&mut v, &m(&[("B", "2")]), &["TOKEN".into()], false, "t3").unwrap();
        assert_eq!(v.vars.keys().collect::<Vec<_>>(), ["B"]);
        change(&mut v, &m(&[("C", "3")]), &[], true, "t4").unwrap();
        assert_eq!(v.vars.keys().collect::<Vec<_>>(), ["C"]);
    }

    #[test]
    fn limits_count_and_total() {
        let mut v = Vars::default();
        let many: BTreeMap<_, _> = (0..=MAX_VARS)
            .map(|i| (format!("V{i}"), "x".to_string()))
            .collect();
        assert!(change(&mut v, &many, &[], false, "t").is_err());
        let fat: BTreeMap<_, _> = (0..9)
            .map(|i| (format!("V{i}"), "x".repeat(MAX_VALUE)))
            .collect();
        assert!(change(&mut v, &fat, &[], false, "t").is_err());
    }

    #[test]
    fn env_file_escapes() {
        let t = env_file_text(&[("A".into(), "a\"b$c`d\\e\nf".into())]);
        assert_eq!(t, "A=\"a\\\"b\\$c\\`d\\\\e\nf\"\n");
        let d = docker_env_file_text(&[
            ("A".into(), "x \"$y\" #z".into()),
            ("B".into(), "l1\nl2".into()),
        ]);
        assert_eq!(d, "A=x \"$y\" #z\n");
    }

    #[test]
    fn save_load_remove_private() {
        let d = tempfile::tempdir().unwrap();
        let cfg = Config::new(d.path().to_path_buf(), "t".into());
        let mut v = Vars::default();
        change(&mut v, &m(&[("TOKEN", "abc")]), &[], false, "t").unwrap();
        save(&cfg, "my-app", &v).unwrap();
        assert_eq!(
            for_process(&cfg, "my-app").unwrap(),
            vec![("TOKEN".to_string(), "abc".to_string())]
        );
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let f = std::fs::metadata(d.path().join("app-env/my-app.json")).unwrap();
            assert_eq!(f.permissions().mode() & 0o777, 0o600);
            let dm = std::fs::metadata(d.path().join("app-env")).unwrap();
            assert_eq!(dm.permissions().mode() & 0o777, 0o700);
        }
        let kept = write_env_file(&cfg, "my-app", &for_process(&cfg, "my-app").unwrap(), false)
            .unwrap()
            .unwrap();
        assert!(kept.path().exists());
        let p = kept.path().to_path_buf();
        std::mem::forget(kept); // as if the server stopped mid-start
        remove(&cfg, "my-app").unwrap();
        assert!(for_process(&cfg, "my-app").unwrap().is_empty());
        assert!(!p.exists());
        assert!(load(&cfg, "../x").unwrap().vars.is_empty());
    }

    #[test]
    fn sealed_on_disk_and_bound_to_the_app() {
        let d = tempfile::tempdir().unwrap();
        let cfg = Config::new(d.path().to_path_buf(), "t".into());
        let mut v = Vars::default();
        change(&mut v, &m(&[("TOKEN", "s3cr3t-abc")]), &[], false, "t").unwrap();
        save(&cfg, "app-a", &v).unwrap();
        let raw = std::fs::read_to_string(d.path().join("app-env/app-a.json")).unwrap();
        assert!(!raw.contains("s3cr3t") && raw.contains("TOKEN"), "{raw}");
        // the same file under another app's name does not open
        std::fs::copy(
            d.path().join("app-env/app-a.json"),
            d.path().join("app-env/app-b.json"),
        )
        .unwrap();
        assert!(load(&cfg, "app-b").is_err());
        // a changed byte does not open either
        let mut st: serde_json::Value = serde_json::from_str(&raw).unwrap();
        let mut b = B64.decode(st["sealed"].as_str().unwrap()).unwrap();
        let last = b.len() - 1;
        b[last] ^= 1;
        st["sealed"] = B64.encode(b).into();
        std::fs::write(d.path().join("app-env/app-a.json"), st.to_string()).unwrap();
        let e = load(&cfg, "app-a").unwrap_err();
        assert!(!e.contains("s3cr3t"));
    }

    #[test]
    fn old_plain_files_are_sealed_once() {
        let d = tempfile::tempdir().unwrap();
        let cfg = Config::new(d.path().to_path_buf(), "t".into());
        std::fs::create_dir_all(d.path().join("app-env")).unwrap();
        let plain = r#"{"vars":{"TOKEN":{"value":"s3cr3t-old","set_at":"t"}}}"#;
        std::fs::write(d.path().join("app-env/old-app.json"), plain).unwrap();
        assert_eq!(
            for_process(&cfg, "old-app").unwrap(),
            vec![("TOKEN".to_string(), "s3cr3t-old".to_string())]
        );
        assert_eq!(seal_old(&cfg).unwrap(), 1);
        let raw = std::fs::read_to_string(d.path().join("app-env/old-app.json")).unwrap();
        assert!(!raw.contains("s3cr3t"), "{raw}");
        assert_eq!(for_process(&cfg, "old-app").unwrap()[0].1, "s3cr3t-old");
        assert_eq!(seal_old(&cfg).unwrap(), 0, "a sealed file is left as it is");
    }

    #[cfg(unix)]
    #[test]
    fn a_key_others_may_read_is_refused() {
        use std::os::unix::fs::PermissionsExt;
        let d = tempfile::tempdir().unwrap();
        let mut cfg = Config::new(d.path().to_path_buf(), "t".into());
        cfg.env_key_file = d.path().join("etc/app-env.key");
        let k1 = key(&cfg).unwrap();
        assert_eq!(key(&cfg).unwrap(), k1, "made once, then read");
        std::fs::set_permissions(&cfg.env_key_file, std::fs::Permissions::from_mode(0o640))
            .unwrap();
        assert!(key(&cfg).is_err());
        std::fs::set_permissions(&cfg.env_key_file, std::fs::Permissions::from_mode(0o600))
            .unwrap();
        std::fs::write(&cfg.env_key_file, b"short").unwrap();
        assert!(
            key(&cfg).is_err(),
            "a key of the wrong size is refused, never replaced"
        );
        // a symlink in place of the key is not followed
        std::fs::remove_file(&cfg.env_key_file).unwrap();
        std::os::unix::fs::symlink(d.path().join("elsewhere"), &cfg.env_key_file).unwrap();
        assert!(key(&cfg).is_err());
    }

    #[test]
    fn a_key_is_read_as_raw_bytes_or_as_text() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("app-backup.key");
        let put = |b: &[u8]| {
            std::fs::write(&p, b).unwrap();
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o600)).unwrap();
            }
        };
        let k: Key = std::array::from_fn(|i| (i as u8).wrapping_mul(7).wrapping_add(0x80));
        let text = crate::s3::hex(&k);
        // an existing server: 32 raw bytes, read as they are and never rewritten
        put(&k);
        assert_eq!(key_file(&p, "backup key").unwrap(), k);
        assert_eq!(std::fs::read(&p).unwrap(), k);
        // the text form, as the installer writes it and as an admin pastes it back (a line end, capitals)
        for form in [
            text.clone(),
            format!("{text}\n"),
            format!("  {}\r\n", text.to_uppercase()),
        ] {
            put(form.as_bytes());
            assert_eq!(key_file(&p, "backup key").unwrap(), k, "{form:?}");
            assert_eq!(std::fs::read(&p).unwrap(), form.as_bytes(), "left as it is");
        }
        // anything else is refused, and the error says both forms
        for bad in [
            text[..62].to_string(),
            format!("{text}00"),
            format!("+{}", &text[1..]),
            format!("{}zz", &text[2..]),
            B64.encode(k),
        ] {
            put(bad.as_bytes());
            let e = key_file(&p, "backup key").unwrap_err();
            assert!(e.contains("64 hex characters"), "{bad:?}: {e}");
            assert_eq!(std::fs::read(&p).unwrap(), bad.as_bytes(), "never replaced");
        }
    }

    #[test]
    fn a_new_key_is_made_as_text() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("etc/app-env.key");
        let k = key_file(&p, "app variable key").unwrap();
        assert_eq!(std::fs::read_to_string(&p).unwrap(), crate::s3::hex(&k));
        assert_eq!(key_file(&p, "app variable key").unwrap(), k);
    }

    #[test]
    fn env_files_are_per_start_and_dropped() {
        let d = tempfile::tempdir().unwrap();
        let cfg = Config::new(d.path().to_path_buf(), "t".into());
        let v = [("A".to_string(), "b".to_string())];
        let one = write_env_file(&cfg, "my-app", &v, true).unwrap().unwrap();
        let two = write_env_file(&cfg, "my-app", &v, true).unwrap().unwrap();
        assert_ne!(one.path(), two.path(), "two starts never share a file");
        let p1 = one.path().to_path_buf();
        drop(one);
        assert!(!p1.exists() && two.path().exists());
        assert!(write_env_file(&cfg, "my-app", &[], true).unwrap().is_none());
        // left-overs (a crash, an older server) go at start; another app's file is not this app's
        let p2 = two.path().to_path_buf();
        std::mem::forget(two);
        let other = write_env_file(&cfg, "my-app-2", &v, false)
            .unwrap()
            .unwrap();
        let po = other.path().to_path_buf();
        std::mem::forget(other);
        std::fs::write(d.path().join("app-env/my-app.env"), "A=b").unwrap();
        std::fs::write(d.path().join("app-env/x.json.tmp-abc"), "{}").unwrap();
        remove_env_files(&cfg, Some("my-app"));
        assert!(!p2.exists() && !d.path().join("app-env/my-app.env").exists());
        assert!(po.exists(), "my-app-2 is another app");
        remove_env_files(&cfg, None);
        assert!(!po.exists() && !d.path().join("app-env/x.json.tmp-abc").exists());
    }

    #[test]
    fn a_damaged_sealed_file_is_never_read_as_empty_or_removed() {
        let d = tempfile::tempdir().unwrap();
        let cfg = Config::new(d.path().to_path_buf(), "t".into());
        let mut v = Vars::default();
        change(&mut v, &m(&[("TOKEN", "abc")]), &[], false, "t").unwrap();
        save(&cfg, "app-a", &v).unwrap();
        let f = d.path().join("app-env/app-a.json");
        let mut st: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(&f).unwrap()).unwrap();
        st.as_object_mut().unwrap().remove("names");
        std::fs::write(&f, st.to_string()).unwrap();
        assert!(load(&cfg, "app-a").is_err());
        for odd in [r#"{"other":1}"#, r#"{"vars":{},"x":1}"#, "[]", "not json"] {
            std::fs::write(d.path().join("app-env/app-b.json"), odd).unwrap();
            assert!(load(&cfg, "app-b").is_err(), "{odd}");
        }
        std::fs::write(d.path().join("app-env/app-c.json"), r#"{"vars":{}}"#).unwrap();
        assert_eq!(seal_old(&cfg).unwrap(), 0);
        assert!(
            f.exists() && d.path().join("app-env/app-c.json").exists(),
            "nothing removed at start"
        );
    }

    #[cfg(unix)]
    #[test]
    fn a_key_that_is_no_plain_file_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let mut cfg = Config::new(d.path().to_path_buf(), "t".into());
        cfg.env_key_file = d.path().join("keydir");
        std::fs::create_dir(&cfg.env_key_file).unwrap();
        assert!(key(&cfg).is_err());
    }
}
