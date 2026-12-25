# Transcription: our own speech to text

A small server (ours) that turns speech into text with a Whisper model running on our own machine. It is the relay's
only speech to text (ORCH-3437), for phone and workspace voice, once the admin sets it up; workspaces can also send
long recordings (meetings) as encrypted jobs. API: `contracts/transcription-api.md`.

## What it runs

- **whisper.cpp** (through the `whisper-rs` binding) with a speech model file and a voice detection model file.
- **The model we use: "Flix Swiss German"**, Whisper large-v3 retrained on Swiss German (Apache-2.0), quantized
  to q5_0 (1.1 GB, about 2 GB of memory while it runs). One model for English, German and Swiss German; it finds
  the language by itself; Swiss German comes out as written Standard German. Why this one, with the measurements:
  ticket ORCH-1258, `model-choice.md`.
- **Voice detection** (Silero, 1 MB) runs first, in our own code (`src/engine.rs`): whisper-rs's `state.full()`
  ignores whisper.cpp's built-in voice detection, so until ORCH-3485 it never ran and silence reached the model.
  Only the speech parts are decoded, in chunks of real audio (parts less than 2 s apart joined, at most 28 s), each
  with its own times. Silence, noise and broken audio give an empty transcript instead of made-up text.
- **Made-up text filter** (`src/clean.rs`, ORCH-3485): digital silence is skipped before the model; a segment is
  dropped when the model says "probably no speech" and was unsure of its words (OpenAI's reference rule); subtitle
  credits Whisper learnt from TV ("Untertitelung des ZDF", "Die Sendung wurde vom NDR live untertitelt", Amara)
  and music marks are dropped; a phrase looping 5 or more times is cut to once; the same segment 3 or more times in
  a row (3 or more words) keeps the first. "Danke fürs Zuschauen" and the like are dropped only when they are all a chunk heard.
- Any multilingual Whisper ggml file works (`ORCH_TRANSCRIPTION_MODEL`); plain `large-v3-turbo` is the fallback
  choice when Swiss German does not matter.

## Set it up

1. Build: `cargo build --release` in `transcription/` (needs cmake and a C++ compiler: whisper.cpp and libopus are
   built from source). On a Mac with Apple silicon: `cargo build --release --features metal` (the graphics chip;
   several times faster).
2. Models into `<data>/models/` (default data folder `/var/lib/orch-transcription`):
   - `model.bin`: the speech model. Flix Swiss German: convert `Flix-AI/flix-swissgerman-full` with whisper.cpp's
     `models/convert-h5-to-ggml.py` (load the weights as float32), then `whisper-quantize ... q5_0`. Or download a
     ready Whisper file, e.g. `ggml-large-v3-turbo.bin` from `huggingface.co/ggerganov/whisper.cpp`.
   - `vad.bin`: `ggml-silero-v5.1.2.bin` from `huggingface.co/ggml-org/whisper-vad`.
3. Start: `orch-transcription` (settings: `orch-transcription --help`). It listens on `127.0.0.1:8104`; put it on the
   private network address (`ORCH_TRANSCRIPTION_LISTEN`) or behind a TLS reverse proxy. Never on a public address.
4. A token per caller: `orch-transcription token add relay --per-minute 300` (shown once), and
   `orch-transcription token add ws_<id>` for a workspace that sends recordings itself. `token list`,
   `token remove <name>` (refused from the next request on; its jobs are deleted within a minute).
5. Tell the relay: `PUT /admin/api/voice/service` with `{"url": "http://<private-network name>:8104", "token": "ort_…"}`
   (relay admin token). From then on the relay sends voice to our service. `DELETE` the same address to turn
   transcription off: the phone then uses its own speech recognition. Voice is never sent to another service.

6. Workspaces with orch Companion (ORCH-2903), without typing an address or key in each: make one key for them,
   `orch-transcription token add workspaces`, and save it with the address on the relay admin page (Shared tools >
   Meeting transcripts), then pick the workspaces under Used by. A picked workspace gets it on its next refresh and
   hands it to orch Companion; the person's own setting (Meetings > Connect…) wins, and Turn off stays theirs.
   Unpicking stops handing it out; it does not take the key back. orch Companion sends to a handed-over address only
   over https, or plain http when every address of its host is this Mac or the private network (ORCH-3816). A key that may have leaked: `token remove
   workspaces` (this also ends its open jobs), make a new one and save it on the relay; every picked workspace gets it.

Hosting it on our machine (sleep, start at boot, private network only, encrypted disk and swap) is its own ticket
(ORCH-1194).

## How it keeps voice private

- Short voice (`/v1/transcribe`, max 2 minutes): audio and text exist only in memory for the length of the call.
- Recordings (`/v1/jobs`, max 2 hours): sent encrypted in the publish file format with a key only the workspace
  keeps; the key travels with the request and stays in memory only. On disk: the encrypted recording until the job
  ends, then the transcript encrypted with a key derived from the job key, for at most 7 days. After a restart a
  waiting job asks for its key again (`needs_key`).
- A job belongs to the token that made it; other tokens get "not found".
- Logs carry ids, sizes and timings only: never audio, text, keys or tokens.
- What is not protected: while a job runs its audio and text are in the service's memory, and the system may move
  memory to swap. That is why the machine needs encrypted disk and swap.

## Limits

One transcription at a time (the model uses all its threads); 4 more may wait, then `busy`. Long recordings run in
pieces of about 5 minutes cut at a quiet moment, and a short voice memo goes between two pieces. Per token: a
per-minute limit on uploads (default 30; polling a job does not count) and at most 4 open jobs. All stored recordings together: 2 GB.

## Memory when idle

After 5 minutes with no call and no waiting or running job the service drops the speech and voice detection models
and is back to about 20 MB (about 110 MB with Metal, see below); the next call or job loads them again and waits in
the same line (about 2 s when the file is in the disk cache, about 10 s from a cold disk, measured with the 1.1 GB
Swiss German model). `GET /v1/health` says `model_loaded` and never loads it. `ORCH_TRANSCRIPTION_IDLE_MINUTES` changes the time; `0` keeps the model loaded. The service
loads the model once at start, so a broken model file shows at once.

## Tests

`cargo test` in `transcription/`: the API, sign-in and jobs with a fake engine; the real engine with the tiny Whisper
model when `ORCH_TRANSCRIPTION_TEST_MODEL` and `ORCH_TRANSCRIPTION_TEST_VAD` point at the files (CI downloads them).

## Idle memory investigation (ORCH-2817, 6 Dec 2026)

Management measured about 110 MB after the 0.2.0 service on battlebox unloaded its model, down from 1.1 GB
(ORCH-2813). The 20 MB comparison in PR #3759 was measured in a VM without a real GPU. These are different
execution paths, not evidence that another 90 MB of model tensors remain alive. A read-only health check on
6 Dec returned `version: 0.2.0`, `model_loaded: false`. No new RSS measurement was obtained: SSH to battlebox
timed out. The exact split between Metal, allocator pages and the service runtime remains unmeasured.

The dependency pinned here, `whisper-rs-sys 0.15.0`, provides a concrete reason for a higher Metal idle floor:
its bundled `ggml-metal-device.cpp::ggml_metal_device_get` owns a function-static device, freed at process exit.
That device owns the Metal library; `ggml-metal-device.m` keeps its compiled pipelines in the library's cache.
`whisper_free` releases model buffers and inference state, and the per-inference state releases its VAD
context, but none of those frees destroys the process-wide device. The wrapper's context destructor does
call `whisper_free`. Thus model unload is not a promise to unload Metal or return every allocator page to
the OS. This establishes retained resources, not their measured share of the 110 MB.

The unload code first shipped as a branch build (0.2.0, [PR #3759](https://github.com/severinlindenmann/orch/pull/3759),
closed unmerged). Since 0.3.0 (ORCH-3533) it is in develop together with the voice detection fix (ORCH-3485).

The time-boxed investigation makes no runtime change: manually freeing a dependency's static device would
leave its cached pointers invalid, and restarting the production process or changing process architecture
is outside this ticket's small memory investigation. Keep the reported idle floor for now. A precise
attribution needs a VM-map/allocator snapshot of the deployed binary after unload, compared with a fresh
process of the same build on the same GPU host; do not promise a 20 MB Metal idle footprint from the VM result.
