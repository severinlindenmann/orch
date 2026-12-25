use axum::{
    http::StatusCode,
    response::{IntoResponse, Response},
    Json,
};
use serde_json::json;

#[derive(Debug)]
pub struct ApiError {
    pub status: StatusCode,
    pub code: &'static str,
    pub message: String,
    pub output: Option<String>,
}

pub type ApiResult<T> = Result<T, ApiError>;

impl ApiError {
    pub fn new(status: u16, code: &'static str, message: impl Into<String>) -> Self {
        ApiError {
            status: StatusCode::from_u16(status).unwrap(),
            code,
            message: message.into(),
            output: None,
        }
    }
    pub fn unauthorized() -> Self {
        Self::new(
            401,
            "unauthorized",
            "Missing or wrong workspace ID or token.",
        )
    }
    pub fn forbidden(m: impl Into<String>) -> Self {
        Self::new(403, "forbidden", m)
    }
    pub fn not_found(m: impl Into<String>) -> Self {
        Self::new(404, "not_found", m)
    }
    pub fn conflict(m: impl Into<String>) -> Self {
        Self::new(409, "conflict", m)
    }
    pub fn gone(m: impl Into<String>) -> Self {
        Self::new(410, "gone", m)
    }
    pub fn too_large(m: impl Into<String>) -> Self {
        Self::new(413, "too_large", m)
    }
    pub fn invalid(m: impl Into<String>) -> Self {
        Self::new(422, "invalid", m)
    }
    pub fn internal(m: impl std::fmt::Display) -> Self {
        tracing::error!("internal error: {m}");
        Self::new(500, "internal", "Something went wrong on the server.")
    }
    /// A change that could not be saved: the cause goes to the log, the caller reads what is still true and what to do.
    pub fn not_saved(cause: impl std::fmt::Display, m: &str) -> Self {
        tracing::error!("not saved: {cause}");
        Self::new(500, "internal", m)
    }
    pub fn with_output(mut self, o: String) -> Self {
        self.output = Some(o);
        self
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let mut b = json!({"error": self.code, "message": self.message});
        if let Some(o) = self.output {
            b["output"] = json!(o);
        }
        (self.status, Json(b)).into_response()
    }
}

/// The values after `?`, as `axum::extract::Query` reads them, but a value that does not fit (`?limit=many`)
/// is answered in the API's own error form (contracts/common.md), not with the framework's line of plain text.
pub struct Query<T>(pub T);

#[axum::async_trait]
impl<T, S> axum::extract::FromRequestParts<S> for Query<T>
where
    T: serde::de::DeserializeOwned,
    S: Send + Sync,
{
    type Rejection = ApiError;

    async fn from_request_parts(
        parts: &mut axum::http::request::Parts,
        _state: &S,
    ) -> Result<Self, Self::Rejection> {
        axum::extract::Query::<T>::try_from_uri(&parts.uri)
            .map(|q| Query(q.0))
            .map_err(|_| {
                ApiError::invalid(
                    "A value after the ? in the address is not valid: limit, days and size are whole numbers.",
                )
            })
    }
}

impl From<rusqlite::Error> for ApiError {
    fn from(e: rusqlite::Error) -> Self {
        ApiError::internal(e)
    }
}
impl From<std::io::Error> for ApiError {
    fn from(e: std::io::Error) -> Self {
        ApiError::internal(e)
    }
}
