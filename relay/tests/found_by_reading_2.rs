//! Relay bugs found by reading the server code, second round (messages, phones, store): one test each.
mod common;
use common::*;
use orch_relay::fanout::ms_chat_id;
use orch_relay::idle;
use orch_relay::util::now;
use serde_json::{json, Value};

const AT: &str = "2026-12-23T09:00:00Z";
const TICKET: &str = "t_nm391q";

fn count(t: &T, sql: &str, p: &str) -> i64 {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row(sql, [p], |r| r.get(0))
        .unwrap()
}

/// What the idle sweep does to a workspace that stayed silent past its limit (idle::sweep_db).
fn unlink(t: &T, ws: &Ws) {
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET token_hash='', unlinked_at=?2, idle_warned_at=NULL WHERE id=?1",
            rusqlite::params![ws.id, now()],
        )
        .unwrap();
    assert!(idle::unlinked(&t.app.db.lock().unwrap(), &ws.id));
}

fn v2(from: &Ws, to: &str, chat: &str, extra: Value) -> Value {
    let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": from.id, "to": to, "chat": chat,
        "created_at": AT, "kind": "message", "subtype": "note", "summary": "Hello"});
    for (k, v) in extra.as_object().unwrap() {
        m[k] = v.clone();
    }
    m
}

async fn post(t: &T, w: &Ws, m: &Value) -> (u16, Value) {
    t.call(w, "POST", "/v1/messages", Some(m.clone())).await
}

async fn put_chat(t: &T, host: &Ws, members: &[&Ws]) -> (String, u16, Value) {
    let chat = ms_chat_id(&host.id, TICKET);
    let ids: Vec<&str> = members.iter().map(|w| w.id.as_str()).collect();
    let (s, v) = t
        .call(
            host,
            "PUT",
            &format!("/v1/chats/{chat}"),
            Some(json!({"ticket": TICKET, "members": ids})),
        )
        .await;
    (chat, s, v)
}

/// Two workspaces that may text each other both ways.
async fn pair_of(t: &T) -> (Ws, Ws) {
    let (a, b) = (t.add_ws("Orch Dev").await, t.add_ws("Marketing").await);
    t.rules(json!([
        rule(&a, &b, [true, false, false, false]),
        rule(&b, &a, [true, false, false, false])
    ]))
    .await;
    (a, b)
}

/// 1: a workspace that still sends its person's phones on the old path is named as needing an update (ORCH-3183).
/// An orch.msg/2 message to `phones` that the relay stores as its v1 translation (a phone there reads only v1) is
/// the old path too, exactly like the same message stored as v2 (api.rs: "v2, but not to `person`").
#[tokio::test]
async fn a_message_to_phones_stored_as_its_translation_counts_as_the_old_path() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let p = t.pair_phone(&[&a]).await; // says nothing about what it reads: v1 only
    let outdated = || async {
        let (s, v) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
        assert_eq!(s, 200, "{v}");
        v["items"][0]["outdated"].clone()
    };
    assert_eq!(outdated().await, json!(false));
    let m = v2(&a, "phones", "c_0123456789abcdef", json!({}));
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!(s, 201, "{v}");
    // stored as the v1 text every phone reads
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM messages WHERE id=?1 AND type='text' AND to_addr='phones'",
            m["id"].as_str().unwrap()
        ),
        1
    );
    assert_eq!(outdated().await, json!(true));
}

/// 2: nothing is stored for an unlinked workspace (idle.rs), also not through a group chat it was a member of:
/// the host's next line gets no inbox line for it, and it cannot be put into a chat.
#[tokio::test]
async fn a_group_chat_stores_nothing_for_an_unlinked_member() {
    let t = start().await;
    let (a, b) = pair_of(&t).await;
    let (chat, s, v) = put_chat(&t, &a, &[&a, &b]).await;
    assert_eq!(s, 200, "{v}");
    unlink(&t, &b);
    let m = v2(&a, &chat, &chat, json!({"seq": 1}));
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM fan_rows WHERE ws=?1", &b.id),
        0,
        "a line of the chat was kept for the unlinked member"
    );
    // registering the chat again with the unlinked workspace in it is refused, as for one never connected
    let (_, s, v) = put_chat(&t, &a, &[&a, &b]).await;
    assert_eq!(s, 403, "{v}");
}

/// 3: a member's line in a group chat goes to the host's inbox. With the host unlinked it is refused with the
/// words of any other message to an unlinked workspace, and nothing is stored.
#[tokio::test]
async fn a_member_cannot_write_to_a_chat_whose_host_is_unlinked() {
    let t = start().await;
    let (a, b) = pair_of(&t).await;
    let (chat, s, v) = put_chat(&t, &a, &[&a, &b]).await;
    assert_eq!(s, 200, "{v}");
    unlink(&t, &a);
    let m = v2(&b, &chat, &chat, json!({}));
    let (s, v) = post(&t, &b, &m).await;
    assert_eq!(s, 403, "{v}");
    assert!(v["message"].as_str().unwrap().contains("unlinked"), "{v}");
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM messages WHERE id=?1",
            m["id"].as_str().unwrap()
        ),
        0
    );
}

/// 4: a refresh note is a stored message too: none is kept for an unlinked workspace (the idle sweep itself
/// leaves the unlinked one out; every later change of its phones or peers stored one again).
#[tokio::test]
async fn no_refresh_note_is_stored_for_an_unlinked_workspace() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let p = t.pair_phone(&[&a]).await;
    unlink(&t, &a);
    let hints = "SELECT COUNT(*) FROM messages WHERE to_addr=?1 AND type='refresh-hint'";
    t.app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM messages WHERE to_addr=?1", [&a.id])
        .unwrap();
    // the phone says it reads the new format: its workspaces are told to refresh
    let (s, v) = t
        .phone(
            &p,
            "PATCH",
            "/v1/phone/settings",
            Some(json!({"msg": {"versions": [1, 2]}})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(count(&t, hints, &a.id), 0);
}

const TOKEN: &str = "ab12000000000000000000000000000000000000000000000000000000000000";

async fn register_push(t: &T, p: &(String, String), token: &str) {
    let (s, v) = t
        .phone(
            p,
            "POST",
            "/v1/phone/push",
            Some(json!({"apns_token": token, "sandbox": true})),
        )
        .await;
    assert_eq!(s, 204, "{v}");
}

/// 5: a member's own line in a group chat goes to the host first, which gives it its place and sends it on; until
/// then no phone shows it (fanout::reach). So it is not pushed either: a push for it opened a chat without the line.
#[tokio::test]
async fn a_members_chat_line_that_no_phone_shows_is_not_pushed() {
    let t = start().await;
    let (a, b) = pair_of(&t).await;
    let (chat, s, v) = put_chat(&t, &a, &[&a, &b]).await;
    assert_eq!(s, 200, "{v}");
    let (pa, pb) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&b]).await);
    register_push(&t, &pa, TOKEN).await;
    register_push(&t, &pb, &TOKEN.replace("ab12", "cd34")).await;
    let m = v2(&b, &chat, &chat, json!({}));
    let (s, v) = post(&t, &b, &m).await;
    assert_eq!(s, 201, "{v}");
    // the line is in no device's feed yet
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM fan_rows f JOIN messages m ON m.seq=f.seq WHERE m.id=?1 AND f.dev=1",
            m["id"].as_str().unwrap()
        ),
        0
    );
    assert_eq!(
        t.push.sent.lock().unwrap().len(),
        0,
        "pushed a line no phone shows"
    );
    // the host's line reaches the devices and is pushed as before
    let m = v2(&a, &chat, &chat, json!({"seq": 1}));
    let (s, v) = post(&t, &a, &m).await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(t.push.sent.lock().unwrap().len(), 1);
}

/// 6: a push address belongs to one install of the app. The same address registered by a second phone entry (the
/// app was paired again with a new code while the old entry is still there) moves to that entry: one message is
/// one notification, not two.
#[tokio::test]
async fn a_push_address_registered_again_belongs_to_the_newer_entry_only() {
    let t = start().await;
    let a = t.add_ws("Orch Dev").await;
    let (old, new) = (t.pair_phone(&[&a]).await, t.pair_phone(&[&a]).await);
    register_push(&t, &old, TOKEN).await;
    register_push(&t, &new, TOKEN).await;
    let (s, v) = t
        .send(&a, "phones", "text", json!({"text": "Done: the report"}))
        .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(
        t.push.sent.lock().unwrap().len(),
        1,
        "one device was notified twice for one message"
    );
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM phones WHERE apns_token=?1", TOKEN),
        1
    );
}
