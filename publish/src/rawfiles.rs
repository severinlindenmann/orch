//! Plain download links (ORCH-5069): one file, not encrypted, behind an address that ends in its name, so a program
//! that only knows an address (a print shop, curl) can fetch it. The server can read these files and whoever has the
//! address can download them, so they are kept apart from the encrypted files of `files.rs`:
//! - only a workspace the admin gave the right `raw` may make them, and taking the right away stops its links at once;
//! - 1 to 168 hours, never longer and never extended; the end is checked at every request;
//! - always a download under `/d/<id>/<name>`, never a page, and never reachable under `/f/`;
//! - the id is the whole secret of the link: it is long, never logged, and not part of the object name in S3.
//!
//! The body goes to the disk as it comes in, never into memory. Its place in the quota is taken before the first byte
//! and given back when the upload ends, however it ends.
use crate::db::{self, FileRow, Workspace};
use crate::err::{ApiError, ApiResult};
use crate::{api, files, util, web, State};
use axum::body::Body;
use axum::extract::{Path, Query, State as St};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde::Deserialize;
use serde_json::{json, Value};
use std::path::PathBuf;
use tokio::io::AsyncWriteExt;

pub const MAX_HOURS: i64 = 168;
const DEFAULT_HOURS: i64 = 24;
/// Plain files that may come in at the same time, over all workspaces.
pub const AT_ONCE: usize = 4;
/// Random characters of an id: more than 128 bits.
const ID_LEN: usize = 26;
/// Longest file name in bytes.
const MAX_NAME: usize = 200;
/// Ends the name of a file that is still coming in; what a stopped server left is removed at the next start.
const PART: &str = ".part";

#[derive(Deserialize)]
pub struct RawQ {
    name: String,
    hours: Option<i64>,
}

/// Bytes and files an upload has claimed but not stored yet, per workspace (`files::quota` counts them).
pub type Reserved = std::collections::HashMap<String, (i64, i64)>;

/// One upload's claim; given back when dropped. Lock order: the database first, then `raw_reserved`.
struct Claim {
    st: State,
    ws: String,
    bytes: i64,
}

impl Claim {
    fn take(st: &State, ws: &str, bytes: i64) -> ApiResult<Self> {
        let c = st.db.lock().unwrap();
        // checked and claimed under one lock: parallel uploads cannot all pass
        files::quota(st, &c, ws, "", bytes)?;
        let mut m = st.raw_reserved.lock().unwrap();
        let e = m.entry(ws.to_string()).or_default();
        e.0 += 1;
        e.1 += bytes;
        Ok(Claim {
            st: st.clone(),
            ws: ws.to_string(),
            bytes,
        })
    }
}

impl Drop for Claim {
    fn drop(&mut self) {
        let mut m = self.st.raw_reserved.lock().unwrap();
        if let Some(e) = m.get_mut(&self.ws) {
            e.0 -= 1;
            e.1 -= self.bytes;
            if e.0 <= 0 {
                m.remove(&self.ws);
            }
        }
    }
}

/// The file an upload is written to. Dropped before it was kept (refused, too slow, the sender went away): removed.
struct PartFile {
    path: PathBuf,
    kept: bool,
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

/// A file name that can stand in an address and in a header: no folders, no control or invisible characters.
fn clean_name(n: &str) -> ApiResult<String> {
    let bad = || {
        ApiError::invalid(
            "The file name must be 1-200 bytes of plain text, without a folder and without \\ or a leading dot.",
        )
    };
    let ok = !n.is_empty()
        && n.len() <= MAX_NAME
        && !n.starts_with('.')
        && n.trim() == n
        && !n.contains(['/', '\\'])
        && util::valid_line(n, MAX_NAME, "name").as_deref() == Ok(n);
    if ok {
        Ok(n.to_string())
    } else {
        Err(bad())
    }
}

/// Percent-encodes everything but the unreserved characters (RFC 3986 2.3; also valid in RFC 8187 values).
fn encode(s: &str) -> String {
    s.bytes()
        .map(|b| match b {
            b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => {
                (b as char).to_string()
            }
            _ => format!("%{b:02X}"),
        })
        .collect()
}

pub fn url(st: &State, id: &str, name: &str) -> String {
    format!("{}/d/{id}/{}", st.cfg.public_url, encode(name))
}

/// `attachment` with the name twice: plain ASCII for old programs, UTF-8 for the rest (RFC 6266).
fn disposition(name: &str) -> HeaderValue {
    let ascii: String = name
        .chars()
        .map(|c| match c {
            '"' | '\\' | '%' => '_',
            ' '..='~' => c,
            _ => '_',
        })
        .collect();
    HeaderValue::from_str(&format!(
        "attachment; filename=\"{ascii}\"; filename*=UTF-8''{}",
        encode(name)
    ))
    .unwrap_or(HeaderValue::from_static("attachment"))
}

fn right(w: &Workspace) -> ApiResult<()> {
    if w.rights.raw {
        return Ok(());
    }
    Err(ApiError::forbidden(
        "This workspace may not make plain download links. The publish admin can allow it.",
    ))
}

/// POST /v1/files/raw?name=book.pdf&hours=24: the body is the file as it is.
pub async fn post(
    St(st): St<State>,
    h: HeaderMap,
    Query(q): Query<RawQ>,
    body: Body,
) -> ApiResult<Response> {
    let w = api::auth(&st, &h)?;
    right(&w)?;
    let name = clean_name(&q.name)?;
    let hours = q.hours.unwrap_or(DEFAULT_HOURS);
    if !(1..=MAX_HOURS).contains(&hours) {
        return Err(ApiError::invalid(format!(
            "hours must be between 1 and {MAX_HOURS}."
        )));
    }
    let cap = st.cfg.raw_max_bytes();
    let too_big = format!("The file is larger than {} MB.", st.cfg.raw_max_mb);
    // the place in the quota is claimed before the body, so its size must be known before the body
    let size = h
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok())
        .ok_or_else(|| {
            ApiError::new(
                411,
                "length_required",
                "Send the size of the file (Content-Length).",
            )
        })?;
    if size == 0 {
        return Err(ApiError::invalid("The file is empty."));
    }
    let turn = api::upload_turn_of(&st, &st.raw_uploads, &w.id, &h, cap as usize, &too_big).await?;
    let claim = Claim::take(&st, &w.id, size as i64)?;
    // the id is all that protects the file
    let id = format!("f_{}", util::rand_id(ID_LEN));
    let mut part = PartFile {
        path: st
            .cfg
            .blobs_dir()
            .join(format!("{}{PART}", util::rand_id(16))),
        kept: false,
    };
    receive(&st, body, &part.path, size).await?;
    drop(turn);
    let row = FileRow {
        id,
        workspace: w.id.clone(),
        size: size as i64,
        created_at: util::now(),
        // from the end of the upload: a slow upload does not use the link's time up
        expires_at: Some(util::in_hours(hours)),
        raw_name: Some(name),
    };
    let st2 = st.clone();
    let row = tokio::task::spawn_blocking(move || {
        store(&st2, &row, &mut part, claim)?;
        Ok::<_, ApiError>(row)
    })
    .await
    .map_err(ApiError::internal)??;
    crate::bigfiles::nudge(&st);
    let v = json!({
        "id": row.id,
        "raw": true,
        "name": row.raw_name,
        "url": url(&st, &row.id, row.raw_name.as_deref().unwrap_or_default()),
        "size": row.size,
        "expires_at": row.expires_at,
    });
    Ok((StatusCode::CREATED, Json(v)).into_response())
}

/// Writes the body to `path` as it comes in; exactly `size` bytes or an error.
async fn receive(st: &State, body: Body, path: &std::path::Path, size: u64) -> ApiResult<()> {
    // a bigger file than the normal limit gets as much more time, at the same pace
    let normal = st.cfg.max_blob_bytes() as u64;
    let secs = st
        .cfg
        .upload_secs
        .saturating_mul(size.div_ceil(normal.max(1)).max(1));
    let mut paced = api::Paced::new(st, body, secs);
    let mut f = tokio::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)
        .await?;
    let mut n = 0u64;
    while let Some(data) = paced.next().await? {
        n += data.len() as u64;
        if n > size {
            return Err(ApiError::invalid("More came in than announced."));
        }
        f.write_all(&data).await?;
    }
    if n != size {
        return Err(ApiError::invalid("The upload was interrupted."));
    }
    f.flush().await?;
    f.sync_all().await?;
    Ok(())
}

/// The last step, under the database lock: the claim becomes a row and the part file the stored file, both or none.
fn store(st: &State, row: &FileRow, part: &mut PartFile, claim: Claim) -> ApiResult<()> {
    let c = st.db.lock().unwrap();
    // the row counts from here on; nobody else reads the quota while the database is locked
    drop(claim);
    // deleted, or the right taken away, while the file came in
    let w = db::get_workspace(&c, &row.workspace)?.ok_or_else(ApiError::unauthorized)?;
    right(&w)?;
    files::quota(st, &c, &row.workspace, "", row.size)?;
    if !db::insert_file(&c, row, row.size)? {
        return Err(ApiError::unauthorized());
    }
    // the row first: a server killed in between leaves a row that ends by itself and a part file the next start
    // removes, never a readable file nobody knows
    if let Err(e) = std::fs::rename(&part.path, st.cfg.blobs_dir().join(&row.id)) {
        db::delete_file(&c, &row.id)?;
        return Err(e.into());
    }
    part.kept = true;
    Ok(())
}

fn gone(status: u16) -> Response {
    if status == 410 {
        return web::notice(
            410,
            "clock",
            "This link has expired",
            "Ask the sender for a new one.",
            false,
        );
    }
    web::notice(
        404,
        "link",
        "This page isn\u{2019}t available",
        "Check the link or ask the sender for a new one.",
        false,
    )
}

/// The live plain file behind an address: status 404 or 410 when it must not be served.
fn live(st: &State, id: &str, name: &str) -> Result<FileRow, u16> {
    // a wrong address from outside never waits for the database
    if id.len() != ID_LEN + 2 || name.len() > MAX_NAME {
        return Err(404);
    }
    let c = st.db.lock().unwrap();
    let f = db::get_file(&c, id).ok().flatten().ok_or(404u16)?;
    if f.raw_name.as_deref() != Some(name) {
        return Err(404);
    }
    let allowed = db::get_workspace(&c, &f.workspace)
        .ok()
        .flatten()
        .is_some_and(|w| w.rights.raw);
    if !allowed {
        return Err(404);
    }
    match f.expires_at.as_deref() {
        Some(e) if e > util::now().as_str() => Ok(f),
        _ => Err(410),
    }
}

/// GET /d/<id>/<name>: the file, or one byte range of it, from the disk or streamed from S3 through publish.
pub async fn download(
    St(st): St<State>,
    Path((id, name)): Path<(String, String)>,
    headers: HeaderMap,
) -> Response {
    let row = match live(&st, &id, &name) {
        Ok(f) => f,
        Err(s) => return gone(s),
    };
    let range = crate::ranges::range_header(&headers);
    const TYPE: &str = "application/octet-stream";
    let mut r = match tokio::fs::File::open(st.cfg.blobs_dir().join(&row.id)).await {
        // an open file is read to its end, also when the mover or a stop removes it meanwhile
        Ok(f) => match f.metadata().await {
            Ok(m) => crate::ranges::file_response(f, m.len(), range.as_deref(), TYPE).await,
            Err(_) => return gone(404),
        },
        Err(_) => match crate::bigfiles::file_object(&st, &row.id) {
            Some(o) => {
                crate::bigfiles::serve_object(&st, &o, TYPE, range.as_deref(), false, false).await
            }
            None => return gone(404),
        },
    };
    let h = r.headers_mut();
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    h.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("no-referrer"),
    );
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(
        header::CONTENT_SECURITY_POLICY,
        HeaderValue::from_static("default-src 'none'; sandbox"),
    );
    h.insert("x-robots-tag", HeaderValue::from_static("noindex"));
    if r.status().is_success() {
        r.headers_mut()
            .insert(header::CONTENT_DISPOSITION, disposition(&name));
    }
    r
}

/// What a file list says about a plain link more than about an encrypted file.
pub fn describe(st: &State, f: &FileRow, v: &mut Value) {
    if let Some(n) = &f.raw_name {
        v["raw"] = json!(true);
        v["name"] = json!(n);
        v["url"] = json!(url(st, &f.id, n));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_that_cannot_stand_in_an_address_are_refused() {
        for ok in [
            "book.pdf",
            "Fotobuch Zürich 2026.pdf",
            "a%2Fb.pdf",
            "a\"b.pdf",
        ] {
            assert_eq!(clean_name(ok).unwrap(), ok);
        }
        let long = "a".repeat(201);
        for bad in [
            "",
            ".",
            "..",
            ".env",
            "a/b",
            "a\\b",
            "a\nb",
            "a\u{202e}fdp.exe",
            " a",
            "a ",
            &long,
        ] {
            assert!(clean_name(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn the_name_cannot_break_out_of_the_header() {
        assert_eq!(
            disposition("a\"; x=\"ü.pdf").to_str().unwrap(),
            "attachment; filename=\"a_; x=__.pdf\"; filename*=UTF-8''a%22%3B%20x%3D%22%C3%BC.pdf"
        );
    }
}
