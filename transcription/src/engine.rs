//! The speech engine: 16 kHz mono samples in, text out. Behind a trait so tests run without a model.
//! Calls block (seconds of CPU or graphics chip work); the API runs them on the blocking pool.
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

type Loader = Box<dyn Fn() -> Result<Arc<dyn Engine>, String> + Send + Sync>;

/// The model in memory only while it is used (scale to zero, ORCH-2644): the first transcription loads it,
/// `unload_if_idle` drops it again. Language checks never load it.
pub struct OnDemand {
    load: Loader,
    knows: fn(&str) -> bool,
    name: String,
    current: Mutex<Option<Arc<dyn Engine>>>,
    last_used: Mutex<Instant>,
}

impl OnDemand {
    pub fn new(name: String, knows: fn(&str) -> bool, load: Loader) -> OnDemand {
        OnDemand {
            load,
            knows,
            name,
            current: Mutex::new(None),
            last_used: Mutex::new(Instant::now()),
        }
    }

    /// The loaded engine, loading it now when needed (blocking: seconds).
    pub fn engine(&self) -> Result<Arc<dyn Engine>, String> {
        let mut cur = self.current.lock().unwrap();
        if let Some(e) = cur.as_ref() {
            return Ok(e.clone());
        }
        let started = Instant::now();
        let e = (self.load)()?;
        tracing::info!(
            "speech model loaded in {:.1} s",
            started.elapsed().as_secs_f64()
        );
        *cur = Some(e.clone());
        Ok(e)
    }

    fn touch(&self) {
        *self.last_used.lock().unwrap() = Instant::now();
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
        self.current.lock().unwrap().is_some()
    }
    fn unload_if_idle(&self, idle: Duration) -> bool {
        if self.last_used.lock().unwrap().elapsed() < idle {
            return false;
        }
        let dropped = self.current.lock().unwrap().take();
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
    use std::path::{Path, PathBuf};
    use whisper_rs::{FullParams, SamplingStrategy, WhisperContext, WhisperContextParameters};

    /// A segment the model itself rates as probably not speech is dropped (made-up text on noise).
    const NO_SPEECH_MAX: f32 = 0.6;

    /// Whisper's language list is built in: no model needed to check a code.
    pub fn whisper_knows_language(code: &str) -> bool {
        whisper_rs::get_lang_id(code).is_some()
    }

    pub struct WhisperEngine {
        ctx: WhisperContext,
        vad: Option<String>,
        threads: i32,
        name: String,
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
            Ok(WhisperEngine {
                ctx,
                vad: vad.map(|p| p.to_string_lossy().into_owned()),
                threads,
                name: model
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_default(),
            })
        }
    }

    impl Engine for WhisperEngine {
        fn transcribe(
            &self,
            samples: &[f32],
            language: Option<&str>,
        ) -> Result<Transcript, String> {
            let mut st = self.ctx.create_state().map_err(|e| e.to_string())?;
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
            if let Some(v) = &self.vad {
                p.set_vad_model_path(Some(v));
                p.enable_vad(true);
            }
            st.full(p, samples).map_err(|e| e.to_string())?;
            let mut text = String::new();
            let mut segments = vec![];
            for i in 0..st.full_n_segments() {
                let Some(seg) = st.get_segment(i) else {
                    continue;
                };
                if seg.no_speech_probability() > NO_SPEECH_MAX {
                    continue;
                }
                if let Ok(s) = seg.to_str_lossy() {
                    let s = s.trim();
                    if !s.is_empty() {
                        if !text.is_empty() {
                            text.push(' ');
                        }
                        text.push_str(s);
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
