# fernscout-mini server

Rust (axum + tokio + tower-http + rusqlite bundled + lettre) app for `orch publish` (stack docker, store sqlite).
Content is a folder under `$DATA_DIR/content` (trips/, gps/, weather/, figures/, config.json, guests.json),
read at request time, no build step. Comments, reactions, readers and sessions live in `$DATA_DIR/mini.sqlite`;
photo variants in `$DATA_DIR/cache`.

**The HTTP API, the settings and the merge rule are in [docs/api.md](../docs/api.md).** That file is the contract
the CLI, the iPhone app and the pages read.

## Code
| file | |
|---|---|
| `src/main.rs` | settings, app state, router, start |
| `src/content.rs` | folder format → trip JSON (public and reader views), cached by file stamps |
| `src/media.rs` | photo variants (640/1280/2000), disk cache, Range for originals and videos |
| `src/api.rs` | sync, GPS + weather, delayed position, comments, reactions, `--check` |
| `src/auth.rs` | sign-in by e-mail, sessions, readers |
| `src/mail.rs` | SMTP or log mailer, mail text (de, en, hu) |
| `src/tests.rs` | end-to-end tests against the router on a copy of `example/` |

## Run
    cargo test                              # all tests (no network: a local stand-in answers for open-meteo)
    cargo build --release && ./target/release/server --check
    ./e2e-example.sh                        # release binary against example/: trip JSON, cached photo, sync,
                                            # GPS + weather, sign-in with the code from the log
    ./run-local.sh                          # 127.0.0.1:8801 on work/data (gitignored)
    ./smoke.sh http://127.0.0.1:8801        # sync and GPS checks against a running server

Without `MINI_SMTP_URL` sign-in mails are written to the log (`mail (dev, not sent) to …`), so a local run needs
no mail account.

    docker build -t travel . && docker run --rm --read-only -u 61000 -p 127.0.0.1:8801:8000 -e HOST=0.0.0.0 \
      -v travel-data:/data -e DATA_DIR=/data -e MINI_SEED_DEMO=1 travel
