//! The relay's own connection to a shared MCP server (ORCH-5191, contracts/mcp-shared.md sections 4 to 6): one message
//! out, made anew, and what comes back, read with its limits. Nothing here logs: an error of the connection names the
//! address, so it is dropped.
use crate::mcpnet::NetErr;
use crate::mcpshared::Access;
use crate::state::AppState;
use axum::body::Bytes;
use axum::http::{HeaderMap, HeaderName, HeaderValue};
use reqwest::{Body, Client, Method, Response, Url};
use serde_json::{json, Value};
use std::pin::Pin;
use std::sync::atomic::{AtomicU8, Ordering::SeqCst};
use std::sync::Arc;
use std::task::{Context, Poll};

pub const NEWER: &str = "2026-07-28";
/// Versions with `initialize`, the newest first.
pub const OLDER: [&str; 3] = ["2025-11-25", "2025-06-18", "2025-03-26"];

pub const CALL_MAX: usize = 1024 * 1024;
pub const ANSWER_MAX: u64 = 16 * 1024 * 1024;
pub const VALUES_MAX: usize = 100_000;
pub const DEEP: usize = 64;

/// Reaches the outside; tests put one in that leads to a server of their own.
#[async_trait::async_trait]
pub trait Dial: Send + Sync {
    async fn client(&self, url: &str) -> Result<(Client, Url), NetErr>;
}

/// The real one: a public https address, looked up now and pinned.
pub struct Public;

#[async_trait::async_trait]
impl Dial for Public {
    async fn client(&self, url: &str) -> Result<(Client, Url), NetErr> {
        let u = crate::mcpnet::check(url).ok_or(NetErr::Refused)?;
        Ok((crate::mcpnet::client_for(&u).await?, u))
    }
}

// ---------- one message out ----------

const WAITING: u8 = 0;
const SENT: u8 = 1;
const SHUT: u8 = 2;

/// Decides once whether a call goes out. The message leaves only through `go`, so after `shut` said "never sent" it
/// surely was not, headers included (HTTP/1 only, see `mcpnet::guarded`), and nothing sends it twice.
pub struct Latch {
    state: AtomicU8,
    /// asked right before the first byte of the message: may it still go?
    may: Box<dyn Fn() -> bool + Send + Sync>,
}

impl Latch {
    pub fn new(may: impl Fn() -> bool + Send + Sync + 'static) -> Arc<Latch> {
        Arc::new(Latch {
            state: AtomicU8::new(WAITING),
            may: Box::new(may),
        })
    }

    fn go(&self) -> bool {
        if !(self.may)() {
            self.shut();
            return false;
        }
        self.state
            .compare_exchange(WAITING, SENT, SeqCst, SeqCst)
            .is_ok()
    }

    /// Nothing goes out from now on. True when nothing did.
    pub fn shut(&self) -> bool {
        match self.state.compare_exchange(WAITING, SHUT, SeqCst, SeqCst) {
            Ok(_) => true,
            Err(was) => was == SHUT,
        }
    }
}

/// A message that leaves once, through its latch.
struct Once {
    data: Option<Bytes>,
    latch: Arc<Latch>,
}

impl http_body::Body for Once {
    type Data = Bytes;
    type Error = std::io::Error;

    fn poll_frame(
        mut self: Pin<&mut Self>,
        _: &mut Context<'_>,
    ) -> Poll<Option<Result<http_body::Frame<Bytes>, std::io::Error>>> {
        let Some(d) = self.data.take() else {
            return Poll::Ready(None);
        };
        Poll::Ready(Some(if self.latch.go() {
            Ok(http_body::Frame::data(d))
        } else {
            Err(std::io::Error::other("not sent"))
        }))
    }

    fn is_end_stream(&self) -> bool {
        self.data.is_none()
    }

    fn size_hint(&self) -> http_body::SizeHint {
        http_body::SizeHint::with_exact(self.data.as_ref().map_or(0, |d| d.len() as u64))
    }
}

/// No answer came. Why is not said: an error of the connection names the address.
#[derive(Debug)]
pub struct NotReached;

/// The real server for one call: a connection to the address looked up now, and the sign-in. No `Debug`.
#[derive(Clone)]
pub struct Peer {
    client: Client,
    url: Url,
    access: Access,
}

impl Peer {
    pub async fn dial(app: &AppState, url: &str, access: Access) -> Result<Peer, NetErr> {
        let set = app.mcp_shared.dial.lock().unwrap().clone();
        let dial = set.unwrap_or_else(|| Arc::new(Public));
        let (client, url) = dial.client(url).await?;
        Ok(Peer {
            client,
            url,
            access,
        })
    }

    pub fn with(&self, access: Access) -> Peer {
        Peer {
            access,
            ..self.clone()
        }
    }

    /// One message, or `None` for the end of a session. Every header is made here; none is copied from anybody.
    pub async fn send(
        &self,
        headers: &[(String, String)],
        msg: Option<(&Value, Arc<Latch>)>,
    ) -> Result<Response, NotReached> {
        let mut h = HeaderMap::new();
        h.insert("user-agent", HeaderValue::from_static("orch-relay"));
        h.insert(
            "accept",
            HeaderValue::from_static("application/json, text/event-stream"),
        );
        let mut secret = HeaderValue::from_str(&self.access.value).map_err(|_| NotReached)?;
        secret.set_sensitive(true);
        let name = HeaderName::from_bytes(self.access.header.as_bytes()).map_err(|_| NotReached)?;
        for (k, v) in headers {
            let k = HeaderName::from_bytes(k.as_bytes()).map_err(|_| NotReached)?;
            h.insert(k, HeaderValue::from_str(v).map_err(|_| NotReached)?);
        }
        // last: nothing above can take its place
        h.insert(name, secret);
        let req = match msg {
            None => self.client.request(Method::DELETE, self.url.clone()),
            Some((v, latch)) => {
                h.insert("content-type", HeaderValue::from_static("application/json"));
                let data = Some(Bytes::from(v.to_string()));
                self.client
                    .request(Method::POST, self.url.clone())
                    .body(Body::wrap(Once { data, latch }))
            }
        };
        req.headers(h).send().await.map_err(|_| NotReached)
    }

    /// A small message of the relay itself; what comes back is not looked at.
    pub async fn tell(&self, headers: &[(String, String)], v: &Value) {
        let _ = self.send(headers, Some((v, Latch::new(|| true)))).await;
    }
}

// ---------- what comes back ----------

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Broke {
    /// cut, or nothing an MCP client could read
    Lost,
    TooBig,
}

/// The messages of one answer: a single one, or a stream of them.
pub struct Reader {
    r: Response,
    stream: bool,
    /// every byte read so far
    pub read: u64,
    buf: Vec<u8>,
    /// where the next line starts, and how far the search for its end came
    from: usize,
    seen: usize,
    data: Vec<u8>,
    done: bool,
}

impl Reader {
    pub fn new(r: Response) -> Result<Reader, Broke> {
        let head = |k: &str| {
            let v = r.headers().get(k).and_then(|v| v.to_str().ok());
            v.unwrap_or("").trim().to_ascii_lowercase()
        };
        // the relay asked for no packing, so a packed answer is not for it
        if !matches!(head("content-encoding").as_str(), "" | "identity") {
            return Err(Broke::Lost);
        }
        let kind = head("content-type");
        let stream = match kind.split(';').next().unwrap_or("").trim() {
            "text/event-stream" => true,
            "application/json" => false,
            _ => return Err(Broke::Lost),
        };
        Ok(Reader {
            r,
            stream,
            read: 0,
            buf: vec![],
            from: 0,
            seen: 0,
            data: vec![],
            done: false,
        })
    }

    async fn more(&mut self) -> Result<bool, Broke> {
        let Some(part) = self.r.chunk().await.map_err(|_| Broke::Lost)? else {
            return Ok(false);
        };
        self.read += part.len() as u64;
        if self.read > ANSWER_MAX {
            return Err(Broke::TooBig);
        }
        // the lines already read go together, so many short ones cost no more than few long ones
        self.buf.drain(..self.from);
        self.seen -= self.from;
        self.from = 0;
        self.buf.extend_from_slice(&part);
        Ok(true)
    }

    /// The next message; `None` at the end.
    pub async fn next(&mut self) -> Result<Option<Value>, Broke> {
        if self.done {
            return Ok(None);
        }
        if !self.stream {
            while self.more().await? {}
            self.done = true;
            return read_json(&std::mem::take(&mut self.buf)).map(Some);
        }
        loop {
            while let Some(at) = self.buf[self.seen..].iter().position(|b| *b == b'\n') {
                let end = self.seen + at;
                let line = &self.buf[self.from..end];
                let line = line.strip_suffix(b"\r").unwrap_or(line);
                let blank = line.is_empty();
                if let Some(d) = line.strip_prefix(b"data:") {
                    if !self.data.is_empty() {
                        self.data.push(b'\n');
                    }
                    self.data
                        .extend_from_slice(d.strip_prefix(b" ").unwrap_or(d));
                }
                (self.from, self.seen) = (end + 1, end + 1);
                if blank && !self.data.is_empty() {
                    return read_json(&std::mem::take(&mut self.data)).map(Some);
                }
            }
            self.seen = self.buf.len();
            if !self.more().await? {
                self.done = true; // an event without its blank line was cut
                return Ok(None);
            }
        }
    }
}

/// What a JSON text holds, counted before anything is built from it: a small text can become a hundred times its size
/// in memory.
#[derive(Default)]
pub struct Shape {
    /// texts, numbers, yes/no, empty ones, lists and objects; not the names in objects
    pub values: usize,
    pub deep: usize,
    /// where whole numbers stand that need more than 64 bits
    pub big: Vec<std::ops::Range<usize>>,
}

pub fn shape(raw: &[u8]) -> Shape {
    let (mut s, mut deep, mut i) = (Shape::default(), 0usize, 0);
    while i < raw.len() {
        let from = i;
        i += 1;
        match raw[from] {
            b'"' => {
                while i < raw.len() && raw[i] != b'"' {
                    i += if raw[i] == b'\\' { 2 } else { 1 };
                }
                i += 1;
                let mut after = raw.get(i..).unwrap_or(&[]).iter();
                let next = after.find(|b| !b.is_ascii_whitespace());
                s.values += usize::from(next != Some(&b':'));
            }
            b'{' | b'[' => {
                s.values += 1;
                deep += 1;
                s.deep = s.deep.max(deep);
            }
            b'}' | b']' => deep = deep.saturating_sub(1),
            b'-' | b'0'..=b'9' => {
                let in_number =
                    |b: &u8| matches!(b, b'0'..=b'9' | b'.' | b'e' | b'E' | b'+' | b'-');
                while raw.get(i).is_some_and(in_number) {
                    i += 1;
                }
                s.values += 1;
                let t = std::str::from_utf8(&raw[from..i]).unwrap_or("");
                // only what JSON calls a whole number; anything else stays and cannot be read
                let digits = t.strip_prefix('-').unwrap_or(t);
                let whole = digits.bytes().all(|b| b.is_ascii_digit())
                    && !matches!(digits.as_bytes(), [] | [b'0', ..]);
                // the list stays small: over the limit of values nothing is read anyway
                if whole
                    && t.parse::<i64>().is_err()
                    && t.parse::<u64>().is_err()
                    && s.values <= VALUES_MAX
                {
                    s.big.push(from..i);
                }
            }
            b'a'..=b'z' => {
                while raw.get(i).is_some_and(u8::is_ascii_lowercase) {
                    i += 1;
                }
                s.values += 1;
            }
            _ => {}
        }
    }
    s
}

/// One message of the server. A whole number beyond 64 bits is handed on as text with every digit: rounded it could
/// name another thing.
pub fn read_json(raw: &[u8]) -> Result<Value, Broke> {
    let s = shape(raw);
    if s.values > VALUES_MAX {
        return Err(Broke::TooBig);
    }
    let mut out = Vec::with_capacity(raw.len() + 2 * s.big.len());
    let mut from = 0;
    for r in s.big {
        out.extend_from_slice(&raw[from..r.start]);
        out.push(b'"');
        out.extend_from_slice(&raw[r.clone()]);
        out.push(b'"');
        from = r.end;
    }
    out.extend_from_slice(&raw[from..]);
    serde_json::from_slice(&out).map_err(|_| Broke::Lost)
}

// ---------- the relay's own small questions ----------

/// What a question of the relay itself came to: the status, the server's session, the result.
pub struct Said {
    pub status: u16,
    pub session: Option<String>,
    pub result: Option<Value>,
}

/// A question with an id of its own: a session may not see one twice, and it says nothing about who asks.
pub fn ask_msg(method: &str, params: Value) -> Value {
    json!({"jsonrpc": "2.0", "id": crate::util::rand_id("", 16), "method": method, "params": params})
}

/// The answer to the question with this id.
pub fn answers(m: &Value, id: &Value) -> bool {
    m["id"] == *id && m.get("method").is_none()
}

/// Ask and read the one answer. `None`: not reached, or nothing readable.
pub async fn ask(peer: &Peer, headers: &[(String, String)], msg: &Value) -> Option<Said> {
    let r = peer
        .send(headers, Some((msg, Latch::new(|| true))))
        .await
        .ok()?;
    let status = r.status().as_u16();
    let session = r.headers().get("mcp-session-id");
    // visible characters only, as MCP says; anything else is no session
    let session = session
        .and_then(|v| v.to_str().ok())
        .filter(|v| (1..=1024).contains(&v.len()))
        .map(str::to_string);
    let mut said = Said {
        status,
        session,
        result: None,
    };
    if status != 200 {
        return Some(said);
    }
    let mut reader = Reader::new(r).ok()?;
    while let Some(m) = reader.next().await.ok()? {
        if answers(&m, &msg["id"]) {
            said.result = m.get("result").filter(|r| r.is_object()).cloned();
            break;
        }
    }
    Some(said)
}

/// `_meta` of the relay's own messages to a newer server: no capabilities, so it asks nobody anything.
pub fn own_meta() -> Value {
    json!({"io.modelcontextprotocol/protocolVersion": NEWER,
        "io.modelcontextprotocol/clientInfo": {"name": "orch-relay", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {}})
}

pub fn newer_headers(method: &str) -> Vec<(String, String)> {
    vec![
        ("mcp-protocol-version".into(), NEWER.into()),
        ("mcp-method".into(), method.into()),
    ]
}

pub fn older_headers(version: &str, session: Option<&str>) -> Vec<(String, String)> {
    let mut h = vec![("mcp-protocol-version".to_string(), version.to_string())];
    h.extend(session.map(|s| ("mcp-session-id".to_string(), s.to_string())));
    h
}

/// A session at an older server, opened by the relay with its own words.
#[derive(Clone)]
pub struct Opened {
    /// `None`: this server keeps no sessions
    pub session: Option<String>,
    pub version: String,
}

/// `initialize` and `notifications/initialized`. The status when it did not work, 0 = not reached or not readable.
pub async fn open(peer: &Peer) -> Result<Opened, u16> {
    let params = json!({"protocolVersion": OLDER[0], "capabilities": {},
        "clientInfo": {"name": "orch-relay", "version": "1"}});
    let said = ask(
        peer,
        &older_headers(OLDER[0], None),
        &ask_msg("initialize", params),
    )
    .await
    .ok_or(0u16)?;
    let result = said.result.ok_or(said.status)?;
    let version = result["protocolVersion"].as_str().unwrap_or("");
    if !OLDER.contains(&version) {
        return Err(0);
    }
    let o = Opened {
        session: said.session,
        version: version.into(),
    };
    let h = older_headers(&o.version, o.session.as_deref());
    let ready = json!({"jsonrpc": "2.0", "method": "notifications/initialized"});
    peer.tell(&h, &ready).await;
    Ok(o)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_a_text_holds_is_counted_before_it_is_built() {
        let s = shape(br#"{"a": [1, -2.5, "x:\"", true, null], "b" : {"c": "d"}}"#);
        assert_eq!((s.values, s.deep, s.big.len()), (9, 2, 0));
        let many = format!("[{}0]", "0,".repeat(VALUES_MAX - 2));
        assert_eq!(shape(many.as_bytes()).values, VALUES_MAX);
        assert!(read_json(many.as_bytes()).is_ok());
        let more = format!("[{}0]", "0,".repeat(VALUES_MAX - 1));
        assert_eq!(read_json(more.as_bytes()).err(), Some(Broke::TooBig));
        for cut in [
            "\"",
            "\"\\",
            "[\"a",
            "-",
            "{\"a\":",
            "1-2",
            "099999999999999999999",
            "--99999999999999999999",
        ] {
            assert_eq!(read_json(cut.as_bytes()).err(), Some(Broke::Lost), "{cut}");
        }
    }

    #[test]
    fn a_number_beyond_64_bits_keeps_its_digits_as_text() {
        let v = read_json(
            br#"{"a":[18446744073709551616,18446744073709551615,-9223372036854775809,1e3],"t":"99999999999999999999"}"#,
        );
        assert_eq!(
            v.unwrap(),
            json!({"a": ["18446744073709551616", 18446744073709551615u64, "-9223372036854775809", 1000.0],
                "t": "99999999999999999999"})
        );
    }

    #[tokio::test]
    async fn a_call_that_may_not_go_sends_no_byte_not_even_a_header() {
        use tokio::io::AsyncReadExt;
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let peer = Peer {
            client: crate::mcpnet::guarded().build().unwrap(),
            url: Url::parse(&format!("http://{}/mcp", l.local_addr().unwrap())).unwrap(),
            access: Access {
                header: "authorization".into(),
                value: "Bearer secret".into(),
                signin_id: "a".into(),
            },
        };
        for allowed in [false, true] {
            let latch = Latch::new(move || allowed);
            let (p, g) = (peer.clone(), latch.clone());
            let call = tokio::spawn(async move {
                let h = newer_headers("tools/call");
                let _ = p.send(&h, Some((&json!({"a": 1}), g))).await;
            });
            let (mut tcp, _) = l.accept().await.unwrap();
            let mut got = vec![0; 4096];
            let n = tcp.read(&mut got).await.unwrap_or(0);
            assert_eq!((n > 0, latch.shut()), (allowed, !allowed));
            drop(tcp);
            call.await.unwrap();
        }
    }

    #[test]
    fn a_shut_latch_never_opens_and_an_open_one_opens_once() {
        let g = Latch::new(|| true);
        assert!(g.go() && !g.go() && !g.shut());
        let g = Latch::new(|| true);
        assert!(g.shut() && !g.go() && g.shut());
        let g = Latch::new(|| false);
        assert!(!g.go() && g.shut());
    }
}
