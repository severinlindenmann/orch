//! What the operator sets for one app (ORCH-5269): memory and processor, stay awake, and a daily backup of its data
//! folder. Backups are sealed files: the newest on this disk, all of them in the S3 store when there is one.
//!
//! A backup copies the folder twice: once while the app runs, then only what changed while the app is held still
//! (seconds, not minutes). So the copy is one moment of the folder, which a database file recovers from like after a
//! power cut. The folder belongs to app code: it is walked by folder handle and no link is ever followed.
use crate::db::{self, AppOps, BackupRow};
use crate::err::{ApiError, ApiResult};
use crate::{appenv, apps, util, State};
use aes_gcm::aead::{Aead, KeyInit};
use aes_gcm::{Aes256Gcm, Nonce};
use hmac::{Hmac, Mac};
use rand::RngCore;
use rustix::fs::{fstat, openat, Dir, Mode, OFlags};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::os::fd::{AsFd, OwnedFd};
use std::os::unix::fs::PermissionsExt;
use std::path::{Component, Path, PathBuf};
use std::time::{Duration, Instant, SystemTime};

/// Backups kept per app, and how many of them stay on this disk once they are in S3 too.
const KEEP: usize = 7;
const KEEP_LOCAL: usize = 2;
/// Backups of an app that is gone are kept this long.
const KEEP_GONE_DAYS: i64 = 30;
/// What a restore replaced stays beside the data under this name and its day, for a week.
const BEFORE: &str = "data.before-restore-";
const KEEP_BEFORE_DAYS: i64 = 7;
const EVERY_HOURS: i64 = 24;
/// After a failed backup the next try waits this long.
const RETRY_HOURS: i64 = 1;
/// No good backup for this long shows as late.
const LATE_HOURS: i64 = 36;
/// An app is held still at most this long; a folder that changes faster than that is not backed up.
const HOLD_LIMIT: Duration = Duration::from_secs(60);
const MIN_MEMORY_MB: u32 = 128;
const MAX_MEMORY_MB: u32 = 2048;
const MIN_CPU_MILLI: u32 = 500;
const MAX_CPU_MILLI: u32 = 2000;

/// Starts of an app that must stay awake (`apps::keep_awake`), in memory.
#[derive(Default)]
pub struct Care {
    /// failed or repeated starts in a row, and when the last one was
    pub starts: std::sync::Mutex<HashMap<String, (u32, Instant)>>,
    /// when and how the app last ended by itself
    pub ended: std::sync::Mutex<HashMap<String, (String, String)>>,
    /// one backup or restore at a time on this server
    busy: tokio::sync::Mutex<()>,
}

// ---------------------------------------------------------------- settings

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct Change {
    pub memory_mb: Option<u32>,
    pub cpus: Option<f64>,
    pub awake: Option<bool>,
    pub backup: Option<bool>,
}

fn hours_ago(h: i64) -> String {
    (chrono::Utc::now() - chrono::Duration::hours(h))
        .format("%Y-%m-%dT%H:%M:%SZ")
        .to_string()
}

/// The operator's settings of an app and the state of its backups, as every app answer shows them.
pub fn ops_json(st: &State, app: &str, workspace: &str) -> Value {
    let (o, last) = {
        let c = st.db.lock().unwrap();
        let last = db::backups_of(&c, app, workspace)
            .unwrap_or_default()
            .into_iter()
            .next();
        (db::app_ops(&c, app).unwrap_or_default(), last)
    };
    let ended = st.care.ended.lock().unwrap().get(app).cloned();
    let old = hours_ago(LATE_HOURS);
    let late = o.backup
        && o.backup_since.as_deref().is_some_and(|s| s < old.as_str())
        && last.as_ref().is_none_or(|b| b.created_at < old);
    json!({
        "memory_mb": o.memory_mb.unwrap_or(MIN_MEMORY_MB),
        "cpus": f64::from(o.cpu_milli.unwrap_or(MIN_CPU_MILLI)) / 1000.0,
        "stay_awake": o.awake,
        "last_end": ended.map(|(at, why)| json!({"at": at, "why": why})),
        "backup": {
            "on": o.backup,
            "last_at": last.as_ref().map(|b| b.created_at.clone()),
            "off_server": last.as_ref().is_some_and(|b| b.s3),
            "error": o.backup_error,
            "late": late,
        },
    })
}

/// Changes the settings of one app (operator only). New limits hold from the next start, so a running app restarts.
pub async fn change(st: &State, app: &str, ch: Change) -> ApiResult<Value> {
    let _g = st.app_lock.lock().await;
    let row = db::get_app(&st.db.lock().unwrap(), app)?
        .ok_or_else(|| ApiError::not_found("No such app."))?;
    if row.stack == "static"
        && (ch.memory_mb.is_some() || ch.cpus.is_some() || ch.awake == Some(true))
    {
        return Err(ApiError::invalid(
            "This app is only files: it has no program that needs memory or could sleep.",
        ));
    }
    if ch.backup == Some(true) {
        // fail now, not at night
        key(st)?;
    }
    let limits_changed = {
        let c = st.db.lock().unwrap();
        let mut o = db::app_ops(&c, app)?;
        let before = (o.memory_mb, o.cpu_milli);
        let was_in_care = o.awake || o.backup;
        if let Some(m) = ch.memory_mb {
            if !(MIN_MEMORY_MB..=MAX_MEMORY_MB).contains(&m) {
                return Err(ApiError::invalid(format!(
                    "Memory must be {MIN_MEMORY_MB} to {MAX_MEMORY_MB} MB."
                )));
            }
            o.memory_mb = (m != MIN_MEMORY_MB).then_some(m);
            let sum = db::ops_memory(&c, app)? + i64::from(o.memory_mb.unwrap_or(0));
            if o.memory_mb > before.0 && sum > i64::from(st.cfg.apps_memory_mb) {
                return Err(ApiError::conflict(format!(
                    "That is {sum} MB for all apps with more memory, over this server's {} MB (ORCH_PUBLISH_APPS_MEMORY_MB).",
                    st.cfg.apps_memory_mb
                )));
            }
        }
        if let Some(n) = ch.cpus {
            let milli = (n * 1000.0).round();
            if !(f64::from(MIN_CPU_MILLI)..=f64::from(MAX_CPU_MILLI)).contains(&milli) {
                return Err(ApiError::invalid("Processors must be 0.5 to 2."));
            }
            let milli = milli as u32;
            o.cpu_milli = (milli != MIN_CPU_MILLI).then_some(milli);
        }
        if let Some(a) = ch.awake {
            o.awake = a;
        }
        if let Some(b) = ch.backup {
            if b != o.backup {
                o.backup_since = b.then(util::now);
                o.backup_error = None;
                o.backup_tried = None;
            }
            o.backup = b;
        }
        // in care now or until now: its old end date goes for good. Else turning the setting off could bring back a
        // day long past, and the next sweep would delete the app
        if o.awake || o.backup || was_in_care {
            c.execute("UPDATE apps SET expires_at=NULL WHERE name=?1", [app])?;
        }
        db::put_app_ops(&c, app, &o)?;
        before != (o.memory_mb, o.cpu_milli)
    };
    st.care.starts.lock().unwrap().remove(app);
    let mut restarted = false;
    if limits_changed && row.status == "running" && st.runner.is_alive(app) {
        // the settings are saved: a restart that is not saved leaves the app running as before
        match apps::start_existing(st, &row).await {
            Ok(s) => restarted = s == "running",
            Err(e) => {
                tracing::error!(app = %app, "not restarted with its new limits: {}", e.message)
            }
        }
    }
    let mut v = ops_json(st, app, &row.workspace);
    v["name"] = json!(app);
    v["restarted"] = json!(restarted);
    v["status"] = json!(apps::status_of(st, &row));
    if ch.backup == Some(true) {
        v["key_file"] = json!(st.cfg.backup_key_file.display().to_string());
        v["s3"] = json!(st.s3.is_some());
    }
    Ok(v)
}

// ---------------------------------------------------------------- the sealed file

const MAGIC: &[u8; 8] = b"ORCHBK01";
const CHUNK: usize = 1 << 20;
const TAG: usize = 16;

fn key(st: &State) -> ApiResult<appenv::Key> {
    appenv::key_file(&st.cfg.backup_key_file, "backup key").map_err(|e| {
        tracing::error!("{e}");
        ApiError::new(
            500,
            "backup_key",
            format!("The backup key cannot be used: {e}. See \"One app that needs more\" in docs/publish.md."),
        )
    })
}

/// One file's own key: from the server's backup key, the file's random salt and the app's name, so a backup of one
/// app never opens as another's.
fn cipher(key: &appenv::Key, salt: &[u8; 32], app: &str) -> Aes256Gcm {
    let mut m =
        <Hmac<sha2::Sha256> as Mac>::new_from_slice(key).expect("hmac takes any key length");
    m.update(MAGIC);
    m.update(salt);
    m.update(app.as_bytes());
    Aes256Gcm::new(&m.finalize().into_bytes())
}

/// Counter and "last piece" mark: a cut, reordered or lengthened file does not open.
fn nonce(n: u64, last: bool) -> [u8; 12] {
    let mut x = [0u8; 12];
    x[..8].copy_from_slice(&n.to_be_bytes());
    x[11] = last as u8;
    x
}

struct Seal<W: Write> {
    out: W,
    aead: Aes256Gcm,
    buf: Vec<u8>,
    n: u64,
}

impl<W: Write> Seal<W> {
    fn new(mut out: W, key: &appenv::Key, app: &str) -> std::io::Result<Self> {
        let mut salt = [0u8; 32];
        rand::rngs::OsRng.fill_bytes(&mut salt);
        out.write_all(MAGIC)?;
        out.write_all(&salt)?;
        Ok(Seal {
            out,
            aead: cipher(key, &salt, app),
            buf: Vec::with_capacity(CHUNK),
            n: 0,
        })
    }

    fn piece(&mut self, last: bool) -> std::io::Result<()> {
        let x = nonce(self.n, last);
        let ct = self
            .aead
            .encrypt(Nonce::from_slice(&x), self.buf.as_slice())
            .map_err(|_| std::io::Error::other("could not seal the backup"))?;
        self.out.write_all(&ct)?;
        self.buf.clear();
        self.n += 1;
        Ok(())
    }

    fn finish(mut self) -> std::io::Result<W> {
        self.piece(true)?;
        self.out.flush()?;
        Ok(self.out)
    }
}

impl<W: Write> Write for Seal<W> {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        // a full piece goes out only when more follows, so the last one is always marked
        if self.buf.len() == CHUNK {
            self.piece(false)?;
        }
        let n = b.len().min(CHUNK - self.buf.len());
        self.buf.extend_from_slice(&b[..n]);
        Ok(n)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

struct Open<R: Read> {
    src: R,
    aead: Aes256Gcm,
    /// sealed bytes read ahead: one piece and one byte, to know whether it is the last
    ahead: Vec<u8>,
    plain: Vec<u8>,
    pos: usize,
    n: u64,
    done: bool,
}

impl<R: Read> Open<R> {
    fn new(mut src: R, key: &appenv::Key, app: &str) -> std::io::Result<Self> {
        let mut head = [0u8; 40];
        src.read_exact(&mut head)
            .map_err(|_| std::io::Error::other("this is not a backup file"))?;
        if &head[..8] != MAGIC {
            return Err(std::io::Error::other("this is not a backup file"));
        }
        let salt: [u8; 32] = head[8..].try_into().expect("32 bytes");
        Ok(Open {
            src,
            aead: cipher(key, &salt, app),
            ahead: Vec::new(),
            plain: Vec::new(),
            pos: 0,
            n: 0,
            done: false,
        })
    }

    fn next(&mut self) -> std::io::Result<()> {
        let want = CHUNK + TAG + 1 - self.ahead.len();
        (&mut self.src)
            .take(want as u64)
            .read_to_end(&mut self.ahead)?;
        let last = self.ahead.len() <= CHUNK + TAG;
        let rest = if last {
            Vec::new()
        } else {
            self.ahead.split_off(CHUNK + TAG)
        };
        let x = nonce(self.n, last);
        self.plain = self
            .aead
            .decrypt(Nonce::from_slice(&x), self.ahead.as_slice())
            .map_err(|_| {
                std::io::Error::other(
                    "the backup does not open: it is damaged, of another app, or sealed with another key",
                )
            })?;
        self.ahead = rest;
        self.pos = 0;
        self.n += 1;
        self.done = last;
        Ok(())
    }
}

impl<R: Read> Read for Open<R> {
    fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
        while self.pos == self.plain.len() {
            if self.done {
                return Ok(0);
            }
            self.next()?;
        }
        let n = b.len().min(self.plain.len() - self.pos);
        b[..n].copy_from_slice(&self.plain[self.pos..self.pos + n]);
        self.pos += n;
        Ok(n)
    }
}

// ---------------------------------------------------------------- copying a folder app code can change

#[derive(Clone, Copy, PartialEq)]
struct Stamp {
    size: i64,
    mtime: (i64, i64),
    ctime: (i64, i64),
}

/// What a walk saw: each file's stamp, taken before its bytes were read.
#[derive(Default)]
struct Seen {
    files: HashMap<PathBuf, Stamp>,
    dirs: std::collections::HashSet<PathBuf>,
    /// links, sockets and the like: not in a backup, only counted
    skipped: u64,
    /// bytes copied since the last look at the free disk
    since_look: u64,
}

struct Copy<'a> {
    to: &'a Path,
    /// second walk: the first one's stamps, and the time (unix seconds) from which every change counts
    before: Option<(&'a Seen, i64)>,
    until: Option<Instant>,
    /// free disk that must stay
    floor: u64,
}

/// First walk: what vanishes or cannot be read is left to the second one, which fails on it.
fn walk(c: &Copy, dir: OwnedFd, rel: &Path, depth: usize, seen: &mut Seen) -> std::io::Result<()> {
    if depth > 64 {
        return Err(std::io::Error::other("folders are nested too deep"));
    }
    let strict = c.before.is_some();
    std::fs::create_dir_all(c.to.join(rel))?;
    seen.dirs.insert(rel.to_path_buf());
    for e in Dir::read_from(&dir)? {
        let e = e?;
        let raw = e.file_name().to_bytes();
        if raw == b"." || raw == b".." {
            continue;
        }
        let name = <std::ffi::OsStr as std::os::unix::ffi::OsStrExt>::from_bytes(raw);
        let path = rel.join(name);
        if c.until.is_some_and(|t| Instant::now() > t) {
            return Err(std::io::Error::other(
                "the folder changes too fast to copy it in one minute",
            ));
        }
        match one(c, dir.as_fd(), name, &path, depth, seen) {
            Err(e) if strict => {
                return Err(std::io::Error::other(format!(
                    // the app chose the name: escaped, it goes to logs and to the operator's terminal
                    "{}: {e}",
                    path.to_string_lossy().escape_debug()
                )));
            }
            // a full disk or a folder too deep ends the first walk too; the rest is left to the second
            Err(e) if e.kind() == std::io::ErrorKind::StorageFull => return Err(e),
            _ => {}
        }
    }
    Ok(())
}

fn one(
    c: &Copy,
    dir: std::os::fd::BorrowedFd,
    name: &std::ffi::OsStr,
    path: &Path,
    depth: usize,
    seen: &mut Seen,
) -> std::io::Result<()> {
    use rustix::fs::{statat, AtFlags, FileType};
    let kind = FileType::from_raw_mode(statat(dir, name, AtFlags::SYMLINK_NOFOLLOW)?.st_mode);
    if kind != FileType::RegularFile && kind != FileType::Directory {
        seen.skipped += 1;
        return Ok(());
    }
    // NOFOLLOW: a link put there since the look above is refused; NONBLOCK: a pipe never holds us
    let fd = openat(
        dir,
        name,
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC,
        Mode::empty(),
    )?;
    let s = fstat(&fd)?;
    match FileType::from_raw_mode(s.st_mode) {
        FileType::Directory => return walk(c, fd, path, depth + 1, seen),
        FileType::RegularFile => {}
        _ => {
            seen.skipped += 1;
            return Ok(());
        }
    }
    let mut src = std::fs::File::from(fd);
    let m = src.metadata()?;
    let stamp = {
        use std::os::unix::fs::MetadataExt;
        Stamp {
            size: m.size() as i64,
            mtime: (m.mtime(), m.mtime_nsec()),
            ctime: (m.ctime(), m.ctime_nsec()),
        }
    };
    if let Some((before, since)) = c.before {
        if before.files.get(path) == Some(&stamp) && stamp.ctime.0 < since && stamp.mtime.0 < since
        {
            seen.files.insert(path.to_path_buf(), stamp);
            return Ok(());
        }
    }
    let to = c.to.join(path);
    let _ = std::fs::remove_file(&to);
    let mut out = std::fs::File::create(&to)?;
    let mut buf = vec![0u8; 256 * 1024];
    loop {
        if c.until.is_some_and(|t| Instant::now() > t) {
            return Err(std::io::Error::other(
                "it takes longer than one minute to copy",
            ));
        }
        let n = src.read(&mut buf)?;
        if n == 0 {
            break;
        }
        out.write_all(&buf[..n])?;
        // a folder that grows while it is copied must not fill the disk of the whole server
        seen.since_look += n as u64;
        if seen.since_look > 64 << 20 {
            seen.since_look = 0;
            room_above(c.to, 0, c.floor)
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::StorageFull, e))?;
        }
    }
    // the app must be able to write its file after a restore (same group, another user)
    out.set_permissions(std::fs::Permissions::from_mode(
        (m.permissions().mode() & 0o777) | 0o660,
    ))?;
    if let Ok(t) = m.modified() {
        let _ = out.set_modified(t);
    }
    // only now: a copy that broke off has no stamp, so the second walk makes it again
    seen.files.insert(path.to_path_buf(), stamp);
    Ok(())
}

fn open_dir(p: &Path) -> std::io::Result<OwnedFd> {
    Ok(rustix::fs::open(
        p,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::empty(),
    )?)
}

/// Copies `from` into `to` while the app runs.
fn first_copy(from: &Path, to: &Path, floor: u64) -> std::io::Result<(Seen, i64)> {
    // two seconds back: file times move in steps, a change in the same step must not be missed
    let since = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() as i64)
        - 2;
    let mut seen = Seen::default();
    let c = Copy {
        to,
        before: None,
        until: None,
        floor,
    };
    walk(&c, open_dir(from)?, Path::new(""), 0, &mut seen)?;
    Ok((seen, since))
}

/// The app is held still: copies what changed since and takes out what is gone. Fails on anything it cannot read.
fn second_copy(
    from: &Path,
    to: &Path,
    first: &Seen,
    since: i64,
    floor: u64,
) -> std::io::Result<Seen> {
    let mut seen = Seen::default();
    let c = Copy {
        to,
        before: Some((first, since)),
        until: Some(Instant::now() + HOLD_LIMIT),
        floor,
    };
    // a name that changed between file and folder: the first copy goes before the new kind is written
    walk_clean(&c, from, first)?;
    walk(&c, open_dir(from)?, Path::new(""), 0, &mut seen)?;
    for f in first.files.keys().filter(|f| !seen.files.contains_key(*f)) {
        let _ = std::fs::remove_file(to.join(f));
    }
    let mut gone: Vec<_> = first
        .dirs
        .iter()
        .filter(|d| !seen.dirs.contains(*d))
        .collect();
    gone.sort_by_key(|d| std::cmp::Reverse(d.components().count()));
    for d in gone {
        let _ = std::fs::remove_dir_all(to.join(d));
    }
    Ok(seen)
}

fn walk_clean(c: &Copy, from: &Path, first: &Seen) -> std::io::Result<()> {
    for f in first.files.keys() {
        if std::fs::symlink_metadata(from.join(f)).is_ok_and(|m| m.is_dir()) {
            std::fs::remove_file(c.to.join(f)).or_else(gone_ok)?;
        }
    }
    for d in first.dirs.iter().filter(|d| !d.as_os_str().is_empty()) {
        if std::fs::symlink_metadata(from.join(d)).is_ok_and(|m| m.is_file()) {
            std::fs::remove_dir_all(c.to.join(d)).or_else(gone_ok)?;
        }
    }
    Ok(())
}

fn gone_ok(e: std::io::Error) -> std::io::Result<()> {
    if e.kind() == std::io::ErrorKind::NotFound {
        Ok(())
    } else {
        Err(e)
    }
}

// ---------------------------------------------------------------- disk

fn root(st: &State) -> PathBuf {
    st.cfg.data_dir.join("backups")
}

/// `<data dir>/backups/<app>/<id>.orchbackup`
fn local_path(st: &State, app: &str, id: &str) -> PathBuf {
    root(st).join(app).join(format!("{id}.orchbackup"))
}

pub fn s3_key(app: &str, id: &str) -> String {
    format!("backups/{app}/{id}.orchbackup")
}

/// Bytes of the plain files in a folder app code can change: by folder handle, no link followed.
fn dir_bytes(dir: OwnedFd, depth: usize) -> u64 {
    use rustix::fs::{statat, AtFlags, FileType};
    let Ok(rd) = Dir::read_from(&dir) else {
        return 0;
    };
    let mut sum = 0u64;
    for e in rd.flatten() {
        let name = e.file_name();
        if name.to_bytes() == b"." || name.to_bytes() == b".." {
            continue;
        }
        let Ok(s) = statat(&dir, name, AtFlags::SYMLINK_NOFOLLOW) else {
            continue;
        };
        match FileType::from_raw_mode(s.st_mode) {
            FileType::RegularFile => sum = sum.saturating_add(s.st_size as u64),
            FileType::Directory if depth < 64 => {
                let f = OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC;
                if let Ok(d) = openat(&dir, name, f, Mode::empty()) {
                    sum = sum.saturating_add(dir_bytes(d, depth + 1));
                }
            }
            _ => {}
        }
    }
    sum
}

/// Refuses when writing `need` bytes below `p` would leave less free disk than the server keeps for itself.
fn room(st: &State, p: &Path, need: u64) -> Result<(), String> {
    room_above(p, need, st.cfg.backup_min_free_mb << 20)
}

fn room_above(p: &Path, need: u64, floor: u64) -> Result<(), String> {
    let v = rustix::fs::statvfs(p).map_err(|e| format!("free disk space cannot be read: {e}"))?;
    let free = v.f_bavail.saturating_mul(v.f_frsize);
    if free < need.saturating_add(floor) {
        return Err(format!(
            "not enough free disk: {} MB free, {} MB needed, and {} MB must stay free",
            free >> 20,
            need >> 20,
            floor >> 20
        ));
    }
    Ok(())
}

/// A work folder that goes away with the value.
struct Work(PathBuf);
impl Work {
    fn new(p: PathBuf) -> std::io::Result<Self> {
        std::fs::create_dir_all(&p)?;
        std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o700))?;
        Ok(Work(p))
    }
}
impl Drop for Work {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// Folders of ours beside the apps' data whose name starts with `prefix`: (app, path, rest of the name).
fn beside_data(st: &State, prefix: &str) -> Vec<(String, PathBuf, String)> {
    let apps = db::all_apps(&st.db.lock().unwrap()).unwrap_or_default();
    let mut out = Vec::new();
    for a in apps {
        let Ok(rd) = std::fs::read_dir(st.cfg.app_root(&a.name)) else {
            continue;
        };
        for e in rd.flatten() {
            let n = e.file_name().to_string_lossy().into_owned();
            if let Some(rest) = n.strip_prefix(prefix) {
                out.push((a.name.clone(), e.path(), rest.to_string()));
            }
        }
    }
    out
}

fn work_root(st: &State) -> PathBuf {
    root(st).join(".work")
}

/// Before the first backup of this run: what a stopped server left half done.
pub fn clean_start(st: &State) {
    let _ = std::fs::remove_dir_all(work_root(st));
    for (_, p, _) in beside_data(st, "restore-") {
        let _ = std::fs::remove_dir_all(p);
    }
}

fn pack(from: &Path, to: &Path, key: &appenv::Key, app: &str) -> std::io::Result<u64> {
    let part = to.with_extension("part");
    let r = (|| {
        let f = std::fs::File::create(&part)?;
        f.set_permissions(std::fs::Permissions::from_mode(0o600))?;
        let mut t = tar::Builder::new(Seal::new(f, key, app)?);
        t.follow_symlinks(false);
        t.append_dir_all("data", from)?;
        let f = t.into_inner()?.finish()?;
        f.sync_all()?;
        std::fs::rename(&part, to)?;
        f.metadata().map(|m| m.len())
    })();
    if r.is_err() {
        let _ = std::fs::remove_file(&part);
    }
    r
}

/// Unpacks a backup into `to` (a new folder of ours). Only plain files and folders; the whole file must open.
fn unpack(src: impl Read, to: &Path, key: &appenv::Key, app: &str) -> std::io::Result<()> {
    let mut o = Open::new(src, key, app)?;
    {
        let mut ar = tar::Archive::new(&mut o);
        for e in ar.entries()? {
            let mut e = e?;
            let p = e.path()?.into_owned();
            let plain = p.components().all(|c| matches!(c, Component::Normal(_)));
            let kind = e.header().entry_type();
            if !plain || !(kind.is_file() || kind.is_dir()) || !p.starts_with("data") {
                return Err(std::io::Error::other(
                    "the backup holds something that does not belong there",
                ));
            }
            let d = to.join(&p);
            if kind.is_dir() {
                std::fs::create_dir_all(&d)?;
            } else {
                if let Some(up) = d.parent() {
                    std::fs::create_dir_all(up)?;
                }
                e.unpack(&d)?;
                let m = std::fs::metadata(&d)?.permissions().mode();
                std::fs::set_permissions(&d, std::fs::Permissions::from_mode((m & 0o777) | 0o660))?;
            }
        }
    }
    // to the marked end: a cut file is refused even when the part before it was whole
    std::io::copy(&mut o, &mut std::io::sink())?;
    std::fs::create_dir_all(to.join("data"))?;
    share_dirs(&to.join("data"))
}

/// The app runs as another user of the server's group: folders are 2770, as `group_writable_dir` makes them.
fn share_dirs(p: &Path) -> std::io::Result<()> {
    std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o2770))?;
    for e in std::fs::read_dir(p)? {
        let e = e?;
        if e.file_type()?.is_dir() {
            share_dirs(&e.path())?;
        }
    }
    Ok(())
}

async fn blocking<T: Send + 'static>(
    f: impl FnOnce() -> std::io::Result<T> + Send + 'static,
) -> Result<T, String> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|e| e.to_string())?
        .map_err(|e| e.to_string())
}

// ---------------------------------------------------------------- backup

fn row_json(b: &BackupRow) -> Value {
    json!({"id": b.id, "app": b.app, "workspace": b.workspace, "created_at": b.created_at, "size": b.size,
        "on_server": b.local, "off_server": b.s3, "note": b.note})
}

pub fn list(st: &State, app: &str) -> ApiResult<Value> {
    let rows = db::backups(&st.db.lock().unwrap(), Some(app))?;
    Ok(json!({"name": app, "items": rows.iter().map(row_json).collect::<Vec<_>>()}))
}

/// Backs one app up now. Runs on its own task: a caller that goes away never leaves an app held still.
pub async fn run(st: &State, app: &str) -> ApiResult<Value> {
    let (s, a) = (st.clone(), app.to_string());
    tokio::spawn(async move {
        let _b = s.care.busy.lock().await;
        let row = db::get_app(&s.db.lock().unwrap(), &a)?
            .ok_or_else(|| ApiError::not_found("No such app."))?;
        let r = backup(&s, &a, &row.workspace).await;
        let err = r.as_ref().err().map(|e| util::tail(e, 300));
        db::backup_tried(&s.db.lock().unwrap(), &a, &util::now(), err.as_deref())?;
        match r {
            Ok(b) => {
                tracing::info!(app = %a, id = %b.id, bytes = b.size, off_server = b.s3, "app backed up");
                prune(&s, &a, &row.workspace);
                Ok(row_json(&b))
            }
            Err(e) => {
                tracing::error!(app = %a, "app backup failed: {}", util::tail(&e, 300));
                Err(ApiError::new(500, "backup_failed", format!("The backup failed: {e}")))
            }
        }
    })
    .await
    .map_err(ApiError::internal)?
}

async fn backup(st: &State, app: &str, workspace: &str) -> Result<BackupRow, String> {
    let k = key(st).map_err(|e| e.message)?;
    let from = st.cfg.app_data_dir(app);
    if !from.is_dir() {
        return Err("the app has no data folder yet".into());
    }
    let id = format!(
        "{}-{}",
        chrono::Utc::now().format("%Y%m%d-%H%M%S"),
        util::rand_id(4)
    );
    let to = local_path(st, app, &id);
    let home = to.parent().expect("has a parent").to_path_buf();
    let work = Work::new(work_root(st).join(&id)).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&home).map_err(|e| e.to_string())?;
    let _ = std::fs::set_permissions(root(st), std::fs::Permissions::from_mode(0o700));
    let f = from.clone();
    let bytes = blocking(move || Ok(dir_bytes(open_dir(&f)?, 0))).await?;
    // the copy and the sealed file, both on this disk for a moment
    room(st, &work.0, bytes.saturating_mul(2))?;

    let copy = work.0.join("data");
    let floor = st.cfg.backup_min_free_mb << 20;
    let (f, c) = (from.clone(), copy.clone());
    let (first, since) = blocking(move || first_copy(&f, &c, floor)).await?;
    let (at, seen) = {
        // no deploy, wake, stop, restart or delete of this app meanwhile (the same order as those take them)
        let nl = apps::name_lock(st, app);
        let _n = nl.lock().await;
        let wl = apps::wake_lock(st, app);
        let _w = wl.lock().await;
        let _g = st.app_lock.lock().await;
        // the same app still, not another one of its name
        let row = db::get_app(&st.db.lock().unwrap(), app).map_err(|e| e.to_string())?;
        if row.is_none_or(|r| r.workspace != workspace) {
            return Err("the app was deleted or moved meanwhile".into());
        }
        let held = st.runner.hold(app, true).await;
        let at = util::now();
        let r = match &held {
            Ok(_) => {
                let (f, c) = (from.clone(), copy.clone());
                blocking(move || second_copy(&f, &c, &first, since, floor)).await
            }
            Err(e) => Err(format!("the app could not be held still: {e}")),
        };
        // also after an error: a pause that timed out may still have come through
        if !matches!(held, Ok(false)) {
            let mut on = st.runner.hold(app, false).await;
            if on.is_err() && held.is_ok() {
                tokio::time::sleep(Duration::from_secs(1)).await;
                on = st.runner.hold(app, false).await;
            }
            if let (Err(e), Ok(_)) = (on, &held) {
                // better a fresh start than an app that hangs
                tracing::error!(app = %app, "the app could not go on after its backup, restarting it: {e}");
                let row = db::get_app(&st.db.lock().unwrap(), app);
                if let Ok(Some(row)) = row {
                    if let Err(e) = apps::start_existing(st, &row).await {
                        tracing::error!(app = %app, "not restarted: {}", e.message);
                    }
                }
            }
        }
        (at, r?)
    };
    let c = copy.clone();
    let bytes = blocking(move || Ok(dir_bytes(open_dir(&c)?, 0))).await?;
    room(st, &work.0, bytes)?;
    let (c, t, a) = (copy.clone(), to.clone(), app.to_string());
    let size = blocking(move || pack(&c, &t, &k, &a)).await?;
    drop(work);
    let mut b = BackupRow {
        id,
        app: app.into(),
        workspace: workspace.into(),
        created_at: at,
        size: size as i64,
        local: true,
        s3: false,
        note: if seen.skipped > 0 {
            format!("{} links or special files are not in it", seen.skipped)
        } else {
            String::new()
        },
    };
    db::put_backup(&st.db.lock().unwrap(), &b).map_err(|e| e.to_string())?;
    if st.s3.is_some() {
        upload(st, &mut b)
            .await
            .map_err(|e| format!("it is on this server only, the copy to S3 failed: {e}"))?;
    }
    Ok(b)
}

/// Sends a backup to S3 and notes it there only once the store shows it with its full size.
async fn upload(st: &State, b: &mut BackupRow) -> Result<(), String> {
    let Some(s3) = &st.s3 else { return Ok(()) };
    let k = s3_key(&b.app, &b.id);
    s3.put_file(
        &k,
        &local_path(st, &b.app, &b.id),
        "application/octet-stream",
    )
    .await
    .map_err(|e| e.to_string())?;
    match s3.head(&k).await {
        Ok(Some(n)) if n == b.size as u64 => {}
        Ok(_) => return Err("the store does not show the whole file".into()),
        Err(e) => return Err(e.to_string()),
    }
    b.s3 = true;
    db::put_backup(&st.db.lock().unwrap(), b).map_err(|e| e.to_string())
}

/// Keeps the newest backups of an app and removes the rest; of an app that is gone, those younger than 30 days.
fn prune(st: &State, app: &str, workspace: &str) {
    let c = st.db.lock().unwrap();
    let Ok(rows) = db::backups_of(&c, app, workspace) else {
        return;
    };
    let gone = db::get_app(&c, app).is_ok_and(|a| a.is_none_or(|a| a.workspace != workspace));
    let old = hours_ago(KEEP_GONE_DAYS * 24);
    for (i, mut b) in rows.into_iter().enumerate() {
        let file = local_path(st, &b.app, &b.id);
        if i >= KEEP || (gone && b.created_at < old) {
            if b.s3 && db::s3_queue_delete(&c, &s3_key(&b.app, &b.id), &util::now()).is_err() {
                continue;
            }
            let _ = std::fs::remove_file(file);
            let _ = db::delete_backup(&c, &b.id);
        } else if b.local && b.s3 && i >= KEEP_LOCAL && std::fs::remove_file(file).is_ok() {
            b.local = false;
            let _ = db::put_backup(&c, &b);
        }
    }
}

/// One look: uploads that failed go again, apps whose last backup is a day old get one, old backups go.
pub async fn tick(st: &State) {
    let all = db::backups(&st.db.lock().unwrap(), None).unwrap_or_default();
    if st.s3.as_ref().is_some_and(|s| !s.is_down()) {
        let _b = st.care.busy.lock().await;
        for mut b in all.iter().filter(|b| b.local && !b.s3).cloned() {
            match upload(st, &mut b).await {
                Ok(()) => {
                    let c = st.db.lock().unwrap();
                    let _ = db::backup_tried(&c, &b.app, &util::now(), None);
                }
                Err(e) => {
                    tracing::warn!(app = %b.app, id = %b.id, "backup not in S3 yet: {e}");
                    break;
                }
            }
        }
    }
    let on = db::ops_apps(&st.db.lock().unwrap(), "backup").unwrap_or_default();
    for app in on {
        let due = {
            let c = st.db.lock().unwrap();
            let o: AppOps = db::app_ops(&c, &app).unwrap_or_default();
            let Ok(Some(row)) = db::get_app(&c, &app) else {
                continue;
            };
            let last = db::backups_of(&c, &app, &row.workspace).unwrap_or_default();
            let (day, hour) = (hours_ago(EVERY_HOURS), hours_ago(RETRY_HOURS));
            last.first().is_none_or(|b| b.created_at <= day)
                && o.backup_tried.is_none_or(|t| t <= hour)
        };
        if due {
            let _ = run(st, &app).await;
        }
    }
    let week = hours_ago(KEEP_BEFORE_DAYS * 24)[..10].replace('-', "");
    for (_, p, rest) in beside_data(st, BEFORE) {
        if rest.get(..8).is_some_and(|d| d < week.as_str()) {
            apps::rm_tree(&p).await;
        }
    }
    let mut names: Vec<_> = all.into_iter().map(|b| (b.app, b.workspace)).collect();
    names.sort();
    names.dedup();
    for (n, w) in names {
        prune(st, &n, &w);
    }
}

// ---------------------------------------------------------------- restore

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Restore {
    /// a backup of the list
    pub id: Option<String>,
    /// or a backup file on this server (a new server after a loss: file and key copied there by hand)
    pub file: Option<PathBuf>,
    #[serde(default)]
    pub start: bool,
    /// the operator says so: a backup another workspace made under this app name
    #[serde(default)]
    pub other_workspace: bool,
}

/// Puts a backup in the place of the app's data. The data it replaces stays beside it for a week.
pub async fn restore(st: &State, app: &str, r: Restore) -> ApiResult<Value> {
    let (s, a) = (st.clone(), app.to_string());
    tokio::spawn(async move {
        let _b = s.care.busy.lock().await;
        restore_inner(&s, &a, r).await
    })
    .await
    .map_err(ApiError::internal)?
}

async fn restore_inner(st: &State, app: &str, r: Restore) -> ApiResult<Value> {
    let failed =
        |e: String| ApiError::new(500, "restore_failed", format!("Nothing was changed: {e}"));
    let there = |st: &State| -> ApiResult<db::AppRow> {
        db::get_app(&st.db.lock().unwrap(), app)?.ok_or_else(|| {
            ApiError::not_found("No such app. Deploy it first (same name), then restore its data.")
        })
    };
    let owner = there(st)?.workspace;
    let k = key(st)?;
    let work = Work::new(work_root(st).join(util::rand_id(12)))?;
    let file = match (&r.id, &r.file) {
        (None, Some(f)) => f.clone(),
        (Some(id), None) => {
            let b = db::backups(&st.db.lock().unwrap(), Some(app))?
                .into_iter()
                .find(|b| &b.id == id)
                .ok_or_else(|| ApiError::not_found("This app has no backup with that id."))?;
            if b.workspace != owner && !r.other_workspace {
                return Err(ApiError::conflict(format!(
                    "That backup is of another workspace's app ({}) which had this name. To give its data to {owner} anyway, add --other-workspace.",
                    b.workspace
                )));
            }
            let local = local_path(st, app, &b.id);
            if local.is_file() {
                local
            } else {
                let to = work.0.join("file");
                room(st, &work.0, b.size as u64).map_err(failed)?;
                fetch(st, &b, &to).await.map_err(failed)?;
                to
            }
        }
        _ => return Err(ApiError::invalid("Name one backup: its id, or a file.")),
    };
    // unpacked beside the data (same disk, so the switch is one rename)
    let home = st.cfg.app_root(app);
    let size = std::fs::metadata(&file)
        .map_err(|e| failed(format!("the backup file cannot be read: {e}")))?
        .len();
    std::fs::create_dir_all(&home)?;
    room(st, &home, size).map_err(failed)?;
    let fresh = Work::new(home.join(format!("restore-{}", util::rand_id(8))))?;
    let (to, a) = (fresh.0.clone(), app.to_string());
    blocking(move || {
        unpack(
            std::io::BufReader::new(std::fs::File::open(file)?),
            &to,
            &k,
            &a,
        )
    })
    .await
    .map_err(failed)?;

    let nl = apps::name_lock(st, app);
    let _n = nl.lock().await;
    let wl = apps::wake_lock(st, app);
    let _w = wl.lock().await;
    let _g = st.app_lock.lock().await;
    // deleted while it was unpacked: nothing to restore into
    let mut row = there(st)?;
    if row.workspace != owner {
        return Err(failed("the app went to another workspace meanwhile".into()));
    }
    apps::halt(st, app).await;
    row.status = "stopped".into();
    db::put_app(&st.db.lock().unwrap(), &row, &util::now())?;
    let (data, kept) = (
        st.cfg.app_data_dir(app),
        home.join(format!(
            "{BEFORE}{}-{}",
            chrono::Utc::now().format("%Y%m%d"),
            util::rand_id(4)
        )),
    );
    let had = data.exists();
    if had {
        std::fs::rename(&data, &kept).map_err(|e| {
            failed(format!(
                "the app is stopped, its data could not be moved: {e}"
            ))
        })?;
    }
    if let Err(e) = std::fs::rename(fresh.0.join("data"), &data) {
        if had {
            let _ = std::fs::rename(&kept, &data);
        }
        return Err(failed(format!(
            "the app is stopped, the backup could not be put in place: {e}"
        )));
    }
    tracing::info!(app = %app, "app data restored from a backup (admin)");
    let status = if r.start {
        // the data is back either way; a start that is not saved leaves the app stopped, as the row says
        apps::start_existing(st, &row).await.unwrap_or_else(|e| {
            tracing::error!(app = %app, "restored but not started: {}", e.message);
            "stopped"
        })
    } else {
        "stopped"
    };
    Ok(json!({"name": app, "status": status, "kept": had.then(|| kept.display().to_string())}))
}

async fn fetch(st: &State, b: &BackupRow, to: &Path) -> Result<(), String> {
    use tokio::io::AsyncWriteExt;
    let s3 = st
        .s3
        .as_ref()
        .filter(|_| b.s3)
        .ok_or("the backup file is not on this server any more")?;
    let mut r = s3
        .get(&s3_key(&b.app, &b.id), None)
        .await
        .map_err(|e| e.to_string())?;
    let mut f = tokio::fs::File::create(to)
        .await
        .map_err(|e| e.to_string())?;
    while let Some(c) = r.chunk().await.map_err(|e| e.to_string())? {
        f.write_all(&c).await.map_err(|e| e.to_string())?;
    }
    f.sync_all().await.map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    const K: appenv::Key = [7u8; 32];

    fn sealed(data: &[u8], app: &str) -> Vec<u8> {
        let mut s = Seal::new(Vec::new(), &K, app).unwrap();
        s.write_all(data).unwrap();
        s.finish().unwrap()
    }

    fn opened(b: &[u8], key: &appenv::Key, app: &str) -> std::io::Result<Vec<u8>> {
        let mut v = Vec::new();
        Open::new(b, key, app)?.read_to_end(&mut v)?;
        Ok(v)
    }

    #[test]
    fn sealed_file_opens_only_whole_with_its_key_and_app() {
        for n in [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 2 * CHUNK, 2 * CHUNK + 5] {
            let data: Vec<u8> = (0..n).map(|i| (i % 251) as u8).collect();
            assert_eq!(opened(&sealed(&data, "a"), &K, "a").unwrap(), data, "{n}");
        }
        let data = vec![9u8; 2 * CHUNK + 5];
        let s = sealed(&data, "a");
        assert!(
            !s.windows(64).any(|w| w == &data[..64]),
            "nothing in the clear"
        );
        assert!(opened(&s, &[8u8; 32], "a").is_err(), "another key");
        assert!(opened(&s, &K, "b").is_err(), "another app");
        // cut exactly between two pieces, cut inside one, bytes added, one bit changed
        assert!(opened(&s[..40 + CHUNK + TAG], &K, "a").is_err());
        assert!(opened(&s[..s.len() - 1], &K, "a").is_err());
        let mut long = s.clone();
        long.push(0);
        assert!(opened(&long, &K, "a").is_err());
        let mut bad = s;
        bad[100] ^= 1;
        assert!(opened(&bad, &K, "a").is_err());
        assert!(opened(b"short", &K, "a").is_err());
    }

    #[test]
    fn second_copy_takes_changes_and_never_follows_links() {
        let d = tempfile::tempdir().unwrap();
        let (from, to) = (d.path().join("from"), d.path().join("to"));
        std::fs::create_dir_all(from.join("sub")).unwrap();
        std::fs::create_dir_all(from.join("old")).unwrap();
        std::fs::write(d.path().join("secret"), "of the server").unwrap();
        for (f, t) in [
            ("same", "1"),
            ("changes", "1"),
            ("goes", "1"),
            ("old/x", "1"),
            ("kind", "1"),
        ] {
            std::fs::write(from.join(f), t).unwrap();
        }
        std::os::unix::fs::symlink(d.path().join("secret"), from.join("link")).unwrap();
        std::os::unix::fs::symlink(d.path(), from.join("sub/dirlink")).unwrap();
        let (first, since) = first_copy(&from, &to, 0).unwrap();
        std::fs::write(from.join("changes"), "2").unwrap();
        std::fs::write(from.join("sub/new"), "3").unwrap();
        std::fs::remove_file(from.join("goes")).unwrap();
        std::fs::remove_dir_all(from.join("old")).unwrap();
        std::fs::remove_file(from.join("kind")).unwrap();
        std::fs::create_dir(from.join("kind")).unwrap();
        std::fs::write(from.join("kind/y"), "4").unwrap();
        let seen = second_copy(&from, &to, &first, since, 0).unwrap();
        assert_eq!(seen.skipped, 2);
        let read = |p: &str| std::fs::read_to_string(to.join(p)).ok();
        assert_eq!(read("same").as_deref(), Some("1"));
        assert_eq!(read("changes").as_deref(), Some("2"));
        assert_eq!(read("sub/new").as_deref(), Some("3"));
        assert_eq!(read("kind/y").as_deref(), Some("4"));
        for p in ["goes", "old", "link", "sub/dirlink"] {
            assert!(std::fs::symlink_metadata(to.join(p)).is_err(), "{p}");
        }
    }

    #[test]
    fn a_file_that_cannot_be_read_fails_the_backup() {
        if crate::cli::is_root() {
            return; // root reads everything
        }
        let d = tempfile::tempdir().unwrap();
        let (from, to) = (d.path().join("from"), d.path().join("to"));
        std::fs::create_dir_all(&from).unwrap();
        std::fs::write(from.join("clo\u{1b}sed"), "x").unwrap();
        std::fs::set_permissions(
            from.join("clo\u{1b}sed"),
            std::fs::Permissions::from_mode(0o000),
        )
        .unwrap();
        let (first, since) = first_copy(&from, &to, 0).unwrap();
        assert!(
            first.files.is_empty(),
            "no stamp for a copy that did not work"
        );
        let e = second_copy(&from, &to, &first, since, 0)
            .err()
            .unwrap()
            .to_string();
        assert!(e.contains("clo\\u{1b}sed"), "{e}");
    }

    #[test]
    fn unpack_refuses_links_and_ways_out() {
        for (path, link) in [("../out", false), ("data/l", true), ("other/x", false)] {
            let mut t = tar::Builder::new(Seal::new(Vec::new(), &K, "a").unwrap());
            let mut h = tar::Header::new_gnu();
            // written by hand: the builder itself refuses `..`
            h.as_old_mut().name[..path.len()].copy_from_slice(path.as_bytes());
            h.set_size(0);
            h.set_mode(0o644);
            if link {
                h.set_entry_type(tar::EntryType::Symlink);
                h.set_link_name("/etc").unwrap();
            }
            h.set_cksum();
            t.append(&h, std::io::empty()).unwrap();
            let f = t.into_inner().unwrap().finish().unwrap();
            let d = tempfile::tempdir().unwrap();
            assert!(unpack(f.as_slice(), d.path(), &K, "a").is_err(), "{path}");
        }
    }
}
