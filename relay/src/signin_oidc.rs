//! Outside accounts for "Sign in with the relay" (plan 2.5, contracts/relay-signin.md "Outside providers"): one
//! generic OpenID Connect client, set up by a JSON file, not code. Every OIDC check (discovery, key check, issuer,
//! audience, expiry, nonce, state, PKCE, exact redirect) goes through the `openidconnect` crate. The HTTP client
//! never follows redirects (a provider address cannot bounce the relay to another host).
//!
//! An outside account is tied to a person only by `(issuer, subject)`, linked on purpose by that person during
//! setup; never by e-mail.
use crate::crypto;
use crate::signin::FLOW_SECS;
use crate::state::{App, Config};
use crate::util::*;
use openidconnect::core::{CoreAuthenticationFlow, CoreClient, CoreProviderMetadata};
use openidconnect::{
    AuthorizationCode, ClientId, ClientSecret, CsrfToken, EndpointMaybeSet, EndpointNotSet,
    EndpointSet, IssuerUrl, Nonce, PkceCodeChallenge, PkceCodeVerifier, RedirectUrl, TokenResponse,
};
use rusqlite::{params, Connection, OptionalExtension};
use serde::Deserialize;
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};

/// Discovery documents (and their keys) are kept this long.
const META_SECS: i64 = 3600;

#[derive(Deserialize, Clone, Debug)]
pub struct Provider {
    pub id: String,
    pub name: String,
    pub issuer: String,
    pub client_id: String,
    #[serde(default)]
    pub client_secret_file: Option<String>,
    /// The provider already asks for a second factor: the relay does not ask its own code after it.
    #[serde(default)]
    pub second_factor: bool,
}

#[derive(Default)]
pub struct Cache {
    meta: Mutex<HashMap<String, (i64, CoreProviderMetadata)>>,
    http: OnceLock<reqwest::Client>,
}

/// `ORCH_RELAY_SIGNIN_PROVIDERS_FILE`, or `<data dir>/signin-providers.json`.
pub fn providers_file(cfg: &Config) -> PathBuf {
    match std::env::var("ORCH_RELAY_SIGNIN_PROVIDERS_FILE") {
        Ok(f) if !f.is_empty() => f.into(),
        _ => cfg.data_dir.join("signin-providers.json"),
    }
}

fn valid_provider_id(s: &str) -> bool {
    (1..=32).contains(&s.len())
        && s.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
}

/// The providers the admin turned on (read on use, so a changed file needs no restart). A missing file means
/// none; a broken one is logged and means none.
pub fn providers(cfg: &Config) -> Vec<Provider> {
    let path = providers_file(cfg);
    let raw = match std::fs::read(&path) {
        Ok(r) => r,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return vec![],
        Err(e) => {
            tracing::warn!("sign-in providers file {}: {e}", path.display());
            return vec![];
        }
    };
    match serde_json::from_slice::<Vec<Provider>>(&raw) {
        Ok(list) => list
            .into_iter()
            .filter(|p| {
                let ok = valid_provider_id(&p.id)
                    && !p.name.trim().is_empty()
                    && IssuerUrl::new(p.issuer.clone()).is_ok();
                if !ok {
                    tracing::warn!(
                        "sign-in provider {:?} is skipped: check its id, name and issuer",
                        p.id
                    );
                }
                ok
            })
            .collect(),
        Err(e) => {
            tracing::warn!("sign-in providers file {}: {e}", path.display());
            vec![]
        }
    }
}

pub fn provider(cfg: &Config, id: &str) -> Option<Provider> {
    providers(cfg).into_iter().find(|p| p.id == id)
}

fn http(app: &App) -> &reqwest::Client {
    app.signin.oidc.http.get_or_init(|| {
        reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(std::time::Duration::from_secs(10))
            .build()
            .expect("http client")
    })
}

async fn metadata(app: &App, p: &Provider) -> Result<CoreProviderMetadata, String> {
    let t = now();
    if let Some((at, m)) = app.signin.oidc.meta.lock().unwrap().get(&p.issuer) {
        if t - at < META_SECS {
            return Ok(m.clone());
        }
    }
    let issuer = IssuerUrl::new(p.issuer.clone()).map_err(|e| e.to_string())?;
    let m = CoreProviderMetadata::discover_async(issuer, http(app))
        .await
        .map_err(|e| format!("discovery: {e}"))?;
    app.signin
        .oidc
        .meta
        .lock()
        .unwrap()
        .insert(p.issuer.clone(), (t, m.clone()));
    Ok(m)
}

type Oidc = CoreClient<
    EndpointSet,
    EndpointNotSet,
    EndpointNotSet,
    EndpointNotSet,
    EndpointMaybeSet,
    EndpointMaybeSet,
>;

fn client(app: &App, p: &Provider, meta: CoreProviderMetadata) -> Result<Oidc, String> {
    let secret = match &p.client_secret_file {
        Some(f) => Some(ClientSecret::new(
            std::fs::read_to_string(f)
                .map_err(|e| format!("client secret file of {}: {e}", p.id))?
                .trim()
                .to_string(),
        )),
        None => None,
    };
    let back = RedirectUrl::new(format!("{}/signin/oidc/back", app.cfg.public_url))
        .map_err(|e| e.to_string())?;
    Ok(
        CoreClient::from_provider_metadata(meta, ClientId::new(p.client_id.clone()), secret)
            .set_redirect_uri(back),
    )
}

fn verifier_aad(state_hash: &str) -> String {
    format!("signin-oidc:{state_hash}")
}

/// Start an outside sign-in: `kind` is `signin` (target: the flow) or `link` (target: the person setting up).
/// Its state, nonce and PKCE verifier are kept with the browser binding; returns the provider address.
pub async fn begin(
    app: &App,
    p: &Provider,
    kind: &str,
    target: &str,
    browser_hash: &str,
) -> Result<String, String> {
    let cl = client(app, p, metadata(app, p).await?)?;
    let (challenge, verifier) = PkceCodeChallenge::new_random_sha256();
    let (url, state, nonce) = cl
        .authorize_url(
            CoreAuthenticationFlow::AuthorizationCode,
            CsrfToken::new_random,
            Nonce::new_random,
        )
        .set_pkce_challenge(challenge)
        .url();
    let sh = token_hash(state.secret());
    let sealed = crypto::seal(&app.key, &verifier_aad(&sh), verifier.secret().as_bytes());
    let c = app.db.lock().unwrap();
    c.execute(
        "INSERT INTO signin_oidc(state_hash,kind,target,provider,nonce,verifier,browser_hash,expires_at) VALUES(?1,?2,?3,?4,?5,?6,?7,?8)",
        params![sh, kind, target, p.id, nonce.secret(), sealed, browser_hash, now() + FLOW_SECS],
    )
    .map_err(|e| e.to_string())?;
    Ok(url.to_string())
}

pub struct Pending {
    pub kind: String,
    pub target: String,
    pub provider: String,
    pub nonce: String,
    pub verifier: String,
    pub browser_hash: String,
}

/// The pending outside sign-in of this `state`, taken out (each state works once).
pub fn take(c: &Connection, key: &crypto::Key, state: &str) -> Option<Pending> {
    let sh = token_hash(state);
    let row: Option<(String, String, String, String, Vec<u8>, String)> = c
        .query_row(
            "DELETE FROM signin_oidc WHERE state_hash=?1 AND expires_at>?2
             RETURNING kind,target,provider,nonce,verifier,browser_hash",
            params![sh, now()],
            |r| {
                Ok((
                    r.get(0)?,
                    r.get(1)?,
                    r.get(2)?,
                    r.get(3)?,
                    r.get(4)?,
                    r.get(5)?,
                ))
            },
        )
        .optional()
        .ok()
        .flatten();
    let (kind, target, provider, nonce, sealed, browser_hash) = row?;
    let verifier = String::from_utf8(crypto::open(key, &verifier_aad(&sh), &sealed)?).ok()?;
    Some(Pending {
        kind,
        target,
        provider,
        nonce,
        verifier,
        browser_hash,
    })
}

/// Trade the provider's code for its id token and check it. Returns `(issuer, subject)`.
pub async fn complete(
    app: &App,
    p: &Provider,
    pending: &Pending,
    code: &str,
) -> Result<(String, String), String> {
    let cl = client(app, p, metadata(app, p).await?)?;
    let resp = cl
        .exchange_code(AuthorizationCode::new(code.to_string()))
        .map_err(|e| e.to_string())?
        .set_pkce_verifier(PkceCodeVerifier::new(pending.verifier.clone()))
        .request_async(http(app))
        .await
        .map_err(|e| format!("token: {e}"))?;
    let tok = resp
        .id_token()
        .ok_or_else(|| "the provider sent no id token".to_string())?;
    let nonce = Nonce::new(pending.nonce.clone());
    let who = |c: &openidconnect::core::CoreIdTokenClaims| {
        (
            c.issuer().as_str().to_string(),
            c.subject().as_str().to_string(),
        )
    };
    let first = {
        let v = cl.id_token_verifier();
        match tok.claims(&v, &nonce) {
            Ok(c) => return Ok(who(c)),
            Err(e) => e.to_string(),
        }
    };
    // ORCH-3731: the provider may have rotated its keys since the cached metadata: drop the cache and check the
    // same token once more against freshly fetched keys
    app.signin.oidc.meta.lock().unwrap().remove(&p.issuer);
    let fresh = client(app, p, metadata(app, p).await?)?;
    let v = fresh.id_token_verifier();
    let out = tok
        .claims(&v, &nonce)
        .map(who)
        .map_err(|_| format!("id token: {first}"));
    out
}

/// The person an outside account is linked to.
pub fn linked_person(
    c: &Connection,
    issuer: &str,
    subject: &str,
) -> rusqlite::Result<Option<String>> {
    c.query_row(
        "SELECT l.person FROM person_links l JOIN people p ON p.id=l.person WHERE l.issuer=?1 AND l.subject=?2",
        params![issuer, subject],
        |r| r.get(0),
    )
    .optional()
}
