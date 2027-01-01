//! ORCH-2798 / ORCH-2797: a phone silent for 7 days and a workspace silent for 30 days are removed (phone) or
//! unlinked (workspace) by the relay itself, always after a warning; after that nothing is stored for them, and
//! a refused send names the phone (name and id) and why.
mod common;
use common::*;
use orch_relay::idle::{self, DAY};
use orch_relay::util::now;
use serde_json::{json, Value};

type P = (String, String);

fn set_phone_seen(t: &T, pid: &str, at: i64) {
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE phones SET last_seen=?2, created_at=?2 WHERE id=?1",
            rusqlite::params![pid, at],
        )
        .unwrap();
}

fn set_ws_seen(t: &T, ws: &str, at: i64) {
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE workspaces SET last_seen=?2, created_at=?2 WHERE id=?1",
            rusqlite::params![ws, at],
        )
        .unwrap();
}

fn count(t: &T, sql: &str, p: &str) -> i64 {
    t.app
        .db
        .lock()
        .unwrap()
        .query_row(sql, [p], |r| r.get(0))
        .unwrap()
}

async fn admin_phone(t: &T, pid: &str) -> Option<Value> {
    let (_, v) = t.admin_json("GET", "/admin/api/phones", None).await;
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == pid)
        .cloned()
}

async fn admin_ws(t: &T, id: &str) -> Value {
    let (_, v) = t.admin_json("GET", "/admin/api/workspaces", None).await;
    v["items"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == id)
        .cloned()
        .unwrap()
}

async fn register_push(t: &T, p: &P) {
    let (s, _) = t
        .phone(
            p,
            "POST",
            "/v1/phone/push",
            Some(json!({"apns_token": "abcdef0001000000000000000000000000000000000000000000000000000099", "sandbox": true})),
        )
        .await;
    assert_eq!(s, 204);
}

#[tokio::test]
async fn limits_are_settings_with_defaults() {
    let t = start().await;
    let (s, v) = t.admin_json("GET", "/admin/api/idle-limits", None).await;
    assert_eq!(s, 200);
    assert_eq!(v["phone_days"], 7);
    assert_eq!(v["workspace_days"], 30);
    assert_eq!(v["phone_warn_days"], 3.0);
    for bad in [
        json!({"phone_days": 0}),
        json!({"workspace_days": 366}),
        json!({"phone_days": "7"}),
    ] {
        let (s, _) = t
            .admin_json("PUT", "/admin/api/idle-limits", Some(bad))
            .await;
        assert_eq!(s, 422);
    }
    let (s, v) = t
        .admin_json(
            "PUT",
            "/admin/api/idle-limits",
            Some(json!({"phone_days": 2})),
        )
        .await;
    assert_eq!(s, 200, "{v}");
    assert_eq!(
        (v["phone_days"].as_i64(), v["workspace_days"].as_i64()),
        (Some(2), Some(30))
    );
    // a short limit warns for half of it
    assert_eq!(v["phone_warn_days"], 1.0);
    // the public API never reaches the setting
    let r = t
        .http
        .get(format!("{}/admin/api/idle-limits", t.base))
        .send()
        .await
        .unwrap();
    assert_ne!(r.status().as_u16(), 200);
}

#[tokio::test]
async fn silent_phone_is_warned_then_removed_and_nothing_is_stored_for_it() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    register_push(&t, &p).await;
    let t0 = now();
    set_phone_seen(&t, &p.0, t0 - 5 * DAY);
    t.app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM messages", [])
        .unwrap();

    // day 5 of 7: warned (push to the phone, refresh-hint to its workspace), not removed
    let s = idle::sweep(&t.app, t0).await;
    assert_eq!(s.warned_phones, vec![p.0.clone()]);
    assert!(s.removed_phones.is_empty());
    let sent = t.push.sent.lock().unwrap().clone();
    assert_eq!(sent.len(), 1);
    assert_eq!(sent[0].2["type"], "idle_warning");
    assert!(sent[0].2["aps"]["alert"]["body"]
        .as_str()
        .unwrap()
        .contains("sign in again"));
    assert_eq!(
        count(
            &t,
            "SELECT COUNT(*) FROM messages WHERE to_addr=?1 AND type='refresh-hint'",
            &a.id
        ),
        1
    );
    let card = admin_phone(&t, &p.0).await.unwrap();
    assert_eq!(card["idle_warning"], true);
    assert!(card["last_contact"].is_string(), "{card}");
    let left = card["days_left"].as_i64().unwrap();
    assert!((2..=3).contains(&left), "{card}");
    // the workspace's directory shows it too (dashboard and `orch relay status` read it)
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    let ph = &snap["workspaces"]["phones"][0];
    assert_eq!(ph["idle_warning"], true, "{snap}");
    assert!(ph["idle_until"].is_string());

    // a second look the next day: no second push, still there
    let s = idle::sweep(&t.app, t0 + DAY).await;
    assert!(s.warned_phones.is_empty() && s.removed_phones.is_empty());
    assert_eq!(t.push.sent.lock().unwrap().len(), 1);

    // past the limit and a full warning: removed
    let s = idle::sweep(&t.app, t0 + 3 * DAY + 1).await;
    assert_eq!(s.removed_phones, vec![p.0.clone()]);
    assert!(admin_phone(&t, &p.0).await.is_none());
    let (st, _) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(st, 401, "a removed phone must pair again");
    // nothing is stored for it; the refusal names the phone and says why (ORCH-2797)
    let before = count(&t, "SELECT COUNT(*) FROM messages WHERE to_addr=?1", &p.0);
    let (st, v) = t.send(&a, &p.0, "text", json!({"text": "hi"})).await;
    assert_eq!(st, 403, "{v}");
    let msg = v["error"]["message"]
        .as_str()
        .or(v["message"].as_str())
        .unwrap_or_default()
        .to_string();
    let msg = if msg.is_empty() { v.to_string() } else { msg };
    assert!(msg.contains("Test iPhone") && msg.contains(&p.0), "{msg}");
    assert!(
        msg.contains("removed after 7 days without contact"),
        "{msg}"
    );
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE to_addr=?1", &p.0),
        before
    );
    // its workspace's phone list no longer has it
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["workspaces"]["phones"], json!([]), "{snap}");
}

#[tokio::test]
async fn contact_clears_the_warning() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    let t0 = now();
    set_phone_seen(&t, &p.0, t0 - 6 * DAY);
    idle::sweep(&t.app, t0).await;
    assert_eq!(admin_phone(&t, &p.0).await.unwrap()["idle_warning"], true);
    let (st, _) = t.phone(&p, "GET", "/v1/phone/workspaces", None).await;
    assert_eq!(st, 200);
    let card = admin_phone(&t, &p.0).await.unwrap();
    assert_eq!(card["idle_warning"], false);
    assert_eq!(card["days_left"], 7);
    let s = idle::sweep(&t.app, t0 + 3 * DAY + 1).await;
    assert!(s.removed_phones.is_empty() && s.warned_phones.is_empty());
}

#[tokio::test]
async fn nothing_is_removed_without_a_full_warning_first() {
    // a relay that turns this on (or was down) never removes a long-silent phone or workspace at once
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let b = t.add_ws("Beta").await;
    let p = t.pair_phone(&[&a]).await;
    let t0 = now();
    set_phone_seen(&t, &p.0, t0 - 100 * DAY);
    set_ws_seen(&t, &b.id, t0 - 100 * DAY);
    let s = idle::sweep(&t.app, t0).await;
    assert_eq!(s.warned_phones, vec![p.0.clone()]);
    assert_eq!(s.warned_workspaces, vec![b.id.clone()]);
    assert!(s.removed_phones.is_empty() && s.unlinked_workspaces.is_empty());
    assert_eq!(admin_phone(&t, &p.0).await.unwrap()["days_left"], 3);
    let s = idle::sweep(&t.app, t0 + 3 * DAY - 60).await;
    assert!(s.removed_phones.is_empty() && s.unlinked_workspaces.is_empty());
    let s = idle::sweep(&t.app, t0 + 3 * DAY).await;
    assert_eq!(s.removed_phones, vec![p.0.clone()]);
    assert_eq!(s.unlinked_workspaces, vec![b.id.clone()]);
    // Alpha was in touch (add_ws/pair just now): untouched
    assert!(!idle::unlinked(&t.app.db.lock().unwrap(), &a.id));
}

#[tokio::test]
async fn silent_workspace_is_unlinked_then_linked_again_with_a_new_token() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let b = t.add_ws("Beta").await;
    t.rules(json!([rule(&a, &b, [true; 4]), rule(&b, &a, [true; 4])]))
        .await;
    let p = t.pair_phone(&[&b]).await;
    let t0 = now();
    set_ws_seen(&t, &b.id, t0 - 28 * DAY);
    let s = idle::sweep(&t.app, t0).await;
    assert_eq!(s.warned_workspaces, vec![b.id.clone()]);
    // Alpha sees the warning in its directory; the admin sees last contact and days left
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    let card = &snap["workspaces"]["workspaces"][0];
    assert_eq!(
        (card["id"].as_str(), card["idle_warning"].as_bool()),
        (Some(b.id.as_str()), Some(true))
    );
    let w = admin_ws(&t, &b.id).await;
    assert_eq!(w["idle_warning"], true);
    assert!(
        w["last_contact"].is_string() && w["unlinked_at"].is_null(),
        "{w}"
    );
    assert_eq!(w["days_left"], 3);

    let s = idle::sweep(&t.app, t0 + 3 * DAY).await;
    assert_eq!(s.unlinked_workspaces, vec![b.id.clone()]);
    let w = admin_ws(&t, &b.id).await;
    assert!(w["unlinked_at"].is_string(), "{w}");
    assert_eq!(w["days_left"], 0);
    // Beta can no longer sign in; nothing is stored for it, from a workspace or a phone
    assert_eq!(t.call(&b, "GET", "/v1/inbox", None).await.0, 401);
    let before = count(&t, "SELECT COUNT(*) FROM messages WHERE to_addr=?1", &b.id);
    let (st, v) = t.send(&a, &b.id, "text", json!({"text": "hi"})).await;
    assert_eq!(st, 403, "{v}");
    assert!(v.to_string().contains("unlinked"), "{v}");
    let (st, _) = t
        .phone(
            &p,
            "POST",
            "/v1/phone/send",
            Some(json!({"to": b.id, "text": "hello"})),
        )
        .await;
    assert_eq!(st, 403);
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE to_addr=?1", &b.id),
        before
    );
    // Alpha's directory no longer lists it
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(snap["workspaces"]["workspaces"], json!([]), "{snap}");
    // a later look leaves it alone
    let s = idle::sweep(&t.app, t0 + 40 * DAY).await;
    assert!(!s.unlinked_workspaces.contains(&b.id) && !s.warned_workspaces.contains(&b.id));

    // linked again: the admin's New token; rules and name are kept
    let (st, v) = t
        .admin_json(
            "POST",
            &format!("/admin/api/workspaces/{}/token", b.id),
            None,
        )
        .await;
    assert_eq!(st, 200, "{v}");
    let b2 = Ws {
        id: b.id.clone(),
        token: v["token"].as_str().unwrap().into(),
    };
    assert_eq!(t.call(&b2, "GET", "/v1/inbox", None).await.0, 200);
    let w = admin_ws(&t, &b.id).await;
    assert!(
        w["unlinked_at"].is_null() && w["idle_warning"] == false,
        "{w}"
    );
    assert_eq!(
        t.send(&a, &b.id, "text", json!({"text": "back"})).await.0,
        201
    );
    // a new token that is not used yet still counts from the new link, not the old silence
    let s = idle::sweep(&t.app, now()).await;
    assert!(s.warned_workspaces.is_empty());
}

#[tokio::test]
async fn refusal_names_the_phone_and_why() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let b = t.add_ws("Beta").await;
    let p = t.pair_phone(&[&a]).await;
    // paired, but not with Beta
    let (st, v) = t.send(&b, &p.0, "text", json!({"text": "hi"})).await;
    assert_eq!(st, 403);
    let s = v.to_string();
    assert!(
        s.contains("\\\"Test iPhone\\\"") && s.contains(&p.0) && s.contains("not paired with Beta"),
        "{s}"
    );
    // removed by the admin
    let (st, _) = t
        .admin_json("DELETE", &format!("/admin/api/phones/{}", p.0), None)
        .await;
    assert_eq!(st, 204);
    let (st, v) = t.send(&a, &p.0, "text", json!({"text": "hi"})).await;
    assert_eq!(st, 403);
    let s = v.to_string();
    assert!(
        s.contains(&p.0) && s.contains("removed in the relay admin"),
        "{s}"
    );
    // an id the relay never knew
    let (st, v) = t
        .send(&a, "ph_zzzzzzzzzz", "text", json!({"text": "hi"}))
        .await;
    assert_eq!(st, 403);
    assert!(v.to_string().contains("ph_zzzzzzzzzz"), "{v}");
    assert_eq!(
        count(&t, "SELECT COUNT(*) FROM messages WHERE to_addr=?1", &p.0),
        0
    );
}

/// ORCH-5034: a phone removed for silence wakes a workspace waiting on its inbox at once.
#[tokio::test]
async fn removing_a_silent_phone_wakes_the_waiting_inbox() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    let t0 = now();
    set_phone_seen(&t, &p.0, t0 - 100 * DAY);
    idle::sweep(&t.app, t0).await;
    t.app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM messages WHERE type='refresh-hint'", [])
        .unwrap();
    let req = t
        .http
        .get(format!("{}/v1/inbox?wait=6", t.base))
        .header("X-Orch-Workspace", &a.id)
        .header("Authorization", format!("Bearer {}", a.token));
    let began = std::time::Instant::now();
    let poll = tokio::spawn(async move {
        let v: Value = req.send().await.unwrap().json().await.unwrap();
        (began.elapsed().as_secs_f64(), v)
    });
    tokio::time::sleep(std::time::Duration::from_millis(400)).await;
    let s = idle::sweep(&t.app, t0 + 3 * DAY).await;
    assert_eq!(s.removed_phones, vec![p.0.clone()]);
    let (secs, v) = poll.await.unwrap();
    assert!(v["items"].to_string().contains("refresh-hint"), "{v}");
    assert!(secs < 3.0, "the inbox was not woken: {secs:.1} s");
}

// ---------- ORCH-5605: what the idle rule got wrong ----------

fn hints(t: &T, ws: &str) -> i64 {
    count(
        t,
        "SELECT COUNT(*) FROM messages WHERE to_addr=?1 AND type='refresh-hint'",
        ws,
    )
}

fn no_messages(t: &T) {
    t.app
        .db
        .lock()
        .unwrap()
        .execute("DELETE FROM messages", [])
        .unwrap();
}

/// A browser's notification address as the web app stores it (sealed for this device).
fn sealed_address(t: &T, pid: &str) -> String {
    use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64URL;
    use base64::Engine;
    use p256::elliptic_curve::sec1::ToEncodedPoint;
    let ua = p256::SecretKey::random(&mut rand::rngs::OsRng);
    let pubkey = ua.public_key().to_encoded_point(false);
    let sub = orch_relay::webpush::parse_sub(&json!({
        "endpoint": "https://fcm.googleapis.com/fcm/send/abc:def",
        "keys": {"p256dh": B64URL.encode(pubkey.as_bytes()), "auth": B64URL.encode([7u8; 16])}}))
    .unwrap();
    orch_relay::webpush::seal_sub(&t.app.key, pid, &sub)
}

/// A browser of the web app (`web`, with a live session) or a signed-in Mac (`computer`), last seen at `seen`.
fn add_device(t: &T, id: &str, kind: &str, ws: &Ws, seen: i64, web_push: Option<String>) {
    let c = t.app.db.lock().unwrap();
    c.execute(
        "INSERT INTO phones(id,name,workspaces,token_hash,created_at,last_seen,paired_at,kind,web_push)
         VALUES(?1,?2,?3,'set-up',?4,?4,?4,?5,?6)",
        rusqlite::params![
            id,
            format!("Device {id}"),
            json!([ws.id]).to_string(),
            seen,
            kind,
            web_push
        ],
    )
    .unwrap();
    if kind == "web" {
        c.execute(
            "INSERT INTO web_sessions(hash,device,person,gen,shared,created_at,last_used) VALUES(?1,?1,'pe_x',1,0,?2,?2)",
            rusqlite::params![id, now()],
        )
        .unwrap();
    }
}

fn device(t: &T, id: &str) -> Option<(bool, bool)> {
    use rusqlite::OptionalExtension;
    t.app
        .db
        .lock()
        .unwrap()
        .query_row(
            "SELECT token_hash IS NOT NULL, idle_warned_at IS NOT NULL FROM phones WHERE id=?1",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .unwrap()
}

#[tokio::test]
async fn an_unlinked_workspace_gets_its_own_answer() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let b = t.add_ws("Beta").await;
    let t0 = now();
    set_ws_seen(&t, &b.id, t0 - 100 * DAY);
    idle::sweep(&t.app, t0).await;
    let s = idle::sweep(&t.app, t0 + 3 * DAY).await;
    assert_eq!(s.unlinked_workspaces, vec![b.id.clone()]);
    // its own access key: still refused, but told why and what to do
    let (st, v) = t.call(&b, "GET", "/v1/whoami", None).await;
    assert_eq!(st, 401);
    assert_eq!(v["error"], "unlinked", "{v}");
    let m = v["message"].as_str().unwrap();
    assert!(
        m.contains("unlinked this workspace") && m.contains("new access key"),
        "{m}"
    );
    // anyone who only knows its id learns nothing
    let guess = Ws {
        id: b.id.clone(),
        token: "orn_guess".into(),
    };
    let (st, v) = t.call(&guess, "GET", "/v1/whoami", None).await;
    assert_eq!((st, v["error"].as_str()), (401, Some("unauthorized")));
    // a workspace that was never unlinked keeps the plain answer for a wrong key
    let wrong = Ws {
        id: a.id.clone(),
        token: b.token.clone(),
    };
    let (st, v) = t.call(&wrong, "GET", "/v1/whoami", None).await;
    assert_eq!((st, v["error"].as_str()), (401, Some("unauthorized")));
    // linked again: the old key is simply wrong
    let (st, _) = t
        .admin_json(
            "POST",
            &format!("/admin/api/workspaces/{}/token", b.id),
            None,
        )
        .await;
    assert_eq!(st, 200);
    let (st, v) = t.call(&b, "GET", "/v1/whoami", None).await;
    assert_eq!((st, v["error"].as_str()), (401, Some("unauthorized")));
}

#[tokio::test]
async fn a_browser_with_notifications_is_warned_and_one_that_cannot_be_warned_stays() {
    let t = start().await;
    let fake = std::sync::Arc::new(orch_relay::webpush::FakeSend::default());
    *t.app.web_send.lock().unwrap() = fake.clone();
    let a = t.add_ws("Alpha").await;
    let t0 = now();
    let sub = sealed_address(&t, "ph_webpush001");
    add_device(&t, "ph_webpush001", "web", &a, t0 - 5 * DAY, Some(sub));
    add_device(&t, "ph_websilent1", "web", &a, t0 - 5 * DAY, None);
    // marked warned by the old rule, though nothing was ever sent to it
    add_device(&t, "ph_webmarked1", "web", &a, t0 - 20 * DAY, None);
    t.app
        .db
        .lock()
        .unwrap()
        .execute(
            "UPDATE phones SET idle_warned_at=?1 WHERE id='ph_webmarked1'",
            [t0 - 10 * DAY],
        )
        .unwrap();

    let s = idle::sweep(&t.app, t0).await;
    assert_eq!(s.warned_phones, vec!["ph_webpush001".to_string()]);
    assert!(s.removed_phones.is_empty(), "{s:?}");
    // the warning went to the browser's notification address, with the day it is removed
    let sent = fake.sent.lock().unwrap().clone();
    assert_eq!(sent.len(), 1);
    assert_eq!(sent[0].0, "https://fcm.googleapis.com/fcm/send/abc:def");
    assert_eq!(s.web_pushes[0].2["type"], "idle_warning");
    assert!(s.web_pushes[0].2["idle_until"].is_string());
    // the ones that cannot be warned: not marked, not removed, however long they stay silent
    assert_eq!(device(&t, "ph_websilent1"), Some((true, false)));
    assert_eq!(device(&t, "ph_webmarked1"), Some((true, false)));

    let s = idle::sweep(&t.app, t0 + 3 * DAY + 1).await;
    assert_eq!(s.removed_phones, vec!["ph_webpush001".to_string()]);
    let s = idle::sweep(&t.app, t0 + 60 * DAY).await;
    assert!(
        s.removed_phones.is_empty() && s.warned_phones.is_empty(),
        "{s:?}"
    );
    assert!(device(&t, "ph_websilent1").is_some() && device(&t, "ph_webmarked1").is_some());
    assert_eq!(fake.sent.lock().unwrap().len(), 1);
}

#[tokio::test]
async fn a_silent_mac_is_signed_out_not_removed() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let t0 = now();
    add_device(&t, "ph_macsilent1", "computer", &a, t0 - 5 * DAY, None);
    let s = idle::sweep(&t.app, t0).await;
    assert_eq!(s.warned_phones, vec!["ph_macsilent1".to_string()]);
    let s = idle::sweep(&t.app, t0 + 3 * DAY + 1).await;
    assert!(s.removed_phones.is_empty(), "{s:?}");
    assert_eq!(s.ended_macs, vec!["ph_macsilent1".to_string()]);
    // its entry stays (a new sign-in brings the same device back); its access key is gone
    assert_eq!(device(&t, "ph_macsilent1"), Some((false, false)));
    let s = idle::sweep(&t.app, t0 + 60 * DAY).await;
    assert!(
        s.removed_phones.is_empty() && s.warned_phones.is_empty() && s.ended_macs.is_empty(),
        "{s:?}"
    );
    assert!(device(&t, "ph_macsilent1").is_some());
}

#[tokio::test]
async fn clearing_a_warning_sends_the_refresh_hint() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let b = t.add_ws("Beta").await;
    t.rules(json!([rule(&a, &b, [true; 4]), rule(&b, &a, [true; 4])]))
        .await;
    let p = t.pair_phone(&[&a]).await;
    let t0 = now();
    set_phone_seen(&t, &p.0, t0 - 6 * DAY);
    set_ws_seen(&t, &b.id, t0 - 29 * DAY);
    let s = idle::sweep(&t.app, t0).await;
    assert_eq!(
        (s.warned_phones.len(), s.warned_workspaces.len()),
        (1, 1),
        "{s:?}"
    );
    no_messages(&t);

    // the phone is back: its workspace is told, so its dashboard stops saying "removed soon"
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/workspaces", None).await.0,
        200
    );
    let n = {
        let c = t.app.db.lock().unwrap();
        idle::hint_cleared(&c, &t.app.key).unwrap()
    };
    assert_eq!(n, 1);
    assert_eq!(hints(&t, &a.id), 1);
    // contact with no warning to clear tells nobody
    no_messages(&t);
    assert_eq!(
        t.phone(&p, "GET", "/v1/phone/workspaces", None).await.0,
        200
    );
    let n = {
        let c = t.app.db.lock().unwrap();
        idle::hint_cleared(&c, &t.app.key).unwrap()
    };
    assert_eq!((n, hints(&t, &a.id)), (0, 0));

    // the workspace is back: the workspaces connected to it are told (the next look sends it too)
    assert_eq!(t.call(&b, "GET", "/v1/whoami", None).await.0, 200);
    idle::sweep(&t.app, t0 + 60).await;
    assert_eq!(hints(&t, &a.id), 1);
    let (_, snap) = t.call(&a, "GET", "/v1/refresh", None).await;
    assert_eq!(
        snap["workspaces"]["workspaces"][0]["idle_warning"], false,
        "{snap}"
    );
}

#[tokio::test]
async fn a_relay_that_was_down_gives_the_full_warning_time_again() {
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let b = t.add_ws("Beta").await;
    let p = t.pair_phone(&[&a]).await;
    let t0 = now();
    set_phone_seen(&t, &p.0, t0 - 6 * DAY);
    set_ws_seen(&t, &b.id, t0 - 29 * DAY);
    let s = idle::sweep(&t.app, t0).await;
    assert_eq!(
        (s.warned_phones.len(), s.warned_workspaces.len()),
        (1, 1),
        "{s:?}"
    );
    idle::mark_look(&t.app.db.lock().unwrap(), t0);
    // a restart (seconds) changes nothing
    let key = t.app.key;
    let n = idle::after_downtime(&t.app.db.lock().unwrap(), &key, t0 + 60).unwrap();
    assert_eq!(n, 0);

    // down for 5 days, longer than the warning: nobody could make contact, so nothing goes at the start
    let up = t0 + 5 * DAY;
    no_messages(&t);
    let n = idle::after_downtime(&t.app.db.lock().unwrap(), &key, up).unwrap();
    assert_eq!(n, 2);
    assert_eq!(hints(&t, &a.id), 1, "the dashboard shows the new day");
    let s = idle::sweep(&t.app, up).await;
    assert!(
        s.removed_phones.is_empty() && s.unlinked_workspaces.is_empty(),
        "{s:?}"
    );
    let s = idle::sweep(&t.app, up + 3 * DAY - 60).await;
    assert!(
        s.removed_phones.is_empty() && s.unlinked_workspaces.is_empty(),
        "{s:?}"
    );
    // still silent a full warning time after the relay came back: removed
    let s = idle::sweep(&t.app, up + 3 * DAY).await;
    assert_eq!(s.removed_phones, vec![p.0.clone()]);
    assert_eq!(s.unlinked_workspaces, vec![b.id.clone()]);

    // a relay that never kept its last look (the first start with this rule) counts as down
    let t = start().await;
    let a = t.add_ws("Alpha").await;
    let p = t.pair_phone(&[&a]).await;
    set_phone_seen(&t, &p.0, t0 - 6 * DAY);
    idle::sweep(&t.app, t0).await;
    let key = t.app.key;
    let n = idle::after_downtime(&t.app.db.lock().unwrap(), &key, t0 + 4 * DAY).unwrap();
    assert_eq!(n, 1);
}
