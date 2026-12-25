use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::json;

#[derive(Debug)]
pub struct ApiError {
    pub status: StatusCode,
    pub code: &'static str,
    pub message: String,
}

pub type Res<T> = Result<T, ApiError>;

fn e(status: StatusCode, code: &'static str, m: impl Into<String>) -> ApiError {
    ApiError {
        status,
        code,
        message: m.into(),
    }
}

pub fn unauthorized() -> ApiError {
    e(
        StatusCode::UNAUTHORIZED,
        "unauthorized",
        "Missing or wrong token.",
    )
}
/// ORCH-5605: the workspace's access key stopped because the relay unlinked it for silence (idle.rs). Still a
/// 401, with its own code and the next step, so the workspace can say more than "can't reach".
pub fn unlinked() -> ApiError {
    e(
        StatusCode::UNAUTHORIZED,
        "unlinked",
        "The relay unlinked this workspace after a long time without contact. Ask your relay admin for a new access key, then connect again.",
    )
}
/// A pairing code this relay does not know (never made here, or its phone was removed before it was paired).
pub fn unknown_pair_code() -> ApiError {
    e(
        StatusCode::UNAUTHORIZED,
        "unauthorized",
        "This relay does not know this pairing code. Ask your relay admin for a new one.",
    )
}
pub fn forbidden(m: impl Into<String>) -> ApiError {
    e(StatusCode::FORBIDDEN, "forbidden", m)
}
pub fn not_allowed(m: impl Into<String>) -> ApiError {
    e(StatusCode::FORBIDDEN, "not_allowed", m)
}
pub fn not_found(m: impl Into<String>) -> ApiError {
    e(StatusCode::NOT_FOUND, "not_found", m)
}
pub fn conflict(m: impl Into<String>) -> ApiError {
    e(StatusCode::CONFLICT, "conflict", m)
}
pub fn already_answered(m: impl Into<String>) -> ApiError {
    e(StatusCode::CONFLICT, "already_answered", m)
}
/// A phone (or subscriber) answered a question its workspace had taken back (relay-api.md "Question taken back").
pub fn taken_back(m: impl Into<String>) -> ApiError {
    e(StatusCode::CONFLICT, "taken_back", m)
}
pub fn gone(m: impl Into<String>) -> ApiError {
    e(StatusCode::GONE, "gone", m)
}
pub fn too_large(m: impl Into<String>) -> ApiError {
    e(StatusCode::PAYLOAD_TOO_LARGE, "too_large", m)
}
/// 411: an Inbox call must announce its size.
pub fn length_required() -> ApiError {
    e(
        StatusCode::LENGTH_REQUIRED,
        "length_required",
        "Send the file with its length (Content-Length).",
    )
}
/// 507: the workspace's Inbox files on the relay are at their limit.
pub fn inbox_full() -> ApiError {
    e(
        StatusCode::INSUFFICIENT_STORAGE,
        "insufficient_storage",
        "This workspace's Inbox is full on the relay. Try again once it has fetched its files.",
    )
}
pub fn invalid(m: impl Into<String>) -> ApiError {
    e(StatusCode::UNPROCESSABLE_ENTITY, "invalid", m)
}
pub fn transcription_off() -> ApiError {
    e(
        StatusCode::SERVICE_UNAVAILABLE,
        "transcription_off",
        "Voice transcription is not set up on this relay.",
    )
}
pub fn transcription_failed(m: impl Into<String>) -> ApiError {
    e(StatusCode::BAD_GATEWAY, "transcription_failed", m)
}
pub fn rate_limited() -> ApiError {
    e(
        StatusCode::TOO_MANY_REQUESTS,
        "rate_limited",
        "Too many transcriptions. Try again in a minute.",
    )
}
/// 429 for a webhook over its per-minute call limit or its daily size limit.
pub fn webhook_limited(daily: bool) -> ApiError {
    e(
        StatusCode::TOO_MANY_REQUESTS,
        "rate_limited",
        if daily {
            "This webhook reached its daily size limit. Try again tomorrow."
        } else {
            "Too many calls to this webhook. Try again in a minute."
        },
    )
}
/// 429 for an Inbox webhook whose calls of the day are used up.
pub fn webhook_inbox_calls_limited() -> ApiError {
    e(
        StatusCode::TOO_MANY_REQUESTS,
        "rate_limited",
        "This Inbox address reached its daily limit of files. Try again tomorrow.",
    )
}
/// 429 for a workspace that shared its daily limit of problem reports.
pub fn problem_limited() -> ApiError {
    e(
        StatusCode::TOO_MANY_REQUESTS,
        "rate_limited",
        "This workspace shared 20 problems in the last 24 hours, the most a day allows. Share this one tomorrow.",
    )
}
pub fn internal(m: impl std::fmt::Display) -> ApiError {
    tracing::error!("internal error: {m}");
    e(
        StatusCode::INTERNAL_SERVER_ERROR,
        "internal",
        "Something went wrong on the relay.",
    )
}

impl From<rusqlite::Error> for ApiError {
    fn from(x: rusqlite::Error) -> Self {
        internal(x)
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (
            self.status,
            Json(json!({"error": self.code, "message": self.message})),
        )
            .into_response()
    }
}

/// 422: the receiver reads only an older message version that cannot carry this message (message-standard.md §7.2).
pub fn needs_update(m: impl Into<String>) -> ApiError {
    e(StatusCode::UNPROCESSABLE_ENTITY, "needs_update", m)
}
/// 409: a command was already decided (message-standard.md §5.4, first decision wins).
pub fn already_decided(m: impl Into<String>) -> ApiError {
    e(StatusCode::CONFLICT, "already_decided", m)
}

/// 401: a verified webhook's call without a valid proof, or one already delivered (message-standard.md §5.8).
pub fn bad_proof(m: impl Into<String>) -> ApiError {
    e(StatusCode::UNAUTHORIZED, "bad_proof", m)
}

/// 400: a sign-in code that does not work (relay-signin.md: unknown, used, ended, other workspace, wrong verifier).
pub fn invalid_grant() -> ApiError {
    e(
        StatusCode::BAD_REQUEST,
        "invalid_grant",
        "This sign-in code does not work. Start the sign-in again.",
    )
}
/// 403 with its own code (e.g. `handover_ended`, relay-signin.md `places`).
pub fn forbidden_code(code: &'static str, m: impl Into<String>) -> ApiError {
    e(StatusCode::FORBIDDEN, code, m)
}
/// 409: the relay may not send people back to this address (relay-signin.md).
pub fn no_address(m: impl Into<String>) -> ApiError {
    e(StatusCode::CONFLICT, "no_address", m)
}
/// 429 with its own line.
pub fn limited(m: impl Into<String>) -> ApiError {
    e(StatusCode::TOO_MANY_REQUESTS, "rate_limited", m)
}
