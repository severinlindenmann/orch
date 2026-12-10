//! ORCH-3731: small relay bugs, one test each (the setup race is in signin.rs, the subscriber cursor in subs.rs).
mod common;
use common::*;
use serde_json::json;

async fn question(t: &T, from: &Ws, qid: &str) -> String {
    let m = json!({"schema": "orch.msg/1", "id": mid(), "from": from.id, "to": "phones", "type": "question", "ticket": "t_7k3f9q",
        "created_at": "2026-11-04T10:00:00Z", "body": {"question_id": qid, "text": "Which?", "options": ["DATE", "TIMESTAMP"], "recommended": null}});
    let (s, v) = t.call(from, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    v["id"].as_str().unwrap().to_string()
}

/// 14: a request that panics while it holds the database lock does not leave every later request at 500.
#[tokio::test]
async fn a_panic_under_the_database_lock_does_not_stop_the_relay() {
    let t = start().await;
    let app = t.app.clone();
    let r = std::thread::spawn(move || {
        let c = app.db.lock().unwrap();
        // a manual savepoint left open by the panic is undone on recovery
        c.execute_batch("SAVEPOINT half; DELETE FROM workspaces")
            .unwrap();
        panic!("a bug under the lock");
    })
    .join();
    assert!(r.is_err());
    assert!(
        t.app.db.lock().unwrap().is_autocommit(),
        "no write left open"
    );
    let a = t.add_ws("A").await;
    let (s, _) = t.call(&a, "GET", "/v1/whoami", None).await;
    assert_eq!(s, 200);
}

/// 6: workspace names are one line of plain text, also when edited, and at most 80 characters.
#[tokio::test]
async fn workspace_names_are_checked_on_add_and_edit() {
    let t = start().await;
    for bad in ["Two\nlines", "Bidi\u{202e}name", "Ctrl\u{0007}"] {
        let (s, v) = t
            .admin_json("POST", "/admin/api/workspaces", Some(json!({"name": bad})))
            .await;
        assert_eq!(s, 422, "{bad:?}: {v}");
    }
    let a = t.add_ws("A").await;
    let path = format!("/admin/api/workspaces/{}", a.id);
    for bad in ["x".repeat(81), "New\nline".into(), " ".into()] {
        let (s, v) = t
            .admin_json("PATCH", &path, Some(json!({"name": bad})))
            .await;
        assert_eq!(s, 422, "{bad:?}: {v}");
    }
    let (s, v) = t
        .admin_json("PATCH", &path, Some(json!({"name": "  Finance  "})))
        .await;
    assert_eq!(s, 200, "{v}");
}

/// 7: a cursor that does not read is refused, never taken for the newest page.
#[tokio::test]
async fn a_bad_phone_cursor_is_refused() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    for path in ["/v1/phone/messages", "/v1/phone/questions"] {
        let (s, v) = t
            .phone(&p, "GET", &format!("{path}?after=not-a-cursor"), None)
            .await;
        assert_eq!(s, 422, "{path}: {v}");
        let (s, _) = t.phone(&p, "GET", &format!("{path}?after="), None).await;
        assert_eq!(s, 200, "an empty cursor is the first page");
    }
}

/// 9: when the pairing cannot be finished, the code is not spent (the phone can try again).
#[tokio::test]
async fn a_pairing_that_fails_leaves_the_code_usable() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/phones",
            Some(json!({"name": "P", "workspaces": [a.id]})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let code = v["link"]
        .as_str()
        .unwrap()
        .split("code=")
        .nth(1)
        .unwrap()
        .to_string();
    // the refresh hint for its workspace fails (a full disk)
    t.app
        .db
        .lock()
        .unwrap()
        .execute_batch("CREATE TRIGGER no_room BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'disk full'); END")
        .unwrap();
    let pair = || async {
        t.http
            .post(format!("{}/v1/phone/pair", t.base))
            .json(&json!({"code": code, "name": "P"}))
            .send()
            .await
            .unwrap()
            .status()
            .as_u16()
    };
    assert_eq!(pair().await, 500);
    t.app
        .db
        .lock()
        .unwrap()
        .execute_batch("DROP TRIGGER no_room")
        .unwrap();
    assert_eq!(pair().await, 201, "the code still works");
}

/// 10: the same answer sent again by the same phone without a client_id is a duplicate, not 409.
#[tokio::test]
async fn a_retried_answer_without_client_id_is_a_duplicate() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let p = t.pair_phone(&[&a]).await;
    let qid = question(&t, &a, "q1").await;
    let body = json!({"question_message_id": qid, "answer": "DATE"});
    let (s, first) = t
        .phone(&p, "POST", "/v1/phone/answer", Some(body.clone()))
        .await;
    assert_eq!(s, 201, "{first}");
    let (s, again) = t.phone(&p, "POST", "/v1/phone/answer", Some(body)).await;
    assert_eq!(
        (s, again["duplicate"].as_bool()),
        (200, Some(true)),
        "{again}"
    );
    assert_eq!(again["id"], first["id"]);
    // another answer is still refused
    let (s, other) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/answer",
            Some(json!({"question_message_id": qid, "answer": "TIMESTAMP"})),
        )
        .await;
    assert_eq!(s, 409, "{other}");
}

/// 11: an old upload a newer message still names stays when the purge runs.
#[tokio::test]
async fn the_purge_keeps_an_old_file_a_newer_message_names() {
    let t = start().await;
    let (a, b) = (t.add_ws("A").await, t.add_ws("B").await);
    t.rules(json!([rule(&a, &b, [true, true, false, false])]))
        .await;
    let (s, up) = t.call(&a, "POST", "/v1/blobs", None).await;
    assert_eq!(s, 201, "{up}");
    let blob = up["blob_id"].as_str().unwrap().to_string();
    let (s, v) = t
        .send(
            &a,
            &b.id,
            "file",
            json!({"blob_id": blob, "name": "x.pdf", "size": up["size"], "sha256": up["sha256"]}),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    {
        let c = t.app.db.lock().unwrap();
        c.execute("UPDATE blobs SET created_at=1 WHERE id=?1", [&blob])
            .unwrap();
        orch_relay::store::purge(&c, t.dir.path(), orch_relay::util::now()).unwrap();
    }
    let n: i64 = t
        .app
        .db
        .lock()
        .unwrap()
        .query_row("SELECT COUNT(*) FROM blobs WHERE id=?1", [&blob], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(n, 1, "still named by a stored message");
}

/// 12: a used once-webhook answers 410 and uses up nothing of its budget.
#[tokio::test]
async fn a_used_once_webhook_answers_gone_and_is_not_counted() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let (s, v) = t
        .call(
            &a,
            "POST",
            "/v1/webhooks",
            Some(json!({"mode": "once", "ticket": "t_7k3f9q"})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let url = format!(
        "{}{}",
        t.base,
        v["url"]
            .as_str()
            .unwrap()
            .strip_prefix("https://relay.test")
            .unwrap()
    );
    assert_eq!(
        t.http.post(&url).body("{}").send().await.unwrap().status(),
        202
    );
    // far more calls than the per-minute limit: each one says "used", never "too many"
    for _ in 0..70 {
        assert_eq!(
            t.http.post(&url).body("{}").send().await.unwrap().status(),
            410
        );
    }
}
