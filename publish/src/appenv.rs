//! An app's own environment variables (ORCH-2484): API keys, tokens and settings the owner pushes with
//! `orch publish env set`. Values are secrets: they live only in `<data>/app-env/<app>.json` (folder 0700,
//! file 0600, the server's own data that sandboxed apps cannot see), are handed to the app process at start
//! and never appear in an answer, a log line, the admin page or a command line. Names may be shown.
use std::collections::BTreeMap;
use std::io::Write;
use std::path::{Path, PathBuf};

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

pub fn load(cfg: &Config, app: &str) -> Vars {
    let Some(p) = file(cfg, app) else {
        return Vars::default();
    };
    std::fs::read(&p)
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default()
}

/// The values to hand to the app process, in name order. Reserved names are dropped again here
/// (a file from an older server), so orch's own variables always win.
pub fn for_process(cfg: &Config, app: &str) -> Vec<(String, String)> {
    load(cfg, app)
        .vars
        .into_iter()
        .filter(|(k, _)| check_name(k).is_ok())
        .map(|(k, v)| (k, v.value))
        .collect()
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

fn private_dir(d: &Path) -> std::io::Result<()> {
    std::fs::create_dir_all(d)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(d, std::fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}

/// Writes the app's variables: a 0600 temp file next to it, flushed, then renamed into place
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
    let body = serde_json::to_vec(vars).map_err(std::io::Error::other)?;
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
    let _ = std::fs::remove_file(env_file(cfg, app).unwrap_or_default());
    match std::fs::remove_file(p) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

/// systemd sandbox: the EnvironmentFile systemd (root) reads when the unit starts. It stays in the
/// server's private folder (the sandboxed app user cannot read it) for as long as the app lives, so a
/// restart of the unit finds it. Values go in double quotes with `\` `"` `$` and backquote escaped; a
/// newline stays as it is (systemd keeps newlines inside double quotes).
pub fn env_file(cfg: &Config, app: &str) -> Option<PathBuf> {
    crate::util::valid_app_name(app).then(|| dir(cfg).join(format!("{app}.env")))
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

/// Writes (or removes, for no variables) the private env file the runner points at (systemd's
/// `EnvironmentFile=` or the engine's `--env-file`); Some(path) when there is one.
pub fn write_env_file(
    cfg: &Config,
    app: &str,
    vars: &[(String, String)],
    docker: bool,
) -> std::io::Result<Option<PathBuf>> {
    let p = env_file(cfg, app).ok_or_else(|| std::io::Error::other("bad app name"))?;
    if vars.is_empty() {
        let _ = std::fs::remove_file(&p);
        return Ok(None);
    }
    private_dir(&dir(cfg))?;
    let tmp = p.with_extension(format!("env.tmp-{}", crate::util::rand_id(8)));
    let mut o = std::fs::OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600).custom_flags(libc::O_NOFOLLOW);
    }
    let r = o
        .open(&tmp)
        .and_then(|mut f| {
            let text = if docker {
                docker_env_file_text(vars)
            } else {
                env_file_text(vars)
            };
            f.write_all(text.as_bytes()).and_then(|_| f.sync_all())
        })
        .and_then(|_| std::fs::rename(&tmp, &p));
    if r.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    r.map(|_| Some(p))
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
            for_process(&cfg, "my-app"),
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
        write_env_file(&cfg, "my-app", &for_process(&cfg, "my-app"), false).unwrap();
        assert!(d.path().join("app-env/my-app.env").exists());
        remove(&cfg, "my-app").unwrap();
        assert!(for_process(&cfg, "my-app").is_empty());
        assert!(!d.path().join("app-env/my-app.env").exists());
        assert!(load(&cfg, "../x").vars.is_empty());
    }
}
