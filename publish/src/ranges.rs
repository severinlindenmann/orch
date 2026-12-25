//! Byte ranges (RFC 9110 14): one `Range: bytes=...` per request, for shared files and static app files on the
//! publish disk and in S3 (ORCH-4245). Several ranges in one header, an unknown unit or a broken header are ignored
//! (the whole body, 200), as the RFC allows; a range that starts past the end gets 416.
use axum::body::Body;
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use tokio::io::{AsyncReadExt, AsyncSeekExt};

/// What a `Range` header asks of a body of a known length.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ByteRange {
    /// No usable range: the whole body.
    Full,
    /// First and last byte, both included, both inside the body.
    Part(u64, u64),
    /// The range starts past the end (or asks for the last 0 bytes): 416.
    Unsatisfiable,
}

/// The `Range` header of a request, or None when there is none or an `If-Range` comes with it (publish sends no
/// validators, so an `If-Range` can never match and the whole body is the right answer).
pub fn range_header(h: &HeaderMap) -> Option<String> {
    if h.contains_key(header::IF_RANGE) {
        return None;
    }
    h.get(header::RANGE)
        .and_then(|v| v.to_str().ok())
        .map(str::to_string)
}

fn digits(s: &str) -> Option<u64> {
    if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    s.parse().ok()
}

/// Reads one byte range against `len` bytes.
pub fn byte_range(range: Option<&str>, len: u64) -> ByteRange {
    let Some(r) = range else {
        return ByteRange::Full;
    };
    let r = r.trim();
    let Some(spec) = r
        .get(..6)
        .filter(|p| p.eq_ignore_ascii_case("bytes="))
        .map(|_| r[6..].trim())
    else {
        return ByteRange::Full;
    };
    if spec.contains(',') {
        return ByteRange::Full;
    }
    let Some((a, b)) = spec.split_once('-') else {
        return ByteRange::Full;
    };
    let (a, b) = (a.trim(), b.trim());
    if a.is_empty() {
        // the last n bytes
        let Some(n) = digits(b) else {
            return ByteRange::Full;
        };
        if n == 0 || len == 0 {
            return ByteRange::Unsatisfiable;
        }
        return ByteRange::Part(len - n.min(len), len - 1);
    }
    let Some(first) = digits(a) else {
        return ByteRange::Full;
    };
    let last = if b.is_empty() {
        u64::MAX
    } else {
        match digits(b) {
            Some(l) if l >= first => l,
            _ => return ByteRange::Full,
        }
    };
    if first >= len {
        return ByteRange::Unsatisfiable;
    }
    ByteRange::Part(first, last.min(len - 1))
}

/// The 416 answer: no body, and the length so the client can ask again.
pub fn unsatisfiable(len: u64) -> Response {
    let mut r = StatusCode::RANGE_NOT_SATISFIABLE.into_response();
    let h = r.headers_mut();
    h.insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
    if let Ok(v) = HeaderValue::from_str(&format!("bytes */{len}")) {
        h.insert(header::CONTENT_RANGE, v);
    }
    r
}

/// Streams a file from the disk: the whole file (200) or the asked range (206), with `Accept-Ranges`.
/// `len` is the file's length; `ctype` its media type. The caller adds its own headers.
pub async fn file_response(
    mut file: tokio::fs::File,
    len: u64,
    range: Option<&str>,
    ctype: &'static str,
) -> Response {
    let (status, first, count) = match byte_range(range, len) {
        ByteRange::Full => (StatusCode::OK, 0, len),
        ByteRange::Part(a, b) => (StatusCode::PARTIAL_CONTENT, a, b - a + 1),
        ByteRange::Unsatisfiable => return unsatisfiable(len),
    };
    if first > 0 && file.seek(std::io::SeekFrom::Start(first)).await.is_err() {
        return StatusCode::INTERNAL_SERVER_ERROR.into_response();
    }
    let body = Body::from_stream(tokio_util::io::ReaderStream::with_capacity(
        file.take(count),
        256 * 1024, // the default of 4 KB makes a big download several times slower (ORCH-5204)
    ));
    let mut r = Response::new(body);
    *r.status_mut() = status;
    let h = r.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static(ctype));
    h.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    h.insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
    h.insert(header::CONTENT_LENGTH, count.into());
    if status == StatusCode::PARTIAL_CONTENT {
        if let Ok(v) = HeaderValue::from_str(&format!("bytes {first}-{}/{len}", first + count - 1))
        {
            h.insert(header::CONTENT_RANGE, v);
        }
    }
    r
}

#[cfg(test)]
mod tests {
    use super::ByteRange::*;
    use super::*;

    #[test]
    fn reads_the_range_forms() {
        let r = |s: &str, len| byte_range(Some(s), len);
        assert_eq!(byte_range(None, 10), Full);
        assert_eq!(r("bytes=0-9", 100), Part(0, 9));
        assert_eq!(
            r("bytes=90-200", 100),
            Part(90, 99),
            "end past the body is cut"
        );
        assert_eq!(r("bytes=10-", 100), Part(10, 99));
        assert_eq!(r("bytes=-5", 100), Part(95, 99));
        assert_eq!(r("bytes=-500", 100), Part(0, 99));
        assert_eq!(r("BYTES= 3 - 4 ", 100), Part(3, 4));
        assert_eq!(r("bytes=100-", 100), Unsatisfiable);
        assert_eq!(r("bytes=-0", 100), Unsatisfiable);
        assert_eq!(r("bytes=0-", 0), Unsatisfiable);
        for ignored in [
            "bytes=0-1,5-6",
            "bytes=5-2",
            "bytes=x-",
            "bytes=-",
            "bytes=1",
            "items=0-1",
            "bytes=+1-2",
            "",
        ] {
            assert_eq!(r(ignored, 100), Full, "{ignored}");
        }
    }

    #[test]
    fn if_range_drops_the_range() {
        let mut h = HeaderMap::new();
        h.insert(header::RANGE, HeaderValue::from_static("bytes=0-1"));
        assert_eq!(range_header(&h).as_deref(), Some("bytes=0-1"));
        h.insert(header::IF_RANGE, HeaderValue::from_static("\"x\""));
        assert_eq!(range_header(&h), None);
    }
}
