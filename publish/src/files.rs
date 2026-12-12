//! Files: the server only ever holds the encrypted blob (crypto.md, OPF1).
use crate::db::{self, FileRow, Workspace};
use crate::err::{ApiError, ApiResult};
use crate::{util, web, State};
use axum::body::Bytes;
use axum::extract::{Path, State as St};
use axum::http::{header, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use serde_json::{json, Value};

/// File page: no inline script or eval; previews use blob: URLs made by file.js (img, media, the PDF frame) and the
/// sandboxed /_/frame.html for HTML pages.
pub const CSP: &str = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data: blob: https:; media-src blob:; frame-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

fn blob_path(st: &State, id: &str) -> std::path::PathBuf {
    st.cfg.blobs_dir().join(id)
}

fn check_blob(blob: &Bytes) -> ApiResult<()> {
    if blob.len() < 32 || &blob[0..4] != b"OPF1" {
        return Err(ApiError::invalid(
            "The body is not an encrypted orch file (it must start with OPF1 and be at least 32 bytes).",
        ));
    }
    Ok(())
}

// Old clients omit the original size; invalid claims fall back to the stored blob length.
fn content_size(blob: &Bytes, original_size: Option<i64>) -> i64 {
    original_size
        .filter(|&n| n >= 0 && n <= blob.len() as i64)
        .unwrap_or(blob.len() as i64)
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
    blob: Bytes,
    original_size: Option<i64>,
) -> ApiResult<Value> {
    check_blob(&blob)?;
    let size = content_size(&blob, original_size);
    let f = own_live(st, w, id)?;
    let tmp = blob_path(st, &format!("{id}.{}.tmp", util::rand_id(12)));
    std::fs::write(&tmp, &blob)?;
    // The switch runs under the database lock (ORCH-4026): the big-files mover's last step holds it too, so it
    // never removes the new blob, and the old copy in S3 is dropped in the same step.
    {
        let c = st.db.lock().unwrap();
        // a delete or sweep may have removed the row meanwhile: do not leave an orphan blob
        if db::get_file(&c, id)?.is_none() {
            let _ = std::fs::remove_file(&tmp);
            return Err(ApiError::not_found("No such file."));
        }
        if let Err(e) = std::fs::rename(&tmp, blob_path(st, id)) {
            let _ = std::fs::remove_file(&tmp);
            return Err(e.into());
        }
        db::update_file_size(&c, id, size)?;
        db::s3_drop(&c, "file", id, None)?;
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
    blob: Bytes,
    expires_at: Option<String>,
    original_size: Option<i64>,
) -> ApiResult<Value> {
    check_blob(&blob)?;
    let size = content_size(&blob, original_size);
    let id = format!("f_{}", util::rand_id(16));
    std::fs::write(blob_path(st, &id), &blob)?;
    let row = FileRow {
        id: id.clone(),
        workspace: w.id.clone(),
        size,
        created_at: util::now(),
        expires_at: expires_at.clone(),
    };
    match db::insert_file(&st.db.lock().unwrap(), &row) {
        Ok(true) => {}
        Ok(false) => {
            // the workspace was deleted while the file came in
            let _ = std::fs::remove_file(blob_path(st, &id));
            return Err(ApiError::unauthorized());
        }
        Err(e) => {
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

/// Deletes the row and the blob; a copy in S3 is queued for deletion in the same step.
pub fn remove(st: &State, id: &str) {
    let queued = {
        let c = st.db.lock().unwrap();
        let _ = db::delete_file(&c, id);
        db::s3_drop(&c, "file", id, None).unwrap_or(0)
    };
    let _ = std::fs::remove_file(blob_path(st, id));
    if queued > 0 {
        crate::bigfiles::nudge(st);
    }
}

fn state_of(st: &State, id: &str) -> ApiResult<FileRow> {
    let f = db::get_file(&st.db.lock().unwrap(), id)?
        .ok_or_else(|| ApiError::not_found("No such file."))?;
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
    let mut r = (
        status,
        [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
        web::FILE_HTML,
    )
        .into_response();
    let h = r.headers_mut();
    h.insert("x-frame-options", HeaderValue::from_static("DENY"));
    h.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    h.insert("content-security-policy", HeaderValue::from_static(CSP));
    h.insert("cache-control", HeaderValue::from_static("no-store"));
    r
}

/// GET /f/<id>/blob
pub async fn blob(St(st): St<State>, Path(id): Path<String>) -> ApiResult<Response> {
    let row = state_of(&st, &id)?;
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
                None,
                false,
                true,
            )
            .await;
            if r.status().is_success() {
                r.headers_mut()
                    .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
                if let Some(v) = row.expires_at.and_then(|e| HeaderValue::from_str(&e).ok()) {
                    r.headers_mut().insert("x-orch-expires-at", v);
                }
            }
            return Ok(r);
        }
    };
    let len = file.metadata().await.map(|m| m.len()).ok();
    let mut r = (
        [
            (header::CONTENT_TYPE, "application/octet-stream"),
            (header::CACHE_CONTROL, "no-store"),
            (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
        ],
        axum::body::Body::from_stream(tokio_util::io::ReaderStream::new(file)),
    )
        .into_response();
    if let Some(n) = len {
        r.headers_mut().insert(header::CONTENT_LENGTH, n.into());
    }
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
