//! Admin listener: portal + `/admin/api`. Reached over the private network only; admin token required.
use crate::api::parse_body;
use crate::error::*;
use crate::state::AppState;
use crate::store::{self, msg_from_row, msg_json, MSG_COLS};
use crate::util::*;
use crate::{auth, groups, shared};
use axum::body::Bytes;
use axum::extract::{DefaultBodyLimit, Path, Query, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{Html, IntoResponse};
use axum::routing::{delete, get, post, put};
use axum::{Json, Router};
use rusqlite::{params, params_from_iter, Connection};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};

const PORTAL: &str = include_str!("../web/portal.html");

/// ORCH-4843: the admin page runs only its own files and its one inline script (named by its hash, so a changed page
/// needs no edit here), and nothing may frame it.
fn portal_csp() -> &'static str {
    static CSP: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    CSP.get_or_init(|| {
        use base64::Engine;
        use sha2::Digest;
        let hashes: String = PORTAL
            .split("<script>")
            .skip(1)
            .filter_map(|p| p.split_once("</script>"))
            .map(|(js, _)| {
                let h = sha2::Sha256::digest(js.as_bytes());
                let h = base64::engine::general_purpose::STANDARD.encode(h);
                format!(" 'sha256-{h}'")
            })
            .collect();
        format!(
            "default-src 'none'; script-src 'self'{hashes}; style-src 'self'; img-src 'self' data: blob:; \
             connect-src 'self'; font-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
    })
}

/// On every answer of the admin listener: no framing, no type guessing, no address passed on.
async fn shut_in(mut r: axum::response::Response) -> axum::response::Response {
    use axum::http::HeaderValue;
    let h = r.headers_mut();
    h.insert(header::X_FRAME_OPTIONS, HeaderValue::from_static("DENY"));
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("no-referrer"),
    );
    r
}

pub fn router(app: AppState) -> Router {
    Router::new()
        .route("/health", get(|| async { crate::util::health_text() }))
        .route(
            "/",
            get(|| async { axum::response::Redirect::to("/admin") }),
        )
        .route(
            "/admin",
            get(|| async {
                (
                    [(header::CONTENT_SECURITY_POLICY, portal_csp())],
                    Html(PORTAL),
                )
            }),
        )
        .route(
            "/admin/style.css",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
                    concat!(
                        include_str!("../../workspace/src/orch_ui/static/tokens.css"),
                        "\n",
                        include_str!("../web/style.css")
                    ),
                )
            }),
        )
        // ORCH-3439: the master widgets (data-table, list-tools) for the list pages, never a copy; portal.html turns
        // the sheet on only on those pages.
        .route(
            "/admin/widgets.css",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
                    include_str!("../../workspace/src/orch_ui/static/widgets.css"),
                )
            }),
        )
        .route(
            "/admin/kit.js",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
                    include_str!("../web/kit.js"),
                )
            }),
        )
        .route(
            "/admin/look.js",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
                    include_str!("../web/look-bundle.js"),
                )
            }),
        )
        .route(
            "/admin/look.css",
            get(|| async {
                (
                    [(header::CONTENT_TYPE, "text/css; charset=utf-8")],
                    include_str!("../web/look.css"),
                )
            }),
        )
        .merge(crate::api::icon_routes())
        .merge(crate::subs::admin_router())
        .merge(crate::reach::admin_router())
        .merge(crate::problems::admin_router())
        .merge(crate::signin::admin_router())
        .merge(crate::mac::admin_router())
        .merge(crate::mcpshared::admin_router())
        .route("/admin/api/workspaces", get(list_ws).post(add_ws))
        .route(
            "/admin/api/workspaces/:id",
            axum::routing::patch(edit_ws).delete(del_ws),
        )
        .route("/admin/api/workspaces/:id/token", post(new_token))
        .route(
            "/admin/api/workspaces/:id/connect-code",
            post(crate::connect::admin_make),
        )
        .route("/admin/api/workspaces/:id/web-app", put(put_web_app))
        .route("/admin/api/browsers/:id/signout", post(signout_browser))
        .route("/admin/api/old-browser-links", get(old_links))
        .route("/admin/api/old-browser-links/stop", post(stop_old_links))
        .route("/admin/api/history", get(history))
        .route("/admin/api/workspaces/:id/removal", get(ws_removal))
        .route(
            "/admin/api/workspaces/:id/profile/approve",
            post(approve_profile),
        )
        .route(
            "/admin/api/workspaces/:id/profile/reject",
            post(reject_profile),
        )
        .route("/admin/api/cleanup", post(cleanup))
        .route("/admin/api/groups", get(list_groups).post(add_group))
        .route(
            "/admin/api/groups/:id",
            axum::routing::patch(edit_group).delete(del_group),
        )
        .route(
            "/admin/api/talk-limits",
            get(talk_limits).put(put_talk_limit),
        )
        .route("/admin/api/rules", get(get_rules).put(put_rules))
        .route("/admin/api/messages", get(messages))
        .route("/admin/api/messages/busiest", get(busiest))
        .route("/admin/api/allows", get(allows))
        .route("/admin/api/gateways", get(list_gateways))
        .route(
            "/admin/api/gateways/:name",
            put(put_gateway).delete(del_gateway),
        )
        .route(
            "/admin/api/gateways/:name/keys/:ws",
            put(put_gateway_key).delete(del_gateway_key),
        )
        .route("/admin/api/shared", get(get_shared))
        .route("/admin/api/shared/assign/:ws", put(assign))
        .route(
            "/admin/api/shared/:kind/:name",
            put(put_shared).delete(del_shared),
        )
        .route(
            "/admin/api/voice",
            get(get_voice).put(put_voice).delete(del_voice),
        )
        .route(
            "/admin/api/voice/service",
            get(get_voice_service)
                .put(put_voice_service)
                .delete(del_voice_service),
        )
        .route("/admin/api/webhooks", get(webhooks))
        .route("/admin/api/webhooks/:id", delete(del_webhook))
        .route("/admin/api/signing-keys", get(crate::signgate::admin_list))
        .route(
            "/admin/api/signing-keys/settings",
            put(crate::signgate::admin_settings),
        )
        .route(
            "/admin/api/signing-keys/:id/approve",
            post(crate::signgate::admin_approve),
        )
        .route(
            "/admin/api/signing-keys/:id/reject",
            post(crate::signgate::admin_reject),
        )
        .route(
            "/admin/api/signing-keys/:id/block",
            post(crate::signgate::admin_block),
        )
        .route("/admin/api/phones", get(list_phones).post(add_phone))
        .route("/admin/api/idle-limits", get(get_idle).put(put_idle))
        .route("/admin/api/version", get(get_version))
        .route(
            "/admin/api/relay-card",
            get(crate::relaycard::admin_show).put(crate::relaycard::admin_set_name),
        )
        .merge(crate::partners::admin_router())
        .route(
            "/admin/api/relay-keys/new",
            post(crate::relaycard::admin_new),
        )
        .route(
            "/admin/api/phones/:id",
            axum::routing::patch(edit_phone).delete(del_phone),
        )
        .fallback(|uri: axum::http::Uri| async move {
            if uri.path().starts_with("/admin/api/") {
                return not_found("No such route.").into_response();
            }
            (StatusCode::NOT_FOUND, Html(crate::api::not_available())).into_response()
        })
        .layer(DefaultBodyLimit::max(21 * 1024 * 1024))
        .layer(axum::middleware::map_response(shut_in))
        .with_state(app)
}

fn guard(app: &AppState, h: &HeaderMap) -> Res<()> {
    auth::admin(app, h)
}

fn parse_tags(v: &Value) -> Res<Vec<String>> {
    let Some(a) = v.as_array() else {
        return Err(invalid("`tags` must be a list."));
    };
    store::valid_tags(a).map_err(invalid)
}

fn parse_description(v: &Value) -> Res<String> {
    store::valid_description(v.as_str().unwrap_or("")).map_err(invalid)
}

/// The text the admin hands to a workspace. The token is never on a command line (ORCH-2748: shell history, the
/// process list): `orch relay connect` and the onboarding scripts ask for it, or read it from standard input. No
/// suggested command line holds the token either (no `printf '<token>' |`): it would land in shell history and in
/// an agent's command log; unattended tools must use a separate standard-input stream.
pub fn prompt(public: &str, ws: &str, token: &str, described: bool) -> String {
    // The admin already typed a description: do not ask the agent to describe itself.
    let describe = if described {
        ""
    } else {
        "\nThen describe this workspace in one sentence and 2-4 tags: orch relay profile --description \"...\" --tags a,b"
    };
    format!(
        "Connect this workspace to orch-relay. Run in the project folder:\n  orch addon add relay --yes\n  orch relay connect {public} --workspace {ws}\nWhen it asks for the token, paste: {token}\n(Without a terminal: pass this text to orch relay connect --paste through a separate standard-input stream, never a shell command or project file)\nIf orch is not installed yet (it asks for the same token):\n  macOS/Linux: curl -fsSL {public}/onboarding.sh | sh -s -- --workspace {ws}\n  Windows: & ([scriptblock]::Create((irm {public}/onboarding.ps1))) -Workspace {ws}{describe}"
    )
}

// ---------- workspaces ----------

async fn list_ws(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    let mut items: Vec<Value> = c
        .prepare(&format!(
            "SELECT {} FROM workspaces ORDER BY name",
            store::WS_CARD_COLS
        ))?
        .query_map([], store::ws_card)?
        .collect::<Result<_, _>>()?;
    for w in items.iter_mut() {
        let n: i64 = c.query_row(
            "SELECT COUNT(*) FROM messages WHERE to_addr=?1 AND acked_at IS NULL",
            [w["id"].as_str().unwrap()],
            |r| r.get(0),
        )?;
        w["unread"] = n.into();
        w["pending"] = store::pending(&c, w["id"].as_str().unwrap());
        crate::look::add_to(&c, w, true);
        w["group"] = groups::group_of(&c, w["id"].as_str().unwrap()).into();
        w["orch_version"] = c
            .query_row(
                "SELECT orch_version FROM workspaces WHERE id=?1",
                [w["id"].as_str().unwrap()],
                |r| r.get::<_, Option<String>>(0),
            )?
            .into();
        crate::idle::add_to(&c, w);
        // ORCH-3183: still sends the person's phones on the old path: its chats on the phones stay old until it updates
        w["phone_outdated"] = store::phone_outdated(&c, w["id"].as_str().unwrap()).into();
        crate::signin::add_dashboard(&c, w);
        w["web_app"] = crate::webapp::switch_json(&c, w["id"].as_str().unwrap());
        w["mac"] = crate::mac::switch_json(&c, w["id"].as_str().unwrap());
        w["web_app"]["url"] = web_app_url(&app).into();
        w["people_with_right"] = c
            .query_row(
                "SELECT COUNT(*) FROM person_rights WHERE workspace=?1",
                [w["id"].as_str().unwrap()],
                |r| r.get::<_, i64>(0),
            )?
            .into();
    }
    Ok(Json(json!({"items": items, "next": null})))
}

/// PUT /admin/api/workspaces/<id>/web-app `{on}` (ORCH-4140): people with a right on it may open it in the web app.
async fn put_web_app(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let Some(on) = v["on"].as_bool() else {
        return Err(invalid("`on` is true or false."));
    };
    let mut r = {
        let c = app.db.lock().unwrap();
        crate::webapp::set_switch(&c, &app.key, &id, on, "admin")?
    };
    r["url"] = web_app_url(&app).into();
    app.notify.notify_waiters();
    Ok(Json(r))
}

pub(crate) fn web_app_url(app: &AppState) -> String {
    format!("{}/app", app.cfg.public_url.trim_end_matches('/'))
}

/// POST /admin/api/browsers/<id>/signout: the browser is signed out of the web app at once.
async fn signout_browser(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    if !crate::webapp::admin_signout(&c, &app.key, &id)? {
        return Err(not_found("No such browser."));
    }
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// GET /admin/api/old-browser-links: `{count, ends}` of the old browser links (ORCH-1197 kind).
async fn old_links(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(
        json!({"count": crate::webapp::old_links_count(&c), "url": web_app_url(&app),
        "ends": fmt_time(crate::webapp::old_links_end(&c)), "ended": crate::webapp::old_links_ended(&c)}),
    ))
}

/// POST /admin/api/old-browser-links/stop: "Stop all old browser links now".
async fn stop_old_links(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    let n = crate::webapp::stop_old_links_now(&c, &app.key)?;
    Ok(Json(json!({"stopped": n})))
}

/// GET /admin/api/history: the relay's history lines (web app switch, each sign in and sign out, keys), newest first.
async fn history(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(crate::webapp::history_json(&c, 200)?))
}

async fn add_ws(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let name = store::valid_ws_name(v["name"].as_str().unwrap_or("")).map_err(invalid)?;
    let name = name.as_str();
    let tags = parse_tags(&v["tags"]).or_else(|_| {
        if v["tags"].is_null() {
            Ok(vec![])
        } else {
            Err(invalid("`tags` must be a list."))
        }
    })?;
    let desc = parse_description(&v["description"])?;
    let lk = crate::look::parse(&v)?;
    let token = rand_token("orn_", 32);
    let mut c = app.db.lock().unwrap();
    // ORCH-3386: never an id a partner's linked workspace has
    let id = loop {
        let id = rand_id("ws_", 10);
        let used: bool = c.query_row(
            "SELECT EXISTS(SELECT 1 FROM fed_links WHERE remote_ws=?1)",
            [&id],
            |r| r.get(0),
        )?;
        if !used {
            break id;
        }
    };
    // One transaction: a bad group (or a taken new group name) creates nothing.
    let tx = c.transaction()?;
    let grp = match (v.get("group"), v.get("new_group")) {
        (Some(g), None) if !g.is_null() => {
            let g = g.as_str().unwrap_or("");
            if !groups::exists(&tx, g) {
                return Err(invalid("No such group."));
            }
            Some(g.to_string())
        }
        (None, Some(n)) if !n.is_null() => Some(
            groups::create(&tx, &json!({"name": n}))?["id"]
                .as_str()
                .unwrap()
                .to_string(),
        ),
        (None, None) => None,
        _ => return Err(invalid("Send either `group` or `new_group`, not both.")),
    };
    tx.execute(
        "INSERT INTO workspaces(id,name,description,tags,token_hash,created_at,description_by,tags_by) VALUES(?1,?2,?3,?4,?5,?6,'admin','admin')",
        params![id, name, desc, serde_json::to_string(&tags).unwrap(), token_hash(&token), now()],
    )?;
    crate::look::apply_new(&tx, &id, &lk)?;
    let mut out = json!({"id": id, "token": token, "group": null});
    if let Some(g) = &grp {
        let affected = groups::join(&tx, &id, g)?;
        store::bump_and_hint(&tx, &app.key, &affected)?;
        out["group"] = g.clone().into();
        out["shared"] = groups::gives(&tx, g)?;
    }
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    out["prompt"] = prompt(&app.cfg.public_url, &id, &token, !desc.is_empty()).into();
    Ok((StatusCode::CREATED, Json(out)))
}

async fn edit_ws(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let mut guard_db = app.db.lock().unwrap();
    // One transaction: a refused look (409) or any other error stores nothing from this body.
    let c = guard_db.transaction()?;
    if !store::ws_exists(&c, &id) {
        return Err(not_found("No such workspace."));
    }
    // Look first: a refused or bad look stores nothing from this body.
    let lk = crate::look::parse(&v)?;
    if !lk.is_empty() {
        crate::look::admin_allowed(&c, &id)?;
    }
    let new_group = match v.get("group") {
        None => None,
        Some(g) => match g.as_str() {
            Some(g) if groups::exists(&c, g) => Some(g.to_string()),
            _ => return Err(invalid("No such group.")),
        },
    };
    crate::look::apply(&c, "workspaces", &id, &lk, "admin")?;
    if let Some(n) = v.get("name") {
        // ORCH-3731: the same check as a new name (length, one line, no control or direction characters)
        let n = store::valid_ws_name(n.as_str().unwrap_or("")).map_err(invalid)?;
        c.execute("UPDATE workspaces SET name=?2 WHERE id=?1", params![id, n])?;
    }
    if let Some(d) = v.get("description") {
        c.execute(
            "UPDATE workspaces SET description=?2, description_by='admin' WHERE id=?1",
            params![id, parse_description(d)?],
        )?;
    }
    if let Some(t) = v.get("tags") {
        let t = parse_tags(t)?;
        c.execute(
            "UPDATE workspaces SET tags=?2, tags_by='admin' WHERE id=?1",
            params![id, serde_json::to_string(&t).unwrap()],
        )?;
    }
    let mut rel = store::related(&c, &id);
    if let Some(g) = new_group {
        if groups::group_of(&c, &id).as_deref() != Some(g.as_str()) {
            rel.extend(groups::join(&c, &id, &g)?);
        }
    }
    store::bump_and_hint(&c, &app.key, &rel)?;
    c.commit()?;
    drop(guard_db);
    app.notify.notify_waiters();
    Ok(StatusCode::OK)
}

/// The `rev` of the proposal the owner looked at; approve/reject only act on exactly that one.
fn proposal_rev(body: &Bytes) -> Res<String> {
    let v = parse_body(body)?;
    v["rev"]
        .as_str()
        .map(String::from)
        .ok_or_else(|| invalid("Send the `rev` of the change you reviewed."))
}

fn stale_or_none(c: &Connection, id: &str) -> ApiError {
    if store::pending(c, id).is_null() {
        not_found("There is no change to review.")
    } else {
        conflict("This change was replaced, review again.")
    }
}

/// Owner approves the workspace's proposed description/tags: they become live and everyone gets a refresh-hint.
async fn approve_profile(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let rev = proposal_rev(&body)?;
    let c = app.db.lock().unwrap();
    let n = c.execute(
        "UPDATE workspaces SET
           description_by=CASE WHEN pending_description IS NULL THEN description_by ELSE 'workspace' END,
           tags_by=CASE WHEN pending_tags IS NULL THEN tags_by ELSE 'workspace' END,
           description=COALESCE(pending_description,description), tags=COALESCE(pending_tags,tags),
           pending_description=NULL, pending_tags=NULL, pending_at=NULL, pending_rev=NULL
         WHERE id=?1 AND pending_rev=?2",
        params![id, rev],
    )?;
    if n == 0 {
        return Err(stale_or_none(&c, &id));
    }
    let rel = store::related(&c, &id);
    store::bump_and_hint(&c, &app.key, &rel)?;
    let card = c.query_row(
        &format!("SELECT {} FROM workspaces WHERE id=?1", store::WS_CARD_COLS),
        [&id],
        store::ws_card,
    )?;
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(card))
}

/// Owner rejects it: the old values stay, the proposal is dropped.
async fn reject_profile(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    let rev = proposal_rev(&body)?;
    let c = app.db.lock().unwrap();
    let n = c.execute(
        "UPDATE workspaces SET pending_description=NULL, pending_tags=NULL, pending_at=NULL, pending_rev=NULL WHERE id=?1 AND pending_rev=?2",
        params![id, rev],
    )?;
    if n == 0 {
        return Err(stale_or_none(&c, &id));
    }
    Ok(StatusCode::NO_CONTENT)
}

async fn new_token(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let token = rand_token("orn_", 32);
    {
        let mut db = app.db.lock().unwrap();
        let tx = db.transaction()?;
        if !crate::connect::relink(&tx, &id, &token_hash(&token))? {
            return Err(not_found("No such workspace."));
        }
        tx.commit()?;
        crate::mcpcall::look_again(&app, &db);
    }
    let described: bool = app.db.lock().unwrap().query_row(
        "SELECT description_by='admin' AND description<>'' FROM workspaces WHERE id=?1",
        [&id],
        |r| r.get(0),
    )?;
    let p = prompt(&app.cfg.public_url, &id, &token, described);
    Ok(Json(json!({"token": token, "prompt": p})))
}

fn dry_run(q: &HashMap<String, String>) -> bool {
    matches!(
        q.get("dry_run").map(|s| s.as_str()),
        Some("1" | "true" | "yes")
    )
}

/// What deleting a workspace would remove (the admin page shows it before the person confirms). A separate GET
/// route, so an older server answers 404 instead of deleting.
async fn ws_removal(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let mut c = app.db.lock().unwrap();
    if !store::ws_exists(&c, &id) {
        return Err(not_found("No such workspace."));
    }
    let n = crate::wipe::preview(&mut c, crate::wipe::Scope::Workspace(&id))?;
    let name: String = c.query_row("SELECT name FROM workspaces WHERE id=?1", [&id], |r| {
        r.get(0)
    })?;
    Ok(Json(
        json!({"id": id, "name": name, "dry_run": true, "removes": n.json()}),
    ))
}

/// Delete a workspace with everything that belongs only to it (crate::wipe), in one transaction.
async fn del_ws(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    let mut c = app.db.lock().unwrap();
    if !store::ws_exists(&c, &id) {
        return Err(not_found("No such workspace."));
    }
    let rel: Vec<String> = store::related(&c, &id)
        .into_iter()
        .filter(|w| w != &id)
        .collect();
    let tx = c.transaction()?;
    for sql in [
        "DELETE FROM workspaces WHERE id=?1",
        "DELETE FROM rules WHERE from_id=?1 OR to_id=?1",
        "DELETE FROM assign WHERE ws=?1",
        "DELETE FROM ws_group WHERE ws=?1",
        "DELETE FROM talk_limits WHERE a=?1 OR b=?1",
        "DELETE FROM connect_codes WHERE workspace=?1",
        "DELETE FROM sign_key_change WHERE ws=?1",
        "DELETE FROM sign_key_ended WHERE ws=?1",
        "DELETE FROM webhooks WHERE workspace=?1",
        "DELETE FROM sub_deliveries WHERE ws=?1",
        "DELETE FROM problem_readers WHERE ws=?1",
        "DELETE FROM phone_mutes WHERE ws=?1",
        // sign in with the relay (signin.rs): rights on it, its flows and codes
        "DELETE FROM person_rights WHERE workspace=?1",
        "DELETE FROM person_hidden WHERE workspace=?1",
        "DELETE FROM signin_flows WHERE workspace=?1",
        "DELETE FROM signin_codes WHERE workspace=?1",
        // its own keys of shared model gateways (gateways.rs)
        "DELETE FROM gateway_keys WHERE ws=?1",
        // its ticks for shared MCP servers with a team sign-in (mcpshared.rs)
        "DELETE FROM mcp_shared_ws WHERE ws=?1",
    ] {
        tx.execute(sql, [&id])?;
    }
    let phones: Vec<(String, String)> = tx
        .prepare("SELECT id,workspaces FROM phones")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    for (pid, ws) in phones {
        let mut l = store::parse_list(&ws);
        if l.contains(&id) {
            l.retain(|w| w != &id);
            store::forget_group_mutes_of(&tx, &pid, &id);
            tx.execute(
                "UPDATE phones SET workspaces=?2 WHERE id=?1",
                params![pid, serde_json::to_string(&l).unwrap()],
            )?;
        }
    }
    let (_, files) = crate::wipe::run(&tx, crate::wipe::Scope::Workspace(&id))?;
    store::bump_and_hint(&tx, &app.key, &rel)?;
    tx.commit()?;
    crate::mcpcall::look_again(&app, &c);
    drop(c);
    files.remove(&app.cfg.data_dir);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// History (messages, files, problem reports, log lines) of workspaces that no longer exist.
/// `?dry_run=1` only counts it.
async fn cleanup(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let mut c = app.db.lock().unwrap();
    if dry_run(&q) {
        let n = crate::wipe::preview(&mut c, crate::wipe::Scope::Orphans)?;
        return Ok(Json(json!({"dry_run": true, "removes": n.json()})));
    }
    let tx = c.transaction()?;
    let (n, files) = crate::wipe::run(&tx, crate::wipe::Scope::Orphans)?;
    tx.commit()?;
    drop(c);
    files.remove(&app.cfg.data_dir);
    Ok(Json(json!({"dry_run": false, "removed": n.json()})))
}

// ---------- groups ----------

async fn list_groups(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(groups::list(&c)?))
}

async fn talk_limits(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(groups::talk_limits(&c)?))
}

async fn put_talk_limit(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let mut c = app.db.lock().unwrap();
    let tx = c.transaction()?;
    let (pair, affected) = groups::set_talk_limit(&tx, &v)?;
    if !affected.is_empty() {
        store::bump_and_hint(&tx, &app.key, &affected)?;
    }
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(pair))
}

async fn add_group(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    Ok((StatusCode::CREATED, Json(groups::create(&c, &v)?)))
}

async fn edit_group(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let mut c = app.db.lock().unwrap();
    let tx = c.transaction()?;
    let (card, affected) = groups::edit(&tx, &id, &v)?;
    if !affected.is_empty() {
        store::bump_and_hint(&tx, &app.key, &affected)?;
    }
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(card))
}

async fn del_group(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    // ORCH-3729: all of it or nothing (a failure midway rolls back)
    let tx = c.unchecked_transaction()?;
    let affected = groups::delete(&tx, &id)?;
    if !affected.is_empty() {
        store::bump_and_hint(&tx, &app.key, &affected)?;
    }
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

// ---------- rules ----------

fn all_rules(c: &Connection) -> rusqlite::Result<BTreeMap<(String, String), [bool; 4]>> {
    let mut m = BTreeMap::new();
    for r in c
        .prepare("SELECT from_id,to_id,text,files,delegate,start FROM rules")?
        .query_map([], |r| {
            Ok((
                (r.get(0)?, r.get(1)?),
                [r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?],
            ))
        })?
    {
        let (k, v) = r?;
        m.insert(k, v);
    }
    Ok(m)
}

fn rules_json(m: &BTreeMap<(String, String), [bool; 4]>) -> Value {
    let v: Vec<Value> = m
        .iter()
        .map(|((f, t), x)| json!({"from": f, "to": t, "text": x[0], "files": x[1], "delegate": x[2], "start": x[3]}))
        .collect();
    json!({"rules": v})
}

async fn get_rules(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(rules_json(&all_rules(&c)?)))
}

async fn put_rules(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let list = v["rules"]
        .as_array()
        .ok_or_else(|| invalid("`rules` must be a list."))?;
    let c = app.db.lock().unwrap();
    let mut new = BTreeMap::new();
    for r in list {
        let (f, t) = (
            r["from"].as_str().unwrap_or(""),
            r["to"].as_str().unwrap_or(""),
        );
        if !store::ws_exists(&c, f) || !store::ws_exists(&c, t) {
            return Err(invalid("Every rule needs two existing workspaces."));
        }
        // ORCH-3729: a switch of the wrong type is refused, never read as off
        for k in ["text", "files", "delegate", "start"] {
            if !r[k].is_null() && !r[k].is_boolean() {
                return Err(invalid(format!("`{k}` must be true or false.")));
            }
        }
        let b = |k: &str| r[k].as_bool().unwrap_or(false);
        new.insert(
            (f.to_string(), t.to_string()),
            [b("text"), b("files"), b("delegate"), b("start")],
        );
    }
    let old = all_rules(&c)?;
    // ORCH-3729: the old list is replaced in one go (a failure midway keeps it whole)
    let tx = c.unchecked_transaction()?;
    tx.execute("DELETE FROM rules", [])?;
    for ((f, t), x) in &new {
        tx.execute(
            "INSERT INTO rules(from_id,to_id,text,files,delegate,start) VALUES(?1,?2,?3,?4,?5,?6)",
            params![f, t, x[0], x[1], x[2], x[3]],
        )?;
    }
    let mut affected = vec![];
    for k in old.keys().chain(new.keys()) {
        if old.get(k) != new.get(k) {
            affected.push(k.0.clone());
            affected.push(k.1.clone());
        }
    }
    if !affected.is_empty() {
        store::bump_and_hint(&tx, &app.key, &affected)?;
    }
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(rules_json(&new)))
}

// ---------- messages, allows ----------

fn page_params(q: &HashMap<String, String>) -> (i64, i64) {
    (
        q.get("limit")
            .and_then(|l| l.parse().ok())
            .unwrap_or(50)
            .clamp(1, 100),
        q.get("after")
            .and_then(|c| decode_cursor(c))
            .unwrap_or(i64::MAX),
    )
}

fn query_msgs(
    c: &Connection,
    filter: &str,
    args: Vec<String>,
    limit: i64,
    after: i64,
) -> Res<(Vec<store::Msg>, Option<String>)> {
    let sql = format!(
        "SELECT {MSG_COLS} FROM messages WHERE seq<?1 {filter} ORDER BY seq DESC LIMIT {}",
        limit + 1
    );
    let mut all = vec![after.to_string()];
    all.extend(args);
    let mut rows: Vec<store::Msg> = c
        .prepare(&sql)?
        .query_map(
            params_from_iter(all.iter().enumerate().map(|(i, a)| {
                if i == 0 {
                    rusqlite::types::Value::Integer(after)
                } else {
                    rusqlite::types::Value::Text(a.clone())
                }
            })),
            msg_from_row,
        )?
        .collect::<Result<_, _>>()?;
    let next = if rows.len() as i64 > limit {
        rows.truncate(limit as usize);
        rows.last().map(|m| encode_cursor(m.seq))
    } else {
        None
    };
    Ok((rows, next))
}

/// Progress pings (P-015): ticket updates that only report a step (`ack`, `working`, `note`) and shared-tool refresh hints.
fn is_progress(typ: &str, body: &Value) -> bool {
    typ == "refresh-hint"
        || (typ == "text"
            && matches!(
                body.get("update")
                    .and_then(|u| u.get("kind"))
                    .and_then(Value::as_str),
                Some("ack" | "working" | "note")
            ))
}

/// Every string inside a message body, for the admin search (bounded: deep or huge bodies stop early).
fn body_text(v: &Value, out: &mut String, depth: usize) {
    if depth > 6 || out.len() > 20_000 {
        return;
    }
    match v {
        Value::String(t) => {
            out.push_str(t);
            out.push('\n')
        }
        Value::Array(a) => a.iter().for_each(|x| body_text(x, out, depth + 1)),
        Value::Object(o) => o.values().for_each(|x| body_text(x, out, depth + 1)),
        _ => {}
    }
}

/// Rows read per admin search page at most; the page answers with `next` so the portal goes on (O-31).
const SCAN_CAP: i64 = 2000;

async fn messages(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let (limit, mut after) = page_params(&q);
    let (mut filter, mut args) = (String::new(), vec![]);
    let mut arg = |f: &str, v: String, filter: &mut String| {
        args.push(v);
        *filter += &f.replace("?N", &format!("?{}", args.len() + 1));
    };
    if let Some(w) = q.get("workspace").filter(|w| !w.is_empty()) {
        arg(" AND (from_addr=?N OR to_addr=?N)", w.clone(), &mut filter);
    }
    if let Some(t) = q.get("type").filter(|t| !t.is_empty()) {
        arg(" AND type=?N", t.clone(), &mut filter);
    }
    if let Some(id) = q.get("id").filter(|t| !t.is_empty()) {
        arg(" AND id=?N", id.clone(), &mut filter);
    }
    // One day (or any range) by the time the relay stored the message, in Unix seconds: since <= stored_at < until.
    for (k, op) in [("since", ">="), ("until", "<")] {
        if let Some(v) = q.get(k).filter(|v| !v.is_empty()) {
            let n: i64 = v
                .parse()
                .map_err(|_| invalid(format!("`{k}` must be a time in seconds.")))?;
            filter += &format!(" AND stored_at{op}{n}");
        }
    }
    let needle = q
        .get("q")
        .map(|t| t.trim().to_lowercase())
        .filter(|t| !t.is_empty());
    if needle.as_ref().is_some_and(|t| t.chars().count() > 200) {
        return Err(invalid(
            "The search is too long. Use at most 200 characters.",
        ));
    }
    let hide = q.get("progress").map(String::as_str) == Some("hide");
    let item = |m: &store::Msg| {
        let mut j = msg_json(&app.key, m);
        j["acked"] = m.acked.into();
        j
    };
    if needle.is_none() && !hide {
        let (rows, next) = query_msgs(&app.db.lock().unwrap(), &filter, args, limit, after)?;
        let items: Vec<Value> = rows.iter().map(item).collect();
        return Ok(Json(json!({"items": items, "next": next})));
    }
    // Search and hidden progress need the opened body: read at most SCAN_CAP rows, newest first. ORCH-3730: the
    // lock is held for each batch read only; the bodies are opened and searched with it released.
    let names: HashMap<String, String> = app
        .db
        .lock()
        .unwrap()
        .prepare("SELECT id, name FROM workspaces UNION ALL SELECT id, name FROM phones")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<Result<_, _>>()?;
    let (mut items, mut hidden, mut scanned, mut next) = (vec![], 0i64, 0i64, None);
    'scan: loop {
        let (rows, more) = query_msgs(&app.db.lock().unwrap(), &filter, args.clone(), 200, after)?;
        for m in &rows {
            scanned += 1;
            after = m.seq;
            let j = item(m);
            if hide && is_progress(&m.typ, &j["body"]) {
                hidden += 1;
            } else if needle.as_ref().is_none_or(|n| {
                let mut text = String::new();
                body_text(&j["body"], &mut text, 0);
                for id in [&m.from, &m.to] {
                    text.push_str(names.get(id).map_or("", String::as_str));
                    text.push('\n');
                }
                text.to_lowercase().contains(n.as_str())
            }) {
                items.push(j);
            }
            if items.len() as i64 >= limit || scanned >= SCAN_CAP {
                let last = rows.last().map(|l| l.seq) != Some(m.seq) || more.is_some();
                next = last.then(|| encode_cursor(m.seq));
                break 'scan;
            }
        }
        if more.is_none() {
            break;
        }
    }
    Ok(Json(
        json!({"items": items, "next": next, "hidden": hidden, "scanned": scanned}),
    ))
}

async fn allows(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let (limit, after) = page_params(&q);
    let c = app.db.lock().unwrap();
    let (rows, next) = query_msgs(&c, " AND type='allow'", vec![], limit, after)?;
    let items: Vec<Value> = rows
        .iter()
        .map(|m| {
            let (b, _) = store::open_payload(&app.key, m);
            json!({"from": m.from, "to": m.to, "kind": b["kind"], "key": b.get("key").cloned().unwrap_or(Value::Null),
                "mode": b["mode"], "created_at": m.created_at})
        })
        .collect();
    Ok(Json(json!({"items": items, "next": next})))
}

// ---------- shared config ----------

async fn get_shared(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    let names = |sql: &str| -> rusqlite::Result<Vec<String>> {
        c.prepare(sql)?.query_map([], |r| r.get(0))?.collect()
    };
    let skills: Vec<Value> = c
        .prepare("SELECT name,version,head,CASE WHEN head IS NULL THEN files END FROM skills ORDER BY name")?
        .query_map([], |r| {
            let (name, ver) = (r.get::<_, String>(0)?, r.get::<_, i64>(1)?);
            // the parsed header (shared::skill_header): sealed apart, so the list never opens the files,
            // except for a skill saved before the header was kept
            let header = match (r.get::<_, Option<Vec<u8>>>(2)?, r.get::<_, Option<Vec<u8>>>(3)?) {
                (Some(h), _) => shared::open_item(&app.key, "skillhead", &name, &h),
                (None, Some(f)) => shared::skill_header(&shared::open_item(&app.key, "skills", &name, &f)),
                _ => json!({}),
            };
            Ok(json!({"name": name, "version": ver, "shown_version": shared::shown_version(&header, ver),
                "header": header}))
        })?
        .collect::<Result<_, _>>()?;
    let mut assign: BTreeMap<String, Value> = BTreeMap::new();
    for r in c
        .prepare("SELECT ws,kind,name FROM assign ORDER BY name")?
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
            ))
        })?
    {
        let (ws, kind, name) = r?;
        let e = assign
            .entry(ws)
            .or_insert(json!({"skills": [], "mcp": [], "credentials": []}));
        e[&kind].as_array_mut().unwrap().push(name.into());
    }
    Ok(Json(
        json!({"version": store::version(&c), "skills": skills,
        "mcp": names("SELECT name FROM mcp ORDER BY name")?, "credentials": names("SELECT name FROM creds ORDER BY name")?,
        "assign": assign, "meeting_service": shared::meeting_service_url(&c, &app.key)}),
    ))
}

async fn put_shared(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((kind, name)): Path<(String, String)>,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    if !shared::KINDS.contains(&kind.as_str()) {
        return Err(invalid("Choose a skill, a connection or a secret."));
    }
    if !shared::valid_name(&kind, &name) {
        return Err(invalid(
            "Use letters, numbers, dots and dashes only, at most 64.",
        ));
    }
    let (value, ret_version) = match kind.as_str() {
        "skills" => (shared::unpack_skill(&body)?, true),
        "mcp" => {
            let v = parse_body(&body)?;
            if !v["config"].is_object() {
                return Err(invalid("`config` must be an object."));
            }
            (v["config"].clone(), false)
        }
        _ if name == shared::MEETING_SERVICE => (
            shared::meeting_service(&parse_body(&body)?["value"])?,
            false,
        ),
        _ if name.starts_with(crate::gateways::PREFIX) => {
            return Err(invalid(
                "Names starting with gateway- are kept for model gateways: share a gateway under Model gateways.",
            ))
        }
        _ => {
            let v = parse_body(&body)?;
            let val = v["value"]
                .as_str()
                .ok_or_else(|| invalid("`value` must be text."))?;
            (Value::String(val.to_string()), false)
        }
    };
    let ver = save_shared(&app, &kind, &name, &value)?;
    Ok(Json(if ret_version {
        json!({"name": name, "version": ver})
    } else {
        Value::Null
    }))
}

/// Store one shared item, give a new one to its default groups and tell the workspaces that have it.
fn save_shared(app: &AppState, kind: &str, name: &str, value: &Value) -> Res<i64> {
    let c = app.db.lock().unwrap();
    let is_new: bool = c.query_row(
        &format!(
            "SELECT NOT EXISTS(SELECT 1 FROM {} WHERE name=?1)",
            shared::table(kind)
        ),
        [name],
        |r| r.get(0),
    )?;
    if kind == "mcp" && crate::mcpshared::has(&c, name)? {
        return Err(conflict(
            "A shared server with a team sign-in has this name. Remove it first or take another name.",
        ));
    }
    // ORCH-3729: the item, its default groups and the hint go together or not at all
    let tx = c.unchecked_transaction()?;
    let ver = shared::put_item(&tx, &app.key, kind, name, value)?;
    // A new tool goes to the members of every group whose defaults include its kind (an update changes no one's access).
    if is_new {
        groups::grant_new_item(&tx, kind, name)?;
    }
    // The transcription service has one place (ORCH-3437): the old voice memo setting goes once it is saved here.
    if kind == "credentials" && name == shared::MEETING_SERVICE {
        crate::transcribe::remove_legacy_service(&tx)?;
    }
    let affected = shared::assigned_ws(&tx, kind, name);
    store::bump_and_hint(&tx, &app.key, &affected)?;
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(ver)
}

/// Remove one shared item and its assignments; false when there was none.
fn remove_shared(app: &AppState, kind: &str, name: &str) -> Res<bool> {
    let c = app.db.lock().unwrap();
    // ORCH-5033: the item, its assignments and the hint go together or not at all, so a retry finds it again
    let tx = c.unchecked_transaction()?;
    let affected = shared::assigned_ws(&tx, kind, name);
    let n = tx.execute(
        &format!("DELETE FROM {} WHERE name=?1", shared::table(kind)),
        [name],
    )?;
    let legacy = kind == "credentials" && name == shared::MEETING_SERVICE;
    if legacy {
        crate::transcribe::remove_legacy_service(&tx)?;
    }
    if n == 0 {
        tx.commit()?;
        return Ok(false);
    }
    tx.execute(
        "DELETE FROM assign WHERE kind=?1 AND name=?2",
        params![kind, name],
    )?;
    store::bump_and_hint(&tx, &app.key, &affected)?;
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(true)
}

async fn del_shared(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((kind, name)): Path<(String, String)>,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    if !shared::KINDS.contains(&kind.as_str()) {
        return Err(invalid("Unknown kind."));
    }
    if !remove_shared(&app, &kind, &name)? {
        return Err(not_found("No such item."));
    }
    Ok(StatusCode::NO_CONTENT)
}

async fn assign(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(ws): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    if !store::ws_exists(&c, &ws) {
        return Err(not_found("No such workspace."));
    }
    let had: std::collections::HashSet<String> = c
        .prepare("SELECT name FROM assign WHERE ws=?1 AND kind='skills'")?
        .query_map([&ws], |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    let mut want = vec![];
    for kind in shared::KINDS {
        // ORCH-3729: a field of the wrong type is refused, never read as an empty list (that took everything away)
        if !v[kind].is_null() && !v[kind].is_array() {
            return Err(invalid(format!("`{kind}` must be a list of names.")));
        }
        for n in v[kind].as_array().cloned().unwrap_or_default() {
            let Some(n) = n.as_str().map(str::to_string) else {
                return Err(invalid(format!("`{kind}` must be a list of names.")));
            };
            let exists: bool = c.query_row(
                &format!(
                    "SELECT EXISTS(SELECT 1 FROM {} WHERE name=?1)",
                    shared::table(kind)
                ),
                [&n],
                |r| r.get(0),
            )?;
            if !exists {
                return Err(invalid(format!("{n} does not exist.")));
            }
            want.push((kind, n));
        }
    }
    let (added, missing) = needed_skills(&c, &app.key, &had, &mut want)?;
    // ORCH-3729: the old list is replaced in one go (a failure midway keeps the workspace's tools)
    let tx = c.unchecked_transaction()?;
    tx.execute("DELETE FROM assign WHERE ws=?1", [&ws])?;
    for (k, n) in want {
        tx.execute(
            "INSERT OR IGNORE INTO assign(ws,kind,name) VALUES(?1,?2,?3)",
            params![ws, k, n],
        )?;
    }
    store::bump_and_hint(&tx, &app.key, &[ws])?;
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(json!({"added": added, "missing": missing})))
}

/// A skill newly given to a workspace brings the skills it needs (`metadata.requires-skills`, also what those
/// need, a few levels deep). Only new skills do: a needed skill the admin takes away again stays away. Returns
/// (added, missing): needed skills given now, and needed skills the relay does not have (shown to the admin).
fn needed_skills(
    c: &Connection,
    key: &crate::crypto::Key,
    had: &std::collections::HashSet<String>,
    want: &mut Vec<(&'static str, String)>,
) -> Res<(Vec<String>, Vec<String>)> {
    // Nearest first: a skill reached by a short path keeps its short depth, whatever order the fields list them in.
    let mut queue: std::collections::VecDeque<(String, usize)> = want
        .iter()
        .filter(|(k, n)| *k == "skills" && !had.contains(n))
        .map(|(_, n)| (n.clone(), 0))
        .collect();
    let (mut added, mut missing) = (vec![], vec![]);
    while let Some((name, depth)) = queue.pop_front() {
        if depth >= 4 {
            continue;
        }
        for need in shared::requires_skills(c, key, &name) {
            if want.iter().any(|(k, n)| *k == "skills" && *n == need) || missing.contains(&need) {
                continue;
            }
            let exists: bool = c.query_row(
                "SELECT EXISTS(SELECT 1 FROM skills WHERE name=?1)",
                [&need],
                |r| r.get(0),
            )?;
            if exists {
                want.push(("skills", need.clone()));
                added.push(need.clone());
                queue.push_back((need, depth + 1));
            } else {
                missing.push(need);
            }
        }
    }
    Ok((added, missing))
}

// ---------- model gateways (gateways.rs, ORCH-4377) ----------

async fn list_gateways(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(crate::gateways::list(&c, &app.key)?))
}

fn gateway_name(name: &str) -> Res<()> {
    if !crate::gateways::valid_name(name) {
        return Err(invalid(
            "A gateway name uses letters, digits, . _ and - (at most 56), starting with a letter or digit.",
        ));
    }
    Ok(())
}

/// PUT /admin/api/gateways/<name> `{kind, url, models, headers}`: add or change a gateway. The workspaces with a
/// key get the new address on their next refresh.
async fn put_gateway(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    gateway_name(&name)?;
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let tx = c.unchecked_transaction()?;
    let new = crate::gateways::put(&tx, &app.key, &name, &v)?;
    let (kind, url) = crate::gateways::describe(&tx, &name)?.unwrap_or_default();
    crate::webapp::history(
        &tx,
        "gateway",
        "admin",
        &format!(
            "Model gateway {name} {} ({kind}, {url})",
            if new { "added" } else { "changed" }
        ),
    );
    let affected = crate::gateways::key_ws(&tx, &name)?;
    store::bump_and_hint(&tx, &app.key, &affected)?;
    tx.commit()?;
    let out = crate::gateways::list(&c, &app.key)?;
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(out))
}

/// DELETE /admin/api/gateways/<name>: the gateway and every key of it; each workspace loses it on its next refresh.
async fn del_gateway(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(name): Path<String>,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    gateway_name(&name)?;
    let c = app.db.lock().unwrap();
    let tx = c.unchecked_transaction()?;
    let Some(had) = crate::gateways::remove(&tx, &name)? else {
        return Err(not_found("No such gateway."));
    };
    crate::webapp::history(
        &tx,
        "gateway",
        "admin",
        &format!(
            "Model gateway {name} removed ({} workspace key{} taken back)",
            had.len(),
            if had.len() == 1 { "" } else { "s" }
        ),
    );
    store::bump_and_hint(&tx, &app.key, &had)?;
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

/// PUT /admin/api/gateways/<name>/keys/<ws> `{token}`: this workspace's own key (one per workspace).
async fn put_gateway_key(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((name, ws)): Path<(String, String)>,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    gateway_name(&name)?;
    let token = crate::gateways::check_token(&parse_body(&body)?)?;
    let c = app.db.lock().unwrap();
    if !crate::gateways::exists(&c, &name)? {
        return Err(not_found("No such gateway."));
    }
    if !store::ws_exists(&c, &ws) {
        return Err(not_found("No such workspace."));
    }
    let tx = c.unchecked_transaction()?;
    let new = crate::gateways::set_key(&tx, &app.key, &name, &ws, &token)?;
    let wsname = store::ws_name(&tx, &ws).unwrap_or_else(|| ws.clone());
    crate::webapp::history(
        &tx,
        "gateway",
        "admin",
        &format!(
            "Model gateway {name}: key {} for {wsname}",
            if new { "given" } else { "replaced" }
        ),
    );
    store::bump_and_hint(&tx, &app.key, std::slice::from_ref(&ws))?;
    tx.commit()?;
    let out = crate::gateways::list(&c, &app.key)?;
    drop(c);
    app.notify.notify_waiters();
    Ok(Json(out))
}

/// DELETE /admin/api/gateways/<name>/keys/<ws>: revoke; the workspace's next refresh removes the gateway there.
async fn del_gateway_key(
    State(app): State<AppState>,
    h: HeaderMap,
    Path((name, ws)): Path<(String, String)>,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    gateway_name(&name)?;
    let c = app.db.lock().unwrap();
    let tx = c.unchecked_transaction()?;
    if !crate::gateways::remove_key(&tx, &name, &ws)? {
        return Err(not_found("That workspace has no key for this gateway."));
    }
    let wsname = store::ws_name(&tx, &ws).unwrap_or_else(|| ws.clone());
    crate::webapp::history(
        &tx,
        "gateway",
        "admin",
        &format!("Model gateway {name}: key taken back from {wsname}"),
    );
    store::bump_and_hint(&tx, &app.key, &[ws])?;
    tx.commit()?;
    drop(c);
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}

// ---------- webhooks ----------

async fn get_voice(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(
        json!({"deepgram": crate::transcribe::status(&c, &app.key), "service": crate::transcribe::service_status(&c, &app.key), "tts_enabled": crate::speech::enabled(&c)}),
    ))
}

async fn put_voice(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    // `tts_enabled` alone switches reading aloud on or off; `deepgram_key` sets the key.
    let switch = v["tts_enabled"].as_bool();
    if v.get("tts_enabled").is_some() && switch.is_none() {
        return Err(invalid("`tts_enabled` must be true or false."));
    }
    let k = v["deepgram_key"].as_str().unwrap_or("").trim();
    if !(switch.is_some() && v.get("deepgram_key").is_none())
        && (k.len() < 8 || k.len() > 200 || !k.chars().all(|c| c.is_ascii_graphic()))
    {
        return Err(invalid("`deepgram_key` must be the Deepgram API key."));
    }
    let c = app.db.lock().unwrap();
    if v.get("deepgram_key").is_some() || switch.is_none() {
        crate::transcribe::set_key(&c, &app.key, k)?;
    }
    if let Some(on) = switch {
        crate::speech::set_enabled(&c, on)?;
    }
    Ok(Json(
        json!({"deepgram": crate::transcribe::status(&c, &app.key), "service": crate::transcribe::service_status(&c, &app.key), "tts_enabled": crate::speech::enabled(&c)}),
    ))
}

/// Our own transcription service: address + key (transcription-api.md), the only speech to text. The same item as
/// the shared credential `orch-transcription` (ORCH-3437): one place for the phone app and meeting transcripts.
async fn get_voice_service(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(crate::transcribe::service_status(&c, &app.key)))
}

async fn put_voice_service(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let v = shared::meeting_service(&parse_body(&body)?).map_err(|_| {
        invalid("This address or key does not look right. Copy both from the transcription server.")
    })?;
    save_shared(&app, "credentials", shared::MEETING_SERVICE, &v)?;
    let c = app.db.lock().unwrap();
    Ok(Json(crate::transcribe::service_status(&c, &app.key)))
}

async fn del_voice_service(State(app): State<AppState>, h: HeaderMap) -> Res<StatusCode> {
    guard(&app, &h)?;
    remove_shared(&app, "credentials", shared::MEETING_SERVICE)?;
    Ok(StatusCode::NO_CONTENT)
}

async fn del_voice(State(app): State<AppState>, h: HeaderMap) -> Res<StatusCode> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    crate::transcribe::remove_key(&c)?;
    Ok(StatusCode::NO_CONTENT)
}

async fn webhooks(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    let items: Vec<Value> = c
        .prepare(&format!(
            "SELECT {} FROM webhooks ORDER BY created_at DESC, id",
            crate::webhooks::COLS
        ))?
        .query_map([], |r| crate::webhooks::row_json(r, true))?
        .collect::<Result<_, _>>()?;
    Ok(Json(json!({"items": items, "next": null})))
}

async fn del_webhook(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    let n = app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM webhooks WHERE id=?1", [id])?;
    if n == 0 {
        return Err(not_found("No such webhook."));
    }
    Ok(StatusCode::NO_CONTENT)
}

// ---------- phones ----------

fn check_ws_list(c: &Connection, v: &Value) -> Res<Vec<String>> {
    let a = v
        .as_array()
        .ok_or_else(|| invalid("`workspaces` must be a list."))?;
    let mut out = vec![];
    for w in a {
        let w = w.as_str().unwrap_or("");
        if !store::ws_exists(c, w) {
            return Err(invalid(format!("{w} is not a workspace.")));
        }
        if !out.iter().any(|o| o == w) {
            out.push(w.to_string());
        }
    }
    Ok(out)
}

/// ORCH-2798: how long a phone or browser and a workspace may stay silent before the relay removes (phone) or
/// unlinks (workspace) it. Defaults 7 and 30 days.
async fn get_idle(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    Ok(Json(crate::idle::limits(&c).json()))
}

/// The running version and, when the server's own look found one, the newer version with the line to run.
async fn get_version(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    guard(&app, &h)?;
    Ok(Json(crate::update::info(
        &app.cfg.update_note,
        crate::cli::VERSION,
        crate::cli::commit(),
    )))
}

async fn put_idle(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let l = crate::idle::set_limits(&c, &v).map_err(invalid)?;
    Ok(Json(l.json()))
}

/// Phones and browsers. Without `limit` every one (the old answer). With `limit` one page, searched and filtered
/// by the relay (ORCH-3440): `q` (its name or its person's name), `kind` (`phone` | `browser`), `state` (`online` |
/// `offline` = set up, not online | `waiting` = not set up | `away` = set up, last seen more than 7 days ago, a part
/// of `offline`), `offset`; the answer adds `total`, `offset`, `limit` and `counts` =
/// `{all, online, offline, waiting, away}` under the same `q` and `kind`. ORCH-3747: online + offline + waiting = all.
async fn list_phones(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    let items: Vec<Value> = c
        .prepare("SELECT p.id,p.name,p.workspaces,p.token_hash IS NOT NULL,p.last_seen,p.kind,p.orch_version,pe.name FROM phones p LEFT JOIN people pe ON pe.id=p.person_id ORDER BY p.created_at, p.id")?
        .query_map([], |r| {
            let last: Option<i64> = r.get(4)?;
            Ok(json!({"id": r.get::<_, String>(0)?, "name": r.get::<_, String>(1)?, "kind": r.get::<_, String>(5)?,
                "workspaces": store::parse_ws_list(&r.get::<_, String>(2)?), "paired": r.get::<_, bool>(3)?,
                "online": store::online(last), "last_seen": last.map(fmt_time),
                "orch_version": r.get::<_, Option<String>>(6)?, "person_name": r.get::<_, Option<String>>(7)?,
                "_last": last}))
        })?
        .collect::<Result<_, _>>()?;
    let mut items = items;
    let mut extra = None;
    if let Some((limit, offset)) = crate::signin::page_of(&q) {
        let word = q
            .get("q")
            .map(|t| t.trim().to_lowercase())
            .unwrap_or_default();
        let kind = q
            .get("kind")
            .map(String::as_str)
            .filter(|k| matches!(*k, "phone" | "browser"));
        let low = |v: &Value| v.as_str().unwrap_or("").to_lowercase();
        items.retain(|p| {
            // "browser" lists the web app's browsers and the old browser links (ORCH-4140)
            kind.is_none_or(|k| p["kind"] == k || (k == "browser" && p["kind"] == "web"))
                && (word.is_empty()
                    || low(&p["name"]).contains(&word)
                    || low(&p["person_name"]).contains(&word))
        });
        let long_ago = now() - 7 * 86400;
        let state_of = |p: &Value| {
            // a Mac is only listed after its first sign-in: without a token it is signed out, not waiting (ORCH-4851)
            let signed_out = p["paired"] != true && p["kind"] == "computer";
            if p["paired"] != true && !signed_out {
                "waiting"
            } else if p["online"] == true && !signed_out {
                "online"
            } else if p["_last"].as_i64().is_none_or(|t| t < long_ago) {
                "away"
            } else {
                ""
            }
        };
        // `away` is a part of `offline`: every phone that is set up and not online.
        let is = |p: &Value, s: &str| {
            let k = state_of(p);
            k == s || (s == "offline" && matches!(k, "away" | ""))
        };
        let n = |s: &str| items.iter().filter(|p| is(p, s)).count();
        let counts = json!({"all": items.len(), "online": n("online"), "offline": n("offline"),
            "waiting": n("waiting"), "away": n("away")});
        if let Some(s) = q
            .get("state")
            .filter(|s| matches!(s.as_str(), "online" | "offline" | "waiting" | "away"))
        {
            items.retain(|p| is(p, s));
        }
        items.sort_by_cached_key(|p| (low(&p["name"]), p["id"].as_str().unwrap_or("").to_string()));
        let total = items.len();
        items = items
            .into_iter()
            .skip(offset as usize)
            .take(limit as usize)
            .collect();
        extra = Some(json!({"total": total, "offset": offset, "limit": limit, "counts": counts}));
    }
    for p in items.iter_mut() {
        p.as_object_mut().unwrap().remove("_last");
        crate::idle::add_to(&c, p);
        crate::signin::add_phone_person(&c, p);
    }
    let mut out = json!({"items": items, "next": null});
    if let Some(Value::Object(e)) = extra {
        out.as_object_mut().unwrap().extend(e);
    }
    Ok(Json(out))
}

/// The busiest connections of the last `days` (1-31, default 7) for the Overview (ORCH-3440): the five
/// sender → receiver pairs with the most messages, `{items: [{from, to, messages}]}`. Shared-tools pings are left out.
async fn busiest(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    guard(&app, &h)?;
    let days = q
        .get("days")
        .and_then(|d| d.parse::<i64>().ok())
        .unwrap_or(7)
        .clamp(1, 31);
    let c = app.db.lock().unwrap();
    let items: Vec<Value> = c
        .prepare(
            "SELECT from_addr,to_addr,COUNT(*) n FROM messages WHERE stored_at>=?1 AND type!='refresh-hint'
             AND from_addr IN (SELECT id FROM workspaces) AND to_addr IN (SELECT id FROM workspaces)
             GROUP BY from_addr,to_addr ORDER BY n DESC, from_addr, to_addr LIMIT 5",
        )?
        .query_map([now() - days * 86400], |r| {
            Ok(json!({"from": r.get::<_, String>(0)?, "to": r.get::<_, String>(1)?, "messages": r.get::<_, i64>(2)?}))
        })?
        .collect::<Result<_, _>>()?;
    Ok(Json(json!({ "items": items })))
}

/// ORCH-4504: the refusal when a phone's own workspace list is given.
const PHONE_FOLLOWS_PERSON: &str =
    "A phone reaches what its person may. Give the person access to workspaces on People.";

async fn add_phone(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let name = v["name"].as_str().unwrap_or("").trim();
    if name.is_empty() {
        return Err(invalid("Give the phone a name."));
    }
    // A browser signs in on the relay's own page (ORCH-1197); everything after pairing is the same as a phone.
    let kind = match v.get("kind").map(|k| k.as_str()) {
        None | Some(Some("phone")) => "phone",
        // ORCH-4140: a browser signs in with the person's relay account (People, and Web app on the workspace)
        Some(Some("browser")) => {
            return Err(invalid(
                "Browsers no longer get a link: add the person on People and turn on Web app for the workspace.",
            ))
        }
        _ => return Err(invalid("`kind` is phone.")),
    };
    let c = app.db.lock().unwrap();
    // ORCH-4504: a phone always belongs to a person and reaches what the person may; it has no list of its own
    if !v["workspaces"].is_null() {
        return Err(invalid(PHONE_FOLLOWS_PERSON));
    }
    let person = match v["person"].as_str() {
        Some(p) if !p.is_empty() => p.to_string(),
        _ => return Err(invalid("Pick the person this phone belongs to.")),
    };
    let known: bool = c.query_row(
        "SELECT COUNT(*)>0 FROM people WHERE id=?1",
        [&person],
        |r| r.get(0),
    )?;
    if !known {
        return Err(invalid("No such person."));
    }
    let ws = crate::webapp::phone_reach(&c, &person)?;
    let pid = rand_id("ph_", 10);
    let code = rand_token("pc_", 16);
    c.execute(
        "INSERT INTO phones(id,name,workspaces,created_at,kind,person_id) VALUES(?1,?2,?3,?4,?5,?6)",
        params![pid, name, serde_json::to_string(&ws).unwrap(), now(), kind, person],
    )?;
    c.execute(
        "INSERT INTO pair_codes(hash,phone_id,expires_at) VALUES(?1,?2,?3)",
        params![token_hash(&code), pid, now() + 24 * 3600],
    )?;
    let enc = percent_encoding::utf8_percent_encode(
        &app.cfg.public_url,
        percent_encoding::NON_ALPHANUMERIC,
    );
    // The browser link keeps the code after `#`: a browser never sends that part to a server, so the code stays
    // out of request logs, and the page uses it only when the person presses Sign in (a POST).
    let link = if kind == "browser" {
        format!(
            "{}/app#code={code}",
            app.cfg.public_url.trim_end_matches('/')
        )
    } else {
        format!("orch://pair?relay={enc}&code={code}")
    };
    let qr = qrcode::QrCode::new(link.as_bytes())
        .map_err(internal)?
        .render::<qrcode::render::svg::Color>()
        .min_dimensions(200, 200)
        .build();
    Ok((
        StatusCode::CREATED,
        Json(json!({"phone_id": pid, "kind": kind, "link": link, "qr_svg": qr})),
    ))
}

async fn edit_phone(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    let v = parse_body(&body)?;
    let c = app.db.lock().unwrap();
    let ws = check_ws_list(&c, &v["workspaces"])?;
    // ORCH-4140: a web-app browser reaches what its person may; an old browser link keeps the admin's list as its
    // grant, cut down by the Web app switch
    let kind: Option<String> = c
        .query_row("SELECT kind FROM phones WHERE id=?1", [&id], |r| r.get(0))
        .ok();
    match kind.as_deref() {
        Some("web") => {
            return Err(invalid(
                "A browser reaches the workspaces its person has a right on and that have the Web app on.",
            ))
        }
        Some("browser") => {
            c.execute(
                "UPDATE phones SET grant_ws=?2 WHERE id=?1",
                params![id, serde_json::to_string(&ws).unwrap()],
            )?;
            crate::webapp::sync(&c, &app.key)?;
            return Ok(StatusCode::OK);
        }
        _ => {}
    }
    // ORCH-4504: a phone reaches what its person may; it has no list of its own
    if kind.is_some() {
        return Err(invalid(PHONE_FOLLOWS_PERSON));
    }
    Err(not_found("No such phone."))
}

async fn del_phone(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<StatusCode> {
    guard(&app, &h)?;
    let c = app.db.lock().unwrap();
    if !store::phone_exists(&c, &id) {
        return Err(not_found("No such phone."));
    }
    crate::idle::remember_removed(&c, &id, "admin", None);
    let old = crate::idle::remove_phone(&c, &id)?;
    store::bump_and_hint(&c, &app.key, &old)?;
    app.notify.notify_waiters();
    Ok(StatusCode::NO_CONTENT)
}
