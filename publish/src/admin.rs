//! Admin API and portal. Own listener (private network only); admin token required.
use crate::api::Q;
use crate::db::{self, Rights, Workspace};
use crate::err::{ApiError, ApiResult, Query};
use crate::{apps, files, sweep, util, web, State};
use axum::body::Bytes;
use axum::extract::{Path, State as St};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, patch, post};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{json, Value};

pub fn router(st: State) -> Router {
    Router::new()
        .route(
            "/",
            get(|| async { axum::response::Redirect::to("/admin") }),
        )
        .route("/admin", get(portal))
        .route("/admin/", get(portal))
        .route("/admin/style.css", get(css))
        .route("/admin/portal.js", get(js))
        .route("/admin/kit.js", get(kit_js))
        .route("/admin/look.js", get(look_js))
        .route("/admin/look.css", get(look_css))
        .route("/_/favicon.svg", get(web::favicon_svg))
        .route("/_/apple-touch-icon.png", get(web::touch_icon))
        .route("/admin/api/workspaces", get(ws_list).post(ws_create))
        .route(
            "/admin/api/workspaces/:id",
            patch(ws_patch).delete(ws_delete),
        )
        .route("/admin/api/workspaces/:id/token", post(ws_token))
        .route("/admin/api/workspaces/:id/removal", get(ws_removal))
        .route(
            "/admin/api/workspaces/:id/profile/approve",
            post(profile_approve),
        )
        .route(
            "/admin/api/workspaces/:id/profile/reject",
            post(profile_reject),
        )
        .route("/admin/api/version", get(version))
        .route("/admin/api/storage", get(storage))
        .route("/admin/api/files", get(files_list))
        .route("/admin/api/files/:id", delete(file_delete))
        .route("/admin/api/files/:id/preview", delete(file_preview_delete))
        .route("/admin/api/apps", get(apps_list))
        .route("/admin/api/apps/:name/restart", post(app_restart))
        .route("/admin/api/apps/:name/stop", post(app_stop))
        .route("/admin/api/apps/:name", delete(app_delete))
        .route("/admin/api/apps/:name/domain", delete(app_domain_delete))
        .route(
            "/admin/api/apps/:name/move",
            get(app_move_preview).post(app_move),
        )
        .route("/admin/api/apps/:name/ops", patch(app_ops))
        .route(
            "/admin/api/apps/:name/backups",
            get(app_backups).post(app_backup),
        )
        .route("/admin/api/apps/:name/restore", post(app_restore))
        .with_state(st)
}

fn page_headers(mut r: Response) -> Response {
    let h = r.headers_mut();
    h.insert("x-frame-options", "DENY".parse().unwrap());
    h.insert("referrer-policy", "no-referrer".parse().unwrap());
    h.insert(
        "content-security-policy",
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
            .parse()
            .unwrap(),
    );
    r
}

async fn portal(St(st): St<State>) -> Response {
    page_headers(
        (
            [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
            web::PORTAL_HTML.replace("__PUBLISH_URL__", &util::esc(&st.cfg.public_url)),
        )
            .into_response(),
    )
}
async fn css() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
        concat!(
            include_str!("../../workspace/src/orch_ui/static/tokens.css"),
            "\n",
            include_str!("../web/admin.css")
        ),
    )
}
async fn kit_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        include_str!("../web/admin-kit.js"),
    )
}
async fn look_js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        include_str!("../web/look-bundle.js"),
    )
}
async fn look_css() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
        include_str!("../web/look.css"),
    )
}
async fn js() -> impl IntoResponse {
    (
        [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
        web::PORTAL_JS,
    )
}

fn check(st: &State, h: &HeaderMap) -> ApiResult<()> {
    let t = h.get("x-orch-admin").and_then(|v| v.to_str().ok());
    match t {
        Some(t) if !st.cfg.admin_token.is_empty() && util::ct_eq(t, &st.cfg.admin_token) => Ok(()),
        t => {
            if t.is_some() {
                static REFUSED: std::sync::Mutex<util::Refusals> =
                    std::sync::Mutex::new(util::Refusals::new());
                util::refused_key(&REFUSED, "admin");
            }
            Err(ApiError::new(
                401,
                "unauthorized",
                "Missing or wrong admin token.",
            ))
        }
    }
}

/// The token is never on a command line (ORCH-5187, as the relay's since ORCH-2748: shell history, the process
/// list): `orch publish connect` and the onboarding scripts ask for it, or read it from standard input.
pub fn prompt(st: &State, w: &Workspace, token: &str) -> String {
    let (u, id) = (&st.cfg.public_url, &w.id);
    // The admin already typed a description: do not ask the agent to describe itself.
    let describe = if w.description_by == "admin" && !w.description.is_empty() {
        ""
    } else {
        "Then describe this workspace in one sentence and 2-4 tags:\n  orch publish profile --description \"...\" --tags a,b\n"
    };
    format!(
        "Connect this project to orch publish. Run in the project folder:\n  orch addon add publish --yes\n  orch publish connect {u} --workspace {id}\nWhen it asks for the token, paste: {token}\n(Without a terminal: pass this text to orch publish connect --paste through a separate standard-input stream, never a shell command or project file)\nIf orch is not installed yet, run this instead (it asks for the same token):\n  macOS/Linux: curl -fsSL {u}/onboarding.sh | sh -s -- --workspace {id}\n  Windows:     & ([scriptblock]::Create((irm {u}/onboarding.ps1))) -Workspace {id}\n{describe}"
    )
}

fn ws_json(w: &Workspace) -> Value {
    json!({"id": w.id, "name": w.name, "description": w.description, "tags": w.tags, "rights": w.rights,
        "description_by": w.description_by, "tags_by": w.tags_by, "pending": db::Pending::json(&w.pending),
        "icon": w.icon, "color": w.color, "look_by": w.look_by, "show_on_shared_pages": w.show_on_shared_pages})
}

/// The running version and, when the server's own look found one, the newer version with the line to run.
async fn version(St(st): St<State>, h: HeaderMap) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    Ok(Json(crate::update::info(
        &st.cfg.update_note,
        crate::cli::VERSION,
        crate::cli::commit(),
    )))
}

/// Big files in S3 (ORCH-4026): whether it is on, what is there, the delete queue and the last leftover check.
async fn storage(St(st): St<State>, h: HeaderMap) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    Ok(Json(crate::bigfiles::status(&st)))
}

async fn ws_list(St(st): St<State>, h: HeaderMap, Query(q): Query<Q>) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let (limit, after) = q.paging()?;
    let (rows, next) = db::list_workspaces(&st.db.lock().unwrap(), limit, after)?;
    let items: Vec<Value> = rows
        .iter()
        .map(|(w, f, a)| {
            let mut v = ws_json(w);
            v["files"] = json!(f);
            v["apps"] = json!(a);
            v
        })
        .collect();
    Ok(Json(json!({"items": items, "next": next})))
}

#[derive(Deserialize)]
struct NewWs {
    name: String,
    #[serde(default)]
    description: String,
    #[serde(default)]
    tags: Vec<String>,
    rights: Option<Rights>,
}

/// ORCH-4841: see `apps::apps_taken`.
fn apps_refused() -> ApiError {
    ApiError::conflict(
        "Only one workspace can have apps on this server, and another one has them. Turn Apps off here, or first turn Apps off there and delete its apps. Servers in container mode allow apps for every workspace.",
    )
}

fn clean_tags(t: Vec<String>) -> ApiResult<Vec<String>> {
    util::valid_tags(&t).map_err(ApiError::invalid)
}

fn clean_description(d: &str) -> ApiResult<String> {
    util::valid_description(d).map_err(ApiError::invalid)
}

async fn ws_create(St(st): St<State>, h: HeaderMap, body: Bytes) -> ApiResult<Response> {
    check(&st, &h)?;
    let raw: Value = serde_json::from_slice(&body).map_err(|e| ApiError::invalid(e.to_string()))?;
    let b: NewWs =
        serde_json::from_value(raw.clone()).map_err(|e| ApiError::invalid(e.to_string()))?;
    let lk = crate::look::parse(&raw)?;
    // 60 characters, not bytes: a name with umlauts or in another script is as long as it reads
    let len = b.name.trim().chars().count();
    if len == 0 || len > 60 {
        return Err(ApiError::invalid("The name must be 1-60 characters."));
    }
    let token = util::rand_token("orp_", 32);
    let id = format!("ws_{}", util::rand_id(10));
    // one lock from the check to the insert: two calls at once never both get the apps right
    let c = st.db.lock().unwrap();
    let taken = apps::apps_taken(&st, &c, &id)?;
    if taken && b.rights.as_ref().is_some_and(|r| r.apps) {
        return Err(apps_refused());
    }
    let w = Workspace {
        id,
        name: b.name.trim().into(),
        description: clean_description(&b.description)?,
        tags: clean_tags(b.tags)?,
        rights: b.rights.unwrap_or(Rights {
            files: true,
            apps: !taken,
            permanent: false,
            public: false,
            raw: false,
        }),
        token_hash: util::sha256_hex(&token),
        description_by: "admin".into(),
        tags_by: "admin".into(),
        pending: None,
        icon: lk.icon.flatten(),
        color: lk.color.flatten(),
        look_by: None,
        show_on_shared_pages: true,
        link_previews: true,
    };
    let w = Workspace {
        look_by: (w.icon.is_some() || w.color.is_some()).then(|| "admin".to_string()),
        ..w
    };
    db::insert_workspace(&c, &w, &util::now())?;
    drop(c);
    let p = prompt(&st, &w, &token);
    Ok((
        StatusCode::CREATED,
        Json(json!({"id": w.id, "token": token, "prompt": p})),
    )
        .into_response())
}

#[derive(Deserialize)]
struct PatchWs {
    name: Option<String>,
    description: Option<String>,
    tags: Option<Vec<String>>,
    rights: Option<Rights>,
}

/// The workspace's rights with those the body's `rights` names set to their new value.
fn named_rights(raw: &Value, now: &Rights) -> Rights {
    let named = |k: &str, old: bool| raw["rights"][k].as_bool().unwrap_or(old);
    // all four older rights and no `raw`: an admin page that does not know it, which takes it back (ORCH-5069)
    let older_set = ["files", "apps", "permanent", "public"]
        .iter()
        .all(|k| raw["rights"][k].is_boolean());
    Rights {
        files: named("files", now.files),
        apps: named("apps", now.apps),
        permanent: named("permanent", now.permanent),
        public: named("public", now.public),
        raw: named("raw", now.raw && !older_set),
    }
}

/// The JSON body of an admin call. Read by the handler after `check`, never by an extractor: a call without the
/// admin key is answered 401 whatever its body, and a wrong body gets a refusal in the API's own form.
fn body_json<T: serde::de::DeserializeOwned>(body: &Bytes, form: &str) -> ApiResult<T> {
    serde_json::from_slice(body).map_err(|_| ApiError::invalid(format!("Send {form}.")))
}

fn get_ws(st: &State, id: &str) -> ApiResult<Workspace> {
    db::get_workspace(&st.db.lock().unwrap(), id)?
        .ok_or_else(|| ApiError::not_found("No such workspace."))
}

async fn ws_patch(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let raw: Value = serde_json::from_slice(&body).map_err(|e| ApiError::invalid(e.to_string()))?;
    let b: PatchWs =
        serde_json::from_value(raw.clone()).map_err(|e| ApiError::invalid(e.to_string()))?;
    let lk = crate::look::parse(&raw)?;
    // Check and set under one transaction: a refused look stores nothing from this body.
    let mut c = st.db.lock().unwrap();
    let tx = c.transaction()?;
    let mut w =
        db::get_workspace(&tx, &id)?.ok_or_else(|| ApiError::not_found("No such workspace."))?;
    // a right the body does not name stays as it is: `{"rights": {"public": true}}` takes no other right away
    let b = PatchWs {
        rights: b.rights.map(|_| named_rights(&raw, &w.rights)),
        ..b
    };
    if lk.has_look() {
        crate::look::admin_allowed(&w.look_by)?;
    }
    if let Some(n) = b.name {
        let len = n.trim().chars().count();
        if len == 0 || len > 60 {
            return Err(ApiError::invalid("The name must be 1-60 characters."));
        }
        w.name = n.trim().into();
    }
    if let Some(d) = b.description {
        w.description = clean_description(&d)?;
        w.description_by = "admin".into();
    }
    if let Some(t) = b.tags {
        w.tags = clean_tags(t)?;
        w.tags_by = "admin".into();
    }
    if let Some(r) = b.rights {
        // only turning it on is refused: every other change of a workspace that has it still saves
        if r.apps && !w.rights.apps && apps::apps_taken(&st, &tx, &id)? {
            return Err(apps_refused());
        }
        w.rights = r;
    }
    db::update_workspace(&tx, &w)?;
    crate::look::apply(&tx, &id, &lk, "admin")?;
    tx.commit()?;
    let w = db::get_workspace(&c, &id)?.ok_or_else(|| ApiError::not_found("No such workspace."))?;
    Ok(Json(ws_json(&w)))
}

/// The `rev` of the proposal the owner looked at; approve/reject only act on exactly that one.
#[derive(Deserialize)]
struct Rev {
    rev: String,
}
const REV_FORM: &str = "{\"rev\": \"<rev of the change you looked at>\"}";

fn stale_or_none(st: &State, id: &str) -> ApiError {
    match db::get_workspace(&st.db.lock().unwrap(), id) {
        Ok(Some(w)) if w.pending.is_some() => {
            ApiError::new(409, "conflict", "This change was replaced, review again.")
        }
        _ => ApiError::not_found("There is no change to review."),
    }
}

/// Owner approves the workspace's proposed description/tags: they become live.
async fn profile_approve(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let b: Rev = body_json(&body, REV_FORM)?;
    if db::approve_pending(&st.db.lock().unwrap(), &id, &b.rev)? == 0 {
        return Err(stale_or_none(&st, &id));
    }
    Ok(Json(ws_json(&get_ws(&st, &id)?)))
}

/// Owner rejects it: the old values stay, the proposal is dropped.
async fn profile_reject(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> ApiResult<StatusCode> {
    check(&st, &h)?;
    let b: Rev = body_json(&body, REV_FORM)?;
    if db::reject_pending(&st.db.lock().unwrap(), &id, &b.rev)? == 0 {
        return Err(stale_or_none(&st, &id));
    }
    Ok(StatusCode::NO_CONTENT)
}

async fn ws_token(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let mut w = get_ws(&st, &id)?;
    let token = util::rand_token("orp_", 32);
    w.token_hash = util::sha256_hex(&token);
    let c = st.db.lock().unwrap();
    db::update_workspace(&c, &w)?;
    db::clear_pending(&c, &id)?;
    Ok(Json(
        json!({"token": token, "prompt": prompt(&st, &w, &token)}),
    ))
}

/// What deleting a workspace would remove. A separate GET route, so an older server answers 404 instead of deleting.
async fn ws_removal(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let c = st.db.lock().unwrap();
    let name = match db::get_workspace(&c, &id)? {
        Some(w) => w.name,
        // ORCH-4010: a delete that was cut off left files or apps: they can still be removed
        None if db::orphan_workspaces(&c)?.contains(&id) => {
            "already deleted, cleanup unfinished".into()
        }
        None => return Err(ApiError::not_found("No such workspace.")),
    };
    let files = db::file_ids_of(&c, &id)?.len();
    let apps = db::all_apps(&c)?
        .into_iter()
        .filter(|a| a.workspace == id)
        .count();
    Ok(Json(json!({"id": id, "name": name, "dry_run": true,
        "removes": {"files": files, "apps": apps}})))
}

/// Delete a workspace with its files and apps.
async fn ws_delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> ApiResult<StatusCode> {
    check(&st, &h)?;
    let exists = db::get_workspace(&st.db.lock().unwrap(), &id)?.is_some();
    if !exists {
        // ORCH-4010: a delete that was cut off left files or apps behind: this call finishes it
        let left = db::orphan_workspaces(&st.db.lock().unwrap())?;
        if !left.contains(&id) {
            return Err(ApiError::not_found("No such workspace."));
        }
    }
    // ORCH-4010: the work runs on its own task, so a client or proxy that gives up (a running deploy can hold
    // an app for minutes) does not stop it halfway; the answer still waits for it.
    let task = tokio::spawn(async move {
        if exists {
            // The workspace row goes first (ORCH-3794): its token stops at once, an upload still on its way is
            // not stored (files::upload inserts only for a workspace that exists), a deploy refuses at its
            // switch, and an app move (same lock) lands either before (its app is removed below) or after
            // (no workspace to move to).
            let _g = st.app_lock.lock().await;
            db::delete_workspace(&st.db.lock().unwrap(), &id)?;
        }
        sweep::purge_workspace(&st, &id, true).await
    });
    task.await.map_err(ApiError::internal)??;
    Ok(StatusCode::NO_CONTENT)
}

async fn files_list(St(st): St<State>, h: HeaderMap, Query(q): Query<Q>) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let (limit, after) = q.paging()?;
    let (rows, next) = db::list_files(&st.db.lock().unwrap(), None, limit, after)?;
    let kinds = db::preview_kinds(&st.db.lock().unwrap(), &rows)?;
    let items: Vec<Value> = rows
        .iter()
        .map(|f| {
            let mut v = json!({"id": f.id, "workspace": f.workspace, "size": f.size, "created_at": f.created_at, "expires_at": f.expires_at, "preview": kinds.get(&f.id)});
            if f.raw_name.is_some() {
                v["raw"] = json!(true);
            }
            v
        })
        .collect();
    Ok(Json(json!({"items": items, "next": next})))
}

async fn file_delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> ApiResult<StatusCode> {
    check(&st, &h)?;
    db::get_file(&st.db.lock().unwrap(), &id)?
        .ok_or_else(|| ApiError::not_found("No such file."))?;
    files::remove(&st, &id)?;
    Ok(StatusCode::NO_CONTENT)
}

/// Takes the unencrypted chat preview of any file away (abuse); the file and its link stay.
async fn file_preview_delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> ApiResult<StatusCode> {
    check(&st, &h)?;
    let c = st.db.lock().unwrap();
    db::get_file(&c, &id)?.ok_or_else(|| ApiError::not_found("No such file."))?;
    db::delete_preview(&c, &id)?;
    Ok(StatusCode::NO_CONTENT)
}

async fn apps_list(St(st): St<State>, h: HeaderMap, Query(q): Query<Q>) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let (limit, after) = q.paging()?;
    let (rows, next) = db::list_apps(&st.db.lock().unwrap(), None, limit, after)?;
    let items: Vec<Value> = rows
        .iter()
        .map(|a| {
            let mut v = apps::app_json(&st, a);
            v["workspace"] = json!(a.workspace);
            v
        })
        .collect();
    Ok(Json(json!({"items": items, "next": next})))
}

fn app_exists(st: &State, name: &str) -> ApiResult<()> {
    db::get_app(&st.db.lock().unwrap(), name)?
        .map(|_| ())
        .ok_or_else(|| ApiError::not_found("No such app."))
}

async fn app_restart(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    app_exists(&st, &n)?;
    apps::restart(&st, &n, None).await.map(Json)
}

async fn app_stop(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    app_exists(&st, &n)?;
    apps::stop(&st, &n, None).await.map(Json)
}

async fn app_delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
) -> ApiResult<StatusCode> {
    check(&st, &h)?;
    app_exists(&st, &n)?;
    let nl = apps::name_lock(&st, &n);
    let _n = nl.lock().await;
    let _g = st.app_lock.lock().await;
    apps::remove(&st, &n).await?;
    Ok(StatusCode::NO_CONTENT)
}

/// Takes an app's own domain away (ORCH-3268): the name stops answering, the app stays.
async fn app_domain_delete(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
) -> ApiResult<StatusCode> {
    check(&st, &h)?;
    app_exists(&st, &n)?;
    if crate::domains::admin_remove(&st, &n)? {
        Ok(StatusCode::NO_CONTENT)
    } else {
        Err(ApiError::not_found("This app has no own domain."))
    }
}

/// Memory, processor, stay awake and backups of one app (ORCH-5269).
async fn app_ops(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let b = serde_json::from_slice(&body).map_err(|e| ApiError::invalid(e.to_string()))?;
    crate::backup::change(&st, &n, b).await.map(Json)
}

/// The backups of an app name, also when the app is gone.
async fn app_backups(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    crate::backup::list(&st, &n).map(Json)
}

async fn app_backup(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    app_exists(&st, &n)?;
    crate::backup::run(&st, &n).await.map(Json)
}

async fn app_restore(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    // no app_exists here: restore says it with the next step (deploy it again first), ORCH-6741
    let b = serde_json::from_slice(&body).map_err(|e| ApiError::invalid(e.to_string()))?;
    crate::backup::restore(&st, &n, b).await.map(Json)
}

#[derive(Deserialize)]
struct MoveTo {
    to: String,
}

#[derive(Deserialize)]
struct MoveQ {
    to: Option<String>,
}

/// What moving an app to another workspace would do. A separate GET route, so an older server answers 404
/// instead of moving.
async fn app_move_preview(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
    Query(q): Query<MoveQ>,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let to = q.to.ok_or_else(|| {
        ApiError::invalid("Name the workspace to move the app to: ?to=<workspace id>.")
    })?;
    apps::move_to(&st, &n, &to, false).await.map(Json)
}

/// Move an app to another workspace: name, code, data and variables kept (ORCH-2844).
async fn app_move(
    St(st): St<State>,
    h: HeaderMap,
    Path(n): Path<String>,
    body: Bytes,
) -> ApiResult<Json<Value>> {
    check(&st, &h)?;
    let b: MoveTo = body_json(&body, "{\"to\": \"<workspace id>\"}")?;
    apps::move_to(&st, &n, &b.to, true).await.map(Json)
}
