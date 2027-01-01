//! The relay's own sign-in pages (contracts/relay-signin.md "Browser pages"): `/signin/<flow>` (name + password,
//! then the authenticator code or a recovery code, or an outside account), `/signin/setup` (a person sets up
//! with the link the admin made) and `/signin/oidc/back` (the outside provider sends the browser back).
//!
//! Every POST must come from the relay's own public origin (`Origin`). The step after the password (or after the
//! outside account) is bound to the browser that did it: a random value in an HttpOnly cookie, its hash kept with
//! the flow. Pages are plain HTML on the master styles (`/app/app.css`), no inline script or style, never cached,
//! never framed. The referrer goes only to the relay itself (`same-origin`): with `no-referrer` Chromium sends
//! `Origin: null` on the form POSTs and the Origin check above refuses every one.
use crate::api::parse_body;
use crate::error::*;
use crate::signin::{self as si, Flow};
use crate::signin_oidc as oidc;
use crate::state::AppState;
use crate::store;
use crate::util::*;
use axum::body::Bytes;
use axum::extract::{ConnectInfo, Path, Query, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use rusqlite::{params, Connection};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::net::{IpAddr, SocketAddr};

/// The browser binding of one sign-in starts with this; each sign-in has its own cookie (see `flow_cookie`), so a
/// second sign-in in another tab never replaces the first one's (ORCH-3785).
const COOKIE: &str = "orch_signin";
/// The browser binding of a finished setup link, for linking an outside account afterwards.
const LINK_COOKIE: &str = "orch_signin_link";
/// The known-browser cookie: set after a full sign-in, see `si::KNOWN_SECS`.
const KNOWN: &str = "orch_known";
const SHELL: &str = include_str!("../web/signin.html");
const SETUP: &str = include_str!("../web/signin-setup.html");
const SETUP_JS: &str = include_str!("../web/signin-setup.js");

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/signin/setup", get(setup_page))
        .route("/signin/setup.js", get(setup_js))
        .route("/signin/setup/start", post(setup_start))
        .route("/signin/setup/finish", post(setup_finish))
        .route("/signin/setup/with/:provider", post(link_begin))
        .route("/signin/oidc/back", get(oidc_back))
        .route("/signin/:flow", get(flow_page))
        .route("/signin/:flow/password", post(password_step))
        .route("/signin/:flow/code", post(code_step))
        .route("/signin/:flow/continue", post(continue_step))
        .route("/signin/:flow/with/:provider", get(oidc_begin))
}

// ---------- page helpers ----------

pub fn esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '&' => o.push_str("&amp;"),
            '<' => o.push_str("&lt;"),
            '>' => o.push_str("&gt;"),
            '"' => o.push_str("&quot;"),
            '\'' => o.push_str("&#39;"),
            _ => o.push(ch),
        }
    }
    o
}

fn csp(form_to: Option<&str>) -> String {
    let extra = form_to.map(|o| format!(" {o}")).unwrap_or_default();
    format!(
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; \
         font-src 'self'; form-action 'self'{extra}; frame-ancestors 'none'; base-uri 'none'"
    )
}

fn secure(mut r: Response, form_to: Option<&str>, cookie: Option<String>) -> Response {
    let h = r.headers_mut();
    if let Ok(v) = HeaderValue::from_str(&csp(form_to)) {
        h.insert(header::CONTENT_SECURITY_POLICY, v);
    }
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    h.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("same-origin"),
    );
    h.insert(header::X_FRAME_OPTIONS, HeaderValue::from_static("DENY"));
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    if let Some(c) = cookie.and_then(|c| HeaderValue::from_str(&c).ok()) {
        h.append(header::SET_COOKIE, c);
    }
    r
}

fn html(status: StatusCode, title: &str, body: &str) -> Response {
    let page = SHELL
        .replace("{{title}}", &esc(title))
        .replace("{{body}}", body);
    (
        status,
        [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
        page,
    )
        .into_response()
}

/// A page with one line and nothing to fill in (an end, a refusal, a done).
fn message(status: StatusCode, title: &str, line: &str) -> Response {
    secure(
        html(
            status,
            title,
            &format!("<p class=\"door-text\">{}</p>", esc(line)),
        ),
        None,
        None,
    )
}

fn ended() -> Response {
    message(
        StatusCode::GONE,
        "This sign-in has ended",
        "Go back to your workspace and choose Sign in again.",
    )
}

/// The end page of one sign-in: the web app's own has a button back to /app (ORCH-4938).
fn ended_flow(c: &Connection, flow: &str) -> Response {
    if !si::is_app_flow(c, flow) {
        return ended();
    }
    secure(
        html(
            StatusCode::GONE,
            "This sign-in has ended",
            "<a class=\"btn primary lg\" href=\"/app\">Sign in again</a>",
        ),
        None,
        None,
    )
}

fn see_other(to: &str, form_to: Option<&str>, cookie: Option<String>) -> Response {
    let mut r = StatusCode::SEE_OTHER.into_response();
    if let Ok(v) = HeaderValue::from_str(to) {
        r.headers_mut().insert(header::LOCATION, v);
    }
    secure(r, form_to, cookie)
}

fn origin_of(u: &str) -> Option<String> {
    // a Mac's sign-in goes back to Companion's own scheme (ORCH-4450): CSP names the scheme, not an origin
    if u.starts_with(crate::mac::CALLBACK_SCHEME) {
        return Some(crate::mac::CALLBACK_SCHEME.to_string());
    }
    if u.starts_with(crate::phonesignin::CALLBACK) {
        return Some(crate::phonesignin::CALLBACK_SCHEME.to_string());
    }
    url::Url::parse(u)
        .ok()
        .map(|u| u.origin().ascii_serialization())
}

/// The device name of a phone's sign-in flow (ORCH-6954), or None for any other flow.
fn phone_flow(c: &Connection, f: &Flow) -> Option<String> {
    if f.workspace != crate::phonesignin::PHONE_FLOW {
        return None;
    }
    c.query_row("SELECT name FROM phone_flows WHERE flow=?1", [&f.id], |r| {
        r.get(0)
    })
    .ok()
    .or_else(|| Some("this phone".into()))
}

/// The device name of a Mac's sign-in flow (ORCH-4450), or None for any other flow.
fn mac_flow(c: &Connection, f: &Flow) -> Option<String> {
    if f.workspace != crate::mac::MAC_FLOW {
        return None;
    }
    c.query_row(
        "SELECT name FROM computer_flows WHERE flow=?1",
        [&f.id],
        |r| r.get(0),
    )
    .ok()
    .or_else(|| Some("this Mac".into()))
}

fn host_of(u: &str) -> String {
    url::Url::parse(u)
        .ok()
        .and_then(|u| {
            u.host_str()
                .map(|h| u.port().map_or(h.to_string(), |p| format!("{h}:{p}")))
        })
        .unwrap_or_default()
}

/// The relay's name on the pages: its host.
fn relay_name(app: &AppState) -> String {
    host_of(&app.cfg.public_url)
}

fn same_origin(app: &AppState, h: &HeaderMap) -> bool {
    h.get(header::ORIGIN).and_then(|v| v.to_str().ok()) == Some(app.cfg.public_url.as_str())
}

/// The cookie name of one sign-in: a short hash of its flow id, so the name holds only safe characters.
fn flow_cookie(flow: &str) -> String {
    format!("{COOKIE}_f{}", &sha256_hex(flow.as_bytes())[..16])
}

fn cookie_named(h: &HeaderMap, name: &str) -> Option<String> {
    h.get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(';'))
        .find_map(|p| {
            p.trim()
                .strip_prefix(&format!("{name}="))
                .map(str::to_string)
        })
        .filter(|v| !v.is_empty())
}

fn cookie_matches(h: &HeaderMap, name: &str, want: Option<&str>) -> bool {
    match (cookie_named(h, name), want) {
        (Some(v), Some(w)) => ct_eq(&token_hash(&v), w),
        _ => false,
    }
}

/// A new browser binding in the cookie `name`: (cookie header, hash to keep).
fn new_binding(name: &str) -> (String, String) {
    let v = rand_token("", 32);
    (
        format!("{name}={v}; Path=/signin; HttpOnly; Secure; SameSite=Lax; Max-Age=900"),
        token_hash(&v),
    )
}

/// The client's address: the socket peer; when the peer is this machine (the reverse proxy), the right-most
/// `X-Forwarded-For` entry (the one the proxy added).
pub fn client_addr(peer: Option<SocketAddr>, h: &HeaderMap) -> String {
    match peer {
        Some(p) if p.ip().is_loopback() => h
            .get_all("x-forwarded-for")
            .iter()
            .filter_map(|v| v.to_str().ok())
            .flat_map(|v| v.split(','))
            .next_back()
            .and_then(|s| s.trim().parse::<IpAddr>().ok())
            .unwrap_or(p.ip())
            .to_string(),
        Some(p) => p.ip().to_string(),
        None => "unknown".into(),
    }
}

fn form(body: &Bytes) -> HashMap<String, String> {
    url::form_urlencoded::parse(body).into_owned().collect()
}

fn refused_origin() -> Response {
    message(
        StatusCode::FORBIDDEN,
        "This form came from another page",
        "Open the sign-in from your workspace again.",
    )
}

fn too_many_here() -> &'static str {
    "Too many tries from this network. Wait an hour, then try again."
}

const WAIT: &str = "Too many wrong tries. Wait 15 minutes, then try again.";
const WRONG_PASSWORD: &str = "Name or password is wrong. Check both and try again.";
const WRONG_CODE: &str =
    "That code is not right. Use the newest code in your app, or one of your recovery codes.";

// ---------- sign-in pages ----------

fn start_page(
    app: &AppState,
    c: &Connection,
    f: &Flow,
    name: &str,
    error: Option<&str>,
    status: StatusCode,
) -> Response {
    let mac = mac_flow(c, f);
    let phone = phone_flow(c, f);
    let ws = if f.workspace == crate::webapp::APP_FLOW {
        "the orch web app".to_string()
    } else if mac.is_some() || phone.is_some() {
        String::new()
    } else {
        store::ws_name(c, &f.workspace).unwrap_or_else(|| "your workspace".into())
    };
    let err = error.map_or(String::new(), |e| {
        format!(
            "<p class=\"door-error\" id=\"si-err\" role=\"alert\">{}</p>",
            esc(e)
        )
    });
    let invalid = if error.is_some() {
        " aria-invalid=\"true\" aria-describedby=\"si-err\""
    } else {
        ""
    };
    let providers: String = oidc::providers(&app.cfg)
        .iter()
        .map(|p| {
            format!(
                "<a class=\"btn outline\" href=\"/signin/{}/with/{}\">Sign in with {}</a>",
                esc(&f.id),
                esc(&p.id),
                esc(&p.name)
            )
        })
        .collect();
    let others = if providers.is_empty() {
        String::new()
    } else {
        format!("<p class=\"meta door-center\">or</p>{providers}")
    };
    let lead = match &mac {
        // ORCH-6954: say plainly that a new phone gets in; the name is the phone's own word
        None if phone.is_some() => format!(
            "<p class=\"door-text\">Sign in to add the phone <strong>{}</strong>. It can then answer for you in your workspaces.</p>",
            esc(phone.as_deref().unwrap_or_default())
        ),
        // ORCH-4450: Companion's own sign-in window; it goes back to Companion, not to a web address
        Some(name) => format!(
            "<p class=\"door-text\">Sign in to use <strong>{}</strong> with orch. Then you go back to orch Companion.</p>",
            esc(name)
        ),
        None => format!(
            "<p class=\"door-text\">Sign in to <strong>{}</strong>. Then you go back to {}.</p>",
            esc(&ws),
            esc(&host_of(&f.return_to))
        ),
    };
    let body = format!(
        "{lead}\
         <form class=\"door-card\" method=\"post\" action=\"/signin/{flow}/password\">\
         <div class=\"field\"><label for=\"si-name\">Name</label><input class=\"input\" id=\"si-name\" name=\"name\" autocomplete=\"username\" required value=\"{name}\"{invalid}></div>\
         <div class=\"field\"><label for=\"si-pw\">Password</label><input class=\"input\" id=\"si-pw\" name=\"password\" type=\"password\" autocomplete=\"current-password\" required{invalid}></div>\
         {err}<button class=\"btn primary\" type=\"submit\">Sign in</button>{others}</form>",
        flow = esc(&f.id),
        name = esc(name),
    );
    secure(
        html(status, &format!("Sign in with {}", relay_name(app)), &body),
        None,
        None,
    )
}

fn code_page(
    app: &AppState,
    c: &Connection,
    f: &Flow,
    error: Option<&str>,
    status: StatusCode,
) -> Response {
    let who = f
        .person
        .as_deref()
        .and_then(|p| {
            c.query_row("SELECT name FROM people WHERE id=?1", [p], |r| {
                r.get::<_, String>(0)
            })
            .ok()
        })
        .unwrap_or_default();
    let err = error.map_or(String::new(), |e| {
        format!(
            "<p class=\"door-error\" id=\"si-err\" role=\"alert\">{}</p>",
            esc(e)
        )
    });
    let invalid = if error.is_some() {
        " aria-invalid=\"true\" aria-describedby=\"si-err\""
    } else {
        ""
    };
    let body = format!(
        "<form class=\"door-card\" method=\"post\" action=\"/signin/{flow}/code\">\
         <div class=\"door-who\"><strong class=\"grow truncate\">{who}</strong></div>\
         <div class=\"field\"><label for=\"si-code\">Code from your authenticator app</label><input class=\"input door-code\" id=\"si-code\" name=\"code\" inputmode=\"numeric\" autocomplete=\"one-time-code\" required autofocus{invalid}></div>\
         {err}<button class=\"btn primary\" type=\"submit\">Sign in</button>\
         <p class=\"meta door-center\">Lost your phone? Type one of your recovery codes instead.</p></form>",
        flow = esc(&f.id),
        who = esc(&who),
    );
    secure(
        html(status, &format!("Sign in with {}", relay_name(app)), &body),
        origin_of(&f.return_to).as_deref(),
        None,
    )
}

async fn flow_page(
    State(app): State<AppState>,
    Path(flow): Path<String>,
    Query(q): Query<HashMap<String, String>>,
    h: HeaderMap,
) -> Response {
    let c = app.db.lock().unwrap();
    let Ok(Some(f)) = si::open_flow(&c, &flow) else {
        return ended_flow(&c, &flow);
    };
    if f.step == "code" && cookie_matches(&h, &flow_cookie(&f.id), f.browser_hash.as_deref()) {
        return code_page(&app, &c, &f, None, StatusCode::OK);
    }
    if q.get("other").map(String::as_str) != Some("1") {
        if let Some(person) = may_continue(&c, &f, &h) {
            return continue_page(&app, &c, &f, &person);
        }
    }
    start_page(&app, &c, &f, "", None, StatusCode::OK)
}

// ---------- one-click continue (ORCH-4249) ----------

/// The person who may continue this flow with one click: this browser holds a live web-app session of theirs with
/// an authenticator code from the last 7 days (`webapp::continue_of`), the flow is a workspace's (not the web
/// app's own), it has not passed the password step, it goes back exactly to one of the workspace's dashboard addresses
/// (never 127.0.0.1: a code sent to "this computer" would land on whatever runs there), and the person has a right
/// on that workspace.
fn may_continue(c: &Connection, f: &Flow, h: &HeaderMap) -> Option<String> {
    if f.workspace == crate::webapp::APP_FLOW
        || f.workspace == crate::mac::MAC_FLOW
        || f.workspace == crate::phonesignin::PHONE_FLOW
        || f.step == "code"
    {
        return None;
    }
    let back = url::Url::parse(&f.return_to).ok()?;
    if !si::is_dashboard(c, &f.workspace, &back).ok()? {
        return None;
    }
    let (person, _dev) = crate::webapp::continue_of(c, h).ok().flatten()?;
    si::right_of(c, &person, &f.workspace).ok().flatten()?;
    Some(person)
}

fn continue_page(app: &AppState, c: &Connection, f: &Flow, person: &str) -> Response {
    let ws = store::ws_name(c, &f.workspace).unwrap_or_else(|| "your workspace".into());
    let who: String = c
        .query_row("SELECT name FROM people WHERE id=?1", [person], |r| {
            r.get(0)
        })
        .unwrap_or_default();
    let body = format!(
        "<form class=\"door-card door-continue\" method=\"post\" action=\"/signin/{flow}/continue\">\
         <p class=\"door-continue-ws\"><strong>{ws}</strong><span class=\"door-key\">{host}</span></p>\
         <button class=\"btn primary lg\" type=\"submit\">Continue as {who}</button>\
         <a class=\"btn ghost sm door-quiet\" href=\"/signin/{flow}?other=1\">Use another account</a></form>",
        flow = esc(&f.id),
        ws = esc(&ws),
        host = esc(&host_of(&f.return_to)),
        who = esc(&who),
    );
    secure(
        html(
            StatusCode::OK,
            &format!("Sign in with {}", relay_name(app)),
            &body,
        ),
        // the form's answer sends the browser on to the dashboard: CSP form-action must allow that address
        origin_of(&f.return_to).as_deref(),
        None,
    )
}

/// `POST /signin/<flow>/continue`: the click on "Continue as <name>" (same origin only; everything checked again).
async fn continue_step(
    State(app): State<AppState>,
    Path(flow): Path<String>,
    h: HeaderMap,
) -> Response {
    if !same_origin(&app, &h) {
        return refused_origin();
    }
    let c = app.db.lock().unwrap();
    let Ok(Some(fl)) = si::open_flow(&c, &flow) else {
        return ended_flow(&c, &flow);
    };
    let Some(person) = may_continue(&c, &fl, &h) else {
        return see_other(&format!("/signin/{}?other=1", fl.id), None, None);
    };
    let (pname, ws) = (
        c.query_row("SELECT name FROM people WHERE id=?1", [&person], |r| {
            r.get::<_, String>(0)
        })
        .unwrap_or_default(),
        store::ws_name(&c, &fl.workspace).unwrap_or_default(),
    );
    crate::webapp::history(
        &c,
        "signin_continue",
        &pname,
        &format!("{pname} continued to {ws} with one click"),
    );
    done(
        &c,
        &fl,
        &person,
        // not "otp": the code was typed in this browser up to 7 days ago, not now
        &["web".to_string()],
        &h,
    )
}

async fn password_step(
    State(app): State<AppState>,
    Path(flow): Path<String>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
    body: Bytes,
) -> Response {
    if !same_origin(&app, &h) {
        return refused_origin();
    }
    let addr = client_addr(peer.map(|p| p.0), &h);
    let f = form(&body);
    let typed = f.get("name").cloned().unwrap_or_default();
    let pw = f.get("password").cloned().unwrap_or_default();
    // read what the check needs and count the try before it is checked (parallel tries cannot pass the
    // limits), then let go of the database while argon2 runs
    let (person, hash, reserved) = {
        let c = app.db.lock().unwrap();
        let Ok(Some(fl)) = si::open_flow(&c, &flow) else {
            return ended_flow(&c, &flow);
        };
        if si::addr_blocked(&c, &addr) {
            return start_page(
                &app,
                &c,
                &fl,
                &typed,
                Some(too_many_here()),
                StatusCode::TOO_MANY_REQUESTS,
            );
        }
        let person = si::person_by_name(&c, &typed).ok().flatten();
        let hash: Option<String> = person.as_deref().and_then(|p| {
            c.query_row(
                "SELECT pw_hash FROM people WHERE id=?1 AND totp IS NOT NULL",
                [p],
                |r| r.get(0),
            )
            .ok()
            .flatten()
        });
        let key = si::person_key(person.as_deref(), &typed);
        // a browser this person used to sign in before counts its own wrong tries: strangers who used up the
        // person's count do not lock it out (its wrong tries still count for the person too)
        let bkey = match (person.as_deref(), cookie_named(&h, KNOWN)) {
            (Some(p), Some(v)) if si::known_browser(&c, &token_hash(&v), p) => {
                Some(si::browser_key(p, &token_hash(&v)))
            }
            _ => None,
        };
        if si::person_blocked(&c, bkey.as_deref().unwrap_or(&key)) {
            return start_page(
                &app,
                &c,
                &fl,
                &typed,
                Some(WAIT),
                StatusCode::TOO_MANY_REQUESTS,
            );
        }
        let reserved = (
            si::reserve(&c, &key),
            si::reserve(&c, &si::addr_key(&addr)),
            bkey.as_deref().and_then(|k| si::reserve(&c, k)),
        );
        (person, hash, reserved)
    };
    // same work for every answer: one argon2 check (against a dummy hash for an unknown name)
    // a password longer than any that can be set never matches (still the same work)
    let too_long = pw.chars().count() > si::MAX_PASSWORD;
    let pw: String = pw.chars().take(si::MAX_PASSWORD).collect();
    let ok = si::verify_password_async(hash, pw).await && !too_long;
    let c = app.db.lock().unwrap();
    let Ok(Some(fl)) = si::open_flow(&c, &flow) else {
        return ended_flow(&c, &flow);
    };
    let (true, Some(p)) = (ok, person) else {
        // the reserved rows stay: they are this wrong try
        return start_page(
            &app,
            &c,
            &fl,
            &typed,
            Some(WRONG_PASSWORD),
            StatusCode::UNAUTHORIZED,
        );
    };
    // a right password: the try it reserved does not count
    si::unreserve(&c, reserved.0);
    si::unreserve(&c, reserved.1);
    si::unreserve(&c, reserved.2);
    let (set, hash) = new_binding(&flow_cookie(&fl.id));
    let n = c
        .execute(
            "UPDATE signin_flows SET step='code', person=?2, browser_hash=?3, amr=?4 WHERE id=?1 AND step!='done'",
            params![fl.id, p, hash, r#"["pwd"]"#],
        )
        .unwrap_or(0);
    if n != 1 {
        return ended_flow(&c, &fl.id);
    }
    see_other(&format!("/signin/{}", fl.id), None, Some(set))
}

async fn code_step(
    State(app): State<AppState>,
    Path(flow): Path<String>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
    body: Bytes,
) -> Response {
    if !same_origin(&app, &h) {
        return refused_origin();
    }
    let addr = client_addr(peer.map(|p| p.0), &h);
    let typed = form(&body).get("code").cloned().unwrap_or_default();
    let c = app.db.lock().unwrap();
    let Ok(Some(fl)) = si::open_flow(&c, &flow) else {
        return ended_flow(&c, &flow);
    };
    let (Some(person), true) = (fl.person.clone(), fl.step == "code") else {
        return start_page(&app, &c, &fl, "", None, StatusCode::OK);
    };
    if !cookie_matches(&h, &flow_cookie(&fl.id), fl.browser_hash.as_deref()) {
        return message(
            StatusCode::FORBIDDEN,
            "This sign-in started in another browser",
            "Go back to your workspace and choose Sign in again in this browser.",
        );
    }
    if si::addr_blocked(&c, &addr) {
        return code_page(
            &app,
            &c,
            &fl,
            Some(too_many_here()),
            StatusCode::TOO_MANY_REQUESTS,
        );
    }
    let key = si::code_key(&person);
    if si::person_blocked(&c, &key) {
        return code_page(&app, &c, &fl, Some(WAIT), StatusCode::TOO_MANY_REQUESTS);
    }
    if !si::check_second(&c, &app.key, &person, &typed).unwrap_or(false) {
        si::fail(&c, &key);
        si::fail(&c, &si::addr_key(&addr));
        return code_page(&app, &c, &fl, Some(WRONG_CODE), StatusCode::UNAUTHORIZED);
    }
    si::clear_failures(&c, &key);
    let mut amr = fl.amr.clone();
    amr.push("otp".into());
    done(&c, &fl, &person, &amr, &h)
}

fn has_authenticator(c: &Connection, person: &str) -> bool {
    c.query_row(
        "SELECT totp IS NOT NULL FROM people WHERE id=?1",
        [person],
        |r| r.get(0),
    )
    .unwrap_or(false)
}

fn no_authenticator() -> Response {
    message(
        StatusCode::FORBIDDEN,
        "Set up your authenticator first",
        "A Mac signs in only with a code from your authenticator app. Ask your relay admin for a new setup link.",
    )
}

/// Hand the browser back to the workspace with its one-time code, or say why not.
fn done(c: &Connection, fl: &Flow, person: &str, amr: &[String], h: &HeaderMap) -> Response {
    match si::finish(c, fl, person, amr) {
        Ok(Ok(to)) => {
            let v = rand_token("", 32);
            let old = cookie_named(h, KNOWN).map(|o| token_hash(&o));
            si::remember_browser(c, old.as_deref(), &token_hash(&v), person);
            let set = format!(
                "{KNOWN}={v}; Path=/signin; HttpOnly; Secure; SameSite=Lax; Max-Age={}",
                si::KNOWN_SECS
            );
            see_other(&to, origin_of(&fl.return_to).as_deref(), Some(set))
        }
        Ok(Err(line)) => message(StatusCode::FORBIDDEN, "You cannot sign in here", &line),
        Err(_) => message(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Something went wrong",
            "Go back to your workspace and choose Sign in again.",
        ),
    }
}

// ---------- outside accounts ----------

fn provider_trouble(name: &str) -> Response {
    message(
        StatusCode::BAD_GATEWAY,
        "The sign-in did not work",
        &format!("{name} could not be reached or refused it. Try again, or sign in with your name and password."),
    )
}

async fn oidc_begin(
    State(app): State<AppState>,
    Path((flow, provider)): Path<(String, String)>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
) -> Response {
    let addr = client_addr(peer.map(|p| p.0), &h);
    let Some(p) = oidc::provider(&app.cfg, &provider) else {
        return message(
            StatusCode::NOT_FOUND,
            "This way to sign in is not here",
            "Go back and sign in with your name and password.",
        );
    };
    // the flow id in the address names the cookie; it is used only when that flow is found below
    let (set, hash) = new_binding(&flow_cookie(&flow));
    {
        let c = app.db.lock().unwrap();
        let Ok(Some(fl)) = si::open_flow(&c, &flow) else {
            return ended_flow(&c, &flow);
        };
        if si::addr_blocked(&c, &addr) {
            return message(
                StatusCode::TOO_MANY_REQUESTS,
                "Too many tries",
                too_many_here(),
            );
        }
        // a new start in this browser: what an earlier step left on the flow no longer counts
        let _ = c.execute(
            "UPDATE signin_flows SET step='start', person=NULL, amr=NULL, browser_hash=?2 WHERE id=?1 AND step!='done'",
            params![fl.id, hash],
        );
    }
    match oidc::begin(&app, &p, "signin", &flow, &hash).await {
        Ok(url) => see_other(&url, None, Some(set)),
        Err(e) => {
            tracing::warn!("sign-in with {}: {e}", p.id);
            provider_trouble(&p.name)
        }
    }
}

/// After setup, the setup page asks (POST, same origin) where to send the browser to link an outside account:
/// `{url}` of the provider. A POST, so another site cannot start it.
async fn link_begin(
    State(app): State<AppState>,
    Path(provider): Path<String>,
    h: HeaderMap,
) -> Response {
    if !same_origin(&app, &h) {
        return api_err(forbidden("Open the setup link again."));
    }
    let Some(p) = oidc::provider(&app.cfg, &provider) else {
        return api_err(not_found(
            "This way to sign in is not here. You are set up: sign in with your name and password.",
        ));
    };
    let person: Option<String> = cookie_named(&h, LINK_COOKIE).and_then(|v| {
        let c = app.db.lock().unwrap();
        c.query_row(
            "SELECT id FROM people WHERE link_hash=?1 AND link_exp>?2",
            params![token_hash(&v), now()],
            |r| r.get(0),
        )
        .ok()
    });
    let (Some(person), Some(v)) = (person, cookie_named(&h, LINK_COOKIE)) else {
        return api_err(forbidden(
            "This step has ended. To add an outside account, ask your relay admin for a new setup link.",
        ));
    };
    match oidc::begin(&app, &p, "link", &person, &token_hash(&v)).await {
        Ok(url) => json_secure(StatusCode::OK, json!({ "url": url }), None),
        Err(e) => {
            tracing::warn!("link with {}: {e}", p.id);
            api_err(ApiError {
                status: StatusCode::BAD_GATEWAY,
                code: "provider_trouble",
                message: format!(
                    "{} could not be reached or refused it. Try again later, or sign in with your name and password.",
                    p.name
                ),
            })
        }
    }
}

async fn oidc_back(
    State(app): State<AppState>,
    Query(q): Query<HashMap<String, String>>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
) -> Response {
    let addr = client_addr(peer.map(|p| p.0), &h);
    let pending = {
        let c = app.db.lock().unwrap();
        if si::addr_blocked(&c, &addr) {
            return message(
                StatusCode::TOO_MANY_REQUESTS,
                "Too many tries",
                too_many_here(),
            );
        }
        q.get("state").and_then(|s| oidc::take(&c, &app.key, s))
    };
    let Some(pending) = pending else {
        return ended();
    };
    // a sign-in has its own cookie, a link from setup the setup's
    let name = match pending.kind.as_str() {
        "link" => LINK_COOKIE.to_string(),
        "signin" => flow_cookie(&pending.target),
        _ => return ended(),
    };
    if !ct_eq(
        &cookie_named(&h, &name)
            .map(|v| token_hash(&v))
            .unwrap_or_default(),
        &pending.browser_hash,
    ) {
        return message(
            StatusCode::FORBIDDEN,
            "This sign-in started in another browser",
            "Go back to your workspace and choose Sign in again in this browser.",
        );
    }
    let Some(p) = oidc::provider(&app.cfg, &pending.provider) else {
        return ended();
    };
    let Some(code) = q.get("code").filter(|_| !q.contains_key("error")) else {
        return message(
            StatusCode::FORBIDDEN,
            "The sign-in was cancelled",
            &format!(
                "{} did not let you in. Try again, or sign in with your name and password.",
                p.name
            ),
        );
    };
    let (issuer, subject) = match oidc::complete(&app, &p, &pending, code).await {
        Ok(x) => x,
        Err(e) => {
            // ORCH-3731: trouble at the provider is not a wrong try of the person: only a refused code or a token
            // that does not check counts against their address
            tracing::warn!("sign-in with {}: {e}", p.id);
            if matches!(e, oidc::Failed::Check(_)) {
                let c = app.db.lock().unwrap();
                si::fail(&c, &si::addr_key(&addr));
            }
            return provider_trouble(&p.name);
        }
    };
    let c = app.db.lock().unwrap();
    if pending.kind == "link" {
        return link_done(&c, &pending, &p, &issuer, &subject);
    }
    let Ok(Some(fl)) = si::open_flow(&c, &pending.target) else {
        return ended_flow(&c, &pending.target);
    };
    let Some(person) = oidc::linked_person(&c, &issuer, &subject).ok().flatten() else {
        si::fail(&c, &si::addr_key(&addr));
        return message(
            StatusCode::FORBIDDEN,
            "You cannot sign in here",
            "This account is not linked to anyone here. Ask your relay admin.",
        );
    };
    let amr = vec![format!("oidc:{}", p.id)];
    // a Mac or a phone always needs the relay's own code after an outside account (ORCH-4450)
    let is_mac =
        fl.workspace == crate::mac::MAC_FLOW || fl.workspace == crate::phonesignin::PHONE_FLOW;
    if p.second_factor && !is_mac {
        return done(&c, &fl, &person, &amr, &h);
    }
    if is_mac && !has_authenticator(&c, &person) {
        return no_authenticator();
    }
    // the relay's own code next, in this browser (the binding made when the outside sign-in started)
    let n = c
        .execute(
            "UPDATE signin_flows SET step='code', person=?2, amr=?3, browser_hash=?4 WHERE id=?1 AND step!='done'",
            params![fl.id, person, serde_json::to_string(&amr).unwrap(), pending.browser_hash],
        )
        .unwrap_or(0);
    if n != 1 {
        return ended_flow(&c, &fl.id);
    }
    see_other(&format!("/signin/{}", fl.id), None, None)
}

fn link_done(
    c: &Connection,
    pending: &oidc::Pending,
    p: &oidc::Provider,
    issuer: &str,
    subject: &str,
) -> Response {
    // the setup step is still open, in this browser
    let ok: bool = c
        .query_row(
            "SELECT COUNT(*)>0 FROM people WHERE id=?1 AND link_hash=?2 AND link_exp>?3",
            params![pending.target, pending.browser_hash, now()],
            |r| r.get(0),
        )
        .unwrap_or(false);
    if !ok {
        return message(
            StatusCode::FORBIDDEN,
            "This step has ended",
            "To add an outside account, ask your relay admin for a new setup link.",
        );
    }
    match oidc::linked_person(c, issuer, subject) {
        Ok(Some(other)) if other != pending.target => {
            return message(
                StatusCode::CONFLICT,
                "This account is already in use",
                "It is linked to someone else here. Ask your relay admin.",
            )
        }
        Ok(_) => {}
        Err(_) => return ended(),
    }
    let r = c.execute(
        "INSERT INTO person_links(issuer,subject,person,provider,created_at) VALUES(?1,?2,?3,?4,?5)
         ON CONFLICT(issuer,subject) DO UPDATE SET provider=excluded.provider WHERE person=excluded.person",
        params![issuer, subject, pending.target, p.id, now()],
    );
    if r.is_err() {
        return ended();
    }
    message(
        StatusCode::OK,
        "Done",
        &format!(
            "You can now also sign in with {}. You can close this page.",
            p.name
        ),
    )
}

// ---------- setup ----------

async fn setup_page() -> Response {
    secure(
        ([(header::CONTENT_TYPE, "text/html; charset=utf-8")], SETUP).into_response(),
        None,
        None,
    )
}

async fn setup_js() -> Response {
    secure(
        (
            [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
            SETUP_JS,
        )
            .into_response(),
        None,
        None,
    )
}

fn json_secure(status: StatusCode, v: Value, cookie: Option<String>) -> Response {
    secure((status, Json(v)).into_response(), None, cookie)
}

fn api_err(e: ApiError) -> Response {
    secure(e.into_response(), None, None)
}

const SETUP_GONE: &str = "This setup link no longer works. Ask your relay admin for a new one.";

/// The person whose setup link this is (open, not used), or the answer to send.
fn setup_person(c: &Connection, token: &str, addr: &str) -> Res<(String, String)> {
    if si::addr_blocked(c, addr) {
        return Err(limited(too_many_here()));
    }
    let row = c.query_row(
        "SELECT id,name FROM people WHERE setup_hash=?1 AND setup_exp>?2",
        params![token_hash(token), now()],
        |r| Ok((r.get(0)?, r.get(1)?)),
    );
    row.map_err(|_| {
        si::fail(c, &si::addr_key(addr));
        gone(SETUP_GONE)
    })
}

async fn setup_start(
    State(app): State<AppState>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
    body: Bytes,
) -> Response {
    if !same_origin(&app, &h) {
        return api_err(forbidden("Open the setup link again."));
    }
    let addr = client_addr(peer.map(|p| p.0), &h);
    let v = match parse_body(&body) {
        Ok(v) => v,
        Err(e) => return api_err(e),
    };
    let c = app.db.lock().unwrap();
    let token = v["token"].as_str().unwrap_or("");
    let (id, name) = match setup_person(&c, token, &addr) {
        Ok(x) => x,
        Err(e) => return api_err(e),
    };
    // ORCH-5154: the same tab gets the same key again (a reload, a phone that dropped the tab while the person was
    // in the authenticator app), so the entry they scanned stays good
    let secret = si::setup_totp_secret(&app.key, token, v["mark"].as_str().unwrap_or(""));
    if c.execute(
        "UPDATE people SET totp_pending=?2 WHERE id=?1",
        params![id, si::seal_totp(&app.key, &id, &secret)],
    )
    .is_err()
    {
        return api_err(internal("setup start"));
    }
    let relay = relay_name(&app);
    let key = si::base32(&secret);
    // RFC 3986 unreserved characters stay as they are (authenticator apps show the label)
    const LABEL: &percent_encoding::AsciiSet = &percent_encoding::NON_ALPHANUMERIC
        .remove(b'-')
        .remove(b'.')
        .remove(b'_')
        .remove(b'~');
    let enc = |s: &str| percent_encoding::utf8_percent_encode(s, LABEL).to_string();
    let uri = format!(
        "otpauth://totp/{}:{}?secret={key}&issuer={}&algorithm=SHA1&digits=6&period=30",
        enc(&relay),
        enc(&name),
        enc(&relay)
    );
    let qr = match qrcode::QrCode::new(uri.as_bytes()) {
        Ok(q) => q
            .render::<qrcode::render::svg::Color>()
            .min_dimensions(200, 200)
            .build(),
        Err(e) => return api_err(internal(e)),
    };
    use base64::Engine;
    let qr = format!(
        "data:image/svg+xml;base64,{}",
        base64::engine::general_purpose::STANDARD.encode(qr)
    );
    json_secure(
        StatusCode::OK,
        json!({"name": name, "relay": relay, "key": key, "uri": uri, "qr": qr}),
        None,
    )
}

async fn setup_finish(
    State(app): State<AppState>,
    peer: Option<ConnectInfo<SocketAddr>>,
    h: HeaderMap,
    body: Bytes,
) -> Response {
    if !same_origin(&app, &h) {
        return api_err(forbidden("Open the setup link again."));
    }
    let addr = client_addr(peer.map(|p| p.0), &h);
    let v = match parse_body(&body) {
        Ok(v) => v,
        Err(e) => return api_err(e),
    };
    let token = v["token"].as_str().unwrap_or("").to_string();
    let pw = v["password"].as_str().unwrap_or("").to_string();
    let n = pw.chars().count();
    if n < si::MIN_PASSWORD {
        return api_err(invalid("Use at least 12 characters for your password."));
    }
    if n > si::MAX_PASSWORD {
        return api_err(invalid(
            "This password is too long. Use at most 1024 characters.",
        ));
    }
    let typed = si::code_norm(v["code"].as_str().unwrap_or(""));
    let (id, step, verified) = {
        let c = app.db.lock().unwrap();
        let (id, _) = match setup_person(&c, &token, &addr) {
            Ok(x) => x,
            Err(e) => return api_err(e),
        };
        let pending: Option<Vec<u8>> = c
            .query_row("SELECT totp_pending FROM people WHERE id=?1", [&id], |r| {
                r.get(0)
            })
            .ok()
            .flatten();
        let Some(blob) = pending else {
            return api_err(gone(SETUP_GONE));
        };
        let Some(secret) = si::open_totp(&app.key, &id, &blob) else {
            return api_err(gone(SETUP_GONE));
        };
        match si::totp_check(&secret, &typed, now(), -1) {
            // ORCH-3731: the secret the code was checked against is the one that is kept (see the UPDATE below)
            Some(step) => (id, step, blob),
            None => {
                si::fail(&c, &si::addr_key(&addr));
                return api_err(invalid(
                    "That code is not right. Type the newest code your app shows.",
                ));
            }
        }
    };
    let hash = match si::argon_blocking(move || si::hash_password(&pw)).await {
        Some(Ok(h)) => h,
        _ => return api_err(internal("password hash")),
    };
    let codes = si::new_recovery_codes();
    let (set, link_hash) = new_binding(LINK_COOKIE);
    let mut c = app.db.lock().unwrap();
    let Ok(tx) = c.transaction() else {
        return api_err(internal("setup finish"));
    };
    let r = (|| -> rusqlite::Result<usize> {
        // only while this link is still the open one (a second finish, or a reset in between, changes nothing)
        let n = tx.execute(
            "UPDATE people SET pw_hash=?3, totp=totp_pending, totp_pending=NULL, totp_step=?4, setup_hash=NULL,
             setup_exp=NULL, link_hash=?5, link_exp=?6 WHERE id=?1 AND setup_hash=?2 AND setup_exp>?7 AND totp_pending=?8",
            params![id, token_hash(&token), hash, step, link_hash, now() + si::LINK_SECS, now(), verified],
        )?;
        if n != 1 {
            return Ok(0);
        }
        tx.execute("DELETE FROM person_recovery WHERE person=?1", [&id])?;
        for code in &codes {
            let norm = si::recovery_norm(code).expect("own code");
            tx.execute(
                "INSERT INTO person_recovery(person,hash) VALUES(?1,?2)",
                params![id, si::recovery_hash(&id, &norm)],
            )?;
        }
        Ok(n)
    })();
    match r {
        Ok(1) => {}
        Ok(_) => return api_err(gone(SETUP_GONE)),
        Err(e) => return api_err(internal(e)),
    }
    if let Err(e) = tx.commit() {
        return api_err(internal(e));
    }
    si::clear_failures(&c, &si::person_key(Some(&id), ""));
    si::clear_failures(&c, &si::code_key(&id));
    let providers: Vec<Value> = oidc::providers(&app.cfg)
        .into_iter()
        .map(|p| json!({"id": p.id, "name": p.name}))
        .collect();
    json_secure(
        StatusCode::OK,
        json!({"recovery_codes": codes, "providers": providers, "relay": relay_name(&app)}),
        Some(set),
    )
}
