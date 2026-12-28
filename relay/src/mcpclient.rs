//! The client description of an MCP sign-in (ORCH-4620, contracts/mcp-return.md): what a sign-in server fetches to
//! know orch with this relay's return address. Filled in from the address alone: nothing is looked up or kept, and
//! it never says whether a workspace exists.
use crate::state::AppState;
use axum::extract::rejection::PathRejection;
use axum::extract::{Path, State};
use axum::http::{header, StatusCode, Uri};
use axum::response::{IntoResponse, Response};
use serde_json::{json, Value};

/// Stands in a workspace's place for the relay's own sign-in to a shared server (mcpshared.rs); never an id.
pub(crate) const TEAM: &str = "team";

pub(crate) fn workspace_ok(s: &str) -> bool {
    s.strip_prefix("ws_").is_some_and(|r| {
        r.len() == 10
            && r.bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
    })
}

pub(crate) fn server_ok(s: &str) -> bool {
    s.len() == 32 && s.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f'))
}

/// The addresses of the description and of the return page; `None` for an odd address or a relay without https.
pub(crate) fn addresses(public_url: &str, who: &str, server: &str) -> Option<(String, String)> {
    if !(workspace_ok(who) || who == TEAM) || !server_ok(server) {
        return None;
    }
    let base = crate::relaycard::normalize_origin(public_url)?;
    base.starts_with("https://").then(|| {
        (
            format!("{base}/mcp/client/{who}/{server}"),
            format!("{base}/mcp/return/{who}/{server}"),
        )
    })
}

/// The description for one workspace (or `team`) and one sign-in server.
pub fn document(public_url: &str, who: &str, server: &str) -> Option<Value> {
    let (client, back) = addresses(public_url, who, server)?;
    Some(json!({
        "client_id": client,
        "client_name": "orch",
        "redirect_uris": [back],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }))
}

/// `GET /mcp/client/<workspace>/<server>` (public, no sign-in).
pub async fn serve(
    State(app): State<AppState>,
    at: Result<Path<(String, String)>, PathRejection>,
    uri: Uri,
) -> Response {
    let found = at
        .ok()
        .filter(|Path((ws, _))| ws != TEAM || crate::mcpshared::any(&app.db.lock().unwrap()))
        .and_then(|Path((ws, server))| document(&app.cfg.public_url, &ws, &server));
    match found {
        Some(d) => (
            StatusCode::OK,
            [
                (header::CACHE_CONTROL, "public, max-age=300"),
                (header::CONTENT_TYPE, "application/json"),
            ],
            d.to_string(),
        )
            .into_response(),
        None => crate::api::not_found_page(uri).await,
    }
}
