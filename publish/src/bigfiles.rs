//! Big files in S3 (ORCH-4026). Uploads and deploys land on the publish disk as before; this background mover
//! copies big ones to the S3 store, writes a pointer and only then removes the local copy. Links stay the same:
//! a request finds the local copy first, else the pointer, and is answered from S3 (streamed through publish, or
//! for pictures, audio and video of public apps a short presigned redirect).
//!
//! Races: the mover's last step (owner row still there, local file unchanged, pointer written, local copy removed)
//! runs under the database lock; replace, delete, expiry, app removal and an app's new version change rows and
//! drop pointers under that same lock. An object whose owner went away meanwhile goes to the delete queue.
use crate::db::{self, AppRow, S3Object};
use crate::s3::{S3Error, Store, VIDEO_MIN_BYTES};
use crate::{util, State};
use axum::body::Body;
use axum::http::{header, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::Duration;

/// How often the mover looks for work when nothing nudges it.
const PASS_SECS: u64 = 60;
/// The leftover check runs this often.
const LEFTOVER_SECS: u64 = 24 * 3600;
/// Objects younger than this are never counted as leftovers (an upload may be on its way).
const LEFTOVER_GRACE_HOURS: i64 = 24;
/// Longest object name the mover writes; a longer path stays on the disk.
const MAX_KEY: usize = 900;
/// Presigned links live this long.
const REDIRECT_SECS: u64 = 60;
pub const UNAVAILABLE: &str = "This file is temporarily unavailable. Try again in a few minutes.";

/// What one pass did (tests read it).
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Pass {
    pub moved: usize,
    pub deleted: usize,
    pub kept: usize,
    pub failed: usize,
}

/// Size, inode and change time: a file that differs from its snapshot was replaced or changed.
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
struct Snap(u64, u64, i128);

fn snap(p: &Path) -> Option<Snap> {
    let m = std::fs::symlink_metadata(p).ok()?;
    if !m.file_type().is_file() {
        return None;
    }
    #[cfg(unix)]
    let ino = {
        use std::os::unix::fs::MetadataExt;
        m.ino()
    };
    #[cfg(not(unix))]
    let ino = 0;
    let t = m
        .modified()
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .map_or(0, |d| d.as_nanos() as i128);
    Some(Snap(m.len(), ino, t))
}

/// The content type of a file served from S3: the local table, plus audio and video (a file in S3 is often one).
pub fn media_type(p: &Path) -> &'static str {
    match p
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .as_deref()
    {
        Some("mp4" | "m4v") => "video/mp4",
        Some("webm") => "video/webm",
        Some("mov") => "video/quicktime",
        Some("ogv") => "video/ogg",
        Some("mp3") => "audio/mpeg",
        Some("m4a") => "audio/mp4",
        Some("ogg" | "oga") => "audio/ogg",
        Some("wav") => "audio/wav",
        Some("avif") => "image/avif",
        _ => crate::apps::content_type(p),
    }
}

pub fn is_video(p: &Path) -> bool {
    matches!(
        p.extension()
            .and_then(|e| e.to_str())
            .map(|e| e.to_ascii_lowercase())
            .as_deref(),
        Some("mp4" | "m4v" | "mov" | "webm" | "mkv" | "ogv" | "avi")
    )
}

/// Files publish rewrites or reads itself stay on the disk.
fn movable_app_file(rel: &str) -> bool {
    let lower = rel.to_ascii_lowercase();
    rel != "app.toml"
        && !lower.ends_with(".html")
        && !lower.ends_with(".htm")
        && !lower.ends_with(".md")
        && rel.split('/').all(|c| !c.is_empty() && !c.starts_with('.'))
}

/// Wakes the mover now (after an upload, a deploy or a delete).
pub fn nudge(st: &State) {
    if st.s3.is_some() {
        st.s3_nudge.notify_one();
    }
}

/// The mover: a pass now, then on every nudge or every minute; the leftover check once a day.
pub async fn run(st: State) {
    let mut last_check: Option<std::time::Instant> = None;
    loop {
        let p = pass(&st).await;
        if p.moved + p.deleted + p.failed > 0 {
            tracing::info!(
                moved = p.moved,
                deleted = p.deleted,
                failed = p.failed,
                "s3: big files pass"
            );
        }
        if last_check.is_none_or(|t| t.elapsed() >= Duration::from_secs(LEFTOVER_SECS)) {
            match leftover_check(&st).await {
                Ok(v) => {
                    last_check = Some(std::time::Instant::now());
                    if v["count"].as_u64().unwrap_or(0) > 0 {
                        tracing::warn!(
                            count = v["count"].as_u64(),
                            bytes = v["bytes"].as_u64(),
                            "s3 leftovers: objects publish no longer knows (not deleted)"
                        );
                    }
                }
                Err(e) => tracing::warn!("s3 leftover check: {e}"),
            }
        }
        let _ = tokio::time::timeout(Duration::from_secs(PASS_SECS), st.s3_nudge.notified()).await;
    }
}

fn store(st: &State) -> Option<&Store> {
    st.s3.as_ref()
}

/// One pass: queued deletes first, then big local files to S3. Stops early while the store is down.
pub async fn pass(st: &State) -> Pass {
    let mut out = Pass::default();
    let Some(s) = store(st) else { return out };
    if s.is_down() {
        return out;
    }
    // queued deletes
    loop {
        let keys = db::read_or_log(
            "s3: the queued deletes",
            db::s3_deletes(&st.db.lock().unwrap(), 100),
        )
        .unwrap_or_default();
        if keys.is_empty() {
            break;
        }
        let mut any = false;
        for k in keys {
            // a key written again meanwhile is a live object: only the queue entry goes
            let live = db::s3_is_pointer(&st.db.lock().unwrap(), &k);
            let Some(live) = db::read_or_log("s3: a pointer", live) else {
                out.failed += 1;
                return out;
            };
            if live {
                let _ = db::s3_delete_done(&st.db.lock().unwrap(), &k);
                continue;
            }
            match s.delete(&k).await {
                Ok(()) => {
                    // still queued when this is not saved: ended here, or this loop would never stop
                    let done = db::s3_delete_done(&st.db.lock().unwrap(), &k);
                    if db::read_or_log("s3: the queued deletes", done).is_none() {
                        out.failed += 1;
                        return out;
                    }
                    out.deleted += 1;
                    any = true;
                }
                Err(S3Error::Down(_)) => {
                    out.failed += 1;
                    return out;
                }
                Err(e) => {
                    // to the back of the queue, so one refused key never blocks the others
                    let gave_up = db::s3_delete_failed(&st.db.lock().unwrap(), &k, &util::now())
                        .unwrap_or(false);
                    tracing::warn!(key = %k, gave_up, "s3 delete refused: {e}");
                    out.failed += 1;
                }
            }
        }
        if !any {
            break;
        }
    }
    // the scan reads the disk and the database: off the async workers
    let scan = {
        let st = st.clone();
        tokio::task::spawn_blocking(move || candidates(&st))
            .await
            .unwrap_or_default()
    };
    for c in scan {
        match move_one(st, s, &c).await {
            Some(true) => out.moved += 1,
            Some(false) => out.kept += 1,
            None => {
                out.failed += 1;
                if s.is_down() {
                    break;
                }
            }
        }
    }
    out
}

/// A local file to move.
struct Candidate {
    kind: &'static str,
    owner: String,
    workspace: String,
    version: String,
    rel: String,
    path: PathBuf,
    key: String,
    ctype: &'static str,
}

fn candidates(st: &State) -> Vec<Candidate> {
    let Some(s) = store(st) else {
        return vec![];
    };
    let (files, apps, have) = {
        let c = st.db.lock().unwrap();
        let all = (|| {
            Ok((
                db::all_files(&c)?,
                db::all_apps(&c)?,
                db::s3_pointer_set(&c)?,
            ))
        })();
        match db::read_or_log("s3: the files to move", all) {
            Some(v) => v,
            None => return vec![],
        }
    };
    let has = |kind: &str, owner: &str, version: &str, path: &str| {
        have.contains(&(kind.into(), owner.into(), version.into(), path.into()))
    };
    let mut local = std::collections::HashMap::new();
    let now = util::now();
    let mut out = Vec::new();
    for f in files {
        if f.expires_at.as_deref().is_some_and(|e| e <= now.as_str()) {
            continue;
        }
        let p = st.cfg.blobs_dir().join(&f.id);
        let Some(sn) = snap(&p) else { continue };
        if has("file", &f.id, "", "") {
            drop_local_copy(st, "file", &f.id, "", "", &p);
            continue;
        }
        if sn.0 < s.cfg.threshold {
            continue;
        }
        out.push(Candidate {
            kind: "file",
            owner: f.id.clone(),
            workspace: f.workspace.clone(),
            version: String::new(),
            rel: String::new(),
            // the id of a plain file is its whole secret: not in object names, so not in any log (ORCH-5069)
            key: match f.raw_name {
                Some(_) => format!("{}/plain/{}", f.workspace, util::rand_id(24)),
                None => format!("{}/files/{}/{}", f.workspace, f.id, util::rand_id(8)),
            },
            path: p,
            ctype: "application/octet-stream",
        });
    }
    for a in apps.iter().filter(|a| a.stack == "static") {
        let version = a.code_dir.clone();
        let vkey = Path::new(&a.code_dir)
            .strip_prefix(st.cfg.app_root(&a.name))
            .ok()
            .map(|p| p.to_string_lossy().replace('\\', "/"))
            .unwrap_or_default();
        let threshold = s.cfg.app_threshold(&a.name);
        // what stays on the disk after this pass (files in S3 and files about to move are not counted)
        let (mut n, mut bytes) = (0u64, 0u64);
        for (rel, p, size) in walk(Path::new(&a.code_dir)) {
            if movable_app_file(&rel) && has("app", &a.name, &version, &rel) {
                drop_local_copy(st, "app", &a.name, &version, &rel, &p);
                continue;
            }
            let key = format!("{}/{}/{}/{}", a.workspace, a.name, vkey, rel);
            let moves = threshold
                .is_some_and(|t| size >= t || (is_video(&p) && size >= VIDEO_MIN_BYTES))
                && movable_app_file(&rel)
                && !vkey.is_empty()
                && key.len() <= MAX_KEY;
            if !moves {
                n += 1;
                bytes += size;
                continue;
            }
            out.push(Candidate {
                kind: "app",
                owner: a.name.clone(),
                workspace: a.workspace.clone(),
                version: version.clone(),
                ctype: media_type(&p),
                rel,
                path: p,
                key,
            });
        }
        local.insert(a.name.clone(), (n, bytes));
    }
    *st.s3_local.lock().unwrap() = local;
    out
}

/// Regular files below `root` as (path relative with `/`, full path, size); links and dot names skipped.
fn walk(root: &Path) -> Vec<(String, PathBuf, u64)> {
    let mut out = Vec::new();
    let mut stack = vec![(root.to_path_buf(), String::new())];
    while let Some((dir, rel)) = stack.pop() {
        let Ok(rd) = std::fs::read_dir(&dir) else {
            continue;
        };
        for e in rd.flatten() {
            let Ok(name) = e.file_name().into_string() else {
                continue;
            };
            if name.starts_with('.') {
                continue;
            }
            let Ok(t) = e.file_type() else { continue };
            let r = if rel.is_empty() {
                name.clone()
            } else {
                format!("{rel}/{name}")
            };
            if t.is_dir() {
                stack.push((e.path(), r));
            } else if t.is_file() {
                let size = e.metadata().map(|m| m.len()).unwrap_or(0);
                out.push((r, e.path(), size));
            }
        }
    }
    out
}

/// A crash between "pointer written" and "local copy removed" leaves both: the local copy goes (under the lock,
/// only while the pointer is still there).
fn drop_local_copy(st: &State, kind: &str, owner: &str, version: &str, rel: &str, p: &Path) {
    let c = st.db.lock().unwrap();
    if db::s3_get(&c, kind, owner, version, rel)
        .ok()
        .flatten()
        .is_some()
    {
        let _ = std::fs::remove_file(p);
    }
}

/// Copies one file to S3. Some(true) = moved, Some(false) = left as it is (changed or gone meanwhile), None = the
/// store failed.
async fn move_one(st: &State, s: &Store, c: &Candidate) -> Option<bool> {
    let before = snap(&c.path)?;
    let sha = match s.put_file(&c.key, &c.path, c.ctype).await {
        Ok(h) => h,
        Err(e) => {
            tracing::warn!(key = %c.key, "s3 upload: {e}");
            if !matches!(e, S3Error::Down(_)) {
                // a refused upload may have left a part of the object: queue it for deletion
                let _ = db::s3_queue_delete(&st.db.lock().unwrap(), &c.key, &util::now());
            }
            return None;
        }
    };
    match s.head(&c.key).await {
        Ok(Some(n)) if n == before.0 => {}
        other => {
            tracing::warn!(key = %c.key, "s3 upload not confirmed: {other:?}");
            let _ = db::s3_queue_delete(&st.db.lock().unwrap(), &c.key, &util::now());
            return None;
        }
    }
    let conn = st.db.lock().unwrap();
    let owner_ok = match c.kind {
        "file" => {
            matches!(db::get_file(&conn, &c.owner), Ok(Some(f)) if f.workspace == c.workspace)
        }
        _ => matches!(db::get_app(&conn, &c.owner),
            Ok(Some(a)) if a.code_dir == c.version && a.stack == "static"),
    };
    let unchanged = snap(&c.path) == Some(before);
    let free = db::s3_get(&conn, c.kind, &c.owner, &c.version, &c.rel)
        .ok()
        .flatten()
        .is_none();
    if !(owner_ok && unchanged && free) {
        let _ = db::s3_queue_delete(&conn, &c.key, &util::now());
        return Some(false);
    }
    let o = S3Object {
        key: c.key.clone(),
        kind: c.kind.into(),
        owner: c.owner.clone(),
        version: c.version.clone(),
        path: c.rel.clone(),
        size: before.0 as i64,
        sha256: sha,
        moved_at: util::now(),
    };
    if let Err(e) = db::s3_insert(&conn, &o) {
        tracing::warn!(key = %c.key, "s3 pointer: {e}");
        let _ = db::s3_queue_delete(&conn, &c.key, &util::now());
        return None;
    }
    if let Err(e) = std::fs::remove_file(&c.path) {
        // the pointer stays; the local copy is served first, so nothing breaks (a later pass tries again)
        tracing::warn!(key = %c.key, "local copy kept: {e}");
    }
    Some(true)
}

/// Lists the store below the prefix and counts objects publish has no pointer for (older than a day). Reports only.
pub async fn leftover_check(st: &State) -> Result<Value, S3Error> {
    let Some(s) = store(st) else {
        return Ok(json!({"count": 0, "bytes": 0}));
    };
    let cutoff = (chrono::Utc::now() - chrono::Duration::hours(LEFTOVER_GRACE_HOURS))
        .format("%Y-%m-%dT%H:%M:%S")
        .to_string();
    let mut token: Option<String> = None;
    let (mut count, mut bytes) = (0u64, 0u64);
    let mut sample = Vec::new();
    loop {
        let (items, next) = s.list(token.as_deref()).await?;
        // not read is not "none known": then nothing is counted as a leftover
        let known = {
            let c = st.db.lock().unwrap();
            db::s3_all_keys(&c).and_then(|mut k| {
                // app backups (ORCH-5269) have their own table
                for b in db::backups(&c, None)? {
                    k.insert(crate::backup::s3_key(&b.app, &b.id));
                }
                Ok(k)
            })
        }
        .map_err(|e| S3Error::Down(format!("the known files cannot be read: {e}")))?;
        for it in items {
            if known.contains(&it.key) || it.last_modified.as_str() > cutoff.as_str() {
                continue;
            }
            count += 1;
            bytes += it.size;
            if sample.len() < 20 {
                sample.push(it.key);
            }
        }
        match next {
            Some(t) => token = Some(t),
            None => break,
        }
    }
    let v = json!({"count": count, "bytes": bytes, "sample": sample, "checked_at": util::now()});
    *st.s3_leftovers.lock().unwrap() = Some(v.clone());
    Ok(v)
}

/// The admin's view: settings (never the secret), what is in S3, queued deletes, the last leftover check.
pub fn status(st: &State) -> Value {
    let Some(s) = store(st) else {
        return json!({"s3": false});
    };
    let (count, bytes, queued) = {
        let c = st.db.lock().unwrap();
        db::s3_totals(&c).unwrap_or((0, 0, 0))
    };
    json!({
        "s3": true,
        "endpoint": s.cfg.endpoint,
        "public_url": s.cfg.public_url,
        "bucket": s.cfg.bucket,
        "prefix": s.cfg.prefix,
        "threshold": s.cfg.threshold,
        "down": s.is_down(),
        "objects": count,
        "bytes": bytes,
        "queued_deletes": queued,
        "leftovers": st.s3_leftovers.lock().unwrap().clone(),
    })
}

// ---------------------------------------------------------------- serving

/// The answer while the store is down: 503 with Retry-After; JSON for the file page's fetch, plain text else.
pub fn unavailable(json_body: bool) -> Response {
    let mut r = if json_body {
        (
            StatusCode::SERVICE_UNAVAILABLE,
            axum::Json(json!({"error": "temporarily_unavailable", "message": UNAVAILABLE})),
        )
            .into_response()
    } else {
        (
            StatusCode::SERVICE_UNAVAILABLE,
            [(header::CONTENT_TYPE, "text/plain; charset=utf-8")],
            UNAVAILABLE,
        )
            .into_response()
    };
    let h = r.headers_mut();
    h.insert(header::RETRY_AFTER, HeaderValue::from_static("60"));
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    r
}

/// Media a browser loads with `<img>`, `<audio>` or `<video>` (no CORS): these may go by redirect.
fn redirectable(ctype: &str) -> bool {
    ctype.starts_with("image/") && ctype != "image/svg+xml"
        || ctype.starts_with("video/")
        || ctype.starts_with("audio/")
}

/// Answers a request for a file that lives in S3. `redirect`: the caller allows a presigned redirect (public apps,
/// and only for a load the browser does not check against CORS: the store sends no CORS headers).
pub async fn serve_object(
    st: &State,
    o: &S3Object,
    ctype: &'static str,
    range: Option<&str>,
    redirect: bool,
    json_errors: bool,
) -> Response {
    let Some(s) = store(st) else {
        return unavailable(json_errors);
    };
    if s.is_down() {
        return unavailable(json_errors);
    }
    if redirect && redirectable(ctype) {
        if let Some(u) = s.presign_get(&o.key, ctype, REDIRECT_SECS) {
            if let Ok(v) = HeaderValue::from_str(&u) {
                let mut r = StatusCode::FOUND.into_response();
                let h = r.headers_mut();
                h.insert(header::LOCATION, v);
                h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
                h.insert(
                    header::REFERRER_POLICY,
                    HeaderValue::from_static("no-referrer"),
                );
                return r;
            }
        }
    }
    let range = match crate::ranges::byte_range(range, o.size.max(0) as u64) {
        crate::ranges::ByteRange::Full => None,
        crate::ranges::ByteRange::Part(a, b) => Some(format!("bytes={a}-{b}")),
        crate::ranges::ByteRange::Unsatisfiable => {
            return crate::ranges::unsatisfiable(o.size.max(0) as u64)
        }
    };
    match s.get(&o.key, range.as_deref()).await {
        Ok(up) => {
            let status =
                StatusCode::from_u16(up.status().as_u16()).unwrap_or(StatusCode::BAD_GATEWAY);
            let pass = |n: &str| up.headers().get(n).cloned();
            let (len, crange) = (pass("content-length"), pass("content-range"));
            let mut r = Response::new(Body::from_stream(up.bytes_stream()));
            *r.status_mut() = status;
            let h = r.headers_mut();
            h.insert(header::CONTENT_TYPE, HeaderValue::from_static(ctype));
            h.insert(
                header::X_CONTENT_TYPE_OPTIONS,
                HeaderValue::from_static("nosniff"),
            );
            h.insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
            if let Some(v) = len {
                h.insert(header::CONTENT_LENGTH, v);
            }
            if let Some(v) = crange {
                h.insert(header::CONTENT_RANGE, v);
            }
            r
        }
        Err(S3Error::Down(_)) => unavailable(json_errors),
        Err(e) => {
            tracing::error!(key = %o.key, "s3 object not served: {e}");
            unavailable(json_errors)
        }
    }
}

/// The pointer of a shared file, if it lives in S3.
pub fn file_object(st: &State, id: &str) -> Option<S3Object> {
    st.s3.as_ref()?;
    db::s3_get(&st.db.lock().unwrap(), "file", id, "", "")
        .ok()
        .flatten()
}

/// The pointer of a static app's file (`rel` with `/`), if it lives in S3.
pub fn app_object(st: &State, app: &AppRow, rel: &str) -> Option<S3Object> {
    db::s3_get(&st.db.lock().unwrap(), "app", &app.name, &app.code_dir, rel)
        .ok()
        .flatten()
}

/// `stored` for the file list: "s3" or "local". None while the store is off (the field is left out).
pub fn file_stored(st: &State, id: &str) -> Option<&'static str> {
    st.s3.as_ref()?;
    Some(if file_object(st, id).is_some() {
        "s3"
    } else {
        "local"
    })
}

/// Per app: how many files and bytes are on the publish disk and in S3. None while the store is off.
pub fn app_storage(st: &State, a: &AppRow) -> Option<Value> {
    st.s3.as_ref()?;
    let objs = db::s3_of(&st.db.lock().unwrap(), "app", &a.name).unwrap_or_default();
    let live: Vec<&S3Object> = objs.iter().filter(|o| o.version == a.code_dir).collect();
    // counted by the mover's last pass (it runs at start and after every deploy), never per request
    let (local_files, local_bytes) = st
        .s3_local
        .lock()
        .unwrap()
        .get(&a.name)
        .copied()
        .unwrap_or((0, 0));
    Some(json!({
        "local_files": local_files,
        "local_bytes": local_bytes,
        "s3_files": live.len(),
        "s3_bytes": live.iter().map(|o| o.size).sum::<i64>(),
        "s3": st.s3.as_ref().and_then(|s| s.cfg.app_threshold(&a.name)).is_some(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_pages_and_the_manifest_local() {
        assert!(movable_app_file("media/intro.mp4"));
        assert!(!movable_app_file("app.toml"));
        assert!(!movable_app_file("index.html"));
        assert!(!movable_app_file("docs/README.md"));
        assert!(!movable_app_file(".git/x"));
    }

    #[test]
    fn knows_videos() {
        assert!(is_video(Path::new("a/B.MP4")));
        assert!(!is_video(Path::new("a/b.zip")));
    }

    #[test]
    fn redirects_only_media() {
        assert!(redirectable("video/mp4"));
        assert!(redirectable("image/png"));
        assert!(!redirectable("image/svg+xml"));
        assert!(!redirectable("application/wasm"));
    }
}
