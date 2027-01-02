use crate::crypto::Key;
use crate::push::{ApnsConfig, Pusher};
use crate::speech::{Aura, Speaker};
use crate::wslimits::{env_num, FILES_GB, MESSAGES_GB, SENDS_PER_MINUTE};
use rusqlite::Connection;
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tokio::sync::Notify;

#[derive(Clone)]
pub struct Config {
    pub public_listen: String,
    pub admin_listen: String,
    pub data_dir: PathBuf,
    pub master_key_file: PathBuf,
    pub admin_token: String,
    pub public_url: String,
    pub install_ref: String,
    pub apns: Option<ApnsConfig>,
    /// The note the server's once-a-day look for a newer version leaves (`update`); read only.
    pub update_note: PathBuf,
}

impl Config {
    pub fn from_env() -> Result<Config, String> {
        let get = |k: &str| std::env::var(k).ok().filter(|v| !v.is_empty());
        let admin_token = match (
            get("ORCH_RELAY_ADMIN_TOKEN"),
            get("ORCH_RELAY_ADMIN_TOKEN_FILE"),
        ) {
            (Some(t), _) => t,
            (None, Some(f)) => std::fs::read_to_string(&f)
                .map_err(|e| format!("admin token file {f}: {e}"))?
                .trim()
                .to_string(),
            _ => return Err("set ORCH_RELAY_ADMIN_TOKEN or ORCH_RELAY_ADMIN_TOKEN_FILE".into()),
        };
        if admin_token.len() < 20 {
            return Err("admin token is too short".into());
        }
        let apns = get("ORCH_RELAY_APNS_KEY_FILE").map(|key_file| ApnsConfig {
            key_file,
            key_id: get("ORCH_RELAY_APNS_KEY_ID").unwrap_or("TD27F9Z9V7".into()),
            team_id: get("ORCH_RELAY_APNS_TEAM_ID").unwrap_or("77D4THRYUN".into()),
            topic: get("ORCH_RELAY_APNS_TOPIC").unwrap_or("io.severin.orch".into()),
        });
        let admin_listen = get("ORCH_RELAY_ADMIN_LISTEN").unwrap_or("127.0.0.1:8412".into());
        let admin_listen = crate::listen::resolve("ORCH_RELAY_ADMIN_LISTEN", &admin_listen)?;
        Ok(Config {
            public_listen: get("ORCH_RELAY_LISTEN").unwrap_or("127.0.0.1:8103".into()),
            admin_listen,
            data_dir: get("ORCH_RELAY_DATA_DIR")
                .unwrap_or("/var/lib/orch-relay".into())
                .into(),
            master_key_file: get("ORCH_RELAY_MASTER_KEY_FILE")
                .unwrap_or("/etc/orch-relay/master.key".into())
                .into(),
            admin_token,
            public_url: get("ORCH_RELAY_PUBLIC_ORIGIN")
                .unwrap_or_else(|| {
                    tracing::warn!("ORCH_RELAY_PUBLIC_ORIGIN is missing; set it to this server's HTTPS origin (using https://relay.severin.io for compatibility)");
                    "https://relay.severin.io".into()
                })
                .trim_end_matches('/')
                .to_string(),
            install_ref: get("ORCH_INSTALL_REF").unwrap_or("main".into()),
            apns,
            update_note: crate::update::NOTE_FILE.into(),
        })
    }
}

/// ORCH-4009 upload settings read at start (environment):
/// - `ORCH_RELAY_UPLOADS_PER_WORKSPACE` (2): a workspace's uploads in flight; capped below the 4 slots at 2.
/// - `ORCH_RELAY_UPLOAD_MIN_KBPS` (32): slowest average workspace upload speed past the grace time, else 408;
///   0 turns the floor off. 32 KB/s is about 0.26 Mbit/s: lower it when honest workspaces sit on a weak uplink.
/// - `ORCH_RELAY_UPLOAD_GRACE_SECS` (30): time before the floor applies (phone uploads use it too).
pub struct UploadLimits {
    pub per_workspace: usize,
    pub min_bps: u64,
    pub grace_ms: u64,
}

pub fn upload_limits_from_env() -> UploadLimits {
    upload_limits(|k| std::env::var(k).ok())
}

pub fn upload_limits(get: impl Fn(&str) -> Option<String>) -> UploadLimits {
    let num = |k: &str, d: u64| {
        get(k)
            .and_then(|v| v.trim().parse::<u64>().ok())
            .unwrap_or(d)
    };
    UploadLimits {
        per_workspace: (num("ORCH_RELAY_UPLOADS_PER_WORKSPACE", 2) as usize)
            .clamp(1, crate::api::UPLOADS_AT_ONCE / 2),
        min_bps: num("ORCH_RELAY_UPLOAD_MIN_KBPS", 32).min(1 << 30) * 1024,
        // at least 1 s: with no grace time an upload whose first bytes are not already there would get 408
        grace_ms: num("ORCH_RELAY_UPLOAD_GRACE_SECS", 30).clamp(1, 3600) * 1000,
    }
}

/// Startup check for the admin listener (see `listen`): loopback or private-network address, or the
/// interface form `wt0:8412`; anything else stops the service.
pub fn check_admin_listen(listen: &str) -> Result<(), String> {
    crate::listen::resolve("ORCH_RELAY_ADMIN_LISTEN", listen).map(|_| ())
}

/// The one database connection behind its lock. ORCH-3731: a panic while it is held no longer poisons it for
/// every later request (each write runs in its own statement or transaction, so nothing half done is left open):
/// `lock()` always hands the connection back, and `.unwrap()` on it never fails.
pub struct Db(Mutex<Connection>);

impl Db {
    pub fn lock(&self) -> Result<std::sync::MutexGuard<'_, Connection>, std::convert::Infallible> {
        Ok(self.0.lock().unwrap_or_else(|poisoned| {
            tracing::error!("database lock was held by a request that panicked; going on");
            let c = poisoned.into_inner();
            // a write it left open (a SAVEPOINT without its RELEASE) is undone before anyone else uses it
            if !c.is_autocommit() {
                if let Err(e) = c.execute_batch("ROLLBACK") {
                    tracing::error!("could not undo the open write: {e}");
                }
            }
            self.0.clear_poison();
            c
        }))
    }
}

pub struct App {
    pub cfg: Config,
    pub key: Key,
    pub db: Db,
    pub notify: Notify,
    /// ORCH-5032: turns true when the process is asked to stop (`serve`); long waits and streams end then.
    pub stop: tokio::sync::watch::Sender<bool>,
    /// Pushes that run on their own task (`phone::push_soon`); a stop waits for them.
    pub pushes_out: std::sync::atomic::AtomicUsize,
    pub pusher: Arc<dyn Pusher>,
    /// Web Push to the web app's browsers (ORCH-4142); tests put a fake in.
    pub web_send: Mutex<Arc<dyn crate::webpush::WebSend>>,
    /// Our own transcription service, the only speech to text (ORCH-3437); tests put a fake in.
    pub own_service: Mutex<Arc<dyn crate::transcribe::OwnService>>,
    /// Text to speech (Deepgram Aura); tests put a fake in.
    pub speaker: Mutex<Arc<dyn Speaker>>,
    /// phone/workspace id -> (window start, calls in window)
    pub transcribe_rate: Mutex<HashMap<String, (i64, u32)>>,
    /// Phone uploads in flight (memory bound).
    pub upload_slots: tokio::sync::Semaphore,
    /// Waiting for an upload slot / silence between two chunks, in ms (fields so tests can shorten them).
    pub upload_wait_ms: std::sync::atomic::AtomicU64,
    pub upload_idle_ms: std::sync::atomic::AtomicU64,
    /// From this age on, an upload must average at least 16 KB/s (phone) or 32 KB/s (workspace) (tests lower it).
    pub upload_grace_ms: std::sync::atomic::AtomicU64,
    /// workspace id -> its uploads in flight (ORCH-4009: a few per workspace, so one cannot hold every slot)
    pub ws_uploads: Mutex<HashMap<String, usize>>,
    /// ORCH-4843 (`wslimits`): a workspace's messages and uploads a minute, its live file and message bytes, and
    /// its download slots.
    pub sends_per_minute: std::sync::atomic::AtomicU32,
    pub files_store_max: std::sync::atomic::AtomicU64,
    pub messages_store_max: std::sync::atomic::AtomicU64,
    /// by workspace id: when its message total was read, and the total (`wslimits::messages_room`)
    pub message_bytes: Mutex<HashMap<String, (i64, u64)>>,
    pub downloads: Mutex<HashMap<String, std::sync::Arc<tokio::sync::Semaphore>>>,
    /// ORCH-4009 settings (`upload_limits_from_env`): a workspace's uploads in flight, and the slowest average
    /// workspace upload speed in bytes per second once past the grace time (0 = no floor).
    pub ws_uploads_per_workspace: std::sync::atomic::AtomicUsize,
    pub ws_upload_min_bps: std::sync::atomic::AtomicU64,
    /// phone id -> bytes reserved by its upload in flight (one at a time per phone)
    pub upload_inflight: Mutex<HashMap<String, i64>>,
    /// webhook id -> (window start, accepted calls in window); see `webhook_admit`
    pub webhook_rate: Mutex<HashMap<String, (i64, u32)>>,
    /// webhook id -> (UTC day number, accepted payload bytes that day)
    pub webhook_bytes: Mutex<HashMap<String, (i64, u64)>>,
    /// Limits for `webhook_admit` (fields so tests can lower them).
    pub webhook_calls_per_minute: std::sync::atomic::AtomicU32,
    pub webhook_bytes_per_day: std::sync::atomic::AtomicU64,
    /// webhook id -> (UTC day number, accepted calls that day); only Inbox webhooks (see `webhook_admit_inbox`)
    pub webhook_inbox_day_calls: Mutex<HashMap<String, (i64, u32)>>,
    /// Inbox uploads in flight, by `wh:<webhook id>` (1 at a time) and `ws:<workspace id>` (2 at a time, all its
    /// Inbox addresses together). Kept apart from `ws_uploads`: outside callers never use up the workspace's own share.
    pub inbox_uploads: Mutex<HashMap<String, usize>>,
    /// Limits of an Inbox webhook per day (fields so tests can lower them).
    pub webhook_inbox_calls_per_day: std::sync::atomic::AtomicU32,
    pub webhook_inbox_bytes_per_day: std::sync::atomic::AtomicU64,
    /// Live Inbox files one workspace may hold on the relay (a field so tests can lower it).
    pub inbox_store_max: std::sync::atomic::AtomicU64,
    /// "workspace|phone" -> text-push budget state
    pub push_budget: Mutex<HashMap<String, PushBudget>>,
    /// "workspace|phone|ticket" -> when a result text of that ticket was last pushed to it: the review question
    /// that follows is then silent there (phone::push_message). Dropped after `RESULT_PUSH_HOLDS`.
    pub result_pushes: Mutex<HashMap<String, i64>>,
    /// Subscribers: open streams, rate limits, push rounds (subs.rs).
    pub subs: crate::subs::Live,
    /// device id -> open `/v1/feed/live` streams (feed.rs)
    pub feed_streams: Mutex<HashMap<String, u32>>,
    /// What helpers write right now for a device that asked (livewords.rs), only here in memory.
    pub live_words: crate::livewords::Live,
    /// Pushes whose device has not said yet that it has them (pushtimes.rs).
    pub pushes_waiting: crate::pushtimes::Waiting,
    /// Sign in with the relay (signin.rs): the outside providers' discovery cache.
    pub signin: crate::signin::Live,
    /// The MCP answers workspaces wait for (mcpreturn.rs), only here in memory.
    pub mcp_returns: crate::mcpreturn::Live,
    /// Shared MCP servers with a team sign-in: sign-ins and renewals under way (mcpshared.rs).
    pub mcp_shared: crate::mcpshared::Live,
    /// The signed relay card body, built at start and after new keys (relaycard.rs); `None` = not served.
    pub relay_card: Mutex<Option<String>>,
}

/// Text pushes per (workspace, phone): at most 1 per 10 s and 30 per hour. Extra texts are stored, not pushed.
/// "Done" texts count on a budget of their own (phone::budget_key).
#[derive(Default)]
pub struct PushBudget {
    last: i64,
    hour_start: i64,
    in_hour: u32,
}

impl PushBudget {
    pub fn allow(&mut self, now: i64) -> bool {
        if now - self.last < 10 {
            return false;
        }
        if now - self.hour_start >= 3600 {
            self.hour_start = now;
            self.in_hour = 0;
        }
        if self.in_hour >= 30 {
            return false;
        }
        self.in_hour += 1;
        self.last = now;
        true
    }
}

pub type AppState = Arc<App>;

/// Accepted calls per webhook per fixed one-minute window.
pub const WEBHOOK_CALLS_PER_MINUTE: u32 = 60;
/// Accepted payload bytes per webhook per UTC day (20 MB).
pub const WEBHOOK_BYTES_PER_DAY: u64 = 20 * 1024 * 1024;
/// Accepted calls per Inbox webhook per UTC day.
pub const WEBHOOK_INBOX_CALLS_PER_DAY: u32 = 100;
/// Accepted file bytes per Inbox webhook per UTC day (250 MB).
pub const WEBHOOK_INBOX_BYTES_PER_DAY: u64 = 250 * 1024 * 1024;
/// Live Inbox files per workspace on the relay (2 GB).
pub const INBOX_STORE_MAX: u64 = 2 * 1024 * 1024 * 1024;
/// Inbox addresses per workspace.
pub const INBOX_ADDRESSES_MAX: i64 = 20;
/// Plain webhooks one workspace can have that still take calls (ORCH-4843).
pub const WEBHOOKS_MAX: i64 = 200;
/// Above this many entries, the webhook rate maps drop entries of past windows/days.
const WEBHOOK_RATE_PRUNE_AT: usize = 1024;

/// Why `webhook_admit` refused a call; carries the seconds until it may be retried.
#[derive(Debug, PartialEq)]
pub enum WebhookLimit {
    Calls(i64),
    /// An Inbox webhook's calls of the day are used up.
    CallsToday(i64),
    Bytes(i64),
}

/// Counts one push that runs on its own task until it is dropped.
pub struct PushOut(AppState);

impl Drop for PushOut {
    fn drop(&mut self) {
        self.0
            .pushes_out
            .fetch_sub(1, std::sync::atomic::Ordering::SeqCst);
    }
}

impl App {
    /// Ends when the process was asked to stop; at once when that already happened.
    pub fn stopping(&self) -> impl std::future::Future<Output = ()> + Send + 'static {
        let mut rx = self.stop.subscribe();
        async move {
            let _ = rx.wait_for(|stop| *stop).await;
        }
    }

    /// Hold the answer while a push is on its way: a stop waits until it is dropped.
    pub fn push_out(self: &Arc<Self>) -> PushOut {
        self.pushes_out
            .fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        PushOut(self.clone())
    }

    pub fn new(cfg: Config, key: Key, pusher: Arc<dyn Pusher>) -> Result<AppState, String> {
        std::fs::create_dir_all(cfg.data_dir.join("blobs")).map_err(|e| e.to_string())?;
        let mut conn =
            Connection::open(cfg.data_dir.join("relay.db")).map_err(|e| e.to_string())?;
        crate::signin::register_fold(&conn).map_err(|e| e.to_string())?;
        crate::store::check_schema(&conn)?;
        crate::store::init(&conn).map_err(crate::store::start_error)?;
        // ORCH-3383: the relay's own keys, made once; lost keys are reported, never silently replaced
        crate::relaycard::ensure(&mut conn, &key, &cfg.public_url).map_err(|e| e.to_string())?;
        crate::partners::init(&conn).map_err(crate::store::start_error)?;
        crate::fed::init(&conn).map_err(crate::store::start_error)?;
        crate::fedlinks::init(&conn).map_err(crate::store::start_error)?;
        if let Ok(Some(crate::relaycard::KeyState::Lost)) = crate::relaycard::load(&conn, &key) {
            tracing::warn!("this relay's keys are lost: no relay card is served; run `orch-relay admin keys new --confirm-lost`");
        }
        let relay_card = Mutex::new(crate::relaycard::build_card(&conn, &key, &cfg.public_url));
        crate::transcribe::move_legacy_service(&conn, &key).map_err(|e| e.to_string())?;
        // ORCH-4262: after an update the stored list of a web device or old browser link may still be the admin's
        // full list (feed and fan-out read it); bring every one in line with its live reach once at start.
        // One transaction: all lists and their refresh hints, or none (the next start tries again). A failure is
        // logged and the relay still starts; the lists then stay as they were until the next switch change.
        let synced = conn.transaction().and_then(|tx| {
            crate::phonesignin::drop_phone_codes(&tx)?;
            crate::webapp::drop_phones_without_person(&tx, &key)?;
            crate::webapp::sync(&tx, &key)?;
            tx.commit()
        });
        if let Err(e) = synced {
            tracing::warn!(
                "could not bring the web devices' workspace lists in line at start: {e}"
            );
        }
        crate::pushtimes::init(&conn).map_err(crate::store::start_error)?;
        crate::mcpcall::after_start(&conn).map_err(|e| e.to_string())?;
        crate::store::write_schema(&conn).map_err(crate::store::start_error)?;
        let limits = upload_limits_from_env();
        Ok(Arc::new(App {
            cfg,
            key,
            db: Db(Mutex::new(conn)),
            notify: Notify::new(),
            stop: tokio::sync::watch::Sender::new(false),
            pushes_out: Default::default(),
            pusher,
            web_send: Mutex::new(
                crate::webpush::test_sender().unwrap_or_else(|| Arc::new(crate::webpush::Https)),
            ),
            own_service: Mutex::new(Arc::new(crate::transcribe::SelfHosted::default())),
            speaker: Mutex::new(Arc::new(Aura::default())),
            transcribe_rate: Mutex::new(HashMap::new()),
            upload_slots: tokio::sync::Semaphore::new(4),
            upload_wait_ms: 5_000.into(),
            upload_idle_ms: 20_000.into(),
            upload_grace_ms: limits.grace_ms.into(),
            ws_uploads_per_workspace: limits.per_workspace.into(),
            ws_upload_min_bps: limits.min_bps.into(),
            upload_inflight: Mutex::new(HashMap::new()),
            ws_uploads: Mutex::new(HashMap::new()),
            sends_per_minute: u32::try_from(env_num(
                "ORCH_RELAY_SENDS_PER_MINUTE",
                SENDS_PER_MINUTE.into(),
            ))
            .unwrap_or(u32::MAX)
            .into(),
            files_store_max: env_num("ORCH_RELAY_FILES_GB_PER_WORKSPACE", FILES_GB)
                .saturating_mul(1 << 30)
                .into(),
            messages_store_max: env_num("ORCH_RELAY_MESSAGES_GB_PER_WORKSPACE", MESSAGES_GB)
                .saturating_mul(1 << 30)
                .into(),
            message_bytes: Mutex::new(HashMap::new()),
            downloads: Mutex::new(HashMap::new()),
            push_budget: Mutex::new(HashMap::new()),
            result_pushes: Mutex::new(HashMap::new()),
            webhook_rate: Mutex::new(HashMap::new()),
            webhook_bytes: Mutex::new(HashMap::new()),
            webhook_calls_per_minute: WEBHOOK_CALLS_PER_MINUTE.into(),
            webhook_bytes_per_day: WEBHOOK_BYTES_PER_DAY.into(),
            inbox_uploads: Mutex::new(HashMap::new()),
            webhook_inbox_day_calls: Mutex::new(HashMap::new()),
            webhook_inbox_calls_per_day: WEBHOOK_INBOX_CALLS_PER_DAY.into(),
            webhook_inbox_bytes_per_day: WEBHOOK_INBOX_BYTES_PER_DAY.into(),
            inbox_store_max: INBOX_STORE_MAX.into(),
            subs: Default::default(),
            feed_streams: Mutex::new(HashMap::new()),
            live_words: Default::default(),
            pushes_waiting: Default::default(),
            signin: Default::default(),
            mcp_returns: Default::default(),
            mcp_shared: Default::default(),
            relay_card,
        }))
    }

    pub fn upload_wait(&self) -> std::time::Duration {
        std::time::Duration::from_millis(
            self.upload_wait_ms
                .load(std::sync::atomic::Ordering::Relaxed),
        )
    }

    pub fn upload_grace(&self) -> std::time::Duration {
        std::time::Duration::from_millis(
            self.upload_grace_ms
                .load(std::sync::atomic::Ordering::Relaxed),
        )
    }

    pub fn upload_idle(&self) -> std::time::Duration {
        std::time::Duration::from_millis(
            self.upload_idle_ms
                .load(std::sync::atomic::Ordering::Relaxed),
        )
    }

    /// Counts one call of `bytes` payload against webhook `id` at time `now`, or refuses it without counting.
    /// Call only after the token was verified, so a caller without the token cannot use up the limit.
    pub fn webhook_admit(&self, id: &str, bytes: u64, now: i64) -> Result<(), WebhookLimit> {
        self.admit(id, bytes, now, false, true)
    }

    /// Like `webhook_admit` for an Inbox webhook: also at most `webhook_inbox_calls_per_day` calls a UTC day, and
    /// the larger inbox byte cap. The check and the count happen in one lock section, so two calls at once cannot
    /// both pass the cap.
    pub fn webhook_admit_inbox(&self, id: &str, bytes: u64, now: i64) -> Result<(), WebhookLimit> {
        self.admit(id, bytes, now, true, true)
    }

    /// The same checks as `webhook_admit_inbox`, counting nothing: refuses early, before a body is read.
    pub fn webhook_peek_inbox(&self, id: &str, bytes: u64, now: i64) -> Result<(), WebhookLimit> {
        self.admit(id, bytes, now, true, false)
    }

    fn admit(
        &self,
        id: &str,
        bytes: u64,
        now: i64,
        inbox: bool,
        count: bool,
    ) -> Result<(), WebhookLimit> {
        use std::sync::atomic::Ordering::Relaxed;
        let per_min = self.webhook_calls_per_minute.load(Relaxed);
        let per_day = if inbox {
            self.webhook_inbox_bytes_per_day.load(Relaxed)
        } else {
            self.webhook_bytes_per_day.load(Relaxed)
        };
        let calls_day = self.webhook_inbox_calls_per_day.load(Relaxed);
        let day = now.div_euclid(86_400);
        let mut rate = self.webhook_rate.lock().unwrap();
        let mut used = self.webhook_bytes.lock().unwrap();
        let mut days = self.webhook_inbox_day_calls.lock().unwrap();
        if rate.len() > WEBHOOK_RATE_PRUNE_AT {
            rate.retain(|_, e| now - e.0 < 60);
        }
        if used.len() > WEBHOOK_RATE_PRUNE_AT {
            used.retain(|_, e| e.0 == day);
        }
        if days.len() > WEBHOOK_RATE_PRUNE_AT {
            days.retain(|_, e| e.0 == day);
        }
        let r = rate.entry(id.to_string()).or_insert((now, 0));
        if now - r.0 >= 60 {
            *r = (now, 0);
        }
        let u = used.entry(id.to_string()).or_insert((day, 0));
        if u.0 != day {
            *u = (day, 0);
        }
        let d = days.entry(id.to_string()).or_insert((day, 0));
        if d.0 != day {
            *d = (day, 0);
        }
        if r.1 >= per_min {
            return Err(WebhookLimit::Calls((r.0 + 60 - now).max(1)));
        }
        let to_midnight = (day + 1) * 86_400 - now;
        if inbox && d.1 >= calls_day {
            return Err(WebhookLimit::CallsToday(to_midnight));
        }
        if u.1.saturating_add(bytes) > per_day {
            return Err(WebhookLimit::Bytes(to_midnight));
        }
        if count {
            r.1 += 1;
            u.1 += bytes;
            if inbox {
                d.1 += 1;
            }
        }
        Ok(())
    }

    pub fn blob_path(&self, id: &str) -> PathBuf {
        self.cfg.data_dir.join("blobs").join(id)
    }
}

#[cfg(test)]
mod tests {
    use super::PushBudget;

    #[test]
    fn push_budget_10s_and_30_per_hour() {
        let mut b = PushBudget::default();
        assert!(b.allow(1000));
        assert!(!b.allow(1005), "within 10 s");
        let mut t = 1000;
        for _ in 0..29 {
            t += 10;
            assert!(b.allow(t));
        }
        assert!(!b.allow(t + 10), "31st in the hour");
        assert!(b.allow(1000 + 3600), "new hour");
    }
}

#[cfg(test)]
mod upload_limit_tests {
    use super::upload_limits;

    #[test]
    fn upload_limits_have_sane_defaults_and_bounds() {
        let d = upload_limits(|_| None);
        assert_eq!(
            (d.per_workspace, d.min_bps, d.grace_ms),
            (2, 32 * 1024, 30_000)
        );
        let set = |k: &'static str, v: &'static str| move |q: &str| (q == k).then(|| v.to_string());
        // the share stays at most half the slots, at least one
        assert_eq!(
            upload_limits(set("ORCH_RELAY_UPLOADS_PER_WORKSPACE", "9")).per_workspace,
            2
        );
        assert_eq!(
            upload_limits(set("ORCH_RELAY_UPLOADS_PER_WORKSPACE", "0")).per_workspace,
            1
        );
        // a weak uplink: lower floor, or 0 = off
        assert_eq!(
            upload_limits(set("ORCH_RELAY_UPLOAD_MIN_KBPS", "8")).min_bps,
            8 * 1024
        );
        assert_eq!(
            upload_limits(set("ORCH_RELAY_UPLOAD_MIN_KBPS", "0")).min_bps,
            0
        );
        assert_eq!(
            upload_limits(set("ORCH_RELAY_UPLOAD_GRACE_SECS", "120")).grace_ms,
            120_000
        );
        assert_eq!(
            upload_limits(set("ORCH_RELAY_UPLOAD_GRACE_SECS", "x")).grace_ms,
            30_000
        );
    }
}
