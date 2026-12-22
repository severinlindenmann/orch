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
