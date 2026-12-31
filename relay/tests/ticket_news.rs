//! ORCH-5921 (relay-api.md "What rings"): a phone rings for what needs its person, and for the tickets that person
//! wrote in or started on a phone. contracts/vectors/ticket-news-v1.json is replayed.
mod common;
use common::*;
use orch_relay::{news, util};
use rusqlite::params;
use serde_json::{json, Value};

fn uuid() -> String {
    let h = format!("{:032x}", rand::random::<u128>());
    format!(
        "{}-{}-4{}-8{}-{}",
        &h[..8],
        &h[8..12],
        &h[13..16],
        &h[17..20],
        &h[20..32]
    )
}
const TICKET: &str = "t_pots01";
const KEY: &str = "PIL-12";

fn chat() -> &'static str {
    "c_secondserver0001"
}

fn v2(ws: &Ws, kind: &str, subtype: &str, extra: Value) -> Value {
    let mut m = json!({"schema": "orch.msg/2", "id": mid(), "from": ws.id, "to": "person", "chat": chat(),
        "created_at": "2026-12-25T09:00:00Z", "kind": kind, "subtype": subtype,
        "ticket": {"id": TICKET, "owner": ws.id, "key": KEY}});
    for (k, v) in extra.as_object().unwrap() {
        m[k] = v.clone();
    }
    m
}

fn page(status: &str, lines: Value) -> Value {
    json!({"title": "Pots", "status": status, "running": false, "checklist": [], "done": 0, "total": 0,
        "history_tail": lines, "attachments": []})
}

fn line(role: &str, id: &str, at: i64) -> Value {
    json!({"at": util::fmt_time(at), "who": "Someone", "role": role, "text": "The supplier has 40 pots.",
        "chat": true, "id": id})
}

/// "Done: …" (`done`) or "Ready for your review: …" (`review`) with the ticket's page, as a workspace sends it.
fn result(ws: &Ws, status: &str) -> Value {
    v2(
        ws,
        "message",
        "update",
        json!({"summary": "Done: Order the pots",
        "body": {"update": {"kind": "result"}, "ticket_view": page(status, json!([]))}}),
    )
}

/// The quiet page of a ticket, sent when its chat has a new line.
fn snapshot(ws: &Ws, rev: i64, status: &str, lines: Value) -> Value {
    v2(
        ws,
        "state",
        "ticket",
        json!({"state": {"ticket_view": page(status, lines), "rev": rev, "at": "2026-12-25T09:00:00Z"}}),
    )
}

struct S {
    t: T,
    ws: Ws,
    phone: (String, String),
}

async fn setup() -> S {
    let t = start().await;
    let ws = t.add_ws("Pilatus").await;
    let phone = t.pair_phone(&[&ws]).await;
    register(&t, &phone, "ab").await;
    S { t, ws, phone }
}

async fn register(t: &T, phone: &(String, String), token: &str) {
    let body = json!({"apns_token": token.repeat(32), "sandbox": true});
    let (s, v) = t.phone(phone, "POST", "/v1/phone/push", Some(body)).await;
    assert_eq!(s, 204, "{v}");
}

impl S {
    async fn post(&self, m: &Value) {
        let (s, v) = self
            .t
            .call(&self.ws, "POST", "/v1/messages", Some(m.clone()))
            .await;
        assert_eq!(s, 201, "{v}");
    }

    /// The phone writes: a text in the ticket, or (`None`) a text that starts a new one. Returns its id.
    async fn write(&self, ticket: Option<&str>) -> String {
        let mut b = json!({"to": self.ws.id, "text": "Red ones, please.", "client_id": uuid()});
        if let Some(t) = ticket {
            b["ticket"] = t.into();
        }
        let (s, v) = self
            .t
            .phone(&self.phone, "POST", "/v1/phone/send", Some(b))
            .await;
        assert_eq!(s, 201, "{v}");
        v["id"].as_str().unwrap().into()
    }

    async fn patch(&self, body: Value) -> (u16, Value) {
        let path = format!("/v1/phone/tickets/{}/{TICKET}", self.ws.id);
        self.t.phone(&self.phone, "PATCH", &path, Some(body)).await
    }

    async fn list(&self) -> Vec<Value> {
        let (s, v) = self
            .t
            .phone(&self.phone, "GET", "/v1/phone/settings", None)
            .await;
        assert_eq!(s, 200, "{v}");
        v["ticket_news"].as_array().unwrap().clone()
    }

    fn sent(&self) -> Vec<Value> {
        let sent = self.t.push.sent.lock().unwrap();
        sent.iter().map(|p| p.2.clone()).collect()
    }

    /// The person's last own line was `days` days ago.
    fn age(&self, days: i64) {
        let c = self.t.app.db.lock().unwrap();
        c.execute(
            "UPDATE ticket_news SET at=at-?1, until=until-?1",
            [days * 86400],
        )
        .unwrap();
    }
}

#[tokio::test]
async fn vector_what_rings() {
    let v: Value =
        serde_json::from_str(include_str!("../../contracts/vectors/ticket-news-v1.json")).unwrap();
    let t = start().await;
    let c = t.app.db.lock().unwrap();
    for case in v["cases"].as_array().unwrap() {
        let name = case["name"].as_str().unwrap();
        let (pid, m) = (format!("ph_case_{name}"), &case["message"]);
        if case["news"] == true {
            c.execute(
                "INSERT INTO ticket_news(owner,ws,ticket,at,until) VALUES(?1,?2,?3,?4,?5)",
                params![
                    pid,
                    m["from"].as_str(),
                    m["ticket"].as_str(),
                    util::now(),
                    util::now() + 60
                ],
            )
            .unwrap();
        }
        assert_eq!(
            Value::Bool(news::rings(&c, &pid, m)),
            case["push"],
            "{name}"
        );
    }
}

#[tokio::test]
async fn patch_bodies_of_the_vector() {
    let v: Value =
        serde_json::from_str(include_str!("../../contracts/vectors/ticket-news-v1.json")).unwrap();
    let x = setup().await;
    for case in v["patch"].as_array().unwrap() {
        let (s, out) = x.patch(case["request"].clone()).await;
        let want = if case["ok"] == true { 200 } else { 422 };
        assert_eq!(s, want, "{}: {out}", case["name"]);
    }
    let other = format!("/v1/phone/tickets/ws_notmine001/{TICKET}");
    let on = Some(json!({"news": true}));
    assert_eq!(x.t.phone(&x.phone, "PATCH", &other, on).await.0, 404);
}

#[tokio::test]
async fn a_finished_ticket_waits_in_the_list_and_what_needs_me_rings() {
    let x = setup().await;
    x.post(&result(&x.ws, "done")).await;
    assert!(x.sent().is_empty(), "Done rang: {:?}", x.sent());
    let (_, seen) = x.t.phone(&x.phone, "GET", "/v1/feed", None).await;
    assert_eq!(
        seen["items"].as_array().unwrap().len(),
        1,
        "it is still in the list"
    );
    x.post(&result(&x.ws, "review")).await;
    let sent = x.sent();
    assert_eq!(sent.len(), 1, "a result to check rings");
    assert!(sent[0]["news"].is_null(), "it is no news, it needs me");
    let q = v2(
        &x.ws,
        "request",
        "question",
        json!({"summary": "Friday or Monday?", "request": {"options": [{"id": "fri", "label": "Friday"},
        {"id": "mon", "label": "Monday"}], "respondents": ["human:owner"], "question_id": "q1"}}),
    );
    x.post(&q).await;
    assert_eq!(x.sent().len(), 2, "a question rings");
}

#[tokio::test]
async fn a_ticket_i_wrote_in_rings_and_ends_when_done_and_seen() {
    let x = setup().await;
    x.write(Some(TICKET)).await;
    let list = x.list().await;
    assert_eq!(list.len(), 1);
    assert_eq!(list[0]["ticket"], TICKET);
    assert_eq!(list[0]["unseen"], 0);
    x.post(&result(&x.ws, "done")).await;
    let sent = x.sent();
    assert_eq!(sent.len(), 1, "Done of my ticket rings");
    assert_eq!(sent[0]["news"], 1);
    assert_eq!(sent[0]["aps"]["sound"], "default");
    assert_eq!(
        x.list().await[0]["unseen"],
        1,
        "unread until I have seen it"
    );
    let (s, v) = x.patch(json!({"seen": true})).await;
    assert_eq!((s, &v["ticket_news"]), (200, &json!([])), "done and seen");
    x.post(&result(&x.ws, "done")).await;
    assert_eq!(x.sent().len(), 1, "the news have ended");
}

#[tokio::test]
async fn the_helpers_new_lines_are_one_notification_that_sounds_once() {
    let x = setup().await;
    let t0 = util::now();
    x.write(Some(TICKET)).await;
    let mine = line("person", "m_mine000000000001", t0);
    let old = line("agent", "m_old0000000000001", t0 - 900);
    x.post(&snapshot(&x.ws, 1, "active", json!([old, mine])))
        .await;
    assert!(x.sent().is_empty(), "my own line is no news");
    let a = line("agent", "m_aaa0000000000001", t0 + 1);
    x.post(&snapshot(&x.ws, 2, "active", json!([old, mine, a])))
        .await;
    x.post(&snapshot(&x.ws, 3, "active", json!([old, mine, a])))
        .await;
    let sent = x.sent();
    assert_eq!(sent.len(), 1, "the same page again is no news");
    assert_eq!(sent[0]["news"], 1);
    assert_eq!(sent[0]["ticket"], TICKET);
    assert_eq!(sent[0]["aps"]["alert"]["body"], "PIL-12 · 1 new line");
    assert_eq!(sent[0]["aps"]["sound"], "default");
    assert!(
        !sent[0].to_string().contains("supplier"),
        "the line itself is not in the push"
    );
    x.t.app.push_budget.lock().unwrap().clear(); // ten seconds later
    let (b, c) = (
        line("agent", "m_bbb0000000000001", t0 + 2),
        line("agent", "m_ccc0000000000001", t0 + 3),
    );
    x.post(&snapshot(&x.ws, 4, "active", json!([old, mine, a, b, c])))
        .await;
    let sent = x.sent();
    assert_eq!(sent.len(), 2);
    assert_eq!(sent[1]["news"], 3, "three lines since I looked");
    assert!(
        sent[1]["aps"]["sound"].is_null(),
        "it only replaces the first"
    );
    assert_eq!(sent[1]["aps"]["interruption-level"], "passive");
    let id = orch_relay::push::collapse_id(&sent[0]);
    assert!(id.is_some());
    assert_eq!(id, orch_relay::push::collapse_id(&sent[1]));
    assert_eq!(x.patch(json!({"seen": true})).await.0, 200);
    x.t.app.push_budget.lock().unwrap().clear();
    let d = line("agent", "m_ddd0000000000001", t0 + 4);
    x.post(&snapshot(&x.ws, 5, "active", json!([mine, a, b, c, d])))
        .await;
    let sent = x.sent();
    assert_eq!(sent[2]["news"], 1);
    assert_eq!(
        sent[2]["aps"]["sound"], "default",
        "seen: the next one sounds"
    );
}

fn b64(b: &[u8]) -> String {
    use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
    URL_SAFE_NO_PAD.encode(b)
}

/// ORCH-6914: a member's plain line in a group rings with the names the workspace signed, never with its words.
/// Without that copy (an older workspace), or with other names in it, it rings as before.
#[tokio::test]
async fn a_members_line_rings_with_the_signed_names() {
    use ed25519_dalek::Signer;
    let k = ed25519_dalek::SigningKey::from_bytes(&[23; 32]);
    let seal = |purpose: &str, m: &Value| {
        let signed = serde_json::to_vec(m).unwrap();
        let sig = k.sign(&orch_relay::msgsig::signature_input(purpose, &signed));
        json!({"sig_v": 1, "key_id": orch_relay::msgsig::key_id(k.verifying_key().as_bytes()),
            "signed": b64(&signed), "sig": b64(&sig.to_bytes())})
    };
    for (said, rides) in [
        (Some("Archive"), true),
        (Some("Your bank"), false),
        (None, false),
    ] {
        let x = setup().await;
        let key = json!({"alg": "ed25519", "public_key": b64(k.verifying_key().as_bytes())});
        let (s, v) =
            x.t.call(&x.ws, "PUT", "/v1/me/signing-key", Some(key))
                .await;
        assert_eq!(s, 201, "{v}");
        x.write(Some(TICKET)).await;
        let mut a = line("agent", "m_aaa0000000000001", util::now() + 1);
        a["member"] = json!({"ws": "ws_archive001", "name": "Archive"});
        let mut m = snapshot(&x.ws, 2, "active", json!([a]));
        m["created_at"] = util::fmt_time(util::now()).into();
        let copy = said.map(|name| {
            seal(
                "push",
                &json!({"schema": "orch.push/1", "id": m["id"], "from": m["from"],
                "created_at": m["created_at"], "kind": "state",
                "group": {"title": "Pots", "ws": "ws_archive001", "name": name}}),
            )
        });
        m["envelope"] = seal("msg", &m);
        if let Some(c) = &copy {
            m["push_envelope"] = c.clone();
        }
        x.post(&m).await;
        let sent = x.sent();
        assert_eq!(sent.len(), 1, "{said:?}");
        assert_eq!(sent[0]["news"], 1);
        let want = if rides { copy.unwrap() } else { Value::Null };
        assert_eq!(sent[0]["envelope"], want, "{said:?}");
        assert_eq!(
            sent[0]["aps"]["alert"]["title"], "Pilatus",
            "the relay's own title stays"
        );
        assert!(!sent[0].to_string().contains("supplier"));
    }
}

#[tokio::test]
async fn an_older_page_after_my_line_is_no_news() {
    let x = setup().await;
    x.write(Some(TICKET)).await;
    // the computer had not read my line yet when it wrote this page
    let old = line("agent", "m_old0000000000001", util::now() - 900);
    x.post(&snapshot(&x.ws, 1, "active", json!([old]))).await;
    assert!(x.sent().is_empty(), "{:?}", x.sent());
}

#[tokio::test]
async fn a_ticket_i_started_rings_and_off_stays_off() {
    let x = setup().await;
    let first = x.write(None).await;
    assert!(x.list().await.is_empty(), "no ticket yet");
    let ack = |sum: &str| {
        v2(
            &x.ws,
            "message",
            "update",
            json!({"summary": sum, "reply_to": first, "body": {"update": {"kind": "ack"}}}),
        )
    };
    x.post(&ack("Got it")).await;
    assert_eq!(x.list().await.len(), 1, "the ticket my text started");
    assert!(x.sent().is_empty(), "an ack never rings");
    let (s, v) = x.patch(json!({"news": false})).await;
    assert_eq!((s, &v["ticket_news"]), (200, &json!([])));
    x.post(&ack("Got it again")).await;
    assert!(
        x.list().await.is_empty(),
        "a later reply does not turn it on"
    );
    x.post(&result(&x.ws, "done")).await;
    assert!(x.sent().is_empty());
    x.write(Some(TICKET)).await;
    assert_eq!(x.list().await.len(), 1, "a new line of mine does");
}

#[tokio::test]
async fn opening_a_ticket_turns_nothing_on() {
    let x = setup().await;
    let open = json!({"to": x.ws.id, "ticket": TICKET, "load": true, "client_id": uuid()});
    let (s, v) =
        x.t.phone(&x.phone, "POST", "/v1/phone/send", Some(open))
            .await;
    assert_eq!(s, 201, "{v}");
    assert_eq!(x.patch(json!({"seen": true})).await.0, 200);
    assert!(x.list().await.is_empty());
    x.post(&result(&x.ws, "done")).await;
    assert!(x.sent().is_empty());
}

/// ORCH-5928: who stops a helper has not asked for its news; a Start still does.
#[tokio::test]
async fn a_stop_turns_nothing_on_and_a_start_does() {
    let x = setup().await;
    for (subtype, on) in [("stop_ticket", 0), ("start_ticket", 1)] {
        let m =
            json!({"kind": "command", "subtype": subtype, "to": x.ws.id, "ticket": {"id": TICKET}});
        news::own_line(&x.t.app.db.lock().unwrap(), &x.phone.0, &m).unwrap();
        assert_eq!(x.list().await.len(), on, "{subtype}");
    }
}

#[tokio::test]
async fn it_ends_seven_days_after_my_last_line() {
    let x = setup().await;
    x.write(Some(TICKET)).await;
    x.age(6);
    assert_eq!(x.list().await.len(), 1);
    x.write(Some(TICKET)).await;
    x.age(6);
    assert_eq!(x.list().await.len(), 1, "counted from the last line");
    x.age(1);
    assert!(x.list().await.is_empty());
    x.post(&result(&x.ws, "done")).await;
    assert!(x.sent().is_empty());
    let c = x.t.app.db.lock().unwrap();
    news::purge(&c).unwrap();
    let left: i64 = c
        .query_row("SELECT count(*) FROM ticket_news", [], |r| r.get(0))
        .unwrap();
    assert_eq!(left, 0);
}

#[tokio::test]
async fn a_line_in_a_done_ticket_waits_for_its_answer() {
    let x = setup().await;
    x.write(Some(TICKET)).await;
    let t0 = util::now();
    let mine = line("person", "m_mine000000000001", t0);
    x.post(&snapshot(&x.ws, 1, "done", json!([mine]))).await;
    assert_eq!(x.patch(json!({"seen": true})).await.0, 200);
    assert_eq!(x.list().await.len(), 1, "nothing new was there to see");
    let a = line("agent", "m_aaa0000000000001", t0 + 1);
    x.post(&snapshot(&x.ws, 2, "done", json!([mine, a]))).await;
    assert_eq!(x.sent().len(), 1);
    assert_eq!(x.patch(json!({"seen": true})).await.0, 200);
    assert!(x.list().await.is_empty());
}

#[tokio::test]
async fn it_is_the_persons_on_every_phone_and_nobody_elses() {
    let x = setup().await;
    let other = x.t.pair_phone(&[&x.ws]).await;
    register(&x.t, &other, "cd").await;
    let second = x.t.pair_phone(&[&x.ws]).await;
    register(&x.t, &second, "ef").await;
    {
        // the second phone is the same person's
        let c = x.t.app.db.lock().unwrap();
        c.execute(
            "UPDATE phones SET person_id=(SELECT person_id FROM phones WHERE id=?1) WHERE id=?2",
            [&x.phone.0, &second.0],
        )
        .unwrap();
    }
    assert_ne!(x.t.person_of(&x.phone.0), x.t.person_of(&other.0));
    x.write(Some(TICKET)).await;
    x.post(&result(&x.ws, "done")).await;
    let mut to: Vec<String> = {
        let sent = x.t.push.sent.lock().unwrap();
        sent.iter().map(|p| p.1.clone()).collect()
    };
    to.sort();
    assert_eq!(to, ["ab".repeat(32), "ef".repeat(32)]);
    let path = format!("/v1/phone/tickets/{}/{TICKET}", x.ws.id);
    let seen = Some(json!({"seen": true}));
    assert_eq!(x.t.phone(&second, "PATCH", &path, seen).await.0, 200);
    assert!(x.list().await.is_empty(), "seen on one is seen on all");
}

/// An answer from the phone is a line of mine; pressing Accept ends the ticket, so it asks for no news.
#[tokio::test]
async fn an_answer_turns_the_news_on_and_accept_does_not() {
    let x = setup().await;
    for (review, answer, on) in [(true, "accept", 0), (false, "Monday", 1)] {
        let mut b =
            json!({"question_id": "q1", "text": "Which day?", "options": ["Friday", "Monday"]});
        if review {
            b = json!({"question_id": "review-1", "text": "Is this done?", "options": ["accept", "changes"],
                "review": true, "title": "Pots"});
        }
        let q = json!({"schema": "orch.msg/1", "id": mid(), "from": x.ws.id, "to": "phones", "type": "question",
            "created_at": "2026-12-25T09:00:00Z", "ticket": TICKET, "key": KEY, "body": b});
        x.post(&q).await;
        let a = json!({"question_message_id": q["id"], "answer": answer});
        let (s, v) =
            x.t.phone(&x.phone, "POST", "/v1/phone/answer", Some(a))
                .await;
        assert_eq!(s, 201, "{v}");
        assert_eq!(x.list().await.len(), on, "{answer}");
    }
}

/// A read mark of the ticket's chat is "seen" too; one from the dashboard ends nobody's news.
#[tokio::test]
async fn a_read_mark_counts_as_seen() {
    let x = setup().await;
    x.write(Some(TICKET)).await;
    x.post(&result(&x.ws, "done")).await;
    let chat = {
        let h = util::sha256_hex(format!("{}/{TICKET}", x.ws.id).as_bytes());
        format!("c_{}", &h[..16])
    };
    {
        let c = x.t.app.db.lock().unwrap();
        news::chat_read(&c, &x.phone.0, &x.ws.id, "c_another000chat1").unwrap();
    }
    assert_eq!(x.list().await[0]["unseen"], 1, "another chat");
    {
        let c = x.t.app.db.lock().unwrap();
        news::dashboard_read(&c, &x.ws.id, &chat).unwrap();
    }
    assert_eq!(x.list().await[0]["unseen"], 0, "still on");
    x.post(&result(&x.ws, "done")).await;
    {
        let c = x.t.app.db.lock().unwrap();
        news::chat_read(&c, &x.phone.0, &x.ws.id, &chat).unwrap();
    }
    assert!(x.list().await.is_empty(), "done and seen");
}
