//! ORCH-3729: a write that fails halfway leaves nothing half done (R8.2). A failing statement is planted with a
//! SQLite trigger, the stand-in for a full disk.
mod common;
use common::*;
use serde_json::{json, Value};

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

#[tokio::test]
async fn a_v2_message_whose_index_fails_is_not_kept_and_its_retry_goes_through() {
    let t = start().await;
    let (a, b) = (t.add_ws("Management").await, t.add_ws("Orch Dev").await);
    t.rules(json!([rule(&a, &b, [true, false, false, false])]))
        .await;
    let (s, v) = t
        .call(&b, "PATCH", "/v1/me", Some(json!({"msg": {"versions": [1, 2],
            "actions": ["message", "files", "request", "open_chat", "make_ticket", "start_ticket"]}})))
        .await;
    assert_eq!(s, 200, "{v}");
    let m = json!({"schema": "orch.msg/2", "id": mid(), "from": a.id, "to": b.id, "chat": "c_secondserver0001",
        "created_at": "2026-11-30T09:00:00Z", "kind": "message", "subtype": "note", "summary": "Plan is ready"});
    // the index step (it sets the row's chat columns) fails once
    sql(
        &t,
        "CREATE TRIGGER no_room BEFORE UPDATE OF chat ON messages BEGIN SELECT RAISE(ABORT, 'disk full'); END",
    );
    let (s, _) = t.call(&a, "POST", "/v1/messages", Some(m.clone())).await;
    assert_eq!(s, 500);
    let id = m["id"].as_str().unwrap();
    assert_eq!(
        count(
            &t,
            &format!("SELECT COUNT(*) FROM messages WHERE id='{id}'")
        ),
        0,
        "no row without its index"
    );
    sql(&t, "DROP TRIGGER no_room");
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(m.clone())).await;
    assert_eq!(
        s, 201,
        "the retry is stored, not taken for a duplicate: {v}"
    );
    assert!(t.inbox(&b).await.iter().any(|x| x["id"] == m["id"]));
}

#[tokio::test]
async fn rules_are_replaced_in_one_go_and_a_wrong_type_is_refused() {
    let t = start().await;
    let (a, b, c) = (
        t.add_ws("A").await,
        t.add_ws("B").await,
        t.add_ws("C").await,
    );
    t.rules(json!([rule(&a, &b, [true, true, false, false])]))
        .await;
    let before = t.admin_json("GET", "/admin/api/rules", None).await.1;
    // "true" as a string is not read as off
    let (s, v) = t
        .admin_json(
            "PUT",
            "/admin/api/rules",
            Some(json!({"rules": [{"from": a.id, "to": b.id, "text": "true"}]})),
        )
        .await;
    assert_eq!(s, 422, "{v}");
    // a failure on the second new rule keeps the old list whole
    sql(
        &t,
        &format!("CREATE TRIGGER no_room BEFORE INSERT ON rules WHEN NEW.from_id='{}' BEGIN SELECT RAISE(ABORT, 'disk full'); END", c.id),
    );
    let (s, _) = t
        .admin_json(
            "PUT",
            "/admin/api/rules",
            Some(json!({"rules": [rule(&a, &b, [true, false, false, false]), rule(&c, &a, [true, false, false, false])]})),
        )
        .await;
    assert_eq!(s, 500);
    assert_eq!(
        t.admin_json("GET", "/admin/api/rules", None).await.1,
        before
    );
}

#[tokio::test]
async fn an_assignment_of_the_wrong_type_takes_nothing_away() {
    let t = start().await;
    let b = t.add_ws("B").await;
    let (s, v) = t
        .admin_json(
            "PUT",
            "/admin/api/shared/credentials/BANK",
            Some(json!({"value": "v-bank"})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    let path = format!("/admin/api/shared/assign/{}", b.id);
    let (s, v) = t
        .admin_json("PUT", &path, Some(json!({"credentials": ["BANK"]})))
        .await;
    assert_eq!(s, 200, "{v}");
    let had = count(
        &t,
        &format!("SELECT COUNT(*) FROM assign WHERE ws='{}'", b.id),
    );
    assert_eq!(had, 1);
    for bad in [
        json!({"credentials": "BANK"}),
        json!({"skills": "x"}),
        json!({"credentials": [1]}),
    ] {
        let (s, v) = t.admin_json("PUT", &path, Some(bad)).await;
        assert_eq!(s, 422, "{v}");
    }
    // a failure midway keeps the old list
    sql(
        &t,
        "CREATE TRIGGER no_room BEFORE INSERT ON assign BEGIN SELECT RAISE(ABORT, 'disk full'); END",
    );
    let (s, _) = t
        .admin_json("PUT", &path, Some(json!({"credentials": ["BANK"]})))
        .await;
    assert_eq!(s, 500);
    assert_eq!(
        count(
            &t,
            &format!("SELECT COUNT(*) FROM assign WHERE ws='{}'", b.id)
        ),
        had
    );
}

#[tokio::test]
async fn an_upload_whose_row_cannot_be_stored_leaves_no_file() {
    let t = start().await;
    let a = t.add_ws("A").await;
    let files = || {
        std::fs::read_dir(t.dir.path().join("blobs"))
            .map(|d| d.count())
            .unwrap_or(0)
    };
    let before = files();
    sql(
        &t,
        "CREATE TRIGGER no_room BEFORE INSERT ON blobs BEGIN SELECT RAISE(ABORT, 'disk full'); END",
    );
    let r = t
        .http
        .post(format!("{}/v1/blobs", t.base))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", a.token))
        .body(vec![7u8; 1000])
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 500);
    assert_eq!(files(), before, "no file without its row");
    sql(&t, "DROP TRIGGER no_room");
    let (s, v): (u16, Value) = t.call(&a, "POST", "/v1/blobs", None).await;
    assert_eq!(s, 201, "{v}");
}

/// ORCH-5032: a restart between the file and its row leaves a file only the sweep finds.
#[tokio::test]
async fn an_old_file_without_a_row_is_removed_and_the_others_stay() {
    let t = start().await;
    let data = t.app.cfg.data_dir.clone();
    let (blobs, mac) = (data.join("blobs"), data.join("mac-blobs"));
    std::fs::create_dir_all(&mac).unwrap();
    for f in [
        blobs.join("b_kept"),
        blobs.join("b_gone"),
        blobs.join("b_half.part"),
        mac.join("mb_kept"),
        mac.join("mb_gone"),
    ] {
        std::fs::write(f, b"sealed").unwrap();
    }
    std::fs::create_dir(blobs.join("a_folder")).unwrap();
    sql(
        &t,
        "INSERT INTO blobs(id,uploader,size,sha256,created_at) VALUES('b_kept','w',6,'x',0)",
    );
    sql(
        &t,
        "INSERT INTO mac_blobs(id,uploader,size,sha256,created_at) VALUES('mb_kept','w',6,'x',0)",
    );
    let now = std::time::SystemTime::now();
    // just written: an upload may be about to store the row
    assert_eq!(orch_relay::sweep_leftover_files(&t.app, now), (0, 0));
    let later = now + std::time::Duration::from_secs(25 * 3600);
    assert_eq!(orch_relay::sweep_leftover_files(&t.app, later), (3, 18));
    assert!(blobs.join("b_kept").exists() && mac.join("mb_kept").exists());
    assert!(blobs.join("a_folder").exists());
    for f in [
        blobs.join("b_gone"),
        blobs.join("b_half.part"),
        mac.join("mb_gone"),
    ] {
        assert!(!f.exists(), "{f:?}");
    }
}
