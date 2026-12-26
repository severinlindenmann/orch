//! Workspace API (/v1/...): auth and thin handlers; the work is in files.rs and apps.rs.
use crate::db::{self, Workspace};
use crate::err::{ApiError, ApiResult, Query};
use crate::{apps, files, util, State};
use axum::body::{Body, Bytes};
use axum::extract::{Path, State as St};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize, Default)]
pub struct Q {
    pub days: Option<i64>,
    pub size: Option<i64>,
    pub permanent: Option<String>,
    pub new_token: Option<String>,
    pub reach: Option<String>,
    pub auth: Option<String>,
    pub limit: Option<usize>,
    pub after: Option<String>,
}

impl Q {
    pub fn is_permanent(&self) -> bool {
        matches!(self.permanent.as_deref(), Some("1") | Some("true"))
    }
    pub fn want_new_token(&self) -> bool {
        matches!(self.new_token.as_deref(), Some("1") | Some("true"))
    }
    /// (limit, cursor) for list endpoints: default 50, max 100
    pub fn paging(&self) -> ApiResult<(usize, Option<i64>)> {
        let limit = self.limit.unwrap_or(50).clamp(1, 100);
        let after = db::decode_cursor(self.after.as_deref())
            .map_err(|_| ApiError::invalid("The cursor in ?after= is not valid."))?;
        Ok((limit, after))
    }
}

pub fn auth(st: &State, h: &HeaderMap) -> ApiResult<Workspace> {
    let id = h.get("x-orch-workspace").and_then(|v| v.to_str().ok());
    let tok = h
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        // the word in front of the token in any case (RFC 9110 11.1)
        .and_then(|v| v.split_once(' '))
        .filter(|(word, _)| word.eq_ignore_ascii_case("bearer"))
        .map(|(_, tok)| tok);
    let (Some(id), Some(tok)) = (id, tok) else {
        return Err(ApiError::unauthorized());
    };
    let ws = db::get_workspace(&st.db.lock().unwrap(), id)?;
    let hash = util::sha256_hex(tok);
    match ws {
        Some(w) if util::ct_eq(&hash, &w.token_hash) => Ok(w),
        _ => {
            static REFUSED: std::sync::Mutex<util::Refusals> =
                std::sync::Mutex::new(util::Refusals::new());
            util::refused_key(&REFUSED, "workspace");
            Err(ApiError::unauthorized())
        }
    }
}

/// The life a share gets when the sender names none: the default, never past the longest one allowed
/// (a server set to a shorter longest life would else refuse every share that names no days).
fn default_days(st: &State) -> i64 {
    st.cfg.default_days.min(st.cfg.max_days)
}

fn who_json(st: &State, w: &Workspace) -> Value {
    json!({
        "id": w.id, "name": w.name, "description": w.description, "tags": w.tags, "rights": w.rights,
        "pending": db::Pending::json(&w.pending),
        "icon": w.icon, "color": w.color, "look_by": w.look_by, "show_on_shared_pages": w.show_on_shared_pages,
        "link_previews": w.link_previews,
        "max_file_mb": st.cfg.max_file_mb, "file_formats": files::FORMATS, "default_days": default_days(st), "max_days": st.cfg.max_days,
        "own_domains": crate::domains::guide(st),
        // plain download links (ORCH-5069): the right is `rights.raw`
        "raw_max_mb": st.cfg.raw_max_mb, "raw_max_hours": crate::rawfiles::MAX_HOURS,
    })
}

pub async fn whoami(St(st): St<State>, h: HeaderMap) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    Ok(Json(who_json(&st, &w)))
}

#[derive(Deserialize)]
pub struct MeBody {
    description: Option<String>,
    tags: Option<Vec<String>>,
}

/// PATCH /v1/me: a workspace proposes a new description and/or tags. Nothing changes until the owner approves
/// in the admin panel; one pending change per workspace, a new one replaces it.
pub async fn me_patch(
    St(st): St<State>,
    h: HeaderMap,
    body: Bytes,
) -> ApiResult<(StatusCode, Json<Value>)> {
    let w = auth(&st, &h)?;
    if let Ok(v) = serde_json::from_slice::<Value>(&body) {
        if crate::look::is_look_body(&v) {
            // Icon, colour and the shared-pages switch: applied at once, not pending (contracts/look.md).
            let p = crate::look::parse_me(&v)?;
            let mut c = st.db.lock().unwrap();
            let tx = c.transaction()?;
            crate::look::apply(&tx, &w.id, &p, "workspace")?;
            tx.commit()?;
            let fresh = db::get_workspace(&c, &w.id)?.ok_or_else(ApiError::unauthorized)?;
            return Ok((StatusCode::OK, Json(who_json(&st, &fresh))));
        }
    }
    let b: MeBody = serde_json::from_slice(&body).map_err(|_| {
        ApiError::invalid(
            "The body must be JSON like {\"description\": \"...\", \"tags\": [\"a\"]}.",
        )
    })?;
    if b.description.is_none() && b.tags.is_none() {
        return Err(ApiError::invalid("Send a description and/or tags."));
    }
    let desc = b
        .description
        .map(|d| util::valid_description(&d))
        .transpose()
        .map_err(ApiError::invalid)?;
    let tags = b
        .tags
        .map(|t| util::valid_tags(&t))
        .transpose()
        .map_err(ApiError::invalid)?;
    // A proposal identical to what is live is not a change: nothing to review (unless it should replace a pending one).
    if w.pending.is_none()
        && desc.as_deref().is_none_or(|d| d == w.description)
        && tags.as_deref().is_none_or(|t| t == w.tags.as_slice())
    {
        let mut out = who_json(&st, &w);
        out["status"] = "unchanged".into();
        return Ok((StatusCode::OK, Json(out)));
    }
    let c = st.db.lock().unwrap();
    // Guarded write: only while the token that authenticated this call is still current.
    if db::set_pending(
        &c,
        &w.id,
        &w.token_hash,
        desc.as_deref(),
        tags.as_deref(),
        &util::now(),
        &util::rand_id(12),
    )? == 0
    {
        return Err(ApiError::unauthorized());
    }
    let fresh = db::get_workspace(&c, &w.id)?.ok_or_else(ApiError::unauthorized)?;
    let mut out = who_json(&st, &fresh);
    out["status"] = "pending".into();
    Ok((StatusCode::ACCEPTED, Json(out)))
}

/// Largest app bundle.
pub const MAX_BUNDLE: usize = 100 * 1024 * 1024;

fn content_length(h: &HeaderMap) -> i64 {
    h.get(axum::http::header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<i64>().ok())
        .unwrap_or(0)
        .max(0)
}

/// A workspace's place among its own uploads, given back when dropped (also when the request is
/// cancelled while it waits for a server turn).
struct WsPlace {
    st: State,
    ws: String,
}

impl WsPlace {
    fn take(st: &State, ws: &str) -> ApiResult<Self> {
        let mut m = st.uploading.lock().unwrap();
        let n = m.entry(ws.to_string()).or_default();
        // files and app bundles together (ORCH-4008), `cfg.uploads_per_workspace` at a time
        if *n >= st.cfg.uploads_per_workspace.max(1) {
            return Err(ApiError::new(
                429,
                "rate_limited",
                "This workspace is already sending an upload. Try again when it is done.",
            ));
        }
        *n += 1;
        Ok(WsPlace {
            st: st.clone(),
            ws: ws.to_string(),
        })
    }
}

impl Drop for WsPlace {
    fn drop(&mut self) {
        let mut m = self.st.uploading.lock().unwrap();
        if let Some(n) = m.get_mut(&self.ws) {
            *n = n.saturating_sub(1);
            if *n == 0 {
                m.remove(&self.ws);
            }
        }
    }
}

/// One upload's turn to hold its body in memory (ORCH-4008): a place among the workspace's own uploads
/// (one more than `uploads_per_workspace` answers 429 at once) and one of the server's `uploads_at_once` turns (waited for at most
/// `upload_wait_ms`, then 503). Given back when dropped.
pub struct UploadTurn {
    _permit: tokio::sync::OwnedSemaphorePermit,
    _place: WsPlace,
}

/// Takes an upload turn; refuses at once (413) a body whose announced length is over `cap`.
pub async fn upload_turn(
    st: &State,
    ws: &str,
    h: &HeaderMap,
    cap: usize,
    too_big: &str,
) -> ApiResult<UploadTurn> {
    upload_turn_of(st, &st.uploads, ws, h, cap, too_big).await
}

/// `upload_turn` among the turns of `turns`: plain files have their own (`rawfiles`), they need no memory.
pub async fn upload_turn_of(
    st: &State,
    turns: &std::sync::Arc<tokio::sync::Semaphore>,
    ws: &str,
    h: &HeaderMap,
    cap: usize,
    too_big: &str,
) -> ApiResult<UploadTurn> {
    let announced = h
        .get(axum::http::header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok());
    if announced.is_some_and(|n| n > cap as u64) {
        return Err(ApiError::too_large(too_big));
    }
    let place = WsPlace::take(st, ws)?;
    let wait = std::time::Duration::from_millis(st.cfg.upload_wait_ms);
    let permit = tokio::time::timeout(wait, turns.clone().acquire_owned())
        .await
        .map_err(|_| ApiError::new(503, "busy", "Publish is busy. Try again in a moment."))?
        .map_err(ApiError::internal)?;
    Ok(UploadTurn {
        _permit: permit,
        _place: place,
    })
}

/// Reads a whole upload body while holding an `UploadTurn`: at most `cap` bytes (413), at most
/// `upload_secs` in all, `upload_idle_secs` without a byte, and past `upload_grace_secs` at least
/// `upload_min_kbps` on average, checked on the clock (408): a stalled or trickling upload gives its turn back.
pub async fn read_body(
    st: &State,
    _turn: &UploadTurn,
    body: Body,
    cap: usize,
    too_big: &str,
) -> ApiResult<Bytes> {
    let mut paced = Paced::new(st, body);
    let mut buf: Vec<u8> = Vec::new();
    while let Some(data) = paced.next().await? {
        if buf.len() + data.len() > cap {
            return Err(ApiError::too_large(too_big));
        }
        buf.extend_from_slice(&data);
    }
    Ok(Bytes::from(buf))
}

/// How long an upload may take once `got` bytes came in: `secs` for each 100 MB. So a bigger file gets as much more time
/// at the same pace, and only for bytes that arrived, never for a size the sender claims (ORCH-5204).
pub fn time_for(secs: u64, got: u64) -> std::time::Duration {
    let per = 100.0 * 1024.0 * 1024.0;
    std::time::Duration::from_secs_f64(secs as f64 * (got as f64 / per).max(1.0))
}

/// Writes a body to `path` as it comes in, at most `cap` bytes (413); gives the bytes written.
pub async fn receive(
    st: &State,
    body: Body,
    path: &std::path::Path,
    cap: u64,
    too_big: &str,
) -> ApiResult<u64> {
    use tokio::io::AsyncWriteExt;
    let mut paced = Paced::new(st, body);
    let mut f = tokio::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)
        .await?;
    let mut n = 0u64;
    while let Some(data) = paced.next().await? {
        n += data.len() as u64;
        if n > cap {
            return Err(ApiError::too_large(too_big));
        }
        f.write_all(&data).await?;
    }
    f.flush().await?;
    f.sync_all().await?;
    Ok(n)
}

/// An encrypted file, straight to the disk (ORCH-5204): a big one needs no memory here.
async fn receive_file(st: &State, body: Body, too_big: &str) -> ApiResult<files::Incoming> {
    let part = files::PartFile::new(st);
    let n = receive(
        st,
        body,
        part.path(),
        st.cfg.max_blob_bytes() as u64,
        too_big,
    )
    .await?;
    files::Incoming::new(part, n)
}

/// A request body read piece by piece under the clock of `read_body` (total, idle, slowest pace).
pub struct Paced {
    body: Body,
    started: std::time::Instant,
    /// for each 100 MB
    secs: u64,
    idle: std::time::Duration,
    grace: std::time::Duration,
    /// bytes per second; 0 = no floor
    min_bps: f64,
    got: usize,
}

impl Paced {
    pub fn new(st: &State, body: Body) -> Self {
        Paced {
            body,
            started: std::time::Instant::now(),
            secs: st.cfg.upload_secs,
            idle: std::time::Duration::from_secs(st.cfg.upload_idle_secs),
            grace: std::time::Duration::from_secs(st.cfg.upload_grace_secs),
            min_bps: st.cfg.upload_min_kbps.saturating_mul(1024) as f64,
            got: 0,
        }
    }

    /// The next bytes, None at the end; 408 when they come too late.
    pub async fn next(&mut self) -> ApiResult<Option<Bytes>> {
        use http_body_util::BodyExt;
        let slow = || {
            ApiError::new(
                408,
                "request_timeout",
                "The upload was too slow or took too long. Try again.",
            )
        };
        loop {
            let left = time_for(self.secs, self.got as u64).saturating_sub(self.started.elapsed());
            let mut wait = left.min(self.idle);
            if self.min_bps > 0.0 {
                // the next bytes must come before the average falls below the floor (not only checked when a
                // chunk arrives, so a stalled upload cannot keep its turn until the idle limit)
                let behind = self
                    .grace
                    .max(std::time::Duration::from_secs_f64(
                        self.got as f64 / self.min_bps,
                    ))
                    .saturating_sub(self.started.elapsed());
                wait = wait.min(behind);
            }
            let next = tokio::time::timeout(wait, self.body.frame())
                .await
                .map_err(|_| slow())?;
            let Some(frame) = next else { return Ok(None) };
            let frame = frame.map_err(|_| ApiError::invalid("The upload was interrupted."))?;
            let Ok(data) = frame.into_data() else {
                continue;
            };
            let age = self.started.elapsed();
            if self.min_bps > 0.0
                && age >= self.grace
                && ((self.got + data.len()) as f64) < self.min_bps * age.as_secs_f64()
            {
                return Err(slow());
            }
            self.got += data.len();
            return Ok(Some(data));
        }
    }
}

pub async fn files_post(
    St(st): St<State>,
    h: HeaderMap,
    Query(q): Query<Q>,
    body: Body,
) -> ApiResult<Response> {
    let w = auth(&st, &h)?;
    if !w.rights.files {
        return Err(ApiError::forbidden("This workspace may not upload files."));
    }
    let expires = expiry(&st, &w, &q, "files")?;
    // the quota before a single body byte (with the announced length), again under the insert lock
    let announced = content_length(&h);
    files::quota(&st, &st.db.lock().unwrap(), &w.id, "", announced)?;
    let too_big = format!("The file is larger than {} MB.", st.cfg.max_file_mb);
    let turn = upload_turn(&st, &w.id, &h, st.cfg.max_blob_bytes(), &too_big).await?;
    let blob = receive_file(&st, body, &too_big).await?;
    let size = q.size;
    let v = off_async(&st, move |st| {
        let _turn = turn; // until the file is stored: never more than `uploads_at_once` parts on the disk
        files::upload(st, &w, blob, expires, size)
    })
    .await?;
    Ok((StatusCode::CREATED, Json(v)).into_response())
}

/// File writes (up to max_file_mb) and their database steps on the blocking pool, never on the async threads that
/// answer every other call (ORCH-3816 H).
async fn off_async<T: Send + 'static>(
    st: &State,
    f: impl FnOnce(&State) -> ApiResult<T> + Send + 'static,
) -> ApiResult<T> {
    let st = st.clone();
    tokio::task::spawn_blocking(move || f(&st))
        .await
        .map_err(|e| ApiError::internal(format!("the file could not be saved: {e}")))?
}

/// Lifetime from `?days=` / `?permanent=1`, checked against the workspace rights.
pub fn expiry(st: &State, w: &Workspace, q: &Q, what: &str) -> ApiResult<Option<String>> {
    if q.is_permanent() {
        if !w.rights.permanent {
            return Err(ApiError::forbidden(format!(
                "This workspace may not make permanent {what}."
            )));
        }
        return Ok(None);
    }
    let days = q.days.unwrap_or_else(|| default_days(st));
    if days < 1 || days > st.cfg.max_days {
        return Err(ApiError::invalid(format!(
            "days must be between 1 and {}.",
            st.cfg.max_days
        )));
    }
    Ok(Some(util::in_days(days)))
}

pub async fn files_list(
    St(st): St<State>,
    h: HeaderMap,
    Query(q): Query<Q>,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    let (limit, after) = q.paging()?;
    let (rows, next) = db::list_files(&st.db.lock().unwrap(), Some(&w.id), limit, after)?;
    let kinds = db::preview_kinds(&st.db.lock().unwrap(), &rows)?;
    let items: Vec<Value> = rows
        .iter()
        .map(|f| {
            let mut v = json!({"id": f.id, "size": f.size, "created_at": f.created_at, "expires_at": f.expires_at});
            v["preview"] = json!(kinds.get(&f.id));
            // where the file is kept, only while big files go to S3 (ORCH-4026)
            if let Some(s) = crate::bigfiles::file_stored(&st, &f.id) {
                v["stored"] = json!(s);
            }
            crate::rawfiles::describe(&st, f, &mut v);
            v
        })
        .collect();
    Ok(Json(json!({"items": items, "next": next})))
}

pub async fn files_delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> ApiResult<StatusCode> {
    let w = auth(&st, &h)?;
    let f = db::get_file(&st.db.lock().unwrap(), &id)?;
    match f {
        Some(f) if f.workspace == w.id => {
            files::remove(&st, &id)?;
            Ok(StatusCode::NO_CONTENT)
        }
        _ => Err(ApiError::not_found("No such file.")),
    }
}

pub async fn files_patch(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    if !w.rights.files {
        return Err(ApiError::forbidden("This workspace may not upload files."));
    }
    let b: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
    let days = b
        .get("days")
        .and_then(Value::as_i64)
        .ok_or_else(|| ApiError::invalid("Send {\"days\": N}."))?;
    Ok(Json(files::extend(&st, &w, &id, days)?))
}

pub async fn files_put(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
    Query(q): Query<Q>,
    body: Body,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    if !w.rights.files {
        return Err(ApiError::forbidden("This workspace may not upload files."));
    }
    files::own_live(&st, &w, &id)?;
    files::quota(&st, &st.db.lock().unwrap(), &w.id, &id, content_length(&h))?;
    let too_big = format!("The file is larger than {} MB.", st.cfg.max_file_mb);
    let turn = upload_turn(&st, &w.id, &h, st.cfg.max_blob_bytes(), &too_big).await?;
    let blob = receive_file(&st, body, &too_big).await?;
    let size = q.size;
    let v = off_async(&st, move |st| {
        let _turn = turn; // until the file is stored: never more than `uploads_at_once` parts on the disk
        files::replace(st, &w, &id, blob, size)
    })
    .await?;
    Ok(Json(v))
}

pub async fn apps_put(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
    Query(q): Query<Q>,
    body: Body,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    if !w.rights.apps {
        return Err(ApiError::forbidden("This workspace may not publish apps."));
    }
    if !util::valid_app_name(&name) {
        return Err(ApiError::invalid(
            "The app name must be 2-40 characters: a-z, 0-9 and -, starting and ending with a letter or digit.",
        ));
    }
    let expires = expiry(&st, &w, &q, "apps")?;
    // ORCH-4008: the workspace's one deploy place, its app count and an upload turn come BEFORE the body
    // is read, so one workspace cannot hold many bundles in memory at once
    apps::app_quota(&st, &w, &name)?;
    let slot = apps::DeploySlot::take(&st, &w.id)?;
    let too_big = "The app bundle is larger than 100 MB.";
    let turn = upload_turn(&st, &w.id, &h, MAX_BUNDLE, too_big).await?;
    let bytes = read_body(&st, &turn, body, MAX_BUNDLE, too_big).await?;
    // the turn is for reading only: a long build must not hold up other uploads. The bundle stays in
    // memory through the deploy, at most one per workspace (its deploy place).
    drop(turn);
    apps::deploy(&st, slot, &w, &name, bytes, expires, q.want_new_token())
        .await
        .map(Json)
}

/// Change an app's settings without a new upload: who can reach it (`reach=public|private`), whether it needs
/// its private link (`auth=1|0`), a new private link (`new_token=1`) and how long it stays (`days=N` or
/// `permanent=1`). Settings left out stay as they are. The same rules as a deploy apply.
pub async fn apps_patch(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
    Query(q): Query<Q>,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    if !w.rights.apps {
        return Err(ApiError::forbidden("This workspace may not publish apps."));
    }
    own_app(&st, &w, &name)?;
    let reach = match q.reach.as_deref() {
        None => None,
        Some(r @ ("public" | "private")) => Some(r.to_string()),
        Some(_) => return Err(ApiError::invalid("reach must be public or private.")),
    };
    let needs_link = match q.auth.as_deref() {
        None => None,
        Some("1" | "true") => Some(true),
        Some("0" | "false") => Some(false),
        Some(_) => return Err(ApiError::invalid("auth must be 1 or 0.")),
    };
    let expires = if q.is_permanent() || q.days.is_some() {
        Some(expiry(&st, &w, &q, "apps")?)
    } else {
        None
    };
    apps::settings(
        &st,
        &w,
        &name,
        reach,
        needs_link,
        q.want_new_token(),
        expires,
    )
    .await
    .map(Json)
}

pub async fn apps_list(
    St(st): St<State>,
    h: HeaderMap,
    Query(q): Query<Q>,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    let (limit, after) = q.paging()?;
    let (rows, next) = db::list_apps(&st.db.lock().unwrap(), Some(&w.id), limit, after)?;
    let items: Vec<Value> = rows.iter().map(|a| apps::app_json(&st, a)).collect();
    Ok(Json(json!({"items": items, "next": next})))
}

fn own_app(st: &State, w: &Workspace, name: &str) -> ApiResult<()> {
    match db::get_app(&st.db.lock().unwrap(), name)? {
        Some(a) if a.workspace == w.id => Ok(()),
        _ => Err(ApiError::not_found("No such app.")),
    }
}

pub async fn apps_restart(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    // the same right as deploy and settings: a workspace whose app right was taken away does not run its apps
    if !w.rights.apps {
        return Err(ApiError::forbidden("This workspace may not publish apps."));
    }
    own_app(&st, &w, &name)?;
    apps::restart(&st, &name, Some(&w.id)).await.map(Json)
}

pub async fn apps_stop(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    // the same right as deploy and settings: a workspace whose app right was taken away does not run its apps
    if !w.rights.apps {
        return Err(ApiError::forbidden("This workspace may not publish apps."));
    }
    own_app(&st, &w, &name)?;
    apps::stop(&st, &name, Some(&w.id)).await.map(Json)
}

pub async fn apps_delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> ApiResult<StatusCode> {
    let w = auth(&st, &h)?;
    own_app(&st, &w, &name)?;
    // a running deploy of this app ends first: its files are not removed under it
    let nl = apps::name_lock(&st, &name);
    let _n = nl.lock().await;
    let _g = st.app_lock.lock().await;
    // again under the lock: the app may have moved to another workspace meanwhile (admin move)
    own_app(&st, &w, &name)?;
    apps::remove(&st, &name).await?;
    Ok(StatusCode::NO_CONTENT)
}

#[derive(serde::Deserialize)]
struct DomainBody {
    domain: String,
}

/// The workspace that owns the app (and may publish apps) sets or checks its own domain; removing needs no right.
fn domain_caller(st: &State, h: &HeaderMap) -> ApiResult<Workspace> {
    let w = auth(st, h)?;
    if !w.rights.apps {
        return Err(ApiError::forbidden("This workspace may not publish apps."));
    }
    Ok(w)
}

/// PUT /v1/apps/<name>/domain `{"domain": "travel.example.com"}`: the app's own domain (one per app; a new
/// one replaces the old). Its DNS is checked at once; the answer is the app with its `domain`.
pub async fn apps_domain_put(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    let w = domain_caller(&st, &h)?;
    own_app(&st, &w, &name)?;
    let b: DomainBody = serde_json::from_slice(&body)
        .map_err(|_| ApiError::invalid("Send {\"domain\": \"travel.example.com\"}."))?;
    crate::domains::set(&st, &w, &name, &b.domain)
        .await
        .map(Json)
}

/// POST /v1/apps/<name>/domain/check: look the domain's DNS up again.
pub async fn apps_domain_check(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> ApiResult<Json<Value>> {
    let w = domain_caller(&st, &h)?;
    crate::domains::recheck(&st, &w, &name).await.map(Json)
}

/// DELETE /v1/apps/<name>/domain: the name stops answering; the default link stays.
pub async fn apps_domain_delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> ApiResult<StatusCode> {
    // no apps right needed: serving ignores rights, so a workspace that lost the right must still be able to
    // take its own name down (`remove` checks that the app is its own)
    let w = auth(&st, &h)?;
    crate::domains::remove(&st, &w, &name)?;
    Ok(StatusCode::NO_CONTENT)
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct EnvBody {
    #[serde(default)]
    set: std::collections::BTreeMap<String, String>,
    #[serde(default)]
    unset: Vec<String>,
    #[serde(default)]
    replace: bool,
}

/// The app's own variables: names and when each was set, never values.
pub async fn apps_env_get(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    if !w.rights.apps {
        return Err(ApiError::forbidden("This workspace may not publish apps."));
    }
    own_app(&st, &w, &name)?;
    Ok(Json(apps::env_names(&st, &name)?))
}

/// Set and remove variables: `{"set": {"NAME": "value"}, "unset": ["NAME"], "replace": false}`. The
/// body is never logged or echoed; a running app restarts with the new values.
pub async fn apps_env_patch(
    St(st): St<State>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Body,
) -> ApiResult<Json<Value>> {
    let w = auth(&st, &h)?;
    if !w.rights.apps {
        return Err(ApiError::forbidden("This workspace may not publish apps."));
    }
    own_app(&st, &w, &name)?;
    // JSON may escape a byte as `\u0000` (6 bytes): room for the worst case, the real limits come after
    let bytes = axum::body::to_bytes(body, 8 * crate::appenv::MAX_TOTAL)
        .await
        .map_err(|_| ApiError::too_large("The variables are larger than 64 KB."))?;
    // serde's message could quote a piece of the body (a value): a fixed sentence instead
    let b: EnvBody = serde_json::from_slice(&bytes).map_err(|_| {
        ApiError::invalid("Send {\"set\": {\"NAME\": \"value\"}, \"unset\": [\"NAME\"]}.")
    })?;
    apps::env_change(&st, &w, &name, &b.set, &b.unset, b.replace)
        .await
        .map(Json)
}
