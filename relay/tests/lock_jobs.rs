//! ORCH-3730: long jobs no longer hold the one database lock in one piece: the purge goes in batches, an ack list
//! is bounded and written at once, a phone's reach is one lookup, the partner log file says when it was cut.
mod common;
use common::*;
use serde_json::json;

fn count(t: &T, q: &str) -> i64 {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row(q, [], |r| r.get(0))
        .unwrap()
}

#[tokio::test]
async fn old_messages_are_purged_in_batches() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    let (s, v) = t.send(&a, &b.id, "text", json!({"text": "hi"})).await;
    assert_eq!(s, 201, "{v}");
    let n = orch_relay::store::PURGE_BATCH + 100;
    {
        let c = t.app.db.lock().unwrap();
        c.execute(
            &format!(
                "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<{n})
                 INSERT INTO messages(id,from_addr,to_addr,type,created_at,ticket,reply_to,blob_id,digest,payload,stored_at)
                 SELECT printf('m_old%011d', i),from_addr,to_addr,type,created_at,ticket,reply_to,blob_id,digest,payload,1
                 FROM n, (SELECT * FROM messages WHERE type='text' LIMIT 1)"
            ),
            [],
        )
        .unwrap();
    }
    let now = orch_relay::util::now();
    let first = orch_relay::store::purge_batch(&t.app.db.lock().unwrap(), &t.app.key, now).unwrap();
    assert_eq!(first, orch_relay::store::PURGE_BATCH, "one batch at a time");
    let second =
        orch_relay::store::purge_batch(&t.app.db.lock().unwrap(), &t.app.key, now).unwrap();
    assert_eq!(second, 100);
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE id LIKE 'm_old%'"),
        0
    );
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE type='text'"),
        1,
        "the new message stays"
    );
}

/// `n` old messages and `n` old files, one purge of them while a workspace keeps asking: what the purge did and the
/// slowest request meanwhile.
async fn purge_round(
    t: &T,
    a: &Ws,
    b: &Ws,
    n: usize,
) -> (orch_relay::PurgeRun, std::time::Duration) {
    let blobs = t.dir.path().join("blobs");
    {
        let c = t.app.db.lock().unwrap();
        c.execute_batch(&format!(
            "BEGIN;
             DROP TABLE IF EXISTS temp.n; CREATE TEMP TABLE n AS WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<{n}) SELECT i FROM n;
             INSERT INTO messages(id,from_addr,to_addr,type,created_at,ticket,reply_to,blob_id,digest,payload,stored_at)
               SELECT printf('m_old%011d', i),from_addr,to_addr,type,created_at,ticket,reply_to,blob_id,digest,payload,1
               FROM n, (SELECT * FROM messages WHERE type='text' LIMIT 1);
             INSERT INTO view_blobs(blob_id,msg_id) SELECT printf('b_view%010d', i), printf('m_old%011d', i) FROM n;
             INSERT INTO fan_rows(seq,ws,inbox,dev,sub) SELECT seq, '{}', 1, 0, 0 FROM messages WHERE id LIKE 'm_old%';
             INSERT INTO blobs(id,uploader,size,sha256,created_at) SELECT printf('b_old%011d', i), '{}', 1, 'x', 1 FROM n;
             COMMIT;",
            b.id, a.id
        ))
        .unwrap();
    }
    for i in 1..=n {
        std::fs::write(blobs.join(format!("b_old{i:011}")), b"x").unwrap();
    }
    // a workspace keeps asking while the purge runs: its calls get in between the pieces
    let (asked, stop) = (
        std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0)),
        std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false)),
    );
    let asker = {
        let (asked, stop, http, base) =
            (asked.clone(), stop.clone(), t.http.clone(), t.base.clone());
        let (id, token) = (a.id.clone(), a.token.clone());
        tokio::spawn(async move {
            let mut slowest = std::time::Duration::ZERO;
            while !stop.load(std::sync::atomic::Ordering::SeqCst) {
                let at = std::time::Instant::now();
                let r = http
                    .get(format!("{base}/v1/inbox"))
                    .header("x-orch-workspace", &id)
                    .bearer_auth(&token)
                    .send()
                    .await
                    .unwrap();
                assert_eq!(r.status(), 200);
                slowest = slowest.max(at.elapsed());
                asked.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            }
            slowest
        })
    };
    let app = t.app.clone();
    let run = tokio::task::spawn_blocking(move || {
        orch_relay::purge_run(
            &app,
            orch_relay::util::now(),
            std::time::Duration::from_millis(2),
        )
    })
    .await
    .unwrap();
    stop.store(true, std::sync::atomic::Ordering::SeqCst);
    let slowest = asker.await.unwrap();
    eprintln!("purge: {run:?}; slowest request meanwhile {slowest:?}");
    assert_eq!((run.messages, run.blobs), (n, n), "{run:?}");
    assert!(
        run.holds >= 2 * n / orch_relay::store::PURGE_BATCH,
        "in batches: {run:?}"
    );
    assert!(
        asked.load(std::sync::atomic::Ordering::SeqCst) >= 10,
        "requests were answered while the purge ran"
    );
    (run, slowest)
}

/// ORCH-5031: a purge of 10,000 old messages and 10,000 old files, each with its side rows, never holds the
/// database lock in one piece: every hold stays under the set time, and a request gets its turn in between.
/// The time is the computer's too: on a busy CI machine one piece now and then took far longer (24 Dec: 359 and
/// 941 ms, the next run was fine). So a round over the time is measured again, at most ROUNDS times; a piece that is too
/// long by itself is too long in every round.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_purge_of_10000_rows_never_holds_the_lock_for_long() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    let (s, v) = t.send(&a, &b.id, "text", json!({"text": "hi"})).await;
    assert_eq!(s, 201, "{v}");
    const ROUNDS: usize = 4;
    let n = 10_000;
    let blobs = t.dir.path().join("blobs");
    std::fs::create_dir_all(&blobs).unwrap();
    let mut rounds = 0;
    loop {
        rounds += 1;
        let (run, slowest) = purge_round(&t, &a, &b, n).await;
        let quiet = run.longest_hold < orch_relay::PURGE_HOLD_WARN
            && slowest < 4 * orch_relay::PURGE_HOLD_WARN;
        if quiet {
            break;
        }
        assert!(
            rounds < ROUNDS,
            "no piece holds the lock for long, no request waits for the whole purge: {slowest:?} ({run:?})"
        );
    }
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE type='text'"),
        1,
        "the new message stays"
    );
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE type<>'text'"),
        (rounds * n / orch_relay::store::PURGE_BATCH) as i64,
        "the sender is told once per batch that they were never picked up (ORCH-4802)"
    );
    for q in [
        "SELECT COUNT(*) FROM blobs",
        "SELECT COUNT(*) FROM view_blobs",
        "SELECT COUNT(*) FROM fan_rows WHERE seq NOT IN (SELECT seq FROM messages)",
    ] {
        assert_eq!(count(&t, q), 0, "{q}");
    }
    assert_eq!(
        std::fs::read_dir(&blobs).unwrap().count(),
        0,
        "the files went too"
    );
}

fn seen(t: &T, id: &str) -> i64 {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT last_seen FROM workspaces WHERE id=?1", [id], |r| {
            r.get(0)
        })
        .unwrap()
}

fn set_seen(t: &T, id: &str, at: i64) {
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET last_seen=?2 WHERE id=?1",
            rusqlite::params![id, at],
        )
        .unwrap();
}

/// ORCH-5031: a workspace's calls write its `last_seen` at most once a minute; a waiting inbox call that wakes up
/// for other workspaces' messages writes nothing. A new version is still written at once.
#[tokio::test]
async fn a_waiting_inbox_call_writes_last_seen_at_most_once_a_minute() {
    let t = start().await;
    let (a, b, w) = (
        t.add_ws("A").await,
        t.add_ws("B").await,
        t.add_ws("W").await,
    );
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    let now = orch_relay::util::now();
    // a call marks a workspace never seen, or seen a minute ago or longer
    assert!(t.inbox(&w).await.is_empty());
    assert!(seen(&t, &w.id) >= now);
    set_seen(&t, &w.id, now - orch_relay::auth::SEEN_EVERY_SECS - 1);
    assert!(t.inbox(&w).await.is_empty());
    assert!(seen(&t, &w.id) >= now, "a minute old: written again");

    // W waits; three messages for B wake it three times, and none of the wake-ups writes
    let recent = now - 10;
    set_seen(&t, &w.id, recent);
    let waiting = {
        let (http, base, id, token) = (
            t.http.clone(),
            t.base.clone(),
            w.id.clone(),
            w.token.clone(),
        );
        tokio::spawn(async move {
            http.get(format!("{base}/v1/inbox?wait=2"))
                .header("x-orch-workspace", &id)
                .bearer_auth(&token)
                .send()
                .await
                .unwrap()
                .status()
        })
    };
    for i in 0..3 {
        tokio::time::sleep(std::time::Duration::from_millis(200)).await;
        let (s, v) = t
            .send(&a, &b.id, "text", json!({"text": format!("hi {i}")}))
            .await;
        assert_eq!(s, 201, "{v}");
    }
    assert_eq!(waiting.await.unwrap(), 200);
    assert_eq!(seen(&t, &w.id), recent, "no write within the minute");
    assert!(seen(&t, &a.id) >= now, "the sender is marked once");

    // what says something new is written at once: a new version
    let r = t
        .http
        .get(format!("{}/v1/inbox", t.base))
        .header("x-orch-workspace", &w.id)
        .header("x-orch-version", "99")
        .bearer_auth(&w.token)
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    assert!(
        seen(&t, &w.id) >= now,
        "a new version is written with the mark"
    );
    let v: String = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT orch_version FROM workspaces WHERE id=?1",
            [&w.id],
            |r| r.get(0),
        )
        .unwrap();
    assert_eq!(v, "99");
}

#[tokio::test]
async fn an_ack_list_is_bounded() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let ids: Vec<String> = (0..orch_relay::api::MAX_ACK + 1).map(|_| mid()).collect();
    let (s, v) = t
        .call(&a, "POST", "/v1/inbox/ack", Some(json!({ "ids": ids })))
        .await;
    assert_eq!(s, 422, "{v}");
    let (s, _) = t
        .call(
            &a,
            "POST",
            "/v1/inbox/ack",
            Some(json!({"ids": &ids[..orch_relay::api::MAX_ACK]})),
        )
        .await;
    assert_eq!(s, 204);
}

#[tokio::test]
async fn a_phone_reaches_only_its_own_workspaces() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    let p = t.pair_phone(&[&a]).await;
    let reach = |ws: &str| orch_relay::store::phone_reaches(&t.app.db.lock().unwrap(), &p.0, ws);
    assert!(reach(&a.id));
    assert!(!reach(&b.id));
    assert!(!orch_relay::store::phone_reaches(
        &t.app.db.lock().unwrap(),
        "ph_unknown000",
        &a.id
    ));
    // signed out: no reach
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE phones SET token_hash=NULL", [])
        .unwrap();
    assert!(!reach(&a.id));
}

#[tokio::test]
async fn a_cut_partner_log_file_says_so() {
    let t = start().await;
    let get = || async {
        t.http
            .get(format!("{}/admin/api/partners/log.csv", t.admin))
            .header("X-Orch-Admin", ADMIN)
            .send()
            .await
            .unwrap()
            .text()
            .await
            .unwrap()
    };
    assert!(!get().await.contains("Only the newest"));
    {
        let c = t.app.db.lock().unwrap();
        c.execute(
            &format!(
                "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<{})
                 INSERT INTO fed_log(at, dir, type, result, why) SELECT {}, 'admin', 'invite', 'ok', '' FROM n",
                orch_relay::partners::LOG_CSV_MAX + 1,
                orch_relay::util::now()
            ),
            [],
        )
        .unwrap();
    }
    let csv = get().await;
    assert!(
        csv.trim_end()
            .ends_with("\"Only the newest 100000 lines are in this file.\""),
        "{}",
        &csv[csv.len().saturating_sub(200)..]
    );
}
