//! orch transcription service: speech to text with a self-hosted Whisper model (whisper.cpp).
//! Used by the relay in place of Deepgram when it is set up (docs/transcription.md).
pub mod api;
pub mod audio;
pub mod clean;
pub mod config;
pub mod engine;
pub mod error;
pub mod jobs;
pub mod opf1;
pub mod tokens;

use axum::extract::{Request, State};
use axum::middleware::{self, Next};
use axum::response::Response;
use axum::routing::{get, post};
use axum::Router;

pub use api::{App, AppState};

/// Resolves when the service should stop: Ctrl-C, or SIGTERM (a systemd stop, ORCH-3816 B), with which one. The
/// SIGTERM handler is in place once this returns, so the signal never kills the process mid-write. Call inside the
/// runtime. A job that was running reads `needs_key` on the next start (Jobs::open), as after any stop.
pub fn shutdown_signal() -> impl std::future::Future<Output = &'static str> {
    #[cfg(unix)]
    let term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate());
    async move {
        #[cfg(unix)]
        if let Ok(mut term) = term {
            return tokio::select! {
                _ = tokio::signal::ctrl_c() => "interrupt",
                _ = term.recv() => "terminate",
            };
        }
        let _ = tokio::signal::ctrl_c().await;
        "interrupt"
    }
}

/// The caller: its token's id (jobs belong to it, not to the name).
#[derive(Clone, Debug)]
pub struct Caller(pub String);

async fn require_token(
    State(app): State<AppState>,
    mut req: Request,
    next: Next,
) -> Result<Response, error::ApiError> {
    let h = req
        .headers()
        .get(axum::http::header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok());
    let e = app.tokens.check(h).ok_or_else(error::unauthorized)?;
    // only sending audio counts against the per-minute limit: polling a job's status or result, and deleting
    // it, are cheap and must not starve the caller's own uploads
    if req.method() == axum::http::Method::POST && !app.tokens.take(&e) {
        return Err(error::rate_limited());
    }
    req.extensions_mut().insert(Caller(e.id));
    Ok(next.run(req).await)
}

pub fn router(app: AppState) -> Router {
    let with_token = Router::new()
        .route("/v1/transcribe", post(api::transcribe))
        .route("/v1/jobs", post(api::job_create))
        .route("/v1/jobs/:id", get(api::job_get).delete(api::job_delete))
        .route("/v1/jobs/:id/key", post(api::job_key))
        .route("/v1/jobs/:id/result", get(api::job_result))
        .route_layer(middleware::from_fn_with_state(app.clone(), require_token));
    Router::new()
        .route("/v1/health", get(api::health))
        .merge(with_token)
        .fallback(api::fallback)
        .with_state(app)
}
