//! The relay as the one that signs in to an MCP server with the team account (ORCH-5190; MCP authorization spec,
//! OAuth 2.1 with PKCE S256). The same steps as a workspace's own sign-in (workspace/src/orch/mcpoauth.py): ask the
//! server, find its sign-in server (RFC 9728, RFC 8414), choose the client, build the page's address, exchange the
//! code, renew, take back (RFC 7009). Nothing is kept here; `mcpshared.rs` does that.
//!
//! No text that leaves this file holds a secret, an address or what the other side wrote.
use crate::mcpnet::{check, Answer, Ask, NetErr, Web};
use crate::util::*;
use base64::engine::general_purpose::{
    STANDARD as B64, URL_SAFE as B64PAD, URL_SAFE_NO_PAD as B64URL,
};
use base64::Engine;
use reqwest::{Method, Url};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;

const MCP_VERSION: &str = "2025-11-25";
/// Google gives a renewal right only when asked for offline access, on a repeat only after new consent.
const GOOGLE: &str = "accounts.google.com";
const SECRET_MAX: usize = 16 * 1024;

/// Why a step did not work: the words for the admin, and whether trying again can help.
#[derive(Debug, Clone, PartialEq)]
pub enum Fail {
    /// not reached or not ready: later it may work
    Later(String),
    /// it cannot work like this
    No(String),
    /// the sign-in server took the right back (`invalid_grant`): sign in again
    Ended,
    /// it does not know this client any more
    UnknownClient,
}

impl Fail {
    pub fn words(self) -> String {
        match self {
            Fail::Later(s) | Fail::No(s) => s,
            Fail::Ended => "The sign-in server refused this sign-in. Start again.".into(),
            Fail::UnknownClient => {
                "The sign-in server does not know this client. Check the client ID and secret, then start again.".into()
            }
        }
    }
}

fn no(s: &str) -> Fail {
    Fail::No(s.into())
}

fn net(e: NetErr) -> Fail {
    match e {
        NetErr::Refused => no("This server or its sign-in server has no public https address."),
        NetErr::Away => Fail::Later(
            "The server or its sign-in server can't be reached right now. Try again.".into(),
        ),
        NetErr::TooBig => no("The sign-in server sent an answer that is too big."),
    }
}

/// Where and how to sign in to one MCP server.
#[derive(Clone)]
pub struct Place {
    pub issuer: String,
    pub page: Url,
    pub token: String,
    pub register: Option<String>,
    pub revoke: Option<String>,
    who: Option<String>,
    pub scope: Option<String>,
    pub resource: String,
    pub reads_description: bool,
    says_iss: bool,
    methods: Vec<String>,
}

/// The client the relay is at one sign-in server. No `Debug`: it holds a secret.
#[derive(Clone, Serialize, Deserialize, PartialEq)]
pub struct Client {
    /// the sign-in server it is for: its secret goes nowhere else
    pub issuer: String,
    pub id: String,
    pub secret: Option<String>,
    pub back: String,
    /// `own` (the admin's), `described` or `registered`
    pub how: String,
    /// when a registered secret runs out
    pub ends: Option<i64>,
}

/// What a sign-in or a renewal gives. No `Debug`.
pub struct Tokens {
    pub access: String,
    pub renewal: Option<String>,
    pub ends_at: Option<i64>,
    pub account: Option<String>,
}

/// What a kept sign-in needs to be renewed and taken back; found once, at the sign-in, never looked up again.
#[derive(Clone, Serialize, Deserialize)]
pub struct Renewal {
    pub client: Client,
    pub token: String,
    pub revoke: Option<String>,
    pub resource: String,
    pub methods: Vec<String>,
}

/// One secret text that can stand in a header: visible ASCII, no space.
pub fn secret_ok(s: &str) -> bool {
    !s.is_empty() && s.len() <= SECRET_MAX && s.bytes().all(|b| b.is_ascii_graphic())
}

/// What stands in an answer instead of a secret (contract 4.4).
pub const HIDDEN: &str = "[hidden]";

/// A secret the relay may keep: never shorter than what hides it, or a server whose sign-in is one letter could make
/// its answers grow without end.
pub fn keepable(s: &str) -> bool {
    s.len() >= HIDDEN.len() && secret_ok(s)
}

fn doc(a: &Answer) -> Option<Value> {
    serde_json::from_slice(&a.body)
        .ok()
        .filter(Value::is_object)
}

async fn get_doc(web: &dyn Web, url: &str) -> Result<Option<Value>, Fail> {
    let q = Ask {
        method: Method::GET,
        url: url.into(),
        headers: vec![("accept", "application/json".into())],
        body: vec![],
    };
    let a = web.ask(q).await.map_err(net)?;
    match a.status {
        200 => Ok(doc(&a)),
        404 | 410 => Ok(None), // only "not there" lets the next place be tried
        n => Err(Fail::Later(format!(
            "The sign-in details could not be read now (the server answered {n}). Try again."
        ))),
    }
}

/// Lower-case scheme and host, the usual port left out: how two addresses are compared.
fn origin(u: &Url) -> String {
    u.origin().ascii_serialization()
}

fn path(u: &Url) -> &str {
    u.path().trim_end_matches('/')
}

/// The parameters of a `Bearer` challenge: resource_metadata, scope.
fn challenge(www: &[String]) -> HashMap<String, String> {
    let mut out = HashMap::new();
    let bearer = |v: &&String| {
        v.trim_start()
            .get(..6)
            .is_some_and(|s| s.eq_ignore_ascii_case("bearer"))
    };
    let Some(v) = www.iter().find(bearer) else {
        return out;
    };
    let mut rest = &v.trim_start()[6..];
    while let Some((k, after)) = rest.split_once('=') {
        let name = k.trim().trim_start_matches(',').trim().to_ascii_lowercase();
        let after = after.trim_start();
        let value = if let Some(quoted) = after.strip_prefix('"') {
            let (mut text, mut end, mut esc) = (String::new(), quoted.len(), false);
            for (i, c) in quoted.char_indices() {
                match c {
                    _ if esc => {
                        text.push(c);
                        esc = false;
                    }
                    '\\' => esc = true,
                    '"' => {
                        end = i;
                        break;
                    }
                    c => text.push(c),
                }
            }
            rest = quoted.get(end + 1..).unwrap_or("");
            text
        } else {
            let end = after
                .find(|c: char| c == ',' || c.is_whitespace())
                .unwrap_or(after.len());
            rest = &after[end..];
            after[..end].to_string()
        };
        out.entry(name).or_insert(value);
    }
    out
}

fn texts(v: &Value) -> Vec<String> {
    let list = v.as_array().map(Vec::as_slice).unwrap_or_default();
    list.iter()
        .filter_map(|s| s.as_str())
        .filter(|s| !s.is_empty() && !s.contains(char::is_whitespace))
        .map(str::to_string)
        .collect()
}

/// RFC 9728: the hint of the `401` first, then the well-known places of the address. It must speak for this server.
async fn about_server(
    web: &dyn Web,
    server: &Url,
    hint: Option<&String>,
) -> Result<Option<Value>, Fail> {
    let base = format!("{}/.well-known/oauth-protected-resource", origin(server));
    let mut places: Vec<String> = hint.cloned().into_iter().collect();
    if !path(server).is_empty() {
        places.push(format!("{base}{}", path(server)));
    }
    places.push(base);
    for at in places {
        let Some(d) = get_doc(web, &at).await? else {
            continue;
        };
        let named = d["resource"].as_str().and_then(|r| Url::parse(r).ok());
        let ours = named.is_some_and(|r| {
            origin(&r) == origin(server)
                && format!("{}/", path(server)).starts_with(&format!("{}/", path(&r)))
        });
        if !ours {
            return Err(no(
                "The server's sign-in details are for another address. The relay did not sign in.",
            ));
        }
        return Ok(Some(d));
    }
    Ok(None)
}

/// RFC 8414 or OpenID discovery; the details must name the sign-in server that was asked.
async fn about_issuer(web: &dyn Web, issuer: &str) -> Result<Option<Value>, Fail> {
    let u = check(issuer).ok_or_else(|| net(NetErr::Refused))?;
    let (o, p) = (origin(&u), path(&u));
    let mut places = vec![
        format!("{o}/.well-known/oauth-authorization-server{p}"),
        format!("{o}/.well-known/openid-configuration{p}"),
    ];
    if !p.is_empty() {
        places.push(format!("{o}{p}/.well-known/openid-configuration"));
    }
    for at in places {
        let Some(d) = get_doc(web, &at).await? else {
            continue;
        };
        if d["issuer"].as_str().map(|i| i.trim_end_matches('/')) != Some(issuer) {
            return Err(no(
                "The sign-in server's details name another server. The relay did not sign in.",
            ));
        }
        return Ok(Some(d));
    }
    Ok(None)
}

/// Ask the server (without any sign-in) where its sign-in is.
pub async fn discover(web: &dyn Web, server: &str) -> Result<Place, Fail> {
    let server = check(server).ok_or_else(|| net(NetErr::Refused))?;
    let hello = json!({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": MCP_VERSION,
        "capabilities": {}, "clientInfo": {"name": "orch-relay", "version": "1"}}});
    let q = Ask {
        method: Method::POST,
        url: server.to_string(),
        headers: vec![
            ("content-type", "application/json".into()),
            ("accept", "application/json, text/event-stream".into()),
            ("mcp-protocol-version", MCP_VERSION.into()),
        ],
        body: hello.to_string().into_bytes(),
    };
    let a = web.ask(q).await.map_err(net)?;
    let said = match a.status {
        401 => challenge(&a.www),
        _ => HashMap::new(),
    };
    let about = about_server(web, &server, said.get("resource_metadata")).await?;
    let (issuer, resource, scopes) = match &about {
        Some(d) => (
            d["authorization_servers"][0]
                .as_str()
                .ok_or_else(|| no("The server does not say where to sign in."))?
                .trim_end_matches('/')
                .to_string(),
            d["resource"].as_str().unwrap_or("").to_string(),
            texts(&d["scopes_supported"]),
        ),
        None if (200..300).contains(&a.status) => {
            return Err(no(
                "This server answered without a sign-in, so it may need none.",
            ))
        }
        None => (origin(&server), server.to_string(), vec![]), // the older spec: its own origin signs in
    };
    let m = about_issuer(web, &issuer).await?.ok_or_else(|| {
        no("The sign-in server publishes no sign-in details, so the relay cannot sign in to it.")
    })?;
    // MCP: a sign-in server that does not announce S256 must not be used
    if !texts(&m["code_challenge_methods_supported"]).contains(&"S256".to_string()) {
        return Err(no(
            "The sign-in server does not offer the safe sign-in method (PKCE S256). The relay did not sign in.",
        ));
    }
    let https = |k: &str| m[k].as_str().and_then(check);
    let must = |k: &str| {
        https(k).ok_or_else(|| {
            no("The sign-in server named an address that is not a public https address.")
        })
    };
    let page = must("authorization_endpoint")?;
    let offered = texts(&m["scopes_supported"]);
    let mut scope: Vec<String> = match said.get("scope") {
        Some(s) => s.split_whitespace().map(str::to_string).collect(),
        None => scopes,
    };
    // asked for only next to the server's own scopes, and only when the sign-in server offers them: whose account
    // it is, and the right to renew
    let has = |s: &str| offered.iter().any(|o| o == s);
    if !scope.is_empty() {
        let mut more = vec![];
        if has("openid") && has("email") {
            more.extend(["openid", "email"]);
        }
        if has("offline_access") {
            more.push("offline_access");
        }
        for s in more {
            if !scope.iter().any(|x| x == s) {
                scope.push(s.into());
            }
        }
    }
    // the new sign-in is shown to the sign-in server itself only
    let issuer_origin = Url::parse(&issuer).ok().map(|u| origin(&u));
    let who = https("userinfo_endpoint")
        .filter(|u| Some(origin(u)) == issuer_origin)
        .map(String::from);
    Ok(Place {
        page,
        token: must("token_endpoint")?.into(),
        register: https("registration_endpoint").map(String::from),
        revoke: https("revocation_endpoint").map(String::from),
        who,
        scope: (!scope.is_empty()).then(|| scope.join(" ")),
        resource,
        reads_description: m["client_id_metadata_document_supported"] == true,
        says_iss: m["authorization_response_iss_parameter_supported"] == true,
        methods: texts(&m["token_endpoint_auth_methods_supported"]),
        issuer,
    })
}

/// The `<server>` part of the return address: one per sign-in server, so an answer of one never arrives at
/// another's address (contracts/mcp-return.md section 1).
pub fn part_of(issuer: &str) -> String {
    sha256_hex(issuer.as_bytes())[..32].to_string()
}

/// Open registration (RFC 7591) for exactly this return address.
pub async fn register(web: &dyn Web, at: &str, issuer: &str, back: &str) -> Result<Client, Fail> {
    let body = json!({"client_name": "orch", "redirect_uris": [back],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none"});
    let q = Ask {
        method: Method::POST,
        url: at.into(),
        headers: vec![
            ("content-type", "application/json".into()),
            ("accept", "application/json".into()),
        ],
        body: body.to_string().into_bytes(),
    };
    let a = web.ask(q).await.map_err(net)?;
    let d = Some(&a)
        .filter(|a| matches!(a.status, 200 | 201))
        .and_then(doc)
        .unwrap_or_default();
    let id = d["client_id"].as_str().filter(|s| secret_ok(s));
    let id = id.ok_or_else(|| {
        Fail::Later("The sign-in server did not register the relay. Try again later.".into())
    })?;
    if !d["redirect_uris"].is_null() && d["redirect_uris"] != json!([back]) {
        return Err(no(
            "The sign-in server registered the relay with another return address. The relay did not sign in.",
        ));
    }
    Ok(Client {
        issuer: issuer.into(),
        id: id.into(),
        secret: d["client_secret"]
            .as_str()
            .filter(|s| keepable(s))
            .map(str::to_string),
        back: back.into(),
        how: "registered".into(),
        ends: d["client_secret_expires_at"].as_i64().filter(|t| *t > 0),
    })
}

/// The address of the sign-in page. `another`: the page asks which account, also when the browser is signed in.
pub fn page_url(p: &Place, client: &Client, state: &str, verifier: &str, another: bool) -> String {
    let mut u = p.page.clone();
    let mut ask = vec![];
    {
        let mut q = u.query_pairs_mut();
        q.append_pair("response_type", "code")
            .append_pair("client_id", &client.id)
            .append_pair("redirect_uri", &client.back)
            .append_pair(
                "code_challenge",
                &B64URL.encode(Sha256::digest(verifier.as_bytes())),
            )
            .append_pair("code_challenge_method", "S256")
            .append_pair("state", state)
            .append_pair("resource", &p.resource);
        if let Some(s) = &p.scope {
            q.append_pair("scope", s);
            if s.split(' ').any(|s| s == "offline_access") {
                ask.push("consent"); // OpenID gives the right to renew only with it
            }
        }
        if p.page.host_str() == Some(GOOGLE) {
            q.append_pair("access_type", "offline");
            ask = vec!["consent"];
        }
        if another {
            ask.push("select_account");
        }
        if !ask.is_empty() {
            q.append_pair("prompt", &ask.join(" "));
        }
    }
    u.into()
}

/// The code of an answer the browser brought back, once `state` and `iss` are right.
pub fn code_of(p: &Place, state: &str, query: &str) -> Result<String, Fail> {
    let mut one: HashMap<String, String> = HashMap::new();
    for (k, v) in url::form_urlencoded::parse(query.as_bytes()) {
        if one.insert(k.into_owned(), v.into_owned()).is_some() {
            return Err(no(
                "This answer does not belong to the sign-in you started. Start again.",
            ));
        }
    }
    let get = |k: &str| one.get(k).map(String::as_str).unwrap_or("");
    if !ct_eq(get("state"), state) {
        return Err(no(
            "This answer does not belong to the sign-in you started. Start again.",
        ));
    }
    if (one.contains_key("iss") || p.says_iss) && get("iss").trim_end_matches('/') != p.issuer {
        return Err(no(
            "The answer came from another sign-in server. The relay did not sign in.",
        ));
    }
    if one.contains_key("error") {
        let known = [
            "access_denied",
            "invalid_scope",
            "server_error",
            "temporarily_unavailable",
            "invalid_request",
            "unauthorized_client",
            "invalid_target",
            "consent_required",
        ];
        let word = known.into_iter().find(|w| *w == get("error"));
        return Err(Fail::No(match word {
            Some(w) => format!("The sign-in was not allowed ({w})."),
            None => "The sign-in was not allowed.".into(),
        }));
    }
    Some(get("code"))
        .filter(|c| !c.is_empty())
        .map(str::to_string)
        .ok_or_else(|| no("This answer holds no sign-in. Start again."))
}

/// What is kept to renew and take back later.
pub fn renewal_of(p: &Place, client: &Client) -> Renewal {
    Renewal {
        client: client.clone(),
        token: p.token.clone(),
        revoke: p.revoke.clone(),
        resource: p.resource.clone(),
        methods: p.methods.clone(),
    }
}

/// A form for the sign-in server, with the client's own proof the way it asked for it.
fn form(r: &Renewal, url: &str, fields: &[(&str, &str)]) -> Ask {
    let mut body = url::form_urlencoded::Serializer::new(String::new());
    for (k, v) in fields {
        body.append_pair(k, v);
    }
    let mut headers = vec![
        ("content-type", "application/x-www-form-urlencoded".into()),
        ("accept", "application/json".into()),
    ];
    let lists = |m: &str| r.methods.iter().any(|x| x == m);
    match &r.client.secret {
        Some(s) if lists("client_secret_post") && !lists("client_secret_basic") => {
            body.append_pair("client_id", &r.client.id)
                .append_pair("client_secret", s);
        }
        Some(s) => {
            let enc = |t: &str| -> String {
                url::form_urlencoded::byte_serialize(t.as_bytes()).collect()
            };
            let pair = format!("{}:{}", enc(&r.client.id), enc(s));
            headers.push(("authorization", format!("Basic {}", B64.encode(pair))));
        }
        None => {
            body.append_pair("client_id", &r.client.id);
        }
    }
    Ask {
        method: Method::POST,
        url: url.into(),
        headers,
        body: body.finish().into_bytes(),
    }
}

async fn token_call(web: &dyn Web, r: &Renewal, fields: &[(&str, &str)]) -> Result<Tokens, Fail> {
    // whatever the way there did, it says nothing about the sign-in
    let a = web.ask(form(r, &r.token, fields)).await;
    let a = a.map_err(|e| Fail::Later(net(e).words()))?;
    let d = doc(&a).unwrap_or_default();
    if matches!(a.status, 400 | 401) {
        match d["error"].as_str() {
            Some("invalid_grant") => return Err(Fail::Ended),
            Some("invalid_client" | "unauthorized_client") => return Err(Fail::UnknownClient),
            Some(
                "invalid_request" | "invalid_target" | "invalid_scope" | "unsupported_grant_type",
            ) => return Err(no("The sign-in server did not accept the relay's request.")),
            _ => {}
        }
    }
    if a.status != 200 {
        return Err(Fail::Later(format!(
            "The sign-in server answered {}. Try again later.",
            a.status
        )));
    }
    let bearer = d["token_type"]
        .as_str()
        .is_none_or(|t| t.eq_ignore_ascii_case("bearer"));
    let access = d["access_token"]
        .as_str()
        .filter(|t| bearer && keepable(t))
        .ok_or_else(|| no("The sign-in server sent no usable sign-in."))?;
    // some servers send the number as text
    let secs = d["expires_in"]
        .as_f64()
        .or_else(|| d["expires_in"].as_str().and_then(|s| s.parse().ok()))
        .filter(|n| *n > 0.0 && *n < 10.0 * 365.0 * 86_400.0);
    Ok(Tokens {
        access: access.into(),
        renewal: d["refresh_token"]
            .as_str()
            .filter(|t| keepable(t))
            .map(str::to_string),
        ends_at: secs.map(|n| now() + n as i64),
        account: d["id_token"].as_str().and_then(account_in),
    })
}

/// The account as a person knows it: shown to the admin, never trusted for anything.
fn account_of(v: &Value) -> Option<String> {
    ["email", "preferred_username", "name"]
        .iter()
        .find_map(|k| v[k].as_str())
        .and_then(|s| crate::store::valid_description(s).ok())
        .map(|s| s.chars().take(120).collect::<String>())
        .filter(|s| !s.is_empty())
}

/// Whose account an ID token names. It came straight from the token endpoint over https, so it is not checked again
/// (OpenID Connect Core 3.1.3.7).
fn account_in(token: &str) -> Option<String> {
    let part = token.split('.').nth(1)?;
    let raw = B64URL.decode(part).or_else(|_| B64PAD.decode(part)).ok()?;
    account_of(&serde_json::from_slice(&raw).ok()?)
}

/// The code for the sign-in itself, and whose account it is.
pub async fn exchange(
    web: &dyn Web,
    p: &Place,
    r: &Renewal,
    code: &str,
    verifier: &str,
) -> Result<Tokens, Fail> {
    let mut t = token_call(
        web,
        r,
        &[
            ("grant_type", "authorization_code"),
            ("code", code),
            ("redirect_uri", &r.client.back),
            ("code_verifier", verifier),
            ("resource", &r.resource),
        ],
    )
    .await?;
    if let (None, Some(at)) = (&t.account, &p.who) {
        let q = Ask {
            method: Method::GET,
            url: at.clone(),
            headers: vec![
                ("authorization", format!("Bearer {}", t.access)),
                ("accept", "application/json".into()),
            ],
            body: vec![],
        };
        if let Ok(a) = web.ask(q).await {
            t.account = Some(&a)
                .filter(|a| a.status == 200)
                .and_then(doc)
                .and_then(|d| account_of(&d));
        }
    }
    Ok(t)
}

/// A new sign-in from the renewal right.
pub async fn renew(web: &dyn Web, r: &Renewal, right: &str) -> Result<Tokens, Fail> {
    token_call(
        web,
        r,
        &[
            ("grant_type", "refresh_token"),
            ("refresh_token", right),
            ("resource", &r.resource),
        ],
    )
    .await
}

/// Ask the sign-in server to cancel it (RFC 7009): the renewal right first, it ends what came from it; then the
/// sign-in itself. True when it said yes to the first.
pub async fn take_back(web: &dyn Web, r: &Renewal, access: &str, right: Option<&str>) -> bool {
    let mut done = None;
    let both = [(right, "refresh_token"), (Some(access), "access_token")];
    for (t, hint) in both {
        let Some(t) = t else { continue };
        let ok = take_back_one(web, r, t, Some(hint)).await;
        done = done.or(Some(ok));
    }
    done == Some(true)
}

pub async fn take_back_one(web: &dyn Web, r: &Renewal, token: &str, hint: Option<&str>) -> bool {
    let Some(at) = &r.revoke else {
        return false;
    };
    let mut fields = vec![("token", token)];
    fields.extend(hint.map(|h| ("token_type_hint", h)));
    web.ask(form(r, at, &fields))
        .await
        .is_ok_and(|a| a.status == 200)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_challenge_is_read_as_it_is_written() {
        let one = |s: &str| challenge(&["Basic realm=\"x\"".into(), s.into()]);
        let c = one(
            r#"Bearer realm="a, \"b\"", resource_metadata="https://a.example/x?y=1", scope="read write""#,
        );
        assert_eq!(c["resource_metadata"], "https://a.example/x?y=1");
        assert_eq!(
            (c["scope"].as_str(), c["realm"].as_str()),
            ("read write", "a, \"b\"")
        );
        assert_eq!(one("bearer scope=read,error=x")["scope"], "read");
        // odd ones end, and never panic
        for odd in [
            "Bearer",
            "Bearer =",
            "Bearer a=\"",
            "Bearer a=\"\\",
            "Bear",
            "",
            "é",
            "Bearé x=1",
        ] {
            one(odd);
        }
    }

    /// The return page already looks an answer up by its `state`; this is the second lock.
    #[test]
    fn an_answer_with_another_state_is_no_answer() {
        let p = Place {
            issuer: "https://login.example".into(),
            page: Url::parse("https://login.example/authorize").unwrap(),
            token: String::new(),
            register: None,
            revoke: None,
            who: None,
            scope: None,
            resource: String::new(),
            reads_description: false,
            says_iss: false,
            methods: vec![],
        };
        let good = code_of(&p, "s-1", "code=c-1&state=s-1");
        assert!(matches!(good, Ok(c) if c == "c-1"));
        for q in [
            "code=c-1&state=s-2",
            "code=c-1",
            "code=c-1&state=",
            "code=c-1&state=s-1&state=s-1",
        ] {
            assert!(matches!(code_of(&p, "s-1", q), Err(Fail::No(_))), "{q}");
        }
    }

    #[test]
    fn whose_account_is_one_plain_line_or_nothing() {
        let t = |v: Value| account_in(&format!("h.{}.s", B64URL.encode(v.to_string())));
        assert_eq!(
            t(json!({"email": "team@example.com"})).unwrap(),
            "team@example.com"
        );
        assert_eq!(t(json!({"name": "a\u{202e}b"})), None);
        assert_eq!(t(json!({"sub": "123"})), None);
        assert_eq!(account_in("nonsense"), None);
    }
}
