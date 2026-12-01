//! End-to-end tests against the router, on a scratch copy of example/content, with an in-memory mailer and a
//! local stand-in for open-meteo. Run: cargo test
use crate::mail::{Mail, Mailer};
use crate::{router, App, Settings};
use axum::body::Body;
use axum::http::{header, HeaderMap, Request, StatusCode};
use axum::Router;
use http_body_util::BodyExt;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use tower::ServiceExt;

const SYNC: &str = "sync-test-token";
const GPS: &str = "gps-test-token";
const TRIP: &str = "beispielreise-2026";

static WEATHER_CALLS: AtomicUsize = AtomicUsize::new(0);

struct T {
    app: Arc<App>,
    dir: PathBuf,
    r: Router,
}

impl Drop for T {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

struct Resp {
    status: StatusCode,
    headers: HeaderMap,
    body: Vec<u8>,
}

impl Resp {
    fn json(&self) -> Value {
        serde_json::from_slice(&self.body).unwrap_or(Value::Null)
    }
    fn h(&self, k: header::HeaderName) -> String {
        self.headers.get(k).and_then(|v| v.to_str().ok()).unwrap_or("").to_string()
    }
}

fn copy_dir(a: &Path, b: &Path) {
    std::fs::create_dir_all(b).unwrap();
    for e in std::fs::read_dir(a).unwrap().flatten() {
        let to = b.join(e.file_name());
        if e.path().is_dir() {
            copy_dir(&e.path(), &to)
        } else {
            std::fs::copy(e.path(), to).unwrap();
        }
    }
}

/// A local HTTP server that answers like open-meteo's `current` block.
async fn weather_stub() -> String {
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = l.local_addr().unwrap().port();
    let r = Router::new().route(
        "/w",
        axum::routing::get(|| async {
            WEATHER_CALLS.fetch_add(1, Ordering::SeqCst);
            axum::Json(json!({"current": {"temperature_2m": 11.5, "weather_code": 3, "wind_speed_10m": 7.2, "is_day": 1}}))
        }),
    );
    tokio::spawn(async move { axum::serve(l, r).await.unwrap() });
    format!("http://127.0.0.1:{port}/w?lat={{lat}}&lon={{lon}}")
}

async fn setup_with(f: impl FnOnce(&mut Settings)) -> T {
    static N: AtomicUsize = AtomicUsize::new(0);
    let dir = std::env::temp_dir().join(format!("mini-test-{}-{}", std::process::id(), N.fetch_add(1, Ordering::SeqCst)));
    let _ = std::fs::remove_dir_all(&dir);
    copy_dir(&Path::new(env!("CARGO_MANIFEST_DIR")).join("../example/content"), &dir.join("content"));
    let mut s = Settings { sync_token: Some(SYNC.into()), gps_token: Some(GPS.into()), secret: Some("test-secret".into()), weather_url: weather_stub().await, weather_min_secs: 0, public_url: Some("https://mini.test/a/travel/".into()), max_file_mb: 1, ..Settings::default() };
    f(&mut s);
    let db = rusqlite::Connection::open_in_memory().unwrap();
    let app = Arc::new(App::with_db(dir.clone(), dir.join("web"), dir.join("content"), dir.join("cache"), db, s, Mailer::Memory(Mutex::new(vec![]))).unwrap());
    T { r: router(app.clone()), app, dir }
}

async fn setup() -> T {
    setup_with(|_| {}).await
}

impl T {
    async fn call(&self, method: &str, uri: &str, hdrs: &[(&str, &str)], body: impl Into<Body>) -> Resp {
        let mut b = Request::builder().method(method).uri(uri);
        for (k, v) in hdrs {
            b = b.header(*k, *v);
        }
        let res = self.r.clone().oneshot(b.body(body.into()).unwrap()).await.unwrap();
        let status = res.status();
        let headers = res.headers().clone();
        let body = res.into_body().collect().await.unwrap().to_bytes().to_vec();
        Resp { status, headers, body }
    }
    async fn get(&self, uri: &str, hdrs: &[(&str, &str)]) -> Resp {
        self.call("GET", uri, hdrs, Body::empty()).await
    }
    async fn post(&self, uri: &str, hdrs: &[(&str, &str)], v: Value) -> Resp {
        let mut h = hdrs.to_vec();
        h.push(("content-type", "application/json"));
        self.call("POST", uri, &h, v.to_string()).await
    }
    fn write(&self, rel: &str, s: &str) {
        let p = self.app.content.join(rel);
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(p, s).unwrap();
    }
    fn mails(&self) -> Vec<Mail> {
        match &self.app.mailer {
            Mailer::Memory(v) => v.lock().unwrap().clone(),
            _ => vec![],
        }
    }
    /// Waits for mail number `n` (sending runs in the background).
    async fn mail(&self, n: usize) -> Option<Mail> {
        for _ in 0..100 {
            if let Some(m) = self.mails().get(n) {
                return Some(m.clone());
            }
            tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        }
        None
    }
    fn set_config(&self, f: impl FnOnce(&mut Value)) {
        let p = self.app.content.join("config.json");
        let mut v: Value = serde_json::from_slice(&std::fs::read(&p).unwrap()).unwrap();
        f(&mut v);
        std::fs::write(&p, v.to_string()).unwrap();
        // mtime granularity: make sure the cached config is seen as changed
        *self.app.cfg.lock().unwrap() = None;
    }
    /// Invite, request a code, read it from the mail, verify: returns the session token.
    async fn sign_in(&self, name: &str, email: &str) -> String {
        self.write("guests.json", &json!([email]).to_string());
        let n = self.mails().len();
        assert_eq!(self.post("/api/auth/start", &[], json!({"name": name, "email": email})).await.status, 200);
        let m = self.mail(n).await.expect("mail sent");
        let r = self.post("/api/auth/verify", &[], json!({"email": email, "code": code_of(&m)})).await;
        assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
        r.json()["token"].as_str().unwrap().to_string()
    }
}

fn code_of(m: &Mail) -> String {
    m.subject.rsplit(' ').next().unwrap().to_string()
}

fn link_of(m: &Mail) -> String {
    let i = m.body.find("?signin=").unwrap() + 8;
    m.body[i..].split_whitespace().next().unwrap().to_string()
}

fn cookie(tok: &str) -> String {
    format!("mini_session={tok}")
}

// ---------- content ----------

#[tokio::test(flavor = "multi_thread")]
async fn trip_json_public_and_reader_views() {
    let t = setup().await;
    let idx = t.get("/api/index.json", &[]).await;
    assert_eq!(idx.status, 200);
    assert_eq!(idx.json()["trips"][0]["id"], TRIP);
    assert!(idx.json()["trips"][0].get("costTotalCHF").is_none());

    let p = t.get(&format!("/api/trips/{TRIP}.json"), &[]).await;
    assert_eq!(p.status, 200);
    assert!(p.h(header::CACHE_CONTROL).contains("no-cache"));
    let pj = p.json();
    assert_eq!(pj["entries"].as_array().unwrap().len(), 2, "day 2 of the example is guest-only");
    assert!(pj.get("costTotalCHF").is_none(), "public view hides costs");
    assert!(!String::from_utf8_lossy(&p.body).contains("tag-2-am-see"), "guest-only day and its photos hidden");

    // ETag revalidation
    let etag = p.h(header::ETAG);
    assert_eq!(t.get(&format!("/api/trips/{TRIP}.json"), &[("if-none-match", &etag)]).await.status, 304);

    let tok = t.sign_in("Anna", "anna@example.com").await;
    let g = t.get(&format!("/api/trips/{TRIP}.json"), &[("cookie", &cookie(&tok))]).await;
    assert!(g.h(header::CACHE_CONTROL).contains("private"));
    assert!(g.json()["costTotalCHF"].as_f64().is_some());
    assert_eq!(g.json()["entries"].as_array().unwrap().len(), 3);
    assert!(String::from_utf8_lossy(&g.body).contains("p2.jpg"));
    // Authorization header works too
    let g2 = t.get(&format!("/api/trips/{TRIP}.json"), &[("authorization", &format!("Reader {tok}"))]).await;
    assert_eq!(g2.body, g.body);

    assert_eq!(t.get("/api/trips/nope.json", &[]).await.status, 404);
    assert_eq!(t.get("/health", &[]).await.status, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn guest_only_trip_is_404_for_public() {
    let t = setup().await;
    let p = t.app.content.join(format!("trips/{TRIP}/trip.json"));
    let s = std::fs::read_to_string(&p).unwrap().replace("\"public\"", "\"guest\"");
    std::fs::write(&p, s).unwrap();
    assert_eq!(t.get(&format!("/api/trips/{TRIP}.json"), &[]).await.status, 404);
    assert_eq!(t.get("/api/index.json", &[]).await.json()["trips"].as_array().unwrap().len(), 0);
    let tok = t.sign_in("Anna", "anna@example.com").await;
    assert_eq!(t.get(&format!("/api/trips/{TRIP}.json"), &[("cookie", &cookie(&tok))]).await.status, 200);
}

// ---------- media ----------

#[tokio::test(flavor = "multi_thread")]
async fn image_variant_is_made_once_then_cached() {
    let t = setup().await;
    let url = format!("/media/{TRIP}/tag-3-heimreise/p0.jpg?w=640&v=abc");
    let a = t.get(&url, &[]).await;
    assert_eq!(a.status, 200);
    assert_eq!(a.h(header::CONTENT_TYPE), "image/jpeg");
    assert!(a.h(header::CACHE_CONTROL).contains("max-age=31536000, immutable"));
    assert!(a.h(header::CACHE_CONTROL).starts_with("public"));
    let img = image::load_from_memory(&a.body).unwrap();
    assert_eq!(img.width(), 640);
    let cached: Vec<_> = walk(&t.app.cache);
    assert_eq!(cached.len(), 1, "one variant on disk");
    let mtime = std::fs::metadata(&cached[0]).unwrap().modified().unwrap();

    let b = t.get(&url, &[]).await;
    assert_eq!(b.status, 200);
    assert_eq!(a.body, b.body);
    assert_eq!(std::fs::metadata(&cached[0]).unwrap().modified().unwrap(), mtime, "served from cache, not made again");
    assert_eq!(t.get(&url, &[("if-none-match", &a.h(header::ETAG))]).await.status, 304);

    assert_eq!(t.get(&format!("/media/{TRIP}/tag-3-heimreise/p0.jpg?w=999"), &[]).await.status, 400);
    assert_eq!(t.get(&format!("/media/{TRIP}/tag-3-heimreise/p0.jpg?w=1280&v=abc"), &[]).await.status, 200);
    assert_eq!(walk(&t.app.cache).len(), 2);
}

fn walk(d: &Path) -> Vec<PathBuf> {
    let mut out = vec![];
    for e in std::fs::read_dir(d).into_iter().flatten().flatten() {
        if e.path().is_dir() {
            out.extend(walk(&e.path()));
        } else {
            out.push(e.path());
        }
    }
    out
}

#[tokio::test(flavor = "multi_thread")]
async fn guest_only_media_and_range() {
    let t = setup().await;
    let guest_photo = format!("/media/{TRIP}/tag-2-am-see/p2.jpg?w=640");
    assert_eq!(t.get(&guest_photo, &[]).await.status, 404, "guest-only photo looks missing");
    let tok = t.sign_in("Anna", "anna@example.com").await;
    let r = t.get(&guest_photo, &[("cookie", &cookie(&tok))]).await;
    assert_eq!(r.status, 200);
    assert!(r.h(header::CACHE_CONTROL).starts_with("private"));
    assert_eq!(t.get(&format!("{guest_photo}&g={tok}"), &[]).await.status, 200, "?g= fallback");

    // original with Range (videos use the same path)
    let orig = format!("/media/{TRIP}/tag-3-heimreise/p0.jpg?v=abc");
    let r = t.get(&orig, &[("range", "bytes=0-99")]).await;
    assert_eq!(r.status, 206);
    assert_eq!(r.body.len(), 100);
    assert!(r.h(header::CONTENT_RANGE).starts_with("bytes 0-99/"));
    assert!(r.h(header::CACHE_CONTROL).contains("immutable"));

    // a video file referenced by an entry is served with Range
    let mp4 = vec![7u8; 5000];
    std::fs::write(t.app.content.join(format!("trips/{TRIP}/media/tag-3-heimreise/clip.mp4")), &mp4).unwrap();
    let e = t.app.content.join(format!("trips/{TRIP}/entries/2026-11-03-tag-3-heimreise.json"));
    let mut v: Value = serde_json::from_slice(&std::fs::read(&e).unwrap()).unwrap();
    v["media"].as_array_mut().unwrap().push(json!({"src": format!("/media/{TRIP}/tag-3-heimreise/clip.mp4"), "type": "video"}));
    std::fs::write(&e, v.to_string()).unwrap();
    let r = t.get(&format!("/media/{TRIP}/tag-3-heimreise/clip.mp4"), &[("range", "bytes=1000-1999")]).await;
    assert_eq!(r.status, 206);
    assert_eq!(r.body.len(), 1000);

    assert_eq!(t.get(&format!("/media/{TRIP}/tag-2-am-see/missing.jpg"), &[]).await.status, 404);
    assert_eq!(t.get(&format!("/media/{TRIP}/..%2f..%2fconfig.json/x"), &[]).await.status, 404);
}

// ---------- sync ----------

#[tokio::test(flavor = "multi_thread")]
async fn sync_manifest_upload_delete() {
    let t = setup().await;
    let auth = format!("Bearer {SYNC}");
    let h = [("authorization", auth.as_str())];
    assert_eq!(t.get("/api/sync/manifest", &[]).await.status, 401);
    assert_eq!(t.get("/api/sync/manifest", &[("authorization", "Bearer wrong")]).await.status, 401);
    assert_eq!(t.get("/api/sync/manifest", &[("authorization", &format!("Bearer {GPS}"))]).await.status, 401, "gps token cannot sync");
    let m = t.get("/api/sync/manifest", &h).await;
    assert_eq!(m.status, 200);
    let files = m.json()["files"].as_array().unwrap().clone();
    let paths: Vec<&str> = files.iter().map(|f| f["path"].as_str().unwrap()).collect();
    assert!(paths.contains(&"config.json"));
    assert!(paths.contains(&"gps/2026-10.jsonl"));
    assert!(paths.iter().any(|p| p.ends_with("tag-2-am-see/p0.jpg")));
    let cfg = files.iter().find(|f| f["path"] == "config.json").unwrap();
    assert_eq!(cfg["sha256"].as_str().unwrap(), crate::util::sha_hex(&std::fs::read(t.app.content.join("config.json")).unwrap()));

    // a new day goes live the moment its file lands
    let day = json!({"title": "Tag 4", "date": "2026-11-04", "content": "Neu.", "status": "published"}).to_string();
    let sha = crate::util::sha_hex(day.as_bytes());
    let path = format!("/api/sync/file/trips/{TRIP}/entries/2026-11-04-tag-4.json");
    let r = t.call("PUT", &path, &[h[0], ("x-sha256", &sha)], day.clone()).await;
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    assert_eq!(r.json()["sha256"], sha);
    assert_eq!(t.get(&format!("/api/trips/{TRIP}.json"), &[]).await.json()["entries"].as_array().unwrap().len(), 3);
    assert_eq!(t.get(&path, &h).await.body, day.as_bytes());

    // wrong checksum: refused, nothing left behind
    let bad = format!("/api/sync/file/trips/{TRIP}/entries/bad.json");
    assert_eq!(t.call("PUT", &bad, &[h[0], ("x-sha256", "00")], "x").await.status, 422);
    assert!(!t.app.content.join(format!("trips/{TRIP}/entries/bad.json")).exists());
    assert!(walk(&t.app.content).iter().all(|p| !p.file_name().unwrap().to_string_lossy().starts_with(".tmp")));

    // path rules
    assert_eq!(t.call("PUT", "/api/sync/file/mini.sqlite", &h, "x").await.status, 403);
    assert_eq!(t.call("PUT", "/api/sync/file/cache/x.jpg", &h, "x").await.status, 403);
    assert_eq!(t.call("PUT", "/api/sync/file/trips/../../x", &h, "x").await.status, 400);
    assert_eq!(t.call("PUT", "/api/sync/file/trips/%2e%2e/x", &h, "x").await.status, 400);
    assert_eq!(t.call("PUT", "/api/sync/file/trips/a/.hidden", &h, "x").await.status, 400);
    assert_eq!(t.call("PUT", "/api/sync/file/guests.json", &h, "[]").await.status, 200, "invite list syncs");

    // size limit (test server: 1 MB)
    let big = vec![b'x'; 1024 * 1024 + 10];
    assert_eq!(t.call("PUT", &format!("/api/sync/file/trips/{TRIP}/big.bin"), &h, big).await.status, 413);

    // delete
    assert_eq!(t.call("DELETE", &path, &h, Body::empty()).await.status, 200);
    assert_eq!(t.call("DELETE", &path, &h, Body::empty()).await.status, 404);
    assert_eq!(t.get(&format!("/api/trips/{TRIP}.json"), &[]).await.json()["entries"].as_array().unwrap().len(), 2);
}

#[tokio::test(flavor = "multi_thread")]
async fn sync_disabled_without_token() {
    let t = setup_with(|s| s.sync_token = None).await;
    assert_eq!(t.get("/api/sync/manifest", &[("authorization", "Bearer x")]).await.status, 503);
}

#[tokio::test(flavor = "multi_thread")]
async fn sync_merges_gps_and_weather_logs() {
    let t = setup().await;
    let auth = format!("Bearer {SYNC}");
    let h = [("authorization", auth.as_str())];
    // the laptop has one point the server does not have, and an older copy of one it has
    let laptop = "[1793000000, 46.95, 7.45]\n[1793000300, 46.951, 7.451, \"bike\"]\n";
    let r = t.call("PUT", "/api/sync/file/gps/2026-10.jsonl", &h, laptop).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.json()["merged"], true);
    assert_eq!(r.json()["added"], 1);
    let back = String::from_utf8(t.get("/api/sync/file/gps/2026-10.jsonl", &h).await.body).unwrap();
    let ts: Vec<i64> = back.lines().map(|l| serde_json::from_str::<Value>(l).unwrap()[0].as_i64().unwrap()).collect();
    assert!(ts.windows(2).all(|w| w[0] < w[1]), "sorted by time");
    assert!(ts.contains(&1793000300) && ts.contains(&1793000600), "both sides kept");
    // weather now.json: the newer one wins
    t.write("weather/now.json", &json!({"t": 2000, "temp": 5}).to_string());
    t.call("PUT", "/api/sync/file/weather/now.json", &h, json!({"t": 1000, "temp": 1}).to_string()).await;
    assert_eq!(serde_json::from_slice::<Value>(&t.get("/api/sync/file/weather/now.json", &h).await.body).unwrap()["t"], 2000);
}

// ---------- GPS + weather ----------

#[tokio::test(flavor = "multi_thread")]
async fn gps_upload_appends_and_fetches_weather() {
    let t = setup().await;
    let body = |v: Value| v.to_string();
    assert_eq!(t.call("POST", "/api/gps", &[("content-type", "application/json")], body(json!([]))).await.status, 401);
    assert_eq!(t.call("POST", "/api/gps", &[("content-type", "application/json"), ("authorization", &format!("Bearer {SYNC}"))], body(json!([]))).await.status, 401, "sync token cannot post GPS");
    let now = crate::util::now_secs();
    let fixes = json!([[now - 100, 47.5, 8.5, "car", 420], [now - 50, 47.51, 8.51], [1, 0, 0], [now - 100, 47.5, 8.5, "car", 420], [now, 999, 8.5]]);
    let before = WEATHER_CALLS.load(Ordering::SeqCst);
    let r = t.call("POST", "/api/gps", &[("content-type", "application/json"), ("authorization", &format!("Bearer {GPS}"))], body(fixes)).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.json(), json!({"accepted": 3, "rejected": 2, "added": 2}));
    let month = crate::util::year_month(now - 50);
    let log = std::fs::read_to_string(t.app.content.join(format!("gps/{month}.jsonl"))).unwrap();
    assert!(log.contains("\"car\",420"));
    // weather for the newest point lands in weather/now.json and the month log
    let now_json = t.app.content.join("weather/now.json");
    for _ in 0..150 {
        if now_json.exists() {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
    }
    let w: Value = serde_json::from_slice(&std::fs::read(&now_json).expect("weather/now.json written")).unwrap();
    assert_eq!(w["t"], now - 50);
    assert_eq!(w["temp"], 11.5);
    assert!(WEATHER_CALLS.load(Ordering::SeqCst) > before);
    assert!(std::fs::read_to_string(t.app.content.join(format!("weather/{month}.jsonl"))).unwrap().contains("11.5"));
    // the laptop sees them through the manifest
    let m = t.get("/api/sync/manifest", &[("authorization", &format!("Bearer {SYNC}"))]).await.json();
    assert!(m["files"].as_array().unwrap().iter().any(|f| f["path"] == "weather/now.json"));
}

#[tokio::test(flavor = "multi_thread")]
async fn now_is_delayed_and_needs_sign_in() {
    let t = setup().await;
    assert_eq!(t.get("/api/now", &[]).await.status, 401);
    let tok = t.sign_in("Anna", "anna@example.com").await;
    let now = crate::util::now_secs();
    let ym = crate::util::year_month(now);
    t.write(&format!("gps/{ym}.jsonl"), &format!("[{}, 47.123, 8.456]\n[{}, 48.0, 9.0]\n", now - 7 * 3600, now - 60));
    let r = t.get("/api/now", &[("cookie", &cookie(&tok))]).await.json();
    assert_eq!(r["t"], now - 7 * 3600, "the point 6 h ago, not the live one");
    assert_eq!(r["lat"], 47.12, "snapped to the town grid");
}

// ---------- sign-in ----------

#[tokio::test(flavor = "multi_thread")]
async fn sign_in_with_code() {
    let t = setup().await;
    t.write("guests.json", &json!(["anna@example.com"]).to_string());
    let r = t.post("/api/auth/start", &[], json!({"name": " Anna ", "email": "Anna@Example.com", "lang": "en"})).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.json(), json!({"sent": true, "expiresIn": 900}));
    let m = t.mail(0).await.unwrap();
    assert_eq!(m.to, "anna@example.com");
    assert!(m.subject.starts_with("Your sign-in code: "));
    let code = code_of(&m);
    assert_eq!(code.len(), 6);
    assert!(code.chars().all(|c| c.is_ascii_digit()));
    assert!(m.body.contains("https://mini.test/a/travel/?signin="));
    assert!(m.body.contains("Hi Anna"));

    let wrong = if code == "000000" { "111111" } else { "000000" };
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "anna@example.com", "code": wrong})).await.status, 401);
    let ok = t.post("/api/auth/verify", &[], json!({"email": "anna@example.com", "code": code})).await;
    assert_eq!(ok.status, 200);
    let tok = ok.json()["token"].as_str().unwrap().to_string();
    let set = ok.h(header::SET_COOKIE);
    assert!(set.contains("Max-Age=31536000") && set.contains("HttpOnly") && set.contains("Secure"), "{set}");
    assert!(set.contains("Path=/a/travel/;"), "cookie limited to the app's own path: {set}");
    let exp = ok.json()["expires"].as_i64().unwrap();
    assert!((exp - crate::util::now_secs() - 365 * 86400).abs() < 10);
    // one use
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "anna@example.com", "code": code})).await.status, 401);

    let me = t.get("/api/me", &[("cookie", &cookie(&tok))]).await.json();
    assert_eq!(me["signedIn"], true);
    assert_eq!(me["name"], "Anna");
    assert_eq!(t.get("/api/me", &[]).await.json()["signedIn"], false);

    // sign out ends the session
    assert_eq!(t.post("/api/auth/signout", &[("cookie", &cookie(&tok))], json!({})).await.status, 200);
    assert_eq!(t.get("/api/me", &[("cookie", &cookie(&tok))]).await.json()["signedIn"], false);
}

#[tokio::test(flavor = "multi_thread")]
async fn sign_in_with_link_once() {
    let t = setup().await;
    t.write("guests.json", &json!({"guests": [{"email": "bela@example.com", "name": "Béla"}]}).to_string());
    t.post("/api/auth/start", &[], json!({"name": "Béla", "email": "bela@example.com", "lang": "hu"})).await;
    let m = t.mail(0).await.unwrap();
    assert!(m.subject.starts_with("Belépési kód"));
    let link = link_of(&m);
    let r = t.post("/api/auth/link", &[], json!({"token": link})).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.json()["name"], "Béla");
    assert_eq!(t.post("/api/auth/link", &[], json!({"token": link})).await.status, 401, "one use");
    // the code from the same mail is used up too
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "bela@example.com", "code": code_of(&m)})).await.status, 401);
    assert_eq!(t.post("/api/auth/link", &[], json!({"token": "nope"})).await.status, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn five_wrong_tries_lock_the_code() {
    let t = setup().await;
    t.write("guests.json", &json!(["anna@example.com"]).to_string());
    t.post("/api/auth/start", &[], json!({"name": "Anna", "email": "anna@example.com"})).await;
    let code = code_of(&t.mail(0).await.unwrap());
    let wrong = if code == "000000" { "111111" } else { "000000" };
    for _ in 0..5 {
        assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "anna@example.com", "code": wrong})).await.status, 401);
    }
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "anna@example.com", "code": code})).await.status, 401, "locked after 5 wrong tries");
    // someone guessing codes cannot kill the mailed link
    assert_eq!(t.post("/api/auth/link", &[], json!({"token": link_of(&t.mail(0).await.unwrap())})).await.status, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_second_request_does_not_void_the_first_code() {
    let t = setup().await;
    t.write("guests.json", &json!(["anna@example.com"]).to_string());
    t.post("/api/auth/start", &[], json!({"name": "Anna", "email": "anna@example.com"})).await;
    t.post("/api/auth/start", &[], json!({"name": "Anna", "email": "anna@example.com"})).await;
    let first = t.mail(0).await.unwrap();
    t.mail(1).await.unwrap();
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "anna@example.com", "code": code_of(&first)})).await.status, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn dropping_an_address_from_guests_json_stops_new_sign_ins() {
    let t = setup().await;
    t.sign_in("Anna", "anna@example.com").await;
    t.write("guests.json", "[]");
    let n = t.mails().len();
    t.post("/api/auth/start", &[], json!({"name": "Anna", "email": "anna@example.com"})).await;
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    assert_eq!(t.mails().len(), n, "no mail once the invite is gone");
}

#[tokio::test(flavor = "multi_thread")]
async fn public_view_leaks_nothing_from_guest_days() {
    let t = setup().await;
    // day 2 (guest) gets its own country and is the trip cover
    let e = t.app.content.join(format!("trips/{TRIP}/entries/2026-11-02-tag-2-am-see.json"));
    let mut v: Value = serde_json::from_slice(&std::fs::read(&e).unwrap()).unwrap();
    v["countryCode"] = json!("HU");
    std::fs::write(&e, v.to_string()).unwrap();
    let tp = t.app.content.join(format!("trips/{TRIP}/trip.json"));
    let mut tj: Value = serde_json::from_slice(&std::fs::read(&tp).unwrap()).unwrap();
    tj["cover"] = json!(format!("/media/{TRIP}/tag-2-am-see/p0.jpg"));
    std::fs::write(&tp, tj.to_string()).unwrap();
    let p = t.get(&format!("/api/trips/{TRIP}.json"), &[]).await;
    let body = String::from_utf8_lossy(&p.body).to_string();
    assert!(!body.contains("2026-11-02"), "no track piece or entry of the guest day");
    assert!(!body.contains("tag-2-am-see"), "no guest photo, also not as cover");
    assert!(!body.contains("\"HU\""), "no country of the guest day");
    assert!(p.json()["cover"].as_str().unwrap().starts_with("media/"));
    let idx = String::from_utf8_lossy(&t.get("/api/index.json", &[]).await.body).to_string();
    assert!(!idx.contains("HU") && !idx.contains("tag-2-am-see"));
    // a reader still sees all of it
    let tok = t.sign_in("Anna", "anna@example.com").await;
    let g = String::from_utf8_lossy(&t.get(&format!("/api/trips/{TRIP}.json"), &[("cookie", &cookie(&tok))]).await.body).to_string();
    assert!(g.contains("2026-11-02") && g.contains("\"HU\""));
}

#[tokio::test(flavor = "multi_thread")]
async fn unknown_visibility_values_count_as_guest() {
    let t = setup().await;
    let e = t.app.content.join(format!("trips/{TRIP}/entries/2026-11-03-tag-3-heimreise.json"));
    let mut v: Value = serde_json::from_slice(&std::fs::read(&e).unwrap()).unwrap();
    v["media"][0]["visibility"] = json!("Guest");
    v["media"][1]["visibility"] = json!("public");
    std::fs::write(&e, v.to_string()).unwrap();
    let body = String::from_utf8_lossy(&t.get(&format!("/api/trips/{TRIP}.json"), &[]).await.body).to_string();
    assert!(!body.contains("tag-3-heimreise/p0.jpg"), "a typo never makes a photo public");
    assert!(body.contains("tag-3-heimreise/p1.jpg"));
    let tp = t.app.content.join(format!("trips/{TRIP}/trip.json"));
    std::fs::write(&tp, std::fs::read_to_string(&tp).unwrap().replace("\"public\"", "\"friends\"")).unwrap();
    assert_eq!(t.get(&format!("/api/trips/{TRIP}.json"), &[]).await.status, 404);
}

#[tokio::test(flavor = "multi_thread")]
async fn manifest_lists_guests_json() {
    let t = setup().await;
    t.write("guests.json", "[]");
    let m = t.get("/api/sync/manifest", &[("authorization", &format!("Bearer {SYNC}"))]).await.json();
    assert!(m["files"].as_array().unwrap().iter().any(|f| f["path"] == "guests.json"));
}

#[tokio::test(flavor = "multi_thread")]
async fn codes_expire_after_15_minutes() {
    let t = setup().await;
    t.write("guests.json", &json!(["anna@example.com"]).to_string());
    t.post("/api/auth/start", &[], json!({"name": "Anna", "email": "anna@example.com"})).await;
    let m = t.mail(0).await.unwrap();
    t.app.db.lock().unwrap().execute("UPDATE signin_codes SET expires = expires - 901", []).unwrap();
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "anna@example.com", "code": code_of(&m)})).await.status, 401);
    assert_eq!(t.post("/api/auth/link", &[], json!({"token": link_of(&m)})).await.status, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn five_codes_per_address_per_hour_same_for_unknown() {
    let t = setup().await;
    t.write("guests.json", &json!(["anna@example.com"]).to_string());
    for email in ["anna@example.com", "stranger@example.com"] {
        for _ in 0..5 {
            assert_eq!(t.post("/api/auth/start", &[], json!({"name": "X", "email": email})).await.status, 200);
        }
        assert_eq!(t.post("/api/auth/start", &[], json!({"name": "X", "email": email})).await.status, 429, "{email}");
    }
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    assert_eq!(t.mails().len(), 5, "only the invited address got mail");
}

#[tokio::test(flavor = "multi_thread")]
async fn global_mail_cap() {
    let t = setup_with(|s| s.mail_per_hour = 2).await;
    t.set_config(|c| c["guest"] = json!({"allow": "anyone"}));
    for i in 0..2 {
        assert_eq!(t.post("/api/auth/start", &[], json!({"name": "X", "email": format!("p{i}@example.com")})).await.status, 200);
    }
    assert_eq!(t.post("/api/auth/start", &[], json!({"name": "X", "email": "p9@example.com"})).await.status, 429);
}

#[tokio::test(flavor = "multi_thread")]
async fn invited_mode_unknown_address_gets_same_answer_and_can_be_approved() {
    let t = setup().await;
    let known = t.sign_in("Anna", "anna@example.com").await;
    let _ = known;
    let a = t.post("/api/auth/start", &[], json!({"name": "Anna", "email": "anna@example.com"})).await;
    let b = t.post("/api/auth/start", &[], json!({"name": "Eve", "email": "eve@example.com"})).await;
    assert_eq!((a.status, a.body.clone()), (b.status, b.body.clone()), "no address probing");
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    assert!(t.mails().iter().all(|m| m.to != "eve@example.com"));
    // guessing a code for an address that got no mail never works
    for c in ["000000", "123456"] {
        assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "eve@example.com", "code": c})).await.status, 401);
    }
    // the owner sees the request and approves it
    let sync = format!("Bearer {SYNC}");
    assert_eq!(t.get("/api/readers", &[]).await.status, 401);
    let list = t.get("/api/readers", &[("authorization", &sync)]).await.json();
    assert_eq!(list["allow"], "invited");
    let eve = list["readers"].as_array().unwrap().iter().find(|r| r["email"] == "eve@example.com").unwrap().clone();
    assert_eq!(eve["status"], "pending");
    assert_eq!(eve["name"], "Eve");
    assert_eq!(t.post("/api/readers/approve", &[("authorization", &sync)], json!({"email": "eve@example.com"})).await.status, 200);
    let n = t.mails().len();
    t.post("/api/auth/start", &[], json!({"name": "Eve", "email": "eve@example.com"})).await;
    let m = t.mail(n).await.expect("approved address gets mail");
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "eve@example.com", "code": code_of(&m)})).await.status, 200);
}

#[tokio::test(flavor = "multi_thread")]
async fn anyone_mode_lets_any_address_in() {
    let t = setup().await;
    t.set_config(|c| c["guest"] = json!({"allow": "anyone", "sessionDays": 30}));
    assert_eq!(t.get("/api/me", &[]).await.json()["allow"], "anyone");
    t.post("/api/auth/start", &[], json!({"name": "Zoe", "email": "zoe@example.org"})).await;
    let m = t.mail(0).await.expect("mail to anyone");
    let r = t.post("/api/auth/verify", &[], json!({"email": "zoe@example.org", "code": code_of(&m)})).await;
    assert_eq!(r.status, 200);
    assert!(r.h(header::SET_COOKIE).contains(&format!("Max-Age={}", 30 * 86400)));
}

#[tokio::test(flavor = "multi_thread")]
async fn removing_a_reader_ends_their_session() {
    let t = setup().await;
    let tok = t.sign_in("Anna", "anna@example.com").await;
    let c = cookie(&tok);
    assert_eq!(t.get("/api/me", &[("cookie", &c)]).await.json()["signedIn"], true);
    let r = t.call("DELETE", "/api/readers/anna@example.com", &[("authorization", &format!("Bearer {SYNC}"))], Body::empty()).await;
    assert_eq!(r.status, 200);
    assert_eq!(r.json()["sessionsEnded"], 1);
    assert_eq!(t.get("/api/me", &[("cookie", &c)]).await.json()["signedIn"], false);
    assert_eq!(t.get(&format!("/media/{TRIP}/tag-2-am-see/p2.jpg"), &[("cookie", &c)]).await.status, 404);
    // a removed address gets the usual answer but no mail, even though it is in guests.json
    let n = t.mails().len();
    assert_eq!(t.post("/api/auth/start", &[], json!({"name": "Anna", "email": "anna@example.com"})).await.status, 200);
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    assert_eq!(t.mails().len(), n);
}

#[tokio::test(flavor = "multi_thread")]
async fn expired_session_greets_by_name() {
    let t = setup().await;
    let tok = t.sign_in("Anna", "anna@example.com").await;
    let (sid, _) = crate::auth::verify_session(&t.app.secret, &tok).unwrap();
    let past = crate::util::now_secs() - 10;
    t.app.db.lock().unwrap().execute("UPDATE sessions SET expires = ?1 WHERE id = ?2", rusqlite::params![past, sid]).unwrap();
    let old = crate::auth::sign_session(&t.app.secret, &sid, past);
    let me = t.get("/api/me", &[("cookie", &cookie(&old))]).await.json();
    assert_eq!(me, json!({"signedIn": false, "expired": true, "name": "Anna", "email": "anna@example.com", "allow": "invited"}));
    // a forged token gets nothing
    let forged = crate::auth::sign_session(b"other", &sid, past);
    assert_eq!(t.get("/api/me", &[("cookie", &cookie(&forged))]).await.json(), json!({"signedIn": false, "allow": "invited"}));
}

#[tokio::test(flavor = "multi_thread")]
async fn bad_sign_in_input() {
    let t = setup().await;
    for b in [json!({"name": "A", "email": "nope"}), json!({"name": "", "email": "a@b.ch"}), json!({"name": "A", "email": "a b@c.ch"}), json!({"name": "A", "email": "a@b"})] {
        assert_eq!(t.post("/api/auth/start", &[], b.clone()).await.status, 400, "{b}");
    }
}

// ---------- comments and reactions ----------

#[tokio::test(flavor = "multi_thread")]
async fn comments_and_reactions() {
    let t = setup().await;
    let day = "2026-11-02-tag-2-am-see";
    assert_eq!(t.get(&format!("/api/comments?trip={TRIP}"), &[]).await.status, 401);
    assert_eq!(t.post("/api/comments", &[], json!({"trip": TRIP, "day": day, "text": "Hi"})).await.status, 401);
    let anna = cookie(&t.sign_in("Anna", "anna@example.com").await);
    let bela = cookie(&t.sign_in("Béla", "bela@example.com").await);

    let c = t.post("/api/comments", &[("cookie", &anna)], json!({"trip": TRIP, "day": day, "text": "<b>Schön</b>", "name": "Fake"})).await;
    assert_eq!(c.status, 200);
    assert_eq!(c.json()["name"], "Anna", "the name is the signed-in reader's");
    let id = c.json()["id"].as_i64().unwrap();
    assert_eq!(t.post("/api/comments", &[("cookie", &anna)], json!({"trip": TRIP, "day": "nope", "text": "x"})).await.status, 404);
    assert_eq!(t.post("/api/comments", &[("cookie", &anna)], json!({"trip": TRIP, "day": day, "text": "  "})).await.status, 400);

    let list = t.get(&format!("/api/comments?trip={TRIP}&day={day}"), &[("cookie", &bela)]).await.json();
    assert_eq!(list.as_array().unwrap().len(), 1);
    assert_eq!(list[0]["text"], "<b>Schön</b>", "stored raw, the page escapes it");
    assert_eq!(list[0]["mine"], false);
    assert!(list[0].get("email").is_none(), "e-mail never shown to other readers");

    // only the author or the owner deletes
    assert_eq!(t.call("DELETE", &format!("/api/comments/{id}"), &[("cookie", &bela)], Body::empty()).await.status, 404);

    // reactions toggle per reader
    let r = t.post("/api/react", &[("cookie", &anna)], json!({"trip": TRIP, "day": day})).await.json();
    assert_eq!(r, json!({"day": day, "heart": 1, "mine": true}));
    t.post("/api/react", &[("cookie", &bela)], json!({"trip": TRIP, "day": day})).await;
    let all = t.get(&format!("/api/reactions?trip={TRIP}"), &[("cookie", &anna)]).await.json();
    assert_eq!(all[day], json!({"heart": 2, "mine": true}));
    let r = t.post("/api/react", &[("cookie", &anna)], json!({"trip": TRIP, "day": day})).await.json();
    assert_eq!(r["heart"], 1);
    assert_eq!(r["mine"], false);
    assert_eq!(t.post("/api/react", &[("cookie", &anna)], json!({"trip": TRIP, "day": day, "kind": "thumbs"})).await.status, 400);

    // the laptop's read-only copy
    let inbox = t.get("/api/sync/inbox", &[("authorization", &format!("Bearer {SYNC}"))]).await.json();
    assert_eq!(inbox["comments"].as_array().unwrap().len(), 1);
    assert_eq!(inbox["reactions"][0]["name"], "Béla");
    assert_eq!(t.get("/api/sync/inbox", &[("cookie", &anna)]).await.status, 401);

    assert_eq!(t.call("DELETE", &format!("/api/comments/{id}"), &[("cookie", &anna)], Body::empty()).await.status, 200);

    // turned off in config
    t.set_config(|c| c["guest"] = json!({"comments": false, "reactions": false}));
    assert_eq!(t.post("/api/comments", &[("cookie", &anna)], json!({"trip": TRIP, "day": day, "text": "x"})).await.status, 403);
    assert_eq!(t.post("/api/react", &[("cookie", &anna)], json!({"trip": TRIP, "day": day})).await.status, 403);
}

// ---------- self-test used by the container health check ----------

#[test]
fn self_check_passes() {
    crate::api::self_check().unwrap();
}

#[tokio::test(flavor = "multi_thread")]
async fn per_ip_limit_on_sign_in_attempts() {
    let t = setup_with(|s| s.ip_per_hour = 3).await;
    let a = [("x-forwarded-for", "10.0.0.9, 203.0.113.7")];
    for _ in 0..3 {
        assert_eq!(t.post("/api/auth/verify", &a, json!({"email": "anna@example.com", "code": "000000"})).await.status, 401);
    }
    assert_eq!(t.post("/api/auth/verify", &a, json!({"email": "x@example.com", "code": "000000"})).await.status, 429, "blocked across addresses");
    assert_eq!(t.post("/api/auth/start", &a, json!({"name": "A", "email": "x@example.com"})).await.status, 429);
    assert_eq!(t.post("/api/auth/link", &a, json!({"token": "x"})).await.status, 429);
    // the right-most entry counts (set by the proxy), so a forged left part does not escape the limit
    assert_eq!(t.post("/api/auth/verify", &[("x-forwarded-for", "1.1.1.1, 203.0.113.7")], json!({"email": "x@example.com", "code": "000000"})).await.status, 429);
    // another network is not affected
    assert_eq!(t.post("/api/auth/start", &[("x-forwarded-for", "198.51.100.2")], json!({"name": "A", "email": "x@example.com"})).await.status, 200);
}

#[test]
fn smtp_needs_public_url() {
    let s = Settings { smtp_url: Some("smtp://localhost:2525".into()), mail_from: Some("a@example.com".into()), ..Settings::default() };
    assert!(Mailer::from_settings(&s).err().unwrap().contains("MINI_PUBLIC_URL"));
    let s = Settings { public_url: Some("https://mini.test/a/travel/".into()), ..s };
    assert!(Mailer::from_settings(&s).is_ok());
}

#[test]
fn old_readers_table_gets_the_approved_column() {
    let db = rusqlite::Connection::open_in_memory().unwrap();
    db.execute_batch("CREATE TABLE readers(id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, status TEXT NOT NULL, created INTEGER NOT NULL, last_seen INTEGER); INSERT INTO readers(email, name, status, created) VALUES ('a@example.com', 'A', 'removed', 1);").unwrap();
    let dir = std::env::temp_dir().join(format!("mini-migrate-{}", std::process::id()));
    std::fs::create_dir_all(dir.join("content")).unwrap();
    let app = App::with_db(dir.clone(), dir.join("web"), dir.join("content"), dir.join("cache"), db, Settings { secret: Some("s".into()), ..Settings::default() }, Mailer::Log).unwrap();
    let n: i64 = app.db.lock().unwrap().query_row("SELECT approved FROM readers WHERE email = 'a@example.com'", [], |r| r.get(0)).unwrap();
    assert_eq!(n, 0);
    let _ = std::fs::remove_dir_all(dir);
}

// ---------- contacts (mini sync) ----------

impl T {
    async fn put_json(&self, uri: &str, v: Value) -> Resp {
        let sync = format!("Bearer {SYNC}");
        self.call("PUT", uri, &[("authorization", &sync), ("content-type", "application/json")], v.to_string()).await
    }
    async fn contacts(&self) -> Vec<Value> {
        let r = self.get("/api/sync/contacts", &[("authorization", &format!("Bearer {SYNC}"))]).await;
        assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
        r.json()["contacts"].as_array().unwrap().clone()
    }
    async fn contact(&self, email: &str) -> Value {
        self.contacts().await.into_iter().find(|c| c["email"] == email).unwrap_or(Value::Null)
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn contacts_list_readers_requests_and_invites() {
    let t = setup().await;
    assert_eq!(t.get("/api/sync/contacts", &[]).await.status, 401);
    assert_eq!(t.get("/api/sync/contacts", &[("authorization", &format!("Bearer {GPS}"))]).await.status, 401);
    let before = crate::util::now_secs();
    t.sign_in("Anna", "anna@example.ch").await;
    // an access request (not invited) and an address only in guests.json
    t.post("/api/auth/start", &[], json!({"name": "Eve", "email": "eve@example.ch"})).await;
    t.write("guests.json", &json!(["anna@example.ch", {"email": "Bela@Example.ch", "name": "Béla"}]).to_string());
    let list = t.contacts().await;
    let emails: Vec<&str> = list.iter().map(|c| c["email"].as_str().unwrap()).collect();
    assert_eq!(emails, ["anna@example.ch", "bela@example.ch", "eve@example.ch"], "sorted by e-mail");
    let anna = &list[0];
    assert_eq!((anna["name"].as_str(), anna["status"].as_str(), anna["invitedBy"].as_str()), (Some("Anna"), Some("active"), Some("owner")));
    assert!(anna["firstSignIn"].as_i64().unwrap() >= before && anna["lastSignIn"] == anna["firstSignIn"]);
    let bela = &list[1];
    assert_eq!((bela["name"].as_str(), bela["from"].as_str(), bela["firstSignIn"].is_null()), (Some("Béla"), Some("guests.json"), true));
    let eve = &list[2];
    assert_eq!((eve["status"].as_str(), eve["invitedBy"].as_str(), eve["firstSignIn"].is_null()), (Some("pending"), Some("self"), true));
    // approving a request makes it the owner's invitation
    t.post("/api/readers/approve", &[("authorization", &format!("Bearer {SYNC}"))], json!({"email": "eve@example.ch"})).await;
    assert_eq!(t.contact("eve@example.ch").await["invitedBy"], "owner");
    // first sign-in stays, last sign-in moves
    let n = t.mails().len();
    t.post("/api/auth/start", &[], json!({"name": "Anna", "email": "anna@example.ch"})).await;
    let first = anna["firstSignIn"].as_i64().unwrap();
    t.app.db.lock().unwrap().execute("UPDATE readers SET first_signin = first_signin - 100, last_signin = last_signin - 100", []).unwrap();
    let m = t.mail(n).await.unwrap();
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "anna@example.ch", "code": code_of(&m)})).await.status, 200);
    let anna = t.contact("anna@example.ch").await;
    assert_eq!(anna["firstSignIn"].as_i64().unwrap(), first - 100);
    assert!(anna["lastSignIn"].as_i64().unwrap() >= first);
}

#[tokio::test(flavor = "multi_thread")]
async fn contacts_put_adds_renames_and_blocks_newest_wins() {
    let t = setup().await;
    let now = crate::util::now_secs();
    assert_eq!(t.call("PUT", "/api/sync/contacts", &[("content-type", "application/json")], "{\"changes\":[]}").await.status, 401);
    // add an invited person: they may sign in now, without guests.json
    let r = t.put_json("/api/sync/contacts", json!({"changes": [{"email": "Carla@example.ch", "name": "Carla", "updated": now - 50}, {"email": "not an address"}, {"email": "x@example.ch", "status": "boss"}]})).await;
    assert_eq!(r.status, 200);
    let res = r.json()["results"].clone();
    assert_eq!(res[0], json!({"email": "carla@example.ch", "applied": true}));
    assert!(res[1]["error"].is_string() && res[2]["error"].is_string());
    let carla = t.contact("carla@example.ch").await;
    assert_eq!((carla["status"].as_str(), carla["invitedBy"].as_str(), carla["updated"].as_i64()), (Some("active"), Some("owner"), Some(now - 50)));
    // an unchanged sign-in is no change; typing another name is one
    t.post("/api/auth/start", &[], json!({"name": "Carla R.", "email": "carla@example.ch"})).await;
    let m = t.mail(0).await.expect("an added contact is invited");
    let tok = t.post("/api/auth/verify", &[], json!({"email": "carla@example.ch", "code": code_of(&m)})).await.json()["token"].as_str().unwrap().to_string();
    // the sign-in happened after the laptop's change: an older rename from the laptop loses
    let r = t.put_json("/api/sync/contacts", json!({"changes": [{"email": "carla@example.ch", "name": "Carla Old", "updated": now - 10}]})).await.json();
    assert_eq!(r["results"][0], json!({"email": "carla@example.ch", "applied": false, "reason": "changed on the server since"}));
    assert_eq!(t.contact("carla@example.ch").await["name"], "Carla R.");
    // a newer rename wins; a time in the future counts as now
    t.app.db.lock().unwrap().execute("UPDATE readers SET updated = updated - 100", []).unwrap();
    let r = t.put_json("/api/sync/contacts", json!({"changes": [{"email": "carla@example.ch", "name": "Carla M.", "updated": now + 99999}]})).await.json();
    assert_eq!(r["results"][0]["applied"], true);
    let c = t.contact("carla@example.ch").await;
    assert_eq!(c["name"], "Carla M.");
    assert!(c["updated"].as_i64().unwrap() <= crate::util::now_secs());
    // block: the session ends, no new mail
    t.app.db.lock().unwrap().execute("UPDATE readers SET updated = updated - 100", []).unwrap();
    let r = t.put_json("/api/sync/contacts", json!({"changes": [{"email": "carla@example.ch", "status": "removed"}]})).await.json();
    assert_eq!(r["results"][0]["applied"], true);
    assert_eq!(t.get("/api/me", &[("cookie", &cookie(&tok))]).await.json()["signedIn"], false);
    assert_eq!(t.contact("carla@example.ch").await["status"], "removed");
    let n = t.mails().len();
    t.post("/api/auth/start", &[], json!({"name": "Carla", "email": "carla@example.ch"})).await;
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    assert_eq!(t.mails().len(), n, "blocked");
    // let in again
    t.app.db.lock().unwrap().execute("UPDATE readers SET updated = updated - 100", []).unwrap();
    t.put_json("/api/sync/contacts", json!({"changes": [{"email": "carla@example.ch", "status": "active"}]})).await;
    t.post("/api/auth/start", &[], json!({"name": "Carla", "email": "carla@example.ch"})).await;
    assert!(t.mail(n).await.is_some(), "active again");
    // a block holds even when the reader changed something after it was made (a sign-in under a new name)
    let n = t.mails().len();
    t.post("/api/auth/start", &[], json!({"name": "Carla Z.", "email": "carla@example.ch"})).await;
    let m = t.mail(n).await.unwrap();
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "carla@example.ch", "code": code_of(&m)})).await.status, 200);
    let r = t.put_json("/api/sync/contacts", json!({"changes": [{"email": "carla@example.ch", "name": "Old name", "status": "removed", "updated": now - 1000}]})).await.json();
    assert_eq!(r["results"][0]["applied"], true);
    let c = t.contact("carla@example.ch").await;
    assert_eq!((c["status"].as_str(), c["name"].as_str()), (Some("removed"), Some("Carla Z.")), "blocked; the older rename is dropped");
    // too many changes in one call
    let many: Vec<Value> = (0..1001).map(|i| json!({"email": format!("p{i}@example.ch")})).collect();
    assert_eq!(t.put_json("/api/sync/contacts", json!({"changes": many})).await.status, 413);
}

#[tokio::test(flavor = "multi_thread")]
async fn private_folder_is_never_served() {
    let t = setup().await;
    t.write("private/contacts.json", r#"{"contacts": [{"email": "anna@example.ch"}]}"#);
    std::fs::create_dir_all(t.app.web.clone()).unwrap();
    std::fs::write(t.app.web.join("index.html"), "<html></html>").unwrap();
    let sync = format!("Bearer {SYNC}");
    let tok = t.sign_in("Anna", "anna@example.ch").await;
    let c = cookie(&tok);
    for (uri, h) in [
        ("/private/contacts.json", vec![]),
        ("/private/contacts.json", vec![("cookie", c.as_str())]),
        ("/content/private/contacts.json", vec![]),
        ("/media/private/x/contacts.json", vec![("cookie", c.as_str())]),
        ("/media/..%2Fprivate/x/contacts.json", vec![("cookie", c.as_str())]),
        ("/api/trips/..%2Fprivate%2Fcontacts", vec![("cookie", c.as_str())]),
    ] {
        let r = t.get(uri, &h).await;
        assert!(!String::from_utf8_lossy(&r.body).contains("anna@example.ch"), "{uri} leaked it");
        assert_ne!(r.status, StatusCode::OK, "{uri}");
    }
    // the sync token cannot read, write or list it either
    assert_eq!(t.get("/api/sync/file/private/contacts.json", &[("authorization", &sync)]).await.status, StatusCode::FORBIDDEN);
    assert_eq!(t.call("PUT", "/api/sync/file/private/contacts.json", &[("authorization", &sync)], "{}").await.status, StatusCode::FORBIDDEN);
    assert_eq!(t.call("DELETE", "/api/sync/file/private/contacts.json", &[("authorization", &sync)], Body::empty()).await.status, StatusCode::FORBIDDEN);
    let m = t.get("/api/sync/manifest", &[("authorization", &sync)]).await;
    assert!(!String::from_utf8_lossy(&m.body).contains("private/"));
}

#[test]
fn older_reader_tables_get_the_contact_columns() {
    let db = rusqlite::Connection::open_in_memory().unwrap();
    db.execute_batch(
        "CREATE TABLE readers(id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, status TEXT NOT NULL, created INTEGER NOT NULL, last_seen INTEGER);
         INSERT INTO readers(email, name, status, created, last_seen) VALUES ('anna@example.ch', 'Anna', 'active', 100, 200), ('eve@example.ch', 'Eve', 'pending', 150, NULL);",
    )
    .unwrap();
    crate::auth::migrate(&db).unwrap();
    crate::auth::migrate(&db).unwrap(); // twice is fine
    let l = crate::contacts::list(&db, &[]).unwrap();
    assert_eq!((l[0]["firstSignIn"].as_i64(), l[0]["lastSignIn"].as_i64(), l[0]["updated"].as_i64(), l[0]["invitedBy"].as_str()), (Some(100), Some(200), Some(100), Some("self")));
    assert!(l[1]["firstSignIn"].is_null());
}

// ---------- weekly teaser mail ----------

const DAY2: &str = "2026-11-02-tag-2-am-see";

fn tiny_png() -> String {
    use base64::Engine;
    let img = image::RgbImage::from_pixel(4, 2, image::Rgb([200, 210, 220]));
    let mut out = std::io::Cursor::new(vec![]);
    image::DynamicImage::ImageRgb8(img).write_to(&mut out, image::ImageFormat::Png).unwrap();
    base64::engine::general_purpose::STANDARD.encode(out.into_inner())
}

fn teaser(week: &str) -> Value {
    json!({
        "week": week,
        "mail": {"trip": TRIP, "day": DAY2, "photo": format!("media/{TRIP}/tag-2-am-see/p0.jpg"), "from": "2026-11-01", "to": "2026-11-03"},
        "texts": {
            "de": "subject: Woche 1: Am See\nheader: Woche 1 · 1.–3. Nov.\nbutton: Am See\ncaption: Der See\nstats: 3 Tage · 6 Fotos\nsignature: Test und Test\n---\nZwei Sätze vom See.",
            "en": "subject: Week 1: By the lake\nheader: Week 1 · 1–3 Nov\nbutton: By the lake\ncaption: The lake\nstats: 3 days · 6 photos\nsignature: Test and Test\n---\nTwo sentences from the lake."
        },
        "map": tiny_png(),
    })
}

impl T {
    async fn wait_job(&self) -> Value {
        let sync = format!("Bearer {SYNC}");
        for _ in 0..200 {
            let s = self.get("/api/mail/status", &[("authorization", &sync)]).await.json();
            if s["job"]["running"] == json!(false) {
                return s;
            }
            tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        }
        panic!("send did not finish");
    }
    /// The readers for the teaser tests: Anna (signed in, German), Béla (English), Eve (no teasers).
    async fn readers_for_teaser(&self) -> String {
        let tok = self.sign_in("Anna", "anna@example.ch").await;
        let sync = format!("Bearer {SYNC}");
        let r = self
            .call("PUT", "/api/sync/contacts", &[("authorization", &sync), ("content-type", "application/json")],
                json!({"changes": [
                    {"email": "bela@example.ch", "name": "Béla", "lang": "en"},
                    {"email": "eve@example.ch", "name": "Eve", "mail": "off"}
                ]}).to_string())
            .await;
        assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
        // Anna picks German on the site
        assert_eq!(self.post("/api/me/prefs", &[("cookie", &cookie(&tok))], json!({"lang": "de"})).await.status, 200);
        tok
    }
}

fn teaser_mails(t: &T) -> Vec<Mail> {
    t.mails().into_iter().filter(|m| m.html.is_some()).collect()
}

fn key_of(m: &Mail) -> String {
    let i = m.body.find("mail/open?k=").unwrap() + 12;
    m.body[i..].split(|c: char| c.is_whitespace() || c == '&').next().unwrap().to_string()
}

fn unsub_of(m: &Mail) -> String {
    let h = &m.headers.iter().find(|(k, _)| k == "List-Unsubscribe").unwrap().1;
    let i = h.find("?u=").unwrap() + 3;
    h[i..].trim_end_matches('>').to_string()
}

#[tokio::test(flavor = "multi_thread")]
async fn teaser_goes_to_each_reader_once_in_their_language() {
    let t = setup_with(|s| s.mail_gap_ms = 0).await;
    t.readers_for_teaser().await;
    let sync = format!("Bearer {SYNC}");
    let r = t.post("/api/mail/send", &[("authorization", &sync)], teaser("2026-W45")).await;
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    assert_eq!(r.json()["total"], 2, "Eve said no to teasers: {}", r.json());
    assert_eq!(r.json()["languages"], json!({"de": 1, "en": 1}));
    let s = t.wait_job().await;
    assert_eq!(s["job"]["done"], 2);
    assert_eq!(s["log"].as_array().unwrap().iter().filter(|l| l["status"] == "sent").count(), 2);

    let ms = teaser_mails(&t);
    assert_eq!(ms.len(), 2);
    let anna = ms.iter().find(|m| m.to == "anna@example.ch").unwrap();
    let bela = ms.iter().find(|m| m.to == "bela@example.ch").unwrap();
    assert_eq!(anna.subject, "Woche 1: Am See");
    assert_eq!(bela.subject, "Week 1: By the lake");
    assert!(anna.html.as_ref().unwrap().contains("Hoi Anna,"));
    assert!(bela.html.as_ref().unwrap().contains("Hi Béla,") && bela.body.contains("Two sentences from the lake."));
    assert!(anna.headers.iter().any(|(k, v)| k == "List-Unsubscribe-Post" && v == "List-Unsubscribe=One-Click"));
    assert!(anna.headers.iter().any(|(k, v)| k == "List-Unsubscribe" && v.starts_with("<https://mini.test/a/travel/api/mail/unsubscribe?u=")));
    assert_ne!(key_of(anna), key_of(bela), "every person has an own key");

    // the photo and the map have public addresses that cannot be guessed; no other image (no tracking pixel)
    let html = anna.html.as_ref().unwrap();
    let imgs: Vec<&str> = html.match_indices("src=\"").map(|(i, _)| html[i + 5..].split('"').next().unwrap()).collect();
    assert_eq!(imgs.len(), 2);
    for u in &imgs {
        let path = u.strip_prefix("https://mini.test/a/travel").unwrap();
        let g = t.get(path, &[]).await;
        assert_eq!(g.status, 200, "{path}");
        assert!(g.h(header::CACHE_CONTROL).contains("public"));
    }
    assert_eq!(t.get("/api/mail/img/0000000000000000000000000000000000000000.jpg", &[]).await.status, 404);

    // sending the same draft again sends nobody twice
    let r = t.post("/api/mail/send", &[("authorization", &sync)], teaser("2026-W45")).await;
    assert_eq!((r.json()["total"].clone(), r.json()["alreadySent"].clone()), (json!(0), json!(2)));
    assert_eq!(teaser_mails(&t).len(), 2);
    // only the owner sends
    assert_eq!(t.post("/api/mail/send", &[], teaser("2026-W45")).await.status, 401);
    assert_eq!(t.get("/api/mail/status", &[]).await.status, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn teaser_refuses_private_photos_and_unpublished_days() {
    let t = setup_with(|s| s.mail_gap_ms = 0).await;
    let sync = format!("Bearer {SYNC}");
    let mut b = teaser("2026-W45");
    b["mail"]["photo"] = json!(format!("media/{TRIP}/tag-2-am-see/not-in-any-entry.jpg"));
    assert_eq!(t.post("/api/mail/send", &[("authorization", &sync)], b).await.status, 400);
    let mut b = teaser("2026-W45");
    b["mail"]["day"] = json!("2026-12-24-not-a-day");
    assert_eq!(t.post("/api/mail/send", &[("authorization", &sync)], b).await.status, 400);
    let mut b = teaser("../W45");
    b["week"] = json!("../W45");
    assert_eq!(t.post("/api/mail/send", &[("authorization", &sync)], b).await.status, 400);
}

#[tokio::test(flavor = "multi_thread")]
async fn teaser_link_signs_in_once_and_opens_the_day() {
    let t = setup_with(|s| s.mail_gap_ms = 0).await;
    t.readers_for_teaser().await;
    let sync = format!("Bearer {SYNC}");
    t.post("/api/mail/send", &[("authorization", &sync)], teaser("2026-W45")).await;
    t.wait_job().await;
    let ms = teaser_mails(&t);
    let bela = ms.iter().find(|m| m.to == "bela@example.ch").unwrap();
    let k = key_of(bela);

    // the button's page: opens exactly that day and takes the key out of the address
    let p = t.get(&format!("/mail/open?k={k}"), &[]).await;
    assert_eq!(p.status, 200);
    let page = String::from_utf8_lossy(&p.body).to_string();
    assert!(page.contains(&format!("https://mini.test/a/travel/?trip={TRIP}&day={DAY2}")), "{page}");
    assert!(page.contains("history.replaceState") && page.contains("no-referrer"));
    assert!(String::from_utf8_lossy(&t.get(&format!("/mail/open?k={k}&to=week"), &[]).await.body).contains("&from=2026-11-01"));

    // Béla never signed in: the key does it (a guest-only day is then readable)
    let r = t.post("/api/auth/mail-key", &[], json!({"key": k})).await;
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    assert!(r.h(header::SET_COOKIE).contains("Max-Age=31536000"), "365 days like a normal sign-in");
    let tok = r.json()["token"].as_str().unwrap().to_string();
    assert_eq!(r.json()["email"], "bela@example.ch");
    let g = t.get(&format!("/api/trips/{TRIP}.json"), &[("cookie", &cookie(&tok))]).await;
    assert_eq!(g.json()["entries"].as_array().unwrap().len(), 3);

    // a forwarded mail does not sign in a second person: the key works once
    assert_eq!(t.post("/api/auth/mail-key", &[], json!({"key": k})).await.status, 401);
    assert_eq!(t.post("/api/auth/mail-key", &[], json!({"key": "nope"})).await.status, 401);

    // a reader the owner blocks after the mail went out cannot use their key
    let anna = ms.iter().find(|m| m.to == "anna@example.ch").unwrap();
    assert_eq!(t.call("DELETE", "/api/readers/anna@example.ch", &[("authorization", &sync)], Body::empty()).await.status, 200);
    assert_eq!(t.post("/api/auth/mail-key", &[], json!({"key": key_of(anna)})).await.status, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn teaser_unsubscribe_one_click_and_settings_page() {
    let t = setup_with(|s| s.mail_gap_ms = 0).await;
    t.readers_for_teaser().await;
    let sync = format!("Bearer {SYNC}");
    t.post("/api/mail/send", &[("authorization", &sync)], teaser("2026-W45")).await;
    t.wait_job().await;
    let ms = teaser_mails(&t);
    let anna = ms.iter().find(|m| m.to == "anna@example.ch").unwrap();
    let u = unsub_of(anna);
    assert!(anna.body.contains(&format!("mail/prefs?u={u}")), "the footer link is the same person's");

    // the footer link's page shows the setting; opening it changes nothing
    let p = t.get(&format!("/mail/prefs?u={u}"), &[]).await;
    assert_eq!(p.status, 200);
    assert!(String::from_utf8_lossy(&p.body).contains("Keine Teaser mehr"));
    // RFC 8058 one click
    let r = t.call("POST", &format!("/api/mail/unsubscribe?u={u}"), &[("content-type", "application/x-www-form-urlencoded")], "List-Unsubscribe=One-Click").await;
    assert_eq!(r.status, 200);
    assert_eq!(t.call("POST", "/api/mail/unsubscribe?u=wrong", &[], Body::empty()).await.status, 404);
    let c = t.get("/api/sync/contacts", &[("authorization", &sync)]).await.json();
    let a = c["contacts"].as_array().unwrap().iter().find(|p| p["email"] == "anna@example.ch").unwrap().clone();
    assert_eq!(a["mail"], "off");
    assert!(a["updated"].as_i64().unwrap() > 0, "counts as a change for mini sync");

    // the next week's teaser leaves her out
    let r = t.post("/api/mail/send", &[("authorization", &sync)], teaser("2026-W46")).await;
    assert_eq!(r.json()["total"], 1);
    t.wait_job().await;
    assert!(!teaser_mails(&t).iter().skip(2).any(|m| m.to == "anna@example.ch"));

    // the settings page: teasers back on, language changed
    assert_eq!(t.post("/api/mail/prefs", &[], json!({"u": u, "mail": "weekly", "lang": "hu"})).await.json(), json!({"mail": "weekly", "lang": "hu"}));
    assert_eq!(t.post("/api/mail/prefs", &[], json!({"u": u, "mail": "daily"})).await.status, 400);
    assert_eq!(t.post("/api/mail/prefs", &[], json!({"u": "test", "mail": "off"})).await.status, 404);
    // a settings change never lets anyone in: Dora (invited, never signed in) unsubscribes, then the owner
    // takes her off the invite list; she can no longer sign in
    t.write("guests.json", &json!(["anna@example.ch", "dora@example.ch"]).to_string());
    let r = t.post("/api/mail/send", &[("authorization", &sync)], teaser("2026-W48")).await;
    assert_eq!(r.json()["total"], 3, "{}", r.json());
    t.wait_job().await;
    let dora = teaser_mails(&t).into_iter().find(|m| m.to == "dora@example.ch").unwrap();
    assert_eq!(t.call("POST", &format!("/api/mail/unsubscribe?u={}", unsub_of(&dora)), &[], Body::empty()).await.status, 200);
    t.write("guests.json", &json!(["anna@example.ch"]).to_string());
    let n = t.mails().len();
    t.post("/api/auth/start", &[], json!({"name": "Dora", "email": "dora@example.ch"})).await;
    tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    assert_eq!(t.mails().len(), n, "no code for an address that is no longer invited");
    // the draft has no Hungarian: she gets English
    let r = t.post("/api/mail/send", &[("authorization", &sync)], teaser("2026-W47")).await;
    assert_eq!(r.json()["languages"], json!({"en": 2}));
}

#[tokio::test(flavor = "multi_thread")]
async fn teaser_test_mail_sends_every_language_to_the_owner_only() {
    let t = setup_with(|s| s.mail_gap_ms = 0).await;
    t.readers_for_teaser().await;
    let sync = format!("Bearer {SYNC}");
    let mut b = teaser("2026-W45");
    b["test"] = json!(true);
    b["to"] = json!(["owner@example.ch"]);
    let r = t.post("/api/mail/send", &[("authorization", &sync)], b.clone()).await;
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    assert_eq!(r.json()["total"], 2);
    t.wait_job().await;
    let ms = teaser_mails(&t);
    assert_eq!(ms.len(), 2);
    assert!(ms.iter().all(|m| m.to == "owner@example.ch" && m.subject.starts_with("[Test ") && m.headers.is_empty()));
    assert!(ms[0].body.contains(&format!("?trip={TRIP}&day={DAY2}")), "a test link opens the day but signs nobody in");
    // a test is not a send: the readers still get it afterwards
    let s = t.get("/api/mail/status?week=2026-W45", &[("authorization", &sync)]).await.json();
    assert_eq!(s["log"], json!([]));
    b["to"] = json!([]);
    assert_eq!(t.post("/api/mail/send", &[("authorization", &sync)], b).await.status, 400);
}

#[tokio::test(flavor = "multi_thread")]
async fn sign_in_keeps_the_readers_language() {
    let t = setup().await;
    t.write("guests.json", &json!(["cleo@example.ch"]).to_string());
    t.post("/api/auth/start", &[], json!({"name": "Cleo", "email": "cleo@example.ch", "lang": "hu"})).await;
    let m = t.mail(0).await.unwrap();
    assert_eq!(t.post("/api/auth/verify", &[], json!({"email": "cleo@example.ch", "code": m.subject.rsplit(' ').next().unwrap()})).await.status, 200);
    let c = t.get("/api/sync/contacts", &[("authorization", &format!("Bearer {SYNC}"))]).await.json();
    let p = c["contacts"].as_array().unwrap().iter().find(|p| p["email"] == "cleo@example.ch").unwrap().clone();
    assert_eq!((p["lang"].as_str(), p["mail"].as_str()), (Some("hu"), Some("weekly")));
    // the reader changes it on the site
    let tok = t.sign_in("Cleo", "cleo@example.ch").await;
    let r = t.post("/api/me/prefs", &[("cookie", &cookie(&tok))], json!({"lang": "en"})).await;
    assert_eq!(r.status, 200);
    assert_eq!(t.post("/api/me/prefs", &[], json!({"lang": "en"})).await.status, 401);
}

#[tokio::test(flavor = "multi_thread")]
async fn teaser_in_log_mode_writes_eml_files() {
    static N: AtomicUsize = AtomicUsize::new(0);
    let dir = std::env::temp_dir().join(format!("mini-teaser-log-{}-{}", std::process::id(), N.fetch_add(1, Ordering::SeqCst)));
    let _ = std::fs::remove_dir_all(&dir);
    copy_dir(&Path::new(env!("CARGO_MANIFEST_DIR")).join("../example/content"), &dir.join("content"));
    std::fs::write(dir.join("content/guests.json"), json!([{"email": "dora@example.ch", "name": "Dora"}]).to_string()).unwrap();
    let s = Settings { sync_token: Some(SYNC.into()), secret: Some("test-secret".into()), mail_gap_ms: 0, ..Settings::default() };
    let db = rusqlite::Connection::open_in_memory().unwrap();
    let app = Arc::new(App::with_db(dir.clone(), dir.join("web"), dir.join("content"), dir.join("cache"), db, s, Mailer::Log).unwrap());
    let t = T { r: router(app.clone()), app, dir: dir.clone() };
    let sync = format!("Bearer {SYNC}");
    let r = t.post("/api/mail/send", &[("authorization", &sync), ("host", "127.0.0.1:8780")], teaser("2026-W45")).await;
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    assert_eq!(r.json()["logMode"], true);
    let s = t.wait_job().await;
    assert_eq!(s["job"]["done"], 1, "{s}");
    let out: Vec<PathBuf> = std::fs::read_dir(dir.join("outbox/2026-W45")).unwrap().flatten().map(|e| e.path()).collect();
    assert_eq!(out.len(), 1);
    let eml = String::from_utf8(std::fs::read(&out[0]).unwrap()).unwrap();
    assert!(out[0].file_name().unwrap().to_string_lossy().contains("-en-dora"), "no language known: English");
    assert!(eml.contains("To: dora@example.ch") && eml.contains("List-Unsubscribe-Post: List-Unsubscribe=One-Click"));
    assert!(eml.contains("multipart/alternative") && eml.contains("text/plain") && eml.contains("text/html"));
    assert!(eml.contains("http://127.0.0.1:8780/mail/open?k="), "log mode: links point at the local server");
}
