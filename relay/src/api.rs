//! Public listener: workspace API, public routes. Phone routes are in phone.rs.
use crate::error::*;
use crate::state::AppState;
use crate::store::{self, msg_from_row, MSG_COLS};
use crate::util::*;
use crate::{auth, crypto, rules};
use axum::body::{Body, Bytes};
use axum::extract::{DefaultBodyLimit, Path, Query, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use futures_util::StreamExt;
use rusqlite::{params, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::time::{Duration, Instant};

pub const MAX_BLOB: usize = 100 * 1024 * 1024;
pub(crate) const MAX_JSON: usize = 2 * 1024 * 1024;

pub fn router(app: AppState) -> Router {
    Router::new()
        .route("/health", get(|| async { crate::util::health_text() }))
        .route("/onboarding.sh", get(crate::onboarding::sh))
        .route("/onboarding.ps1", get(crate::onboarding::ps1))
        .route(
            "/webhook/:id",
            get(crate::webhooks::call)
                .post(crate::webhooks::call)
                .put(crate::webhooks::call),
        )
        .route(
            "/inbox/:id",
            post(crate::webhooks::inbox_call)
                .put(crate::webhooks::inbox_call)
                .layer(DefaultBodyLimit::max(
                    crate::webhooks::MAX_INBOX_FILE + 1024,
                )),
        )
        .route("/", get(crate::places::login))
        .route(crate::relaycard::CARD_PATH, get(crate::relaycard::serve))
        .route(
            "/mcp/client/:workspace/:server",
            get(crate::mcpclient::serve),
        )
        .route(
            "/mcp/return/:workspace/:server",
            get(crate::mcpreturn::landing),
        )
        .route("/v1/mcp/returns", post(crate::mcpreturn::register))
        .route(
            "/v1/mcp/returns/:hash",
            get(crate::mcpreturn::fetch).delete(crate::mcpreturn::remove),
        )
        // shared MCP servers (mcp-shared.md): the name is read from the address as it was sent
        .route(
            "/v1/mcp/shared/*server",
            axum::routing::any(crate::mcpcall::route),
        )
        .merge(crate::partners::router(app.clone()))
        .merge(app_routes())
        .route("/app/frame", get(app_frame))
        .route("/app/frame.js", get(app_frame_js))
        .route("/v1/whoami", get(whoami))
        .route("/v1/connect", post(crate::connect::redeem))
        .route("/v1/me", axum::routing::patch(patch_me))
        .route(
            "/v1/me/signing-key",
            axum::routing::put(crate::signkeys::put),
        )
        .route("/v1/me/pins", axum::routing::put(crate::pins::put))
        .route("/v1/me/spaces", axum::routing::put(crate::phonespaces::put))
        .route("/v1/me/web-app", axum::routing::put(put_web_app_veto))
        .route("/v1/me/signing-key/change", post(crate::signgate::change))
        .route(
            "/v1/me/signing-key/withdraw",
            post(crate::signgate::withdraw),
        )
        // Mobile mode is gone (message-standard.md §12.8, ORCH-2836): an old workspace's heartbeat hears so
        .route("/v1/heartbeat", post(workspace_mobile_gone))
        .route("/v1/messages", post(post_message))
        .route("/v1/live-words", post(crate::livewords::post))
        .route("/v1/push-times", get(crate::pushtimes::times))
        .route("/v1/inbox", get(inbox))
        .route("/v1/inbox/ack", post(ack))
        .route(
            "/v1/blobs",
            post(post_blob).layer(DefaultBodyLimit::max(MAX_BLOB + 1024)),
        )
        .route("/v1/blobs/:id", get(get_blob))
        .route(
            "/v1/webhooks",
            post(crate::webhooks::create).get(crate::webhooks::list),
        )
        .route("/v1/webhooks/:id", delete(crate::webhooks::remove))
        .route("/v1/subscribers", get(crate::subs_seen::list))
        .route("/v1/refresh", get(refresh))
        .route(
            "/v1/phones/:id",
            delete(crate::phone::workspace_drops_phone),
        )
        .route(
            "/v1/transcribe",
            post(crate::transcribe::workspace)
                .layer(DefaultBodyLimit::max(crate::transcribe::MAX_AUDIO + 1024)),
        )
        .merge(crate::problems::router())
        .merge(crate::feed::router())
        .merge(
            crate::phone::router()
                .merge(crate::feed::device_router())
                .merge(crate::pushtimes::device_router())
                .merge(crate::webapp::router())
                .merge(crate::places::app_router())
                .route_layer(axum::middleware::from_fn_with_state(
                    app.clone(),
                    crate::phone::same_origin_only,
                ))
                // ORCH-4140: the web app's session cookie counts only on these routes
                .route_layer(axum::middleware::from_fn_with_state(
                    app.clone(),
                    crate::webapp::session_layer,
                )),
        )
        .merge(crate::subs::router())
        .merge(crate::signin::router())
        .merge(crate::mac::router())
        .merge(
            crate::phonesignin::router().route_layer(axum::middleware::from_fn_with_state(
                app.clone(),
                crate::phone::same_origin_only,
            )),
        )
        .merge(crate::reach::router())
        .merge(icon_routes())
        .fallback(not_found_page)
        .layer(DefaultBodyLimit::max(MAX_JSON))
        .with_state(app)
}

/// The answer of the Mobile mode routes since the cut-over (relay-api.md: `410 gone`).
pub fn mobile_gone() -> ApiError {
    gone("Mobile mode is gone: every item goes to all of the person's devices. Update orch.")
}

async fn workspace_mobile_gone(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    auth::workspace(&app.db.lock().unwrap(), &h)?;
    Err(mobile_gone())
}

pub fn parse_body(b: &Bytes) -> Res<Value> {
    serde_json::from_slice(b).map_err(|e| invalid(format!("Body is not valid JSON: {e}")))
}

fn whoami_body(app: &AppState, c: &rusqlite::Connection, id: &str) -> Res<Value> {
    let mut card = c.query_row(
        &format!("SELECT {} FROM workspaces WHERE id=?1", store::WS_CARD_COLS),
        [id],
        store::ws_card,
    )?;
    let phones: Vec<String> = c
        .prepare("SELECT workspaces FROM phones WHERE token_hash IS NOT NULL")?
        .query_map([], |r| r.get::<_, String>(0))?
        .collect::<Result<_, _>>()?;
    let n = phones
        .iter()
        .filter(|w| store::parse_list(w).contains(&id.to_string()))
        .count();
    let o = card.as_object_mut().unwrap();
    o.remove("online");
    o.remove("last_seen");
    o.remove("description_by");
    o.remove("tags_by");
    o.insert("pending".into(), store::pending(c, id));
    o.insert("phones".into(), n.into());
    o.insert("msg".into(), crate::msgv2::caps_or_v1(c, id));
    o.insert("phone_asks".into(), store::phone_asks(c, id).into());
    o.insert("serves".into(), crate::feed::serves(c)?);
    o.insert("signing_key".into(), crate::signkeys::info(c, id));
    // ORCH-4140: whether the relay admin turned the web app on for it, and its own veto
    let mut web_app = crate::webapp::switch_json(c, id);
    web_app["url"] = crate::admin::web_app_url(app).into();
    o.insert("web_app".into(), web_app);
    o.insert(
        "signing_key_state".into(),
        crate::signgate::state_info(c, id),
    );
    crate::look::add_to(c, &mut card, true);
    Ok(card)
}

async fn whoami(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let id = auth::workspace(&c, &h)?;
    Ok(Json(whoami_body(&app, &c, &id)?))
}

/// `PATCH /v1/me`: a workspace proposes a new description and/or tags. Nothing changes until the owner approves
/// in the admin panel; one pending change per workspace, a new one replaces it.
/// PUT /v1/me/web-app `{off}` (ORCH-4140): the workspace turns the web app off for itself (or back on). Its off
/// wins over the relay admin's switch: browsers no longer see it and cannot send to it.
async fn put_web_app_veto(
    State(app): State<AppState>,
    h: HeaderMap,
    body: axum::body::Bytes,
) -> Res<Json<Value>> {
    let v = parse_body(&body)?;
    let Some(off) = v["off"].as_bool() else {
        return Err(invalid("`off` is true or false."));
    };
    let mut r = {
        let c = app.db.lock().unwrap();
        let ws = auth::workspace(&c, &h)?;
        crate::webapp::set_veto(&c, &app.key, &ws, off)?
    };
    r["url"] = crate::admin::web_app_url(&app).into();
    app.notify.notify_waiters();
    Ok(Json(r))
}

async fn patch_me(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let v = parse_body(&body)?;
    let mut c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    // what this workspace reads (message-standard.md §7.2): applied at once, on its own
    if let Some(caps) = v.get("msg") {
        if v.as_object().is_some_and(|o| o.len() != 1) {
            return Err(invalid("Send `msg` on its own, not with other fields."));
        }
        let caps = crate::msgv2::parse_caps(caps)?;
        crate::msgv2::set_caps(&c, &me, &caps)?;
        let mut out = whoami_body(&app, &c, &me)?;
        out["msg"] = caps;
        return Ok((StatusCode::OK, Json(out)));
    }
    // what this workspace answers when a phone asks (ORCH-5923): applied at once, on its own
    if let Some(asks) = v.get("phone_asks") {
        if v.as_object().is_some_and(|o| o.len() != 1) {
            return Err(invalid(
                "Send `phone_asks` on its own, not with other fields.",
            ));
        }
        let asks: Vec<&str> = asks
            .as_array()
            .and_then(|a| a.iter().map(Value::as_str).collect::<Option<Vec<_>>>())
            .ok_or_else(|| invalid("`phone_asks` must be a list of words, like [\"find\"]."))?;
        // a word this relay does not know is left out: a newer orch may answer more
        let asks: Vec<&str> = store::PHONE_ASKS
            .into_iter()
            .filter(|a| asks.contains(a))
            .collect();
        c.execute(
            "UPDATE workspaces SET phone_asks=?2 WHERE id=?1",
            params![me, json!(asks).to_string()],
        )?;
        return Ok((StatusCode::OK, Json(whoami_body(&app, &c, &me)?)));
    }
    if crate::look::is_look_body(&v) {
        // Icon and colour: applied at once, not pending (contracts/look.md).
        let p = crate::look::parse_me(&v)?;
        let tx = c.transaction()?;
        let before = crate::look::current(&tx, &me);
        crate::look::apply(&tx, "workspaces", &me, &p, "workspace")?;
        // ORCH-4229: the others show this look on their Relay page (workspaces.json): a real change tells them to
        // refresh, as an admin change does, at most once a minute. The same look sent again (every connect) tells nobody.
        let peers: Vec<String> = if crate::look::current(&tx, &me) != before
            && crate::look::hint_due(&tx, &me, crate::util::now())?
        {
            store::related(&tx, &me)
                .into_iter()
                .filter(|w| *w != me)
                .collect()
        } else {
            vec![]
        };
        if !peers.is_empty() {
            store::bump_and_hint(&tx, &app.key, &peers)?;
        }
        tx.commit()?;
        if !peers.is_empty() {
            app.notify.notify_waiters();
        }
        return Ok((StatusCode::OK, Json(whoami_body(&app, &c, &me)?)));
    }
    let desc = match v.get("description") {
        None => None,
        Some(d) => Some(
            d.as_str()
                .ok_or_else(|| invalid("`description` must be text."))
                .and_then(|d| store::valid_description(d).map_err(invalid))?,
        ),
    };
    let tags = match v.get("tags") {
        None => None,
        Some(t) => Some(
            t.as_array()
                .ok_or_else(|| invalid("`tags` must be a list."))
                .and_then(|a| store::valid_tags(a).map_err(invalid))?,
        ),
    };
    if desc.is_none() && tags.is_none() {
        return Err(invalid("Send a `description` and/or `tags`."));
    }
    // A proposal that matches what is already in use changes nothing: answer 200 and store no pending change.
    let (cur_desc, cur_tags): (String, String) = c.query_row(
        "SELECT description,tags FROM workspaces WHERE id=?1",
        [&me],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let same_desc = desc.as_ref().is_none_or(|d| *d == cur_desc);
    let same_tags = tags
        .as_ref()
        .is_none_or(|t| *t == store::parse_list(&cur_tags));
    if same_desc && same_tags {
        let mut out = whoami_body(&app, &c, &me)?;
        out["status"] = "unchanged".into();
        return Ok((StatusCode::OK, Json(out)));
    }
    // Only these fields, and only while the token that authenticated this call is still current.
    let cur = auth::bearer(&h).map(token_hash).unwrap_or_default();
    let n = c.execute(
        "UPDATE workspaces SET pending_description=?3, pending_tags=?4, pending_at=?5, pending_rev=?6 WHERE id=?1 AND token_hash=?2",
        params![
            me,
            cur,
            desc,
            tags.as_ref().map(|t| serde_json::to_string(t).unwrap()),
            now(),
            rand_id("", 12)
        ],
    )?;
    if n == 0 {
        return Err(unauthorized());
    }
    let mut out = whoami_body(&app, &c, &me)?;
    out["status"] = "pending".into();
    Ok((StatusCode::ACCEPTED, Json(out)))
}

const NOT_AVAILABLE: &str = include_str!("../web/not-available.html");

/// The visitor page is served alone (the public listener has no stylesheet route), so the master tokens are
/// placed into its own `<style>` where the file has the `/*tokens*/` marker.
pub fn not_available() -> &'static str {
    static PAGE: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    PAGE.get_or_init(|| {
        NOT_AVAILABLE.replacen(
            "/*tokens*/",
            include_str!("../../workspace/src/orch_ui/static/tokens.css"),
            1,
        )
    })
}

/// Headers of the browser page (ORCH-1197): only the relay's own files may run or load, nothing may frame it, and
/// no address leaves it as a referrer. Inline scripts and style attributes are blocked, so a text a workspace sends
/// can never run even if a bug put it on the page as HTML.
const APP_CSP: &str = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; \
     connect-src 'self'; font-src 'self'; manifest-src 'self'; worker-src 'self'; media-src blob:; frame-src 'self'; \
     form-action 'none'; frame-ancestors 'none'; base-uri 'none'";

/// The page frame of the web app (ORCH-4143, proposal section 6): a page, a folder of pages or a published file is
/// drawn inside `/app` in this document, which has its own rules. `sandbox allow-scripts` without allow-same-origin
/// gives it an origin of its own (none of the app's cookies or storage); only `/app/frame.js` runs, never the page's
/// own scripts; it may fetch only a published file (https, or this computer for local tests); no forms, no base,
/// no other frames; only the relay's own page may frame it.
fn frame_csp(origin: &str) -> String {
    // published files are fetched over https; a relay on this computer (tests) may also reach this computer
    let local = origin.starts_with("http://127.0.0.1:") || origin.starts_with("http://localhost:");
    let connect = if local {
        "https: http://127.0.0.1:* http://localhost:*"
    } else {
        "https:"
    };
    format!(
        "default-src 'none'; script-src {origin}/app/frame.js; style-src 'unsafe-inline' blob: data:; \
         img-src data: blob:; font-src data: blob:; media-src data: blob:; \
         connect-src {connect}; form-action 'none'; base-uri 'none'; \
         frame-src 'none'; frame-ancestors {origin}; sandbox allow-scripts"
    )
}

async fn app_frame(State(app): State<AppState>) -> Response {
    let origin = app.cfg.public_url.trim_end_matches('/').to_string();
    let csp = HeaderValue::from_str(&frame_csp(&origin))
        .unwrap_or_else(|_| HeaderValue::from_static("default-src 'none'; sandbox"));
    let mut r = app_file(
        "text/html; charset=utf-8",
        include_str!("../web/frame.html"),
    );
    let h = r.headers_mut();
    h.insert(header::CONTENT_SECURITY_POLICY, csp);
    h.insert(
        header::X_FRAME_OPTIONS,
        HeaderValue::from_static("SAMEORIGIN"),
    );
    r
}

async fn app_frame_js() -> Response {
    app_file(
        "text/javascript; charset=utf-8",
        include_str!("../web/frame.js"),
    )
}

/// The installed web app (ORCH-4142): name, start and scope `/app`, standalone, the relay's icons, the dark theme.
const APP_MANIFEST: &str = r##"{
  "name": "orch",
  "short_name": "orch",
  "id": "/app",
  "start_url": "/app",
  "scope": "/app",
  "display": "standalone",
  "background_color": "#0e1014",
  "theme_color": "#0e1014",
  "icons": [
    {"src": "/app/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
    {"src": "/app/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    {"src": "/app/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}
  ]
}
"##;

/// The web app's page, style and script, built once (the worker's version is taken from them).
fn app_js() -> &'static str {
    static JS: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    JS.get_or_init(|| {
        // The web app's parts (ORCH-4141), in one closure: no build tool, the relay joins them at start.
        let parts = [
            include_str!("../web/app/core.js"),
            include_str!("../web/app/data.js"),
            include_str!("../web/app/feed.js"),
            include_str!("../web/app/cards-v2.js"),
            include_str!("../web/app/cards.js"),
            include_str!("../web/app/signin.js"),
            include_str!("../web/app/screens.js"),
            include_str!("../web/app/more.js"),
            include_str!("../web/app/offline.js"),
            include_str!("../web/app/main.js"),
        ];
        format!(
            "{}\n;\n{}\n;\n(function () {{\n'use strict';\n{}\n}})();\n",
            include_str!("../../workspace/src/orch_ui/static/icons.js"),
            include_str!("../web/app/rules.js"),
            parts.join("\n")
        )
    })
}

fn app_css() -> &'static str {
    static CSS: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    CSS.get_or_init(|| {
        [
            include_str!("../../workspace/src/orch_ui/static/tokens.css"),
            include_str!("../../workspace/src/orch_ui/static/components.css"),
            include_str!("../../workspace/src/orch_ui/static/motion.css"),
            include_str!("../../workspace/src/orch_ui/static/widgets.css"),
        ]
        .join("\n")
    })
}

/// The worker, with the version of this relay build's page in its name: a new build replaces the kept frame.
fn app_sw() -> &'static str {
    static SW: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    SW.get_or_init(|| {
        let v = crate::util::sha256_hex(
            [include_str!("../web/app.html"), app_css(), app_js()]
                .concat()
                .as_bytes(),
        );
        include_str!("../web/sw.js").replace("__ORCH_BUILD__", &v[..16])
    })
}

pub fn app_file(ct: &'static str, body: &'static str) -> Response {
    (
        [
            (header::CONTENT_TYPE, ct),
            (header::CONTENT_SECURITY_POLICY, APP_CSP),
            (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
            (header::X_FRAME_OPTIONS, "DENY"),
            (header::REFERRER_POLICY, "no-referrer"),
            (header::CACHE_CONTROL, "no-store"),
        ],
        body,
    )
        .into_response()
}

/// The page a browser signs in on and works from: tickets, chat and question cards over the `/v1/phone/*` API.
/// The invitation code stays after `#` in the link, so it never reaches this route.
pub fn app_routes<S: Clone + Send + Sync + 'static>() -> Router<S> {
    let png = |b: &'static [u8]| {
        move || async move {
            (
                [
                    (header::CONTENT_TYPE, "image/png"),
                    (header::CACHE_CONTROL, "public, max-age=86400"),
                ],
                b,
            )
        }
    };
    Router::new()
        // ORCH-4249: the relay's sign-in page for people = the web app, whose home is "Your workspaces"
        .route("/login", get(crate::places::login))
        .route(
            "/app",
            get(|| async { app_file("text/html; charset=utf-8", include_str!("../web/app.html")) }),
        )
        .route(
            "/app/app.css",
            get(|| async { app_file("text/css; charset=utf-8", app_css()) }),
        )
        .route(
            "/app/app.js",
            get(|| async { app_file("text/javascript; charset=utf-8", app_js()) }),
        )
        .route(
            "/app/manifest.webmanifest",
            get(|| async { app_file("application/manifest+json", APP_MANIFEST) }),
        )
        // ORCH-4142: the worker's scope is /app (the page itself), one level above its own folder
        .route(
            "/app/sw.js",
            get(|| async {
                let mut r = app_file("text/javascript; charset=utf-8", app_sw());
                r.headers_mut().insert(
                    "service-worker-allowed",
                    axum::http::HeaderValue::from_static("/app"),
                );
                r
            }),
        )
        .route(
            "/app/icon-192.png",
            get(png(include_bytes!("../web/icon-192.png"))),
        )
        .route(
            "/app/icon-512.png",
            get(png(include_bytes!("../web/icon-512.png"))),
        )
        .route(
            "/app/icon-maskable-512.png",
            get(png(include_bytes!("../web/icon-maskable-512.png"))),
        )
}

/// The relay's orch logo (violet: dashboard green, publish blue, relay violet) as tab icon and iOS home-screen icon.
/// Served on the public and the admin listener.
pub fn icon_routes<S: Clone + Send + Sync + 'static>() -> Router<S> {
    let svg = || async {
        (
            [
                (header::CONTENT_TYPE, "image/svg+xml"),
                (header::CACHE_CONTROL, "public, max-age=86400"),
            ],
            include_str!("../web/favicon.svg"),
        )
    };
    let png = || async {
        (
            [
                (header::CONTENT_TYPE, "image/png"),
                (header::CACHE_CONTROL, "public, max-age=86400"),
            ],
            &include_bytes!("../web/apple-touch-icon.png")[..],
        )
    };
    Router::new()
        .route("/favicon.svg", get(svg))
        .route("/favicon.ico", get(svg))
        .route("/apple-touch-icon.png", get(png))
}

fn page(status: StatusCode) -> Response {
    (
        status,
        [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
        not_available(),
    )
        .into_response()
}

/// Unknown paths: the API answers JSON, everything else a friendly dark page.
pub(crate) async fn not_found_page(uri: axum::http::Uri) -> Response {
    if uri.path().starts_with("/v1/") {
        return not_found("No such route.").into_response();
    }
    page(StatusCode::NOT_FOUND)
}

/// What the relay already holds under the id of a message a workspace sends.
pub(crate) enum IdUse {
    Free,
    /// The same message of this workspace again.
    Same,
    /// Another sender's message.
    Other,
}

impl IdUse {
    /// ORCH-4843: said only after the message passed its own checks, so a workspace cannot probe which message ids
    /// exist by sending to nobody (phones: ORCH-3731).
    pub(crate) fn refuse_other(&self) -> Res<()> {
        match self {
            IdUse::Other => Err(conflict(ID_USED)),
            _ => Ok(()),
        }
    }
}

const ID_USED: &str = "This message id was already used for another message.";

/// `old` = digest and sender of the stored message with this id. This workspace's own id with other content is a
/// `409` at once: it says nothing the workspace does not know.
fn id_taken(old: Option<(String, String)>, digest: &str, me: &str) -> Res<IdUse> {
    match old {
        None => Ok(IdUse::Free),
        Some((d, f)) if f == me && d == digest => Ok(IdUse::Same),
        Some((_, f)) if f == me => Err(conflict(ID_USED)),
        Some(_) => Ok(IdUse::Other),
    }
}

async fn post_message(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Bytes,
) -> Res<(StatusCode, Json<Value>)> {
    let msg = parse_body(&body)?;
    let me = {
        // ORCH-4843: the minute's count and the room for messages, before anything is stored
        let c = app.db.lock().unwrap();
        let me = auth::workspace(&c, &h)?;
        crate::wslimits::count_send(&app, &me)?;
        crate::wslimits::messages_room(&app, &c, &me)?;
        me
    };
    let done = if msg["schema"] == crate::msgv2::SCHEMA_V2 {
        post_message_v2(app.clone(), h, msg).await
    } else {
        post_message_v1(app.clone(), h, msg).await
    };
    if matches!(done, Ok((StatusCode::CREATED, _))) {
        crate::wslimits::messages_stored(&app, &me, body.len() as u64);
    }
    done
}

/// `POST /v1/messages` with `orch.msg/1`.
async fn post_message_v1(
    app: AppState,
    h: HeaderMap,
    mut msg: Value,
) -> Res<(StatusCode, Json<Value>)> {
    rules::clean_ticket_key(&mut msg);
    let (stored, push, news) = {
        let c = app.db.lock().unwrap();
        let me = auth::workspace(&c, &h)?;
        if msg["from"].as_str() != Some(&me) {
            return Err(forbidden("`from` must be the authenticated workspace."));
        }
        // signed messages (ORCH-1201): the envelope is checked and taken out before the schema check
        let checked = crate::signgate::check(&c, &me, &mut msg)?;
        rules::validate_schema(&msg).map_err(invalid)?;
        rules::check_update_title(&msg).map_err(invalid)?;
        if !msg["body"]["live"].is_null() {
            return Err(invalid("Live words are no message: POST /v1/live-words."));
        }
        let id = msg["id"].as_str().unwrap_or("").to_string();
        let digest = sha256_hex(&serde_json::to_vec(&msg).unwrap());
        let old: Option<(String, String)> = c
            .query_row(
                "SELECT digest,from_addr FROM messages WHERE id=?1",
                [&id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        if matches!(checked, crate::signgate::Gate::Duplicate) {
            return Ok((StatusCode::OK, Json(json!({"id": id, "duplicate": true}))));
        }
        let taken = id_taken(old, &digest, &me)?;
        if matches!(taken, IdUse::Same) {
            return Ok((StatusCode::OK, Json(json!({"id": id, "duplicate": true}))));
        }
        // ORCH-3386: to a partner's workspace: the link decides, and the text waits in the partner's outbox
        if let Some(partner) =
            crate::fedlinks::send(&app, &c, &me, &msg, &checked, &digest, &taken)?
        {
            crate::fed::wake(&app, &partner);
            return Ok((StatusCode::CREATED, Json(json!({"id": id}))));
        }
        let mut stored = rules::authorize(&c, &app.key, &me, msg)?;
        taken.refuse_other()?;
        if let crate::signgate::Gate::Signed {
            envelope,
            digest: sd,
        } = checked
        {
            // stored as is and handed to the receiver unchanged (an extra field of the payload)
            stored["envelope"] = envelope;
            c.execute_batch("SAVEPOINT signed_insert")?;
            let r = store::insert_message(&c, &app.key, &stored, &digest)
                .and_then(|_| crate::signgate::mark(&c, &id, &sd));
            match r {
                Ok(()) => c.execute_batch("RELEASE signed_insert")?,
                Err(e) => {
                    let _ = c.execute_batch("ROLLBACK TO signed_insert; RELEASE signed_insert");
                    return Err(e.into());
                }
            }
        } else {
            store::insert_message(&c, &app.key, &stored, &digest)?;
        }
        if to_device(&stored) {
            store::note_phone_path(&c, &me, true); // ORCH-3183: an older workspace, not on the one feed
        }
        let news = crate::news::kept(crate::news::note(&c, &stored));
        let push = pushed(&stored);
        (stored, push, news)
    };
    app.notify.notify_waiters();
    if push {
        crate::phone::push_soon(&app, &stored).await;
    }
    push_news(&app, &news).await;
    Ok((StatusCode::CREATED, Json(json!({"id": stored["id"]}))))
}

/// A v1 text or question to a phone is pushed; a review question (body.review) is not: the "Ready for your review"
/// text was pushed.
fn pushed(stored: &Value) -> bool {
    let quiet_review = stored["type"] == "question" && stored["body"]["review"] == true;
    matches!(stored["type"].as_str(), Some("question" | "text"))
        && to_device(stored)
        && !quiet_review
}

/// The message is for the person's phones on the old path (`phones` or one phone), not the one feed.
fn to_device(stored: &Value) -> bool {
    let to = stored["to"].as_str().unwrap_or("");
    to == "phones" || to.starts_with("ph_")
}

/// `POST /v1/messages` with `schema: orch.msg/2` (message-standard.md): checked by msgv2, then stored as v2 for a
/// receiver that reads it, or translated and stored through the v1 rules for an older one (§7.3).
async fn post_message_v2(
    app: AppState,
    h: HeaderMap,
    mut msg: Value,
) -> Res<(StatusCode, Json<Value>)> {
    let (stored, push, news) = {
        let c = app.db.lock().unwrap();
        let me = auth::workspace(&c, &h)?;
        if msg["from"].as_str() != Some(&me) {
            return Err(forbidden("`from` must be the authenticated workspace."));
        }
        // ORCH-5809: the workspace's own copy of the push's words rides beside the message, never part of it
        let copy = msg.as_object_mut().and_then(|o| o.remove("push_envelope"));
        // with an envelope: checked like v1 and handed on (ORCH-2743, msgsig.md); with "envelopes only" on,
        // a message without one is refused as for v1
        let chk = crate::signgate::check_v2(&c, &me, &mut msg)?;
        let id = msg["id"].as_str().unwrap_or("").to_string();
        if chk.duplicate {
            return Ok((StatusCode::OK, Json(json!({"id": id, "duplicate": true}))));
        }
        let digest = sha256_hex(&serde_json::to_vec(&msg).unwrap());
        let old: Option<(String, String)> = c
            .query_row(
                "SELECT digest,from_addr FROM messages WHERE id=?1",
                [&id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        let taken = id_taken(old, &digest, &me)?;
        if matches!(taken, IdUse::Same) {
            return Ok((StatusCode::OK, Json(json!({"id": id, "duplicate": true}))));
        }
        // message-standard.md §12: to `person` or a group chat, stored once and fanned out (feed.rs)
        let to = msg["to"].as_str().unwrap_or("");
        if to == "person" || crate::fanout::is_chat(to) {
            let m = crate::feed::accept_ws(&c, &app.key, &me, msg, &digest, &chk, &taken)?;
            store::note_phone_path(&c, &me, false); // ORCH-3183: on the one feed
            if m.get("kept") == Some(&Value::Bool(true)) {
                drop(c);
                app.notify.notify_waiters();
                return Ok((StatusCode::OK, Json(m)));
            }
            // the person's phones are told (ORCH-2836): the summary only (§4.6); state is never pushed (§6.1).
            // Only a line the sender's devices show: a member's own line in a group chat goes to the host first
            // (fanout::reach) and is in no feed until the host sends it on.
            let mut news = crate::news::kept(crate::news::note(&c, &m));
            name_the_news(&mut news, &m, copy.as_ref());
            match crate::msgv2::push_form(&m).filter(|_| crate::feed::on_devices_of(&c, &id, &me)) {
                Some(mut q) => {
                    crate::msgv2::add_push_copy(&mut q, &m, copy.as_ref());
                    (q, true, news)
                }
                None => (m, false, news),
            }
        } else {
            match crate::msgv2::accept(&c, &app.key, &me, msg, json!({"by": "workspace"}))? {
                crate::msgv2::Out::V2(mut m) => {
                    taken.refuse_other()?;
                    chk.attach(&mut m);
                    // ORCH-3729: the row and its index lines go in together, or a retry is answered as a
                    // duplicate of a row that reaches nobody
                    let tx = c.unchecked_transaction()?;
                    chk.store(&tx, &app.key, &crate::msgv2::storage_row(&m), &digest)?;
                    crate::feed::after_old_store(&tx, &app.key, &m)?;
                    tx.commit()?;
                    if to_device(&m) {
                        store::note_phone_path(&c, &me, true); // ORCH-3183: v2, but not to `person`
                    }
                    // to phones that read v2: pushed with its summary only (§4.6); state is never pushed (§6.1)
                    let mut news = crate::news::kept(crate::news::note(&c, &m));
                    name_the_news(&mut news, &m, copy.as_ref());
                    match crate::msgv2::push_form(&m) {
                        Some(mut q) => {
                            crate::msgv2::add_push_copy(&mut q, &m, copy.as_ref());
                            (q, true, news)
                        }
                        None => (m, false, news),
                    }
                }
                crate::msgv2::Out::V1(v1) => {
                    rules::validate_schema(&v1).map_err(invalid)?;
                    rules::check_update_title(&v1).map_err(invalid)?;
                    let stored = rules::authorize(&c, &app.key, &me, v1)?;
                    taken.refuse_other()?;
                    chk.store(&c, &app.key, &stored, &digest)?; // a translation goes on without the envelope
                    if to_device(&stored) {
                        // ORCH-3183: to `phones` or one phone, as its v1 translation: the old path too
                        store::note_phone_path(&c, &me, true);
                    }
                    let news = crate::news::kept(crate::news::note(&c, &stored));
                    let push = pushed(&stored);
                    (stored, push, news)
                }
            }
        }
    };
    app.notify.notify_waiters();
    if push {
        crate::phone::push_soon(&app, &stored).await;
    }
    push_news(&app, &news).await;
    Ok((StatusCode::CREATED, Json(json!({"id": stored["id"]}))))
}

/// ORCH-6914: the news of a ticket whose newest line a member of its group wrote carry the workspace's own checked
/// names (writer, group). Only a ticket page's: the copy of a message holds its words, which are never news.
fn name_the_news(news: &mut [Value], m: &Value, copy: Option<&Value>) {
    if m["kind"] == "state" {
        for q in news {
            crate::msgv2::add_push_copy(q, m, copy);
        }
    }
}

/// The helper's new lines in tickets whose news are on, one push per person (news.rs).
async fn push_news(app: &AppState, news: &[Value]) {
    for q in news {
        crate::phone::push_soon(app, q).await;
    }
}

async fn inbox(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
) -> Res<Json<Value>> {
    let wait = q
        .get("wait")
        .and_then(|w| w.parse::<u64>().ok())
        .unwrap_or(0)
        .min(30);
    let limit = q
        .get("limit")
        .and_then(|w| w.parse::<i64>().ok())
        .unwrap_or(100)
        .clamp(1, 100);
    let after = q.get("after").and_then(|c| decode_cursor(c)).unwrap_or(0);
    let deadline = Instant::now() + Duration::from_secs(wait);
    loop {
        let notified = app.notify.notified();
        tokio::pin!(notified);
        notified.as_mut().enable();
        let (items, last) = {
            let c = app.db.lock().unwrap();
            let me = auth::workspace(&c, &h)?;
            // addressed to it, plus what the fan-out index hands its inbox (message-standard.md §12.2)
            let mut st = c.prepare(&format!(
                "SELECT {MSG_COLS} FROM messages WHERE seq IN (
                    SELECT seq FROM messages WHERE to_addr=?1 AND acked_at IS NULL AND seq>?2
                    UNION SELECT seq FROM fan_rows WHERE ws=?1 AND inbox=1 AND acked_at IS NULL AND seq>?2)
                 ORDER BY seq LIMIT ?3"
            ))?;
            let rows: Vec<store::Msg> = st
                .query_map(params![me, after, limit], msg_from_row)?
                .collect::<Result<_, _>>()?;
            // a full page goes on after its last row, also when some of it was held back
            let last = (rows.len() as i64 == limit)
                .then(|| rows.last().map(|m| m.seq))
                .flatten();
            (
                rows.iter()
                    // ORCH-3731: one the relay cannot open is held back, never handed out empty to be acked
                    .filter_map(|m| store::deliverable_json(&app.key, m))
                    .collect::<Vec<_>>(),
                last,
            )
        };
        if !items.is_empty() || last.is_some() || Instant::now() >= deadline {
            let next = if last.is_some() {
                last.map(encode_cursor)
            } else {
                None
            };
            return Ok(Json(json!({"items": items, "next": next})));
        }
        tokio::select! {
            _ = &mut notified => {}
            _ = tokio::time::sleep_until(deadline.into()) => {}
            // the relay stops: nothing yet, ask again after the restart
            _ = app.stopping() => return Ok(Json(json!({"items": [], "next": null}))),
        }
    }
}

async fn ack(State(app): State<AppState>, h: HeaderMap, body: Bytes) -> Res<StatusCode> {
    let v = parse_body(&body)?;
    let ids = v["ids"]
        .as_array()
        .ok_or_else(|| invalid("`ids` must be a list."))?;
    // ORCH-3730: a bounded list, written in one transaction (one commit, not two per id)
    if ids.len() > MAX_ACK {
        return Err(invalid(format!(
            "Acknowledge at most {MAX_ACK} messages at a time; send the rest in another call."
        )));
    }
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    let tx = c.unchecked_transaction()?;
    for id in ids.iter().filter_map(Value::as_str) {
        c.execute(
            "UPDATE messages SET acked_at=?3 WHERE id=?1 AND to_addr=?2 AND acked_at IS NULL",
            params![id, me, now()],
        )?;
        c.execute(
            "UPDATE fan_rows SET acked_at=?3 WHERE ws=?2 AND inbox=1 AND acked_at IS NULL
             AND seq=(SELECT seq FROM messages WHERE id=?1)",
            params![id, me, now()],
        )?;
    }
    tx.commit()?;
    Ok(StatusCode::NO_CONTENT)
}

/// Most message ids one `POST /v1/ack` takes (the inbox hands out at most 200 a page).
pub const MAX_ACK: usize = 500;

/// Workspace uploads held in memory at the same time (each up to 100 MB).
pub const UPLOADS_AT_ONCE: usize = 4;
/// A whole workspace upload at most this long (100 MB at about 110 KB/s).
const UPLOAD_TOTAL: std::time::Duration = std::time::Duration::from_secs(900);
static UPLOADS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(UPLOADS_AT_ONCE);
/// Inbox webhook uploads (outside callers) held in memory at the same time, for the whole relay: their own
/// small semaphore, so outside callers can never hold the slots of workspace uploads.
/// Inbox uploads held in memory at once, relay-wide. One workspace holds at most 2 (its share), so filling all needs
/// the secret addresses of three workspaces; a slow upload loses its slot by the upload time limits.
pub const INBOX_UPLOADS_AT_ONCE: usize = 6;
pub static INBOX_UPLOADS: tokio::sync::Semaphore =
    tokio::sync::Semaphore::const_new(INBOX_UPLOADS_AT_ONCE);
// ORCH-4009: uploads one workspace may have in flight (more are refused with 429 before the body is read) and
// the slowest average upload speed once past the grace time (else 408) are settings: `state::upload_limits_from_env`.

/// One of a workspace's uploads in flight; given back when the request ends, however it ends.
pub(crate) struct WsUpload {
    app: AppState,
    ws: String,
}

impl Drop for WsUpload {
    fn drop(&mut self) {
        let mut live = self
            .app
            .ws_uploads
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        if let Some(n) = live.get_mut(&self.ws) {
            *n -= 1;
            if *n == 0 {
                live.remove(&self.ws);
            }
        }
    }
}

/// ORCH-4009: a workspace gets only a share of the slots, so one trickling workspace cannot block the others.
/// Refused with 429 before a body byte is read.
pub(crate) fn take_share(app: &AppState, me: &str) -> Res<WsUpload> {
    let share = {
        let mut live = app.ws_uploads.lock().unwrap_or_else(|e| e.into_inner());
        let n = live.entry(me.to_string()).or_insert(0);
        if *n
            >= app
                .ws_uploads_per_workspace
                .load(std::sync::atomic::Ordering::Relaxed)
                .max(1)
        {
            return Err(ApiError {
                status: StatusCode::TOO_MANY_REQUESTS,
                code: "rate_limited",
                message: "Too many uploads at once. Try again when one has finished.".into(),
            });
        }
        *n += 1;
        WsUpload {
            app: app.clone(),
            ws: me.to_string(),
        }
    };
    Ok(share)
}

/// Wait for an upload slot, then stream the body into memory with a hard stop at `max` bytes (also without a
/// Content-Length), the idle, total and minimum-speed limits of a workspace upload. Returns the bytes and their sha256.
pub(crate) async fn read_capped(
    app: &AppState,
    slots: &'static tokio::sync::Semaphore,
    body: Body,
    max: usize,
    too_big: &str,
) -> Res<(Vec<u8>, String)> {
    // ORCH-3729: at most UPLOADS_AT_ONCE uploads are held in memory at a time; the others wait their turn.
    // A slot is waited for only so long, and a slow or stalled upload gives its slot back (idle and total limits).
    let _turn = tokio::time::timeout(app.upload_wait(), slots.acquire())
        .await
        .map_err(|_| ApiError {
            status: StatusCode::SERVICE_UNAVAILABLE,
            code: "busy",
            message: "The relay is busy. Try again in a moment.".into(),
        })?
        .map_err(internal)?;
    let started = std::time::Instant::now();
    let timeout = || ApiError {
        status: StatusCode::REQUEST_TIMEOUT,
        code: "request_timeout",
        message: "The upload was too slow or took too long. Try again.".into(),
    };
    // Stream the body; the cap is enforced while streaming. The buffer is sealed in place.
    let mut buf: Vec<u8> = Vec::new();
    let mut hasher = Sha256::new();
    let mut stream = body.into_data_stream();
    // bytes per second; 0 = no floor
    let min_bps = app
        .ws_upload_min_bps
        .load(std::sync::atomic::Ordering::Relaxed) as f64;
    loop {
        let left = UPLOAD_TOTAL.saturating_sub(started.elapsed());
        let mut wait = left.min(app.upload_idle());
        if min_bps > 0.0 {
            // ORCH-4009: the next bytes must come before the average falls below the minimum speed (checked on
            // the clock, not only when a chunk arrives, so a stalled upload cannot keep its slot until the idle
            // limit)
            let behind = app
                .upload_grace()
                .max(std::time::Duration::from_secs_f64(
                    buf.len() as f64 / min_bps,
                ))
                .saturating_sub(started.elapsed());
            wait = wait.min(behind);
        }
        let next = tokio::time::timeout(wait, stream.next())
            .await
            .map_err(|_| timeout())?;
        let Some(chunk) = next else { break };
        let chunk = chunk.map_err(|_| invalid("Upload was interrupted."))?;
        // ORCH-4009: too slow on average once past the grace time (a byte now and then): free the slot
        let age = started.elapsed();
        if min_bps > 0.0
            && age >= app.upload_grace()
            && ((buf.len() + chunk.len()) as f64) < min_bps * age.as_secs_f64()
        {
            return Err(timeout());
        }
        if buf.len() + chunk.len() > max {
            return Err(too_large(too_big));
        }
        hasher.update(&chunk);
        buf.extend_from_slice(&chunk);
    }
    Ok((buf, hex::encode(hasher.finalize())))
}

async fn post_blob(
    State(app): State<AppState>,
    h: HeaderMap,
    body: Body,
) -> Res<(StatusCode, Json<Value>)> {
    // Authenticate before reading a single body byte.
    let me = {
        let c = app.db.lock().unwrap();
        auth::workspace(&c, &h)?
    };
    let announced = h
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<usize>().ok());
    if announced.is_some_and(|n| n > MAX_BLOB) {
        return Err(too_large("Files can be at most 100 MB."));
    }
    crate::wslimits::count_send(&app, &me)?;
    {
        let c = app.db.lock().unwrap();
        crate::wslimits::files_room(&app, &c, &me, announced.unwrap_or(0) as u64)?;
    }
    let _share = take_share(&app, &me)?;
    let (buf, sha) = read_capped(
        &app,
        &UPLOADS,
        body,
        MAX_BLOB,
        "Files can be at most 100 MB.",
    )
    .await?;
    let mut buf = buf;
    let size = buf.len();
    // again with the real size: a body sent without its length was not counted above
    {
        let c = app.db.lock().unwrap();
        crate::wslimits::files_room(&app, &c, &me, size as u64)?;
    }
    let id = rand_id("b_", 16);
    crypto::seal_in_place(&app.key, &id, &mut buf);
    store_blob(&app.blob_path(&id), &buf)
        .await
        .map_err(internal)?;
    drop(buf);
    let stored = app.db.lock().unwrap().execute(
        "INSERT INTO blobs(id,uploader,size,sha256,created_at) VALUES(?1,?2,?3,?4,?5)",
        params![id, me, size as i64, sha, now()],
    );
    if let Err(e) = stored {
        // ORCH-3729: no row, no file (the purge lists blobs from the database and would never find it)
        let _ = tokio::fs::remove_file(app.blob_path(&id)).await;
        return Err(e.into());
    }
    Ok((
        StatusCode::CREATED,
        Json(json!({"blob_id": id, "size": size, "sha256": sha})),
    ))
}

/// Write a blob whole or not at all (ORCH-3988): into a `.part` file first, then renamed. A write that fails part-way
/// (a full disk) removes its part file, since the purge lists blobs from the database and would never find it.
pub(crate) async fn store_blob(path: &std::path::Path, buf: &[u8]) -> std::io::Result<()> {
    let part = path.with_extension("part");
    let r = match tokio::fs::write(&part, buf).await {
        Ok(()) => tokio::fs::rename(&part, path).await,
        Err(e) => Err(e),
    };
    if r.is_err() {
        let _ = tokio::fs::remove_file(&part).await;
    }
    r
}

async fn get_blob(
    State(app): State<AppState>,
    h: HeaderMap,
    Path(id): Path<String>,
) -> Res<Response> {
    let me = {
        let c = app.db.lock().unwrap();
        let me = auth::workspace(&c, &h)?;
        let ok: bool = c.query_row(
            "SELECT EXISTS(SELECT 1 FROM blobs WHERE id=?1 AND uploader=?2)
             OR EXISTS(SELECT 1 FROM messages WHERE blob_id=?1 AND type='file' AND to_addr=?2)
             OR EXISTS(SELECT 1 FROM phone_blobs pb JOIN messages m ON m.id=pb.msg_id JOIN blobs b ON b.id=pb.blob_id
               WHERE pb.blob_id=?1 AND m.type IN ('text','answer') AND m.to_addr=?2 AND b.uploader=m.from_addr)
             OR EXISTS(SELECT 1 FROM webhook_blobs wb JOIN messages m ON m.id=wb.msg_id JOIN blobs b ON b.id=wb.blob_id
               WHERE wb.blob_id=?1 AND m.type='webhook' AND m.to_addr=?2 AND b.uploader=m.from_addr)
             OR EXISTS(SELECT 1 FROM view_blobs v JOIN messages m ON m.id=v.msg_id JOIN blobs b ON b.id=v.blob_id
               WHERE v.blob_id=?1 AND m.type LIKE 'm2:%' AND b.uploader=m.from_addr
                 AND (m.to_addr=?2 OR EXISTS(SELECT 1 FROM fan_rows f WHERE f.seq=m.seq AND f.ws=?2 AND f.inbox=1)))",
            params![id, me],
            |r| r.get(0),
        )?;
        if !ok {
            return Err(not_found("No such file."));
        }
        me
    };
    let slot = crate::wslimits::download_slot(&app, &me).await?;
    let raw = tokio::fs::read(app.blob_path(&id))
        .await
        .map_err(|_| not_found("No such file."))?;
    let plain = crypto::open_in_place(&app.key, &id, raw)
        .ok_or_else(|| internal("blob does not decrypt"))?;
    // an Inbox file gives its room back; a mark that cannot be written never stops the download
    if let Err(e) = crate::webhooks::mark_fetched(&app.db.lock().unwrap(), &id, now()) {
        tracing::warn!("Inbox file {id} not marked as fetched: {e}");
    }
    let size = plain.len().to_string();
    Ok((
        [
            (header::CONTENT_TYPE, "application/octet-stream".to_string()),
            (header::X_CONTENT_TYPE_OPTIONS, "nosniff".to_string()),
            (header::CONTENT_DISPOSITION, "attachment".to_string()),
            (header::CONTENT_LENGTH, size),
        ],
        crate::wslimits::held_body(plain, slot),
    )
        .into_response())
}

async fn refresh(State(app): State<AppState>, h: HeaderMap) -> Res<Json<Value>> {
    let c = app.db.lock().unwrap();
    let me = auth::workspace(&c, &h)?;
    Ok(Json(crate::shared::snapshot(&c, &app.key, &me)?))
}

#[cfg(test)]
mod tests {
    use super::{frame_csp, store_blob};

    /// ORCH-4143: the viewer frame runs only its own script, in an origin of its own, inside the app only; a relay
    /// on a real address cannot make it reach this computer.
    #[test]
    fn the_viewer_frame_is_shut_in() {
        let c = frame_csp("https://relay.example.org");
        assert!(
            c.contains("sandbox allow-scripts") && !c.contains("allow-same-origin"),
            "{c}"
        );
        assert!(
            c.contains("script-src https://relay.example.org/app/frame.js;"),
            "{c}"
        );
        assert!(
            c.contains("frame-ancestors https://relay.example.org;"),
            "{c}"
        );
        assert!(
            c.contains("connect-src https:;") && !c.contains("127.0.0.1"),
            "{c}"
        );
        assert!(
            c.contains("form-action 'none'") && c.contains("frame-src 'none'"),
            "{c}"
        );
        let t = frame_csp("http://127.0.0.1:8080");
        assert!(t.contains("http://127.0.0.1:*"), "{t}");
    }

    /// ORCH-3988: a blob write that fails leaves no file behind (no part file, no blob).
    #[tokio::test]
    async fn a_failed_blob_write_leaves_no_file() {
        let d = tempfile::tempdir().unwrap();
        let ok = d.path().join("b_ok");
        store_blob(&ok, b"sealed").await.unwrap();
        assert_eq!(std::fs::read(&ok).unwrap(), b"sealed");
        // the last step fails (a folder sits at the blob's name): the written part is removed again
        let taken = d.path().join("b_taken");
        std::fs::create_dir(&taken).unwrap();
        std::fs::write(taken.join("x"), b"").unwrap();
        assert!(store_blob(&taken, b"sealed").await.is_err());
        assert!(!d.path().join("b_taken.part").exists());
        // the write itself fails (no folder): nothing is left
        let gone = d.path().join("missing").join("b_x");
        assert!(store_blob(&gone, b"sealed").await.is_err());
        let mut names: Vec<_> = std::fs::read_dir(d.path())
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .collect();
        names.sort();
        assert_eq!(names, ["b_ok", "b_taken"]);
    }
}
