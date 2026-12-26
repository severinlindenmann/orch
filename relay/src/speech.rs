//! Read-aloud: a workspace text becomes an mp3 through Deepgram Aura-2 (one relay-wide Deepgram key).
//! The core is `generate`, a plain function over the database and a `Speaker`, so tests never touch the network.
//! Audio is cached per (message, language) and sealed like blobs; the cost counter is per phone and UTC month.
use crate::crypto;
use crate::error::*;
use async_trait::async_trait;
use axum::http::StatusCode;
use rusqlite::{params, Connection, OptionalExtension};
use serde_json::Value;
use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex, OnceLock};

pub const MAX_CHARS: usize = 900;
/// USD per 1,000 spoken characters.
pub const USD_PER_1000: f64 = 0.030;

pub fn tts_off() -> ApiError {
    ApiError {
        status: StatusCode::SERVICE_UNAVAILABLE,
        code: "tts_off",
        message: "Reading aloud is not set up on this relay.".into(),
    }
}
pub fn tts_cap_reached() -> ApiError {
    ApiError {
        status: StatusCode::PAYMENT_REQUIRED,
        code: "tts_cap_reached",
        message: "The monthly limit for reading aloud is reached.".into(),
    }
}
pub fn tts_failed(m: impl Into<String>) -> ApiError {
    ApiError {
        status: StatusCode::BAD_GATEWAY,
        code: "tts_failed",
        message: m.into(),
    }
}

// ---------- the text ----------

/// A word that holds a link, or a view token or file key: the whole word becomes "link". A link may sit anywhere in a
/// word (`(https://…)`, `"https://…"`, `<https://…>`, `see:https://…`) and its query or fragment may carry a view token
/// (`?token=`) or a file key (`#k=`) that must never reach the speech provider (ORCH-3693). Marks are dropped before
/// the check, so `https:*//…` is a link too. A view token or file key with no link around it, in any spelling
/// (case, percent-encoded), is the push's own check (`phone::holds_secret_mark`, ORCH-5472): what is kept from
/// Apple is kept from the speech provider. It runs on the word as written and as it would be spoken (without `#`).
fn holds_link(w: &str) -> bool {
    let written: String = w.chars().filter(|c| !matches!(c, '*' | '`')).collect();
    let spoken = written.replace('#', "");
    let probe = written.to_ascii_lowercase();
    probe.replace('#', "").contains("://")
        || probe.contains("token=")
        || crate::phone::holds_secret_mark(&written)
        || crate::phone::holds_secret_mark(&spoken)
}

/// Strip links and markdown marks; whitespace runs become one space.
fn clean(s: &str) -> String {
    let mut words: Vec<String> = vec![];
    for w in s.split_whitespace() {
        if holds_link(w) {
            words.push("link".into());
            continue;
        }
        let t: String = w
            .chars()
            .filter(|c| !matches!(c, '*' | '`' | '#'))
            .collect();
        if !t.is_empty() {
            words.push(t);
        }
    }
    words.join(" ")
}

/// Cut to `MAX_CHARS`: after the last `.`, `!` or `?` followed by a space within the first 900, else at the last
/// space, else at 900.
fn cut(s: &str) -> String {
    let ch: Vec<char> = s.chars().collect();
    if ch.len() <= MAX_CHARS {
        return s.to_string();
    }
    let end = (0..MAX_CHARS)
        .rev()
        .find(|&i| matches!(ch[i], '.' | '!' | '?') && ch[i + 1] == ' ')
        .map(|i| i + 1)
        .or_else(|| ch[..MAX_CHARS].iter().rposition(|c| *c == ' '))
        .unwrap_or(MAX_CHARS);
    ch[..end].iter().collect::<String>().trim_end().to_string()
}

/// The text read aloud for a message body: `speak.summary` if set, else `text`, cleaned and cut.
pub fn spoken_text(body: &Value) -> String {
    let raw = body["speak"]["summary"]
        .as_str()
        .filter(|s| !s.trim().is_empty())
        .or_else(|| body["text"].as_str())
        .unwrap_or("");
    cut(&clean(raw))
}

/// The v1 text body read aloud for a stored `orch.msg/2` message: its whole text (summary, then details, as
/// `msgv2::ms_down` builds it) and its `body.speak` hint.
fn v2_body(m: &Value) -> Value {
    let summary = m["summary"].as_str().unwrap_or("");
    let text = match m["details"].as_str().filter(|d| !d.is_empty()) {
        Some(d) => format!("{summary}\n\n{d}"),
        None => summary.to_string(),
    };
    let mut b = serde_json::json!({"text": text});
    if let Some(sp) = m["body"].get("speak").filter(|v| !v.is_null()) {
        b["speak"] = sp.clone();
    }
    b
}

pub fn voice(lang: &str) -> &'static str {
    if lang == "de" {
        "aura-2-julius-de"
    } else {
        "aura-2-thalia-en"
    }
}

// ---------- Deepgram Aura ----------

/// Why there is no audio. `unpaid` = the service surely made nothing (never reached, or it refused the text), so the
/// use is given back; else (a timeout or a broken answer after the text was sent) it may have made and billed it.
#[derive(Debug, Clone)]
pub struct SpeakError {
    pub message: String,
    pub unpaid: bool,
}

#[async_trait]
pub trait Speaker: Send + Sync {
    /// mp3 bytes for `text` in `voice`.
    async fn speak(&self, api_key: &str, text: &str, voice: &str) -> Result<Vec<u8>, SpeakError>;
}

pub struct Aura {
    client: reqwest::Client,
    base: String,
}

impl Aura {
    pub fn new(base: &str) -> Aura {
        Aura {
            client: reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(60))
                .build()
                .expect("http client"),
            base: base.trim_end_matches('/').to_string(),
        }
    }
}

impl Default for Aura {
    fn default() -> Self {
        Aura::new(&test_base().unwrap_or_else(|| "https://api.deepgram.com".into()))
    }
}

/// Test relays only (the browser click-through, relay/tests/browser-page/more.mjs):
/// `ORCH_RELAY_TEST_SPEECH_URL=http://127.0.0.1:<port>` sends reading aloud to a fake on this computer instead of
/// Deepgram. Anything that is not plain http to 127.0.0.1 with a port is ignored; a real relay never sets it.
fn test_base() -> Option<String> {
    let raw = std::env::var("ORCH_RELAY_TEST_SPEECH_URL").ok()?;
    let u = url::Url::parse(&raw).ok()?;
    let local = u.scheme() == "http"
        && u.host() == Some(url::Host::Ipv4(std::net::Ipv4Addr::LOCALHOST))
        && u.port().is_some()
        && u.path() == "/";
    if !local {
        return None;
    }
    tracing::warn!("reading aloud goes to {raw} (test relay only)");
    Some(raw)
}

#[async_trait]
impl Speaker for Aura {
    async fn speak(&self, api_key: &str, text: &str, voice: &str) -> Result<Vec<u8>, SpeakError> {
        let no_audio = || SpeakError {
            message: "The speech service sent no audio.".into(),
            unpaid: false,
        };
        let r = self
            .client
            .post(format!("{}/v1/speak", self.base))
            .query(&[("model", voice), ("encoding", "mp3")])
            .header("Authorization", format!("Token {api_key}"))
            .json(&serde_json::json!({"text": text}))
            .send()
            .await
            .map_err(|e| SpeakError {
                message: "Could not reach the speech service.".into(),
                unpaid: e.is_connect(),
            })?;
        let status = r.status();
        if !status.is_success() {
            return Err(SpeakError {
                message: format!("The speech service refused the text ({}).", status.as_u16()),
                unpaid: true,
            });
        }
        let b = r.bytes().await.map_err(|_| no_audio())?;
        if b.is_empty() {
            return Err(no_audio());
        }
        Ok(b.to_vec())
    }
}

/// Test double: (api key, text, voice) per call; answers with fixed bytes or an error.
pub struct FakeSpeaker {
    pub calls: Mutex<Vec<(String, String, String)>>,
    pub result: Mutex<Result<Vec<u8>, SpeakError>>,
    /// Milliseconds each call takes (for concurrency tests).
    pub delay_ms: Mutex<u64>,
    /// Panic inside the call (to test cleanup).
    pub panic: Mutex<bool>,
    /// When set, each call waits here for one permit before it answers: a test holds generations at work
    /// for as long as it needs, with no clock involved (ORCH-2685), and lets them go with `add_permits`.
    pub hold: Mutex<Option<Arc<tokio::sync::Semaphore>>>,
}

impl Default for FakeSpeaker {
    fn default() -> Self {
        FakeSpeaker {
            calls: Mutex::new(vec![]),
            result: Mutex::new(Ok(b"ID3fake-mp3".to_vec())),
            delay_ms: Mutex::new(0),
            panic: Mutex::new(false),
            hold: Mutex::new(None),
        }
    }
}

#[async_trait]
impl Speaker for FakeSpeaker {
    async fn speak(&self, api_key: &str, text: &str, voice: &str) -> Result<Vec<u8>, SpeakError> {
        self.calls
            .lock()
            .unwrap()
            .push((api_key.into(), text.into(), voice.into()));
        if *self.panic.lock().unwrap() {
            panic!("fake speaker panic");
        }
        let hold = self.hold.lock().unwrap().clone();
        if let Some(hold) = hold {
            hold.acquire()
                .await
                .expect("the hold is never closed")
                .forget();
        }
        let d = *self.delay_ms.lock().unwrap();
        if d > 0 {
            tokio::time::sleep(std::time::Duration::from_millis(d)).await;
        }
        self.result.lock().unwrap().clone()
    }
}

// ---------- cost counter and the admin switch ----------

/// "YYYY-MM" (UTC) of a unix time.
pub fn month_of(t: i64) -> String {
    crate::store::month_key(t)
}

/// Read-aloud cost of a phone in the month of `at`: what `GET /v1/phone/settings` shows as `tts_used_usd_month`
/// (kept in `phone_settings`, counted only while `tts_month` is the current month).
pub fn used_usd_month(c: &Connection, phone: &str, at: i64) -> f64 {
    c.query_row(
        "SELECT tts_used_usd FROM phone_settings WHERE phone=?1 AND tts_month=?2",
        params![phone, month_of(at)],
        |r| r.get(0),
    )
    .optional()
    .ok()
    .flatten()
    .unwrap_or(0.0)
}

/// What counts against a device's monthly limit in the month of `at` (ORCH-4143): the person's whole use when the
/// device belongs to a person (every browser and phone tied to them, so a second browser never brings a second
/// budget), else the device's own. Settings show the same number.
pub fn used_usd_month_counted(c: &Connection, phone: &str, at: i64) -> f64 {
    crate::store::tts_used_counted(c, phone, &month_of(at))
}

/// Readings one browser may ask for in `WEB_READ_WINDOW` seconds (cached audio too): a stolen session or a page
/// stuck in a loop cannot run up the person's bill in minutes (ORCH-4143, proposal section 6 "Cost abuse").
pub const WEB_READS_PER_WINDOW: u32 = 20;
pub const WEB_READ_WINDOW: i64 = 600;

/// True while the web device `device` is under its rate limit; counts this request.
pub fn web_rate_ok(device: &str, now: i64) -> bool {
    static M: OnceLock<Mutex<HashMap<String, (i64, u32)>>> = OnceLock::new();
    let mut m = M
        .get_or_init(Default::default)
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    m.retain(|_, e| now - e.0 < WEB_READ_WINDOW);
    let e = m.entry(device.to_string()).or_insert((now, 0));
    e.1 += 1;
    e.1 <= WEB_READS_PER_WINDOW
}

pub fn web_rate_limited() -> ApiError {
    ApiError {
        status: StatusCode::TOO_MANY_REQUESTS,
        code: "rate_limited",
        message: "Many readings in a short time from this browser. Try again in a few minutes."
            .into(),
    }
}

/// Give back a reservation, only while the stored month is still the month it was made in.
pub fn refund_usage(c: &Connection, phone: &str, month: &str, amount: f64) -> rusqlite::Result<()> {
    c.execute(
        "UPDATE phone_settings SET tts_used_usd = MAX(0, tts_used_usd - ?3) WHERE phone = ?1 AND tts_month = ?2",
        params![phone, month, amount],
    )?;
    Ok(())
}

/// Add `delta` to the phone's usage of the month of `at`; a new month starts at 0.
pub fn add_usage(c: &Connection, phone: &str, at: i64, delta: f64) -> rusqlite::Result<()> {
    c.execute(
        "INSERT OR IGNORE INTO phone_settings(phone) VALUES(?1)",
        [phone],
    )?;
    let month = month_of(at);
    c.execute(
        "UPDATE phone_settings SET tts_used_usd = MAX(0, (CASE WHEN tts_month=?2 THEN tts_used_usd ELSE 0 END) + ?3),
            tts_month=?2, person=COALESCE((SELECT p.person_id FROM phones p WHERE p.id=?1), person) WHERE phone=?1",
        params![phone, month, delta],
    )?;
    Ok(())
}

pub fn cost_usd(chars: usize) -> f64 {
    chars as f64 * USD_PER_1000 / 1000.0
}

/// Admin switch for reading aloud (on unless turned off). The Deepgram key stays in `transcribe`.
pub fn enabled(c: &Connection) -> bool {
    c.query_row("SELECT 1 FROM settings WHERE k='tts_off'", [], |_| Ok(()))
        .optional()
        .ok()
        .flatten()
        .is_none()
}

pub fn set_enabled(c: &Connection, on: bool) -> rusqlite::Result<()> {
    if on {
        c.execute("DELETE FROM settings WHERE k='tts_off'", [])?;
    } else {
        c.execute(
            "INSERT INTO settings(k,v) VALUES('tts_off',x'31') ON CONFLICT(k) DO UPDATE SET v=x'31'",
            [],
        )?;
    }
    Ok(())
}

// ---------- the request ----------

/// The phone settings this route needs (R1's settings store provides them).
pub struct Settings {
    /// `auto`, `always` or `never`
    pub speak: String,
    pub tts_cap_usd: f64,
}

impl Settings {
    fn cap(&self) -> f64 {
        self.tts_cap_usd
    }

    /// The phone's stored settings (defaults when it never changed them).
    pub fn of(c: &Connection, phone: &str) -> Settings {
        let v = crate::store::phone_settings(c, phone);
        Settings {
            speak: v["speak"].as_str().unwrap_or("auto").to_string(),
            // older saved values may exceed the 50 the phone settings now allow
            tts_cap_usd: v["tts_cap_usd"].as_f64().unwrap_or(10.0).clamp(0.0, 50.0),
        }
    }
}

fn cache_path(data_dir: &Path, msg: &str, lang: &str) -> std::path::PathBuf {
    data_dir.join("tts").join(format!("{msg}.{lang}.mp3"))
}

fn cache_aad(msg: &str, lang: &str) -> String {
    format!("tts:{msg}:{lang}")
}

/// Delete cached audio older than `max_age` seconds (call next to the blob purge).
pub fn purge(data_dir: &Path, now: i64, max_age: i64) -> usize {
    let mut n = 0;
    if let Ok(rd) = std::fs::read_dir(data_dir.join("tts")) {
        for e in rd.flatten() {
            let old = e
                .metadata()
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                .is_some_and(|d| now - d.as_secs() as i64 > max_age);
            if old && std::fs::remove_file(e.path()).is_ok() {
                n += 1;
            }
        }
    }
    n
}

/// Everything `GET /v1/phone/speech/<message_id>` does after authentication: access, text, cache, cap, Deepgram.
/// `lang_q` = the `?lang=` value. Never holds the database lock across the Deepgram call.
#[allow(clippy::too_many_arguments)]
pub async fn generate(
    app: &crate::state::AppState,
    phone: &str,
    workspaces: &[String],
    settings: &Settings,
    msg_id: &str,
    lang_q: Option<&str>,
) -> Res<Vec<u8>> {
    let none = || not_found("No audio for this message.");
    if let Some(l) = lang_q {
        if l != "de" && l != "en" {
            return Err(invalid("`lang` must be `de` or `en`."));
        }
    }
    if settings.speak == "never" {
        return Err(none());
    }
    let (db, key) = (&app.db, &app.key);
    let (text, lang) = {
        let c = db.lock().unwrap();
        let reads = crate::webapp::reads(&c, phone)
            .optional()?
            .ok_or_else(none)?;
        // a v1 text with the /v1/phone/messages filter: to this phone, or to `phones` after it paired, from its
        // list; or (since the cut-over, ORCH-2836) a workspace's `message` in this device's feed (the /v1/feed
        // filter: indexed for a workspace on its list, stored since it paired), sent by that workspace
        let list = serde_json::to_string(workspaces).unwrap_or("[]".into());
        let m = c
            .query_row(
                &format!("SELECT id,payload,type FROM messages WHERE id=:id AND from_addr IN (SELECT value FROM json_each(:workspaces))
                   AND ((type='text' AND ((to_addr='phones' AND stored_at>=:since) OR to_addr IN (SELECT value FROM json_each(:devices))))
                     OR (type LIKE 'm2:message:%' AND {}))", crate::feed::DEVICE_VISIBLE),
                rusqlite::named_params! {":id": msg_id, ":workspaces": list, ":since": reads.since, ":devices": reads.ids_json(), ":after": 0},
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, Vec<u8>>(1)?,
                        r.get::<_, String>(2)?,
                    ))
                },
            )
            .optional()?
            .ok_or_else(none)?;
        let v: Value = crypto::open(key, &m.0, &m.1)
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or(Value::Null);
        let body = if m.2.starts_with("m2:") {
            v2_body(&v["extra"]["msg2"])
        } else {
            v["body"].clone()
        };
        if body["speak"].is_null() && settings.speak != "always" {
            return Err(none());
        }
        let text = spoken_text(&body);
        if text.is_empty() {
            return Err(none());
        }
        let lang = lang_q
            .or(body["speak"]["lang"]
                .as_str()
                .filter(|l| *l == "de" || *l == "en"))
            .unwrap_or("en")
            .to_string();
        (text, lang)
    };
    // The generation runs detached: once Deepgram is called it finishes, caches and keeps the charge even if the
    // phone hangs up (Deepgram bills us anyway). Per (message, language) one at a time; a second caller waits, then
    // finds the cache. Only an error that surely cost nothing gives the reservation back (`SpeakError::unpaid`).
    let slot = PhoneSlot::take(phone)?;
    let (app, phone, settings) = (app.clone(), phone.to_string(), settings.cap());
    let (msg_id, lang_owned) = (msg_id.to_string(), lang.clone());
    tokio::spawn(async move {
        let _slot = slot; // freed when the task ends, also on a panic
        let key = format!("{msg_id}:{lang_owned}");
        let gate = inflight()
            .lock()
            .unwrap()
            .entry(key.clone())
            .or_default()
            .clone();
        let entry = GateEntry { key, gate };
        // locked through the guard: the live references are the map's and the guard's (a clone would break the count)
        let _turn = entry.gate.lock().await;
        make(&app, &phone, settings, &msg_id, &text, &lang_owned).await
    })
    .await
    .map_err(internal)?
}

/// Most generations one phone may have running at once.
const MAX_PER_PHONE: usize = 3;

fn per_phone() -> &'static Mutex<HashMap<String, usize>> {
    static M: OnceLock<Mutex<HashMap<String, usize>>> = OnceLock::new();
    M.get_or_init(Default::default)
}

/// One of a phone's generation places; given back on drop.
struct PhoneSlot(String);

impl PhoneSlot {
    fn take(phone: &str) -> Res<PhoneSlot> {
        let mut m = per_phone().lock().unwrap();
        let n = m.entry(phone.to_string()).or_insert(0);
        if *n >= MAX_PER_PHONE {
            return Err(ApiError {
                status: StatusCode::TOO_MANY_REQUESTS,
                code: "rate_limited",
                message: "Too many readings at once. Try again in a moment.".into(),
            });
        }
        *n += 1;
        Ok(PhoneSlot(phone.to_string()))
    }
}

impl Drop for PhoneSlot {
    fn drop(&mut self) {
        let mut m = per_phone().lock().unwrap_or_else(|e| e.into_inner());
        if let Some(n) = m.get_mut(&self.0) {
            *n = n.saturating_sub(1);
            if *n == 0 {
                m.remove(&self.0);
            }
        }
    }
}

/// Removes the in-flight entry of a (message, language) when nobody else waits on it; also on a panic.
struct GateEntry {
    key: String,
    gate: Arc<tokio::sync::Mutex<()>>,
}

impl Drop for GateEntry {
    fn drop(&mut self) {
        let mut m = inflight().lock().unwrap_or_else(|e| e.into_inner());
        // the map holds one reference, this guard one
        if Arc::strong_count(&self.gate) <= 2 {
            m.remove(&self.key);
        }
    }
}

/// True while a generation of this message is in the in-flight map (tests check it empties).
pub fn inflight_has(msg_id: &str) -> bool {
    inflight()
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .keys()
        .any(|k| k.starts_with(&format!("{msg_id}:")))
}

fn inflight() -> &'static Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>> {
    static M: OnceLock<Mutex<HashMap<String, Arc<tokio::sync::Mutex<()>>>>> = OnceLock::new();
    M.get_or_init(Default::default)
}

async fn make(
    app: &crate::state::AppState,
    phone: &str,
    cap_usd: f64,
    msg_id: &str,
    text: &str,
    lang: &str,
) -> Res<Vec<u8>> {
    let (db, key, data_dir) = (&app.db, &app.key, &app.cfg.data_dir);
    let cost = cost_usd(text.chars().count());
    // cached audio is free and always served (read before the database lock is taken)
    if let Ok(raw) = std::fs::read(cache_path(data_dir, msg_id, lang)) {
        if let Some(mp3) = crypto::open(key, &cache_aad(msg_id, lang), &raw) {
            return Ok(mp3);
        }
    }
    let (api_key, at) = {
        let c = db.lock().unwrap();
        let api_key = if enabled(&c) {
            crate::transcribe::get_key(&c, key)
        } else {
            None
        };
        let api_key = api_key.ok_or_else(tts_off)?;
        // the time is taken here, under the lock: a request that waited cannot book into a month that is over
        let at = crate::util::now();
        // cap check and reservation in one locked section, so parallel requests cannot share the same budget
        if used_usd_month_counted(&c, phone, at) + cost > cap_usd + 1e-9 {
            return Err(tts_cap_reached());
        }
        add_usage(&c, phone, at, cost)?;
        (api_key, at)
    };
    let speaker = app.speaker.lock().unwrap().clone();
    let mp3 = match speaker.speak(&api_key, text, voice(lang)).await {
        Ok(m) => m,
        Err(e) => {
            // Deepgram said no or was never reached: nothing was made, give the reservation back
            if e.unpaid {
                let c = db.lock().unwrap();
                if let Err(e) = refund_usage(&c, phone, &month_of(at), cost) {
                    tracing::warn!("read-aloud use of {phone} not given back: {e}");
                }
            }
            return Err(tts_failed(e.message));
        }
    };
    let p = cache_path(data_dir, msg_id, lang);
    if let Some(dir) = p.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    // a failed cache write only costs a second generation next time
    let _ = std::fs::write(p, crypto::seal(key, &cache_aad(msg_id, lang), &mp3));
    Ok(mp3)
}
