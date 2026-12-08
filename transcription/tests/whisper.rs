//! The real engine with a small multilingual model. Runs when ORCH_TRANSCRIPTION_TEST_MODEL and
//! ORCH_TRANSCRIPTION_TEST_VAD point at the files (CI downloads ggml-tiny.bin and the Silero model);
//! skipped with a note otherwise.
#![cfg(feature = "whisper")]

use std::path::PathBuf;
use std::sync::{Arc, OnceLock};

use axum::http::StatusCode;
use orch_transcription::engine::{Engine, WhisperEngine};
use serde_json::Value;

mod common;
use common::fixture;

fn engine() -> Option<Arc<dyn Engine>> {
    static E: OnceLock<Option<Arc<dyn Engine>>> = OnceLock::new();
    E.get_or_init(|| {
        let m = std::env::var("ORCH_TRANSCRIPTION_TEST_MODEL").ok()?;
        let v = std::env::var("ORCH_TRANSCRIPTION_TEST_VAD").ok()?;
        let e =
            WhisperEngine::load(&PathBuf::from(m), Some(PathBuf::from(v)), 4).expect("model loads");
        Some(Arc::new(e) as Arc<dyn Engine>)
    })
    .clone()
}

macro_rules! need_model {
    () => {
        match engine() {
            Some(e) => e,
            None => {
                eprintln!(
                    "skipped: set ORCH_TRANSCRIPTION_TEST_MODEL and ORCH_TRANSCRIPTION_TEST_VAD"
                );
                return;
            }
        }
    };
}

async fn post(e: Arc<dyn Engine>, uri: &str, ct: &str, body: Vec<u8>) -> (StatusCode, Value) {
    common::harness(e).post(uri, ct, body).await
}

fn words(v: &Value) -> String {
    v["text"]
        .as_str()
        .unwrap()
        .to_lowercase()
        .chars()
        .filter(|c| c.is_alphanumeric() || c.is_whitespace())
        .collect()
}

#[tokio::test]
async fn speech_becomes_text_and_the_language_is_detected() {
    let e = need_model!();
    for (f, ct) in [
        ("jfk.wav", "audio/wav"),
        ("jfk.m4a", "audio/m4a"),
        ("jfk.webm", "audio/webm"),
    ] {
        let (s, v) = post(e.clone(), "/v1/transcribe", ct, fixture(f)).await;
        assert_eq!(s, StatusCode::OK, "{f}: {v}");
        let w = words(&v);
        assert!(
            w.contains("ask not what your country can do for you"),
            "{f}: {w}"
        );
        assert_eq!(v["language"], "en", "{f}");
    }
}

#[tokio::test]
async fn a_given_language_is_used() {
    let e = need_model!();
    let (s, v) = post(
        e,
        "/v1/transcribe?language=en",
        "audio/wav",
        fixture("jfk.wav"),
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(v["language"], "en");
    assert!(words(&v).contains("country"));
}

/// Noise and a too-short burst: voice detection finds no speech, so no made-up text.
#[tokio::test]
async fn noise_gives_no_made_up_text() {
    let e = need_model!();
    let mut seed: u32 = 1;
    let mut noise = |secs: f64, amp: f32| -> Vec<u8> {
        let n = (secs * 16_000.0) as u32;
        let mut v = Vec::new();
        v.extend_from_slice(b"RIFF");
        v.extend_from_slice(&(36 + n * 2).to_le_bytes());
        v.extend_from_slice(b"WAVEfmt ");
        v.extend_from_slice(&16u32.to_le_bytes());
        for x in [1u16, 1u16] {
            v.extend_from_slice(&x.to_le_bytes());
        }
        v.extend_from_slice(&16_000u32.to_le_bytes());
        v.extend_from_slice(&32_000u32.to_le_bytes());
        for x in [2u16, 16u16] {
            v.extend_from_slice(&x.to_le_bytes());
        }
        v.extend_from_slice(b"data");
        v.extend_from_slice(&(n * 2).to_le_bytes());
        for _ in 0..n {
            seed = seed.wrapping_mul(1_103_515_245).wrapping_add(12_345);
            let s = ((seed >> 16) as f32 / 32_768.0 - 1.0) * amp;
            v.extend_from_slice(&((s * 32_000.0) as i16).to_le_bytes());
        }
        v
    };
    for (secs, amp) in [(4.0, 0.01), (0.34, 0.2)] {
        let (s, v) = post(e.clone(), "/v1/transcribe", "audio/wav", noise(secs, amp)).await;
        assert_eq!(s, StatusCode::OK);
        assert_eq!(v["text"], "", "{secs}s noise gave {v}");
    }
}

/// An encrypted job end to end with the real model: transcript with times, only the result key opens it.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn an_encrypted_job_gives_an_encrypted_transcript_with_times() {
    use base64::Engine as _;
    use orch_transcription::opf1;
    let e = need_model!();
    let h = common::harness(e);
    let key = [5u8; 32];
    let kb = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(key);
    let blob = opf1::seal(&key, "jfk.m4a", "audio/m4a", &fixture("jfk.m4a"));
    let (s, b) = h
        .call(
            "POST",
            "/v1/jobs",
            Some(&h.token),
            &[("x-orch-job-key", &kb)],
            blob,
        )
        .await;
    assert_eq!(s, StatusCode::ACCEPTED);
    let id = serde_json::from_slice::<Value>(&b).unwrap()["id"]
        .as_str()
        .unwrap()
        .to_string();
    tokio::spawn(orch_transcription::jobs::worker(h.app.clone()));
    let mut out = vec![];
    // GitHub's 2-core machines need far longer than a laptop (one run took over 30 s): wait up to 3 minutes
    for _ in 0..1800 {
        let (s, b) = h
            .call(
                "GET",
                &format!("/v1/jobs/{id}/result"),
                Some(&h.token),
                &[],
                vec![],
            )
            .await;
        if s == StatusCode::OK {
            out = b;
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
    if out.is_empty() {
        let (_, b) = h
            .call(
                "GET",
                &format!("/v1/jobs/{id}"),
                Some(&h.token),
                &[],
                vec![],
            )
            .await;
        panic!(
            "no result after 3 minutes; job: {}",
            String::from_utf8_lossy(&b)
        );
    }
    let (_, body) =
        opf1::open(&opf1::result_key(&key), &out).expect("result opens with the result key");
    let r: Value = serde_json::from_slice(&body).unwrap();
    assert!(
        words(&r).contains("ask not what your country can do for you"),
        "{r}"
    );
    assert_eq!(r["language"], "en");
    let segs = r["segments"].as_array().unwrap();
    assert!(!segs.is_empty());
    let last = segs.last().unwrap()["end"].as_f64().unwrap();
    assert!((8.0..12.0).contains(&last), "last segment ends at {last}");
}

/// Speech samples of the JFK fixture (16 kHz mono).
fn jfk() -> Vec<f32> {
    orch_transcription::audio::decode(fixture("jfk.wav"), "wav", 600.0).expect("fixture decodes")
}

/// Quiet room noise: a slow random walk (more low than high tones, like a room or a fan), about -45 dBFS.
fn room_noise(secs: f64, seed: u32) -> Vec<f32> {
    let mut s = seed;
    let mut x = 0f32;
    (0..(secs * 16_000.0) as usize)
        .map(|_| {
            s = s.wrapping_mul(1_103_515_245).wrapping_add(12_345);
            let r = (s >> 16) as f32 / 32_768.0 - 1.0;
            x = 0.97 * x + 0.03 * r;
            x * 0.15
        })
        .collect()
}

/// ORCH-3485: 30 s pieces of a call with nobody talking gave "Untertitelung des ZDF, 2020" and the like.
#[test]
fn silence_and_quiet_room_noise_give_no_text() {
    let e = need_model!();
    let digital = vec![0f32; 30 * 16_000];
    let t = e.transcribe(&digital, None).unwrap();
    assert_eq!(t.text, "", "digital silence gave {t:?}");
    for (lang, seed) in [(None, 3), (Some("de"), 7), (Some("en"), 11)] {
        let t = e.transcribe(&room_noise(30.0, seed), lang).unwrap();
        assert_eq!(t.text, "", "room noise ({lang:?}) gave {t:?}");
        assert!(t.segments.is_empty());
    }
}

/// Voice detection really runs: speech after 20 s of room noise is found, with its true time.
#[test]
fn speech_after_a_long_silence_keeps_its_time() {
    let e = need_model!();
    let mut s = room_noise(20.0, 5);
    let speech = jfk();
    s.extend_from_slice(&speech);
    s.extend(room_noise(15.0, 9));
    let t = e.transcribe(&s, None).unwrap();
    let w: String = t
        .text
        .to_lowercase()
        .chars()
        .filter(|c| c.is_alphanumeric() || c.is_whitespace())
        .collect();
    assert!(w.contains("ask not what your country"), "{t:?}");
    let first = t.segments.first().expect("segments").start;
    assert!(
        (19.0..21.5).contains(&first),
        "speech starts at 20 s, first segment at {first}: {t:?}"
    );
    let last = t.segments.last().unwrap().end;
    let jfk_end = 20.0 + speech.len() as f64 / 16_000.0;
    assert!(last <= jfk_end + 1.0, "text on the trailing silence: {t:?}");
}
