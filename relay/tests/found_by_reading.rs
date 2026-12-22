//! ORCH-5034: relay bugs found by reading the server code, one test each.
mod common;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use common::*;
use ed25519_dalek::{Signer, SigningKey};
use orch_relay::util::now;
use orch_relay::{idle, msgsig, speech, store};
use serde_json::{json, Value};
use std::time::Duration;

type P = (String, String);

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

/// The address a webhook answer gives, on this test relay.
fn local(t: &T, v: &Value) -> String {
    let path = v["url"]
        .as_str()
        .unwrap()
        .strip_prefix("https://relay.test")
        .unwrap();
    format!("{}{}", t.base, path)
}

/// 1: nothing is stored for an unlinked workspace, also not what the outside sends to its webhook and Inbox
/// addresses (idle.rs: "every message to it is refused").
#[tokio::test]
async fn an_unlinked_workspace_gets_no_webhook_call_and_no_inbox_file() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let (s, hook) = t
        .call(
            &a,
            "POST",
            "/v1/webhooks",
            Some(json!({"mode": "permanent"})),
        )
        .await;
    assert_eq!(s, 201, "{hook}");
    let (s, inbox) = t
        .call(
            &a,
            "POST",
            "/v1/webhooks",
            Some(json!({"mode": "permanent", "inbox": true})),
        )
        .await;
    assert_eq!(s, 201, "{inbox}");
    unlink(&t, &a);

    let r = t
        .http
        .post(local(&t, &hook))
        .body("{\"n\":1}")
        .send()
        .await
        .unwrap();
    let call = r.status().as_u16();
    let v: Value = r.json().await.unwrap_or(Value::Null);
    let r = t
        .http
        .post(format!("{}&name=a.txt", local(&t, &inbox)))
        .body(b"a file".to_vec())
        .send()
        .await
        .unwrap();
    assert_eq!(
        (call, r.status().as_u16()),
        (403, 403),
        "(a webhook call, an Inbox file) for an unlinked workspace"
    );
    assert!(v.to_string().contains("unlinked"), "{v}");
    assert!(
        !v.to_string().contains("Alpha"),
        "the outside is not told whose address it is: {v}"
    );
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE to_addr=?1", &a.id),
        0,
        "nothing is stored for it"
    );
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM blobs WHERE uploader LIKE ?1",
            "webhook:%"
        ),
        0,
        "and no file is kept"
    );
}

fn envelope(sk: &SigningKey, m: &Value) -> Value {
    let signed = serde_json::to_vec(m).unwrap();
    let sig = sk.sign(&msgsig::signature_input("msg", &signed));
    json!({"sig_v": 1, "key_id": msgsig::key_id(&sk.verifying_key().to_bytes()),
        "signed": URL_SAFE_NO_PAD.encode(&signed), "sig": URL_SAFE_NO_PAD.encode(sig.to_bytes())})
}

/// A phone of a new person on `ws`, paired with its own signing key.
async fn phone_with_key(t: &T, ws: &Ws, sk: &SigningKey) -> P {
    let (s, v) = t.phone_code(&[&ws.id], json!({})).await;
    assert_eq!(s, 201, "{v}");
    let code = v["link"].as_str().unwrap().split("code=").nth(1).unwrap();
    let r = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&json!({"code": code, "name": "dev",
            "public_key": URL_SAFE_NO_PAD.encode(sk.verifying_key().to_bytes())}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let v: Value = r.json().await.unwrap();
    (
        v["phone_id"].as_str().unwrap().into(),
        v["token"].as_str().unwrap().into(),
    )
}

/// 2: nothing is stored for an unlinked workspace, also not an answer: from another workspace, from a phone on
/// the old route, or a signed one from a device (which the relay would settle at once).
#[tokio::test]
async fn an_unlinked_workspace_gets_no_answer() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let b = t.add_ws("Beta").await;
    t.rules(json!([rule(&a, &b, [true; 4]), rule(&b, &a, [true; 4])]))
        .await;
    let p = t.pair_phone(&[&b]).await;
    let sk = SigningKey::from_bytes(&[9u8; 32]);
    let d = phone_with_key(&t, &b, &sk).await;

    // Beta asks Alpha, asks its phones (old route), and asks its person (the one feed)
    let q_ws = json!({"schema": "orch.msg/1", "id": mid(), "from": b.id, "to": a.id, "type": "question",
        "ticket": "t_7k3f9q", "created_at": "2026-11-04T10:00:00Z",
        "body": {"question_id": "q1", "text": "Which?", "options": ["DATE", "TIMESTAMP"], "recommended": null}});
    let mut q_phones = q_ws.clone();
    q_phones["id"] = mid().into();
    q_phones["to"] = "phones".into();
    let q_person = json!({"schema": "orch.msg/2", "id": mid(), "from": b.id, "to": "person",
        "chat": "c_secondserver0001", "created_at": "2026-12-02T09:00:00Z", "kind": "request",
        "subtype": "question", "summary": "Plan ready. Start work?", "seq": 1,
        "request": {"options": [{"id": "start", "label": "Start work"}, {"id": "change", "label": "Change"}],
            "respondents": ["human:owner"], "question_id": "q1"}});
    for q in [&q_ws, &q_phones, &q_person] {
        let (s, v) = t.call(&b, "POST", "/v1/messages", Some(q.clone())).await;
        assert_eq!(s, 201, "{v}");
    }
    unlink(&t, &b);
    let to_beta = || count(&t, "SELECT COUNT(*) FROM messages WHERE to_addr=?1", &b.id);
    let before = to_beta();

    let ans = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": b.id, "type": "answer",
        "ticket": "t_7k3f9q", "reply_to": q_ws["id"], "created_at": "2026-11-04T10:01:00Z",
        "body": {"question_id": "q1", "answer": "DATE", "answered_by": "agent:a"}});
    let from_ws = t.call(&a, "POST", "/v1/messages", Some(ans)).await;

    let from_phone = t
        .phone(
            &p,
            "POST",
            "/v1/phone/answer",
            Some(json!({"question_message_id": q_phones["id"], "answer": "DATE"})),
        )
        .await;

    let signed = json!({"schema": "orch.msg/2", "id": mid(), "from": d.0, "to": b.id,
        "chat": "c_secondserver0001", "created_at": "2026-12-02T09:00:00Z", "kind": "message",
        "subtype": "answer", "reply_to": q_person["id"], "summary": "Start work",
        "answer": {"option": "start", "label": "Start work", "client_id": "0b0c3f5e-6f3a-4d2b-9c41-2f0a8e7d6c5b"}});
    let mut body = signed.clone();
    body["envelope"] = envelope(&sk, &signed);
    let from_device = t.phone(&d, "POST", "/v1/feed/messages", Some(body)).await;

    assert_eq!(
        (from_ws.0, from_phone.0, from_device.0),
        (403, 403, 403),
        "an answer from (a workspace, a phone, a device with a key): {from_ws:?} {from_phone:?} {from_device:?}"
    );
    for v in [&from_ws.1, &from_phone.1, &from_device.1] {
        assert!(v.to_string().contains("unlinked"), "{v}");
    }

    assert_eq!(to_beta(), before, "nothing is stored for it");
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM item_state WHERE item=?1",
            q_person["id"].as_str().unwrap()
        ),
        0,
        "and nothing is settled"
    );
}

/// The workspace's inbox long poll, started now; the handle gives (seconds it took, items).
fn waiting_inbox(t: &T, w: &Ws, wait: u32) -> tokio::task::JoinHandle<(f64, Vec<Value>)> {
    let req = t
        .http
        .get(format!("{}/v1/inbox?wait={wait}", t.base))
        .header("X-Orch-Workspace", &w.id)
        .header("Authorization", format!("Bearer {}", w.token));
    tokio::spawn(async move {
        let t0 = std::time::Instant::now();
        let v: Value = req.send().await.unwrap().json().await.unwrap();
        (
            t0.elapsed().as_secs_f64(),
            v["items"].as_array().cloned().unwrap_or_default(),
        )
    })
}

/// 3: a workspace waiting on its inbox hears at once that its list of phones changed (a phone paired, dropped
/// the workspace, signed out, or reads another message version), not when its long poll runs out.
#[tokio::test]
async fn a_change_of_the_phones_wakes_the_waiting_inbox() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let first = t.pair_phone(&[&a]).await;
    // a second phone that will pair while the workspace waits
    let (s, v) = t.phone_code(&[&a.id], json!({})).await;
    assert_eq!(s, 201, "{v}");
    let code = v["link"]
        .as_str()
        .unwrap()
        .split("code=")
        .nth(1)
        .unwrap()
        .to_string();
    let second: std::sync::Mutex<Option<P>> = std::sync::Mutex::new(None);
    let steps = [
        "pairs",
        "says what it reads",
        "drops the workspace",
        "signs out",
    ];
    let mut late = vec![];
    for step in steps {
        t.app
            .db
            .lock()
            .unwrap()
            .execute("DELETE FROM messages WHERE type='refresh-hint'", [])
            .unwrap();
        let poll = waiting_inbox(&t, &a, 6);
        tokio::time::sleep(Duration::from_millis(400)).await;
        let status = match step {
            "pairs" => {
                let r = t
                    .http
                    .post(format!("{}/v1/phone/pair", t.base))
                    .json(&json!({"code": code, "name": "Second"}))
                    .send()
                    .await
                    .unwrap();
                let s = r.status().as_u16();
                let v: Value = r.json().await.unwrap();
                *second.lock().unwrap() = Some((
                    v["phone_id"].as_str().unwrap().into(),
                    v["token"].as_str().unwrap().into(),
                ));
                s
            }
            "says what it reads" => {
                let p = second.lock().unwrap().clone().unwrap();
                t.phone(
                    &p,
                    "PATCH",
                    "/v1/phone/settings",
                    Some(json!({"msg": {"versions": [1, 2]}})),
                )
                .await
                .0
            }
            "drops the workspace" => {
                let p = second.lock().unwrap().clone().unwrap();
                t.phone(
                    &p,
                    "DELETE",
                    &format!("/v1/phone/workspaces/{}", a.id),
                    None,
                )
                .await
                .0
            }
            _ => t.phone(&first, "POST", "/v1/phone/signout", None).await.0,
        };
        assert!((200..300).contains(&status), "{step}: {status}");
        let (secs, items) = tokio::time::timeout(Duration::from_secs(25), poll)
            .await
            .expect("the inbox answers")
            .unwrap();
        assert!(
            items.iter().any(|m| m["type"] == "refresh-hint"),
            "a phone {step}: the workspace is told to refresh: {items:?}"
        );
        if secs > 3.0 {
            late.push(format!("{step}: after {secs:.1} s"));
        }
    }
    assert!(
        late.is_empty(),
        "the waiting inbox answered only when its long poll ran out: {late:?}"
    );
}

/// A phone for `person` (who has a right on the workspace already), paired.
async fn pair_for(t: &T, person: &str) -> P {
    let (s, v) = t
        .admin_json(
            "POST",
            "/admin/api/phones",
            Some(json!({"name": "Test iPhone", "person": person})),
        )
        .await;
    assert_eq!(s, 201, "{v}");
    let code = v["link"].as_str().unwrap().split("code=").nth(1).unwrap();
    let r = t
        .http
        .post(format!("{}/v1/phone/pair", t.base))
        .json(&json!({"code": code, "name": "Test iPhone"}))
        .send()
        .await
        .unwrap();
    assert_eq!(r.status(), 201);
    let v: Value = r.json().await.unwrap();
    (
        v["phone_id"].as_str().unwrap().into(),
        v["token"].as_str().unwrap().into(),
    )
}

async fn used_this_month(t: &T, p: &P) -> f64 {
    let (s, v) = t.phone(p, "GET", "/v1/phone/settings", None).await;
    assert_eq!(s, 200, "{v}");
    v["tts_used_usd_month"].as_f64().unwrap()
}

/// 4: the month's read-aloud limit is the person's (ORCH-4143): what a device of theirs used still counts after
/// that device is removed (signed out of the web app, removed by the admin or for silence), so a new device
/// never brings a new budget.
#[tokio::test]
async fn a_removed_device_still_counts_for_its_persons_read_aloud_limit() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let person = t.add_person_on(&[&a.id]).await;
    let one = pair_for(&t, &person).await;
    let two = pair_for(&t, &person).await;
    speech::add_usage(&t.app.db.lock().unwrap(), &one.0, now(), 4.0).unwrap();
    assert_eq!(
        used_this_month(&t, &two).await,
        4.0,
        "the person's use counts on each of their devices"
    );
    let (s, v) = t
        .admin_json("DELETE", &format!("/admin/api/phones/{}", one.0), None)
        .await;
    assert_eq!(s, 204, "{v}");
    assert_eq!(
        used_this_month(&t, &two).await,
        4.0,
        "the removed device's use is still the person's"
    );
    // a device paired after that starts with the person's use too, not at zero
    let three = pair_for(&t, &person).await;
    assert_eq!(used_this_month(&t, &three).await, 4.0);
    // another person's device is not touched by it
    let other = t.pair_phone(&[&a]).await;
    assert_eq!(used_this_month(&t, &other).await, 0.0);
    // last month's use of a removed device is forgotten by the purge; this month's stays
    {
        let c = t.app.db.lock().unwrap();
        c.execute(
            "UPDATE phone_settings SET tts_month='2001-01' WHERE phone=?1",
            [&one.0],
        )
        .unwrap();
        speech::add_usage(&c, &three.0, now(), 1.0).unwrap();
        idle::remove_phone(&c, &three.0).unwrap();
        store::purge(&c, t.dir.path(), now()).unwrap();
    }
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM phone_settings WHERE phone=?1",
            &one.0
        ),
        0,
        "an old month of a removed device goes"
    );
    assert_eq!(used_this_month(&t, &two).await, 1.0);
}

/// 5: the mark "this question was taken back" goes with its question when the purge removes old messages.
#[tokio::test]
async fn the_purge_removes_the_taken_back_mark_of_a_purged_question() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let _p = t.pair_phone(&[&a]).await;
    let q = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "question",
        "ticket": "t_7k3f9q", "created_at": "2026-11-04T10:00:00Z",
        "body": {"question_id": "q1", "text": "Which?", "options": ["DATE", "TIMESTAMP"], "recommended": null}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(q.clone())).await;
    assert_eq!(s, 201, "{v}");
    let back = json!({"schema": "orch.msg/1", "id": mid(), "from": a.id, "to": "phones", "type": "text",
        "ticket": "t_7k3f9q", "reply_to": q["id"], "created_at": "2026-11-04T10:05:00Z",
        "body": {"text": "Taken back: plans changed", "taken_back": {"reason": "plans changed"}}});
    let (s, v) = t.call(&a, "POST", "/v1/messages", Some(back)).await;
    assert_eq!(s, 201, "{v}");
    let marks = |t: &T| {
        count(
            t,
            "SELECT COUNT(*) FROM question_taken_back WHERE question_id=?1",
            q["id"].as_str().unwrap(),
        )
    };
    assert_eq!(marks(&t), 1);
    {
        let c = t.app.db.lock().unwrap();
        // a purge that removes nothing keeps the mark
        store::purge(&c, t.dir.path(), now()).unwrap();
    }
    assert_eq!(marks(&t), 1, "the mark stays as long as its question");
    {
        let c = t.app.db.lock().unwrap();
        c.execute(
            "UPDATE messages SET stored_at=?1",
            [now() - store::RETENTION_SECS - 60],
        )
        .unwrap();
        while store::purge_batch(&c, now()).unwrap() > 0 {}
        store::purge(&c, t.dir.path(), now()).unwrap();
    }
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM messages WHERE from_addr=?1",
            &a.id
        ),
        0
    );
    assert_eq!(marks(&t), 0, "the mark goes with its question");
}

/// 6: a removed phone leaves no mute behind: the workspaces it muted go like its "mute all" and group mutes.
#[tokio::test]
async fn a_removed_phone_leaves_no_workspace_mute_behind() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    let gone = t.pair_phone(&[&a]).await;
    for ph in [&p, &gone] {
        let (s, v) = t
            .phone(
                ph,
                "PATCH",
                &format!("/v1/phone/workspaces/{}", a.id),
                Some(json!({"muted_until": "forever"})),
            )
            .await;
        assert_eq!(s, 200, "{v}");
    }
    let mutes = |t: &T, ph: &P| count(t, "SELECT COUNT(*) FROM phone_mutes WHERE phone=?1", &ph.0);
    assert_eq!((mutes(&t, &p), mutes(&t, &gone)), (1, 1));
    // removed by the admin
    let (s, v) = t
        .admin_json("DELETE", &format!("/admin/api/phones/{}", p.0), None)
        .await;
    assert_eq!(s, 204, "{v}");
    assert_eq!(mutes(&t, &p), 0, "the admin removed the phone");
    // a row left by an older relay (the phone is gone, its mute is not) goes with the purge
    {
        let c = t.app.db.lock().unwrap();
        c.execute("DELETE FROM phones WHERE id=?1", [&gone.0])
            .unwrap();
        store::purge(&c, t.dir.path(), now()).unwrap();
    }
    assert_eq!(
        mutes(&t, &gone),
        0,
        "the purge removes a mute without a phone"
    );
}
