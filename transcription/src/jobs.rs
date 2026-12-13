//! Encrypted jobs (transcription-api.md "Long audio"). On disk only ciphertext: `<id>.in` (the OPF1 recording,
//! as sent) and `<id>.out` (the OPF1 transcript under the result key), plus `<id>.json` (status, times, sizes:
//! no content). Job keys live in memory only; after a restart a job that has not run says `needs_key`.
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::sync::Notify;

use crate::api::App;
use crate::audio::{self, AudioError};
use crate::engine::Segment;
use crate::opf1;
use crate::tokens::now;

pub const MAX_BLOB: usize = 200 * 1024 * 1024;
pub const MAX_SECONDS: f64 = 2.0 * 3600.0;
pub const MAX_OPEN_PER_CALLER: usize = 4;
/// All stored recordings together.
pub const MAX_STORED: u64 = 2 * 1024 * 1024 * 1024;
pub const KEEP_SECS: i64 = 7 * 24 * 3600;
/// Job uploads read at the same time (each holds up to 200 MB, and opening it once more).
pub const MAX_UPLOADS: usize = 2;
/// A job runs in pieces of about this length, so short calls get a turn in between.
pub const PIECE_SECS: usize = 300;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    Waiting,
    Running,
    Done,
    Failed,
    NeedsKey,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Meta {
    pub id: String,
    pub owner: String,
    pub status: Status,
    pub created_at: i64,
    pub expires_at: i64,
    /// The audio container (from the OPF1 header type), e.g. `m4a`.
    pub ext: String,
    pub language: Option<String>,
    pub size: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub duration: Option<f64>,
    /// Where the recording breaks off (seconds), when a read error ended it before its end (ORCH-3800).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut_at: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
}

impl Meta {
    /// What a caller sees.
    pub fn public(&self) -> serde_json::Value {
        let mut v = serde_json::json!({
            "id": self.id, "status": self.status,
            "created_at": self.created_at, "expires_at": self.expires_at,
        });
        if let Some(d) = self.duration {
            v["duration"] = d.into();
        }
        if let Some(c) = self.cut_at {
            v["cut_at"] = c.into();
        }
        if let Some(e) = &self.error {
            v["error"] = e.clone().into();
        }
        v
    }
    fn open(&self) -> bool {
        matches!(
            self.status,
            Status::Waiting | Status::Running | Status::NeedsKey
        )
    }
}

#[derive(Debug, PartialEq)]
pub enum JobError {
    NotFound,
    BadKey,
    BadBlob,
    TooLarge,
    Busy,
    Conflict,
    Io,
}

pub struct Jobs {
    dir: PathBuf,
    keys: Mutex<HashMap<String, [u8; 32]>>,
    /// Serialises changes to the files (create, status, delete).
    lock: Mutex<()>,
    /// Every job's status as last saved (ORCH-3816 D): counts and "is there work" without reading the folder.
    index: Mutex<HashMap<String, Meta>>,
    /// Final states whose status file could not be written (disk full, read-only folder): callers see them
    /// from here, and the next worker turn or cleanup writes them again (ORCH-3799).
    unsaved: Mutex<HashMap<String, Meta>>,
    pub wake: Notify,
}

/// An upload being written (`<id>.in.part`, before the job lock): the cleanup leaves it this long.
const PART_KEEP_SECS: u64 = 30 * 60;

pub fn valid_id(id: &str) -> bool {
    id.len() == 18
        && id.starts_with("j_")
        && id[2..]
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
}

fn new_id() -> String {
    const A: &[u8] = b"abcdefghijklmnopqrstuvwxyz0123456789";
    let mut b = [0u8; 16];
    rand::RngCore::fill_bytes(&mut rand::rngs::OsRng, &mut b);
    format!(
        "j_{}",
        b.iter()
            .map(|x| A[*x as usize % A.len()] as char)
            .collect::<String>()
    )
}

/// Older than a job's whole life (`KEEP_SECS`) at `at`, by the file's change time.
fn old_file(p: &Path, at: i64) -> bool {
    std::fs::metadata(p)
        .and_then(|m| m.modified())
        .ok()
        .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
        .is_some_and(|d| (d.as_secs() as i64) + KEEP_SECS <= at)
}

fn write_atomic(path: &Path, data: &[u8]) -> std::io::Result<()> {
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, data)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o600))?;
    }
    std::fs::rename(&tmp, path)
}

/// Write a new file only the service's user can read (no temp name: the caller renames it when it is complete).
fn write_private(path: &Path, data: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    let mut o = std::fs::OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600);
    }
    let mut f = o.open(path)?;
    f.write_all(data)
}

impl Jobs {
    /// Open the job folder. Jobs that were waiting or running lost their key with the old process: `needs_key`.
    pub fn open(data_dir: &Path) -> Jobs {
        let j = Jobs {
            dir: data_dir.join("jobs"),
            keys: Mutex::new(HashMap::new()),
            lock: Mutex::new(()),
            index: Mutex::new(HashMap::new()),
            unsaved: Mutex::new(HashMap::new()),
            wake: Notify::new(),
        };
        let _ = std::fs::create_dir_all(&j.dir);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(&j.dir, std::fs::Permissions::from_mode(0o700));
        }
        // Reconcile what the old process left: a result on disk = done (it stopped between writing the
        // result and the status); no recording and no result = failed; else the key is gone: needs_key.
        for mut m in j.all() {
            if matches!(
                m.status,
                Status::Waiting | Status::Running | Status::NeedsKey
            ) {
                let has_in = j.path(&m.id, "in").exists();
                let has_out = j.path(&m.id, "out").exists();
                m.status = match (has_in, has_out) {
                    (_, true) => Status::Done,
                    (false, false) => {
                        m.error = Some("transcription_failed".into());
                        Status::Failed
                    }
                    (true, false) => Status::NeedsKey,
                };
                let _ = j.save(&m);
                if m.status == Status::Done {
                    let _ = std::fs::remove_file(j.path(&m.id, "in"));
                }
            }
        }
        let all = j.all();
        *j.index() = all.into_iter().map(|m| (m.id.clone(), m)).collect();
        j
    }

    fn index(&self) -> std::sync::MutexGuard<'_, HashMap<String, Meta>> {
        self.index.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Busy when `owner` has its 4 open jobs, or `size` more would overfill the store (from the index).
    fn full(&self, owner: &str, size: u64) -> bool {
        let idx = self.index();
        let open = || idx.values().filter(|m| m.open());
        open().filter(|m| m.owner == owner).count() >= MAX_OPEN_PER_CALLER
            || open().map(|m| m.size).sum::<u64>() + size > MAX_STORED
    }

    fn path(&self, id: &str, ext: &str) -> PathBuf {
        self.dir.join(format!("{id}.{ext}"))
    }

    fn save(&self, m: &Meta) -> std::io::Result<()> {
        write_atomic(&self.path(&m.id, "json"), &serde_json::to_vec(m).unwrap())?;
        self.index().insert(m.id.clone(), m.clone());
        Ok(())
    }

    fn load(&self, id: &str) -> Option<Meta> {
        if !valid_id(id) {
            return None;
        }
        if let Some(m) = self.unsaved.lock().unwrap().get(id) {
            if self.path(id, "json").exists() {
                return Some(m.clone());
            }
        }
        serde_json::from_slice(&std::fs::read(self.path(id, "json")).ok()?).ok()
    }

    pub fn all(&self) -> Vec<Meta> {
        let Ok(rd) = std::fs::read_dir(&self.dir) else {
            return vec![];
        };
        let mut v: Vec<Meta> = rd
            .flatten()
            .filter_map(|e| {
                let n = e.file_name().into_string().ok()?;
                self.load(n.strip_suffix(".json")?)
            })
            .collect();
        v.sort_by_key(|m| m.created_at);
        v
    }

    /// The job if it belongs to `owner` (others get NotFound, as for an id that does not exist).
    pub fn get(&self, owner: &str, id: &str) -> Result<Meta, JobError> {
        self.load(id)
            .filter(|m| m.owner == owner && m.expires_at > now())
            .ok_or(JobError::NotFound)
    }

    /// Whether the job still exists (not deleted, token not removed): checked between pieces.
    fn still_there(&self, id: &str) -> bool {
        self.load(id).is_some_and(|m| m.expires_at > now())
    }

    fn remove_files(&self, id: &str) {
        for ext in ["in", "out", "json", "tmp", "in.part"] {
            let _ = std::fs::remove_file(self.path(id, ext));
        }
        self.keys.lock().unwrap().remove(id);
        self.index().remove(id);
        self.unsaved.lock().unwrap().remove(id);
    }

    /// Before reading an upload: Busy when the caller has its 4 open jobs or the store is full. From memory: no
    /// folder read on the request thread.
    pub fn room_for(&self, owner: &str) -> Result<(), JobError> {
        if self.full(owner, MAX_BLOB as u64) {
            return Err(JobError::Busy);
        }
        Ok(())
    }

    /// Check the blob with its key, store it encrypted as sent, keep the key in memory.
    pub fn create(
        &self,
        owner: &str,
        key: Option<&str>,
        blob: &[u8],
        language: Option<String>,
    ) -> Result<Meta, JobError> {
        let key = key.and_then(opf1::key_from_b64).ok_or(JobError::BadKey)?;
        if blob.len() > MAX_BLOB {
            return Err(JobError::TooLarge);
        }
        let (header, _) = opf1::open(&key, blob).ok_or(JobError::BadBlob)?;
        let ext = audio::hint_for(header.kind.split(';').next().unwrap_or("").trim())
            .ok_or(JobError::BadBlob)?;
        // The recording (up to 200 MB) goes to disk before the job lock (ORCH-3816 C): status calls, the worker and
        // other uploads never wait for that write. It becomes `<id>.in` under the lock only when there is room.
        let id = new_id();
        let part = self.path(&id, "in.part");
        if let Err(e) = write_private(&part, blob) {
            let _ = std::fs::remove_file(&part);
            tracing::error!("job upload cannot be written: {e}");
            return Err(JobError::Io);
        }
        let _g = self.lock.lock().unwrap();
        if self.full(owner, blob.len() as u64) {
            let _ = std::fs::remove_file(&part);
            return Err(JobError::Busy);
        }
        let t = now();
        let m = Meta {
            id,
            owner: owner.into(),
            status: Status::Waiting,
            created_at: t,
            expires_at: t + KEEP_SECS,
            ext: ext.into(),
            language,
            size: blob.len() as u64,
            duration: None,
            cut_at: None,
            error: None,
        };
        if std::fs::rename(&part, self.path(&m.id, "in")).is_err() || self.save(&m).is_err() {
            self.remove_files(&m.id);
            return Err(JobError::Io);
        }
        self.keys.lock().unwrap().insert(m.id.clone(), key);
        drop(_g);
        self.wake.notify_one();
        Ok(m)
    }

    /// A job waits or runs: it keeps the model in memory. From memory (asked every few seconds).
    pub fn has_work(&self) -> bool {
        self.index()
            .values()
            .any(|m| matches!(m.status, Status::Waiting | Status::Running))
    }

    /// Send the key again after a restart (`needs_key` only).
    pub fn resupply(&self, owner: &str, id: &str, key: Option<&str>) -> Result<Meta, JobError> {
        let key = key.and_then(opf1::key_from_b64).ok_or(JobError::BadKey)?;
        let _g = self.lock.lock().unwrap();
        let mut m = self.get(owner, id)?;
        if m.status != Status::NeedsKey {
            return Err(JobError::Conflict);
        }
        let blob = std::fs::read(self.path(id, "in")).map_err(|_| JobError::Io)?;
        opf1::open(&key, &blob).ok_or(JobError::BadKey)?;
        m.status = Status::Waiting;
        self.save(&m).map_err(|_| JobError::Io)?;
        self.keys.lock().unwrap().insert(m.id.clone(), key);
        drop(_g);
        self.wake.notify_one();
        Ok(m)
    }

    pub fn result(&self, owner: &str, id: &str) -> Result<Vec<u8>, JobError> {
        let m = self.get(owner, id)?;
        if m.status != Status::Done {
            return Err(JobError::Conflict);
        }
        std::fs::read(self.path(id, "out")).map_err(|_| JobError::Io)
    }

    pub fn delete(&self, owner: &str, id: &str) -> Result<(), JobError> {
        let _g = self.lock.lock().unwrap();
        self.get(owner, id)?;
        self.remove_files(id);
        Ok(())
    }

    /// Delete expired jobs and, when `owners` is known, the jobs of removed tokens; also stray files without a
    /// status file.
    pub fn sweep(&self, owners: Option<&[String]>, at: i64) -> usize {
        let _g = self.lock.lock().unwrap();
        self.save_unsaved();
        let mut n = 0;
        for m in self.all() {
            let orphan = owners.is_some_and(|o| !o.contains(&m.owner));
            if m.expires_at <= at || orphan {
                self.remove_files(&m.id);
                n += 1;
            }
        }
        if let Ok(rd) = std::fs::read_dir(&self.dir) {
            for e in rd.flatten() {
                let name = e.file_name().to_string_lossy().into_owned();
                let id = name.split('.').next().unwrap_or("");
                // an upload still being written has no status file yet: left alone while it is young
                let young = || {
                    e.metadata()
                        .and_then(|m| m.modified())
                        .ok()
                        .and_then(|t| t.elapsed().ok())
                        .is_some_and(|age| age.as_secs() < PART_KEEP_SECS)
                };
                if name.ends_with(".in.part") && valid_id(id) && young() {
                    continue;
                }
                if !valid_id(id) || !self.path(id, "json").exists() {
                    let _ = std::fs::remove_file(e.path());
                } else if name.ends_with(".json")
                    && self.load(id).is_none()
                    && old_file(&e.path(), at)
                {
                    // a status file that does not parse: no job owns it, so its recording would stay for ever
                    self.remove_files(id);
                    n += 1;
                }
            }
        }
        n
    }

    /// The oldest waiting job whose key we hold, now marked running, with its key.
    fn next(&self) -> Option<(Meta, [u8; 32])> {
        let _g = self.lock.lock().unwrap();
        self.save_unsaved();
        let keys = self.keys.lock().unwrap();
        let mut m = self
            .all()
            .into_iter()
            .find(|m| m.status == Status::Waiting && keys.contains_key(&m.id))?;
        let key = keys[&m.id];
        drop(keys);
        m.status = Status::Running;
        self.save(&m).ok()?;
        Some((m, key))
    }

    /// End a job: write the result (or the error), delete the recording, forget the key.
    fn finish(&self, mut m: Meta, out: Result<Ran, &'static str>) {
        let _g = self.lock.lock().unwrap();
        // deleted (or its token removed) while it ran: nothing to keep
        if self.load(&m.id).is_none() {
            self.remove_files(&m.id);
            return;
        }
        match out {
            Ok(ran) => {
                if write_atomic(&self.path(&m.id, "out"), &ran.blob).is_ok() {
                    m.status = Status::Done;
                    m.duration = Some(ran.duration);
                    m.cut_at = ran.cut_at;
                } else {
                    m.status = Status::Failed;
                    m.error = Some("transcription_failed".into());
                }
            }
            Err(code) => {
                m.status = Status::Failed;
                m.error = Some(code.into());
            }
        }
        self.keys.lock().unwrap().remove(&m.id);
        // status first, then drop the recording: a stop in between leaves a job that open() can reconcile
        if let Err(e) = self.save(&m) {
            // never "running" for ever: the final state holds in memory and is written again later
            tracing::error!(
                "job {}: cannot save its status (tried again later): {e}",
                m.id
            );
            self.index().insert(m.id.clone(), m.clone()); // has_work and counts see it finished
            self.unsaved.lock().unwrap().insert(m.id.clone(), m);
            return;
        }
        let _ = std::fs::remove_file(self.path(&m.id, "in"));
    }

    /// Writes the final states kept in memory after a failed save; drops the recording of each one written.
    /// Caller holds `lock`.
    fn save_unsaved(&self) {
        let pending: Vec<Meta> = self.unsaved.lock().unwrap().values().cloned().collect();
        for m in pending {
            if !self.path(&m.id, "json").exists() {
                self.unsaved.lock().unwrap().remove(&m.id);
                continue;
            }
            if self.save(&m).is_ok() {
                self.unsaved.lock().unwrap().remove(&m.id);
                let _ = std::fs::remove_file(self.path(&m.id, "in"));
            }
        }
    }
}

/// A segment's times on the whole audio's timeline, kept inside its piece (ORCH-3432): whisper can stamp the last
/// segment of a short piece up to the end of its 30 s window, past the audio. A time past the piece's end would make
/// a client that checks the times refuse the whole transcript. A segment that starts at or after the piece's end is
/// text on the padding (often made up, "Danke."), not speech: None, left out.
pub fn piece_times(start: f64, end: f64, off: f64, len: f64) -> Option<(f64, f64)> {
    let a = if start.is_finite() {
        start.max(0.0)
    } else {
        0.0
    };
    if a >= len {
        return None;
    }
    let e = if end.is_finite() {
        end.clamp(a, len)
    } else {
        a
    };
    let round = |v: f64| ((v + off) * 100.0).round() / 100.0;
    Some((round(a), round(e)))
}

/// Cut points of about `PIECE_SECS`, each moved to the quietest 0.1 s within 10 s of the target.
pub fn pieces(samples: &[f32]) -> Vec<(usize, usize)> {
    let rate = audio::RATE as usize;
    let piece = PIECE_SECS * rate;
    let win = 10 * rate;
    let frame = rate / 10;
    let mut out = vec![];
    let mut start = 0;
    while samples.len() - start > piece + win {
        let target = start + piece;
        let mut best = target;
        let mut best_e = f32::MAX;
        let mut f = target - win;
        while f + frame <= target + win {
            let e: f32 = samples[f..f + frame].iter().map(|v| v * v).sum();
            if e < best_e {
                best_e = e;
                best = f + frame / 2;
            }
            f += frame;
        }
        out.push((start, best));
        start = best;
    }
    out.push((start, samples.len()));
    out
}

#[derive(Serialize)]
struct Result_ {
    text: String,
    language: Option<String>,
    duration: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    cut_at: Option<f64>,
    segments: Vec<Segment>,
}

/// A job that ran: the sealed transcript, the audio's length and where it breaks off, if it does.
pub struct Ran {
    blob: Vec<u8>,
    duration: f64,
    cut_at: Option<f64>,
}

/// Run one job: decrypt in memory, decode, transcribe piece by piece (taking the run slot per piece), seal.
async fn run_one(app: &Arc<App>, m: &Meta, key: [u8; 32]) -> Result<Ran, &'static str> {
    let path = app.jobs.path(&m.id, "in");
    let ext = m.ext.clone();
    let decoded = tokio::task::spawn_blocking(move || {
        let blob = std::fs::read(path).map_err(|_| "transcription_failed")?;
        let (_, data) = opf1::open(&key, &blob).ok_or("transcription_failed")?;
        audio::decode_full(data, &ext, MAX_SECONDS).map_err(|e| match e {
            AudioError::TooLong => "too_large",
            AudioError::Unreadable => "unsupported_audio",
        })
    })
    .await
    .map_err(|_| "transcription_failed")??;
    let cut_at = decoded.cut_at;
    if let Some(c) = cut_at {
        tracing::info!("job {}: the recording breaks off at {c:.1} s", m.id);
    }
    let samples = Arc::new(decoded.samples);
    let duration = samples.len() as f64 / audio::RATE as f64;
    let mut language = m.language.clone();
    let mut text = String::new();
    let mut segments = vec![];
    for (a, b) in pieces(&samples) {
        // deleted or its token removed meanwhile: stop, do not spend more time on it
        let (a2, id) = (app.clone(), m.id.clone());
        if !tokio::task::spawn_blocking(move || a2.jobs.still_there(&id))
            .await
            .unwrap_or(false)
        {
            return Err("deleted");
        }
        // Fair line: a short call waiting for the slot gets it before our next piece.
        let slot = app
            .run
            .clone()
            .acquire_owned()
            .await
            .map_err(|_| "transcription_failed")?;
        let engine = app.engine.clone();
        let s = samples.clone();
        let lang = language.clone();
        let t = tokio::task::spawn_blocking(move || {
            let _slot = slot;
            let piece = &s[a..b];
            let loud =
                (piece.iter().map(|v| v * v).sum::<f32>() / piece.len().max(1) as f32).sqrt();
            if loud < 1e-4 {
                return Ok(None);
            }
            engine.transcribe(piece, lang.as_deref()).map(Some)
        })
        .await
        .map_err(|_| "transcription_failed")?
        .map_err(|e| {
            tracing::error!("job {}: speech engine failed: {e}", m.id);
            "transcription_failed"
        })?;
        let Some(t) = t else { continue };
        // the first piece's language holds for the rest (one recording, one language)
        if language.is_none() {
            language = t.language.clone();
        }
        let off = a as f64 / audio::RATE as f64;
        let len = (b - a) as f64 / audio::RATE as f64;
        for s in t.segments {
            let Some((start, end)) = piece_times(s.start, s.end, off, len) else {
                continue;
            };
            segments.push(Segment {
                start,
                end,
                text: s.text,
            });
        }
        if !t.text.is_empty() {
            if !text.is_empty() {
                text.push(' ');
            }
            text.push_str(&t.text);
        }
    }
    let body = serde_json::to_vec(&Result_ {
        text,
        language,
        duration: (duration * 100.0).round() / 100.0,
        cut_at,
        segments,
    })
    .map_err(|_| "transcription_failed")?;
    let rk = opf1::result_key(&key);
    Ok(Ran {
        blob: opf1::seal(&rk, "transcript.json", "application/json", &body),
        duration,
        cut_at,
    })
}

/// The cleanup, on its own timer (a long job never holds it up): every minute, delete expired jobs and the
/// jobs of removed tokens. With an unreadable token file it deletes only expired jobs (never "no tokens").
pub async fn sweeper(app: Arc<App>) {
    let mut tick = tokio::time::interval(Duration::from_secs(60));
    loop {
        tick.tick().await;
        let owners: Option<Vec<String>> = match app.tokens.read() {
            Ok(t) => Some(t.into_iter().map(|e| e.id).collect()),
            Err(e) => {
                tracing::error!("{e}; jobs of removed tokens are kept until it is fixed");
                None
            }
        };
        let jobs = app.clone();
        let n = tokio::task::spawn_blocking(move || jobs.jobs.sweep(owners.as_deref(), now()))
            .await
            .unwrap_or(0);
        if n > 0 {
            tracing::info!("deleted {n} expired or orphaned jobs");
        }
    }
}

/// Scale to zero (ORCH-2644): drop the model after `idle` with no work. The next call or job loads it again.
pub async fn unloader(app: Arc<App>, idle: Duration) {
    let every = (idle / 4).clamp(Duration::from_secs(1), Duration::from_secs(30));
    let mut tick = tokio::time::interval(every);
    tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    loop {
        tick.tick().await;
        let a = app.clone();
        if tokio::task::spawn_blocking(move || a.unload_if_idle(idle))
            .await
            .unwrap_or(false)
        {
            tracing::info!("speech model unloaded after {} s idle", idle.as_secs());
        }
    }
}

/// The job worker: runs waiting jobs one by one.
pub async fn worker(app: Arc<App>) {
    loop {
        // file work on the blocking pool, never on the async threads that answer calls (ORCH-3816 C)
        let a = app.clone();
        let next = tokio::task::spawn_blocking(move || a.jobs.next())
            .await
            .unwrap_or(None);
        match next {
            Some((m, key)) => {
                let started = std::time::Instant::now();
                let out = run_one(&app, &m, key).await;
                tracing::info!(
                    "job {} {} after {:.1} s",
                    m.id,
                    if out.is_ok() { "done" } else { "failed" },
                    started.elapsed().as_secs_f64()
                );
                let a = app.clone();
                let _ = tokio::task::spawn_blocking(move || a.jobs.finish(m, out)).await;
            }
            None => {
                let _ =
                    tokio::time::timeout(Duration::from_secs(60), app.jobs.wake.notified()).await;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn segment_times_stay_inside_their_piece() {
        // a 12 s last piece at 300 s: whisper says the last words end at 30 s (its window)
        assert_eq!(piece_times(10.0, 30.0, 300.0, 12.0), Some((310.0, 312.0)));
        assert_eq!(piece_times(13.0, 29.0, 300.0, 12.0), None); // only padding: left out
        assert_eq!(piece_times(12.0, 14.0, 300.0, 12.0), None);
        assert_eq!(piece_times(-1.0, 2.5, 0.0, 12.0), Some((0.0, 2.5)));
        assert_eq!(piece_times(5.0, 4.0, 0.0, 12.0), Some((5.0, 5.0)));
        assert_eq!(piece_times(f64::NAN, 3.0, 60.0, 12.0), Some((60.0, 63.0)));
        assert_eq!(
            piece_times(1.234, 2.345, 300.0, 12.0),
            Some((301.23, 302.35))
        );
    }

    #[test]
    fn pieces_cut_at_the_quiet_moment() {
        let rate = audio::RATE as usize;
        // 9 minutes of tone with a silent 0.2 s at 5:04
        let mut s: Vec<f32> = (0..9 * 60 * rate)
            .map(|i| ((i % 40) as f32 / 40.0) - 0.5)
            .collect();
        let q = 304 * rate;
        for v in &mut s[q..q + rate / 5] {
            *v = 0.0;
        }
        let p = pieces(&s);
        assert_eq!(p.len(), 2, "{p:?}");
        assert!((q..q + rate / 5).contains(&p[0].1), "cut at {}", p[0].1);
        assert_eq!(p[1], (p[0].1, s.len()));
        // short audio: one piece
        assert_eq!(pieces(&s[..60 * rate]), vec![(0, 60 * rate)]);
    }

    fn sealed(key: &[u8; 32]) -> (String, Vec<u8>) {
        use base64::Engine as _;
        let k = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(key);
        (k, opf1::seal(key, "rec", "audio/wav", &[1u8; 4096]))
    }

    #[test]
    fn an_upload_is_written_before_the_job_lock() {
        // ORCH-3816 C: a 200 MB write never holds the lock that status calls, the worker and other uploads need
        let d = tempfile::tempdir().unwrap();
        let j = Arc::new(Jobs::open(d.path()));
        let (k, blob) = sealed(&[3u8; 32]);
        let g = j.lock.lock().unwrap();
        let j2 = j.clone();
        let t = std::thread::spawn(move || j2.create("o", Some(&k), &blob, None));
        let dir = d.path().join("jobs");
        let part = || {
            std::fs::read_dir(&dir)
                .unwrap()
                .flatten()
                .any(|e| e.file_name().to_string_lossy().ends_with(".in.part"))
        };
        let mut waited = 0;
        while !part() && waited < 500 {
            std::thread::sleep(Duration::from_millis(10));
            waited += 1;
        }
        assert!(
            part(),
            "the recording is on disk while the lock is still held"
        );
        drop(g);
        let m = t.join().unwrap().unwrap();
        assert!(dir.join(format!("{}.in", m.id)).exists());
        assert!(!part());
    }

    #[test]
    fn the_cleanup_leaves_an_upload_being_written() {
        let d = tempfile::tempdir().unwrap();
        let j = Jobs::open(d.path());
        let p = j.path("j_aaaaaaaaaaaaaaaa", "in.part");
        std::fs::write(&p, b"x").unwrap();
        j.sweep(None, now());
        assert!(p.exists(), "a young upload stays");
        let f = std::fs::File::options().write(true).open(&p).unwrap();
        f.set_modified(std::time::SystemTime::now() - Duration::from_secs(PART_KEEP_SECS + 60))
            .unwrap();
        drop(f);
        j.sweep(None, now());
        assert!(!p.exists(), "an old one is a leftover");
    }

    #[test]
    fn work_and_room_are_known_without_reading_the_folder() {
        // ORCH-3816 D: has_work (every few seconds) and room_for (every upload) use the index
        let d = tempfile::tempdir().unwrap();
        let j = Jobs::open(d.path());
        assert!(!j.has_work());
        let (k, blob) = sealed(&[4u8; 32]);
        let mut ids = vec![];
        for _ in 0..MAX_OPEN_PER_CALLER {
            ids.push(j.create("o", Some(&k), &blob, None).unwrap().id);
        }
        assert!(j.has_work());
        assert_eq!(j.room_for("o"), Err(JobError::Busy));
        assert_eq!(j.room_for("other"), Ok(()));
        // the folder is not read: a status file gone behind its back changes nothing
        std::fs::remove_file(j.path(&ids[0], "json")).unwrap();
        assert_eq!(j.room_for("o"), Err(JobError::Busy));
        // the job's own changes do
        j.delete("o", &ids[1]).unwrap();
        assert_eq!(j.room_for("o"), Ok(()));
        // a restart builds the index from the folder
        let j = Jobs::open(d.path());
        assert_eq!(j.room_for("o"), Ok(()));
        assert!(
            !j.has_work(),
            "after a restart the jobs wait for their keys"
        );
    }

    #[test]
    fn ids() {
        let id = new_id();
        assert!(valid_id(&id), "{id}");
        for bad in [
            "",
            "j_",
            "j_../../etc/passwd",
            "J_AAAAAAAAAAAAAAAA",
            "x_aaaaaaaaaaaaaaaa",
        ] {
            assert!(!valid_id(bad), "{bad}");
        }
    }
}
