//! The speech engine: 16 kHz mono samples in, text out. Behind a trait so tests run without a model.
//! Calls block (seconds of CPU or graphics chip work); the API runs them on the blocking pool.
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub struct Segment {
    /// Seconds from the start of the audio given to the engine.
    pub start: f64,
    pub end: f64,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Transcript {
    pub text: String,
    /// The language the engine heard or was told (`en`, `de`, ...).
    pub language: Option<String>,
    pub segments: Vec<Segment>,
}

pub trait Engine: Send + Sync {
    /// Transcribe `samples` (16 kHz mono). `language` is a Whisper code such as `de`; None = detect.
    fn transcribe(&self, samples: &[f32], language: Option<&str>) -> Result<Transcript, String>;
    /// Whether the engine knows this language code.
    fn knows_language(&self, code: &str) -> bool;
    /// A short name for the health answer (the model file name, never a path).
    fn name(&self) -> String;
    /// Whether the model is in memory now (an engine that never unloads: always).
    fn loaded(&self) -> bool {
        true
    }
    /// Drop the model when it has not been used for `idle`. True when it was dropped now.
    /// The caller makes sure no transcription runs meanwhile (it holds the run slot).
    fn unload_if_idle(&self, _idle: Duration) -> bool {
        false
    }
}

/// Take a lock even when a thread panicked while holding it (ORCH-3816 E): what these locks guard stays valid after
/// a panic (the model slot is only set after a load succeeded; voice detection starts afresh on every call), so a
/// panic in one call must not refuse every later one until a restart.
pub fn unpoisoned<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

type Loader = Box<dyn Fn() -> Result<Arc<dyn Engine>, String> + Send + Sync>;

/// The model in memory only while it is used (scale to zero, ORCH-2644): the first transcription loads it,
/// `unload_if_idle` drops it again. Language checks never load it.
pub struct OnDemand {
    load: Loader,
    knows: fn(&str) -> bool,
    name: String,
    current: Mutex<Option<Arc<dyn Engine>>>,
    /// Mirrors `current` without its lock: health must not wait while a load holds it (seconds).
    is_loaded: AtomicBool,
    last_used: Mutex<Instant>,
}

impl OnDemand {
    pub fn new(name: String, knows: fn(&str) -> bool, load: Loader) -> OnDemand {
        OnDemand {
            load,
            knows,
            name,
            current: Mutex::new(None),
            is_loaded: AtomicBool::new(false),
            last_used: Mutex::new(Instant::now()),
        }
    }

    /// The loaded engine, loading it now when needed (blocking: seconds).
    pub fn engine(&self) -> Result<Arc<dyn Engine>, String> {
        let mut cur = unpoisoned(&self.current);
        if let Some(e) = cur.as_ref() {
            return Ok(e.clone());
        }
        let started = Instant::now();
        let e = (self.load)().inspect_err(|e| tracing::warn!("speech model did not load: {e}"))?;
        tracing::info!(
            "speech model loaded in {:.1} s",
            started.elapsed().as_secs_f64()
        );
        *cur = Some(e.clone());
        self.is_loaded.store(true, Ordering::SeqCst);
        // the idle clock starts when the load ends: a slow load (minutes from a slow disk) is not idle time
        self.touch();
        Ok(e)
    }

    fn touch(&self) {
        *unpoisoned(&self.last_used) = Instant::now();
    }
}

impl Engine for OnDemand {
    fn transcribe(&self, samples: &[f32], language: Option<&str>) -> Result<Transcript, String> {
        self.touch();
        let e = self.engine()?;
        let out = e.transcribe(samples, language);
        // the idle time counts from the end of the work, not its start
        self.touch();
        out
    }
    fn knows_language(&self, code: &str) -> bool {
        (self.knows)(code)
    }
    fn name(&self) -> String {
        self.name.clone()
    }
    fn loaded(&self) -> bool {
        self.is_loaded.load(Ordering::SeqCst)
    }
    fn unload_if_idle(&self, idle: Duration) -> bool {
        if unpoisoned(&self.last_used).elapsed() < idle {
            return false;
        }
        let dropped = {
            let mut cur = unpoisoned(&self.current);
            self.is_loaded.store(false, Ordering::SeqCst);
            cur.take()
        };
        // the model's memory is freed here, after the lock is released
        dropped.is_some()
    }
}

/// Test double: records each call (number of samples, language), answers with a fixed result.
pub struct FakeEngine {
    pub calls: Mutex<Vec<(usize, Option<String>)>>,
    pub result: Mutex<Result<Transcript, String>>,
}

impl Default for FakeEngine {
    fn default() -> Self {
        FakeEngine {
            calls: Mutex::new(vec![]),
            result: Mutex::new(Ok(Transcript {
                text: "hello world".into(),
                language: Some("en".into()),
                segments: vec![],
            })),
        }
    }
}

impl Engine for FakeEngine {
    fn transcribe(&self, samples: &[f32], language: Option<&str>) -> Result<Transcript, String> {
        self.calls
            .lock()
            .unwrap()
            .push((samples.len(), language.map(String::from)));
        // one segment over the whole piece, as a real engine gives for a short clip
        self.result.lock().unwrap().clone().map(|mut t| {
            t.segments = vec![Segment {
                start: 0.0,
                end: samples.len() as f64 / 16_000.0,
                text: t.text.clone(),
            }];
            t
        })
    }
    fn knows_language(&self, code: &str) -> bool {
        matches!(code, "en" | "de" | "fr" | "it")
    }
    fn name(&self) -> String {
        "fake".into()
    }
}

#[cfg(feature = "whisper")]
pub use whisper::{whisper_knows_language, WhisperEngine};

#[cfg(feature = "whisper")]
mod whisper {
    use super::{Engine, Segment, Transcript};
    use crate::clean;
    use std::path::{Path, PathBuf};
    use std::sync::Mutex;
    use whisper_rs::{
        FullParams, SamplingStrategy, WhisperContext, WhisperContextParameters, WhisperVadContext,
        WhisperVadContextParams, WhisperVadParams,
    };

    /// Whisper's language list is built in: no model needed to check a code.
    pub fn whisper_knows_language(code: &str) -> bool {
        whisper_rs::get_lang_id(code).is_some()
    }

    pub struct WhisperEngine {
        ctx: WhisperContext,
        /// Silero voice detection. We run it ourselves: whisper-rs's `state.full()` calls
        /// `whisper_full_with_state`, which ignores `params.vad` (only `whisper_full` runs it), so turning it
        /// on in the parameters never did anything and silence reached the model (ORCH-3485).
        vad: Option<Mutex<WhisperVadContext>>,
        threads: i32,
        name: String,
    }

    /// Voice detection settings, written out. A lower threshold than whisper.cpp's 0.5 (0.35): at 0.5 a quiet
    /// "ask not" under room noise was missed (tests/whisper.rs); room noise alone still gives no part. More
    /// padding and a longer pause than the defaults, so a word's start is not cut.
    fn vad_params() -> WhisperVadParams {
        let mut v = WhisperVadParams::new();
        v.set_threshold(0.35);
        v.set_min_speech_duration(250);
        v.set_min_silence_duration(500);
        v.set_speech_pad(200);
        v
    }

    impl WhisperEngine {
        /// Load the model (seconds, a GB or more of memory). `vad` is the voice detection model, when present.
        pub fn load(model: &Path, vad: Option<PathBuf>, threads: i32) -> Result<Self, String> {
            // whisper.cpp logs go nowhere: no transcript text and no file paths in the service log.
            whisper_rs::install_logging_hooks();
            let ctx = WhisperContext::new_with_params(model, WhisperContextParameters::default())
                .map_err(|e| format!("cannot load the model {}: {e}", model.display()))?;
            if !ctx.is_multilingual() {
                return Err(format!(
                    "the model {} knows English only; use a multilingual model",
                    model.display()
                ));
            }
            let vad = match vad {
                Some(p) => {
                    let mut cp = WhisperVadContextParams::new();
                    cp.set_n_threads(threads.clamp(1, 4));
                    let v = WhisperVadContext::new(&p.to_string_lossy(), cp).map_err(|e| {
                        format!("cannot load the voice detection model {}: {e}", p.display())
                    })?;
                    Some(Mutex::new(v))
                }
                None => None,
            };
            Ok(WhisperEngine {
                ctx,
                vad,
                threads,
                name: model
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_default(),
            })
        }

        /// The speech parts as sample ranges; the whole piece when there is no voice detection model.
        fn speech_parts(&self, samples: &[f32]) -> Result<Vec<(usize, usize)>, String> {
            let Some(v) = &self.vad else {
                return Ok(vec![(0, samples.len())]);
            };
            let mut v = super::unpoisoned(v);
            let segs = v
                .segments_from_samples(vad_params(), samples)
                .map_err(|e| format!("voice detection failed: {e}"))?;
            // centiseconds to samples
            let at = |cs: f32| ((cs.max(0.0) as f64) * 160.0).round() as usize;
            Ok(segs.map(|s| (at(s.start), at(s.end))).collect())
        }

        /// Decode one chunk of real audio; times are seconds from the chunk's start.
        fn decode(
            &self,
            st: &mut whisper_rs::WhisperState,
            samples: &[f32],
            language: Option<&str>,
        ) -> Result<(Vec<Segment>, Option<String>), String> {
            let mut p = FullParams::new(SamplingStrategy::BeamSearch {
                beam_size: 5,
                patience: -1.0,
            });
            p.set_n_threads(self.threads);
            p.set_language(Some(language.unwrap_or("auto")));
            p.set_translate(false);
            p.set_no_context(true);
            p.set_suppress_blank(true);
            p.set_suppress_nst(true);
            p.set_print_special(false);
            p.set_print_progress(false);
            p.set_print_realtime(false);
            p.set_print_timestamps(false);
            st.full(p, samples).map_err(|e| e.to_string())?;
            let eot = self.ctx.token_eot();
            let mut segments = vec![];
            for i in 0..st.full_n_segments() {
                let Some(seg) = st.get_segment(i) else {
                    continue;
                };
                // average log probability of the text tokens (special tokens have ids from eot on)
                let (mut sum, mut n) = (0f32, 0u32);
                for k in 0..seg.n_tokens() {
                    if let Some(t) = seg.get_token(k) {
                        if t.token_id() < eot {
                            sum += t.token_probability().max(1e-10).ln();
                            n += 1;
                        }
                    }
                }
                let avg = if n == 0 { 0.0 } else { sum / n as f32 };
                if clean::unsure_silence(seg.no_speech_probability(), avg) {
                    continue;
                }
                if let Ok(s) = seg.to_str_lossy() {
                    let s = s.trim();
                    if !s.is_empty() {
                        // whisper.cpp times are in hundredths of a second
                        segments.push(Segment {
                            start: seg.start_timestamp() as f64 / 100.0,
                            end: seg.end_timestamp() as f64 / 100.0,
                            text: s.to_string(),
                        });
                    }
                }
            }
            let heard = whisper_rs::get_lang_str(st.full_lang_id_from_state()).map(String::from);
            Ok((segments, heard))
        }
    }

    impl Engine for WhisperEngine {
        fn transcribe(
            &self,
            samples: &[f32],
            language: Option<&str>,
        ) -> Result<Transcript, String> {
            let none = || Transcript {
                text: String::new(),
                language: language.map(String::from),
                segments: vec![],
            };
            if clean::digital_silence(samples) {
                return Ok(none());
            }
            let parts = self.speech_parts(samples)?;
            let mut segments = vec![];
            let mut heard: Option<String> = None;
            let chunks = clean::chunks(&parts, samples.len());
            if chunks.is_empty() {
                return Ok(none());
            }
            // one state for every chunk of this piece (it holds a few hundred MB on large models)
            let mut st = self.ctx.create_state().map_err(|e| e.to_string())?;
            for (a, b) in chunks {
                // the first chunk's language holds for the rest of this piece
                let lang = language.or(heard.as_deref());
                let (segs, l) = self.decode(&mut st, &samples[a..b], lang)?;
                let segs = clean::clean_chunk(segs);
                if heard.is_none() && !segs.is_empty() {
                    heard = l;
                }
                let off = a as f64 / 16_000.0;
                segments.extend(segs.into_iter().map(|mut s| {
                    s.start += off;
                    s.end += off;
                    s
                }));
            }
            let segments = clean::drop_repeats(segments);
            let text = segments
                .iter()
                .map(|s| s.text.as_str())
                .collect::<Vec<_>>()
                .join(" ");
            Ok(Transcript {
                text,
                language: language.map(String::from).or(heard),
                segments,
            })
        }
        fn knows_language(&self, code: &str) -> bool {
            whisper_knows_language(code)
        }
        fn name(&self) -> String {
            self.name.clone()
        }
    }
}
