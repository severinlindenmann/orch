//! Files: the server only ever holds the encrypted blob (crypto.md, OPF2 and OPF1).
use crate::db::{self, FileRow, Workspace};
use crate::err::{ApiError, ApiResult};
use crate::{util, web, State};
use axum::extract::{Path, State as St};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use serde_json::{json, Value};

/// File page: no inline script or eval; previews use blob: URLs made by file.js (img, media, the PDF frame) and the
/// sandboxed /_/frame.html for HTML pages.
pub const CSP: &str = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data: blob: https:; media-src 'self' blob:; frame-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

/// The blob formats this server takes (crypto.md section 1), said in `whoami` as `file_formats`: OPF2 is in pieces
/// (ORCH-5321), OPF1 comes from older workspaces.
pub const FORMATS: [&str; 2] = ["OPF1", "OPF2"];

fn blob_path(st: &State, id: &str) -> std::path::PathBuf {
    st.cfg.blobs_dir().join(id)
}

/// The blob a replace takes the place of, kept under a second name until the row is saved (ORCH-5028).
struct OldBlob {
    at: std::path::PathBuf,
    kept: std::path::PathBuf,
}

impl OldBlob {
    /// None when there is no local blob (a big file that lives in S3).
    fn keep(st: &State, id: &str) -> std::io::Result<Option<OldBlob>> {
        let at = blob_path(st, id);
        let kept = blob_path(st, &format!("{id}.{}.old", util::rand_id(12)));
        // a second name leaves the old blob readable all the time; a disk without links gets a rename
        match std::fs::hard_link(&at, &kept).or_else(|_| std::fs::rename(&at, &kept)) {
            Ok(()) => Ok(Some(OldBlob { at, kept })),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(e) => Err(e),
        }
    }
    fn put_back(&self) {
        // both names may still be the same file: then the rename does nothing and the extra name goes here
        if let Err(e) = std::fs::rename(&self.kept, &self.at) {
            tracing::error!("the old content of a file could not be put back: {e}");
            return;
        }
        let _ = std::fs::remove_file(&self.kept);
    }
    fn drop_it(&self) {
        let _ = std::fs::remove_file(&self.kept);
    }
}

/// Ends the name of a file that is still coming in; what a stopped server left is removed at the next start.
const PART: &str = ".part";

/// The file an upload is written to while it comes in, never held in memory (ORCH-5204). Dropped before it was kept
/// (refused, too slow, the sender went away, a full disk): removed, so it never takes space nobody counts (ORCH-4802).
pub struct PartFile {
    path: std::path::PathBuf,
    kept: bool,
}

impl PartFile {
    pub fn new(st: &State) -> Self {
        PartFile {
            path: blob_path(st, &format!("{}{PART}", util::rand_id(16))),
            kept: false,
        }
    }
    pub fn path(&self) -> &std::path::Path {
        &self.path
    }
    /// The part becomes the stored file `id`.
    pub fn keep_as(&mut self, st: &State, id: &str) -> std::io::Result<()> {
        std::fs::rename(&self.path, blob_path(st, id))?;
        self.kept = true;
        Ok(())
    }
}

impl Drop for PartFile {
    fn drop(&mut self) {
        if !self.kept {
            let _ = std::fs::remove_file(&self.path);
        }
    }
}

/// Removes what uploads left that a stop of the server cut off. Runs before the server takes requests.
pub fn remove_parts(dir: &std::path::Path) {
    let Ok(rd) = std::fs::read_dir(dir) else {
        return;
    };
    for e in rd.flatten() {
        if e.file_name().to_string_lossy().ends_with(PART) {
            let _ = std::fs::remove_file(e.path());
        }
    }
}

/// An encrypted file that came in whole and waits on the disk for its row.
pub struct Incoming {
    part: PartFile,
    len: i64,
}

impl Incoming {
    /// Checks the first bytes of the part (`FORMATS`); a part that is no encrypted file is removed.
    pub fn new(part: PartFile, len: u64) -> ApiResult<Self> {
        use std::io::Read;
        let mut head = [0u8; 4];
        if len < 32
            || std::fs::File::open(&part.path)?
                .read_exact(&mut head)
                .is_err()
            || !(FORMATS.iter().any(|f| f.as_bytes() == head))
        {
            return Err(ApiError::invalid(
                "The body is not an encrypted orch file (it must start with OPF2 or OPF1 and be at least 32 bytes).",
            ));
        }
        Ok(Incoming {
            part,
            len: len as i64,
        })
    }
}

/// The workspace's file quota (ORCH-4008): one more file of `stored` bytes (in place of `except`, for a
/// replace) must stay within its count and byte limits. Checked before the body is read (cheap, with the
/// announced length) and again under the database lock with the stored row.
pub fn quota(
    st: &State,
    c: &rusqlite::Connection,
    ws: &str,
    except: &str,
    stored: i64,
) -> ApiResult<()> {
    let (n, bytes) = db::file_use(c, ws, except)?;
    // plain files on their way in hold their place already (ORCH-5069)
    let (rn, rbytes) = st
        .raw_reserved
        .lock()
        .unwrap()
        .get(ws)
        .copied()
        .unwrap_or_default();
    let (n, bytes) = (n + rn, bytes.saturating_add(rbytes));
    let max_files = st.cfg.workspace_max_files;
    if max_files > 0 && n + 1 > max_files {
        return Err(ApiError::new(
            507,
            "quota_exceeded",
            format!(
                "This workspace already has {n} files, the most it may keep. Delete some first."
            ),
        ));
    }
    let max_bytes = (st.cfg.workspace_max_mb as i64).saturating_mul(1024 * 1024);
    if max_bytes > 0 && bytes.saturating_add(stored) > max_bytes {
        return Err(ApiError::new(
            507,
            "quota_exceeded",
            format!(
                "This workspace's files would take more than {} MB. Delete some first.",
                st.cfg.workspace_max_mb
            ),
        ));
    }
    Ok(())
}

// Old clients omit the original size; invalid claims fall back to the stored blob length.
fn content_size(stored: i64, original_size: Option<i64>) -> i64 {
    original_size
        .filter(|&n| n >= 0 && n <= stored)
        .unwrap_or(stored)
}

/// Your own, unexpired file (others and missing -> 404, expired -> 410, never revived).
pub fn own_live(st: &State, w: &Workspace, id: &str) -> ApiResult<FileRow> {
    let f = db::get_file(&st.db.lock().unwrap(), id)?;
    match f {
        Some(f) if f.workspace == w.id => {
            if f.expires_at
                .as_deref()
                .is_some_and(|e| e <= util::now().as_str())
            {
                return Err(ApiError::gone("This link has expired."));
            }
            // ORCH-5069: its end is fixed, its content stays, and it has no chat preview
            if f.raw_name.is_some() {
                return Err(ApiError::conflict(
                    "A plain download link cannot be changed. Delete it and share the file again.",
                ));
            }
            Ok(f)
        }
        _ => Err(ApiError::not_found("No such file.")),
    }
}

/// PATCH: new expiry = now + days, never earlier than the current one; a permanent file stays permanent.
pub fn extend(st: &State, w: &Workspace, id: &str, days: i64) -> ApiResult<Value> {
    if days < 1 || days > st.cfg.max_days {
        return Err(ApiError::invalid(format!(
            "days must be between 1 and {}.",
            st.cfg.max_days
        )));
    }
    let f = own_live(st, w, id)?;
    let new = match f.expires_at {
        None => None,
        Some(cur) => {
            let n = util::in_days(days);
            Some(if n > cur { n } else { cur })
        }
    };
    if let Some(n) = &new {
        db::update_file_expiry(&st.db.lock().unwrap(), id, n)?;
    }
    Ok(json!({"id": id, "expires_at": new}))
}

/// PUT: swap the blob behind the same id and expiry (write a temp file, then rename).
pub fn replace(
    st: &State,
    w: &Workspace,
    id: &str,
    mut blob: Incoming,
    original_size: Option<i64>,
) -> ApiResult<Value> {
    let stored = blob.len;
    let size = content_size(stored, original_size);
    let f = own_live(st, w, id)?;
    quota(st, &st.db.lock().unwrap(), &w.id, id, stored)?;
    // the quota again, the swap and the new size under one lock: parallel uploads cannot all pass, and a
    // delete or sweep that removed the row meanwhile leaves no orphan blob. The big-files mover's last step holds
    // this lock too (ORCH-4026), so it never removes the new blob, and the old copy in S3 is dropped in the same step.
    {
        let c = st.db.lock().unwrap();
        // a delete or sweep may have removed the row meanwhile: do not leave an orphan blob
        if db::get_file(&c, id)?.is_none() {
            return Err(ApiError::not_found("No such file."));
        }
        quota(st, &c, &w.id, id, stored)?;
        // the row first, the swap last: a database step that fails leaves the old file as it was
        let tx = c.unchecked_transaction()?;
        db::update_file_size(&tx, id, size, stored)?;
        // a preview shows the old content: the sender's computer sends a new one
        db::delete_preview(&tx, id)?;
        db::s3_drop(&tx, "file", id, None)?;
        let old = OldBlob::keep(st, id)?;
        let saved = blob
            .part
            .keep_as(st, id)
            .map_err(ApiError::from)
            .and_then(|_| Ok(tx.commit()?));
        match (&saved, old) {
            (Ok(()), Some(o)) => o.drop_it(),
            (Err(_), Some(o)) => o.put_back(),
            // the old content is in S3 and its pointer is still there: no local blob may hide it
            (Err(_), None) => {
                let _ = std::fs::remove_file(blob_path(st, id));
            }
            (Ok(()), None) => {}
        }
        saved?;
    }
    crate::bigfiles::nudge(st);
    Ok(json!({
        "id": id,
        "url": format!("{}/f/{}", st.cfg.public_url, id),
        "size": size,
        "expires_at": f.expires_at,
    }))
}

pub fn upload(
    st: &State,
    w: &Workspace,
    mut blob: Incoming,
    expires_at: Option<String>,
    original_size: Option<i64>,
) -> ApiResult<Value> {
    let stored = blob.len;
    let size = content_size(stored, original_size);
    let id = format!("f_{}", util::rand_id(16));
    quota(st, &st.db.lock().unwrap(), &w.id, "", stored)?;
    let row = FileRow {
        id: id.clone(),
        workspace: w.id.clone(),
        size,
        created_at: util::now(),
        expires_at: expires_at.clone(),
        raw_name: None,
    };
    // checked again with the insert under one lock: parallel uploads of one workspace cannot all pass. The blob
    // gets its name before the row is saved: a saved row always has its blob.
    {
        let c = st.db.lock().unwrap();
        quota(st, &c, &w.id, "", stored)?;
        let tx = c.unchecked_transaction()?;
        if !db::insert_file(&tx, &row, stored)? {
            // the workspace was deleted while the file came in
            return Err(ApiError::unauthorized());
        }
        blob.part.keep_as(st, &id)?;
        if let Err(e) = tx.commit() {
            let _ = std::fs::remove_file(blob_path(st, &id));
            return Err(e.into());
        }
    }
    crate::bigfiles::nudge(st);
    Ok(json!({
        "id": id,
        "url": format!("{}/f/{}", st.cfg.public_url, id),
        "size": row.size,
        "expires_at": expires_at,
    }))
}

/// Deletes the row and the blob; a copy in S3 is queued for deletion in the same step. The row goes first
/// (ORCH-5028): when that is not saved, the file stays as it was and the caller hears it.
pub fn remove(st: &State, id: &str) -> ApiResult<()> {
    let deleted = (|| {
        let c = st.db.lock().unwrap();
        let tx = c.unchecked_transaction()?;
        db::delete_file(&tx, id)?;
        let queued = db::s3_drop(&tx, "file", id, None)?;
        tx.commit()?;
        Ok::<_, rusqlite::Error>(queued)
    })();
    let queued = deleted.map_err(|e| {
        ApiError::not_saved(
            e,
            "The file could not be deleted and is still there. Try again in a few minutes.",
        )
    })?;
    match std::fs::remove_file(blob_path(st, id)) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => {
            tracing::warn!(
                "a deleted file is still on the disk, the hourly sweep tries again: {e}"
            );
        }
        _ => {}
    }
    if queued > 0 {
        crate::bigfiles::nudge(st);
    }
    Ok(())
}

/// Removes what no row knows from the files folder (ORCH-5028): parts a crash left behind and blobs whose removal
/// failed. Only files older than a day, so an upload on its way is never touched.
pub fn remove_leftovers(st: &State) {
    let rd = match std::fs::read_dir(st.cfg.blobs_dir()) {
        Ok(rd) => rd,
        Err(e) => return tracing::error!("the files folder cannot be read: {e}"),
    };
    let day = std::time::Duration::from_secs(24 * 3600);
    let mut gone = 0;
    for e in rd.flatten() {
        let old = e.metadata().is_ok_and(|m| {
            m.is_file()
                && m.modified()
                    .is_ok_and(|t| t.elapsed().is_ok_and(|age| age > day))
        });
        let Ok(name) = e.file_name().into_string() else {
            continue;
        };
        // only names publish gives (`f_...`)
        if !old || !name.starts_with("f_") {
            continue;
        }
        // looked up and removed under one lock: a replace on its way keeps the old blob under a second name
        let c = st.db.lock().unwrap();
        let Some(row) = db::read_or_log("a file's row", db::get_file(&c, &name)) else {
            return;
        };
        if row.is_none() {
            match std::fs::remove_file(e.path()) {
                Ok(()) => gone += 1,
                Err(e) => tracing::warn!("a leftover file cannot be removed: {e}"),
            }
        }
    }
    if gone > 0 {
        tracing::info!("removed {gone} leftover files that belong to no upload");
    }
}

pub(crate) fn state_of(st: &State, id: &str) -> ApiResult<FileRow> {
    let c = st.db.lock().unwrap();
    let f = db::get_file(&c, id)?.ok_or_else(|| ApiError::not_found("No such file."))?;
    // ORCH-4010: the file of a deleted workspace is gone even before its blob is cleaned up
    // and a plain file has only its own address (`rawfiles`), never the page or the blob of an encrypted one
    if f.raw_name.is_some() || db::get_workspace(&c, &f.workspace)?.is_none() {
        return Err(ApiError::not_found("No such file."));
    }
    drop(c);
    if f.expires_at
        .as_deref()
        .is_some_and(|e| e <= util::now().as_str())
    {
        return Err(ApiError::gone("This link has expired."));
    }
    Ok(f)
}

/// GET /f/<id>: the small page; its JS fetches the blob and decrypts in the browser.
pub async fn page(St(st): St<State>, Path(id): Path<String>) -> Response {
    let status = match state_of(&st, &id) {
        Ok(_) => StatusCode::OK,
        Err(e) => e.status,
    };
    // the preview frame's own address, when the server has one (ORCH-4147): file.js loads HTML pages from there
    let frame = st.cfg.frame_url.clone().unwrap_or_default();
    let mut r = (
        status,
        [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
        // the chat tags last: nothing in them is looked at again
        web::FILE_HTML
            .replacen("__FRAME_URL__", &crate::util::esc(&frame), 1)
            .replacen("__CHAT_TAGS__", &crate::preview::meta_tags(&st, &id), 1),
    )
        .into_response();
    let csp = if frame.is_empty() {
        CSP.to_string()
    } else {
        CSP.replace(
            "frame-src 'self' blob:",
            &format!("frame-src 'self' blob: {frame}"),
        )
    };
    let h = r.headers_mut();
    h.insert("x-frame-options", HeaderValue::from_static("DENY"));
    h.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    // a frame address the header cannot carry falls back to the plain policy (closed: no frame from elsewhere)
    h.insert(
        "content-security-policy",
        HeaderValue::from_str(&csp).unwrap_or(HeaderValue::from_static(CSP)),
    );
    h.insert("cache-control", HeaderValue::from_static("no-store"));
    // A tab the preview frame opens (an outside link, window.open) gets no handle on this page, so it can never
    // send this tab to another site (ORCH-4145: the frame may open popups now).
    h.insert(
        "cross-origin-opener-policy",
        HeaderValue::from_static("same-origin"),
    );
    r
}

/// GET /f/<id>/blob: the whole blob, or one byte range of it (`Range`, 206; ORCH-4245) so downloads can resume.
pub async fn blob(
    St(st): St<State>,
    Path(id): Path<String>,
    headers: HeaderMap,
) -> ApiResult<Response> {
    let row = state_of(&st, &id)?;
    let range = crate::ranges::range_header(&headers);
    // the local copy first; a big file the mover put in S3 streams from there (same link)
    let file = match tokio::fs::File::open(blob_path(&st, &id)).await {
        Ok(f) => f,
        Err(_) => {
            let Some(o) = crate::bigfiles::file_object(&st, &id) else {
                return Err(ApiError::not_found("No such file."));
            };
            let mut r = crate::bigfiles::serve_object(
                &st,
                &o,
                "application/octet-stream",
                range.as_deref(),
                false,
                true,
            )
            .await;
            if r.status().is_success() || r.status() == StatusCode::RANGE_NOT_SATISFIABLE {
                r.headers_mut()
                    .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
                if let Some(v) = row.expires_at.and_then(|e| HeaderValue::from_str(&e).ok()) {
                    r.headers_mut().insert("x-orch-expires-at", v);
                }
                r.headers_mut().insert(
                    header::ACCESS_CONTROL_ALLOW_ORIGIN,
                    HeaderValue::from_static("*"),
                );
            }
            return Ok(r);
        }
    };
    let len = file.metadata().await.map(|m| m.len())?;
    let mut r =
        crate::ranges::file_response(file, len, range.as_deref(), "application/octet-stream").await;
    r.headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    // ORCH-4143: the relay web app shows a published file in its own page frame (an origin of its own) and fetches
    // the blob from there. The blob is the ciphertext anyone with the link can download; no credentials are allowed.
    r.headers_mut().insert(
        header::ACCESS_CONTROL_ALLOW_ORIGIN,
        HeaderValue::from_static("*"),
    );
    // the page shows "N days left"; absent = permanent
    if let Some(v) = row.expires_at.and_then(|e| HeaderValue::from_str(&e).ok()) {
        r.headers_mut().insert("x-orch-expires-at", v);
    }
    Ok(r)
}

/// GET /f/<id>/meta: the sharing workspace's name and look for the file page header, or `workspace: null` when the
/// workspace switched that off (contracts/look.md). 404 / 410 as for the blob. Never cached, no referrer.
pub async fn meta(St(st): St<State>, Path(id): Path<String>) -> ApiResult<Response> {
    let row = state_of(&st, &id)?;
    let w = db::get_workspace(&st.db.lock().unwrap(), &row.workspace)?;
    let body = match w {
        Some(w) if w.show_on_shared_pages => {
            json!({"workspace": {"name": w.name, "icon": w.icon, "color": w.color}})
        }
        _ => json!({"workspace": null}),
    };
    let mut r = axum::Json(body).into_response();
    let h = r.headers_mut();
    h.insert("cache-control", HeaderValue::from_static("no-store"));
    h.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    h.insert(
        "x-content-type-options",
        HeaderValue::from_static("nosniff"),
    );
    Ok(r)
}

#[cfg(test)]
mod tests {
    use super::PartFile;

    /// ORCH-4802: an upload that ends early leaves nothing on the disk; a kept one stays.
    #[test]
    fn a_dropped_part_is_removed_and_a_kept_one_stays() {
        let dir = tempfile::tempdir().unwrap();
        let mut cfg = crate::config::Config::new(dir.path().to_path_buf(), "t".into());
        cfg.apps_dir = dir.path().join("apps");
        let st = crate::new_state(cfg).unwrap();
        let gone = PartFile::new(&st);
        let at = gone.path().to_path_buf();
        std::fs::write(&at, b"half").unwrap();
        drop(gone);
        assert!(!at.exists());
        let mut kept = PartFile::new(&st);
        std::fs::write(kept.path(), b"whole").unwrap();
        kept.keep_as(&st, "f_x").unwrap();
        drop(kept);
        assert_eq!(
            std::fs::read(super::blob_path(&st, "f_x")).unwrap(),
            b"whole"
        );
    }
}
