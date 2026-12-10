//! Scale to zero (ORCH-2644): the model leaves memory when idle and loads again on the next call.
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use axum::http::StatusCode;
use orch_transcription::config::{idle_unload, IDLE_MINUTES};
use orch_transcription::engine::{Engine, FakeEngine, OnDemand};
use orch_transcription::opf1;
use serde_json::Value;

mod common;
use common::{fixture, harness, H};

/// An on-demand engine around the fake one that counts its loads; `fail` makes the next loads fail.
fn on_demand(loads: Arc<AtomicUsize>, fail: Arc<AtomicUsize>) -> Arc<OnDemand> {
    Arc::new(OnDemand::new(
        "model.bin".into(),
        |c| matches!(c, "en" | "de"),
        Box::new(move || {
            if fail.load(Ordering::SeqCst) > 0 {
                fail.fetch_sub(1, Ordering::SeqCst);
                return Err("cannot load the model".into());
            }
            loads.fetch_add(1, Ordering::SeqCst);
            Ok(Arc::new(FakeEngine::default()) as Arc<dyn Engine>)
        }),
    ))
}

async fn health(h: &H) -> Value {
    let (s, b) = h.call("GET", "/v1/health", None, &[], vec![]).await;
    assert_eq!(s, StatusCode::OK);
    serde_json::from_slice(&b).unwrap()
}

async fn short_call(h: &H) -> (StatusCode, Value) {
    h.post(
        "/v1/transcribe?language=de",
        "audio/wav",
        fixture("jfk.wav"),
    )
    .await
}

#[tokio::test]
async fn unloads_when_idle_and_loads_again_on_the_next_call() {
    let loads = Arc::new(AtomicUsize::new(0));
    let e = on_demand(loads.clone(), Arc::new(AtomicUsize::new(0)));
    let h = harness(e.clone());

    // health and the language check never load the model
    let v = health(&h).await;
    assert_eq!(v["model_loaded"], false);
    assert_eq!(v["ok"], true);
    let (s, _) = h
        .post(
            "/v1/transcribe?language=xx",
            "audio/wav",
            fixture("jfk.wav"),
        )
        .await;
    assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY);
    assert_eq!(loads.load(Ordering::SeqCst), 0);

    // the first call loads it, the second reuses it
    let (s, v) = short_call(&h).await;
    assert_eq!(s, StatusCode::OK, "{v}");
    assert_eq!(v["text"], "hello world");
    short_call(&h).await;
    assert_eq!(loads.load(Ordering::SeqCst), 1);
    assert_eq!(health(&h).await["model_loaded"], true);

    // used just now: not idle yet
    assert!(!h.app.unload_if_idle(Duration::from_secs(300)));
    assert!(e.loaded());

    // idle: dropped; health says so without loading it
    assert!(h.app.unload_if_idle(Duration::ZERO));
    assert!(!e.loaded());
    assert_eq!(health(&h).await["model_loaded"], false);
    assert!(
        !h.app.unload_if_idle(Duration::ZERO),
        "nothing left to drop"
    );

    // the next call loads it again and answers as before
    let (s, v) = short_call(&h).await;
    assert_eq!(s, StatusCode::OK, "{v}");
    assert_eq!(v["text"], "hello world");
    assert_eq!(loads.load(Ordering::SeqCst), 2);
}

#[tokio::test]
async fn running_or_waiting_work_keeps_the_model() {
    let loads = Arc::new(AtomicUsize::new(0));
    let e = on_demand(loads.clone(), Arc::new(AtomicUsize::new(0)));
    let h = harness(e.clone());
    short_call(&h).await;
    assert!(e.loaded());

    // a transcription holds the run slot: never dropped under it
    let slot = h.app.run.clone().try_acquire_owned().unwrap();
    assert!(!h.app.unload_if_idle(Duration::ZERO));
    assert!(e.loaded());
    drop(slot);

    // a waiting job (no worker runs in tests) keeps it
    let key = [9u8; 32];
    let blob = opf1::seal(&key, "rec", "audio/wav", &fixture("jfk.wav"));
    let k = base64::Engine::encode(&base64::engine::general_purpose::URL_SAFE_NO_PAD, key);
    let (s, b) = h
        .call(
            "POST",
            "/v1/jobs",
            Some(&h.token.clone()),
            &[
                ("content-type", "application/octet-stream"),
                ("x-orch-job-key", &k),
            ],
            blob,
        )
        .await;
    assert_eq!(s, StatusCode::ACCEPTED, "{}", String::from_utf8_lossy(&b));
    assert!(h.app.jobs.has_work());
    assert!(!h.app.unload_if_idle(Duration::ZERO));
    assert!(e.loaded());

    // the job ends (deleted here): idle again, dropped
    let id = serde_json::from_slice::<Value>(&b).unwrap()["id"]
        .as_str()
        .unwrap()
        .to_string();
    let (s, _) = h
        .call(
            "DELETE",
            &format!("/v1/jobs/{id}"),
            Some(&h.token.clone()),
            &[],
            vec![],
        )
        .await;
    assert_eq!(s, StatusCode::NO_CONTENT);
    assert!(h.app.unload_if_idle(Duration::ZERO));
    assert_eq!(loads.load(Ordering::SeqCst), 1);
}

#[tokio::test]
async fn a_failed_load_is_an_error_and_the_next_call_tries_again() {
    let loads = Arc::new(AtomicUsize::new(0));
    let fail = Arc::new(AtomicUsize::new(1));
    let h = harness(on_demand(loads.clone(), fail));
    let (s, v) = short_call(&h).await;
    assert_eq!(s, StatusCode::INTERNAL_SERVER_ERROR, "{v}");
    assert_eq!(v["error"], "transcription_failed");
    let (s, v) = short_call(&h).await;
    assert_eq!(s, StatusCode::OK, "{v}");
    assert_eq!(loads.load(Ordering::SeqCst), 1);
}

#[tokio::test]
async fn the_unloader_drops_the_model_after_the_idle_time() {
    let loads = Arc::new(AtomicUsize::new(0));
    let e = on_demand(loads.clone(), Arc::new(AtomicUsize::new(0)));
    e.engine().unwrap();
    let h = harness(e.clone());
    // idle 0 = due at the first tick, which comes at once
    let task = tokio::spawn(orch_transcription::jobs::unloader(
        h.app.clone(),
        Duration::ZERO,
    ));
    for _ in 0..50 {
        if !e.loaded() {
            break;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    task.abort();
    assert!(!e.loaded());
}

#[test]
fn idle_minutes_setting() {
    assert_eq!(
        idle_unload(None),
        Some(Duration::from_secs(IDLE_MINUTES * 60))
    );
    assert_eq!(IDLE_MINUTES, 5);
    assert_eq!(idle_unload(Some("0".into())), None);
    assert_eq!(
        idle_unload(Some("12".into())),
        Some(Duration::from_secs(720))
    );
    // a huge number keeps the model (no overflow to a short time)
    assert!(idle_unload(Some(u64::MAX.to_string())).unwrap() > Duration::from_secs(365 * 86_400));
}

/// Health asks `loaded()` while a slow load holds the engine: it answers at once (false), never waits.
#[test]
fn loaded_answers_at_once_while_a_load_runs() {
    let (started_tx, started_rx) = std::sync::mpsc::channel();
    let (release_tx, release_rx) = std::sync::mpsc::channel::<()>();
    let release_rx = std::sync::Mutex::new(release_rx);
    let e = Arc::new(OnDemand::new(
        "model.bin".into(),
        |_| true,
        Box::new(move || {
            started_tx.send(()).unwrap();
            release_rx.lock().unwrap().recv().unwrap();
            Ok(Arc::new(FakeEngine::default()) as Arc<dyn Engine>)
        }),
    ));
    let loader = {
        let e = e.clone();
        std::thread::spawn(move || e.engine().map(|_| ()))
    };
    started_rx.recv().unwrap();
    let t = std::time::Instant::now();
    assert!(!e.loaded());
    assert!(t.elapsed() < Duration::from_secs(1));
    release_tx.send(()).unwrap();
    loader.join().unwrap().unwrap();
    assert!(e.loaded());
    assert!(e.unload_if_idle(Duration::ZERO));
    assert!(!e.loaded());
}

/// A load slower than the idle time (a cold start from a slow disk) must not count as idle:
/// right after it the model stays (Management saw it dropped at once after a 5-minute start-up load).
#[test]
fn a_slow_load_is_not_idle_time() {
    let idle = Duration::from_millis(200);
    let e = OnDemand::new(
        "model.bin".into(),
        |_| true,
        Box::new(move || {
            std::thread::sleep(Duration::from_millis(400));
            Ok(Arc::new(FakeEngine::default()) as Arc<dyn Engine>)
        }),
    );
    e.engine().unwrap();
    assert!(!e.unload_if_idle(idle), "dropped right after a slow load");
    assert!(e.loaded());
    std::thread::sleep(Duration::from_millis(250));
    assert!(e.unload_if_idle(idle));
}

#[test]
fn a_plain_engine_never_unloads() {
    let f = FakeEngine::default();
    assert!(f.loaded());
    assert!(!f.unload_if_idle(Duration::ZERO));
}

#[test]
fn a_panic_while_loading_does_not_block_the_model_until_a_restart() {
    // ORCH-3816 E: before, the panic poisoned the model's lock and every later call failed until a restart
    let panics = Arc::new(AtomicUsize::new(1));
    let p = panics.clone();
    let e = OnDemand::new(
        "model.bin".into(),
        |c| c == "en",
        Box::new(move || {
            if p.load(Ordering::SeqCst) > 0 {
                p.fetch_sub(1, Ordering::SeqCst);
                panic!("the model file broke mid-load");
            }
            Ok(Arc::new(FakeEngine::default()) as Arc<dyn Engine>)
        }),
    );
    let first = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| e.engine()));
    assert!(first.is_err(), "the first load panicked");
    assert!(!e.loaded());
    let t = e
        .transcribe(&[0.1; 16_000], Some("en"))
        .expect("the next call loads the model and works");
    assert_eq!(t.text, "hello world");
    assert!(e.loaded());
    assert!(e.unload_if_idle(Duration::ZERO));
}
