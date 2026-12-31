//! A small S3 client for big files (ORCH-4026): AWS Signature V4, path-style addresses, any S3-compatible store
//! (tested with Garage). Every PUT and part is signed with the SHA-256 of its body, so the store refuses a body
//! that changed on the way. Links handed to browsers are presigned GETs on the public address.
use axum::body::Bytes;
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::path::PathBuf;
use std::pin::Pin;
use std::sync::{Arc, Mutex};
use std::task::{Context, Poll};
use std::time::{Duration, Instant};

type HmacSha256 = Hmac<Sha256>;

/// Bodies up to this size go in one PUT; bigger files are sent as parts of this size.
pub const PART_BYTES: u64 = 16 * 1024 * 1024;
/// Videos go to S3 from this size on, whatever the threshold.
pub const VIDEO_MIN_BYTES: u64 = 1024 * 1024;
/// After a failed call the store counts as down for this long (no new tries, moved files answer 503).
pub const DOWN_SECS: u64 = 30;
/// The store gets this long without progress: no byte of an upload taken, no answer, no next piece of a download.
pub const STALL_SECS: u64 = 60;
/// An upload body is handed to the connection in pieces of this size; each piece taken counts as progress.
const PIECE_BYTES: usize = 64 * 1024;

/// The S3 settings (`ORCH_PUBLISH_S3_*`). None in `Config` = the store is off: publish keeps everything on its disk.
#[derive(Clone, PartialEq, Eq)]
pub struct S3Config {
    /// `https://s3.internal.example` (no trailing slash): the address publish talks to
    pub endpoint: String,
    /// `https://files.example` (no trailing slash): the address in links handed to browsers; None = stream through
    pub public_url: Option<String>,
    pub bucket: String,
    pub region: String,
    pub key_id: String,
    pub secret: String,
    /// files at or above this size (bytes) move to S3
    pub threshold: u64,
    /// every object name starts with this (may be empty); the leftover check looks only below it
    pub prefix: String,
    /// per app: None = off (no new moves), Some(n) = its own threshold
    pub apps: HashMap<String, Option<u64>>,
    /// a CA certificate (PEM) for a store with a private certificate
    pub ca_file: Option<PathBuf>,
}

impl std::fmt::Debug for S3Config {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // never the secret
        f.debug_struct("S3Config")
            .field("endpoint", &self.endpoint)
            .field("public_url", &self.public_url)
            .field("bucket", &self.bucket)
            .field("threshold", &self.threshold)
            .finish_non_exhaustive()
    }
}

impl S3Config {
    /// The threshold for one app; None = no new moves for it.
    pub fn app_threshold(&self, app: &str) -> Option<u64> {
        match self.apps.get(app) {
            Some(t) => *t,
            None => Some(self.threshold),
        }
    }
}

/// `10MB`, `500KB`, `1GB`, `1048576` (bytes). Units are 1024-based; case and a space before the unit are ignored.
pub fn parse_size(raw: &str) -> Option<u64> {
    let s = raw.trim().to_ascii_uppercase().replace(' ', "");
    let (num, mul) = if let Some(n) = s.strip_suffix("GB") {
        (n, 1u64 << 30)
    } else if let Some(n) = s.strip_suffix("MB") {
        (n, 1 << 20)
    } else if let Some(n) = s.strip_suffix("KB") {
        (n, 1 << 10)
    } else if let Some(n) = s.strip_suffix('B') {
        (n, 1)
    } else {
        (s.as_str(), 1)
    };
    let n: u64 = num.parse().ok()?;
    n.checked_mul(mul).filter(|v| *v > 0)
}

/// `app=off, app2=50MB` (commas or white space between entries).
pub fn parse_apps(spec: &str) -> Result<HashMap<String, Option<u64>>, String> {
    let mut out = HashMap::new();
    for e in spec
        .split(|c: char| c == ',' || c.is_whitespace())
        .filter(|e| !e.is_empty())
    {
        let bad = || {
            format!(
                "ORCH_PUBLISH_S3_APPS entry '{e}' is not valid (form: travel=off or travel=50MB)."
            )
        };
        let (name, v) = e.split_once('=').ok_or_else(bad)?;
        if name.is_empty()
            || !name
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        {
            return Err(bad());
        }
        let t = if v.eq_ignore_ascii_case("off") {
            None
        } else {
            Some(parse_size(v).ok_or_else(bad)?)
        };
        out.insert(name.to_string(), t);
    }
    Ok(out)
}

/// ORCH-4843: plain http only where it stays on this computer or a private network: `localhost`, a loopback or
/// private IP, or a name no public DNS answers (no dot, as in a container network, or a reserved private ending).
fn https_or_private(endpoint: &str) -> bool {
    let Some(rest) = endpoint.strip_prefix("http://") else {
        return endpoint.starts_with("https://");
    };
    if rest.contains('@') {
        return false; // a name before the host would hide the real one
    }
    let host = match rest.strip_prefix('[') {
        Some(v6) => v6.split(']').next().unwrap_or(""),
        None => rest.split(':').next().unwrap_or(""),
    }
    .to_ascii_lowercase();
    match host.parse::<std::net::IpAddr>() {
        Ok(ip) => crate::listen::private_ip(ip),
        // an all-digit name is another way to write an IPv4 address (http://134744072)
        Err(_) if !host.contains('.') => {
            host.starts_with(|c: char| c.is_ascii_alphabetic()) && !host.contains(':')
        }
        Err(_) => [".internal", ".local", ".lan", ".home.arpa", ".localhost"]
            .iter()
            .any(|e| host.ends_with(e)),
    }
}

/// Reads the S3 settings. Ok(None) when the endpoint is empty (store off). Anything half set or invalid is an error
/// the server stops with (fail closed).
pub fn from_env(var: impl Fn(&str) -> Option<String>) -> Result<Option<S3Config>, String> {
    let get = |k: &str| {
        var(k)
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty())
    };
    let Some(endpoint) = get("S3_ENDPOINT") else {
        for k in [
            "S3_BUCKET",
            "S3_KEY_ID",
            "S3_SECRET_FILE",
            "S3_PUBLIC_URL",
            "S3_THRESHOLD",
            "S3_APPS",
            "S3_REGION",
            "S3_PREFIX",
            "S3_CA_FILE",
        ] {
            if get(k).is_some() {
                return Err(format!(
                    "ORCH_PUBLISH_{k} is set but ORCH_PUBLISH_S3_ENDPOINT is empty: set the endpoint too, or clear the S3 settings."
                ));
            }
        }
        return Ok(None);
    };
    let url_ok = |u: &str| {
        (u.starts_with("https://") || u.starts_with("http://"))
            && !u.contains('?')
            && !u.contains('#')
            && u.split_once("://")
                .is_some_and(|(_, r)| !r.is_empty() && !r.contains('/'))
    };
    let endpoint = endpoint.trim_end_matches('/').to_string();
    if !url_ok(&endpoint) {
        return Err("ORCH_PUBLISH_S3_ENDPOINT must be an http(s) address without a path (form: https://s3.example.com).".into());
    }
    if !https_or_private(&endpoint) {
        return Err("ORCH_PUBLISH_S3_ENDPOINT must start with https:// (http:// is taken only for this computer or a private address like http://10.0.0.5:3900): files and signed requests would cross the network readable.".into());
    }
    let public_url = get("S3_PUBLIC_URL").map(|u| u.trim_end_matches('/').to_string());
    if let Some(u) = &public_url {
        if !u.starts_with("https://") || !url_ok(u) {
            return Err("ORCH_PUBLISH_S3_PUBLIC_URL must be an https address without a path (form: https://files.example.com).".into());
        }
    }
    let need = |k: &str| {
        get(k).ok_or_else(|| {
            format!("ORCH_PUBLISH_S3_ENDPOINT is set, so ORCH_PUBLISH_{k} is needed too.")
        })
    };
    let bucket = need("S3_BUCKET")?;
    if bucket.len() < 3
        || bucket.len() > 63
        || !bucket
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'.')
    {
        return Err(
            "ORCH_PUBLISH_S3_BUCKET is not a valid bucket name (3-63 of a-z, 0-9, '-', '.')."
                .into(),
        );
    }
    let key_id = need("S3_KEY_ID")?;
    let secret_file = need("S3_SECRET_FILE")?;
    let secret = std::fs::read_to_string(&secret_file)
        .map_err(|e| format!("ORCH_PUBLISH_S3_SECRET_FILE could not be read: {e}."))?
        .trim()
        .to_string();
    if secret.is_empty() {
        return Err("ORCH_PUBLISH_S3_SECRET_FILE is empty.".into());
    }
    let threshold = match get("S3_THRESHOLD") {
        None => 10 << 20,
        Some(t) => parse_size(&t).ok_or_else(|| {
            format!("ORCH_PUBLISH_S3_THRESHOLD '{t}' is not a size (form: 10MB, 500KB, 1GB).")
        })?,
    };
    let prefix = get("S3_PREFIX").unwrap_or_default();
    if prefix.starts_with('/') || prefix.contains("..") || prefix.len() > 200 {
        return Err("ORCH_PUBLISH_S3_PREFIX must not start with '/' or contain '..'.".into());
    }
    let ca_file = get("S3_CA_FILE").map(PathBuf::from);
    if let Some(p) = &ca_file {
        if !p.is_file() {
            return Err("ORCH_PUBLISH_S3_CA_FILE is not a readable file.".into());
        }
    }
    Ok(Some(S3Config {
        endpoint,
        public_url,
        bucket,
        region: get("S3_REGION").unwrap_or_else(|| "garage".into()),
        key_id,
        secret,
        threshold,
        prefix: prefix.trim_end_matches('/').to_string(),
        apps: parse_apps(&get("S3_APPS").unwrap_or_default())?,
        ca_file,
    }))
}

// ---------------------------------------------------------------- signing

pub fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

pub fn sha256_hex(b: &[u8]) -> String {
    hex(&Sha256::digest(b))
}

fn hmac(key: &[u8], msg: &[u8]) -> Vec<u8> {
    let mut m = HmacSha256::new_from_slice(key).expect("hmac takes any key length");
    m.update(msg);
    m.finalize().into_bytes().to_vec()
}

/// RFC 3986 encoding as SigV4 wants it; `/` kept when `slash` is false (object paths).
pub fn uri_encode(s: &str, slash: bool) -> String {
    let mut o = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                o.push(b as char)
            }
            b'/' if !slash => o.push('/'),
            _ => o.push_str(&format!("%{b:02X}")),
        }
    }
    o
}

/// Who signs, where and when.
pub struct Signer<'a> {
    pub key_id: &'a str,
    pub secret: &'a str,
    pub region: &'a str,
    /// `20130524T000000Z`
    pub amz_date: &'a str,
}

impl Signer<'_> {
    fn date(&self) -> &str {
        &self.amz_date[..8]
    }
    fn scope(&self) -> String {
        format!("{}/{}/s3/aws4_request", self.date(), self.region)
    }
    fn signature(&self, creq: &str) -> String {
        let sts = format!(
            "AWS4-HMAC-SHA256\n{}\n{}\n{}",
            self.amz_date,
            self.scope(),
            sha256_hex(creq.as_bytes())
        );
        let k = hmac(
            format!("AWS4{}", self.secret).as_bytes(),
            self.date().as_bytes(),
        );
        let k = hmac(&k, self.region.as_bytes());
        let k = hmac(&k, b"s3");
        let k = hmac(&k, b"aws4_request");
        hex(&hmac(&k, sts.as_bytes()))
    }

    /// The canonical query: every name and value encoded, sorted by name then value.
    fn canonical_query(q: &[(String, String)]) -> String {
        let mut v: Vec<(String, String)> = q
            .iter()
            .map(|(k, v)| (uri_encode(k, true), uri_encode(v, true)))
            .collect();
        v.sort();
        v.iter()
            .map(|(k, v)| format!("{k}={v}"))
            .collect::<Vec<_>>()
            .join("&")
    }

    /// The Authorization header for a request. `path` is already encoded; `headers` are (lower-case name, value)
    /// and must include host, x-amz-date and x-amz-content-sha256.
    pub fn authorization(
        &self,
        method: &str,
        path: &str,
        query: &[(String, String)],
        headers: &[(String, String)],
        payload_hash: &str,
    ) -> String {
        let mut h: Vec<(String, String)> = headers
            .iter()
            .map(|(k, v)| (k.to_ascii_lowercase(), v.trim().to_string()))
            .collect();
        h.sort();
        let canon_headers: String = h.iter().map(|(k, v)| format!("{k}:{v}\n")).collect();
        let signed: String = h
            .iter()
            .map(|(k, _)| k.as_str())
            .collect::<Vec<_>>()
            .join(";");
        let creq = format!(
            "{method}\n{path}\n{}\n{canon_headers}\n{signed}\n{payload_hash}",
            Self::canonical_query(query)
        );
        format!(
            "AWS4-HMAC-SHA256 Credential={}/{}, SignedHeaders={signed}, Signature={}",
            self.key_id,
            self.scope(),
            self.signature(&creq)
        )
    }

    /// The query string of a presigned link (host is the only signed header).
    pub fn presign(
        &self,
        method: &str,
        host: &str,
        path: &str,
        extra: &[(String, String)],
        expires: u64,
    ) -> String {
        let mut q: Vec<(String, String)> = extra.to_vec();
        q.push(("X-Amz-Algorithm".into(), "AWS4-HMAC-SHA256".into()));
        q.push((
            "X-Amz-Credential".into(),
            format!("{}/{}", self.key_id, self.scope()),
        ));
        q.push(("X-Amz-Date".into(), self.amz_date.into()));
        q.push(("X-Amz-Expires".into(), expires.to_string()));
        q.push(("X-Amz-SignedHeaders".into(), "host".into()));
        let creq = format!(
            "{method}\n{path}\n{}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD",
            Self::canonical_query(&q)
        );
        let sig = self.signature(&creq);
        format!("{}&X-Amz-Signature={sig}", Self::canonical_query(&q))
    }
}

fn amz_now() -> String {
    chrono::Utc::now().format("%Y%m%dT%H%M%SZ").to_string()
}

/// `host[:port]` of an http(s) address.
fn authority(url: &str) -> &str {
    url.split_once("://").map_or(url, |(_, r)| r)
}

// ---------------------------------------------------------------- client

#[derive(Debug)]
pub enum S3Error {
    /// the store could not be reached or answered 5xx: try again later
    Down(String),
    /// the store answered with a refusal (4xx)
    Refused(u16, String),
}

impl std::fmt::Display for S3Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            S3Error::Down(m) => write!(f, "store unreachable: {m}"),
            S3Error::Refused(s, m) => write!(f, "store refused ({s}): {m}"),
        }
    }
}

pub type S3Result<T> = Result<T, S3Error>;

/// One object of a listing.
#[derive(Debug, Clone)]
pub struct Listed {
    pub key: String,
    pub size: u64,
    /// as the store wrote it (`2026-12-12T10:00:00.000Z`)
    pub last_modified: String,
}

/// An upload body of known length (S3 wants a Content-Length) that notes when the connection took its last piece.
struct WatchedBody {
    left: Bytes,
    progress: Arc<Mutex<Instant>>,
}

impl http_body::Body for WatchedBody {
    type Data = Bytes;
    type Error = std::convert::Infallible;

    fn poll_frame(
        mut self: Pin<&mut Self>,
        _: &mut Context<'_>,
    ) -> Poll<Option<Result<http_body::Frame<Bytes>, Self::Error>>> {
        if self.left.is_empty() {
            return Poll::Ready(None);
        }
        *self.progress.lock().unwrap() = Instant::now();
        let n = self.left.len().min(PIECE_BYTES);
        Poll::Ready(Some(Ok(http_body::Frame::data(self.left.split_to(n)))))
    }

    fn is_end_stream(&self) -> bool {
        self.left.is_empty()
    }

    fn size_hint(&self) -> http_body::SizeHint {
        http_body::SizeHint::with_exact(self.left.len() as u64)
    }
}

pub struct Store {
    pub cfg: S3Config,
    http: reqwest::Client,
    /// For PUTs: without the read timeout, which starts with the request and so also limits sending the body.
    http_put: reqwest::Client,
    stall: Duration,
    down_until: Mutex<Option<Instant>>,
}

impl Store {
    pub fn new(cfg: S3Config) -> Result<Self, String> {
        Self::with_stall(cfg, Duration::from_secs(STALL_SECS))
    }

    /// `new` with another limit than `STALL_SECS` (tests).
    pub fn with_stall(cfg: S3Config, stall: Duration) -> Result<Self, String> {
        let cert = match &cfg.ca_file {
            Some(p) => {
                let pem = std::fs::read(p).map_err(|e| format!("ORCH_PUBLISH_S3_CA_FILE: {e}"))?;
                Some(reqwest::Certificate::from_pem(&pem).map_err(|e| {
                    format!("ORCH_PUBLISH_S3_CA_FILE is not a PEM certificate: {e}")
                })?)
            }
            None => None,
        };
        let builder = || {
            let b = reqwest::Client::builder()
                .redirect(reqwest::redirect::Policy::none())
                .connect_timeout(Duration::from_secs(10));
            match &cert {
                Some(c) => b.add_root_certificate(c.clone()),
                None => b,
            }
        };
        let built = |b: reqwest::ClientBuilder| b.build().map_err(|e| format!("S3 client: {e}"));
        let http = built(builder().read_timeout(stall))?;
        let http_put = built(builder())?;
        Ok(Store {
            cfg,
            http,
            http_put,
            stall,
            down_until: Mutex::new(None),
        })
    }

    /// True while the store counts as down (a call failed less than `DOWN_SECS` ago).
    pub fn is_down(&self) -> bool {
        let mut d = self.down_until.lock().unwrap();
        match *d {
            Some(t) if Instant::now() < t => true,
            Some(_) => {
                *d = None;
                false
            }
            None => false,
        }
    }

    /// Counts the store as up again at once (tests; the next failed call marks it down again).
    pub fn reset_down(&self) {
        *self.down_until.lock().unwrap() = None;
    }

    fn note<T>(&self, r: S3Result<T>) -> S3Result<T> {
        match &r {
            Err(S3Error::Down(m)) => {
                tracing::warn!("s3: {m}");
                *self.down_until.lock().unwrap() =
                    Some(Instant::now() + Duration::from_secs(DOWN_SECS));
            }
            Ok(_) => *self.down_until.lock().unwrap() = None,
            Err(_) => {}
        }
        r
    }

    /// Full object name: the prefix, then `key`.
    pub fn full_key(&self, key: &str) -> String {
        if self.cfg.prefix.is_empty() {
            key.to_string()
        } else {
            format!("{}/{key}", self.cfg.prefix)
        }
    }

    fn path_of(&self, full_key: Option<&str>) -> String {
        match full_key {
            Some(k) => format!(
                "/{}/{}",
                uri_encode(&self.cfg.bucket, true),
                uri_encode(k, false)
            ),
            None => format!("/{}", uri_encode(&self.cfg.bucket, true)),
        }
    }

    async fn call(
        &self,
        method: reqwest::Method,
        full_key: Option<&str>,
        query: Vec<(String, String)>,
        extra: Vec<(String, String)>,
        body: Option<Vec<u8>>,
    ) -> S3Result<reqwest::Response> {
        let host = authority(&self.cfg.endpoint).to_string();
        let path = self.path_of(full_key);
        let body = body.unwrap_or_default();
        let payload = sha256_hex(&body);
        let date = amz_now();
        let mut headers = vec![
            ("host".to_string(), host),
            ("x-amz-content-sha256".to_string(), payload.clone()),
            ("x-amz-date".to_string(), date.clone()),
        ];
        headers.extend(extra);
        let auth = Signer {
            key_id: &self.cfg.key_id,
            secret: &self.cfg.secret,
            region: &self.cfg.region,
            amz_date: &date,
        }
        .authorization(method.as_str(), &path, &query, &headers, &payload);
        let qs = Signer::canonical_query(&query);
        let url = if qs.is_empty() {
            format!("{}{path}", self.cfg.endpoint)
        } else {
            format!("{}{path}?{qs}", self.cfg.endpoint)
        };
        let put = method == reqwest::Method::PUT;
        let client = if put { &self.http_put } else { &self.http };
        let mut rb = client.request(method, url).header("authorization", auth);
        for (k, v) in headers.iter().filter(|(k, _)| k != "host") {
            rb = rb.header(k.as_str(), v.as_str());
        }
        let r = if put {
            self.send_watched(rb, body).await?
        } else {
            rb.body(body)
                .send()
                .await
                .map_err(|e| S3Error::Down(e.to_string()))?
        };
        let s = r.status();
        if s.is_server_error() {
            return Err(S3Error::Down(format!("status {}", s.as_u16())));
        }
        Ok(r)
    }

    /// Sends an upload. However long it takes in total, it fails only after `stall` without progress.
    async fn send_watched(
        &self,
        rb: reqwest::RequestBuilder,
        body: Vec<u8>,
    ) -> S3Result<reqwest::Response> {
        let progress = Arc::new(Mutex::new(Instant::now()));
        let send = rb
            .body(reqwest::Body::wrap(WatchedBody {
                left: body.into(),
                progress: progress.clone(),
            }))
            .send();
        tokio::pin!(send);
        loop {
            let until = *progress.lock().unwrap() + self.stall;
            if Instant::now() >= until {
                return Err(S3Error::Down(format!(
                    "upload made no progress for {} s",
                    self.stall.as_secs()
                )));
            }
            tokio::select! {
                r = &mut send => return r.map_err(|e| S3Error::Down(e.to_string())),
                _ = tokio::time::sleep_until(until.into()) => {}
            }
        }
    }

    /// PUTs one body and checks the answer.
    async fn put(
        &self,
        full_key: &str,
        query: Vec<(String, String)>,
        extra: Vec<(String, String)>,
        body: Vec<u8>,
    ) -> S3Result<reqwest::Response> {
        let r = self
            .call(
                reqwest::Method::PUT,
                Some(full_key),
                query,
                extra,
                Some(body),
            )
            .await?;
        // a refusal's text is read here, and this client has no read timeout of its own
        tokio::time::timeout(self.stall, Self::ok(r))
            .await
            .map_err(|_| S3Error::Down("the answer to an upload did not end".into()))?
    }

    async fn ok(r: reqwest::Response) -> S3Result<reqwest::Response> {
        if r.status().is_success() {
            return Ok(r);
        }
        let s = r.status().as_u16();
        let body = r.text().await.unwrap_or_default();
        Err(S3Error::Refused(s, xml_tag(&body, "Code").unwrap_or(body)))
    }

    /// Size of an object, None when it is not there.
    pub async fn head(&self, key: &str) -> S3Result<Option<u64>> {
        let k = self.full_key(key);
        let r = async {
            let r = self
                .call(reqwest::Method::HEAD, Some(&k), vec![], vec![], None)
                .await?;
            if r.status().as_u16() == 404 {
                return Ok(None);
            }
            let r = Self::ok(r).await?;
            // the header itself: a HEAD answer has no body, so the body length would be 0
            Ok(r.headers()
                .get("content-length")
                .and_then(|v| v.to_str().ok())
                .and_then(|v| v.parse().ok()))
        }
        .await;
        self.note(r)
    }

    /// GET an object (a `Range` header passed on); the answer streams.
    pub async fn get(&self, key: &str, range: Option<&str>) -> S3Result<reqwest::Response> {
        let k = self.full_key(key);
        let extra = range
            .map(|r| vec![("range".to_string(), r.to_string())])
            .unwrap_or_default();
        let r = async {
            let r = self
                .call(reqwest::Method::GET, Some(&k), vec![], extra, None)
                .await?;
            if r.status().as_u16() == 416 {
                return Ok(r);
            }
            Self::ok(r).await
        }
        .await;
        self.note(r)
    }

    /// Deletes an object; an object that is not there counts as deleted.
    pub async fn delete(&self, key: &str) -> S3Result<()> {
        let k = self.full_key(key);
        let r = async {
            let r = self
                .call(reqwest::Method::DELETE, Some(&k), vec![], vec![], None)
                .await?;
            if r.status().as_u16() == 404 {
                return Ok(());
            }
            Self::ok(r).await.map(|_| ())
        }
        .await;
        self.note(r)
    }

    /// Uploads a file from disk: one PUT up to `PART_BYTES`, parts above. Returns the SHA-256 (hex) of what was
    /// sent. Each body is signed with its own hash. A failed upload alone does not mark the store down (on a slow
    /// line only big bodies fail, and moved files must stay readable): one small call then says whether it is.
    pub async fn put_file(
        &self,
        key: &str,
        path: &std::path::Path,
        ctype: &str,
    ) -> S3Result<String> {
        let r = self.put_file_inner(key, path, ctype).await;
        if matches!(r, Err(S3Error::Down(_))) {
            let _ = self.head(key).await;
            return r;
        }
        self.note(r)
    }

    async fn put_file_inner(
        &self,
        key: &str,
        path: &std::path::Path,
        ctype: &str,
    ) -> S3Result<String> {
        use tokio::io::AsyncReadExt;
        let k = self.full_key(key);
        let mut f = tokio::fs::File::open(path)
            .await
            .map_err(|e| S3Error::Refused(0, format!("local file: {e}")))?;
        let len = f
            .metadata()
            .await
            .map_err(|e| S3Error::Refused(0, format!("local file: {e}")))?
            .len();
        let ct = vec![("content-type".to_string(), ctype.to_string())];
        let mut whole = Sha256::new();
        if len <= PART_BYTES {
            let mut buf = Vec::with_capacity(len as usize);
            f.read_to_end(&mut buf)
                .await
                .map_err(|e| S3Error::Refused(0, format!("local file: {e}")))?;
            whole.update(&buf);
            self.put(&k, vec![], ct, buf).await?;
            return Ok(hex(&whole.finalize()));
        }
        let r = self
            .call(
                reqwest::Method::POST,
                Some(&k),
                vec![("uploads".into(), String::new())],
                ct,
                None,
            )
            .await?;
        let body = Self::ok(r)
            .await?
            .text()
            .await
            .map_err(|e| S3Error::Down(e.to_string()))?;
        let upload_id = xml_tag(&body, "UploadId")
            .ok_or_else(|| S3Error::Refused(0, "no UploadId in the answer".into()))?;
        let res: S3Result<String> = async {
            let mut etags = Vec::new();
            let mut n = 0u32;
            loop {
                let mut buf = Vec::with_capacity(PART_BYTES as usize);
                (&mut f)
                    .take(PART_BYTES)
                    .read_to_end(&mut buf)
                    .await
                    .map_err(|e| S3Error::Refused(0, format!("local file: {e}")))?;
                if buf.is_empty() {
                    break;
                }
                n += 1;
                whole.update(&buf);
                let r = self
                    .put(
                        &k,
                        vec![
                            ("partNumber".into(), n.to_string()),
                            ("uploadId".into(), upload_id.clone()),
                        ],
                        vec![],
                        buf,
                    )
                    .await?;
                let etag = r
                    .headers()
                    .get("etag")
                    .and_then(|v| v.to_str().ok())
                    .ok_or_else(|| S3Error::Refused(0, "a part got no ETag".into()))?
                    .to_string();
                etags.push(etag);
            }
            let mut xml = String::from("<CompleteMultipartUpload>");
            for (i, e) in etags.iter().enumerate() {
                xml.push_str(&format!(
                    "<Part><PartNumber>{}</PartNumber><ETag>{}</ETag></Part>",
                    i + 1,
                    xml_escape(e)
                ));
            }
            xml.push_str("</CompleteMultipartUpload>");
            let r = self
                .call(
                    reqwest::Method::POST,
                    Some(&k),
                    vec![("uploadId".into(), upload_id.clone())],
                    vec![],
                    Some(xml.into_bytes()),
                )
                .await?;
            let r = Self::ok(r).await?;
            // S3 may answer 200 with an error document
            let text = r.text().await.map_err(|e| S3Error::Down(e.to_string()))?;
            if text.contains("<Error>") {
                return Err(S3Error::Refused(
                    0,
                    xml_tag(&text, "Code").unwrap_or_default(),
                ));
            }
            Ok(hex(&whole.clone().finalize()))
        }
        .await;
        if res.is_err() {
            let _ = self
                .call(
                    reqwest::Method::DELETE,
                    Some(&k),
                    vec![("uploadId".into(), upload_id)],
                    vec![],
                    None,
                )
                .await;
        }
        res
    }

    /// One page of objects below the prefix (ListObjectsV2). Keys come back without the prefix.
    pub async fn list(&self, token: Option<&str>) -> S3Result<(Vec<Listed>, Option<String>)> {
        let mut q = vec![("list-type".to_string(), "2".to_string())];
        if !self.cfg.prefix.is_empty() {
            q.push(("prefix".into(), format!("{}/", self.cfg.prefix)));
        }
        if let Some(t) = token {
            q.push(("continuation-token".into(), t.to_string()));
        }
        let r = async {
            let r = self
                .call(reqwest::Method::GET, None, q, vec![], None)
                .await?;
            let text = Self::ok(r)
                .await?
                .text()
                .await
                .map_err(|e| S3Error::Down(e.to_string()))?;
            let strip = if self.cfg.prefix.is_empty() {
                String::new()
            } else {
                format!("{}/", self.cfg.prefix)
            };
            let items = xml_blocks(&text, "Contents")
                .into_iter()
                .filter_map(|b| {
                    let key = xml_unescape(&xml_tag(b, "Key")?);
                    Some(Listed {
                        key: key.strip_prefix(&strip).unwrap_or(&key).to_string(),
                        size: xml_tag(b, "Size")?.parse().ok()?,
                        last_modified: xml_tag(b, "LastModified").unwrap_or_default(),
                    })
                })
                .collect();
            let next = (xml_tag(&text, "IsTruncated").as_deref() == Some("true"))
                .then(|| xml_tag(&text, "NextContinuationToken"))
                .flatten();
            Ok((items, next))
        }
        .await;
        self.note(r)
    }

    /// A presigned GET on the public address, valid `secs` seconds, with the content type the browser gets.
    /// None when no public address is set.
    pub fn presign_get(&self, key: &str, ctype: &str, secs: u64) -> Option<String> {
        let public = self.cfg.public_url.as_deref()?;
        let host = authority(public);
        let path = self.path_of(Some(&self.full_key(key)));
        let date = amz_now();
        let qs = Signer {
            key_id: &self.cfg.key_id,
            secret: &self.cfg.secret,
            region: &self.cfg.region,
            amz_date: &date,
        }
        .presign(
            "GET",
            host,
            &path,
            &[("response-content-type".into(), ctype.into())],
            secs,
        );
        Some(format!("{public}{path}?{qs}"))
    }
}

// ---------------------------------------------------------------- tiny XML helpers (S3 answers only)

/// Text of the first `<tag>...</tag>`.
pub fn xml_tag(xml: &str, tag: &str) -> Option<String> {
    let open = format!("<{tag}>");
    let close = format!("</{tag}>");
    let s = xml.find(&open)? + open.len();
    let e = xml[s..].find(&close)? + s;
    Some(xml[s..e].to_string())
}

/// Every `<tag>...</tag>` block's inner text.
fn xml_blocks<'a>(xml: &'a str, tag: &str) -> Vec<&'a str> {
    let open = format!("<{tag}>");
    let close = format!("</{tag}>");
    let mut out = Vec::new();
    let mut rest = xml;
    while let Some(i) = rest.find(&open) {
        let s = i + open.len();
        let Some(e) = rest[s..].find(&close) else {
            break;
        };
        out.push(&rest[s..s + e]);
        rest = &rest[s + e + close.len()..];
    }
    out
}

fn xml_unescape(s: &str) -> String {
    s.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&apos;", "'")
        .replace("&amp;", "&")
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

#[cfg(test)]
mod tests {
    use super::*;

    // The examples of the AWS documentation "Signature Calculations for the Authorization Header" and "Query
    // String Authentication" (S3, us-east-1, 24 May 2013). The key pair is AWS's published example, not a secret.
    const EXAMPLE_ID: &str = "AKIAIOSFODNN7EXAMPLE";
    fn example_secret() -> String {
        ["wJalrXUtnFEMI", "K7MDENG", "bPxRfiCYEXAMPLEKEY"].join("/")
    }

    #[test]
    fn signs_the_aws_get_object_example() {
        let secret = example_secret();
        let s = Signer {
            key_id: EXAMPLE_ID,
            secret: &secret,
            region: "us-east-1",
            amz_date: "20130524T000000Z",
        };
        let empty = sha256_hex(b"");
        let auth = s.authorization(
            "GET",
            "/test.txt",
            &[],
            &[
                ("host".into(), "examplebucket.s3.amazonaws.com".into()),
                ("range".into(), "bytes=0-9".into()),
                ("x-amz-content-sha256".into(), empty.clone()),
                ("x-amz-date".into(), "20130524T000000Z".into()),
            ],
            &empty,
        );
        assert!(auth.ends_with("=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"));
        assert!(auth.contains("SignedHeaders=host;range;x-amz-content-sha256;x-amz-date"));
    }

    #[test]
    fn presigns_the_aws_query_example() {
        let secret = example_secret();
        let s = Signer {
            key_id: EXAMPLE_ID,
            secret: &secret,
            region: "us-east-1",
            amz_date: "20130524T000000Z",
        };
        let q = s.presign(
            "GET",
            "examplebucket.s3.amazonaws.com",
            "/test.txt",
            &[],
            86400,
        );
        assert!(q.ends_with("=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"));
    }

    fn env(pairs: &[(&str, String)]) -> impl Fn(&str) -> Option<String> {
        let m: HashMap<String, String> = pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.clone()))
            .collect();
        move |k: &str| m.get(k).cloned()
    }

    #[test]
    fn settings_empty_mean_off_and_half_set_refuse() {
        assert!(from_env(env(&[])).unwrap().is_none());
        let e = from_env(env(&[("S3_BUCKET", "b".into())])).unwrap_err();
        assert!(e.contains("ORCH_PUBLISH_S3_ENDPOINT"), "{e}");
        let e = from_env(env(&[("S3_ENDPOINT", "https://s3.example".into())])).unwrap_err();
        assert!(e.contains("ORCH_PUBLISH_S3_BUCKET"), "{e}");
    }

    #[test]
    fn settings_read_the_secret_from_a_file() {
        let d = tempfile::tempdir().unwrap();
        let f = d.path().join("s3-secret");
        std::fs::write(&f, "  abc\n").unwrap();
        let base = vec![
            ("S3_ENDPOINT", "https://s3.example/".to_string()),
            ("S3_BUCKET", "orch-publish".to_string()),
            ("S3_KEY_ID", "id1".to_string()),
            ("S3_SECRET_FILE", f.to_string_lossy().into_owned()),
        ];
        let c = from_env(env(&base)).unwrap().unwrap();
        assert_eq!(c.endpoint, "https://s3.example");
        assert_eq!(c.secret, "abc");
        assert_eq!(c.threshold, 10 << 20);
        assert_eq!(c.region, "garage");
        assert!(
            !format!("{c:?}").contains("abc"),
            "Debug never shows the secret"
        );
        let mut bad = base.clone();
        bad.push(("S3_PUBLIC_URL", "http://files.example".into()));
        assert!(from_env(env(&bad)).unwrap_err().contains("https"));
        let mut bad = base.clone();
        bad.push(("S3_THRESHOLD", "big".into()));
        assert!(from_env(env(&bad)).is_err());
        let mut bad = base.clone();
        bad[0].1 = "https://s3.example/path".into();
        assert!(from_env(env(&bad)).is_err());
    }

    #[test]
    fn plain_http_only_on_this_computer_or_a_private_network() {
        for ok in [
            "https://s3.example.com",
            "http://127.0.0.1:3900",
            "http://localhost:3900",
            "http://10.0.0.5:3900",
            "http://100.64.1.2",
            "http://[::1]:3900",
            "http://[fd00::5]:3900",
            "http://garage:3900",
            "http://s3.office.internal",
        ] {
            assert!(https_or_private(ok), "{ok}");
        }
        for bad in [
            "http://s3.example.com",
            "http://8.8.8.8:3900",
            "http://[2001:db8::1]:3900",
            "http://134744072",
            "http://localhost@s3.example.com",
            "http://internal.example.com",
            "http://",
        ] {
            assert!(!https_or_private(bad), "{bad}");
        }
        // the start stops, and says which setting
        let e = from_env(env(&[("S3_ENDPOINT", "http://s3.example".into())])).unwrap_err();
        assert!(
            e.contains("ORCH_PUBLISH_S3_ENDPOINT") && e.contains("https"),
            "{e}"
        );
    }

    #[test]
    fn sizes_parse() {
        assert_eq!(parse_size("10MB"), Some(10 << 20));
        assert_eq!(parse_size("500 kb"), Some(500 << 10));
        assert_eq!(parse_size("1GB"), Some(1 << 30));
        assert_eq!(parse_size("4096"), Some(4096));
        assert_eq!(parse_size("0"), None);
        assert_eq!(parse_size("ten"), None);
    }

    #[test]
    fn apps_parse() {
        let a = parse_apps("travel=off, big=50MB").unwrap();
        assert_eq!(a.get("travel"), Some(&None));
        assert_eq!(a.get("big"), Some(&Some(50 << 20)));
        assert!(parse_apps("Travel=off").is_err());
        assert!(parse_apps("travel").is_err());
    }

    #[test]
    fn encodes_object_paths() {
        assert_eq!(uri_encode("ws/a b/ü?.mp4", false), "ws/a%20b/%C3%BC%3F.mp4");
        assert_eq!(uri_encode("a/b", true), "a%2Fb");
    }

    #[test]
    fn reads_list_answers() {
        let x = "<ListBucketResult><IsTruncated>true</IsTruncated><Contents><Key>a&amp;b</Key><Size>3</Size>\
                 <LastModified>2026-12-01T00:00:00.000Z</LastModified></Contents><Contents><Key>c</Key><Size>4</Size>\
                 </Contents><NextContinuationToken>t1</NextContinuationToken></ListBucketResult>";
        let b = xml_blocks(x, "Contents");
        assert_eq!(b.len(), 2);
        assert_eq!(xml_unescape(&xml_tag(b[0], "Key").unwrap()), "a&b");
        assert_eq!(xml_tag(x, "NextContinuationToken").as_deref(), Some("t1"));
    }
}
