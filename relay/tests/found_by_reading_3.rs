//! Bugs found by reading the relay server a third time (messages, phones, store), one test each. Every test here
//! fails on the code before its fix.
mod common;
use common::*;
use serde_json::{json, Value};

fn count(t: &T, sql: &str, arg: &str) -> i64 {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row(sql, [arg], |r| r.get(0))
        .unwrap()
}

/// What the idle sweep does to a silent workspace (idle.rs `sweep_db`): the access key stops, `unlinked_at` is set.
fn unlink(t: &T, ws: &str) {
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET token_hash='', unlinked_at=?2, idle_warned_at=NULL WHERE id=?1",
            rusqlite::params![ws, orch_relay::util::now()],
        )
        .unwrap();
}

async fn question(t: &T, w: &Ws) -> String {
    let id = mid();
    let m = json!({"schema": "orch.msg/1", "id": id, "from": w.id, "to": "phones", "type": "question",
        "created_at": "2026-11-06T09:41:00Z", "ticket": "t_7k3f9q", "key": "DM1-12",
        "body": {"question_id": "q1", "text": "Other or ask the bank?", "options": ["Other", "Ask the bank"]}});
    let (s, v) = t.call(w, "POST", "/v1/messages", Some(m)).await;
    assert_eq!(s, 201, "{v}");
    id
}

/// ORCH-2798: nothing is stored for an unlinked workspace. A workspace, a phone and a device are refused when they
/// answer its question; a message feed that may answer was not, and its answer was stored for a workspace that
/// cannot read it (the feed's own event list even called the question answerable).
#[tokio::test]
async fn a_message_feed_cannot_answer_the_question_of_an_unlinked_workspace() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/subscribers",
            Some(json!({"name": "Night monitor", "workspaces": [a.id], "can_answer": true})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let token = v["token"].as_str().unwrap().to_string();
    let q = question(&t, &a).await;
    unlink(&t, &a.id);

    let r = t
        .http
        .post(format!("{}/v1/sub/{token}/answer", t.base))
        .json(&json!({"question_id": q, "answer": "Other"}))
        .send()
        .await
        .unwrap();
    let s = r.status().as_u16();
    let v: Value = r.json().await.unwrap_or(Value::Null);
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")), "{v}");
    let words = v["message"].as_str().unwrap_or("");
    assert!(
        words.contains("Alpha") && words.contains("unlinked"),
        "{words}"
    );
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM messages WHERE type='answer' AND reply_to=?1",
            &q
        ),
        0,
        "nothing is stored for an unlinked workspace"
    );

    let r = t
        .http
        .get(format!("{}/v1/sub/{token}/events", t.base))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 200);
    let v: Value = r.json().await.unwrap();
    let qe = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|e| e["type"] == "question")
        .unwrap_or_else(|| panic!("the question is still listed: {v}"));
    assert_eq!(
        qe["answerable"], false,
        "a question of an unlinked workspace takes no answer: {qe}"
    );
}

/// ORCH-4504: a phone reaches what its person may; the admin gives access on People, and there is no list of
/// workspaces to tick for a phone any more. The refusal of a text to a phone that does not reach the sender still
/// sent the admin to "open Phones and tick <workspace>". And when the workspace was taken off the phone's list (by
/// the phone or by the workspace), a right changes nothing: the drop stays until the phone is removed and paired
/// again.
#[tokio::test]
async fn the_refusal_for_a_phone_that_does_not_reach_the_sender_names_a_step_that_exists() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let b = t.add_ws("Beta").await;
    // the phone's person has a right on Beta only
    let p = t.pair_phone(&[&b]).await;
    let (s, v) = t.send(&a, &p.0, "text", json!({"text": "hi"})).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")), "{v}");
    let words = v["message"].as_str().unwrap_or("").to_string();
    assert!(
        words.contains(&p.0) && words.contains("is not paired with Alpha"),
        "{words}"
    );
    assert!(
        !words.contains("tick"),
        "the relay admin has no tick for a phone's workspaces: {words}"
    );
    assert!(
        words.contains("open People") && words.contains("a right on Alpha"),
        "{words}"
    );
    assert!(words.contains("`orch relay refresh`"), "{words}");

    // Beta takes itself off the phone's list: the person still has the right, so People is not the step
    let (s, v) = t
        .call(&b, "DELETE", &format!("/v1/phones/{}", p.0), None)
        .await;
    assert_eq!(s, 204, "{v}");
    let (s, v) = t.send(&b, &p.0, "text", json!({"text": "hi"})).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")), "{v}");
    let words = v["message"].as_str().unwrap_or("").to_string();
    assert!(
        !words.contains("tick") && !words.contains("open People"),
        "{words}"
    );
    assert!(
        words.contains("Beta was taken off") && words.contains("pair it again"),
        "{words}"
    );

    // a browser signed in to the web app (kind "web") has no code to pair with: its person signs in again
    t.app
        .db
        .lock()
        .unwrap()
        .execute("UPDATE phones SET kind='web' WHERE id=?1", [&p.0])
        .unwrap();
    let (s, v) = t.send(&b, &p.0, "text", json!({"text": "hi"})).await;
    assert_eq!((s, v["error"].as_str()), (403, Some("not_allowed")), "{v}");
    let words = v["message"].as_str().unwrap_or("").to_string();
    assert!(
        words.contains("The browser") && words.contains("sign in again"),
        "{words}"
    );
    assert!(!words.contains("pair it again"), "{words}");
}

/// A removed phone or browser goes "with everything that is only its own" (idle.rs `remove_phone`). What it told
/// the relay it reads (`msg_caps`), its read marks and its retry ids stayed for good: a phone id is never used
/// again, so nothing ever read or deleted them.
#[tokio::test]
async fn a_removed_phone_leaves_no_rows_of_its_own() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    let keep = t.pair_phone(&[&a]).await;
    for d in [&p, &keep] {
        // what it reads
        let (s, v) = t
            .phone(
                d,
                "PATCH",
                "/v1/phone/settings",
                Some(json!({"msg": {"versions": [1, 2]}})),
            )
            .await;
        assert_eq!(s, 200, "{v}");
        // a text with its retry id
        let (s, v) = t
            .phone(
                d,
                "POST",
                "/v1/phone/send",
                Some(json!({"to": a.id, "text": "hello",
                    "client_id": "11111111-1111-4111-8111-111111111111"})),
            )
            .await;
        assert_eq!(s, 201, "{v}");
        // a read mark as feed.rs `move_mark` writes it for a device (reader = the device's person, `human:<id>`)
        t.app
            .db
            .lock()
            .unwrap()
            .execute(
                "INSERT INTO read_marks(reader,chat,read_up_to,at) VALUES(?1,'ch_test',3,1)",
                [format!("human:{}", d.0)],
            )
            .unwrap();
    }
    let rows = |id: &str| {
        (
            count(&t, "SELECT COUNT(*) FROM msg_caps WHERE addr=?1", id),
            count(
                &t,
                "SELECT COUNT(*) FROM read_marks WHERE reader='human:' || ?1",
                id,
            ),
            count(
                &t,
                "SELECT COUNT(*) FROM phone_client_ids WHERE phone=?1",
                id,
            ),
        )
    };
    assert_eq!(rows(&p.0), (1, 1, 1));

    let (s, v) = t
        .admin_json("DELETE", &format!("/admin/api/phones/{}", p.0), None)
        .await;
    assert_eq!(s, 204, "{v}");
    assert_eq!(
        rows(&p.0),
        (0, 0, 0),
        "(what it reads, read marks, retry ids) of the removed phone"
    );
    assert_eq!(rows(&keep.0), (1, 1, 1), "another phone keeps its own");
}
