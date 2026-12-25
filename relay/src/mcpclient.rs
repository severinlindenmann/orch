//! The client description of an MCP sign-in (ORCH-4620, contracts/mcp-return.md): what a sign-in server fetches to
//! know orch with this relay's return address. Filled in from the address alone: nothing is looked up or kept, and
//! it never says whether a workspace exists.
use crate::state::AppState;
use axum::extract::rejection::PathRejection;
use axum::extract::{Path, State};
use axum::http::{header, StatusCode, Uri};
use axum::response::{IntoResponse, Response};
use serde_json::{json, Value};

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

/// The description for one workspace and one sign-in server; `None` for an odd address or a relay without https.
pub fn document(public_url: &str, workspace: &str, server: &str) -> Option<Value> {
    if !workspace_ok(workspace) || !server_ok(server) {
        return None;
    }
    let base = crate::relaycard::normalize_origin(public_url)?;
    if !base.starts_with("https://") {
        return None;
    }
    Some(json!({
        "client_id": format!("{base}/mcp/client/{workspace}/{server}"),
        "client_name": "orch",
        "redirect_uris": [format!("{base}/mcp/return/{workspace}/{server}")],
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
