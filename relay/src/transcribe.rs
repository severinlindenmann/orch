//! Voice transcription: only through our own transcription service (transcription-api.md). One setting for the
//! phone app (voice typing, voice memos), the workspaces and orch Companion's meeting transcripts (ORCH-3437): the
//! shared credential `orch-transcription` (address + key), sealed with the master key. Speech to text never goes to
//! Deepgram: without the service the caller gets `transcription_off`, when it is down a plain error, and audio does
//! not leave our network. The Deepgram key below is only for reading aloud (speech.rs).
use crate::crypto;
use crate::error::*;
use crate::state::{App, AppState};
use crate::{auth, util};
use async_trait::async_trait;
use axum::body::Bytes;
use axum::extract::{Query, State};
use axum::http::HeaderMap;
use axum::Json;
use rusqlite::{Connection, OptionalExtension};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Mutex;

pub const MAX_AUDIO: usize = 10 * 1024 * 1024;
const PER_MINUTE: u32 = 30;
const AAD: &str = "setting:deepgram";
const AAD_SERVICE: &str = "setting:transcription_service";

#[derive(Debug, Clone, PartialEq)]
pub struct Transcript {
    pub text: String,
    pub language: Option<String>,
    pub duration: f64,
}

// ---------- our own transcription service ----------

#[derive(Debug, Clone, PartialEq)]
pub enum OwnError {
    /// Not reachable, busy or failing: "not available right now".
    Unavailable,
    TooLarge,
    Unreadable,
}

/// The call to our transcription service, behind a trait so tests never touch the network.
#[async_trait]
pub trait OwnService: Send + Sync {
    async fn transcribe(
        &self,
        url: &str,
        token: &str,
        audio: Bytes,
        content_type: &str,
        language: Option<&str>,
    ) -> Result<Transcript, OwnError>;
}

pub struct SelfHosted {
    client: reqwest::Client,
}

impl Default for SelfHosted {
    fn default() -> Self {
        SelfHosted {
            client: reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(90))
                // never follow a redirect: it could send the recording out of our network
                .redirect(reqwest::redirect::Policy::none())
                .build()
                .expect("http client"),
        }
    }
}

#[async_trait]
impl OwnService for SelfHosted {
    async fn transcribe(
        &self,
        url: &str,
        token: &str,
        audio: Bytes,
        content_type: &str,
        language: Option<&str>,
    ) -> Result<Transcript, OwnError> {
        let mut req = self
            .client
            .post(format!("{}/v1/transcribe", url.trim_end_matches('/')))
            .header("Authorization", format!("Bearer {token}"))
            .header("Content-Type", content_type)
            .body(audio);
        if let Some(l) = language {
            req = req.query(&[("language", l)]);
        }
        let r = req.send().await.map_err(|_| OwnError::Unavailable)?;
        match r.status().as_u16() {
            200 => {}
            413 => return Err(OwnError::TooLarge),
            415 | 422 => return Err(OwnError::Unreadable),
            // 401 (token removed), 429, 503 busy, 5xx: not available for now; the admin sees it in the log
            s => {
                tracing::warn!("transcription service answered {s}");
                return Err(OwnError::Unavailable);
            }
        }
        let v: Value = r.json().await.map_err(|_| OwnError::Unavailable)?;
        Ok(Transcript {
            text: v["text"].as_str().unwrap_or("").trim().to_string(),
            language: v["language"].as_str().map(String::from),
            duration: v["duration"].as_f64().unwrap_or(0.0),
        })
    }
}

/// Test double for our service: records (url, token, bytes, content type, language), answers a fixed result.
pub type OwnCall = (String, String, usize, String, Option<String>);

pub struct FakeOwnService {
    pub calls: Mutex<Vec<OwnCall>>,
    pub result: Mutex<Result<Transcript, OwnError>>,
}

impl Default for FakeOwnService {
    fn default() -> Self {
        FakeOwnService {
            calls: Mutex::new(vec![]),
            result: Mutex::new(Ok(Transcript {
                text: "from our service".into(),
                language: Some("de".into()),
                duration: 3.0,
            })),
        }
    }
}

#[async_trait]
impl OwnService for FakeOwnService {
    async fn transcribe(
        &self,
        url: &str,
        token: &str,
        audio: Bytes,
        content_type: &str,
        language: Option<&str>,
    ) -> Result<Transcript, OwnError> {
        self.calls.lock().unwrap().push((
            url.into(),
            token.into(),
            audio.len(),
            content_type.into(),
            language.map(String::from),
        ));
        self.result.lock().unwrap().clone()
    }
}

/// `http(s)://host[:port][/path]`, no query, no fragment, no user info, at most 200 characters.
pub fn valid_service_url(u: &str) -> bool {
    let Some(rest) = u
        .strip_prefix("http://")
        .or_else(|| u.strip_prefix("https://"))
    else {
        return false;
    };
    let host = rest.split('/').next().unwrap_or("");
    u.len() <= 200
        && !host.is_empty()
        && !u.contains(['?', '#', '@', ' '])
        && host
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | ':' | '[' | ']'))
}

/// `ort_` + 43 base64url characters (transcription-api.md).
pub fn valid_service_token(t: &str) -> bool {
    t.len() == 47
        && t.starts_with("ort_")
        && t[4..]
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
}

/// At start: an older relay's own voice memo setting becomes the shared credential `orch-transcription`, given to no
/// workspace (the admin picks them), unless that credential exists already. An unreadable setting is left as it is
/// (it still reads as set and down, so the admin replaces it).
pub fn move_legacy_service(c: &Connection, key: &crypto::Key) -> rusqlite::Result<()> {
    let has_cred: bool = c.query_row(
        "SELECT EXISTS(SELECT 1 FROM creds WHERE name=?1)",
        [crate::shared::MEETING_SERVICE],
        |r| r.get(0),
    )?;
    match legacy_service_setting(c, key) {
        ServiceSetting::Set(url, token) if !has_cred => {
            crate::shared::put_item(
                c,
                key,
                "credentials",
                crate::shared::MEETING_SERVICE,
                &json!({"url": url, "token": token}),
            )?;
            remove_legacy_service(c)
        }
        ServiceSetting::Set(..) => remove_legacy_service(c),
        _ => Ok(()),
    }
}

/// The relay setting of the first voice memo card (ORCH-2822). Read only while no shared credential exists; saving or
/// removing the service deletes it, so the shared credential `orch-transcription` is the one place.
pub fn remove_legacy_service(c: &Connection) -> rusqlite::Result<()> {
    c.execute("DELETE FROM settings WHERE k='transcription_service'", [])?;
    Ok(())
}

/// The admin's choice for our service.
#[derive(Debug, PartialEq)]
pub enum ServiceSetting {
    NotSet,
    Set(String, String),
    /// Stored but cannot be read (database, key or content): treated as set and down.
    Unreadable,
}

pub fn service_setting(c: &Connection, key: &crypto::Key) -> ServiceSetting {
    let cred: Option<Vec<u8>> = match c
        .query_row(
            "SELECT value FROM creds WHERE name=?1",
            [crate::shared::MEETING_SERVICE],
            |r| r.get(0),
        )
        .optional()
    {
        Ok(b) => b,
        Err(_) => return ServiceSetting::Unreadable,
    };
    if let Some(blob) = cred {
        let v = crate::shared::open_item(key, "credentials", crate::shared::MEETING_SERVICE, &blob);
        return match (v["url"].as_str(), v["token"].as_str()) {
            (Some(u), Some(t)) => ServiceSetting::Set(u.to_string(), t.to_string()),
            _ => ServiceSetting::Unreadable,
        };
    }
    legacy_service_setting(c, key)
}

fn legacy_service_setting(c: &Connection, key: &crypto::Key) -> ServiceSetting {
    let blob: Option<Vec<u8>> = match c
        .query_row(
            "SELECT v FROM settings WHERE k='transcription_service'",
            [],
            |r| r.get(0),
        )
        .optional()
    {
        Ok(b) => b,
        Err(_) => return ServiceSetting::Unreadable,
    };
    let Some(blob) = blob else {
        return ServiceSetting::NotSet;
    };
    let parsed = crypto::open(key, AAD_SERVICE, &blob)
        .and_then(|p| serde_json::from_slice::<Value>(&p).ok())
        .and_then(|v| {
            Some((
                v["url"].as_str()?.to_string(),
                v["token"].as_str()?.to_string(),
            ))
        });
    match parsed {
        Some((u, t)) => ServiceSetting::Set(u, t),
        None => ServiceSetting::Unreadable,
    }
}

/// (url, token) when the admin set up our service and it can be read.
pub fn get_service(c: &Connection, key: &crypto::Key) -> Option<(String, String)> {
    match service_setting(c, key) {
        ServiceSetting::Set(u, t) => Some((u, t)),
        _ => None,
    }
}

/// What the admin may see: whether it is set and its address (never the token).
pub fn service_status(c: &Connection, key: &crypto::Key) -> Value {
    match service_setting(c, key) {
        ServiceSetting::Set(url, _) => json!({"set": true, "url": url}),
        ServiceSetting::Unreadable => json!({"set": true, "url": null, "broken": true}),
        ServiceSetting::NotSet => json!({"set": false, "url": null}),
    }
}

pub fn service_unavailable() -> ApiError {
    transcription_failed(
        "The transcription service is not available right now. Try again in a few minutes.",
    )
}

// ---------- the Deepgram key (reading aloud only, speech.rs) ----------

pub fn set_key(c: &Connection, key: &crypto::Key, value: &str) -> rusqlite::Result<()> {
    c.execute(
        "INSERT INTO settings(k,v) VALUES('deepgram',?1) ON CONFLICT(k) DO UPDATE SET v=?1",
        [crypto::seal(key, AAD, value.as_bytes())],
    )?;
    Ok(())
}

pub fn remove_key(c: &Connection) -> rusqlite::Result<()> {
    c.execute("DELETE FROM settings WHERE k='deepgram'", [])?;
    Ok(())
}

pub fn get_key(c: &Connection, key: &crypto::Key) -> Option<String> {
    let blob: Vec<u8> = c
        .query_row("SELECT v FROM settings WHERE k='deepgram'", [], |r| {
            r.get(0)
        })
        .optional()
        .ok()??;
    String::from_utf8(crypto::open(key, AAD, &blob)?).ok()
}

/// What the admin may see: whether a key is set and its last 4 characters.
pub fn status(c: &Connection, key: &crypto::Key) -> Value {
    match get_key(c, key) {
        Some(k) => {
            let tail: String = k
                .chars()
                .rev()
                .take(4)
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
                .collect();
            json!({"set": true, "last4": tail})
        }
        None => json!({"set": false, "last4": null}),
    }
}

// ---------- the endpoints ----------

fn rate_ok(app: &App, who: &str) -> bool {
    let now = util::now();
    let mut m = app.transcribe_rate.lock().unwrap();
    let e = m.entry(who.to_string()).or_insert((now, 0));
    if now - e.0 >= 60 {
        *e = (now, 0);
    }
    e.1 += 1;
    e.1 <= PER_MINUTE
}

/// The language sent to our service: an explicit `?language=` wins; else `de-CH` when the phone's `swiss_german`
/// setting is on; else none (the language is detected).
pub fn effective_language(explicit: Option<&str>, swiss_german: bool) -> Option<String> {
    match explicit.filter(|l| !l.is_empty()) {
        Some(l) => Some(l.to_string()),
        None if swiss_german => Some("de-CH".into()),
        None => None,
    }
}

/// The phone's `swiss_german` setting (`/v1/phone/settings`).
fn swiss_german(c: &Connection, phone: &str) -> bool {
    crate::store::phone_settings(c, phone)["swiss_german"] == true
}

async fn run(
    app: &AppState,
    who: &str,
    swiss: bool,
    h: &HeaderMap,
    q: &HashMap<String, String>,
    body: Bytes,
) -> Res<Json<Value>> {
    let ct = h
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .split(';')
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    if !matches!(
        ct.as_str(),
        "audio/m4a" | "audio/x-m4a" | "audio/mp4" | "audio/wav" | "audio/x-wav" | "audio/webm"
    ) {
        return Err(invalid(
            "Content-Type must be audio/m4a, audio/wav or audio/webm.",
        ));
    }
    if body.is_empty() {
        return Err(invalid("The audio is empty."));
    }
    if body.len() > MAX_AUDIO {
        return Err(too_large("The audio is larger than 10 MB."));
    }
    let lang = effective_language(q.get("language").map(String::as_str), swiss);
    let lang = lang.as_deref();
    if let Some(l) = lang {
        if l.len() > 12 || !l.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
            return Err(invalid(
                "`language` must be a language code such as `en` or `de`.",
            ));
        }
    }
    let service = {
        let c = app.db.lock().unwrap();
        service_setting(&c, &app.key)
    };
    if service == ServiceSetting::Unreadable {
        tracing::error!("the transcription service setting cannot be read; set it again");
        return Err(service_unavailable());
    }
    let ServiceSetting::Set(url, token) = service else {
        return Err(transcription_off());
    };
    if !rate_ok(app, who) {
        return Err(rate_limited());
    }
    let own = app.own_service.lock().unwrap().clone();
    let t = own
        .transcribe(&url, &token, body, &ct, lang)
        .await
        .map_err(|e| match e {
            OwnError::Unavailable => service_unavailable(),
            OwnError::TooLarge => too_large("The audio is longer than 2 minutes."),
            OwnError::Unreadable => invalid("The audio could not be read."),
        })?;
    Ok(Json(
        json!({"text": t.text, "language": t.language, "duration": t.duration}),
    ))
}

pub async fn phone(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
    body: Bytes,
) -> Res<Json<Value>> {
    let (id, swiss) = {
        let c = app.db.lock().unwrap();
        let id = auth::phone(&c, &h)?.0;
        let swiss = swiss_german(&c, &id);
        (id, swiss)
    };
    run(&app, &id, swiss, &h, &q, body).await
}

pub async fn workspace(
    State(app): State<AppState>,
    h: HeaderMap,
    Query(q): Query<HashMap<String, String>>,
    body: Bytes,
) -> Res<Json<Value>> {
    let id = {
        let c = app.db.lock().unwrap();
        auth::workspace(&c, &h)?
    };
    run(&app, &id, false, &h, &q, body).await
}
