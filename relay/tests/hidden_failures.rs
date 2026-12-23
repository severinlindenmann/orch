//! ORCH-5033: failures that were hidden or left things half done. A failing statement is planted with a SQLite
//! trigger or a missing table; log lines are read from one buffer this file's process writes to.
mod common;
use common::*;
use orch_relay::idle::{self, DAY};
use orch_relay::speech::{self, Aura, Settings};
use orch_relay::util::now;
use orch_relay::{spawn_purge, store, subs_push};
use serde_json::{json, Value};
use std::io::Write;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, SystemTime};

#[derive(Clone, Default)]
struct Log(Arc<Mutex<Vec<u8>>>);

impl Write for Log {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().extend_from_slice(b);
        Ok(b.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// Every log line of this process from the first call on (the tests share it: look for your own ids).
fn log() -> String {
    static L: OnceLock<Log> = OnceLock::new();
    let l = L.get_or_init(|| {
        let l = Log::default();
        let w = l.clone();
        tracing_subscriber::fmt()
            .with_ansi(false)
            .with_writer(move || w.clone())
            .init();
        l
    });
    let b = l.0.lock().unwrap().clone();
    String::from_utf8_lossy(&b).into_owned()
}

fn sql(t: &T, q: &str) {
    t.app.db.lock().unwrap().execute_batch(q).unwrap();
}

fn count(t: &T, q: &str) -> i64 {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row(q, [], |r| r.get(0))
        .unwrap()
}

async fn until(what: &str, mut ok: impl FnMut() -> bool) {
    for _ in 0..200 {
        if ok() {
            return;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("not within 10 s: {what}");
}

/// Point 1: a database error late in the sweep must not leave a warned mark without its warning.
#[tokio::test]
async fn a_failed_sweep_warns_again_and_removes_nothing_unwarned() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    let t0 = now();
    sql(
        &t,
        &format!(
            "UPDATE phones SET apns_token='tok', last_seen={0}, created_at={0} WHERE id='{1}'",
            t0 - 5 * DAY,
            p.0
        ),
    );
    sql(&t, "CREATE TRIGGER no_room BEFORE INSERT ON messages WHEN NEW.type='refresh-hint' BEGIN SELECT RAISE(ABORT, 'disk full'); END");
    let s = idle::sweep(&t.app, t0).await;
    assert!(s.warned_phones.is_empty() && t.push.sent.lock().unwrap().is_empty());
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM phones WHERE idle_warned_at IS NOT NULL"
        ),
        0,
        "no warned mark without its push"
    );
    sql(&t, "DROP TRIGGER no_room");
    // long after the warning time of the failed look: warned now, not removed
    let s = idle::sweep(&t.app, t0 + 4 * DAY).await;
    assert_eq!(s.warned_phones, vec![p.0.clone()]);
    assert!(s.removed_phones.is_empty());
    assert_eq!(
        t.push.sent.lock().unwrap()[0].2["type"],
        "idle_warning",
        "the push went out"
    );
}

/// Point 2: an item the relay cannot open is left out of the refresh and named in the log.
#[tokio::test]
async fn a_shared_item_that_cannot_be_opened_is_left_out_and_logged() {
    log();
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    for (path, body) in [
        ("credentials/GOOD", json!({"value": "v-good"})),
        ("credentials/TORN", json!({"value": "v-torn"})),
        ("mcp/tornmcp", json!({"config": {"command": "x"}})),
    ] {
        let (s, v) = t
            .admin_json("PUT", &format!("/admin/api/shared/{path}"), Some(body))
            .await;
        assert_eq!(s, 200, "{v}");
    }
    let (s, v) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/shared/assign/{}", a.id),
            Some(json!({"credentials": ["GOOD", "TORN"], "mcp": ["tornmcp"]})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    sql(
        &t,
        &format!(
            "UPDATE creds SET value=zeroblob(60) WHERE name='TORN'; UPDATE mcp SET config=zeroblob(60);
             INSERT INTO skills(name,version,files) VALUES('tornskill',1,zeroblob(60));
             INSERT INTO assign(ws,kind,name) VALUES('{}','skills','tornskill');",
            a.id
        ),
    );
    let (s, v) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(s, 200);
    assert_eq!(v["credentials"], json!({"GOOD": "v-good"}));
    assert_eq!(v["mcp"], json!({}));
    assert_eq!(v["skills"], json!([]));
    let l = log();
    for name in ["TORN", "tornmcp", "tornskill"] {
        assert!(
            l.lines().any(|x| x.contains(name) && x.contains(&a.id)),
            "{name} is not in the log"
        );
    }
    assert!(!l.contains("v-good"), "no secret in the log");
}

/// Point 3: the hourly purge deletes upload files no row names, once they are older than a day.
#[tokio::test]
async fn the_purge_deletes_old_upload_files_without_a_row() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let r = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", a.token))
        .body(vec![7u8; 100])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let kept = r.json::<Value>().await.unwrap()["blob_id"]
        .as_str()
        .unwrap()
        .to_string();
    let dir = t.dir.path().join("blobs");
    let aged = |name: &str, hours: u64| {
        let f = std::fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(dir.join(name))
            .unwrap();
        f.set_modified(SystemTime::now() - Duration::from_secs(hours * 3600))
            .unwrap();
    };
    aged(&kept, 48);
    aged("b_lost", 25);
    aged("b_lost2.part", 25);
    aged("b_young", 23);
    aged("other", 48);
    spawn_purge(t.app.clone());
    until("the lost files are gone", || {
        !dir.join("b_lost").exists() && !dir.join("b_lost2.part").exists()
    })
    .await;
    for name in [kept.as_str(), "b_young", "other"] {
        assert!(dir.join(name).exists(), "{name} stays");
    }
}

/// Point 4: each clean-up that fails is named in the log.
#[tokio::test]
async fn a_failed_purge_is_logged() {
    log();
    let t = start().await;
    sql(
        &t,
        "DROP TABLE sub_log; DROP TABLE sub_deliveries; DROP TABLE fan_rows;",
    );
    spawn_purge(t.app.clone());
    until("the three clean-ups are in the log", || {
        let l = log();
        ["sub_log", "sub_deliveries", "fan_rows"]
            .iter()
            .all(|x| l.contains(&format!("no such table: {x}")))
    })
    .await;
}

/// Point 5: limits that cannot be read stop the removals; saving both again repairs them.
#[tokio::test]
async fn a_damaged_idle_setting_removes_nothing() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    let t0 = now();
    sql(
        &t,
        &format!(
            "UPDATE phones SET last_seen={0}, created_at={0}, idle_warned_at={1};
             UPDATE workspaces SET last_seen={0}, created_at={0}, idle_warned_at={1};",
            t0 - 60 * DAY,
            t0 - 20 * DAY
        ),
    );
    for bad in [
        "not json",
        "[]",
        r#"{"phone_days":"90","workspace_days":90}"#,
        r#"{"phone_days":90,"workspace_days":0}"#,
    ] {
        sql(
            &t,
            &format!(
                "INSERT OR REPLACE INTO settings(k,v) VALUES('idle_limits',CAST('{bad}' AS BLOB))"
            ),
        );
        let s = idle::sweep(&t.app, t0).await;
        assert!(
            s.removed_phones.is_empty() && s.unlinked_workspaces.is_empty(),
            "{bad}: {s:?}"
        );
    }
    // one limit alone would put the other back to its default unseen
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/idle-limits",
            Some(json!({"phone_days": 50})),
        )
        .await;
    assert_eq!(s, 422);
    let (s, v) = t
        .admin_json(
            "PUT",
            "/admin/api/idle-limits",
            Some(json!({"phone_days": 50, "workspace_days": 90})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    let s = idle::sweep(&t.app, t0).await;
    assert_eq!(s.removed_phones, vec![p.0]);
    assert!(s.unlinked_workspaces.is_empty());
}

/// Point 6: a read error that ends a push round is in the log.
#[tokio::test]
async fn a_read_error_in_a_push_round_is_logged() {
    log();
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/subscribers",
            Some(json!({"name": "Hook", "workspaces": [a.id], "push_url": "https://hooks.example.com/orch"})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let id = v["subscriber"]["id"].as_str().unwrap();
    sql(&t, "ALTER TABLE messages RENAME TO messages_gone");
    subs_push::round(&t.app, id).await;
    assert!(
        log()
            .lines()
            .any(|x| x.contains(id) && x.contains("cannot read")),
        "the read error is not in the log"
    );
}

/// Point 7: removing a shared item that fails midway keeps all of it, and the retry finds it.
#[tokio::test]
async fn removing_a_shared_item_is_all_or_nothing() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let path = "/admin/api/shared/credentials/BANK";
    let (s, _) = t
        .admin_json("PUT", path, Some(json!({"value": "v-bank"})))
        .await;
    assert_eq!(s, 200);
    let (s, _) = t
        .admin_json(
            "PUT",
            &format!("/admin/api/shared/assign/{}", a.id),
            Some(json!({"credentials": ["BANK"]})),
        )
        .await;
    assert_eq!(s, 200);
    sql(
        &t,
        "CREATE TRIGGER no_room BEFORE DELETE ON assign BEGIN SELECT RAISE(ABORT, 'disk full'); END",
    );
    assert_eq!(t.admin_json("DELETE", path, None).await.0, 500);
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM creds WHERE name='BANK'"),
        1,
        "the item is still there"
    );
    sql(&t, "DROP TRIGGER no_room; DELETE FROM messages;");
    assert_eq!(t.admin_json("DELETE", path, None).await.0, 204);
    assert_eq!(count(&t, "SELECT COUNT(*) FROM assign"), 0);
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM messages WHERE type='refresh-hint'"
        ),
        1,
        "the workspace is told"
    );
}

/// Point 9: the month's use comes back only when the service surely made nothing.
#[tokio::test]
async fn read_aloud_use_is_kept_when_the_text_was_sent() {
    use axum::{http::StatusCode, routing::post, Router};
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    orch_relay::transcribe::set_key(
        &t.app.db.lock().unwrap(),
        &t.app.key,
        "dg_secret_key_ABCD1234",
    )
    .unwrap();
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://{}", l.local_addr().unwrap());
    let app = Router::new()
        .route(
            "/refuse/v1/speak",
            post(|| async { StatusCode::BAD_REQUEST }),
        )
        .route("/empty/v1/speak", post(|| async { StatusCode::OK }));
    tokio::spawn(async move { axum::serve(l, app).await.unwrap() });
    // a service that takes the text and hangs up without an answer
    let cut = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let cut_base = format!("http://{}", cut.local_addr().unwrap());
    tokio::spawn(async move {
        use tokio::io::AsyncReadExt;
        loop {
            let (mut s, _) = cut.accept().await.unwrap();
            let _ = s.read(&mut [0u8; 4096]).await;
        }
    });
    for (url, charged) in [
        ("http://127.0.0.1:1".to_string(), false),
        (format!("{base}/refuse"), false),
        (format!("{base}/empty"), true),
        (cut_base, true),
    ] {
        sql(&t, "UPDATE phone_settings SET tts_used_usd=0");
        *t.app.speaker.lock().unwrap() = Arc::new(Aura::new(&url));
        let id = mid();
        let m = json!({"schema": "orch.msg/1", "id": id, "from": a.id, "to": p.0, "type": "text",
            "created_at": "2026-11-04T10:00:00Z", "body": {"text": "Hi.", "speak": {"lang": "en"}}});
        store::insert_message(&t.app.db.lock().unwrap(), &t.app.key, &m, "d").unwrap();
        let e = speech::generate(
            &t.app,
            &p.0,
            std::slice::from_ref(&a.id),
            &Settings {
                speak: "auto".into(),
                tts_cap_usd: 10.0,
            },
            &id,
            None,
        )
        .await
        .unwrap_err();
        assert_eq!(e.code, "tts_failed");
        let used = speech::used_usd_month(&t.app.db.lock().unwrap(), &p.0, now());
        assert_eq!(used > 0.0, charged, "{url}: {used}");
    }
}
