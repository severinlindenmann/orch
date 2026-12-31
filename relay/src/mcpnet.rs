//! What the relay itself asks of the outside for a shared MCP server's sign-in (ORCH-5190, contracts/mcp-shared.md
//! section 6): https and public addresses only, looked up and pinned for each connection, no redirect, no proxy, a
//! small answer in a short time. No test switch opens it to this computer; tests put a fake `Web` in.
use crate::subs_push::{public_ip, resolve_public};
use reqwest::{Client, ClientBuilder, Method, Url};
use std::net::IpAddr;
use std::time::Duration;

const CONNECT: Duration = Duration::from_secs(5);
/// One question from the look-up to the last byte.
const WHOLE: Duration = Duration::from_secs(15);
/// The biggest answer read.
const ANSWER_MAX: usize = 1024 * 1024;
const URL_MAX: usize = 2000;

/// One question. No `Debug`: headers and body hold secrets.
pub struct Ask {
    pub method: Method,
    pub url: String,
    pub headers: Vec<(&'static str, String)>,
    pub body: Vec<u8>,
}

pub struct Answer {
    pub status: u16,
    /// every `WWW-Authenticate` value
    pub www: Vec<String>,
    pub body: Vec<u8>,
}

/// Why there is no answer; never the address or anything the other side wrote.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum NetErr {
    /// not a public https address
    Refused,
    /// not reached, or too slow
    Away,
    TooBig,
}

#[async_trait::async_trait]
pub trait Web: Send + Sync {
    async fn ask(&self, q: Ask) -> Result<Answer, NetErr>;
}

/// A plain public https address: no login, no `#`, nothing a browser would read as another host than the one shown.
/// A name is looked up later, for each connection (`client_for`).
pub fn check(raw: &str) -> Option<Url> {
    let plain = raw.len() <= URL_MAX && raw.bytes().all(|b| b.is_ascii_graphic() && b != b'\\');
    let u = Url::parse(raw).ok().filter(|_| plain)?;
    if u.scheme() != "https"
        || !u.username().is_empty()
        || u.password().is_some()
        || u.fragment().is_some()
    {
        return None;
    }
    let ok = match u.host()? {
        url::Host::Ipv4(a) => public_ip(IpAddr::V4(a)),
        url::Host::Ipv6(a) => public_ip(IpAddr::V6(a)),
        url::Host::Domain(d) => {
            let d = d.trim_end_matches('.');
            d.contains('.') && !d.ends_with(".localhost")
        }
    };
    ok.then_some(u)
}

pub(crate) fn guarded() -> ClientBuilder {
    Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .referer(false)
        .no_proxy()
        // HTTP/2 sends the headers, sign-in and marked arguments included, before the body is asked for; HTTP/1 sends
        // both or nothing, and `mcpwire::Latch` stands in the body
        .http1_only()
        .connect_timeout(CONNECT)
}

/// A client that reaches only the addresses just looked up for this one, all of them public. It has no limit for
/// the whole call: the caller sets one.
pub async fn client_for(u: &Url) -> Result<Client, NetErr> {
    let mut b = guarded().https_only(true);
    if let Some(url::Host::Domain(host)) = u.host() {
        let found = resolve_public(host, u.port_or_known_default().unwrap_or(443)).await;
        let found = found.map_err(|why| match why.as_str() {
            "private address" => NetErr::Refused,
            _ => NetErr::Away,
        })?;
        b = b.resolve_to_addrs(host, &found);
    }
    b.build().map_err(|_| NetErr::Away)
}

async fn send(client: Client, u: Url, q: Ask) -> Result<Answer, NetErr> {
    let mut req = client
        .request(q.method, u)
        .header("user-agent", "orch-relay");
    for (k, v) in q.headers {
        req = req.header(k, v);
    }
    // an error of the client names the address: it is dropped here, never logged
    let mut r = req.body(q.body).send().await.map_err(|_| NetErr::Away)?;
    let www = r.headers().get_all("www-authenticate").iter();
    let mut out = Answer {
        status: r.status().as_u16(),
        www: www
            .filter_map(|v| v.to_str().ok().map(str::to_string))
            .collect(),
        body: vec![],
    };
    while let Some(part) = r.chunk().await.map_err(|_| NetErr::Away)? {
        if out.body.len() + part.len() > ANSWER_MAX {
            return Err(NetErr::TooBig);
        }
        out.body.extend_from_slice(&part);
    }
    Ok(out)
}

/// The real one.
pub struct Https;

#[async_trait::async_trait]
impl Web for Https {
    async fn ask(&self, q: Ask) -> Result<Answer, NetErr> {
        let u = check(&q.url).ok_or(NetErr::Refused)?;
        let whole = async { send(client_for(&u).await?, u, q).await };
        tokio::time::timeout(WHOLE, whole)
            .await
            .unwrap_or(Err(NetErr::Away))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{response::Redirect, routing::get, Router};

    fn get_of(url: &str) -> Ask {
        Ask {
            method: Method::GET,
            url: url.into(),
            headers: vec![("authorization", "Bearer secret".into())],
            body: vec![],
        }
    }

    #[test]
    fn only_plain_public_https_addresses() {
        for ok in ["https://mcp.example.com/mcp", "https://8.8.8.8:8443/x"] {
            assert!(check(ok).is_some(), "{ok}");
        }
        for bad in [
            "http://mcp.example.com/",
            "http://127.0.0.1:18123/", // also not with the push test switch
            "https://127.0.0.1/",
            "https://2130706433/",
            "https://0x7f.1/",
            "https://10.0.0.4/",
            "https://100.64.1.2/",
            "https://169.254.169.254/latest",
            "https://[::1]/",
            "https://[::ffff:10.0.0.1]/",
            "https://localhost/",
            "https://localhost./",
            "https://api.localhost/",
            "https://intranet/",
            "https://me:pw@mcp.example.com/",
            "https://mcp.example.com/#x",
            "https://mcp.example.com\\@evil.example/",
            "https://mcp.example.com/a b",
            "https://m\u{fc}ller.example/",
            "javascript:alert(1)",
            "",
        ] {
            assert!(check(bad).is_none(), "{bad}");
        }
    }

    #[tokio::test]
    async fn a_name_that_leads_to_this_computer_is_not_called() {
        // a public looking name (RFC 6761 names always lead here), checked at the look-up
        let u = Url::parse("https://localhost:9/").unwrap();
        assert_eq!(client_for(&u).await.err(), Some(NetErr::Refused));
        for bad in ["https://127.0.0.1:9/", "http://example.com/"] {
            assert_eq!(Https.ask(get_of(bad)).await.err(), Some(NetErr::Refused));
        }
    }

    #[tokio::test]
    async fn no_redirect_is_followed_and_a_big_answer_is_cut() {
        let app = Router::new()
            .route("/away", get(|| async { Redirect::temporary("/there") }))
            .route("/there", get(|| async { "reached" }))
            .route("/big", get(|| async { "x".repeat(ANSWER_MAX + 1) }))
            .route("/full", get(|| async { "x".repeat(ANSWER_MAX) }));
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let at = format!("http://{}", l.local_addr().unwrap());
        tokio::spawn(async move { axum::serve(l, app).await });
        let ask = |path: &str| {
            let u = format!("{at}{path}");
            send(
                guarded().build().unwrap(),
                Url::parse(&u).unwrap(),
                get_of(&u),
            )
        };
        let r = ask("/away").await.unwrap();
        assert_eq!((r.status, r.body.len()), (307, 0));
        assert_eq!(ask("/full").await.unwrap().body.len(), ANSWER_MAX);
        assert_eq!(ask("/big").await.err(), Some(NetErr::TooBig));
    }
}
